import psycopg
import pytest

from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import connect, create_schema, read_meta, replace_index


def chunk(path, ord=0, body="text"):
    return Chunk(path, ord, "Title", "Heading", "heading", body)


def vec(dims=768):
    return [1.0] + [0.0] * (dims - 1)


META = {"dims": 768, "commit": "abc", "sample": None, "lost": {"include": 3}}


def test_replace_index_stores_group_from_path(conn):
    paths = ["handbook/security/a.md", "handbook/support/a.md", "handbook/unknown/a.md"]
    replace_index(conn, [chunk(p) for p in paths], [vec()] * 3, META)
    rows = dict(conn.execute("SELECT path, access_group FROM chunks").fetchall())
    assert rows == dict(zip(paths, ["security", "general", None], strict=True))


def test_replace_index_is_atomic(conn):
    replace_index(conn, [chunk("handbook/support/a.md")], [vec()], META)
    new = [chunk("handbook/support/b.md"), chunk("handbook/support/c.md")]
    with pytest.raises(psycopg.Error):
        replace_index(conn, new, [vec(), vec(5)], {"dims": 768, "commit": "new"})
    # Desde otra conexión: lo que vería un lector, no el estado de la sesión que falló
    with connect(_url(conn)) as other:
        assert other.execute("SELECT path FROM chunks").fetchall() == [("handbook/support/a.md",)]
        assert read_meta(other) == META


def test_replace_index_rejects_length_mismatch(conn):
    with pytest.raises(ValueError):
        replace_index(conn, [chunk("handbook/support/a.md")], [], META)


def test_replace_index_can_change_dims(conn):
    replace_index(conn, [chunk("handbook/support/a.md")], [vec()], META)
    replace_index(conn, [chunk("handbook/support/a.md")], [vec(512)], META | {"dims": 512})
    assert read_meta(conn)["dims"] == 512


def test_meta_roundtrip(conn):
    replace_index(conn, [chunk("handbook/support/a.md")], [vec()], META)
    assert read_meta(conn) == META


def test_lexeme_df_counts_chunks(conn):
    chunks = [chunk("handbook/support/a.md", i, b) for i, b in enumerate(["team team", "team"])]
    replace_index(conn, chunks, [vec()] * 2, META)
    assert conn.execute("SELECT ndoc FROM lexeme_df WHERE lexeme = 'team'").fetchone() == (2,)


def test_create_schema_rejects_other_dims(conn):
    create_schema(conn, 768)
    with pytest.raises(ValueError):
        create_schema(conn, 512)


def test_connect_needs_a_url(monkeypatch):
    monkeypatch.delenv("HANDBOOK_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        connect()


def _url(conn):
    return psycopg.conninfo.make_conninfo(conn.info.dsn, password=conn.info.password)
