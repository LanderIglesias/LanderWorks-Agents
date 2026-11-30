# Tech Debt Agent v2 — Fase 3: modo PR en local

Fecha: 2026-11-26 · Fase 1: `docs/superpowers/specs/2026-11-12-tech-debt-agent-v2-design.md` · Fase 2: `docs/superpowers/specs/2026-11-17-tech-debt-agent-fase2-skill-design.md` · Código: `backend/agents/tech_debt_agent/`, `tools/skills/senior-cleanup/`

## Intención

La fase 1 audita y la fase 2 arregla en el terminal del desarrollador. La fase 3 cierra el ciclo desde la demo web: un botón que, para un repo de una lista cerrada, ejecuta senior-cleanup dentro de un contenedor desechable y termina en un PR real en GitHub.

Es una pieza de portfolio. Corre solo en local, en la máquina del autor, y se enseña con un vídeo o un GIF. El despliegue público queda descartado: desde el 2026-10-30 no hay hosting en AWS, y exponer en internet un servicio que ejecuta código y escribe en GitHub no compensa para una demo.

## Objetivos

- Endpoint SSE que recibe la URL de un repo de la lista permitida y emite el progreso hasta devolver la URL del PR.
- Ejecutar la skill senior-cleanup sin cambios en su lógica, en modo no interactivo, dentro de un contenedor aislado y desechable.
- Ningún secreto entra en el contenedor: ni el token de GitHub ni la clave de Anthropic. El contenedor devuelve parches; el host los valida, los escanea con gitleaks, los aplica en su propio clon, hace push y abre el PR. Las llamadas a Claude pasan por un `keyproxy` que añade la clave fuera del contenedor.
- El PR solo lleva los commits de los lotes automáticos, uno por lote. Los lotes de confirmación van como propuestas en la descripción del PR.
- Gasto de Claude acotado entre ejecuciones con el `CostGuard` existente, y dentro de cada ejecución con un tope duro en el `keyproxy`.

## No-objetivos

- Despliegue público, repos privados o repos fuera de la lista.
- Aplicar lotes de confirmación (secretos, CVEs, SQL, monolitos). Van como propuesta.
- Interacción a mitad de ejecución (pausar y esperar un clic).
- Fusionar el PR. Lo revisa y fusiona el humano.
- Rediseño visual de la demo. Solo se añade un botón y su panel de progreso.

## Anti-objetivos (sería un fracaso aunque funcione)

- Que el token de GitHub o la clave de Anthropic sean legibles desde el contenedor, o queden en disco, en argv o en logs.
- Que el código del repo o de sus dependencias pueda sacar datos por la red mientras corre junto a Claude.
- Que un PR se presente como seguro porque los tests pasan.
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
- Contenedor desechable. Ningún secreto entra (ver punto 1 abajo); el contenedor devuelve parches y el host los sube.
- Reglas fijas para el modo no interactivo (sección "Modo headless de la skill").
- gitleaks sobre lo que se va a subir, en el host, antes del push.
- README: se corrige la contradicción entre "Pending" y "Out of scope".
- Revisión de seguridad del diseño (2026-11-26), puntos 1 a 11 aprobados (2026-11-27):
  1. La clave de Anthropic no entra en el contenedor: `keyproxy` la añade fuera y pone el tope de gasto por ejecución. Sustituye a la decisión anterior de meter la clave dentro.
  2. Dos fases con redes distintas: instalación (solo registros de paquetes, sin clave) y trabajo de Claude (solo `keyproxy`).
  3. Se comprueba que el sandbox no llega a servicios del host; si llega, se documenta como límite (el punto 8 bloquea el API y Postgres exige credenciales que el contenedor no tiene).
  4. Filtros del proxy anclados, con denegación por defecto y sin CONNECT a IPs.
  5. Validación de parches con `git apply --numstat --summary`, sin regex; se rechazan submódulos, `.gitmodules`, `.gitattributes` y cambios de modo; rutas comparadas sin mayúsculas.
  6. Hooks desactivados con una carpeta vacía, no `/dev/null`; probado en Windows.
  7. Push solo a `refs/heads/senior-cleanup/…`, sin `--force` ni sobrescribir; `main` protegida en los repos de ejemplo desde su creación.
  8. El router de fix rechaza `Host` y `Origin` que no sean locales; uvicorn escucha en `127.0.0.1`.
  9. Vigilante de tamaño de `/work`; si se pasa, `docker kill`.
  10. La descripción del PR dice que los tests en verde no garantizan que el código sea seguro y que la revisión humana es el control final.
  11. Los `stderr` de git y de GitHub se recortan y se limpian de credenciales antes de ir por el SSE.
