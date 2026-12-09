# Handbook RAG, fase 1: índice y búsqueda en local — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Indexar el manual de GitLab en un Postgres local y buscar en él por significado, por palabras o de forma híbrida, sin que un rol reciba nunca un fragmento que no puede ver.

**Architecture:** Un script descarga el commit fijado, otro corta los `.md` por secciones, calcula los embeddings y carga todo en una transacción. Una sola función de búsqueda, con rol obligatorio, aplica el filtro de acceso en el `WHERE` de las dos consultas y las combina con RRF en Python. Un script de medición produce los números con los que se decide el tamaño del vector, HNSW y la variante de búsqueda por palabras.

**Tech Stack:** Python 3.12, PostgreSQL 16 + pgvector (Docker), psycopg 3, OpenAI `text-embedding-3-small`, markdown-it-py, PyYAML, pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-handbook-rag-design.md`

## Global Constraints

- Código en `backend/agents/handbook_rag/`, tests en `tests/handbook_rag/`. No se monta en `backend/main.py`. Sin ORM, LangChain ni LlamaIndex.
- Corpus: `https://gitlab.com/gitlab-com/content-sites/handbook.git`, commit `dc714adfd5f8060ec9c70b10bb0dfb75e65464ce`. Nunca se commitea: vive en `backend/agents/handbook_rag/data/`, ignorado por git.
- Fragmentos: corte por encabezados de nivel 1 a 4, máximo 350 palabras, sin cruzar secciones.
- Embeddings: `text-embedding-3-small`, 768 dimensiones, `halfvec(768)`. Si la extrapolación supera 700 MB, 512.
- RRF con k = 60 sobre los 50 primeros de cada lista.
- `ts_rank_cd` no se llama BM25 en código, comentarios ni documentación.
- Los tests no llaman a OpenAI ni a la red. Cualquier ejecución con coste avisa antes y tiene tope.
- Todo archivo se lee y escribe en UTF-8 y las rutas se guardan con `/` (se desarrolla en Windows).
- Commits sin líneas de atribución. No se hace push sin que el autor lo pida.

## Fuera de esta fase

División de la pregunta, reordenado, línea base C0 y evaluación con las 100 preguntas (fase 2); respuestas, caché e interfaz (fase 3); `sync` incremental (fase 4); Neon, Render y Groq (fase 5). Las pruebas de fuga de las subpreguntas y de la caché llegan con esas piezas: aquí todavía no existen.

## Review Focus

1. Documentos prohibidos que copan los primeros puestos: el rol debe recibir igualmente los permitidos que haya detrás (Task 5).
2. Pregunta vacía, solo con *stopwords* ("what is the") o con comillas y barras: sin error de SQL; la búsqueda por palabras devuelve lista vacía si no queda ningún término (Task 5).
3. Un `#` dentro de un bloque de código no es un encabezado y no debe partir la sección ni inventar un ancla (Task 2).
4. Un párrafo, una fila o una línea enorme sin espacios: se corta, no llega a la API un texto que esta rechace (Task 2).
5. El indexado se corta a la mitad (red, saldo, Ctrl+C): el índice anterior sigue intacto y lo ya pagado no se vuelve a pagar (Tasks 3 y 4).

## File Structure

| Archivo | Responsabilidad |
|---|---|
| `docker-compose.handbook.yml` | Postgres con pgvector en el puerto 5437 |
| `backend/agents/handbook_rag/requirements.txt` | Dependencias propias |
| `backend/agents/handbook_rag/access.yml` | Carpetas → grupo, rol → grupos |
| `backend/agents/handbook_rag/access.py` | Lee `access.yml`; falla cerrado |
| `backend/agents/handbook_rag/chunker.py` | `.md` → fragmentos, anclas y URL. Sin E/S |
| `backend/agents/handbook_rag/db.py` | Conexión, esquema y carga |
| `backend/agents/handbook_rag/embeddings.py` | OpenAI, caché en SQLite y tope de gasto |
| `backend/agents/handbook_rag/download.py` | Descarga del commit fijado |
| `backend/agents/handbook_rag/index.py` | Comando que une las piezas |
| `backend/agents/handbook_rag/search.py` | La única función de búsqueda |
| `backend/agents/handbook_rag/measure.py` | Espacio, latencia, precisión y enlaces |
| `backend/agents/handbook_rag/probes.json` | 20 preguntas de sondeo, ajenas a la evaluación |
| `backend/agents/handbook_rag/results/` | JSON con las mediciones |

