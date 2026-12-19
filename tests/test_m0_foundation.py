"""M0: config, SQLite, ledger, secret scan."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from harness.config import Settings
from harness.guiderails import BudgetExceeded, Guiderails, KillSwitch
from harness.ledger import Ledger
from harness.store import Store


def test_settings_come_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("PORT", "9090")
    monkeypatch.setenv("SIMHOURS_BUDGET_USD", "1.5")
    monkeypatch.setenv("SIMHOURS_WORKDIR", "/tmp/harness-work")
    settings = Settings.from_env()
    assert settings.port == 9090
    assert settings.budget_usd == Decimal("1.5")
    assert settings.workdir == Path("/tmp/harness-work")
    assert settings.contract_version == "1"


def test_store_order_idempotency_and_webhook_receipt(tmp_path: Path) -> None:
    store = Store(tmp_path / "h.db")
    row = {
        "order_id": "ord-1",
        "run_id": "run-1",
        "kind": "new_product",
        "client_name": "acme",
        "request_text": "build a desk",
        "world": {"mcp_url": "http://world", "factory_token": "tok"},
        "virtual_now": "2026-12-18T12:00:00Z",
        "acceptance": {"accepted": True, "product_id": "ord-1"},
    }
    assert store.insert_order(row) is True
    assert store.insert_order(row) is False
    loaded = store.get_order("ord-1")
    assert loaded is not None
    assert loaded["state"] == "queued"
    assert loaded["world"]["mcp_url"] == "http://world"
    assert loaded["acceptance"]["accepted"] is True
    store.update_order("ord-1", state="discovering", stage="view")
    assert store.get_order("ord-1")["state"] == "discovering"
    assert store.save_webhook_response("msg-1", '{"ok":true}', 200) is True
    assert store.save_webhook_response("msg-1", '{"ok":false}', 200) is False
    assert store.get_webhook_response("msg-1") == ('{"ok":true}', 200)
    assert store.claim_event("approval-1", "msg-1") is True
    assert store.claim_event("approval-1", "msg-2") is False
    store.close()


def test_delivery_request_id_is_unique(tmp_path: Path) -> None:
    store = Store(tmp_path / "h.db")
    first = {
        "request_id": "req-1",
        "product_id": "p",
        "run_id": "r",
        "kind": "ticket.created",
        "status": "handled",
        "served_by_version": "1.0.0",
        "summary": "done",
        "body": {"status": "handled"},
        "seconds": "0.01",
    }
    assert store.save_delivery(first) is True
    assert store.save_delivery(first) is False
    assert store.get_delivery("req-1")["served_by_version"] == "1.0.0"
    store.set_route("p", "1.0.0")
    store.set_route("p", "1.1.0")
    assert store.get_route("p") == "1.1.0"
    store.close()


def test_ledger_appends_jsonl(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger")
    ledger.append("stages", {"product": "p", "stage": "analyse", "outcome": "pass", "tokens": 0})
    ledger.append("stages", {"product": "p", "stage": "plan", "outcome": "pass", "tokens": 0})
    rows = ledger.read("stages")
    assert [row["stage"] for row in rows] == ["analyse", "plan"]
    text = (tmp_path / "ledger" / "stages.jsonl").read_text(encoding="utf-8")
    assert text.count("\n") == 2
    json.loads(text.splitlines()[0])


def test_kill_switch_and_budget(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SIMHOURS_BUDGET_USD", "1")
    settings = Settings.from_env()
    settings = settings.model_copy(update={"repo_root": tmp_path, "budget_usd": Decimal("1")})
    rails = Guiderails(settings)
    rails.add_spend(Decimal("0.4"))
    rails.check()
    rails.add_spend(Decimal("0.6"))
    try:
        rails.check()
        raised = False
    except BudgetExceeded:
        raised = True
    assert raised
    rails.spend_file.write_text("0", encoding="utf-8")
    rails.kill_file.write_text("stop", encoding="utf-8")
    try:
        rails.check()
        raised = False
    except KillSwitch:
        raised = True
    assert raised


def test_secret_scan_flags_a_long_key(tmp_path: Path) -> None:
    from scripts.secret_scan import scan

    bad = tmp_path / "notes.txt"
    bad.write_text("token whsec_" + "A" * 40, encoding="utf-8")
    problems = scan([bad])
    assert problems
    good = tmp_path / "ok.txt"
    good.write_text("whsec_dGVzdC1zZWNyZXQ=", encoding="utf-8")
    assert scan([good]) == []


def test_public_repo_url_omits_local_paths() -> None:
    from harness.pipeline import public_repo_url

    assert public_repo_url("") is None
    assert public_repo_url("/home/andrew/data/work/products/larkspur-order-1") is None
    assert public_repo_url("https://github.com/org/product.git") == "https://github.com/org/product.git"
