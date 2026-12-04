# Technical Debt Analyzer: evaluation

An evaluation of the analyzer on two seeded repositories (`seed-py`, `seed-ts`) whose debt is
written down in `answer_key.json` before the first run. The seeds are built from templates by
`build_seeds.py`; planted secrets are assembled from fragments, so no literal secret is
committed.

## What is measured

The key has 107 entries (60 planted, the rest decoys) over the eight families. Per family and
per repo the summary reports:

- **detected X of Y**: planted entries found by a finding of the same family. Family 5 is
  reported split, `5-tool` (lizard) and `5-llm` (Claude), because they are different detectors.
  Entries detected by tools (48 of the 60) are reported as one value after checking it is
  identical in all runs; LLM-detected entries (12) are reported per run and as "found in k of N".
- **false positives on decoys**: findings that land on a decoy entry.
- **wrong family**: a planted entry found only by a finding of another family. Not counted in X.
- **unplanned**: findings matching nothing in the key, each labelled by hand.
- **stability** over 5 runs, plus score and grade per run and the analyzer commit.

Wording: a **run** is one analysis of one repo, numbered 1-5 per repo. The summary carries
`meta: {runs: 5, repos: 2, analyses: 10}`.

## Matching rule

A reported finding matches a key entry when it has the same file and its cited lines overlap
the entry's `lines`.

- Planted entry matched by a finding of the same family: **detected**.
- Planted entry matched only by a finding of another family: **detected, wrong family**.
- Finding matching a decoy: **false positive on a decoy** for the finding's family.
- Finding matching nothing: **unplanned**. A human labels it `real` or `false_positive` with a
  one-line reason in `results/<timestamp>.grades.json`. The rule is written; nobody counts a
  finding as a hit because it is "close enough".

## Freeze rule

Templates, `build_seeds.py` and `answer_key.json` are committed before the first run. The run
records that commit (`freeze_commit`), the analyzer commit (`analyzer_commit`) and the seed
HEAD SHAs, and refuses to start if those files have uncommitted changes. A run on a later
commit of the key does not count. A seed found broken is reported as "planted wrong", not
silently removed.

## How to run

Needs the real scanners at the pinned versions (gitleaks, osv-scanner, semgrep; on Windows in
`.venv/Scripts`, see the agent README) and `ANTHROPIC_API_KEY`. From the repository root:

```
python -m backend.agents.tech_debt_agent.eval.run_eval
python -m backend.agents.tech_debt_agent.eval.report backend/agents/tech_debt_agent/eval/results/<timestamp>
```

`run_eval` writes `results/<timestamp>/<repo>-r<k>.json` and `meta.json`; `report` writes
`results/<timestamp>.summary.json` and reads `results/<timestamp>.grades.json` if present.
It calls `engine.run_analysis` directly (no cache, quota or GitHub API) and clones from the
local seed through `file://`; no product code changes. Expected cost: about 1.2 USD for the
10 analyses (0.10-0.12 USD each). If one run costs more than 0.5 USD the loop stops, writes
what exists and lists the rest as not run in `meta.json` (`stopped`). A failed run is saved
with `status: "error"` and the loop continues.

## Disclosures

- **Decoy `py-01-d2` was replaced before the freeze.** A hygiene pass of gitleaks over the
  templates showed the original decoy tripped gitleaks. Its result was therefore known in
  advance, and it was replaced by a new one before the freeze commit. The replacement was not run through gitleaks, or any scanner, before
  the freeze.
- **Broad `try/except` blocks that are not keyed under family 4** count as "wrong family" or
  unplanned. This is the author's decision, not an oversight in the key.
- **Real debt in the seeds with no key entry** is labelled "unplanned" by a human in the grades
  file. The key does not claim to list every flaw in the seeds.
- The seeds were written by the author, who also built the analyzer. This is not an
  independent benchmark.

## Notes on the run `results/2026-12-03-2053`

Read these next to `2026-12-03-2053.summary.json`. Nothing below changed a figure: the
matching rule, the key and the seeds are as frozen.

- **The Claude review failed in 3 of 10 runs** (seed-py run 5, seed-ts runs 3 and 4) with
  "respuesta LLM inválida: salida truncada". Those runs were still billed. The analyzer reports
  family 8 as `not_analyzed` but keeps family 5 as `ok` although its Claude half is missing. The report does warn that family 8
  was not analyzed, but says nothing about family 5, which scores higher for it (88 in seed-py
  run 5 against 61-67 in the other runs; 75 in seed-ts runs 3 and 4 against 0-42). This is a
  product finding. The summary excludes those runs from `5-llm` and `8` (`found_in` counts
  over the runs where the review ran).
- **Family 3, seed-py: 4 of 4 decoys hit.** All four come from a single osv-scanner finding:
  `anyio 4.9.0` (GHSA-5p39-cfhj-2xmp, GHSA-82r6-8w77-94w6), a real vulnerable transitive
  dependency that is not in `requirements.txt` and that the key did not list. osv reports it
  without a line, so under the written rule ("no lines: the file decides") it matches every
  decoy in the file. The figure is kept as the rule gives it; it is neither a planted-wrong
  entry nor a false positive on the decoy versions themselves.
- **No planted entry was found to be planted wrong.**
- **Labels** (`2026-12-03-2053.grades.json`, by the author): business logic in route handlers
  (seed-py `admin.py`, `reports.py`; seed-ts `admin.ts`) is real unplanned debt; a minimal README
  flagged as family 8 and a server startup `console.log` flagged as family 6 are false positives.

PR-mode evidence, which is a demonstration and not a measure, is in `pr_mode_evidence.md`.
