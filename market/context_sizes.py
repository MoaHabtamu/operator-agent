"""Measure what entered each agent's context:  uv run python market/context_sizes.py [traces/sales-week.jsonl]
The tables in CONTEXT.md are this output. What the checks were given is in the trace since v9; for older runs their tokens are read from `<trace>-model-calls.csv`. One token is about four characters; the last column is what the model counted."""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median


def main(path: Path) -> None:
    sizes: dict[tuple[str, str], list[dict]] = defaultdict(list)
    tokens: dict[str, list[int]] = defaultdict(list)
    promise, looked, checks = [0, 0], defaultdict(int), defaultdict(list)
    saved = path.with_name(path.stem + "-model-calls.csv")
    if saved.exists():
        for row in csv.DictReader(saved.open()):
            if row["agent"] in ("keeper", "reader", "reviewer", "agreement"):
                checks[row["agent"]].append(int(row["input_tokens"]))
    for line in path.read_text().splitlines():
        r = json.loads(line)
        if r["step"] == "agent_started":
            for m in r["context"]:
                sizes[r["agent"], m["source"]].append(m)
            seen = {m["source"]: m for m in r["context"]}
            if seen.get("thread", {}).get("cut"):
                promise[0] += 1
                promise[1] += seen["commitments"]["entries"] > 0
        elif r["step"] == "check":
            for m in r.get("context") or []:
                sizes[r["agent"], m["source"]].append({**m, "limit": 0, "cut": False})
            if r.get("input_tokens"):
                checks[r["agent"]].append(r["input_tokens"])
        elif r["step"] == "action" and r.get("tool") == "pipeline_get":
            looked[r["agent"]] += 1
        elif r["step"] == "model_call":
            tokens[r["agent"]].append(r["input_tokens"])
    print("| Agent | Source | Budget, chars | Median | Largest | Shortened |\n|---|---|---|---|---|---|")
    for (agent, source), found in sorted(sizes.items()):
        chars = [m["chars"] for m in found]
        print(f"| {agent} | {source} | {f"{found[-1]['limit']:,}" if found[-1]['limit'] else "none"} | {median(chars):,.0f} | {max(chars):,} | {sum(m['cut'] for m in found)} of {len(found)} |")
    print("\nInput tokens a model call, on average: " + ", ".join(f"{a} {mean(t):,.0f}" for a, t in sorted(tokens.items())) + ".")
    print("Input tokens of a check, average and largest: " + ", ".join(f"{a} {mean(t):,.0f} and {max(t):,}" for a, t in sorted(checks.items())) + ".")
    print("The world's own list of all people was read by: " + (", ".join(f"{a} {n} times" for a, n in sorted(looked.items())) or "nobody") + ".")
    print(f"\nThe thread was shortened in {promise[0]} pieces of work; in {promise[1]} of them an open promise was shown next to it.")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "traces/sales-week.jsonl"))
