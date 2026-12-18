"""Append-only JSONL ledger. One file per stream under the ledger directory."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Ledger:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(self, stream: str, row: dict[str, Any]) -> dict[str, Any]:
        safe = stream.replace("/", "").replace("..", "")
        if not safe:
            raise ValueError("ledger stream name is empty")
        record = dict(row)
        record.setdefault("ts", datetime.now(timezone.utc).isoformat())
        line = json.dumps(record, sort_keys=True, default=str)
        path = self.directory / f"{safe}.jsonl"
        with self._lock:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return record

    def read(self, stream: str) -> list[dict[str, Any]]:
        path = self.directory / f"{stream}.jsonl"
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows
