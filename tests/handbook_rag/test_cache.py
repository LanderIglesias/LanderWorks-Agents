"""La caché no puede dar a un rol, o a unos permisos, lo que se guardó con otros."""

import pytest

from backend.agents.handbook_rag import access, cache
from backend.agents.handbook_rag import answer as ans
from backend.agents.handbook_rag.access import ROLES
from backend.agents.handbook_rag.cache import cache_key, create_table, get, purge, put, version

META = {"commit": "abc", "permissions_sha256": "p1", "chunker_version": 1}


def test_key_normalizes_only_case_and_spaces():
    key = cache_key("v", "employee", "are they recorded?")
    assert cache_key("v", "employee", "  Are  THEY\nrecorded? ") == key
    assert cache_key("v", "employee", "are they recorded") != key


def test_key_depends_on_role_and_version():
    assert len({cache_key("v", r, "q") for r in ROLES}) == len(ROLES)
    assert cache_key("v1", "employee", "q") != cache_key("v2", "employee", "q")


def test_version_changes_with_loaded_permissions_even_if_the_index_does_not(monkeypatch):
    before = version(META, "C3")
    assert version(dict(META), "C3") == before
    monkeypatch.setattr(access, "PERMISSIONS_SHA256", "otro")
    assert version(META, "C3") != before


@pytest.mark.parametrize(
    "name",
    [
        "ANSWER_PROMPT", "ANSWER_MODEL", "TEMPERATURE", "SEED", "MAX_TOKENS", "REASONING_EFFORT",
        "MAX_CONTEXT_CHUNKS", "MAX_CONTEXT_TOKENS", "TOKENIZER", "CONTEXT_LIMIT", "REFUSAL",
    ],
)  # fmt: skip
def test_version_changes_with_each_generation_parameter(monkeypatch, name):
    before = version(META, "C3")
    monkeypatch.setattr(ans, name, "otro")
    assert version(META, "C3") != before


@pytest.mark.parametrize("field", list(META))
def test_version_changes_with_the_index(field):
    assert version(META | {field: "otro"}, "C3") != version(META, "C3")


def test_version_changes_with_the_code_that_builds_the_answer(monkeypatch):
    before = version(META, "C3")
    monkeypatch.setattr(cache, "CODE_SHA256", "otro")
    assert version(META, "C3") != before


def test_version_changes_with_the_config():
    assert version(META, "C3") != version(META, "C1")


def test_put_get_and_overwrite(conn):
    create_table(conn)
    create_table(conn)  # se puede repetir
    assert get(conn, "k") is None
    put(conn, "k", "v", {"a": 1})
    put(conn, "k", "v", {"a": "ñ"})
    assert get(conn, "k") == {"a": "ñ"}


def test_two_permission_versions_do_not_share_entries(conn, monkeypatch):
    create_table(conn)
    v1 = version(META, "C3")
    k1 = cache_key(v1, "employee", "q")
    put(conn, k1, v1, {"a": 1})
    monkeypatch.setattr(access, "PERMISSIONS_SHA256", "otro")
    v2 = version(META, "C3")
    k2 = cache_key(v2, "employee", "q")
    assert get(conn, k2) is None
    put(conn, k2, v2, {"a": 2})
    assert (get(conn, k1), get(conn, k2)) == ({"a": 1}, {"a": 2})
    purge(conn, v2)
    assert (get(conn, k1), get(conn, k2)) == (None, {"a": 2})
