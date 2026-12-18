"""Local stand-in for factory contract check and the Halden scenario."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from harness.config import Settings
from harness.front_door import FrontDoor, create_app
from harness.ledger import Ledger
from harness.pipeline import install
from harness.signatures import sign
from harness.store import Store
from tests.sim.world_server import serve_in_thread

SECRET = "whsec_dGVzdC1zZWNyZXQ="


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


def _post(client: TestClient, payload: dict, webhook_id: str):
    body = json.dumps(payload).encode()
    stamp = str(int(time.time()))
    headers = {
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": sign(webhook_id, stamp, body, SECRET),
        "content-type": "application/json",
    }
    return client.post("/mcp", content=body, headers=headers)


def _tool(client: TestClient, name: str, arguments: dict, webhook_id: str) -> dict:
    response = _post(
        client,
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        webhook_id,
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is False, result
    return result["structuredContent"]


def test_factory_contract_sequence_and_halden_rehearsal(tmp_path: Path) -> None:
    server, world = serve_in_thread()
    try:
        settings = _settings(tmp_path)
        store = Store(settings.database_path)
        ledger = Ledger(settings.ledger_dir)
        door = FrontDoor(settings, store, ledger)
        pipeline, deployer = install(settings, store, ledger, door)
        pipeline.product_root = tmp_path / "work"
        client = TestClient(create_app(door))

        described = _tool(client, "describe", {}, "c-describe")
        assert described["contract_version"] == "1"

        world_payload = {
            "mcp_url": f"http://127.0.0.1:{server.server_address[1]}/mcp",
            "factory_token": world.factory_token,
            "app_token": world.app_token,
            "webhook_secret": SECRET,
        }
        order = {
            "order_id": "ord-halden",
            "run_id": "run-halden",
            "kind": "new_product",
            "client_name": "Halden Trail",
            "request_text": "Build the returns desk.",
            "world": world_payload,
            "virtual_now": "2026-12-14T12:00:00+00:00",
        }
        first = _tool(client, "submit_order", order, "c-submit")
        assert first["accepted"] is True
        again = _tool(client, "submit_order", order, "c-submit-again")
        assert again["accepted"] is True
        assert store.get_order("ord-halden")["state"] == "queued"

        pipeline.run("ord-halden")
        status = _tool(client, "order_status", {"order_id": "ord-halden"}, "c-status")
        assert status["state"] == "live", status
        assert status["release"] == "1.0.0"
        assert world.builds["ord-halden"]["version"] == "1.0.0"

        # Same request id is one delivery. A bad signature is still rejected.
        bad = client.post("/mcp", content=b"{}", headers={"content-type": "application/json"})
        assert bad.status_code == 401

        e1 = _tool(
            client,
            "deliver",
            {
                "product_id": "ord-halden",
                "request_id": "del-e1",
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T15:00:00+00:00",
                "payload": {"ticket_id": "E1"},
            },
            "c-e1",
        )
        assert e1["status"] == "handled", e1
        assert e1["served_by_version"] == "1.0.0"
        repeat = _tool(
            client,
            "deliver",
            {
                "product_id": "ord-halden",
                "request_id": "del-e1",
                "kind": "ticket.created",
                "virtual_now": "2026-12-14T15:00:00+00:00",
                "payload": {"ticket_id": "E1"},
            },
            "c-e1b",
        )
        assert repeat["summary"] == e1["summary"]
        refunds = world.money["live"]["refunds"]
        assert len(refunds) == 1
        assert list(refunds.values())[0]["amount"] == "172.00"

        change = {
            "order_id": "ord-change",
            "run_id": "run-halden",
            "kind": "change",
            "product_id": "ord-halden",
            "client_name": "Halden Trail",
            "request_text": "Apply the holiday change.",
            "world": world_payload,
            "virtual_now": "2026-12-14T18:00:00+00:00",
        }
        accepted = _tool(client, "submit_order", change, "c-change")
        assert accepted["accepted"] is True
        pipeline.run("ord-change")
        changed = _tool(client, "order_status", {"order_id": "ord-change"}, "c-change-status")
        assert changed["state"] == "live", changed
        assert changed["release"] == "1.1.0"
        assert world.changes["ord-change"]["version"] == "1.1.0"
    finally:
        deployer.stop("ord-halden", "1.0.0")
        deployer.stop("ord-halden", "1.1.0")
        server.shutdown()
