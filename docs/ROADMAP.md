# Refactoring roadmap and acceptance criteria

Both A presets share one desktop task loop and have been tested on a virtual desktop. B remains experimental. The next priorities are reliable stopping and independently verifiable results before scaling training and deployment. See the [architecture](ARCHITECTURE.md).

## M1 — Architecture selection and input routing

- **Current safeguards (post-retirement).** Saving a changed checkable Direct connection (excluding Codex CLI, Mock, and gateways) checks the model list and sends the built-in check picture, with an explicit **Save without checking** option if it fails. Enabling local offline voice downloads the model only on save, and keys remain bound to their saved endpoints ([settings tests](../tests/test_settings_integration.py)). Legacy settings import, whole-clip WAV task submission, and superseded overlays, tiering, and local worker routes are retired (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)). Manual STT stop waits for `flushed` (`STREAM_AUTO_SEND_MS` 2500 ms for auto-send and `STREAM_FLUSH_MS` 6000 ms for editable drafts), protects existing drafts, handles standalone withdrawals, keeps the mic listening on A Step voice stops until explicitly closed, and binds spoken answers, scoped voice stops and speech interruptions on A Step to the [active session and both revisions](decisions/2026-12-27-bind-step-speech-to-task-revisions.md). On the original first A transcript only, generic `step_abstained` offers manual edit buttons that load an unsent draft only after the user clicks, protecting existing drafts and never auto-correcting, verifying, opening, or resubmitting the filename. Reopening the microphone keeps follow-up speech under review (synthetic E0 coverage).
- **Historical speech measurements (pre-D178/D179).** The bullets below record earlier development runs and do not describe active pre-model dictation, form, filename, or Notepad blockers.

