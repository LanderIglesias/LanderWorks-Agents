# Handbook RAG, fase 3a: respuestas y su evaluación

Complementa el diseño general (`2026-12-07-handbook-rag-design.md`, secciones «Respuesta» y «Evaluación»). Lo que aquí no se dice, lo fija ese diseño. Donde los dos difieren, manda este documento, porque se escribió con los resultados de la fase 2 delante. El diseño general no se reescribe.

## Intención

La fase 2 midió la búsqueda. La 3a hace que el sistema responda y mide la calidad de esas respuestas con el mismo rigor: test congelado, una sola ejecución, intervalos pareados y la tabla publicada salga lo que salga. La 3b (API, caché, interfaz y pruebas de fuga de extremo a extremo) se construye después, sobre el módulo de respuesta que deja la 3a. Al terminar las dos, el proyecto se puede publicar en el portfolio.

## Objetivos

- Un módulo de respuesta reutilizable por la API de la 3b: pregunta + rol + configuración → respuesta con citas válidas o la negativa literal.
- Una evaluación de respuestas en C0, C3, C5 y C6 sobre el test congelado, con corrección a ciegas.
- Un prompt de respuesta ajustado solo con desarrollo, como mucho en una ronda, y congelado antes del test.

## No-objetivos (son de la 3b o de la fase 5)

API, caché de respuestas, interfaz, pruebas de fuga de la caché y del extremo a extremo HTTP, Groq y la demo pública.

## Anti-objetivos

- Ajustar el prompt mirando el test.
- Iterar el prompt en desarrollo hasta que salga bien (más de una ronda de ajuste).
- Que el modelo vea un fragmento que el rol no puede ver, o que una cita apunte a uno.
- Que la corrección conozca la configuración.

## Decisiones tomadas con el autor (2026-12-17)

1. **Configuraciones evaluadas: C0, C3, C5 y C6**, todas con `websearch`. C3 sustituye a C4 del diseño general: es la configuración de la demo desde el test de la fase 2. Cada par aísla un cambio: C3 − C0 (secciones + híbrida), C5 − C3 (reordenado) y C6 − C5 (división). Son los pares pre-registrados de esta fase. Si hubiera que recortar, se queda en C0, C3 y C5, y nunca C0, C3 y C6 sin C5.
2. **Prompt ajustado con desarrollo, pre-registro acotado:**
   - Solo se puede tocar el texto del prompt de respuesta. No se tocan el criterio de negativa correcta, el mensaje literal de negativa, la regla de citas ni el contexto.
   - Desarrollo se mide solo con C3: 35 generaciones. Son las 25 puntuadas de la fase 2 (10 directas, 10 comparativas y 5 sin permiso con el rol autorizado), las 5 sin respuesta y las 5 sin permiso con su propio rol.
   - **Criterio de aceptación, fijado antes de corregir nada:**
     - correctas ≥ 70 % en las 25 que tienen respuesta (≥ 18);
     - negativas correctas ≥ 70 % en las 10 sin respuesta o sin permiso con su rol (≥ 7);
     - negativas indebidas ≤ 20 % en las 25 que tienen respuesta (≤ 5).

     Las «parciales» no cuentan como correctas. El criterio se evalúa con las notas ya revisadas por el autor.
   - Si el primer prompt no llega, se hace un solo ajuste, con el motivo escrito en el ledger antes de volver a generar, y se mide otra vez en desarrollo C3. Si tampoco llega, se congela lo que haya y se sigue: no hay tercer ajuste. El criterio decide si se ajusta, no si se publica.
   - El test se corre una sola vez, con el prompt congelado, en las cuatro configuraciones: 4 × 80 = 320 generaciones (70 preguntas + las 10 sin permiso con su propio rol).
3. **La corrección la hace Claude en sesión, sin llamada a la API**, como en `rag_pdf_agent/eval/blind.py`. Un script prepara un archivo barajado sin configuración ni rol. Claude lo corrige en lotes de 50 a 100 con el criterio literal delante y escribe las notas. Un segundo script deshace el barajado con la clave guardada aparte. El autor revisa solo las marcadas como parciales o incorrectas, las negativas indebidas, más una muestra de 20 correctas elegida con semilla fija. No lee las 390 a mano.
4. **`search()` valida `limit`** (entero de 1 a 50; si no, `ValueError`) en el primer commit de la 3a, con su test. Era un pendiente de la fase 1.
5. **Modelo de respuesta: `gpt-oss:20b` en Ollama local**, con el mismo cliente OpenAI y `base_url` de `splitter.py`. Coste en dinero: 0.

