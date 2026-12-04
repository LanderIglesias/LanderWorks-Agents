"""Resumen de la evaluación: de runs sintéticos al JSON con las cifras de la página.
Sin escáneres, sin red, sin API key."""

import json

import pytest

from backend.agents.tech_debt_agent.eval import report as report_mod
from backend.agents.tech_debt_agent.eval.report import summarize

META = {"freeze_commit": "frz", "analyzer_commit": "ana"}


def finding(family, file, ls, le, rule=None, title="t"):
    return {
        "family": family,
        "severity": "high",
        "file": file,
        "line_start": ls,
        "line_end": le,
        "title": title,
        "why": "",
        "fix": "",
        "source": "x",
        "rule": rule,
    }


def rep(findings=(), not_analyzed=(), score=80, grade="B"):
    fams = []
    for i in range(1, 9):
        na = i in not_analyzed
        fams.append(
            {
                "id": i,
                "name": f"f{i}",
                "status": "not_analyzed" if na else "ok",
                "reason": "boom" if na else None,
                "score": None if na else 100,
                "grade": None if na else "A",
                "findings": [] if na else [f for f in findings if f["family"] == i],
            }
        )
    return {"families": fams, "score": score, "grade": grade, "head_sha": "abc"}


def run(repo, n, report=None, status="ok", cost=0.1):
    if report is None and status == "ok":
        report = rep()
    return {"repo": repo, "run": n, "status": status, "report": report, "cost_usd": cost}


def planted(id_, repo, family, file, lines, detector="tool"):
    return {
        "id": id_,
        "repo": repo,
        "kind": "planted",
        "family": family,
        "file": file,
        "lines": lines,
        "detector": detector,
        "what": "w",
    }


def decoy(id_, repo, family, file, lines):
    return {
        "id": id_,
        "repo": repo,
        "kind": "decoy",
        "family": family,
        "file": file,
        "lines": lines,
        "what": "w",
    }


KEY = [
    planted("py-02-01", "seed-py", 2, "a.py", [10, 12]),
    planted("py-02-02", "seed-py", 2, "a.py", [20, 22]),
    decoy("py-02-d1", "seed-py", 2, "a.py", [30, 32]),
    planted("py-04-01", "seed-py", 4, "b.py", [5, 6], "llm"),
    planted("py-04-02", "seed-py", 4, "b.py", [15, 16], "llm"),
    planted("py-05-01", "seed-py", 5, "c.py", [1, 50], "tool"),
    planted("py-05-04", "seed-py", 5, "d.py", [1, 80], "llm"),
    decoy("py-05-d1", "seed-py", 5, "e.py", [1, 20]),
    planted("ts-02-01", "seed-ts", 2, "a.ts", [10, 12]),
]


def two_repos(py_report, ts_report=None, runs_per_repo=5):
    out = []
    for n in range(1, runs_per_repo + 1):
        out.append(run("seed-py", n, py_report(n) if callable(py_report) else py_report))
        out.append(run("seed-ts", n, ts_report if ts_report is not None else rep()))
    return out


def fam(summary, repo, key):
    return summary["repos"][repo][key]


def test_meta_runs_repos_analyses():
    s = summarize(two_repos(rep()), KEY, {}, META)
    assert s["meta"] == {
        "runs": 5,
        "repos": 2,
        "analyses": 10,
        "failed_runs": [],
        "freeze_commit": "frz",
        "analyzer_commit": "ana",
        "stopped": None,
        "interrupted": False,
    }


def test_meta_expone_stopped_e_interrupted():
    stopped = {"reason": "cost", "not_run": ["seed-ts-r5"]}
    s = summarize(two_repos(rep()), KEY, {}, {**META, "stopped": stopped, "interrupted": True})
    assert s["meta"]["stopped"] == stopped and s["meta"]["interrupted"] is True


def test_run_con_error_va_a_failed_runs_y_no_cuenta_en_ninguna_cifra():
    runs = two_repos(rep([finding(2, "a.py", 10, 12, "r")]))
    runs[0] = run("seed-py", 1, None, status="error")
    s = summarize(runs, KEY, {}, META)
    assert s["meta"]["analyses"] == 10
    assert s["meta"]["failed_runs"] == [{"repo": "seed-py", "run": 1}]
    f = fam(s, "seed-py", "2")
    assert f["ok_runs"] == 4
    assert [r["run"] for r in f["per_run"]] == [2, 3, 4, 5]
    assert len(s["scores"]) == 9


