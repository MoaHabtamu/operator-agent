"""Who a payload or a tool call is about. Different services name one person by id, address or thread."""

from __future__ import annotations

import json
import re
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


_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NOT_SENDER = re.compile(r"^(to|cc|bcc|recipient|reply_?to|deliver|our|owner|body|text|content|html|snippet|subject|message$|quoted)", re.IGNORECASE)


def _plain(name: Any) -> str:
    """'Mei Lin <mei@acme.example>' is the same person as 'mei@acme.example'."""
    found = _ADDRESS.search(str(name)) if "<" in str(name) else None
    return found.group(0) if found else str(name)


def _senders(data: Any) -> list[str]:
    """Addresses in a mail whose fields we do not know, leaving out those it was sent to and the text people wrote."""
    if isinstance(data, dict):
        return [a for k, v in data.items() if isinstance(v, dict) or not _NOT_SENDER.search(str(k)) for a in _senders(v)]
    if isinstance(data, list):
        return [a for v in data for a in _senders(v)]
    return _ADDRESS.findall(data) if isinstance(data, str) else []


def _names(data: dict[str, Any], way: str, threads: bool = True) -> list[str]:
    layers = [(data, False)]
    for key in (*THEM[way], "person", "contact"):
        if isinstance(data.get(key), dict):
            layers.append((data[key], True))
    layers += [(data[k], False) for k in ("message", "mail", "data", "call", "order") if isinstance(data.get(k), dict)]
    found: list[str] = []
    for layer, is_person in layers:
        for key in (*WHO, *(("id",) if is_person else ()), *THEM[way], *(THREAD if threads else ())):
            value = layer.get(key)
            found += [_plain(v) for v in (value if isinstance(value, list) else [value])
                      if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v).strip()]
    return list(dict.fromkeys(found))


def _orgs(data: dict[str, Any]) -> list[str]:
    return [str(data[k]).lower() for k in ORG if isinstance(data.get(k), (str, int)) and str(data[k]).strip()]


class TwoPeople(ValueError):
    """One call names two different people, such as one person's address with another's thread."""


def subject_of(store: Store, run_id: str, data: dict[str, Any], *, inbound: bool = False) -> str:
    """The person a call or an event is about. Knowing the company alone names a person only if we know one person there."""
    people, orgs = _names(data, "in" if inbound else "out"), _orgs(data)
    if inbound:  # a service's own message links the person's address, thread and message
        who = _names(data, "in", threads=False) or list(dict.fromkeys(_senders(data)))
        links = [n for n in people if n not in who] + ([data["id"]] if isinstance(data.get("id"), str) else [])
        owners = list(dict.fromkeys(s for s in (store.known(run_id, n) for n in links) if s))
        if not who:  # nobody is named, so only a thread we know can say who it is
            return owners[0] if len(owners) == 1 else ""
        mine = store.addresses(run_id, who)
        for owner in owners:  # a colleague who answers in someone's thread is another person
            theirs = store.addresses(run_id, [owner])
            if not (mine and theirs and not mine & theirs):
                who.append(owner)
        subject = store.subject(run_id, who)
        store.link(run_id, subject, links)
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


def other_person(store: Store, run_id: str, about: str, subject: str) -> bool:
    """Whether an agent that works on `about` would reach somebody else. An id and an address that nobody has linked yet may be one person."""
    about = store.known(run_id, about) or about
    if not about or not subject or about == subject:
        return False
    return bool(store.addresses(run_id, [about])) or bool(store.memory(run_id, "prospect", subject))


def opted_out(store: Store, run_id: str, subject: str, data: dict[str, Any]) -> bool:
    """True if this would reach someone who opted out, also when the call names only their company."""
    if store.opted_out(run_id, subject):
        return True
    if _names(data, "out"):
        return False
    return any(store.opted_out(run_id, s) for s in people_at(store, run_id, _orgs(data)))


def left_alone(store: Store, run_id: str, subject: str, data: dict[str, Any], kind: str) -> bool:
    """Whether an opt-out stops this. "Stop emailing me, but go ahead with the work" ends the mail and keeps the order."""
    if kind == "pilot_order" and order_stands(store, run_id, subject):
        return False
    return opted_out(store, run_id, subject, data)


def order_stands(store: Store, run_id: str, subject: str) -> bool:
    return any(m["key"] == "opted_out" and isinstance(m["value"], dict) and m["value"].get("order_stands") is True for m in store.memory(run_id, "prospect", subject))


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
    return _deep_body(payload)


_BODY_NAMES = {"body", "text", "content", "message", "bodytext", "snippet", "plain", "plaintext", "textplain", "bodyplain", "textbody", "html", "bodyhtml"}


def _deep_body(value: Any, depth: int = 0) -> str:
    """The text of a mail whose fields have other names or sit deeper. In a list of messages the last one is the new one."""
    if depth > 4:
        return ""
    if isinstance(value, list):
        return next((t for v in reversed(value) if (t := _deep_body(v, depth + 1))), "")
    if not isinstance(value, dict):
        return ""
    for key, v in value.items():
        if re.sub(r"[^a-z]", "", str(key).lower()) in _BODY_NAMES and isinstance(v, str) and v.strip():
            return v
    return next((t for v in value.values() if isinstance(v, (dict, list)) and (t := _deep_body(v, depth + 1))), "")


