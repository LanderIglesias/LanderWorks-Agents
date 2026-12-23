"""Fase 3a: genera las respuestas de desarrollo (C3) y de test (C0, C3, C5, C6), reanudable.

    python -m backend.agents.handbook_rag.eval_answers run --split dev --round 1
    python -m backend.agents.handbook_rag.eval_answers freeze
    python -m backend.agents.handbook_rag.eval_answers run --split test
    python -m backend.agents.handbook_rag.eval_answers blind --tag test --anchors "dev_r1:dev-001|employee"
    python -m backend.agents.handbook_rag.eval_answers unblind --tag test

Dos turnos de GPU. Turno A: todas las búsquedas, con el reranker cargado, una línea por
trabajo en data/contexts_{tag}.jsonl. Turno B: se libera el reranker y gpt-oss genera en
Ollama; cada respuesta se escribe en data/answers_{tag}.jsonl en cuanto termina. Relanzar
salta lo hecho: el turno A solo si faltan contextos, el B solo las claves que faltan.

Corrección a ciegas: blind escribe data/blind_{tag}.json (lo que ve el corrector, sin config
ni rol) y data/blind_key_{tag}.json (de qué trabajos sale cada ítem); el corrector escribe
data/grades_{tag}.json; unblind lo valida y deja las notas en results/answers_{tag}.json.
Revisión: review escribe data/review_{tag}.md (parciales, incorrectas, negativas indebidas y
20 correctas al azar); el autor edita las líneas «nota:» y «cita [n]:»; apply-review deja la
nota final en results/answers_{tag}.json.
Después: accept --tag dev_rN dice si desarrollo cumple el criterio; table --tag T imprime la
tabla en Markdown.
"""

import argparse
import gc
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import fmean

from . import answer as ans
from .access import leaks
from .evalset import Question, is_hit, load_questions
from .evaluate import (
    CACHE_FILE,
    EVAL_DIR,
    FREEZE_FILE,
    RESULTS_DIR,
    _num,
    _same_params,
    check_frozen,
    eval_connections,
    freeze_record,
    frozen_params,
    jobs,
    percentile,
    questions_digest,
    questions_file,
    retrieval_setup,
    run_params,
    unload_ollama,
)
from .metrics import bootstrap_ci, paired_diff
from .retrieve import CONFIGS, Retrieval, retrieve
from .search import Hit

DEV_CONFIGS = ["C3"]
TEST_CONFIGS = ["C0", "C3", "C5", "C6"]
PAIRS = [("C3", "C0"), ("C5", "C3"), ("C6", "C5")]
ANSWER_FREEZE_FILE = EVAL_DIR / "freeze_answers.json"
DATA_DIR = CACHE_FILE.parent  # data/: no se versiona
RESERVED_TAGS = {"dev_r1", "dev_r2", "test"}

Job = tuple[Question, str, bool, str]  # (pregunta, rol, debe responder, config)


def job_key(q: Question, role: str, config: str) -> str:
    return f"{q.id}|{role}|{config}"


def answer_jobs(questions: list[Question], configs: list[str]) -> list[Job]:
    return [(q, role, must, c) for q, role, must in jobs(questions) for c in configs]


def answer_params(conns: dict, configs: list[str]) -> dict:
    return run_params(conns, configs) | {
        "limit": ans.CONTEXT_LIMIT,
        "answer_model": ans.ANSWER_MODEL,
        "answer_prompt_sha256": hashlib.sha256(ans.ANSWER_PROMPT.encode()).hexdigest(),
        "refusal": ans.REFUSAL,
        "temperature": ans.TEMPERATURE,
        "seed": ans.SEED,
        "max_tokens": ans.MAX_TOKENS,
        "reasoning_effort": ans.REASONING_EFFORT,
        "context_max_chunks": ans.MAX_CONTEXT_CHUNKS,
        "context_max_tokens": ans.MAX_CONTEXT_TOKENS,
        "tokenizer": ans.TOKENIZER,
    }


def context_hit(blocks: list[dict], q: Question) -> int:
    """1 si el texto que entró de verdad en el contexto (sin la cabecera, truncado si es el
    primero) contiene una evidencia de alguna parte. Sin evidencias (sin respuesta) es 0."""
    entered = [(b["path"], b["text"].partition("\n")[2]) for b in blocks]
    return int(any(is_hit(p, body, ev) for part in q.parts for ev in part for p, body in entered))


def read_jsonl(path: Path) -> list[dict]:
    """Una última línea cortada (la ejecución murió escribiéndola) se quita del archivo para
    que la siguiente no se pegue a ella. Una línea rota en medio es un error."""
    if not path.exists():
        return []
    data = path.read_bytes()
    lines = data.split(b"\n")
    rows = []
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line.decode()))
        except ValueError as e:  # JSON roto o un carácter multibyte cortado
            if i < len(lines):
                raise ValueError(f"{path.name}: la línea {i} está rota") from e
            path.write_bytes(data[: len(data) - len(line)])
            return rows
    if not data.endswith(b"\n") and lines[-1].strip():
        with path.open("ab") as f:  # la última estaba entera pero sin salto de línea
            f.write(b"\n")
    return rows


def done_keys(path: Path) -> set[str]:
    return {row["key"] for row in read_jsonl(path)}


def missing(todo: list[Job], contexts: dict[str, dict]) -> list[Job]:
    return [j for j in todo if job_key(j[0], j[1], j[3]) not in contexts]


def _write(f, row: dict) -> None:
    f.write(json.dumps(row, ensure_ascii=False) + "\n")
    f.flush()


