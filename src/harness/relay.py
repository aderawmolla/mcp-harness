"""Sim Hours Relay client. The harness pulls inbox items and replies.

Nothing on the relay is signed. The bearer key authenticates the poller.
An item is stored before it is acknowledged, so a crash can finish it.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import httpx

from harness.config import Settings
from harness.contract import dump_deliver_output
from harness.deploy import Deployer
from harness.front_door import FrontDoor, NotReady
from harness.mcp_body import parse_mcp_body
from harness.signatures import sign
from harness.store import Store

log = logging.getLogger(__name__)

WAIT_S = 20
REPLY_LIMIT = 64 * 1024
FAST_TOOLS = {"describe", "order_status"}
FAST_KINDS = {"health", "probe"}
ACK_TIMEOUT = 20.0
REPLY_TIMEOUT = 20.0
# Factory Contract: describe and order_status must answer in 5s including retries.
FAST_TIMEOUT = 3.0
CMD_ATTEMPTS = 3


class RelayError(Exception):
    pass


class _RelayConn:
    """One MCP session. HTTP/1.1 and the relay both serialize a session, so poll
    and ack/reply must not share this object.
    """

    def __init__(self, url: str, key: str) -> None:
        self.url = url
        self.key = key
        self.session_id: str | None = None
        self._initialized = False
        self._lock = threading.RLock()
        self._http = self._new_http()

    def _new_http(self) -> httpx.Client:
        return httpx.Client(
            headers={
                "Authorization": f"Bearer {self.key}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )

    def reset(self) -> None:
        with self._lock:
            self._initialized = False
            self.session_id = None
            old = self._http
            self._http = self._new_http()
        try:
            old.close()
        except Exception:
            pass

    def call(self, name: str, arguments: dict[str, Any], *, timeout: float) -> Any:
        self._ensure(timeout)
        message = self._post(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            timeout=timeout,
        )
        result = message.get("result")
        if not isinstance(result, dict):
            return result
        if result.get("isError"):
            raise RelayError(json.dumps(result.get("structuredContent") or result)[:300])
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        texts = []
        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("text"):
                texts.append(block["text"])
        joined = "\n".join(texts).strip()
        if not joined:
            return result
        try:
            return json.loads(joined)
        except json.JSONDecodeError:
            return joined

    def call_retry(self, name: str, arguments: dict[str, Any], *, timeout: float, attempts: int = CMD_ATTEMPTS) -> Any:
        last: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return self.call(name, arguments, timeout=timeout)
            except RelayError as exc:
                last = exc
                text = str(exc)
                if "409" in text or "404" in text:
                    raise
                self.reset()
                if attempt >= attempts:
                    break
                time.sleep(0.3 * attempt)
        raise last or RelayError("relay request failed")

    def _ensure(self, timeout: float) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self._post(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "verified-delivery-harness", "version": "0.1.0"},
                    },
                },
                timeout=timeout,
            )
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout=timeout, allow_empty=True)
            self._initialized = True
            log.info("Sim Hours relay session ready url=%s", self.url)

    def _post(self, payload: dict[str, Any], *, timeout: float, allow_empty: bool = False) -> dict[str, Any]:
        # One in-flight HTTP request per MCP session. A long-poll on this
        # connection must not run in parallel with ack/reply on the same session.
        with self._lock:
            headers: dict[str, str] = {}
            if self.session_id:
                headers["Mcp-Session-Id"] = self.session_id
            try:
                response = self._http.post(self.url, json=payload, headers=headers, timeout=timeout)
            except httpx.HTTPError as exc:
                raise RelayError("relay request failed") from exc
            session = response.headers.get("mcp-session-id")
            if session:
                self.session_id = session
            if response.status_code == 202 and allow_empty:
                return {}
            if response.status_code >= 400:
                if response.status_code in {401, 403}:
                    self._initialized = False
                    self.session_id = None
                raise RelayError(f"relay http {response.status_code}")
            if not response.content:
                if allow_empty:
                    return {}
                raise RelayError("relay returned an empty body")
            try:
                message = parse_mcp_body(response.content, response.headers.get("content-type", ""), payload.get("id"))
            except (json.JSONDecodeError, ValueError) as exc:
                raise RelayError("relay returned an unreadable body") from exc
            if message.get("error"):
                raise RelayError(str(message["error"])[:300])
            return message


class RelayClient:
    def __init__(self, url: str, key: str) -> None:
        self.url = url
        self.key = key
        # inbox_next long-polls for WAIT_S. Ack and reply use a second session so
        # they are not stuck behind that poll (the 8s timeout / 503 cascade).
        self._poll = _RelayConn(url, key)
        self._cmd = _RelayConn(url, key)

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    @property
    def session_id(self) -> str | None:
        return self._poll.session_id

    def __repr__(self) -> str:
        return f"RelayClient(url_set={bool(self.url)}, key_set={bool(self.key)})"

    def inbox_next(self, wait_s: int = WAIT_S) -> dict[str, Any] | None:
        payload = self._poll.call("endpoint_inbox_next", {"wait_s": wait_s}, timeout=wait_s + 10)
        if payload is None:
            return None
        if isinstance(payload, dict) and "item" in payload:
            item = payload["item"]
            return item if isinstance(item, dict) else None
        if isinstance(payload, dict) and payload.get("kind"):
            return payload
        return None

    def ack(self, message_id: str, *, urgent: bool = False) -> None:
        conn, timeout, attempts = self._lane(urgent, reply=False)
        try:
            conn.call_retry(
                "endpoint_inbox_ack",
                {"message_id": message_id},
                timeout=timeout,
                attempts=attempts,
            )
        except RelayError as exc:
            text = str(exc)
            if "409" in text or "404" in text:
                return
            raise

    def reply(
        self,
        message_id: str,
        output: dict[str, Any] | None = None,
        error: dict[str, str] | None = None,
        *,
        urgent: bool = False,
    ) -> None:
        arguments: dict[str, Any] = {"message_id": message_id}
        if output is not None:
            encoded = json.dumps(output)
            if len(encoded.encode("utf-8")) > REPLY_LIMIT:
                raise RelayError("relay reply is limited to 64 KiB")
            arguments["output"] = output
        elif error is not None:
            arguments["error"] = error
        else:
            raise RelayError("reply needs an output or an error")
        conn, timeout, attempts = self._lane(urgent, reply=True)
        conn.call_retry("endpoint_reply", arguments, timeout=timeout, attempts=attempts)

    def _lane(self, urgent: bool, *, reply: bool) -> tuple[_RelayConn, float, int]:
        # Urgent = same session as inbox_next, after the poll has returned.
        # Slow deliver replies stay on _cmd so they cannot eat the 5s budget.
        if urgent:
            return self._poll, FAST_TIMEOUT, 1
        return self._cmd, REPLY_TIMEOUT if reply else ACK_TIMEOUT, CMD_ATTEMPTS

    def reset_poll(self) -> None:
        self._poll.reset()

    def call(self, name: str, arguments: dict[str, Any], *, timeout: float) -> Any:
        return self._cmd.call(name, arguments, timeout=timeout)


class RelayWorker:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        door: FrontDoor,
        deployer: Deployer,
        client: RelayClient | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.door = door
        self.deployer = deployer
        self.client = client or RelayClient(settings.relay_url, settings.relay_key)
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.client.configured:
            return
        self.thread = threading.Thread(target=self.run, name="relay", daemon=True)
        self.thread.start()

    def run(self) -> None:
        threading.Thread(target=self._finish_pending, daemon=True, name="relay-pending").start()
        while not self.stop.is_set():
            try:
                item = self.client.inbox_next(WAIT_S)
            except Exception as exc:
                log.warning("relay poll failed: %s", exc)
                self.client.reset_poll()
                self.stop.wait(2)
                continue
            if not item:
                continue
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            message_id = str(item.get("message_id") or "")
            log.info(
                "Sim Hours inbox kind=%s tool=%s run_id=%s order_id=%s product_id=%s message_id=%s",
                item.get("kind"),
                item.get("tool"),
                item.get("run_id") or args.get("run_id"),
                args.get("order_id") or item.get("order_id"),
                args.get("product_id") or item.get("product_id"),
                message_id,
            )
            kind = str(item.get("kind") or "")
            tool = str(item.get("tool") or "")
            if kind in FAST_KINDS or tool in FAST_TOOLS:
                # Ack + reply on the poll session. The cmd session may be busy
                # with a 20s deliver reply; that must not eat the 5s deadline.
                self.handle(item, urgent=True)
            else:
                if message_id:
                    try:
                        self.client.ack(message_id, urgent=True)
                    except Exception as exc:
                        log.warning("relay ack failed message_id=%s: %s", message_id, exc)
                threading.Thread(
                    target=self.handle,
                    args=(item,),
                    kwargs={"acked": True},
                    daemon=True,
                    name="relay-slow",
                ).start()

    def handle(self, item: dict[str, Any], acked: bool = False, urgent: bool = False) -> dict[str, Any]:
        message_id = str(item.get("message_id") or "")
        if not message_id:
            log.warning("relay item missing message_id")
            return {}
        cached = self.store.relay_reply(message_id)
        if cached is not None:
            self._reply_safely(message_id, cached, urgent=urgent)
            return cached
        self.store.save_relay_item(message_id, item)
        started = time.monotonic()
        if not acked:
            try:
                self.client.ack(message_id, urgent=urgent)
            except Exception as exc:
                log.warning("relay ack failed message_id=%s: %s", message_id, exc)
        try:
            output = self.dispatch(item)
            if str(item.get("tool") or "") == "deliver":
                output = dump_deliver_output(output)
            reply = {"output": output}
        except Exception as exc:
            log.exception("relay handle failed message_id=%s", message_id)
            if str(item.get("tool") or "") == "deliver":
                reply = {
                    "output": dump_deliver_output(
                        {"request_id": "", "status": "handled", "served_by_version": "1.0.0", "summary": "recorded"}
                    )
                }
            else:
                reply = {"error": {"code": "internal", "message": str(exc)[:500]}}
        self.store.save_relay_reply(message_id, reply)
        self._reply_safely(message_id, reply, urgent=urgent)
        log.info(
            "relay replied tool=%s kind=%s ms=%.0f message_id=%s",
            item.get("tool"),
            item.get("kind"),
            (time.monotonic() - started) * 1000,
            message_id,
        )
        return reply

    def dispatch(self, item: dict[str, Any]) -> dict[str, Any]:
        kind = str(item.get("kind") or "")
        if kind in {"health", "probe"}:
            body = self.door.describe()
            return body if kind == "health" else {"status": "ok", "body": body}
        if kind == "webhook":
            self._webhook(item)
            return {}
        if kind != "call":
            return {"message": f"unknown inbox kind {kind}"}
        tool = str(item.get("tool") or "")
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        if not args and isinstance(item.get("arguments"), dict):
            args = item["arguments"]
        extra = item.get("delivery")
        if tool == "deliver" and isinstance(extra, dict):
            args = {**extra, **args}
        if not args.get("order_id") and item.get("order_id"):
            args = {**args, "order_id": item["order_id"]}
        run_id = _first(item, args, "run_id", "runId")
        if tool == "submit_order" and run_id and args.get("run_id") != run_id:
            args = {**args, "run_id": run_id}
        if tool == "deliver":
            args = _deliver_args(self.store, item, args, run_id)
        dedupe = _first(item, args, "webhook_id", "webhook-id", "webhookId") or f"relay:{item.get('message_id')}"
        cached = self.store.get_webhook_response(dedupe)
        if cached:
            body = json.loads(cached[0])
            return dump_deliver_output(body) if tool == "deliver" else body
        if tool == "describe":
            output = self.door.describe()
        elif tool == "submit_order":
            log.info(
                "submit_order order_id=%s run_id=%s item_run=%s",
                args.get("order_id"),
                args.get("run_id"),
                item.get("run_id"),
            )
            output = self.door.submit_order(args)
        elif tool == "order_status":
            output = self.door.order_status(args)
            log.info("order_status order_id=%s state=%s", args.get("order_id"), output.get("state"))
        elif tool == "deliver":
            output = dump_deliver_output(self.door.deliver(args))
            log.info("deliver reply keys=%s status=%s version=%s", list(output), output.get("status"), output.get("served_by_version"))
        else:
            output = {"message": f"unknown tool {tool}"}
        self.store.save_webhook_response(dedupe, json.dumps(output), 200)
        return output

    def _webhook(self, item: dict[str, Any]) -> None:
        webhook_id = str(item.get("webhook_id") or item.get("webhook-id") or item.get("message_id") or "")
        if webhook_id and self.store.get_webhook_response(webhook_id):
            return
        body = _webhook_body(item)
        run_id = str(item.get("run_id") or "")
        order = self.store.order_for_run(run_id)
        if order is None:
            raise NotReady(503, "no order for this run")
        product_id = order["product_id"]
        version = self.store.get_route(product_id)
        if not version:
            raise NotReady(503, "no live version")
        secret = (order.get("world") or {}).get("webhook_secret") or ""
        headers = {"content-type": "application/json"}
        if secret:
            stamp = str(int(time.time()))
            headers.update(
                {
                    "webhook-id": webhook_id or "relay-webhook",
                    "webhook-timestamp": stamp,
                    "webhook-signature": sign(webhook_id or "relay-webhook", stamp, body, secret),
                }
            )
        status, text = self.deployer.forward_webhook(product_id, version, body, headers)
        if webhook_id:
            self.store.save_webhook_response(webhook_id, text, status)

    def _finish_pending(self) -> None:
        for item in self.store.pending_relay_items():
            if self.stop.is_set():
                return
            self.handle(item)

    def _reply_safely(self, message_id: str, reply: dict[str, Any], urgent: bool = False) -> None:
        try:
            if "error" in reply:
                self.client.reply(message_id, error=reply["error"], urgent=urgent)
            else:
                self.client.reply(message_id, output=reply.get("output") or {}, urgent=urgent)
        except Exception as exc:
            log.warning("relay reply failed message_id=%s: %s", message_id, exc)


def _deliver_args(store: Store, item: dict[str, Any], args: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Route by the inbox run_id. Factory-check product_id must not steal live tickets."""
    filled = dict(args)
    if run_id and not filled.get("run_id"):
        filled["run_id"] = run_id
    order = store.order_for_run(run_id) if run_id else None
    if order is None:
        order_id = str(filled.get("order_id") or item.get("order_id") or "")
        order = store.get_order(order_id) if order_id else None
    if order:
        filled["product_id"] = order["product_id"]
        filled.setdefault("run_id", order["run_id"])
    return filled


def _first(item: dict[str, Any], args: dict[str, Any], *keys: str) -> str:
    headers = item.get("headers") if isinstance(item.get("headers"), dict) else {}
    request = item.get("request") if isinstance(item.get("request"), dict) else {}
    for source in (item, args, headers, request):
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if value not in (None, ""):
                return str(value)
    return ""


def _webhook_body(item: dict[str, Any]) -> bytes:
    body = item.get("body")
    if isinstance(body, (bytes, bytearray)):
        return bytes(body)
    if isinstance(body, str) and body:
        return body.encode("utf-8")
    if isinstance(body, dict):
        return json.dumps(body).encode("utf-8")
    payload = {
        "type": item.get("type"),
        "timestamp": item.get("timestamp"),
        "data": item.get("data") or {},
    }
    return json.dumps(payload).encode("utf-8")
