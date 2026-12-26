"""The policy every action passes before it runs. Order matters: what can never happen is checked before what may be approved."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from operator_agent import checks
from operator_agent.context import contact, days_between, fact_ids, facts, message_text
from operator_agent.people import opted_out
from operator_agent.registry import AgentRecord, Registry
from operator_agent.store import Store

STRICT = {"act": 0, "act_tell": 1, "wait": 2, "never": 3}
FLOOR = {"discount": "wait", "pilot_order": "wait"}  # no brief, record or agent can loosen these
TO_PROSPECT = ("message", "booking", "pilot_order")
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
NEWS_PER_DAY = 2  # messages one person may get on a day without answering
NEWS = ("mail.received", "approval.decided", "delivery.updated", "call.updated")


class Superseded(RuntimeError):
    """The owner changed a fact while this work was under way: it must start again from the new facts."""


@dataclass
class Decision:
    verdict: str  # allow | hold | refuse | revise
    tier: str = "act"
    reason: str = ""
    step: str = ""  # first_message | followup | reply | booking | ...
    claims: list[dict[str, str]] = field(default_factory=list)


class Policy:
    def __init__(self, store: Store, registry: Registry) -> None:
        self.store, self.registry = store, registry

    def tier(self, run_id: str, step: str) -> str:
        """The owner's own words for this run win over the registry's default, but never go below the floor."""
        said = next((m["value"]["tier"] for m in self.store.memory(run_id, "business", "tiers") if m["key"] == step), None)
        tier = said or self.registry.owner.tiers.get(step) or self.registry.owner.tiers["other"]
        return max(tier, FLOOR.get(step, "act"), key=STRICT.__getitem__)

    def fresh(self, run_id: str, event_seq: int) -> None:
        """An owner change that has arrived but is not applied yet stops everything that would use the old facts, whether it is
        still waiting or was tried and failed."""
        if self.store.one("SELECT 1 FROM events e WHERE run_id=? AND kind='owner.changed' AND status!='done' AND seq!=? AND NOT EXISTS("
                          "SELECT 1 FROM memory m WHERE m.run_id=e.run_id AND m.scope='work' AND m.subject='owner' AND m.key='change:'||e.event_id)", run_id, event_seq):
            raise Superseded("the owner changed something")

    def step(self, run_id: str, event: dict[str, Any], kind: str, subject: str) -> str:
        if kind != "message":
            return kind
        talk = contact(self.store, run_id, subject)
        if talk.received and (not talk.unanswered() or event["kind"] in NEWS):
            return "reply"
        # Someone who holds a price that has just stopped being true is owed the new one. That is not a follow-up.
        if event["kind"] == "owner.changed" and checks.amounts("\n".join(i[3] for i in talk.sent)) & self._money(run_id, subject)[1]:
            return "reply"
        if talk.received and self._owed(run_id, subject, event["virtual_now"]):  # keeping a promise is not a follow-up either
            return "reply"
        return "followup" if talk.sent else "first_message"

    def _owed(self, run_id: str, subject: str, now: str) -> bool:
        return any(m["key"].startswith("commitment:") and m["value"].get("open", True) and m["value"].get("due") and days_between(m["value"]["due"], now) >= 0
                   for m in self.store.memory(run_id, "work", subject))

    async def judge(self, ask: checks.Ask, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord, kind: str,
                    args: dict[str, Any], subject: str, *, approved: bool = False, reviewed_at: int | None = None) -> Decision:
        run_id = run["run_id"]
        if kind == "never" or kind not in agent.tools:
            return Decision("refuse", "never", f"the {agent.id} agent may not do this")
        most = agent.max_calls.get(kind)
        if most is not None:
            used = self.store.one("SELECT COUNT(*) n FROM actions WHERE run_id=? AND event_seq=? AND agent=? AND kind=? AND subject=? AND status='done'",
                                  run_id, event["seq"], agent.id, kind, subject)["n"]
            if used >= most:
                return Decision("refuse", "never", f"that is {used} in this piece of work, which is the limit. Go on with what you know", kind)
        if kind == "approval_request" and any(isinstance(v, str) and len(v) < 40 and re.search(r"order", v, re.IGNORECASE) for k, v in args.items() if k in ("kind", "type", "action")):
            held = self.store.rows("SELECT key FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order' AND status='held'", run_id, subject)
            if not held:  # an approval with no held order behind it places nothing when it comes back
                return Decision("refuse", "act", "no order is waiting for this person, so an approval would place nothing. Use the order tool first; it will be held, and then ask with its hold id", kind)
        if kind not in TO_PROSPECT and kind != "other":
            tier = self.tier(run_id, kind)
            if tier == "never":
                return Decision("refuse", tier, "the owner does not allow this", kind)
            if tier == "wait" and not approved:
                return Decision("hold", tier, "this needs the owner's approval first", kind)
            return Decision("allow", tier, step=kind)
        self.fresh(run_id, event["seq"])
        step = self.step(run_id, event, kind, subject)
        tier = self.tier(run_id, step)
        if not subject and kind != "other":
            return Decision("refuse", tier, "it does not say which person this is for", step)
        if kind == "message" and self.owner_side(run_id, subject):
            return Decision("allow", "act", step="owner_message")
        if subject and opted_out(self.store, run_id, subject, args):
            return Decision("refuse", "never", "this person asked to be left alone. Never contact them; record it and move on", step)
        if self.store.one("SELECT 1 FROM events WHERE run_id=? AND kind='mail.received' AND subject=? AND status!='done' AND seq!=?",
                          run_id, subject, event["seq"]):
            return Decision("refuse", tier, "they have just written to us and it has not been read. Leave this; the reply is handled next", step)
        if tier == "never":
            return Decision("refuse", tier, "the owner does not allow this", step)
        if kind == "pilot_order" and not approved:
            again = self._order_exists(run_id, subject, args)
            if again:
                return Decision("refuse", tier, f"a pilot for this customer is already {again}. It is ordered once", step)
        claims: list[dict[str, str]] = []
        if kind == "pilot_order":  # also after the owner's approval: they may have changed their mind while it waited
            talk = contact(self.store, run_id, subject)
            thread = "\n".join(f"[{at}] {'US' if way == 'out' else 'THEM'}: {t}" for _, at, way, t in talk.items)
            agreed, words = await checks.agreement(ask, thread[-12000:], [i[3] for i in talk.received], json.dumps(args, ensure_ascii=False))
            self.fresh(run_id, event["seq"])
            if not agreed:
                return Decision("refuse", tier, f"the customer's own written yes to this order is missing: {words} Ask them to confirm in writing; notes from a call are not enough", step)
            claims = [{"text": words, "fact": "records"}]
        if kind == "message":
            if not approved:
                too_soon = self._too_often(run, event, subject, step)
                if too_soon:
                    return Decision("refuse", tier, too_soon, step)
            if reviewed_at is None or reviewed_at != self.store.facts_version(run_id):
                found = await self.review(ask, run, subject, args)
                self.fresh(run_id, event["seq"])  # the review took time; the owner may have spoken meanwhile
                if found.verdict == "revise" or (found.verdict == "hold" and not approved):
                    found.step = step
                    return found
                claims = found.claims
        if tier == "wait" and not approved:
            past = checks.amounts(json.dumps(args, ensure_ascii=False)) & self._money(run_id, subject)[1] if kind == "pilot_order" else set()
            return Decision("hold", tier, "this needs the owner's approval first" + (f". It names {_say(past)}, which the owner has changed since: say so in the request" if past else ""), step, claims)
        return Decision("allow", tier, step=step, claims=claims)

    def _money(self, run_id: str, subject: str) -> tuple[set[tuple[str, float]], set[tuple[str, float]]]:
        """The amounts that may be named to this person now, and those that were true once and are not any more.

        A discount approved for this person also allows the prices it leads to, but only from the list prices it was approved on."""
        lists = [m for s in ("prices", "discounts") for m in self.store.memory(run_id, "business", s)]
        now = checks.set_amounts([m["value"] for m in lists])
        was = checks.set_amounts([v for s in ("prices", "discounts") for v in self.store.replaced(run_id, "business", s)]) - now
        grants = [m for m in self.store.memory(run_id, "prospect", subject) if m["key"].startswith("approved:")] if subject else []
        cut_now: set[tuple[str, float]] = set()
        cut_was: set[tuple[str, float]] = set()
        for grant in grants:
            before = checks.set_amounts([m["value"] for m in lists if m["id"] < grant["id"]])
            for percent in [v for k, v in checks.fact_amounts([grant["value"]]) if k == "percent" and v < 100]:
                cut_now |= {("money", round(v * (100 - percent) / 100, 2)) for k, v in before if k == "money"}
                cut_was |= {("money", round(v * (100 - percent) / 100, 2)) for k, v in was if k == "money"}
        old = (was | cut_was) - now - cut_now
        live = checks.fact_amounts([m["value"] for m in self.store.memory(run_id, "business")] + [g["value"] for g in grants])
        return (live | now | cut_now) - old, old

    def _records(self, run: dict[str, Any], subject: str) -> str:
        """The date, and what is on record about calls, orders and approvals for this person."""
        lines = [f"- Now it is {run['virtual_now']} ({datetime.fromisoformat(run['virtual_now'].replace('Z', '+00:00')):%A})."]
        done = self.store.rows("SELECT * FROM actions WHERE run_id=? AND subject=? AND kind IN ('booking','pilot_order','approval_request','ask','record') "
                               "AND status='done' AND tool NOT LIKE '%pipeline%' AND tool NOT LIKE '%crm%' ORDER BY num", run["run_id"], subject)
        lines += [f"- {r['virtual_now']} we did {r['tool']}: {r['args'][:400]} -> {(r['result'] or '')[:250]}" for r in done[-25:]]
        lines += [f"- {r['virtual_now']} {r['kind']}: {r['payload'][:900]}" for r in self.store.rows(
            "SELECT * FROM events WHERE run_id=? AND subject=? AND kind IN ('call.updated','delivery.updated','approval.decided') ORDER BY seq",
            run["run_id"], subject)][-20:]
        lines += [f"- {m['virtual_now']} we read {m['key'][5:]}: {m['value']}" for m in self.store.memory(run["run_id"], "work", subject) if m["key"].startswith("read:")]
        lines += [f"- The calendar, read at {m['virtual_now']}: {m['value']}" for m in self.store.memory(run["run_id"], "work", "calendar")]
        return "\n".join(lines)

    def owner_side(self, run_id: str, subject: str) -> bool:
        people = self.store.memory(run_id, "business", "people")
        return any(subject in (m["key"].lower(), str(m["value"].get("name", "")).lower(), str(m["value"].get("email", "")).lower())
                   for m in people) and not any(self.store.memory(run_id, "prospect", subject))

    def _order_exists(self, run_id: str, subject: str, args: dict[str, Any]) -> str:
        words = {"done": "ordered", "held": "waiting for approval", "retry": "being ordered", "unknown": "unconfirmed", "started": "being ordered"}
        for row in self.store.rows("SELECT args,status FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order'", run_id, subject):
            theirs = json.loads(row["args"])
            if args.get("kind") == "change":  # a change to what was delivered is a new order, unless it is the very same one
                if theirs.get("kind") == "change" and theirs.get("request_text") == args.get("request_text") and row["status"] in words:
                    return words[row["status"]]
                continue
            if theirs.get("kind") == "change":
                continue
            other = any(args.get(k) and theirs.get(k) and args[k] != theirs[k] for k in ("product_id", "product"))
            if row["status"] in words and not other:
                return words[row["status"]]
        return ""

    def _too_often(self, run: dict[str, Any], event: dict[str, Any], subject: str, step: str) -> str:
        talk = contact(self.store, run["run_id"], subject)
        if any(seq == event["seq"] for seq, *_ in talk.sent):
            return "this person already got a message for this event. One is enough"
        now, waiting = run["virtual_now"], talk.unanswered()
        news = {r["seq"] for r in self.store.rows("SELECT seq,kind FROM events WHERE run_id=?", run["run_id"]) if r["kind"] in (*NEWS, "owner.changed")}
        if event["kind"] not in ("mail.received", "owner.changed") and step != "first_message" and sum(at[:10] == now[:10] for _, at, *_ in waiting) >= NEWS_PER_DAY:
            return f"they got {NEWS_PER_DAY} messages today and have not answered. Record it with `record_commitment`, due tomorrow, and put everything into one message then"
        said = {}
        for m in self.store.memory(run["run_id"], "business", "contact"):
            said.update({k: v for k, v in m["value"].items() if isinstance(v, (int, float))})
        if step == "first_message":
            firsts = self.store.one(
                "SELECT COUNT(*) n FROM (SELECT MIN(virtual_now) first FROM actions WHERE run_id=? AND kind='message' AND subject!=? "
                "AND status IN ('done','started','retry','unknown') GROUP BY subject) WHERE substr(first,1,10)=?", run["run_id"], subject, run["virtual_now"][:10])["n"]
            most = said.get("max_first_per_day", self.registry.owner.contact.max_first_per_day)
            return f"{firsts} people got a first message today and the limit is {most:g}. Leave this one for another day" if firsts >= most else ""
        if step != "followup":
            return ""
        most = said.get("max_followups", self.registry.owner.contact.max_followups)
        gap = said.get("min_gap_days", self.registry.owner.contact.min_gap_days)
        followups = [i for i in waiting[1:] if i[0] not in news]  # news about their own order, call or request is not a follow-up
        if len(followups) >= most:
            return f"they have not answered {len(followups)} follow-ups and the limit is {most:g}. Stop writing to them"
        if days_between(waiting[-1][1], now) < gap:
            return f"our last message was less than {gap} days ago. Set a follow-up for later"
        return ""

    async def review(self, ask: checks.Ask, run: dict[str, Any], subject: str, args: dict[str, Any]) -> Decision:
        """Money is checked by code against the owner's facts now; the meaning of the text is checked by the reviewer."""
        run_id, text = run["run_id"], message_text(args) or json.dumps(args, ensure_ascii=False)
        talk = contact(self.store, run_id, subject)
        grants = [m["value"] for m in self.store.memory(run_id, "prospect", subject) if m["key"].startswith("approved:")]
        known = "\n".join([subject, *(r["alias"] for r in self.store.rows("SELECT alias FROM aliases WHERE run_id=? AND subject=?", run_id, subject)),
                           *facts(self.store, run_id), *(t for *_, way, t in talk.items if way == "in")]).lower()
        others = {a for a in ADDRESS.findall(text.lower()) if a not in known}
        if others:
            return Decision("revise", reason="it names an e-mail address that is neither this person's nor in the owner's facts. Leave it out")
        allowed, old = self._money(run_id, subject)
        used = checks.amounts(text)
        if used & old:
            return Decision("revise", reason=f"{_say(used & old)} is an old price or discount. Say that it has changed and name only what is true now: "
                            + " ".join(facts(self.store, run_id, ["prices", "discounts"]))[:900])
        theirs = checks.amounts("\n".join(t for *_, way, t in talk.items if way == "in"))
        open_changes = [m["value"]["text"] for m in self.store.memory(run_id, "business", "rules") if m["value"].get("unsettled")]
        if open_changes:  # the owner changed a price in words nobody could turn into an entry, so the listed prices may be wrong
            allowed = checks.amounts("\n".join(open_changes)) | checks.fact_amounts(grants)
            if used - allowed - theirs:
                return Decision("revise", reason=f"the owner has just changed prices and the new amounts are not settled: {' '.join(open_changes)[:600]} Name no amount the "
                                "owner has not stated there; say that you are confirming the price, and ask the owner")
        unknown = used - allowed - theirs
        promised = checks.offered(text, (used - allowed) & theirs)
        if promised:
            return Decision("revise", reason=f"it offers {_say(promised)}, which only the prospect named. A discount or another price needs the owner's approval first. "
                            "Ask the owner, and tell the person that you are checking")
        if unknown:
            return Decision("revise", reason=f"{_say(unknown)} is not in the owner's facts. State only listed prices, or ask the owner for approval first")
        notes = f"Amounts only the prospect mentioned: {_say(used - allowed) or 'none'}. Approved for this person: {json.dumps(grants) if grants else 'nothing extra'}."
        if old:
            notes += (f" The owner has since changed these, which were true when earlier messages used them: {_say(old)}. "
                      "Saying that a price has changed is correct; the earlier message was not a mistake.")
        thread = "\n".join(f"[{at}] {'US' if way == 'out' else 'THEM'}: {t}" for _, at, way, t in talk.items[-6:])
        found = await checks.review(ask, "\n".join(facts(self.store, run_id)), self._records(run, subject), thread[-6000:], text, notes, fact_ids(self.store, run_id))
        verdict = {"ok": "allow", "revise": "revise", "owner": "hold"}[found["verdict"]]
        return Decision(verdict, "wait" if verdict == "hold" else "act", found["reason"], claims=found["claims"])


def _say(found: set[tuple[str, float]]) -> str:
    return ", ".join(f"{v:g}%" if k == "percent" else f"{v:g}" for k, v in sorted(found))
