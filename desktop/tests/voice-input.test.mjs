// Run with node --experimental-strip-types desktop/tests/voice-input.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  CONNECTION_PRESETS, LOCAL_ASR, LOCAL_CONTINUOUS, LOCAL_GATEWAY, applyUiMode, architectureFor, changeProfile, connectionDraft,
  connectionFields, canShareControls, draftVoice, editConnection, hasAdvancedConfig, initialWelcomeDraft,
  isLoopbackUrl, localAKindOf, profileOf, resolveRecordedInput, settingsPatch, uiModeOf, voiceInput, voiceRoute,
  cannotTranscribe, catalogNotice, checkable, connectionChanged, localAsrError, speechEndpoint, usesLocalAsr,
} from "../src/shared/connection.ts";
import { DaemonClient, abstainedFilenameDraft, plannerSummary, SpeechCapture, speechDisposition, validVoiceText } from "../src/shared/client.ts";
import {
  cancelNarration, FILE_TRANSCRIPTION_SILENCE_MS, isLikelyVoiceNoiseWhenIdle, isNarrationPlaying,
  isStrictVoicePolicy, isVoiceStopCommand, shouldAutoSendSpokenDraft, speakNarration, VoiceAudioPipeline,
} from "../src/shared/audio.ts";

const gateway = { gateway_profile: "realtime", gateway_url: "http://localhost:9000" };

test("a filtered utterance or local noise cannot mask a later interruption", () => {
  const idle = { state: "idle", session_id: null };
  const review = { state: "waiting_confirmation", session_id: "new" };
  for (const filtered of [true, false]) {
    const capture = new SpeechCapture();
    assert.equal(capture.begin(idle, "local"), false);
    if (filtered) {
      assert.equal(capture.begin(idle, "vad"), false);
      capture.end(); // No final for a pop or low RMS.
    }
    assert.equal(capture.begin(review, "local"), true);
    assert.equal(capture.sequence, 2);
    const stopped = { ...review, state: "idle" };
    assert.equal(capture.begin(stopped, "vad"), false);
    capture.end();
    assert.equal(speechDisposition(capture.finish(), stopped), "draft");
    assert.equal(capture.finish(), null);
  }
});

test("the next VAD onset can interrupt without a local onset and a late echo cannot", () => {
  const old = { state: "idle", session_id: "old" };
  const current = { state: "running", session_id: "new" };
  const capture = new SpeechCapture();
  assert.equal(capture.begin(old, "local"), false);
  assert.equal(capture.begin(current, "vad"), false);
  capture.end();
  assert.equal(capture.begin(current, "vad"), true);
  assert.equal(capture.begin(current, "local"), false);
  assert.equal(capture.begin(current, "vad"), false);
  assert.equal(capture.sequence, 2);
  assert.deepEqual(capture.finish(), current);
});

test("a fresh local onset can interrupt a corrected task without an earlier endpoint", () => {
  const initial = { state: "running", session_id: "one", revision: 0 };
  for (const state of ["running", "waiting_confirmation"]) {
    const current = { ...initial, state, revision: 1 };
    const capture = new SpeechCapture();
    assert.equal(capture.begin(initial, "local"), true);
    assert.equal(capture.begin(current, "vad"), false); // A delayed echo is not a new interruption.
    assert.deepEqual(capture.origin, initial);
    assert.equal(speechDisposition(capture.origin, current), "discard");
    assert.equal(capture.begin(current, "local"), true);
    assert.equal(capture.begin(current, "local"), false);
    assert.equal(capture.begin(current, "vad"), false);
    assert.equal(capture.sequence, 2);
    const origin = capture.finish();
    assert.deepEqual(origin, current);
    assert.equal(speechDisposition(origin, { ...current, state: "waiting_user" }), "draft");
  }
});

test("a delayed final cannot consume a newer local onset or outlive cancellation", () => {
  const idle = { state: "idle", session_id: null };
  const review = { state: "waiting_confirmation", session_id: "two" };
  const capture = new SpeechCapture();
  capture.begin(idle, "vad");
  capture.end();
  assert.equal(capture.begin(review, "local"), true);
  assert.equal(capture.finish(), null);
  assert.deepEqual(capture.origin, review);
  assert.equal(capture.begin(review, "vad"), false);
  capture.end();
  const generation = capture.sequence;
  capture.clear(true);
  assert.notEqual(generation, capture.sequence);
  assert.equal(capture.finish(), null);
  assert.equal(capture.begin(idle, "local"), false);
  assert.deepEqual(capture.finish(), idle);
});

test("a split correction cannot start a second task or replace an edited draft", () => {
  const task = { state: "running", session_id: "one" };
  const idle = { ...task, state: "idle" };
  for (const streaming of [true, false]) {
    const capture = new SpeechCapture();
    assert.equal(capture.begin(task, "local"), true);
    if (streaming) {
      capture.begin(idle, "vad");
      capture.end();
    }
    const first = capture.finish();
    assert.equal(speechDisposition(first, idle), "draft");
    capture.begin(idle, "local");
    if (streaming) {
      capture.begin(idle, "vad");
      capture.end();
    }
    const second = capture.finish();
    assert.equal(speechDisposition(second, idle), "draft"); // Still uploading the first recording.
    assert.equal(speechDisposition(second, idle, true), "draft"); // No "keep" lockout when a draft exists.
    capture.releaseReview();
    assert.equal(speechDisposition(second, idle), "draft");
    capture.begin(idle, "local");
    assert.equal(speechDisposition(capture.finish(), idle), "send");
  }
});

test("a value split from the preceding Notepad command stays a draft through either event order", () => {
  const idle = { state: "idle", session_id: "missing" };
  for (const when of ["before", "during", "after"]) {
    const capture = new SpeechCapture();
    if (when === "before") capture.requireReview(idle.session_id);
    capture.begin(idle, "vad");
    if (when === "during") capture.requireReview(idle.session_id);
    capture.end();
    if (when === "after") capture.requireReview(idle.session_id);
    const value = capture.finish();
    assert.equal(speechDisposition(value, idle), "draft");
    assert.equal(speechDisposition(value, idle, true), "draft");
    const fresh = { ...idle, session_id: "new" };
    assert.equal(speechDisposition(value, fresh), "discard");
    capture.begin(fresh, "local");
    assert.equal(speechDisposition(capture.finish(), fresh), "send");
    capture.releaseReview();
    assert.equal(speechDisposition(value, idle), "draft");
    capture.begin(idle, "local");
    assert.equal(speechDisposition(capture.finish(), idle), "send");
    capture.requireReview(idle.session_id);
    capture.clear(true);
    capture.begin(idle, "vad");
    assert.equal(speechDisposition(capture.finish(), idle), "send");
  }
});

test("an overlapping upload holds the newer recording even without a previous task", () => {
  for (const current of [{ state: "idle", session_id: null }, { state: "idle", session_id: "recent" },
                         { state: "waiting_user", session_id: "question", revision: 1 }]) {
    const capture = new SpeechCapture();
    capture.begin(current, "local");
    const first = capture.finish();
    const sequence = capture.sequence;
    assert.equal(capture.begin(current, "local", true), false);
    assert.ok(capture.sequence > sequence);
    assert.equal(speechDisposition(first, current), "send");
    const second = capture.finish();
    assert.equal(speechDisposition(second, current), "draft");
    assert.equal(speechDisposition(second, current, true), "draft");
    assert.equal(speechDisposition(second, { ...current, session_id: "other" }), "discard");
    capture.begin(current, "local");
    assert.equal(speechDisposition(capture.finish(), current), "send");
  }
});

test("a late final cannot become a new task or approve a pending action", () => {
  const current = state => ({ state, session_id: "one" });
  for (const state of ["idle", "waiting_user", "waiting_confirmation", "running", "paused"]) {
    const origin = current(state);
    assert.equal(speechDisposition(origin, null), "discard");
    assert.equal(speechDisposition(origin, { state, session_id: "two" }), "discard");
    for (const next of ["idle", "running", "waiting_confirmation", "waiting_user", "paused"]) {
      const result = speechDisposition(origin, current(next));
      if (["running", "waiting_confirmation", "paused"].includes(state)) assert.equal(result, "draft");
      else assert.equal(result, state === next ? "send" : "discard");
    }
  }
  const initial = { state: "idle", session_id: null };
  assert.equal(speechDisposition(initial, initial), "send");
  assert.equal(speechDisposition(initial, current("idle")), "discard");
});

test("A sends session-bound speech interruptions and replies, preserving the B control envelope", () => {
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {});
  const messages = [];
  client.send = msg => { messages.push(JSON.parse(JSON.stringify(msg))); return true; };
  client.revision = 3;
  assert.ok(client.interruptForSpeech({state: "running", session_id: "old", revision: 0}));
  assert.ok(client.interruptForSpeech({state: "waiting_confirmation", session_id: "old", revision: 1}));
  assert.ok(client.interruptForSpeech());
  assert.ok(client.startTask("first", "voice", undefined, null));
  assert.ok(client.sendGuidance("red", "question"));
  assert.ok(client.sendGuidance("red", "question", 0));
  assert.deepEqual(messages, [
    {type: "speech_interrupt", revision: 3, session_id: "old", reply_revision: 0},
    {type: "speech_interrupt", revision: 3, session_id: "old", reply_revision: 1},
    {type: "speech_interrupt", revision: 3},
    {type: "task", source: "voice", text: "first", revision: 3, previous_session: null},
    {type: "message", text: "red", revision: 3, reply_to: "question"},
    {type: "message", text: "red", revision: 3, reply_to: "question", source: "voice", reply_revision: 0},
  ]);
});

test("a delayed voice answer cannot fill the next question in the same session", () => {
  const before = { state: "waiting_user", session_id: "one", revision: 1 };
  const capture = new SpeechCapture();
  capture.begin(before, "vad");
  capture.end();
  const origin = capture.finish();
  assert.equal(speechDisposition(origin, before), "send");
  assert.equal(speechDisposition(origin, { ...before, revision: 2 }), "discard");
  assert.equal(speechDisposition(origin, { ...before, state: "idle" }), "discard");
});

test("complete withdrawals agree with the controller without suppressing named actions", () => {
  const cases = JSON.parse(readFileSync(new URL("../../tests/voice_withdrawals.json", import.meta.url)));
  for (const text of cases.withdraw) assert.equal(isVoiceStopCommand(text, true), true, text);
  for (const text of cases.controls) assert.equal(isVoiceStopCommand(text, true), false, text);
  for (const text of [
    "no", "wait", "I'll take over", "等等",
    "不对", "不对﹐", "我来操作", "我来操作。", "不對", "我來操作", "先別動", "不要點", "我來接管", "別點了",
    "趕緊別動", "趕緊不要點",
  ]) assert.equal(isVoiceStopCommand(text), false, text);
});

