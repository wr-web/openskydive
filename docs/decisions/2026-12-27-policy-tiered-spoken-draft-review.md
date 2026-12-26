# Tier spoken draft review by execution policy

- **Date:** 2026-12-27
- **Status:** Accepted
- **Supersedes:** Parts of D096, D099, D156, and D157 in [`../DECISIONS.md`](../DECISIONS.md) for non-strict policies (`balanced`, `permissive`, `off`)

## Context and evidence

Users running OpenSkydive under the default `balanced` ("Go ahead") policy reported that spoken commands frequently fell into an unsent draft box during hands-free use on macOS and Windows. Two separate gates were conflated:

1. Execution-layer [`SafetyPolicy`](../../openskydive/safety.py) (`guide`, `strict`, `balanced`, `permissive`, `off`) governs whether proposed desktop actions require confirmation.
2. Input-layer spoken-draft holds (`SpeechCapture`, `shouldAutoSendSpokenDraft`, `onSpeechResume`, overlapping file uploads, and post-handoff `requireReview`) forced transcripts into an unsent draft regardless of the selected execution policy—even under `balanced`, `permissive`, or `off`.

The original strict holds were introduced for small-model synthetic voice replays (preventing mid-sentence pauses or interrupted fragments from firing standalone actions), but on everyday `balanced` desktops they created sticky drafts, silenced subsequent hands-free commands after any interruption or 550 ms pause, and required manual keyboard intervention.

## Decision and trade-offs

Tier input-layer spoken-draft review by the effective execution policy (`status.policy ?? settings.policy`), failing safe to strict review when the policy is omitted or unknown:

- **`strict` and `guide` (or omitted/unknown):** Retain all existing spoken-draft review boundaries: interrupted turns stay drafts, `reviewSession` holds subsequent split finals, file pauses between 550 ms and 900 ms mark the recording review-only, overlapping file uploads hold the newer recording, daemon pre-input handoffs lock the next final in the same idle session, and any existing draft blocks auto-send.
- **`balanced`, `permissive`, and `off`:**
  - Always discard stale or cross-session transcripts (`disposition === "discard"`).
  - Always honor the explicit `voice_auto_send = false` toggle.
  - Always protect manually typed or manually edited drafts: spoken input neither auto-sends over them nor overwrites them.
  - Do not force drafts on 550–900 ms file pauses, overlapping file uploads, daemon pre-input handoffs, sticky `reviewSession`, or unedited voice drafts.
  - Still cancel an active turn immediately on speech onset. Once the session is `idle` (or matches the original `waiting_user` prompt), auto-send the new transcript directly; if the previous task is still active (`running`, `waiting_confirmation`, or `paused`) when the final arrives, keep it as an unedited draft rather than racing active execution or mouse takeover.
  - Keep manual stream-close late flushes (`>= STREAM_AUTO_SEND_MS`), existing `"Draft kept."` manual/edited draft protection, and task-revision binding from [`2026-12-27-bind-step-speech-to-task-revisions.md`](2026-12-27-bind-step-speech-to-task-revisions.md) intact across all policies.
  - Rely on execution-layer `SafetyPolicy` to confirm or block sensitive desktop actions.

We also keep a strong reference to active `SpeechSynthesisUtterance` instances with a >1000 ms `!speaking && !pending` recovery check so dropped TTS callbacks cannot permanently disable `quietInterrupt`, and avoid resetting `resumedWav` mid-recording across idle session transitions in `strict` mode.

**Trade-off:** Under `balanced`, `permissive`, and `off`, an ASR split after a pause or a post-interruption fragment can start a fresh turn without an input-layer draft pause; users who want strict pre-planning transcript review can select `strict`, `guide`, or turn off `voice_auto_send`.

**Rejected alternative:** Removing input-layer draft holds across all policies would drop the existing strict-mode safety guarantees exercised by `strict` HUD tests and cautious users.

## Migration and rollback

- **Config compatibility:** No new persisted setting or schema migration is required; existing configurations keep their saved `policy` and `voice_auto_send` values.
- **Disable / stricter behavior:** Set `policy` to `strict` or `guide`, or disable `voice_auto_send` in Settings to review every transcript before submission.
- **Rollback:** Revert this commit in git to restore policy-independent draft holds.
