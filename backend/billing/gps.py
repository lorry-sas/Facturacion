"""Km from the GPS platform.

The real integration is a class with a ``fetch`` method, set in ``settings.BILLING["GPS_PROVIDER"]``. It must
return, for each plate it knows, the km travelled between both dates (inclusive), the days with data, the days
without signal and the highest daily km. Plates the platform does not know are simply left out; plates it
reports that are not in the client's fleet are shown to the reviewer and not billed.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random

from django.utils.module_loading import import_string

from .conf import setting


class GpsError(Exception):
    """The GPS platform did not answer or answered with an error (message shown to the user, in Spanish)."""


class GpsProvider:
    name = "GPS"
    simulated = False

    def fetch(self, client, plates: list[str], date_from: dt.date, date_to: dt.date) -> list[dict]:
        """``[{"plate", "km", "days", "noSignalDays", "maxDayKm"}]``"""
        raise NotImplementedError


def provider() -> GpsProvider | None:
    path = setting("GPS_PROVIDER")
    return import_string(path)() if path else None


class SimulatedProvider(GpsProvider):
    """DEVELOPMENT ONLY: deterministic km per vehicle with injected anomalies (no data, zero km, a daily peak,
    days without signal, km far above or below the expected, and a plate that is not in the fleet), to try
    the review flow without a GPS platform."""

    name = "GPS simulado"
    simulated = True

    def fetch(self, client, plates, date_from, date_to):
        seed = int(hashlib.sha256(f"{client.pk}|{date_from}|{date_to}".encode()).hexdigest()[:12], 16)
        rnd = random.Random(seed)
        days = (date_to - date_from).days + 1
        expected = {}
        lines = {str(x.pk): x.km_per_month for x in client.lines.all()}
        for v in client.vehicles.all():
            n = sum(int(c) for c in v.tires.values())
            s = sum(int(c) * (lines.get(k) or 0) for k, c in v.tires.items())
            expected[v.plate] = s / n if n and s else 5000
        bad = {}
        if len(plates) > 8:
            for kind in ("zero", "peak", "signal", "high", "missing", "low"):
                i = rnd.randrange(len(plates))
                while i in bad:
                    i = rnd.randrange(len(plates))
                bad[i] = kind
        out = []
        for i, p in enumerate(plates):
            kind = bad.get(i)
            if kind == "missing":
                continue
            mean = expected.get(p, 5000) * (0.88 + rnd.random() * 0.24) / 30
            km = max_day = no_signal = with_data = 0
            for d in range(days):
                if kind == "signal" and 9 <= d < 15:
                    no_signal += 1
                    continue
                factor = 1.8 if kind == "high" else 0.4 if kind == "low" else 1
                k = 0 if kind == "zero" or rnd.random() < 0.13 else mean * (0.6 + rnd.random() * 0.95) * factor
                if kind == "peak" and d == 12:
                    k = 1850 + rnd.random() * 300
                k = round(k)
                km += k
                with_data += 1
                max_day = max(max_day, k)
            out.append({"plate": p, "km": km, "days": with_data, "noSignalDays": no_signal, "maxDayKm": max_day})
        out.append({"plate": f"TMP{rnd.randint(100, 999)}", "km": rnd.randint(4200, 5700), "days": days,
                    "noSignalDays": 0, "maxDayKm": 380})
        return out
