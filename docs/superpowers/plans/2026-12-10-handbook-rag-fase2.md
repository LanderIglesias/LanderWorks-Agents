# Handbook RAG, fase 2: evaluación de la búsqueda. Plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** medir la búsqueda con 100 preguntas revisadas por el autor y publicar la tabla C0-C6 con intervalos de confianza, sin ajustar nada con las preguntas de test.

**Architecture:** las preguntas viven en dos JSON versionados (`eval/questions_dev.json`, `eval/questions_test.json`) y una CLI las comprueba contra el manual descargado. Cada configuración es una entrada de `CONFIGS` que `retrieve()` traduce en llamadas a la `search()` de la fase 1: C0 usa otra base de datos con ventanas de 500 palabras, la división y el reordenado son funciones con dependencias inyectadas (modelo local y cross-encoder), y CI las prueba con dobles. `evaluate.py` ejecuta, puntúa, calcula intervalos bootstrap pareados y escribe `results/`.

**Tech Stack:** Python 3.12, psycopg 3, Postgres 16 + pgvector (fase 1), `openai` (embeddings y cliente compatible para Ollama), Ollama con `gpt-oss:20b` para dividir, `sentence-transformers` + `torch` CUDA con `BAAI/bge-reranker-v2-m3` para reordenar (solo en local).

**Spec:** `docs/superpowers/specs/2026-12-07-handbook-rag-design.md` (secciones "División de la pregunta", "Reordenado", "Permisos" y "Evaluación"). Fase 1: `docs/superpowers/plans/2026-12-07-handbook-rag-fase1.md` y `backend/agents/handbook_rag/README_handbook_rag.md`.

## Decisiones cerradas (2026-12-10)

- **Embeddings: OpenAI `text-embedding-3-small` a 768 dimensiones**, como en la fase 1. C0 cuesta unos 0,20 $ y el acumulado del proyecto queda en unos 0,42 $. La parada dura de la Task 3 se mantiene.
- **Número de preguntas:**

| | Directas | Comparativas | Sin respuesta | Sin permiso | Total |
|---|---|---|---|---|---|
| Desarrollo | 10 | 10 | 5 | 5 | 30 |
| Test | 25 | 25 | 10 | 10 | 70 |
| **Total** | 35 | 35 | 15 | 15 | **100** |

  Solo si la revisión se atasca, antes de congelar se recorta a 80 en total (28/28/12/12). Desarrollo se queda en 30 y el test pasa a 18/18/7/7 = 50.
- **Aprobadas** las cinco decisiones de abajo: pooling ciego con las condiciones de la Task 9, lotes, `gpt-oss:20b`, `requirements-eval.txt` aparte, y ritmo de tres semanas con ejecución nativa y revisión independiente al final.

## Decisiones que se pidieron al autor antes de ejecutar

1. **Evidencias alternativas en test (el diseño se contradice).** El diseño pide revisar "los primeros resultados de todas las configuraciones" para aceptar todos los sitios con el mismo dato, y también congelar el test "antes de la primera ejecución". Revisar esos resultados ya es ejecutar sobre test. **Propuesta:** un paso de *pooling* después de congelar los parámetros con desarrollo y antes de congelar las preguntas. Por cada pregunta de test se enseñan solo las secciones de los 8 primeros de C0-C6 que no son ya evidencia, sin rangos, sin métricas y sin decir qué configuración las trajo. El autor marca cuáles responden la pregunta y después se congela. Como los parámetros ya no se pueden tocar, ver esas secciones no permite ajustar nada. La alternativa es no hacer pooling, y entonces las configuraciones que encuentren el dato en otra página saldrán castigadas.
2. **Composición de los lotes.** El lote 1 lleva 25 preguntas de desarrollo: 10 directas, 10 comparativas y 5 sin permiso. Las 5 de desarrollo sin respuesta pasan al lote 2, porque la fase 2 no las puntúa (no hay evidencia que buscar; se usan en la fase 3) y así el lote 1 trae todo lo que hace falta para ajustar. Lote 2: esas 5 más 20 de test (7 directas, 7 comparativas, 3 sin respuesta, 3 sin permiso). Lotes 3 y 4: 25 de test cada uno, con 9 directas y 9 comparativas en cada lote, 4 sin respuesta y 3 sin permiso en el lote 3, y 3 sin respuesta y 4 sin permiso en el lote 4. Total de test: 70 (25/25/10/10). Las comparativas del test incluyen comparaciones entre aspectos relacionados (test-008 a test-011) y preguntas de dos partes no relacionadas entre sí (test-012 a test-014), para probar que la división funciona en ambos casos.
3. **Modelo para dividir: `gpt-oss:20b` en Ollama**, que pesa 13 GB y no está descargado (sí lo están `qwen3:14b` y otros). Con él la fila C4 de la demo usa el mismo modelo que Groq usará en la fase 5. Con `qwen3:14b` no habría descarga, pero C4 mediría otro modelo.
4. **Dependencias del reordenado:** `torch` con CUDA (unos 2,5 GB) y `sentence-transformers`, más el modelo (unos 2,3 GB). Van en `requirements-eval.txt`, fuera del `requirements.txt` del agente y fuera de CI.
5. **Ritmo:** el diseño ponía una semana entre lotes, así que la fase duraba al menos tres semanas. Las tareas 3 a 8 avanzan mientras tanto con las preguntas de desarrollo. **Cambio del autor (2026-12-15):** se quita la semana entre lotes; los lotes 3 y 4 van seguidos, al ritmo de revisión del autor.

