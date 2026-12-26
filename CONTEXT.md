# Context and memory

What each agent sees, where it comes from, how big it may be, and what it may write back. The budgets are entries in `registry/agents/*.yaml`; `context.py` builds
the text and writes a manifest of every source, its size and whether it was shortened into the trace (step `agent_started`). The sizes below are measured from the
published run with `uv run python market/context_sizes.py`.

## What enters, by agent

Every agent gets the virtual time, its own instructions, the tools its entry allows and one task. Nothing else is in its context: no other agent's transcript, no
earlier transcript of its own.

| Agent | Source | Form | Budget, characters | Median | Largest | Shortened |
|---|---|---|---|---|---|---|
| **lead**: plans, for everyone | goal | the owner's sentence, measure, deadline; now also a line counted by code, how many people booked and ordered | 1,500 | 162 | 162 | 0 of 21 |
| | facts: products, prices, discounts, rules, limits | one line per entry with its id | 9,000 | 6,008 | 6,008 | 0 of 21 |
| | pipeline | one line per person, notes cut at 260 | 24,000 | 11,185 | 11,305 | 0 of 21 |
| | due | follow-ups, promises and dates people named that are due | 3,000 | 815 | 1,905 | 0 of 21 |
| | commitments; open actions | open promises; what is held, waiting or unconfirmed | 4,000; 3,000 | 720; 0 | 2,471; 1,386 | 0 of 21 |
| **research**: at the start | goal; brief | as given | 1,500; 12,000 | 162; 5,125 | 162; 5,125 | 0 of 2 |
| | facts; notes on one person | lines with ids; notes with source and time | 9,000; 4,000 | 7,666; 1,720 | 8,196; 3,441 | 0 of 2 |
| **outreach**: one person | facts without goal, tiers, contact and people | lines with ids | 8,000 | 7,384 | 7,537 | 0 of 50 |
| | notes; thread; commitments | that person only | 5,000; 6,000; 2,000 | 360; 0; 0 | 5,013; 6,026; 120 | 2; 4; 0 of 50 |
| **conversation**: one person | facts, all sections | lines with ids | 9,000 | 8,043 | 8,196 | 0 of 266 |
| | notes; thread | that person only | 5,000; 9,000 | 3,296; 6,190 | 5,013; 9,026 | 90; 93 of 266 |
| | commitments; open actions | that person only | 2,500; 2,000 | 0; 0 | 899; 844 | 0 of 266 |
| **pilot**: one person | facts, all sections | lines with ids | 9,000 | 8,196 | 8,196 | 0 of 99 |
| | notes; thread | that person only | 5,000; 7,000 | 5,013; 7,026 | 5,013; 7,026 | 74; 81 of 99 |
| | commitments; open actions | that person only | 2,500; 3,000 | 0; 0 | 900; 490 | 0 of 99 |

**Since that run (v6)** the lead's facts also hold the section *claims*: without it the lead could not name the evidence file a public post needs, and never posted (Sim Hours practice run 3). The start is three
events instead of one: the brief and the owner's own pages are read first, then the mail that is waiting is answered, then research and the first plan. **Since the graded run (v7)** every agent and the
reviewer also see one more line when the owner has named a day such as "Day 15": which day today is, the date of each day named, and whether it has come. It is worked out in code (`context.py`, `day_count`) and takes
about 200 characters. On v9, over four weeks with ten people, the facts came closest to their budget (8,719 of 9,000 for conversation and pilot), the thread was shortened in 32 of 88 pieces of work of the conversation agent and in 20 of 34 of the pilot agent, and no promise and no open action was cut (`traces/second-run/v9-first/CONTEXT-SIZES.md`).

Average input of a model call, in tokens: outreach 9,198, research 11,417, pilot 13,359, conversation 13,829, lead 16,658. The pilot agent works late in a long
thread, so it mostly sees only the newest part of it; the check on the customer's yes gets 12,000 characters of the same thread.

The four checks have no tools, and neither have the two short questions beside them (`CLAIMS.md`, gap 92). The **reader** gets one mail and the time. The **keeper** gets the brief or the owner's change, and the facts as they are. The
**reviewer** gets the facts, the records of that person, the end of the thread and the one message. The **agreement** check gets the product names, the thread and the order.

| Check | What is limited | Input tokens in the published run: average, largest |
|---|---|---|
| reader | one mail, its first 8,000 characters | 711; 932 |
| keeper | the brief or one change, and the facts | 3,218; 3,889 |
| reviewer | the last six messages, at most 6,000 characters; the newest 25 records of ours and 20 of the services; **the facts, the owner's approvals for that person and what was read about them have no limit** (`CLAIMS.md`, gap 80) | 6,885; 14,717 |
| agreement | the last 12,000 characters of the thread | 3,922; 5,368 |

The figures are counted from `traces/sales-week-model-calls.csv` by the same script. The trace of the published run did not name what a check was given; since v9 each `check` step has the size of every part, as it stood under its heading: for the reviewer, what is noted below the thread is counted with it.

## What each may write back, and what is kept out

| Agent | Writes | Kept out on purpose |
|---|---|---|
| lead | notes, follow-ups, pipeline record | the threads: it plans from one line per person. It is not barred from opening one with the mail tool, and does (below) |
| research | notes, and rules, close to the words of one answer of the owner's people (code wants all numbers and at least two words in five from that answer) | the threads |
| outreach | notes, follow-ups, promises | everyone else's notes; the pipeline; the owner's people |
| conversation | notes, follow-ups, promises, opt-outs | everyone else's notes and threads; the lead's plan |
| pilot | notes, follow-ups, promises | the same |
| all | nobody but the keeper and research can write business facts | the access token; the text of rules that were replaced; anything not in their entry |