def test_cuentas_de_plantados_y_senuelos_por_repo_y_clave():
    s = summarize(two_repos(rep()), KEY, {}, META)
    assert fam(s, "seed-py", "2")["planted"] == 2
    assert fam(s, "seed-py", "2")["decoys"] == 1
    assert fam(s, "seed-ts", "2")["planted"] == 1
    assert fam(s, "seed-ts", "4")["planted"] == 0
    assert fam(s, "seed-py", "5-tool")["planted"] == 1
    assert fam(s, "seed-py", "5-llm")["planted"] == 1
    # los senuelos de la familia 5 no tienen detector: se cuentan en las dos claves
    assert fam(s, "seed-py", "5-tool")["decoys"] == 1
    assert fam(s, "seed-py", "5-llm")["decoys"] == 1


def test_familia_de_herramienta_estable():
    s = summarize(two_repos(rep([finding(2, "a.py", 10, 12, "r")])), KEY, {}, META)
    f = fam(s, "seed-py", "2")
    assert f["unstable"] is False
    assert f["detected"] == 1
    assert f["wrong_family"] == 0 and f["decoy_fp"] == 0
    assert [r["detected"] for r in f["per_run"]] == [1, 1, 1, 1, 1]


def test_familia_de_herramienta_inestable():
    def py(n):
        fs = [finding(2, "a.py", 10, 12, "r")]
        if n != 3:
            fs.append(finding(2, "a.py", 20, 22, "r"))
        return rep(fs)

    s = summarize(two_repos(py), KEY, {}, META)
    f = fam(s, "seed-py", "2")
    assert f["unstable"] is True
    assert f["detected"] is None
    assert [r["detected"] for r in f["per_run"]] == [2, 2, 1, 2, 2]


def test_mismo_numero_pero_distintos_ids_es_inestable():
    def py(n):
        return rep([finding(2, "a.py", *((10, 12) if n % 2 else (20, 22)), "r")])

    f = fam(summarize(two_repos(py), KEY, {}, META), "seed-py", "2")
    assert f["unstable"] is True
    assert f["detected"] is None
    assert "detected" in f["varied"]


def test_no_planificados_distintos_entre_runs_es_inestable():
    def py(n):
        return rep([finding(2, "a.py", 10, 12, "r"), finding(2, "z.py", n, n, "r")])

    f = fam(summarize(two_repos(py), KEY, {}, META), "seed-py", "2")
    assert f["unstable"] is True
    assert "unplanned" in f["varied"]


def test_ids_y_no_planificados_identicos_es_estable():
    rp = rep([finding(2, "a.py", 10, 12, "r"), finding(2, "z.py", 1, 1, "r")])
    f = fam(summarize(two_repos(rp), KEY, {}, META), "seed-py", "2")
    assert f["unstable"] is False
    assert f["varied"] == []


def test_llm_found_in_k_de_5():
    def py(n):
        fs = [finding(4, "b.py", 5, 6)]  # py-04-01 en las 5
        if n <= 2:
            fs.append(finding(4, "b.py", 15, 16))  # py-04-02 en 2
        return rep(fs)

    s = summarize(two_repos(py), KEY, {}, META)
    f = fam(s, "seed-py", "4")
    assert f["found_in"] == {"py-04-01": "5 of 5", "py-04-02": "2 of 5"}
    assert [r["detected"] for r in f["per_run"]] == [2, 2, 1, 1, 1]
    assert "unstable" not in f


def test_found_in_usa_de_denominador_las_ejecuciones_ok_de_esa_familia():
    def py(n):
        fs = [finding(4, "b.py", 5, 6)] if n in (1, 2) else []
        return rep(fs, not_analyzed=(4,) if n in (4, 5) else ())

    s = summarize(two_repos(py), KEY, {}, META)
    f = fam(s, "seed-py", "4")
    assert f["ok_runs"] == 3
    assert f["not_analyzed_runs"] == [4, 5]
    assert f["found_in"]["py-04-01"] == "2 of 3"
    assert f["found_in"]["py-04-02"] == "0 of 3"
    assert [r["run"] for r in f["per_run"]] == [1, 2, 3]
    # las demas familias de esas mismas ejecuciones siguen contando 5
    assert fam(s, "seed-py", "2")["ok_runs"] == 5


