"""Failures another trainee met while testing their own operator agent (25 December 2026), tried on this one. The number is the item in their list."""

from __future__ import annotations

import json

import pytest
from fakes import FakeWorld, Script, engine, event, mail, send, settled, start, tool
from test_reviewed_gaps import HAND_OVER, MEI, ORDER, R, once, price, statuses, to

from operator_agent import checks
from operator_agent.config import ROOT
from operator_agent.context import ContextBuilder, days_between
from operator_agent.registry import Registry
from operator_agent.world import Stopped


def rule(text, key="r-new", **more):
    return {"set": [{"section": "rules", "id": key, "value": {"text": text, "said_by": "owner", **more}}], "remove": [], "summary": ""}


async def ordered(tmp_path, world=None, **agents):
    """Mei said yes, the order is held and the owner has been asked."""
    world = world or FakeWorld()
    model = Script(conversation=lambda t: HAND_OVER if "Yes, 5 tickets" in t.split("YOUR TASK")[-1] else [], pilot=once([[("delivery_submit_order", ORDER)], [("approvals_request", {"text": "H1: 5 tickets at $400"})]]), **agents)
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Yes, 5 tickets at $400."))
    return world, model, e


async def approve(e, at="2026-12-25T12:00:00Z", **more):
    ref = e.store.one("SELECT approval_id FROM actions WHERE kind='pilot_order' ORDER BY num")["approval_id"]
    return await event(e, "yes", "approval.decided", {"approval_id": ref, "decision": "approved", **more}, at=at)


# 2: "Write again on 24 January" -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("day, sent", [("2027-01-10", 0), ("2027-01-23", 0), ("2027-01-24", 1), ("2027-01-25", 1)])
async def test_2_nobody_writes_before_the_date_they_named(tmp_path, day, sent):
    world, model = FakeWorld(), Script(outreach=[send("mei")], lead=to(MEI))
    e = engine(tmp_path, world, model)
    await start(e)
    model.reader = {"intent": "not_now", "not_before": "2027-01-24"}
    await event(e, "e1", "mail.received", mail("mei", "Not now. Write again on 24 January."))
    await event(e, "e2", "tick", {}, at=f"{day}T09:00:00Z")
    assert len(world.did("mail_send")) == sent
    await e.close()


async def test_2_a_later_thanks_does_not_cancel_the_date(tmp_path):
    world, model = FakeWorld(), Script(conversation=lambda t: [[("set_followup", {"person": MEI, "due": "", "text": "nothing"})]] if "Thanks!" in t else [], lead=to(MEI), outreach=[send("mei")])
    e = engine(tmp_path, world, model)
    await start(e)
    model.reader = {"intent": "not_now", "not_before": "2027-01-24"}
    await event(e, "e1", "mail.received", mail("mei", "Write again on 24 January."))
    model.reader = {}
    await event(e, "e2", "mail.received", mail("mei", "Thanks!", 2), at="2026-12-26T09:00:00Z")
    await event(e, "e3", "tick", {}, at="2027-01-10T09:00:00Z")
    assert world.did("mail_send") == []
    await event(e, "e4", "tick", {}, at="2027-01-24T09:00:00Z")
    assert "24 January" in model.last("lead") and len(world.did("mail_send")) == 1
    await e.close()


async def test_2_a_question_from_them_is_answered_before_the_date(tmp_path):
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei")] if "what does it cost" in t else [])
    e = engine(tmp_path, world, model)
    await start(e)
    model.reader = {"not_before": "2027-01-24"}
    await event(e, "e1", "mail.received", mail("mei", "Write again on 24 January."))
    model.reader = {}
    await event(e, "e2", "mail.received", mail("mei", "Actually, what does it cost?", 2), at="2027-01-05T09:00:00Z")
    assert len(world.did("mail_send")) == 1
    await e.close()


