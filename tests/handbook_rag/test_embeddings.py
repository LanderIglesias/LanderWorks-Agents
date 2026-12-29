from types import SimpleNamespace

import pytest

from backend.agents.handbook_rag.embeddings import BudgetExceeded, Embedder


class FakeClient:
    """Imita client.embeddings.create: el vector identifica al texto y a la dimensión."""

    def __init__(self, fail_on_call=None, tokens=10):
        self.calls: list[list[str]] = []
        self.fail_on_call, self.tokens = fail_on_call, tokens
        self.embeddings = self

    def create(self, *, model, input, dimensions):
        if len(self.calls) + 1 == self.fail_on_call:
            raise ConnectionError("red caída")
        self.calls.append(list(input))
        data = [
            SimpleNamespace(index=i, embedding=[float(t[1:]), float(dimensions)])
            for i, t in enumerate(input)
        ]
        # La API identifica cada vector por index: el orden de llegada no se da por hecho
        return SimpleNamespace(data=data[::-1], usage=SimpleNamespace(total_tokens=self.tokens))


def texts(n):
    return [f"t{i}" for i in range(n)]


def test_cache_avoids_paying_twice(tmp_path):
    first = Embedder(FakeClient(), tmp_path / "c.sqlite").embed(texts(3))
    client = FakeClient()
    second = Embedder(client, tmp_path / "c.sqlite").embed(texts(3)[::-1])
    assert client.calls == []
    assert first == [[0.0, 768.0], [1.0, 768.0], [2.0, 768.0]]
    assert second == first[::-1]


def test_repeated_text_is_paid_once(tmp_path):
    client = FakeClient()
    assert len(Embedder(client, tmp_path / "c.sqlite").embed(["t1", "t1", "t2"])) == 3
    assert client.calls == [["t1", "t2"]]


def test_cache_key_includes_dims(tmp_path):
    Embedder(FakeClient(), tmp_path / "c.sqlite").embed(texts(3))
    client = FakeClient()
    vectors = Embedder(client, tmp_path / "c.sqlite", dims=512).embed(texts(3))
    assert len(client.calls) == 1 and vectors[0] == [0.0, 512.0]


def test_failure_keeps_paid_batches(tmp_path):
    with pytest.raises(ConnectionError):
        Embedder(FakeClient(fail_on_call=3), tmp_path / "c.sqlite").embed(texts(250))
    client = FakeClient()
    Embedder(client, tmp_path / "c.sqlite").embed(texts(250))
    assert client.calls == [texts(250)[200:]]


def test_budget_stops_before_next_batch(tmp_path):
    client = FakeClient(tokens=1_000_000)  # 0,02 $ por lote
    embedder = Embedder(client, tmp_path / "c.sqlite", max_usd=0.02)
    with pytest.raises(BudgetExceeded):
        embedder.embed(texts(200))
    assert len(client.calls) == 1
    assert embedder.spent_usd == pytest.approx(0.02)
    retry = FakeClient()
    Embedder(retry, tmp_path / "c.sqlite").embed(texts(200))
    assert retry.calls == [texts(200)[100:]]


def test_uncached_lists_only_unpaid_texts_once(tmp_path):
    client = FakeClient()
    embedder = Embedder(client, tmp_path / "c.sqlite")
    embedder.embed(texts(2))
    assert embedder.uncached([*texts(3), "t2", "new", "new"]) == [texts(3)[2], "new"]
    assert Embedder(client, tmp_path / "c.sqlite", dims=512).uncached(texts(1)) == texts(1)
