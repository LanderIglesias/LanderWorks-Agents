# Ledger — plan: docs/superpowers/plans/2026-12-23-handbook-rag-fase3b.md

Diseño y plan aprobados por el autor el 2026-12-23, con ejecución en la sesión y revisión independiente al final.

## Antes de empezar

- Interfaces entre tareas: 1→4 (`segments`), 3→4 (`cache.*`, `PERMISSIONS_SHA256`, `generation_params`), 4→5 y 4→6 (`create_app`, forma de `/api/ask`). Sin conflictos.
- Ruling: el ledger es este archivo versionado, como en las fases 2 y 3a, y no un `progress.md` sin versionar — coste si mal: ninguno.
- Permisos: el 503 cuando el hash del índice y el de `access.yml` cargado no coinciden es el mecanismo provisional hasta que la fase 4 construya `sync`.
- Notas del autor que amplían el plan: el test de la congelación compara el dict entero, no un subconjunto (Task 3); el 503 por permisos vuelve a 200 al reindexar (Task 4); comprobar que `**` dentro de código no se toca (Task 6); `/code-review` centrado en la regex de código, la clave de caché, la CSP y el cambio de rol (Task 7).

## Task 1: citas dentro de código

- `[n]` pegado a una palabra sin comillas invertidas sigue siendo cita: de las 413 citas generadas en la 3a, 1 iba pegada («for the year[2].») y era una cita normal. Solo se excluye el código marcado, en línea o en bloque; un bloque sin cerrar llega hasta el final.
- Comprobación con el código ya cambiado: las 390 respuestas de la 3a (35 + 35 + 320), con 20 tramos de código, dan **0 distintas** en texto, citas y negativa. Las cifras publicadas de la 3a no cambian.
- Tests RED→GREEN en `test_answer.py`.

## Task 2: `read_jsonl` y `run()`

- `read_jsonl`: dos tests RED→GREEN (corte multibyte al final, byte roto en medio).
- `run()`: seis tests. Sin congelado, el test se para tras conectar y no deja ningún archivo, tampoco `run_test.json`. Al quitar `check_frozen` de `run()` fallan dos; restaurado, pasan.
- Ruling: se añade `test_run_test_when_frozen_checks_first`, que no estaba en el plan, para fijar el orden congelado → búsqueda → generación — coste si mal: ninguno.

## Task 3: caché

- Hash de permisos (nota 2 del autor): el índice ya guardaba `permissions_sha256` con este mismo cálculo. `PERMISSIONS_SHA256` da el mismo valor (`91ca518e…`) que el congelado y que `handbook_dev`, así que no hay dos nombres ni dos algoritmos, y la 3b no invalida nada por cambiar el hash.
- Congelado (nota 3): `freeze_answers.json` está versionado y el test falla si falta. `answer_params` da el dict entero congelado, en el test y con `eval_answers freeze` contra las bases reales («Ya congelado con estos parámetros: 9fd9d22f0932»).
- Ruling: `cache.py` lee `access.PERMISSIONS_SHA256` del módulo en vez de importar el valor, para que la caché y la comprobación del 503 miren siempre el mismo — coste si mal: ninguno.
- `handbook_dev` tiene 57.571 fragmentos y los permisos actuales: no hace falta reindexar.

## Task 4: API

- `test_index_with_other_permissions_gives_503`: con otro hash en el índice, 503 aunque hubiera una respuesta guardada y sin llamar al modelo; al reindexar con los permisos cargados vuelve a 200. Hay otro test para el caso contrario: cambia el hash cargado y no el índice.
- Ruling: el 422 tiene un texto fijo. El de FastAPI repite lo recibido, y con un surrogate suelto (`\ud800`) no podía codificarlo y daba 500 — coste si mal: el mensaje no dice qué campo falla.
- Ruling: con Postgres parado, `/api/meta` responde 200 con `index: null`, para que la página se abra y pueda enseñar el error — coste si mal: ninguno.
- `security-audit` en modo guía: los límites son petición → rol, texto del manual → modelo → página, y caché entre roles. Sin auditoría completa: es local, sin autenticación ni datos privados.

## Task 5: fugas de extremo a extremo

- 9 tests pasan a la primera, como preveía el plan, porque la Task 4 ya trae el comportamiento. Para probar que detectan fugas se rompió el código a propósito y se restauró:
  - clave sin el rol: fallan `test_answer_with_permission_is_not_reused_without_it` y `test_every_role_keeps_its_own_cache`;
  - clave sin los permisos cargados: no falla ninguno de estos, porque el 503 también lo impide (dos barreras); lo detectan los de `test_cache.py`;
  - sin ninguna de las dos barreras: falla `test_folder_restricted_later_does_not_serve_the_old_answer`.

