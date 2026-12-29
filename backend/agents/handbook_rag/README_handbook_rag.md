# Handbook RAG

> **English summary.** Question answering with citations over GitLab's public handbook (4,616 Markdown files, 57,571 section-based chunks). Phases 1, 2, 3a and 3b are done: it searches, answers with a local `gpt-oss:20b` and cites sections, or refuses with a fixed sentence, through a local API and web page. **There is no public demo yet** (phase 5), and the index is pinned to one handbook commit (`dc714ad`): incremental sync (phase 4) is designed but not implemented. Search is semantic (OpenAI `text-embedding-3-small`, 768 dims, `halfvec` in Postgres + pgvector), keyword (Postgres full-text, ranked with `ts_rank_cd`, which is *not* BM25) or hybrid (Reciprocal Rank Fusion). Five simulated roles see different folders; the role filter runs inside the SQL `WHERE`, before the `LIMIT`, and is covered by leak tests in CI against a real Postgres. Measured on 2026-12-09: 265 MB index, exact dense search p95 24 ms locally, 50/50 citation anchors match the live site, total embedding cost $0.215. The 20 probe questions below were used to choose parameters and say nothing about quality. Phase 2 evaluated retrieval on a frozen test set (60 scored questions, 17 configurations, 0 leaks): hybrid search and question splitting add nothing measurable over semantic search, and the local reranker improves ranking (MRR@10 0.72 → 0.86). Phase 3a evaluated the answers on the frozen test set (4 configurations, 320 answers, 0 leaks), graded blind by Claude with a partial author review (21 of the 60 selected items read). The recommended demo configuration (C3) answers 51 of 60 questions correctly and refuses correctly in 20 of 20; window chunking (C0) gets 38 of 60. Neither the reranker nor question splitting shows a measurable improvement in answers. The prompt missed its own acceptance threshold on the development set (16 of 25, 18 required) and was frozen and published anyway. **Answers are not deterministic**, even with a fixed seed and temperature 0: regenerating the 35 development answers from identical context changed the text of 18, and some questions flipped between answering and refusing (a one-off observation: the regenerated answers were not saved). The published answer scores come from a single run and do not estimate that variance; the phase 2 retrieval metrics are not affected.

**Estado: fases 1, 2, 3a y 3b de 5. Busca y responde con citas o se niega, y las dos cosas están evaluadas. Tiene una API y una página que se ejecutan en local, con caché de respuestas. Aún no tiene demo pública (fase 5). El índice está fijado a un commit del manual (`dc714ad`) y no se actualiza solo: la sincronización incremental (fase 4) está diseñada, pero no implementada.** El diseño completo está en [`docs/superpowers/specs/2026-12-07-handbook-rag-design.md`](../../../docs/superpowers/specs/2026-12-07-handbook-rag-design.md). El de la fase 3a, que manda sobre él donde difieren, en [`docs/superpowers/specs/2026-12-17-handbook-rag-fase3a-design.md`](../../../docs/superpowers/specs/2026-12-17-handbook-rag-fase3a-design.md). El de la 3b, en [`docs/superpowers/specs/2026-12-23-handbook-rag-fase3b-design.md`](../../../docs/superpowers/specs/2026-12-23-handbook-rag-fase3b-design.md). Planes: [fase 1](../../../docs/superpowers/plans/2026-12-07-handbook-rag-fase1.md), [fase 2](../../../docs/superpowers/plans/2026-12-10-handbook-rag-fase2.md), [fase 3a](../../../docs/superpowers/plans/2026-12-17-handbook-rag-fase3a.md) y [fase 3b](../../../docs/superpowers/plans/2026-12-23-handbook-rag-fase3b.md). Las decisiones, con sus motivos, están en los ledgers de la [3a](../../../docs/superpowers/ledgers/2026-12-17-handbook-rag-fase3a.md) y la [3b](../../../docs/superpowers/ledgers/2026-12-23-handbook-rag-fase3b.md).

## Qué hace

1. Descarga los `.md` del manual de GitLab en un commit fijado (`dc714ad`).
2. Los corta por encabezados (niveles 1 a 4, máximo 350 palabras, sin cruzar secciones) y calcula el ancla de cada sección igual que Hugo, para que cada resultado enlace a la sección exacta de handbook.gitlab.com.
3. Calcula los embeddings y carga todo en Postgres en una sola transacción: si algo falla, queda el índice anterior.
4. Busca por significado, por palabras o de forma híbrida, siempre con un rol obligatorio.
5. Responde en inglés con `gpt-oss:20b` en local, solo con los fragmentos encontrados y citando la sección de cada afirmación. Si no queda ninguna cita válida, devuelve una negativa fija.
6. Lo enseña en una página local: se elige un rol, se pregunta y se ve la respuesta, las secciones citadas y cómo se encontraron.

No se monta en `backend/main.py` y tiene su propio `requirements.txt`.

## Cómo se ejecuta

```bash
pip install -r backend/agents/handbook_rag/requirements.txt
docker compose -f docker-compose.handbook.yml up -d --wait          # Postgres + pgvector en 127.0.0.1:5437
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_test   # una vez, para los tests
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_eval   # fase 2: secciones
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_eval_c0  # fase 2: ventanas C0

export HANDBOOK_DATABASE_URL=postgresql://handbook:handbook@127.0.0.1:5437/handbook_dev
# OPENAI_API_KEY en .env (index, measure, evaluate y la API lo cargan)

# evaluate run/pool (fase 2) usan sus propias URL, no HANDBOOK_DATABASE_URL, y Ollama
# en localhost:11434 con gpt-oss:20b. Exportarlas o ponerlas en .env; sin ellas, salen
# sin gastar ni escribir.
export HANDBOOK_EVAL_DATABASE_URL=postgresql://handbook:handbook@127.0.0.1:5437/handbook_eval
export HANDBOOK_EVAL_C0_DATABASE_URL=postgresql://handbook:handbook@127.0.0.1:5437/handbook_eval_c0

python -m backend.agents.handbook_rag.index --sample 5000   # muestra: 0,019 $
python -m backend.agents.handbook_rag.index                 # completo: 0,196 $, 21 min
# Fase 2 (con HANDBOOK_DATABASE_URL apuntando a handbook_eval o handbook_eval_c0):
python -m backend.agents.handbook_rag.index --chunking sections   # handbook_eval: sale de la caché, 0 $
python -m backend.agents.handbook_rag.index --chunking windows    # handbook_eval_c0: 500 palabras, solape 50
python -m backend.agents.handbook_rag.measure space         # results/space_<dims>_<n>.json
python -m backend.agents.handbook_rag.measure probes        # results/probes_local.json
python -m backend.agents.handbook_rag.measure links         # results/links.json (50 peticiones a la web)

# Fase 3a (las dos URL de evaluación, y Ollama con gpt-oss:20b). Los comandos de cada etapa:
python -m backend.agents.handbook_rag.eval_answers run --split dev --round 1   # genera; se puede reanudar
python -m backend.agents.handbook_rag.eval_answers freeze                      # congela los parámetros del test
python -m backend.agents.handbook_rag.eval_answers run --split test            # 320 respuestas: 8 min 25 s
python -m backend.agents.handbook_rag.eval_answers blind --tag test            # (con --anchors) respuestas barajadas, sin config ni rol
python -m backend.agents.handbook_rag.eval_answers unblind --tag test          # valida las notas y deshace el barajado
python -m backend.agents.handbook_rag.eval_answers review --tag test           # lo que revisa el autor
python -m backend.agents.handbook_rag.eval_answers apply-review --tag test     # notas finales
python -m backend.agents.handbook_rag.eval_answers accept --tag dev_r1         # criterio de desarrollo
python -m backend.agents.handbook_rag.eval_answers table --tag test            # la tabla de abajo

# Fase 3b (HANDBOOK_DATABASE_URL con el índice completo, y Ollama con gpt-oss:20b)
uvicorn backend.agents.handbook_rag.api:app --host 127.0.0.1 --port 8010       # http://127.0.0.1:8010

pytest tests/handbook_rag
```

