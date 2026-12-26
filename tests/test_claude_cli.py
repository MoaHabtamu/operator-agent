"""The door to the local claude command, tested with a small program in its place."""

from __future__ import annotations

import json

from operator_agent.claude_cli import ClaudeCli

FAKE = '''#!/usr/bin/env python3
import json, os, sys
log = open(%r, "a")
if sys.argv[1:3] == ["auth", "status"]:
    print(json.dumps({"loggedIn": True, "email": "me@private.example"})); sys.exit()
log.write(json.dumps({"start": sys.argv[1:], "env": sorted(os.environ)}) + "\\n"); log.flush()
answers = json.load(open(%r))
for n, line in enumerate(sys.stdin):
    text = json.loads(line)["message"]["content"]
    log.write(json.dumps({"got": text}) + "\\n"); log.flush()
    print(json.dumps({"type": "result", "is_error": False, "result": answers[min(n, len(answers) - 1)], "total_cost_usd": 0.01 * (n + 1), "usage": {"input_tokens": 5, "output_tokens": 2}}), flush=True)
'''
TOOLS = [{"type": "function", "function": {"name": "mail_send", "description": "send", "parameters": {"type": "object"}}}]


def fake(tmp_path, answers):
    (tmp_path / "answers.json").write_text(json.dumps(answers))
    path = tmp_path / "claude"
    path.write_text(FAKE % (str(tmp_path / "log"), str(tmp_path / "answers.json")))
    path.chmod(0o755)
    cli = ClaudeCli()
    cli.command = str(path)
    return cli, lambda: [json.loads(line) for line in (tmp_path / "log").read_text().splitlines()]


def call(reply):
    return {"role": "assistant", "content": reply.text, "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in reply.calls]}


async def test_tools_go_through_json_and_the_same_process_goes_on(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-be-used")
    cli, log = fake(tmp_path, ['{"calls": [{"name": "mail_send", "args": {"to": "mei"}}], "text": ""}', '{"calls": [], "text": "Done for me@private.example"}'])
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "TASK"}]
    first = await cli.chat("a", "claude-code/claude-opus-5-5@low", messages, tools=TOOLS)
    assert [(c["name"], c["args"]) for c in first.calls] == [("mail_send", {"to": "mei"})]
    messages += [call(first), {"role": "tool", "tool_call_id": first.calls[0]["id"], "content": "sent"}]
    second = await cli.chat("a", "claude-code/claude-opus-5-5@low", messages, tools=TOOLS)
    assert second.text == "Done for (removed)" and not second.calls and round(second.cost_usd, 4) == 0.01
    steps = log()
    assert sum("start" in s for s in steps) == 1 and [s["got"] for s in steps if "got" in s] == ["TASK", "RESULT of mail_send:\nsent"]
    assert "ANTHROPIC_API_KEY" not in steps[0]["env"] and steps[0]["start"][steps[0]["start"].index("--tools") + 1] == ""
    await cli.close()


async def test_after_a_restart_the_whole_transcript_is_sent(tmp_path):
    cli, log = fake(tmp_path, ['{"calls": [], "text": "ok"}'])
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "TASK"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "x", "type": "function", "function": {"name": "mail_send", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "x", "content": "sent"}]
    assert (await cli.chat("a", "claude-code/claude-opus-5-5", messages, tools=TOOLS)).text == "ok"
    got = log()[-1]["got"]
    assert "TASK" in got and "YOU ANSWERED EARLIER" in got and got.endswith("RESULT of mail_send:\nsent")
    await cli.close()
