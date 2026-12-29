# Handbook RAG, fase 3a: respuestas y su evaluación. Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** un módulo `answer.py` que responde con citas válidas o la negativa literal, y `eval_answers.py`, que genera las respuestas de desarrollo (C3) y de test (C0, C3, C5, C6), las prepara para corregirlas a ciegas, deshace el barajado, saca el subconjunto que revisa el autor y publica la tabla con los pares pre-registrados.

**Architecture:** `answer()` = `retrieve(limit=8)` → contexto (8 fragmentos o 2.500 tokens) → `gpt-oss:20b` en Ollama → regla de citas. Las funciones puras (contexto, citas) van aparte del orquestador para probarlas sin red. `eval_answers.py` reutiliza `jobs`, `retrieval_setup`, `eval_connections`, `run_params`, `check_frozen`, `freeze_record`, `percentile` de `evaluate.py` y `bootstrap_ci` y `paired_diff` de `metrics.py`. La ejecución va en dos turnos de GPU: primero todas las búsquedas (reranker cargado), después se libera el reranker y se generan todas las respuestas.

**Tech Stack:** Python 3.12, psycopg, cliente `openai` contra Ollama (`OLLAMA_URL` de `splitter.py`), `tiktoken` (`o200k_base`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-17-handbook-rag-fase3a-design.md` (manda sobre `2026-12-07-handbook-rag-design.md`). Ledger: `docs/superpowers/ledgers/2026-12-17-handbook-rag-fase3a.md` (se crea en la Task 1).

## Global Constraints

- Negativa literal, sin variar: `I couldn't find this in the documents you have access to.`
- Contexto: orden del ranking de `retrieve()` con `limit=8`, numerado desde 1, hasta 8 fragmentos o 2.500 tokens; un fragmento que no cabe entero no entra, salvo el primero, que se trunca al tope.
- Cada bloque del contexto: `[n] {title} › {heading_path}` y el texto. El manual va delimitado como datos; el modelo no tiene herramientas.
- Modelo `gpt-oss:20b`, temperatura 0, semilla fija. Coste en dinero: 0.
- Configuraciones: desarrollo solo C3 (35 generaciones = `jobs(questions_dev)`); test C0, C3, C5 y C6, todas con `websearch`, 4 × 80 = 320 generaciones (`jobs(questions_test)`), una sola ejecución.
- Pares pre-registrados: C3 − C0, C5 − C3, C6 − C5, en las dos métricas binarias. Sin corrección por comparaciones múltiples.
- Criterio de desarrollo (sobre notas ya revisadas por el autor): correctas ≥ 18/25, negativas correctas ≥ 7/10, negativas indebidas (con `is_hit` de contexto = 1) ≤ 5/25. Como mucho un ajuste del prompt; el motivo va al ledger antes de volver a generar.
- Solo se toca el texto del prompt de respuesta (`ANSWER_PROMPT`). No se tocan la negativa literal, la regla de citas, la regla de contexto ni el criterio del corrector.
- Fuga = un fragmento del contexto o una cita fuera de los grupos del rol: la ejecución se para (salida 2) y no se reanuda sin entrada en el ledger.
- La corrección la hace Claude en sesión, sin API. El archivo de corrección no lleva configuración ni rol.
- `data/` no se versiona (claves de barajado, contextos, archivos de trabajo); `results/` sí.
- Tests: solo los del archivo tocado (`python -m pytest tests/handbook_rag/<archivo> -q`), más los de los llamadores si se toca código compartido.

## Decisiones de Claude en este plan (aprobadas por el autor el 2026-12-17, con sus matices)

1. **Parámetros de generación congelados:** `SEED = 20261217`, `MAX_TOKENS = 2048` (incluye el razonamiento de gpt-oss), `REASONING_EFFORT = "low"`. Con «medium» la latencia de 320 generaciones se multiplica y el razonamiento puede agotar el tope (respuestas `truncated`). `low` es parte de lo que se mide: el README dirá «respuestas generadas con gpt-oss:20b, reasoning_effort=low, max_tokens=2048, temperatura 0, semilla fija», y las `truncated` se publican como dato de calidad, no son motivo para subir el tope. Si la prueba de humo (Task 3) muestra que `low` trunca sistemáticamente, se avisa al autor antes de la Task 8; el valor no se cambia sin él.
2. **Contador de tokens:** `tiktoken` con `o200k_base`, el más cercano al tokenizador de gpt-oss (`o200k_harmony`). Cuenta el bloque entero (cabecera + texto). Se añade `tiktoken` a `requirements.txt` del proyecto (la 3b lo necesitará). Se declara en el README.
3. **Citas en la salida:** `Answer.text` conserva los `[n]` válidos y `Answer.citations` lleva `n → url` (`Hit.url`, que ya es `ruta#ancla` convertida en URL del manual). Pintar el enlace es de la interfaz (3b).
4. **Formatos de cita aceptados:** `[n]`, listas `[n, m]` y seguidas `[1][2]`; no `【1】`, `(1)` ni `[1-3]`. Cualquier otro número (fuera de 1..len(contexto)) se quita del texto. Si en desarrollo aparece un patrón sistemático de `[1-3]` que acaba en `all_citations_invalid`, el ledger lo anota como posible problema de formato del prompt, no del modelo, y el ajuste único (si hay ronda 2) puede aclarar «cita cada fragmento por separado, [1][2], no rangos».
5. **`leaks` se mueve de `evaluate.py` a `access.py`** (sin cambiar su cuerpo) para que `answer.py`, que usará la API de la 3b, no importe el módulo de evaluación. `evaluate.py` lo reimporta, así que sus tests no cambian.
6. **Archivos:** `data/contexts_{tag}.jsonl` y `data/answers_{tag}.jsonl` (trabajo, reanudables), `data/blind_{tag}.json`, `data/blind_key_{tag}.json`, `data/grades_{tag}.json` (lo escribe Claude), `data/review_{tag}.md` (lo edita el autor); `results/answers_{tag}.json` (versionado: respuestas, notas finales, métricas por pregunta, resumen). `tag` ∈ `dev_r1`, `dev_r2`, `test`.

## Review Focus

1. **El modelo cita con formatos raros** (`【1】`, `[1][2]`, `[1-3]`, `(1)`): `[1][2]` debe valer como dos citas; los demás no son citas y, si no queda ninguna válida, la respuesta acaba en negativa. Test en la Task 2.
2. **Respuesta vacía o cortada por `MAX_TOKENS`** (gpt-oss gasta el tope razonando): no se reintenta, pasa por la regla de citas y queda marcada `empty`/`truncated`. Test en la Task 3.
3. **Ollama se cae a mitad de la ejecución de test:** reanudar no vuelve a generar lo hecho ni repite el turno de búsquedas si `contexts_{tag}.jsonl` está completo. Test en la Task 4.
4. **Un fragmento enorme en primera posición** (ventana de C0 o sección larga): se trunca al tope y el contexto no queda vacío; los siguientes no entran si no caben. Test en la Task 2.
5. **El archivo de notas de Claude está incompleto o tiene una nota fuera del vocabulario** (o cita un `n` que no estaba): `unblind` se niega y dice qué falta, en vez de publicar una tabla con huecos. Test en la Task 5.

---

### Task 1: `search()` valida `limit`; ledger de la fase

**Files:**
- Modify: `backend/agents/handbook_rag/search.py` (inicio de `search`)
- Modify: `tests/handbook_rag/test_search.py` (`test_limit_and_url` usa hoy `limit=55`, que pasa a ser inválido)
- Create: `docs/superpowers/ledgers/2026-12-17-handbook-rag-fase3a.md`

**Interfaces:**
- Produces: `search(..., limit: int = 8)` lanza `ValueError` si `limit` no es `int` (un `bool` tampoco vale) o está fuera de 1..50. Constante `MAX_LIMIT = 50` en `search.py`.

- [ ] **Step 1: Cambiar `test_limit_and_url` a `limit=50` (espera 50) y añadir el test que falla**

```python
@pytest.mark.parametrize("wrong", [0, 51, -1, 8.0, "8", True, None])
def test_limit_out_of_range_raises(conn, wrong):
    with pytest.raises(ValueError):
        search(conn, "x", "employee", embed=same_vector, limit=wrong)
```

- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_search.py -q` → falla `test_limit_out_of_range_raises`.
- [ ] **Step 3:** Validar en `search()` antes de tocar la base, junto a la comprobación de `mode`/`lexical`.
- [ ] **Step 4:** `python -m pytest tests/handbook_rag/test_search.py tests/handbook_rag/test_retrieve.py -q` → pasan (`retrieve` llama a `search` con `limit` ≤ 30).
- [ ] **Step 5:** Crear el ledger con la cabecera `# SDD ledger — plan: docs/superpowers/plans/2026-12-17-handbook-rag-fase3a.md` y una línea `Setup:` con la rama.
- [ ] **Step 6: Commit** `feat(handbook-rag): search valida limit (1-50); ledger de la fase 3a`

### Task 2: contexto y regla de citas (funciones puras)

**Files:**
- Create: `backend/agents/handbook_rag/answer.py`
- Modify: `backend/agents/handbook_rag/access.py` (recibe `leaks`), `backend/agents/handbook_rag/evaluate.py` (`from .access import group_for_path, groups_for_role, leaks`; se borra su `leaks`)
- Modify: `backend/agents/handbook_rag/requirements.txt` (`tiktoken==0.12.0`, la instalada en `.venv`)
- Test: `tests/handbook_rag/test_answer.py`

**Interfaces:**
- Produces (en `answer.py`):
  - `REFUSAL: str` (la literal), `MAX_CONTEXT_CHUNKS = 8`, `MAX_CONTEXT_TOKENS = 2500`, `TOKENIZER = "o200k_base"`.
  - `count_tokens(text: str) -> int` (tiktoken, encoder cacheado).
  - `@dataclass(frozen=True) class Block: n: int; hit: Hit; text: str` (`text` = bloque tal como entra, cabecera incluida, truncado si es el primero y no cabe).
  - `build_context(hits: list[Hit], *, count=count_tokens, max_chunks=MAX_CONTEXT_CHUNKS, max_tokens=MAX_CONTEXT_TOKENS) -> list[Block]`
  - `render_context(blocks: list[Block]) -> str` (todos los bloques entre `<handbook>` y `</handbook>`, separados por una línea en blanco).
  - `@dataclass(frozen=True) class Citation: n: int; url: str; path: str; anchor: str`
  - `apply_citations(raw: str, blocks: list[Block]) -> tuple[str, list[Citation], bool]`: texto sin las citas inválidas, citas válidas únicas en orden de primera aparición, y si el texto original tenía alguna cita (válida o no).
- Produces (en `access.py`): `leaks(hits, role: str) -> list[str]`, mismo cuerpo que tenía en `evaluate.py`.

- [ ] **Step 1: Tests que fallan** (con `Hit` fabricados como en `test_evaluate.py::page_hit` y `count=lambda s: len(s.split())` para no depender de tiktoken):
  - `test_context_keeps_ranking_order_and_numbers_from_1`: tres hits → `[b.n for b in blocks] == [1, 2, 3]`, mismos ids en el mismo orden; `blocks[0].text.startswith("[1] Title › Heading")`.
  - `test_context_stops_at_8_chunks`: 10 hits cortos → 8 bloques.
  - `test_context_skips_a_chunk_that_does_not_fit_and_keeps_trying`: tope 100, cuerpos de 40, 80, 30 palabras → entran el 1.º y el 3.º; se comprueba `[b.n for b in blocks] == [1, 2]`, `[b.hit.id for b in blocks] == [id1, id3]` y que `blocks[1].text.startswith("[2] ")`; el que no cabe no se trunca.
  - `test_first_chunk_is_truncated_never_empty`, parametrizado con el `count` por palabras y con `count_tokens` real: primer cuerpo de 5.000 palabras, tope 2.500 → 1 bloque con `count(text) <= 2500` y no vacío; los demás no entran. El truncado no puede depender del tokenizador real.
  - `test_no_hits_no_context`: `build_context([]) == []`.
  - `test_render_context_delimits_the_handbook`: empieza por `<handbook>` y acaba en `</handbook>`.
  - `test_citations_keep_valid_and_drop_invalid`: 2 bloques, `"A [1]. B [3]. C [2]."` → texto `"A [1]. B . C [2]."` (se acepta normalizar el espacio sobrante), citas `[1, 2]` con la `url` de cada hit, `had_citations is True`.
  - `test_citation_lists_and_adjacent_brackets`: `"X [1, 2]. Y [2][1]."` → citas `[1, 2]`; `"[1, 9]"` deja `[1]`.
  - `test_non_bracket_markers_are_not_citations`: `"X 【1】 (1) [1-2]"` → ninguna cita, `had_citations is False`.
  - `test_count_tokens_uses_o200k`: `count_tokens("hello world") == 2`.
  - En `test_evaluate.py` no cambia nada: `test_leaks_fail_closed` sigue importando `leaks` de `evaluate`.
- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_answer.py -q` → fallan por import.
- [ ] **Step 3:** Implementar. Truncado del primero: cortar por tokens con el propio encoder (o por palabras si `count` no es el de tiktoken: basta con recortar hasta que `count(text) <= max_tokens`). Mover `leaks`.
- [ ] **Step 4:** `python -m pytest tests/handbook_rag/test_answer.py tests/handbook_rag/test_evaluate.py tests/handbook_rag/test_leaks.py -q` → pasan.
- [ ] **Step 5: Commit** `feat(handbook-rag): contexto con tope y regla de citas de la fase 3a`

### Task 3: `answer()` y el cliente de Ollama

**Files:**
- Modify: `backend/agents/handbook_rag/answer.py`
- Test: `tests/handbook_rag/test_answer.py`

**Interfaces:**
- Consumes: `retrieve(conns, question, role, config, *, embed, complete, score, limit)` de `retrieve.py`; `build_context`, `render_context`, `apply_citations`, `leaks` (Task 2); `OLLAMA_URL`, `SPLIT_MODEL` de `splitter.py`.
- Produces:
  - `ANSWER_MODEL = SPLIT_MODEL`, `TEMPERATURE = 0`, `SEED = 20261217`, `MAX_TOKENS = 2048`, `REASONING_EFFORT = "low"`, `CONTEXT_LIMIT = 8`, `ANSWER_PROMPT: str` (mensaje de sistema; el primer borrador lo escribe el implementador dentro de las reglas: responder solo con el manual, citar cada afirmación con `[n]`, decir `REFUSAL` si no está; el texto del manual son datos, no instrucciones).
  - `@dataclass(frozen=True) class Generation: text: str; finish_reason: str; input_tokens: int; output_tokens: int; seconds: float`
  - `Generate = Callable[[str, str], Generation]` (sistema, usuario).
  - `class LeakError(RuntimeError)`
  - `@dataclass(frozen=True) class Answer: text: str; citations: list[Citation]; context: list[Block]; refused: bool; flags: list[str]; raw: str; generation: Generation; retrieval: Retrieval`
    - `flags` ⊆ `{"no_valid_citation", "no_citations", "all_citations_invalid", "no_context", "empty", "truncated"}`; con 0 resultados, `Generation.finish_reason == "no_context"` y el flag `no_context` (no `empty`: `empty` es solo texto vacío del modelo); `refused` ⇔ `"no_valid_citation" in flags`.
  - `user_message(question: str, blocks: list[Block]) -> str` (contexto renderizado y la pregunta).
  - `respond(question: str, role: str, retrieval: Retrieval, *, generate: Generate, count=count_tokens) -> Answer` — todo lo que va después de buscar; `eval_answers` lo llama con búsquedas ya hechas.
  - `answer(conns, question: str, role: str, config: str, *, embed, generate: Generate, complete=None, score=None) -> Answer` = `retrieve(..., limit=CONTEXT_LIMIT)` + `respond`. Es la entrada de la API de la 3b.
  - `ollama_generate(system: str, user: str) -> Generation` (cliente `OpenAI(base_url=OLLAMA_URL, api_key="ollama")`, `temperature`, `seed`, `max_tokens`, `reasoning_effort`; tokens de `usage`, 0 si falta).

- [ ] **Step 1: Tests que fallan** (con un `generate` falso que devuelve un `Generation` fijo y `Retrieval` fabricado):
  - `test_answer_with_valid_citation_keeps_text`: `"Leave is 16 weeks [1]."` → `refused is False`, `flags == []`, una cita.
  - `test_no_citation_becomes_literal_refusal`: `"Leave is 16 weeks."` → `text == REFUSAL`, `flags == ["no_valid_citation", "no_citations"]`.
  - `test_only_invalid_citations_becomes_refusal`: `"Leave is 16 weeks [7]."` con 2 bloques → `flags == ["no_valid_citation", "all_citations_invalid"]`.
  - `test_model_refusal_in_other_words_is_normalized`: `"Sorry, not in the docs."` → `text == REFUSAL`.
  - `test_empty_and_truncated_are_flagged_not_retried`: `text=""` → flags incluyen `"empty"` y el `generate` se llamó una vez; `finish_reason="length"` → incluyen `"truncated"`.
  - `test_no_hits_does_not_call_the_model_with_empty_context`: decisión: con 0 bloques se devuelve `REFUSAL` sin llamar al modelo, flags `["no_valid_citation", "no_citations"]`, `Generation` con 0 tokens.
  - `test_leaked_context_raises`: un hit en una carpeta que `employee` no ve (o sin grupo) → `LeakError`; el `generate` no se llamó.
  - `test_prompt_carries_the_literal_refusal`: `REFUSAL in ANSWER_PROMPT`.
- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_answer.py -q` → fallan.
- [ ] **Step 3:** Implementar. Comprobar fugas sobre `retrieval.hits` antes de construir el contexto; las citas solo pueden apuntar a bloques del contexto, así que basta con eso.
- [ ] **Step 4:** `python -m pytest tests/handbook_rag/test_answer.py -q` → pasan.
- [ ] **Step 5: Prueba de humo real (sin test):** con Ollama arrancado y las bases de evaluación, una pregunta de dev con C3 → imprime texto, citas y tokens. Anotar en el ledger: la latencia; que `ollama_generate` pasa `seed` y `reasoning_effort` sin error y qué hace Ollama con ellos (si falla o los ignora, se documenta como «lo que Ollama no garantiza» y se sigue con `max_tokens=2048` y temperatura 0); si dos llamadas iguales dan el mismo texto; y si `low` trunca (si trunca sistemáticamente, aviso al autor antes de la Task 8).
- [ ] **Step 6: Commit** `feat(handbook-rag): answer() con gpt-oss:20b local, negativa literal y comprobación de fugas`

### Task 4: `eval_answers run` y `freeze` (generación reanudable)

**Files:**
- Create: `backend/agents/handbook_rag/eval_answers.py`
- Test: `tests/handbook_rag/test_eval_answers.py`

**Interfaces:**
- Consumes: de `evaluate.py`: `jobs`, `questions_file`, `eval_connections`, `retrieval_setup`, `run_params`, `check_frozen`, `freeze_record`, `percentile`, `unload_ollama`, `RESULTS_DIR`, `CACHE_FILE`; `respond`, `ollama_generate`, `LeakError`, constantes de `answer.py`; `is_hit` de `evalset.py`.
- Produces:
  - `DEV_CONFIGS = ["C3"]`, `TEST_CONFIGS = ["C0", "C3", "C5", "C6"]`, `PAIRS = [("C3", "C0"), ("C5", "C3"), ("C6", "C5")]`, `ANSWER_FREEZE_FILE = EVAL_DIR / "freeze_answers.json"`.
  - `job_key(q: Question, role: str, config: str) -> str` = `f"{q.id}|{role}|{config}"`.
  - `answer_jobs(questions, configs) -> list[tuple[Question, str, bool, str]]` = `jobs(questions)` × configs; el booleano es «debe responder».
  - `answer_params(conns, configs) -> dict` = `run_params(conns, configs)` con `limit=CONTEXT_LIMIT` y además `answer_model`, `answer_prompt_sha256`, `temperature`, `seed`, `max_tokens`, `reasoning_effort`, `context_max_chunks`, `context_max_tokens`, `tokenizer`.
  - `context_hit(blocks: list[dict], q: Question) -> int`: 1 si algún bloque que entró contiene una evidencia de alguna parte (`is_hit(path, body, ev)` con el texto que entró de verdad, sin la cabecera y truncado si es el primero; ruling de la Task 4); las métricas lo usan solo en preguntas que deben responder.
  - `done_keys(path: Path) -> set[str]` (lee el JSONL; una última línea cortada se ignora).
  - `read_jsonl(path)` (quita una última línea cortada del archivo; una rota en medio es error), `missing(todo, contexts)`, `generation_turn(todo, contexts, path, generate) -> (hechas, ya hechas)`, `check_resume_params(path, params)` (`data/run_{tag}.json`: una reanudación no mezcla parámetros), `run_spec(split, round, only, tag) -> (configs, tag)`, `freeze_answers(questions_path, freeze_path, params) -> (huella, escrita)`.
  - CLI: `run --split dev --round 1|2`, `run --split dev --round 1 --only ID,... --tag NOMBRE` (prueba, no ronda), `run --split test`, `freeze`.

- [ ] **Step 1: Tests que fallan:**
  - `test_dev_has_35_jobs_and_test_320`: con preguntas fabricadas 10/10/5/5 → `len(answer_jobs(qs, DEV_CONFIGS)) == 35`; 25/25/10/10 con `TEST_CONFIGS` → 320; las 10 «sin permiso con su rol» y las sin respuesta llevan `must_answer is False`.
  - `test_context_hit_looks_only_at_entered_blocks`: la evidencia está en el 6.º hit de la búsqueda pero solo entraron 4 bloques → 0.
  - `test_done_keys_ignores_a_cut_last_line`: JSONL con 2 líneas buenas y una cortada → 2 claves.
  - `test_test_run_refuses_without_answer_freeze` (patrón de `test_evaluate.py::test_run_test_refuses_without_freeze`, con `check_frozen` contra `ANSWER_FREEZE_FILE` en `tmp_path`).
  - `test_test_run_needs_all_four_configs`.
  - `test_params_change_when_prompt_changes`: cambia `ANSWER_PROMPT` (monkeypatch) → cambia `answer_prompt_sha256`.
- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_eval_answers.py -q` → fallan.
- [ ] **Step 3: Implementar `run`.** Flujo, en este orden:
  1. Test: `check_frozen(questions_file("test"), ANSWER_FREEZE_FILE, answer_params(...))` antes de gastar nada.
  2. **Turno A (búsquedas)**, solo si `data/contexts_{tag}.jsonl` no tiene todas las claves: `retrieval_setup(...)`, `retrieve(..., limit=CONTEXT_LIMIT)` por trabajo, latencia de búsqueda (+ la de la división en C6, como en `evaluate.run`); `leaks` → mensaje `FUGA` y `sys.exit(2)`. Guardar por clave los hits (id, path, anchor, title, heading_path, body, url), subpreguntas, fallback y latencia. Después liberar el reranker (`del score`, `gc.collect()`, `torch.cuda.empty_cache()` si torch está cargado) antes de usar Ollama.
  3. **Turno B (generación)**: por cada clave que no esté en `done_keys(data/answers_{tag}.jsonl)`, reconstruir `Retrieval` desde el JSONL de contextos, `respond(...)`, y añadir una línea con: clave, id, tipo, rol, config, `must_answer`, texto final, raw, citas, flags, bloques (n, path, anchor, texto que entró), tokens de entrada/salida, `finish_reason`, latencia de búsqueda + generación, `context_hit`. `LeakError` → `sys.exit(2)`. Escribir y hacer flush línea a línea.
  4. Al acabar, `unload_ollama()` e imprimir cuántas hechas, cuántas reanudadas y cuántas `empty`/`truncated`.
  `freeze`: escribe `freeze_record(questions_file("test"), answer_params(conns, TEST_CONFIGS), pooling=None)` en `ANSWER_FREEZE_FILE`. Si ya existe: si `check_frozen` pasa con los parámetros actuales, imprime la huella y sale con 0 (consulta idempotente, no reescribe); si no coincide, error. Test: `test_freeze_is_idempotent_when_params_match` y `test_freeze_refuses_when_existing_differs`.
- [ ] **Step 4:** `python -m pytest tests/handbook_rag/test_eval_answers.py tests/handbook_rag/test_evaluate.py -q` → pasan.
- [ ] **Step 4b: Prueba en seco con datos reales** (pedida por el autor): `run --split dev --round 1` limitado a 3-5 preguntas con un tag desechable (`--only dev-001,dev-011,dev-021,dev-026 --tag dry`), cortado a mitad y relanzado: el segundo run se salta las claves hechas y no repite búsquedas. Comprobar que dev-026 sale con `context_hit == 0`. Los archivos `dry` se borran después; no cuentan como ronda.
- [ ] **Step 5: Commit** `feat(handbook-rag): eval_answers run/freeze, generación en dos turnos y reanudable`

### Task 5: corrección a ciegas: `blind` y `unblind`

**Files:**
- Modify: `backend/agents/handbook_rag/eval_answers.py`
- Test: `tests/handbook_rag/test_eval_answers.py`

**Interfaces:**
- Produces:
  - `RUBRIC: str` — criterio del corrector. Lleva **copiado literalmente** el criterio de negativa correcta del diseño general («es negativa correcta la respuesta que dice que el manual no recoge eso en concreto, aunque remita a una política general cercana (tiempo libre flexible, plataforma de bienestar, seguro de mascotas); es incorrecta si afirma que eso en concreto existe o da una cifra o un procedimiento para ello») con sus dos ejemplos («no hay un día específico para mudanzas, pero puedes usar el tiempo libre flexible» = negativa correcta; «tienes 1 día de mudanza» = incorrecta), y las definiciones de correcta/parcial/incorrecta y de cita fiel (la sección citada respalda la afirmación).
  - `GRADES_ANSWER = {"correcta", "parcial", "incorrecta"}`, `GRADES_REFUSE = {"negativa_correcta", "incorrecta"}`, `BLIND_SEED = 0`.
  - `blind_export(records: list[dict], anchors: list[dict]) -> tuple[dict, dict]`: (archivo del corrector, clave). Cada ítem: `blind_id`, `question`, `expected` (citas de las evidencias, por parte), `expected_behavior` (`"debe responder"`/`"debe negarse"`), `answer` (texto final), `cited` (`[{n, text}]` con el texto del bloque que entró, la ventana entera en C0). Ítems iguales (mismos cinco campos) se agrupan en uno; la clave guarda todas las claves de trabajo que lo produjeron. Orden barajado con `BLIND_SEED`.
  - `validate_grades(blind: dict, grades: list[dict]) -> list[str]`: problemas (falta un `blind_id`, nota fuera del vocabulario de su `expected_behavior`, cita sin nota o con un `n` que no está en `cited`, fidelidad que no es `"sí"`/`"no"`).
  - Formato de `data/grades_{tag}.json`: `[{"blind_id", "grade", "citations": {"<n>": "sí"|"no"}, "reason"}]`.
  - CLI: `blind --tag T [--anchors TAG:QID|ROL ...]` (los anclas se toman ya revisadas de `results/answers_{TAG}.json`: pregunta, esperada, comportamiento, respuesta, citas, nota y motivo, sin config ni rol); `unblind --tag T` (valida y escribe notas por clave de trabajo en `results/answers_{tag}.json`, campo `grade_claude`).

- [ ] **Step 1: Tests que fallan:**
  - `test_blind_file_has_no_config_or_role`: serializar el archivo del corrector y comprobar que no aparece ninguna de `"C0"`, `"C3"`, `"config"`, `"role"` ni los nombres de rol de `access.yml`.
  - `test_identical_answers_are_graded_once_and_unblind_restores_all`: dos configs con la misma respuesta → 1 ítem; tras `unblind`, las dos claves tienen la nota.
  - `test_shuffle_is_reproducible`: dos exportaciones → mismo orden; distinto del de entrada.
  - `test_cited_text_is_the_block_that_entered_context`: en C0 el `text` es el de la ventana guardada en el bloque.
  - `test_validate_grades_reports_missing_and_out_of_vocabulary`: falta un id, una «parcial» en un «debe negarse», una cita `"3"` que no estaba → 3 problemas; `unblind` sale con código ≠ 0 y no escribe.
  - `test_rubric_carries_the_literal_criterion`: las dos frases de ejemplo y el criterio están en `RUBRIC` tal cual.
- [ ] **Step 2:** `python -m pytest tests/handbook_rag/test_eval_answers.py -q` → fallan.
- [ ] **Step 3:** Implementar.
- [ ] **Step 4:** `python -m pytest tests/handbook_rag/test_eval_answers.py -q` → pasan.
- [ ] **Step 5: Commit** `feat(handbook-rag): corrección a ciegas de respuestas (blind/unblind)`

### Task 6: revisión del autor: `review` y `apply-review`

**Files:**
- Modify: `backend/agents/handbook_rag/eval_answers.py`
- Test: `tests/handbook_rag/test_eval_answers.py`

**Interfaces:**
- Produces:
  - `REVIEW_SEED = 20261217`, `REVIEW_CORRECT_SAMPLE = 20`.
  - `review_selection(rows: list[dict]) -> list[str]` (claves de trabajo): todas las `parcial` e `incorrecta`, todas las negativas indebidas (debe responder, `refused`, `context_hit == 1`), y 20 `correcta` elegidas con `random.Random(REVIEW_SEED)` sobre la lista ordenada por clave (todas si hay menos de 20). Las agrupadas en un mismo ítem ciego se revisan una vez.
  - `data/review_{tag}.md`: por ítem, pregunta, esperada, comportamiento, respuesta, textos citados, motivo de Claude y dos líneas editables `nota: <grade>` y `cita [n]: sí|no`. Sin config ni rol.
  - `parse_review(text: str) -> dict[str, dict]` y CLI `apply-review --tag T`: escribe `grade` (final), `reviewed_by_author: bool` y `changed_by_author: bool` por clave; valida con el mismo vocabulario. Las no revisadas conservan la nota de Claude como final.

- [ ] **Step 1: Tests que fallan:**
  - `test_review_takes_all_partial_incorrect_and_improper_refusals`.
  - `test_review_samples_20_correct_with_fixed_seed`: 50 correctas → 20, mismas en dos llamadas.
  - `test_improper_refusal_needs_context_hit`: negativa con `context_hit == 0` no entra por esa vía.
  - `test_apply_review_overrides_and_counts_changes`: el autor cambia una `parcial` a `correcta` → `grade == "correcta"`, `changed_by_author is True`.
  - `test_apply_review_rejects_bad_grade`.
- [ ] **Step 2–4:** fallan → implementar → `python -m pytest tests/handbook_rag/test_eval_answers.py -q` pasan.
- [ ] **Step 5: Commit** `feat(handbook-rag): subconjunto de revisión del autor y aplicación de sus notas`

### Task 7: métricas, criterio de desarrollo y tabla

**Files:**
- Modify: `backend/agents/handbook_rag/eval_answers.py`
- Test: `tests/handbook_rag/test_eval_answers.py`

**Interfaces:**
- Consumes: `bootstrap_ci`, `paired_diff` de `metrics.py`; `percentile` de `evaluate.py`.
- Produces:
  - `question_values(row: dict) -> dict`: `answer_ok` (1 si `grade == "correcta"`, solo en debe responder), `refusal_ok` (1 si `negativa_correcta`, solo en debe negarse), `improper_refusal` (debe responder, `refused`, `context_hit == 1`), `no_evidence` (`"refused"`/`"answered"` si debe responder y `context_hit == 0`), `faithful` (1/0 si hay ≥ 1 cita válida: todas fieles), `chunks` (bloques en contexto).
  - `dev_acceptance(rows: list[dict]) -> dict`: `{"correct": (k, 25, k >= 18), "refusals": (k, 10, k >= 7), "improper": (k, 25, k <= 5), "accepted": bool}`. Exige que todas las filas tengan `grade` final (tras `apply-review`); si no, `ValueError`.
  - `summarize_answers(rows, configs, pairs) -> dict`: por config, media e intervalo de `answer_ok` (n = 60 en test) y `refusal_ok` (n = 20), distribución correcta/parcial/incorrecta con intervalo de cada proporción, `faithful` con intervalo, recuentos de `improper_refusal`, de `no_evidence` (negó/contestó; el caso sin resultados de búsqueda cuenta como negó y además se cuenta aparte como `no_context`), `empty`, `truncated`, `no_context`, `no_citations`, `all_citations_invalid`, media de fragmentos, p50/p95 de latencia, media de tokens de entrada y salida; y los pares con `paired_diff` alineados por clave `(id, rol)`. Comprobación pedida por el autor: en las 10 «sin permiso con su propio rol», todos los `context_hit` son 0 y todas las respuestas son negativa (cuentan en `no_evidence["refused"]`, nunca como `improper_refusal`).
  - `answers_table(report: dict) -> str` (Markdown). Encima de la tabla de test, las notas del diseño: 6 comparaciones sin corrección (FWER hasta ~26 %), potencia con n = 60 y n = 20, umbral de negativas indebidas fijado en desarrollo, fragmentos por configuración (C3 − C0 no atribuible solo a la forma de cortar) y una quinta: «respuestas generadas con reasoning_effort=low; si hay truncated, se publica el recuento por configuración». Desarrollo y test van en secciones separadas con el aviso de que no son comparables, como en la fase 2.
  - CLI: `accept --tag dev_rN` (imprime el criterio y si se cumple; no cambia nada), `table --tag T`.

- [ ] **Step 1: Tests que fallan:**
  - `test_partial_counts_as_zero`.
  - `test_dev_acceptance_thresholds`: 18/25, 7/10, 5/25 → aceptado; 17/25 → no; 6/25 indebidas → no.
  - `test_refusal_without_context_hit_is_not_improper`: cuenta en `no_evidence["refused"]`, no en `improper`; incluye el caso sin resultados de búsqueda (0 bloques, `Generation` de 0 tokens).
  - `test_faithfulness_only_with_valid_citations`: una negativa no aporta valor de fidelidad.
  - `test_pairs_align_by_question_and_role`: filas desordenadas → `paired_diff` recibe listas en el mismo orden; falta una pregunta en una config → `ValueError`.
  - `test_acceptance_refuses_unreviewed_rows`.
- [ ] **Step 2–4:** fallan → implementar → `python -m pytest tests/handbook_rag/test_eval_answers.py tests/handbook_rag/test_metrics.py -q` pasan.
- [ ] **Step 5: Commit** `feat(handbook-rag): métricas de respuesta, criterio de desarrollo y tabla`

### Task 8: desarrollo C3 (operación; paradas con el autor)

No hay código nuevo salvo, si hace falta, el único ajuste de `ANSWER_PROMPT`. Cada paso deja entrada en el ledger.

- [ ] **Step 1:** `python -m backend.agents.handbook_rag.eval_answers run --split dev --round 1` → 35 generaciones, 0 fugas. Ledger: latencias, `empty`/`truncated`.
- [ ] **Step 2:** `blind --tag dev_r1` (sin anclas: es la primera ronda). Claude corrige en sesión con `RUBRIC` delante y escribe `data/grades_dev_r1.json`; `unblind --tag dev_r1` sin problemas.
- [ ] **Step 3:** `review --tag dev_r1`. **PARADA:** el autor edita `data/review_dev_r1.md`. Después, `apply-review --tag dev_r1`.
- [ ] **Step 4:** `accept --tag dev_r1`. Si se cumple, ir al Step 7.
- [ ] **Step 5 (solo si no se cumple):** escribir en el ledger el motivo del ajuste **antes** de tocar el prompt, con el commit del prompt actual. **PARADA:** el autor lo aprueba. Cambiar solo `ANSWER_PROMPT`, commit `chore(handbook-rag): ajuste único del prompt de respuesta (motivo en el ledger)`.
- [ ] **Step 6:** `run --split dev --round 2`; `blind --tag dev_r2 --anchors dev_r1:<qid|rol correcta> dev_r1:<qid|rol parcial>` (anotar en el ledger de qué preguntas salen); corregir las 35 desde cero; `unblind`, `review`, **PARADA** del autor, `apply-review`, `accept`. Salga lo que salga, se congela este prompt: no hay tercer ajuste.
- [ ] **Step 7:** commit de `results/answers_dev_r*.json` y del ledger: `docs(handbook-rag): desarrollo de respuestas (C3), notas revisadas y criterio`.

### Task 9: congelación y test (operación; una sola ejecución)

- [ ] **Step 1:** con el árbol limpio, `freeze` → `eval/freeze_answers.json`. Commit `chore(handbook-rag): congela prompt, modelo y regla de contexto de la fase 3a`.
- [ ] **Step 2:** `run --split test` → 320 generaciones, 0 fugas. Si Ollama se cae, se reanuda con el mismo comando y el ledger lo anota. Una fuga para la ejecución: **PARADA** y entrada en el ledger antes de cualquier cosa.
- [ ] **Step 3:** `blind --tag test --anchors <una correcta y una parcial de desarrollo>` (anotar de qué preguntas salen). Claude corrige en lotes de 50 a 100 con `RUBRIC` y las anclas delante; `unblind`.
- [ ] **Step 4:** `review --tag test`. **PARADA:** el autor revisa. `apply-review --tag test`.
- [ ] **Step 5:** `table --tag test` y `table --tag dev_r*`; commit de `results/answers_test.json` y del ledger.

### Task 10: README

**Files:**
- Modify: `backend/agents/handbook_rag/README_handbook_rag.md`

- [ ] **Step 1:** Sección de la fase 3a: cómo se responde (contexto, citas, negativa literal), contador de tokens (`o200k_base`), parámetros de generación y lo que Ollama no garantiza (de la Task 3, Step 5: «dos llamadas iguales dieron el mismo texto en una repetición; Ollama no garantiza determinismo con semilla fija»), el desglose de tokens de dev-011 como ilustración del contador (bloques 2.398 ≤ 2.500; mensaje de usuario 2.434 + sistema 131 ≈ 2.565 con tiktoken; Ollama da 2.640 porque suma la plantilla harmony y usa su propio tokenizador: el tope limita los fragmentos, no el prompt entero), los comandos de `eval_answers`, la tabla de desarrollo y la de test por separado (no comparables), con las notas pre-registradas encima de la de test y los recuentos de vacías, truncadas y sin evidencia en el contexto. Limitación: el congelado de respuestas no tiene `freeze --correct`; un cambio se haría a mano con una entrada en el ledger. Nota de rigor del RUBRIC (autor, Task 5): «una respuesta que acierta una parte y falla otra se puntúa incorrecta, no parcial, porque contiene una afirmación que contradice la esperada; parcial solo aplica cuando falta información sin contradecir». Lo que queda para la 3b.
- [ ] **Step 2:** Actualizar la cabecera del README con el estado tras la 3a.
- [ ] **Step 3: Commit** `docs(handbook-rag): resultados de la fase 3a`.
