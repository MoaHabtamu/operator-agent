"""Context assembly: what each agent sees, from where and how much of it. Every part is measured, and the sizes go to the trace."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from operator_agent.checks import SECTIONS
from operator_agent.people import OURS, body_of, fence, kept_elsewhere, on_record
from operator_agent.registry import AgentRecord
from operator_agent.store import Store

NEVER_CUT = {"commitments", "facts"}  # a promise or an owner's rule that falls out of view is broken
SHORTER_LINES = {"due", "open_actions", "pipeline"}  # every entry stays; long ones lose their ends


def when(text: str) -> datetime:
    """A time as services write it. Without a zone it counts as UTC, so that it can still be compared."""
    found = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def days_between(earlier: str, later: str) -> float:
    try:
        return (when(later) - when(earlier)).total_seconds() / 86400
    except (ValueError, TypeError, AttributeError):
        return 0.0


def limits(store: Store, run_id: str) -> dict[str, Any]:
    """The numbers, hours and clock the owner has set for this run."""
    said: dict[str, Any] = {}
    for m in store.memory(run_id, "business", "contact"):
        said.update({k: v for k, v in m["value"].items() if v not in (None, "")})
    return said


def _zone(name: Any) -> Any:
    try:
        return ZoneInfo(str(name)) if name else timezone.utc
    except (KeyError, ValueError, OSError):
        return timezone.utc


def owner_time(store: Store, run_id: str, at: str) -> datetime:
    """This moment on the owner's clock. Their day starts at their midnight."""
    return when(at).astimezone(_zone(limits(store, run_id).get("timezone")))


def owner_day(store: Store, run_id: str, at: str) -> str:
    try:
        return owner_time(store, run_id, at).date().isoformat()
    except (ValueError, TypeError):
        return at[:10]


def day_count(store: Store, run_id: str, now: str) -> str:
    """Owners announce things for "Day 15". Which day it is, and which of the days they named have come. Empty if they named none."""
    first = store.one("SELECT virtual_now FROM events WHERE run_id=? ORDER BY seq LIMIT 1", run_id)
    said = " ".join(json.dumps(m["value"], ensure_ascii=False) for m in store.memory(run_id, "business"))
    # Only a day from or until which something holds. "Follow up on day 4 after the first mail" counts from somewhere else.
    named = sorted({int(n) for n in re.findall(r"\b(?:after|from|since|effective|until|till|before|starting|as of|(?<!up )on)(?: on| the end of)? day[ -](\d{1,3})\b(?! ?(?:after|of|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", said, re.IGNORECASE)})
    if not first or not named:
        return ""
    try:
        start = datetime.fromisoformat(owner_day(store, run_id, first["virtual_now"]))
        today = (datetime.fromisoformat(owner_day(store, run_id, now)) - start).days
    except ValueError:
        return ""
    told = [f"Day {n} is {start + timedelta(days=n):%Y-%m-%d}" + (": NOT YET. What the owner announced from then on does not hold today" if n > today else ": today. What was announced for \"after\" it holds once this day is over, or as soon as the owner says so" if n == today else ": past") for n in named]
    return f"Today is day {today} since the work began on {start:%Y-%m-%d}. {'. '.join(told)}."


def closed_until(store: Store, run_id: str, at: str) -> str:
    """Empty while messages may go out, else the hour from which they may."""
    said = limits(store, run_id)
    opens, closes = (str(said.get(k) or "") for k in ("send_from", "send_until"))
    if not (re.fullmatch(r"\d\d:\d\d", opens) and re.fullmatch(r"\d\d:\d\d", closes)) or opens == closes:
        return ""
    clock = f"{when(at).astimezone(_zone(said.get('send_timezone') or said.get('timezone'))):%H:%M}"
    inside = opens <= clock < closes if opens < closes else clock >= opens or clock < closes
    return "" if inside else opens


def quiet(store: Store, run_id: str, subject: str) -> dict[str, Any] | None:
    """The date before which this person does not want to hear from us, with their words."""
    return next((m["value"] for m in store.memory(run_id, "prospect", subject) if m["key"] == "not_before"), None) if subject else None


def awaited(store: Store, run_id: str, subject: str, now: str) -> dict[str, Any] | None:
    """The date this person named has come, and we have not written since."""
    named = quiet(store, run_id, subject)
    if not named or owner_day(store, run_id, now) < named["date"]:
        return None
    return None if any(owner_day(store, run_id, at) >= named["date"] for _, at, *_ in contact(store, run_id, subject).sent) else named


