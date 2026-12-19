"""Sim Hours tools wrap the real result in {ok, data, error}."""

from __future__ import annotations

import json
from typing import Any


def unwrap_world(obj: Any) -> Any:
    """Return the inner payload from a Sim Hours envelope, or obj unchanged."""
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
    data = obj
    if obj.get("ok") is True and "data" in obj:
        data = obj["data"]
    if not isinstance(data, dict):
        return data
    response = data.get("response")
    if response is not None and data.get("tool") and data.get("status") in {"ok", "success", True, None}:
        return response
    if response is not None and set(data) <= {"status", "replayed", "response", "tool"}:
        return response
    return data


def reply_text(obj: Any) -> str:
    inner = unwrap_world(obj)
    if isinstance(inner, str):
        return inner
    if isinstance(inner, dict):
        for key in ("reply", "answer", "text", "message", "instruction_md", "brief"):
            if inner.get(key):
                return str(inner[key])
        return json.dumps(inner)
    return json.dumps(inner)
