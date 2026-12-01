"""api.py — endpoints del modo PR (solo local): estado para la demo y ejecución por SSE."""

# Sin `from __future__ import annotations`, por lo mismo que en tech_debt_agent/api.py.
import asyncio
import logging
import threading
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..api import JOIN_TIMEOUT_S, AnalyzeRequest, _sse, limiter
from . import sandbox
from .config import FixConfig, FixError, check_local_request, load_config
from .runner import real_deps, run_fix

logger = logging.getLogger(__name__)

fix_router = APIRouter(prefix="/tech-debt/fix", tags=["tech-debt"])

RATE_LIMIT = "3/minute;10/day"
BUSY_MSG = "Ya hay una ejecución del modo PR en curso"
HEARTBEAT_S = 15
_COMPOSE = "docker compose -f docker-compose.sandbox.yml"
_SEM = threading.BoundedSemaphore(1)


def _config(request: Request) -> FixConfig:
    cfg = load_config()
    if cfg is None:
        raise HTTPException(404)
    # Puerto real del socket: el de request.url sale de la propia cabecera Host.
    port = (request.scope.get("server") or ("", 0))[1]
    try:
        check_local_request(request.headers.get("host"), request.headers.get("origin"), port)
    except FixError as e:
        raise HTTPException(e.status, e.message) from None
    return cfg


def _not_ready(cfg: FixConfig) -> str | None:
    """Por qué no se puede ejecutar ahora, o None si todo está listo."""
    if not sandbox.docker_available():
        return "Docker no está disponible; arranca Docker Desktop"
    if not sandbox.image_available(cfg.image):
        return f"Falta la imagen {cfg.image}; constrúyela con {_COMPOSE} build"
    try:
        httpx.get(f"{cfg.keyproxy_admin}/health", timeout=5).raise_for_status()
    except httpx.HTTPError:
        return f"keyproxy no responde; levántalo con {_COMPOSE} up -d"
    try:
        httpx.get(
            f"{cfg.keyproxy_admin}/usage",
            headers={"X-Admin-Token": cfg.keyproxy_token},
            timeout=5,
        ).raise_for_status()
    except httpx.HTTPError:
        return "keyproxy rechaza KEYPROXY_ADMIN_TOKEN; el del host debe ser el mismo que el del compose"
    return None


@fix_router.get("/config")
def fix_config(request: Request):
    cfg = _config(request)
    reason = _not_ready(cfg)
    return {"enabled": reason is None, "repos": sorted(cfg.allowlist), "reason": reason}


async def _events(request: Request, cfg: FixConfig, url: str):
    if not _SEM.acquire(blocking=False):
        yield _sse({"step": "error", "status": 503, "message": BUSY_MSG})
        return
    # Hasta worker.start() nada puede fallar salvo crear el hilo, que sí suelta el semáforo.
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    cancel = threading.Event()

    def emit(event: dict) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, event)

    def work() -> None:
        try:
            res = run_fix(cfg, url, cancel, emit, real_deps(cfg))
            final = {"step": "done", "message": res["summary"], "progress": 100, **res}
        except FixError as e:
            final = {"step": "error", "status": e.status, "message": e.message}
        except Exception:
            logger.exception("fallo inesperado en el modo PR")
            final = {"step": "error", "status": 500, "message": "Error interno del modo PR"}
        finally:
            _SEM.release()  # al acabar de verdad, no al desconectarse el cliente
        emit(final)

    try:
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
    except BaseException:
        _SEM.release()  # sin hilo nadie lo soltaría: el modo PR quedaría en 503 hasta reiniciar
        raise
    last: dict = {}
    quiet_since = time.monotonic()
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), 1.0)
            except TimeoutError:
                event = None
                if last.get("step") == "agent" and time.monotonic() - quiet_since >= HEARTBEAT_S:
                    event = {
                        "step": "agent",
                        "message": "Claude sigue trabajando…",
                        "progress": last.get("progress"),
                    }
            if event is not None:
                last, quiet_since = event, time.monotonic()
                yield _sse(event)
                if event["step"] in ("done", "error"):
                    break
            if await request.is_disconnected():
                break
    finally:
        cancel.set()
        await asyncio.to_thread(worker.join, JOIN_TIMEOUT_S)


@fix_router.post("/stream")
@limiter.limit(RATE_LIMIT)
async def fix_stream(request: Request, payload: AnalyzeRequest):
    cfg = _config(request)
    return StreamingResponse(
        _events(request, cfg, payload.github_url),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )
