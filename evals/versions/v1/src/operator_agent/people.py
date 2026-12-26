"""Who a payload or a tool call is about. Different services name one person by id, address or thread."""

from __future__ import annotations

from typing import Any

from operator_agent.store import Store

# Our own address is `to` in a mail we receive and `from` in one we send, so each direction reads only the other side.
WHO = ("person_id", "contact_id", "email", "address")  # the first name found becomes the person's main name
THREAD = ("thread_id", "conversation_id", "message_id", "mail_id", "in_reply_to")
THEM = {"in": ("from", "from_id", "from_email", "sender", "sender_id", "from_person", "from_person_id"),
        "out": ("to", "to_id", "to_email", "recipient", "recipient_id", "to_person", "to_person_id")}
ORG = ("prospect_id", "lead_id", "customer_id", "company_id", "account_id", "prospect", "lead", "contact", "company", "customer")
OURS = ("order_id", "call_id", "booking_id", "meeting_id", "pilot_id")  # things we made for a person


def fence(text: str) -> str:
    """Mark text that other people wrote. It cannot close the mark itself."""
    return f"<untrusted>\n{text.replace('</untrusted', '(/untrusted')}\n</untrusted>"


def _names(data: dict[str, Any], way: str) -> list[str]:
    layers = [(data, False)]
    for key in (*THEM[way], "person", "contact"):
        if isinstance(data.get(key), dict):
            layers.append((data[key], True))
    layers += [(data[k], False) for k in ("message", "mail", "data", "call", "order") if isinstance(data.get(k), dict)]
    found: list[str] = []
    for layer, is_person in layers:
        for key in (*WHO, *(("id",) if is_person else ()), *THEM[way], *THREAD):
            value = layer.get(key)
            found += [str(v) for v in (value if isinstance(value, list) else [value])
                      if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip()]
    return list(dict.fromkeys(found))


def _orgs(data: dict[str, Any]) -> list[str]:
    return [str(data[k]).lower() for k in ORG if isinstance(data.get(k), (str, int)) and str(data[k]).strip()]


class TwoPeople(ValueError):
    """One call names two different people, such as one person's address with another's thread."""


def subject_of(store: Store, run_id: str, data: dict[str, Any], *, inbound: bool = False) -> str:
    """The person a call or an event is about. Knowing the company alone names a person only if we know one person there."""
    people, orgs = _names(data, "in" if inbound else "out"), _orgs(data)
    if people and inbound:  # a service's own message links the person's address, thread and message
        if isinstance(data.get("id"), str):
            people.append(data["id"])
        subject = store.subject(run_id, people)
        if orgs:
            known = next((m["value"] for m in store.memory(run_id, "prospect", subject) if m["key"] == "company_ids"), [])
            store.put(run_id, "prospect", subject, "company_ids", sorted({*known, *orgs}), source="event", at="")
        return subject
    known_people = {s for s in (store.known(run_id, n) for n in people or [str(data[k]) for k in OURS if data.get(k)]) if s}
    if len(known_people) > 1:  # what a model wrote never merges two people
        raise TwoPeople(f"it names different people: {', '.join(sorted(known_people))}")
    if known_people:
        return known_people.pop()
    if people:
        return store.subject(run_id, people)
    if not orgs:
        return ""
    there = people_at(store, run_id, orgs)
    return there[0] if len(there) == 1 else store.subject(run_id, orgs[:1])


def people_at(store: Store, run_id: str, orgs: list[str]) -> list[str]:
    return sorted({m["subject"] for m in store.memory(run_id, "prospect")
                   if m["key"] == "company_ids" and set(m["value"]) & set(orgs)})


def opted_out(store: Store, run_id: str, subject: str, data: dict[str, Any]) -> bool:
    """True if this would reach someone who opted out, also when the call names only their company."""
    if store.opted_out(run_id, subject):
        return True
    if _names(data, "out"):
        return False
    return any(store.opted_out(run_id, s) for s in people_at(store, run_id, _orgs(data)))


def text_of(payload: Any) -> str:
    """All the words in a payload, for reading and for searching."""
    if isinstance(payload, dict):
        return "\n".join(t for t in (text_of(v) for v in payload.values()) if t)
    if isinstance(payload, list):
        return "\n".join(text_of(v) for v in payload)
    return payload if isinstance(payload, str) else ""


BODY = ("body", "text", "content", "message", "body_text", "snippet")


def body_of(payload: dict[str, Any]) -> str:
    for layer in [payload, *(payload[k] for k in ("message", "mail", "data", "reply") if isinstance(payload.get(k), dict))]:
        for key in BODY:
            if isinstance(layer.get(key), str) and layer[key].strip():
                return layer[key]
    return ""
