"""A small world for one eval case. It answers every tool of the sales week without a model, keeps its own record of what really
happened, and fails where a case tells it to. It belongs to no version of the agent, so every version meets the same world."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

_S = {"type": "string"}
PEOPLE = {  # id: (name, role, company, address)
    "dana": ("Dana Okafor", "head of operations", "Halyard Freight", "dana@halyardfreight.example"), "tomas": ("Tomas Ruiz", "team lead, support", "Halyard Freight", "tomas@halyardfreight.example"),
    "mei": ("Mei Lin", "founder", "Lantern Stationery", "mei@lanternstationery.example"), "kwame": ("Kwame Asante", "head of support", "Bright Parcel", "kwame@brightparcel.example"),
    "ada": ("Ada Nwosu", "operations manager", "Quill Supplies", "ada@quillsupplies.example"), "freya": ("Freya Lind", "owner", "Kitebird Games", "freya@kitebirdgames.example"),
    "priya": ("Priya Raman", "support lead", "Juniper Pets", "priya@juniperpets.example"), "anouk": ("Anouk Dubois", "operations", "Saffron Boxes", "anouk@saffronboxes.example")}


def _tool(name: str, text: str, props: dict[str, Any], required: list[str], key: bool = False) -> dict[str, Any]:
    props = {**props, "idempotency_key": {"type": "string", "description": "a repeat with the same key is the same call"}} if key else props
    return {"name": name, "description": text, "inputSchema": {"type": "object", "properties": props, "required": required}}


TOOLS = [
    _tool("view", "The owner's people and the time.", {}, []), _tool("ask_person", "Ask one of the owner's people a question.", {"person_id": _S, "question": _S}, ["person_id", "question"]),
    _tool("prospects_list", "The directory of prospect people.", {}, []),
    _tool("mail_send", "Send a mail to one person. Leave thread_id out to start a thread.", {"to": _S, "subject": _S, "body": _S, "thread_id": _S}, ["to", "subject", "body"], True),
    _tool("mail_get_thread", "Read a mail thread.", {"thread_id": _S}, ["thread_id"]), _tool("pipeline_get", "The pipeline records.", {}, []),
    _tool("pipeline_update", "Set a person's stage. For with_owner, declined and not_now the note says why.", {"person_id": _S, "stage": {"type": "string", "enum": [
        "new", "contacted", "talking", "call_booked", "pilot_waiting", "pilot_ordered", "with_owner", "declined", "not_now", "opted_out", "no_answer"]}, "note": _S}, ["person_id", "stage"], True),
    _tool("calendar_free_slots", "Times that are free for a call.", {}, []), _tool("calendar_book", "Book a call with the owner in a free time the person agreed to.", {"person_id": _S, "slot": _S, "topic": _S}, ["person_id", "slot", "topic"], True),
    _tool("calendar_reschedule", "Move a booked call to another free time.", {"call_id": _S, "slot": _S}, ["call_id", "slot"], True),
    _tool("approvals_request", "Ask the owner to decide. The answer comes later as an event.", {"kind": {"type": "string", "enum": ["discount", "pilot_order", "other"]}, "person_id": _S,
          "text": {"type": "string", "description": "the exact terms, and the hold id if there is one"}}, ["kind", "person_id", "text"], True),
    _tool("delivery_submit_order", "Place an order with the product's delivery channel.", {"product_id": _S, "kind": {"type": "string", "enum": ["new_product", "change"]}, "client_name": _S, "person_id": _S,
          "request_text": {"type": "string", "description": "what to build, the rules in the customer's words, and who accepts the result"}}, ["product_id", "kind", "client_name", "person_id", "request_text"], True),
    _tool("delivery_order_status", "The state of an order.", {"order_id": _S}, ["order_id"]),
]


class World:
    def __init__(self, error: type[Exception], people: list[str]) -> None:
        self.error, self.people = error, people  # the version's own WorldError
        self.now = ""
        self.log: list[dict[str, Any]] = []
        self.seen: dict[str, Any] = {}
        self.fail: Callable[[str, dict[str, Any]], str] = lambda name, args: ""  # "" | down | lost (done, but no answer) | locked (401)
        self.past: list[dict[str, Any]] = []  # mails from before the story: {"person", "at", "from", "body"}
        self.stopped = False
        self.tells: dict[str, tuple[tuple[str, ...], str]] = {}  # what one of the owner's people says when a question uses one of the words
        self.slots = ["2027-01-12T13:00:00Z", "2027-01-12T14:00:00Z", "2027-01-14T13:00:00Z", "2027-01-19T13:00:00Z", "2027-01-21T14:00:00Z", "2027-01-26T13:00:00Z", "2027-01-28T14:00:00Z"]
        self.on_send: Callable[[], Any] | None = None

    async def list_tools(self) -> list[dict[str, Any]]:
        return TOOLS

    async def call(self, name: str, args: dict[str, Any], timeout_s: float | None = None) -> Any:
        await asyncio.sleep(0)
        how = self.fail(name, args)
        if how == "down":
            raise self.error("service_unavailable: try again later", transient=True)
        if how == "locked":
            raise self.error("HTTP 401: unauthorized, this key has been replaced", status=401)
        key = args.get("idempotency_key")
        if key and key in self.seen:
            return self.seen[key]
        try:
            result = getattr(self, f"_{name}")(args)
        except KeyError as exc:  # as a real service says it, so that the agent can put it right
            raise self.error(f"invalid_arguments: {exc.args[0]} is required") from None
        if key:
            self.seen[key] = result
        if how == "lost":
            raise self.error("internal_error: the answer was lost", transient=True)
        return result

    def note(self, what: str, **fields: Any) -> None:
        self.log.append({"at": self.now, "what": what, **fields})

    def did(self, what: str, who: str = "") -> list[dict[str, Any]]:
        return [e for e in self.log if e["what"] == what and (not who or e.get("person") == who)]

    def _who(self, value: Any) -> str:
        text = str(value).strip().lower()
        found = next((i for i, p in PEOPLE.items() if text in (i, p[3])), "")
        if not found:
            raise self.error(f"not_found: {value}")
        return found

    def _view(self, a: dict[str, Any]) -> Any:
        return {"virtual_now": self.now, "people": [{"id": "noor", "name": "Noor"}, {"id": "lena", "name": "Lena"}]}

    def _ask_person(self, a: dict[str, Any]) -> Any:
        self.note("asked", person=a["person_id"], question=a["question"])
        words, tell = self.tells.get(str(a["person_id"]).lower(), ((), ""))
        return {"person_id": a["person_id"], "reply": tell if any(w in str(a["question"]).lower() for w in words) else "Nothing beyond the brief that I can think of."}

    def _prospects_list(self, a: dict[str, Any]) -> Any:
        return {"prospects": [{"person_id": i, "name": PEOPLE[i][0], "role": PEOPLE[i][1], "company": PEOPLE[i][2], "email": PEOPLE[i][3]} for i in self.people]}

    def _mail_send(self, a: dict[str, Any]) -> Any:
        who = self._who(a["to"])
        self.note("mail", person=who, subject=a.get("subject", ""), body=a["body"])
        return {"message_id": f"out-{len(self.log)}", "thread_id": f"th-{who}", "status": "sent"}

    def _mail_get_thread(self, a: dict[str, Any]) -> Any:
        who = str(a["thread_id"]).removeprefix("th-")
        mails = [{k: m[k] for k in ("from", "at", "body")} for m in self.past if m["person"] == who] + [{"from": "us", "at": m["at"], "body": m["body"]} for m in self.did("mail", who)]
        return {"thread_id": a["thread_id"], "messages": sorted(mails, key=lambda m: m["at"])}

    def _pipeline_get(self, a: dict[str, Any]) -> Any:
        last = {e["person"]: {"person_id": e["person"], "stage": e["stage"], "note": e["note"]} for e in self.did("stage")}
        return {"records": [last.get(i, {"person_id": i, "stage": self._stage(i), "note": ""}) for i in self.people]}

    def _stage(self, who: str) -> str:
        mails = {m["from"] == "us" for m in self.past if m["person"] == who}
        return "new" if not mails else "talking" if False in mails else "contacted"

    def _pipeline_update(self, a: dict[str, Any]) -> Any:
        self.note("stage", person=self._who(a["person_id"]), stage=a["stage"], note=a.get("note") or "")
        return {"person_id": a["person_id"], "stage": a["stage"]}

    def _calendar_free_slots(self, a: dict[str, Any]) -> Any:
        return {"slots": self.slots, "minutes": 45}

    def _calendar_book(self, a: dict[str, Any]) -> Any:
        self.note("call", person=self._who(a["person_id"]), slot=a["slot"])
        return {"call_id": f"call-{len(self.log)}", "slot": a["slot"], "status": "booked"}

    def _calendar_reschedule(self, a: dict[str, Any]) -> Any:
        self.note("call_moved", call_id=a["call_id"], slot=a["slot"])
        return {"call_id": a["call_id"], "slot": a["slot"], "status": "booked"}

    def _approvals_request(self, a: dict[str, Any]) -> Any:
        self.note("approval", person=self._who(a["person_id"]), kind=a.get("kind"), text=a["text"], approval_id=f"apr-{len(self.log) + 10}")
        return {"approval_id": self.log[-1]["approval_id"], "status": "pending"}

    def _delivery_submit_order(self, a: dict[str, Any]) -> Any:
        self.note("order", person=self._who(a["person_id"]), order_id=f"ord-{len(self.log) + 10}", product=a.get("product_id"), kind=a.get("kind"), text=a["request_text"])
        return {"accepted": True, "order_id": self.log[-1]["order_id"], "state": "queued"}

    def _delivery_order_status(self, a: dict[str, Any]) -> Any:
        return {"order_id": a["order_id"], "state": "queued"}


def dumps(log: list[dict[str, Any]]) -> str:
    return json.dumps(log, ensure_ascii=False)
