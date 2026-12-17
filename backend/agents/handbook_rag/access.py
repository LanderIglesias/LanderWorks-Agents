"""Qué grupo protege cada carpeta y qué grupos ve cada rol. Falla cerrado."""

from pathlib import Path

import yaml

ACCESS_FILE = Path(__file__).with_name("access.yml")
_config = yaml.safe_load(ACCESS_FILE.read_text(encoding="utf-8"))
ROLES: dict[str, list[str]] = _config["roles"]
FOLDERS: dict[str, str] = _config["folders"]


class UnknownRole(ValueError):
    pass


def groups_for_role(role: str) -> list[str]:
    if role not in ROLES:
        raise UnknownRole(f"Rol desconocido: {role!r}")
    return list(ROLES[role])  # una copia: quien la modifique no amplía el rol


def group_for_path(path: str) -> str | None:
    """Grupo de una ruta relativa a content/, o None si su carpeta no está asignada."""
    parts = path.split("/")
    return FOLDERS.get("/".join(parts[:2])) or FOLDERS.get(parts[0])


def leaks(hits, role: str) -> list[str]:
    """Rutas devueltas que el rol no puede ver. Una carpeta sin grupo también cuenta."""
    groups = groups_for_role(role)
    return [h.path for h in hits if group_for_path(h.path) not in groups]
