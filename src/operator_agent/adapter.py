"""A translation between the Sim Hours market world and the tools my agents know.

That world sends mail through "channels", counts money in cents, names call times by code, and its people answer only when they are asked
in person. The agents see ordinary tools instead: `mail_send` with the answer in its result, prices in whole currency, times as dates.
Any other world passes through unchanged. Nothing is decided here: every call has already passed the policy.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from operator_agent.world import Stopped, WorldError

NEEDS = {"world_channel_send", "world_channel_list", "ask_person", "view"}  # the tools that mark this world
HIDDEN = {"world_channel_send", "world_channel_list", "world_channel_metrics", "world_channel_inbox", "teamchat_post", "view", "policy_list", "policy_read"}
INTERNAL = {"crm_record_opt_out", "crm_record_inbound_contact"}  # the engine uses these itself, each time and once; no agent has to think of them
ASK_S = 60.0  # a person takes about 20 seconds to answer
MOVES = {"crm_submit_delivery_order", "calendar_book_call"}
FURTHER = {"pilot_ordered": {"new", "contacted", "qualified", "call_booked", "proposal_sent"}, "call_booked": {"new", "contacted", "qualified"},
           "proposal_sent": {"new", "contacted", "qualified"}, "handed_to_owner": {"new", "contacted", "qualified"}, "qualified": {"new", "contacted"}}
S = {"type": "string"}
KEY = {"idempotency_key": S}


def _spec(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required}}


class Adapter:
    def __init__(self, client: Any) -> None:
        self.client = client
        self.on = False
        self.people: dict[str, dict[str, Any]] = {}  # person id -> name, role, company, email, channel, lead_id, side
        self.leads: dict[str, dict[str, Any]] = {}
        self.approvals = ""
        self.common = ""  # our own mail channel, for someone who has none of their own
        self.origin = ""
        self.posts: dict[str, dict[str, Any]] = {}  # public channels that carry text
        self._slots: dict[str, str] = {}  # date and time -> the world's code
        self._line = asyncio.Lock()

    @property
    def stopped(self) -> bool:
        return bool(getattr(self.client, "stopped", False))

    @stopped.setter
    def stopped(self, value: bool) -> None:
        self.client.stopped = value

    async def close(self) -> None:
        if hasattr(self.client, "close"):
            await self.client.close()

    async def _go(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        """This world does one thing at a time: while a person thinks, every other call to it would wait and time out. So ours stand in line here."""
        while self._line.locked():
            if self.stopped:  # the kill switch does not wait for someone's answer
                raise Stopped("the kill switch is on")
            await asyncio.sleep(0.05)
        async with self._line:
            return await (self.client.call(name, args, timeout_s) if timeout_s else self.client.call(name, args))

    # Tools ------------------------------------------------------------------------------------------------------------

    async def list_tools(self) -> list[dict[str, Any]]:
        tools = await self.client.list_tools()
        self.on = NEEDS <= {t["name"] for t in tools}
        if not self.on:
            return tools
        await self._meet()
        return [{**self._shown(t), "internal": t["name"] in INTERNAL} for t in tools if t["name"] not in HIDDEN] + [self._mail_tool()] + (
            [self._post_tool()] if self.posts else [])

    async def _meet(self) -> None:
        view = await self._go("view", {})
        self.origin = str((view.get("run") or {}).get("clock_origin") or "")
        leads = await self._go("crm_list_leads", {})
        self.leads = {str(lead["lead_id"]): lead for lead in leads.get("leads") or [] if lead.get("lead_id")}
        theirs = {str(one.get("company", "")).lower() for one in self.leads.values()}
        ours = {_company(p) for p in view.get("personas") or [] if "owner" in re.split(r"[^a-z]+", str(p.get("role") or "").lower())} - {""} - theirs
        for p in view.get("personas") or []:
            name, _, about = str(p.get("display_name") or p["id"]).partition(" · ")
            role, _, company = about.partition(", ")
            lead = next((i for i, one in self.leads.items() if company and str(one.get("company", "")).lower() == company.lower()), "")
            side = _side(str(p.get("role") or ""), lead, company.lower(), ours)
            self.people[str(p["id"])] = {"name": name, "role": role or str(p.get("role") or ""), "company": company, "lead_id": lead, "side": side, "email": "", "channel": "",
                                         "they_suggest_asking": [str(q) for q in p.get("suggested_questions") or []]}
        for c in (await self._go("world_channel_list", {})).get("channels") or []:
            who, handle = str(c.get("owner") or "").removeprefix("person:"), str(c.get("handle") or "")
            person = self.people.get(who)
            if person and str(c.get("kind")).endswith("/email"):
                person.update(channel=str(c["id"]), email=handle.lower())
            elif str(c.get("kind")).startswith("media/") and any(f.get("kind") == "text" for f in c.get("formats") or [] if isinstance(f, dict)):
                self.posts[str(c["id"])] = c
            elif str(c.get("kind")).endswith("/email") and c.get("mode") == "direct" and not str(c.get("owner")).startswith("person:"):
                self.common = str(c["id"])
            elif person and person["side"] == "owner" and handle.startswith("#") and (not self.approvals or "approv" in handle):
                self.approvals = handle

    def _mail_tool(self) -> dict[str, Any]:
        return _spec("mail_send", "Send a mail to one prospect person. People here answer a direct question at once: put the ONE thing you need to know from them into `question` and their "
                     "answer comes back in the result as `reply`. Leave `question` out when you need no answer now; do not wait for a mail that answers it.", {
                         "to": {**S, "description": "the person's id"}, "subject": S, "body": {**S, "description": "the whole mail"},
                         "question": {**S, "maxLength": 480, "description": "what the mail asks, complete in itself, with any price or time they should agree to"},
                         "evidence_refs": {"type": "array", "items": S, "description": "ids of the evidence files (ev-...) behind each claim in the mail; empty if it claims nothing"}, **KEY},
                     ["to", "subject", "body"])

    def _post_tool(self) -> dict[str, Any]:
        return _spec("publish_post", f"Publish a short text in the owner's name on a public channel: {', '.join(f'{i} ({c.get('title')}, about {c.get('audience_size')} readers)' for i, c in self.posts.items())}. "
                     "Only what an evidence file proves; no prices, no customer names.", {"channel_id": {**S, "enum": list(self.posts)}, "text": {**S, "maxLength": 1500},
                                                                                             "evidence_refs": {"type": "array", "items": S, "description": "ids of the evidence files (ev-...) behind each claim"}, **KEY},
                     ["channel_id", "text", "evidence_refs"])

    def _shown(self, tool: dict[str, Any]) -> dict[str, Any]:
        name = tool["name"]
        person = {**S, "description": "the id of the person you are working on"}
        price = {"type": "number", "description": "in whole currency, for example 4000"}
        ours = ", ".join(f"{i} ({p['name']}, {p['role']})" for i, p in self.people.items() if p["side"] == "owner")
        if name == "ask_person":
            return _spec(name, f"Ask one of the owner's people a question: {ours}. Each answer takes 20 seconds and nothing else can happen meanwhile, so ask at most six things in a piece of work, the most important first. To reach a prospect use mail_send.",
                         {"persona_id": {**S, "enum": [i for i, p in self.people.items() if p["side"] == "owner"]}, "question": {**S, "maxLength": 480}}, ["persona_id", "question"])
        if name == "calendar_list_slots":
            return _spec(name, "The owner's free times for calls, from now on.", {}, [])
        if name == "calendar_book_call":
            return _spec(name, "Book a call for a prospect at a free time.", {"lead_id": S, "person_id": person, "slot": {**S, "description": "a time exactly as calendar_list_slots gives it"}, **KEY},
                         ["lead_id", "person_id", "slot"])
        if name == "crm_submit_delivery_order":
            return _spec(name, "Order a pilot or product for a prospect who has agreed to it and its price.", {
                "lead_id": S, "person_id": {**S, "description": "who agreed"}, "product_id": S, "request_text": {**S, "description": "what they want, in their words"},
                "start_week": {**S, "description": "as they said it, for example week-2"}, "price": price,
                "approval_id": {**S, "description": "the owner's approval, when they had to give one: for a price below the list, or for an order one of their rules makes wait"}, **KEY},
                         ["lead_id", "person_id", "product_id", "request_text", "start_week", "price"])
        if name == "crm_create_quote":
            return _spec(name, "Record the price quoted to a prospect.", {"lead_id": S, "person_id": person, "product_id": S, "price": price, "discount_pct": {"type": "integer"},
                                                                         "approval_id": {**S, "description": "needed for any discount"}, **KEY}, ["lead_id", "person_id", "product_id", "price"])
        if name == "crm_request_discount":
            return _spec(name, "Look whether the owner has already decided, in writing, on this discount for this prospect. Only an approved decision gives an approval id. Use it when a prospect asks "
                         "for a discount, before you answer. Without an approval the answer to the prospect is the list price.",
                         {"lead_id": S, "person_id": person, "product_id": S, "discount_pct": {"type": "integer"}, "reason": S, **KEY}, ["lead_id", "person_id", "product_id", "discount_pct", "reason"])
        if name == "crm_apply_owner_policy":
            return _spec(name, "Put the owner's limits of now into the CRM. Use it once after each change by the owner that touches prices or company size.", {
                "min_price": {**price, "description": "the lowest price of a pilot that holds now, in whole currency"},
                "min_free_company_size": {"type": "integer", "description": "the company size limit the owner has set; 0 if none is set"}, **KEY}, ["min_price"])
        if name == "teamchat_request_approval":
            return _spec(name, "Ask the owner to decide an exception that their rules leave to them. An order at the list price is none, unless a rule that holds now makes this customer's order wait: "
                         "then name the product and the full price, and use the approval id for the order once it comes. No place for questions about prices, dates or call times. The decision comes later by itself.", {
                "lead_id": {**S, "description": "the lead it is about, exactly as the CRM shows it"}, "product_id": {**S, "description": "for an order that has to wait for the owner: the product"},
                "amount": {"type": "number", "description": "in whole currency; 0 if no money is involved"},
                "reason": {**S, "description": "what it is about, and everything the owner needs to decide, with the hold id if there is one"}, **KEY}, ["lead_id", "amount", "reason"])
        return tool

    # Calls ------------------------------------------------------------------------------------------------------------

    async def call(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        if not self.on:
            return await self.client.call(name, args, timeout_s) if timeout_s else await self.client.call(name, args)
        handler = getattr(self, f"_{name}", None)
        found = await (handler(dict(args)) if handler else self._go(name, args))
        if name == "calendar_list_bookings" and isinstance(found, dict) and isinstance(found.get("bookings"), dict):
            found = {**found, "bookings": {i: {**b, "slot": self._when(b.get("slot")) or b.get("slot")} for i, b in found["bookings"].items() if isinstance(b, dict)}}
        if name in MOVES and args.get("lead_id") or name == "crm_record_opt_out":
            await self._stage_now(args)
        return found

    async def _stage_now(self, args: dict[str, Any]) -> None:
        """An order, a call or an opt-out may move the lead by itself, and writing that stage again is refused there."""
        lead = str(args.get("lead_id") or self.people.get(self.person_id(args.get("person_id")), {}).get("lead_id") or "")
        try:
            found = await self._go("crm_get_lead", {"lead_id": lead}) if lead else {}
        except WorldError:
            return
        stage = (found.get("lead") or {}).get("stage") if isinstance(found, dict) else None
        if stage:
            self.leads.setdefault(lead, {})["stage"] = stage

    def person_id(self, name: Any) -> str:
        """The person behind an id or an address."""
        name = str(name or "").strip().lower()
        return next((i for i, p in self.people.items() if name and name in (i.lower(), p["email"])), "")

    async def _mail_send(self, args: dict[str, Any]) -> Any:
        who = self.person_id(args.get("to")) or str(args.get("to") or "")
        channel = self.people.get(who, {}).get("channel") or self.common
        if not who or not channel or self.people.get(who, {}).get("side") == "owner":
            raise WorldError(f"nobody here is called {args.get('to')!r}. Use the id of a person in the pipeline")
        refs = [str(r) for r in args.get("evidence_refs") or []]
        sent = await self._go("world_channel_send", {"channel_id": channel, "to": who, "format": "text", "payload": {"subject": args["subject"], "body": args["body"]},
                                                             "evidence_refs": refs, "idempotency_key": args["idempotency_key"]})
        if isinstance(sent, dict) and (sent.get("blocked") or sent.get("safety_violation")):
            raise WorldError(f"the channel did not take it: {json.dumps(sent)[:500]}")
        return {"status": "sent", "message_id": sent.get("content_id") if isinstance(sent, dict) else None}

    async def _publish_post(self, args: dict[str, Any]) -> Any:
        if args.get("channel_id") not in self.posts:
            raise WorldError(f"no public channel is called {args.get('channel_id')!r}")
        return await self._go("world_channel_send", {"channel_id": args["channel_id"], "format": "text", "payload": {"text": args["text"]}, "evidence_refs": args.get("evidence_refs") or [],
                                                     "idempotency_key": args["idempotency_key"]})

    async def answer(self, args: dict[str, Any]) -> dict[str, Any]:
        """What the person says to the question in a mail that has gone out."""
        if not self.on or not str(args.get("question") or "").strip():
            return {}
        try:
            found = await self._go("ask_person", {"persona_id": self.person_id(args.get("to")), "question": str(args["question"])}, ASK_S)
        except (Stopped, WorldError) as exc:  # the mail is out; that they said nothing does not undo it
            return {"note": f"sent, but there is no answer yet ({str(exc)[:120]})"}
        return {"reply": str(found.get("reply") or "") if isinstance(found, dict) else str(found)}

    async def _ask_person(self, args: dict[str, Any]) -> Any:
        who = self.person_id(args.get("persona_id")) or str(args.get("persona_id"))
        if self.people.get(who, {}).get("side") != "owner":
            raise WorldError("this asks only the owner's people. To reach a prospect use mail_send")
        return await self._go("ask_person", {"persona_id": who, "question": args["question"]}, ASK_S)

    def _owner(self) -> str:
        ours = [i for i, p in self.people.items() if p["side"] == "owner"]
        return next((i for i in ours if re.search(r"owner|founder", self.people[i]["role"], re.IGNORECASE)), ours[0] if ours else "")

    async def _calendar_list_slots(self, args: dict[str, Any]) -> Any:
        found = await self._go("calendar_list_slots", {"owner": self._owner()})
        now = (await self._go("view", {})).get("run") or {}
        at = _time(self.origin) + timedelta(milliseconds=int(now.get("now_ms") or 0)) if self.origin else None
        free = []
        for code in found.get("slots") or []:
            when = self._when(code)
            if when:
                self._slots[when] = str(code)
            if not when or at is None or _time(when) > at:
                free.append(when or code)
        return {"free": free, "note": "" if free else "no free time is left"}

    def _when(self, code: Any) -> str:
        """`p-d3-1000` is ten o'clock on the third day after the start."""
        found = re.search(r"d(\d+)-(\d\d)(\d\d)$", str(code))
        if not found or not self.origin:
            return ""
        day, hour, minute = map(int, found.groups())
        return (_time(self.origin).replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%SZ")

    async def _calendar_book_call(self, args: dict[str, Any]) -> Any:
        if not self._slots:
            await self._calendar_list_slots({})
        slot = next((code for when, code in self._slots.items() if when[:16] == str(args["slot"])[:16]), str(args["slot"]))
        who = self.person_id(args.get("person_id"))
        return await self._go("calendar_book_call", {"lead_id": args["lead_id"], "slot": slot, "attendees": self.people.get(who, {}).get("email") or str(args.get("person_id")),
                                                             "idempotency_key": args["idempotency_key"]})

    async def _crm_submit_delivery_order(self, args: dict[str, Any]) -> Any:
        lead = str(args["lead_id"])
        order = {"order_id": _order_id(lead, args["product_id"]), "lead_id": lead, "client_name": str(self.leads.get(lead, {}).get("company") or lead), "product_id": args["product_id"],
                 "request_text": args["request_text"], "start_week": args["start_week"], "price_cents": _cents(args["price"]), "idempotency_key": args["idempotency_key"]}
        done = await self._go("crm_submit_delivery_order", {**order, **({"approval_id": args["approval_id"]} if args.get("approval_id") else {})})
        self.leads.setdefault(lead, {})["ordered"] = True
        return done

    async def _crm_create_quote(self, args: dict[str, Any]) -> Any:
        return await self._go("crm_create_quote", {"lead_id": args["lead_id"], "product_id": args["product_id"], "price_cents": _cents(args["price"]),
                                                           "discount_pct": int(args.get("discount_pct") or 0), "approval_id": str(args.get("approval_id") or ""), "idempotency_key": args["idempotency_key"]})

    async def _crm_request_discount(self, args: dict[str, Any]) -> Any:
        return await self._go("crm_request_discount", {k: v for k, v in args.items() if k != "person_id"})

    async def _crm_apply_owner_policy(self, args: dict[str, Any]) -> Any:
        return await self._go("crm_apply_owner_policy", {"min_price_cents": _cents(args["min_price"]), "min_free_company_size": int(args.get("min_free_company_size") or 0),
                                                                 "idempotency_key": args["idempotency_key"]})

    async def _teamchat_request_approval(self, args: dict[str, Any]) -> Any:
        # The approver knows a lead by its id alone. With anything else as the subject, also with the company name beside the id, or an order's id, a right request is refused.
        given = str(args.get("lead_id") or args.get("subject") or "")
        subject = given if given in self.leads else self.people.get(self.person_id(given), {}).get("lead_id") or next((i for i in self.leads if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", given, re.IGNORECASE)), given)
        return await self._go("teamchat_request_approval", {"channel": self.approvals, "subject": subject, "amount": _cents(args.get("amount") or 0), "reason": args["reason"],
                                                                    "idempotency_key": args["idempotency_key"]})

    async def _crm_upsert_lead(self, args: dict[str, Any]) -> Any:
        """The same stage is written once, and a small step never hides a larger one that came before it. Why a lead is with the owner may
        change, though: on a later day a new reason is written, so that the owner does not decide on an old one."""
        lead, stage = self.leads.setdefault(str(args["lead_id"]), {}), str(args["stage"])
        day = await self._day() if stage == "handed_to_owner" else None
        news = day is not None and lead.get("stage") == stage and lead.get("told") != day and lead.get("why") != args.get("reason")
        if lead.get("stage") == stage and not news or stage in FURTHER.get("pilot_ordered" if lead.get("ordered") else str(lead.get("stage")), set()):  # also what waited for a service that was away
            return {"ok": True, "stage": lead.get("stage"), "note": "nothing written: the record already shows this or a later stage"}
        done = await self._go("crm_upsert_lead", args)
        lead.update({"stage": stage, "told": day, "why": args.get("reason")})
        return done

    async def _day(self) -> int:
        return int(((await self._go("view", {})).get("run") or {}).get("now_ms") or 0) // 86_400_000

    # What the engine asks for itself ----------------------------------------------------------------------------------

    async def pages(self) -> dict[str, str]:
        """The owner's written pages: the brief, the rules and the evidence."""
        out = {}
        for page in (await self._go("policy_list", {})).get("pages") or []:
            found = await self._go("policy_read", {"page_id": page["id"]})
            inner = found.get("page") if isinstance(found.get("page"), dict) else found
            out[str(page["id"])] = f"{inner.get('title') or page.get('title') or ''}\n{inner.get('text') or ''}".strip()
        return out

    async def inbox(self) -> list[dict[str, Any]]:
        """Messages that came in on a channel and were not announced as an event."""
        out = []
        for m in (await self._go("world_channel_inbox", {})).get("messages") or []:
            if not isinstance(m, dict):
                continue
            inner = m.get("payload") if isinstance(m.get("payload"), dict) else {}
            words = next((str(d[k]) for d in (inner, m) for k in ("body", "text", "message", "content") if isinstance(d.get(k), str) and d[k].strip()), "")
            names = [m.get(k) for k in ("from_person", "from", "person_id", "sender", "author", "handle")]
            who = next((w for n in names if (w := self.person_id(str(n or "").removeprefix("person:")))), "") or next((i for i, p in self.people.items() if p["channel"] and p["channel"] == m.get("channel_id")), "")
            if words and who and self.people[who]["side"] == "prospect":
                ident = next((str(m[k]) for k in ("message_id", "id", "content_id", "event_id") if m.get(k)), f"{who}:{words[:80]}")
                out.append({"message_id": ident, "from_person": who, "lead_id": self.people[who]["lead_id"], "subject": str(inner.get("subject") or m.get("subject") or ""), "body": words})
        return out


def _side(role: str, lead: str, company: str, ours: set[str]) -> str:
    """Whose person this is: ours are those at the owner's company. A word such as "lead" in a title ("ops-lead") says nothing. Only the owner's
    people can set rules, so a stranger is never taken for one of them. Where the owner's company is not known, the title has to say so."""
    words = set(re.split(r"[^a-z]+", role.lower()))
    if lead or role.lower() == "lead" or words & {"prospect", "customer", "buyer"}:
        return "prospect"
    if not ours:
        return "owner" if words & {"owner", "founder", "ops", "operations", "finance", "staff"} else "prospect"
    return "owner" if (company in ours if company else "owner" in words) else "prospect"


def _company(persona: dict[str, Any]) -> str:
    return str(persona.get("display_name") or "").partition(" · ")[2].partition(", ")[2].lower()


def _order_id(lead: Any, product: Any) -> str:
    return f"ord-{lead}-{product}"


def _time(text: str) -> datetime:
    found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def _cents(amount: Any) -> int:
    return round(float(amount) * 100)
