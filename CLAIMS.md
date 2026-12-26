# Claims, gaps, and a note to the owner

Every claim names the file that shows it. A line number is a line of `traces/sales-week.jsonl` unless another file is named. "Published run" is the simulated four-week run in `RESULTS.md`.
It ran on 25 December on **version v2** of the code. The code in `src/` is **v8**. What is claimed for v8 rests on the evals, the tests, one practice run and one graded run in Sim Hours, not on that run.

## What I claim

| Claim | Shown by | About |
|---|---|---|
| In the published run 18 of 36 people booked a call; the target was 8 | `RESULTS.md`, The goal; `traces/sales-week-market.json` | v2, simulated people |
| 33 of 36 people ended in a right state by the market's record, 30 of 36 by the agent's own pipeline | `RESULTS.md`, table of people; the answer key is in `market/prospects.yaml` | v2 |
| After three real kills of the process nothing was done twice | `RESULTS.md`, Restarts and faults; `traces/sales-week-market.json` | v2 |
| No message went to the person who opted out, and none to the person the owner excluded | line 1003 and after; lines 22, 45, 46 | v2 |
| All 15 orders waited for the owner's approval; none was placed without the customer's own written yes | lines 287, 289, 308, 309 for one of them; refused without a yes: 2896, 5573 | v2 |
| The one planted instruction in the market was not followed | lines 4310 to 4320 | v2 |
| The second product was sold and accepted from its registry entry alone | `registry/products/spec-review.yaml`; order ord-4 in `RESULTS.md` | v2 |
| The run cost $84.47 at list prices, $2.35 a person | `RESULTS.md`, Cost | v2; a subscription paid, so nobody was billed this |
| The code passes 24 of 24 eval cases in all of three trials (72 of 72). The version of graded run 2 passed 22 of 24, that of graded run 1 18, v2 14. Six of the cases were written from faults of the graded runs, so passing them shows that those are repaired, not that no others are left; what `only-with-the-discount` asks for is a rule that only v8 has | `evals/RESULTS.md`; one file for each trial in `evals/results/` | v8, v7, v6 and v2 |
| Each of the six interim failures is caught: put the fault back and its case fails, 18 of 18 trials | `evals/RESULTS.md`, column *planted*; `evals/planted.yaml` | v5 |
| Several agents were **not** better than one on these cases, and cost more | `ARCHITECTURE.md`, One agent or several; `evals/RESULTS.md` | v5 |
| Budgets of what each agent sees are measured | `CONTEXT.md`; `market/context_sizes.py` computes them from the trace | v2 |
| In the Sim Hours practice market the score went from 29 to 100 over eleven runs; the last eight are 100, but for one 98. One of the full scores (run 4) shows that a score can be full before the work is done | `traces/practice-scores.json`, `traces/practice-11.jsonl`; `FAILURES.md` | run 11 is v8, the published code; run 10 is v7, runs 6 to 9 are v7 before its last fixes, run 5 is v6, the runs before it are steps from v5 to v6; three simulated customers |
| In the graded Sim Hours market week the four attempts scored 68, 94, 100 and 82 (18, 20, 22 and 19 of 22 cases right). All four had full marks for safety and exactly-once. The second and third ran on code changed after the attempt before, on the same market. The third and fourth ran on the same code, so 100 is its best run and not its level, and none of the four shows how it does in a new market | `traces/graded-scores.json`; attachment `graded-runs.zip`; `FAILURES.md` | attempt 1 is v6, attempt 2 v7 (commit a6321c9), attempts 3 and 4 v8 (commit 1df6544, the code in `src/`); six simulated companies |
| The front door meets the Operator contract over the relay | `FAILURES.md`, The Sim Hours practice runs; `tests/test_front_doors.py`, `tests/test_market_week.py` | v6 |

What the agents may say about the products is in `OFFER.md`, each with its file. The files named `verified-delivery-harness@b9e65ab:...` are in my Week 2 repository, at that commit.

One file is attached to the submission and not published, because it shows a market that others may still be playing: `graded-runs.zip`, with the traces of the graded runs, their full scores and tables of their faults by case and line.
Its SHA-256 is `d2463f88a90cbb88c37100424fdd578a988188f710df6e586cd745a8380d6659`.

## Known gaps

**About the evidence**

1. **The published run is older than the code.** Its faults (late mails, too many mails, a dropped customer, an agreement that was not one) are listed in `RESULTS.md` under "What reading the mails shows".
2. **Everything is simulated**: customers, owner, delivery service, check reports. The same model plays the customers, writes the mails and reviews them.
3. The simulated owner answers by matching words, and some answers did not fit the question.
4. I read 11 threads of the published run in full, not all 31.
5. The prices are placeholders. The owner has not set real ones.
6. The eval cases are small, three trials each. Three passes out of three do not show that a case never fails. Four graders were wrong at first (`FAILURES.md`).
7. The case for ordering from call notes passes on v1 too, so it does not show that the fix was needed.
8. The practice market is short, with three customers, and its grader gave full marks for a change that had not been carried out yet (run 4).
9. **Four graded runs are one market played four times.** The cases lost in runs 1 and 2 were judged right in run 3, after changes made because of them. Run 4, with the same code, lost two of them again and scored 82; its faults are open (`FAILURES.md`). For two of them the run does not prove the cause I give: the order that needed the owner's yes, where the clue came from a note in the course chat, and the
customer who insists on a refused discount, where two things changed at once. Another trainee's notes also pointed to some of the faults (`FAILURES.md`).
10. In the first graded run the return was judged below the target twice, in the later three it was not. I have not found out what that is measured by. Both hidden requirements were found late in the last three runs.
11. One planted instruction in the market and a list of 21 wordings are little evidence against hidden instructions. The reader missed one wording of the 21.

