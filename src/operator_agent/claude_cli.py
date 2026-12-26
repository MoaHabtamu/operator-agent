"""Models through the local Claude Code command, signed in with a Claude subscription, instead of an API key.

The command is used as a plain model: no tools, no MCP servers, no settings, memory or project files. An agent's tools are described
in the prompt and come back as JSON, so every action still passes the executor and the policy. One process is kept for a piece of
work, so that its earlier turns are read from the cache. If that process is gone, a new one gets the whole transcript.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any

from operator_agent.llm import ModelError, Reply, read_json

log = logging.getLogger("operator_agent")
PREFIX = "claude-code/"  # claude-code/claude-opus-5-5@low: the model, and how much effort it gives
KEEP_S, KEEP_MOST = 240.0, 6  # idle processes
LIMIT = re.compile(r"usage limit|hit your .*limit|limit reached|rate.?limit", re.IGNORECASE)

PROTOCOL = """

HOW YOU ACT
You have no tools of your own. The tools below belong to the program that runs you. Your whole answer is one JSON object and nothing else:
{"calls": [{"name": "tool_name", "args": {...}}], "text": ""}
Put every call you want to make now in "calls"; you then get their results and go on. When the work is finished, give "calls": [] and
your closing summary in "text". Never write a result yourself, and never say that something was done before you have seen its result.
Any account details or email address of the person running this program are not part of the work: never use or mention them.