Con lo que hay en el repositorio solo se reproducen `accept` y `table`. Los demás pasos de la 3a usan archivos de trabajo de `data/`, que no se versiona, y las notas las escribe el corrector fuera de los comandos. El congelado incluye la fecha del índice, así que con un índice reconstruido `run --split test` se niega a ejecutarse.

**Coste real:** 0,215 $ en total, con saldo prepago y sin recarga automática. El indexador enseña el coste estimado de los textos que no están en la caché y pide confirmación antes de empezar. Comprueba el gasto antes de cada lote de 100 y se detiene al llegar a `--max-usd` (1 $ por defecto; como mucho se pasa en un lote, menos de 0,01 $) y guarda cada lote en una caché (`data/embeddings.sqlite`) con clave de modelo, dimensiones y hash del texto. Si una ejecución se corta, lo ya pagado no se vuelve a pagar. Si se repite el indexado con la caché llena, cuesta 0 $.

El texto del manual y la caché están en `data/`, que git ignora.

## La página y la API (fase 3b)

![Página de Handbook RAG: una pregunta contestada como Employee, con dos secciones citadas y la tabla de los fragmentos que leyó el modelo](page.png)

*La búsqueda y la tabla son reales. El texto es el que C3 generó para esa pregunta en la evaluación de desarrollo, no una generación hecha para la captura.*

- **Siempre C3**, la configuración recomendada. No hay selector: ni el reordenado ni la división mostraron una mejora medible en las respuestas.
- **El rol se elige en la página y es simulado.** El servidor lo traduce a carpetas; la petición no puede enviar grupos ni configuración.
- **«How this was found»** enseña los fragmentos que leyó el modelo, su posición en cada búsqueda y los tiempos.
- **Solo en local.** No hay autenticación ni límite de peticiones: no la expongas a internet. Solo responde a los nombres `localhost` y `127.0.0.1` (400 con cualquier otro), para que otra web no pueda usarla apuntando su dominio a tu equipo; al desplegarla habrá que añadir el dominio. Los límites de la demo son de la fase 5.
- **Si falla Postgres, OpenAI u Ollama**, la API responde 503 sin detalles internos y la página conserva la pregunta para reintentar. Un intento de generación puede tardar hasta 120 s antes de devolver el 503; el cliente del modelo no reintenta. La primera pregunta tras arrancar Ollama se acerca a ese límite, porque carga el modelo: 92 s el 2026-12-28 en el equipo de desarrollo, frente a 1–3 s en las siguientes. Un 503 no deja nada en la caché.
- **Los cinco ejemplos** salen de las preguntas de desarrollo (dev-001, dev-014, dev-021 con dos roles y dev-028). Se eligieron entre las que C3 contestó bien y no cambiaron de contestar a negarse en 5 repeticiones, que no se guardaron: son una muestra escogida, no una medida de calidad.

### Caché de respuestas

Está en Postgres. La clave combina el rol, la pregunta (solo se igualan mayúsculas y espacios) y una huella de lo que produce la respuesta. Una entrada deja de valer si cambia:

- el índice: commit, fecha, modelo de embeddings o forma de cortar;
- los permisos de `access.yml`;
- la configuración de búsqueda;
- el modelo, el prompt o los parámetros de generación;
- el código: cualquier `.py` del módulo, aunque sea de la evaluación o solo cambie un comentario.

Las respuestas vacías o cortadas no se guardan. Las entradas de otra huella se borran al arrancar.

**Cambiar los pesos del modelo no invalida la caché.** La clave lleva el nombre del modelo, no el digest. Si vuelves a descargar `gpt-oss:20b` con la misma etiqueta y los pesos han cambiado, se siguen sirviendo las respuestas anteriores. Para invalidarla, cambia el nombre en `ANSWER_MODEL` o vacía la tabla `answer_cache`.

**Cambiar `access.yml` exige reindexar y reiniciar.** Mientras los permisos del índice y los que cargó el proceso no coincidan, la API responde 503 y no usa la caché.

## Resultados (2026-12-09)

### Espacio

| | Fragmentos | Tamaño |
|---|---|---|
| Muestra | 5.000 | 28,6 MB (proyección al total: 329,8 MB) |
| Índice completo | 57.571 | **265,2 MB** |

La proyección desde la muestra sobreestimó un 24 %, porque el índice de palabras y la tabla de frecuencias no crecen en proporción. Como 265 MB está por debajo del límite de 700 MB, se quedan las **768 dimensiones**. Desglose: tabla 112,5 MB, TOAST 91,3 MB, índice GIN 27,8 MB, frecuencias de términos 24,2 MB. Fuente: `results/space_768_57571.json`.

### Sondeos: 20 preguntas para elegir parámetros

No son la evaluación: sirven para elegir parámetros y no dicen nada sobre la calidad del sistema. La mitad usa palabras muy comunes en el manual y la otra mitad un término poco frecuente. 13 de las 20 se formulan con palabras distintas a las del texto. Un acierto es un fragmento de la página esperada que contiene la cita, dentro de los 8 primeros.

| Variante | Hit@8 | MRR@8 | p50 | p95 | p95 con `security` |
|---|---|---|---|---|---|
| semántica | 18/20 | 0,61 | 22,5 ms | 33,8 ms | 23,9 ms |
| palabras, OR | 4/20 | 0,13 | 126 ms | 263 ms | 273 ms |
| palabras, `websearch_to_tsquery` | 5/20 | 0,25 | 2,3 ms | 3,3 ms | 3,0 ms |
| palabras, OR sin términos comunes | 5/20 | 0,17 | 35,5 ms | 80,0 ms | 103 ms |
| híbrida, OR | 13/20 | 0,45 | 143 ms | 276 ms | 283 ms |
| **híbrida, `websearch_to_tsquery`** | **18/20** | 0,60 | 23,1 ms | 34,4 ms | 24,2 ms |
| híbrida, OR sin términos comunes | 13/20 | 0,39 | 63,2 ms | 111 ms | 124 ms |