- Si las comprobaciones de los puntos 3 y 6 fallan en Windows, se documenta el límite en el README.

## Flujo

```
demo (botón "Abrir PR")
  │ POST /tech-debt/fix/stream {url}
  ▼
host (API en uvicorn, 127.0.0.1, fuera de docker-compose)
  1. Host/Origin locales, modo PR activado, repo en la lista  ─ no → 403 / 404 / 403
  2. semáforo: una ejecución a la vez                          ─ ocupado → 503
  3. CostGuard de fix: reserve                                 ─ límite → 429
  4. análisis de la fase 1 (reutiliza _analyze, con su caché por head_sha) → report.json
  5. clon prístino en tmp (repo_fetcher.clone_repo); HEAD == report.head_sha o error
  6. copia de trabajo = otra copia del clon → se monta en los contenedores
  7a. docker run fase "install"  ── red tech-debt-install ── egress-proxy (registros de paquetes)
        instala dependencias en /work/.deps; sin clave de nada
  7b. docker run fase "agent"    ── red tech-debt-agent ── keyproxy ── api.anthropic.com
        claude -p "/senior-cleanup /input/report.json --headless"
        al terminar: git format-patch <base>..HEAD → /out/patches
                     plan.json, progress.json, proposals/*.md → /out
  8. host: valida parches con git (rutas, modos, .github/, .git*, submódulos, binarios)
  9. host: git am en el clon prístino, hooks apuntando a una carpeta vacía
 10. host: gitleaks sobre base..HEAD y sobre el texto de la descripción del PR
 11. host: push a refs/heads/senior-cleanup/<…> con el token (solo en el entorno de git)
 12. host: POST /repos/{o}/{r}/pulls → URL del PR
 13. CostGuard: settle con el coste que cuenta keyproxy; limpieza de tmp y contenedores
  │ SSE: {step, message, progress} … {"step":"done","pr_url":…}
```

Si tras el paso 7b no hay ningún commit (sin tests, o todos los lotes automáticos revertidos o no localizados), no se abre PR: el evento final es `{"step":"done","pr_url":null,"summary":…}` y la demo enseña el resumen y las propuestas. **Cambio sobre lo pedido:** el usuario pidió que, sin tests, todo fuera a la descripción del PR; un PR sin commits no se puede crear en GitHub, así que en ese caso no hay PR.

## Modo headless de la skill

Nuevo apartado al final de `tools/skills/senior-cleanup/SKILL.md`. Se activa si `$ARGUMENTS` termina en `--headless` (la ruta del informe es lo anterior). Con `--headless` no se usa `AskUserQuestion` y cada momento se resuelve así:

| Momento | Regla headless |
|---|---|
| `Empezar` | "Sí, todo", pero sin editar nada en los lotes con confirmación: los automáticos se aplican y después cada lote con confirmación sigue la regla de `Lote N/M`. Ningún lote queda `pending`. |
| `Tests` (sin comando detectado, o la línea base da `collect_error` o `timed_out`) | "No hay tests": todos los lotes pasan a confirmación, así que no hay commits ni PR. El `tail` de la línea base se guarda en la `note` para el resumen. |
| Línea base con `opaque_red` | Igual que en local: todos los lotes pasan a confirmación. |
| `Lote N/M` (confirmación) | No se aplica y no se edita ningún archivo. Lee los archivos de los hallazgos del lote (no te quedes en el `why` y el `fix` del informe) y escribe en `/out/proposals/<N>.md` lo mismo que el paso 4 enseñaría: el texto (qué pasa, lo que propones, lo que tendrá que hacer el usuario) y el cambio exacto en un bloque con la etiqueta `diff`, en formato unificado, con cabeceras `--- a/` y `+++ b/`, hunks `@@` y líneas de contexto, `-` y `+`, todos los archivos del lote en el mismo bloque. Los secretos se cortan con `…`, nunca completos. Después, `mark N skipped --note "<propuesta en una línea>"`. |
| `Test rojo` | "Descartar el cambio": `plan.py revert`, `mark N skipped --note "test rojo: <id> · <motivo>"`. El host lo lista en el PR como posible bug. Si otros arreglos del mismo lote pasan los tests, commitea solo esos y usa `mark N applied --note "parcial: … · test rojo: <id> · <motivo>"`: `skipped` solo cuando el lote no deja commit. |
| `Retomar` | No aplica: el contenedor siempre empieza de cero. Si `check` devuelve `resume_available`, es un error. |
| `Confirmar` (borrar rama) | No aplica. |
| Errores de `check` | Se imprime el mensaje y se termina con código distinto de 0. |

