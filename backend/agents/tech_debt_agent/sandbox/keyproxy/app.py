"""keyproxy — la clave de Anthropic se queda aquí, fuera del sandbox, y hay un tope de gasto por ejecución.

Proxy (:8080, red interna del sandbox): solo POST /v1/messages y /v1/messages/count_tokens.
Quita la clave entrante, pone la real y reenvía los bytes tal cual. Con el gasto en el tope
o por encima, 429 sin reenviar. La respuesta que cruza el tope se entrega entera: el uso de
salida solo llega al final del stream.

Admin (:8081, publicado solo en 127.0.0.1 del host): /reset, /usage y /health. Exige
X-Admin-Token porque desde la red del sandbox también se llega a este puerto.

Autocontenido: en el contenedor se ejecuta como `python app.py`.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import math
import os
from collections.abc import Mapping

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

ALLOWED = {"/v1/messages", "/v1/messages/count_tokens"}
BILLED = "/v1/messages"
PRICE_ENV = {
    "input_tokens": "KEYPROXY_PRICE_INPUT",
    "output_tokens": "KEYPROXY_PRICE_OUTPUT",
    "cache_creation_input_tokens": "KEYPROXY_PRICE_CACHE_WRITE",
    "cache_read_input_tokens": "KEYPROXY_PRICE_CACHE_READ",
}
_ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
_DROP_REQ = {
    "host", "content-length", "x-api-key", "authorization", "proxy-authorization",
    "connection", "keep-alive", "transfer-encoding", "te", "upgrade", "accept-encoding",
}  # fmt: skip
_DROP_RESP = {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive"}


def _error(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message}}, status)


def _usage_fields(u: object) -> dict[str, float]:
    if not isinstance(u, dict):
        return {}
    return {
        k: v
        for k, v in u.items()
        if k in PRICE_ENV and isinstance(v, int | float) and not isinstance(v, bool)
    }


class _Meter:
    """Lee `usage` de la respuesta sin tocar los bytes: JSON entero o eventos SSE."""

    def __init__(self, sse: bool):
        self.sse = sse
        self.buf = b""
        self.usage: dict[str, float] = {}

    def feed(self, chunk: bytes) -> None:
        self.buf += chunk
        if self.sse:
            *events, self.buf = self.buf.replace(b"\r\n", b"\n").split(b"\n\n")
            for event in events:
                self._event(event)

    def _event(self, event: bytes) -> None:
        for line in event.split(b"\n"):
            if not line.startswith(b"data:"):
                continue
            try:
                data = json.loads(line[5:])
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if data.get("type") == "message_start":
                self.usage.update(_usage_fields((data.get("message") or {}).get("usage")))
            elif data.get("type") == "message_delta":
                # Los contadores de message_delta son acumulados: sustituyen a los de message_start.
                self.usage.update(_usage_fields(data.get("usage")))

    def finish(self) -> dict[str, float]:
        if self.sse:
            self._event(self.buf)
        else:
            try:
                data = json.loads(self.buf)
            except ValueError:
                data = None
            if isinstance(data, dict):
                self.usage = _usage_fields(data.get("usage"))
        return self.usage


def _prices(env: Mapping[str, str]) -> dict[str, float]:
    prices = {}
    for field, name in PRICE_ENV.items():
        try:
            value = float(env[name])
        except (KeyError, ValueError):
            raise ValueError(f"falta o no es un número: {name}") from None
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"precio no válido: {name}")
        prices[field] = value
    return prices


def create_app(
    env: Mapping[str, str], transport: httpx.AsyncBaseTransport | None = None
) -> tuple[Starlette, Starlette]:
    key = env.get("ANTHROPIC_API_KEY", "")
    admin_token = env.get("KEYPROXY_ADMIN_TOKEN", "")
    if not key or not admin_token:
        raise ValueError("faltan ANTHROPIC_API_KEY o KEYPROXY_ADMIN_TOKEN")
    prices = _prices(env)
    upstream = env.get("KEYPROXY_UPSTREAM", "https://api.anthropic.com").rstrip("/")
    client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(600.0, connect=10.0))
    # Tope inicial 0: sin un /reset del host no sale ninguna petición.
    state = {"spent_usd": 0.0, "cap_usd": 0.0}

    def cost(usage: dict[str, float]) -> float:
        return sum(usage.get(k, 0) * prices[k] for k in PRICE_ENV) / 1_000_000

    async def proxy(request: Request) -> Response:
        path = request.url.path
        if request.method != "POST" or path not in ALLOWED:
            return _error(403, "permission_error", "Ruta no permitida por keyproxy")
        if state["spent_usd"] >= state["cap_usd"]:
            return _error(429, "rate_limit_error", "Tope de gasto de esta ejecución alcanzado")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP_REQ}
        headers["x-api-key"] = key
        headers["accept-encoding"] = "identity"  # para leer `usage` sin descomprimir
        url = upstream + path + (f"?{request.url.query}" if request.url.query else "")
        try:
            upstream_req = client.build_request(
                "POST", url, content=await request.body(), headers=headers
            )
            resp = await client.send(upstream_req, stream=True)
        except httpx.HTTPError:
            return _error(502, "api_error", "La API de Anthropic no responde")
        billed = path == BILLED and resp.status_code < 400
        meter = _Meter("text/event-stream" in resp.headers.get("content-type", ""))

        async def body():
            try:
                async for chunk in resp.aiter_raw():
                    if billed:
                        meter.feed(chunk)
                    yield chunk
            finally:
                await resp.aclose()
                if billed:
                    state["spent_usd"] += cost(meter.finish())

        out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _DROP_RESP}
        return StreamingResponse(body(), status_code=resp.status_code, headers=out_headers)

    def authorized(request: Request) -> bool:
        given = request.headers.get("x-admin-token", "")
        return hmac.compare_digest(given.encode(), admin_token.encode())

    async def reset(request: Request) -> Response:
        if not authorized(request):
            return _error(403, "permission_error", "Token de admin no válido")
        try:
            cap = (await request.json()).get("cap_usd")
        except (ValueError, AttributeError):
            cap = None
        if (
            not isinstance(cap, int | float)
            or isinstance(cap, bool)
            or not math.isfinite(cap)
            or cap < 0
        ):
            return _error(400, "invalid_request_error", "cap_usd debe ser un número finito >= 0")
        state.update(spent_usd=0, cap_usd=float(cap))
        return JSONResponse(state)

    async def usage(request: Request) -> Response:
        if not authorized(request):
            return _error(403, "permission_error", "Token de admin no válido")
        return JSONResponse(state)

    async def health(_request: Request) -> Response:
        return JSONResponse({"ok": True})

    proxy_app = Starlette(routes=[Route("/{path:path}", proxy, methods=_ALL_METHODS)])
    admin_app = Starlette(
        routes=[
            Route("/reset", reset, methods=["POST"]),
            Route("/usage", usage, methods=["GET"]),
            Route("/health", health, methods=["GET"]),
        ]
    )
    return proxy_app, admin_app


def main() -> None:
    proxy_app, admin_app = create_app(os.environ)
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning"))
        for app, port in ((proxy_app, 8080), (admin_app, 8081))
    ]

    async def serve() -> None:
        await asyncio.gather(*(s.serve() for s in servers))

    asyncio.run(serve())


if __name__ == "__main__":
    main()