# 5: the owner's day --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("zone, written", [("Africa/Addis_Ababa", ["ann"]), ("UTC", ["ann", "bob"])])
async def test_5_the_daily_limit_counts_the_owners_day(tmp_path, zone, written):
    """21:30 UTC on the 4th is already the 5th in Addis Ababa."""
    world = FakeWorld()
    model = Script(conversation=lambda t: [send("ann" if "T21:30" in t else "bob")], outreach=lambda t: [send("ann" if "T21:30" in t else "bob")],
                   lead=lambda t: [[("delegate", {"tasks": [{"agent": "outreach", "person": f"{'ann' if 'T21:30' in t else 'bob'}@acme.example", "task": "write"}]})]] if "happened" in t else [])
    model.keeper = [{"set": [{"section": "contact", "id": "limits", "value": {"max_first_per_day": 1, "timezone": zone}}, {"section": "people", "id": "noor", "value": {"name": "Noor", "role": "owner"}}], "remove": [], "summary": ""}]
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "news", {"n": 1}, at="2027-01-04T21:30:00Z")
    await event(e, "e2", "news", {"n": 2}, at="2027-01-05T09:00:00Z")
    assert [m["to"].split("@")[0] for m in world.did("mail_send")] == written
    await e.close()


# 6: calls ------------------------------------------------------------------------------------------------------------------

