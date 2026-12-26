"""The world's MCP door: a small streamable-HTTP client, and the gate every call passes.

The answer format and the reading of outages come from my Week 2 harness (`world_client.py`, `runtime_lib.py`).
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

import httpx


# Answers that mean the request was turned away at the door. After any other failure it may have been carried out.
NOT_DONE = re.compile(r"cannot connect|service_unavailable|rate_limited|^HTTP (?:401|403|429|503)\b", re.IGNORECASE)


class WorldError(RuntimeError):
    """`transient`: the service failed, not the request. `refused`: the service answered no."""

    def __init__(self, message: str, *, transient: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.transient = transient
        self.status = status
        self.unclear = not NOT_DONE.search(message)  # whether the service may have acted before it failed


class Stopped(RuntimeError):
    """The owner's kill switch is on."""


_OUTAGE = re.compile(
    r"service_unavailable|\bunavailable\b|\boutage\b|rate_limited|try_again|internal_error|timed? ?out|"
    r"\b(?:http|status|error|code)\W{0,4}(?:429|500|502|503|504)\b|^\s*(?:429|500|502|503|504)\b",
    re.IGNORECASE,
)


def is_outage(text: str) -> bool:
    return bool(_OUTAGE.search(text))


def _blank(value: Any) -> bool:
    if isinstance(value, dict):
        return all(_blank(v) for v in value.values())
    return value in (None, False, 0, "0", "", [])


def unwrap(parsed: Any) -> Any:
    """Read {"ok","data","error"}, with {"status","response"} inside for a service. A refusal can hide in an ok answer."""
    value = parsed
    if isinstance(value, dict) and isinstance(value.get("ok"), bool) and ("data" in value or "error" in value):
        if not value["ok"]:
            _fail(value.get("error"))
        value = value.get("data")
    elif isinstance(value, dict) and value.get("ok") is False:
        _fail({k: v for k, v in value.items() if k != "ok"} or "the service answered ok: false")
    if isinstance(value, dict) and "response" in value and "status" in value:
        inner, status = value["response"], str(value["status"]).lower()
        error = inner.get("error") if isinstance(inner, dict) else None
        if error or not re.fullmatch(r"ok|success|succeeded|accepted|created|2\d\d", status):
            _fail(error if error is not None and _blank(error) else {"status": value["status"], "response": inner})
        value = inner
    if isinstance(value, dict) and re.fullmatch(r"failed|error|rejected|denied", str(value.get("status") or "").lower()) and not _blank(value.get("error")):
        _fail(value["error"])
    return value


def _fail(error: Any) -> None:
    # An error without a reason is how a busy Sim Hours answers: it says nothing about the request.
    if _blank(error):
        raise WorldError("service_unavailable: no reason given", transient=True)
    text = error if isinstance(error, str) else json.dumps(error)
    raise WorldError(text[:1500], transient=is_outage(text))


