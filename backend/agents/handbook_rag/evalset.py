"""Preguntas de evaluación: formato, carga y comprobación contra el manual. Sin E/S salvo load."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from markdown_it import MarkdownIt

from .access import UnknownRole, group_for_path, groups_for_role
from .chunker import Chunk

_md = MarkdownIt("commonmark").enable("table")

SPLITS = ("dev", "test")
TYPES = ("direct", "comparative", "unanswerable", "forbidden")
MIN_QUOTE_WORDS, MAX_QUOTE_WORDS = 3, 30


@dataclass(frozen=True)
class Evidence:
    path: str
    anchor: str
    quote: str


@dataclass(frozen=True)
class Question:
    id: str
    split: Literal["dev", "test"]
    type: Literal["direct", "comparative", "unanswerable", "forbidden"]
    question: str
    role: str
    paraphrased: bool
    parts: list[list[Evidence]]  # cada parte: evidencias alternativas, vale cualquiera
    authorized_role: str | None = None


def normalize(text: str) -> str:
    return " ".join(text.split()).lower()


@lru_cache(maxsize=65536)
def plain_text(markdown: str) -> str:
    """Markdown a texto plano normalizado: sin énfasis, enlaces, código ni etiquetas HTML."""
    parts = []
    for tok in _md.parse(markdown):
        if tok.type == "inline":
            parts.append(
                "".join(
                    " " if c.type in ("softbreak", "hardbreak") else c.content
                    for c in tok.children or []
                    if c.type in ("text", "code_inline", "softbreak", "hardbreak")
                )
            )
        elif tok.type in ("code_block", "fence"):
            parts.append(tok.content)
        elif tok.type == "html_block":
            parts.append(re.sub(r"<[^>]+>", " ", tok.content))
    return normalize(" ".join(parts))


def is_hit(path: str, body: str, ev: Evidence) -> bool:
    """Compara texto con texto: una cita es acierto aunque en el fragmento cruce un marcador."""
    return path == ev.path and plain_text(ev.quote) in plain_text(body)


def load_questions(path: Path) -> list[Question]:
    return [_parse(raw) for raw in json.loads(path.read_text(encoding="utf-8"))]


def _parse(raw: dict) -> Question:
    qid = raw.get("id", "?") if isinstance(raw, dict) else "?"
    try:
        parts = [[Evidence(**e) for e in part] for part in raw["parts"]]
        question = Question(
            id=raw["id"],
            split=raw["split"],
            type=raw["type"],
            question=raw["question"],
            role=raw["role"],
            paraphrased=raw["paraphrased"],
            parts=parts,
            authorized_role=raw.get("authorized_role"),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{qid}: formato inválido ({exc})") from exc
    if error := _schema_error(question):
        raise ValueError(f"{qid}: {error}")
    return question


def _schema_error(q: Question) -> str | None:
    if q.split not in SPLITS:
        return f"split desconocido {q.split!r}"
    if q.type not in TYPES:
        return f"tipo desconocido {q.type!r}"
    if not isinstance(q.paraphrased, bool) or not q.question.strip():
        return "paraphrased tiene que ser bool y la pregunta no puede estar vacía"
    if any(not part for part in q.parts):
        return "una parte sin evidencias"
    n = len(q.parts)
    allowed = {"direct": n == 1, "comparative": 2 <= n <= 4, "unanswerable": n == 0}
    if not allowed.get(q.type, n >= 1):
        return f"{q.type} con {n} partes"
    if (q.type == "forbidden") != (q.authorized_role is not None):
        return "authorized_role solo y siempre en las preguntas forbidden"
    return None


def check(
    questions: list[Question],
    chunks_by_path: dict[str, list[Chunk]],
    windows_by_path: dict[str, list[Chunk]] | None,
    probe_questions: list[str],
) -> list[str]:
    """Un problema legible por línea; lista vacía si todo está bien."""
    problems: list[str] = []
    probes = {normalize(p) for p in probe_questions}
    seen: set[str] = set()
    for q in questions:
        if error := _schema_error(q):
            problems.append(f"{q.id}: {error}")
        if q.id in seen:
            problems.append(f"{q.id}: id repetido")
        seen.add(q.id)
        if not q.id.startswith(f"{q.split}-"):
            problems.append(f"{q.id}: el id no empieza por {q.split}-")
        if normalize(q.question) in probes:
            problems.append(f"{q.id}: repite una pregunta de probes.json")
        for ev in (e for part in q.parts for e in part):
            problems += [
                f"{q.id}: {p}" for p in _evidence_problems(ev, chunks_by_path, windows_by_path)
            ]
        problems += [f"{q.id}: {p}" for p in _access_problems(q)]
    paraphrased = sum(q.paraphrased for q in questions)
    if questions and paraphrased * 2 < len(questions):
        problems.append(f"solo {paraphrased} de {len(questions)} son paráfrasis")
    return problems


def _evidence_problems(ev: Evidence, chunks_by_path, windows_by_path) -> list[str]:
    words = len(ev.quote.split())
    if not MIN_QUOTE_WORDS <= words <= MAX_QUOTE_WORDS:
        return [f"cita de {words} palabras en {ev.path}"]
    chunks = chunks_by_path.get(ev.path)
    if not chunks:
        return [f"la página {ev.path} no existe o no tiene fragmentos"]
    section = [c for c in chunks if c.anchor == ev.anchor]
    if not section:
        return [f"el anchor #{ev.anchor} no existe en {ev.path}"]
    if not any(is_hit(c.path, c.body, ev) for c in section):
        return [f"la cita {ev.quote!r} no está entera en ningún fragmento de {ev.path}#{ev.anchor}"]
    if windows_by_path is not None and not any(
        is_hit(w.path, w.body, ev) for w in windows_by_path.get(ev.path, [])
    ):
        return [f"la cita {ev.quote!r} no está entera en ninguna ventana de {ev.path}"]
    return []


def _sees(role: str, path: str) -> bool:
    group = group_for_path(path)
    return group is not None and group in groups_for_role(role)


def _access_problems(q: Question) -> list[str]:
    paths = sorted({e.path for part in q.parts for e in part})
    try:
        if q.type != "forbidden":
            return [f"{q.role} no ve {p}" for p in paths if not _sees(q.role, p)]
        out = [f"{q.role} ve {p}" for p in paths if _sees(q.role, p)]
        return out + [
            f"{q.authorized_role} no ve {p}"
            for p in paths
            if q.authorized_role and not _sees(q.authorized_role, p)
        ]
    except UnknownRole as exc:
        return [str(exc)]
