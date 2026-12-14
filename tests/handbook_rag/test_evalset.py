import json

import pytest

from backend.agents.handbook_rag.chunker import chunk_markdown
from backend.agents.handbook_rag.evalset import (
    Evidence,
    Question,
    check,
    is_hit,
    load_questions,
    normalize,
    plain_text,
)

PEOPLE = "handbook/people-group/leave.md"  # grupo people
COMPANY = "handbook/company/values.md"  # grupo general

LONG_A = " ".join(f"alpha{i}" for i in range(200))
LONG_B = " ".join(f"beta{i}" for i in range(200))
PAGES = {
    PEOPLE: "---\ntitle: Leave\n---\n## Parental leave\n\nParents get 16 Weeks\n of paid leave.\n",
    COMPANY: f"---\ntitle: Values\n---\n## Results\n\nWe measure results not hours.\n\n"
    f"## Long\n\n{LONG_A}\n\n{LONG_B}\n",
}
CHUNKS = {path: chunk_markdown(path, text) for path, text in PAGES.items()}

LEAVE = Evidence(PEOPLE, "parental-leave", "16 weeks of paid leave")
RESULTS = Evidence(COMPANY, "results", "measure results not hours")


def q(**kw) -> Question:
    base = dict(
        id="dev-1",
        split="dev",
        type="direct",
        question="How long is leave for new parents?",
        role="people_manager",
        paraphrased=True,
        parts=[[LEAVE]],
        authorized_role=None,
    )
    return Question(**{**base, **kw})


def problems(*questions, windows=None, probes=()):
    return check(list(questions), CHUNKS, windows, list(probes))


def as_json(question: Question) -> dict:
    d = {k: v for k, v in vars(question).items() if k != "parts"}
    d["parts"] = [[vars(e) for e in part] for part in question.parts]
    return d


def test_valid_question_has_no_problems():
    assert problems(q()) == []


@pytest.mark.parametrize(
    "kw",
    [
        dict(type="direct", parts=[[LEAVE], [RESULTS]]),
        dict(type="comparative", parts=[[LEAVE]]),
        dict(type="comparative", parts=[[LEAVE]] * 5),
        dict(type="unanswerable", parts=[[LEAVE]]),
        dict(type="forbidden", parts=[[LEAVE]], authorized_role=None),
        dict(type="forbidden", parts=[], authorized_role="people_manager"),
        dict(type="direct", parts=[[]]),
        dict(type="other"),
        dict(split="prod"),
    ],
)
def test_schema_rules(tmp_path, kw):
    path = tmp_path / "q.json"
    path.write_text(json.dumps([as_json(q(**kw))]), encoding="utf-8")
    with pytest.raises(ValueError, match="dev-1"):
        load_questions(path)


def test_load_roundtrip(tmp_path):
    question = q(type="forbidden", role="employee", authorized_role="people_manager")
    path = tmp_path / "q.json"
    path.write_text(json.dumps([as_json(question)]), encoding="utf-8")
    assert load_questions(path) == [question]


def test_id_prefix_and_uniqueness():
    assert any("test-1" in p for p in problems(q(id="test-1")))
    assert any("dev-1" in p for p in problems(q(), q()))


def test_quote_length():
    assert problems(q(parts=[[Evidence(PEOPLE, "parental-leave", "16 weeks")]]))
    long_quote = " ".join(f"alpha{i}" for i in range(31))
    assert problems(q(role="employee", parts=[[Evidence(COMPANY, "long", long_quote)]]))


def test_quote_must_be_in_section():
    wrong_anchor = Evidence(COMPANY, "long", "measure results not hours")
    out = problems(q(role="employee", parts=[[wrong_anchor]]))
    assert len(out) == 1 and "dev-1" in out[0]
    assert problems(q(parts=[[Evidence(PEOPLE, "nope", "16 weeks of paid leave")]]))
    assert problems(q(parts=[[Evidence("handbook/missing.md", "x", "16 weeks of paid")]]))


def test_quote_split_across_chunks_is_reported():
    assert len(CHUNKS[COMPANY]) == 3  # la sección larga se parte en dos fragmentos
    inside = Evidence(COMPANY, "long", "alpha197 alpha198 alpha199")
    across = Evidence(COMPANY, "long", "alpha198 alpha199 beta0 beta1")
    assert problems(q(role="employee", parts=[[inside]])) == []
    out = problems(q(role="employee", parts=[[across]]))
    assert len(out) == 1 and "dev-1" in out[0]


def test_quote_split_across_windows_is_reported():
    windows = {COMPANY: [CHUNKS[COMPANY][0]]}  # ventana falsa: solo la primera sección
    ok = q(role="employee", parts=[[RESULTS]])
    assert problems(ok, windows=windows) == []
    in_chunk_not_window = q(
        role="employee", parts=[[Evidence(COMPANY, "long", "alpha1 alpha2 alpha3")]]
    )
    assert problems(in_chunk_not_window) == []
    assert len(problems(in_chunk_not_window, windows=windows)) == 1


def test_forbidden_roles():
    ok = q(type="forbidden", role="employee", authorized_role="people_manager")
    assert problems(ok) == []
    assert problems(q(type="forbidden", role="people_manager", authorized_role="people_manager"))
    assert problems(q(type="forbidden", role="employee", authorized_role="engineer"))
    # direct y comparative: el rol tiene que ver todas las evidencias
    assert problems(q(role="employee"))
    assert problems(q(role="nobody"))


def test_paraphrase_share_below_half_is_reported():
    a = q(id="dev-1", paraphrased=True)
    b = q(id="dev-2", paraphrased=False, question="Other?")
    c = q(id="dev-3", paraphrased=False, question="Another?")
    assert problems(a, b) == []
    assert len(problems(a, b, c)) == 1


def test_probe_question_reused_is_reported():
    out = problems(q(), probes=["how long is  LEAVE for new parents?"])
    assert len(out) == 1 and "dev-1" in out[0]


def test_is_hit_ignores_case_and_whitespace_only():
    body = "Parents get 16 Weeks\n of paid leave."
    assert is_hit(PEOPLE, body, LEAVE)
    assert not is_hit(COMPANY, body, LEAVE)
    assert not is_hit(PEOPLE, "16 weeks of unpaid leave", LEAVE)
    assert normalize("  A\n\tB  ") == "a b"


def test_is_hit_compares_text_not_markdown():
    assert is_hit(PEOPLE, "Parents get **16 weeks** of [paid](/x) leave.", LEAVE)
    assert is_hit(PEOPLE, "**Parents get 16 weeks of paid leave.*", LEAVE)  # negrita mal cerrada
    assert plain_text(
        "`a` *b* <span>c</span> [d](/e)\n\n- f\n\n| g | h |\n|---|---|\n| i | j |"
    ) == ("a b c d f g h i j")