- **Implemented.** [Desktop settings](../desktop/src/settings/SettingsApp.tsx) select A or B first and configure the chosen route in place. Presets have no independent persisted state. The CLI, daemon, and desktop share [connection cases](../tests/connection_cases.json). The web console shares connection settings. Use the HUD for streaming ASR and native speech. A accepts text and final transcripts. The step gateway can also accept a whole clip. Failure does not redirect speech to another model.
- **Verified.** The [run record](../benchmarks/2026-12-16-architecture-a.json) covers both A presets with a real local model. Additional tests cover [transcription](../tests/test_gateway_voice_inputs.py), [switching and saving](../tests/test_connection_plan.py), and [desktop routing](../desktop/tests/voice-input.test.mjs). Local whole-clip and continuous Omni have synthetic speech replays on a real GPU. These do not validate a live microphone or real desktop outcomes.
- **Speech targets.** In the [50-instruction HUD replay](EVALUATION.md#fifty-instruction-speech-preflight), 11 of 12 comparable file selections named the wrong item. The HUD supports editing a rejected selection, preserving its voice origin. Locally verified selections retain the one-click limit. Visual-only spoken selections on a real desktop require explicit point review. Exercise damaged names and dangerous continuations with both A transports.
- **File endpoint.** Across two recognizers the [paired HUD replay](EVALUATION.md#paused-file-commands-through-the-windows-hud) eliminated 34 split files in 100 attempts. The longer pause also holds resumed speech for review. Neither model got an exact match on any of the 25 dictated values through this route.
- **Explicit Mandarin.** The [local replay](EVALUATION.md#offline-mandarin-command-and-interruption-check) checks 61 speech and nonspeech inputs. Whisper small bound 9/12 editor requests with 5/12 exact values on this development set. In the [built HUD](EVALUATION.md#mandarin-through-the-built-hud-on-23-december) the same model completed 2/11 private cases with this hint and 0/11 with automatic language detection. No unassisted speech edits succeeded.
- **Open.** Prioritize recognition of filenames and exact dictated values. Real devices, target systems, and external Realtime services need separate authorization and validation. To roll back, select keyboard-only input and keep the transcription settings.

## M2 — Shared observation, proposals, and execution

**Historical pre-D178/D179 milestones.** The paragraphs below record earlier isolated runs under the superseded pre-model dictation/Notepad macro gates and post-model UIA/single-state blockers removed by [D178](DECISIONS.md#d178--2026-12-24--remove-pre-model-dictation-and-macro-blockers-and-decouple-streaming-asr) and [D179](DECISIONS.md#d179--2026-12-24--remove-post-model-uiapixel-blockers-slim-taskscope-and-disconnect-dead-acceleration-hooks). Active A execution uses single-source turn inference, strict complete visible-reply validation ([direct execution tests](../tests/test_direct_api_execution.py)), L0 shortcuts falling back to the vision model only when a shortcut fails before any input is written, and hard safety and confirmation checks.

The [built HUD](../tests/test_hud_integration.py) previously offered the original
spoken request for editing after a missing control, state check or
[pre-input abstention](DECISIONS.md#d154--2026-12-23--offer-a-draft-on-pre-input-spoken-target-abstention).
This requires the current unrevised task. It selects the original name
when unambiguous. It never inserts a model or control label or resubmits a failed request.
Uncertain input still requires checking the application first.

The [opt-in L0 state path](DECISIONS.md#d147--2026-12-23--propose-an-exact-foreground-state-locally-with-native-activation-enabled)
uses a unique foreground match with the normal permission and readback
checks. Isolated Windows tests run 30 selections and 30 already-selected
requests without a model. A [classic list limitation](DECISIONS.md#d148--2026-12-23--choose-a-guarded-pointer-before-activating-classic-windows-list-items)
was exposed by native testing. Keep the guarded click for these controls.

The [local Notepad path](DECISIONS.md#d164--2026-12-23--verify-two-local-notepad-steps-with-a-fresh-observation)
uses existing editor macro settings. Windows CI exercises eight insertions,
five appends and five replacements in both A configurations and [replays HUD corrections](EVALUATION.md#windows-speech-handoff-checks)
through the daemon to isolated native controls. These scripted checks
are separate from the unassisted model trials.

The [paired HUD editor checks](EVALUATION.md#paired-hud-editor-checks-on-23-december)
reversed arm order on a second run. Keyboard scores were 10/18 with
local checks and 18/18 with shortcuts on both runs. The ten appends and
replacements already matched under model proposals. Shortcuts required
two local observations and no model proposal. All 18 spoken edits still
required help in each arm.

The [isolated HUD path](EVALUATION.md#isolated-hud-submission) exercises
the built input box, speech transport and independent control readback.
CI covers intact and duplicate finals, HTTP errors, withheld text review,
and the post-submit state of a headless form on both A routes.
In [200 Holo attempts through the HUD](EVALUATION.md#holo-and-independent-speech-through-the-built-hud)
keyboard passed 48/50 on each system. SenseVoice and Whisper small
completed 7/50 and 15/50 respectively without a single voice editor
success. These measurements include refusals and unapproved reviews.

The [paired shortcut run](EVALUATION.md#local-shortcuts-against-assisted-step)
gained nine verified keyboard completions on 33 private controls. Speech
remained at 1/33, with every other request withheld before input.
The [two speech systems](EVALUATION.md#file-and-streaming-speech-on-the-same-isolated-tasks)
at `6552bf7` completed 8/50 and 17/50 respectively including forms. Both
keyboard runs passed 48/50. Every voice edit still needed clarification
or review.

- **Implemented.** [AgentEngine](../openskydive/agent.py) schedules tasks. The [turn transport](../openskydive/client/turns.py) manages gateway connections. [Task scope](../openskydive/client/scope.py) restricts explicit read-only, selection-only, and single-entry commands. New presets observe again after each state-changing model action. Corrections and takeover invalidate old proposals. After confirmation, the client rechecks the target region. Model completion remains unverified.
- **Verified.** [Turn tests](../tests/test_snapshot_turns.py) cover stale frames, corrections, foreground replacement, changes during confirmation, repeated writes, and missing markers. [Output tests](../tests/test_turn_outputs.py) cover resized 4K images, tools, JSON, annotations, and coordinate bounds. Other suites exercise [interrupts](../tests/test_gateway_interrupts.py), [vision-only isolation](../tests/test_vision_only.py), and the [action protocol](../tests/test_protocol_and_gateway.py).
- **Windows controls.** [D060](DECISIONS.md#d060--2026-12-17--share-bounded-foreground-control-hints-by-consent) and [D061](DECISIONS.md#d061--2026-12-17--bind-unique-hits-and-recover-before-dispatch) cover optional model hints, local hit binding and a bounded fresh observation. Offline tests cover duplicate and stale controls, denied or uncertain dispatch and user alternatives in Direct, Step and Continuous.
- **Compatibility.** [D105](DECISIONS.md#d105--2026-12-22--retire-every-proposal-after-an-input-on-one-observation) applies the same observation limit across gateway profiles. Each fresh request must use the updated frame and consume each audio clip at most once.
- **Target checks.** [Ordinary pointer actions](DECISIONS.md#d107--2026-12-22--recheck-pointer-targets-before-ordinary-input) get a local comparison before dispatch. A [browser repaint test](../tests/test_windows_apps.py) replaces the target after the observation in a real headless page. Measure marker accuracy and latency with and without hints on authorized desktops. Real multi-monitor focus and microphone timing still require hardware validation.

## Independent experiment — B. Continuous sessions

- **Implemented.** Desktop and gateway negotiate a persistent media session before a task exists. Local Omni runs growing speech prefixes and changed images, with a single pinned proposal per observation and `stop_event` forwarded to live decode. Under [D181](DECISIONS.md#d181--2026-12-24--steerable-full-duplex-continuous-speech-interruption-and-pinned-frame-ring), an 8-slot frame ring and `pinned_frames` keep sessions alive across recoverable protocol errors, while non-native speech onset calls `pause_for_speech()` and final transcripts steer the active goal via `steer_goal()` without clearing it or falling back to A. An independent streaming recognizer can supply final text while the visual session stays open. Both drivers use the same execution controller. Legacy remote Realtime compatibility stays separate from B.
- **Verified.** [Contract tests](../tests/test_continuous.py) exercise interruption, concurrent sessions, duplicate and missing samples, silent inputs, stale actions, permission checks, target changes, interrupted shutdown and recognition without raw policy audio. Those mocked tests provide no live microphone or GPU evidence. [Local replays](EVALUATION.md#local-trials-of-continuous-inference-b) compare whole clips, delayed PCM, live speech and streaming ASR. On one 1080p stream the native worker consumed four or five prefixes before speech ended. Three interruptions in a separate Guide session produced no marker for the superseded request. Closed-loop failures include extra clicks, altered filenames and requests to point that opened apps.
- **Open.** Improve grounding, measure interruption-to-stop on target devices and test multiple simultaneous sessions. Investigate early localization, explicit preview withdrawal, context growth, asymmetric language coverage and GPU scheduling. Native prefix refresh still recomputes incomplete or changed attention windows. Real input requires a complete goal and all client checks. Roll back by selecting A.

## M3 — Independent verification and handoff

**Historical pre-D179 private comparisons.** The baseline summaries below come from earlier revisions before [D179](DECISIONS.md#d179--2026-12-24--remove-post-model-uiapixel-blockers-slim-taskscope-and-disconnect-dead-acceleration-hooks) removed post-model UIA and single-state runtime blockers.

The [isolated browser check](EVALUATION.md#isolated-form-comparison)
adds opt-in point, focus and outcome checks to Direct and Step for
named checkboxes and text entries. The independent fixture still checks
both fields, unrelated controls and submission separately.
In the [paired Holo trials](EVALUATION.md#local-form-checks-with-holo-4b)
the client verified a double space, but withheld a checkbox with a
different spoken label. Preserve both outcomes when evaluating changes.

The [private 50-instruction comparison](EVALUATION.md#private-windows-control-comparison-on-23-december-2026)
at `214c3f1` found eight false visual selection claims. The local
target check prevented all eight wrong clicks and verified eight
additional editor outcomes. It did not recover the failed vision
proposals. In the [paired recheck](EVALUATION.md#same-tasks-after-selection-changes)
at `1ab6ee7`, 14 of 15 keyboard selections took effect with either
observation mode. Local checks verified all 14. Visual-only clients
withheld all 14. Only one spoken selection passed with local checks.
Keep these controls separate from real Notepad and Explorer trials
when reporting pass rates.

- **Windows handoff.** Step ends a generic abstention so that the next command starts with a fresh scope. Legacy local Notepad edit planners and pre-model dictation gates were removed from the live runtime. [Field validation](EVALUATION.md#windows-speech-handoff-checks) remains open.
- **Implemented.** The [Windows range check](../openskydive/backends/windows_text.py) can verify one insertion in an accessible field. A matching insertion ends that request locally. The [Win32 fixture](EVALUATION.md#windows-control-check) uses real control ranges with a synthetic caret. Live focus in each supported editor remains unverified.
- **Evaluation.** The [first Windows comparisons](EVALUATION.md#windows-results-from-22-december-2026) cover ten independently checked Notepad, Explorer and local browser tasks with keyboard and synthetic ASR. The [extended suite](../benchmarks/windows_apps/extended.py) has fifty tasks. Offline checks exercise all cases and a headless browser checks the form layouts. Native paired runs, other speakers and microphone timing require separate validation.
- **Selection and checkboxes.** [State checks](../tests/test_control_state.py) cover typed and final-transcript requests on both A paths, including duplicate names, passive Explorer cells, already matching states, indeterminate toggles, stale observations and late results. The local check verifies only a single control. Document identity, opening and broader application outcomes still need independent checks.

**Acceptance.** In the [regression tasks](../QUICKSTART.md), selection produces no subsequent deletion proposal. English and Chinese text each appear once. A false `done` on a blank screen cannot pass. Rejection and stop leave no actions queued. Evaluate real models and scripted substitutes separately.

**Rollback.** Disable automatic planning and keep action checks and user takeover. Regression tests must show these safeguards still work.

## M4 — Responsiveness and cost

The [Windows interruption replay](EVALUATION.md#windows-speech-handoff-checks)
measures the interval from the detecting callback through the controller
stop acknowledgement. All 120 synthetic interruptions before dispatch
stopped the old task, including 80 late model proposals. A further 160
interruptions during browser input left no extra characters or held
keys (p95 37.2 ms including cleanup). Keep physical audio latency separate.
The [waveform test](../benchmarks/hud_onset.py) scores missed detections
before cancellation. Both A transports improved from 29 to 45 and
then 48 detections in 48 trials. A separate 80-case offset replay
went from 18 misses and nine false interruptions to zero on both
measures per route. Stress runs now also include fixed-pitch modulated
alert controls (`periodic_controls`) without changing real microphone
detection defaults. These synthetic controls cannot establish a live
false alarm rate. Check quiet speech delays on additional voices.

[Holo 4B on local vLLM](VLLM.md) supports Step and Continuous with independent ASR.
The [six-hour comparison](EVALUATION.md#holo-scheduling-and-changed-frames-on-23-december-2026)
covers 40,632 virtual choices at one, two and four clients. Four slots
reduced queue time under concurrency. The single-client results favor
keeping one slot. Changing the frame lost all observed pre-roll hits.
Measure real workloads separately before predicting multi-user capacity.
Check ambiguous short transcripts before enabling hands-free dispatch.

The historical [A Direct Flash trial](ARCHITECTURE.md#flash-desktop-turns-on-a-direct) previously explored a dedicated Flash overlay and local Holo child, both retired (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)). Active direct formats remain `tools`, `compact`, `normalized`, `norm1000`, and `pixel`, including for Flash models, with explicit `grounder_base_url` services for optional refinement. [Paired trials](EVALUATION.md#flash-desktop-comparison) against DeepSeek Harness on authorized, resettable applications remain open.

Use the same replay to compare whole-utterance ASR, early targeting with incremental transcripts, and incremental native audiovisual inference. Measure time from sufficient information to a correct preview and a visible effect, plus interruption-to-stop latency. Track premature guesses, silence errors, corrections, and truncation separately. Only test mid-speech execution of complete subcommands on the virtual desktop. Vary one factor per run. When models differ, report system-level differences only.

Repeat at concurrency 1, 2, and 4 on one GPU with fixed software, data, output constraints, and memory load. Record queue time, first proposal, dispatch, application change, and task success separately. See the [evaluation protocol](EVALUATION.md).

**Acceptance.** Publish reproducible failure details and cold, warm, and sustained-load comparisons. Reject changes that cause unauthorized actions, missed stops, or lower accuracy. **Rollback** to single-image `single` mode with text input.

## Later milestones

M7 has a [local evidence index](EVALUATION.md#recorded-action-evidence)
for authorized recordings. The [offline comparison](../benchmarks/evidence_review.py)
pairs checks by recording, ordinal, step and revision. It separates
receipts from observed effects and final outcomes. The index grants no
training permission.

[Gateway recovery](../tests/test_gateway_recovery.py) covers cursor
continuity, loss before and during an action, cancellation races, event
pressure and release of detached sessions. [Admission tests](../tests/test_gateway_admission.py)
hold a model open, reject simultaneous launches, restore failed reservations
and check the independent speech pool. These are loopback E0 tests.
Measure deployment-specific concurrency before enabling server limits.

M8 includes a [wheel lifecycle check](RELEASE.md#test-installation-without-publishing)
on all three CI platforms. It uses commits at the same version, an
isolated environment and a saved read-only fixture. The separate
[Windows portable check](RELEASE.md#windows-portable-rollback) starts the
original client runtime again after removing a replacement.
No release is needed for either check.

The [private Win32 desktop test](EVALUATION.md#windows-control-check) runs
in Windows CI. Native control checks include independent Win32 readback,
revocation, stale and hidden targets, plus UTF-16 range replacement.
The [isolated controller path](EVALUATION.md#isolated-editor-and-list)
covers all 18 editor and 15 selection instructions with scripted Direct
and Step services, plus independent checks of the final control state.
Windows CI also sends keyboard commands and scripted final transcripts
through both A routes on all 17 browser forms. Test approval boundaries
without approving protected actions, and check the complete unchanged
state after a handoff.
Keep these results separate from the user-facing application trials.
Additional CI fixtures exercise [AppKit](EVALUATION.md#macos-control-check)
and [X11 with AT-SPI](EVALUATION.md#linux-control-check). A separate headless
Wayland compositor checks changing frames, input refusal and invalidation
of a relative display name. Passive permission checks and simulated
revocation do not establish global input privileges.

Legacy connection import is retired (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)). Current [built settings tests](../tests/test_settings_integration.py) verify draft isolation, route switching, credential isolation, the Direct save picture check on changed checkable Direct connections and its explicit skip option, offline voice model download on save, and recovery from invalid or stale saves. The packaged Electron check ([portable-smoke.cjs](../desktop/tests/portable-smoke.cjs)) exercises the extracted Windows UI pages and virtual Notes pixels separately as E0. Keep external provider checks separate from the loopback protocol tests.

| Stage | Work and acceptance | Rollback |
| --- | --- | --- |
| M5 — Cross-platform controls | Extend the [Windows fixture](EVALUATION.md#windows-control-check) to real application trials with explicit permission. Check native activation, readback, denied access, mixed DPI, multiple monitors, focus changes and takeover. Retain isolated regression checks for AX, AT-SPI and read-only Wayland. | Disable native activation, then control assistance. Stay read-only without input permission. |
| M6 — Simpler configuration | Keep desktop target, service location, inputs, and permissions in the UI. Move advanced model settings to the server. Show changes before importing old settings and save a reversible copy after explicit approval. Validate each direct protocol's capability negotiation before retiring legacy routes. | Keep the previous client and settings backup. Never copy keys across endpoints. |
| M7 — Training and deployment | Use M1 and M4 results to decide whether to expand training. Compare authorized failure traces on the same base model. Retest audio, vision, stop, and execution after quantization. Validate session isolation, overload, network loss, permission, and cost locally, then on shared gateways. | Retain the last validated model, engine settings, protocol, and path without a planner. |
| M8 — Distribution | Validate installation, permissions, uninstall, and upgrade rollback per platform. Publish real application results and coverage gaps for the same commit. | Withdraw the faulty package and retain the previous stable build. |

## Reviewing external changes

Record the source revision, problem, affected decisions, minimal changes, regression results, and rollback point. When an incoming entry point conflicts with the architecture, document whether it supersedes the current design in the [decision log](DECISIONS.md).
