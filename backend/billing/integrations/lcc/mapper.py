"""Response parser / domain mapper for Lorry Control Center fleet payloads."""
from __future__ import annotations

import re

from ...tabular import plate as clean_plate

KINDS = {
    "original": "original",
    "nueva": "original",
    "nuevo": "original",
    "new": "original",
    "retread": "retread",
    "reencauche": "retread",
    "reencauchada": "retread",
    "rencauche": "retread",
}


def normalize_size(size) -> str:
    """'295/80 R 22.5', '295/80r22,5' and '295/80R22.5' are the same size."""
    return re.sub(r"\s+", "", str(size or "")).upper().replace(",", ".")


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
                unmatched.append({
                    "plate": p,
                    "size": normalize_size(t.get("size")),
                    "kind": normalize_kind(t.get("kind")),
                    "count": count,
                })
                continue
            tires[str(line.pk)] = tires.get(str(line.pk), 0) + count
        out[p] = {"plate": p, "vehicle_type": str(v.get("type") or "")[:40], "tires": tires}
    return {"vehicles": list(out.values()), "unmatched": unmatched, "duplicates": sorted(set(duplicates))}
