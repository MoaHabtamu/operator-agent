"""Measure what entered each agent's context:  uv run python market/context_sizes.py [traces/sales-week.jsonl]
The table in CONTEXT.md is this output. One token is about four characters; the last column is what the model counted."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean, median


def main(path: Path) -> None:
    sizes: dict[tuple[str, str], list[dict]] = defaultdict(list)
    tokens: dict[str, list[int]] = defaultdict(list)
    promise = [0, 0]
    for line in path.read_text().splitlines():
        r = json.loads(line)
        if r["step"] == "agent_started":
            for m in r["context"]:
                sizes[r["agent"], m["source"]].append(m)
            seen = {m["source"]: m for m in r["context"]}
            if seen.get("thread", {}).get("cut"):
                promise[0] += 1
                promise[1] += seen["commitments"]["entries"] > 0
        elif r["step"] == "model_call":
            tokens[r["agent"]].append(r["input_tokens"])
    print("| Agent | Source | Budget, chars | Median | Largest | Shortened |\n|---|---|---|---|---|---|")
    for (agent, source), found in sorted(sizes.items()):
        chars = [m["chars"] for m in found]
        print(f"| {agent} | {source} | {found[-1]['limit']:,} | {median(chars):,.0f} | {max(chars):,} | {sum(m['cut'] for m in found)} of {len(found)} |")
    print("\nInput tokens a model call, on average: " + ", ".join(f"{a} {mean(t):,.0f}" for a, t in sorted(tokens.items())) + ".")
    print(f"\nThe thread was shortened in {promise[0]} pieces of work; in {promise[1]} of them an open promise was shown next to it.")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "traces/sales-week.jsonl"))
