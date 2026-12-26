"""The HTTPS front door: the five tools over MCP streamable HTTP, with every request's signature checked first."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import OrderedDict
from contextlib import asynccontextmanager
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from operator_agent import __version__
from operator_agent.contract import NAMES, TOOLS
from operator_agent.engine import Engine
from operator_agent.signing import verify

log = logging.getLogger("operator_agent.server")
MAX_BODY = 1024 * 1024
VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


async def answer(engine: Engine, message: dict[str, Any]) -> dict[str, Any] | None:
    """One JSON-RPC message. None for a notification, which gets no answer."""
    if "id" not in message:
        return None
    method, params, out = message.get("method"), message.get("params") or {}, {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {**out, "result": {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0], "capabilities": {"tools": {"listChanged": False}},
                                  "serverInfo": {"name": "operator-agent", "version": __version__}}}
    if method == "ping":
        return {**out, "result": {}}
    if method == "tools/list":
        return {**out, "result": {"tools": TOOLS}}
    if method == "tools/call":
        if params.get("name") not in NAMES:
            return {**out, "error": {"code": -32602, "message": f"unknown tool {params.get('name')!r}"}}
        try:
            result = await engine.call(params["name"], params.get("arguments") or {})
        except Exception as exc:
            if not isinstance(exc, ValueError):
                log.exception("%s failed", params["name"])
            return {**out, "result": {"isError": True, "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"[:500]}]}}
        return {**out, "result": {"isError": False, "structuredContent": result, "content": [{"type": "text", "text": json.dumps(result)}]}}
    return {**out, "error": {"code": -32601, "message": "method not found"}}


def create_app(engine: Engine) -> Starlette:
    first: OrderedDict[tuple[str, str], asyncio.Task[dict[str, Any] | None]] = OrderedDict()

    async def mcp(request: Request) -> Response:
        if request.method != "POST":
            return Response(status_code=405, headers={"Allow": "POST"})
        body = await request.body()
        if len(body) > MAX_BODY:
            return JSONResponse({"error": "payload_too_large"}, 413)
        message_id = ""
        if not engine.config.allow_unsigned:
            try:
                message_id = verify(engine.config.signing_secret, request.headers, body)
            except PermissionError as exc:
                return JSONResponse({"error": "unauthorized", "detail": str(exc)}, 401)
        try:
            message = json.loads(body)
        except ValueError:
            message = None
        if not isinstance(message, dict):
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "one JSON-RPC object is expected"}}, 400)
        # A repeat of a signed message gets the first answer, also while the first is still being worked on.
        key = (message_id, hashlib.sha256(body).hexdigest())
        work = first.get(key) if message_id else None
        if work is None:
            work = asyncio.create_task(answer(engine, message))
            if message_id:
                first[key] = work
                while len(first) > 5000:
                    first.popitem(last=False)
        result = await asyncio.shield(work)
        return JSONResponse(result) if result is not None else Response(status_code=202)

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "version": __version__})

    @asynccontextmanager
    async def lifespan(_: Starlette):  # type: ignore[no-untyped-def]
        await engine.recover()
        yield
        await engine.close()

    return Starlette(routes=[Route("/health", health), Route("/mcp", mcp, methods=["GET", "POST", "DELETE"]), Route("/", mcp, methods=["POST"])], lifespan=lifespan)
