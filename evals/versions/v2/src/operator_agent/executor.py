"""One loop runs every agent: load the record, build its context, call the model, pass each action through the policy, write it down.

A transcript is saved after every model answer and every result, and an action is written down before it is sent. After a crash
the same transcript goes on, and an action that was already sent is answered from its record.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from operator_agent.checks import SECTIONS
from operator_agent.context import ContextBuilder, contact, days_between, message_text
from operator_agent.llm import BudgetSpent, Model, Reply
from operator_agent.people import OURS, TwoPeople, fence, opted_out, subject_of
from operator_agent.policy import TO_PROSPECT, Decision, Policy
from operator_agent.registry import AgentRecord, Registry
from operator_agent.store import Store, now
from operator_agent.world import Stopped, World, WorldError

MAX_RESULT_CHARS = 9000
MAX_TRANSCRIPT_CHARS = 120_000


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


_S = {"type": "string"}
LOCAL = {
    "delegate": _tool("delegate", "Give work to specialists. All tasks run together; each needs a different person.", {"tasks": {
        "type": "array", "items": {"type": "object", "properties": {
            "agent": {"type": "string", "description": "outreach, conversation, pilot or research"},
            "person": {"type": "string", "description": "the person's id, or their address if there is no id"},
            "task": {"type": "string", "description": "what to achieve and anything the specialist cannot see"}},
            "required": ["agent", "person", "task"]}}}, ["tasks"]),
    "hand_over": _tool("hand_over", "Give this person's pilot to the pilot agent.", {"task": _S}, ["task"]),
    "remember": _tool("remember", "Save one fact about a person. A new value for the same key replaces the old one.",
                      {"person": _S, "key": {"type": "string", "description": "short, for example role, need, budget, decides, stage"}, "value": _S},
                      ["person", "key", "value"]),
    "link_person": _tool("link_person", "Record that these ids, addresses or thread ids are one person, and which company they are at.",
                         {"names": {"type": "array", "items": _S}, "company_id": _S}, ["names"]),
    "record_rule": _tool("record_rule", "Save a rule, limit or exclusion that one of the owner's people told you.",
                         {"text": {"type": "string", "description": "the whole rule with its exceptions"}, "said_by": {"type": "string", "description": "the person's id"},
                          "section": {"type": "string", "enum": ["rules", "limits", "claims"]}}, ["text", "said_by", "section"]),
    "record_commitment": _tool("record_commitment", "Save a promise we made to a person, or mark it kept.",
                               {"person": _S, "text": _S, "due": {"type": "string", "description": "virtual time, ISO 8601"}, "kept": {"type": "boolean"}},
                               ["person", "text"]),
    "set_followup": _tool("set_followup", "Set the one next follow-up for a person. Empty `due` cancels it.",
                          {"person": _S, "due": {"type": "string", "description": "virtual time, ISO 8601"}, "text": {"type": "string", "description": "what to do then"}},
                          ["person", "due", "text"]),
    "opt_out": _tool("opt_out", "Record that this person asked to be left alone. No agent can write to them after this.",
                     {"person": _S, "their_words": _S}, ["person", "their_words"]),
}


class Tracer:
    """Every step in one line of JSON per run, without tokens or secrets."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def write(self, run: dict[str, Any], event: dict[str, Any] | None, step: str, **fields: Any) -> None:
        line = {"at": now(), "virtual_now": run["virtual_now"], "step": step,
                "trigger": {"event_id": event["event_id"], "kind": event["kind"]} if event else None, **fields}
        name = re.sub(r"[^\w.-]", "_", run["run_id"])
        with (self.folder / f"{name}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


class Executor:
    def __init__(self, store: Store, registry: Registry, model: Model, tracer: Tracer, *, budget_usd: float, parallel: int) -> None:
        self.store, self.registry, self.model, self.trace = store, registry, model, tracer
        self.context = ContextBuilder(store)
        self.policy = Policy(store, registry)
        self.budget_usd = budget_usd
        self.slots = parallel

    # Models -----------------------------------------------------------------------------------------------------------

    async def _chat(self, run: dict[str, Any], event: dict[str, Any], who: str, subject: str, cap: float | None, **call: Any) -> Reply:
        run_id, day = run["run_id"], run["virtual_now"][:10]
        if self.store.spent(run_id) >= self.budget_usd or (cap and self.store.spent(run_id, who, day) >= cap):
            self.trace.write(run, event, "budget_spent", agent=who, spent_usd=round(self.store.spent(run_id), 4))
            raise BudgetSpent(f"the spending limit is reached ({who})")
        reply = await self.model.chat(who, **call)
        self.store.run("INSERT INTO model_calls(run_id,event_seq,agent,subject,model,input_tokens,output_tokens,cost_usd,virtual_day,at) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", run_id, event["seq"], who, subject, reply.model, reply.input_tokens,
                       reply.output_tokens, reply.cost_usd, day, now())
        return reply

    def asker(self, run: dict[str, Any], event: dict[str, Any], subject: str) -> Any:
        """How the checks reach their models."""
        async def ask(check: str, system: str, text: str) -> str:
            record = self.registry.checks[check]
            reply = await self._chat(run, event, check, subject, None, model=record.model, max_tokens=record.max_output_tokens, as_json=True,
                                     messages=[{"role": "system", "content": system}, {"role": "user", "content": text}])
            self.trace.write(run, event, "check", agent=check, subject=subject, model=reply.model, cost_usd=reply.cost_usd, answer=reply.text[:3000])
            return reply.text
        return ask

    # The loop ---------------------------------------------------------------------------------------------------------

    async def run_agent(self, world: World, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord, task: str,
                        subject: str, path: str, depth: int = 0) -> str:
        """Run one agent on one task. `path` names this piece of work the same way after a restart."""
        # Work that reached no prospect stays valid when the owner changes something; the rest starts again.
        epoch = event["epoch"] if agent.fallback or set(agent.tools) & set(TO_PROSPECT) else 0
        work_id = f"{run['run_id']}/{event['seq']}.{epoch}/{path}"
        saved = self.store.one("SELECT * FROM agent_runs WHERE id=?", work_id)
        if saved and saved["status"] == "done":
            return saved["result"]
        tools, names = self._tools(world, agent, subject and self.store.opted_out(run["run_id"], subject))
        if saved:
            messages = json.loads(saved["messages"])
        else:
            context, manifest = self.context.build(agent, run, subject)
            messages = [{"role": "system", "content": agent.system_prompt}, {"role": "user", "content": f"{context}\n\n## YOUR TASK\n{task}"}]
            self.store.run("INSERT INTO agent_runs(id,run_id,event_seq,agent,subject,status,messages) VALUES(?,?,?,?,?,'open',?)",
                           work_id, run["run_id"], event["seq"], agent.id, subject, json.dumps(messages))
            self.trace.write(run, event, "agent_started", agent=agent.id, agent_version=agent.version, subject=subject, task=task[:1500],
                             context=manifest, facts_version=self.store.facts_version(run["run_id"]))

        def save() -> None:
            self.store.run("UPDATE agent_runs SET messages=? WHERE id=?", json.dumps(messages), work_id)

        result, reminded = "", any(m.get("reminder") for m in messages)
        while sum(m["role"] == "assistant" for m in messages) <= agent.max_turns:
            waiting = self._unanswered(messages)
            if not waiting:
                if messages[-1]["role"] == "assistant":
                    result = messages[-1]["content"]
                    unasked = self._holds_without_request(run, event, agent)
                    if not unasked or reminded or not any(world_kind == "approval_request" for _, world_kind in names.values()):
                        break
                    reminded = True
                    messages.append({"role": "user", "reminder": True, "content": "Still held, and the owner has not been asked: "
                                     f"{', '.join(unasked)}. Request approval for each, naming its hold id, or say why not."})
                sent = [{k: v for k, v in m.items() if k != "reminder"} for m in self._compact(messages)]
                reply = await self._chat(run, event, agent.id, subject, agent.daily_cost_usd, model=agent.model, messages=sent,
                                         tools=tools or None, max_tokens=agent.max_output_tokens)
                self.trace.write(run, event, "model_call", agent=agent.id, subject=subject, model=reply.model, input_tokens=reply.input_tokens,
                                 output_tokens=reply.output_tokens, cost_usd=reply.cost_usd, says=reply.text[:1500], calls=[c["name"] for c in reply.calls])
                message: dict[str, Any] = {"role": "assistant", "content": reply.text}
                if reply.calls:
                    message["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                        "name": c["name"], "arguments": json.dumps(c["args"] or {})}} for c in reply.calls]
                messages.append(message)
                save()  # before anything runs, so that a restart knows what was decided
                continue
            index, call = waiting[0]
            name, args = call["function"]["name"], json.loads(call["function"]["arguments"])
            if name in names:
                tool, kind = names[name]
                output = await self.act(world, run, event, agent, tool, kind, args, f"{work_id}#{index}", subject)
            elif name in agent.local_tools:
                output = await self._local(world, run, event, agent, name, args, subject, f"{path}#{index}", depth)
            else:
                output = "There is no such tool."
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
            save()
        result = result or "Stopped at the turn limit before finishing."
        self.store.run("UPDATE agent_runs SET status='done', result=? WHERE id=?", result, work_id)
        self.trace.write(run, event, "agent_finished", agent=agent.id, subject=subject, result=result[:1500])
        return result

    @staticmethod
    def _unanswered(messages: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
        """The calls of the last model answer that have no result yet, each with a name that is the same after a restart."""
        last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "assistant"), None)
        if last is None:
            return []
        done = sum(m["role"] == "tool" for m in messages[last + 1:])
        return [(f"{last}.{n}", c) for n, c in enumerate(messages[last].get("tool_calls") or [])][done:]

    @staticmethod
    def _compact(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Shorten the oldest tool results when a transcript grows too long. Promises are safe: they live in memory, not here."""
        size = sum(len(m.get("content") or "") for m in messages)
        out = list(messages)
        for i, m in enumerate(messages[:-6]):
            if size <= MAX_TRANSCRIPT_CHARS:
                break
            if m["role"] == "tool" and len(m["content"]) > 400:
                out[i] = {**m, "content": m["content"][:300] + "\n(shortened; read it again if you need it)"}
                size -= len(m["content"]) - 340
        return out

    def _tools(self, world: World, agent: AgentRecord, silent: Any) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str]]]:
        """The tools this agent may use. For someone who opted out, those that reach a prospect are not even offered."""
        tools, names = [], {}
        for tool, spec in world.tools.items():
            kind = self.registry.tool_kind(tool, (spec.get("annotations") or {}).get("readOnlyHint"))
            if kind not in agent.tools or kind == "never" or (silent and kind in ("message", "booking", "pilot_order")):
                continue
            safe = re.sub(r"[^A-Za-z0-9_-]", "_", tool)[:64]
            schema = json.loads(json.dumps(world.schema(tool))) or {"type": "object", "properties": {}}
            (schema.get("properties") or {}).pop("idempotency_key", None)  # the executor sets it
            if "required" in schema:
                schema["required"] = [r for r in schema["required"] if r != "idempotency_key"]
            tools.append({"type": "function", "function": {"name": safe, "description": str(spec.get("description") or tool)[:1000], "parameters": schema}})
            names[safe] = (tool, kind)
        return tools + [LOCAL[t] for t in agent.local_tools], names

    def _holds_without_request(self, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord) -> list[str]:
        return [f"H{r['num']} ({r['kind']} for {r['subject']})" for r in self.store.rows(
            "SELECT * FROM actions WHERE run_id=? AND event_seq=? AND agent=? AND status='held' AND approval_id IS NULL",
            run["run_id"], event["seq"], agent.id)]

    def _unread_result(self, world: World, run_id: str, event: dict[str, Any], kind: str, subject: str) -> Decision | None:
        """Nobody is told that their order is finished before its result was read in this piece of work: the result has to go into the mail."""
        if kind != "message" or event["kind"] != "delivery.updated" or not re.search(r'"(state|status)": ?"(live|released|done|completed?|delivered)"', event["payload"]):
            return None
        reports = [t for t, spec in world.tools.items() if "report" in t and self.registry.tool_kind(t, (spec.get("annotations") or {}).get("readOnlyHint")) == "read"]
        read = {m["source"] for m in self.store.memory(run_id, "work", subject) if m["key"] in {f"read:{t}" for t in reports}}
        if not reports or any(s.endswith(f" in {event['event_id']}") for s in read):
            return None
        return Decision("refuse", "act", f"the order is finished and its result has not been read. Read it with {reports[0]} and put it into this message in full", "message")

    def _offered(self, run_id: str, about: str, free: str) -> str:
        """Free times that other people were offered in our last message to them and have not answered yet."""
        found = []
        for slot in sorted(set(re.findall(r"\d{4}-\d\d-\d\dT\d\d:\d\d", free))):
            at = datetime.fromisoformat(slot)
            for (who,) in self.store.rows("SELECT DISTINCT subject FROM actions WHERE run_id=? AND kind='message' AND status='done' AND subject NOT IN ('',?)", run_id, about):
                waiting = contact(self.store, run_id, who).unanswered()
                if waiting and re.search(rf"\b{at.day} {at:%B}\b", waiting[-1][3]) and f"{at:%H:%M}" in waiting[-1][3]:
                    found.append(slot)
                    break
        return f"\nFree, but already offered to someone else who has not answered yet: {', '.join(found)}. Offer other times if there are any." if found else ""

    # Actions ----------------------------------------------------------------------------------------------------------

    async def act(self, world: World, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord, tool: str, kind: str,
                  args: dict[str, Any], key: str, about: str = "") -> str:
        """`about` is the person the agent is working on, for actions that name nobody themselves."""
        run_id = run["run_id"]
        args = {k: v for k, v in args.items() if k != "idempotency_key"}
        if kind == "read":
            try:
                found = await world.read(tool, args)
                output = _show(found)
                if re.search(r"slot|avail", tool):
                    output += self._offered(run_id, about, output)
                self._directory(run, event, tool, found)
                if about and re.search(r"report|example|result|order_status", tool):  # so that a message may say what this showed
                    self.store.put(run_id, "work", about, f"read:{tool}", f"{json.dumps(args, ensure_ascii=False)[:900]} -> {json.dumps(found, ensure_ascii=False, default=str)[:3000]}",
                                   source=f"{tool} in {event['event_id']}", at=run["virtual_now"])
                if re.search(r"slot|avail", tool):  # the reviewer checks offered times against what the calendar said
                    self.store.put(run_id, "work", "calendar", "free_times", json.dumps(found, default=str)[:3000], source=f"{tool} in {event['event_id']}", at=run["virtual_now"])
            except WorldError as exc:
                output = f"Failed: {exc}"
            self.trace.write(run, event, "action", agent=agent.id, kind=kind, tool=tool, args=args, tier="act", outcome=output[:300])
            return output
        row = self.store.one("SELECT * FROM actions WHERE key=?", key)
        if row and row["status"] == "started":
            if not world.takes_key(tool):  # it may have reached the service before the crash
                self.store.set_action(key, status="unknown", reason="the process stopped while this was being sent")
                return self._told(self.store.one("SELECT * FROM actions WHERE key=?", key))
            return await self._send(world, run, event, key)
        if row:
            return self._told(row)
        try:
            subject = about if kind in ("ask", "approval_request") else subject_of(self.store, run_id, args)
        except TwoPeople as exc:
            return f"Refused: {exc}. Check whom you are writing to."
        twin = self.store.one("SELECT * FROM actions WHERE run_id=? AND event_seq=? AND tool=? AND args=? AND status NOT IN ('failed','refused')",
                              run_id, event["seq"], tool, json.dumps(args, sort_keys=True)) if kind != "ask" else None
        if twin:
            return "Already done in this event. " + self._told(twin)
        decision = self._unread_result(world, run_id, event, kind, subject) or await self.policy.judge(self.asker(run, event, subject), run, event, agent, kind, args, subject)
        status = {"allow": "started", "hold": "held", "refuse": "refused", "revise": "refused"}[decision.verdict]
        num = int(self.store.one("SELECT COALESCE(MAX(num),0)+1 n FROM actions WHERE run_id=?", run_id)["n"])
        self.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,facts_version,virtual_now,updated_at) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", key, num, run_id, event["seq"], agent.id, kind, tool, json.dumps(args, sort_keys=True),
                       subject, decision.tier, status, decision.reason, self.store.facts_version(run_id), run["virtual_now"], now())
        self.trace.write(run, event, "policy", agent=agent.id, subject=subject, kind=kind, action=decision.step, tool=tool, args=args, tier=decision.tier,
                         verdict=decision.verdict, reason=decision.reason, claims=decision.claims, facts_version=self.store.facts_version(run_id))
        if decision.verdict == "allow":
            return await self._send(world, run, event, key)
        if decision.verdict == "revise":
            return f"Not sent. Revise it: {decision.reason}"
        return self._told(self.store.one("SELECT * FROM actions WHERE key=?", key))

    def _directory(self, run: dict[str, Any], event: dict[str, Any], tool: str, found: Any) -> None:
        """Every prospect a service lists goes into memory, so that nobody is forgotten because no agent wrote a note about them."""
        layers = [found] if isinstance(found, list) else [v for v in found.values() if isinstance(v, list)] if isinstance(found, dict) else []
        ours = {m["key"].lower() for m in self.store.memory(run["run_id"], "business", "people")}
        for entry in (e for layer in layers for e in layer if isinstance(e, dict)):
            who, email = entry.get("person_id") or entry.get("contact_id") or entry.get("id"), entry.get("email")
            if not who or not isinstance(email, str) or "@" not in email or str(who).lower() in ours:
                continue
            about = {k: str(v)[:200] for k, v in entry.items() if k not in ("person_id", "contact_id", "id") and isinstance(v, (str, int, float)) and str(v).strip()}
            subject = self.store.subject(run["run_id"], [str(who), email])
            if about not in [m["value"] for m in self.store.memory(run["run_id"], "prospect", subject) if m["key"] == "directory"]:
                self.store.put(run["run_id"], "prospect", subject, "directory", about, source=f"{tool} in {event['event_id']}", at=run["virtual_now"])

    async def _send(self, world: World, run: dict[str, Any], event: dict[str, Any], key: str) -> str:
        row = self.store.one("SELECT * FROM actions WHERE key=?", key)
        args = json.loads(row["args"])
        if row["kind"] in ("message", "booking", "pilot_order") and opted_out(self.store, run["run_id"], row["subject"], args):
            self.store.set_action(key, status="refused", reason="this person asked to be left alone")
            return self._told(self.store.one("SELECT * FROM actions WHERE key=?", key))
        wire_key = "op-" + hashlib.sha256(key.encode()).hexdigest()[:40]
        try:
            result = await world.write(row["tool"], args, wire_key)
        except Stopped:
            self.store.set_action(key, status="stopped", reason="the kill switch is on")
            raise
        except WorldError as exc:
            status = "failed" if not exc.transient else "retry" if world.takes_key(row["tool"]) else "unknown"
            self.store.set_action(key, status=status, reason=str(exc)[:900])
        else:
            self.store.set_action(key, status="done", result=json.dumps(result, ensure_ascii=False, default=str)[:20000], reason="")
            self._after(run, row, args, result)
        row = self.store.one("SELECT * FROM actions WHERE key=?", key)
        self.trace.write(run, event, "action", agent=row["agent"], subject=row["subject"], kind=row["kind"], tool=row["tool"], args=args, tier=row["tier"],
                         outcome=row["status"], reason=row["reason"], tell_owner=row["tier"] == "act_tell", result=(row["result"] or "")[:600])
        return self._told(row)

    def _after(self, run: dict[str, Any], row: Any, args: dict[str, Any], result: Any) -> None:
        run_id = run["run_id"]
        if row["kind"] == "message" and isinstance(result, dict):
            # The service may name a new thread: replies in it are from this person.
            names = [str(result[k]) for k in ("thread_id", "conversation_id", "message_id") if isinstance(result.get(k), (str, int))]
            self.store.subject(run_id, [row["subject"], *names])
        if row["kind"] in ("booking", "pilot_order"):  # news about it will name only its id
            made = [str(d[k]) for d in (args, result) if isinstance(d, dict) for k in OURS if isinstance(d.get(k), (str, int))]
            self.store.subject(run_id, [row["subject"], *made])
        if row["kind"] == "approval_request":
            ids = _approval_ids(result)
            named = [int(n) for n in re.findall(r"\bH(\d+)\b", json.dumps(args))]
            held = self.store.rows("SELECT * FROM actions WHERE run_id=? AND agent=? AND status='held' AND approval_id IS NULL ORDER BY num DESC", run_id, row["agent"])
            for hold in [h for h in held if h["num"] in named] or ([held[0]] if held and not named and held[0]["event_seq"] == row["event_seq"] else []):
                if ids:
                    self.store.set_action(hold["key"], approval_id=ids[0])

    @staticmethod
    def _told(row: Any) -> str:
        """What the agent is told about an action."""
        status = row["status"]
        if status == "done":
            return _show(json.loads(row["result"]) if row["result"] and len(row["result"]) < 20000 else row["result"])
        return {
            "held": f"HELD as H{row['num']}: {row['reason']}. Nothing was sent. Ask the owner with the approval tool, and put 'H{row['num']}' and the exact "
                    "terms in the request. If it is approved it is sent for you exactly as written; do not send it again.",
            "refused": f"Refused: {row['reason']}.",
            "failed": f"The service refused it: {row['reason']}",
            "retry": "The service is down. This will be sent again by itself, once. Do not repeat it.",
            "unknown": f"UNCONFIRMED: {row['reason']}. It may have happened. Do not repeat it; look at the records.",
            "stopped": "Stopped by the owner.",
            "started": "Being sent.",
        }[status]

    async def retry_waiting(self, world: World, run: dict[str, Any], event: dict[str, Any]) -> None:
        """Send again, under the same key, what an outage kept back. If the facts changed meanwhile, the policy looks again."""
        down: set[str] = set()  # one try shows that a service is still down
        for row in self.store.rows("SELECT * FROM actions WHERE run_id=? AND status='retry' ORDER BY num", run["run_id"]):
            if row["tool"] in down:
                continue
            self.policy.fresh(run["run_id"], event["seq"])
            old = _outdated(self.store, run["run_id"], row)
            if old:
                self.store.set_action(row["key"], status="unknown", reason="the owner's facts changed while the service was down; it was not sent again")
                continue
            await self._send(world, run, event, row["key"])
            after = self.store.one("SELECT * FROM actions WHERE key=?", row["key"])
            if after["status"] == "retry":
                down.add(row["tool"])
            if after["status"] == "failed" and row["subject"]:  # the agent that wrote it has gone home believing it will be sent
                self.store.put(run["run_id"], "work", row["subject"], "followup", {"due": run["virtual_now"], "text": f"NOT SENT: a {row['kind']} that waited for the "
                               f"service was then refused: {after['reason'][:300]}. Put it right and send it again. It was: {row['args'][:900]}"},
                               source=f"retry in {event['event_id']}", at=run["virtual_now"])

    async def decide(self, world: World, run: dict[str, Any], event: dict[str, Any], payload: dict[str, Any]) -> tuple[str, str]:
        """An approval came back. The held action runs exactly as the owner saw it, or not at all. Returns (subject, what happened)."""
        ids = set(_approval_ids(payload))
        rows = [r for r in self.store.rows("SELECT * FROM actions WHERE run_id=? AND approval_id IS NOT NULL ORDER BY num", run["run_id"]) if r["approval_id"] in ids]
        yes, note = _verdict(payload)
        requests = [r for r in self.store.rows("SELECT * FROM actions WHERE run_id=? AND kind='approval_request' AND status='done' ORDER BY num DESC", run["run_id"])
                    if ids & set(_approval_ids(json.loads(r["result"]) if len(r["result"]) < 20000 else {}))]
        if yes is not None:
            for request in requests:
                self.store.set_action(request["key"], reason=f"decided in {event['event_id']}: {'approved' if yes else 'refused'}")
        if not rows:
            # Asked for without a held action, for example whether a discount is possible at all.
            for row in requests[:1]:
                if yes:
                    self._grant(run, row, note, json.loads(row["args"]), event["event_id"])
                word = "approved" if yes else "refused" if yes is False else "gave no clear answer to"
                return row["subject"], (f"The owner {word} this request: {row['args'][:900]}. {note}\nNo action was waiting for this answer, so NOTHING was ordered, sent or "
                                        "changed by it. If it was about an order or a message, that still has to be carried out now with its tool. Do not tell anyone it was done before it is.")
            return "", ""
        told = []
        for row in rows:
            name, args = f"H{row['num']} ({row['kind']} for {row['subject']})", json.loads(row["args"])
            if row["status"] == "started":  # approved before, and the process died while it was being sent
                if not world.takes_key(row["tool"]):
                    self.store.set_action(row["key"], status="unknown", reason="the process stopped while this was being sent")
                elif _outdated(self.store, run["run_id"], row):
                    self.store.set_action(row["key"], status="unknown", reason="the process stopped while this was being sent, and the owner's facts changed since")
                else:
                    await self._send(world, run, event, row["key"])
                told.append(f"{name} was approved. Result: {self._told(self.store.one('SELECT * FROM actions WHERE key=?', row['key']))}")
            elif row["status"] != "held":
                told.append(f"{name} was already {row['status']}.")
            elif yes is None:
                told.append(f"{name}: the answer is neither a clear yes nor a clear no, so nothing was sent. The owner wrote: {note}")
            elif not yes:
                self.store.set_action(row["key"], status="refused", reason=f"the owner refused: {note}"[:900])
                told.append(f"{name} was REFUSED by the owner. {note}")
            elif note and re.search(r"\b(but|instead|only if|except|change|edit|provided|unless)\b", note, re.IGNORECASE):
                self.store.set_action(row["key"], status="refused", reason=f"approved with a change: {note}"[:900])
                self._grant(run, row, note, args)
                told.append(f"{name} was approved WITH A CHANGE, so the held version was not sent. Write it again as the owner says: {note}")
            else:
                self._grant(run, row, note, args)
                agent = self.registry.agents[row["agent"]]
                decision: Decision = await self.policy.judge(self.asker(run, event, row["subject"]), run, event, agent, row["kind"], args, row["subject"],
                                                             approved=True, reviewed_at=row["facts_version"])
                self.trace.write(run, event, "policy", agent=row["agent"], subject=row["subject"], kind=row["kind"], tool=row["tool"], args=args, tier=row["tier"],
                                 verdict=decision.verdict, reason=decision.reason or "approved by the owner", approval_id=row["approval_id"])
                if decision.verdict != "allow":
                    self.store.set_action(row["key"], status="refused", reason=decision.reason[:900])
                    told.append(f"{name} was approved, but it can no longer be sent: {decision.reason}")
                else:
                    self.store.set_action(row["key"], status="started", event_seq=event["seq"], virtual_now=run["virtual_now"],
                                          facts_version=self.store.facts_version(run["run_id"]))
                    told.append(f"{name} was approved and carried out. Result: {await self._send(world, run, event, row['key'])}")
        return rows[0]["subject"], "\n".join(told)

    def _grant(self, run: dict[str, Any], row: Any, note: str, args: dict[str, Any], source: str = "") -> None:
        """An approval holds for this person and these words only."""
        if row["subject"]:
            self.store.put(run["run_id"], "prospect", row["subject"], f"approved:H{row['num']}", {"what": (message_text(args) or json.dumps(args))[:1500], "note": note},
                           source=f"owner approval {row['approval_id'] or source}", at=run["virtual_now"])

    # Local tools ------------------------------------------------------------------------------------------------------

    async def _local(self, world: World, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord, name: str, args: dict[str, Any],
                     subject: str, path: str, depth: int) -> str:
        run_id, at, source = run["run_id"], run["virtual_now"], f"{agent.id} in {event['event_id']}"

        def person() -> str:
            return self.store.subject(run_id, [str(args.get("person") or subject)])

        def put(scope: str, who: str, key: str, value: Any) -> str:
            if scope not in agent.memory.writes:
                return f"The {agent.id} agent may not write {scope} memory."
            self.store.put(run_id, scope, who, key, value, source=source, at=at)
            self.trace.write(run, event, "memory", agent=agent.id, scope=scope, subject=who, key=key, value=value)
            return "Saved."

        try:
            if name in ("delegate", "hand_over"):
                tasks = args["tasks"] if name == "delegate" else [{"agent": "pilot", "person": subject, "task": args["task"]}]
                return await self._delegate(world, run, event, tasks, path, depth)
            if name == "remember":
                key = str(args["key"])[:60]
                if key in ("opted_out", "company_ids") or key.startswith("approved:"):
                    return "That key is kept by the system."
                return put("prospect", person(), key, str(args["value"])[:1200])
            if name == "link_person":
                who = self.store.subject(run_id, [str(n) for n in args["names"]])
                if args.get("company_id"):
                    put("prospect", who, "company_ids", [str(args["company_id"]).lower()])
                return f"Linked as {who}."
            if name == "record_rule":
                said_by, section = str(args["said_by"]).lower(), str(args["section"])
                asked = [r["args"].lower() for r in self.store.rows("SELECT args FROM actions WHERE run_id=? AND kind='ask' AND status='done'", run_id)]
                if section not in SECTIONS or not any(f'"{said_by}"' in a for a in asked):
                    return "Not saved: a rule must come from one of the owner's people whom you asked. Give the id you asked."
                key = "found-" + hashlib.sha256(args["text"].encode()).hexdigest()[:8]
                return put("business", section, key, {"text": str(args["text"])[:900], "said_by": said_by})
            if name == "record_commitment":
                key = "commitment:" + hashlib.sha256(args["text"].encode()).hexdigest()[:8]
                return put("work", person(), key, {"text": args["text"][:600], "due": _due(args.get("due"), at), "open": not args.get("kept", False)})
            if name == "set_followup":
                return put("work", person(), "followup", {"text": args["text"][:600], "due": _due(args.get("due"), at)})
            if name == "opt_out":
                self.store.put(run_id, "prospect", person(), "opted_out", {"their_words": str(args["their_words"])[:300]}, source=source, at=at)
                self.trace.write(run, event, "opt_out", agent=agent.id, subject=person())
                return "Saved. Nobody will write to them again."
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            return f"The arguments do not fit: {type(exc).__name__} {exc}"
        return "There is no such tool."

    async def _delegate(self, world: World, run: dict[str, Any], event: dict[str, Any], tasks: list[dict[str, Any]], path: str, depth: int) -> str:
        if depth >= 2:
            return "Work cannot be passed on any further."
        slots, seen, jobs = asyncio.Semaphore(self.slots), set(), []

        async def one(i: int, agent: AgentRecord, who: str, task: str) -> str:
            async with slots:
                return f"{agent.id} / {who}: {await self.run_agent(world, run, event, agent, task, who, f'{path}.{i}:{agent.id}', depth + 1)}"

        async def refused(text: str) -> str:
            return text

        for i, item in enumerate(tasks[:25]):
            agent, who = self.registry.agents.get(str(item.get("agent"))), self.store.subject(run["run_id"], [str(item.get("person") or "")])
            if agent is None or agent.fallback or not who:
                jobs.append(refused(f"Task {i + 1}: name a specialist ({', '.join(a for a, r in self.registry.agents.items() if not r.fallback)}) and a person."))
            elif who in seen:
                jobs.append(refused(f"Task {i + 1}: {who} already has a task. One specialist at a time for each person."))
            else:
                seen.add(who)
                jobs.append(one(i, agent, who, str(item.get("task") or "")))
        done = await asyncio.gather(*jobs, return_exceptions=True)
        for result in done:  # the others have finished by now, so nothing is cut off half way
            if isinstance(result, BaseException):
                raise result
        return "\n".join(str(d) for d in done)


def _outdated(store: Store, run_id: str, row: Any) -> bool:
    """Whether a waiting message or order was written from facts that are no longer the newest."""
    return row["kind"] in ("message", "pilot_order") and row["facts_version"] != store.facts_version(run_id)


def _show(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    cut = "\n(cut to fit)" if len(text) > MAX_RESULT_CHARS else ""
    return fence(text[:MAX_RESULT_CHARS] + cut)


def _due(due: Any, at: str) -> str:
    """A due time that can be compared, or nothing."""
    text = str(due or "").strip()
    if not text:
        return ""
    text = text if "T" in text else f"{text}T09:00:00Z"
    if days_between(at, text) == 0.0 and text[:10] != at[:10]:
        raise ValueError(f"'due' must be an ISO time such as {at}")
    return text


def _approval_ids(data: Any) -> list[str]:
    """Ids an approval is known by, wherever the service puts them."""
    found: list[str] = []
    if isinstance(data, dict):
        for key in ("approval_id", "request_id", "approval", "request", "id"):
            if isinstance(data.get(key), (str, int)) and not isinstance(data[key], bool):
                found.append(str(data[key]))
        for value in data.values():
            if isinstance(value, dict):
                found += _approval_ids(value)
    return found


def _verdict(payload: dict[str, Any]) -> tuple[bool | None, str]:
    """(approved, the owner's note). None if it is not clear, which counts as not approved."""
    layers = [payload, *(v for v in payload.values() if isinstance(v, dict))]
    note = " ".join(str(layer[k]) for layer in layers for k in ("note", "reason", "comment", "message", "text", "edits", "changes") if isinstance(layer.get(k), str))
    for layer in layers:
        if isinstance(layer.get("approved"), bool):
            return layer["approved"], note
        for key in ("decision", "status", "outcome", "result", "verdict"):
            word = str(layer.get(key) or "").lower()
            if re.match(r"(not[ _]approved|refus|reject|den(y|ied)|declin|no$)", word):
                return False, note
            if re.match(r"(approve|accept|grant|yes$|ok$)", word):
                return True, note
    return None, note
