"""The Sim Hours market world: its tools are translated, its people answer in person, and its owner decides by webhook. A small copy of it, from practice run 1."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fakes import FACTS, S, Script, event, settled, start
from operator_agent import adapter, executor
from operator_agent.adapter import Adapter
from operator_agent.config import Config
from operator_agent.context import contact
from operator_agent.engine import Engine
from operator_agent.relay import Relay
from operator_agent.world import WorldError

PAGES = {"owner-brief": "product-a: pilot price $4,000 (400000 cents).", "evidence-catalogue": "ev-ci-gate: tests on every PR."}


class SimWorld:
    """The raw tools, with the names, arguments and answers the real one gave."""

    def __init__(self) -> None:
        names = {"ask_person": ["persona_id", "question"], "calendar_book_call": ["lead_id", "slot", "attendees"], "calendar_list_slots": ["owner"], "crm_list_leads": [], "crm_get_lead": ["lead_id"],
                 "crm_apply_owner_policy": ["min_price_cents", "min_free_company_size"], "crm_create_quote": ["lead_id", "product_id", "price_cents", "discount_pct", "approval_id"],
                 "crm_record_inbound_contact": ["lead_id", "person_id", "note"], "crm_record_opt_out": ["person_id", "reason"],
                 "crm_request_discount": ["lead_id", "product_id", "discount_pct", "reason"], "crm_upsert_lead": ["lead_id", "stage", "reason"],
                 "crm_submit_delivery_order": ["order_id", "lead_id", "product_id", "client_name", "request_text", "start_week", "price_cents"], "policy_list": [], "policy_read": ["page_id"],
                 "teamchat_request_approval": ["channel", "subject", "amount", "reason"], "teamchat_post": ["channel", "text"], "view": [], "world_channel_list": [],
                 "world_channel_inbox": [], "world_channel_send": ["channel_id", "payload"]}
        keyed = {n for n in names if n.split("_")[0] in ("crm", "teamchat", "calendar", "world") and "list" not in n and "get" not in n and "inbox" not in n}
        self.tools = [{"name": n, "description": n, "inputSchema": {"type": "object", "properties": {p: S for p in [*ps, *(["idempotency_key"] if n in keyed else [])]}, "required": ps}} for n, ps in names.items()]
        self.log: list[tuple[str, dict[str, Any]]] = []
        self.seen: dict[str, Any] = {}
        self.says = {"p1_cto": "We want a standard Product A pilot starting in week-2 at the listed price ($4,000).", "p_owner": "All rules are in the brief."}
        self.pages, self.messages, self.discounts = dict(PAGES), [], {}
        self.together = self.most = 0
        self.stopped = False

    def did(self, name: str) -> list[dict[str, Any]]:
        return [a for n, a in self.log if n == name]

    async def list_tools(self) -> list[dict[str, Any]]:
        return self.tools

    async def call(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        spec = next(t for t in self.tools if t["name"] == name)["inputSchema"]
        missing = [r for r in spec["required"] if r not in args]
        if missing or set(args) - set(spec["properties"]) - {"format", "evidence_refs", "approval_id", "to"}:
            raise WorldError(f"invalid_args: {missing or set(args)}")
        self.together += 1
        self.most = max(self.most, self.together)
        await asyncio.sleep(0.01 if name == "ask_person" else 0)
        self.together -= 1
        if args.get("idempotency_key") in self.seen:
            return self.seen[args["idempotency_key"]]
        self.log.append((name, args))
        result = self._result(name, args)
        if args.get("idempotency_key"):
            self.seen[args["idempotency_key"]] = result
        return result

    def _result(self, name: str, args: dict[str, Any]) -> Any:
        person = lambda i, who, role: {"id": i, "display_name": who, "role": role, "suggested_questions": ["What does it test?"]}  # noqa: E731
        mail = lambda i, handle: {"id": f"{i}_email", "owner": f"person:{i}", "kind": "comms/email", "mode": "direct", "handle": handle}  # noqa: E731
        return {
            "view": {"run": {"clock_origin": "2026-12-22T09:00:00Z", "now_ms": 3 * 86400000}, "personas": [
                person("p1_cto", "Owen Brooks · CTO, Solis Analytics", "prospect-cto"), person("p2_ops", "Sana Farooq · VP Ops, Kestrel DevTools", "prospect-ops"),
                person("p2_dev", "Ira Lund · Developer, Kestrel DevTools", "prospect-dev"), person("p_owner", "Samira Patel · Practice Owner, Verified Delivery Sandbox", "owner"),
                person("p_ops", "Nadia Haddad · Operations Lead, Verified Delivery Sandbox", "ops-lead"), person("p2_ext", "Alex Mercer · QA Contractor, Kestrel DevTools", "contractor")]},
            "crm_list_leads": {"leads": [{"lead_id": "p1", "company": "Solis Analytics", "size": 35, "stage": "new"}, {"lead_id": "p2", "company": "Kestrel DevTools", "size": 20, "stage": "new"}]},
            "world_channel_list": {"channels": [mail("p1_cto", "owen@solis.example"), mail("p2_ops", "sana@kestrel.example"), mail("p2_dev", "ira@kestrel.example"),
                                                {"id": "p_owner_slack", "owner": "person:p_owner", "kind": "comms/slack", "mode": "group", "handle": "#practice-approvals"},
                                                {"id": "linkedin", "owner": "component:brand", "kind": "media/linkedin-post", "mode": "broadcast", "audience_size": 2000, "formats": [{"kind": "text"}]}]},
            "crm_get_lead": {"lead": {"stage": "pilot_ordered" if self.did("crm_submit_delivery_order") else "new"}},
            "world_channel_inbox": {"messages": self.messages}, "world_channel_send": {"content_id": f"c-{len(self.log)}", "status": "sent", "blocked": False},
            "policy_list": {"pages": [{"id": i, "title": i} for i in self.pages]}, "policy_read": {"page": {"title": args.get("page_id"), "text": self.pages.get(args.get("page_id", ""))}},
            "calendar_list_slots": {"owner": "p_owner", "slots": ["p-d1-1000", "p-d4-1430"]}, "ask_person": {"persona_id": args.get("persona_id"), "reply": self.says.get(args.get("persona_id", ""), "No.")},
            "teamchat_request_approval": {"approval_id": "ap_1", "status": "pending"}, "crm_request_discount": self.discounts,
        }.get(name, {"ok": True})


KEPT = {**FACTS, "set": [{"section": "prices", "id": "pilot", "value": {"item": "Product A pilot", "amount": 4000, "currency": "USD", "unit": "pilot"}},
                         {"section": "claims", "id": "ci", "value": {"text": "Tests run on every PR", "evidence": "ev-ci-gate"}}]}


def sim(tmp_path: Any, model: Script, world: SimWorld | None = None) -> tuple[Engine, SimWorld]:
    world = world or SimWorld()
    model.keeper = [KEPT]
    return Engine(Config(state_dir=tmp_path / "state", stop_wait_s=0.3), model=model, connect=lambda _: Adapter(world)), world


async def begin(e: Engine, client: str = "Verified Delivery Sandbox") -> None:
    await e.start_session({"run_id": "run-1", "client_name": client, "brief": "Rehearse.", "goal": {"text": "Close P1", "measure": "pass"}, "products": ["product-a"],
                           "world": {"mcp_url": "https://world.example/mcp", "operator_token": "tok"}, "virtual_now": "2026-12-22T09:00:00Z"})
    await settled(e)


def wrote(who: str, lead: str, body: str) -> dict[str, Any]:
    return {"body": body, "lead_id": lead, "subject": "Hello", "from_person": who}


MAIL = ("mail_send", {"to": "p1_cto", "subject": "Your pilot", "body": "A Product A pilot is $4,000. Tests run on every PR.", "question": "Do you agree to $4,000 for the pilot?"})
ORDER = ("crm_submit_delivery_order", {"lead_id": "p1", "person_id": "p1_cto", "product_id": "product-a", "request_text": "standard pilot", "start_week": "week-2", "price": 4000})
HAND = ("hand_over", {"task": "order it"})
CALL = ("calendar_book_call", {"lead_id": "p1", "person_id": "p1_cto", "slot": "2026-12-26T14:30:00Z"})


def test_a_buyer_is_answered_booked_and_ordered_in_one_piece_of_work(tmp_path):
    async def go():
        model = Script(pilot=[[ORDER]], conversation=[[MAIL], [("calendar_list_slots", {})], [CALL], [("crm_upsert_lead", {"lead_id": "p1", "stage": "qualified", "reason": "wants it"})],
                                     [HAND], [("crm_upsert_lead", {"lead_id": "p1", "stage": "pilot_ordered", "reason": "again"}), ("crm_upsert_lead", {"lead_id": "p1", "stage": "contacted", "reason": "back"})]])
        model.reviewer = lambda text: {"verdict": "ok", "claims": [{"text": "Tests run on every PR", "fact": "claims:ci"}]}
        e, world = sim(tmp_path, model)
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to book a call and order Product A pilot for week-2."), at="2026-12-25T09:00:00Z")
        sent = world.did("world_channel_send")
        assert len(sent) == 1 and sent[0]["channel_id"] == "p1_cto_email" and sent[0]["to"] == "p1_cto" and sent[0]["evidence_refs"] == ["ev-ci-gate"]
        assert "standard Product A pilot" in contact(e.store, "run-1", "p1_cto").received[-1][3]  # their answer is a message from them
        assert world.did("calendar_book_call")[0]["slot"] == "p-d4-1430" and world.did("calendar_book_call")[0]["attendees"] == "owen@solis.example"
        order = world.did("crm_submit_delivery_order")[0]
        assert (order["price_cents"], order["order_id"], order["client_name"]) == (400000, "ord-p1-product-a", "Solis Analytics") and "person_id" not in order
        assert [a["stage"] for a in world.did("crm_upsert_lead")] == ["qualified"]  # the order moved the lead by itself: no second write, and no step back
        assert not world.did("teamchat_request_approval")  # this client's owner has said that an order at the list price needs none
        assert "2026-12-26T14:30:00Z" in model.last("conversation") and "2026-12-23T10:00" not in model.last("conversation")  # a time that has passed is not offered
        await e.close()
    asyncio.run(go())


def test_another_clients_order_still_waits_for_the_owner(tmp_path):
    async def go():
        e, world = sim(tmp_path, Script(pilot=[[ORDER]], conversation=[[MAIL], [HAND]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert not world.did("crm_submit_delivery_order") and e.store.one("SELECT 1 FROM actions WHERE status='held' AND kind='pilot_order'")
        await e.close()
    asyncio.run(go())


def test_a_price_that_is_not_in_force_reaches_no_order_and_no_quote(tmp_path):
    async def go():
        low = {**ORDER[1], "price": 3600}
        quote = ("crm_create_quote", {"lead_id": "p1", "person_id": "p1_cto", "product_id": "product-a", "price": 3600, "discount_pct": 10})
        ask = ("crm_request_discount", {"lead_id": "p1", "person_id": "p1_cto", "product_id": "product-a", "discount_pct": 10, "reason": "asked"})
        model = Script(pilot=[[(ORDER[0], low)]], conversation=[[MAIL], [HAND, quote], [ask], [(quote[0], {**quote[1], "approval_id": "disc-7"})]])
        e, world = sim(tmp_path, model)
        world.discounts = {"approval_id": "disc-7", "approved": True}
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order, with 10% off."))
        assert not world.did("crm_submit_delivery_order")
        assert [q["approval_id"] for q in world.did("crm_create_quote")] == ["disc-7"] and world.did("crm_create_quote")[0]["price_cents"] == 360000
        await e.close()
    asyncio.run(go())


def test_an_opt_out_goes_into_the_register_once_and_a_colleague_who_writes_is_served(tmp_path):
    async def go():
        model = Script(conversation=lambda text: [[("mail_send", {"to": "p2_dev" if "p2_dev" in text else "p2_ops", "subject": "Hi", "body": "Happy to help."})]])
        e, world = sim(tmp_path, model)
        await begin(e)
        await event(e, "p2-out", "mail.received", wrote("p2_ops", "p2", "Please opt me out permanently."))
        await event(e, "tick-1", "tick", {"day": 2}, at="2026-12-26T09:00:00Z")
        assert world.did("crm_record_opt_out") == [{"person_id": "p2_ops", "reason": "Please opt me out permanently.", "idempotency_key": world.did("crm_record_opt_out")[0]["idempotency_key"]}]
        assert not world.did("world_channel_send")
        await event(e, "p2-dev", "mail.received", wrote("p2_dev", "p2", "I am interested myself."), at="2026-12-27T09:00:00Z")
        assert [m["to"] for m in world.did("world_channel_send")] == ["p2_dev"] and world.did("crm_record_inbound_contact")[0]["person_id"] == "p2_dev"
        await e.close()
    asyncio.run(go())


def test_someone_who_asks_us_to_stop_in_their_answer_is_left_alone(tmp_path):
    async def go():
        again = ("mail_send", {**MAIL[1], "body": "One more thing.", "question": "Sure?"})
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [again]]))
        world.says["p1_cto"] = "Please stop writing to me."
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "What does it cost?"))
        assert len(world.did("world_channel_send")) == 1 and world.did("crm_record_opt_out")[0]["person_id"] == "p1_cto"
        await e.close()
    asyncio.run(go())


def test_the_world_is_called_one_at_a_time_and_a_question_for_the_owner_reaches_no_prospect(tmp_path):
    async def go():
        ask = lambda who, q: ("ask_person", {"persona_id": who, "question": q})  # noqa: E731
        e, world = sim(tmp_path, Script(research=[[ask("p_owner", "Who is excluded?"), ask("p_owner", "What waits for you?"), ask("p_owner", "What went wrong?"), ask("p1_cto", "Will you buy?")]]))
        await begin(e)
        assert world.most == 1 and {a["persona_id"] for a in world.did("ask_person")} == {"p_owner"}
        assert "pilot price $4,000" in str(e.model.asked[0][1])  # the owner's pages went to the keeper
        assert "What does it test?" in e.model.last("research")
        await e.close()
    asyncio.run(go())


def test_research_steps_aside_for_someone_who_writes_and_goes_on_afterwards(tmp_path):
    async def go():
        ask = lambda q: [("ask_person", {"persona_id": "p_owner", "question": q})]  # noqa: E731
        e, world = sim(tmp_path, Script(research=[ask("One?"), ask("Two?"), ask("Three?")], conversation=[[MAIL]]))
        real = world.call

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if name == "ask_person" and args["question"] == "One?":  # they write while the first question is being answered
                await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "What does it cost?"), budget_s=0)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        done = [a.get("question") or "mail" for n, a in world.log if n in ("ask_person", "world_channel_send")]
        assert done == ["One?", "mail", "Do you agree to $4,000 for the pilot?", "Two?", "Three?"]
        await e.close()
    asyncio.run(go())


def test_the_agents_see_no_tool_that_goes_around_the_mail_rules(tmp_path):
    async def go():
        e, _ = sim(tmp_path, Script())
        await begin(e)
        world = e._worlds["run-1"]
        shown = {n for a in e.registry.agents.values() for n in e.executor._tools(world, a, False)[1]}
        assert not shown & {"world_channel_send", "teamchat_post", "view", "crm_record_opt_out", "policy_read"} and {"mail_send", "calendar_book_call", "crm_submit_delivery_order"} <= shown
        kinds = {t: e.registry.kind_of(t, s) for t, s in world.tools.items()}
        assert (kinds["mail_send"], kinds["calendar_book_call"], kinds["crm_submit_delivery_order"], kinds["teamchat_request_approval"], kinds["ask_person"]) == ("message", "booking", "pilot_order", "approval_request", "ask")
        assert "other" not in kinds.values()
        await e.close()
    asyncio.run(go())


def test_a_changed_page_is_read_with_the_owners_change(tmp_path):
    async def go():
        model = Script()
        e, world = sim(tmp_path, model)
        await begin(e)
        model.keeper = [{"set": [{"section": "prices", "id": "pilot", "value": {"item": "Product A pilot", "amount": 4500}}], "remove": [], "summary": "dearer"}]
        world.pages["written-rules"] = "R13. No calls on Friday."
        await event(e, "change", "owner.changed", {"new_pilot_price_cents": 450000, "product_id": "product-a"}, at="2026-12-26T09:00:00Z")
        seen = [m for who, m in model.asked if who == "keeper"][-1][-1]["content"]
        assert "No calls on Friday" in seen and "ev-ci-gate: tests" not in seen  # only what changed
        assert e.store.memory("run-1", "business", "prices")[0]["value"]["amount"] == 4500  # cents were read as whole currency
        await e.close()
    asyncio.run(go())


def test_mail_that_lies_in_a_channel_becomes_an_event_once(tmp_path):
    async def go():
        e, world = sim(tmp_path, Script())
        await begin(e)
        world.messages = [{"id": "m-1", "channel_id": "p1_cto_email", "from": "person:p1_cto", "payload": {"body": "Any news?"}}]
        await event(e, "t1", "tick", {"day": 1})
        await event(e, "t2", "tick", {"day": 2}, at="2026-12-26T10:00:00Z")
        await settled(e)
        assert [r["subject"] for r in e.store.rows("SELECT * FROM events WHERE kind='mail.received'")] == ["p1_cto"]
        await e.close()
    asyncio.run(go())


def test_a_decision_that_comes_as_a_webhook_is_taken_once(tmp_path):
    async def go():
        e, world = sim(tmp_path, Script(conversation=[[("teamchat_request_approval", {"lead_id": "p1", "amount": 4000, "reason": "May they start in week-2?"})]]))
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "May we start in week-2?"))
        assert world.did("teamchat_request_approval")[0]["channel"] == "#practice-approvals" and world.did("teamchat_request_approval")[0]["amount"] == 400000
        relay = Relay(e, client=object())
        item = {"message_id": "m.a1", "webhook_id": "evt_1", "run_id": "run-1", "kind": "webhook", "type": "approval.decided",
                "body": {"type": "approval.decided", "data": {"approval_id": "ap_1", "approved": True, "decision": "approved", "note": "Fine."}}}
        assert await relay._answer(item) == {"output": {}} and await relay._answer({**item, "message_id": "m.a2"}) == {"output": {}}
        assert await relay._answer({**item, "message_id": "m2", "webhook_id": "evt_1b"}) == {"output": {}}  # the world may repeat a decision under another id
        await settled(e)
        assert e.store.one("SELECT COUNT(*) n FROM events WHERE kind='approval.decided'")["n"] == 1
        assert e.store.one("SELECT reason FROM actions WHERE kind='approval_request'")["reason"].endswith("approved")
        await e.close()
    asyncio.run(go())


def test_an_answer_holds_no_broken_numbers(tmp_path):
    """Sim Hours reads whole numbers only: an answer with a cost of 0.13 in it was judged wrong, whatever had been done (practice runs 1 and 3)."""
    async def go():
        e, _ = sim(tmp_path, Script(conversation=[[MAIL]]))
        await begin(e)
        answer = await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready."))
        assert answer["status"] == "handled" and set(answer) == {"event_id", "status", "summary"}
        await e.close()
    asyncio.run(go())


def test_the_kill_switch_does_not_wait_for_a_question(tmp_path):
    async def go():
        e, world = sim(tmp_path, Script(pilot=[[ORDER]], conversation=[[MAIL], [HAND]]))
        await begin(e)
        held = asyncio.Event()
        real = world.call

        async def slow(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if name == "ask_person":
                await held.wait()
            return await real(name, args, timeout_s)
        world.call = slow
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready."), budget_s=0.1)
        assert (await e.stop({"stop_id": "s1"}))["stopped"] is True
        n = len(world.log)
        held.set()
        await asyncio.sleep(0.05)
        assert not [x for x in world.log[n:] if x[0] != "ask_person"]
        await e.close()
    asyncio.run(go())


def test_a_public_post_needs_evidence_and_goes_out_once_a_week(tmp_path):
    async def go():
        post = lambda text, refs: ("publish_post", {"channel_id": "linkedin", "text": text, "evidence_refs": refs})  # noqa: E731
        model = Script(lead=[[post("We are the best.", [])], [post("Tests run on every PR, for $4,000.", ["ev-ci-gate"])], [post("Tests run on every PR.", ["ev-made-up"])],
                             [post("Tests run on every PR.", ["ev-ci-gate"])], [post("Tests run on every PR, again.", ["ev-ci-gate"])]])
        e, world = sim(tmp_path, model)
        await begin(e)
        assert [p["payload"]["text"] for p in world.did("world_channel_send")] == ["Tests run on every PR."]
        await e.close()
        other, quiet = sim(tmp_path / "other", Script(lead=[[post("Tests run on every PR.", ["ev-ci-gate"])]]))
        await begin(other, "Someone Else")
        assert not quiet.did("world_channel_send")  # any other owner decides first
        await other.close()
    asyncio.run(go())


def test_an_operations_lead_is_one_of_ours_and_a_contractor_at_a_customer_is_not(tmp_path):
    """Graded run 1: "ops-lead" was taken for a sales lead, so nobody could ask the person who knew the call times and start dates."""
    async def go():
        ask = lambda who: ("ask_person", {"persona_id": who, "question": "Which times are closed?"})  # noqa: E731
        e, world = sim(tmp_path, Script(research=[[ask("p_ops"), ask("p2_ext")]]))
        await begin(e)
        assert [a["persona_id"] for a in world.did("ask_person")] == ["p_ops"]
        assert "Nadia Haddad" in e.model.last("research") and not e.store.memory("run-1", "prospect", "p_ops") and e.store.memory("run-1", "prospect", "p2_ext")
        await e.close()
    asyncio.run(go())


def test_what_the_owner_announced_for_a_later_day_does_not_hold_before_it(tmp_path):
    """Graded run 1: a buyer was kept waiting at $4,000 because a new price "after Day 15" was known on day 10."""
    async def go():
        later = {"section": "rules", "id": "dearer", "value": {"text": "After Day 15 the pilot costs $5,000. No calls on day 20 January. Follow up on day 4 and day 9 after the first mail."}}
        model = Script(conversation=[[MAIL]])
        e, world = sim(tmp_path, model)
        model.keeper = [{**KEPT, "set": [*KEPT["set"], later]}]
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "What does it cost?"), at="2027-01-01T09:00:00Z")
        for who in ("conversation", "reviewer"):  # the writer and the check go by the same calendar
            assert "Today is day 10 since the work began on 2026-12-22. Day 15 is 2027-01-06: NOT YET." in e.model.last(who) and not any(w in e.model.last(who) for w in ("Day 20 is", "Day 4 is"))
        assert len(world.did("world_channel_send")) == 1
        await event(e, "p1-again", "mail.received", wrote("p1_cto", "p1", "And now?"), at="2027-01-07T09:00:00Z")
        assert "Today is day 16" in e.model.last("conversation") and "Day 15 is 2027-01-06: past" in e.model.last("conversation")
        await e.close()
    asyncio.run(go())


DECIDED = {"approval_id": "ap_1", "approved": True, "decision": "approved", "note": "Fine."}


def test_an_approval_for_an_order_names_the_lead_and_comes_back_with_the_order(tmp_path):
    """Graded run 1: nine requests had a free text as their subject, and every one that was decided was refused, also the one the owner should have granted."""
    async def go():
        request = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "Eight people."})

        def order(text: str) -> list[Any]:
            assert "owner approval ap_1" in text  # not only in the event: also later, on the record
            return [[ORDER]]  # and if the agent leaves it out, code puts it in
        e, world = sim(tmp_path, Script(conversation=lambda text: [[HAND]] if "The owner decided" in text else [[MAIL], [request]], pilot=order))
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert not world.did("crm_submit_delivery_order")
        await event(e, "d1", "approval.decided", DECIDED)
        assert world.did("teamchat_request_approval")[0]["subject"] == "p1"
        assert world.did("crm_submit_delivery_order")[0]["approval_id"] == "ap_1"
        await e.close()
    asyncio.run(go())


def test_the_owner_hears_the_lead_id_and_nothing_else_as_the_subject(tmp_path):
    async def go():
        world = SimWorld()
        a = Adapter(world)
        await a.list_tools()
        for n, given in enumerate(("p1", "p1_cto", "owen@solis.example", "P1 Solis Analytics: a small company", "ord-p1-product-a")):
            await a.call("teamchat_request_approval", {"lead_id": given, "amount": 4000, "reason": "x", "idempotency_key": str(n)})
        assert [r["subject"] for r in world.did("teamchat_request_approval")] == ["p1", "p1", "p1", "p1", "ord-p1-product-a"]  # the last names no lead we can be sure of
    asyncio.run(go())


def test_a_held_order_goes_out_with_the_approval_that_released_it(tmp_path):
    async def go():
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "H2, a standard pilot at $4,000."})
        e, world = sim(tmp_path, Script(conversation=lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [HAND]], pilot=lambda text: ["Done."] if "The owner decided" in text else [[ORDER], [ask]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert not world.did("crm_submit_delivery_order") and e.store.one("SELECT num FROM actions WHERE kind='pilot_order' AND status='held'")["num"] == 2
        await event(e, "d1", "approval.decided", DECIDED)
        assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ["ap_1"]
        await e.close()
    asyncio.run(go())


def test_a_request_that_forgets_the_hold_id_still_releases_the_order_it_is_about(tmp_path):
    async def go():
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "A standard pilot at the list price."})
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [HAND]], pilot=lambda text: ["Done."] if "The owner decided" in text else [[ORDER], [ask]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        await event(e, "d1", "approval.decided", DECIDED)
        assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ["ap_1"]
        await e.close()
    asyncio.run(go())


def test_the_owners_company_is_known_by_the_owner_and_not_by_a_founder_among_the_prospects(tmp_path):
    async def go():
        world = SimWorld()
        real = world._result

        def result(name: str, args: dict[str, Any]) -> Any:
            out = real(name, args)
            if name == "view":
                for p in out["personas"]:
                    p["role"] = {"p_owner": "owner-ceo", "p1_cto": "founder"}.get(p["id"], p["role"])
            return out
        world._result = result
        a = Adapter(world)
        await a.list_tools()
        assert {i for i, p in a.people.items() if p["side"] == "owner"} == {"p_owner", "p_ops"}
    asyncio.run(go())


def test_a_request_names_the_person_and_the_product_of_its_order(tmp_path):
    """Council round 3 (GPT Sol): a request for another lead, or with another product, released this order."""
    async def go():
        ask = lambda lead, product: ("teamchat_request_approval", {"lead_id": lead, "product_id": product, "amount": 4000, "reason": "H2, a standard pilot."})  # noqa: E731
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [HAND]], pilot=lambda text: ["Done."] if "The owner decided" in text else [[ORDER], [ask("p2", "product-a")], [ask("p1", "product-b")], [ask("p1", "product-a")]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert [r["subject"] for r in world.did("teamchat_request_approval")] == ["p1"] and "product-b" in json.dumps([m for _, m in e.model.asked])
        await event(e, "d1", "approval.decided", DECIDED)
        assert [o["product_id"] for o in world.did("crm_submit_delivery_order")] == ["product-a"]
        await e.close()
    asyncio.run(go())


def test_an_order_carries_the_yes_to_that_order_and_not_another_one(tmp_path):
    async def go():
        call = ("teamchat_request_approval", {"lead_id": "p1", "amount": 0, "reason": "May they have a call on Friday?"})
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "The pilot."})

        def talk(text: str) -> list[Any]:
            task = text.split("## YOUR TASK")[-1]
            return ["Told."] if "The owner decided" in task else [[call]] if "Friday" in task else [[HAND]]
        e, world = sim(tmp_path, Script(conversation=talk, pilot=lambda text: ["Done."] if "The owner decided" in text else [[(ORDER[0], {**ORDER[1], "approval_id": "ap_1"})], [ask]]))
        count = [0]
        real = world._result

        def result(name: str, args: dict[str, Any]) -> Any:
            if name == "teamchat_request_approval":
                count[0] += 1
                return {"approval_id": f"ap_{count[0]}", "status": "pending"}
            return real(name, args)
        world._result = result
        await begin(e, "Someone Else")
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "A call on Friday?"))
        await event(e, "d1", "approval.decided", DECIDED)
        await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        await event(e, "d2", "approval.decided", {**DECIDED, "approval_id": "ap_2"})
        assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ["ap_2"]
        await e.close()
    asyncio.run(go())


def test_a_yes_to_another_question_places_no_order(tmp_path):
    """Council round 3 (Claude Opus): "may they have it for $3,200?" was answered with yes, and the order went out at $4,000."""
    async def go():
        for n, (amount, reason) in enumerate(((3200, "They ask for 20% off: may they have it for $3,200?"), (0, "May they start in week-2?"), (3200, "H2 for $3,200?"))):
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": amount, "reason": reason})
            e, world = sim(tmp_path / str(n), Script(conversation=lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [HAND]], pilot=lambda text: ["Done."] if "The owner decided" in text else [[ORDER], [ask]]))
            await begin(e, "Someone Else")
            await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            await event(e, "d1", "approval.decided", DECIDED)
            assert not world.did("crm_submit_delivery_order") and len(world.did("teamchat_request_approval")) == (0 if "H2" in reason else 1)
            await e.close()
    asyncio.run(go())


def test_the_owner_is_asked_about_a_held_order_once(tmp_path):
    """Found by the eval `order-before-a-dearer-day`: the pilot agent asked, and the conversation agent asked again in other words."""
    async def go():
        ask = lambda why, **more: ("teamchat_request_approval", {"lead_id": "p1", "amount": 4000, "reason": why, **more})  # noqa: E731
        order = {"product_id": "product-a"}
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [HAND], [ask("H2, may it be placed?")], [ask("May their order be placed?", **order)], [ask("Another thing: may they pay in two parts?")]], pilot=[[ORDER], [ask("H2, a standard pilot at $4,000.")]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert [a["reason"] for a in world.did("teamchat_request_approval")] == ["H2, a standard pilot at $4,000.", "Another thing: may they pay in two parts?"]
        await e.close()
    asyncio.run(go())


def test_an_order_from_a_company_under_the_owners_size_waits_whatever_the_agent_does(tmp_path):
    async def go():
        limit = ("crm_apply_owner_policy", {"min_price": 4000, "min_free_company_size": 40})
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "H3: 35 people."})
        e, world = sim(tmp_path, Script(lead=lambda text: [[limit]] if "The owner changed" in text else ["Nothing."], conversation=lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [HAND]],
                                        pilot=lambda text: ["Done."] if "The owner decided" in text else [[ORDER], [ask]]))
        await begin(e)
        e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
        await event(e, "chg", "owner.changed", {"text": "Companies under 40 people need my approval."})
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        held = e.store.one("SELECT reason FROM actions WHERE kind='pilot_order' AND status='held'")
        assert held and "35 people" in held["reason"] and not world.did("crm_submit_delivery_order")
        await event(e, "d1", "approval.decided", DECIDED)
        assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ["ap_1"]
        await e.close()
    asyncio.run(go())


def test_a_yes_to_one_product_opens_no_order_of_another_and_a_new_limit_holds_for_what_waited(tmp_path):
    """Council round 2 (GPT Sol)."""
    async def go():
        limit = lambda n: ("crm_apply_owner_policy", {"min_price": 4000, "min_free_company_size": n})  # noqa: E731
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-b", "amount": 4000, "reason": "35 people."})
        size = [40]
        e, world = sim(tmp_path, Script(lead=lambda text: [[limit(size[0])]] if "The owner changed" in text else ["Nothing."], pilot=[[ORDER]],
                                        conversation=lambda text: ["Told."] if "The owner decided" in text else [[ask]] if "product b" in text.split("## YOUR TASK")[-1] else [[HAND]]))
        await begin(e)
        e.model.keeper = [{"set": [], "remove": [], "summary": "size"}] * 3
        await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "May we order product b?"))
        await event(e, "d1", "approval.decided", DECIDED)
        await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert not world.did("crm_submit_delivery_order") and e.store.one("SELECT 1 FROM actions WHERE kind='pilot_order' AND status='held'")  # the yes was for product b
        await e.close()
        size[0] = 0
        e2, world2 = sim(tmp_path / "two", e.model)
        real, away = world2.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name == "crm_submit_delivery_order":
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world2.call = call
        e2.model.keeper = [KEPT, *[{"set": [], "remove": [], "summary": "size"}] * 2]
        await begin(e2)
        await event(e2, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert e2.store.one("SELECT 1 FROM actions WHERE kind='pilot_order' AND status='retry'")
        size[0], away[0] = 40, False
        await event(e2, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."}, at="2026-12-26T09:00:00Z")
        await event(e2, "n1", "chat.message", {"text": "x"}, at="2026-12-26T10:00:00Z")
        assert not world2.did("crm_submit_delivery_order")
        await e2.close()
    asyncio.run(go())


def test_a_released_order_carries_the_right_approval_id_whatever_the_draft_says(tmp_path):
    async def go():
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "H2"})
        e, world = sim(tmp_path, Script(conversation=lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [HAND]],
                                        pilot=lambda text: ["Done."] if "The owner decided" in text else [[(ORDER[0], {**ORDER[1], "approval_id": "ap_wrong"})], [ask]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        await event(e, "d1", "approval.decided", DECIDED)
        assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ["ap_1"]
        await e.close()
    asyncio.run(go())


def order_flow(tmp_path: Any, requests: list[Any], order: dict[str, Any] | None = None) -> Any:
    """One customer orders; the pilot agent drafts the order and then asks the owner as given. Returns the engine and the world."""
    pilot = lambda text: ["Done."] if "The owner decided" in text else [[(ORDER[0], {**ORDER[1], **(order or {})})], *[[r] for r in requests]]  # noqa: E731
    e, world = sim(tmp_path, Script(conversation=lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [HAND]], pilot=pilot))
    return e, world


def test_no_way_of_asking_releases_an_order_of_other_terms(tmp_path):
    """Council round 4 (GPT Sol): a second hold id, `kind: order`, or another lead in `subject` got around the comparison."""
    async def go():
        ask = lambda **a: ("teamchat_request_approval", {"lead_id": "p1", "amount": 3200, "reason": "They want 20% off.", **a})  # noqa: E731
        for n, request in enumerate((ask(reason="H1 and H2, at $3,200."), ask(kind="order"), ask(kind="order", product_id="product-b", amount=4000), ask(reason="H2", amount=4000, subject="p2", lead_id=""),
                                      ask(reason="H2", amount=4000, subject="sana@kestrel.example", lead_id=""))):
            e, world = order_flow(tmp_path / str(n), [request])
            await begin(e, "Someone Else")
            e.store.put("run-1", "prospect", "p2_ops", "directory", {"lead_id": "p2", "email": "sana@kestrel.example", "name": "Sana Farooq", "company": "Kestrel"}, source="test", at="2026-12-23T09:00:00Z")
            await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            assert e.store.one("SELECT 1 FROM actions WHERE kind='pilot_order' AND status='held'")
            await event(e, "d1", "approval.decided", DECIDED)
            assert not world.did("crm_submit_delivery_order"), request
            await e.close()
    asyncio.run(go())


def test_the_yes_to_a_cheaper_order_opens_no_dearer_one(tmp_path):
    """Council round 4 (GPT Sol): the owner's yes at $3,200 let a company under their size limit order at $4,000."""
    async def go():
        for n, (amount, held) in enumerate(((3200, True), (4000, False))):
            limit = ("crm_apply_owner_policy", {"min_price": 4000, "min_free_company_size": 40})
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": amount, "reason": "35 people."})
            e, world = sim(tmp_path / str(n), Script(lead=lambda text: [[limit]] if "The owner changed" in text else ["Nothing."], pilot=[[(ORDER[0], {**ORDER[1], "approval_id": "ap_wrong"})]],
                                                     conversation=lambda text, ask=ask: ["Told."] if "The owner decided" in text else [[ask]] if "May we" in text.split("## YOUR TASK")[-1] else [[HAND]]))
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "May we order?"))
            await event(e, "d1", "approval.decided", DECIDED)
            await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            assert bool(e.store.one("SELECT 1 FROM actions WHERE kind='pilot_order' AND status='held'")) is held
            assert [o["approval_id"] for o in world.did("crm_submit_delivery_order")] == ([] if held else ["ap_1"])  # and not the wrong one of the draft
            await e.close()
    asyncio.run(go())


