"""Factory Contract v1 front door. MCP JSON-RPC over HTTP, signed."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from harness.config import Settings
from harness.contract import (
    DELIVER_OUTPUT_SCHEMA,
    DeliverInput,
    OrderStatusInput,
    SubmitOrderInput,
    dump_deliver_output,
    world_mcp_is_reachable,
)
from harness.ledger import Ledger
from harness.signatures import SignatureError, verify
from harness.store import Store

log = logging.getLogger(__name__)

TOOL_SCHEMAS = [
    {
        "name": "describe",
        "description": "Return the harness contract version, name, and version.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "submit_order",
        "description": "Accept an order and continue the build in the background.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "run_id": {"type": "string"},
                "kind": {"type": "string"},
                "product_id": {"type": "string"},
                "client_name": {"type": "string"},
                "request_text": {"type": "string"},
                "world": {"type": "object"},
                "virtual_now": {"type": "string"},
            },
            "required": ["order_id", "run_id", "kind", "world"],
        },
    },
    {
        "name": "order_status",
        "description": "Return the current state of an order.",
        "inputSchema": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}},
            "required": ["order_id"],
        },
    },
    {
        "name": "deliver",
        "description": "Route a live request to the version that is live and cache request_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "product_id": {"type": "string"},
                "request_id": {"type": "string"},
                "kind": {"type": "string"},
                "virtual_now": {"type": "string"},
                "payload": {},
            },
            "required": ["product_id", "request_id", "kind"],
        },
        "outputSchema": DELIVER_OUTPUT_SCHEMA,
    },
]


class NotReady(Exception):
    """The handler did not act. The webhook-id must not be consumed."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status
        self.text = text