This table is about the context an agent starts with. What it looks up itself was weaker than that in the published run in three ways, of which the third still stands: the market's tool `view` gives every agent the whole brief of the first day, with the owner's people and prices that may have changed (`CLAIMS.md`, gap 93). The world's pipeline and its list of prospects name everybody, and the specialists read them 189 times (pipeline: conversation 92, outreach 44, pilot 41; list: outreach 12). And the lead opened one
customer's mail thread (3409), so it did read a stranger's words; in a later run of the same version it did so 20 times. The text comes marked as untrusted, and the lead cannot write to anybody. For the first, since v9 code
cuts what a specialist gets of such a list down to its person and others at the same company, and says how many entries were left out (`people.py`, `only_theirs`; a test in `evals/FIXES.md`). What still gets through is in `CLAIMS.md`, gap 22.
The budgets hold for the context at the start of a piece of work. What a tool answers comes on top, each answer cut at a fixed length, and the oldest are shortened when the whole passes 120,000 characters.

## Where each shared fact lives

One place each for the value that holds now; everything else reads it at the moment of use. The exceptions are gaps 29, 60 and 93 in `CLAIMS.md`.

| Fact | The one source |
|---|---|
| Prices, products, limits, claims, rules, tiers, voice | memory, scope `business`. A tier is read in one place (`policy.py`, `tier`), which also applies what never goes below "waits" and the standing word of a client in `registry/clients.yaml`. The keeper fills it from the brief and the owner's pages at the start, and an owner's change replaces the entry before any agent runs again (but a piece of work that a crash broke off goes on with the facts it had: `CLAIMS.md`, gap 86). `registry/` writes the brief, and where the brief of a run says nothing about a tier or a contact limit, the default in `registry/owner.yaml` holds; what is in memory wins over it. Both are read by that one function each |
| Which product an id in an order means | the entries above; in a world with its own product ids, also that world's list of ids and names, kept from the start of the session. Terms and prices come from the entries only (`context.py`, `product_names`) |
| The goal | the entry `goal` in memory; before there is one, the start of the session. The deadline comes from the start of the session |
| The owner's limit on company size, in the Sim Hours market | the last limit an agent put into that world's CRM (the `actions` table); the rule itself is an entry like any other |
| What was said to and by a person | the `events` and `actions` tables. The thread is built from them each time. Where a person answers a question at once, the answer is kept in the result of our mail and stands in the thread as theirs |
| Who a person is, their need, budget, limits, opt-out | memory, scope `prospect`, under one id; `aliases` ties addresses and threads to it |
| Promises, follow-ups, due dates | memory, scope `work` |
| What was done, is held, or may have happened | the `actions` table |
| The stage, the call and the orders of a person | the world's own record, by way of what we wrote there and what the services reported: `on_record` in `people.py` puts it into the lead's list and each specialist's notes from the tables `actions` and `events`, and nobody writes it down again. **In the published run this was not so**: agents and the reader also kept notes called `stage`, `call_time` or `price_told`; 19 of 36 people had a `stage` note in week 4, and at least 8 of those said something else than the pipeline (`CLAIMS.md`, gap 60). Since v9 code refuses a note under such a name, and what a customer says about it is filed as "said about ..." |

A message carries the version of the facts it was written from. If the facts changed since, it is not sent (`Superseded` in `policy.py`, `_stale` in `executor.py`).

## How entries are scoped, replaced and forgotten

- **Scope**: each entry has a run, one of three scopes, a subject and a key, and says where it came from and when: `{"subject": "ada", "key": "decision_maker", "source": "their message evt-492", "virtual_now": ...}`.
- **Replaced**: an entry is never edited. A new value for the same key takes its place and the old one keeps the number of its successor. At the end of week 4, 457 of
  1,424 entries on people and work had been replaced (`memory/week-4/`). The pilot price is entry 5, replaced by 965 on the morning of the owner's change.
- **Forgotten**: `operator-agent forget <person>` erases the notes, both sides' words and the transcripts, with those of the lead and of research, and takes the person's name and addresses out of what is kept about others, such as a colleague's mails. What stays in the database is that they opted out,
  the addresses by which that is honoured, that something was sent, without its text, and which product an order was for, so that nothing is sent or ordered twice. The owner's own words about a person (a change, a rule) stay too. The trace files, the exported memory (`memory/week-*`) and the notices to the owner are copies: there the words stay until the owner deletes the file. Work on that person that is still open keeps its words until it is done. Tested in `tests/test_operator.py` and `tests/test_reviewed_gaps.py`; nobody asked for it in the published run. It covers every run in the database.

## What happens when it gets too long

- **Promises and the owner's facts are never cut.** They may pass their budget.
- **Due items, open actions and the pipeline keep every entry**; long entries lose their ends. Before 26 December the last entries fell off: it happened to the due list twice in
  `traces/rehearsal-7.jsonl` (8 and 11 January; seven people, four weeks, on v4, made after the published run).
- **Notes** keep who it is, the owner's approvals, an opt-out, and the newest that fit. **The thread** keeps its newest part.
- **A long piece of work** (over 120,000 characters) gets its oldest tool results shortened. The published run has no case of it.

A promise is an entry of its own, so it does not depend on the mail it was made in. In the published run the thread was shortened in 178 pieces of work, and in 83 of them an open
promise stood next to it. `tests/test_context.py` checks that a promise is still shown after both kinds of shortening. The weak point is one step earlier: the agent has to
record the promise. Nothing in code notices one it made and did not record.
