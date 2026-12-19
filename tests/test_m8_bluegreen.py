"""In-flight deliveries finish on the old version. Later ones use the new version."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

from harness.deploy import Deployer
from harness.ledger import Ledger
from harness.store import Store

SLOW = """
import json, os, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        time.sleep(0.35)
        payload = json.dumps(
            {
                "request_id": body.get("request_id"),
                "status": "handled",
                "summary": os.environ.get("APP_VERSION", ""),
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
"""


def test_flip_drops_nothing_and_attributes_the_version(tmp_path: Path) -> None:
    script = tmp_path / "slow.py"
    script.write_text(SLOW, encoding="utf-8")
    store = Store(tmp_path / "h.db")
    ledger = Ledger(tmp_path / "ledger")
    deployer = Deployer(store, ledger)
    work_old = tmp_path / "old"
    work_new = tmp_path / "new"
    work_old.mkdir()
    work_new.mkdir()
    (work_old / "mold.json").write_text("{}", encoding="utf-8")
    (work_new / "mold.json").write_text("{}", encoding="utf-8")
    command = [sys.executable, str(script)]
    try:
        deployer.start(
            product_id="p",
            version="1.0.0",
            workdir=work_old,
            world_url="http://127.0.0.1/unused",
            token="t",
            webhook_secret="",
            state_path=tmp_path / "old-state.json",
            command=command,
        )
        deployer.flip("p", "1.0.0", "initial release")
        deployer.start(
            product_id="p",
            version="1.1.0",
            workdir=work_new,
            world_url="http://127.0.0.1/unused",
            token="t",
            webhook_secret="",
            state_path=tmp_path / "new-state.json",
            command=command,
        )
        results: list[dict] = []
        errors: list[BaseException] = []

        def one(request_id: str) -> None:
            try:
                results.append(
                    deployer.forward(
                        {"product_id": "p", "request_id": request_id, "kind": "deliver", "payload": {}}
                    )
                )
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=one, args=(f"before-{i}",)) for i in range(6)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and deployer.inflight.get(("p", "1.0.0"), 0) < 6:
            time.sleep(0.02)
        assert deployer.inflight.get(("p", "1.0.0"), 0) == 6
        deployer.flip("p", "1.1.0", "change order passed the gate")
        for thread in threads:
            thread.join(timeout=5)
        after = [
            deployer.forward({"product_id": "p", "request_id": f"after-{i}", "kind": "deliver", "payload": {}})
            for i in range(3)
        ]
        assert not errors
        assert len(results) == 6
        assert {item["status"] for item in results + after} == {"handled"}
        assert {item["served_by_version"] for item in results} == {"1.0.0"}
        assert {item["served_by_version"] for item in after} == {"1.1.0"}
        routing = ledger.read("routing")
        assert routing[-1]["from_version"] == "1.0.0"
        assert routing[-1]["to_version"] == "1.1.0"
        assert routing[-1]["in_flight_finished"] == 6
    finally:
        deployer.stop("p", "1.0.0")
        deployer.stop("p", "1.1.0")


def test_forward_dead_version_is_rejected_quickly(tmp_path: Path) -> None:
    store = Store(tmp_path / "h.db")
    deployer = Deployer(store, Ledger(tmp_path / "ledger"))
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    store.set_route("p", "1.1.0")
    store.upsert_version(
        {
            "product_id": "p",
            "version": "1.1.0",
            "port": 1,
            "pid": proc.pid,
            "workdir": str(tmp_path),
            "commit_sha": "",
            "status": "healthy",
        }
    )
    started = time.monotonic()
    body = deployer.forward({"product_id": "p", "request_id": "r1", "kind": "deliver", "payload": {}})
    assert time.monotonic() - started < 1
    assert body["status"] == "rejected"
    assert body["served_by_version"] == "1.1.0"
    assert "not running" in body["summary"]
