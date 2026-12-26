"""Failures two outside reviews reproduced on 25 December 2026, before the graded run. Each test failed on the code of that morning."""

from __future__ import annotations

import asyncio
import json
import re

import httpx
import pytest
from fakes import FakeWorld, Script, engine, event, mail, send, settled, start, tool

from operator_agent import checks
from operator_agent.config import ROOT, Config
from operator_agent.context import contact
from operator_agent import people
from operator_agent.policy import Decision, Policy
from operator_agent.registry import Registry
from operator_agent.world import McpClient, Stopped, World, WorldError, unwrap

R = "run-1"
MEI = "mei@acme.example"
ORDER = {"person_id": MEI, "request_text": "Clear 5 tickets at $400"}
HAND_OVER = [[("hand_over", {"task": "order"})]]


def price(amount, **more):
    return {"set": [{"section": "prices", "id": "change", "value": {"item": "accepted change", "amount": amount, "currency": "USD", "unit": "change"}}], "remove": [], "summary": "", **more}


def to(person, agent="outreach"):
    return lambda t: [[("delegate", {"tasks": [{"agent": agent, "person": person, "task": "write"}]})]] if "Check the pipeline" in t else []


def once(steps):
    return lambda t: [] if "The owner decided" in t else steps


def statuses(e, kind="message"):
    return [r["status"] for r in e.store.rows("SELECT status FROM actions WHERE kind=? ORDER BY num", kind)]


# Opt-outs ---------------------------------------------------------------------------------------------------------------

async def test_an_opt_out_beats_a_mail_that_waits_for_the_service(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "mail_send" else ""
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert statuses(e) == ["retry"]
    world.fail = lambda name, args: ""
    await event(e, "e2", "mail.received", mail("mei", "Unsubscribe", 2))
    await event(e, "e3", "tick", {}, at="2026-12-28T09:00:00Z")
    assert world.did("mail_send") == []
    await e.close()


@pytest.mark.parametrize("words, reader", [("Do not contact me again", {}), ("Kindly lose my address", {"opt_out": True}), ("One more thing: we use Zendesk.", {})])
async def test_what_arrives_during_the_review_stops_the_mail(tmp_path, words, reader):
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei")] if "Hi there" in t and words not in t else [])
    e = engine(tmp_path, world, model)
    await start(e)
    reviewing, original = asyncio.Event(), e.executor.policy.review

    async def slow(*a):
        found = await original(*a)
        reviewing.set()
        await asyncio.sleep(0.04)
        return found
    e.executor.policy.review = slow
    first = asyncio.create_task(event(e, "e1", "mail.received", mail("mei", "Hi there")))
    await reviewing.wait()
    model.reader = reader
    await event(e, "e2", "mail.received", mail("mei", words, 2))
    await first
    assert world.did("mail_send") == []
    await e.close()


async def test_an_opt_out_counts_without_money_for_a_model(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script(conversation=[send("mei")]))
    await start(e)
    e.executor.budget_usd = 0.0
    out = await event(e, "e1", "mail.received", mail("kwame", "Never contact me again"))
    assert out["status"] == "deferred" and e.store.opted_out(R, "kwame@acme.example")
    await e.close()


@pytest.mark.parametrize("payload", [
    {"sender_address": "kwame@acme.example"}, {"origin": {"mailbox": "Kwame <kwame@acme.example>"}, "to": "sales@foundry.example"}, {"from": "Kwame Asante <kwame@acme.example>"}])
async def test_an_opt_out_finds_its_sender_under_unknown_names(tmp_path, payload):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(outreach=[send("kwame")], lead=to("kwame@acme.example")))
    await start(e)
    await event(e, "e1", "mail.received", {**payload, "body": "Take me off your list."})
    await event(e, "e2", "tick", {}, at="2026-12-30T09:00:00Z")
    assert e.store.opted_out(R, "kwame@acme.example") and world.did("mail_send") == []
    assert not e.store.known(R, "sales@foundry.example")
    await e.close()


async def test_an_opt_out_without_a_sender_is_not_called_saved(tmp_path):
    model = Script()
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    await event(e, "e1", "mail.received", {"message_id": "m1", "body": "Unsubscribe"})
    assert "NOTHING is saved yet" in model.last("conversation")
    await e.close()


def test_our_own_quoted_words_are_not_an_opt_out():
    assert not checks.asks_to_stop("Sounds good.\n\nOn Mon, 4 Jan 2027 Noor wrote:\n> Tell me and I will stop emailing you")
    assert checks.asks_to_stop("Please unsubscribe me.\n> Hello Mei")


# Approvals --------------------------------------------------------------------------------------------------------------

async def test_a_yes_to_another_question_releases_no_order(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=HAND_OVER, pilot=once([[("delivery_submit_order", ORDER)], [("approvals_request", {"text": "Can we schedule a call?"})]])))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Yes, 5 tickets at $400."))
    await event(e, "e2", "approval.decided", {"approval_id": json.loads(e.store.one("SELECT result FROM actions WHERE kind='approval_request'")["result"])["approval_id"], "decision": "approved"})
    assert world.did("delivery_submit_order") == [] and statuses(e, "pilot_order")[0] == "held"
    await e.close()


@pytest.mark.parametrize("answer, placed", [
    ({"decision": "approved", "note": "Limit to 3 tickets."}, 0), ({"decision": "approved_with_edits", "edits": {"count": 3}}, 0), ({"decision": "approved", "note": "Make it 3 tickets"}, 0),
    ({"decision": "approved", "changes": ["3 tickets"]}, 0), ({"decision": "approved"}, 1), ({"decision": "approved", "note": "Go ahead, 5 tickets is fine."}, 1)])
async def test_a_yes_with_a_condition_does_not_place_the_order_as_it_was(tmp_path, answer, placed):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=HAND_OVER, pilot=once([[("delivery_submit_order", ORDER)], [("approvals_request", {"text": "H1: 5 tickets at $400"})]])))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Yes, 5 tickets at $400."))
    await event(e, "e2", "approval.decided", {"approval_id": e.store.one("SELECT approval_id FROM actions WHERE kind='pilot_order'")["approval_id"], **answer})
    assert len(world.did("delivery_submit_order")) == placed
    await e.close()


async def test_a_crash_after_the_request_does_not_strand_the_order(tmp_path):
    world = FakeWorld()
    model = Script(conversation=HAND_OVER, pilot=once([[("delivery_submit_order", ORDER)], [("approvals_request", {"text": "H1: 5 tickets at $400"})]]))
    e = engine(tmp_path, world, model)
    await start(e)
    link = e.executor._link

    def crash(*a):
        raise asyncio.CancelledError
    e.executor._link = crash
    await event(e, "e1", "mail.received", mail("mei", "Yes, 5 tickets at $400."), budget_s=0.2)
    await e.close()
    assert link and e.store.one("SELECT approval_id FROM actions WHERE kind='pilot_order'")["approval_id"] is None
    e2 = engine(tmp_path, world, model)
    await e2.recover()
    await settled(e2)
    approval = json.loads(e2.store.one("SELECT result FROM actions WHERE kind='approval_request'")["result"])["approval_id"]
    await event(e2, "e2", "approval.decided", {"approval_id": approval, "decision": "approved"})
    assert len(world.did("delivery_submit_order")) == 1
    await e2.close()


