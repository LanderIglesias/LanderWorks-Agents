"""API y página del Handbook RAG, solo en local.

    uvicorn backend.agents.handbook_rag.api:app --host 127.0.0.1 --port 8010

Responde siempre con C3, la configuración recomendada en el README. El rol es simulado: lo
elige quien pregunta; el servidor lo traduce a grupos y el cliente no puede enviarlos.
"""

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import openai
import psycopg
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StringConstraints

from . import access, cache, db
from .answer import Answer, Generate, LeakError, answer, ollama_generate, segments
from .embeddings import BudgetExceeded, Embedder
from .retrieve import CONFIGS, DIMS, check_index

log = logging.getLogger(__name__)

CONFIG = "C3"
MAX_QUESTION_CHARS = 500
# Solo en local. Sin esto, una web ajena que apunte su dominio a 127.0.0.1 (DNS rebinding)
# podría usar la API. Al desplegar (fase 5) hay que añadir el dominio.
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
STATIC = Path(__file__).with_name("static")
MAX_EMBEDDING_USD = 0.01  # por proceso: unas decenas de miles de preguntas

LABELS = {
    "employee": "Employee",
    "engineer": "Engineer",
    "people_manager": "People manager",
    "finance_legal": "Finance & Legal",
    "security": "Security",
}
GROUP_LABELS = {
    "general": "General",
    "engineering": "Engineering",
    "people": "People",
    "finance-legal": "Finance & Legal",
    "security": "Security",
}
# De desarrollo, entre las que C3 respondió bien y sin cambiar de contestar a negarse en 5
# repeticiones: son una muestra elegida, no una medida
EXAMPLES = [
    {"question": "Are skip level meetings recorded?", "role": "employee"},
    {
        "question": "What is the difference between ext- and a_ Slack channels?",
        "role": "employee",
    },
    {
        "question": "How much warning should I give my manager before going on vacation?",
        "role": "people_manager",
    },
    {
        "question": "How much warning should I give my manager before going on vacation?",
        "role": "employee",
    },
    {"question": "Do I get a paid day off when I move to a new house?", "role": "employee"},
]
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self';"
        " img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class IndexNotReady(RuntimeError):
    pass


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS),
    ]
    role: Literal[tuple(access.ROLES)]


def index_meta(conn: psycopg.Connection) -> dict:
    """Los metadatos del índice, si se cargó con los mismos permisos que este proceso."""
    try:
        meta = db.read_meta(conn)
        check_index(conn, CONFIGS[CONFIG].index)
    except (psycopg.errors.UndefinedTable, RuntimeError, ValueError) as e:
        raise IndexNotReady(f"No hay un índice que sirva: {e}") from e
    if meta.get("permissions_sha256") != access.PERMISSIONS_SHA256:
        raise IndexNotReady("El índice se cargó con otro access.yml: reindexa y reinicia")
    return meta


def sourced(segs: list[dict], ns: set[int]) -> list[dict]:
    """Sin las citas que no tienen fuente. La regla de citas ya las quita, pero con comillas
    invertidas mal formadas puede aparecer una al trocear, y la página no sabría enlazarla."""
    out = [s | {"ns": [n for n in s["ns"] if n in ns]} if s["kind"] == "cite" else s for s in segs]
    return [s for s in out if s["kind"] != "cite" or s["ns"]]


def payload(a: Answer, embed_s: float, total_s: float) -> dict:
    cited = {c.n for c in a.citations}
    return {
        "refused": a.refused,
        "segments": sourced(segments(a.text), {b.n for b in a.context}),
        "sources": [
            {
                "n": b.n,
                "title": b.hit.title,
                "heading_path": b.hit.heading_path,
                "url": b.hit.url,
                "dense_rank": b.hit.dense_rank,
                "lexical_rank": b.hit.lexical_rank,
                "score": b.hit.score,
                "cited": b.n in cited,
            }
            for b in a.context
        ],
        "timings": {
            "embed_s": round(embed_s, 3),
            # Postgres y montaje del contexto: lo que no es embedding ni generación
            "search_s": round(max(0.0, total_s - embed_s - a.generation.seconds), 3),
            "generation_s": round(a.generation.seconds, 3),
        },
    }


