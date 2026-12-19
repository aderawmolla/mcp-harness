"""One process per released version. Routing flips are a single SQL update."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx

from harness.ledger import Ledger
from harness.store import Store


class Deployer:
    def __init__(self, store: Store, ledger: Ledger) -> None:
        self.store = store
        self.ledger = ledger
        self.procs: dict[tuple[str, str], subprocess.Popen] = {}
        self.inflight: dict[tuple[str, str], int] = {}
        self.cv = threading.Condition()

    def start(
        self,
        *,
        product_id: str,
        version: str,
        workdir: Path,
        world_url: str,
        token: str,
        webhook_secret: str,
        state_path: Path,
        command: list[str] | None = None,
    ) -> int:
        port = _free_port()
        workdir = Path(workdir).resolve()
        mold_path = (workdir / "mold.json").resolve()
        if command is None and not mold_path.is_file():
            raise RuntimeError(f"product mold is missing: {mold_path}")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "PORT": str(port),
            "MOLD_PATH": str(mold_path),
            "WORLD_MCP_URL": world_url,
            "WORLD_TOKEN": token,
            "WEBHOOK_SECRET": webhook_secret,
            "APP_VERSION": version,
            "APP_STATE": str(Path(state_path).resolve()),
            "PYTHONPATH": str(workdir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        cmd = command or [sys.executable, "main.py"]
        proc = subprocess.Popen(
            cmd,
            cwd=str(workdir),
            env=env,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.procs[(product_id, version)] = proc
        try:
            _wait_health(port, proc)
        except Exception:
            err = b""
            if proc.stderr:
                err = proc.stderr.read() or b""
            self.stop(product_id, version)
            raise RuntimeError(err.decode("utf-8", errors="replace")[:4000] or "health check failed")
        self.store.upsert_version(
            {
                "product_id": product_id,
                "version": version,
                "port": port,
                "pid": proc.pid,
                "workdir": str(workdir),
                "commit_sha": "",
                "status": "healthy",
            }
        )
        return port

    def stop(self, product_id: str, version: str) -> None:
        proc = self.procs.pop((product_id, version), None)
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)

    def forward(self, arguments: dict[str, Any]) -> dict[str, Any]:
        product_id = arguments["product_id"]
        with self.cv:
            version = self.store.get_route(product_id)
            if not version:
                return {
                    "request_id": arguments.get("request_id"),
                    "status": "rejected",
                    "summary": "no live version",
                }
            info = self._ready_version(product_id, version)
            if not info:
                return {
                    "request_id": arguments.get("request_id"),
                    "status": "rejected",
                    "served_by_version": version,
                    "summary": "version is not running",
                }
            port = int(info["port"])
            key = (product_id, version)
            self.inflight[key] = self.inflight.get(key, 0) + 1
        try:
            response = httpx.post(
                f"http://127.0.0.1:{port}/deliver",
                json={
                    "request_id": arguments.get("request_id"),
                    "kind": arguments.get("kind"),
                    "virtual_now": arguments.get("virtual_now"),
                    "payload": arguments.get("payload"),
                },
                timeout=55,
            )
            body = response.json()
            body["served_by_version"] = version
            body.setdefault("request_id", arguments.get("request_id"))
            return body
        except httpx.HTTPError as exc:
            return {
                "request_id": arguments.get("request_id"),
                "status": "deferred",
                "served_by_version": version,
                "summary": f"forward failed: {exc}"[:2000],
            }
        except ValueError as exc:
            return {
                "request_id": arguments.get("request_id"),
                "status": "deferred",
                "served_by_version": version,
                "summary": f"forward returned unreadable body: {exc}"[:2000],
            }
        finally:
            with self.cv:
                self.inflight[key] = max(0, self.inflight.get(key, 1) - 1)
                self.cv.notify_all()

    def _ready_version(self, product_id: str, version: str) -> dict[str, Any] | None:
        info = self.store.get_version(product_id, version)
        if not info or not info.get("port"):
            return None
        proc = self.procs.get((product_id, version))
        if proc is not None and proc.poll() is not None:
            return None
        pid = info.get("pid")
        if pid:
            try:
                os.kill(int(pid), 0)
            except OSError:
                return None
        return info

    def forward_webhook(self, product_id: str, version: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
        info = self.store.get_version(product_id, version)
        if not info or not info.get("port"):
            from harness.front_door import NotReady

            raise NotReady(503, '{"error":"version is not running"}')
        forwarded = {
            key: value
            for key, value in headers.items()
            if key.lower() in {"webhook-id", "webhook-timestamp", "webhook-signature", "content-type"}
        }
        try:
            response = httpx.post(
                f"http://127.0.0.1:{int(info['port'])}/webhook",
                content=body,
                headers=forwarded,
                timeout=8,
            )
        except httpx.HTTPError as exc:
            from harness.front_door import NotReady

            raise NotReady(503, '{"error":"webhook forward failed"}') from exc
        if response.status_code >= 500:
            from harness.front_door import NotReady

            raise NotReady(response.status_code, response.text)
        return response.status_code, response.text

    def flip(self, product_id: str, version: str, reason: str) -> None:
        previous = self.store.get_route(product_id)
        self.store.set_route(product_id, version)
        finished = 0
        if previous and previous != version:
            finished = self._drain(product_id, previous)
        self.ledger.append(
            "routing",
            {
                "product_id": product_id,
                "from_version": previous,
                "to_version": version,
                "reason": reason,
                "in_flight_finished": finished,
            },
        )

    def _drain(self, product_id: str, version: str) -> int:
        # Wait only on the old version's in-flight count. cv.wait releases the
        # lock, so new traffic already routed to the new version keeps moving.
        key = (product_id, version)
        with self.cv:
            started = self.inflight.get(key, 0)
            deadline = time.monotonic() + 30
            while self.inflight.get(key, 0) > 0 and time.monotonic() < deadline:
                self.cv.wait(timeout=0.5)
            return started


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_health(port: int, proc: subprocess.Popen) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("process exited")
        try:
            response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=0.3)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise TimeoutError("health check timed out")
