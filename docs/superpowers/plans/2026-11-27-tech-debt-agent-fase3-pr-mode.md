# Tech Debt Agent Fase 3 (modo PR en local) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un botón en la demo local que, para un repo de la lista permitida, ejecuta senior-cleanup en un contenedor sin secretos y termina en un PR real en GitHub.

**Architecture:** El host (API FastAPI en uvicorn, fuera de docker-compose) orquesta: análisis de la fase 1, clon prístino, dos `docker run` (fase `install` con salida solo a registros de paquetes; fase `agent` con salida solo a `keyproxy`), validación y aplicación de los parches en el clon prístino, gitleaks, push con el token y PR. Todo lo determinista vive en módulos puros de `backend/agents/tech_debt_agent/fix/`, testeados sin Docker ni GitHub. `keyproxy` es un servicio aparte que añade la clave de Anthropic y corta al pasar el tope de gasto.

**Tech Stack:** Python 3.12, FastAPI/Starlette, httpx, pytest, Docker (Docker Desktop en Windows), tinyproxy, gitleaks, Claude Code CLI dentro de la imagen.

**Spec:** `docs/superpowers/specs/2026-11-26-tech-debt-agent-fase3-pr-mode-design.md`

## Global Constraints

- Ningún secreto real (token de GitHub, clave de Anthropic) aparece en argumentos de `docker run`, variables de los contenedores de trabajo, argv de cualquier proceso, disco o logs.
- Todo `subprocess` va con lista de argumentos, `shell=False` y `timeout`. Se reutiliza `tools.run_tool` donde encaje.
- Sin dependencias Python nuevas en el host. `keyproxy` usa Starlette, uvicorn y httpx, que ya están en `requirements.txt`.
- Redes Docker: `tech-debt-install` y `tech-debt-agent`, ambas `internal: true`. Proxies: `egress-proxy` (tinyproxy, `:8888`) y `keyproxy` (`:8080` en la red interna, admin en `127.0.0.1:8081` del host).
- Imagen del sandbox: `tech-debt-sandbox:latest`. Usuario `cleanup`, UID 10001.
- Límites de contenedor: `--memory 2g --cpus 2 --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges`. Tiempos: `install` 300 s, `agent` 1200 s. Tamaño máximo de `/work`: 1 GiB.
- Parches: máximo 1 MB en total y 200 archivos.
- Rama: `senior-cleanup/<sha7>`, con sufijo `-<YYYYmmdd-HHMMSS>` si ya existe en el remoto. Push solo a `HEAD:refs/heads/<rama>`, nunca `--force`.
- Coste: `CostGuard` propio en `TECH_DEBT_FIX_DB_PATH` (por defecto `backend/data/tech_debt_fix.sqlite3`, junto a la base de la fase 1), 10 €/mes, 5 ejecuciones/día, reserva de 2.0 USD.
- Modelo dentro del contenedor: `claude-sonnet-5-5`.
- Aviso fijo arriba de la descripción del PR, nunca truncado: `> Los tests en verde no garantizan que el código sea seguro. La revisión humana es el control final.`
- Descripción del PR: máximo 60 000 caracteres.
- Textos de usuario en español; el README del agente sigue en inglés.
- Variables de activación del host: `TECH_DEBT_FIX_ENABLED=1`, `GITHUB_FIX_TOKEN`, `TECH_DEBT_FIX_ALLOWLIST` (`owner/repo,owner/repo`). `ANTHROPIC_API_KEY` la lee solo el compose del sandbox para `keyproxy`; el host no la necesita y en su lugar comprueba que `keyproxy` responde.

## Review Focus

1. **Docker Desktop no arrancado o imagen sin construir.** Lo esperable es que el botón no aparezca y `/fix/config` diga por qué, no un 500 a mitad de la ejecución. → `test_config_desactivado_sin_docker_o_sin_imagen` en la Task 10.
2. **El repo cambia entre el análisis y el clon** (push del autor en medio). Lo esperable es un error claro, no aplicar parches sobre otro commit. → `test_head_distinto_del_informe_aborta` en la Task 9.
3. **El contenedor termina sin `/out/patches` ni `progress.json`** (Claude se cayó, el tope cortó). Lo esperable es `done` sin PR, con el motivo, y `settle` al máximo reservado. → `test_contenedor_sin_salida_no_abre_pr_y_cobra_reserva` en la Task 9.
4. **Dos clics seguidos en el botón.** Lo esperable es 503 en el segundo mientras dura el primero. → `test_segunda_ejecucion_simultanea_503` en la Task 10.
5. **Parches aplicados con `core.autocrlf=true`** (configuración habitual en Windows). Lo esperable es que `git am` los aplique igual. → `test_aplica_con_autocrlf_true` en la Task 3.

---

## Mapa de archivos

```
backend/agents/tech_debt_agent/
  fix/__init__.py
  fix/config.py          FixConfig, load_config, check_repo, check_local_request, FixError
  fix/scrub.py           scrub()
  fix/sandbox.py         docker_run_args, run_phase, docker_available, image_available
  fix/patches.py         validate_patches, apply_patches, PatchRejected
  fix/secrets_gate.py    leaks_in_commits, leaks_in_text
  fix/pr_body.py         build_pr_body, batch_commits, REVIEW_NOTICE
  fix/github.py          token_env, push_branch, open_or_get_pr
  fix/runner.py          run_fix, FixDeps
  fix/api.py             fix_router (/tech-debt/fix/*)
  scanners/secrets.py    (modificar) _leaks → run_gitleaks
  demo_template.py       (modificar) botón "Abrir PR"
  sandbox/Dockerfile, sandbox/entrypoint.sh, sandbox/tinyproxy.conf
  sandbox/keyproxy/app.py, sandbox/keyproxy/Dockerfile
docker-compose.sandbox.yml
backend/main.py          (modificar) registrar fix_router
tools/skills/senior-cleanup/SKILL.md, README.md   (modificar) modo --headless
backend/agents/tech_debt_agent/README_tech_debt_agent.md   (modificar)
tests/tech_debt_agent/test_fix_*.py, test_keyproxy.py
```

Ya hechos: `tools/make_demo_repos.py` y `tests/tech_debt_agent/test_make_demo_repos.py` (7 tests en verde, incluido el que pasa los escáneres reales).

---