## Global Constraints

- Ajustes (marcadores del detector, prompt de división, profundidades y variante léxica) **solo con desarrollo**. Ninguna tarea abre resultados de test antes de la Task 10, salvo el pooling ciego de la Task 9.
- Test congelado antes de su primera ejecución: `eval/freeze.json` guarda el sha256 de `questions_test.json` y los parámetros. `evaluate run --split test` se niega si algo no coincide. Una corrección posterior solo cambia una respuesta esperada errónea frente al manual y se anota con su motivo.
- Los resultados guardan todos los parámetros: commit, modelo y dimensiones de embeddings, `CHUNKER_VERSION`, `MAX_WORDS`, ventanas de C0, `CANDIDATES`, k de RRF, profundidad del reordenado, modelo y sha256 del prompt de división, versión del detector.
- Umbral único: **cero fugas**. Cualquier fragmento devuelto de un grupo que el rol no ve hace fallar la ejecución.
- La tabla se publica salga lo que salga. Solo se dice "mejora" o "empeora" si el intervalo del 95 % de la diferencia pareada no incluye el cero; si no, "sin diferencia demostrable". `ts_rank_cd` no se llama BM25.
- Gasto: el único pago es el índice C0 (unos 0,20 $). Las preguntas, subpreguntas y reembeddings de C1 salen de la caché o cuestan céntimos. **Tope duro en la Task 3:** no se lanza el índice C0 sin la confirmación escrita del autor en ese momento.
- Las preguntas, en inglés. Al menos la mitad, con palabras distintas a las del manual. Las citas son cortas (3 a 30 palabras) y literales del `.md`, sin ningún texto completo del manual en el repo.
- Ninguna pregunta de evaluación repite una de `probes.json`: esos sondeos ya se usaron para elegir parámetros.
- Base de evaluación propia, `handbook_eval`, y otra para C0, `handbook_eval_c0`. La de desarrollo, `handbook_dev`, no se toca.

## Review Focus

1. **Cita que cruza el corte entre dos fragmentos:** la pregunta puntuaría 0 en una configuración por cómo se corta, no por cómo busca. `check` exige que la cita esté entera en al menos un fragmento de la sección en C1 y en al menos una ventana de C0. Test en la Task 1.
2. **Ollama apagado o CUDA no disponible a mitad de la ejecución:** sin control, C4-C6 se convertirían en C3 sin avisar y la tabla mentiría. Un fallo de conexión aborta la ejecución. Solo una respuesta inválida del modelo cae a la pregunta original, y se cuenta en los resultados. Tests en las Tasks 5 y 6.
3. **El mismo fragmento traído por dos subpreguntas:** se cuenta una vez. Test en la Task 7.
4. **`questions_test.json` editado después de congelar:** `run --split test` se niega. Test en la Task 9.
5. **Base C0 mal cargada** (otro modelo, otras dimensiones o cortada por secciones): `retrieve` comprueba `index_meta` antes de buscar. Test en la Task 7.

---

### Task 1: Formato de las preguntas y comprobación contra el manual

**Files:**
- Create: `backend/agents/handbook_rag/evalset.py`
- Create: `backend/agents/handbook_rag/eval/questions_dev.json` y `eval/questions_test.json` (ambos `[]`)
- Modify: `backend/agents/handbook_rag/measure.py` (`_flat` pasa a importarse de `evalset.normalize`)
- Test: `tests/handbook_rag/test_evalset.py`

**Interfaces:**
- Consumes: `chunker.Chunk`, `chunker.chunk_markdown`, `access.groups_for_role`, `access.group_for_path`.
- Produces:
  - `Evidence(path: str, anchor: str, quote: str)`, frozen dataclass.
  - `Question(id, split: Literal["dev","test"], type: Literal["direct","comparative","unanswerable","forbidden"], question: str, role: str, paraphrased: bool, parts: list[list[Evidence]], authorized_role: str | None)`. Cada parte es una lista de evidencias alternativas: vale cualquiera.
  - `load_questions(path: Path) -> list[Question]` (ValueError con el id si el esquema falla).
  - `normalize(text: str) -> str` (espacios colapsados y minúsculas).
  - `is_hit(path: str, body: str, ev: Evidence) -> bool`. Revisado el 2026-12-14 (lote 2): compara texto plano con `plain_text()` (Markdown sin énfasis, enlaces, código ni HTML), para que una cita valga aunque en el `.md` cruce un marcador. Con las 65 evidencias de los lotes 1 y 2, los fragmentos que dan acierto fueron los mismos antes y después.
  - `check(questions, chunks_by_path, windows_by_path, probe_questions) -> list[str]`, con un problema legible por línea y una lista vacía si todo está bien.

- [ ] **Step 1: Escribir los tests.** Usar un manual inventado de dos páginas, creado con `chunk_markdown` sobre textos del propio test.

