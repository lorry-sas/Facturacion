"""Business rules of the clients and billing module. Views stay thin; everything that changes data is here."""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from quoting.clock import local_today
from quoting.models import IntegrationEvent, Quote
from quoting.validators import format_nit, parse_nit

from . import engine as E
from . import breakdown, fleet, gps, tabular
from .conf import setting
from .models import BillingEvent, Client, KmReading, Preliquidation, TariffLine, Vehicle

PRELIQUIDATION_APPROVED = "billing.preliquidation_approved"
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class BusinessError(Exception):
    """A rule prevents the action; the message is shown to the user (Spanish)."""


class Conflict(BusinessError):
    """Someone else changed the record since the user loaded it."""


def record(client: Client, action: str, message: str, user=None, preliquidation=None, details=None) -> None:
    BillingEvent.objects.create(client=client, preliquidation=preliquidation, action=action, message=message[:300],
                                user=user, details=details or {})


def check_version(obj, version) -> None:
    if version is not None and int(version) != obj.version:
        raise Conflict("Otra persona guardó cambios mientras editabas. Recarga para ver la versión actual.")


def _bump(obj, user) -> None:
    obj.version += 1
    obj.updated_by = user
    obj.updated_at = timezone.now()


# ---------- clients ----------


def engine_lines(client: Client) -> list[dict]:
    return [x.engine_values() for x in client.lines.all()]


def engine_vehicles(client: Client) -> list[dict]:
    return [v.engine_values() for v in client.vehicles.all()]


def estimate(client: Client) -> dict:
    return E.estimate(client.terms(), engine_lines(client))


def readiness(client: Client) -> dict:
    """What is missing before billing can start (same checklist the commercial team uses)."""
    lines = list(client.lines.all())
    vehicles = list(client.vehicles.all())
    steps = E.km_steps(client.km_from, client.km_to, client.km_step)
    active = [x for x in lines if x.tires > 0]
    missing = sum(1 for x in active for k in steps if E.rate_at(x.rates, k) is None)
    contacts = client.contacts or {}
    billing_contact = contacts.get("billing") or {}
    checks = [
        ("Razón social y NIT", bool(client.name.strip() and parse_nit(client.tax_id)),
         "Completa la razón social y el NIT con dígito de verificación."),
        ("Contacto de facturación", bool((billing_contact.get("name") or "").strip() and EMAIL.match(billing_contact.get("email") or "")),
         "Nombre y correo de quien recibe la factura."),
        ("Correo de factura electrónica", bool(EMAIL.match(client.invoice_email or "")), "Correo de recepción registrado ante la DIAN."),
        ("Fecha de inicio del servicio", client.start_date is not None, "Fecha de la inspección inicial: desde ahí corre el primer periodo."),
        ("Tabla de escalas", len(steps) > 1, "Rango de km y saltos de la tabla."),
        ("Flota en el servicio", bool(active) and all(x.km_per_month > 0 for x in active),
         "Al menos una línea de tarifa con llantas y km promedio al mes."),
        ("Tarifas completas", bool(active) and missing == 0,
         f"Faltan {missing} tarifas en la tabla." if missing else "Una tarifa por cada fila y línea."),
        ("Flota por vehículo", bool(vehicles) and all(E.vehicle_tires(v.engine_values()) > 0 for v in vehicles),
         "Hay vehículos sin llantas asignadas." if vehicles else "Registra los vehículos y sus llantas para convertir km en km-llanta."),
        ("Condiciones de pago", client.invoice_days > 0 and client.payment_days > 0 and client.suspension_days > 0,
         "Días de emisión, plazo de pago y suspensión por mora."),
    ]
    if client.scheme == "preferential":
        checks.append(("Aprobación de Finanzas para el esquema preferencial", client.finance_approved_scheme,
                       "La porción de software sin IVA requiere aprobación de Finanzas."))
    if client.po_required:
        checks.append(("Orden de compra", bool(client.po_number.strip()), "El cliente exige orden de compra en la factura."))
    warnings = []
    rising = [x.label for x in active if _rises(x.rates, steps)]
    if rising:
        warnings.append(("Tarifas que suben con el kilometraje", f"Revisa {', '.join(rising)}: la tarifa debería bajar a mayor uso."))
    if vehicles:
        assigned: dict[str, int] = {}
        for v in vehicles:
            for k, n in v.tires.items():
                assigned[str(k)] = assigned.get(str(k), 0) + int(n)
        diff = [f"{x.label}: {assigned.get(str(x.pk), 0)} asignadas de {x.tires}" for x in active if assigned.get(str(x.pk), 0) != x.tires]
        if diff:
            warnings.append(("Llantas por vehículo distintas a las contratadas", "; ".join(diff)))
    if not ((contacts.get("operations") or {}).get("name") or "").strip():
        warnings.append(("Encargado de la operación", "El contrato exige nombrar un encargado; no bloquea la facturación."))
    ok = sum(1 for c in checks if c[1])
    return {"checks": [{"label": a, "ok": b, "hint": c} for a, b, c in checks],
            "warnings": [{"label": a, "hint": b} for a, b in warnings],
            "ok": ok, "total": len(checks), "ready": ok == len(checks)}


