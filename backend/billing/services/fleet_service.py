"""Fleet management, CSV/XLSX import/export and Lorry Control Center synchronization."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from .. import tabular
from ..integrations import lcc
from ..models import Client, Vehicle
from ..repositories import ClientRepository, EventRepository
from .exceptions import BusinessError, bump_version, check_version


@transaction.atomic
def set_vehicles(
    client: Client,
    vehicles: list[dict],
    user,
    version=None,
    origin: str = "",
    synced: bool = False,
) -> dict:
    """Replaces the fleet. Each vehicle: ``{plate, vehicle_type, tires: {line id: count}}``. ``synced``: the
    vehicles come from Lorry Control Center (records the time of the sync)."""
    client = ClientRepository.get_locked(client.pk)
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
    removed = ClientRepository.replace_vehicles(client, clean)
    bump_version(client, user)
    fields = ["version", "updated_by", "updated_at"]
    if synced:
        client.fleet_synced_at = timezone.now()
        fields.append("fleet_synced_at")
    client.save(update_fields=fields)
    EventRepository.record(
        client,
        "fleet",
        f"Actualizó la flota{f' desde {origin}' if origin else ''}: {len(clean)} vehículos",
        user,
        details={"vehicles": len(clean), "removed": removed},
    )
    return {"vehicles": len(clean), "removed": removed}


def fleet_provider_info() -> dict:
    p = lcc.provider()
    return {"available": p is not None, "name": p.name if p else "", "simulated": bool(p and p.simulated)}


def fleet_from_lcc(client: Client) -> dict:
    """Fleet as Lorry Control Center reports it, mapped to the client's tariff lines, and what changes against the
    current fleet. Nothing is saved: the user checks it and saves it (source "lcc")."""
    p = lcc.provider()
    if p is None:
        raise BusinessError("La integración con Lorry Control Center no está configurada en este entorno.")
    lines = list(client.lines.all())
    if not lines:
        raise BusinessError("Primero registra las líneas de tarifa del cliente: cada llanta se asigna a una de ellas.")
    try:
        raw = p.fetch(client)
    except lcc.FleetError as e:
        raise BusinessError(str(e))
    mapped = lcc.map_fleet(lines, raw)
    current = {v.plate: v for v in client.vehicles.all()}
    new = {v["plate"]: v for v in mapped["vehicles"]}
    changed = [
        pl
        for pl, v in new.items()
        if pl in current and (current[pl].tires != v["tires"] or current[pl].vehicle_type != v["vehicle_type"])
    ]
    return {
        **mapped,
        "provider": p.name,
        "simulated": p.simulated,
        "added": sorted(set(new) - set(current)),
        "removed": sorted(set(current) - set(new)),
        "changed": sorted(changed),
    }


def sync_fleet(client: Client, user, dry_run: bool = False) -> dict:
    """Replaces the fleet with Lorry Control Center's (for the scheduled sync). Tires without a tariff line are
    left out and reported."""
    preview = fleet_from_lcc(client)
    if not dry_run:
        result = set_vehicles(client, preview["vehicles"], user, origin=preview["provider"], synced=True)
        preview["removedCount"] = result["removed"]
    return preview


def sync_all_fleets(*, client_id: int | None = None, user=None, dry_run: bool = False) -> list[dict]:
    """Batch sync across all eligible clients (used by the ``sync_fleet`` management command)."""
    if lcc.provider() is None:
        raise BusinessError("BILLING['FLEET_PROVIDER'] no está configurado.")
    results = []
    for client in ClientRepository.list_syncable_for_fleet(client_id=client_id):
        try:
            data = sync_fleet(client, user, dry_run=dry_run)
            results.append({"client": client, "ok": True, "data": data, "error": None})
        except BusinessError as e:
            results.append({"client": client, "ok": False, "data": None, "error": str(e)})
    return results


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
