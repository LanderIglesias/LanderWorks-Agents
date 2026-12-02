"""Orquestador del modo PR con dobles: análisis, clon, docker, keyproxy y GitHub falsos.

CostGuard y gitleaks son los reales (la puerta de secretos se salta sin gitleaks).
"""

import json
import shutil
import sqlite3
import subprocess
import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from backend.agents.tech_debt_agent.fix.config import FixConfig, FixError
from backend.agents.tech_debt_agent.fix.pr_body import REVIEW_NOTICE
from backend.agents.tech_debt_agent.fix.runner import SECRET_PROPOSAL, FixDeps, run_fix
from backend.agents.tech_debt_agent.fix.sandbox import SandboxError
from backend.agents.tech_debt_agent.repo_fetcher import RepoMeta

URL = "https://github.com/ana/demo"
ID = ["-c", "user.name=t", "-c", "user.email=t@t"]
# Partido en dos para que el gitleaks del pre-commit de este repo no lo marque.
FAKE = "Zq8Rk2Lm5Np7Vx3T" + "y6Bw9Cd4Fg1Hj0Kp"
F = {"severity": "low", "title": "print()", "file": "a.py", "line_start": 1, "family": 6}
PLAN = {
    "batches": [
        {"id": 1, "mode": "auto", "family": 6, "findings": [F]},
        {"id": 2, "mode": "auto", "family": 4, "findings": [F]},
        {"id": 3, "mode": "confirm", "family": 2, "findings": [F]},
    ]
}
HAPPY = {
    "1": {"status": "applied", "note": ""},
    "2": {"status": "applied", "note": ""},
    "3": {"status": "skipped", "note": "parametrizar la consulta"},
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *ID, *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def agent(commits=(), progress=HAPPY, proposals=None, state=True):
    """Doble de la fase agent: commits (lote, archivo, contenido) y volcado a /out."""

    def run(work: Path, out: Path) -> None:
        base = git(work, "rev-parse", "HEAD")
        for lote, rel, content in commits:
            p = work / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
            git(work, "add", "-A")
            subject = f"fix(senior-cleanup): lote {lote} · x" if lote else "otro commit"
            git(work, "commit", "-qm", subject)
        git(work, "format-patch", "-q", f"{base}..HEAD", "-o", str(out / "patches"))
        if state:
            (out / "plan.json").write_text(json.dumps(PLAN))
            (out / "progress.json").write_text(json.dumps({"batches": progress}))
        for n, text in (proposals or {}).items():
            (out / "proposals").mkdir(exist_ok=True)
            (out / "proposals" / f"{n}.md").write_text(text)

    return run


GOOD = agent([(1, "a.py", "x = 2\n"), (2, "b.py", "y = 1\n")], proposals={3: "Usa ?."})


def mount(args: list[str], target: str) -> Path:
    i = args.index(next(a for a in args if a.endswith(f":{target}")))
    return Path(args[i].rsplit(":", 1)[0])


class World:
    def __init__(self, tmp_path: Path):
        self.origin = tmp_path / "origin"
        self.origin.mkdir()
        git(self.origin, "init", "-q", "-b", "main")
        (self.origin / "a.py").write_text("x = 1\n")
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-qm", "init")
        self.sha = git(self.origin, "rev-parse", "HEAD")
        self.cfg = FixConfig(
            token="ghp_" + "TOKEN",
            allowlist=frozenset({"ana/demo"}),
            db_path=tmp_path / "fix.sqlite3",
            keyproxy_token="adm",
        )
        self.agent = GOOD
        self.report_sha = self.sha
        self.open_pr = None
        self.usage: float | Exception = 0.42
        self.phase_error: Exception | None = None
        self.calls: list = []
        self.events: list[dict] = []
        self.work: Path | None = None

    def deps(self) -> FixDeps:
        def analyze(url, cancel, emit):
            self.calls.append("analyze")
            return {"repo": "ana/demo", "head_sha": self.report_sha, "score": 50}, True

        def clone(meta, dest, cancel):
            git(
                dest.parent, "-c", "core.autocrlf=false", "clone", "-q", str(self.origin), str(dest)
            )

        def run_phase(args, name, timeout_s, cancel, work):
            phase = args[-1]
            self.calls.append(phase)
            self.work = work
            if phase == "agent":
                if self.phase_error:
                    raise self.phase_error
                self.agent(work, mount(args, "/out"))
            return 0

        def usage():
            if isinstance(self.usage, Exception):
                raise self.usage
            return self.usage

        def push(pristine, branch, token, now):
            self.calls.append(("push", branch, git(pristine, "log", "--format=%s", "main..HEAD")))
            return branch

        def open_pr(owner, repo, head, base, title, body, token):
            self.calls.append(("pr", head, base, title, body))
            return f"https://github.com/{owner}/{repo}/pull/7"

        return FixDeps(
            repo_meta=lambda owner, repo: RepoMeta(owner, repo, 1, "main", self.sha),
            find_open_pr=lambda owner, repo, sha7, token: self.open_pr,
            analyze=analyze,
            clone=clone,
            run_phase=run_phase,
            keyproxy_reset=lambda cap: self.calls.append(("reset", cap)),
            keyproxy_usage=usage,
            push_branch=push,
            open_or_get_pr=open_pr,
            now=lambda: datetime(2026, 11, 30, 10, 0, 0),
        )

    def run(self, cancel: threading.Event | None = None) -> dict:
        return run_fix(self.cfg, URL, cancel or threading.Event(), self.events.append, self.deps())

    def settled(self) -> list[float]:
        with sqlite3.connect(self.cfg.db_path) as conn:
            return [r[0] for r in conn.execute("SELECT settled_usd FROM reservations")]

    def pushed(self) -> bool:
        return any(isinstance(c, tuple) and c[0] == "push" for c in self.calls)

    def temp_root(self) -> Path:
        return self.work.parent


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


needs_gitleaks = pytest.mark.skipif(
    shutil.which("gitleaks") is None, reason="gitleaks no instalado"
)


@needs_gitleaks
def test_camino_feliz_abre_pr(w):
    res = w.run()
    branch = f"senior-cleanup/{w.sha[:7]}"
    assert res["pr_url"] == "https://github.com/ana/demo/pull/7"
    assert res["branch"] == branch
    steps = list(dict.fromkeys(e["step"] for e in w.events))
    assert steps == [
        "allowlist", "analyze", "clone", "install", "agent",
        "validate", "apply", "secrets_scan", "push", "pr",
    ]  # fmt: skip
    assert ("reset", 2.0) in w.calls
    push = next(c for c in w.calls if c[0] == "push")
    assert push[1] == branch and push[2].count("lote") == 2
    _, head, base, title, body = next(c for c in w.calls if c[0] == "pr")
    assert (head, base) == (branch, "main")
    assert REVIEW_NOTICE in body and "Usa ?." in body
    assert w.settled() == [0.42]
    assert not w.temp_root().exists()


def test_pr_abierto_se_reutiliza_sin_push(w):
    w.open_pr = "https://github.com/ana/demo/pull/3"
    res = w.run()
    assert res["pr_url"] == w.open_pr
    assert w.calls == [] and not w.cfg.db_path.exists()  # ni reserva ni contenedores


def test_head_distinto_del_informe_aborta(w):
    w.report_sha = "0" * 40
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 409
    assert "install" not in w.calls
    assert w.settled() == [0]  # release


def test_contenedor_sin_salida_no_abre_pr_y_cobra_reserva(w):
    w.agent = agent(state=False)
    res = w.run()
    assert res["pr_url"] is None and res["branch"] is None
    assert res["summary"]
    assert not w.pushed()
    assert w.settled() == [2.0]


def test_sin_commits_no_abre_pr(w):
    w.agent = agent(
        progress={"1": {"status": "reverted"}, "2": {"status": "reverted"}, "3": HAPPY["3"]},
        proposals={3: "Usa ?."},
    )
    res = w.run()
    assert res["pr_url"] is None
    assert "1 propuesta" in res["summary"]
    assert not w.pushed()
    assert w.settled() == [0.42]


@needs_gitleaks
def test_secreto_en_parche_bloquea_push(w):
    w.agent = agent([(1, "cfg.py", f'api_key = "{FAKE}"\n'), (2, "b.py", "y = 1\n")])
    with pytest.raises(FixError) as e:
        w.run()
    assert "cfg.py" in e.value.message and "generic-api-key" in e.value.message
    assert FAKE not in e.value.message
    assert not w.pushed()


@needs_gitleaks
def test_secreto_en_propuesta_se_omite_y_abre_pr(w):
    # Prueba en seco real: el diff de la propuesta copió el secreto entero.
    w.agent = agent(
        [(1, "a.py", "x = 2\n"), (2, "b.py", "y = 1\n")],
        proposals={3: f'-api_key = "{FAKE}"\n+api_key = env()'},
    )
    res = w.run()
    assert res["pr_url"]
    body = next(c for c in w.calls if c[0] == "pr")[4]
    assert SECRET_PROPOSAL in body and FAKE not in body


def test_parche_prohibido_bloquea(w):
    w.agent = agent([(1, ".github/workflows/x.yml", "on: push\n"), (2, "b.py", "y = 1\n")])
    with pytest.raises(FixError) as e:
        w.run()
    assert ".github" in e.value.message
    assert not w.pushed()


@pytest.mark.parametrize(
    "commits, progress",
    [
        # Bug 4 de la prueba real: lote aplicado en parte y marcado skipped.
        ([(1, "a.py", "x = 2\n"), (2, "b.py", "y = 1\n")], {**HAPPY, "2": {"status": "skipped"}}),
        # applied sin commit
        ([(1, "a.py", "x = 2\n")], HAPPY),
        # commit que no es de ningún lote
        ([(1, "a.py", "x = 2\n"), (2, "b.py", "y\n"), (None, "c.py", "z\n")], HAPPY),
    ],
    ids=["skipped_con_commit", "applied_sin_commit", "commit_ajeno"],
)
def test_progreso_que_no_cuadra_con_los_parches_bloquea(w, commits, progress):
    w.agent = agent(commits, progress)
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 502
    assert not w.pushed()
    assert w.settled() == [0.42]


def test_cancelacion_propaga_y_limpia(w):
    w.phase_error = SandboxError("cancelled")
    with pytest.raises(FixError):
        w.run()
    assert not w.temp_root().exists()
    # Fase del agente cortada: keyproxy puede no haber sumado la petición en vuelo.
    assert w.settled() == [2.0]


def test_usage_ilegible_cobra_reserva(w):
    w.phase_error = SandboxError("timeout")
    w.usage = RuntimeError("keyproxy caído")
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 504
    assert w.settled() == [2.0]


def test_presupuesto_agotado_429(w):
    w.cfg = replace(w.cfg, monthly_budget_eur=0.5)
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 429
    assert "analyze" not in w.calls


def test_repo_fuera_de_la_lista_403(w):
    w.cfg = replace(w.cfg, allowlist=frozenset({"otra/cosa"}))
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 403 and w.calls == []


def _with_extra(extra):
    """El agente bueno, y después `extra(out, root)` deja algo raro en /out."""

    def run(work: Path, out: Path) -> None:
        GOOD(work, out)
        extra(out, out.parent)

    return run


def _symlink(out: Path, root: Path) -> None:
    (root / "secreto.txt").write_text("DUMMY_HOST_SECRET")
    try:
        (out / "proposals" / "9.md").symlink_to("../../secreto.txt")
    except OSError:
        pytest.skip("este sistema no deja crear symlinks sin privilegios")


def _hardlink(out: Path, root: Path) -> None:
    (root / "secreto.txt").write_text("DUMMY_HOST_SECRET")
    import os

    os.link(root / "secreto.txt", out / "proposals" / "9.md")


def _big(out: Path, root: Path) -> None:
    (out / "proposals" / "9.md").write_bytes(b"x" * 1_000_001)


@pytest.mark.parametrize(
    "extra, msg",
    [(_symlink, "enlace"), (_hardlink, "archivo especial"), (_big, "1 MB")],
    ids=["symlink", "hardlink", "grande"],
)
def test_salida_rara_en_out_bloquea_sin_leerla(w, extra, msg):
    w.agent = _with_extra(extra)
    with pytest.raises(FixError) as e:
        w.run()
    assert e.value.status == 502 and msg in e.value.message
    assert "DUMMY_HOST_SECRET" not in e.value.message
    assert not w.pushed()
    assert w.settled() == [0.42]


@needs_gitleaks
def test_titulo_del_pr_en_plural(w):
    w.run()
    title = next(c for c in w.calls if c[0] == "pr")[3]
    assert title.startswith("senior-cleanup: 2 lotes automáticos · ")


@needs_gitleaks
def test_salida_del_agente_fuera_del_plan_no_cuenta_ni_rompe(w):
    # "²".isdigit() es True pero int("²") falla; el lote 99 no está en el plan.
    NL = chr(10)
    progress = {**HAPPY, "99": {"status": "applied", "note": ""}}
    w.agent = agent(
        [(1, "a.py", "x = 2" + NL), (2, "b.py", "y = 1" + NL)],
        progress=progress,
        proposals={3: "Usa ?.", "²": "raro"},
    )
    res = w.run()
    assert res["summary"].startswith("2 lotes aplicados en 2 commits")
    assert "1 propuesta" in res["summary"]


def test_keyproxy_que_rechaza_el_token_da_un_error_claro(w, monkeypatch):
    from backend.agents.tech_debt_agent.fix import runner

    def rejected(url, **kw):
        return runner.httpx.Response(403, request=runner.httpx.Request("POST", url))

    monkeypatch.setattr(runner.httpx, "post", rejected)
    with pytest.raises(FixError) as e:
        runner.real_deps(w.cfg).keyproxy_reset(2.0)
    assert e.value.status == 503 and "KEYPROXY_ADMIN_TOKEN" in e.value.message
