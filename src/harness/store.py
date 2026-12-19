"""SQLite persistence. Idempotency keys are unique constraints."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    product_id TEXT,
                    kind TEXT NOT NULL,
                    client_name TEXT,
                    request_text TEXT,
                    world_json TEXT,
                    virtual_now TEXT,
                    state TEXT NOT NULL,
                    stage TEXT,
                    note TEXT,
                    release TEXT,
                    error TEXT,
                    acceptance_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS webhook_receipts (
                    webhook_id TEXT PRIMARY KEY,
                    response_body TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    request_id TEXT PRIMARY KEY,
                    product_id TEXT,
                    run_id TEXT,
                    kind TEXT,
                    status TEXT,
                    served_by_version TEXT,
                    summary TEXT,
                    body_json TEXT,
                    seconds TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS versions (
                    product_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    port INTEGER,
                    pid INTEGER,
                    workdir TEXT,
                    commit_sha TEXT,
                    status TEXT,
                    PRIMARY KEY (product_id, version)
                );
                CREATE TABLE IF NOT EXISTS routing (
                    product_id TEXT PRIMARY KEY,
                    version TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS event_ids (
                    event_id TEXT PRIMARY KEY,
                    webhook_id TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS relay_inbox (
                    message_id TEXT PRIMARY KEY,
                    item_json TEXT NOT NULL,
                    reply_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS question_budget (
                    order_id TEXT PRIMARY KEY,
                    used INTEGER NOT NULL
                );
                """
            )
            self._conn.commit()

    def insert_order(self, row: dict[str, Any]) -> bool:
        """Insert an order. Return False when order_id already exists."""
        now = utc_now()
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO orders (
                        order_id, run_id, product_id, kind, client_name, request_text,
                        world_json, virtual_now, state, stage, note, release, error,
                        acceptance_json, created_at, updated_at
                    ) VALUES (
                        :order_id, :run_id, :product_id, :kind, :client_name, :request_text,
                        :world_json, :virtual_now, :state, :stage, :note, :release, :error,
                        :acceptance_json, :created_at, :updated_at
                    )
                    """,
                    {
                        "order_id": row["order_id"],
                        "run_id": row["run_id"],
                        "product_id": row.get("product_id"),
                        "kind": row["kind"],
                        "client_name": row.get("client_name", ""),
                        "request_text": row.get("request_text", ""),
                        "world_json": json.dumps(row.get("world") or {}),
                        "virtual_now": row.get("virtual_now", ""),
                        "state": row.get("state", "queued"),
                        "stage": row.get("stage"),
                        "note": row.get("note"),
                        "release": row.get("release"),
                        "error": row.get("error"),
                        "acceptance_json": json.dumps(row.get("acceptance") or {}),
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def delete_order(self, order_id: str) -> None:
        """Drop an order so a new run_id or a retry of a failed job can start clean."""
        with self._lock:
            row = self._conn.execute(
                "SELECT product_id FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            product_id = row["product_id"] if row else order_id
            self._conn.execute("DELETE FROM deliveries WHERE product_id = ?", (product_id,))
            self._conn.execute("DELETE FROM question_budget WHERE order_id = ?", (order_id,))
            self._conn.execute("DELETE FROM routing WHERE product_id = ?", (product_id,))
            self._conn.execute("DELETE FROM versions WHERE product_id = ?", (product_id,))
            self._conn.execute("DELETE FROM orders WHERE order_id = ?", (order_id,))
            self._conn.commit()

    def order_for_run(self, run_id: str) -> dict[str, Any] | None:
        if not run_id:
            return None
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM orders WHERE run_id = ? ORDER BY updated_at DESC LIMIT 1",
                (run_id,),
            )
            row = cur.fetchone()
        return self._order_dict(row) if row else None

    def save_relay_item(self, message_id: str, item: dict[str, Any]) -> None:
        now = utc_now()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO relay_inbox (message_id, item_json, reply_json, created_at, updated_at)
                VALUES (?, ?, NULL, ?, ?)
                ON CONFLICT(message_id) DO NOTHING
                """,
                (message_id, json.dumps(item), now, now),
            )
            self._conn.commit()

    def save_relay_reply(self, message_id: str, reply: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE relay_inbox SET reply_json = ?, updated_at = ? WHERE message_id = ?",
                (json.dumps(reply), utc_now(), message_id),
            )
            self._conn.commit()

    def relay_reply(self, message_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT reply_json FROM relay_inbox WHERE message_id = ?", (message_id,)
            ).fetchone()
        if not row or not row["reply_json"]:
            return None
        return json.loads(row["reply_json"])

    def pending_relay_items(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT item_json FROM relay_inbox WHERE reply_json IS NULL ORDER BY created_at"
            ).fetchall()
        return [json.loads(row["item_json"]) for row in rows]

    def order_for_product(self, product_id: str) -> dict[str, Any] | None:
        if not product_id:
            return None
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM orders WHERE product_id = ? ORDER BY updated_at DESC LIMIT 1",
                (product_id,),
            )
            row = cur.fetchone()
        return self._order_dict(row) if row else None

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,))
            row = cur.fetchone()
        return self._order_dict(row) if row else None

    def update_order(self, order_id: str, **fields: Any) -> None:
        allowed = {
            "product_id",
            "state",
            "stage",
            "note",
            "release",
            "error",
            "acceptance_json",
        }
        sets = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed:
                raise KeyError(key)
            sets.append(f"{key} = ?")
            values.append(value)
        if not sets:
            return
        sets.append("updated_at = ?")
        values.append(utc_now())
        values.append(order_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE orders SET {', '.join(sets)} WHERE order_id = ?",
                values,
            )
            self._conn.commit()

    def save_webhook_response(self, webhook_id: str, body: str, status_code: int) -> bool:
        """Return True when this webhook-id was stored for the first time."""
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO webhook_receipts (webhook_id, response_body, status_code, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (webhook_id, body, status_code, utc_now()),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def get_webhook_response(self, webhook_id: str) -> tuple[str, int] | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT response_body, status_code FROM webhook_receipts WHERE webhook_id = ?",
                (webhook_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return str(row["response_body"]), int(row["status_code"])

    def save_delivery(self, row: dict[str, Any]) -> bool:
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO deliveries (
                        request_id, product_id, run_id, kind, status, served_by_version,
                        summary, body_json, seconds, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["request_id"],
                        row.get("product_id"),
                        row.get("run_id"),
                        row.get("kind"),
                        row.get("status"),
                        row.get("served_by_version"),
                        row.get("summary"),
                        json.dumps(row.get("body") or {}),
                        str(row.get("seconds", "")),
                        utc_now(),
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def get_delivery(self, request_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM deliveries WHERE request_id = ?", (request_id,)
            )
            row = cur.fetchone()
        if row is None:
            return None
        body = json.loads(row["body_json"] or "{}")
        return {
            "request_id": row["request_id"],
            "product_id": row["product_id"],
            "run_id": row["run_id"],
            "kind": row["kind"],
            "status": row["status"],
            "served_by_version": row["served_by_version"],
            "summary": row["summary"],
            "body": body,
            "seconds": row["seconds"],
            "created_at": row["created_at"],
        }

    def upsert_version(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO versions (product_id, version, port, pid, workdir, commit_sha, status)
                VALUES (:product_id, :version, :port, :pid, :workdir, :commit_sha, :status)
                ON CONFLICT(product_id, version) DO UPDATE SET
                    port = excluded.port,
                    pid = excluded.pid,
                    workdir = excluded.workdir,
                    commit_sha = excluded.commit_sha,
                    status = excluded.status
                """,
                {
                    "product_id": row["product_id"],
                    "version": row["version"],
                    "port": row.get("port"),
                    "pid": row.get("pid"),
                    "workdir": row.get("workdir"),
                    "commit_sha": row.get("commit_sha"),
                    "status": row.get("status"),
                },
            )
            self._conn.commit()

    def get_version(self, product_id: str, version: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM versions WHERE product_id = ? AND version = ?",
                (product_id, version),
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def list_versions(self, product_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM versions WHERE product_id = ? ORDER BY version",
                (product_id,),
            )
            return [dict(row) for row in cur.fetchall()]

    def set_route(self, product_id: str, version: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO routing (product_id, version, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(product_id) DO UPDATE SET
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (product_id, version, utc_now()),
            )
            self._conn.commit()

    def get_route(self, product_id: str) -> str | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT version FROM routing WHERE product_id = ?", (product_id,)
            )
            row = cur.fetchone()
        return str(row["version"]) if row else None

    def claim_event(self, event_id: str, webhook_id: str) -> bool:
        """Return True when this event id is new."""
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO event_ids (event_id, webhook_id, created_at) VALUES (?, ?, ?)",
                    (event_id, webhook_id, utc_now()),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def questions_used(self, order_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "SELECT used FROM question_budget WHERE order_id = ?", (order_id,)
            )
            row = cur.fetchone()
        return int(row["used"]) if row else 0

    def add_questions(self, order_id: str, count: int) -> int:
        with self._lock:
            current = self._conn.execute(
                "SELECT used FROM question_budget WHERE order_id = ?", (order_id,)
            ).fetchone()
            used = int(current["used"]) if current else 0
            used += count
            self._conn.execute(
                """
                INSERT INTO question_budget (order_id, used) VALUES (?, ?)
                ON CONFLICT(order_id) DO UPDATE SET used = excluded.used
                """,
                (order_id, used),
            )
            self._conn.commit()
            return used

    def _order_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["world"] = json.loads(data.pop("world_json") or "{}")
        data["acceptance"] = json.loads(data.pop("acceptance_json") or "{}")
        return data
