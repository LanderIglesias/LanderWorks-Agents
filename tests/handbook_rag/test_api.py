"""La API: forma de la respuesta, caché, entradas inválidas y errores sin detalles internos."""

import re

import httpx
import openai
import psycopg
import pytest

from backend.agents.handbook_rag import access
from backend.agents.handbook_rag import api as api_module
from backend.agents.handbook_rag.access import ROLES
from backend.agents.handbook_rag.answer import REFUSAL
from backend.agents.handbook_rag.chunker import Chunk
from backend.agents.handbook_rag.embeddings import BudgetExceeded

UNREACHABLE = openai.APIConnectionError(
    message="secret-host:11434", request=httpx.Request("POST", "http://secret-host:11434")
)


def test_ask_returns_segments_sources_and_timings(api):
    api.text = "Yes [1], use `a[1]`."
    r = api.ask()
    assert r.status_code == 200
    body = r.json()
    timings = body.pop("timings")
    source = body["sources"][0]
    assert 0 < source.pop("score") < 1
    assert body == {
        "refused": False,
        "cached": False,
        "segments": [
            {"kind": "text", "text": "Yes "},
            {"kind": "cite", "ns": [1]},
            {"kind": "text", "text": ", use "},
            {"kind": "code", "text": "a[1]", "block": False},
            {"kind": "text", "text": "."},
        ],
        "sources": [
            {
                "n": 1,
                "title": "Page",
                "heading_path": "Section",
                "url": "https://handbook.gitlab.com/handbook/support/a/#sec",
                "dense_rank": 1,
                "lexical_rank": 1,
                "cited": True,
            }
        ],
    }
    assert set(timings) == {"embed_s", "search_s", "generation_s"}
    assert all(t >= 0 for t in timings.values())


def test_second_ask_is_cached(api):
    first = api.ask("Is it  decoyword?").json()
    second = api.ask(" is IT decoyword? ").json()
    assert (first["cached"], second["cached"], len(api.prompts)) == (False, True, 1)
    assert second | {"cached": False} == first


def test_refusal_is_the_literal_text(api):
    api.text = "I have no idea."
    body = api.ask().json()
    assert body["refused"] is True
    assert body["segments"] == [{"kind": "text", "text": REFUSAL}]
    assert not any(s["cited"] for s in body["sources"])


@pytest.mark.parametrize(
    "body",
    [
        {"question": "", "role": "employee"},
        {"question": " \n ", "role": "employee"},
        {"question": "x" * 501, "role": "employee"},
        {"question": "x", "role": "admin"},
        {"question": "x"},
        {"question": "x", "role": "employee", "config": "C0"},
        {"question": "x", "role": "employee", "groups": ["people"]},
    ],
)
def test_rejects_bad_requests(api, body):
    assert api.client.post("/api/ask", json=body).status_code == 422
    assert api.prompts == []


@pytest.mark.parametrize("headers", [{}, {"content-type": "text/plain"}])
def test_requires_json_content_type(api, headers):
    # otra web puede enviar estos sin permiso del navegador; application/json, no
    raw = b'{"question": "x", "role": "employee"}'
    assert api.client.post("/api/ask", content=raw, headers=headers).status_code == 422
    assert api.prompts == []


@pytest.mark.parametrize("path", ["/", "/api/meta", "/api/ask"])
def test_rejects_other_hosts(api, path):
    # DNS rebinding: otra web que apunta su dominio a 127.0.0.1
    body = {"question": "decoyword", "role": "employee"}
    r = api.client.request(
        "POST" if path == "/api/ask" else "GET",
        path,
        json=body if path == "/api/ask" else None,
        headers={"host": "evil.example"},
    )
    assert (r.status_code, api.prompts) == (400, [])
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("host", ["localhost", "localhost:8010", "127.0.0.1", "127.0.0.1:8010"])
def test_accepts_local_hosts(api, host):
    assert api.client.get("/api/meta", headers={"host": host}).status_code == 200


@pytest.mark.parametrize(
    "raw,ns",
    [("[1]\n``\n```[9]\n", [[1]]), ("[1]\n``\n```[1, 9]\n", [[1], [1]])],
)
def test_no_citation_without_a_source_reaches_the_page(api, raw, ns):
    # comillas invertidas mal formadas: al recortar el texto, [9] pasa de código a cita
    api.text = raw
    for _ in range(2):  # recién generada y desde la caché
        body = api.ask().json()
        assert [s["ns"] for s in body["segments"] if s["kind"] == "cite"] == ns
        assert [s["n"] for s in body["sources"]] == [1]


def test_limits_and_odd_characters(api):
    assert api.ask(f"  {'x' * 500}  ").status_code == 200
    assert api.ask("a\0b").status_code == 200
    raw = '{"question": "\\ud800", "role": "employee"}'  # surrogate suelto: no es texto válido
    headers = {"content-type": "application/json"}
    r = api.client.post("/api/ask", content=raw, headers=headers)
    assert r.status_code == 422


@pytest.mark.parametrize("text,reason", [("Yes [1].", "length"), ("", "stop")])
def test_empty_or_truncated_answers_are_not_cached(api, text, reason):
    api.text, api.finish_reason = text, reason
    assert [api.ask().json()["cached"] for _ in range(2)] == [False, False]
    assert (len(api.prompts), api.cached_rows()) == (2, 0)


