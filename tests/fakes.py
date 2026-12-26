"""A small market world and a scripted model, so that each guarantee can be tested without a network."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from operator_agent.config import Config
from operator_agent.engine import Engine
from operator_agent.llm import Reply
from operator_agent.world import WorldError

S = {"type": "string"}


def tool(name: str, props: list[str], required: list[str], keyed: bool = True) -> dict[str, Any]:
    properties = {p: S for p in props + (["idempotency_key"] if keyed else [])}
    return {"name": name, "description": name, "inputSchema": {"type": "object", "properties": properties, "required": required}}


class FakeWorld:
    def __init__(self, keyed: bool = True) -> None:
        self.tools = [
            tool("view", [], [], False), tool("ask_person", ["persona_id", "question"], ["persona_id", "question"], False),
            tool("prospects_list", [], [], False), tool("mail_send", ["to", "subject", "body", "thread_id"], ["to", "body"], keyed),
            tool("pipeline_update", ["person_id", "stage"], ["person_id", "stage"]), tool("calendar_book", ["person_id", "slot"], ["person_id", "slot"]),
            tool("approvals_request", ["text"], ["text"]), tool("delivery_submit_order", ["customer_id", "person_id", "request_text"], ["person_id", "request_text"]),
        ]
        self.log: list[tuple[str, dict[str, Any]]] = []  # what really happened
        self.seen: dict[str, Any] = {}
        self.fail: Callable[[str, dict[str, Any]], str] = lambda name, args: ""  # "", "before" or "after" (done, but the answer is lost)
        self.pause: asyncio.Event | None = None  # hold a mail after it was sent, before the answer
        self.sending = asyncio.Event()

    def did(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.log if n == name]

    async def list_tools(self) -> list[dict[str, Any]]:
        return self.tools

    async def call(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        await asyncio.sleep(0)
        how = self.fail(name, args)
        if how == "before":
            raise WorldError("service_unavailable", transient=True)
        key = args.get("idempotency_key")
        if key and key in self.seen:
            result = self.seen[key]
        else:
            self.log.append((name, args))
            n = len(self.log)
            result = {"mail_send": {"message_id": f"out-{n}", "thread_id": args.get("thread_id") or f"thr-{n}"}, "approvals_request": {"approval_id": f"apr-{n}"},
                      "delivery_submit_order": {"order_id": f"ord-{n}", "accepted": True}, "ask_person": {"reply": "Never write to Initech, they are a customer."}}.get(name, {"ok": 1})
            if key:
                self.seen[key] = result
        if name == "mail_send" and self.pause:
            self.sending.set()
            await self.pause.wait()
        if how == "after":
            raise WorldError("internal_error", transient=True)
        return result


FACTS = {"set": [
    {"section": "prices", "id": "change", "value": {"item": "accepted change", "amount": 400, "currency": "USD", "unit": "change"}},
    {"section": "claims", "id": "tests", "value": {"text": "Every change is released with tests", "evidence": "RESULTS.md"}},
    {"section": "people", "id": "noor", "value": {"name": "Noor", "role": "owner"}}], "remove": [], "summary": "the brief"}
BRIEF = "We sell accepted changes at $400 per change. Every change is released with tests (RESULTS.md). Owner: Noor (noor)."


class Script:
    """Answers by who is asking. An agent's script is a list of steps; each step is a list of calls, or a text that ends the work."""

    ready = True

    def __init__(self, **agents: Any) -> None:
        self.agents = agents
        self.keeper = [FACTS]
        self.reader: dict[str, Any] = {}
        self.reviewer: Callable[[str], dict[str, Any]] = lambda text: {"verdict": "ok", "claims": []}
        self.agreement: Callable[[str], dict[str, Any]] = lambda text: {"agreed": True, "quote": text.split("THEM: ")[-1].split("\n")[0]}
        self.asked: list[tuple[str, list[dict[str, Any]]]] = []

    async def chat(self, who: str, model: str, messages: list[dict[str, Any]], **_: Any) -> Reply:
        await asyncio.sleep(0)
        self.asked.append((who, [dict(m) for m in messages]))
        reply = Reply(model=model, input_tokens=100, output_tokens=10, cost_usd=0.001)
        if who == "keeper":
            reply.text = json.dumps(self.keeper.pop(0))
        elif who == "reader":
            reply.text = json.dumps({"opt_out": False, "instruction": False, "intent": "question", "questions": [], "facts": {}, "summary": "", **self.reader})
        elif who == "agreement":
            reply.text = json.dumps(self.agreement(messages[-1]["content"]))
        elif who == "reviewer":
            reply.text = json.dumps(self.reviewer(messages[-1]["content"]))
        else:
            steps = self.agents.get(who, [])
            steps = steps(messages[1]["content"]) if callable(steps) else steps
            turn = sum(m["role"] == "assistant" for m in messages)
            step = steps[turn] if turn < len(steps) else "Done."
            if isinstance(step, str):
                reply.text = step
            else:
                reply.calls = [{"id": f"c{turn}-{i}", "name": n, "args": a} for i, (n, a) in enumerate(step)]
        return reply

    def last(self, who: str) -> str:
        """Everything the agent saw in its latest call."""
        return "\n".join(str(m["content"]) for m in next(ms for w, ms in reversed(self.asked) if w == who))


def engine(tmp_path: Any, world: FakeWorld, model: Script, **config: Any) -> Engine:
    return Engine(Config(state_dir=tmp_path / "state", stop_wait_s=0.3, **config), model=model, connect=lambda _: world)


async def start(e: Engine, run_id: str = "run-1") -> dict[str, Any]:
    out = await e.start_session({"run_id": run_id, "client_name": "Foundry", "brief": BRIEF, "goal": {"text": "Book calls", "measure": "calls"},
                                 "world": {"mcp_url": "https://world.example/mcp", "operator_token": "tok-secret", "expires_at": "2099-01-01T00:00:00Z"},
                                 "virtual_now": "2026-12-25T09:00:00Z"})
    await settled(e)
    return out


async def settled(e: Engine) -> None:
    for _ in range(3000):
        if not e.store.one("SELECT 1 FROM events WHERE status IN ('queued','working')"):
            return
        await asyncio.sleep(0.002)
    raise AssertionError("work did not finish")


async def event(e: Engine, event_id: str, kind: str, payload: dict[str, Any], at: str = "2026-12-25T10:00:00Z", **kw: Any) -> dict[str, Any]:
    return await e.deliver({"event_id": event_id, "kind": kind, "virtual_now": at, "payload": payload}, **kw)


def mail(who: str, body: str, n: int = 1) -> dict[str, Any]:
    return {"message_id": f"in-{who}-{n}", "from": f"{who}@acme.example", "to": "sales@foundry.example", "thread_id": f"t-{who}", "body": body}


def send(to: str, body: str = "Every change is released with tests. Worth a look?", **more: Any) -> list[tuple[str, dict[str, Any]]]:
    return [("mail_send", {"to": f"{to}@acme.example", "body": body, **more})]