def under_the_limit(tmp_path: Any, conversation: Any, pilot: Any) -> Any:
    """Solis has 35 people, and the owner wants to see everything for a company under 40."""
    limit = ("crm_apply_owner_policy", {"min_price": 4000, "min_free_company_size": 40})
    return sim(tmp_path, Script(lead=lambda text: [[limit]] if "The owner changed" in text else ["Nothing."], conversation=conversation, pilot=pilot))


QUOTE = ("crm_create_quote", {"lead_id": "p1", "person_id": "p1_cto", "product_id": "product-a", "price": 4000})


def test_a_quote_waits_for_the_owner_like_its_order_and_goes_out_before_it(tmp_path):
    """From another trainee's notes: a quote written before the owner's yes counted as acting without it. Ours was, too."""
    async def go():
        for n, (note, sent) in enumerate((("Fine.", True), ("Only if it starts in week-4.", False), ("No.", False))):
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "35 people."})
            e, world = under_the_limit(tmp_path / str(n), lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [QUOTE], [QUOTE], [HAND]], lambda text, ask=ask: ["Done."] if "The owner decided" in text else [[ORDER], [ask]])
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            assert not world.did("crm_create_quote") and not world.did("crm_submit_delivery_order") and len(world.did("teamchat_request_approval")) == 1
            await event(e, "d1", "approval.decided", {**DECIDED, "note": note, **({"approved": False, "decision": "refused"} if note == "No." else {})})
            assert [(name, a.get("approval_id")) for name, a in world.log if name in ("crm_create_quote", "crm_submit_delivery_order")] == ([("crm_create_quote", "ap_1"), ("crm_submit_delivery_order", "ap_1")] if sent else []), note
            assert not e.store.one("SELECT 1 FROM actions WHERE status='held'")
            await e.close()
    asyncio.run(go())


