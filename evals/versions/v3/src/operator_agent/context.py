"""Context assembly: what each agent sees, from where and how much of it. Every part is measured, and the sizes go to the trace."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from operator_agent.checks import SECTIONS
from operator_agent.people import body_of, fence
from operator_agent.registry import AgentRecord
from operator_agent.store import Store

NEVER_CUT = {"commitments"}  # a promise that falls out of view is a promise broken


def days_between(earlier: str, later: str) -> float:
    try:
        a, b = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (earlier, later))
        return (b - a).total_seconds() / 86400
    except (ValueError, TypeError):
        return 0.0


def facts(store: Store, run_id: str, sections: list[str] | None = None) -> list[str]:
    entries = store.memory(run_id, "business")
    wanted = sections or list(SECTIONS)
    first = min((e["virtual_now"][:10] for e in entries), default="")  # a fact that came later says since when it holds
    return [f"- [{s}:{e['key']}] {json.dumps(e['value'], ensure_ascii=False)}" + (f" (since {e['virtual_now'][:10]})" if e["virtual_now"][:10] > first else "") for s in SECTIONS if s in wanted
            for e in entries if e["subject"] == s]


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
    return "\n".join(str(args[k]) for k in ("subject", "title", "body", "text", "message", "content", "html") if isinstance(args.get(k), str))


def contact(store: Store, run_id: str, subject: str) -> Contact:
    items = [(r["seq"], 0, r["virtual_now"], "in", body_of(json.loads(r["payload"])) or r["summary"]) for r in store.rows(
        "SELECT * FROM events WHERE run_id=? AND subject=? AND kind='mail.received'", run_id, subject)]
    # An unconfirmed message counts as sent: they may have received it.
    items += [(r["event_seq"], r["num"], r["virtual_now"], "out", message_text(json.loads(r["args"]))) for r in store.rows(
        "SELECT * FROM actions WHERE run_id=? AND subject=? AND kind='message' AND status IN ('done','started','retry','unknown')",
        run_id, subject)]
    return Contact([(seq, at, way, text) for seq, _, at, way, text in sorted(items)])


class ContextBuilder:
    def __init__(self, store: Store) -> None:
        self.store = store

    def build(self, agent: AgentRecord, run: dict[str, Any], subject: str) -> tuple[str, list[dict[str, Any]]]:
        """The context text and its manifest: each source, its size, and whether it had to be cut."""
        parts, manifest = [f"VIRTUAL TIME NOW: {run['virtual_now']}"], []
        for item in agent.context:
            lines = getattr(self, f"_{item.source}")(run, subject, item.sections)
            text, cut = "\n".join(lines), False
            if len(text) > item.max_chars and item.source not in NEVER_CUT:
                cut = True
                if item.source == "subject_memory":
                    text = self._newest(lines, item.max_chars)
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
        keep = {i for i, line in enumerate(lines) if i == 0 or line.startswith(("- approved:", "- opted_out"))}
        left = limit - sum(len(lines[i]) + 1 for i in keep)
        for i in range(len(lines) - 1, 0, -1):
            if i not in keep:
                left -= len(lines[i]) + 1
                if left < 0:
                    break
                keep.add(i)
        return "\n".join([*(lines[i] for i in sorted(keep)), "(older notes left out)"])

    def _goal(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        goal = run["input"].get("goal") or {}
        return [f"{goal.get('text', '')}\nMeasured by: {goal.get('measure', '')}\nDeadline: {run['input'].get('deadline_at') or 'not given'}"]

    def _brief(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [str(run["input"].get("brief") or "")]

    def _facts(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return facts(self.store, run["run_id"], sections)

    def _subject_memory(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        if not subject:
            return []
        names = [r["alias"] for r in self.store.rows("SELECT alias FROM aliases WHERE run_id=? AND subject=?", run["run_id"], subject)]
        return [f"Person: {subject} (also known as: {', '.join(n for n in names if n != subject) or 'no other name'})"] + [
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
                f"{k}: {v}" for k, v in known.items() if k not in ("company_ids",) and not k.startswith("approved:"))[:260]
            lines.append(f"- {person} | sent {len(talk.sent)}, received {len(talk.received)}, {last} | {about}")
        return lines

    def _work(self, run: dict[str, Any], prefix: str, subject: str = "") -> list[dict[str, Any]]:
        return [m for m in self.store.memory(run["run_id"], "work", subject or None) if m["key"].startswith(prefix)]

    def _commitments(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"- [{m['key'].split(':')[1]}] {m['subject']}: {m['value']['text']} (due {m['value'].get('due') or 'not set'}, made {m['virtual_now']})"
                for m in self._work(run, "commitment:", subject) if m["value"].get("open", True)]

    def due(self, run: dict[str, Any]) -> list[dict[str, Any]]:
        return [m for prefix in ("followup", "commitment:") for m in self._work(run, prefix)
                if m["value"].get("due") and m["value"].get("open", True) and days_between(m["value"]["due"], run["virtual_now"]) >= 0
                and not self.store.opted_out(run["run_id"], m["subject"])]

    def _due(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        return [f"- {m['subject']}: {m['key'].split(':')[0]}, {m['value'].get('text')} (due {m['value']['due']})" for m in self.due(run)]

    def _open_actions(self, run: dict[str, Any], subject: str, sections: list[str]) -> list[str]:
        found = self.store.rows(
            "SELECT * FROM actions WHERE run_id=? AND status IN ('held','retry','unknown') AND (?='' OR subject=?) ORDER BY num",
            run["run_id"], subject, subject)
        words = {"held": "waiting for the owner", "retry": "will be sent again", "unknown": "UNCONFIRMED, it may have happened: check the records"}
        asked = self.store.rows(  # `reason` of a request is empty until the owner has decided it
            "SELECT * FROM actions WHERE run_id=? AND kind='approval_request' AND status='done' AND reason='' AND (?='' OR subject=?) ORDER BY num",
            run["run_id"], subject, subject)
        return [f"- H{r['num']} {r['kind']} for {r['subject']}: {words[r['status']]}. {r['args'][:300]}" for r in found] + [
            f"- The owner was asked on {r['virtual_now']} and has not answered yet; do not ask again: {r['args'][:400]}" for r in asked]
