/**
 * Real-time audio capture (WebAudio AEC3 + energy VAD + 16kHz PCM16LE mono)
 * with zero-dependency RIFF WAV encoding for OpenAI-compatible STT endpoints
 * (`/v1/audio/transcriptions`) and interruptible local speech playback.
 */

import { t } from "./i18n.ts";

// Recognition can emit the same text as a partial and a final. An imperative
// about a visible Stop button must survive both checks. A separate withdrawal
// still interrupts immediately, including partway through an utterance.
const CONTROL_REQUEST = /^(?:(?:请|帮我|麻烦|给我|先|再|然后|好)\s*)*(?:点击|点一下|单击|双击|点开|点|按下|按|选择|选中|(?:取消)?勾选|标注|标记|找到|定位|打开|搜索|输入|键入)|^(?:(?:please|then|just)\s+)*(?:click|press|select|check|uncheck|choose|mark|locate|open|search|type|enter|find)\b/i;
const STOP_ZH = /停|别动|别点|暂停|取消|算了|不要动/;
const STOP_ZH_MEDIA = /(?:视频|音乐|音频|歌曲|播[放客]?|电影|剧|动画|直播|游戏|声音|录音|计时器|下载|画面)/;
const STOP_EN = /\b(?:stop|halt|cancel|abort|pause|freeze)\b/i;
const STOP_EN_MEDIA = /\b(?:video|music|audio|song|playback|playing|movie|film|stream|game|sound|recording|timer|download)\b/i;
const STOP_ZH_FINAL_PUNCT = /[\s，,。.！!？?、；;…\ufe50\ufe51\ufe52\ufe54\ufe56\ufe57]+/g;
const STOP_ZH_FINAL_WITHDRAWAL = /^(?:[请請]|你|先|快|[赶趕][紧緊]|[马馬]上|等下|等等|不[对對])*(?:停+(?:止|下(?:[来來])?|一下|手)?|[暂暫]停一下|(?:停止|[暂暫]停|取消)(?:(?:[这這][个個]|[当當]前的?)?(?:任[务務]|操作|[请請]求|[输輸]入|[点點][击擊]|[执執]行))?|(?:[别別]|不要)(?:再)?(?:[动動]|[点點]|按|[点點][击擊]|操作|[输輸]入|[继繼][续續])|我(?:自己)?[来來](?:接管|操作)?|我接管|[让讓]我[来來]|等一下|等[会會][儿兒]?|等等|算了|到此[为為]止|不要|不用|不[对對])(?:吧|了)?$/;

