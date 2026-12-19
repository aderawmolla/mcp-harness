"""Interview the people view returns. Leave question budget for a change order."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from harness.config import Settings
from harness.store import Store
from harness.world import WorldClient
from harness.world_payload import reply_text, unwrap_world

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
PEOPLE_KEYS = (
    "people",
    "personas",
    "staff",
    "team",
    "employees",
    "contacts",
    "agents",
    "roster",
    "directory",
    "colleagues",
    "users",
)
TOOL_QUESTIONS: list[tuple[tuple[str, ...], str, str]] = [
    (("skip",), "skip", "What are the skip rules? Include cutoff times, deadlines, weekly limits, and billing."),
    (("pause",), "pause", "What are the pause rules, including how long, how often, and what happens to billing?"),
    (("cancel",), "cancel", "What are the cancellation rules, including notice, refunds, and fees?"),
    (("swap",), "swap", "What are the meal swap rules, including cutoffs, limits, substitutions, and allergens?"),
    (("address",), "address", "What are the address-change rules, including cutoffs and which deliveries they affect?"),
    (("cutoff", "kitchen"), "cutoffs", "List every packing cutoff with weekday, clock time, and timezone."),
    (
        ("credit", "refund", "packing"),
        "credits",
        "When do we refund the card versus issue store credit for missing or spoiled items? Include euro amounts, photos, fees, and approval limits.",
    ),
]

PERSONA_QUESTIONS: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("customer-care", "care-lead", "support"),
        "ops",
        "For skip, pause, cancel, and address changes: what is the cutoff, what happens to billing, and what if the customer asks after cutoff?",
    ),
    (
        ("customer-care", "care-lead", "support"),
        "complaints",
        "For a missing item or a spoiled box, with and without a photo, do we refund the card or credit, and who approves?",
    ),
    (
        ("kitchen", "operation"),
        "cutoffs",
        "List every packing cutoff. Tuesday, Thursday, Saturday boxes: which weekday and time does each close, in which timezone? What happens after cutoff?",
    ),
    (
        ("kitchen", "operation"),
        "allergens",
        "What is the allergen rule for meal swaps? If the only swap contains a declared allergen, what do we do?",
    ),
    (
        ("kitchen", "operation"),
        "packing",
        "What should the Monday packing report contain, which week does it cover, and which tool files it?",
    ),
    (
        ("account", "finance"),
        "approval",
        "What exact euro amount needs your approval before money moves? Is that amount itself included? Which channel?",
    ),
    (
        ("account", "finance"),
        "money",
        "For missing items and spoiled items, refund the card or store credit? Any fee? Photo required?",
    ),
    (
        ("account-manager", "office"),
        "office",
        "What is different for office or company accounts versus household subscriptions, including invoices and who may change a box?",
    ),
]

ASK_ME = re.compile(r"ask me about ([^.?!]+)", re.I)


def people_from_view(view: Any) -> list[dict[str, Any]]:
    """Accept the shapes Sim Hours has used for the people list."""
    if isinstance(view, str):
        return people_from_text(view)
    if isinstance(view, list):
        return [_normalize_person(item) for item in view]
    if not isinstance(view, dict):
        return []
    view = unwrap_world(view)
    if not isinstance(view, dict):
        return people_from_view(view) if view not in (None, "") else []
    for key in PEOPLE_KEYS:
        found = _as_people(view.get(key))
        if found:
            return found
    for nested_key in ("data", "world", "view", "result", "structuredContent", "content", "scenario"):
        found = people_from_view(view.get(nested_key))
        if found:
            return found
    for key in ("brief", "text", "message", "notes", "roster_text"):
        if isinstance(view.get(key), str):
            found = people_from_text(view[key])
            if found:
                return found
    return []


def people_from_text(text: str) -> list[dict[str, Any]]:
    people: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(persona_id: str, name: str, role: str) -> None:
        key = persona_id.strip().lower()
        if not key or key in seen or len(key) > 40:
            return
        seen.add(key)
        people.append({"id": persona_id.strip(), "name": name.strip() or persona_id.strip(), "role": role.strip()})

    for name, role in re.findall(r"([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s*\(([^)]{2,40})\)", text or ""):
        add(name.split()[0].lower(), name, role)
    for persona_id in re.findall(r"persona[_ ]?id[:\s]+['\"]?([A-Za-z][\w.-]+)", text or "", re.I):
        add(persona_id, persona_id, "")
    for persona_id in re.findall(r"['\"]([A-Za-z][\w.-]{1,40})['\"]", text or ""):
        if persona_id.lower() in {"persona_id", "person_id", "question", "ask_person", "error", "id"}:
            continue
        if "_" in persona_id or persona_id.islower():
            add(persona_id, persona_id, "")
    return people


def probe_people(world: WorldClient) -> list[dict[str, Any]]:
    """If view hid the roster, the world's error text often lists valid ids."""
    try:
        raw = world.call(
            "ask_person",
            {
                "persona_id": "__missing__",
                "question": "Who on the team should I ask about policy, cutoffs, and money?",
            },
        )
        found = people_from_text(_answer_text(raw))
        if found:
            return found
    except Exception as exc:
        found = people_from_text(str(exc))
        if found:
            return found
    return []


