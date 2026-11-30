# Stage handoff and recovery milestone

Make the next stage eligible only after a separate reviewer accepts the previous stage and the controller verifies the handoff for the same project and goal.

- A valid handoff makes the dependent stage eligible and repeated requests produce at most one dispatch.
- A missing, changed, or unrelated handoff leaves the dependent stage waiting and reports the reason.
- A cancelled goal or stage cannot resume. After a restart, reconcile in-flight records before allowing an explicit recovery.
- Keep the executor result, independent review, and usage observations separate. Display unreported usage as unknown.

Validate the controller with isolated fixtures for acceptance, stale evidence, duplicate requests, cancellation, and restart recovery. Run an end-to-end collaboration check once the selected execution providers are available. OpenCode can review transition and replay behavior. WorkBuddy can check the operator wording and handoff steps. The controller owner verifies both outputs against the recorded acceptance criteria.

This milestone proposal accompanies the Windows desktop preview. Its criteria describe the intended behavior and the evidence required to mark it complete.