---

### Task 1: Permisos

**Files:**
- Create: `backend/agents/handbook_rag/__init__.py`, `access.yml`, `access.py`, `requirements.txt`
- Test: `tests/handbook_rag/__init__.py`, `tests/handbook_rag/test_access.py`

**Interfaces:**
- Produces: `class UnknownRole(ValueError)`; `groups_for_role(role: str) -> list[str]`; `group_for_path(path: str) -> str | None`, con `path` relativo a `content/`; `ROLES: dict[str, list[str]]`; `FOLDERS: dict[str, str]`.

- [ ] **Step 1: Escribir los tests que fallan**

```python
import pytest
from backend.agents.handbook_rag.access import ROLES, UnknownRole, group_for_path, groups_for_role

@pytest.mark.parametrize("role,groups", [
    ("employee", {"general"}),
    ("engineer", {"general", "engineering"}),
    ("people_manager", {"general", "people"}),
    ("finance_legal", {"general", "finance-legal"}),
    ("security", {"general", "engineering", "security"}),
])
def test_role_groups(role, groups):
    assert set(groups_for_role(role)) == groups

def test_there_are_only_five_roles():
    assert len(ROLES) == 5

@pytest.mark.parametrize("role", ["admin", "", "Engineer", None])
def test_unknown_role_raises(role):
    with pytest.raises(UnknownRole):
        groups_for_role(role)

@pytest.mark.parametrize("path,group", [
    ("handbook/engineering/infrastructure/_index.md", "engineering"),
    ("handbook/security/_index.md", "security"),
    ("handbook/finance/a.md", "finance-legal"),
    ("handbook/legal/a.md", "finance-legal"),
    ("handbook/people-group/a.md", "people"),
    ("handbook/total-rewards/a.md", "people"),
    ("handbook/hiring/a.md", "people"),
    ("handbook/people-policies/a.md", "general"),
    ("handbook/_index.md", "general"),
    ("job-description-library/sales/a.md", "general"),
])
def test_path_group(path, group):
    assert group_for_path(path) == group

@pytest.mark.parametrize("path", ["handbook/new-folder/a.md", "other/a.md", "handbook/engineering-x/a.md"])
def test_unassigned_path_has_no_group(path):
    assert group_for_path(path) is None
```

- [ ] **Step 2: Comprobar que fallan.** `pytest tests/handbook_rag/test_access.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Crear `access.yml` y `access.py`**

`roles:` contiene las cinco entradas del test. `folders:` asigna los grupos restringidos del test y pone en `general`, una a una: `job-description-library`, `handbook/_index.md` y, dentro de `handbook/`, `about, acquisitions, alliances, board-meetings, business-technology, ceo, communication, company, customer-experience, eba, enterprise-data, entity, eta, it, job-description-library, labor-and-employment-notices, leadership, marketing, people-policies, product, product-development, resellers, sales, solutions-architects, support, tools-and-tips, upstream-studios`. Sin comodines ni valor por defecto. `group_for_path` busca los dos primeros segmentos de la ruta y después el primero, siempre por igualdad exacta.

`requirements.txt`: `psycopg[binary]==3.3.3`, `openai==1.58.1` y `pyyaml==6.0.1` (los mismos pins que la raíz en los dos últimos), `markdown-it-py==4.0.0`, `python-dotenv==1.0.1`.

- [ ] **Step 4: Comprobar que pasan.** El mismo comando → todos PASS.
- [ ] **Step 5: Commit.** `feat(handbook-rag): roles y grupos de acceso por carpeta`

---

### Task 2: Cortar el manual en fragmentos

**Files:**
- Create: `backend/agents/handbook_rag/chunker.py`
- Test: `tests/handbook_rag/test_chunker.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) Chunk(path: str, ord: int, title: str, heading_path: str, anchor: str, body: str)`, con las propiedades `indexed_text -> str` (título, ruta de encabezados y cuerpo, separados por saltos de línea) y `content_hash -> str` (sha256 de `indexed_text`).
  - `chunk_markdown(path: str, text: str) -> list[Chunk]`; lista vacía si la página tiene `draft: true`.
  - `lost_shortcodes(text: str) -> Counter[str]`: shortcodes de apertura sin cierre, por nombre.
  - `page_url(path: str, anchor: str = "") -> str`
  - `MAX_WORDS = 350`, `MAX_CHARS = 6000`, `CHUNKER_VERSION = 1`

- [ ] **Step 1: Escribir los tests que fallan**

```python
from backend.agents.handbook_rag.chunker import MAX_CHARS, MAX_WORDS, chunk_markdown, lost_shortcodes, page_url

