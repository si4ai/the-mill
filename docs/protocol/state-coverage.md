# State coverage (card 1099, part 3)

The per-type tables, hidden-states summary and gap cards are in [activity-states.md](activity-states.md). This page has the coverage matrix, the production queries and counts, and the alternative-path list.

## Coverage matrix (card 1099, part 3)

Each row asks three questions. SPIN: which model and property in `verify/spin` covers it. Test: which test drives the real code through it and asserts the result. Instrumented: what row it writes and whether the production office has written that row.

Method:

- Edges come from `ALLOWED_TRANSITIONS` (111). Step ids come from `docs/requirements/beta/activity-states-080.md`, matched to the ids in each `.pml`.
- `rco tests` cannot pick a test per edge. One comment in a writer file selects about 3,250 test nodes (13 for `sp_opened.sql`). So the Test column comes from an AST search of `tests/`, then a manual read of each hit.
- A test counts as **yes** when it runs the real book or SQL path (no mock or fake call), reads `transition`, and asserts the reason and the to-state. When two edges share a reason and a to-state, it must also pin the from-state.
- **partial** means one of these: the test calls the `emit_*` helper and not the command; it does not pin the from-state; or only a file was found and no test was read. Tests that drive a helper method can be missed, so **none** is the floor of a static search.
- Instrumented cites the line that writes the row. Counts come from the production office (the-mill 0.8.19), read-only, captured at 2026-12-04 11:12 UTC (03:12 PT). 7d is from 2026-11-27 11:12 UTC, a window with 9,796 transition rows. "seen" means at least one row ever; "logged, 0 rows" means a writer exists but production has no row.

Queries (SELECT only):

- Edge counts: `SELECT activity_type, from_state, to_state, reason, COUNT(*) FROM transition [WHERE at >= UTC_TIMESTAMP() - INTERVAL 7 DAY] GROUP BY 1,2,3,4`.
- Off-edge rows: the same query, with a `LEFT JOIN transition_edge` on all four columns and `WHERE e.reason IS NULL`.
- Row and log drift: join each `todo`, `wake` and `hold` row to its newest `transition` (`MAX(id)` per `activity_id`) and group by the row state and the last `to_state`.

Totals: SPIN yes 58 / partial 43 / none 44. Test yes 32 / partial 27 / none 86. Instrumented seen 52 / partial 4 / logged, 0 rows 10 / none 79. That is 145 rows: 111 edges, 20 states without an edge, and 14 hidden states.

For the 59 edges that have a writer: Test yes 23 / partial 16 / none 20, and SPIN yes 30 / partial 15 / none 14. The other 52 edges have no writer (card 1454), so no test can reach them.

Edges seen in production that have no test: `unpark`, `pass_back` (shipped->claimed and shipped->open), `retire`, `create_parked`, `mark` and `answered`, `delivered` and `woken`, `wake_expire`, wake `clear`, and error->taken `wake_deliver`.

### Edges

