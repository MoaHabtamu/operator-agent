# Evals

Twenty-four short stories, each played with the real agents and models against a small world (`world.py`) that has no model in it, answers every tool, fails where the story says so
and keeps its own record. A trial passes only when every check of the story holds in that record; no model judges it.

    uv run python evals/run.py --versions v8 --k 3                # the code as it is now, about eight minutes
    uv run python evals/run.py --versions v1,v2,v3,v4,v5,v6,v7,planted  # older versions, and the interim faults put back
    uv run python evals/run.py --report                           # write RESULTS.md from the result files alone

| File | What it is |
|---|---|
| `cases.py` | the stories, where each comes from, and its checks |
| `trial.py` | one trial in a process of its own: what had happened before is written into the memory, then events are delivered |
| `versions/` | the code and registry of each older version, unchanged |
| `planted.yaml` | for each interim scenario, the one guard that is taken out |
| `one-agent/` | the same instructions, tools and context given to a single agent |
| `results/` | one file per trial: checks, what the world recorded, what the agents said, what the policy stopped, cost |
| `RESULTS.md` | the tables, made from `results/` |

The deterministic tests in `tests/` are separate: no model, no cost, on every change.

The first runs of these cases showed faults in the cases themselves and one in the agent. All were corrected, for every version alike:

- Asking the owner a harmless question counted as asking for a discount, and "I will write once the order has been placed" counted as saying that it was.
- The runner did not wait for the agent's own second try after 20 seconds.
- When a call left out a required field, the small world crashed instead of answering that it is missing, and the agent could not go on.
- The small world did not know the mails from before the story: it showed an empty thread and a wrong stage, and the agent, rightly careful, did not write.
- **In the agent**: the check on the customer's yes saw only the product's id, not its name, and once refused an order the owner had approved. It now gets the names.

What they do not cover: long runs, many people at once, and mail that arrives while other mail is being worked on. The sales run is for that (`market/`).