FM = "---\ntitle: Support\n---\n"

def chunks(body):
    return chunk_markdown("handbook/support/_index.md", FM + body)

def test_sections_do_not_mix_and_keep_heading_path():
    a, b = chunks("## Alpha\n\none\n\n### Beta\n\ntwo\n")
    assert (a.heading_path, a.anchor, a.body.strip()) == ("Alpha", "alpha", "one")
    assert (b.heading_path, b.anchor, b.body.strip()) == ("Alpha > Beta", "beta", "two")
    assert b.indexed_text.startswith("Support\nAlpha > Beta\n")

def test_anchors_match_the_published_site():
    # comprobados en handbook.gitlab.com el 2026-12-07
    c = chunks("## What does the Support Team do?\n\nx\n\n"
               "## How our team helps fellow team members at all levels -- Helping Hierarchy\n\nx\n")
    assert [x.anchor for x in c] == [
        "what-does-the-support-team-do",
        "how-our-team-helps-fellow-team-members-at-all-levels--helping-hierarchy",
    ]

def test_explicit_and_repeated_anchors():
    c = chunks("## Edit it {#my-id}\n\nx\n\n## Scope\n\nx\n\n## Scope\n\nx\n")
    assert [x.anchor for x in c] == ["my-id", "scope", "scope-1"]
    assert c[0].heading_path == "Edit it"

def test_hash_inside_code_is_not_a_heading():
    c = chunks("## Run\n\n```bash\n# not a heading\nls\n```\n")
    assert len(c) == 1 and "# not a heading" in c[0].body

def test_level_five_stays_in_its_section():
    c = chunks("#### Four\n\na\n\n##### Five\n\nb\n")
    assert len(c) == 1 and "Five" in c[0].body

def test_text_before_first_heading_and_empty_sections():
    c = chunks("intro\n\n## Empty\n\n## Full\n\nx\n")
    assert [(x.heading_path, x.anchor) for x in c] == [("", ""), ("Full", "full")]

def test_long_section_is_split_without_losing_words():
    body = "\n\n".join(" ".join(f"w{i}_{j}" for j in range(100)) for i in range(10))
    c = chunks("## Long\n\n" + body)
    assert len(c) > 1 and {x.anchor for x in c} == {"long"}
    assert all(len(x.body.split()) <= MAX_WORDS for x in c)
    assert " ".join(x.body for x in c).split() == body.split()
    assert [x.ord for x in c] == list(range(len(c)))

def test_long_table_repeats_header():
    rows = "\n".join(f"| name{i} | " + "word " * 20 + "|" for i in range(60))
    c = chunks("## T\n\n| Name | Text |\n|---|---|\n" + rows)
    assert len(c) > 1
    assert all(x.body.lstrip().startswith("| Name | Text |\n|---|---|") for x in c)

def test_giant_unbroken_line_is_cut():
    c = chunks("## G\n\n" + "a" * 50_000)
    assert all(len(x.body) <= MAX_CHARS for x in c)
    assert sum(x.body.count("a") for x in c) == 50_000

def test_shortcodes_keep_inner_text():
    text = '## S\n\n{{% alert title="Note" %}}\nkeep me\n{{% /alert %}}\n\n{{< member-by-name "X" >}}\n'
    assert "keep me" in chunks(text)[0].body and "{{" not in chunks(text)[0].body
    assert lost_shortcodes(text) == {"member-by-name": 1}

def test_html_comments_and_drafts_are_dropped():
    assert "hidden" not in chunks("## A\n\nx <!-- hidden -->\n")[0].body
    assert chunk_markdown("handbook/a.md", "---\ntitle: A\ndraft: true\n---\n## A\n\nx\n") == []

def test_page_url():
    assert page_url("handbook/support/_index.md", "a") == "https://handbook.gitlab.com/handbook/support/#a"
    assert page_url("handbook/finance/billing-ops-GPO/x.md") == "https://handbook.gitlab.com/handbook/finance/billing-ops-gpo/x/"
```

- [ ] **Step 2: Comprobar que fallan.** `pytest tests/handbook_rag/test_chunker.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Implementar `chunker.py`**

