"""Builds the evaluation seed repositories from `.tmpl` templates and
`seeds/history.json`. The same inputs always give the same HEAD SHA.

Templates carry a non-source suffix and the planted secrets are joined from
fragments here, so no literal secret or planted source file is ever committed."""

import json
import os
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEEDS_DIR = HERE / "seeds"
SEEDS = ("seed-py", "seed-ts")

AUTHOR = ("Seed Builder", "seed@example.invalid")

# Fake values: shaped to trip a gitleaks rule, not tied to any real provider.
# `py_site_key` is not a secret but a public site key used as a decoy; it is kept
# here as fragments so no whole credential-like literal is committed.
_SECRETS: dict[str, tuple[str, ...]] = {
    "py_legacy": ("4ic5ltrtfI5xi2", "fOIB6CSVRjVBt", "lJrJCHiPzczWH"),
    "py_config": ("DcCa64KCktsYKq", "r3v6qAeh2BlhV", "tWfMu5ksVsXMD"),
    "py_site_key": ("GHLH50cyMgm1t", "raOj9UfE2Aggrg", "hDLI04YxWWlI0"),
    "ts_config": ("N5ceK0bFAhfPao", "LzFZioAyNM6k9", "FSUtHnekcJikR"),
    "ts_history": ("vU8nt0SmnWULgl", "bL8iu1nvqMI34", "zS2G5BFulWwwp"),
}

_PLACEHOLDER = re.compile(r"\{\{SECRET:([A-Za-z0-9_]+)\}\}")


def load_history() -> dict[str, list[dict]]:
    return json.loads((SEEDS_DIR / "history.json").read_text(encoding="utf-8"))


def render(seed: str, template: str) -> str:
    text = (SEEDS_DIR / seed / template).read_bytes().decode("utf-8")
    text = text.replace("\r\n", "\n")
    return _PLACEHOLDER.sub(lambda m: "".join(_SECRETS[m.group(1)]), text)


def _git(dest: Path, env: dict, *args: str) -> str:
    out = subprocess.run(
        [
            "git",
            "-C",
            str(dest),
            "-c",
            "core.autocrlf=false",
            "-c",
            f"core.hooksPath={dest / '.git' / 'nohooks'}",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return out.stdout.strip()


def build_seed(name: str, dest: Path) -> str:
    """Write seed `name` into `dest` as a git repository; return the HEAD SHA."""
    if name not in SEEDS:
        raise ValueError(f"unknown seed: {name}")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    base = {
        **{k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": AUTHOR[0],
        "GIT_AUTHOR_EMAIL": AUTHOR[1],
        "GIT_COMMITTER_NAME": AUTHOR[0],
        "GIT_COMMITTER_EMAIL": AUTHOR[1],
    }
    _git(dest, base, "init", "-q", "-b", "main")
    (dest / ".git" / "nohooks").mkdir()
    for commit in load_history()[name]:
        for path, template in commit["files"].items():
            target = dest / path
            if template is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(render(name, template))
        env = {**base, "GIT_AUTHOR_DATE": commit["date"], "GIT_COMMITTER_DATE": commit["date"]}
        _git(dest, env, "add", "-A")
        _git(dest, env, "commit", "-q", "-m", commit["message"])
    return _git(dest, base, "rev-parse", "HEAD")
