"""Redes del sandbox: qué alcanza cada fase. Levanta docker-compose.sandbox.yml; se salta sin Docker."""

import os
import secrets
import subprocess
from pathlib import Path

import pytest

from backend.agents.tech_debt_agent.fix.sandbox import NET, docker_available

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "docker-compose.sandbox.yml")]
CURL = "curlimages/curl@sha256:3fb7e13e5d179a845c97d78204f3f1064d1907037f26a3ebf91710571151fd93"
PROXY = "http://egress-proxy:8888"

pytestmark = pytest.mark.skipif(not docker_available(), reason="Docker no disponible")


@pytest.fixture(scope="module", autouse=True)
def stack():
    env = {**os.environ}
    env.setdefault("ANTHROPIC_API_KEY", "test-dummy")  # keyproxy no arranca sin ella
    env.setdefault("KEYPROXY_ADMIN_TOKEN", secrets.token_hex(16))
    was_up = bool(
        subprocess.run(
            [*COMPOSE, "ps", "-q"], capture_output=True, text=True, env=env
        ).stdout.strip()
    )
    # Con el stack ya levantado no se toca: `up` recrearía el keyproxy real del usuario con
    # la clave y el token de prueba (pasó en la Fase B: 403 en /reset tras cada commit).
    if not was_up:
        subprocess.run(
            [*COMPOSE, "up", "-d", "--build", "--wait"], check=True, env=env, timeout=600
        )
    yield
    if not was_up:  # no tirar un stack que el usuario ya tenía levantado
        subprocess.run([*COMPOSE, "down"], check=False, env=env, timeout=120)


def _curl(net: str, url: str, proxy: str | None = None) -> tuple[int, str, float]:
    """(código de salida de curl, código HTTP, segundos hasta conectar; 0.0 = nunca conectó)."""
    args = ["docker", "run", "--rm", "--network", net, CURL, "-sS", "-o", "/dev/null",
            "--connect-timeout", "5", "--max-time", "15", "-w", "%{http_code} %{time_connect}"]  # fmt: skip
    args += ["-x", proxy] if proxy else ["--noproxy", "*"]
    p = subprocess.run([*args, url], capture_output=True, text=True, timeout=60)
    code, t = (p.stdout.split() + ["000", "0"])[:2]
    return p.returncode, code, float(t)


def test_install_llega_a_pypi_y_no_a_otros():
    rc, code, _ = _curl(NET["install"], "https://pypi.org/simple/pip/", PROXY)
    assert (rc, code) == (0, "200")
    assert _curl(NET["install"], "https://files.pythonhosted.org/", PROXY)[0] == 0
    assert _curl(NET["install"], "https://example.com/", PROXY)[0] != 0
    assert _curl(NET["install"], "https://1.1.1.1/", PROXY)[0] != 0
    assert _curl(NET["install"], "https://1.1.1.1/")[2] == 0.0  # sin proxy no hay salida directa


def test_agent_solo_llega_a_keyproxy():
    rc, code, _ = _curl(NET["agent"], "http://keyproxy:8080/")
    assert (rc, code) == (0, "403")
    assert _curl(NET["agent"], "https://pypi.org/simple/pip/")[2] == 0.0
    assert (
        _curl(NET["agent"], "https://pypi.org/simple/pip/", PROXY)[0] != 0
    )  # egress-proxy no está en esta red
    assert _curl(NET["agent"], "https://1.1.1.1/")[2] == 0.0


@pytest.mark.parametrize("net", [NET["install"], NET["agent"]])
def test_no_llega_al_host(net):
    for port in (8000, 5432, 5434):
        assert _curl(net, f"http://host.docker.internal:{port}/")[2] == 0.0, port
