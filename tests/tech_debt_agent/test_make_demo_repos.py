import shutil
import subprocess
import sys
import threading

import pytest

from backend.agents.tech_debt_agent.repo_fetcher import list_source_files
from backend.agents.tech_debt_agent.scanners import (
    complexity,
    ghost_tests,
    python_lint,
    sast,
    secrets,
)
from tools import make_demo_repos as demo

TOOLS = ("gitleaks", "semgrep", "ruff", "lizard")


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    """El script usa la identidad git del usuario; el runner de la CI no tiene ninguna."""
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@t")


# (regla, archivo) que cada repo de ejemplo tiene que disparar
EXPECTED = {
    demo.PY_REPO: {
        ("generic-api-key", "app/config.py"),
        ("debug-true", "app/config.py"),
        ("sql-param-por-string", "app/db.py"),
        ("print-suelto", "app/db.py"),
        ("except-pass-tragado", "app/db.py"),
        ("error-expuesto-en-respuesta", "app/api.py"),
        ("complexity-ccn", "app/pricing.py"),
        ("ghost-none", "tests/test_app.py"),
        ("ghost-trivial", "tests/test_app.py"),
    },
    demo.JS_REPO: {
        ("generic-api-key", "src/config.js"),
        ("console-log", "src/cart.js"),
        ("catch-vacio", "src/cart.js"),
        ("debugger-olvidado", "src/handlers.js"),
        ("express-error-expuesto", "src/handlers.js"),
        ("ghost-js", "test/cart.test.js"),
    },
}


def _rules(root):
    files = list_source_files(root)
    found = set()
    for scan in (
        secrets.scan_secrets,
        sast.scan_sast,
        python_lint.scan_python_lint,
        complexity.scan_complexity,
        ghost_tests.scan_ghost_tests,
    ):
        for result in scan(root, files, threading.Event()):
            found |= {(f.rule, f.file) for f in result.findings}
    return found


def test_genera_dos_repos_con_un_commit_y_arbol_limpio(tmp_path):
    paths = demo.generate(tmp_path / "out")
    assert set(paths) == {demo.PY_REPO, demo.JS_REPO}
    for root in paths.values():
        git = ["git", "-C", str(root)]
        status = subprocess.run([*git, "status", "--porcelain"], capture_output=True, text=True)
        assert status.stdout == ""
        log = subprocess.run([*git, "log", "--oneline"], capture_output=True, text=True).stdout
        assert len(log.splitlines()) == 1


def test_no_escribe_en_una_carpeta_con_contenido(tmp_path):
    (tmp_path / "algo.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        demo.generate(tmp_path)


@pytest.mark.skipif(
    any(shutil.which(t) is None for t in TOOLS), reason="faltan escáneres de la fase 1"
)
def test_los_escaneres_encuentran_toda_la_deuda_sembrada(tmp_path):
    paths = demo.generate(tmp_path / "out")
    for name, root in paths.items():
        missing = EXPECTED[name] - _rules(root)
        assert not missing, (name, missing)


def test_la_suite_python_del_repo_de_ejemplo_pasa(tmp_path):
    root = demo.generate(tmp_path / "out")[demo.PY_REPO]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout[-2000:]


@pytest.mark.skipif(shutil.which("node") is None, reason="node no instalado")
def test_la_suite_js_del_repo_de_ejemplo_pasa(tmp_path):
    root = demo.generate(tmp_path / "out")[demo.JS_REPO]
    done = subprocess.run(["node", "--test"], cwd=root, capture_output=True, text=True)
    assert done.returncode == 0, done.stdout[-2000:]


def test_sin_push_no_llama_a_gh(tmp_path, monkeypatch):
    calls = []
    real_run = demo.run

    def spy(args, *a, **kw):
        calls.append(args[0])
        return real_run(args, *a, **kw)

    monkeypatch.setattr(demo, "run", spy)
    monkeypatch.setattr(demo, "repo_exists", lambda _full: pytest.fail("no debe consultar gh"))
    monkeypatch.setattr(sys, "argv", ["make_demo_repos.py", "--out", str(tmp_path / "out")])
    demo.main()
    assert "gh" not in calls


def test_push_protege_main_y_no_toca_repos_existentes(tmp_path, monkeypatch):
    paths = demo.generate(tmp_path / "out")
    calls = []
    monkeypatch.setattr(demo, "run", lambda args, *a, **kw: calls.append((args, kw)) or "")
    monkeypatch.setattr(demo, "repo_exists", lambda full: full.endswith(demo.JS_REPO))
    demo.push(paths, "someone")
    commands = [args for args, _ in calls]
    assert any(
        a[:3] == ["gh", "repo", "create"] and a[3] == f"someone/{demo.PY_REPO}" for a in commands
    )
    assert not any(f"someone/{demo.JS_REPO}" in " ".join(a) for a in commands)
    [(_, kw)] = [(a, kw) for a, kw in calls if "protection" in " ".join(a)]
    assert '"enforce_admins": true' in kw["stdin"]
    assert '"required_approving_review_count": 0' in kw["stdin"]
