import json

import pytest

from backend.agents.handbook_rag.splitter import PROMPT, needs_split, split

Q = "What is the difference between parental leave and sick leave?"


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        (Q, True),
        ("Compare the US and UK benefits", True),
        ("How does PTO work in the US vs Canada?", True),
        ("Do both managers and ICs get a bonus?", True),
        ("Who approves expenses? Who pays them?", True),
        ("Who approves leave, and who reviews probation?", True),
        ("Is the trip insured, and is the gift fine?", True),
        ("Do contractors get the same holidays as employees?", True),
        ("Do I need approval for travel and expenses?", False),
        ("Is it the same laptop?", False),
        ("What is X?", False),
        ("Explain betweenness centrality and graphs", False),
        ("Is there a between-meetings policy?", False),
        ("What does the comparator team do?", False),
    ],
)
def test_detector_markers_and_question_marks(question, expected):
    assert needs_split(question) is expected


def reply(obj):
    return lambda prompt: obj if isinstance(obj, str) else json.dumps(obj)


def test_split_returns_two_to_four():
    assert split(Q, reply({"subquestions": ["a", "b"]})) == (["a", "b"], False)
    assert split(Q, reply({"subquestions": ["a", "b", "c", "d"]}))[1] is False


def test_split_single_means_no_split():
    assert split(Q, reply({"subquestions": ["q"]})) == (["q"], False)


def test_prompt_contains_question():
    seen = []
    split(Q, lambda prompt: seen.append(prompt) or '{"subquestions": ["q"]}')
    assert seen == [PROMPT.replace("{question}", Q)] and Q in seen[0]


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        {"subquestions": []},
        {"subquestions": ["a", "b", "c", "d", "e"]},
        {"subquestions": ["a", "  "]},
        {"subquestions": ["a", 3]},
        {"subquestions": "a"},
        {"other": ["a", "b"]},
        ["a", "b"],
    ],
)
def test_invalid_output_falls_back(bad):
    assert split(Q, reply(bad)) == ([Q], True)


def test_connection_error_propagates():
    def down(prompt):
        raise ConnectionError("ollama apagado")

    with pytest.raises(ConnectionError):
        split(Q, down)
