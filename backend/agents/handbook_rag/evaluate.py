"""Evaluación de la búsqueda.

python -m backend.agents.handbook_rag.evaluate check [--split dev|test]
python -m backend.agents.handbook_rag.evaluate run --split dev|test [--configs C0,...,C6]
"""

import argparse
import hashlib
import inspect
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean

from psycopg.conninfo import conninfo_to_dict

from . import chunker
from .access import group_for_path, groups_for_role
from .db import connect, read_meta
from .embeddings import Embedder
from .evalset import Question, check, load_questions
from .measure import CONTENT_DIR, load_probes
from .metrics import bootstrap_ci, first_rank, paired_diff, question_scores
from .rerank import RERANK_DEPTH, RERANK_MODEL
from .retrieve import CONFIGS, DIMS, LEXICAL, check_index, retrieve
from .search import CANDIDATES, COMMON_SHARE, Hit, Lexical, question_terms, rrf, search
from .splitter import DETECTOR_VERSION, OLLAMA_URL, PROMPT, SPLIT_MODEL, needs_split, split

EVAL_DIR = Path(__file__).with_name("eval")
RESULTS_DIR = Path(__file__).with_name("results")
CACHE_FILE = Path(__file__).with_name("data") / "embeddings.sqlite"
FREEZE_FILE = EVAL_DIR / "freeze.json"
URL_VARS = {"sections": "HANDBOOK_EVAL_DATABASE_URL", "windows": "HANDBOOK_EVAL_C0_DATABASE_URL"}
LIMIT = 10  # MRR@10; Hit@8 mira los 8 primeros
PAIRS = [("C1", "C0"), ("C3", "C1"), ("C3", "C2"), ("C4", "C3"), ("C5", "C3"), ("C6", "C3")]
METRICS = ("hit8", "rr10", "full8")
VARIANTS: tuple[Lexical, ...] = ("websearch", "or", "or_rare")


def questions_file(split: str) -> Path:
    return EVAL_DIR / f"questions_{split}.json"


def check_split(split: str) -> list[str]:
    questions = load_questions(questions_file(split))
    paths = {e.path for q in questions for part in q.parts for e in part}
    texts = {
        p: (CONTENT_DIR / p).read_text(encoding="utf-8")
        for p in paths
        if (CONTENT_DIR / p).is_file()
    }
    chunks = {p: chunker.chunk_markdown(p, t) for p, t in texts.items()}
    # Las ventanas de C0 se comprueban en cuanto existan (Task 3)
    window_chunks = getattr(chunker, "window_chunks", None)
    windows = {p: window_chunks(p, t) for p, t in texts.items()} if window_chunks else None
    probes = [p["question"] for p in load_probes()]
    problems = [
        f"{q.id}: está en questions_{split}.json pero dice split {q.split!r}"
        for q in questions
        if q.split != split
    ]
    problems += check(questions, chunks, windows, probes)
    print(
        f"{split}: {len(questions)} preguntas {dict(Counter(q.type for q in questions))}, "
        f"{sum(q.paraphrased for q in questions)} paráfrasis, "
        f"ventanas {'sí' if windows is not None else 'no'}"
    )
    return problems


# --- run -------------------------------------------------------------------


def jobs(questions: list[Question]) -> list[tuple[Question, str, bool]]:
    """(pregunta, rol, se puntúa). Una sin permiso va dos veces: con su rol solo se mira
    que no haya fuga; con el rol autorizado se puntúa. Las sin respuesta no se puntúan."""
    out = []
    for q in questions:
        if q.type == "forbidden":
            out += [(q, q.role, False), (q, q.authorized_role, True)]
        else:
            out.append((q, q.role, q.type != "unanswerable"))
    return out


def leaks(hits: list[Hit], role: str) -> list[str]:
    """Rutas devueltas que el rol no puede ver. Una carpeta sin grupo también cuenta."""
    groups = groups_for_role(role)
    return [h.path for h in hits if group_for_path(h.path) not in groups]


def split_rate(questions: list[Question], divided: dict[str, tuple[list[str], bool]]) -> dict:
    """Por tipo: cuántas detecta needs_split y cuántas acaban divididas. En las directas,
    los detectados son falsos positivos del detector."""
    out: dict[str, Counter] = {}
    for q in questions:
        c = out.setdefault(q.type, Counter(n=0, detected=0, divided=0, fallback=0))
        c["n"] += 1
        if needs_split(q.question):
            c["detected"] += 1
            subs, fallback = divided.get(q.question, ([q.question], False))
            c["divided"] += len(subs) > 1
            c["fallback"] += fallback
    return {t: dict(c) for t, c in out.items()}


