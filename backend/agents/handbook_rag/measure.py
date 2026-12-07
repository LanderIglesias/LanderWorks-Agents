"""Mediciones con las que se deciden los parámetros. Escribe JSON en results/.

python -m backend.agents.handbook_rag.measure space
"""

import argparse
import json
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from .db import connect, read_meta

RESULTS_DIR = Path(__file__).with_name("results")
MAX_MB = 700  # Neon gratis da 1 GB: el resto es margen para la caché y las actualizaciones
MB = 2**20


def project_mb(sample_bytes: int, sample_n: int, total_n: int) -> float:
    return sample_bytes / sample_n * total_n / MB


def choose_dims(projected_mb: float) -> int:
    return 768 if projected_mb <= MAX_MB else 512


def space(conn: psycopg.Connection) -> dict:
    """Tamaño real de las tablas de búsqueda, con TOAST e índices, y su proyección."""
    meta = read_meta(conn)
    heap, toast, tsv, unique, pkey, lexemes, total = conn.execute(
        "SELECT pg_relation_size('chunks'),"
        " pg_table_size('chunks') - pg_relation_size('chunks'),"
        " pg_relation_size('chunks_tsv'), pg_relation_size('chunks_path_ord_key'),"
        " pg_relation_size('chunks_pkey'), pg_total_relation_size('lexeme_df'),"
        " pg_total_relation_size('chunks') + pg_total_relation_size('lexeme_df')"
    ).fetchone()
    known = heap + toast + tsv + unique + pkey + lexemes
    parts = {
        "chunks_table": heap,
        "chunks_toast_and_maps": toast,
        "index_tsv": tsv,
        "index_path_ord": unique,
        "index_id": pkey,
        "index_other": total - known,  # HNSW, si se añade
        "lexeme_df": lexemes,
    }
    projected = project_mb(total, meta["chunks"], meta["total_chunks"])
    return {
        "total_mb": round(total / MB, 3),
        "projected_mb": round(projected, 2),
        "limit_mb": MAX_MB,
        "fits": projected <= MAX_MB,
        "dims_to_use": choose_dims(projected) if meta["dims"] == 768 else meta["dims"],
        "breakdown_mb": {name: round(size / MB, 3) for name, size in parts.items()},
        "index_meta": meta,
    }


def write_result(name: str, result: dict) -> None:
    RESULTS_DIR.mkdir(exist_ok=True)
    text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    (RESULTS_DIR / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
    print(text, f"→ results/{name}.json", sep="")


def main() -> None:
    parser = argparse.ArgumentParser(description="Mide el índice cargado")
    parser.add_argument("command", choices=["space"])
    parser.parse_args()
    load_dotenv()
    with connect() as conn:
        result = space(conn)
        meta = result["index_meta"]
        write_result(f"space_{meta['dims']}_{meta['chunks']}", result)


if __name__ == "__main__":
    main()
