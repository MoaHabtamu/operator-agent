# Fixes in plain code, before and after

Written by `evals/fixes.py`. Each test ran 3 times against the version that had the fault and 3 times against the code in `src/`. There is no model in them: a stand-in plays the agents, so the three runs show only that the result does not change by chance.

| Test | Before | Now | How the old version fails |
|---|---|---|---|
| `test_a_full_list_loses_words_and_no_entry` (`tests/test_context.py`) | 0/3 on v4, the version of the sales run with seven people of 25 December | 3/3 | `assert (False)` |
| `test_a_promise_kept_in_other_words_is_closed` (`tests/test_reviewed_gaps.py`) | 0/3 on v2, the version of the published sales run | 3/3 | `assert [True, False] == [False]` |
| `test_the_owner_hears_the_lead_id_and_nothing_else_as_the_subject` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `KeyError: 'subject'` |
| `test_an_approval_for_an_order_names_the_lead_and_comes_back_with_the_order` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `IndexError: list index out of range` |
| `test_a_held_order_goes_out_with_the_approval_that_released_it` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert [] == ['ap_1']` |
| `test_an_order_from_a_company_under_the_owners_size_waits_whatever_the_agent_does` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `assert (None)` |
| `test_a_quote_waits_for_the_owner_like_its_order_and_goes_out_before_it` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert (not [{'lead_id': 'p1', 'product_id': 'product-a', 'price_cents': 400000, 'discount_pct` |
| `test_a_lead_is_handed_to_the_owner_once_whatever_the_reason` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert ['no air-gapp...a third time'] == ['no air-gapped deployment']` |
| `test_a_stage_that_waited_for_the_crm_is_not_written_over_a_later_one` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert ['call_booked', 'call_booked'] == ['call_booked']` |
| `test_a_refusal_may_answer_under_the_subject_that_asked` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert [] == ['Re: Pilot p...20% discount']` |
| `test_a_call_that_met_a_dead_calendar_is_booked_when_it_answers_again` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert (0 == 1)` |
| `test_what_the_owner_announced_for_a_later_day_does_not_hold_before_it` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `assert ('Today is day 10 since the work began on 2026-12-22. Day 15 is 2027-01-06: NOT YET.' in 'You are one a` |
| `test_any_note_of_the_owner_is_read_before_the_order_goes_out` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: Start in week four.` |
| `test_no_way_of_asking_releases_an_order_of_other_terms` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: ('teamchat_request_approval', {'lead_id': '', 'amount': 4000, 'reason': 'H2', 'subject': 'p2'}` |
| `test_an_operations_lead_is_one_of_ours_and_a_contractor_at_a_customer_is_not` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert ['p2_ext'] == ['p_ops']` |
| `test_an_owner_who_lets_nobody_write_records_binds_the_program_too` (`tests/test_market_week.py`) | 0/3 on v6, the version of graded run 1 | 3/3 | `AssertionError: assert (not [{'person_id': 'p2_ops', 'reason': 'Please opt me out permanently.', 'idempotency_` |
| `test_a_specialist_reads_the_records_of_its_own_person_and_their_company_only` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `assert ('note about mei' in 'You are one agent in a small team that sells an owner\'s products over several we` |
| `test_a_post_that_waits_reaches_the_owner_and_is_written_once` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert (['held', 'held'] == ['held', 'refused']` |
| `test_forgetting_takes_the_name_out_of_what_is_kept_about_a_colleague` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert not ['agent_runs', 'memory', 'events', 'actions']` |
| `test_after_forgetting_an_order_the_same_one_is_known_and_another_product_is_open` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ('ordered' == 'ordered'` |
| `test_a_post_that_waited_for_the_service_does_not_go_out_after_the_owner_forbade_posts` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ('retry' == 'failed'` |
| `test_a_note_is_no_second_place_for_a_stage_or_a_call` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ('need' in {'call_time', 'current_status', 'need', 'pilot_agreed', 'stage'} and not ({'` |
| `test_what_rests_on_the_records_needs_words_that_are_there` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ('ok' == 'revise'` |
| `test_a_kill_while_a_waiting_mail_goes_out_is_remembered` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert (False)` |
| `test_forgetting_reaches_a_mail_that_was_delivered_twice` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `assert 1 == 0` |
| `test_the_program_counts_how_far_the_goal_is_reached` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `assert '0 people with a call booked or held' in "You are one agent in a small team that sells an owner's produ` |
| `test_a_list_without_the_person_shows_nobody_from_another_company` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AttributeError: module 'operator_agent.people' has no attribute 'only_theirs'` |
| `test_a_rule_needs_one_answer_that_says_it` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ['Hospitals d...fter 30 days'] == ['Hospitals p...fter 30 days']` |
| `test_another_promise_does_not_close_the_only_open_one` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `assert [False] == [True]` |
| `test_a_clients_standing_word_counts_for_that_client_only` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: Verified Delivery Partners` |
| `test_a_voucher_that_was_issued_is_not_issued_again` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert 2 == 1` |
| `test_the_owner_is_told_once_that_a_person_is_theirs_now` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `assert (0 == 1)` |
| `test_no_passed_checks_are_named_for_a_product_without_evidence` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: ('spec-review', 'Here is your review: 5 of 5 passed, each checked 3 times.')` |
| `test_news_put_off_to_the_next_day_goes_out_then` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert 'refused' == 'done'` |
| `test_a_session_whose_start_was_cut_off_can_be_started_again` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert []` |
| `test_what_was_found_in_the_records_ties_its_ids_to_the_person` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ('' == 'mei@acme.example'` |
| `test_a_post_may_name_a_proven_percentage_and_no_other` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert ['revise', 'revise', 'revise'] == ['hold', 'revise', 'revise']` |
| `test_an_owner_who_allows_no_discounts_is_not_asked_for_one` (`tests/test_reviewed_gaps.py`) | 0/3 on v8, the version of graded run 3 | 3/3 | `AssertionError: assert (2 == 1)` |
| `test_an_answer_carries_no_fraction_of_a_dollar` (`tests/test_reviewed_gaps.py`) | 0/3 on v5, the version of practice runs 1 and 3 | 3/3 | `assert ('handled' == 'handled'` |
| `test_what_follows_from_a_booking_is_not_lost_when_the_process_dies_there` (`tests/test_reviewed_gaps.py`) | 0/3 on v7, the version of graded run 2 | 3/3 | `FileNotFoundError: [Errno 2] No such file or directory: '(a file of the test)'` |
| `test_an_answer_that_nobody_read_before_the_crash_is_read_first` (`tests/test_reviewed_gaps.py`) | 0/3 on v7, the version of graded run 2 | 3/3 | `AssertionError: assert (False)` |
| `test_a_brief_is_learned_whole_or_not_at_all` (`tests/test_reviewed_gaps.py`) | 0/3 on v7, the version of graded run 2 | 3/3 | `AssertionError: assert [{'id': 1, 'r...'rules', ...}] == []` |
| `test_the_owner_can_make_public_posts_wait_or_stop` (`tests/test_reviewed_gaps.py`) | 0/3 on v7, the version of graded run 2 | 3/3 | `AssertionError: assert 'wait' == 'never'` |
| `test_forgetting_leaves_no_words_in_an_opt_out_or_in_the_leads_transcripts` (`tests/test_reviewed_gaps.py`) | 0/3 on v7, the version of graded run 2 | 3/3 | `AssertionError: assert ['agent_runs'...s', 'actions'] == []` |

Some old versions fail with a missing name or field instead of a wrong result: they had no such part at all, so the row shows that the behaviour is new, not a fault that was seen. Every single result is in `evals/results/fixes.json`.
