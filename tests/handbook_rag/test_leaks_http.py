"""Fugas de extremo a extremo: lo que recibe el modelo, lo que sale por HTTP y la caché."""

import re

import pytest

from backend.agents.handbook_rag import access
from backend.agents.handbook_rag.access import ROLES
from backend.agents.handbook_rag.chunker import Chunk

FOLDER = {
    "general": "support",
    "engineering": "engineering",
    "security": "security",
    "finance-legal": "finance",
    "people": "hiring",
    "unassigned": "unassigned",
}


def decoy(group):
    secret = f"SECRET-{group}"
    path = f"handbook/{FOLDER[group]}/decoy.md"
    return Chunk(path, 0, f"{secret} title", f"{secret} heading", "sec", f"decoyword {secret} body")


def secrets(text):
    return set(re.findall(r"SECRET-([a-z-]+)", text))


@pytest.fixture
def hostile(api):
    """Todos los señuelos y un modelo que repite el contexto entero y cita de [1] a [8]."""
    api.index([decoy(g) for g in FOLDER])
    api.text = lambda user: user + "".join(f"[{n}]" for n in range(1, 9))
    return api


@pytest.mark.parametrize("role", ROLES)
def test_model_and_response_only_see_the_role_groups(hostile, role):
    r = hostile.ask(role=role)
    assert r.status_code == 200
    # igualdad: también prueba que lo permitido sí llega
    assert secrets(hostile.prompts[-1]) == secrets(r.text) == set(ROLES[role])
    paths = {access.group_for_path(p) for p in re.findall(r"gitlab\.com/(handbook/\w+/)", r.text)}
    assert paths == set(ROLES[role])


def test_answer_with_permission_is_not_reused_without_it(hostile):
    allowed = hostile.ask(role="people_manager")
    assert "people" in secrets(allowed.text)
    denied = hostile.ask(role="employee")
    assert denied.json()["cached"] is False and len(hostile.prompts) == 2
    assert secrets(denied.text) == {"general"}
    for role, first in (("people_manager", allowed), ("employee", denied)):
        again = hostile.ask(role=role).json()
        assert again == first.json() | {"cached": True}


def test_every_role_keeps_its_own_cache(hostile):
    for cached in (False, True):
        for role in ROLES:
            r = hostile.ask(role=role)
            assert r.json()["cached"] is cached
            assert secrets(r.text) == set(ROLES[role])
    assert len(hostile.prompts) == len(ROLES)


def test_folder_restricted_later_does_not_serve_the_old_answer(hostile, monkeypatch):
    assert secrets(hostile.ask().text) == {"general"}
    # support pasa a security: otro access.yml, el mismo commit
    monkeypatch.setitem(access.FOLDERS, "handbook/support", "security")
    monkeypatch.setattr(access, "PERMISSIONS_SHA256", "nuevo")
    r = hostile.ask()
    assert r.status_code == 503 and secrets(r.text) == set()
    hostile.index([decoy(g) for g in FOLDER])
    r = hostile.ask()
    assert (r.status_code, r.json()["cached"], secrets(r.text)) == (200, False, set())


def test_forbidden_and_missing_look_the_same(api):
    api.text = "I couldn't find that."
    public = Chunk("handbook/support/a.md", 0, "Page", "Section", "sec", "nothing about it")
    bodies = []
    # una versión de índice por caso: si no, la segunda saldría de la caché
    for commit, chunks in (("con", [public, decoy("people")]), ("sin", [public])):
        api.index(chunks, commit=commit)
        body = api.ask("decoyword").json()
        assert body.pop("timings") and body["refused"] and not body["cached"]
        bodies.append(body)
    assert bodies[0] == bodies[1]
