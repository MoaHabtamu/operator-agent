"""What is left out when there is too much to show, and what never is."""

from __future__ import annotations

from fakes import FakeWorld, Script, engine, event, mail, send, start, tool
from test_reviewed_gaps import MEI, R

from operator_agent import executor
from operator_agent.context import ContextBuilder

PROMISE = "send the check report of the refund pilot"


async def test_a_full_list_loses_words_and_no_entry(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script())
    await start(e)
    at = "2026-12-26T09:00:00Z"
    for n in range(40):
        e.store.put(R, "business", "rules", f"X{n}", {"text": f"Rule number {n} " + "x" * 300}, source="owner", at=at)
        e.store.put(R, "work", f"p{n}", "followup", {"due": "2026-12-26T08:00:00Z", "text": f"write to p{n} " + "y" * 600}, source="lead", at=at)
    text, manifest = ContextBuilder(e.store).build(e.registry.agents["lead"], {**e._run(), "virtual_now": at}, "")
    assert all(f"- p{n}: followup" in text for n in range(40)) and all(f"Rule number {n} " in text for n in range(40))
    assert next(m for m in manifest if m["source"] == "due")["cut"]
    await e.close()


async def test_a_promise_is_seen_after_the_thread_and_the_transcript_were_shortened(tmp_path, monkeypatch):
    """The promise is made on the first day, then so much is written that its mail falls out of view."""
    monkeypatch.setattr(executor, "MAX_TRANSCRIPT_CHARS", 9_000)
    calls = [[("record_commitment", {"person": MEI, "text": PROMISE, "due": "2027-01-20T09:00:00Z"})]]
    world, model = FakeWorld(), Script(conversation=calls)
    world.tools.append(tool("mail_get_thread", ["thread_id"], ["thread_id"], False))
    call = world.call

    async def long_threads(name, args, timeout_s=None):
        return {"messages": "a long old thread " * 120} if name == "mail_get_thread" else await call(name, args, timeout_s)
    world.call = long_threads
    e = engine(tmp_path, world, model)
    await start(e)
    await event(e, "e0", "mail.received", mail("mei", "THE FIRST MAIL. Can we see the report?"))
    for n in range(1, 13):
        model.agents["conversation"] = [[("mail_get_thread", {"thread_id": "th"})] for _ in range(9)] + [send("mei", f"Answer {n}. " + "All of it is written down for you. " * 25)]
        await event(e, f"e{n}", "mail.received", mail("mei", f"Question {n}. " + "And here is a lot more about our week. " * 30, n + 1), at=f"2026-12-26T{n + 6:02d}:00:00Z")
    first = [m for who, m in model.asked if who == "conversation"][-1]
    assert "THE FIRST MAIL" not in first[1]["content"] and "older messages left out" in first[1]["content"]
    assert PROMISE in first[1]["content"].split("## COMMITMENTS")[1]
    assert any("(shortened; read it again" in str(m.get("content")) for who, ms in model.asked if who == "conversation" for m in ms)
    await e.close()
