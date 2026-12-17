"""Fase 3a: genera las respuestas de desarrollo (C3) y de test (C0, C3, C5, C6), reanudable.

    python -m backend.agents.handbook_rag.eval_answers run --split dev --round 1
    python -m backend.agents.handbook_rag.eval_answers freeze
    python -m backend.agents.handbook_rag.eval_answers run --split test

Dos turnos de GPU. Turno A: todas las búsquedas, con el reranker cargado, una línea por
trabajo en data/contexts_{tag}.jsonl. Turno B: se libera el reranker y gpt-oss genera en
Ollama; cada respuesta se escribe en data/answers_{tag}.jsonl en cuanto termina. Relanzar
salta lo hecho: el turno A solo si faltan contextos, el B solo las claves que faltan.
"""

import argparse
import gc
import hashlib
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from statistics import fmean

from . import answer as ans
from .access import leaks
from .evalset import Question, is_hit, load_questions
from .evaluate import (
    CACHE_FILE,
    EVAL_DIR,
    FREEZE_FILE,
    _same_params,
    check_frozen,
    eval_connections,
    freeze_record,
    frozen_params,
    jobs,
    questions_digest,
    questions_file,
    retrieval_setup,
    run_params,
    unload_ollama,
)
from .retrieve import CONFIGS, Retrieval, retrieve
from .search import Hit

DEV_CONFIGS = ["C3"]
TEST_CONFIGS = ["C0", "C3", "C5", "C6"]
PAIRS = [("C3", "C0"), ("C5", "C3"), ("C6", "C5")]
ANSWER_FREEZE_FILE = EVAL_DIR / "freeze_answers.json"
DATA_DIR = CACHE_FILE.parent  # data/: no se versiona
RESERVED_TAGS = {"dev_r1", "dev_r2", "test"}

Job = tuple[Question, str, bool, str]  # (pregunta, rol, debe responder, config)


def job_key(q: Question, role: str, config: str) -> str:
    return f"{q.id}|{role}|{config}"


def answer_jobs(questions: list[Question], configs: list[str]) -> list[Job]:
    return [(q, role, must, c) for q, role, must in jobs(questions) for c in configs]


def answer_params(conns: dict, configs: list[str]) -> dict:
    return run_params(conns, configs) | {
        "limit": ans.CONTEXT_LIMIT,
        "answer_model": ans.ANSWER_MODEL,
        "answer_prompt_sha256": hashlib.sha256(ans.ANSWER_PROMPT.encode()).hexdigest(),
        "refusal": ans.REFUSAL,
        "temperature": ans.TEMPERATURE,
        "seed": ans.SEED,
        "max_tokens": ans.MAX_TOKENS,
        "reasoning_effort": ans.REASONING_EFFORT,
        "context_max_chunks": ans.MAX_CONTEXT_CHUNKS,
        "context_max_tokens": ans.MAX_CONTEXT_TOKENS,
        "tokenizer": ans.TOKENIZER,
    }


def context_hit(blocks: list[dict], q: Question) -> int:
    """1 si el texto que entró de verdad en el contexto (sin la cabecera, truncado si es el
    primero) contiene una evidencia de alguna parte. Sin evidencias (sin respuesta) es 0."""
    entered = [(b["path"], b["text"].partition("\n")[2]) for b in blocks]
    return int(any(is_hit(p, body, ev) for part in q.parts for ev in part for p, body in entered))


def read_jsonl(path: Path) -> list[dict]:
    """Una última línea cortada (la ejecución murió escribiéndola) se quita del archivo para
    que la siguiente no se pegue a ella. Una línea rota en medio es un error."""
    if not path.exists():
        return []
    data = path.read_bytes()
    lines = data.split(b"\n")
    rows = []
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            if i < len(lines):
                raise ValueError(f"{path.name}: la línea {i} está rota") from e
            path.write_bytes(data[: len(data) - len(line)])
            return rows
    if not data.endswith(b"\n") and lines[-1].strip():
        with path.open("ab") as f:  # la última estaba entera pero sin salto de línea
            f.write(b"\n")
    return rows


def done_keys(path: Path) -> set[str]:
    return {row["key"] for row in read_jsonl(path)}


def missing(todo: list[Job], contexts: dict[str, dict]) -> list[Job]:
    return [j for j in todo if job_key(j[0], j[1], j[3]) not in contexts]


def _write(f, row: dict) -> None:
    f.write(json.dumps(row, ensure_ascii=False) + "\n")
    f.flush()


