# Architecture

## The parts

A world (Sim Hours, or my own in `market/`) calls five tools: `describe`, `start_session`, `deliver`, `status`, `stop` (`engine.py`). Each event is saved first, then worked on, one at a time for each run.

| Agent | Woken by | Tools | Reaches customers |
|---|---|---|---|
| **research** | the start | read, ask the owner's people, records | no |
| **lead** | the start, ticks, an owner's change | read, records, public posts, `delegate` | no |
| **outreach** | the lead | read, mail, records, ask for approval | yes |
| **conversation** | a mail, news about a call, the owner's answer to its request | the same, plus bookings, questions to the owner's people, tools nobody has sorted, `hand_over` | yes |
| **pilot** | news about a delivery, a hand-over, the owner's answer to its request | read, mail, orders, records, ask for approval, tools nobody has sorted | yes |

Four **checks** use a model but have no tools: the *keeper* turns the owner's words into entries, the *reader* reads each mail before any agent does, the *reviewer* reads each message before it leaves, the *agreement* check looks for the customer's own written yes before an order.

**How work moves.** Event → code (opt-outs, duplicates, what still waits) → the agent its entry names → each action of an agent through `policy.py` (what the program writes by itself, an entry in an opt-out register, asks only for the owner's word on records) → written down → sent → its result written down. The lead hands work out as one task for one person; up to four run side by side. A specialist's context holds that person only; what it could still look up is in `CONTEXT.md`.

**One loop runs every agent** (`executor.py`), without a framework: writing down before sending, one key for each action and going on after a crash had to be mine to be tested.

**Worlds differ.** Tools are sorted into kinds by name and fields (`registry/tools.yaml`); what cannot be sorted waits for the owner. `adapter.py` translates the Sim Hours market. Orders go to the order tool the world offers. No code reads the `delivery_channel` of a product: my Week 2 harness is not connected.

## One agent or several

Every eval case ran three times with five agents and with all roles in one (`evals/one-agent/`, code v5; tables in `evals/RESULTS.md`).

| | Five agents | One agent |
|---|---|---|
| Trials passed | 70 of 84 | 69 of 84 |
| 27 cases with one piece of work: cost, time, model calls | $0.178, 38 s, 8.5 | $0.162, 34 s, 7.5 |
| Seven people on one morning | $1.00, 78 s, 44 | **$0.52**, 104 s, 16 |

**The split did not buy better results.** Then I merged one agent at a time and played the cases in which it acts:

| Choice | Reason | Measured effect | Keep it? |
|---|---|---|---|
| Lead apart from specialists | many people at once; it plans from one line per person | 78 s instead of 104 s, for twice the money | only where many people are due at once |
| Research apart | it may write business facts; an agent that reads customers' mail may not | 3/3 both ways; $0.320, merged into the lead $0.295 | yes, for the separate right to write |
| Pilot apart from conversation | only one agent can order | 12/12 both ways; $0.201, merged $0.195 | **the evidence speaks against it**: the approval rule and the agreement check hold without it |
| Outreach apart from conversation | shorter context | 9/9 both ways; 6,044 input tokens a model call, merged 7,007; $0.481, merged $0.488 | could be merged: shorter, but no better |
| Reviewer apart from the writer | a writer defends its own text | nine cases: 26/27 with it, 24/27 without; $0.238 against $0.148. Without it a late mail with the wrong day went out three times out of three | yes, for that fault; it is the dearest check, and it was wrong at least twice in the published run |

The cases are small. One agent over four weeks was not measured.

## How a run persists and resumes

Everything is in one SQLite file: events, actions, transcripts, memory, model calls. A transcript is saved after each model answer and each result. An action is saved as "started" before it is sent, with a key made from its place in the work. After a crash the event goes on from its saved step; a started action is sent again only if the service honours the key, otherwise it is looked up in the records or marked *unconfirmed*. The published run was killed three times, once between an order and its answer: 0 repeated actions (`RESULTS.md`). A stop is saved before anything else, so a restart stays stopped until the owner runs `resume`.

## Policy tiers

`act`, `act_tell` (do it and tell the owner), `wait`, `never`: defaults in `registry/owner.yaml`, altered by the brief or a change. Discounts and orders never go below `wait`, with one exception: what a client's owner settled in writing in an earlier run (`registry/clients.yaml`). What can never happen is checked before what may be approved. Every line is in `AUTONOMY.md`.

## How something new enters

| New | What is added | Shown by |
|---|---|---|
| **Product** | one file in `registry/products/` | *Spec review* has no line of code in the agent (the simulated owner has one, to answer its approvals). It was sold, ordered and accepted in the published run (`RESULTS.md`, ord-4) |
| **Rule of the owner** | one entry in `registry/rules.yaml`, or the owner's words in a run | the price change on day 15 of the published run |
| **Agent** | one file in `registry/agents/`: role, model, tools, context with budgets, memory rights, triggers | `evals/one-agent/` is only such files, for v5 |
| **Client's standing word** | one entry in `registry/clients.yaml` | Verified Delivery |

`operator-agent check` refuses an entry that does not fit its schema, a second lead, or an unknown kind of tool.