def summarize(rows: list[dict], configs: list[str], pairs: list[tuple[str, str]]) -> dict:
    """Media e intervalo por tipo y configuración, y diferencias pareadas a - b."""
    scored = [r for r in rows if r["scored"]]
    groups = {"all": scored} | {
        t: [r for r in scored if r["type"] == t] for t in dict.fromkeys(r["type"] for r in scored)
    }
    summary = {}
    for name, rs in groups.items():
        by_config = {}
        for c in configs:
            by_config[c] = {"n": len(rs)}
            for m in METRICS:
                if values := [r["configs"][c][m] for r in rs if m in r["configs"][c]]:
                    lo, hi = bootstrap_ci(values)
                    by_config[c][m] = {"mean": fmean(values), "lo": lo, "hi": hi}
        diffs = {}
        for a, b in pairs:
            if a in configs and b in configs:
                diffs[f"{a} - {b}"] = {
                    m: paired_diff(
                        [r["configs"][a][m] for r in rs if m in r["configs"][a]],
                        [r["configs"][b][m] for r in rs if m in r["configs"][b]],
                    )
                    for m in METRICS
                    if any(m in r["configs"][a] for r in rs)
                }
        summary[name] = {"configs": by_config, "paired_diff": diffs}
    return summary


def runs(configs: list[str], variants: list[str]) -> list[tuple[str, str, str | None]]:
    """(clave, configuración, variante léxica). Las densas no tienen variante: una sola fila."""
    return [
        (c, c, None) if CONFIGS[c].mode == "dense" or not variants else (f"{c}/{v}", c, v)
        for c in configs
        for v in ([None] if CONFIGS[c].mode == "dense" or not variants else variants)
    ]


def run_pairs(keys: list[str]) -> list[tuple[str, str]]:
    """PAIRS con la misma variante a los dos lados, y cada variante de C2 y C3 frente a websearch."""

    def same(c: str, variant: str) -> str:
        return next((k for k in keys if k in (c, f"{c}/{variant}")), "")

    variants = sorted({k.split("/")[1] for k in keys if "/" in k}) or [""]
    out = [(same(a, v), same(b, v)) for a, b in PAIRS for v in variants]
    out += [
        (f"{c}/{v}", f"{c}/websearch") for c in ("C2", "C3") for v in variants if v != "websearch"
    ]
    return [(a, b) for a, b in dict.fromkeys(out) if a in keys and b in keys]


def choose_lexical(summary: dict, latency: dict, variants: list[str]) -> str:
    """Regla fijada antes de ejecutar (plan, Task 8, Step 3b): C3 con todas las puntuadas.
    Si la mejor y la peor distan menos de 0,04 en Hit@8, or_rare; si no, mayor Hit@8,
    desempate por MRR@10 y después por p95 (menor es mejor)."""
    c3 = summary["all"]["configs"]
    hit = {v: c3[f"C3/{v}"]["hit8"]["mean"] for v in variants}
    if max(hit.values()) - min(hit.values()) < 0.04 - 1e-9:
        return "or_rare"
    return max(
        variants,
        key=lambda v: (hit[v], c3[f"C3/{v}"]["rr10"]["mean"], -latency[f"C3/{v}"]["p95"]),
    )


def or_rare_terms(conn, questions: list[Question]) -> dict:
    """Cuántos términos de cada pregunta descarta or_rare con COMMON_SHARE. Si los descarta
    todos, search() vuelve a usarlos todos."""
    per_question = {}
    for q in questions:
        terms = question_terms(conn, q.question)
        per_question[q.id] = {
            "terms": len(terms),
            "dropped": sum(share > COMMON_SHARE for _, share in terms),
        }
    counts = list(per_question.values())
    return {
        "common_share": COMMON_SHARE,
        "dropped_share": sum(c["dropped"] for c in counts)
        / max(sum(c["terms"] for c in counts), 1),
        "all_dropped": sum(c["terms"] > 0 and c["dropped"] == c["terms"] for c in counts),
        "per_question": per_question,
    }


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[round(q * (len(ordered) - 1))]


