import pytest

from backend.agents.handbook_rag.evalset import Evidence, Question
from backend.agents.handbook_rag.metrics import (
    bootstrap_ci,
    first_rank,
    paired_diff,
    question_scores,
)

PAGE = "handbook/a.md"


def results_with(hits: dict[int, str], n: int = 12) -> list[tuple[str, str]]:
    """n resultados de relleno; en la posición r (desde 1) va el cuerpo hits[r]."""
    return [(PAGE, hits.get(r, f"filler {r}")) for r in range(1, n + 1)]


def ev(quote: str, path: str = PAGE) -> Evidence:
    return Evidence(path, "a", quote)


def q(parts, type_="direct") -> Question:
    return Question("dev-001", "dev", type_, "?", "employee", False, parts)


@pytest.mark.parametrize(("rank", "hit8", "rr10"), [(3, 1, 1 / 3), (9, 0, 1 / 9), (11, 0, 0)])
def test_hit_and_rr(rank, hit8, rr10):
    results = results_with({rank: "the Needle  is here"})
    part = [ev("the needle is")]
    assert first_rank(results, part) == rank
    assert question_scores(results, q([part])) == {"hit8": hit8, "rr10": pytest.approx(rr10)}


def test_rank_needs_same_page():
    assert first_rank([("handbook/b.md", "the needle is")], [ev("the needle is")]) is None


def test_alternatives_any_counts():
    results = results_with({5: "second quote", 7: "first quote"})
    assert first_rank(results, [ev("first quote"), ev("second quote")]) == 5


def test_full_coverage_needs_every_part():
    parts = [[ev("part one")], [ev("part two")]]
    scores = question_scores(results_with({2: "part one", 12: "part two"}), q(parts, "comparative"))
    assert scores == {"hit8": 1, "rr10": 0.5, "full8": 0}
    scores = question_scores(results_with({2: "part one", 8: "part two"}), q(parts, "comparative"))
    assert scores["full8"] == 1


def test_unanswerable_has_no_hits():
    assert question_scores(results_with({}), q([], "unanswerable")) == {"hit8": 0, "rr10": 0}


def test_bootstrap_is_deterministic_and_brackets_mean():
    values = [1.0] * 15 + [0.0] * 10
    lo, hi = bootstrap_ci(values, n=2000)
    assert (lo, hi) == bootstrap_ci(values, n=2000)
    assert 0 <= lo < 0.6 < hi <= 1
    assert bootstrap_ci([1.0] * 5, n=100) == (1.0, 1.0)


def test_paired_diff_verdicts():
    a = [1.0, 0.0] * 12 + [1.0]
    same = paired_diff(a, a, n=2000)
    assert same["verdict"] == "sin diferencia demostrable" and same["mean"] == 0
    better = paired_diff([1.0] * 25, [0.0] * 25, n=2000)
    assert better == {"mean": 1.0, "lo": 1.0, "hi": 1.0, "verdict": "mejora"}
    assert paired_diff([0.0] * 25, [1.0] * 25, n=2000)["verdict"] == "empeora"
    with pytest.raises(ValueError):
        paired_diff([1.0], [1.0, 0.0])
