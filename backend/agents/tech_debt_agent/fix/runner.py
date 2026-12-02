"""runner.py — orquestador del modo PR: análisis, sandbox, parches, puertas y PR.

Todo lo externo entra por FixDeps para poder probar el flujo sin Docker ni GitHub.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import httpx

from ..cost_guard import CostGuard, LimitExceeded
from ..repo_fetcher import FetchError, RepoMeta, _rmtree, clone_repo, get_repo_meta
from ..tools import Cancelled, ToolUnavailable
from . import github, sandbox
from .config import FixConfig, FixError, check_repo
from .patches import PatchRejected, _git, apply_patches, validate_patches
from .pr_body import _n, batch_commits, build_pr_body
from .scrub import scrub
from .secrets_gate import leaks_in_commits, leaks_in_text

logger = logging.getLogger(__name__)

_WITH_COMMIT = ("applied", "kept_red")
MAX_OUT_FILE = 1_000_000
_SANDBOX_ERRORS = {
    "cancelled": (500, "Ejecución cancelada"),
    "timeout": (504, "El agente tardó demasiado y se ha detenido"),
    "too_big": (413, "El repositorio creció demasiado durante la ejecución"),
}


@dataclass
class FixDeps:
    repo_meta: Callable[[str, str], RepoMeta]
    find_open_pr: Callable[[str, str, str, str], str | None]  # owner, repo, sha7, token
    analyze: Callable[[str, threading.Event, Callable[[dict], None]], tuple[dict, bool]]
    clone: Callable[[RepoMeta, Path, threading.Event], None]
    run_phase: Callable[[list[str], str, float, threading.Event, Path], int]
    keyproxy_reset: Callable[[float], None]
    keyproxy_usage: Callable[[], float]
    push_branch: Callable[[Path, str, str, datetime], str]
    # owner, repo, head, base, title, body, token
    open_or_get_pr: Callable[[str, str, str, str, str, str, str], str]
    now: Callable[[], datetime]


def real_deps(cfg: FixConfig) -> FixDeps:
    admin = {"X-Admin-Token": cfg.keyproxy_token}

    def analyze(url, cancel, emit):
        from ..api import ApiError, _analyze  # tarde: api arrastra FastAPI y el limitador

        try:
            return _analyze(url, cancel, emit)
        except ApiError as e:
            raise FixError(e.status, e.message) from None

    def keyproxy_reset(cap: float) -> None:
        try:
            httpx.post(
                f"{cfg.keyproxy_admin}/reset", json={"cap_usd": cap}, headers=admin, timeout=10
            ).raise_for_status()
        except httpx.HTTPError:
            raise FixError(
                503, "keyproxy no responde o no acepta KEYPROXY_ADMIN_TOKEN; recrea el contenedor"
            ) from None

    def keyproxy_usage() -> float:
        resp = httpx.get(f"{cfg.keyproxy_admin}/usage", headers=admin, timeout=10)
        return float(resp.raise_for_status().json()["spent_usd"])

    def find_open_pr(owner, repo, sha7, token):
        with httpx.Client() as client:
            return github.find_open_pr(client, owner, repo, sha7, token)

    def open_or_get_pr(owner, repo, head, base, title, body, token):
        with httpx.Client() as client:
            return github.open_or_get_pr(client, owner, repo, head, base, title, body, token)

    return FixDeps(
        repo_meta=get_repo_meta,
        find_open_pr=find_open_pr,
        analyze=analyze,
        clone=clone_repo,
        run_phase=sandbox.run_phase,
        keyproxy_reset=keyproxy_reset,
        keyproxy_usage=keyproxy_usage,
        push_branch=github.push_branch,
        open_or_get_pr=open_or_get_pr,
        now=datetime.now,
    )


SECRET_PROPOSAL = (
    "Propuesta omitida: contenía un posible secreto. Revísala en la demo y rota la credencial."
)


def _fail(status: int, message: str) -> FixError:
    return FixError(status, scrub(message))


def _check_out(out: Path) -> None:
    """/out lo escribe el contenedor: un enlace haría que el host leyera (y publicara) otro archivo."""
    for root, dirs, files in os.walk(out):  # no entra en enlaces a carpetas
        for name in dirs + files:
            path = os.path.join(root, name)
            rel = Path(path).relative_to(out).as_posix()
            st = os.lstat(path)
            if os.path.islink(path) or os.path.isjunction(path):
                raise _fail(502, f"El agente dejó un enlace en /out ({rel}); no se abre PR")
            if name in dirs:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise _fail(
                    502, f"El agente dejó un archivo especial en /out ({rel}); no se abre PR"
                )
            if st.st_size > MAX_OUT_FILE:
                raise _fail(502, f"El agente dejó un archivo de más de 1 MB en /out ({rel})")


def _read_proposals(folder: Path) -> dict[int, str]:
    if not folder.is_dir():
        return {}
    return {
        int(p.stem): p.read_text(encoding="utf-8", errors="replace")
        for p in folder.glob("*.md")
        if p.stem.isascii() and p.stem.isdigit()  # "²".isdigit() es True e int("²") falla
    }


def _check_progress(plan: dict, progress: dict, log: list[tuple[str, str]]) -> dict[int, str]:
    """No fiarse de progress.json: cada commit es de un lote applied/kept_red y viceversa."""
    commits = batch_commits(log)
    if len(commits) != len(log):
        raise _fail(502, "El agente dejó commits que no corresponden a un lote")
    states = {
        int(b["id"]): progress.get("batches", {}).get(str(b["id"]), {}).get("status", "pending")
        for b in plan.get("batches", [])
    }
    for lote in commits:
        if states.get(lote) not in _WITH_COMMIT:
            raise _fail(
                502,
                f"El lote {lote} tiene commit pero su estado es {states.get(lote)!r}; "
                "no se abre PR",
            )
    for lote, status in states.items():
        if status in _WITH_COMMIT and lote not in commits:
            raise _fail(502, f"El lote {lote} figura como {status!r} pero no tiene commit")
    return commits


def _summary(proposals: dict[int, str], commits: int) -> str:
    # Tras _check_progress, los lotes aplicados del plan son justo los que tienen commit; contar
    # progress.json incluiría ids que el agente añadió fuera del plan.
    head = (
        f"{_n(commits, 'lote')} aplicado{'' if commits == 1 else 's'} en {_n(commits, 'commit')}"
        if commits
        else "Sin cambios automáticos que subir; no se abre PR"
    )
    return f"{head}. {_n(len(proposals), 'propuesta')} para revisión humana."


def _gate(leaks: list[tuple[str, str]], where: str) -> None:
    if leaks:
        found = ", ".join(f"{rule} en {file}" for file, rule in leaks[:5])
        raise _fail(422, f"Posible secreto en {where} ({found}); no se ha subido nada")


def run_fix(
    cfg: FixConfig,
    url: str,
    cancel: threading.Event,
    emit: Callable[[dict], None],
    deps: FixDeps,
) -> dict:
    def step(name: str, message: str, progress: int) -> None:
        emit({"step": name, "message": message, "progress": progress})

    step("allowlist", "Comprobando la lista de repos permitidos", 2)
    owner, repo = check_repo(cfg, url)
    try:
        meta = deps.repo_meta(owner, repo)
        sha7 = meta.head_sha[:7]
        existing = deps.find_open_pr(owner, repo, sha7, cfg.token)
    except FetchError as e:
        raise _fail(400, str(e)) from None
    except RuntimeError as e:
        raise _fail(502, str(e)) from None
    if existing:
        step("pr", "Ya hay un PR abierto para este commit", 100)
        return {"pr_url": existing, "branch": None, "summary": "PR ya abierto para este commit"}

    guard = CostGuard(cfg.db_path, cfg.daily_limit, cfg.monthly_budget_eur)
    try:
        rid = guard.reserve(cfg.reserve_usd, deps.now())
    except LimitExceeded as e:
        raise FixError(429, e.message) from None

    root = Path(tempfile.mkdtemp(prefix="tech-debt-fix-"))
    agent_started = False
    charge_full = False
    try:
        step("analyze", "Analizando el repositorio", 5)
        report, _ = deps.analyze(url, cancel, lambda _e: None)

        step("clone", "Clonando el repositorio", 15)
        pristine, work, out = root / "pristine", root / "work", root / "out"
        deps.clone(meta, pristine, cancel)
        if _git(pristine, "rev-parse", "HEAD").strip() != report.get("head_sha"):
            raise FixError(409, "El repositorio ha cambiado desde el análisis; vuelve a intentarlo")
        shutil.copytree(pristine, work, symlinks=True)
        out.mkdir()
        report_path = root / "report.json"
        report_path.write_text(json.dumps(report), encoding="utf-8")

        def phase(name: str, report_file: Path | None) -> int:
            cname = f"tech-debt-fix-{name}-{uuid.uuid4().hex[:8]}"
            args = sandbox.docker_run_args(name, cname, work, out, report_file, cfg.image)
            return deps.run_phase(args, cname, sandbox.TIMEOUT_S[name], cancel, work)

        step("install", "Instalando dependencias en el sandbox", 20)
        if phase("install", None) != 0:
            raise FixError(500, "No se pudo arrancar el sandbox (fase de instalación)")

        step("agent", "Claude está arreglando los lotes", 30)
        deps.keyproxy_reset(cfg.reserve_usd)
        agent_started = True
        # Si la fase no termina (timeout, cancelación), keyproxy puede no haber sumado aún la
        # petición en vuelo cuando se lee /usage: se cobra la reserva entera.
        charge_full = True
        rc = phase("agent", report_path)
        charge_full = False
        _check_out(out)

        if not (out / "progress.json").exists() or not (out / "plan.json").exists():
            charge_full = True  # sin rastro de lo que pasó: se cobra la reserva entera
            summary = f"El agente terminó sin resultados (código {rc}); no se abre PR."
            return {"pr_url": None, "branch": None, "summary": summary}
        try:
            plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
            progress = json.loads((out / "progress.json").read_text(encoding="utf-8"))
        except (ValueError, OSError):
            raise _fail(502, "El agente dejó un plan o un progreso ilegible") from None
        proposals = _read_proposals(out / "proposals")
        patches = sorted((out / "patches").glob("*.patch"))
        if not patches:
            _check_progress(plan, progress, [])
            return {"pr_url": None, "branch": None, "summary": _summary(proposals, 0)}

        step("validate", "Validando los parches", 85)
        branch = f"senior-cleanup/{sha7}"
        validate_patches(pristine, patches)
        step("apply", "Aplicando los parches sobre un clon limpio", 88)
        base = _git(pristine, "rev-parse", "HEAD").strip()
        apply_patches(pristine, patches, branch)
        raw = _git(pristine, "log", "--reverse", "--format=%h%x1f%s", f"{base}..HEAD")
        log = [tuple(line.split("\x1f", 1)) for line in raw.splitlines() if line]
        commits = _check_progress(plan, progress, log)

        step("secrets_scan", "Buscando secretos en los cambios", 92)
        _gate(leaks_in_commits(pristine, base, cancel), "los cambios")
        # El diff de una propuesta puede copiar el secreto que señala: se omite esa, no el PR.
        proposals = {
            n: SECRET_PROPOSAL if leaks_in_text(text, cancel) else text
            for n, text in proposals.items()
        }
        body = build_pr_body(report, plan, progress, proposals, commits)
        _gate(leaks_in_text(body, cancel), "la descripción del PR")

        step("push", "Subiendo la rama", 95)
        final = deps.push_branch(pristine, branch, cfg.token, deps.now())
        step("pr", "Abriendo el PR", 98)
        plural = "" if len(commits) == 1 else "s"
        title = f"senior-cleanup: {_n(len(commits), 'lote')} automático{plural} · {sha7}"
        pr_url = deps.open_or_get_pr(
            owner, repo, final, meta.default_branch, title, body, cfg.token
        )
        return {
            "pr_url": pr_url,
            "branch": final,
            "summary": _summary(proposals, len(commits)),
        }
    except FixError:
        raise
    except sandbox.SandboxError as e:
        raise FixError(*_SANDBOX_ERRORS[e.reason]) from None
    except Cancelled:
        raise FixError(*_SANDBOX_ERRORS["cancelled"]) from None
    except FetchError as e:
        raise _fail(400, str(e)) from None
    except PatchRejected as e:
        raise _fail(422, f"Parche rechazado: {e}") from None
    except ToolUnavailable:
        raise FixError(500, "gitleaks no está disponible; no se sube nada sin revisar") from None
    except RuntimeError as e:  # push y API de GitHub, ya limpios de token
        raise _fail(502, str(e)) from None
    except Exception:
        logger.exception("fallo inesperado en el modo PR")
        raise FixError(500, "Error interno del modo PR") from None
    finally:
        if not agent_started:
            guard.release(rid)
        else:
            cost = cfg.reserve_usd
            if not charge_full:
                try:
                    cost = deps.keyproxy_usage()
                except Exception:
                    logger.warning("no se pudo leer el gasto de keyproxy; se cobra la reserva")
            guard.settle(rid, cost)
        _rmtree(root)
