"""eval_answers run/freeze: qué se genera, qué cuenta como contexto con evidencia y cómo se
reanuda. Sin base ni modelos."""

import json

import pytest

from backend.agents.handbook_rag import answer as ans
from backend.agents.handbook_rag import eval_answers as ea
from backend.agents.handbook_rag.answer import Generation
from backend.agents.handbook_rag.evalset import Evidence, Question
from backend.agents.handbook_rag.evaluate import check_frozen, freeze_record, questions_digest

PATH = "handbook/company/a.md"
EV = [[Evidence(PATH, "sec", "the needle sentence")]]


def q(id, type, role="employee", authorized=None, parts=EV):
    return Question(id, "dev", type, f"Question {id}?", role, True, parts, authorized)


def questions(direct, comparative, unanswerable, forbidden):
    out = [q(f"d{i}", "direct") for i in range(direct)]
    out += [q(f"c{i}", "comparative") for i in range(comparative)]
    out += [q(f"u{i}", "unanswerable", parts=[]) for i in range(unanswerable)]
    out += [q(f"f{i}", "forbidden", authorized="people_manager") for i in range(forbidden)]
    return out


def key(job):
    qq, role, _, config = job
    return ea.job_key(qq, role, config)


def hit_dict(id, body, path=PATH):
    return {
        "id": id, "path": path, "title": "T", "heading_path": "H", "anchor": f"s{id}",
        "body": body, "url": f"https://x/{id}", "dense_rank": id, "lexical_rank": None,
        "score": 1.0,
    }  # fmt: skip


def test_dev_has_35_jobs_and_test_320():
    dev = ea.answer_jobs(questions(10, 10, 5, 5), ea.DEV_CONFIGS)
    assert len(dev) == 35
    test = ea.answer_jobs(questions(25, 25, 10, 10), ea.TEST_CONFIGS)
    assert len(test) == 320
    not_answer = [(qq, role) for qq, role, must, _ in dev if not must]
    assert len(not_answer) == 10  # 5 sin respuesta + 5 sin permiso con su rol
    assert all(qq.type == "unanswerable" or role == "employee" for qq, role in not_answer)
    assert len({key(j) for j in test}) == 320


def test_context_hit_looks_only_at_entered_blocks():
    bodies = [f"filler text number {i}" for i in range(8)]
    bodies[5] = "here is the needle sentence, in the sixth hit"
    entered = [{"path": PATH, "text": f"[{i + 1}] T › H\n{b}"} for i, b in enumerate(bodies[:4])]
    assert ea.context_hit(entered, q("d0", "direct")) == 0
    entered.append({"path": PATH, "text": f"[5] T › H\n{bodies[5]}"})
    assert ea.context_hit(entered, q("d0", "direct")) == 1
    assert ea.context_hit(entered, q("u0", "unanswerable", parts=[])) == 0


def test_context_hit_ignores_the_header_and_other_paths():
    question = q("d0", "direct", parts=[[Evidence(PATH, "sec", "Needle Title")]])
    assert ea.context_hit([{"path": PATH, "text": "[1] Needle Title › H\nbody"}], question) == 0
    other = [{"path": "handbook/other.md", "text": "[1] T › H\nthe needle sentence"}]
    assert ea.context_hit(other, q("d0", "direct")) == 0


def test_done_keys_ignores_a_cut_last_line(tmp_path):
    path = tmp_path / "answers.jsonl"
    path.write_text('{"key": "a"}\n{"key": "b"}\n{"key": "c", "te', encoding="utf-8")
    assert ea.done_keys(path) == {"a", "b"}
    # la línea cortada se quita para que la siguiente no se pegue a ella
    assert path.read_text(encoding="utf-8") == '{"key": "a"}\n{"key": "b"}\n'
    assert ea.done_keys(tmp_path / "missing.jsonl") == set()
    whole = tmp_path / "whole.jsonl"
    whole.write_bytes(b'{"key": "a"}')  # entera pero sin salto de línea
    assert ea.done_keys(whole) == {"a"} and whole.read_bytes() == b'{"key": "a"}\n'