Los límites de sección y de bloque salen de los tokens de nivel 0 de markdown-it-py (preset `commonmark` con `table` activado) y su `.map` de líneas, no de expresiones regulares sobre `#`. El cuerpo es el Markdown original de esas líneas. Ancla: se quita el formato en línea, `--` pasa a `–`, minúsculas, se eliminan los caracteres que no sean letras, números, `_`, `-` o espacio, y cada espacio pasa a `-` sin unir repetidos. El contador de anclas repetidas incluye los niveles 5 y 6. Un bloque que cabe no se parte; si no cabe, las tablas se parten por filas, los bloques de código por líneas y los párrafos por palabras. En todos se aplica `MAX_CHARS` al final. Si el front matter no se puede leer, el título es el nombre del archivo.

- [ ] **Step 4: Comprobar que pasan.**
- [ ] **Step 5: Commit.** `feat(handbook-rag): fragmentos por sección con anclas de Hugo`

---

### Task 3: Base de datos y CI

**Files:**
- Create: `docker-compose.handbook.yml`, `backend/agents/handbook_rag/db.py`, `tests/handbook_rag/conftest.py`
- Modify: `.github/workflows/ci.yml`
- Test: `tests/handbook_rag/test_db.py`

**Interfaces:**
- Consumes: `Chunk`, `group_for_path`.
- Produces:
  - `connect(url: str | None = None) -> psycopg.Connection`; sin `url`, lee `HANDBOOK_DATABASE_URL` y da error si falta.
  - `create_schema(conn, dims: int = 768) -> None`; si la tabla existe con otra dimensión, da error.
  - `replace_index(conn, chunks: list[Chunk], vectors: list[list[float]], meta: dict) -> None`; recrea la tabla con la dimensión de `meta["dims"]`.
  - `read_meta(conn) -> dict`
  - `vector_literal(v: list[float]) -> str`, con el formato `[0.1,0.2]`, que en SQL se convierte con `::halfvec`.
  - Fixture `conn`: esquema limpio por test.

- [ ] **Step 1: Crear el contenedor.** Servicio `db`, imagen `pgvector/pgvector:pg16`, `127.0.0.1:5437:5432`, usuario y contraseña `handbook`, base `handbook_dev`, volumen propio. La base `handbook_test` se crea una vez con `docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_test`.
- [ ] **Step 2: Escribir la fixture.** `conn` usa `HANDBOOK_TEST_DATABASE_URL` o, por defecto, `postgresql://handbook:handbook@localhost:5437/handbook_test`. Se niega a seguir si el nombre de la base no termina en `_test`. Sin conexión, `pytest.skip` en local y `pytest.fail` si existe la variable `CI`: en CI las pruebas de fuga no se pueden saltar.
- [ ] **Step 3: Escribir los tests que fallan**
  - `test_replace_index_stores_group_from_path`: tres fragmentos (`handbook/security/…`, `handbook/support/…`, `handbook/unknown/…`) quedan con `access_group` igual a `security`, `general` y `NULL`.
  - `test_replace_index_is_atomic`: con un índice cargado, una carga con un vector de dimensión incorrecta lanza una excepción y deja intactos los fragmentos y `read_meta`.
  - `test_replace_index_rejects_length_mismatch`: distinto número de fragmentos y vectores → `ValueError`.
  - `test_replace_index_can_change_dims`: de 768 a 512 funciona y `read_meta(conn)["dims"] == 512`.
  - `test_meta_roundtrip`: `read_meta` devuelve el mismo diccionario que se guardó.