Lo que no cambia: lotes automáticos, verificación con tests, un commit por lote, la regla de confianza y la lista de prohibidos (sin push ni PR: eso lo hace el host). Al terminar, el resumen final del paso 5 se imprime igual; el host no lo usa para la descripción del PR (la construye con `plan.json` y `progress.json`, que son datos estructurados).

La skill local (sin `--headless`) se comporta exactamente igual que hoy.

## Contenedores

`backend/agents/tech_debt_agent/sandbox/`:

- `Dockerfile` del sandbox: base `python:3.12-slim`, Node LTS, `git` y Claude Code instalado con npm a una versión fija. Usuario no root `cleanup` (UID fijo). La skill se copia a `/home/cleanup/.claude/skills/senior-cleanup/`.
- `entrypoint.sh` con dos modos, uno por fase.

**Fase `install`** (`entrypoint.sh install`):
- Red `tech-debt-install`, con salida solo por `egress-proxy`.
- Instala en `/work/.deps` (excluido con `.git/info/exclude` para que el árbol siga limpio): `pip install --target` de `requirements*.txt` o del `pyproject.toml`, y `npm ci` si hay `package-lock.json` (`npm install` si no). Tiempo máximo de 5 min.
- Sin ninguna variable con secretos. Si la instalación falla, se sigue y será la línea base de tests la que lo detecte.

**Fase `agent`** (`entrypoint.sh agent`):
- Red `tech-debt-agent`, cuyo único destino es `keyproxy`.
- Variables: `ANTHROPIC_BASE_URL=http://keyproxy:8080`, `ANTHROPIC_API_KEY=sandbox-dummy` (valor ficticio que Claude Code necesita para arrancar), `PYTHONPATH`/`NODE_PATH`/`PATH` hacia `/work/.deps`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1`.
- Registra el SHA base, ejecuta `claude -p "/senior-cleanup /input/report.json --headless"` con `--output-format json`, el modelo `claude-sonnet-5-5`, `--max-turns` y permisos omitidos (el contenedor es el límite de seguridad). Después escribe `git format-patch <base>..HEAD -o /out/patches`, copia `plan.json` y `progress.json` desde `<git-dir>/senior-cleanup/` a `/out` y guarda la salida JSON de Claude en `/out/claude.json`.
- Los tests del repo se ejecutan en esta fase, sin salida a internet: solo llegan a `keyproxy`, que solo acepta rutas de la API de mensajes.

El informe se monta aparte, en `/input/report.json` (solo lectura). Dentro de `/work` dejaría el árbol sucio y `plan.py check` abortaría con `dirty_tree`.

`docker run` lo construye una función pura del host (testeable) con:

- `--rm`, `--user cleanup`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit 512`, `--memory 2g`, `--cpus 2`.
- `--network` con la red de la fase. Nunca `--privileged`, nunca el socket de Docker, nunca la red del host.
- Montajes: la copia de trabajo en `/work` (lectura y escritura), el informe en `/input` (solo lectura, solo en `agent`) y un directorio vacío en `/out`. Nada más del host.
- Ninguna variable con un valor real de secreto. El test lo comprueba buscando el token y la clave reales en los argumentos.
- Tiempo máximo: 5 min `install` y 20 min `agent`, controlados por el host. Al vencer, si el cliente SSE se desconecta o si el vigilante de tamaño de `/work` pasa de 1 GB, `docker kill`.

## Red

Dos redes internas de Docker (`internal: true`) y dos proxies, en `docker-compose.sandbox.yml` (aparte del compose principal). Los contenedores de trabajo los lanza el host con `docker run`.

**`egress-proxy`** (tinyproxy), en `tech-debt-install` y en la red por defecto. Solo `CONNECT`, con `FilterDefaultDeny Yes` y filtros anclados (`^pypi\.org$`, `^files\.pythonhosted\.org$`, `^registry\.npmjs\.org$`). Rechaza CONNECT a direcciones IP. `files.pythonhosted.org` es necesario porque pip descarga de ahí.

