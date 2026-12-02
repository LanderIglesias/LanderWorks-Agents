"""github.py — push a una rama senior-cleanup/* y PR por la API REST de GitHub.

El token solo viaja en el entorno del proceso git (http.extraHeader) y en la cabecera de httpx:
nunca en la URL, en argv, en disco ni en los mensajes de error.
"""

from __future__ import annotations

import base64
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx

from ..tools import _base_env
from .scrub import scrub

_API = "https://api.github.com"
_GIT_TIMEOUT_S = 120
_HTTP_TIMEOUT_S = 30
_BRANCH_RE = re.compile(r"senior-cleanup/[A-Za-z0-9][A-Za-z0-9._-]*")


def _check_branch(branch: str) -> None:
    """Defensa en profundidad: nunca se escribe en otra rama que senior-cleanup/<algo>."""
    if not _BRANCH_RE.fullmatch(branch) or ".." in branch or branch.endswith((".lock", ".")):
        raise ValueError(f"rama no permitida para el modo PR: {branch!r}")


def _clean(text: str, token: str) -> str:
    return scrub(text.replace(token, "***") if token else text)


def token_env(token: str) -> dict[str, str]:
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
    }


def _git_remote(repo: Path, args: list[str], token: str, no_hooks: str) -> str:
    # Sin credential helpers: un token malo no abre el diálogo de GCM ni se guarda en él.
    cmd = ["git", "-c", "credential.helper=", "-c", f"core.hooksPath={no_hooks}", *args]
    try:
        res = subprocess.run(
            cmd,
            cwd=repo,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_S,
            env={**_base_env(), **token_env(token)},
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"git {args[0]} agotó el tiempo") from None
    if res.returncode != 0:
        raise RuntimeError(_clean(f"git {args[0]} falló: {res.stderr}", token))
    return res.stdout


def push_branch(pristine: Path, branch: str, token: str, now: datetime) -> str:
    """Sube HEAD a una rama nueva y devuelve su nombre final. Nunca --force ni otra rama."""
    _check_branch(branch)
    with tempfile.TemporaryDirectory() as no_hooks:
        exists = _git_remote(
            pristine, ["ls-remote", "--heads", "origin", f"refs/heads/{branch}"], token, no_hooks
        )
        final = branch + now.strftime("-%Y%m%d-%H%M%S") if exists.strip() else branch
        _check_branch(final)
        _git_remote(pristine, ["push", "origin", f"HEAD:refs/heads/{final}"], token, no_hooks)
    return final


def _ok(resp: httpx.Response, token: str) -> httpx.Response:
    if resp.status_code >= 400:
        raise RuntimeError(_clean(f"GitHub respondió {resp.status_code}: {resp.text}", token))
    return resp


def _pulls(owner: str, repo: str, token: str) -> tuple[str, dict[str, str]]:
    url = f"{_API}/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/pulls"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return url, headers


def find_open_pr(client: httpx.Client, owner: str, repo: str, sha7: str, token: str) -> str | None:
    """PR abierto en este repo desde senior-cleanup/<sha7>[-<fecha>]: un reintento lo reutiliza."""
    ref = re.compile(rf"senior-cleanup/{re.escape(sha7)}(-\d{{8}}-\d{{6}})?")
    url, headers = _pulls(owner, repo, token)
    try:
        # ponytail: solo la primera página (100); con más PRs abiertos haría falta paginar.
        pulls = _ok(
            client.get(
                url,
                params={"state": "open", "per_page": "100"},
                headers=headers,
                timeout=_HTTP_TIMEOUT_S,
            ),
            token,
        ).json()
        for p in pulls:
            head = p["head"]
            same_repo = str((head.get("repo") or {}).get("full_name", "")).lower()
            if ref.fullmatch(head["ref"]) and same_repo == f"{owner}/{repo}".lower():
                return str(p["html_url"])
        return None
    except httpx.HTTPError:
        raise RuntimeError("No se pudo contactar con GitHub") from None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise RuntimeError("Respuesta inesperada de GitHub") from None


def open_or_get_pr(
    client: httpx.Client,
    owner: str,
    repo: str,
    head: str,
    base: str,
    title: str,
    body: str,
    token: str,
) -> str:
    """URL del PR abierto desde `head`, o de uno nuevo si no lo hay."""
    _check_branch(head)
    url, headers = _pulls(owner, repo, token)
    try:
        pulls = _ok(
            client.get(
                url,
                params={"state": "open", "head": f"{owner}:{head}"},
                headers=headers,
                timeout=_HTTP_TIMEOUT_S,
            ),
            token,
        ).json()
        if pulls:
            return str(pulls[0]["html_url"])
        created = _ok(
            client.post(
                url,
                json={"title": title, "head": head, "base": base, "body": body},
                headers=headers,
                timeout=_HTTP_TIMEOUT_S,
            ),
            token,
        )
        return str(created.json()["html_url"])
    except httpx.HTTPError:
        raise RuntimeError("No se pudo contactar con GitHub") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise RuntimeError("Respuesta inesperada de GitHub") from None