- [ ] **Step 4: Comprobar que fallan.** `docker compose -f docker-compose.handbook.yml up -d` y `pytest tests/handbook_rag/test_db.py` → `ModuleNotFoundError`.
- [ ] **Step 5: Implementar `db.py` con este esquema**

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE chunks (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  path text NOT NULL, ord int NOT NULL,
  title text NOT NULL, heading_path text NOT NULL, anchor text NOT NULL, body text NOT NULL,
  content_hash text NOT NULL,
  access_group text,                          -- NULL: no lo ve ningún rol
  embedding halfvec(768) NOT NULL,            -- o la dimensión elegida
  tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', title), 'A') ||
    setweight(to_tsvector('english', heading_path), 'B') ||
    setweight(to_tsvector('english', body), 'D')) STORED,
  UNIQUE (path, ord)
);
ALTER TABLE chunks ALTER COLUMN embedding SET STORAGE PLAIN;  -- evita leer TOAST en cada vector
CREATE INDEX chunks_tsv ON chunks USING gin (tsv);
CREATE TABLE lexeme_df (lexeme text PRIMARY KEY, ndoc int NOT NULL);
CREATE TABLE index_meta (only_row bool PRIMARY KEY DEFAULT true CHECK (only_row), data jsonb NOT NULL);
```

`replace_index` hace todo en una transacción: recrea las tablas, carga con `COPY`, rellena `lexeme_df` con `ts_stat('SELECT tsv FROM chunks')` y guarda `index_meta`. Después ejecuta `ANALYZE`.

- [ ] **Step 6: Añadir Postgres a la CI.** En el job `tests`: servicio `pgvector/pgvector:pg16` con *health check*, base `handbook_test`, `HANDBOOK_TEST_DATABASE_URL` en `env` y `-r backend/agents/handbook_rag/requirements.txt` en el `pip install`.
- [ ] **Step 7: Comprobar que pasan.** Sin ningún `skipped`.
- [ ] **Step 8: Commit.** `feat(handbook-rag): esquema de Postgres y base de pruebas en CI`

---

### Task 4: Descarga, embeddings e indexado

**Files:**
- Create: `backend/agents/handbook_rag/download.py`, `embeddings.py`, `index.py`
- Modify: `.gitignore` (añadir `backend/agents/handbook_rag/data/`)
- Test: `tests/handbook_rag/test_embeddings.py`, `tests/handbook_rag/test_index.py`

**Interfaces:**
- Consumes: `chunk_markdown`, `lost_shortcodes`, `replace_index`, `group_for_path`.
- Produces:
  - `download(dest: Path, commit: str = PINNED_COMMIT) -> Path`; devuelve la carpeta `content/`.
  - `class BudgetExceeded(RuntimeError)`
  - `Embedder(client, cache_path: Path, dims: int = 768, max_usd: float = 1.0)`, con `embed(texts: list[str]) -> list[list[float]]` y `spent_usd: float`.
  - `load_chunks(content_dir: Path) -> tuple[list[Chunk], Report]`, con `Report(files: int, unassigned: list[str], lost: Counter[str])`.
  - `sample_chunks(chunks: list[Chunk], n: int) -> list[Chunk]`
  - CLI: `python -m backend.agents.handbook_rag.index [--sample 5000] [--dims 768] [--max-usd 1.0] [--yes]`

- [ ] **Step 1: Escribir los tests que fallan** (cliente falso que cuenta llamadas y devuelve `usage.total_tokens`)
  - `test_cache_avoids_paying_twice`: un segundo `Embedder` con la misma caché no llama al cliente y devuelve los mismos vectores, en el orden de entrada.
  - `test_cache_key_includes_dims`: los mismos textos a 512 sí llaman al cliente.
  - `test_failure_keeps_paid_batches`: 250 textos y fallo en el tercer lote; al repetir solo se piden los 50 que faltaban.
  - `test_budget_stops_before_next_batch`: con un gasto que alcanza el tope en el primer lote, lanza `BudgetExceeded`, no hace la segunda llamada y conserva el primer lote.
  - `test_load_chunks_reports_unassigned_folder`: una carpeta temporal con `handbook/support/a.md` y `handbook/nueva/b.md` da `unassigned == ["handbook/nueva/b.md"]` y las rutas con `/`.
  - `test_load_chunks_skips_symlinks`: un `.md` que es enlace simbólico no se lee (se salta en Windows si no se puede crear).
  - `test_sample_is_spread_and_stable`: dos llamadas dan la misma muestra y contiene fragmentos de todas las carpetas en una lista de 10 carpetas con 100 fragmentos y `n=200`.
- [ ] **Step 2: Comprobar que fallan.** `pytest tests/handbook_rag/test_embeddings.py tests/handbook_rag/test_index.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Implementar**
  - `download`: `git init`, `git fetch --depth 1 --filter=blob:limit=1m` del commit exacto y `checkout` solo de `content/`, con `core.longpaths=true` y `core.symlinks=false`. Si el commit ya está descargado, no hace nada.
  - `Embedder`: lotes de 100 y caché en SQLite con clave (modelo, dimensiones, sha256 del texto), guardada después de cada lote. El gasto se calcula con `usage` a 0,02 $ por millón de tokens y se comprueba antes de cada llamada. Reintentos: los del cliente de OpenAI.
  - `sample_chunks`: los `n` de menor `content_hash`. Es una muestra repartida y reproducible, no las primeras carpetas.
  - CLI: imprime archivos, fragmentos, carpetas sin asignar, shortcodes perdidos y coste estimado (caracteres / 4). Pide confirmación salvo con `--yes`. Calcula todos los embeddings antes de abrir la transacción. `index_meta` guarda `commit`, `model`, `dims`, `chunker_version`, `max_words`, `permissions_sha256`, `chunks`, `total_chunks`, `sample` e `indexed_at` en ISO 8601 UTC.
