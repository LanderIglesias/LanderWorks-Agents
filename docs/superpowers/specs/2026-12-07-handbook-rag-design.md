# Handbook RAG: preguntas sobre el manual interno de GitLab

Fecha: 2026-12-07 · Estado: aprobado el 2026-12-07 · Código (cuando exista): `backend/agents/handbook_rag/`

Las decisiones marcadas con **[propuesta]** las tomó quien escribió el diseño y el autor las aprobó con el documento. El resto se acordó en la conversación del 2026-12-07.

## Intención

Las empresas buscan RAG para preguntar a todos sus documentos internos. El portfolio ya tiene dos RAG de documentos, pero pequeños. Este proyecto parte de lo que se midió en ellos y lo lleva a la escala y los requisitos de una empresa:

| Lo aprendido | Dónde se midió | Qué hace este proyecto |
|---|---|---|
| La búsqueda semántica no encontró el fragmento con el dato (Q8) | `rag_pdf_agent/eval` | Búsqueda híbrida. Que arregle este tipo de fallo es una hipótesis que hay que medir |
| 30/30 en extracción, pero 54/72 en comparaciones | `doc_intel_agent/eval` | Dividir la pregunta y buscar cada parte |
| Citas a la página equivocada cuando un fragmento cruza páginas | `doc_intel_agent/eval` | Fragmentos que nunca cruzan secciones; se cita la sección |
| Sin permisos ni actualización | los dos | Filtro por rol dentro de la búsqueda y sincronización diaria |

El público es quien contrata: alguien que abre el README, mira la tabla de resultados y quizá prueba la demo. El proyecto tiene que poder defenderse en una entrevista paso a paso.

## Objetivos

- Responder preguntas sobre el manual completo con citas que enlazan a la sección exacta.
- Poder activar y desactivar cada paso, y publicar una tabla con lo que aporta cada uno.
- Que un rol no reciba nunca contenido de documentos que no puede ver.
- Mantener el índice al día procesando solo lo que cambia.
- Funcionar entero en local. La demo pública gratuita es la última fase y es prescindible.

## No-objetivos

- Subir documentos propios, PDF u OCR.
- Autenticación real. El visitante elige un rol simulado.
- Conversación con memoria: cada pregunta es independiente. **[propuesta]** Evita otro paso que medir y otra vía de fuga al cambiar de rol.
- Un agente que decida cuántas búsquedas hacer, un buscador dedicado o LangChain/LlamaIndex.
- Sustituir o modificar los dos RAG anteriores.

## Anti-objetivos (sería un fracaso aunque funcione)

- Publicar una mejora sin medirla, o esconder un paso que no aporta nada.
- Ajustar el sistema mirando las preguntas de test.
- Que el texto, el título o la existencia de un documento restringido llegue a un rol sin permiso.
- Presentar los permisos como reales: todo el manual es público y la interfaz y el README lo dicen.
- Una demo que pueda generar una factura.

## Datos comprobados (2026-12-07)

- Repositorio `gitlab.com/gitlab-com/content-sites/handbook`, commit `dc714adfd5f8060ec9c70b10bb0dfb75e65464ce`: 4.616 archivos `.md` en `content/`, 6,3 millones de palabras y 48 MB. 1.300 archivos tienen tablas y 969 usan shortcodes de Hugo.
- 57.571 fragmentos al cortar por secciones con un máximo de 350 palabras (medido en la fase 1; la estimación previa era de unos 61.000).
- Unos 450 commits en la semana del 30 de noviembre al 6 de diciembre.
- `LICENSE` es MIT, pero habla de "software". No está claro que cubra el texto, así que el contenido no se copia al repo: se descarga con un script y se cita la fuente.
- Neon gratis: 1 GB por proyecto, 100 CU-horas al mes y pgvector 0.8.7. No tiene `pg_search`.
- Render gratis: se duerme tras 15 minutos y tarda alrededor de un minuto en despertar. Los 512 MB de RAM salen de fuentes secundarias; se confirman en la fase 5.
- Groq gratis, para `gpt-oss-20b` y `gpt-oss-120b`: 30 peticiones/min, 1.000/día, 8.000 tokens/min y **200.000 tokens/día**. El límite que manda es el de tokens.
- **Gemini gratis queda descartado para la demo**: sus términos exigen el servicio de pago si la aplicación se ofrece a usuarios del Espacio Económico Europeo.