test("a spoken stop carries the original session and revision while keyboard stops are unconditional", () => {
  const origin = { state: "waiting_user", session_id: "old", revision: 3 };
  const capture = new SpeechCapture();
  capture.begin(origin, "vad");
  assert.equal(speechDisposition(capture.origin, { ...origin, revision: 4 }), "discard");
  assert.equal(speechDisposition(capture.origin, { ...origin, session_id: "new" }), "discard");
  const running = { state: "running", session_id: "run", revision: 2 };
  capture.finish();
  capture.begin(running, "vad");
  assert.equal(speechDisposition(capture.origin, { ...running, revision: 3 }), "discard");
  const messages = [];
  const client = new DaemonClient("http://127.0.0.1", "ws://127.0.0.1/ws", { onOverlay() {} });
  client.revision = 17;
  client.send = value => messages.push(JSON.parse(JSON.stringify(value)));
  client.stop("voice_stop", true, { state: "waiting_user", session_id: "old", revision: 3 });
  client.stop("voice_stop", false, { state: "idle", session_id: null });
  client.stop("hotkey");
  assert.deepEqual(messages, [
    { type: "stop", reason: "voice_stop", keep_listening: true, revision: 17, session_id: "old", reply_revision: 3 },
    { type: "stop", reason: "voice_stop", revision: 17, session_id: null },
    { type: "stop", reason: "hotkey" },
  ]);
});

test("a voice stop is confirmed only by the daemon after it stops the task", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onOverlay() {}, onTimeline: item => timeline.push(item),
  });
  const paused = { state: "paused", session_id: "task", revision: 1 };
  assert.equal(client.stop("voice_stop", true, paused), false);
  client.send = () => true;
  assert.equal(client.stop("voice_stop", true, paused), true);
  const event = type => client.handleMessage({ type: "event", event: { type, data: { reason: "voice_stop" } } });
  event("stop_requested");
  assert.deepEqual(timeline, []);
  client.handleMessage({type: "error", code: "voice_stop_stale", message: "private detail"});
  assert.equal(timeline.at(-1).kind, "error");
  assert.match(timeline.at(-1).text, /Press Stop/);
  assert.doesNotMatch(timeline.at(-1).text, /private|Stopped by voice/);
  event("stopped");
  assert.equal(timeline.at(-1).text, "Stopped by voice");
});

test("only complete quoted literals hide stop commands, including in partial transcripts", () => {
  for (const final of [false, true]) {
    for (const text of ["输入‘别点’", "输入'别点'", "Type 'stop now'", "Type 'don't stop now'",
                        "Type ‘wait, don’t stop now’", "Type 'please, stop'", "输入「别点」",
                        'Type "hello, \\"stop now\\""']) {
      assert.equal(isVoiceStopCommand(text, final), false, text);
    }
    for (const text of ["输入‘别点", "Type 'stop now", "Type ‘stop now don’t", "Type 'stop now don't",
                        "输入‘点击’，别点", "Type 'hello', stop", "I'll wait, stop", "Click Save, stop now"]) {
      assert.equal(isVoiceStopCommand(text, final), true, text);
    }
  }
});

test("partial and final speech distinguish a button from a stop request", () => {
  for (const text of ["点击取消", "点击取消按钮。", "选择暂停", "打开停车场", "搜索暂停键", "输入取消",
                      "Click Stop", "click the Cancel button", "Press pause", "type stop", "点击“停止”", "点取消",
                      "按暂停", "输入“别动”", "type “hello, stop now”", "Click on the Stop",
                      "暂停视频", "暂停一下视频", "暂停播放", "把视频暂停", "停止播放", "暂停音乐",
                      "pause video", "pause the video", "pause music", "stop playback"]) {
    assert.equal(isVoiceStopCommand(text), false, text);
  }
  for (const text of ["停止", "暂停一下！", "停停停。", "快停下", "别点取消", "不要动", "点击取消，停下！",
                      "暂停视频，停下！",
                      "Stop", "please stop", "Cancel", "abort", "freeze", "click here, stop now", "点击保存然后停",
                      "click Save stop", "click the button then stop", "Please stop what you are doing", "点击保存快停"]) {
    assert.equal(isVoiceStopCommand(text), true, text);
  }
  // Compact fast-action output format survives draft creation and settings save round-trip.
  const compactSaved = {
    provider: "deepseek",
    model: "deepseek-flash",
    base_url: "https://api.deepseek.com/v1",
    effective_base_url: "https://api.deepseek.com/v1",
    effective_model: "deepseek-flash",
    has_api_key: true,
    openai_tool_calling: false,
    openai_json_format: "compact",
    openai_hd_points: true,
    voice_input: "off",
    policy: "balanced",
    gateway_url: "",
    gateway_profile: "auto",
  };
  const compactDraft = connectionDraft(compactSaved);
  assert.equal(compactDraft.output, "compact");
  const compactPatch = settingsPatch(compactDraft, compactSaved);
  assert.equal(compactPatch.openai_json_format, "compact");
  assert.equal(compactPatch.openai_tool_calling, false);
  // Voice stop keeps live microphone open while manual stop keeps full stop payload.
  const sentStops = [];
  const stopClient = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: () => {}, onOverlay: () => {}, onStatusPatch: () => {},
  });
  stopClient.send = (payload) => { sentStops.push(payload); return true; };
  stopClient.stop("voice_stop", true);
  stopClient.stop("user");
  assert.deepEqual(sentStops, [
    { type: "stop", reason: "voice_stop", keep_listening: true },
    { type: "stop", reason: "user" },
  ]);
  const hudSrc = readFileSync(new URL("../src/hud/HudApp.tsx", import.meta.url), "utf8");
  assert.ok(hudSrc.includes('stop("voice_stop", keepListening, origin)'));
  assert.ok(hudSrc.includes('isVoiceStopCommand(text, Boolean(origin))'));
  assert.equal(hudSrc.includes('stopAll("voice_stop")'), false);
  for (const text of ["上。", "下下下", "右右右右！", "点击暂停", "打开浏览器", "打开Chrome", "点击Save", "搜索2048"]) assert.equal(isLikelyVoiceNoiseWhenIdle(text), false);
  for (const text of ["", "嗯", "啊啊啊", "呃呃", "um", "不춰요.", "That是已经."]) assert.equal(isLikelyVoiceNoiseWhenIdle(text), true);
  // Spoken draft auto-send policy strictly respects SpeechCapture's draft/review safety boundaries.
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "send", autoSendEnabled: true, hasDraft: false, originState: "idle", currentState: "idle", daemonReviewRequired: false }), true);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "send", autoSendEnabled: true, hasDraft: false, originState: "waiting_user", currentState: "waiting_user", daemonReviewRequired: false }), true);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "draft", autoSendEnabled: true, hasDraft: false, originState: "idle", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "draft", autoSendEnabled: true, hasDraft: false, originState: "running", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "draft", autoSendEnabled: true, hasDraft: false, originState: "waiting_confirmation", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "draft", autoSendEnabled: true, hasDraft: false, originState: "paused", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "send", autoSendEnabled: true, hasDraft: false, originState: "idle", currentState: "idle", daemonReviewRequired: true }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "send", autoSendEnabled: true, hasDraft: true, originState: "idle", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "send", autoSendEnabled: false, hasDraft: false, originState: "idle", currentState: "idle", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "draft", autoSendEnabled: true, hasDraft: false, originState: "running", currentState: "running", daemonReviewRequired: false }), false);
  assert.equal(shouldAutoSendSpokenDraft({ disposition: "discard", autoSendEnabled: true, hasDraft: false, originState: "idle", currentState: "idle", daemonReviewRequired: false }), false);
});

test("local shortcuts, planner selection, returned proposals and client refusals stay distinct", () => {
  const timeline = [], status = {};
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item.text), onOverlay: () => {},
    onStatusPatch: patch => Object.assign(status, patch),
  });
  const emit = (type, data) => client.handleMessage({ type: "event", event: { type, data } });
  emit("tier", { tier: "L0" });
  assert.equal(plannerSummary(status.planner, status.first_proposal), timeline[0]);
  emit("task", {});
  assert.equal(plannerSummary(status.planner, status.first_proposal), "");
  emit("tier", { tier: "L2" });
  emit("observation", { planner: "flash", path_start: true });
  emit("observation", { planner: "flash", path_start: false });
  assert.deepEqual(timeline, ["Using L0 local shortcuts for this turn", "Using DeepSeek Flash for this turn"]);
  emit("model_proposal", { planner: "flash", kind: "click", label: "private label" });
  assert.match(timeline.at(-1), /Flash returned click.*Checked/);
  const first = timeline.at(-1);
  emit("user_message", { confirm: "approve" });
  assert.equal(plannerSummary(status.planner, status.first_proposal), first);
  for (const [cause, expected] of [["disabled", "disabled"], ["ambiguous", "overlap"], ["partial", "all of the window"],
                                   ["mismatch", "match the suggested"], ["distance", "too far"], ["unresolved", "original target"]]) {
    emit("error", { code: "control_conflict", cause });
    assert.ok(timeline.at(-1).includes(expected), cause);
  }
  emit("error", { code: "control_changed", cause: "foreground_changed" });
  assert.match(timeline.at(-1), /front window changed/);
  emit("error", { code: "control_changed", cause: "pixels_changed" });
  assert.match(timeline.at(-1), /target area changed/);
  assert.equal(timeline.join("").includes("private label"), false);
  assert.equal(plannerSummary(status.planner, status.first_proposal), first);
  emit("user_message", {});
  assert.equal(plannerSummary(status.planner, status.first_proposal), "");
});

test("Windows native clicks require an assisted A draft and an explicit opt-in", () => {
  const initial = { ...saved, windows_uia: { status: "idle", count: 0 } };
  const draft = { ...connectionDraft(initial), visionOnly: false, anchor: true, output: "normalized" };
  assert.equal(settingsPatch(draft, initial).windows_uia_actions, false);
  const enabled = { ...draft, nativeControls: true };
  const patch = settingsPatch(enabled, initial);
  assert.equal(patch.windows_uia_actions, true);
  assert.equal(patch.openai_tool_calling, false);
  assert.equal(connectionDraft({ ...initial, ...patch }).output, "normalized");
  for (const edits of [{ visionOnly: true }, { anchor: false }, { policy: "guide" }, { profile: "continuous", voice: "native" }]) {
    assert.equal(settingsPatch({ ...enabled, ...edits }, initial).windows_uia_actions, false);
  }
  assert.ok(!("windows_uia_actions" in settingsPatch(enabled, saved)));
});

