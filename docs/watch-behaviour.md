# What the foreman's stream does

`foundry watch stream --kind all`, as of 0.1.197: every line kind and side effect, and the test that holds it. A new way
of waking the foreman must keep all of it (owner, 2026-12-27). `tests/test_watch_behaviour_01198.py` checks that each
test named here exists; `tests/parity/compare.py` runs two versions on one recorded state and compares output, journal,
side files and outside calls.

"Printed" wakes the foreman. "Logged" goes to `watch.log` only.

## The loop

| What it does | Test |
| --- | --- |
| Runs pressure, github, sessions, sync, stalls in that order, each on its own interval | `test_watch_behaviour_01198.py::test_a_pass_runs_every_kind_in_order` |
| One instance per kind; a live per-kind stream keeps its kind, a dead owner's is taken back | `test_lifecycle_01167.py::test_it_claims_every_kind_and_skips_one_a_live_process_took_over`, `test_lifecycle_01167.py::test_a_kind_whose_owner_died_or_vanished_is_taken_back` |
| Printed: superseded by a newer stream, then exits | `test_lifecycle_01167.py::test_it_exits_on_its_next_tick_once_another_all_stream_starts` |
| Printed: `slept <n> min` after a gap of 10 minutes or more | `test_lifecycle_01167.py::test_a_long_tick_gap_says_the_machine_slept`, `test_lifecycle_01167.py::test_waking_past_the_deadline_says_so_and_exits_without_a_cycle` |
| Heartbeat at most once a minute, only when it holds its instance; without one for 35 minutes the board says the collection stopped | `test_heartbeat_claimed.py::test_a_claimed_stream_beats_without_the_role_and_once_does_not`, `test_watchers.py::test_a_stream_heartbeat_marks_it_alive_for_35_minutes` |
| Rewrites the board when something was recorded or said | `test_watch_behaviour_01198.py::test_the_board_file_follows_a_pass` |
| `foundry up` and `up --check` list the one stream to arm, a sleep gap, unread events, late asks, sync lags | `test_lifecycle_01167.py::test_up_arms_one_stream_and_check_lists_only_all`, `test_lifecycle_0192.py::test_a_heartbeat_gap_is_a_sleep`, `test_lifecycle_01172.py::test_once_does_not_persist_and_up_check_lists_every_pending_event` |
| `--once` is one pass that holds nothing: no heartbeat, no memory of what it said, no keep-awake | `test_watch_behaviour_01198.py::test_once_holds_nothing` |

## Events

| What it does | Test |
| --- | --- |
| Printed: each unread journal event, once per foreman session | `test_lifecycle_01167.py::test_an_unconsumed_event_is_printed_once_per_foreman_session` |
| Printed: a report as one line of at most 160 characters | `test_lifecycle_01174.py::test_a_report_prints_as_one_line_of_at_most_160_characters` |
| Printed: an outbox item to send, a failed send; logged: one sent, scheduled or held | `test_lifecycle_01174.py::test_a_send_to_do_and_a_failed_send_print`, `test_lifecycle_01174.py::test_a_sent_or_scheduled_item_and_a_held_ask_are_logged` |
| Logged: a card closed as moot and the ready event after it, a report on a closed unit | `test_lifecycle_01172.py::test_the_moot_close_its_ready_event_and_the_resume_are_info`, `test_lifecycle_01172.py::test_only_a_report_written_after_the_close_is_info` |

## pressure

| What it does | Test |
| --- | --- |
| Records a sample and the level; logged: a level change; printed: once per danger episode | `test_lifecycle_01174.py::test_level_changes_are_logged_and_a_danger_episode_prints`, `test_watchers.py::test_metrics_ring_drops_lines_older_than_keep_hours` |
| Battery stop and its end: no launches, leads park and come back, the owner told once | `test_battery_01195.py::test_the_stop_holds_launches_and_tells_the_owner_once`, `test_battery_01195.py::test_park_and_come_back` |
| Keeps the Mac awake while leads work | `test_battery_01195.py::test_one_process_started_and_released` |
| Printed: the maintenance run a battery stop skipped | `test_watch_behaviour_01198.py::test_maintenance_skipped_for_a_battery_stop_is_said_when_it_ends` |

## github