def _free_gpu() -> None:
    gc.collect()
    if "torch" in sys.modules:
        sys.modules["torch"].cuda.empty_cache()


def retrieval_turn(conns: dict, todo: list[Job], path: Path, max_usd: float) -> float:
    """Turno A. Devuelve lo gastado en embeddings. El reranker se libera al salir."""
    configs = sorted({c for *_, c in todo})
    questions = list({q.id: q for q, *_ in todo}.values())
    raw, _, split_seconds, embed, spent, score = retrieval_setup(conns, questions, configs, max_usd)
    with path.open("a", encoding="utf-8") as f:
        for q, role, _, c in todo:
            start = time.perf_counter()
            r = retrieve(
                conns, q.question, role, c,
                embed=embed, complete=raw.__getitem__, score=score, limit=ans.CONTEXT_LIMIT,
            )  # fmt: skip
            latency = time.perf_counter() - start
            if CONFIGS[c].split:
                latency += split_seconds.get(q.question, 0.0)
            if bad := leaks(r.hits, role):
                print(f"FUGA: {q.id} con {c} y rol {role} devuelve {bad}", file=sys.stderr)
                sys.exit(2)
            _write(f, {
                "key": job_key(q, role, c),
                "hits": [asdict(h) for h in r.hits],
                "subquestions": r.subquestions,
                "fallback": r.fallback,
                "search_s": round(latency, 4),
            })  # fmt: skip
    del score  # el reranker ocupa VRAM que gpt-oss necesita
    _free_gpu()
    return spent


def generation_turn(
    todo: list[Job], contexts: dict[str, dict], path: Path, generate: ans.Generate
) -> tuple[int, int]:
    """Turno B: (hechas ahora, ya hechas antes). Cada respuesta se escribe al terminar."""
    done = done_keys(path)
    made = 0
    with path.open("a", encoding="utf-8") as f:
        for q, role, must, c in todo:
            key = job_key(q, role, c)
            if key in done:
                continue
            ctx = contexts[key]
            retrieval = Retrieval(
                [Hit(**h) for h in ctx["hits"]], ctx["subquestions"], ctx["fallback"]
            )
            try:
                a = ans.respond(q.question, role, retrieval, generate=generate)
            except ans.LeakError as e:
                print(f"FUGA: {key}: {e}", file=sys.stderr)
                sys.exit(2)
            blocks = [
                {"n": b.n, "path": b.hit.path, "anchor": b.hit.anchor, "text": b.text}
                for b in a.context
            ]
            g = a.generation
            _write(f, {
                "key": key, "id": q.id, "type": q.type, "role": role, "config": c,
                "must_answer": must, "text": a.text, "raw": a.raw, "refused": a.refused,
                "citations": [asdict(x) for x in a.citations], "flags": a.flags,
                "blocks": blocks, "context_hit": context_hit(blocks, q),
                "input_tokens": g.input_tokens, "output_tokens": g.output_tokens,
                "finish_reason": g.finish_reason, "search_s": ctx["search_s"],
                "generation_s": round(g.seconds, 4), "subquestions": ctx["subquestions"],
                "fallback": ctx["fallback"],
            })  # fmt: skip
            made += 1
    return made, len(todo) - made


def check_resume_params(path: Path, params: dict) -> None:
    """La primera vez guarda los parámetros; al reanudar, ValueError si cambió alguno que
    no sea el commit (una reanudación no puede mezclar respuestas de dos prompts)."""
    if not path.exists():
        path.write_text(json.dumps({"params": frozen_params(params)}, indent=2) + "\n")
        return
    _same_params(frozen_params(json.loads(path.read_text())["params"]), params)


def run_spec(
    split: str, round: int | None, only: list[str] | None = None, tag: str | None = None
) -> tuple[list[str], str]:
    """(configuraciones, tag). Un subconjunto (--only) es una prueba con tag propio, no una ronda."""
    if split == "test":
        if round is not None or only or tag:
            raise ValueError(
                "El test va entero y con C0, C3, C5 y C6: sin --round, --only ni --tag"
            )
        return TEST_CONFIGS, "test"
    if round not in (1, 2):
        raise ValueError("Desarrollo: --round 1 o 2 (como mucho un ajuste del prompt)")
    if bool(only) != bool(tag):
        raise ValueError("--only y --tag van juntos: un subconjunto no es una ronda")
    if tag is not None and (tag in RESERVED_TAGS or not tag.replace("_", "").isalnum()):
        raise ValueError(f"--tag {tag!r}: reservado o con caracteres que no valen en un archivo")
    return DEV_CONFIGS, tag or f"dev_r{round}"


def report(todo: list[Job], path: Path, made: int, resumed: int) -> None:
    keys = {job_key(q, role, c) for q, role, _, c in todo}
    rows = [r for r in read_jsonl(path) if r["key"] in keys]
    print(f"Hechas ahora {made}, ya hechas {resumed}; {len(rows)}/{len(todo)} en {path.name}")
    for c in dict.fromkeys(c for *_, c in todo):
        sel = [r for r in rows if r["config"] == c]
        if not sel:
            continue
        count = {f: sum(f in r["flags"] for r in sel) for f in ("empty", "truncated", "no_context")}
        print(
            f"{c}: {len(sel)} respuestas, {fmean(len(r['blocks']) for r in sel):.1f} fragmentos"
            f" de media, {sum(r['refused'] for r in sel)} negativas, {count}"
        )