## Task 6: interfaz

- CORRECCIÓN a la Task 3: `handbook_dev` sí hubo que reindexarla. Tenía los fragmentos y los permisos actuales, pero se indexó en la fase 1 y no guardaba `chunking`. `index` estimó 0 textos fuera de la caché y se ejecutó con `--max-usd 0`: 0,0000 $. Las bases de evaluación no se tocaron.
- Fallo encontrado al arrancar con datos reales: un índice de otro tipo daba 500. Ahora da 503 (`test_index_of_another_kind_gives_503`, RED→GREEN).
- **Ollama no repite las respuestas.** Se regeneraron las 35 de desarrollo con el código actual: el contexto es idéntico al de la ronda 2 en las 35, y el texto cambia en 18. En las 8 preguntas repetidas 5 veces por rol, dos cambian entre contestar y negarse: dev-022 como `employee` (contesta 1 de 5; con páginas generales, no es una fuga) y dev-024 como `finance_legal` (contesta 1 de 5). dev-018 también pasó de contestar a negarse. Las cifras de la 3a son de una sola ejecución y no recogen esta variación: va al README como limitación.
- Ruling: el ejemplo de permisos pasa de dev-022 a dev-021 (`people_manager` contesta 5/5, `employee` se niega 5/5). Los otros tres también se mantienen 5/5 — coste si mal: cambiar una constante.
- Maqueta aprobada por el autor el 2026-12-23, con ajustes: «Simulated role · all content is public» junto a la fila de carpetas, nota sobre Keywords en el panel, marca «Cached», «Thinking…» con el envío bloqueado, panel plegado en la negativa (y sin panel si no hay fuentes) y sin warm-up.
- `/api/meta` añade los grupos de cada rol, sacados de `groups_for_role`. Los tests de la página fallaron antes de crearla.
- Comprobado en el navegador, a 1280 y 375 px: HTML del modelo y del manual como texto, `**` dentro de código intacto, cambio de rol a mitad, pregunta de 501 caracteres, teclado, sin desbordes ni infracciones de CSP. Los casos hostiles usan un modelo falso.
- Los cinco ejemplos se comprobaron con búsqueda real y las respuestas que C3 guardó en la ronda 2 de la 3a, no con generaciones nuevas: la GPU estaba ocupada por otro programa. Con Ollama real se vio una respuesta completa (174 s) y el error con Ollama parado (14 s).
- Defecto encontrado en las capturas y corregido: el contenido quedaba pegado a la cabecera (`.in` anulaba el espacio de `main`).
- Pendiente de decidir: `_client()` no limita los reintentos, y el cliente de OpenAI hace dos por defecto. Con la GPU saturada, el 503 llegó a los 367 s (3 × 120).
- Límite conocido: cambiar de rol cancela la espera en la página, pero Ollama termina la generación abandonada antes de empezar la siguiente.
- Ruling: se añade «Show the examples again», que no estaba en la maqueta; sin él solo se volvía a los ejemplos recargando o cambiando de rol — coste si mal: borrar un botón.
- `impeccable detect` sin hallazgos y Lighthouse (accesibilidad, sobre la respuesta) 100. Crítica propia, sin revisor aparte.

## Task 7: README y cierre

- Resuelto lo pendiente de la Task 6: `_client()` lleva `max_retries=0`, aprobado por el autor (`test_model_client_does_not_retry`, RED→GREEN). Un intento de generación espera como mucho 120 s antes del 503. Es transporte: no entra en `generation_params()` ni en el congelado.
- `splitter.py` conserva los reintentos por defecto. C3 no divide la pregunta, así que la API no lo usa, y es parte de lo medido en la 3a.
- **No-determinación (2026-12-23):** 18 de 35 respuestas de desarrollo cambiaron de texto con el contexto idéntico en las 35. Está en el README, con lo que implica para las tablas de la 3a (una sola ejecución) y para la caché (fija la primera respuesta, aunque sea mala).
- Ruling: la captura del README se corta antes de los tiempos. La respuesta era una guardada de la ronda 2 y «Search 0.00 s» no era una medida; el pie lo dice — coste si mal: cambiar la imagen.
- **Generación nueva a través de la página: pendiente por GPU ocupada.** La página se verificó con búsqueda real y respuestas guardadas; con Ollama real solo hay una respuesta completa (174 s, con la GPU saturada) y el error con Ollama parado.
- **Generación nueva, hecha el 2026-12-28 con la GPU libre.** Los cinco ejemplos, pulsados en la página con búsqueda y Ollama reales, dan lo esperado: tres contestan con citas y dos se niegan (la de vacaciones como Employee y la de la mudanza). Generación: 92,1 s la primera, que carga el modelo, y 2,7, 1,2, 0,9 y 0,8 s las demás. Repetir la segunda la sirve desde la caché en 14 ms, con la marca «Cached» y el mismo texto. Sin errores en la consola ni desbordes. La captura del README sigue siendo la aprobada, con la respuesta guardada.