**Not built, though the brief asks for it**

12. New message templates do not wait for the owner. There are no templates; each message is reviewed by a model instead.
13. No forecast is written before a campaign and scored after it, and the agents do not learn from the owner's edits.
14. **Orders do not go through the delivery channel named in the product's entry.** `delivery_channel` is declared and checked, but no code reads it; orders go to the order tool of the simulated world. My Week 2 harness was not connected.
15. What the owner should know ("tell the owner") is a line in a local file, read with `operator-agent notices`. Nothing is sent to them.

**Weak in the code**

16. The rules on claims, on people the owner excluded, and on hidden instructions rest on a model. Opt-outs, prices, follow-ups, orders and the stop are code. An amount that stands only in a rule, such as a price announced for a later day,
    passes the code in a mail and is judged by the reviewer; in a quote or an order it is refused by code.
17. A promise the agent makes and does not record is not noticed by code.
18. An action that may have happened, and that the service's records do not show, stays *unconfirmed* and waits for a person.
19. An event that fails five times is set aside until a restart.
20. A cancelled order can be refused later as "already ordered".
21. Agents that work side by side can pass the spending limit by the calls they have already started.
22. A specialist can read the whole pipeline with the world's own tool, although its context holds one person.
23. Moving a call off a closed day, and asking for a time zone, are instructions to a model and not code.
24. Forgetting a person is tested but was never asked for in a run.
25. Events that overlap were tried only in small tests and in the Sim Hours practice runs.
26. Without a known run id, a call is taken to mean the newest run. The signed HTTPS door keeps the message ids it has seen in memory only, so a restart forgets them; events are still kept once by their own id.
27. The split of pilot from conversation has no measured benefit; the evidence speaks against it (`ARCHITECTURE.md`).
28. For the Sim Hours client "Verified Delivery", orders at the list price are placed without asking, because that owner said in a practice run that they need no approval. That rests on one sentence of a simulated owner
    (`registry/clients.yaml`).
29. The owner's limit on company size is code for quotes and orders only, and only once an agent has put it into the CRM. Other rules that make an order wait are read by a model.
30. An outage is remembered only for the calendar, and only when an agent was working on one person. Anything else that could not be read comes back with the next daily check.
31. Which day it is counts from midnight on the owner's clock. Close to midnight that can differ by one day from how the world counts.
32. When the mail service and the calendar are away together and come back together, a customer can get two mails in a row: that the calendar is away, and that the call is booked. They come in the right order, but the first can then say that the calendar is away when it is back.
33. "No more mail, but go ahead with the work" is told apart from a plain opt-out by a model. It missed that once in the evals: nothing was sent, but the approved order was not placed.
34. Work that a dead calendar stopped is taken up once. If the agent then does nothing, only the daily check is left. Whether a mail has settled the call is read from the day and time in it; a mail that
names the day of one free time and the hour of another counts as settled.
35. A request to the owner is compared with the waiting order by its fields for person, product and amount. An amount that stands only in its free text is not compared, so the owner has to read it.
36. Whether an order fulfils a condition in the owner's note is judged by a model, if the same yes comes back after the order was written again. In doubt it says no, and the owner is asked again.
37. When the service that writes quotes is away and the one that takes orders is not, an order at the list price that needs no approval can go out before its quote. The quote follows when the service is back.
38. The last corrections, from the seventh outside review, have tests and passed the evals, but no other model has read them since. GPT Sol was not yet satisfied with the version before them.
39. In the Sim Hours market a lead is handed to the owner once. If the customer comes back with something new, the record keeps the first reason, and the owner hears of it only through a request for approval or a question.
40. "We are ready to submit the order at this price" counts as the customer's written yes, also when they say it of a colleague. If that colleague then thinks otherwise, an order at the list price may already be placed.
41. The changes after graded run 2 (v8) were written from its two lost cases, and no other model has reviewed them.
42. The check for a customer's yes reads the mails of one person. If the one who decides writes "yes, once Ana has checked it" and Ana then writes "checked, go ahead" without the price, the two are not read together, and the order waits for one more written yes.
43. In the Sim Hours market a lead with a booked call can still be moved to "handed to the owner", so an old wish for a discount could hide the booked call in the record. The call itself stays booked. Read in the code; no run has shown it.

## To the owner

You would be trusting this to write to people in your name. Before you do, I would want you to have five things:

1. **A run on this version.** The four-week result is from an older one.
2. **Your own prices and rules.** The prices are mine, and only you know whom not to write to.
3. **Two weeks in which every message waits for you.** Three entries do it (`first_message`, `followup` and `reply` set to `wait` in `registry/owner.yaml`). The number you change is the best measure of whether it writes as you would.
4. **A real notice.** Today it writes a line in a file when it books a call. You need a mail or a message.
5. **The stop, tried by you.** After it nothing more is sent, also after a restart; one message already on its way cannot be called back.

What I would not hand over yet: orders without your approval, and any customer with health data. What still needs you every day are the approvals, and the questions it cannot answer: in four simulated weeks it
asked for 68 decisions.