def test_familia_no_analizada_en_una_ejecucion_no_cuenta_como_cero_en_herramienta():
    def py(n):
        return rep(
            [finding(2, "a.py", 10, 12, "r")] if n != 5 else [], not_analyzed=(2,) if n == 5 else ()
        )

    f = fam(summarize(two_repos(py), KEY, {}, META), "seed-py", "2")
    assert f["ok_runs"] == 4 and f["not_analyzed_runs"] == [5]
    assert f["unstable"] is False and f["detected"] == 1


def test_familia_ausente_del_informe_se_trata_como_no_analizada():
    r = rep()
    r["families"] = [x for x in r["families"] if x["id"] != 4]
    f = fam(summarize(two_repos(r), KEY, {}, META), "seed-py", "4")
    assert f["ok_runs"] == 0 and f["not_analyzed_runs"] == [1, 2, 3, 4, 5]
    assert f["found_in"] == {"py-04-01": "0 of 0", "py-04-02": "0 of 0"}


def test_familia5_se_separa_por_rule_en_el_resumen():
    fs = [
        finding(5, "c.py", 1, 50, "CCN"),
        finding(5, "d.py", 1, 80, None),
        finding(5, "e.py", 1, 20, None),
    ]  # la ultima cae en un senuelo, es LLM
    s = summarize(two_repos(rep(fs)), KEY, {}, META)
    tool, llm = fam(s, "seed-py", "5-tool"), fam(s, "seed-py", "5-llm")
    assert tool["detected"] == 1 and tool["decoy_fp"] == 0
    assert llm["found_in"] == {"py-05-04": "5 of 5"}
    assert llm["per_run"][0]["decoy_fp"] == 1
    assert llm["decoy_fp_in"] == {"py-05-d1": "5 of 5"}
    assert "5" not in s["repos"]["seed-py"]


def test_otra_familia_y_senuelo_se_cuentan_aparte_de_detectados():
    fs = [finding(6, "a.py", 10, 12), finding(2, "a.py", 30, 31, "r")]
    s = summarize(two_repos(rep(fs)), KEY, {}, META)
    f2, f6 = fam(s, "seed-py", "2"), fam(s, "seed-py", "6")
    assert f2["detected"] == 0 and f2["decoy_fp"] == 1
    assert f6["wrong_family"] == 1 and f6["detected"] == 0
    assert f6["wrong_family_in"] == {"py-02-01": "5 of 5"}


def test_sin_etiquetar_se_cuenta_aparte():
    fs = [finding(6, "z.py", 3, 3), finding(6, "y.py", 4, 4, "r"), finding(6, "x.py", 5, 5, "r2")]
    runs = [run("seed-py", 1, rep(fs)), run("seed-ts", 1, rep())]
    grades = {
        "seed-py:1:z.py:3:llm": {"label": "real", "reason": "seed has it"},
        "seed-py:1:y.py:4:r": {"label": "false_positive", "reason": "tests dir"},
    }
    f = fam(summarize(runs, KEY, grades, META), "seed-py", "6")
    assert (f["unplanned_real"], f["unplanned_fp"], f["unlabelled"]) == (1, 1, 1)
    assert f["per_run"][0]["unlabelled"] == 1


def test_etiqueta_con_ruta_windows_o_sin_normalizar_encuentra_el_hallazgo():
    runs = [run("seed-py", 1, rep([finding(6, "app\\z.py", 3, None)])), run("seed-ts", 1, rep())]
    grades = {"seed-py:1:app\\z.py:3:llm": {"label": "real", "reason": "r"}}
    f = fam(summarize(runs, KEY, grades, META), "seed-py", "6")
    assert (f["unplanned_real"], f["unlabelled"]) == (1, 0)


