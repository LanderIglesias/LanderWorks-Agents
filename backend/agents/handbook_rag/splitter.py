"""Detecta preguntas comparativas y las divide en subpreguntas con un modelo local."""

import json
import re
from collections.abc import Callable

DETECTOR_VERSION = 1
SPLIT_MODEL = "gpt-oss:20b"
OLLAMA_URL = "http://localhost:11434/v1"

PROMPT = """You split questions about a company handbook into independent search queries.
If the question asks about several things (a comparison, or several questions in one),
return 2 to 4 self-contained subquestions, one per thing, each answerable on its own.
If it asks about a single thing, return the question unchanged as the only item.
Reply only with JSON: {"subquestions": ["...", "..."]}

Question: {question}"""

_MARKERS = re.compile(
    r"\b(?:compare|compared|comparing|comparison|differences?|versus|vs|both)\b"
    r"|\bbetween\s+\S.*?\s+and\b"
    r"|\bthe\s+same\b.*?\bas\b"
    # dos preguntas unidas: "Who approves X, and who reviews Y?"
    r"|,\s*and\s+(?:who|what|when|where|which|why|how|is|are|do|does|can|should|must)\b",
    re.I,
)


def needs_split(question: str) -> bool:
    """Sin modelo: marcadores de comparación como palabras completas, o varias preguntas."""
    return bool(_MARKERS.search(question)) or question.count("?") >= 2


def split(question: str, complete: Callable[[str], str]) -> tuple[list[str], bool]:
    """(subpreguntas, hubo fallback). Solo una salida inválida cae a la pregunta original;
    los errores de conexión y demás se propagan."""
    raw = complete(PROMPT.replace("{question}", question))
    try:
        subquestions = json.loads(raw)["subquestions"]
        if not isinstance(subquestions, list) or not all(isinstance(s, str) for s in subquestions):
            raise TypeError("subquestions no es una lista de cadenas")
    except (json.JSONDecodeError, KeyError, TypeError):
        return [question], True
    subquestions = [s.strip() for s in subquestions]
    if not 1 <= len(subquestions) <= 4 or not all(subquestions):
        return [question], True
    return subquestions, False


def ollama_complete(prompt: str) -> str:
    from openai import OpenAI  # solo al usar el modelo local

    client = OpenAI(base_url=OLLAMA_URL, api_key="ollama")
    response = client.chat.completions.create(
        model=SPLIT_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"},
    )
    return response.choices[0].message.content or ""
