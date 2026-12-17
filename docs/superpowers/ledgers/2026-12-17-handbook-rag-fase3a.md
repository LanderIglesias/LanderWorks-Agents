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
