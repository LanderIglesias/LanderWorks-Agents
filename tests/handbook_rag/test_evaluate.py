"""evaluate run: qué se ejecuta, qué se puntúa y qué cuenta como fuga. Sin base ni modelos."""

import json

import pytest

from backend.agents.handbook_rag.evalset import Evidence, Question
from backend.agents.handbook_rag.evaluate import (
    AGREEMENT_MIN,
    MIN_AUTHOR_YES,
    RECALL_MIN,
    add_correction,
    agreement,
    check_frozen,
    choose_lexical,
    ensure_first_pool,
    freeze_record,
    jobs,
    leaks,
    parse_marks,
    pool_candidates,
    pool_markdown,
    pool_sample,
    pooling_summary,
    run_pairs,
    runs,
    seal_sample,
    split_rate,
    summarize,
    table,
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


# --- pooling y congelación (Task 9) ------------------------------------------

PARAMS = {"git_commit": "abc", "git_dirty": False, "rerank_depth": 30, "rrf_k": 60}


def write_questions(path, question="How long is parental leave?"):
    path.write_text(
        json.dumps([{"id": "test-001", "question": question, "parts": []}]), encoding="utf-8"
    )
    return path


def frozen(tmp_path, params=PARAMS):
    questions = write_questions(tmp_path / "questions_test.json")
    freeze_file = tmp_path / "freeze.json"
    freeze_file.write_text(json.dumps(freeze_record(questions, params, {})), encoding="utf-8")
    return questions, freeze_file


def test_run_test_refuses_without_freeze(tmp_path):
    questions = write_questions(tmp_path / "questions_test.json")
    with pytest.raises(ValueError, match="congelad"):
        check_frozen(questions, tmp_path / "freeze.json", PARAMS)


def test_frozen_questions_pass_even_on_another_commit(tmp_path):
    questions, freeze_file = frozen(tmp_path)
    check_frozen(questions, freeze_file, PARAMS | {"git_commit": "def", "git_dirty": True})


def test_run_test_refuses_changed_questions(tmp_path):
    questions, freeze_file = frozen(tmp_path)
    write_questions(questions, "How long is parental leavf?")  # un byte
    with pytest.raises(ValueError, match="sha256"):
        check_frozen(questions, freeze_file, PARAMS)


def test_run_test_refuses_changed_params(tmp_path):
    questions, freeze_file = frozen(tmp_path)
    with pytest.raises(ValueError, match="rerank_depth"):
        check_frozen(questions, freeze_file, PARAMS | {"rerank_depth": 50})


def test_correction_needs_a_freeze_first(tmp_path):
    questions = write_questions(tmp_path / "questions_test.json")
    with pytest.raises(ValueError, match="congelación"):
        add_correction(tmp_path / "freeze.json", questions, PARAMS, reason="errata")


def test_correction_with_reason_is_accepted(tmp_path):
    questions, freeze_file = frozen(tmp_path)
    write_questions(questions, "How long is paid parental leave?")
    with pytest.raises(ValueError, match="motivo"):
        add_correction(freeze_file, questions, PARAMS, reason=" ")
    add_correction(freeze_file, questions, PARAMS, reason="errata en la pregunta")
    check_frozen(questions, freeze_file, PARAMS)
    write_questions(questions, "How long is parental leave?")  # la versión anterior ya no vale
    with pytest.raises(ValueError, match="sha256"):
        check_frozen(questions, freeze_file, PARAMS)


def page_hit(path, anchor, body="Body text."):
    return Hit(1, path, "Title", "Title > Section", anchor, body, "", None, None, 0.0)


A, B, C = "handbook/a.md", "handbook/b.md", "handbook/c.md"


def test_pool_dedupes_by_path_anchor_and_drops_known_evidence():
    question = q("test-001", "direct", parts=[[Evidence(A, "known", "some quote here")]])
    results = {
        "C1": [page_hit(A, "known"), page_hit(B, "x"), page_hit(C, "y")],
        "C3": [page_hit(B, "x"), page_hit(B, "z")] + [page_hit(C, f"n{i}") for i in range(8)],
    }
    found = {(c["path"], c["anchor"]): c["found_by"] for c in pool_candidates(question, results)}
    assert (A, "known") not in found
    assert found[(B, "x")] == 2 and found[(C, "y")] == 1
    assert (C, "n6") not in found  # el noveno de C3 queda fuera del top 8
    assert len(found) == 3 + 6  # B#x, C#y, B#z y seis de C


def test_pool_order_is_shuffled_but_reproducible():
    question = q("test-001", "direct")
    results = {"C1": [page_hit(B, f"s{i}") for i in range(8)]}
    first = [c["anchor"] for c in pool_candidates(question, results)]
    assert first == [c["anchor"] for c in pool_candidates(question, results)]
    assert first != [f"s{i}" for i in range(8)]


def test_pool_output_has_no_ranks_or_configs():
    question = q("test-001", "direct", question="How long is leave?")
    results = {"C5": [page_hit(B, "x", "Parents get **16 weeks** of leave.")]}
    text = pool_markdown([(question, "employee", pool_candidates(question, results))])
    assert "How long is leave?" in text and "16 weeks" in text and "Marca:" in text
    for secret in ("C5", "found_by", "rank", "score", "websearch"):
        assert secret not in text


def test_pool_refuses_second_run(tmp_path):
    ensure_first_pool(tmp_path / "pool.json", tmp_path / "freeze.json")
    (tmp_path / "pool.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="pool"):
        ensure_first_pool(tmp_path / "pool.json", tmp_path / "freeze.json")
    (tmp_path / "pool.json").unlink()
    (tmp_path / "freeze.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="congelad"):
        ensure_first_pool(tmp_path / "pool.json", tmp_path / "freeze.json")


def marks_text(*marks):
    return "\n".join(
        f"### test-001 · c{i:02d}\n> extracto\n\nMarca: {m}\n" for i, m in enumerate(marks, 1)
    )


def test_unsure_marks_are_not_accepted():
    assert parse_marks(marks_text("sí", "no", "Si")) == {
        ("test-001", "c01"): True,
        ("test-001", "c02"): False,
        ("test-001", "c03"): True,
    }
    for bad in ("no estoy seguro", "", "?"):
        with pytest.raises(ValueError, match="c02"):
            parse_marks(marks_text("sí", bad))


def pool_file(*candidates):
    return {"questions": {"test-001": [dict(c) for c in candidates]}, "runs": 7}


def test_accepted_candidates_must_be_added_as_evidence():
    pool = pool_file({"id": "c01", "path": B, "anchor": "x", "found_by": 3},
                     {"id": "c02", "path": C, "anchor": "y", "found_by": 1})  # fmt: skip
    marks = {("test-001", "c01"): True, ("test-001", "c02"): False}
    question = q("test-001", "direct")
    with pytest.raises(ValueError, match="test-001"):
        pooling_summary(pool, marks, [question])
    added = q("test-001", "direct", parts=[EV[0] + [Evidence(B, "x", "a quote here")]])
    assert pooling_summary(pool, marks, [added]) == {
        "runs": 7,
        "questions": {"test-001": {"shown": 2, "accepted": 1, "found_by": [3]}},
    }


def test_unmarked_candidate_or_answered_unanswerable_is_refused():
    pool = pool_file({"id": "c01", "path": B, "anchor": "x", "found_by": 1})
    with pytest.raises(ValueError, match="sin marcar"):
        pooling_summary(pool, {}, [q("test-001", "direct")])
    with pytest.raises(ValueError, match="sin respuesta"):
        pooling_summary(
            pool, {("test-001", "c01"): True}, [q("test-001", "unanswerable", parts=[])]
        )


def test_table_lists_every_run_marks_the_demo_and_shows_verdicts():
    ci = {"mean": 0.5, "lo": 0.25, "hi": 0.75}
    configs = {k: {"n": 2, "hit8": ci, "rr10": ci} for k in ("C1", "C4/websearch", "C4/or")}
    configs["C4/or"]["full8"] = ci
    diff = {"mean": -0.1, "lo": -0.3, "hi": 0.1, "verdict": "sin diferencia demostrable"}
    report = {
        "split": "test",
        "run_at": "2026-12-30T10:00:00+00:00",
        "params": {"git_commit": "abcdef123456"},
        "embedding_usd": 0.0001,
        "leaks": 0,
        "lexical": {"in_configs": "websearch"},
        "split_rate": {"comparative": {"n": 2, "detected": 2, "divided": 1, "fallback": 1}},
        "latency_s": {k: {"p50": 0.02, "p95": 0.5} for k in configs},
        "summary": {
            "all": {"configs": configs, "paired_diff": {"C4/or - C1": {"hit8": diff}}},
            "comparative": {"configs": configs, "paired_diff": {}},
        },
    }
    text = table(report)
    assert "| C4/websearch (demo, sin medir contra Groq) |" in text
    assert "| C4/or |" in text and "| C1 |" in text
    assert "0,50 [0,25–0,75]" in text and "−0,10 [−0,30, +0,10] sin diferencia demostrable" in text
    assert "Fugas: 0" in text and "| comparative | 2 | 2 | 1 | 1 |" in text


def test_blind_sample_is_ten_percent_reproducible_and_spread():
    hidden = {f"test-{q:03d}": [{"id": f"c{i:02d}"} for i in range(1, 31)] for q in range(1, 71)}
    sample = pool_sample(hidden)
    assert len(sample) == 210 and sample == pool_sample(hidden)
    assert len({qid for qid, _ in sample}) > 50  # no se concentra en unas pocas preguntas


def test_claude_may_mark_unsure_but_the_author_may_not():
    assert parse_marks(marks_text("sí", "dudoso"), unsure=True) == {
        ("test-001", "c01"): True,
        ("test-001", "c02"): None,
    }
    with pytest.raises(ValueError, match="c02"):
        parse_marks(marks_text("sí", "dudoso"))


def test_agreement_counts_unsure_as_disagreement_and_applies_both_thresholds():
    keys = [("q", f"c{i:03d}") for i in range(100)]
    author = {k: i < 12 for i, k in enumerate(keys)}  # 12 «sí» del autor
    claude = dict(author) | {keys[0]: None, keys[50]: True}  # dudosa sobre un «sí», error claro
    result = agreement(author, claude, keys)
    assert (result["n"], result["agree"], result["unsure"], result["wrong"]) == (100, 98, 1, 1)
    assert (result["author_yes"], result["recall_found"], result["recall_evaluable"]) == (
        12,
        11,
        True,
    )
    assert result["pct"] == 0.98 and result["recall_yes"] == 0.9167
    assert (AGREEMENT_MIN, RECALL_MIN, MIN_AUTHOR_YES) == (0.85, 0.80, 10)
    assert result["use_preannotation"] is True
    assert 0 < result["kappa"] < 1  # sobre las 99 que Claude no dejó dudosas
    claude |= {keys[1]: False, keys[2]: False}  # 9 de 12: el 96 % de coincidencia no basta
    result = agreement(author, claude, keys)
    assert result["pct"] >= AGREEMENT_MIN and result["use_preannotation"] is False


def test_agreement_with_few_author_yes_discards_preannotation():
    keys = [("q", f"c{i:03d}") for i in range(100)]
    author = {k: i < 9 for i, k in enumerate(keys)}  # regla A: menos de 10 «sí»
    result = agreement(author, dict(author), keys)
    assert result["pct"] == 1.0 and result["recall_evaluable"] is False
    assert result["use_preannotation"] is False


def test_agreement_refuses_missing_marks():
    keys = [("q", "c1"), ("q", "c2")]
    with pytest.raises(ValueError, match="c2"):
        agreement({keys[0]: True}, {keys[0]: True, keys[1]: False}, keys)


def test_sample_is_sealed_only_complete_and_before_any_claude_mark():
    keys = [("test-001", "c01"), ("test-001", "c02")]
    text = marks_text("sí", "no")
    seal = seal_sample(text, keys, claude_exists=False)
    assert len(seal["sha256"]) == 64 and (seal["n"], seal["yes"], seal["no"]) == (2, 1, 1)
    with pytest.raises(ValueError, match="pre-anotación"):
        seal_sample(text, keys, claude_exists=True)
    with pytest.raises(ValueError, match="c02"):
        seal_sample(marks_text("sí"), keys, claude_exists=False)
