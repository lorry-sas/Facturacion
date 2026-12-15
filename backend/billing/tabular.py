"""Reading and writing the spreadsheets users exchange with the module (km per vehicle, fleet).

CSV (``;``, ``,`` or tab, as Excel in Spanish saves it) and .xlsx (first sheet). The .xlsx reader uses only the
standard library so the module adds no dependency."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET


class TableError(ValueError):
    pass


MAX_ROWS = 20000
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def header_key(text) -> str:
    s = unicodedata.normalize("NFD", str(text or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def plate(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())[:10]


def number(value) -> Decimal | None:
    """Spanish or English number as people type it: '12.345', '12.345,6', '12345.6', '$ 1.200'."""
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    s = re.sub(r"[$\s]", "", str(value))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def read_table(name: str, data: bytes) -> list[list[str]]:
    """Rows of the first sheet, without empty rows."""
    if name.lower().endswith(".xlsx"):
        rows = _read_xlsx(data)
    elif name.lower().endswith((".csv", ".txt")):
        rows = _read_csv(data)
    else:
        raise TableError("Usa un archivo .csv o .xlsx.")
    rows = [r for r in rows if any(str(x).strip() for x in r)]
    if len(rows) > MAX_ROWS:
        raise TableError(f"El archivo tiene más de {MAX_ROWS} filas.")
    return rows


def _read_csv(data: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TableError("No pude leer el texto del archivo.")
    first = text.splitlines()[0] if text else ""
    delim = "\t" if "\t" in first else (";" if first.count(";") >= first.count(",") else ",")
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _read_xlsx(data: bytes) -> list[list[str]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise TableError("El archivo .xlsx está dañado o no es de Excel.")
    if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
        raise TableError("El archivo .xlsx es demasiado grande.")
    try:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        sheet = _first_sheet(z)
        root = ET.fromstring(z.read(sheet))
    except (KeyError, ET.ParseError):
        raise TableError("No pude leer la primera hoja del archivo .xlsx.")
    rows = []
    for r in root.iter(f"{{{_NS['m']}}}row"):
        out: list[str] = []
        for c in r.findall("m:c", _NS):
            col = _col_index(c.get("r", ""))
            while col is not None and len(out) < col:
                out.append("")
            t, v = c.get("t"), c.find("m:v", _NS)
            if t == "s" and v is not None:
                out.append(shared[int(v.text)])
            elif t == "inlineStr":
                out.append("".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t")))
            else:
                out.append(v.text if v is not None and v.text else "")
        rows.append(out)
        if len(rows) > MAX_ROWS + 1:
            break
    return rows


def _first_sheet(z: zipfile.ZipFile) -> str:
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    first = wb.find("m:sheets/m:sheet", _NS)
    rid = first.get(_REL) if first is not None else None
    if rid and "xl/_rels/workbook.xml.rels" in z.namelist():
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        for rel in rels:
            if rel.get("Id") == rid:
                target = rel.get("Target").lstrip("/")
                return target if target.startswith("xl/") else f"xl/{target}"
    return "xl/worksheets/sheet1.xml"


def _col_index(ref: str) -> int | None:
    m = re.match(r"([A-Z]+)", ref)
    if not m:
        return None
    n = 0
    for ch in m.group(1):
        n = n * 26 + ord(ch) - 64
    return n - 1


def to_csv(rows: list[list]) -> bytes:
    """CSV that Excel in Spanish opens directly (``;`` and UTF-8 with BOM)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for r in rows:
        w.writerow(["" if x is None else x for x in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")


# ---------- km per vehicle ----------

KM_COLUMNS = {
    "plate": ("placa", "vehiculo", "vhc", "placa_vehiculo"),
    "start": ("odometro_inicial", "km_inicial", "lectura_inicial", "odometro_inicio"),
    "end": ("odometro_final", "km_final", "lectura_final", "odometro_fin"),
    "km": ("km", "km_recorridos", "kilometros", "kilometros_recorridos", "km_periodo", "distancia", "distancia_km"),
    "days": ("dias", "dias_operados", "dias_con_datos"),
    "no_signal": ("dias_sin_senal", "sin_senal"),
    "max_day": ("max_km_dia", "km_max_dia", "maximo_diario"),
    "note": ("observacion", "observaciones", "nota", "notas"),
}


def parse_km(rows: list[list[str]]) -> dict:
    """km readings per plate. Needs ``placa`` and ``km_recorridos``, or both odometers (km = final − initial)."""
    if len(rows) < 2:
        raise TableError("El archivo no tiene filas de vehículos.")
    head = [header_key(h) for h in rows[0]]
    idx = {k: next((i for i, h in enumerate(head) if h in names), None) for k, names in KM_COLUMNS.items()}
    if idx["plate"] is None or (idx["km"] is None and (idx["start"] is None or idx["end"] is None)):
        raise TableError("El archivo necesita la columna placa y km_recorridos, o odometro_inicial y odometro_final.")

    def cell(r, k):
        i = idx[k]
        return r[i] if i is not None and i < len(r) else None

    out, errors, duplicates = {}, [], []
    for n, r in enumerate(rows[1:], start=2):
        p = plate(cell(r, "plate"))
        if not p:
            errors.append(f"Fila {n} sin placa")
            continue
        start, end, km = number(cell(r, "start")), number(cell(r, "end")), number(cell(r, "km"))
        if km is None and start is not None and end is not None:
            km = end - start
        if km is None:
            errors.append(f"{p}: sin km ni odómetros")
            continue
        if p in out:
            duplicates.append(p)
        intn = lambda x: None if x is None else int(x.to_integral_value())
        out[p] = {"plate": p, "km": intn(km), "odometerStart": intn(start), "odometerEnd": intn(end),
                  "days": intn(number(cell(r, "days"))), "noSignalDays": intn(number(cell(r, "no_signal"))),
                  "maxDayKm": intn(number(cell(r, "max_day"))), "note": str(cell(r, "note") or "").strip()[:160]}
    return {"readings": list(out.values()), "errors": errors, "duplicates": duplicates}
