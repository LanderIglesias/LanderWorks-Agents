"""Conexión, esquema y carga del índice en Postgres."""

import os

import psycopg
from psycopg.types.json import Jsonb

from .access import group_for_path
from .chunker import Chunk

SCHEMA = """
CREATE TABLE chunks (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  path text NOT NULL, ord int NOT NULL,
  title text NOT NULL, heading_path text NOT NULL, anchor text NOT NULL, body text NOT NULL,
  content_hash text NOT NULL,
  access_group text,                          -- NULL: no lo ve ningún rol
  embedding halfvec({dims}) NOT NULL,
  tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', title), 'A') ||
    setweight(to_tsvector('english', heading_path), 'B') ||
    setweight(to_tsvector('english', body), 'D')) STORED,
  UNIQUE (path, ord)
);
ALTER TABLE chunks ALTER COLUMN embedding SET STORAGE PLAIN;  -- evita leer TOAST en cada vector
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE TABLE lexeme_df (lexeme text PRIMARY KEY, ndoc int NOT NULL);
CREATE TABLE index_meta (only_row bool PRIMARY KEY DEFAULT true CHECK (only_row), data jsonb NOT NULL);
"""


def connect(url: str | None = None) -> psycopg.Connection:
    url = url or os.environ.get("HANDBOOK_DATABASE_URL")
    if not url:
        raise RuntimeError("Falta HANDBOOK_DATABASE_URL")
    return psycopg.connect(url, autocommit=True, connect_timeout=5)


def create_schema(conn: psycopg.Connection, dims: int = 768) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    row = conn.execute(
        "SELECT atttypmod FROM pg_attribute"
        " WHERE attrelid = to_regclass('chunks') AND attname = 'embedding'"
    ).fetchone()
    if row is None:
        conn.execute(SCHEMA.format(dims=int(dims)))
    elif row[0] != dims:
        raise ValueError(f"La tabla chunks tiene {row[0]} dimensiones, no {dims}")


def replace_index(
    conn: psycopg.Connection, chunks: list[Chunk], vectors: list[list[float]], meta: dict
) -> None:
    """Sustituye el índice entero en una transacción: si algo falla, queda el anterior."""
    if len(chunks) != len(vectors):
        raise ValueError(f"{len(chunks)} fragmentos y {len(vectors)} vectores")
    with conn.transaction():
        conn.execute("DROP TABLE IF EXISTS chunks, lexeme_df, index_meta")
        create_schema(conn, meta["dims"])
        with conn.cursor().copy(
            "COPY chunks (path, ord, title, heading_path, anchor, body, content_hash,"
            " access_group, embedding) FROM STDIN"
        ) as copy:
            for c, v in zip(chunks, vectors, strict=True):
                copy.write_row(
                    (c.path, c.ord, c.title, c.heading_path, c.anchor, c.body, c.content_hash)
                    + (group_for_path(c.path), vector_literal(v))
                )
        conn.execute(
            "INSERT INTO lexeme_df SELECT word, ndoc FROM ts_stat('SELECT tsv FROM chunks')"
        )
        conn.execute("INSERT INTO index_meta (data) VALUES (%s)", (Jsonb(meta),))
    conn.execute("ANALYZE chunks, lexeme_df")


def read_meta(conn: psycopg.Connection) -> dict:
    row = conn.execute("SELECT data FROM index_meta").fetchone()
    if row is None:
        raise RuntimeError("El índice está vacío")
    return row[0]


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(map(repr, v)) + "]"