**`keyproxy`** (servicio propio, Python con la biblioteca estándar y `httpx`, que ya es dependencia), en `tech-debt-agent` y en la red por defecto:
- Escucha HTTP en `:8080` dentro de la red interna. Solo reenvía `POST /v1/messages` (y `/v1/messages/count_tokens` si Claude Code lo usa) a `https://api.anthropic.com`, añadiendo `x-api-key` con la clave real. Cualquier otra ruta, 403.
- Quita del reenvío la cabecera `x-api-key` o `authorization` que llegue del contenedor.
- Cuenta el coste de cada respuesta con `usage` y la tabla de precios del modelo fijado (leída de la configuración, no inventada). Con streaming, lo lee del evento final. Al superar el máximo de la ejecución, responde 429 a las siguientes peticiones.
- Expone el total en un endpoint solo accesible desde el host (puerto publicado en `127.0.0.1`), que el host consulta para el `settle`. Se reinicia el contador al empezar cada ejecución (una ejecución a la vez, por el semáforo).
- La clave real le llega por variable de entorno desde el host al arrancar el compose; nunca a los contenedores de trabajo.

**Comprobación de host (punto 3):** el test de red verifica desde ambas redes que `host.docker.internal:8000`, `:5432` y `:5434` no responden. Si responden en Docker Desktop, se documenta en el README como límite conocido; el API ya rechaza `Host` no locales (punto 8) y Postgres exige credenciales que los contenedores no tienen.

**Riesgo restante (va al README):** en la fase `agent`, el código del repo puede llamar a `keyproxy` y gastar tokens hasta el tope de la ejecución. No puede leer la clave ni salir a otros dominios. En la fase `install`, las dependencias ejecutan código con salida a los registros de paquetes, pero no hay ningún secreto que sacar.

## Host: parches, gitleaks, push y PR

**Separación de copias.** El host nunca ejecuta git en un directorio que un contenedor haya escrito (podría haber dejado hooks o config). Usa dos copias: la de trabajo, que se monta en los contenedores y se borra después, y el clon prístino, donde aplica los parches.

**Validación de parches** antes de aplicar. Las rutas y modos se sacan con `git apply --numstat --summary` ejecutado en el clon prístino, nunca con expresiones regulares sobre el texto. Se rechaza la ejecución entera si algún parche:
- toca una ruta fuera del repo, o cuyo primer componente, comparado sin distinguir mayúsculas, sea `.git` o `.github`;
- toca `.gitmodules` o `.gitattributes` (en cualquier carpeta);
- crea o cambia a modo `120000` (symlink) o `160000` (submódulo), o cambia el modo de cualquier archivo;
- incluye un archivo binario;
- supera 1 MB en total o 200 archivos.

`core.protectNTFS` se deja en su valor por defecto (activado en Windows).

**Aplicación:** `git -c core.hooksPath=<carpeta temporal vacía> am --3way` sobre el clon prístino, en la rama `senior-cleanup/<sha7>`. La carpeta la crea el host para cada ejecución. No se usa `/dev/null` porque en Windows no es fiable.

**gitleaks:** `gitleaks git --log-opts "<base>..HEAD"` sobre el clon prístino y `gitleaks dir` sobre el texto de la descripción del PR. Cualquier hallazgo bloquea el push y el evento final dice qué regla y qué archivo, sin el secreto.

**Push:**
- Siempre `git push origin HEAD:refs/heads/senior-cleanup/<sha7>[-<fecha>]`, sin `--force`. Si la rama existe en el remoto, se usa el sufijo con fecha y hora; nunca se sobrescribe.
- El token se pasa a ese proceso git solo por entorno (`GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_0`/`GIT_CONFIG_VALUE_0` con `http.extraHeader`), nunca en la URL, en argv ni en disco.

**PR:** `httpx` a la API REST de GitHub. Si ya hay un PR abierto desde una rama `senior-cleanup/<sha7>…`, se devuelve ese en lugar de abrir otro.

**Errores hacia el SSE:** los `stderr` de git y los cuerpos de error de GitHub se recortan a 2 000 caracteres y se pasan por un limpiador que sustituye cabeceras `Authorization`, `x-api-key`, `ghp_…`, `github_pat_…` y `sk-ant-…` por `***`. Los logs del host pasan por el mismo limpiador y nunca imprimen el entorno.