## Cómo se responde

- **Búsqueda:** `retrieve()` sin cambios, con el rol del trabajo. El filtro de rol ya está en la búsqueda.
- **Contexto:** los fragmentos en orden de posición, numerados desde 1, hasta 8 fragmentos o 2.500 tokens, lo que llegue antes. Un fragmento que no cabe entero no se añade, salvo el primero, que se trunca al tope para que nunca quede un contexto vacío si hay resultados. Con C0 (ventanas de unas 650 palabras) entrarán menos fragmentos que con secciones. Es una consecuencia del diseño, y la tabla publica cuántos fragmentos entran de media en cada configuración. Cada fragmento lleva página › sección y su texto. El manual se pasa como datos, delimitado, y el modelo no tiene herramientas.
- **Citas:** el modelo cita con `[n]`. El servidor (aquí, la función) conserva solo los `n` que estaban en el contexto, los convierte en enlace (`ruta#ancla` → URL del manual) y quita los demás del texto. Una respuesta sin ninguna cita válida se sustituye por la negativa literal y se marca `no_valid_citation`.
- **Negativa literal:** «I couldn't find this in the documents you have access to.» Es la misma cuando el dato no existe y cuando no hay permiso. Si el modelo se niega con otra frase, la función la normaliza a la literal solo si no quedó ninguna cita válida.
- **Comprobación de fugas automática en cada generación:** ningún fragmento del contexto ni ninguna cita fuera de los grupos del rol. La ejecución se para si hay una, como en la fase 2.
- **Determinismo:** temperatura 0 y semilla fija. Lo que Ollama no garantice se documenta.

## Evaluación

- **Métricas por respuesta:** correcta / parcial / incorrecta (en las que tienen respuesta); fidelidad de cada cita (la sección citada respalda la afirmación: sí / no); negativa correcta (en sin respuesta y sin permiso con su rol); negativa indebida (negativa en una que sí tenía respuesta y cuya evidencia estaba en el contexto, y aparte, negativa cuando la evidencia no estaba en el contexto, que es fallo de búsqueda y no del modelo). También latencia p50/p95 de extremo a extremo, tokens de entrada y salida y fragmentos en el contexto.
- **Criterio literal de negativa correcta, copiado en el prompt del corrector**, con un ejemplo de cada lado (diseño general, «Métricas de respuesta»).
- **Qué ve el corrector:** la pregunta, la respuesta esperada (las evidencias de `questions_*.json`), el tipo de comportamiento esperado («debe responder» o «debe negarse»), la respuesta generada y el texto de las secciones citadas. No ve la configuración, el rol ni la nota de otras configuraciones.
- **Intervalos:** bootstrap pareado por pregunta, con `metrics.paired_diff`, en los tres pares pre-registrados. «Mejora/empeora» solo si el intervalo no incluye el 0.
- **Test congelado:** `check_frozen` antes de generar. Se congelan también el prompt (sha256), el modelo, la temperatura, la semilla y la regla de contexto, en un registro aparte del de la fase 2.
- **Desarrollo y test** se publican por separado. La advertencia de la fase 2 sigue valiendo: no son comparables entre sí.

## Métricas pre-registradas (autor, 2026-12-17, antes de corregir nada)

- **Valor por pregunta en los pares (binario):**
  - correcta = 1, y parcial o incorrecta = 0, en las 60 que tienen respuesta (50 directas o comparativas + 10 sin permiso con el rol autorizado);
  - negativa correcta = 1 en las 20 que deben negarse (10 sin respuesta + 10 sin permiso con su propio rol).

  La parcial con 0,5 se descartó: el 0,5 es arbitrario y depende más de la calibración del corrector. La distribución correcta/parcial/incorrecta se publica por configuración con intervalos.
