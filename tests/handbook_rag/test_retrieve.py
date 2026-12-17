"""Configuraciones C0-C6: combinación por turnos, tabla del diseño e índice comprobado."""

import pytest

from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import replace_index
from backend.agents.handbook_rag.embeddings import MODEL
from backend.agents.handbook_rag.retrieve import CONFIGS, interleave, retrieve
from backend.agents.handbook_rag.search import Hit


def hit(id):
    return Hit(id, f"handbook/p{id}.md", "T", "", "", "body", "", None, None, 0.0)


def vec(*head):
    return [*map(float, head), *[0.0] * (768 - len(head))]


def same_vector(texts):
    return [vec(1) for _ in texts]


def must_not_complete(prompt):
    raise AssertionError("no se debe llamar al modelo que divide")


def meta(**overrides):
    return {"dims": 768, "model": MODEL, "chunking": "sections"} | overrides


@pytest.fixture
def sections(conn):
    chunks = [Chunk("handbook/support/a.md", 0, "A", "", "", "laptop policy words")]
    replace_index(conn, chunks, [vec(1)], meta())
    return conn


def test_round_robin_without_duplicates():
    a = [hit(1), hit(2), hit(3)]
    b = [hit(1), hit(4), hit(5)]  # el mejor fragmento lo traen las dos subpreguntas
    assert [h.id for h in interleave([a, b], limit=10)] == [1, 2, 4, 3, 5]
    assert [h.id for h in interleave([a, b], limit=3)] == [1, 2, 4]


def test_configs_match_spec_table():
    table = {
        "C0": ("windows", "dense", False, False),
        "C1": ("sections", "dense", False, False),
        "C2": ("sections", "lexical", False, False),
        "C3": ("sections", "hybrid", False, False),
        "C4": ("sections", "hybrid", True, False),
        "C5": ("sections", "hybrid", False, True),
        "C6": ("sections", "hybrid", True, True),
    }
    assert {k: (c.index, c.mode, c.split, c.rerank) for k, c in CONFIGS.items()} == table


@pytest.mark.parametrize(
    "config,bad",
    [
        ("C0", meta()),  # la base de C0 cortada por secciones
        ("C1", meta(chunking="windows")),
        ("C1", meta(model="text-embedding-3-large")),
        ("C1", meta(dims=1536)),
    ],
)
def test_wrong_index_meta_refused(conn, config, bad):
    chunks = [Chunk("handbook/support/a.md", 0, "A", "", "", "words")]
    replace_index(conn, chunks, [[0.0] * bad["dims"]], bad)
    with pytest.raises(ValueError):
        retrieve({"sections": conn, "windows": conn}, "words", "employee", config, embed=None)


def test_split_not_triggered_makes_no_call(sections):
    out = retrieve(
        {"sections": sections},
        "What is the laptop policy?",
        "employee",
        "C4",
        embed=same_vector,
        complete=must_not_complete,
    )
    assert out.subquestions == ["What is the laptop policy?"] and not out.fallback
    assert [h.path for h in out.hits] == ["handbook/support/a.md"]


def test_split_searches_every_subquestion(sections):
    asked = []

    def embed(texts):
        asked.extend(texts)
        return same_vector(texts)

    out = retrieve(
        {"sections": sections},
        "Compare the laptop policy and the phone policy",
        "employee",
        "C4",
        embed=embed,
        complete=lambda prompt: '{"subquestions": ["laptop policy?", "phone policy?"]}',
    )
    assert out.subquestions == ["laptop policy?", "phone policy?"] and not out.fallback
    assert asked == ["laptop policy?", "phone policy?"]
    assert len(out.hits) == 1  # el mismo fragmento, una vez


def test_rerank_uses_the_scorer(conn):
    chunks = [Chunk("handbook/support/a.md", i, "A", "", "", f"policy {i}") for i in range(3)]
    replace_index(conn, chunks, [vec(1, i) for i in range(3)], meta())
    out = retrieve(
        {"sections": conn},
        "policy",
        "employee",
        "C5",
        embed=same_vector,
        score=lambda pairs: [float(p[1][-1]) for p in pairs],  # gana el número más alto
    )
    assert [h.body for h in out.hits] == ["policy 2", "policy 1", "policy 0"]
