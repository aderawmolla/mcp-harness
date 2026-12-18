#!/usr/bin/env python3
"""Fail if tracked or staged files look like secrets.

Test fixtures may use short obvious values. A whsec_ key that decodes to
24 bytes or more is treated as a real secret in any path.
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BANNED = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
]
_PREFIX = "wh" + "sec_"
WHSEC = re.compile(re.escape(_PREFIX) + r"([A-Za-z0-9+/=]{16,})")
SKIP_DIRS = {".git", ".venv", "__pycache__", "data", "products", "scratch", ".pytest_cache"}


def _tracked_files() -> list[Path]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        out = ""
    files = [ROOT / line for line in out.splitlines() if line.strip()]
    if files:
        return files
    found = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        found.append(path)
    return found


def _key_material_is_long(token: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9+/=]+", token):
        return False
    pad = "=" * (-len(token) % 4)
    try:
        raw = base64.b64decode(token + pad, validate=True)
    except Exception:
        return False
    return len(raw) >= 24


def scan(paths: list[Path] | None = None) -> list[str]:
    problems = []
    for path in paths or _tracked_files():
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        try:
            rel = path.relative_to(ROOT)
        except ValueError:
            rel = path
        for pattern in BANNED:
            if pattern.search(text):
                problems.append(f"{rel}: matched {pattern.pattern}")
        for match in WHSEC.finditer(text):
            if _key_material_is_long(match.group(1)):
                problems.append(f"{rel}: long whsec_ secret")
    return problems


def main() -> int:
    problems = scan()
    if problems:
        print("secret scan failed:", file=sys.stderr)
        for item in problems:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"secret scan ok ({len(_tracked_files())} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
