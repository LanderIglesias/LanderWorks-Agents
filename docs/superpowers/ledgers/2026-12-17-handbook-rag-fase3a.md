# SDD ledger — plan: docs/superpowers/plans/2026-12-17-handbook-rag-fase3a.md
Setup: rama feat/handbook-rag-fase3a (desde feat/handbook-rag-fase2), sin worktree aparte: árbol limpio. Ejecución nativa (executing-plans), aprobada por el autor el 2026-12-17; parada pedida tras la Task 3 (diff + prueba de humo antes de la Task 4).
Setup: Ruling: el ledger va versionado aquí y no en `.superpowers/sdd/` — el plan lo fija así y la fase 2 acabó versionándolo para que el README y la revisión independiente puedan citarlo — coste si mal: ninguno.
Setup: plan actualizado con las notas del autor antes de empezar (commit 2f8b8aeb).
Pre-flight:
- T2 (Block, build_context, apply_citations, leaks en access) -> T3 respond/answer: coherente; respond consume Retrieval de retrieve.py sin cambios.
- T3 (respond, Answer, Generation, LeakError, constantes) -> T4 run: coherente; T4 reconstruye Retrieval desde el JSONL de contextos y llama a respond.
- T4 (filas de answers_{tag}.jsonl) -> T5 blind/unblind, T6 review, T7 métricas: los campos (must_answer, refused, flags, bloques, context_hit) se fijan en T4; T5-T7 los leen. Sin conflicto.
Task 1: Ruling: `test_limit_and_url` pasa de limit=55 a 50 — 55 queda fuera del rango que fija el diseño — coste si mal: ninguno.
Task 1: callers de search(): retrieve (limit ≤ 30, RERANK_DEPTH) y measure (por defecto, 8); ninguno pasa de 50.
Task 1: Ruling: isinstance + exclusión de bool en vez de `type(limit) is int` — ruff E721 lo rechaza; mismo comportamiento — coste si mal: ninguno.
Task 1: complete (commits 2f8b8ae..21ec915, tests: .venv/Scripts/python.exe -m pytest tests/handbook_rag/test_search.py tests/handbook_rag/test_retrieve.py tests/handbook_rag/test_measure.py -q → 96 passed)
Task 2: Ruling: una cita inválida se quita junto con el espacio que la precede ("B [3]." → "B.") en vez de colapsar todos los espacios dobles — colapsarlos rompía la sangría de listas markdown anidadas; test_dropping_a_citation_keeps_markdown_indentation — coste si mal: ninguno visible.
Task 2: Ruling: `leaks(hits, role)` sin anotación de tipo en access.py — anotarlo con Hit crearía import circular access→search→access — coste si mal: ninguno.
Task 2: Ruling: el truncado del primero corta por palabras con búsqueda binaria sobre `count` (vale para tiktoken y para el contador de los tests) y conserva el formato original hasta el corte — coste si mal: puede quedar algún token por debajo del tope.
Task 2: complete (commits 21ec915..553d619, tests: .venv/Scripts/python.exe -m pytest tests/handbook_rag/test_answer.py tests/handbook_rag/test_evaluate.py tests/handbook_rag/test_leaks.py tests/handbook_rag/test_access.py -o addopts="" → 214 passed)
Task 3: Ruling: reasoning_effort va en extra_body y no como argumento con nombre — así no depende de la versión del cliente openai; Ollama lo recibe igual (ver prueba de humo) — coste si mal: ninguno.
Task 3: Ruling: sin resultados de búsqueda, Generation("", "no_context", 0, 0, 0.0) y no se marca "empty" — "empty" queda para cuando el modelo devolvió texto vacío — coste si mal: ninguno.
Task 3: prueba de humo (2026-12-17, Ollama 0.40.22, gpt-oss:20b, C3, handbook_eval; embeddings 0,0000002 $):
- dev-001 (directa): "No. Skip level meetings are never recorded. [1]", 1 cita válida, in 1553 / out 55 tokens, 14,5 s (incluye la carga del modelo), 8 bloques.
- dev-011 (comparativa): respuesta en dos partes con [5][7] y [5][1], 3 citas válidas, in 2640 / out 361, 3,0 s, 7 bloques (el tope de 2.500 dejó fuera uno).
- dev-026 (sin respuesta): el modelo devolvió la negativa literal; flags no_valid_citation + no_citations; 0,6 s.
- seed + temperatura 0: dos llamadas iguales dan el mismo texto (1 repetición, no es garantía).
- reasoning_effort: Ollama lo valida (un valor inválido da 400 con la lista minimal/low/medium/high/xhigh/ultra/max/none) y lo aplica: en "17*23" low dio 20 tokens de salida y high 81. seed lo acepta sin error.
- truncated: ninguna en 3 (máximo 361 de 2048 tokens de salida). Nada indica que low trunque de forma sistemática.
Task 3: complete (commits 553d619..d74b239c, tests: .venv/Scripts/python.exe -m pytest tests/handbook_rag/test_answer.py -o addopts="" → ============================= 21 passed in 0.37s ==============================)
Revisión del autor de las Tasks 1-3 (2026-12-17): los 8 rulings aceptados. Notas: no_context en el vocabulario y contado en métricas (subcaso de context_hit = 0 → no_evidence["refused"]); en el README, «dos llamadas iguales dieron el mismo texto en una repetición; Ollama no garantiza determinismo con semilla fija»; en la Task 4, prueba en seco real con 3-5 preguntas y reanudación. Plan actualizado.
Task 3: comprobación del tope en dev-011 (pedida por el autor): 7 bloques suman 2.398 tokens o200k (≤ 2.500); el 8.º (171) no cabía. Mensaje de usuario entero 2.434 + prompt de sistema 131 ≈ 2.565 con tiktoken. Los 2.640 que da Ollama incluyen además la plantilla harmony de gpt-oss (roles, cabecera del sistema con el nivel de razonamiento) y la diferencia entre o200k_base y o200k_harmony. El tope solo limita los bloques, como fija el diseño.
Task 3: reasoning_effort se pasa de verdad: Ollama devuelve 400 con la lista de valores admitidos ante uno inválido, y low razona menos que high (20 frente a 81 tokens de salida en 17×23).