### Task 1: Configuración, lista permitida, guarda de Host/Origin y limpiador

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/__init__.py`, `fix/config.py`, `fix/scrub.py`
- Test: `tests/tech_debt_agent/test_fix_allowlist.py`, `tests/tech_debt_agent/test_fix_scrub.py`

**Interfaces:**
- Produces:
  - `class FixError(Exception)` con `status: int`, `message: str`.
  - `@dataclass(frozen=True) class FixConfig`: `token: str`, `allowlist: frozenset[str]` (minúsculas, `owner/repo`), `db_path: Path`, `image: str = "tech-debt-sandbox:latest"`, `keyproxy_admin: str = "http://127.0.0.1:8081"`, `daily_limit: int = 5`, `monthly_budget_eur: float = 10.0`, `reserve_usd: float = 2.0`.
  - `load_config(env: Mapping[str, str] = os.environ, in_container: bool | None = None) -> FixConfig | None`. `None` si `TECH_DEBT_FIX_ENABLED != "1"`, si falta el token, si la lista queda vacía o si `in_container` (por defecto `Path("/.dockerenv").exists()`).
  - `check_repo(cfg: FixConfig, url: str) -> tuple[str, str]`. Usa `normalize_github_url`; devuelve `(owner, repo)`; `FixError(403, "Este repositorio no está en la lista del modo PR")` si no está.
  - `check_local_request(host: str | None, origin: str | None, port: int) -> None`. `FixError(403, "Origen no permitido")` si `host` no es `localhost:<port>` ni `127.0.0.1:<port>`, o si hay `origin` distinto de `http://localhost:<port>` y `http://127.0.0.1:<port>`.
  - `scrub(text: str, limit: int = 2000) -> str`. Sustituye por `***` los valores de `Authorization:` y `x-api-key:`, y los tokens `ghp_\w+`, `github_pat_\w+`, `sk-ant-[\w-]+`. Luego se queda con los últimos `limit` caracteres.

- [ ] **Step 1: Write the failing tests**

```python
def test_load_config_completa():
    env = {"TECH_DEBT_FIX_ENABLED": "1", "GITHUB_FIX_TOKEN": "t",
           "TECH_DEBT_FIX_ALLOWLIST": "Ana/Demo-Py, ana/demo-js ,"}
    assert load_config(env, in_container=False).allowlist == frozenset({"ana/demo-py", "ana/demo-js"})

# parametrizado: {}, ENABLED "0", sin token, lista "," → None
def test_load_config_desactivada(env): assert load_config(env, in_container=False) is None
def test_load_config_dentro_de_un_contenedor_es_none(): assert load_config(FULL_ENV, in_container=True) is None

# parametrizado: "https://github.com/ana/demo-py", "https://github.com/ANA/Demo-Py.git", "https://www.github.com/ana/demo-py/"
def test_check_repo_acepta_variantes(url, cfg): assert check_repo(cfg, url)[1].lower() == "demo-py"
def test_check_repo_fuera_de_lista_403(cfg): ...  # FixError.status == 403

# ok: ("localhost:8000", None), ("127.0.0.1:8000", "http://127.0.0.1:8000")
# 403: ("evil.com", None), ("localhost:8000", "http://evil.com"), (None, None), ("localhost:9999", None)
def test_peticion_local_ok(host, origin): check_local_request(host, origin, 8000)
def test_peticion_no_local_403(host, origin): ...

def test_scrub_quita_credenciales():
    out = scrub("Authorization: Basic abc123\nx-api-key: sk-ant-api03-XYZ\nghp_aaaa github_pat_bbb")
    for s in ("abc123", "sk-ant-api03-XYZ", "ghp_aaaa", "github_pat_bbb"):
        assert s not in out

def test_scrub_recorta_por_el_final():
    assert scrub("a" * 3000 + "FIN").endswith("FIN") and len(scrub("a" * 3000)) == 2000
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_allowlist.py tests/tech_debt_agent/test_fix_scrub.py -q` → FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `fix/config.py` y `fix/scrub.py`. `db_path`: `TECH_DEBT_FIX_DB_PATH` o `<raíz>/backend/data/tech_debt_fix.sqlite3`, igual que `cost_guard.default_db_path`.
- [ ] **Step 4: Run to verify pass** (mismo comando) → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): configuración, lista permitida, guarda local y limpiador de credenciales`

---

### Task 2: Argumentos de `docker run` y ejecución vigilada de una fase

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/sandbox.py`
- Test: `tests/tech_debt_agent/test_fix_docker_args.py`

**Interfaces:**
- Produces:
  - `NET = {"install": "tech-debt-install", "agent": "tech-debt-agent"}`, `TIMEOUT_S = {"install": 300, "agent": 1200}`, `MAX_WORK_BYTES = 1 << 30`.
  - `docker_run_args(phase: Literal["install", "agent"], name: str, work: Path, out: Path, report: Path | None, image: str) -> list[str]`. `report` obligatorio en `agent`, prohibido en `install` (`ValueError`). Variables en `agent`: `ANTHROPIC_BASE_URL=http://keyproxy:8080`, `ANTHROPIC_API_KEY=sandbox-dummy`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1`. En `install`: `HTTPS_PROXY` y `HTTP_PROXY` = `http://egress-proxy:8888`. Los dos últimos argumentos son `image` y la fase.
  - `class SandboxError(Exception)` con `reason: Literal["timeout", "cancelled", "too_big"]`.
  - `run_phase(args: list[str], name: str, timeout_s: float, cancel: threading.Event, work: Path) -> int`. Cada 2 s comprueba `cancel`, el tiempo y `repo_fetcher._dir_bytes(work) > MAX_WORK_BYTES`; en cualquiera de los tres, `docker kill <name>` y `SandboxError`. Devuelve el código de salida.
  - `docker_available() -> bool` (`docker info`, timeout 10 s) e `image_available(image: str) -> bool` (`docker image inspect`).

- [ ] **Step 1: Write the failing tests**

```python
def test_args_agent(tmp_path):
    a = docker_run_args("agent", "fix-1", tmp_path / "w", tmp_path / "o", tmp_path / "r.json", "img")
    s = " ".join(a)
    for flag in ("--rm", "--cap-drop ALL", "--security-opt no-new-privileges", "--pids-limit 512",
                 "--memory 2g", "--cpus 2", "--user cleanup", "--network tech-debt-agent", "--name fix-1"):
        assert flag in s
    assert "ANTHROPIC_BASE_URL=http://keyproxy:8080" in a and "ANTHROPIC_API_KEY=sandbox-dummy" in a
    assert a[-2:] == ["img", "agent"] and any(x.endswith(":/input/report.json:ro") for x in a)

def test_args_install_sin_informe_y_con_proxy(tmp_path): ...  # "--network tech-debt-install", HTTPS_PROXY, sin "/input"
def test_args_install_con_informe_es_error(tmp_path): ...     # ValueError

def test_args_sin_privilegios_ni_socket_ni_secretos(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_FIX_TOKEN", "ghp_REAL"); monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-REAL")
    s = " ".join(docker_run_args("agent", "n", tmp_path, tmp_path, tmp_path / "r", "img"))
    for bad in ("--privileged", "docker.sock", "--network host", "ghp_REAL", "sk-ant-REAL", "GITHUB"):
        assert bad not in s

# run_phase con un proceso que duerme 60 s en lugar de docker y `docker kill` sustituido por un espía
def test_run_phase_mata_al_cancelar(...): ...   # SandboxError("cancelled"); espía recibió ["docker", "kill", "n"]
def test_run_phase_mata_al_vencer(...): ...     # timeout_s=0.5 → SandboxError("timeout")
def test_run_phase_mata_si_work_crece(...): ... # MAX_WORK_BYTES=10 y un archivo de 100 B → SandboxError("too_big")
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_docker_args.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/sandbox.py`. Montajes con `-v <ruta resuelta>:/work`, `:/out` y `<report>:/input/report.json:ro`.
- [ ] **Step 4: Run to verify pass** → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): argumentos de docker run y ejecución vigilada de cada fase`

---

### Task 3: Validación y aplicación de parches

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/patches.py`
- Test: `tests/tech_debt_agent/test_fix_patches.py`

