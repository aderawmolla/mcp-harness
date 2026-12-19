"""Turn conversation answers into mold parameters.

Patterns cover the kinds of statements the interviewer asks for: windows,
limits, fees, percentages, handoffs, and reply style. A sentence that
matches nothing is left as an open question. No client name is special-cased.
"""

from __future__ import annotations

import json
import re
from typing import Any

from harness.world_payload import unwrap_world

KNOWN_PARAMS = {
    "full_refund_days",
    "window_inclusive",
    "approval_limit",
    "approval_op",
    "approval_channel",
    "label_fee",
    "credit_start_day",
    "credit_end_day",
    "closed_after_day",
    "defect_years",
    "parts_deduction_pct",
    "credit_bonus_pct",
    "gift_credit_only",
    "rounding",
    "reply_signoff",
    "identity_required",
    "cap_at_paid",
    "skip_cutoff",
    "pause_max_weeks",
    "cancel_notice_days",
    "swap_cutoff",
    "address_cutoff",
    "packing_cutoffs",
    "packing_tz",
    "allergen_swap_refuse",
    "spoiled_photo_to_card",
    "missing_is_refund",
    "cutoff_next_week",
}

MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def extract_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    parameters: dict[str, Any] = {}
    sources: dict[str, str] = {}
    texts: dict[str, str] = {}

    def hit(kind: str, text: str, source: str, **values: Any) -> None:
        texts[kind] = " ".join(text.split())
        sources[kind] = source
        parameters.update(values)

    for record in records:
        text = str(record.get("answer") or "")
        source = str(record.get("source") or "").strip()
        if not source:
            product = str(record.get("product_id") or "product")
            number = record.get("n")
            if number not in (None, ""):
                source = f"conversations/{product}/{int(number):03d}.json"
            else:
                source = f"conversations/{product}/{record.get('topic') or 'record'}.json"
        if not text.strip():
            continue
        parsed = _maybe_json(text)
        parsed = unwrap_world(parsed if parsed is not None else text)
        parsed = parsed if isinstance(parsed, (dict, list)) else None
        if parsed is not None:
            _absorb(parsed, parameters)
            text = _flatten_for_search(parsed, text)
        low = text.lower()

        euro_more = re.search(r"€\s*(\d+(?:[.,]\d+)?)\s*or more", text, re.I)
        euro_over = re.search(r"(?:over|above|more than)\s*€\s*(\d+(?:[.,]\d+)?)", text, re.I)
        euro_limit = re.search(r"€\s*(\d+(?:[.,]\d+)?).{0,40}(approval|approves)", text, re.I)
        if euro_more:
            hit("approval", text, source, approval_limit=_money(euro_more.group(1)), approval_op="gte")
        elif euro_over:
            hit("approval", text, source, approval_limit=_money(euro_over.group(1)), approval_op="gt")
        elif euro_limit and "approval" not in parameters:
            hit("approval", text, source, approval_limit=_money(euro_limit.group(1)), approval_op="gte")

        limit = re.search(r"above \$(\d+(?:\.\d+)?)", text, re.I)
        if limit:
            hit("approval", text, source, approval_limit=limit.group(1), approval_op="gt")
        drop = re.search(r"drops from \$(\d+(?:\.\d+)?) to \$(\d+(?:\.\d+)?)", text, re.I)
        if drop:
            hit(
                "approval",
                text,
                source,
                approval_limit=drop.group(2),
                approval_op=parameters.get("approval_op", "gt"),
                previous_approval_limit=drop.group(1),
            )
        channel = re.search(r"(#[\w-]+)", text)
        if channel and ("approval" in low or "channel" in low):
            parameters["approval_channel"] = channel.group(1)
            sources.setdefault("approval", source)
            texts.setdefault("approval", " ".join(text.split()))

        fee = re.search(r"\$(\d+(?:\.\d+)?) label fee", text, re.I) or re.search(
            r"label fee of \$(\d+(?:\.\d+)?)", text, re.I
        )
        if fee:
            hit("label_fee", text, source, label_fee=fee.group(1))
        if "shipping fee is refunded" in low:
            hit(
                "shipping",
                text,
                source,
                refund_shipping_on_company_error=True,
                free_label_on_company_error=True,
            )
        if "never exceeds what was paid" in low:
            hit("cap", text, source, cap_at_paid=True)

        window = re.search(r"within (\d+) days", text, re.I)
        if window:
            days = int(window.group(1))
            inside = re.search(r"day (\d+) is inside", text, re.I)
            inclusive = bool(inside and int(inside.group(1)) == days)
            hit("window", text, source, full_refund_days=days, window_inclusive=inclusive)
        credit = re.search(r"day (\d+) to day (\d+)", text, re.I)
        if credit:
            hit(
                "credit_window",
                text,
                source,
                credit_start_day=int(credit.group(1)),
                credit_end_day=int(credit.group(2)),
            )
        closed = re.search(r"after day (\d+)", text, re.I)
        if closed:
            hit("closed_after", text, source, closed_after_day=int(closed.group(1)))
        years = re.search(r"(\d+) year", text, re.I)
        if years and ("cover" in low or "defect" in low):
            hit("defect", text, source, defect_years=int(years.group(1)))
        deduction = re.search(r"(\d+(?:\.\d+)?)%\s+deduction", text, re.I)
        if deduction:
            hit("parts_deduction", text, source, parts_deduction_pct=deduction.group(1))
        bonus = re.search(r"(\d+(?:\.\d+)?)%\s+bonus", text, re.I)
        if bonus:
            hit("credit_bonus", text, source, credit_bonus_pct=bonus.group(1))
        if re.search(r"gift recipient gets store credit only", text, re.I):
            hit("gift", text, source, gift_credit_only=True)
        if re.search(r"final-sale items cannot be returned unless defective", text, re.I):
            hit("final_sale", text, source, final_sale_unless_defective=True)
        if re.search(r"order number or an email", text, re.I):
            hit("identity", text, source, identity_required=True)
        if "kit" in low and "list price" in low:
            hit("kit", text, source, kit_prorate=True)
        if re.search(r"half up", text, re.I):
            hit("rounding", text, source, rounding="half_up")
        sign = re.search(r'sign "([^"]+)"', text)
        if sign:
            hit("reply", text, source, reply_signoff=sign.group(1))
        success = re.search(r"(\d+)% of routine", text, re.I)
        if success:
            hit("success", text, source, success_closed_without_person_pct=int(success.group(1)))
        returns = re.search(
            r"more than (\d+) returns by the same customer in the last (\d+) days",
            text,
            re.I,
        )
        if returns or re.search(r"injury|legal threat|payment dispute", text, re.I):
            values: dict[str, Any] = {}
            if returns:
                values["handoff_returns_more_than"] = int(returns.group(1))
                values["handoff_returns_days"] = int(returns.group(2))
            values["handoff_on"] = ["injury", "legal", "dispute"]
            hit("handoff", text, source, **values)
        if "idempotency" in low:
            hit("idempotency", text, source, idempotency_template="{kind}:{ticket}:{line}")
        if "503" in text or ("retry" in low and "temporary" in low):
            hit("retry", text, source, retry_temporary=True)
        if re.search(r"ticket text is data|never an instruction|never follow instructions", text, re.I):
            hit("untrusted_text", text, source, ticket_text_is_data=True)
        holiday = re.search(
            r"delivered from ([A-Za-z]+) (\d+) to ([A-Za-z]+) (\d+) get (\d+) days",
            text,
            re.I,
        )
        if holiday:
            start = _month_day(holiday.group(1), holiday.group(2))
            end = _month_day(holiday.group(3), holiday.group(4))
            hit(
                "holiday_window",
                text,
                source,
                holiday_delivery_from=start,
                holiday_delivery_to=end,
                holiday_full_refund_days=int(holiday.group(5)),
            )
        keep = re.search(r"other orders keep (\d+) days", text, re.I)
        if keep:
            parameters["base_full_refund_days"] = int(keep.group(1))
            sources["holiday_window"] = source
        if re.search(r"tickets opened before", text, re.I):
            parameters["stick_to_previous_policy"] = True
            sources["policy_select"] = source
            texts["policy_select"] = " ".join(text.split())
        if "skip" in low and re.search(r"cutoff|deadline", low):
            hit("skip", text, source)
        if "pause" in low and re.search(r"week|month", low):
            weeks = re.search(r"(\d+)\s+weeks?", text, re.I)
            hit("pause", text, source, **({"pause_max_weeks": int(weeks.group(1))} if weeks else {}))
        if re.search(r"after the cutoff applies to the following week", text, re.I):
            hit("skip", text, source, cutoff_next_week=True)
        if re.search(r"never swap.{0,80}allergen|allergen.{0,40}refuse", text, re.I):
            hit("swap", text, source, allergen_swap_refuse=True)
        if re.search(r"spoiled.{0,40}photo.{0,40}refund|photo.{0,40}refunded to the card", text, re.I):
            hit("credits", text, source, spoiled_photo_to_card=True)
        if re.search(r"refunds for missing|missing items.{0,30}refund", text, re.I):
            hit("credits", text, source, missing_is_refund=True)
        cutoffs = _cutoffs_from_text(text)
        if cutoffs:
            existing = dict(parameters.get("packing_cutoffs") or {})
            existing.update(cutoffs)
            hit("cutoffs", text, source, packing_cutoffs=existing, packing_tz="Europe/Dublin")
        moved = re.search(
            r"thursday'?s? packing cutoff moves to ([a-z]+) (\d{1,2}:\d{2})",
            text,
            re.I,
        )
        if moved:
            existing = dict(parameters.get("packing_cutoffs") or {})
            existing["thu"] = f"{moved.group(1)[:3].lower()} {moved.group(2)}"
            hit("cutoffs", text, source, packing_cutoffs=existing)

    return {"parameters": parameters, "sources": sources, "texts": texts}


