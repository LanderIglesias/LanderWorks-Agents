import json

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from backend.agents.tech_debt_agent.sandbox.keyproxy.app import create_app

ADMIN = "admin-token-de-prueba"
ENV = {
    "ANTHROPIC_API_KEY": "sk-real",
    "KEYPROXY_ADMIN_TOKEN": ADMIN,
    "KEYPROXY_UPSTREAM": "http://upstream",
    "KEYPROXY_PRICE_INPUT": "3",
    "KEYPROXY_PRICE_OUTPUT": "15",
    "KEYPROXY_PRICE_CACHE_WRITE": "3.75",
    "KEYPROXY_PRICE_CACHE_READ": "0.3",
    "KEYPROXY_MODELS": "claude-sonnet-5-5,claude-haiku-5-5",
}


BODY = b'{"model": "claude-sonnet-5-5", "max_tokens": 1000}'


def sse(*events: tuple[str, dict]) -> bytes:
    return b"".join(
        f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in events
    )


STREAM = sse(
    ("message_start", {"type": "message_start", "message": {"usage": {
        "input_tokens": 1_000_000, "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 1_000_000, "output_tokens": 1}}}),
    ("content_block_delta", {"type": "content_block_delta", "delta": {"text": "hola"}}),
    ("message_delta", {"type": "message_delta", "usage": {"output_tokens": 1_000_000}}),
    ("message_stop", {"type": "message_stop"}),
)  # fmt: skip


class Upstream:
    """Upstream falso: registra lo que le llega y responde lo que se le diga."""

    def __init__(self):
        self.seen: list[Request] = []
        self.bodies: list[bytes] = []
        self.reply = JSONResponse({"usage": {"input_tokens": 1_000_000, "output_tokens": 0}})

    async def handle(self, request: Request):
        self.seen.append(request)
        self.bodies.append(await request.body())
        return self.reply

    def transport(self):
        app = Starlette(routes=[Route("/{p:path}", self.handle, methods=["GET", "POST"])])
        return httpx.ASGITransport(app=app)


@pytest.fixture
def up():
    return Upstream()


@pytest.fixture
def apps(up):
    proxy, admin = create_app(ENV, transport=up.transport())
    return TestClient(proxy), TestClient(admin)


def reset(admin, cap):
    r = admin.post("/reset", json={"cap_usd": cap}, headers={"X-Admin-Token": ADMIN})
    assert r.status_code == 200


def spent(admin):
    return admin.get("/usage", headers={"X-Admin-Token": ADMIN}).json()["spent_usd"]


def test_reenvia_con_la_clave_real_y_sin_la_entrante(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    r = proxy.post(
        "/v1/messages?beta=true",
        content=BODY,
        headers={
            "x-api-key": "sandbox-dummy",
            "authorization": "Bearer x",
            "anthropic-version": "2023-06-01",
        },
    )
    assert r.status_code == 200
    req = up.seen[0]
    assert req.headers["x-api-key"] == "sk-real"
    assert "authorization" not in req.headers
    assert req.headers["anthropic-version"] == "2023-06-01"
    assert req.url.path == "/v1/messages" and req.url.query == "beta=true"
    assert up.bodies[0] == BODY


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/v1/models"),
        ("POST", "/v1/files"),
        ("GET", "/v1/messages"),
        ("POST", "/v1/messages/batches"),
        ("POST", "/"),
    ],
)
def test_rutas_no_permitidas_403(apps, up, method, path):
    proxy, admin = apps
    reset(admin, 100)
    assert proxy.request(method, path).status_code == 403
    assert up.seen == []


def test_suma_coste_json(apps):
    proxy, admin = apps
    reset(admin, 100)
    proxy.post("/v1/messages", content=BODY)
    assert spent(admin) == pytest.approx(3.0)


def test_suma_coste_stream(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    up.reply = Response(STREAM, media_type="text/event-stream")
    r = proxy.post("/v1/messages", content=BODY)
    assert r.content == STREAM  # bytes reenviados tal cual
    # 1M entrada x 3 + 1M lectura de caché x 0.3 + 1M salida x 15
    assert spent(admin) == pytest.approx(18.3)


def test_corta_al_pasar_el_tope(apps, up):
    proxy, admin = apps
    reset(admin, 1.0)
    up.reply = JSONResponse({"usage": {"input_tokens": 0, "output_tokens": 2_000_000 // 15}})
    assert proxy.post("/v1/messages", content=BODY).status_code == 200
    r = proxy.post("/v1/messages", content=BODY)
    assert r.status_code == 429
    assert len(up.seen) == 1


def test_tope_inicial_cero_no_deja_pasar_nada(apps, up):
    proxy, _admin = apps
    assert proxy.post("/v1/messages", content=BODY).status_code == 429
    assert up.seen == []


def test_count_tokens_no_cuesta(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    up.reply = JSONResponse({"input_tokens": 1_000_000})
    assert proxy.post("/v1/messages/count_tokens", content=BODY).status_code == 200
    assert spent(admin) == 0


def test_error_del_upstream_no_cuesta_y_se_reenvia(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    up.reply = JSONResponse({"type": "error"}, status_code=529)
    assert proxy.post("/v1/messages", content=BODY).status_code == 529
    assert spent(admin) == 0


def test_admin_exige_token(apps):
    _proxy, admin = apps
    assert admin.post("/reset", json={"cap_usd": 1e9}).status_code == 403
    assert (
        admin.post("/reset", json={"cap_usd": 1e9}, headers={"X-Admin-Token": "otro"}).status_code
        == 403
    )
    assert admin.get("/usage").status_code == 403
    assert admin.get("/health").status_code == 200


@pytest.mark.parametrize("cap", [-1, "x", None, float("inf")])
def test_reset_valida_el_tope(apps, cap):
    _proxy, admin = apps
    body = json.dumps({"cap_usd": cap}).replace("Infinity", "1e999")
    r = admin.post("/reset", content=body, headers={"X-Admin-Token": ADMIN})
    assert r.status_code == 400


def test_reset_pone_el_contador_a_cero(apps):
    proxy, admin = apps
    reset(admin, 100)
    proxy.post("/v1/messages", content=BODY)
    reset(admin, 2.0)
    assert admin.get("/usage", headers={"X-Admin-Token": ADMIN}).json() == {
        "spent_usd": 0,
        "cap_usd": 2.0,
    }


@pytest.mark.parametrize(
    "missing",
    ["KEYPROXY_PRICE_OUTPUT", "ANTHROPIC_API_KEY", "KEYPROXY_ADMIN_TOKEN", "KEYPROXY_MODELS"],
)
def test_sin_configuracion_no_arranca(missing):
    with pytest.raises(ValueError):
        create_app({k: v for k, v in ENV.items() if k != missing})


def test_precio_invalido_no_arranca():
    with pytest.raises(ValueError):
        create_app({**ENV, "KEYPROXY_PRICE_INPUT": "-1"})


@pytest.mark.parametrize("crlf", [False, True])
def test_medidor_con_eventos_partidos_byte_a_byte(crlf):
    from backend.agents.tech_debt_agent.sandbox.keyproxy.app import _Meter

    raw = STREAM.replace(b"\n", b"\r\n") if crlf else STREAM
    meter = _Meter(sse=True)
    for i in range(len(raw)):
        meter.feed(raw[i : i + 1])
    assert meter.finish() == {
        "input_tokens": 1_000_000,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 1_000_000,
        "output_tokens": 1_000_000,
    }


@pytest.mark.parametrize(
    "body",
    [b'{"model": "claude-opus-5-5"}', b"{}", b"no es json", b'["claude-sonnet-5-5"]'],
    ids=["otro_modelo", "sin_modelo", "no_json", "no_objeto"],
)
def test_modelo_no_permitido_403(apps, up, body):
    proxy, admin = apps
    reset(admin, 100)
    assert proxy.post("/v1/messages", content=body).status_code == 403
    assert up.seen == []


def test_haiku_permitido(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    r = proxy.post("/v1/messages", content=b'{"model": "claude-haiku-5-5"}')
    assert r.status_code == 200 and len(up.seen) == 1


def test_stream_cortado_cobra_max_tokens(apps, up):
    proxy, admin = apps
    reset(admin, 100)
    up.reply = Response(STREAM.split(b"event: message_delta")[0], media_type="text/event-stream")
    proxy.post("/v1/messages", content=BODY)
    # 1M entrada x 3 + 1M lectura de caché x 0.3 + max_tokens (1000) de salida x 15
    assert spent(admin) == pytest.approx(3.3 + 1000 * 15 / 1e6)


def test_peticiones_concurrentes_no_pasan_el_tope():
    """Diez a la vez con tope de 1 USD: pasan de una en una y solo la primera llega arriba."""
    import asyncio

    forwarded = []

    async def slow(request: httpx.Request) -> httpx.Response:
        forwarded.append(request)
        await asyncio.sleep(0.05)
        data = json.dumps({"usage": {"input_tokens": 0, "output_tokens": 100_000}}).encode()
        return httpx.Response(200, stream=httpx.ByteStream(data))  # 1.5 USD cada una

    async def run():
        proxy, admin = create_app(ENV, transport=httpx.MockTransport(slow))
        a = httpx.AsyncClient(transport=httpx.ASGITransport(app=admin), base_url="http://k")
        p = httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy), base_url="http://k")
        await a.post("/reset", json={"cap_usd": 1.0}, headers={"X-Admin-Token": ADMIN})
        rs = await asyncio.gather(*(p.post("/v1/messages", content=BODY) for _ in range(10)))
        usage = (await a.get("/usage", headers={"X-Admin-Token": ADMIN})).json()
        return [r.status_code for r in rs], usage

    codes, usage = asyncio.run(run())
    assert codes.count(200) == 1 and codes.count(429) == 9
    assert len(forwarded) == 1
    assert usage["spent_usd"] == pytest.approx(1.5)
