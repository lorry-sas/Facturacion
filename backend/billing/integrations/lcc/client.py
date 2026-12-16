"""HTTP client and providers for Lorry Control Center fleet integration."""
from __future__ import annotations

import hashlib
import json
import logging
import random
import socket
import urllib.error
import urllib.parse
import urllib.request

from django.utils.module_loading import import_string

from ...conf import setting

log = logging.getLogger(__name__)


class FleetError(Exception):
    """Lorry Control Center did not answer or answered with an error (message shown to the user, in Spanish)."""


class FleetProvider:
    name = "Lorry Control Center"
    simulated = False

    def fetch(self, client) -> list[dict]:
        """Vehicles in service: ``[{"plate", "type", "tires": [{"size", "kind", "count", "position"}]}]``.

        ``kind`` is ``original`` or ``retread`` (or empty if unknown); ``count`` defaults to 1, so a provider can
        send one item per mounted tire (with its position) or one item per size and kind with its count.
        """
        raise NotImplementedError


def provider() -> FleetProvider | None:
    path = setting("FLEET_PROVIDER")
    return import_string(path)() if path else None


class LorryControlCenterProvider(FleetProvider):
    """HTTP client of Lorry Control Center's fleet endpoint (see docs/integrations/lorry-control-center-fleet.md)."""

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
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"{self.scheme} {self.token}"
        req = urllib.request.Request(url, headers=headers)
        log.debug("LCC fleet GET %s (timeout=%ss)", url, self.timeout)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            log.warning("LCC fleet HTTP error %s for %s", e.code, url)
            if e.code == 404:
                raise FleetError(
                    "Lorry Control Center no encontró este cliente. Revisa el NIT o el código del cliente en "
                    "Lorry Control Center (pestaña General)."
                )
            if e.code in (401, 403):
                raise FleetError("Lorry Control Center rechazó las credenciales del módulo de facturación.")
            raise FleetError(f"Lorry Control Center respondió con error {e.code}. Intenta de nuevo más tarde.")
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            log.warning("LCC fleet connection/timeout error for %s: %s", url, e)
            raise FleetError("No fue posible conectarse con Lorry Control Center. Intenta de nuevo más tarde.")
        except ValueError:
            log.warning("LCC fleet invalid JSON response for %s", url)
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
            out.append({
                "plate": v.plate,
                "type": v.vehicle_type,
                "inService": True,
                "tires": [_tire(x, v.tires.get(str(x.pk), 0)) for x in lines if v.tires.get(str(x.pk))],
            })
        if not current:
            per = max(1, sum(x.tires for x in lines) // 10)
            for i in range(per):
                out.append({
                    "plate": f"SIM{i + 100:03d}",
                    "type": "Tractocamión",
                    "inService": True,
                    "tires": [
                        _tire(x, max(1, round(10 * x.tires / max(1, sum(y.tires for y in lines)))))
                        for x in lines
                    ],
                })
            return out
        if len(out) > 2:
            out.pop(rnd.randrange(len(out)))
            changed = out[rnd.randrange(len(out))]
            if changed["tires"]:
                changed["tires"][-1]["count"] += 2
            out[0]["tires"].append({"size": "385/65R22.5", "kind": "original", "count": 2})
        out.append({
            "plate": f"NEW{rnd.randint(100, 999)}",
            "type": out[0]["type"] if out else "",
            "inService": True,
            "tires": [dict(t) for t in (out[0]["tires"][:len(lines)] if out else [])],
        })
        return out


def _tire(line, count: int) -> dict:
    return {"size": line.size or "295/80R22.5", "kind": line.kind or "original", "count": int(count)}
