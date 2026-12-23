# Handbook RAG, fase 3b: API, caché, interfaz y fugas. Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** una aplicación local que responde preguntas sobre el manual con C3, según el rol, con caché segura, una página en inglés y pruebas de fuga por HTTP.

**Architecture:** `api.py` expone `answer()` con C3 fija y trocea la respuesta para la página. `cache.py` guarda la respuesta HTTP en Postgres, con una clave que cambia si cambia el índice, los permisos o los parámetros. La página es HTML, CSS y JS estáticos servidos por la misma aplicación.

**Tech Stack:** Python 3.12, FastAPI, psycopg, cliente `openai` (Ollama y embeddings), pytest con `TestClient`, JS sin dependencias.

**Spec:** `docs/superpowers/specs/2026-12-23-handbook-rag-fase3b-design.md`. Pendientes de origen: `docs/superpowers/ledgers/2026-12-17-handbook-rag-fase3a.md`.

## Global Constraints

- Negativa literal, sin variar: `I couldn't find this in the documents you have access to.`
- Configuración fija `C3`. La petición solo admite `question` y `role`; cualquier otro campo da 422.
- Pregunta: de 1 a 500 caracteres tras quitar espacios de los extremos.
- `search.py` y `retrieve.py` no se tocan. `eval/freeze_answers.json` y `results/` tampoco.
- Ningún error HTTP incluye rutas, textos del manual ni el mensaje de la excepción; el detalle va al log.
- La interfaz no usa `innerHTML` ni recursos externos.
- Sin cuotas, límites por IP, Groq ni Dockerfile.
- `fastapi==0.115.6` y `uvicorn[standard]==0.32.1`: las mismas versiones que `requirements.txt` de la raíz, porque CI instala los dos archivos juntos.
- Tests: solo los del archivo tocado (`python -m pytest tests/handbook_rag/<archivo> -q`) y los de sus llamadores. La suite `tests/handbook_rag` completa, una vez, en la Task 7.
- Los tests no llaman a OpenAI ni a Ollama. Con Postgres parado se saltan en local, y un test saltado no cuenta como aprobado.
- Commits en español, sin líneas de atribución. Sin push ni PR hasta que el autor lo pida.

## Review Focus

1. **Cambiar de rol con una respuesta en camino:** la respuesta del rol anterior no puede aparecer bajo el nuevo. Comprobación en la Task 6.
2. **Ollama, OpenAI o Postgres parados:** 503 con un mensaje claro y sin detalles internos, y nada en la caché. Test en la Task 4.
3. **Bloque de código sin cerrar** (respuesta cortada): lo que sigue es código y sus `[n]` no son citas. Test en la Task 1.
4. **Comilla invertida suelta en un párrafo:** no se puede tragar las citas de los párrafos siguientes. Test en la Task 1.
5. **Reindexar con el servidor en marcha:** no se guarda una respuesta del índice viejo con la clave del nuevo. Test en la Task 4.

---

### Task 1: Las citas dentro de código no son citas

**Files:**
- Modify: `backend/agents/handbook_rag/answer.py` (`_CITATION`, `apply_citations`)
- Test: `tests/handbook_rag/test_answer.py`
- Create: `docs/superpowers/ledgers/2026-12-23-handbook-rag-fase3b.md`

**Interfaces:**
- Produces: `segments(text: str) -> list[dict]` en `answer.py`. Cada elemento es `{"kind": "text", "text": str}`, `{"kind": "cite", "ns": list[int]}` o `{"kind": "code", "text": str, "block": bool}`, sin las comillas invertidas ni la línea de lenguaje.
- `apply_citations` conserva su firma.

- [ ] **Step 1: Tests que fallan**

