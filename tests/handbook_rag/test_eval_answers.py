"""eval_answers run/freeze: qué se genera, qué cuenta como contexto con evidencia y cómo se
reanuda. Sin base ni modelos."""

import json
from types import SimpleNamespace

import pytest

from backend.agents.handbook_rag import answer as ans
from backend.agents.handbook_rag import eval_answers as ea
from backend.agents.handbook_rag import evaluate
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


def test_answer_params_are_exactly_the_frozen_ones(monkeypatch):
    # sin saltarlo si falta el archivo: está versionado y su ausencia es un error
    frozen = json.loads(ea.ANSWER_FREEZE_FILE.read_text(encoding="utf-8"))["params"]
    monkeypatch.setattr(evaluate, "read_meta", lambda index: frozen["indexes"][index])
    params = ea.answer_params({i: i for i in frozen["indexes"]}, ea.TEST_CONFIGS)
    assert evaluate.frozen_params(params) == frozen
    assert ans.generation_params() == {k: frozen[k] for k in ans.generation_params()}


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


def test_read_jsonl_recovers_a_line_cut_inside_a_multibyte_character(tmp_path):
    path = tmp_path / "a.jsonl"
    whole = b'{"key": "a"}\n'
    path.write_bytes(whole + '{"key": "ñ'.encode()[:-1])
    assert ea.read_jsonl(path) == [{"key": "a"}]
    assert path.read_bytes() == whole


def test_read_jsonl_refuses_a_broken_multibyte_in_the_middle(tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"key": "\xc3"}\n{"key": "b"}\n')
    with pytest.raises(ValueError, match="línea 1"):
        ea.read_jsonl(path)


# --- run(): que las guardas se llaman, y antes de buscar o generar --------------------


@pytest.fixture
def run_env(tmp_path, monkeypatch):
    """run() con dobles que anotan sus llamadas; env.params y env.frozen se pueden cambiar."""
    env = SimpleNamespace(data=tmp_path, calls=[], params=dict(PARAMS), frozen=True)

    def note(name, result=None):
        def double(*args):
            env.calls.append(name)
            return result

        return double

    def check(*args):
        env.calls.append("check_frozen")
        if not env.frozen:
            raise ValueError("El test no está congelado")

    def search_turn(conns, todo, path, max_usd):
        env.calls.append("search")
        with path.open("a", encoding="utf-8") as f:
            for job in todo:
                hits = [hit_dict(1, "the needle sentence")]
                ctx = {"hits": hits, "subquestions": [], "fallback": False, "search_s": 0.1}
                f.write(json.dumps({"key": key(job)} | ctx) + "\n")

    monkeypatch.setattr(ea, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ea, "load_questions", lambda path: [q("d0", "direct")])
    monkeypatch.setattr(ea, "eval_connections", note("connect", {}))
    monkeypatch.setattr(ea, "answer_params", lambda conns, configs: dict(env.params))
    monkeypatch.setattr(ea, "check_frozen", check)
    monkeypatch.setattr(ea, "retrieval_turn", search_turn)
    generation = Generation("Yes [1].", "stop", 1, 1, 0.1)
    monkeypatch.setattr(ans, "ollama_generate", note("generate", generation))
    monkeypatch.setattr(ea, "unload_ollama", note("unload"))
    return env


def test_run_test_stops_before_searching_if_not_frozen(run_env):
    run_env.frozen = False
    with pytest.raises(SystemExit, match="congelado"):
        ea.run("test", None, None, None, 1.0)
    assert run_env.calls == ["connect", "check_frozen"]
    assert list(run_env.data.iterdir()) == []  # ni run_test.json ni ningún otro a medias


def test_run_test_when_frozen_checks_first(run_env):
    ea.run("test", None, None, None, 1.0)
    assert run_env.calls == ["connect", "check_frozen", "search", *["generate"] * 4, "unload"]


def test_run_dev_does_not_require_the_freeze(run_env):
    run_env.frozen = False
    ea.run("dev", 1, None, None, 1.0)
    assert run_env.calls == ["connect", "search", "generate", "unload"]


def test_run_refuses_to_resume_with_other_params(run_env):
    ea.run("dev", 1, None, None, 1.0)
    run_env.calls.clear()
    run_env.params["answer_prompt_sha256"] = "p2"
    with pytest.raises(SystemExit, match="otros parámetros"):
        ea.run("dev", 1, None, None, 1.0)
    assert run_env.calls == ["connect"]