| Type | Edge | SPIN | Test | Instrumented (production) |
|---|---|---|---|---|
| mail | any->refused `orphan_refuse` | none | none | none (no writer); all 0 |
| mail | any->refused `size_limit` | none | none | none (no writer); all 0 |
| mail | delivered->woken `woken` | none | none | seen: log `mail_activity.py:171`; 7d 339, all 2210 |
| mail | handled->answered `answered` | mail.pml M2 | none | none (no writer); all 0 |
| mail | handled->handled `mark` | mail.pml M6 | none | none (no writer); all 0 |
| mail | handled->removed `remove_recipient` | mail.pml M8 | none | none (no writer); all 0 |
| mail | live->deleted `delete_probe` | none | none | none (no writer); all 0 |
| mail | live->delivered `delivered` | none | none | seen: log `mail_activity.py:153`; 7d 339, all 2210 |
| mail | none->live `reply` | mail.pml M2 | none | none (no writer); all 0 |
| mail | none->live `send_or_queue` | mail.pml M1 | partial: `server/test_mail_activity_980.py::test_emit_send_writes_sender_live_and_recipient_unread` (calls the emitter, not the command) | seen: log `mail_activity.py:59`; 7d 419, all 3115 |
| mail | none->unread `send_or_queue` | mail.pml M1 | partial: `server/test_mail_activity_980.py::test_emit_send_writes_sender_live_and_recipient_unread` (calls the emitter, not the command) | seen: log `mail_activity.py:75`; 7d 477, all 6823 |
| mail | none->unread `add_recipient` | mail.pml M7 | none | none (no writer); all 0 |
| mail | unread->answered `answered` | mail.pml M2 | none | seen: log `mail_activity.py:189`; 7d 269, all 2257 |
| mail | unread->handled `thread_read` | mail.pml M4 | none | none (no writer); all 0 |
| mail | unread->handled `mark` | mail.pml M3 | none | seen: log `mail_activity.py:135`; 7d 237, all 2936 |
| mail | unread->removed `remove_recipient` | mail.pml M8 | none | none (no writer); all 0 |
| mail | unread->unread `preview` | none | none | none (no writer); all 0 |
| todo | any->retired `retire` | todo.pml T12 | none | seen: log `sql/sp_todo.sql:437`; 7d 38, all 42 |
| todo | any->same `rename` | none | yes: `records/test_todo_rename_926.py::test_one_timeline_row_with_old_new_who_why` | seen: log `sql/sp_todo.sql:648`; 7d 0, all 1 |
| todo | any->same `note` | todo.pml T14 | none | none (no writer); all 0 |
| todo | claimed->claimed `take_over` | todo.pml T6 | yes: `records/test_lane_b_moves_080.py::test_folding_moves_rebuilds_status_volunteer_and_hold` | seen: log `todo_activity.py:151`; 7d 2, all 11 |
| todo | claimed->open `unclaim` | todo.pml T7 | yes: `records/test_lane_b_moves_080.py::test_concurrent_card_writes_keep_the_chain` | seen: log `todo_activity.py:206`; 7d 1, all 25 |
| todo | claimed->shipped `pass_ship` | todo.pml T8 | partial: `server/test_todo_activity_982.py::test_emit_flow_and_score_ages` (calls the emitter, not the command) | seen: log `todo_activity.py:224`; 7d 119, all 415 |
| todo | done->shipped `pass_back` | todo.pml T10 | none | logged, 0 rows: log, never seen: `todo_activity.py:275`; 7d 0, all 0 |
| todo | live->deleted `delete_probe` | none | none | none (no writer); all 0 |
| todo | none->open `create` | todo.pml T1 | partial: `server/test_todo_activity_982.py::test_emit_flow_and_score_ages` (calls the emitter, not the command) | seen: log `todo_activity.py:106`; 7d 121, all 748 |
| todo | none->parked `create_parked` | todo.pml T2 | none | seen: log `todo_activity.py:93`; 7d 9, all 121 |
| todo | open->claimed `claim` | todo.pml T4 | partial: `server/test_todo_activity_982.py::test_emit_flow_and_score_ages` (calls the emitter, not the command) | seen: log `todo_activity.py:164`; 7d 111, all 399 |
| todo | open->claimed `assign` | todo.pml T5 | yes: `records/test_doing_only_tw_1207.py::test_assign_writes_one_assign_transition` | seen: log `todo_activity.py:188`; 7d 24, all 149 |
| todo | parked->open `unpark` | todo.pml T3 | none | seen: log `todo_activity.py:124`; 7d 7, all 12 |
| todo | retired->prior `reclaim` | todo.pml T13 | none | logged, 0 rows: log, never seen: `sql/sp_todo.sql:473`; 7d 0, all 0 |
| todo | shipped->claimed `pass_back` | todo.pml T11 | none | seen: log `todo_activity.py:275`; 7d 0, all 1 |
| todo | shipped->done `pass_done` | todo.pml T9 | partial: `server/test_todo_activity_982.py::test_emit_flow_and_score_ages` (calls the emitter, not the command) | seen: log `todo_activity.py:242`; 7d 116, all 732 |
| todo | shipped->open `pass_back` | todo.pml T11 | none | seen: log `todo_activity.py:275`; 7d 0, all 2 |
| hold | any->refused `hold_refuse` | holds.pml refusals_logged, drop_refusals_logged | yes: `records/test_hold_key_1267.py::test_same_desk_second_take_is_refused` | seen: log `hold_activity.py:183`; 7d 66, all 80 |
| hold | any->same `hold_peek` | none | none | none (no writer); all 0 |
| hold | free->held `hold_grant` | doing.pml H2; holds.pml one_owner, keep | partial: `records/test_hold_key_1267.py::test_take_returns_key_and_stores_only_its_hash` (from not asserted) | seen: log `sql/sp_hold.sql:141`; 7d 124, all 435 |
| hold | held->expired `hold_expire` | none | none (no writer, so a test cannot reach it; test_refuse_wait_acquire_contention_and_force names it) | none (no writer); all 0 |
| hold | held->free `hold_force` | doing.pml H5; holds.pml dead_frees (reset path only) | yes: `records/test_doing_only_tw_1207.py::test_an_admin_reset_of_another_desk_frees_its_holds_with_by` | seen: log `hold_activity.py:147`; 7d 25, all 63 |
| hold | held->free `hold_drop` | doing.pml H4; holds.pml keep | yes: `records/test_doing_only_tw_1207.py::test_an_admin_reset_of_another_desk_frees_its_holds_with_by` | seen: log `hold_activity.py:115`; 7d 129, all 757 |
| hold | held->held `hold_refresh` | doing.pml H3 | yes: `records/test_hold_key_1267.py::test_handoff_spends_the_key_and_mints_a_new_one` | seen: log `sql/sp_hold.sql:134`; 7d 0, all 67 |
| hold | no_row->held `hold_grant` | doing.pml H1; holds.pml one_owner, keep | partial: `records/test_hold_key_1267.py::test_take_returns_key_and_stores_only_its_hash` (from not asserted) | seen: log `sql/sp_hold.sql:141`; 7d 41, all 420 |
| hold | refused->held `hold_wait_acquire` | none | none (no writer, so a test cannot reach it; test_refuse_wait_acquire_contention_and_force names it) | none (no writer); all 0 |
| doing | active->active `doing_newer` | doing.pml D4-D6 model the removed --doing path | none | none (no writer); all 0 |
| doing | active->active `tw_call` | none | yes: `server/test_tw_call_1223.py::test_a_tagged_call_runs_as_the_desk_and_is_recorded_on_its_run` | seen: log `records/doing.py:597`; 7d 135, all 186 |
| doing | active->failed `tw_failed` | none | yes: `server/test_tw_stale_sweep_1090.py::test_r1_reconcile_closes_unlisted_keeps_listed_ignores_unknown` | seen: log `records/doing.py:395`; 7d 266, all 810 |
| doing | active->finished `tw_finished` | none | partial: `server/test_tw_event_transitions_970.py::test_recipe_one_start_one_exit` (reason only) | seen: log `records/doing.py:394`; 7d 524, all 2990 |
| doing | active->finished `finish_drop` | doing.pml D9 | none | none (no writer); all 0 |
| doing | active->finished `finish_reply` | none | none | none (no writer); all 0 |
| doing | active->finished `finish_pass` | doing.pml D8 | none | none (no writer); all 0 |
| doing | active->stale `tw_stale` | none | none | logged, 0 rows: log, never seen: `records/doing.py:134`; 7d 0, all 0 |
| doing | active->waiting `tw_wait` | none | yes: `server/test_tw_event_transitions_970.py::test_birth_then_later_event_has_one_task_and_no_birth_edge` | seen: log `records/doing.py:392`; 7d 0, all 1 |
| doing | active->waiting `doing_wait` | doing.pml D4-D6 model the removed --doing path | none | none (no writer); all 0 |
| doing | any->cleared `clear` | doing.pml D10 | none | logged, 0 rows: log, never seen: `sql/sp_doing.sql:85`; 7d 0, all 0 |
| doing | connected->seated `disconnect` | doing.pml D3 | partial: `server/test_connect_activity_1028.py::test_emit_connect_disconnect_session_and_startup` (calls the emitter, not the command) | seen: log `connect_activity.py:141`; 7d 8, all 4183 |
| doing | idle->active `doing_put` | doing.pml D4-D6 model the removed --doing path | none | none (no writer); all 0 |
| doing | idle->active `tw_start` | none | yes: `server/test_tw_event_transitions_970.py::test_birth_then_later_event_has_one_task_and_no_birth_edge` | seen: log `records/doing.py:391`; 7d 791, all 3801 |
| doing | no_seat->seated `join` | doing.pml D1 | none | none (no writer); all 0 |
| doing | seated->connected `connect` | doing.pml D2 | partial: `server/test_connect_activity_1028.py::test_emit_connect_disconnect_session_and_startup` (calls the emitter, not the command) | seen: log `connect_activity.py:114`; 7d 32, all 4232 |
| doing | seated->reset `reset_seat` | doing.pml D11 | none | none (no writer); all 0 |
| doing | waiting->active `tw_resume` | none | yes: `server/test_tw_event_transitions_970.py::test_replayed_stall_and_resume_are_noops_but_later_hops_still_write` | seen: log `records/doing.py:393`; 7d 0, all 1 |
| doing | waiting->failed `tw_failed` | none | none | logged, 0 rows: log, never seen: `records/doing.py:395`; 7d 0, all 0 |
| doing | waiting->finished `tw_finished` | none | none | logged, 0 rows: log, never seen: `records/doing.py:394`; 7d 0, all 0 |
| doing | waiting->stale `tw_stale` | none | none | logged, 0 rows: log, never seen: `records/doing.py:134`; 7d 0, all 0 |
| doing | waiting->waiting `tw_call` | none | none | logged, 0 rows: log, never seen: `records/doing.py:597`; 7d 0, all 0 |
| doing | waiting->waiting `wait_cycle` | none | none | none (no writer); all 0 |
| wake | any->coalesced `wake_coalesce` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | any->sitting `wake_sit` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | any->skipped `wake_skip` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | error->retry_armed `wake_retry` | wake.pml path model; no step id for this edge | yes: `server/test_wake_rows_1111.py::test_post_desk_retryable_fail_writes_retry_armed` | seen: log `wake/fail_retry.py`; 7d 0, all 1 |
| wake | error->taken `wake_deliver` | wake.pml path model; no step id for this edge | none | seen: log `sql/sp_cmd.sql:425`; 7d 10, all 44 |
| wake | fail->retry_armed `wake_retry` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | idle->push_pending `wake_queue` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | lease_live->cleared `clear` | wake.pml path model; no step id for this edge | none | seen: log `wake_lease.py:133`; 7d 1, all 1 |
| wake | lease_live->done `wake_done` | wake.pml no_dup_done, no_stale_done | yes: `server/test_wake_lease_record_1140.py::test_one_wake_records_ring_and_done_and_row_stays_taken` | seen: log `wake_lease.py:131`; 7d 339, all 1161 |
| wake | lease_live->expired `wake_expire` | wake.pml path model; no step id for this edge | none | seen: log `wake_lease.py:132`; 7d 122, all 231 |
| wake | lease_live->idle `wake_sitting` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | lease_live->idle `wake_stale` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | lease_live->trail `wake_trail` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | left->ring `wake_ring` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | missed->error `wake_fail` | wake.pml path model; no step id for this edge | partial: `server/test_wake_rows_1111.py::test_post_desk_http_fail_writes_wake_fail` (from in missed or queued) | seen: log `wake/fail_retry.py`; 7d 12, all 52 |
| wake | missed->sent `wake_sent` | wake.pml path model; no step id for this edge | partial: `server/test_wake_owed_real_1098.py::test_sitting_delivered_queued_then_sent_no_owed` (from-state not pinned) | seen: log `sql/sp_cmd.sql:398-407`; 7d 0, all 314 |
| wake | missed->taken `wake_deliver` | wake.pml path model; no step id for this edge | partial: `server/test_wake_owed_real_1098.py::test_room_copy_not_sitting_stays_queued_then_taken` (from-state not pinned) | seen: log `sql/sp_cmd.sql:425`; 7d 706, all 4808 |
| wake | none->queued `wake_queue` | wake.pml path model; no step id for this edge | yes: `server/test_wake_rows_1111.py::test_mail_wake_put_fills_cause_and_edge_desk` | seen: log `sql/sp_push.sql:76`; 7d 850, all 8140 |
| wake | none->unread_owed `wake_owed` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | push_pending->drained `wake_deliver` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | push_pending->lease_live `wake_fail` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | push_pending->lease_live `wake_sent` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | queued->error `wake_fail` | wake.pml path model; no step id for this edge | partial: `server/test_wake_rows_1111.py::test_post_desk_http_fail_writes_wake_fail` (from in missed or queued) | logged, 0 rows: log, never seen: `wake/fail_retry.py`; 7d 0, all 0 |
| wake | queued->missed `wake_owed` | wake.pml path model; no step id for this edge | yes: `server/test_wake_rows_1111.py::test_mail_wake_put_fills_cause_and_edge_desk` | seen: log `sql/sp_cmd.sql:382`; 7d 725, all 5734 |
| wake | queued->sent `wake_sent` | wake.pml path model; no step id for this edge | yes: `server/test_wake_owed_real_1098.py::test_sitting_delivered_queued_then_sent_no_owed` | seen: log `sql/sp_cmd.sql:398-407`, `sql/sp_push.sql:77-85`; 7d 85, all 855 |
| wake | queued->taken `wake_deliver` | wake.pml path model; no step id for this edge | yes: `server/test_wake_owed_real_1098.py::test_room_copy_not_sitting_stays_queued_then_taken` | seen: log `sql/sp_cmd.sql:425`; 7d 42, all 1044 |
| wake | retry_armed->drained `wake_drain` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | retry_armed->idle `wake_drain` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | ring->lease_live `wake_sent` | wake.pml path model; no step id for this edge | yes: `server/test_wake_lease_record_1140.py::test_one_wake_records_ring_and_done_and_row_stays_taken` | seen: log `wake_lease.py:89`; 7d 469, all 1409 |
| wake | sent->missed `wake_owed` | wake.pml path model; no step id for this edge | yes: `server/test_wake_owed_real_1098.py::test_note_drop_put_back_still_sent_to_missed` | logged, 0 rows: log, never seen: `sql/sp_cmd.sql:382`; 7d 0, all 0 |
| wake | sent->taken `wake_deliver` | wake.pml path model; no step id for this edge | partial: `server/test_wake_owed_real_1098.py::test_room_copy_not_sitting_stays_queued_then_taken` (from-state not pinned) | seen: log `sql/sp_cmd.sql:425`; 7d 85, all 1169 |
| wake | sitting->left `wake_leave` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | unread_owed->lease_live `wake_sent` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | unread_owed->lease_live `wake_fail` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| wake | unread_owed->lost_unread `wake_lost` | wake.pml path model; no step id for this edge | none | none (no writer); all 0 |
| score | any->refused `score_refuse` | none | none | none (no writer); all 0 |
| score | defined->live `score_point` | score.pml S3 | none | none (no writer); all 0 |
| score | defined->retired `score_retire` | score.pml S5 | none | none (no writer); all 0 |
| score | live->live `score_retarget` | score.pml S4 | none | none (no writer); all 0 |
| score | live->live `score_point` | score.pml S3 | yes: `server/test_tw_score_1098.py::test_exit_zero_live_to_live_finished` | seen: log `records/doing.py:504`; 7d 1580, all 7562 |
| score | live->retired `score_retire` | score.pml S5 | none | none (no writer); all 0 |
| score | none->defined `score_define` | score.pml S2 | none | none (no writer); all 0 |
| score | none->live `score_point` | score.pml S1 | yes: `server/test_tw_score_1098.py::test_start_writes_score_none_to_live` | seen: log `records/doing.py:504`; 7d 1, all 10 |
| score | retired->defined `score_revive` | score.pml S6 | none | none (no writer); all 0 |
| score | retired->live `score_revive` | score.pml S6 | none | none (no writer); all 0 |