```python
@pytest.mark.parametrize("raw,text,cited", [
    ("Use `arr[1]`.", "Use `arr[1]`.", []),
    ("Use `arr[0]` here [1].", "Use `arr[0]` here [1].", [1]),    # [0] no se borra
    ("Use arr[1].", "Use arr[1].", [1]),                          # sin marcar: es cita
    ("Use arr[0] [1].", "Use arr [1].", [1]),                     # sin marcar: inválida, se quita
    ("for the year[2].", "for the year[2].", [2]),                # el caso real de la 3a
    ("A [1]\n```py\nx = [2]\n```\nB", "A [1]\n```py\nx = [2]\n```\nB", [1]),
    ("A [1]\n```py\nx = [2]", "A [1]\n```py\nx = [2]", [1]),      # bloque sin cerrar
    ("``a ` [2]`` [1]", "``a ` [2]`` [1]", [1]),
    ("odd ` tick [1]\n\nnext ` [2]", "odd ` tick [1]\n\nnext ` [2]", [1, 2]),
])
def test_marked_code_is_not_a_citation(raw, text, cited):
    blocks = build_context([hit(1), hit(2)], count=words)
    out, citations, _ = apply_citations(raw, blocks)
    assert (out, [c.n for c in citations]) == (text, cited)

def test_only_citation_inside_code_is_a_refusal():
    a, _ = run("Use `arr[1]`.")
    assert a.refused and a.flags == ["no_valid_citation", "no_citations"]

def test_segments_split_text_code_and_citations():
    assert segments("**A** [1, 2] `b[1]`\n```py\nc\n```") == [
        {"kind": "text", "text": "**A** "}, {"kind": "cite", "ns": [1, 2]},
        {"kind": "text", "text": " "}, {"kind": "code", "text": "b[1]", "block": False},
        {"kind": "text", "text": "\n"}, {"kind": "code", "text": "c", "block": True},
    ]
```

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_answer.py -q`. Esperado: fallan los nuevos y pasan los anteriores.
- [ ] **Step 3: Implementar.** `_CITATION` no cambia. Un `_CODE` compartido por `apply_citations` y `segments` delimita los tramos que se copian tal cual:

```python
# Bloque cercado (sin cierre, llega hasta el final) o código en línea dentro de un párrafo
_CODE = re.compile(
    r"(?ms)^ {0,3}(`{3,})[^`\n]*\n.*?(?:^ {0,3}\1`*[ \t]*$|\Z)"
    r"|(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)\2(?!`)"
)
```

- [ ] **Step 4:** Los mismos tests. Esperado: todos pasan.
- [ ] **Step 5: Comprobar que las cifras de la 3a no cambian.** Script en el scratchpad: por cada fila de `data/answers_{dev_r1,dev_r2,test}.jsonl`, aplicar la regla a `raw` con los `n` de `blocks` y comparar con `text` y `citations` (sin citas válidas, la negativa literal). Esperado: `0 distintas de 390`, como dio la prueba previa al plan (20 tramos de código). Si hay alguna, parar.
- [ ] **Step 6:** Ledger nuevo: resolución de `arr[1]` con su cifra (413 citas, 1 pegada, forma de cita normal) y el resultado del Step 5.
- [ ] **Step 7: Commit** `fix(handbook-rag): las citas dentro de código marcado no cuentan como citas`

### Task 2: `read_jsonl` con multibyte y tests de `run()`

`run_spec`, `check_resume_params` y `check_frozen` ya tienen tests propios. Lo que falta es comprobar que `run()` los llama, y en qué orden.

**Files:**
- Modify: `backend/agents/handbook_rag/eval_answers.py` (`read_jsonl`)
- Test: `tests/handbook_rag/test_eval_answers.py`

- [ ] **Step 1: Tests que fallan de `read_jsonl`**

```python
def test_read_jsonl_recovers_a_line_cut_inside_a_multibyte_character(tmp_path):
    path = tmp_path / "a.jsonl"
    whole = '{"key": "a"}\n'.encode()
    path.write_bytes(whole + '{"key": "ñ'.encode()[:-1])
    assert ea.read_jsonl(path) == [{"key": "a"}]
    assert path.read_bytes() == whole

def test_read_jsonl_refuses_a_broken_multibyte_in_the_middle(tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"key": "\xc3"}\n{"key": "b"}\n')
    with pytest.raises(ValueError, match="línea 1"):
        ea.read_jsonl(path)
```

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_eval_answers.py -q`. Esperado: los dos fallan con `UnicodeDecodeError` o por el mensaje.
- [ ] **Step 3:** Decodificar cada línea dentro del `try` y capturar `ValueError` (cubre `JSONDecodeError` y `UnicodeDecodeError`). Repetir los tests: pasan.
- [ ] **Step 4: Tests de `run()`.** Fixture `run_env(tmp_path, monkeypatch)`: `DATA_DIR` en `tmp_path`; `load_questions` devuelve una pregunta directa; `eval_connections`, `answer_params`, `check_frozen`, `retrieval_turn` (escribe los contextos que recibe), `ans.ollama_generate` y `unload_ollama` son dobles que anotan sus llamadas en una lista `calls`.