## Approaches

**Cómo se construye:**
- **A. Pasos fijos sobre Postgres (elegida).** Cabe en el plan gratuito, reutiliza lo conocido y permite medir cada paso. Es menos flexible con preguntas muy enrevesadas.
- B. Agente con herramientas de búsqueda. Más flexible, pero más lento, más difícil de evaluar y agota antes los límites gratuitos.
- C. Qdrant o Elasticsearch con LlamaIndex. Añade otro servicio; con 57.571 fragmentos no hace falta.

**Qué documentos:** el manual de GitLab (elegido) frente a normativa española (se parece más a un buscador legal) y una empresa ficticia (convence menos).

## Arquitectura

```
Indexado:  repo de GitLab → secciones → fragmentos → embeddings → Postgres
                                                                     │
Pregunta + rol → ¿dividir? → por cada parte: semántica ┐             │
                                             palabras  ┴→ RRF ← (filtro de rol en SQL)
                              → ¿reordenar? → combinar partes → modelo → respuesta + citas
```

Vive en `backend/agents/handbook_rag/`, con su propia aplicación FastAPI, su propio `requirements.txt` y su propio Dockerfile. No se monta en `backend/main.py`, para no cargar los demás agentes en Render. SQL directo con psycopg, sin ORM. **[propuesta]**

### Documentos y fragmentos

- Se corta por encabezados de Markdown (niveles 1 a 4). Un fragmento nunca cruza secciones. Si la sección pasa de 350 palabras, se parte por párrafos.
- Una tabla larga se parte por filas y repite la cabecera. Los bloques de código no se cortan salvo que superen el máximo por sí solos.
- Al texto que se indexa se le antepone el título de la página y la ruta de encabezados.
- De los shortcodes se conserva el texto interior y se quita la etiqueta. Los que insertan datos externos se pierden: se cuentan y se documentan como limitación.
- Cada fragmento guarda: ruta del archivo, título, ruta de encabezados, ancla, texto, hash del texto indexado, grupo de acceso, vector y `tsvector`.
- La cita enlaza a `handbook.gitlab.com/<ruta>#<ancla>`. Una muestra de 50 enlaces se comprueba contra la web, porque el ancla la genera Hugo.

### Búsqueda

