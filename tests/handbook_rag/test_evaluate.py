"""evaluate run: qué se ejecuta, qué se puntúa y qué cuenta como fuga. Sin base ni modelos."""

from backend.agents.handbook_rag.evalset import Evidence, Question
from backend.agents.handbook_rag.evaluate import (
    choose_lexical,
    jobs,
    leaks,
    run_pairs,
    runs,
    split_rate,
    summarize,
)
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
    s = summarize(rows, ["C0", "C1"], [("C1", "C0")])
    assert set(s) == {"all", "direct"}
    assert s["all"]["configs"]["C1"]["hit8"]["mean"] == 1
    assert s["all"]["paired_diff"]["C1 - C0"]["hit8"]["verdict"] == "mejora"
    assert s["all"]["paired_diff"]["C1 - C0"]["rr10"]["mean"] == 0.75


def test_runs_expand_lexical_variants_only_where_there_is_a_lexical_part():
    keys = [k for k, _, _ in runs(["C0", "C1", "C2", "C3"], ["websearch", "or"])]
    assert keys == ["C0", "C1", "C2/websearch", "C2/or", "C3/websearch", "C3/or"]
    assert [k for k, _, _ in runs(["C3"], [])] == ["C3"]


def test_pairs_keep_the_same_variant_on_both_sides():
    keys = [k for k, _, _ in runs(["C1", "C2", "C3", "C4"], ["websearch", "or"])]
    pairs = run_pairs(keys)
    assert ("C3/or", "C1") in pairs and ("C3/or", "C2/or") in pairs
    assert ("C4/or", "C3/or") in pairs and ("C3/or", "C2/websearch") not in pairs
    assert ("C3/or", "C3/websearch") in pairs and ("C2/or", "C2/websearch") in pairs


def summary_for(hit, rr, p95):
    configs = {f"C3/{v}": {"hit8": {"mean": hit[v]}, "rr10": {"mean": rr[v]}} for v in hit}
    return {"all": {"configs": configs}}, {f"C3/{v}": {"p95": p95[v]} for v in hit}


V = ["websearch", "or", "or_rare"]


def d(*values):
    return dict(zip(V, values, strict=True))


def test_rule_prefers_or_rare_when_all_within_004():
    s, lat = summary_for(d(0.84, 0.86, 0.85), d(0.9, 0.1, 0.1), d(0, 0, 0))
    assert choose_lexical(s, lat, V) == "or_rare"
    # Justo 0,04 no es «menos de 0,04»: gana la de mayor Hit@8
    s, lat = summary_for(d(0.84, 0.88, 0.86), d(0.9, 0.1, 0.1), d(0, 0, 0))
    assert choose_lexical(s, lat, V) == "or"


def test_rule_takes_best_hit_then_mrr_then_p95():
    s, lat = summary_for(d(0.08, 0.92, 0.88), d(0, 0.1, 0.9), d(0, 0, 0))
    assert choose_lexical(s, lat, V) == "or"
    s, lat = summary_for(d(0.08, 0.92, 0.92), d(0, 0.5, 0.6), d(0, 0, 0))
    assert choose_lexical(s, lat, V) == "or_rare"
    s, lat = summary_for(d(0.08, 0.92, 0.92), d(0, 0.5, 0.5), d(0, 0.2, 0.3))
    assert choose_lexical(s, lat, V) == "or"