### `/code-review` medio frente a `feat/handbook-rag-fase3a`

Sin defectos en la CSP ni en el cambio de rol. Cada hallazgo se reprodujo antes de corregirlo, con tests RED→GREEN salvo donde se indica:

- **La caché no cambiaba con el código.** Corregir la regla de citas dejaba servidas las respuestas viejas. `version()` incluye ahora un hash de `access.py`, `answer.py`, `api.py`, `retrieve.py` y `search.py`. Ruling: un hash y no un número que haya que acordarse de subir — coste si mal: se regeneran respuestas tras cambiar un comentario.
- **Regex de código, citas perdidas:** una comilla suelta en un elemento de lista llegaba hasta el siguiente, y un bloque cerrado con «``` [1]» se tragaba el resto. **Citas falsas:** un bloque sangrado 4 espacios o más con una línea en blanco no se reconocía. **Interfaz:** un código en línea de dos líneas perdía la primera.
- Ruling: `~~~` sigue sin contar como código. La regla aprobada habla de comillas invertidas y hay 0 usos en las 390 respuestas — coste si mal: un índice borrado o una cita de más en esa respuesta.
- **Peticiones desde otra web:** `/api/ask` exige `Content-Type: application/json`. Con el FastAPI fijado (0.115.6) aceptaba un cuerpo sin tipo, que un navegador puede mandar a otro origen; el entorno local (0.138.0) ya lo rechazaba. El test falla con 0.115.6 sin el arreglo y pasa con él.
- Recomprobado con la regex nueva: 0 distintas de 390, así que las cifras de la 3a no cambian. Recorrido del navegador repetido a 1280 y 375 px, sin cambios.

### Tests y CI

- `tests/handbook_rag` completa con Docker: todo pasa y nada se salta. También con las versiones fijadas de la CI, donde solo se salta `test_rerank.py:45`, que necesita `torch`.
- **Resuelto (2026-12-28), bloqueaba el PR de la 3a:** tiktoken 0.12.0 → 0.8.0 por conflicto de CI; verificados conteos idénticos en los 57.571 fragmentos del índice y en los contextos de las 390 respuestas; congelado sin cambios. El commit está en la 3a, con el detalle en su ledger, y esta rama se rebasó encima. La suite completa vuelve a pasar sin saltos.

## Revisión independiente de la fase 3b (2026-12-28, subagente sin contexto previo)

Veredicto: apta con correcciones menores. Sin hallazgos críticos ni importantes. No logró que la respuesta de un rol llegara a otro, y las 390 respuestas de la 3a dan 0 diferencias. No probó el navegador ni la generación con Ollama. El autor aprobó las seis correcciones:

1. **Hash del código:** todos los `.py` del módulo, en orden y con su nombre, en vez de cinco. Faltaba `chunker.py`, que construye los enlaces de las citas. Sustituye al ruling de la Task 7. Tests RED→GREEN; con la lista vacía, falla `test_the_code_hash_covers_every_module_file` — coste: tocar un archivo de la evaluación también vacía la caché.
2. **Cita sin fuente:** `segments()` puede sacar una que `apply_citations()` no vio, porque trabaja sobre el texto ya recortado (``[1]\n``\n```[9]\n``). La API la descarta antes de responder y de guardar; la regla de citas no se toca. Tests RED→GREEN, recién generada y desde la caché.
3. **Citas perdidas por comillas invertidas sueltas:** evaluado y decidido no cambiar la regex. No ocurre en las 390 respuestas y una tercera iteración tiene más riesgo que beneficio. Está en las limitaciones.
4. **Cabecera `Host`:** `TrustedHostMiddleware` con `localhost` y `127.0.0.1`; cualquier otra da 400. Tests RED→GREEN. El cliente de los tests pasa a usar `127.0.0.1:8010`, porque el nombre por defecto (`testserver`) ya no se acepta; `test_leaks_http.py` pasa sin cambios.
5. **503 por presupuesto agotado:** el comportamiento ya existía sin test. Al quitar `BudgetExceeded` de los manejadores falla el caso nuevo.
6. **README:** nivel de evidencia de los 18 de 35 y de las repeticiones (no se guardaron), fecha de los 392 tests y aviso de que cambiar los pesos con la misma etiqueta no invalida la caché.

- Mejora futura, no urgente: incluir en la clave el digest del modelo, que Ollama da en `/api/tags`.