| Test | Comprueba |
|---|---|
| `test_run_test_stops_before_searching_if_not_frozen` | con `check_frozen` lanzando `ValueError`, `run("test", None, None, None, 1.0)` da `SystemExit`; `calls` no tiene búsqueda ni generación y no existe `run_test.json` |
| `test_run_dev_does_not_require_the_freeze` | `run("dev", 1, ...)` termina sin llamar a `check_frozen` |
| `test_run_refuses_to_resume_with_other_params` | segunda ejecución con otro `answer_prompt_sha256`: `SystemExit` con «otros parámetros», sin generar |
| `test_run_resumes_without_repeating_the_search_turn` | se borra `answers_dev_r1.jsonl` y se repite: una búsqueda en total, dos generaciones |
| `test_run_rejects_unknown_only_ids` | `only=["nope"], tag="dry"`: `SystemExit` antes de `eval_connections` |

- [ ] **Step 5:** Ejecutar el archivo: todo pasa. Son tests de código que ya existe; para probar que detectan algo, quitar un momento la llamada a `check_frozen` en `run()`, ver fallar el primero y restaurarla.
- [ ] **Step 6: Commit** `test(handbook-rag): run() con guardas cubiertas y read_jsonl tolera un corte multibyte`

### Task 3: Caché de respuestas

**Files:**
- Create: `backend/agents/handbook_rag/cache.py`
- Modify: `access.py` (hash de permisos), `index.py` (lo usa), `answer.py` y `eval_answers.py` (parámetros compartidos)
- Test: `tests/handbook_rag/test_cache.py`, `tests/handbook_rag/test_eval_answers.py`

**Interfaces:**
- Produces en `access.py`: `PERMISSIONS_SHA256: str`, calculado sobre el mismo texto del que salen `ROLES` y `FOLDERS`. `index_meta` lo usa en lugar de volver a leer el archivo.
- Produces en `answer.py`: `generation_params() -> dict` con las claves `limit`, `answer_model`, `answer_prompt_sha256`, `refusal`, `temperature`, `seed`, `max_tokens`, `reasoning_effort`, `context_max_chunks`, `context_max_tokens` y `tokenizer`. `answer_params` pasa a ser `run_params(...) | generation_params()`.
- Produces en `cache.py`:
  - `version(meta: dict, config: str) -> str`: sha256 del JSON ordenado de `meta`, `PERMISSIONS_SHA256`, nombre y campos de la configuración, `CANDIDATES`, `k` de RRF y `generation_params()`.
  - `cache_key(version: str, role: str, question: str) -> str`: sha256 de la lista JSON `[version, role, pregunta normalizada]`. Normalizar es solo minúsculas y espacios.
  - `create_table(conn)`, `purge(conn, version)`, `get(conn, key) -> dict | None`, `put(conn, key, version, payload: dict)`.
  - Tabla `answer_cache (key text PRIMARY KEY, version text NOT NULL, payload jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now())`. No guarda la pregunta ni el rol en claro.

- [ ] **Step 1: Tests que fallan**

```python
META = {"commit": "abc", "permissions_sha256": "p1", "chunker_version": 1}

def test_key_normalizes_only_case_and_spaces():
    assert cache_key("v", "employee", "  Are  THEY\nrecorded? ") == cache_key("v", "employee", "are they recorded?")
    assert cache_key("v", "employee", "are they recorded") != cache_key("v", "employee", "are they recorded?")

def test_key_depends_on_role():
    assert len({cache_key("v", r, "q") for r in ROLES}) == len(ROLES)

def test_version_changes_with_loaded_permissions_even_if_the_index_does_not(monkeypatch):
    before = version(META, "C3")
    monkeypatch.setattr(cache, "PERMISSIONS_SHA256", "otro")
    assert version(META, "C3") != before

@pytest.mark.parametrize("name", ["ANSWER_PROMPT", "ANSWER_MODEL", "TEMPERATURE", "SEED", "MAX_TOKENS",
    "REASONING_EFFORT", "MAX_CONTEXT_CHUNKS", "MAX_CONTEXT_TOKENS", "TOKENIZER"])
def test_version_changes_with_each_generation_parameter(monkeypatch, name):
    before = version(META, "C3")
    monkeypatch.setattr(ans, name, "otro")
    assert version(META, "C3") != before

@pytest.mark.parametrize("field", list(META))
def test_version_changes_with_the_index(field):
    assert version(META | {field: "otro"}, "C3") != version(META, "C3")

def test_two_permission_versions_do_not_share_entries(conn, monkeypatch):
    create_table(conn)
    v1 = version(META, "C3"); put(conn, cache_key(v1, "employee", "q"), v1, {"a": 1})
    monkeypatch.setattr(cache, "PERMISSIONS_SHA256", "otro")
    v2 = version(META, "C3")
    assert get(conn, cache_key(v2, "employee", "q")) is None
    purge(conn, v2)
    assert get(conn, cache_key(v1, "employee", "q")) is None
```

