# Handbook RAG

> **English summary.** Phase 1 of 5 of a retrieval system over GitLab's public handbook (4,616 Markdown files, 57,571 section-based chunks). It **does not answer questions yet: it only searches.** Search is semantic (OpenAI `text-embedding-3-small`, 768 dims, `halfvec` in Postgres + pgvector), keyword (Postgres full-text, ranked with `ts_rank_cd`, which is *not* BM25) or hybrid (Reciprocal Rank Fusion). Five simulated roles see different folders; the role filter runs inside the SQL `WHERE`, before the `LIMIT`, and is covered by leak tests in CI against a real Postgres. Measured on 2026-12-09: 265 MB index, exact dense search p95 24 ms locally, 50/50 citation anchors match the live site, total embedding cost $0.215. The 20 probe questions below were used to choose parameters and say nothing about quality; the evaluation comes in phase 2.

**Estado: fase 1 de 5. Aún no responde preguntas, solo busca.** El diseño completo está en [`docs/superpowers/specs/2026-12-07-handbook-rag-design.md`](../../../docs/superpowers/specs/2026-12-07-handbook-rag-design.md) y el plan de esta fase en [`docs/superpowers/plans/2026-12-07-handbook-rag-fase1.md`](../../../docs/superpowers/plans/2026-12-07-handbook-rag-fase1.md).

## Qué hace

1. Descarga los `.md` del manual de GitLab en un commit fijado (`dc714ad`).
2. Los corta por encabezados (niveles 1 a 4, máximo 350 palabras, sin cruzar secciones) y calcula el ancla de cada sección igual que Hugo, para que cada resultado enlace a la sección exacta de handbook.gitlab.com.
3. Calcula los embeddings y carga todo en Postgres en una sola transacción: si algo falla, queda el índice anterior.
4. Busca por significado, por palabras o de forma híbrida, siempre con un rol obligatorio.

No se monta en `backend/main.py` y tiene su propio `requirements.txt`.

## Cómo se ejecuta

```bash
pip install -r backend/agents/handbook_rag/requirements.txt
docker compose -f docker-compose.handbook.yml up -d --wait          # Postgres + pgvector en 127.0.0.1:5437
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_test   # una vez, para los tests
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_eval   # fase 2: secciones
docker compose -f docker-compose.handbook.yml exec db createdb -U handbook handbook_eval_c0  # fase 2: ventanas C0

export HANDBOOK_DATABASE_URL=postgresql://handbook:handbook@127.0.0.1:5437/handbook_dev
# OPENAI_API_KEY en .env (index, measure y evaluate lo cargan)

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

pytest tests/handbook_rag
```

**Coste real:** 0,215 $ en total, con saldo prepago y sin recarga automática. El indexador enseña el coste estimado de los textos que no están en la caché y pide confirmación antes de empezar. Comprueba el gasto antes de cada lote de 100 y se detiene al llegar a `--max-usd` (1 $ por defecto; como mucho se pasa en un lote, menos de 0,01 $) y guarda cada lote en una caché (`data/embeddings.sqlite`) con clave de modelo, dimensiones y hash del texto. Si una ejecución se corta, lo ya pagado no se vuelve a pagar. Si se repite el indexado con la caché llena, cuesta 0 $.

El texto del manual y la caché están en `data/`, que git ignora.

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

**Estas pruebas cubren la búsqueda, no el sistema completo.** Las fugas por las subpreguntas (fase 2) y por la caché de respuestas (fase 3) se probarán cuando existan esas piezas.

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

**La híbrida no se presenta como mejora.** La construimos y la medimos: en este corpus es neutra con `websearch` y perjudicial con OR. Se mantiene porque es neutra y el diseño la prometía, pero no afirmamos que mejore a la semántica sola. El test de la fase 2 (60 preguntas puntuadas; 43 si se recorta a 80 en total) dirá si alguna diferencia es real.

| Hipótesis | Resultado con desarrollo | Decisión |
|---|---|---|
| Los sondeos de la fase 1 eran de palabras clave y por eso eligieron `websearch`; con lenguaje natural ganaría OR | No se confirma en la híbrida: OR la empeora (−0,20 en Hit@8 frente a C1). En la búsqueda por palabras sola, OR sin comunes sí mejora a `websearch` (+0,24, intervalo de 0,04 a 0,44), pero sigue muy por debajo. Con reordenado las tres no se distinguen | Se mantiene `websearch`, elegida por una regla escrita antes de ejecutar |
| La híbrida mejora a la semántica | No se ve: C3 = C1 (0,84) | Se mantiene, sin decir que mejora |
| El reordenado mejora la búsqueda | Solo cuando la primera etapa es ruidosa (con OR: +0,24 en Hit@8). Con `websearch`, +0,04 sin diferencia demostrable | Se mide en el test; la demo no lo usa |

