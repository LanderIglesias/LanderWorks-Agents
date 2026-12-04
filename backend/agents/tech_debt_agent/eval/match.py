"""Emparejado de hallazgos del analizador con la clave de respuestas.

Regla (spec "Matching rule"): un hallazgo casa con una entrada si tienen el mismo
archivo (normalizado) y sus lineas se solapan (inclusivo). Si alguna de las dos
partes no tiene lineas, decide solo el archivo.
"""

from typing import Any


def family_key(finding: dict) -> str:
    """ "1".."8"; la familia 5 se parte en 5-tool (rule) y 5-llm (sin rule)."""
    fam = int(finding["family"])
    if fam == 5:
        return "5-llm" if finding.get("rule") is None else "5-tool"
    return str(fam)


def entry_keys(entry: dict) -> list[str]:
    """Claves de metrica a las que cuenta una entrada de la clave.

    Familia 5: el plantado va a 5-tool/5-llm segun su `detector`. Los senuelos no
    tienen detector y pueden saltar por cualquiera de los dos, asi que cuentan en
    las dos claves.
    """
    fam = int(entry["family"])
    if fam != 5:
        return [str(fam)]
    if entry["kind"] == "planted":
        return [f"5-{entry['detector']}"]
    return ["5-tool", "5-llm"]


def norm_path(path: str | None) -> str:
    p = (path or "").replace("\\", "/").lower()  # semillas en minusculas; checkout de Windows
    return p[2:] if p.startswith("./") else p


def _lines_overlap(f: dict, lines: list[int] | None) -> bool:
    start = f.get("line_start")
    if start is None or not lines:
        return True
    end = f.get("line_end")
    if end is None:
        end = start  # sin line_end: una sola linea
    return start <= lines[1] and end >= lines[0]


def matches(f: dict, entry: dict) -> bool:
    return norm_path(f.get("file")) == norm_path(entry["file"]) and _lines_overlap(
        f, entry.get("lines")
    )


def iter_findings(report: dict):
    for fam in report["families"]:
        yield from fam["findings"]


def _ref(f: dict) -> dict[str, Any]:
    return {
        "family": family_key(f),
        "file": f["file"],
        "line_start": f.get("line_start"),
        "line_end": f.get("line_end"),
        "rule": f.get("rule"),
        "title": f["title"],
    }


def classify(report: dict, entries: list[dict]) -> dict:
    """Clasifica los hallazgos de un informe contra las entradas de UN repo.

    Un hallazgo ancho puede casar a la vez con un plantado y con un senuelo: cuenta en
    los dos sitios (el spec aplica cada regla por separado). Un senuelo cuenta una vez
    por (senuelo, familia del hallazgo) aunque lo toquen varios hallazgos.
    """
    detected: list[str] = []
    other: list[dict] = []
    decoy_fp: list[dict] = []
    unplanned: list[dict] = []
    for f in iter_findings(report):
        hits = [e for e in entries if matches(f, e)]
        if not hits:
            unplanned.append(_ref(f))
        for e in hits:
            pair = {"id": e["id"], "family": family_key(f)}
            if e["kind"] == "decoy":
                if pair not in decoy_fp:
                    decoy_fp.append(pair)
            elif int(f["family"]) == int(e["family"]):
                if e["id"] not in detected:
                    detected.append(e["id"])
            elif pair not in other:
                other.append(pair)
    wrong_family = [p for p in other if p["id"] not in detected]
    return {
        "detected": detected,
        "wrong_family": wrong_family,
        "decoy_fp": decoy_fp,
        "unplanned": unplanned,
    }