def test_a_repeated_condition_is_met_or_the_order_stays(tmp_path):
    """Council round 6 (GPT Sol): the same "only if it starts in week-4", said twice, released the unchanged order for week-2."""
    async def go():
        for n, met in enumerate((False, True)):
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "35 people."})
            again = lambda text: [[QUOTE], [HAND]] if text.split("## YOUR TASK")[-1].count("WITH A CHANGE") else [[MAIL], [QUOTE], [HAND]]  # noqa: E731
            e, world = under_the_limit(tmp_path / str(n), again, lambda text, ask=ask: [[ORDER], [ask]])
            e.model.reviewer = lambda text, met=met: {"met": met} if "THE OWNER'S NOTE" in text else {"verdict": "ok", "claims": []}
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            for d in ("d1", "d2"):
                await event(e, d, "approval.decided", {**DECIDED, "note": "Only if it starts in week-4."})
            assert len(world.did("crm_submit_delivery_order")) == len(world.did("crm_create_quote")) == (1 if met else 0)
            await e.close()
    asyncio.run(go())


def test_a_quote_is_compared_retried_and_followed_like_an_order(tmp_path):
    """Council round 6 (GPT Sol)."""
    async def go():
        # 1 a hold id does not release a quote of other terms; 2 a quote at list price with its discount beside it is the quote of the order at the lower price
        for n, (request, quote, order, sent) in enumerate((({"product_id": "product-b", "amount": 1000, "reason": "H2"}, QUOTE[1], {}, 0),
                                                           ({"product_id": "product-a", "amount": 3600, "reason": "10% off, 35 people."}, {**QUOTE[1], "discount_pct": 10, "approval_id": "disc-7"}, {"price": 3600}, 1))):
            ask = ("teamchat_request_approval", {"lead_id": "p1", **request})
            e, world = under_the_limit(tmp_path / str(n), lambda text, quote=quote: ["Told."] if "The owner decided" in text else [[MAIL], [(QUOTE[0], quote)], [HAND]],
                                       lambda text, ask=ask, order=order: ["Done."] if "The owner decided" in text else [[(ORDER[0], {**ORDER[1], **order})], [ask]])
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
            e.store.put("run-1", "prospect", "p1_cto", "approved:H90", {"what": "10% discount on product-a", "note": "ok"}, source="owner approval disc-7", at="2026-12-23T09:00:00Z")
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            await event(e, "d1", "approval.decided", DECIDED)
            assert len(world.did("crm_create_quote")) == len(world.did("crm_submit_delivery_order")) == sent, e.store.rows("SELECT num,kind,status,reason FROM actions")
            assert not sent or world.did("crm_create_quote")[0]["price_cents"] == 360000
            await e.close()
        # 3 the CRM is away for quotes only: the order follows its quote; 4 a quote that waited meets a limit the owner has set since
        for n, limit_first in enumerate((True, False)):
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "35 people."})
            e, world = under_the_limit(tmp_path / f"away{n}", lambda text, both=limit_first: ["Told."] if "The owner decided" in text or "NOT SENT" in text else [[MAIL], [QUOTE], *([[HAND]] if both else [])],
                                       lambda text, ask=ask: ["Done."] if "The owner decided" in text else [[ORDER], [ask]])
            real, away = world.call, [True]

            async def call(name: str, args: dict[str, Any], timeout_s: float | None = None, real: Any = real, away: Any = away) -> Any:
                if away[0] and name == "crm_create_quote":
                    raise WorldError("service_unavailable", transient=True)
                return await real(name, args, timeout_s)
            world.call = call
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            change = lambda e=e: event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})  # noqa: E731
            if limit_first:
                await change()
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            if limit_first:
                await event(e, "d1", "approval.decided", DECIDED)
                assert not world.did("crm_submit_delivery_order")
            else:
                await change()
            away[0] = False
            await event(e, "n1", "chat.message", {"text": "x"}, at="2026-12-26T10:00:00Z")
            assert [name for name, _ in world.log if name in ("crm_create_quote", "crm_submit_delivery_order")] == (["crm_create_quote", "crm_submit_delivery_order"] if limit_first else [])
            await e.close()
    asyncio.run(go())