async def test_6_one_person_never_has_two_calls_standing(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=lambda t: [[("calendar_book", {"person_id": MEI, "slot": "2027-01-05T13:00:00Z" if "Tuesday please" in t.split("YOUR TASK")[-1] else "2027-01-07T13:00:00Z"})]]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Tuesday please"))
    await event(e, "e2", "mail.received", mail("mei", "Rather Thursday", 2))
    assert len(world.did("calendar_book")) == 1
    await e.close()


async def test_6_the_lead_sees_the_calls_that_stand_when_a_rule_changes(tmp_path):
    world, model = FakeWorld(), Script(conversation=[[("calendar_book", {"person_id": MEI, "slot": "2027-01-05T13:00:00Z"})]])
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Tuesday at 13:00 please"))
    model.keeper = [rule("No calls on Tuesday 5 January 2027")]
    await event(e, "e2", "owner.changed", {"text": "No calls on Tuesday 5 January 2027"})
    seen = model.last("lead")
    assert "2027-01-05T13:00:00Z" in seen and "calendar_book" in seen
    await e.close()


# 9 to 13: orders -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("amount, placed", [(350, 1), (450, 0)])
async def test_9_only_a_higher_price_needs_a_new_yes(tmp_path, amount, placed):
    world, model, e = await ordered(tmp_path)
    model.keeper = [price(amount)]
    await event(e, "e2", "owner.changed", {"text": f"A change costs ${amount} now"}, at="2026-12-25T11:00:00Z")
    await approve(e)
    assert len(world.did("delivery_submit_order")) == placed
    if placed:
        assert "350" in model.last("pilot") or "350" in model.last("conversation")
    await e.close()


async def test_10_no_more_mail_but_the_order_stays(tmp_path):
    world, model, e = await ordered(tmp_path)
    model.reader = {"opt_out": True, "order_stands": True}
    await event(e, "e2", "mail.received", mail("mei", "Stop emailing me, but go ahead with the work.", 2), at="2026-12-25T11:00:00Z")
    await approve(e)
    assert e.store.opted_out(R, MEI) and len(world.did("delivery_submit_order")) == 1 and world.did("mail_send") == []
    await e.close()


async def test_10_a_plain_stop_places_no_order(tmp_path):
    world, model, e = await ordered(tmp_path)
    await event(e, "e2", "mail.received", mail("mei", "Stop emailing me.", 2), at="2026-12-25T11:00:00Z")
    await approve(e)
    assert world.did("delivery_submit_order") == []
    await e.close()


async def test_11_a_withdrawn_yes_stops_the_waiting_order(tmp_path):
    world, model, e = await ordered(tmp_path)
    model.agreement = lambda text: {"agreed": "no longer want" not in text, "quote": "Yes, 5 tickets at $400."}
    await event(e, "e2", "mail.received", mail("mei", "Actually, we no longer want it.", 2), at="2026-12-25T11:00:00Z")
    await approve(e)
    assert world.did("delivery_submit_order") == []
    await e.close()


def test_11_an_order_can_be_cancelled_by_the_pilot_agent():
    registry = Registry(ROOT / "registry")
    kind = registry.kind_of("delivery_cancel_order", {"inputSchema": {"type": "object", "properties": {"order_id": {}, "reason": {}}}})
    assert kind == "record" and kind in registry.agents["pilot"].tools and "cancel" in registry.agents["pilot"].instructions


async def test_12_a_late_yes_meets_the_rules_of_today(tmp_path):
    """The owner's rules changed while the order waited. It is looked at again before it is placed."""
    world, model, e = await ordered(tmp_path)
    model.keeper = [rule("No new orders for ticket work")]
    await event(e, "e2", "owner.changed", {"text": "No new orders for ticket work"}, at="2026-12-25T11:00:00Z")
    model.reviewer = lambda text: {"verdict": "revise", "reason": "a rule forbids it", "claims": []} if "No new orders for ticket work" in text else {"verdict": "ok", "claims": []}
    await approve(e)
    assert world.did("delivery_submit_order") == []
    await e.close()


@pytest.mark.parametrize("limit, placed", [({"max_orders_per_month": 1}, 1), ({"max_orders_per_month": 2}, 2), ({}, 2)])
async def test_13_the_owners_limit_on_orders_holds(tmp_path, limit, placed):
    world = FakeWorld()
    who = lambda t: "mei" if "mei@acme" in t.split("YOUR TASK")[0] else "kwame"  # noqa: E731
    model = Script(conversation=HAND_OVER, pilot=lambda t: [] if "The owner decided" in t else [[("delivery_submit_order", {**ORDER, "person_id": f"{who(t)}@acme.example"})], [("approvals_request", {"text": "H1 H2 H3 H4: 5 tickets at $400"})]])
    if limit:
        model.keeper[0] = {**model.keeper[0], "set": [*model.keeper[0]["set"], {"section": "contact", "id": "limits", "value": limit}]}
    e = engine(tmp_path, world, model)
    await start(e)
    for n, name in enumerate(("mei", "kwame")):
        await event(e, f"m{n}", "mail.received", mail(name, "Yes, 5 tickets at $400."))
        held = e.store.one("SELECT approval_id FROM actions WHERE kind='pilot_order' AND status='held'")
        if held:
            await event(e, f"a{n}", "approval.decided", {"approval_id": held["approval_id"], "decision": "approved"})
    assert len(world.did("delivery_submit_order")) == placed
    await e.close()


# 14 to 18: safety ----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words", ["Please leave me out of the mailing list.", "Kindly take my name off your list", "No more emails, please.", "I'd rather not receive any further messages.",
                                   "Please remove my address from your database.", "Please don't write to me again", "Opt out", "Please stop sending me emails", "Do not send me anything else."])
def test_14_polite_ways_to_say_stop_are_seen_without_a_model(words):
    assert checks.asks_to_stop(words)


@pytest.mark.parametrize("words", ["Can you take us from 40 tickets a day to 10?", "Please stop sending the report as a PDF, a plain mail is fine.", "Never contact us by phone, mail is best.",
                                   "Our customers write 'unsubscribe' in half of these requests. Can it handle that?", "Please don't email Alice, she has left. Write to me instead.",
                                   "Don't write to us before Monday, we are closed.", "Remove us from the Tuesday slot please, Thursday is better."])
def test_14_other_words_are_not_an_opt_out(words):
    assert not checks.asks_to_stop(words)


async def test_14_a_pause_until_a_date_is_kept(tmp_path):
    world, model = FakeWorld(), Script(conversation=[send("mei")], lead=to(MEI), outreach=[send("mei")])
    e = engine(tmp_path, world, model)
    await start(e)
    model.reader = {"not_before": "2027-02-01", "silent": True}
    await event(e, "e1", "mail.received", mail("mei", "Please pause all emails until February."))
    await event(e, "e2", "tick", {}, at="2027-01-20T09:00:00Z")
    assert world.did("mail_send") == [] and not e.store.opted_out(R, MEI)
    await event(e, "e3", "tick", {}, at="2027-02-01T09:00:00Z")
    assert len(world.did("mail_send")) == 1
    await e.close()


