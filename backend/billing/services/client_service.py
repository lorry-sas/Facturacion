"""Client commercial conditions, readiness checklist, quote onboarding and lifecycle transitions."""
from __future__ import annotations

import re
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from quoting.models import Quote
from quoting.validators import format_nit, parse_nit

from .. import engine as E
from ..models import Client, TariffLine
from ..repositories import ClientRepository, EventRepository
from .exceptions import BusinessError, bump_version, check_version

EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
STATUS_CHANGES = {
    "suspended": ("active",),
    "active": ("suspended",),
    "terminated": ("active", "suspended", "draft", "review"),
}


def engine_lines(client: Client) -> list[dict]:
    return [x.engine_values() for x in client.lines.all()]


def engine_vehicles(client: Client) -> list[dict]:
    return [v.engine_values() for v in client.vehicles.all()]


def estimate(client: Client) -> dict:
    return E.estimate(client.terms(), engine_lines(client))


def _rises(rates: dict, steps: list[int]) -> bool:
    values = [r for r in (E.rate_at(rates, k) for k in steps) if r is not None]
    return any(b > a for a, b in zip(values, values[1:]))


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
        (
            "Razón social y NIT",
            bool(client.name.strip() and parse_nit(client.tax_id)),
            "Completa la razón social y el NIT con dígito de verificación.",
        ),
        (
            "Contacto de facturación",
            bool((billing_contact.get("name") or "").strip() and EMAIL.match(billing_contact.get("email") or "")),
            "Nombre y correo de quien recibe la factura.",
        ),
        (
            "Correo de factura electrónica",
            bool(EMAIL.match(client.invoice_email or "")),
            "Correo de recepción registrado ante la DIAN.",
        ),
        (
            "Fecha de inicio del servicio",
            client.start_date is not None,
            "Fecha de la inspección inicial: desde ahí corre el primer periodo.",
        ),
        ("Tabla de escalas", len(steps) > 1, "Rango de km y saltos de la tabla."),
        (
            "Flota en el servicio",
            bool(active) and all(x.km_per_month > 0 for x in active),
            "Al menos una línea de tarifa con llantas y km promedio al mes.",
        ),
        (
            "Tarifas completas",
            bool(active) and missing == 0,
            f"Faltan {missing} tarifas en la tabla." if missing else "Una tarifa por cada fila y línea.",
        ),
        (
            "Flota por vehículo",
            bool(vehicles) and all(E.vehicle_tires(v.engine_values()) > 0 for v in vehicles),
            "Hay vehículos sin llantas asignadas."
            if vehicles
            else "Registra los vehículos y sus llantas para convertir km en km-llanta.",
        ),
        (
            "Condiciones de pago",
            client.invoice_days > 0 and client.payment_days > 0 and client.suspension_days > 0,
            "Días de emisión, plazo de pago y suspensión por mora.",
        ),
    ]
    if client.scheme == "preferential":
        checks.append((
            "Aprobación de Finanzas para el esquema preferencial",
            client.finance_approved_scheme,
            "La porción de software sin IVA requiere aprobación de Finanzas.",
        ))
    if client.po_required:
        checks.append((
            "Orden de compra",
            bool(client.po_number.strip()),
            "El cliente exige orden de compra en la factura.",
        ))
    warnings = []
    rising = [x.label for x in active if _rises(x.rates, steps)]
    if rising:
        warnings.append((
            "Tarifas que suben con el kilometraje",
            f"Revisa {', '.join(rising)}: la tarifa debería bajar a mayor uso.",
        ))
    if vehicles:
        assigned: dict[str, int] = {}
        for v in vehicles:
            for k, n in v.tires.items():
                assigned[str(k)] = assigned.get(str(k), 0) + int(n)
        diff = [
            f"{x.label}: {assigned.get(str(x.pk), 0)} asignadas de {x.tires}"
            for x in active
            if assigned.get(str(x.pk), 0) != x.tires
        ]
        if diff:
            warnings.append(("Llantas por vehículo distintas a las contratadas", "; ".join(diff)))
    if not ((contacts.get("operations") or {}).get("name") or "").strip():
        warnings.append((
            "Encargado de la operación",
            "El contrato exige nombrar un encargado; no bloquea la facturación.",
        ))
    ok = sum(1 for c in checks if c[1])
    return {
        "checks": [{"label": a, "ok": b, "hint": c} for a, b, c in checks],
        "warnings": [{"label": a, "hint": b} for a, b in warnings],
        "ok": ok,
        "total": len(checks),
        "ready": ok == len(checks),
    }


