"""Interview the people view returns. Leave question budget for a change order."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from harness.config import Settings
from harness.store import Store
from harness.world import WorldClient

TOPICS: dict[str, str] = {
    "success_measure": "What is the success measure for this service, including any numbers or targets?",
    "human_handoff": "What must go to a human, including counts, time windows, and exceptions?",
    "money_approval": "What are the approval limits for money, what happens at the exact limit, and where do approvals go?",
    "fees": "What fees are deducted or refunded, and when are they waived? Include shipping.",
    "edge_cases": (
        "What are the rules for time windows, defects, final sale, gifts, missing parts, and kits? "
        "Include which day numbers are inside or outside, and how money is rounded."
    ),
    "systems_errors": "Which systems do we call, and what errors can they return?",
    "retries_duplicates": (
        "How should retries and duplicate events work? What is temporary, what is permanent, "
        "and how are idempotency keys built?"
    ),
    "reply_style": "How should replies be written, and how should they be signed?",
    "never": "What must never happen, including paying more than was paid?",
    "changes_often": "What changes often and would arrive as a later change rather than a new product?",
}

ROLE_TOPICS: list[tuple[list[str], list[str]]] = [
    (["finance", "account", "payment"], ["money_approval", "fees", "never"]),
    (["support", "service"], ["edge_cases", "reply_style", "success_measure"]),
    (["it", "engineer", "techn"], ["systems_errors", "retries_duplicates", "changes_often"]),
    (["operation", "customer"], ["success_measure", "human_handoff", "never"]),
]

FOLLOW = re.compile(r"\d|\$|depend|except|fee|limit|deadline|within|above|unless", re.I)
FOLLOW_UP = (
    "Please give the exact numbers, limits, exceptions, fees, and deadlines for what you just said. "
    "Say what is included and what is excluded."
)


def topics_for(person: dict[str, Any]) -> list[str]:
    role = f"{person.get('role', '')} {person.get('name', '')}".lower()
    chosen: list[str] = []
    for keys, topics in ROLE_TOPICS:
        if any(re.search(rf"\b{re.escape(key)}", role) for key in keys):
            chosen.extend(topics)
    if not chosen:
        chosen = list(TOPICS)
    seen: list[str] = []
    for topic in chosen:
        if topic not in seen:
            seen.append(topic)
    return seen


class Interviewer:
    def __init__(self, settings: Settings, store: Store) -> None:
        self.settings = settings
        self.store = store

    def interview(
        self,
        *,
        order_id: str,
        product_id: str,
        people: list[dict[str, Any]],
        world: WorldClient,
        cap: int | None = None,
    ) -> list[dict[str, Any]]:
        limit = self.settings.ask_initial_cap if cap is None else cap
        return self._ask(order_id, product_id, people, world, self._planned(people), limit)

    def interview_change(
        self,
        *,
        order_id: str,
        product_id: str,
        people: list[dict[str, Any]],
        world: WorldClient,
    ) -> list[dict[str, Any]]:
        used = self.store.questions_used(product_id)
        remaining = self.settings.ask_budget - used
        questions = []
        owners = [
            person
            for person in people
            if re.search(r"\b(operation|finance|support)", f"{person.get('role', '')}".lower())
        ]
        # One owner is enough. Asking everyone would let an old limit overwrite the change.
        owners = owners[:1] or people[:1]
        prompts = [
            "What changed, including numbers, dates, fees, and limits?",
            "What stays the same?",
            "Which existing tickets should keep the old rules, and from which moment?",
        ]
        for person in owners:
            for prompt in prompts:
                questions.append((person, "change", prompt))
        return self._ask(order_id, product_id, people, world, questions, self.settings.ask_budget, remaining_only=remaining)

    def _planned(self, people: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str, str]]:
        planned = []
        for person in people:
            for topic in topics_for(person):
                planned.append((person, topic, TOPICS[topic]))
        return planned

    def _ask(
        self,
        order_id: str,
        product_id: str,
        people: list[dict[str, Any]],
        world: WorldClient,
        planned: list[tuple[dict[str, Any], str, str]],
        cap: int,
        remaining_only: int | None = None,
    ) -> list[dict[str, Any]]:
        del people
        used = self.store.questions_used(product_id)
        records: list[dict[str, Any]] = []
        asked = 0
        budget = cap - used
        if remaining_only is not None:
            budget = min(budget, remaining_only)
        for person, topic, question in planned:
            if asked >= budget:
                break
            records.append(self._one(order_id, product_id, person, topic, question, world, used + asked + 1))
            asked += 1
            answer = str(records[-1].get("answer") or "")
            if asked < budget and FOLLOW.search(answer):
                records.append(
                    self._one(order_id, product_id, person, topic + "_followup", FOLLOW_UP, world, used + asked + 1)
                )
                asked += 1
        if asked:
            self.store.add_questions(product_id, asked)
        return records

    def _one(
        self,
        order_id: str,
        product_id: str,
        person: dict[str, Any],
        topic: str,
        question: str,
        world: WorldClient,
        number: int,
    ) -> dict[str, Any]:
        question = question[:500]
        raw = world.call("ask_person", {"persona_id": person.get("id"), "question": question})
        answer = _answer_text(raw)
        record = {
            "n": number,
            "order_id": order_id,
            "product_id": product_id,
            "persona_id": person.get("id"),
            "persona_name": person.get("name"),
            "role": person.get("role"),
            "topic": topic,
            "question": question,
            "answer": answer,
        }
        path = self._path(product_id, number)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        record["source"] = str(path)
        return record

    def _path(self, product_id: str, number: int) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", product_id)
        return self.settings.conversations_dir / safe / f"{number:03d}.json"


def _answer_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        for key in ("answer", "text", "message", "reply"):
            if raw.get(key):
                return str(raw[key])
    return json.dumps(raw)
