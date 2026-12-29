import sys
import types

import pytest

from backend.agents.handbook_rag.rerank import cross_encoder_scorer, rerank
from backend.agents.handbook_rag.search import Hit


def hit(i: int, body: str) -> Hit:
    return Hit(i, "handbook/a.md", "T", "H", "h", body, "u", i, None, 0.0)


def scores_by_body(table: dict[str, float]):
    seen = []

    def score(pairs):
        seen.append(pairs)
        return [table[text.split("\n")[2]] for _, text in pairs]

    return score, seen


def test_rerank_orders_by_score_and_keeps_ties_stable():
    hits = [hit(1, "a"), hit(2, "b"), hit(3, "c"), hit(4, "d")]
    score, seen = scores_by_body({"a": 0.1, "b": 0.9, "c": 0.5, "d": 0.9})
    assert [h.id for h in rerank("q", hits, score)] == [2, 4, 3, 1]
    assert seen == [[("q", "T\nH\na"), ("q", "T\nH\nb"), ("q", "T\nH\nc"), ("q", "T\nH\nd")]]


def test_rerank_never_adds_or_drops_hits():
    hits = [hit(i, str(i)) for i in range(30)]
    score, _ = scores_by_body({str(i): float(i % 7) for i in range(30)})
    out = rerank("q", hits, score)
    assert sorted(h.id for h in out) == list(range(30))
    assert rerank("q", [], score) == []


def test_rerank_rejects_wrong_number_of_scores():
    with pytest.raises(ValueError):
        rerank("q", [hit(1, "a"), hit(2, "b")], lambda pairs: [1.0])


def test_scorer_requires_cuda(monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.ModuleType("st"))
    with pytest.raises(RuntimeError, match="CUDA"):
        cross_encoder_scorer()