**Token:** fine-grained, con acceso solo a los repos de la lista, permisos `Contents: read and write` y `Pull requests: read and write`. Sin `Workflows`: así GitHub rechaza también desde su lado cualquier push que toque `.github/workflows`. Los repos de ejemplo nacen con `main` protegida (solo cambia con PR, también para administradores).

**Descripción del PR** (la construye el host, función pura, desde `plan.json`, `progress.json` y `proposals/`):

```
## senior-cleanup · <owner>/<repo> @ <sha7>
<N> hallazgos arreglados en <k> commits (puntuación del informe: <score>/100)

> Los tests en verde no garantizan que el código sea seguro. La revisión humana es el control final.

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

Se trunca a 60 000 caracteres (el límite de GitHub es 65 536) con un aviso. El aviso de revisión humana va siempre arriba y no se trunca.

## Coste

- **Entre ejecuciones:** otra instancia de `CostGuard` con su propia base (`TECH_DEBT_FIX_DB_PATH`), presupuesto mensual de 10 € y 5 ejecuciones al día (configurable por entorno). Antes de la fase `agent`, `reserve(2.0)` USD.
- **Dentro de una ejecución:** `keyproxy` corta con 429 al llegar a los 2 USD reservados. Es el tope duro que antes faltaba.
- **Al acabar:** `settle` con el total que cuenta `keyproxy`. Si no se puede leer, `settle` con el máximo reservado, como ya hace `_run_billed`.
- El análisis previo del paso 4 sigue pasando por el `CostGuard` de la fase 1 como hasta ahora.
- Un límite de gasto propio de la clave en la consola de Anthropic queda como red de seguridad adicional (lo configura el autor; se documenta en el README).

## Endpoint y demo

- `POST /tech-debt/fix/stream` con body `{url}`, mismo formato SSE que `/analyze/stream`. Pasos: `allowlist`, `analyze`, `clone`, `install`, `agent` (con un latido cada 15 s), `validate`, `apply`, `secrets_scan`, `push`, `pr`, `done` / `error`. Al cerrarse la conexión se cancela todo y se hace `docker kill`.
- `GET /tech-debt/fix/config` devuelve `{enabled, repos}` para que la demo pinte el botón solo en esos repos.
- **Activación:** el router de fix existe solo si `TECH_DEBT_FIX_ENABLED=1`, `GITHUB_FIX_TOKEN` y `TECH_DEBT_FIX_ALLOWLIST` (`owner/repo,owner/repo`) están definidos, `docker` responde y `keyproxy` está levantado. El host no lee `ANTHROPIC_API_KEY`: solo la recibe `keyproxy` desde el compose del sandbox, y el host comprueba que `keyproxy` responde. Si no, `/fix/*` devuelve 404 y la demo no enseña el botón.
- **Host y Origin (punto 8):** el router de fix rechaza con 403 toda petición cuyo `Host` no sea `localhost:<puerto>` o `127.0.0.1:<puerto>`, y toda petición con `Origin` distinto de esos mismos orígenes. Así no se puede llamar desde otra web con DNS rebinding.
- La lista compara `owner/repo` en minúsculas tras `normalize_github_url`.
- Rate limit con el `limiter` existente.
- **Requisito de ejecución:** el API corre en el host (`uvicorn backend.main:app --host 127.0.0.1`), no en el servicio `api` de docker-compose. Lanzar contenedores desde dentro exige montar el socket de Docker, que equivale a root en el host. Si se detecta que corre dentro de un contenedor (`/.dockerenv`), el modo PR queda desactivado.

## Repos de ejemplo

Los genera `tools/make_demo_repos.py` (biblioteca estándar y `gh`). Por defecto solo escribe los repos en una carpeta local (`--out`); con `--push` los crea como públicos en la cuenta de `gh` y protege `main` (PR obligatorio, también para administradores, sin aprobaciones mínimas para que el autor pueda fusionar solo). No sobrescribe un repo que ya exista.

1. **Python con pytest:** prints sueltos, `except: pass`, error expuesto en una respuesta, test sin asserts, `assert True`, SQL con un parámetro interpolado, un secreto falso, una dependencia fijada con CVE conocido y una función monolítica.
2. **JS con `node --test`** (sin dependencias, para que la instalación sea trivial): `console.log`, `debugger`, `catch {}` vacío, error expuesto con `res.json({error: err.message})`, test sin asserts y un secreto falso.

El secreto falso sigue el patrón genérico de gitleaks, no el de ningún proveedor real, para que la protección de push de GitHub no lo bloquee. Familia 3 en JS no se siembra: sin lockfile no se analiza, y generar un lockfile exige instalar.

## Tests

Sin frameworks nuevos; pytest, que el proyecto ya usa. Archivos bajo `tests/tech_debt_agent/`:

- `test_fix_allowlist.py`: variantes de URL, mayúsculas, repo fuera de la lista (403), modo desactivado (404), `Host` u `Origin` no locales (403).
- `test_fix_docker_args.py`: la función que construye `docker run` incluye `--cap-drop ALL`, la red correcta de cada fase, usuario no root y límites; no incluye `--privileged`, el socket de Docker ni los valores reales del token o la clave.
- `test_fix_patches.py`: se rechazan parches con rutas fuera del repo, bajo `.git/`, `.GIT/`, `.github/`, `.gitmodules`, `.gitattributes`, symlinks, submódulos, cambios de modo y binarios; un parche válido se aplica y un hook plantado en la copia de trabajo no se ejecuta. Se ejecuta en Windows.
- `test_fix_secrets_gate.py`: un commit con un secreto falso bloquea el push; usa el binario gitleaks que ya usa la fase 1.
- `test_fix_pr_body.py`: descripción a partir de `plan.json` y `progress.json` de ejemplo; el aviso de revisión humana siempre presente; truncado; ningún secreto completo.
- `test_fix_scrub.py`: el limpiador quita tokens y cabeceras de `stderr` de ejemplo.
- `test_keyproxy.py`: rechaza rutas que no sean de mensajes, quita la cabecera de clave entrante, añade la real, suma el coste con `usage` y responde 429 al pasar el tope. Con un servidor falso en lugar de la API de Anthropic.
- `test_fix_stream.py`: secuencia SSE con los contenedores y GitHub sustituidos por dobles (ocupado → 503, presupuesto → 429, sin commits → `pr_url: null`, desconexión → kill).
- `test_fix_network.py` (marcado, solo con Docker): desde `tech-debt-install`, `pypi.org` responde y `example.com` y una IP no; desde `tech-debt-agent`, solo `keyproxy` responde; desde ambas, `host.docker.internal:8000`, `:5432` y `:5434` no responden (si responden, el test falla y se documenta el límite).
- `test_make_demo_repos.py`: el script genera los dos repos en una carpeta temporal y los escáneres de la fase 1 encuentran cada deuda sembrada; sin `--push` no llama a `gh`.
- Tests de los scripts de la fase 2 (`plan.py`, `run_tests.py`): se vuelven a ejecutar porque cambia el SKILL.md.
- Manual, de principio a fin: el repo de ejemplo Python termina en un PR con commits por lote y propuestas en la descripción. Es la grabación del vídeo.

La revisión de seguridad de este diseño está hecha (2026-11-26). La fase de código vuelve a pasar `security-audit` en modo guía sobre el código real antes de darla por terminada.

## README

- `README_tech_debt_agent.md`: "Pending" y "Out of scope" se sustituyen por una sección "Phase 3: PR mode (local only)" que dice, traducido al inglés como el resto del README: "La Fase 3 (creación de PRs en la web) está diseñada para ejecutarse en local con una lista de repos permitidos. El despliegue público queda fuera de alcance." Incluye requisitos (Docker, API en el host, variables, compose del sandbox), la configuración del token, el límite de gasto en la consola de Anthropic, los riesgos restantes de "Red" y los límites que hayan dado las comprobaciones de los puntos 3 y 6.
- `tools/skills/senior-cleanup/README.md`: una línea sobre el modo `--headless` y que lo usa la fase 3.

## Lo que se deja al constructor

- Versión fija de Claude Code y de la imagen base; comprobar el nombre exacto de los flags del modo no interactivo y si Claude Code respeta `ANTHROPIC_BASE_URL` con HTTP plano dentro de la red interna.
- Configuración concreta de tinyproxy.
- Tabla de precios del modelo para `keyproxy`, sacada de la documentación oficial en el momento de implementarlo.
- Formato exacto de los eventos de latido y textos de la demo, siguiendo el estilo actual.