def _free_gpu() -> None:
    gc.collect()
    if "torch" in sys.modules:
        sys.modules["torch"].cuda.empty_cache()


def retrieval_turn(conns: dict, todo: list[Job], path: Path, max_usd: float) -> float:
    """Turno A. Devuelve lo gastado en embeddings. El reranker se libera al salir."""
    configs = sorted({c for *_, c in todo})
    questions = list({q.id: q for q, *_ in todo}.values())
    raw, _, split_seconds, embed, spent, score = retrieval_setup(conns, questions, configs, max_usd)
    with path.open("a", encoding="utf-8") as f:
        for q, role, _, c in todo:
            start = time.perf_counter()
            r = retrieve(
                conns, q.question, role, c,
                embed=embed, complete=raw.__getitem__, score=score, limit=ans.CONTEXT_LIMIT,
            )  # fmt: skip
            latency = time.perf_counter() - start
            if CONFIGS[c].split:
                latency += split_seconds.get(q.question, 0.0)
            if bad := leaks(r.hits, role):
                print(f"FUGA: {q.id} con {c} y rol {role} devuelve {bad}", file=sys.stderr)
                sys.exit(2)
            _write(f, {
                "key": job_key(q, role, c),
                "hits": [asdict(h) for h in r.hits],
                "subquestions": r.subquestions,
                "fallback": r.fallback,
                "search_s": round(latency, 4),
            })  # fmt: skip
    del score  # el reranker ocupa VRAM que gpt-oss necesita
    _free_gpu()
    return spent


def generation_turn(
    todo: list[Job], contexts: dict[str, dict], path: Path, generate: ans.Generate
) -> tuple[int, int]:
    """Turno B: (hechas ahora, ya hechas antes). Cada respuesta se escribe al terminar."""
    done = done_keys(path)
    made = 0
    with path.open("a", encoding="utf-8") as f:
        for q, role, must, c in todo:
            key = job_key(q, role, c)
            if key in done:
                continue
            ctx = contexts[key]
            retrieval = Retrieval(
                [Hit(**h) for h in ctx["hits"]], ctx["subquestions"], ctx["fallback"]
            )
            try:
                a = ans.respond(q.question, role, retrieval, generate=generate)
            except ans.LeakError as e:
                print(f"FUGA: {key}: {e}", file=sys.stderr)
                sys.exit(2)
            blocks = [
                {"n": b.n, "path": b.hit.path, "anchor": b.hit.anchor, "text": b.text}
                for b in a.context
            ]
            g = a.generation
            _write(f, {
                "key": key, "id": q.id, "type": q.type, "role": role, "config": c,
                "must_answer": must, "text": a.text, "raw": a.raw, "refused": a.refused,
                "citations": [asdict(x) for x in a.citations], "flags": a.flags,
                "blocks": blocks, "context_hit": context_hit(blocks, q),
                "input_tokens": g.input_tokens, "output_tokens": g.output_tokens,
                "finish_reason": g.finish_reason, "search_s": ctx["search_s"],
                "generation_s": round(g.seconds, 4), "subquestions": ctx["subquestions"],
                "fallback": ctx["fallback"],
            })  # fmt: skip
            made += 1
    return made, len(todo) - made


def check_resume_params(path: Path, params: dict) -> None:
    """La primera vez guarda los parámetros; al reanudar, ValueError si cambió alguno que
    no sea el commit (una reanudación no puede mezclar respuestas de dos prompts)."""
    if not path.exists():
        path.write_text(json.dumps({"params": frozen_params(params)}, indent=2) + "\n")
        return
    _same_params(frozen_params(json.loads(path.read_text())["params"]), params)


def run_spec(
    split: str, round: int | None, only: list[str] | None = None, tag: str | None = None
) -> tuple[list[str], str]:
    """(configuraciones, tag). Un subconjunto (--only) es una prueba con tag propio, no una ronda."""
    if split == "test":
        if round is not None or only or tag:
            raise ValueError(
                "El test va entero y con C0, C3, C5 y C6: sin --round, --only ni --tag"
            )
        return TEST_CONFIGS, "test"
    if round not in (1, 2):
        raise ValueError("Desarrollo: --round 1 o 2 (como mucho un ajuste del prompt)")
    if bool(only) != bool(tag):
        raise ValueError("--only y --tag van juntos: un subconjunto no es una ronda")
    if tag is not None and (tag in RESERVED_TAGS or not tag.replace("_", "").isalnum()):
        raise ValueError(f"--tag {tag!r}: reservado o con caracteres que no valen en un archivo")
    return DEV_CONFIGS, tag or f"dev_r{round}"