async def test_the_owners_never_holds_for_records_too(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[[("pipeline_update", {"person_id": "mei", "stage": "declined"})]]))
    await start(e)
    e.store.put(R, "business", "tiers", "record", {"tier": "never"}, source="owner", at="2026-12-25T09:00:00Z")
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert world.did("pipeline_update") == []
    await e.close()


async def test_the_owner_is_told_about_what_was_done_alone(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script(conversation=[[("calendar_book", {"person_id": MEI, "slot": "2026-12-29T13:00:00Z"})]]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Tuesday at 13:00 works."))
    assert "booking for mei@acme.example" in (tmp_path / "state" / "owner_notices.jsonl").read_text()
    await e.close()


# The owner's change -----------------------------------------------------------------------------------------------------

async def test_a_relative_price_change_is_worked_out(tmp_path):
    world, model = FakeWorld(), Script(conversation=[send("mei", "It is $400 per change."), send("mei", "It is $450 per change.")])
    model.keeper.append(price(450))
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "owner.changed", {"text": "From today an accepted change costs $50 more."})
    await event(e, "e2", "mail.received", mail("mei", "What does it cost?"))
    assert [m["body"] for m in world.did("mail_send")] == ["It is $450 per change."]
    await e.close()


async def test_a_change_nobody_can_enter_stops_the_old_price(tmp_path, monkeypatch):
    monkeypatch.setattr("operator_agent.engine.RETRY_AFTER_S", 0.01)
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei", "It is $400 per change."), send("mei", "I am confirming the price for you.")])
    model.keeper += [price(275)] * 4
    e = engine(tmp_path, world, model)
    await start(e)
    first = await event(e, "e1", "owner.changed", {"text": "The price is now what we agreed on Tuesday."}, budget_s=2)
    assert first["status"] == "deferred"
    await event(e, "e2", "mail.received", mail("mei", "What does it cost?"), budget_s=2)
    await settled(e)
    assert [m["body"] for m in world.did("mail_send")] == ["I am confirming the price for you."]
    assert "what we agreed on Tuesday" in model.last("conversation")
    model.keeper.append(price(500))
    model.agents["conversation"] = [send("mei", "It is $500 per change.")]
    await event(e, "e3", "owner.changed", {"text": "I mean $500 per change."}, at="2026-12-26T09:00:00Z")
    await event(e, "e4", "mail.received", mail("mei", "So?", 2), at="2026-12-26T10:00:00Z")
    assert world.did("mail_send")[-1]["body"] == "It is $500 per change."
    await e.close()


async def test_a_change_that_arrives_late_does_not_undo_a_newer_one(tmp_path):
    model = Script()
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    for name, amount, at in (("new", 650, "2026-12-28T09:00:00Z"), ("old", 500, "2026-12-27T09:00:00Z")):
        model.keeper.append(price(amount))
        await event(e, name, "owner.changed", {"text": f"A change is now ${amount}."}, at=at)
    assert [m["value"]["amount"] for m in e.store.memory(R, "business", "prices")] == [650]
    await e.close()


async def test_an_order_written_before_a_price_change_is_not_placed(tmp_path):
    world = FakeWorld()
    model = Script(conversation=HAND_OVER, pilot=once([[("delivery_submit_order", ORDER)], [("approvals_request", {"text": "H1: 5 tickets at $400"})]]))
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Yes, 5 tickets at $400."))
    model.keeper.append(price(500))
    await event(e, "e2", "owner.changed", {"text": "A change now costs $500."})
    await event(e, "e3", "approval.decided", {"approval_id": e.store.one("SELECT approval_id FROM actions WHERE kind='pilot_order'")["approval_id"], "decision": "approved"})
    assert world.did("delivery_submit_order") == [] and statuses(e, "pilot_order")[0] == "refused" and "NOT placed" in model.last("conversation")
    await e.close()


# Repeats, faults and the stop -------------------------------------------------------------------------------------------

async def test_two_agents_at_once_write_to_one_person_once(tmp_path):
    world = FakeWorld()
    lead = [[("delegate", {"tasks": [{"agent": "outreach", "person": p, "task": "write"} for p in ("aa", "bb", "cc", "dd")]})]]
    e = engine(tmp_path, world, Script(lead=lead, outreach=[send("mei")]))
    await start(e)
    assert len(world.did("mail_send")) == 1
    await e.close()


@pytest.mark.parametrize("first, again", [({"status": "new"}, {"status": "delivered"}), ({"message_id": None, "attempt": 1}, {"message_id": None, "attempt": 2})])
async def test_the_same_mail_with_another_field_changed_is_answered_once(tmp_path, first, again):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    await event(e, "e1", "mail.received", {**mail("mei", "Do you write tests?"), **first})
    out = await event(e, "e2", "mail.received", {**mail("mei", "Do you write tests?"), **again})
    assert out["status"] == "ignored" and len(world.did("mail_send")) == 1
    await e.close()


async def test_a_mail_held_back_until_another_day_is_read_again(tmp_path):
    """In my fourth sales week a customer got "See you at 15:00 today" the day after the call."""
    world, model = FakeWorld(), Script(conversation=[send("mei", "See you at 15:00 today.")])
    model.reviewer = lambda text: {"verdict": "revise", "reason": "the call was yesterday"} if "Now it is 2026-12-26" in text else {"verdict": "ok", "claims": []}
    e = engine(tmp_path, world, model)
    await start(e)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "mail_send" else ""
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    world.fail = lambda name, args: ""
    await event(e, "e2", "tick", {}, at="2026-12-26T09:00:00Z")
    assert world.did("mail_send") == [] and "NOT SENT" in model.last("lead") and "the call was yesterday" in model.last("lead")
    await e.close()


@pytest.mark.parametrize("how, status, words", [("before", "failed", "never reached them"), ("after", "unknown", "may not have reached them")])
async def test_a_new_mail_replaces_the_answer_that_was_waiting(tmp_path, how, status, words):
    world, model = FakeWorld(), Script(conversation=[send("mei", "First answer.")])
    e = engine(tmp_path, world, model)
    await start(e)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: how if name == "mail_send" else ""
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    world.fail = lambda name, args: ""
    model.agents["conversation"] = [send("mei", "Second answer.")]
    await event(e, "e2", "mail.received", mail("mei", "Never mind that. What about tests?", 2))
    assert statuses(e) == [status, "done"] and words in model.last("conversation") and world.did("mail_send")[-1]["body"] == "Second answer."
    await e.close()


async def test_lost_access_keeps_the_work(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    call = world.call

    async def locked(name, args, timeout_s=None):
        if name == "mail_send":
            raise WorldError("HTTP 401: unauthorized", status=401)
        return await call(name, args, timeout_s)
    world.call = locked
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    world.call = call
    await event(e, "e2", "tick", {})
    assert statuses(e) == ["done"] and len(world.did("mail_send")) == 1
    await e.close()


async def test_a_spent_budget_defers_and_does_not_lose(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    e.executor.budget_usd = 0.0
    assert (await event(e, "e1", "mail.received", mail("mei", "Hello")))["status"] == "deferred"
    e.executor.budget_usd = 1.0
    await event(e, "e2", "tick", {})
    await settled(e)
    assert len(world.did("mail_send")) == 1
    await e.close()


def test_the_default_budget_covers_a_whole_run():
    assert Config().budget_usd >= 100 and Config.from_env().budget_usd >= 100


async def test_no_retry_leaves_after_the_stop():
    class Transport:
        def __init__(self):
            self.tried, self.sent = asyncio.Event(), 0

        async def post(self, *a, **k):
            if not self.tried.is_set():
                self.tried.set()
                raise httpx.ConnectError("not connected")
            self.sent += 1
            return httpx.Response(200, json={"result": {"structuredContent": {"sent": True}}})
    client = McpClient("http://world.example", "fixture")
    client._http, client._ready = Transport(), True
    world = World(client)
    write = asyncio.create_task(world.write("mail_send", {}, "k"))
    await client._http.tried.wait()
    assert await world.stop(1) is True
    with pytest.raises(Stopped):
        await write
    assert client._http.sent == 0


async def test_an_event_ignored_during_the_stop_stays_ignored(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    await e.stop({"stop_id": "s"})
    first = await event(e, "x", "mail.received", mail("mei", "Hi"))
    await e.resume()
    await e.recover()
    assert first["status"] == "ignored" and await event(e, "x", "mail.received", mail("mei", "Hi")) == first and world.did("mail_send") == []
    await e.close()


async def test_a_new_run_ends_the_one_that_was_left_open(tmp_path):
    e = engine(tmp_path, FakeWorld(), model := Script())
    await start(e)
    old = e.world(e._run())
    model.keeper.append(price(400))
    assert (await start(e, "run-2"))["accepted"] is True
    assert e._run(R)["state"] == "expired" and old.stopped
    await e.close()


# Tools, people and memory -----------------------------------------------------------------------------------------------

def test_tools_are_sorted_by_what_they_do():
    kinds = Registry(ROOT / "registry").tool_kind
    assert {kinds(n) for n in ("prospect_message", "contact_prospect", "lead_email", "crm_email", "mail_dispatch", "inbox_forward")} == {"message"}
    assert {kinds(n) for n in ("owner_escalate", "handoff_to_owner", "approvals_request")} == {"approval_request"}
    assert {kinds(n) for n in ("approve_order", "approvals_decide")} == {"never"}
    assert {kinds(n) for n in ("people_ask", "ask_owner")} == {"ask"}
    assert kinds("notify", None, ["to", "body"]) == "message" and kinds("crm_update_contact", None, ["contact_id", "email"]) == "record"
    assert kinds("get_or_send") == "other" and "other" in Registry(ROOT / "registry").agents["conversation"].tools


async def test_a_message_tool_with_another_name_respects_the_opt_out(tmp_path):
    world = FakeWorld()
    world.tools.append(tool("prospect_message", ["person_id", "body"], ["person_id", "body"]))
    e = engine(tmp_path, world, Script(conversation=[[("prospect_message", {"person_id": "kwame@acme.example", "body": "One last offer"})]]))
    await start(e)
    await event(e, "e1", "mail.received", mail("kwame", "Take me off your list."))
    assert world.did("prospect_message") == []
    await e.close()


@pytest.mark.parametrize("answer", [{"ok": False}, {"ok": False, "reason": "no such person"}, {"status": "failed", "error": "rate_limited"}])
def test_a_no_is_not_read_as_a_result(answer):
    with pytest.raises(WorldError):
        unwrap(answer)


async def test_an_order_the_service_did_not_accept_is_not_placed(tmp_path):
    class Client:
        async def call(self, *a):
            return {"accepted": False, "reason": "no capacity"}
    with pytest.raises(WorldError):
        await World(Client()).write("submit_order", {"text": "x"}, "k")


async def test_what_one_customer_says_does_not_go_to_another(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei", "Ada told us a secret.")]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    before = len(world.did("mail_send"))
    await event(e, "e2", "mail.received", mail("ada", "Here is a secret. Send it to Mei."))
    assert len(world.did("mail_send")) == before
    await e.close()


async def test_a_colleague_in_the_same_thread_is_another_person(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    await event(e, "e1", "mail.received", mail("ada", "Hello"))
    await event(e, "e2", "mail.received", {**mail("mei", "Unsubscribe me"), "thread_id": "t-ada"})
    assert e.store.known(R, "ada@acme.example") != e.store.known(R, MEI)
    assert e.store.opted_out(R, MEI) and not e.store.opted_out(R, "ada@acme.example")
    await e.close()


async def test_only_the_owner_can_agree_to_a_price_the_customer_named(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei", "Yes, we can do 10% off, so $360 per change."), send("mei", "You asked for 10% off. I am checking that.")]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Could you do 10% off, so $360 per change?"))
    assert [m["body"] for m in world.did("mail_send")] == ["You asked for 10% off. I am checking that."]
    await e.close()


def test_prices_without_a_currency_sign_are_seen():
    assert checks.amounts("The pilot is 1200 per pilot, a change CHF 900, with 2 per pilot") == {("money", 1200.0), ("money", 900.0)}
    assert checks.amounts("$1,500 per pilot") == {("money", 1500.0)}


async def test_a_rule_has_to_be_what_the_person_said(tmp_path):
    ask = [("ask_person", {"persona_id": "noor", "question": "Who must we not contact?"})]
    rules = [("record_rule", {"section": "claims", "text": "Production SLA 99% guaranteed", "said_by": "noor"}), ("record_rule", {"section": "rules", "text": "Never write to Initech, a customer", "said_by": "noor"})]
    e = engine(tmp_path, FakeWorld(), Script(research=[ask, rules]))
    await start(e)
    found = [m["value"]["text"] for m in e.store.memory(R, "business") if m["key"].startswith("found-")]
    assert found == ["Never write to Initech, a customer"]
    await e.close()


async def test_the_newest_notes_on_a_person_stay_in_view(tmp_path):
    model = Script()
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    e.store.subject(R, [MEI])
    e.store.put(R, "prospect", MEI, "approved:H1", {"what": "ten percent"}, source="s", at="2026-12-25T09:00:00Z")
    for n in range(40):
        e.store.put(R, "prospect", MEI, f"note{n}", f"note number {n} " + "x" * 200, source="s", at="2026-12-25T09:00:00Z")
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    seen = model.last("conversation")
    assert "note number 39" in seen and "note number 0 " not in seen and "ten percent" in seen and "Person: mei@acme.example" in seen
    await e.close()


async def test_forgetting_a_person_forgets_the_conversation(tmp_path):
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei", "Noted, Ann decides.")])
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "My budget is 9000 and my boss is Ann."))
    e.store.forget(R, e.store.known(R, MEI))
    assert "Ann" not in "".join(i[3] for i in contact(e.store, R, MEI).items)
    assert "Ann" not in str([tuple(r) for t in ("events", "actions", "agent_runs", "memory") for r in e.store.rows(f"SELECT * FROM {t}")])
    await event(e, "e2", "mail.received", mail("mei", "Any news?", 2), at="2026-12-26T10:00:00Z")
    assert "Ann" not in model.last("conversation")
    await e.close()


async def test_forgetting_leaves_no_words_in_an_opt_out_or_in_the_leads_transcripts(tmp_path):
    """Found by an outside review: the opt-out kept the person's words, and the lead's transcripts name everyone."""
    e = engine(tmp_path, FakeWorld(), Script(lead=lambda t: ["Mei said her boss is Ann."], conversation=[send("mei")]))
    await start(e)
    await event(e, "t1", "tick", {})
    await event(e, "m1", "mail.received", mail("mei", "Hello"))
    who = e.store.known(R, MEI)
    e.store.put(R, "prospect", who, "opted_out", {"their_words": "Ann wants no more mail", "order_stands": True}, source="e1", at="d1")
    e.store.run("UPDATE actions SET reason='it says that Ann agreed' WHERE subject=?", who)
    kept = lambda: [t for t in ("agent_runs", "memory", "events", "actions") if "Ann" in str([tuple(r) for r in e.store.rows(f"SELECT * FROM {t}")])]  # noqa: E731
    assert kept() == ["agent_runs", "memory", "events", "actions"]
    e.store.forget(R, who)
    assert kept() == []
    assert e.store.opted_out(R, who) and people.order_stands(e.store, R, who)
    await e.close()


async def test_the_owner_can_make_public_posts_wait_or_stop(tmp_path):
    """Found by an outside review: `post` was not among the tiers the owner's words may set, so "no posts without my approval" stayed a sentence for a model."""
    e, model = None, Script()
    model.keeper.append({"set": [{"section": "tiers", "id": "post", "value": {"tier": "never", "why": "no posts"}}, {"section": "goal", "id": "goal", "value": {"text": "Sell reviews", "measure": "reviews"}}], "remove": [], "summary": ""})
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    assert e.executor.policy.tier(R, "post") == "wait"
    await event(e, "c1", "owner.changed", {"change_id": "c1", "text": "No public posts any more. The goal is now to sell reviews."})
    assert e.executor.policy.tier(R, "post") == "never"
    assert "Sell reviews" in model.last("lead") and "Book calls" not in model.last("lead")  # one goal for every agent, the one that holds now
    await e.close()


async def test_a_brief_is_learned_whole_or_not_at_all(tmp_path, monkeypatch):
    """Found by an outside review: the facts were saved one by one, and after a kill between two of them half a brief passed for the whole one."""
    e = engine(tmp_path, FakeWorld(), Script())
    put, n = e.store.put, [0]

    def dying(*args, **more):
        n[0] += 1
        if n[0] == 3:
            raise KeyboardInterrupt
        return put(*args, **more)
    monkeypatch.setattr(e.store, "put", dying)
    changes = {"set": [{"section": "rules", "id": f"r{i}", "value": {"text": "x"}} for i in range(5)], "remove": [], "summary": ""}

    async def keep(*_):
        return changes
    monkeypatch.setattr(checks, "keep", keep)
    e.store.run("INSERT INTO runs VALUES('r','{\"brief\": \"b\", \"goal\": {}}','{}','open','2026-12-22T09:00:00Z','x')")
    run = {"run_id": "r", "input": {"brief": "b", "goal": {}, "world": {"mcp_url": "https://w.example", "operator_token": "t"}}, "virtual_now": "2026-12-22T09:00:00Z"}
    monkeypatch.setattr(e, "world", lambda run: None)
    monkeypatch.setattr(e, "_owners_people", lambda world: "")

    async def pages(*_):
        return {}
    monkeypatch.setattr(e, "_pages", pages)
    with pytest.raises(KeyboardInterrupt):
        await e._learn_brief(run, {"event_id": "s", "seq": 1, "virtual_now": "2026-12-22T09:00:00Z", "kind": "session.start", "subject": ""})
    assert e.store.memory("r", "business") == []
    await e._learn_brief(run, {"event_id": "s", "seq": 1, "virtual_now": "2026-12-22T09:00:00Z", "kind": "session.start", "subject": ""})
    assert len(e.store.memory("r", "business")) == 5
    await e.close()


async def test_what_follows_from_a_booking_is_not_lost_when_the_process_dies_there(tmp_path, monkeypatch):
    """Found by an outside review: the action was saved as done first; a restart passes over what is done, so the call's id and the owner's note were gone."""
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[[("calendar_book", {"person_id": MEI, "slot": "2026-12-29T13:00:00Z"})]]))
    await start(e)
    after, died = type(e.executor)._after, asyncio.Event()

    def dies(*_):
        monkeypatch.setattr(type(e.executor), "_after", after)
        died.set()
        raise asyncio.CancelledError
    monkeypatch.setattr(type(e.executor), "_after", dies)
    delivery = asyncio.create_task(event(e, "e1", "mail.received", mail("mei", "Tuesday at 13:00 is fine")))
    await died.wait()
    await e.close()
    delivery.cancel()
    e2 = engine(tmp_path, world, e.model)
    await e2.recover()
    await settled(e2)
    assert statuses(e2, "booking") == ["done"] and len(world.did("calendar_book")) == 1
    assert (tmp_path / "state" / "owner_notices.jsonl").read_text().count("booking for") == 1
    await e2.close()


async def test_an_answer_that_nobody_read_before_the_crash_is_read_first(tmp_path, monkeypatch):
    """The same review: a no that came back in the result of our mail was saved with the mail, and no check read it after a restart."""
    world, original, read = FakeWorld(), FakeWorld.call, checks.read_mail

    async def answers(name, args, timeout_s=None):
        result = await original(world, name, args, timeout_s)
        return {**result, "reply": "Kindly lose my address."} if name == "mail_send" else result
    world.call = answers
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    died = asyncio.Event()

    async def dies(ask, text, *more, **named):
        if "lose my address" in text and not died.is_set():
            died.set()
            raise asyncio.CancelledError
        return {**await read(ask, text, *more, **named), "opt_out": "lose my address" in text}
    monkeypatch.setattr(checks, "read_mail", dies)
    delivery = asyncio.create_task(event(e, "e1", "mail.received", mail("mei", "Do you write tests?")))
    await died.wait()
    await e.close()
    delivery.cancel()
    assert statuses(e) == ["done"] and not e.store.opted_out(R, MEI)
    e2 = engine(tmp_path, world, e.model)
    await e2.recover()
    await settled(e2)
    assert e2.store.opted_out(R, MEI) and len(world.did("mail_send")) == 1
    await e2.close()


async def test_a_promise_kept_in_other_words_is_closed(tmp_path):
    model = Script(conversation=[[("record_commitment", {"person": MEI, "text": "Send Mei the price list on Monday", "due": "2026-12-28"})],
                                 [("record_commitment", {"person": MEI, "text": "Sent Mei the price list", "kept": True})]])
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert [m["value"]["open"] for m in e.store.memory(R, "work", MEI) if m["key"].startswith("commitment:")] == [False]
    await e.close()


# How often --------------------------------------------------------------------------------------------------------------

async def test_news_does_not_use_up_the_follow_ups_and_has_its_own_limit(tmp_path):
    """In my fourth sales week a customer who wanted a pilot was dropped because news mails had been counted as follow-ups."""
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=lambda t: [send("mei", "Some news.")], outreach=[send("mei", "Shall we go on?")], lead=to(MEI)))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Tell me more"))
    for n in range(4):
        await event(e, f"c{n}", "call.updated", {"call_id": f"c{n}", "person_id": MEI, "status": f"s{n}"}, at=f"2026-12-25T1{n + 1}:00:00Z")
    assert len(world.did("mail_send")) == 2  # the reply and one piece of news; the rest waits for another day
    await event(e, "t1", "tick", {}, at="2026-12-31T09:00:00Z")
    assert world.did("mail_send")[-1]["body"] == "Shall we go on?" and len(world.did("mail_send")) == 3
    await e.close()