| What it does | Test |
| --- | --- |
| Reads PRs in batches, by tier and API budget; printed: budget low, reading paused, once each | `test_lifecycle_01142.py::test_one_batch_for_the_prs_and_the_waits`, `test_lifecycle_01142.py::test_paused_reads_nothing_and_says_so_once`, `test_lifecycle_01177.py::test_a_low_budget_stretches_the_slow_tier_and_the_floor_stops_it` |
| Records each PR's state; printed: a merge or close, a CI failure, a changes request no wait's event says; logged: the rest | `test_lifecycle_01174.py::test_a_merge_with_no_wait_prints`, `test_lifecycle_01174.py::test_a_human_only_ci_state_is_logged_and_a_failure_prints`, `test_lifecycle_01174.py::test_green_ci_and_an_approval_are_logged` |
| Polls every open wait: event on a change, cleared when settled | `test_watchers.py::test_github_stream_fires_due_waits`, `test_lifecycle_01174.py::test_a_merge_a_wait_is_on_is_left_to_the_waits_event` |
| Repairs waits: a missing review wait, a CI wait on an old head | `test_lifecycle_0126.py::test_a_missing_review_wait_is_registered_and_a_stale_sha_is_repinned` |
| Wakes a lead for review feedback, a re-review, a PR conflict | `test_lifecycle_01162.py::test_changes_requested_on_an_own_pr_wakes_its_lead_with_the_address_brief`, `test_lifecycle_01162.py::test_an_author_push_reopens_the_done_review_unit_without_an_orphan_card`, `test_lifecycle_01167.py::test_session_park_resume_stall_and_conflict_lines_are_info` |
| Printed: a PR ready with no reviewer | `test_lifecycle_01166.py::test_bot_only_reviews_count_as_no_reviewer` |
| Files one review reminder in the ask thread; later one owner card | `test_lifecycle_0125.py::test_one_reminder_in_the_ask_thread_after_one_business_day`, `test_lifecycle_0125.py::test_after_five_business_days_one_owner_card` |
| Printed: a scheduled ask with no message ts, once per session | `test_lifecycle_01172.py::test_a_late_scheduled_ask_is_said_once_per_foreman_session` |
| Owner card for an open PR with no live unit; applies an answered drop | `test_lifecycle_0125.py::test_a_done_units_open_pr_asks_adopt_or_drop_and_drop_leaves_the_board` |
| Reads a PR once more before its owner card; closes a waiting-PR or orphan card that is no longer true | `test_aging_cards_01206.py::test_a_pr_about_to_get_a_card_is_read_first`, `test_aging_cards_01206.py::test_it_closes_by_itself_once_not_true_and_says_so_in_the_log`, `test_aging_cards_01206.py::test_an_orphan_card_closes_when_a_live_unit_holds_the_pr_again` |
| Withdraws merge requests and approvals that no longer apply, closes settled cards | `test_lifecycle_01172.py::test_wait_repairs_drops_withdrawals_and_closed_cards_are_info`, `test_lifecycle_0143.py::test_merge_of_a_merged_or_closed_pr_is_stale` |
| Marks a merged PR released once a tag holds it; queues a release unit; says a passed release gate | `test_lifecycle_01167.py::test_released_in_a_tag_goes_to_the_log_in_all_mode`, `test_lifecycle_0117.py::test_queued_after_the_quiet_period_once_and_never_at_night`, `test_lifecycle_0134.py::test_gate_passed_tells_lead_and_foreman_once_and_either_closes_without_owner` |

## sessions

| What it does | Test |
| --- | --- |
| Records session states; printed: lost, done, stopped; logged: running, idle, launching | `test_lifecycle_01167.py::test_session_park_resume_stall_and_conflict_lines_are_info`, `test_watchers.py::test_sessions_prints_state_changes` |
| Parks an idle lead that only waits, resumes it when the wait clears; printed: when that fails | `test_lifecycle_01167.py::test_session_park_resume_stall_and_conflict_lines_are_info`, `test_lifecycle_01172.py::test_a_held_resume_is_said` |
| Printed: `launch <unit>` for each unit that may start, a queued unit with no repo | `test_audit_0116.py::test_sessions_stream_says_launch_once_per_ready_unit`, `test_lifecycle_0119.py::test_sessions_stream_never_proposes_a_repoless_unit_and_escalates_it_once` |
| Printed: cards due | `test_cards_01195.py::test_one_line_for_the_whole_batch_questions_too` |
| Printed: crons over six days old, a changed foreman.md | `test_watchers.py::test_cron_age_is_journaled_and_recreate_is_said_once`, `test_lifecycle_0199.py::test_recorded_at_startup_said_once_when_the_installed_file_differs` |
| Printed: a unit that waits on nothing, held while its lead is live or just reported | `test_lifecycle_01174.py::test_a_live_lead_holds_the_line_until_it_stops`, `test_lifecycle_01174.py::test_a_recent_report_holds_the_line_for_30_minutes` |
| Housekeeping scan when a session ended, else every 15 minutes | `test_lifecycle_01134.py::test_first_cycle_scans_then_waits_unless_a_session_changed` |
| The scan's own cleanup, with no verdict: removes a done or cancelled unit's worktree, its drafts after a backup, and its branch; one with other changes, in use or unpushed stays | `test_lifecycle_0184.py::test_a_memo_directory_of_a_finished_unit_is_removed_with_a_backup`, `test_lifecycle_0184.py::test_a_non_memo_untracked_file_beside_a_memo_dir_stays_a_proposal`, `test_lifecycle_0184.py::test_in_use_is_skipped_even_with_only_memo_files` |
| Removes finished foundry rows from `claude agents` | `test_lifecycle_01132.py::test_only_finished_foundry_rows_go_and_the_open_units_newest_stays` |

