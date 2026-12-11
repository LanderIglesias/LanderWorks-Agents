"""Reordena los primeros resultados con un cross-encoder local. Solo para la evaluación:
no cabe en Render, la demo no lo usa."""

from collections.abc import Callable

from .search import Hit

RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
RERANK_DEPTH = 30

Scorer = Callable[[list[tuple[str, str]]], list[float]]


def rerank(question: str, hits: list[Hit], score: Scorer) -> list[Hit]:
    """Ordena por puntuación descendente; en un empate gana el orden previo (sort estable)."""
    # Mismo texto que se indexó (Chunk.indexed_text)
    pairs = [(question, f"{h.title}\n{h.heading_path}\n{h.body}") for h in hits]
    scores = score(pairs) if pairs else []
    if len(scores) != len(hits):
        raise ValueError(f"{len(scores)} puntuaciones para {len(hits)} resultados")
    order = sorted(range(len(hits)), key=lambda i: -scores[i])
    return [hits[i] for i in order]


def cross_encoder_scorer() -> Scorer:
    """Carga el modelo en la GPU. Sin CUDA falla: en CPU las latencias no serían comparables."""
    import torch  # requirements-eval.txt: la demo no lo instala

    if not torch.cuda.is_available():
        raise RuntimeError("El reordenado necesita CUDA y torch no ve ninguna GPU")
    from sentence_transformers import CrossEncoder

    # fp16: 3,5 veces más rápido que fp32 con el mismo orden en la prueba del ledger (Task 6)
    model = CrossEncoder(RERANK_MODEL, device="cuda", model_kwargs={"torch_dtype": torch.float16})
    return lambda pairs: [float(s) for s in model.predict(pairs, batch_size=RERANK_DEPTH)]
