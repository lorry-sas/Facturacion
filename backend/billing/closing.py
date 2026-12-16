"""Monthly close: once a client's cutoff has passed, open its preliquidation, bring the fleet from Lorry Control
Center and the month's km from the GPS platform, so the team only reviews alerts and sends it for approval.

Run it every day (``python manage.py close_periods``): it is idempotent. Each client is processed when its own
cutoff plus ``CLOSE_DELAY_DAYS`` has passed. What a person already did is never replaced: preliquidations in
approval or approved, or with km already loaded, are left as they are, and each month is prepared only once (if the GPS
failed, someone brings the km from the screen).
"""
from __future__ import annotations

import datetime as dt
import logging

from django.core.mail import EmailMessage

from quoting.clock import local_today

from . import engine as E
from . import breakdown, fleet, gps, services
from .conf import setting
from .models import Client, Preliquidation

log = logging.getLogger(__name__)


def last_closed_period(client: Client, today: dt.date, delay: int | None = None) -> str:
    """Latest billing month whose cutoff is at least ``delay`` days before ``today``."""
    delay = setting("CLOSE_DELAY_DAYS") if delay is None else delay
    ref = today - dt.timedelta(days=max(0, int(delay)))
    period = E.period_of(ref, client.cutoff)
    if E.period_dates(period, client.cutoff, None, 0, 0)["to"] > ref:
        period = E.shift_period(period, -1)
    return period


def _fleet(client: Client, notes: list, todo: list) -> None:
    if fleet.provider() is None:
        return
    try:
        r = services.sync_fleet(client, None)
    except services.BusinessError as e:
        todo.append(f"No se pudo traer la flota de Lorry Control Center ({e}). Se usó la flota guardada.")
        return
    notes.append(f"Flota de Lorry Control Center: {len(r['vehicles'])} vehículos ({len(r['added'])} nuevos, "
                 f"{len(r['removed'])} retirados, {len(r['changed'])} con cambios).")
    missing = sum(u["count"] for u in r["unmatched"])
    if missing:
        todo.append(f"{missing} llantas de Lorry Control Center no tienen línea de tarifa y no se facturan.")


def _km(p: Preliquidation, notes: list, todo: list) -> None:
    if p.client.km_source != "gps":
        todo.append("Cargar el archivo de km del mes (el cliente reporta km por archivo).")
        return
    if gps.provider() is None:
        todo.append("Cargar el reporte de km de la plataforma GPS (la integración no está configurada).")
        return
    try:
        p = services.fetch_gps(p, None)
    except services.BusinessError as e:
        todo.append(f"No se pudieron traer los km del GPS: {e}")
        return
    notes.append(f"Km del GPS: {p.load.get('rows', 0)} placas.")


def close_client(client: Client, today: dt.date, dry_run: bool = False) -> dict:
    period = last_closed_period(client, today)
    out = {"client": client, "period": period, "preliquidation": None, "status": "skipped", "notes": [], "todo": []}
    first = services.first_period(client)
    if not first or period < first:
        out["notes"].append("Todavía no hay un mes cerrado desde el inicio de la facturación.")
        return out
    p = Preliquidation.objects.filter(client=client, period=period).first()
    out["preliquidation"] = p
    if p and not p.editable:
        out["notes"].append(f"Ya está {p.get_status_display().lower()}.")
        return out
    if p and p.readings.exists():
        out["notes"].append("Ya tiene km cargados: no se reemplazan.")
        return out
    if p and p.events.filter(action="auto_close").exists():
        out["notes"].append("Ya se preparó automáticamente; lo pendiente lo completa una persona.")
        return out
    out["status"] = "opened" if p is None else "updated"
    if dry_run:
        out["notes"].append("Se abriría la preliquidación, se traería la flota y los km." if p is None
                            else "Se traería la flota y los km.")
        return out
    notes, todo = out["notes"], out["todo"]
    _fleet(client, notes, todo)
    p = p or services.open_preliquidation(client, period, None)
    out["preliquidation"] = p
    _km(p, notes, todo)
    if p.readings.exists():
        count = services.analysis(p)["count"]
        if count["critical"]:
            todo.append(f"Revisar {count['critical']} vehículos con alertas críticas.")
        elif count["pending"]:
            todo.append(f"Revisar {count['pending']} vehículos con advertencias.")
        else:
            notes.append("Sin alertas: lista para enviar a aprobación.")
    services.record(client, "auto_close", f"Cierre automático de {breakdown.period_label(period)}: " + " ".join(notes + todo), None,
                    preliquidation=p, details={"notes": notes, "todo": todo})
    return out


def close_periods(today: dt.date | None = None, client_id: int | None = None, dry_run: bool = False) -> list[dict]:
    """Runs the monthly close for every active client. One client's failure does not stop the others."""
    today = today or local_today()
    qs = Client.objects.filter(status="active")
    if client_id:
        qs = qs.filter(pk=client_id)
    results = []
    for c in qs.order_by("name"):
        try:
            results.append(close_client(c, today, dry_run=dry_run))
        except Exception as e:  # noqa: BLE001 - reported per client, the run goes on
            log.exception("Monthly close failed for client %s", c.pk)
            results.append({"client": c, "period": None, "preliquidation": None, "status": "error",
                            "notes": [], "todo": [f"Error inesperado: {e}"]})
    if not dry_run:
        notify(results)
    return results


def notify(results: list[dict]) -> None:
    """E-mails the run's summary to ``CLOSE_NOTIFY`` when something was opened or updated, or failed."""
    to = setting("CLOSE_NOTIFY")
    acted = [r for r in results if r["status"] in ("opened", "updated", "error")]
    if not to or not acted:
        return
    url = (setting("CLOSE_APP_URL") or "").rstrip("/")
    blocks = []
    for r in acted:
        head = f"{r['client'].name} · {r['period'] or ''}".strip(" ·")
        if r["preliquidation"] and url:
            head += f"\n{url}/{r['preliquidation'].pk}"
        lines = [f"  ✓ {n}" for n in r["notes"]] + [f"  • {t}" for t in r["todo"]]
        blocks.append(head + ("\n" + "\n".join(lines) if lines else ""))
    pending = sum(bool(r["todo"]) for r in acted)
    body = (f"Cierre automático de facturación: {len(acted)} preliquidaciones procesadas, "
            f"{pending} con tareas pendientes.\n\n" + "\n\n".join(blocks) + "\n\nLorry")
    try:
        EmailMessage(f"Cierre de facturación: {len(acted)} preliquidaciones listas para revisar", body, to=list(to)).send()
    except Exception:  # noqa: BLE001 - the close is done; the summary is a courtesy
        log.exception("Could not send the monthly close summary")
