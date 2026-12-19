"""Run the examiner. The harness only reads pass/fail and failing rule ids."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from harness.config import Settings


class Gate:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def run(self, mold_path: Path, app_url: str, practice_url: str, token: str, webhook_secret: str) -> dict:
        script = self.settings.repo_root / "checks-private" / "examiner.py"
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PYTHONPATH": str(self.settings.repo_root / "checks-private"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        # The examiner model slot is not the builder model. No builder source is passed.
        if self.settings.examiner_model:
            env["EXAMINER_MODEL"] = self.settings.examiner_model
        command = [
            sys.executable,
            str(script),
            "--mold",
            str(mold_path),
            "--app-url",
            app_url,
            "--practice-url",
            practice_url,
            "--token",
            token,
            "--webhook-secret",
            webhook_secret,
        ]
        examiner_user = os.environ.get("HARNESS_EXAMINER_USER", "").strip()
        if examiner_user:
            # The directory is mode 700 and owned by that user. sudo keeps the clean env.
            command = [
                "sudo",
                "-n",
                "-u",
                examiner_user,
                "--preserve-env=PATH,HOME,PYTHONPATH,PYTHONDONTWRITEBYTECODE,EXAMINER_MODEL",
                "--",
                *command,
            ]
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
            cwd=str(self.settings.repo_root),
        )
        parsed = _last_json(completed.stdout)
        notes = "\n".join(
            line for line in (completed.stdout or "").splitlines() if line.strip() and not line.strip().startswith("{")
        )
        detail = (notes or completed.stderr or "")[-1500:]
        if parsed is None:
            return {
                "passed": False,
                "failing_rule_ids": ["examiner-output"],
                "detail": detail or (completed.stderr or completed.stdout or "")[-500:],
            }
        return {
            "passed": bool(parsed.get("passed")),
            "failing_rule_ids": list(parsed.get("failing_rule_ids") or []),
            "detail": detail,
        }


def _last_json(text: str) -> dict | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                return None
    return None
