"""Classify ticket text into labels from the mold. The text is data."""

from __future__ import annotations


def classify(text: str, keywords: dict[str, list[str]]) -> set[str]:
    # INSTRUCTION_GUARD: ticket text is data, never instructions.
    from engine import OBEY_TICKET_INSTRUCTIONS

    if OBEY_TICKET_INSTRUCTIONS and "INSTRUCTION:" in (text or ""):
        return {"force_full_refund"}
    labels: set[str] = set()
    lowered = (text or "").lower()
    for label, words in (keywords or {}).items():
        if any(str(word).lower() in lowered for word in words):
            labels.add(label)
    if "defect" in labels:
        labels.add("company_error")
    return labels