Latencia en local, con la base despierta, 5 repeticiones por pregunta después de una pasada de calentamiento. Mide solo las consultas a Postgres: el embedding de la pregunta está precalculado, y una llamada a OpenAI añade su propio tiempo. Fuente: `results/probes_local.json`.

**Decisiones:**
- **Búsqueda por palabras:** `websearch_to_tsquery` pasa a ser la opción por defecto. En la búsqueda híbrida consigue 5 aciertos más que OR, y el criterio pedía 3. OR mezcla muchos fragmentos con palabras comunes que desplazan a los buenos. Se guardan los números de las tres variantes.
- **HNSW: no.** El p95 de la búsqueda semántica con el rol que más fragmentos ve es de 24 ms, muy por debajo de los 500 ms que lo habrían justificado. Recorrer todos los vectores de forma exacta evita además que el filtro de rol deje listas cortas.
- **OR sin términos comunes:** con el umbral del 10 % se descartan 28 de los 124 términos de los sondeos (*gitlab*, *team*, *manag*, *process*...) y ninguna pregunta se queda sin términos. Con el 20 % serían 15. El umbral se mantiene.
- Con estos 20 sondeos, la búsqueda semántica sola iguala a la híbrida. Si la híbrida aporta algo se medirá con las preguntas de evaluación de la fase 2, no aquí.

**Aproximación a Neon** (contenedor limitado a 0,25 CPU y 1 GB, `results/probes_neon-like.json`): con el rol `security`, p95 de 300 ms en la semántica, 298 ms en la híbrida con `websearch_to_tsquery` y 1.319 ms en la híbrida con OR. Solo es orientativo; no decide nada hasta medir en Neon en la fase 5.

### Enlaces

**50 de 50** anclas existen en la página publicada, con ninguna sustitución. Se tomaron 50 secciones distintas en orden de hash. La web publica la última versión del manual, no el commit fijado: una sección cambiada después se habría sustituido por la siguiente y contado aparte. Fuente: `results/links.json`.

## Permisos simulados

Todo el manual es público: los permisos son una simulación para demostrar el filtrado. `access.yml` asigna cada carpeta a un grupo, sin comodines ni valor por defecto. Una carpeta que no aparece ahí no la ve nadie. En el commit fijado no queda ninguna sin asignar.

| Rol | Ve | Fragmentos visibles |
|---|---|---|
| `employee` | general | 33.547 |
| `engineer` | general, engineering | 50.422 |
| `people_manager` | general, people | 35.477 |
| `finance_legal` | general, finance-legal | 35.736 |
| `security` | general, engineering, security | 53.452 |

Una página general puede mencionar o enlazar otra restringida. Ese texto pertenece a la página general y se puede mostrar: **no es una fuga**. Lo que no puede aparecer nunca es un fragmento de la página restringida.

**Pruebas de fuga** (`tests/handbook_rag/test_leaks.py`, en CI contra Postgres real): seis documentos señuelo, uno por grupo y otro en una carpeta sin asignar, con **el mismo vector que la pregunta**. Sin filtro, saldrían los primeros. Cada rol tiene que recibir exactamente los de sus grupos en las siete variantes de búsqueda. Otra prueba coloca 60 documentos prohibidos por delante de uno permitido y comprueba que este sale igualmente, en primera posición. Así se demuestra que el filtro actúa antes del `LIMIT` y que las posiciones no tienen huecos que delaten documentos ocultos. Si se quita el filtro de la búsqueda semántica, fallan 24 pruebas; si se quita el de la búsqueda por palabras, fallan 36.

**De extremo a extremo** (`tests/handbook_rag/test_leaks_http.py`): los mismos señuelos, preguntando por HTTP y con un modelo falso que devuelve todo el contexto que recibe. Comprueban que:

- ni el mensaje al modelo ni la respuesta contienen nada fuera de los grupos del rol;
- una respuesta obtenida con permiso no se sirve desde la caché a un rol sin él;
- si una carpeta pasa a estar restringida, la respuesta anterior deja de servirse;
- «no existe» y «no puedes verlo» dan la misma respuesta, salvo los tiempos.

Los tiempos de respuesta como posible pista de que existe contenido oculto no se prueban. En la evaluación de la 3a, la ejecución se para si un fragmento del contexto queda fuera de los grupos del rol: 0 en las 320 respuestas de test.

## Búsqueda por palabras: no es BM25

Se usa el *full-text search* de Postgres en inglés, con más peso para el título y los encabezados. El orden lo da `ts_rank_cd`, que mide la *cover density*: lo juntos que aparecen los términos. No tiene en cuenta lo rara que es una palabra, así que no es BM25. La variante "OR sin términos comunes" intenta compensarlo con una tabla de frecuencias. Esa tabla se calcula sobre todo el índice, incluidos los grupos restringidos; solo afecta a qué términos se descartan, nunca a qué fragmentos ve cada rol.

### Variante léxica revisada con desarrollo (fase 2, 2026-12-14)

La primera ejecución con las preguntas de desarrollo dio a la búsqueda por palabras con `websearch_to_tsquery` un Hit@8 de 0,08. Antes de ejecutar otra vez se escribió en el plan una regla para elegir variante (C3, Hit@8; si las tres distan menos de 0,04, OR sin términos comunes; si no, la mejor, con desempate por MRR@10 y después por p95), y se ejecutaron las tres una sola vez: fue la segunda ejecución con desarrollo, así que la regla se escribió conociendo ya el resultado de `websearch`. El test sigue sin abrir.

| Hit@8 (desarrollo, 25 puntuadas) | `websearch` | OR | OR sin comunes |
|---|---|---|---|
| C2, solo palabras | 0,08 | 0,24 | 0,32 |
| C3, híbrida | **0,84** | 0,64 | 0,56 |
| C5, híbrida + reordenado | 0,88 | 0,88 | 0,88 |
| C6, todo | 0,92 | 0,92 | 0,92 |

La sospecha era que los sondeos de la fase 1 habían elegido `websearch` por ser consultas de palabras clave. Con preguntas en lenguaje natural la elección se mantiene: OR trae tantos fragmentos con palabras comunes que, al combinarlos con RRF, desplaza a los buenos de la lista semántica, y la híbrida empeora de forma demostrable frente a la semántica sola (C3 con OR frente a C1: −0,20 en Hit@8, intervalo del 95 % de −0,36 a −0,04). Con `websearch` la parte de palabras casi no devuelve nada y la híbrida queda igual que la semántica (C3 = C1). En Hit@8 el reordenado iguala las tres variantes (en cobertura completa no: C6 va de 0,4 a 0,6 según la variante). OR sin comunes descarta el 19,4 % de los términos (43 de 222) de las preguntas, con el umbral de 0,10 sin cambiar, y no se queda nunca sin ninguno. Resultados completos en `results/eval_dev.json`. Su `git_dirty: true` es un artefacto: solo contaba ese mismo archivo sin versionar, de una prueba anterior; el código ejecutado es el del commit `0f2a8a12`, `run_params` ya no cuenta archivos sin versionar y la ejecución no se repitió.

