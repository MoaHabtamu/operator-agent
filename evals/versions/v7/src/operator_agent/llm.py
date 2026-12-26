"""One way to call a model: OpenAI-style chat completions, with the cost of every call written down and a limit per run."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx


class ModelError(RuntimeError):
    """`down`: the model could not be reached, which says nothing about the work. Otherwise its answer could not be used."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.down = bool(re.search(r"no answer|command (?:failed|ended|is not signed)|HTTP (?:408|409|429|5\d\d)", message))


class BudgetSpent(ModelError):
    pass


@dataclass
class Reply:
    text: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)  # {id, name, args}; args is None if they were not JSON
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class Model:
    def __init__(self, base_url: str, key: str, timeout_s: float = 90.0) -> None:
        self.base_url, self.key, self.timeout_s = base_url, key, timeout_s
        self._http = httpx.AsyncClient()

    @property
    def ready(self) -> bool:
        return bool(self.key)

    async def close(self) -> None:
        await self._http.aclose()

    async def chat(self, who: str, model: str, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None,
                   max_tokens: int = 4000, as_json: bool = False) -> Reply:
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens, "usage": {"include": True}}
        if tools:
            body["tools"] = tools
        if as_json:
            body["response_format"] = {"type": "json_object"}
        problem = ""
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(1.5 * attempt)
            try:
                async with asyncio.timeout(self.timeout_s):
                    resp = await self._http.post(f"{self.base_url}/chat/completions", json=body, timeout=self.timeout_s,
                                                 headers={"Authorization": f"Bearer {self.key}"})
            except (httpx.TransportError, TimeoutError) as exc:
                problem = f"no answer from the model ({type(exc).__name__})"
                continue
            if resp.status_code in (408, 409, 429) or resp.status_code >= 500:
                problem = f"HTTP {resp.status_code}: {resp.text[:200]}"
                continue
            if resp.status_code >= 400:
                raise ModelError(f"HTTP {resp.status_code} from the model gateway: {resp.text[:300]}")
            try:
                data = resp.json()
                message = data["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                problem = f"unreadable answer: {resp.text[:200]}"
                continue
            usage = data.get("usage") or {}
            calls = []
            for call in message.get("tool_calls") or []:
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except ValueError:
                    args = None
                calls.append({"id": call["id"], "name": call["function"]["name"], "args": args if isinstance(args, dict) else None})
            return Reply(message.get("content") or "", calls, data.get("model") or model, int(usage.get("prompt_tokens") or 0),
                         int(usage.get("completion_tokens") or 0), float(usage.get("cost") or 0.0))
        raise ModelError(problem)


def read_json(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer, which may be wrapped in a code fence."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        value = json.loads(match.group(0)) if match else None
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise ModelError("the model did not answer with a JSON object")
    return value
