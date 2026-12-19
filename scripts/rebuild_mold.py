#!/usr/bin/env python3
"""Rebuild molds/<product>.json from conversations/ and existing tool lists."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from harness.extract import extract_records  # noqa: E402
from harness.mold import build_mold, map_tools, write_mold  # noqa: E402


def main() -> int:
    product = "larkspur-order-1"
    conv = ROOT / "conversations" / product
    records = []
    for path in sorted(conv.glob("*.json")):
        if path.name in {"view.json", "tools.json"}:
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        record["product_id"] = product
        record["source"] = f"conversations/{product}/{path.name}"
        records.append(record)
    purpose = ""
    existing = ROOT / "molds" / f"{product}.json"
    if existing.is_file():
        purpose = str(json.loads(existing.read_text(encoding="utf-8")).get("purpose") or "")
        records.insert(0, {"answer": purpose, "source": f"order:{product}:seed-1", "product_id": product, "n": 0})
    names: list[str] = []
    tools_path = conv / "tools.json"
    if tools_path.is_file():
        listed = json.loads(tools_path.read_text(encoding="utf-8"))
        names = [str(item.get("name")) for item in listed if isinstance(item, dict) and item.get("name")]
    schemas = {}
    if tools_path.is_file():
        for item in json.loads(tools_path.read_text(encoding="utf-8")):
            if isinstance(item, dict) and item.get("name"):
                schemas[item["name"]] = item.get("inputSchema") or {}
    extraction = extract_records(records)
    mold = build_mold(
        product_id=product,
        version="1.1.0",
        purpose=purpose,
        extraction=extraction,
        tools=map_tools(names),
        tool_names=names,
        tool_schemas=schemas,
        previous={"parameter_sets": {"current": {}}},
        change_effective="2026-03-10T13:00:00Z",
    )
    out = ROOT / "molds" / f"{product}.json"
    write_mold(out, mold)
    _copy_issues(product)
    _write_commits(product)
    return 0


def _copy_issues(product: str) -> None:
    src = ROOT / "data" / "work" / "products" / product / "issues"
    dest = ROOT / "ledger" / "product-issues" / product
    dest.mkdir(parents=True, exist_ok=True)
    if not src.is_dir():
        return
    for path in src.glob("ISSUE-*.md"):
        (dest / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def _write_commits(product: str) -> None:
    repo = ROOT / "data" / "work" / "products" / product
    out = ROOT / "ledger" / "product-commits.jsonl"
    if not (repo / ".git").exists():
        return
    log = subprocess.check_output(
        ["git", "log", "--format=%H\t%aI\t%an\t%ae\t%s"],
        cwd=repo,
        text=True,
    )
    lines = []
    for row in log.splitlines():
        sha, ts, name, email, subject = (row.split("\t", 4) + [""] * 5)[:5]
        lines.append(
            json.dumps(
                {
                    "product": product,
                    "commit": sha,
                    "ts": ts,
                    "author": name,
                    "email": email,
                    "subject": subject,
                    "source": "product git log",
                },
                sort_keys=True,
            )
        )
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
