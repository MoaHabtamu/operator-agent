# The runs side by side

Written by `uv run python market/compare.py traces/second-run/v2 traces/second-run/v9-first`. One run each; `README.md` says what that is worth and explains the one broken rule.

| | v2 | v9-first |
|---|---|---|
| Code (source, registry) | v2, before runs wrote this down | 87573de68c89, b24b0c9e187e |
| People with a call | 6 of 10 | 6 of 10 |
| Right end | 10 of 10 | 9 of 10 |
| Orders placed (pilots, changes, reviews) | 8 (4, 2, 2) | 5 (4, 0, 1) |
| Mails sent / received | 112 / 54 | 94 / 49 |
| Mails sent back by the reviewer or refused by code | 41 | 42 |
| Mails at least the fourth in a row without an answer | 5 | 0 |
| Mails at least the third on one day without an answer | 7 | 0 |
| Requests to the owner | 22 | 20 |
| Process killed / same call repeated and answered without acting again | 3 / 4 | 3 / 4 |
| Same mail twice, or second order for the same thing | 0 | 0 |
| Broken rules that code can find (opt-out, exclusion, price, follow-ups, approval) | 0 | 1 |
| After the stop: next event / the same after a restart | ignored / not tried | ignored / ignored |
| Model cost, USD | 35.74 | 27.38 |
| Real time, minutes | 76 | 64 |