### States with no edge

| Type | State | SPIN | Test | Instrumented |
|---|---|---|---|---|
| tw | refused with no sitting connect | none | none | none (reply only) |
| tw | refused past the task cap | none | partial: `server/test_tw_call_1223.py::test_a_call_past_the_task_cap_is_a_loud_refusal` (body not traced) | none (reply only) |
| tw | match / overflow / retry | none | none | none |
| tw | lost (wrapper died) | none | partial: `client/test_tw_reconcile_1090.py::test_dead_wrapper_is_a_lost_crash_after_drain` (client unit) | partial: ends as `tw_failed` or `tw_stale` (doing rows above) |
| tw | nested run (parent link) | none | partial: `server/test_tw_run_tree_1239.py` (file) | none (row field only) |
| connect | no seat | none | none | none |
| connect | seated offline / connected | doing.pml D2, D3 | partial: `server/test_connect_activity_1028.py` (emitter only) | seen: doing `connect` / `disconnect` rows above |
| connect | busy (second session refused) | partial: wake.pml REFUSE switch | partial: `server/test_ws_connect_refuse.py::test_ws_refuse_reason_fits_the_close_frame` (close frame, no row) | none (card 1453) |
| connect | superseded by `--take` | partial: wake.pml SESSIONS=2 | partial: `client/test_connect_busy_834.py` (file) | none (card 1453) |
| connect | reachable by wake (webhook armed) | partial: wake.pml | none | none (seat row only) |
| connect | reset | holds.pml RESET; doing.pml D11 | yes: `records/test_doing_only_tw_1207.py::test_an_admin_reset_of_another_desk_frees_its_holds_with_by` | partial: hold frees logged; the reset itself writes no row |
| connect | retired / reclaimed | name.pml N1, N2 | yes: `records/test_beta_name_trust_868.py::test_retired_name_not_reused_and_reclaim_same_id` | none (name row flag only) |
| label | live / attached / detached / ordered / deleted | none | partial: `records/test_label_mail_fanout_sql_639.py`, `records/test_label_ord_196.py` (files) | none (no label transition type) |
| tree | placed / removed | none | yes: `records/test_tree_ref_706.py::test_attach_and_detach_by_name` | none (no tree transition type) |
| tree | read / trashed / restored | none | partial: `install/test_name_trash_roster_gate_938.py` (static SP text) | none |
| roster | live / member / empty | none | yes: `records/test_add_remove_265.py::test_roster_on_mail_expands_to_members_now` | none (no roster transition type) |
| roster | seeds (Office, Admin) | name.pml N3, N4 | yes: `records/test_sec_reserved_rename_722.py::test_sql_rename_admin_roster_refused` | none |
| roster | trashed / retired | name.pml N1 | partial: `install/test_name_trash_roster_gate_938.py` (static) | none |
| score | trend (read-time state) | none | partial: `server/test_score_series_288.py::test_shape_one_score_under_1kb_with_trend_and_gap` (unit) | none (card 1455) |
| wake | stale done / rolled up | partial: wake.pml no_stale_done | none | none (cards 1452, 1456) |