def normalize_tax_id(text: str) -> str:
    nit = parse_nit(text)
    if not nit:
        raise BusinessError("El NIT no es válido: escríbelo con su dígito de verificación (por ejemplo 900.123.456-8).")
    return format_nit(*nit)


def _prepare_lines_payload(lines: list[dict]) -> list[dict]:
    payload = []
    for i, x in enumerate(lines):
        rates = {
            str(int(k)): str(Decimal(str(v)))
            for k, v in (x.get("rates") or {}).items()
            if v not in (None, "") and Decimal(str(v)) > 0
        }
        payload.append({
            "id": x.get("id"),
            "position": i,
            "size": x.get("size", ""),
            "kind": x.get("kind", ""),
            "tires": x.get("tires", 0),
            "km_per_month": x.get("km_per_month", 0),
            "rates": rates,
        })
    return payload


@transaction.atomic
def save_client(data: dict, user, client: Client | None = None) -> Client:
    """``data``: validated serializer data. ``lines`` (if present) replaces the tariff lines; vehicles keep their
    tires for lines that survive (matched by id)."""
    lines = data.pop("lines", None)
    version = data.pop("version", None)
    if "tax_id" in data:
        data["tax_id"] = normalize_tax_id(data["tax_id"])
        if ClientRepository.exists_tax_id(data["tax_id"], exclude_pk=client.pk if client else None):
            raise BusinessError(f"Ya existe un cliente con el NIT {data['tax_id']}.")
    creating = client is None
    if creating:
        client = Client(created_by=user, updated_by=user)
    else:
        client = ClientRepository.get_locked(client.pk)
        check_version(client, version)
        if client.status == "terminated":
            raise BusinessError("El cliente está terminado; sus condiciones ya no se pueden cambiar.")
        if client.status == "active":
            locked = {"tax_id", "start_date", "cutoff"} & {k for k, v in data.items() if getattr(client, k) != v}
            if locked:
                raise BusinessError("Con la facturación activa no se cambian el NIT, la fecha de inicio ni el corte.")
        bump_version(client, user)
    for k, v in data.items():
        setattr(client, k, v)
    client.save()
    if lines is not None:
        ClientRepository.replace_lines(client, _prepare_lines_payload(lines))
    EventRepository.record(
        client,
        "created" if creating else "updated",
        "Creó el cliente" if creating else "Guardó cambios",
        user,
    )
    return client