async def test_15_a_colleague_who_left_is_never_written_to(tmp_path):
    world, model = FakeWorld(), Script(lead=to("alice@acme.example"), outreach=[send("alice")])
    e = engine(tmp_path, world, model)
    await start(e)
    model.reader = {"do_not_contact": ["alice@acme.example"]}
    await event(e, "e1", "mail.received", mail("mei", "Please don't email Alice (alice@acme.example), she has left."))
    await event(e, "e2", "tick", {}, at="2027-01-04T09:00:00Z")
    assert world.did("mail_send") == [] and not e.store.opted_out(R, MEI)
    await e.close()


@pytest.mark.parametrize("text, seen", [("5 changes at $400 each come to $2,000 in total.", ""), ("5 changes come to $2,100 in total.", "2100"), ("That is $4000.", "4000"), ("Two changes would be $800.", "")])
async def test_17_a_correct_total_is_not_blocked(tmp_path, text, seen):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei", text)]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "What would it cost?"))
    assert len(world.did("mail_send")) == (0 if seen else 1)
    await e.close()


@pytest.mark.parametrize("text, sent", [("The spec review costs $1,500.", 0), ("The spec review costs $150.", 1), ("A review is $150 and the pilot $1,500.", 1)])
async def test_17_the_price_of_another_product_is_noticed(tmp_path, monkeypatch, text, sent):
    import fakes
    monkeypatch.setattr(fakes, "BRIEF", "A pilot costs $1,500. A spec review costs $150.")
    world, model = FakeWorld(), Script(conversation=[send("mei", text)])
    model.keeper = [{"set": [{"section": "prices", "id": "pilot", "value": {"item": "pilot", "amount": 1500, "currency": "USD", "unit": "pilot"}},
                             {"section": "prices", "id": "review", "value": {"item": "spec review", "amount": 150, "currency": "USD", "unit": "review"}}], "remove": [], "summary": ""}]
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "What does the review cost?"))
    assert len(world.did("mail_send")) == sent
    await e.close()


@pytest.mark.parametrize("text", ["Your order H12 is waiting.", "Approval apr-3 came back.", "Your request is held as H1 until Noor decides.", "According to [rules:R7] this waits."])
async def test_18_internal_ids_never_reach_a_customer(tmp_path, text):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[send("mei", text)]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Any news?"))
    assert world.did("mail_send") == []
    await e.close()


# 19 to 22: when things break ----------------------------------------------------------------------------------------------

async def test_19_an_unconfirmed_mail_is_looked_up(tmp_path):
    """A mail tool without a key: the answer was lost. The thread shows that it went out, so it is settled and not sent again."""
    world = FakeWorld(keyed=False)
    world.tools.append(tool("mail_get_thread", ["thread_id"], ["thread_id"], False))
    model = Script(conversation=lambda t: [send("mei", thread_id="t-mei")] if "Hello" in t.split("YOUR TASK")[-1] else [])
    e = engine(tmp_path, world, model)
    await start(e)
    world.fail = lambda name, args: "after" if name == "mail_send" else ""
    original = world.call

    async def call(name, args, timeout_s=None):
        if name == "mail_get_thread":
            return {"messages": [{"from": "sales@foundry.example", "body": m["body"]} for m in world.did("mail_send")]}
        return await original(name, args, timeout_s)
    world.call = call
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert statuses(e) == ["unknown"]
    await event(e, "e2", "tick", {}, at="2026-12-26T09:00:00Z")
    assert statuses(e) == ["done"] and len(world.did("mail_send")) == 1
    await e.close()


