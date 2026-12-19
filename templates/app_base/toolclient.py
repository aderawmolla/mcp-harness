"""Tool calls for a generated product. Retries match the harness rule."""

from __future__ import annotations

import json
import random
import time
from typing import Any, Callable

import httpx

TEMPORARY = ("timeout", "service_unavailable", "rate_limited")
PERMANENT = ("not_found", "exceeds_paid", "forbidden", "invalid_arguments", "invalid arguments")


class ToolError(Exception):
    def __init__(self, message: str, code: str = "", temporary: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.temporary = temporary


class ToolClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout_s: float = 3.0,
        max_attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url
        self.token = token
        self.timeout_s = timeout_s
        self.max_attempts = max_attempts
        self.sleep = sleep
        self.rng = rng
        self.monotonic = monotonic
        self.session_id: str | None = None
        self._ready = False

    def call(self, name: str, arguments: dict[str, Any], *, deadline: float | None = None) -> Any:
        if not name:
            raise ToolError("tool name is empty", "invalid_arguments")
        self._ensure(deadline)
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        attempt = 0
        while True:
            attempt += 1
            timeout = self._timeout(deadline)
            try:
                message = self._post(payload, timeout)
                return _unwrap(message)
            except ToolError as exc:
                if not exc.temporary or attempt >= self.max_attempts:
                    raise
                self._backoff(attempt, deadline)

    def _ensure(self, deadline: float | None) -> None:
        if self._ready:
            return
        self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "product", "version": "0"},
                },
            },
            self._timeout(deadline),
        )
        try:
            self._post(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                self._timeout(deadline),
            )
        except ToolError:
            pass
        self._ready = True

    def _timeout(self, deadline: float | None) -> float:
        if deadline is None:
            return self.timeout_s
        remaining = deadline - self.monotonic()
        if remaining <= 0:
            raise ToolError("deadline exceeded", "timeout", temporary=True)
        return min(self.timeout_s, remaining)

    def _backoff(self, attempt: int, deadline: float | None) -> None:
        delay = min(2.0, 0.2 * (2 ** (attempt - 1))) * (0.5 + self.rng() * 0.5)
        if deadline is not None and delay >= deadline - self.monotonic():
            raise ToolError("deadline exceeded", "timeout", temporary=True)
        self.sleep(delay)

    def _post(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            response = httpx.post(self.url, json=payload, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise ToolError("timeout", "timeout", temporary=True) from exc
        except httpx.TransportError as exc:
            raise ToolError("service_unavailable", "service_unavailable", temporary=True) from exc
        if response.headers.get("mcp-session-id"):
            self.session_id = response.headers["mcp-session-id"]
        if response.status_code in {408, 429, 502, 503, 504} or response.status_code >= 500:
            raise ToolError("service_unavailable", "service_unavailable", temporary=True)
        if response.status_code >= 400:
            raise ToolError(f"http {response.status_code}", "forbidden")
        if response.status_code == 202 or not response.content:
            return {}
        try:
            message = _parse_body(response.content, response.headers.get("content-type", ""), payload.get("id"))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ToolError("invalid json", "invalid_arguments") from exc
        return message


def _unwrap(message: dict[str, Any]) -> Any:
    result = message.get("result")
    if not isinstance(result, dict):
        return result
    if result.get("isError"):
        structured = result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else {}
        code = str(structured.get("code") or "")
        text = str(structured.get("message") or "")
        for block in result.get("content") or []:
            if isinstance(block, dict) and block.get("text"):
                text = (text + " " + block["text"]).strip()
        lowered = f"{code} {text}".lower()
        temporary = any(item in lowered for item in TEMPORARY)
        if not temporary and not any(item in lowered for item in PERMANENT):
            temporary = False
        raise ToolError(text or code or "tool error", code or "invalid_arguments", temporary=temporary)
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    texts = [block.get("text", "") for block in result.get("content") or [] if isinstance(block, dict)]
    joined = "\n".join(texts).strip()
    if not joined:
        return {}
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return {"text": joined}


def _parse_body(content: bytes, content_type: str, request_id: object) -> dict:
    text = content.decode("utf-8")
    stripped = text.lstrip()
    if "text/event-stream" in (content_type or "").lower() or stripped.startswith("event:") or stripped.startswith("data:"):
        messages = []
        data_lines: list[str] = []
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line == "" and data_lines:
                messages.append(json.loads("\n".join(data_lines)))
                data_lines = []
        for message in messages:
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
        if messages and isinstance(messages[-1], dict):
            return messages[-1]
        raise ValueError("empty event stream")
    parsed = json.loads(text)
    return parsed if isinstance(parsed, dict) else {"result": parsed}
