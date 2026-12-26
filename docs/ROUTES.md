# Routes and configuration

This guide describes the available connections and compatibility behavior. See the [architecture](ARCHITECTURE.md) for the boundary between drivers.

## Choose a driver and preset

In desktop **Settings** and first-run **Welcome**, choose **Cloud service (Recommended)** (Architecture A cloud providers with automatic offline SenseVoice voice) or **Run on this computer** (one-click **Live audio & screen** for Architecture B `continuous` at `ws://127.0.0.1:17880/gateway/v1/ws` with `native` voice, or **Local model (Ollama)** for Architecture A). Both views keep a single Voice toggle, three plain-language permission levels and a quiet same-page data destination line. Settings also has collapsed **Keyboard shortcuts** and **Advanced settings** (no preset name is stored). Developer presets (`Codex CLI`, `Scripted demo`, `Step gateway`, `Qwen4`), custom gateway/local API endpoints, output formats, voice details, and execution toggles live under **Advanced settings**. The `permissive` and `off` policies are chosen under **Advanced settings**, and the main page still says when one is active. Switching options edits a draft only. It does not test a service, start capture, download models, or deploy a server. Saving a changed checkable Direct connection (excluding Codex CLI, Mock, and gateways) first checks the model list and sends the built-in check picture to that service. If that check fails, Settings offers an explicit **Save without checking** option. Saving after turning on offline voice downloads its model if it is missing. Keys stay bound to their saved endpoints, and changing routes clears mismatched keys in the draft. Review the destinations and permissions, save the settings, then reopen the microphone.

| Preset | Configuration | Data flow | Effective settings |
| --- | --- | --- | --- |
| A · Direct API | Protocol, vision API URL, model, optional key, and output format if supported | Keyboard or final transcript → L0 or an image and text request → client | Empty `gateway_url`. The existing direct provider remains the default. [An on-demand check](#direct-protocol-checks) tries the selected model with a built-in picture. |
| A · Step gateway | Gateway URL and optional token. Configure inference and encoding on the server. | Text or final transcript → on-demand frame → gateway inference → client | `gateway_profile=step` disables continuous frame delivery. Explicit loopback Step supports a negotiated 1920-pixel width. Remote frames retain a 1280-pixel ceiling. Stop if a required capability is missing. |
| A · Qwen4 gateway | Qwen4-35B-A3B gateway (provider `qwen4`, SGLang 1.0.1 / FP8) with optional 720p/1080p frame request, disabled thinking by default and capability probe. | Same as A Step; external STT fallback unless the gateway advertises CrossLink native audio. | `gateway_profile=qwen4` pins the Qwen4 adapter as a step profile. `gateway_frame_width` is `0` (auto), `1280` or `1920`; negotiated `max_frame_width` still caps frames. See [Qwen4 client preset](QWEN4_CLIENT.md). |
| B · Continuous (experimental) | A gateway advertising continuous visual input. Select an explicit voice destination. | Screen updates during listening and inference. One complete instruction permits proposal generation. | `gateway_profile=continuous`. Use `off` for keyboard, `native` for incremental PCM, `gateway` for streaming ASR at the policy gateway or `stream` for a separate ASR server. `auto` leaves the microphone off. |

Both drivers expose visual isolation, a step limit, takeover protection and execution policy. L0 requires text. Vision-only mode disables L0 and control assistance. After a stop, reopen the microphone to accept new speech.

Legacy settings import, whole-clip WAV task submission, `browser_form_checks`, Notepad dictation/edit macros, pre-model/post-model UIA and single-state L0 shortcuts, and superseded overlays, tiering, and local worker paths were removed from the live runtime (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)). Pre-input L0 shortcuts fall back to the vision model only when they fail before any input is written, and never expand compound macros. Old config keys from retired routes remain readable and ignored on load.

### Direct protocol checks