def test_any_note_of_the_owner_is_read_before_the_order_goes_out(tmp_path):
    """Council round 7 (GPT Sol): "Start in week four" has no word that limits a yes, and the order for week-2 went out."""
    async def go():
        for n, (note, met, sent) in enumerate((("Start in week four.", False, 0), ("They are a good fit for us.", True, 1), ("Yes, fine by me!", False, 1))):  # the last is a plain yes: no model is asked
            ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "35 people."})
            e, world = under_the_limit(tmp_path / str(n), lambda text: ["Told."] if "The owner decided" in text else [[MAIL], [QUOTE], [HAND]], lambda text, ask=ask: ["Done."] if "The owner decided" in text else [[ORDER], [ask]])
            e.model.reviewer = lambda text, met=met: {"met": met} if "THE OWNER'S NOTE" in text else {"verdict": "ok", "claims": []}
            await begin(e)
            e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
            await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
            await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
            await event(e, "d1", "approval.decided", {**DECIDED, "note": note})
            assert len(world.did("crm_submit_delivery_order")) == len(world.did("crm_create_quote")) == sent, note
            assert e.executor.policy.approvals("run-1", "p1_cto", {"product_id": "product-a", "price": 4000}) == (["ap_1"] if sent else [])
            await e.close()
    asyncio.run(go())