def _rises(rates: dict, steps: list[int]) -> bool:
    values = [r for r in (E.rate_at(rates, k) for k in steps) if r is not None]
    return any(b > a for a, b in zip(values, values[1:]))


def normalize_tax_id(text: str) -> str:
    nit = parse_nit(text)
    if not nit:
        raise BusinessError("El NIT no es válido: escríbelo con su dígito de verificación (por ejemplo 900.123.456-8).")
    return format_nit(*nit)


@transaction.atomic
def save_client(data: dict, user, client: Client | None = None) -> Client:
    """``data``: validated serializer data. ``lines`` (if present) replaces the tariff lines; vehicles keep their
    tires for lines that survive (matched by id)."""
    lines = data.pop("lines", None)
    version = data.pop("version", None)
    if "tax_id" in data:
        data["tax_id"] = normalize_tax_id(data["tax_id"])
        dup = Client.objects.filter(tax_id=data["tax_id"]).exclude(pk=client.pk if client else None)
        if dup.exists():
            raise BusinessError(f"Ya existe un cliente con el NIT {data['tax_id']}.")
    creating = client is None
    if creating:
        client = Client(created_by=user, updated_by=user)
    else:
        check_version(client, version)
        if client.status == "terminated":
            raise BusinessError("El cliente está terminado; sus condiciones ya no se pueden cambiar.")
        if client.status == "active":
            locked = {"tax_id", "start_date", "cutoff"} & {k for k, v in data.items() if getattr(client, k) != v}
            if locked:
                raise BusinessError("Con la facturación activa no se cambian el NIT, la fecha de inicio ni el corte.")
        _bump(client, user)
    for k, v in data.items():
        setattr(client, k, v)
    client.save()
    if lines is not None:
        _replace_lines(client, lines)
    record(client, "created" if creating else "updated", "Creó el cliente" if creating else "Guardó cambios", user)
    return client


def _replace_lines(client: Client, lines: list[dict]) -> None:
    keep = []
    for i, x in enumerate(lines):
        rates = {str(int(k)): str(Decimal(str(v))) for k, v in (x.get("rates") or {}).items() if v not in (None, "") and Decimal(str(v)) > 0}
        values = {"position": i, "size": x.get("size", ""), "kind": x.get("kind", ""), "tires": x.get("tires", 0),
                  "km_per_month": x.get("km_per_month", 0), "rates": rates}
        line = client.lines.filter(pk=x.get("id")).first() if x.get("id") else None
        if line:
            for k, v in values.items():
                setattr(line, k, v)
            line.save()
        else:
            line = TariffLine.objects.create(client=client, **values)
        keep.append(line.pk)
    client.lines.exclude(pk__in=keep).delete()
    valid = {str(k) for k in keep}
    for v in client.vehicles.all():
        tires = {k: n for k, n in v.tires.items() if k in valid}
        if tires != v.tires:
            v.tires = tires
            v.save(update_fields=["tires"])