En `test_eval_answers.py`, para que la refactorización no rompa el congelado:

```python
def test_generation_params_match_the_frozen_ones():
    frozen = json.loads(ea.ANSWER_FREEZE_FILE.read_text(encoding="utf-8"))["params"]
    assert ans.generation_params().items() <= frozen.items()
```

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_cache.py tests/handbook_rag/test_eval_answers.py -q`. Esperado: fallan por importación.
- [ ] **Step 3:** Implementar. `put` usa `ON CONFLICT (key) DO UPDATE`.
- [ ] **Step 4:** Los mismos, más `test_access.py`, `test_index.py` y `test_answer.py`. Esperado: pasan, y los de `conn` se ejecutan (Docker arriba).
- [ ] **Step 5: Commit** `feat(handbook-rag): caché de respuestas ligada a rol, índice, permisos y parámetros`

### Task 4: API

Frontera de confianza: usar `security-audit` en modo guía.

**Files:**
- Create: `backend/agents/handbook_rag/api.py`
- Modify: `answer.py` (`_client`: `timeout=120`), `requirements.txt` (`fastapi`, `uvicorn[standard]`)
- Test: `tests/handbook_rag/test_api.py`

**Interfaces:**
- Consumes: `answer()`, `segments()`, `cache.*`, `PERMISSIONS_SHA256`.
- Produces: `create_app(*, connect=db.connect, embed=None, generate=ollama_generate) -> FastAPI` y `app = create_app()`. Importar el módulo no exige variables de entorno; sin `embed`, el arranque crea `Embedder(OpenAI(timeout=15), CACHE_FILE, DIMS, max_usd=0.01)`. El arranque crea la tabla y purga versiones viejas; si Postgres no responde, lo anota en el log y sigue, y cada petición crea la tabla si falta.
- `GET /api/meta` → `{"roles": [{"id", "label"}], "examples": [{"question", "role"}], "index": {"commit", "indexed_at"}}`
- `POST /api/ask` con `{"question", "role"}` →

```json
{"refused": false, "cached": false,
 "segments": [{"kind": "text", "text": "..."}, {"kind": "cite", "ns": [1]}],
 "sources": [{"n": 1, "title": "", "heading_path": "", "url": "", "dense_rank": 1,
              "lexical_rank": null, "score": 0.0164, "cited": true}],
 "timings": {"embed_s": 0.2, "search_s": 0.05, "generation_s": 0.9}}
