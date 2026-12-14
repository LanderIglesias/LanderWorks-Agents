"""Evaluación de la búsqueda.

python -m backend.agents.handbook_rag.evaluate check [--split dev|test]
python -m backend.agents.handbook_rag.evaluate run --split dev|test [--configs C0,...,C6]
python -m backend.agents.handbook_rag.evaluate pool   # una vez, antes de congelar; 17 ejecuciones
python -m backend.agents.handbook_rag.evaluate seal-sample   # muestra ciega marcada, antes de que Claude pre-anote
python -m backend.agents.handbook_rag.evaluate agreement     # una vez, con data/pool_claude.md
python -m backend.agents.handbook_rag.evaluate freeze [--correct MOTIVO]
python -m backend.agents.handbook_rag.evaluate table --split dev|test
"""

import argparse
import hashlib
import inspect
import json
import math
import os
import random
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


# --- pooling y congelación del test (Task 9) --------------------------------

POOL_DEPTH = 8  # los 8 primeros de cada ejecución, los mismos que mira Hit@8
POOL_SEED = 20261214
POOL_JSON = CACHE_FILE.with_name("pool_test.json")  # data/: no se versiona
POOL_MD = CACHE_FILE.with_name("pool_test.md")
VOLATILE_PARAMS = ("git_commit", "git_dirty")
YES, NO = {"sí", "si", "s", "yes", "y"}, {"no", "n"}
UNSURE = {"dudoso", "duda", "?"}  # solo en la pre-anotación de Claude, nunca en las del autor
# Pre-anotación de Claude (decisión del autor, 2026-12-14). El autor marca primero a ciegas una
# muestra; si Claude coincide en al menos AGREEMENT_MIN y encuentra al menos RECALL_MIN de los
# «sí» del autor, Claude pre-marca el resto y el autor revisa todas las marcas. Con menos de
# MIN_AUTHOR_YES «sí» en la muestra el recall no es fiable y se descarta (regla A). Umbrales
# fijados antes de ver ningún pool ni acuerdo.
SAMPLE_FRACTION = 0.10
AGREEMENT_MIN = 0.85
RECALL_MIN = 0.80
MIN_AUTHOR_YES = 10
POOL_SAMPLE_MD = CACHE_FILE.with_name("pool_sample.md")  # la muestra ciega del autor
POOL_CLAUDE_MD = CACHE_FILE.with_name("pool_claude.md")  # las marcas de Claude, sin tocar
AGREEMENT_FILE = CACHE_FILE.with_name("pool_agreement.json")


def frozen_params(params: dict) -> dict:
    """Los parámetros que fija la congelación. El commit cambia con cada cambio de docs."""
    return {k: v for k, v in params.items() if k not in VOLATILE_PARAMS}


