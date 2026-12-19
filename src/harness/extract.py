"""Turn conversation answers into mold parameters.

Patterns cover the kinds of statements the interviewer asks for: windows,
limits, fees, percentages, handoffs, and reply style. A sentence that
matches nothing is left as an open question. No client name is special-cased.
"""

from __future__ import annotations

import json
import re
from typing import Any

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
        source = str(record.get("source") or "")
        if not text.strip():
            continue
        parsed = _maybe_json(text)
        if parsed is not None:
            _absorb(parsed, parameters)
        low = text.lower()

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
            else:
                _absorb(value, parameters, depth + 1)
    elif isinstance(obj, list):
        for item in obj[:40]:
            _absorb(item, parameters, depth + 1)


def _month_day(month: str, day: str) -> str:
    number = MONTHS[month.lower()]
    return f"{number:02d}-{int(day):02d}"
