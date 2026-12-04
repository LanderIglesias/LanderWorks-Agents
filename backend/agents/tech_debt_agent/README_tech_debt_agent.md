# Technical Debt Analyzer

Static analyzer for public GitHub repositories (Python and JS/TS). It runs mature
scanners in parallel, has Claude read the highest-risk files for design and
"AI-written code" smells, and returns a 0-100 score with findings grouped in eight
families. Every finding cites `file:line`.

The report itself is written in Spanish.

**Portfolio:** [Technical Debt Analyzer case study](https://landerworks.com/proyectos/technical-debt/)

---

## What it detects

| # | Family | How |
|---|---|---|
| 1 | Secrets, including git history | gitleaks |
| 2 | Code vulnerabilities (SAST): SQL built from strings, `eval`/`exec`, `shell=True`, insecure deserialization, CORS `*` | semgrep with vendored rules, ruff `S` rules |
| 3 | Dependencies with known CVEs | osv-scanner |
| 4 | Error handling: swallowed errors and errors exposed to the client | semgrep rules, ruff `BLE` |
| 5 | Monoliths and duplication | lizard (complexity, duplicated blocks), plus Claude for design issues such as files mixing routes, business logic and data access |
| 6 | Debug leftovers: stray `print` / `console.log`, commented-out code | semgrep rules, ruff `T20` |
| 7 | Ghost tests: no tests, tests without assertions, `assert True`, tests that only check mocks | own static analysis (`ast` for Python, bounded block parsing for JS/TS) |
| 8 | AI-written code tells: narrating comments, generic names, giant try/except, reimplemented stdlib, tutorial boilerplate | Claude |

Nothing from the analyzed repository is executed: no tests, no dependency install.

---

## Pipeline

```
           clone (shallow, size-capped, temp dir)
                         |
   +--------+--------+---+----+-------------+------------+
   |        |        |        |             |            |
secrets   deps     sast   python_lint   complexity   ghost_tests     (in parallel)
gitleaks  osv     semgrep    ruff         lizard      ast / regex
   |        |        |        |             |            |
   +--------+--------+---+----+-------------+------------+
                         |
                      dedupe            same family + file + line counts once,
                         |              keeping the highest severity
                    llm_review          Claude reads the riskiest files (families 8 and 5)
                         |
                       report           per-family score, security gate, markdown
```

LangGraph orchestrates the graph. Cancellation (client disconnect on the SSE
endpoint) propagates to every running scanner, and the temp clone is always removed.

---

## Scoring

- Each finding weighs by severity: critical 10, high 5, medium 2, low 0.5.
- Families 1, 3 and 7 score `100 - 10 * weight`. The rest are normalized per KLOC
  (`100 - 3 * weight / KLOC`), so a medium-sized repo does not score 0 by default.
- The global score is the weighted average of the families that were analyzed. A
  family that could not be analyzed (tool missing, no lockfile, LLM error) is listed
  as such and does not count.
- **Security gate:** any critical finding in secrets, SAST or CVEs caps the global
  score at 40.
- Grades: A >= 90, B >= 75, C >= 60, D >= 40, F below.

---

## Hardening

The endpoint is public and processes untrusted repositories.

- URL validation: exact `github.com` host and an `owner/repo` path with an allowlisted
  character set. Public repositories only.
- Repository size checked through the GitHub API before cloning (200 MB), shallow
  clone with a timeout, and a 400 MB cap on the clone directory while it is written.
- Files over 300 KB, symlinks and vendored directories are skipped.
- Every external tool runs with a timeout, a bounded output size and cancellation.
  Tools get a minimal environment (PATH, HOME, temp dirs, locale, proxy and CA
  settings), never the API keys of the server.
- Config files from the analyzed repo (`.gitleaks.toml`, `.gitleaksignore`,
  `osv-scanner.toml`, inline `gitleaks:allow`) cannot silence findings.
- Repository content sent to Claude is wrapped as data, the prompt treats it as
  untrusted, and every cited line is checked against the real file; findings citing
  non-existent lines are dropped. Model text is escaped when rendering the report.
- The container runs as an unprivileged user.

---

## Cost limits

| Limit | Value |
|---|---|
| Analyses per day | 20 (global) |
| Monthly budget | 20 EUR |
| Rate limit per IP | 5/minute, 30/day |
| Concurrent analyses | 2 |
| Result cache | 24 h, keyed by repo and HEAD commit |

Before each analysis the maximum possible LLM cost is reserved; the reservation is
settled with the real cost afterwards; if the review fails after the call, it is
settled at the maximum. An analysis that fails or is cancelled before the LLM step
gives its daily slot back. Counters live in SQLite (WAL mode) so they survive
restarts. A cache hit costs nothing and does not use quota. Reports where a scanner
or the LLM failed for a transient reason (error, timeout, tool unavailable) are not
cached, so the next request retries.

Measured on three real repositories (2026-11-13): **0.10 to 0.12 USD per analysis**,
26 to 110 seconds.

---

## Configuration

| Variable | Required | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | Claude review. Without it, family 8 is reported as not analyzed. |
| `GITHUB_TOKEN` | no | Raises the GitHub API rate limit for repository metadata. |
| `TECH_DEBT_DB_PATH` | no | SQLite file for quota, budget and cache. Defaults to `backend/data/`. Point it at a mounted volume in production. |
| `TECH_DEBT_EUR_PER_USD` | no | Exchange rate for the monthly budget. Default `0.92`. |
| `TECH_DEBT_TRUST_CF_HEADER` | no | Set to `1` behind Cloudflare to rate-limit by `CF-Connecting-IP`. Only safe if the origin accepts traffic from Cloudflare alone; otherwise the header can be forged. Unset, the TCP peer address is used. |

The scanners are pinned in the `Dockerfile` (gitleaks 8.18.4, osv-scanner 2.7.1,
semgrep 1.163.0 in an isolated venv) with SHA-256 verified downloads. The versions
must match the constants in `scanners/`.

### Docker image size

Measured with `docker image ls` against the image without the scanners:

| | Before | After | Increase |
|---|---|---|---|
| On disk | 2.66 GB | 3.27 GB | +610 MB |
| Compressed | 589 MB | 716 MB | +127 MB |

semgrep accounts for 436 MB on disk, gitleaks and osv-scanner for 65 MB. semgrep is
kept because it is the only SAST coverage for JS/TS.

---

## API

```
POST /tech-debt/analyze
     Body: {"github_url": "https://github.com/owner/repo"}
     200:  report + {"cached": bool}
     400:  invalid URL, private or missing repository, repository too large
     429:  daily quota, monthly budget or rate limit reached
     503:  too many analyses in progress

POST /tech-debt/analyze/stream
     Same body. Server-Sent Events: {step, message, progress}
     Final event: {"step": "done", "report": {...}, "cached": bool}
              or  {"step": "error", "status": int, "message": str}
     Closing the connection cancels the analysis.

GET  /tech-debt/demo
     Demo page with live progress, markdown download and JSON download.
```

The report contains `schema_version`, `repo`, `head_sha`, `generated_at`, `score`,
`grade`, `security_gate_applied`, `families`, `top` (the 10 findings to fix first),
`not_analyzed` and `markdown`.

### JSON report and the `senior-cleanup` skill

The demo's **↓ DOWNLOAD REPORT (.json)** button saves the report without the
`markdown` key. Two fields make it usable by tools:

- `schema_version` (currently `1`) changes whenever the report format changes. It is
  also part of the cache key, so a cached report never comes back in an old format.
- Each finding has a `rule`: the scanner's own id (`debug-true`, `BLE001`, `GHSA-…`,
  `ghost-none`, `complexity-ccn`…), or `null` for findings from the Claude review.
  Secrets that only exist in git history use `history:<RuleID>`. CVE findings name
  the minimum version that fixes all of a package's advisories.

