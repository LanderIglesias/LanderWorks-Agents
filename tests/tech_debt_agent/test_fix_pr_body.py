import copy
import re

import pytest

from backend.agents.tech_debt_agent.fix.pr_body import (
    MAX_BODY,
    REVIEW_NOTICE,
    batch_commits,
    build_pr_body,
)


def finding(sev, title, file, line, family):
    return {"severity": sev, "title": title, "file": file, "line_start": line, "family": family}


REPORT = {
    "repo": "ana/senior-cleanup-demo-py",
    "head_sha": "abc1234def5678",
    "score": 41,
    "families": [
        {"id": 1, "name": "Secretos"},
        {"id": 2, "name": "Vulnerabilidades en código"},
        {"id": 4, "name": "Manejo de errores"},
        {"id": 6, "name": "Basura de depuración"},
        {"id": 7, "name": "Tests fantasma"},
    ],
}

PLAN = {
    "batches": [
        {
            "id": 1,
            "mode": "auto",
            "family": 6,
            "findings": [finding("low", "print()", "app.py", 3, 6)] * 3,
        },
        {
            "id": 2,
            "mode": "auto",
            "family": 4,
            "findings": [finding("medium", "except vacío", "app.py", 9, 4)],
        },
        {
            "id": 3,
            "mode": "auto",
            "family": 7,
            "findings": [finding("high", "Test sin asserts", "tests/test_app.py", 12, 7)],
        },
        {
            "id": 4,
            "mode": "confirm",
            "family": 2,
            "findings": [finding("critical", "SQL injection", "db.py", 20, 2)],
        },
        {
            "id": 5,
            "mode": "confirm",
            "family": 2,
            "findings": [finding("high", "eval()", "util.py", 5, 2)],
        },
    ],
    "history_only": [
        {"file": "config.py", "rule": "history:generic-api-key", "title": "Secreto expuesto"}
    ],
    "rejected": [{"file": "/etc/x", "title": "raro", "reason": "ruta absoluta"}],
    "not_analyzed": [{"id": 8, "name": "Huella de IA", "reason": "no disponible"}],
}

PROGRESS = {
    "batches": {
        "1": {"status": "applied", "note": ""},
        "2": {"status": "reverted", "note": "rompe tests/test_app.py::test_load"},
        "3": {
            "status": "skipped",
            "note": "test rojo: tests/test_app.py::test_coupon_vip_member · el cupón VIP no descuenta",
        },
        "4": {"status": "skipped", "note": "parametrizar la consulta"},
        "5": {"status": "skipped", "note": "quitar eval"},
    }
}

PROPOSALS = {
    4: 'Usar parámetros en la consulta.\n\n```diff\n-cur.execute(f"SELECT {x}")\n+cur.execute("SELECT ?", (x,))\n```\n',
    5: "Cambiar eval por ast.literal_eval.\n\n-eval(s)\n+ast.literal_eval(s)\n",
}


@pytest.fixture
def fx():
    return {
        "report": copy.deepcopy(REPORT),
        "plan": copy.deepcopy(PLAN),
        "progress": copy.deepcopy(PROGRESS),
        "proposals": dict(PROPOSALS),
        "commits": {1: "4c5d6e7"},
    }


def section(body, title):
    """Texto de una sección ### hasta la siguiente."""
    after = body.split(f"### {title}", 1)[1]
    return after.split("\n### ", 1)[0]


def test_secciones_y_aviso(fx):
    body = build_pr_body(**fx)
    lines = body.splitlines()
    assert lines[0] == "## senior-cleanup · ana/senior-cleanup-demo-py @ abc1234"
    assert lines[2] == REVIEW_NOTICE
    assert "3 hallazgos arreglados en 1 commit" in body and "41/100" in body
    for s in (
        "### Aplicado",
        "### Revertidos",
        "### Posibles bugs",
        "### Propuestas que requieren revisión humana",
        "<details>",
    ):
        assert s in body
    assert "Lote 1 · Basura de depuración · 3 hallazgos · 4c5d6e7" in section(body, "Aplicado")
    assert "test_load" in section(body, "Revertidos")


def test_test_rojo_va_a_posibles_bugs(fx):
    body = build_pr_body(**fx)
    bugs = section(body, "Posibles bugs")
    assert "test_coupon_vip_member" in bugs and "Tests fantasma" in bugs
    assert "test_coupon_vip_member" not in section(body, "Propuestas")


