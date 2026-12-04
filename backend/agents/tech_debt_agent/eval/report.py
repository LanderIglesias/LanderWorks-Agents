"""Resumen de la evaluacion: runs + clave + etiquetas -> un JSON con las cifras de la pagina.

Palabras fijas: un "run" es un analisis de un repo, numerado 1..N por repo;
meta = {runs, repos, analyses}.

Decisiones que fijan las cifras (cubiertas por tests):
- Claves de metrica: "1".."8", con la 5 partida en "5-tool" / "5-llm". Una entrada de la
  clave usa su `detector`; los senuelos de la 5 no tienen detector y cuentan en las dos.
- Un hallazgo cuenta para la clave de SU familia (detected por la de la entrada).
- Una familia `not_analyzed` (o ausente) en un run excluye ese run de las cifras de esa
  familia (la mitad "5-llm" tambien si la familia 8, la del LLM, no se analizo); los runs `error` quedan fuera de todo y van a meta.failed_runs.
- found_in "k of N": N = runs ok de esa familia en ese repo (no el 5 fijo).
"""

import json
import sys
from pathlib import Path

from .match import classify, entry_keys, norm_path

KEYS = ["1", "2", "3", "4", "5-tool", "5-llm", "6", "7", "8"]
LABELS = {"real", "false_positive"}
EVAL = Path(__file__).resolve().parent


def _grade_key(repo: str, run: int, ref: dict) -> list[str]:
    tail = f"{ref['line_start']}:{ref['rule'] or 'llm'}"
    files = [ref["file"], norm_path(ref["file"])]
    return [f"{repo}:{run}:{f}:{tail}" for f in dict.fromkeys(files)]


def _common(values: list[int]) -> int | None:
    return values[0] if values and len(set(values)) == 1 else None


def _differs(per_run: list[list]) -> bool:
    return any(x != per_run[0] for x in per_run[1:])


def _in(ids_per_run: list[list[str]], n: int) -> dict[str, str]:
    counts: dict[str, int] = {}
    for ids in ids_per_run:
        for i in ids:
            counts[i] = counts.get(i, 0) + 1
    return {i: f"{k} of {n}" for i, k in sorted(counts.items())}


def _repo_summary(repo: str, runs: list[dict], key: list[dict], grades: dict, used: set) -> dict:
    entries = [e for e in key if e["repo"] == repo]
    classified = {r["run"]: classify(r["report"], entries) for r in runs}
    out = {}
    for k in KEYS:
        fam_id = int(k[0])
        mine = [e for e in entries if k in entry_keys(e)]
        planted_ids = [e["id"] for e in mine if e["kind"] == "planted"]
        ok, skipped, rows = [], [], []
        det_ids, wrong_ids, fp_ids, unpl_refs = [], [], [], []
        for r in runs:
            fam = next((f for f in r["report"]["families"] if f["id"] == fam_id), None)
            llm_fam = next((f for f in r["report"]["families"] if f["id"] == 8), None)
            # Familia 8 = LLM: si fallo, la mitad LLM de la 5 tampoco se hizo (la 5 sigue "ok").
            no_llm = k == "5-llm" and (llm_fam is None or llm_fam["status"] != "ok")
            if fam is None or fam["status"] != "ok" or no_llm:
                skipped.append(r["run"])
                continue
            ok.append(r["run"])
            c = classified[r["run"]]
            det = [i for i in c["detected"] if i in planted_ids]
            wrong = [p["id"] for p in c["wrong_family"] if p["family"] == k]
            fp = [p["id"] for p in c["decoy_fp"] if p["family"] == k]
            real = bad = unl = 0
            mine_unpl = [u for u in c["unplanned"] if u["family"] == k]
            unpl_refs.append(
                sorted(
                    (
                        norm_path(u["file"]),
                        u["line_start"] or 0,
                        u["line_end"] or 0,
                        u["rule"] or "",
                    )
                    for u in mine_unpl
                )
            )
            for ref in mine_unpl:
                g = next((grades[x] for x in _grade_key(repo, r["run"], ref) if x in grades), None)
                if g is None:
                    unl += 1
                    continue
                used.update(x for x in _grade_key(repo, r["run"], ref) if x in grades)
                if g["label"] not in LABELS:
                    raise ValueError(f"invalid label {g['label']!r}; use one of {sorted(LABELS)}")
                real, bad = real + (g["label"] == "real"), bad + (g["label"] == "false_positive")
            det_ids.append(det)
            wrong_ids.append(wrong)
            fp_ids.append(fp)
            rows.append(
                {
                    "run": r["run"],
                    "detected": len(det),
                    "wrong_family": len(wrong),
                    "decoy_fp": len(fp),
                    "unplanned_real": real,
                    "unplanned_fp": bad,
                    "unlabelled": unl,
                }
            )
        s = {
            "planted": len(planted_ids),
            "decoys": sum(e["kind"] == "decoy" for e in mine),
            "ok_runs": len(ok),
            "not_analyzed_runs": skipped,
            "per_run": rows,
            "wrong_family_in": _in(wrong_ids, len(ok)),
            "decoy_fp_in": _in(fp_ids, len(ok)),
            "unplanned_real": sum(x["unplanned_real"] for x in rows),
            "unplanned_fp": sum(x["unplanned_fp"] for x in rows),
            "unlabelled": sum(x["unlabelled"] for x in rows),
        }
        # ponytail: si una clave mezclara detectores se trata como LLM (por run, sin escalar).
        if any(e.get("detector") == "llm" for e in mine if e["kind"] == "planted"):
            found = _in(det_ids, len(ok))
            s["found_in"] = {i: found.get(i, f"0 of {len(ok)}") for i in planted_ids}
            s.update(detected=None, wrong_family=None, decoy_fp=None)
        else:
            vals = {
                m: _common([x[m] for x in rows]) for m in ("detected", "wrong_family", "decoy_fp")
            }
            # Estable = mismos ids (y mismos no planificados) en cada run, no solo mismas cuentas.
            ids = {"detected": det_ids, "wrong_family": wrong_ids, "decoy_fp": fp_ids}
            varied = [m for m, v in ids.items() if vals[m] is None or _differs(v)]
            if _differs(unpl_refs):
                varied.append("unplanned")
            s.update({m: (None if m in varied else v) for m, v in vals.items()})
            s.update(unstable=bool(varied), varied=varied)
        out[k] = s
    return out