test("sharing is independent of local anchoring and bound to the saved action recipient", () => {
  const initial = {
    ...saved, windows_uia: { status: "idle", count: 0 }, vision_only: false, share_controls: false,
    grounding_anchor: false, voice_input: "off",
  };
  for (const profile of [null, "step", "continuous"]) {
    const config = { ...initial, gateway_profile: profile || "auto", gateway_url: profile ? LOCAL_GATEWAY : "",
      connection: { mode: profile === "continuous" ? "realtime" : "step" } };
    const draft = connectionDraft(config);
    assert.equal(draft.shareControls, false);
    const enabled = editConnection(draft, { shareControls: true }, config);
    assert.equal(canShareControls(enabled, config), true);
    const patch = settingsPatch(enabled, config);
    assert.equal(patch.share_controls, true);
    assert.equal(patch.grounding_anchor, false);
    assert.equal(patch.windows_uia_actions, false);
    const reloaded = { ...config, ...patch };
    assert.equal(connectionDraft(reloaded).shareControls, true);
    assert.equal(changeProfile(enabled, profile === null ? "step" : null).shareControls, false);
    const changed = profile === null ? [{ provider: "codex" }, { model: "other" }, { baseUrl: "https://example.test" }]
      : [{ [profile === "continuous" ? "live" : "gateway"]: { url: "ws://localhost:8877", token: "" } }];
    for (const fields of [...changed, { visionOnly: true }]) {
      const next = editConnection(enabled, fields, reloaded);
      assert.equal(next.shareControls, false);
      assert.equal(settingsPatch({ ...next, shareControls: true }, reloaded).share_controls, false);
      const revert = Object.fromEntries(Object.keys(fields).map(key => [key, enabled[key]]));
      assert.equal(editConnection(next, revert, reloaded).shareControls, false);
    }
    const inactive = profile === null ? { gateway: { url: "http://localhost:7777", token: "" } } : { model: "inactive" };
    assert.equal(editConnection(enabled, { ...inactive, sttUrl: "http://localhost:7777" }, config).shareControls, true);
    assert.equal(canShareControls(enabled, { ...config, windows_uia: { status: "unavailable" } }), false);
    assert.ok(!("share_controls" in settingsPatch(enabled, { ...config, share_controls: undefined })));
  }
});

test("HUD explains a discarded locator suggestion and how to uncover a hidden target", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item.text), onOverlay: () => {},
  });
  client.handleMessage({ type: "event", event: { type: "grounding_rejected", data: { reason: "distance" } } });
  client.handleMessage({ type: "event", event: { type: "error", data: { code: "client_obscured" } } });
  assert.match(timeline[0], /Holo.*original position/);
  assert.match(timeline[1], /nothing ran.*Move the orb/);
});

test("an edited transcript addresses one review without becoming guidance or a task", () => {
  const messages = [], requests = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", { onConfirmRequest: req => requests.push(req) });
  client.send = message => { messages.push(message); return true; };
  const draft = { request_id: "a", category: "voice_text", voice_text: "rain storm" };
  client.handleMessage({ type: "event", event: { type: "confirm_request", data: draft } });
  assert.deepEqual(requests, [draft]);
  for (const bad of ["", " ", " leading", "trailing ", "go\npress", "a\0b", 'a"b', "\u202eone", "📝".repeat(257)]) {
    assert.equal(validVoiceText(bad), false);
    assert.equal(client.resolveConfirmation(true, "a", false, undefined, bad), false);
  }
  assert.equal(validVoiceText("📝".repeat(256)), true);
  assert.equal(client.resolveConfirmation(false, "a", false, undefined, "ignored"), false);
  assert.equal(client.resolveConfirmation(true, "", false, undefined, "ignored"), false);
  assert.equal(client.resolveConfirmation(true, "a", true, undefined, "Rain  Storm!"), true);
  assert.deepEqual(messages, [{ type: "confirm", request_id: "a", approved: true, hud_click: true, voice_text: "Rain  Storm!" }]);
  client.handleMessage({ type: "event", event: { type: "confirm_result", data: { request_id: "a" } } });
  assert.deepEqual(requests, [draft, null]);
});

test("HUD confirmation alternatives address one request and never authorize an input", () => {
  const messages = [], timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", { onTimeline: item => timeline.push(item.text) });
  client.send = message => { messages.push(message); return true; };
  for (const alternative of ["reobserve", "point", "clarify"]) {
    assert.equal(client.resolveConfirmation(true, "a", false, alternative), false);
    assert.equal(client.resolveConfirmation(false, "", false, alternative), false);
    assert.equal(client.resolveConfirmation(false, "a", true, alternative), true);
    assert.deepEqual(messages.pop(), { type: "confirm", request_id: "a", hud_click: true, approved: false, alternative });
    assert.equal(messages.length, 0);
  }
  client.handleMessage({ type: "event", event: { type: "reobserve", data: { reason: "control_retry" } } });
  assert.match(timeline[0], /Looking at the current window again/);
  for (const data of [{}, { control_hint_count: 0 }, { control_hint_count: 17 }]) {
    client.handleMessage({ type: "event", event: { type: "observation", data } });
  }
  assert.equal(timeline.length, 3);
  assert.match(timeline[1], /No control summaries/);
  assert.match(timeline[2], /17 control summaries/);
});

test("unverified results remain explicit in HUD and narration", () => {
  const timeline = [], speech = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item.text), onSpokenMessage: text => speech.push(text),
  });
  const finish = data => client.handleMessage({ type: "event", event: { type: "done", data } });
  finish({ verification: "unknown", text: "Sent" });
  finish({ verification: "unknown", reason: "preview_only", text: "Check the mark" });
  finish({ verification: "unknown", reason: "entry_checked", text_verification: "matched" });
  finish({ verification: "unknown", reason: "entry_checked", text_verification: "unknown", text: "Sent" });
  finish({ verification: "unknown", reason: "notepad_edited", text_verification: "matched", text: "Repeated once and checked." });
  finish({ verification: "unknown", reason: "notepad_edited", text_verification: "unknown", text: "Sent" });
  finish({ verification: "unknown", reason: "click_dispatched" });
  for (const effect of ["changed", "unchanged", "selected", "toggled"]) finish({ reason: "click_dispatched", effect });
  for (const reason of ["control_checked", "control_already_set"]) {
    finish({ verification: "unknown", reason, control_verification: "matched" });
    finish({ verification: "unknown", reason, control_verification: "unknown", text: "Unverified" });
  }
  assert.deepEqual(timeline, ["Result needs checking · Sent", "Check the mark", "The typed text was verified. Check that it's in the right document or form.", "Result needs checking · Sent",
    "Repeated once and checked.", "Result needs checking · Sent",
    "Sent one click. The actual result still needs checking.", "The screen changed after the click. Check the actual result.", "Clicked once, but no screen change was detected. Please check.",
    "Clicked once. The target is now selected.", "Clicked once. The toggle change was verified.",
    "Done in one action, and the target is now in the requested state.", "Result needs checking · Unverified",
    "The target was already in that state, so nothing was clicked.", "Result needs checking · Unverified"]);
  assert.deepEqual(speech, timeline);
});

test("a refusal ends with a safety notice without replaying model text or announcing completion", () => {
  const timeline = [];
  const speech = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onSpokenMessage: text => speech.push(text),
  });
  for (const reason of ["action_declined", "safety_blocked", "dictation_declined", "edit_declined", "user", "unknown"]) {
    client.handleMessage({ type: "event", event: { type: "stopped", data: { reason, text: "private" } } });
  }
  assert.deepEqual(timeline.map(item => item.kind), Array(4).fill("safety"));
  assert.match(timeline[0].text, /denied.*stopped/);
  assert.match(timeline[1].text, /blocked.*stopped/);
  assert.match(timeline[2].text, /Dictation canceled/);
  assert.match(timeline[3].text, /Edit canceled/);
  assert.doesNotMatch(JSON.stringify(timeline), /private|complete|undo/i);
  assert.deepEqual(speech, []);
});

test("denied actions and edit limits never imply an input or echo a proposal", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onStatusPatch: () => {}, onOverlay: () => {},
  });
  client.handleMessage({ type: "event", event: { type: "action", data: {
    denied: true, action: { type: "key" }, ok: false, describe: "private proposal", detail: "private",
  } } });
  assert.match(timeline[0].text, /denied.*nothing ran/);
  assert.equal(timeline[0].ok, false);
  assert.doesNotMatch(JSON.stringify(timeline), /private/);
  client.handleMessage({ type: "event", event: { type: "error", data: {
    code: "document_preparation", cause: "step_budget",
  } } });
  assert.match(timeline.at(-1).text, /at least two steps.*cursor hasn't moved/);
});

test("the Notepad draft quick-rewrite flag is removed from error notices", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onOverlay: () => {},
  });
  const data = { code: "dictation_destination", cause: "review_notepad", spoken_draft: true, edit_range: [3, 7] };
  client.handleMessage({ type: "event", event: { type: "error", session_id: "current", data } });
  assert.equal(Boolean(timeline.at(-1).canDraftNotepad), false);
});

test("only a pre-click target handoff can offer the current spoken command for editing", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onOverlay: () => {},
  });
  for (const code of ["control_state_missing", "control_state_target", "control_state_mismatch",
      "control_state_unknown", "input_uncertain", "control_changed", "step_abstained", "unverified_result"]) {
    for (const cause of ["spoken_target", "", "control_mismatch"]) {
      const event = { type: "error", session_id: "current", data: { code, cause, edit_range: [7, 15] } };
      client.handleMessage({ type: "event", event });
      const canEdit = cause === "spoken_target" &&
        ["control_state_missing", "control_state_target", "step_abstained"].includes(code);
      assert.equal(timeline.at(-1).retrySession, canEdit ? "current" : undefined);
      assert.deepEqual(timeline.at(-1).retryRange, canEdit ? [7, 15] : undefined);
      assert.equal(timeline.at(-1).text.includes("hyphens"), canEdit);
    }
  }
  for (const span of [undefined, null, 5, "1,3", [3], [1, 2, 3], [1, 1], [2, 1], [-1, 8], [1, 2.5], ["1", 2]]) {
    client.handleMessage({ type: "event", event: { type: "error", session_id: "current",
      data: { code: "step_abstained", cause: "spoken_target", edit_range: span } } });
    assert.equal(timeline.at(-1).retrySession, "current");
    assert.equal(timeline.at(-1).retryRange, undefined);
  }
});

test("draft edits require a pre-input voice handoff and its session", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onOverlay: () => {},
  });
  for (const code of ["dictation_incomplete", "dictation_ambiguous", "dictation_destination", "dictation_target",
                      "edit_needs_phrase", "speech_fragment", "speech_target", "step_abstained",
                      "input_uncertain", "unverified_result"]) {
    for (const session_id of ["current", null]) {
      for (const marker of [true, "true", false, undefined]) {
        const data = { code, spoken_draft: marker, edit_range: [2, 5] };
        client.handleMessage({ type: "event", event: { type: "error", session_id, data } });
        const editable = session_id && marker === true && !["input_uncertain", "unverified_result"].includes(code);
        assert.equal(timeline.at(-1).retrySession, editable ? session_id : undefined);
        const named = code === "dictation_ambiguous" || code === "dictation_destination";
        assert.deepEqual(timeline.at(-1).retryRange, editable && named ? [2, 5] : undefined);
      }
    }
  }
});

