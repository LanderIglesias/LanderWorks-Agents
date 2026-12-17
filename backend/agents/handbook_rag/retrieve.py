"""Las configuraciones C0-C6 del diseño, traducidas a llamadas a search()."""

from dataclasses import dataclass
from itertools import zip_longest
from typing import Literal

import psycopg

from .db import read_meta
from .embeddings import MODEL
from .rerank import RERANK_DEPTH, Scorer, rerank
from .search import Hit, Lexical, Mode, search
from .splitter import needs_split, split

DIMS = 768
LEXICAL: Lexical = "websearch"  # Task 8, Step 3b: la elige choose_lexical con desarrollo


@dataclass(frozen=True)
class Config:
    index: Literal["sections", "windows"]
    mode: Mode
    split: bool
    rerank: bool
    lexical: Lexical = LEXICAL  # sin efecto en las densas


CONFIGS = {
    "C0": Config("windows", "dense", split=False, rerank=False),
    "C1": Config("sections", "dense", split=False, rerank=False),
    "C2": Config("sections", "lexical", split=False, rerank=False),
    "C3": Config("sections", "hybrid", split=False, rerank=False),
    "C4": Config("sections", "hybrid", split=True, rerank=False),
    "C5": Config("sections", "hybrid", split=False, rerank=True),
    "C6": Config("sections", "hybrid", split=True, rerank=True),
}


@dataclass(frozen=True)
class Retrieval:
    hits: list[Hit]
    subquestions: list[str]
    fallback: bool


def check_index(conn: psycopg.Connection, chunking: str) -> None:
    meta = read_meta(conn)
    expected = {"chunking": chunking, "model": MODEL, "dims": DIMS}
    if wrong := {k: meta.get(k) for k, v in expected.items() if meta.get(k) != v}:
        raise ValueError(f"El índice no es el esperado {expected}: tiene {wrong}")


def retrieve(
    conns: dict[str, psycopg.Connection],
    question: str,
    role: str,
    config: str,
    *,
    embed,
    complete=None,
    score: Scorer | None = None,
    limit: int = 10,
    lexical: Lexical | None = None,  # para comparar variantes sin tocar CONFIGS
) -> Retrieval:
    cfg = CONFIGS[config]
    conn = conns[cfg.index]
    check_index(conn, cfg.index)
    subquestions, fallback = [question], False
    if cfg.split and needs_split(question):
        subquestions, fallback = split(question, complete)
    depth = max(RERANK_DEPTH, limit) if cfg.rerank else limit
    lists = []
    for sub in subquestions:
        hits = search(
            conn, sub, role, embed=embed, mode=cfg.mode, lexical=lexical or cfg.lexical, limit=depth
        )
        lists.append(rerank(sub, hits, score) if cfg.rerank else hits)
    return Retrieval(interleave(lists, limit), subquestions, fallback)


def interleave(lists: list[list[Hit]], limit: int) -> list[Hit]:
    """Por turnos (a1, b1, a2, b2...), cada fragmento una vez. El id identifica (path, ord)
    dentro de un índice: UNIQUE (path, ord) en el esquema."""
    seen, out = set(), []
    for row in zip_longest(*lists):
        for h in row:
            if h is not None and h.id not in seen:
                seen.add(h.id)
                out.append(h)
    return out[:limit]
