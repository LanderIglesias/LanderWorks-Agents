"""Corta una página del manual en fragmentos que no cruzan secciones. Sin E/S."""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

import yaml
from markdown_it import MarkdownIt

MAX_WORDS = 350
MAX_CHARS = 6000
CHUNKER_VERSION = 1  # súbelo si cambia el texto o el ancla de algún fragmento
# Línea base C0: ventanas de palabras que ignoran la estructura salvo al elegir el ancla
WINDOW_WORDS = 500
WINDOW_OVERLAP = 50

SITE = "https://handbook.gitlab.com/"

_md = MarkdownIt("commonmark").enable("table")
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
# {{< nombre ... >}} y {{% nombre ... %}}; los escapados, {{</* ... */>}}, no coinciden
_SHORTCODE = re.compile(r"\{\{[<%]\s*(/?)\s*(\w[\w./-]*)(?:.*?)[%>]\}\}", re.S)
# El código va primero para que un `<!--` citado no se trague el texto siguiente
_CODE_OR_COMMENT = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1|`[^`\n]+`|<!--.*?-->", re.S | re.M)
_HEADING_ATTRS = re.compile(r"\s*\{([#.][^{}]*)\}\s*$")


@dataclass(frozen=True)
class Chunk:
    path: str
    ord: int
    title: str
    heading_path: str
    anchor: str
    body: str

    @property
    def indexed_text(self) -> str:
        return f"{self.title}\n{self.heading_path}\n{self.body}"

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.indexed_text.encode()).hexdigest()


def page_url(path: str, anchor: str = "") -> str:
    page = re.sub(r"(^|/)_?index$", r"\1", path.removesuffix(".md").lower())
    url = SITE + page.strip("/") + ("/" if page.strip("/") else "")
    return f"{url}#{anchor}" if anchor else url


def lost_shortcodes(text: str) -> Counter[str]:
    """Shortcodes sin cierre: insertan datos que no están en el .md."""
    tags = _SHORTCODE.findall(text)
    opened = Counter(name for slash, name in tags if not slash)
    return opened - Counter(name for slash, name in tags if slash)


def chunk_markdown(path: str, text: str) -> list[Chunk]:
    if not (prepared := _prepare(path, text)):
        return []
    title, text = prepared
    chunks: list[Chunk] = []
    for heading_path, anchor, blocks in _sections(text):
        for body in _pack(blocks):
            chunks.append(Chunk(path, len(chunks), title, heading_path, anchor, body))
    return chunks


def window_chunks(path: str, text: str) -> list[Chunk]:
    """Ventanas de WINDOW_WORDS palabras solapadas WINDOW_OVERLAP; ancla de donde empiezan."""
    if not (prepared := _prepare(path, text)):
        return []
    title, text = prepared
    words: list[tuple[str, int]] = []  # (palabra, sección)
    sections = []
    for heading_path, anchor, blocks in _sections(text):
        body = " ".join(_text(lines) for _, lines in blocks)
        words += [(w, len(sections)) for w in body.split()]
        sections.append((heading_path, anchor))

    chunks: list[Chunk] = []
    for start in range(0, max(len(words) - WINDOW_OVERLAP, 1), WINDOW_WORDS - WINDOW_OVERLAP):
        window = words[start : start + WINDOW_WORDS]
        if not window:
            break
        heading_path, anchor = sections[window[0][1]]
        body = " ".join(w for w, _ in window)
        # Texto sin espacios (CJK): se parte por caracteres como en las secciones
        for piece in _split_line(body, WINDOW_WORDS, MAX_CHARS):
            chunks.append(Chunk(path, len(chunks), title, heading_path, anchor, piece))
    return chunks


def _prepare(path: str, text: str) -> tuple[str, str] | None:
    """(título, texto visible) o None si es un borrador."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\0", "")
    meta, text = _front_matter(text)
    if meta.get("draft") is True:
        return None
    title = str(meta.get("title") or _file_title(path))
    text = _SHORTCODE.sub("", text)
    text = _CODE_OR_COMMENT.sub(lambda m: "" if m[0].startswith("<!--") else m[0], text)
    return title, text


def _front_matter(text: str) -> tuple[dict, str]:
    match = _FRONT_MATTER.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match[1])
    except (yaml.YAMLError, ValueError):  # ValueError: fechas imposibles
        meta = None
    return (meta if isinstance(meta, dict) else {}), text[match.end() :]


def _file_title(path: str) -> str:
    p = PurePosixPath(path)
    return p.parent.name if p.stem in ("_index", "index") and p.parent.name else p.stem


def _sections(text: str):
    """(ruta de encabezados, ancla, [(tipo de bloque, líneas)]) de cada sección."""
    lines = text.split("\n")
    tokens = _md.parse(text)
    used: set[str] = set()
    trail: list[tuple[int, str]] = []
    heading_path = anchor = ""
    start, blocks = 0, []  # blocks: (primera línea, tipo)

    def close(end: int):
        # Cada bloque llega hasta el siguiente: las definiciones de enlaces no generan
        # token y así no se pierden.
        first = [(start, "paragraph_open"), *blocks]
        ends = [line for line, _ in first[1:]] + [end]
        return [
            (kind, lines[a:b])
            for (a, kind), b in zip(first, ends, strict=True)
            if _text(lines[a:b])
        ]

    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            name, slug = _heading(tokens[i + 1], used)  # también niveles 5, 6 y anidados
            level = int(token.tag[1])
            if token.level == 0 and level <= 4:
                yield heading_path, anchor, close(token.map[0])
                trail = [h for h in trail if h[0] < level] + [(level, name)]
                heading_path, anchor = " > ".join(n for _, n in trail if n), slug
                start, blocks = token.map[1], []
                continue
        if token.level == 0 and token.map and token.nesting >= 0:
            blocks.append((token.map[0], token.type))
    yield heading_path, anchor, close(len(lines))


def _heading(inline, used: set[str]) -> tuple[str, str]:
    """Texto visible y ancla, con las reglas de Hugo (autoHeadingIDType: github)."""
    parts = []
    for child in inline.children or []:
        if child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        elif child.type in ("text", "code_inline", "image"):
            parts.append(child.content)
    name = "".join(parts)
    explicit = None
    if attrs := _HEADING_ATTRS.search(name):
        name = name[: attrs.start()]
        explicit = re.search(r"#([^\s.}]+)", attrs[1])
    name = name.strip()
    if explicit:
        slug = explicit[1]
    else:
        # Hugo convierte -- en raya antes de calcular el ancla, y la raya se elimina
        slug = re.sub(r"[^\w\- ]", "", name.replace("--", "–").lower()).replace(" ", "-")
        base, n = slug, 0
        while slug in used:
            n += 1
            slug = f"{base}-{n}"
    used.add(slug)
    return name, slug


def _text(lines: list[str]) -> str:
    return "\n".join(lines).strip("\n").rstrip() if any(x.strip() for x in lines) else ""


def _fits(text: str) -> bool:
    return len(text) <= MAX_CHARS and len(text.split()) <= MAX_WORDS


def _pack(blocks) -> list[str]:
    """Junta bloques enteros hasta el máximo; solo parte los que no caben solos."""
    pieces: list[str] = []
    for kind, lines in blocks:
        text = _text(lines)
        pieces += [text] if _fits(text) else _split(kind, text.split("\n"))
    return _join(pieces, "\n\n")


def _split(kind: str, lines: list[str]) -> list[str]:
    header = ""
    if kind == "table_open":
        candidate = "\n".join(lines[:2])
        # Una cabecera enorme no se repite: no dejaría sitio a las filas
        if len(candidate) <= MAX_CHARS // 2 and len(candidate.split()) <= MAX_WORDS // 2:
            header, lines = candidate + "\n", lines[2:]
    max_words = MAX_WORDS - len(header.split())
    max_chars = MAX_CHARS - len(header)
    short = [piece for line in lines for piece in _split_line(line, max_words, max_chars)]
    return [header + body for body in _join(short, "\n", max_words, max_chars)]


def _split_line(line: str, max_words: int, max_chars: int) -> list[str]:
    if len(line) <= max_chars and len(line.split()) <= max_words:
        return [line]
    words = [w[i : i + max_chars] for w in line.split() for i in range(0, len(w), max_chars)]
    return _join(words, " ", max_words, max_chars)


def _join(
    pieces: list[str], sep: str, max_words: int = MAX_WORDS, max_chars: int = MAX_CHARS
) -> list[str]:
    out: list[str] = []
    current: list[str] = []
    words = chars = 0
    for piece in pieces:
        w, c = len(piece.split()), len(piece) + len(sep)
        if current and (words + w > max_words or chars + c - len(sep) > max_chars):
            out.append(sep.join(current))
            current, words, chars = [], 0, 0
        current.append(piece)
        words, chars = words + w, chars + c
    if current:
        out.append(sep.join(current))
    return [x for x in out if x.strip()]
