"""Un rol no recibe nunca un fragmento que no puede ver. Cubre la búsqueda, no el sistema entero."""

import pytest

from backend.agents.handbook_rag.access import ROLES, UnknownRole
from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import replace_index
from backend.agents.handbook_rag.search import search

FOLDER = {
    "general": "support",
    "engineering": "engineering",
    "security": "security",
    "finance-legal": "finance",
    "people": "hiring",
    "unassigned": "unassigned",
}
ALL_GROUPS = [g for g in FOLDER if g != "unassigned"]
VARIANTS = [
    ("dense", "or"),
    *[(m, lex) for m in ("lexical", "hybrid") for lex in ("or", "websearch", "or_rare")],
]


def vec(*head):
    return [*map(float, head), *[0.0] * (768 - len(head))]


def same_vector(texts):
    return [vec(1) for _ in texts]


def must_not_embed(texts):
    raise AssertionError("no se debe calcular ningún embedding")


def decoy(group, ord, body):
    return Chunk(f"handbook/{FOLDER[group]}/decoy.md", ord, "Decoy", "", "", body)


@pytest.fixture
def decoys(conn):
    # El mismo vector que la pregunta: sin filtro, saldrían los primeros
    chunks = [decoy(g, 0, f"decoyword SECRET-{g}") for g in FOLDER]
    replace_index(conn, chunks, [vec(1)] * len(chunks), {"dims": 768})
    return conn


@pytest.mark.parametrize("mode,lexical", VARIANTS)
@pytest.mark.parametrize("role", ROLES)
def test_role_sees_exactly_its_groups(decoys, role, mode, lexical):
    hits = search(
        decoys, "decoyword", role, embed=same_vector, mode=mode, lexical=lexical, limit=50
    )
    seen = {g for g in [*ALL_GROUPS, "unassigned"] if any(f"SECRET-{g}" in h.body for h in hits)}
    assert seen == set(ROLES[role])  # igualdad: también prueba que lo permitido sí sale


@pytest.mark.parametrize("mode,lexical", VARIANTS)
def test_forbidden_crowd_does_not_hide_allowed(conn, mode, lexical):
    # Más prohibidos que el límite interno: si se filtrara después, no quedaría ninguno
    chunks = [decoy("security", i, "decoyword " * 5) for i in range(60)]
    chunks.append(decoy("general", 0, "decoyword once, among several other words"))
    vectors = [vec(1)] * 60 + [vec(1, 0.5)]
    replace_index(conn, chunks, vectors, {"dims": 768})
    hits = search(conn, "decoyword", "employee", embed=same_vector, mode=mode, lexical=lexical)
    assert [h.path for h in hits] == ["handbook/support/decoy.md"]
    # Las posiciones no tienen huecos que delaten documentos ocultos
    assert hits[0].dense_rank == (None if mode == "lexical" else 1)
    assert hits[0].lexical_rank == (None if mode == "dense" else 1)


def test_unknown_role_fails_before_querying():
    with pytest.raises(UnknownRole):
        search(None, "x", "admin", embed=must_not_embed)


def test_role_is_required(conn):
    with pytest.raises(TypeError):
        search(conn, "x", embed=must_not_embed)