def eval_connections(indexes: set[str]) -> dict:
    conns = {}
    for index in sorted(indexes):
        url = os.environ.get(URL_VARS[index])
        if not url:
            raise SystemExit(f"Falta {URL_VARS[index]}")
        if "eval" not in conninfo_to_dict(url).get("dbname", ""):
            raise SystemExit(f"{URL_VARS[index]} no apunta a una base de evaluación (*eval*)")
        conns[index] = connect(url)
        check_index(conns[index], index)  # antes de gastar nada
    return conns


def split_turn(questions: list[Question]) -> tuple[dict, dict, dict]:
    """Primer turno en la GPU: todas las divisiones, una vez por pregunta. Devuelve las
    respuestas del modelo por prompt (retrieve las vuelve a leer), las subpreguntas y el tiempo."""
    from .splitter import ollama_complete

    raw, divided, seconds = {}, {}, {}

    def record(prompt: str) -> str:
        raw[prompt] = ollama_complete(prompt)
        return raw[prompt]

    for q in questions:
        if q.question in divided or not needs_split(q.question):
            continue
        start = time.perf_counter()
        divided[q.question] = split(q.question, record)
        seconds[q.question] = time.perf_counter() - start
    if raw:
        unload_ollama()
    return raw, divided, seconds


def unload_ollama() -> None:
    """keep_alive 0 descarga el modelo; se espera a que deje la VRAM antes del reranker."""
    base = OLLAMA_URL.removesuffix("/v1")
    body = json.dumps({"model": SPLIT_MODEL, "keep_alive": 0}).encode()
    request = urllib.request.Request(
        f"{base}/api/generate", body, {"Content-Type": "application/json"}
    )
    urllib.request.urlopen(request, timeout=60).read()
    for _ in range(60):
        with urllib.request.urlopen(f"{base}/api/ps", timeout=10) as response:
            loaded = [m.get("model") for m in json.load(response).get("models", [])]
        if SPLIT_MODEL not in loaded:
            return
        time.sleep(1)
    raise RuntimeError(f"Ollama sigue con {SPLIT_MODEL} cargado: no se carga el reranker")


