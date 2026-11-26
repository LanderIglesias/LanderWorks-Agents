# Tech Debt Agent v2 — Fase 3: modo PR en local

Fecha: 2026-11-26 · Fase 1: `docs/superpowers/specs/2026-11-12-tech-debt-agent-v2-design.md` · Fase 2: `docs/superpowers/specs/2026-11-17-tech-debt-agent-fase2-skill-design.md` · Código: `backend/agents/tech_debt_agent/`, `tools/skills/senior-cleanup/`

## Intención

La fase 1 audita y la fase 2 arregla en el terminal del desarrollador. La fase 3 cierra el ciclo desde la demo web: un botón que, para un repo de una lista cerrada, ejecuta senior-cleanup dentro de un contenedor desechable y termina en un PR real en GitHub.

Es una pieza de portfolio. Corre solo en local, en la máquina del autor, y se enseña con un vídeo o un GIF. El despliegue público queda descartado: desde el 2026-10-30 no hay hosting en AWS, y exponer en internet un servicio que ejecuta código y escribe en GitHub no compensa para una demo.

## Objetivos

- Endpoint SSE que recibe la URL de un repo de la lista permitida y emite el progreso hasta devolver la URL del PR.
- Ejecutar la skill senior-cleanup sin cambios en su lógica, en modo no interactivo, dentro de un contenedor aislado y desechable.
- El token de GitHub no entra nunca en el contenedor. El contenedor devuelve parches; el host los valida, los escanea con gitleaks, los aplica en su propio clon, hace push y abre el PR.
- El PR solo lleva los commits de los lotes automáticos, uno por lote. Los lotes de confirmación van como propuestas en la descripción del PR.
- Gasto de Claude acotado con el `CostGuard` existente.

## No-objetivos

- Despliegue público, repos privados o repos fuera de la lista.
- Aplicar lotes de confirmación (secretos, CVEs, SQL, monolitos). Van como propuesta.
- Interacción a mitad de ejecución (pausar y esperar un clic).
- Fusionar el PR. Lo revisa y fusiona el humano.
- Rediseño visual de la demo. Solo se añade un botón y su panel de progreso.

## Anti-objetivos (sería un fracaso aunque funcione)

- Que el token de GitHub sea legible desde el contenedor o quede en disco, en argv o en logs.
- Que el host ejecute algo que el contenedor ha escrito: hooks de git, scripts, config de git.
- Que se suba un secreto a GitHub, en el código o en la descripción del PR.
- Que se abra un PR en un repo que no está en la lista.
- Que un PR toque `.github/` (workflows que se ejecutarían en CI con los secretos del repo).
- Duplicar la lógica de la fase 2 en el host o en otro prompt.

## Approaches

Decididos con el usuario en la conversación del 2026-11-26.

**A dónde van los PRs:**
- **A. Lista de repos permitidos (elegida).** Token de GitHub de permisos granulares con acceso solo a 2 o 3 repos de ejemplo del autor. Simple, seguro y suficiente para el portfolio.
- B. Fork en la cuenta del autor y enlace a la vista de comparación. No escribe en repos ajenos, pero acumula forks.
- C. GitHub App instalada por el dueño del repo. Lo correcto para un producto, pero necesita un servidor público para los webhooks.

**Qué pasa con los lotes de confirmación:**
- **A. Solo lotes automáticos en el PR, los de confirmación como propuestas en la descripción (elegida).** Mantiene la filosofía de la fase 2 y deja un PR limpio de revisar.
- B. Aplicar todos y que la revisión del PR haga de confirmación. Descartada: cambia código delicado sin revisión previa (anti-objetivo).
- C. La demo pausa en cada lote. Descartada: comunicación en los dos sentidos entre web y contenedor, demasiada complejidad para una demo.

**Cómo se ejecuta la skill:** Claude Code en modo no interactivo (`claude -p`) dentro del contenedor, con el SKILL.md instalado como skill. Se descarta reimplementar el flujo en el host con el Agent SDK: duplicaría la lógica de la fase 2.