## New since 0.1.197, each off by default

| Pref | What it does | Test |
| --- | --- | --- |
| `days_off` | No reminder is filed on a day off; weekday schedules, card batches and business-day counts skip it | `test_days_off_01199.py::test_no_reminder_is_filed_on_a_day_off` |
| `checkup.enabled` | Printed: `checkup (<n>)`, once per workday morning; due review reminders are filed at that time only | `test_checkup_01200.py::test_one_line_a_morning`, `test_checkup_01200.py::test_reminders_are_gathered_into_the_morning` |
| `wake.mode` `exit` | The same passes in a background command that ends after the first one that printed; what comes up before the next is armed is said by that one | `test_wake_01201.py::test_the_same_day_gives_the_same_lines_each_once`, `test_wake_01201.py::test_a_long_foreman_turn_between_two_armings_loses_nothing`, `test_wake_01201.py::test_every_line_of_the_pass_comes_before_the_exit` |
| `wake.compare` | Keeps each printed line for the trial; a second command hands them over and changes nothing else | `test_wake_01201.py::test_the_shadow_hands_over_each_line_once_and_changes_nothing_else`, `test_wake_01201.py::test_a_line_nobody_handed_over_is_reported` |

## sync and stalls

| What it does | Test |
| --- | --- |
| Printed: a target over 120 minutes behind, once per episode; a probe line while its reconnect to-do is open | `test_lifecycle_01172.py::test_five_units_behind_on_one_target_are_one_line`, `test_lifecycle_01172.py::test_with_the_reconnect_todo_open_only_a_probe_line_every_45_minutes` |
| Printed: a held review-ask batch turning due | `test_lifecycle_0186.py::test_a_held_batch_turning_due_is_announced_once` |
| Stalled lead: nudge, then relaunch; triage on a repeated error; owner card on the second stall | `test_watchers.py::test_no_progress_nudges_then_relaunches_after_kill_min`, `test_watchers.py::test_repeat_error_triages`, `test_watchers.py::test_progress_clears_and_a_second_stall_escalates_without_recovery` |
| Printed: no running lead's transcript can be read, three passes in a row | `test_lifecycle_0199.py::test_three_broken_cycles_say_it_once_and_a_good_one_resets` |

## What it changes outside its state directory

The stream is not a reader. A state names real worktrees and sessions, so running the stream on a copy of a state acts on
the real ones: on 2026-12-27 a comparison run deleted drafts from real worktrees that way (all restored from the backups
the same step makes). Stand-ins for `gh`, `claude` and `git` do not stop the steps foundry does itself.

| Step | What it changes | How |
| --- | --- | --- |
| Housekeeping, `housekeep.reclaim` | deletes a finished unit's drafts in its worktree | **directly** (`housekeep._drop`), after a copy in the state's `archive/` |
| Housekeeping, `housekeep.reclaim` | removes that worktree and its branch | `git worktree remove`; `git branch -d`, or `-D` when the merged PR's head is the branch |
| Housekeeping, `trust.unregister` | takes the removed worktree out of Claude's config file | **directly**, after a backup |
| Housekeeping, `sweep.prune_agent_sessions` | removes finished session rows | `claude rm` |
| Resume and relaunch, `launcher.resume` | makes a missing worktree, trusts it, starts a session | `git fetch`, `git worktree add`; the trust entry **directly**; `claude` |
| Park and relaunch, `launcher.stop_session` | stops a session | `claude stop` |
| Battery | keeps the Mac awake; a desktop notice | `caffeinate`; the notifier |

It posts nothing to GitHub or Slack: reminders go into the outbox. Docker is only listed; the housekeeping executor and
`watch.py poll` prune it.

So `tests/parity/compare.py` runs every pass where the kernel refuses a change outside the pass's own directory
(`tests/parity/jail.py`), and does not start unless it has just seen that refusal
(`test_parity_01198.py::test_foundrys_own_delete_step_cannot_reach_out`). Never run a stream on a copied state any other
way.