The desktop offers named services that fill in the existing provider, address,
model and output fields. The service name is not saved. **Other** exposes the
protocol and address. See [the services and messages](../desktop/README.md#connect-an-api).

A check starts only when the user asks for it and reaches the selected endpoint
only. `POST /api/provider/test` requests the model list. The desktop then calls
`POST /api/provider/try`, which sends [one drawn picture](../openskydive/providers/check.py)
through the adapter that tasks use and expects a click on its button. The result
is a category such as `key`, `credit` or `model`, never the provider's own text.
The start of that text goes to the [local log](../desktop/README.md#connect-an-api) with credentials masked.
Neither call saves settings, captures the screen or executes the proposal. A saved
key is used only for its saved address. The web console requests the list only.

The desktop compares the draft to the model list locally. Changing a
model ID or output format does not start inference. The catalog can expose
[OpenRouter input modalities and supported parameters](https://openrouter.ai/docs/guides/overview/models)
or [Gemini generation methods](https://ai.google.dev/api/models).
Report missing declarations as unknown. An ID can be absent from one page of
a longer list. Neither those hints nor a matching ID prove that a screenshot,
a tool call or a schema will work. A passed picture check covers one easy target
and says nothing about accuracy on real applications.

The OpenAI-compatible adapter repeats a rejected tool request once with
`reasoning_effort=none` if the error names that field or the host is
`api.openai.com`, and remembers it for the endpoint. If that also fails, it
requests JSON without tools. Claude and Gemini requests allow at least 8192 output
tokens because reasoning counts towards the limit. OpenRouter gets the same limit,
because it [reserves the cost of the longest allowed answer](https://openrouter.ai/docs/api/reference/limits)
and refuses a request the balance cannot cover.

Gemini proposals use its [0 to 1000 scale](https://ai.google.dev/gemini-api/docs/image-understanding)
and are converted to pixels in the adapter after the whole answer arrives.
The OpenRouter preset asks for JSON on the same scale. Tool calls would have to
[return each model's reasoning records](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)
on the next step, which this adapter does not keep.

The [loopback protocol tests](../tests/test_provider_switching.py) exercise
OpenAI-compatible, DeepSeek, Anthropic and Gemini catalogs. The
[check tests](../tests/test_model_check.py) cover each failure category. Separate
[generation tests](../tests/test_provider_fixes.py) and
[execution tests](../tests/test_direct_api_execution.py) enforce complete
visible-reply validation before proposing input (strict UTF-8 and JSON,
ordinary JSON permitting omitted finish metadata or `index`, SSE streams
requiring a valid finish or `[DONE]` for OpenAI-compatible, `end_turn`
plus `message_stop` for Anthropic, and `STOP` for Gemini streams and
streamed arrays). Truncated valid-looking prefixes never execute, and
format repair remains bounded. Redirects and failed responses are
rejected before reading proposals. Active Direct output formats remain
`tools`, `compact`, `normalized`, `norm1000`, and `pixel` even for a
Flash model after retiring the old overlay. The
[tool tests](../tests/test_openai_tool_client.py) also check optional
field negotiation and history. Codex uses its own
[initialization and response tests](../tests/test_codex_provider.py).
Keep legacy transports available pending validation with each deployment.

### Direct Codex CLI (experimental)

Choose A → Direct API → Codex CLI. The CLI must already be on PATH and signed in. OpenSkydive starts the [App Server](https://developers.openai.com/codex/app-server/) over private stdio after saving this connection or starting its daemon. Editing the draft does not launch a process. A task sends instructions, enabled memories, execution history and screenshots to OpenAI through the CLI login. Assisted requests can include the active window title. User and system configuration of the installed CLI is part of the trust boundary.

Leave the model empty for the CLI default. Fast is off. Enabling it requests priority service and selects `gpt-6.3-astra` only if the model field is empty. The client checks the account's catalog and the server's reply. Unsupported settings fail without a second provider. Fast can increase usage. Select `off`, `whisper` or `stream` explicitly for voice. Codex cannot receive microphone audio. A dormant ASR URL with `auto` does not start transcription.

The provider skips HTTP discovery, direct API keys, external refinement and the model monitor. Client-side checks remain active. Leave this route by selecting a different protocol or gateway. Restore its credentials on save. Switching away clears the Fast preference.

### Input choices for A

| Input | `voice_input` | Direct | Step gateway | First audio recipient |
| --- | --- | --- | --- | --- |
| Keyboard only | `off` | Yes | Yes | None. The microphone is disabled and saved transcription settings are preserved. |
| Transcription on the vision API | `shared` | OpenAI-compatible | No | The vision API's transcription endpoint. The service must support transcription. |
| Independent Whisper-compatible service | `whisper` | Yes | Yes | A separate local or remote endpoint with its own model and optional key. |
| Independent streaming ASR | `stream` | Yes | Yes | Desktop HUD → the OpenSkydive speech service at `stt_base_url` with its own optional key. Only final text reaches the planner. A failed stream stops recording. Manual stop waits for `flushed` up to `STREAM_FLUSH_MS` (6000 ms), permits auto-send only within `STREAM_AUTO_SEND_MS` (2500 ms), and keeps later finals as editable drafts. Spoken answers, scoped voice stops and speech interruptions on A Step bind to the session, connection revision and task revision. See [Step speech ownership and legacy clients](decisions/2026-12-27-bind-step-speech-to-task-revisions.md). |
| Gateway ASR | `gateway` | No | Yes | The same gateway. The HUD checks for streaming support and can use file transcription. If STT is off, type or explicitly select another input. |

**Configuration.** [Desktop presets](../desktop/src/shared/connection.ts) generate connection fields. The [daemon resolver](../openskydive/routing.py) derives the effective `connection`. The settings file omits the preset name, architecture name, and connection revision. Both sides run the same [connection cases](../tests/connection_cases.json). When direct `base_url` is blank, `voiceRoute()` returns `unavailable` for `shared`. Whole-clip WAV task submission is retired (see [the retirement ADR](decisions/2026-12-26-retire-legacy-routes-and-modules.md)).

**Local ASR.** In A Direct or A Step, turn on **Voice**. In B Continuous, choose **This computer (offline)** under **Advanced settings → Voice input**. Either sets `stream`, `http://127.0.0.1:17881` and no transcription key. Existing matching profiles also start automatically. The daemon reuses a compatible service or runs its own CPU recognizer. Other URLs, keyed services, dormant settings and file transcription remain externally managed. The engine ships with the client. Its model downloads once, when the user saves a newly enabled Voice switch or selects **Download voice pack** in Settings or the HUD. DeepSeek has no transcription service, so the desktop offers this route in place of `shared` at its official address. See the [setup and rollback steps](../QUICKSTART.md#independent-streaming-asr-for-either-a-preset).

**Legacy `auto` input.** Direct Codex leaves audio off. Otherwise a configured transcription URL selects the independent service. A gateway with a separate STT key but no STT URL disables speech until the user chooses a destination. Other gateway connections use gateway ASR. Without a gateway, OpenAI-compatible providers default to shared transcription and other protocols disable speech. B leaves these preferences dormant. Check the actual destination when returning to A.

**CLI.** The `run`, `serve`, and `daemon` commands accept `--profile step`, `--profile qwen4`, and `--profile continuous` as per-run overrides. B profiles require a gateway. Step profiles are incompatible with `--realtime`. Setting a gateway URL alone does not migrate an existing profile.

For local faster-whisper, setting the file language to `zh` enables
[Mandarin desktop vocabulary](DECISIONS.md#d171--2026-12-23--scope-local-mandarin-vocabulary-to-sustained-speech)
on sustained commands. Short interjections retain the previous hint.
Leave the language empty for automatic detection. Verify names and
dictated values before approval.

**Web console.** The preset selector at `/` follows the daemon's routing decision. A supports recording, canceling, and submitting a single clip. B accepts keyboard input in the console. Use the desktop HUD for native speech and streaming recognition on either architecture.

Every gateway preset requires a running personal or team gateway. Check which transcription and inference providers the gateway uses to determine whether data leaves the device. A connection test checks the handshake. Test image acceptance, audio support, and valid actions separately.

### Continuous stream and independent ASR

The [local setup](../QUICKSTART.md#b-local-audiovisual-streaming-on-one-gpu) runs the policy at `127.0.0.1:17880` and an optional CPU speech service at `127.0.0.1:17881`. Use **Test** to check the policy handshake, then check the streaming recognizer if selected. Tests open empty sessions without desktop or microphone data. They cannot measure accuracy.

| Continuous input | First audio recipient | Required capabilities |
| --- | --- | --- |
| `off` or `auto` | None | Policy advertises `live_vision`. |
| `native` | Policy gateway over the existing media session | The same adapter advertises `live_vision`, `audio` and `incremental_audio`. Local Omni requires a prefix-capable KV mode. |
| `gateway` | Streaming recognition endpoint at the policy gateway with `gateway_token` | Requires streaming STT and a visual policy. File-only STT cannot satisfy this input. |
| `stream` | Separate OpenSkydive streaming endpoint at `stt_base_url` with `stt_api_key` | A visual policy, plus a separate endpoint advertising mono 16 kHz speech. Use the service root URL. |

All four options keep the same video session. Change only the voice input for a model without audio. The daemon refuses native audio if the policy lacks support. It never diverts PCM to ASR or a hosted service. Selecting a new input requires stopping capture and explicitly saving the new destination. `--stt-only` exposes the speech and health endpoints with no planner. Choose SenseVoice or Paraformer for streaming. File transcription remains a separate A input.

### Realtime compatibility and rollback

With `OPENAI_API_KEY` set in the gateway environment, an example configuration is

```bash
python -m openskydive gateway --provider openai --base-url https://api.openai.com/v1 --model gpt-realtime --host 127.0.0.1 --port 18780 --stt-backend off
```

Select Realtime compatibility on the client and enter `127.0.0.1:18780`. This uses an external service and may incur charges. Stop if native mode is unsupported. Do not switch models automatically. [Realtime conversations](https://developers.openai.com/api/docs/guides/realtime-conversations) and [transcription-only sessions](https://developers.openai.com/api/docs/guides/realtime-transcription) have different events. A transcription session returning partial and final text replaces only the speech recognizer. Legacy `whisper-1` settings remain readable. Check [file transcription model availability and retirement dates](https://developers.openai.com/api/docs/guides/speech-to-text) before using the hosted endpoint.

Advanced routes retain `auto`, `realtime`, and `low-latency`. The retired `local-realtime` adapter and `native-realtime` preset were removed on 2026-12-26. The ordinary `realtime` profile can select a turn-based model. Legacy PCM input requires `voice_input=auto`, a `realtime` profile, and an explicit report from the gateway that STT is off. To roll back, select the previous preset or route and save it. Recheck credentials after changing endpoints. Self-hosted Omni remains experimental and shares the desktop execution path.

## Provider roles

| Role | Criteria |
| --- | --- |
| Baseline | The reference deployment in the quickstart, covered by regular regression tests. |
| Compatible | Keep existing settings readable and support fixes and migration. New features use shared interfaces. |
| Experimental | Off the default path. Document the hypothesis, how to disable it, and the criteria for promotion. |
| Test | Restricted to the designated test environment. Report results separately. |

The first column below matches [PROVIDER_DEFAULTS](../openskydive/config.py). One provider can serve several roles. Verify each capability independently.

| Provider | Role | Implementation and boundaries |
| --- | --- | --- |
| `sglang` | Baseline | [Vision adapter](../openskydive/gateway/sglang_realtime.py) with Qwen3-VL-4B. Start with step requests using images and text. For the merged [Holo 4B policy](VLLM.md#sglang-with-separate-asr-on-windows), explicitly select `--sglang-format holo` on loopback. Only this SGLang format supports B Continuous with separate ASR. |
| `openai` | Compatible | The [HTTP adapter](../openskydive/providers/openai_compat.py) supports images and text, SSE, tools, pixel JSON, normalized JSON objects, and normalized JSON Schema. Text-only endpoints are candidates for future text planning. A model list cannot establish vision support. |
| `codex` | Experimental | [Direct CLI adapter](../openskydive/providers/codex.py) for A. One structured response per observation, with inclusive 0–1000 coordinates. [Account, media and rollback](#direct-codex-cli-experimental). |
| `anthropic` | Compatible | Keep the [Messages adapter](../openskydive/providers/anthropic.py) for vision planning. Register by capability and share the executor. |
| `gemini` | Compatible | Keep the [vision adapter](../openskydive/providers/gemini.py). Gemini Live and OpenAI Realtime are separate native audio experiments. |
| `deepseek` | Experimental | The desktop DeepSeek preset defaults to `compact` (1920×1080 screenshot pixels) with `deepseek-flash`; `normalized` JSON objects and `tools` remain available under Advanced. A's [direct Flash trial](../QUICKSTART.md#test-deepseek-flash-with-the-direct-api) uses the OpenAI-compatible adapter with screenshots and normalized JSON objects. The [legacy gateway adapter](../openskydive/gateway/deepseek_realtime.py) requires images with every request. Use a vision-capable endpoint with keyboard input or separate ASR. See [D131](DECISIONS.md#d131--2026-12-23--require-vision-on-the-legacy-deepseek-desktop-adapter). |
| `local-omni` | Experimental | [Local Transformers](../openskydive/gateway/local_omni.py) supports step and continuous visual and speech prefill. Use JSON v2 on the original Thinker or [Compact v4 on a merged Compact v2 Thinker](../QUICKSTART.md#try-the-1080p-compact-policy). A [fully merged export](V4_LOCAL.md) also supports single-frame v4 inference. |
| `qwen-stream` | Experimental | [Local PyTorch vision streaming](QWEN_STREAM.md) supports continuous video with text from keyboard or streaming ASR. It never requests a raw audio channel. A local LoRA directory is optional. Treat [Holo 4B](QWEN_STREAM.md#evaluate-the-holo-4b-adapter) as a pointing experiment. |
| `tlive-omni` | Experimental | [Local TLive-Omni-9B](../openskydive/gateway/tlive_omni.py) serves a v2 compact S2/S2b/S3 checkpoint (`--adapter` via `GatewayAdapterOptions` or `OPENSKYDIVE_TLIVE_CHECKPOINT`, plus `--no-4bit` and `--image-max-pixels`) with one norm1000 action per turn and forwards `user_messages`. Supports step and continuous (`live_vision`) sessions; no raw audio channel (pair with streaming ASR). |
| `qwen4` | Experimental | [Qwen4-35B-A3B gateway integration](QWEN4_INTEGRATION.md) via an OpenAI-compatible loopback server; SGLang 1.0.1 with `--trust-remote-code --reasoning-parser qwen4` is verified (vLLM 0.35.0 native Qwen4 is not usable). Sends image-first messages with thinking disabled by default and parses compact_v2, JSON and action_tokens up to 3 actions with one optional response-level confidence scalar. No raw audio, MTP3 decoder or calibrated confidence head is advertised. |
| `vllm` | Experimental | [Holo 3.1 4B](VLLM.md) on loopback vLLM serves Step or Continuous. Send one image per inference and type a command or choose separate ASR. No audio channel. |
| `mock` | Test | The [scripted planner](../openskydive/providers/mock.py) tests the virtual desktop and protocol. Never use it as a silent fallback after model failure. |

**vLLM.** Use `--provider vllm --base-url http://127.0.0.1:8000/v1` for the Holo visual worker.

**Entry points.** New `Settings` default to `provider=openai`, `monitor="off"`, and `grounding_anchor=False`. With no `gateway_url`, [the factory](../openskydive/providers/factory.py) returns the direct provider directly. A gateway connection uses [GatewayClient](../openskydive/client/) and [AdapterRegistry](../openskydive/gateway/adapters.py) configured via `GatewayAdapterOptions` without mutating `os.environ`. Explicit direct CLI options can override a saved gateway.

**Failure handling.** Explicit `step` pins the first compatible adapter. Legacy `auto` may use `sglang-fallback` [before the first action if no audio has been delivered and the error is retryable](../openskydive/gateway/server.py). It needs a separate endpoint and its own key. Low confidence, incorrect targets, and task completion require explicit handoff or verification in the controller. The monitor does not provide an independent planner.

## Speech sources and processing locations

| Input | Current destination | Support and limits |
| --- | --- | --- |
| Keyboard | [HUD](../desktop/src/hud/HudApp.tsx) → daemon → engine | Baseline. Works without PCM. |
| SenseVoice + Silero | `/ws/audio` → `/gateway/v1/audio/stream` → gateway CPU | Optional baseline. The `auto` backend selects it only if its model is already downloaded. Local only when the gateway runs on the same device. For a team gateway, transcribe on the device or obtain consent to send audio off-device. |
| Paraformer or local faster-whisper | [GatewaySTT](../openskydive/gateway/stt.py) supports streaming Paraformer and whole-clip faster-whisper. | Compatible. The recognizer can change independently of the vision planner. |
| Hosted Whisper or compatible STT | The [daemon](../openskydive/server.py) handles `/api/audio/transcribe` via a separate endpoint or proxies to `/gateway/v1/audio/transcriptions`. | Compatible with explicit selection. Configure credentials and data flows independently. A configured STT URL can make `auto` select a remote service. |
| Local Omni native audio | [Local Omni](../openskydive/gateway/local_omni.py) receives incremental PCM over B `continuous` sessions. | Experimental. Audio arrives over the session WebSocket alongside continuous frames. |
| OpenAI Realtime or Gemini Live | A connected [session adapter](../openskydive/gateway/adapters.py) can forward chunks to a [remote realtime service](../openskydive/providers/realtime.py). | Experimental. Requires remote-service authorization. The relationship between model consumption and actions is unverified. |

**Source and payload.** [AgentEngine](../openskydive/agent.py) preserves `source=voice`. A final transcript does not request native audio capability. The HUD and console send each recording to one recipient.

**Where waiting occurs.** A and Realtime compatibility create a task-bound session. Continuous stream negotiates an empty session and sends frames immediately on authorized activation. Native speech can refresh the multimodal prefix before the endpoint. In both architectures ASR partials update captions or trigger emergency stop. Final transcripts can start tasks or wait for user review. Only a complete goal can request a proposal.

**Prototype references.** [Full-duplex vLLM-Omni](https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/full_duplex_api/) requires a model plugin and `session_mode: duplex`. The current local vLLM path uses ordinary HTTP requests. [MiniCPM-o](https://github.com/OpenBMB/MiniCPM-o-Demo/blob/main/docs-app/content/docs/en/architecture/duplex.md) alternates `streaming_prefill` and `streaming_generate` with audiovisual input grouped by second. Measure the delay from the model's minimum processing unit separately from client chunk size. These references guide interface experiments without selecting a training base or adding a product entry point.

**Offline training data.** The [desktop description and speech commands](../training/video_pipeline/README.md#descriptions-and-speech)
run independently of the live drivers. Description rules run locally.
An explicitly chosen Qwen-VL directory enables local inference. Speech
planning writes files only. Rendering can import supplied WAVs or send the
selected text, voice and model to an explicit loopback speech service.
The operator must verify the service itself stays local. The preview
does not record a microphone or transmit a screenshot.

## Caching and streaming

| Path | Current reuse | What to check |
| --- | --- | --- |
| SGLang + Qwen3-VL | The [adapter](../openskydive/gateway/sglang_realtime.py) resolves auto to single for compact + norm1000. The baseline explicitly uses single with the current image and text history. | Stateful mode appends older messages. A multimodal prefix miss repeats prefill. Server radix caching is a separate setting. |
| vLLM + Omni | The [HTTP request builder](../openskydive/providers/openai_compat.py) can rebuild a prefix. The server determines actual automatic prefix cache hits. | `l2_kv_mode` is separate from SGLang's settings. Measure prefill tokens and recomputation. |
| vLLM or SGLang + Holo | [Visual gateway](../openskydive/gateway/holo_visual.py) sends the same image first within a salted session. Continuous warms changed frames before the final text. | The first foreground request reports actual cached prompt tokens when available. No cross-frame rolling KV or raw audio. |
| Local Omni | A supports prefix and session KV, budget-triggered rebuilds and optional hybrid sliding-window attention. B matches the current image pair and PCM by digest. | B uses visual KV and speech embeddings with a bounded pending frame. Prefix mode can reuse complete, unchanged audio windows on supported layouts. Stateful mode re-encodes the full growing waveform. The optional wide CUDA decoder is independent of window size. |
| qwen-stream | The [encoder and cache](../openskydive/gateway/qwen_stream.py) keep only the latest pending frame, reuse identical images, and fully re-encode changed images. Model and grid constrain prefill. | Encoding and decisions run serially on the same GPU. A new frame cannot enter a Transformer forward pass already in progress. |
| Direct API | Server-side caching may be available. The client observes usage and responses. | Do not promise KV control, native audio, or continuous video. |

`--realtime` can enable continuous frames and temporal context, subject to negotiation. Test SSE output, early action parsing, background frame receipt, next-frame pre-encoding, and mid-decode visual updates independently. The [CLI](../openskydive/cli.py) still maps some unsupported SGLang KV values to single. During migration, validate and report effective settings instead of silently rewriting them.

## Formats, controls, and migration

| Direct OpenAI-compatible output | Model coordinates | Response contract |
| --- | --- | --- |
| Tool calling | Integers 0–1000 | One complete tool call is required. Tool arguments and JSON content returned under the tool prompt share one coordinate system. If the service rejects tools, a new pixel JSON request can be sent to the same endpoint. |
| `openai_json_format=compact` | Screenshot pixels | One compact fast-action per turn (plus bounded homogeneous navigation/annotation bursts). Default for DeepSeek Flash. |
| `openai_json_format=normalized` | Integers 0–1000 | One complete action in a JSON object. Requires `json_object` support. |
| `openai_json_format=norm1000` | Integers 0–1000 | One complete action validated against the selected JSON Schema. Requires `json_schema` support. |
| `openai_json_format=pixel` | Pixels of the supplied image | Existing pixel JSON clients keep their original units. |


Tool calling takes precedence over the JSON format setting. The official Flash tool adapter ignores short accompanying prose only for an explicit tool-call finish with a single valid call. Ambiguous proposals are discarded before execution. Other endpoints retain strict mixed-response rejection. Use the declared units for every response. The adapter maps normalized endpoints directly to the requested screen size. The step gateway also encodes the result for the wire.

For normalized JSON objects, a malformed response can cost one additional inference per task. See [long turns and literal directions](ARCHITECTURE.md#long-turns-and-literal-directions). The adapter never chooses an action from a rejected batch. The `model_format` event records the failure class without storing the raw reply. Model decoders tolerate minor formatting differences at the adapter boundary while wire validators remain strictly bounded to integer `norm1000` (`0..1000`).

A step gateway can use Compact, JSON, or another existing model adapter. Compact is a model-side action language. The prompt, decoder constraints, and parser must agree. Test a base model before deciding whether fine-tuning is necessary. The gateway and client exchange `actions.v2`. No output format grants permission to change the execution policy.

| Existing option or module | Destination | Conditions for retention |
| --- | --- | --- |
| Compact, JSON, UI-TARS, tool calls | Model codecs at the gateway | Equivalent intent must yield the same canonical action, types, bounds, termination, and errors. |
| `vision_only`, `local_fast_commands`, `grounding_anchor` | Observation permissions and task control | Vision-only mode excludes hidden state and shortcuts. Local control assistance can bind uniquely hit buttons and reobserve a pre-dispatch conflict once. |
| `share_controls` | [Windows foreground hints](ARCHITECTURE.md#5-actions-controls-and-execution) | Off by default. Direct, Step and Continuous can receive up to 48 filtered role, name and center hints on a requested frame. Independent of local binding and native clicks. Save a new action destination before enabling it. Changing the recipient or selecting vision-only clears consent. |
| `windows_uia_actions` | [Windows control assistance](../QUICKSTART.md#windows-control-assistance) | Off by default. A verified single left click on a matching foreground control may use a native pattern after policy checks. Requires A, control assistance, and input permission. |
| `grounder_base_url`, separate grounding heads | [Grounding interface](../openskydive/grounding.py) and optional refinement | Reuse the primary service first. Document the memory cost, privacy implications, and gains of a separate backbone. |
| `provider`, `gateway_url`, `gateway_profile`, `OPENSKYDIVE_*` | Connection and server engine configuration | Read legacy values, show the resolved route, and migrate explicitly. Flag conflicts and keep keys bound to their endpoints. |
| `policy`, monitor, takeover, `record_trajectory` | Client execution and audit | External inference cannot change these controls. Recording requires separate authorization. Preserve stricter settings during migration. |

Retire an entry point only after a replacement exists, compatibility tests pass, migration instructions are available, and a rollback point remains. Do not assign new default roles to legacy entry points.