@transaction.atomic
def set_vehicles(client: Client, vehicles: list[dict], user, version=None, origin: str = "", synced: bool = False) -> dict:
    """Replaces the fleet. Each vehicle: ``{plate, vehicle_type, tires: {line id: count}}``. ``synced``: the
    vehicles come from Lorry Control Center (records the time of the sync)."""
    check_version(client, version)
    valid = {str(x.pk) for x in client.lines.all()}
    seen, clean = set(), []
    for v in vehicles:
        p = tabular.plate(v.get("plate"))
        if not p:
            raise BusinessError("Hay un vehículo sin placa.")
        if p in seen:
            raise BusinessError(f"La placa {p} está repetida.")
        seen.add(p)
        tires = {}
        for k, n in (v.get("tires") or {}).items():
            if str(k) not in valid:
                raise BusinessError(f"{p}: la línea de tarifa {k} no existe en este cliente.")
            n = int(n or 0)
            if n < 0 or n > 60:
                raise BusinessError(f"{p}: el número de llantas debe estar entre 0 y 60.")
            if n:
                tires[str(k)] = n
        clean.append((p, (v.get("vehicle_type") or "")[:40], tires))
    existing = {v.plate: v for v in client.vehicles.all()}
    for p, t, tires in clean:
        if p in existing:
            v = existing.pop(p)
            if v.vehicle_type != t or v.tires != tires:
                v.vehicle_type, v.tires = t, tires
                v.save()
        else:
            Vehicle.objects.create(client=client, plate=p, vehicle_type=t, tires=tires)
    removed = len(existing)
    Vehicle.objects.filter(pk__in=[v.pk for v in existing.values()]).delete()
    _bump(client, user)
    fields = ["version", "updated_by", "updated_at"]
    if synced:
        client.fleet_synced_at = timezone.now()
        fields.append("fleet_synced_at")
    client.save(update_fields=fields)
    record(client, "fleet", f"Actualizó la flota{f' desde {origin}' if origin else ''}: {len(clean)} vehículos", user,
           details={"vehicles": len(clean), "removed": removed})
    return {"vehicles": len(clean), "removed": removed}


def fleet_provider_info() -> dict:
    p = fleet.provider()
    return {"available": p is not None, "name": p.name if p else "", "simulated": bool(p and p.simulated)}


def fleet_from_lcc(client: Client) -> dict:
    """Fleet as Lorry Control Center reports it, mapped to the client's tariff lines, and what changes against the
    current fleet. Nothing is saved: the user checks it and saves it (source "lcc")."""
    p = fleet.provider()
    if p is None:
        raise BusinessError("La integración con Lorry Control Center no está configurada en este entorno.")
    lines = list(client.lines.all())
    if not lines:
        raise BusinessError("Primero registra las líneas de tarifa del cliente: cada llanta se asigna a una de ellas.")
    try:
        raw = p.fetch(client)
    except fleet.FleetError as e:
        raise BusinessError(str(e))
    mapped = fleet.map_fleet(lines, raw)
    current = {v.plate: v for v in client.vehicles.all()}
    new = {v["plate"]: v for v in mapped["vehicles"]}
    changed = [pl for pl, v in new.items() if pl in current
               and (current[pl].tires != v["tires"] or current[pl].vehicle_type != v["vehicle_type"])]
    return {**mapped, "provider": p.name, "simulated": p.simulated,
            "added": sorted(set(new) - set(current)), "removed": sorted(set(current) - set(new)), "changed": sorted(changed)}


def sync_fleet(client: Client, user, dry_run: bool = False) -> dict:
    """Replaces the fleet with Lorry Control Center's (for the scheduled sync). Tires without a tariff line are
    left out and reported."""
    preview = fleet_from_lcc(client)
    if not dry_run:
        result = set_vehicles(client, preview["vehicles"], user, origin=preview["provider"], synced=True)
        preview["removedCount"] = result["removed"]
    return preview


def fleet_template(client: Client) -> bytes:
    lines = list(client.lines.all())
    rows = [["placa", "tipo_vehiculo", *[x.label for x in lines]]]
    vehicles = list(client.vehicles.all()) or [Vehicle(plate="ABC123", vehicle_type="Tractocamión", tires={})]
    for v in vehicles:
        rows.append([v.plate, v.vehicle_type, *[v.tires.get(str(x.pk), "") for x in lines]])
    return tabular.to_csv(rows)


def parse_fleet(client: Client, rows: list[list[str]]) -> list[dict]:
    """Fleet file: ``placa``, optional ``tipo_vehiculo`` and one column per tariff line (named as in the template)."""
    if len(rows) < 2:
        raise BusinessError("El archivo no tiene filas de vehículos.")
    lines = list(client.lines.all())
    head = [tabular.header_key(h) for h in rows[0]]
    ip = next((i for i, h in enumerate(head) if h in tabular.KM_COLUMNS["plate"]), None)
    it = next((i for i, h in enumerate(head) if h in ("tipo", "tipo_vehiculo", "clase", "clase_vehiculo")), None)
    if ip is None:
        raise BusinessError("Falta la columna placa.")
    cols = [head.index(tabular.header_key(x.label)) if tabular.header_key(x.label) in head else None for x in lines]
    if all(c is None for c in cols):
        raise BusinessError("No encontré columnas con los nombres de las líneas de tarifa. Descarga la plantilla y úsala.")
    out = {}
    for r in rows[1:]:
        p = tabular.plate(r[ip] if ip < len(r) else "")
        if not p:
            continue
        tires = {}
        for x, c in zip(lines, cols):
            n = tabular.number(r[c]) if c is not None and c < len(r) else None
            if n and n > 0:
                tires[str(x.pk)] = int(n)
        out[p] = {"plate": p, "vehicle_type": (r[it] if it is not None and it < len(r) else "").strip(), "tires": tires}
    return list(out.values())