- **Semántica:** `text-embedding-3-small` a 768 dimensiones en `halfvec(768)`. **[propuesta]** Es una API, así que funciona igual en local y en 512 MB. Indexar costó 0,196 $ (0,215 $ con la muestra previa de 5.000) y el coste por pregunta es inapreciable.
- **Sin índice aproximado al principio. [propuesta]** Recorrer 57.571 vectores de forma exacta evita que el filtro de rol haga perder resultados y ahorra espacio. HNSW se añade solo si la búsqueda semántica supera 500 ms de p95 con la base despierta. Se mide en local en la fase 1 y en Neon en la fase 5. **Fase 1:** p95 de 24 ms con el rol `security`, así que no se añade (`results/probes_local.json`). Si hace falta, se usa con `hnsw.iterative_scan` para que el filtro no deje la lista corta, y se vuelve a medir la fila de la demo.
- **Palabras:** `tsvector` en inglés, con más peso para título y encabezados. La propuesta inicial unía los términos con OR, porque con AND una pregunta natural sola casi nunca encontraría nada; la fase 1 la cambió (ver abajo). Se ordena con `ts_rank_cd`. Esto **no es BM25**: ordena por *cover density* (lo juntos que aparecen los términos) y no tiene en cuenta lo rara que es una palabra. El README lo dice y no lo llama BM25 en ningún sitio. La fase 1 mide precisión y latencia de esta opción frente a dos alternativas: `websearch_to_tsquery`, y OR sin las palabras demasiado comunes. **Resultado de la fase 1:** con 20 sondeos, la híbrida acierta 18/20 con `websearch_to_tsquery` y 13/20 con OR, así que la opción por defecto pasa a ser `websearch_to_tsquery`. Con la búsqueda híbrida, la lista semántica compensa que AND encuentre poco por sí solo. **Revisión en la fase 2 (desarrollo, 25 preguntas puntuadas, regla escrita antes de ejecutar):** la búsqueda por palabras sola acierta poco con preguntas en lenguaje natural en las tres variantes (Hit@8 de 0,08 con `websearch`, 0,24 con OR y 0,32 con OR sin términos comunes). En la híbrida, `websearch` no aporta nada frente a la semántica (C3 = C1, Hit@8 0,84) y OR la empeora de forma demostrable (0,64 y 0,56). La regla elige `websearch`, que se queda. La híbrida no mejora a la semántica en desarrollo; el test lo confirmará o no.
- **Fusión:** RRF con k = 60 sobre los 50 primeros de cada lista.
- **Espacio:** la fase 1 indexa primero 5.000 fragmentos, mide el tamaño real (tablas e índices) y lo extrapola. Si el total pasa de 700 MB se baja a 512 dimensiones y se vuelve a medir antes de indexar todo. Se documenta el tamaño real, no solo la estimación. **Fase 1:** la muestra proyectaba 330 MB y el índice completo ocupa 265 MB a 768 dimensiones. Los 300 MB restantes son margen para la caché y las actualizaciones. Si aun así no cabe, la demo deja fuera `job-description-library` y lo indica; la versión local y la evaluación siguen completas.

### División de la pregunta

1. **Detector sin modelo:** marcadores de comparación (*compare*, *difference*, *versus*, *both*, *between X and Y*) o varias interrogaciones. Si no salta, no hay llamada extra.
2. **División:** si salta, una llamada al modelo devuelve de 2 a 4 subpreguntas en JSON, o una sola si no hacía falta dividir. Si la respuesta falla o no es válida, se usa la pregunta original.
3. **Combinación:** cada subpregunta busca por su cuenta, con el mismo filtro de rol. Los resultados se toman por turnos (el mejor de cada una, luego el segundo...), sin duplicados, hasta llenar el contexto. Así ninguna parte se queda sin evidencia.

El detector se evalúa aparte: cuántas preguntas comparativas detecta y cuántas directas divide sin necesidad.

### Reordenado

Un cross-encoder local (`bge-reranker-v2-m3`, en la GPU del autor) reordena los 30 primeros de cada subpregunta. No cabe en Render, por lo que la demo no lo lleva. La configuración de la demo tiene su propia fila en la tabla de resultados para no atribuirle números que no son suyos. **[propuesta]**

### Respuesta

- Contexto de 8 fragmentos y un máximo de 2.500 tokens, igual en todas las configuraciones para que la comparación sea justa.
- El modelo cita por número de fragmento. El servidor convierte los números en enlaces y descarta los que no estaban en el contexto. Una respuesta sin ninguna cita válida se trata como "no encontrado".
- Si no hay evidencia: "I couldn't find this in the documents you have access to". Es el mismo mensaje cuando el dato no existe y cuando no hay permiso, para no revelar que el documento existe.
- **Modelo: `gpt-oss-20b`. [propuesta]** Se puede ejecutar en local con Ollama y también está en Groq, así que la evaluación y la demo usan el mismo modelo. Se llama con el cliente de OpenAI cambiando la URL. La cuantización puede diferir, por lo que la fila de la demo se mide contra Groq.
- El manual es texto de terceros: se pasa como datos, el modelo no tiene herramientas y la interfaz escapa todo lo que muestra.

## Permisos

Cinco grupos de acceso, asignados por carpeta en un archivo versionado (`access.yml`). **[propuesta]**

| Rol | Ve |
|---|---|
| Employee | general |
| Engineer | general, engineering |
| People manager | general, people |
| Finance & Legal | general, finance-legal |
| Security | general, engineering, security |