def questions_digest(questions_path: Path, params: dict) -> str:
    """sha256 del JSON de preguntas (con sus evidencias) y de los parámetros. El JSON se
    canoniza para que los finales de línea de git no lo cambien."""
    data = json.loads(questions_path.read_text(encoding="utf-8"))
    canonical = json.dumps([data, frozen_params(params)], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def freeze_record(questions_path: Path, params: dict, pooling: dict) -> dict:
    return {
        "questions_sha256": questions_digest(questions_path, params),
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "params": frozen_params(params),
        "pooling": pooling,
        "corrections": [],
    }


def _same_params(frozen: dict, params: dict) -> None:
    current = frozen_params(params)
    if changed := sorted(
        k for k in frozen.keys() | current.keys() if frozen.get(k) != current.get(k)
    ):
        raise ValueError(f"Parámetros distintos de los congelados: {changed}")


def check_frozen(questions_path: Path, freeze_path: Path, params: dict) -> None:
    """Lanza ValueError si las preguntas o los parámetros no son los congelados. Tras una
    corrección solo vale el sha256 que declara la última, y solo si tiene motivo."""
    if not freeze_path.exists():
        raise ValueError(f"El test no está congelado: falta {freeze_path.name} (Task 9)")
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    _same_params(frozen["params"], params)
    corrections = frozen["corrections"]
    if corrections and not corrections[-1].get("reason", "").strip():
        raise ValueError("La última corrección de la congelación no tiene motivo")
    expected = corrections[-1]["sha256"] if corrections else frozen["questions_sha256"]
    if questions_digest(questions_path, params) != expected:
        raise ValueError(
            f"{questions_path.name} no coincide con el sha256 congelado; "
            "un cambio necesita `evaluate freeze --correct MOTIVO`"
        )


def add_correction(freeze_path: Path, questions_path: Path, params: dict, reason: str) -> None:
    if not reason.strip():
        raise ValueError("Una corrección de la congelación necesita motivo")
    if not freeze_path.exists():
        raise ValueError(f"No hay congelación que corregir: falta {freeze_path.name}")
    frozen = json.loads(freeze_path.read_text(encoding="utf-8"))
    _same_params(frozen["params"], params)
    frozen["corrections"].append(
        {
            "sha256": questions_digest(questions_path, params),
            "reason": reason.strip(),
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
    )
    freeze_path.write_text(
        json.dumps(frozen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def ensure_first_pool(pool_path: Path, freeze_path: Path) -> None:
    """El pooling se ejecuta una sola vez y antes de congelar."""
    if freeze_path.exists():
        raise ValueError(f"El test ya está congelado ({freeze_path.name}): no se repite el pooling")
    if pool_path.exists():
        raise ValueError(
            f"Ya existe un pool anterior ({pool_path}): el pooling se hace una sola vez"
        )


def pool_jobs(questions: list[Question]) -> list[tuple[Question, str]]:
    """Una búsqueda por pregunta: las sin permiso con el rol autorizado (confirma la sección
    prohibida objetivo) y las sin respuesta con su rol (comprueba que de verdad no la tienen)."""
    return [(q, role) for q, role, scored in jobs(questions) if scored or q.type == "unanswerable"]


def pool_candidates(question: Question, results: dict[str, list[Hit]]) -> list[dict]:
    """Los 8 primeros de cada ejecución, sin repetir (path, anchor), sin la evidencia ya
    conocida y barajados con semilla fija. found_by cuenta ejecuciones, sin decir cuáles."""
    known = {(e.path, e.anchor) for part in question.parts for e in part}
    found: dict[tuple[str, str], dict] = {}
    for hits in results.values():
        for h in {(h.path, h.anchor): h for h in hits[:POOL_DEPTH]}.values():
            if (h.path, h.anchor) in known:
                continue
            entry = found.setdefault(
                (h.path, h.anchor),
                {
                    "path": h.path,
                    "anchor": h.anchor,
                    "heading": h.heading_path or h.title,
                    "excerpt": " ".join(h.body.split()[:60]),
                    "found_by": 0,
                },
            )
            entry["found_by"] += 1
    candidates = sorted(found.values(), key=lambda c: (c["path"], c["anchor"]))
    random.Random(f"{POOL_SEED}:{question.id}").shuffle(candidates)
    return [{"id": f"c{i:02d}"} | c for i, c in enumerate(candidates, 1)]


def pool_markdown(entries: list[tuple[Question, str, list[dict]]]) -> str:
    """El archivo que marca el autor: pregunta, título, encabezado y extracto. Nada de
    configuraciones, posiciones ni puntuaciones."""
    notes = {
        "forbidden": "Sin permiso: marca «sí» si la sección es la prohibida objetivo.",
        "unanswerable": "Sin respuesta: marca «sí» si la sección SÍ responde; entonces la pregunta se cambia.",
    }  # fmt: skip
    lines = [
        "# Pooling ciego del test",
        "",
        "Escribe «sí» o «no» tras cada `Marca:`. «No estoy seguro» no se acepta: "
        "si dudas, abre la página completa y decide.",
    ]
    for q, role, candidates in entries:
        lines += ["", f"## {q.id} · {q.type} · rol {role}", "", f"**{q.question}**"]
        if q.type in notes:
            lines += ["", notes[q.type]]
        for c in candidates:
            lines += [
                "",
                f"### {q.id} · {c['id']}",
                "",
                f"{c['heading']} — `{c['path']}#{c['anchor']}`",
                "",
                f"> {c['excerpt']}",
                "",
                "Marca: ",
            ]
    return "\n".join(lines) + "\n"


def parse_marks(text: str, unsure: bool = False) -> dict[tuple[str, str], bool | None]:
    """Las marcas del archivo. Con unsure=True (solo para Claude) «dudoso» vale y da None."""
    marks, bad, current = {}, [], None
    for line in text.splitlines():
        if line.startswith("### ") and " · " in line:
            current = tuple(line[4:].strip().split(" · ", 1))
        elif line.startswith("Marca:") and current:
            value = line.removeprefix("Marca:").strip().lower()
            if value in YES | NO:
                marks[current] = value in YES
            elif unsure and value in UNSURE:
                marks[current] = None
            else:
                bad.append(f"{current[0]} · {current[1]}: {value!r}")
            current = None
    if bad:
        raise ValueError("Marcas que no son «sí» ni «no»: " + "; ".join(bad))
    return marks


def pooling_summary(pool: dict, marks: dict, questions: list[Question]) -> dict:
    """Cuántos candidatos se mostraron y aceptaron por pregunta, y cuántas ejecuciones
    encontraron cada evidencia aceptada. Se niega si falta una marca, si una aceptada no
    está ya entre las evidencias o si una «sin respuesta» resulta tener respuesta."""
    by_id = {q.id: q for q in questions}
    problems, out = [], {}
    for qid, candidates in pool["questions"].items():
        q = by_id[qid]
        evidence = {(e.path, e.anchor) for part in q.parts for e in part}
        if unmarked := [c["id"] for c in candidates if (qid, c["id"]) not in marks]:
            problems.append(f"{qid}: candidatos sin marcar {unmarked}")
            continue
        accepted = [c for c in candidates if marks[(qid, c["id"])]]
        if accepted and q.type == "unanswerable":
            problems.append(f"{qid}: es «sin respuesta» pero {accepted[0]['path']} responde")
        problems += [
            f"{qid}: {c['id']} ({c['path']}#{c['anchor']}) aceptado pero no añadido como evidencia"
            for c in accepted
            if q.type != "unanswerable" and (c["path"], c["anchor"]) not in evidence
        ]
        out[qid] = {
            "shown": len(candidates),
            "accepted": len(accepted),
            "found_by": [c["found_by"] for c in accepted],
        }
    if problems:
        raise ValueError("\n".join(problems))
    return {"runs": pool["runs"], "questions": out}


def pool_sample(hidden: dict[str, list[dict]]) -> list[tuple[str, str]]:
    """El 10 % de los candidatos, al azar con semilla fija: la muestra que el autor marca a
    ciegas antes de ver ninguna marca de Claude."""
    keys = sorted((qid, c["id"]) for qid, candidates in hidden.items() for c in candidates)
    return sorted(random.Random(POOL_SEED).sample(keys, math.ceil(len(keys) * SAMPLE_FRACTION)))


def _unmarked(marks: dict, keys: list[tuple[str, str]]) -> list[str]:
    return [f"{qid} · {cid}" for qid, cid in keys if (qid, cid) not in marks]


def seal_sample(text: str, keys: list[tuple[str, str]], claude_exists: bool) -> dict:
    """Sella la muestra ciega: completa y antes de que exista ninguna marca de Claude."""
    if claude_exists:
        raise ValueError(
            f"Ya existe {POOL_CLAUDE_MD.name}: la muestra se sella antes de la pre-anotación"
        )
    marks = parse_marks(text)
    if missing := _unmarked(marks, keys):
        raise ValueError("Muestra sin marcar: " + "; ".join(missing))
    yes = sum(marks[k] for k in keys)
    return {
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "n": len(keys),
        "yes": yes,
        "no": len(keys) - yes,
        "sealed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def agreement(author: dict, claude: dict, keys: list[tuple[str, str]]) -> dict:
    """Coincidencia sí/no entre el autor y Claude en la muestra ciega. Una dudosa de Claude
    cuenta como desacuerdo, y sobre un «sí» del autor, como «sí» no encontrado. El kappa de
    Cohen se calcula sobre las que Claude decidió."""
    if missing := _unmarked(author, keys) + _unmarked(claude, keys):
        raise ValueError("Faltan marcas: " + "; ".join(missing))
    pairs = [(author[k], claude[k]) for k in keys]
    sure = [(a, c) for a, c in pairs if c is not None]
    agree = sum(a == c for a, c in pairs)
    kappa = None
    if sure:
        po = fmean(a == c for a, c in sure)
        pa, pc = fmean(a for a, _ in sure), fmean(c for _, c in sure)
        pe = pa * pc + (1 - pa) * (1 - pc)
        kappa = round((po - pe) / (1 - pe), 4) if pe < 1 else None
    pct = round(agree / len(pairs), 4)
    author_yes = sum(a for a, _ in pairs)
    found = sum(a and c is True for a, c in pairs)
    evaluable = author_yes >= MIN_AUTHOR_YES
    recall = round(found / author_yes, 4) if author_yes else None
    return {
        "n": len(pairs),
        "agree": agree,
        "unsure": len(pairs) - len(sure),
        "wrong": len(sure) - agree,
        "pct": pct,
        "kappa": kappa,
        "author_yes": author_yes,
        "recall_found": found,
        "recall_yes": recall,
        "recall_evaluable": evaluable,
        "thresholds": {"agreement": AGREEMENT_MIN, "recall": RECALL_MIN, "min_yes": MIN_AUTHOR_YES},
        "use_preannotation": pct >= AGREEMENT_MIN and evaluable and recall >= RECALL_MIN,
    }


# --- ejecución -------------------------------------------------------------


def retrieval_setup(conns: dict, questions: list[Question], configs: list[str], max_usd: float):
    """Los dos turnos de GPU. Devuelve lo que necesita retrieve()."""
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
    return raw, divided, split_seconds, embed, spent, score


def pool(max_usd: float, variants: list[str]) -> None:
    """Una sola vez, antes de congelar: escribe data/pool_test.md para que lo marque el autor.
    Entran las tres variantes léxicas: lo que solo encuentra una de ellas también se juzga."""
    ensure_first_pool(POOL_JSON, FREEZE_FILE)
    questions = load_questions(questions_file("test"))
    configs = list(CONFIGS)
    conns = eval_connections({CONFIGS[c].index for c in configs})
    raw, _, _, embed, spent, score = retrieval_setup(conns, questions, configs, max_usd)
    plan = runs(configs, variants)
    entries, hidden = [], {}
    for q, role in pool_jobs(questions):
        results = {}
        for key, c, lexical in plan:
            r = retrieve(
                conns, q.question, role, c,
                embed=embed, complete=raw.__getitem__, score=score, limit=LIMIT, lexical=lexical,
            )  # fmt: skip
            if bad := leaks(r.hits, role):
                print(f"FUGA: {q.id} con {key} y rol {role} devuelve {bad}", file=sys.stderr)
                sys.exit(2)
            results[key] = r.hits
        candidates = pool_candidates(q, results)
        entries.append((q, role, candidates))
        hidden[q.id] = candidates
    report = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "params": frozen_params(run_params(conns, configs)),
        "lexical": variants,
        "runs": len(plan),
        "seed": POOL_SEED,
        "embedding_usd": spent,
        "questions": hidden,
        "sample": pool_sample(hidden),
    }
    sample = set(map(tuple, report["sample"]))
    sample_entries = [
        (q, role, [c for c in cs if (q.id, c["id"]) in sample]) for q, role, cs in entries
    ]
    POOL_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    POOL_MD.write_text(pool_markdown(entries), encoding="utf-8")
    POOL_SAMPLE_MD.write_text(pool_markdown([e for e in sample_entries if e[2]]), encoding="utf-8")
    shown = sum(len(c) for c in hidden.values())
    print(
        f"Pool: {len(hidden)} preguntas, {shown} candidatos, {len(plan)} ejecuciones. "
        f"Primero, la muestra ciega: {len(sample)} candidatos en {POOL_SAMPLE_MD}"
    )


def seal() -> None:
    pool_data = json.loads(POOL_JSON.read_text(encoding="utf-8"))
    keys = [tuple(k) for k in pool_data["sample"]]
    if "sample_seal" in pool_data:
        raise ValueError("La muestra ya está sellada")
    text = POOL_SAMPLE_MD.read_text(encoding="utf-8")
    pool_data["sample_seal"] = seal_sample(text, keys, POOL_CLAUDE_MD.exists())
    POOL_JSON.write_text(
        json.dumps(pool_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Muestra sellada: {pool_data['sample_seal']['sha256'][:12]}. Ya puede pre-anotar Claude")


def measure_agreement() -> None:
    pool_data = json.loads(POOL_JSON.read_text(encoding="utf-8"))
    seal_data = pool_data.get("sample_seal")
    if not seal_data:
        raise ValueError("La muestra no está sellada: `evaluate seal-sample` antes de pre-anotar")
    text = POOL_SAMPLE_MD.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != seal_data["sha256"]:
        raise ValueError(f"{POOL_SAMPLE_MD.name} ha cambiado después de sellarla")
    if AGREEMENT_FILE.exists():
        raise ValueError("El acuerdo ya está medido: se mide una sola vez")
    claude = parse_marks(POOL_CLAUDE_MD.read_text(encoding="utf-8"), unsure=True)
    every = [(qid, c["id"]) for qid, cs in pool_data["questions"].items() for c in cs]
    if missing := _unmarked(claude, every):
        raise ValueError(f"Claude no ha marcado {len(missing)} candidatos: {missing[:5]}")
    author = parse_marks(text)
    keys = [tuple(k) for k in pool_data["sample"]]
    if (yes := sum(author[k] for k in keys)) != seal_data["yes"]:
        raise ValueError(f"La muestra tiene {yes} «sí» y el sello dice {seal_data['yes']}")
    result = agreement(author, claude, keys)
    result |= {"sample_sha256": seal_data["sha256"], "claude_sha256": hashlib.sha256(
        POOL_CLAUDE_MD.read_bytes()).hexdigest()}  # fmt: skip
    AGREEMENT_FILE.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    verdict = "se usa la pre-anotación" if result["use_preannotation"] else "se descarta"
    print(
        f"Acuerdo {result['agree']}/{result['n']} ({result['pct']:.1%}), dudosas {result['unsure']}, "
        f"kappa {result['kappa']}; «sí» del autor encontrados {result['recall_found']}/"
        f"{result['author_yes']}. Umbrales {AGREEMENT_MIN:.0%}, {RECALL_MIN:.0%} y "
        f"{MIN_AUTHOR_YES} «sí»: {verdict}"
    )


def freeze(correct: str | None) -> None:
    questions_path = questions_file("test")
    conns = eval_connections({CONFIGS[c].index for c in CONFIGS})
    params = run_params(conns, list(CONFIGS))
    if correct is not None:
        add_correction(FREEZE_FILE, questions_path, params, correct)
        print(f"Corrección anotada en {FREEZE_FILE}")
        return
    if FREEZE_FILE.exists():
        raise SystemExit("Ya está congelado: un cambio va con `freeze --correct MOTIVO`")
    if not POOL_JSON.exists():
        raise SystemExit(
            "Falta el pooling: ejecuta antes `evaluate pool` y marca data/pool_test.md"
        )
    if problems := check_split("test"):
        raise SystemExit("check --split test tiene problemas:\n" + "\n".join(problems))
    pool_data = json.loads(POOL_JSON.read_text(encoding="utf-8"))
    _same_params(pool_data["params"], params)  # el pooling se hizo con estos parámetros
    if POOL_CLAUDE_MD.exists() and not AGREEMENT_FILE.exists():
        raise SystemExit("Hay pre-anotación de Claude sin acuerdo medido: `evaluate agreement`")
    marks = parse_marks(POOL_MD.read_text(encoding="utf-8"))
    pooling = pooling_summary(pool_data, marks, load_questions(questions_path))
    if AGREEMENT_FILE.exists():
        pooling["preannotation"] = json.loads(AGREEMENT_FILE.read_text(encoding="utf-8"))
    record = freeze_record(questions_path, params, pooling)
    FREEZE_FILE.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Congelado: {record['questions_sha256'][:12]} en {FREEZE_FILE}")


def run(split_name: str, configs: list[str], max_usd: float, variants: list[str]) -> None:
    if split_name == "test" and configs != list(CONFIGS):
        raise SystemExit("El test se ejecuta con todas las configuraciones (C0 a C6)")
    questions = load_questions(questions_file(split_name))
    conns = eval_connections({CONFIGS[c].index for c in configs})
    if split_name == "test":  # antes de gastar nada
        try:
            check_frozen(questions_file("test"), FREEZE_FILE, run_params(conns, configs))
        except ValueError as e:
            raise SystemExit(str(e)) from e
    raw, divided, split_seconds, embed, spent, score = retrieval_setup(
        conns, questions, configs, max_usd
    )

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


# --- tabla (Task 10) ---------------------------------------------------------

METRIC_NAMES = {"hit8": "Hit@8", "rr10": "MRR@10", "full8": "Cobertura completa"}


def _num(x: float, signed: bool = False) -> str:
    text = f"{x:+.2f}" if signed else f"{x:.2f}"
    return text.replace(".", ",").replace("-", "−")


def table(report: dict) -> str:
    """El informe de run en Markdown: métricas con intervalo por tipo, latencia, diferencias
    pareadas con veredicto, fugas y fallbacks de la división."""
    demo = f"C4/{report['lexical']['in_configs']}"
    out = [
        f"## Resultados con {report['split']} ({report['run_at'][:10]}, "
        f"commit {report['params']['git_commit'][:8]})",
        "",
        f"Fugas: {report['leaks']}. Gasto en embeddings: "
        + f"{report['embedding_usd']:.4f}".replace(".", ",")
        + " $.",
        "",
        "Intervalos del 95 % por bootstrap. La cobertura completa solo existe en las "
        "comparativas: en «Todas las puntuadas» se calcula sobre ellas, no sobre n.",
    ]
    for group, block in report["summary"].items():
        configs = block["configs"]
        n = next(iter(configs.values()))["n"]
        latency = group == "all"
        head = ["Configuración", *METRIC_NAMES.values()] + (
            ["p50 (s)", "p95 (s)"] if latency else []
        )
        out += ["", f"### {'Todas las puntuadas' if group == 'all' else group} (n = {n})", ""]
        out += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        for key, values in configs.items():
            cells = [
                (
                    f"{_num(v['mean'])} [{_num(v['lo'])}–{_num(v['hi'])}]"
                    if (v := values.get(m))
                    else "—"
                )
                for m in METRIC_NAMES
            ]
            if latency:
                cells += [_num(report["latency_s"][key][p]) for p in ("p50", "p95")]
            name = f"{key} (demo, sin medir contra Groq)" if key == demo else key
            out.append(f"| {name} | " + " | ".join(cells) + " |")
    diffs = report["summary"]["all"]["paired_diff"]
    out += ["", "### Diferencias pareadas (todas las puntuadas)", ""]
    out += ["| Comparación | " + " | ".join(METRIC_NAMES.values()) + " |", "|---|---|---|---|"]
    for pair, metrics in diffs.items():
        cells = [
            f"{_num(d['mean'], True)} [{_num(d['lo'], True)}, {_num(d['hi'], True)}] {d['verdict']}"
            if (d := metrics.get(m)) else "—"
            for m in METRIC_NAMES
        ]  # fmt: skip
        out.append(f"| {pair} | " + " | ".join(cells) + " |")
    out += [
        "",
        "### División",
        "",
        "| Tipo | n | detectadas | divididas | fallback |",
        "|---|---|---|---|---|",
    ]
    out += [
        f"| {t} | {c['n']} | {c['detected']} | {c['divided']} | {c['fallback']} |"
        for t, c in report["split_rate"].items()
    ]
    return "\n".join(out) + "\n"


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
    p_pool = sub.add_parser("pool", help="pooling ciego del test: una sola vez, antes de congelar")
    p_pool.add_argument("--max-usd", type=float, default=0.05, help="tope de los embeddings")
    sub.add_parser("seal-sample", help="sella la muestra ciega del autor, antes de pre-anotar")
    sub.add_parser("agreement", help="mide una vez el acuerdo autor-Claude en la muestra ciega")
    p_table = sub.add_parser("table", help="imprime results/eval_<split>.json en Markdown")
    p_table.add_argument("--split", choices=["dev", "test"], required=True)
    p_freeze = sub.add_parser("freeze", help="congela las preguntas de test tras el pooling")
    p_freeze.add_argument("--correct", metavar="MOTIVO", help="anota una corrección posterior")
    args = parser.parse_args()

    if args.command == "check":
        splits = [args.split] if args.split else ["dev", "test"]
        problems = [p for s in splits for p in check_split(s)]
        for problem in problems:
            print(problem)
        sys.exit(1 if problems else 0)
    if args.command == "table":
        report = json.loads((RESULTS_DIR / f"eval_{args.split}.json").read_text(encoding="utf-8"))
        sys.stdout.reconfigure(encoding="utf-8")
        print(table(report), end="")
        return
    from dotenv import load_dotenv

    load_dotenv()
    if args.command == "freeze":
        try:
            freeze(args.correct)
        except ValueError as e:
            raise SystemExit(str(e)) from e
        return
    if args.command in ("seal-sample", "agreement"):
        try:
            seal() if args.command == "seal-sample" else measure_agreement()
        except FileNotFoundError as e:
            raise SystemExit(
                f"Falta {Path(e.filename).name} (orden: pool, seal-sample, agreement)"
            ) from e
        except ValueError as e:
            raise SystemExit(str(e)) from e
        return
    if args.command == "pool":
        try:
            pool(args.max_usd, list(VARIANTS))
        except ValueError as e:
            raise SystemExit(str(e)) from e
        return
    variants = args.lexical.split(",")
    if bad := [v for v in variants if v not in VARIANTS]:
        parser.error(f"variantes léxicas desconocidas: {bad}")
    if args.command == "run":
        configs = args.configs.split(",")
        if unknown := [c for c in configs if c not in CONFIGS]:
            parser.error(f"configuraciones desconocidas: {unknown}")
        run(args.split, configs, args.max_usd, variants)


if __name__ == "__main__":
    main()
