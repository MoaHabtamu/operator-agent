# Context and memory

What each agent sees, where it comes from, how big it may be, and what it may write back. The budgets are entries in `registry/agents/*.yaml`; `context.py` builds
the text and writes a manifest of every source, its size and whether it was shortened into the trace (step `agent_started`). The sizes below are measured from the
published run with `uv run python market/context_sizes.py`.

## What enters, by agent

Every agent gets the virtual time, its own instructions, the tools its entry allows and one task. Nothing else is in its context: no other agent's transcript, no
earlier transcript of its own.

| Agent | Source | Form | Budget, characters | Median | Largest | Shortened |
|---|---|---|---|---|---|---|
| **lead**: plans, for everyone | goal | the owner's sentence, measure, deadline | 1,500 | 162 | 162 | 0 of 21 |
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
about 200 characters. The sizes above have not been measured again over four weeks.

Average input of a model call, in tokens: outreach 9,198, research 11,417, pilot 13,359, conversation 13,829, lead 16,658. The pilot agent works late in a long
thread, so it mostly sees only the newest part of it; the check on the customer's yes gets 12,000 characters of the same thread.

The four checks have no tools. The **reader** gets one mail and the time. The **keeper** gets the brief or the owner's change, and the facts as they are. The
**reviewer** gets the facts, the records of that person, the end of the thread and the one message. The **agreement** check gets the product names, the thread and the order.

## What each may write back, and what is kept out

| Agent | Writes | Kept out on purpose |
|---|---|---|
| lead | notes, follow-ups, pipeline record | the threads: it plans from one line per person |
| research | notes, and rules, only in the words one of the owner's people used in an answer (code compares them) | the threads |
| outreach | notes, follow-ups, promises | everyone else's notes; the pipeline; the owner's people |
| conversation | notes, follow-ups, promises, opt-outs | everyone else's notes and threads; the lead's plan |
| pilot | notes, follow-ups, promises | the same |
| all | nobody but the keeper and research can write business facts | the access token; the text of rules that were replaced; anything not in their entry |

One thing is weaker than this table: the pipeline tool of the world returns all records, and a specialist may call it. So the limit to one person holds for what we put
into the context, not for what a specialist can look up.

## Where each shared fact lives

One place each; everything else reads it at the moment of use.

| Fact | The one source |
|---|---|
| Prices, products, limits, claims, rules, tiers, voice | memory, scope `business`. The keeper fills it from the brief and the owner's pages at the start, and an owner's change replaces the entry before any agent runs again. `registry/` only writes the brief |
| What was said to and by a person | the `events` and `actions` tables. The thread is built from them each time. Where a person answers a question at once, the answer is kept in the result of our mail and stands in the thread as theirs |
| Who a person is, their need, budget, limits, opt-out | memory, scope `prospect`, under one id; `aliases` ties addresses and threads to it |
| Promises, follow-ups, due dates | memory, scope `work` |
| What was done, is held, or may have happened | the `actions` table |
| The stage in the pipeline | the world's pipeline tool, read when needed |

A message carries the version of the facts it was written from. If the facts changed since, it is not sent (`Superseded` in `policy.py`, `_stale` in `executor.py`).

## How entries are scoped, replaced and forgotten

- **Scope**: each entry has a run, one of three scopes, a subject and a key, and says where it came from and when: `{"subject": "ada", "key": "decision_maker", "source": "their message evt-492", "virtual_now": ...}`.
- **Replaced**: an entry is never edited. A new value for the same key takes its place and the old one keeps the number of its successor. At the end of week 4, 457 of
  1,424 entries on people and work had been replaced (`memory/week-4/`). The pilot price is entry 5, replaced by 965 on the morning of the owner's change.
- **Forgotten**: `operator-agent forget <person>` erases the notes, both sides' words and the transcripts. What stays is that they opted out, and that something was
  sent, without its text, so it is not sent again. Tested in `tests/test_operator.py` and `tests/test_reviewed_gaps.py`; nobody asked for it in the published run.

## What happens when it gets too long

- **Promises and the owner's facts are never cut.** They may pass their budget.
- **Due items, open actions and the pipeline keep every entry**; long entries lose their ends. Before 26 December the last entries fell off: it happened to the due list twice in
  `traces/rehearsal-7.jsonl` (8 and 11 January). No sales run has been made since.
- **Notes** keep who it is, the owner's approvals, an opt-out, and the newest that fit. **The thread** keeps its newest part.
- **A long piece of work** (over 120,000 characters) gets its oldest tool results shortened. That limit was never reached: the longest was 49,821.

A promise is an entry of its own, so it does not depend on the mail it was made in. In the published run the thread was shortened in 178 pieces of work, and in 83 of them an open
promise stood next to it. `tests/test_context.py` checks that a promise is still shown after both kinds of shortening. The weak point is one step earlier: the agent has to
record the promise. Nothing in code notices one it made and did not record.