## Decisiones tomadas con el usuario

- Opción A en los dos ejes de arriba.
- Corre en local. El despliegue público se documenta como descartado.
- Contenedor desechable. El token de GitHub nunca entra; el contenedor devuelve parches y el host los sube.
- Reglas fijas para el modo no interactivo (sección "Modo headless de la skill").
- La clave de Anthropic sí entra en el contenedor, con el gasto limitado por el `CostGuard`.
- Red: proxy con lista de dominios si es fácil (lo es, ver "Red"); el riesgo restante se documenta como asumido en el README.
- gitleaks sobre lo que se va a subir, en el host, antes del push.
- README: se corrige la contradicción entre "Pending" y "Out of scope".

## Flujo

```
demo (botón "Abrir PR")
  │ POST /tech-debt/fix/stream {url}
  ▼
host (API en uvicorn, fuera de docker-compose)
  1. modo PR activado + repo en la lista            ─ no → 404 / 403
  2. semáforo: una ejecución a la vez                ─ ocupado → 503
  3. CostGuard de fix: reserve                       ─ límite → 429
  4. análisis de la fase 1 (reutiliza _analyze, con su caché por head_sha) → report.json
  5. clon prístino en tmp (repo_fetcher.clone_repo); HEAD == report.head_sha o error
  6. copia de trabajo = otra copia del clon → se monta en el contenedor
  7. docker run (sandbox) ── red interna ── proxy (lista de dominios)
        entrypoint: instala dependencias, luego
                    claude -p "/senior-cleanup /input/report.json --headless"
        al terminar: git format-patch <base>..HEAD → /out/patches
                     plan.json, progress.json, proposals/*.md → /out
  8. host: valida parches (rutas, .github/, binarios, symlinks)
  9. host: git am en el clon prístino, con hooks desactivados
 10. host: gitleaks sobre base..HEAD y sobre el texto de la descripción del PR
 11. host: push de la rama con el token (solo en el entorno del proceso git)
 12. host: POST /repos/{o}/{r}/pulls → URL del PR
 13. CostGuard: settle con el coste real; limpieza de tmp y del contenedor
  │ SSE: {step, message, progress} … {"step":"done","pr_url":…}
```

Si tras el paso 7 no hay ningún commit (sin tests, o todos los lotes automáticos revertidos o no localizados), no se abre PR: el evento final es `{"step":"done","pr_url":null,"summary":…}` y la demo enseña el resumen y las propuestas. **Cambio sobre lo pedido:** el usuario pidió que, sin tests, todo fuera a la descripción del PR; un PR sin commits no se puede crear en GitHub, así que en ese caso no hay PR.

## Modo headless de la skill

Nuevo apartado al final de `tools/skills/senior-cleanup/SKILL.md`. Se activa si `$ARGUMENTS` termina en `--headless` (la ruta del informe es lo anterior). Con `--headless` no se usa `AskUserQuestion` y cada momento se resuelve así:

| Momento | Regla headless |
|---|---|
| `Empezar` | "Solo automático". |
| `Tests` (sin comando detectado, o la línea base da `collect_error` o `timed_out`) | "No hay tests": todos los lotes pasan a confirmación, así que no hay commits ni PR. El `tail` de la línea base se guarda en la `note` para el resumen. |
| Línea base con `opaque_red` | Igual que en local: todos los lotes pasan a confirmación. |
| `Lote N/M` (confirmación) | No se aplica. Se escribe la propuesta (texto del paso 4 y diff) en `/out/proposals/<N>.md` y `mark N skipped --note "<propuesta en una línea>"`. |
| `Test rojo` | "Descartar el cambio": `plan.py revert`, `mark N skipped --note "test rojo: <id> · <motivo>"`. El host lo lista en el PR como posible bug. |
| `Retomar` | No aplica: el contenedor siempre empieza de cero. Si `check` devuelve `resume_available`, es un error. |
| `Confirmar` (borrar rama) | No aplica. |
| Errores de `check` | Se imprime el mensaje y se termina con código distinto de 0. |