@transaction.atomic
def create_from_quote(quote: Quote, user) -> Client:
    """Client from the offer the client accepted: tariff table and contract terms as frozen at acceptance."""
    acceptance = getattr(quote, "acceptance", None)
    if acceptance is None:
        raise BusinessError("La cotización no tiene una oferta aceptada por el cliente.")
    if ClientRepository.exists_for_quote(quote):
        raise BusinessError("Esta cotización ya tiene un cliente creado.")
    tax_id = normalize_tax_id(acceptance.tax_id)
    if ClientRepository.exists_tax_id(tax_id):
        raise BusinessError(f"Ya existe un cliente con el NIT {tax_id}.")
    snap = acceptance.offer_snapshot
    terms = snap.get("contractTerms") or {}
    onboarding = getattr(quote, "onboarding", None)
    contacts = {
        "operations": {
            "name": acceptance.acceptor_name,
            "title": acceptance.acceptor_title,
            "phone": acceptance.acceptor_phone,
            "email": acceptance.acceptor_email,
        },
        "billing": {"name": "", "title": "", "phone": "", "email": ""},
        "collections": {"name": "", "title": "", "phone": "", "email": ""},
    }
    client = ClientRepository.model.create(
        name=acceptance.company_name,
        tax_id=tax_id,
        quote=quote,
        sales_rep=quote.created_by,
        city=(onboarding.company_city if onboarding else "") or (quote.inputs.get("city") or ""),
        address=onboarding.company_address if onboarding else "",
        contacts=contacts,
        scheme="preferential" if snap.get("preferential") else "standard",
        software_pct=snap.get("softwarePct") or 20,
        vat_rate=snap.get("vatRate") or 19,
        term_months=terms.get("termMonths") or 36,
        renewal_months=terms.get("renewalMonths") or 12,
        invoice_days=terms.get("invoiceDays") or 10,
        payment_days=terms.get("paymentDays") or 30,
        suspension_days=terms.get("suspensionDays") or 40,
        reinstall_fee=terms.get("reinstallFee") or 0,
        gps_penalty=terms.get("gpsPenalty") or 0,
        penalty_pct=terms.get("penaltyPct") or 0,
        take_or_pay_km=int(terms.get("takeOrPayKm") or 0),
        km_from=snap.get("kmFrom") or 2000,
        km_to=snap.get("kmTo") or 10000,
        km_step=snap.get("kmStep") or 1000,
        created_by=user,
        updated_by=user,
    )
    kinds = {"Original": "original", "Reencauche": "retread"}
    for i, line in enumerate(snap.get("lines") or []):
        ClientRepository.line_model.create(
            client=client,
            position=i,
            size="" if line.get("size") == "Flota completa" else line.get("size") or "",
            kind=kinds.get(line.get("kindLabel"), ""),
            tires=line.get("tires") or 0,
            km_per_month=line.get("kmPerMonth") or 0,
            rates={str(int(row[0])): str(Decimal(str(row[1]))) for row in line.get("rows") or []},
        )
    EventRepository.record(
        client,
        "created",
        f"Creó el cliente desde la oferta aceptada {quote.number}",
        user,
        details={"quote": quote.number, "offerHash": acceptance.offer_hash},
    )
    return client


def accepted_quotes_without_client():
    return ClientRepository.accepted_quotes_without_client()


def contract_approved(quote: Quote) -> bool:
    onboarding = getattr(quote, "onboarding", None)
    if not onboarding:
        return False
    return any(contract.approvals.count() >= 2 for contract in onboarding.contracts.all())


def build_client_summary_data(client: Client) -> dict:
    return {
        "client": client,
        "readiness": readiness(client),
        "estimate": estimate(client),
    }


def build_client_detail_data(client: Client) -> dict:
    from . import fleet_service, preliquidation_service

    first_info = None
    if client.start_date:
        first_info = preliquidation_service.period_info(
            client, preliquidation_service.first_period(client)
        )
    return {
        "client": client,
        "readiness": readiness(client),
        "estimate": estimate(client),
        "fleet_provider": fleet_service.fleet_provider_info(),
        "first_period": first_info,
    }


@transaction.atomic
def activate(client: Client, user, version=None) -> Client:
    client = ClientRepository.get_locked(client.pk)
    check_version(client, version)
    if client.status == "active":
        raise BusinessError("El cliente ya está facturando.")
    if client.status not in ("draft", "review"):
        raise BusinessError("Solo un cliente en borrador o en revisión puede iniciar la facturación.")
    r = readiness(client)
    if not r["ready"]:
        missing = ", ".join(c["label"] for c in r["checks"] if not c["ok"])
        raise BusinessError(f"Faltan condiciones para iniciar la facturación: {missing}.")
    client.status = "active"
    client.billing_started_on = client.start_date
    client.activated_by = user
    client.activated_at = timezone.now()
    bump_version(client, user)
    client.save()
    EventRepository.record(client, "activated", f"Inició la facturación desde el {client.start_date:%d/%m/%Y}", user)
    return client


@transaction.atomic
def change_status(client: Client, status: str, user, note: str = "", version=None) -> Client:
    client = ClientRepository.get_locked(client.pk)
    check_version(client, version)
    if status == "review":
        if client.status != "draft":
            raise BusinessError("Solo un cliente en borrador puede pasar a revisión.")
    elif client.status not in STATUS_CHANGES.get(status, ()):
        raise BusinessError("Ese cambio de estado no es posible.")
    if status in ("suspended", "terminated") and not note.strip():
        raise BusinessError("Escribe el motivo del cambio.")
    client.status = status
    bump_version(client, user)
    client.save()
    EventRepository.record(
        client,
        "status",
        f"Cambió el estado a {client.get_status_display()}{f': {note.strip()}' if note.strip() else ''}",
        user,
    )
    return client
