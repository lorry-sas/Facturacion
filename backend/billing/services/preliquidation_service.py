"""Preliquidation lifecycle: opening, km loading, GPS fetch, review, approval workflow and monthly overview."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from quoting.clock import local_today

from .. import engine as E
from .. import tabular
from ..conf import setting
from ..integrations import gps
from ..models import Client, KmReading, Preliquidation
from ..repositories import ClientRepository, EventRepository, PreliquidationRepository
from .client_service import engine_lines, engine_vehicles
from .exceptions import BusinessError, bump_version, check_version, format_cop

PRELIQUIDATION_APPROVED = "billing.preliquidation_approved"


def source_of(client: Client) -> str:
    return "gps" if client.km_source == "gps" else "manual"


def period_info(client: Client, period: str) -> dict:
    return E.period_dates(period, client.cutoff, client.start_date, client.invoice_days, client.payment_days)


def first_period(client: Client) -> str | None:
    start = client.billing_started_on or client.start_date
    return E.period_of(start, client.cutoff) if start else None


@transaction.atomic
def open_preliquidation(client: Client, period: str, user) -> Preliquidation:
    try:
        E.parse_period(period)
    except ValueError:
        raise BusinessError("El periodo debe tener la forma AAAA-MM.")
    found = PreliquidationRepository.get_by_client_and_period(client, period)
    if found:
        return found
    if client.status not in ("active", "suspended"):
        raise BusinessError("El cliente todavía no factura: inicia la facturación desde su ficha.")
    first = first_period(client)
    if first and period < first:
        raise BusinessError(f"El cliente factura desde {first}.")
    if period > E.period_of(local_today(), client.cutoff):
        raise BusinessError("Ese periodo todavía no ha empezado.")
    info = period_info(client, period)
    p = PreliquidationRepository.create(
        client=client,
        period=period,
        source=source_of(client),
        date_from=info["from"],
        date_to=info["to"],
        user=user,
    )
    EventRepository.record(client, "preliquidation_opened", f"Abrió la preliquidación {period}", user, preliquidation=p)
    return p


def _readings(p: Preliquidation | None) -> list[dict]:
    return [r.engine_values() for r in p.readings.all()] if p else []


def analysis(p: Preliquidation) -> dict:
    client = p.client
    history = [_readings(x) for x in PreliquidationRepository.recent_approved_before(client, p.period, limit=3)]
    previous = PreliquidationRepository.get_by_client_and_period(client, E.shift_period(p.period, -1))
    info = {"period": p.period, "from": p.date_from, "to": p.date_to, "days": (p.date_to - p.date_from).days + 1}
    return E.analyze(
        period=info,
        source=p.source,
        terms=client.terms(),
        lines=engine_lines(client),
        vehicles=engine_vehicles(client),
        readings=_readings(p),
        history=history,
        previous=_readings(previous),
    )


def checks(p: Preliquidation, a: dict) -> list[dict]:
    return [
        {
            "label": "Flota por vehículo registrada",
            "ok": a["vehicles"] > 0,
            "hint": "Registra los vehículos en la ficha del cliente.",
        },
        {
            "label": "Kilómetros cargados",
            "ok": a["count"]["withData"] > 0,
            "hint": "Trae los km del GPS." if p.source == "gps" else "Carga el archivo de kilómetros.",
        },
        {
            "label": "Alertas críticas resueltas",
            "ok": a["count"]["pending"] == 0,
            "hint": f"{a['count']['pending']} vehículos con alerta crítica sin acción y motivo.",
        },
        {
            "label": "Tarifas para la fila aplicada",
            "ok": a["missingRates"] == 0,
            "hint": "Falta la tarifa de la fila aplicada en alguna línea; complétala en la ficha del cliente.",
        },
        {"label": "Valor a facturar", "ok": a["subtotal"] > 0, "hint": "La preliquidación no tiene valor a facturar."},
    ]


def _require_editable(p: Preliquidation) -> None:
    if not p.editable:
        raise BusinessError(
            "La preliquidación está en aprobación o aprobada: no se puede modificar. "
            "Devuélvela o reábrela para hacer cambios."
        )


@transaction.atomic
def load_readings(
    p: Preliquidation,
    readings: list[dict],
    user,
    origin: str,
    meta: dict | None = None,
    version=None,
) -> Preliquidation:
    """Replaces the month's km. The reviewer's decisions are kept for plates that come again."""
    p = PreliquidationRepository.get_locked(p.pk)
    _require_editable(p)
    check_version(p, version)
    old = PreliquidationRepository.readings_by_plate(p)

    def pos(x):
        return None if x is None or x < 0 else x

    new_objects = [
        KmReading(
            preliquidation=p,
            plate=r["plate"],
            km=r.get("km"),
            odometer_start=r.get("odometerStart"),
            odometer_end=r.get("odometerEnd"),
            days=pos(r.get("days")),
            no_signal_days=pos(r.get("noSignalDays")),
            max_day_km=pos(r.get("maxDayKm")),
            note=(r.get("note") or "")[:160],
            action=old[r["plate"]].action if r["plate"] in old else "measured",
            reason=old[r["plate"]].reason if r["plate"] in old else "",
            adjusted_km=old[r["plate"]].adjusted_km if r["plate"] in old else None,
        )
        for r in readings
    ]
    PreliquidationRepository.replace_readings(p, new_objects)
    p.load = {
        "origin": origin,
        "rows": len(readings),
        "at": timezone.now().isoformat(),
        "by": user.pk if user else None,
        **(meta or {}),
    }
    bump_version(p, user)
    p.save()
    EventRepository.record(
        p.client,
        "km_loaded",
        f"Cargó km {origin}: {len(readings)} placas",
        user,
        preliquidation=p,
        details={"rows": len(readings), **(meta or {})},
    )
    return p


def fetch_gps(p: Preliquidation, user, version=None) -> Preliquidation:
    prov = gps.provider()
    if prov is None:
        raise BusinessError(
            "La integración con la plataforma GPS no está configurada. Carga el reporte de km "
            "que exporta la plataforma GPS."
        )
    plates = ClientRepository.list_plates(p.client)
    if not plates:
        raise BusinessError("El cliente no tiene vehículos registrados.")
    try:
        rows = prov.fetch(p.client, plates, p.date_from, p.date_to)
    except gps.GpsError as e:
        raise BusinessError(f"La plataforma GPS respondió con un error: {e}")
    readings = [
        {
            "plate": tabular.plate(r["plate"]),
            "km": r.get("km"),
            "days": r.get("days"),
            "noSignalDays": r.get("noSignalDays"),
            "maxDayKm": r.get("maxDayKm"),
        }
        for r in rows
        if tabular.plate(r.get("plate"))
    ]
    return load_readings(p, readings, user, f"del {prov.name}", {"simulated": prov.simulated}, version=version)


def km_template(p: Preliquidation) -> bytes:
    """Manual load file with the fleet's plates and the starting odometer from the previous month's closing."""
    prev = PreliquidationRepository.get_by_client_and_period(p.client, E.shift_period(p.period, -1))
    ends = {r.plate: r.odometer_end for r in prev.readings.all()} if prev else {}
    rows = [["placa", "odometro_inicial", "odometro_final", "km_recorridos", "observacion"]]
    for v in p.client.vehicles.all():
        rows.append([v.plate, ends.get(v.plate) if ends.get(v.plate) is not None else "", "", "", ""])
    return tabular.to_csv(rows)


@transaction.atomic
def update_readings(p: Preliquidation, changes: list[dict], user, version=None) -> Preliquidation:
    """Reviewer decisions per plate: ``{plate, action, reason, adjustedKm}``."""
    p = PreliquidationRepository.get_locked(p.pk)
    _require_editable(p)
    check_version(p, version)
    by_plate = PreliquidationRepository.readings_by_plate(p)
    fleet_plates = set(ClientRepository.list_plates(p.client))
    n = 0
    for c in changes:
        plate = tabular.plate(c.get("plate"))
        if plate not in fleet_plates:
            raise BusinessError(f"La placa {plate} no está en la flota del cliente.")
        action = c.get("action") or "measured"
        if action not in dict(KmReading.ACTIONS):
            raise BusinessError("Acción no válida.")
        reason = (c.get("reason") or "").strip()[:300]
        adjusted = c.get("adjustedKm")
        if adjusted in ("", None):
            adjusted = None
        else:
            adjusted = int(adjusted)
            if adjusted < 0:
                raise BusinessError(f"{plate}: el km ajustado no puede ser negativo.")
        r = by_plate.get(plate) or KmReading(preliquidation=p, plate=plate)
        r.action, r.reason, r.adjusted_km = action, reason, adjusted if action == "adjusted" else None
        r.save()
        n += 1
    bump_version(p, user)
    p.save()
    EventRepository.record(p.client, "readings_reviewed", f"Guardó la revisión de {n} vehículos", user, preliquidation=p)
    return p


def build_summary(p: Preliquidation, a: dict) -> dict:
    """Amounts frozen at approval (JSON-safe)."""
    return {
        "period": p.period,
        "from": p.date_from.isoformat(),
        "to": p.date_to.isoformat(),
        "source": p.source,
        "lines": [
            {
                "id": line["id"],
                "label": line["label"],
                "tires": line["tires"],
                "tireKm": int(line["tireKm"]),
                "measuredTireKm": int(line["measuredTireKm"]),
                "rate": str(line["rate"]) if line["rate"] is not None else None,
                "subtotal": E.pesos(line["subtotal"]),
            }
            for line in a["lines"]
        ],
        "fleetTires": a["fleetTires"],
        "fleetTireKm": int(a["fleetTireKm"]),
        "fleetAvgKm": float(round(a["fleetAvgKm"], 2)),
        "tableRow": a["tableRow"],
        "totalKm": int(a["totalKm"]),
        "vehicles": a["vehicles"],
        "billedVehicles": a["billedVehicles"],
        "takeOrPay": a["takeOrPay"],
        "takeOrPayKm": int(a["takeOrPayKm"]),
        "billedAvgKm": float(round(a["billedAvgKm"], 2)),
        "softwareShare": float(a["softwareShare"]),
        **{
            key: E.pesos(a[key])
            for key in (
                "subtotal",
                "software",
                "cpk",
                "vat",
                "total",
                "withholding",
                "ica",
                "vatWithholding",
                "net",
            )
        },
        "terms": {key: str(val) for key, val in p.client.terms().items()},
        "vehicleRows": [
            {
                "plate": row["plate"],
                "type": row["type"],
                "km": str(row["billableKm"]),
                "action": row["action"],
                "noData": row["km"] is None,
                "tires": row["tiresByLine"],
            }
            for row in a["rows"]
        ],
        "steps": a["steps"],
        "rates": {str(line.pk): line.rates for line in p.client.lines.all()},
    }


@transaction.atomic
def submit(p: Preliquidation, user, version=None) -> Preliquidation:
    p = PreliquidationRepository.get_locked(p.pk)
    _require_editable(p)
    check_version(p, version)
    a = analysis(p)
    bad = [c["label"] for c in checks(p, a) if not c["ok"]]
    if bad:
        raise BusinessError(f"Antes de enviar a aprobación: {', '.join(bad)}.")
    p.status, p.submitted_by, p.submitted_at = "review", user, timezone.now()
    bump_version(p, user)
    p.save()
    EventRepository.record(
        p.client,
        "submitted",
        f"Envió a aprobación por {format_cop(build_summary(p, a)['total'])}",
        user,
        preliquidation=p,
    )
    return p


@transaction.atomic
def approve(p: Preliquidation, user, version=None) -> Preliquidation:
    p = PreliquidationRepository.get_locked(p.pk)
    if p.status != "review":
        raise BusinessError("Solo se aprueba una preliquidación enviada a aprobación.")
    check_version(p, version)
    if setting("SEPARATE_APPROVER") and p.submitted_by_id == user.pk:
        raise BusinessError("Quien envió la preliquidación no puede aprobarla: debe hacerlo otra persona.")
    a = analysis(p)
    bad = [c["label"] for c in checks(p, a) if not c["ok"]]
    if bad:
        raise BusinessError(f"La preliquidación ya no cumple: {', '.join(bad)}. Devuélvela para corregirla.")
    p.summary = build_summary(p, a)
    p.status, p.approved_by, p.approved_at = "approved", user, timezone.now()
    bump_version(p, user)
    p.save()
    EventRepository.record(p.client, "approved", f"Aprobó por {format_cop(p.summary['total'])}", user, preliquidation=p)
    _emit_approved(p)
    return p


@transaction.atomic
def return_to_draft(p: Preliquidation, user, comment: str, version=None) -> Preliquidation:
    p = PreliquidationRepository.get_locked(p.pk)
    if p.status != "review":
        raise BusinessError("Solo se devuelve una preliquidación en aprobación.")
    check_version(p, version)
    if not comment.strip():
        raise BusinessError("Escribe qué hay que corregir.")
    p.status = "returned"
    bump_version(p, user)
    p.save()
    EventRepository.record(p.client, "returned", f"Devolvió: {comment.strip()}", user, preliquidation=p)
    return p


@transaction.atomic
def reopen(p: Preliquidation, user, comment: str, version=None) -> Preliquidation:
    p = PreliquidationRepository.get_locked(p.pk)
    if p.status != "approved":
        raise BusinessError("Solo se reabre una preliquidación aprobada.")
    check_version(p, version)
    if not comment.strip():
        raise BusinessError("Escribe el motivo para reabrir.")
    p.status, p.summary, p.approved_by, p.approved_at = "draft", None, None, None
    bump_version(p, user)
    p.save()
    EventRepository.record(p.client, "reopened", f"Reabrió: {comment.strip()}", user, preliquidation=p)
    return p


def _emit_approved(p: Preliquidation) -> None:
    """Outbox event for the electronic invoicing system (see docs/events/billing.preliquidation_approved.v1.md)."""
    c, s = p.client, p.summary
    info = period_info(c, p.period)
    payload = {
        "occurredAt": timezone.now().isoformat(),
        "preliquidation": {"id": p.pk, "period": p.period, "from": s["from"], "to": s["to"], "source": p.source},
        "client": {
            "id": c.pk,
            "name": c.name,
            "taxId": c.tax_id,
            "invoiceEmail": c.invoice_email,
            "purchaseOrder": c.po_number if c.po_required else "",
            "costCenter": c.cost_center,
            "notes": c.invoice_notes,
        },
        "issueDate": info["issue"].isoformat(),
        "dueDate": info["due"].isoformat(),
        "lines": s["lines"],
        "fleetAvgKm": s["fleetAvgKm"],
        "tableRow": s["tableRow"],
        "takeOrPay": s.get("takeOrPay", False),
        "takeOrPayKm": s.get("takeOrPayKm", 0),
        "billedAvgKm": s.get("billedAvgKm", s["fleetAvgKm"]),
        "amounts": {
            k: s[k]
            for k in ("subtotal", "cpk", "software", "vat", "total", "withholding", "ica", "vatWithholding", "net")
        },
        "vatRate": str(c.vat_rate),
    }
    EventRepository.create_outbox_event(event_type=PRELIQUIDATION_APPROVED, version=1, payload=payload)


def overview(period: str) -> list[dict]:
    """One row per client that bills (or could bill) in the month, for the billing list."""
    out = []
    preliqs = PreliquidationRepository.list_for_period(period)
    for c in ClientRepository.list_non_terminated():
        p = preliqs.get(c.pk)
        row = {"client": c, "preliquidation": p, "total": None, "counts": None}
        if p and p.status == "approved" and p.summary:
            row["total"] = p.summary["total"]
        elif p:
            a = analysis(p)
            row["total"], row["counts"] = E.pesos(a["total"]), a["count"]
        out.append(row)
    out.sort(key=lambda r: (r["client"].status != "active", r["client"].name.lower()))
    return out


def build_preliquidation_detail_data(preliquidation: Preliquidation, user=None) -> dict:
    """Assembles all domain calculations and related queries required to serialize a preliquidation."""
    from . import breakdown_service

    client = preliquidation.client
    analysis_data = analysis(preliquidation)
    days = (preliquidation.date_to - preliquidation.date_from).days + 1
    return {
        "preliquidation": preliquidation,
        "period_info": period_info(client, preliquidation.period),
        "analysis": analysis_data,
        "checks": checks(preliquidation, analysis_data),
        "days": days,
        "gps_available": gps.provider() is not None,
        "can_approve": bool(user and user.has_perm("billing.approve_preliquidation")),
        "history": list(EventRepository.preliquidation_history(preliquidation)),
        "breakdown_recipients": breakdown_service.breakdown_recipients(client),
        "last_breakdown_event": EventRepository.latest_for_preliquidation(
            preliquidation, "breakdown_sent"
        ),
        "last_auto_close_event": EventRepository.latest_for_preliquidation(
            preliquidation, "auto_close"
        ),
    }