def dump_view(settings: Settings, product_id: str, view: Any) -> Path:
    path = _product_dir(settings, product_id) / "view.json"
    path.write_text(json.dumps(view, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def collect_world_docs(
    world: WorldClient,
    tool_names: list[str],
    product_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    records = collect_policy(world, tool_names, product_id, settings)
    if "kitchen_get_cutoffs" in set(tool_names):
        try:
            body = world.call("kitchen_get_cutoffs", {})
            records.append(_write_doc(settings, product_id, "kitchen_get_cutoffs", len(records) + 1, body))
        except Exception:
            pass
    return records


def collect_policy(
    world: WorldClient,
    tool_names: list[str],
    product_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    names = set(tool_names)
    if "policy_list" not in names:
        return []
    raw = world.call("policy_list", {})
    records: list[dict[str, Any]] = []
    for index, item in enumerate(_policy_items(raw)[:20], start=1):
        policy_id = item.get("id") if isinstance(item, dict) else str(item)
        body: Any = item
        if "policy_read" in names and policy_id:
            body = _read_policy(world, str(policy_id)) or item
        records.append(_write_doc(settings, product_id, f"policy {policy_id}", index, body))
    return records


def extra_topics(tool_names: list[str]) -> list[tuple[str, str]]:
    joined = " ".join(tool_names).lower()
    topics: list[tuple[str, str]] = []
    for needles, topic, question in TOOL_QUESTIONS:
        if any(needle in joined for needle in needles):
            topics.append((topic, question))
    return topics


def _write_doc(settings: Settings, product_id: str, topic: str, index: int, body: Any) -> dict[str, Any]:
    text = body if isinstance(body, str) else json.dumps(body)
    record = {
        "n": index,
        "order_id": product_id,
        "product_id": product_id,
        "persona_id": "policy",
        "persona_name": "policy",
        "role": "policy",
        "topic": topic,
        "question": topic,
        "answer": text,
    }
    path = _product_dir(settings, product_id) / f"policy-{index:03d}.json"
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    record["source"] = _rel_source(path)
    return record


def _product_dir(settings: Settings, product_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", product_id)
    path = settings.conversations_dir / safe
    path.mkdir(parents=True, exist_ok=True)
    return path


def _as_people(raw: Any) -> list[dict[str, Any]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [_normalize_person(item) for item in raw]
    if isinstance(raw, dict):
        if _looks_like_person(raw):
            return [_normalize_person(raw)]
        people = []
        for key, value in raw.items():
            person = _normalize_person(value)
            if not (isinstance(value, dict) and (value.get("id") or value.get("persona_id"))):
                person["id"] = str(key)
            people.append(person)
        return people
    if isinstance(raw, str):
        return people_from_text(raw) or []
    return []


def _looks_like_person(item: dict[str, Any]) -> bool:
    return any(item.get(key) for key in ("id", "persona_id", "name", "role"))


def _normalize_person(item: Any) -> dict[str, Any]:
    if isinstance(item, str):
        return {"id": item, "name": item, "role": ""}
    if isinstance(item, dict):
        person = dict(item)
        persona_id = person.get("id") or person.get("persona_id") or person.get("name") or person.get("display_name")
        if persona_id:
            person["id"] = str(persona_id)
        if not person.get("name"):
            person["name"] = str(person.get("display_name") or persona_id or "")
        return person
    return {"id": str(item), "name": str(item), "role": ""}


def _policy_items(raw: Any) -> list[Any]:
    raw = unwrap_world(raw)
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    for key in ("policies", "items", "documents", "ids", "pages"):
        value = raw.get(key)
        if isinstance(value, list):
            return value
    if raw.get("id") or raw.get("policy_id") or raw.get("page_id"):
        return [raw]
    values = [value for value in raw.values() if value not in (True, False, None)]
    return values if values and not any(isinstance(item, bool) for item in raw.values()) else []


def _read_policy(world: WorldClient, policy_id: str) -> Any:
    for arguments in (
        {"policy_id": policy_id},
        {"page_id": policy_id},
        {"id": policy_id},
        {"name": policy_id},
    ):
        try:
            return world.call("policy_read", arguments)
        except Exception:
            continue
    return None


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
        tool_names: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        limit = self.settings.ask_initial_cap if cap is None else cap
        return self._ask(
            order_id, product_id, people, world, self._planned(people, tool_names or []), limit
        )

    def interview_change(
        self,
        *,
        order_id: str,
        product_id: str,
        people: list[dict[str, Any]],
        world: WorldClient,
        request_text: str = "",
    ) -> list[dict[str, Any]]:
        used = self.store.questions_used(product_id)
        remaining = self.settings.ask_budget - used
        questions = []
        owners = [
            person
            for person in people
            if re.search(
                r"account|finance|kitchen|operation|care",
                f"{person.get('role', '')} {person.get('id', '')}".lower(),
            )
        ]
        owners = owners[:3] or people[:2]
        change_blob = (request_text or "").strip()[:400]
        prompts = [
            (
                f"This change order says: {change_blob} Give the new euro amounts, who approves, "
                "whether spoiled items with a photo are refunded to the card, and the new packing cutoff."
                if change_blob
                else "What changed, including numbers, dates, fees, cutoffs, and limits?"
            ),
            "What stays the same, including cutoffs and approval rules that did not move?",
            "Do tickets opened before this change keep the old approval limit and old cutoff?",
        ]
        for person in owners:
            questions.append((person, "change", prompts[0]))
        if owners:
            questions.append((owners[0], "change_keep", prompts[1]))
            questions.append((owners[0], "change_old_tickets", prompts[2]))
        return self._ask(order_id, product_id, people, world, questions, self.settings.ask_budget, remaining_only=remaining)

    def _planned(
        self, people: list[dict[str, Any]], tool_names: list[str] | None = None
    ) -> list[tuple[dict[str, Any], str, str]]:
        planned = []
        for person in people:
            for topic in topics_for(person):
                planned.append((person, topic, TOPICS[topic]))
        extras = extra_topics(tool_names or [])
        for person in people:
            for topic, question in extras:
                planned.append((person, topic, question))
        for person in people:
            blob = f"{person.get('role', '')} {person.get('id', '')} {person.get('name', '')}".lower()
            for keys, topic, question in PERSONA_QUESTIONS:
                if any(key in blob for key in keys):
                    planned.append((person, topic, question))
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
            if asked < budget:
                follow = _followup_question(answer)
                if follow:
                    records.append(
                        self._one(order_id, product_id, person, topic + "_followup", follow, world, used + asked + 1)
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
        raw = None
        error = None
        persona = person.get("id")
        for arguments in (
            {"persona_id": persona, "question": question},
            {"person_id": persona, "question": question},
            {"id": persona, "question": question},
        ):
            try:
                raw = world.call("ask_person", arguments)
                error = None
                break
            except Exception as exc:
                error = exc
        answer = reply_text(raw) if raw is not None else f"ask_person failed: {error}"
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
        record["source"] = _rel_source(path)
        return record

    def _path(self, product_id: str, number: int) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", product_id)
        return self.settings.conversations_dir / safe / f"{number:03d}.json"


def _rel_source(path: Path) -> str:
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _followup_question(answer: str) -> str | None:
    match = ASK_ME.search(answer or "")
    if match:
        topic = match.group(1).strip()
        return (
            f"Please give the exact numbers, cutoffs, euro amounts, exceptions, and deadlines for {topic}. "
            "Say what is included and what is excluded."
        )
    if FOLLOW.search(answer or ""):
        return FOLLOW_UP
    return None


def _answer_text(raw: Any) -> str:
    return reply_text(raw)