- [ ] **Step 4: Comprobar que pasan.** El mismo comando → PASS.
- [ ] **Step 5: Commit.** `feat(handbook-rag): descarga, embeddings con tope de gasto e indexado`

---

### Task 5: Búsqueda y pruebas de fuga

**Files:**
- Create: `backend/agents/handbook_rag/search.py`
- Test: `tests/handbook_rag/test_search.py`, `tests/handbook_rag/test_leaks.py`

**Interfaces:**
- Consumes: `groups_for_role`, `vector_literal`, `page_url`.
- Produces:
  - `@dataclass(frozen=True) Hit(id: int, path: str, title: str, heading_path: str, anchor: str, body: str, url: str, dense_rank: int | None, lexical_rank: int | None, score: float)`
  - `search(conn, question: str, role: str, *, embed: Callable[[list[str]], list[list[float]]], mode: Literal["dense", "lexical", "hybrid"] = "hybrid", lexical: Literal["or", "websearch", "or_rare"] = "or", limit: int = 8) -> list[Hit]`
  - `rrf(rankings: list[list[int]], k: int = 60) -> list[tuple[int, float]]`

- [ ] **Step 1: Escribir los tests de búsqueda que fallan**
  - `test_rrf`: `rrf([[1, 2], [2, 3]])` da el orden `2, 1, 3` y la puntuación de 2 es `1/62 + 1/61`.
  - `test_lexical_or_finds_partial_match`: una pregunta de cinco palabras con solo dos en el documento lo encuentra con `or` y no con `websearch`.
  - `test_or_rare_drops_common_terms`: con 20 documentos que contienen `team` y uno que contiene `zylophone`, la pregunta `team zylophone` devuelve solo el segundo. Si todos los términos son comunes, se usan todos.
  - `test_odd_questions_do_not_fail`: `""`, `"what is the"`, `"O'Brien \\ 'x' & | ! <->"` y `"a:*"` no lanzan error con ninguna variante; las dos primeras dan lista vacía en modo `lexical`.
  - `test_ranks_are_reported`: en `hybrid`, un documento que solo aparece en una lista tiene `None` en la otra.
- [ ] **Step 2: Escribir las pruebas de fuga que fallan**

Cinco documentos señuelo, uno por grupo, más uno en `handbook/unassigned/`. Cada uno contiene la palabra común `decoyword` y una única (`SECRET-<grupo>`). Todos tienen **el mismo vector que la pregunta**: sin filtro, saldrían los primeros.

```python
VARIANTS = [("dense", "or"), *[(m, l) for m in ("lexical", "hybrid") for l in ("or", "websearch", "or_rare")]]

@pytest.mark.parametrize("mode,lexical", VARIANTS)
@pytest.mark.parametrize("role", ROLES)
def test_role_sees_exactly_its_groups(decoys, role, mode, lexical):
    hits = search(decoys, "decoyword", role, embed=same_vector, mode=mode, lexical=lexical, limit=50)
    seen = {g for g in [*ALL_GROUPS, "unassigned"] if any(f"SECRET-{g}" in h.body for h in hits)}
    assert seen == set(ROLES[role])   # igualdad: también prueba que lo permitido sí sale
```

  - `test_forbidden_crowd_does_not_hide_allowed`: 60 documentos de `security` con el vector idéntico a la pregunta y más repeticiones del término, y uno de `general` algo peor. Con `employee`, los tres modos devuelven el de `general`, con posición 1. Comprueba que se filtra antes del límite y que las posiciones no tienen huecos.
  - `test_unknown_role_fails_before_querying`: `search(None, "x", "admin", embed=falla_si_se_llama)` lanza `UnknownRole`.
  - `test_role_is_required`: `search(conn, "x", embed=...)` lanza `TypeError`.