test("abstained filename draft selects only unambiguous whole-file names and extensions", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onOverlay: () => {},
  });
  function inspect(text, change = {}, session_id = "live") {
    const data = { code: "step_abstained", spoken_draft: true, ...change };
    client.handleMessage({ type: "event", event: { type: "error", session_id, data } });
    return abstainedFilenameDraft(text, timeline.at(-1));
  }
  const utf16Offset = (text, cpIndex) => Array.from(text).slice(0, cpIndex).join("").length;

  for (const [text, target, suffix] of [
    ['Select "初稿📄.txt" without opening it.', "初稿📄.txt", "txt"],
    ["Select summary.text without opening it.", "summary.text", "text"],
    ["select report 1.text.", "report 1.text", "text"],
    ["Please only select Report 11.Text, without opening.", "Report 11.Text", "Text"],
    ["Just select v1.2.text without opening it!", "v1.2.text", "text"],
    ["Select summary.text", "summary.text", "text"],
    ["只选中 summary.text。", "summary.text", "text"],
    ["请选中「初稿📄.txt」，不要打开。", "初稿📄.txt", "txt"],
    ["请选中 Report 11.Text，不要打开。", "Report 11.Text", "Text"],
    ["帮我选中 report 1.text 别打开！", "report 1.text", "text"],
    ["选中summary.text", "summary.text", "text"],
    ["只需选中 𠀀报告 2.text。", "𠀀报告 2.text", "text"],
    ["Select “初稿.TXT” without opening it.", "初稿.TXT", "TXT"],
    ["Select notes.txt", "notes.txt", "txt"],
  ]) {
    const result = inspect(text);
    assert.ok(result, text);
    assert.equal(result.name, target, text);
    assert.equal(result.suffix, suffix, text);
    const chars = Array.from(text);
    assert.equal(chars.slice(result.nameRange[0], result.nameRange[1]).join(""), target, text);
    assert.equal(chars[result.extensionRange[0] - 1], ".", text);
    assert.equal(chars.slice(result.extensionRange[0], result.extensionRange[1]).join(""), suffix, text);
    const nStart = utf16Offset(text, result.nameRange[0]);
    const nEnd = utf16Offset(text, result.nameRange[1]);
    assert.equal(text.slice(nStart, nEnd), target, text);
    const eStart = utf16Offset(text, result.extensionRange[0]);
    const eEnd = utf16Offset(text, result.extensionRange[1]);
    assert.equal(text.slice(eStart, eEnd), suffix, text);
    assert.equal(text[eStart - 1], ".", text);
  }
  // Nullable notices and missing/wrong event metadata must stay generic.
  assert.equal(abstainedFilenameDraft('Select "a.txt".', null), undefined);
  assert.equal(abstainedFilenameDraft('Select "a.txt".', undefined), undefined);
  assert.equal(inspect("Select report 1.text.", {}, null), undefined);
  assert.equal(inspect("Select report 1.text.", { spoken_draft: false }), undefined);
  assert.equal(inspect("Select report 1.text.", { code: "unverified_result" }), undefined);
  assert.equal(inspect("Select report 1.text.", { code: "control_state_target", cause: "spoken_target", edit_range: [7, 20] }), undefined);
  assert.equal(inspect("Select report 1.text.", { cause: "spoken_target", edit_range: [7, 20] }), undefined);
  // Generic message is unchanged when spoken_draft is present.
  inspect("Select report 1.text.");
  assert.match(timeline.at(-1).text, /Couldn't decide the next step, so it stopped\./);
  // Reject non-selection, mixed language, multiple names, paths, URLs, quotes, control chars, bad suffixes, oversized targets.
  const longTarget = "a".repeat(116) + ".text";
  for (const text of [
    "Select " + longTarget + ".",
    "Check summary.text box.",
    "Uncheck summary.text without opening it.",
    "勾选 summary.text 复选框",
    "Type hello in summary.text",
    "在 summary.text 中输入你好",
    "Select summary.text, do not submit.",
    "Select summary.text and delete it.",
    "只选中 summary.text，不要提交。",
    "Select summary.text 不要打开",
    "只选中 summary.text without opening it.",
    "Select a.txt b.txt",
    "Select foo.pdf bar.txt without opening it.",
    'Select "a.txt" "b.txt"',
    'Select "a.txt" and "b.txt"',
    'Select "a.txt" a.txt',
    "Select a.txt, b.txt",
    "Select ..\\summary.text without opening it.",
    "Select folder/summary.text.",
    "Select C:\\summary.text.",
    "Select https://example.com/a.txt.",
    "Select www.example.com.",
    "Select 'summary.text'.",
    'Select "summary.text',
    'Select " summary.text "',
    "Select summary.text\n.",
    "Select \u202esummary.text.",
    "Select summary .text.",
    "Select summary. text.",
    "Select report..text.",
    "Select .text.",
    "Select report.123.",
    "Select report.text1234567890.",
    "Select report text.",
    "Select first.text.",
  ]) {
    assert.equal(inspect(text), undefined, text);
  }
  client.handleMessage({ type: "event", event: { type: "done", session_id: "live", data: { code: "action_declined" } } });
  assert.equal(abstainedFilenameDraft("Select report 1.text.", timeline.at(-1)), undefined);
});

test("HUD distinguishes an abstention before input from an uncertain result after input", () => {
  const timeline = [];
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onTimeline: item => timeline.push(item), onOverlay: () => {},
  });
  for (const code of ["step_abstained", "unverified_result", "dictation_incomplete", "edit_disabled",
                      "speech_fragment", "edit_needs_phrase", "speech_target"]) {
    client.handleMessage({ type: "event", event: { type: "error", data: { code } } });
    assert.equal(timeline.at(-1).code, code);
  }
  assert.match(timeline[0].text, /new instruction/);
  assert.match(timeline[1].text, /before repeating/);
  assert.match(timeline[2].text, /Edit what you said/);
  assert.match(timeline[3].text, /local combined actions/);
  assert.match(timeline[4].text, /Add the action/);
  assert.match(timeline[5].text, /clipboard was not used/);
  assert.match(timeline[6].text, /full name/);
  for (const [clarification, tip] of [
    ["state", /What state/], ["scope", /one thing/], ["target", /full name/], ["click", /current window/],
  ]) {
    const data = { code: "step_abstained", clarification, message: "private data" };
    client.handleMessage({ type: "event", event: { type: "error", data } });
    assert.match(timeline.at(-1).text, tip);
    assert.doesNotMatch(timeline.at(-1).text, /private data/);
  }
  for (const [code, hint] of [
    ["input_uncertain", /before repeating/], ["native_input_uncertain", /before repeating/],
    ["input_release_failed", /keyboard and mouse/],
    ["held_input_conflict", /input was blocked.*complete shortcut/],
    ["display_unavailable", /main display and scaling/],
    ["gateway_lost", /gateway connection dropped.*Check/],
    ["rate_limited", /busy.*try again later/],
    ["guide_repeated", /repeated marking.*No application/],
    ["guide_only", /Nothing was clicked.*Settings.*Balanced/], ["read_only_task", /only to look or point/],
    ["loop_guard", /repeated with no screen change/],
    ["no_progress", /Two actions in a row/], ["repeated_click", /repeated click was blocked/],
    ["control_state_target", /nothing was clicked/], ["control_state_missing", /nothing was clicked/],
    ["control_state_unknown", /before clicking again/], ["control_state_mismatch", /isn't in the requested state/],
    ["control_scope", /at a time/],
    ["document_preparation", /clear the selection/], ["document_changed", /document, selection/],
    ["entry_target_mismatch", /typing target/], ["entry_focus_changed", /cursor position/],
    ["entry_mismatch", /before repeating/],
  ]) {
    client.handleMessage({ type: "event", event: { type: "error", data: { code, message: "private label" } } });
    assert.match(timeline.at(-1).text, hint);
    assert.ok(!timeline.at(-1).text.includes("private label"));
  }
  const changed = { code: "control_changed", cause: "navigation_changed" };
  client.handleMessage({ type: "event", event: { type: "error", data: changed } });
  assert.match(timeline.at(-1).text, /page reloaded or changed.*old action was blocked/);
  for (const [code, hint] of [["confirmation_required", /confirm or deny button/], ["confirmation_invalid", /expired/]]) {
    client.handleMessage({ type: "error", code, message: "private detail" });
    assert.match(timeline.at(-1).text, hint);
    assert.doesNotMatch(timeline.at(-1).text, /private detail/);
  }
  for (const [cause, hint] of [["foreground_unavailable", /front window/], ["pointer_down", /mouse/],
                               ["document_changed", /document changed/], ["caret_changed", /cursor/]]) {
    const data = { code: "dictation_target", cause };
    client.handleMessage({ type: "event", event: { type: "error", data } });
    assert.match(timeline.at(-1).text, hint);
  }
});

test("the daemon and the settings preview agree for current and legacy connections", () => {
  const cases = JSON.parse(readFileSync(new URL("../../tests/connection_cases.json", import.meta.url)));
  for (const [name, input, architecture, , voice] of cases) {
    const settings = { provider: "openai", ...input, has_stt_api_key: !!input.stt_api_key };
    assert.equal(architectureFor(profileOf(settings)), architecture, name);
    assert.equal(voiceRoute(settings), voice, name);
    assert.equal(usesLocalAsr(connectionDraft(settings), settings), name.startsWith("local-asr-"), name);
  }
  assert.equal(voiceInput({ ...gateway, connection: { voice: "off" } }), "off");
  assert.equal(resolveRecordedInput({ ...gateway, voice_input: "gateway" }, "off"), "unavailable");
});

const saved = {
  provider: "openai", effective_model: "vl", effective_base_url: "http://localhost:8000/v1",
  stt_base_url: "http://localhost:8178/v1", stt_model: "whisper-1", has_stt_api_key: true,
  policy: "strict", voice_input: "whisper", connection_revision: 7, vision_only: true,
};

test("local ASR uses the same unkeyed destination for test, save and reload without changing draft permissions", () => {
  const initial = { ...saved, voice_input: "off", stt_base_url: LOCAL_ASR + "/", voice_auto_send: false };
  const prior = connectionDraft(initial);
  const selected = { voice: "stream", sttUrl: LOCAL_ASR, sttKey: "", clearSttKey: true };
  for (const profile of [null, "step", "continuous"]) {
    const draft = editConnection(changeProfile(prior, profile), selected, initial);
    assert.equal(prior.voice, "off");
    assert.equal(usesLocalAsr(draft, initial), true);
    const endpoint = speechEndpoint(draft, initial);
    assert.deepEqual(endpoint, { stt_base_url: LOCAL_ASR, clear_stt_api_key: true });
    const patch = settingsPatch(draft, initial);
    assert.equal(patch.voice_auto_send, false);
    assert.equal(patch.voice_input, "stream");
    assert.equal(patch.stt_api_key, undefined);
    assert.equal(patch.clear_stt_api_key, true);
    assert.equal(patch.stt_base_url, endpoint.stt_base_url);
    const applied = { ...initial, ...patch, has_stt_api_key: false };
    assert.ok(usesLocalAsr(connectionDraft(applied), applied));
    const keyed = editConnection(draft, { sttKey: "manual" }, initial);
    assert.equal(usesLocalAsr(keyed, initial), false);
    assert.deepEqual(speechEndpoint(keyed, initial), { stt_base_url: LOCAL_ASR, stt_api_key: "manual" });
    const moved = editConnection(draft, { sttUrl: LOCAL_ASR + "/custom" }, initial);
    assert.equal(usesLocalAsr(moved, initial), false);
    assert.equal(settingsPatch(moved, initial).clear_stt_api_key, undefined);
    const inactive = settingsPatch({ ...draft, voice: "off" }, initial);
    assert.ok(!("clear_stt_api_key" in inactive || "stt_base_url" in inactive));
  }
  assert.match(localAsrError("port"), /17881/);
  assert.match(localAsrError("dependencies"), /pip install/);
});