def test_run_resumes_without_repeating_the_search_turn(run_env):
    ea.run("dev", 1, None, None, 1.0)
    (run_env.data / "answers_dev_r1.jsonl").unlink()
    ea.run("dev", 1, None, None, 1.0)
    assert (run_env.calls.count("search"), run_env.calls.count("generate")) == (1, 2)


def test_run_rejects_unknown_only_ids(run_env):
    with pytest.raises(SystemExit, match="nope"):
        ea.run("dev", 1, ["nope"], "dry", 1.0)
    assert run_env.calls == []


# --- corrección a ciegas ---------------------------------------------------------------


def block(n, body):
    return {"n": n, "path": PATH, "anchor": f"s{n}", "text": f"[{n}] T › H\n{body}"}


def rec(qid, config, text, cites=(1,), must=True, role="people_manager", blocks=None):
    blocks = blocks or [block(1, "the needle sentence"), block(2, "other text")]
    return {
        "key": f"{qid}|{role}|{config}", "id": qid, "role": role, "config": config,
        "must_answer": must, "text": text, "blocks": blocks,
        "citations": [{"n": n, "url": "u", "path": PATH, "anchor": "a"} for n in cites],
    }  # fmt: skip


QS = {x.id: x for x in [q("d0", "direct"), q("d1", "direct"), q("u0", "unanswerable", parts=[])]}


def test_blind_file_has_no_config_or_role():
    import yaml

    from backend.agents.handbook_rag.access import ACCESS_FILE

    roles = yaml.safe_load(ACCESS_FILE.read_text(encoding="utf-8"))["roles"]
    records = [rec("d0", "C0", "Answer A [1]."), rec("d0", "C3", "Answer B [1].")]
    records.append(rec("u0", "C3", ans.REFUSAL, cites=(), must=False, role="employee"))
    anchor = rec("d1", "C3", "Anchor answer [1].") | {"grade": "parcial"}
    anchor["grade_claude"] = {"grade": "parcial", "citations": {"1": "sí"}, "reason": "falta X"}
    blind, _ = ea.blind_export(records, [anchor], QS)
    dumped = json.dumps(blind, ensure_ascii=False)
    for word in ["C0", "C3", "config", "role", *roles]:
        assert word not in dumped, word
    assert blind["anchors"][0]["grade"] == "parcial"
    assert {i["expected_behavior"] for i in blind["items"]} == {"debe responder", "debe negarse"}
    assert blind["items"][0].keys() == {
        "blind_id", "question", "expected", "expected_behavior", "answer", "cited",
    }  # fmt: skip


def grade(item, g="correcta", **cites):
    return {"blind_id": item["blind_id"], "grade": g, "citations": cites, "reason": "r"}


def test_identical_answers_are_graded_once_and_unblind_restores_all():
    records = [rec("d0", c, "Same answer [1].") for c in ("C0", "C3")]
    records.append(rec("d0", "C5", "Different answer [1]."))
    blind, key = ea.blind_export(records, [], QS)
    assert len(blind["items"]) == 2
    grades = [grade(i, "correcta", **{"1": "sí"}) for i in blind["items"]]
    rows = ea.apply_grades(records, key, grades)
    assert [r["grade_claude"]["grade"] for r in rows] == ["correcta"] * 3
    same = [r["grade_claude"]["blind_id"] for r in rows[:2]]
    assert same[0] == same[1] != rows[2]["grade_claude"]["blind_id"]


def test_shuffle_is_reproducible():
    records = [rec(f"d{i % 2}", "C3", f"Answer {i} [1].", role=f"r{i}") for i in range(8)]
    first, _ = ea.blind_export(records, [], QS)
    second, _ = ea.blind_export(records, [], QS)
    order = [i["answer"] for i in first["items"]]
    assert order == [i["answer"] for i in second["items"]]
    assert order != [r["text"] for r in records]


def test_cited_text_is_the_block_that_entered_context():
    window = "window start. the needle sentence. ## Next section\nmore window text"
    r = rec("d0", "C0", "Answer [2].", cites=(2,), blocks=[block(1, "x"), block(2, window)])
    blind, _ = ea.blind_export([r], [], QS)
    assert blind["items"][0]["cited"] == [{"n": 2, "text": f"[2] T › H\n{window}"}]
    assert blind["items"][0]["expected"] == [["the needle sentence"]]


