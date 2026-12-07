import os

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from backend.agents.handbook_rag.db import connect, create_schema

DEFAULT_URL = "postgresql://handbook:handbook@127.0.0.1:5437/handbook_test"


@pytest.fixture
def conn():
    url = os.environ.get("HANDBOOK_TEST_DATABASE_URL", DEFAULT_URL)
    name = conninfo_to_dict(url).get("dbname", "")
    if not name.endswith("_test"):
        pytest.fail(f"La base {name!r} no termina en _test: estos tests borran el esquema")
    try:
        connection = connect(url)
    except psycopg.OperationalError as exc:
        # En CI las pruebas de fuga no se pueden saltar
        (pytest.fail if os.environ.get("CI") else pytest.skip)(f"Sin Postgres de pruebas: {exc}")
    with connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        create_schema(connection)
        yield connection
