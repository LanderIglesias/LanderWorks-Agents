"""scrub.py — quita credenciales de textos que pueden acabar en logs o en el cliente."""

from __future__ import annotations

import re

# En cualquier punto de la línea: git y httpx anteponen prefijos ("fatal: Authorization: …").
_HEADER = re.compile(r"(?i)\b((?:authorization|x-api-key)\s*:\s*)[^\r\n]*")
_TOKEN = re.compile(r"ghp_\w+|github_pat_\w+|sk-ant-[\w-]+")


def scrub(text: str, limit: int = 2000) -> str:
    return _TOKEN.sub("***", _HEADER.sub(r"\1***", text))[-limit:]
