"""Parse a Streamable HTTP MCP body. JSON and SSE are both accepted."""

from __future__ import annotations

import json
from typing import Any


def parse_mcp_body(content: bytes, content_type: str = "", request_id: Any = 1) -> dict[str, Any]:
    text = content.decode("utf-8")
    kind = (content_type or "").lower()
    stripped = text.lstrip()
    if "text/event-stream" in kind or stripped.startswith("event:") or stripped.startswith("data:"):
        messages = _sse_messages(text)
        for message in messages:
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
        if messages and isinstance(messages[-1], dict):
            return messages[-1]
        raise ValueError("empty event stream")
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        return {"result": parsed}
    return parsed


def _sse_messages(text: str) -> list[Any]:
    messages: list[Any] = []
    data_lines: list[str] = []

    def flush() -> None:
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if payload:
            messages.append(json.loads(payload))

    for line in text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line == "":
            flush()
    flush()
    return messages
