from backend.agents.tech_debt_agent.fix.scrub import scrub


def test_scrub_quita_credenciales():
    out = scrub(
        "Authorization: Basic abc123\nx-api-key: sk-ant-api03-XYZ\n"
        "ghp_aaaa github_pat_bbb sk-ant-api03-Q_w-e"
    )
    for s in ("abc123", "sk-ant-api03-XYZ", "ghp_aaaa", "github_pat_bbb", "Q_w-e"):
        assert s not in out
    assert "Authorization: ***" in out


def test_scrub_cabeceras_sin_distinguir_mayusculas():
    assert "secreto" not in scrub("AUTHORIZATION: Bearer secreto\nX-Api-Key: secreto")


def test_scrub_cabecera_a_mitad_de_linea():
    # git escribe "fatal: ..." delante; antes solo se limpiaba al inicio de línea.
    out = scrub("fatal: Authorization: Basic abc123\nsiguiente línea")
    assert "abc123" not in out and "siguiente línea" in out


def test_scrub_recorta_por_el_final():
    assert scrub("a" * 3000 + "FIN").endswith("FIN")
    assert len(scrub("a" * 3000)) == 2000


def test_scrub_texto_normal_intacto():
    assert scrub("fatal: repository not found") == "fatal: repository not found"