@pytest.mark.parametrize(
    "step,error",
    [
        ("embed", UNREACHABLE),
        ("embed", BudgetExceeded("secret budget")),
        ("generate", UNREACHABLE),
        ("connect", psycopg.OperationalError("secret-host refused")),
    ],
)
def test_services_down_give_503_without_details(api, step, error):
    api.fail[step] = error
    r = api.ask()
    assert r.status_code == 503 and "secret" not in r.text
    assert api.cached_rows() == 0
    api.fail.clear()
    assert api.ask().status_code == 200  # se recupera sin reiniciar


def test_leak_error_gives_500_without_the_path(api):
    api.index([Chunk("handbook/hiring/a.md", 0, "P", "S", "sec", "decoyword")])
    api.conn.execute("UPDATE chunks SET access_group = 'general'")  # índice incoherente
    r = api.ask()
    assert r.status_code == 500 and "hiring" not in r.text
    assert (api.prompts, api.cached_rows()) == ([], 0)


def test_index_with_other_permissions_gives_503(api):
    assert api.ask().status_code == 200  # queda guardada
    chunks = [Chunk("handbook/support/a.md", 0, "Page", "Section", "sec", "decoyword body")]
    api.index(chunks, permissions_sha256="otro")
    for _ in range(2):
        r = api.ask()
        assert r.status_code == 503 and "segments" not in r.json()
    assert len(api.prompts) == 1
    api.index(chunks)  # reindexado con los permisos cargados
    assert api.ask().status_code == 200


def test_loaded_permissions_changing_gives_503_too(api, monkeypatch):
    assert api.ask().status_code == 200
    monkeypatch.setattr(access, "PERMISSIONS_SHA256", "otro")
    assert api.ask().status_code == 503


def test_reindex_during_generation_is_not_cached(api):
    api.on_generate = lambda user: api.conn.execute(
        """UPDATE index_meta SET data = data || '{"commit": "c2"}'"""
    )
    assert api.ask().status_code == 200
    assert api.cached_rows() == 0


def test_missing_index_gives_503(api):
    api.conn.execute("DROP TABLE chunks, lexeme_df, index_meta")
    assert api.ask().status_code == 503


@pytest.mark.parametrize("meta", [{"chunking": None}, {"chunking": "windows"}, {"model": "otro"}])
def test_index_of_another_kind_gives_503(api, meta):
    # p. ej. un índice de la fase 1, que no guardaba chunking
    api.index([Chunk("handbook/support/a.md", 0, "P", "S", "sec", "decoyword")], **meta)
    assert api.ask().status_code == 503
    assert api.client.get("/api/meta").json()["index"] is None


def test_meta_lists_roles_examples_and_index(api):
    body = api.client.get("/api/meta").json()
    assert [r["id"] for r in body["roles"]] == list(ROLES)
    assert body["roles"][3] == {
        "id": "finance_legal",
        "label": "Finance & Legal",
        "groups": ["general", "finance-legal"],
    }
    # la página pinta estas carpetas: salen de access.yml, no de una copia en el JS
    assert {r["id"]: r["groups"] for r in body["roles"]} == ROLES
    assert {g["id"] for g in body["groups"]} == set(access.FOLDERS.values())
    assert len(body["examples"]) == 5
    assert all(e["role"] in ROLES for e in body["examples"])
    assert body["index"] == {"commit": "c1", "indexed_at": "2026-12-09T11:30:42+00:00"}
    api.fail["connect"] = psycopg.OperationalError("x")
    assert api.client.get("/api/meta").json()["index"] is None  # la página se puede abrir igual


def test_startup_purges_old_versions_and_survives_postgres_down(api):
    from fastapi.testclient import TestClient

    api.ask()
    api.index([Chunk("handbook/support/a.md", 0, "P", "S", "sec", "x")], commit="c2")
    assert api.cached_rows() == 1
    build = {"connect": api.connect, "embed": api.embed, "generate": api.generate}
    with TestClient(api_module.create_app(**build)):
        assert api.cached_rows() == 0
    api.conn.execute("DROP TABLE answer_cache")
    api.fail["connect"] = psycopg.OperationalError("x")
    app = api_module.create_app(**build)
    with TestClient(app, base_url="http://127.0.0.1:8010") as client:
        api.fail.clear()
        r = client.post("/api/ask", json={"question": "q", "role": "employee"})
        assert r.status_code == 200


def test_security_headers(api):
    for r in (api.ask(), api.client.get("/api/meta"), api.ask(role="admin")):
        assert r.headers["content-security-policy"] == (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self';"
            " img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "no-store"


def test_page_is_served_without_inline_or_external_code(api):
    page = api.client.get("/")
    assert page.status_code == 200
    assert "default-src 'none'" in page.headers["content-security-policy"]
    html = page.text
    assert not re.search(r"<style|\sstyle=|\son\w+=|javascript:", html, re.I)
    assert re.findall(r"<script[^>]*>[^<]*</script>", html) == [
        '<script src="app.js" defer></script>'
    ]
    links = re.findall(r'(?:src|href)="([^"]+)"', html)
    external = [u for u in links if "//" in u]
    assert external == ["https://handbook.gitlab.com/"]
    for local in set(links) - set(external):
        assert api.client.get(f"/{local}").status_code == 200


def test_page_script_never_parses_html(api):
    script = api.client.get("/app.js")
    assert script.status_code == 200
    banned = (
        r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|\beval\b|new Function"
    )
    assert not re.search(banned, script.text)
