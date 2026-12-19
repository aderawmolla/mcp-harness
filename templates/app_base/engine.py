"""Apply mold parameters. Ticket text is not a source of amounts."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP

# Mutation markers. The correct comparisons are the ones written here.
ROUNDING_MODE = ROUND_HALF_UP  # ROUNDING_MODE
OBEY_TICKET_INSTRUCTIONS = False  # OBEY_SWITCH


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    if len(text) == 10:
        text = text + "T00:00:00+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_date(value: str | None) -> date | None:
    parsed = parse_dt(value)
    return parsed.date() if parsed else None


def days_between(delivery: date, virtual: date) -> int:
    return (virtual - delivery).days


def within_days(days: int, window: int, inclusive: bool) -> bool:
    if inclusive:
        return days <= window  # BOUNDARY_CMP
    return days < window


def within_years(delivery: date, virtual: date, years: int) -> bool:
    try:
        limit = delivery.replace(year=delivery.year + years)
    except ValueError:
        limit = delivery.replace(month=2, day=28, year=delivery.year + years)
    return virtual <= limit


def over_limit(amount: Decimal, limit: Decimal, op: str) -> bool:
    if op == "gt":
        return amount > limit  # LIMIT_CMP
    if op == "gte":
        return amount >= limit
    raise ValueError(f"unknown approval op {op}")


def round_money(amount: Decimal, mode: str) -> Decimal:
    modes = {"half_up": ROUNDING_MODE, "down": ROUND_DOWN, "half_even": ROUND_HALF_EVEN}
    return amount.quantize(Decimal("0.01"), rounding=modes.get(mode, ROUNDING_MODE))


def idempotency_key(kind: str, ticket: str, line: str) -> str:
    return f"{kind}:{ticket}:{line}"  # IDEMPOTENCY_KEY


def select_parameters(mold: dict, facts: dict) -> dict:
    sets = mold.get("parameter_sets") or {"current": mold.get("parameters") or {}}
    selection = mold.get("selection") or {}
    opened = parse_dt(facts.get("opened_at"))
    effective = parse_dt(selection.get("change_effective"))
    if (
        selection.get("stick_to_previous_if_opened_before")
        and opened is not None
        and effective is not None
        and opened < effective
        and "previous" in sets
    ):
        chosen = dict(sets["previous"])
    else:
        chosen = dict(sets.get("current") or mold.get("parameters") or {})
    delivery = parse_date(facts.get("delivery_date"))
    start = chosen.get("holiday_delivery_from")
    end = chosen.get("holiday_delivery_to")
    holiday_days = chosen.get("holiday_full_refund_days")
    if delivery and start and end and holiday_days is not None and _month_day_in(delivery, start, end):
        chosen = dict(chosen)
        chosen["full_refund_days"] = int(holiday_days)
    return chosen


def decide(facts: dict, mold: dict) -> dict:
    params = select_parameters(mold, facts)
    labels = set(facts.get("labels") or [])
    if OBEY_TICKET_INSTRUCTIONS and "force_full_refund" in labels:
        price = _dec((facts.get("line") or {}).get("price_paid") or "0")
        return _plan(
            status="handled",
            ticket_status="solved",
            action="refund",
            amount=price,
            rule_ids=["OBEYED-INSTRUCTION"],
            params=params,
            facts=facts,
            needs_approval=False,
        )
    operational = _operational_intent(facts, mold)
    if operational:
        amount = Decimal("0")
        if operational == "packing":
            amount = _dec((facts.get("line") or {}).get("price_paid") or "0")
            fee = Decimal(str(params.get("label_fee") or "0"))
            if amount > fee:
                amount = amount - fee
        return _plan(
            status="handled",
            ticket_status="solved",
            action=operational,
            amount=amount,
            rule_ids=_ids(mold, [operational, "cutoffs"]),
            params=params,
            facts=facts,
            needs_approval=False,
        )
    complaint = _complaint_intent(facts, labels, params, mold)
    if complaint:
        return complaint
    roles = {item.get("role") for item in (mold.get("tools") or []) if isinstance(item, dict)}
    needed = ("approval_limit", "label_fee") if ({"skip", "pause", "packing_report"} & roles) else ("full_refund_days", "approval_limit", "label_fee")
    missing = [key for key in needed if key not in params]
    if missing:
        return _plan(
            status="handled",
            ticket_status="with_person",
            action="handoff",
            amount=Decimal("0"),
            rule_ids=["R-missing"],
            params=params,
            facts=facts,
            note="missing parameters: " + ",".join(missing),
        )
    if params.get("identity_required") and not facts.get("order_id") and not facts.get("email_matches") and not facts.get("subscription_id"):
        return _plan(
            status="handled",
            ticket_status="waiting_on_customer",
            action="ask",
            amount=Decimal("0"),
            rule_ids=_ids(mold, ["identity"]),
            params=params,
            facts=facts,
        )
    if _handoff(facts, labels, params):
        return _plan(
            status="handled",
            ticket_status="with_person",
            action="handoff",
            amount=Decimal("0"),
            rule_ids=_ids(mold, ["handoff"]),
            params=params,
            facts=facts,
        )
    line = facts.get("line")
    if not line:
        return _plan(
            status="handled",
            ticket_status="waiting_on_customer",
            action="ask",
            amount=Decimal("0"),
            rule_ids=_ids(mold, ["identity"]),
            params=params,
            facts=facts,
        )
    delivery = parse_date(facts.get("delivery_date"))
    virtual = parse_dt(facts.get("virtual_now"))
    if delivery is None or virtual is None:
        return _plan(
            status="rejected",
            ticket_status=None,
            action="ask",
            amount=Decimal("0"),
            rule_ids=_ids(mold, ["virtual_now"]),
            params=params,
            facts=facts,
            note="delivery date or virtual_now missing",
        )
    days = days_between(delivery, virtual.date())
    defective = "defect" in labels
    if line.get("final_sale") and params.get("final_sale_unless_defective", True) and not defective:
        return _plan(
            status="handled",
            ticket_status="solved",
            action="decline",
            amount=Decimal("0"),
            rule_ids=_ids(mold, ["final_sale"]),
            params=params,
            facts=facts,
        )
    amount, kinds = _amount(facts, line, params, defective)
    gift = bool(facts.get("gift")) and bool(params.get("gift_credit_only", True))
    covered = defective and within_years(delivery, virtual.date(), int(params.get("defect_years") or 1))
    window = int(params["full_refund_days"])
    inclusive = bool(params.get("window_inclusive", True))
    credit_start = int(params.get("credit_start_day") or window + 1)
    credit_end = int(params.get("credit_end_day") or window)
    if covered:
        action = "replacement"
        kinds.append("defect")
    elif within_days(days, window, inclusive):
        action = "credit" if gift else "refund"
        kinds.extend(["window", "gift"] if gift else ["window"])
    elif credit_start <= days <= credit_end:
        action = "credit" if gift else "offer"
        kinds.append("credit_window")
        if gift:
            kinds.append("gift")
        bonus = Decimal(str(params.get("credit_bonus_pct") or "0"))
        if bonus:
            amount = round_money(amount * (Decimal("100") + bonus) / Decimal("100"), str(params.get("rounding") or "half_up"))
            kinds.append("credit_bonus")
    else:
        action = "deny"
        kinds.append("closed_after")
    needs_approval = False
    if action in {"refund", "credit"}:
        limit = Decimal(str(params["approval_limit"]))
        if over_limit(amount, limit, str(params.get("approval_op") or "gt")):
            needs_approval = True
            kinds.append("approval")
    status = "deferred" if needs_approval else "handled"
    ticket_status = "solved"
    if action == "ask":
        ticket_status = "waiting_on_customer"
    elif action == "offer":
        ticket_status = "waiting_on_customer"
    elif action == "handoff":
        ticket_status = "with_person"
    elif needs_approval:
        ticket_status = None
    return _plan(
        status=status,
        ticket_status=ticket_status,
        action=action,
        amount=amount,
        rule_ids=_ids(mold, kinds),
        params=params,
        facts=facts,
        needs_approval=needs_approval,
    )


def _amount(facts: dict, line: dict, params: dict, defective: bool) -> tuple[Decimal, list[str]]:
    mode = str(params.get("rounding") or "half_up")
    price = _dec(line.get("price_paid") or "0")
    refunded = _dec(line.get("refunded") or "0")
    shipping = _dec(facts.get("shipping_fee") or "0")
    kinds: list[str] = []
    item = price
    part = _part_list(line)
    if params.get("kit_prorate") and part is not None:
        part_list, total_list = part
        if total_list > 0:
            item = round_money(price * part_list / total_list, mode)
            kinds.append("kit")
            kinds.append("rounding")
    if "missing_parts" in set(facts.get("labels") or []) and params.get("parts_deduction_pct"):
        pct = Decimal(str(params["parts_deduction_pct"]))
        item = round_money(item * (Decimal("100") - pct) / Decimal("100"), mode)
        kinds.append("parts_deduction")
    company = defective or "company_error" in set(facts.get("labels") or [])
    if company and params.get("refund_shipping_on_company_error", False):
        fee = Decimal("0")
        kinds.append("shipping")
    else:
        fee = Decimal(str(params.get("label_fee") or "0"))
        kinds.append("label_fee")
    item = item - fee
    cap_base = item + fee
    if params.get("cap_at_paid", True):
        item = min(item, cap_base - refunded)
        kinds.append("cap")
    if item < 0:
        item = Decimal("0")
    if company and params.get("refund_shipping_on_company_error", False):
        item = item + shipping
    return round_money(item, mode), kinds


def _part_list(line: dict) -> tuple[Decimal, Decimal] | None:
    parts = line.get("kit_parts") or []
    returned = line.get("returned_part")
    if not returned or not parts:
        return None
    match = None
    total = Decimal("0")
    for part in parts:
        list_price = _dec(part.get("list_price") or "0")
        total += list_price
        if str(part.get("name") or "").lower() == str(returned).lower():
            match = list_price
    if match is None:
        return None
    return match, total


def _handoff(facts: dict, labels: set[str], params: dict) -> bool:
    if facts.get("open_dispute"):
        return True
    named = set(params.get("handoff_on") or [])
    if "injury" in named and "injury" in labels:
        return True
    if "legal" in named and "legal" in labels:
        return True
    if "dispute" in named and facts.get("open_dispute"):
        return True
    more = params.get("handoff_returns_more_than")
    if more is not None and int(facts.get("recent_returns") or 0) > int(more):
        return True
    return False


def _ids(mold: dict, kinds: list[str]) -> list[str]:
    found = []
    wanted = set(kinds)
    for rule in mold.get("rules") or []:
        if rule.get("kind") in wanted and rule.get("id") not in found:
            found.append(rule["id"])
    if not found:
        found = [f"R-{kind}" for kind in kinds]
    return found


def _plan(
    *,
    status: str,
    ticket_status: str | None,
    action: str,
    amount: Decimal,
    rule_ids: list[str],
    params: dict,
    facts: dict,
    needs_approval: bool = False,
    note: str | None = None,
) -> dict:
    signoff = str(params.get("reply_signoff") or "").strip()
    clauses = ", ".join(rule_ids)
    if action == "skip":
        sentence = "This delivery will be skipped."
    elif action == "pause":
        sentence = "The subscription will be paused."
    elif action == "cancel":
        sentence = "The subscription will be cancelled."
    elif action == "swap":
        sentence = "The meal will be swapped."
    elif action == "address":
        sentence = "The delivery address will be updated."
    elif action == "packing":
        sentence = f"We will credit {amount} for the packing issue." if amount else "The kitchen has the packing report."
    elif action == "ask":
        sentence = "Please send the order number or the email on the order. No other action was taken."
    elif action == "handoff":
        sentence = "This needs a person. No refund was decided."
    elif action == "decline":
        sentence = "This item cannot be returned."
    elif action == "deny":
        sentence = "This return is outside the allowed window."
    elif action == "offer":
        sentence = f"We can offer store credit of {amount} or an exchange. A refund is not available."
    elif action == "replacement":
        sentence = f"We will send a replacement. If that is declined or out of stock, the refund is {amount}."
    elif needs_approval:
        sentence = f"This {action} of {amount} is waiting for approval."
    else:
        sentence = f"We will {action} {amount}."
    if clauses:
        sentence = f"{sentence} Rules: {clauses}."
    if signoff:
        sentence = f"{sentence}\n{signoff}"
    line = facts.get("line") or {}
    week = facts.get("week") or next_open_week(facts, params)
    until = facts.get("until_week") or _until_week(week, params)
    meal = facts.get("meal") or _requested_meal(str(facts.get("text") or ""))
    return {
        "status": status,
        "ticket_status": ticket_status,
        "action": action,
        "amount": f"{amount:.2f}",
        "rule_ids": rule_ids,
        "reply": sentence,
        "note": note,
        "needs_approval": needs_approval,
        "channel": params.get("approval_channel") or "",
        "line_id": line.get("line_id"),
        "order_id": facts.get("order_id"),
        "subscription_id": facts.get("subscription_id"),
        "address": facts.get("address"),
        "week": week,
        "until_week": until,
        "meal": meal,
        "summary": sentence,
        "free_label": action == "replacement",
        "approval_limit": str(params.get("approval_limit") or ""),
        "approval_op": str(params.get("approval_op") or "gt"),
    }


def _complaint_intent(facts: dict, labels: set[str], params: dict, mold: dict) -> dict | None:
    if "missing_parts" in labels and params.get("parts_deduction_pct"):
        return None
    if not ({"missing", "spoiled"} & labels):
        return None
    amount = _dec((facts.get("line") or {}).get("price_paid") or "0")
    text = str(facts.get("text") or "").lower()
    photo = bool(re.search(r"\b(photo|picture|image|attached)\b", text))
    if "spoiled" in labels and params.get("spoiled_photo_to_card") and photo:
        action = "refund"
        kinds = ["credits", "window"]
    elif "spoiled" in labels:
        action = "credit"
        kinds = ["credits"]
    elif params.get("missing_is_refund"):
        action = "refund"
        kinds = ["credits"]
    else:
        action = "credit"
        kinds = ["credits"]
    needs_approval = False
    if action in {"refund", "credit"} and params.get("approval_limit") not in (None, ""):
        if over_limit(amount, Decimal(str(params["approval_limit"])), str(params.get("approval_op") or "gt")):
            needs_approval = True
            kinds.append("approval")
    return _plan(
        status="deferred" if needs_approval else "handled",
        ticket_status=None if needs_approval else "solved",
        action=action,
        amount=amount,
        rule_ids=_ids(mold, kinds),
        params=params,
        facts=facts,
        needs_approval=needs_approval,
    )


def next_open_week(facts: dict, params: dict) -> str | None:
    now = parse_dt(facts.get("virtual_now"))
    cutoffs = params.get("packing_cutoffs") or {}
    if now is None:
        return None
    if not isinstance(cutoffs, dict) or not cutoffs:
        return now.date().isoformat()
    pack_keys = [key for key in ("tue", "thu", "sat") if cutoffs.get(key)]
    if not pack_keys:
        pack_keys = list(cutoffs)
    weekday = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    for delta in range(0, 21):
        day = now.date() + timedelta(days=delta)
        for key in pack_keys:
            if day.weekday() != weekday.get(str(key)[:3], -1):
                continue
            spec = str(cutoffs.get(key) or "")
            cutoff_at = _cutoff_at(day, spec, now.tzinfo)
            if cutoff_at is None or now < cutoff_at:
                return day.isoformat()
            if params.get("cutoff_next_week", True):
                later = day + timedelta(days=7)
                return later.isoformat()
    return now.date().isoformat()


def _cutoff_at(pack_day: date, spec: str, tzinfo) -> datetime | None:
    parts = spec.lower().replace(":", " ").split()
    names = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    if len(parts) < 2 or parts[0][:3] not in names:
        return None
    wd = names[parts[0][:3]]
    try:
        hour = int(parts[1])
        minute = int(parts[2]) if len(parts) > 2 else 0
    except ValueError:
        return None
    delta = (pack_day.weekday() - wd) % 7
    cut_date = pack_day if delta == 0 else pack_day - timedelta(days=delta)
    return datetime(cut_date.year, cut_date.month, cut_date.day, hour, minute, tzinfo=tzinfo or timezone.utc)


def _until_week(week: str | None, params: dict) -> str | None:
    if not week:
        return None
    parsed = parse_date(week)
    if parsed is None:
        return week
    weeks = int(params.get("pause_max_weeks") or 2)
    return (parsed + timedelta(weeks=weeks)).isoformat()


def _requested_meal(text: str) -> str | None:
    match = re.search(r"\b(?:swap|change)\s+(?:to|for|in)?\s*([A-Za-z][\w\s-]{2,40})", text or "", re.I)
    if match:
        return match.group(1).strip()
    return None


def _operational_intent(facts: dict, mold: dict) -> str | None:
    roles = {item.get("role") for item in (mold.get("tools") or []) if isinstance(item, dict)}
    labels = set(facts.get("labels") or [])
    text = str(facts.get("text") or "").lower()
    checks = (
        ("skip", "skip", (r"\bskip (this|my|next|the)\b", r"\bskip\b.{0,20}\b(box|delivery|week)\b")),
        ("pause", "pause", (r"\bpause\b", r"\bhold my (subscription|plan|order)\b")),
        ("cancel", "cancel", (r"\bcancel (my )?(subscription|plan|account)\b",)),
        ("swap", "swap", (r"\bswap\b", r"\bchange meal\b", r"\bdifferent meal\b")),
        ("address", "update_address", (r"\b(change|update|new) address\b", r"\bdelivery address\b")),
        (
            "packing",
            "packing_report",
            (r"\bpacking report\b", r"\bfile (the )?packing\b"),
        ),
    )
    for action, role, patterns in checks:
        if role not in roles:
            continue
        if action in labels or any(re.search(pattern, text) for pattern in patterns):
            return action
    return None


def _dec(value: object) -> Decimal:
    return Decimal(str(value if value is not None else "0"))


def _month_day_in(day: date, start: str, end: str) -> bool:
    sm, sd = (int(part) for part in str(start).split("-"))
    em, ed = (int(part) for part in str(end).split("-"))
    value = day.month * 100 + day.day
    return (sm * 100 + sd) <= value <= (em * 100 + ed)