The local Claude Code skill in
[`tools/skills/senior-cleanup`](../../../tools/skills/senior-cleanup/README.md) reads
that JSON, fixes the findings in batches on a new branch and checks each batch with the
repository's own tests.

---

## Limitations

- Python and JS/TS only. Other languages are counted but not analyzed.
- Tests are never run, so coverage is not measured; family 7 is static.
- CVEs need pinned versions: a repo with only `pyproject.toml` or `package.json` and
  no lockfile or `requirements*.txt` gets family 3 as not analyzed.
- SAST rules match patterns, with no data-flow analysis. SQL built from strings is
  reported as high; it is critical (and triggers the security gate) only when a
  function parameter is interpolated directly. A value that reaches the query through
  an intermediate variable is therefore high, not critical.
- Claude reviews a selection of files within a fixed byte budget, not the whole repo,
  and returns at most 20 findings.
- Public repositories only.
- When the Claude review fails (for example a truncated response), family 8 is reported as
  not analyzed, but family 5 is still reported as complete with only its lizard half, and
  scores higher for it. The failed call is still billed. Seen in 3 of 10 analyses of the
  evaluation (`eval/README.md`). Not fixed: a family should be marked partial when one of its
  detectors fails.
- The debug rules (semgrep `console-log`, ruff `T20`) flag intended output too: a server's
  startup log and a CLI's own `print` calls. Not fixed: they need an exception for startup
  logs and CLI entry points.
