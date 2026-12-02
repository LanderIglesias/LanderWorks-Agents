import base64
import json
import subprocess
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from backend.agents.tech_debt_agent.fix import github
from backend.agents.tech_debt_agent.fix.github import open_or_get_pr, push_branch, token_env

TOKEN = "ghp_" + "SECRETO123"
NOW = datetime(2026, 11, 30, 10, 20, 30)
BRANCH = "senior-cleanup/abc1234"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def clone(tmp_path):
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "a.py").write_text("x = 1\n")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "init")
    git(work, "push", "-q", "origin", "HEAD:refs/heads/main")
    (work / "a.py").write_text("x = 2\n")
    git(work, "commit", "-qam", "fix(senior-cleanup): lote 1 · Basura · 1 hallazgo")
    return work, origin


def test_token_env_no_lleva_el_token_en_claro():
    env = token_env(TOKEN)
    assert TOKEN not in "".join(env.values())
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    encoded = env["GIT_CONFIG_VALUE_0"].removeprefix("Authorization: Basic ")
    assert base64.b64decode(encoded).decode() == f"x-access-token:{TOKEN}"


def test_push_con_remoto_local(clone):
    work, origin = clone
    main_before = git(origin, "rev-parse", "main")
    assert push_branch(work, BRANCH, TOKEN, NOW) == BRANCH
    # La rama ya existe: nunca se sobrescribe, se usa un sufijo con fecha y hora.
    assert push_branch(work, BRANCH, TOKEN, NOW) == f"{BRANCH}-20261130-102030"
    heads = git(origin, "for-each-ref", "--format=%(refname)", "refs/heads")
    assert set(heads.split()) == {
        "refs/heads/main",
        f"refs/heads/{BRANCH}",
        f"refs/heads/{BRANCH}-20261130-102030",
    }
    assert git(origin, "rev-parse", "main") == main_before


@pytest.mark.parametrize(
    "bad",
    ["main", "refs/heads/main", "senior-cleanup", "x/senior-cleanup/a", "senior-cleanup/../main"],
)
def test_push_solo_a_ramas_senior_cleanup(clone, bad):
    with pytest.raises(ValueError):
        push_branch(clone[0], bad, TOKEN, NOW)


def test_push_nunca_usa_force_ni_pone_el_token_en_argv(clone, monkeypatch):
    calls = []
    real_run = subprocess.run

    def spy(args, **kw):
        calls.append((args, kw.get("env") or {}))
        return real_run(args, **kw)

    monkeypatch.setattr(github.subprocess, "run", spy)
    push_branch(clone[0], BRANCH, TOKEN, NOW)
    push = [a for a, _ in calls if "push" in a]
    assert len(push) == 1
    args = push[0]
    assert not any(
        x.startswith("--force") or x in ("-f", "--mirror", "--all", "--delete") for x in args
    )
    assert args[-1] == f"HEAD:refs/heads/{BRANCH}" and not args[-1].startswith("+")
    assert "credential.helper=" in args
    for a, env in calls:
        assert TOKEN not in " ".join(a)
        assert TOKEN not in " ".join(env.values())
        assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"


def test_error_de_push_sale_limpio(clone, monkeypatch):
    def fake_run(args, **kw):
        if "ls-remote" in args:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 1, "", f"fatal: Authorization: Basic xyz {TOKEN}")

    monkeypatch.setattr(github.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError) as e:
        push_branch(clone[0], BRANCH, TOKEN, NOW)
    assert TOKEN not in str(e.value) and "xyz" not in str(e.value)


def gh_client(handler, seen):
    def record(request: httpx.Request):
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(record))


def test_open_or_get_pr_reutiliza_abierto():
    seen = []
    client = gh_client(lambda r: httpx.Response(200, json=[{"html_url": "u1"}]), seen)
    assert open_or_get_pr(client, "ana", "demo", BRANCH, "main", "t", "b", TOKEN) == "u1"
    assert [r.method for r in seen] == ["GET"]
    req = seen[0]
    assert req.url.path == "/repos/ana/demo/pulls"
    assert req.url.params["head"] == f"ana:{BRANCH}" and req.url.params["state"] == "open"
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["x-github-api-version"] == "2022-11-28"
    assert TOKEN not in str(req.url)


def test_open_or_get_pr_crea():
    seen = []

    def handler(r):
        return (
            httpx.Response(200, json=[])
            if r.method == "GET"
            else httpx.Response(201, json={"html_url": "u2"})
        )

    client = gh_client(handler, seen)
    assert open_or_get_pr(client, "ana", "demo", BRANCH, "main", "título", "cuerpo", TOKEN) == "u2"
    post = seen[1]
    assert post.method == "POST" and post.url.path == "/repos/ana/demo/pulls"
    assert json.loads(post.content) == {
        "title": "título",
        "head": BRANCH,
        "base": "main",
        "body": "cuerpo",
    }


def test_open_or_get_pr_solo_desde_ramas_senior_cleanup():
    client = gh_client(lambda r: httpx.Response(200, json=[]), [])
    with pytest.raises(ValueError):
        open_or_get_pr(client, "ana", "demo", "main", "main", "t", "b", TOKEN)


def test_error_de_github_sale_limpio():
    def handler(r):
        if r.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(422, text=f'{{"message": "Validation Failed", "token": "{TOKEN}"}}')

    with pytest.raises(RuntimeError) as e:
        open_or_get_pr(gh_client(handler, []), "ana", "demo", BRANCH, "main", "t", "b", TOKEN)
    assert TOKEN not in str(e.value) and "422" in str(e.value)


def test_github_inalcanzable_sale_limpio():
    def handler(r):
        raise httpx.ConnectError("sin red", request=r)

    with pytest.raises(RuntimeError) as e:
        open_or_get_pr(gh_client(handler, []), "ana", "demo", BRANCH, "main", "t", "b", TOKEN)
    assert TOKEN not in str(e.value)


def pull(ref: str, full_name: str = "ana/demo", url: str = "u") -> dict:
    return {"html_url": url, "head": {"ref": ref, "repo": {"full_name": full_name}}}


def test_find_open_pr_por_sha7_con_o_sin_sufijo():
    seen = []
    pulls = [
        pull("feature/x", url="otro"),
        pull("senior-cleanup/abc1234x", url="prefijo-falso"),
        pull("senior-cleanup/abc1234", "fork/demo", url="de-un-fork"),
        pull("senior-cleanup/abc1234-20261130-102030", "Ana/Demo", url="bueno"),
    ]
    client = gh_client(lambda r: httpx.Response(200, json=pulls), seen)
    assert github.find_open_pr(client, "ana", "demo", "abc1234", TOKEN) == "bueno"
    assert seen[0].url.params["state"] == "open"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_find_open_pr_sin_coincidencias():
    client = gh_client(lambda r: httpx.Response(200, json=[pull("senior-cleanup/fff0000")]), [])
    assert github.find_open_pr(client, "ana", "demo", "abc1234", TOKEN) is None


def test_find_open_pr_error_sale_limpio():
    client = gh_client(lambda r: httpx.Response(500, text=TOKEN), [])
    with pytest.raises(RuntimeError) as e:
        github.find_open_pr(client, "ana", "demo", "abc1234", TOKEN)
    assert TOKEN not in str(e.value)
