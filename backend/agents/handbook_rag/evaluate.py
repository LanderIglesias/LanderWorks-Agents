"""Evaluación de la búsqueda. Uso: python -m backend.agents.handbook_rag.evaluate check [--split dev|test]"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from . import chunker
from .evalset import check, load_questions
from .measure import CONTENT_DIR, load_probes

EVAL_DIR = Path(__file__).with_name("eval")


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


def main() -> None:
    parser = argparse.ArgumentParser(prog="evaluate")
    sub = parser.add_subparsers(dest="command", required=True)
    p_check = sub.add_parser("check", help="comprueba las preguntas contra el manual descargado")
    p_check.add_argument("--split", choices=["dev", "test"])
    args = parser.parse_args()

    if args.command == "check":
        splits = [args.split] if args.split else ["dev", "test"]
        problems = [p for s in splits for p in check_split(s)]
        for problem in problems:
            print(problem)
        sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
