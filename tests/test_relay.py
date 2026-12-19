"""Relay inbox items reach the same front-door tools, once per message."""

from __future__ import annotations

import json
import threading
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


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        message = json.loads(self.rfile.read(length).decode() or "{}")
        server: _RelayServer = self.server  # type: ignore[assignment]
        method = message.get("method")
        if method == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "relay", "version": "0"}}
        elif method == "notifications/initialized":
            self._send(202, b"", server.sse)
            return
        else:
            name = (message.get("params") or {}).get("name")
            args = (message.get("params") or {}).get("arguments") or {}
            if name == "endpoint_inbox_next":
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
        self._send(200, json.dumps(body).encode(), server.sse)

    def _send(self, status: int, body: bytes, sse: bool) -> None:
        if sse and body:
            body = b"event: message\ndata: " + body + b"\n\n"
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if sse and body else "application/json")
        self.send_header("Content-Length", str(len(body)))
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
