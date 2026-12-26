"""The notes that agents saved about people in four sales runs, passed through the check of now:  uv run python evals/notes.py   writes evals/NOTES.md (seconds, no model).
A note called `stage` or `call_time` is a second place for what the pipeline and the calendar say. Code refuses such names (`people.py`, `kept_elsewhere`)."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from operator_agent.people import kept_elsewhere  # noqa: E402

RUNS = {"published run, v2": ROOT / "memory/week-4/prospect.json", "ten people, v2": ROOT / "traces/second-run/v2/memory/week-4/prospect.json", "ten people, v9-first": ROOT / "traces/second-run/v9-first/memory/week-4/prospect.json",
        "four people, the final code": ROOT / "traces/short-run/memory/prospect.json"}


def main() -> None:
    lines = ["# Saved notes against the check of now", "", "Written by `evals/notes.py` from the memory of the last week of each run. A name is refused when it says what the pipeline, the calendar, the orders or the owner's prices already say.", "",
             "| Run | Notes on people, replaced ones too | Refused now | Their names |", "|---|---|---|---|"]
    for run, file in RUNS.items():
        notes = json.loads(file.read_text())
        bad = Counter(n["key"] for n in notes if kept_elsewhere(n["key"]))
        lines.append(f"| {run} | {len(notes)} | {sum(bad.values())} | {', '.join(f'`{k}` {n}' for k, n in bad.most_common())} |")
    (ROOT / "evals/NOTES.md").write_text("\n".join(lines) + "\n\nIt goes by the name only. A note under another name, or a stage told in the text of a note, passes. It shows what is refused from now on; it does not change what those runs had.\n")
    print("\n".join(lines[4:]))


if __name__ == "__main__":
    main()
