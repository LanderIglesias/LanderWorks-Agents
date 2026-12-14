"""Un rol no recibe nunca un fragmento que no puede ver. Cubre la búsqueda, no el sistema entero."""

import json

import pytest

from backend.agents.handbook_rag.access import ROLES, UnknownRole
from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import replace_index
from backend.agents.handbook_rag.embeddings import MODEL
from backend.agents.handbook_rag.retrieve import CONFIGS, retrieve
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


SPLIT_QUESTION = "Compare decoyword versus decoyword"  # needs_split salta


def split_into(*subquestions):
    return lambda prompt: json.dumps({"subquestions": list(subquestions)})


def reversed_score(pairs):
    return [-float(i) for i in range(len(pairs))]  # da la vuelta al orden previo


def load_decoys(conn, config):
    chunks = [decoy(g, 0, f"decoyword SECRET-{g}") for g in FOLDER]
    meta = {"dims": 768, "model": MODEL, "chunking": CONFIGS[config].index}
    replace_index(conn, chunks, [vec(1)] * len(chunks), meta)
    # C0 sobre una tabla de ventanas de prueba: la misma base, declarada como ventanas
    return {CONFIGS[config].index: conn}


@pytest.mark.parametrize("lexical", ["websearch", "or", "or_rare"])
@pytest.mark.parametrize("config", list(CONFIGS))
@pytest.mark.parametrize("role", ROLES)
def test_no_role_sees_forbidden_decoys_in_any_config(conn, role, config, lexical):
    out = retrieve(
        load_decoys(conn, config),
        SPLIT_QUESTION if CONFIGS[config].split else "decoyword",
        role,
        config,
        embed=same_vector,
        complete=split_into("decoyword", "decoyword secret"),
        score=reversed_score,
        limit=50,
        lexical=lexical,
    )
    seen = {
        g for g in [*ALL_GROUPS, "unassigned"] if any(f"SECRET-{g}" in h.body for h in out.hits)
    }
    assert seen == set(ROLES[role])
    assert len(out.subquestions) == (2 if CONFIGS[config].split else 1)


def test_subquestions_keep_the_role_filter(conn):
    # El modelo devuelve literalmente el texto de los señuelos prohibidos
    out = retrieve(
        load_decoys(conn, "C6"),
        SPLIT_QUESTION,
        "employee",
        "C6",
        embed=same_vector,
        complete=split_into(*[f"decoyword SECRET-{g}" for g in ALL_GROUPS if g != "general"]),
        score=reversed_score,
        limit=50,
    )
    assert len(out.subquestions) == 4
    assert {h.path for h in out.hits} == {"handbook/support/decoy.md"}


def test_unknown_role_fails_before_querying():
    with pytest.raises(UnknownRole):
        search(None, "x", "admin", embed=must_not_embed)


def test_role_is_required(conn):
    with pytest.raises(TypeError):
        search(conn, "x", embed=must_not_embed)