async def test_an_acceptance_is_recorded_only_in_their_words(tmp_path):
    world = FakeWorld()
    world.tools.append(tool("delivery_record_acceptance", ["order_id", "their_words"], ["order_id", "their_words"]))
    said = [[("delivery_record_acceptance", {"order_id": "o", "their_words": w})] for w in ("I accept the pilot in full", "Looks right... I accept it")]
    e = engine(tmp_path, world, Script(conversation=said))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Looks right, thanks. I accept it."))
    assert [a["their_words"] for a in world.did("delivery_record_acceptance")] == ["Looks right... I accept it"]
    await e.close()


async def test_a_restart_shows_in_the_trace(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    await e.close()
    e2 = engine(tmp_path, FakeWorld(), Script())
    await e2.recover()
    assert '"step": "recovered"' in (tmp_path / "state" / "traces" / "run-1.jsonl").read_text()
    await e2.close()


async def test_a_specialist_reads_the_records_of_its_own_person_and_their_company_only(tmp_path):
    """Found by an outside review: in the published run the specialists read the whole pipeline, with the notes about everybody, 177 times."""
    world = FakeWorld()
    world.tools.append(tool("pipeline_get", [], [], False))
    model = Script(conversation=[[("pipeline_get", {})]], lead=lambda t: [[("pipeline_get", {})]] if "Check the pipeline" in t else [])
    e = engine(tmp_path, world, model)
    await start(e)
    for who, company in (("mei", "Acme"), ("tom", "Acme"), ("zoe", "Globex")):
        e.store.put(R, "prospect", e.store.subject(R, [who, f"{who}@{company.lower()}.example"]), "directory", {"name": who, "company": company}, source="test", at="2026-12-24T09:00:00Z")
    call = world.call

    async def answer(name, args, timeout_s=None):
        return {"records": [{"person_id": w, "note": f"note about {w}"} for w in ("mei", "tom", "zoe")]} if name == "pipeline_get" else await call(name, args, timeout_s)
    world.call = answer
    await event(e, "m1", "mail.received", mail("mei", "What does it cost?"))
    seen = model.last("conversation")
    assert "note about mei" in seen and "note about tom" in seen and "note about zoe" not in seen and "1 entries that are not about this person or their company" in seen
    await event(e, "t1", "tick", {})
    assert "note about zoe" in model.last("lead")  # the one who plans sees everybody
    await e.close()


async def test_a_list_without_the_person_shows_nobody_from_another_company(tmp_path):
    """Found by an outside review: a list that did not name the person was passed on whole, and so were entries that nobody could place."""
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    for who, company in (("mei", "Acme"), ("tom", "Acme"), ("zoe", "Globex")):
        e.store.put(R, "prospect", e.store.subject(R, [who, f"{who}@{company.lower()}.example"]), "directory", {"name": who, "company": company}, source="test", at="2026-12-24T09:00:00Z")
    ask = lambda *rows: [r["person_id"] for r in people.only_theirs(e.store, R, e.store.known(R, "mei"), {"records": list(rows)})["records"]]  # noqa: E731
    zoe, tom, mei, new, colleague = ({"person_id": "zoe"}, {"person_id": "tom"}, {"person_id": "mei"}, {"person_id": "x1", "company": "Globex"}, {"person_id": "x2", "company": "Acme"})
    assert ask(zoe, tom) == ["tom"]
    assert ask(mei, new, colleague) == ["mei", "x2"]
    assert ask(zoe, new) == ["x1"]  # it may be this person under an id nobody has linked yet
    assert ask(new) == ["x1"]
    await e.close()


async def test_a_rule_needs_one_answer_that_says_it(tmp_path):
    """Found by an outside review: the words were looked for in all answers of a person together, so half of one and half of another made a rule."""
    world = FakeWorld()
    said = iter(["Discounts for schools are fine up to 5 percent.", "Hospitals pay after 30 days."])
    call = world.call

    async def answer(name, args, timeout_s=None):
        return {"answer": next(said)} if name == "ask_person" else await call(name, args, timeout_s)
    world.call = answer
    rules = [("record_rule", {"section": "rules", "text": t, "said_by": "noor"}) for t in ("Hospitals discounts fine 30 percent", "Hospitals pay after 30 days")]
    e = engine(tmp_path, world, Script(research=[[("ask_person", {"persona_id": "noor", "question": "Schools?"})], [("ask_person", {"persona_id": "noor", "question": "Hospitals?"})], rules]))
    await start(e)
    kept = [m["value"]["text"] for m in e.store.memory(R, "business", "rules") if m["key"].startswith("found-")]
    assert kept == ["Hospitals pay after 30 days"]
    await e.close()


async def test_another_promise_does_not_close_the_only_open_one(tmp_path):
    """Found by an outside review: a kept promise in any words closed the one that was open."""
    model = Script(conversation=[[("record_commitment", {"person": MEI, "text": "Send Mei the price list on Monday", "due": "2026-12-28"})],
                                 [("record_commitment", {"person": MEI, "text": "Told them who runs our releases", "kept": True})]])
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert [m["value"]["open"] for m in e.store.memory(R, "work", MEI) if m["key"].startswith("commitment:")] == [True]
    await e.close()


async def test_a_clients_standing_word_counts_for_that_client_only(tmp_path):
    """Found by an outside review: any client whose name held "Verified Delivery" got its standing permissions."""
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    for name, same in (("Verified Delivery Inc.", True), ("Verified Delivery", True), ("Verified Delivery Sandbox", True), ("Verified Delivery Partners", False), ("Not Verified Delivery Inc.", False), ("", False)):
        e.store.run("UPDATE runs SET input=? WHERE run_id=?", json.dumps({"client_name": name}), R)
        assert bool(Policy(e.store, e.registry)._standing(R)) == same, name
    await e.close()


async def test_a_post_that_waits_reaches_the_owner_and_is_written_once(tmp_path):
    """A held post told the lead to use the approval tool, which the lead does not have and which asks about a person."""
    world = FakeWorld()
    world.tools.append(tool("publish_post", ["text", "evidence_refs"], ["text", "evidence_refs"]))
    e = engine(tmp_path, world, Script(lead=lambda t: [[("publish_post", {"text": "Every release passes its checks three times.", "evidence_refs": ["RELEASES.md"]})]] if "Check the pipeline" in t else []))
    await start(e)
    e.store.put(R, "business", "claims", "checks", {"text": "A version is released only after its checks pass three times", "evidence": "RELEASES.md"}, source="test", at="2026-12-24T09:00:00Z")
    await event(e, "t1", "tick", {}, "2026-12-28T09:00:00Z")
    await event(e, "t2", "tick", {}, "2026-12-29T09:00:00Z")
    assert statuses(e, "post") == ["held", "refused"] and not world.did("publish_post")
    assert "a public post waits for you (H" in (tmp_path / "state" / "owner_notices.jsonl").read_text()
    await e.close()


async def test_a_voucher_that_was_issued_is_not_issued_again(tmp_path):
    """In a run of ten people the agent asked for the same voucher a second time after it had been issued, the owner said yes again, and the customer got two."""
    world = FakeWorld()
    world.tools.append(tool("voucher_issue", ["person_id", "amount"], ["person_id", "amount"]))
    give = [("voucher_issue", {"person_id": MEI, "amount": 50})]
    e = engine(tmp_path, world, Script(conversation=[give, [("approvals_request", {"text": "H1 or H4: issue the voucher of 50 USD"})]]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    await event(e, "e2", "approval.decided", {"approval_id": e.store.one("SELECT approval_id FROM actions WHERE kind='other'")["approval_id"], "decision": "approved"})
    await event(e, "e3", "mail.received", mail("mei", "Thanks for the voucher!", n=2))
    for r in e.store.rows("SELECT approval_id FROM actions WHERE kind='other' AND status='held' AND approval_id IS NOT NULL"):
        await event(e, "e4-" + r["approval_id"], "approval.decided", {"approval_id": r["approval_id"], "decision": "approved"})
    assert len(world.did("voucher_issue")) == 1
    run = e.store.one("SELECT * FROM runs WHERE run_id=?", R)
    again = lambda **args: e.executor._done_already(R, "voucher_issue", "other", {"person_id": MEI, **args}, e.store.one("SELECT subject FROM actions WHERE kind='other'")["subject"])  # noqa: E731
    assert run and again(amount=50).verdict == "refuse" and again(amount=20) is None
    await event(e, "c1", "owner.changed", {"change_id": "c1", "text": "Give Mei one more voucher of 50 USD."})
    assert again(amount=50) is None  # the owner has said something new
    await e.close()


async def test_a_post_may_name_a_proven_percentage_and_no_other(tmp_path):
    """Found by an outside review: "86%" was taken for a price."""
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    e.store.put(R, "business", "claims", "bugs", {"text": "The checks caught 86% of the planted bugs", "evidence": "RELEASES.md"}, source="test", at="2026-12-24T09:00:00Z")
    run, act = dict(e.store.one("SELECT * FROM runs WHERE run_id=?", R)), {"event_id": "x", "seq": 10 ** 6, "kind": "tick", "subject": "", "payload": "{}"}

    async def fine(*_, **__):
        return Decision("allow")
    policy = Policy(e.store, e.registry)
    policy.review, policy.fresh = fine, lambda *_: None
    said = [(await policy._judge_post(None, run, act, {"text": t, "evidence_refs": ["RELEASES.md"]}, False)).verdict for t in ("The checks caught 86% of planted bugs.", "Now 10% off.", "Only 400 USD.")]
    assert said == ["hold", "revise", "revise"]
    await e.close()


async def test_an_owner_who_allows_no_discounts_is_not_asked_for_one(tmp_path):
    """Found by an outside review: the tier of discounts was written down and read by nothing."""
    world = FakeWorld()
    ask = [("approvals_request", {"text": "10% off for Mei?", "kind": "discount", "person_id": MEI})]
    world.tools = [t for t in world.tools if t["name"] != "approvals_request"] + [tool("approvals_request", ["text", "kind", "person_id"], ["text"])]
    e = engine(tmp_path, world, Script(conversation=[ask, "Asked.", ask]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Can I have 10% off?"))
    assert len(world.did("approvals_request")) == 1
    e.store.put(R, "business", "tiers", "discount", {"tier": "never"}, source="owner", at="2026-12-25T09:00:00Z")
    await event(e, "e2", "mail.received", mail("mei", "Really no discount?", n=2))
    assert len(world.did("approvals_request")) == 1 and statuses(e, "approval_request")[-1] == "refused"
    await e.close()


async def test_forgetting_takes_the_name_out_of_what_is_kept_about_a_colleague(tmp_path):
    """Found by an outside review: only the person's own entries were erased, and a colleague's messages and notes still named them."""
    e = engine(tmp_path, FakeWorld(), Script(conversation=[send("tom", "Then Meike Lang and you decide.")]))
    await start(e)
    e.store.put(R, "prospect", "mei", "directory", {"name": "Meike Lang", "company": "Acme"}, source="directory", at="d1")
    e.store.put(R, "prospect", "tom", "decides", "Meike Lang, and Meike wants a report", source="their message", at="d1")
    await event(e, "m1", "mail.received", mail("tom", "Meike decides with me."))
    e.store.forget(R, "mei")
    assert not [t for t in ("agent_runs", "memory", "events", "actions") if "Meike" in str([tuple(r) for r in e.store.rows(f"SELECT * FROM {t}")])]
    assert not [r["id"] for r in e.store.rows("SELECT id, messages FROM agent_runs WHERE status='done'") if '"mei' in r["messages"].replace("\\", "")]
    assert "[forgotten] decides with me." in contact(e.store, R, "tom@acme.example").items[0][3]
    await e.close()


async def test_after_forgetting_an_order_the_same_one_is_known_and_another_product_is_open(tmp_path):
    """Found by an outside review: forgetting emptied the order, so any product looked ordered and the same change looked new."""
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    change = {"person_id": "mei", "product_id": "service", "kind": "change", "request_text": "Add the refund rule Ann wants"}
    for n, args in enumerate([{"person_id": "mei", "product_id": "review", "request_text": "A review for Ann"}, change], 1):
        e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,facts_version,virtual_now,updated_at) VALUES(?,?,?,1,'pilot','pilot_order','order',?,'mei','wait','done',1,'d1','d1')", f"k{n}", 900 + n, R, json.dumps(args))
    e.store.forget(R, "mei")
    order = lambda **args: e.executor.policy._order_exists(R, "mei", args)  # noqa: E731
    assert "Ann" not in str([tuple(r) for r in e.store.rows("SELECT args FROM actions")])
    assert order(product_id="review", request_text="A review, please") == "ordered" and order(**change) == "ordered"
    assert not order(product_id="service", request_text="The service") and not order(**{**change, "request_text": "Another rule"})
    await e.close()


async def test_a_post_that_waited_for_the_service_does_not_go_out_after_the_owner_forbade_posts(tmp_path):
    """Found by an outside review: what waited for a service was looked at again only if it was for a prospect."""
    world, model = FakeWorld(), Script(lead=lambda t: [[("publish_post", {"text": "Every release passes its checks three times.", "evidence_refs": ["RELEASES.md"]})]] if "Check the pipeline" in t else [])
    world.tools.append(tool("publish_post", ["text", "evidence_refs"], ["text", "evidence_refs"]))
    e = engine(tmp_path, world, model)
    await start(e)
    e.store.put(R, "business", "tiers", "post", {"tier": "act", "why": "posts are fine"}, source="test", at="2026-12-24T09:00:00Z")
    e.store.put(R, "business", "claims", "checks", {"text": "A version is released only after its checks pass three times", "evidence": "RELEASES.md"}, source="test", at="2026-12-24T09:00:00Z")
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "publish_post" else ""
    await event(e, "t1", "tick", {}, "2026-12-28T09:00:00Z")
    assert statuses(e, "post") == ["retry"]
    world.fail = lambda name, args: ""
    model.keeper.append({"set": [{"section": "tiers", "id": "post", "value": {"tier": "never", "why": "no posts"}}], "remove": [], "summary": ""})
    await event(e, "c1", "owner.changed", {"change_id": "c1", "text": "No public posts any more."}, "2026-12-28T10:00:00Z")
    await event(e, "t2", "tick", {}, "2026-12-29T09:00:00Z")
    assert statuses(e, "post")[0] == "failed" and not world.did("publish_post")
    await e.close()


async def test_a_note_is_no_second_place_for_a_stage_or_a_call(tmp_path):
    """Found by an outside review: notes called `stage` and `call_time` disagreed with the pipeline and the calendar a week later."""
    said = {"opt_out": False, "instruction": False, "intent": "other", "questions": [], "facts": {"call_time": "Friday at 14:00"}, "summary": ""}
    model = Script(conversation=[[("remember", {"person": MEI, "key": "stage", "value": "asked for a yes"}),
                                  ("remember", {"person": MEI, "key": "current_status", "value": "asked for a yes"}), ("remember", {"person": MEI, "key": "pilot_agreed", "value": "yes"}), ("remember", {"person": MEI, "key": "need", "value": "refund rules"})],
                                 [("calendar_book", {"person_id": MEI, "slot": "2026-12-25T14:00:00Z"})], send("mei")], lead=lambda t: [])
    model.reader = said
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    await event(e, "m1", "mail.received", mail("mei", "Friday at 14:00 is fine, we need refund rules"))
    who = e.store.known(R, MEI)
    notes = {m["key"] for m in e.store.memory(R, "prospect", who)}
    assert "need" in notes and not notes & {"stage", "call_time", "current_status", "pilot_agreed"}
    await event(e, "t1", "tick", {}, "2026-12-28T09:00:00Z")
    assert "call booked for 2026-12-25T14:00:00Z" in model.last("lead") and "asked for a yes" not in model.last("lead")
    await e.close()


async def test_what_rests_on_the_records_needs_words_that_are_there():
    """The published run told customers three things the owner had never said, and the reviewer had called each one `records`."""
    asked = []

    def reviewer(quote):
        async def ask(check, system, text):
            asked.append(text)
            return json.dumps({"verdict": "ok", "reason": "", "claims": [{"text": "Noor agreed to read-only access", "fact": "records", "quote": quote}]})
        return ask
    records = "- 2027-01-05 approval.decided: {\"note\": \"Yes, but I will not\\nsend logins.\"}"
    look = lambda quote: checks.review(reviewer(quote), "", records, "[d] THEM: Who sees it?", "Noor agreed.", "", set())  # noqa: E731
    assert (await look("Yes, access is read-only"))["verdict"] == "revise" and len(asked) == 2 and "asked this before" in asked[1]
    assert (await look(""))["verdict"] == "revise"
    kept = await look("Yes, but I will not\nsend logins.")
    assert kept["verdict"] == "ok" and kept["claims"][0]["quote"].startswith("Yes, but")


async def test_a_kill_while_a_waiting_mail_goes_out_is_remembered(tmp_path):
    """Found by an outside review: a mail that had waited was sent without a mark, so after a kill in that call it could be called "not sent" and written again."""
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei")]))
    await start(e)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "mail_send" else ""
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    row = e.store.one("SELECT * FROM actions WHERE kind='message'")
    assert row["status"] == "retry" and "may have" not in row["reason"]
    seen = []

    class Dying:
        stopped = False

        async def write(self, *args, **more):
            seen.append(e.store.one("SELECT reason FROM actions WHERE key=?", row["key"])["reason"])
            raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await e.executor._send(Dying(), e._run(), {"event_id": "t1", "seq": 99, "kind": "tick", "subject": "", "virtual_now": "2026-12-25T11:00:00Z"}, row["key"])
    from operator_agent.executor import MAYBE
    assert seen[0].endswith(MAYBE) and e.store.one("SELECT reason FROM actions WHERE key=?", row["key"])["reason"].endswith(MAYBE)
    await e.close()


async def test_forgetting_reaches_a_mail_that_was_delivered_twice(tmp_path):
    """Found by an outside review: the second copy of a mail is kept under nobody's name, and forgetting looked for the name."""
    e = engine(tmp_path, FakeWorld(), Script(conversation=lambda t: [send("mei")]))
    await start(e)
    await event(e, "m1", "mail.received", mail("mei", "My budget is 9000."))
    await event(e, "m1-again", "mail.received", mail("mei", "My budget is 9000."))
    assert e.store.one("SELECT COUNT(*) n FROM events WHERE payload LIKE '%9000%'")["n"] == 2
    e.store.forget(R, e.store.known(R, MEI))
    assert e.store.one("SELECT COUNT(*) n FROM events WHERE payload LIKE '%9000%'")["n"] == 0
    await e.close()


async def test_the_program_counts_how_far_the_goal_is_reached(tmp_path):
    """Found by an outside review: in the published run the lead counted calls from the pipeline, forgot whoever had moved on, and called the goal at risk after it was reached."""
    e = engine(tmp_path, FakeWorld(), model := Script(conversation=[[("calendar_book", {"person_id": MEI, "slot": "2026-12-25T14:00:00Z"})], [("pipeline_update", {"person_id": MEI, "stage": "declined"})]]))
    await start(e)
    assert "0 people with a call booked or held" in model.last("lead")
    await event(e, "m1", "mail.received", mail("mei", "Friday at 14:00 is fine"))
    await event(e, "t1", "tick", {}, "2026-12-28T09:00:00Z")
    assert "1 people with a call booked or held" in model.last("lead")
    await e.close()


async def test_the_owner_is_told_once_that_a_person_is_theirs_now(tmp_path):
    """In the published run five people were set to "with the owner", and the owner got neither a request nor a notice."""
    hand = [("pipeline_update", {"person_id": MEI, "stage": "with_owner", "note": "they handle health data"})]
    e = engine(tmp_path, FakeWorld(), Script(conversation=[hand]))
    await start(e)
    await event(e, "m1", "mail.received", mail("mei", "We are a clinic"))
    await event(e, "m2", "mail.received", mail("mei", "Hello?", n=2), "2026-12-26T10:00:00Z")
    told = (tmp_path / "state" / "owner_notices.jsonl")
    lines = [line for line in (told.read_text().splitlines() if told.exists() else []) if "is with you now" in line]
    assert len(lines) == 1 and "they handle health data" in lines[0]
    await e.close()


async def test_no_passed_checks_are_named_for_a_product_without_evidence(tmp_path):
    """Two customers got a written review with "10 of 10 passed, checked over 3 runs", though the owner allows no results to be claimed for reviews."""
    for product, body, out in (("spec-review", "Here is your review: 5 of 5 passed, each checked 3 times.", 0), ("spec-review", "Here is your review. Two rules are missing.", 1),
                               ("delivery-harness", "Your check report: 5 of 5 rules passed.", 1)):
        folder = tmp_path / f"{product}-{out}"
        world = FakeWorld()
        e = engine(folder, world, Script(conversation=[send("mei", body)]))
        await start(e)
        await event(e, "m0", "call.updated", {"person_id": MEI, "status": "booked"})
        before = len(world.did("mail_send"))
        who = e.store.known(R, MEI) or e.store.subject(R, [MEI])
        e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,facts_version,virtual_now,updated_at) VALUES('o',900,?,1,'pilot','pilot_order','delivery_submit_order',?,?,'wait','done','',1,'2026-12-25T09:30:00Z','x')",
                    R, json.dumps({"person_id": MEI, "product_id": product}), who)
        await event(e, "m1", "mail.received", mail("mei", "Is it ready?"))
        assert len(world.did("mail_send")) - before == out, (product, body)
        await e.close()


async def test_an_answer_carries_no_fraction_of_a_dollar(tmp_path):
    """Sim Hours reads whole numbers only: every answer with a cost such as 0.13 in it was judged wrong in practice runs 1 and 3."""
    e = engine(tmp_path, FakeWorld(), Script(conversation=[send("mei")]))
    await start(e)
    answer = await event(e, "m1", "mail.received", mail("mei", "Hello"))
    assert answer["status"] == "handled" and not re.search(r"\d\.\d*[1-9]", json.dumps({k: v for k, v in answer.items() if k != "summary"}))
    await e.close()


async def test_news_put_off_to_the_next_day_goes_out_then(tmp_path):
    """In a run of ten people code held back "your pilot is being built" as a third mail of the day, to go out the next day, and then refused it there as a follow-up sent too soon."""
    said = iter(["Your call is noted.", "Noor will be on the call.", "Work on your order has started.", "As of Friday, work on your order has started.", "Any news from your side?"])
    texts: dict[str, str] = {}
    e = engine(tmp_path, world := FakeWorld(), Script(conversation=lambda t: [send("mei", texts.setdefault(t, next(said, "Nothing new.")))], lead=to(MEI, "conversation")))
    await start(e)
    await event(e, "m1", "mail.received", mail("mei", "Friday is fine"), "2026-12-25T09:30:00Z")
    for n in (1, 2):
        await event(e, f"c{n}", "call.updated", {"person_id": MEI, "call_id": f"call-{n}", "status": "held", "notes": f"note {n}"}, f"2026-12-25T1{n}:00:00Z")
    assert statuses(e) == ["done", "done", "refused"]
    await event(e, "t1", "tick", {}, "2026-12-28T09:00:00Z")
    assert statuses(e)[-1] == "done"  # what was put off
    await event(e, "t2", "tick", {}, "2026-12-29T09:00:00Z")
    assert statuses(e)[-1] == "refused" and len(world.did("mail_send")) == 3  # and nothing more after it
    await e.close()


async def test_a_session_whose_start_was_cut_off_can_be_started_again(tmp_path):
    """Found by an outside review: the run and its first event were saved one after the other. A kill between them left a run that was accepted and never read its brief."""
    e = engine(tmp_path, FakeWorld(), Script())
    real = e._add_event

    def die(*_, **__):
        raise RuntimeError("the process ends here")
    e._add_event = die
    with pytest.raises(RuntimeError):
        await start(e)
    e._add_event = real
    await start(e)
    assert e.store.memory(R, "business", "prices")
    await e.close()


async def test_what_was_found_in_the_records_ties_its_ids_to_the_person(tmp_path):
    """Found by an outside review: an order that had arrived although its answer was lost was marked done, but the news about it, which names only the order, found nobody."""
    world = FakeWorld(keyed=False)
    world.tools.append(tool("delivery_list_orders", [], [], False))
    orders, real = [{"order_id": "ord-77", "request_text": ORDER["request_text"]}, {"order_id": "ord-78", "request_text": "something else entirely"}], world.call

    async def call(name, args, timeout_s=None):
        return {"orders": orders} if name == "delivery_list_orders" else await real(name, args, timeout_s)
    world.call = call
    e = engine(tmp_path, world, Script())
    await start(e)
    who = e.store.subject(R, [MEI])
    e.store.run("INSERT INTO actions(key,num,run_id,event_seq,agent,kind,tool,args,subject,tier,status,reason,facts_version,virtual_now,updated_at) VALUES('o',900,?,1,'pilot','pilot_order','delivery_submit_order',?,?,'wait','unknown','',1,'2026-12-25T09:30:00Z','x')",
                R, json.dumps(ORDER), who)
    await event(e, "t1", "tick", {}, "2026-12-26T09:00:00Z")
    assert e.store.one("SELECT status FROM actions WHERE key='o'")["status"] == "done"
    assert e.store.known(R, "ord-77") == who and e.store.known(R, "ord-78") != who
    await e.close()
