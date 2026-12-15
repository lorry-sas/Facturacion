"""Billing calculation of a client's month: period dates, km validation and preliquidation.

Pure functions with no Django dependency, so they can be tested in isolation. Inputs are plain dicts
built by ``services``; money is computed with ``Decimal`` and rounded to whole pesos only in the totals.
User-facing texts (flags) stay in Spanish.

Billing rule (CPK per tire-km):

* Each vehicle contributes ``km travelled × its tires`` of each tariff line (tire-km).
* The **fleet average** is the sum of tire-km of every vehicle divided by the total tires of the fleet,
  including vehicles that did not travel or were excluded from the month.
* That average picks a single row of the tariff table: the largest step ≤ average (below the first step,
  the first one; above the last, the last one). Every line bills its tire-km at its rate for that row.
* Standard scheme: the whole amount is CPK and carries VAT. Preferential scheme: ``software_pct`` of the
  amount is billed as software without VAT (approved by Finance); VAT applies to the CPK part only.
* Withholdings: income tax withholding % of the subtotal, ICA per mille of the subtotal, VAT withholding %
  of the VAT.
"""
from __future__ import annotations

import calendar
import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal(0)

# ---------- helpers ----------


def dec(x) -> Decimal:
    if x is None or x == "":
        return ZERO
    return x if isinstance(x, Decimal) else Decimal(str(x))


