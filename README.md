# Operator agent

A small team of agents that sells the products its owner registers, over weeks, under the owner's rules. It speaks Sim Hours' Operator contract v1.

| Read | For |
|---|---|
| `CLAIMS.md` | what is claimed, the file behind each claim, the known gaps. **Start here** |
| `OFFER.md`, `RULES.md` | what is sold and by which rules; generated from `registry/` |
| `ARCHITECTURE.md`, `CONTEXT.md`, `AUTONOMY.md` | the parts, what each agent sees, what it may do alone |
| `RESULTS.md` | one simulated four-week run, with its faults, on an older version of the code |
| `traces/short-run/README.md` | four people on the code as published: a hand-over and a falling price |
| `traces/second-run/README.md` | ten of those people, played by the old code and by the new |
| `evals/README.md`, `evals/RESULTS.md`, `FAILURES.md` | 28 small cases with real models, run on every version, and what went wrong |

The prices in `registry/products/` are placeholders. All customers, owners and deliveries are simulated.

## Start

    uv sync
    uv run operator-agent check                 # every registry entry against its schema
    uv run pytest                               # no network, no cost
    claude auth status                          # the models run on this sign-in
    export OPERATOR_RELAY_KEY_FILE=~/.config/operator-agent/relay.key
    uv run operator-agent relay                 # connect out to Sim Hours; no public address needed
    uv run python tests/live_smoke.py <folder>  # a short session with real models
    uv run python tests/live_wordings.py 3      # many wordings read by the real checks, three times each: evals/wordings.txt
    uv run python evals/run.py --versions v9 --k 3   # the eval cases on the code in src/, real models
    uv run python evals/run.py --report         # overwrites evals/RESULTS.md, from evals/results/

### The sales week

    uv run python market/run.py --out runs/week-a --budget 120   # four weeks, 31 simulated teams
    uv run python market/run.py --out runs/try --only diego,ines --weeks 1 --budget 20 --script market/rehearsal_script.yaml
    uv run python market/report.py runs/week-a --publish         # RESULTS.md, memory/ and traces/ from that run
    uv run python market/report.py --published                   # overwrites RESULTS.md, computed from memory/ and traces/

`market/` holds the prospects, the dated script of the owner and the services, the world (an MCP server with its own record of
what happened) and the driver. The agent runs as a separate process and is really killed (SIGKILL) where the script says so.
With a gateway model, the driver does not start when the key cannot pay for the budget.

`operator-agent serve` is the signed HTTPS door instead of the relay. `.env.example` lists every setting.

## How it works

| Part | Where |
|---|---|
| The five contract tools, one ordered event queue per run, recovery | `engine.py` |
| One loop for every agent; actions written down before they are sent | `executor.py` |
| What may happen: opt-outs, prices, follow-up limits, approvals | `policy.py` |
| Checks with a model and no tools: fact keeper, mail reader, message reviewer | `checks.py` |
| What each agent sees, with measured sizes | `context.py` |
| Memory, events, transcripts and actions in one SQLite file | `store.py` |
| Who a message is about, across ids, addresses and threads | `people.py` |
| The Sim Hours market put into the words the agents know: mail through channels, cents, slots, people who answer when asked | `adapter.py` |
| Owner, products, rules, agents, tool sorting, and what a client has settled before, as entries | `registry/` |

Events go straight to the agent that handles them (`triggers` in its entry). At the start the brief and the owner's pages are read; research and the first plan come after the mail that is waiting. The lead plans
then, on ticks and after an owner change, and hands work to the specialists. A lock keeps a second process off the same state. State, traces and the redacted relay log are in `state/`, which holds an
access token and is not committed.

One run may spend 150 USD at list prices (`OPERATOR_BUDGET_USD`); at the limit, events are deferred and tried again. `uv run operator-agent notices` shows what
the agents did alone and the owner wants to know, such as booked calls.

After `stop`, nothing is written until the owner runs `operator-agent resume` and restarts the agent.

## Framework, models and reuse

No agent framework: the loop is in `executor.py`. Every agent and check uses Claude Opus 5.5 through the local `claude` command, signed in with
a Claude subscription (`claude_cli.py`). It is used as a plain model: no tools, no project files, no settings. Costs in the reports are list
prices; the subscription is not billed for them. A model name without `claude-code/` in `registry/` goes to an OpenAI-compatible gateway
instead and needs `OPERATOR_MODEL_KEY_FILE`. The writer and the reviewer are the same model, with different instructions and effort. `signing.py`, `relay.py` and the reading of world answers in `world.py` are
adapted from my Week 2 delivery harness.