```

- `sources` son los bloques que entraron en el contexto. `search_s` es el total de `answer()` menos embedding y generación. `flags`, `raw` y el texto de los fragmentos no salen.
- Los endpoints son `def` normales, con una conexión por petición. `ponytail:` dos preguntas iguales a la vez generan dos veces; un cerrojo por clave si llega a importar.
- Ejemplos, todos acertados por C3 en desarrollo:

| Pregunta | Rol | Origen |
|---|---|---|
| Are skip level meetings recorded? | employee | dev-001 |
| What is the difference between ext- and a_ Slack channels? | employee | dev-014 |
| Can any engineer merge someone else's change into the GitLab codebase? | engineer | dev-022 |
| Can any engineer merge someone else's change into the GitLab codebase? | employee (se niega) | dev-022 |
| Do I get a paid day off when I move to a new house? | employee (se niega) | dev-028 |

- [ ] **Step 1: Tests que fallan.** Con `TestClient`, Postgres real, índice pequeño con `permissions_sha256=PERMISSIONS_SHA256`, `embed` y `generate` falsos que cuentan llamadas.

| Test | Comprueba |
|---|---|
| `test_ask_returns_segments_sources_and_timings` | la forma exacta de arriba; `sources[0]["cited"] is True`; las tres claves de `timings` ≥ 0 |
| `test_second_ask_is_cached` | la misma pregunta con otras mayúsculas: `cached is True`, mismo contenido, una sola generación |
| `test_refusal_is_the_literal_text` | sin citas: `refused is True` y un único segmento de texto igual a `REFUSAL` |
| `test_rejects_bad_requests` | 422 con pregunta vacía, solo espacios, de 501 caracteres, rol `admin`, sin rol, y con los campos extra `config` o `groups`; ninguna generación |
| `test_empty_or_truncated_answers_are_not_cached` | dos peticiones iguales con `finish_reason="length"` o texto vacío: dos generaciones |
| `test_services_down_give_503_without_details` | `openai.APIConnectionError` en `embed` o `generate` y `psycopg.OperationalError` en `connect`: 503, sin el mensaje de la excepción, caché vacía |
| `test_leak_error_gives_500_without_the_path` | fila de `handbook/hiring/` guardada con `access_group='general'`: 500, y el cuerpo no contiene `hiring` |
| `test_index_with_other_permissions_gives_503` | índice con otro `permissions_sha256`: 503 aunque hubiera una respuesta guardada |
| `test_reindex_during_generation_is_not_cached` | `generate` cambia `index_meta`: 200, y `answer_cache` queda vacía |
| `test_security_headers` | CSP `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff` y `Cache-Control: no-store` en `/api/ask` |

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_api.py -q`. Esperado: fallan por importación.
- [ ] **Step 3:** Implementar en este orden: validar, leer meta, comparar permisos (503), buscar en la caché, `answer(..., "C3")`, releer meta, guardar si no cambió y no hay `empty` ni `truncated`. `docs_url=None` y `redoc_url=None`.
- [ ] **Step 4:** Los mismos tests y `test_answer.py`. Esperado: pasan.
- [ ] **Step 5: Commit** `feat(handbook-rag): API local con C3, caché y errores sin detalles internos`

### Task 5: Fugas de extremo a extremo

**Files:**
- Create: `tests/handbook_rag/test_leaks_http.py`
- Modify: `test_leaks.py` solo si hace falta mover los señuelos a `conftest.py`

Los señuelos llevan `SECRET-{grupo}` en título, encabezado y texto, más uno sin grupo asignado. El modelo falso es hostil: devuelve entero el contexto recibido y cita de `[1]` a `[8]`, así que cualquier fragmento prohibido acabaría en la respuesta.

- [ ] **Step 1: Escribir los tests**

