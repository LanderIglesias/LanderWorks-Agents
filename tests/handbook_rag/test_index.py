import pytest

from backend.agents.handbook_rag.chunker import Chunk, window_chunks
from backend.agents.handbook_rag.index import index_meta, load_chunks, sample_chunks


def write(root, path, text="## A\n\ntext\n"):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def test_load_chunks_reports_unassigned_folder(tmp_path):
    write(tmp_path, "handbook/support/a.md", "## A\n\nñ {{< include x >}}\n")
    write(tmp_path, "handbook/nueva/b.md")
    chunks, report = load_chunks(tmp_path)
    assert report.files == 2
    assert report.unassigned == ["handbook/nueva/b.md"]
    assert report.lost == {"include": 1}
    assert [c.path for c in chunks] == ["handbook/nueva/b.md", "handbook/support/a.md"]
    assert chunks[1].body == "ñ"


def test_load_chunks_skips_symlinks(tmp_path):
    secret = write(tmp_path / "outside", "secret.md")
    real = write(tmp_path / "content", "handbook/support/a.md")
    try:
        (real.parent / "link.md").symlink_to(secret)
    except OSError:
        pytest.skip("Windows no permite crear enlaces simbólicos sin privilegios")
    chunks, _ = load_chunks(tmp_path / "content")
    assert {c.path for c in chunks} == {"handbook/support/a.md"}


def test_sample_is_spread_and_stable():
    chunks = [
        Chunk(f"handbook/f{f}/a.md", i, "T", "H", "h", f"{f} {i}")
        for f in range(10)
        for i in range(100)
    ]
    sample = sample_chunks(chunks, 200)
    assert len(sample) == 200
    assert sample == sample_chunks(chunks[::-1], 200)
    assert {c.path for c in sample} == {c.path for c in chunks}


def test_load_chunks_with_windows(tmp_path):
    write(tmp_path, "handbook/support/a.md", "## A\n\none two\n")
    write(tmp_path, "handbook/support/b.md", "## B\n\nthree\n")
    chunks, _ = load_chunks(tmp_path, window_chunks)
    assert [(c.path, c.body) for c in chunks] == [
        ("handbook/support/a.md", "one two"),
        ("handbook/support/b.md", "three"),
    ]


def test_index_meta_records_chunking():
    one = [Chunk("handbook/a.md", 0, "T", "H", "h", "x")]
    meta = index_meta("windows", 768, one, one + one, None)
    assert meta["chunking"] == "windows"
    assert (meta["window_words"], meta["window_overlap"]) == (500, 50)
    assert (meta["dims"], meta["chunks"], meta["total_chunks"]) == (768, 1, 2)
    sections = index_meta("sections", 768, one, one, None)
    assert sections["chunking"] == "sections" and "window_words" not in sections
