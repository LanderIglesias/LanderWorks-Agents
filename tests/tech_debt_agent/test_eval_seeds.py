"""Generador de repos sembrados y formato de la clave de la evaluación.
Con la semilla provisional solo se comprueba la maquinaria; los mínimos por
familia (xfail) pasan a exigirse con el contenido real."""

import json
import re
import subprocess
from pathlib import Path

import pytest

from backend.agents.tech_debt_agent.eval import build_seeds
from backend.agents.tech_debt_agent.eval.build_seeds import _SECRETS, SEEDS, build_seed

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "backend/agents/tech_debt_agent/eval"


def key():
    return json.loads((EVAL / "answer_key.json").read_text(encoding="utf-8"))


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = {}
    for s in SEEDS:
        d = tmp_path_factory.mktemp(s)
        out[s] = (d, build_seed(s, d))
    return out


def test_build_es_reproducible(built, tmp_path):
    for s in SEEDS:
        assert build_seed(s, tmp_path / s) == built[s][1]


def test_entradas_apuntan_a_lineas_reales(built):
    history = build_seeds.load_history()
    for e in key():
        head = built[e["repo"]][0] / e["file"]
        if head.exists():
            texts = [head.read_text(encoding="utf-8")]
        else:
            texts = [
                build_seeds.render(e["repo"], t)
                for c in history[e["repo"]]
                for p, t in c["files"].items()
                if p == e["file"] and t
            ]
            assert texts, f"{e['id']}: {e['file']} no existe en ningun commit"
        if e["lines"] is not None:
            start, end = e["lines"]
            assert any(1 <= start <= end <= len(t.splitlines()) for t in texts), e["id"]


@pytest.mark.xfail(strict=True, reason="contenido real en la Task 4")
def test_minimos_por_familia():
    k = key()

    def n(kind, fam, repo=None):
        return sum(
            e["kind"] == kind and e["family"] == fam and (repo is None or e["repo"] == repo)
            for e in k
        )

    for fam in range(1, 9):
        for repo in SEEDS:
            if fam not in (1, 3):
                assert n("planted", fam, repo) >= 3, (fam, repo)
            assert n("decoy", fam, repo) >= 2, (fam, repo)
        if fam in (1, 3):
            assert n("planted", fam) >= 3, fam


def test_secreto_solo_en_historial(built):
    joined = ["".join(v) for v in _SECRETS.values()]
    hits = 0
    for e in key():
        if e["kind"] == "planted" and e["family"] == 1:
            repo = built[e["repo"]][0]
            if (repo / e["file"]).exists():
                continue
            log = git(repo, "log", "--all", "-p", "--", e["file"])
            in_log = any(j in log for j in joined)
            in_head = any(
                subprocess.run(
                    ["git", "-C", str(repo), "grep", "-q", "-F", "-e", j, "HEAD"],
                    capture_output=True,
                ).returncode
                == 0
                for j in joined
            )
            if in_log and not in_head:
                hits += 1
    assert hits >= 1


def test_build_ignora_variables_git_del_entorno(built, tmp_path, monkeypatch):
    outer_index = tmp_path / "outer-index"
    monkeypatch.setenv("GIT_INDEX_FILE", str(outer_index))
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "outer.git"))
    for s in SEEDS:
        assert build_seed(s, tmp_path / s) == built[s][1]
    assert not outer_index.exists()
    assert not (tmp_path / "outer.git").exists()


def test_sin_secretos_ni_codigo_literal_en_el_repo():
    seeds = EVAL / "seeds"
    for p in seeds.rglob("*"):
        assert p.suffix not in {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts"}, p
    joined = ["".join(v).encode() for v in _SECRETS.values()]
    for rel in git(ROOT, "ls-files").splitlines():
        p = ROOT / rel
        if p.is_file():
            data = p.read_bytes()
            assert not any(j in data for j in joined), rel
    for p in seeds.rglob("*"):
        if p.is_file():
            assert not any(j in p.read_bytes() for j in joined), p


def test_ids_unicos_y_campos():
    k = key()
    ids = [e["id"] for e in k]
    assert len(ids) == len(set(ids))
    for e in k:
        assert e["repo"] in SEEDS and e["kind"] in ("planted", "decoy")
        assert isinstance(e["family"], int) and 1 <= e["family"] <= 8
        assert e["file"] and e["what"]
        assert e["lines"] is None or (len(e["lines"]) == 2 and 1 <= e["lines"][0] <= e["lines"][1])
        prefix = e["repo"].split("-")[1]
        tail = "d\\d+" if e["kind"] == "decoy" else r"\d{2}"
        assert re.fullmatch(f"{prefix}-{e['family']:02d}-{tail}", e["id"]), e["id"]
        if e["kind"] == "planted":
            assert e["detector"] in ("tool", "llm"), e["id"]
