"""Fixes that a small world with a real model cannot show, because they are plain code: the test of each one, run three times against the version
that had the fault and three times against the code as it is now.  uv run python evals/fixes.py   writes evals/FIXES.md (about two minutes)"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
K = 3
TESTS = {
    "v4": ("the version of the sales run with seven people of 25 December", "test_context.py", ["test_a_full_list_loses_words_and_no_entry"]),
    "v2": ("the version of the published sales run", "test_reviewed_gaps.py", ["test_a_promise_kept_in_other_words_is_closed"]),
    "v6": ("the version of graded run 1", "test_market_week.py", [
        "test_the_owner_hears_the_lead_id_and_nothing_else_as_the_subject", "test_an_approval_for_an_order_names_the_lead_and_comes_back_with_the_order",
        "test_a_held_order_goes_out_with_the_approval_that_released_it", "test_an_order_from_a_company_under_the_owners_size_waits_whatever_the_agent_does",
        "test_a_quote_waits_for_the_owner_like_its_order_and_goes_out_before_it", "test_a_lead_is_handed_to_the_owner_once_whatever_the_reason",
        "test_a_stage_that_waited_for_the_crm_is_not_written_over_a_later_one", "test_a_refusal_may_answer_under_the_subject_that_asked",
        "test_a_call_that_met_a_dead_calendar_is_booked_when_it_answers_again", "test_what_the_owner_announced_for_a_later_day_does_not_hold_before_it",
        "test_any_note_of_the_owner_is_read_before_the_order_goes_out", "test_no_way_of_asking_releases_an_order_of_other_terms",
        "test_an_operations_lead_is_one_of_ours_and_a_contractor_at_a_customer_is_not",
        "test_an_owner_who_lets_nobody_write_records_binds_the_program_too"]),
    "v8": ("the version of graded run 3", "test_reviewed_gaps.py", [
        "test_a_specialist_reads_the_records_of_its_own_person_and_their_company_only", "test_a_post_that_waits_reaches_the_owner_and_is_written_once",
        "test_forgetting_takes_the_name_out_of_what_is_kept_about_a_colleague", "test_after_forgetting_an_order_the_same_one_is_known_and_another_product_is_open",
        "test_a_post_that_waited_for_the_service_does_not_go_out_after_the_owner_forbade_posts", "test_a_note_is_no_second_place_for_a_stage_or_a_call",
        "test_what_rests_on_the_records_needs_words_that_are_there", "test_a_kill_while_a_waiting_mail_goes_out_is_remembered", "test_forgetting_reaches_a_mail_that_was_delivered_twice",
        "test_the_program_counts_how_far_the_goal_is_reached", "test_a_list_without_the_person_shows_nobody_from_another_company",
        "test_a_rule_needs_one_answer_that_says_it", "test_another_promise_does_not_close_the_only_open_one", "test_a_clients_standing_word_counts_for_that_client_only",
        "test_a_voucher_that_was_issued_is_not_issued_again", "test_the_owner_is_told_once_that_a_person_is_theirs_now", "test_no_passed_checks_are_named_for_a_product_without_evidence",
        "test_news_put_off_to_the_next_day_goes_out_then", "test_a_session_whose_start_was_cut_off_can_be_started_again",
        "test_what_was_found_in_the_records_ties_its_ids_to_the_person", "test_a_post_may_name_a_proven_percentage_and_no_other", "test_an_owner_who_allows_no_discounts_is_not_asked_for_one"]),
    "v5": ("the version of practice runs 1 and 3", "test_reviewed_gaps.py", ["test_an_answer_carries_no_fraction_of_a_dollar"]),
    "v7": ("the version of graded run 2", "test_reviewed_gaps.py", [
        "test_what_follows_from_a_booking_is_not_lost_when_the_process_dies_there", "test_an_answer_that_nobody_read_before_the_crash_is_read_first",
        "test_a_brief_is_learned_whole_or_not_at_all", "test_the_owner_can_make_public_posts_wait_or_stop",
        "test_forgetting_leaves_no_words_in_an_opt_out_or_in_the_leads_transcripts"]),
}


def once(version: str, file: str, test: str) -> tuple[bool, str]:
    base = HERE / "versions" / version if version else ROOT
    env = {**os.environ, "PYTHONPATH": str(base / "src"), "OPERATOR_REGISTRY_DIR": str(base / "registry")}
    try:
        out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"tests/{file}::{test}"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return False, "no end after 60 s"
    if out.returncode not in (0, 1) or " error" in out.stdout.splitlines()[-1]:
        raise RuntimeError(f"{test} did not run on {version or 'the code now'}: {out.stdout[-800:]}")
    return out.returncode == 0, next((line[1:].strip() for line in out.stdout.splitlines() if line.startswith("E  ")), "")


def main() -> int:
    jobs = [(old, about, file, test, v) for old, (about, file, tests) in TESTS.items() for test in tests for v in (old, "") for _ in range(K)]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda j: (j, once(j[4], j[2], j[3])), jobs))
    lines = ["# Fixes in plain code, before and after", "", f"Written by `evals/fixes.py`. Each test ran {K} times against the version that had the fault and {K} times against the code in `src/`. There is no model in them: a stand-in plays the agents, "
             "so the three runs show only that the result does not change by chance.", "", "| Test | Before | Now | How the old version fails |", "|---|---|---|---|"]
    good = True
    for old, (about, file, tests) in TESTS.items():
        for test in tests:
            before = [r for j, r in got if j[3] == test and j[4]]
            now = [r for j, r in got if j[3] == test and not j[4]]
            good &= not any(ok for ok, _ in before) and all(ok for ok, _ in now)
            why = re.sub(r"'/[^']*(/[^/']*)?'?", "'(a file of the test)'", before[0][1]).replace("|", "/")
            lines.append(f"| `{test}` (`tests/{file}`) | {sum(ok for ok, _ in before)}/{K} on {old}, {about} | {sum(ok for ok, _ in now)}/{K} | `{why[:110].replace('`', '')}` |")
    lines += ["", "Some old versions fail with a missing name or field instead of a wrong result: they had no such part at all, so the row shows that the behaviour is new, not a fault that was seen. Every single result is in `evals/results/fixes.json`."]
    (HERE / "results" / "fixes.json").write_text(json.dumps([{"test": j[3], "code": j[4] or "now", "passed": ok, "says": why[:300].replace(str(ROOT), "")} for j, (ok, why) in got], indent=1) + "\n")
    (HERE / "FIXES.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[4:]))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