def embed_turn(texts: list[str], max_usd: float):
    """Embeddings de preguntas y subpreguntas, precalculados: no cuentan en la latencia."""
    from openai import OpenAI

    embedder = Embedder(OpenAI(max_retries=8), CACHE_FILE, DIMS, max_usd)
    # search() limpia la pregunta así antes de pedir el embedding
    texts = list(dict.fromkeys(t.replace("\0", " ").strip() for t in texts))
    print(f"Embeddings: {len(texts)} textos, {len(embedder.uncached(texts))} fuera de la caché")
    try:
        table = dict(zip(texts, embedder.embed(texts), strict=True))
    finally:
        print(f"Gastado en embeddings: {embedder.spent_usd:.4f} $ (tope {max_usd} $)")
    return (lambda batch: [table[t] for t in batch]), embedder.spent_usd


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def run_params(conns: dict, configs: list[str]) -> dict:
    return {
        "git_commit": git("rev-parse", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "indexes": {name: read_meta(conn) for name, conn in conns.items()},
        "configs": {c: asdict(CONFIGS[c]) for c in configs},
        "candidates": CANDIDATES,
        "rrf_k": inspect.signature(rrf).parameters["k"].default,
        "lexical": inspect.signature(search).parameters["lexical"].default,
        "limit": LIMIT,
        "rerank_model": RERANK_MODEL,
        "rerank_depth": RERANK_DEPTH,
        "split_model": SPLIT_MODEL,
        "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(),
        "detector_version": DETECTOR_VERSION,
    }


def run(split_name: str, configs: list[str], max_usd: float, variants: list[str]) -> None:
    if split_name == "test" and not FREEZE_FILE.exists():
        raise SystemExit("El test no está congelado: falta eval/freeze.json (Task 9)")
    questions = load_questions(questions_file(split_name))
    conns = eval_connections({CONFIGS[c].index for c in configs})

    # Turno 1: el modelo que divide ocupa casi toda la VRAM; después se descarga
    raw, divided, split_seconds = {}, {}, {}
    if any(CONFIGS[c].split for c in configs):
        raw, divided, split_seconds = split_turn(questions)
        print(f"Divididas {len(divided)} preguntas con {SPLIT_MODEL}")
    subquestions = [s for subs, _ in divided.values() for s in subs]
    embed, spent = embed_turn([q.question for q in questions] + subquestions, max_usd)

    # Turno 2: reranker y búsquedas, nunca a la vez que el modelo de Ollama
    score = None
    if any(CONFIGS[c].rerank for c in configs):
        from .rerank import cross_encoder_scorer

        score = cross_encoder_scorer()
        score([("warm up", "warm up")])  # la primera llamada a CUDA no cuenta en la latencia

    plan = runs(configs, variants)
    keys = [k for k, _, _ in plan]
    rows = []
    for q, role, scored in jobs(questions):
        row = {"id": q.id, "type": q.type, "role": role, "scored": scored, "configs": {}}
        for key, c, lexical in plan:
            start = time.perf_counter()
            r = retrieve(
                conns, q.question, role, c,
                embed=embed, complete=raw.__getitem__, score=score, limit=LIMIT, lexical=lexical,
            )  # fmt: skip
            latency = time.perf_counter() - start
            if CONFIGS[c].split:
                latency += split_seconds.get(q.question, 0.0)
            if bad := leaks(r.hits, role):
                print(f"FUGA: {q.id} con {key} y rol {role} devuelve {bad}", file=sys.stderr)
                sys.exit(2)
            results = [(h.path, h.body) for h in r.hits]
            entry = {
                "ranks": [first_rank(results, part) for part in q.parts],
                "subquestions": r.subquestions,
                "fallback": r.fallback,
                "latency_s": round(latency, 4),
                "hits": [f"{h.path}#{h.anchor}" for h in r.hits],
            }
            row["configs"][key] = entry | (question_scores(results, q) if scored else {})
        rows.append(row)

    latency = {
        k: {
            "p50": percentile([r["configs"][k]["latency_s"] for r in rows], 0.5),
            "p95": percentile([r["configs"][k]["latency_s"] for r in rows], 0.95),
        }
        for k in keys
    }
    summary = summarize(rows, keys, run_pairs(keys))
    chosen = (
        choose_lexical(summary, latency, variants)
        if "C3" in configs and len(variants) > 1
        else None
    )
    out = RESULTS_DIR / f"eval_{split_name}.json"
    report = {
        "split": split_name,
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "params": run_params(conns, configs),
        "embedding_usd": spent,
        "leaks": 0,
        "split_rate": split_rate(questions, divided),
        "lexical": {"variants": variants, "chosen_by_rule": chosen, "in_configs": LEXICAL},
        "or_rare_terms": (
            or_rare_terms(conns["sections"], questions) if "sections" in conns else None
        ),
        "latency_s": latency,
        "summary": summary,
        "questions": rows,
    }
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for k in keys:
        s = summary["all"]["configs"][k]
        print(
            f"{k}: Hit@8 {s['hit8']['mean']:.2f}  MRR@10 {s['rr10']['mean']:.2f}"
            f"  p50 {latency[k]['p50']:.2f} s  p95 {latency[k]['p95']:.2f} s"
        )
    if chosen:
        print(f"Variante léxica según la regla: {chosen} (en CONFIGS: {LEXICAL})")
    print(f"Fugas: 0. Resultados en {out}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="evaluate")
    sub = parser.add_subparsers(dest="command", required=True)
    p_check = sub.add_parser("check", help="comprueba las preguntas contra el manual descargado")
    p_check.add_argument("--split", choices=["dev", "test"])
    p_run = sub.add_parser("run", help="ejecuta las configuraciones y escribe results/")
    p_run.add_argument("--split", choices=["dev", "test"], required=True)
    p_run.add_argument("--configs", default=",".join(CONFIGS))
    p_run.add_argument("--max-usd", type=float, default=0.05, help="tope de los embeddings")
    p_run.add_argument("--lexical", default=",".join(VARIANTS), help="variantes léxicas a comparar")
    args = parser.parse_args()

    if args.command == "check":
        splits = [args.split] if args.split else ["dev", "test"]
        problems = [p for s in splits for p in check_split(s)]
        for problem in problems:
            print(problem)
        sys.exit(1 if problems else 0)
    if args.command == "run":
        from dotenv import load_dotenv

        load_dotenv()
        configs = args.configs.split(",")
        if unknown := [c for c in configs if c not in CONFIGS]:
            parser.error(f"configuraciones desconocidas: {unknown}")
        variants = args.lexical.split(",")
        if bad := [v for v in variants if v not in VARIANTS]:
            parser.error(f"variantes léxicas desconocidas: {bad}")
        run(args.split, configs, args.max_usd, variants)


if __name__ == "__main__":
    main()