@transaction.atomic
def create_from_quote(quote: Quote, user) -> Client:
    """Client from the offer the client accepted: tariff table and contract terms as frozen at acceptance."""
    acceptance = getattr(quote, "acceptance", None)
    if acceptance is None:
        raise BusinessError("La cotización no tiene una oferta aceptada por el cliente.")
    if Client.objects.filter(quote=quote).exists():
        raise BusinessError("Esta cotización ya tiene un cliente creado.")
    tax_id = normalize_tax_id(acceptance.tax_id)
    if Client.objects.filter(tax_id=tax_id).exists():
        raise BusinessError(f"Ya existe un cliente con el NIT {tax_id}.")
    snap = acceptance.offer_snapshot
    terms = snap.get("contractTerms") or {}
    onboarding = getattr(quote, "onboarding", None)
    contacts = {
        "operations": {"name": acceptance.acceptor_name, "title": acceptance.acceptor_title,
                       "phone": acceptance.acceptor_phone, "email": acceptance.acceptor_email},
        "billing": {"name": "", "title": "", "phone": "", "email": ""},
        "collections": {"name": "", "title": "", "phone": "", "email": ""},
    }
    client = Client.objects.create(
        name=acceptance.company_name, tax_id=tax_id, quote=quote, sales_rep=quote.created_by,
        city=(onboarding.company_city if onboarding else "") or (quote.inputs.get("city") or ""),
        address=onboarding.company_address if onboarding else "", contacts=contacts,
        scheme="preferential" if snap.get("preferential") else "standard",
        software_pct=snap.get("softwarePct") or 20, vat_rate=snap.get("vatRate") or 19,
        term_months=terms.get("termMonths") or 36, renewal_months=terms.get("renewalMonths") or 12,
        invoice_days=terms.get("invoiceDays") or 10, payment_days=terms.get("paymentDays") or 30,
        suspension_days=terms.get("suspensionDays") or 40, reinstall_fee=terms.get("reinstallFee") or 0,
        gps_penalty=terms.get("gpsPenalty") or 0, penalty_pct=terms.get("penaltyPct") or 0,
        take_or_pay_km=int(terms.get("takeOrPayKm") or 0),
        km_from=snap.get("kmFrom") or 2000, km_to=snap.get("kmTo") or 10000, km_step=snap.get("kmStep") or 1000,
        created_by=user, updated_by=user,
    )
    kinds = {"Original": "original", "Reencauche": "retread"}
    for i, line in enumerate(snap.get("lines") or []):
        TariffLine.objects.create(
            client=client, position=i, size="" if line.get("size") == "Flota completa" else line.get("size") or "",
            kind=kinds.get(line.get("kindLabel"), ""), tires=line.get("tires") or 0,
            km_per_month=line.get("kmPerMonth") or 0,
            rates={str(int(row[0])): str(Decimal(str(row[1]))) for row in line.get("rows") or []})
    record(client, "created", f"Creó el cliente desde la oferta aceptada {quote.number}", user,
           details={"quote": quote.number, "offerHash": acceptance.offer_hash})
    return client


def accepted_quotes_without_client():
    return (Quote.objects.filter(acceptance__isnull=False, billing_client__isnull=True)
            .select_related("acceptance").order_by("-acceptance__accepted_at"))


STATUS_CHANGES = {"suspended": ("active",), "active": ("suspended",), "terminated": ("active", "suspended", "draft", "review")}


@transaction.atomic
def activate(client: Client, user) -> Client:
    if client.status == "active":
        raise BusinessError("El cliente ya está facturando.")
    if client.status not in ("draft", "review"):
        raise BusinessError("Solo un cliente en borrador o en revisión puede iniciar la facturación.")
    r = readiness(client)
    if not r["ready"]:
        missing = ", ".join(c["label"] for c in r["checks"] if not c["ok"])
        raise BusinessError(f"Faltan condiciones para iniciar la facturación: {missing}.")
    client.status, client.billing_started_on = "active", client.start_date
    client.activated_by, client.activated_at = user, timezone.now()
    _bump(client, user)
    client.save()
    record(client, "activated", f"Inició la facturación desde el {client.start_date:%d/%m/%Y}", user)
    return client