- The minimum fixed version in CVE findings is chosen by comparing only the numbers in
  each version, so pre-releases (`1.0.0rc1` vs `1.0.0`) can be ordered wrongly and the
  suggested version may be off for those packages. Fix: `packaging.version` for PyPI
  and a semver comparator for npm (`_vkey` in `scanners/deps.py`).
- Running the repo's tests happens only locally: in the `senior-cleanup` skill, or inside
  the Phase 3 sandbox. The analysis endpoints never run them.

## Phase 3: PR mode (local only)

Phase 3 (creating PRs from the web demo) is designed to run locally with an allowlist of
repositories. Public deployment is out of scope.

After an analysis, the demo shows an **ABRIR PR** button for allowlisted repositories. The
host re-checks the repository, clones it at the analyzed commit, and runs the
`senior-cleanup` skill in headless mode inside a Docker sandbox. It then validates the
patches the agent produced, applies them to a pristine clone, scans them for secrets and
pushes a new `senior-cleanup/<sha7>` branch. Finally it opens a PR through the GitHub REST
API. Batches that need a human decision go into the PR description as proposals; they are
never committed.

### Requirements

- **Docker Desktop on Windows** is the reference environment. Linux hosts are not
  supported: the sandbox runs as UID 10001 and cannot write to the host-owned `work`/`out`
  mounts, which Docker Desktop maps for it. A run there would fail and still be charged the
  full reservation.
- Docker Desktop running, and the sandbox image and proxies built and started:

  ```bash
  docker compose -f docker-compose.sandbox.yml --profile build build sandbox   # image tech-debt-sandbox:latest
  ANTHROPIC_API_KEY=... KEYPROXY_ADMIN_TOKEN=... \
    docker compose -f docker-compose.sandbox.yml up -d --build                  # egress-proxy + keyproxy
  ```

- The API running **on the host** (not in a container), bound to loopback:
  `uvicorn backend.main:app --host 127.0.0.1 --port 8000`.
- Environment variables for the API:

  | Variable | Purpose |
  |---|---|
  | `TECH_DEBT_FIX_ENABLED=1` | Turns the mode on. Without it every `/tech-debt/fix/*` route returns 404. |
  | `TECH_DEBT_FIX_ALLOWLIST` | Comma-separated `owner/repo` list. Only these can be fixed. |
  | `GITHUB_FIX_TOKEN` | Fine-grained token: only the allowlisted repos, **Contents** and **Pull requests** read/write, no **Workflows**. |
  | `KEYPROXY_ADMIN_TOKEN` | Must be the same value given to the compose. |
  | `TECH_DEBT_FIX_DB_PATH` | Optional. SQLite file for the PR-mode budget (default `backend/data/tech_debt_fix.sqlite3`). |