class McpClient:
    def __init__(self, url: str, token: str, timeout_s: float = 30.0) -> None:
        self.url, self.token, self.timeout_s = url, token, timeout_s
        self._session: str | None = None
        self._ready = False
        self.stopped = False  # set by the kill switch: not even a retry inside this client goes out after it
        self._lock = asyncio.Lock()
        self._http = httpx.AsyncClient(limits=httpx.Limits(keepalive_expiry=60.0))

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, method: str, params: dict[str, Any] | None, timeout_s: float, notify: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if not notify:
            body["id"] = uuid.uuid4().hex
        if params is not None:
            body["params"] = params
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream",
                   "Mcp-Protocol-Version": "2025-03-26"}
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        for attempt in range(3):
            if self.stopped:
                raise Stopped("the kill switch is on")
            try:
                resp = await self._http.post(self.url, json=body, headers=headers, timeout=httpx.Timeout(timeout_s, connect=3.0))
                break
            except (httpx.ConnectTimeout, httpx.ConnectError) as exc:  # never opened, so nothing was sent
                if attempt == 2:
                    raise WorldError(f"cannot connect: {type(exc).__name__}", transient=True) from exc
                await asyncio.sleep(0.2)
            except httpx.TransportError as exc:
                raise WorldError(f"no answer: {type(exc).__name__}", transient=True) from exc
        self._session = resp.headers.get("mcp-session-id") or self._session
        if resp.status_code >= 400:
            raise WorldError(f"HTTP {resp.status_code}: {resp.text[:300]}", status=resp.status_code,
                             transient=resp.status_code in (429, 500, 502, 503, 504))
        if notify or not resp.text.strip():
            return {}
        parsed: Any = None
        try:
            if "text/event-stream" in resp.headers.get("content-type", ""):
                for line in resp.text.splitlines():
                    if line.startswith("data:") and line[5:].strip():
                        parsed = json.loads(line[5:])
            else:
                parsed = resp.json()
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            raise WorldError("the answer was not JSON", transient=True)
        if parsed.get("error"):
            _fail(parsed["error"])
        return parsed.get("result") or {}

    async def _open(self) -> None:
        async with self._lock:
            if not self._ready:
                await self._post("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                "clientInfo": {"name": "operator-agent", "version": "0.1.0"}}, 15.0)
                try:
                    await self._post("notifications/initialized", None, 5.0, notify=True)
                except WorldError:
                    pass
                self._ready = True

    async def _rpc(self, method: str, params: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        await self._open()
        try:
            return await self._post(method, params, timeout_s)
        except WorldError as exc:
            if exc.status == 404 and self._session:  # the session ended before the call ran
                self._session, self._ready = None, False
                await self._open()
                return await self._post(method, params, timeout_s)
            raise

    async def list_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        cursor = None
        for _ in range(20):
            page = await self._rpc("tools/list", {"cursor": cursor} if cursor else {}, self.timeout_s)
            tools += page.get("tools", [])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return tools

    async def call(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        result = await self._rpc("tools/call", {"name": name, "arguments": args}, timeout_s or self.timeout_s)
        text = "\n".join(str(c.get("text", "")) for c in result.get("content") or [] if c.get("type") == "text")
        if result.get("isError"):
            _fail(text)
        if result.get("structuredContent") is not None:
            return unwrap(result["structuredContent"])
        try:
            return unwrap(json.loads(text))
        except json.JSONDecodeError:
            return text


class World:
    """One run's world. Holds the stop switch: after `stop`, no write leaves this process."""

    def __init__(self, client: Any, attempts: int = 3) -> None:
        self.client = client
        self.attempts = attempts
        self.tools: dict[str, dict[str, Any]] = {}
        self.stopped = False
        self._writing = 0
        self._quiet = asyncio.Event()
        self._quiet.set()

    async def load(self) -> None:
        if not self.tools:
            self.tools = {t["name"]: t for t in await self._try(self.client.list_tools, self.attempts)}

    def takes_key(self, tool: str) -> bool:
        return "idempotency_key" in (self.schema(tool).get("properties") or {})

    def schema(self, tool: str) -> dict[str, Any]:
        spec = self.tools.get(tool, {})
        return spec.get("inputSchema") or spec.get("input_schema") or {}

    async def _try(self, fn: Any, attempts: int) -> Any:
        unclear = False
        for attempt in range(attempts):
            if self.stopped:
                raise Stopped("the kill switch is on")
            try:
                return await fn()
            except WorldError as exc:
                exc.unclear = unclear = unclear or exc.unclear
                if not exc.transient or attempt == attempts - 1:
                    raise
                await asyncio.sleep(0.4 * 2**attempt)

    async def read(self, tool: str, args: dict[str, Any]) -> Any:
        return await self._try(lambda: self.client.call(tool, args), self.attempts)

    async def answered(self, args: dict[str, Any], result: Any) -> Any:
        """In some worlds a person answers a mail at once: then their words belong to its result. Waiting for them is no write."""
        if self.stopped or not hasattr(self.client, "answer") or not isinstance(result, dict):
            return result
        return {**result, **await self.client.answer(args)}

    async def write(self, tool: str, args: dict[str, Any], key: str, asks: bool = False) -> Any:
        """Send once. Only a call that carries a key the service honours may be sent again after a failure. `asks`: a question to one
        of the owner's people changes nothing, so the kill switch does not wait for its answer."""
        keyed = self.takes_key(tool)
        sent = {**args, "idempotency_key": key} if keyed else args

        async def send() -> Any:
            if not asks:
                self._writing += 1
                self._quiet.clear()
            try:
                result = await self.client.call(tool, sent)
                if isinstance(result, dict) and result.get("accepted") is False and "accepted" not in args:  # a no that looks like an answer
                    raise WorldError(json.dumps(result)[:900])
                return result
            finally:
                if not asks:
                    self._writing -= 1
                if not self._writing:
                    self._quiet.set()

        return await self._try(send, self.attempts if keyed else 1)

    def halt(self) -> None:
        self.stopped = True
        self.client.stopped = True

    async def stop(self, wait_s: float) -> bool:
        """Refuse new writes at once, then wait for the ones already on the wire."""
        self.halt()
        try:
            await asyncio.wait_for(self._quiet.wait(), wait_s)
            return True
        except TimeoutError:
            return False