@transaction.atomic
def change_status(client: Client, status: str, user, note: str = "") -> Client:
    if status == "review":
        if client.status != "draft":
            raise BusinessError("Solo un cliente en borrador puede pasar a revisión.")
    elif client.status not in STATUS_CHANGES.get(status, ()):
        raise BusinessError("Ese cambio de estado no es posible.")
    if status in ("suspended", "terminated") and not note.strip():
        raise BusinessError("Escribe el motivo del cambio.")
    client.status = status
    _bump(client, user)
    client.save()
    record(client, "status", f"Cambió el estado a {client.get_status_display()}{f': {note.strip()}' if note.strip() else ''}", user)
    return client


# ---------- preliquidations ----------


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
    found = Preliquidation.objects.filter(client=client, period=period).first()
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
    p = Preliquidation.objects.create(client=client, period=period, source=source_of(client), date_from=info["from"],
                                      date_to=info["to"], created_by=user, updated_by=user)
    record(client, "preliquidation_opened", f"Abrió la preliquidación {period}", user, preliquidation=p)
    return p


def _readings(p: Preliquidation | None) -> list[dict]:
    return [r.engine_values() for r in p.readings.all()] if p else []


def analysis(p: Preliquidation) -> dict:
    client = p.client
    history = [_readings(x) for x in Preliquidation.objects.filter(client=client, status="approved", period__lt=p.period)
               .order_by("-period")[:3]]
    previous = Preliquidation.objects.filter(client=client, period=E.shift_period(p.period, -1)).first()
    info = {"period": p.period, "from": p.date_from, "to": p.date_to, "days": (p.date_to - p.date_from).days + 1}
    return E.analyze(period=info, source=p.source, terms=client.terms(), lines=engine_lines(client),
                     vehicles=engine_vehicles(client), readings=_readings(p), history=history,
                     previous=_readings(previous))


def checks(p: Preliquidation, a: dict) -> list[dict]:
    return [
        {"label": "Flota por vehículo registrada", "ok": a["vehicles"] > 0,
         "hint": "Registra los vehículos en la ficha del cliente."},
        {"label": "Kilómetros cargados", "ok": a["count"]["withData"] > 0,
         "hint": "Trae los km del GPS." if p.source == "gps" else "Carga el archivo de kilómetros."},
        {"label": "Alertas críticas resueltas", "ok": a["count"]["pending"] == 0,
         "hint": f"{a['count']['pending']} vehículos con alerta crítica sin acción y motivo."},
        {"label": "Tarifas para la fila aplicada", "ok": a["missingRates"] == 0,
         "hint": "Falta la tarifa de la fila aplicada en alguna línea; complétala en la ficha del cliente."},
        {"label": "Valor a facturar", "ok": a["subtotal"] > 0, "hint": "La preliquidación no tiene valor a facturar."},
    ]


def _require_editable(p: Preliquidation) -> None:
    if not p.editable:
        raise BusinessError("La preliquidación está en aprobación o aprobada: no se puede modificar. "
                            "Devuélvela o reábrela para hacer cambios.")


@transaction.atomic
def load_readings(p: Preliquidation, readings: list[dict], user, origin: str, meta: dict | None = None,
                  version=None) -> Preliquidation:
    """Replaces the month's km. The reviewer's decisions are kept for plates that come again."""
    _require_editable(p)
    check_version(p, version)
    old = {r.plate: r for r in p.readings.all()}
    p.readings.all().delete()

    def pos(x):
        return None if x is None or x < 0 else x

    KmReading.objects.bulk_create([KmReading(
        preliquidation=p, plate=r["plate"], km=r.get("km"), odometer_start=r.get("odometerStart"),
        odometer_end=r.get("odometerEnd"), days=pos(r.get("days")), no_signal_days=pos(r.get("noSignalDays")),
        max_day_km=pos(r.get("maxDayKm")), note=(r.get("note") or "")[:160],
        action=old[r["plate"]].action if r["plate"] in old else "measured",
        reason=old[r["plate"]].reason if r["plate"] in old else "",
        adjusted_km=old[r["plate"]].adjusted_km if r["plate"] in old else None,
    ) for r in readings])
    p.load = {"origin": origin, "rows": len(readings), "at": timezone.now().isoformat(), "by": user.pk if user else None,
              **(meta or {})}
    _bump(p, user)
    p.save()
    record(p.client, "km_loaded", f"Cargó km {origin}: {len(readings)} placas", user, preliquidation=p,
           details={"rows": len(readings), **(meta or {})})
    return p