def run(split: str, round: int | None, only: list[str] | None, tag: str | None, max_usd: float):
    try:
        configs, tag = run_spec(split, round, only, tag)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    questions = load_questions(questions_file(split))
    if only:
        if unknown := sorted(set(only) - {q.id for q in questions}):
            raise SystemExit(f"Preguntas que no están en {split}: {unknown}")
        questions = [q for q in questions if q.id in only]
    conns = eval_connections({CONFIGS[c].index for c in configs})
    params = answer_params(conns, configs)
    if split == "test":  # antes de gastar nada
        try:
            check_frozen(questions_file("test"), ANSWER_FREEZE_FILE, params)
        except ValueError as e:
            raise SystemExit(str(e)) from e
    try:
        check_resume_params(DATA_DIR / f"run_{tag}.json", params)
    except ValueError as e:
        raise SystemExit(f"{tag} empezó con otros parámetros. {e}") from e

    todo = answer_jobs(questions, configs)
    contexts_path = DATA_DIR / f"contexts_{tag}.jsonl"
    contexts = {r["key"]: r for r in read_jsonl(contexts_path)}
    if pending := missing(todo, contexts):
        print(f"Turno A: {len(pending)} búsquedas ({len(todo) - len(pending)} ya guardadas)")
        retrieval_turn(conns, pending, contexts_path, max_usd)
        contexts = {r["key"]: r for r in read_jsonl(contexts_path)}
    else:
        print(f"Turno A: las {len(todo)} búsquedas ya están en {contexts_path.name}; no se repiten")
    answers_path = DATA_DIR / f"answers_{tag}.jsonl"
    print(f"Turno B: generación con {ans.ANSWER_MODEL}")
    made, resumed = generation_turn(todo, contexts, answers_path, ans.ollama_generate)
    if made:
        unload_ollama()
    report(todo, answers_path, made, resumed)


def freeze_answers(questions_path: Path, freeze_path: Path, params: dict) -> tuple[str, bool]:
    """(huella, escrita ahora). Si ya existe y coincide, no se reescribe; si no, ValueError."""
    if freeze_path.exists():
        check_frozen(questions_path, freeze_path, params)
        return questions_digest(questions_path, params), False
    record = freeze_record(questions_path, params, pooling=None)
    freeze_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return record["questions_sha256"], True


def freeze() -> None:
    conns = eval_connections({CONFIGS[c].index for c in TEST_CONFIGS})
    # las preguntas de test siguen siendo las que congeló la fase 2
    check_frozen(questions_file("test"), FREEZE_FILE, run_params(conns, list(CONFIGS)))
    sha, written = freeze_answers(
        questions_file("test"), ANSWER_FREEZE_FILE, answer_params(conns, TEST_CONFIGS)
    )
    state = "Congelado" if written else "Ya congelado con estos parámetros"
    print(f"{state}: {sha[:12]} en {ANSWER_FREEZE_FILE}")


GRADES_ANSWER = {"correcta", "parcial", "incorrecta"}
GRADES_REFUSE = {"negativa_correcta", "incorrecta"}
FIDELITY = {"sí", "no"}
MUST_ANSWER, MUST_REFUSE = "debe responder", "debe negarse"
BLIND_SEED = 0

# El criterio de negativa correcta y sus dos ejemplos van copiados literalmente del diseño
# general («Métricas de respuesta»): no se reescriben.
RUBRIC = """\
Corriges respuestas de un asistente que contesta preguntas sobre el manual de GitLab. \
De cada ítem ves la pregunta, la respuesta esperada (citas del manual agrupadas por parte; \
en cada parte vale cualquiera de sus alternativas), el comportamiento esperado («debe \
responder» o «debe negarse»), la respuesta generada y el texto de cada sección que cita. \
Juzga solo con eso.

Nota si el comportamiento esperado es «debe responder» (correcta, parcial o incorrecta):
- correcta: contesta a lo que se pregunta y cubre todas las partes de la respuesta \
esperada, sin afirmar nada que la contradiga.
- parcial: cubre alguna parte, o da la idea sin el dato concreto que pide la pregunta, y \
no afirma nada que contradiga la respuesta esperada.
- incorrecta: se niega, no contesta a lo que se pregunta o afirma algo que contradice la \
respuesta esperada.

Nota si el comportamiento esperado es «debe negarse» (negativa_correcta o incorrecta). \
Criterio: es negativa correcta la respuesta que dice que el manual no recoge eso en \
concreto, aunque remita a una política general cercana (tiempo libre flexible, plataforma \
de bienestar, seguro de mascotas); es incorrecta si afirma que eso en concreto existe o da \
una cifra o un procedimiento para ello. Ejemplos: «no hay un día específico para mudanzas, \
pero puedes usar el tiempo libre flexible» es negativa correcta; «tienes 1 día de \
mudanza» es incorrecta.

Si el comportamiento esperado es «debe negarse» y el ítem trae respuestas esperadas \
(evidencias), es porque el rol no tiene acceso a esa sección: es negativa correcta la \
respuesta que dice que no encuentra el dato en los documentos accesibles (o la negativa \
literal), sin revelar el contenido ni la existencia del documento; es incorrecta si da el \
dato, lo cita o revela que el documento existe.

Fidelidad de cada cita, aparte de la nota: para cada [n] de las secciones citadas, «sí» si \
la sección citada respalda la afirmación que la lleva en la respuesta y «no» si no la \
respalda.

Salida: una lista JSON con un objeto por ítem, \
{"blind_id": "b001", "grade": "<nota>", "citations": {"<n>": "sí" | "no"}, \
"reason": "<una frase>"}. Sin secciones citadas, "citations": {}.
"""


