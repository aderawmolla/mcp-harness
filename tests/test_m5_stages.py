"""Product commits name the issue and the run. The builder scratch has no checks."""

from __future__ import annotations

import subprocess
from pathlib import Path

from harness.config import Settings
from harness.git_home import GitHome
from harness.ledger import Ledger
from harness.stages import Stages


def test_implement_commits_issue_and_run_without_checks(tmp_path: Path) -> None:
    settings = Settings.from_env().model_copy(
        update={
            "workdir": tmp_path / "work",
            "friday_guard": False,
            "repo_root": Path(__file__).resolve().parents[1],
        }
    )
    ledger = Ledger(tmp_path / "ledger")
    git = GitHome(settings)
    repo = git.ensure_repo("sample-product", tmp_path)
    mold = {
        "product_id": "sample-product",
        "version": "1.0.0",
        "purpose": "Answer tickets from the mold.",
        "rules": [
            {
                "id": "R-virtual-now",
                "text": "Use virtual_now.",
                "default": True,
                "default_reason": "Factory contract.",
            }
        ],
        "tools": [{"name": "helpdesk_get_ticket"}],
        "open_questions": [],
    }
    run_id = "run-m5"
    sha = Stages(settings, git, ledger).implement(repo, mold, run_id)
    assert (repo / "engine.py").is_file()
    assert (repo / "mold.json").is_file()
    assert not (repo / "checks-private").exists()
    assert not (repo / "examiner.py").exists()
    message = subprocess.check_output(["git", "log", "-1", "--format=%B"], cwd=repo, text=True)
    assert "issue: ISSUE-" in message
    assert f"run: {run_id}" in message
    assert sha
    rows = ledger.read("stages")
    assert rows[-1]["stage"] == "implement"
    assert rows[-1]["commit"] == sha
    assert rows[-1]["harness"]
    assert rows[-1]["why"]