test("Codex saves only a model override, priority and an explicit speech route", () => {
  const prior = { ...saved, provider: "codex", codex_fast: true, model: "", effective_model: "gpt-6.3-astra",
    voice_input: "auto" };
  const draft = { ...connectionDraft(prior), apiKey: "unused", sttKey: "unused" };
  const patch = settingsPatch(draft, prior);
  assert.equal(patch.model, "");
  assert.equal(patch.codex_fast, true);
  for (const field of ["base_url", "api_key", "monitor", "stt_api_key", "openai_tool_calling"]) {
    assert.equal(field in patch, false, field);
  }
  assert.equal(voiceRoute(patch), "off");
  const reloaded = connectionDraft({ ...prior, ...patch });
  assert.equal(reloaded.model, "");
  assert.equal(reloaded.codexFast, true);
  assert.equal(settingsPatch({ ...reloaded, codexFast: false }, prior).codex_fast, false);
  assert.equal("codex_fast" in settingsPatch(changeProfile(draft, "step"), prior), false);
  assert.equal(settingsPatch({ ...draft, voice: "whisper", sttKey: "speech" }, prior).stt_api_key, "speech");
});

test("switching recipes keeps drafts separate and never submits inactive credentials", () => {
  const direct = { ...connectionDraft(saved), apiKey: "direct-key", sttKey: "stt-key" };
  const step = { ...changeProfile(direct, "step"), gateway: { url: "ws://localhost:8701", token: "step-key" } };
  const live = { ...changeProfile(step, "continuous"), voice: "native", live: { url: "ws://localhost:8702", token: "live-key" } };
  const b = settingsPatch(live, saved);
  assert.equal(b.connection_revision, 7);
  assert.equal(b.gateway_profile, "continuous");
  assert.equal(b.gateway_token, "live-key");
  assert.equal(b.gateway_url, "ws://localhost:8702");
  for (const name of ["api_key", "stt_base_url", "stt_api_key", "stt_model", "local_fast_commands"]) {
    assert.equal(name in b, false, name);
  }
  const back = changeProfile(live, "step");
  assert.equal(draftVoice(back, saved), "off");
  const a = settingsPatch({ ...back, voice: "gateway" }, saved);
  assert.equal(a.gateway_token, "step-key");
  assert.equal(a.gateway_url, "ws://localhost:8701");
  assert.equal(a.voice_input, "gateway");
  assert.equal(a.temporal_context, false);
  assert.equal(a.policy, "strict");
  assert.ok(!("api_key" in a || "stt_api_key" in a || "stt_base_url" in a));
  const restored = settingsPatch(changeProfile(back, null), saved);
  assert.equal(restored.api_key, "direct-key");
  assert.equal(restored.gateway_url, "");
  assert.ok(!("gateway_token" in restored));
});

test("both drivers expose the same desktop controls without re-enabling shortcuts in vision-only mode", () => {
  for (const profile of [null, "step", "continuous"]) {
    const draft = { ...changeProfile(connectionDraft(saved), profile),
      visionOnly: false, localFast: false, anchor: false, maxSteps: "12", stream: false };
    const patch = settingsPatch(draft, saved);
    assert.equal(patch.max_steps, 12);
    assert.equal(patch.stream_actions, false);
    assert.equal(patch.local_fast_commands, false);
    assert.equal(patch.grounding_anchor, false);
    const pure = settingsPatch({ ...draft, visionOnly: true, localFast: true, anchor: true }, saved);
    assert.ok(!("local_fast_commands" in pure || "grounding_anchor" in pure));
    const reload = connectionDraft({ ...saved, ...pure });
    assert.equal(reload.visionOnly, true);
    const changes = settingsPatch({ ...reload, visionOnly: false, localFast: true, anchor: true }, { ...saved, ...pure });
    const editable = connectionDraft({ ...saved, ...pure, ...changes });
    assert.equal(editable.visionOnly, false);
    assert.ok(editable.anchor && editable.localFast);
  }
});

test("invalid input combinations cannot be saved or silently changed to shared transcription", () => {
  const direct = connectionDraft(saved);
  assert.throws(() => settingsPatch({ ...direct, sttUrl: " " }, saved), /transcription service/);
  assert.throws(() => settingsPatch({ ...direct, voice: "gateway" }, saved), /voice input/);
  assert.throws(() => settingsPatch({ ...direct, maxSteps: "0" }, saved), /steps/);
  const step = { ...changeProfile(direct, "step"), voice: "gateway" };
  assert.equal(changeProfile(step, null).voice, "off");
  assert.equal(settingsPatch(step, saved).voice_input, "gateway");
  assert.throws(() => settingsPatch({ ...step, gateway: { url: " ", token: "" } }, saved), /gateway address/);
});

test("recipes resolve to existing connection fields and round trip without a preset flag", () => {
  const saved = { ...gateway, realtime: true, temporal_context: true, policy: "strict", api_key: "test" };
  const modules = CONNECTION_PRESETS.map(({ profile }) =>
    connectionFields(profile !== null, LOCAL_GATEWAY, profile ?? "auto", saved));
  assert.deepEqual(modules, [
    { gateway_url: "", gateway_profile: "auto", realtime: false, temporal_context: false },
    { gateway_url: LOCAL_GATEWAY, gateway_profile: "step", realtime: false, temporal_context: false },
    { gateway_url: LOCAL_GATEWAY, gateway_profile: "qwen4", realtime: false, temporal_context: false },
    { gateway_url: LOCAL_GATEWAY, gateway_profile: "continuous", realtime: true, temporal_context: false },
  ]);
  for (const fields of modules) {
    assert.deepEqual(connectionFields(!!fields.gateway_url, fields.gateway_url, fields.gateway_profile, fields), fields);
  }
  assert.deepEqual(modules.map(voiceInput), ["transcribe", "probe", "probe", "off"]);
  assert.equal(voiceInput({ ...modules[1], stt_base_url: "http://localhost:8178" }), "transcribe");
});

test("continuous video stays on independently of the saved previous-frame option", () => {
  const live = changeProfile(connectionDraft({ ...saved, temporal_context: true }), "continuous");
  assert.equal(live.previousFrame, false);
  for (const previousFrame of [true, false]) {
    const patch = settingsPatch({ ...live, previousFrame, voice: "native" }, saved);
    assert.equal(patch.temporal_context, previousFrame);
    assert.equal(patch.realtime, true);
    const reloaded = { ...saved, ...patch };
    const draft = connectionDraft(reloaded);
    assert.equal(draft.previousFrame, previousFrame);
    assert.equal(settingsPatch(draft, reloaded).temporal_context, previousFrame);
    assert.equal(settingsPatch(changeProfile(draft, "step"), reloaded).temporal_context, false);
    assert.equal(voiceInput(reloaded), "native");
  }
});

test("HTTP transcription and failed streaming probes never select raw PCM", () => {
  for (const backend of [undefined, "remote:stt", "faster-whisper:small", "unknown"]) {
    assert.equal(resolveRecordedInput(gateway, backend), "transcribe");
  }
  assert.equal(resolveRecordedInput({ ...gateway, stt_base_url: "http://localhost:8178" }, "off"), "transcribe");
  // No URL means no authorized destination for the key. Never reuse a hidden direct endpoint.
  assert.equal(resolveRecordedInput({ ...gateway, has_stt_api_key: true }, "off"), "unavailable");
});

test("a failed or off STT probe never falls back to raw PCM", () => {
  for (const gateway_profile of ["auto", "step", "balanced", "realtime", "local-realtime"]) {
    assert.equal(resolveRecordedInput({ ...gateway, gateway_profile }, "off"), "unavailable");
  }
  assert.equal(resolveRecordedInput(null, "off"), "unavailable");
});

test("the ASR probe chooses at most one pipeline, including a late ready event", () => {
  let socket;
  const original = { window: globalThis.window, WebSocket: globalThis.WebSocket };
  globalThis.window = globalThis;
  globalThis.WebSocket = class {
    constructor(url) { this.url = String(url); socket = this; }
    close() {}
  };
  try {
    const client = new DaemonClient("http://localhost", "ws://localhost/ws", {});
    const choices = [];
    const start = () => client.openStreamingAudio({
      onReady: () => choices.push("stream"),
      onUnavailable: (_, backend) => choices.push(resolveRecordedInput(gateway, backend)),
    });
    const send = (type, backend) => socket.onmessage({ data: JSON.stringify({ type, backend }) });
    start();
    send("unavailable", "off");
    send("ready");
    start();
    send("error", "off");
    start();
    send("ready");
    send("unavailable", "off");
    assert.deepEqual(choices, ["unavailable", "transcribe", "stream"]);
    const handle = client.openStreamingAudio({
      onFinal: text => choices.push(text), onClose: () => choices.push("closed"),
    }, 42);
    assert.equal(new URL(socket.url).searchParams.get("revision"), "42");
    send("ready");
    send("error");
    send("final");
    socket.onclose();
    handle.close();
    assert.deepEqual(choices, ["unavailable", "transcribe", "stream", "closed"]);
    const failures = [];
    client.openStreamingAudio({ onClose: code => failures.push(code), onFinal: () => assert.fail("stale final") });
    send("ready");
    socket.onmessage({ data: JSON.stringify({ type: "error", code: "ambiguous_form" }) });
    send("final");
    socket.onclose();
    assert.deepEqual(failures, ["ambiguous_form"]);
    const incompatible = client.openStreamingAudio({
      onReady: () => assert.fail("Started a microphone on the wrong sample rate"),
      onUnavailable: reason => choices.push(reason),
    });
    socket.onmessage({ data: JSON.stringify({ type: "ready", sample_rate: 24000 }) });
    send("ready");
    incompatible.close();
    assert.equal(choices.at(-1), "incompatible_sample_rate");
  } finally {
    Object.assign(globalThis, original);
  }
});

test("continuous speech round trips without sending inactive secrets or switching to file recognition", () => {
  const base = changeProfile(connectionDraft(saved), "continuous");
  assert.equal(base.live.url, LOCAL_CONTINUOUS);
  assert.equal(base.voice, "off");
  for (const voice of ["off", "stream", "gateway", "native"]) {
    const draft = { ...base, voice, sttUrl: LOCAL_ASR, sttKey: "speech-only", apiKey: "direct-only" };
    const patch = settingsPatch(draft, saved);
    assert.equal(patch.voice_input, voice);
    assert.equal(patch.gateway_profile, "continuous");
    assert.equal(patch.stt_api_key, voice === "stream" ? "speech-only" : undefined);
    assert.equal(patch.api_key, undefined);
    assert.equal(patch.stt_model, undefined);
    const reloaded = { ...saved, ...patch };
    const next = connectionDraft(reloaded);
    assert.equal(draftVoice(next, reloaded), voice);
    assert.equal(next.live.url, LOCAL_CONTINUOUS);
    assert.equal(next.sttKey, "");
    assert.equal(voiceInput(reloaded), ["stream", "gateway"].includes(voice) ? "probe" : voice);
    if (["stream", "gateway"].includes(voice)) {
      for (const backend of ["off", "whisper", undefined]) {
        assert.equal(resolveRecordedInput(reloaded, backend), "unavailable");
      }
    }
  }
  for (const profile of [null, "step"]) {
    const draft = { ...changeProfile(base, profile), voice: "stream", sttUrl: LOCAL_ASR };
    const patch = settingsPatch(draft, saved);
    assert.equal(voiceInput({ ...saved, ...patch }), "probe");
    assert.equal(resolveRecordedInput({ ...saved, ...patch }, "off"), "unavailable");
    assert.throws(() => settingsPatch({ ...draft, voice: "native" }, saved));
  }
});

