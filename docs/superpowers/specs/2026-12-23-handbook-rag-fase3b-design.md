# Handbook RAG, fase 3b: API, caché, interfaz y fugas de extremo a extremo

Complementa el diseño general (`2026-12-07-handbook-rag-design.md`) y el de la fase 3a (`2026-12-17-handbook-rag-fase3a-design.md`). Donde difieran, manda este documento.

## Intención

Que un entrevistador pueda usar en local lo que ya está evaluado: elegir un rol, preguntar, leer la respuesta con sus citas y ver cómo se encontró. Al terminar, el proyecto se puede publicar en el portfolio.

## Objetivos

- Cerrar los tres pendientes del ledger de la 3a antes de exponer nada.
- Una API local que responda con C3 y reutilice `answer()` sin cambiar la búsqueda.
- Una caché de respuestas que no pueda servir a un rol algo que ya no debería ver.
- Una página en inglés con el panel «How this was found».
- Pruebas de fuga por HTTP: contexto enviado al modelo, respuesta, citas y caché.

## No-objetivos

- Cuotas y límites por IP, Groq, Dockerfile y despliegue (fase 5).
- `sync` y precálculo de las preguntas de ejemplo (fases 4 y 5).
- Selector de configuración, subpreguntas, streaming, historial y autenticación real.
- Cambiar la regla de citas congelada: `【n】` sigue sin ser cita.

## Anti-objetivos

- Que la página sirva algo distinto de lo que mide la fila C3 del README.
- Que un error HTTP revele rutas o textos restringidos.
- Presentar los permisos como reales.

## Decisiones del autor (2026-12-23)

1. **Solo C3**, sin selector. El cliente no puede enviar configuración ni grupos.
2. **`[n]` pegado a una palabra es cita** salvo dentro de código marcado con comillas invertidas (en línea o en bloque). De 413 citas generadas en la 3a, 1 iba pegada («year[2]»), con forma de cita normal.
3. **Clave de caché ampliada:** pregunta normalizada, rol, configuración, commit, hash de permisos, prompt, modelo y sus parámetros.
4. **Panel:** posiciones densa y léxica, puntuación RRF y tiempos. Sin tocar la búsqueda.
5. **Rama** `feat/handbook-rag-fase3b` desde la de la 3a. Sin cuotas en esta fase.

## Precisiones de Claude (por aprobar)

1. **El hash de permisos de la clave es el del `access.yml` que ha cargado el servidor, no solo el del índice.** El del índice se queda en el valor antiguo hasta reindexar, y el `sync` que obligaría a recalcular es de la fase 4 y no existe. Si los dos hashes no coinciden, la API responde 503 en vez de contestar con permisos a medias. Un cambio en `access.yml` exige reindexar y reiniciar.
2. **La clave incluye todos los metadatos del índice** (commit, permisos, `chunker_version`, modelo de embeddings, dimensiones, fecha) y los parámetros de búsqueda. Así un reindexado con el mismo commit también invalida. Desde la revisión de la Task 7 incluye además un hash del código del módulo (desde la revisión independiente, todos sus `.py`), para que corregir la regla de citas no deje servidas respuestas viejas.
3. **No se guardan** las respuestas vacías o truncadas, ni las generadas mientras cambiaba el índice. Al arrancar se borran las entradas de versiones anteriores.
4. **La frase sobre C5 y C6 dice «in answers».** El reordenado sí mejoró el orden de la búsqueda en la fase 2 (MRR@10 de 0,72 a 0,86); decir que no demostró mejora, sin más, contradiría el README.
5. **Tiempos:** embedding de la pregunta, búsqueda (Postgres y montaje del contexto) y generación. Separar la búsqueda densa de la léxica obligaría a tocar `search()`.
6. **El servidor entrega la respuesta ya troceada** en texto, código y citas, para no repetir la regla de citas en JavaScript.
7. **Los ejemplos salen de desarrollo**, entre preguntas que C3 acertó en la ronda 2, y el README lo dice: son una muestra elegida, no una medida.

## Approaches

- **A. FastAPI propio con página estática sin framework y caché en Postgres (elegida).** Sigue el diseño general, no añade servicios y la caché sobrevivirá al disco efímero de la fase 5.
- B. Montarlo en `backend/main.py`. Descartada en el diseño general: carga sus dependencias en los demás agentes.
- C. Interfaz con React o Streamlit. Una sola página no justifica el build, y Streamlit limita el diseño y el control de lo que se escapa.

## Interfaz

```
┌ Handbook RAG ─────────────── Viewing as: [Engineer ▾] ┐
│ Ask about GitLab's handbook...                  [Ask] │
│ Try: (ejemplos)                                       │
├───────────────────────────────────────────────────────┤
│ Answered as Engineer                       [cached]   │
│ Answer text with citations [1][2]                     │
│ [1] Page › Section ↗     [2] Page › Section ↗         │
│ ▸ How this was found                                  │
│   #  Section          Meaning  Keywords  RRF    Cited │
│   1  Page › Section     1        3       0.0323   ✓   │
│   Embedding 0.2 s · Search 0.05 s · Generation 0.9 s  │
│   Reranking (C5) and question splitting (C6) were     │
│   evaluated too; neither showed a measurable          │
│   improvement in answers.                             │
├───────────────────────────────────────────────────────┤
│ Index: dc714ad · fecha · Roles are simulated; all     │
│ content is public. Source: GitLab Handbook            │
└───────────────────────────────────────────────────────┘
```

El aspecto se decide con el autor sobre una maqueta, antes de escribir la página.

## Queda a criterio de quien lo construya

Nombres internos, textos de error y detalles de CSS dentro de la maqueta aprobada.