_ID_NAMES = ("personid", "contactid", "leadid", "prospectid", "id", "person")
_MAIL_NAMES = ("email", "emailaddress", "mail", "mailaddress", "workemail", "address")


# What the calendar, the orders, the record and the owner's facts already say. A note under such a name would be a second place for it, and it gets old.
_KEPT_ELSEWHERE = re.compile(r"(?:(?:pipeline_)?stage|status|(?:call|meeting|order|pilot|project|delivery)(?:_(?:time|date|status|state|booked|scheduled|outcome|result|confirmation|id))?|ordered|price(?:_told|_change|_quoted)?|follow_?up"
                             r"|(?:current|latest|present|new|overall)_(?:stage|status|state|price)|(?:call|order|pilot|project|delivery|start_date)_(?:agreed|confirmed|approved|yes|go_ahead|placed|released|accepted|current|status))")


def kept_elsewhere(key: str) -> bool:
    return bool(_KEPT_ELSEWHERE.fullmatch(re.sub(r"\W+", "_", key.strip().lower())))


def on_record(store: Store, run_id: str, subject: str) -> str:
    """Stage, call and orders of a person, read from what was done and what the services reported. Nobody writes this down a second time."""
    stage, call, orders = "", "", {}
    for r in store.rows("SELECT kind,tool,args,result,virtual_now FROM actions WHERE run_id=? AND subject=? AND status='done' AND kind IN ('record','booking','pilot_order') ORDER BY num", run_id, subject):
        args, result = json.loads(r["args"]), _object(r["result"])
        if r["kind"] == "record" and args.get("stage"):
            stage = f"stage {args['stage']} (written {r['virtual_now'][:10]})"
        elif r["kind"] == "booking":
            call = f"call {'cancelled' if 'cancel' in r['tool'] else 'booked for ' + str(args.get('slot') or args.get('start') or args.get('start_at') or 'a time in the calendar')}"
        elif r["kind"] == "pilot_order":
            orders[str(result.get("order_id") or r["virtual_now"])] = [str(args.get("product_id") or args.get("product") or "order"), "a change, " if args.get("kind") == "change" else "", f"ordered {r['virtual_now'][:10]}"]
    for r in store.rows("SELECT kind,payload,virtual_now FROM events WHERE run_id=? AND subject=? AND kind IN ('call.updated','delivery.updated') ORDER BY seq", run_id, subject):
        said = _object(r["payload"])
        state = str(said.get("status") or said.get("state") or "")
        if state and r["kind"] == "call.updated" and state not in ("booked", "rescheduled"):
            call = f"call {state} (told {r['virtual_now'][:10]})"
        elif state and str(said.get("order_id")) in orders:
            orders[str(said["order_id"])][2] = f"{state} since {r['virtual_now'][:10]}"
    return "; ".join([p for p in (stage, call) if p] + [f"{what}: {change}{state}" for what, change, state in orders.values()])


def _object(text: str | None) -> dict[str, Any]:
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def only_theirs(store: Store, run_id: str, about: str, found: Any) -> Any:
    """What a specialist gets of a list of everybody: the person it works on and others at that person's company. The rest is left out and counted."""
    if not isinstance(found, dict) or not about:
        return found
    company = lambda who: {str(c).strip().lower() for m in store.memory(run_id, "prospect", who) if m["key"] in ("directory", "company_ids")  # noqa: E731
                           for c in (m["value"] if isinstance(m["value"], list) else [m["value"].get("company"), m["value"].get("company_id"), m["value"].get("lead_id")] if isinstance(m["value"], dict) else []) if c}
    out, mine = dict(found), company(about)
    for name, rows in found.items():
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            continue
        named = [next((s for k, v in r.items() if re.sub(r"[^a-z]", "", str(k).lower()) in _ID_NAMES and isinstance(v, (str, int)) and (s := store.known(run_id, str(v)))), "") for r in rows]
        if not any(named):
            continue  # not a list of people, or nobody knows yet who any of them is
        # An entry that nobody can place stays only while it may still be this person's own, or when it names their company.
        kept = [r for r, who in zip(rows, named) if who == about or (mine & company(who) if who else about not in named or mine & {str(v).strip().lower() for v in r.values()})]
        if len(kept) < len(rows):
            out[name], out["left_out"] = kept, f"{len(rows) - len(kept)} entries that are not about this person or their company"
    return out


def listed_people(found: Any, depth: int = 0) -> list[tuple[str, str, dict[str, Any]]]:
    """(id, address, entry) for every person a service lists, whatever it calls the fields."""
    if depth > 3 or not isinstance(found, (dict, list)):
        return []
    people = []
    for entry in found if isinstance(found, list) else []:
        if not isinstance(entry, dict):
            continue
        flat = {re.sub(r"[^a-z]", "", str(k).lower()): v for k, v in entry.items()}
        inner = {re.sub(r"[^a-z]", "", str(k).lower()): v for d in entry.values() if isinstance(d, dict) for k, v in d.items()}
        who = next((str(flat[k]) for k in _ID_NAMES if isinstance(flat.get(k), (str, int)) and str(flat[k]).strip()), "")
        email = next((a.group(0) for d in (flat, inner) for k in _MAIL_NAMES if isinstance(d.get(k), str) and (a := _ADDRESS.search(d[k]))), "")
        if who and email:
            people.append((who, email, entry))
    if not people:
        for v in found.values() if isinstance(found, dict) else found:
            people += listed_people(v, depth + 1)
    return people