- Set a spending limit on the Anthropic key in the Anthropic console as an extra safety net.

`GET /tech-debt/fix/config` tells the demo whether the mode is ready. It returns
`enabled: false` with a `reason` when Docker is down or the image is missing. It does the
same when keyproxy does not answer `/health`, or rejects the host's `KEYPROXY_ADMIN_TOKEN`
on `/usage`. In those cases the button is shown disabled, with the reason under it.

### How secrets and the network are handled

- The Anthropic key lives only in `keyproxy`. The agent container talks to `keyproxy`
  over an internal network. `keyproxy` forwards only `POST /v1/messages` (and
  `count_tokens`) for the models in `KEYPROXY_MODELS` (only Sonnet; the real runs never
  asked for Haiku). It adds the key and drops the agent's own
  `x-api-key`/`authorization` headers.
- The host reads only what the agent leaves in `/out`, and only after checking it. A
  symlink, junction, hard link, special file or file over 1 MB there stops the run with
  no PR, so the container cannot make the host read, and publish, a file outside `/out`.
  `/out` is not mounted during `install`.
- The GitHub token never enters a container. Push and PR creation run on the host. The
  token travels only in the git process environment (`http.extraHeader`) and in the
  `Authorization` header of the HTTP client, never in argv, URLs, disk or logs.
- Two phases, two internal networks. `install` reaches only `egress-proxy` (tinyproxy,
  CONNECT to `pypi.org`, `files.pythonhosted.org` and `registry.npmjs.org` on 443, default
  deny). `agent` reaches only `keyproxy`. Neither reaches the host. A network test checks
  that `host.docker.internal:8000`, `:5432` and `:5434` do not answer from either network.
- The containers run as a non-root user with `--cap-drop ALL`, 2 GB of memory, 2 CPUs,
  512 PIDs, a 5 min (`install`) / 20 min (`agent`) timeout, and a 1 GB cap on the working
  tree (installed dependencies in `.deps/` and `node_modules/` do not count).
- Patches are checked before they touch a clean clone. Patches that change `.github/`,
  file modes, symlinks or submodules are rejected, as are patches over 1 MB or 200 files.
  `git am` runs with an empty hooks folder, so hooks planted by the repo never run.
- gitleaks scans the new commits and the PR description. A finding stops the run before
  anything is pushed.
- The push always goes to a new branch (`senior-cleanup/<sha7>`, with a timestamp suffix
  if it exists), never with `--force`. Re-running on the same commit while its PR is open
  returns that PR without spending anything.
- The `/tech-debt/fix/*` endpoints accept only `Host` and `Origin` values of
  `localhost`/`127.0.0.1` on the API's real socket port (DNS rebinding and CSRF defence).
  They allow one run at a time, and the stream is limited to 3 per minute and 10 per day.

### Cost

- A separate `CostGuard` allows 5 runs per day and a monthly budget of 10 €, and reserves
  2 USD before the agent phase.
- `keyproxy` enforces that 2 USD as a hard cap within a run. Billed requests go through
  one at a time and the cap is checked right before each one is forwarded, so only the
  last request can go over it. A stream cut before its final usage event is charged as if
  it had produced `max_tokens`.
- The run is settled with what `keyproxy` counted, or with the full reservation if that
  cannot be read or the agent phase was cut short (timeout or cancellation), since the
  request in flight may not be counted yet. The previous analysis is billed by the Phase 1 limits as usual.

### Remaining risks and known limits

- During the `agent` phase, code from the analyzed repo can call `keyproxy` and spend
  tokens up to the run's cap. It cannot read the key or reach any other domain. During
  `install`, dependencies run code with access to the package registries, but there is no
  secret in that container to steal.