```python
def test_schema_rules():          # direct: 1 parte; comparative: 2-4; unanswerable: 0; forbidden: >=1 y authorized_role
def test_quote_must_be_in_section():       # cita fuera de la sección del anchor -> problema con el id
def test_quote_split_across_chunks_is_reported():  # cita que solo existe cruzando dos fragmentos -> problema
def test_forbidden_roles():       # role no ve ninguna página de evidencia; authorized_role las ve todas
def test_paraphrase_share_below_half_is_reported()
def test_probe_question_reused_is_reported()
def test_is_hit_ignores_case_and_whitespace_only():  # "16 Weeks\n of" casa con "16 weeks of"; no casa con otra página
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_evalset.py -q`. Debe fallar con ImportError.
- [ ] **Step 3: Implementar `evalset.py`.** Las reglas de `check`:
  - Ids únicos con prefijo `dev-` o `test-`, coherente con el archivo.
  - Citas de 3 a 30 palabras.
  - La página existe y el anchor es el de algún fragmento suyo.
  - La cita normalizada está dentro de algún fragmento con ese anchor y dentro de alguna ventana de esa página. Las ventanas se comprueban solo si se pasan `windows_by_path`.
  - Permisos según el tipo, como en el test.
  - Al menos un 50 % de `paraphrased` en cada archivo.
  - Ninguna pregunta igual (normalizada) a una de `probes.json`.
- [ ] **Step 4: Comprobar que pasan.** Ejecutar `pytest tests/handbook_rag/test_evalset.py tests/handbook_rag/test_measure.py -q`. Debe pasar.
- [ ] **Step 5: Commit.** Mensaje: `feat(handbook-rag): formato y comprobación de las preguntas de evaluación`.

### Task 2: Lote 1, 25 preguntas de desarrollo → PARADA: revisión del autor

**Files:**
- Modify: `backend/agents/handbook_rag/eval/questions_dev.json`
- Create: `backend/agents/handbook_rag/evaluate.py` con el subcomando `check`

**Interfaces:**
- Produces: `python -m backend.agents.handbook_rag.evaluate check [--split dev|test]`. Carga el manual de `data/handbook`, trocea con `chunk_markdown` (y `window_chunks` cuando exista), imprime los problemas y sale con código 1 si hay alguno.

- [ ] **Step 1: Redactar el lote 1.** Son 10 directas, 10 comparativas y 5 sin permiso. Se escriben leyendo el `.md` en `data/handbook/content`, no los resultados de la búsqueda.
  - Al menos 13 de las 25 marcadas como paráfrasis.
  - Las comparativas reparten sus evidencias entre páginas distintas, al menos en 6 de las 10.
  - Las sin permiso cubren los cuatro grupos restringidos.
- [ ] **Step 2: Comprobar el lote.** Ejecutar `python -m backend.agents.handbook_rag.evaluate check --split dev`. Debe salir con código 0.
- [ ] **Step 3: Commit.** Mensaje: `eval(handbook-rag): lote 1 de preguntas (desarrollo, borrador)`.
- [ ] **Step 4: PARADA.** Pasar al autor una tabla con id, tipo, rol, pregunta, página y cita. Se corrige lo que marque y se hace commit con `eval(handbook-rag): lote 1 revisado`. Mientras se revisa, se siguen las Tasks 3 a 7, que no dependen del contenido. La Task 8 espera a la revisión.

### Task 3: Ventanas de C0 y bases de evaluación → PARADA antes de pagar

**Files:**
- Modify: `backend/agents/handbook_rag/chunker.py` (añadir `window_chunks`, `WINDOW_WORDS = 500` y `WINDOW_OVERLAP = 50`)
- Modify: `backend/agents/handbook_rag/index.py` (añadir `--chunking sections|windows`; `meta` guarda `chunking`, más `window_words` y `window_overlap` cuando son ventanas)
- Modify: `docker-compose.handbook.yml` o un script de arranque para crear `handbook_eval` y `handbook_eval_c0`
- Test: `tests/handbook_rag/test_chunker.py` y `tests/handbook_rag/test_index.py`

**Interfaces:**
- Produces: `window_chunks(path: str, text: str) -> list[Chunk]`.
  - Mismo preprocesado que `chunk_markdown`: front matter, borradores, shortcodes y comentarios.
  - Las palabras salen de las secciones de `_sections` en orden. Cada ventana avanza 450 palabras y nunca cruza archivos.
  - `heading_path` y `anchor` son los de la sección donde empieza la ventana. `ord` es secuencial.
  - Una ventana de más de `MAX_CHARS` caracteres se parte por caracteres (texto CJK sin espacios).

- [ ] **Step 1: Escribir los tests.**

