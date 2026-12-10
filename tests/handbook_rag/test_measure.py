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


def test_score_counts_only_top_k():
    from backend.agents.handbook_rag.measure import score

    result = score([1, None, 2, 9])
    assert result["hit"] == 0.5
    assert result["mrr"] == pytest.approx(0.375)


def test_probes_are_valid():
    from backend.agents.handbook_rag.access import group_for_path, groups_for_role
    from backend.agents.handbook_rag.measure import load_probes

    probes = load_probes()
    assert len(probes) == 20
    assert {p["kind"] for p in probes} == {"common", "rare"}
    assert sum(p["kind"] == "common" for p in probes) == 10
    assert sum(p["paraphrased"] for p in probes) >= 10
    for p in probes:
        assert p["question"] and p["quote"] and p["path"].endswith(".md")
        assert group_for_path(p["path"]) in groups_for_role(p["role"]), p


PAGE = '<h2 id="scope">Scope</h2><h2 id="new-name">How we work</h2>'


@pytest.mark.parametrize(
    "anchor,heading,status",
    [
        ("scope", "Scope", "ok"),
        ("how-we-work", "How we work", "wrong_anchor"),  # el título sigue: la regla falla
        ("gone", "Gone section", "changed"),  # el título ya no está: cambió después
    ],
)
def test_anchor_status(anchor, heading, status):
    from backend.agents.handbook_rag.measure import anchor_status

    assert anchor_status(PAGE, anchor, heading) == status
