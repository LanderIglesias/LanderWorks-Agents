import sys
import threading

import pytest

from backend.agents.tech_debt_agent.fix import sandbox
from backend.agents.tech_debt_agent.fix.sandbox import SandboxError, docker_run_args, run_phase

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_args_agent(tmp_path):
    a = docker_run_args(
        "agent", "fix-1", tmp_path / "w", tmp_path / "o", tmp_path / "r.json", "img"
    )
    s = " ".join(a)
    for flag in (
        "--rm",
        "--cap-drop ALL",
        "--security-opt no-new-privileges",
        "--pids-limit 512",
        "--memory 2g",
        "--cpus 2",
        "--user cleanup",
        "--network tech-debt-agent",
        "--name fix-1",
    ):
        assert flag in s
    assert "ANTHROPIC_BASE_URL=http://keyproxy:8080" in a
    assert "ANTHROPIC_API_KEY=sandbox-dummy" in a
    assert "HTTPS_PROXY" not in s
    assert a[-2:] == ["img", "agent"]
    assert any(x.endswith(":/input/report.json:ro") for x in a)
    assert any(x.endswith(":/work") for x in a) and any(x.endswith(":/out") for x in a)


def test_args_install_sin_informe_y_con_proxy(tmp_path):
    a = docker_run_args("install", "fix-1", tmp_path / "w", tmp_path / "o", None, "img")
    s = " ".join(a)
    assert "--network tech-debt-install" in s
    assert (
        "HTTPS_PROXY=http://egress-proxy:8888" in a and "HTTP_PROXY=http://egress-proxy:8888" in a
    )
    assert "/input" not in s and "ANTHROPIC" not in s
    assert a[-2:] == ["img", "install"]


def test_args_install_con_informe_es_error(tmp_path):
    with pytest.raises(ValueError):
        docker_run_args("install", "n", tmp_path, tmp_path, tmp_path / "r.json", "img")


def test_args_agent_sin_informe_es_error(tmp_path):
    with pytest.raises(ValueError):
        docker_run_args("agent", "n", tmp_path, tmp_path, None, "img")


def test_args_sin_privilegios_ni_socket_ni_secretos(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_FIX_TOKEN", "ghp_REAL")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-REAL")
    s = " ".join(docker_run_args("agent", "n", tmp_path, tmp_path, tmp_path / "r", "img"))
    for bad in (
        "--privileged",
        "docker.sock",
        "--network host",
        "ghp_REAL",
        "sk-ant-REAL",
        "GITHUB",
    ):
        assert bad not in s


@pytest.fixture
def killed(monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox, "_POLL_S", 0.05)
    monkeypatch.setattr(sandbox, "_docker_kill", calls.append)
    return calls


def test_run_phase_devuelve_el_codigo(tmp_path, killed):
    code = run_phase(
        [sys.executable, "-c", "raise SystemExit(3)"], "n", 30, threading.Event(), tmp_path
    )
    assert code == 3 and killed == []


def test_run_phase_mata_al_cancelar(tmp_path, killed):
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    with pytest.raises(SandboxError) as e:
        run_phase(SLEEP, "n", 30, cancel, tmp_path)
    assert e.value.reason == "cancelled" and killed == ["n"]


def test_run_phase_mata_al_vencer(tmp_path, killed):
    with pytest.raises(SandboxError) as e:
        run_phase(SLEEP, "n", 0.5, threading.Event(), tmp_path)
    assert e.value.reason == "timeout" and killed == ["n"]


def test_run_phase_mata_si_work_crece(tmp_path, killed, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_WORK_BYTES", 10)
    (tmp_path / "big").write_bytes(b"x" * 100)
    with pytest.raises(SandboxError) as e:
        run_phase(SLEEP, "n", 30, threading.Event(), tmp_path)
    assert e.value.reason == "too_big" and killed == ["n"]


def test_docker_kill_lanza_docker_kill(monkeypatch):
    seen = []
    monkeypatch.setattr(sandbox.subprocess, "run", lambda args, **kw: seen.append(args))
    sandbox._docker_kill("n")
    assert seen == [["docker", "kill", "n"]]


def test_docker_no_disponible(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _: None)
    assert sandbox.docker_available() is False
    assert sandbox.image_available("img") is False


def test_install_no_monta_out(tmp_path):
    a = docker_run_args("install", "fix-1", tmp_path / "w", tmp_path / "o", None, "img")
    assert not any(x.endswith(":/out") for x in a)


def test_tamano_sin_dependencias(tmp_path):
    from backend.agents.tech_debt_agent.repo_fetcher import _dir_bytes

    (tmp_path / "a.py").write_bytes(b"x" * 10)
    for deps in ("node_modules/pkg", ".deps/py"):
        (tmp_path / deps).mkdir(parents=True)
        (tmp_path / deps / "big.bin").write_bytes(b"x" * 1000)
    assert _dir_bytes(tmp_path) == 2010
    assert _dir_bytes(tmp_path, skip=sandbox._DEPS_DIRS) == 10
