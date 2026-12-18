#!/usr/bin/env python3
"""Check that published numbers trace to files and that history has no secrets."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.secret_scan import BANNED, WHSEC, _key_material_is_long, scan  # noqa: E402

SHA = re.compile(r"\b[0-9a-f]{7,40}\b")


def main() -> int:
    problems: list[str] = []
    problems.extend(scan())
    problems.extend(_history_secrets())
    problems.extend(_results_trace())
    problems.extend(_release_commits())
    if problems:
        print("\n".join(problems))
        return 1
    print("audit ok")
    return 0


def _history_secrets() -> list[str]:
    try:
        commits = subprocess.check_output(["git", "rev-list", "--all"], cwd=ROOT, text=True).split()
    except subprocess.CalledProcessError:
        return ["git rev-list failed"]
    problems = []
    for commit in commits:
        show = subprocess.check_output(["git", "show", "--format=", commit], cwd=ROOT, text=True, errors="replace")
        for pattern in BANNED:
            if pattern.search(show):
                problems.append(f"{commit[:12]}: matched {pattern.pattern}")
        for match in WHSEC.finditer(show):
            if _key_material_is_long(match.group(1)):
                problems.append(f"{commit[:12]}: long webhook secret")
    return problems


def _results_trace() -> list[str]:
    path = ROOT / "RESULTS.md"
    if not path.is_file():
        return ["RESULTS.md is missing"]
    problems = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if "not measured" in line or not re.search(r"\d", line):
            continue
        if "Source:" in line or "ledger/" in line or "deliveries/" in line or line.startswith("#") or line.startswith("|"):
            continue
        problems.append(f"RESULTS.md:{number}: number without a source file")
    return problems


def _release_commits() -> list[str]:
    path = ROOT / "RELEASES.md"
    if not path.is_file():
        return ["RELEASES.md is missing"]
    text = path.read_text(encoding="utf-8")
    if "not measured" in text and "No routing rows" in text:
        return []
    problems = []
    products = ROOT / "products"
    for sha in SHA.findall(text):
        if not products.is_dir():
            problems.append(f"RELEASES.md names {sha} but products/ is absent")
            continue
        found = False
        for repo in products.iterdir():
            if not (repo / ".git").exists():
                continue
            probe = subprocess.run(
                ["git", "cat-file", "-t", sha],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0:
                found = True
                break
        if not found:
            problems.append(f"RELEASES.md commit {sha} is not in a product repo")
    return problems


if __name__ == "__main__":
    raise SystemExit(main())