- Grupos restringidos y sus carpetas dentro de `content/handbook/`: `engineering` (`engineering`), `security` (`security`), `finance-legal` (`finance`, `legal`) y `people` (`people-group`, `total-rewards`, `hiring`). Las demás carpetas, los archivos sueltos y `job-description-library` se asignan a `general` de forma explícita.
- Una carpeta que no está en el archivo **no la ve nadie** y la sincronización avisa.
- El filtro va en el `WHERE` de las dos búsquedas, antes de ordenar y limitar. Existe una sola función de búsqueda y el rol es obligatorio. El servidor traduce el rol a grupos; el cliente nunca los envía.
- La caché de respuestas incluye el rol en la clave.

**Límite declarado:** una página general puede mencionar o enlazar otra restringida. Ese texto pertenece a la página general y se puede mostrar. Lo que no puede aparecer es contenido o una cita de la página restringida. El README explica que esa mención no es una fuga.

**Pruebas de fuga** (en CI, con Postgres real y un conjunto pequeño de documentos inventados con textos señuelo únicos):
- Cada rol contra cada grupo prohibido, en todas las configuraciones: ningún fragmento prohibido en los resultados, en el contexto enviado al modelo ni en las citas.
- Una pregunta hecha con permiso y repetida sin él no devuelve la respuesta de la caché.
- Las subpreguntas respetan el mismo filtro.
- Un rol desconocido da error; una carpeta sin asignar no se ve.

## Evaluación

**Versión fija:** el commit indicado arriba, en una base de datos local solo para evaluar, distinta de la de desarrollo. La sincronización nunca la toca: `sync` se niega a ejecutarse si el nombre de la base contiene `eval`. `access.yml` se cierra antes de redactar las preguntas sin permiso. Antes de ejecutar el test se congelan también las dimensiones, la forma de cortar y los demás parámetros, y los resultados guardan todos esos valores.

**Preguntas:** 100, en inglés. Claude redacta borradores y el autor revisa todas, en lotes de 25, al ritmo que marque el autor (la semana entre lotes se quitó el 2026-12-15: solo repartía la carga de revisión y no afecta al método). Las de desarrollo van primero, para poder avanzar mientras se revisa el resto. Si la revisión se atasca, se recorta a 80 antes de congelar el test. Reparto del recorte, por confirmar en la fase 2: 20 por tipo (autor) o 28 directas, 28 comparativas, 12 sin respuesta y 12 sin permiso (propuesta, porque 20 por tipo quitaría sobre todo comparativas, que es lo que más interesa medir).

| Tipo | Desarrollo | Test |
|---|---|---|
| Directas | 10 | 25 |
| Comparativas o de varias partes | 10 | 25 |
| Sin respuesta en el manual | 5 | 10 |
| Sin permiso (cada una se hace también con un rol autorizado) | 5 | 10 |

- Cada evidencia es una página, una sección y una cita literal corta. Un test comprueba que la cita está en esa sección. Un acierto es un fragmento de esa página que contiene la cita, sin depender de cómo se corte el texto. La comparación es de texto plano, no de Markdown: la negrita, los enlaces o el código no impiden el acierto (revisión de la fase 2, 2026-12-14).
- Al menos la mitad de las preguntas se formulan con palabras distintas a las del manual. Si no, la búsqueda por palabras tendría ventaja artificial.
- Si el mismo dato está en varios sitios, se aceptan todos. Para encontrarlos se revisan los primeros resultados de todas las configuraciones.
- La evidencia tiene que estar en el texto del archivo `.md`. No se pregunta por datos que solo aparecen al ejecutar un shortcode: esa limitación se documenta aparte.
- Los ajustes se hacen solo con las de desarrollo. Las de test se congelan antes de la primera ejecución. Después solo se corrige una respuesta esperada si es errónea frente al manual, y se anota el motivo.

**Configuraciones:**

| | Fragmentos | Búsqueda | Dividir | Reordenar |
|---|---|---|---|---|
| C0 línea base | ventanas de 500 palabras con 50 de solape, como Document Intelligence | semántica | no | no |
| C1 | secciones | semántica | no | no |
| C2 | secciones | palabras | no | no |
| C3 | secciones | híbrida | no | no |
| C4 (demo) | secciones | híbrida | sí | no |
| C5 | secciones | híbrida | no | sí |
| C6 completa | secciones | híbrida | sí | sí |

