"""Caché de respuestas en Postgres. La clave cambia con el rol y con todo lo que puede cambiar
la respuesta: el índice, los permisos cargados, la búsqueda, el prompt y el modelo."""

import hashlib
import inspect
import json
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from . import access
from .answer import generation_params
from .retrieve import CONFIGS
from .search import CANDIDATES, rrf


def _sha256(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


# El código que convierte pregunta, índice y parámetros en lo que se guarda. Cualquier cambio en
# estos archivos invalida la caché, aunque sea un comentario: de más es barato, de menos no.
CODE_SHA256 = _sha256(
    [
        Path(__file__).with_name(name).read_text(encoding="utf-8")
        for name in ("access.py", "answer.py", "api.py", "retrieve.py", "search.py")
    ]
)


def version(meta: dict, config: str) -> str:
    """Huella de lo que produce una respuesta, aparte de la pregunta y el rol. Lleva los permisos
    que ha cargado este proceso además de los del índice (en meta), que no cambian sin reindexar."""
    return _sha256(
        {
            "index": meta,
            "permissions_sha256": access.PERMISSIONS_SHA256,
            "config": {"name": config} | asdict(CONFIGS[config]),
            "candidates": CANDIDATES,
            "rrf_k": inspect.signature(rrf).parameters["k"].default,
            "generation": generation_params(),
            "code_sha256": CODE_SHA256,
        }
    )


def cache_key(version: str, role: str, question: str) -> str:
    """Solo se igualan mayúsculas y espacios: nunca preguntas parecidas."""
    return _sha256([version, role, " ".join(question.lower().split())])


def create_table(conn: psycopg.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS answer_cache (key text PRIMARY KEY, version text NOT NULL,"
        " payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())"
    )


def purge(conn: psycopg.Connection, version: str) -> None:
    """Borra lo guardado con otra versión: ya no se puede servir."""
    conn.execute("DELETE FROM answer_cache WHERE version <> %s", (version,))


def get(conn: psycopg.Connection, key: str) -> dict | None:
    row = conn.execute("SELECT payload FROM answer_cache WHERE key = %s", (key,)).fetchone()
    return row[0] if row else None


def put(conn: psycopg.Connection, key: str, version: str, payload: dict) -> None:
    conn.execute(
        "INSERT INTO answer_cache (key, version, payload) VALUES (%s, %s, %s)"
        " ON CONFLICT (key) DO UPDATE SET payload = EXCLUDED.payload, created_at = now()",
        (key, version, Jsonb(payload)),
    )