export function isVoiceStopCommand(raw: string, final = false): boolean {
  // "No" or "wait" can be the first word of a correction. Only a complete
  // transcript establishes these as independent withdrawals.
  if (final && raw.length <= 100) {
    const phrase = raw.replace(/’/g, "'").replace(STOP_ZH_FINAL_PUNCT, " ").trim();
    if (/^(?:(?:please|just|now|no|wait) )*(?:no|wait|hold on|never ?mind|cancel+|(?:don't|do not) (?:click|move|continue|type|press)|(?:i'll|i will|let me) take over|i(?:'m| am) taking over)(?: please)?$/i.test(phrase)) return true;
    if (STOP_ZH_FINAL_WITHDRAWAL.test(phrase.replace(/ /g, ""))) return true;
  }
  // Match the daemon's paired literals. Apostrophes inside contractions cannot
  // close a quote and hide a real stop in an unfinished transcript.
  const words = raw.replace(/(?<=[A-Za-z])['’](?=[A-Za-z])/g, "…").replace(/"(?:[^"\\\r\n]|\\[^\r\n])*"|“[^”\r\n]*”|「[^」\r\n]*」|『[^』\r\n]*』|‘[^’\r\n]*’|(?<![A-Za-z0-9])'[^'\r\n]*'/g, "…");
  return words.split(/[，,。.！!？?、；;\n]+/).some(part => {
    const text = part.trim();
    if (!text) return false;
    if (/(?:别动|别点|不要动|不要点|马上停|赶紧停|快停|(?:^|[^暂])停一下|停下来|算了|停{2,}|(?:不对|等等|然后|先)(?:停|取消))/.test(text)) return true;
    if (STOP_ZH_MEDIA.test(text) || STOP_EN_MEDIA.test(text)) return false;
    if (/^(?:(?:please|just|now|wait|no)\s+)*(?:stop|halt|cancel|abort|pause|freeze)\b/i.test(text)) return true;
    if (CONTROL_REQUEST.test(text)) {
      // A separate withdrawal can arrive without punctuation in the ASR partial.
      const object = text.replace(CONTROL_REQUEST, "").trim();
      return /\b(?:then|actually|wait|no|please)\s+(?:stop|halt|cancel|abort|pause|freeze)\b|\bstop (?:right )?now\b/i.test(object)
        || /^(?!(?:the|a|on|on the)\s).+\s+(?:stop|abort|halt)$/i.test(object);
    }
    return (text.length <= 10 && STOP_ZH.test(text)) || (text.split(/\s+/).length <= 3 && STOP_EN.test(text));
  });
}

export interface SpokenDraftContext {
  disposition: "send" | "draft" | "discard";
  autoSendEnabled: boolean;
  hasDraft: boolean;
  hasManualDraft?: boolean;
  policy?: string | null;
  originState?: string | null;
  currentState?: string | null;
  daemonReviewRequired: boolean;
}

export function isStrictVoicePolicy(policy?: string | null): boolean {
  // Omitted or unknown policies fail safe to strict review boundaries.
  return !policy || (policy !== "balanced" && policy !== "permissive" && policy !== "off");
}

export function shouldAutoSendSpokenDraft(ctx: SpokenDraftContext): boolean {
  if (ctx.disposition === "discard" || !ctx.autoSendEnabled) return false;
  if (isStrictVoicePolicy(ctx.policy)) {
    if (ctx.disposition !== "send") return false;
    // Never auto-send when a draft already exists or the daemon explicitly requested review.
    if (ctx.hasDraft || ctx.daemonReviewRequired) return false;
    return true;
  }
  if (ctx.hasManualDraft) return false;
  if (ctx.currentState === "idle") return true;
  return ctx.disposition === "send" && (!ctx.currentState || ctx.currentState === "waiting_user");
}

export function isLikelyVoiceNoiseWhenIdle(raw: string): boolean {
  const text = raw.trim().replace(/^[，,。.！!？?、\s]+|[，,。.！!？?、\s]+$/g, "");
  if (/^[上下左右]{1,12}$/.test(text)) return false;
  if (text.length <= 1 || /^(.)\1{2,}$/.test(text)) return true;
  if (/^(?:嗯+|呃+|啊+|哦+|哎+|唉+|哈+|uh+|um+|hmm+|er+|ah+)$/i.test(text)) return true;
  // Short mixed CJK + Hangul/Kana hallucinations from idle ambient noise.
  if (text.length <= 6 && /[\u4e00-\u9fff]/.test(text) && /[\uac00-\ud7af\u3040-\u30ff]/.test(text)) return true;
  // Short glued English function-word + CJK noise from idle ambient audio.
  if (/^(?:that|this|the|it|is|so|oh|well|and|but|yes|no|you)[\u4e00-\u9fff]{1,4}$/i.test(text)) return true;
  return false;
}

export interface AudioPipelineCallbacks {
  /** Optional, cancellation only. Never open an utterance from this signal. */
  interruption?: { session(): string | null; cancel(): void };
  onPcmChunk?: (chunk: ArrayBuffer) => void;
  onLevel?: (level: number, speaking: boolean) => void;
  /** Fired as soon as sustained speech onset is detected (for instant TTS mute / barge-in). */
  onSpeechStart?: () => void;
  /** Activity after a long pause makes this one file a review-only draft. */
  onSpeechResume?: () => void;
  /** Native input has already sent the PCM by the time the endpoint arrives. */
  onSpeechEnd?: () => void;
  /** Fired in continuous mode after each finished utterance without closing the microphone. */
  onUtterance?: (wav: Blob, durationMs: number) => void;
  /** Fired in one-shot mode when silence or maxDuration auto-stops recording. */
  onAutoStop?: (wav: Blob | null, durationMs: number) => void;
  onError?: (msg: string) => void;
}

export interface AudioCaptureOptions {
  /** Stream raw 16kHz PCM16 frames directly to server-side VAD/ASR without client WAV buffering. */
  streamOnly?: boolean;
  /** Keep microphone open across utterances and emit each phrase via `onUtterance`. */
  continuous?: boolean;
  /** Silence duration (ms) after speech before emitting an utterance in continuous mode. */
  utteranceSilenceMs?: number;
  /** Pre-roll audio kept before VAD speech onset so initial syllables are never clipped. */
  preRollMs?: number;
  /** Max length of a single utterance in continuous mode before force-flushing. */
  maxUtteranceMs?: number;
  /** Stop automatically after this many ms of silence following detected speech (one-shot mode). */
  autoStopSilenceMs?: number;
  /** Maximum recording length in ms before auto-stopping (one-shot mode). */
  maxDurationMs?: number;
}

const TARGET_SAMPLE_RATE = 16000;
const BASE_VAD_THRESHOLD = 0.016;
const MIN_SPEECH_MS = 120;
const MIN_VALID_AUDIO_MS = 260;
const DEFAULT_SILENCE_MS = 550;
export const FILE_TRANSCRIPTION_SILENCE_MS = 900;

// A cancellation signal cannot start a recording or submit an instruction.
// Only summaries of the current session survive the audio callback.
interface QuietLevel {
  rms: number;
  ms: number;
  varied: boolean;
  difference: number;
  periodic: boolean;
}

const ORIGINAL_QUIET_FLOOR = 10 ** (-50 / 20);
const MIN_QUIET_FLOOR = 10 ** (-60 / 20);

// Look for a repeating waveform over periods of 2.5–14 ms. Subsample
// to about 8 kHz and compare only within this callback's analysis window.
function hasPeriod(input: Float32Array, rate: number): boolean {
  const stride = Math.max(1, Math.round(rate / 8000));
  let mean = 0;
  for (let i = 0; i < input.length; i += stride) mean += input[i];
  mean /= Math.ceil(input.length / stride);
  let energy = 0;
  for (let i = 0; i < input.length; i += stride) energy += (input[i] - mean) ** 2;
  if (energy <= 0) return false;
  const first = Math.ceil(rate / stride / 400);
  const last = Math.floor(rate / stride / 70);
  for (let period = first; period <= last; period++) {
    const lag = period * stride;
    let correlation = 0;
    for (let i = lag; i < input.length; i += stride) {
      correlation += (input[i] - mean) * (input[i - lag] - mean);
    }
    if (correlation >= energy * 0.55) return true;
  }
  return false;
}

function quietLevel(input: Float32Array, rate: number, rms: number, ms: number): QuietLevel {
  let peak = Math.abs(input[0]), differences = 0;
  for (let i = 1; i < input.length; i++) {
    peak = Math.max(peak, Math.abs(input[i]));
    differences += (input[i] - input[i - 1]) ** 2;
  }
  // A steady tone has a low crest factor. Isolated impulses have a high one.
  const varied = peak >= 2 * rms && peak <= 10 ** (15 / 20) * rms;
  const difference = Math.sqrt(differences / Math.max(1, input.length - 1)) / rms;
  return { rms, ms, varied, difference, periodic: hasPeriod(input, rate) };
}

function quietSpeech(levels: QuietLevel[]): boolean {
  if (levels.filter(level => level.varied).length < 2) return false;
  const recent = levels.map(level => level.rms);
  const lowest = Math.min(...recent);
  if (lowest >= BASE_VAD_THRESHOLD || Math.max(...recent) < lowest * 10 ** (3 / 20)) return false;
  if (lowest >= ORIGINAL_QUIET_FLOOR) return true;
  // Weaker signals need both a periodic component and a change in shape.
  const ratios = levels.map(level => level.difference);
  return levels.some(level => level.periodic)
    && Math.max(...ratios) >= Math.min(...ratios) * 10 ** (2 / 20);
}

function quietInterrupt(listener: NonNullable<AudioPipelineCallbacks["interruption"]>, rate: number) {
  const background: number[] = [];
  const levels: QuietLevel[] = [];
  let owner: string | null = null;
  let interrupted: string | null = null;
  let elapsed = 0;
  function analyze(input: Float32Array, rms: number) {
    const ms = input.length * 1000 / rate;
    const session = listener.session();
    const warm = background.length * ms >= 250;
    const baseline = session && warm ? [...background].sort((a, b) => a - b)[Math.floor(background.length / 2)] : 0;
    background.push(rms);
    while (background.length > Math.ceil(500 / ms)) background.shift();
    const qualifies = session && session !== interrupted && warm && !isNarrationPlaying() &&
      rms >= Math.max(MIN_QUIET_FLOOR, baseline * 10 ** (10 / 20));
    if (!qualifies || session !== owner) {
      levels.length = 0;
      elapsed = 0;
      owner = session;
    }
    if (!qualifies) return;
    levels.push(quietLevel(input, rate, rms, ms));
    elapsed += ms;
    while (elapsed - levels[0].ms >= MIN_SPEECH_MS) elapsed -= levels.shift()!.ms;
    if (elapsed >= MIN_SPEECH_MS && quietSpeech(levels)) {
      interrupted = session;
      listener.cancel();
    }
  }
  return (input: Float32Array, rms: number) => {
    // A 2048-sample callback spans 128 ms at 16 kHz. Keep multiple levels
    // in the detection window, without touching the ordinary PCM pipeline.
    const slices = Math.ceil(input.length / (rate * .060));
    if (slices <= 1) return analyze(input, rms);
    for (let part = 0; part < slices; part++) {
      const block = input.subarray(Math.floor(part * input.length / slices), Math.floor((part + 1) * input.length / slices));
      let energy = 0;
      for (let i = 0; i < block.length; i++) energy += block[i] ** 2;
      analyze(block, Math.sqrt(energy / block.length));
    }
  };
}

function toPcm16(sample: number): number {
  // Float32 can put a decoded sample just below its original integer.
  // Truncation in Int16Array would bias those samples toward silence.
  const value = Math.max(-1, Math.min(1, sample));
  return Math.round(value * (value < 0 ? 0x8000 : 0x7fff));
}

function resampleTo16kPcm16(input: Float32Array, srcRate: number, offset: number, previous: number): ArrayBuffer {
  if (srcRate === TARGET_SAMPLE_RATE) {
    const out = new Int16Array(input.length);
    for (let i = 0; i < input.length; i += 1) out[i] = toPcm16(input[i]);
    return out.buffer;
  }
  // Interpolate on one sample clock. Rounding the output length for each
  // 2048-sample block adds one extra sample every three blocks at 48 kHz.
  const first = Math.max(0, Math.floor((offset - 1) * TARGET_SAMPLE_RATE / srcRate) + 1);
  const end = Math.floor((offset + input.length - 1) * TARGET_SAMPLE_RATE / srcRate) + 1;
  const out = new Int16Array(end - first);
  for (let i = 0; i < out.length; i += 1) {
    const phase = (first + i) * srcRate - offset * TARGET_SAMPLE_RATE;
    const i0 = Math.floor(phase / TARGET_SAMPLE_RATE);
    const i1 = Math.min(input.length - 1, i0 + 1);
    const frac = (phase - i0 * TARGET_SAMPLE_RATE) / TARGET_SAMPLE_RATE;
    const left = i0 < 0 ? previous : input[i0];
    const sample = left * (1 - frac) + input[i1] * frac;
    out[i] = toPcm16(sample);
  }
  return out.buffer;
}

export function encodePcm16Wav(chunks: ArrayBuffer[], sampleRate = TARGET_SAMPLE_RATE): Blob {
  let dataBytes = 0;
  for (const c of chunks) {
    dataBytes += c.byteLength;
  }
  const header = new ArrayBuffer(44);
  const view = new DataView(header);
  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i += 1) {
      view.setUint8(offset + i, s.charCodeAt(i));
    }
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true); // PCM chunk size
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate (16kHz * 1ch * 2B)
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeStr(36, "data");
  view.setUint32(40, dataBytes, true);

  return new Blob([header, ...chunks], { type: "audio/wav" });
}

export class VoiceAudioPipeline {
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private processor: ScriptProcessorNode | null = null;
  private silentGain: GainNode | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private running = false;
  private generation = 0;
  private callbacks: AudioPipelineCallbacks;

  private pcmChunks: ArrayBuffer[] = [];
  private totalBytes = 0;
  private preRollChunks: ArrayBuffer[] = [];
  private preRollBytes = 0;
  private maxPreRollBytes = Math.round(TARGET_SAMPLE_RATE * 2 * 0.35);
  private startedAt = 0;
  private utteranceStartedAt = 0;
  private speechMs = 0;
  private lastVoiceAt = 0;
  private hasSpoken = false;
  private inSpeech = false;
  private noiseFloor = 0.008;
  private streamOnly = false;
  private continuous = false;
  private utteranceSilenceMs = DEFAULT_SILENCE_MS;
  private maxUtteranceMs = 15000;
  private autoStopSilenceMs = 1500;
  private maxDurationMs = 30000;

  constructor(callbacks: AudioPipelineCallbacks) {
    this.callbacks = callbacks;
  }

  get active(): boolean {
    return this.running;
  }

  /** ASR can end a phrase before local silence. Preserve PCM timing and any fresh partial onset. */
  rearmStreamOnset(): void {
    if (!this.running || !this.streamOnly || !this.inSpeech) return;
    this.inSpeech = false;
    this.speechMs = 0;
  }

  async start(opts?: AudioCaptureOptions): Promise<void> {
    if (this.running) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      this.callbacks.onError?.(t("Microphone recording isn't supported here."));
      return;
    }
    this.streamOnly = Boolean(opts?.streamOnly);
    this.continuous = Boolean(opts?.continuous);
    this.utteranceSilenceMs = opts?.utteranceSilenceMs ?? DEFAULT_SILENCE_MS;
    this.maxUtteranceMs = opts?.maxUtteranceMs ?? 15000;
    const preRollMs = opts?.preRollMs ?? 350;
    this.maxPreRollBytes = Math.max(0, Math.round((TARGET_SAMPLE_RATE * 2 * preRollMs) / 1000));
    this.autoStopSilenceMs = opts?.autoStopSilenceMs ?? 1500;
    this.maxDurationMs = opts?.maxDurationMs ?? 30000;
    this.pcmChunks = [];
    this.totalBytes = 0;
    this.preRollChunks = [];
    this.preRollBytes = 0;
    this.speechMs = 0;
    this.hasSpoken = false;
    this.inSpeech = false;
    this.noiseFloor = 0.008;
    this.startedAt = performance.now();
    this.utteranceStartedAt = this.startedAt;
    this.lastVoiceAt = this.startedAt;

    const gen = ++this.generation;
    let stream: MediaStream | null = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });

      if (gen !== this.generation) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }

      const ctx = new AudioContext();
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
      if (gen !== this.generation) {
        stream.getTracks().forEach((t) => t.stop());
        ctx.close().catch(() => undefined);
        return;
      }

      this.stream = stream;
      this.ctx = ctx;
      this.source = ctx.createMediaStreamSource(stream);
      this.processor = ctx.createScriptProcessor(2048, 1, 1);
      this.silentGain = ctx.createGain();
      this.silentGain.gain.value = 0;

      const srcRate = ctx.sampleRate;
      const checkQuiet = this.callbacks.interruption && quietInterrupt(this.callbacks.interruption, srcRate);
      let sampleCount = 0;
      let previousSample = 0;
      for (const track of stream.getTracks()) {
        track.addEventListener("ended", () => {
          if (gen !== this.generation) return;
          this.stop();
          this.callbacks.onError?.(t("The microphone disconnected. Turn it on again."));
        }, { once: true });
      }

      this.processor.onaudioprocess = (ev) => {
        if (!this.running || gen !== this.generation) return;
        const input = ev.inputBuffer.getChannelData(0);
        if (!input.length) return;
        let sumSq = 0;
        for (let i = 0; i < input.length; i += 1) {
          sumSq += input[i] * input[i];
        }
        const rms = Math.sqrt(sumSq / Math.max(1, input.length));
        const onsetThresh = Math.max(BASE_VAD_THRESHOLD, this.noiseFloor * 2.4);
        const holdThresh = Math.max(BASE_VAD_THRESHOLD * 0.72, onsetThresh * 0.72);
        const speaking = this.inSpeech ? rms >= holdThresh : rms >= onsetThresh;
        // A busy renderer can deliver several chunks in a burst. A wall-clock
        // gap between callbacks must not turn a pause into a second command.
        const frameDurationMs = input.length * 1000 / srcRate;
        checkQuiet?.(input, rms);
        if (!this.running || gen !== this.generation) return;
        sampleCount += input.length;
        const now = this.startedAt + sampleCount * 1000 / srcRate;

        if (!this.inSpeech && rms < onsetThresh * 1.1) {
          this.noiseFloor = Math.max(0.004, Math.min(0.032, this.noiseFloor * 0.94 + rms * 0.06));
        }

        this.callbacks.onLevel?.(Math.min(1, rms * 10), speaking || this.inSpeech);
        const pcm = resampleTo16kPcm16(input, srcRate, sampleCount - input.length, previousSample);
        previousSample = input[input.length - 1];

        if (this.streamOnly) {
          // A local onset freezes dispatch while the ASR WebSocket is busy.
          // Only the recognizer can publish a transcript.
          if (speaking) {
            this.lastVoiceAt = now;
            this.speechMs += frameDurationMs;
            if (!this.inSpeech && this.speechMs >= MIN_SPEECH_MS) {
              this.inSpeech = true;
              this.callbacks.onSpeechStart?.();
            }
          } else {
            this.speechMs = 0;
            if (now - this.lastVoiceAt >= this.utteranceSilenceMs) this.inSpeech = false;
          }
          this.callbacks.onPcmChunk?.(pcm);
          return;
        }

        if (this.continuous) {
          if (!this.inSpeech) {
            this.preRollChunks.push(pcm);
            this.preRollBytes += pcm.byteLength;
            while (this.preRollBytes > this.maxPreRollBytes && this.preRollChunks.length > 1) {
              const dropped = this.preRollChunks.shift();
              if (dropped) this.preRollBytes -= dropped.byteLength;
            }
            if (speaking) {
              this.speechMs += frameDurationMs;
              this.lastVoiceAt = now;
              if (this.speechMs >= MIN_SPEECH_MS) {
                this.inSpeech = true;
                this.hasSpoken = true;
                this.utteranceStartedAt = now;
                this.pcmChunks = this.preRollChunks.slice();
                this.totalBytes = this.preRollBytes;
                this.preRollChunks = [];
                this.preRollBytes = 0;
                this.callbacks.onSpeechStart?.();
                for (const pre of this.pcmChunks) {
                  if (!this.running || gen !== this.generation) return;
                  this.callbacks.onPcmChunk?.(pre);
                }
                if (this.callbacks.onSpeechEnd) this.pcmChunks = [];
              }
            } else {
              // Reset transient clicks/noise bursts before reaching MIN_SPEECH_MS.
              this.speechMs = 0;
            }
            return;
          }

          // Currently inside an active spoken utterance.
          if (!this.callbacks.onSpeechEnd) this.pcmChunks.push(pcm);
          this.totalBytes += pcm.byteLength;
          if (this.callbacks.onSpeechEnd && this.totalBytes > TARGET_SAMPLE_RATE * 2 * 15) {
            this.stop();
            this.callbacks.onError?.(t("Speech passed 15 seconds and was stopped. Use shorter instructions."));
            return;
          }
          this.callbacks.onPcmChunk?.(pcm);
          if (!this.running || gen !== this.generation) return;
          if (this.callbacks.onSpeechResume && this.utteranceSilenceMs > DEFAULT_SILENCE_MS) {
            // Keep the recording intact while preserving the original onset
            // detector for tasks that started during the pause. Even one
            // resumed block is enough to require a review.
            if (!speaking) {
              if (now - this.lastVoiceAt >= DEFAULT_SILENCE_MS || this.speechMs < MIN_SPEECH_MS) {
                this.speechMs = 0;
              }
            } else if (this.speechMs < MIN_SPEECH_MS) {
              if (!this.speechMs) this.callbacks.onSpeechResume();
              this.speechMs += frameDurationMs;
              if (this.speechMs >= MIN_SPEECH_MS) this.callbacks.onSpeechStart?.();
              if (!this.running || gen !== this.generation) return;
            }
          }
          if (speaking) {
            this.lastVoiceAt = now;
          }
          const silentFor = now - this.lastVoiceAt;
          const uttElapsed = now - this.utteranceStartedAt;
          const hitSilence = this.utteranceSilenceMs > 0 && silentFor >= this.utteranceSilenceMs;
          const hitMax = this.maxUtteranceMs > 0 && uttElapsed >= this.maxUtteranceMs;
          if (hitSilence || hitMax) {
            const chunks = this.pcmChunks;
            const totalBytes = this.totalBytes;
            const durationMs = Math.round((totalBytes / (TARGET_SAMPLE_RATE * 2)) * 1000);
            this.pcmChunks = [];
            this.totalBytes = 0;
            this.inSpeech = false;
            this.speechMs = 0;
            if (this.callbacks.onSpeechEnd) {
              this.callbacks.onSpeechEnd();
            } else if (chunks.length > 0 && durationMs >= MIN_VALID_AUDIO_MS) {
              const wav = encodePcm16Wav(chunks, TARGET_SAMPLE_RATE);
              this.callbacks.onUtterance?.(wav, durationMs);
            }
          }
          return;
        }

        // Legacy one-shot capture mode.
        if (speaking) {
          this.speechMs += frameDurationMs;
          this.lastVoiceAt = now;
          if (!this.hasSpoken && this.speechMs >= MIN_SPEECH_MS) {
            this.hasSpoken = true;
            this.inSpeech = true;
            this.callbacks.onSpeechStart?.();
          }
        }
        this.pcmChunks.push(pcm);
        this.totalBytes += pcm.byteLength;
        this.callbacks.onPcmChunk?.(pcm);

        const elapsed = now - this.startedAt;
        const silentFor = now - this.lastVoiceAt;
        const hitSilence =
          this.autoStopSilenceMs > 0 && this.hasSpoken && silentFor >= this.autoStopSilenceMs;
        const hitMax = this.maxDurationMs > 0 && elapsed >= this.maxDurationMs;
        if (hitSilence || hitMax) {
          const { wav, durationMs } = this.stopAndExportWav();
          this.callbacks.onAutoStop?.(wav, durationMs);
        }
      };

      this.source.connect(this.processor);
      this.processor.connect(this.silentGain);
      this.silentGain.connect(ctx.destination);
      this.running = true;
    } catch (err) {
      if (stream) {
        stream.getTracks().forEach((t) => t.stop());
      }
      this.stop();
      this.callbacks.onError?.(err instanceof DOMException && err.name === "NotAllowedError"
        ? t("allow it in your system's privacy settings, then try again.") : err instanceof Error ? err.message : String(err));
    }
  }

  stopAndExportWav(): { wav: Blob | null; durationMs: number } {
    const chunks = this.inSpeech || !this.continuous ? this.pcmChunks : [];
    const totalBytes = this.inSpeech || !this.continuous ? this.totalBytes : 0;
    const durationMs = Math.round((totalBytes / (TARGET_SAMPLE_RATE * 2)) * 1000);
    this.pcmChunks = [];
    this.totalBytes = 0;
    this.preRollChunks = [];
    this.preRollBytes = 0;
    this.inSpeech = false;
    this.stop();
    if (chunks.length === 0 || durationMs < MIN_VALID_AUDIO_MS) {
      return { wav: null, durationMs };
    }
    return { wav: encodePcm16Wav(chunks, TARGET_SAMPLE_RATE), durationMs };
  }

  stop(): void {
    this.generation += 1;
    this.running = false;
    this.pcmChunks = [];
    this.preRollChunks = [];
    this.totalBytes = this.preRollBytes = 0;
    if (this.processor) {
      try {
        this.processor.disconnect();
      } catch {
        // ignore
      }
      this.processor = null;
    }
    if (this.silentGain) {
      try {
        this.silentGain.disconnect();
      } catch {
        // ignore
      }
      this.silentGain = null;
    }
    if (this.source) {
      try {
        this.source.disconnect();
      } catch {
        // ignore
      }
      this.source = null;
    }
    if (this.ctx) {
      this.ctx.close().catch(() => undefined);
      this.ctx = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    this.callbacks.onLevel?.(0, false);
  }
}

