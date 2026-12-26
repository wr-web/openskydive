# Bind Step speech to the current task revision

- **Date** 2026-12-27
- **Status** Accepted

## Context and evidence

On both Direct and Step gateway paths, a question reply advanced the task from revision 0 to 1. After a mouse takeover, the HUD still sent revision 0 and the daemon ignored a new spoken stop. In the reverse case, a delayed speech onset could cancel the next question in the same session because the daemon checked only the connection revision and session ID.

## Decision and trade-offs

Publish the current task revision in state updates, including corrections, pauses and resumes. The Step HUD sends the existing `reply_revision` field on `speech_interrupt` as well as spoken answers and scoped stops. The daemon compares that integer with the current task revision before acting. The connection `revision` and session ID still identify the connection and task. The HUD reports a completed stop from the daemon's `stopped` event and surfaces a rejected scoped stop as an error.

A session-only check cannot distinguish two instructions in one task. Applying every delayed stop to the newest instruction would cancel unrelated work. Matching revisions avoids that race at the cost of rejecting speech recorded before a correction. The manual Stop control remains available.

## Migration and rollback

Deploy the HUD and daemon together. For speech interruptions and scoped voice stops, an omitted `reply_revision` matches only the initial task revision, zero. After a correction, clients that omit it must upgrade or use manual Stop. Existing unscoped stop commands and continuous media ownership are unchanged. This reuses existing message types and does not change the model action protocol, configuration or media destinations.

To roll back, restore the previous HUD and daemon together. This restores the older session-only onset check and the risk of missed stops after a correction.
