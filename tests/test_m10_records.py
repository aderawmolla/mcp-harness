"""Record scripts copy figures from ledger files and do not invent them."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_results_use_only_ledger_numbers(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    deliveries = tmp_path / "deliveries"
    ledger.mkdir()
    deliveries.mkdir()
    (ledger / "stages.jsonl").write_text(
        json.dumps(
            {
                "product": "p",
                "stage": "implement",
                "seconds": "1.25",
                "cost": "0",
                "tokens": 0,
                "outcome": "pass",
                "commit": "abc1234",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (ledger / "routing.jsonl").write_text(
        json.dumps(
            {
                "product_id": "p",
                "from_version": None,
                "to_version": "1.0.0",
                "reason": "initial release passed the gate",
                "in_flight_finished": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (deliveries / "run.jsonl").write_text(
        json.dumps({"request_id": "r", "served_by_version": "1.0.0", "status": "handled"}) + "\n",
        encoding="utf-8",
    )
    releases = tmp_path / "RELEASES.md"
    results = tmp_path / "RESULTS.md"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_records.py"),
            "--ledger",
            str(ledger),
            "--deliveries",
            str(deliveries),
            "--releases",
            str(releases),
            "--results",
            str(results),
        ],
        check=True,
    )
    text = results.read_text(encoding="utf-8")
    assert "1.25" in text
    assert "ledger/stages.jsonl" in text
    assert "1.0.0" in releases.read_text(encoding="utf-8")
    assert "abc1234" in releases.read_text(encoding="utf-8")


def test_empty_sources_stay_unmeasured(tmp_path: Path) -> None:
    releases = tmp_path / "RELEASES.md"
    results = tmp_path / "RESULTS.md"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_records.py"),
            "--ledger",
            str(tmp_path / "missing-ledger"),
            "--deliveries",
            str(tmp_path / "missing-deliveries"),
            "--releases",
            str(releases),
            "--results",
            str(results),
        ],
        check=True,
    )
    assert "not measured" in results.read_text(encoding="utf-8")
    assert "not measured" in releases.read_text(encoding="utf-8")
