"""Emparejado de hallazgos con la clave: reglas de la sección "Matching rule" del spec.
Todo con informes sintéticos: sin escáneres, sin red, sin API key."""

from backend.agents.tech_debt_agent.eval.match import classify, entry_keys, family_key


def finding(family, file, ls, le, rule=None, title="t"):
    return {
        "family": family,
        "severity": "high",
        "file": file,
        "line_start": ls,
        "line_end": le,
        "title": title,
        "why": "",
        "fix": "",
        "source": "x",
        "rule": rule,
    }


def report(*findings):
    fams = [
        {
            "id": i,
            "name": f"f{i}",
            "status": "ok",
            "reason": None,
            "score": 100,
            "grade": "A",
            "findings": [f for f in findings if f["family"] == i],
        }
        for i in range(1, 9)
    ]
    return {"families": fams, "score": 90, "grade": "A", "head_sha": "abc"}


def planted(id_, family, file, lines, detector="tool"):
    return {
        "id": id_,
        "repo": "r",
        "kind": "planted",
        "family": family,
        "file": file,
        "lines": lines,
        "detector": detector,
        "what": "w",
    }


def decoy(id_, family, file, lines):
    return {
        "id": id_,
        "repo": "r",
        "kind": "decoy",
        "family": family,
        "file": file,
        "lines": lines,
        "what": "w",
    }


def test_detecta_misma_familia():
    out = classify(report(finding(2, "a.py", 10, 12, "r")), [planted("p1", 2, "a.py", [11, 13])])
    assert out == {"detected": ["p1"], "wrong_family": [], "decoy_fp": [], "unplanned": []}


def test_otra_familia_no_cuenta():
    out = classify(report(finding(6, "a.py", 10, 12)), [planted("p1", 2, "a.py", [10, 12])])
    assert out["detected"] == []
    assert out["wrong_family"] == [{"id": "p1", "family": "6"}]
    assert out["unplanned"] == []


def test_la_misma_familia_gana_a_otra_familia_sobre_el_mismo_plantado():
    rep = report(finding(6, "a.py", 10, 12), finding(2, "a.py", 10, 12, "r"))
    out = classify(rep, [planted("p1", 2, "a.py", [10, 12])])
    assert out["detected"] == ["p1"]
    assert out["wrong_family"] == []


def test_senuelo_es_falso_positivo():
    rep = report(finding(2, "a.py", 55, 56, "r"))
    out = classify(rep, [decoy("d1", 2, "a.py", [55, 57])])
    assert out["decoy_fp"] == [{"id": "d1", "family": "2"}]
    assert out["detected"] == [] and out["unplanned"] == []


def test_senuelo_cuenta_para_la_familia_del_hallazgo_no_la_del_senuelo():
    out = classify(report(finding(6, "a.py", 55, 56)), [decoy("d1", 2, "a.py", [55, 57])])
    assert out["decoy_fp"] == [{"id": "d1", "family": "6"}]


def test_dos_hallazgos_sobre_un_senuelo_cuentan_una_vez():
    rep = report(finding(2, "a.py", 55, 55, "r"), finding(2, "a.py", 56, 56, "r"))
    out = classify(rep, [decoy("d1", 2, "a.py", [55, 57])])
    assert out["decoy_fp"] == [{"id": "d1", "family": "2"}]


def test_sin_lineas_casa_por_archivo():
    # hallazgo sin lineas (p. ej. dependencia en requirements.txt)
    out = classify(
        report(finding(3, "requirements.txt", None, None, "osv")),
        [planted("p1", 3, "requirements.txt", [4, 4])],
    )
    assert out["detected"] == ["p1"]
    # entrada de la clave sin lineas: decide solo el archivo
    out = classify(
        report(finding(3, "requirements.txt", 9, 9, "osv")),
        [planted("p2", 3, "requirements.txt", None)],
    )
    assert out["detected"] == ["p2"]
    # y sigue sin casar con otro archivo
    out = classify(
        report(finding(3, "other.txt", None, None, "osv")),
        [planted("p3", 3, "requirements.txt", None)],
    )
    assert out["detected"] == [] and len(out["unplanned"]) == 1