C0 usa el mismo modelo de embeddings, las mismas dimensiones y el mismo filtro de rol que las demás. Entre C0 y C1 solo cambia la forma de cortar. Sus ventanas cruzan secciones, pero no archivos, así que cada una tiene una página y un grupo de acceso claros; como sección se le asigna aquella donde empieza, igual que hacía Document Intelligence con la página. Es una línea base con ese método, no una ejecución del agente antiguo. Tiene su propio índice en la base local, que cuesta otros 0,25 $ aproximadamente.

**Métricas de búsqueda (todas las configuraciones):** Hit Rate@8, MRR@10, y **cobertura completa** en comparativas, es decir, si se recuperaron todas las evidencias. Sin esta última, encontrar solo una mitad contaría como acierto. También latencia p50 y p95.

**Métricas de respuesta (C0, C4 y C6):** nota correcta/parcial/incorrecta, fidelidad de la cita (la sección citada respalda la afirmación), negativas correctas en las preguntas sin respuesta o sin permiso, y negativas indebidas en las que sí la tenían. Criterio para las sin respuesta (fijado el 2026-12-15, antes de congelar): es negativa correcta la respuesta que dice que el manual no recoge eso en concreto, aunque remita a una política general cercana (tiempo libre flexible, plataforma de bienestar, seguro de mascotas); es incorrecta si afirma que eso en concreto existe o da una cifra o un procedimiento para ello. En el pooling, la misma regla: una sección se marca «sí» solo si responde a la pregunta concreta, no si trata un tema cercano. Corrige Claude a ciegas, como en `rag_pdf_agent/eval`. Requisito del prompt del corrector: lleva este criterio de negativa correcta copiado literalmente, con un ejemplo de cada lado (p. ej. «no hay un día específico para mudanzas, pero puedes usar el tiempo libre flexible» es negativa correcta; «tienes 1 día de mudanza» es incorrecta). Sin él, el corrector puntuaría de forma inconsistente las negativas que remiten a una política cercana. El autor revisa todas las parciales e incorrectas y una muestra de 20 correctas.

Los resultados se dan por tipo de pregunta y con intervalos de confianza (bootstrap por pregunta), porque 25 preguntas por tipo no permiten distinguir diferencias pequeñas. Las configuraciones se comparan sobre las mismas preguntas. El README solo dice que un paso mejora o empeora si el intervalo del 95 % de la diferencia no incluye el cero; si lo incluye, dice "sin diferencia demostrable".

**Criterio de éxito:** la tabla se publica salga lo que salga. No hay un porcentaje objetivo. El único umbral es cero fugas.

## Actualización

- Un comando `sync` descarga la última versión sin historial. Si el commit es el ya indexado, termina.
- Si no, compara el hash de git de cada archivo con el guardado y procesa solo los nuevos, los cambiados y los borrados. No depende del historial, así que funciona aunque se salte varios días. **[propuesta]**
- Dentro de un archivo cambiado, los fragmentos con el mismo hash conservan su vector. Solo se pagan los embeddings nuevos.
- Los embeddings se calculan antes; después, los cambios y el nuevo commit se guardan en una sola transacción. Si algo falla, sigue la versión anterior.
- Si desaparecen más del 20 % de los archivos, se detiene sin tocar nada.
- Un cambio en `access.yml` o en la forma de cortar o indexar obliga a recalcular lo afectado aunque el commit sea el mismo.
- GitHub Actions lo ejecuta una vez al día contra Neon, y también a mano. En local es el mismo comando.
- La interfaz muestra el commit y la fecha del índice.

## Coste y límites de la demo