def fetch_gps(p: Preliquidation, user, version=None) -> Preliquidation:
    prov = gps.provider()
    if prov is None:
        raise BusinessError("La integración con la plataforma GPS no está configurada. Carga el reporte de km "
                            "que exporta la plataforma GPS.")
    plates = list(p.client.vehicles.values_list("plate", flat=True))
    if not plates:
        raise BusinessError("El cliente no tiene vehículos registrados.")
    try:
        rows = prov.fetch(p.client, plates, p.date_from, p.date_to)
    except gps.GpsError as e:
        raise BusinessError(f"La plataforma GPS respondió con un error: {e}")
    readings = [{"plate": tabular.plate(r["plate"]), "km": r.get("km"), "days": r.get("days"),
                 "noSignalDays": r.get("noSignalDays"), "maxDayKm": r.get("maxDayKm")} for r in rows if tabular.plate(r.get("plate"))]
    return load_readings(p, readings, user, f"del {prov.name}", {"simulated": prov.simulated}, version=version)


def km_template(p: Preliquidation) -> bytes:
    """Manual load file with the fleet's plates and the starting odometer from the previous month's closing."""
    prev = Preliquidation.objects.filter(client=p.client, period=E.shift_period(p.period, -1)).first()
    ends = {r.plate: r.odometer_end for r in prev.readings.all()} if prev else {}
    rows = [["placa", "odometro_inicial", "odometro_final", "km_recorridos", "observacion"]]
    for v in p.client.vehicles.all():
        rows.append([v.plate, ends.get(v.plate) if ends.get(v.plate) is not None else "", "", "", ""])
    return tabular.to_csv(rows)


@transaction.atomic
def update_readings(p: Preliquidation, changes: list[dict], user, version=None) -> Preliquidation:
    """Reviewer decisions per plate: ``{plate, action, reason, adjustedKm}``."""
    _require_editable(p)
    check_version(p, version)
    by_plate = {r.plate: r for r in p.readings.all()}
    fleet = set(p.client.vehicles.values_list("plate", flat=True))
    n = 0
    for c in changes:
        plate = tabular.plate(c.get("plate"))
        if plate not in fleet:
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
    _bump(p, user)
    p.save()
    record(p.client, "readings_reviewed", f"Guardó la revisión de {n} vehículos", user, preliquidation=p)
    return p


def _summary(p: Preliquidation, a: dict) -> dict:
    """Amounts frozen at approval (JSON-safe)."""
    money = lambda x: E.pesos(x)
    return {
        "period": p.period, "from": p.date_from.isoformat(), "to": p.date_to.isoformat(), "source": p.source,
        "lines": [{"id": x["id"], "label": x["label"], "tires": x["tires"], "tireKm": int(x["tireKm"]),
                   "measuredTireKm": int(x["measuredTireKm"]), "rate": str(x["rate"]) if x["rate"] is not None else None, "subtotal": money(x["subtotal"])} for x in a["lines"]],
        "fleetTires": a["fleetTires"], "fleetTireKm": int(a["fleetTireKm"]), "fleetAvgKm": float(round(a["fleetAvgKm"], 2)),
        "tableRow": a["tableRow"], "totalKm": int(a["totalKm"]), "vehicles": a["vehicles"], "billedVehicles": a["billedVehicles"],
        "takeOrPay": a["takeOrPay"], "takeOrPayKm": int(a["takeOrPayKm"]), "billedAvgKm": float(round(a["billedAvgKm"], 2)),
        "softwareShare": float(a["softwareShare"]),
        **{k: money(a[k]) for k in ("subtotal", "software", "cpk", "vat", "total", "withholding", "ica", "vatWithholding", "net")},
        "terms": {k: str(v) for k, v in p.client.terms().items()},
        # Detail for the client's breakdown, frozen with the amounts.
        "vehicleRows": [{"plate": r["plate"], "type": r["type"], "km": str(r["billableKm"]), "action": r["action"],
                      "noData": r["km"] is None, "tires": r["tiresByLine"]} for r in a["rows"]],
        "steps": a["steps"],
        "rates": {str(x.pk): x.rates for x in p.client.lines.all()},
    }


@transaction.atomic
def submit(p: Preliquidation, user, version=None) -> Preliquidation:
    _require_editable(p)
    check_version(p, version)
    a = analysis(p)
    bad = [c["label"] for c in checks(p, a) if not c["ok"]]
    if bad:
        raise BusinessError(f"Antes de enviar a aprobación: {', '.join(bad)}.")
    p.status, p.submitted_by, p.submitted_at = "review", user, timezone.now()
    _bump(p, user)
    p.save()
    record(p.client, "submitted", f"Envió a aprobación por {_cop(_summary(p, a)['total'])}", user, preliquidation=p)
    return p


