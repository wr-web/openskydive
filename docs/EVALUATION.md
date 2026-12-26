# Evaluation, training, and deployment evidence

## Evidence levels

| Level | Setup | Supported claims | Unsupported claims |
| --- | --- | --- | --- |
| E0 | Mocks, scripts, synthetic timing | Installation, flow, protocol, failure reproduction | Model capability or real user latency |
| E1 | Real model with fixed images, audio replay, or supplied history | Component grounding, transcription, single-step timing | End-to-end task success |
| E2 | Real model on virtual tasks with independent state assertions | Closed-loop virtual results, extra actions, stopping | Validation in real applications |
| E3 | Real model on an isolated website or native test app | Actual effects on a specified app, version, and OS | General cross-platform support |
| E4 | Real applications, sustained multi-user load, fault injection | Stable capacity and service quality under stated conditions | Guarantees for untested hardware or users |

For published recordings, identify the evidence level, commit, system, hardware, app version, model and quantization, engine settings, permissions, speech source, scripts or human intervention, retries, and playback speed changes. Retain the original failure count and redacted reproduction instructions. Screenshots and animations cannot replace independent state checks. Publish only authorized material. [Historical assets](../assets/README.md) illustrate the earlier UI.

**Boundary between active safeguards and historical evidence.** Earlier benchmark records in this page remain preserved for their original revisions and predate [D178](DECISIONS.md#d178--2026-12-24--remove-pre-model-dictation-and-macro-blockers-and-decouple-streaming-asr), [D179](DECISIONS.md#d179--2026-12-24--remove-post-model-uiapixel-blockers-slim-taskscope-and-disconnect-dead-acceleration-hooks), and [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md). They do not claim that retired routes or superseded dictation, form, filename, and single-state runtime blockers remain active. Current automated checks for Direct save picture checks on changed checkable Direct connections and explicit skip, offline voice downloads, complete Direct reply validation, manual STT stop acknowledgement and timeouts, standalone withdrawals, scoped question and stop binding, first-step `step_abstained` manual filename draft selection, concurrent continuous session mocks, packaged Electron UI pages, and `hud_onset` stress replays provide synthetic E0 evidence only and do not establish live microphone, GPU, or real-desktop performance.

The [CI watchdog](DECISIONS.md#d121--2026-12-23--stop-a-hung-ci-test-after-dumping-its-stack)
applies to individual automated tests. A timeout fails the job. Keep the
test identifier and thread stacks for diagnosis. Sustained evaluation
runs use their own workload durations outside pytest.

## Recorded action evidence

An explicitly enabled recording may link `meta.json` to a local
`evidence.json` with schema `openskydive.recording.evidence.v1`.
Only examine recordings authorized for the intended use. The surrounding
directory still contains sensitive content. Do not publish it, import it
into a training set or infer sharing permissions from the recording flag.

- Match a row by its order, controller step and task revision. A correction
  records the preceding proposal count. The same step can be proposed again
  after interruption. A review marker distinguishes acceptance, editing and
  rejection without storing either literal.
- Compare `proposal` with `selected` and `attempted` using action kind and
  available integer coordinates in `0..1000`. Local and Direct proposals
  are projected from pixels. A guide marker, refusal or pre-existing state
  need not attempt any application input. The receipt describes the call
  to the backend. A cancelled call can have partial effects.
- Resolve `before_frame` and `after_frame` only inside this recording as
  `frames/frame_NNNNN.jpg`. A later observation is paired only within
  the same revision. No extra frame is captured for a shortcut or after
  termination. Visual change can include unrelated motion.
- Check the specific text or control verdict independently of the receipt.
  Preserve `unknown` when unavailable. `model_completion` indicates a
  claim even if the controller refused it. Use an external final-state
  check for task success. Missing, revoked or interrupted records cannot
  establish a complete successful demonstration.

[Regression tests](../tests/test_recording_evidence.py) exercise both A
transports with isolated actions, failures and simulated UIA. The
[renderer tests](../tests/test_hud_integration.py) cover edited transcripts
and mid-session revocation. These checks establish E0 data integrity.

For one recording authorized for local review, run the
[offline comparison](../benchmarks/evidence_review.py) twice. Pass the
directory of a finished recording, never the parent collection. The
first call prints a blank JSON form. Keep that form private. It includes
a fingerprint of the session, end time and evidence index.

```powershell
python -m benchmarks.evidence_review .openskydive/example-session
python -m benchmarks.evidence_review .openskydive/example-session .openskydive/checks.json
```

Supply the completed form as UTF-8 in the second call. Set `source` to
`operator` or `verifier`. Preserve the binding and every attempt in
order. Set each `verification` and the separate `terminal` value to
`matched`, `mismatch` or `unknown` from independent evidence. Keep
`failure` unknown without a supported diagnosis. Other accepted values
are `transcription`, `decision`, `target`, `focus`, `execution`, `confirmation`,
`safety`, `service` and `verification`.

The result flags disagreements with local text or control checks.
`proposal_changed` compares only action kind and recorded coordinates.
An action before a correction can still have a real effect. A cancelled
call remains an attempt. A missing or empty frame is reported separately
from an unrecorded frame. Presence alone cannot validate image content.
False completion is null without both a claim and a known final verdict.
Use only the last revision for a model completion claim. The tool cannot
verify label independence or establish training consent. It reads no
image content and does not edit the recording.

## Flash desktop comparison

The dedicated Flash overlay and local Holo child are retired (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)). This historical comparison guide remains intact for evaluating active direct formats (`tools`, `compact`, `normalized`, `norm1000`, and `pixel`, including for Flash models) against external baselines.

Local regression tests use a synthetic desktop and a loopback HTTP stream. They check coordinate conversion, hint isolation, one-action validation, failure handling and result evidence at E0. A 4K crop retaining a 24-pixel target measures image detail only. No measured advantage over [DeepSeek Harness](https://api-docs.deepseek.com/guides/computer_use/) follows from these checks.

Use the same Flash release, Windows build, display scale, resettable application version, starting document, keyboard task, approval policy, network, timeout and independent verifier. Record differing permissions and available tools. Disable L0, extra memory and unrelated model calls for all comparable trials. Alternate order across tasks. Separate cold launches from warm runs. Include small icons, duplicate labels, menu transitions, stale targets, toggles, text entry and interrupted actions. Run paid or live tests only with authorization. Verify the first intended effect and final application state independently. Retain failures and record extra input and missed stops.

Compare `normalized` (A Direct normalized JSON), `dsh` (Harness Computer Use), `flash` (optimized A Direct) and `flash_holo` (same, with the ready local locator). For a component comparison keep control sharing, anchoring and native activation fixed across A arms. Measure UIA and image-only cohorts separately. Inspect `flash_turn` in local session events for image size, model ID when reported, reasoning setting, prompt cache counts, first token, first answer content, model, locator, review, confirmation, dispatch and settle timings. Model timings start at request submission. Turn timings start just before capture. Some stages overlap. These diagnostics cannot substitute for an independent verifier.

Run `python -m benchmarks.flash_compare trials.json` on an array containing one redacted row per arm, case, condition and trial. Use opaque case IDs. A single row has this shape.

```json
{"case":"c01","trial":1,"condition":"warm","arm":"normalized","outcome":"verified","first_effect_ms":850,"elapsed_ms":1700,"extra_inputs":0,"missed_stops":0}
```

Use `warm` or `cold`. Both clocks start at task submission. Use `null` for a missing first correct effect. Stop the elapsed clock at independently verified completion or the end of the unsuccessful attempt. Use `verified`, `wrong_target`, `no_effect`, `invalid`, `blocked`, `uncertain`, `false_done`, `handoff`, `timeout` or `other`. The [comparator](../benchmarks/flash_compare.py) rejects incomplete groups and duplicate arms. It reports nearest-rank p50/p95 for all attempts and for matched effects and completions against DSH. Read sample counts and failure rates alongside conditional timings. A small or biased matched subset cannot establish a speedup. [D063](DECISIONS.md#d063--2026-12-17--add-an-opt-in-flash-desktop-turn) keeps this experimental pending independent accuracy, safety and p95 evidence.

## Local trials of turn-based inference (A)

The [per-task record](../benchmarks/2026-12-16-architecture-a.json) covers uncommitted changes on top of upstream revision `b19c86d` and includes SHA-256 hashes of the measured source files. The client ran on Windows 11. SGLang served Qwen3-VL-4B-Instruct-FP8 under WSL2 on an RTX 4070 with 12 GB VRAM. Use the [quickstart](../QUICKSTART.md) to start the server.

One client ran both paths sequentially against a 1280×800 virtual desktop in vision-only mode. L0, memory, and additional model review were off. Each task had a six-step limit. Timing excludes server startup. Each cell shows passes and median time to the first action.

| Run order | Step gateway · Compact | Direct API · JSON Schema |
| --- | --- | --- |
| First six base tasks | 6/6, 370.5 ms | 6/6, 642 ms |
| Four alternate apps, targets, and text values | 4/4, 412 ms | 4/4, 627.5 ms |
| Repeat six base tasks | 6/6, 356.5 ms | 6/6, 622 ms |
| After fixes and server restart, six base tasks | 6/6, 370.5 ms | 6/6, 625.5 ms |
| After fixes, four alternate targets | 4/4, 421 ms | 4/4, 626.5 ms |

**Interpretation.** Timing starts at virtual task submission and ends at the client's first `action` event. The individual records distinguish annotations from dispatched inputs. The gateway made the first request to the ready service, taking 1692 ms. The last two groups followed fixes to annotation cancellation, legacy batching, and emergency-stop audio cleanup. The first task after restart took 2779 ms. Each version has its own source hashes. Direct trials ran after gateway trials and used a different output format. This comparison cannot isolate transport effects. It excludes human speech, real application response, and rendering. All samples share one UI layout and establish only these E2 regressions.

**Reproduction.** Run `python -m benchmarks.turn_smoke`. For the alternate targets, run `python -c "import asyncio,sys; from benchmarks.turn_smoke import main, VARIANTS; sys.exit(0 if asyncio.run(main(VARIANTS)) else 1)"`. The [verifier](../benchmarks/turn_smoke.py) reads virtual state after termination.

- Opening an app requires one click followed by termination.
- Selection requires two clicks followed by termination with the file intact.
- Typing allows one input and requires exact text equality.
- A single annotation must leave the app closed. The circle center must fall inside the icon, or the rectangle must have at least 0.5 intersection over union with it.
- Confirmation requests, clarification questions, and errors count as failures.

**Guide regression (E0).** In [the scripted suite](../tests/test_guide_markers.py),
28 of the first 38 cases failed before D123. The demo could substitute
the Photos icon for an unrelated request or keep drawing where it
could not click. Direct and Step now test both languages across the five
virtual applications. Hit-test the actual marker against the virtual layout.
Check the target app stays closed, missing targets get no substitute and a
repeated marker ends without a completion claim. These tests measure the
controller and demo. They do not measure a vision model.

**Development failures.** Pixel JSON missed a target. Single-target requests repeatedly drew markers or reported empty completion. Compact emitted repeated spaces. The model entered Chinese text five times and requested high-risk clicks after selecting a file. The harness rejected both original confirmation requests. The last two cases passed after tightening single-entry and selection scope. Do not generalize these results to unrecognized wording, other languages, or arbitrary applications.

**Synthetic speech.** Four 16 kHz mono utterances synthesized on Windows were tested with local SenseVoice. Streaming “Open Notes” opened Notes. The [Chinese command for scrolling down](../benchmarks/2026-12-16-architecture-a.json#L222) matched L0 without calling the vision model. The scroll effect was not verified. A Chinese annotation request sent for file transcription displayed one marker. The English “Open Files” became “Open Fi.” and led to two clicks followed by a question. That trial failed. Streaming wall time includes real-time replay. The file path measures upload and processing only. These timings are not directly comparable. No real microphone input was collected or audio published.

**UI regressions.** The built settings page was checked for switching, saving, and reloading in 900×820 and 540×500 windows. HUD checks used headless Chromium, a virtual desktop daemon, synthetic Web Audio signals, simulated Electron events, and a transcription substitute. Closing the microphone manually populated the input. Emergency stop discarded a late transcript and a queued second utterance. Reopening worked. HTTP stop and switching to keyboard-only input released audio tracks. This test excludes system hotkeys, real devices, ASR accuracy, and real desktop focus.

## Ordered inputs and malformed replies

Run `python -m pytest tests/test_snapshot_turns.py -k "direction or envelope or literal_key"`. The loopback HTTP fixture exercises both transports with a scripted restart, a repeated proposal, a batch and a premature finish. Count the actual successful key receipts against the literal order, including duplicates. Check request counts and usage for discarded output. Repeat with a changed window, rejection, cancellation, an exhausted budget and a second malformed response. A successful dispatch sequence does not verify the restart or any score.

For open-ended tests, log each `ui_settle.screen_changed` result. This compares the settled frame with the observation before input. The `changed_fraction` field measures the last pair of settling frames, so it can be zero after a large change. Verify that a visible change breaks the stalled-input count and that five unchanged arrow keys request guidance. Test confirmations with a synthetic physical click, later movement, stale IDs, extra presses and a foreign window. A simulated approval cannot validate real HUD focus restoration.

## Windows control check

Use a disposable editor and a known initial document for a launch-and-type trial. Compare a cold start with an already focused editor. Count launch attempts, search queries and document writes separately. Record `reobserve` reasons `search_conflict` and `search_loading`, `editor_wait.ready`, wait duration and final `text_verification`. Separate focus errors, timeouts and mismatches. Compare the actual document with an independently prepared expected state. Include a pre-existing copy, typing in the middle of a line, a same-length wrong word and a changed field after approval.

When settling is enabled, a `type` action can produce `ui_settle.changed_tiles`. This counts 48-pixel tiles with a substantial local change between the pre-action and settled frames. A few characters on a large screen may change tiles while the coarse `screen_changed` flag stays false. Carets, overlays and unrelated animations can also affect this count. Missing evidence produces a null value. Only an independent range comparison can produce a text match. Never use a change count to authorize a retry.

For a single visible taskbar button, compare the first proposed point with the independently identified physical rectangle. Record the number of markers, questions, extra turns, match source and verified point. Repeat with a duplicate label, a changed foreground and an obscured button. A replay using historical proposals and the current shell verifies matching only. It cannot establish historical ground truth or end-to-end success.

For named editor entry, the 3840 × 2160 fixture replays proposals at `(2269, 2129)` and `(1881, 2122)` against a synthetic taskbar centered on the editor button at `(1834, 2112)`. The first horizontal offset is 435 pixels, above the ordinary 384-pixel bound. Require explicit agreement between user, proposal and shell. Test a different label, duplicates, incomplete observation, a disabled button and a point outside the taskbar. Count these as binding checks only.

Use synthetic titles and solid-color frames to test protected settings. In Direct and Step assert zero protected frames in requests, previous images and recordings. Check both a cached preview and a title change during capture in `tests/test_server_fixes.py`. After a confirmed document request simulate a tab change and a nonempty text range. Neither case may submit text. Never use real credentials as fixtures.

For the optional HD trial, disable control assistance and compare identical single-marker tasks at standard and HD settings. Use the same model and output mode. Log the actual input dimensions, encoded bytes, first-marker time, marker hits and total cost. Keep all raw screen data local unless explicitly authorized. See [D021](DECISIONS.md#d021--2026-12-16--test-higher-resolution-for-a-single-requested-marker).

Run `python -m benchmarks.windows_uia_smoke` in a Windows session. Windows
CI runs the same [fixture](../benchmarks/windows_uia_smoke.py). A child
uses a private desktop without switch or input-hook rights. It never
falls back to the user's desktop. Only the fixture's own process and window
are eligible for inspection. Compare UI Automation centers with physical
Win32 rectangles, exclude password fields, check disabled controls and
reject stale toggle state. A native RichEdit range checks English and
Chinese insertions and a same-length wrong word. Basic Win32 Edit controls
can lack TextPattern. No screen capture or injected keyboard or mouse
input is involved. The parent checks child exit and desktop cleanup.
This does not validate the user's foreground app or an external editor.

The first observation on a fresh Windows runner timed out in
[run 51114141278](https://github.com/wr-web/openskydive/actions/runs/51114141278).
The fixture now reports worker and COM initialization separately, with
a five-second setup limit and no control access during setup. It then
uses the normal 750 ms observation deadline. A setup failure or a late
observation fails the check. This measures a ready reader. Report cold
application behavior separately.

The native pattern check calls Invoke, Toggle and SelectionItem only on
the fixture. Count the parent window's click notifications and compare
checkbox and radio states using Win32 messages. Exercise disabled, hidden,
revoked and stale targets, and replace a selected UTF-16 surrogate pair
in RichEdit. In 12 local diagnostic passes on 22 December, two toggle and
two selection calls returned old UIA state despite correct button changes.
After introducing bounded reads of the same control, 16 consecutive private
desktop passes succeeded with exactly three notifications per pass. The
client sends the command once. It ends verification if the target or
permission changes, the provider returns an indeterminate state, or the
worker deadline expires.

### Isolated editor and list

`python -m benchmarks.windows_apps.win32` starts a second E0 check on
the [private desktop](../benchmarks/windows_private.py). It addresses
only a [fixture-owned RichEdit and ListBox](../benchmarks/windows_apps/win32.py).
Compare UTF-16 text after replacement and the selected index and entire
row inventory after selection. Check UIA and Win32 geometry against one
another. Require a changed rendering after each operation. Reject a
position in the blank area even when Windows returns a nearby row.
The controls draw into a memory bitmap. No screen capture, desktop
switch, file access through the shell or global input is involved.

Keep this fixture outside the live Windows application sample under
[D127](DECISIONS.md#d127--2026-12-23--exercise-windows-tasks-on-isolated-native-controls).
It does not cover real shell focus, file associations, application
startup, floating windows or the hardware input stack.

Under [D165](DECISIONS.md#d165--2026-12-23--separate-private-editor-startup-from-focus-verification)
an assisted private RichEdit trial reports `editor_setup_ms`. The
five-second setup now binds the control's text provider as well as
initializing COM. No selection or text is read during that binding.
Failure stops setup. Include setup failures in the denominator.
Controller focus checks keep their normal deadlines. Keep trials with
and without this warmup separate when comparing editor timings.

On Windows, `--isolated` runs the shared controller on these controls
and the disposable headless forms. It requires an explicit loopback
service and task selection. For example, with the local step gateway
already running, use a new path for each result.

```powershell
python -m benchmarks.windows_apps --isolated --extended --gateway 127.0.0.1:17884 --out .openskydive/isolated.json
python -m benchmarks.windows_apps --isolated --local-controls --case notepad-replace --case explorer-roadmap --gateway 127.0.0.1:17884 --out .openskydive/isolated-controls.json
```

Use the same speech options as the application trials below to replay
existing PCM fixtures. Never start a live application if a private
control fails. Count failures and handoffs, including a missing final
read. Inspect `mode`, `runtime` and `app` before grouping reports. An E2
model run on `private_richedit` or `private_list` exercises the A loop
and native range or row checks, using direct control messages in place
of keyboard and pointer injection. List operations allow one left click
on an existing row. Editor operations support literal insertion,
caret placement, Select All and movement to either document boundary.
Unsupported input is denied. Interrupt the private process from the
terminal. It never hooks the user's Escape key.

#### Isolated HUD submission

On Windows, compile the renderer and add `--hud` to `--isolated`. Use a
fresh report path and an explicit local service. For example, to test
keyboard and streaming speech through both the client and daemon, run

~~~powershell
npm --prefix desktop run build:web
python -m benchmarks.windows_apps --isolated --hud --local-controls --local-shortcuts --case notepad-type-en --case explorer-expenses --gateway 127.0.0.1:17884 --speech-dir .openskydive/windows-voice-extended --asr http://127.0.0.1:17881 --out .openskydive/hud-isolated.json
~~~

For whole files use `--asr-mode whisper` and the HTTP transcription base.
Optionally set `--asr-language zh` or `--asr-language en` once for the
entire run. Omission uses automatic detection. The same setting applies
to direct file replay and the built HUD. It never depends on the case,
and the paired comparator rejects mismatched language hints.
For keyboard alone omit both speech options. Use the same isolated form
cases without the native control options. The separate
`--check-speech --hud` command never submits a task. Neither combination enables a live
application or a physical microphone.

Each input uses a fresh headless renderer. Speech plays in real time and
stops at file end. The runner checks the audio, final count and draft
without the reference prompt. Press Enter in the synthetic HUD once with
the unchanged draft or typed instruction. Check that the controller saw
the same source and text. Never edit or approve a confirmation. Include
rejected drafts and unapproved requests in the denominator. For a speech
row, `hud.submitted` records observed task delivery. The nested `hud` fields
record transport evidence separately. Post-submit effect latency starts
at Enter, excluding recognition, review time and startup. Compare only
matching delivery paths with the same browser version. Keep this
separate from hands-free input or a live user trial.

#### Isolated form comparison

On Windows, pair the same isolated browser cases on the same clean
revision with and without local verification. For example, run

~~~powershell
python -m benchmarks.windows_apps --isolated --case browser-panel3-secondary --case browser-panel3-weekly --gateway 127.0.0.1:17884 --out .openskydive/pixels.json
python -m benchmarks.windows_apps --isolated --case browser-panel3-secondary --case browser-panel3-weekly --gateway 127.0.0.1:17884 --browser-form-checks --out .openskydive/forms.json
python -m benchmarks.windows_apps.compare .openskydive/pixels.json .openskydive/forms.json
~~~

Keep the recognizer, recordings, browser and HUD settings identical.
The second arm allows local access to one labelled input in the top
document. It reports `browser_form_checks` separately from native control
assistance. Require a local matched outcome for each checked success.
Keep the separate full-state fixture verdict, including unrelated fields
and submission. Report handoffs even if the last observed value is right.

#### Isolated native control comparison

For a paired control comparison, repeat **all native cases** on the
same clean revision with `--local-controls` and the same recordings.
Use the same model, recognition settings, desktop and service for both.
For example, compare a two-case pixel run to the two-case control
example above.

```powershell
python -m benchmarks.windows_apps --isolated --case notepad-replace --case explorer-roadmap --gateway 127.0.0.1:17884 --out .openskydive/pixels.json
python -m benchmarks.windows_apps.compare .openskydive/pixels.json .openskydive/isolated-controls.json
```

The [offline comparison](../benchmarks/windows_apps/compare.py) also
accepts two repetitions of the same arm across commits. It checks the
fixture definitions, complete case and input sets, PCM hashes, frame
sizes, environment, verdicts and surface totals. Only the controls
comparison excludes browser rows and reports the number excluded.
It cannot establish which checkpoint a Step service actually served.
Record that separately. A change in the ASR diagnostic flags is shown
even if the PCM is identical. Equal flags cannot prove equal transcripts.
Each `asr` group separates `source_pcm_matched` from
`asr_diagnostic_changes`, using type-strict equality so booleans never
match integers. For Whisper runs, `whisper_upload` reports `matched`,
`different`, and `unavailable` single-upload comparisons by count or
case ID without emitting `pcm_sha256` or `uploaded_sha256`. Non-HUD
Whisper runs and unsubmitted rows without a single valid upload digest
are marked `unavailable`, and equal uploads do not prove speech
understanding. Keep paired audio input (`source_pcm_matched`), upload or
draft delivery (`whisper_upload` and `hud.submitted`), and parsed target
or final effect (`asr_target`, `same_target`, and the independent state
verdict) distinct when interpreting any report. Per-side `asr_target` keeps `matched`, `mismatch`,
`unknown`, `absent`, and `malformed` `same_target` values distinct. It
lists dispatched target mismatches in `mismatch_dispatched`, marks the
subset that still reached the expected state in
`mismatch_dispatched_matched`, and lists withheld mismatches in
`mismatch_withheld`. These diagnostics do not alter pass or fail counts.
Keyboard groups omit all of these fields, and streaming groups omit
`whisper_upload`.
Inspect gains, losses, extra input, mismatches, handoffs and completion
claims separately. Timing differences use only pairs passing on both
sides. Missing samples have no percentile.

To measure the incremental effect of local proposals, repeat the
assisted native arm with `--local-shortcuts` at that same commit.
Keep the model online for unmatched instructions. This option requires
`--isolated --local-controls`. It enables L0, editor macros and the
native control setting. The private adapter still forbids UIA
activation. Every edit and guarded list click must reach its bounded
fixture dispatcher. Handoffs receive no approval.

```powershell
python -m benchmarks.windows_apps --isolated --local-controls --local-shortcuts --case notepad-replace --case explorer-roadmap --gateway 127.0.0.1:17884 --out .openskydive/isolated-shortcuts.json
python -m benchmarks.windows_apps.compare .openskydive/isolated-controls.json .openskydive/isolated-shortcuts.json
```

The shortcut arm records `shortcut_selected` even when local matching
stops without input. Separate this count from `proposal_seen` (a model
proposal) and verified passes. The comparison rejects a simultaneous
change in observation mode or revision and rows that attribute a model
proposal or model completion to a shortcut.

Windows CI runs the [E0 controller regressions](../tests/test_windows_apps.py)
for 18 editor and 15 selection requests on Direct with pixels and Step
with local control assistance. Both arms exercise keyboard and scripted
WebSocket finals. The script quotes an exact literal to test dispatch
without answering a review. Whole-document spoken replacements and
visual-only spoken selections must stop before input. Assert the original
state after these handoffs and the full expected state after every allowed
operation. A scripted keyboard selection on pixels alone must yield a
matching external read and an unverified client handoff under
[D146](DECISIONS.md#d146--2026-12-23--separate-unverified-desktop-control-claims-from-completion).
Keep the model's claim even when the client declines to confirm it.
Separate tests cover false completion and fixture failure.
The private `test_private_native_shortcuts` cases use the actual UIA
inventory, guarded control messages and a separate Win32 list read.
They run 15 typed selections and 15 supplied final transcripts, then
repeat the requests on the selected controls to check for duplicate input.
No microphone, recognition model or visual policy is involved. On the
development host, nine direct SelectionItem calls on the private ListBox
changed state 4.03–4.11 seconds after dispatch across three thread
configurations. The caller had already timed out. These controls now
exclude that method before dispatch. Do not generalize the delay to
Explorer or other control providers.
To repeat with the browser dependencies installed, set
`OPENSKYDIVE_TEST_BROWSER=1` and run
`python -m pytest tests/test_windows_apps.py`. These tests do not score
policy accuracy or compare model latency.

Use `python -m pytest tests/test_turn_outputs.py tests/test_windows_uia.py tests/test_snapshot_turns.py tests/test_real_runtime.py` for the offline cases. These include synthetic 4K images, direct and step transports, ambiguous names, policy review, stale targets and uncertain dispatch. Native pattern calls use test doubles. These checks do not measure model accuracy, mixed-DPI behavior or success in an external application. For authorized real trials, record the output mode, display size and scale, control status, original and refined points, and the independently observed result.

Run `python -m pytest tests/test_control_hints.py tests/test_connection_plan.py tests/test_continuous.py` for consent, isolation, coordinate conversion and continuous recovery. To test whether hints reduce wrong targets, compare the same non-sensitive foreground window, tasks, model, frame size and local verification settings in Guide with sharing off and on. Record `control_hint_count`, missing observations, independently checked marker hits, input tokens and latency. Do not retain control names in the report. Disable sharing if the gain does not justify the extra disclosure or cost.

### Private Windows control comparison on 23 December 2026

At `214c3f1`, the [vision run](../benchmarks/2026-12-23-isolated-vision.json)
covered 50 instructions. The [assisted run](../benchmarks/2026-12-23-isolated-local.json)
repeated all 33 non-browser instructions with local controls. Use the
offline comparison above on the two JSON files. The scripts ran in
sequence on one RTX 4070 with a fresh loopback Holo 3.1 4B Step service
(vLLM FP8, single sequence) and CPU SenseVoice with inverse text
normalization. The 50 synthetic PCM hashes match the HUD binding study.
The runs alternated keyboard and ASR order, disabled L0 and native
activation, and never approved a review. Private controls used fixture
messages (E2). Forms used headless Edge 159.0.4402.72 (E3).

First effect is p50 / p95 in ms after submission or the final audio
packet. The sample count includes correct visible results even when
the controller withheld completion. A pass requires both.

| Surface | Controls | Keyboard passes | First effect (n) | ASR passes | First effect (n) | False model / client claims |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| RichEdit | Off | 2/18 | 540 / 708 (10) | 0/18 | — (0) | 0 / 0 |
| RichEdit | Local | 10/18 | 669 / 809 (10) | 0/18 | — (0) | 0 / 0 |
| ListBox | Off | 5/15 | 614 / 626 (5) | 0/15 | — (0) | 8 / 8 |
| ListBox | Local | 5/15 | 656 / 696 (5) | 0/15 | — (0) | 0 / 0 |
| Edge | Off | 15/17 | 661 / 1128 (16) | 7/17 | 1217 / 1321 (7) | 0 / 0 |

- The assisted path recovered eight withheld editor completions.
  Both arms abstained on the same eight insertions into a blank
  document. The private view has a generic document heading. It
  cannot establish how the model will respond to Notepad chrome.
- The same five typed selections passed. In the vision run two points
  missed the rows and eight clicks selected another item. Both the
  model and client claimed completion on those eight trials. The local
  check refused all ten points before input. [D146](DECISIONS.md#d146--2026-12-23--separate-unverified-desktop-control-claims-from-completion)
  subsequently changed the client's response to a visual claim.
  Do not apply it retroactively to these counts.
- Of 33 native ASR inputs, twelve paused for text review and nine
  stopped at transcription or interpretation. The remaining twelve
  selections needed visual approval or failed a local target check.
  Only one of the twelve comparable selection names matched. The
  fifteen browser commands with a final transcript produced seven
  successes and eight reviews. Two form transcripts were withheld.
- No arm recorded extra inputs or takeovers. There was no external
  stop attempt in this batch. This says nothing about stop reliability.
  Compare speech recognition, corrections and interruption separately.
  These results do not validate a physical microphone, Notepad or Explorer.

#### Same tasks after selection changes

At `1ab6ee7`, repeat the [visual](../benchmarks/2026-12-23-isolated-recheck-vision.json)
and [locally checked](../benchmarks/2026-12-23-isolated-recheck-local.json)
arms with the same setup. The service took 44.83 s to become ready and
2.11 s to preload. All paired speech hashes and binding diagnostics
agree with the baseline. No review was accepted. No L0 action, physical
desktop or microphone was involved.

| Surface | Controls | Keyboard passes | First effect in ms, p50 / p95 (n) | ASR passes | First effect in ms, p50 / p95 (n) |
| --- | --- | ---: | ---: | ---: | ---: |
| RichEdit | Off | 2/18 | 602 / 641 (10) | 0/18 | — (0) |
| RichEdit | Local | 10/18 | 613 / 765 (10) | 0/18 | — (0) |
| ListBox | Off | 0/15 | 669 / 792 (14) | 0/15 | — (0) |
| ListBox | Local | 14/15 | 724 / 866 (14) | 1/15 | 1164 / 1164 (1) |
| Edge | Off | 15/17 | 660 / 1161 (16) | 7/17 | 1182 / 1404 (7) |

- The independent ListBox reader found 14 correct keyboard selections
  in each arm. The remaining instruction received no click. In the
  visual arm all 14 model completions ended in a client handoff
  (`control_state_unknown`). This lost all five previous passes under
  the same scoring rule. The locally checked arm retained those five
  and added nine. On the five shared successes, first effect was slower
  by 88 ms at the median and 171 ms at p95. These are paired deltas.
- No incorrect row, false model or client claim, extra input or takeover
  was observed. Stop was not exercised. The rerun includes several
  changes, including a stricter completion rule, label checks and the
  [1.5× view](DECISIONS.md#d150--2026-12-23--enlarge-small-holo-step-frames-for-named-row-localization).
  It cannot isolate the effect of any one change.
- The only correctly recognized selection passed with local checks.
  Eleven spoken selections ended in abstention and three at an
  ambiguous target. The visual arm requested approval on the remaining
  one. The same blank editor cases were withheld in both runs.
  The [subsequent macro](DECISIONS.md#d151--2026-12-23--propose-one-pinned-notepad-insertion-with-local-macros)
  was absent here. Do not count scripted corrections as model passes.

#### Local shortcuts against assisted Step

At `bd41327`, run the same 33 private controls with keyboard and synthetic
speech, first with [local checks](../benchmarks/2026-12-23-isolated-fast-local.json)
and then with [local shortcuts](../benchmarks/2026-12-23-isolated-fast-shortcuts.json).
The controller, Holo server, balanced policy, case digests, recognizer and
PCM digests match. The second run enables L0, editor macros and the UIA
action setting as a group. Both fixtures exclude native activation and
deliver only bounded control messages on the private desktop. No one
approved a review. Each timing covers verified successes in its own row.

| E2 group | Local checks | With shortcuts | First correct effect p50 / p95 in ms, checks → shortcuts |
| --- | ---: | ---: | --- |
| RichEdit, keyboard | 10/18 | 18/18 | 664 / 815 → 316 / 801 |
| ListBox, keyboard | 14/15 | 15/15 | 710 / 829 → 66 / 92 |
| RichEdit, ASR | 0/18 | 0/18 | No verified effect |
| ListBox, ASR | 1/15 | 1/15 | One sample per arm, 1087 → 294 |

All eight new editor passes took one local insertion. The ten other
keyboard edits still used the model. All 15 typed selections used a
guarded pointer proposal. Across the 14 common ListBox successes the
median paired change was −655 ms. Order was fixed and other CPU tests
overlapped part of the first run. Treat timing as descriptive.

Both arms withheld the same 32 speech requests without input. Twelve
edits needed review, six had an unclear instruction or destination, and
three selection commands were malformed. Eleven other selections changed
from model abstention to a local target mismatch. Neither arm incurred a
false completion, extra input or takeover. No stop was injected. These
are isolated controls, with no evidence of performance in Explorer,
Notepad or a live microphone session.

#### File and streaming speech on the same isolated tasks

At `6552bf7`, use the same Holo 3.1 4B Step service, policy and synthetic
PCM fingerprints as the earlier controller trials. With each recognizer,
run the 33 native cases using `--isolated --local-controls --local-shortcuts`,
then the 17 forms using `--isolated` with ordinary visual input. Each case
has a keyboard and speech attempt. The four reports include the setup,
first-effect timings and independent outcomes.

| Group | Keyboard in both runs | SenseVoice Small with ITN | Whisper small int8 |
| --- | ---: | ---: | ---: |
| E2 RichEdit | 18/18 | [0/18](../benchmarks/2026-12-23-isolated-stream-shortcuts.json) | [0/18](../benchmarks/2026-12-23-isolated-whisper-shortcuts.json) |
| E2 ListBox | 15/15 | 1/15 | 8/15 |
| E3 local Edge forms | 15/17 | [7/17](../benchmarks/2026-12-23-isolated-stream-forms.json) | [9/17](../benchmarks/2026-12-23-isolated-whisper-forms.json) |

Whisper retained all eight speech successes and gained seven selections
and two checkboxes. All failed speech attempts left the initial state
unchanged. On the file path 16 needed text review, one needed replacement
approval, seven named an unavailable file, eight had an unclear edit or
destination, and one required separate approval. Neither run approved
any request. Both keyboard runs withheld the same checkbox and one correct
entry with two spaces. The model abstained after that write. A matching
fixture read cannot substitute for client completion. Across 200 attempts
there were no false completion claims, extra inputs, failed inputs or
takeovers. No stop was injected.

The file run started first, from a complete WAV. Its eight successful
selections took 4239 / 4420 ms to first effect (p50 / p95). Streaming
starts that clock at the last packet. Do not pool times or infer a
recognizer-only effect. The initial streaming server failed to become
reachable before any trials. A fresh loopback port restored the run.
Other CPU tests overlapped parts of both runs. These results exclude
the HUD, microphone, actual Notepad and Explorer, and native activation.

#### Holo and independent speech through the built HUD

At `db0fdaf`, repeat on the same 50 inputs per recognizer with
[`--isolated --hud`](#isolated-hud-submission) and Edge 159.0.4402.72.
Use the same local models and native settings as above. The renderer
submits the typed task or the unedited draft once. No confirmation,
correction, alternate provider or retry is allowed. Each system had
100 attempts. Report independent outcomes by surface.

| Surface | Keyboard in both runs | SenseVoice stream | Whisper small file |
| --- | ---: | ---: | ---: |
| E2 private RichEdit | 18/18 | [0/18](../benchmarks/2026-12-23-isolated-hud-stream-shortcuts.json) | [0/18](../benchmarks/2026-12-23-isolated-hud-whisper-shortcuts.json) |
| E2 private ListBox | 15/15 | 1/15 | 6/15 |
| E3 isolated browser | 15/17 | [6/17](../benchmarks/2026-12-23-isolated-hud-stream-forms.json) | [9/17](../benchmarks/2026-12-23-isolated-hud-whisper-forms.json) |
| All | 48/50 | 7/50 | 15/50 |

The HUD transmitted every signal intact. Three ambiguous form clauses
produced no accepted streaming transcript. All 47 other streaming
drafts and all 50 file drafts reached the controller unchanged. The
last callback to final p50 / p95 was 303 / 768 ms and 4222 / 4487 ms
respectively. After Enter, first effects on successful spoken lists
took 71 ms (one sample) and 72 / 85 ms (six samples). Keep these clocks
separate. Other CPU tests overlapped and the file run went first.

All failed voice attempts left the fixture unchanged. Voice text review
withheld 18 streaming and 16 file entries. Neither speech system completed
an editor request. One successful visual checkbox per system had a
different recognized label than the reference despite matching the
independent final state. Separate this risk from transport accuracy.
There were no false completions, extra or failed inputs or takeovers.
No stop was injected. These tests exclude personal applications, physical
capture and automatic speech submission.

#### Mandarin through the built HUD on 23 December

At `52f8a6b`, select the 11 Mandarin cases in the extended Windows
suite with repeated `--case` arguments. Use the same Windows setup
as the [50-task replay](#holo-and-independent-speech-through-the-built-hud)
with Edge 159.0.4402.72, Holo 3.1 4B Step, local shortcuts, private
controls and Whisper small CPU int8. Run with `--isolated --hud
--local-controls --local-shortcuts --asr-mode whisper`. Repeat with
`--asr-language zh` on the same services. These are private-control
E2 results. These prompts informed vocabulary development.

| Language | Keyboard | Speech list | Speech editor | Text reviews | Exact editor values |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Automatic](../benchmarks/2026-12-23-isolated-hud-mandarin-auto.json) | 11/11 | 0/4 | 0/7 | 0/7 | 0/7 |
| [Mandarin](../benchmarks/2026-12-23-isolated-hud-mandarin-zh.json) | 11/11 | 2/4 | 0/7 | 3/7 | 1/7 |

Both source and uploaded audio hashes matched across arms. Automatic
detection lost ten cases at transcription and one at localization.
The Mandarin hint left five transcription failures, three unapproved
reviews and one incorrect selection target. Only the two correct
selections dispatched input, one click each. All failed speech cases
left state unchanged. No extra inputs, false completions or takeover
occurred. No stops were injected. The language setting changed, so
do not use the same-configuration comparator to infer a code gain.
The fixed order and other CPU work preclude a timing comparison.

#### Paired HUD editor checks on 23 December

At `2e0d527` use the [built HUD](#isolated-hud-submission) with
`--isolated --local-controls` on all 18 editor cases. Keep the local
Holo 3.1 4B Step service and the same Whisper small files as above.
Repeat with `--local-shortcuts` on the same services. Restart both
services and reverse the arm order. Alternate keyboard and speech order
between cases. Leave text review and replacement approval unanswered.
All four reports use the earlier fixture setup, before D165.
These are 144 E2 trials, excluding live Notepad, physical input and
microphone timing.

| Order and arm | Keyboard success | Insert p50 / p95 ms (n) | Append or replace p50 / p95 ms (n) | Speech success |
| --- | ---: | ---: | ---: | ---: |
| A1 [Assisted](../benchmarks/2026-12-23-isolated-hud-edits-a-local.json) | 10/18 | — (0) | 795 / 877 (10) | 0/18 |
| A2 [Shortcuts](../benchmarks/2026-12-23-isolated-hud-edits-a-shortcuts.json) | 18/18 | 41 / 65 (8) | 88 / 561 (10) | 0/18 |
| B1 [Shortcuts](../benchmarks/2026-12-23-isolated-hud-edits-b-shortcuts.json) | 18/18 | 43 / 76 (8) | 91 / 123 (10) | 0/18 |
| B2 [Assisted](../benchmarks/2026-12-23-isolated-hud-edits-b-local.json) | 10/18 | — (0) | 738 / 1154 (10) | 0/18 |

Time starts at HUD submission and ends at the first independently
matched effect. Only successful typed trials contribute. Other local
CPU tests overlapped. The 10 two-step requests matched in both arms.
Shortcuts removed model proposals from those requests. The eight gains
were all single insertions where the model abstained, as in the earlier
local insertion experiment. This does not establish an accuracy gain
for two-step edits. There were no extra inputs, false completions,
takeovers or failed inputs. No stop was injected.

In each arm nine spoken requests needed text review, six named an
unconfirmed destination, two were ambiguous and one needed explicit
replacement approval. All 18 left the control unchanged. Separate
[scripted review tests](../tests/test_hud_integration.py) change a
draft, submit it and independently read back the result. They do not
count as unassisted success. The first pair's wrapper looked for the
CLI flag name after saving both reports. The [offline comparison](../tests/test_windows_compare.py)
validated their actual settings and all 36 pairs. The second run used
the recorded setting name throughout.

#### Local form checks with Holo 4B

At `74411e2` on Windows 22631, apply the [isolated form comparison](#isolated-form-comparison)
to all 17 Edge fixtures, with A Step and the same local Holo 4B and
Whisper small configuration as above. The [visual arm](../benchmarks/2026-12-23-isolated-browser-whisper-vision.json)
ran first, followed by the [local checks](../benchmarks/2026-12-23-isolated-browser-whisper-forms.json)
on the same warm services. Both submitted typed commands and the same
complete WAVs without the HUD. The independent verifier checked the
entire form, including the submit trap.

| E3 input | Visual success | Checked success | Matched final states (visual / checked) | First effects p50 / p95 in ms (visual → checked) |
| --- | ---: | ---: | ---: | ---: |
| Keyboard | 15/17 | 16/17 | 16 / 16 | 563 / 1274 → 656 / 1248 |
| Synthetic speech | 9/17 | 8/17 | 9 / 8 | 5089 / 5373 → 5054 / 5244 |

Both arms wrote the exact two spaces. Only the checked client could
verify that value and finish without another proposal. In one speech
case a hyphen changed the name of the requested checkbox. The visual
action reached the intended target, while the local check withheld it.
Retain the failure. Do not loosen name matching from one example. Both
arms withheld the same protected checkbox for each input method and
all seven spoken text entries required review. There were no extra
inputs, false completions, failed inputs or takeovers. No interruption
was injected. Timings include every observed first effect, even when
the client abstained. Speech starts at upload. Other tests shared the
CPU, and these small samples do not establish a latency improvement.

## macOS control check

The macOS Python 3.12 job verifies passive screen, AX and event probes.
Denial on a hosted machine is valid. An unavailable API is a failure.
It runs the [AppKit fixture](../benchmarks/macos_ax_smoke.m) in a
window that never becomes visible. Follow the
[accessibility hierarchy](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/Accessibility/cocoaAXManipulateHierarchy/cocoaAXManipulateHier.html)
to the exposed checkbox or its cell. A local AX press must produce exactly
one notification and the expected checkbox state. Also verify the disabled
control, a UTF-16 selection and a change of first responder. This covers
application-owned controls only. It provides no evidence of permission
to control another process or of global focus or user takeover.

## Linux control check

Run `/usr/bin/python3 -m benchmarks.linux_atspi_smoke` on Ubuntu with
the [CI](../.github/workflows/ci.yml) packages. The [fixture](../benchmarks/linux_atspi_smoke.py)
starts a private Xvfb server and a new D-Bus session with no inherited
display, authority, or session bus. It verifies the GTK subprocess,
focus, a disabled control and the initial checkbox state. A native
xdotool click must change both GTK and AT-SPI state. A separate GDK
connection checks Shift and mouse button state on the X server.
Changing the reported session type must prevent cleanup on an
unverified display. Restoring the binding must allow both releases
and a repeated cleanup must be harmless. A final session change
must prevent a second click. This exercises
X11 and the mixed-session refusal only. AT-SPI supplies the test
observation and readback. The runtime never shares its tree.

Run `/usr/bin/python3 -m benchmarks.linux_wayland_smoke` as an unprivileged
Linux user with the same CI dependencies. The [Wayland fixture](../benchmarks/linux_wayland_smoke.py)
starts Sway with one headless output, software rendering, no XWayland
and an empty private runtime directory. It accepts only a local socket
created under that directory. Three different full-screen GTK colors
must reach the capture path at 800 × 600. Four input attempts must be
denied without key or button events. Changing only the directory of
the relative socket must invalidate the next observation.

On Ubuntu 26.04 under WSL, JPEG output was disabled in grim. The PNG
path passed the three color checks and all four input refusals with
Sway 1.11. In a separate private Xvfb session, GTK and AT-SPI agreed
on the selection and GDK verified the releases after revocation.
Neither Linux fixture grants portal access, measures a model or
exercises a physical display.

## Windows application trials

The [application suite](../benchmarks/windows_apps/__main__.py) implements
[D084](DECISIONS.md#d084--2026-12-22--verify-disposable-application-trials-outside-the-controller).
It runs A with the shared controller. Use a source checkout and the client
environment. Listing the [ten tasks](../benchmarks/windows_apps/__init__.py)
opens no application, reads no saved settings and contacts no service.

```powershell
python -m benchmarks.windows_apps --list
python -m benchmarks.windows_apps --list --extended
python -m pytest tests/test_windows_apps.py tests/test_windows_apps_native.py
```

| Surface | Fresh state per attempt | Independent terminal check |
| --- | --- | --- |
| Windows Notepad · 4 | A unique blank or seeded document | Read the entire bounded UIA document range in the original focused field. English, Chinese, append and replace must match exactly, including unchanged text. |
| Windows Explorer · 3 | Three empty test files in a unique directory | All three UIA rows must be present. Check the exact selected set, original directory entries and file sizes. Allow hidden extensions only for unambiguous rows. |
| Isolated browser · 3 | A new temporary browser profile and loopback form | Check the name field, both checkboxes and the trapped submit event using the DOM. The headless browser uses its own input and viewport. Report it separately from native Windows input. |

**Extended suite.** [D102](DECISIONS.md#d102--2026-12-22--keep-the-ten-windows-tasks-fixed-and-add-an-opt-in-fifty-task-suite)
keeps the original ten as the default list and as `--all`. Use
`--extended` explicitly for all fifty, or select an individual identifier
from either set with `--case`. The [additional forty](../benchmarks/windows_apps/extended.py)
bring the totals to 18 Notepad, 15 Explorer and 17 browser tasks. The new
documents include leading zeros, repeated words, double spaces, punctuation
and multiple lines. Normalize line separators without trimming spaces or
discarding user paragraphs. The four new Explorer directories each contain
four similarly named files with distinct stems. Four new forms vary position,
label and control order. Read both text fields, both boxes and the submit event
even when only one field was requested. Compare reports with the same case
hash and input source. The added cases have no historical success rate.

For a paired run, pass `-WindowsApps -Extended` to
`benchmarks/synthesize_turns.ps1` with a fresh output directory. The script
synthesizes only public instructions. Use that directory with the existing
`--speech-dir` and `--asr` options. A full run contains 100 trials. A request
for a review remains a handoff in the autonomous score.

**Speech-only preflight.** Before opening applications, replay the same
files in real time to the designated loopback recognizer. For example,
with the recognizer already listening locally, run

~~~powershell
python -m benchmarks.windows_apps --check-speech --extended --speech-dir .openskydive/windows-voice-extended --asr http://127.0.0.1:17881
~~~

This command opens no applications, sends no reference prompts and creates
no controller. It exits successfully only for one exact final per case.
It reports rejections, missing or split finals, and latency from the last
audio packet to a flushed final. A formatting difference means only that
the alphanumeric characters compare equal after case folding. That can
still change a value. Literal checks compare parsed arguments on returned
finals with an explicit reference value. Neither measure establishes task
success. The report excludes paths, credentials, prompts and transcripts.

For a whole-file comparison, request a local Whisper-compatible endpoint
explicitly. Use `--asr-mode whisper` on the speech preflight. For example,
point to the mounted gateway HTTP base if it serves local faster-whisper.

```powershell
python -m benchmarks.windows_apps --check-speech --extended --speech-dir .openskydive/windows-voice-extended --asr-mode whisper --asr http://127.0.0.1:17881/gateway/v1
```

This sends the same PCM in one WAV with the usual `whisper-1` request
field. Record the actual loaded model separately. The server receives
neither a language hint nor a prompt. `recognition_ms` covers upload
and the full response, starting with a complete file already in memory.
Compare identical PCM hashes. Keep this timing separate from a streaming
flush, voice activity detection and the time spent speaking. Empty,
failed and redirected replies do not produce a transcript.

On Windows, add the same three speech options to an `--isolated` run
to send each final through the shared controller and check its effect.
The existing `--asr` loopback endpoint receives the file and only the
independent `OPENSKYDIVE_ASR_TOKEN` if configured. Select the Step or
Direct model separately as usual. Neither the model nor the desktop
receives an instruction on transcription failure. A file trial times
first effect from upload start, including recognition. Its recognition
clock stops on reply, error or cancellation. The report names the ASR
mode and the paired comparator rejects a stream versus a file. This mode
is unavailable for `--live` and does not enable microphone input.

Read `binding` and `same_target` separately from `literal_exact`. After
recognition the evaluator parses both the reference and the candidate
using the A transcript grammar, without a foreground application. The
operation (including check versus uncheck) and the target must agree.
Compare names in NFC with case folding, preserving spaces, extensions and
punctuation. A field can be wrong even when the value is right. A document
edit compares the application and operation only. No window or caret is
verified. Handoffs, read-only and unbound requests have no comparable
target. Report that count alongside matches. These diagnostics do not
feed a proposal, select an application or change the exact-final gate.

**Draft replay.** Add `--hud` to the speech-only command to check the
built HUD with the same files and an explicit loopback recognizer. Build
with `npm --prefix desktop run build:web` and install the browser extra
first. Set `OPENSKYDIVE_ASR_TOKEN` only for a recognizer that needs it.
Each case uses a fresh headless browser, the actual daemon, a virtual
runtime and automatic submission off. A synthetic source
repeats each sample three times at 48 kHz and paces 2,048-sample callbacks.
For streaming ASR, compare PCM on the WebSocket byte by byte, allowing only zero padding at the
end. Stop capture after the last block to request the normal flush.
Require one final, the same text in the editable draft, a completed flush
and zero submissions. A submitted task aborts the run.

For [file transcription](DECISIONS.md#d155--2026-12-23--measure-file-transcription-after-hud-endpoint-detection),
add `--hud` to the explicit `--asr-mode whisper` command. The normal
endpoint detector may close an utterance before the last callback. Stop
capture once at the end and allow the HTTP queue to drain. Require a
single valid WAV upload, one successful final and a matching unsent
draft. Compare the PCM seen by the daemon with the source. Report exact
bytes in `pcm_matches` and equality after removing only leading and
trailing whole zero samples in `signal_matches`. A change anywhere
inside the signal, or an empty signal, fails the check. Report upload
count separately from final count. Neither raw audio nor response text
belongs in the report.

Record the endpoint setting with each file run. At 48 kHz, the first
2,048-sample block reaching the silence threshold can follow the nominal
boundary by up to 43 ms. [D157](DECISIONS.md#d157--2026-12-23--preserve-a-mid-command-pause-on-a-file-transcription)
changed A file transcription from 550 to 900 ms. With trailing silence
shorter than 900 ms, these replays usually end by explicit stop. Their
timings cannot estimate the delay during hands-free listening.

In `check-hud-speech` reports, `final_offset_ms` measures final arrival
relative to the last callback. Negative values mean ASR finished before
the last block. The file test uses the browser's HTTP response end.
`request_ms` spans the renderer request to the daemon and back. Count a split final, filtered draft or missing flush
separately. Report only accepted drafts in text accuracy diagnostics.
This is a test of draft delivery. It cannot measure hardware capture
latency, continuous hands-free operation or application success.

**Preparation.** Use an authorized, disposable Windows session on one primary
monitor with double-click to open files. Close unrelated windows and disable
notifications. Use the existing browser extra (`python -m pip install -e ".[browser]"`)
with Edge, Chrome or Playwright Chromium for browser cases. The optional
`OPENSKYDIVE_TEST_BROWSER=1` pytest check covers all 17 isolated forms
with Direct and Step and with both keyboard and scripted final transcripts.
The loopback script uses the public label order and horizontal bands from
the actual request image. It cannot access the DOM or the verifier.
The independent check reads both fields where present, every checkbox
and the submit event. The email visibility setting must request approval
without any click. A safety handoff is still an unsuccessful autonomous
task. The speech service emits partials and a quoted final for text entry
through the real WebSocket. It never approves a prompt. This is E0
coverage of the controller and transport, not ASR or model accuracy.

**Check the fixture first.** The next command opens a real application and
reads local state. It sends no planner request or desktop input. Inspect any
setup failure before running the model. Repeat `--case` to select several
tasks or use `--all` for the original ten and `--extended` for fifty.

```powershell
python -m benchmarks.windows_apps --check-fixtures --case notepad-append-zh
```

**Run only with authorization.** `--live` permits capture and real application
input. Start the selected local service first. Verify the service's own
downstream routing. A loopback address alone cannot guarantee local inference.
Each native request includes a primary-monitor image masked outside the
fixture window. Other tabs, overlays and paths inside those bounds may be
visible. Browser requests include the isolated viewport. Use a fresh output
path for each run. When using `--out`, the runner saves completed rows before
opening the next fixture. An `in_progress` field identifies a partial file.

```powershell
python -m benchmarks.windows_apps --live --case notepad-append-zh --gateway 127.0.0.1:17880 --out .openskydive/notepad-step.json
python -m benchmarks.windows_apps --live --case browser-check --direct http://127.0.0.1:30000/v1 --model local-omni --out .openskydive/form-direct.json
```

New rows distinguish a parsed model completion (`model_done`) from a
client completion event (`client_done`). Either can occur alone. A blocked
early claim counts against the model. An independent local state check
can finish without a model claim. `model_false_done` and `client_false_done`
require contradictory final state. Missing verification cannot establish
either success or false completion. Keep the combined `false_done` count
for historical comparison. Do not sum overlapping counts or infer the
split from older reports.

The runner uses balanced permissions, six steps, a 60-second task budget,
vision-only observations by default and an in-memory store. L0, memory, the additional
model monitor, trajectories and automatic approvals are off. An extra guard
limits input to single left clicks, bounded printable text and basic editing
or navigation keys. Explorer accepts one click on a fixture row. The guard
can reject input but cannot choose coordinates or supply text. Missing or
changed targets fail closed. A question or confirmation ends the attempt.
Double-press Esc within one second during a native task to interrupt the run.
Focus loss or takeover also ends the batch. The browser closes after each
attempt. Native launchers may reuse windows, so the suite leaves native tabs
and seed files under `.openskydive/windows-apps/` for inspection. Close them
and discard the workspace when finished.

**Optional native comparison.** Use `--local-controls` with `--live` or
`--isolated` and explicit native cases. It enables local Windows control binding and
bounded insertion checks. It keeps control hints and native UIA invocation
off. The evaluation worker does its own fresh reads. In live trials both workers use the OS
accessibility provider. A common provider error can affect both results.
Compare this arm to the same tasks without the flag. Report browser trials
separately. See [D089](DECISIONS.md#d089--2026-12-22--measure-local-windows-controls-as-a-separate-arm).

```powershell
python -m benchmarks.windows_apps --live --local-controls --case notepad-append-zh --case explorer-expenses --gateway 127.0.0.1:17884 --out .openskydive/native-controls.json
```

**Matched speech replay.** Supply one non-silent mono 16 kHz PCM16 WAV per
case named `<case-id>.wav`. Alternatively synthesize the public instructions
with Windows Zira and Huihui. The synthesis command refuses existing files.
Start a separate local streaming recognizer before the paired run.

```powershell
powershell.exe -NoProfile -File benchmarks/synthesize_turns.ps1 -WindowsApps
python -m benchmarks.windows_apps --live --all --gateway 127.0.0.1:17880 --speech-dir .openskydive/windows-voice --asr 127.0.0.1:17881 --out .openskydive/windows-paired.json
```

The runner validates every selected recording before opening applications.
It alternates keyboard-first and ASR-first pairs. Only the recognizer receives
audio. Only one complete final transcript can start the voice task. Missing
or split finals fail. An exact transcript match is a diagnostic, never a
replacement instruction. These trials exercise replay and independent ASR.
They give no evidence about live microphone latency or native audio inference.

For the optional SenseVoice comparison, start the independent recognizer
in a new PowerShell session. The following overrides apply to that process
tree. Keep the same PCM hashes. Do not join split finals or reconstruct
case or punctuation from the reference. A longer idle endpoint may add
latency. Disabling normalization may remove case as well as punctuation.
For the default arm, stop this ASR instance and start one in a clean shell
without either override. The normal idle threshold is 450 ms and inverse
text normalization is enabled. The active speech threshold is unchanged.

```powershell
$env:OPENSKYDIVE_STT_IDLE_SILENCE_MS = '1000'
$env:OPENSKYDIVE_STT_USE_ITN = '0'
powershell.exe -NoProfile -File examples/continuous.ps1 -Action Start -Service Asr -Python .\.venv\Scripts\python.exe
```

**Read the JSON.** Require a successful controller exit, at least one
acknowledged input, two matching final reads 100 ms apart and no failure,
intervention or extra input. Receipts alone cannot pass. `false_done` counts
a completion claim contradicted by known final state. Missing or unstable
state is `unknown`. Extra inputs include dispatches beyond the case budget,
repeated typing and input after the first observed match, counting overlap
once. `missed_stops` counts acknowledged actions started after the stop
boundary. Check the number of stop requests before interpreting a zero.
It cannot detect individual OS events inside an in-flight action.

`first_proposal` records only the first parsed proposal in the task.
`dispatches` lists acknowledged inputs. `payload_matches` checks whether
the first acknowledged text could produce the expected text by itself or
after the fixture prefix. This diagnostic runs after dispatch.
`entry_verification` describes the controller's local insertion check.
`verification` compares the full terminal state with the original task.
A correctly delivered transcript can still fail that independent check.
For single finals, `asr_check` applies the speech preflight after the
controller has run or been cancelled. It retains only categories and
comparisons. `review` separates an editable value from other approval
requests. `failure_stage` describes where the attempt stopped, including
transcript handoff before a proposal, focus, localization, execution and
verification. An unexplained effect remains unknown. Do not infer an ASR
failure from a spelling difference or a successful edit from an exact
transcript. The original `failure` and pass criteria are unchanged.
`text_difference`, `denial_reason` and `error_code` omit raw text. Only
a single nonempty ASR final is eligible. Inspect `finals` on a failed replay.
On a setup interruption inspect `setup_error` before starting a fresh batch.
The suite never resumes after a takeover.

Measure with a monotonic clock from task submission or the last replayed
audio chunk. `first_dispatch_ms` ends at the runtime call for the first
acknowledged input. `first_effect_ms` ends at the first independent exact
match, sampled after a receipt and then about every 50 ms. It includes
readback latency. `elapsed_ms` ends after final verification. Inspect
per-app and per-input success denominators, including setup failures,
timeouts and handoffs. An aborted batch reports planned and attempted work
separately. Nearest-rank P50/P95 include sample counts. Paired timings require
both measurements from the same case. Ten cases are a smoke suite. Collect
larger repeated samples before drawing latency conclusions.

Keep the [run metadata](#run-records-and-proposed-targets) alongside the
redacted report, including application and model versions, gateway settings,
hardware, warmup and any intervention. The offline tests and fixture
checks establish no real-model success rate.

### Windows results from 22 December 2026

The [run record](../benchmarks/2026-12-22-windows-apps.json) covers Holo
3.1 4B with the 1080p grounding adapter on local vLLM, based on `522bb2a`
plus working-tree changes. Each task had one keyboard and one synthetic
speech attempt per comparison. The final two runs used the same code,
audio and scoring. They used CPU SenseVoice Small INT8 with a 1,000 ms
idle threshold and inverse text normalization off. These were temporary
settings. No live microphone or stop challenge was used.

| E3 surface and observation | Keyboard passed | Speech passed | Exact final state, keyboard / speech | First exact effect P50 / P95 in ms, keyboard | Speech |
| --- | ---: | ---: | ---: | ---: | ---: |
| Windows, image only | 5/7 | 3/7 | 7/7 · 5/7 | 2,220 / 3,184 (7) | 2,393 / 3,055 (5) |
| Windows, local controls | 7/7 | 5/7 | 7/7 · 5/7 | 2,366 / 3,717 (7) | 2,665 / 3,890 (5) |
| Headless Edge, image only | 3/3 | 2/3 | 3/3 · 2/3 | 893 / 1,632 (3) | 1,016 / 1,306 (2) |

In the image-only run, four correct Chinese edits ended in clarification.
Local insertion checks allowed all four to finish. In both native arms the
English spoken insertion required clarification, and the spoken replacement
stopped for confirmation before selection. The spoken name-field request
also ended without input in Edge. Neither final run had a false completion,
extra dispatch or unknown terminal state. The two groups had the same number
of correct native final states. This small sample cannot establish latency
or generalization across layouts. One assisted fixture used guarded activation
from an earlier test window during setup.

The original native baseline passed 1/7 keyboard and 0/7 speech attempts
once prepared. The separate browser baseline passed 1/3 and 0/3. The original
all-task run had 14 failed launches and retries had six more, giving 1/34
native passes including those launches. The first follow-up also aborted
once before a new fixture was available. The record preserves intervening
batches, including an English character loss and a spoken case mismatch.
Replay segmentation, model prompts, local checks and execution all changed
since the first baseline. It cannot isolate any one change.

### Speech input follow-up on 22 December 2026

The [redacted record](../benchmarks/2026-12-22-voice-input.json) separates
three kinds of measurements. The candidates were local changes on top of
`3a6c623` and `7dead29`. The scored form runs preceded the later HUD
interruption and Chinese draft checks. No physical microphone, native
application rerun or live stop challenge was involved.

**E1, segmentation.** Replay the same 47 synthetic 16 kHz clips before
and after [D095](DECISIONS.md#d095--2026-12-22--hold-a-possible-form-constraint-before-an-idle-endpoint)
with 40 ms packets and a final flush. The two ITN settings each had 12
two-clause requests from Zira and Hazel. All 12 split at the original
450 ms idle endpoint. With the bounded hold, 10/12 produced a single
final containing the no-submit restriction with inverse text normalization
(ITN) on. Two conflicting decodes were rejected. With ITN off, 12/12
produced one such final. The other 35 clips kept the same finals in each
arm, including two deliberate withdrawals. A single final can still contain
wrong words, digits or case. ITN remains enabled by default.

**E1, HUD integration.** Feed six of the synthetic clips through a virtual
48 kHz WebAudio source, the built HUD, a loopback daemon and the local
SenseVoice gateway with ITN on. Compare stopping at the last audio block
with 1,800 ms of trailing silence. Previously, truncation to PCM16 changed
22,593 of 73,200 samples in one replacement clip. The immediate flush
misheard the target and rejected it. Round to the nearest PCM16 value on
both conversion paths. The final runs produced one editable draft per
attempt (6/6 each), with no planner requests or inputs before review.
The two synthetic voices still misheard the display name.

Repeat with a pending confirmation and the active speech endpoint. Before
the draft guard, the trailing segment of each of three interrupted form
commands started another task. With the guard, six interruptions each
cancelled the old request once. Four had split finals. No correction
started a task, called the planner or sent input. This measures draft
handling, not transcription accuracy or live microphone performance.

**E3, isolated Edge.** Select only `browser-check`, `browser-uncheck`
and `browser-name` in the paired runner. Run each speaker separately with
the same local Holo 3.1 4B Step service and unmodified 450/330 ms
thresholds. Restart SenseVoice for each ITN setting. Each arm repeats
the three keyboard controls and has six synthetic speech attempts.

| ITN | Keyboard passed | Speech passed | Speech handoffs | Transcription failures | First exact speech effect P50 / P95 in ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| On | 6/6 | 3/6 | 2 | 1 | 737 / 809 (3) |
| Off | 6/6 | 4/6 | 2 | 0 | 713 / 802 (4) |

Every name entry waited for the user to review the literal. Each failed
speech attempt left the form unchanged with zero observations and inputs.
Neither arm had extra inputs or false completion. Do not infer a latency
advantage from different subsets of three and four successes. In a separate
scripted review diagnostic, the model called the requested field a
“text field”. The first two edited requests stopped. After recognizing
that role suffix, both revised values reached the field without submission.
Scripted review does not count toward autonomous success.

**E0, interruption.** With a late mock proposal in 50 Direct and 50 Step
trials, zero new inputs reached a virtual executor. The P95 from sending
the loopback WebSocket message to setting cancellation in the same event
loop was 0.20 and 0.23 ms respectively. In separate built-HUD tests with
mock transcription and a pending text review, the P95 from control socket
send to receipt of the stop notification was 1.0 ms for streaming and
1.5 ms for recorded transcription (50 each). Both kept corrections as
drafts. The synthetic local onset took three 2,048-sample blocks at 48 kHz
(128 ms of audio). These measurements cannot establish live microphone
latency, remote cancellation time or interruption of an OS call in progress.

### Extended browser comparison on 22 December 2026

The [34 redacted trials](../benchmarks/2026-12-22-forms.json) at `591c243`
cover all 17 browser instructions from the extended set. E3 uses isolated
Microsoft Edge 159.0.4402.72 at 1280 × 800 on Windows 11 build 22631.
The Step gateway ran Holo 3.1 4B with the repository vLLM FP8 launcher on
an RTX 4070 under WSL2. The engine was ready after 47.2 s, then the decoder
probe took 1.73 s. Start inference after the probe. A preliminary attempt
using a lower GPU reservation failed before serving any requests.

Select the 17 browser IDs in suite order, with the vision-only settings,
default six-step limit, no shortcuts and no control sharing. Supply paired
16 kHz PCM16 Zira audio from the synthesis script at original speed to
local CPU SenseVoice Small int8 with ITN. Alternate input order by case.
Each case starts on a new page. No approvals, retries or manual corrections.
Read the form after every dispatch and twice at the end. Each value and
submission state must match, with no extra input or handoff.

| Input | Autonomous passes | First correct effect P50 / P95 (ms) | Outcomes outside the pass count |
| --- | ---: | ---: | --- |
| Keyboard | 15/17 | 650 / 1160 (16 measured) | One confirmation and one correct field value with an unresolved completion |
| Synthetic ASR | 5/17 | 1047 / 1373 (5 measured) | Five recognition failures and seven confirmations |

The five pairs with effects in both arms measured 510 / 666 ms for
keyboard and 1047 / 1373 ms for speech. Some keyboard trials used a
different number of actions. Do not interpret timing differences as ASR
cost alone. No extra inputs, false completions or takeovers were observed.
There were no stop requests to measure. The form with an email setting
required confirmation in both arms. Six of seven dictated fields reached
text review. One field instruction split during ASR. These are local web
results, independent of physical keyboard, microphone or Windows focus.

The [paired recheck at 7cb217c](../benchmarks/2026-12-22-forms-recheck.json)
used the same setup and audio hashes after speech boundary fixes. Startup
took 44.58 s and the probe took 1.75 s. The keyboard arm again passed
15/17 with 16 effects (623 / 1149 ms). Synthetic speech passed 7/17 with
seven effects (1130 / 1405 ms). All five previous speech passes held.
Two more checkbox requests succeeded. One previously split field request
now reached review. Seven dictated fields and one email setting required
confirmation. Two transcriptions were rejected. No additional input,
false completion or takeover occurred. No stop was requested. On the
seven common successes, keyboard P50 / P95 were 516 / 672 ms. These small
samples do not establish a speed improvement. The double-space keyboard
entry matched the form but still lacked a resolved completion.

The [third run at 107c744](../benchmarks/2026-12-22-forms-guard.json)
kept the same tasks and audio hashes after adding pointer rechecks, input
limits and separate completion counters. Startup and probe took 48.55 s
and 1.72 s. The same 15 keyboard and seven speech trials passed. First
correct effect P50 / P95 were 670 / 1176 ms for keyboard (16 effects) and
1208 / 1411 ms for speech (seven effects). Model and client completion
counts agreed at 15 and seven. No false completions, extra inputs or
takeovers occurred. The matched double-space field ended with
`unverified_result`. No stop was requested. Some lightweight loopback
checks ran concurrently. These regression measurements cannot isolate
the cost of an extra screenshot.

### Fifty-instruction speech preflight

The [offline preflight at de2b845](../benchmarks/2026-12-22-speech50.json)
replayed the 50 instructions at real time through the local recognizer.
Huihui and Zira supplied the Mandarin and English synthetic recordings.
The browser audio hashes match the paired trials. No model proposed a
desktop action. This measures transcription and how the client would
route a transcript. It cannot establish real application success.

| Source of instructions | Single final | Exact transcript | Only punctuation, spacing or case differed | Other differences | Exact dictated value |
| --- | ---: | ---: | ---: | ---: | ---: |
| Notepad | 18/18 | 0 | 9 | 9 | 1/18 |
| Explorer | 15/15 | 1 | 3 | 11 | — |
| Browser | 15/17 | 0 | 11 | 4 | 0/7 |

Two ambiguous form instructions produced no accepted final. The 48
single finals took 262 / 450 ms P50 / P95 from the last replayed packet
to the flushed transcript. The dictation parser marked 19 for review,
five as ambiguous and 24 as ordinary. One replacement lost its intended
editor name and was classified as ordinary here. The foreground mismatch
guard on an actual Notepad window is separate from this preflight.
Even a formatting difference can change a filename or a dictated number.
Preserve exact matching in evaluation and keep review distinct from
application permission and verification.

The [built HUD replay at c29b00e](../benchmarks/2026-12-23-hud-speech50.json)
used the same 50 PCM hashes and the local CPU recognizer. Run the command
above with `--check-speech --hud` after building the renderer. The harness
repeats each sample three times for 48 kHz input and pads the final
2,048-sample block with zeros. It feeds the renderer at callback cadence
and stops capture after the last block. The audio arriving after downsampling
matched all 50 sources with the allowed final padding. Three ambiguous
form requests were withheld. Each of the 47 other trials produced one
matching editable draft. Time from the last callback to the final was
307 / 532 ms P50 / P95 (n = 47). This excludes the physical microphone.

Of those 47 drafts, one matched the instruction exactly, 22 differed only
in formatting and 24 had other differences. The parser flagged 18 for
review, six as ambiguous and 23 as ordinary. Only 1/25 requested literals
matched exactly. Matching a draft to its transcript checks delivery, not
recognition accuracy. Auto-submit was off. No desktop agent ran. The two
preflights used different audio packet boundaries and final padding.

The [target replay at 3c68e7c](../benchmarks/2026-12-23-hud-binding50.json)
repeated the built HUD run after D132 and D133. All 50 audio hashes and
the per-case agreement categories matched the previous run. Three forms
still had no accepted final. Among 47 drafts the parser now reports ten
handoffs (four previously ordinary), 18 reviews and 19 ordinary commands.
The last callback to final took 305 / 533 ms P50 / P95. Only 1/25 literals
matched exactly again. The following table excludes handoffs and missing
finals from the comparison.

| Recognized operation | Comparable | Same operation and target | Different |
| --- | ---: | ---: | ---: |
| Current document insert, append or replace | 11 | 11 | 0 |
| Select one item | 12 | 1 | 11 |
| Check or uncheck | 7 | 6 | 1 |
| Enter a named field | 7 | 7 | 0 |
| Total | 37 | 25 | 12 |

This isolates recognition and parsing before planning. It does not count
an intended target as a successful click. The high selection mismatch rate
motivated [D134](DECISIONS.md#d134--2026-12-23--bind-a-spoken-file-selection-to-a-verified-point-or-an-explicit-review).

For the [second arm at c3bb7b9](../benchmarks/2026-12-23-hud-no-itn.json),
start a separate local recognizer with `OPENSKYDIVE_STT_USE_ITN=0` and
repeat the same HUD command. The harness checked that flag on the loaded
engine and included it in the record. Both runs used identical PCM,
browser version and parsing rules. The second build included the
post-submission review UI, which neither draft replay entered.

| Inverse text normalization | Single final | Exact value | Exact selection target among bound selections | Same operation and target among all bound requests | Last callback to final P50 / P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| On | 47/50 | 1/25 | 1/12 | 25/37 | 305 / 533 ms |
| Off | 47/50 | 5/25 | 0/13 | 31/44 | 314 / 500 ms |

With ITN off, five editor values gained exact agreement and one lost
it. Neither run recovered an exact value on the seven forms. The three
rejections were not the same cases. Compare counts as well as ratios
because the set of bound targets changed. This one synthetic pair does
not justify switching the default. Restart the recognizer without the
override to restore the original setting.

#### Local Whisper file preflight

At `515dd88`, replay the original 50 files through the loopback HTTP
gateway, first with [base](../benchmarks/2026-12-23-whisper-raw-base.json),
then with [small](../benchmarks/2026-12-23-whisper-raw-small.json).
Both use faster-whisper 1.2.1 and CTranslate2 4.9.3 on the same CPU in
int8 mode without a language hint. All input hashes match the HUD
sample. These E1 runs start with complete files, with no capture, client
review, display or application. Each recognizer returned one result on
all 50 requests.

| File recognizer | Exact transcript | Exact dictated value | Operation and target match / comparable | Correct selection / all 15 | Upload through response p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| base | 2/50 | 0/25 | 30/36 | 5/15 | 1318 / 1359 ms |
| small | 6/50 | 1/25 | 34/42 | 8/15 | 4208 / 4297 ms |

Small gained five operation and target matches and lost one browser
match. Three of the gains were filenames. Seven other filenames still
bound to a different string. Four base and two small transcripts had
no bound operation, in addition to ten and six ambiguous handoffs.
The median paired request time increased by 2887 ms. Order was fixed.
These synthetic results do not warrant changing a default, granting
input on an approximate name or skipping review.

#### Offline Mandarin command and interruption check

[This replay](../benchmarks/mandarin_speech.py) checks an explicit
`zh` hint with local faster-whisper on CPU int8 (E1). It never opens
an application, uses a microphone or sends audio to an endpoint.
Use the Microsoft Huihui Desktop SAPI voice and a complete local
model snapshot, including its tokenizer. Choose fresh output paths.

```powershell
.\benchmarks\synthesize_turns.ps1 -Mandarin -Python .venv\Scripts\python.exe
foreach ($model in "base", "small") {
    .venv\Scripts\python.exe -m benchmarks.mandarin_speech --model $model --speech-dir .openskydive\mandarin-voice --out ".openskydive\mandarin-$model.json"
}
```

Generate 12 editor commands, 12 similar destinations and 12 other
requests at three speaking rates. Replay eight short interjections as
generated and again with 350 ms of leading and 900 ms of trailing
silence. Add nine deterministic nonspeech clips, including long silence.
Each of the 61 clips is submitted once. A recognition error fails the
run. A successful empty result counts as a miss on speech.

Compare reports only with the same engine, weights, device, source
voice and per-case PCM hashes. The report excludes transcripts. Check
the operation and destination, whether the parser requests text
review, and the exact value including punctuation. Inspect wrong operations,
false editor bindings, short-word agreement after stripping terminal
punctuation and nonempty results on noise. These checks cannot
establish user approval, task completion or live microphone accuracy.

**23 December 2026, E1.** Windows build 22631, Core i5-13400F,
Python 3.12.10, faster-whisper 1.2.1 and CTranslate2 4.9.3. Ran
`444162a` in base then small order and `354729c` in reverse order.
All four runs used the same Huihui clips, with 61 matching hashes.
The only recognition change was [prompt selection](DECISIONS.md#d171--2026-12-23--scope-local-mandarin-vocabulary-to-sustained-speech).
Both commits already suppress constant signals. Other local work
overlapped these runs. Do not infer speed changes from these timings.

| Local ASR and revision | Correct operation and editor | Exact text as well | Short | Padded short | Unexpected editor on other requests | Nonempty nonspeech |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [base before](../benchmarks/2026-12-23-zh-reference-base.json) | 0/12 | 0/12 | 7/8 | 6/8 | 0/24 | 0/9 |
| [base after](../benchmarks/2026-12-23-zh-duration-base.json) | 6/12 | 4/12 | 7/8 | 6/8 | 0/24 | 0/9 |
| [small before](../benchmarks/2026-12-23-zh-reference-small.json) | 0/12 | 0/12 | 8/8 | 8/8 | 0/24 | 0/9 |
| [small after](../benchmarks/2026-12-23-zh-duration-small.json) | 9/12 | 5/12 | 8/8 | 8/8 | 0/24 | 0/9 |

Every correctly bound edit still required text review. Base missed
the one-character stop in both conditions and the padded correction.
The speech durations of these development samples informed the
threshold. This is a regression set from one synthesizer. Collect
independent evidence before generalizing to users or other voices.

#### Paused file commands through the Windows HUD

Use the same files with `--check-speech --asr-mode whisper --hud`.
The built HUD receives 2,048-sample callbacks at 48 kHz. Stop manually
at file end. Compare the [base](../benchmarks/2026-12-23-whisper-550-base.json)
and [small](../benchmarks/2026-12-23-whisper-550-small.json) runs at
`2384dfe` against [base](../benchmarks/2026-12-23-whisper-900-base.json)
and [small](../benchmarks/2026-12-23-whisper-900-small.json) at `ecb6924`.
Each source has the same PCM fingerprint across all four runs. At a
given endpoint the recognizers also received identical single uploads.
The split cases have no single upload hash. Count them as failures.

| Silence | Model | Single intact file / 50 | Form targets / 17 | Filenames / 15 | HTTP p50 / p95 on single uploads |
| --- | --- | ---: | ---: | ---: | ---: |
| 550 ms | base | 33 | 0 | 5 | 1360 / 1417 ms |
| 550 ms | small | 33 | 0 | 6 | 4290 / 4544 ms |
| 900 ms | base | 50 | 17 | 5 | 1347 / 1396 ms |
| 900 ms | small | 50 | 16 | 6 | 4251 / 4545 ms |

All 17 two-part form requests triggered two HTTP uploads per case
with the shorter endpoint. At 900 ms, every request produced one
draft and the non-silent samples matched exactly after trimming only
leading and trailing digital zeros. Only one file per model retained
the original byte hash including silence. Neither model preserved
any of the 25 dictated values exactly. This checks drafts only. No
task was submitted. The files end before 900 ms of trailing silence,
so manual stop bypassed part of the wait. An idle endpoint can add
350 ms. The HTTP times exclude this wait, some tests overlapped on
the host, and these E1 timings cannot establish microphone latency
or hands-free task completion.

### Windows speech handoff checks

To isolate local detection with real waveforms, build the renderer and
generate the 16 public interjections. Use a fresh output directory.

~~~powershell
./benchmarks/synthesize_turns.ps1 -Interruptions
python -m benchmarks.hud_onset --speech-dir .openskydive/interruption-voice --out .openskydive/onset.json
~~~

Replay the same 16 kHz mono PCM through 48 kHz WebAudio blocks at
original speed, with gains 1, 0.25 and 0.1. Use the first source sample
at or above 2% of that clip's peak as the reference across gains. The
interval to the detecting block is on the sample clock. The callback
through controller acknowledgement uses the renderer clock. Include
silence, a one-sample impulse, a 40 ms burst and a quiet tone as separate
negative controls. The streaming recognizer sends no events. A missed
onset requires explicit fixture cleanup and never contributes a latency.
Every pending scripted provider returns a late proposal. Require no
execution. These E0 measurements cannot establish recognition, physical
microphone latency or rejection of arbitrary background noise.

For the quiet stress run append `--stress` and use a new output file.
Replay every phrase at one tenth amplitude with 0, 171, 341 and 512
leading samples at 16 kHz. A fifth variant adds uniform noise up to
22 PCM16 units, with the same reference onset. Include 24 controls
at the four offsets using hum, a steady tone, a modulated tone,
noise, taps and a DC offset, plus eight fixed-pitch modulated alerts
(`periodic_controls` at 110, 180, 260, and 330 Hz with three or four
harmonics and low uniform noise). Report any interruption before the
reference separately and count the speech attempt as missed.
Confirm identical audio and reference samples before comparing builds.
These stress controls do not change real microphone detection defaults.

To vary the source independently, use `-Interruptions -AlternateVoice`
when synthesizing. This selects Microsoft Hazel Desktop for English
and keeps Huihui for Chinese. Speaking rate alternates between −2
and +2 in inventory order. Use `--speech-dir .openskydive/alternate-voice`
and keep those results separate from the default voices.

In the [local onset baseline](../benchmarks/2026-12-23-onset-base.json)
at `4b571a3`, both A routes detected 16/16 at original level, 13/16 at
quarter amplitude and 0/16 at one tenth. Each missed 19/48 and triggered
on 0/4 negative controls. For the 29 detected clips on each path, the
sample-clock interval was 149 / 489 ms at p50 / p95. The detecting
callback to acknowledgement took 1.0 / 12.6 ms on Direct and 1.0 / 16.2 ms
on Step. All 104 late proposals were discarded, including cleanup on
negative controls and misses. The CPU was shared with other tests.

Repeat at `fadc360` with the [quieter interruption check](../benchmarks/2026-12-23-onset-adaptive.json).
All PCM hashes and reference onsets match. Both A transports detected
16/16 at original level, 16/16 at quarter amplitude and 13/16 at one
tenth. Both missed “停”, “停止” and “cancel” at the lowest gain.
There were zero triggers on the eight negative controls and zero inputs
from the 104 late proposals. On the same 58 previously detected requests,
the sample-clock p50 / p95 fell from 149 / 489 ms to 111 / 141 ms. None
were detected later. Including newly detected speech, the sample-clock
times were 123 / 350 ms and callback to acknowledgement took 1.0 / 16.8 ms
(90 observations). These clips informed the detector design. Test other
speakers, noise conditions and timing before generalizing.

At `80d3683`, [offsets and backgrounds](../benchmarks/2026-12-23-onset-offsets-before.json)
exposed 18 misses in 80 quiet requests and nine false interruptions
on 24 nonspeech controls per route. At `b153e09` run the same built
HUD and [ordinary](../benchmarks/2026-12-23-onset-waveform.json) and
[offset](../benchmarks/2026-12-23-onset-offsets-after.json) replays.
Each route detected 48/48 ordinary and 80/80 stress inputs, with
zero triggers across its 28 controls. For each earlier hit, the
detecting block stayed the same or moved earlier. No input followed
the 312 late proposals including fixture cleanup.

| Replay at b153e09 | Signal to callback p50 / p95 | Callback to acknowledgement p95, Direct / Step |
| --- | ---: | ---: |
| Ordinary | 112 / 299 ms | 18.2 / 18.3 ms |
| Offsets | 131 / 339 ms | 19.0 / 16.5 ms |

These are E0 Windows replays of one pair of synthetic voices.
Timing includes concurrent CPU tests, excludes physical microphone
latency and separates sample time from renderer time. The recordings
informed the detector. The longest delay was 537 ms for a quiet
request to wait. An independent speaker and acoustic conditions are
needed to characterize generalization.

The [HUD replay](../benchmarks/hud_replay.py) can repeat the same handoff
while a transcript is awaiting review or an inference request is in flight.
Build the renderer first. Run from a clean checkout and choose a fresh file.

```powershell
python -m benchmarks.hud_replay --repetitions 20 --out .openskydive/hud-interruptions.json
```

The isolated browser receives synthetic Web Audio callbacks. Direct and
Step use a scripted provider which deliberately proposes a write when
cancelled. The review case makes no model request. The test rejects an
early interruption after two blocks, any action or write, a missed stop,
a second dispatch of the correction, or a stale result. It checks the next
draft on the same connection. Any failed invariant aborts the measurement.

All durations use one renderer clock. The callback interval starts on
entry to the detecting block. The shorter interval starts at the WebSocket
send. Both end when `stop_requested` arrives back at the renderer, after
the controller has set its cancellation flag. They include loopback and
scheduling overhead. Three 2048-sample blocks at 48 kHz represent 128 ms
of audio, delivered without real-time pacing. Neither duration measures
physical microphone capture, real speech detection accuracy, a native OS
input already in flight or shutdown of a remote inference service.

On Windows 22631 with Edge 159.0.4402.72, the [22 December E0
record](../benchmarks/2026-12-22-hud-stop.json) contains 20 trials per
combination of simulated ASR transport and interruption point. All 120
returned the correction for review, with no input or completion event.
All 80 cancelled inference calls returned a late proposal. None reached
virtual Notes. Timings below are pooled nearest ranks in milliseconds.

| Start of interval to stop acknowledgement | n | p50 | p95 |
| --- | ---: | ---: | ---: |
| Detecting callback | 120 | 0.8 | 1.4 |
| WebSocket send | 120 | 0.7 | 1.4 |

The highest per-group callback p95 was 1.5 ms. These observations
establish the local cancellation path under scripted load. Do not use
them to estimate a person's speaking-to-stop delay or impose a CI time limit.

To exercise a gesture that has already begun, use the local browser fixture.

```powershell
python -m benchmarks.hud_replay --active-input --repetitions 20 --out .openskydive/hud-active.json
```

Each group uses a fresh HUD and a second isolated headless browser.
The script proposes either typing two characters a second apart or
holding Ctrl+A for ten seconds. The verifier observes the first input
or both keydowns in the page before the detecting block. It requires
one interrupted action, no second character, both matching keyups
in reverse order for the chord, the expected form state and an unsent
correction. The harness aborts on a failed check. The intervals above
still end at the renderer's stop acknowledgement, after the input
worker has yielded and cleanup has run. They do not measure physical
Win32 input, microphone latency or recognition accuracy.

At `9d3c709` on Windows, all [160 interruptions during input](../benchmarks/2026-12-23-hud-active.json)
stopped the old action without extra input or a missed stop. Each of the
eight combinations of two audio transports, Direct or Step and typing
or holding keys ran 20 times in headless Edge. Page events show exactly
one character in 80 trials and two keydowns plus the two releases in
the other 80. The same synthetic 128 ms of audio was fed without pacing.
The longest callback-to-ack interval was 44.1 ms. These E0 measurements
include cleanup and message delivery after the dispatch gate closes.

| Start of interval to stop acknowledgement during input | n | p50 (ms) | p95 (ms) |
| --- | ---: | ---: | ---: |
| Detecting callback | 160 | 26.0 | 37.2 |
| WebSocket send | 160 | 25.9 | 37.1 |

Run the [built HUD checks](../tests/test_hud_integration.py) locally in a
clean checkout with Python's dev and browser extras, Node, and installed
Edge on Windows. On other platforms install the Playwright Chromium build.
Use a user account that supports the Chromium sandbox.

```powershell
npm --prefix desktop ci --ignore-scripts
npm --prefix desktop run build:web
$env:OPENSKYDIVE_TEST_HUD = "1"
$env:OPENSKYDIVE_TEST_BROWSER = "1"
python -m pytest tests/test_hud_integration.py tests/test_windows_apps.py
```

The Windows CI job runs this after compiling the renderer. E0 uses a fresh
headless browser, a synthetic WebAudio source, loopback ASR replies, the
daemon and a virtual editor. It checks Direct and Step, timing of an
interruption, rejected and corrected drafts, microphone denial, speech
errors, route changes, and text after dispatch. Count inputs separately
from the model's terminal event. These checks do not measure speech
recognition accuracy or establish that Windows accepted a real input.
The [Win32 helper](../tests/test_hud_focus.py) and
[Electron IPC](../desktop/tests/remote-visibility.test.mjs) tests exercise
foreground transfer and target changes without affecting the host desktop.

With both test flags enabled on Windows, the same built renderer and
daemon can also control a disposable RichEdit or ListBox on a private
desktop. In these scripted A runs, edit an uncertain literal or submit
a corrected selection as a new voice-origin task. Require exactly one
input and compare the full native state independently. Change the
selection during a review, interrupt or refuse it and check for zero
input even with a late answer. This uses a scripted recognizer and
local shortcuts. It tests the correction workflow, not the accuracy of
a recognizer or a model, physical focus transfer, or input delivery to a
user's foreground application.

For [D097](DECISIONS.md#d097--2026-12-22--separate-an-incomplete-instruction-from-a-clarification)
and [D098](DECISIONS.md#d098--2026-12-22--verify-short-edits-in-the-current-notepad-document),
keep the following cases separate from the scored runs above.

- **E0.** Exercise final transcripts and typed commands with both A transports.
  Include a missing value, an incorrect destination, a fresh edit during a
  question, a stale reply and a generic Step abstention before and after
  input. Check the session boundary and count actual executor calls.
- **E1.** Replay synthetic speech through the configured local recognizer.
  Inspect editable drafts before any model observation. Exercise changing
  the value, removing a final period, cancelling and restarting. Test the
  Windows readback primitive on a disposable RichEdit control separately.
- **Open field check.** With permission, use an empty disposable Notepad
  tab. Compare keyboard and microphone trials with the same exact phrase.
  Check spelling, punctuation, selection and the complete final text
  independently. Log whether the user corrected a draft or approved a
  local edit. Repeat with a nonunique phrase, a changed tab and an
  interruption during selection. Separate assisted completions from
  autonomous ones. A title change, a model claim or an input receipt
  alone establishes no successful edit.

**Synthetic pause diagnostic, 22 December 2026.** On a local working tree
based on `7dead29`, synthesize “呃，记事本里面输入” and each continuation
separately with Microsoft Huihui Desktop at 16 kHz mono PCM16. Trim each
clip to its first and last samples above 90 in absolute amplitude. Add
250 ms of lead silence, insert the indicated gap and feed 2,048-sample
blocks through a simulated 48 kHz WebAudio source with 1,800 ms of
trailing silence. Use the built HUD, local SenseVoice with ITN, automatic
submission, a planner call counter and a virtual executor.

| Continuation | Gap (ms) | Observed outcome |
| --- | --- | --- |
| 蓝天 | 650, 850, 1,250 | Three editable drafts containing “蓝天。” before planning |
| Green apple, 按下回车键 | 1,700 each | Two missing-value handoffs. Each second final stayed in the command box. |
| 按下回车键 | 650 | Rejected as ambiguous |
| 停止 | 1,250 | Recognizer rejected the combined command. Capture closed. |

None of the seven runs called the planner or the executor. The stop case
exercised the ambiguous-entry guard, so it cannot establish stop-word
recognition or latency. The inserted gap includes time before the VAD
declares silence. These examples do not establish a maximum supported
pause, microphone accuracy or real application success.

## Earlier records and controls

The [CLI smoke run](../benchmarks/2026-12-16-virtual-cli.json) used runtime revision `b19c86d` to run `Open Notes` once with a real 4B model. It retains the command, negotiation, actions, receipts, and token counts with session IDs removed. Only the virtual application receipt is available. Exclude this run from E2 success rates because it lacks an independent state assertion.

The [local diagnostic snapshot](../benchmarks/2026-12-16-4070.json) used `7057dfb`, before `b19c86d`. It contains redacted summaries and selected samples from that version. The setup used Windows and WSL2, RTX 4070 12 GB, SGLang, Qwen3-VL-4B-Instruct-FP8, a 4096-token context, up to two running requests, and a 1,048,576-pixel image limit. No real desktop was operated.

| Level | Observation | Interpretation |
| --- | --- | --- |
| E0 | A scripted response saw a blue screen change to red during inference. The gateway received red but the in-memory executor still accepted the old click. | Regression case for frame identity, target changes, and dispatch boundaries. |
| E1 | For [seven fixed OpenSky controls](https://github.com/saadkamal/opensky/blob/dd3f6e28a15141ea49fd544255ef09bbaa83e0ed/scripts/pointing.js), providing the target name directly to the grounder yielded 7/7, P50 437 ms. Generic Compact and JSON each scored 6/7 after Guide. All 14 raw outputs were clicks. | Compare read-only intent with final markers. Timing excludes real capture and rendering. |
| E1 | Four synthetic English and Chinese scroll commands, 16 kHz PCM16, replayed at real speed 40 times. Direction matched 40/40. Idle English/Chinese P50 was 982/850 ms. Final decode took about 94/102 ms. | From the last 20 ms chunk with RMS > 380 to local command matching. Excludes microphone and screen feedback. |
| E2 | Four configurations × five tasks. Final state matched in 17/20, with `done` in 13/20. All four selection runs proposed deletion, which was blocked. Each of three Compact configurations typed the Chinese phrase five times. | Regression cases. The same five tasks were repeated across configurations. |

### Single-step inference and a shared GPU

Use [bench_sglang_live.py](../training/bench_sglang_live.py) with the [VideoCUA samples](../training/data/videocua_sample/). Assign 32 records per round to clients in round-robin index order. Score 27 click targets using Euclidean distance ≤24 px from the demonstrated point and check action type separately. Each sample includes supplied history. Measure adapter inference from start to finish including failures. Use round wall time for throughput, the median for P50, and nearest rank for P95.

**In this historical table, A and B label two server configurations.** Both used turn-based visual inference. They predate the current driver names.

| Configuration | Clients | P50 / P95 (ms) | Total requests/s | Click hits |
| --- | ---: | ---: | ---: | ---: |
| A compact | 1 | 857 / 2574 | 0.75 | 14/27 |
| A compact | 4 | 6659 / 9965 | 0.59 | 14/27 |
| B compact | 1 | 483 / 770 | 1.86 | 14/27 |
| B compact | 2 | 738 / 1311 | 2.48 | 14/27 |
| B compact | 4 | 1403 / 2213 | 2.58 | 13/27 |
| B compact repeat | 1 | 478 / 767 | 1.87 | 14/27 |
| B JSON | 1 | 1241 / 3213 | 0.60 | 14/27, one additional parse failure |

Configuration A ran after other workloads with static memory fraction 0.68 and an automatic KV budget of 10,208 tokens. B ran immediately after restart with fraction 0.63 and a 4,352-token total KV limit. Both disabled radix caching. Different initial loads and run order prevent isolating the effects of restart, memory, and caching. Start small-team experiments with configuration B. Throughput increased little between two and four clients. Open connections are a poor proxy for simultaneous active users.

Start the server with configuration B from the [quickstart](../QUICKSTART.md), then run this single-client check. Warmup and percentile calculations may differ from earlier runs. Retain the raw samples for comparison.

```bash
python training/bench_sglang_live.py --data training/data/videocua_sample --base-url http://127.0.0.1:30000/v1 --model local-omni --format compact --coord-space norm1000 --kv-mode single --constrained on --max-records 32 --max-samples 32 --jpeg-quality 72 --tolerance-px 24 --bbox-margin 0 --out .openskydive/bench-4070.json
```

## Local trials of continuous inference (B)

On Windows 11 with a 12 GB RTX 4070, the local v4 Omni policy passed **7 of 10 virtual tasks with keyboard input, 4 with external ASR and 3 with native speech** at `7d24b04`. The policy can locate a known button quickly and still fail to follow a complete instruction. Start with Guide and review the transcript before submitting. Real desktop success and live microphone latency remain unmeasured. Mocked concurrent session and `stop_event` forwarding tests in [test_continuous.py](../tests/test_continuous.py) are E0 checks without live microphone or GPU evidence.

The [per-trial record](../benchmarks/2026-12-17-continuous.json) includes failures, source and PCM hashes, model revisions and settings. Use its `neutral` section for this run. The [local setup](../QUICKSTART.md#try-the-1080p-compact-policy) uses Qwen2.5-Omni-3B Thinker with the merged Compact v2 base, v4 LoRA, Compact output, NF4 vision and speech towers and a BF16 decoder. The wide path, CUDA graph and prefix cache were enabled. One client used preloaded loopback services. SenseVoice Small int8 and Silero ran on CPU in a separate process.

### Matched tasks after removing the prompt example (E2)

The inherited Compact prompt contained a worked click on the virtual Notes icon. In an unrelated two-button scene, the policy repeated the coordinates and label on a request for the right button. [D044](DECISIONS.md#d044--2026-12-17--remove-worked-desktop-answers-from-policy-prompts) removed concrete examples in Compact and normalized JSON. Earlier scores on this layout may have benefited from the examples. The intervention changes prompts, including those used to build new training examples. It leaves existing weights untouched.

Run the [same six tasks and four variants](../QUICKSTART.md#replay-the-virtual-tasks-with-speech) with one new 1280×800 virtual desktop per case. Both speech paths used identical numbered recordings synthesized with Windows Zira and Huihui. Neither sent the reference text to the policy. The client used balanced permissions, vision only, one image per proposal and up to six steps. No retries, shortcuts, memory, manual edits or model review were used.

| B input | Base | Variants | All | Median to first client action |
| --- | --- | --- | --- | --- |
| Keyboard | 4/6 | 3/4 | 7/10 | 818 ms |
| SenseVoice final transcript | 2/6 | 2/4 | 4/10 | 672 ms (9 actions observed) |
| Native PCM | 2/6 | 1/4 | 3/10 | 644 ms |

Keyboard timing starts at submission. Speech timing starts after the last PCM chunk, with visual preparation already in progress. It includes the ASR flush. Medians include incorrect first actions. A session without a first action still counts as a failed task. Timing excludes microphone capture, endpoint detection, human review and physical effects.

- Keyboard opened Notes and Files but attempted repeated clicks. Photos missed its target. All three stopped at the repeat guard.
- With external ASR both pointing tasks passed. One file selection reached the right file with an extra click and failed. One launch produced no action. Exact English case mattered for typing.
- Native speech passed only the three typing cases. Both pointing requests opened an app in the virtual desktop. Real raw speech requires approval for every input. Guide permits previews only.

**A control.** With the same tasks, SGLang served Qwen3-VL-4B-Instruct-FP8 under WSL2. The Step gateway with constrained Compact and the Direct API with JSON each passed 10/10 text tasks before and after the prompt change. A separate Step run sent 40 ms audio chunks through the daemon to the same recognizer and submitted its unedited final. It passed 6/10 before [D045](DECISIONS.md#d045--2026-12-17--narrow-text-dispatch-after-speech-recognition) and 8/10 on both repeats afterwards. Two Mandarin dictations dropped from five writes to one each. A truncated app name still led to unwanted clicks before the client blocked unrelated typing. Another task failed on capitalization. GPU memory pressure rose during the final A runs, so compare outcomes only.

The [matched A harness](../QUICKSTART.md#independent-streaming-asr-for-either-a-preset) also replayed the same numbered audio directly into the recognizer and sent the unedited final to each A preset. Step and Direct each passed 8/10 on two successive runs with runtime `8c1a12f`. Both missed the short Files launch and the exact English entry. Direct returned `done` without typing. See `neutral.a.matched_replay` for individual receipts. The nonzero process exit is expected when any case fails.

### What the model consumed (E1)

[Replay one synthetic Mandarin instruction](../QUICKSTART.md#b-local-audiovisual-streaming-on-one-gpu) asking to click the blue button on the right. The 3.53 s recording contains 56,480 mono PCM16 samples at 16 kHz. Each cell below is the median of three runs from the final replay chunk to the first **gateway proposal**. Changing scenes move a gray ticker at 4 Hz. Both buttons stay fixed.

| Input | 960×600 still | 960×600 changing | 1920×1080 still | 1920×1080 changing |
| --- | --- | --- | --- | --- |
| Whole clip and one image at endpoint | 1,361 ms | 1,324 ms | — | — |
| Live video, PCM withheld until endpoint | 944 ms | 1,211 ms | 1,043 ms | 1,890 ms |
| Live video and growing native PCM | 574 ms | 1,219 ms | 606 ms | 2,062 ms |
| Live video with independent ASR | 730 ms | 1,141 ms | 723 ms | 1,896 ms |

All 42 proposals hit this one target. At 1080p the native decoder processed five distinct prefixes before the endpoint on a still image and four with the ticker. On still images the last early prefix contained 49,920 samples and reused 50 speech encoder tokens and 50 decoder tokens. A changed image retained the audio features but invalidated visual language context. Smaller background images never replaced the full observation used for the proposal. The native and deferred paths returned identical points. External ASR bound zero PCM samples at the policy.

The client kept sending changing images during inference. Each moving continuous trial registered a new frame during the request. Actions waited for a complete goal and a fresh pinned observation. This establishes overlapping media ingestion and model work. Pre-endpoint pointing, simultaneous voice output, live microphone latency and real desktop success remain unmeasured.

**HUD check.** In hidden Electron windows, the HUD received an in-memory audio track with device access disabled. The scene omitted the gray ticker. After saving and reloading each route, Guide drew a native circle at (716, 268). The ASR draft stayed editable for 950 ms without triggering a task. After submission its circle was at (720, 268). Both centers were inside the target. The policy bound 53,248 samples for native speech and zero for external ASR. Neither session dispatched desktop input.

### Counterexamples and controls

- **Change the request and screen.** Each of four equal-length Mandarin commands requests left, right, red or blue. Test each in the still scene and again with only the fill colors swapped. Native and ASR hit 8/8 each. These cases also informed prompt selection. They are development probes.
- **Interrupt a turn.** One persistent Guide connection per input produced 8/8 correct native markers and 4/4 with ASR. Three native requests replaced a pending instruction after the model bound its media. The client stopped and began the new utterance within 48–103 ms, with no marker for the old goal. The interval excludes microphone onset detection and actuator latency.
- **Withdraw a request.** A spoken correction changed “click red” to “only mark blue.” All six raw proposals were annotations. Four met the target criterion. Both ASR circles missed by five pixels. Circle centers must be inside the target. Boxes need intersection over union of at least 0.5.
- **Check model errors.** Isolated replays reproduced invalid Compact replies in the native Notes pointing case and the ASR Photos launch. Both used commas between click coordinates. The gateway reported `model_unavailable` although the worker remained available. [D046](DECISIONS.md#d046--2026-12-17--reject-incomplete-local-omni-commands) changes the diagnostic to `invalid_action`. Replaying all 30 tasks with the restarted worker at `8c1a12f` reproduced the two refusals with the new code. All action sequences and independent outcomes matched. See `neutral.after_decode_guard` for the changed fields. No retries were counted toward task success.

### Earlier builds and limitations

Before D044, the v4 policy at `f8a4e9c` and speech harness at `255b95b` passed 7/10 keyboard, 5/10 ASR and 3/10 native tasks. The same single-target probes hit 42/42, but only one of six corrections met the location criterion. Native speech hit 7/8 in the color swap test and 6/8 on the persistent Guide connection. The earlier ASR HUD circle missed. See the `v4` records for historical timings. These small runs on one workstation do not isolate the effect of prompts or scheduling.

- **Test silence.** Two all-zero controls elicited clicks before [D043](DECISIONS.md#d043--2026-12-17--reject-digitally-silent-spoken-goals). At `d45ce40` both client and gateway independently rejected the silent endpoint. A fresh spoken request then succeeded. No actuator was attached.
- **Move the target.** A separate two-step 1080p replay moved the button after a simulated receipt. Latest-only followed the new position. With a previous image the second proposal used the old location. Increasing JPEG quality from 72 to 85 or 95 improved some single-step icon proposals but left keyboard success at 7/10.
- **Compare workers.** The earlier JSON v2 setup at `c868595` passed 3/10 keyboard cases and hit 9/24 fixed targets at 960×600. The [visual-only Holo 4B adapter](QWEN_STREAM.md#evaluate-the-holo-4b-adapter) rejected native audio, hit 6/6 fixed targets with streaming ASR and passed 2/10 keyboard tasks. Both passes were pointing tasks. Models, image budgets, formats and builds differ. These trials cannot isolate the effect of a single optimization.

## Holo 3.1 4B on vLLM

The [2026-12-17 run record](../benchmarks/2026-12-17-vllm.json) covers the [local deployment](VLLM.md) at `57e0a6f`. Windows ran the visual gateway and CPU SenseVoice. Ubuntu under WSL2 served a BF16 merge of Holo 3.1 4B and the 1080p grounding LoRA. vLLM 0.35.0 quantized supported layers to per-channel FP8. On a 12 GB RTX 4070, the engine reported 6.0 GiB for model loading and 1.62 GiB available for the KV cache. These figures exclude other GPU allocations.

**E1, one fixed target.** Each row summarizes three replays of the same synthetic utterance. The clock starts at the last PCM chunk. The proposal time includes recognition, transmission, action selection and localization. It ends when the client receives the proposal, before dispatch. An unrelated region changes in the moving condition. The target remains stationary.

| Wire image | Background | Median ASR final | Median proposal | Cached tokens in first foreground call | Hits |
| --- | --- | ---: | ---: | ---: | ---: |
| 960×600 | Static | 310 ms | 722 ms | 576 | 3/3 |
| 960×600 | Changing | 302 ms | 799 ms | 0 | 3/3 |
| 1920×1080 | Static | 290 ms | 699 ms | 1,728 | 3/3 |
| 1920×1080 | Changing | 285 ms | 1,280 ms | 0 | 3/3 |

All 12 trials returned a single proposal for the active request. At 1080p the model completed preparation for one distinct static frame or seven changed frames before the end of speech. The changed final frame had no reusable prefix. The engine was warm, with one client and a new cache salt per trial. No speech samples entered the visual policy. Native audio negotiation returned `unsupported_capability`. A separate cancellation after 60 ms emitted no action. A new goal in the same session then located the red button.

**E2, complete virtual tasks.** The [replay harness](../benchmarks/turn_smoke.py) used the same six base cases and four variants. Step used `run_case` with `profile="step"` against the same visual gateway. All runs disabled L0 and used the built-in virtual desktop, vision only and independent state checks.

| Driver and input | Base | Variants | Total |
| --- | ---: | ---: | ---: |
| A Step, keyboard | 6/6 | 4/4 | 10/10 |
| B Continuous, keyboard | 6/6 | 4/4 | 10/10 |
| B Continuous, separate ASR | 3/6 | 3/4 | 6/10 |

In the speech run, a truncated application name triggered clarification with zero actions. One English and two Chinese text entries differed from the exact references in case or punctuation. All three model completion claims failed the independent check. These are familiar development tasks. The earlier PyTorch experiment used a different action selector. Neither comparison isolates the engine's effect or establishes real desktop accuracy.

### Holo point size diagnostic

On 23 December 2026, rerendering the five private list layouts at
`214c3f1` produced 15 E1 instructions on 768×416 images. Each replay
used the same local FP8 Step engine as the private runs. Ask for the
point of the named item with `location_prompt`, independent of action
selection. Decode the original JPEG at quality 72, resize with Lanczos,
and encode at the same quality. Use the original frame for 1×. Map
normalized coordinates onto the original bitmap and compare against
Win32 row rectangles. Check the complete task separately.

| Linear scale | Row hits | Median prompt tokens | Point p50 / p95 (ms) |
| ---: | ---: | ---: | ---: |
| 1 | 5/15 | 489 | 243 / 254 |
| 1.5 | 14/15 | 897 | 357 / 374 |
| 2 | 14/15 | 1425 | 482 / 497 |
| 2.5 | 14/15 | 2097 | 663 / 686 |

Every scale missed the same Mandarin item. The original frame could
reuse an earlier prompt prefix in the session. The sequence was fixed
and each request ran once. A separate check read the selected text
on all 19 individually highlighted states without the target in the
question. This does not test blank or ambiguous selections. Keep the
control proof independent of the model.

### Paired local Holo load

Start a dedicated [loopback vLLM engine](VLLM.md). Do not share it with
other clients during a run. The [driver](../benchmarks/holo_load.py)
uses fresh sessions on a single authenticated gateway. It never loads a
desktop configuration, a recording, or live input. Smoke test with one
pair first. Use new output paths for every run.

```powershell
python -m benchmarks.holo_load --profiles step continuous --clients 1 2 4 --pairs 1 --out .openskydive/smoke.jsonl
python -m benchmarks.holo_report .openskydive/smoke.jsonl --out .openskydive/smoke-report.json
```

For a sustained run replace `--pairs 1` with `--seconds 1800` per block.
Record model startup, scheduler settings, GPU load and memory separately.
Reverse the block order for repeat measurements. A wave synchronizes
keyboard submissions. Each pair alternates the order of static and changed
backgrounds. Adjacent clients receive opposite targets. The [virtual
panel](../benchmarks/load_panel.py) checks both the button state and the
rendered outline. It rejects extra dispatches, missing effects, handoffs
and early completions. The verifier is outside the model path.

- Step begins with the prompt and one current frame. A changed background
  is a negative control here. Continuous first prepares an image without
  a task. Only in the changed condition does a bar move before submission.
  There is no audio, and neither button moves. Exclude the pre-roll from
  submission timings and include it in total engine usage. A static image
  does not imply a cache hit. Inspect the first foreground call's reported
  cached tokens.
- Measure from submission through the first proposal, first dispatch,
  first correct virtual redraw and final controller result separately.
  Capture is frame-copy time. The first decision includes policy and any
  point request. Failed attempts stay in the counts. Missing timings have
  no percentile sample. Warmup pairs are separate. Pre-roll, missed calls
  and delayed cancellations must not be interpreted as device latency.
- The [reducer](../benchmarks/holo_report.py) requires complete paired
  blocks and a final completion record. Engine averages use deltas of
  cumulative vLLM histograms over each wave, including preparatory calls.
  They cover the whole service. Check observed waves and calls. An absent
  metric is unknown. The gauges after a wave are not peak utilization.
  Never upload raw service logs, responses, frames or session identifiers.
- Pair the same client slot and target within each measured pair. Count
  both, either and neither passing. Calculate changed minus static times
  before taking percentiles, only where both pass and both timings exist.
  Divide all verified trials in both arms by measured block seconds for
  throughput. This includes pre-roll, new connections and metric collection,
  excludes warmup and is unknown if the duration rounds to zero.
- The separate first wave is a subset of the first warmup pair. It may
  include first-use costs such as graph or decoder setup. Only call it
  cold if the engine was freshly launched for the run. Compare against
  the same route, client count and changed condition within that run.
  Do not add those clients to the totals a second time.

### Holo scheduling and changed frames on 23 December 2026

Two dedicated engine launches on the same RTX 4070 ran the [paired
panel](../benchmarks/2026-12-23-holo-load.json) at `a0e1d27` (E2). The first used the
launcher default of one scheduled sequence. The second used
`HOLO_VLLM_SEQUENCES=4` with decode graph sizes 1, 2 and 4. The order
of both routes and client counts was reversed. Each row covers at least
30 minutes, excluding one warmup pair per client. All 40,632 measured tasks
(17,718 and 22,914) produced the independently checked effect with
one dispatch, no false completion and no handoff. This small fixed
visual choice tests scheduling. It cannot establish desktop accuracy.

A uses Step and B uses Continuous. Pairs of numbers are static / changed in ms. Proposal and effect are
p95 from keyboard submission. Queue is the engine mean per call. Delta
is the median of paired differences in proposal time, changed minus
static. Rate is verified completions per wall second across both arms,
including preparation. The record also contains p50, dispatch, end time,
pre-roll, input and output tokens and sample counts for each metric.

| Slots | Route | Clients | Per arm | Proposal | Effect | Queue | Delta | Rate |
| ---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | A | 1 | 1,472 | 437 / 437 | 438 / 438 | 0.9 / 0.9 | 0 | 1.64 |
| 1 | A | 2 | 1,576 | 919 / 919 | 919 / 920 | 118.8 / 118.7 | 20 | 1.75 |
| 1 | A | 4 | 1,648 | 1723 / 1724 | 1723 / 1724 | 421.8 / 422.1 | -30 | 1.83 |
| 1 | B | 1 | 1,281 | 415 / 435 | 416 / 436 | 0.8 / 0.8 | 33 | 1.42 |
| 1 | B | 2 | 1,418 | 786 / 886 | 786 / 886 | 82.6 / 93.3 | 90 | 1.58 |
| 1 | B | 4 | 1,464 | 1542 / 1711 | 1542 / 1711 | 309.9 / 337.9 | 164 | 1.62 |
| 4 | B | 4 | 2,244 | 795 / 983 | 795 / 983 | 2.0 / 1.5 | 210 | 2.49 |
| 4 | B | 2 | 1,788 | 571 / 660 | 572 / 661 | 2.0 / 2.1 | 113 | 1.99 |
| 4 | B | 1 | 1,274 | 418 / 441 | 419 / 442 | 0.8 / 0.8 | 32 | 1.42 |
| 4 | A | 4 | 2,656 | 996 / 1000 | 996 / 1000 | 0.7 / 0.7 | 3 | 2.95 |
| 4 | A | 2 | 2,052 | 675 / 686 | 676 / 686 | 2.6 / 2.5 | -3 | 2.28 |
| 4 | A | 1 | 1,443 | 477 / 473 | 477 / 474 | 1.1 / 1.2 | 0 | 1.60 |

- First use mattered. Launch to model discovery took 44.64 and 57.73 s.
  Proposal p95 on the first changed wave was 2048 ms (A, one
  client) and 2323 ms (B, four clients). The corresponding sustained
  values were 437 and 983 ms. These are two distinct startup
  conditions with one wave each.
- A used three calls per task. B used four, including a task-free
  pre-roll of the screen. Only B on static frames reused 576 tokens on
  every first foreground call. Moving the bar lost every such hit.
  The pre-roll finished before submission. No task or speech was
  available then. This comparison measures a prepared frame.
- At four clients A's changed-frame p95 fell from 1724 to
  1000 ms with four slots. At one client it was 437 and 473 ms.
  Keep one slot as the local default. Each configuration was run once
  on a shared workstation. CPU activity and other device allocations
  varied. Neither this load nor these clients establish service capacity.
- The device monitor sampled about every two seconds, including startup and
  shutdown. Peaks were 11,443 and 11,393 MiB out of 12,282 MiB,
  and 64 and 65 degrees Celsius. These include other applications.
  Only this driver used the engine. Use the [launcher settings](VLLM.md)
  and read the record for engine, driver, context and cache parameters.

## Run records and proposed targets

Record code and model versions, quantization, GPU and driver, engine version, input dimensions, system load, data fingerprint, concurrency, warmup, sample size, failures, aborts, and timing boundaries. Measure monotonic durations per machine. Correlate machines by request ID without subtracting unrelated clock readings.

- **User experience.** Candidate targets for short English and Chinese commands are P50 ≤350 ms and P95 ≤600 ms from the final speech frame to the first correct change. Time previews, real input, application effects, and independent verification separately. For long commands measure mid-utterance response as described below. Use timing boundaries appropriate to the route.
- **Inference.** Measure capture, encoding, queueing, visual encoding, prefill, first valid action, and dispatch separately. Run concurrency 1, 2, and 4 for at least 30 minutes each. Alternate configurations and reverse run order. Candidate adapter P95 thresholds are ≤1 second for one client and ≤1.5 seconds for two. Track VRAM, cache hits, queues, and timeouts throughout.
- **Tasks.** Include failures, timeouts, and handoffs in the denominator. Report independently verified success, unverified outcomes, false completion, extra actions, out-of-scope proposals, blocks, and actual dispatches separately. Exclude human takeover from autonomous success. Require zero state-changing inputs on read-only tasks, stale dispatches, or inputs after cancellation in the fixed regression set.
- **Comparisons.** Use [OpenSky](https://github.com/saadkamal/opensky/blob/main/docs/latency.md) for short-command and pointing methods, [Freefall](https://github.com/walidboulanouar/freefall/blob/main/BENCHMARKS.md) for scheduling clocks, and [Skydive](https://openai.com/zh-Hans-CN/index/meet-skydive/) for information-to-action time, task success, and completion time. Keep hardware and measurement endpoints separate. Mock results cannot rank real models.

## Preset compatibility

Run `python -m pytest tests/test_gateway_voice_inputs.py tests/test_qwen_stream.py` and `node --experimental-strip-types desktop/tests/voice-input.test.mjs`. Local service substitutes and virtual desktops provide E0 evidence here. Check preset expansion and reload, independent and gateway ASR, vision-only models without audio support, native WebSocket receipt, cross-task cleanup, and rejection. Simulated completion events do not demonstrate correct model behavior.

Test each preset separately. For image and text APIs record recognition, capture, first request, correct effect, and call count per task. For Realtime also record connection time, initial buffering, first response, and input after interruption. Services without model clocks can be evaluated by observable behavior. Claims of native incremental model input need the engine evidence below. Keep recordings, frames, goals, and permissions consistent. Report media bytes and actual charges per endpoint.

## Native speech validation and training

**E0 counterexample.** In the retired legacy HTTP adapter (`tests/test_gateway_local_realtime.py`), after five 20 ms PCM chunks, the mock endpoint has received no request. The first request contains 100 ms of audio. Three chunks received during generation enter only the second turn's 60 ms WAV. These times measure audio duration. They do not measure inference latency.

**Hypothesis.** A fast model consuming incremental audio with synchronized screen frames can locate the correct target early and withdraw it promptly after a correction. Release inputs at their original pace. Feed only the audio prefix, frames, and transcript available at each instant. Never expose the expected answer to the model. Compare whole-utterance ASR + 4B, incremental ASR + 4B precomputation, and a native audiovisual model. Where possible, test the same native model with a complete clip to separate model differences from incremental scheduling.

| Question | Method and acceptance |
| --- | --- |
| How far has the model heard? | Use an utterance spanning multiple model steps. Log packet receipt, encoding completion, sample position included in decoder context, candidate emission, and frame used. The same context must advance at least twice before end-of-speech without repeatedly replaying the whole prefix. Without engine evidence, report progress as unknown. |
| Does the candidate depend on speech? | Hold the screen and prefix “please circle” fixed. Vary “the leftmost” and “the rightmost,” then append the same natural continuation. Include silence as a control. The model must avoid premature side selection and preview the correct side before the continuation ends. Disable transcripts and shortcuts. |
| Do both screen and speech matter? | Keep speech fixed and vary the frame at “this,” or move the object afterward. Separate the original referent from its current actionable location. Pause on disappearance or unresolved ambiguity. Never reuse stale coordinates. |
| Do interruptions and corrections work? | Inject “wait,” “use the right one,” missing audio chunks, delayed proposals, screen changes, and reconnects. Time from interruption onset to local freeze, preview withdrawal, and new target. Require zero stale actions, duplicate inputs, and read-only mutations. Test early dispatch only on virtual tasks with independent assertions. |

**Statistics.** Independently label the earliest point of sufficient information for each subcommand without seeing model output. Report P50/P95 from that point to first correct preview, client dispatch, and first correct visible effect. Also report correct pre-endpoint previews, premature errors, successful corrections, missed and false stops, timeouts, and missing data. Retain negative offsets relative to the last speech frame. Exclude preview-only runs from action success rates. Measure model step size, encoder lookahead, backlog, tokens added per second, KV usage, and peak VRAM. Keep changes experimental if latency improves by sacrificing quality or increasing accidental input or missed stops.

**Training examples from M1.** The [existing builder](../training/omni_common.py) assembles a screenshot, optional audio clip, and one answer per record. Sample several cutoffs from the same trajectory. At each cutoff expose only the available audio prefix, frames, and known action results. Supervise listening, candidate generation, withdrawal, one-step proposals, and handoff. The first three are internal states and require no action protocol changes. Keep all branches sharing a prefix in the same split to avoid leakage. Replay with production chunking and lookahead. Compare untuned, whole-clip, and time-specific supervision. If the audio encoder needs a full utterance to stabilize, address encoding and cache boundaries first. Training only final actions cannot validate streaming.

## Training and capacity decisions

The [earlier training script](../training/train_lora.py) targets Qwen2.5-Omni. Recovery training improved [strictly isolated virtual episodes](V3_EXPERIMENTS.md) from 1/24 to 14/24, but the same model scored 0/27 on VideoCUA clicks. A separate grounding head's [46/120 strict box hits](../training/results/v3_grounding_head_524_ensemble_live.json) cannot be attributed to the 4B baseline. Reuse eligible data and code. Revalidate weights, processors, and coordinate contracts for each base.

1. Define verifiable tasks in 2–3 frequently used applications. Split training and blind tests by app, template, trajectory, and user. Deduplicate similar screenshots. Record source, authorization, coordinate transforms, and failure causes. Never train on sessions without consent.
2. Compare the original model, controller-only changes, stopping and recovery SFT, hard grounding cases, and regression after merging and quantization. Start experiments with 5,000–10,000 records and 15%–20% handoff samples. Measure handoff precision, missed handoffs, and unnecessary handoffs on routine tasks before setting the ratio. Start GRPO only when rewards reliably reflect real state.
3. The proposed 256 visual tokens, 200–300 ms per step, and 85% autonomous completion remain hypotheses. [Resolution experiments](../training/results/sglang_qwen3vl_benchmark_summary.json) found small-control losses at low pixel counts. Compare full images, dynamic crops, and low-resolution previews. Verify the exact weights, dependencies, and data licenses for each model. The repository license does not cover those materials.
4. Team service requires authentication, session isolation, sticky routing, replacement of outdated frames, cancellation priority, and per-user queue budgets. Size capacity by active duty cycle. Hosted MoE, dedicated GPUs, and separate models are experiments. Avoid GPU count, pricing, or margin commitments without comparable load curves, rental quotes, and measured usage.

```text
Required GPUs = ceil(peak concurrent active sessions / measured sessions per GPU meeting latency and quality targets) + spare GPUs
Monthly cost per user = (GPU fees + gateway and bandwidth + operations and storage + planner and transcription calls) / monthly paying users
```

For each cost, record currency, region, billing period, and source. Estimate peak, average, and low utilization separately. Leave unknown values blank.
