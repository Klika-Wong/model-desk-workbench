# Stage handoff and recovery milestone

## Scope and acceptance ownership

The milestone covers accepted stage outputs, replay protection, cancellation, and
explicit recovery. The repository contains two controller paths:

- [StageController](../应用/协作核心/stage_controller.py) implements the original
  goal/stage handoff protocol used by the legacy stage panels.
- The current V6 task interface uses [RunManager](../应用/协作核心/v6_runner.py)
  and the [V6 interface contract](../应用/协作核心/v6_contract.md). Its recovery
  operations and state names must be checked against that contract.

Execution success produces `submitted`, not `accepted`. Review the deliverables
against the task's criteria before recording controller acceptance. Independent
review is a workflow requirement: StageController's `reviewer` label alone does
not prove that a different actor performed the review. V6's read-only model
review records a verdict, but final stage acceptance remains an explicit user
action.

Keep execution output, review findings, acceptance, and usage observations
separate. Unreported usage remains unknown; a fixture's supplied usage values
are not measured provider usage.

## StageController acceptance criteria

Each row has a reproducible check in
[test_stage_controller.py](../应用/协作核心/test_stage_controller.py),
class `TestStageController`.

| Situation | Required result and operator action | Existing test |
| --- | --- | --- |
| The prerequisite has only finished execution | The dependent stage stays `waiting` until the prerequisite is `accepted`. | `test_upstream_acceptance_gate` |
| An accepted prerequisite's artifact changes | Dispatch is refused, the dependent stage is persisted as `waiting`, and its active dispatch ID is cleared. Restore the accepted bytes, then explicitly `reverify_and_unlock`; changed deliverables need a new reviewed submission, not a replacement hash on the old acceptance. | `test_stale_handoff_keeps_downstream_waiting` |
| A handoff belongs to another project or goal | Verification fails. Use the handoff for this project, goal, and prerequisite stage. | `test_cross_project_and_cross_goal_handoff_rejected` |
| Concurrent requests target one stage | At most one dispatch claim wins. Other callers inspect the recorded dispatch instead of starting another execution. | `test_concurrent_duplicate_dispatch_single_winner` |
| The same request is replayed after failure | Reusing the same project/goal/stage/request identity cannot create another dispatch. An intentional retry uses a fresh request ID. | `test_request_id_idempotency_blocks_replay` |
| A reviewed submission is returned | Keep its output and usage; dispatch rework under a fresh request ID. A late completion from the old dispatch cannot overwrite the new attempt. | `test_returned_submission_keeps_output_and_requires_a_fresh_request` |
| A stage is cancelled | The cancelled stage stays terminal. Dispatch and recovery cannot revive it; create new work if needed. | `test_cancelled_stage_is_irreversible_terminal_state` |
| Restart reconciliation finds an unresolved `in_flight` dispatch | Mark it `pending_recovery` without sending another request. Inspect the original dispatch and executor state before `requeue_from_recovery` with an operator note. | `test_restart_recovery_prevents_silent_redispatch` |

`verify_handoff` also checks missing handoffs, the goal/stage binding, the handoff
digest, and artifact availability. Those individual negative cases are not all
exercised by the tests named above. The concurrency test uses four threads in
one process; it does not establish provider-side exactly-once execution.

`test_end_to_end_two_stage_auto_continue` checks a two-stage controller flow
with local runner functions and an acceptance callback. The executor names in
that fixture do not represent live OpenCode or WorkBuddy calls.

## V6 operator behavior

Use these rules for the current desktop task interface. In particular, the
StageController rule that cancellation is irreversible does not describe V6's
explicit recovery operation.

The test names below refer to class `V6BackendTests` in
[test_v6_backend.py](../应用/协作核心/test_v6_backend.py).