@transaction.atomic
def approve(p: Preliquidation, user, version=None) -> Preliquidation:
    if p.status != "review":
        raise BusinessError("Solo se aprueba una preliquidación enviada a aprobación.")
    check_version(p, version)
    if setting("SEPARATE_APPROVER") and p.submitted_by_id == user.pk:
        raise BusinessError("Quien envió la preliquidación no puede aprobarla: debe hacerlo otra persona.")
    a = analysis(p)
    bad = [c["label"] for c in checks(p, a) if not c["ok"]]
    if bad:
        raise BusinessError(f"La preliquidación ya no cumple: {', '.join(bad)}. Devuélvela para corregirla.")
    p.summary = _summary(p, a)
    p.status, p.approved_by, p.approved_at = "approved", user, timezone.now()
    _bump(p, user)
    p.save()
    record(p.client, "approved", f"Aprobó por {_cop(p.summary['total'])}", user, preliquidation=p)
    _emit_approved(p)
    return p


@transaction.atomic
def return_to_draft(p: Preliquidation, user, comment: str, version=None) -> Preliquidation:
    if p.status != "review":
        raise BusinessError("Solo se devuelve una preliquidación en aprobación.")
    check_version(p, version)
    if not comment.strip():
        raise BusinessError("Escribe qué hay que corregir.")
    p.status = "returned"
    _bump(p, user)
    p.save()
    record(p.client, "returned", f"Devolvió: {comment.strip()}", user, preliquidation=p)
    return p


@transaction.atomic
def reopen(p: Preliquidation, user, comment: str, version=None) -> Preliquidation:
    if p.status != "approved":
        raise BusinessError("Solo se reabre una preliquidación aprobada.")
    check_version(p, version)
    if not comment.strip():
        raise BusinessError("Escribe el motivo para reabrir.")
    p.status, p.summary, p.approved_by, p.approved_at = "draft", None, None, None
    _bump(p, user)
    p.save()
    record(p.client, "reopened", f"Reabrió: {comment.strip()}", user, preliquidation=p)
    return p


def _emit_approved(p: Preliquidation) -> None:
    """Outbox event for the electronic invoicing system (see docs/events/billing.preliquidation_approved.v1.md)."""
    c, s = p.client, p.summary
    info = period_info(c, p.period)
    payload = {
        "occurredAt": timezone.now().isoformat(),
        "preliquidation": {"id": p.pk, "period": p.period, "from": s["from"], "to": s["to"], "source": p.source},
        "client": {"id": c.pk, "name": c.name, "taxId": c.tax_id, "invoiceEmail": c.invoice_email,
                   "purchaseOrder": c.po_number if c.po_required else "", "costCenter": c.cost_center,
                   "notes": c.invoice_notes},
        "issueDate": info["issue"].isoformat(), "dueDate": info["due"].isoformat(),
        "lines": s["lines"], "fleetAvgKm": s["fleetAvgKm"], "tableRow": s["tableRow"],
        "takeOrPay": s.get("takeOrPay", False), "takeOrPayKm": s.get("takeOrPayKm", 0), "billedAvgKm": s.get("billedAvgKm", s["fleetAvgKm"]),
        "amounts": {k: s[k] for k in ("subtotal", "cpk", "software", "vat", "total", "withholding", "ica", "vatWithholding", "net")},
        "vatRate": str(c.vat_rate),
    }
    event = IntegrationEvent(event_type=PRELIQUIDATION_APPROVED, version=1, payload=payload)
    event.payload["eventId"] = str(event.event_id)
    event.save()


def _cop(x: int) -> str:
    return "$ " + f"{x:,}".replace(",", ".")


def overview(period: str) -> list[dict]:
    """One row per client that bills (or could bill) in the month, for the billing list."""
    out = []
    preliqs = {p.client_id: p for p in Preliquidation.objects.filter(period=period).select_related("client")}
    for c in Client.objects.exclude(status="terminated").prefetch_related("lines", "vehicles"):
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


# ---------- invoice breakdown for the client ----------