let narrationActive = false;
let narratingUntil = 0;
let narrationSeq = 0;
let narrationStartedAt = 0;
// Keep a strong reference so Chromium/Electron does not GC the utterance before onend/onerror.
let activeUtterance: SpeechSynthesisUtterance | null = null;

export function isNarrationPlaying(): boolean {
  const now = performance.now();
  if (narrationActive) {
    if (now - narrationStartedAt > 1000 && typeof window !== "undefined" && window.speechSynthesis) {
      const synth = window.speechSynthesis;
      if (typeof synth.speaking === "boolean" && !synth.speaking && !synth.pending) {
        narrationActive = false;
        activeUtterance = null;
      }
    }
    if (narrationActive) return true;
  }
  if (narratingUntil && now >= narratingUntil) {
    narratingUntil = 0;
  }
  return narratingUntil > 0;
}

export function speakNarration(text: string, enabled: boolean): void {
  if (!enabled || !text.trim() || typeof window === "undefined" || typeof window.speechSynthesis === "undefined") return;
  try {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.rate = 1.1;
    const seq = ++narrationSeq;
    activeUtterance = utter;
    narrationActive = true;
    narrationStartedAt = performance.now();
    narratingUntil = 0;
    const finish = () => {
      if (narrationSeq !== seq) return;
      narrationActive = false;
      activeUtterance = null;
      narratingUntil = performance.now() + 350;
    };
    utter.onend = finish;
    utter.onerror = finish;
    window.speechSynthesis.speak(utter);
  } catch {
    narrationActive = false;
    activeUtterance = null;
  }
}

export function cancelNarration(): void {
  if (narrationActive) {
    narrationSeq += 1;
    narrationActive = false;
    activeUtterance = null;
    narratingUntil = performance.now() + 120;
  }
  if (typeof window === "undefined" || typeof window.speechSynthesis === "undefined") return;
  try {
    window.speechSynthesis.cancel();
  } catch {
    // ignore
  }
}