def test_una_sola_linea_si_falta_line_end():
    entry = [planted("p1", 2, "a.py", [10, 12])]
    assert classify(report(finding(2, "a.py", 11, None, "r")), entry)["detected"] == ["p1"]
    assert classify(report(finding(2, "a.py", 13, None, "r")), entry)["detected"] == []
    assert classify(report(finding(2, "a.py", 5, None, "r")), entry)["detected"] == []


def test_solape_inclusivo_en_los_bordes():
    entry = [planted("p1", 2, "a.py", [10, 12])]
    assert classify(report(finding(2, "a.py", 12, 20, "r")), entry)["detected"] == ["p1"]
    assert classify(report(finding(2, "a.py", 1, 10, "r")), entry)["detected"] == ["p1"]
    assert classify(report(finding(2, "a.py", 13, 20, "r")), entry)["detected"] == []
    assert classify(report(finding(2, "a.py", 1, 9, "r")), entry)["detected"] == []


def test_solapa_plantado_y_senuelo():
    # un hallazgo ancho cubre el plantado y el senuelo: cuenta en los dos sitios
    rep = report(finding(2, "a.py", 40, 60, "r"))
    out = classify(rep, [planted("p1", 2, "a.py", [41, 43]), decoy("d1", 2, "a.py", [55, 57])])
    assert out["detected"] == ["p1"]
    assert out["decoy_fp"] == [{"id": "d1", "family": "2"}]
    assert out["unplanned"] == []


def test_rutas_windows():
    out = classify(
        report(finding(2, "app\\db.py", 41, 43, "r")), [planted("p1", 2, "app/db.py", [41, 43])]
    )
    assert out["detected"] == ["p1"]
    out = classify(
        report(finding(2, "app/db.py", 41, 43, "r")), [planted("p1", 2, "app\\db.py", [41, 43])]
    )
    assert out["detected"] == ["p1"]


def test_rutas_con_prefijo_y_mayusculas():
    for got, want in [
        ("./app/db.py", "app/db.py"),
        ("app/db.py", "./app/db.py"),
        ("App/DB.py", "app/db.py"),
        ("app/db.py", "App/DB.py"),
    ]:
        out = classify(report(finding(2, got, 41, 43, "r")), [planted("p1", 2, want, [41, 43])])
        assert out["detected"] == ["p1"], (got, want)


def test_sin_coincidencia_es_no_planificado_con_su_referencia():
    out = classify(
        report(finding(4, "z.py", 3, 4, None, "Bare except")), [planted("p1", 4, "a.py", [3, 4])]
    )
    assert out["unplanned"] == [
        {
            "family": "4",
            "file": "z.py",
            "line_start": 3,
            "line_end": 4,
            "rule": None,
            "title": "Bare except",
        }
    ]


def test_familia5_se_separa_por_rule():
    assert family_key(finding(5, "a.py", 1, 2, rule="CCN")) == "5-tool"
    assert family_key(finding(5, "a.py", 1, 2, rule=None)) == "5-llm"
    assert family_key(finding(2, "a.py", 1, 2, rule=None)) == "2"
    out = classify(report(finding(5, "a.py", 1, 2, "CCN")), [decoy("d1", 5, "a.py", [1, 5])])
    assert out["decoy_fp"] == [{"id": "d1", "family": "5-tool"}]
    out = classify(report(finding(5, "a.py", 1, 2, None)), [decoy("d1", 5, "a.py", [1, 5])])
    assert out["decoy_fp"] == [{"id": "d1", "family": "5-llm"}]


def test_clave_de_entrada_familia5_sale_del_detector():
    assert entry_keys(planted("p", 5, "a", [1, 1], "tool")) == ["5-tool"]
    assert entry_keys(planted("p", 5, "a", [1, 1], "llm")) == ["5-llm"]
    assert entry_keys(planted("p", 2, "a", [1, 1], "tool")) == ["2"]
    # los senuelos de la familia 5 no tienen detector: cuentan en las dos
    assert entry_keys(decoy("d", 5, "a", [1, 1])) == ["5-tool", "5-llm"]
    assert entry_keys(decoy("d", 2, "a", [1, 1])) == ["2"]


def test_familia5_llm_detecta_plantado_de_herramienta_por_familia_entera():
    # se empareja por la familia 1-8 del analizador; la clave 5-tool/5-llm solo reparte metricas
    out = classify(
        report(finding(5, "a.py", 1, 9, None)), [planted("p", 5, "a.py", [1, 9], "tool")]
    )
    assert out["detected"] == ["p"]
