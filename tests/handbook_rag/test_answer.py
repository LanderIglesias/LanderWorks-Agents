import pytest

from backend.agents.handbook_rag.answer import (
    apply_citations,
    build_context,
    count_tokens,
    render_context,
)
from backend.agents.handbook_rag.search import Hit


def words(text):
    return len(text.split())


def hit(id, body="Body text.", path="handbook/company/a.md", anchor="sec"):
    return Hit(
        id, path, "Title", "Heading", anchor, body, f"https://x/{id}#{anchor}", None, None, 0
    )


def body(n):
    return " ".join(["w"] * n)


def test_context_keeps_ranking_order_and_numbers_from_1():
    blocks = build_context([hit(7), hit(3), hit(5)], count=words)
    assert [b.n for b in blocks] == [1, 2, 3]
    assert [b.hit.id for b in blocks] == [7, 3, 5]
    assert blocks[0].text.startswith("[1] Title › Heading")


def test_context_stops_at_8_chunks():
    assert len(build_context([hit(i) for i in range(10)], count=words)) == 8


def test_context_skips_a_chunk_that_does_not_fit_and_keeps_trying():
    hits = [hit(1, body(40)), hit(2, body(80)), hit(3, body(30))]
    blocks = build_context(hits, count=words, max_tokens=100)
    assert [b.n for b in blocks] == [1, 2]
    assert [b.hit.id for b in blocks] == [1, 3]
    assert blocks[1].text.startswith("[2] ")
    assert blocks[1].text.endswith(body(30))  # el 3.º entra entero, sin truncar


@pytest.mark.parametrize("count", [words, count_tokens], ids=["words", "tiktoken"])
def test_first_chunk_is_truncated_never_empty(count):
    hits = [hit(1, body(5000)), hit(2, "short")]
    blocks = build_context(hits, count=count, max_tokens=2500)
    assert len(blocks) == 1
    assert 0 < count(blocks[0].text) <= 2500
    assert "w" in blocks[0].text


def test_no_hits_no_context():
    assert build_context([]) == []


def test_render_context_delimits_the_handbook():
    text = render_context(build_context([hit(1), hit(2)], count=words))
    assert text.startswith("<handbook>")
    assert text.endswith("</handbook>")
    assert "[2] Title › Heading" in text


def test_citations_keep_valid_and_drop_invalid():
    blocks = build_context([hit(1), hit(2)], count=words)
    text, citations, had = apply_citations("A [1]. B [3]. C [2].", blocks)
    assert text == "A [1]. B. C [2]."
    assert [c.n for c in citations] == [1, 2]
    assert [c.url for c in citations] == ["https://x/1#sec", "https://x/2#sec"]
    assert had is True


def test_citation_lists_and_adjacent_brackets():
    blocks = build_context([hit(1), hit(2)], count=words)
    text, citations, _ = apply_citations("X [1, 2]. Y [2][1].", blocks)
    assert [c.n for c in citations] == [1, 2]
    assert text == "X [1, 2]. Y [2][1]."
    text, citations, _ = apply_citations("Z [1, 9].", blocks)
    assert text == "Z [1]."
    assert [c.n for c in citations] == [1]


def test_non_bracket_markers_are_not_citations():
    blocks = build_context([hit(1), hit(2)], count=words)
    text, citations, had = apply_citations("X 【1】 (1) [1-2]", blocks)
    assert citations == []
    assert had is False
    assert text == "X 【1】 (1) [1-2]"


def test_dropping_a_citation_keeps_markdown_indentation():
    blocks = build_context([hit(1)], count=words)
    text, _, _ = apply_citations("- a [1]\n  - nested [4]\n  - b", blocks)
    assert text == "- a [1]\n  - nested\n  - b"


def test_count_tokens_uses_o200k():
    assert count_tokens("hello world") == 2
