"""Sin Postgres, la fixture conn se salta al momento en vez de esperar el connect_timeout."""

import socket
import time

import pytest

from tests.handbook_rag.conftest import require_postgres


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_closed_port_skips_in_under_a_second(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    url = f"postgresql://u:p@127.0.0.1:{closed_port()}/handbook_test"
    start = time.perf_counter()
    with pytest.raises(pytest.skip.Exception):
        require_postgres(url)
    assert time.perf_counter() - start < 1


def test_closed_port_fails_in_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")
    url = f"postgresql://u:p@127.0.0.1:{closed_port()}/handbook_test"
    with pytest.raises(pytest.fail.Exception):
        require_postgres(url)