def breakdown_data(p: Preliquidation) -> dict:
    """What the client's Excel breakdown shows. Approved: the figures frozen at approval. Otherwise a draft with
    the current figures."""
    c = p.client
    info = period_info(c, p.period)
    s = p.summary if p.status == "approved" else None
    if s and "vehicleRows" not in s:
        # Approved before the breakdown existed: rebuild the detail, only if it still gives the approved amount.
        a = analysis(p)
        if E.pesos(a["subtotal"]) != s["subtotal"]:
            raise BusinessError("Esta preliquidación se aprobó antes de existir el desglose y la flota o las tarifas "
                                "cambiaron desde entonces. Reábrela y apruébala de nuevo para generar el desglose.")
        s = {**_summary(p, a), **{k: s[k] for k in ("subtotal", "software", "cpk", "vat", "total")}}
    if s is None:
        s = _summary(p, analysis(p))
    lines = s["lines"]
    return {
        "client": {"name": c.name, "taxId": c.tax_id}, "period": p.period, "draft": p.status != "approved",
        "from": p.date_from, "to": p.date_to, "issue": info["issue"], "due": info["due"],
        "sourceLabel": "reportados por GPS" if p.source == "gps" else "reportados por el cliente",
        "vatRate": s["terms"].get("vatRate", str(c.vat_rate)), "softwareShare": s["softwareShare"],
        "lines": lines, "vehicles": s["vehicleRows"], "steps": s["steps"], "rates": s["rates"],
        "fleetAvgKm": s["fleetAvgKm"], "tableRow": s["tableRow"],
        "takeOrPay": s.get("takeOrPay", False), "takeOrPayKm": s.get("takeOrPayKm", 0),
        "amounts": {k: s[k] for k in ("subtotal", "software", "cpk", "vat", "total")},
    }


def breakdown_file(p: Preliquidation) -> tuple[str, bytes]:
    name = re.sub(r"[^\w .-]", " ", p.client.name).strip()[:60] or "cliente"
    return f"Desglose {p.period} {name}.xlsx", breakdown.build(breakdown_data(p))


def breakdown_recipients(client: Client) -> list[str]:
    """Default recipients: the client's billing contact (and collections, if different)."""
    out = []
    for role in ("billing", "collections"):
        email = ((client.contacts or {}).get(role) or {}).get("email", "").strip()
        if email and email.lower() not in [x.lower() for x in out]:
            out.append(email)
    return out


def send_breakdown(p: Preliquidation, user, to: list[str], message: str = "") -> Preliquidation:
    """E-mails the Excel breakdown of an approved preliquidation to the client."""
    from django.core.exceptions import ValidationError
    from django.core.mail import EmailMessage
    from django.core.validators import validate_email

    if p.status != "approved":
        raise BusinessError("El desglose se envía al cliente cuando la preliquidación está aprobada.")
    to = [x.strip() for x in to if x and x.strip()]
    if not to:
        raise BusinessError("Escribe al menos un correo del cliente.")
    if len(to) > 10:
        raise BusinessError("Máximo 10 destinatarios.")
    for email in to:
        try:
            validate_email(email)
        except ValidationError:
            raise BusinessError(f"El correo {email} no es válido.")
    name, content = breakdown_file(p)
    c, s = p.client, p.summary or {}
    label = breakdown.period_label(p.period)
    info = period_info(c, p.period)
    contact = ((c.contacts or {}).get("billing") or {}).get("name", "").strip()
    body = "\n".join(filter(lambda x: x is not None, [
        f"Hola{f' {contact}' if contact else ''},",
        "",
        f"Adjuntamos el desglose de la facturación de {label} de {c.name}: los kilómetros de cada vehículo, "
        "sus neumáticos, la tarifa aplicada y el total.",
        "",
        message.strip() if message.strip() else None,
        "" if message.strip() else None,
        f"Periodo: del {breakdown.long_date(p.date_from)} al {breakdown.long_date(p.date_to)}",
        f"Total con IVA: {_cop(s.get('total', 0))}",
        f"Fecha de emisión: {breakdown.long_date(info['issue'])} · Vence: {breakdown.long_date(info['due'])}",
        "",
        "La factura electrónica llegará por separado al correo registrado ante la DIAN.",
        "",
        "Lorry",
    ]))
    reply_to = setting("BREAKDOWN_REPLY_TO")
    email = EmailMessage(subject=f"Desglose de facturación {label} · {c.name}", body=body, to=to,
                         cc=list(setting("BREAKDOWN_CC") or []), reply_to=[reply_to] if reply_to else None)
    email.attach(name, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    try:
        email.send(fail_silently=False)
    except Exception:  # SMTP and network errors: nothing is recorded as sent
        raise BusinessError("No fue posible enviar el correo. Intenta de nuevo más tarde.")
    record(c, "breakdown_sent", f"Envió el desglose de {label} a {', '.join(to)}", user, preliquidation=p,
           details={"to": to, "file": name})
    return p
