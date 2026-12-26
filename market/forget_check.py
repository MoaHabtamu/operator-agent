"""Forget people in a copy of a finished run, and show what is left:  uv run python market/forget_check.py runs/second leila victor
Prints how many rows of each table name them before and after, what the next agent would see, and whether an order or an opt-out still holds. The run itself is not changed."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path


def main(run_folder: Path, people: list[str]) -> str:
    with tempfile.TemporaryDirectory() as fresh:
        state = Path(fresh) / "state"
        state.mkdir()
        shutil.copy(run_folder / "state" / "operator.db", state / "operator.db")
        os.environ["OPERATOR_STATE_DIR"] = str(state)
        from operator_agent.config import Config
        from operator_agent.engine import Engine
        from operator_agent.people import left_alone
        engine = Engine(Config.from_env())
        store, row = engine.store, engine.store.one("SELECT * FROM runs")
        run_id, run = row["run_id"], engine._run(row["run_id"])
        agent, out = engine.registry.agents["conversation"], ["# Forgetting, tried on a copy of the finished run", "", "Written by `market/forget_check.py`. The run's own files are not changed.", ""]
        for person in people:
            who = store.known(run_id, person)
            entry = next(m["value"] for m in store.memory(run_id, "prospect", who) if m["key"] == "directory")
            words = [entry["name"], entry["name"].split()[0], entry["email"]]
            bought = [json.loads(r["args"]) for r in store.rows("SELECT args FROM actions WHERE run_id=? AND subject=? AND kind='pilot_order' AND status='done'", run_id, who)]
            before, notes = store.naming(run_id, words), len(store.memory(run_id, "prospect", who))
            seen = len(engine.executor.context.build(agent, run, who)[0])
            erased = store.forget(run_id, who)
            after, text = store.naming(run_id, words), engine.executor.context.build(agent, run, who)[0]
            left = [dict(r) for r in store.rows("SELECT kind,status,args,reason FROM actions WHERE run_id=? AND subject=? AND args LIKE ?", run_id, who, f"%{words[1]}%")]
            out += [f"## {entry['name']}", "", f"`forget {person}` erased {erased} entries; {notes} notes stood before, {len(store.memory(run_id, 'prospect', who))} after.", "", "| Table | Rows that name them before | After |", "|---|---|---|",
                    *(f"| {t} | {before[t]} | {after[t]} |" for t in before), ""]
            out += [f"- The rows left in `actions` are work that is still open: {'; '.join(f'{r['kind']} ({r['status']})' for r in left)}." if left else "- No action keeps their words.",
                    f"- What the conversation agent would see of them now, after the owner's facts: {seen} characters in all before, {len(text)} after.", "", "```", text[text.index("## SUBJECT MEMORY"):][:900], "```", ""]
            for args in bought:
                same = engine.executor.policy._order_exists(run_id, who, args)
                other = next(p for p in engine.registry.products if p != args.get("product_id"))
                out.append(f"- The order of `{args.get('product_id')}` ({args.get('kind')}) again: {f'refused, already {same}' if same else 'would be possible'}. Another product (`{other}`): "
                           f"{'refused' if engine.executor.policy._order_exists(run_id, who, {'product_id': other, 'kind': 'new_product', 'request_text': 'x'}) and other not in [b.get('product_id') for b in bought] else 'possible' if other not in [b.get('product_id') for b in bought] else 'ordered too'}.")
            out += [f"- A mail to them: {'refused, they asked to be left alone' if left_alone(store, run_id, who, {'to': entry['email'], 'body': 'x'}, 'message') else 'possible; they had not opted out'}.", ""]
        return "\n".join(out)


if __name__ == "__main__":
    print(main(Path(sys.argv[1]), sys.argv[2:]))