- `docker-compose.sandbox.yml` accepts empty `ANTHROPIC_API_KEY` and `KEYPROXY_ADMIN_TOKEN`
  (`${VAR:-}`), so `down` and `build` do not ask for secrets. `keyproxy` refuses to start
  without them: `up -d` without the variables leaves it in a restart loop, and
  `/tech-debt/fix/config` reports that keyproxy does not answer. The host needs the same
  `KEYPROXY_ADMIN_TOKEN` as the compose.
- The host does not trust the agent's `progress.json`. Every commit must belong to a batch
  marked `applied`/`kept_red`, and every such batch must have a commit, or no PR is
  opened. This came from a real run where a partly applied batch was marked `skipped`.
  The headless skill was updated to keep states consistent, and the problem did not come
  back in the five real runs of Phase B. If it happens again, the run ends with a clear
  error and no PR.
- The analyzer drops an AI-review finding when a tool already reported the same file and
  an overlapping line range (the tool wins). Design findings (family 5) are left out of
  that filter, because they cover whole functions and would hide real problems. The cost:
  a near-duplicate can slip through, such as a design note about a debug `print` that an
  automatic batch already removed. The agent marks it as already solved in the proposal.
- Cached analyses (24 h per commit) are not invalidated when the analyzer changes. After
  an analyzer fix, delete the row from the `cache` table or wait a day.
- `find_open_pr` looks only at the first 100 open PRs of the repository; with more, a
  re-run could open a second PR for the same commit.
- In the demo progress, the analysis appears as a single `analyze` step. Its inner steps
  are not streamed.
- `real_deps` (the production wiring) and `find_open_pr` against the real GitHub API are
  covered only by the end-to-end runs, not by the test suite, which uses fakes for GitHub,
  Docker and keyproxy. Those runs passed: see the example PR on
  `LanderIglesias/senior-cleanup-demo-py` (#3).

Out of scope: public deployment of PR mode, private repositories, a visual redesign of the
demo.

---

## Running locally

The binary scanners are easiest to get through Docker:

```bash
docker build -t ai-portfolio .
docker run --rm -p 8000:8000 -e ANTHROPIC_API_KEY ai-portfolio
# http://localhost:8000/tech-debt/demo
```

Without Docker, `pip install -r requirements.txt` plus gitleaks, osv-scanner and
semgrep on the `PATH`. Missing scanners are reported as "not analyzed".

On Windows, the same pinned versions work natively: the `windows_x64` / `windows_amd64.exe`
release assets of gitleaks 8.18.4 and osv-scanner 2.7.1 (check them against the release
checksum files), and `uv tool install semgrep==1.163.0` for semgrep in its own environment.
Putting the three executables in `.venv/Scripts` is enough for the scanners and the tests to
find them. Git checks files out with CRLF there, so the regex rules accept both line endings.

Tests: `pytest tests/tech_debt_agent`. Tests that need a binary are skipped when it
is not installed; CI installs all three.

---

## Project structure

```
backend/agents/tech_debt_agent/
├── api.py               # endpoints, limits, cache, cancellable SSE
├── cost_guard.py        # SQLite: daily quota, monthly budget, result cache
├── engine.py            # LangGraph graph
├── repo_fetcher.py      # URL validation, size checks, clone, file listing
├── tools.py             # subprocess runner with timeout and cancellation
├── findings.py          # finding model and line-reference validation
├── llm_reviewer.py      # Claude review via tool use
├── scoring.py           # family scores, security gate, global score
├── report_generator.py  # report dict and markdown
├── demo_template.py     # demo page
├── fix/                 # Phase 3 PR mode: config, sandbox runner, patches, secrets gate, GitHub, SSE API
├── sandbox/             # sandbox image, tinyproxy config, keyproxy
├── scanners/            # secrets, deps, sast, python_lint, complexity, ghost_tests
├── rules/               # vendored semgrep rules
└── rule_tests/          # semgrep rule test cases
```