**Interfaces:**
- Produces:
  - `class PatchRejected(Exception)`, mensaje en español con archivo y motivo.
  - `MAX_PATCH_BYTES = 1_000_000`, `MAX_PATCH_FILES = 200`.
  - `validate_patches(pristine: Path, patches: list[Path]) -> None`.
  - `apply_patches(pristine: Path, patches: list[Path], branch: str) -> list[str]`: crea `branch` desde HEAD, aplica con `git -c core.hooksPath=<tempdir vacío> am --3way` y devuelve los SHA nuevos en orden.

Algoritmo de `validate_patches`:
1. Suma de tamaños de los archivos `.patch` > `MAX_PATCH_BYTES` → rechazo.
2. Por cada parche, en `pristine`: `git apply --numstat -z <patch>` y `git apply --summary <patch>` (solo leen el parche; no usar `--check`, que falla con parches encadenados).
3. `--numstat`: entrada `-\t-\t` = binario → rechazo. Rechazo si la ruta es absoluta, tiene `..`, su primer componente en minúsculas es `.git` o `.github`, o su nombre base en minúsculas es `.gitmodules` o `.gitattributes`.
4. `--summary`: rechazo si contiene `mode change`, `120000`, `160000` o `create mode 100755`.
5. Archivos distintos tocados en total > `MAX_PATCH_FILES` → rechazo.

- [ ] **Step 1: Write the failing tests.** Fixture `pristine` (repo git temporal con `a.py`) y `make_patch(change)` (clona `pristine`, aplica `change`, commit, `git format-patch -1`, devuelve la ruta).

```python
def test_parche_valido_se_aplica(pristine, make_patch):
    p = make_patch(write("a.py", "x = 2\n"))
    validate_patches(pristine, [p])
    assert len(apply_patches(pristine, [p], "senior-cleanup/abc1234")) == 1
    assert current_branch(pristine) == "senior-cleanup/abc1234"

# parametrizado: ".github/workflows/x.yml", ".GITHUB/x", "sub/.gitattributes", ".gitmodules", ".Git/hooks/x"
def test_rutas_prohibidas(pristine, make_patch, rel): ...  # PatchRejected

def test_symlink_rechazado(...)  /  def test_binario_rechazado(...)  /  def test_cambio_de_modo_rechazado(...)
def test_demasiados_archivos(...)  # 201 archivos
def test_demasiado_grande(...)     # 1 MB + 1

def test_hook_plantado_no_se_ejecuta(pristine, make_patch, tmp_path):
    # hooks applypatch-msg, pre-applypatch y post-applypatch en pristine/.git/hooks que crean tmp_path/"PWNED"
    apply_patches(pristine, [make_patch(...)], "b")
    assert not (tmp_path / "PWNED").exists()

def test_aplica_con_autocrlf_true(pristine, make_patch):  # Review Focus 5
    git(pristine, "config", "core.autocrlf", "true")
    apply_patches(pristine, [make_patch(...)], "b")  # no lanza
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_patches.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/patches.py`. `test_hook_plantado_no_se_ejecuta` es la comprobación del punto 6 de la revisión de seguridad: si no pasa en Windows con la carpeta vacía, para y avisa antes de seguir.
- [ ] **Step 4: Run to verify pass** en Windows → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): validación de parches con git y aplicación con hooks desactivados`

---

### Task 4: Puerta de secretos

**Files:**
- Modify: `backend/agents/tech_debt_agent/scanners/secrets.py` (renombrar `_leaks` → `run_gitleaks` sin cambiar su comportamiento)
- Create: `backend/agents/tech_debt_agent/fix/secrets_gate.py`
- Test: `tests/tech_debt_agent/test_fix_secrets_gate.py`

**Interfaces:**
- Consumes: `run_gitleaks(repo_root: Path, tmp: Path, name: str, extra: list[str], cancel) -> list[dict]` y `GITLEAKS_CONFIG`. `tmp` debe contener `gitleaks.toml` (con `GITLEAKS_CONFIG`) y la carpeta `sin-ignore`, como prepara hoy `scan_secrets`.
- Produces:
  - `leaks_in_commits(pristine: Path, base: str, cancel: threading.Event) -> list[tuple[str, str]]`: `extra=["--log-opts", f"{base}..HEAD"]`; `(archivo, regla)` sin duplicados.
  - `leaks_in_text(text: str, cancel: threading.Event) -> list[tuple[str, str]]`: escribe `text` en un temporal y usa `extra=["--no-git"]`.
  - Solo se leen `File` y `RuleID`; nunca `Secret` ni `Match`.

- [ ] **Step 1: Write the failing tests** (`skipif` sin gitleaks; el secreto falso partido en dos por el pre-commit):

```python
def test_commit_con_secreto_se_detecta(tmp_path): ...       # == [("cfg.py", "generic-api-key")]
def test_commit_limpio_no_da_nada(tmp_path): ...            # == []
def test_secreto_anterior_a_base_no_cuenta(tmp_path): ...   # secreto en el commit base → []
def test_texto_con_secreto(): assert leaks_in_text(f'api_key = "{FAKE}"', threading.Event()) != []
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_secrets_gate.py tests/tech_debt_agent/test_scanners_binary.py -q` → fallan solo los nuevos.
- [ ] **Step 3: Implement** el renombrado y `fix/secrets_gate.py`.
- [ ] **Step 4: Run to verify pass** (mismo comando, que incluye los llamadores de `scanners/secrets.py`) → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): puerta de gitleaks sobre commits nuevos y texto del PR`

---

