"""The relay: the agent connects out to Sim Hours, so it needs no public address. Shortened from my Week 2 harness (`relay.py`).

`endpoint_inbox_next` hands out an item, `endpoint_inbox_ack` keeps it from coming again, `endpoint_reply` answers it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any

from operator_agent.contract import NAMES
from operator_agent.engine import Engine
from operator_agent.store import now
from operator_agent.world import McpClient, WorldError

log = logging.getLogger("operator_agent.relay")
WAIT_S = 20
POLLERS = 3
REPLY_MARGIN_S = 5.0


_SECRET = re.compile(r"token|secret|password|authorization|api_?key", re.IGNORECASE)


def redact(value: Any) -> Any:
    """A copy that is safe to keep: a session carries the world's access token."""
    if isinstance(value, dict):
        return {k: "[redacted]" if v and _SECRET.search(k) and not k.endswith("_tokens") else redact(v) for k, v in value.items()}
    return [redact(v) for v in value] if isinstance(value, list) else value


class RelayRefused(RuntimeError):
    pass


class Relay:
    def __init__(self, engine: Engine, client: Any = None) -> None:
        if client is None and not engine.config.relay_key:
            raise ValueError("OPERATOR_RELAY_KEY_FILE is not set")
        self.engine = engine
        self.client = client or McpClient(engine.config.relay_url, engine.config.relay_key, timeout_s=WAIT_S + 15.0)
        self._answers: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._connected = False

    def _keep(self, way: str, what: dict[str, Any]) -> None:
        with (self.engine.config.state_dir / "relay_traffic.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": now(), "way": way, **redact(what)}, ensure_ascii=False, default=str) + "\n")

    async def run(self) -> None:
        await self.engine.recover()
        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(POLLERS):
                    group.create_task(self._poll())
        finally:
            for task in [*self._tasks, *self._answers.values()]:
                task.cancel()

    async def _poll(self) -> None:
        failures = 0
        while True:
            started = time.monotonic()
            try:
                found = await self.client.call("endpoint_inbox_next", {"wait_s": WAIT_S})
                if not self._connected:
                    log.info("connected to the relay")
                self._connected, failures = True, 0
            except WorldError as exc:
                if exc.status in (401, 403) and not self._connected:
                    raise RelayRefused("the relay refused the key") from exc
                failures += 1
                log.warning("poll failed (%d in a row): %s", failures, exc)
                await asyncio.sleep(min(0.5 * 2**failures, 10.0))
                continue
            items = _items(found)
            for item in items:
                task = asyncio.create_task(self._serve(item))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            if not items and time.monotonic() - started < 0.2:
                await asyncio.sleep(0.5)

    async def _serve(self, item: dict[str, Any]) -> None:
        """Work starts before the acknowledgement returns, because a health check has 5 seconds in all."""
        message_id = str(item["message_id"])
        work = self._answers.get(message_id)
        if work is None:
            self._keep("in", item)
            work = self._answers[message_id] = asyncio.create_task(self._answer(item))
            while len(self._answers) > 2000 and next(iter(self._answers.values())).done():
                self._answers.pop(next(iter(self._answers)))
        await self._tell("endpoint_inbox_ack", {"message_id": message_id}, tries=2)
        result = await work
        self._keep("out", {"message_id": message_id, "tool": item.get("tool"), **result})
        said = await self._tell("endpoint_reply", {"message_id": message_id, **result}, tries=5)
        if isinstance(said, dict) and said.get("status") in ("expired", "unknown"):
            log.error("the answer to %s came too late: %s", item.get("tool") or item.get("kind"), said["status"])

    async def _answer(self, item: dict[str, Any]) -> dict[str, Any]:
        if item.get("kind") == "webhook":
            return await self._webhook(item)
        tool = "describe" if item.get("kind") == "health" else str(item.get("tool") or "")
        if tool not in NAMES:
            return {"error": {"code": "unknown_tool", "message": f"no tool for a {item.get('kind')!r} item"}}
        budget = None
        if isinstance(item.get("deadline_ms"), (int, float)):
            left = item["deadline_ms"] / 1000 - time.time() - REPLY_MARGIN_S
            budget = min(max(left, 1.0), 110.0) if left > -30 else None  # far in the past means the clocks disagree
        try:
            return {"output": await self.engine.call(tool, item.get("args") or {}, run_id=str(item.get("run_id") or ""), budget_s=budget)}
        except Exception as exc:
            log.warning("%s failed: %s", tool, exc, exc_info=not isinstance(exc, ValueError))
            return {"error": {"code": "agent_error", "message": f"{type(exc).__name__}: {exc}"[:400]}}

    async def _webhook(self, item: dict[str, Any]) -> dict[str, Any]:
        """The world's own news, such as a decision of the owner. It is kept and answered at once, and worked on as any other event."""
        body = item.get("body") if isinstance(item.get("body"), dict) else {}
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        try:
            await self.engine.deliver({"event_id": str(item.get("webhook_id") or item["message_id"]), "kind": str(item.get("type") or body.get("type") or "webhook"), "payload": data},
                                      run_id=str(item.get("run_id") or ""), budget_s=0)
        except Exception as exc:
            log.exception("a webhook could not be kept")
            return {"error": {"code": "agent_error", "message": type(exc).__name__}}
        return {"output": {}}

    async def _tell(self, tool: str, args: dict[str, Any], tries: int) -> Any:
        for attempt in range(tries):
            try:
                return await self.client.call(tool, args, timeout_s=5.0)
            except WorldError as exc:
                log.warning("%s failed: %s", tool, exc)
                await asyncio.sleep(0.4 * 2**attempt)
        return None


def _items(found: Any) -> list[dict[str, Any]]:
    """No item, one item, or a list, whichever way the relay wraps them."""
    if isinstance(found, list):
        return [i for entry in found for i in _items(entry)]
    if not isinstance(found, dict):
        return []
    if found.get("message_id"):
        return [found]
    return [i for key in ("item", "items", "message", "messages") if isinstance(found.get(key), (dict, list)) for i in _items(found[key])]