def summarize(runs: list[dict], key: list[dict], grades: dict, meta: dict) -> dict:
    seen = set()
    for r in runs:
        if (r["repo"], r["run"]) in seen:
            raise ValueError(f"duplicate run {r['repo']} {r['run']}")
        seen.add((r["repo"], r["run"]))
        if r["status"] == "ok" and r["report"] is None:
            raise ValueError(f"run {r['repo']} {r['run']} is ok but has no report")
    repos = sorted({r["repo"] for r in runs})
    ok = sorted((r for r in runs if r["status"] == "ok"), key=lambda r: (r["repo"], r["run"]))
    used: set[str] = set()
    summary_repos = {
        repo: _repo_summary(repo, [r for r in ok if r["repo"] == repo], key, grades, used)
        for repo in repos
    }
    return {
        "meta": {
            "runs": (
                max(len([r for r in runs if r["repo"] == repo]) for repo in repos) if repos else 0
            ),
            "repos": len(repos),
            "analyses": len(runs),
            "failed_runs": [
                {"repo": r["repo"], "run": r["run"]}
                for r in sorted(runs, key=lambda r: (r["repo"], r["run"]))
                if r["status"] != "ok"
            ],
            "freeze_commit": meta["freeze_commit"],
            "analyzer_commit": meta["analyzer_commit"],
            "stopped": meta.get("stopped"),
            "interrupted": meta.get("interrupted", False),
        },
        "repos": summary_repos,
        "scores": [
            {
                "repo": r["repo"],
                "run": r["run"],
                "score": r["report"]["score"],
                "grade": r["report"]["grade"],
            }
            for r in ok
        ],
        "cost_usd": round(sum(r["cost_usd"] for r in runs), 4),
        "stale_grades": sorted(set(grades) - used),
    }


def main(argv: list[str] | None = None, key: list[dict] | None = None) -> Path:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit(
            "usage: python -m backend.agents.tech_debt_agent.eval.report <results_dir>"
        )
    res = Path(argv[0])
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(res.glob("*-r*.json"))]
    meta = json.loads((res / "meta.json").read_text(encoding="utf-8"))
    gpath = res.parent / f"{res.name}.grades.json"
    grades = json.loads(gpath.read_text(encoding="utf-8")) if gpath.exists() else {}
    if key is None:
        key = json.loads((EVAL / "answer_key.json").read_text(encoding="utf-8"))
    out = res.parent / f"{res.name}.summary.json"
    out.write_text(
        json.dumps(summarize(runs, key, grades, meta), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out


if __name__ == "__main__":
    print(main())
