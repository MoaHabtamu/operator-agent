# A short sales run on the code as published

Made on 26 December to try two things that no longer run shows: a person is handed to the owner **and the owner is told**, and the price of the pilot falls **while an order waits** for the owner.
The script (`market/fallen_price_script.yaml`) was written to bring this about: Noor takes two days to decide, and the price falls every other day. Four people of the published run: Mei, Ines, Freya, Anouk. No outages and no kills. Everything is simulated.

**It is not a complete run.** It was planned for two weeks, and I stopped it on 11 January of the simulated calendar because of the deadline. So it says nothing about calls booked or right end states, and it has no `RESULTS.md`.

| What | Where |
|---|---|
| The owner is told that Mei is with them, and why. No mail went to Mei | `owner_notices.jsonl`, line 1 |
| Ines's order waits at 1,450 USD | `trace.jsonl`, 239 |
| The price falls to 1,400 on 7 January; the owner says yes on the 8th; the order goes out once, at 1,400 | 457, 458 |
| **A flaw**: code also changed the price inside Ines's quoted words | 239 and 458; `CLAIMS.md`, gap 90 |
| No agent kept a note under a name that is refused now. Three got through under other names: `pilot_price`, `price_seen` and `next_meeting` | `memory/prospect.json`; `evals/NOTES.md` |

`market.json` names the exact code: source `f7cbb140e483`, registry `6234dc617974`.
