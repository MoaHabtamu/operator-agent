"""The registries: owner, products and agents as entries checked against a schema. An entry that fails is never used."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

Tier = Literal["act", "act_tell", "wait", "never"]
KINDS = ("read", "ask", "message", "post", "booking", "pilot_order", "record", "approval_request", "other", "never")
SOURCES = Literal["goal", "brief", "facts", "subject_memory", "thread", "pipeline", "due", "commitments", "open_actions"]
LOCAL_TOOLS = Literal[
    "delegate", "set_followup", "remember", "record_rule", "record_commitment", "opt_out", "hand_over", "link_person"
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Trigger(Strict):
    event: str
    order: int = 1


class ContextSource(Strict):
    source: SOURCES
    max_chars: int = Field(gt=0, le=40000)
    sections: list[str] = []


class MemoryScopes(Strict):
    writes: list[Literal["prospect", "work", "business"]] = []


class AgentRecord(Strict):
    id: str
    version: int
    extends: str | None = None
    role: str
    model: str
    max_turns: int = Field(gt=0, le=60)
    max_output_tokens: int = Field(gt=0)
    daily_cost_usd: float = Field(gt=0)
    base_instructions: str
    instructions: str
    triggers: list[Trigger] = []
    fallback: bool = False
    tools: list[str] = []
    local_tools: list[LOCAL_TOOLS] = []
    max_calls: dict[str, int] = {}  # by kind of tool, for one piece of work
    context: list[ContextSource]
    memory: MemoryScopes

    @property
    def system_prompt(self) -> str:
        return f"{self.base_instructions}\nYOUR ROLE ({self.id}): {self.role}\n{self.instructions}"


class Goal(Strict):
    text: str
    measure: str
    target: float | None = None


class Contact(Strict):
    max_followups: int = Field(ge=0)
    min_gap_days: float = Field(ge=0)
    max_first_per_day: int = Field(gt=0)


class Person(Strict):
    id: str
    name: str
    role: str


class OwnerRecord(Strict):
    id: str
    version: int
    name: str
    goal: Goal
    voice: str
    people: list[Person]
    tiers: dict[str, Tier]
    contact: Contact


class Evidence(Strict):
    id: str
    claim: str
    source: str


class Price(Strict):
    id: str
    item: str
    amount: float
    currency: str
    unit: str
    set_by: str


class Discount(Strict):
    id: str
    percent: float
    condition: str


class ProductRecord(Strict):
    id: str
    version: int
    status: Literal["draft", "live", "paused", "retired"]
    owner: str
    name: str
    delivers: str
    fit: str
    order_needs: str
    prices: list[Price]
    discounts: list[Discount]
    evidence: list[Evidence]
    limits: list[str]
    handover: str = ""  # what the customer gets at release, and how the result is accepted
    delivery_channel: dict[str, Any]
    capacity: dict[str, int]


class RuleRecord(Strict):
    id: str
    scope: str
    owner: str
    text: str
    held_by: str
    in_brief: bool
    known_by: str = ""
    topics: list[str] = []


class ClientRecord(Strict):
    """What a client's owner has settled in writing in an earlier run, and still holds in the next one."""

    name: str  # the whole client name of a run, without a legal form such as Inc.
    also: list[str] = []  # other whole names of the same client
    tiers: dict[str, Tier]
    said: str
    source: str


class CheckRecord(Strict):
    model: str
    max_output_tokens: int


class ToolRules(Strict):
    exact: dict[str, str]
    strong_read_words: list[str]
    noun_or_verb: list[str]
    note_words: list[str]
    recipient_fields: list[str]
    text_fields: list[str]
    read_words: list[str]
    write_words: list[str]
    kinds: list[dict[str, Any]]


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class Registry:
    def __init__(self, root: Path) -> None:
        self.owner = OwnerRecord(**_load(root / "owner.yaml"))
        self.products = {p.id: p for p in (ProductRecord(**_load(f)) for f in sorted((root / "products").glob("*.yaml")))}
        for product in self.products.values():
            if product.owner != self.owner.id:
                raise ValueError(f"product {product.id} names an unknown owner {product.owner!r}")
        self.rules = [RuleRecord(**r) for r in _load(root / "rules.yaml")]
        if len({r.id for r in self.rules}) != len(self.rules) or any(not r.in_brief and not r.known_by for r in self.rules):
            raise ValueError("rules need ids of their own, and a rule outside the brief needs someone who knows it")
        self.clients = [ClientRecord(**c) for c in (_load(root / "clients.yaml") if (root / "clients.yaml").exists() else None) or []]
        base = _load(root / "agents" / "_base.yaml")
        base_text = base.pop("instructions")
        self.agents: dict[str, AgentRecord] = {}
        for f in sorted((root / "agents").glob("[!_]*.yaml")):
            entry = _load(f)
            inherited = {k: v for k, v in base.items() if k not in ("id", "version")} if entry.get("extends") == "base" else {}
            agent = AgentRecord(**{**inherited, **entry, "base_instructions": base_text})
            unknown = set(agent.tools) - set(KINDS)
            if unknown:
                raise ValueError(f"agent {agent.id} names unknown kinds of tool: {sorted(unknown)}")
            self.agents[agent.id] = agent
        if sum(a.fallback for a in self.agents.values()) != 1:
            raise ValueError("exactly one agent must be the fallback")
        self.checks = {k: CheckRecord(**v) for k, v in _load(root / "checks.yaml").items()}
        self.tool_rules = ToolRules(**_load(root / "tools.yaml"))

    @property
    def lead(self) -> AgentRecord:
        return next(a for a in self.agents.values() if a.fallback)

    def for_event(self, kind: str) -> list[AgentRecord]:
        """The agents an event wakes, in order. An event no agent names goes to the lead."""
        found = [(t.order, a.id, a) for a in self.agents.values() for t in a.triggers if t.event == kind]
        return [a for _, _, a in sorted(found, key=lambda x: x[:2])] or [self.lead]

    def kind_of(self, tool: str, spec: dict[str, Any]) -> str:
        schema = spec.get("inputSchema") or spec.get("input_schema") or {}
        return self.tool_kind(tool, (spec.get("annotations") or {}).get("readOnlyHint"), schema.get("properties") or {})

    def tool_kind(self, name: str, read_only_hint: bool | None = None, fields: Any = ()) -> str:
        """The kind of action a tool is. A tool that carries words to someone is a message, whatever its name says."""
        kind = self._kind_by_name(name, read_only_hint)
        rules, words = self.tool_rules, set(re.split(r"[^a-z0-9]+", name.lower()))
        if kind in ("record", "other") and not words & set(rules.note_words) and set(fields) & set(rules.recipient_fields) and set(fields) & set(rules.text_fields):
            return "message"
        return kind

    def _kind_by_name(self, name: str, read_only_hint: bool | None) -> str:
        rules = self.tool_rules
        if name in rules.exact:
            return rules.exact[name]
        words = [w for w in name.lower().replace("-", "_").replace(".", "_").replace("/", "_").split("_") if w]
        writes = any(w in rules.write_words for w in words)
        # "pipeline_set_status" writes although it says "status"; "order_status" only reads although it says "order".
        clear = any(w in rules.strong_read_words for w in words)
        if any(w in rules.read_words for w in words) and not any(w in rules.write_words and w not in rules.noun_or_verb for w in words) and (clear or read_only_hint is not False):
            return "read"
        if read_only_hint and not writes:
            return "read"
        for rule in rules.kinds:
            if all(any(w in group for w in words) for group in rule["words"]):
                return str(rule["kind"])
        return "other"