| Situation | V6 behavior and operator action | Existing test |
| --- | --- | --- |
| A prerequisite is submitted or rejected | All dependencies must be `accepted` before a stage becomes `ready`. With `auto_start`, acceptance can start the next ready stage. | `test_single_and_three_stage_dag_stream_and_unique_ledger`, `test_rejected_upstream_never_unlocks_downstream` |
| A create request is repeated | The same project-local `submission_id` and payload return the existing run without starting it twice; a changed payload using that ID is rejected. | `test_submission_replay_is_project_local_and_never_restarts` |
| A model review passes, then files change | The review does not itself accept the stage. A stale review or `expected_snapshot` blocks acceptance; refresh the Diff and review the current bytes before confirming. | `test_auto_worktree_diff_sha_review_and_explicit_merge`, `test_stale_review_and_retry_cleanup_after_merge` |
| Execution has an unknown result or the application reopens an interrupted run | Use `pending_recovery`; reopening alone never resends the request. Inspect the original call and available evidence. | `test_unknown_result_never_replays_and_restart_recovers` |
| Verified artifacts survive an interrupted call | `recover(action="submit")` validates this attempt's dispatch receipt and artifacts, then returns to `submitted` without a new model call or automatic acceptance. Missing artifacts or mismatches with recorded original-artifact or recovery-snapshot hashes are refused. | `test_unknown_result_recovery_checks_artifacts_without_replaying`, `test_failed_call_may_submit_only_its_original_artifact` |
| A stage needs explicit re-execution | `recover(action="retry")` requires the current `expected_attempt` and nonempty `notes`, archives the old attempt, and advances the attempt counter. Stale or in-flight retry requests are rejected. Confirm an unresolved native turn with its matching `confirmed_turn_id` before retrying. | `test_retry_rejects_inflight_and_stale_attempt_without_extra_calls`, `test_rework_preserves_worktree_history_feedback_and_accepted_upstream`; native-turn coverage is linked below. |
| The run was cancelled | Ordinary start and late completion must not revive it. Explicit recovery may resume eligible work after its checks; a never-dispatched stage cannot submit an unrelated existing file as evidence. Cancellation acknowledgement does not prove the provider has stopped. | `test_cancel_blocks_late_completion`, `test_cancelled_run_recovers_stage_and_unstarted_dependents`, `test_cancelled_before_dispatch_cannot_submit_an_existing_file` |
| Recovery would reuse a closed/missing worktree or overwrite completed downstream work | Refuse in-place recovery and create a new task. | `test_recovery_rejects_closed_missing_workspace_and_completed_descendants` |

V6 review/acceptance evidence and the legacy StageController handoff are
different records. A legacy controller test is not evidence that the V6
dispatcher revalidates every accepted upstream artifact before each dispatch.

The submission replay test exercises one project; it does not demonstrate
cross-project reuse isolation. Matching `confirmed_turn_id` is covered by
`DispatchLifecycle.test_native_implementation_retry_requires_the_matching_interrupted_turn`
in [test_d01_dispatch_lifecycle.py](../应用/协作核心/test_d01_dispatch_lifecycle.py).

For an unknown result without a recorded output hash, recovery can accept
artifacts that differ from the pre-dispatch baseline. That check establishes a
change, not who produced it. The operator must still verify provenance before
accepting the recovered submission.

## Reproduce the offline checks

From the repository root, after preparing the Python environment described in
the [README](../README.md):

```powershell
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_stage_controller.py -v
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_v6_backend.py -v
.runtime/venv/Scripts/python.exe -X utf8 -m unittest discover -s 应用/协作核心 -p test_d01_dispatch_lifecycle.py -k matching_interrupted_turn -v
```

These suites use temporary projects and controlled executors. Record the source
commit, interpreter/platform, exact commands, pass/fail/skip counts, and
independent review findings with the PR. A successful offline run establishes
only the assertions in those tests.

## Completion evidence still required

Live provider-to-provider stage dispatch remains an open acceptance item.
Before marking the full milestone complete, retain a reproducible run with:

1. The controller path, project, goal/run, stage, request/attempt, and actual
   provider/model identifiers.
2. The original execution result, reviewed artifact snapshot, independent
   reviewer findings, and explicit controller acceptance.
3. Evidence that the dependent stage receives the accepted handoff, plus the
   dispatch records for repeated requests, cancellation, and restart recovery.
4. Provider-reported usage where available, with unknown values kept unknown.

Any edits made after review require a fresh review of the changed evidence
before acceptance. An earlier review statement without its source revision,
test command, and result is not a reproducible acceptance record.