test("a new control socket cannot reuse the previous route or send input before its snapshot", () => {
  const original = { window: globalThis.window, WebSocket: globalThis.WebSocket };
  const changes = [], sockets = [], sent = [];
  globalThis.window = globalThis;
  globalThis.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    bufferedAmount = 0;
    constructor() { sockets.push(this); }
    send(data) { sent.push(typeof data === "string" ? JSON.parse(data) : "pcm"); }
    close() { this.readyState = 3; }
  };
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {
    onConnectionChange: state => changes.push(state),
    onSnapshot: (_, settings) => changes.push(settings.connection_revision),
    onConfirmRequest() {}, onOverlay() {},
  });
  const snapshot = n => ({ data: JSON.stringify({
    type: "snapshot", data: { settings: { connection_revision: n }, status: { state: "idle" } },
  }) });
  try {
    for (const revision of [4, 7]) {
      client.connect();
      const socket = sockets.at(-1);
      socket.onopen();
      if (revision === 7) sockets[0].onmessage(snapshot(4));
      socket.onmessage({ data: JSON.stringify({ type: "snapshot", data: { status: {} } }) });
      assert.equal(client.startTask("blocked"), false);
      assert.equal(client.sendGuidance("blocked"), false);
      assert.equal(client.setRecording(true), false);
      assert.equal(client.sendAudioChunk(new ArrayBuffer(16)), false);
      client.resume();
      client.stop("user");
      assert.deepEqual(sent.map(x => x.type), ["frames", "stop"]);
      assert.deepEqual(changes, []);
      socket.onmessage(snapshot(revision));
      assert.deepEqual(changes, [revision, true]);
      assert.equal(client.startTask("new"), true);
      assert.equal(sent.at(-1).revision, revision);
      assert.equal(client.sendAudioChunk(new ArrayBuffer(16)), true);
      client.disconnect();
      changes.length = sent.length = 0;
    }
  } finally {
    client.disconnect();
    Object.assign(globalThis, original);
  }
});

test("flush waits for a final, close suppresses stale transcripts, and backpressure retires input", async () => {
  let socket;
  const original = { window: globalThis.window, WebSocket: globalThis.WebSocket };
  globalThis.window = globalThis;
  globalThis.WebSocket = class {
    static OPEN = 1;
    readyState = 1;
    bufferedAmount = 0;
    constructor() { socket = this; }
    send(data) { this.data = data; }
    close() { this.readyState = 3; }
  };
  try {
    const client = new DaemonClient("http://localhost", "ws://localhost/ws", {});
    const finals = [];
    const send = (type, text) => socket.onmessage({ data: JSON.stringify({ type, text }) });
    const stream = client.openStreamingAudio({ onFinal: text => finals.push(text) });
    send("ready");
    const flushed = stream.flush();
    assert.equal(JSON.parse(socket.data).type, "flush");
    send("final", "one");
    send("flushed");
    assert.ok(await flushed);
    stream.close();
    send("final", "late");
    assert.deepEqual(finals, ["one"]);
    for (const fault of ["send", "error", "close", "cancel"]) {
      const seenVad = [];
      const seenPartial = [];
      const seenFinal = [];
      const pending = client.openStreamingAudio({
        onVad: speaking => seenVad.push(speaking),
        onPartial: text => seenPartial.push(text),
        onFinal: text => seenFinal.push(text),
      });
      send("ready");
      if (fault === "send") socket.send = () => { throw new Error("closed before send"); };
      const completion = pending.flush();
      send(["flushed"]); // An array cannot acknowledge a pending transcript.
      socket.onmessage({ data: JSON.stringify(["flushed"]) });
      socket.onmessage({ data: JSON.stringify({ type: "vad", speaking: "yes" }) });
      socket.onmessage({ data: JSON.stringify({ type: "partial", text: { bad: true } }) });
      socket.onmessage({ data: JSON.stringify({ type: "final", text: { bad: "report" } }) });
      assert.deepEqual(seenVad, []);
      assert.deepEqual(seenPartial, []);
      assert.deepEqual(seenFinal, [""]);
      if (fault === "error") socket.onmessage({ data: JSON.stringify({ type: "error", code: "recognizer" }) });
      if (fault === "close") socket.onclose();
      if (fault === "cancel") pending.close();
      assert.equal(await completion, false, fault);
      pending.close();
      send("final", "stale");
      send("flushed");
      assert.deepEqual(seenFinal, [""]);
    }
    const capture = new SpeechCapture();
    capture.begin({ state: "running", session_id: "a" }, "vad");
    capture.end();
    assert.equal(capture.origin, null);
    assert.deepEqual(capture.pendingOrigin, { state: "running", session_id: "a" });
    assert.equal(speechDisposition(capture.pendingOrigin, { state: "running", session_id: "b" }), "discard");
    // A newer local onset overlapping an old ended endpoint matches finish() and cannot bind to either task.
    capture.begin({ state: "running", session_id: "b" }, "local");
    assert.equal(capture.pendingOrigin, null);
    assert.equal(capture.finish(), null);
    assert.deepEqual(capture.pendingOrigin, { state: "running", session_id: "b" });
    capture.clear();
    assert.equal(capture.pendingOrigin, null);
    assert.deepEqual(finals, ["one"]);
    const overrun = client.openStreamingAudio({ onClose: () => finals.push("closed") });
    send("ready");
    socket.bufferedAmount = 512 * 1024;
    overrun.sendPcm(new ArrayBuffer(20));
    assert.deepEqual(finals, ["one", "closed"]);
    assert.equal(overrun.isOpen(), false);
    client.ws = new WebSocket();
    client.ready = true;
    assert.ok(client.sendAudioChunk(new ArrayBuffer(1280)));
    socket.bufferedAmount = 32000;
    assert.equal(client.sendAudioChunk(new ArrayBuffer(1280)), false);
  } finally {
    Object.assign(globalThis, original);
  }
});

test("native audio starts before pre-roll, ends on media time and never exports a second command", async () => {
  const navigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const audio = globalThis.AudioContext;
  let processor, ended, rate = 48000;
  const track = { stop() {}, addEventListener(name, fn) { if (name === "ended") ended = fn; } };
  const node = () => ({ gain: {}, connect() {}, disconnect() {} });
  Object.defineProperty(globalThis, "navigator", { configurable: true,
    value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track] }) } } });
  globalThis.AudioContext = class {
    sampleRate = rate;
    createMediaStreamSource = node;
    createGain = node;
    createScriptProcessor() { return processor = node(); }
    async close() {}
  };
  try {
    const events = [];
    const pipeline = new VoiceAudioPipeline({
      onSpeechStart: () => events.push("begin"), onPcmChunk: () => events.push("pcm"),
      onSpeechEnd: () => events.push("end"), onUtterance: () => events.push("wav"),
      onError: () => events.push("error"),
    });
    const feed = (value, n) => {
      for (let i = 0; i < n; i++) {
        processor.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(2048).fill(value) } });
      }
    };
    const play = samples => processor.onaudioprocess({ inputBuffer: { getChannelData: () => samples } });
    const harmonic = (level, hz) => Float32Array.from({ length: 2048 }, (_, i) => {
      const angle = i * 2 * Math.PI * hz / rate;
      return level * (Math.cos(angle) + Math.cos(2 * angle) + Math.cos(3 * angle)) / Math.sqrt(1.5);
    });
    await pipeline.start({ continuous: true });
    feed(0, 4);
    feed(0.5, 2);
    assert.deepEqual(events, []);
    feed(0.5, 1);
    assert.deepEqual(events, ["begin", ...Array(7).fill("pcm")]);
    feed(0, 13);
    assert.equal(events.at(-1), "end");
    assert.equal(events.filter(e => e === "end").length, 1);
    assert(!events.includes("wav"));
    ended();
    assert.equal(events.at(-1), "error");
    assert(!pipeline.active);
    feed(0.5, 4);
    assert.equal(events.at(-1), "error");
    events.length = 0;
    await pipeline.start({ continuous: true });
    feed(0.5, 360);
    assert(!events.includes("end"));
    assert.equal(events.at(-1), "error");
    assert(!pipeline.active);
    events.length = 0;
    await pipeline.start({ streamOnly: true });
    feed(0.5, 4);
    feed(0, 13);
    assert.equal(events.filter(e => e === "pcm").length, 17);
    assert.equal(events.filter(e => e === "begin").length, 1);
    assert(!events.includes("end") && !events.includes("wav"));
    feed(0.5, 3);
    feed(0, 10);
    pipeline.rearmStreamOnset();
    feed(0.5, 2);
    assert.equal(events.filter(e => e === "begin").length, 2);
    pipeline.rearmStreamOnset(); // A delayed final cannot clear a fresh partial onset.
    feed(0.5, 1);
    assert.equal(events.filter(e => e === "begin").length, 3);
    assert.equal(events.filter(e => e === "pcm").length, 33);
    assert(!events.includes("end") && !events.includes("wav"));
    pipeline.stop();
    for (const streamOnly of [true, false]) {
      let session = null;
      const cancelled = [], uploads = [];
      const active = new VoiceAudioPipeline({
        interruption: { session: () => session, cancel: () => cancelled.push(session) },
        onSpeechStart: () => uploads.push("begin"),
        onUtterance: () => uploads.push("wav"),
      });
      await active.start({ streamOnly, continuous: !streamOnly });
      const quietSpeech = () => {
        play(harmonic(.005, 160)); play(harmonic(.011, 240)); play(harmonic(.008, 200));
      };
      feed(0, 14);
      quietSpeech(); // Idle speech does not create a command or a recording.
      session = "a";
      play(harmonic(.005, 160)); play(harmonic(.011, 240));
      session = "b";
      play(harmonic(.008, 200));
      feed(0, 14);
      feed(.005, 1); feed(.011, 1); feed(.008, 1); // A changing DC offset is not speech.
      feed(0, 14);
      feed(.012, 12); // A steady level is insufficient.
      quietSpeech(); // No significant difference from the recent room level.
      feed(0, 14);
      assert.deepEqual(cancelled, []);
      quietSpeech();
      quietSpeech();
      feed(0, 17);
      quietSpeech();
      assert.deepEqual(cancelled, ["b"]);
      session = "c";
      quietSpeech();
      feed(0, 24);
      assert.deepEqual(cancelled, ["b", "c"]);
      assert.deepEqual(uploads, []);
      assert.equal(active.stopAndExportWav().wav, null);
    }
    for (rate of [16000, 24000, 44100, 48000, 96000]) {
      const cancelled = [], uploads = [];
      const quiet = new VoiceAudioPipeline({
        interruption: { session: () => "current", cancel: () => cancelled.push(rate) },
        onSpeechStart: () => uploads.push("begin"), onUtterance: () => uploads.push("wav"),
      });
      await quiet.start({continuous: true});
      feed(0, 32);
      // A single tone, including incomplete edge blocks, has no speech envelope.
      const tone = Float32Array.from({length: 2048}, (_, i) => .008 * Math.sin(i * 2 * Math.PI * 440 / rate));
      play(tone.map((v, i) => i < 1500 ? 0 : v));
      for (let i = 0; i < 9; i++) play(tone);
      feed(0, 32);
      assert.deepEqual(cancelled, []);
      const slices = Math.ceil(2048 / (rate * .06));
      for (let frame = 0; frame < 8; frame++) {
        const block = new Float32Array(2048);
        for (let s = 0; s < slices; s++) {
          const n = (frame * slices + s) % 3;
          const from = Math.floor(s * block.length / slices);
          const end = Math.floor((s + 1) * block.length / slices);
          block.set(harmonic([.002, .003, .0018][n], [160, 240, 200][n]).subarray(0, end - from), from);
        }
        play(block);
      }
      assert.deepEqual(cancelled, [rate]);
      assert.deepEqual(uploads, []);
      assert.equal(quiet.stopAndExportWav().wav, null);
    }
    rate = 48000;
    // File transcription can retain both halves of a longer command.
    // Resumed audio requires review before a sustained new onset fires.
    for (const silence of [12, 13, 20, 21, 22]) {
      const sent = [], transitions = [];
      const recorded = new VoiceAudioPipeline({
        onSpeechStart: () => transitions.push("begin"),
        onSpeechResume: () => transitions.push("review"),
        onUtterance: wav => sent.push(wav),
      });
      await recorded.start({ continuous: true, utteranceSilenceMs: FILE_TRANSCRIPTION_SILENCE_MS });
      feed(0.5, 7);
      feed(0, silence);
      assert.equal(sent.length, Number(silence === 22));
      feed(0.5, 2);
      const paused = silence >= 13 && silence < 22;
      assert.deepEqual(transitions, paused ? ["begin", "review"] : ["begin"]);
      feed(0.5, 5);
      assert.equal(transitions.filter(x => x === "begin").length, silence < 13 ? 1 : 2);
      feed(0, 22);
      assert.equal(sent.length, silence < 22 ? 1 : 2);
      if (silence < 22) {
        const actual = new Int16Array(await sent[0].arrayBuffer(), 44);
        assert.equal(actual.length, Math.ceil((7 + silence + 7 + 22) * 2048 / 3));
        assert.equal(actual[1000], 16384);
        assert.equal(actual[6000], 0);
        assert.equal(actual[Math.ceil((8 + silence) * 2048 / 3)], 16384);
      }
      assert.equal(recorded.stopAndExportWav().wav, null);
    }
    const resample = async (samples, blockSize) => {
      const buffers = [];
      const stream = new VoiceAudioPipeline({ onPcmChunk: b => buffers.push(Buffer.from(b)) });
      await stream.start({ streamOnly: true });
      for (let i = 0; i < samples.length; i += blockSize) {
        const data = samples.subarray(i, i + blockSize);
        processor.onaudioprocess({ inputBuffer: { getChannelData: () => data } });
      }
      stream.stop();
      return Buffer.concat(buffers);
    };
    for (rate of [44100, 48000]) {
      const samples = new Float32Array(2048 * 75).map((_, i) => Math.sin(i * 0.125));
      const actual = await resample(samples, 2048);
      assert.equal(actual.length / 2, Math.floor((samples.length - 1) * 16000 / rate) + 1);
      assert.deepEqual(actual, await resample(samples, samples.length));
    }
    // A PCM16 source decoded into WebAudio must survive conversion on its sample grid.
    for (rate of [16000, 48000]) {
      const ratio = rate / 16000;
      const samples = new Float32Array(65536 * ratio).map((_, i) => {
        const value = Math.floor(i / ratio) - 32768;
        return value / (value < 0 ? 32768 : 32767);
      });
      const actual = await resample(samples, 2048);
      assert.equal(actual.length, 65536 * 2);
      for (let i = 0; i < 65536; i++) assert.equal(actual.readInt16LE(i * 2), i - 32768);
    }
  } finally {
    if (navigator) Object.defineProperty(globalThis, "navigator", navigator);
    else delete globalThis.navigator;
    globalThis.AudioContext = audio;
  }
});