| Test | Comprueba |
|---|---|
| `test_model_and_response_only_see_the_role_groups` (cada rol) | los `SECRET-*` del mensaje enviado al modelo y los del cuerpo HTTP son exactamente los grupos del rol |
| `test_answer_with_permission_is_not_reused_without_it` | `people_manager` pregunta y recibe `SECRET-people`; `employee` hace la misma: `cached is False`, segunda generación, sin `SECRET-people`; al repetir los dos, cada uno recibe la suya |
| `test_every_role_pair_keeps_its_own_cache` | todos los roles preguntan lo mismo dos veces; la segunda ronda sale de la caché y mantiene la igualdad del primer test |
| `test_folder_restricted_later_does_not_serve_the_old_answer` | `employee` obtiene una respuesta de `support`; `support` pasa a `security` en `FOLDERS`, con otro `PERMISSIONS_SHA256` y el mismo commit. Sin reindexar: 503. Reindexado: 200 sin el señuelo |
| `test_forbidden_and_missing_look_the_same` | si solo hay evidencia prohibida, o no hay ninguna, el cuerpo es idéntico salvo `timings` |

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_leaks_http.py -q`. Esperado: pasan, porque la Task 4 ya implementa el comportamiento.
- [ ] **Step 3: Probar que detectan fugas.** De uno en uno y restaurando después: quitar el rol de `cache_key`; quitar `PERMISSIONS_SHA256` de `version` junto con la comparación del 503. Cada cambio debe hacer fallar al menos un test; anotar cuál en el ledger.
- [ ] **Step 4: Commit** `test(handbook-rag): fugas de extremo a extremo por HTTP y por la caché`

### Task 6: Interfaz

**Files:**
- Create: `backend/agents/handbook_rag/PRODUCT.md`, `static/index.html`, `static/app.js`, `static/app.css`
- Modify: `api.py` (`StaticFiles` en `/`, con `html=True`, después de las rutas `/api`)
- Test: `tests/handbook_rag/test_api.py`

- [ ] **Step 1:** `impeccable` (init y shape) y una maqueta con cuatro estados: vacío, respuesta con el panel abierto, negativa y error. **PARADA: el autor aprueba la maqueta antes de seguir.**
- [ ] **Step 2: Test que falla:** `test_page_is_served_without_inline_or_external_code`: `GET /` da 200, y el HTML no contiene `<script>` en línea, `style=` ni `src` o `href` externos salvo el enlace a `handbook.gitlab.com`.
- [ ] **Step 3: Implementar la página.**
  - Etiquetas visibles para la pregunta y el rol, uso completo con teclado y resultado en una región `aria-live="polite"`.
  - `segments` se pinta con `createElement` y `textContent`: saltos de línea con `white-space: pre-wrap`, `**negrita**` solo si los `**` son pares, y código en `<code>` o `<pre>`. El resto del Markdown queda como texto.
  - Cada `cite` enlaza a la `url` de su fuente, solo si empieza por `https://handbook.gitlab.com/`, con `rel="noopener noreferrer"`.
  - Cambiar de rol aborta la petición en curso y borra la respuesta. La respuesta dice «Answered as {rol}».
  - Un ejemplo pone su pregunta y su rol, y pregunta.
  - Panel en `<details>`, con las columnas y la frase sobre C5 y C6 de la spec. Una posición nula se muestra «–». Si viene de la caché, los tiempos llevan «from the original run».
  - Pie: commit corto, fecha del índice, aviso de roles simulados y fuente.
- [ ] **Step 4:** El test pasa.
- [ ] **Step 5: Comprobar en el navegador** con `uvicorn backend.agents.handbook_rag.api:app --host 127.0.0.1 --port 8010`, a 375 y 1280 px:
  - los cinco ejemplos, y uno repetido para ver la caché;
  - cambiar de rol a mitad de una generación: no aparece la respuesta anterior;
  - con Ollama parado: mensaje de error y el formulario sigue usable;
  - una respuesta con `<img src=x onerror=...>` (generador falso) se ve como texto;
  - consola sin errores y sin infracciones de CSP.

  Antes: `docker compose -f docker-compose.handbook.yml up -d --wait`, `ollama serve` y comprobar que `handbook_dev` tiene 57.571 fragmentos con los permisos actuales. Si hay que reindexar, `index` debe estimar 0 $ gracias a la caché de embeddings; **si estima más, PARADA y preguntar.** Las preguntas nuevas sí pagan su embedding, menos de 0,00001 $ cada una.
- [ ] **Step 6:** `impeccable` audit y critique; corregir lo grave.
- [ ] **Step 7: Commit** `feat(handbook-rag): interfaz con roles, citas y panel de cómo se encontró`

### Task 7: README y cierre

**Files:**
- Modify: `backend/agents/handbook_rag/README_handbook_rag.md`, ledger de la 3b

- [ ] **Step 1: README.** Estado y resumen en inglés; cómo se arranca; qué cubren las pruebas de fuga; qué invalida la caché; que cambiar `access.yml` exige reindexar y reiniciar; de dónde salen los ejemplos. Quitar la limitación de las citas en código y «Queda para la fase 3b». Añadir como limitaciones: `arr[1]` sin marcar cuenta como cita, y la interfaz se comprobó a mano, sin tests automáticos de navegador. Captura de la página.
- [ ] **Step 2:** `python -m pytest tests/handbook_rag -q` con Docker arriba. Esperado: todo pasa y ninguno se salta por falta de Postgres. `ruff check` y `ruff format --check` sobre lo tocado.
- [ ] **Step 3:** `/code-review` nivel medio sobre la rama frente a `feat/handbook-rag-fase3a`; corregir lo confirmado.
- [ ] **Step 4: Commit** `docs(handbook-rag): README y ledger de la fase 3b`
- [ ] **Step 5: PARADA.** `superpowers:finishing-a-development-branch`. Propuesta: PR de la 3a primero, que ya está cerrada y revisada, y después el de la 3b. Nada se sube sin el visto bueno del autor.
