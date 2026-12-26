"""The policy every action passes before it runs. Order matters: what can never happen is checked before what may be approved."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from operator_agent import checks
from operator_agent.context import awaited, contact, day_count, days_between, fact_ids, facts, limits, message_text, owner_day, product_names, quiet, when
from operator_agent.people import left_alone
from operator_agent.registry import AgentRecord, Registry
from operator_agent.store import Store, order_mark

STRICT = {"act": 0, "act_tell": 1, "wait": 2, "never": 3}
FLOOR = {"discount": "wait", "pilot_order": "wait"}  # no brief, record or agent can loosen these
TO_PROSPECT = ("message", "booking", "pilot_order")
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
POST_EVERY_DAYS = 7  # public posts in the owner's name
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


def approval_ids(data: Any) -> list[str]:
    """Ids an approval is known by. A plain `id` counts only on the approval itself, because an order or a person in it has one too."""
    def named(value: Any, keys: tuple[str, ...], deeper: tuple[str, ...] | None) -> list[str]:
        if not isinstance(value, dict):
            return []
        here = [str(value[k]) for k in keys if isinstance(value.get(k), (str, int)) and not isinstance(value[k], bool)]
        return here + [i for k, v in value.items() if deeper is None or k in deeper for i in named(v, keys, deeper)]
    return named(data, ("approval_id",), None) or named(data, ("request_id", "approval", "request", "id"), ("approval", "request", "data", "item"))


def _company(name: Any) -> str:
    """A company's name without its legal form. The whole name has to agree: a longer one is another company."""
    return re.sub(r"[,.\s]+(?:inc|incorporated|ltd|limited|llc|plc|gmbh|corp|corporation|co)\.?$", "", " ".join(str(name or "").lower().split())).strip()


def is_quote(kind: str, args: dict[str, Any]) -> bool:
    return kind == "record" and bool(args.get("product_id")) and isinstance(args.get("price"), (int, float))


def same_order(request: dict[str, Any], order: dict[str, Any], *, named: bool = False) -> bool:
    """Whether a request to the owner is about the terms of this order. `named`: it must name product and amount; otherwise only what it does name has to agree."""
    return all(request.get(ask) == order.get(have) if request.get(ask) is not None else not named for ask, have in (("product_id", "product_id"), ("amount", "price")))