- [ ] **Step 3: Comprobar que fallan.** `pytest tests/handbook_rag/test_search.py tests/handbook_rag/test_leaks.py` → `ModuleNotFoundError`.
- [ ] **Step 4: Implementar `search.py`**
  - Primera línea: `groups = groups_for_role(role)`. Las dos consultas llevan `WHERE access_group = ANY(%(groups)s)`, se ordenan con `id` como desempate y terminan en `LIMIT 50` (o `limit`, si es mayor).
  - Semántica: `ORDER BY embedding <=> %(v)s::halfvec`. Una pregunta vacía o en blanco devuelve lista vacía sin llamar a `embed`.
  - Palabras: los lexemas salen de `unnest(to_tsvector('english', pregunta))`. En Python se escapan `\` y `'`, se ponen entre comillas y se unen con ` | `. `or_rare` descarta los que aparecen en más del 10 % de los fragmentos según `lexeme_df`. `websearch` usa `websearch_to_tsquery`, que une con AND. Orden: `ts_rank_cd(tsv, consulta) DESC`.
  - Los textos completos se leen al final, solo para los `limit` elegidos y repitiendo el filtro de grupo.
- [ ] **Step 5: Comprobar que pasan y que las pruebas detectan una fuga.** Quitar a mano el `WHERE` de cada consulta, por separado, junto con el filtro de la lectura final: `test_leaks.py` debe fallar en los dos casos. Restaurarlo y repetir.
- [ ] **Step 6: Commit.** `feat(handbook-rag): búsqueda híbrida con filtro de rol y pruebas de fuga`

---

### Task 6: Medir el espacio y hacer el índice completo

**Files:**
- Create: `backend/agents/handbook_rag/measure.py`
- Test: `tests/handbook_rag/test_measure.py`

**Interfaces:**
- Consumes: `connect`, `read_meta`.
- Produces: `project_mb(sample_bytes: int, sample_n: int, total_n: int) -> float`; `choose_dims(projected_mb: float) -> int`; CLI `python -m backend.agents.handbook_rag.measure space`, que escribe `results/space_<dims>_<n>.json`.

- [ ] **Step 1: Escribir los tests que fallan.** `project_mb(50 * 2**20, 5000, 61000) == pytest.approx(610)`; `choose_dims(700) == 768`; `choose_dims(700.1) == 512`.
- [ ] **Step 2: Implementar.** `space` suma `pg_total_relation_size` de `chunks` (tabla, TOAST e índices) y `lexeme_df`, y guarda el desglose, la proyección y `index_meta`. Tests → PASS.
- [ ] **Step 3: Parar y pedir al autor** que confirme en el panel de OpenAI: saldo prepago, recarga automática desactivada y límite de 5 $. No se puede comprobar desde el código. No seguir sin respuesta.
- [ ] **Step 4: Muestra de 5.000.** `index --sample 5000` y `measure space`. Anotar los MB y la proyección.
- [ ] **Step 5: Decidir.** Hasta 700 MB, 768 dimensiones. Si se supera, `index --sample 5000 --dims 512` y volver a medir. Si a 512 también se supera, la versión local sigue completa a 512 y se anota que la demo dejará fuera `job-description-library`.
- [ ] **Step 6: Índice completo.** `index --dims <elegida>` y `measure space`. El tamaño real se compara con la proyección. Si el real a 768 supera 700 MB, se repite a 512. Revisar que no haya carpetas sin asignar.
- [ ] **Step 7: Commit** del código y de los JSON de `results/` (solo números, sin texto del manual). `feat(handbook-rag): medición de espacio e índice completo`

---

### Task 7: Medir latencia, precisión y enlaces

**Files:**
- Create: `backend/agents/handbook_rag/probes.json`
- Modify: `backend/agents/handbook_rag/measure.py`
- Test: `tests/handbook_rag/test_measure.py`

**Interfaces:**
- Consumes: `search`, `Embedder`, `page_url`, `group_for_path`, `groups_for_role`.
- Produces: `score(ranks: list[int | None], k: int = 8) -> dict` con `hit` y `mrr`; CLI `measure probes [--label <texto>]` y `measure links`, que escriben en `results/`.

