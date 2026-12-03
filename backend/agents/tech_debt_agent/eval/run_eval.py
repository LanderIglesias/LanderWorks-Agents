"""Harness: builds the two seeds, analyses each one `runs` times with the real analyzer and
writes `<repo>-r<k>.json` + `meta.json` for report.py. No product code is touched: the clone
is redirected to the local seed through `file://` by patching `engine.clone_repo`.

Real scanners (gitleaks, osv-scanner, semgrep) must be installed (`.venv/Scripts` on Windows)
and ANTHROPIC_API_KEY set. Run: python -m backend.agents.tech_debt_agent.eval.run_eval
"""

import functools
import json
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from .. import engine
from ..repo_fetcher import RepoMeta, clone_repo
from .build_seeds import SEEDS, build_seed

EVAL = Path(__file__).resolve().parent
FROZEN = ["eval/seeds", "eval/answer_key.json", "eval/build_seeds.py"]
MAX_RUN_COST_USD = 0.5


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=EVAL, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return out.stdout.strip()


def _frozen_dirty() -> str:
    # Paths are relative to the agent directory, one level above eval/.
    return _git("status", "--porcelain", "--", *(f"../{p}" for p in FROZEN))


def _analyzer_dirty() -> str:
    # Any change under the agent directory (eval/results/ excluded) means HEAD is not the code that ran.
    return _git("status", "--porcelain", "--", "..", ":(exclude)results")


def main(runs: int = 5, out: Path | None = None) -> Path:
    if _frozen_dirty():
        raise SystemExit("freeze rule: seeds, answer_key.json or build_seeds.py have changes")
    if _analyzer_dirty():
        raise SystemExit("analyzer has uncommitted changes: commit them so analyzer_commit is true")
    # Last commit that touched the frozen files = the freeze commit recorded in the results.
    freeze = _git("log", "-1", "--format=%H", "--", *(f"../{p}" for p in FROZEN))
    analyzer = _git("rev-parse", "HEAD")
    out = Path(out) if out else EVAL / "results"
    out = out / datetime.now().strftime("%Y-%m-%d-%H%M")
    out.mkdir(parents=True)

    plan = [(name, k) for name in SEEDS for k in range(1, runs + 1)]
    written, stopped, heads, interrupted = 0, None, {}, True
    try:
        with tempfile.TemporaryDirectory(prefix="tech_debt_eval_") as tmp:
            dirs = {n: Path(tmp) / n for n in SEEDS}
            heads = {n: build_seed(n, dirs[n]) for n in SEEDS}
            original = engine.clone_repo
            try:
                for i, (name, k) in enumerate(plan):
                    engine.clone_repo = functools.partial(
                        clone_repo, _url_override=dirs[name].as_uri()
                    )
                    meta = RepoMeta("seed", name, 0, "main", heads[name])
                    rec = {
                        "repo": name,
                        "run": k,
                        "status": "ok",
                        "report": None,
                        "cost_usd": 0.0,
                        "error": None,
                    }
                    try:
                        rec["report"], rec["cost_usd"] = engine.run_analysis(
                            meta, threading.Event(), lambda event: None
                        )
                    # ponytail: a run that raises records cost 0.0 (run_analysis returns cost only on success).
                    except Exception as e:  # a failed run is data, the loop goes on
                        rec["status"], rec["error"] = "error", f"{type(e).__name__}: {e}"
                    (out / f"{name}-r{k}.json").write_text(
                        json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                    )
                    written += 1
                    if rec["cost_usd"] > MAX_RUN_COST_USD:
                        stopped = {
                            "reason": f"run {name}-r{k} cost {rec['cost_usd']} USD > {MAX_RUN_COST_USD}",
                            "not_run": [f"{n}-r{j}" for n, j in plan[i + 1 :]],
                        }
                        break
            finally:
                engine.clone_repo = original
        interrupted = False
    finally:
        # Written even on KeyboardInterrupt/exception so report.py can still summarise what was spent.
        meta_out = {
            "runs": runs,
            "repos": len(SEEDS),
            "analyses": written,
            "freeze_commit": freeze,
            "analyzer_commit": analyzer,
            "seed_heads": heads,
        }
        if stopped:
            meta_out["stopped"] = stopped
        if interrupted:
            meta_out["interrupted"] = True
            meta_out["not_run"] = [f"{n}-r{j}" for n, j in plan[written:]]
        (out / "meta.json").write_text(
            json.dumps(meta_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return out


if __name__ == "__main__":
    print(main(int(sys.argv[1]) if len(sys.argv) > 1 else 5))
