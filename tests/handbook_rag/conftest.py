import functools
import os
import socket

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from backend.agents.handbook_rag.db import connect, create_schema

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