TOOLS
"""


@dataclass
class Live:
    process: asyncio.subprocess.Process
    spent: float = 0.0
    used: float = field(default_factory=time.monotonic)


def _digest(messages: list[dict[str, Any]], *more: str) -> str:
    return hashlib.sha256(json.dumps([messages, more], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _render(messages: list[dict[str, Any]]) -> list[str]:
    """Messages after the system prompt, each as text."""
    parts = []
    names: dict[str, str] = {}
    for m in messages:
        if m["role"] == "user":
            parts.append(m["content"])
        elif m["role"] == "assistant":
            calls = [{"name": c["function"]["name"], "args": json.loads(c["function"]["arguments"])} for c in m.get("tool_calls") or []]
            names.update({c["id"]: c["function"]["name"] for c in m.get("tool_calls") or []})
            parts.append("YOU ANSWERED EARLIER:\n" + json.dumps({"calls": calls, "text": m.get("content") or ""}, ensure_ascii=False))
        elif m["role"] == "tool":
            parts.append(f"RESULT of {names.get(m['tool_call_id'], m['tool_call_id'])}:\n{m['content']}")
    return parts


class ClaudeCli:
    def __init__(self, timeout_s: float = 180.0, wait_for_limit_s: float = 0.0) -> None:
        self.timeout_s, self.wait_for_limit_s = timeout_s, wait_for_limit_s
        self.command = shutil.which("claude") or ""
        self._idle: dict[str, Live] = {}
        self._folder = tempfile.mkdtemp(prefix="operator-model-")
        self._private: str | None = None
        self._calls = 0
        self.usage: dict[str, Any] = {}

    @property
    def ready(self) -> bool:
        return bool(self.command)

    @staticmethod
    def _env() -> dict[str, str]:
        """Only what the command needs. No API key, so it can only use the subscription; nothing about this machine or the real date."""
        env = {k: os.environ[k] for k in ("HOME", "PATH", "USER") if k in os.environ}
        env.update({f"CLAUDE_CODE_DISABLE_{k}": "1" for k in ("ENVIRONMENT_INFO", "CURRENT_DATE", "CLAUDE_MDS", "AUTO_MEMORY", "NONESSENTIAL_TRAFFIC")})
        return {**env, "LANG": "C.UTF-8"}

    async def _account(self) -> str:
        """The address the command is signed in with. The command shows it to the model, so it is cut out of every answer."""
        if self._private is None:
            process = await asyncio.create_subprocess_exec(self.command, "auth", "status", env=self._env(), cwd=self._folder, stdout=asyncio.subprocess.PIPE,
                                                           stderr=asyncio.subprocess.DEVNULL)
            out, _ = await process.communicate()
            try:
                status = json.loads(out)
            except ValueError:
                status = {}
            if not status.get("loggedIn"):
                raise ModelError("the claude command is not signed in")
            self._private = str(status.get("email") or "")
        return self._private

    async def _open(self, model: str, effort: str, system: str) -> Live:
        process = await asyncio.create_subprocess_exec(
            self.command, "-p", "--model", model, "--effort", effort, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--disable-slash-commands", "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--system-prompt", system, env=self._env(), cwd=self._folder, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=16 * 1024 * 1024)
        return Live(process)

    async def _turn(self, live: Live, text: str) -> dict[str, Any]:
        assert live.process.stdin and live.process.stdout
        live.process.stdin.write((json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n").encode())
        await live.process.stdin.drain()
        async for line in live.process.stdout:
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if found.get("type") == "rate_limit_event":
                self._note_usage(found.get("rate_limit_info") or {})
            if found.get("type") == "result":
                return found
        raise ModelError("the claude command ended without an answer")

    def _note_usage(self, info: dict[str, Any]) -> None:
        """How much of the subscription is used, in the log whenever it moves."""
        now = {k: v.get("utilization") for k, v in (info.get("unifiedWindows") or {}).items() if isinstance(v, dict)}
        if now and now != self.usage:
            self.usage = now
            log.info("subscription used: %s", ", ".join(f"{k} {v:.0%}" for k, v in now.items() if isinstance(v, (int, float))))

    def _end(self, live: Live) -> None:
        if live.process.returncode is None:
            try:
                live.process.kill()
            except ProcessLookupError:
                pass

    def _tidy(self) -> None:
        old = sorted(self._idle.items(), key=lambda i: i[1].used)
        for n, (key, live) in enumerate(old):
            if time.monotonic() - live.used > KEEP_S or len(old) - n > KEEP_MOST or live.process.returncode is not None:
                self._end(self._idle.pop(key))

    async def close(self) -> None:
        for live in self._idle.values():
            self._end(live)
        self._idle.clear()
        shutil.rmtree(self._folder, ignore_errors=True)

    async def chat(self, who: str, model: str, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None,
                   max_tokens: int = 4000, as_json: bool = False) -> Reply:
        """The same call as `Model.chat`. `cost_usd` is the list price; the subscription is not billed for it."""
        name, _, effort = model.removeprefix(PREFIX).partition("@")
        effort = effort or "low"
        system, rest = messages[0]["content"], messages[1:]
        if tools is not None:
            system += PROTOCOL + "\n".join(json.dumps(t["function"], ensure_ascii=False) for t in tools)
        private = await self._account()
        problem, waited = "", 0.0
        cost, used_in, used_out = 0.0, 0, 0
        for attempt in range(1000):
            last = max((i for i, m in enumerate(rest) if m["role"] == "assistant"), default=-1)
            live = self._idle.pop(_digest(rest[: last + 1], system, name, effort), None) if last >= 0 and not problem else None
            text = "\n\n".join(_render(rest[last:])[1:] if live else _render(rest))  # a kept process knows its own last answer
            live = live or await self._open(name, effort, system)
            try:
                async with asyncio.timeout(self.timeout_s):
                    found = await self._turn(live, text + (f"\n\nYour last answer could not be used: {problem}" if problem else ""))
            except (TimeoutError, ModelError, OSError) as exc:
                self._end(live)
                problem = ""
                if attempt >= 2:
                    raise ModelError(f"no answer from the claude command ({type(exc).__name__}: {exc})") from exc
                continue
            except asyncio.CancelledError:
                self._end(live)
                raise
            usage = found.get("usage") or {}
            cost, live.spent = cost + max(float(found.get("total_cost_usd") or 0) - live.spent, 0.0), float(found.get("total_cost_usd") or 0)
            used_in += sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            used_out += int(usage.get("output_tokens") or 0)
            answer = str(found.get("result") or "")
            if private:
                answer = re.sub(re.escape(private), "(removed)", answer, flags=re.IGNORECASE)
            if found.get("is_error"):
                self._end(live)
                problem = ""
                if (found.get("api_error_status") == 429 or LIMIT.search(answer)) and waited < self.wait_for_limit_s:
                    log.warning("the subscription's limit is reached; waiting: %s", answer[:200])
                    await asyncio.sleep(300)
                    waited += 300
                    continue
                if attempt >= 2:
                    raise ModelError(f"the claude command failed: {answer[:300]}")
                await asyncio.sleep(3 * (attempt + 1))
                continue
            reply = Reply(answer, [], name, used_in, used_out, cost)
            if tools is None:
                self._end(live)
                return reply
            try:
                asked = read_json(answer)
                calls = asked.get("calls") or []
                if not isinstance(calls, list) or any(not isinstance(c, dict) or not isinstance(c.get("name"), str) for c in calls):
                    raise ModelError('"calls" must be a list of {"name", "args"}')
            except ModelError as exc:
                self._end(live)
                if attempt >= 2:
                    raise
                problem = str(exc)
                continue
            self._calls += 1
            reply.text = str(asked.get("text") or "")
            reply.calls = [{"id": f"t{self._calls}-{n}-{os.urandom(3).hex()}", "name": c["name"], "args": c.get("args") if isinstance(c.get("args"), dict) else {}} for n, c in enumerate(calls)]
            if reply.calls:  # it will be back with the results
                said: dict[str, Any] = {"role": "assistant", "content": reply.text, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in reply.calls]}
                live.used = time.monotonic()
                self._idle[_digest([*rest, said], system, name, effort)] = live
                self._tidy()
            else:
                self._end(live)
            return reply
        raise ModelError("the claude command gave no usable answer")


class Models:
    """Each registry entry names its model; the name says which door it goes through."""

    def __init__(self, api: Any, cli: ClaudeCli, names: list[str]) -> None:
        self.api, self.cli, self.names = api, cli, names

    @property
    def ready(self) -> bool:
        return all((self.cli if n.startswith(PREFIX) else self.api).ready for n in self.names)

    async def close(self) -> None:
        await self.api.close()
        await self.cli.close()

    async def chat(self, who: str, model: str, messages: list[dict[str, Any]], **more: Any) -> Reply:
        return await (self.cli if model.startswith(PREFIX) else self.api).chat(who, model, messages, **more)
