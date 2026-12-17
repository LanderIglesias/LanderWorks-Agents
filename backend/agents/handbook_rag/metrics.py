"""Métricas de búsqueda por pregunta e intervalos bootstrap. Sin E/S."""

import random
from statistics import fmean

from .evalset import Evidence, Question, is_hit


def first_rank(results: list[tuple[str, str]], part: list[Evidence]) -> int | None:
    """Posición (desde 1) del primer resultado que contiene alguna evidencia de la parte."""
    for rank, (path, body) in enumerate(results, 1):
        if any(is_hit(path, body, ev) for ev in part):
            return rank
    return None


def question_scores(results: list[tuple[str, str]], q: Question) -> dict:
    ranks = [first_rank(results, part) for part in q.parts]
    found = [r for r in ranks if r is not None]
    best = min(found, default=None)
    scores = {
        "hit8": int(best is not None and best <= 8),
        "rr10": 1 / best if best is not None and best <= 10 else 0,
    }
    if q.type == "comparative":
        scores["full8"] = int(len(found) == len(ranks) and max(found) <= 8)
    return scores


def bootstrap_ci(values: list[float], *, n: int = 10_000, seed: int = 0) -> tuple[float, float]:
    """Intervalo del 95 % por percentiles, remuestreando preguntas."""
    rng = random.Random(seed)
    k = len(values)
    means = sorted(fmean(values[rng.randrange(k)] for _ in range(k)) for _ in range(n))
    last = n - 1
    return means[round(0.025 * last)], means[round(0.975 * last)]


def paired_diff(a: list[float], b: list[float], *, n: int = 10_000, seed: int = 0) -> dict:
    """Diferencia media a - b con intervalo del 95 %; a y b se remuestrean con los mismos índices."""
    if len(a) != len(b):
        raise ValueError(f"Listas de distinto tamaño: {len(a)} y {len(b)}")
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    lo, hi = bootstrap_ci(diffs, n=n, seed=seed)
    verdict = "mejora" if lo > 0 else "empeora" if hi < 0 else "sin diferencia demostrable"
    return {"mean": fmean(diffs), "lo": lo, "hi": hi, "verdict": verdict}