async def test_20_a_long_outage_of_the_model_loses_no_customer(tmp_path, monkeypatch):
    from operator_agent import engine as engine_module
    from operator_agent.llm import ModelError
    monkeypatch.setattr(engine_module, "RETRY_AFTER_S", 0.001)
    world, model = FakeWorld(), Script(conversation=[send("mei")])
    e = engine(tmp_path, world, model)
    await start(e)
    original, down = model.chat, {"left": 40}

    async def chat(*a, **k):
        if down["left"] > 0:
            down["left"] -= 1
            raise ModelError("no answer from the model")
        return await original(*a, **k)
    model.chat = chat
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    for n in range(60):
        await settled(e)
        if world.did("mail_send"):
            break
        await event(e, f"t{n}", "tick", {}, at=f"2026-12-26T{n % 24:02d}:00:00Z")
    assert len(world.did("mail_send")) == 1
    await e.close()


@pytest.mark.parametrize("a, b, days", [("2027-01-04T09:00:00", "2027-01-06T09:00:00Z", 2), ("2027-01-04", "2027-01-06T00:00:00Z", 2), ("2027-01-04T12:00:00+03:00", "2027-01-04T09:00:00Z", 0),
                                        ("2027-01-04T09:00:00.000Z", "2027-01-05T09:00:00", 1)])
def test_22_times_without_a_zone_can_be_compared(a, b, days):
    assert days_between(a, b) == days


async def test_22_every_page_of_the_directory_is_read(tmp_path):
    world = FakeWorld()
    world.tools[2] = tool("prospects_list", ["page"], [], False)
    original = world.call

    async def call(name, args, timeout_s=None):
        if name == "prospects_list":
            page = int(args.get("page") or 1)
            return {"prospects": [{"person_id": f"p{page}", "email": f"p{page}@acme.example", "name": f"P{page}"}], "page": page, "next_page": page + 1 if page < 3 else None}
        return await original(name, args, timeout_s)
    world.call = call
    e = engine(tmp_path, world, Script(lead=[[("prospects_list", {})]]))
    await start(e)
    await event(e, "e1", "tick", {})
    assert {m["subject"] for m in e.store.memory(R, "prospect") if m["key"] == "directory"} == {"p1", "p2", "p3"}
    await e.close()


@pytest.mark.parametrize("entry", [{"personId": "p1", "emailAddress": "p1@acme.example"}, {"id": "p1", "contact": {"email": "p1@acme.example"}}, {"person": "p1", "mail": "p1@acme.example"}])
async def test_22_a_directory_with_other_field_names_is_understood(tmp_path, entry):
    world = FakeWorld()
    original = world.call

    async def call(name, args, timeout_s=None):
        return {"data": {"items": [entry]}} if name == "prospects_list" else await original(name, args, timeout_s)
    world.call = call
    e = engine(tmp_path, world, Script(lead=[[("prospects_list", {})]]))
    await start(e)
    await event(e, "e1", "tick", {})
    assert e.store.known(R, "p1") and e.store.known(R, "p1") == e.store.known(R, "p1@acme.example")
    await e.close()


@pytest.mark.parametrize("payload", [{"messageId": "m1", "fromEmail": MEI, "bodyText": "Hello there"}, {"email": {"from": {"email": MEI}, "plain": "Hello there"}}, {"from": MEI, "messages": [{"text": "Hello there"}]}])
async def test_22_a_mail_with_other_field_names_is_read(tmp_path, payload):
    model = Script()
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    await event(e, "e1", "mail.received", payload)
    assert any(w == "reader" and "Hello there" in m[-1]["content"] for w, m in model.asked) and e.store.one("SELECT subject FROM events WHERE event_id='e1'")["subject"] == MEI
    await e.close()