def pesos(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def km_steps(km_from: int, km_to: int, km_step: int) -> list[int]:
    lo, hi = sorted((int(km_from or 0), int(km_to or 0)))
    step = int(km_step or 0) or 1000
    if lo <= 0:
        return []
    out, k = [], lo
    while k <= hi and len(out) < 200:
        out.append(k)
        k += step
    return out


def table_row(steps: list[int], km: float) -> int | None:
    """Largest step ≤ km; below the first step, the first one."""
    if not steps:
        return None
    row = steps[0]
    for k in steps:
        if k <= km:
            row = k
    return row


def rate_at(rates: dict, row: int | None) -> Decimal | None:
    if row is None:
        return None
    r = dec(rates.get(str(row), rates.get(row)))
    return r if r > 0 else None


# ---------- period ----------


def parse_period(period: str) -> tuple[int, int]:
    y, m = period.split("-")
    y, m = int(y), int(m)
    if not (2000 <= y <= 2100 and 1 <= m <= 12):
        raise ValueError(period)
    return y, m


def shift_period(period: str, months: int) -> str:
    y, m = parse_period(period)
    n = y * 12 + (m - 1) + months
    return f"{n // 12:04d}-{n % 12 + 1:02d}"


def _cutoff_date(year: int, month: int, cutoff: str) -> dt.date:
    last = calendar.monthrange(year, month)[1]
    day = last if cutoff == "end" else min(int(cutoff), last)
    return dt.date(year, month, day)


def period_dates(period: str, cutoff: str, start_date: dt.date | None, invoice_days: int, payment_days: int) -> dict:
    """Billing month ``YYYY-MM``: from the day after the previous cutoff to this month's cutoff (billed in
    arrears). The first month starts on the service start date. Issue = cutoff + invoice days; due = issue +
    payment days."""
    y, m = parse_period(period)
    py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
    date_to = _cutoff_date(y, m, cutoff)
    date_from = _cutoff_date(py, pm, cutoff) + dt.timedelta(days=1)
    first = False
    if start_date and start_date > date_from:
        date_from, first = start_date, True
    issue = date_to + dt.timedelta(days=int(invoice_days or 0))
    return {"period": period, "from": date_from, "to": date_to, "days": max(0, (date_to - date_from).days + 1),
            "issue": issue, "due": issue + dt.timedelta(days=int(payment_days or 0)), "first": first}


def next_cutoff(day: dt.date, cutoff: str) -> dt.date:
    c = _cutoff_date(day.year, day.month, cutoff)
    if c < day:
        y, m = (day.year, day.month + 1) if day.month < 12 else (day.year + 1, 1)
        c = _cutoff_date(y, m, cutoff)
    return c


def period_of(day: dt.date, cutoff: str) -> str:
    """Billing month whose period contains ``day``."""
    c = next_cutoff(day, cutoff)
    return f"{c.year:04d}-{c.month:02d}"


# ---------- vehicle km ----------


def billable_km(reading: dict | None) -> Decimal:
    """Km that are billed for a reading after the reviewer's action."""
    if not reading:
        return ZERO
    action = reading.get("action") or "measured"
    if action == "excluded":
        return ZERO
    if action == "adjusted" and reading.get("adjustedKm") not in (None, ""):
        return max(ZERO, dec(reading["adjustedKm"]))
    return max(ZERO, dec(reading.get("km")))


def vehicle_tires(vehicle: dict) -> int:
    return sum(int(n or 0) for n in (vehicle.get("tires") or {}).values())


def contract_expected_km(vehicle: dict, lines: list[dict]) -> float | None:
    """Expected km of a vehicle from the contracted km per month of its lines, weighted by its tires."""
    n = s = 0.0
    for line in lines:
        k = int((vehicle.get("tires") or {}).get(str(line["id"])) or 0)
        n += k
        s += k * float(line.get("kmPerMonth") or 0)
    return s / n if n and s else None


# ---------- validation of a month ----------

ACTIONS = ("measured", "validated", "adjusted", "excluded")


def _resolved(reading: dict | None) -> bool:
    if not reading:
        return False
    action = reading.get("action") or "measured"
    if action == "measured" or not (reading.get("reason") or "").strip():
        return False
    if action == "adjusted":
        adj = reading.get("adjustedKm")
        return adj not in (None, "") and dec(adj) >= 0
    return True


def vehicle_flags(reading: dict | None, *, days: int, tires: int, expected: float | None, expected_source: str,
                  previous_end: float | None, source: str, limits: dict) -> list[dict]:
    """Checks that make a vehicle's km suspicious. ``crit`` flags block approval until reviewed."""
    max_day, deviation, no_signal = limits["maxKmPerDay"], limits["deviationPct"] / 100, limits["noSignalDays"]
    flags = []

    def add(severity, code, message):
        flags.append({"severity": severity, "code": code, "message": message})

    km = None if not reading or reading.get("km") in (None, "") else float(reading["km"])
    if km is None:
        add("crit", "no_data", "Sin datos del periodo")
    else:
        if km < 0:
            add("crit", "odometer_back", "Odómetro final menor que el inicial")
        elif km == 0:
            add("warn", "no_movement", "Sin movimiento")
        if days and km / days > max_day:
            add("crit", "daily_average", f"Promedio de {_n(km / days)} km/día")
        if float(reading.get("maxDayKm") or 0) > max_day:
            add("crit", "daily_peak", f"Un día con {_n(reading['maxDayKm'])} km")
        if expected and km > 0:
            d = km / expected - 1
            if abs(d) > deviation:
                add("warn", "deviation", f"{'+' if d > 0 else '−'}{round(abs(d) * 100)}% vs {expected_source}")
        if float(reading.get("noSignalDays") or 0) > no_signal:
            add("warn", "no_signal", f"{_n(reading['noSignalDays'])} días sin señal GPS")
        start = reading.get("odometerStart")
        if source == "manual" and start not in (None, "") and previous_end is not None and abs(float(start) - previous_end) > 1:
            add("warn", "odometer_gap", f"Odómetro inicial distinto al cierre anterior ({_n(previous_end)})")
    if not tires:
        add("warn", "no_tires", "Sin llantas asignadas")
    return flags


def _n(x) -> str:
    return f"{round(float(x)):,}".replace(",", ".")


fmt_int = _n


def fmt_dec(x) -> str:
    """19 -> '19', 9.66 -> '9,66'."""
    return format(dec(x).normalize(), "f").replace(".", ",")


def analyze(*, period: dict, source: str, terms: dict, lines: list[dict], vehicles: list[dict],
            readings: list[dict], history: list[list[dict]], previous: list[dict] | None) -> dict:
    """Full preliquidation of a month.

    ``terms``: scheme, softwarePct, vatRate, kmFrom/kmTo/kmStep, maxKmPerDay, deviationPct, noSignalDays,
    withholdingPct, icaPerMille, vatWithholdingPct, takeOrPayKm (minimum fleet average km per tire; 0 = none).
    ``lines``: tariff lines ``{id, label, size, kind, tires, kmPerMonth, rates: {"2000": "38.5"}}``.
    ``vehicles``: ``{plate, type, tires: {"<line id>": count}}``.
    ``readings``: the month's km per plate (``plate, km, odometerStart, odometerEnd, days, noSignalDays,
    maxDayKm, note, action, reason, adjustedKm``).
    ``history``: readings of up to the last 3 approved months (newest first), for the expected km.
    ``previous``: readings of the previous month, to check the starting odometer of manual loads.
    """
    by_plate = {r["plate"]: r for r in readings}
    prev_by_plate = {r["plate"]: r for r in previous or []}
    hist_by_plate: dict[str, list[float]] = {}
    for month in history:
        for r in month:
            km = billable_km(r)
            if (r.get("action") or "measured") != "excluded" and km > 0:
                hist_by_plate.setdefault(r["plate"], []).append(float(km))
    limits = {"maxKmPerDay": float(terms.get("maxKmPerDay") or 900), "deviationPct": float(terms.get("deviationPct") or 40),
              "noSignalDays": float(terms.get("noSignalDays") or 3)}

    rows = []
    for v in vehicles:
        reading = by_plate.get(v["plate"])
        tires = vehicle_tires(v)
        h = hist_by_plate.get(v["plate"])
        expected, expected_source = (sum(h) / len(h), "histórico") if h else (contract_expected_km(v, lines), "contrato")
        prev = prev_by_plate.get(v["plate"])
        previous_end = float(prev["odometerEnd"]) if prev and prev.get("odometerEnd") not in (None, "") else None
        flags = vehicle_flags(reading, days=period["days"], tires=tires, expected=expected, expected_source=expected_source,
                              previous_end=previous_end, source=source, limits=limits)
        crit = any(f["severity"] == "crit" for f in flags)
        resolved = _resolved(reading)
        rows.append({
            "plate": v["plate"], "type": v.get("type") or "", "tires": tires, "tiresByLine": v.get("tires") or {},
            "reading": reading, "km": None if not reading or reading.get("km") in (None, "") else float(reading["km"]),
            "billableKm": billable_km(reading), "expectedKm": expected, "expectedSource": expected_source if expected else "",
            "flags": flags, "critical": crit, "warning": not crit and bool(flags),
            "action": (reading or {}).get("action") or "measured", "resolved": resolved, "pending": crit and not resolved,
        })

    steps = km_steps(terms.get("kmFrom"), terms.get("kmTo"), terms.get("kmStep"))
    fleet_tires = sum(r["tires"] for r in rows)
    fleet_tire_km = sum((r["billableKm"] * r["tires"] for r in rows), ZERO)
    fleet_avg = fleet_tire_km / fleet_tires if fleet_tires else ZERO
    # Take or pay: if the fleet average stays below the contracted minimum, the month is billed as if every tire
    # had run the minimum (row of the minimum, each line its tires x minimum). There is no minimum per vehicle.
    minimum = dec(terms.get("takeOrPayKm"))
    take_or_pay = minimum > 0 and fleet_tires > 0 and fleet_avg < minimum
    billed_avg = minimum if take_or_pay else fleet_avg
    row_km = table_row(steps, float(billed_avg)) if fleet_tire_km > 0 or take_or_pay else None

    line_out, missing_rates = [], 0
    for line in lines:
        lid = str(line["id"])
        tires = tire_km = 0
        for r in rows:
            n = int(r["tiresByLine"].get(lid) or 0)
            tires += n
            tire_km += r["billableKm"] * n
        if not tires:
            continue
        billed = minimum * tires if take_or_pay else tire_km
        rate = rate_at(line.get("rates") or {}, row_km) if billed > 0 else None
        if billed > 0 and row_km is not None and rate is None:
            missing_rates += 1
        subtotal = rate * billed if rate else ZERO
        line_out.append({"id": line["id"], "label": line.get("label") or "", "size": line.get("size") or "",
                         "kind": line.get("kind") or "", "tires": tires, "tireKm": billed, "measuredTireKm": tire_km,
                         "avgKm": billed / tires, "rate": rate, "subtotal": subtotal})

    invoice = invoice_amounts(sum((x["subtotal"] for x in line_out), ZERO), terms)
    plates = {v["plate"] for v in vehicles}
    outside = [r for r in readings if r["plate"] not in plates]
    count = {
        "critical": sum(r["critical"] for r in rows), "warning": sum(r["warning"] for r in rows),
        "ok": sum(not r["flags"] for r in rows), "pending": sum(r["pending"] for r in rows),
        "adjusted": sum(r["action"] != "measured" for r in rows), "withData": sum(r["km"] is not None for r in rows),
    }
    return {
        "rows": rows, "lines": line_out, "outside": outside, "count": count, "steps": steps,
        "fleetTires": fleet_tires, "fleetTireKm": fleet_tire_km, "fleetAvgKm": fleet_avg, "tableRow": row_km,
        "takeOrPay": take_or_pay, "takeOrPayKm": minimum, "billedAvgKm": billed_avg,
        "billedTireKm": sum((x["tireKm"] for x in line_out), ZERO),
        "missingRates": missing_rates, "totalKm": sum((r["billableKm"] for r in rows), ZERO),
        "billedVehicles": sum(r["billableKm"] > 0 for r in rows), "vehicles": len(rows), **invoice,
    }


def invoice_amounts(subtotal: Decimal, terms: dict) -> dict:
    software_share = min(Decimal(100), max(ZERO, dec(terms.get("softwarePct")))) / 100 \
        if terms.get("scheme") == "preferential" else ZERO
    software = subtotal * software_share
    cpk = subtotal - software
    vat = cpk * dec(terms.get("vatRate")) / 100
    total = subtotal + vat
    withholding = subtotal * dec(terms.get("withholdingPct")) / 100
    ica = subtotal * dec(terms.get("icaPerMille")) / 1000
    vat_withholding = vat * dec(terms.get("vatWithholdingPct")) / 100
    return {"subtotal": subtotal, "softwareShare": software_share, "software": software, "cpk": cpk, "vat": vat,
            "total": total, "withholding": withholding, "ica": ica, "vatWithholding": vat_withholding,
            "net": total - withholding - ica - vat_withholding}


def estimate(terms: dict, lines: list[dict]) -> dict:
    """Estimated monthly invoice from the contracted fleet (tires and km per month of each line), with the
    same fleet-average rule."""
    steps = km_steps(terms.get("kmFrom"), terms.get("kmTo"), terms.get("kmStep"))
    tires = sum(int(x.get("tires") or 0) for x in lines)
    tire_km = sum(Decimal(int(x.get("tires") or 0)) * dec(x.get("kmPerMonth")) for x in lines)
    avg = tire_km / tires if tires else ZERO
    minimum = dec(terms.get("takeOrPayKm"))
    take_or_pay = minimum > 0 and tires > 0 and avg < minimum
    row = table_row(steps, float(minimum if take_or_pay else avg)) if tire_km > 0 or take_or_pay else None
    subtotal, missing = ZERO, 0
    for x in lines:
        n, km = int(x.get("tires") or 0), dec(x.get("kmPerMonth"))
        if take_or_pay:
            km = minimum
        if not n or km <= 0:
            continue
        rate = rate_at(x.get("rates") or {}, row)
        if rate is None:
            missing += 1
        else:
            subtotal += rate * n * km
    return {"steps": steps, "tires": tires, "tireKm": tire_km, "fleetAvgKm": avg, "tableRow": row,
            "takeOrPay": take_or_pay, "takeOrPayKm": minimum, "missingRates": missing, **invoice_amounts(subtotal, terms)}
