"""Client invoice breakdown Excel generation and email delivery."""
from __future__ import annotations

import re

from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.validators import validate_email

from .. import breakdown
from .. import engine as E
from ..conf import setting
from ..models import Client, Preliquidation
from ..repositories import EventRepository
from .exceptions import BusinessError, format_cop
from .preliquidation_service import analysis, build_summary, period_info


def breakdown_data(p: Preliquidation) -> dict:
    """What the client's Excel breakdown shows. Approved: the figures frozen at approval. Otherwise a draft with
    the current figures."""
    c = p.client
    info = period_info(c, p.period)
    s = p.summary if p.status == "approved" else None
    if s and "vehicleRows" not in s:
        a = analysis(p)
        if E.pesos(a["subtotal"]) != s["subtotal"]:
            raise BusinessError(
                "Esta preliquidación se aprobó antes de existir el desglose y la flota o las tarifas "
                "cambiaron desde entonces. Reábrela y apruébala de nuevo para generar el desglose."
            )
        s = {**build_summary(p, a), **{k: s[k] for k in ("subtotal", "software", "cpk", "vat", "total")}}
    if s is None:
        s = build_summary(p, analysis(p))
    return {
        "client": {"name": c.name, "taxId": c.tax_id},
        "period": p.period,
        "draft": p.status != "approved",
        "from": p.date_from,
        "to": p.date_to,
        "issue": info["issue"],
        "due": info["due"],
        "sourceLabel": "reportados por GPS" if p.source == "gps" else "reportados por el cliente",
        "vatRate": s["terms"].get("vatRate", str(c.vat_rate)),
        "softwareShare": s["softwareShare"],
        "lines": s["lines"],
        "vehicles": s["vehicleRows"],
        "steps": s["steps"],
        "rates": s["rates"],
        "fleetAvgKm": s["fleetAvgKm"],
        "tableRow": s["tableRow"],
        "takeOrPay": s.get("takeOrPay", False),
        "takeOrPayKm": s.get("takeOrPayKm", 0),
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
        f"Total con IVA: {format_cop(s.get('total', 0))}",
        f"Fecha de emisión: {breakdown.long_date(info['issue'])} · Vence: {breakdown.long_date(info['due'])}",
        "",
        "La factura electrónica llegará por separado al correo registrado ante la DIAN.",
        "",
        "Lorry",
    ]))
    reply_to = setting("BREAKDOWN_REPLY_TO")
    email_msg = EmailMessage(
        subject=f"Desglose de facturación {label} · {c.name}",
        body=body,
        to=to,
        cc=list(setting("BREAKDOWN_CC") or []),
        reply_to=[reply_to] if reply_to else None,
    )
    email_msg.attach(name, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    try:
        email_msg.send(fail_silently=False)
    except Exception:  # SMTP and network errors: nothing is recorded as sent
        raise BusinessError("No fue posible enviar el correo. Intenta de nuevo más tarde.")
    EventRepository.record(
        c,
        "breakdown_sent",
        f"Envió el desglose de {label} a {', '.join(to)}",
        user,
        preliquidation=p,
        details={"to": to, "file": name},
    )
    return p
