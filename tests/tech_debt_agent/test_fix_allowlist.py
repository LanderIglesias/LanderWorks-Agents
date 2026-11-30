import pytest

from backend.agents.tech_debt_agent.fix.config import (
    FixConfig,
    FixError,
    check_local_request,
    check_repo,
    load_config,
)

FULL_ENV = {
    "TECH_DEBT_FIX_ENABLED": "1",
    "GITHUB_FIX_TOKEN": "t",
    "TECH_DEBT_FIX_ALLOWLIST": "Ana/Demo-Py, ana/demo-js ,",
    "KEYPROXY_ADMIN_TOKEN": "adm",
}


@pytest.fixture
def cfg():
    return load_config(FULL_ENV, in_container=False)


def test_load_config_completa(cfg):
    assert isinstance(cfg, FixConfig)
    assert cfg.allowlist == frozenset({"ana/demo-py", "ana/demo-js"})
    assert cfg.token == "t"
    assert cfg.keyproxy_token == "adm"


def test_db_path_desde_el_entorno(tmp_path):
    env = {**FULL_ENV, "TECH_DEBT_FIX_DB_PATH": str(tmp_path / "x.sqlite3")}
    assert load_config(env, in_container=False).db_path == tmp_path / "x.sqlite3"


@pytest.mark.parametrize(
    "env",
    [
        {},
        {**FULL_ENV, "TECH_DEBT_FIX_ENABLED": "0"},
        {k: v for k, v in FULL_ENV.items() if k != "GITHUB_FIX_TOKEN"},
        {**FULL_ENV, "TECH_DEBT_FIX_ALLOWLIST": ","},
        {k: v for k, v in FULL_ENV.items() if k != "KEYPROXY_ADMIN_TOKEN"},
    ],
)
def test_load_config_desactivada(env):
    assert load_config(env, in_container=False) is None


def test_load_config_dentro_de_un_contenedor_es_none():
    assert load_config(FULL_ENV, in_container=True) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/ana/demo-py",
        "https://github.com/ANA/Demo-Py.git",
        "https://www.github.com/ana/demo-py/",
    ],
)
def test_check_repo_acepta_variantes(cfg, url):
    owner, repo = check_repo(cfg, url)
    assert (owner.lower(), repo.lower()) == ("ana", "demo-py")


def test_check_repo_fuera_de_lista_403(cfg):
    with pytest.raises(FixError) as e:
        check_repo(cfg, "https://github.com/ana/otro")
    assert e.value.status == 403


def test_check_repo_url_invalida_400(cfg):
    with pytest.raises(FixError) as e:
        check_repo(cfg, "https://evil.com/ana/demo-py")
    assert e.value.status == 400


@pytest.mark.parametrize(
    "host,origin",
    [
        ("localhost:8000", None),
        ("127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("localhost:8000", "http://localhost:8000"),
    ],
)
def test_peticion_local_ok(host, origin):
    check_local_request(host, origin, 8000)


@pytest.mark.parametrize(
    "host,origin",
    [
        ("evil.com", None),
        ("localhost:8000", "http://evil.com"),
        (None, None),
        ("localhost:9999", None),
        ("localhost:8000", "null"),
    ],
)
def test_peticion_no_local_403(host, origin):
    with pytest.raises(FixError) as e:
        check_local_request(host, origin, 8000)
    assert e.value.status == 403