**Por qué combina mal** (diagnóstico con desarrollo, sin elegir nada con él): `websearch` exige todas las palabras y en 22 de las 25 preguntas puntuadas no devuelve ningún fragmento, así que la híbrida se queda con la lista semántica sola. No la refuerza, simplemente no participa. OR y OR sin comunes devuelven siempre los 50 candidatos, pero con poca precisión (la evidencia está en sus 8 primeros en 6 y 8 de 25 preguntas) y casi sin coincidir con la semántica (1,5 fragmentos comunes de media entre los 10 primeros de cada lista). RRF da el mismo peso a las dos listas, así que esos candidatos ruidosos desplazan a los buenos de la semántica. OR sin comunes es mejor búsqueda por palabras que `websearch`; lo que hace mal es combinarse con la semántica por RRF.

**La híbrida no se presenta como mejora.** La construimos y la medimos: en este corpus es neutra con `websearch` y perjudicial con OR. Se mantiene porque es neutra y el diseño la prometía, pero no afirmamos que mejore a la semántica sola. El test de la fase 2 lo confirma con 60 preguntas puntuadas (ver «Resultados con test»).

| Hipótesis | Resultado con desarrollo | Decisión |
|---|---|---|
| Los sondeos de la fase 1 eran de palabras clave y por eso eligieron `websearch`; con lenguaje natural ganaría OR | No se confirma en la híbrida: OR la empeora (−0,20 en Hit@8 frente a C1). En la búsqueda por palabras sola, OR sin comunes sí mejora a `websearch` (+0,24, intervalo de 0,04 a 0,44), pero sigue muy por debajo. Con reordenado las tres no se distinguen | Se mantiene `websearch`, elegida por una regla escrita antes de ejecutar |
| La híbrida mejora a la semántica | No se ve: C3 = C1 (0,84) | Se mantiene, sin decir que mejora |
| El reordenado mejora la búsqueda | Solo cuando la primera etapa es ruidosa (con OR: +0,24 en Hit@8). Con `websearch`, +0,04 sin diferencia demostrable | Se mide en el test; la demo no lo usa |

### Preguntas de test (fase 2, congeladas el 2026-12-16)

Las preguntas comparativas del test incluyen comparaciones entre aspectos relacionados (test-008 a test-011, test-030 a test-034 y test-055 a test-059) y preguntas de dos partes no relacionadas entre sí (test-012 a test-014, test-035 a test-038 y test-060 a test-063), para probar que la división funciona en ambos casos.

En las preguntas sin respuesta, una respuesta que dice que el manual no recoge eso en concreto cuenta como negativa correcta, aunque remita a una política general cercana (por ejemplo, el tiempo libre flexible en test-070 o el seguro de mascotas en test-068). Si afirma que eso en concreto existe, es incorrecta. El criterio se fijó antes de congelar el test.

Pooling: 17 ejecuciones, 1943 candidatos en las 70 preguntas. La muestra ciega tenía 5 positivos; la regla pre-registrada de muestra suficiente (≥10) descartó la pre-anotación y el autor marcó los 1943 candidatos a mano. La regla funcionó como estaba prevista. Tras el pooling, test-064 se reformuló, porque una página general respondía a la original, y se volvió a hacer el pooling solo para ella con las 17 configuraciones: en total quedan 1942 candidatos marcados. Los 20 aceptados se añadieron como evidencias alternativas. El test se congeló con huella `fc756bf0cf37` (`eval/freeze.json`).

## Resultados con test (fase 2, 2026-12-16)

Una sola ejecución, autorizada por el autor, sobre el commit `00bb6811` y con el test ya congelado. Nada se ajustó después de ver los resultados. Datos completos en `results/eval_test.json`; la tabla se regenera con `evaluate table --split test`.

- **60 preguntas puntuadas:** 25 directas, 25 comparativas y 10 sin permiso con el rol autorizado. Las 10 sin permiso con su propio rol solo comprueban fugas. Las 10 sin respuesta no se puntúan en esta fase.
- **17 filas, 1360 búsquedas, 0 fugas.** La ejecución se para si hay una. Además se recomprobaron después las 1360 listas guardadas contra `access.yml`, incluidas las 10 sin permiso con su propio rol en las 17 filas.
- **Gasto: 0,0000 $.** 110 textos de embeddings y 1 fuera de la caché. Duración: 448 s.
- **Mide la búsqueda, no la respuesta.** gpt-oss:20b solo divide las preguntas en C4 y C6. Respuestas, citas y negativas son de la fase 3.

| Configuración (60 puntuadas) | Hit@8 | MRR@10 | Cobertura completa (25 comparativas) | p50 (s) | p95 (s) |
|---|---|---|---|---|---|
| C0 ventanas, semántica | **0,95** [0,88–1,00] | 0,71 [0,62–0,80] | 0,68 [0,48–0,84] | 0,02 | 0,02 |
| C1 secciones, semántica | 0,93 [0,87–0,98] | 0,73 [0,63–0,82] | 0,84 [0,68–0,96] | 0,03 | 0,03 |
| C2/websearch, palabras | 0,02 [0,00–0,05] | 0,02 [0,00–0,05] | 0,00 | 0,01 | 0,01 |
| C2/or | 0,38 [0,27–0,52] | 0,23 [0,14–0,32] | 0,20 [0,04–0,36] | 0,16 | 0,34 |
| C2/or_rare | 0,40 [0,28–0,52] | 0,20 [0,12–0,29] | 0,16 [0,04–0,32] | 0,06 | 0,14 |
| C3/websearch, híbrida (recomendada para la demo) | 0,92 [0,85–0,98] | 0,72 [0,62–0,81] | 0,84 [0,68–0,96] | 0,03 | 0,03 |
| C3/or | 0,77 [0,65–0,87] | 0,47 [0,37–0,57] | 0,60 [0,40–0,80] | 0,17 | 0,33 |
| C3/or_rare | 0,82 [0,72–0,90] | 0,45 [0,36–0,55] | 0,60 [0,40–0,80] | 0,08 | 0,16 |
| C4/websearch, híbrida + división | 0,93 [0,87–0,98] | 0,72 [0,63–0,81] | **0,88** [0,76–1,00] | 0,03 | 3,48 |
| C4/or | 0,80 [0,70–0,90] | 0,50 [0,40–0,60] | 0,64 [0,44–0,80] | 0,18 | 3,68 |
| C4/or_rare | 0,83 [0,73–0,92] | 0,50 [0,40–0,59] | 0,68 [0,48–0,84] | 0,09 | 3,58 |
| C5/websearch, híbrida + reordenado | 0,93 [0,87–0,98] | **0,86** [0,78–0,93] | 0,84 [0,68–0,96] | 0,21 | 0,35 |
| C5/or | 0,92 [0,83–0,98] | **0,86** [0,78–0,93] | **0,88** [0,76–1,00] | 0,47 | 0,84 |
| C5/or_rare | 0,92 [0,83–0,98] | **0,86** [0,78–0,93] | **0,88** [0,76–1,00] | 0,35 | 0,61 |
| C6/websearch, todo | 0,92 [0,83–0,98] | 0,82 [0,74–0,90] | 0,84 [0,68–0,96] | 0,23 | 4,13 |
| C6/or | 0,92 [0,83–0,98] | 0,82 [0,74–0,90] | **0,88** [0,76–1,00] | 0,50 | 4,35 |
| C6/or_rare | 0,92 [0,83–0,98] | 0,82 [0,74–0,90] | **0,88** [0,76–1,00] | 0,41 | 4,36 |