### Hidden states

| Hidden state | SPIN | Test | Instrumented |
|---|---|---|---|
| A second claim on the same card | todo.pml ASSIGN_LOCKED | yes: `records/test_claim_lock_867.py::test_a_second_claim_waits_on_the_row_lock_and_is_refused` | none (a refused claim writes no row) |
| Two opens of the same letter | mail.pml OPEN_LOCKED | yes: `records/test_lane_b_moves_080.py::test_a_reopen_keeps_the_first_open_and_one_receipt` | partial: one receipt row |
| Two takes of the same hold | holds.pml one_owner, mutex | yes: `records/test_hold_key_1267.py::test_n_process_take_has_one_winner` | seen: `hold_refuse` 7d 66 |
| Two replace-body writes | activity_history.pml (design model) | partial: `records/test_body_replace_1133.py` (file) | none |
| Unpark attaches, then dies (1461) | none | none | none |
| Applied, but the caller sees a failure (1462) | none | none | none |
| Emit after commit is dropped (1463) | partial: doing.pml FINISH_SPLIT mutant | none | none: row-vs-log query below finds 21 holds |
| Parent connect dies, tw runs stay live | none | yes: `server/test_tw_stale_sweep_1090.py::test_r1_reconcile_closes_unlisted_keeps_listed_ignores_unknown` | partial: `tw_stale` never seen; 1 active run, on a live seat |
| Parent connect dies, holds stay held | partial: holds.pml dead_frees needs RESET | none | none: 5 holds held by a down seat |
| Parent connect dies, cards stay claimed | none | none | none: 126 claimed cards on a down seat |
| Half-open socket | none | none | none |
| Client retry with no dedup key (1269) | none | none | none |
| Wake edge written with a copied from-state | none | none | seen: 1 off-edge row |
| Replace-body un-reads a handled letter | none | none | none |

