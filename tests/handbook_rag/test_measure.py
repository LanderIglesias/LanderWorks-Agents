import pytest

from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.db import replace_index
from backend.agents.handbook_rag.measure import choose_dims, project_mb, space


def test_project_mb():
    assert project_mb(50 * 2**20, 5000, 61000) == pytest.approx(610)


def test_choose_dims():
    assert choose_dims(700) == 768
    assert choose_dims(700.1) == 512


def test_space_adds_up_and_projects(conn):
    meta = {"dims": 768, "chunks": 2, "total_chunks": 20}
    chunks = [Chunk("handbook/support/a.md", i, "T", "", "", f"word {i}") for i in range(2)]
    replace_index(conn, chunks, [[1.0] * 768] * 2, meta)
    result = space(conn)
    assert result["total_mb"] == pytest.approx(sum(result["breakdown_mb"].values()), abs=0.01)
    assert result["projected_mb"] == pytest.approx(result["total_mb"] * 10, abs=0.1)
    assert result["index_meta"] == meta