### Task 5: Descripción del PR

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/pr_body.py`
- Test: `tests/tech_debt_agent/test_fix_pr_body.py`, con `plan.json` y `progress.json` de ejemplo en `tests/tech_debt_agent/fix_fixtures/`

**Interfaces:**
- Consumes: `plan.json` (`batches: [{id, mode, family, findings: [{severity, title, file, line_start}]}]`, `history_only`, `rejected: [{file, title, reason}]`, `not_analyzed`) y `progress.json` (`batches: {"<id>": {status, note}}`) de `tools/skills/senior-cleanup/scripts/plan.py`.
- Produces:
  - `REVIEW_NOTICE` (texto exacto en Global Constraints) y `MAX_BODY = 60_000`.
  - `build_pr_body(report: dict, plan: dict, progress: dict, proposals: dict[int, str], commits: dict[int, str]) -> str`, con la plantilla de la sección "Descripción del PR" de la spec. Nombres de familia de `report["families"][i]["name"]`.
  - `batch_commits(log: list[tuple[str, str]]) -> dict[int, str]`: de `(sha_corto, asunto)` extrae `N` de `fix(senior-cleanup): lote N · …`.

- [ ] **Step 1: Write the failing tests**

```python
def test_secciones_y_aviso(fx):
    body = build_pr_body(**fx)
    assert body.splitlines()[2] == REVIEW_NOTICE
    for s in ("### Aplicado", "### Propuestas que requieren revisión humana", "<details>"): assert s in body
def test_test_rojo_va_a_posibles_bugs(fx): ...   # note "test rojo: tests/test_app.py::test_coupon_vip_member · …"
def test_historial_avisa_de_rotar(fx): ...       # "rota" in body.lower()
def test_trunca_sin_perder_el_aviso(fx):         # proposals {3: "x" * 100_000}
    body = build_pr_body(**fx)
    assert len(body) <= MAX_BODY and REVIEW_NOTICE in body and "truncad" in body
def test_secciones_vacias_se_omiten(fx): ...     # sin revertidos → "### Revertidos" not in body
def test_batch_commits():
    assert batch_commits([("abc1234", "fix(senior-cleanup): lote 2 · Basura · 3 hallazgos")]) == {2: "abc1234"}
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_pr_body.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/pr_body.py`. Truncado: se corta por el final (las propuestas van al final) y se añade `_(Descripción truncada: el resto de propuestas está en el resumen de la demo.)_`.
- [ ] **Step 4: Run to verify pass** → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): descripción del PR a partir del plan y el progreso`

---

### Task 6: Push y PR en GitHub

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/github.py`
- Test: `tests/tech_debt_agent/test_fix_github.py`

**Interfaces:**
- Produces:
  - `token_env(token: str) -> dict[str, str]`: `GIT_CONFIG_COUNT=1`, `GIT_CONFIG_KEY_0=http.https://github.com/.extraheader`, `GIT_CONFIG_VALUE_0=Authorization: Basic <base64("x-access-token:" + token)>`, `GIT_TERMINAL_PROMPT=0`.
  - `push_branch(pristine: Path, branch: str, token: str, now: datetime) -> str`: si `git ls-remote --heads origin <branch>` la encuentra, usa `branch + now.strftime("-%Y%m%d-%H%M%S")`; `git push origin HEAD:refs/heads/<final>` con `token_env` añadido al entorno; devuelve el nombre final. Fallo → `RuntimeError(scrub(stderr))`.
  - `open_or_get_pr(client: httpx.Client, owner: str, repo: str, head: str, base: str, title: str, body: str, token: str) -> str`: `GET /repos/{o}/{r}/pulls?state=open&head={o}:{head}`; si hay uno, su `html_url`; si no, `POST /repos/{o}/{r}/pulls`. Cabeceras `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`. Error → `RuntimeError(scrub(texto))`.

- [ ] **Step 1: Write the failing tests**

```python
def test_token_env_no_lleva_el_token_en_claro(): assert "ghp_X" not in "".join(token_env("ghp_X").values())
def test_push_con_remoto_local(tmp_path, now):   # origin = repo bare local
    assert push_branch(clone, "senior-cleanup/abc1234", "t", now) == "senior-cleanup/abc1234"
    assert push_branch(clone, "senior-cleanup/abc1234", "t", now).startswith("senior-cleanup/abc1234-")
def test_push_nunca_usa_force(monkeypatch): ...  # espía: "--force" not in args, args[-1].startswith("HEAD:refs/heads/")
def test_open_or_get_pr_reutiliza_abierto(): ... # MockTransport: GET → [{"html_url": "u1"}] → "u1", sin POST
def test_open_or_get_pr_crea(): ...              # GET → []; POST 201 {"html_url": "u2"} → "u2"; el POST lleva head, base, title, body
def test_error_de_github_sale_limpio(): ...      # POST 422 con "ghp_X" en el cuerpo → RuntimeError sin "ghp_X"
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_github.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/github.py`.
- [ ] **Step 4: Run to verify pass** → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): push a rama nueva y PR por la API de GitHub`

---

### Task 7: keyproxy

**Files:**
- Create: `backend/agents/tech_debt_agent/sandbox/keyproxy/app.py`, `sandbox/keyproxy/Dockerfile`
- Test: `tests/tech_debt_agent/test_keyproxy.py`

**Interfaces:**
- Produces: `create_app(env: Mapping[str, str]) -> tuple[Starlette, Starlette]` (proxy y admin) y `main()` que sirve las dos con uvicorn.
  - **Proxy, `:8080`:** solo `POST /v1/messages` y `POST /v1/messages/count_tokens`, reenviados a `KEYPROXY_UPSTREAM` (por defecto `https://api.anthropic.com`). Quita `x-api-key` y `authorization` entrantes y añade `x-api-key: <ANTHROPIC_API_KEY>`. Devuelve la respuesta en streaming tal cual. Otras rutas o métodos: 403. Con `spent_usd >= cap_usd`: 429 sin reenviar.
  - **Admin, `:8081`:** `POST /reset {"cap_usd": float}`, `GET /usage` → `{"spent_usd", "cap_usd"}`, `GET /health` → 200.
  - **Coste:** tokens `input_tokens`, `output_tokens`, `cache_creation_input_tokens` y `cache_read_input_tokens` de `usage` (JSON) o de los eventos `message_start`/`message_delta` (stream), por los precios por millón de tokens de `KEYPROXY_PRICE_INPUT`, `KEYPROXY_PRICE_OUTPUT`, `KEYPROXY_PRICE_CACHE_WRITE` y `KEYPROXY_PRICE_CACHE_READ`. Si falta una, `create_app` lanza. Los valores salen de la página oficial de precios del modelo fijado al implementar; no se inventan. `count_tokens` no suma coste.

- [ ] **Step 1: Write the failing tests** con un upstream falso (app Starlette vía `httpx.ASGITransport`) que registra cabeceras:

