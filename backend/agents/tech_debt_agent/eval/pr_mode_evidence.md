# PR mode evidence

This file collects what already exists and adds nothing new. Each figure is followed by its
source. The "Plan" source is the section "Resultados de la Fase B" in
`docs/superpowers/plans/2026-11-27-tech-debt-agent-fase3-pr-mode.md`.

- Real run on `LanderIglesias/senior-cleanup-demo-py` @ `73ed74d`: PR #3 (public, open), 3
  automatic batches in 3 commits (+14/−7, 4 files), 7 findings fixed, 8 proposals left for a
  human, and the VIP20 coupon bug flagged under "possible bugs uncovered".
  Sources: Plan, "Ejecución real (Step 3)"; PR
  <https://github.com/LanderIglesias/senior-cleanup-demo-py/pull/3> (checked with `gh pr view`:
  state OPEN, 3 commits, 14 additions, 7 deletions, 4 changed files, branch
  `senior-cleanup/73ed74d`; the PR body says "7 hallazgos arreglados en 3 commits", lists
  proposals `[1/8]` to `[8/8]` and the VIP20 warning); commit `73ed74de372a` in that repo.
- Agent spend across the five Phase B runs according to keyproxy: 0.28 + 0.29 + 0.25 + 0.33 +
  0.28 = **1.43 USD in total** (about 0.29 USD per run), plus the analyses.
  Source: Plan, "Gasto del agente según keyproxy" (the arithmetic checks out: 1.43; 1.43 / 5 =
  0.286).
- Bug 4 (a batch marked `skipped` while partly applied) did not come back in any of the five
  runs. Source: Plan, "El bug 4 no volvió en ninguna de las cinco ejecuciones".
- In one of the five runs, the agent copied the seeded secret into a proposal's diff; gitleaks blocked the entire PR (fail-closed). Fixed in 279e907f; subsequent runs redacted it.
  Source: Plan, "Lo que salió y se corrigió", item `279e907f` (commit `279e907f`, 2026-12-01).

This is a demonstration on one repository the author built and tuned on, not a measure. It says
nothing about how the agent behaves on code it has not been developed against; the evaluation
in this folder is the attempt to measure that.
