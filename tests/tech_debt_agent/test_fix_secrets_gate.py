import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from backend.agents.tech_debt_agent.fix.secrets_gate import leaks_in_commits, leaks_in_text
from backend.agents.tech_debt_agent.tools import ToolUnavailable

# Partido en dos para que el gitleaks del pre-commit de este repo no lo marque.
FAKE = "Zq8Rk2Lm5Np7Vx3T" + "y6Bw9Cd4Fg1Hj0Kp"
SECRET_LINE = f'api_key = "{FAKE}"\n'

needs_gitleaks = pytest.mark.skipif(
    shutil.which("gitleaks") is None, reason="gitleaks no instalado"
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def commit(repo: Path, rel: str, content: str) -> str:
    (repo / rel).write_text(content, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", f"edit {rel}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q")
    return r


@needs_gitleaks
def test_commit_con_secreto_se_detecta(repo):
    base = commit(repo, "a.py", "x = 1\n")
    commit(repo, "cfg.py", SECRET_LINE)
    assert leaks_in_commits(repo, base, threading.Event()) == [("cfg.py", "generic-api-key")]


@needs_gitleaks
def test_commit_limpio_no_da_nada(repo):
    base = commit(repo, "a.py", "x = 1\n")
    commit(repo, "a.py", "x = 2\n")
    assert leaks_in_commits(repo, base, threading.Event()) == []


@needs_gitleaks
def test_secreto_anterior_a_base_no_cuenta(repo):
    commit(repo, "a.py", "x = 1\n")
    base = commit(repo, "cfg.py", SECRET_LINE)
    commit(repo, "a.py", "x = 2\n")
    assert leaks_in_commits(repo, base, threading.Event()) == []


@needs_gitleaks
def test_sin_duplicados_entre_commits(repo):
    base = commit(repo, "a.py", "x = 1\n")
    commit(repo, "cfg.py", SECRET_LINE)
    commit(repo, "cfg.py", SECRET_LINE + SECRET_LINE)
    assert leaks_in_commits(repo, base, threading.Event()) == [("cfg.py", "generic-api-key")]


@needs_gitleaks
def test_config_del_repo_no_silencia(repo):
    base = commit(repo, ".gitleaksignore", "*\n")
    commit(repo, "cfg.py", SECRET_LINE.rstrip("\n") + "  # gitleaks:allow\n")
    assert leaks_in_commits(repo, base, threading.Event()) != []


@needs_gitleaks
def test_texto_con_secreto():
    hits = leaks_in_text(f"Arreglado {SECRET_LINE}", threading.Event())
    assert [rule for _f, rule in hits] == ["generic-api-key"]


@needs_gitleaks
def test_texto_limpio():
    assert leaks_in_text("Lote 1 · Basura · 3 hallazgos", threading.Event()) == []


def test_sin_gitleaks_falla_cerrado(repo, monkeypatch):
    # Sin escáner no hay push: la puerta lanza en vez de devolver [].
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(ToolUnavailable):
        leaks_in_commits(repo, "HEAD", threading.Event())
    with pytest.raises(ToolUnavailable):
        leaks_in_text("x", threading.Event())