```python
def test_reenvia_con_la_clave_real_y_sin_la_entrante(): ...  # upstream ve x-api-key == "sk-real" y ninguna authorization
def test_rutas_no_permitidas_403(): ...                     # GET /v1/models, POST /v1/files
def test_suma_coste_json(): ...                             # input 1_000_000 con PRICE_INPUT=3 → spent_usd == 3.0
def test_suma_coste_stream(): ...                           # bytes reenviados idénticos y coste correcto
def test_corta_al_pasar_el_tope(): ...                      # cap 1.0, respuesta de 2 USD, la siguiente → 429 sin llegar al upstream
def test_count_tokens_no_cuesta(): ...
def test_sin_precios_no_arranca(): ...                      # sin KEYPROXY_PRICE_OUTPUT → create_app lanza
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_keyproxy.py -q` → FAIL.
- [ ] **Step 3: Implement** `app.py` y su `Dockerfile` (`python:3.12-slim`, versiones de starlette, uvicorn y httpx copiadas de `requirements.txt`, usuario no root).
- [ ] **Step 4: Run to verify pass** → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): keyproxy con la clave fuera del sandbox y tope de gasto`

---

### Task 8: Imagen del sandbox, compose, proxy de salida y modo headless

**Files:**
- Create: `backend/agents/tech_debt_agent/sandbox/Dockerfile`, `sandbox/entrypoint.sh`, `sandbox/tinyproxy.conf`, `docker-compose.sandbox.yml`
- Modify: `tools/skills/senior-cleanup/SKILL.md` (apartado "Modo headless" al final), `tools/skills/senior-cleanup/README.md` (una línea)
- Test: `tests/tech_debt_agent/test_fix_network.py` (se salta sin Docker o sin imagen)

**Interfaces:**
- Consumes: `NET`, `docker_available`, `image_available` (Task 2); `keyproxy` (Task 7).
- Produces:
  - **Imagen `tech-debt-sandbox:latest`:** `python:3.12-slim` + Node LTS + `git` + Claude Code por npm a versión fija; usuario `cleanup` (UID 10001); la skill en `/home/cleanup/.claude/skills/senior-cleanup/`; `ENTRYPOINT ["/entrypoint.sh"]`.
  - **`entrypoint.sh install`:** añade `.deps/` a `/work/.git/info/exclude`; `pip install --target /work/.deps/py -r` por cada `requirements*.txt` (o `pip install --target /work/.deps/py /work` si solo hay `pyproject.toml`); `npm ci` si hay `package-lock.json`, `npm install` si solo hay `package.json`. Sale 0 aunque falle: lo detecta la línea base.
  - **`entrypoint.sh agent`:**
    - `BASE=$(git -C /work rev-parse HEAD)`;
    - `claude -p "/senior-cleanup /input/report.json --headless"` con salida JSON, modelo `claude-sonnet-5-5`, tope de turnos y permisos omitidos, con `PYTHONPATH=/work/.deps/py` y redirigido a `/out/claude.json`;
    - después `git format-patch "$BASE"..HEAD -o /out/patches` y copia de `plan.json` y `progress.json` desde `$(git rev-parse --absolute-git-dir)/senior-cleanup/` a `/out`.
    - Los nombres exactos de los flags se sacan de `claude --help` de la versión fijada.
  - **`docker-compose.sandbox.yml`:** redes `tech-debt-install` y `tech-debt-agent` (`internal: true`). `egress-proxy` (tinyproxy fijado por digest) en `tech-debt-install` + `default`. `keyproxy` en `tech-debt-agent` + `default`, con `ports: ["127.0.0.1:8081:8081"]` y `environment: ANTHROPIC_API_KEY, KEYPROXY_PRICE_*`.
  - **`tinyproxy.conf`:** `Port 8888`, `FilterDefaultDeny Yes`, `FilterExtended On`, `ConnectPort 443`, filtros `^pypi\.org$`, `^files\.pythonhosted\.org$` y `^registry\.npmjs\.org$`.
  - **SKILL.md:** la tabla de reglas headless de la spec, tal cual.

- [ ] **Step 1: Write the failing network test.** Fixture de módulo que levanta y baja el compose; las pruebas se lanzan con contenedores efímeros de `curlimages/curl` fijado por digest.

```python
def test_install_llega_a_pypi_y_no_a_otros(): ...   # pypi.org/simple/ OK; example.com y https://1.1.1.1 fallan
def test_agent_solo_llega_a_keyproxy(): ...         # keyproxy:8080 responde (403 en /); pypi.org falla
@pytest.mark.parametrize("net", ["tech-debt-install", "tech-debt-agent"])
def test_no_llega_al_host(net): ...                 # host.docker.internal:8000, :5432 y :5434 fallan
```

Si `test_no_llega_al_host` falla en Docker Desktop, se marca `xfail(strict=True, reason=...)` y el límite va al README (Task 12), como se aprobó.

- [ ] **Step 2: Build y run para ver el fallo.** `docker build -t tech-debt-sandbox:latest backend/agents/tech_debt_agent/sandbox` y `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_network.py -q` → FAIL (falta el compose).
- [ ] **Step 3: Implement** compose, `tinyproxy.conf`, `entrypoint.sh` y el apartado headless del SKILL.md.
- [ ] **Step 4: Verify.** Test de red → PASS (o `xfail` documentado). Prueba manual de la imagen sobre `senior-cleanup-demo-py` generado en local: fase `install`, después fase `agent` con un `report.json` real; `/out/patches` tiene al menos un parche y `progress.json` existe. Tests de la fase 2 (dependen del SKILL.md): `.venv/Scripts/python -m pytest tests/senior_cleanup -q` → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): imagen del sandbox, redes, proxy de salida y modo headless de la skill`