Lo que no cambia: lotes automáticos, verificación con tests, un commit por lote, la regla de confianza y la lista de prohibidos (sin push ni PR: eso lo hace el host). Al terminar, el resumen final del paso 5 se imprime igual; el host no lo usa para la descripción del PR (la construye con `plan.json` y `progress.json`, que son datos estructurados).

La skill local (sin `--headless`) se comporta exactamente igual que hoy.

## Contenedor sandbox

`backend/agents/tech_debt_agent/sandbox/Dockerfile`:

- Base `python:3.12-slim`, más Node LTS, `git` y Claude Code instalado con npm a una versión fija.
- Usuario no root `cleanup` (UID fijo). La skill se copia a `/home/cleanup/.claude/skills/senior-cleanup/`.
- El informe se monta aparte, en `/input/report.json` (solo lectura). Dentro de `/work` dejaría el árbol sucio y `plan.py check` abortaría con `dirty_tree`.
- `entrypoint.sh`: primero instala las dependencias del repo, porque la skill da por hecho un entorno listo y aquí no lo hay: `pip install` de `requirements*.txt` o del `pyproject.toml`, y `npm ci` si hay `package-lock.json` (`npm install` si no), con un tiempo máximo de 5 min. Si la instalación falla, se sigue y será la línea base de tests la que lo detecte. Después registra el SHA base y ejecuta `claude -p "/senior-cleanup /input/report.json --headless"` con `--output-format json`, el modelo `claude-sonnet-5-5`, `--max-turns` y permisos omitidos (el contenedor es el límite de seguridad), y después escribe `git format-patch <base>..HEAD -o /out/patches`, copia `plan.json` y `progress.json` desde `<git-dir>/senior-cleanup/` a `/out` y guarda el JSON de salida de Claude (incluye el coste) en `/out/claude.json`.
- Variables: `ANTHROPIC_API_KEY`, `HTTPS_PROXY`/`HTTP_PROXY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1`. Ningún token de GitHub.

`docker run` lo construye una función pura del host (testeable) con:

- `--rm`, `--user cleanup`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit 512`, `--memory 2g`, `--cpus 2`.
- `--network tech-debt-sandbox` (red interna, sin salida salvo el proxy).
- Montajes: la copia de trabajo en `/work` (lectura y escritura), el informe en `/input` (solo lectura) y un directorio vacío en `/out`. Nada más del host.
- Tiempo máximo de 20 min, controlado por el host: al vencer, o si el cliente SSE se desconecta, `docker kill`.

## Red

Proxy `tinyproxy` en su propio contenedor, conectado a la red interna `tech-debt-sandbox` (`internal: true`) y a la red por defecto. Solo permite `CONNECT` a:

- `api.anthropic.com`
- `pypi.org`, `files.pythonhosted.org` (pip descarga de este último; no estaba en la lista del usuario y hace falta)
- `registry.npmjs.org`

Se define en un `docker-compose.sandbox.yml` aparte (red y proxy); el contenedor de trabajo lo lanza el host con `docker run`.

**Riesgo asumido (va al README):** la red está abierta a esos dominios durante todo el trabajo, también mientras corren los tests del repo, porque Claude necesita la API. El proxy filtra por dominio, no por contenido. La clave de Anthropic es legible por el código del repo que se ejecuta en el contenedor. Es aceptable porque la lista solo contiene repos del autor; no lo sería con repos ajenos.

## Host: parches, gitleaks, push y PR

**Separación de copias.** El host nunca ejecuta git en un directorio que el contenedor haya escrito (podría haber dejado hooks o config). Usa dos copias: la de trabajo, que se monta en el contenedor y se borra después, y el clon prístino, donde aplica los parches.

**Validación de parches** antes de aplicar. Se rechaza la ejecución entera si algún parche:
- toca una ruta fuera del repo, bajo `.git/` o bajo `.github/`;
- crea un symlink o un archivo binario;
- supera un tamaño total (1 MB) o un número de archivos (200).

**Aplicación:** `git -c core.hooksPath=/dev/null am --3way` sobre el clon prístino, en la rama `senior-cleanup/<sha7>`. Si ya existe en el remoto, se añade un sufijo con la fecha y hora.

**gitleaks:** `gitleaks git --log-opts "<base>..HEAD"` sobre el clon prístino y `gitleaks dir` sobre el texto de la descripción del PR. Cualquier hallazgo bloquea el push y el evento final dice qué regla y qué archivo, sin el secreto.

**Push:** el token se pasa a ese proceso git solo por entorno (`GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_0`/`GIT_CONFIG_VALUE_0` con `http.extraHeader`), nunca en la URL, en argv ni en disco. Los logs del host no imprimen el entorno.

**PR:** `httpx` a la API REST de GitHub. Si ya hay un PR abierto desde una rama `senior-cleanup/<sha7>`, se devuelve ese en lugar de abrir otro.

**Token:** fine-grained, con acceso solo a los repos de la lista, permisos `Contents: read and write` y `Pull requests: read and write`. Sin `Workflows`: así GitHub rechaza también desde su lado cualquier push que toque `.github/workflows`.

**Descripción del PR** (la construye el host, función pura, desde `plan.json`, `progress.json` y `proposals/`):

```
## senior-cleanup · <owner>/<repo> @ <sha7>
<N> hallazgos arreglados en <k> commits (puntuación del informe: <score>/100)