def test_etiqueta_invalida_es_error_no_se_cuenta_en_silencio():
    runs = [run("seed-py", 1, rep([finding(6, "z.py", 3, 3)])), run("seed-ts", 1, rep())]
    with pytest.raises(ValueError, match="label"):
        summarize(runs, KEY, {"seed-py:1:z.py:3:llm": {"label": "maybe", "reason": "x"}}, META)


def test_etiquetas_que_no_casan_con_ningun_hallazgo_se_listan():
    runs = [run("seed-py", 1, rep()), run("seed-ts", 1, rep())]
    s = summarize(runs, KEY, {"seed-py:1:gone.py:3:llm": {"label": "real", "reason": "x"}}, META)
    assert s["stale_grades"] == ["seed-py:1:gone.py:3:llm"]


def test_scores_y_coste():
    runs = [
        run("seed-py", 1, rep(score=71, grade="C"), cost=0.1),
        run("seed-py", 2, None, status="error", cost=0.05),
        run("seed-ts", 1, rep(score=90, grade="A"), cost=0.12),
    ]
    s = summarize(runs, KEY, {}, META)
    assert s["scores"] == [
        {"repo": "seed-py", "run": 1, "score": 71, "grade": "C"},
        {"repo": "seed-ts", "run": 1, "score": 90, "grade": "A"},
    ]
    assert s["cost_usd"] == 0.27


def test_run_repetido_es_error():
    with pytest.raises(ValueError, match="duplicate"):
        summarize([run("seed-py", 1), run("seed-py", 1)], KEY, {}, META)


def test_el_resumen_es_json_serializable():
    json.dumps(summarize(two_repos(rep([finding(2, "a.py", 10, 12, "r")])), KEY, {}, META))


def test_cli_escribe_el_resumen_junto_a_la_carpeta(tmp_path, monkeypatch):
    res = tmp_path / "20260101T000000"
    res.mkdir()
    for repo in ("seed-py", "seed-ts"):
        for n in (1, 2):
            (res / f"{repo}-r{n}.json").write_text(
                json.dumps(
                    {"repo": repo, "run": n, "status": "ok", "report": rep(), "cost_usd": 0.1}
                )
            )
    (res / "meta.json").write_text(json.dumps(META))
    out = report_mod.main([str(res)], key=KEY)
    assert out == tmp_path / "20260101T000000.summary.json"
    data = json.loads(out.read_text())
    assert data["meta"]["analyses"] == 4 and data["meta"]["runs"] == 2


def test_cli_usa_el_archivo_de_etiquetas_si_existe(tmp_path):
    res = tmp_path / "ts"
    res.mkdir()
    for repo in ("seed-py", "seed-ts"):
        (res / f"{repo}-r1.json").write_text(
            json.dumps(
                {
                    "repo": repo,
                    "run": 1,
                    "status": "ok",
                    "cost_usd": 0.1,
                    "report": rep([finding(6, "z.py", 3, 3)] if repo == "seed-py" else []),
                }
            )
        )
    (res / "meta.json").write_text(json.dumps({**META, "runs": 1}))
    (tmp_path / "ts.grades.json").write_text(
        json.dumps({"seed-py:1:z.py:3:llm": {"label": "real", "reason": "r"}})
    )
    data = json.loads(report_mod.main([str(res)], key=KEY).read_text())
    assert data["repos"]["seed-py"]["6"]["unplanned_real"] == 1
    assert data["meta"]["freeze_commit"] == "frz"


def test_5_llm_excluye_runs_donde_fallo_la_familia_8_pero_5_tool_los_cuenta():
    def py(n):
        fs = [finding(5, "c.py", 1, 50, "CCN")]
        if n == 1:
            fs.append(finding(5, "d.py", 1, 80, None))
        return rep(fs, not_analyzed=(8,) if n == 2 else ())

    s = summarize(two_repos(py, runs_per_repo=2), KEY, {}, META)
    llm, tool = fam(s, "seed-py", "5-llm"), fam(s, "seed-py", "5-tool")
    assert llm["ok_runs"] == 1 and llm["not_analyzed_runs"] == [2]
    assert llm["found_in"] == {"py-05-04": "1 of 1"}
    assert [r["run"] for r in llm["per_run"]] == [1]
    assert tool["ok_runs"] == 2 and tool["not_analyzed_runs"] == []