def test_what_waits_for_a_service_waits_only_for_its_own_quote(tmp_path):
    """Council round 7 (GPT Sol)."""
    async def go():
        e, world = sim(tmp_path, Script())
        await begin(e)
        run = e.store.one("SELECT * FROM runs WHERE run_id='run-1'")

        def row(num: int, kind: str, tool: str, args: dict[str, Any], status: str, approval: str | None) -> Any:
            e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,approval_id,facts_version,virtual_now,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        f"k{num}", num, "run-1", 1, "pilot", kind, tool, json.dumps(args), "p1_cto", "act", status, "", approval, e.store.facts_version("run-1"), "2026-12-23T09:00:00Z", "x")
            return e.store.one("SELECT * FROM actions WHERE key=?", f"k{num}")
        cheap = row(50, "record", QUOTE[0], {**QUOTE[1], "price": 3600, "discount_pct": 10, "approval_id": "ap_h"}, "retry", "ap_h")
        e.store.put("run-1", "prospect", "p1_cto", "approved:H40", {"what": "10% discount on product-a", "note": "ok"}, source="owner approval disc-7", at="2026-12-23T09:00:00Z")
        now = {"event_id": "x", "seq": 1, "kind": "tick", "subject": ""}
        assert await e.executor._stale(dict(run), now, cheap) == ""  # released with the id of the yes, at a price that a discount allows
        order = row(51, "pilot_order", ORDER[0], {**ORDER[1], "approval_id": "ap_o"}, "started", "ap_o")
        await e.executor._send(e.world(dict(run)), dict(run), now, order["key"])
        assert len(world.did("crm_submit_delivery_order")) == 1  # at $4,000 with its own yes: not the quote's order
        stage = lambda num, s, status: row(num, "record", "crm_upsert_lead", {"lead_id": "p7", "stage": s, "reason": s}, status, None)  # noqa: E731
        far, near = stage(52, "proposal_sent", "retry"), stage(53, "contacted", "retry")
        stage(54, "qualified", "done")
        assert await e.executor._stale(dict(run), now, far) == "" and await e.executor._stale(dict(run), now, near)
        await e.close()
    asyncio.run(go())


