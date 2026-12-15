"""Invoice breakdown for the client: an Excel workbook with every vehicle's km, tires, tire-km, rate and amount,
the fleet average and the row of the tariff table it selects, the take or pay adjustment if any, and the
invoice totals. Same layout as the monthly billing workbooks Lorry used to prepare by hand.

The figures come from the approved preliquidation (frozen at approval), so the workbook always matches the
invoice even if the fleet or the tariffs change later. A preliquidation not yet approved gives a draft.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

from . import engine as E
from . import xlsx as X

MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]


def long_date(d: dt.date) -> str:
    return f"{d.day} de {MONTHS[d.month - 1]} de {d.year}"


def period_label(period: str) -> str:
    y, m = period.split("-")
    return f"{MONTHS[int(m) - 1].capitalize()} {y}"


def observation(v: dict) -> str:
    if v["action"] == "excluded":
        return "No facturado en este periodo"
    if v["action"] == "adjusted":
        return "Km ajustados en la revisión"
    if v.get("noData"):
        return "Sin recorrido reportado"
    return ""


def build(data: dict) -> bytes:
    """``data``: see ``services.breakdown_data``."""
    preferential = data["softwareShare"] > 0
    share = Decimal(str(data["softwareShare"]))
    lines = {str(x["id"]): x for x in data["lines"]}
    vat_rate = Decimal(str(data["vatRate"]))

    s = X.Sheet("Desglose")
    # Columns: B item, C plate, D type, E line, F km, G tires, H tire-km, then rates and amounts.
    B, C, D, Ecol, F, G, H, I = range(2, 10)
    if preferential:
        J, K, L, M, OBS = 10, 11, 12, 13, 14   # software rate, CPK cost, software cost, to bill, observation
        BILL = M
    else:
        J, OBS = 10, 11                          # to bill, observation
        BILL = J
    TABLE = OBS + 2

    title = "Desglose de facturación" + (" · BORRADOR (pendiente de aprobación)" if data["draft"] else "")
    s.set(1, B, title, X.TITLE)
    s.set(2, B, data["client"]["name"], X.BOLD)
    s.set(3, B, f"NIT {data['client']['taxId']}", X.MUTED)
    s.set(4, B, f"Periodo facturado del {long_date(data['from'])} al {long_date(data['to'])}")
    s.set(5, B, f"Fecha de emisión: {long_date(data['issue'])} · Vence: {long_date(data['due'])}", X.MUTED)

    head = 11
    first = head + 1
    rows = []
    for v in data["vehicles"]:
        for lid, n in sorted(v["tires"].items(), key=lambda kv: list(lines).index(kv[0]) if kv[0] in lines else 99):
            if int(n or 0) <= 0 or lid not in lines:
                continue
            rows.append((v, lines[lid], int(n)))
    last = first + len(rows) - 1 if rows else first

    # Fleet average and table row (rows 7-9).
    s.set(7, B, "Kilometraje promedio mes", X.BOLD)
    s.set(7, F, float(data["fleetAvgKm"]), X.RATE,
          formula=f"IFERROR(SUM({X.ref(first, H)}:{X.ref(last, H)})/SUM({X.ref(first, G)}:{X.ref(last, G)}),0)")
    s.set(7, G, "km por llanta: total kilómetros ÷ neumáticos de la flota (incluye vehículos sin recorrido)", X.MUTED)
    s.set(8, B, "Fila de la tabla aplicada", X.BOLD)
    s.set(8, F, data["tableRow"], X.INT)
    s.set(8, G, "la mayor fila que no supera el kilometraje promedio" if not data["takeOrPay"]
          else "la fila del promedio mínimo pactado (take or pay)", X.MUTED)
    if data["takeOrPay"]:
        s.set(9, B, f"Take or pay: el promedio mínimo pactado es {E.fmt_int(data['takeOrPayKm'])} km por llanta. Como el "
                    f"promedio del mes no lo alcanzó, se factura el mínimo para todas las llantas.", X.NOTE)
        s.merge(9, B, 9, OBS)

    # Header.
    names = {B: "Ítem", C: "Placa", D: "Tipo", Ecol: "Línea", F: "Kilómetros", G: "Neumáticos", H: "Total kilómetros",
             OBS: "Observación"}
    if preferential:
        names.update({I: "CPK", J: "Software", K: "Costo CPK", L: "Costo software", M: "Facturar"})
    else:
        names.update({I: "CPK", J: "Facturar"})
    for c, label in names.items():
        s.set(head, c, label, X.HEADER)
    s.freeze_row = head
    s.height(head, 30)

    r = head
    for i, (v, line, n) in enumerate(rows, 1):
        r = head + i
        km = Decimal(str(v["km"] or 0))
        rate = Decimal(str(line["rate"])) if line["rate"] is not None else Decimal(0)
        tire_km = km * n
        s.set(r, B, i, X.INT)
        s.set(r, C, v["plate"])
        s.set(r, D, v.get("type") or "")
        s.set(r, Ecol, line["label"])
        s.set(r, F, km, X.INT)
        s.set(r, G, n, X.INT)
        s.set(r, H, tire_km, X.INT, formula=f"{X.ref(r, F)}*{X.ref(r, G)}")
        _amounts(s, r, rate, tire_km, preferential, share, I, J, K if preferential else None,
                 L if preferential else None, BILL, H)
        s.set(r, OBS, observation(v), X.MUTED)

    # Take or pay adjustment: the tire-km missing to reach the minimum, per line, at the same rate.
    adjust_rows = []
    if data["takeOrPay"]:
        for line in data["lines"]:
            missing = Decimal(str(line["tireKm"])) - Decimal(str(line.get("measuredTireKm", line["tireKm"])))
            if missing <= 0:
                continue
            r += 1
            adjust_rows.append(r)
            rate = Decimal(str(line["rate"])) if line["rate"] is not None else Decimal(0)
            s.set(r, C, "Take or pay", X.BOLD)
            s.set(r, Ecol, line["label"])
            s.set(r, H, missing, X.INT)
            _amounts(s, r, rate, missing, preferential, share, I, J, K if preferential else None,
                     L if preferential else None, BILL, H)
            s.set(r, OBS, f"Km-llanta para llegar a {E.fmt_int(data['takeOrPayKm'])} km × {E.fmt_int(line['tires'])} llantas", X.MUTED)

    # Totals.
    total = r + 1
    end = r
    s.set(total, B, "Total general", X.TOTAL)
    for c in range(C, OBS + 1):
        s.set(total, c, None, X.TOTAL)
    tires_total = sum(n for _, _, n in rows)
    s.set(total, G, tires_total, X.TOTAL_INT, formula=f"SUM({X.ref(first, G)}:{X.ref(last, G)})")
    s.set(total, H, Decimal(str(sum(Decimal(str(x["tireKm"])) for x in data["lines"]))), X.TOTAL_INT,
          formula=f"SUM({X.ref(first, H)}:{X.ref(end, H)})")
    a = data["amounts"]
    money_cols = [(K, a["cpk"]), (L, a["software"]), (M, a["subtotal"])] if preferential else [(J, a["subtotal"])]
    for c, value in money_cols:
        s.set(total, c, value, X.TOTAL_MONEY, formula=f"SUM({X.ref(first, c)}:{X.ref(end, c)})")

    # Invoice summary (like the "TOTAL FACTURACIÓN" block of the workbooks).
    label_col, value_col = BILL - 1, BILL
    r = total + 2
    vat_label = f"IVA {E.fmt_dec(vat_rate)}%"
    if preferential:
        cpk_ref, sw_ref = X.ref(total, K), X.ref(total, L)
        summary = [("CPK", a["cpk"], cpk_ref),
                   (f"{vat_label} sobre CPK", a["vat"], f"{X.ref(r, value_col)}*{vat_rate}/100"),
                   ("Software (sin IVA)", a["software"], sw_ref)]
    else:
        summary = [("Subtotal", a["subtotal"], X.ref(total, J)),
                   (vat_label, a["vat"], f"{X.ref(r, value_col)}*{vat_rate}/100")]
    for i, (label, value, formula) in enumerate(summary):
        s.set(r + i, label_col, label, X.BOLD)
        s.set(r + i, value_col, value, X.MONEY, formula=formula)
    t = r + len(summary)
    s.set(t, label_col, "TOTAL FACTURACIÓN", X.TOTAL)
    s.set(t, value_col, a["total"], X.TOTAL_MONEY, formula=f"SUM({X.ref(r, value_col)}:{X.ref(t - 1, value_col)})")

    note = t + 2
    s.set(note, B, f"Kilómetros {data['sourceLabel']} entre el {long_date(data['from'])} y el {long_date(data['to'])}. "
                   "Cada vehículo factura los kilómetros que recorrió por sus neumáticos de cada línea; la tarifa es la "
                   "de la fila que corresponde al kilometraje promedio de la flota. Valores antes de IVA, salvo el total.",
          X.NOTE)
    s.merge(note, B, note + 1, OBS)

    # Tariff table with the applied row highlighted.
    s.set(head - 1, TABLE, "Tabla de liquidación (tarifa por km-llanta, antes de IVA)", X.BOLD)
    s.set(head, TABLE, "Kilómetros", X.HEADER)
    for j, line in enumerate(data["lines"], 1):
        s.set(head, TABLE + j, line["label"], X.HEADER)
        s.width(TABLE + j, 16)
    for i, step in enumerate(data["steps"], 1):
        on = step == data["tableRow"]
        s.set(head + i, TABLE, step, X.ROW_ON if on else X.INT)
        for j, line in enumerate(data["lines"], 1):
            rate = data["rates"].get(str(line["id"]), {}).get(str(step))
            s.set(head + i, TABLE + j, Decimal(str(rate)) if rate not in (None, "") else None, X.ROW_ON_RATE if on else X.RATE)

    for c, w in {1: 2, B: 6, C: 11, D: 16, Ecol: 24, F: 11, G: 11, H: 14, I: 9, OBS: 30, TABLE: 12}.items():
        s.width(c, w)
    if preferential:
        for c, w in {J: 9, K: 15, L: 15, M: 16}.items():
            s.width(c, w)
    else:
        s.width(J, 16)
    return X.workbook([s])


def _amounts(s, r, rate, tire_km, preferential, share, I, J, K, L, BILL, H):
    if preferential:
        cpk_rate, sw_rate = rate * (1 - share), rate * share
        s.set(r, I, cpk_rate, X.RATE)
        s.set(r, J, sw_rate, X.RATE)
        s.set(r, K, tire_km * cpk_rate, X.MONEY, formula=f"{X.ref(r, H)}*{X.ref(r, I)}")
        s.set(r, L, tire_km * sw_rate, X.MONEY, formula=f"{X.ref(r, H)}*{X.ref(r, J)}")
        s.set(r, BILL, tire_km * rate, X.MONEY, formula=f"{X.ref(r, K)}+{X.ref(r, L)}")
    else:
        s.set(r, I, rate, X.RATE)
        s.set(r, BILL, tire_km * rate, X.MONEY, formula=f"{X.ref(r, H)}*{X.ref(r, I)}")