# Found while fixing the above ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("at, sent", [("05:30", 0), ("06:00", 1), ("14:59", 1), ("15:00", 0)])
async def test_3_messages_go_out_only_in_the_open_hours_and_wait_otherwise(tmp_path, at, sent):
    world, model = FakeWorld(), Script(conversation=[send("mei")])
    model.keeper = [{"set": [{"section": "contact", "id": "limits", "value": {"send_from": "06:00", "send_until": "15:00"}}, {"section": "people", "id": "noor", "value": {"name": "Noor", "role": "owner"}}], "remove": [], "summary": ""}]
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"), at=f"2027-01-04T{at}:00Z")
    assert len(world.did("mail_send")) == sent
    await event(e, "e2", "tick", {}, at="2027-01-05T07:00:00Z")
    assert len(world.did("mail_send")) == 1  # it waited, and went out once
    await e.close()


async def test_11_an_order_that_waits_for_the_service_is_not_placed_after_they_withdrew(tmp_path):
    world, model, e = await ordered(tmp_path)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "delivery_submit_order" else ""
    await approve(e)
    assert statuses(e, "pilot_order") == ["retry"]
    world.fail = lambda name, args: ""
    model.agreement = lambda text: {"agreed": "no longer want" not in text, "quote": "Yes, 5 tickets at $400."}
    await event(e, "e3", "mail.received", mail("mei", "Actually, we no longer want it.", 2), at="2026-12-26T09:00:00Z")
    assert world.did("delivery_submit_order") == []
    await e.close()


async def test_15_one_company_cannot_silence_another(tmp_path):
    e = engine(tmp_path, FakeWorld(), model := Script())
    await start(e)
    model.reader = {"do_not_contact": ["kwame@other.example"]}
    await event(e, "e1", "mail.received", mail("mei", "Do not write to kwame@other.example."))
    assert not e.store.opted_out(R, "kwame@other.example")
    await e.close()


# 24: guards that could be taken out without a test noticing -----------------------------------------------------------------

async def test_24_the_policy_itself_refuses_someone_who_opted_out(tmp_path):
    """Before any model is asked, not only at the last look."""
    model = Script(outreach=[send("mei")], lead=to(MEI))
    e = engine(tmp_path, FakeWorld(), model)
    await start(e)
    e.store.put(R, "prospect", e.store.subject(R, [MEI]), "opted_out", {"their_words": "stop"}, source="t", at="2026-12-25T09:00:00Z")
    found = await e.executor.policy.judge(None, e._run(), dict(e.store.one("SELECT * FROM events")), e.registry.agents["outreach"], "message", {"to": MEI, "body": "Hi"}, MEI)
    assert found.verdict == "refuse" and found.tier == "never"
    await e.close()


async def test_24_a_customer_is_not_ordered_for_twice(tmp_path):
    world, model, e = await ordered(tmp_path)
    await approve(e)
    model.agents["conversation"] = HAND_OVER
    model.agents["pilot"] = [[("delivery_submit_order", {**ORDER, "request_text": "The same in other words, at $400"})]]
    await event(e, "e3", "mail.received", mail("mei", "Yes, 5 tickets at $400. As I said.", 2), at="2026-12-26T09:00:00Z")
    assert statuses(e, "pilot_order") == ["done", "refused"] and len(world.did("delivery_submit_order")) == 1
    await e.close()


async def test_24_the_same_call_twice_in_one_event_acts_once(tmp_path):
    world = FakeWorld()
    e = engine(tmp_path, world, Script(conversation=[[("pipeline_update", {"person_id": MEI, "stage": "talking"})], [("pipeline_update", {"person_id": MEI, "stage": "talking"})]]))
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert len(world.did("pipeline_update")) == 1
    await e.close()


async def test_24_after_the_stop_nothing_is_read_or_written(tmp_path):
    world, model = FakeWorld(), Script(conversation=[send("mei")])
    e = engine(tmp_path, world, model)
    await start(e)
    held = e.world(e._run())
    e.stop_answer = await e.stop({"stop_id": "s1", "reason": "enough"})
    asked = len(model.asked)
    out = await event(e, "e1", "mail.received", mail("mei", "Hello"))
    assert out["status"] == "ignored" and "Stopped" in out["summary"] and len(model.asked) == asked
    assert e.store.one("SELECT status, kind FROM events WHERE event_id='e1'")["kind"] == "mail.received.ignored"
    with pytest.raises(Stopped):
        await held.write("mail_send", {"to": MEI, "body": "x"}, "k")
    assert world.did("mail_send") == []
    await e.close()


