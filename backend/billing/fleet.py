"""Fleet from Lorry Control Center: each client's vehicles and the tires each one carries.

Lorry Control Center is the source of truth for the fleet. The integration is a class with a ``fetch`` method,
set in ``settings.BILLING["FLEET_PROVIDER"]``; ``LorryControlCenterProvider`` consumes the HTTP contract in
docs/integrations/lorry-control-center-fleet.md. Each tire is then assigned to the client's tariff line by its
size and kind (original or retread), and the result is shown to the user before it replaces the fleet.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from django.utils.module_loading import import_string

from .conf import setting

KINDS = {"original": "original", "nueva": "original", "nuevo": "original", "new": "original",
         "retread": "retread", "reencauche": "retread", "reencauchada": "retread", "rencauche": "retread"}


class FleetError(Exception):
    """Lorry Control Center did not answer or answered with an error (message shown to the user, in Spanish)."""


class FleetProvider:
    name = "Lorry Control Center"
    simulated = False

    def fetch(self, client) -> list[dict]:
        """Vehicles in service: ``[{"plate", "type", "tires": [{"size", "kind", "count", "position"}]}]``.

        ``kind`` is ``original`` or ``retread`` (or empty if unknown); ``count`` defaults to 1, so a provider can
        send one item per mounted tire (with its position) or one item per size and kind with its count."""
        raise NotImplementedError


def provider() -> FleetProvider | None:
    path = setting("FLEET_PROVIDER")
    return import_string(path)() if path else None


class LorryControlCenterProvider(FleetProvider):
    """HTTP client of Lorry Control Center's fleet endpoint (see the contract in docs/integrations)."""

    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float | None = None):
        conf = setting("LORRY_CONTROL_CENTER")
        self.base_url = (base_url or conf.get("BASE_URL") or "").rstrip("/")
        self.token = token or conf.get("TOKEN") or ""
        self.timeout = timeout or conf.get("TIMEOUT") or 20
        self.scheme = conf.get("AUTH_SCHEME") or "Token"

    def fetch(self, client) -> list[dict]:
        if not self.base_url:
            raise FleetError("Falta configurar la dirección de Lorry Control Center (BILLING['LORRY_CONTROL_CENTER']).")
        query = {"clientId": client.lcc_client_id} if client.lcc_client_id else {"taxId": client.tax_id}
        url = f"{self.base_url}/billing/fleet/?{urllib.parse.urlencode(query)}"
        vehicles, pages = [], 0
        while url:
            pages += 1
            if pages > 200:
                raise FleetError("Lorry Control Center devolvió demasiadas páginas de vehículos.")
            data = self._get(url)
            if not isinstance(data, dict) or not isinstance(data.get("vehicles"), list):
                raise FleetError("Lorry Control Center respondió en un formato inesperado (falta la lista de vehículos).")
            vehicles.extend(data["vehicles"])
            nxt = data.get("next")
            url = urllib.parse.urljoin(url, nxt) if nxt else None
            if url and urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(self.base_url).netloc:
                raise FleetError("Lorry Control Center devolvió un enlace de paginación a otro servidor.")
        return [v for v in vehicles if isinstance(v, dict) and v.get("inService", True)]

    def _get(self, url: str):
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   **({"Authorization": f"{self.scheme} {self.token}"} if self.token else {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise FleetError("Lorry Control Center no encontró este cliente. Revisa el NIT o el código del cliente en "
                                 "Lorry Control Center (pestaña General).")
            if e.code in (401, 403):
                raise FleetError("Lorry Control Center rechazó las credenciales del módulo de facturación.")
            raise FleetError(f"Lorry Control Center respondió con error {e.code}. Intenta de nuevo más tarde.")
        except (urllib.error.URLError, socket.timeout, TimeoutError):
            raise FleetError("No fue posible conectarse con Lorry Control Center. Intenta de nuevo más tarde.")
        except ValueError:
            raise FleetError("Lorry Control Center respondió en un formato inesperado (no es JSON).")


class SimulatedFleetProvider(FleetProvider):
    """DEVELOPMENT ONLY: the client's current fleet as Lorry Control Center would report it, with one vehicle
    more, one less, one with a changed tire count and a super single tire that has no tariff line."""

    name = "Lorry Control Center (simulado)"
    simulated = True

    def fetch(self, client) -> list[dict]:
        lines = list(client.lines.all())
        if not lines:
            return []
        rnd = random.Random(int(hashlib.sha256(client.tax_id.encode()).hexdigest()[:8], 16))
        out = []
        current = list(client.vehicles.all().order_by("plate"))
        for v in current:
            out.append({"plate": v.plate, "type": v.vehicle_type, "inService": True,
                        "tires": [_tire(x, v.tires.get(str(x.pk), 0)) for x in lines if v.tires.get(str(x.pk))]})
        if not current:
            per = max(1, sum(x.tires for x in lines) // 10)
            for i in range(per):
                out.append({"plate": f"SIM{i + 100:03d}", "type": "Tractocamión", "inService": True,
                            "tires": [_tire(x, max(1, round(10 * x.tires / max(1, sum(y.tires for y in lines)))))
                                      for x in lines]})
            return out
        if len(out) > 2:
            out.pop(rnd.randrange(len(out)))                       # left the service
            changed = out[rnd.randrange(len(out))]
            if changed["tires"]:
                changed["tires"][-1]["count"] += 2                 # two more tires mounted
            out[0]["tires"].append({"size": "385/65R22.5", "kind": "original", "count": 2})  # super single
        out.append({"plate": f"NEW{rnd.randint(100, 999)}", "type": out[0]["type"] if out else "", "inService": True,
                    "tires": [dict(t) for t in (out[0]["tires"][:len(lines)] if out else [])]})
        return out


def _tire(line, count: int) -> dict:
    return {"size": line.size or "295/80R22.5", "kind": line.kind or "original", "count": int(count)}


def normalize_size(size) -> str:
    """'295/80 R 22.5', '295/80r22,5' and '295/80R22.5' are the same size."""
    s = re.sub(r"\s+", "", str(size or "")).upper().replace(",", ".")
    return s


def normalize_kind(kind) -> str:
    return KINDS.get(str(kind or "").strip().lower(), "")


def match_line(lines: list, size: str, kind: str):
    """The tariff line of a tire: same size and kind first, then a line for every kind of that size, then a line
    for every size of that kind, then a single line for the whole fleet. None if no line fits."""
    size, kind = normalize_size(size), normalize_kind(kind)
    best, best_score = None, -1
    for line in lines:
        lsize, lkind = normalize_size(line.size), line.kind or ""
        if lsize and lsize != size:
            continue
        if lkind and lkind != kind:
            continue
        score = (2 if lsize else 0) + (1 if lkind else 0)
        if score > best_score:
            best, best_score = line, score
    return best


def map_fleet(lines: list, vehicles: list[dict]) -> dict:
    """Turns Lorry Control Center's vehicles into the module's fleet: ``{vehicles: [{plate, vehicle_type,
    tires: {line id: count}}], unmatched: [{plate, size, kind, count}], duplicates: [plate]}``."""
    from .tabular import plate as clean_plate

    out, unmatched, duplicates = {}, [], []
    for v in vehicles:
        p = clean_plate(v.get("plate"))
        if not p:
            continue
        if p in out:
            duplicates.append(p)
        tires: dict[str, int] = {}
        for t in v.get("tires") or []:
            try:
                count = int(t.get("count", 1) or 0)
            except (TypeError, ValueError):
                count = 0
            if count <= 0:
                continue
            line = match_line(lines, t.get("size"), t.get("kind"))
            if line is None:
                unmatched.append({"plate": p, "size": normalize_size(t.get("size")), "kind": normalize_kind(t.get("kind")),
                                  "count": count})
                continue
            tires[str(line.pk)] = tires.get(str(line.pk), 0) + count
        out[p] = {"plate": p, "vehicle_type": str(v.get("type") or "")[:40], "tires": tires}
    return {"vehicles": list(out.values()), "unmatched": unmatched, "duplicates": sorted(set(duplicates))}