def test_lote_parcial_cuenta_solo_lo_arreglado(fx):
    # Ejecución real en demo-py: lote de 2 hallazgos, 1 arreglado y 1 descartado con test rojo.
    fx["plan"]["batches"][2]["findings"] *= 2
    fx["progress"]["batches"]["3"] = {
        "status": "applied",
        "note": "parcial: test_books · test rojo: t::test_vip · aplica 0.9 en vez de 0.8",
    }
    fx["commits"][3] = "8b18239"
    body = build_pr_body(**fx)
    assert "4 hallazgos arreglados en 2 commits" in body
    applied = section(body, "Aplicado")
    assert "Lote 3 · Tests fantasma · 1 hallazgo · 8b18239 · `parcial: test_books`" in applied
    assert "test_vip" not in applied
    bugs = section(body, "Posibles bugs")
    assert "Lote 3 · Tests fantasma · `test rojo: t::test_vip · aplica 0.9 en vez de 0.8`" in bugs


def test_nota_con_mas_tests_rojos_que_hallazgos_no_da_negativos(fx):
    fx["progress"]["batches"]["3"] = {"status": "applied", "note": "test rojo: a · test rojo: b"}
    fx["commits"][3] = "8b18239"
    applied = section(build_pr_body(**fx), "Aplicado")
    assert "Lote 3 · Tests fantasma · 0 hallazgos" in applied and "-1" not in applied


def test_propuestas_con_diff_legible(fx):
    body = build_pr_body(**fx)
    props = section(body, "Propuestas")
    assert "<summary>[1/2] critical · SQL injection · db.py:20</summary>" in props
    assert "<summary>[2/2] high · eval() · util.py:5</summary>" in props
    # Cada propuesta, entera en un bloque diff: las líneas +/- se colorean y no hay vallas anidadas.
    assert props.count("```diff") == 2 and props.count("```") == 4
    assert '+cur.execute("SELECT ?", (x,))' in props and "+ast.literal_eval(s)" in props


def test_sin_texto_de_propuesta_usa_la_nota(fx):
    del fx["proposals"][5]
    assert "quitar eval" in section(build_pr_body(**fx), "Propuestas")


def test_historial_avisa_de_rotar(fx):
    out = section(build_pr_body(**fx), "Fuera de este PR")
    assert "config.py" in out and "rota" in out.lower()
    assert "Huella de IA" in out and "ruta absoluta" in out


def test_trunca_sin_perder_el_aviso(fx):
    fx["proposals"][4] = "x" * 100_000
    body = build_pr_body(**fx)
    assert len(body) <= MAX_BODY
    assert body.splitlines()[2] == REVIEW_NOTICE
    assert "truncad" in body
    # La propuesta que no cabe se omite entera; las demás y "Fuera de este PR" siguen.
    assert "+ast.literal_eval(s)" in body and "rota" in section(body, "Fuera de este PR").lower()
    assert body.count("<details>") == body.count("</details>")


def test_trunca_aunque_lo_fijo_no_quepa(fx):
    fx["plan"]["rejected"] = [
        {"file": f"f{i}.py", "title": "t" * 200, "reason": "r"} for i in range(1000)
    ]
    body = build_pr_body(**fx)
    assert len(body) <= MAX_BODY and body.splitlines()[2] == REVIEW_NOTICE and "truncad" in body


def test_secciones_vacias_se_omiten(fx):
    fx["progress"]["batches"]["2"] = {"status": "applied", "note": ""}
    body = build_pr_body(**fx)
    assert "### Revertidos" not in body


def test_texto_del_contenedor_no_menciona_ni_inyecta_html(fx):
    fx["progress"]["batches"]["2"]["note"] = "rompe @octocat <img src=x> `x`"
    fx["proposals"][4] = "hola @octocat </details><script>x</script>\n```\nfin"
    fx["plan"]["batches"][3]["findings"][0]["title"] = "<b>@octocat</b>"
    body = build_pr_body(**fx)
    outside = body.replace("```diff", "```")
    # Fuera de los bloques de código no queda ninguna mención ni etiqueta sin escapar.
    # Las menciones dentro de código (bloque o en línea) no notifican en GitHub.
    prose = re.sub(r"`[^`\n]*`", "", "".join(outside.split("```")[0::2]))
    assert (
        "@octocat" not in prose
        and "<img" not in prose
        and "<script" not in prose
        and "<b>" not in prose
    )
    # Un </details> dentro del bloque de código es texto; fuera, las etiquetas cuadran.
    assert prose.count("<details>") == prose.count("</details>") == 2


def test_batch_commits():
    log = [
        ("abc1234", "fix(senior-cleanup): lote 2 · Basura · 3 hallazgos"),
        ("def5678", "fix(senior-cleanup): lote 10 · Errores · 1 hallazgos · test rojo: t::x"),
        ("0000000", "chore: otra cosa"),
    ]
    assert batch_commits(log) == {2: "abc1234", 10: "def5678"}