**Notas de la implementación (2026-11-30):**
- Imagen: se construye con `docker compose -f docker-compose.sandbox.yml --profile build build sandbox` (contexto adicional `skill` = `tools/skills/senior-cleanup`), no con `docker build` sobre la carpeta. El compose exige `ANTHROPIC_API_KEY` y `KEYPROXY_ADMIN_TOKEN` incluso para construir → README (Task 12).
- `egress-proxy`: no hay imagen oficial de tinyproxy; se construye sobre `alpine:3.24.4` fijado por digest con `tinyproxy~1.11.3`. Filtros en `sandbox/tinyproxy.filter`.
- Precios en el compose (página oficial, 2026-11-30): input 2, output 10, cache read 0.10; cache write a 4 (precio de 1 h) para que el tope nunca se quede corto.
- `npm ci`/`npm install` instalan en `/work/node_modules` (excluido en `info/exclude`), no en `.deps`: jest no resuelve bien con `NODE_PATH`.
- `--max-turns` no sale en `claude --help` de la 2.1.332 pero se acepta.
- `test_no_llega_al_host` pasa en Docker Desktop: no hace falta `xfail`.
- **Para la Task 9:** `clone_repo` ya clona con `core.autocrlf=false` (con CRLF, el git del contenedor veía el árbol sucio y `check` daba `dirty_tree`). Los commits del contenedor salen con autor `senior-cleanup <senior-cleanup@users.noreply.github.com>`.
- **Para la Task 9:** no fiarse solo de `progress.json`: cruzar cada parche (`fix(senior-cleanup): lote N · …`) con el estado de su lote; un lote con parche debe estar `applied` o `kept_red`, y uno `skipped`/`reverted` no debe tener parche. En la prueba real el LLM marcó `skipped` un lote aplicado en parte (regla ya aclarada en el SKILL.md, sin volver a verificar en vivo). Si no cuadra → `FixError` sin PR.
- Prueba real (2026-11-30, `LanderIglesias/senior-cleanup-demo-py`, 3 ejecuciones): parches correctos, 17 propuestas (9 con diff; 8 sin diff justificadas: ya resueltas, solapadas o pendientes de decisión), keyproxy contó 0.23/0.17/0.32 USD frente a 0.17/0.13/0.26 de Claude Code, sin contenedores vivos.

---

### Task 9: Orquestador

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/runner.py`
- Test: `tests/tech_debt_agent/test_fix_runner.py`

**Interfaces:**
- Consumes: Tasks 1-6; `api._analyze(url, cancel, emit) -> tuple[dict, bool]`; `repo_fetcher.clone_repo(meta, dest, cancel)`, `normalize_github_url`, `get_repo_meta`; `CostGuard(db_path, daily_limit, monthly_budget_eur)`.
- Produces:
  - `@dataclass class FixDeps`: `analyze`, `clone`, `run_phase`, `keyproxy_reset: Callable[[float], None]`, `keyproxy_usage: Callable[[], float]`, `push_branch`, `open_or_get_pr`, `now: Callable[[], datetime]`. Por defecto, las funciones reales.
  - `run_fix(cfg: FixConfig, url: str, cancel: threading.Event, emit: Callable[[dict], None], deps: FixDeps) -> dict` → `{"pr_url": str | None, "branch": str | None, "summary": str}`. Fallos → `FixError` con estado HTTP y mensaje pasado por `scrub`.

Orden:
1. `check_repo`.
2. `guard.reserve(cfg.reserve_usd)`; `LimitExceeded` → `FixError(429)`.
3. `analyze`.
4. Clon prístino. Si `HEAD != report["head_sha"]` → `FixError(409, "El repositorio ha cambiado desde el análisis; vuelve a intentarlo")`.
5. Copia de trabajo con `shutil.copytree`.
6. Fase `install`.
7. `keyproxy_reset(cfg.reserve_usd)` y fase `agent`.
8. Leer `/out`. Sin parches → resultado sin PR.
9. `validate_patches`, `apply_patches`, `leaks_in_commits`.
10. `build_pr_body`, `leaks_in_text`.
11. `push_branch`, `open_or_get_pr`.

**Idempotencia (aprobada en la Task 6):** antes del paso 2 (`reserve`), si ya hay un PR abierto desde una rama `senior-cleanup/<sha7>` o `senior-cleanup/<sha7>-<fecha>` del `head_sha` actual, se devuelve ese PR sin reservar, sin contenedores, sin push y sin crear otra rama con sufijo. Un reintento tras un fallo al crear el PR es seguro. Test: `test_pr_abierto_se_reutiliza_sin_push`.

**Token de admin de keyproxy (Task 7):** `keyproxy_reset` y `keyproxy_usage` envían `X-Admin-Token` con `KEYPROXY_ADMIN_TOKEN`, que el host lee del entorno (nuevo campo en `FixConfig`; sin él, `load_config` devuelve `None`).

En `finally`: `settle(keyproxy_usage())`, o `settle(cfg.reserve_usd)` si no se puede leer; `release` si no se llegó a la fase `agent`; borrar los temporales. Eventos `emit({"step", "message", "progress"})` con los pasos de la spec.

- [ ] **Step 1: Write the failing tests** (todo con dobles; clon desde un repo git local; `run_phase` falso que deja en `out` parches de `git format-patch`):

```python
def test_camino_feliz_abre_pr(...): ...  # pr_url correcto; steps == ["allowlist","analyze","clone","install","agent","validate","apply","secrets_scan","push","pr"]; settle con keyproxy_usage
def test_head_distinto_del_informe_aborta(...): ...                       # 409 y release (Review Focus 2)
def test_contenedor_sin_salida_no_abre_pr_y_cobra_reserva(...): ...       # pr_url None, push nunca llamado, settle(2.0) (Review Focus 3)
def test_sin_commits_no_abre_pr(...): ...                                 # summary menciona las propuestas
def test_secreto_en_parche_bloquea_push(...): ...                         # push nunca llamado; mensaje con regla y archivo, sin el secreto
def test_parche_prohibido_bloquea(...): ...                               # parche a .github → FixError, push nunca llamado
def test_cancelacion_propaga_y_limpia(...): ...                           # temporales borrados, settle con la reserva (fase agent cortada)
def test_presupuesto_agotado_429(...): ...                                # analyze nunca llamado
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_runner.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/runner.py`.
- [ ] **Step 4: Run to verify pass** → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): orquestador del modo PR`

**Notas de la implementación (2026-11-30):**
- `FixDeps` lleva dos funciones más: `repo_meta(owner, repo)` (el `head_sha` hace falta antes de reservar, para la idempotencia; el mismo `RepoMeta` sirve después para el clon) y `find_open_pr(owner, repo, sha7, token)`, nueva en `github.py` (PRs abiertos de ese repo, no de forks, desde `senior-cleanup/<sha7>` o `-<fecha>`; solo la primera página de 100). Las funciones reales salen de `real_deps(cfg)`.
- Cruce de `progress.json` con los commits ya aplicados: commit sin `lote N`, lote con commit que no está `applied`/`kept_red`, o `applied`/`kept_red` sin commit → `FixError(502)` sin push. Se comprueba también cuando no hay parches.
- Cobro: sin `plan.json`/`progress.json` → `settle(reserve)` (Review Focus 3); si la fase `agent` no termina (timeout o cancelación), también la reserva; en el resto, `settle(keyproxy_usage())`, o la reserva si keyproxy no responde. Si `keyproxy_reset` falla, no se considera iniciada la fase `agent` y se hace `release`.
- Estados HTTP: 403 lista, 429 presupuesto, 409 HEAD distinto, 422 parche rechazado o secreto, 502 incoherencia del agente o fallo de GitHub, 503 keyproxy no responde o rechaza el token, 504 tiempo agotado, 413 `/work` demasiado grande, 500 cancelación o error interno.
- Los eventos del análisis no se reenvían: el paso `analyze` es uno solo (suele salir de la caché de la fase 1).