def test_done_keys_refuses_a_broken_middle_line(tmp_path):
    path = tmp_path / "answers.jsonl"
    path.write_text('{"key": "a"}\n{"key\n{"key": "c"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="línea 2"):
        ea.done_keys(path)


def test_resume_skips_done_generations_and_complete_contexts(tmp_path):
    todo = ea.answer_jobs(questions(2, 0, 1, 0), ea.DEV_CONFIGS)
    contexts = {
        key(j): {
            "hits": [hit_dict(1, "the needle sentence")] if j[0].type != "unanswerable" else [],
            "subquestions": [j[0].question], "fallback": False, "search_s": 0.1,
        }
        for j in todo
    }  # fmt: skip
    assert ea.missing(todo, contexts) == []  # contextos completos: no hay turno de búsquedas
    answers = tmp_path / "answers.jsonl"
    answers.write_text(json.dumps({"key": key(todo[0])}) + "\n", encoding="utf-8")
    calls = []

    def generate(system, user):
        calls.append(user)
        return Generation("Yes [1] and [9].", "stop", 10, 3, 0.2)

    made, resumed = ea.generation_turn(todo, contexts, answers, generate)
    assert (made, resumed, len(calls)) == (2, 1, 1)  # la sin resultados no llama al modelo
    lines = [json.loads(x) for x in answers.read_text(encoding="utf-8").splitlines()]
    assert [x["key"] for x in lines] == [key(j) for j in todo]
    d1, u0 = lines[1], lines[2]
    assert (d1["text"], d1["raw"]) == ("Yes [1] and.", "Yes [1] and [9].")
    assert (d1["context_hit"], d1["citations"][0]["url"], d1["must_answer"]) == (
        1,
        "https://x/1",
        True,
    )
    assert d1["blocks"][0]["text"].startswith("[1] T › H\n")
    assert (d1["input_tokens"], d1["output_tokens"], d1["generation_s"]) == (10, 3, 0.2)
    assert (u0["text"], u0["context_hit"], u0["finish_reason"]) == (ans.REFUSAL, 0, "no_context")
    assert "no_context" in u0["flags"] and u0["must_answer"] is False
    assert ea.generation_turn(todo, contexts, answers, generate) == (0, 3)
    assert len(calls) == 1


def test_generation_turn_stops_on_a_leak(tmp_path):
    todo = ea.answer_jobs([q("d0", "direct")], ea.DEV_CONFIGS)
    secret = hit_dict(1, "x", path="handbook/finance/secret.md")
    contexts = {key(todo[0]): {"hits": [secret], "subquestions": [], "fallback": False,
                               "search_s": 0.0}}  # fmt: skip
    with pytest.raises(SystemExit) as exc:
        ea.generation_turn(todo, contexts, tmp_path / "a.jsonl", lambda s, u: None)
    assert exc.value.code == 2


def test_test_run_needs_all_four_configs():
    assert ea.run_spec("test", None) == (ea.TEST_CONFIGS, "test")
    assert ea.TEST_CONFIGS == ["C0", "C3", "C5", "C6"]
    assert ea.run_spec("dev", 1) == (ea.DEV_CONFIGS, "dev_r1")
    assert ea.run_spec("dev", 2, only=["dev-001"], tag="dry") == (ea.DEV_CONFIGS, "dry")
    for kwargs in (
        {"split": "test", "round": 1},  # el test no tiene rondas
        {"split": "test", "round": None, "only": ["test-001"], "tag": "dry"},  # ni subconjuntos
        {"split": "dev", "round": None},
        {"split": "dev", "round": 3},
        {"split": "dev", "round": 1, "only": ["dev-001"]},  # un subconjunto necesita tag propio
        {"split": "dev", "round": 1, "only": ["dev-001"], "tag": "dev_r1"},
        {"split": "dev", "round": 1, "tag": "dry"},  # tag propio solo con subconjunto
    ):
        with pytest.raises(ValueError):
            ea.run_spec(**kwargs)


def write_questions(path):
    path.write_text(json.dumps([{"id": "test-001", "parts": []}]), encoding="utf-8")
    return path


PARAMS = {"git_commit": "abc", "git_dirty": False, "answer_prompt_sha256": "p1", "seed": 1}


def test_test_run_refuses_without_answer_freeze(tmp_path):
    questions_path = write_questions(tmp_path / "questions_test.json")
    with pytest.raises(ValueError, match="congelad"):
        check_frozen(questions_path, tmp_path / ea.ANSWER_FREEZE_FILE.name, PARAMS)


def test_params_change_when_prompt_changes(monkeypatch):
    monkeypatch.setattr(ea, "run_params", lambda conns, configs: {"limit": 10})
    before = ea.answer_params({}, ea.TEST_CONFIGS)
    assert before["limit"] == ans.CONTEXT_LIMIT == 8
    assert (before["reasoning_effort"], before["max_tokens"], before["seed"]) == (
        "low",
        2048,
        20261217,
    )
    monkeypatch.setattr(ans, "ANSWER_PROMPT", ans.ANSWER_PROMPT + " Be brief.")
    after = ea.answer_params({}, ea.TEST_CONFIGS)
    assert before["answer_prompt_sha256"] != after["answer_prompt_sha256"]


def test_freeze_is_idempotent_when_params_match(tmp_path):
    questions_path = write_questions(tmp_path / "questions_test.json")
    freeze_path = tmp_path / "freeze_answers.json"
    sha = questions_digest(questions_path, PARAMS)
    assert ea.freeze_answers(questions_path, freeze_path, PARAMS) == (sha, True)
    written = freeze_path.read_text(encoding="utf-8")
    assert json.loads(written)["pooling"] is None
    check_frozen(questions_path, freeze_path, PARAMS)
    again = ea.freeze_answers(questions_path, freeze_path, PARAMS | {"git_commit": "def"})
    assert again == (sha, False)
    assert freeze_path.read_text(encoding="utf-8") == written  # no reescribe


def test_freeze_refuses_when_existing_differs(tmp_path):
    questions_path = write_questions(tmp_path / "questions_test.json")
    freeze_path = tmp_path / "freeze_answers.json"
    freeze_path.write_text(
        json.dumps(freeze_record(questions_path, PARAMS, None)), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="answer_prompt_sha256"):
        ea.freeze_answers(questions_path, freeze_path, PARAMS | {"answer_prompt_sha256": "p2"})


def test_resume_params_ignore_the_commit_but_not_the_prompt(tmp_path):
    path = tmp_path / "run_dry.json"
    ea.check_resume_params(path, PARAMS)  # primera vez: los guarda
    ea.check_resume_params(path, PARAMS | {"git_commit": "def", "git_dirty": True})
    with pytest.raises(ValueError, match="answer_prompt_sha256"):
        ea.check_resume_params(path, PARAMS | {"answer_prompt_sha256": "p2"})
