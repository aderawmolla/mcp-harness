"""Analyse, plan, implement, and evaluate. Builders see the mold and app_base only."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from harness.config import Settings
from harness.git_home import GitHome
from harness.ledger import Ledger
from harness.mold import write_mold
from harness.router import route_stage

APP_FILES = ["engine.py", "classify.py", "toolclient.py", "server.py", "main.py"]


class Stages:
    def __init__(self, settings: Settings, git: GitHome, ledger: Ledger) -> None:
        self.settings = settings
        self.git = git
        self.ledger = ledger

    def analyse(self, repo: Path, mold: dict, run_id: str) -> str:
        return self._record(
            repo,
            mold,
            run_id,
            "analyse",
            "Summarise the mold",
            lambda: _write(
                repo / "analysis.md",
                _analysis(mold),
            ),
        )

    def plan(self, repo: Path, mold: dict, run_id: str) -> str:
        return self._record(
            repo,
            mold,
            run_id,
            "plan",
            "Plan the product files",
            lambda: _write(repo / "plan.md", _plan(mold)),
        )

    def implement(self, repo: Path, mold: dict, run_id: str) -> str:
        def act() -> None:
            scratch = Path(tempfile.mkdtemp(prefix="builder-"))
            try:
                base = self.settings.repo_root / "templates" / "app_base"
                for name in APP_FILES:
                    shutil.copy(base / name, scratch / name)
                write_mold(scratch / "mold.json", mold)
                if (scratch / "checks-private").exists() or (scratch / "examiner.py").exists():
                    raise RuntimeError("builder scratch received checks")
                subprocess.run(
                    [sys.executable, "-m", "compileall", "-q", str(scratch)],
                    check=True,
                    cwd=scratch,
                    env={"PATH": os_path(), "PYTHONDONTWRITEBYTECODE": "1"},
                )
                for item in scratch.iterdir():
                    target = repo / item.name
                    if item.is_file():
                        shutil.copy(item, target)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)

        return self._record(repo, mold, run_id, "implement", "Materialise the product from the mold", act)

    def evaluate(self, repo: Path, mold: dict, run_id: str, result: dict) -> str:
        def act() -> None:
            failing = ", ".join(result.get("failing_rule_ids") or []) or "none"
            _write(
                repo / "evaluation.json",
                '{"passed": %s, "failing_rule_ids": %s}\n'
                % ("true" if result.get("passed") else "false", _json_list(result.get("failing_rule_ids") or [])),
            )
            _write(repo / "evaluation.md", f"passed: {bool(result.get('passed'))}\nfailing rules: {failing}\n")

        return self._record(repo, mold, run_id, "evaluate", "Record the gate result", act)

    def _record(self, repo: Path, mold: dict, run_id: str, stage: str, title: str, act) -> str:
        decision = route_stage(stage, self.settings)
        issue = self.git.open_issue(repo, title, decision["why"])
        started = time.perf_counter()
        outcome = "pass"
        try:
            act()
        except Exception:
            outcome = "fail"
            raise
        finally:
            sha = ""
            if outcome == "pass":
                sha = self.git.commit(repo, issue, run_id, f"{stage}: {title}")
            self.ledger.append(
                "stages",
                {
                    "product": mold.get("product_id"),
                    "stage": stage,
                    "harness": decision["harness"],
                    "model": decision["model"],
                    "tokens": 0,
                    "cost": "0",
                    "seconds": f"{time.perf_counter() - started:.6f}",
                    "outcome": outcome,
                    "commit": sha,
                    "run_id": run_id,
                    "issue": issue,
                    "why": decision["why"],
                },
            )
        return sha


def _analysis(mold: dict) -> str:
    lines = [
        f"# Analysis {mold.get('product_id')} {mold.get('version')}",
        "",
        mold.get("purpose") or "",
        "",
        "## Rules",
    ]
    for rule in mold.get("rules") or []:
        source = rule.get("source") or f"DEFAULT: {rule.get('default_reason')}"
        lines.append(f"- {rule.get('id')}: {rule.get('text')} ({source})")
    if mold.get("open_questions"):
        lines.append("")
        lines.append("## Open questions")
        lines.extend(f"- {item}" for item in mold["open_questions"])
    return "\n".join(lines) + "\n"


def _plan(mold: dict) -> str:
    return (
        f"# Plan {mold.get('version')}\n\n"
        "Copy templates/app_base into this repo and write mold.json.\n"
        "The release is gated outside this repo. This plan does not list hidden checks.\n"
        f"Tools: {', '.join(item.get('name', '') for item in mold.get('tools') or [])}\n"
    )


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _json_list(items: list[str]) -> str:
    import json

    return json.dumps(items)


def os_path() -> str:
    import os

    return os.environ.get("PATH", "")