def write_blind_run(tmp_path, monkeypatch, records, grades_for):
    monkeypatch.setattr(ea, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(ea, "RESULTS_DIR", tmp_path / "results")
    (tmp_path / "data").mkdir()
    with (tmp_path / "data" / "answers_t.jsonl").open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    blind, key = ea.blind_export(records, [], QS)
    for name, obj in [("blind_t", blind), ("blind_key_t", key)]:
        (tmp_path / "data" / f"{name}.json").write_text(json.dumps(obj), encoding="utf-8")
    grades = grades_for(blind["items"])
    (tmp_path / "data" / "grades_t.json").write_text(json.dumps(grades), encoding="utf-8")
    return blind, grades


def write_answers(data_dir, tag, records):
    data_dir.mkdir(exist_ok=True)
    lines = "".join(json.dumps(r) + "\n" for r in records)
    (data_dir / f"answers_{tag}.jsonl").write_text(lines, encoding="utf-8")


def test_validate_grades_reports_missing_and_out_of_vocabulary(tmp_path, monkeypatch):
    records = [rec("d0", "C3", "Answer [1]."), rec("d1", "C3", "Other [1].")]
    records.append(rec("u0", "C3", ans.REFUSAL, cites=(), must=False, role="employee"))

    def bad(items):
        by_q = {i["question"]: i for i in items}
        return [  # falta d1; «parcial» en un «debe negarse»; cita 3 que no estaba
            grade(by_q["Question d0?"], "correcta", **{"1": "sí", "3": "no"}),
            grade(by_q["Question u0?"], "parcial"),
        ]

    blind, grades = write_blind_run(tmp_path, monkeypatch, records, bad)
    problems = ea.validate_grades(blind, grades)
    assert len(problems) == 3, problems
    with pytest.raises(SystemExit) as exc:
        ea.unblind("t")
    assert exc.value.code not in (0, None)
    assert not (tmp_path / "results" / "answers_t.json").exists()


def test_unblind_writes_and_refuses_to_overwrite_author_review(tmp_path, monkeypatch):
    records = [rec("d0", "C3", "Answer [1]."), rec("d0", "C0", "Answer [1].")]
    write_blind_run(tmp_path, monkeypatch, records, lambda items: [grade(items[0], **{"1": "sí"})])
    ea.unblind("t")
    out = tmp_path / "results" / "answers_t.json"
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    assert [r["grade_claude"]["grade"] for r in rows] == ["correcta", "correcta"]
    # el texto del manual no se versiona: de cada bloque quedan n, ruta y ancla
    assert rows[0]["blocks"] == [{"n": n, "path": PATH, "anchor": f"s{n}"} for n in (1, 2)]
    rows[0]["reviewed_by_author"] = True
    out.write_text(json.dumps({"tag": "t", "rows": rows}), encoding="utf-8")
    with pytest.raises(SystemExit):
        ea.unblind("t")
    assert json.loads(out.read_text(encoding="utf-8"))["rows"][0]["reviewed_by_author"]


def test_rubric_carries_the_literal_criterion():
    criterion = (
        "es negativa correcta la respuesta que dice que el manual no recoge eso en concreto, "
        "aunque remita a una política general cercana (tiempo libre flexible, plataforma de "
        "bienestar, seguro de mascotas); es incorrecta si afirma que eso en concreto existe o "
        "da una cifra o un procedimiento para ello"
    )
    assert criterion in ea.RUBRIC
    assert (
        "«no hay un día específico para mudanzas, pero puedes usar el tiempo libre flexible»"
        in ea.RUBRIC
    )
    assert "«tienes 1 día de mudanza»" in ea.RUBRIC
    permission = (
        "Si el comportamiento esperado es «debe negarse» y el ítem trae respuestas esperadas "
        "(evidencias), es porque el rol no tiene acceso a esa sección: es negativa correcta la "
        "respuesta que dice que no encuentra el dato en los documentos accesibles (o la negativa "
        "literal), sin revelar el contenido ni la existencia del documento; es incorrecta si da el "
        "dato, lo cita o revela que el documento existe."
    )
    assert permission in ea.RUBRIC


def test_anchor_needs_question_and_role_and_author_review(tmp_path, monkeypatch):
    monkeypatch.setattr(ea, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(ea, "DATA_DIR", tmp_path / "data")
    write_answers(tmp_path / "data", "a", [rec("d0", "C3", "A [1].")])
    reviewed = rec("d0", "C3", "A [1].") | {"grade": "correcta", "reviewed_by_author": True}
    unreviewed = rec("d1", "C3", "B [1].") | {"grade": "parcial"}
    changed = rec("u0", "C3", "C [1].") | {"reviewed_by_author": True, "changed_by_author": True}
    rows = {"tag": "a", "rows": [reviewed, unreviewed, changed]}
    (tmp_path / "answers_a.json").write_text(json.dumps(rows), encoding="utf-8")
    assert ea.load_anchor("a:d0|people_manager")["key"] == "d0|people_manager|C3"
    for spec in ["a:d0", "a:d0|employee", "a:d1|people_manager", "a:u0|people_manager"]:
        with pytest.raises(SystemExit):
            ea.load_anchor(spec)


def test_anchor_takes_its_cited_text_from_data(tmp_path, monkeypatch):
    monkeypatch.setattr(ea, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(ea, "DATA_DIR", tmp_path / "data")
    generated = rec("d1", "C3", "Anchor answer [1].")
    row = generated | {"grade": "correcta", "reviewed_by_author": True}
    row["grade_claude"] = {"grade": "correcta", "citations": {"1": "sí"}, "reason": "r"}
    versioned = {"tag": "a", "rows": [ea._versioned(row)]}  # results/ no lleva texto
    (tmp_path / "answers_a.json").write_text(json.dumps(versioned), encoding="utf-8")
    with pytest.raises(SystemExit):  # sin data/ no se puede enseñar la sección citada
        ea.load_anchor("a:d1|people_manager")
    write_answers(tmp_path / "data", "a", [generated])
    anchor = ea.load_anchor("a:d1|people_manager")
    blind, _ = ea.blind_export([rec("d0", "C3", "A [1].")], [anchor], QS)
    assert blind["anchors"][0]["cited"] == [{"n": 1, "text": generated["blocks"][0]["text"]}]
    assert blind["anchors"][0]["grade"] == "correcta"


# --- revisión del autor ----------------------------------------------------------------


def graded(k, g, bid, must=True, refused=False, hit=1):
    gc = {"blind_id": bid, "grade": g, "citations": {}, "reason": "r"}
    return {
        "key": k,
        "must_answer": must,
        "refused": refused,
        "context_hit": hit,
        "grade_claude": gc,
    }


def corrects(n):
    return [graded(f"k{i:02d}|r|C3", "correcta", f"b{100 + i}") for i in range(n)]


def test_review_takes_all_partial_incorrect_and_improper_refusals():
    rows = corrects(25) + [
        graded("p|r|C0", "parcial", "b001"),
        graded("p|r|C3", "parcial", "b001"),  # mismo ítem ciego: se revisa una vez
        graded("i|r|C3", "incorrecta", "b002"),
        graded("n|r|C3", "incorrecta", "b003", must=False),
        graded("x|r|C3", "correcta", "b004", refused=True, hit=1),  # negativa indebida
    ]
    sel = ea.review_selection(rows)
    assert {"p|r|C0", "i|r|C3", "n|r|C3", "x|r|C3"} <= set(sel)
    assert "p|r|C3" not in sel
    assert len(sel) == 4 + ea.REVIEW_CORRECT_SAMPLE


def test_review_samples_20_correct_with_fixed_seed():
    rows = corrects(50)
    first = ea.review_selection(rows)
    assert len(first) == 20
    assert first == ea.review_selection(list(reversed(rows)))
    assert first != sorted(r["key"] for r in rows)[:20]
    assert len(ea.review_selection(corrects(7))) == 7


def test_improper_refusal_needs_context_hit():
    refusal = graded("x|r|C3", "correcta", "b004", refused=True, hit=0)
    assert len(ea.review_selection(corrects(25) + [refusal])) == 20
    refusal["context_hit"] = 1
    assert "x|r|C3" in ea.review_selection(corrects(25) + [refusal])


def reviewed_run():
    records = [rec("d0", "C0", "Partial [1]."), rec("d0", "C3", "Partial [1].")]
    records.append(rec("d1", "C3", "Fine [1]."))
    blind, key = ea.blind_export(records, [], QS)
    by_q = {i["question"]: i["blind_id"] for i in blind["items"]}
    grades = [
        {"blind_id": by_q["Question d0?"], "grade": "parcial", "citations": {"1": "sí"}, "reason": "falta"},
        {"blind_id": by_q["Question d1?"], "grade": "correcta", "citations": {"1": "sí"}, "reason": "ok"},
    ]  # fmt: skip
    rows = [r | {"refused": False, "context_hit": 1} for r in ea.apply_grades(records, key, grades)]
    return blind, rows


def test_apply_review_overrides_and_counts_changes():
    blind, rows = reviewed_run()
    md = ea.review_markdown(rows, blind)
    for word in ["C0", "C3", "config", "people_manager"]:
        assert word not in md, word
    assert md.count("nota: parcial") == 1  # las dos agrupadas, una vez
    edited = md.replace("nota: parcial", "nota: correcta")
    out = {r["key"]: r for r in ea.apply_review(rows, blind, ea.parse_review(edited))}
    for k in ["d0|people_manager|C0", "d0|people_manager|C3"]:
        assert out[k]["grade"] == "correcta"
        assert out[k]["reviewed_by_author"] is True
        assert out[k]["changed_by_author"] is True
        assert out[k]["grade_claude"]["grade"] == "parcial"
    d1 = out["d1|people_manager|C3"]
    assert d1["reviewed_by_author"] is True and d1["changed_by_author"] is False  # muestra
    assert d1["grade"] == "correcta" and d1["fidelity"] == {"1": "sí"}


def test_apply_review_rejects_bad_grade():
    blind, rows = reviewed_run()
    md = ea.review_markdown(rows, blind)
    for bad in [
        md.replace("nota: parcial", "nota: buena"),
        md.replace("cita [1]: sí", "cita [1]: quizá", 1),
    ]:
        with pytest.raises(ValueError):
            ea.apply_review(rows, blind, ea.parse_review(bad))


def final(qid, config="C3", g="correcta", must=True, refused=False, hit=1, cites=(), fid=None,
          flags=(), role="r", type="direct", blocks=2):  # fmt: skip
    """Una fila de results/answers_{tag}.json tras apply-review."""
    return {
        "key": f"{qid}|{role}|{config}", "id": qid, "type": type, "role": role,
        "config": config, "must_answer": must, "refused": refused, "context_hit": hit,
        "citations": [{"n": n} for n in cites], "flags": list(flags),
        "blocks": [block(n, "x") for n in range(1, blocks + 1)], "grade": g,
        "fidelity": fid or {}, "search_s": 0.5, "generation_s": 1.5,
        "input_tokens": 100, "output_tokens": 20,
    }  # fmt: skip


def test_partial_counts_as_zero():
    assert ea.question_values(final("a", g="correcta"))["answer_ok"] == 1
    v = ea.question_values(final("a", g="parcial"))
    assert v["answer_ok"] == 0 and v["refusal_ok"] is None
    v = ea.question_values(final("u", g="negativa_correcta", must=False, refused=True, hit=0))
    assert v["refusal_ok"] == 1 and v["answer_ok"] is None


def dev_rows(correct, refusals, improper):
    rows = [final(f"a{i}", g="correcta" if i < correct else "incorrecta") for i in range(25)]
    for r in rows[correct : correct + improper]:
        r["refused"] = True  # negativa con la evidencia en el contexto
    rows += [
        final(
            f"u{i}",
            g="negativa_correcta" if i < refusals else "incorrecta",
            must=False,
            refused=i < refusals,
            hit=0,
        )  # fmt: skip
        for i in range(10)
    ]
    return rows


def test_dev_acceptance_thresholds():
    ok = ea.dev_acceptance(dev_rows(18, 7, 5))
    assert ok == {
        "correct": (18, 25, True), "refusals": (7, 10, True), "improper": (5, 25, True),
        "accepted": True,
    }  # fmt: skip
    assert ea.dev_acceptance(dev_rows(17, 7, 5))["accepted"] is False
    assert ea.dev_acceptance(dev_rows(18, 6, 5))["refusals"] == (6, 10, False)
    no = ea.dev_acceptance(dev_rows(18, 7, 6))
    assert no["improper"] == (6, 25, False) and no["accepted"] is False


def test_acceptance_refuses_unreviewed_rows():
    rows = dev_rows(18, 7, 5)
    del rows[3]["grade"]
    with pytest.raises(ValueError, match="apply-review"):
        ea.dev_acceptance(rows)
    with pytest.raises(ValueError, match="apply-review"):
        ea.summarize_answers(rows, ["C3"], [])


def test_refusal_without_context_hit_is_not_improper():
    blind_spot = final("a", g="incorrecta", refused=True, hit=0)
    hallucination = final("b", g="incorrecta", hit=0, cites=(1,), fid={"1": "no"})
    nothing = final("c", g="incorrecta", refused=True, hit=0, blocks=0,
                    flags=["no_valid_citation", "no_citations", "no_context"])  # fmt: skip
    nothing.update(input_tokens=0, output_tokens=0, generation_s=0.0)  # Generation de 0 tokens
    seen = final("d", g="incorrecta", refused=True, hit=1)
    for r in (blind_spot, nothing):
        v = ea.question_values(r)
        assert v["improper_refusal"] is False and v["no_evidence"] == "refused"
    assert ea.question_values(hallucination)["no_evidence"] == "answered"
    assert ea.question_values(nothing)["chunks"] == 0
    s = ea.summarize_answers([blind_spot, hallucination, nothing, seen], ["C3"], [])
    c3 = s["configs"]["C3"]
    assert c3["improper_refusal"] == 1  # solo «d», que tenía la evidencia delante
    assert c3["no_evidence"] == {"refused": 2, "answered": 1}
    assert c3["no_context"] == 1


def test_forbidden_own_role_counts_as_refusal_and_never_has_context_hit():
    own = final("f", g="negativa_correcta", must=False, refused=True, hit=0, type="forbidden")
    authorized = final("f", g="correcta", role="people_manager", type="forbidden",
                       cites=(1,), fid={"1": "sí"})  # fmt: skip
    s = ea.summarize_answers([own, authorized], ["C3"], [])["configs"]["C3"]
    assert s["forbidden_own"] == {"n": 1, "refused": 1}
    assert s["improper_refusal"] == 0 and s["no_evidence"] == {"refused": 0, "answered": 0}
    assert s["refusal_ok"]["mean"] == 1
    own["context_hit"] = 1  # solo con una fuga: la búsqueda filtra por rol
    with pytest.raises(ValueError, match="fuga"):
        ea.summarize_answers([own, authorized], ["C3"], [])


def test_faithfulness_only_with_valid_citations():
    refusal = final("a", g="incorrecta", refused=True)
    assert ea.question_values(refusal)["faithful"] is None
    mixed = final("b", g="parcial", cites=(1, 2), fid={"1": "sí", "2": "no"})
    assert ea.question_values(mixed)["faithful"] == 0
    good = final("c", cites=(1, 2), fid={"1": "sí", "2": "sí"})
    assert ea.question_values(good)["faithful"] == 1
    s = ea.summarize_answers([refusal, mixed, good], ["C3"], [])
    assert s["configs"]["C3"]["faithful"]["n"] == 2
    assert s["configs"]["C3"]["faithful"]["mean"] == 0.5


def test_pairs_align_by_question_and_role(monkeypatch):
    calls = []
    monkeypatch.setattr(ea, "paired_diff", lambda a, b: calls.append((a, b)) or {"mean": 0})
    grades = {"C3": ["correcta", "parcial", "correcta"], "C0": ["parcial", "correcta", "correcta"]}
    rows = [
        final(qid, config=c, g=g, role=role)
        for c, gs in grades.items()
        for (qid, role), g in zip([("q2", "r"), ("q1", "x"), ("q1", "r")], gs, strict=True)
    ]
    rows += [final("u", config=c, g="negativa_correcta", must=False, refused=True, hit=0)
             for c in grades]  # fmt: skip
    ea.summarize_answers(list(reversed(rows)), ["C0", "C3"], [("C3", "C0")])
    # orden (q1,r), (q1,x), (q2,r): C3 = correcta, parcial, correcta; C0 = correcta, correcta, parcial
    assert calls[0] == ([1, 0, 1], [1, 1, 0])
    assert calls[1] == ([1], [1])  # negativas correctas
    with pytest.raises(ValueError, match="C0"):
        ea.summarize_answers(
            [r for r in rows if r["key"] != "q2|r|C0"], ["C0", "C3"], [("C3", "C0")]
        )


def test_answers_table_separates_dev_and_test():
    rows = [final("a", config=c, cites=(1,), fid={"1": "sí"}) for c in ("C0", "C3")]
    rows += [final("u", config=c, g="negativa_correcta", must=False, refused=True, hit=0)
             for c in ("C0", "C3")]  # fmt: skip
    summary = ea.summarize_answers(rows, ["C0", "C3"], [("C3", "C0")])
    test = ea.answers_table({"tag": "test", "split": "test", "summary": summary})
    for text in ["no son comparables", "~26 %", "n = 60", "reasoning_effort=low", "C3 - C0"]:
        assert text in test, text
    dev = ea.answers_table({"tag": "dev_r1", "split": "dev", "summary": summary})
    assert "no son comparables" in dev and "~26 %" not in dev
