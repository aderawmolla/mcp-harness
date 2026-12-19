"""Sim Hours factory contract check sends stub world URLs."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from harness.config import Settings
from harness.contract import DELIVER_OUTPUT_SCHEMA, dump_deliver_output, world_mcp_is_reachable
from harness.front_door import TOOL_SCHEMAS
from harness.front_door import FrontDoor, create_app
from harness.ledger import Ledger
from harness.pipeline import install
from harness.signatures import sign
from harness.store import Store

SECRET = "whsec_dGVzdC1zZWNyZXQ="


def test_world_mcp_is_reachable() -> None:
    assert world_mcp_is_reachable("https://sim.example/mcp") is True
    assert world_mcp_is_reachable("http://127.0.0.1:9/mcp") is True
    assert world_mcp_is_reachable("check-mcp_url") is False
    assert world_mcp_is_reachable("") is False


def _settings(tmp_path: Path) -> Settings:
    base = Settings.from_env()
    return base.model_copy(
        update={
            "signing_secret": SECRET,
            "database_path": tmp_path / "h.db",
            "ledger_dir": tmp_path / "ledger",
            "deliveries_dir": tmp_path / "deliveries",
            "conversations_dir": tmp_path / "conversations",
            "workdir": tmp_path / "work",
            "auto_run": False,
            "friday_guard": False,
            "repo_root": Path(__file__).resolve().parents[1],
            "public_base_url": "",
            "port": 8080,
        }
    )


def _tool(client: TestClient, name: str, arguments: dict, webhook_id: str) -> dict:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    ).encode()
    stamp = str(int(time.time()))
    headers = {
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": sign(webhook_id, stamp, body, SECRET),
        "content-type": "application/json",
    }
    response = client.post("/mcp", content=body, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is False, result
    return result["structuredContent"]


def test_stub_world_order_reaches_live_without_world_calls(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = Store(settings.database_path)
    ledger = Ledger(settings.ledger_dir)
    door = FrontDoor(settings, store, ledger)
    pipeline, _deployer = install(settings, store, ledger, door)
    client = TestClient(create_app(door))

    order = {
        "order_id": "check-order_id",
        "run_id": "check-run_id",
        "kind": "new_product",
        "client_name": "check-client_name",
        "request_text": "check-request_text",
        "world": {
            "mcp_url": "check-mcp_url",
            "factory_token": "check-factory_token",
            "app_token": "check-app_token",
        },
        "virtual_now": "check-virtual_now",
    }
    accepted = _tool(client, "submit_order", order, "stub-submit")
    assert accepted["accepted"] is True

    pipeline.run("check-order_id")
    status = _tool(client, "order_status", {"order_id": "check-order_id"}, "stub-status")
    assert status["state"] == "live"
    assert status["release"] == "1.0.0"
    assert "contract check stub" in (status.get("note") or "")

    listed = next(tool for tool in TOOL_SCHEMAS if tool["name"] == "deliver")
    assert listed["outputSchema"] == DELIVER_OUTPUT_SCHEMA

    delivered = _tool(
        client,
        "deliver",
        {
            "product_id": "check-order_id",
            "request_id": "check-request_id",
            "kind": "ticket.created",
            "virtual_now": "check-virtual_now",
            "payload": {},
        },
        "stub-deliver",
    )
    _assert_deliver_schema(delivered)
    assert delivered["status"] == "handled"
    assert delivered["served_by_version"] == "1.0.0"


def _assert_deliver_schema(body: dict) -> None:
    assert dump_deliver_output(body) == body
    assert set(body) == {"request_id", "status", "served_by_version", "summary"}
    assert isinstance(body["request_id"], str)
    assert body["status"] in {"handled", "deferred", "rejected"}
    assert isinstance(body["served_by_version"], str) and body["served_by_version"]
    assert isinstance(body["summary"], str) and body["summary"]
    for key, value in body.items():
        assert value is not None, key


def test_stub_change_deliver_is_handled_even_with_forwarder(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    store = Store(settings.database_path)
    ledger = Ledger(settings.ledger_dir)
    door = FrontDoor(settings, store, ledger)
    pipeline, _deployer = install(settings, store, ledger, door)
    client = TestClient(create_app(door))

    order = {
        "order_id": "check-order_id",
        "run_id": "check-run_id",
        "kind": "new_product",
        "world": {"mcp_url": "check-mcp_url", "factory_token": "check-factory_token"},
    }
    _tool(client, "submit_order", order, "stub-submit")
    pipeline.run("check-order_id")
    change = {
        "order_id": "check-order-change",
        "run_id": "check-run-2",
        "kind": "change",
        "product_id": "check-order_id",
        "world": {"mcp_url": "check-mcp_url", "factory_token": "check-factory_token"},
    }
    _tool(client, "submit_order", change, "stub-change")
    pipeline.run("check-order-change")
    delivered = _tool(
        client,
        "deliver",
        {
            "product_id": "check-order_id",
            "request_id": "after-change",
            "kind": "ticket.created",
            "payload": {},
        },
        "stub-deliver-change",
    )
    _assert_deliver_schema(delivered)
    assert delivered["status"] == "handled"
    assert delivered["served_by_version"] == "1.1.0"


def test_deliver_output_always_has_four_string_fields() -> None:
    body = dump_deliver_output(
        {
            "request_id": "r1",
            "status": "rejected",
            "served_by_version": None,
            "summary": "",
            "extra": True,
        }
    )
    assert body == {
        "request_id": "r1",
        "status": "rejected",
        "served_by_version": "1.0.0",
        "summary": "recorded",
    }
    _assert_deliver_schema(body)