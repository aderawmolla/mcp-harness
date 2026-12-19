"""Relay inbox items reach the same front-door tools, once per message."""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness.config import Settings
from harness.deploy import Deployer
from harness.front_door import FrontDoor, RecordingRunner
from harness.ledger import Ledger
from harness.relay import RelayClient, RelayWorker
from harness.store import Store
from harness.world import WorldClient


class _RelayServer(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.item: dict | None = None
        self.acked: list[str] = []
        self.replies: list[dict] = []
        self.sse = False
        self.session_n = 0
        self.session_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self.inbox_delay = 0.0
        self.inbox_started = threading.Event()
        self._id_lock = threading.Lock()

    def next_session(self) -> str:
        with self._id_lock:
            self.session_n += 1
            return f"sess-{self.session_n}"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        message = json.loads(self.rfile.read(length).decode() or "{}")
        server: _RelayServer = self.server  # type: ignore[assignment]
        method = message.get("method")
        incoming = self.headers.get("Mcp-Session-Id")
        session = incoming or (server.next_session() if method == "initialize" else "anon")
        with server.session_locks[session]:
            if method == "initialize":
                result = {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "serverInfo": {"name": "relay", "version": "0"},
                }
                self._send(200, json.dumps({"jsonrpc": "2.0", "id": message.get("id"), "result": result}).encode(), server.sse, session)
                return
            if method == "notifications/initialized":
                self._send(202, b"", server.sse, session)
                return
            name = (message.get("params") or {}).get("name")
            args = (message.get("params") or {}).get("arguments") or {}
            if name == "endpoint_inbox_next":
                server.inbox_started.set()
                if server.inbox_delay:
                    time.sleep(server.inbox_delay)
                item = server.item
                server.item = None
                content = {"item": item}
            elif name == "endpoint_inbox_ack":
                server.acked.append(args.get("message_id"))
                content = {"ok": True}
            elif name == "endpoint_reply":
                server.replies.append(args)
                content = {"ok": True}
            elif name == "view":
                content = {"people": []}
            else:
                content = {"ok": True}
            result = {"isError": False, "structuredContent": content}
            body = {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
            self._send(200, json.dumps(body).encode(), server.sse, session)

    def _send(self, status: int, body: bytes, sse: bool, session: str | None = None) -> None:
        if sse and body:
            body = b"event: message\ndata: " + body + b"\n\n"
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if sse and body else "application/json")
        self.send_header("Content-Length", str(len(body)))
        if session and session != "anon":
            self.send_header("Mcp-Session-Id", session)
        self.end_headers()
        if body:
            self.wfile.write(body)


def _worker(tmp_path: Path, url: str) -> tuple[RelayWorker, FrontDoor]:
    settings = Settings.from_env().model_copy(
        update={
            "database_path": tmp_path / "h.db",
            "ledger_dir": tmp_path / "ledger",
            "deliveries_dir": tmp_path / "deliveries",
            "relay_url": url,
            "relay_key": "relay-key",
            "auto_run": False,
        }
    )
    store = Store(settings.database_path)
    door = FrontDoor(settings, store, Ledger(settings.ledger_dir), RecordingRunner())
    worker = RelayWorker(settings, store, door, Deployer(store, Ledger(settings.ledger_dir)), RelayClient(url, "relay-key"))
    return worker, door


def test_relay_describe_is_acked_and_answered(tmp_path: Path) -> None:
    server = _RelayServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        server.item = {
            "message_id": "m1",
            "kind": "call",
            "tool": "describe",
            "args": {},
            "run_id": "run-1",
        }
        worker, _door = _worker(tmp_path, url)
        item = worker.client.inbox_next(0)
        assert item is not None
        worker.handle(item)
        assert server.acked == ["m1"]
        assert server.replies[0]["output"]["contract_version"] == "1"
        worker.handle(item)
        assert len(server.replies) == 2
        assert server.replies[1]["output"] == server.replies[0]["output"]
    finally:
        server.shutdown()


def test_relay_health_describe_returns_contract_fields(tmp_path: Path) -> None:
    server = _RelayServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        server.item = {"message_id": "h1", "kind": "health", "tool": "describe", "args": {}}
        worker, _door = _worker(tmp_path, url)
        item = worker.client.inbox_next(0)
        assert item is not None
        reply = worker.handle(item)
        output = reply["output"]
        assert output["contract_version"] == "1"
        assert output["name"]
        assert output["version"]
    finally:
        server.shutdown()


def test_order_status_does_not_wait_behind_cmd_session(tmp_path: Path) -> None:
    """Factory Contract: order_status has a 5s deadline including retries.

    A deliver reply held on the cmd session must not delay it.
    """
    server = _RelayServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        worker, door = _worker(tmp_path, url)
        door.store.insert_order(
            {
                "order_id": "check-order_id",
                "run_id": "check-run_id",
                "product_id": "check-order_id",
                "kind": "new_product",
                "world": {"mcp_url": "check-mcp_url", "factory_token": "t"},
                "state": "live",
                "release": "1.0.0",
                "acceptance": {"accepted": True, "product_id": "check-order_id"},
            }
        )
        worker.client.inbox_next(0)
        held = threading.Event()

        def hold_cmd() -> None:
            with worker.client._cmd._lock:
                held.set()
                time.sleep(1.5)

        blocker = threading.Thread(target=hold_cmd, daemon=True)
        blocker.start()
        assert held.wait(1)
        server.item = {
            "message_id": "status-1",
            "kind": "call",
            "tool": "order_status",
            "args": {"order_id": "check-order_id"},
        }
        item = worker.client.inbox_next(0)
        assert item is not None
        started = time.monotonic()
        reply = worker.handle(item, urgent=True)
        assert time.monotonic() - started < 0.8
        assert reply["output"]["state"] == "live"
        assert "status-1" in server.acked
        blocker.join(timeout=3)
    finally:
        server.shutdown()


def test_ack_does_not_wait_behind_inbox_long_poll(tmp_path: Path) -> None:
    server = _RelayServer()
    server.inbox_delay = 1.2
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        worker, _door = _worker(tmp_path, url)
        server.item = {"message_id": "slow", "kind": "call", "tool": "describe", "args": {}}
        poller = threading.Thread(target=lambda: worker.client.inbox_next(0), daemon=True)
        poller.start()
        assert server.inbox_started.wait(1)
        started = time.monotonic()
        worker.client.ack("other")
        assert time.monotonic() - started < 0.8
        poller.join(timeout=3)
    finally:
        server.shutdown()


def test_deliver_uses_run_id_not_stale_product(tmp_path: Path) -> None:
    server = _RelayServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        worker, door = _worker(tmp_path, url)
        door.store.insert_order(
            {
                "order_id": "check-order_id",
                "run_id": "check-run_id",
                "product_id": "check-order_id",
                "kind": "change",
                "world": {"mcp_url": "check-mcp_url", "factory_token": "t"},
                "state": "live",
                "release": "1.1.0",
                "acceptance": {"accepted": True, "product_id": "check-order_id"},
            }
        )
        door.store.set_route("check-order_id", "1.1.0")
        door.store.insert_order(
            {
                "order_id": "larkspur-order-1",
                "run_id": "01a28f5e-live",
                "product_id": "larkspur-order-1",
                "kind": "new_product",
                "world": {"mcp_url": "check-mcp_url", "factory_token": "t"},
                "state": "live",
                "release": "1.0.0",
                "acceptance": {"accepted": True, "product_id": "larkspur-order-1"},
            }
        )
        door.store.set_route("larkspur-order-1", "1.0.0")
        item = {
            "message_id": "d1",
            "kind": "call",
            "tool": "deliver",
            "run_id": "01a28f5e-live",
            "args": {
                "product_id": "check-order_id",
                "request_id": "req-live",
                "kind": "ticket.created",
                "payload": {"ticket_id": "t1"},
            },
        }
        reply = worker.handle(item)
        output = reply["output"]
        assert output["status"] == "handled"
        assert output["served_by_version"] == "1.0.0"
    finally:
        server.shutdown()


def test_world_client_reads_an_sse_tool_result() -> None:
    server = _RelayServer()
    server.sse = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        result = WorldClient(url, "factory-token").call("view", {})
        assert result == {"people": []}
    finally:
        server.shutdown()