- [ ] **Step 1: Escribir los tests que fallan.** `score([1, None, 2, 9])` da `hit == 0.5` y `mrr == 0.375` (solo cuentan las posiciones hasta 8). `test_probes_are_valid`: 20 sondeos con `question`, `role`, `path` y `quote`, y el rol puede ver esa ruta según `access.py`.
- [ ] **Step 2: Escribir los 20 sondeos.** Diez usan palabras muy comunes en el manual (*team*, *process*, *manager*) y diez un término exacto o poco frecuente. Al menos diez se formulan con palabras distintas a las del texto. `measure probes` se detiene si una `quote` no está en su archivo. No son parte de la evaluación y no se pueden reutilizar en la fase 2.
- [ ] **Step 3: Implementar `measure probes`.** Precalcula los vectores y ejecuta cada sondeo 5 veces tras una pasada de calentamiento. Para `dense`, `lexical` (tres variantes) y `hybrid` (tres variantes) da Hit@8, MRR y latencia p50 y p95. La latencia se mide además con el rol `security` en todos los sondeos: es el que más fragmentos ve. Un acierto es un fragmento de `path` que contiene `quote`, sin distinguir espacios.
- [ ] **Step 4: Implementar `measure links`.** Toma 50 fragmentos con ancla, en orden de `content_hash`, descarga cada página con una pausa de un segundo y comprueba que existe un elemento con ese `id`. La web publica la última versión, no el commit fijado: un fallo por una sección cambiada después se anota aparte y se sustituye por el siguiente fragmento.
- [ ] **Step 5: Ejecutar y decidir**

| Decisión | Criterio |
|---|---|
| **HNSW** | Se añade solo si el p95 de `dense` con el rol `security`, base despierta y sin límite de recursos, supera **500 ms**. En ese caso: índice `hnsw (embedding halfvec_cosine_ops)`, `SET hnsw.iterative_scan = strict_order`, repetir las pruebas de la Task 5, volver a medir el espacio y calcular cuántos de los 8 primeros exactos conserva |
| **Aviso para Neon** | Repetir con el contenedor limitado a 0,25 CPU y 1 GB (`docker update --cpus 0.25 --memory 1g --memory-swap 1g`) y la etiqueta `neon-like`. Es solo una aproximación: se anota, pero no decide nada hasta medir en Neon en la fase 5. Al terminar se quita el límite |
| **Palabras** | Se queda `or`. Se cambia por la alternativa que consiga al menos 3 aciertos más de 20 en `hybrid`, o por la que no pierda aciertos si el p95 de `or` supera 500 ms. Los números de las tres se guardan siempre |
| **Enlaces** | Al menos 48 de 50 correctos. Si no, se corrige la regla del ancla con un test por cada caso nuevo y se vuelve a indexar; la caché evita pagar de nuevo |

- [ ] **Step 6: Commit** del código, los sondeos y los resultados. `feat(handbook-rag): latencia, precisión y enlaces medidos`

---

### Task 8: README y cierre

**Files:**
- Create: `backend/agents/handbook_rag/README_handbook_rag.md`
- Modify: `docs/superpowers/specs/2026-12-07-handbook-rag-design.md`

- [ ] **Step 1: Escribir el README** en español, con un resumen en inglés al principio. Contenido:
  - Estado: fase 1 de 5. Aún no responde preguntas, solo busca.
  - Cómo se ejecuta, con los comandos reales y su coste real.
  - Resultados de las Tasks 6 y 7, copiados de `results/`, con las decisiones tomadas. Los 20 sondeos sirven para elegir parámetros, no para afirmar calidad.
  - Permisos simulados: todo el manual es público. Una página general puede mencionar o enlazar una restringida, y eso no es una fuga.
  - `ts_rank_cd` ordena por *cover density* y no tiene en cuenta lo rara que es una palabra.
  - Limitaciones: shortcodes perdidos, con su número real, incluidos los `include`, cuyo texto vive fuera de `content/`.
  - Fuente y licencia: enlace al repo de GitLab y motivo por el que el texto no se copia.
- [ ] **Step 2: Poner en el diseño los números reales** de fragmentos, espacio, dimensiones y latencia donde ahora hay estimaciones.
- [ ] **Step 3: Verificar.** `pytest tests/handbook_rag -v` sin fallos ni `skipped` (salvo el de enlaces simbólicos en Windows); `git ls-files backend/agents/handbook_rag` sin nada de `data/`; una búsqueda real con `employee` y otra con `security` para la misma pregunta, pegadas en el resumen al autor.
- [ ] **Step 4: Commit.** `docs(handbook-rag): README de la fase 1 con resultados medidos`

El README principal del portfolio no se toca hasta la fase 3, cuando el proyecto ya se pueda enseñar.
