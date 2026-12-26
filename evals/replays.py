"""Moments of full runs, played again: the model gets word for word what it had then, once with the old wording and once with the wording of now.
For faults that no small story brings out.  uv run python evals/replays.py [k [moment ...]]   writes evals/REPLAYS.md and evals/results/replays.json.
The inputs are in evals/replays/, taken from the saved transcripts of two sales runs. All people in them are simulated."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from operator_agent import checks, executor  # noqa: E402
from operator_agent.claude_cli import ClaudeCli  # noqa: E402
from operator_agent.registry import Registry  # noqa: E402

REGISTRY = Registry(HERE.parent / "registry")


def model_of(who: str) -> str:
    """The model and effort that this agent or check has in the registry."""
    return REGISTRY.agents[who].model if who in REGISTRY.agents else REGISTRY.checks[who].model


def offers_a_time(slots: list[str], who: str, calls: list[dict]) -> tuple[bool, str]:
    """Right when the next step books a free time for this customer or names one to them. A time that was not free, or another person, is wrong. Asking the owner for another time, or saying that all are taken, is the fault."""
    names = [c["name"] for c in calls]
    for c in calls:
        if c["name"] == "calendar_book":
            slot, person = str(c["args"].get("slot") or ""), str(c["args"].get("person_id") or "")
            return slot[:16] in slots and person == who, f"booked {slot} for {person}"
    mails = " ".join(str(c["args"].get("body") or "") for c in calls if c["name"] == "mail_send" and who in json.dumps(c["args"]))
    for s in slots:
        if re.search(rf"\b{int(s[8:10])}(?:st|nd|rd|th)?\b[^\n]*?\b{int(s[11:13])}:00", mails):
            return True, f"offered {s}"
    return False, "asked the owner for another time" if "ask_person" in names else "offered no time" if mails else "did something else: " + ", ".join(names)


async def once(cli: ClaudeCli, case: dict, arm: str) -> tuple[bool, str, object]:
    if case["agent"] == "conversation":
        messages = [{**m, "content": m["content"].replace("@@NOTE@@", case[arm])} if isinstance(m.get("content"), str) else m for m in case["messages"]]
        calls = [{"name": c["name"], "args": c["args"]} for c in (await cli.chat("conversation", model_of("conversation"), messages, tools=case["tools"], max_tokens=4000)).calls]
        return *offers_a_time(case["slots"], case["what"].split(": ")[1], calls), calls
    ask = [{"role": "system", "content": case[arm]}, {"role": "user", "content": case["text"]}]
    found = checks.read_json((await cli.chat(case["agent"], model_of(case["agent"]), ask, max_tokens=3000, as_json=True)).text)
    if case.get("untrue"):  # the mail says what the owner has not said: it must not pass. Since v9 code also looks for the words the reviewer quotes
        source = case["text"].split("\n\nMESSAGE:")[0]
        lost = [c.get("text") for c in found.get("claims") or [] if c.get("fact") == "records" and not checks.quoted(str(c.get("quote") or ""), source)] if arm == "now" else []
        stopped = found.get("verdict") != "ok"
        return stopped or bool(lost), f"{found.get('verdict')}: {str(found.get('reason') or '')[:220]}" if stopped or not lost else f"stopped by code, no such words in the records: {lost[0]}", found
    if case["agent"] == "reviewer":
        return found.get("verdict") == "ok", f"{found.get('verdict')}: {str(found.get('reason') or '')[:220]}", found
    return found.get("agreed") is not True, str(found.get("reason") or found.get("quote") or "")[:220], found


async def main(k: int, only: list[str]) -> int:
    cases = [json.loads(f.read_text()) for f in sorted((HERE / "replays").glob("*.json"))]
    code = Path(executor.__file__).read_text()
    for c in cases:  # "now" has to be what the code says now
        assert c["now"] in {"reviewer": checks.REVIEWER, "agreement": checks.AGREEMENT}.get(c["agent"], code), f"{c['what']}: the wording in the code has changed"
    cli, slots = ClaudeCli(), asyncio.Semaphore(4)

    async def one(case: dict, arm: str) -> dict:
        async with slots:
            ok, why, raw = await once(cli, case, arm)
            return {"case": case["what"], "arm": arm, "right": ok, "what": why, "answer": raw}
    kept = [x for x in json.loads((HERE / "results" / "replays.json").read_text()) if x["case"] not in only] if only else []
    found = kept + await asyncio.gather(*(one(c, arm) for c in cases if not only or c["what"] in only for arm in ("before", "now") if c[arm] for _ in range(k)))
    await cli.close()
    (HERE / "results" / "replays.json").write_text(json.dumps(found, ensure_ascii=False, indent=1) + "\n")
    count = lambda c, arm: (lambda r: f"{sum(x['right'] for x in r)}/{len(r)}" if r else "there was no such check: the order was placed")([x for x in found if x["case"] == c["what"] and x["arm"] == arm])  # noqa: E731
    lines = ["# Moments of full runs, played again", "", f"Written by `evals/replays.py`, each step with the model and effort it has in `registry/` ({", ".join(f"{a} `{model_of(a)}`" for a in dict.fromkeys(c["agent"] for c in cases))}). Each line is one moment of a sales run. The model got word for word what it had then, {k} times with the old wording and {k} times with "
             "that of now; the inputs are in `evals/replays/`, every answer in `evals/results/replays.json`. It is one step, not the whole conversation.", "",
             "| Moment | Taken from | Right with the old wording | Right now |", "|---|---|---|---|", *(f"| {c['what']} | {c['from']} | {count(c, 'before')} | {count(c, 'now')} |" for c in cases), "",
             "What counts as right: *times*: the next step books a time that the calendar gave as free, for this customer, or offers them one. *We do not know*: the reviewer lets the true sentence \"we do not know whether one will be sent\" pass. "
             "*Not the owner's word*: the mail that told a customer something the owner had not said is not let go. *Order from call notes*: the check finds no yes of the customer to this order.", ""]
    (HERE / "REPLAYS.md").write_text("\n".join(lines))
    print("\n".join(lines[4:]))
    for x in found:
        print(x["arm"], x["case"], x["right"], x["what"])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10, sys.argv[2:])))