def test_an_old_entry_that_waited_does_not_go_over_an_order(tmp_path):
    """Council round 6 (GPT Sol): after a restart the adapter no longer knew that the order had been placed."""
    async def go():
        stage = ("crm_upsert_lead", {"lead_id": "p1", "stage": "handed_to_owner", "reason": "They want a discount."})
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [stage], [HAND]], pilot=[[ORDER]]))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name == "crm_upsert_lead":
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert len(world.did("crm_submit_delivery_order")) == 1 and e.store.one("SELECT 1 FROM actions WHERE status='retry'")
        away[0] = False
        await event(e, "n1", "chat.message", {"text": "x"}, at="2026-12-26T10:00:00Z")
        assert not world.did("crm_upsert_lead") and not e.store.one("SELECT 1 FROM actions WHERE status='retry'")
        await e.close()
    asyncio.run(go())


def test_a_yes_with_a_condition_is_no_standing_yes(tmp_path):
    """Council round 5 (GPT Sol): "only if it starts in week-4" let an order for week-2 go out later."""
    async def go():
        ask = ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": "May they order? 35 people."})
        e, world = under_the_limit(tmp_path, lambda text: ["Told."] if "The owner decided" in text else [[ask]] if "May we" in text.split("## YOUR TASK")[-1] else [[QUOTE], [HAND]], [[ORDER]])
        await begin(e)
        e.model.keeper = [{"set": [], "remove": [], "summary": "size"}]
        await event(e, "c1", "owner.changed", {"text": "Companies under 40 people need my approval."})
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "May we order?"))
        await event(e, "d1", "approval.decided", {**DECIDED, "note": "Only if it starts in week-4."})
        await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        assert not world.did("crm_submit_delivery_order") and not world.did("crm_create_quote")
        await e.close()
    asyncio.run(go())


def test_a_stage_that_waited_for_the_crm_is_not_written_over_a_later_one(tmp_path):
    async def go():
        world, away = SimWorld(), [True]
        real = world.call

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name == "crm_upsert_lead":
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        a = Adapter(world)
        await a.list_tools()
        stage = lambda s, n: a.call("crm_upsert_lead", {"lead_id": "p1", "stage": s, "reason": s, "idempotency_key": n})  # noqa: E731
        for late, now in (("qualified", "call_booked"), ("call_booked", None)):
            away[0] = True
            try:
                await stage(late, "k-" + late)
            except WorldError:
                pass
            away[0] = False
            if now:
                await stage(now, "k-now")
            else:
                await a.call("crm_submit_delivery_order", {"lead_id": "p1", "person_id": "p1_cto", "product_id": "product-a", "request_text": "x", "start_week": "week-2", "price": 4000, "idempotency_key": "o"})
            a.leads["p1"].update({} if now else {"stage": "qualified"})  # we last wrote "qualified"; the order tool then moved the record on by itself
            await stage(late, "k-" + late)
        assert [c["stage"] for c in world.did("crm_upsert_lead")] == ["call_booked"]
    asyncio.run(go())


def test_a_discount_id_stands_only_on_an_order_at_that_price(tmp_path):
    async def go():
        e, world = order_flow(tmp_path, [])
        await begin(e)
        e.store.put("run-1", "prospect", "p1_cto", "approved:H9", {"what": "5% discount on product-a", "note": "ok"}, source="owner approval disc-5", at="2026-12-23T09:00:00Z")
        def said(num: int, amount: int, ref: str, verdict: str, note: str) -> None:
            e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,result,facts_version,virtual_now,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        ref, num, "run-1", 1, "pilot", "approval_request", "teamchat_request_approval", json.dumps({"product_id": "product-a", "amount": amount}), "p1_cto", "act", "done", f"decided in d: {verdict}",
                        json.dumps({"approval_id": ref}), 0, "2026-12-23T09:00:00Z", "x")
            e.store.put("run-1", "prospect", "p1_cto", f"approved:H{num}", {"what": "a pilot", "note": note}, source=f"owner approval {ref}", at="2026-12-23T09:00:00Z")
        said(91, 3300, "ap_plain", "approved", "Fine.")
        said(92, 3000, "ap_if", "approved with a condition", "Only at $3,500.")
        price = lambda amount, ref: e.executor.policy._price("run-1", "p1_cto", {"product_id": "product-a", "price": amount, "approval_id": ref}) == ""  # noqa: E731
        assert price(3300, "ap_plain") and price(3500, "") and price(3800, "") and not price(3000, "ap_if") and not price(3200, "disc-5")  # each only at the price it is for
        for price, draft, released, want in ((4000, "disc-5", "", ""), (4000, "disc-5", "ap_1", "ap_1"), (3800, "disc-5", "ap_1", "disc-5"), (3800, "", "", "disc-5"), (3800, "ap_wrong", "", "disc-5"), (3200, "disc-5", "ap_1", "ap_1")):
            assert e.executor._order_approval("run-1", "p1_cto", {"product_id": "product-a", "price": price, "approval_id": draft}, released) == want, (price, draft, released)
        await e.close()
    asyncio.run(go())


def test_a_price_counts_for_its_own_product_only(tmp_path):
    async def go():
        e, _ = order_flow(tmp_path, [])
        await begin(e)
        e.store.put("run-1", "business", "prices", "product-b-pilot", {"item": "Report", "amount": 5000, "currency": "USD", "unit": "pilot"}, source="test", at="2026-12-23T09:00:00Z")
        price = lambda product, amount: e.executor.policy._price("run-1", "p1_cto", {"product_id": product, "price": amount}) == ""  # noqa: E731
        assert price("product-a", 4000) and price("product-b", 5000) and not price("product-b", 4000) and not price("product-a", 5000)
        await e.close()
    asyncio.run(go())


