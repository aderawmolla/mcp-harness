"""M2: world client retries, permanent errors, and the deadline."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from harness.world import DeadlineError, PermanentError, TemporaryError, WorldClient


class ScriptedMCP(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.script: list[tuple[int, dict]] = []
        self.calls = 0
        self.seen: list[str] = []


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        message = json.loads(raw.decode() or "{}")
        server: ScriptedMCP = self.server  # type: ignore[assignment]
        method = message.get("method")
        server.seen.append(method or "")
        if method == "initialize":
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "serverInfo": {"name": "fake", "version": "0"},
                    },
                }
            ).encode()
            self._send(200, body)
            return
        if method == "notifications/initialized":
            self._send(202, b"")
            return
        if method == "tools/list":
            body = json.dumps(
                {"jsonrpc": "2.0", "id": message.get("id"), "result": {"tools": [{"name": "view"}]}}
            ).encode()
            self._send(200, body)
            return
        server.calls += 1
        if not server.script:
            status, result = 200, {"isError": False, "structuredContent": {"ok": True}}
        else:
            status, result = server.script.pop(0)
        if status != 200:
            self._send(status, b'{"error":"service_unavailable"}')
            return
        body = json.dumps({"jsonrpc": "2.0", "id": message.get("id"), "result": result}).encode()
        self._send(200, body)

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Mcp-Session-Id", "sess")
        self.end_headers()
        if body:
            self.wfile.write(body)


def _server() -> ScriptedMCP:
    server = ScriptedMCP()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_retries_503_twice_then_succeeds() -> None:
    server = _server()
    server.script = [
        (503, {}),
        (503, {}),
        (200, {"isError": False, "structuredContent": {"brief": "ok"}}),
    ]
    # pop(0) consumes from the front, but the list is consumed in order. Good.
    client = WorldClient(f"http://127.0.0.1:{server.server_address[1]}/mcp", "tok", sleep=lambda _s: None, rng=lambda: 0.0)
    result = client.call("view", {})
    assert result == {"brief": "ok"}
    assert server.calls == 3
    server.shutdown()


def test_permanent_error_is_not_retried() -> None:
    server = _server()
    server.script = [
        (
            200,
            {
                "isError": True,
                "structuredContent": {"code": "not_found", "message": "missing"},
                "content": [{"type": "text", "text": "not_found"}],
            }
        ),
        (200, {"isError": False, "structuredContent": {"should": "not run"}}),
    ]
    client = WorldClient(f"http://127.0.0.1:{server.server_address[1]}/mcp", "tok", sleep=lambda _s: None)
    try:
        client.call("payments_get_order", {"order_id": "missing"})
        raised = None
    except PermanentError as exc:
        raised = exc
    assert raised is not None
    assert raised.code == "not_found"
    assert server.calls == 1
    server.shutdown()


def test_does_not_trust_structured_content_when_is_error() -> None:
    server = _server()
    server.script = [
        (
            200,
            {
                "isError": True,
                "structuredContent": {"refunded": "999.00", "code": "exceeds_paid"},
                "content": [{"type": "text", "text": "exceeds_paid"}],
            }
        )
    ]
    client = WorldClient(f"http://127.0.0.1:{server.server_address[1]}/mcp", "tok", sleep=lambda _s: None)
    try:
        client.call("payments_refund", {})
        assert False
    except PermanentError as exc:
        assert exc.code == "exceeds_paid"
    server.shutdown()


def test_deadline_stops_further_attempts() -> None:
    server = _server()
    # Every call returns 503. Deadline is already in the past after the first timeout budget.
    server.script = [(503, {}), (503, {}), (503, {}), (503, {})]
    clock = {"t": 0.0}

    def monotonic() -> float:
        return clock["t"]

    def sleep(seconds: float) -> None:
        clock["t"] += seconds

    client = WorldClient(
        f"http://127.0.0.1:{server.server_address[1]}/mcp",
        "tok",
        sleep=sleep,
        rng=lambda: 0.0,
        monotonic=monotonic,
        timeout_s=3,
    )
    # Initialize consumes no scripted tool failures (initialize is 200).
    # deadline 0.5s from t=0. First tool call uses min(3, 0.5)=0.5 and gets 503.
    # Backoff is 0.2 * 0.5 = 0.1, which fits. Second call: remaining may be small.
    try:
        client.call("view", {}, deadline=0.15)
        assert False, "expected deadline"
    except (DeadlineError, TemporaryError):
        pass
    assert server.calls <= 2
    server.shutdown()


def test_rate_limited_is_temporary_and_stops_at_four() -> None:
    server = _server()
    server.script = [
        (200, {"isError": True, "structuredContent": {"code": "rate_limited", "message": "slow down"}})
        for _ in range(6)
    ]
    client = WorldClient(f"http://127.0.0.1:{server.server_address[1]}/mcp", "tok", sleep=lambda _s: None, rng=lambda: 0.0)
    try:
        client.call("view", {})
        assert False
    except TemporaryError:
        pass
    assert server.calls == 4
    server.shutdown()