- **Pares:** C3 − C0, C5 − C3 y C6 − C5 en las dos métricas, es decir, 6 comparaciones **sin corrección por comparaciones múltiples**, como en la fase 2. Bajo la hipótesis nula, la probabilidad de al menos un falso positivo es de hasta ~26 %. El README lo dice antes de los resultados, junto con la nota de potencia: con n = 60 y n = 20 solo se detectan diferencias grandes, y es esperable que muchos pares salgan «sin diferencia demostrable».
- **`is_hit` de contexto:** la misma función de la fase 2, sin cambios, aplicada a los fragmentos que entraron de verdad en el contexto (no a los 8 primeros de la búsqueda; en C0 el tope de tokens deja menos).
- **Negativa indebida** = el modelo se negó (literal o normalizada) en una pregunta con respuesta y `is_hit` de contexto = 1. El umbral de ≤ 5 de 25 se evalúa solo sobre esta. En desarrollo C3 hay 4 de 25 con `is_hit` = 0 (dato de `eval_dev.json`, Hit@8 0,84), así que el umbral se juega en 21.
- **Sin evidencia en el contexto** (`is_hit` de contexto = 0, en preguntas con respuesta): se publica, sin par, cuántas veces el modelo **se negó** (correcto, dado lo que vio; es fallo de la búsqueda) y cuántas **contestó** (alucinación). No cuenta contra el umbral.
- **Fidelidad de cita por pregunta:** 1 si todas las citas válidas de la respuesta son fieles y 0 si alguna no lo es. Solo en respuestas con al menos una cita válida. Se publica con intervalo, sin par.
- **Vacías y truncadas:** se publica cuántas hay por configuración.
- **Anclaje del corrector:** cada lote lleva el criterio literal y dos ejemplos ancla de desarrollo ya corregido y revisado (uno «correcta» y uno «parcial»), sin configuración. En la primera ronda de desarrollo aún no hay corregido, así que esa ronda solo lleva el criterio. Los de la segunda ronda salen de la primera, y los del test salen de desarrollo (de las dos rondas). El ledger de la fase 3a anota, al usarlos, de qué preguntas salen.
- **El README dirá, junto a la tabla de test:**
  - El umbral de ≤ 5/25 de negativas indebidas se fijó en desarrollo para decidir si se ajusta el prompt. En test la proporción de preguntas sin evidencia en el contexto es distinta, y se publica el recuento.
  - El número de fragmentos en el contexto difiere entre configuraciones por la longitud de los fragmentos (C0, de 3 a 4 ventanas; las de secciones, de 5 a 8). La tabla publica la media por configuración. Por eso la diferencia C3 − C0 en calidad de respuesta no es atribuible solo a la forma de cortar: también entran más fragmentos. El tope de 2.500 tokens se mantiene igual para todas. Como `is_hit` de contexto depende de la configuración, una evidencia que quedó fuera por el tope cuenta como «sin evidencia en el contexto» (fallo de presupuesto de contexto), no como negativa indebida.

## Decisiones de Claude tras la comprobación del constructor (revisables por el autor)

- **Orden del contexto:** el del ranking de `retrieve()` (posición 1, 2…), con `limit=8`. Es el mismo orden que mide Hit@8, y es el que permite que el reordenado influya en la respuesta.
- **Ejecución y reanudación:** cada generación se guarda en cuanto termina. Si Ollama se cae, la ejecución se reanuda desde la última guardada, sin volver a generar las hechas, y el ledger lo anota. Eso sigue siendo «una sola ejecución». Una fuga la para y no se reanuda sin una entrada en el ledger. No se reintenta una generación vacía o truncada: cuenta como respuesta, pasa por la regla de citas (y acaba en negativa literal) y se marca `empty` o `truncated`.
- **Negativas, sin detector de frases:** la única regla es la de citas. Si no queda ninguna cita válida, la respuesta final es la negativa literal. Se informa por separado si el texto original no tenía citas o si las tenía todas inválidas, para no confundir una alucinación sin citas con una negativa del modelo.
- **Qué ve el corrector en las citas:** el texto del fragmento que estuvo en el contexto. En C0 es la ventana entera, no la sección donde empieza, para no penalizar la fidelidad de C0.
- **Desarrollo:** lo corrige el mismo corrector a ciegas, y el autor revisa el mismo subconjunto que en test. Si hay segunda ronda, se corrigen las 35 generaciones nuevas desde cero.

## Lo que queda a criterio de quien lo construya

Nombres de módulos y archivos (la propuesta es `answer.py` para generar y `eval_answers.py` para ejecutar, barajar, deshacer el barajado y la tabla, reutilizando `jobs`, `check_frozen` y `metrics` de la fase 2), el contador de tokens (declarado en el README), el formato exacto del archivo de corrección y la redacción del primer prompt, dentro de las reglas de arriba.
