"""M1: signatures, the four tools, idempotency, fast accept, request_id cache."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from harness.config import Settings
from harness.front_door import FrontDoor, RecordingRunner, create_app
from harness.ledger import Ledger
from harness.signatures import sign
from harness.store import Store

SECRET = "whsec_dGVzdC1zZWNyZXQ="


def _door(tmp_path: Path) -> FrontDoor:
    settings = Settings.from_env().model_copy(
        update={
            "signing_secret": SECRET,
            "database_path": tmp_path / "h.db",
            "ledger_dir": tmp_path / "ledger",
            "deliveries_dir": tmp_path / "deliveries",
            "auto_run": False,
        }
    )
    return FrontDoor(settings, Store(settings.database_path), Ledger(settings.ledger_dir), RecordingRunner())


def _client(door: FrontDoor) -> TestClient:
    return TestClient(create_app(door))


def _post(client: TestClient, path: str, payload: dict | None, *, webhook_id: str, stamp: int | None = None, secret: str = SECRET, raw: bytes | None = None):
    body = raw if raw is not None else json.dumps(payload).encode()
    stamp = int(time.time()) if stamp is None else stamp
    headers = {
        "webhook-id": webhook_id,
        "webhook-timestamp": str(stamp),
        "webhook-signature": sign(webhook_id, str(stamp), body, secret),
        "content-type": "application/json",
    }
    return client.post(path, content=body, headers=headers)


def _call(client: TestClient, name: str, arguments: dict, webhook_id: str, *, msg_id: int = 1):
    return _post(
        client,
        "/mcp",
        {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        webhook_id=webhook_id,
    )


def test_rejects_bad_signature_and_skew(tmp_path: Path) -> None:
    door = _door(tmp_path)
    client = _client(door)
    missing = client.post("/mcp", content=b"{}", headers={"content-type": "application/json"})
    assert missing.status_code == 401
    skewed = _post(client, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, webhook_id="m1", stamp=int(time.time()) - 301)
    assert skewed.status_code == 401
    assert "skew" in skewed.json()["error"]
    bad = _post(
        client,
        "/mcp",
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        webhook_id="m2",
        secret="whsec_bm90LXRoZS1rZXk=",
    )
    assert bad.status_code == 401
    ok = _post(client, "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, webhook_id="m3")
    assert ok.status_code == 200
    assert ok.json()["result"] == {}


def test_describe_and_tools(tmp_path: Path) -> None:
    door = _door(tmp_path)
    client = _client(door)
    init = _post(
        client,
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
        },
        webhook_id="init",
    )
    assert init.status_code == 200
    assert init.json()["result"]["serverInfo"]["name"] == "verified-delivery-harness"
    listed = _post(client, "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, webhook_id="list")
    names = [tool["name"] for tool in listed.json()["result"]["tools"]]
    assert names == ["describe", "submit_order", "order_status", "deliver"]
    deliver_tool = next(tool for tool in listed.json()["result"]["tools"] if tool["name"] == "deliver")
    assert deliver_tool["outputSchema"]["required"] == ["request_id", "status", "served_by_version", "summary"]
    described = _call(client, "describe", {}, "desc")
    body = described.json()["result"]["structuredContent"]
    assert body["contract_version"] == "1"
    assert "template" in body["harnesses"]
    assert described.json()["result"]["isError"] is False


def test_submit_is_idempotent_and_returns_before_background_work(tmp_path: Path) -> None:
    door = _door(tmp_path)
    runner = door.runner
    assert isinstance(runner, RecordingRunner)
    runner.block = threading.Event()
    client = _client(door)
    order = {
        "order_id": "ord-1",
        "run_id": "run-1",
        "kind": "new_product",
        "client_name": "acme",
        "request_text": "build a desk",
        "world": {"mcp_url": "http://world/mcp", "factory_token": "factory"},
        "virtual_now": "2026-12-18T12:00:00Z",
    }
    started = time.perf_counter()
    first = _call(client, "submit_order", order, "wh-1")
    elapsed = time.perf_counter() - started
    assert elapsed < 10
    assert first.json()["result"]["structuredContent"]["accepted"] is True
    assert first.json()["result"]["structuredContent"]["product_id"] == "ord-1"
    assert door.side_effects == 1
    assert runner.started == ["ord-1"]
    second = _call(client, "submit_order", order, "wh-2")
    assert second.json()["result"]["structuredContent"]["accepted"] is True
    assert door.side_effects == 1
    assert runner.started == ["ord-1"]
    status = _call(client, "order_status", {"order_id": "ord-1"}, "wh-3")
    assert status.json()["result"]["structuredContent"]["state"] == "queued"
    missing = _call(client, "order_status", {"order_id": "nope"}, "wh-4")
    assert missing.json()["result"]["isError"] is True


def test_new_run_id_restarts_the_same_order_id(tmp_path: Path) -> None:
    door = _door(tmp_path)
    runner = door.runner
    assert isinstance(runner, RecordingRunner)
    client = _client(door)
    order = {
        "order_id": "larkspur-order-1",
        "run_id": "run-old",
        "kind": "new_product",
        "world": {"mcp_url": "http://world/mcp", "factory_token": "factory"},
    }
    _call(client, "submit_order", order, "run-a")
    door.store.update_order("larkspur-order-1", state="failed", note="timeout")
    again = {**order, "run_id": "run-new"}
    _call(client, "submit_order", again, "run-b")
    assert runner.started == ["larkspur-order-1", "larkspur-order-1"]
    stored = door.store.get_order("larkspur-order-1")
    assert stored["run_id"] == "run-new"
    assert stored["state"] == "queued"


def test_failed_same_run_is_retried(tmp_path: Path) -> None:
    door = _door(tmp_path)
    runner = door.runner
    assert isinstance(runner, RecordingRunner)
    client = _client(door)
    order = {
        "order_id": "check-order_id",
        "run_id": "check-run_id",
        "kind": "new_product",
        "world": {"mcp_url": "check-mcp_url", "factory_token": "check-factory_token"},
    }
    _call(client, "submit_order", order, "fail-a")
    door.store.update_order("check-order_id", state="failed", note="service_unavailable")
    door.store.save_delivery(
        {
            "request_id": "check-request_id",
            "product_id": "check-order_id",
            "run_id": "check-run_id",
            "kind": "check-kind",
            "status": "rejected",
            "served_by_version": None,
            "summary": "no live version",
            "body": {"request_id": "check-request_id", "status": "rejected", "summary": "no live version"},
            "seconds": "0",
        }
    )
    _call(client, "submit_order", order, "fail-b")
    assert runner.started == ["check-order_id", "check-order_id"]
    assert door.store.get_delivery("check-request_id") is None


def test_same_webhook_id_does_not_act_twice(tmp_path: Path) -> None:
    door = _door(tmp_path)
    client = _client(door)
    order = {
        "order_id": "ord-2",
        "run_id": "run-2",
        "kind": "new_product",
        "client_name": "acme",
        "request_text": "desk",
        "world": {"mcp_url": "http://world/mcp", "factory_token": "factory"},
        "virtual_now": "2026-12-18T12:00:00Z",
    }
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "submit_order", "arguments": order},
    }
    first = _post(client, "/mcp", body, webhook_id="same")
    second = _post(client, "/mcp", body, webhook_id="same")
    assert first.status_code == 200
    assert first.content == second.content
    assert door.side_effects == 1
    assert door.runner.started == ["ord-2"]


def test_request_id_returns_the_first_result(tmp_path: Path) -> None:
    door = _door(tmp_path)
    calls = {"n": 0}

    def forward(arguments: dict) -> dict:
        calls["n"] += 1
        return {
            "request_id": arguments["request_id"],
            "status": "handled",
            "served_by_version": "1.0.0",
            "summary": "first",
        }

    door.forwarder = forward
    client = _client(door)
    payload = {
        "product_id": "prod",
        "request_id": "req-1",
        "kind": "ticket.created",
        "virtual_now": "2026-12-18T12:00:00Z",
        "payload": {"ticket_id": "t"},
    }
    first = _call(client, "deliver", payload, "d1")
    second = _call(client, "deliver", payload, "d2")
    assert first.json()["result"]["structuredContent"]["status"] == "handled"
    assert second.json()["result"]["structuredContent"]["summary"] == "first"
    assert calls["n"] == 1
    rows = door.ledger.read("deliveries")
    assert rows[0]["served_by_version"] == "1.0.0"
    assert rows[0]["request_id"] == "req-1"


def test_deliver_resolves_product_from_run_id(tmp_path: Path) -> None:
    door = _door(tmp_path)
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
    door.store.set_route("check-order_id", "1.1.0")
    result = door.deliver(
        {
            "run_id": "01a28f5e-live",
            "product_id": "check-order_id",
            "request_id": "req-live",
            "kind": "ticket.created",
            "payload": {"ticket_id": "t1"},
        }
    )
    assert result["status"] == "handled"
    assert result["served_by_version"] == "1.0.0"


def test_change_order_requires_product_id(tmp_path: Path) -> None:
    door = _door(tmp_path)
    client = _client(door)
    response = _call(
        client,
        "submit_order",
        {
            "order_id": "chg",
            "run_id": "run",
            "kind": "change",
            "request_text": "change",
            "world": {"mcp_url": "http://world/mcp", "factory_token": "factory"},
            "virtual_now": "2026-12-18T12:00:00Z",
        },
        "chg",
    )
    assert response.json()["result"]["isError"] is True
    assert door.side_effects == 0