- Groq sin tarjeta. A unos 3.500 tokens por pregunta, el plan gratuito da para **unas 50 preguntas al día y 2 por minuto**.
- Tope global diario de 45 preguntas sin caché, guardado en Postgres porque el disco de Render se borra. Límite por IP: 2 por minuto y 10 al día.
- Pregunta de 500 caracteres como máximo y respuesta limitada.
- Caché de respuestas en Postgres, con clave de pregunta normalizada (solo minúsculas y espacios; nunca por parecido), rol, configuración y commit. Las preguntas de ejemplo de la interfaz se precalculan después de cada sincronización y no gastan cuota.
- Al agotar la cuota, la demo lo explica y siguen funcionando las preguntas de ejemplo. No se pasa nunca a un modelo de pago. El README aclara que el límite es del plan gratuito de Groq, no del sistema, y que en un entorno real se usaría un plan de pago o un modelo local.
- El único gasto posible es el de embeddings en OpenAI: alrededor de 1 $ en total, con saldo prepago, sin recarga automática y con un tope de 5 $. El autor lo comprueba en el panel de OpenAI antes de indexar. Además, el indexador se detiene al llegar a un gasto máximo por ejecución.
- No se guardan IP en la base de datos.

## Interfaz

Una sola página, en inglés como el manual **[propuesta]**: selector de rol, preguntas de ejemplo, respuesta con citas numeradas y un panel "How this was found" con las subpreguntas, la posición de cada fragmento en cada búsqueda y los tiempos. Las posiciones se calculan después del filtro de rol, así que no hay huecos que delaten documentos ocultos.

```
┌ Handbook RAG ─────────────── Viewing as: [Engineer ▾] ┐
│ Ask about GitLab's handbook...                  [Ask] │
│ Try: "Compare SEV1 and SEV2 response times"           │
├───────────────────────────────────────────────────────┤
│ Answer text with citations [1][2]                     │
│ [1] Page › Section ↗     [2] Page › Section ↗         │
│ ▸ How this was found                                  │
├───────────────────────────────────────────────────────┤
│ Index: dc714ad · 2026-12-07 · Roles are simulated;    │
│ all content is public. Source: GitLab Handbook        │
└───────────────────────────────────────────────────────┘
```

El diseño visual se trabaja en su fase. El README va en español con un resumen en inglés.

## Fases

Cada una tiene su propio plan y deja algo que funciona.

1. **Índice y búsqueda en local:** descarga, fragmentos, medición de espacio, búsqueda semántica, por palabras e híbrida, filtro de rol y pruebas de fuga de la búsqueda.
2. **Evaluación de la búsqueda:** preguntas revisadas y congeladas, división, reordenado y tabla C0-C6.
3. **Respuestas e interfaz en local:** citas, negativas, caché, pruebas de fuga de extremo a extremo y evaluación de respuestas. **Aquí el proyecto ya se puede publicar en el portfolio.** Pendiente de la fase 1: `search()` debe validar `limit` antes de exponerse en la API.
4. **Actualización:** `sync` incremental. Pendiente de la fase 1: endurecer `measure links` para que exija un atributo `id=` exacto (hoy también acepta `data-id=`), porque será la red de seguridad de la sincronización.
5. **Demo pública:** Neon, Render, Groq, límites, sincronización diaria y medición de la fila de la demo. Si los planes gratuitos han cambiado o no cabe, se documenta y se enseña con un vídeo.

## Riesgos

- **El reordenado o la división pueden no aportar nada.** Se publica igual.
- **`ts_rank_cd` con OR puede ser lento o poco preciso** con palabras muy comunes. Se mide en la fase 1.
- **Los planes gratuitos cambian.** Por eso la demo va al final y el modelo se cambia con una variable de entorno.
- **Revisar 100 preguntas lleva horas al autor, y cuatro lotes semanales son unas cuatro semanas de calendario.** Es el trabajo manual más grande y no se puede delegar sin perder credibilidad.
- **GitHub desactiva los workflows programados** de un repo público tras 60 días sin actividad. Se reactivan a mano.

## Queda a criterio de quien lo construya

Nombres de módulos y tablas, marcadores exactos del detector, textos de los prompts, pesos del `tsvector`, la librería de Markdown y el formato de los archivos de resultados, siempre que los ajustes se hagan solo con las preguntas de desarrollo.