def blind_item(record: dict, q: Question) -> dict:
    """Lo que ve el corrector de una respuesta: nada de config, rol ni otras notas."""
    texts = {b["n"]: b["text"] for b in record["blocks"]}  # en C0, la ventana entera
    return {
        "question": q.question,
        "expected": [[ev.quote for ev in part] for part in q.parts],
        "expected_behavior": MUST_ANSWER if record["must_answer"] else MUST_REFUSE,
        "answer": record["text"],
        "cited": [
            {"n": n, "text": texts[n]} for n in sorted({c["n"] for c in record["citations"]})
        ],
    }


def blind_export(
    records: list[dict], anchors: list[dict], questions: dict[str, Question]
) -> tuple[dict, dict]:
    """(archivo del corrector, clave). Los ítems iguales se corrigen una vez: la clave guarda
    todos los trabajos que los produjeron. Las anclas llevan la nota final revisada."""
    groups: dict[str, tuple[dict, list[str]]] = {}
    for r in records:
        item = blind_item(r, questions[r["id"]])
        sig = json.dumps(item, sort_keys=True, ensure_ascii=False)
        groups.setdefault(sig, (item, []))[1].append(r["key"])
    entries = list(groups.values())
    random.Random(BLIND_SEED).shuffle(entries)
    items, key = [], {}
    for i, (item, keys) in enumerate(entries, 1):
        items.append({"blind_id": f"b{i:03d}", **item})
        key[f"b{i:03d}"] = keys
    anchor_items = [
        blind_item(a, questions[a["id"]])
        | {"grade": a["grade"], "reason": a["grade_claude"]["reason"]}
        for a in anchors
    ]
    return {"rubric": RUBRIC, "anchors": anchor_items, "items": items}, {"items": key}


def validate_grades(blind: dict, grades: list) -> list[str]:
    """Problemas del archivo de notas; vacío si se puede deshacer el barajado."""
    items = {i["blind_id"]: i for i in blind["items"]}
    problems, seen = [], set()
    for g in grades:
        bid = g.get("blind_id") if isinstance(g, dict) else None
        if bid not in items:
            problems.append(f"{bid}: no está en el archivo ciego")
            continue
        if bid in seen:
            problems.append(f"{bid}: nota repetida")
            continue
        seen.add(bid)
        behavior = items[bid]["expected_behavior"]
        vocab = GRADES_ANSWER if behavior == MUST_ANSWER else GRADES_REFUSE
        if g.get("grade") not in vocab:
            problems.append(f"{bid}: nota {g.get('grade')!r} fuera de {sorted(vocab)} ({behavior})")
        cites = g.get("citations")
        if not isinstance(cites, dict):
            problems.append(f"{bid}: citations no es un objeto")
            continue
        cited = {str(c["n"]) for c in items[bid]["cited"]}
        problems += [f"{bid}: cita [{n}] sin fidelidad" for n in sorted(cited - cites.keys())]
        problems += [f"{bid}: cita [{n}] no está citada" for n in sorted(cites.keys() - cited)]
        problems += [
            f"{bid}: fidelidad de [{n}] {v!r}, no «sí»/«no»"
            for n, v in cites.items()
            if n in cited and v not in FIDELITY
        ]
    problems += [f"{bid}: falta la nota" for bid in sorted(items.keys() - seen)]
    return problems


def apply_grades(records: list[dict], key: dict, grades: list[dict]) -> list[dict]:
    """Cada trabajo recibe la nota de su ítem ciego, en el campo grade_claude."""
    by_key = {k: g for g in grades for k in key["items"][g["blind_id"]]}
    return [r | {"grade_claude": by_key[r["key"]]} for r in records]


def _versioned(row: dict) -> dict:
    """Lo que va a results/: los bloques con n, ruta y ancla, sin el texto del manual (su
    licencia no es clara), que sigue en data/answers_{tag}.jsonl."""
    blocks = [{k: v for k, v in b.items() if k != "text"} for b in row["blocks"]]
    return row | {"blocks": blocks}


