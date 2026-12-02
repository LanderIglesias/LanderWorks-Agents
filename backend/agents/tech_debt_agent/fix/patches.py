"""patches.py — valida los parches del contenedor y los aplica en el clon prístino sin ejecutar hooks."""

from __future__ import annotations

import re
import tempfile
import threading
from pathlib import Path

from ..tools import run_tool

MAX_PATCH_BYTES = 1_000_000
MAX_PATCH_FILES = 200
_GIT_TIMEOUT_S = 120
_NEVER = threading.Event()
# Líneas de `git apply --summary`: " create mode 120000 ruta", " mode change 100644 => 100755 ruta".
_SUMMARY_MODE = re.compile(r"(create|delete) mode (\d{6}) ")
_BAD_MODES = {"create": {"120000", "160000", "100755"}, "delete": {"120000", "160000"}}
_COMMITTER = ["-c", "user.name=senior-cleanup", "-c", "user.email=senior-cleanup@localhost"]


class PatchRejected(Exception):
    """Su mensaje es seguro para mostrarlo al cliente."""


def _git(repo: Path, *args: str) -> str:
    return run_tool(["git", *args], repo, _GIT_TIMEOUT_S, _NEVER)


def _path_problem(path: str) -> str | None:
    comps = path.split("/")
    if path.startswith("/") or "\\" in path or ":" in path or any(c in (".", "..") for c in comps):
        return "ruta fuera del repositorio"
    # Windows ignora puntos y espacios finales y acepta nombres cortos: ".git." y "GIT~1" son ".git".
    norm = [c.rstrip(". ").lower() for c in comps]
    if (
        any(c in (".git", "git~1") for c in norm)
        or norm[0] == ".github"
        or norm[-1] in (".gitmodules", ".gitattributes")
    ):
        return "ruta prohibida"
    return None


def _bad_mode(summary: str) -> str | None:
    """Solo el campo de modo: un archivo llamado "120000.csv" no es un symlink."""
    for line in summary.splitlines():
        line = line.strip()
        if line.startswith("mode change "):
            return "mode change"
        m = _SUMMARY_MODE.match(line)
        if m and m.group(2) in _BAD_MODES[m.group(1)]:
            return f"{m.group(1)} mode {m.group(2)}"
    return None


def _numstat_paths(out: str) -> list[tuple[bool, str]]:
    """(binario, ruta) de `git apply --numstat -z`; los renombrados dan origen y destino."""
    tokens, result, i = out.split("\0"), [], 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok.strip():
            continue
        added, deleted, path = tok.split("\t", 2)
        binary = added == "-" and deleted == "-"
        names = [path] if path else tokens[i : i + 2]
        i += 0 if path else 2
        result += [(binary, n) for n in names]
    return result


def validate_patches(pristine: Path, patches: list[Path]) -> None:
    if sum(p.stat().st_size for p in patches) > MAX_PATCH_BYTES:
        raise PatchRejected(f"Los parches son demasiado grandes (más de {MAX_PATCH_BYTES} bytes)")
    files: set[str] = set()
    for patch in patches:
        # Solo leen el parche: --check fallaría con parches encadenados.
        try:
            numstat = _git(pristine, "apply", "--numstat", "-z", str(patch.resolve()))
            summary = _git(pristine, "apply", "--summary", str(patch.resolve()))
        except Exception:
            raise PatchRejected(f"{patch.name}: git no puede leer el parche") from None
        entries = _numstat_paths(numstat)
        if not entries:
            raise PatchRejected(f"{patch.name}: el parche no cambia ningún archivo")
        for binary, path in entries:
            if binary:
                raise PatchRejected(f"{patch.name}: {path}: cambio binario")
            if problem := _path_problem(path):
                raise PatchRejected(f"{patch.name}: {path}: {problem}")
            files.add(path)
        if bad := _bad_mode(summary):
            raise PatchRejected(f"{patch.name}: symlink, submódulo o cambio de modo ({bad})")
    if len(files) > MAX_PATCH_FILES:
        raise PatchRejected(f"Los parches tocan {len(files)} archivos (máximo {MAX_PATCH_FILES})")
    # Modificar un symlink o submódulo que ya existe no deja línea de modo en --summary.
    staged = _git(pristine, "ls-files", "-s", "-z", "--", *sorted(files)) if files else ""
    for entry in filter(None, staged.split("\0")):
        mode, _, rest = entry.partition(" ")
        if mode in ("120000", "160000"):
            raise PatchRejected(f"{rest.split(chr(9), 1)[-1]}: symlink o submódulo existente")


def apply_patches(pristine: Path, patches: list[Path], branch: str) -> list[str]:
    """Crea `branch` desde HEAD y aplica con `git am`. Devuelve los SHA nuevos en orden."""
    with tempfile.TemporaryDirectory() as no_hooks:
        safe = ["-c", f"core.hooksPath={no_hooks}"]
        base = _git(pristine, "rev-parse", "HEAD").strip()
        _git(pristine, *safe, "checkout", "-q", "-b", branch)
        try:
            _git(
                pristine,
                *safe,
                *_COMMITTER,
                "am",
                "--3way",
                "-q",
                *(str(p.resolve()) for p in patches),
            )
        except Exception:
            try:
                # Con identidad: sin ella (host sin user.email) el abort falla y deja rebase-apply.
                _git(pristine, *safe, *_COMMITTER, "am", "--abort")
            except Exception:
                pass
            raise PatchRejected("Los parches no se pudieron aplicar sobre el clon limpio") from None
        return _git(pristine, "rev-list", "--reverse", f"{base}..HEAD").split()