### Aplicado (lotes automáticos, tests verdes)
- Lote 1 · Basura de depuración · 18 hallazgos · <sha>
...
### Revertidos (rompían tests)
### Posibles bugs destapados (test rojo descartado)
### Propuestas que requieren revisión humana
<details><summary>[1/7] critical · Secreto expuesto · config/settings.py:12</summary> …propuesta y diff… </details>
### Fuera de este PR
No analizado / descartados / secretos solo en el historial (con el aviso de rotar)

Generado por senior-cleanup en modo headless. Nada de este PR se ha fusionado.
```

Se trunca a 60 000 caracteres (el límite de GitHub es 65 536) con un aviso.

## Coste

Otra instancia de `CostGuard` con su propia base (`TECH_DEBT_FIX_DB_PATH`), presupuesto mensual de 10 € y 5 ejecuciones al día (mi propuesta; configurable por entorno). Antes del `docker run`, `reserve(2.0)` USD. Al acabar, `settle` con `total_cost_usd` de `/out/claude.json`. Si no existe (el contenedor murió), `settle` con el máximo reservado, como ya hace `_run_billed`. El análisis previo del paso 4 sigue pasando por el `CostGuard` de la fase 1 como hasta ahora.

El `CostGuard` controla el presupuesto entre ejecuciones, no dentro de una. Dentro de una ejecución el tope lo ponen `--max-turns`, el tiempo máximo de 20 min y un límite de gasto propio de la clave en la consola de Anthropic (el límite de verdad). Si la versión fija de Claude Code admite un tope de gasto por ejecución, se usa también; hay que comprobarlo en el plan, no se da por hecho.

## Endpoint y demo

- `POST /tech-debt/fix/stream` con body `{url}`, mismo formato SSE que `/analyze/stream`. Pasos: `allowlist`, `analyze`, `clone`, `sandbox` (con un latido cada 15 s), `validate`, `apply`, `secrets_scan`, `push`, `pr`, `done` / `error`. Al cerrarse la conexión se cancela todo y se hace `docker kill`.
- `GET /tech-debt/fix/config` devuelve `{enabled, repos}` para que la demo pinte el botón solo en esos repos.
- Activación: el router de fix existe solo si `TECH_DEBT_FIX_ENABLED=1`, `GITHUB_FIX_TOKEN`, `ANTHROPIC_API_KEY` y `TECH_DEBT_FIX_ALLOWLIST` (`owner/repo,owner/repo`) están definidos y `docker` responde. Si no, `/fix/*` devuelve 404 y la demo no enseña el botón.
- La lista compara `owner/repo` en minúsculas tras `normalize_github_url`.
- Rate limit con el `limiter` existente.
- Requisito de ejecución: el API corre en el host (`uvicorn`), no en el servicio `api` de docker-compose. Lanzar contenedores desde dentro exige montar el socket de Docker, que equivale a root en el host. Si se detecta que corre dentro de un contenedor, el modo PR queda desactivado.

## Repos de ejemplo

Dos repos públicos del autor, creados y subidos por él (es una acción hacia fuera):

1. Python con pytest: prints sueltos, `except Exception: pass`, un test sin asserts, una dependencia fijada con CVE y SQL por string. Lotes automáticos y de confirmación.
2. JS/TS con un runner de tests: `console.log`, error expuesto al cliente, test fantasma.

Opcional: un tercero sin tests, para enseñar el caso "sin PR, solo propuestas".

## Tests

Sin frameworks nuevos; pytest, que el proyecto ya usa. Archivos bajo `tests/tech_debt_agent/`:

- `test_fix_allowlist.py`: variantes de URL, mayúsculas, repo fuera de la lista (403), modo desactivado (404).
- `test_fix_docker_args.py`: la función que construye `docker run` incluye `--cap-drop ALL`, `--network tech-debt-sandbox`, usuario no root y límites, y no incluye ninguna variable con el token de GitHub.
- `test_fix_patches.py`: se rechazan parches con rutas fuera del repo, bajo `.git/` o `.github/`, symlinks y binarios; un parche válido se aplica con los hooks desactivados (un hook plantado en la copia de trabajo no se ejecuta).
- `test_fix_secrets_gate.py`: un commit con un secreto falso bloquea el push; usa el binario gitleaks que ya usa la fase 1.
- `test_fix_pr_body.py`: descripción a partir de `plan.json` y `progress.json` de ejemplo; truncado; ningún secreto completo.
- `test_fix_stream.py`: secuencia SSE con el contenedor y GitHub sustituidos por dobles (ocupado → 503, presupuesto → 429, sin commits → `pr_url: null`, desconexión → kill).
- `test_fix_proxy.py` (marcado, solo con Docker): desde la red del sandbox, `pypi.org` responde y `example.com` no.
- Tests de los scripts de la fase 2 (`plan.py`, `run_tests.py`): se vuelven a ejecutar porque cambia el SKILL.md.
- Manual, de principio a fin: el repo de ejemplo 1 termina en un PR con commits por lote y propuestas en la descripción. Es la grabación del vídeo.

Seguridad: la fase de código pasa `security-audit` en modo guía (ejecución de código, token con escritura, contenido de LLM que acaba en GitHub). Esta spec todavía no ha pasado esa auditoría.

## README

- `README_tech_debt_agent.md`: "Pending" y "Out of scope" se sustituyen por una sección "Phase 3: PR mode (local only)" que dice, traducido al inglés como el resto del README: "La Fase 3 (creación de PRs en la web) está diseñada para ejecutarse en local con una lista de repos permitidos. El despliegue público queda fuera de alcance." Incluye requisitos (Docker, API en el host, variables), el riesgo de red asumido y la configuración del token.
- `tools/skills/senior-cleanup/README.md`: una línea sobre el modo `--headless` y que lo usa la fase 3.

## Lo que se deja al constructor

- Versión fija de Claude Code y de la imagen base; comprobar el nombre exacto de los flags del modo no interactivo con esa versión.
- Configuración concreta de tinyproxy.
- Formato exacto de los eventos de latido y textos de la demo, siguiendo el estilo actual.
- Cómo detectar que el API corre dentro de un contenedor.
