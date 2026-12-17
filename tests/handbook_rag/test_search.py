import pytest

from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import replace_index
from backend.agents.handbook_rag.search import rrf, search

LEXICAL = ["or", "websearch", "or_rare"]


def vec(*head):
    return [*map(float, head), *[0.0] * (768 - len(head))]


def same_vector(texts):
    return [vec(1) for _ in texts]


def load(conn, bodies, vectors=None):
    chunks = [Chunk("handbook/support/a.md", i, "Page", "", "", b) for i, b in enumerate(bodies)]
    replace_index(conn, chunks, vectors or [vec(1)] * len(chunks), {"dims": 768})


def test_rrf():
    result = rrf([[1, 2], [2, 3]])
    assert [id for id, _ in result] == [2, 1, 3]
    assert result[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_lexical_or_finds_partial_match(conn):
    load(conn, ["escalation happens by pager"])
    question = "escalation pager weekend holiday rotation"

    def bodies(lexical):
        hits = search(
            conn, question, "employee", embed=same_vector, mode="lexical", lexical=lexical
        )
        return [h.body for h in hits]

    assert bodies("or") == ["escalation happens by pager"]
    assert bodies("websearch") == []


def test_or_rare_drops_common_terms(conn):
    load(conn, ["the team"] * 20 + ["a zylophone"])

    def bodies(question):
        hits = search(
            conn, question, "employee", embed=same_vector, mode="lexical", lexical="or_rare"
        )
        return {h.body for h in hits}

    assert bodies("team zylophone") == {"a zylophone"}
    assert bodies("team") == {"the team"}  # todos comunes: se usan todos


@pytest.mark.parametrize("lexical", LEXICAL)
@pytest.mark.parametrize("mode", ["dense", "lexical", "hybrid"])
@pytest.mark.parametrize(
    "question", ["", "  ", "what is the", "O'Brien \\ 'x' & | ! <->", "a:*", "x\0y", "\\"]
)
def test_odd_questions_do_not_fail(conn, question, mode, lexical):
    load(conn, ["O'Brien wrote this"])
    hits = search(conn, question, "employee", embed=same_vector, mode=mode, lexical=lexical)
    if not question.strip() or (question == "what is the" and mode == "lexical"):
        assert hits == []


def test_quoted_terms_still_match(conn):
    load(conn, ["O'Brien wrote this", "nothing"])
    hits = search(
        conn, "O'Brien \\ 'x' & |", "employee", embed=same_vector, mode="lexical", lexical="or"
    )
    assert [h.body for h in hits] == ["O'Brien wrote this"]


def test_ranks_are_reported(conn):
    load(conn, ["zylophone", "nothing"], [vec(0, 1), vec(1)])
    hits = search(conn, "zylophone", "employee", embed=same_vector)
    assert {h.body: (h.dense_rank, h.lexical_rank) for h in hits} == {
        "zylophone": (2, 1),
        "nothing": (1, None),
    }
    only_words = search(conn, "zylophone", "employee", embed=same_vector, mode="lexical")
    assert [(h.dense_rank, h.lexical_rank) for h in only_words] == [(None, 1)]


def test_limit_and_url(conn):
    load(conn, ["zylophone"] * 60)
    assert len(search(conn, "zylophone", "employee", embed=same_vector)) == 8
    hits = search(conn, "zylophone", "employee", embed=same_vector, limit=50)
    assert len(hits) == 50
    assert hits[0].url == "https://handbook.gitlab.com/handbook/support/a/"


@pytest.mark.parametrize("wrong", [0, 51, -1, 8.0, "8", True, None])
def test_limit_out_of_range_raises(conn, wrong):
    with pytest.raises(ValueError):
        search(conn, "x", "employee", embed=same_vector, limit=wrong)


@pytest.mark.parametrize("wrong", [{"mode": "x"}, {"lexical": "x"}])
def test_unknown_variant_raises(conn, wrong):
    with pytest.raises(ValueError):
        search(conn, "x", "employee", embed=same_vector, **wrong)


def test_default_lexical_is_websearch(conn):
    # Decidido con los sondeos de la fase 1: hybrid 18/20 con websearch frente a 13/20 con or
    load(conn, ["escalation happens by pager"])
    question = "escalation pager weekend holiday rotation"
    assert search(conn, question, "employee", embed=same_vector, mode="lexical") == []
