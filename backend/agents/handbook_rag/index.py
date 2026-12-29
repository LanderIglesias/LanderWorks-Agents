"""Indexa el manual: descarga, corta, calcula embeddings y carga en Postgres.

python -m backend.agents.handbook_rag.index [--chunking sections|windows] [--sample 5000]
    [--dims 768] [--max-usd 1.0] [--yes]
"""

import argparse
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

from .access import ACCESS_FILE, group_for_path
from .chunker import (
    CHUNKER_VERSION,
    MAX_WORDS,
    WINDOW_OVERLAP,
    WINDOW_WORDS,
    Chunk,
    chunk_markdown,
    lost_shortcodes,
    window_chunks,
)
from .db import connect, replace_index
from .download import PINNED_COMMIT, download
from .embeddings import MODEL, USD_PER_TOKEN, Embedder

DATA_DIR = Path(__file__).with_name("data")
CACHE_FILE = DATA_DIR / "embeddings.sqlite"
CHUNKERS = {"sections": chunk_markdown, "windows": window_chunks}


@dataclass
class Report:
    files: int = 0
    unassigned: list[str] = field(default_factory=list)
    lost: Counter[str] = field(default_factory=Counter)


def load_chunks(content_dir: Path, chunker=chunk_markdown) -> tuple[list[Chunk], Report]:
    chunks, report = [], Report()
    for file in sorted(content_dir.rglob("*.md")):
        if file.is_symlink():  # podría apuntar fuera de content/
            continue
        path = file.relative_to(content_dir).as_posix()
        text = file.read_text(encoding="utf-8", errors="replace")
        report.files += 1
        report.lost += lost_shortcodes(text)
        if group_for_path(path) is None:
            report.unassigned.append(path)
        chunks += chunker(path, text)
    return chunks, report


def sample_chunks(chunks: list[Chunk], n: int) -> list[Chunk]:
    """Muestra reproducible y repartida: los n de menor hash, no las primeras carpetas."""
    return sorted(chunks, key=lambda c: (c.content_hash, c.path, c.ord))[:n]


def index_meta(
    chunking: str, dims: int, chunks: list[Chunk], all_chunks: list[Chunk], sample: int | None
) -> dict:
    meta = {
        "commit": PINNED_COMMIT,
        "model": MODEL,
        "dims": dims,
        "chunking": chunking,
        "chunker_version": CHUNKER_VERSION,
        "max_words": MAX_WORDS,
        # read_text unifica los saltos de línea: mismo hash en Windows y en Linux
        "permissions_sha256": hashlib.sha256(
            ACCESS_FILE.read_text(encoding="utf-8").encode()
        ).hexdigest(),
        "chunks": len(chunks),
        "total_chunks": len(all_chunks),
        "sample": sample,
        "indexed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if chunking == "windows":
        meta |= {"window_words": WINDOW_WORDS, "window_overlap": WINDOW_OVERLAP}
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Indexa el manual de GitLab")
    parser.add_argument("--chunking", choices=CHUNKERS, default="sections")
    parser.add_argument("--sample", type=int, help="indexa solo N fragmentos")
    parser.add_argument("--dims", type=int, default=768)
    parser.add_argument("--max-usd", type=float, default=1.0)
    parser.add_argument("--yes", action="store_true", help="no pide confirmación")
    args = parser.parse_args()
    load_dotenv()
    connect().close()  # si la base no responde, mejor saberlo antes de pagar

    all_chunks, report = load_chunks(download(DATA_DIR / "handbook"), CHUNKERS[args.chunking])
    chunks = sample_chunks(all_chunks, args.sample) if args.sample else all_chunks
    embedder = Embedder(OpenAI(max_retries=8), CACHE_FILE, args.dims, args.max_usd)
    to_pay = embedder.uncached([c.indexed_text for c in chunks])
    estimate = sum(len(t) for t in to_pay) / 4 * USD_PER_TOKEN
    print(f"Archivos: {report.files}. Fragmentos: {len(chunks)} de {len(all_chunks)}")
    print(f"Archivos sin grupo, no los verá nadie: {len(report.unassigned)}", *report.unassigned)
    print(f"Shortcodes perdidos: {report.lost.total()}", dict(report.lost.most_common(10)))
    print(f"Fuera de la caché: {len(to_pay)} textos")
    print(f"Coste estimado: {estimate:.3f} $ como máximo (tope: {args.max_usd} $)")
    if not args.yes and input("¿Continuar? [s/N] ").strip().lower() != "s":
        raise SystemExit("Cancelado")

    try:
        vectors = embedder.embed([c.indexed_text for c in chunks])
    finally:
        print(f"Gastado en esta ejecución: {embedder.spent_usd:.4f} $")
    meta = index_meta(args.chunking, args.dims, chunks, all_chunks, args.sample)
    with connect() as conn:
        replace_index(conn, chunks, vectors, meta)
    print(f"Índice cargado: {len(chunks)} fragmentos a {args.dims} dimensiones")


if __name__ == "__main__":
    main()