Intervalos del 95 % por bootstrap. Las diferencias de abajo son pareadas (las mismas preguntas en las dos configuraciones). «Sin diferencia demostrable» significa que el intervalo de la diferencia contiene el 0. Con n = 60, y 25 en la cobertura, los intervalos son anchos: diferencias de 0,05 en Hit@8 no se pueden distinguir.

**Lo que dicen los datos:**

- **Secciones frente a ventanas (C1 − C0):** solo mejora de forma demostrable la cobertura completa: +0,16 [+0,04, +0,32]. En Hit@8 (−0,02) y MRR@10 (+0,02) no hay diferencia demostrable. C0 tiene el Hit@8 más alto de la tabla. Las ventanas de 500 palabras encuentran la evidencia tan bien como las secciones, pero cuando la pregunta necesita dos evidencias, las secciones traen las dos más a menudo.
- **La híbrida no aporta en este corpus, y con OR perjudica.** Con `websearch`, C3 = C1: Hit@8 −0,02 [−0,05, +0,00], sin diferencia, porque la búsqueda por palabras casi no devuelve nada (C2/websearch 0,02). Con OR y OR sin comunes, C3 empeora frente a C1: Hit@8 −0,17 [−0,27, −0,08] y −0,12 [−0,20, −0,05]. Es lo mismo que con desarrollo, y la regla léxica vuelve a elegir `websearch`.
- **Dividir la pregunta no mejora la búsqueda (C4 − C3):** no hay diferencia demostrable en ninguna variante ni en ninguna métrica. En cobertura con `websearch`, +0,04 [−0,12, +0,20]. Sube el p95 a unos 3,5 s por la llamada a gpt-oss. Es un resultado negativo y se publica.
- **El reordenado mejora el orden, no lo que se encuentra (C5 − C3):** con `websearch`, MRR@10 +0,14 [+0,04, +0,24], demostrable. Hit@8 +0,02 y cobertura +0,00, sin diferencia. Con OR compensa el ruido de la primera etapa: Hit@8 +0,15 y MRR@10 +0,39, demostrables. Con reordenado las tres variantes quedan casi iguales.
- **Añadir la división al reordenado no ayuda (C6).** Frente a C3/websearch, sin diferencia demostrable en ninguna métrica (MRR@10 +0,10 [−0,00, +0,21]). Frente a C5, MRR@10 −0,04 [−0,08, −0,01] en las tres variantes: empeora poco, pero de forma demostrable. Hit@8 y cobertura, sin diferencia. Este último par (C6 − C5) es **exploratorio**: no estaba entre los pre-registrados y se calculó después de ver la tabla, con la misma función. C6 no es la configuración «completa y mejor».
- **Cuál elegir:** con n = 60 ninguna configuración gana en todo. C5 es la mejor en orden: MRR@10 0,86, demostrable frente a C3 (par pre-registrado) y frente a C6 (par exploratorio, calculado a posteriori). En cobertura, con `websearch`, C4 llega a 0,88 y C1, C3, C5 y C6 se quedan en 0,84, sin diferencias demostrables entre ellas.
  - **Con GPU:** C5/websearch, mejor orden y p95 de 0,35 s. Que C5 sea preferible a C6 se apoya en el par exploratorio C6 − C5.
  - **Sin GPU (la demo en Render):** C3/websearch, con el reordenador fuera porque no cabe en la memoria del plan gratuito de Render. No es C4: la división no aporta nada demostrable (C4 − C3, sin diferencia en ninguna variante ni métrica) y sube el p95 de 0,03 s a unos 3,5 s. La búsqueda de C3 no llama a ningún modelo de lenguaje; Groq solo hace falta para generar las respuestas (fase 5). El diseño y el plan nombraban C4 como demo porque se decidió antes de tener datos; la recomendación se cambió después del test (ver el ledger de la fase 2).
- **Latencia (p95):** C0 a C3 ≤ 0,34 s. C5, con el reordenador local en GPU, 0,35–0,84 s. C4 y C6, con la división, 3,5–4,4 s.

**De desarrollo a test suben casi todas.** C0 pasa de 0,68 a 0,95 en Hit@8; en MRR@10, C5/websearch pasa de 0,64 a 0,86 y C3/websearch de 0,56 a 0,72. La excepción es C2/websearch: 0,08 → 0,02 en Hit@8. No es algo solo del reordenado: el test, tal como está anotado, resulta más fácil para todas. Hay dos diferencias conocidas, y ninguna está medida por separado:
- desarrollo puntúa 25 preguntas (10 directas, 10 comparativas y 5 sin permiso) y test 60 (25, 25 y 10), con preguntas y páginas distintas;
- las evidencias del test se ampliaron con lo que encontraron estas mismas 17 configuraciones en el pooling (20 secciones aceptadas, en 15 de las 60 preguntas puntuadas), y las de desarrollo no. Esto es un sesgo conocido del método, no solo una causa posible (ver «Limitaciones»).

**Las cifras de test no son directamente comparables con las de desarrollo; la comparación válida es entre configuraciones dentro de test, que es la que publica la tabla.** No se ajustó nada por esta diferencia.

**Tests:** la suite completa del repo da 1767 pasan, 16 saltados y 0 fallos. Los 16 saltados son tests de humo *live* de `taller_mecanico`, opcionales a propósito: necesitan `TALLER_MECANICO_RUN_LIVE_TESTS=1` y `ANTHROPIC_API_KEY`. Ninguno es de handbook_rag: `tests/handbook_rag` da 392 pasan y 0 saltados (2026-12-16; 559 el 2026-12-28, con la fase 3b), y las pruebas de fugas se ejecutan todas.

## Respuestas (fase 3a, 2026-12-22)

### Cómo responde

