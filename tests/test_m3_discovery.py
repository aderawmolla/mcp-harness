"""Discovery stays inside the question budget and saves every answer."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness.config import Settings
from harness.discovery import Interviewer, people_from_view
from harness.store import Store
from harness.world import WorldClient

PEOPLE = [
    {"id": "rosa", "name": "Rosa", "role": "operations"},
    {"id": "tomas", "name": "Tomas", "role": "finance"},
    {"id": "ivy", "name": "Ivy", "role": "support"},
    {"id": "sam", "name": "Sam", "role": "it"},
]

ANSWERS = {
    "rosa": "Success is 90 percent resolved without a handoff. More than 3 returns in 30 days goes to a person.",
    "tomas": "Above $250 waits. The exact amount does not. A label fee of $8 is deducted.",
    "ivy": "Day 30 is inside a 30 day window. Sign replies Halden Trail Support.",
    "sam": "Retry a 503 at most 4 times. The idempotency key is refund:ticket:line.",
}


class _Server(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        message = json.loads(self.rfile.read(length).decode() or "{}")
        method = message.get("method")
        if method == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "fake", "version": "0"}}
        elif method == "notifications/initialized":
            self._send(202, b"")
            return
        elif method == "tools/list":
            result = {"tools": [{"name": "view"}, {"name": "ask_person"}]}
        else:
            name = (message.get("params") or {}).get("name")
            args = (message.get("params") or {}).get("arguments") or {}
            if name == "view":
                content = {"people": PEOPLE}
            else:
                content = {"answer": ANSWERS.get(args.get("persona_id"), "No change to the numbers.")}
            result = {"isError": False, "structuredContent": content}
        body = json.dumps({"jsonrpc": "2.0", "id": message.get("id"), "result": result}).encode()
        self._send(200, body)

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)


def test_initial_interview_leaves_spares_and_saves_files(tmp_path: Path) -> None:
    server = _Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        settings = Settings.from_env().model_copy(
            update={
                "conversations_dir": tmp_path / "conversations",
                "database_path": tmp_path / "h.db",
            }
        )
        store = Store(settings.database_path)
        world = WorldClient(f"http://127.0.0.1:{server.server_address[1]}/mcp", "factory-token")
        records = Interviewer(settings, store).interview(
            order_id="ord-1", product_id="prod-1", people=PEOPLE, world=world
        )
        assert 1 <= len(records) <= settings.ask_initial_cap
        assert store.questions_used("prod-1") == len(records)
        for record in records:
            path = Path(record["source"])
            assert path.is_file()
            saved = json.loads(path.read_text(encoding="utf-8"))
            assert saved["question"]
            assert saved["answer"]
        change = Interviewer(settings, store).interview_change(
            order_id="ord-2", product_id="prod-1", people=PEOPLE, world=world
        )
        assert change
        assert "rosa" in {item["persona_id"] for item in change}
        assert store.questions_used("prod-1") <= settings.ask_budget
    finally:
        server.shutdown()


def test_people_from_view_accepts_common_shapes() -> None:
    assert people_from_view({"people": PEOPLE}) == PEOPLE
    staff = people_from_view({"staff": [{"persona_id": "rosa", "name": "Rosa", "role": "operations"}]})
    assert staff[0]["id"] == "rosa"
    nested = people_from_view({"data": {"personas": {"ivy": {"name": "Ivy", "role": "support"}}}})
    assert nested[0]["id"] == "ivy"
    named = people_from_view({"brief": "Talk to Maya (kitchen) and Priya (accounts)."})
    assert {person["id"] for person in named} == {"maya", "priya"}
    assert people_from_view({"brief": "no one listed"}) == []
    enveloped = people_from_view(
        {"ok": True, "data": {"personas": [{"id": "roisin", "display_name": "Róisín", "role": "customer-care-lead"}]}}
    )
    assert enveloped[0]["id"] == "roisin"
