// Installed only in a fresh, loopback-only headless test context.
(() => {
  const rig = window.rig = {
    sockets: [], sent: [], events: [], actions: [], interrupts: [], callbackAcks: [], mediaRequests: 0, stopped: 0,
    disconnect: () => Promise.all(rig.sockets.map(socket => new Promise(resolve => {
      if (socket.readyState === WebSocket.CLOSED) return resolve();
      socket.addEventListener("close", resolve, { once: true });
      socket.close();
    }))),
    feed(level, frames, fundamental = 0) {
      const data = new Float32Array(2048).fill(level);
      if (fundamental) {
        for (let i = 0; i < data.length; i++) {
          const angle = 2 * Math.PI * i * fundamental / 48000;
          data[i] *= (Math.cos(angle) + Math.cos(2 * angle) + Math.cos(3 * angle)) / Math.sqrt(1.5);
        }
      }
      for (let i = 0; i < frames; i++) {
        rig.callbackStart = performance.now();
        rig.processor.onaudioprocess({ inputBuffer: { getChannelData: () => data } });
      }
    },
    async replayPcm(encoded, file = false, onset = false) {
      // Follow the capture clock, including block boundaries that split
      // a 16 kHz sample triplet. Only the last block may need zero padding.
      const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
      const samples = new DataView(bytes.buffer);
      const count = bytes.length / 2 * 3;
      const socket = rig.audio;
      const finals = [];
      let error = "", flushed = false, sent = 0, exact = true;
      if (!file && !onset) socket.addEventListener("message", event => {
        const packet = JSON.parse(event.data);
        if (packet.type === "final") finals.push({ text: packet.text.trim(), at: performance.now() });
        if (packet.type === "flushed") flushed = true;
        if (packet.type === "error") error = packet.code || "recognizer";
      });
      rig.checkPcm = buffer => {
        for (const value of new Uint8Array(buffer)) {
          if (value !== (bytes[sent] ?? 0)) exact = false;
          sent++;
        }
      };
      const wait = ms => new Promise(resolve => setTimeout(resolve, Math.max(0, ms)));
      const start = performance.now();
      const previous = rig.sent.length;
      let detectedAt = null;
      for (let offset = 0; offset < count; offset += 2048) {
        const data = new Float32Array(2048);
        for (let i = 0; i < data.length && offset + i < count; i++) {
          const sample = samples.getInt16(Math.floor((offset + i) / 3) * 2, true);
          data[i] = sample / (sample < 0 ? 32768 : 32767);
        }
        await wait(start + (offset + data.length) / 48 - performance.now());
        if ((!file && socket.readyState !== WebSocket.OPEN) || !rig.processor.onaudioprocess) break;
        rig.callbackStart = performance.now();
        rig.processor.onaudioprocess({ inputBuffer: { getChannelData: () => data } });
        if (onset && detectedAt === null && rig.sent.length !== previous) detectedAt = offset + data.length;
      }
      const end = performance.now();
      rig.checkPcm = null;
      if (onset) return {
        sample: detectedAt, replay_ms: Math.round(end - start),
        pcm_matches: exact && sent >= bytes.length && sent - bytes.length < 2 * 683,
        messages: rig.sent.slice(previous),
      };
      if (file) {
        // The silence endpoint can already have uploaded a WAV. Stop once,
        // let the normal queue drain and measure the actual HTTP response.
        if (document.querySelector(".mic-btn.recording")) rig.toggle();
        const paint = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        await paint();
        const busy = () => document.querySelector(".mic-btn.recording, .mic-btn.busy");
        while (busy() && performance.now() < end + 30000) await wait(20);
        await paint();
        const timings = performance.getEntriesByType("resource").filter(r =>
          new URL(r.name).pathname === "/api/audio/transcribe" && r.startTime >= start);
        const request = timings.length === 1 ? timings[0] : null;
        return {
          replay_ms: Math.round(end - start),
          error: busy() ? "timeout" : "",
          final_offset_ms: request ? Math.round(request.responseEnd - end) : null,
          request_ms: request ? Math.round(request.responseEnd - request.startTime) : null,
        };
      }
      if (socket.readyState === WebSocket.OPEN) rig.toggle();
      // Give the HUD its full six-second draft recovery window before the fixture times out.
      while (socket.readyState !== WebSocket.CLOSED && performance.now() < end + 7500) await wait(10);
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const draft = document.querySelector(".pill-input").value;
      return {
        finals: finals.length, flushed, error,
        draft_matches: finals.length === 1 && Boolean(draft) && draft === finals[0].text,
        pcm_matches: exact && sent >= bytes.length && sent - bytes.length < 2 * 683,
        replay_ms: Math.round(end - start),
        final_offset_ms: finals.length === 1 ? Math.round(finals[0].at - end) : null,
      };
    },
  };
  const noop = () => () => {};
  const daemonWs = location.origin.replace(/^http/, "ws") + "/ws";
  window.skydiveShell = {
    getConfig: async () => ({
      daemonHttp: location.origin, daemonWs, runMode: "demo", platform: "web", alwaysOnTop: true, shareHud: false,
    }),
    onFocusInput: noop, onToggleInput: noop, onTogglePauseResume: noop,
    onToggleRecording: callback => { rig.toggleRecording = callback; return noop(); },
    onToggleVoice: callback => { rig.toggle = callback; return noop(); },
    onEmergencyStop: callback => { rig.stop = callback; return noop(); },
    onPinChanged: noop, setOrbLayout: noop, releaseFocus: noop, pushOverlay: noop,
  };
  Object.defineProperty(navigator, "mediaDevices", { value: {
    async getUserMedia() {
      rig.mediaRequests++;
      if (rig.deny) throw new DOMException("Fixture denied microphone access", "NotAllowedError");
      const track = { stop: () => rig.stopped++, addEventListener: noop };
      return { getTracks: () => [track] };
    },
  } });
  const node = () => ({ gain: {}, connect() {}, disconnect() {} });
  window.AudioContext = class {
    sampleRate = 48000;
    createMediaStreamSource = node;
    createGain = node;
    createScriptProcessor() { return rig.processor = node(); }
    async close() {}
  };
  // Observe production messages. Never synthesize a daemon reply.
  window.WebSocket = class extends WebSocket {
    constructor(url, ...args) {
      if (![daemonWs, daemonWs + "/audio"].includes(String(url).split("?")[0])) {
        throw new Error("Unexpected socket destination");
      }
      super(url, ...args);
      if (String(url).split("?")[0] === daemonWs + "/audio") rig.audio = this;
      rig.sockets.push(this);
      this.addEventListener("message", event => {
        if (typeof event.data !== "string") return;
        const incoming = JSON.parse(event.data).event;
        if (!incoming) return;
        rig.events.push(incoming.type);
        if (incoming.type === "action") rig.actions.push(incoming.data.action.type);
        if (incoming.type === "stop_requested" && incoming.data.reason === "speech_onset") {
          const now = performance.now();
          rig.interrupts.push(now - rig.onset);
          rig.callbackAcks.push(now - rig.detectingCallback);
        }
      });
    }
    send(data) {
      if (rig.checkPcm && this === rig.audio && data instanceof ArrayBuffer) rig.checkPcm(data);
      if (typeof data === "string") {
        const msg = JSON.parse(data);
        if (msg.type === "speech_interrupt") {
          rig.detectingCallback = rig.callbackStart;
          rig.onset = performance.now();
        }
        if (["task", "confirm", "message", "speech_interrupt"].includes(msg.type)) rig.sent.push(msg.type);
      }
      super.send(data);
    }
  };
})();