def report(todo: list[Job], path: Path, made: int, resumed: int) -> None:
    keys = {job_key(q, role, c) for q, role, _, c in todo}
    rows = [r for r in read_jsonl(path) if r["key"] in keys]
    print(f"Hechas ahora {made}, ya hechas {resumed}; {len(rows)}/{len(todo)} en {path.name}")
    for c in dict.fromkeys(c for *_, c in todo):
        sel = [r for r in rows if r["config"] == c]
        if not sel:
            continue
        count = {f: sum(f in r["flags"] for r in sel) for f in ("empty", "truncated", "no_context")}
        print(
            f"{c}: {len(sel)} respuestas, {fmean(len(r['blocks']) for r in sel):.1f} fragmentos"
            f" de media, {sum(r['refused'] for r in sel)} negativas, {count}"
        )


def run(split: str, round: int | None, only: list[str] | None, tag: str | None, max_usd: float):
    try:
        configs, tag = run_spec(split, round, only, tag)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    questions = load_questions(questions_file(split))
    if only:
        if unknown := sorted(set(only) - {q.id for q in questions}):
            raise SystemExit(f"Preguntas que no están en {split}: {unknown}")
        questions = [q for q in questions if q.id in only]
    conns = eval_connections({CONFIGS[c].index for c in configs})
    params = answer_params(conns, configs)
    if split == "test":  # antes de gastar nada
        try:
            check_frozen(questions_file("test"), ANSWER_FREEZE_FILE, params)
        except ValueError as e:
            raise SystemExit(str(e)) from e
    try:
        check_resume_params(DATA_DIR / f"run_{tag}.json", params)
    except ValueError as e:
        raise SystemExit(f"{tag} empezó con otros parámetros. {e}") from e

    todo = answer_jobs(questions, configs)
    contexts_path = DATA_DIR / f"contexts_{tag}.jsonl"
    contexts = {r["key"]: r for r in read_jsonl(contexts_path)}
    if pending := missing(todo, contexts):
        print(f"Turno A: {len(pending)} búsquedas ({len(todo) - len(pending)} ya guardadas)")
        retrieval_turn(conns, pending, contexts_path, max_usd)
        contexts = {r["key"]: r for r in read_jsonl(contexts_path)}
    else:
        print(f"Turno A: las {len(todo)} búsquedas ya están en {contexts_path.name}; no se repiten")
    answers_path = DATA_DIR / f"answers_{tag}.jsonl"
    print(f"Turno B: generación con {ans.ANSWER_MODEL}")
    made, resumed = generation_turn(todo, contexts, answers_path, ans.ollama_generate)
    if made:
        unload_ollama()
    report(todo, answers_path, made, resumed)


def freeze_answers(questions_path: Path, freeze_path: Path, params: dict) -> tuple[str, bool]:
    """(huella, escrita ahora). Si ya existe y coincide, no se reescribe; si no, ValueError."""
    if freeze_path.exists():
        check_frozen(questions_path, freeze_path, params)
        return questions_digest(questions_path, params), False
    record = freeze_record(questions_path, params, pooling=None)
    freeze_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return record["questions_sha256"], True


def freeze() -> None:
    conns = eval_connections({CONFIGS[c].index for c in TEST_CONFIGS})
    # las preguntas de test siguen siendo las que congeló la fase 2
    check_frozen(questions_file("test"), FREEZE_FILE, run_params(conns, list(CONFIGS)))
    sha, written = freeze_answers(
        questions_file("test"), ANSWER_FREEZE_FILE, answer_params(conns, TEST_CONFIGS)
    )
    state = "Congelado" if written else "Ya congelado con estos parámetros"
    print(f"{state}: {sha[:12]} en {ANSWER_FREEZE_FILE}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="eval_answers")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="genera las respuestas (reanudable)")
    p_run.add_argument("--split", choices=["dev", "test"], required=True)
    p_run.add_argument("--round", type=int, help="desarrollo: 1 o 2")
    p_run.add_argument("--only", help="ids separados por comas: prueba con --tag propio")
    p_run.add_argument("--tag", help="nombre de los archivos de una prueba con --only")
    p_run.add_argument("--max-usd", type=float, default=0.05, help="tope de los embeddings")
    sub.add_parser("freeze", help="congela los parámetros de generación del test")
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "freeze":
            freeze()
        else:
            only = args.only.split(",") if args.only else None
            run(args.split, args.round, only, args.tag, args.max_usd)
    except ValueError as e:
        raise SystemExit(str(e)) from e


if __name__ == "__main__":
    main()
