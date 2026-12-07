"""Descarga los .md del manual de GitLab en el commit fijado. El texto no se commitea."""

import subprocess
from pathlib import Path

REPO = "https://gitlab.com/gitlab-com/content-sites/handbook.git"
PINNED_COMMIT = "dc714adfd5f8060ec9c70b10bb0dfb75e65464ce"


def download(dest: Path, commit: str = PINNED_COMMIT) -> Path:
    """Devuelve la carpeta content/. No hace nada si ese commit ya está descargado."""
    content = dest / "content"

    def git(*args: str, check: bool = True) -> str:
        result = subprocess.run(
            ["git", "-C", str(dest), *args], check=check, stdout=subprocess.PIPE, encoding="utf-8"
        )
        return result.stdout.strip()

    dest.mkdir(parents=True, exist_ok=True)
    # Sin .git propio, los comandos actuarían sobre el repo del portfolio
    if not (dest / ".git").is_dir():
        git("init", "--quiet")
    # git mueve HEAD al final del checkout: si ya apunta al commit, está completo
    if content.is_dir() and git("rev-parse", "--quiet", "--verify", "HEAD", check=False) == commit:
        return content

    git("config", "core.longpaths", "true")
    git("config", "core.symlinks", "false")
    git("config", "core.autocrlf", "false")
    git("config", "remote.origin.url", REPO)
    git("config", "remote.origin.promisor", "true")
    git("config", "remote.origin.partialclonefilter", "blob:none")
    git("sparse-checkout", "set", "--no-cone", "/content/**/*.md")
    git("fetch", "--depth", "1", "--filter=blob:none", "origin", commit)
    git("checkout", "--quiet", "--force", "--detach", commit)
    return content
