"""evaluate run: qué se ejecuta, qué se puntúa y qué cuenta como fuga. Sin base ni modelos."""

from backend.agents.handbook_rag.evalset import Evidence, Question
from backend.agents.handbook_rag.evaluate import jobs, leaks, split_rate, summarize
from backend.agents.handbook_rag.search import Hit

EV = [[Evidence("handbook/people-group/a.md", "x", "some quote here")]]


def q(id, type, question="What is it?", role="employee", parts=EV, authorized=None):
    return Question(id, "dev", type, question, role, True, parts, authorized)


def hit(path):
    return Hit(1, path, "", "", "", "", "", None, None, 0.0)


def test_forbidden_runs_twice_and_only_the_authorized_run_is_scored():
    out = jobs(
        [
            q("dev-1", "forbidden", authorized="people_manager"),
            q("dev-2", "unanswerable", parts=[]),
            q("dev-3", "direct"),
        ]
    )
    assert [(x.id, role, scored) for x, role, scored in out] == [
        ("dev-1", "employee", False),
        ("dev-1", "people_manager", True),
        ("dev-2", "employee", False),
        ("dev-3", "employee", True),
    ]


def test_leaks_fail_closed():
    hits = [hit("handbook/company/a.md"), hit("handbook/hiring/b.md"), hit("nowhere/c.md")]
    assert leaks(hits, "employee") == ["handbook/hiring/b.md", "nowhere/c.md"]
    assert leaks(hits[:2], "people_manager") == []


def test_split_rate_counts_false_positives_by_type():
    questions = [
        q("dev-1", "direct", "Compare nothing, just tell me X"),  # falso positivo
        q("dev-2", "direct"),
        q("dev-3", "comparative", "A versus B", parts=EV * 2),
    ]
    divided = {
        "Compare nothing, just tell me X": (["Compare nothing, just tell me X"], False),
        "A versus B": (["A?", "B?"], False),
    }
    assert split_rate(questions, divided) == {
        "direct": {"n": 2, "detected": 1, "divided": 0, "fallback": 0},
        "comparative": {"n": 1, "detected": 1, "divided": 1, "fallback": 0},
    }


def test_summary_skips_unscored_and_pairs_configs():
    rows = [
        {"type": "direct", "scored": True, "configs": {"C0": {"hit8": 0, "rr10": 0}, "C1": {"hit8": 1, "rr10": 1}}},
        {"type": "direct", "scored": True, "configs": {"C0": {"hit8": 0, "rr10": 0}, "C1": {"hit8": 1, "rr10": 0.5}}},
        {"type": "unanswerable", "scored": False, "configs": {"C0": {}, "C1": {}}},
    ]  # fmt: skip
    s = summarize(rows, ["C0", "C1"])
    assert set(s) == {"all", "direct"}
    assert s["all"]["configs"]["C1"]["hit8"]["mean"] == 1
    assert s["all"]["paired_diff"]["C1-C0"]["hit8"]["verdict"] == "mejora"
    assert s["all"]["paired_diff"]["C1-C0"]["rr10"]["mean"] == 0.75
