"""The mutation report must show every planted bug caught. The test does not encode checks."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_planted_bugs_are_caught(tmp_path: Path) -> None:
    report_path = tmp_path / "mutations.json"
    doc_path = ROOT / "checks-private" / "MUTATIONS.md"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "checks-private" / "mutate.py"),
            "--report",
            str(report_path),
            "--write-doc",
            str(doc_path),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["baseline"]["passed"] is True
    assert len(report["mutations"]) >= 5
    for item in report["mutations"]:
        assert item["caught"] is True
        assert item["failing_rule_ids"]
        assert item["id"] in doc_path.read_text(encoding="utf-8")