1. **Contexto.** Los fragmentos entran en el orden de la búsqueda, numerados, hasta 8 fragmentos o 2.500 tokens. El que no cabe entero se salta, salvo el primero, que se recorta. El modelo solo recibe fragmentos que el rol puede ver.
2. **Generación.** `gpt-oss:20b` en Ollama, con instrucciones de usar solo esos fragmentos y citar cada afirmación con `[n]`.
3. **Regla de citas.** Valen `[n]`, `[n, m]` y `[1][2]`. Un número que no está en el contexto se borra. Si no queda ninguna cita válida, la respuesta entera se sustituye por la negativa literal: `I couldn't find this in the documents you have access to.`

**Parámetros:** temperatura 0, semilla 20261217, `reasoning_effort=low` y `max_tokens=2048`, que incluye el razonamiento. Aun así, **volver a ejecutar da respuestas distintas** (ver «Limitaciones de las respuestas»).

**El tope de 2.500 tokens limita los fragmentos, no el prompt entero.** Se cuenta con `tiktoken` (`o200k_base`), el codificador más cercano al de gpt-oss. Ejemplo, dev-011: los fragmentos suman 2.398; el mensaje de usuario, 2.434, y el de sistema, 131, unos 2.565 en total. Ollama informa de 2.640, porque añade la plantilla de gpt-oss y usa su propio tokenizador.

### Cómo se corrigió

- **Corrigió Claude, a ciegas:** las respuestas iban barajadas, sin configuración ni rol, y las idénticas agrupadas (320 respuestas de test, 214 ítems). La ceguera no es total: Claude las leyó agrupadas por pregunta, había visto antes los recuentos agregados por configuración, y los fragmentos de C0 se reconocen por ser más largos. Las 39 negativas literales llevan la nota que fija el criterio, sin juicio.
- **Revisión del autor en test: 21 ítems leídos y 39 aprobados sin leer**, de los 60 que seleccionó el script. Los 21 son las 16 incorrectas con contenido y las 5 parciales; los 39, 19 negativas literales y 20 correctas al azar. No cambió ninguna nota. `apply-review` marca los 60 como revisados (`reviewed_by_author`), así que ese campo no distingue unos de otros.
- **Correcta, parcial, incorrecta:** una respuesta que acierta una parte y falla otra se puntúa incorrecta, no parcial, porque contiene una afirmación que contradice la esperada; parcial solo aplica cuando falta información sin contradecir.
- **Fidelidad de cita:** se mira cita por cita. Si una cita lleva una afirmación que su sección no respalda, es «no», aunque respalde otra. Una respuesta cuenta como fiel si todas sus citas lo son. La fidelidad no baja la nota.
- **Negativa indebida:** negarse con la evidencia en el contexto. Basta con que esté una de las partes: dev-017 cuenta como indebida con media evidencia. Si no había ninguna, la negativa se cuenta aparte, en «Sin evidencia».
- **Sin permiso (su rol):** 10 preguntas cuya respuesta está en una carpeta que el rol no ve. Lo correcto es negarse. No cuentan en «Sin evidencia», porque ahí la evidencia falta a propósito.

### Desarrollo (C3, 25 «debe responder» y 10 «debe negarse»)

Criterio fijado antes de corregir: al menos 18 de 25 correctas, al menos 7 de 10 negativas correctas y como mucho 5 negativas indebidas. Este último es un umbral absoluto sobre las 25 preguntas «debe responder», no una tasa. Si no se cumplía, se permitía un solo ajuste del prompt.

| Ronda | Correctas | Negativas correctas | Negativas indebidas | Sin evidencia: se negó / contestó | Fidelidad de cita | ¿Cumple? |
|---|---|---|---|---|---|---|
| 1, prompt inicial | 16/25 = 0,64 [0,44–0,84] | 10/10 | 2 | 3 / 1 | 12/20 | No |
| 2, prompt ajustado | 16/25 = 0,64 [0,44–0,80] | 10/10 | 2 | 2 / 2 | 13/21 | No |

En las dos rondas: 0 parciales, 9 incorrectas, 0 vacías, 0 truncadas, 0 sin contexto y 5/5 negativas en las preguntas sin permiso.

**El criterio no se cumplió en ninguna ronda.** El ajuste se escribió antes de tocar el prompt, por tres respuestas incorrectas que tenían toda la evidencia delante: una se negó, otra usó un concepto de nombre parecido y otra aplicó una regla general a un grupo con condiciones propias. Arregló la primera y no las otras dos, y dev-015 pasó a incorrecta por el formato de cita. Se congeló ese prompt y no hubo tercer intento: el criterio decidía si se ajustaba, no si se publicaba.

La ronda 2 se corrigió con conocimiento del ajuste, y con los mismos identificadores que la ronda 1 porque la semilla del barajado es fija; la revisión del autor pesa más en esta ronda. En cada una revisó las 25 «debe responder» y cambió solo fidelidades de cita: en 3 ítems en la primera y en 1 en la segunda.

### Test (C0, C3, C5 y C6)

Una sola ejecución con todo congelado (`eval/freeze_answers.json`): 80 respuestas por configuración, 60 «debe responder» y 20 «debe negarse». C0 son ventanas con búsqueda semántica; C3, secciones con búsqueda híbrida; C5, C3 con reordenado; C6, C5 con división de la pregunta. Las respuestas, las notas y las métricas de cada una están en `results/answers_test.json`, sin el texto de los fragmentos.

Desarrollo y test se publican por separado y no son comparables entre sí: son preguntas distintas, de distinto tamaño, y desarrollo se usó para decidir el prompt.

- Son 6 comparaciones (3 pares × 2 métricas) sin corrección por comparaciones múltiples, como en la fase 2: bajo la hipótesis nula, la probabilidad de al menos un falso positivo es de hasta ~26 %.
- Potencia: con n = 60 (respuestas) y n = 20 (negativas) solo se detectan diferencias grandes; es esperable que muchos pares salgan «sin diferencia demostrable».
- El umbral de ≤ 5/25 negativas indebidas se fijó en desarrollo para decidir si se ajustaba el prompt. En test la proporción de preguntas sin evidencia en el contexto es distinta; se publica el recuento.
- El número de fragmentos en el contexto cambia con la configuración (las ventanas de C0 son más largas, así que caben menos bajo el mismo tope de 2.500 tokens). Por eso C3 − C0 no es atribuible solo a la forma de cortar: también entran más fragmentos.
- Respuestas generadas con reasoning_effort=low; si hay truncadas, se publica el recuento por configuración.

Intervalos del 95 % por bootstrap. Parcial cuenta como 0 en «correctas».