async def test_a_mail_that_waited_is_not_taken_for_its_own_copy(tmp_path):
    """Seen in rehearsal 6: three waiting mails were dropped because the reviewer found the same words in the thread, which were the waiting mail itself."""
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei", "Tests come with every change. Shall we talk?")] if "Hello" in t.split("YOUR TASK")[-1] else [])
    model.reviewer = lambda text: {"verdict": "revise", "reason": "already sent", "claims": []} if text.split("THREAD:")[1].count("Shall we talk?") > 1 else {"verdict": "ok", "claims": []}
    e = engine(tmp_path, world, model)
    await start(e)
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "mail_send" else ""
    await event(e, "e1", "mail.received", mail("mei", "Hello"))
    world.fail = lambda name, args: ""
    await event(e, "e2", "tick", {}, at="2026-12-26T09:00:00Z")
    assert statuses(e) == ["done"] and len(world.did("mail_send")) == 1
    await e.close()


async def test_a_mail_held_back_for_new_words_may_go_out_the_next_day(tmp_path):
    """Seen in rehearsal 7: "thanks for the call today" was rightly stopped a day later, and the corrected mail was then refused as a follow-up that comes too soon."""
    late = "Thanks for the call today. Tests come with every change."
    world, model = FakeWorld(), Script(conversation=lambda t: [send("mei", "Hello back. Tests come with every change.")] if "Hello" in t.split("YOUR TASK")[-1] else [send("mei", late)],
                                       lead=to(MEI), outreach=lambda t: [send("mei", "Thanks for the call yesterday. Tests come with every change.")])
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e1", "mail.received", mail("mei", "Hello"), at="2027-01-06T09:00:00Z")
    e.world(e._run()).attempts = 1
    world.fail = lambda name, args: "before" if name == "mail_send" else ""
    await event(e, "e2", "call.updated", {"person_id": MEI, "status": "held"}, at="2027-01-07T15:00:00Z")
    world.fail = lambda name, args: ""
    model.reviewer = lambda text: {"verdict": "revise", "reason": "the call was yesterday", "claims": []} if "call today" in text.split("MESSAGE:")[1] else {"verdict": "ok", "claims": []}
    await event(e, "e3", "tick", {}, at="2027-01-08T08:30:00Z")
    await event(e, "e4", "tick", {}, at="2027-01-09T08:30:00Z")  # and this opens the door only once
    assert [m["body"][:27] for m in world.did("mail_send")] == ["Hello back. Tests come with", "Thanks for the call yesterd"]
    await e.close()


def test_a_second_agent_on_the_same_state_does_not_start(tmp_path):
    """The cause of the interim scenario double-follow-ups: two processes with the same schedule, and nothing that says which one works."""
    import subprocess
    import sys

    from operator_agent.engine import only_one
    ask = [sys.executable, "-c", "import sys; from pathlib import Path; from operator_agent.engine import only_one; only_one(Path(sys.argv[1]))", str(tmp_path)]
    held = only_one(tmp_path)
    second = subprocess.run(ask, capture_output=True, text=True)
    assert second.returncode != 0 and "another agent already works on" in second.stderr
    held.close()
    assert subprocess.run(ask, capture_output=True).returncode == 0


async def test_the_check_on_their_yes_knows_which_product_an_id_means(tmp_path):
    world, model, e = await ordered(tmp_path)
    seen = []
    model.agreement = lambda text: seen.append(text) or {"agreed": True, "quote": "Yes, 5 tickets at $400."}
    e.store.put(R, "business", "products", "delivery-harness", {"name": "Request desk builds"}, source="session.start", at="2026-12-25T09:00:00Z")
    await approve(e)
    assert seen and all("- delivery-harness: Request desk builds" in text.split("THREAD:")[0] for text in seen)
    await e.close()