test("an old settings form never re-enables recording when saving unrelated edits", () => {
  for (const record of [false, true]) {
    const saved = { ...gateway, record_trajectory: record, voice_input: "off", max_steps: 12 };
    const draft = connectionDraft(saved);
    assert.ok(!("record_trajectory" in settingsPatch({ ...draft, tts: true }, saved)));
    assert.equal(settingsPatch({ ...draft, record: !record }, saved).record_trajectory, !record);
  }
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {});
  assert.equal(client.setRecording(true), false);
});

test("model list checks reflect the current protocol and never claim an inference", () => {
  const catalog = {
    models: ["first", "second", "third", "unknown"], latency_ms: 4,
    advertised: { first: { vision: false }, second: { vision: true, tools: false, response_format: false },
      third: { generation: false } },
  };
  const check = (model, output = "tools", provider = "openai") => catalogNotice({ model, output, provider }, catalog);
  assert.match(check("first").text, /image input/);
  assert.equal(check("second").ok, false);
  assert.match(check("second", "norm1000", "deepseek").text, /structured output/);
  assert.match(check("second", "pixel").text, /hasn't been tried yet/);
  assert.match(check("models/third", "tools", "gemini").text, /generateContent/);
  assert.match(check("unknown", "tools", "anthropic").text, /doesn't say whether it accepts images/);
  assert.equal(check("other").ok, false);
});

test("failed, redirected or malformed clip responses cannot become speech commands", async t => {
  const client = new DaemonClient("http://localhost", "ws://localhost/ws", {});
  const audio = new Blob(["fake"], { type: "audio/wav" });
  const result = { ok: true, text: "open a page", status: 200 };
  let response;
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    assert.equal(options.redirect, "error");
    assert.equal(options.body, audio);
    return response;
  });
  for (const [status, body] of [
    [307, result], [503, result], [200, null], [200, { ...result, status: 503 }],
    [200, { ...result, ok: 1 }], [200, { ...result, error: "invalid" }], [200, { ...result, text: ["action"] }],
  ]) {
    response = Response.json(body, { status });
    const reply = await client.transcribeAudio(audio);
    assert.equal(reply.ok, false);
    assert.equal(reply.text, "");
  }
  response = Response.json(result);
  assert.equal((await client.transcribeAudio(audio)).text, result.text);
});

test("only the official DeepSeek address is known to lack transcription", () => {
  assert.ok(cannotTranscribe({ provider: "deepseek", baseUrl: "https://api.deepseek.com/v1/" }));
  assert.ok(!cannotTranscribe({ provider: "deepseek", baseUrl: "http://127.0.0.1:8000/v1" }));
  assert.ok(!cannotTranscribe({ provider: "openai", baseUrl: "https://api.openai.com/v1" }));
  assert.ok(!cannotTranscribe({}));
});

test("shared voice route reports unavailable when direct base_url is blank", () => {
  const base = { gateway_profile: "auto", gateway_url: "", stt_base_url: "", has_stt_api_key: false, provider: "openai" };
  assert.equal(voiceRoute({ ...base, voice_input: "shared", base_url: "" }), "unavailable");
  assert.equal(voiceRoute({ ...base, voice_input: "shared", base_url: "   " }), "unavailable");
  assert.equal(voiceRoute({ ...base, voice_input: "auto", base_url: "" }), "unavailable");
  assert.equal(voiceRoute({ ...base, voice_input: "auto", base_url: "", effective_base_url: "https://api.openai.com/v1" }), "shared");
  assert.equal(voiceRoute({ ...base, voice_input: "auto" }), "shared");
});

test("simplified 3-mode helpers derive state without persisting preset names", () => {
  assert.equal(isLoopbackUrl("http://127.0.0.1:11434/v1"), true);
  assert.equal(isLoopbackUrl("ws://localhost:8780/gateway/v1/ws"), true);
  assert.equal(isLoopbackUrl("http://[::1]:8000/v1"), true);
  assert.equal(isLoopbackUrl("https://api.deepseek.com/v1"), false);

  const fresh = {
    provider: "openai", effective_base_url: "https://api.openai.com/v1", effective_model: "gpt-6-luna",
    base_url: "", gateway_url: "", gateway_profile: "auto", policy: "balanced", voice_input: "auto",
    has_api_key: false, stt_base_url: "",
  };
  const welcome = initialWelcomeDraft(fresh);
  assert.equal(uiModeOf(welcome), "cloud_a");
  assert.equal(welcome.provider, "deepseek");
  assert.equal(welcome.output, "compact");
  assert.equal(welcome.voice, "stream");
  assert.equal(welcome.sttUrl, LOCAL_ASR);
  assert.equal(welcome.clearSttKey, true);

  // Switching to local_a defaults to Ollama + local SenseVoice ASR.
  const localA = applyUiMode(welcome, "local_a", fresh);
  assert.equal(uiModeOf(localA), "local_a");
  assert.equal(localAKindOf(localA), "ollama");
  assert.equal(localA.baseUrl, "http://127.0.0.1:11434/v1");
  assert.equal(localA.voice, "stream");
  assert.equal(localA.sttUrl, LOCAL_ASR);

  // Explicit keyboard-only choice stays preserved when switching between A modes.
  const keyboardCloud = applyUiMode({ ...localA, voice: "off" }, "cloud_a", fresh);
  assert.equal(uiModeOf(keyboardCloud), "cloud_a");
  assert.equal(keyboardCloud.voice, "off");

  // Explicit custom Whisper URL stays preserved on A mode switches.
  const whisperLocal = applyUiMode(
    { ...keyboardCloud, voice: "whisper", sttUrl: "http://127.0.0.1:8178/v1" },
    "local_a", fresh,
  );
  assert.equal(whisperLocal.voice, "whisper");
  assert.equal(whisperLocal.sttUrl, "http://127.0.0.1:8178/v1");

  // Switching to local_b fills continuous gateway URL + native voice.
  const localB = applyUiMode(localA, "local_b", fresh);
  assert.equal(uiModeOf(localB), "local_b");
  assert.equal(localB.profile, "continuous");
  assert.equal(localB.live.url, LOCAL_CONTINUOUS);
  assert.equal(localB.voice, "native");

  // Returning to cloud_a restores remembered cloud draft and switches voice back to local ASR.
  const backCloud = applyUiMode(localB, "cloud_a", fresh, { cloud_a: welcome });
  assert.equal(uiModeOf(backCloud), "cloud_a");
  assert.equal(backCloud.provider, "deepseek");
  assert.equal(backCloud.output, "compact");
  assert.equal(backCloud.voice, "stream");
  assert.equal(backCloud.sttUrl, LOCAL_ASR);

  // Saved patch never emits UI mode / preset fields.
  const patch = settingsPatch(backCloud, fresh);
  assert.equal("ui_mode" in patch || "mode" in patch || "preset" in patch, false);
  const bPatch = settingsPatch(localB, fresh);
  assert.equal(bPatch.gateway_profile, "continuous");
  assert.equal(bPatch.gateway_url, LOCAL_CONTINUOUS);
  assert.equal(bPatch.voice_input, "native");
  assert.equal("ui_mode" in bPatch || "preset" in bPatch, false);

  // hasAdvancedConfig flags power-user features cleanly.
  assert.equal(hasAdvancedConfig(welcome, fresh), false);
  assert.equal(hasAdvancedConfig(localA, fresh), false);
  assert.equal(hasAdvancedConfig(localB, fresh), false);
  assert.equal(hasAdvancedConfig({ ...welcome, provider: "codex" }, fresh), true);
  assert.equal(hasAdvancedConfig({ ...welcome, record: true }, fresh), true);
  assert.equal(hasAdvancedConfig({ ...welcome, policy: "off" }, fresh), true);
  assert.equal(hasAdvancedConfig({ ...welcome, policy: "permissive" }, fresh), true);
  // Neither of these needs a field from Advanced, so an everyday setup stays short.
  assert.equal(hasAdvancedConfig({ ...welcome, visionOnly: true }, fresh), false);
  assert.equal(hasAdvancedConfig({ ...welcome, voice: "shared" }, fresh), false);
  assert.equal(hasAdvancedConfig({ ...localA, profile: "step" }, fresh), true);
  assert.equal(hasAdvancedConfig({ ...localA, baseUrl: "http://127.0.0.1:8000/v1" }, fresh), true);
  assert.equal(hasAdvancedConfig({ ...localB, voice: "stream", sttUrl: LOCAL_ASR }, fresh), true);
});

