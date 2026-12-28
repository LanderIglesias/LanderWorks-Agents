import functools
import os
import socket

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from backend.agents.handbook_rag import access
from backend.agents.handbook_rag.answer import Generation
from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import connect, create_schema, replace_index
from backend.agents.handbook_rag.embeddings import MODEL

DEFAULT_URL = "postgresql://handbook:handbook@127.0.0.1:5437/handbook_test"
PORT_PROBE_SECONDS = 0.2


@functools.cache
def _probe(host: str, port: int) -> str | None:
    # Una vez por sesión: en Windows un puerto cerrado de localhost agota el timeout en vez de rechazar
    try:
        socket.create_connection((host, port), timeout=PORT_PROBE_SECONDS).close()
    except OSError as exc:
        return str(exc) or type(exc).__name__
    return None


def _no_postgres(reason: str):
    # En CI las pruebas de fuga no se pueden saltar
    (pytest.fail if os.environ.get("CI") else pytest.skip)(f"Sin Postgres de pruebas: {reason}")


def require_postgres(url: str) -> psycopg.Connection:
    """Conecta a la base de pruebas; sin Postgres, salta (o falla en CI) sin esperar el connect_timeout."""
    info = conninfo_to_dict(url)
    name = info.get("dbname", "")
    if not name.endswith("_test"):
        pytest.fail(f"La base {name!r} no termina en _test: estos tests borran el esquema")
    host, port = info.get("host") or "127.0.0.1", int(info.get("port") or 5432)
    if error := _probe(host, port):
        _no_postgres(f"{host}:{port} no responde ({error})")
    try:
        return connect(url)
    except psycopg.OperationalError as exc:
        _no_postgres(str(exc))


@pytest.fixture
def conn():
    connection = require_postgres(os.environ.get("HANDBOOK_TEST_DATABASE_URL", DEFAULT_URL))
    with connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        create_schema(connection)
        yield connection


# --- API (fase 3b): Postgres real; embeddings y modelo falsos -----------------------------


def vec(*head):
    return [*map(float, head), *[0.0] * (768 - len(head))]


class ApiEnv:
    """La aplicación contra la base de pruebas. `text`, `finish_reason` y `fail` cambian lo que
    hace el modelo; `prompts` guarda cada mensaje que se le envía."""

    def __init__(self, conn):
        self.conn, self.prompts = conn, []
        self.text, self.finish_reason = "Yes [1].", "stop"
        self.fail = {}  # "connect" | "embed" | "generate" → excepción
        self.on_generate = lambda user: None

    def index(self, chunks, **meta):
        base = {
            "dims": 768,
            "model": MODEL,
            "chunking": "sections",
            "commit": "c1",
            "indexed_at": "2026-12-09T11:30:42+00:00",
            "permissions_sha256": access.PERMISSIONS_SHA256,
        }
        replace_index(self.conn, chunks, [vec(1)] * len(chunks), base | meta)

    def connect(self):
        self._maybe_fail("connect")
        return connect(os.environ.get("HANDBOOK_TEST_DATABASE_URL", DEFAULT_URL))

    def embed(self, texts):
        self._maybe_fail("embed")
        return [vec(1) for _ in texts]

    def generate(self, system, user):
        self.prompts.append(user)
        self._maybe_fail("generate")
        self.on_generate(user)
        text = self.text(user) if callable(self.text) else self.text
        return Generation(text, self.finish_reason, 10, 5, 0.01)

    def _maybe_fail(self, step):
        if step in self.fail:
            raise self.fail[step]

    def ask(self, question="decoyword", role="employee", **extra):
        return self.client.post("/api/ask", json={"question": question, "role": role} | extra)

    def cached_rows(self):
        return self.conn.execute("SELECT count(*) FROM answer_cache").fetchone()[0]


@pytest.fixture
def api(conn):
    from backend.agents.handbook_rag.api import create_app

    env = ApiEnv(conn)
    env.index([Chunk("handbook/support/a.md", 0, "Page", "Section", "sec", "decoyword body")])
    app = create_app(connect=env.connect, embed=env.embed, generate=env.generate)
    # la API solo acepta los nombres locales, no el «testserver» de TestClient
    client = TestClient(app, base_url="http://127.0.0.1:8010", raise_server_exceptions=False)
    with client as env.client:
        yield env
