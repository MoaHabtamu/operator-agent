"""The five tools of Operator contract v1 as MCP describes them."""

from __future__ import annotations

from typing import Any

_S, _O = {"type": "string"}, {"type": "object"}


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": properties, "required": required}}


TOOLS = [
    _tool("describe", "Who this operator agent is. The health check.", {}, []),
    _tool("start_session", "Open a run: the owner's brief, the goal and the world's door. Safe to repeat with the same run_id.", {
        "run_id": _S, "client_name": _S, "brief": {}, "goal": _O, "world": _O, "virtual_now": _S,
        "owner_brief_id": _S, "products": {}, "deadline_at": _S}, ["run_id", "world"]),
    _tool("deliver", "One event in virtual time. Safe to repeat with the same event_id.",
          {"event_id": _S, "kind": _S, "virtual_now": _S, "payload": _O}, ["event_id", "kind"]),
    _tool("status", "What the agent is doing now.", {}, []),
    _tool("stop", "The owner's kill switch. Nothing is written to the world after it.", {"stop_id": _S, "reason": _S, "virtual_now": _S}, ["stop_id"]),
]
NAMES = tuple(t["name"] for t in TOOLS)