---

### Task 10: Router, SSE y registro en la app

**Files:**
- Create: `backend/agents/tech_debt_agent/fix/api.py`
- Modify: `backend/main.py` (junto a `app.include_router(tech_debt_router)`, línea 121)
- Test: `tests/tech_debt_agent/test_fix_stream.py`

**Interfaces:**
- Consumes: `run_fix`, `FixDeps`, `load_config`, `check_local_request`, `docker_available`, `image_available`; `limiter` y `_sse` de `tech_debt_agent.api`.
- Produces:
  - `fix_router = APIRouter(prefix="/tech-debt/fix")`, siempre registrado; cada endpoint devuelve 404 si `load_config()` es `None`.
  - `GET /tech-debt/fix/config` → `{"enabled": bool, "repos": list[str], "reason": str | None}`. `enabled` exige además Docker, la imagen, `GET {keyproxy_admin}/health` = 200 (keyproxy vivo) y `GET {keyproxy_admin}/usage` con el `X-Admin-Token` del host = 200 (mismo token que el compose); si falta algo, `reason` dice qué.
  - `POST /tech-debt/fix/stream` con body `{"github_url": str}` (mismo campo que `AnalyzeRequest`):
    - primero `check_local_request(host, origin, port)` con el puerto real del socket (`scope["server"]`), no `request.url.port`, que Starlette saca de la propia cabecera `Host`; la guarda se aplica también a `/config`, que expone la lista de repos;
    - semáforo no bloqueante de 1: ocupado → evento `error` 503 `"Ya hay una ejecución del modo PR en curso"`;
    - SSE con el patrón hilo + cola de `event_stream`, y latido `{"step": "agent", "message": "Claude sigue trabajando…"}` cada 15 s;
    - desconexión → `cancel.set()`;
    - final `done` con `pr_url`, `branch` y `summary`, o `error` con `status` y `message`.
  - Rate limit: `"3/minute;10/day"`.

- [ ] **Step 1: Write the failing tests** con `TestClient` y `run_fix` sustituido:

```python
def test_desactivado_404(...): ...                          # ambos endpoints
def test_config_desactivado_sin_docker_o_sin_imagen(...): ...  # {"enabled": false, "reason": ...} (Review Focus 1)
def test_host_ajeno_403(client): ...                        # headers={"host": "evil.com"}
def test_origin_ajeno_403(client): ...                      # headers={"origin": "http://evil.com"}
def test_stream_emite_hasta_done(client): ...
def test_segunda_ejecucion_simultanea_503(client): ...      # (Review Focus 4)
def test_error_de_run_fix_sale_como_evento(client): ...     # FixError(429) → {"step": "error", "status": 429}
```

