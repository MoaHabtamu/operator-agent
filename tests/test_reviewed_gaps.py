"""Failures two outside reviews reproduced on 25 December 2026, before the graded run. Each test failed on the code of that morning."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fakes import FakeWorld, Script, engine, event, mail, send, settled, start, tool

from operator_agent import checks
from operator_agent.config import ROOT, Config
from operator_agent.context import contact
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