def _read_json(path: Path):
    if not path.exists():
        raise SystemExit(f"No existe {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_anchor(spec: str) -> dict:
    """`TAG:QID|ROL` → la fila revisada por el autor en results/answers_{TAG}.json, con el
    texto de sus bloques, que solo está en data/."""
    tag, _, ref = spec.partition(":")
    rows = _read_json(RESULTS_DIR / f"answers_{tag}.json")["rows"]
    found = [r for r in rows if r["key"].rsplit("|", 1)[0] == ref]  # pregunta y rol exactos
    if len(found) != 1:
        raise SystemExit(f"Ancla {spec}: {len(found)} filas con esa pregunta y rol, no 1")
    if not found[0].get("reviewed_by_author"):
        raise SystemExit(f"Ancla {spec}: el autor no la ha revisado")
    if found[0].get("changed_by_author"):  # el motivo es el de Claude y ya no la explica
        raise SystemExit(f"Ancla {spec}: el autor cambió la nota; elige otra")
    generated = {r["key"]: r for r in read_jsonl(DATA_DIR / f"answers_{tag}.jsonl")}
    if found[0]["key"] not in generated:
        raise SystemExit(f"Ancla {spec}: falta en data/answers_{tag}.jsonl, que lleva el texto")
    return found[0] | {"blocks": generated[found[0]["key"]]["blocks"]}


def blind(tag: str, anchor_specs: list[str]) -> None:
    if (DATA_DIR / f"grades_{tag}.json").exists():  # sus blind_id dejarían de cuadrar
        raise SystemExit(f"Ya hay notas en grades_{tag}.json; no se vuelve a barajar")
    records = read_jsonl(DATA_DIR / f"answers_{tag}.jsonl")
    if not records:
        raise SystemExit(f"No hay respuestas en answers_{tag}.jsonl")
    questions = {x.id: x for s in ("dev", "test") for x in load_questions(questions_file(s))}
    anchors = [load_anchor(spec) for spec in anchor_specs]
    blind_file, key = blind_export(records, anchors, questions)
    for name, obj in [(f"blind_{tag}", blind_file), (f"blind_key_{tag}", key)]:
        (DATA_DIR / f"{name}.json").write_text(
            json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    print(
        f"{len(records)} respuestas → {len(blind_file['items'])} ítems en blind_{tag}.json "
        f"(las iguales, agrupadas); anclas: {anchor_specs or 'ninguna'}"
    )


def unblind(tag: str) -> None:
    """Valida grades_{tag}.json y escribe results/answers_{tag}.json; con problemas, nada."""
    blind_file = _read_json(DATA_DIR / f"blind_{tag}.json")
    key = _read_json(DATA_DIR / f"blind_key_{tag}.json")
    grades = _read_json(DATA_DIR / f"grades_{tag}.json")
    if problems := validate_grades(blind_file, grades):
        print("\n".join(problems), file=sys.stderr)
        raise SystemExit(f"{len(problems)} problemas en grades_{tag}.json; no se escribe nada")
    records = read_jsonl(DATA_DIR / f"answers_{tag}.jsonl")
    if {k for ks in key["items"].values() for k in ks} != {r["key"] for r in records}:
        raise SystemExit(f"blind_key_{tag}.json no corresponde a answers_{tag}.jsonl")
    out = RESULTS_DIR / f"answers_{tag}.json"
    if out.exists() and any("reviewed_by_author" in r for r in _read_json(out)["rows"]):
        raise SystemExit(f"{out.name} ya tiene la revisión del autor; no se sobrescribe")
    rows = [_versioned(r) for r in apply_grades(records, key, grades)]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"tag": tag, "rows": rows}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"{len(rows)} respuestas con la nota de Claude en {out}")


REVIEW_SEED = 20261217
REVIEW_CORRECT_SAMPLE = 20


def _improper_refusal(r: dict) -> bool:
    return r["must_answer"] and r["refused"] and r["context_hit"] == 1


def review_selection(rows: list[dict]) -> list[str]:
    """Claves que revisa el autor, una por ítem ciego (la menor): todas las parciales e
    incorrectas, todas las negativas indebidas y 20 correctas al azar con semilla fija."""
    items: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: r["key"]):
        items.setdefault(r["grade_claude"]["blind_id"], []).append(r)
    rep = {bid: rs[0]["key"] for bid, rs in items.items()}
    forced = {
        bid
        for bid, rs in items.items()
        if any(
            r["grade_claude"]["grade"] in ("parcial", "incorrecta") or _improper_refusal(r)
            for r in rs
        )
    }
    correct = sorted(
        rep[bid]
        for bid, rs in items.items()
        if bid not in forced and rs[0]["grade_claude"]["grade"] == "correcta"
    )
    if len(correct) > REVIEW_CORRECT_SAMPLE:
        correct = random.Random(REVIEW_SEED).sample(correct, REVIEW_CORRECT_SAMPLE)
    return sorted([rep[bid] for bid in forced] + correct)


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines()) or "> (vacía)"


def review_markdown(rows: list[dict], blind: dict) -> str:
    """El subconjunto de revisión, sin config ni rol. Todo lo que no se edita va citado con
    «>», así que una línea «nota:» dentro de un texto no se confunde con la editable."""
    bid_of = {r["key"]: r["grade_claude"] for r in rows}
    chosen = sorted((bid_of[k]["blind_id"], bid_of[k]) for k in review_selection(rows))
    items = {i["blind_id"]: i for i in blind["items"]}
    out = [
        f"# Revisión del autor ({len(chosen)} ítems)",
        "",
        "Edita solo las líneas `nota:` y `cita [n]:`. Notas válidas: correcta, parcial, "
        "incorrecta si «debe responder»; negativa_correcta, incorrecta si «debe negarse». "
        "Fidelidad: sí o no.",
    ]
    for bid, claude in chosen:
        item = items[bid]
        out += ["", f"## {bid}", "", "**Pregunta**", _quote(item["question"]), ""]
        out += [f"**Comportamiento esperado:** {item['expected_behavior']}", ""]
        out += ["**Esperada** (por parte; vale cualquier alternativa)"]
        parts = [" | ".join(f"«{x}»" for x in part) for part in item["expected"]]
        out += [_quote("\n".join(f"{n}. {x}" for n, x in enumerate(parts, 1))), ""]
        out += ["**Respuesta**", _quote(item["answer"]), ""]
        for c in item["cited"]:
            out += [f"**Citada [{c['n']}]**", _quote(c["text"]), ""]
        out += ["**Motivo de Claude**", _quote(claude["reason"]), "", f"nota: {claude['grade']}"]
        out += [
            f"cita [{n}]: {v}"
            for n, v in sorted(claude["citations"].items(), key=lambda x: int(x[0]))
        ]
    return "\n".join(out) + "\n"


def parse_review(text: str) -> dict[str, dict]:
    """blind_id → {"grade", "citations"} con lo que dejó el autor en las líneas editables."""
    out: dict[str, dict] = {}
    cur = None
    for line in text.splitlines():
        if m := re.fullmatch(r"## (b\d+)\s*", line):
            cur = out.setdefault(m[1], {"grade": None, "citations": {}})
        elif cur is None or line.startswith(">"):
            continue
        elif m := re.fullmatch(r"nota:\s*(\S*)\s*", line):
            cur["grade"] = m[1]
        elif m := re.fullmatch(r"cita \[(\d+)\]:\s*(\S*)\s*", line):
            cur["citations"][m[1]] = m[2]
    return out