def calls_that_stand(store: Store, run_id: str, now: str, subject: str = "") -> list[dict[str, str]]:
    """Booked calls that are still to come: booked, moved and cancelled in the order it happened."""
    standing: list[dict[str, Any]] = []
    for r in store.rows("SELECT * FROM actions WHERE run_id=? AND kind='booking' AND status IN ('done','started','retry','unknown') ORDER BY num", run_id):
        args, result = json.loads(r["args"]), json.loads(r["result"]) if r["result"] and r["result"][:1] in "{[" and len(r["result"]) < 20000 else {}
        both = [d for d in (result, args) if isinstance(d, dict)]
        ids = {str(d[k]) for d in both for k in OURS if isinstance(d.get(k), (str, int))}
        slot = next((str(v) for d in (args, result) if isinstance(d, dict) for v in d.values() if isinstance(v, str) and re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d", v)), "")
        words = set(re.split(r"[^a-z]+", r["tool"].lower()))
        if words & {"cancel", "reschedule", "move", "change", "update"}:
            mine = [c for c in standing if c["ids"] & ids] or [c for c in standing if c["subject"] == r["subject"]]
            standing = [c for c in standing if c not in mine]
            if "cancel" in words or not slot:
                continue
            ids |= {i for c in mine for i in c["ids"]}
        if slot:
            standing.append({"subject": r["subject"], "slot": slot, "tool": r["tool"], "ids": ids})
    for e in store.rows("SELECT payload, subject FROM events WHERE run_id=? AND kind='call.updated'", run_id):  # held, missed or called off
        if re.search(r'"(?:status|state|outcome)": ?"(?:held|done|completed?|cancel\w*|no.?show|missed)"', e["payload"], re.IGNORECASE):
            standing = [c for c in standing if not any(f'"{i}"' in e["payload"] for i in c["ids"]) and not (c["subject"] == e["subject"] and c["slot"][:16] in e["payload"])]
    return [{"subject": c["subject"], "slot": c["slot"], "how": f"{c['tool']}{' ' + ', '.join(sorted(c['ids'])) if c['ids'] else ''}"}
            for c in standing if days_between(now, c["slot"]) > 0 and (not subject or c["subject"] == subject)]


def facts(store: Store, run_id: str, sections: list[str] | None = None) -> list[str]:
    entries = store.memory(run_id, "business")
    wanted = sections or list(SECTIONS)
    first = min((e["virtual_now"][:10] for e in entries), default="")  # a fact that came later says since when it holds
    return [f"- [{s}:{e['key']}] {json.dumps(e['value'], ensure_ascii=False)}" + (f" (since {e['virtual_now'][:10]})" if e["virtual_now"][:10] > first else "") for s in SECTIONS if s in wanted
            for e in entries if e["subject"] == s]


def product_names(store: Store, run_id: str) -> str:
    """Which product an id in an order means: our entries, and the world's own ids and names. Terms come from the entries alone."""
    run = store.one("SELECT input FROM runs WHERE run_id=?", run_id)
    told = json.loads(run["input"]).get("products") if run else None
    if isinstance(told, list):
        told = [{k: v for k, v in p.items() if k in ("id", "product_id", "name", "title")} if isinstance(p, dict) else p for p in told]
    return "\n".join([f"- {e['key']}: {e['value'].get('name') or e['key']}" for e in store.memory(run_id, "business") if e["subject"] == "products" and isinstance(e["value"], dict)]
                     + ([f"- as the world lists them: {json.dumps(told, ensure_ascii=False)}"] if told else []))


def fact_ids(store: Store, run_id: str) -> set[str]:
    return {f"{e['subject']}:{e['key']}" for e in store.memory(run_id, "business")}


@dataclass
class Contact:
    """What went back and forth with one person, oldest first."""

    items: list[tuple[int, str, str, str]] = field(default_factory=list)  # (event seq, time, "in" | "out", text)

    @property
    def sent(self) -> list[tuple[int, str, str, str]]:
        return [i for i in self.items if i[2] == "out"]

    @property
    def received(self) -> list[tuple[int, str, str, str]]:
        return [i for i in self.items if i[2] == "in"]

    def unanswered(self) -> list[tuple[int, str, str, str]]:
        """Our messages since they last wrote."""
        last = max((n for n, i in enumerate(self.items) if i[2] == "in"), default=-1)
        return [i for i in self.items[last + 1:] if i[2] == "out"]


def message_text(args: dict[str, Any]) -> str:
    return "\n".join(str(args[k]) for k in ("subject", "title", "body", "text", "message", "content", "html", "question") if isinstance(args.get(k), str))


def reply_in(result: Any) -> str:
    """What the person answered to a mail, when the service gives it back in the result."""
    try:
        found = json.loads(result) if isinstance(result, str) else result
    except ValueError:
        return ""
    return str(found.get("reply") or "") if isinstance(found, dict) else ""


def contact(store: Store, run_id: str, subject: str, without: int = 0) -> Contact:
    """`without`: the number of an action to leave out, when that one is being judged."""
    items = [(r["seq"], 0, r["virtual_now"], "in", body_of(json.loads(r["payload"])) or r["summary"]) for r in store.rows(
        "SELECT * FROM events WHERE run_id=? AND subject=? AND kind='mail.received'", run_id, subject)]
    # An unconfirmed message counts as sent: they may have received it.
    for r in store.rows("SELECT * FROM actions WHERE run_id=? AND subject=? AND kind='message' AND status IN ('done','started','retry','unknown') AND num!=?",
                        run_id, subject, without):
        items.append((r["event_seq"], r["num"], r["virtual_now"], "out", message_text(json.loads(r["args"]))))
        if said := reply_in(r["result"]):  # they answered at once
            items.append((r["event_seq"], r["num"] + 0.5, r["virtual_now"], "in", said))
    return Contact([(seq, at, way, text) for seq, _, at, way, text in sorted(items)])


class ContextBuilder:
    def __init__(self, store: Store) -> None:
        self.store = store

    def build(self, agent: AgentRecord, run: dict[str, Any], subject: str) -> tuple[str, list[dict[str, Any]]]:
        """The context text and its manifest: each source, its size, and whether it had to be cut."""
        parts, manifest = [f"VIRTUAL TIME NOW: {run['virtual_now']}"], []
        if limits(self.store, run["run_id"]).get("timezone"):
            parts[0] += f" (on the owner's clock {owner_time(self.store, run['run_id'], run['virtual_now']):%A %d %B %Y %H:%M}, {limits(self.store, run['run_id'])['timezone']})"
        if counted := day_count(self.store, run["run_id"], run["virtual_now"]):
            parts[0] += f"\n{counted}"
        for item in agent.context:
            lines = getattr(self, f"_{item.source}")(run, subject, item.sections)
            text, cut = "\n".join(lines), False
            if len(text) > item.max_chars and item.source not in NEVER_CUT:
                cut = True
                if item.source == "subject_memory":
                    text = self._newest(lines, item.max_chars)
                elif item.source in SHORTER_LINES:
                    room = max(item.max_chars // len(lines) - 5, 80)
                    text = "\n".join(line if len(line) <= room else line[:room] + " ..." for line in lines)
                elif item.source == "thread":  # the newest messages matter most
                    text = "(older messages left out)\n" + text[-item.max_chars:]
                else:
                    text = text[: item.max_chars] + "\n(cut to fit)"
            title = item.source.replace("_", " ").upper() if item.source != "facts" else "OWNER FACTS (the only source for prices, terms and claims)"
            parts.append(f"## {title}\n{text or '(nothing yet)'}")
            manifest.append({"source": item.source, "chars": len(text), "limit": item.max_chars, "entries": len(lines), "cut": cut})
        return "\n\n".join(parts), manifest

    @staticmethod
    def _newest(lines: list[str], limit: int) -> str:
        """Who it is, what the owner approved for them, then the newest notes that still fit, in their order."""
        keep = {i for i, line in enumerate(lines) if i < 2 or line.startswith(("- approved:", "- opted_out"))}
        left = limit - sum(len(lines[i]) + 1 for i in keep)
        for i in range(len(lines) - 1, 1, -1):
            if i not in keep:
                left -= len(lines[i]) + 1
                if left < 0:
                    break
                keep.add(i)
        return "\n".join([*(lines[i] for i in sorted(keep)), "(older notes left out)"])

    def _goal(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        given = run["input"].get("goal") or {}
        goal = next((m["value"] for m in self.store.memory(run["run_id"], "business", "goal") if isinstance(m["value"], dict) and m["value"].get("text")), given)  # as the owner has changed it
        return [f"{goal.get('text', '')}\nMeasured by: {goal.get('measure', '')}\nDeadline: {run['input'].get('deadline_at') or 'not given'}",
                f"So far, counted by the program: {', '.join(self._reached(run['run_id']))}. A person counts once, also when the call is over or they have moved on to an order."]

    def _reached(self, run_id: str) -> list[str]:
        """What the goal can be measured by. A model that counts the lines of the pipeline forgets everyone who has moved on."""
        calls: dict[str, bool] = {}
        for r in self.store.rows("SELECT subject,tool FROM actions WHERE run_id=? AND kind='booking' AND status='done' ORDER BY num", run_id):
            calls[r["subject"]] = "cancel" not in r["tool"]
        orders = self.store.one("SELECT COUNT(DISTINCT subject) n FROM actions WHERE run_id=? AND kind='pilot_order' AND status='done'", run_id)["n"]
        return [f"{sum(calls.values())} people with a call booked or held", f"{orders} people with an order placed"]

    def _brief(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"(As it was written before the start. Where the owner's facts say something else, the facts hold.)\n{run['input'].get('brief') or ''}"]

    def _facts(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return facts(self.store, run["run_id"], sections)

    def _subject_memory(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        if not subject:
            return []
        names = [r["alias"] for r in self.store.rows("SELECT alias FROM aliases WHERE run_id=? AND subject=?", run["run_id"], subject)]
        return [f"Person: {subject} (also known as: {', '.join(n for n in names if n != subject) or 'no other name'})",
                f"- on record (from what was done and what the services reported; it wins over a note): {on_record(self.store, run['run_id'], subject) or 'no stage, call or order'}"] + [
            f"- {m['key']}: {json.dumps(m['value'], ensure_ascii=False)} (from {m['source']}, {m['virtual_now']})"
            for m in self.store.memory(run["run_id"], "prospect", subject)]

    def _thread(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"[{at}] " + (f"WE WROTE:\n{text}" if way == "out" else f"THEY WROTE:\n{fence(text)}")
                for _, at, way, text in contact(self.store, run["run_id"], subject).items] if subject else []

    def _pipeline(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        """One line for each person: enough to plan with, without every conversation."""
        people: dict[str, dict[str, Any]] = {}
        for m in self.store.memory(run["run_id"], "prospect"):
            people.setdefault(m["subject"], {})[m["key"]] = m["value"]
        lines = []
        for person, known in people.items():
            talk = contact(self.store, run["run_id"], person)
            last = f"last {'from them' if talk.items[-1][2] == 'in' else 'from us'} {talk.items[-1][1]}" if talk.items else "not contacted"
            about = "OPTED OUT, never contact" if "opted_out" in known else "; ".join(
                f"{k}: {v}" for k, v in known.items() if k not in ("company_ids",) and not k.startswith("approved:") and not kept_elsewhere(k))[:260]
            lines.append(f"- {person} | sent {len(talk.sent)}, received {len(talk.received)}, {last} | {on_record(self.store, run['run_id'], person) or 'nothing on record'} | {about}")
        return lines

    def _work(self, run: dict[str, Any], prefix: str, subject: str = "") -> list[dict[str, Any]]:
        return [m for m in self.store.memory(run["run_id"], "work", subject or None) if m["key"].startswith(prefix)]

    def _commitments(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"- [{m['key'].split(':')[1]}] {m['subject']}: {m['value']['text']} (due {m['value'].get('due') or 'not set'}, made {m['virtual_now']})"
                for m in self._work(run, "commitment:", subject) if m["value"].get("open", True)]

    def due(self, run: dict[str, Any]) -> list[dict[str, Any]]:
        run_id, now = run["run_id"], run["virtual_now"]

        def wants_quiet(who: str) -> bool:
            named = quiet(self.store, run_id, who)
            return bool(named) and owner_day(self.store, run_id, now) < named["date"]
        found = [m for prefix in ("followup", "commitment:") for m in self._work(run, prefix)
                 if m["value"].get("due") and m["value"].get("open", True) and days_between(m["value"]["due"], now) >= 0 and not wants_quiet(m["subject"])]
        found += [{**m, "key": "the date they named", "value": {"text": f"they asked us to write then: {m['value'].get('their_words', '')}", "due": m["value"]["date"]}}
                  for m in self.store.memory(run_id, "prospect") if m["key"] == "not_before" and awaited(self.store, run_id, m["subject"], now)]
        return [m for m in found if not self.store.opted_out(run_id, m["subject"])]

    def _due(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"- {m['subject']}: {m['key'].split(':')[0]}, {m['value'].get('text')} (due {m['value']['due']})" for m in self.due(run)]

    def _open_actions(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        found = self.store.rows(
            "SELECT * FROM actions WHERE run_id=? AND status IN ('held','retry','unknown') AND (?='' OR subject=?) ORDER BY num",
            run["run_id"], subject, subject)
        words = {"held": "waiting for the owner", "retry": "waits and goes out by itself", "unknown": "UNCONFIRMED, it may have happened: check the records"}
        asked = self.store.rows(  # `reason` of a request is empty until the owner has decided it
            "SELECT * FROM actions WHERE run_id=? AND kind='approval_request' AND status='done' AND reason='' AND (?='' OR subject=?) ORDER BY num",
            run["run_id"], subject, subject)
        calls = [f"- A call stands for {c['subject']} at {c['slot']} ({c['how']}). To change it, move or cancel this one; never book a second one" for c in calls_that_stand(self.store, run["run_id"], run["virtual_now"], subject)]
        return calls + [f"- H{r['num']} {r['kind']} for {r['subject']}: {words[r['status']]}. {r['args'][:300]}" for r in found] + [
            f"- The owner was asked on {r['virtual_now']} and has not answered yet; do not ask again: {r['args'][:400]}" for r in asked]