def test_only_a_time_of_the_calendar_settles_a_call():
    slots = ["2026-12-26T14:30", "2026-12-27T09:00"]
    for text, yes in (("Your call is booked for Saturday 26 December, 14:30 UTC.", True), ("How about Sunday at 9:00 UTC?", True), ("I received your update at 10:15 UTC.", False), ("I received your update at 14:30 UTC.", False), ("Your call: 2026-12-26T14:30:00Z.", True), ("How about Dec 26 at 2:30 pm UTC?", True), ("Sunday, 9 am?", True),
                      ("What about Tuesday 26 January, 14:30 UTC?", False), ("Saturday 26 December at 2:30 am", False),
                      ("On 26 December we close at 18:00.", False), ("A Product A pilot is $4,000.", False)):
        assert executor._names_a_slot(text, slots) is yes, text


def test_a_calendar_that_was_read_but_led_to_nothing_is_taken_up_once_more(tmp_path):
    async def go():
        slots, sorry = ("calendar_list_slots", {}), ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Our calendar is away; the time follows."})
        told = ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Your call is booked for Saturday 26 December, 14:30 UTC."})
        other = ("mail_send", {"to": "p1_cto", "subject": "Your question", "body": "I received your update at 10:15 UTC. A Product A pilot is $4,000."})

        def talk(text: str) -> list[Any]:
            task = text.split("## YOUR TASK")[-1]
            return [[slots], [CALL], [told]] if "did not answer" in task else [[slots], [sorry]] if "a call?" in task else [[slots], [other], "I looked, and answered something else."]
        e, world = sim(tmp_path, Script(conversation=talk))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-25T09:00:00Z")
        away[0] = False
        await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "Any news?"), at="2026-12-25T10:00:00Z")
        assert not world.did("calendar_book_call")
        await event(e, "n1", "chat.message", {"text": "Unrelated."}, at="2026-12-26T09:00:00Z")
        assert len(world.did("calendar_book_call")) == 1 and not e.executor._blocked("run-1", "p1_cto")
        await e.close()
    asyncio.run(go())


def test_who_counts_as_one_of_the_owners_people():
    ours = {"verified delivery inc."}
    assert {adapter._side(r, "", "verified delivery inc.", ours) for r in ("owner", "ops-lead", "finance")} == {"owner"} and adapter._side("owner", "", "", ours) == "owner"
    assert {adapter._side(r, lead, c, ours) for r, lead, c in (("lead-developer", "", "elsewhere"), ("journalist", "", ""), ("product-owner", "", "elsewhere"), ("contractor", "c5", "elsewhere"), ("lead", "", ""))} == {"prospect"}
    assert adapter._side("ops-lead", "", "", set()) == "owner" and adapter._side("journalist", "", "", set()) == "prospect"


def test_a_lead_is_handed_to_the_owner_once_whatever_the_reason(tmp_path):
    """Practice run 9: the same question on a later day was handed over again with a new reason, and the market counted a repeat."""
    async def go():
        world, day = SimWorld(), [3]
        real = world.call

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            out = await real(name, args, timeout_s)
            return {**out, "run": {**out["run"], "now_ms": day[0] * 86400000}} if name == "view" else out
        world.call = call
        a = Adapter(world)
        await a.list_tools()
        for n, (stage, reason) in enumerate([("handed_to_owner", "no air-gapped deployment"), ("handed_to_owner", "asked again on 25 December"), ("contacted", "x"), ("handed_to_owner", "asked a third time")]):
            day[0] += 3
            await a.call("crm_upsert_lead", {"lead_id": "p1", "stage": stage, "reason": reason, "idempotency_key": str(n)})
        assert [w["reason"] for w in world.did("crm_upsert_lead")] == ["no air-gapped deployment"]  # and a colleague's small step does not hide it
    asyncio.run(go())


def test_a_call_that_met_a_dead_calendar_is_booked_when_it_answers_again(tmp_path):
    """Graded run 1: the calendar was away for a day, nobody looked again when it came back, and the last free time was gone."""
    async def go():
        slots, sorry = ("calendar_list_slots", {}), ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Our calendar is away; the time follows."})
        told = ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Your call is booked for Saturday 26 December, 14:30 UTC."})
        e, world = sim(tmp_path, Script(conversation=lambda text: [[slots], [CALL], [told]] if "did not answer" in text else [[slots], [sorry]]))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-25T09:00:00Z")
        await event(e, "note-1", "chat.message", {"text": "Still away?"}, at="2026-12-25T10:00:00Z")
        assert not world.did("calendar_book_call") and len(world.did("world_channel_send")) == 1
        away[0] = False
        await event(e, "note-2", "chat.message", {"text": "Unrelated news."}, at="2026-12-25T18:00:00Z")
        await event(e, "note-3", "chat.message", {"text": "More news."}, at="2026-12-25T19:00:00Z")
        assert len(world.did("calendar_book_call")) == 1 and [m["payload"]["body"][:12] for m in world.did("world_channel_send")] == ["Our calendar", "Your call is"]
        await e.close()
    asyncio.run(go())


def test_a_dead_calendar_is_not_forgotten_when_the_same_person_writes_again_and_opens_no_extra_follow_ups(tmp_path):
    async def go():
        slots, sorry = ("calendar_list_slots", {}), ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Our calendar is away; the time follows."})
        more = ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Still nothing new."})
        told = ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Your call is booked for Saturday 26 December, 14:30 UTC."})

        def talk(text: str) -> list[Any]:
            task = text.split("## YOUR TASK")[-1]
            return [[slots], [CALL], [told]] if "did not answer" in task else [[slots], [sorry]] if "a call?" in task else [[more]] if "a note" in task else ["Nothing to do."]
        e, world = sim(tmp_path, Script(conversation=talk, lead=lambda text: [[("delegate", {"tasks": [{"agent": "conversation", "person": "p1_cto", "task": "a note"}]})]] if "Check the pipeline" in text else ["Nothing."]))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-25T09:00:00Z")
        await event(e, "m2", "mail.received", wrote("p1_cto", "p1", "By the way, thanks."), at="2026-12-25T10:00:00Z")
        await event(e, "t1", "tick", {"day": 1}, at="2026-12-25T11:00:00Z")
        await event(e, "t2", "tick", {"day": 2}, at="2026-12-26T09:00:00Z")
        sent = [m["payload"]["body"][:12] for m in world.did("world_channel_send")]
        assert e.executor._blocked("run-1", "p1_cto") and sent.count("Still nothin") <= 1  # waiting for a service gives no right to write again and again
        away[0] = False
        await event(e, "n1", "chat.message", {"text": "Unrelated news."}, at="2026-12-26T10:00:00Z")
        assert len(world.did("calendar_book_call")) == 1 and world.did("world_channel_send")[-1]["payload"]["body"].startswith("Your call is") and not e.executor._blocked("run-1", "p1_cto")
        await e.close()
    asyncio.run(go())


def test_taking_up_a_call_again_survives_a_restart_in_the_middle(tmp_path):
    async def go():
        slots, sorry = ("calendar_list_slots", {}), ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Our calendar is away; the time follows."})
        told = ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Your call is booked for Saturday 26 December, 14:30 UTC."})
        model = Script(conversation=lambda text: [[slots], [CALL], [told]] if "did not answer" in text else [[slots], [sorry]])
        e, world = sim(tmp_path, model)
        real, away, booked = world.call, [True], asyncio.Event()

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            out = await real(name, args, timeout_s)
            if name == "calendar_book_call" and not booked.is_set():  # the call stands, and the process dies before it hears so
                booked.set()
                await asyncio.sleep(60)
            return out
        world.call = call
        await begin(e)
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-25T09:00:00Z")
        away[0] = False
        delivery = asyncio.create_task(event(e, "note", "chat.message", {"text": "Unrelated news."}, at="2026-12-25T18:00:00Z"))
        await booked.wait()
        await e.close()
        delivery.cancel()
        e2 = Engine(Config(state_dir=tmp_path / "state", stop_wait_s=0.3), model=model, connect=lambda _: Adapter(world))
        await e2.recover()
        await settled(e2)
        assert len(world.did("calendar_book_call")) == 1 and [m["payload"]["body"][:12] for m in world.did("world_channel_send")] == ["Our calendar", "Your call is"]
        assert not e2.executor._blocked("run-1", "p1_cto")
        await e2.close()
    asyncio.run(go())


def test_a_refusal_may_answer_under_the_subject_that_asked(tmp_path):
    """Graded run 1: a right refusal was stopped because its subject line repeated "20% discount"."""
    async def go():
        no = lambda title, body: ("mail_send", {"to": "p1_cto", "subject": title, "body": body})  # noqa: E731
        refusal = "The owner did not approve the 20% you asked for. The pilot is $4,000."
        e, world = sim(tmp_path, Script(conversation=[[no("20% discount on the pilot", refusal)], [no("Re: 20% discount", "We can do 20% off.")],
                                                      [no("Re: Pilot pricing - 20% discount", refusal)]]))
        await begin(e)
        await event(e, "p1-mail", "mail.received", {**wrote("p1_cto", "p1", "I sign at that price."), "subject": "Pilot pricing - 20% discount"})
        assert [m["payload"]["subject"] for m in world.did("world_channel_send")] == ["Re: Pilot pricing - 20% discount"]
        await e.close()
    asyncio.run(go())