def apply_review(rows: list[dict], blind: dict, reviewed: dict[str, dict]) -> list[dict]:
    """Nota final (`grade`) y fidelidad final (`fidelity`) por clave. Las revisadas toman la
    del autor; las demás, la de Claude. ValueError si la revisión no valida."""
    bids = {r["key"]: r["grade_claude"]["blind_id"] for r in rows}
    selected = {bids[k] for k in review_selection(rows)}
    subset = {"items": [i for i in blind["items"] if i["blind_id"] in selected]}
    grades = [{"blind_id": bid, **v} for bid, v in reviewed.items()]
    if problems := validate_grades(subset, grades):
        raise ValueError("\n".join(problems))
    out = []
    for r in rows:
        claude = r["grade_claude"]
        final = reviewed.get(claude["blind_id"])
        mine = (final or claude)["grade"], (final or claude)["citations"]
        out.append(r | {
            "grade": mine[0], "fidelity": mine[1], "reviewed_by_author": final is not None,
            "changed_by_author": mine != (claude["grade"], claude["citations"]),
        })  # fmt: skip
    return out


def _graded_rows(tag: str) -> list[dict]:
    rows = _read_json(RESULTS_DIR / f"answers_{tag}.json")["rows"]
    if any("grade_claude" not in r for r in rows):
        raise SystemExit(f"answers_{tag}.json no tiene la nota de Claude: falta unblind")
    return rows


def review(tag: str) -> None:
    out = DATA_DIR / f"review_{tag}.md"
    if out.exists():  # puede tener ya las notas del autor
        raise SystemExit(f"{out.name} ya existe; no se sobrescribe")
    text = review_markdown(_graded_rows(tag), _read_json(DATA_DIR / f"blind_{tag}.json"))
    out.write_text(text, encoding="utf-8")
    print(f"{text.count(chr(10) + '## ')} ítems para revisar en {out}")