```python
def test_windows_overlap_50_words():   # texto de 1.000 palabras -> ventanas que empiezan en 0, 450 y 900
def test_window_takes_section_where_it_starts():  # una ventana que empieza en "## A" y entra en "## B" lleva anchor "a"
def test_windows_never_cross_files_and_skip_drafts()
def test_windows_strip_shortcodes_like_sections()  # mismo texto visible que chunk_markdown
def test_index_meta_records_chunking():  # meta["chunking"] == "windows" y meta["window_words"] == 500
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_chunker.py tests/handbook_rag/test_index.py -q`. Deben fallar los cinco tests nuevos.
- [ ] **Step 3: Implementar.** Mover el preprocesado común de `chunk_markdown` a un helper privado `_prepare(path, text) -> tuple[str, str] | None`, que devuelve el título y el texto, y usarlo en las dos funciones.
- [ ] **Step 4: Comprobar que pasan.** Ejecutar el mismo comando. Deben pasar todos, también los de la fase 1.
- [ ] **Step 5: Cargar `handbook_eval`.** Ejecutar `HANDBOOK_DATABASE_URL=<.../handbook_eval> python -m backend.agents.handbook_rag.index --chunking sections`. Toda la estimación debe salir de la caché (0,00 $). Si estima más de 0,01 $, parar: indicaría que el texto de algún fragmento ha cambiado.
- [ ] **Step 6: Estimar C0 sin pagar.** Ejecutar `index --chunking windows` contra `handbook_eval_c0` sin `--yes` y responder que no. Anotar en el ledger el número de ventanas y la estimación; se esperan unos 14.000 y unos 0,20 $.
- [ ] **Step 7: Commit.** Mensaje: `feat(handbook-rag): ventanas de 500 palabras para la línea base C0`.
- [ ] **Step 8: PARADA DURA.** Pedir al autor confirmación escrita del gasto estimado y del saldo. Sin ella no se ejecuta el índice C0, y las Tasks 4 a 7 siguen sin C0.
- [ ] **Step 9: Indexar C0 con confirmación.** Ejecutar `index --chunking windows --max-usd 0.5 --yes` contra `handbook_eval_c0`. Anotar en el ledger el coste real, las ventanas y el espacio.

### Task 4: Métricas e intervalos bootstrap

**Files:**
- Create: `backend/agents/handbook_rag/metrics.py`
- Test: `tests/handbook_rag/test_metrics.py`

**Interfaces:**
- Produces:
  - `first_rank(results: list[tuple[str, str]], part: list[Evidence]) -> int | None`. Recibe pares (path, body) en orden y devuelve la posición, empezando en 1.
  - `question_scores(results, q: Question) -> dict` con `hit8`, `rr10` y `full8`. `full8` es 1 si todas las partes tienen rango ≤ 8, y solo se calcula en comparativas.
  - `bootstrap_ci(values: list[float], *, n=10_000, seed=0) -> tuple[float, float]`, por percentiles del 95 %.
  - `paired_diff(a: list[float], b: list[float], **kw) -> dict` con `mean`, `lo`, `hi` y `verdict` en `"mejora" | "empeora" | "sin diferencia demostrable"`.

- [ ] **Step 1: Escribir los tests.**

```python
def test_hit_and_rr():                # evidencia en posición 3 -> hit8 1, rr10 1/3; en 9 -> hit8 0, rr10 1/9; en 11 -> 0, 0
def test_alternatives_any_counts()    # vale cualquiera de las evidencias de una parte
def test_full_coverage_needs_every_part()  # dos partes, una en 2 y otra en 12 -> hit8 1, full8 0
def test_bootstrap_is_deterministic_and_brackets_mean()
def test_paired_diff_verdicts():      # a = b -> "sin diferencia demostrable"; a = 1 y b = 0 en las 25 -> "mejora"
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_metrics.py -q`. Debe fallar con ImportError.
- [ ] **Step 3: Implementar.** Usar `random.Random(seed)` de la stdlib. El remuestreo es por pregunta y pareado: en `paired_diff` se remuestrean los mismos índices para a y b.
- [ ] **Step 4: Comprobar que pasan.** Ejecutar el mismo comando. Debe pasar.
- [ ] **Step 5: Commit.** Mensaje: `feat(handbook-rag): métricas de búsqueda e intervalos bootstrap pareados`.

### Task 5: División de la pregunta

**Files:**
- Create: `backend/agents/handbook_rag/splitter.py`
- Test: `tests/handbook_rag/test_splitter.py`