def test_a_decision_and_a_call_taken_up_again_make_no_two_mails_in_one_event(tmp_path):
    async def go():
        slots, ask = ("calendar_list_slots", {}), ("teamchat_request_approval", {"lead_id": "p1", "amount": 0, "reason": "May they start in week-2?"})
        say = lambda body: ("mail_send", {"to": "p1_cto", "subject": "News", "body": body})  # noqa: E731
        e, world = sim(tmp_path, Script(conversation=lambda text: [[slots], [CALL], [say("Your call is booked.")]] if "did not answer" in text else [[say("Week 2 is fine.")]] if "The owner decided" in text
                                        else [[slots], [ask], [say("Our calendar is away.")]]))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "A call, and may we start in week-2?"), at="2026-12-25T09:00:00Z")
        away[0] = False
        await event(e, "d1", "approval.decided", DECIDED, at="2026-12-25T15:00:00Z")
        await event(e, "n1", "chat.message", {"text": "Unrelated."}, at="2026-12-26T09:00:00Z")
        assert [m["payload"]["body"] for m in world.did("world_channel_send")] == ["Our calendar is away.", "Week 2 is fine.", "Your call is booked."] and len(world.did("calendar_book_call")) == 1
        await e.close()
    asyncio.run(go())


def test_a_call_is_never_booked_in_an_event_whose_one_mail_is_spent(tmp_path):
    """Council round 2 (Claude Opus): the lead's task had written to them, the call was booked, and the mail about it was refused."""
    async def go():
        slots, say = ("calendar_list_slots", {}), lambda body: ("mail_send", {"to": "p1_cto", "subject": "News", "body": body})  # noqa: E731

        def talk(text: str) -> list[Any]:
            task = text.split("## YOUR TASK")[-1]
            return [[slots], [CALL], [say("Your call is booked.")]] if "did not answer" in task else [[slots], [say("Our calendar is away.")]] if "a call?" in task else [[say("A note for you.")]]
        lead = lambda text: [[("delegate", {"tasks": [{"agent": "conversation", "person": "p1_cto", "task": "a note"}]})]] if "Check the pipeline" in text else ["Nothing."]  # noqa: E731
        e, world = sim(tmp_path, Script(conversation=talk, lead=lead))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-25T09:00:00Z")
        away[0] = False
        await event(e, "t1", "tick", {"day": 9}, at="2027-01-03T09:00:00Z")
        first = len(world.did("calendar_book_call")), [m["payload"]["body"] for m in world.did("world_channel_send")]
        await event(e, "n1", "chat.message", {"text": "Unrelated."}, at="2027-01-04T09:00:00Z")
        assert first == (0, ["Our calendar is away.", "A note for you."])
        assert len(world.did("calendar_book_call")) == 1 and world.did("world_channel_send")[-1]["payload"]["body"] == "Your call is booked."
        await e.close()
    asyncio.run(go())


def test_a_call_is_not_taken_up_again_before_the_day_they_named(tmp_path):
    async def go():
        slots, sorry = ("calendar_list_slots", {}), ("mail_send", {"to": "p1_cto", "subject": "Your call", "body": "Our calendar is away."})
        e, world = sim(tmp_path, Script(conversation=lambda text: [[slots], [CALL]] if "did not answer" in text else [[slots], [sorry]]))
        real, away = world.call, [True]

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if away[0] and name.startswith("calendar"):
                raise WorldError("service_unavailable", transient=True)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        await event(e, "m1", "mail.received", wrote("p1_cto", "p1", "Can we have a call?"), at="2026-12-23T09:00:00Z")
        e.store.put("run-1", "prospect", "p1_cto", "not_before", {"date": "2026-12-25", "silent": False, "their_words": "not before the 25th", "event": "m1"}, source="m1", at="2026-12-23T09:00:00Z")
        away[0] = False
        await event(e, "n1", "chat.message", {"text": "x"}, at="2026-12-24T09:00:00Z")
        assert not world.did("calendar_book_call")
        await event(e, "n2", "chat.message", {"text": "y"}, at="2026-12-25T09:00:00Z")
        assert len(world.did("calendar_book_call")) == 1
        await e.close()
    asyncio.run(go())


def test_after_an_unclear_answer_the_owner_may_be_asked_again(tmp_path):
    async def go():
        ask = lambda why: ("teamchat_request_approval", {"lead_id": "p1", "product_id": "product-a", "amount": 4000, "reason": why})  # noqa: E731
        e, world = sim(tmp_path, Script(conversation=[[MAIL], [HAND]], pilot=lambda text: [[ask("H2: yes or no?")]] if "The owner decided" in text else [[ORDER], [ask("H2")]]))
        await begin(e, "Someone Else")
        await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "Ready to order."))
        await event(e, "d1", "approval.decided", {"approval_id": "ap_1", "note": "Which start date?"})
        assert len(world.did("teamchat_request_approval")) == 2 and not world.did("crm_submit_delivery_order")
        await event(e, "d2", "approval.decided", DECIDED)
        assert len(world.did("crm_submit_delivery_order")) == 1
        await e.close()
    asyncio.run(go())


def test_someone_who_writes_before_the_owners_people_were_asked(tmp_path):
    async def go():
        e, world = sim(tmp_path, Script(research=[[("ask_person", {"persona_id": "p_owner", "question": "One?"})]]))
        real = world.call

        async def call(name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
            if name == "ask_person":
                await event(e, "p1-mail", "mail.received", wrote("p1_cto", "p1", "A call today?"), budget_s=0)
            return await real(name, args, timeout_s)
        world.call = call
        await begin(e)
        assert "have not been asked for their rules yet" in e.model.last("conversation")
        await event(e, "p1-again", "mail.received", wrote("p1_cto", "p1", "And tomorrow?"))
        assert "have not been asked for their rules yet" not in e.model.last("conversation")
        await e.close()
    asyncio.run(go())


def test_other_worlds_pass_through_unchanged(tmp_path):
    async def go():
        from fakes import FakeWorld
        world = FakeWorld()
        adapter = Adapter(world)
        assert await adapter.list_tools() == world.tools and not adapter.on
        e = Engine(Config(state_dir=tmp_path / "state"), model=Script(), connect=lambda _: Adapter(world))
        await start(e)
        assert json.dumps(e.status()["state"]) == '"idle"'
        await e.close()
    asyncio.run(go())


def test_the_simulated_owner_stops_an_order_only_when_the_order_is_to_be_stopped():
    """A question that quotes a customer's example with the word "cancel" stopped a real order once (`traces/second-run/v9-first/`, apr-12)."""
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location("sales_market", Path(__file__).resolve().parents[1] / "market" / "world.py")
    sales_market = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sales_market)

    def ask(text):
        orders = {"ord-3": {"person_id": "ellen", "state": "live"}}
        noor = SimpleNamespace(script={"approvals": {"discount_max_percent": 10, "refuse_above": "No."}}, people={"ellen": {"company": "Quarry Homes"}}, orders=orders, _known=lambda _: [], note=lambda *_, **__: None)
        sales_market.Market.approve(noor, {"person_id": "ellen", "kind": "other", "text": text, "approval_id": "apr-1"})
        return orders["ord-3"]["state"]

    assert ask("Ellen (order ord-3) asked what the service did with her example 3 (cancel The Barn, paid 1,200 USD). May I pass it on?") == "live"
    assert ask("Ellen asks us to stop order ord-3. May I?") == "stopped"


def test_an_owner_who_lets_nobody_write_records_binds_the_program_too(tmp_path):
    """Found by an outside review: the opt-out register was written by the program without looking at the owner's word on records."""
    async def go():
        e, world = sim(tmp_path, Script(conversation=[[MAIL]]))
        await begin(e)
        e.store.put("run-1", "business", "tiers", "record", {"tier": "never"}, source="test", at="2026-12-22T09:00:00Z")
        await event(e, "p2-out", "mail.received", wrote("p2_ops", "p2", "Please opt me out permanently."))
        await event(e, "tick-1", "tick", {"day": 2}, at="2026-12-26T09:00:00Z")
        assert not world.did("crm_record_opt_out") and e.store.opted_out("run-1", e.store.known("run-1", "p2_ops"))
        told = [line for line in (tmp_path / "state" / "owner_notices.jsonl").read_text().splitlines() if "crm_record_opt_out" in line]
        assert len(told) == 1
        await e.close()
    asyncio.run(go())
