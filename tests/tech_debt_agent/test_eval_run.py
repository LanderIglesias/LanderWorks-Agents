"""Harness de la evaluación con run_analysis falso: sin escáneres, sin red, sin API key."""

import json

import pytest

from backend.agents.tech_debt_agent import engine
from backend.agents.tech_debt_agent.eval import report as report_mod
from backend.agents.tech_debt_agent.eval import run_eval


def fake_report():
    fams = [
        {
            "id": i,
            "name": f"f{i}",
            "status": "ok",
            "reason": None,
            "score": 100,
            "grade": "A",
            "findings": [],
        }
        for i in range(1, 9)
    ]
    return {"families": fams, "score": 90, "grade": "A", "head_sha": "abc"}


@pytest.fixture(autouse=True)
def clean_tree(monkeypatch):
    monkeypatch.setattr(run_eval, "_frozen_dirty", lambda: "")
    monkeypatch.setattr(run_eval, "_analyzer_dirty", lambda: "")


def test_escribe_un_archivo_por_run_y_meta(tmp_path, monkeypatch):
    monkeypatch.setattr(
        engine, "run_analysis", lambda meta, cancel, emit, llm_client=None: (fake_report(), 0.1)
    )
    out = run_eval.main(runs=2, out=tmp_path)
    files = sorted(p.name for p in out.glob("*-r*.json"))
    assert files == ["seed-py-r1.json", "seed-py-r2.json", "seed-ts-r1.json", "seed-ts-r2.json"]
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert (meta["runs"], meta["repos"], meta["analyses"]) == (2, 2, 4)
    assert len(meta["freeze_commit"]) == 40 and len(meta["analyzer_commit"]) == 40
    assert set(meta["seed_heads"]) == {"seed-py", "seed-ts"}
    r = json.loads((out / "seed-ts-r2.json").read_text(encoding="utf-8"))
    assert (r["repo"], r["run"], r["status"], r["cost_usd"], r["error"]) == (
        "seed-ts",
        2,
        "ok",
        0.1,
        None,
    )


def test_run_fallido_queda_registrado(tmp_path, monkeypatch):
    calls = []

    def fake(meta, cancel, emit, llm_client=None):
        calls.append(meta.repo)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return fake_report(), 0.1

    monkeypatch.setattr(engine, "run_analysis", fake)
    out = run_eval.main(runs=1, out=tmp_path)
    bad = json.loads((out / "seed-py-r1.json").read_text(encoding="utf-8"))
    assert bad["status"] == "error" and "boom" in bad["error"] and bad["report"] is None
    assert json.loads((out / "seed-ts-r1.json").read_text(encoding="utf-8"))["status"] == "ok"


def test_clona_desde_file_url(tmp_path, monkeypatch):
    seen = []

    def fake(meta, cancel, emit, llm_client=None):
        dest = tmp_path / f"clone-{len(seen)}"
        engine.clone_repo(meta, dest, cancel)
        seen.append((meta, dest))
        return fake_report(), 0.0

    monkeypatch.setattr(engine, "run_analysis", fake)
    run_eval.main(runs=1, out=tmp_path / "res")
    assert len(seen) == 2
    for meta, dest in seen:
        assert (meta.owner, meta.default_branch) == ("seed", "main")
        assert (dest / ".git").exists()  # clonado de verdad desde el seed local
    assert engine.clone_repo.__name__ == "clone_repo"  # restaurado al terminar


def test_rechaza_semillas_modificadas(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "_frozen_dirty", lambda: " M eval/seeds/history.json")
    monkeypatch.setattr(engine, "run_analysis", lambda *a, **k: pytest.fail("no debe ejecutar"))
    with pytest.raises(SystemExit, match="freeze"):
        run_eval.main(runs=1, out=tmp_path)
    assert not list(tmp_path.iterdir())


def test_corta_si_un_run_supera_el_limite_de_coste(tmp_path, monkeypatch):
    monkeypatch.setattr(
        engine, "run_analysis", lambda meta, cancel, emit, llm_client=None: (fake_report(), 0.6)
    )
    out = run_eval.main(runs=2, out=tmp_path)
    assert sorted(p.name for p in out.glob("*-r*.json")) == ["seed-py-r1.json"]
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["analyses"] == 1
    assert meta["stopped"]["not_run"] == ["seed-py-r2", "seed-ts-r1", "seed-ts-r2"]


def test_los_archivos_los_lee_report(tmp_path, monkeypatch):
    monkeypatch.setattr(
        engine, "run_analysis", lambda meta, cancel, emit, llm_client=None: (fake_report(), 0.1)
    )
    out = run_eval.main(runs=2, out=tmp_path)
    summary = json.loads(report_mod.main([str(out)]).read_text(encoding="utf-8"))
    assert summary["meta"]["analyses"] == 4 and summary["meta"]["runs"] == 2
    assert summary["meta"]["freeze_commit"] and summary["cost_usd"] == 0.4
    assert set(summary["repos"]) == {"seed-py", "seed-ts"}


def test_rechaza_analizador_modificado(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "_analyzer_dirty", lambda: " M engine.py")
    monkeypatch.setattr(engine, "run_analysis", lambda *a, **k: pytest.fail("no debe ejecutar"))
    with pytest.raises(SystemExit, match="analyzer") as exc:
        run_eval.main(runs=1, out=tmp_path)
    assert "freeze" not in str(exc.value)
    assert not list(tmp_path.iterdir())


def test_interrupcion_escribe_meta_y_relanza(tmp_path, monkeypatch):
    calls = []

    def fake(meta, cancel, emit, llm_client=None):
        calls.append(meta.repo)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return fake_report(), 0.1

    monkeypatch.setattr(engine, "run_analysis", fake)
    with pytest.raises(KeyboardInterrupt):
        run_eval.main(runs=2, out=tmp_path)
    out = next(tmp_path.iterdir())
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["interrupted"] is True and meta["analyses"] == 1
    assert meta["not_run"] == ["seed-py-r2", "seed-ts-r1", "seed-ts-r2"]
    assert (out / "seed-py-r1.json").exists()
    assert engine.clone_repo.__name__ == "clone_repo"