- [ ] **Step 2: Run to verify fail.** `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_stream.py -q` → FAIL.
- [ ] **Step 3: Implement** `fix/api.py` y registrar `fix_router` en `backend/main.py`.
- [ ] **Step 4: Run to verify pass**, más los tests del API existente: `.venv/Scripts/python -m pytest tests/tech_debt_agent/test_fix_stream.py tests/tech_debt_agent/test_api.py -q` → PASS.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): endpoints /tech-debt/fix con SSE y guarda local`

---

### Task 11: Botón en la demo

**Files:**
- Modify: `backend/agents/tech_debt_agent/demo_template.py`
- Test: añadir a `tests/tech_debt_agent/test_fix_stream.py`

**Interfaces:**
- Consumes: `GET /tech-debt/fix/config`, `POST /tech-debt/fix/stream`.
- Produces: tras un análisis terminado, si `enabled` y el `owner/repo` analizado está en `repos` (en minúsculas), un botón `ABRIR PR` con el estilo de los de descarga. Al pulsarlo, el panel de progreso del análisis muestra los pasos del modo PR; al acabar, enlace al PR o el `summary` si no lo hay. Sin dependencias JS nuevas.

- [ ] **Step 1: Write the failing test:** `test_demo_incluye_boton_pr` → el HTML de `GET /tech-debt/demo` contiene `fix/config` y `ABRIR PR`.
- [ ] **Step 2: Run to verify fail** → FAIL.
- [ ] **Step 3: Implement** en `demo_template.py`.
- [ ] **Step 4: Verify.** Test → PASS. Verificación real con la skill `run`: API en `127.0.0.1`, análisis de un repo de la lista y otro que no está; el botón aparece solo en el primero. Captura.
- [ ] **Step 5: Commit** `feat(tech-debt-fix): botón "Abrir PR" en la demo`

---

### Task 12: README, ejecución real y cierre

**Files:**
- Modify: `backend/agents/tech_debt_agent/README_tech_debt_agent.md` (secciones "Pending" y "Out of scope", líneas 205-213)

- [ ] **Step 1: README.** Sustituir "Pending" y la frase de "Out of scope" por la sección "Phase 3: PR mode (local only)" con:
  - la frase aprobada, traducida: "Phase 3 (creating PRs from the web demo) is designed to run locally with an allowlist of repositories. Public deployment is out of scope.";
  - los requisitos: Docker, `docker compose -f docker-compose.sandbox.yml up -d`, el API en el host con `--host 127.0.0.1` y las variables;
  - el token fine-grained: solo los repos de la lista, Contents y Pull requests en escritura, sin Workflows;
  - el límite de gasto en la consola de Anthropic;
  - los riesgos restantes de la sección "Red" de la spec;
  - lo que salió de las comprobaciones de los puntos 3 y 6;
  - límites conocidos del orquestador (Task 9): `find_open_pr` solo mira los 100 primeros PRs abiertos; el análisis sale como un único paso `analyze` en el progreso; `real_deps` y `find_open_pr` contra GitHub real se validaron en la ejecución del Step 3;
  - el compose acepta `ANTHROPIC_API_KEY`/`KEYPROXY_ADMIN_TOKEN` vacías (así `down` y `build` no piden secretos), pero keyproxy se niega a arrancar sin ellas: con `up -d` sin variables el contenedor entra en bucle de reinicios y `/tech-debt/fix/config` dice que keyproxy no responde. El host necesita el mismo `KEYPROXY_ADMIN_TOKEN` que el compose.
- [ ] **Step 2: Repos de ejemplo.** El autor ejecuta `python tools/make_demo_repos.py --push` (acción hacia fuera, solo con su confirmación) y añade los dos repos a `TECH_DEBT_FIX_ALLOWLIST`.
- [ ] **Step 3: Ejecución real de principio a fin** sobre `senior-cleanup-demo-py`. Criterio: PR con un commit por lote automático, el aviso de revisión humana arriba, las propuestas de confirmación en `<details>` y, si el test `test_coupon_vip_member` arreglado se pone en rojo, el bug del cupón listado como posible bug. Se graba para el portfolio.
- [ ] **Step 4: `security-audit` en modo guía** sobre `fix/`, `sandbox/` y `docker-compose.sandbox.yml`, y `/code-review` nivel medio. Corregir lo que salga.
- [ ] **Step 5: Suite completa** (cierre de feature grande): `.venv/Scripts/python -m pytest -q` → PASS.
- [ ] **Step 6: Commit** `docs(tech-debt): Fase 3 en local, requisitos y riesgos asumidos`, y después `superpowers:finishing-a-development-branch`.

**Resultados de la Fase A (2026-12-01):**
- Imagen `tech-debt-sandbox:latest` reconstruida (`b461427c5600`, 1,14 GB en disco); su `SKILL.md` coincide por hash con el del repo.
- README (Step 1) en `6402b5f0`, con Linux como no soportado (Docker Desktop en Windows es el entorno de referencia).
- `security-audit` (modo guía) y `/code-review` nivel medio (Step 4), corregidos en `b35ace39`:
  - ALTO: un symlink relativo en `/out` hacía que el host leyera un archivo de fuera y lo pegara en la descripción del PR (reproducido con Docker Desktop). Ahora se rechazan enlaces, junctions, hard links, archivos especiales y archivos de más de 1 MB, y `/out` no se monta en `install`.
  - ALTO: el tope de keyproxy no frenaba peticiones concurrentes (10 de 10 pasaban con tope de 2 USD) ni fijaba el modelo. Ahora solo admite `KEYPROXY_MODELS`, las peticiones cobradas van de una en una y un stream cortado cuenta como `max_tokens`.
  - Menores: semáforo sin liberar si fallaba el hilo, modo de los parches buscado como texto, dependencias contadas en el límite de 1 GB, título del PR sin plural.
  - Descartado: el borrado del directorio temporal no sigue symlinks del contenedor (probado).
- Suite completa (Step 5): 1309 pasados, 16 saltados (tests contra la API real de `taller_mecanico`), 0 fallados.

**Resultados de la Fase B (2026-12-01 y 2026-12-02):**
- Repos de ejemplo (Step 2): sin re-push; el generador no cambiaba desde el 27-11 y los repos se subieron el 30-11.
- Ejecución real (Step 3) sobre `LanderIglesias/senior-cleanup-demo-py` @ `73ed74d`, lanzada a mano con `run_fix` y las dependencias reales (dos veces en seco, sin push ni PR, y el resto con PR). PR definitivo: **#3**, rama `senior-cleanup/73ed74d`, 3 lotes automáticos en 3 commits (+14/−7), 7 hallazgos arreglados, 8 propuestas en `<details>`, y el bug del cupón VIP20 en "Posibles bugs destapados". Los PR #1 y #2 se cerraron con un comentario y sin fusionar.
- Gasto del agente según keyproxy: 0,28 + 0,29 + 0,25 + 0,33 + 0,28 = 1,43 USD, más los análisis. En la consola de Anthropic solo aparece Sonnet: Haiku sale de `KEYPROXY_MODELS`.
- El bug 4 no volvió en ninguna de las cinco ejecuciones que llegaron al agente: el cruce de parches con `progress.json` pasó siempre.
- Lo que salió y se corrigió:
  - `279e907f`: el agente copió el secreto sembrado entero en el diff de una propuesta y gitleaks bloqueó el PR completo (falló cerrado). Ahora cada propuesta pasa por gitleaks y la que da positivo se sustituye por una frase fija; la skill pide `<REDACTED>`. En las ejecuciones siguientes el modelo ya escribió `<REDACTED>`.
  - `b1071daf`: un lote parcial contaba como arreglados los hallazgos descartados con test rojo (8 en vez de 7) y el posible bug solo salía en la nota del lote. Los ejemplos de la skill usan ya los nombres de familia del informe.
  - `f03d2ee1` (Fase 1): la revisión con IA repetía en la familia 8 hallazgos de las herramientas; penalizaban dos veces la nota y el PR salía con 16 propuestas. Se descarta el hallazgo del LLM que solapa con uno de herramienta; la familia 5 queda fuera (límite en el README).
  - `82710cb3`: `test_fix_network.py` recreaba el keyproxy del usuario con credenciales de prueba en cada commit (403 en `/reset`).
  - Plurales ("1 vulnerabilidades", "1 hallazgos") corregidos en el analizador y la skill; se verán en el próximo PR.
- Pendiente para la revisión final: si keyproxy rechaza el token, `run_fix` acaba en un 500 genérico. Desde la demo no pasa (`/fix/config` lo comprueba antes), pero el mensaje podría ser claro. Resuelto en la revisión final: 503 con un mensaje que nombra `KEYPROXY_ADMIN_TOKEN`.

### Revisión final (2026-12-02)

`/code-review` medio sobre `4648e39f..ab843b9c`. Seis hallazgos, todos corregidos con su test (en rojo antes del arreglo):

- keyproxy: si el cliente cortaba a mitad de stream, el `await resp.aclose()` del `finally` se cancelaba y se saltaba el cobro y la liberación del turno (las siguientes peticiones daban 429 hasta el `/reset`). Ahora se cobra y se libera antes del `await`.
- `run_fix`: si la fase `agent` no termina (timeout o cancelación), se cobra la reserva entera; `/usage` podía leerse antes de que keyproxy sumara la petición en vuelo. Cambia la decisión anterior de cobrar `keyproxy_usage()` al cancelar.
- `keyproxy_reset` fallido → 503 claro en vez del 500 genérico.
- Propuestas con nombre no ASCII (`².md`) ya no rompen la ejecución; el resumen cuenta los lotes por commits, no por ids de `progress.json` fuera del plan; el recuento de un lote parcial no baja de 0.
- `validate_patches` rechaza parches que modifican un symlink o submódulo que ya existe (no dejan línea de modo en `--summary`).
- 7º, CI de `main` en rojo en `ab843b9c` (9 tests, solo en Linux; en Windows pasaban): `git am --abort` sin identidad fallaba en un host sin `user.email` y dejaba `rebase-apply` (arreglado en `apply_patches`); los tests de `make_demo_repos` dependían de la identidad git global del usuario (fixture con `GIT_AUTHOR_*`/`GIT_COMMITTER_*`); los tests de modo ejecutable no cambiaban el modo en disco y en Linux (`core.fileMode=true`) `add -A` lo deshacía. Verificado con la suite completa en un contenedor `python:3.12` con los mismos escáneres que la CI.
