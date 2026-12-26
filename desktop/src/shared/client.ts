import { t } from "./i18n.ts";
import type {
  AutoOverlayEvent,
  ClientSettings,
  ConfirmAlternative,
  ConfirmRequest,
  DaemonStatus,
  FrameMessage,
  GatewayCapabilities,
  GatewayModelIdentity,
  GatewayReadiness,
  OverlayEventMessage,
  ProviderTestResult,
  TimelineItem,
  TranscribeResult,
} from "./types";

export function validVoiceText(value: string): boolean {
  return value.length > 0 && Array.from(value).length <= 256 && value.trim() === value &&
    !/["\p{C}\p{Zl}\p{Zp}]|[^\S ]/u.test(value);
}

const ABSTAIN_EN_BEFORE = /^(?:please +)?(?:(?:only|just) +)?select +/iu;
const ABSTAIN_EN_AFTER = /(?:(?: *[,;.] *| +)without opening(?: it)?)?[.!]?$/iu;
// Escape non-ASCII characters so source stays English (checked by i18n.test.mjs).
const ABSTAIN_ZH_BEFORE = /^(?:\u8bf7|\u5e2e\u6211)?(?:\u53ea(?:\u9700|\u8981)?)?\u9009\u4e2d */u;
const ABSTAIN_ZH_AFTER = /(?:(?: *[,;\uff0c\uff1b\u3002.!\uff01] *| +)?(?:\u4e0d\u8981|\u522b)\u6253\u5f00)?[\u3002\uff01.!]?$/u;
const ABSTAIN_TARGET = /^([\p{L}\p{N}\p{Extended_Pictographic}]+(?:[ _.-][\p{L}\p{N}\p{Extended_Pictographic}]+)*)\.([a-zA-Z][a-zA-Z0-9]{0,9})$/u;
const ABSTAIN_FOLLOWUP = /\b(?:and|or|then|also|except|instead|but|first|next|last|all|each|both|every|before|after|submit|send|delete|without|unless|if|don't|not)\b|\u7136\u540e|\u5e76\u4e14|\u63a5\u7740|\u518d|\u540c\u65f6|\u4ee5\u53ca|\u8fd8\u6709|\u6216|\u5168\u90e8|\u6240\u6709|\u6bcf\u4e2a|\u7b2c[\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341\d]|\u4e0d\u8981|\u522b|\u63d0\u4ea4|\u53d1\u9001|\u5220\u9664/iu;
const ABSTAIN_QUOTE_PAIRS: Record<string, string> = { '"': '"', "\u201c": "\u201d", "\u300c": "\u300d", "\u300e": "\u300f" };
const ABSTAIN_QUOTE_CHARS = /["'\u2018\u2019\u201c\u201d\u300c\u300d\u300e\u300f]/u;

function fullMatch(re: RegExp, text: string): boolean {
  const m = re.exec(text);
  return m !== null && m[0].length === text.length;
}

/** Derive code-point selection ranges locally from an unambiguous spoken whole-file selection. */
export function abstainedFilenameDraft(text: string, notice: TimelineItem | null | undefined) {
  if (!notice?.retrySession || notice.retryRange || notice.kind !== "error" ||
      notice.code !== "step_abstained") return;
  const chars = Array.from(text);
  if (chars.length === 0 || chars.length > 256 || text.trim() !== text ||
      /[\p{C}\p{Zl}\p{Zp}]|[^\S ]/u.test(text)) return;
  let before = "";
  let target = "";
  let after = "";
  let nameStart = 0;
  let nameEnd = 0;
  const firstQuoteIdx = chars.findIndex((ch) => ABSTAIN_QUOTE_CHARS.test(ch));
  if (firstQuoteIdx >= 0) {
    const close = ABSTAIN_QUOTE_PAIRS[chars[firstQuoteIdx]];
    if (!close) return;
    const closeIdx = chars.indexOf(close, firstQuoteIdx + 1);
    if (closeIdx <= firstQuoteIdx + 1) return;
    before = chars.slice(0, firstQuoteIdx).join("");
    target = chars.slice(firstQuoteIdx + 1, closeIdx).join("");
    after = chars.slice(closeIdx + 1).join("");
    if (ABSTAIN_QUOTE_CHARS.test(before) || ABSTAIN_QUOTE_CHARS.test(target) || ABSTAIN_QUOTE_CHARS.test(after)) return;
    nameStart = firstQuoteIdx + 1;
    nameEnd = closeIdx;
  } else {
    const enPrefix = ABSTAIN_EN_BEFORE.exec(text);
    const zhPrefix = enPrefix ? null : ABSTAIN_ZH_BEFORE.exec(text);
    const prefix = enPrefix?.[0] ?? zhPrefix?.[0];
    if (!prefix) return;
    const rest = text.slice(prefix.length);
    const suffixMatch = (enPrefix ? ABSTAIN_EN_AFTER : ABSTAIN_ZH_AFTER).exec(rest);
    if (!suffixMatch) return;
    before = prefix;
    after = suffixMatch[0];
    target = rest.slice(0, rest.length - after.length);
    nameStart = Array.from(before).length;
    nameEnd = nameStart + Array.from(target).length;
  }
  const english = fullMatch(ABSTAIN_EN_BEFORE, before) && fullMatch(ABSTAIN_EN_AFTER, after);
  const chinese = fullMatch(ABSTAIN_ZH_BEFORE, before) && fullMatch(ABSTAIN_ZH_AFTER, after);
  if (!english && !chinese) return;
  const targetChars = Array.from(target);
  if (targetChars.length === 0 || targetChars.length > 120) return;
  const parts = ABSTAIN_TARGET.exec(target);
  if (!parts || ABSTAIN_FOLLOWUP.test(target) || /^www\..+\./iu.test(target) ||
      /\.[a-zA-Z][a-zA-Z0-9]{0,9}[ _-]/u.test(parts[1])) return;
  const lower = text.toLowerCase();
  const targetLower = target.toLowerCase();
  if (lower.indexOf(targetLower) !== lower.lastIndexOf(targetLower)) return;
  const suffix = parts[2];
  return {
    name: target,
    nameRange: [nameStart, nameEnd] as [number, number],
    suffix,
    extensionRange: [nameEnd - suffix.length, nameEnd] as [number, number],
  };
}

export type SpeechOrigin = Pick<DaemonStatus, "state" | "session_id" | "revision"> & { review?: boolean };

export function interruptible(origin: SpeechOrigin): boolean {
  return !!origin.session_id && (origin.state === "running" || origin.state === "waiting_confirmation");
}

/** Pair local speech detection and ordered ASR events without assuming every endpoint has text. */
export class SpeechCapture {
  origin: SpeechOrigin | null = null;
  private ended: SpeechOrigin | null = null;
  private reviewSession: string | null = null;
  sequence = 0;

  begin(current: SpeechOrigin, source: "local" | "vad", review = false): boolean {
    // VAD and final events share an ordered socket. A new VAD start retires
    // the previous endpoint even if the recognizer filtered its audio.
    if (source === "vad") this.ended = null;
    if (this.origin) {
      const stale = speechDisposition(this.origin, current) === "discard";
      // An unrecognized local sound must not block a fresh interruption or a new session/revision.
      // A delayed VAD echo alone cannot interrupt another session or revision.
      if (source !== "local" || (!stale && (!interruptible(current) ||
          (this.origin.session_id === current.session_id && this.origin.revision === current.revision &&
           interruptible(this.origin))))) return false;
    }
    const interrupt = interruptible(current);
    if (interrupt) this.reviewSession = current.session_id;
    this.origin = { state: current.state, session_id: current.session_id };
    if (current.session_id && current.revision !== undefined) this.origin.revision = current.revision;
    // A cancellation can finish before the first transcript arrives. A
    // second phrase is still a correction, even for recorded uploads.
    if (review || (current.state === "idle" && this.reviewSession && this.reviewSession === current.session_id)) {
      this.origin.review = true;
    }
    this.sequence++;
    return interrupt;
  }

  end(): void {
    if (this.origin) this.ended = this.origin;
    this.origin = null;
  }

  /** Origin of the next utterance event to complete, matching finish(). */
  get pendingOrigin(): SpeechOrigin | null {
    if (this.ended) return this.origin ? null : this.ended;
    return this.origin;
  }

  finish(): SpeechOrigin | null {
    if (this.ended) {
      const completed = this.ended;
      this.ended = null;
      // Fresh local speech supersedes a final that was already in flight.
      return this.origin ? null : completed;
    }
    const completed = this.origin;
    this.origin = null;
    return completed;
  }

  requireReview(session: string): void {
    // The local detector and the daemon handoff travel on different channels.
    this.reviewSession = session;
    for (const pending of [this.origin, this.ended]) {
      if (pending?.state === "idle" && pending.session_id === session) pending.review = true;
    }
  }

  releaseReview(): void {
    this.reviewSession = null;
  }

  clear(invalidate = false): void {
    this.origin = this.ended = null;
    this.releaseReview();
    if (invalidate) this.sequence++;
  }
}

/** Only an idle utterance or the answer to a pending question can auto-send. */
export function speechDisposition(origin: SpeechOrigin, current: SpeechOrigin | null, _hasDraft = false): "send" | "draft" | "discard" {
  if (!current || current.session_id !== origin.session_id) return "discard";
  if (origin.revision !== undefined && origin.revision !== current.revision) return "discard";
  if (origin.state === "idle" && current.state !== "idle") return "discard";
  if (origin.state === "waiting_user" && (current.state !== "waiting_user" || !origin.session_id ||
      origin.revision !== current.revision)) return "discard";
  if (origin.review) return "draft";
  return origin.state === "idle" || origin.state === "waiting_user" ? "send" : "draft";
}

// A longer wait may recover an editable draft. It must never extend auto-send.
export const STREAM_AUTO_SEND_MS = 2500;
export const STREAM_FLUSH_MS = 6000;

export interface StreamingAudioHandlers {
  onReady?: (backend: string) => void;
  onVad?: (speaking: boolean) => void;
  onPartial?: (text: string) => void;
  onFinal?: (text: string, latencyMs: number) => void;
  onUnavailable?: (reason: string, backend?: string) => void;
  onClose?: (code?: string) => void;
}

export interface StreamingAudioHandle {
  sendPcm: (pcm16: ArrayBuffer) => void;
  setAgentActive: (active: boolean) => void;
  flush: () => Promise<boolean>;
  reset: () => void;
  close: () => void;
  isOpen: () => boolean;
}

export interface DaemonClientHandlers {
  onConnectionChange: (connected: boolean) => void;
  onSnapshot: (status: DaemonStatus, settings: ClientSettings) => void;
  onSettings: (settings: ClientSettings) => void;
  onStatusPatch: (patch: Partial<DaemonStatus>) => void;
  onConfirmRequest: (req: ConfirmRequest | null) => void;
  onTimeline: (item: TimelineItem) => void;
  onOverlay: (msg: OverlayEventMessage) => void;
  onFrame: (frame: FrameMessage) => void;
  onSpokenMessage?: (text: string) => void;
  onVoiceStopped?: () => void;
  onHudDodge?: (point: { x: number; y: number }) => void;
}

const plannerNames = new Map([
  ["flash", "DeepSeek Flash"], ["direct", t("Direct model")], ["step", t("Step gateway")],
  ["realtime", t("Realtime gateway")], ["continuous", t("B continuous session")], ["mock", t("Demo script")],
  ["l0", t("L0 local shortcuts")], ["qwen4", "Qwen4-35B-A3B"],
]);

/** Protocol v2 response-level confidence: one finite scalar in 0..100. */
export function validConfidence(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100 ? value : null;
}

/** Negotiated action chunk size; never assume more than 1..8 from the wire. */
export function validActionCount(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 8 ? value : null;
}

export function formatConfidence(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

export function plannerSummary(
  planner?: string, proposal?: string, confidence?: number | null, actionCount?: number | null,
): string {
  const name = plannerNames.get(planner || "");
  if (!name) return "";
  if (!proposal || planner === "l0") return t("Using {name} for this turn", { name });
  const extras: string[] = [];
  const count = validActionCount(actionCount);
  const conf = validConfidence(confidence);
  if (count !== null) extras.push(t("{count} actions", { count }));
  if (conf !== null) extras.push(t("confidence {conf}", { conf: formatConfidence(conf) }));
  const details = extras.join(" · ");
  return details ? t("{name} returned {proposal} ({details}). Checked on this computer before it runs", { name, proposal, details }) : t("{name} returned {proposal}. Checked on this computer before it runs", { name, proposal });
}

function controlFailure(code: string, cause: unknown): string {
  switch (cause) {
    case "disabled": return t("The target control is disabled, so nothing ran.");
    case "ambiguous": return t("Several controls share that name or overlap, so nothing ran. Say which one to use.");
    case "partial": return t("Couldn't read all of the window's controls, so nothing ran. Try again when the window has loaded.");
    case "mismatch": return t("The named or numbered control doesn't match the suggested position, so nothing ran.");
    case "distance": return t("The suggested position is too far from the named control, so nothing ran.");
    case "taskbar": return t("Couldn't verify that icon on the taskbar, so nothing ran.");
    case "outside_view": return t("The corrected position is outside this screenshot, so nothing ran.");
    case "unresolved": return t("Still couldn't identify the original target after looking again, so nothing ran.");
    case "foreground_changed": return t("The front window changed, so nothing ran. Switch back to the target window.");
    case "pixels_changed": return t("The target area changed just before the action, so nothing ran.");
    case "window_moved": return t("The target window moved or was resized, so nothing ran.");
    case "display_changed": return t("The display layout, size or scaling changed, so nothing ran.");
    case "navigation_changed": return t("The browser page reloaded or changed, so the old action was blocked. Check the current page.");
    case "capture_failed": return t("Couldn't capture the target again before acting, so nothing ran.");
    case "control_mismatch": return t("Couldn't verify the original control's identity or position, so nothing ran.");
    default: return code === "control_changed" ? t("The window or target changed, so nothing ran.") : t("Couldn't verify the target on this computer, so nothing ran.");
  }
}

export function daemonHeaders(token?: string, extra?: Record<string, string>): Record<string, string> {
  return {
    ...(extra || {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

export class DaemonClient {
  private ws: WebSocket | null = null;
  private wsUrl: string;
  private httpUrl: string;
  private token: string;
  private handlers: DaemonClientHandlers;
  private reconnectTimer: number | null = null;
  private destroyed = false;
  private ready = false;
  private revision?: number;
  private wantFrames = false;

  constructor(httpUrl: string, wsUrl: string, handlers: DaemonClientHandlers, token = "") {
    this.httpUrl = httpUrl.replace(/\/$/, "");
    this.wsUrl = wsUrl;
    this.token = token;
    this.handlers = handlers;
  }

  connect(): void {
    this.destroyed = false;
    this.openSocket();
  }

  disconnect(): void {
    this.destroyed = true;
    this.ready = false;
    this.revision = undefined;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  setWantFrames(enabled: boolean): void {
    this.wantFrames = enabled;
    this.send({ type: "frames", enabled });
  }

  startTask(text: string, source: "text" | "voice" = "text", utterance?: string, previousSession?: string | null): boolean {
    return this.send({ type: "task", text, source, utterance, revision: this.revision, previous_session: previousSession });
  }

  sendGuidance(text: string, replyTo?: string, replyRevision?: number): boolean {
    return this.send({ type: "message", text, revision: this.revision, reply_to: replyTo,
      ...(replyRevision !== undefined && { source: "voice", reply_revision: replyRevision }) });
  }

  stop(reason = "user", keepListening = false, origin?: SpeechOrigin | null): boolean {
    this.handlers.onOverlay({ kind: "clear" });
    return this.send({
      type: "stop",
      reason,
      ...(keepListening && { keep_listening: true }),
      ...(origin && {
        session_id: origin.session_id,
        revision: this.revision,
        ...(origin.revision !== undefined && { reply_revision: origin.revision }),
      }),
    });
  }

  resume(): void {
    this.send({ type: "resume" });
  }

  resolveConfirmation(approved: boolean, requestId: string, hudClick = false, alternative?: ConfirmAlternative, voiceText?: string): boolean {
    if (alternative && (approved || !requestId)) return false;
    if (voiceText !== undefined && (!approved || !requestId || !validVoiceText(voiceText))) return false;
    return this.send({
      type: "confirm", approved, request_id: requestId, ...(hudClick && { hud_click: true }),
      ...(alternative && { alternative }),
      ...(voiceText !== undefined && { voice_text: voiceText }),
    });
  }

  setRecording(enabled: boolean): boolean {
    return this.send({ type: "recording", enabled });
  }

  clearAnnotations(): void {
    this.send({ type: "clear_annotations" });
  }

  setVoiceState(state: "idle" | "listening" | "speaking", utterance?: string): void {
    this.send({ type: "voice_state", state, utterance, revision: this.revision });
  }

  sendAudioChunk(pcm16: ArrayBuffer): boolean {
    const ws = this.ws;
    if (!this.ready || !ws || ws.readyState !== WebSocket.OPEN || ws.bufferedAmount + pcm16.byteLength > 32000) {
      return false;
    }
    ws.send(pcm16);
    return true;
  }

  endAudio(): void {
    this.send({ type: "audio_end", revision: this.revision });
  }

  interruptForSpeech(origin?: SpeechOrigin): boolean {
    return this.send({
      type: "speech_interrupt", revision: this.revision,
      ...(origin && { session_id: origin.session_id, reply_revision: origin.revision }),
    });
  }

  openStreamingAudio(handlers: StreamingAudioHandlers, revision?: number): StreamingAudioHandle {
    const audioWsUrl = new URL(this.wsUrl.replace(/\/ws(\?.*)?$/, "/ws/audio$1"));
    if (revision !== undefined) audioWsUrl.searchParams.set("revision", String(revision));
    if (this.token) audioWsUrl.searchParams.set("token", this.token);
    const ws = new WebSocket(audioWsUrl);
    ws.binaryType = "arraybuffer";
    let settled = false;
    let ready = false;
    let flushed: ((ok: boolean) => void) | undefined;

    const failTimer = window.setTimeout(() => {
      if (!settled) {
        settled = true;
        try {
          ws.close();
        } catch {
          // ignore
        }
        handlers.onUnavailable?.("streaming_timeout");
      }
    }, 8000);

    ws.onmessage = (ev) => {
      if (typeof ev.data !== "string") return;
      let msg: Record<string, unknown>;
      try {
        msg = JSON.parse(ev.data) as Record<string, unknown>;
        if (!msg || typeof msg !== "object" || Array.isArray(msg)) return;
      } catch {
        return;
      }
      const mtype = msg.type;
      if (mtype === "ready") {
        if (settled) return;
        window.clearTimeout(failTimer);
        settled = true;
        if (msg.sample_rate !== undefined && msg.sample_rate !== 16000) {
          ws.close();
          handlers.onUnavailable?.("incompatible_sample_rate");
          return;
        }
        ready = true;
        handlers.onReady?.(String(msg.backend || "sherpa-onnx"));
      } else if (mtype === "unavailable" || mtype === "error") {
        window.clearTimeout(failTimer);
        if (!settled) {
          settled = true;
          handlers.onUnavailable?.(
            String(msg.error || msg.reason || "unavailable"),
            mtype === "unavailable" && typeof msg.backend === "string" ? msg.backend : undefined,
          );
        } else if (ready) {
          ready = false;
          flushed?.(false);
          ws.close();
          handlers.onClose?.(typeof msg.code === "string" ? msg.code : undefined);
        }
      } else if (!ready) {
        return; // A failed probe must not deliver a second command via late ASR events.
      } else if (mtype === "flushed") {
        flushed?.(true);
      } else if (mtype === "vad") {
        if (typeof msg.speaking === "boolean") handlers.onVad?.(msg.speaking);
      } else if (mtype === "partial") {
        if (typeof msg.text === "string") handlers.onPartial?.(msg.text);
      } else if (mtype === "final") {
        handlers.onFinal?.(typeof msg.text === "string" ? msg.text : "", Number(msg.latency_ms || 0));
      }
    };

    ws.onerror = () => {
      flushed?.(false);
      window.clearTimeout(failTimer);
      if (!settled) {
        settled = true;
        handlers.onUnavailable?.("ws_error");
      }
    };

    ws.onclose = () => {
      flushed?.(false);
      window.clearTimeout(failTimer);
      if (!settled) {
        settled = true;
        handlers.onUnavailable?.("ws_closed");
      } else if (ready) {
        ready = false;
        handlers.onClose?.();
      }
    };

    return {
      sendPcm: (pcm16: ArrayBuffer) => {
        if (ready && ws.readyState === WebSocket.OPEN) {
          // Allow a healthy buffer (16s of PCM16) so a transient ASR/CPU
          // stall never closes the continuous audio stream and aborts the task.
          if (ws.bufferedAmount + pcm16.byteLength > 512 * 1024) {
            ws.close();
            ready = false;
            handlers.onClose?.();
            return;
          }
          ws.send(pcm16);
        }
      },
      setAgentActive: (active: boolean) => {
        if (ready && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "mode", active: Boolean(active) }));
        }
      },
      flush: async () => {
        if (!ready || ws.readyState !== WebSocket.OPEN || flushed) return false;
        return new Promise<boolean>((resolve) => {
          const timer = window.setTimeout(() => flushed?.(false), STREAM_FLUSH_MS);
          flushed = ok => {
            window.clearTimeout(timer);
            flushed = undefined;
            resolve(ok);
          };
          try {
            ws.send(JSON.stringify({ type: "flush" }));
          } catch {
            flushed?.(false);
          }
        });
      },
      reset: () => {
        if (ready && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "reset" }));
        }
      },
      close: () => {
        flushed?.(false);
        window.clearTimeout(failTimer);
        settled = true;
        ready = false;
        try {
          ws.close();
        } catch {
          // ignore
        }
      },
      isOpen: () => ready && ws.readyState === WebSocket.OPEN,
    };
  }

  async updateSettings(patch: Record<string, unknown>): Promise<ClientSettings> {
    const res = await fetch(`${this.httpUrl}/api/settings`, {
      method: "PUT",
      headers: daemonHeaders(this.token, { "Content-Type": "application/json" }),
      body: JSON.stringify(patch),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: res.statusText }));
      throw new Error(err.error || "Failed to update settings");
    }
    return (await res.json()) as ClientSettings;
  }

  async testProviderConnection(params: { base_url?: string; api_key?: string }): Promise<ProviderTestResult> {
    const res = await fetch(`${this.httpUrl}/api/provider/test`, {
      method: "POST",
      headers: daemonHeaders(this.token, { "Content-Type": "application/json" }),
      body: JSON.stringify(params),
    });
    const data = (await res.json().catch(() => ({ ok: false, status: res.status, latency_ms: 0, models: [], error: res.statusText }))) as ProviderTestResult;
    return data;
  }

  async transcribeAudio(
    wavBlob: Blob,
    opts?: { language?: string; model?: string; revision?: number; signal?: AbortSignal },
  ): Promise<TranscribeResult> {
    const qs = new URLSearchParams();
    if (opts?.language) qs.set("language", opts.language);
    if (opts?.model) qs.set("model", opts.model);
    if (opts?.revision !== undefined) qs.set("revision", String(opts.revision));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    const res = await fetch(`${this.httpUrl}/api/audio/transcribe${suffix}`, {
      method: "POST",
      redirect: "error",
      headers: daemonHeaders(this.token, { "Content-Type": wavBlob.type || "audio/wav" }),
      body: wavBlob,
      signal: opts?.signal,
    });
    const data = (await res.json().catch(() => null)) as TranscribeResult | null;
    if (!res.ok || data?.ok !== true || typeof data.text !== "string" || data.error ||
        (data.status !== undefined && (!Number.isInteger(data.status) || data.status < 200 || data.status >= 300))) {
      return { ok: false, status: res.ok ? 502 : res.status, latency_ms: 0, text: "" };
    }
    return data;
  }

  async fetchSettings(): Promise<ClientSettings> {
    const res = await fetch(`${this.httpUrl}/api/settings`, {
      headers: daemonHeaders(this.token),
    });
    if (!res.ok) {
      throw new Error(`Failed to fetch settings (HTTP ${res.status})`);
    }
    return (await res.json()) as ClientSettings;
  }

  private send(payload: Record<string, unknown>): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    if (!this.ready && payload.type !== "stop" && payload.type !== "frames") return false;
    this.ws.send(JSON.stringify(payload));
    return true;
  }

  private openSocket(): void {
    if (this.destroyed) return;
    this.ready = false;
    this.revision = undefined;
    // Opt out before the server queues a potentially large first screenshot.
    const url = new URL(this.wsUrl);
    if (!this.wantFrames) url.searchParams.set("frames", "0");
    if (this.token) url.searchParams.set("token", this.token);
    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws || this.destroyed) return;
      this.send({ type: "frames", enabled: this.wantFrames });
    };

    ws.onclose = () => {
      if (this.ws !== ws) return;
      this.ready = false;
      this.revision = undefined;
      this.handlers.onOverlay({ kind: "clear" });
      this.handlers.onConnectionChange(false);
      if (!this.destroyed) {
        this.reconnectTimer = window.setTimeout(() => this.openSocket(), 1400);
      }
    };

    ws.onerror = () => {
      // handled by onclose reconnect
    };

    ws.onmessage = (ev) => {
      if (this.ws !== ws || this.destroyed || typeof ev.data !== "string") return;
      let msg: Record<string, unknown>;
      try {
        msg = JSON.parse(ev.data) as Record<string, unknown>;
      } catch {
        return;
      }
      // The first snapshot binds settings, task state and the revision of
      // this socket. Do not replay earlier events or queue user input.
      if (!this.ready && msg?.type !== "snapshot") return;
      this.handleMessage(msg);
    };
  }

  private handleMessage(msg: Record<string, unknown>): void {
    const mtype = msg.type;
    if (mtype === "snapshot") {
      const data = msg.data as { status: DaemonStatus; settings: ClientSettings };
      if (data?.status && data?.settings) {
        this.revision = data.settings.connection_revision;
        this.handlers.onSnapshot(data.status, data.settings);
        this.handlers.onConfirmRequest(data.status.confirmation || null);
        this.handlers.onOverlay({
          kind: "state",
          state: data.status.state,
          runtime: data.status.runtime,
          screen: data.status.screen,
        });
        if (this.ws && !this.ready) {
          this.ready = true;
          this.handlers.onConnectionChange(true);
        }
      }
      return;
    }
    if (mtype === "voice_state") {
      const state = msg.data as { state?: string; client?: boolean };
      if (state?.state === "stopped" && state.client === false) this.handlers.onVoiceStopped?.();
      return;
    }
    if (mtype === "settings") {
      this.revision = (msg.data as ClientSettings).connection_revision;
      this.handlers.onSettings(msg.data as ClientSettings);
      return;
    }
    if (mtype === "frame") {
      this.handlers.onFrame(msg.data as FrameMessage);
      return;
    }
    if (mtype === "error") {
      const code = String(msg.code || "");
      this.handlers.onTimeline({
        id: `err-${Date.now()}-${Math.random()}`,
        kind: "error",
        text: code === "confirmation_required" ? t("Check the current request and use the confirm or deny button.")
          : code === "confirmation_invalid" ? t("That confirmation expired or was incomplete. Check the current request.")
          : code === "voice_stop_stale" ? t("The task changed. Press Stop to stop it manually.")
          : String(msg.message || "Error"),
        ts: Date.now(),
      });
      return;
    }
    if (mtype !== "event") return;

    const event = msg.event as { type: string; data: Record<string, unknown>; ts?: number; session_id?: string };
    if (!event) return;
    const etype = event.type;
    const data = event.data || {};
    const now = Date.now();

    if (etype === "state") {
      const st = String(data.state || "idle") as DaemonStatus["state"];
      const patch: Partial<DaemonStatus> = {
        state: st,
        active: st !== "idle",
      };
      if (typeof data.session_id === "string") patch.session_id = data.session_id;
      if (typeof data.revision === "number") patch.revision = data.revision;
      if (typeof data.policy === "string") patch.policy = data.policy as DaemonStatus["policy"];
      if (st === "idle") patch.recording_active = false;
      else if (typeof data.recording === "boolean") patch.recording_active = data.recording;
      if (typeof data.task === "string") patch.task = data.task;
      this.handlers.onStatusPatch(patch);
      // Guide can finish only milliseconds after an annotation. Preserve its
      // lifetime across successful completion and periodic idle snapshots.
      if (st === "idle") {
        this.handlers.onConfirmRequest(null);
        if (data.status && data.status !== "done") this.handlers.onOverlay({ kind: "clear" });
      } else if (st === "running" && patch.session_id && patch.task) {
        this.handlers.onOverlay({ kind: "clear" });
      }
      this.handlers.onOverlay({ kind: "state", state: st });
      return;
    }

    if (etype === "gateway_session") {
      const patch: Partial<DaemonStatus> = { route: String(data.route || "") || null };
      if (data.capabilities && typeof data.capabilities === "object") {
        patch.gateway_capabilities = data.capabilities as GatewayCapabilities;
      }
      if (data.model && typeof data.model === "object") {
        patch.gateway_model = data.model as GatewayModelIdentity;
      }
      if (data.readiness && typeof data.readiness === "object") {
        patch.gateway_readiness = data.readiness as GatewayReadiness;
      }
      this.handlers.onStatusPatch(patch);
      return;
    }

    if (etype === "task" || (etype === "user_message" && !data.confirm)
        || (etype === "confirm_result" && data.alternative === "point")) {
      this.handlers.onStatusPatch?.({
        planner: "", first_proposal: "", first_confidence: null, first_action_count: null,
      });
    }

    const local = etype === "tier" && data.tier === "L0";
    if (local || (etype === "observation" && data.path_start === true) || etype === "model_proposal") {
      const planner = local ? "l0" : String(data.planner || "");
      const proposal = etype === "model_proposal" ? String(data.kind || "") : "";
      const confidence = etype === "model_proposal" ? validConfidence(data.confidence) : null;
      const count = etype === "model_proposal" ? validActionCount(data.response_action_count) : null;
      const text = plannerSummary(planner, proposal, confidence, count);
      if (text) {
        this.handlers.onStatusPatch?.({
          planner, first_proposal: proposal,
          ...(confidence !== null && { first_confidence: confidence }),
          ...(count !== null && { first_action_count: count }),
        });
        this.handlers.onTimeline({ id: etype + "-" + now, kind: "message", ts: now, text });
      }
    }

    if (etype === "confidence_decision") {
      this.handlers.onStatusPatch?.({ confidence_decision: data });
      return;
    }

    if (etype === "observation" && typeof data.control_hint_count === "number") {
      this.handlers.onTimeline({
        id: "hints-" + now, kind: "message", ts: now,
        text: data.control_hint_count > 0 ? t("Included {control_hint_count} control summaries this turn", { control_hint_count: data.control_hint_count }) : t("No control summaries to share this turn"),
      });
      return;
    }

    if (etype === "grounding_rejected" && data.reason === "distance") {
      this.handlers.onTimeline({
        id: "grounding-review-" + now, kind: "message", ts: now,
        text: t("Holo suggested a position too far from the original target, so it was discarded. Check the original position."),
      });
      return;
    }

    if (etype === "grounding" && data.source === "windows_uia") {
      this.handlers.onTimeline({
        id: `uia-${now}`, kind: "message", ts: now,
        text: t("Windows {value} targeting · {role}  ({original}) → ({refined})", { value: data.surface === "taskbar" ? t("taskbar") : t("Controls"), role: data.role, original: data.original, refined: data.refined }),
      });
      return;
    }

    if (etype === "key_progress") {
      this.handlers.onTimeline({
        id: `direction-${now}-${data.sent}`, kind: "message", ts: now,
        text: t("Sent arrow key {sent}/{total} · {key}", { sent: data.sent, total: data.total, key: data.key }),
      });
      return;
    }

    if (etype === "reobserve" && (data.reason === "invalid_envelope" || data.reason === "direction_conflict")) {
      this.handlers.onTimeline({
        id: "retry-" + now, kind: "message", ts: now,
        text: data.reason === "invalid_envelope"
          ? t("The model didn't return a single valid action. The reply was discarded and the screen is being checked again.")
          : t("The suggestion didn't match your instruction. It was blocked and the screen is being checked again."),
      });
      return;
    }

    if (etype === "reobserve" && data.reason === "control_retry") {
      this.handlers.onTimeline({
        id: "control-" + now, kind: "message", ts: now,
        text: t("No click yet. Looking at the current window again to check the target."),
      });
      return;
    }

    if (etype === "reobserve" && data.reason === "search_conflict") {
      this.handlers.onTimeline({
        id: "search-" + now, kind: "message", ts: now,
        text: t("Blocked an uncertain search action. Looking at the search box again."),
      });
      return;
    }

    if (etype === "entry_verification" && data.status === "unknown") {
      this.handlers.onTimeline({
        id: "entry-" + now, kind: "message", ts: now,
        text: t("Input sent, but the editor didn't provide enough information to check the text. Check the document."),
      });
      return;
    }

    if (etype === "thought") {
      this.handlers.onTimeline({
        id: `t-${now}-${Math.random()}`,
        kind: "thought",
        text: String(data.text || ""),
        ts: now,
      });
      return;
    }

    if (etype === "message") {
      const text = String(data.text || "");
      this.handlers.onTimeline({
        id: `m-${now}-${Math.random()}`,
        kind: "message",
        text,
        ts: now,
      });
      if (text) {
        this.handlers.onSpokenMessage?.(text);
      }
      return;
    }

    if (etype === "action") {
      this.handlers.onStatusPatch({ step: Number(data.step || 0) });
      const description = String(data.describe || "action");
      const action = data.action as { type?: string } | undefined;
      let text = data.denied === true ? t("You denied this step, so nothing ran.") : data.focus_blocked
        ? t("Wrong focus, so this didn't run: {description}", { description })
        : data.ok === false
          ? t("Not completed: {description} · {detail}", { description, detail: data.detail || t("failed") })
          : action?.type === "key" && data.ok
            ? t("Key sent · {description}", { description })
            : description;
      const confidence = validConfidence(data.confidence);
      const chunkCount = validActionCount(data.response_action_count ?? data.count);
      const chunkIndex = typeof data.index === "number" && Number.isInteger(data.index) && data.index >= 0
        ? data.index : undefined;
      const extras: string[] = [];
      if (chunkCount !== null && chunkCount > 1) {
        extras.push(chunkIndex !== undefined
          ? t("Action {chunkIndex}/{chunkCount}", { chunkIndex: Math.min(chunkIndex + 1, chunkCount), chunkCount })
          : t("{chunkCount} actions", { chunkCount }));
      }
      if (confidence !== null) extras.push(t("confidence {confidence}", { confidence: formatConfidence(confidence) }));
      if (extras.length) text += ` · ${extras.join(" · ")}`;
      this.handlers.onTimeline({
        id: `a-${now}-${Math.random()}`,
        kind: "action",
        text,
        detail: data.denied === true ? "" : String(data.detail || ""),
        ok: Boolean(data.ok),
        ...(confidence !== null && { confidence }),
        ...(chunkIndex !== undefined && chunkCount !== null && { chunkIndex, chunkCount }),
        ts: now,
      });
      return;
    }

    if (etype === "hud_dodge") {
      const x = Number(data.x), y = Number(data.y);
      if (Number.isFinite(x) && Number.isFinite(y)) this.handlers.onHudDodge?.({ x, y });
      return;
    }

    if (etype === "auto_overlay") {
      this.handlers.onOverlay({
        kind: "auto_overlay",
        item: data as unknown as AutoOverlayEvent,
        screen: Array.isArray(data.screen) ? (data.screen as [number, number]) : undefined,
      });
      return;
    }

    if (etype === "overlay_snapshot") {
      this.handlers.onOverlay({ kind: "overlay_snapshot", ...data } as unknown as OverlayEventMessage);
      return;
    }

    if (etype === "overlay_action") {
      this.handlers.onOverlay({ kind: "overlay_action", ...data } as unknown as OverlayEventMessage);
      return;
    }

    if (etype === "annotation") {
      // Agent annotations that are mirrored by an overlay_snapshot must not be
      // drawn twice; manual /api/annotate events omit this flag and stay legacy.
      const ann = (data.annotation as Record<string, unknown>) || {};
      if (data.snapshot_managed === true || ann.snapshot_managed === true) return;
      this.handlers.onOverlay({
        kind: "annotation",
        annotation: ann,
        expires_at: Number(data.expires_at || Date.now() / 1000 + 4),
        screen: Array.isArray(data.screen) ? (data.screen as [number, number]) : undefined,
      });
      return;
    }

    if (etype === "annotation_clear") {
      this.handlers.onOverlay({ kind: "clear" });
      return;
    }

    if (etype === "confirm_request") {
      this.handlers.onConfirmRequest(data as unknown as ConfirmRequest);
      return;
    }

    if (etype === "confirm_result") {
      this.handlers.onConfirmRequest(null);
      return;
    }

    if (etype === "stopped") {
      const reason = data.reason;
      const text = reason === "action_declined" ? t("You denied this step. The task has stopped.")
        : reason === "voice_stop" ? t("Stopped by voice")
        : reason === "safety_blocked" ? t("The safety check blocked this step. The task has stopped.")
        : reason === "dictation_declined" ? t("Dictation canceled. No text was entered.")
        : reason === "edit_declined" ? t("Edit canceled.")
        : "";
      if (text) {
        this.handlers.onTimeline({ id: "stop-" + now, kind: "safety", code: String(reason), text, ts: now });
      }
      return;
    }

    if (etype === "ask") {
      const text = t(String(data.text || ""));
      this.handlers.onTimeline({
        id: `ask-${now}-${Math.random()}`,
        kind: "ask",
        text,
        ts: now,
      });
      if (text) this.handlers.onSpokenMessage?.(text);
      return;
    }

    if (etype === "done") {
      const result = t(String(data.text || "The task has ended."));
      const text = data.reason === "entry_checked" && data.text_verification === "matched"
        ? t("The typed text was verified. Check that it's in the right document or form.")
        : data.reason === "control_already_set" && data.control_verification === "matched" ? t("The target was already in that state, so nothing was clicked.")
        : data.reason === "control_checked" && data.control_verification === "matched" ? t("Done in one action, and the target is now in the requested state.")
        : data.reason === "notepad_edited" && data.text_verification === "matched" ? result
        : data.reason === "click_dispatched" && data.effect === "toggled" ? t("Clicked once. The toggle change was verified.")
        : data.reason === "click_dispatched" && data.effect === "selected" ? t("Clicked once. The target is now selected.")
        : data.reason === "click_dispatched" && data.effect === "control_unchanged" ? t("Clicked once, but the target control didn't change. Please check.")
        : data.reason === "click_dispatched" && data.effect === "changed" ? t("The screen changed after the click. Check the actual result.")
        : data.reason === "click_dispatched" && data.effect === "unchanged" ? t("Clicked once, but no screen change was detected. Please check.")
        : data.reason === "click_dispatched" ? t("Sent one click. The actual result still needs checking.")
        : data.verification === "unknown" && data.reason !== "preview_only" ? t("Result needs checking · {result}", { result }) : result;
      this.handlers.onTimeline({
        id: `done-${now}-${Math.random()}`,
        kind: "done",
        text,
        ts: now,
      });
      this.handlers.onSpokenMessage?.(text);
      return;
    }

    if (etype === "error") {
      const code = String(data.code || "");
      let protection = "";
      if (code === "dictation_incomplete") {
        protection = t("Didn't hear the text to type. Edit what you said, or say the whole sentence again and check the draft.");
      } else if (code === "speech_fragment") {
        protection = t("Heard only part of the instruction, so nothing ran. Add the action and target.");
      } else if (code === "speech_target") {
        protection = t("Couldn't identify a single target, so nothing ran. Edit what you said and keep the full name and limits.");
      } else if (code === "edit_needs_phrase") {
        protection = t("Say the exact text to repeat, for example “copy blue sky in Notepad once more”. The clipboard was not used.");
      } else if (code === "dictation_reply") {
        protection = t("The previous task has stopped. Say this typing instruction again on its own.");
      } else if (code === "dictation_destination") {
        protection = t("The target you named doesn't match the current Notepad, so nothing was typed. Check what you said.");
      } else if (code === "dictation_target" && ["window_changed", "document_changed"].includes(String(data.cause))) {
        protection = t("The window or document changed during the check, so nothing was typed. Return to the target document and try again.");
      } else if (code === "dictation_target" && data.cause === "foreground_unavailable") {
        protection = t("There's no front window to type in, so nothing was typed. Switch to the target window first.");
      } else if (code === "dictation_target" && data.cause === "pointer_down") {
        protection = t("A mouse button is still held down, so nothing was typed. Release it and try again.");
      } else if (code === "dictation_target" || code === "document_unavailable") {
        protection = t("Couldn't confirm where to type. Put the cursor back in the target text, clear the selection and try again.");
      } else if (code === "document_preparation") {
        protection = data.cause === "step_budget"
          ? t("Appending or replacing needs at least two steps. Check the maximum steps. The cursor hasn't moved.")
          : t("Couldn't prepare this edit. Check the document, put the cursor in the text and clear the selection.");
      } else if (code === "document_changed") {
        protection = t("The document, selection or text to write changed, so it stopped. Check the text and selection first.");
      } else if (code === "entry_target_mismatch" || code === "entry_focus_changed") {
        protection = t("The typing target or cursor position changed, so it stopped. Check the current window and cursor.");
      } else if (code === "dictation_ambiguous") {
        protection = t("Couldn't make out what to type. Give one instruction at a time.");
      } else if (code === "edit_disabled") {
        protection = t("Editing part of a Notepad document needs local combined actions and control assistance.");
      } else if (code === "edit_missing") {
        protection = t("No exact match for that text. Check spelling, spaces and capitalization.");
      } else if (code === "edit_multiple") {
        protection = t("That text appears more than once. Say a longer phrase that appears only once.");
      } else if (code === "edit_distance" || code === "edit_selection") {
        protection = t("Couldn't locate that text safely. Select all of it first, then give the edit instruction.");
      } else if (code === "edit_focus" || code === "entry_focus") {
        protection = t("Couldn't verify where to type. Click inside the target text or an empty text box first.");
      } else if (code === "edit_unsupported") {
        protection = t("Only short, single-line Notepad documents are supported for now. Try it on one line of plain text first.");
      } else if (code === "edit_changed" || code === "edit_uncertain") {
        protection = t("Couldn't verify the change in Notepad, so it stopped. Check the selection and text first.");
      } else if (code === "step_abstained") {
        if (data.cause === "spoken_target") {
          protection = t("Couldn't verify the target name, so nothing was clicked. Edit what you said and check spaces, hyphens and the file extension.");
        } else if (data.clarification === "target") {
          protection = t("Stopped. Which item should be used? Give a new instruction with the full name shown on screen.");
        } else if (data.clarification === "state") {
          protection = t("Stopped. What state do you want? Give a new instruction with the item's name and the state.");
        } else if (data.clarification === "scope") {
          protection = t("Stopped. Give a new instruction that describes the one thing to do.");
        } else {
          protection = t("Couldn't decide the next step, so it stopped. Check the current window and give a new instruction.");
        }
      } else if (code === "unverified_result") {
        protection = t("The action was tried, but the result couldn't be verified. Check the current window before repeating it.");
      } else if (code === "entry_mismatch" || code === "document_range_mismatch") {
        protection = t("The typed result wasn't what was expected, so it stopped. Check the typed text before repeating it.");
      } else if (code === "gateway_lost") {
        protection = t("The gateway connection dropped, so it stopped. Check the target window before repeating it.");
      } else if (code === "rate_limited") {
        protection = t("The service is busy, so it stopped. Check the current window and try again later.");
      } else if (code === "guide_only") {
        protection = t("Nothing was clicked or typed, because Guide only just marks positions. To let it act, open Settings, set the policy to Balanced and send the task again.");
      } else if (code === "read_only_task") {
        protection = t("Nothing was clicked or typed, because you asked it only to look or point. Send a new instruction if you want it to act.");
      } else if (code === "guide_repeated") {
        protection = t("Stopped repeated marking. No application was touched. Check the position or choose another target.");
      } else if (code === "display_unavailable") {
        protection = t("Couldn't verify the main display and scaling, so it stopped. Check the display settings.");
      } else if (code === "input_release_failed") {
        protection = t("Couldn't release every key or mouse button, so it stopped. Check the keyboard and mouse first.");
      } else if (code === "held_input_conflict") {
        protection = t("A key or mouse button from the last step is still held, so further input was blocked. Give the complete shortcut or drag instead.");
      } else if (code === "input_uncertain" || code === "native_input_uncertain") {
        protection = t("Couldn't tell whether the action worked, so it stopped. Check the current window before repeating it.");
      } else if (code === "loop_guard") {
        protection = t("The same action repeated with no screen change, so it stopped. Check the target window and try again.");
      } else if (code === "no_progress" || code === "repeated_click") {
        protection = code === "no_progress" ? t("Two actions in a row changed nothing, so it stopped. Check the target window.") : t("The target area didn't change, so the repeated click was blocked.");
      } else if (code === "control_scope") {
        protection = t("Blocked an action outside your instruction. Give one target and one action at a time.");
      } else if (code === "control_state_missing" || code === "control_state_target") {
        protection = data.cause === "spoken_target"
          ? t("Couldn't verify the target's name or state, so nothing was clicked. Edit what you said and check spaces, hyphens and the file extension.")
          : t("Couldn't verify the target's name or state, so nothing was clicked. Check the name and the current window.");
      } else if (code === "control_state_mismatch") {
        protection = t("The target isn't in the requested state after the action, so it stopped. Check the selection or checkbox.");
      } else if (code === "control_state_unknown") {
        protection = t("Done once, but the state couldn't be read back. Check the target before clicking again.");
      } else if (code === "click_not_sent") {
        protection = t("The model didn't give a position to click, so nothing ran. Make sure the target is visible on screen.");
      } else if (code === "click_scope") {
        protection = t("The suggested action went beyond a single click, so it was blocked.");
      } else if (code === "click_uncertain") {
        protection = t("The click result is uncertain, so it won't retry. Check the target window.");
      } else if (code === "client_obscured") {
        protection = t("The floating orb covers the target, so nothing ran. Move the orb and try again.");
      } else if (code === "control_changed" || code === "control_conflict") {
        protection = controlFailure(code, data.cause);
      } else if (code === "invalid_envelope") {
        protection = t("The model's reply didn't contain one clear action, so it stopped. Nothing from that reply ran.");
      } else if (code === "direction_conflict") {
        protection = t("The suggestion didn't match the arrow key instruction, so it stopped. Check the focus or give a direction.");
      } else if (code === "protected_document") {
        protection = t("Switch away from the OpenSkydive configuration file, then try again.");
      } else if (code === "protected_screen") {
        switch (data.reason) {
          case "client_window": protection = t("Collapse the OpenSkydive window, switch to the target window and try again."); break;
          case "client_caption": protection = t("Switch away from the OpenSkydive console or Settings, then try again."); break;
          default: protection = t("The front window is protected. Switch to the target window and try again.");
        }
      }
      this.handlers.onOverlay({ kind: "clear" });
      const beforeInput = ["control_state_target", "control_state_missing", "step_abstained"].includes(code)
        && data.cause === "spoken_target";
      const earlySpeech = ["dictation_incomplete", "dictation_destination", "dictation_ambiguous", "dictation_target",
        "speech_fragment", "speech_target", "edit_needs_phrase", "step_abstained"].includes(code) && data.spoken_draft === true;
      const editable = (beforeInput || earlySpeech) && typeof event.session_id === "string" && event.session_id;
      const span = data.edit_range;
      const namedTarget = beforeInput || code === "dictation_destination" || code === "dictation_ambiguous";
      const canSelect = editable && namedTarget && Array.isArray(span) && span.length === 2 &&
        span.every(Number.isSafeInteger) && span[0] >= 0 && span[0] < span[1];
      this.handlers.onTimeline({
        id: `e-${now}-${Math.random()}`,
        kind: "error",
        code,
        ...(editable && { retrySession: editable }),
        ...(canSelect && { retryRange: [span[0], span[1]] as [number, number] }),
        text: protection || String(data.message || "Error"),
        detail: String(data.hint || ((code === "control_conflict" || code === "control_changed") && data.message) || ""),
        ts: now,
      });
      return;
    }

    if (etype === "recording_saved") {
      this.handlers.onTimeline({
        id: `rec-${now}-${Math.random()}`,
        kind: "recording",
        text: `Trajectory saved (${data.steps ?? 0} steps)`,
        detail: String(data.path || ""),
        ok: true,
        ts: now,
      });
    }
  }
}
