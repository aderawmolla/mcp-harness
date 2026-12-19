"""Product HTTP service. Code moves money. The model only classifies."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from classify import classify
from engine import decide, idempotency_key, next_open_week, over_limit
from toolclient import ToolClient, ToolError

ALIASES = {
    "ticket_id": ("ticket_id", "ticketId", "id"),
    "text": ("text", "body", "message", "content"),
    "email": ("customer_email", "email", "customerEmail"),
    "order_id": ("order_id", "orderId", "order_number", "orderNumber"),
    "opened_at": ("opened_at", "openedAt", "created_at", "createdAt"),
    "customer": ("customer", "customer_id", "customerId"),
    "gift": ("gift", "is_gift", "isGift"),
    "delivery_date": ("delivery_date", "deliveryDate", "delivered_at"),
    "shipping_fee": ("shipping_fee", "shippingFee", "shipping"),
    "open_dispute": ("open_dispute", "openDispute", "dispute"),
    "lines": ("lines", "items"),
    "line_id": ("line_id", "lineId", "id"),
    "name": ("name", "title", "sku"),
    "price_paid": ("price_paid", "pricePaid", "price", "amount", "paid"),
    "final_sale": ("final_sale", "finalSale"),
    "refunded": ("refunded", "amount_refunded", "already_refunded"),
    "kit_parts": ("kit_parts", "kitParts", "parts"),
    "list_price": ("list_price", "listPrice"),
    "count": ("count", "returns", "n"),
    "out_of_stock": ("out_of_stock", "outOfStock"),
    "approval_id": ("approval_id", "approvalId", "id"),
    "subscription_id": ("subscription_id", "subscriptionId", "sub_id"),
    "address": ("address", "delivery_address", "shipping_address", "new_address"),
    "lines": ("lines", "items", "meals"),
    "week": ("week", "delivery_week", "target_week"),
    "meal": ("meal", "meal_name", "new_meal"),
}


class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.data = {"deliveries": {}, "approvals": {}, "events": []}

    def save(self) -> None:
        self.path.write_text(json.dumps(self.data, indent=2, sort_keys=True), encoding="utf-8")


def create_server(mold_path: str) -> FastAPI:
    mold = json.loads(Path(mold_path).read_text(encoding="utf-8"))
    state = State(Path(os.environ.get("APP_STATE", "app-state.json")))
    version = os.environ.get("APP_VERSION", mold.get("version", "0"))
    tools = ToolClient(
        os.environ.get("WORLD_MCP_URL", ""),
        os.environ.get("WORLD_TOKEN", ""),
    )
    secret = os.environ.get("WEBHOOK_SECRET", "")
    app = FastAPI()

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": version}

    @app.post("/deliver")
    def deliver(body: dict[str, Any]) -> dict[str, Any]:
        request_id = str(body.get("request_id") or "")
        with state.lock:
            cached = state.data["deliveries"].get(request_id)
            if cached:
                return cached
        try:
            result = _deliver(mold, tools, state, body, version)
        except ToolError as exc:
            result = {
                "request_id": request_id,
                "status": "deferred" if exc.temporary else "rejected",
                "served_by_version": version,
                "summary": f"{exc.code}: {exc}"[:2000],
            }
        with state.lock:
            # A concurrent twin may have stored the first result.
            existing = state.data["deliveries"].get(request_id)
            if existing:
                return existing
            state.data["deliveries"][request_id] = result
            state.save()
        return result

    @app.post("/webhook")
    async def webhook(request: Request) -> Response:
        raw = await request.body()
        if secret:
            try:
                verify_headers(request.headers, raw, secret)
            except Exception as exc:
                return JSONResponse({"error": str(exc)}, status_code=401)
        try:
            payload = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            return JSONResponse({"error": "invalid json"}, status_code=400)
        event_id = _event_id(payload)
        with state.lock:
            if event_id and event_id in state.data["events"]:
                return JSONResponse({"ok": True, "duplicate": True})
        if payload.get("type") == "approval.decided":
            _approval(mold, tools, state, payload.get("data") or {}, version)
        # refund.settled and other money events are recorded by event_id; no extra mutation.
        with state.lock:
            if event_id and event_id not in state.data["events"]:
                state.data["events"].append(event_id)
                state.save()
        return JSONResponse({"ok": True})

    return app


def _deliver(mold: dict, tools: ToolClient, state: State, body: dict, version: str) -> dict[str, Any]:
    request_id = str(body.get("request_id") or "")
    kind = str(body.get("kind") or "")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    if "packing" in kind.lower() and "ticket" not in kind.lower():
        return _packing_job(mold, tools, body, payload, version)
    ticket_id = _pick(payload, "ticket_id") or _pick(payload, "id")
    if not ticket_id:
        return _result(request_id, version, "rejected", "payload has no ticket id")
    get_ticket = _role(mold, "get_ticket")
    ticket: Any = payload
    if get_ticket:
        try:
            ticket = _unwrap(_call_schema(tools, get_ticket, mold, {"ticket_id": ticket_id}))
        except ToolError as exc:
            if not exc.temporary:
                raise
            ticket = payload
    if not isinstance(ticket, dict):
        ticket = {"text": str(ticket), "ticket_id": ticket_id}
    ticket = _unwrap(ticket)
    if payload.get("order_id") and not _pick(ticket, "order_id"):
        ticket = {**ticket, "order_id": payload.get("order_id")}
    text = str(_pick(ticket, "text") or _pick(payload, "text") or "")
    labels = classify(text, mold.get("keywords") or {})
    order, email_matches = _load_order(mold, tools, ticket)
    order = _unwrap(order) if order else order
    line = _select_line(order, text)
    subscription_id = (
        _pick(ticket, "subscription_id")
        or (_pick(order, "subscription_id") if order else None)
        or _load_subscription(mold, tools, ticket, order)
    )
    params = mold.get("parameters") or {}
    facts = {
        "ticket_id": ticket_id,
        "text": text,
        "opened_at": _pick(ticket, "opened_at"),
        "virtual_now": body.get("virtual_now"),
        "order_id": _pick(order, "order_id") if order else _pick(ticket, "order_id") or payload.get("order_id"),
        "subscription_id": subscription_id,
        "address": _pick(payload, "address") or _pick(ticket, "address"),
        "email_matches": email_matches,
        "gift": bool(_pick(order, "gift")) if order else False,
        "delivery_date": _pick(order, "delivery_date") if order else None,
        "shipping_fee": _pick(order, "shipping_fee") if order else "0",
        "open_dispute": bool(_pick(order, "open_dispute")) if order else False,
        "recent_returns": _returns(mold, tools, ticket, params),
        "line": line,
        "labels": sorted(labels),
        "week": payload.get("week") or next_open_week({"virtual_now": body.get("virtual_now")}, params),
        "meal": payload.get("meal"),
    }
    plan = decide(facts, mold)
    _execute(mold, tools, state, plan, ticket_id, request_id, labels)
    summary = plan["reply"].replace("\n", " ")[:2000]
    return _result(request_id, version, plan["status"], summary)


def _packing_job(mold, tools, body: dict, payload: dict, version: str) -> dict[str, Any]:
    request_id = str(body.get("request_id") or "")
    params = mold.get("parameters") or {}
    week = str(payload.get("week") or next_open_week({"virtual_now": body.get("virtual_now")}, params) or "")
    summary = str(payload.get("summary") or "Weekly packing report.")
    name = _role(mold, "packing_report")
    if name:
        _call_schema(
            tools,
            name,
            mold,
            {
                "week": week,
                "summary": summary,
                "idempotency_key": idempotency_key("packing", week or request_id, "report"),
            },
        )
    return _result(request_id, version, "handled", f"packing report filed for {week or 'this week'}")


def _execute(mold, tools, state, plan, ticket_id, request_id, labels) -> None:
    action = plan["action"]
    if action in {"skip", "pause", "cancel", "swap", "address", "packing"}:
        _ops(mold, tools, plan, ticket_id, request_id)
        _speak(mold, tools, plan, ticket_id, request_id, plan.get("ticket_status") or "solved")
        return
    if action == "replacement":
        replaced = _replace(mold, tools, plan, ticket_id, request_id)
        if replaced and "decline_replacement" not in labels:
            _label(mold, tools, plan, ticket_id, free=True)
            _speak(mold, tools, plan, ticket_id, request_id, plan.get("ticket_status") or "solved")
            return
        if _needs_approval_now(plan, mold):
            _ask_approval(mold, tools, state, plan, ticket_id, request_id)
            return
        plan = dict(plan)
        plan["action"] = "refund"
        plan["needs_approval"] = False
    if plan.get("needs_approval"):
        _ask_approval(mold, tools, state, plan, ticket_id, request_id)
        return
    if action in {"refund", "credit"} or plan["action"] in {"refund", "credit"}:
        _money(mold, tools, plan, ticket_id)
    _speak(mold, tools, plan, ticket_id, request_id, plan.get("ticket_status"))


def _ops(mold, tools, plan, ticket_id, request_id) -> None:
    role = {
        "skip": "skip",
        "pause": "pause",
        "cancel": "cancel",
        "swap": "swap",
        "address": "update_address",
        "packing": "packing_report",
    }.get(plan["action"])
    name = _role(mold, role) if role else None
    if name:
        _call_schema(
            tools,
            name,
            mold,
            {
                "ticket_id": ticket_id,
                "order_id": plan.get("order_id"),
                "subscription_id": plan.get("subscription_id"),
                "amount": plan.get("amount"),
                "idempotency_key": idempotency_key(plan["action"], ticket_id, plan.get("line_id") or plan.get("subscription_id") or "none"),
                "line_id": plan.get("line_id"),
                "reason": plan.get("action"),
                "issue": plan.get("action"),
                "address": plan.get("address"),
                "status": "solved",
                "text": plan.get("reply"),
                "week": plan.get("week"),
                "until_week": plan.get("until_week"),
                "meal": plan.get("meal"),
                "summary": plan.get("summary") or plan.get("reply"),
            },
        )
    if plan["action"] == "packing" and str(plan.get("amount") or "0") not in {"0", "0.00"}:
        credit = _role(mold, "credit") or _role(mold, "refund")
        if credit:
            _call_schema(
                tools,
                credit,
                mold,
                {
                    "order_id": plan.get("order_id"),
                    "ticket_id": ticket_id,
                    "line_id": plan.get("line_id"),
                    "amount": plan.get("amount"),
                    "subscription_id": plan.get("subscription_id"),
                    "idempotency_key": idempotency_key("credit", ticket_id, plan.get("line_id") or "none"),
                },
            )


def _call_schema(tools, name: str, mold: dict, candidates: dict) -> Any:
    schema = (mold.get("tool_schemas") or {}).get(name) or {}
    props = schema.get("properties") if isinstance(schema, dict) else {}
    alias = {
        "ticket_id": "ticket_id",
        "ticketId": "ticket_id",
        "order_id": "order_id",
        "orderId": "order_id",
        "subscription_id": "subscription_id",
        "subscriptionId": "subscription_id",
        "idempotency_key": "idempotency_key",
        "idempotencyKey": "idempotency_key",
        "amount": "amount",
        "line_id": "line_id",
        "lineId": "line_id",
        "reason": "reason",
        "issue": "issue",
        "address": "address",
        "status": "status",
        "text": "text",
        "channel": "channel",
        "subject": "ticket_id",
        "week": "week",
        "weeks": "weeks",
        "until_week": "until_week",
        "meal": "meal",
        "summary": "summary",
        "customer": "customer",
        "reason": "reason",
    }
    if props:
        args = {}
        for prop, spec in props.items():
            source = alias.get(prop, prop)
            value = candidates.get(source)
            if value not in (None, ""):
                args[prop] = _coerce_arg(value, spec if isinstance(spec, dict) else {})
        return tools.call(name, args)
    args = {key: value for key, value in candidates.items() if value not in (None, "")}
    try:
        return tools.call(name, args)
    except ToolError as exc:
        if "invalid" not in f"{exc.code} {exc}".lower():
            raise
        for keys in (
            ("subscription_id", "idempotency_key"),
            ("order_id", "idempotency_key"),
            ("ticket_id", "idempotency_key"),
            ("order_id", "amount", "idempotency_key"),
        ):
            slim = {key: args[key] for key in keys if key in args}
            if slim:
                try:
                    return tools.call(name, slim)
                except ToolError:
                    continue
        raise


def _load_subscription(mold, tools, ticket, order) -> str | None:
    name = _role(mold, "get_subscription")
    if not name:
        return None
    sid = _pick(ticket, "subscription_id") or (_pick(order, "subscription_id") if order else None)
    oid = _pick(ticket, "order_id") or (_pick(order, "order_id") if order else None)
    if not sid and not oid:
        return None
    try:
        result = _call_schema(
            tools,
            name,
            mold,
            {"subscription_id": sid, "order_id": oid, "ticket_id": _pick(ticket, "ticket_id")},
        )
    except ToolError:
        return sid
    if isinstance(result, dict):
        return _pick(result, "subscription_id") or sid
    return sid


def _replace(mold, tools, plan, ticket_id, request_id) -> bool:
    name = _role(mold, "replacement")
    if not name or not plan.get("order_id") or not plan.get("line_id"):
        return False
    result = tools.call(
        name,
        {
            "order_id": plan["order_id"],
            "line_id": plan["line_id"],
            "idempotency_key": idempotency_key("replacement", ticket_id, plan["line_id"]),
        },
    )
    if isinstance(result, dict) and _pick(result, "out_of_stock"):
        return False
    return True


def _money(mold, tools, plan, ticket_id) -> None:
    role = "credit" if plan["action"] == "credit" else "refund"
    name = _role(mold, role)
    if not name or not plan.get("order_id"):
        return
    _call_schema(
        tools,
        name,
        mold,
        {
            "order_id": plan["order_id"],
            "line_id": plan.get("line_id"),
            "amount": plan["amount"],
            "reason": plan.get("action") or role,
            "idempotency_key": idempotency_key(role, ticket_id, plan.get("line_id") or "none"),
        },
    )


def _label(mold, tools, plan, ticket_id, free: bool) -> None:
    name = _role(mold, "label")
    if not name or not plan.get("order_id"):
        return
    tools.call(
        name,
        {
            "order_id": plan["order_id"],
            "free": free,
            "idempotency_key": idempotency_key("label", ticket_id, plan.get("line_id") or "none"),
        },
    )


def _ask_approval(mold, tools, state, plan, ticket_id, request_id) -> None:
    name = _role(mold, "request_approval")
    approval_id = f"local-{ticket_id}-{plan.get('line_id')}"
    if name:
        result = _call_schema(
            tools,
            name,
            mold,
            {
                "channel": plan.get("channel") or "",
                "subject": ticket_id,
                "amount": plan["amount"],
                "idempotency_key": idempotency_key("approval", ticket_id, plan.get("line_id") or "none"),
            },
        )
        if isinstance(result, dict) and _pick(result, "approval_id"):
            approval_id = str(_pick(result, "approval_id"))
    pending = {
        "plan": plan,
        "ticket_id": ticket_id,
        "request_id": request_id,
    }
    with state.lock:
        state.data["approvals"][approval_id] = pending
        state.save()
    note = _role(mold, "note")
    if note:
        tools.call(
            note,
            {
                "ticket_id": ticket_id,
                "text": f"Waiting for approval of {plan['amount']}.",
                "idempotency_key": idempotency_key("note", ticket_id, request_id),
            },
        )


def _approval(mold, tools, state, data: dict, version: str) -> None:
    del version
    approval_id = str(_pick(data, "approval_id") or "")
    with state.lock:
        pending = state.data["approvals"].get(approval_id)
    if not pending:
        return
    decision = str(data.get("decision") or "")
    plan = pending["plan"]
    ticket_id = pending["ticket_id"]
    if decision == "approved":
        _money(mold, tools, plan, ticket_id)
        plan = dict(plan)
        plan["ticket_status"] = "solved"
        plan["needs_approval"] = False
        _speak(mold, tools, plan, ticket_id, pending["request_id"], "solved")
    else:
        plan = dict(plan)
        plan["reply"] = "The approval was not granted. No money was moved."
        _speak(mold, tools, plan, ticket_id, pending["request_id"], "solved")


def _speak(mold, tools, plan, ticket_id, request_id, status: str | None) -> None:
    reply = _role(mold, "reply")
    if reply and plan.get("reply"):
        tools.call(
            reply,
            {
                "ticket_id": ticket_id,
                "text": plan["reply"],
                "idempotency_key": idempotency_key("reply", ticket_id, request_id),
            },
        )
    set_status = _role(mold, "set_status")
    if set_status and status:
        tools.call(
            set_status,
            {
                "ticket_id": ticket_id,
                "status": status,
                "idempotency_key": idempotency_key("status", ticket_id, request_id + status),
            },
        )


def _needs_approval_now(plan: dict, mold: dict) -> bool:
    del mold
    from decimal import Decimal

    if not plan.get("approval_limit"):
        return False
    return over_limit(
        Decimal(plan["amount"]),
        Decimal(str(plan["approval_limit"])),
        str(plan.get("approval_op") or "gt"),
    )


def _load_order(mold, tools, ticket) -> tuple[dict | None, bool]:
    order_id = _pick(ticket, "order_id")
    email = _pick(ticket, "email")
    customer = _pick(ticket, "customer") or email
    if order_id and _role(mold, "get_order"):
        order = _unwrap(tools.call(_role(mold, "get_order"), {"order_id": order_id}))
        return (order if isinstance(order, dict) else None), True
    finder = _role(mold, "find_orders")
    if (email or customer) and finder:
        found = _unwrap(
            _call_schema(tools, finder, mold, {"email": email, "customer": customer or email, "query": email or customer})
        )
        orders = []
        if isinstance(found, dict):
            orders = found.get("orders") or []
        elif isinstance(found, list):
            orders = found
        if len(orders) == 1 and isinstance(orders[0], dict):
            return orders[0], True
        return None, False
    return None, False


def _returns(mold, tools, ticket, params) -> int:
    name = _role(mold, "customer_returns")
    if not name:
        return 0
    customer = _pick(ticket, "customer") or _pick(ticket, "email")
    if not customer:
        return 0
    days = int(params.get("handoff_returns_days") or 90)
    result = tools.call(name, {"customer": customer, "days": days})
    if isinstance(result, dict):
        value = _pick(result, "count")
        return int(value or 0)
    return 0


def _select_line(order: dict | None, text: str) -> dict | None:
    if not order:
        return None
    lines = _pick(order, "lines") or []
    if not isinstance(lines, list) or not lines:
        return None
    normalised = [_normal_line(line) for line in lines if isinstance(line, dict)]
    if len(normalised) == 1:
        line = normalised[0]
    else:
        lowered = text.lower()
        chosen = None
        for line in normalised:
            if line["name"] and line["name"].lower() in lowered:
                chosen = line
                break
        line = chosen or normalised[0]
    for part in line.get("kit_parts") or []:
        name = str(part.get("name") or "")
        if name and name.lower() in text.lower():
            line["returned_part"] = name
            break
    return line


def _normal_line(line: dict) -> dict:
    parts = _pick(line, "kit_parts") or []
    kit_parts = []
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict):
                kit_parts.append({"name": _pick(part, "name"), "list_price": str(_pick(part, "list_price") or "0")})
    return {
        "line_id": str(_pick(line, "line_id") or ""),
        "name": str(_pick(line, "name") or ""),
        "price_paid": str(_pick(line, "price_paid") or "0"),
        "final_sale": bool(_pick(line, "final_sale")),
        "refunded": str(_pick(line, "refunded") or "0"),
        "kit_parts": kit_parts,
        "returned_part": None,
    }


def _approval_done_guard(data: dict) -> str:
    return str(_pick(data, "approval_id") or "") + ":" + str(data.get("decision") or "")


def _event_id(payload: dict) -> str:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    if payload.get("type") == "approval.decided":
        return "approval:" + _approval_done_guard(data)
    if payload.get("type") == "refund.settled":
        return "refund:" + str(_pick(data, "refund_id") or data.get("refund_id") or "")
    return str(payload.get("id") or "")


def _role(mold: dict, role: str) -> str | None:
    for item in mold.get("tools") or []:
        if item.get("role") == role and item.get("name"):
            return str(item["name"])
    return None


def _unwrap(obj: Any) -> Any:
    if isinstance(obj, str):
        stripped = obj.strip()
        if stripped[:1] in "{[":
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                return obj
        else:
            return obj
    if not isinstance(obj, dict):
        return obj
    data = obj["data"] if obj.get("ok") is True and "data" in obj else obj
    if isinstance(data, dict) and data.get("response") is not None and data.get("tool"):
        return data["response"]
    return data


def _coerce_arg(value: Any, spec: dict) -> Any:
    typ = spec.get("type")
    desc = str(spec.get("description") or "").lower()
    if typ == "integer":
        from decimal import Decimal

        text = str(value).replace(",", "")
        number = Decimal(text)
        if any(token in desc for token in ("minor", "pence", "cent")):
            return int((number * 100).quantize(Decimal("1")))
        return int(number)
    if typ == "string":
        return str(value)
    if typ == "boolean":
        return bool(value)
    return value


def _pick(data: Any, alias: str) -> Any:
    if not isinstance(data, dict):
        return None
    for key in ALIASES.get(alias, (alias,)):
        if key in data and data[key] not in (None, ""):
            return data[key]
    lowered = {str(key).lower(): value for key, value in data.items()}
    for key in ALIASES.get(alias, (alias,)):
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return value
    return None


def _result(request_id: str, version: str, status: str, summary: str) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "status": status,
        "served_by_version": version,
        "summary": summary[:2000],
    }


def verify_headers(headers, body: bytes, secret: str) -> None:
    """Local verifier so the product does not import the harness package."""
    import base64
    import hashlib
    import hmac
    import time

    def header(name: str) -> str:
        for key, value in headers.items():
            if key.lower() == name:
                return value
        return ""

    webhook_id = header("webhook-id")
    timestamp = header("webhook-timestamp")
    presented = header("webhook-signature")
    if not webhook_id or not timestamp or not presented:
        raise ValueError("missing signature headers")
    if abs(time.time() - int(timestamp)) > 300:
        raise ValueError("timestamp skew exceeds 5 minutes")
    raw = secret[6:] if secret.startswith("whsec_") else secret
    pad = "=" * (-len(raw) % 4)
    key = base64.b64decode(raw + pad)
    signed = f"{webhook_id}.{timestamp}.".encode() + body
    expected = "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    ok = any(hmac.compare_digest(part.strip(), expected) for part in presented.split(" ") if part.strip())
    if not ok:
        raise ValueError("signature mismatch")
