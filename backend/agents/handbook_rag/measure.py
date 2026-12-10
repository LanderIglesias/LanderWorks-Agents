"""Mediciones con las que se deciden los parámetros. Escribe JSON en results/.

python -m backend.agents.handbook_rag.measure space
python -m backend.agents.handbook_rag.measure probes [--label neon-like]
python -m backend.agents.handbook_rag.measure links
"""

import argparse
import html
import json
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from .chunker import page_url
from .db import connect, read_meta
from .search import COMMON_SHARE, question_terms, search

RESULTS_DIR = Path(__file__).with_name("results")
PROBES_FILE = Path(__file__).with_name("probes.json")
CONTENT_DIR = Path(__file__).with_name("data") / "handbook" / "content"
VARIANTS = [
    ("dense", "or"),
    *[
        (mode, lexical)
        for mode in ("lexical", "hybrid")
        for lexical in ("or", "websearch", "or_rare")
    ],
]
RUNS = 5
LINKS = 50
MAX_MB = 700  # Neon gratis da 1 GB: el resto es margen para la caché y las actualizaciones
MB = 2**20


def project_mb(sample_bytes: int, sample_n: int, total_n: int) -> float:
    return sample_bytes / sample_n * total_n / MB


def choose_dims(projected_mb: float) -> int:
    return 768 if projected_mb <= MAX_MB else 512


def space(conn: psycopg.Connection) -> dict:
    """Tamaño real de las tablas de búsqueda, con TOAST e índices, y su proyección."""
    meta = read_meta(conn)
    heap, toast, tsv, unique, pkey, lexemes, total = conn.execute(
        "SELECT pg_relation_size('chunks'),"
        " pg_table_size('chunks') - pg_relation_size('chunks'),"
        " pg_relation_size('chunks_tsv'), pg_relation_size('chunks_path_ord_key'),"
        " pg_relation_size('chunks_pkey'), pg_total_relation_size('lexeme_df'),"
        " pg_total_relation_size('chunks') + pg_total_relation_size('lexeme_df')"
    ).fetchone()
    known = heap + toast + tsv + unique + pkey + lexemes
    parts = {
        "chunks_table": heap,
        "chunks_toast_and_maps": toast,
        "index_tsv": tsv,
        "index_path_ord": unique,
        "index_id": pkey,
        "index_other": total - known,  # HNSW, si se añade
        "lexeme_df": lexemes,
    }
    projected = project_mb(total, meta["chunks"], meta["total_chunks"])
    return {
        "total_mb": round(total / MB, 3),
        "projected_mb": round(projected, 2),
        "limit_mb": MAX_MB,
        "fits": projected <= MAX_MB,
        "dims_to_use": choose_dims(projected) if meta["dims"] == 768 else meta["dims"],
        "breakdown_mb": {name: round(size / MB, 3) for name, size in parts.items()},
        "index_meta": meta,
    }


