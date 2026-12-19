"""Product repositories and issues. Commits name the issue and the run."""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from harness.config import Settings
from scripts.secret_scan import scan


HARNESS_AUTHOR_NAME = "verified-delivery-harness"
HARNESS_AUTHOR_EMAIL = "harness@verified-delivery.local"


class GitHome:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.author_name = os.environ.get("HARNESS_GIT_AUTHOR_NAME") or HARNESS_AUTHOR_NAME
        self.author_email = os.environ.get("HARNESS_GIT_AUTHOR_EMAIL") or HARNESS_AUTHOR_EMAIL

    def ensure_repo(self, product_id: str, root: Path | None = None) -> Path:
        base = Path(root) if root is not None else self.settings.workdir
        path = (base / "products" / _safe(product_id)).resolve()
        path.mkdir(parents=True, exist_ok=True)
        if not (path / ".git").exists():
            try:
                self._git(path, ["init", "-b", "main"])
            except subprocess.CalledProcessError:
                self._git(path, ["init"])
        (path / "issues").mkdir(exist_ok=True)
        return path

    def open_issue(self, repo: Path, title: str, body: str) -> str:
        existing = sorted((repo / "issues").glob("ISSUE-*.md"))
        issue_id = f"ISSUE-{len(existing) + 1}"
        (repo / "issues" / f"{issue_id}.md").write_text(
            f"# {issue_id} {title}\n\n{body}\n",
            encoding="utf-8",
        )
        return issue_id

    def commit(self, repo: Path, issue_id: str, run_id: str, subject: str) -> str:
        self._wait_if_needed(repo)
        problems = scan([path for path in repo.rglob("*") if path.is_file() and ".git" not in path.parts])
        if problems:
            raise RuntimeError("secret scan failed: " + "; ".join(problems))
        self._git(repo, ["add", "-A"])
        status = self._git(repo, ["status", "--porcelain"])
        if not status.strip():
            return self.rev(repo)
        message = f"{subject}\n\nissue: {issue_id}\nrun: {run_id}\n"
        self._git(repo, ["commit", "-m", message])
        return self.rev(repo)

    def rev(self, repo: Path) -> str:
        return self._git(repo, ["rev-parse", "HEAD"]).strip()

    def _wait_if_needed(self, repo: Path) -> None:
        """Never back-date. Submission products wait until the Friday window."""
        if not self.settings.friday_guard:
            return
        try:
            repo.resolve().relative_to(self.settings.workdir.resolve())
        except ValueError:
            return
        target = datetime.fromisoformat(self.settings.product_commit_not_before)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if now < target:
            time.sleep((target - now).total_seconds())

    def _git(self, repo: Path, args: list[str]) -> str:
        # Identity is process env only. Do not write git config.
        env = os.environ.copy()
        env["GIT_AUTHOR_NAME"] = self.author_name
        env["GIT_AUTHOR_EMAIL"] = self.author_email
        env["GIT_COMMITTER_NAME"] = self.author_name
        env["GIT_COMMITTER_EMAIL"] = self.author_email
        completed = subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return completed.stdout


def _safe(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value)