test("saving checks the model connection only when the draft changes it", () => {
  const saved = {
    provider: "deepseek", model: "deepseek-flash", base_url: "https://api.deepseek.com/v1",
    effective_base_url: "https://api.deepseek.com/v1", has_api_key: true, gateway_url: "", gateway_profile: "auto",
    policy: "balanced", voice_input: "off", openai_tool_calling: false, openai_json_format: "compact", max_steps: 40,
  };
  const draft = connectionDraft(saved);
  assert.equal(connectionChanged(draft, saved), false);
  // Voice, permissions and limits never reach the model service, so they must not cost a request.
  for (const fields of [{ voice: "stream", sttUrl: LOCAL_ASR }, { policy: "guide" }, { maxSteps: "9" }, { visionOnly: true },
    { apiKey: "  " }, { baseUrl: "https://api.deepseek.com/v1/" }]) {
    assert.equal(connectionChanged({ ...draft, ...fields }, saved), false, JSON.stringify(fields));
  }
  for (const fields of [{ apiKey: "new" }, { model: "other" }, { output: "tools" }, { baseUrl: "https://example.com/v1" },
    { provider: "openai" }, { profile: "continuous" }]) {
    assert.equal(connectionChanged({ ...draft, ...fields }, saved), true, JSON.stringify(fields));
  }
  // Leaving a gateway starts sending screenshots to the direct service.
  const gatewaySaved = { ...saved, gateway_url: LOCAL_GATEWAY, gateway_profile: "step" };
  assert.equal(connectionChanged({ ...connectionDraft(gatewaySaved), profile: null, provider: "deepseek" }, gatewaySaved), true);
  assert.equal(checkable(draft), true);
  for (const fields of [{ provider: "codex" }, { provider: "mock" }, { provider: "" }, { profile: "step" }]) {
    assert.equal(checkable({ ...draft, ...fields }), false, JSON.stringify(fields));
  }
});

test("stale unrecognized local noise does not block a fresh session or revised question", () => {
  const capture = new SpeechCapture();
  const oldIdle = { state: "idle", session_id: "old" };
  const newIdle = { state: "idle", session_id: "new" };
  assert.equal(capture.begin(oldIdle, "local"), false);
  // A delayed VAD echo cannot overwrite the pending origin.
  assert.equal(capture.begin(newIdle, "vad"), false);
  assert.deepEqual(capture.origin, oldIdle);
  // A fresh local onset on a new idle session replaces the stale noise origin.
  assert.equal(capture.begin(newIdle, "local"), false);
  assert.deepEqual(capture.origin, newIdle);
  assert.equal(speechDisposition(capture.finish(), newIdle), "send");

  // Same for an unanswered question whose revision advanced.
  const q1 = { state: "waiting_user", session_id: "q", revision: 1 };
  const q2 = { state: "waiting_user", session_id: "q", revision: 2 };
  assert.equal(capture.begin(q1, "local"), false);
  assert.equal(capture.begin(q2, "local"), false);
  assert.deepEqual(capture.origin, q2);
  assert.equal(speechDisposition(capture.finish(), q2), "send");

  // Active-task interruptions still require a draft when spoken during execution.
  const running = { state: "running", session_id: "run" };
  assert.equal(capture.begin(running, "local"), true);
  assert.equal(speechDisposition(capture.finish(), { ...running, state: "idle" }), "draft");
});

test("quiet interruption is suppressed during narration echo and resumes afterward, while loud speech still interrupts", async () => {
  const origNav = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const origAudio = globalThis.AudioContext;
  const origWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const origUtter = globalThis.SpeechSynthesisUtterance;
  const origPerf = globalThis.performance;
  let nowMs = 1000;
  let lastUtter = null;
  let processor = null;
  const synth = {
    speaking: false,
    pending: false,
    cancel() { this.speaking = false; this.pending = false; },
    speak(u) { lastUtter = u; this.speaking = true; },
  };
  const rate = 48000;
  const track = { stop() {}, addEventListener() {} };
  const node = () => ({ gain: {}, connect() {}, disconnect() {} });
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [track] }) } },
  });
  globalThis.AudioContext = class {
    sampleRate = rate;
    createMediaStreamSource = node;
    createGain = node;
    createScriptProcessor() { return processor = node(); }
    async close() {}
  };
  globalThis.SpeechSynthesisUtterance = class {
    constructor(text) { this.text = text; }
  };
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      speechSynthesis: synth,
    },
  });
  Object.defineProperty(globalThis, "performance", {
    configurable: true,
    value: { now: () => nowMs },
  });
  const play = samples => processor.onaudioprocess({ inputBuffer: { getChannelData: () => samples } });
  const feed = (value, n) => {
    for (let i = 0; i < n; i++) play(new Float32Array(2048).fill(value));
  };
  const harmonic = (level, hz) => Float32Array.from({ length: 2048 }, (_, i) => {
    const angle = i * 2 * Math.PI * hz / rate;
    return level * (Math.cos(angle) + Math.cos(2 * angle) + Math.cos(3 * angle)) / Math.sqrt(1.5);
  });
  const quietSpeech = () => {
    play(harmonic(0.005, 160));
    play(harmonic(0.011, 240));
    play(harmonic(0.008, 200));
  };
  try {
    const cancelled = [];
    const onsets = [];
    let activeSession = "sess";
    const pipeline = new VoiceAudioPipeline({
      interruption: { session: () => activeSession, cancel: () => cancelled.push(activeSession) },
      onSpeechStart: () => onsets.push("onset"),
    });
    await pipeline.start({ streamOnly: true });
    feed(0, 14);
    speakNarration("Playing reply", true);
    assert.equal(isNarrationPlaying(), true);
    // Quiet speaker echo during narration must not trigger quietInterrupt.
    quietSpeech();
    quietSpeech();
    assert.deepEqual(cancelled, []);
    // Loud speech (>= onsetThresh) still triggers onSpeechStart immediately.
    feed(0.5, 3);
    assert.deepEqual(onsets, ["onset"]);
    pipeline.rearmStreamOnset();
    // After narration finishes, echo tail (350 ms) still suppresses quietInterrupt.
    synth.speaking = false;
    lastUtter.onend();
    feed(0, 14);
    nowMs += 200;
    assert.equal(isNarrationPlaying(), true);
    quietSpeech();
    assert.deepEqual(cancelled, []);
    // Once the echo tail expires, quietInterrupt resumes normally.
    nowMs += 200;
    assert.equal(isNarrationPlaying(), false);
    feed(0, 14);
    quietSpeech();
    quietSpeech();
    assert.deepEqual(cancelled, ["sess"]);
    // Fallback recovery: if onend never fires and speechSynthesis reports idle after >1000 ms, resume quietInterrupt.
    activeSession = "sess-2";
    speakNarration("Stuck reply", true);
    synth.speaking = false;
    synth.pending = false;
    nowMs += 500;
    assert.equal(isNarrationPlaying(), true);
    nowMs += 600;
    assert.equal(isNarrationPlaying(), false);
    feed(0, 14);
    quietSpeech();
    quietSpeech();
    assert.deepEqual(cancelled, ["sess", "sess-2"]);
    pipeline.stop();
  } finally {
    cancelNarration();
    nowMs += 1000;
    isNarrationPlaying();
    if (origNav) Object.defineProperty(globalThis, "navigator", origNav);
    else delete globalThis.navigator;
    globalThis.AudioContext = origAudio;
    if (origWindow) Object.defineProperty(globalThis, "window", origWindow);
    else delete globalThis.window;
    globalThis.SpeechSynthesisUtterance = origUtter;
    Object.defineProperty(globalThis, "performance", { configurable: true, value: origPerf });
  }
});

test("spoken draft auto-send is tiered by execution policy", () => {
  for (const policy of ["guide", "strict", undefined, null, "unknown"]) {
    assert.equal(isStrictVoicePolicy(policy), true, String(policy));
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: true, hasDraft: false, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: false,
    }), true);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "draft", autoSendEnabled: true, hasDraft: false, policy,
      originState: "running", currentState: "idle", daemonReviewRequired: false,
    }), false);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: true, hasDraft: true, hasManualDraft: false, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: false,
    }), false);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: true, hasDraft: false, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: true,
    }), false);
  }
  for (const policy of ["balanced", "permissive", "off"]) {
    assert.equal(isStrictVoicePolicy(policy), false, policy);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "draft", autoSendEnabled: true, hasDraft: true, hasManualDraft: false, policy,
      originState: "running", currentState: "idle", daemonReviewRequired: true,
    }), true);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: true, hasDraft: true, hasManualDraft: true, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: false,
    }), false);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: false, hasDraft: false, hasManualDraft: false, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: false,
    }), false);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "discard", autoSendEnabled: true, hasDraft: false, hasManualDraft: false, policy,
      originState: "idle", currentState: "idle", daemonReviewRequired: false,
    }), false);
    for (const activeState of ["running", "waiting_confirmation", "paused"]) {
      assert.equal(shouldAutoSendSpokenDraft({
        disposition: "draft", autoSendEnabled: true, hasDraft: false, hasManualDraft: false, policy,
        originState: "running", currentState: activeState, daemonReviewRequired: false,
      }), false);
    }
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "draft", autoSendEnabled: true, hasDraft: false, hasManualDraft: false, policy,
      originState: "waiting_user", currentState: "waiting_user", daemonReviewRequired: false,
    }), false);
    assert.equal(shouldAutoSendSpokenDraft({
      disposition: "send", autoSendEnabled: true, hasDraft: false, hasManualDraft: false, policy,
      originState: "waiting_user", currentState: "waiting_user", daemonReviewRequired: false,
    }), true);
  }
});
