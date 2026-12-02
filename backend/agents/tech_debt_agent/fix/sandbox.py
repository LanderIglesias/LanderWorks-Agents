"""sandbox.py — argumentos de `docker run` y ejecución vigilada de cada fase del contenedor."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from ..repo_fetcher import _dir_bytes
from ..tools import Cancelled, ToolTimeout, ToolUnavailable, _base_env, _kill, run_tool

Phase = Literal["install", "agent"]

NET = {"install": "tech-debt-install", "agent": "tech-debt-agent"}
TIMEOUT_S = {"install": 300, "agent": 1200}
MAX_WORK_BYTES = 1 << 30
_DEPS_DIRS = frozenset({".deps", "node_modules"})  # dependencias instaladas: no son el repo
_POLL_S = 2.0
_KILL_TIMEOUT_S = 30

_PHASE_ENV = {
    "install": {
        "HTTPS_PROXY": "http://egress-proxy:8888",
        "HTTP_PROXY": "http://egress-proxy:8888",
    },
    "agent": {
        "ANTHROPIC_BASE_URL": "http://keyproxy:8080",
        "ANTHROPIC_API_KEY": "sandbox-dummy",  # Claude Code no arranca sin clave; la real la pone keyproxy
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    },
}


class SandboxError(Exception):
    def __init__(self, reason: Literal["timeout", "cancelled", "too_big"]):
        super().__init__(reason)
        self.reason = reason


def docker_run_args(
    phase: Phase, name: str, work: Path, out: Path, report: Path | None, image: str
) -> list[str]:
    if (phase == "agent") != (report is not None):
        raise ValueError("el informe es obligatorio en 'agent' y está prohibido en 'install'")
    args = [
        "docker", "run", "--rm", "--name", name,
        "--network", NET[phase],
        "--user", "cleanup",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", "512",
        "--memory", "2g",
        "--cpus", "2",
        "-v", f"{work.resolve()}:/work",
    ]  # fmt: skip
    if report is not None:  # /out solo en agent: en install corre código de las dependencias
        args += ["-v", f"{out.resolve()}:/out", "-v", f"{report.resolve()}:/input/report.json:ro"]
    for key, value in _PHASE_ENV[phase].items():
        args += ["-e", f"{key}={value}"]
    return [*args, image, phase]


def _docker_env() -> dict[str, str]:
    """Solo lo imprescindible para el CLI de docker: nunca GITHUB_FIX_TOKEN ni la clave de Anthropic."""
    return {k: v for k, v in os.environ.items() if k.upper().startswith("DOCKER_")}


def _docker_kill(name: str) -> None:
    try:
        subprocess.run(
            ["docker", "kill", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**_base_env(), **_docker_env()},
            timeout=_KILL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_phase(
    args: list[str], name: str, timeout_s: float, cancel: threading.Event, work: Path
) -> int:
    """Devuelve el código de salida. Cancelar, vencer o pasar de MAX_WORK_BYTES mata el contenedor."""
    proc = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**_base_env(), **_docker_env()},
    )
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            try:
                return proc.wait(timeout=_POLL_S)
            except subprocess.TimeoutExpired:
                pass
            if cancel.is_set():
                raise SandboxError("cancelled")
            if time.monotonic() >= deadline:
                raise SandboxError("timeout")
            if _dir_bytes(work, skip=_DEPS_DIRS) > MAX_WORK_BYTES:
                raise SandboxError("too_big")
    finally:
        if proc.poll() is None:
            _docker_kill(name)  # matar solo el CLI dejaría vivo el contenedor
            _kill(proc)


def _docker_ok(args: list[str], timeout: float) -> bool:
    try:
        run_tool(args, Path.cwd(), timeout, threading.Event(), env=_docker_env())
    except (ToolUnavailable, ToolTimeout, Cancelled, RuntimeError, OSError):
        return False
    return True


def docker_available() -> bool:
    return _docker_ok(["docker", "info"], 10)


def image_available(image: str) -> bool:
    return _docker_ok(["docker", "image", "inspect", image], 10)
