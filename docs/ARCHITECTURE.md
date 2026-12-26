# Architecture v1 — one desktop controller, two inference drivers

**A. Turn-based inference** is the default. The direct API and step gateway share a task loop with **B. Continuous sessions**, an opt-in local streaming experiment. The desktop resolves the preset and audio destination before connecting. The older task-bound Realtime connection remains available for compatibility. See the [capability matrix](ROUTES.md) and [decisions D032–D034](DECISIONS.md).

The [Windows portable build and the macOS app](RELEASE.md) run the same desktop shell and controller from a verified bundle. Unless the user explicitly selects a Python executable, the packaged shell starts its bundled interpreter and stops if that file is missing. Source launches retain their existing environment lookup. The shell resolves the [interface language](../desktop/README.md#interface-language) before it opens a window. Translation happens only in the client. The daemon and gateway send codes and English text.

## 1. How the model consumes input

| | A. Turn-based inference | B. Continuous sessions |
| --- | --- | --- |
| Inference trigger | Request a turn after text or a complete recording is available. | Process incoming media immediately. Request one proposal only for a complete instruction and a fresh observation. |
| Speech | Keyboard and final transcripts share a text path. A step gateway can also receive a whole clip. | Select native PCM, streaming recognition on the policy gateway, a separate streaming recognizer, or keyboard only. |
| Shortcuts | L0 handles matching text. Other instructions go to the model. | L0 requires text. It cannot infer commands from raw PCM. |
| Frames | Observe on demand and again after acting. | Capture changes and heartbeats independently of the goal. Pin each proposal to one observation. |
| Status | Direct and step support independent transcription. Step adds gateway ASR and whole-clip Omni. | Experimental on local Omni, qwen-stream and [Holo on vLLM or SGLang](VLLM.md). Incremental audio prefill is available on local Omni. |

```mermaid
flowchart TB
  UI["Desktop settings, HUD, web console or CLI"] --> Plan["Resolve connection and audio destination"]
  Plan --> A["A. Turn-based inference"]
  Plan --> B["B. Continuous sessions · experimental"]
  A --> Text["Keyboard or final transcript"]
  A --> Clip["Explicit whole clip"]
  Text --> Command{"Allowed local command?"}
  Command -->|Yes| Proposal["One proposal"]
  Command -->|No| Frame["Observe and bind the instruction revision"]
  Clip --> Frame
  Frame -->|Direct text and image| HTTP["Vision API"]
  Frame -->|Gateway| Step["Step gateway and model adapter"]
  HTTP --> Proposal
  Step --> Proposal
  B --> Live["Frame stream plus negotiated speech or text"]
  Live --> Prefill["Bounded model prefill"]
  Prefill -->|Complete goal and pinned observation| Proposal
  Proposal --> Gate["Check scope, permissions, confirmation, takeover and target"]
  Gate -->|Read only| Preview["Annotate or answer"]
  Gate -->|Allowed| Runtime["Dispatch once through the platform runtime"]
  Gate -->|Rejected or interrupted| Stop["Stop, ask or observe again"]
  Runtime -->|Next turn in A| Frame
  UI -->|Correction or stop| Gate
```

Choose the model, engine, hosting location, speech recognizer, input protocol, action encoding, cache strategy, and observation permissions independently. The same Qwen-VL model can run directly or behind a gateway. vLLM, SGLang, Whisper, and tool calls all use the shared execution loop. The fast model proposes one step. An optional slower planner may decompose goals. For now, the controller returns ambiguous tasks to the user. Automated planning is part of [milestone M3](ROADMAP.md).

SGLang shares only derived model capabilities within overlapping non-clip sessions of a single adapter. Required audio clips probe independently once per task. A service that reuses a port after the previous sessions close cannot inherit an earlier deployment's audio rejection or coordinate system ([D110](DECISIONS.md#d110--2026-12-22--scope-sglang-capability-detection-to-active-sessions)).

## 2. Turn-based implementation

**Reviewing a previous connection.** [D114](DECISIONS.md#d114--2026-12-22--review-a-connection-before-importing-old-settings)
keeps migration separate from ordinary saves. Only the active service fields
reach the former local preview (`openskydive/settings_import.py`, retired). It uses the same
validator and connection resolver as Save. Neither selecting a file nor
previewing it connects to a model, enables input or writes files. The
five-minute approval is single-use and tied to both the in-memory settings
and their on-disk contents. Saving any draft invalidates the previous preview.
An approved import uses keyboard input. Re-select speech and any required
credentials explicitly. Existing voice-only profiles remain available through
ordinary configuration. Inactive credentials stay bound to their endpoints.

The private backup `config.before-import.json` lives beside `config.json`
in `OPENSKYDIVE_HOME` (by default `~/.openskydive`). It contains the previous
file verbatim, including any saved keys, or `{}` for the original defaults
when the file was absent. A subsequent approved import replaces the backup.
To roll back, stop the daemon, replace `config.json` with the backup and
restart. Keep both files private. A session-only daemon does not import.

**Response handling.** [D115](DECISIONS.md#d115--2026-12-22--require-a-successful-response-before-accepting-model-or-speech-content)
requires a successful HTTP status before parsing any direct proposal or
whole-clip transcript. A redirect never authorizes a new recipient. The
[shared response parser](../openskydive/providers/transcription.py) checks
the gateway acknowledgement, rejects contradictory status or malformed
text, and caps the reply at 1 MiB. A direct Whisper service can also return
an explicit plain-text transcript. The client keeps any failure separate
from empty speech. Gemini generation uses the same API key header as its
model list. HTTP error bodies stay out of desktop diagnostics.

The local faster-whisper adapter [checks the decoded signal](DECISIONS.md#d169--2026-12-23--suppress-constant-audio-before-local-whisper-inference)
before inference. Constant 16 kHz mono samples yield an empty
transcript. A failed decode yields an error. This check leaves changing
signals to the recognizer and cannot distinguish noise from speech.
The [local file decoders](DECISIONS.md#d170--2026-12-23--decode-local-files-within-a-pcm-sample-budget)
limit mono output to 7,864,320 samples at 16 kHz in addition to the
gateway's 15 MiB upload limit. A longer file fails with HTTP 413.
Whisper uses its PyAV dependency for other encodings, including WebM.
The application never follows media references out of the upload.
On [explicit Mandarin commands](DECISIONS.md#d171--2026-12-23--scope-local-mandarin-vocabulary-to-sustained-speech)
the local adapter can choose a vocabulary prompt using speech duration
before decoding the complete utterance. It receives no window context
or task references. Prompt selection cannot skip a confirmation.

The [shared WebSocket client policy](../openskydive/websocket.py)
applies to gateway, speech, provider and replay connections. Reject
redirects before sending a second request and close interrupted
handshakes. Configure a proxy's final endpoint explicitly. See
[D130](DECISIONS.md#d130--2026-12-23--keep-streaming-connections-on-the-selected-endpoint).

The [legacy DeepSeek adapter](DECISIONS.md#d131--2026-12-23--require-vision-on-the-legacy-deepseek-desktop-adapter)
always includes the observed frame when negotiating response options.
Use typed instructions or final transcripts. Raw audio is unsupported.
SGLang discovery, warmup, inference and remote point refinement must
also return successful HTTP responses at the selected service.

| Stage | Implementation | Responsibility |
| --- | --- | --- |
| 1. Configure | [Settings](../desktop/src/settings/SettingsApp.tsx), [connection form](../desktop/src/settings/ConnectionForm.tsx), [presets](../desktop/src/shared/connection.ts) | Switch drafts without connecting or saving. Submit only active modules and show the first recipient and optional review endpoint. |
| 2. Resolve | [Settings model](../openskydive/config.py), [routing](../openskydive/routing.py), [daemon](../openskydive/server.py), [CLI](../openskydive/cli.py) | Derive `ConnectionPlan` from effective fields without storing driver or preset names. Reject route and permission changes during a task. Use `connection_revision` to reject stale forms and misdirected recordings. |
| 3. Read input | [HUD](../desktop/src/hud/HudApp.tsx), [client](../desktop/src/shared/client.ts), [ASR](../openskydive/gateway/stt.py) | Choose one recipient per recording. Keep voice provenance separate from raw audio. Partial text cannot trigger ordinary actions. Never redirect failed input to another service. |
| 4. Manage the task | [AgentEngine](../openskydive/agent.py), [task scope](../openskydive/client/scope.py), [local commands](../openskydive/local_commands.py) | Own revisions, budgets, cancellation, and a single action sequence. Check L0 actions centrally. Enforce read-only targeting and single-entry limits on the client. |
| 5. Observe and request | [Turn and GatewayTurns](../openskydive/client/turns.py), [PlanContext](../openskydive/providers/base.py), [GatewayClient](../openskydive/client/gateway_client.py) | `_run_turns` controls capture, observation, and scheduling. Direct calls use a provider. Gateway calls send the selected frame and request. Window identity and dispatch flags stay on the client. |
| 6. Decode | [Providers](../openskydive/providers/), [registry](../openskydive/gateway/adapters.py), [gateway](../openskydive/gateway/server.py) | Convert tools, JSON, and Compact to canonical proposals. The server selects a supported model and decoder. It cannot approve input. |
| 7. Execute and report | [Grounding](../openskydive/grounding.py), [policy](../openskydive/safety.py), [runtimes](../openskydive/backends/) | `_handle_plan` checks scope, risk, takeover, and target before executing, rejecting, or asking. `action.result` records dispatch. Optional safety monitor defaults to `off` ([D179](DECISIONS.md#d179--2026-12-24--remove-post-model-uiapixel-blockers-slim-taskscope-and-disconnect-dead-acceleration-hooks)). |
| 8. Evaluate | [Store](../openskydive/store.py), [optional recorder](../openskydive/client/recorder.py), [virtual desktop verifier](../benchmarks/turn_smoke.py), [application trials](EVALUATION.md#windows-application-trials) | Separate receipts, termination, and verification. Hide expected answers and checks from the model. Runtime code has no training-directory dependency. |

### A single turn

1. Establish the task scope. When enabled, L0 can handle a standalone command or an enabled editor macro with a checked destination. A request that specifies an icon or combines a launch with a search goes to the planner. During A tasks with L0 enabled, only explicit arrow guidance can supersede an active goal locally. If a macro partially executes and fails, stop instead of repeating the sequence through a model. Send whole clips only to audio-capable step gateways. Without text the client cannot infer read-only intent from wording. Select Guide before speaking if you need annotations only.
2. Bind the observation to the current `revision`, image, screen size, window, and history. In `vision_only` mode, disable L0, native launchers, and control assistance. Keep internal runtime state out of the decision path. Discard frames captured across a correction. Store the actual gateway frame sequence or direct local sequence in `obs_seq`.
3. Dispatch at most one state-changing model action per observation, including legacy Realtime. Discard subsequent proposals from that observation, including `done`, and observe again ([D105](DECISIONS.md#d105--2026-12-22--retire-every-proposal-after-an-input-on-one-observation)). Stop, corrections, and takeover invalidate old proposals and pending confirmations. Recheck the window, size and positioned pointer target before dispatch, even without a confirmation. The browser refreshes its cached image for this local comparison ([D107](DECISIONS.md#d107--2026-12-22--recheck-pointer-targets-before-ordinary-input)). These checks cannot detect every scene change. The Windows worker rechecks task ownership, revision, observation and screen size between low-level input events. Cancellation drains the worker so an in-flight hold can release before control returns. An event already inside a system call may still have an effect ([D135](DECISIONS.md#d135--2026-12-23--interrupt-windows-actions-between-input-events)).
   The runtime releases its own held keys and buttons at handoff, stop, correction, questions, confirmations and task boundaries. Failed cleanup blocks a completion message and new work until cleanup succeeds. This hook leaves annotations in place ([D136](DECISIONS.md#d136--2026-12-23--release-owned-input-at-handoff-and-task-boundaries)).
   The isolated browser checks task lifetime, navigation generation and the permitted origin between input calls. A shortcut includes already held modifiers. The adapter never sends cleanup input to a different origin ([D137](DECISIONS.md#d137--2026-12-23--check-the-isolated-page-between-browser-input-calls)).
   The observation token binds the viewport to the current main-frame navigation. Even a same-URL reload retires the old proposal and frame cache. A fresh screenshot must complete within the new navigation before the stream can supply observations again ([D143](DECISIONS.md#d143--2026-12-23--pin-isolated-browser-observations-across-navigation)).
4. For an explicit single-target annotation, display one marker or ask for clarification. Empty completion is an error. Location questions can still receive text answers. For selection-only tasks, block recognized deletion and external-send risks. After dispatching a recognized single text entry, allow only review, clarification, or termination. End an assisted Windows single-click request on its first dispatch receipt and leave the effect unverified. See [safety limits](SAFETY.md).
5. Keep overall `verification=unknown` separate from local `text_verification` and `control_verification`. The test process checks final state independently. A local state check cannot certify the rest of the application.
6. A failed input receipt ends autonomous execution. With loop protection on, four consecutive identical actions within 16 px on an unchanged screen stop the task (exempting `scroll`, `wait`, `noop`, `done`, `ask`, `annotate`, and navigation/editing keys). Post-model UIA target-conflict, pixel-patch, and window-title equality gates were removed in [D179](DECISIONS.md#d179--2026-12-24--remove-post-model-uiapixel-blockers-slim-taskscope-and-disconnect-dead-acceleration-hooks).
7. A refusal ends the task as `stopped` with `action_declined` or `safety_blocked` after reporting the rejected action. Discard the rest of the proposal and close the model turn. An explicit request for a marker, clarification or a fresh observation follows the corresponding review path. Drop an unanswered question if a correction or stop arrives while publishing the waiting state. See [D129](DECISIONS.md#d129--2026-12-23--end-execution-after-rejection-or-a-safety-block).

A read-only task accepts only annotations, questions and answers. Its
instructions tell the model that a reply cannot enable input. If a strict
reply format still returns an input action, the adapter refuses it before
dispatch and the controller asks once more with a fresh observation. A second
refusal ends the task as `stopped` with `guide_only` when the Guide policy
applies, or `read_only_task` when the wording of the request does. The HUD
explains how to allow actions. A tier cascade does not count the refusal as a
service failure. Pixel adapters turn the input into an annotation instead.

With loop protection enabled, the controller also compares a read-only
marker to those shown in this revision on the same window and screen size.
A repeated shape within three pixels of the same endpoints stops the task.
Text markers also compare their text. A correction clears the comparison.
This check follows grounding and precedes dispatch. It grants no permission
to change the application ([D123](DECISIONS.md#d123--2026-12-23--stop-repeated-read-only-markers-and-check-virtual-icon-requests)).

[D109](DECISIONS.md#d109--2026-12-22--bind-single-selection-and-checkbox-requests-to-the-intended-state) restricts explicit single-file selections and named checkbox state changes to one proposed click. The [local state check](../openskydive/client/control_state.py) accepts English and Mandarin commands. Assisted Windows turns require a complete inventory, a unique name and pattern, the observed identity and a matching hit. The client verifies an existing match without operating the control. After a permitted click, it compares the requested state with a fresh read of that same control. Only a match can finish locally. Keep this evidence out of model history unless sharing is enabled. Visual-only turns use no control tree and cannot claim local control verification.

[D132](DECISIONS.md#d132--2026-12-23--preserve-explicit-control-constraints-in-final-transcripts) keeps this restriction across punctuation before a no-submit or no-open clause. If a constrained final transcript cannot be bound to one state, A stops before observation. The HUD offers the original transcript for editing and keeps the next fragment in a draft. The controller never guesses a filename or an intended click from a damaged verb.

[D134](DECISIONS.md#d134--2026-12-23--bind-a-spoken-file-selection-to-a-verified-point-or-an-explicit-review) requires review when a spoken single-item selection on a real desktop lacks a local inventory. Show the requested name and actual click coordinates. Bind approval to the active request, then recheck the target. A conflicting or incomplete inventory still denies dispatch. Keyboard and verified local selections do not incur this review.

[D146](DECISIONS.md#d146--2026-12-23--separate-unverified-desktop-control-claims-from-completion)
keeps a model's completion claim separate from desktop control proof.
After one click for an explicit named state, the real desktop controller
hands back an unknown state if local readback is unavailable. A fresh
screenshot and the user's earlier permission to click cannot identify
the final selection. The independent evaluator still records the actual
application effect and any false model claim.

For a single named selection on Holo Step,
[D149](DECISIONS.md#d149--2026-12-23--reject-conflicting-holo-row-labels-and-read-selected-text-without-the-goal)
requires agreement with the proposed label before localization. After
one matching click receipt the adapter reads the highlighted name on a
fresh image without the reference text. This is a model check only.
The client rules above still apply if the model returns a match.

[D150](DECISIONS.md#d150--2026-12-23--enlarge-small-holo-step-frames-for-named-row-localization)
uses a 1.5× full-frame image only for that initial point request on small
frames. Keep both edges in 128–1024 and the source area at or below
524,288 pixels. The model still returns absolute normalized coordinates
over the same view. The original observation drives change detection.

On A, [D147](DECISIONS.md#d147--2026-12-23--propose-an-exact-foreground-state-locally-with-native-activation-enabled)
allows a local proposal when both L0 and Windows native activation are
enabled. An explicit name and desired state must match one enabled
control in a complete foreground snapshot. The client takes a local
observation, checks the point and runs the shared policy, confirmation,
dispatch and readback. It opens no model turn and has no model fallback.
The separate ASR route is unchanged. This differs from the local launch
shortcut, which needs no frame.

For each [local Notepad step](DECISIONS.md#d164--2026-12-23--verify-two-local-notepad-steps-with-a-fresh-observation),
the observation pins the native selection and inspects only the focused
editor. It spends at most the combined tree and focus read budget on
that initial UIA query. A second focus check just before dispatch keeps
its own 450 ms limit. Both reads must identify the same editable range.
A timeout ends the turn without a write or a fallback to the model.

Under [D148](DECISIONS.md#d148--2026-12-23--choose-a-guarded-pointer-before-activating-classic-windows-list-items)
the local snapshot marks classic Win32 list items and those without a
framework ID for pointer dispatch only. Their UIA selection pattern is
still useful for state checks. The client chooses one method before any
input and never retries a timed-out native action. A provider can apply a
previously issued action after a caller timeout.

After a click, [D168](DECISIONS.md#d168--2026-12-23--budget-one-bounded-state-read-after-a-windows-click)
gives the existing read-only state check up to 350 ms. Discard a
result delivered after the deadline or a change of owner. This cannot
extend a pre-dispatch check or authorize another input.

[D072](DECISIONS.md#d072--2026-12-17--make-command-routing-observable) separates shortcut selection from task restrictions. With L0 off, initial commands and guidance skip the local command router. The client still enforces withdrawals, read-only requests, single entries, explicit key sequences, task scope, and destination checks. A stopped or protected task can end before inference. The protected document exception below always requires approval. A verb in a control title cannot authorize keyboard input. A relative location in an open request does not require a matching launch label. The latest user correction remains authoritative after the gateway drains its send queue.

The local event history distinguishes `tier` with `L0`, the selected `observation.planner`, and the first parsed `model_proposal` in each revision. The daemon status keeps the current `planner` and `first_proposal` so the HUD can display them after a reconnect or a long task. A new task or correction clears the previous selection. Planner selection alone does not show that a service returned an action. A proposal can still be rejected locally. The route and proposal diagnostics contain no additional screenshot, target name or user text.

An assisted Windows single click can describe a position, such as the first result, or explicitly require an accessible name. Quoted, explicitly named and clarified targets keep the [D058](DECISIONS.md#d058--2026-12-17--bind-a-single-named-click-to-the-users-target) checks. If such a name cannot be verified against the snapshot, an otherwise allowed real click needs confirmation. An ordinary visual description does not require an accessible name. A simple request to play an open 2048 board limits proposed input to one unmodified direction key at a time. The model chooses the key from the image. A second conflict stops the attempt.

**Speech replay.** The local SenseVoice recognizer keeps inverse text
normalization on by default. [D087](DECISIONS.md#d087--2026-12-22--separate-speech-formatting-from-segmentation-in-local-trials)
allows an operator to disable it for a comparison at recognizer startup.
Independent ASR still supplies the sole transcript. Neither a known task
nor its reference spelling may fill gaps in that transcript.

At the default 450 ms idle endpoint, SenseVoice can hold a possible
checkbox or no-submit clause until 1,000 ms of silence. This changes how
long it listens. No partial text is used as a command. If speech resumes,
decode the full waveform once and reject a changed target or unrelated
continuation. Active speech retains the 330 ms endpoint. See
[D095](DECISIONS.md#d095--2026-12-22--hold-a-possible-form-constraint-before-an-idle-endpoint).

**Reviewing a final transcript.** Before an A Direct or Step observation,
the [dictation parser](../openskydive/client/dictation.py) can identify one
Notepad edit or an English named-field entry. An ambiguous literal becomes
an editable `voice_text` request. Keep the original transcript in session
history. Give the planner a quoted value with the original target and
operation only after explicit review. The client checks the actual action
sequence against the confirmed value and normal safety policy. The form
path permits one left click on the named field followed by one exact entry.
On Windows, reject conflicting local controls and compare the verified
edit control's identity with the focused destination before typing.
Without that evidence, confirm the point and focused field separately.
The latter still requires stable keyboard focus. Image-only operation
does not enable UI Automation to establish a match.
Whole clips, Guide, keyboard input and B do not use this parser.
See [D094](DECISIONS.md#d094--2026-12-22--review-uncertain-dictation-before-a-planning).
For append and whole-document replacement, a damaged editor name or an
incomplete operation can trigger handoff even if the foreground provides
no contradictory evidence. The broad recognition pattern can only stop a
turn. Only an exact command can establish a document edit
([D133](DECISIONS.md#d133--2026-12-23--stop-on-an-unbound-spoken-document-edit)).
The same detection-only check covers Traditional Chinese edit verbs,
unbound selection and no-submit commands. After a fragment, unclear
destination or ambiguous edit the listening HUD holds the following final
for review. No control name or literal is transliterated
([D153](DECISIONS.md#d153--2026-12-23--withhold-unbound-spoken-edits-and-selections-across-script-variants)).
A spoken noun phrase ending in the active Notepad destination can
indicate a lost verb. A damaged Chinese document noun can leave the
operation intact. Both [detection patterns](DECISIONS.md#d158--2026-12-23--withhold-a-damaged-document-operation-before-planning)
may withhold an edit. Neither supplies the missing words.

If an assisted check cannot locate a spoken control, or Step or Direct
abstains before input, the HUD can offer the unchanged request for
manual correction. The [optional display range](DECISIONS.md#d154--2026-12-23--offer-a-draft-on-pre-input-spoken-target-abstention)
highlights the original name only on an explicit edit. It comes from a
unique substring of the user's words. The controller never substitutes
a model or application label. The next final stays a draft. Failed or
uncertain input never gets a retry button.

An [early speech handoff](DECISIONS.md#d161--2026-12-23--bind-early-speech-corrections-to-their-original-request)
must carry the current session and a pre-input marker. For a rejected
editor name the controller can select that substring in the original
command for manual correction. The HUD checks the notice, task and
revision again on edit. Loading a draft neither submits nor approves it.
For assisted A with an identified foreground Notepad and a single
rejected editor name, an [explicit draft button](DECISIONS.md#d167--2026-12-23--let-users-name-notepad-in-a-rejected-speech-draft)
lets the user name Notepad. Offer it only if the proposed draft parses
as one reviewable instruction. The typed change stays in the HUD until
submitted as a new voice request. Recheck the destination on submission.

If another utterance starts during a file transcription, A discards
the earlier reply and holds the new transcript as a draft, including
on the first idle connection. This preserves a possible continuation
without joining replies. A no-submit clause alone or an unclear field
after that clause cannot start general planning
([D156](DECISIONS.md#d156--2026-12-23--hold-superseding-file-transcripts-and-incomplete-form-constraints)).

The [A file endpoint](DECISIONS.md#d157--2026-12-23--preserve-a-mid-command-pause-on-a-file-transcription)
waits 900 ms of silence. If speech resumes after 550 ms in the same
recording, the complete transcript is a draft even with auto-send on.
The local interrupt detector still requires sustained activity. A
manual stop exports the current utterance immediately. Streaming ASR,
model clips and native continuous input keep their own timing.

The [isolated HUD evaluation](DECISIONS.md#d159--2026-12-23--exercise-an-unchanged-hud-draft-on-isolated-fixtures)
submits one intact draft through the renderer and daemon to a private
fixture. It cannot answer a confirmation. The draft-only speech check
continues to prohibit task submission. Both use synthetic audio inputs.

In [draft-only file replay](DECISIONS.md#d155--2026-12-23--measure-file-transcription-after-hud-endpoint-detection)
the built HUD uses the same utterance boundary and upload route as a
live file-transcription session. The test daemon observes the WAV in
memory. Only the evaluator compares its signal to the source, after
the HTTP response. A virtual desktop and disabled submission separate
this check from application trials.

**Holo Step review.** After a successful click on a single named checkbox,
the visual adapter can classify the current state. After a short literal
entry, a separate question can read the visible value of a named field or
the characters at the Notepad caret. [D088](DECISIONS.md#d088--2026-12-22--read-a-visible-result-before-proposing-completion)
keeps the requested value out of that question. Compare locally and exactly.
Only a completion proposal or a clarification can follow. A visual answer
cannot supply another input or replace independent evaluation.

### Direct response boundaries

The HTTP tool adapter buffers a bounded function call until the response completes. The [Codex CLI adapter](ROUTES.md#direct-codex-cli-experimental) uses the same validator for its final structured message and waits for a successful turn. Both require one action. Extra calls, duplicate fields and malformed suffixes fail before input. Only the client can supply an execution receipt. A new turn uses the actual receipt or identifies its absence.

A direct Codex task owns an ephemeral thread in a reusable process. Changes to instructions, corrections or allowed actions start a new thread. Interruption cancels the producer once and waits for cleanup before reuse. A broken startup exchange retires the process. The CLI receives no desktop tools or approval authority. The controller rechecks the original foreground identity before dispatch, including when the backend only exposes an opaque handle.

### Flash desktop turns on A Direct

[D063](DECISIONS.md#d063--2026-12-17--add-an-opt-in-flash-desktop-turn) originally added a stateless Flash codec (`openskydive/providers/flash.py`, retired in favor of standard `compact`/`normalized` direct formats). One request carries a single current image, the task, corrections and up to ten action kinds with bounded feedback. It uses JSON object output and buffers the complete response. Private reasoning, native IDs, past target numbers, application receipts and previous images never enter the next request. The optional safety monitor and confirmations still run separately.

Under [D069](DECISIONS.md#d069--2026-12-17--give-flash-bounded-action-feedback), recent key actions distinguish a small set of navigation shortcuts, including address-bar focus and Enter. The summary omits arbitrary keys, typed text, control labels and coordinates. Browser guidance uses the visible focus and the latest instruction to separate entry from submission. With UI settling enabled, real vision-only turns can report a change detected between two frames. They exclude control state and backend details. An unchanged screen after typing or pressing a key is inconclusive. Automatic thinking gives fresh guidance one initial boost. Other ambiguity and error signals remain independent.

For assisted Windows observations the client can clip the foreground rectangle to the primary screen. Simple corner or toolbar targets can use a native crop before resizing. Uncertain geometry, desktop tasks, corrections and failed observations use the whole screen. Vision-only and virtual requests always use the full image. Encode a JPEG of at most 2,560 pixels wide with a target area of 1.68 megapixels. Convert inclusive 0–1000 image coordinates directly to native pixels with one offset and one rounding per axis. Project both ends of a drag. Recheck the window and local target pixels before dispatch.

With [consented hints](#5-actions-controls-and-execution), project only centers inside the image. Encoding overlaps the optional hit tests. Omit the table if they exceed 160 ms. This deadline does not shorten local safety checks. If local binding is also enabled, unique controls can get temporary numbers. A single-click description with no unique local name match receives the consented hints without numbers so the model supplies a visual point. Only a matching number from the current observation can select a click or a marker. Any accompanying coordinates, stale number or mismatched identity reject the proposal. The controller retains named-target checks, read-only and confirmation rules. Neither numbers nor `refine` extend `actions.v2`.

A visual proposal can request the configured local Holo locator for a labeled coordinate click or circle. A verified local control takes priority. Reject a correction outside the observed image. Skip local Holo for an explicit taskbar activation. If a real click would move more than 10% of the current view on either axis, discard the refinement and require review of the original point. A stricter existing rule still applies. After a click, report a verified toggle or selection separately from pixel change or an unknown effect. Suppress replay of uncertain input. The next step can use low-effort thinking on ambiguous tasks and after failures. Inspect `flash_turn` timings and outcome signals as described in [evaluation](EVALUATION.md#flash-desktop-comparison).

### Long turns and literal directions

The local Omni decoder releases a Compact line only at a line break or a model stop. A token limit can split a coordinate or an entry. An unfinished tail, an invalid reply or a failed conversion stops the turn with a non-retryable `invalid_action`. Previously delivered actions may have taken effect. Check the result before retrying. The adapter never returns the malformed text in this diagnostic.

Direct and Step allow one fresh observation per task after an invalid normalized JSON envelope. The adapter buffers the complete object and reports a bounded diagnostic before emitting any action. Step carries this diagnostic in the existing `invalid_action` error. The client checks the revision, remaining steps, token budget and absence of dispatch before requesting another observation. It drops stale frames and adds a format reminder. A second malformed reply stops the task. Invalid coordinates and provider failures do not qualify.

On official Flash, fields belonging to another action qualify for this same retry. An explicit generation limit on Flash JSON also discards the entire proposal, even when the prefix parses. Automatic thinking switches off for that retry. Missing finish signals, refusals and content filters stay terminal.

### Invalidation and identity

Approval on a live desktop or isolated browser requires the current
visible request ID and an explicit boolean. Generic speech and text
replies cannot stand in for that decision. A monitor can escalate a
local review to a block. Agreement preserves the local category and
explanation. Headless automatic approval on live targets is limited
to a single ordinary strict-policy check
([D145](DECISIONS.md#d145--2026-12-23--bind-positive-confirmation-to-a-visible-live-request)).

A reply is bound to the prompt visible before asynchronous handling
begins. For a [transcribed full-document Notepad replacement](DECISIONS.md#d090--2026-12-22--bind-spoken-document-replacement-to-explicit-approval),
show the literal and ask before Ctrl+A. Retain the document identity
locally and check it again before selection and writing. A correction or
takeover invalidates the prepared range. See [safety limits](SAFETY.md).

The HUD enables input after receiving the current control socket's
snapshot of the route, revision and task state. A disconnect invalidates
all three. Early hotkeys cannot start capture or queue an action.
Emergency stop remains available ([D140](DECISIONS.md#d140--2026-12-23--wait-for-the-current-daemon-snapshot-before-enabling-hud-input)).

When the HUD detects new speech during A execution or confirmation, it
sends `speech_interrupt` with the active session ID and connection revision
over the control socket. The daemon checks the listening client and
invalidates the old turn before awaiting gateway cleanup. The recognizer
can finish the interruption, but its transcript stays in the input box
until cleared or resubmitted. Further segments cannot overwrite the draft
or start a new task. Local detection and recognizer events can arrive at
different times. An endpoint with no text does not consume the next
interruption. A reply to an outstanding question must still belong
to the same waiting session. Idle auto-send checks the previous session,
including an initially empty session. Stop, microphone failure and a
connection change invalidate outstanding capture callbacks. This applies
to the desktop HUD with independent or gateway transcription. See
[D096](DECISIONS.md#d096--2026-12-22--invalidate-a-work-on-a-new-speech-onset).
When the recognizer ends the utterance first, A
[rearms local onset detection](DECISIONS.md#d162--2026-12-23--rearm-local-interruption-at-a-streaming-speech-boundary)
without interrupting audio delivery. The next phrase can interrupt an
active task even before another network event arrives.

The [quieter interruption check](DECISIONS.md#d163--2026-12-23--detect-quieter-interruptions-without-opening-a-recording)
uses local energy history while A runs or awaits confirmation.
[Waveform checks](DECISIONS.md#d172--2026-12-23--check-waveform-shape-for-quiet-cancellation)
reject steady sounds or isolated peaks before a sustained, varying
sound above background can cancel the current session. The quiet
detector stores summary statistics between callbacks. It cannot
open a recording, submit a command, alter the media destination or change
the energy threshold for ordinary capture. This check does not apply to B.

**Incomplete speech and handoff.** [D097](DECISIONS.md#d097--2026-12-22--separate-an-incomplete-instruction-from-a-clarification)
extends the bounded idle hold to an incomplete Mandarin Notepad insertion.
The combined audio must yield one complete Notepad instruction or a stop.
Missing text and conflicting destinations do not reach planning. The HUD
offers the original transcript for editing. After a missing-value handoff,
[D099](DECISIONS.md#d099--2026-12-22--review-speech-after-an-incomplete-notepad-command)
keeps possible split finals in a draft, including after the agent returns
to idle. Clear or submit the draft, restart capture or start a new task
to resume automatic submission. The HUD never joins separate finals.
Unquoted speech such as “记事本里面输入产品 ID。” uses the same review
as the formal phrasing. The caller can remove a terminal mark explicitly.
The Step controller returns to idle on Holo's stock abstention. A specific
question can still receive an answer. A HUD voice reply names the waiting
session and its task revision separately from the connection revision.
An edit supplied as that reply must be resubmitted as a new task.

[D100](DECISIONS.md#d100--2026-12-22--stop-on-missing-intent-and-verify-the-destination-of-bare-dictation)
extends review to bare dictation when an assisted Windows session identifies
the foreground Notepad. Incomplete verbs and unspecified copy-and-paste
requests hand off before observation. Holo Step abstains if it proposes
completion without an acknowledged click, key or text input.

For [Windows text review](DECISIONS.md#d101--2026-12-22--bind-windows-text-review-to-the-active-application),
the shell records the foreground HWND and PID on submission. A review may
yield from the HUD to that same visible application once. Another foreground
app cancels the transfer. The daemon separately checks the document and
caret. It can reobserve an absent foreground for 75 ms, but never retries
a conflicting observation or replays an input. Failure events contain a
bounded cause code without a title, handle, or text value.

[D103](DECISIONS.md#d103--2026-12-22--review-spoken-append-values-and-reject-unclear-edit-destinations)
also binds English append dictation to a single end-of-document move
followed by the reviewed literal. An unclear document name never selects
the current editor by similarity.

The [idle form hold](DECISIONS.md#d104--2026-12-22--preserve-an-unfinished-form-command-across-a-second-pause)
can span a no-submit constraint and an incomplete named field. A continued
final must retain the label. For a rejected checkbox with one repeated
suffix, the local recognizer can decode the same speech with a shorter
digital silence. An exact match to the full held goal plus the no-submit
constraint is required. No partial text is sent as a new command.

- The daemon's `connection_revision` protects settings and audio destinations. A route change stops existing capture. Requests issued for an old endpoint cannot use a new one.
- Emergency stop invalidates pending speech separately. The HUD cancels requests and clears its queue. The daemon uses an in-memory `voice_generation` to reject incomplete uploads and late transcripts. All connected interfaces receive the stop. Reopening the microphone does not replay old input.
- Under [D073](DECISIONS.md#d073--2026-12-17--preserve-spoken-tasks-and-literal-payloads), the HUD checks partial and final transcripts for an urgent stop separately from commands about a Cancel or Pause button. The recognizer keeps repeated direction words and avoids replacing app names in arbitrary text or dictation. Phonetic app aliases apply only to a standalone spoken launch matched by L0. The local Stop control remains available even when transcription fails.
- The [local ASR supervisor](../openskydive/client/asr.py) prepares the selected keyless loopback stream in the background on save and startup ([D064](DECISIONS.md#d064--2026-12-17--start-the-local-streaming-recognizer-with-the-client)). It verifies an existing listener or launches a [CPU speech child](../openskydive/asr_worker.py) with an empty policy registry, a private pipe and an ephemeral bearer key. A 16 kHz WebSocket handshake verifies the recognizer and VAD before capture. The HUD still uses `/ws/audio`. A failed recognizer cannot block keyboard tasks or redirect audio. Disabling the route releases the owned child. A staging test can borrow one child without modifying settings.
- Task `revision` invalidates responses after a correction. Observation `obs_seq` identifies the frame for a model request. Check these independently.
- Gateway `turn_id` and `action_id` support cancellation and deduplication. They cannot establish whether an application changed.

**Transport recovery.** [D118](DECISIONS.md#d118--2026-12-23--expire-incomplete-gateway-replays-and-detached-media)
uses the last event returned to the consumer for explicit reconnects.
Unconsumed socket reads stay eligible for ordered replay. A missing event,
future cursor, interrupted audio stream or expired session requires a new
task. The detached session's timer runs from disconnect, even if the
inference adapter continues to emit events. Switching the socket retires
its pending sends for that session. A different session on the same
connection may continue. [Loopback tests](../tests/test_gateway_recovery.py)
exercise recovery with local fixtures. Continuous media never resumes.
The controller cannot infer execution from a replayed event.

While waiting for a proposal, the existing bounded reconnect may continue
the same pending inference. Under [D119](DECISIONS.md#d119--2026-12-23--withdraw-gateway-proposals-on-lost-delivery)
a proposal already in client review has a different lifetime. The socket
reader retires it synchronously on loss, wakes any confirmation or question
and inhibits further dispatch. The controller reports `gateway_lost`.
Review the application before submitting another request. A backend call
already in progress may have taken effect.

An overflowing gateway or desktop control-event queue cannot preserve the
order of the missing messages. Discard pending events, retire any proposal
and surface one non-retryable `rate_limited` error where delivery permits.
The gateway releases that session and the client rejects automatic resume
after a local overflow. Separate lossy media progress updates cannot
authorize or cancel input.

**Optional deployment limits.** [D120](DECISIONS.md#d120--2026-12-23--bound-standalone-gateway-admission-by-resource)
keeps model session capacity separate from recognition capacity. On
`python -m openskydive gateway`, `--max-sessions N` counts sessions from
adapter startup until closure or expiry. Reattaching reuses the same
slot. `--max-audio-requests N` counts whole-file requests and open speech
streams together. Each limit is a positive integer and defaults to unset.
When a peer disconnects, the gateway owns session cleanup independently
of the request handler. Keep counting the slot until the adapter, media
and writer have been released, even if a waiting HTTP task is cancelled.
The existing health counters include startup. Authenticated excess work
gets a `rate_limited` session creation error or HTTP 429 before the backend
starts. Choose measured local limits per process and leave separate
capacity for monitoring. These are independent of GPU batch sizing.

## 3. Continuous sessions

[ContinuousTurns](../openskydive/client/continuous.py) owns the frame pump. The [agent](../openskydive/agent.py) owns task scope, approvals, corrections and dispatch for both architectures. A typed request or final transcript can withdraw an action and ask for a marker in one utterance. [Task scope](../openskydive/client/scope.py) retains the original request for display and safety checks while directing the planner to the explicit read-only replacement. A listening session may outlive several goals. No session is opened by merely saving settings. A connection test negotiates capabilities with an empty session and sends no pixels or PCM.

The [remote desktop switches](VLLM.md#remote-desktop-visibility) control OS capture visibility for one launch. [Ordinary desktop startup](../desktop/README.md#ordinary-desktop-startup) can remember visibility per checkout in an untracked file. Settings require a separate opt-in. Electron and native Windows annotations share one visibility option. See [D056](DECISIONS.md#d056--2026-12-17--remember-window-visibility-for-local-desktop-development).

On Windows the shared HUD remains visible to remote viewers. The runtime checks the window title and shell process, then masks its physical bounds locally before returning captured frames. It rejects pointer targets covered at observation or dispatch time. Move the orb away from the target and retry. Keyboard checks use foreground ownership so a normal browser page mentioning OpenSkydive can receive input. Protected settings, documents and custom blocked titles retain their guards. See [D068](DECISIONS.md#d068--2026-12-17--exclude-the-visible-desktop-controller-from-observations).

Before sending a typed task, the HUD hides the settings window without saving, releases focus and waits for the desktop to settle. The foreground guard can still reject the task. The HUD keeps blocked text for manual retry. Guide markers remain visible for their requested lifetime after success. Stop, errors, explicit clear and the next task dismiss them.

On Windows, a typed read-only request to a loopback gateway can observe with the orb in front. This includes location questions in Balanced and Guide. Keep settings, configuration files, the web console and custom protected titles out of observation. Check again after capture and discard a frame if the foreground became protected. Listening, recording, web previews, remote gateways and tasks that permit desktop input keep the stricter foreground checks. The event log reports a category without the caption. See [D055](DECISIONS.md#d055--2026-12-17--separate-local-observation-from-input-focus).

### From activation to dispatch

1. **Activate.** The HUD opens a microphone session after explicit activation. A keyboard task can open a session for that task alone. The client requests the `continuous.v1` extension of [gateway.v1](../openskydive/protocol/gateway_v1.py) with an empty task. Require `live_vision` and, for native speech, `incremental_audio`. Refuse missing capabilities and route changes.
2. **Observe.** The frame pump sends changed images and a one-second heartbeat using [vision.v1](../openskydive/protocol/vision_v1.py). It suspends during pause, confirmation, user questions and protected foreground windows. The gateway maintains an 8-slot frame ring and pins each active turn's `obs_seq` frame until inference finishes ([D181](DECISIONS.md#d181--2026-12-24--steerable-full-duplex-continuous-speech-interruption-and-pinned-frame-ring)). New continuous sessions use the current image alone. Optional temporal context includes the previous accepted action's observation when the display size matches and pixels differ. This choice never disables the frame pump.
3. **Listen.** The HUD sends native mono PCM16 at 16 kHz on `/ws`. [ContinuousInput](../openskydive/gateway/continuous.py) checks utterance number, monotonic capture time, sample offsets and final count. Duplicate bytes at an already received offset are harmless. Gaps, conflicting samples, stale requests and overflow invalidate the stream. The supported utterance length is 0.1–15 seconds. The client and gateway each reject an entirely zero-valued utterance before binding a goal. This catches digital silence. It cannot identify noise or establish intent.
4. **Transcribe when selected.** Streaming ASR instead uses `/ws/audio` with its own connection and credentials. A local speech onset calls `pause_for_speech()` to interrupt pending inference without clearing the active goal. Partials can update the HUD or stop the agent. Final speech arriving while continuous mode is active steers the current goal in place via `send_message()` and `steer_goal()`. Closing either connection revokes active continuous capture.
5. **Propose and check.** `goal.set` binds a revision and either final text or the completed native utterance. One `turn.request` binds a new frame sequence. Recoverable `ProtocolError` codes (`STALE_OBSERVATION`, `INVALID_ACTION`, `TURN_IN_PROGRESS`, or `BAD_MESSAGE` carrying a `turn_id`) keep the continuous session alive instead of disconnecting. The client checks session, revision, turn and action IDs, applies `SafetyPolicy`, and stops four consecutive unchanged repeats when the loop guard is enabled. Guide permits previews only. Every real input proposed for raw speech requires human confirmation because the client lacks a transcript to check intent.
6. **Interrupt or release.** Speech onset pauses pending inference with a generation-checked guard (`_speech_gen`) so cancellation replans cleanly without clearing the goal ([D181](DECISIONS.md#d181--2026-12-24--steerable-full-duplex-continuous-speech-interruption-and-pinned-frame-ring)). Corrections and takeover invalidate old turns and confirmations. `goal.clear` cancels outstanding work and retires the speech buffer, temporal reference and live prefix. Stop, permission loss and disconnect also close the media session. Reopening requires fresh negotiation. Continuous sessions do not participate in replay.

Desktop Step and continuous loopback clients can send frames up to 1920 pixels wide when the policy advertises that budget. The encoder respects lower negotiated and client limits. The observation retains the original screen dimensions for coordinate conversion. Step sends one frame per request. A higher image budget does not change the action protocol or the client's execution checks. See [D057](DECISIONS.md#d057--2026-12-17--keep-detail-in-local-step-requests-and-bound-keyboard-play).

On the wide CUDA prefix path the [local vision worker](../openskydive/gateway/omni_vision.py) can batch equal-length attention windows after applying rotary positions. Each window occupies its own batch entry. Indexing restores the original token order. The worker checks the first local layer against ordinary SDPA whenever the layout changes and disables the optimization on a mismatch. Global attention and unsupported model layouts keep the installed implementation.

With the wide prefix path and a 1080p budget, two changes less than 700 ms apart activate motion previews. For the next 700 ms the background worker can process a JPEG copy with a 640-pixel long edge. Its digest is computed **after** resizing. The first image, stable frames and the observation pinned for a decision retain the configured detail. The worker reports reduced processing separately. It can share verified speech features across different images. It must never reuse a different image's language prefix, even if both came from the same frame sequence.

### What the model consumes

| Engine | Before the instruction ends | During a request |
| --- | --- | --- |
| [Local Omni](../openskydive/gateway/omni_live.py) | Process the latest pending frame and refresh the current speech prefix at intervals of at least 8,000 new samples or at the endpoint. A progress event follows the completed model forward. | Bind exact ordered images and PCM by digest. Interleave the first updated image between decoder tokens on the same GPU, then space out further refreshes by at least 450 ms. Later images remain separate from the pinned proposal. |
| [qwen-stream](../openskydive/gateway/qwen_stream.py) | Encode changed frames while waiting for text. Use keyboard or streaming ASR. | Keep the newest pending frame during a serialized GPU decision. Reject stale targets. |
| [Holo on vLLM or SGLang](../openskydive/gateway/holo_visual.py) | Share the [bounded session](../openskydive/gateway/visual_session.py) with qwen-stream. Warm one image-first prefix at a time. Discard the output. | Bind the exact frame to the final text. Propose one constrained action and ground its target on the same pixels. A location request needs only grounding. Read cache counts from the selected engine when available. |
| Legacy Realtime | The compatibility connection requires a task. Initial audio can be buffered. | Provider-specific request and output streaming provide no evidence of incremental model input. |

The Qwen2.5-Omni audio tower uses noncausal attention within windows. [Prefix mode](../openskydive/gateway/omni_speech.py) recomputes the input features on each extension. In a supported layout, it compares complete 200-frame windows of those features from the start. A change in loudness can invalidate earlier windows. Reuse audio embeddings up to the first mismatch and recompute the remaining tail. Both cold and cached inference use the same window boundaries for the encoder and the decoder. This keeps low-precision rounding independent of the packet schedule. Only the same ordered images permit reuse of the corresponding language KV, including the audio start marker. Crop the provisional tail and old end marker on a private copy. A goal change discards the entire speech cache.

Unknown layouts and stateful mode recompute the full growing utterance. Identical PCM can reuse speech embeddings after the image changes. Identical images can reuse visual KV after speech changes. Discard obsolete work by generation. With verified Thinker inputs, the media prefix can go directly into the language layers once all placeholders are filled. It updates KV without projecting unused vocabulary scores. The optional wide decoder can replay one token at a time in a private CUDA scratch buffer of 2048 positions, or 4096 for a 1080p budget. It verifies three steps against eager decoding at startup. Its contents are cleared after use. Long contexts and unsupported devices use eager execution with the same weights.

`media.progress` reports completed prefill, vision and binding work separately from action events. For growing audio it distinguishes `encoder_tokens_reused` from `decoder_tokens_reused`. Exact PCM or full-prefix hits have separate flags. It never authorizes input. The [evaluation protocol](EVALUATION.md) separates media receipt, model usage, preview, dispatch and verified effect. Mid-speech proposal generation, arbitrary references to older frames, causal audio KV extension and simultaneous speech synthesis remain open research. No model output, partial transcript or silence can grant approval.

A [fully merged v4 model](V4_LOCAL.md) reads one current frame plus text history. The gateway can advertise a 1920-pixel working width to local Step and continuous clients. Remote and compatibility profiles retain the 1280-pixel ceiling. The encoder budget and KV capacity do not change the wire coordinate system. The legacy realtime adapter reuses only a successful push of the same observation.

The [dual NF4 experiment](DECISIONS.md#d059--2026-12-17--allow-two-resident-nf4-models-on-one-gpu) kept Omni in the gateway. Under [D062](DECISIONS.md#d062--2026-12-17--isolate-local-holo-in-the-desktop-daemon), the real desktop daemon (`openskydive/client/holo.py` and `openskydive/holo_worker.py`, retired) previously isolated a local Holo child worker. See [local setup and rollback](V4_LOCAL.md#optional-dual-nf4-experiment).

After an unexpected child exit, [D066](DECISIONS.md#d066--2026-12-17--recover-one-lost-holo-process) allows one delayed restart. The old observation expires without a locator result. The new worker takes only fresh requests. A configuration change or manual release cancels a pending restart. The local settings view distinguishes startup, completed lookups and the last failure using bounded diagnostics.

## 4. Planning and handoff

The former Direct tier router (`openskydive/tiers.py`, retired) previously selected the
action provider. [D125](DECISIONS.md#d125--2026-12-23--keep-cancellation-distinct-from-a-tier-timeout)
separates caller cancellation from an expired first-content budget.
Cancellation prevents fallback, even when the first service returns an
error during cleanup. Only an eligible pre-content failure can switch
services. The old stream closes and the client restores its frame
metadata before contacting the next service.

In A, the [compact adapter](../openskydive/providers/compact_adapter.py)
translates a standalone `<ESCALATE>` command into the same generic
`ask` used for Step abstention. No later command from that response
is eligible. The client returns control and distinguishes a request with
no input from an earlier input that still needs verification. Specific
questions remain interactive. See [D126](DECISIONS.md#d126--2026-12-23--turn-compact-escalation-into-a-bounded-handoff-in-a).

An embedding can still pass an ignored `clarification_planner` keyword
for backwards compatibility, but the in-process clarification planner
experiment was removed from the live runtime. Neither the daemon nor the
CLI supplies one. No remote planner is attached to this boundary without a
separate routing and consent decision.

These are **proposed internal contracts**. Published v1/v2 messages remain unchanged. A `Goal` defines verifiable success and allowed actions. The client can build simple goals such as “Open Notes” locally and request decomposition for ambiguous or cross-application work. The coordinator owns control and allows at most one pending input.

```text
Goal       (revision, goal_id, task, allowed_actions, success_condition, step_budget)
AudioChunk (session_id, first_sample, end_sample_exclusive, sample_rate, captured_at, pcm)
Observation(session_id, frame_seq, captured_at, transform_id, frame)
Evidence   (session_id, revision, observed_seq, request_id, audio_end_exclusive?, transcript_version?)
IntentCandidate(evidence, requested_effect, target)
Preview    (evidence, target)
Proposal   (evidence, goal_id, action_id, action, expected_effect)
Escalation (revision, goal_id, observed_seq, reason, redacted_evidence, remaining_budget)
Plan       (revision, goal_id, based_on_seq, next_goal, expires_at)
Verification = satisfied | progress | unchanged | contradicted | unknown
```

A native fast model may produce an `IntentCandidate` such as “mark the file on the right” without a transcript. The client intersects that intent with the authorized scope and asks for clarification or confirmation when needed. Only the client can create a `Goal`. A `Preview` can precede the goal but cannot turn directly into an action.

1. Bind each `Proposal` to its evidence. Self-hosted audio can include sample positions, hosted services have request IDs, and transcripts have versions. Check scope, pending speech, and the latest frame. “Point it out” permits only annotation, an answer, a question, or termination. “Select the file” ends with the file selected and excludes deletion.
2. The fast model proposes one action or hands off. Stop the queue on ambiguous targets, unexpected dialogs, foreground changes, corrections, ineffective repeats, or exhausted budgets. If a fresh observation can resolve stale evidence, discard the proposal and limit local retries.
3. Pause on uncertainty. If planning is authorized, send the planner only the goal, recent action results, and minimum necessary evidence. Default to redacted text. Images require separate authorization. The planner may return the next subgoal or a clarification. It cannot issue an executable coordinate sequence. Continue observing while waiting without writing.
4. Recheck goal revision, observation conditions, permission, deadline, and remaining budget when a plan arrives. Discard stale plans. Return control to the user on missing authorization, timeout, network loss, exhausted handoffs, or invalid plans. Cancellation must stop pending work in both models.
5. Use `ask` and a local pause for initial handoffs. Translate the training label `<ESCALATE>` to an internal event at the adapter. Do not send it as a new `actions.v2` action to legacy clients. New gateway semantics require capability negotiation and compatibility tests.

## 5. Actions, controls, and execution

Policy prompts describe the command grammar and coordinate space without a worked click from a desktop fixture. The shared Compact prompt is used at serving time and when building new training examples. Restart the worker after editing it so the cached system prefix matches the prompt. See [D044](DECISIONS.md#d044--2026-12-17--remove-worked-desktop-answers-from-policy-prompts).

[actions.v2](../openskydive/protocol/actions_v2.py) defines the frozen v1 gateway action set. The current [Model Output Protocol v2](protocols/model-output-v2.md) defines a strict superset as [actions.v3](../openskydive/protocol/actions_v3.py) (40 action types, covering pointer buttons/speed, held inputs, monotonic waits, confirm/review/inspect, extended annotations and ink, low-level stateful ink actions (`ink_move`/`ink_down`/`ink_up`/`stroke`/`hold`/`append`/`fill`), canvases, session control, and task-queue control). The v1 gateway transport advertises the actions.v3 schema and backend capabilities. With an explicit v2 model profile, Local Omni validates the complete response before emitting actions. The first action carries the optional joint confidence and each action carries the response length. Legacy Compact sessions retain line streaming. A model may emit a constrained Compact line such as `click 412 830 Save`. The Compact parser maps `annotate rectangle` to `rect` with two opposite corners. A circle instead uses its first point as the center. Direct providers parse JSON and tool calls at their boundary. The gateway sends canonical actions. The fast model need not generate a long explanation. An internal proposal records the frame actually used, even if a newer frame exists when the reply arrives.

### Desktop action targets

[D111](DECISIONS.md#d111--2026-12-22--enforce-single-clicks-by-button-and-count)
checks the button and count before treating a proposal as a single click.
Only one left click qualifies for native activation, a reviewed field or
a single-state request. Generic context menus and repeated clicks keep
the submitted point. The virtual desktop leaves secondary clicks inert.

Under [D092](DECISIONS.md#d092--2026-12-22--separate-ink-targets-and-held-out-confidence-calibration),
both the previous and current screenshots identify the model input. Distinct
prompts request the three phases of one pen stroke or three successive actions.
The evaluator reports first-action and whole-response matches separately.
See the [training plan](OMNI_V2_TRAINING_PLAN.md) for calibration data splits.

Under [D093](DECISIONS.md#d093--2026-12-22--carry-video-review-and-isolation-checks-through-v2-training),
video quality review checks canvas boundaries before mixing. Retain review
and sequence provenance, isolate all referenced observations, and recheck
the release manifest against the actual V2 training input before loading
model weights. Local mock-tiny smoke tests can use unbundled fixtures.
The [D106 canvas check](DECISIONS.md#d106--2026-12-22--recover-clipped-canvas-edges-and-separate-review-counts)
uses the same boundary estimator for extraction and review. Count unique
single-action candidates separately from derived sequences and approvals.

The optional [offline desktop importer](../training/video_pipeline/README.md#desktop-media)
reads explicitly supplied media, image annotations and timed actions. It keeps scene
categories separate from training domains. Observations precede input events.
Later frames serve only as evidence in local review. Visual proposals stay out
of the mixer until individually labelled. Export produces drafts subject to the
same isolation and release checks. The [batch coordinator](../training/dataflow/README.md)
can preserve the per-row scene, domain and episode from a desktop draft.
The [image isolation check](DECISIONS.md#d173--2026-12-23--compare-decoded-observations-across-training-and-evaluation)
compares both file bytes and exact decoded RGB observations across splits.
Desktop imports carry digests of source task IDs through review and mixing.
The [optional desktop grouping pass](DECISIONS.md#d174--2026-12-23--import-recorded-desktop-steps-and-review-causal-triples)
uses recorded step boundaries. It submits non-overlapping triples and remaining
singles for review. Only the initial observation and its prior context go to the
model. Intermediate frames remain local for isolation checks. The
[direct mixer](DECISIONS.md#d175--2026-12-23--keep-desktop-episodes-together-during-direct-mixing)
also excludes the whole source episode if any recorded desktop step
overlaps a holdout or loses its required evidence.
For screen-only video, [optional manual labelling](DECISIONS.md#d176--2026-12-23--offer-bounded-manual-labelling-for-unresolved-screen-changes)
retains a limited number of unresolved changes in the private review queue.
Each starts with an empty action and needs an explicit label.
The [optional description and speech export](../training/video_pipeline/README.md#descriptions-and-speech)
preserves this boundary. Rules or a local Qwen-VL classifier name the
operation. Later observations can describe a change in review only.
Descriptions and synthetic narration stay outside policy inputs. The
separate spoken-instruction preview pairs audio of the task with its
observations and one or three actions. Neither export changes v2 release
eligibility ([D177](DECISIONS.md#d177--2026-12-24--keep-action-descriptions-and-spoken-instructions-distinct)).
The runtime has no dependency on this importer.

[D076](DECISIONS.md#d076--2026-12-22--apply-the-inclusive-grid-to-desktop-action-targets) defines how to label individual desktop actions for Windows. Pair each instruction and pre-action observation with the demonstrated action. For first-party models, construct the required three-action prediction windows from consecutive steps in the same trajectory, respecting the [model output protocol](protocols/model-output-v1.md). A short or terminal sequence can end early. The controller checks each proposal against the current observation, task revision and permissions, then observes again after input.

| Model action | Required meaning |
| --- | --- |
| `click`, `double_click`, `right_click` | One gesture at `x, y`. A double click is a single gesture. A label cannot authorize input. |
| `move` | Intentional movement to `x, y`, such as hovering to open a menu. Fold incidental approach motion into the click or drag. |
| `drag` | Start at `x, y` and release at `to_x, to_y`. Require evidence for both ends. |
| `scroll` | Signed `amount` in ticks, magnitude 1–50. Positive means down on the vertical axis or right on the horizontal axis. Include both `x, y` or neither. Preserve `axis` and `fingers` as defined in [D075](DECISIONS.md#d075--2026-12-22--extend-scroll-action-with-axis-and-finger-count). |
| `type` | Insert literal `text` once. Never append an implicit Enter. |
| `key` | One key or one simultaneous chord in `keys`. A sequence needs separate observations. |
| `wait` | Delay for `duration_ms` (0–30000), then observe again. A gap between events alone cannot supply this label. |
| `ask` | Pause with a specific question in `text`. A failed demonstration alone cannot supply the question. |
| `done` | Request termination. Check the outcome independently and retain `unknown` when evidence is insufficient. |

The first eight actions generate desktop input. The last three control the turn. Keep `annotate` for explicit guidance, `open_app` for eligible launch routes and `noop` for compatibility outside this training subset. Keep failures, corrections and verification separate from action labels. No model output can grant approval or assert a dispatch receipt.

**Coordinates.** The [action protocols](protocols/README.md) use the same `norm1000` grid for model targets, `actions.v2` and control hints. Use integers **[0, 1000] inclusive** on each axis of the supplied image. The origin is top left, x increases rightward and y downward. The last pixel on each axis maps to 1000. For pixel index `p` on an axis of length `E`, encode `round(p × 1000 / (E − 1))`. A one-pixel axis uses zero. Round ties to even. Validate the declared source units before conversion. Reject invalid points and never infer units from their magnitude.

**Conversion.** Bind the image transform to the observation. Reject points in padding and undo scaling and crop offsets before projecting to the destination. Apply the same transform to both drag endpoints and each path point. Forward normalized coordinates through the gateway unchanged. Direct and gateway clients map each coordinate `n` to `round(n × (E − 1) / 1000)` in the destination view. The platform handles display scaling and monitor origins. Reobserve when the transform expires.

**Migration.** Upgrade both peers together. The schema identifier stays `openskydive.actions.v2`. Keep earlier normalized recordings and checkpoints separate, and rebuild training targets from source pixels. Include the coordinate range and image dimensions in new exports.

### Existing provider and control behavior

The [direct adapter](../openskydive/providers/openai_compat.py) uses the [declared format](ROUTES.md#formats-controls-and-migration). Pixel JSON uses the input image. Tools, normalized JSON and normalized JSON Schema all use inclusive 0–1000. The response carries its pixel frame separately from the resized input image.

On the official Flash tool route, a short preamble accompanying an explicit tool-call finish is discarded. Only one validated desktop call can produce a proposal. Competing structured content triggers the existing bounded format recovery before input, subject to the same observation, budget, correction and scope checks ([D065](DECISIONS.md#d065--2026-12-17--isolate-accompanying-prose-on-flash-desktop-tool-calls)). The optimized JSON output continues to reject tool calls.

**Windows control assistance.** Direct, Step and Continuous can attach a local [control snapshot](../openskydive/ui_elements.py) to one requested observation. The [UI Automation worker](../openskydive/backends/windows_uia.py) reads the foreground window identified by handle and process ID. It keeps up to 256 candidate controls with temporary IDs, names, roles, bounds, availability and supported state. It excludes password fields, offscreen elements and rectangles outside the physical primary monitor. The tree and handles stay off the wire. Vision-only mode skips the reader.

**Model hints.** [D060](DECISIONS.md#d060--2026-12-17--share-bounded-foreground-control-hints-by-consent) adds a separate opt-in, `share_controls`. The saved consent fingerprint covers the current direct provider, effective model and endpoint, eligible local tier or gateway address and profile. A changed destination or vision-only mode clears consent. Older files start with sharing off. A gateway operator still controls downstream routing.

The [hint filter](../openskydive/control_hints.py) requires a complete pinned snapshot and a fresh hit test at each enabled foreground control's center. It admits buttons, checkboxes, radio buttons, tabs, hyperlinks, menu items and split buttons. It limits names to 64 characters, rejects likely sensitive strings and caps the table at 48 rows and 3,072 UTF-8 bytes. Each `control_hints` row contains `[role, name, center_x, center_y]` in the canonical 0–1000 norm1000 action grid. Adapters convert centers to their input units and mark labels as untrusted user data. This optional metadata belongs to one `turn.request` or direct observation. Session setup, continuous background frames, action history, review prompts and trajectory metadata exclude the table. Hinted turns avoid retaining its text in subsequent model prefixes. The client emits a count for diagnostics. Older gateways may ignore the extension.

**Local binding.** [D071](DECISIONS.md#d071--2026-12-17--separate-click-location-from-control-names) gives ordinary foreground clicks a visual point and an optional model label. Bind a left click to one enabled, actionable hit on a complete snapshot when both the point and center are unambiguous. A tab or list item may contain a distinct child button that the client can verify independently. A different accessible name alone does not invalidate the point. A competing identified control, disabled hit or ambiguous overlap still prevents dispatch. Keep both the local target and the proposal label in safety review. A generated label cannot move a click to a neighboring control. Right clicks and double clicks keep their coordinates during binding. An unbound visual proposal keeps its point for the remaining checks and any configured visual refinement. The client checks the control under the center after policy review and confirmation and again before dispatch. Pointer dispatch remains the default. The opt-in native path supports Invoke, Toggle and SelectionItem for eligible A single clicks. Toggle and selection check state after dispatch. Invoke only acknowledges dispatch. An uncertain outcome stops the task without a second click.

**Recovery before input.** [D061](DECISIONS.md#d061--2026-12-17--bind-unique-hits-and-recover-before-dispatch) permits one automatic new proposal on the same foreground and display. Each new user revision resets that allowance under [D067](DECISIONS.md#d067--2026-12-17--keep-the-requested-surface-and-action). Reject the old proposal, send a denied receipt, discard its frame and acquire a fresh observation. The next request gets a fixed `control_feedback` reason for ambiguity, distance, mismatch, partial evidence or a changed target. It uses the normal step budget. Check the new proposal independently and require a new confirmation if the old one had already been granted. A failed identity check cannot turn into a blind click. When only the pixels changed at a previously unbound point, allow a new visual proposal after a complete observation and run the pre-dispatch checks again. Never reuse the rejected coordinates.

When an explicit named click cannot be verified and steps remain, the confirmation also offers a new observation, a read-only marker or a question about the intended name. These alternatives require the current request ID and never approve the old click. Marking and clarification invalidate the old revision. A user denial of the named click, a disabled control, changed destination or uncertain dispatch cannot trigger automatic recovery. Taskbar and editor input keep their separate rules below.

**Primary Windows taskbar.** A named point on the taskbar can use a second, local snapshot rooted at the visible taskbar owned by the shell process. An explicit single-location request may also search it when there is no foreground match. Compare whole application names after removing recognized window counts. Verify both the original foreground identity and the shell owner, then hit-test the button. Taskbar clicks stay on the pointer path. No desktop-root search, secondary taskbar or native taskbar activation is enabled.

An explicit standalone request to activate a taskbar icon permits one click. With local binding, require a unique enabled shell button. A generic browser request can match a single recognized browser. Ask which browser when several match. In pure vision, use only the instruction and image. End the single click on successful dispatch without asserting that the app opened. Multi-step goals keep their normal planning loop.

For an explicit taskbar editor activation without a write, finish as soon as the requested editor is stably in front. Skip the follow-up screenshot. If the editor already shows protected settings, a separate explicit request to create a new document in the named foreground editor can enter the same approval path described below. A new-document-only request needs no planning frame.

**Explorer file properties.** [D085](DECISIONS.md#d085--2026-12-22--verify-explorer-property-cells-against-the-original-row)
recognizes a narrow set of passive DirectUI properties inside a verified
file row. Check the parent identity, process, state and selected pattern
at the proposed point. A rename field, a different parent or another
actionable control invalidates the hit.

**Windows editor entry.** For a recognized one-time request naming Notepad, Sublime Text, Visual Studio Code or Word, the local dispatcher distinguishes a search query from the requested text. A matching app name can go to Windows search. The requested text requires the editor's foreground process. This focus check works independently of UI Automation. It supplies no process or control data to the model.

The [native range probe](../openskydive/backends/windows_text.py)
uses character positions for document edits. For `RICHEDIT50W`, two
samples check the last line and serialized size under one deadline.
Only a full nonempty selection can include the final paragraph mark.
Partial, contradictory or changed evidence cannot establish a successful
select-all. See [D128](DECISIONS.md#d128--2026-12-23--verify-richedit-selections-in-native-character-positions).
The other supported host, `RichEditD2DPT`, keeps its exact size check.

With [local editor macros](DECISIONS.md#d151--2026-12-23--propose-one-pinned-notepad-insertion-with-local-macros),
assisted A can propose one literal at the current Notepad caret. The
instruction must specify that destination or have completed an explicit
spoken text review with a pinned range. Keep local shortcuts, focus and
takeover protection enabled. Native activation is unnecessary for typing.
The local proposal requires a fresh accessible text range as well as the
native range. It uses the shared safety checks and exact insertion
readback. Uncertainty ends the task without another proposal.

[D164](DECISIONS.md#d164--2026-12-23--verify-two-local-notepad-steps-with-a-fresh-observation)
extends that path to explicit append and whole-document replacement.
Require two available steps and a collapsed initial selection. Propose
Ctrl+End or Ctrl+A once. A spoken replacement requires separate approval
before Ctrl+A, even after review of a corrected draft. Verify the resulting
native range, observe again, and compare the window, caption, editor
handle, accessible identity and prepared range before proposing the
literal. A correction or takeover retires the preparation. Neither input
can be retried or handed to the model on failure.

The HUD [separates spoken replacement approval from text review](DECISIONS.md#d166--2026-12-23--require-a-distinct-gesture-for-spoken-replacement-in-the-hud).
Each confirmation has its own controls. The replacement shortcut requires
focus on a decision button. A repeated click cannot approve it.

An explicit request to click a named editor on the taskbar and enter a literal has two stages in assisted A. Before activation, request one named click or a question. A point on the primary taskbar can move farther than the usual 10% per-axis limit only if the requested name, proposal label and exactly one enabled button agree in a complete shell snapshot. A conflict stops input. After activation, a focused untitled document with no known text narrows the next proposal to the literal or a question. The adapter refreshes the tool prompt at each stage. The client still checks every proposal. This works with L0 off.

**Protected settings.** Direct and Step check the foreground title before and after observation and discard a frame if the [local document check](../openskydive/client/documents.py) recognizes the client configuration. Pause web previews, clear cached frames and withhold the observation from inference and trajectory recording. This check also applies in vision-only mode. See [limitations](SAFETY.md#turn-based-task-safeguards).

If this happens after a verified launch of Sublime Text or VS Code for a single entry, assisted A can offer one local `Ctrl+N` proposal. It requires explicit approval through the normal dispatcher and cannot override a block or a custom protected title. Check the same process, window, focus and title before dispatch. Wait up to two seconds for a stable untitled caption for 200 ms. Take a new observation without the old frame. Reject a different tab, missing keyboard focus or known nonempty text range. Recheck the title before the first character and the native destination throughout entry. The title may change as text arrives.

**Search recovery.** Match English and Chinese Start and Search labels on the shell taskbar only. Repeated labels remain ambiguous. In an assisted A turn, a rejected editor launch from Windows Search or an inappropriate shortcut can trigger one fresh proposal for the same search window. Permit only the matching application query as input during this retry. The model may ask for help. Never repeat the query. For the first 500 ms after submission, a one-control Search observation can be refreshed locally at 80 ms intervals. A timeout sends the newest available observation through normal checks. The control count cannot authorize a launch.

After a named launch, a matching click from another process or Enter in search, wait up to four seconds for the same editor window and process to stay in front for at least 100 ms. Bind further inputs to that window. A Direct or Step turn discards the old proposal and observes again. An enabled L0 macro checks the destination before its next action. Check the foreground before each character. Reject premature completion, stop on timeout or interrupted entry and restrict a submitted literal to review. See [D022](DECISIONS.md#d022--2026-12-16--wait-for-an-explicitly-named-editor-before-writing).

**Explicit edits in the current document.** [D086](DECISIONS.md#d086--2026-12-22--bind-explicit-current-document-edits-to-notepad) adds a narrow guard for single Notepad instructions on Windows. A Step Holo proposal can select the whole document for replacement or move the caret to the end for append. Each needs its own observation and permission check. A subsequent proposal can type the user's literal once. A correction invalidates preparation. The dispatcher requires the same process, window, title, editing handle and native range, bounded to 4,096 UTF-16 units. Unsupported hosts and changed selections stop the task. The vision-only path uses native length and offset checks without UI Automation. The offsets cannot establish correct content.

**Editor focus and readback.** The per-character Notepad polling loop and local short-edit planner were removed from the live runtime to avoid mid-typing aborts and pre-model blockers. Document checks remain in benchmark verifiers and standalone helpers.

With control assistance, the [Windows text verifier](../openskydive/backends/windows_text.py) also checks field identity and the collapsed caret before dispatch. Only an explicitly prepared whole-document replacement can accept a selection covering the complete document. The verifier measures at most 4,096 character units on either side and compares the newly inserted range with a requested printable literal of up to 256 code points. The UI Automation worker returns only local identity, counts and a verdict. No field values or offsets enter a model request.

| Local insertion result | Controller behavior |
| --- | --- |
| `matched` | The same field showed the expected caret advance, unchanged trailing length and exact inserted text. Finish the single-entry request locally without another model turn. |
| `mismatch` | A second range check after 80 ms still contradicts the insertion. Stop and ask the user to inspect the document. |
| `unknown` | No reliable range is available. Retain the one-write limit. Model turns may only review, ask or finish. |

**Text after transcription.** The client uses the user's final text to limit an entry to one attempt. A Mandarin verb may be joined directly to its argument. A comparison that ignores case or one sentence-ending mark can only prevent another write. A proposed search query for a simple spoken launch must match its named target. Search queries and final editor entry have separate guards. These checks grant no permissions and never supply replacement text. See [D045](DECISIONS.md#d045--2026-12-17--narrow-text-dispatch-after-speech-recognition).

**Single markers.** The [task scope](../openskydive/client/scope.py) recognizes explicit single-target marking requests, including “标记 … 位置”. Both A transports stop after the first delivered marker. A single location question such as “搜索框在哪” is read-only. It permits a verbal answer or one marker. The Holo visual adapter uses grounding for these questions and asks for clarification on multiple targets or text-only requests. An explicit multi-target request retains multiple turns on capable routes. In normalized JSON object mode the model receives a narrower prompt for one circle or a question. The client records the current model image dimensions when available. An optional higher-resolution frame changes image encoding only.

**Replies and ownership.** Submitting a reply to a pending question samples the pointer again while the agent still owns the task and no button is held. Later movement can pause execution. A reply such as “定位” requests a single read-only marker. Replies cannot expand a read-only task or approve a pending action through this path.

| Platform | Available | Gaps and failure handling |
| --- | --- | --- |
| Windows | Primary-monitor capture, Win32 input, foreground UIA matching and recheck, opt-in native activation, physical mouse takeover | Validate physical mixed-DPI setups, additional displays, elevated windows and real application behavior. |
| macOS | Passive screen, AX and event preflights, main display capture, external input tools | Verify actual app controls, focus and takeover on target devices. Native app grants and helper permissions can differ. |
| Linux | Session-bound X11 input, compositor-specific read-only capture on Wayland | Treat mixed Wayland/X11 sessions as read-only. Keep AT-SPI and any future portal grant separate from capture. |

Linux display bindings include the runtime directory, session identity,
X authority, home and bus alongside display names. A helper receives the
environment snapshot checked immediately before launch. Capture tools
receive only the selected display protocol. Wayland capture uses PNG
from grim where available. A descriptor-only Wayland connection is
unsupported. A changed binding requires restarting the client. The
values stay local.

Report the macOS runner architecture alongside CI results. [D112](DECISIONS.md#d112--2026-12-22--keep-macos-checks-available-during-arm64-capacity-limits)
separates branch validation on Intel from staged checks on Arm64. Neither
one establishes permission to inspect or operate a user's desktop.

[D113](DECISIONS.md#d113--2026-12-22--check-non-windows-input-permissions-independently-of-capture)
separates the permissions for observing and acting on a desktop. The
macOS adapter sends one native double- or triple-click command. Unsupported
middle clicks fail before moving the pointer. The macOS and Linux adapters
exclude utility arguments from failure feedback.

The runtime does not capture pixels to initialize display geometry.
On Windows a private [layout](../openskydive/backends/windows_display.py)
binds the primary physical image to a per-monitor aware thread and
the current set of monitor rectangles, scales and handles. The client
rechecks that binding without sending it to providers. Changed layouts
retire cached capture sources and invalidate old inputs. A mismatched
frame size stops observation ([D139](DECISIONS.md#d139--2026-12-23--bind-windows-observations-to-the-primary-display-and-scale)).
On macOS the current main display bounds and passive OS checks gate
capture and external helpers. Each macOS helper needs the screen,
accessibility and post-event checks to pass. On Linux the runtime pins
the local session type and display binding. A changed session invalidates
subsequent helpers. A helper already running may complete. Reject input
when permission is absent or unknown. Do not redirect it to XWayland.
The controller checks task validity between helpers and during timed
holds. Cleanup targets only the tracked button or key and repeats the
display and permission checks before releasing it
([D138](DECISIONS.md#d138--2026-12-23--scope-macos-and-x11-holds-to-the-originating-runtime)).

System shortcuts and selection scope compare the set of keys in a
proposal using the protocol alias tables. Canonical Meta, Windows and
Command spellings receive the same checks. Extra modifiers cannot
conceal a restricted shortcut. The original action remains visible
for review ([D141](DECISIONS.md#d141--2026-12-23--review-equivalent-keyboard-shortcuts-consistently)).
The runtime reports its own held keys and buttons locally. Before review
and again before dispatch, the controller rejects implicit chords and
drags, releases owned holds and ends the request. An explicit chord can
reuse every held modifier. A main key or button requires a release
before more input ([D142](DECISIONS.md#d142--2026-12-23--require-an-explicit-gesture-across-held-inputs)).
These checks do not sample the user's physical keyboard.

## 6. Target state machine and success criteria

### Local recording consent

Under [D116](DECISIONS.md#d116--2026-12-22--stop-local-trajectory-collection-when-consent-is-withdrawn),
`record_trajectory` is an opt-in preference for the next task.
`recording_active` reports whether the current task has an attached recorder.
Settings edits, the recording endpoint and the control socket require an
explicit boolean. A preference change does not grant microphone access.
Revocation closes the current writer to new input immediately. Wait for an
already-started write before acknowledging the change, retain the partial
record locally with status `revoked`, and keep that task detached even after
another opt-in. If the preference cannot be saved, leave recording disabled
in memory and report the failure. Check the saved configuration before
restarting the daemon. Neither opting in nor revoking sends data to training.

On normal finalization, the [recorder](../openskydive/client/recorder.py)
can save an [evidence index](../openskydive/client/evidence.py) next to the
existing local trajectory. [D117](DECISIONS.md#d117--2026-12-23--link-redacted-action-evidence-without-changing-the-model-contract)
keeps proposed, selected and attempted actions distinct. A matching
readback concerns one control or text range. The recorder has no access
to benchmark answers. See [evidence interpretation](EVALUATION.md#recorded-action-evidence).
An offline reviewer can compare the completed index with independently
supplied labels. Its report has no path back to a running task or the
training pipeline ([D144](DECISIONS.md#d144--2026-12-23--reconcile-recorded-inputs-with-independent-local-checks)).

### Outcome checks

This is an M3 acceptance target. The current runtime has no general cross-application outcome verifier.

The [benchmark verifier](../benchmarks/windows_apps/runner.py) observes
disposable application state outside the controller. It checks a fresh
baseline, samples effects after dispatch and checks terminal state again.
The controller receives ordinary execution receipts. Test answers, UIA
readback, directory contents and DOM values stay out of model context.
Benchmark verdicts never trigger another action or substitute for product
verification. The native evaluator uses its own UIA worker so that sampling
cannot occupy the controller's single outstanding query slot. The separate
[local controls arm](DECISIONS.md#d089--2026-12-22--measure-local-windows-controls-as-a-separate-arm)
allows existing client-side checks while retaining the same terminal checks.
The [extended suite](DECISIONS.md#d102--2026-12-22--keep-the-ten-windows-tasks-fixed-and-add-an-opt-in-fifty-task-suite)
adds complete inventories and varied form layouts. Fixtures receive the
layout and initial state only. The verifier compares both text fields,
all checkboxes and submission state, or the full selection and file inventory.

```text
Receive → Observe → Goal already satisfied? → Yes → Finish
                       ↓ No
             Locate or propose one step → Check permission → Confirm if needed
                       ↓ Uncertain                            ↓
                Pause and hand off                   Recheck target → Act once
                       ↑                                             ↓
             Missing or conflicting evidence ← Observe and verify → Continue on progress

Stop or takeover in any nonterminal state → Invalidate unsent actions and cancel requests
```

- Bind each action to `(session_id, revision, goal_id, observed_seq, action_id)`. After confirmation, recheck the active window, focus, target region, and permissions. A whole-screen hash is insufficient. Deduplicate processed action IDs. If the target already contains the requested text, do not repeat the write under another ID.
- After dispatch, wait for another observation or a timeout and verify the expected effect. `action.result.ok` describes dispatch only. Treat model `done` as a request for verification. Report success only after verification. Mark unknown outcomes as unverified and avoid blind retries.
- For “Select expenses.csv,” stop once the file is selected and discard cached actions. Record a deletion proposal as a scope violation. Asking for confirmation cannot expand the user's intent.

The [installation checks](RELEASE.md#test-installation-without-publishing)
use a synthetic profile outside the package folders. The Windows
[portable rollback](DECISIONS.md#d124--2026-12-23--check-windows-portable-rollback-with-the-shipped-baseline)
compares the active interpreter, modules and permissions on each switch.
Installing or removing the client must leave saved permissions unchanged.
The three opt-in Windows integration modules must match a fresh unfiltered
pytest collection with no skips, failures, errors, duplicates, or extra
cases before the Windows package job runs. Only the package job can stage
the verified build for a release workflow.

The [packaged Windows renderer check](RELEASE.md#packaged-windows-renderer)
also runs on the extracted Windows ZIP before staging. Both the
production shell and the [hidden Electron test](../desktop/tests/portable-smoke.cjs)
use the [same loopback HTTP server](../desktop/electron/ui-server.cjs)
with its Host, origin, realpath, and CSP checks intact. A fresh profile,
ephemeral daemon origin and token, and virtual desktop keep this check
independent of the rollback profile while verifying keyboard delivery,
action receipts, and the rendered virtual note pixels separately. The
hidden test starts no tray, global shortcuts, or real desktop controller.

The [private Windows fixture](EVALUATION.md#isolated-editor-and-list)
keeps a separate desktop and addresses only its own controls. It uses
native readback and memory rendering. It cannot operate an application
on the user's desktop or substitute for a live result
([D127](DECISIONS.md#d127--2026-12-23--exercise-windows-tasks-on-isolated-native-controls)).
The assisted RichEdit fixture [binds the text provider during setup](DECISIONS.md#d165--2026-12-23--separate-private-editor-startup-from-focus-verification).
Only fresh controller queries can establish the identity and selection
for an edit.

[Safety](SAFETY.md) · [Migration milestones](ROADMAP.md) · [Evaluation and deployment](EVALUATION.md)