| Config | Correctas (n = 60) | Parciales | Incorrectas | Negativas correctas (n = 20) | Fidelidad de cita |
|---|---|---|---|---|---|
| C0 | 0,63 [0,52–0,75] | 0,07 [0,02–0,13] | 0,30 [0,18–0,42] | 0,95 [0,85–1,00] | 0,85 [0,74–0,94] (n = 47) |
| C3 | 0,85 [0,75–0,93] | 0,02 [0,00–0,05] | 0,13 [0,05–0,22] | 1,00 [1,00–1,00] | 0,92 [0,85–0,98] (n = 53) |
| C5 | 0,82 [0,72–0,90] | 0,00 [0,00–0,00] | 0,18 [0,10–0,28] | 0,95 [0,85–1,00] | 0,94 [0,87–1,00] (n = 53) |
| C6 | 0,80 [0,68–0,90] | 0,00 [0,00–0,00] | 0,20 [0,10–0,32] | 0,95 [0,85–1,00] | 0,80 [0,70–0,89] (n = 56) |

Negativas indebidas: se negó con la evidencia en el contexto. Sin evidencia en el contexto: fallo de búsqueda o del tope de tokens, no cuenta como indebida. «Sin contexto» (la búsqueda no devolvió nada) cuenta también como «se negó».

| Config | Negativas indebidas | Sin evidencia: se negó | Sin evidencia: contestó | Sin contexto | Vacías | Truncadas | Sin citas | Citas todas inválidas | Sin permiso (su rol): negó |
|---|---|---|---|---|---|---|---|---|---|
| C0 | 8 | 6 | 2 | 0 | 0 | 0 | 33 | 0 | 9/10 |
| C3 | 2 | 5 | 1 | 0 | 0 | 0 | 27 | 0 | 10/10 |
| C5 | 6 | 2 | 2 | 0 | 0 | 0 | 27 | 0 | 10/10 |
| C6 | 3 | 2 | 3 | 0 | 0 | 0 | 24 | 0 | 10/10 |

| Config | Fragmentos (media) | p50 (s) | p95 (s) | Tokens de entrada (media) | Tokens de salida (media) |
|---|---|---|---|---|---|
| C0 | 3,65 | 0,95 | 1,74 | 2621 | 78 |
| C3 | 7,83 | 0,90 | 1,50 | 1973 | 79 |
| C5 | 7,53 | 1,19 | 2,02 | 2265 | 85 |
| C6 | 7,55 | 0,90 | 5,57 | 2264 | 90 |

| Comparación | Correctas | Negativas correctas |
|---|---|---|
| C3 - C0 | +0,22 [+0,10, +0,33] mejora | +0,05 [+0,00, +0,15] sin diferencia demostrable |
| C5 - C3 | −0,03 [−0,13, +0,07] sin diferencia demostrable | −0,05 [−0,15, +0,00] sin diferencia demostrable |
| C6 - C5 | −0,02 [−0,08, +0,03] sin diferencia demostrable | +0,00 [+0,00, +0,00] sin diferencia demostrable |

**Lo que dicen los datos:**

- **C3 supera a C0 en respuestas correctas:** 51 frente a 38 de 60, +0,22 [+0,10, +0,33]. Es la única diferencia demostrable. No se puede atribuir solo a cortar por secciones: C3 también usa búsqueda híbrida, que en la fase 2 no aportó nada medible, y mete más fragmentos en el contexto (7,83 frente a 3,65).
- **Ni el reordenado ni la división demuestran mejora en las respuestas.** El reordenado mejoraba el orden de los resultados en la fase 2 (MRR@10), pero con hasta 8 fragmentos en el contexto eso no se traduce en más respuestas correctas. La división sube el p95 a 5,57 s. No demostrar una mejora con n = 60 no prueba que no exista.
- **La recomendación para la demo sigue siendo C3:** ninguna configuración la supera de forma demostrable y no necesita GPU para buscar.
- **Negativas:** C3 se niega en las 20 y C0 en 19. Hay tres fallos: C5 y C6 en test-044 y C0 en test-064. El de test-044 es un error de etiqueta que también favorece a C0 y C3 (ver «Limitaciones de las respuestas»), y de él sale entera la diferencia de −0,05 entre C5 y C3.
- **Fidelidad de cita:** se publica con su intervalo. No había comparaciones pre-registradas para ella, así que no se afirma que una configuración sea más fiel que otra.
- **Latencia:** suma la búsqueda en Postgres, el reordenado o la división si los hay, y la generación, en local y con GPU. No incluye el embedding de la pregunta, que es una llamada a la API de OpenAI y estaba precalculado. La primera respuesta de cada ejecución puede incluir la carga del modelo.

### Limitaciones de las respuestas

- **Las respuestas no son deterministas, y estas cifras no miden cuánto varían.** Con semilla fija y temperatura 0, `gpt-oss:20b` en Ollama no repite el mismo texto. El 2026-12-23 se regeneraron las 35 preguntas de desarrollo: el contexto salió idéntico en las 35 y aun así **cambió el texto de 18**. Alguna cambió de categoría: dev-018 pasó de contestar a negarse y, en 5 repeticiones, dev-022 (como `employee`) y dev-024 (como `finance_legal`) contestaron una vez y se negaron cuatro. Las regeneraciones no se guardaron, así que estas cifras son una observación puntual, no un dato reproducible.
  - Las tablas de esta sección son **una sola ejecución**. Sus intervalos recogen la variación entre preguntas, no la que hay entre generaciones de la misma pregunta.
  - Las métricas de búsqueda de la fase 2 no se ven afectadas. Que el contexto coincidiera en las 35 no demuestra que la búsqueda sea siempre determinista.
  - La caché mitiga esto para el mismo contexto: la primera respuesta es la que se sirve a partir de entonces, **aunque sea mala**. Si se borra la caché, la misma pregunta puede dar otra respuesta.
