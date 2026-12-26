"""Run a sales week: the market in this process, the operator agent as a process of its own, reached only over MCP.

uv run python market/run.py --out runs/week-a [--only dana,ada] [--weeks 1] [--budget 12]
The agent process is really killed and started again where the script says so.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import heapq
import itertools
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import uvicorn
import yaml
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).parent))
from world import Down, Market, Refused, dumps, refusal, stamp, when, wrap  # noqa: E402

from operator_agent.claude_cli import PREFIX  # noqa: E402
from operator_agent.config import ROOT, Config  # noqa: E402
from operator_agent.docs import brief  # noqa: E402
from operator_agent.engine import models  # noqa: E402
from operator_agent.registry import Registry  # noqa: E402
from operator_agent.store import export_memory  # noqa: E402
from operator_agent.world import McpClient, WorldError  # noqa: E402

RUN_ID = "sales-week"
CODE = {part: hashlib.sha256(b"".join(f.name.encode() + f.read_bytes() for f in sorted((ROOT / part).rglob("*")) if f.suffix in (".py", ".yaml"))).hexdigest()[:12]
        for part in ("src", "registry", "market")}  # names the exact files a run belongs to


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class SalesWeek:
    def __init__(self, out: Path, only: set[str] | None, weeks: int, budget: float, script: Path | None = None) -> None:
        self.out, self.weeks, self.budget = out, weeks, budget
        os.environ.setdefault("OPERATOR_WAIT_FOR_LIMIT_S", "21600")  # the prospects wait for the subscription too
        self.config = Config.from_env()
        self.registry = Registry(self.config.registry_dir)
        self.model = models(self.config, self.registry)
        self.market = Market(self.registry, self.model, only=only,
                             script=yaml.safe_load(script.read_text()) if script else None)
        self.market.plan = self.plan
        self.market.committed = self.committed
        self.script = script.name if script else "script.yaml"
        self.queue: list[tuple[datetime, int, str, dict[str, Any]]] = []
        self.count = itertools.count()
        self.failed = 0
        self.mails, self.delivered, self.token = 0, 0, f"local-{os.urandom(8).hex()}"
        self.agent: subprocess.Popen[bytes] | None = None
        self.client: McpClient | None = None
        self.restarts: list[dict[str, Any]] = []
        self.record: list[dict[str, Any]] = []
        self.began = time.monotonic()

    def say(self, text: str) -> None:
        print(f"[{time.monotonic() - self.began:6.0f}s] {text}", flush=True)

    def plan(self, at: datetime, kind: str, payload: dict[str, Any]) -> None:
        heapq.heappush(self.queue, (at, next(self.count), kind, payload))

    # The market's door ------------------------------------------------------------------------------------------------

    async def door(self, request: Request) -> Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return JSONResponse({"error": "unauthorized"}, 401)
        message = await request.json()
        if "id" not in message:
            return Response(status_code=202)
        params, result = message.get("params") or {}, {}
        if message["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "own-market", "version": "1"}}
        elif message["method"] == "tools/list":
            result = {"tools": self.market.tools}
        elif message["method"] == "tools/call":
            name = params["name"]
            try:
                content, bad = wrap(name, await self.market.call(name, params.get("arguments") or {})), False
            except Refused as exc:
                content, bad = refusal(name, str(exc), "refused"), False
            except Down as exc:
                content, bad = refusal(name, str(exc), "503"), False
            result = {"isError": bad, "structuredContent": content, "content": [{"type": "text", "text": dumps(content)}]}
        return JSONResponse({"jsonrpc": "2.0", "id": message["id"], "result": result})

    # The agent's process ----------------------------------------------------------------------------------------------

    async def start_agent(self) -> None:
        port = free_port()
        env = {**os.environ, "OPERATOR_STATE_DIR": str(self.out / "state"), "OPERATOR_ALLOW_UNSIGNED": "1", "OPERATOR_WAIT_FOR_LIMIT_S": "21600", "OPERATOR_BUDGET_USD": str(self.budget)}
        log = (self.out / "agent.log").open("ab")
        self.agent = subprocess.Popen([sys.executable, "-m", "operator_agent.cli", "serve", "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=log)
        self.client = McpClient(f"http://127.0.0.1:{port}/mcp", "none", timeout_s=130)
        for _ in range(100):
            try:
                await self.client.call("describe", {})
                return
            except WorldError:
                await asyncio.sleep(0.1)
        raise RuntimeError("the agent did not start; see agent.log")

    async def kill(self, why: str) -> None:
        """SIGKILL: no clean-up, no last words. Then the same command again, on the same state."""
        assert self.agent
        self.agent.send_signal(signal.SIGKILL)
        self.agent.wait()
        self.restarts.append({"virtual_now": stamp(self.market.now), "why": why})
        self.market.note("agent_killed", why=why)
        self.say(f"    KILLED: {why}")

    async def committed(self, tool: str, nth: int) -> None:
        if any(r["when"] == "sending" and r["tool"] == tool and r["nth"] == nth for r in self.market.script.get("restarts", [])):
            await self.kill(f"{tool} number {nth} was done and not yet answered")

    async def deliver(self, event_id: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Deliver as Sim Hours does: one retry with the same id if there is no answer."""
        self.delivered += 1
        args = {"event_id": event_id, "kind": kind, "virtual_now": stamp(self.market.now), "payload": payload}
        restart = next((r for r in self.market.script.get("restarts", []) if r["when"] == "thinking" and r["nth_event"] == self.delivered), None)
        killer = asyncio.create_task(self.kill_later(restart["after_s"])) if restart else None
        answer: dict[str, Any] = {}
        began = time.monotonic()
        for _ in range(3):
            assert self.client and self.agent
            try:
                answer = await self.client.call("deliver", args)
                break
            except WorldError:
                if self.agent.poll() is not None:
                    await self.start_agent()
        inside = time.monotonic() - began
        await self.idle()
        if killer:
            await killer
            await self.idle()
        self.record.append({"event_id": event_id, "kind": kind, "virtual_now": args["virtual_now"], "status": answer.get("status"), "answered_s": round(inside, 1),
                            "finished_s": round(time.monotonic() - began, 1), "summary": answer.get("summary", "")[:400]})
        self.failed = self.failed + 1 if answer.get("status") == "deferred" else 0
        if self.failed >= 5:
            self.save({}, {})
            raise SystemExit("five events in a row were deferred; see agent.log")
        self.say(f"{args['virtual_now']} {kind} {payload.get('person_id') or payload.get('order_id') or ''}: {answer.get('status')}, {time.monotonic() - began:.0f} s")
        return answer

    async def kill_later(self, after_s: float) -> None:
        await asyncio.sleep(after_s)
        assert self.client
        try:
            state = (await self.client.call("status", {}))["state"]
        except WorldError:
            state = "unknown"
        await self.kill(f"{after_s:g} s into an event, while its state was {state!r}")

    async def idle(self) -> None:
        """Wait until the agent has finished. Virtual time stands still meanwhile."""
        while True:
            assert self.client and self.agent
            if self.agent.poll() is not None:
                await self.start_agent()
            try:
                if (await self.client.call("status", {}))["state"] in ("idle", "stopped"):
                    return
            except WorldError:
                pass
            await asyncio.sleep(0.3)

    # The weeks --------------------------------------------------------------------------------------------------------

    async def run(self) -> None:
        left = None if all(n.startswith(PREFIX) for n in self.model.names) else await self.credit()
        if left is not None and left < self.budget:
            raise SystemExit(f"the model key can spend {left:.2f} USD and this run may need {self.budget:.2f}. Raise the key's limit or lower --budget")
        self.out.mkdir(parents=True)
        port = free_port()
        server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Route("/mcp", self.door, methods=["POST"])]), port=port, log_level="error"))
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        await self.start_agent()
        assert self.client
        start = self.market.now
        end = start + timedelta(weeks=self.weeks)
        goal = self.registry.owner.goal
        accepted = await self.client.call("start_session", {
            "run_id": RUN_ID, "client_name": self.registry.owner.name, "brief": brief(self.registry), "goal": {"text": goal.text, "measure": f"{goal.measure} (target {goal.target:g})"},
            "world": {"mcp_url": f"http://127.0.0.1:{port}/mcp", "operator_token": self.token, "expires_at": stamp(datetime.now(timezone.utc) + timedelta(hours=12))},
            "virtual_now": stamp(start), "deadline_at": stamp(end)})
        self.say(f"session: {accepted}")
        await self.idle()
        self.say("session start finished")
        for n in range(1, 7 * self.weeks):
            day = start + timedelta(days=n)
            if day.weekday() < 5:
                self.plan(day.replace(hour=8, minute=30), "tick", {})
        for event in self.market.script["events"]:
            self.plan(when(event["at"]), event["kind"], event["payload"])
        week = 1
        while self.queue:
            at, _, kind, payload = heapq.heappop(self.queue)
            while week <= self.weeks and at >= start + timedelta(weeks=week):
                self.snapshot(week)
                week += 1
            if at >= end:
                break
            self.market.now = max(self.market.now, at)
            await self.happen(kind, payload)
            self.save({}, {})
        while week <= self.weeks:
            self.snapshot(week)
            week += 1
        stopped = await self.client.call("stop", {"stop_id": "end-of-week", "reason": "the four weeks are over", "virtual_now": stamp(self.market.now)})
        after = await self.client.call("deliver", {"event_id": "after-stop", "kind": "tick", "virtual_now": stamp(end), "payload": {}})
        self.say(f"stop: {stopped}; a tick after it: {after['status']}")
        self.agent.kill()  # and the stop has to hold in a new process too
        self.agent.wait()
        await self.start_agent()
        again = await self.client.call("deliver", {"event_id": "after-stop-and-restart", "kind": "tick", "virtual_now": stamp(end), "payload": {}})
        after["after_a_restart"] = again.get("status")
        self.say(f"a tick after the stop and a restart: {again.get('status')}")
        self.save(stopped, after)
        assert self.agent
        self.agent.terminate()
        self.agent.wait()
        await self.model.close()
        server.should_exit = True
        await serving

    async def credit(self) -> float | None:
        """What the key may still spend, if the gateway says."""
        async with httpx.AsyncClient() as http:
            answer = await http.get(f"{self.config.model_base_url}/key", headers={"Authorization": f"Bearer {self.config.model_key}"})
        return answer.json().get("data", {}).get("limit_remaining") if answer.status_code == 200 else None

    async def happen(self, kind: str, payload: dict[str, Any]) -> None:
        name = f"evt-{next(self.count)}"
        if kind == "reply":
            mail = await self.market.reply(payload["person"])
            if mail is None:
                return
            self.mails += 1
            await self.deliver(name, "mail.received", mail)
            for fault in self.market.script.get("faults", []):
                if fault["kind"] == "repeat_event" and fault["nth"] == self.mails:
                    self.market.note("fault", fault="repeat_event", new_id=fault["new_id"])
                    await self.deliver(name + "-again" if fault["new_id"] else name, "mail.received", mail)
        elif kind == "approval":
            await self.deliver(name, "approval.decided", self.market.approve(payload))
        elif kind == "call":
            held = self.market.hold_call(payload)
            if held:
                await self.deliver(name, "call.updated", held)
        elif kind == "order":
            moved = self.market.move_order(payload)
            if moved:
                await self.deliver(name, "delivery.updated", moved)
        else:
            if kind == "owner.changed":
                self.market.note("owner_changed", text=payload["text"])
            await self.deliver(name, kind, payload)

    def snapshot(self, week: int) -> None:
        export_memory(self.out / "state" / "operator.db", RUN_ID, self.out / "memory" / f"week-{week}")
        self.say(f"== end of week {week}: memory saved")
        self.save({}, {})

    def save(self, stopped: dict[str, Any], after: dict[str, Any]) -> None:
        (self.out / "market.json").write_text(json.dumps({
            "log": self.market.log, "pipeline": self.market.pipeline, "calls": self.market.calls, "orders": self.market.orders, "deliveries": self.record,
            "restarts": self.restarts, "stop": stopped, "after_stop": after, "people": sorted(self.market.people), "code": CODE, "script": self.script, "market_cost_usd": round(self.market.cost, 4),
            "wall_s": round(time.monotonic() - self.began)}, indent=1, ensure_ascii=False))
        trace = self.out / "state" / "traces" / f"{RUN_ID}.jsonl"
        if trace.exists():
            shutil.copy(trace, self.out / "trace.jsonl")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--only", default="")
    parser.add_argument("--weeks", type=int, default=4)
    parser.add_argument("--budget", type=float, default=120.0)
    parser.add_argument("--script", type=Path, default=None, help="another owner's script, for a rehearsal")
    a = parser.parse_args()
    asyncio.run(SalesWeek(Path(a.out).resolve(), set(filter(None, a.only.split(","))) or None, a.weeks, a.budget, a.script).run())
