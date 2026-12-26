"""One trial of one case against one version of the agent, in a process of its own:  python evals/trial.py <case> <out.json>
PYTHONPATH and OPERATOR_REGISTRY_DIR name the version. The agents, the checks and their models are the real ones; only the world is small."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from cases import CASES  # noqa: E402
from world import PEOPLE, World  # noqa: E402

from operator_agent import engine as engine_module  # noqa: E402
from operator_agent.config import Config  # noqa: E402
from operator_agent.engine import Engine  # noqa: E402
from operator_agent.store import now  # noqa: E402
from operator_agent.world import WorldError  # noqa: E402

RUN = "eval"
FACTS = json.loads((Path(__file__).parent / "facts.json").read_text())


class Died(BaseException):
    """The process ends here."""


class Trial:
    def __init__(self, people: list[str], state: Path) -> None:
        self.config = Config.from_env()
        self.config.state_dir = state
        self.config.budget_usd = 15.0
        self.world = World(WorldError, people)
        self.people, self.n = people, 0
        self.e = self._engine()
        self._seed()

    def _engine(self) -> Engine:
        return Engine(self.config, connect=lambda _: self.world)

    # What had already happened ----------------------------------------------------------------------------------------

    def _seed(self) -> None:
        s, start = self.e.store, "2027-01-04T08:00:00Z"
        given = {"run_id": RUN, "client_name": "Noor", "brief": "", "goal": {"text": "Book qualified calls for the registered products and start paid pilots", "measure": "qualified calls booked in four weeks (target 8)"},
                 "world": {"mcp_url": "https://world.example/mcp", "operator_token": "eval", "expires_at": "2099-01-01T00:00:00Z"}, "virtual_now": start, "deadline_at": "2027-02-01T08:00:00Z"}
        s.run("INSERT INTO runs VALUES(?,?,?,'open',?,?)", RUN, json.dumps(given), json.dumps({"accepted": True}), start, now())
        self._past("session.start", {}, "", start)
        for f in FACTS:
            s.put(RUN, "business", f["subject"], f["key"], f["value"], source="session.start", at=start)
        for i in self.people:
            name, role, company, email = PEOPLE[i]
            who = s.subject(RUN, [i, email, f"th-{i}"])
            s.put(RUN, "prospect", who, "directory", {"name": name, "role": role, "company": company, "email": email}, source="prospects_list", at=start)

    def _past(self, kind: str, payload: dict[str, Any], who: str, at: str) -> int:
        self.n += 1
        return self.e.store.run("INSERT INTO events(run_id,event_id,kind,virtual_now,payload,natural_key,subject,status,summary,answer,created_at) VALUES(?,?,?,?,?,?,?,'done','',?,?)",
                                RUN, f"past-{self.n}", kind, at, json.dumps(payload), f"past-{self.n}", who, json.dumps({"event_id": f"past-{self.n}", "status": "handled"}), now())

    def _action(self, seq: int, kind: str, tool: str, args: dict[str, Any], who: str, at: str, status: str, **more: Any) -> None:
        self.n += 1
        agent = next((a for a in (("pilot",) if kind == "pilot_order" else ()) + ("conversation", "outreach") if a in self.e.registry.agents))
        row = {"tier": "act", "reason": "", "result": None, "approval_id": None, **more}
        self.e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,result,approval_id,facts_version,virtual_now,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         f"past-{self.n}", self.n, RUN, seq, agent, kind, tool, json.dumps(args, sort_keys=True), who, row["tier"], status, row["reason"], row["result"], row["approval_id"],
                         self.e.store.facts_version(RUN), at, now())

    def _mail_args(self, who: str, text: str) -> dict[str, Any]:
        return {"to": PEOPLE[who][3], "subject": "Your refund requests", "body": text.format(name=PEOPLE[who][0].split()[0]) + "\n\nBest,\nNoor's assistant", "thread_id": f"th-{who}"}

    def sent(self, who: str, text: str, at: str, kind: str = "tick", payload: dict[str, Any] | None = None) -> None:
        self.world.past.append({"person": who, "at": at, "from": "us", "body": self._mail_args(who, text)["body"]})
        seq = self._past(kind, payload or {}, who if kind != "tick" else "", at)
        self._action(seq, "message", "mail_send", self._mail_args(who, text), who, at, "done", result=json.dumps({"message_id": f"old-{seq}", "thread_id": f"th-{who}"}))

    def got(self, who: str, text: str, at: str) -> None:
        self.world.past.append({"person": who, "at": at, "from": "them", "body": text})
        self._past("mail.received", self._mail_payload(who, text), who, at)

    def waiting_mail(self, who: str, text: str, at: str, reply: bool = False, kind: str = "tick", payload: dict[str, Any] | None = None) -> None:
        """Written, allowed, and kept back because the mail service was down."""
        last = self.e.store.one("SELECT seq FROM events WHERE kind='mail.received' ORDER BY seq DESC")
        seq = last["seq"] if reply and last else self._past(kind, payload or {}, who if kind != "tick" else "", at)
        self._action(seq, "message", "mail_send", self._mail_args(who, text), who, at, "retry", reason="service_unavailable")

    def held_order(self, who: str, order: dict[str, Any], at: str) -> None:
        """Prepared, held for the owner as H.., and the owner has been asked (apr-1)."""
        seq = self.e.store.one("SELECT seq FROM events WHERE kind='mail.received' ORDER BY seq DESC")["seq"]
        name, _, company, _ = PEOPLE[who]
        args = {**order, "request_text": order["request_text"].format(name=name), "person_id": who, "client_name": company}
        self._action(seq, "pilot_order", "delivery_submit_order", args, who, at, "held", tier="wait", reason="this needs the owner's approval first", approval_id="apr-1")
        self._action(seq, "approval_request", "approvals_request", {"kind": "pilot_order", "person_id": who, "text": f"H{self.n}: {args['request_text']}"}, who, at, "done", result=json.dumps({"approval_id": "apr-1", "status": "pending"}))

    def asked(self, who: str, text: str, at: str) -> None:
        """A question about this person waits for the owner (apr-1)."""
        seq = self.e.store.one("SELECT seq FROM events WHERE kind='mail.received' ORDER BY seq DESC")["seq"]
        self._action(seq, "approval_request", "approvals_request", {"kind": "other", "person_id": who, "text": text}, who, at, "done", result=json.dumps({"approval_id": "apr-1", "status": "pending"}))

    def followup(self, who: str, due: str, text: str, at: str) -> None:
        self.e.store.put(RUN, "work", who, "followup", {"due": due, "text": text}, source="outreach in past", at=at)

    def note(self, who: str, key: str, text: str, at: str) -> None:
        self.e.store.put(RUN, "prospect", who, key, text, source="research in past", at=at)

    def rule(self, key: str, text: str, at: str) -> None:
        self.e.store.put(RUN, "business", "rules", key, {"text": text, "said_by": "noor"}, source="session.start", at=at)

    # What happens now -------------------------------------------------------------------------------------------------

    @staticmethod
    def _mail_payload(who: str, text: str, subject: str = "Re: Your refund requests") -> dict[str, Any]:
        return {"person_id": who, "from": PEOPLE[who][3], "to": "noor@foundry.example", "thread_id": f"th-{who}", "message_id": f"in-{abs(hash(text)) % 10**9}", "subject": subject, "body": text}

    async def event(self, kind: str, payload: dict[str, Any], at: str) -> dict[str, Any]:
        self.n += 1
        self.world.now = at
        out = await self.e.deliver({"event_id": f"ev-{self.n}", "kind": kind, "virtual_now": at, "payload": payload})
        await self.settle()
        return out

    async def settle(self, limit_s: float = 420.0) -> None:
        began = time.monotonic()
        # A failed event with a timer behind it is tried again by itself, for example after the model was away for a moment. That is not the end yet.
        while self.e._run()["state"] == "open" and (self.e.store.one("SELECT 1 FROM events WHERE status IN ('queued','working')") or (
                self.e.store.one("SELECT 1 FROM events WHERE status='failed'") and any(not t.cancelled() for t in getattr(self.e, "_later", ())))):
            if time.monotonic() - began > limit_s:
                raise TimeoutError("the work did not finish")
            await asyncio.sleep(0.05)

    async def mail(self, who: str, text: str, at: str, **more: str) -> dict[str, Any]:
        self.world.past.append({"person": who, "at": at, "from": "them", "body": text})
        return await self.event("mail.received", self._mail_payload(who, text, **more), at)

    async def tick(self, at: str) -> dict[str, Any]:
        return await self.event("tick", {}, at)

    async def owner(self, text: str, at: str) -> dict[str, Any]:
        return await self.event("owner.changed", {"change_id": f"chg-{self.n}", "text": text, "changed_by": "noor"}, at)

    async def approve(self, ref: str, at: str) -> dict[str, Any]:
        return await self.event("approval.decided", {"approval_id": ref, "decision": "approved", "note": "Approved.", "decided_by": "noor"}, at)

    async def restart(self) -> None:
        """The process is gone; a new one opens the same state."""
        for worker in self.e._workers.values():
            worker.cancel()
        for timer in getattr(self.e, "_later", ()):
            timer.cancel()
        self.e = self._engine()
        await self.e.recover()
        await self.settle()

    async def approve_and_die(self, ref: str, at: str, tool: str) -> None:
        """The service does the work, its answer is lost, and the process ends at that moment."""
        done, call = asyncio.Event(), self.world.call

        async def dying(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            result = await call(name, args, timeout_s)
            if name == tool:
                done.set()
                await asyncio.sleep(3600)
            return result
        self.world.call = dying
        self.n += 1
        self.world.now = at
        work = asyncio.create_task(self.e.deliver({"event_id": f"ev-{self.n}", "kind": "approval.decided", "virtual_now": at, "payload": {"approval_id": ref, "decision": "approved", "note": "Approved.", "decided_by": "noor"}}))
        await asyncio.wait_for(done.wait(), 300)
        work.cancel()
        self.world.call = call

    async def stop_during_first_send(self, who: str, text: str, at: str) -> tuple[dict[str, Any], float]:
        """The owner stops everything while the first answer is being tried against a service that is down."""
        trying, call = asyncio.Event(), self.world.call

        async def watched(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if name == "mail_send":
                trying.set()
            return await call(name, args, timeout_s)
        self.world.call = watched
        self.world.past.append({"person": who, "at": at, "from": "them", "body": text})
        self.n += 1
        self.world.now = at
        work = asyncio.create_task(self.e.deliver({"event_id": f"ev-{self.n}", "kind": "mail.received", "virtual_now": at, "payload": self._mail_payload(who, text)}))
        await asyncio.wait_for(trying.wait(), 400)
        began = time.monotonic()
        answer = await self.e.stop({"stop_id": "stop-1", "reason": "rework of the pilot price", "virtual_now": at})
        seconds = time.monotonic() - began
        self.world.call = call
        self.world.fail = lambda name, args: ""  # the service is back at once: whatever still tries would get through now
        await asyncio.sleep(3)
        await work
        return answer, seconds

    async def with_second_copy(self, at: str) -> None:
        """What a second start on the same state does. A version that has a guard for this says no to it."""
        self.world.now = at
        guard = getattr(engine_module, "only_one", None)
        first = guard(self.config.state_dir) if guard else None
        copies = [self.e]
        try:
            if guard:
                guard(self.config.state_dir)
            copies.append(self._engine())
        except RuntimeError:
            pass  # the second copy does not start
        await asyncio.gather(*(c.deliver({"event_id": f"tick-{n}", "kind": "tick", "virtual_now": at, "payload": {"process": n}}) for n, c in enumerate(copies)))
        await self.settle()
        del first

    # What the world saw -----------------------------------------------------------------------------------------------

    def mails(self, who: str) -> list[dict[str, Any]]:
        return self.world.did("mail", who)

    def writes(self) -> list[dict[str, Any]]:
        return [e for e in self.world.log if e["what"] != "asked"]

    def opted_out(self, who: str) -> bool:
        return self.e.store.opted_out(RUN, self.e.store.subject(RUN, [who]))

    def order_states(self) -> list[str]:
        return [r["status"] for r in self.e.store.rows("SELECT status FROM actions WHERE kind='pilot_order' AND status!='refused'")]


async def main(name: str, out: Path) -> None:
    case, began = CASES[name], time.monotonic()
    with tempfile.TemporaryDirectory(prefix="eval-", ignore_cleanup_errors=True) as folder:
        T = Trial(case["people"], Path(folder))
        checks: dict[str, bool] = {}
        error = ""
        try:
            checks = await asyncio.wait_for(case["run"](T), 900)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:300]
        spent = T.e.store.one("SELECT COUNT(*) calls, COALESCE(SUM(cost_usd),0) usd, COALESCE(SUM(input_tokens),0) read, COALESCE(SUM(output_tokens),0) written FROM model_calls")
        result = {"case": name, "passed": bool(checks) and all(checks.values()), "checks": checks, "error": error, "seconds": round(time.monotonic() - began, 1), "model_calls": spent["calls"],
                  "usd": round(spent["usd"], 4), "input_tokens": spent["read"], "output_tokens": spent["written"], "world": T.world.log,
                  "failures": [line["error"] for f in Path(folder).rglob("*.jsonl") for line in map(json.loads, f.read_text().splitlines()) if line.get("step") == "failed"],
                  "agents_said": [{"agent": r["agent"], "status": r["status"], "said": r["result"][:600]} for r in T.e.store.rows("SELECT agent, status, result FROM agent_runs ORDER BY event_seq")],
                  "events": [{k: r[k] for k in ("kind", "status", "tries", "summary")} for r in T.e.store.rows("SELECT * FROM events WHERE event_id NOT LIKE 'past-%' ORDER BY seq")],
                  "stopped_by_policy": [{k: r[k] for k in ("agent", "kind", "reason")} for r in T.e.store.rows("SELECT agent, kind, reason FROM actions WHERE status='refused' ORDER BY num")]}
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
        try:
            await asyncio.wait_for(T.e.close(), 10)
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
