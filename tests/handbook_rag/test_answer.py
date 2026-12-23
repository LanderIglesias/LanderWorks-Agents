import pytest

from backend.agents.handbook_rag.answer import (
    ANSWER_PROMPT,
    REFUSAL,
    Generation,
    LeakError,
    _client,
    apply_citations,
    build_context,
    count_tokens,
    render_context,
    respond,
    segments,
)
from backend.agents.handbook_rag.retrieve import Retrieval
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


@pytest.mark.parametrize(
    "raw,text,cited",
    [
        ("Use `arr[1]`.", "Use `arr[1]`.", []),
        ("Use `arr[0]` here [1].", "Use `arr[0]` here [1].", [1]),  # [0] no se borra
        ("Use arr[1].", "Use arr[1].", [1]),  # sin marcar como código, es cita
        ("Use arr[0] [1].", "Use arr [1].", [1]),  # sin marcar e inválida: se quita
        ("for the year[2].", "for the year[2].", [2]),  # el caso real de la fase 3a
        ("A [1]\n```py\nx = [2]\n```\nB", "A [1]\n```py\nx = [2]\n```\nB", [1]),
        ("A [1]\n```py\nx = [2]", "A [1]\n```py\nx = [2]", [1]),  # bloque sin cerrar
        ("``a ` [2]`` [1]", "``a ` [2]`` [1]", [1]),
        ("odd ` tick [1]\n\nnext ` [2]", "odd ` tick [1]\n\nnext ` [2]", [1, 2]),
        ("- odd ` [1]\n- next ` [2]", "- odd ` [1]\n- next ` [2]", [1, 2]),  # otro elemento
        ("1. odd ` [1]\n2. next ` [2]", "1. odd ` [1]\n2. next ` [2]", [1, 2]),
        ("```\na[0]\n``` [1]\nB [2]", "```\na[0]\n``` [1]\nB [2]", [1, 2]),  # cita tras el cierre
        (
            "1. A:\n\n    ```\n    a[0]\n\n    b[1]\n    ```",
            "1. A:\n\n    ```\n    a[0]\n\n    b[1]\n    ```",
            [],
        ),
    ],
)
def test_marked_code_is_not_a_citation(raw, text, cited):
    blocks = build_context([hit(1), hit(2)], count=words)
    out, citations, _ = apply_citations(raw, blocks)
    assert (out, [c.n for c in citations]) == (text, cited)


def test_segments_split_text_code_and_citations():
    assert segments("**A** [1, 2] `b[1]`\n```py\nc\n```") == [
        {"kind": "text", "text": "**A** "},
        {"kind": "cite", "ns": [1, 2]},
        {"kind": "text", "text": " "},
        {"kind": "code", "text": "b[1]", "block": False},
        {"kind": "text", "text": "\n"},
        {"kind": "code", "text": "c", "block": True},
    ]


def test_segments_of_an_unclosed_block_and_of_plain_text():
    assert segments("A\n```py\nx = [2]") == [
        {"kind": "text", "text": "A\n"},
        {"kind": "code", "text": "x = [2]", "block": True},
    ]
    assert segments(REFUSAL) == [{"kind": "text", "text": REFUSAL}]


@pytest.mark.parametrize(
    "text,code,block",
    [
        ("Run ```git status\ngit add .``` now", "git status\ngit add .", False),
        ("1. ```py\n   a[0]\n   ```\n2. b", "   a[0]", True),
        ("- A\n\n    ```py\n    a[0]\n    ```\nB", "    a[0]", True),
        ("```\na\n``` [1]", "a", True),
        ("```\nuse `x`", "use `x`", True),  # sin cerrar
    ],
)
def test_segments_do_not_lose_code(text, code, block):
    found = [s for s in segments(text) if s["kind"] == "code"]
    assert found == [{"kind": "code", "text": code, "block": block}]


def test_count_tokens_uses_o200k():
    assert count_tokens("hello world") == 2


# --- Task 3: respond() --------------------------------------------------------


def retrieval(*hits):
    return Retrieval(list(hits), ["q"], False)


class FakeModel:
    def __init__(self, text, finish_reason="stop"):
        self.result = Generation(text, finish_reason, 100, 20, 0.5)
        self.calls = []

    def __call__(self, system, user):
        self.calls.append((system, user))
        return self.result


def run(text, *hits, finish_reason="stop"):
    model = FakeModel(text, finish_reason)
    hits = hits or (hit(1), hit(2))
    return respond("How long?", "employee", retrieval(*hits), generate=model, count=words), model


def test_answer_with_valid_citation_keeps_text():
    a, model = run("Leave is 16 weeks [1].")
    assert (a.text, a.refused, a.flags) == ("Leave is 16 weeks [1].", False, [])
    assert [c.n for c in a.citations] == [1]
    assert len(a.context) == 2
    system, user = model.calls[0]
    assert system == ANSWER_PROMPT
    assert "<handbook>" in user and "How long?" in user


def test_no_citation_becomes_literal_refusal():
    a, _ = run("Leave is 16 weeks.")
    assert (a.text, a.refused) == (REFUSAL, True)
    assert a.flags == ["no_valid_citation", "no_citations"]
    assert a.raw == "Leave is 16 weeks."


def test_only_citation_inside_code_is_a_refusal():
    a, _ = run("Use `arr[1]`.")
    assert a.refused and a.flags == ["no_valid_citation", "no_citations"]


def test_only_invalid_citations_becomes_refusal():
    a, _ = run("Leave is 16 weeks [7].")
    assert a.text == REFUSAL
    assert a.flags == ["no_valid_citation", "all_citations_invalid"]
    assert a.citations == []


def test_model_refusal_in_other_words_is_normalized():
    a, _ = run("Sorry, not in the docs.")
    assert a.text == REFUSAL


def test_empty_and_truncated_are_flagged_not_retried():
    a, model = run("")
    assert "empty" in a.flags and a.text == REFUSAL
    assert len(model.calls) == 1
    a, _ = run("Leave is [1", finish_reason="length")
    assert "truncated" in a.flags and a.refused


def test_no_hits_does_not_call_the_model_with_empty_context():
    model = FakeModel("Leave is 16 weeks [1].")
    a = respond("How long?", "employee", retrieval(), generate=model, count=words)
    assert model.calls == []
    flags = ["no_valid_citation", "no_citations", "no_context"]
    assert (a.text, a.flags, a.context, a.refused) == (REFUSAL, flags, [], True)
    assert (a.generation.input_tokens, a.generation.output_tokens) == (0, 0)


@pytest.mark.parametrize("path", ["handbook/hiring/x.md", "nowhere/x.md"])
def test_leaked_context_raises(path):
    model = FakeModel("x [1]")
    with pytest.raises(LeakError):
        respond("q", "employee", retrieval(hit(1), hit(2, path=path)), generate=model)
    assert model.calls == []


def test_prompt_carries_the_literal_refusal():
    assert REFUSAL in ANSWER_PROMPT


def test_model_client_does_not_retry():
    # con los 2 reintentos por defecto, un 503 tardaba 3 x 120 s
    client = _client()
    assert (client.max_retries, client.timeout) == (0, 120)
