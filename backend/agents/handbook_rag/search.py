"""La única función de búsqueda. El rol es obligatorio y se filtra en SQL, antes del límite."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, get_args

import psycopg

from .access import groups_for_role
from .chunker import page_url
from .db import vector_literal

Mode = Literal["dense", "lexical", "hybrid"]
Lexical = Literal["or", "websearch", "or_rare"]

CANDIDATES = 50  # de cada lista, antes de combinar
MAX_LIMIT = 50
COMMON_SHARE = 0.10  # or_rare descarta los términos que están en más fragmentos que estos


@dataclass(frozen=True)
class Hit:
    id: int
    path: str
    title: str
    heading_path: str
    anchor: str
    body: str
    url: str
    dense_rank: int | None
    lexical_rank: int | None
    score: float


def search(
    conn: psycopg.Connection,
    question: str,
    role: str,
    *,
    embed: Callable[[list[str]], list[list[float]]],
    mode: Mode = "hybrid",
    lexical: Lexical = "websearch",  # medido en la fase 1: results/probes_local.json
    limit: int = 8,
) -> list[Hit]:
    groups = groups_for_role(role)
    if mode not in get_args(Mode) or lexical not in get_args(Lexical):
        raise ValueError(f"Variante desconocida: {mode!r}, {lexical!r}")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit debe ser un entero de 1 a {MAX_LIMIT}: {limit!r}")
    question = question.replace("\0", " ").strip()  # Postgres no admite NUL en un texto
    if not question:
        return []
    vector = embed([question])[0] if mode != "lexical" else None
    depth = max(CANDIDATES, limit)

    # En una transacción: un reindexado no puede cambiar los id entre una consulta y otra
    with conn.transaction():
        dense = _dense(conn, vector, groups, depth) if vector is not None else []
        words = _lexical(conn, question, groups, depth, lexical) if mode != "dense" else []
        best = rrf([dense, words])[:limit]
        rows = conn.execute(
            "SELECT id, path, title, heading_path, anchor, body FROM chunks"
            " WHERE id = ANY(%s) AND access_group = ANY(%s)",
            ([id for id, _ in best], groups),
        ).fetchall()
    by_id = {row[0]: row for row in rows}
    dense_rank = {id: n for n, id in enumerate(dense, 1)}
    lexical_rank = {id: n for n, id in enumerate(words, 1)}
    return [
        Hit(
            *by_id[id],
            url=page_url(by_id[id][1], by_id[id][4]),
            dense_rank=dense_rank.get(id),
            lexical_rank=lexical_rank.get(id),
            score=score,
        )
        for id, score in best
        if id in by_id
    ]


def rrf(rankings: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion: suma 1 / (k + posición) en cada lista."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, id in enumerate(ranking, 1):
            scores[id] = scores.get(id, 0.0) + 1 / (k + position)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _dense(conn, vector: list[float], groups: list[str], depth: int) -> list[int]:
    rows = conn.execute(
        "SELECT id FROM chunks WHERE access_group = ANY(%(groups)s)"
        " ORDER BY embedding <=> %(v)s::halfvec, id LIMIT %(depth)s",
        {"groups": groups, "v": vector_literal(vector), "depth": depth},
    )
    return [row[0] for row in rows]


def _lexical(conn, question: str, groups: list[str], depth: int, variant: Lexical) -> list[int]:
    if variant == "websearch":
        tsquery, text = "websearch_to_tsquery('english', %(text)s)", question  # une con AND
    else:
        terms = question_terms(conn, question)
        if variant == "or_rare":
            terms = [t for t in terms if t[1] <= COMMON_SHARE] or terms
        tsquery, text = "CAST(%(text)s AS tsquery)", " | ".join(
            _quote(lexeme) for lexeme, _ in terms
        )
    # ts_rank_cd ordena por lo juntos que aparecen los términos, no por lo raros que son
    rows = conn.execute(
        f"SELECT id FROM chunks, {tsquery} AS query"
        " WHERE access_group = ANY(%(groups)s) AND tsv @@ query"
        " ORDER BY ts_rank_cd(tsv, query) DESC, id LIMIT %(depth)s",
        {"groups": groups, "text": text, "depth": depth},
    )
    return [row[0] for row in rows]


def question_terms(conn: psycopg.Connection, question: str) -> list[tuple[str, float]]:
    """Cada lexema de la pregunta y la proporción de fragmentos que lo contienen."""
    # reltuples lo deja al día el ANALYZE de replace_index; contar filas costaría un recorrido
    return conn.execute(
        "SELECT lexeme, coalesce(ndoc, 0) / greatest(reltuples, 1)::float8"
        " FROM unnest(to_tsvector('english', %s)) LEFT JOIN lexeme_df USING (lexeme),"
        " pg_class WHERE pg_class.oid = 'chunks'::regclass",
        (question,),
    ).fetchall()


def _quote(lexeme: str) -> str:
    return "'" + lexeme.replace("\\", "\\\\").replace("'", "''") + "'"
