# Architecture

## The parts

A world (Sim Hours, or my own in `market/`) calls five tools: `describe`, `start_session`, `deliver`, `status`, `stop` (`engine.py`). Each event is saved first, then worked on, one at a time for each run.

| Agent | Woken by | Tools it may use | Can reach a customer |
|---|---|---|---|
| **research** | the start | read, ask the owner's people, records | no |
| **lead** | the plan after the start, ticks, an owner's change | read, records, public posts, `delegate` | no |
| **outreach** | the lead | read, mail, records, ask for approval | yes |
| **conversation** | a mail, news about a call | the same, plus bookings and `hand_over` | yes |
| **pilot** | news about a delivery, a hand-over | read, mail, orders, records, ask for approval | yes |

Four **checks** use a model but have no tools: the *keeper* turns the owner's words into entries, the *reader* reads each mail before any agent does, the *reviewer* reads each message before
it leaves, and the *agreement* check looks for the customer's own written yes before an order.

**How work moves.** Event → code (opt-outs, duplicates, what still waits) → the agent its entry names → each action through `policy.py` → written down → sent → its result written down. The lead hands
work out as one task for one person, and up to four run side by side. A specialist sees that one person only (`CONTEXT.md`).

**One loop runs every agent** (`executor.py`). There is no agent framework: the parts that matter here (write down before sending, one key for each action, go on after a crash) had to be mine to be
tested, and the loop is one file.

**Worlds differ.** Tools are sorted into kinds by name and fields (`registry/tools.yaml`), so the policy speaks of "a message" or "an order" and not of one service. `adapter.py` translates the Sim Hours market,
where mail goes through channels, money is in cents and people answer only when asked in person.

**Orders** go to the order tool the world offers. The `delivery_channel` in a product's entry says which contract that is, but no code reads it: my Week 2 harness has not been connected, and every delivery so far was simulated.

## One agent or several

I ran the first 18 eval cases, three times each, with the five agents and with all roles, tools and context in one agent (`evals/one-agent/`; figures from `evals/RESULTS.md`, code v5).

| Three trials of each case | Five agents | One agent |
|---|---|---|
| Trials passed | 54 of 54 | 54 of 54 |
| 17 cases about one person: cost, time, model calls | $0.150, 34 s, 7.9 | $0.130, 30 s, 7.0 |
| Seven people on one morning: cost, time, model calls | $1.00, 78 s, 44 | **$0.52**, 104 s, 16 |

**The split did not buy better results.** On small cases one agent is as good and about 13% cheaper; on a busy morning it costs half and takes a third longer. What each choice rests on:

| Choice | Reason | Measured effect | Would I keep it |
|---|---|---|---|
| Lead apart from specialists | many people at once; the planner holds no text a stranger wrote | 78 s instead of 104 s, for twice the money | yes: Sim Hours gives an event two minutes |
| Research apart | it may write business facts; an agent that reads customers' mail may not | no difference in passes | yes, for the separate right to write |
| Pilot apart from conversation | only one agent can order at all | no difference in passes; one more hand-over, about 7% more calls | **the evidence speaks against it.** The approval rule and the agreement check hold the line without it |
| Outreach apart from conversation | shorter context: no owner's tiers or people | no difference in passes | could be merged |
| Checks apart from the writer | a reviewer that wrote the text defends it | with a guard removed, its case fails: 18 of 18 planted trials failed | yes |

The cases are small. In the four-week run the pilot agent's thread was shortened in 81 of 99 pieces of work, and there a single context would be larger still; I have not measured one agent over four weeks.

## How a run persists and resumes

Everything is in one SQLite file: events, actions, transcripts, memory, model calls. A transcript is saved after each model answer and each result. An action is saved as "started" before it is sent, with a key made
from its place in the work. After a crash the same event goes on from its saved step; an action that was "started" is sent again only if the service honours the key, otherwise it is marked *unconfirmed* and looked
up in the records. The published run was killed three times, once between an order and its answer: 0 repeated actions (`RESULTS.md`, `traces/`). A lock keeps a second process off the same state. A stop is saved before
anything else, so a restart stays stopped until the owner runs `resume`.

## Policy tiers

`act`, `act_tell` (do it and tell the owner), `wait`, `never`. The defaults are in `registry/owner.yaml`, the brief or a change can alter them, and discounts and orders never go below `wait`. One exception:
`registry/clients.yaml` holds what a client's owner has settled in writing in an earlier run, with the source. What can never happen is checked before what may be approved. `AUTONOMY.md` lists every line.

## How something new enters

| New | What is added | Shown by |
|---|---|---|
| **Product** | one file in `registry/products/` | *Spec review* has no line of code. In week 4 it was sold and ordered (`RESULTS.md`, order ord-4 for Leila) |
| **Rule of the owner** | one entry in `registry/rules.yaml`, or simply the owner's words in a run | the price change on day 15 of the published run |
| **Agent** | one file in `registry/agents/`: role, model, tools, context with budgets, memory rights, triggers | the one-agent version in `evals/one-agent/` is only such a file |
| **Client's standing word** | one entry in `registry/clients.yaml` | Verified Delivery |

`operator-agent check` refuses an entry that does not fit its schema, a second lead, or an unknown kind of tool.
