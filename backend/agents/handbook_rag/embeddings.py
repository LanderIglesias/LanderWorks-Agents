"""Embeddings de OpenAI con caché en disco y tope de gasto por ejecución."""

import hashlib
import sqlite3
from array import array
from contextlib import closing
from pathlib import Path

MODEL = "text-embedding-3-small"
USD_PER_TOKEN = 0.02 / 1_000_000
BATCH = 100


class BudgetExceeded(RuntimeError):
    pass


class Embedder:
    def __init__(self, client, cache_path: Path, dims: int = 768, max_usd: float = 1.0):
        self.client, self.cache_path = client, cache_path
        self.dims, self.max_usd = dims, max_usd
        self.spent_usd = 0.0
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS embeddings (model TEXT, dims INT, sha256 TEXT,"
                " vector BLOB NOT NULL, PRIMARY KEY (model, dims, sha256)) WITHOUT ROWID"
            )

    def embed(self, texts: list[str]) -> list[list[float]]:
        # ponytail: todos los vectores en memoria (~1,5 GB con 61.000). Si molesta, que
        # replace_index los lea de la caché por lotes.
        keys = [hashlib.sha256(t.encode()).hexdigest() for t in texts]
        with closing(self._open()) as db:
            found = {key: v for key in dict.fromkeys(keys) if (v := self._read(db, key))}
            missing = {k: t for k, t in zip(keys, texts, strict=True) if k not in found}
            pending = list(missing.items())
            for i in range(0, len(pending), BATCH):
                batch = pending[i : i + BATCH]
                self._request(db, batch)
                found |= {key: self._read(db, key) for key, _ in batch}
        return [found[key] for key in keys]

    def uncached(self, texts: list[str]) -> list[str]:
        """Textos distintos que habría que pagar: los demás ya están en la caché."""
        with closing(self._open()) as db:
            return [
                t
                for t in dict.fromkeys(texts)
                if not db.execute(
                    "SELECT 1 FROM embeddings WHERE model = ? AND dims = ? AND sha256 = ?",
                    (MODEL, self.dims, hashlib.sha256(t.encode()).hexdigest()),
                ).fetchone()
            ]

    def _request(self, db: sqlite3.Connection, batch: list[tuple[str, str]]) -> None:
        if self.spent_usd >= self.max_usd:
            raise BudgetExceeded(
                f"Gastados {self.spent_usd:.4f} $ de {self.max_usd} $. Lo pagado está en la caché."
            )
        response = self.client.embeddings.create(
            model=MODEL, input=[text for _, text in batch], dimensions=self.dims
        )
        self.spent_usd += response.usage.total_tokens * USD_PER_TOKEN
        with db:  # se guarda cada lote: un corte posterior no obliga a pagarlo otra vez
            db.executemany(
                "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?, ?)",
                [
                    (MODEL, self.dims, batch[d.index][0], array("f", d.embedding).tobytes())
                    for d in response.data
                ],
            )

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.cache_path)

    def _read(self, db: sqlite3.Connection, key: str) -> list[float] | None:
        row = db.execute(
            "SELECT vector FROM embeddings WHERE model = ? AND dims = ? AND sha256 = ?",
            (MODEL, self.dims, key),
        ).fetchone()
        return array("f", row[0]).tolist() if row else None