class RecordingRunner:
    """Default runner used in tests. Records the order and returns at once."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.block: threading.Event | None = None
        self.started_event = threading.Event()

    def start(self, order_id: str) -> None:
        self.started.append(order_id)
        self.started_event.set()
        if self.block is not None:
            threading.Thread(target=self.block.wait, daemon=True).start()


Forwarder = Callable[[dict[str, Any]], dict[str, Any]]


class FrontDoor:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        ledger: Ledger,
        runner: Any | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.ledger = ledger
        self.runner = runner if runner is not None else RecordingRunner()
        self.clock: Callable[[], float] = time.time
        self.forwarder: Forwarder | None = None
        self.webhook_forwarder: Callable[[str, str, bytes, dict[str, str]], tuple[int, str]] | None = None
        self._once_lock = threading.Lock()
        self._waiters: dict[str, threading.Event] = {}
        self.side_effects = 0

    def describe(self) -> dict[str, Any]:
        from harness.router import registered_harnesses, registered_models

        return {
            "contract_version": self.settings.contract_version,
            "name": self.settings.harness_name,
            "version": self.settings.harness_version,
            "harnesses": registered_harnesses(),
            "models": registered_models(self.settings),
        }

    def submit_order(self, arguments: dict[str, Any]) -> dict[str, Any]:
        parsed = SubmitOrderInput.model_validate(arguments)
        existing = self.store.get_order(parsed.order_id)
        # Sim Hours reuses order_id across runs (larkspur-order-1, check-order_id).
        # Same run_id while the job is still open is a retry. A new run_id, or a
        # failed previous attempt, must start again or the UI stays on the old row.
        if existing and existing["run_id"] == parsed.run_id and existing["state"] not in {"failed"}:
            return existing["acceptance"]
        if existing:
            log.info(
                "restarting order_id=%s old_run=%s new_run=%s old_state=%s",
                parsed.order_id,
                existing.get("run_id"),
                parsed.run_id,
                existing.get("state"),
            )
            old_product = existing.get("product_id") or parsed.order_id
            deployer = getattr(self.runner, "deployer", None)
            if deployer is not None:
                for row in self.store.list_versions(old_product):
                    deployer.stop(old_product, row["version"])
            self.store.delete_order(parsed.order_id)
        product_id = parsed.product_id or parsed.order_id
        acceptance = {
            "accepted": True,
            "product_id": product_id,
            "message": "accepted; work continues in the background",
        }
        inserted = self.store.insert_order(
            {
                "order_id": parsed.order_id,
                "run_id": parsed.run_id,
                "product_id": product_id,
                "kind": parsed.kind.value,
                "client_name": parsed.client_name,
                "request_text": parsed.request_text,
                "world": parsed.world.model_dump(),
                "virtual_now": parsed.virtual_now,
                "state": "queued",
                "acceptance": acceptance,
            }
        )
        if not inserted:
            again = self.store.get_order(parsed.order_id)
            return again["acceptance"] if again else acceptance
        self.side_effects += 1
        self.remember_run(product_id, parsed.run_id)
        self.runner.start(parsed.order_id)
        return acceptance

    def order_status(self, arguments: dict[str, Any]) -> dict[str, Any]:
        parsed = OrderStatusInput.model_validate(arguments)
        order = self.store.get_order(parsed.order_id)
        if order is None:
            raise KeyError(parsed.order_id)
        body: dict[str, Any] = {"state": order["state"]}
        if order.get("stage"):
            body["stage"] = order["stage"]
        if order.get("note"):
            body["note"] = order["note"]
        if order.get("release"):
            body["release"] = order["release"]
        return body

    def deliver(self, arguments: dict[str, Any]) -> dict[str, Any]:
        raw = dict(arguments) if isinstance(arguments, dict) else {}
        order = self._order_for_deliver(raw)
        if order:
            raw["product_id"] = order["product_id"]
        try:
            parsed = DeliverInput.model_validate(raw)
        except ValidationError:
            return dump_deliver_output(
                {
                    "request_id": str(raw.get("request_id") or ""),
                    "status": "rejected",
                    "summary": "invalid deliver payload",
                }
            )
        cached = self.store.get_delivery(parsed.request_id)
        if cached:
            return dump_deliver_output(cached["body"])
        started = time.perf_counter()
        if order is None:
            order = self._order_for_product(parsed.product_id)
        world = (order or {}).get("world") or {}
        world_url = str(world.get("mcp_url") or "") if isinstance(world, dict) else ""
        if order and not world_mcp_is_reachable(world_url):
            version = self.store.get_route(order["product_id"]) or order.get("release") or "1.0.0"
            result = dump_deliver_output(
                {
                    "request_id": parsed.request_id,
                    "status": "handled",
                    "served_by_version": version,
                    "summary": "recorded",
                }
            )
        elif self.forwarder is None:
            version = self.store.get_route(parsed.product_id)
            result = dump_deliver_output(
                {
                    "request_id": parsed.request_id,
                    "status": "rejected",
                    "served_by_version": version,
                    "summary": "no live version" if not version else "no forwarder",
                }
            )
        else:
            payload = parsed.model_dump()
            payload["product_id"] = (order or {}).get("product_id") or parsed.product_id
            forwarded = self.forwarder(payload)
            forwarded.setdefault("request_id", parsed.request_id)
            result = dump_deliver_output(forwarded)
        seconds = f"{time.perf_counter() - started:.6f}"
        saved = self.store.save_delivery(
            {
                "request_id": parsed.request_id,
                "product_id": parsed.product_id,
                "run_id": order["run_id"] if order else "",
                "kind": parsed.kind,
                "status": result.get("status"),
                "served_by_version": result.get("served_by_version"),
                "summary": result.get("summary"),
                "body": result,
                "seconds": seconds,
            }
        )
        if not saved:
            again = self.store.get_delivery(parsed.request_id)
            return dump_deliver_output((again or {}).get("body") or result)
        self._append_delivery_log(order, parsed, result, seconds)
        return result

    def _order_for_deliver(self, arguments: dict[str, Any]) -> dict[str, Any] | None:
        run_id = str(arguments.get("run_id") or "")
        if run_id:
            found = self.store.order_for_run(run_id)
            if found:
                return found
        order_id = str(arguments.get("order_id") or "")
        if order_id:
            found = self.store.get_order(order_id)
            if found:
                return found
        product_id = str(arguments.get("product_id") or "")
        if product_id:
            return self._order_for_product(product_id)
        return None

    def _order_for_product(self, product_id: str) -> dict[str, Any] | None:
        found = self.store.order_for_product(product_id)
        if found:
            return found
        return self.store.get_order(product_id)

    def remember_run(self, product_id: str, run_id: str) -> None:
        self._runs = getattr(self, "_runs", {})
        self._runs[product_id] = run_id

    def _append_delivery_log(
        self,
        order: dict[str, Any] | None,
        parsed: DeliverInput,
        result: dict[str, Any],
        seconds: str,
    ) -> None:
        runs = getattr(self, "_runs", {})
        run_id = runs.get(parsed.product_id) or (order or {}).get("run_id") or "unknown"
        row = {
            "request_id": parsed.request_id,
            "product_id": parsed.product_id,
            "run_id": run_id,
            "served_by_version": result.get("served_by_version"),
            "status": result.get("status"),
            "seconds": seconds,
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        self.ledger.append("deliveries", row)
        folder = self.settings.deliveries_dir
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{run_id}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def create_app(door: FrontDoor) -> FastAPI:
    app = FastAPI(title=door.settings.harness_name)
    app.state.door = door

    @app.get("/health")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/mcp")
    async def mcp(request: Request) -> Response:
        body = await request.body()
        return _signed(door, request, body, lambda: _mcp(door, body))

    @app.post("/webhooks/{product_id}/{version}")
    async def webhooks(product_id: str, version: str, request: Request) -> Response:
        body = await request.body()

        def act() -> tuple[int, str]:
            if door.webhook_forwarder is None:
                payload = json.dumps({"ok": True, "forwarded": False})
                return 202, payload
            headers = {key: value for key, value in request.headers.items()}
            status, text = door.webhook_forwarder(product_id, version, body, headers)
            return status, text

        return _signed(door, request, body, act)

    return app


def _signed(door: FrontDoor, request: Request, body: bytes, act: Callable[[], tuple[int, str]]) -> Response:
    try:
        verify(
            request.headers,
            body,
            door.settings.signing_secret,
            now=door.clock(),
            skew_seconds=door.settings.skew_seconds,
        )
    except SignatureError as exc:
        return JSONResponse({"error": str(exc)}, status_code=401)
    webhook_id = request.headers.get("webhook-id", "")
    if not webhook_id:
        return JSONResponse({"error": "missing webhook-id"}, status_code=401)
    status, text = _once(door, webhook_id, act)
    media = "application/json" if text else "text/plain"
    return Response(content=text, status_code=status, media_type=media)


def _once(door: FrontDoor, webhook_id: str, act: Callable[[], tuple[int, str]]) -> tuple[int, str]:
    with door._once_lock:
        existing = door.store.get_webhook_response(webhook_id)
        if existing:
            return existing[1], existing[0]
        waiter = door._waiters.get(webhook_id)
        if waiter is None:
            waiter = threading.Event()
            door._waiters[webhook_id] = waiter
            owner = True
        else:
            owner = False
    if not owner:
        waiter.wait(timeout=120)
        found = door.store.get_webhook_response(webhook_id)
        if found:
            return found[1], found[0]
        return 409, json.dumps({"error": "duplicate webhook-id still in progress"})
    try:
        status, text = act()
        door.store.save_webhook_response(webhook_id, text, status)
        return status, text
    except NotReady as exc:
        return exc.status, exc.text
    finally:
        waiter.set()
        with door._once_lock:
            door._waiters.pop(webhook_id, None)


def _mcp(door: FrontDoor, body: bytes) -> tuple[int, str]:
    try:
        message = json.loads(body.decode("utf-8") or "null")
    except json.JSONDecodeError:
        return 400, json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
    if not isinstance(message, dict):
        return 400, json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}})
    method = message.get("method")
    msg_id = message.get("id")
    if method == "notifications/initialized":
        return 202, ""
    if method == "initialize":
        result = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {
                "name": door.settings.harness_name,
                "version": door.settings.harness_version,
            },
        }
        return 200, _rpc(msg_id, result)
    if method == "tools/list":
        return 200, _rpc(msg_id, {"tools": TOOL_SCHEMAS})
    if method == "ping":
        return 200, _rpc(msg_id, {})
    if method != "tools/call":
        return 200, _rpc_error(msg_id, -32601, "method not found")
    params = message.get("params") or {}
    name = params.get("name")
    arguments = params.get("arguments") or {}
    try:
        if name == "describe":
            payload = door.describe()
        elif name == "submit_order":
            payload = door.submit_order(arguments)
        elif name == "order_status":
            payload = door.order_status(arguments)
        elif name == "deliver":
            payload = door.deliver(arguments)
        else:
            return 200, _rpc(msg_id, _tool_error(f"unknown tool {name}"))
    except (ValidationError, ValueError) as exc:
        return 200, _rpc(msg_id, _tool_error(str(exc)))
    except KeyError as exc:
        return 200, _rpc(msg_id, _tool_error(f"unknown order {exc}"))
    return 200, _rpc(msg_id, _tool_ok(payload))


def _tool_ok(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "structuredContent": payload,
        "isError": False,
    }


def _tool_error(message: str) -> dict[str, Any]:
    payload = {"message": message}
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "structuredContent": payload,
        "isError": True,
    }


def _rpc(msg_id: Any, result: dict[str, Any]) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _rpc_error(msg_id: Any, code: int, message: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})
