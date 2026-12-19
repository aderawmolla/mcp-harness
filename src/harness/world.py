"""MCP client for the world. Retries only temporary errors, inside a deadline."""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from typing import Any, Callable

import httpx

from harness.mcp_body import parse_mcp_body
from harness.world_payload import unwrap_world

log = logging.getLogger(__name__)

TEMPORARY = {"timeout", "service_unavailable", "rate_limited"}
PERMANENT = {"not_found", "exceeds_paid", "forbidden", "invalid_arguments", "invalid arguments"}


class WorldError(Exception):
    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class TemporaryError(WorldError):
    pass


class PermanentError(WorldError):
    pass


class DeadlineError(WorldError):
    pass


class WorldClient:
    """Streamable HTTP MCP client in JSON response mode.

    `deadline` is a monotonic timestamp. Each attempt uses at most 3 seconds
    and never starts once the deadline has passed. Backoff sleeps with jitter
    and is skipped when it would run past the deadline.
    """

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
        self._initialized = False
        self.attempts_made = 0
        self._lock = threading.RLock()
        self._http = httpx.Client(
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
        )

    def call(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        deadline: float | None = None,
    ) -> Any:
        self._ensure_initialized(deadline)
        return self._request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            deadline=deadline,
            unwrap="tool",
        )

    def list_tools(self, *, deadline: float | None = None) -> list[dict[str, Any]]:
        self._ensure_initialized(deadline)
        result = self._request("tools/list", {}, deadline=deadline, unwrap="raw")
        tools = result.get("tools") if isinstance(result, dict) else None
        return list(tools or [])

    def _ensure_initialized(self, deadline: float | None) -> None:
        if self._initialized:
            return
        self._request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "verified-delivery-harness", "version": "0.1.0"},
            },
            deadline=deadline,
            unwrap="raw",
        )
        # Notification. A server may answer 202 with an empty body.
        self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            timeout=self._timeout(deadline),
            allow_empty=True,
        )
        self._initialized = True

    def _timeout(self, deadline: float | None) -> float:
        if deadline is None:
            return self.timeout_s
        remaining = deadline - self.monotonic()
        if remaining <= 0:
            raise DeadlineError("deadline exceeded")
        return min(self.timeout_s, remaining)

    def _request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        deadline: float | None,
        unwrap: str,
    ) -> Any:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        attempt = 0
        while True:
            attempt += 1
            self.attempts_made += 1
            if method != "initialize":
                self._ensure_initialized(deadline)
            timeout = self._timeout(deadline)
            try:
                message = self._post(payload, timeout=timeout, allow_empty=False)
                if unwrap == "tool":
                    return _unwrap_tool(message)
                return message.get("result")
            except TemporaryError:
                self._drop_session()
                if attempt >= self.max_attempts:
                    raise
                self._backoff(attempt, deadline)
            except (PermanentError, DeadlineError):
                raise

    def _backoff(self, attempt: int, deadline: float | None) -> None:
        # attempt is the number just finished. Jitter is in [0.5, 1.0).
        scale = 0.5 + (self.rng() * 0.5)
        delay = min(2.0, 0.2 * (2 ** (attempt - 1))) * scale
        if deadline is not None:
            remaining = deadline - self.monotonic()
            if remaining <= 0 or delay >= remaining:
                raise DeadlineError("deadline exceeded during backoff")
        self.sleep(delay)

    def _post(self, payload: dict[str, Any], *, timeout: float, allow_empty: bool) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        with self._lock:
            if self.session_id:
                headers["Mcp-Session-Id"] = self.session_id
        method = payload.get("method")
        tool = ((payload.get("params") or {}).get("name") if isinstance(payload.get("params"), dict) else None)
        try:
            response = self._http.post(self.url, json=payload, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            log.warning("world mcp timeout url=%s method=%s tool=%s", self.url, method, tool)
            raise TemporaryError("timeout", "timeout") from exc
        except httpx.TransportError as exc:
            log.warning("world mcp transport failed url=%s method=%s tool=%s: %s", self.url, method, tool, exc)
            raise TemporaryError("service_unavailable", "service_unavailable") from exc
        log.info("world mcp %s tool=%s status=%s url=%s", method, tool or "-", response.status_code, self.url)
        session = response.headers.get("mcp-session-id")
        if session:
            with self._lock:
                self.session_id = session
        if response.status_code in {429, 408, 502, 503, 504}:
            raise TemporaryError("service_unavailable", "service_unavailable")
        if response.status_code >= 500:
            raise TemporaryError(f"http {response.status_code}", "service_unavailable")
        if response.status_code == 202 and allow_empty:
            return {}
        if response.status_code >= 400:
            raise PermanentError(f"http {response.status_code}", "forbidden")
        if not response.content:
            if allow_empty:
                return {}
            raise TemporaryError("empty response", "service_unavailable")
        try:
            message = parse_mcp_body(
                response.content,
                response.headers.get("content-type", ""),
                payload.get("id"),
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise PermanentError("invalid json", "invalid_arguments") from exc
        if isinstance(message, dict) and message.get("error"):
            error = message["error"]
            text = error.get("message", "") if isinstance(error, dict) else str(error)
            _raise_classified(text, "")
        return message if isinstance(message, dict) else {"result": message}

    def _drop_session(self) -> None:
        with self._lock:
            self._initialized = False
            self.session_id = None


def _unwrap_tool(message: dict[str, Any]) -> Any:
    result = message.get("result")
    if not isinstance(result, dict):
        return result
    # isError wins. structuredContent is not trusted when the call failed.
    if result.get("isError"):
        code, text = _error_parts(result)
        _raise_classified(text, code)
    if "structuredContent" in result and result.get("structuredContent") is not None:
        return unwrap_world(result["structuredContent"])
    content = result.get("content") or []
    texts = []
    for block in content:
        if isinstance(block, dict) and block.get("text"):
            texts.append(block["text"])
    joined = "\n".join(texts).strip()
    if not joined:
        return unwrap_world(result)
    try:
        return unwrap_world(json.loads(joined))
    except json.JSONDecodeError:
        return joined


def _error_parts(result: dict[str, Any]) -> tuple[str, str]:
    structured = result.get("structuredContent")
    code = ""
    text = ""
    if isinstance(structured, dict):
        code = str(structured.get("code") or "")
        text = str(structured.get("message") or "")
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("text"):
            text = (text + " " + str(block["text"])).strip()
            if not code:
                try:
                    parsed = json.loads(block["text"])
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict) and parsed.get("code"):
                    code = str(parsed["code"])
    return code, text


def _raise_classified(text: str, code: str) -> None:
    lowered = f"{code} {text}".lower()
    if any(item in lowered for item in TEMPORARY):
        raise TemporaryError(text or code, code or "service_unavailable")
    if any(item in lowered for item in PERMANENT):
        raise PermanentError(text or code, code or "invalid_arguments")
    raise PermanentError(text or code or "tool error", code or "invalid_arguments")
