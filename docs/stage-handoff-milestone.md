# Stage handoff and recovery milestone

Make the next stage eligible only after a separate reviewer accepts the previous stage and the controller verifies the handoff for the same project and goal.

- A valid handoff makes the dependent stage eligible and repeated requests produce at most one dispatch.
- A missing, changed, or unrelated handoff leaves the dependent stage waiting and reports the reason.
- A cancelled goal or stage cannot resume. After a restart, reconcile in-flight records before allowing an explicit recovery.
- Keep the executor result, independent review, and usage observations separate. Display unreported usage as unknown.

Validate the controller with isolated fixtures for acceptance, stale evidence, duplicate requests, cancellation, and restart recovery. Run an end-to-end collaboration check once the selected execution providers are available. OpenCode can review transition and replay behavior. WorkBuddy can check the operator wording and handoff steps. The controller owner verifies both outputs against the recorded acceptance criteria.

This milestone proposal accompanies the Windows desktop preview. Its criteria describe the intended behavior and the evidence required to mark it complete.

## Operator behavior verified in the controller

| Situation | Expected operator behavior |
| --- | --- |
| An accepted prerequisite has a missing or stale handoff | The dependent stage remains pending. Review and regenerate the handoff against the current evidence before requesting dispatch again. |
| Two dispatch requests arrive concurrently | Only one claim succeeds. Use the existing stage record to see which task was claimed. |
| The panel restarts while a dispatch is unresolved | Inspect the original record before explicitly requeuing a stage marked recovery pending. |
| Cancellation is already recorded | The cancelled stage stays terminal across synchronization and recovery. |

OpenCode reviewed the design. WorkBuddy reviewed the operator descriptions. The controller owner checked the final descriptions against four isolated tests. These tests cover the controller paths. Live provider-to-provider stage dispatch remains an open acceptance item.