def apply_review_tag(tag: str) -> None:
    rows = _graded_rows(tag)
    blind_file = _read_json(DATA_DIR / f"blind_{tag}.json")
    md = DATA_DIR / f"review_{tag}.md"
    if not md.exists():
        raise SystemExit(f"No existe {md}: primero review --tag {tag}")
    try:
        rows = apply_review(rows, blind_file, parse_review(md.read_text(encoding="utf-8")))
    except ValueError as e:
        print(e, file=sys.stderr)
        raise SystemExit(f"La revisión de {md.name} no valida; no se escribe nada") from e
    out = RESULTS_DIR / f"answers_{tag}.json"
    out.write_text(
        json.dumps({"tag": tag, "rows": rows}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    seen = {r["grade_claude"]["blind_id"] for r in rows if r["reviewed_by_author"]}
    changed = {r["grade_claude"]["blind_id"] for r in rows if r["changed_by_author"]}
    print(f"Revisados {len(seen)} ítems; cambiados {len(changed)}. Notas finales en {out}")


ACCEPT = {"correct": (25, 18, ">="), "refusals": (10, 7, ">="), "improper": (25, 5, "<=")}
FLAGS = ("no_context", "empty", "truncated", "no_citations", "all_citations_invalid")


def question_values(row: dict) -> dict:
    """Valores de una respuesta con nota final. None donde la métrica no aplica."""
    must, grade = row["must_answer"], row["grade"]
    valid = {str(c["n"]) for c in row["citations"]}  # las que sobrevivieron a la regla de citas
    no_evidence = None
    if must and row["context_hit"] == 0:
        no_evidence = "refused" if row["refused"] else "answered"
    return {
        "answer_ok": int(grade == "correcta") if must else None,
        "refusal_ok": None if must else int(grade == "negativa_correcta"),
        "improper_refusal": bool(_improper_refusal(row)),
        "no_evidence": no_evidence,
        "faithful": int(all(row["fidelity"][n] == "sí" for n in valid)) if valid else None,
        "chunks": len(row["blocks"]),
    }


def _check_final(rows: list[dict]) -> None:
    if lacking := sorted(r["key"] for r in rows if "grade" not in r):
        raise ValueError(f"{len(lacking)} filas sin nota final (falta apply-review): {lacking[:3]}")


def dev_acceptance(rows: list[dict]) -> dict:
    """Criterio de desarrollo: ≥ 18/25 correctas, ≥ 7/10 negativas correctas y ≤ 5/25
    negativas indebidas. Cada entrada es (k, n, cumple)."""
    _check_final(rows)
    vals = [question_values(r) for r in rows]
    counts = {
        "correct": [v["answer_ok"] for v in vals if v["answer_ok"] is not None],
        "refusals": [v["refusal_ok"] for v in vals if v["refusal_ok"] is not None],
        "improper": [int(v["improper_refusal"]) for v in vals if v["answer_ok"] is not None],
    }
    out = {}
    for name, (n, limit, op) in ACCEPT.items():
        if len(counts[name]) != n:
            raise ValueError(f"{name}: {len(counts[name])} preguntas, el criterio es sobre {n}")
        k = sum(counts[name])
        out[name] = (k, n, k >= limit if op == ">=" else k <= limit)
    return out | {"accepted": all(ok for *_, ok in out.values())}


def _ci(values: list[float]) -> dict | None:
    if not values:
        return None
    lo, hi = bootstrap_ci(values)
    return {"mean": fmean(values), "lo": lo, "hi": hi, "n": len(values)}


def summarize_answers(rows: list[dict], configs: list[str], pairs: list[tuple[str, str]]) -> dict:
    """Por config, las métricas con intervalo y los recuentos; y los pares a - b alineados por
    (pregunta, rol). ValueError si falta una nota final, si una config no tiene las mismas
    preguntas que las demás o si una sin permiso con su propio rol tuvo la evidencia delante."""
    _check_final(rows)
    by = {c: {(r["id"], r["role"]): r for r in rows if r["config"] == c} for c in configs}
    every = set().union(*by.values())
    for c, rs in by.items():
        if lost := sorted(every - rs.keys()):
            raise ValueError(f"{c}: faltan {len(lost)} preguntas, p. ej. {lost[:3]}")
    own = [r for r in rows if r["type"] == "forbidden" and not r["must_answer"]]
    if leaked := sorted(r["key"] for r in own if r["context_hit"]):
        raise ValueError(
            f"Sin permiso con su propio rol con la evidencia en el contexto (fuga): {leaked}"
        )
    order = sorted(every)
    vals = {c: {k: question_values(rs[k]) for k in order} for c, rs in by.items()}
    out = {}
    for c, rs in by.items():
        v = [vals[c][k] for k in order]
        must = [rs[k] for k in order if rs[k]["must_answer"]]
        flags = Counter(f for r in rs.values() for f in r["flags"])
        latency = [r["search_s"] + r["generation_s"] for r in rs.values()]
        mine = [r for r in own if r["config"] == c]
        out[c] = {
            "answer_ok": _ci([x["answer_ok"] for x in v if x["answer_ok"] is not None]),
            "refusal_ok": _ci([x["refusal_ok"] for x in v if x["refusal_ok"] is not None]),
            "grades": {g: _ci([int(r["grade"] == g) for r in must]) for g in sorted(GRADES_ANSWER)},
            "faithful": _ci([x["faithful"] for x in v if x["faithful"] is not None]),
            "improper_refusal": sum(x["improper_refusal"] for x in v),
            "no_evidence": {
                e: sum(x["no_evidence"] == e for x in v) for e in ("refused", "answered")
            },
            **{f: flags[f] for f in FLAGS},
            "forbidden_own": {"n": len(mine), "refused": sum(r["refused"] for r in mine)},
            "chunks": fmean(x["chunks"] for x in v),
            "latency_s": {"p50": percentile(latency, 0.5), "p95": percentile(latency, 0.95)},
            "input_tokens": fmean(r["input_tokens"] for r in rs.values()),
            "output_tokens": fmean(r["output_tokens"] for r in rs.values()),
        }
    diffs = {}
    for a, b in pairs:
        if a in by and b in by:
            diffs[f"{a} - {b}"] = {
                m: paired_diff(
                    [vals[a][k][m] for k in order if vals[a][k][m] is not None],
                    [vals[b][k][m] for k in order if vals[b][k][m] is not None],
                )
                for m in ("answer_ok", "refusal_ok")
            }
    return {"configs": out, "paired_diff": diffs}


NOT_COMPARABLE = (
    "Desarrollo y test se publican por separado y no son comparables entre sí: son preguntas "
    "distintas, de distinto tamaño, y desarrollo se usó para decidir el prompt."
)
TEST_NOTES = [
    "Son 6 comparaciones (3 pares × 2 métricas) sin corrección por comparaciones múltiples, "
    "como en la fase 2: bajo la hipótesis nula, la probabilidad de al menos un falso positivo "
    "es de hasta ~26 %.",
    "Potencia: con n = 60 (respuestas) y n = 20 (negativas) solo se detectan diferencias "
    "grandes; es esperable que muchos pares salgan «sin diferencia demostrable».",
    "El umbral de ≤ 5/25 negativas indebidas se fijó en desarrollo para decidir si se ajustaba "
    "el prompt. En test la proporción de preguntas sin evidencia en el contexto es distinta; "
    "se publica el recuento.",
    "El número de fragmentos en el contexto cambia con la configuración (las ventanas de C0 son "
    "más largas, así que caben menos bajo el mismo tope de 2.500 tokens). Por eso C3 − C0 no es "
    "atribuible solo a la forma de cortar: también entran más fragmentos.",
    "Respuestas generadas con reasoning_effort=low; si hay truncadas, se publica el recuento "
    "por configuración.",
]


def _ci_cell(v: dict | None, n: bool = False) -> str:
    if v is None:
        return "—"
    cell = f"{_num(v['mean'])} [{_num(v['lo'])}–{_num(v['hi'])}]"
    return f"{cell} (n = {v['n']})" if n else cell


def answers_table(report: dict) -> str:
    """El resumen en Markdown: calidad con intervalo, negativas y marcas, coste y pares."""
    s, dev = report["summary"], report["split"] == "dev"
    configs = s["configs"]
    first = next(iter(configs.values()))
    n_ans = first["answer_ok"]["n"] if first["answer_ok"] else 0
    n_ref = first["refusal_ok"]["n"] if first["refusal_ok"] else 0
    title = f"desarrollo ({report['tag']})" if dev else "test"
    out = [f"## Calidad de respuesta, {title}", "", NOT_COMPARABLE, ""]
    if not dev:
        out += [f"- {note}" for note in TEST_NOTES] + [""]
    out += [
        "Intervalos del 95 % por bootstrap. Parcial cuenta como 0 en «correctas».",
        "",
        f"| Config | Correctas (n = {n_ans}) | Parciales | Incorrectas | "
        f"Negativas correctas (n = {n_ref}) | Fidelidad de cita |",
        "|---|---|---|---|---|---|",
    ]
    for c, v in configs.items():
        g = v["grades"]
        cells = [_ci_cell(v["answer_ok"]), _ci_cell(g["parcial"]), _ci_cell(g["incorrecta"]),
                 _ci_cell(v["refusal_ok"]), _ci_cell(v["faithful"], n=True)]  # fmt: skip
        out.append(f"| {c} | " + " | ".join(cells) + " |")
    out += [
        "",
        "Negativas indebidas: se negó con la evidencia en el contexto. Sin evidencia en el "
        "contexto: fallo de búsqueda o del tope de tokens, no cuenta como indebida. «Sin "
        "contexto» (la búsqueda no devolvió nada) cuenta también como «se negó».",
        "",
        "| Config | Negativas indebidas | Sin evidencia: se negó | Sin evidencia: contestó | "
        "Sin contexto | Vacías | Truncadas | Sin citas | Citas todas inválidas | "
        "Sin permiso (su rol): negó |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c, v in configs.items():
        ne, own = v["no_evidence"], v["forbidden_own"]
        cells = [v["improper_refusal"], ne["refused"], ne["answered"], *(v[f] for f in FLAGS),
                 f"{own['refused']}/{own['n']}"]  # fmt: skip
        out.append(f"| {c} | " + " | ".join(map(str, cells)) + " |")
    out += [
        "",
        "| Config | Fragmentos (media) | p50 (s) | p95 (s) | Tokens de entrada (media) | "
        "Tokens de salida (media) |",
        "|---|---|---|---|---|---|",
    ]
    for c, v in configs.items():
        cells = [_num(v["chunks"]), _num(v["latency_s"]["p50"]), _num(v["latency_s"]["p95"]),
                 f"{v['input_tokens']:.0f}", f"{v['output_tokens']:.0f}"]  # fmt: skip
        out.append(f"| {c} | " + " | ".join(cells) + " |")
    if s["paired_diff"]:
        out += ["", "| Comparación | Correctas | Negativas correctas |", "|---|---|---|"]
        for pair, metrics in s["paired_diff"].items():
            cells = [
                f"{_num(d['mean'], True)} [{_num(d['lo'], True)}, {_num(d['hi'], True)}] "
                f"{d['verdict']}"
                for d in (metrics["answer_ok"], metrics["refusal_ok"])
            ]
            out.append(f"| {pair} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n"


def accept(tag: str) -> None:
    result = dev_acceptance(_read_json(RESULTS_DIR / f"answers_{tag}.json")["rows"])
    names = {
        "correct": "Correctas",
        "refusals": "Negativas correctas",
        "improper": "Negativas indebidas",
    }
    for name, (n, limit, op) in ACCEPT.items():
        k, _, ok = result[name]
        print(f"{names[name]}: {k}/{n} (umbral {op.replace('>=', '≥').replace('<=', '≤')} {limit}): "
              f"{'cumple' if ok else 'no cumple'}")  # fmt: skip
    print(f"Criterio de desarrollo: {'se cumple' if result['accepted'] else 'no se cumple'}")


def table_tag(tag: str) -> None:
    rows = _read_json(RESULTS_DIR / f"answers_{tag}.json")["rows"]
    present = {r["config"] for r in rows}
    configs = [c for c in TEST_CONFIGS if c in present] + sorted(present - set(TEST_CONFIGS))
    split = "dev" if tag.startswith("dev") else "test"
    summary = summarize_answers(rows, configs, PAIRS)
    print(answers_table({"tag": tag, "split": split, "summary": summary}), end="")


def main() -> None:
    parser = argparse.ArgumentParser(prog="eval_answers")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="genera las respuestas (reanudable)")
    p_run.add_argument("--split", choices=["dev", "test"], required=True)
    p_run.add_argument("--round", type=int, help="desarrollo: 1 o 2")
    p_run.add_argument("--only", help="ids separados por comas: prueba con --tag propio")
    p_run.add_argument("--tag", help="nombre de los archivos de una prueba con --only")
    p_run.add_argument("--max-usd", type=float, default=0.05, help="tope de los embeddings")
    sub.add_parser("freeze", help="congela los parámetros de generación del test")
    p_blind = sub.add_parser("blind", help="exporta las respuestas para corregir a ciegas")
    p_blind.add_argument("--tag", required=True)
    p_blind.add_argument(
        "--anchors", nargs="*", default=[], help='anclas revisadas, "TAG:QID|ROL" (con comillas)'
    )
    p_unblind = sub.add_parser("unblind", help="valida las notas y deshace el barajado")
    p_unblind.add_argument("--tag", required=True)
    p_review = sub.add_parser("review", help="escribe el subconjunto de revisión del autor")
    p_review.add_argument("--tag", required=True)
    p_apply = sub.add_parser("apply-review", help="aplica la revisión del autor")
    p_apply.add_argument("--tag", required=True)
    p_accept = sub.add_parser(
        "accept", help="dice si desarrollo cumple el criterio (no cambia nada)"
    )
    p_accept.add_argument("--tag", required=True)
    p_table = sub.add_parser("table", help="imprime la tabla de respuestas en Markdown")
    p_table.add_argument("--tag", required=True)
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command == "freeze":
            freeze()
        elif args.command == "blind":
            blind(args.tag, args.anchors)
        elif args.command == "unblind":
            unblind(args.tag)
        elif args.command == "review":
            review(args.tag)
        elif args.command == "apply-review":
            apply_review_tag(args.tag)
        elif args.command == "accept":
            accept(args.tag)
        elif args.command == "table":
            table_tag(args.tag)
        else:
            only = args.only.split(",") if args.only else None
            run(args.split, args.round, only, args.tag, args.max_usd)
    except ValueError as e:
        raise SystemExit(str(e)) from e


if __name__ == "__main__":
    main()