def default_embed():
    from dotenv import load_dotenv

    from .index import CACHE_FILE

    load_dotenv()
    return Embedder(openai.OpenAI(timeout=15), CACHE_FILE, DIMS, MAX_EMBEDDING_USD).embed


def create_app(*, connect=db.connect, embed=None, generate: Generate = ollama_generate) -> FastAPI:
    state = {"embed": embed}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state["embed"] = state["embed"] or default_embed()
        try:
            with connect() as conn:
                cache.create_table(conn)
                cache.purge(conn, cache.version(index_meta(conn), CONFIG))
        except (psycopg.Error, IndexNotReady) as e:
            log.warning("Sin índice al arrancar; se vuelve a mirar en cada pregunta: %s", e)
        yield

    app = FastAPI(title="Handbook RAG", lifespan=lifespan, docs_url=None, redoc_url=None)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    @app.middleware("http")  # por fuera del anterior: su 400 también lleva las cabeceras
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    def unavailable(request: Request, exc: Exception) -> JSONResponse:
        log.error("No disponible: %s", exc, exc_info=exc)
        detail = "The search index, the embeddings API or the answer model is not available."
        return JSONResponse({"detail": detail}, 503)

    for error in (psycopg.Error, openai.OpenAIError, BudgetExceeded, IndexNotReady):
        app.add_exception_handler(error, unavailable)

    @app.exception_handler(RequestValidationError)
    def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        # el 422 por defecto repite lo recibido, que puede no poder codificarse
        detail = f"Send a question of 1 to {MAX_QUESTION_CHARS} characters and a listed role."
        return JSONResponse({"detail": detail}, 422)

    @app.exception_handler(LeakError)
    def leak(request: Request, exc: LeakError) -> JSONResponse:
        log.critical("FUGA evitada: %s", exc)
        return JSONResponse({"detail": "Internal error."}, 500)

    @app.get("/api/meta")
    def meta() -> dict:
        index = None
        try:
            with connect() as conn:
                data = index_meta(conn)
            index = {"commit": data.get("commit"), "indexed_at": data.get("indexed_at")}
        except (psycopg.Error, IndexNotReady) as e:
            log.warning("Sin índice: %s", e)
        roles = [
            {"id": r, "label": LABELS[r], "groups": access.groups_for_role(r)} for r in access.ROLES
        ]
        groups = [{"id": g, "label": label} for g, label in GROUP_LABELS.items()]
        return {"roles": roles, "groups": groups, "examples": EXAMPLES, "index": index}

    # ponytail: dos preguntas iguales a la vez generan dos veces; un cerrojo por clave si importa
    @app.post("/api/ask")
    def ask(
        body: Ask,
        # otra web no puede enviar este tipo sin permiso del navegador, y la API no lo da
        content_type: Annotated[Literal["application/json"], Header()],
    ) -> dict:
        embed_s = 0.0

        def timed_embed(texts: list[str]) -> list[list[float]]:
            nonlocal embed_s
            start = time.perf_counter()
            vectors = state["embed"](texts)
            embed_s += time.perf_counter() - start
            return vectors

        with connect() as conn:
            meta = index_meta(conn)
            cache.create_table(conn)
            version = cache.version(meta, CONFIG)
            key = cache.cache_key(version, body.role, body.question)
            if (hit := cache.get(conn, key)) is not None:
                return hit | {"cached": True}
            start = time.perf_counter()
            a = answer(
                {"sections": conn}, body.question, body.role, CONFIG,
                embed=timed_embed, generate=generate,
            )  # fmt: skip
            result = payload(a, embed_s, time.perf_counter() - start)
            # si el índice cambió mientras tanto, la respuesta no es de esta versión
            complete = not {"empty", "truncated"} & set(a.flags)
            if complete and db.read_meta(conn) == meta:
                cache.put(conn, key, version, result)
            return result | {"cached": False}

    app.mount("/", StaticFiles(directory=STATIC, html=True))  # al final: no tapa /api
    return app


app = create_app()
