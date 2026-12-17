"""Respuesta con citas: contexto acotado, gpt-oss:20b local y regla de citas (fase 3a)."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

from .search import Hit

REFUSAL = "I couldn't find this in the documents you have access to."
MAX_CONTEXT_CHUNKS = 8
MAX_CONTEXT_TOKENS = 2500
TOKENIZER = "o200k_base"  # el más cercano a o200k_harmony, el de gpt-oss

# [n] o [n, m]; 【1】, (1) y [1-3] no son citas
_CITATION = re.compile(r"( ?)\[(\d+(?:\s*,\s*\d+)*)\]")  # con el espacio previo

Count = Callable[[str], int]


@cache
def _encoder():
    import tiktoken

    return tiktoken.get_encoding(TOKENIZER)


def count_tokens(text: str) -> int:
    return len(_encoder().encode(text))


@dataclass(frozen=True)
class Block:
    n: int
    hit: Hit
    text: str  # tal como entra en el contexto: cabecera y texto, truncado si es el primero


@dataclass(frozen=True)
class Citation:
    n: int
    url: str
    path: str
    anchor: str


def _block_text(n: int, hit: Hit, body: str) -> str:
    return f"[{n}] {hit.title} › {hit.heading_path}\n{body}"


def _truncate(n: int, hit: Hit, count: Count, max_tokens: int) -> str:
    """El bloque más largo que cabe, cortando el texto por palabras (búsqueda binaria)."""
    ends = [m.end() for m in re.finditer(r"\S+", hit.body)]
    lo, hi = 0, len(ends)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if count(_block_text(n, hit, hit.body[: ends[mid - 1]])) <= max_tokens:
            lo = mid
        else:
            hi = mid - 1
    return _block_text(n, hit, hit.body[: ends[lo - 1]] if lo else "")


def build_context(
    hits: list[Hit],
    *,
    count: Count = count_tokens,
    max_chunks: int = MAX_CONTEXT_CHUNKS,
    max_tokens: int = MAX_CONTEXT_TOKENS,
) -> list[Block]:
    """En el orden del ranking. Un fragmento que no cabe entero no entra, salvo el primero,
    que se trunca al tope: si hay resultados, el contexto nunca queda vacío."""
    blocks: list[Block] = []
    used = 0
    for hit in hits:
        if len(blocks) == max_chunks:
            break
        n = len(blocks) + 1
        text = _block_text(n, hit, hit.body)
        tokens = count(text)
        if used + tokens > max_tokens:
            if blocks:
                continue
            text = _truncate(n, hit, count, max_tokens)
            tokens = count(text)
        blocks.append(Block(n, hit, text))
        used += tokens
    return blocks


def render_context(blocks: list[Block]) -> str:
    return "<handbook>\n" + "\n\n".join(b.text for b in blocks) + "\n</handbook>"


def apply_citations(raw: str, blocks: list[Block]) -> tuple[str, list[Citation], bool]:
    """(texto sin las citas inválidas, citas válidas en orden de aparición, había alguna cita)."""
    by_n = {b.n: b for b in blocks}
    seen: dict[int, Citation] = {}

    def keep(match: re.Match) -> str:
        valid = [int(x) for x in re.split(r"\s*,\s*", match[2]) if int(x) in by_n]
        for n in valid:
            if n not in seen:
                h = by_n[n].hit
                seen[n] = Citation(n, h.url, h.path, h.anchor)
        # una cita inválida se va con su espacio previo; la sangría del markdown no se toca
        return f"{match[1]}[{', '.join(map(str, valid))}]" if valid else ""

    text, found = _CITATION.subn(keep, raw)
    return text.strip(), list(seen.values()), found > 0
