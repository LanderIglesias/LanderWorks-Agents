"""secrets_gate.py — gitleaks sobre los commits nuevos y el texto del PR antes del push.

Falla cerrado: si gitleaks no está o falla, la excepción sube y el orquestador no hace push.
"""

from __future__ import annotations

import threading
from pathlib import Path

from ..scanners.secrets import gitleaks_workdir, run_gitleaks


def _pairs(leaks: list[dict]) -> list[tuple[str, str]]:
    # Solo File y RuleID: Secret y Match nunca se leen.
    seen: dict[tuple[str, str], None] = {}
    for leak in leaks:
        seen[(Path(str(leak.get("File", ""))).as_posix(), str(leak.get("RuleID", "")))] = None
    return list(seen)


def leaks_in_commits(pristine: Path, base: str, cancel: threading.Event) -> list[tuple[str, str]]:
    """Solo el diff de base..HEAD: lo que añaden los parches, no el árbol ni el historial."""
    with gitleaks_workdir() as tmp:
        return _pairs(
            run_gitleaks(pristine, tmp, "commits", ["--log-opts", f"{base}..HEAD"], cancel)
        )


def leaks_in_text(text: str, cancel: threading.Event) -> list[tuple[str, str]]:
    with gitleaks_workdir() as tmp:
        src = tmp / "texto"
        src.mkdir()
        (src / "descripcion_pr.md").write_text(text, encoding="utf-8")
        leaks = run_gitleaks(src, tmp, "texto", ["--no-git"], cancel)
        return [(Path(f).name, rule) for f, rule in _pairs(leaks)]
