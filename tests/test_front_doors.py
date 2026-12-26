"""The two ways Sim Hours reaches the agent: signed HTTPS, tried with the official MCP client's format, and the relay."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time

import httpx
from fakes import BRIEF, FakeWorld, Script, engine, settled

from operator_agent.config import ROOT
from operator_agent.registry import Registry
from operator_agent.relay import Relay
from operator_agent.server import create_app
from operator_agent.signing import sign
from operator_agent.world import McpClient

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
SESSION = {"run_id": "r1", "brief": BRIEF, "goal": {"text": "g", "measure": "m"}, "virtual_now": "2026-12-25T09:00:00Z",
           "world": {"mcp_url": "https://w.example/mcp", "operator_token": "t", "expires_at": "2099-01-01T00:00:00Z"}}


def signed(body: dict, message_id: str = "m1", at: int | None = None, secret: str = SECRET) -> dict:
    raw, stamp = json.dumps(body).encode(), at or int(time.time())
    return {"content": raw, "headers": {"webhook-id": message_id, "webhook-timestamp": str(stamp), "webhook-signature": sign(secret, message_id, stamp, raw)}}


def call(tool: str, args: dict | None = None) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}}


async def test_https_door_checks_signatures_and_answers_repeats(tmp_path):
    e = engine(tmp_path, FakeWorld(), Script(), signing_secret=SECRET)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(create_app(e)), base_url="https://agent.example") as http:
        assert (await http.post("/mcp", json=call("describe"))).status_code == 401
        assert (await http.post("/mcp", **signed(call("describe"), at=int(time.time()) - 400))).status_code == 401
        assert (await http.post("/mcp", **signed(call("describe"), secret="whsec_AAAA"))).status_code == 401
        tools = (await http.post("/mcp", **signed({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))).json()["result"]["tools"]
        assert [t["name"] for t in tools] == ["describe", "start_session", "deliver", "status", "stop"]
        about = (await http.post("/mcp", **signed(call("describe")))).json()["result"]["structuredContent"]
        assert (about["contract"], about["contract_version"]) == ("operator", "1")
        same = [(await http.post("/mcp", **signed(call("start_session", SESSION), "m2"))).json() for _ in range(2)]
        assert same[0] == same[1] and same[0]["result"]["structuredContent"]["accepted"] is True
        await settled(e)
        state = (await http.post("/mcp", **signed(call("status"), "m3"))).json()["result"]["structuredContent"]
        assert state["state"] == "idle"
        assert (await http.post("/mcp", **signed({"jsonrpc": "2.0", "method": "notifications/initialized"}, "m4"))).status_code == 202
    await e.close()


async def test_the_official_mcp_client_can_use_it(tmp_path):
    import uvicorn
    from mcp import ClientSession
    from mcp.client import streamable_http

    e = engine(tmp_path, FakeWorld(), Script(), allow_unsigned=True)
    server = uvicorn.Server(uvicorn.Config(create_app(e), port=0, log_level="error"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/mcp"
    connect = getattr(streamable_http, "streamable_http_client", None) or streamable_http.streamablehttp_client
    async with connect(url) as streams, ClientSession(streams[0], streams[1]) as session:
        await session.initialize()
        assert len((await session.list_tools()).tools) == 5
        result = await session.call_tool("describe", {})
        assert json.loads(result.content[0].text)["contract"] == "operator"
    own = McpClient(url, "t")  # our own client reads the same server
    assert (await own.call("status", {}))["state"] == "idle"
    await own.close()
    server.should_exit = True
    await task


class FakeRelay:
    def __init__(self, items: list[dict]) -> None:
        self.items, self.acked, self.replies = items, [], []

    async def call(self, name: str, args: dict, timeout_s: float | None = None):
        await asyncio.sleep(0.001)
        if name == "endpoint_inbox_next":
            return {"item": self.items.pop(0)} if self.items else {"item": None}
        if name == "endpoint_inbox_ack":
            self.acked.append(args["message_id"])
            return {"status": "ok"}
        assert args["message_id"] in self.acked
        self.replies.append(args)
        return {"status": "accepted"}


async def test_the_relay_answers_every_kind_of_item(tmp_path):
    soon = int(time.time() * 1000) + 30_000
    relay = FakeRelay([{"message_id": "h", "kind": "health", "tool": "describe", "args": {}, "deadline_ms": soon},
                       {"message_id": "s", "kind": "call", "tool": "start_session", "args": SESSION, "run_id": "r1", "deadline_ms": soon},
                       {"message_id": "x", "kind": "call", "tool": "submit_order", "args": {}, "deadline_ms": soon},
                       {"message_id": "d", "kind": "call", "tool": "deliver", "run_id": "r1", "deadline_ms": soon,
                        "args": {"event_id": "t1", "kind": "tick", "virtual_now": "2026-12-25T10:00:00Z", "payload": {}}}])
    e = engine(tmp_path, FakeWorld(), Script())
    task = asyncio.create_task(Relay(e, relay).run())
    for _ in range(1000):
        if len(relay.replies) == 4:
            break
        await asyncio.sleep(0.005)
    task.cancel()
    got = {r["message_id"]: r for r in relay.replies}
    assert got["h"]["output"]["contract"] == "operator" and got["s"]["output"]["accepted"] is True
    kept = (tmp_path / "state" / "relay_traffic.jsonl").read_text()
    assert BRIEF in kept and '"operator_token": "[redacted]"' in kept
    assert got["d"]["output"]["status"] == "handled" and got["x"]["error"]["code"] == "unknown_tool"
    await e.close()


def test_the_offer_and_the_rules_match_their_entries():
    from operator_agent.docs import brief, offer, rules

    registry = Registry(ROOT / "registry")
    assert (ROOT / "OFFER.md").read_text() == offer(registry) and (ROOT / "RULES.md").read_text() == rules(registry)
    assert not any(r.text in brief(registry) for r in registry.rules if not r.in_brief)


def test_the_results_are_what_the_published_files_say():
    """RESULTS.md can be computed again from traces/ and memory/ alone."""
    now = (ROOT / "RESULTS.md").read_text()  # before the report writes it again, so that a stale file is seen
    out = subprocess.run([sys.executable, str(ROOT / "market" / "report.py"), "--published"], capture_output=True, text=True, check=True)
    assert now + "\n" == out.stdout


def test_the_simulated_delivery_builds_two_at_once():
    sys.path.insert(0, str(ROOT / "market"))
    from world import Market, when
    market, plan = Market(Registry(ROOT / "registry"), None), []
    market.plan = lambda at, kind, step: plan.append((at, step))
    order = {"product_id": "delivery-harness", "kind": "new_product", "client_name": "x", "request_text": "x"}
    for person, at in (("ines", "2027-01-21T11:30:00Z"), ("sam", "2027-01-21T16:30:00Z"), ("marcus", "2027-01-22T13:30:00Z"), ("dana", "2027-01-22T15:00:00Z"), ("rory", "2027-01-22T15:00:00Z")):
        market.now = when(at)
        market._delivery_submit_order({**order, "person_id": person})
    building, most = set(), 0
    for _, step in sorted(plan, key=lambda p: (p[0], p[1]["state"] == "building")):
        (building.add if step["state"] == "building" else building.discard)(step["order_id"])
        most = max(most, len(building))
    assert most == 2 and len(plan) == 10