**Interfaces:**
- Produces:
  - `DETECTOR_VERSION = 1`, `SPLIT_MODEL = "gpt-oss:20b"`, `PROMPT` (texto fijo, en inglés).
  - `needs_split(question: str) -> bool`. Salta con los marcadores del diseño (*compare*, *difference*, *versus*/*vs*, *both*, *between … and …*) como palabras completas, o con dos o más `?`.
  - `split(question: str, complete: Callable[[str], str]) -> tuple[list[str], bool]`. Devuelve las subpreguntas y si hubo *fallback*.
  - `ollama_complete(prompt: str) -> str`. Usa el cliente `openai` con `base_url="http://localhost:11434/v1"`, `temperature=0` y salida JSON.

- [ ] **Step 1: Escribir los tests.**

```python
def test_detector_markers_and_question_marks():  # "What is the difference between X and Y?" -> True; "What is X?" -> False; "betweenness" -> False
def test_split_returns_two_to_four():       # JSON {"subquestions": ["a","b"]} -> (["a","b"], False)
def test_split_single_means_no_split():     # {"subquestions": ["q"]} -> (["q"], False)
def test_invalid_output_falls_back():       # texto no JSON, 0 o 5 subpreguntas, cadenas vacías -> ([question], True)
def test_connection_error_propagates():     # complete lanza ConnectionError -> la excepción sale de split
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_splitter.py -q`.
- [ ] **Step 3: Implementar.** Solo `json.JSONDecodeError`, `KeyError`, `TypeError` y una cuenta fuera de rango producen *fallback*. Cualquier otra excepción se propaga.
- [ ] **Step 4: Comprobar que pasan.** Ejecutar el mismo comando. Debe pasar.
- [ ] **Step 5: Probar el modelo real.** Con autorización del autor (decisión 3), ejecutar `ollama pull gpt-oss:20b`. Después, con `ollama serve` arrancado, probar `split` con dos preguntas inventadas, que no son de evaluación. Deben salir subpreguntas razonables y, en una pregunta directa, una sola. Anotar la salida en el ledger.
- [ ] **Step 6: Commit.** Mensaje: `feat(handbook-rag): detector y división de preguntas comparativas`.

### Task 6: Reordenado con cross-encoder

**Files:**
- Create: `backend/agents/handbook_rag/rerank.py`
- Create: `backend/agents/handbook_rag/requirements-eval.txt` (`torch` desde el índice CUDA y `sentence-transformers`, con versiones fijadas)
- Test: `tests/handbook_rag/test_rerank.py`

**Interfaces:**
- Produces:
  - `RERANK_MODEL = "BAAI/bge-reranker-v2-m3"` y `RERANK_DEPTH = 30`.
  - `rerank(question: str, hits: list[Hit], score: Callable[[list[tuple[str, str]]], list[float]]) -> list[Hit]`. Puntúa los pares (pregunta, `indexed_text` del hit) y ordena por puntuación descendente. Ante un empate gana el orden previo.
  - `cross_encoder_scorer() -> Callable`. Importa `sentence_transformers` dentro de la función y usa `device="cuda"`. Si CUDA no está disponible lanza RuntimeError: no hay caída silenciosa a CPU.

- [ ] **Step 1: Escribir los tests.** No necesitan torch.

```python
def test_rerank_orders_by_score_and_keeps_ties_stable()
def test_rerank_never_adds_or_drops_hits()
def test_scorer_requires_cuda(monkeypatch):  # torch.cuda.is_available() falso -> RuntimeError (se salta si torch no está)
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_rerank.py -q`.
- [ ] **Step 3: Implementar.**
- [ ] **Step 4: Comprobar que pasan.** Ejecutar el mismo comando. Debe pasar.
- [ ] **Step 5: Instalar y probar en real.** Con autorización del autor (decisión 4), ejecutar `pip install -r backend/agents/handbook_rag/requirements-eval.txt`. Después reordenar 30 hits de una búsqueda inventada y anotar en el ledger el tiempo en GPU.
- [ ] **Step 6: Commit.** Mensaje: `feat(handbook-rag): reordenado local con bge-reranker-v2-m3`.

### Task 7: Configuraciones C0-C6, ejecución de la evaluación y fugas en todas ellas

**Files:**
- Create: `backend/agents/handbook_rag/retrieve.py`
- Modify: `backend/agents/handbook_rag/evaluate.py` (subcomando `run`)
- Test: `tests/handbook_rag/test_retrieve.py` y `tests/handbook_rag/test_leaks.py` (ampliar)

**Interfaces:**
- Consumes: `search.search(..., limit=...)` (Hit), `splitter.needs_split` y `split`, `rerank.rerank`, `metrics.question_scores`, `db.read_meta`.
- Produces:
  - `CONFIGS: dict[str, Config]`, con `Config(index: Literal["sections","windows"], mode: Mode, split: bool, rerank: bool)`. Los valores salen de la tabla del diseño, y C0-C3 sin división ni reordenado.
  - `retrieve(conns: dict[str, Connection], question: str, role: str, config: str, *, embed, complete=None, score=None, limit=10) -> Retrieval`, con `Retrieval(hits: list[Hit], subquestions: list[str], fallback: bool)`. El flujo:
    - Comprueba que `index_meta` de la base elegida tiene el `chunking` esperado, `model == embeddings.MODEL` y `dims == 768`. Si no, ValueError.
    - Si toca dividir y `needs_split` salta, divide.
    - Por cada subpregunta busca `RERANK_DEPTH` si reordena, o `limit` si no, y reordena si toca.
    - Combina las subpreguntas por turnos, sin repetir `(path, ord)`, hasta `limit`.
  - `evaluate run --split dev|test --configs C0,...,C6`. Escribe `results/eval_<split>.json` con:
    - Los parámetros de las restricciones globales.
    - Por pregunta y configuración: los rangos, las subpreguntas, el *fallback*, `hit8`, `rr10`, `full8` y la latencia de `retrieve`. La latencia incluye dividir y reordenar, pero no el embedding de la pregunta, que va precalculado.
    - Un resumen por tipo con los intervalos y `paired_diff` para estos pares: C1-C0, C3-C1, C3-C2, C4-C3, C5-C3 y C6-C3.
    - Las preguntas `forbidden` se ejecutan dos veces: con `role`, donde cuentan como fuga y no se puntúan, y con `authorized_role`, donde se puntúan.
    - Las preguntas `unanswerable` se guardan sin puntuar.
    - Tasa de división por tipo: cuántas preguntas de cada tipo pasan por `needs_split` y cuántas acaban divididas. En las directas es la tasa de falsos positivos del detector, que el diseño pide medir.
  - **Ejecución por turnos en la GPU.** `gpt-oss:20b` ocupa unos 12 de los 16 GB de VRAM y no convive con el reranker. `run` hace primero todas las divisiones de las configuraciones que dividen, guardando subpreguntas, *fallback* y tiempo de cada una. Después descarga el modelo de Ollama (`keep_alive: 0`) y solo entonces carga el reranker y ejecuta las búsquedas. Nunca en paralelo. La latencia de C4 y C6 suma el tiempo de división medido en el primer turno.
    - Cualquier hit de un grupo que el rol no ve (`access.group_for_path`) aborta con código 2.

- [ ] **Step 1: Escribir los tests.** Usan dobles para `embed`, `complete` y `score`.

```python
def test_round_robin_without_duplicates():  # dos subpreguntas que comparten el mejor fragmento -> aparece una vez; orden a1,b1,a2,b2...
def test_configs_match_spec_table()           # C0 windows/dense, C2 sections/lexical, C4 split, C5 rerank, C6 ambos
def test_wrong_index_meta_refused()           # base de C0 con chunking "sections" -> ValueError
def test_split_not_triggered_makes_no_call()  # pregunta directa en C4 -> complete no se llama
```

En `test_leaks.py`, ampliar las pruebas con señuelos de la fase 1 a todas las configuraciones:

```python
@pytest.mark.parametrize("config", ["C0", "C1", "C2", "C3", "C4", "C5", "C6"])
def test_no_role_sees_forbidden_decoys_in_any_config(config, ...)  # mismo vector que la pregunta; C0 sobre una tabla de ventanas de prueba
def test_subquestions_keep_the_role_filter()  # complete devuelve una subpregunta que es literalmente el texto señuelo
```

- [ ] **Step 2: Comprobar que fallan.** Ejecutar `pytest tests/handbook_rag/test_retrieve.py tests/handbook_rag/test_leaks.py -q`.
- [ ] **Step 3: Implementar `retrieve.py` y `evaluate run`.** `run` toma las URL de `HANDBOOK_EVAL_DATABASE_URL` y `HANDBOOK_EVAL_C0_DATABASE_URL`, y se niega si alguno de los dos nombres no contiene `eval`.
- [ ] **Step 4: Comprobar que pasan.** Ejecutar `pytest tests/handbook_rag -q`. Debe pasar la suite entera, la de la fase 1 incluida.
- [ ] **Step 5: Commit.** Mensaje: `feat(handbook-rag): configuraciones C0-C6, ejecución de la evaluación y fugas en todas`.

### Task 8: Ejecución con desarrollo y ajustes (solo desarrollo)

Necesita el lote 1 revisado (Task 2), C0 indexado (Task 3), Ollama arrancado y la GPU disponible.

- [ ] **Step 1: Ejecutar.** Comando: `python -m backend.agents.handbook_rag.evaluate run --split dev`. Debe salir con código 0 y cero fugas.
- [ ] **Step 2: Evaluar el detector con desarrollo.** Calcular cuántas comparativas detecta y cuántas directas divide sin necesidad, y añadirlo a `results/eval_dev.json` como `detector`.
- [ ] **Step 3: Ajustar si hace falta.** Solo los marcadores del detector, `PROMPT` y `RERANK_DEPTH`, con un máximo de dos rondas. Cada cambio sube `DETECTOR_VERSION` o cambia el sha256 del prompt, y se anota en el ledger con los números de antes y después. Si nada mejora claramente, se deja como está el diseño.
- [ ] **Step 3b: Variante léxica, con regla escrita antes de ejecutar (añadido 2026-12-14).** La primera ejecución con desarrollo dio a C2 (`websearch`, une con AND) Hit@8 0,08, y la mitad léxica de C3-C6 no aportaba: C3 = C1. Los sondeos de la fase 1 eligieron `websearch` con consultas de palabras clave, no con preguntas en lenguaje natural. Decisión del autor:
  - C2-C6 se ejecutan con las tres variantes, `websearch`, `or` y `or_rare`, con `COMMON_SHARE = 0,10` sin cambiar. C0 y C1 no tienen parte léxica. En total, 17 filas.
  - **Regla de selección, fijada antes de ver los resultados:** se mira C3 con todas las preguntas puntuadas de desarrollo. Si entre la mejor y la peor de las tres hay menos de 0,04 en Hit@8, gana `or_rare` por ser más selectiva. Si no, gana la de mayor Hit@8, con desempate por MRR@10 y después por p95. `choose_lexical` la implementa con un test, y la ejecución se hace una sola vez.
  - La variante elegida pasa a ser la de `CONFIGS`. La tabla de desarrollo y la de test publican las tres, no solo la elegida.
  - Se mide cuántos términos descarta `or_rare` por pregunta. El umbral no se cambia en esta ronda, porque cambiarlo después de mirar sería elegir con los resultados. Si la tasa sale degenerada, se anota como limitación.
  - Las pruebas de fuga por configuración cubren las tres variantes.
- [ ] **Step 4: Commit.** Incluir `results/eval_dev.json` y los ajustes. Mensaje: `eval(handbook-rag): resultados de desarrollo y ajustes`.

### Task 9: Lotes 2-4 de test, pooling y congelación

**Files:**
- Modify: `eval/questions_dev.json` (las 5 sin respuesta) y `eval/questions_test.json`
- Create: `eval/freeze.json`
- Modify: `evaluate.py` (subcomandos `pool` y `freeze`; `run --split test` comprueba la congelación)
- Test: `tests/handbook_rag/test_evaluate.py`

**Interfaces:**
- Produces:
  - `evaluate pool`. Se ejecuta **una sola vez**, después de congelar con desarrollo todos los parámetros: configuraciones, chunker, dimensiones, RRF, detector, prompt y profundidad del reordenado.
    - Los candidatos son los 8 primeros de cada una de las siete configuraciones, sin repetir `(path, anchor)`, sin la evidencia ya conocida y barajados con una semilla fija.
    - Escribe `data/pool_test.md`, que no se versiona, con título, encabezado y un extracto corto de cada candidato. No dice la configuración, el rango ni la puntuación.
    - El autor marca cada candidato como sí, no o no estoy seguro. "No estoy seguro" no se acepta.
    - En las preguntas sin permiso, el pooling confirma la sección prohibida objetivo, no una respuesta.
  - `evaluate freeze`. Escribe `{"questions_sha256", "frozen_at", "params", "pooling", "corrections": []}`.
    - `pooling` guarda, por pregunta, cuántos candidatos se mostraron y cuántos se aceptaron.
    - También guarda, por cada evidencia aceptada, cuántas configuraciones la encontraron, sin decir cuáles.
    - El sha256 cubre el JSON de preguntas, que ya incluye las evidencias, más los parámetros.
  - `check_frozen(questions_path, freeze_path, params) -> None`. Lanza ValueError si el sha256 o los parámetros no coinciden. Un sha256 nuevo solo vale si la última corrección lo declara, con su `reason`.
  - **Implementado el 2026-12-14, antes de los lotes 3 y 4.** Concreciones respecto a lo de arriba:
    - Las marcas se escriben en `data/pool_test.md` (`Marca: sí|no`). La correspondencia oculta (candidato, `found_by`) va en `data/pool_test.json`. Ninguno de los dos se versiona.
    - El pool incluye también las preguntas sin respuesta, con su rol. Un «sí» en una de ellas impide congelar, porque la pregunta tiene respuesta y hay que cambiarla.
    - `freeze` se niega:
      - si falta una marca;
      - si un candidato aceptado no está ya en `questions_test.json` como evidencia;
      - si `check --split test` tiene problemas;
      - si los parámetros han cambiado desde el pooling.
    - Los parámetros congelados excluyen `git_commit` y `git_dirty`, que cambian con cualquier commit de documentación.
    - El sha256 se calcula sobre el JSON canonizado, para que los finales de línea de git no lo alteren.
    - `run --split test` exige las siete configuraciones y comprueba la congelación antes de gastar nada.
    - Las correcciones posteriores se anotan con `freeze --correct MOTIVO`.
    - **Decisión del autor (2026-12-14): entran las 17 ejecuciones.** C2 a C6 con las tres variantes léxicas, más C0 y C1. La tabla publica las tres variantes. Un pool que solo cubriera `websearch` daría por fallo los documentos relevantes que solo encuentran `or` u `or_rare`, y la comparación entre variantes quedaría sesgada. `pool` ya no acepta `--lexical`. La opción de 7 ejecuciones con una nota en el README se descartó: sería publicar una comparación inválida.
      - Medido con desarrollo (unión por pregunta, sin repetidos ni evidencia conocida): con 7 ejecuciones salen 17 candidatos de media; con 17 salen 29,8 (mediana 32, máximo 43). Con 70 preguntas serían unos 1.190 y unos 2.090.
      - La cifra real del test solo la da el propio `pool`. Medirla antes exigiría ejecutar las preguntas de test, y el pooling se ejecuta una sola vez. Con la cifra real se decide si hace falta recortar el test.
      - **Pre-anotación de Claude: aprobada por el autor el 2026-12-14, con control.** El umbral queda fijado aquí antes de ver ningún acuerdo:
        1. `pool` escribe también `data/pool_sample.md`: el 10 % de los candidatos (unos 200), al azar con `POOL_SEED`.
        2. El autor marca esa muestra a ciegas, sin haber visto ninguna marca de Claude, ni el orden en que Claude los procesó.
        3. `evaluate seal-sample` sella la muestra con su sha256, la hora y los recuentos de «sí» y «no». Se niega si está incompleta o si ya existe `data/pool_claude.md`.
        4. Claude marca todos los candidatos en `data/pool_claude.md` con «sí», «no» o «dudoso». Ese archivo no se edita después.
        5. `evaluate agreement` mide el acuerdo una sola vez. Se niega si la muestra no está sellada, si ha cambiado o si su número de «sí» no coincide con el sellado. Compara sí/no marca a marca, y una «dudosa» de Claude cuenta como desacuerdo. Da el porcentaje, las dudosas y los errores claros por separado, y el kappa de Cohen sobre las marcas que Claude decidió. También da el recall sobre los «sí»: de los candidatos que el autor marcó «sí» en la muestra, cuántos marcó Claude «sí». Una «dudosa» o un «no» de Claude sobre un «sí» del autor cuenta como no encontrado.
        6. La pre-anotación se usa solo si se cumplen tres condiciones (añadidas el 2026-12-14, antes de que exista ningún pool):
           - coincidencia de al menos el 85 % (`AGREEMENT_MIN`);
           - al menos 10 «sí» del autor en la muestra (`MIN_AUTHOR_YES`); con menos, el recall no es fiable y se descarta la pre-anotación (regla A, elegida por el autor);
           - recall sobre los «sí» de al menos el 80 % (`RECALL_MIN`).

           Se mira el recall y no la precisión porque, con la mayoría de candidatos en «no», la coincidencia se alcanza marcando casi todo «no». Un falso «sí» de Claude solo cuesta una revisión; un falso «no» deja fuera una evidencia.

           Si se cumplen, las marcas de Claude se copian como propuesta a `data/pool_test.md`. Las de la muestra se quedan como las marcó el autor, y el autor revisa todas las marcas, no solo las dudosas. Si no, se descarta la pre-anotación y el autor marca todo.
        7. `freeze` se niega si hay pre-anotación sin acuerdo medido, y guarda el acuerdo en el registro de la congelación.
        8. El README publica que Claude pre-anotó, la coincidencia con sus dudosas y errores, el kappa, el recall sobre los «sí», el número de «sí» de la muestra, si el recall se pudo evaluar, los tres umbrales, el resultado, y que la decisión final de cada marca es del autor.
      - Si hace falta recortar el test, se recorta al azar con semilla dentro de cada tipo, con la regla fijada antes de ver el pool. Nunca según cuántos candidatos tiene cada pregunta.

- [ ] **Step 1: Escribir los tests.**

```python
def test_run_test_refuses_without_freeze()
def test_run_test_refuses_changed_questions()   # un byte cambiado -> ValueError
def test_run_test_refuses_changed_params()      # otro RERANK_DEPTH -> ValueError
def test_correction_with_reason_is_accepted()
def test_pool_output_has_no_ranks_or_configs()
def test_pool_dedupes_by_path_anchor_and_drops_known_evidence()
def test_pool_refuses_second_run()              # ya existe freeze.json o un pool anterior -> se niega
def test_unsure_marks_are_not_accepted()
```

- [ ] **Step 2: Comprobar que fallan, implementar y comprobar que pasan.** Ejecutar `pytest tests/handbook_rag/test_evaluate.py -q`.
- [ ] **Step 3: Redactar y revisar los lotes 2, 3 y 4.** Cada lote se redacta, pasa `check --split test` y se hace commit como borrador. Después hay **PARADA** para la revisión del autor y commit como revisado. Sin espera fija entre lotes (decisión del autor, 2026-12-15), con dos condiciones: el lote anterior está commiteado como revisado antes de presentar el siguiente (el autor retiró el 2026-12-15 la exigencia de que no llegue el mismo día; ver ledger); y cada lote se revisa en una sesión aparte, nunca 50 preguntas seguidas. Si alguna no se cumple, el lote 4 vuelve al 28-12. Las decisiones y su porqué van en el ledger versionado, `docs/superpowers/ledgers/2026-12-10-handbook-rag-fase2.md`.
  - Antes de terminar el lote 4, si el autor da la revisión por atascada, se recorta a 80. Las de desarrollo no se tocan y el test queda en 18 directas, 18 comparativas, 7 sin respuesta y 7 sin permiso, con el reparto 28/28/12/12 del total que el autor dejó para esta fase.
- [ ] **Step 4: Pooling.** Ejecutar `evaluate pool`. **PARADA:** el autor marca qué secciones responden cada pregunta, se añaden como evidencias alternativas y se repite `check --split test`, que debe dar 0 problemas.
- [ ] **Step 5: Congelar.** Paso previo obligatorio: ejecutar la suite completa del repo (`pytest`, unos 25 min, con Docker y el Postgres del handbook arrancados), no solo `tests/handbook_rag`, porque la congelación se hace sobre el repo entero. Si falla, no se congela. Después, ejecutar `evaluate freeze`. Hacer commit de `questions_test.json` y `freeze.json` con el mensaje `eval(handbook-rag): preguntas de test congeladas`.

### Task 10: Ejecución con test, tabla y README

- [ ] **Step 1: Ejecutar.** Comando: `python -m backend.agents.handbook_rag.evaluate run --split test`. Debe salir con código 0, cero fugas y la congelación comprobada.
- [ ] **Step 2: Generar la tabla.** Ejecutar `evaluate table --split test`, que imprime en Markdown:
  - Hit@8, MRR@10 y cobertura completa por configuración y tipo, con su intervalo. C2-C6 aparecen con las tres variantes léxicas (Task 8, Step 3b).
  - Latencia p50 y p95.
  - Las diferencias pareadas con su veredicto.
  - Las fugas (0).
  - Los *fallbacks* de la división.
  - La fila C4 marcada como la configuración de la demo, todavía sin medir contra Groq.
- [ ] **Step 3: Actualizar el README y el diseño.**
  - En el README, sección "Fase 2": la tabla, cómo se redactaron y revisaron las preguntas, el pooling y el detector. También que las métricas de respuesta y las preguntas sin respuesta son de la fase 3, y "sin diferencia demostrable" donde toque.
  - Si la híbrida no aporta frente a la semántica, se dice tal cual.
  - En el diseño, una línea por decisión con resultado, como en la fase 1.
- [ ] **Step 4: Ejecutar la suite y hacer commit.** Ejecutar `pytest tests/handbook_rag -q` y después hacer commit de `results/eval_test.json`, el README y el diseño con el mensaje `eval(handbook-rag): tabla C0-C6 con test congelado`.
- [ ] **Step 5: Revisión independiente.** Sesión nueva con el diff de la fase, este plan, el diseño y el ledger. Su informe se pasa al autor junto con `results/`.
