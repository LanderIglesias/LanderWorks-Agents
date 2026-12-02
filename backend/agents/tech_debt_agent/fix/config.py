"""config.py — activación del modo PR, lista de repos permitidos y guarda de peticiones locales."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..cost_guard import _REPO_ROOT
from ..repo_fetcher import FetchError, normalize_github_url


class FixError(Exception):
    """Su mensaje es seguro para mostrarlo al cliente."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class FixConfig:
    token: str
    allowlist: frozenset[str]
    db_path: Path
    keyproxy_token: str  # X-Admin-Token de /reset y /usage
    image: str = "tech-debt-sandbox:latest"
    keyproxy_admin: str = "http://127.0.0.1:8081"
    daily_limit: int = 5
    monthly_budget_eur: float = 10.0
    reserve_usd: float = 2.0


def load_config(
    env: Mapping[str, str] = os.environ, in_container: bool | None = None
) -> FixConfig | None:
    """None si el modo PR no está activado o el API corre dentro de un contenedor."""
    if in_container is None:
        in_container = Path("/.dockerenv").exists()
    token = env.get("GITHUB_FIX_TOKEN", "")
    allowlist = frozenset(
        r.strip().lower() for r in env.get("TECH_DEBT_FIX_ALLOWLIST", "").split(",") if r.strip()
    )
    admin = env.get("KEYPROXY_ADMIN_TOKEN", "")
    if (
        in_container
        or env.get("TECH_DEBT_FIX_ENABLED") != "1"
        or not token
        or not allowlist
        or not admin
    ):
        return None
    db = env.get("TECH_DEBT_FIX_DB_PATH")
    db_path = Path(db) if db else _REPO_ROOT / "backend" / "data" / "tech_debt_fix.sqlite3"
    return FixConfig(token=token, allowlist=allowlist, db_path=db_path, keyproxy_token=admin)


def check_repo(cfg: FixConfig, url: str) -> tuple[str, str]:
    try:
        owner, repo = normalize_github_url(url)
    except FetchError as e:
        raise FixError(400, str(e)) from None
    if f"{owner}/{repo}".lower() not in cfg.allowlist:
        raise FixError(403, "Este repositorio no está en la lista del modo PR")
    return owner, repo


def check_local_request(host: str | None, origin: str | None, port: int) -> None:
    """Defensa frente a DNS rebinding y CSRF: solo localhost/127.0.0.1 en el puerto del API."""
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    if host not in hosts or (origin is not None and origin not in {f"http://{h}" for h in hosts}):
        raise FixError(403, "Origen no permitido")
