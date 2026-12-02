"""Endpoints /tech-debt/fix: config para la demo, guarda local y SSE con run_fix sustituido."""

import json
import threading
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.agents.tech_debt_agent import api
from backend.agents.tech_debt_agent.fix import api as fix_api
from backend.agents.tech_debt_agent.fix.config import FixConfig, FixError

URL = "https://github.com/ana/demo"
BASE = "http://127.0.0.1:8000"
CFG = FixConfig(
    token="ghp_" + "TOKEN",
    allowlist=frozenset({"ana/demo", "ana/otro"}),
    db_path=Path("unused.sqlite3"),
    keyproxy_token="adm",
)


class Host:
    """Estado del host simulado: Docker, imagen y keyproxy."""

    def __init__(self):
        self.docker = True
        self.image = True
        self.keyproxy_up = True
        self.keyproxy_token = "adm"  # el del compose

    def get(self, url, headers=None, timeout=None):
        if not self.keyproxy_up:
            raise httpx.ConnectError("refused")
        ok = url.endswith("/health") or (headers or {}).get("X-Admin-Token") == self.keyproxy_token
        return httpx.Response(200 if ok else 401, request=httpx.Request("GET", url))


@pytest.fixture
def host(monkeypatch):
    h = Host()
    monkeypatch.setattr(fix_api, "load_config", lambda: CFG)
    monkeypatch.setattr(fix_api.sandbox, "docker_available", lambda: h.docker)
    monkeypatch.setattr(fix_api.sandbox, "image_available", lambda image: h.image)
    monkeypatch.setattr(fix_api.httpx, "get", h.get)
    return h


@pytest.fixture
def client(host):
    api.limiter.reset()
    app = FastAPI()
    app.include_router(fix_api.fix_router)
    api.setup_rate_limiting(app)
    return TestClient(app, base_url=BASE, raise_server_exceptions=False)


def stream(client, **headers) -> list[dict]:
    r = client.post("/tech-debt/fix/stream", json={"github_url": URL}, headers=headers)
    assert r.status_code == 200, r.text
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


def fake_run_fix(monkeypatch, body):
    calls = []

    def run(cfg, url, cancel, emit, deps):
        calls.append(url)
        return body(cancel, emit)

    monkeypatch.setattr(fix_api, "run_fix", run)
    return calls


def test_desactivado_404(client, monkeypatch):
    monkeypatch.setattr(fix_api, "load_config", lambda: None)
    assert client.get("/tech-debt/fix/config").status_code == 404
    r = client.post("/tech-debt/fix/stream", json={"github_url": URL})
    assert r.status_code == 404


def test_config_activado(client):
    r = client.get("/tech-debt/fix/config")
    assert r.json() == {"enabled": True, "repos": ["ana/demo", "ana/otro"], "reason": None}


@pytest.mark.parametrize(
    "attr, value, expected",
    [
        ("docker", False, "Docker"),
        ("image", False, "imagen"),
        ("keyproxy_up", False, "keyproxy no responde"),
        ("keyproxy_token", "otro", "KEYPROXY_ADMIN_TOKEN"),
    ],
    ids=["sin_docker", "sin_imagen", "keyproxy_caido", "token_incorrecto"],
)
def test_config_desactivado_con_motivo(client, host, attr, value, expected):
    setattr(host, attr, value)
    body = client.get("/tech-debt/fix/config").json()
    assert body["enabled"] is False
    assert expected in body["reason"]


@pytest.mark.parametrize("path", ["/tech-debt/fix/config", "/tech-debt/fix/stream"])
@pytest.mark.parametrize(
    "headers",
    [{"host": "evil.com"}, {"host": "127.0.0.1:9999"}, {"origin": "http://evil.com"}],
    ids=["host_ajeno", "otro_puerto", "origin_ajeno"],
)
def test_peticion_no_local_403(client, monkeypatch, path, headers):
    calls = fake_run_fix(monkeypatch, lambda c, e: {})
    if path.endswith("stream"):
        r = client.post(path, json={"github_url": URL}, headers=headers)
    else:
        r = client.get(path, headers=headers)
    assert r.status_code == 403
    assert calls == []


def test_stream_emite_hasta_done(client, monkeypatch):
    def body(cancel, emit):
        emit({"step": "allowlist", "message": "x", "progress": 2})
        emit({"step": "agent", "message": "y", "progress": 30})
        return {"pr_url": "https://github.com/ana/demo/pull/7", "branch": "b", "summary": "ok"}

    calls = fake_run_fix(monkeypatch, body)
    events = stream(client, origin=BASE)
    assert calls == [URL]
    assert [e["step"] for e in events] == ["allowlist", "agent", "done"]
    done = events[-1]
    assert (done["pr_url"], done["branch"], done["summary"]) == (
        "https://github.com/ana/demo/pull/7",
        "b",
        "ok",
    )


def test_segunda_ejecucion_simultanea_503(client, monkeypatch):
    started, release = threading.Event(), threading.Event()

    def body(cancel, emit):
        started.set()
        release.wait(10)
        return {"pr_url": None, "branch": None, "summary": "primera"}

    fake_run_fix(monkeypatch, body)
    first: list = []
    t = threading.Thread(target=lambda: first.extend(stream(client)))
    t.start()
    assert started.wait(10)
    try:
        second = stream(client)
    finally:
        release.set()
        t.join(10)
    assert second == [
        {"step": "error", "status": 503, "message": "Ya hay una ejecución del modo PR en curso"}
    ]
    assert first[-1]["summary"] == "primera"
    assert stream(client)[-1]["step"] == "done"  # el semáforo se libera al acabar


def test_error_de_run_fix_sale_como_evento(client, monkeypatch):
    def body(cancel, emit):
        raise FixError(429, "Límite diario alcanzado")

    fake_run_fix(monkeypatch, body)
    assert stream(client) == [
        {"step": "error", "status": 429, "message": "Límite diario alcanzado"}
    ]


def test_excepcion_inesperada_no_filtra_detalles(client, monkeypatch):
    def body(cancel, emit):
        raise ValueError("ruta interna C:/secreto")

    fake_run_fix(monkeypatch, body)
    (event,) = stream(client)
    assert event["status"] == 500 and "secreto" not in event["message"]


def test_latido_durante_agent(client, monkeypatch):
    monkeypatch.setattr(fix_api, "HEARTBEAT_S", 0)

    def body(cancel, emit):
        emit({"step": "agent", "message": "Claude está arreglando los lotes", "progress": 30})
        threading.Event().wait(1.5)
        return {"pr_url": None, "branch": None, "summary": "fin"}

    fake_run_fix(monkeypatch, body)
    events = stream(client)
    beats = [e for e in events if e["message"] == "Claude sigue trabajando…"]
    assert beats and all(e["step"] == "agent" and e["progress"] == 30 for e in beats)
    assert events[-1]["step"] == "done"


def test_demo_incluye_boton_pr():
    app = FastAPI()
    app.include_router(api.router)
    html = TestClient(app).get("/tech-debt/demo").text
    assert "/tech-debt/fix/config" in html and "ABRIR PR" in html


def test_fallo_al_crear_el_hilo_libera_el_semaforo(client, monkeypatch):
    import types

    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("sin hilos")

    fake = types.SimpleNamespace(Thread=NoThread, Event=threading.Event)
    monkeypatch.setattr(fix_api, "threading", fake)
    client.post("/tech-debt/fix/stream", json={"github_url": URL})
    assert fix_api._SEM.acquire(blocking=False)
    fix_api._SEM.release()