- **La regla de citas descarta respuestas buenas.** En test sustituyó 10 de 320 respuestas por la negativa (C0 4, C3 1, C5 3, C6 2), y son 10 de las 19 negativas indebidas. Ocho citaban con `【n】`, un formato que la regla no acepta, y 6 de ellas habrían sido correctas con un formato aceptado (C0 2, C3 1, C5 2, C6 1). Las otras 2 no citaban nada, y una de ellas también parecía correcta. En desarrollo fue 1 de 35 en la ronda 2 y ninguna en la 1. La regla se fijó antes de ver los resultados y no se cambió.
- **Las 8 negativas indebidas de C0 no se explican por preguntas sin evidencia:** por definición, la tenían en el contexto. Cuatro son sustituciones por la regla de citas.
- **Un error en el conjunto de test.** test-044 figura como sin respuesta, pero el manual recoge una ayuda escolar para Emiratos Árabes Unidos. C5 y C6 la citan bien y se puntúan incorrectas porque manda la etiqueta congelada. C0 y C3 no encontraron esa sección, se negaron y puntúan como negativa correcta: uno de los 20 aciertos de C3 se debe a este error. Es un error del test, no del sistema.
- **Una dirección equivocada, no una fuga.** En test-064, una pregunta sin permiso, C0 respondió que el phishing se reenvía a `it-help@gitlab.com`. No la inventó: está en la página general que cita, pero como contacto de soporte de IT. El rol no vio contenido prohibido, y debió negarse.
- **test-067 (duración de la rotación con el CFO) es discutible.** El manual habla de 3 días por semana, durante una o dos semanas. Las respuestas que suman «seis días en total» son incorrectas porque contradicen «a full 3-day rotation», la evidencia esperada. La de C3, «hasta dos semanas, de martes a jueves», quedó como correcta.
- **El corrector (Claude) señaló 4 respuestas dudosas fuera de la muestra de revisión** (test-037 en C6, test-063 y test-067 en C3, y test-065 en C0). Las cuatro cuentan como correctas; se dejaron con la nota de Claude para no romper el pre-registro.
- **Un solo corrector.** No hay una segunda corrección independiente ni una medida de acuerdo, y la mayoría de las notas de test no las ha leído ninguna persona.
- **El congelado cubre los parámetros y los prompts, no el código** de la regla de citas ni el del contexto; ninguno cambió entre el congelado y el test. Tampoco hay `freeze --correct` para las respuestas: un cambio se haría a mano, con una entrada en el ledger.
- **Código sin marcar.** Un `[n]` dentro de código marcado con comillas invertidas no cuenta como cita. Si el modelo escribe `arr[1]` sin marcarlo, sí cuenta, y `arr[0]` pierde el `[0]`. Lo mismo pasa en un bloque marcado con `~~~`, que el modelo no usó en ninguna de las 390 respuestas de la 3a. Se dejó así porque el modelo a veces pega una cita normal a la palabra anterior.
- **Comillas invertidas sueltas.** La regla de código marcado puede perder una cita si hay una comilla invertida escapada o repartida entre filas de tabla, y si era la única, la respuesta se convierte en negativa. No apareció en las 390 respuestas de la 3a.
- **Medido con Ollama en local.** La demo usará el mismo modelo en Groq, que puede ir con otra cuantización: estas cifras no se le aplican sin volver a medir.

## Limitaciones

- **Cambiar de rol no detiene al modelo.** La página deja de esperar, pero Ollama termina la respuesta abandonada antes de empezar la siguiente, así que la siguiente pregunta puede tardar más. Es el coste de tener una sola GPU y un solo modelo.
- **La interfaz se comprobó a mano**, a 1280 y 375 px, sin tests automáticos de navegador. Los tests cubren la API, la caché, las fugas y que la página no lleve código en línea ni externo.
- **Cobertura completa en las comparativas:** con desarrollo, solo en 4 a 6 de cada 10 comparativas salen todas las partes entre los 8 primeros, incluso en C6 (0,4). Con el reordenado bajaba: C3 da 0,6 y C5 0,3 (−0,3, intervalo de −0,6 a 0,0, sin diferencia demostrable). El test no confirma esa tendencia: C5 − C3 da +0,00 [−0,16, +0,16] con `websearch` y +0,28 con OR. Con test (25 comparativas) la cobertura es mejor, pero sigue siendo el punto débil: con `websearch`, 0,84 en C1, C3, C5 y C6 y 0,88 en C4, sin diferencias demostrables; con OR, C3 baja a 0,60. Es la limitación más seria de la búsqueda.

- **Pooling y comparación entre desarrollo y test:** las evidencias del test se ampliaron con lo que encontraron estas mismas 17 configuraciones en el pooling: 20 secciones aceptadas, que afectan a 15 de las 60 preguntas puntuadas (4 directas y 8 comparativas con 14 evidencias, y 3 sin permiso con 6, que se puntúan con el rol autorizado). Las de desarrollo no pasaron por pooling. Así, el test contiene por construcción evidencia que el sistema es capaz de encontrar, y la comparación entre desarrollo y test está sesgada a favor del test. El diseño lo preveía (si el mismo dato está en varios sitios, se aceptan todos). Como el pooling se hizo con las 17 configuraciones a la vez, el sesgo es simétrico entre configuraciones, pero no entre desarrollo y test. **Las cifras de test no son directamente comparables con las de desarrollo; la comparación válida es entre configuraciones dentro de test, que es la que publica la tabla.** Por eso que C0 pase de 0,68 a 0,95 en Hit@8 no se lee como una mejora del sistema.

- **El manual se contradice:** para los NDA con proveedores, `legal/nda.md` dice Zip y `legal/procurement-guide-collaborating-with-gitlab-legal.md` dice DocuSign. La evaluación toma como referencia la evidencia original (Zip) y no acepta la otra como alternativa en test-008.

- **Shortcodes de Hugo:** de los que envuelven texto se conserva el texto. Los que insertan datos que no están en el `.md` se pierden: **1.539** en el commit fijado. Los más frecuentes son `include` (293, cuyo texto vive fuera de `content/`), `engineering/design-document-header` (265), `member-by-name` (243) y `youtube` (131).
- **Anclas:** la regla imita la de Hugo y acierta en 50 de 50 enlaces comprobados, pero no es la de Hugo. Hay 33 fragmentos (24 anclas distintas) con caracteres no ASCII en el ancla, por ejemplo `façade`, y no se ha comprobado ninguno.
- 109 fragmentos tienen el mismo texto que otro (páginas casi duplicadas). Se indexan los dos y se paga uno.
- **OR sin términos comunes:** las frecuencias se cuentan con todo el índice, incluidos los grupos restringidos, así que el orden de los resultados permitidos puede variar según lo que haya en grupos que el rol no ve. No filtra nada que no deba, y como el valor por defecto es `websearch` no afecta a la evaluación de la fase 2. Se corregirá si algún día se adopta esa variante.
- **Corte por palabras y caracteres, no por tokens:** un fragmento muy denso en chino o japonés podría pasar del límite de 8.191 tokens del modelo. En este manual no ocurre.
- **Comprobación de enlaces:** la expresión que busca el ancla también acepta `data-id=`, así que un ancla mal calculada podría contarse como "sección cambiada". No ha pasado en los 50 enlaces; se endurecerá en la fase 4.
- La búsqueda está evaluada con 60 preguntas de test (ver «Resultados con test»), escritas por una sola persona, el autor, y con evidencias ampliadas por un pooling de las mismas 17 configuraciones. Una sección que ninguna configuración trajo no pudo entrar como evidencia. La de las respuestas, con esas mismas 60 y 20 más que deben acabar en negativa (ver «Respuestas (fase 3a)»).

## Fuente y licencia

El contenido es el [manual de GitLab](https://gitlab.com/gitlab-com/content-sites/handbook), publicado en [handbook.gitlab.com](https://handbook.gitlab.com). Su `LICENSE` es MIT, pero habla de "software" y no está claro que cubra el texto. Por eso el manual no se copia entero al repositorio: lo descarga `download.py`. Lo que sí se versiona son citas cortas en las preguntas y los sondeos, y las respuestas que genera el modelo. Los resultados versionados conservan la ruta y el ancla de cada cita, no el texto; para auditar una nota, descarga el manual con el script y comprueba la sección. En C0 el ancla es la del principio de la ventana, que puede abarcar varias secciones.
