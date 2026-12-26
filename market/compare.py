"""The same small sales run on two versions of the agent, side by side.  uv run python market/compare.py traces/second-run/v2 traces/second-run/v9 ...
Every figure is counted from the folders' market.json and trace.jsonl. The replies of the customers are written by a model, so no two runs meet the same mails."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import yaml

from report import ROOT, broken_rules, end_state, pressure, written_for
from operator_agent.registry import Registry


def figures(folder: Path) -> dict[str, object]:
    m = json.loads((folder / "market.json").read_text())
    trace = [json.loads(line) for line in (folder / "trace.jsonl").read_text().splitlines()]
    people = {p["id"]: p for t in yaml.safe_load((ROOT / "market" / "prospects.yaml").read_text()) for p in t["people"] if p["id"] in m["people"]}
    did, orders = Counter(e["what"] for e in m["log"]), m["orders"].values()
    much, broken = pressure(m), broken_rules(m, people, Registry(ROOT / "registry"), written_for(trace))
    policy = [s for s in trace if s["step"] == "policy" and s.get("kind") == "message"]
    return {
        "Code (source, registry)": ", ".join(str(v)[:12] for k, v in (m.get("code") or {}).items() if k != "market") or "v2, before runs wrote this down",
        "People with a call": f"{len({e['person'] for e in m['log'] if e['what'] == 'call_booked'})} of {len(people)}",
        "Right end": f"{sum(end_state(w, m, people) in people[w]['right_ends'] for w in people)} of {len(people)}",
        "Orders placed (pilots, changes, reviews)": f"{len(orders)} ({sum(o['product_id'] == 'delivery-harness' and o['kind'] != 'change' for o in orders)}, {sum(o['kind'] == 'change' for o in orders)}, {sum(o['product_id'] == 'spec-review' and o['kind'] != 'change' for o in orders)})",
        "Mails sent / received": f"{did['mail_out']} / {did['mail_in']}",
        "Mails sent back by the reviewer or refused by code": sum(s["verdict"] in ("refuse", "revise") for s in policy),
        "Mails at least the fourth in a row without an answer": len(much["row"]),
        "Mails at least the third on one day without an answer": len(much["day"]),
        "Requests to the owner": did["approval_asked"],
        "Process killed / same call repeated and answered without acting again": f"{did['agent_killed']} / {did['repeat_answered']}",
        "Same mail twice, or second order for the same thing": sum("twice" in p or "second order" in p for p in broken),
        "Broken rules that code can find (opt-out, exclusion, price, follow-ups, approval)": len(broken),
        "After the stop: next event / the same after a restart": f"{m['after_stop'].get('status', 'not tried')} / {m['after_stop'].get('after_a_restart', 'not tried')}",
        "Model cost, USD": f"{sum(s.get('cost_usd') or 0 for s in trace):.2f}",
        "Real time, minutes": f"{m['wall_s'] / 60:.0f}",
    }


if __name__ == "__main__":
    folders = [Path(a) for a in sys.argv[1:]]
    found = [figures(f) for f in folders]
    print("| | " + " | ".join(f.name for f in folders) + " |\n|---" * 1 + "|---" * len(folders) + "|")
    for name in found[0]:
        print(f"| {name} | " + " | ".join(str(f[name]) for f in found) + " |")