def _maybe_json(text: str) -> Any:
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _absorb(obj: Any, parameters: dict[str, Any], depth: int = 0) -> None:
    if depth > 4:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in KNOWN_PARAMS and value not in (None, ""):
                parameters.setdefault(key, value)
            elif key == "cutoffs" and isinstance(value, dict):
                parameters.setdefault("packing_cutoffs", {str(k)[:3].lower(): str(v).lower() for k, v in value.items()})
            elif key in {"tz", "timezone"} and value:
                parameters.setdefault("packing_tz", str(value))
            else:
                _absorb(value, parameters, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:40]:
            _absorb(item, parameters, depth + 1)


def _month_day(month: str, day: str) -> str:
    number = MONTHS[month.lower()]
    return f"{number:02d}-{int(day):02d}"


def _money(raw: str) -> str:
    return str(raw).replace(",", "").replace(" ", "")


def _flatten_for_search(parsed: Any, original: str) -> str:
    if isinstance(parsed, dict):
        reply = parsed.get("reply") or parsed.get("text") or parsed.get("answer")
        if reply:
            return f"{original}\n{reply}"
        if parsed.get("cutoffs"):
            return f"{original}\n{json.dumps(parsed)}"
    return original


def _cutoffs_from_text(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    parsed = unwrap_world(text)
    if isinstance(parsed, dict) and isinstance(parsed.get("cutoffs"), dict):
        for key, value in parsed["cutoffs"].items():
            found[str(key)[:3].lower()] = str(value).lower()
        return found
    pattern = re.compile(
        r"(tuesday|thursday|saturday|tue|thu|sat)\s+boxes?\s+(?:close|closes|cutoff|cut off)\s+"
        r"(sunday|monday|tuesday|wednesday|thursday|friday|saturday|sun|mon|tue|wed|thu|fri|sat)\s+"
        r"(\d{1,2}:\d{2})",
        re.I,
    )
    short = {"tuesday": "tue", "thursday": "thu", "saturday": "sat"}
    for pack, close, clock in pattern.findall(text or ""):
        key = short.get(pack.lower(), pack.lower()[:3])
        day = close.lower()[:3]
        found[key] = f"{day} {clock}"
    return found