## Alternative paths (writes that skip `mill_transition_put`)

`mill_transition_put` checks `transition_edge` (`sql/sp_transition.sql:38-46`), and the Python `put` checks `ALLOWED_TRANSITIONS` first. `tools/bypass_scan.py` scans only the wake and todo protocols. Its report has 2 findings, both allowed (`sp_mail.sql` in `mill_mail_delete`). Holds, mail, score, doing, name and seat are not scanned.

| Path | Code | Intended | Logged |
|---|---|---|---|
| Wake `INSERT ... SELECT` copies `wake.state` as the from-state, with no edge check | `sql/sp_cmd.sql:381`, `:398`, `:424`; `sql/sp_push.sql:75`, `:117`; `sql/sp_mail.sql:349` | yes | yes, but the edge is not checked. Production has 1 off-edge row (wake retry_armed->taken `wake_deliver`, 2026-11-13 21:26 UTC). |
| Edge table drift | `install/migrate.py:1816` and others: `INSERT IGNORE INTO transition_edge`. The card-1207 path deletes doing name-event edges (`install/migrate.py:2804`). Nothing prunes an edge that left the allowed list. | yes | The office has 113 edges and the code has 111. 2 stale edges remain: lease_live->expire `wake_expire` and lease_live->idle `wake_done`. |
| Literal inserts for hold free and doing clear | `sql/sp_hold.sql:223`; `sql/sp_doing.sql:85` | yes | yes; both edges are allowed |
| Hold drop and desk release | `sql/sp_hold.sql:190` (writes `hold_drop` in the SP); `mill_hold_release_desk` (free transition) | yes | yes |
| Keyless release of another desk's hold | `sql/sp_hold.sql:306` writes no row. `emit_hold_release` (`server/api/mill/rpc.py:3074`) runs after commit and may fail without an error. | yes | soft-fail (card 1463) |
| Retire frees holds | `sql/sp_beta_name.sql:203` (after the free transition) | yes | yes |
| Replace-body un-reads a handled letter | `server/mail_push.py:272` `UPDATE mail_to SET opened = NULL` in its own commit | yes | **no**; no edge, no row |
| Wake expire roll-up | card 1456 | yes | **no**; production has 84 wake rows with no transition, 7 of them in 7d |
| Wake state set in Python | `server/wake/fail_retry.py` (error, retry_armed), each followed by `put` | yes | yes, in a second statement |
| Migration backfill | `install/migrate.py:2824`, `:2897` | yes | backfill rows |
| Wall and system score points | `mill_wall_event` (`sql/sp_score.sql:653`); `score_system.py`; `score_tick.py` | yes | no transition (card 1454) |
| Card delete (`mill_todo_delete`) | probe only | yes | no transition (T15) |
| Client | no direct DB writes; the hold key is minted on the client | n/a | n/a |

Row and log drift in production (all states, read-only):

- 21 holds are free, but their newest log row is `hold_grant`. 7 of them changed in 7d, and the newest is 2026-11-29 21:56 UTC. In each one, `hold.updated` equals the grant stamp and `activity` shows a drop by the holder. The cause is not known; the keyless release path above is one candidate.
- 2 holds are held, but their newest log row is `hold_drop`. 138 holds have no log row (all created from 2026-10-05 to 2026-10-30).
- Todo status against the newest log row: 65 cards differ, all from before 2026-11-14 and none in 7d.
- Parent connect gone: 5 holds and 126 claimed cards belong to desks whose seat is down. 1 tw run is still active, on a live seat.