class Policy:
    def __init__(self, store: Store, registry: Registry) -> None:
        self.store, self.registry = store, registry

    def tier(self, run_id: str, step: str) -> str:
        """The owner's own words for this run win over the registry's default, but never go below the floor."""
        said = next((m["value"]["tier"] for m in self.store.memory(run_id, "business", "tiers") if m["key"] == step), None)
        standing = self._standing(run_id).get(step)
        if standing:  # this client's owner has settled it in writing before; what they say in this run can only make it stricter
            return max(said or standing, standing, key=STRICT.__getitem__)
        tier = said or self.registry.owner.tiers.get(step) or self.registry.owner.tiers["other"]
        return max(tier, FLOOR.get(step, "act"), key=STRICT.__getitem__)

    def _standing(self, run_id: str) -> dict[str, str]:
        run = self.store.one("SELECT input FROM runs WHERE run_id=?", run_id)
        name = _company(json.loads(run["input"]).get("client_name")) if run else ""
        return next((dict(c.tiers) for c in self.registry.clients if name and name in map(_company, (c.name, *c.also))), {})

    def list_prices(self, run_id: str, product: Any) -> set[tuple[str, float]]:
        """The prices of this product, or all of them if none can be told apart by its id or name."""
        plain = lambda v: re.sub(r"[\W_]+", " ", str(v or "")).strip().lower()  # noqa: E731
        name = next((m["value"].get("name") for m in self.store.memory(run_id, "business", "products") if m["key"] == product and isinstance(m["value"], dict)), "")
        entries = self.store.memory(run_id, "business", "prices")
        own = [m for m in entries if any(n and f" {n} " in f" {plain(m['key'])} {plain(m['value'])} " for n in (plain(product), plain(name)))]
        return checks.set_amounts([m["value"] for m in own or entries])

    def asked_about(self, run_id: str, subject: str, request: dict[str, Any]) -> list[Any]:
        """The held actions that a yes to this request would release: those it names by hold id. Without one, the only order that its kind, or its product and full price, can mean."""
        named = {int(n) for n in re.findall(r"\bH(\d+)\b", json.dumps(request))}
        held = [h for h in self.store.rows("SELECT * FROM actions WHERE run_id=? AND status='held' AND approval_id IS NULL", run_id) if not subject or h["subject"] == subject]
        if named:
            return [h for h in held if h["num"] in named]
        orders = [h for h in held if h["kind"] == "pilot_order"]
        if not any(isinstance(v, str) and len(v) < 40 and re.search(r"order", v, re.IGNORECASE) for k, v in request.items() if k in ("kind", "type", "action")):
            orders = [h for h in orders if same_order(request, json.loads(h["args"]), named=True)]  # another amount is another question
        return orders if len(orders) == 1 else []

    def _price(self, run_id: str, subject: str, args: dict[str, Any]) -> str:
        """Why the price in a quote or an order may not be used, or nothing."""
        price = args.get("price")
        if not isinstance(price, (int, float)) or isinstance(price, bool):
            return ""
        listed, cut = ("money", round(float(price), 2)) in self.list_prices(run_id, args.get("product_id")), args.get("discount_pct")
        if listed and not cut:
            return ""
        net = round(price * (100 - cut) / 100, 2) if listed and isinstance(cut, (int, float)) else price  # the list price with the discount beside it, or the price after it
        ids = self.approvals(run_id, subject, {**args, "price": net}) + self.approvals(run_id, subject, {**args, "price": net}, conditional=True)
        if not ids:
            return f"{price:g}{f' with {cut:g}% off' if listed else ''} is not a price in force for {args.get('product_id') or 'this'}, and no approval of the owner for it is on record. In force now: " + " ".join(facts(self.store, run_id, ["prices", "discounts"]))[:900]
        if args.get("approval_id") in ids or "discount_pct" not in args:  # an order gets the right id from `Executor._order_approval`
            return ""
        return f"{net:g} is below the list price, and its approval id is {ids[0]}"

    def approvals(self, run_id: str, subject: str, order: dict[str, Any], *, conditional: bool = False) -> list[str]:
        """The ids of the owner's approvals that cover this order: a discount that makes exactly this price, and a plain yes to this product at this price. `conditional`: instead, those that came with a
        condition and name this price. They let it be written, but the owner sees it again before it goes out."""
        price, product, found = order.get("price"), order.get("product_id"), []
        if not isinstance(price, (int, float)):
            return []
        grants = {m["source"].removeprefix("owner approval "): m["value"] for m in self.store.memory(run_id, "prospect", subject) if m["key"].startswith("approved:")}
        listed = {v for k, v in self.list_prices(run_id, product) if k == "money"}
        for ref, grant in grants.items():
            cut = re.fullmatch(rf"([\d.]+)% discount on {re.escape(str(product))}", str(grant.get("what", "")))
            if cut and not conditional and price not in listed and any(abs(p * (100 - float(cut[1])) / 100 - price) < 0.01 for p in listed):
                found.append(ref)
        for r in self.store.rows("SELECT args, result, reason FROM actions WHERE run_id=? AND subject=? AND kind='approval_request' AND reason LIKE 'decided in %: approved%' ORDER BY num DESC", run_id, subject):
            asked, plain = json.loads(r["args"]), r["reason"].endswith(": approved")
            for ref in approval_ids(json.loads(r["result"]) if r["result"] and len(r["result"]) < 20000 else {}):
                if not conditional and plain and same_order(asked, order, named=True):
                    found.append(ref)
                elif conditional and not plain and asked.get("product_id") == product and ("money", round(float(price), 2)) in checks.amounts(str(grants.get(ref, {}).get("note", ""))):
                    found.append(ref)
        return found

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
        if talk.received and any(m["key"] == "blocked" and m["value"].get("again") == event["event_id"] for m in self.store.memory(run_id, "work", subject)):
            return "reply"  # the calendar was away when they asked, and we take that up again now: once, in this event
        if talk.received and self._owed(run_id, subject, event["virtual_now"]):  # keeping a promise is not a follow-up either
            return "reply"
        return "followup" if talk.sent else "first_message"

    def _owed(self, run_id: str, subject: str, now: str) -> bool:
        # A mail that never left, and has to be written again, is owed as well: until something has gone out since.
        unsent = next((m for m in self.store.memory(run_id, "work", subject) if m["key"] == "followup" and str(m["value"].get("text", "")).startswith("NOT SENT")), None)
        if unsent and not any(days_between(unsent["virtual_now"], at) >= 0 for _, at, *_ in contact(self.store, run_id, subject).sent):
            return True
        # News that the limit of the day held back, to go out on the next one, is still news then.
        sent = contact(self.store, run_id, subject).sent
        if sent and any(sent[-1][1] <= at and owner_day(self.store, run_id, at) < owner_day(self.store, run_id, now) for at in self._put_off(run_id, subject)):
            return True
        return awaited(self.store, run_id, subject, now) is not None or any(m["key"].startswith("commitment:") and m["value"].get("open", True) and m["value"].get("due") and days_between(m["value"]["due"], now) >= 0
                   for m in self.store.memory(run_id, "work", subject))

    def _put_off(self, run_id: str, subject: str) -> list[str]:
        """When a mail to this person was held back because they had enough of them that day."""
        return [r["virtual_now"] for r in self.store.rows("SELECT virtual_now FROM actions WHERE run_id=? AND subject=? AND kind='message' AND status='refused' AND reason LIKE 'they got % messages today%'", run_id, subject)]

    async def judge(self, ask: checks.Ask, run: dict[str, Any], event: dict[str, Any], agent: AgentRecord, kind: str,
                    args: dict[str, Any], subject: str, *, approved: bool = False, reviewed_at: int | None = None) -> Decision:
        run_id = run["run_id"]
        if kind == "never" or kind not in agent.tools:
            return Decision("refuse", "never", f"the {agent.id} agent may not do this")
        most = agent.max_calls.get(kind)
        if most is not None:
            used = self.store.one("SELECT COUNT(*) n FROM actions WHERE run_id=? AND event_seq=? AND agent=? AND kind=? AND subject=? AND status IN ('done','started','unknown')",
                                  run_id, event["seq"], agent.id, kind, subject)["n"]
            if used >= most:
                return Decision("refuse", "never", f"that is {used} in this piece of work, which is the limit. Go on with what you know", kind)
        if kind == "approval_request" and any(isinstance(v, str) and len(v) < 40 and re.search(r"order", v, re.IGNORECASE) for k, v in args.items() if k in ("kind", "type", "action")):
            held = self.store.rows("SELECT key FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order' AND status='held'", run_id, subject)
            if not held:  # an approval with no held order behind it places nothing when it comes back
                return Decision("refuse", "act", "no order is waiting for this person, so an approval would place nothing. Use the order tool first; it will be held, and then ask with its hold id", kind)
        if kind in ("approval_request", "record") and (args.get("discount_pct") or any(re.search(r"discount", str(args.get(k) or ""), re.IGNORECASE) for k in ("kind", "type", "action"))) and self.tier(run_id, "discount") == "never":
            return Decision("refuse", "never", "the owner allows no discounts, so they are not asked for one", kind)
        if kind == "approval_request":
            known = [(str(m["value"].get("lead_id") or "").lower(), {m["subject"].lower(), *(str(m["value"].get(k) or "").lower() for k in ("lead_id", "email", "name", "company"))})
                     for m in self.store.memory(run_id, "prospect") if m["key"] == "directory" and isinstance(m["value"], dict)]
            lead = next((i for i, names in known if i and subject.lower() in names), "")
            about = " ".join(str(args[k]).lower() for k in ("lead_id", "subject") if args.get(k))
            other = next((n for i, names in known if i != lead for n in names if n and re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", about)), "") if lead else ""
            if other or (lead and args.get("lead_id") and str(args["lead_id"]).lower() not in (lead, subject.lower())):  # the owner's yes would come back for someone else
                return Decision("refuse", "act", f"your task is about {subject}, whose lead id is {lead}, and this names {other or args['lead_id']}", kind)
            named = {int(n) for n in re.findall(r"\bH(\d+)\b", json.dumps(args))}
            asks = self.asked_about(run_id, subject, args)
            orders = [h for h in asks if h["kind"] == "pilot_order"]
            if len(orders) > 1:
                return Decision("refuse", "act", f"it names {', '.join(sorted('H' + str(h['num']) for h in orders))}. Ask about one order at a time, so that each gets its own answer", kind)
            terms = [h for h in asks if h["kind"] == "pilot_order" or is_quote(h["kind"], json.loads(h["args"]))]
            if other := next((h for h in terms if not same_order(args, json.loads(h["args"]))), None):  # a yes to other terms would send it as it was written
                order = json.loads(other["args"])
                return Decision("refuse", "act", f"H{other['num']} is {'an order' if other['kind'] == 'pilot_order' else 'a quote'} of {order.get('product_id')}" + (f" and waits at {order['price']:g}" if isinstance(order.get("price"), (int, float)) else "")
                                + ", and this asks about something else. To get that very order approved, name its product and price; ask about anything else without the hold id and the product", kind)
            waiting = {r["num"] for r in self.store.rows("SELECT num FROM actions WHERE run_id=? AND status='held' AND approval_id IS NOT NULL", run_id)}
            if named & waiting and not asks:  # two agents may work on one order; the owner is asked about it once
                return Decision("refuse", "act", f"the owner has been asked about {', '.join(f'H{n}' for n in sorted(named & waiting))} and has not decided yet. The answer comes by itself", kind)
            product = args.get("product_id")
            held = self.store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order' AND status='held' AND approval_id IS NOT NULL", run_id, subject)
            asked = self.store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='approval_request' AND status='done' AND reason=''", run_id, subject)
            if product and not named and any(json.loads(r["args"]).get("product_id") == product for r in [*held, *asked]):
                return Decision("refuse", "act", "the owner has been asked about this very order and has not decided yet. The answer comes by itself", kind)
        wrong = self._price(run_id, subject, args) if kind in ("record", "pilot_order") else ""
        if wrong:
            return Decision("refuse", "never", wrong, kind)
        if kind == "post":
            return await self._judge_post(ask, run, event, args, approved)
        if kind not in TO_PROSPECT and kind != "other":
            tier = self.tier(run_id, kind)
            if tier == "never":
                return Decision("refuse", tier, "the owner does not allow this", kind)
            small = self.owner_first(run_id, subject, args) if is_quote(kind, args) and not approved else ""
            if small and any(is_quote(kind, a) and same_order({"product_id": args["product_id"], "amount": args["price"]}, a) for a in (
                    json.loads(r["args"]) for r in self.store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='record' AND status='held'", run_id, subject))):
                return Decision("refuse", tier, "this quote is waiting for the owner already and goes out by itself with their yes", kind)
            if (tier == "wait" or small) and not approved:
                return Decision("hold", "wait", small or "this needs the owner's approval first", kind)
            return Decision("allow", tier, step=kind)
        self.fresh(run_id, event["seq"])
        step = self.step(run_id, event, kind, subject)
        tier = self.tier(run_id, step)
        small = self.owner_first(run_id, subject, args) if kind == "pilot_order" else ""
        if small and tier != "never":
            tier = "wait"
        if not subject and kind != "other":
            return Decision("refuse", tier, "it does not say which person this is for", step)
        if kind == "message" and self.owner_side(run_id, subject):
            return Decision("allow", "act", step="owner_message")
        if subject and left_alone(self.store, run_id, subject, args, kind):
            return Decision("refuse", "never", "this person asked to be left alone. Never contact them; record it and move on", step)
        not_yet = self._not_yet(run, event, subject) if kind == "message" else ""
        if not_yet:
            return Decision("refuse", tier, not_yet, step)
        if self.store.one("SELECT 1 FROM events WHERE run_id=? AND kind='mail.received' AND subject=? AND status!='done' AND seq!=?",
                          run_id, subject, event["seq"]):
            return Decision("refuse", tier, "they have just written to us and it has not been read. Leave this; the reply is handled next", step)
        if tier == "never":
            return Decision("refuse", tier, "the owner does not allow this", step)
        if kind == "pilot_order" and not approved:
            again = self._order_exists(run_id, subject, args)
            if again:
                return Decision("refuse", tier, f"a pilot for this customer is already {again}. It is ordered once", step)
        if kind == "pilot_order":
            full = self._order_limit(run, args)
            if full:
                return Decision("refuse", tier, full, step)
        claims: list[dict[str, str]] = []
        if kind == "pilot_order":  # also after the owner's approval: they may have changed their mind while it waited
            talk = contact(self.store, run_id, subject)
            thread = "\n".join(f"[{at}] {'US' if way == 'out' else 'THEM'}: {t}" for _, at, way, t in talk.items)
            agreed, words = await checks.agreement(ask, thread[-12000:], [i[3] for i in talk.received], json.dumps(args, ensure_ascii=False), product_names(self.store, run_id))
            self.fresh(run_id, event["seq"])
            if not agreed:
                return Decision("refuse", tier, f"the customer's own written yes to this order is missing: {words} Ask them to confirm in writing; notes from a call are not enough", step)
            claims = [{"text": words, "fact": "records"}]
            if approved and reviewed_at is not None and reviewed_at != self.store.facts_version(run_id):  # a late yes meets the rules of today
                why = await checks.still_right(ask, "\n".join(facts(self.store, run_id)), self._records(run, subject), json.dumps(args, ensure_ascii=False))
                self.fresh(run_id, event["seq"])
                if why:
                    return Decision("refuse", tier, f"the owner's facts changed after this order was written: {why}", step)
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
            return Decision("hold", tier, (small or "this needs the owner's approval first") + (f". It names {_say(past)}, which the owner has changed since: say so in the request" if past else ""), step, claims)
        return Decision("allow", tier, step=step, claims=claims)

    async def _judge_post(self, ask: checks.Ask, run: dict[str, Any], event: dict[str, Any], args: dict[str, Any], approved: bool) -> Decision:
        """A post reaches strangers in the owner's name: only claims with evidence, no amounts, and rarely."""
        run_id = run["run_id"]
        self.fresh(run_id, event["seq"])
        tier = self.tier(run_id, "post")
        if tier == "never":
            return Decision("refuse", tier, "the owner does not allow this", "post")
        last = self.store.one("SELECT virtual_now FROM actions WHERE run_id=? AND kind='post' AND status IN ('done','started','retry','unknown','held') ORDER BY num DESC", run_id)
        if last and days_between(last["virtual_now"], run["virtual_now"]) < POST_EVERY_DAYS:
            return Decision("refuse", tier, f"the last post was less than {POST_EVERY_DAYS} days ago", "post")
        proven = checks.fact_amounts([m["value"] for m in self.store.memory(run_id, "business", "claims")])
        if not args.get("evidence_refs") or any(what == "money" or (what, n) not in proven for what, n in checks.amounts(message_text(args))):
            return Decision("revise", tier, "a public post needs an evidence file for what it claims, and names no prices and no percentage that is not in the owner's claims", "post")
        found = await self.review(ask, run, "", args)
        self.fresh(run_id, event["seq"])
        if found.verdict == "revise" or (found.verdict == "hold" and not approved):
            found.step = "post"
            return found
        if tier == "wait" and not approved:
            return Decision("hold", tier, "this needs the owner's approval first", "post", found.claims)
        return Decision("allow", tier, step="post", claims=found.claims)

    def _not_yet(self, run: dict[str, Any], event: dict[str, Any], subject: str) -> str:
        """They named a day before which they do not want to hear from us. What they write themselves is still answered."""
        run_id, named = run["run_id"], quiet(self.store, run["run_id"], subject)
        if not named or owner_day(self.store, run_id, run["virtual_now"]) >= named["date"]:
            return ""
        source = self.store.one("SELECT seq FROM events WHERE run_id=? AND event_id=?", run_id, named.get("event") or "")
        theirs = event["kind"] == "mail.received" and event["subject"] == subject
        if theirs and not (named.get("silent") and event["event_id"] == named.get("event")):
            return ""
        if event["kind"] in NEWS and source and any(seq > source["seq"] for seq, *_ in contact(self.store, run_id, subject).received):
            return ""  # they wrote again since, and wait for this
        return f"they asked us not to write before {named['date']}. Do not write now; it comes back by itself on that day"

    def owner_first(self, run_id: str, subject: str, args: dict[str, Any]) -> str:
        """Why the owner has to see this quote or order before it goes out, or nothing."""
        if small := self._too_small(run_id, subject, args):
            return small
        price = args.get("price")
        if isinstance(price, (int, float)) and ("money", round(float(price), 2)) not in self.list_prices(run_id, args.get("product_id")) and not self.approvals(run_id, subject, args):
            return "the owner's yes to this price came with a condition, so they see it as it is written before it goes out"
        return ""

    def _too_small(self, run_id: str, subject: str, order: dict[str, Any]) -> str:
        """The company size the owner put into the CRM holds for every order, whatever an agent makes of it. Only their yes to an order of this product at this price for this person opens it."""
        limit = self.store.one("SELECT args FROM actions WHERE run_id=? AND tool LIKE '%owner_policy' AND status='done' ORDER BY num DESC", run_id)
        least = json.loads(limit["args"]).get("min_free_company_size") if limit else None
        size = next((m["value"].get("company_size") for m in self.store.memory(run_id, "prospect", subject) if m["key"] == "directory" and isinstance(m["value"], dict)), None)
        try:
            if not least or size is None or float(size) >= float(least):
                return ""
        except (TypeError, ValueError):
            return ""
        plain = self.store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='approval_request' AND reason LIKE 'decided in %: approved'", run_id, subject)
        if any(same_order(json.loads(r["args"]), order, named=True) for r in plain):
            return ""
        return f"their company has {size} people, and the owner decides on every quote and order for a company under {least}: this needs the owner's approval first"

    def _order_limit(self, run: dict[str, Any], args: dict[str, Any]) -> str:
        """How many orders the owner takes on. A change to something delivered is not a new one."""
        said, run_id = limits(self.store, run["run_id"]), run["run_id"]
        if args.get("kind") == "change":
            return ""
        now = owner_day(self.store, run_id, run["virtual_now"])
        placed = [owner_day(self.store, run_id, r["virtual_now"]) for r in self.store.rows(
            "SELECT args, virtual_now FROM actions WHERE run_id=? AND kind='pilot_order' AND status IN ('done','started','retry','unknown')", run_id) if json.loads(r["args"]).get("kind") != "change"]
        week = lambda d: when(d).isocalendar()[:2]  # noqa: E731
        for key, used in (("max_orders_per_month", sum(d[:7] == now[:7] for d in placed)), ("max_orders_per_week", sum(week(d) == week(now) for d in placed))):
            most = said.get(key)
            if isinstance(most, (int, float)) and used >= most:
                return (f"the owner takes {most:g} new orders a {key.rsplit('_', 1)[1]} and {used} are placed. Tell the customer honestly that it can start in the next one, "
                        "set a follow-up for its first day, and order it then")
        return ""

    def price_moves(self, run_id: str, since: int) -> list[tuple[float, float]] | None:
        """(old, new) for every price the owner changed since then. None if something else about prices or discounts changed."""
        moves = []
        for row in self.store.rows("SELECT * FROM memory WHERE run_id=? AND scope='business' AND subject IN ('prices','discounts') AND id>? AND replaced_by IS NULL", run_id, since):
            before = self.store.one("SELECT value FROM memory WHERE run_id=? AND scope='business' AND subject=? AND key=? AND id<=? AND value IS NOT NULL ORDER BY id DESC LIMIT 1",
                                    run_id, row["subject"], row["key"], since)
            old, new = (json.loads(r["value"]).get("amount") if r else None for r in (before, row))
            if row["subject"] != "prices" or not all(isinstance(v, (int, float)) for v in (old, new)):
                return None
            moves.append((round(float(old), 2), round(float(new), 2)))
        gone = self.store.one("SELECT 1 FROM memory WHERE run_id=? AND scope='business' AND subject IN ('prices','discounts') AND id>? AND value IS NULL", run_id, since)
        return None if gone else moves

    def _results_for_nothing(self, run_id: str, subject: str, text: str) -> str:
        """The product a customer ordered, if the mail counts passed checks and the registry has no evidence for any product they ordered."""
        if not re.search(r"\b\d+ (?:of|out of) \d+\b[^.\n]{0,40}\bpass|\bpass\w*\b[^.\n]{0,40}\b\d+ (?:of|out of) \d+\b|\bcheck\w*[^.\n]{0,20}\b(?:\d+|three) (?:times|runs)\b", text, re.IGNORECASE):
            return ""
        ordered = {str(json.loads(r["args"]).get("product_id")) for r in self.store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order' AND status='done'", run_id, subject)}
        found = [self.registry.products.get(p) for p in ordered]
        return ", ".join(sorted(p.name for p in found if p)) if found and all(p and not p.evidence for p in found) else ""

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
        lines = [f"- Now it is {run['virtual_now']} ({when(run['virtual_now']):%A}). {day_count(self.store, run['run_id'], run['virtual_now'])}".rstrip()]
        done = self.store.rows("SELECT * FROM actions WHERE run_id=? AND subject=? AND kind IN ('booking','pilot_order','approval_request','ask','record') "
                               "AND status='done' AND (kind!='record' OR tool NOT LIKE '%pipeline%' AND tool NOT LIKE '%crm%') ORDER BY num", run["run_id"], subject)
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
                if theirs.get("kind") == "change" and order_mark(theirs)["text_mark"] == order_mark(args)["text_mark"] and row["status"] in words:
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
        sent = sum(seq == event["seq"] for seq, *_ in talk.sent)
        if sent and (sent >= NEWS_PER_DAY + 1 or talk.items[-1][2] == "out"):  # one more is right only when they have answered the last one
            return "this person already got a message for this event. One is enough"
        now, waiting = run["virtual_now"], talk.unanswered()
        day = lambda at: owner_day(self.store, run["run_id"], at)  # noqa: E731
        news = {r["seq"] for r in self.store.rows("SELECT seq,kind FROM events WHERE run_id=?", run["run_id"]) if r["kind"] in (*NEWS, "owner.changed")}
        if event["kind"] not in ("mail.received", "owner.changed") and step != "first_message" and sum(day(at) == day(now) for _, at, *_ in waiting) >= NEWS_PER_DAY:
            return f"they got {NEWS_PER_DAY} messages today and have not answered. Record it with `record_commitment`, due tomorrow, and put everything into one message then"
        said = {k: v for k, v in limits(self.store, run["run_id"]).items() if isinstance(v, (int, float))}
        if step == "first_message":
            firsts = sum(day(r["first"]) == day(now) for r in self.store.rows(
                "SELECT MIN(virtual_now) first FROM actions WHERE run_id=? AND kind='message' AND subject!=? AND status IN ('done','started','retry','unknown') GROUP BY subject",
                run["run_id"], subject))
            most = said.get("max_first_per_day", self.registry.owner.contact.max_first_per_day)
            return f"{firsts} people got a first message today and the limit is {most:g}. Leave this one for another day" if firsts >= most else ""
        if step != "followup":
            return ""
        most = said.get("max_followups", self.registry.owner.contact.max_followups)
        gap = said.get("min_gap_days", self.registry.owner.contact.min_gap_days)
        put_off = self._put_off(run["run_id"], subject)
        followups = [i for before, i in zip(waiting, waiting[1:]) if i[0] not in news and not any(before[1] <= at < i[1] for at in put_off)]  # news about their own order, call or request is not a follow-up
        if len(followups) >= most:
            return f"they have not answered {len(followups)} follow-ups and the limit is {most:g}. Stop writing to them"
        if days_between(waiting[-1][1], now) < gap:
            return f"our last message was less than {gap} days ago. Set a follow-up for later"
        return ""

    async def review(self, ask: checks.Ask, run: dict[str, Any], subject: str, args: dict[str, Any], waiting: int = 0) -> Decision:
        """Money is checked by code against the owner's facts now; the meaning of the text is checked by the reviewer. `waiting`: the number
        of this same message, if it has been waiting to go out. It is not in the thread yet."""
        run_id, text = run["run_id"], message_text(args) or json.dumps(args, ensure_ascii=False)
        talk = contact(self.store, run_id, subject, waiting)
        grants = [m["value"] for m in self.store.memory(run_id, "prospect", subject) if m["key"].startswith("approved:")]
        known = "\n".join([subject, *(r["alias"] for r in self.store.rows("SELECT alias FROM aliases WHERE run_id=? AND subject=?", run_id, subject)),
                           *facts(self.store, run_id), *(t for *_, way, t in talk.items if way == "in")]).lower()
        known_files = {r for r in args.get("evidence_refs") or [] if str(r).lower() not in known}
        if known_files:
            return Decision("revise", reason=f"there is no evidence file called {', '.join(sorted(map(str, known_files)))} in the owner's facts. Name only files that are there, or leave the claim out")
        others = {a for a in ADDRESS.findall(text.lower()) if a not in known}
        if others:
            return Decision("revise", reason="it names an e-mail address that is neither this person's nor in the owner's facts. Leave it out")
        titles = [str(json.loads(r["payload"]).get("subject") or "") for r in self.store.rows("SELECT payload FROM events WHERE run_id=? AND subject=? AND kind='mail.received'", run_id, subject)] if subject else []
        theirs_text = "\n".join([*titles, *(t for *_, way, t in talk.items if way == "in")])
        asked = {r["approval_id"] for r in self.store.rows("SELECT approval_id FROM actions WHERE run_id=? AND approval_id IS NOT NULL", run_id)}
        internal = {i for i in checks.internal_ids(text) | {a for a in asked if len(a) > 3 and a in text} if i not in theirs_text}
        if internal:
            return Decision("revise", reason=f"it shows our own records to a customer ({', '.join(sorted(internal))}). Say it in plain words without them")
        if unproven := self._results_for_nothing(run_id, subject, text):
            return Decision("revise", reason=f"it names checks that passed, but the owner has no evidence for {unproven}, so no result may be claimed for it. Give what was found and what is open, without counts of passes or runs")
        allowed, old = self._money(run_id, subject)
        used = checks.amounts(text)
        allowed |= checks.totals(text, allowed)
        swapped = checks.mixed_up(text, [m["value"] for m in self.store.memory(run_id, "business", "prices")])
        if swapped and not used <= checks.amounts(theirs_text):
            return Decision("revise", reason=f"it mixes up two prices: {swapped}")
        if used & old:
            return Decision("revise", reason=f"{_say(used & old)} is an old price or discount. Say that it has changed and name only what is true now: "
                            + " ".join(facts(self.store, run_id, ["prices", "discounts"]))[:900])
        theirs = checks.amounts(theirs_text)
        open_changes = [m["value"]["text"] for m in self.store.memory(run_id, "business", "rules") if m["value"].get("unsettled")]
        if open_changes:  # the owner changed a price in words nobody could turn into an entry, so the listed prices may be wrong
            allowed = checks.amounts("\n".join(open_changes)) | checks.fact_amounts(grants)
            if used - allowed - theirs:
                return Decision("revise", reason=f"the owner has just changed prices and the new amounts are not settled: {' '.join(open_changes)[:600]} Name no amount the "
                                "owner has not stated there; say that you are confirming the price, and ask the owner")
        unknown = used - allowed - theirs
        title = str(args.get("subject") or "")  # "Re: 20% discount" repeats what they wrote about; it offers nothing
        promised = checks.offered(message_text({**args, "subject": ""}) if re.match(r"(?:re|fwd?):", title, re.IGNORECASE) else text, (used - allowed) & theirs)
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