def write_result(name: str, result: dict) -> None:
    RESULTS_DIR.mkdir(exist_ok=True)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    (RESULTS_DIR / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
    print(text, f"-> results/{name}.json", sep="")


def score(ranks: list[int | None], k: int = 8) -> dict:
    """Hit@k y MRR@k: solo cuentan las posiciones hasta k."""
    found = [r for r in ranks if r is not None and r <= k]
    return {"hit": len(found) / len(ranks), "mrr": sum(1 / r for r in found) / len(ranks)}


def load_probes() -> list[dict]:
    """20 preguntas para elegir parámetros. No son de la evaluación ni se reutilizan en ella."""
    return json.loads(PROBES_FILE.read_text(encoding="utf-8"))


def _flat(text: str) -> str:
    return " ".join(text.split())


def probes(conn: psycopg.Connection, embed) -> dict:
    items = load_probes()
    for p in items:  # una cita que ya no está invalidaría la medición entera
        if _flat(p["quote"]) not in _flat((CONTENT_DIR / p["path"]).read_text(encoding="utf-8")):
            raise SystemExit(f"La cita no está en {p['path']}: {p['quote']!r}")
    vectors = dict(
        zip([p["question"] for p in items], embed([p["question"] for p in items]), strict=True)
    )

    def run(p, role, mode, lexical):
        start = time.perf_counter()
        hits = search(
            conn, p["question"], role, embed=lambda q: [vectors[q[0]]], mode=mode, lexical=lexical
        )
        return time.perf_counter() - start, hits

    def rank(p, hits):
        for n, h in enumerate(hits, 1):
            if h.path == p["path"] and _flat(p["quote"]) in _flat(h.body):
                return n
        return None

    results = {}
    for mode, lexical in VARIANTS:
        name = mode if mode == "dense" else f"{mode}_{lexical}"
        for p in items:  # calentamiento
            run(p, p["role"], mode, lexical)
        ranks, times, times_security = [], [], []
        for p in items:
            ranks.append(rank(p, run(p, p["role"], mode, lexical)[1]))
            times += [run(p, p["role"], mode, lexical)[0] for _ in range(RUNS)]
            # security es el rol que más fragmentos ve: el caso más lento
            times_security += [run(p, "security", mode, lexical)[0] for _ in range(RUNS)]
        results[name] = {
            **score(ranks),
            "by_kind": {
                kind: score([r for r, p in zip(ranks, items, strict=True) if p["kind"] == kind])
                for kind in ("common", "rare")
            },
            "ranks": ranks,
            "latency_ms": _percentiles(times),
            "latency_ms_security": _percentiles(times_security),
        }
    return {"variants": results, "or_rare_terms": _common_terms(conn, items)}


def _percentiles(seconds: list[float]) -> dict:
    cuts = statistics.quantiles([s * 1000 for s in seconds], n=100)
    return {"p50": round(cuts[49], 1), "p95": round(cuts[94], 1), "n": len(seconds)}


def _common_terms(conn: psycopg.Connection, items: list[dict]) -> dict:
    """Cuántos términos de los sondeos descarta or_rare con el umbral actual y con el doble."""
    terms = [question_terms(conn, p["question"]) for p in items]
    out = {"terms": sum(len(t) for t in terms)}
    for share in (COMMON_SHARE, 2 * COMMON_SHARE):
        dropped = [[lex for lex, s in t if s > share] for t in terms]
        out[f"above_{share:.0%}"] = {
            "dropped": sum(len(d) for d in dropped),
            # si todos son comunes se usan todos: la variante no cambia nada en esa pregunta
            "questions_all_common": sum(
                len(d) == len(t) for d, t in zip(dropped, terms, strict=True)
            ),
            "lexemes": sorted({lex for d in dropped for lex in d}),
        }
    return out


def anchor_status(page: str, anchor: str, heading: str) -> str:
    """ok; wrong_anchor si el título está con otro id (falla la regla); changed si ya no está."""
    ids = {html.unescape(i) for i in re.findall(r'\bid=["\']?([^"\'\s>]+)', page)}
    if anchor in ids:
        return "ok"
    titles = {
        _flat(html.unescape(re.sub(r"<[^>]+>", "", t))).lower()
        for t in re.findall(r"<h[1-6][^>]*>(.*?)</h[1-6]>", page, re.S)
    }
    return "wrong_anchor" if _flat(heading).lower() in titles else "changed"


def links(conn: psycopg.Connection) -> dict:
    """Comprueba LINKS anclas contra la web publicada, que sirve la última versión del manual."""
    rows = conn.execute(
        "SELECT DISTINCT ON (path, anchor) path, anchor, heading_path, content_hash FROM chunks"
        " WHERE anchor <> '' ORDER BY path, anchor, ord"
    ).fetchall()
    rows.sort(key=lambda r: r[3])
    checked, substituted = [], []
    for path, anchor, heading_path, _ in rows:
        if len(checked) == LINKS:
            break
        url = page_url(path, anchor)
        request = urllib.request.Request(url, headers={"User-Agent": "handbook-rag-link-check"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                page = response.read().decode("utf-8", "replace")
            status = anchor_status(page, anchor, heading_path.split(" > ")[-1])
        except urllib.error.HTTPError as exc:
            status = "changed" if exc.code == 404 else f"http_{exc.code}"
        time.sleep(1)
        # Una sección cambiada después del commit fijado no dice nada de la regla del ancla
        (substituted if status == "changed" else checked).append({"url": url, "status": status})
    ok = sum(c["status"] == "ok" for c in checked)
    return {
        "checked": len(checked),
        "ok": ok,
        "failures": [c for c in checked if c["status"] != "ok"],
        "substituted": len(substituted),
        "substituted_urls": [c["url"] for c in substituted],
        "commit": read_meta(conn)["commit"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Mide el índice cargado")
    parser.add_argument("command", choices=["space", "probes", "links"])
    parser.add_argument("--label", default="local")
    args = parser.parse_args()
    load_dotenv()
    with connect() as conn:
        if args.command == "space":
            result = space(conn)
            meta = result["index_meta"]
            write_result(f"space_{meta['dims']}_{meta['chunks']}", result)
        elif args.command == "probes":
            from openai import OpenAI

            from .embeddings import Embedder
            from .index import CACHE_FILE

            meta = read_meta(conn)
            embedder = Embedder(OpenAI(max_retries=8), CACHE_FILE, meta["dims"], max_usd=0.05)
            result = {"label": args.label, **probes(conn, embedder.embed), "index_meta": meta}
            write_result(f"probes_{args.label}", result)
        else:
            write_result("links", links(conn))


if __name__ == "__main__":
    main()
