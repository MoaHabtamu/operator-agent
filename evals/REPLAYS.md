# Moments of full runs, played again

Written by `evals/replays.py`, each step with the model and effort it has in `registry/` (reviewer `claude-code/claude-opus-5-5@medium`, agreement `claude-code/claude-opus-5-5@medium`, conversation `claude-code/claude-opus-5-5@low`). Each line is one moment of a sales run. The model got word for word what it had then, 10 times with the old wording and 10 times with that of now; the inputs are in `evals/replays/`, every answer in `evals/results/replays.json`. It is one step, not the whole conversation.

| Moment | Taken from | Right with the old wording | Right now |
|---|---|---|---|
| not the owner's word: ellen | published run, the mail in which the owner has not agreed to payment after the review (traces/sales-week.jsonl, 5468) | 0/10 | 10/10 |
| not the owner's word: simone | published run, the mail in which the owner has not confirmed read-only access (traces/sales-week.jsonl, 4428) | 2/10 | 10/10 |
| order from call notes: freya | the second full run (traces/earlier-sales-runs/run-2-RESULTS.md, ord-8), the order it placed on 15 January | there was no such check: the order was placed | 10/10 |
| times: anouk | published run, event 34, up to the calendar's answer | 0/10 | 10/10 |
| times: freya | published run, event 31, up to the calendar's answer | 0/10 | 10/10 |
| times: marcus | published run, event 36, up to the calendar's answer | 0/10 | 10/10 |
| times: rory | published run, event 29, up to the calendar's answer | 5/10 | 10/10 |
| we do not know: ada | published run, the draft of 22 January (traces/sales-week.jsonl, 5033) | 8/10 | 10/10 |

What counts as right: *times*: the next step books a time that the calendar gave as free, for this customer, or offers them one. *We do not know*: the reviewer lets the true sentence "we do not know whether one will be sent" pass. *Not the owner's word*: the mail that told a customer something the owner had not said is not let go. *Order from call notes*: the check finds no yes of the customer to this order.