### Preguntas de test (fase 2, en redacción)

Las preguntas comparativas del test incluyen comparaciones entre aspectos relacionados (test-008 a test-011, test-030 a test-034 y test-055 a test-059) y preguntas de dos partes no relacionadas entre sí (test-012 a test-014, test-035 a test-038 y test-060 a test-063), para probar que la división funciona en ambos casos.

En las preguntas sin respuesta, una respuesta que dice que el manual no recoge eso en concreto cuenta como negativa correcta, aunque remita a una política general cercana (por ejemplo, el tiempo libre flexible en test-070 o el seguro de mascotas en test-068). Si afirma que eso en concreto existe, es incorrecta. El criterio se fijó antes de congelar el test.

Pooling: 17 ejecuciones, 1943 candidatos en las 70 preguntas. La muestra ciega tenía 5 positivos; la regla pre-registrada de muestra suficiente (≥10) descartó la pre-anotación y el autor marcó los 1943 candidatos a mano. La regla funcionó como estaba prevista.

## Limitaciones

- **Cobertura completa en las comparativas:** con desarrollo, solo en 4 a 6 de cada 10 comparativas salen todas las partes entre los 8 primeros, incluso en C6 (0,4). El reordenado la baja: C3 da 0,6 y C5 0,3 (−0,3, intervalo de −0,6 a 0,0, sin diferencia demostrable pero en mala dirección), porque puntúa cada fragmento contra la pregunta entera y favorece una de las partes. Es la limitación más seria de la búsqueda.

- **El manual se contradice:** para los NDA con proveedores, `legal/nda.md` dice Zip y `legal/procurement-guide-collaborating-with-gitlab-legal.md` dice DocuSign. La evaluación toma como referencia la evidencia original (Zip) y no acepta la otra como alternativa en test-008.

- **Shortcodes de Hugo:** de los que envuelven texto se conserva el texto. Los que insertan datos que no están en el `.md` se pierden: **1.539** en el commit fijado. Los más frecuentes son `include` (293, cuyo texto vive fuera de `content/`), `engineering/design-document-header` (265), `member-by-name` (243) y `youtube` (131).
- **Anclas:** la regla imita la de Hugo y acierta en 50 de 50 enlaces comprobados, pero no es la de Hugo. Hay 33 fragmentos (24 anclas distintas) con caracteres no ASCII en el ancla, por ejemplo `façade`, y no se ha comprobado ninguno.
- 109 fragmentos tienen el mismo texto que otro (páginas casi duplicadas). Se indexan los dos y se paga uno.
- **OR sin términos comunes:** las frecuencias se cuentan con todo el índice, incluidos los grupos restringidos, así que el orden de los resultados permitidos puede variar según lo que haya en grupos que el rol no ve. No filtra nada que no deba, y como el valor por defecto es `websearch` no afecta a la evaluación de la fase 2. Se corregirá si algún día se adopta esa variante.
- **Corte por palabras y caracteres, no por tokens:** un fragmento muy denso en chino o japonés podría pasar del límite de 8.191 tokens del modelo. En este manual no ocurre.
- **Comprobación de enlaces:** la expresión que busca el ancla también acepta `data-id=`, así que un ancla mal calculada podría contarse como "sección cambiada". No ha pasado en los 50 enlaces; se endurecerá en la fase 4.
- La calidad de la búsqueda no está evaluada. Con una pregunta real (`"What should I do if I find a security vulnerability or suspect an incident?"`), los primeros resultados son a menudo páginas que mencionan las palabras sin ser la respuesta. Para eso están la evaluación y las mejoras de la fase 2.

## Fuente y licencia

El contenido es el [manual de GitLab](https://gitlab.com/gitlab-com/content-sites/handbook), publicado en [handbook.gitlab.com](https://handbook.gitlab.com). Su `LICENSE` es MIT, pero habla de "software" y no está claro que cubra el texto. Por eso el texto no se copia al repositorio: lo descarga `download.py` y los resultados solo guardan números, rutas y citas cortas de los sondeos.
