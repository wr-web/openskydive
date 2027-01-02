<p align="center"><img src="assets/icon.png" width="128" alt=""></p>

# OpenSkydive

[![CI](https://github.com/wr-web/openskydive/actions/workflows/ci.yml/badge.svg?branch=main&style=flat-square)](https://github.com/wr-web/openskydive/actions/workflows/ci.yml) [![License](https://img.shields.io/badge/license-Apache--2.0-52C41A?style=flat-square&logo=apache&logoColor=white)](LICENSE) [![Python](https://img.shields.io/badge/python-3.10%2B-1677FF?style=flat-square&logo=python&logoColor=white)](pyproject.toml) [![Hugging Face](https://img.shields.io/badge/Hugging%20Face-Qwen4%2035B--A3B%20S2a%20v6%20CUA-722ED1?style=flat-square&logo=huggingface&logoColor=white)](https://huggingface.co/rui232/openskydive-qwen4-35b-a3b-s2a-v6-cua-lora) [![GitHub stars](https://img.shields.io/github/stars/wr-web/openskydive?style=flat-square&logo=github&color=1677FF)](https://github.com/wr-web/openskydive/stargazers)

## Download

| System | Get it | First launch |
| --- | --- | --- |
| Windows x64 | `OpenSkydive-<version>-windows-x64.msi` from [Releases](https://github.com/wr-web/openskydive/releases/latest) | Open the MSI, then start OpenSkydive from the Start menu. It needs no administrator rights. The package is unsigned, so Windows may ask you to confirm it under **More info → Run anyway**. |
| macOS 13+, Apple silicon | `OpenSkydive-<version>-macos-arm64.dmg` from [Releases](https://github.com/wr-web/openskydive/releases/latest) | Drag the app to Applications and open it. It is signed without a paid Apple account, so approve it once under **System Settings → Privacy & Security → Open Anyway**. |
| Linux, Intel Mac | [Run from source](QUICKSTART.md) | Requires Python 3.10+ and Node.js 22.12+. |

The downloads include Python and need no terminal. They do not include a model. On first launch a short guide asks for system permissions where macOS requires them, connects your API or local model, and lets you choose how much the assistant may do. **Watch a demo** runs a scripted demo on a simulated desktop without a model. The interface follows the system language, in English or Simplified Chinese, and Settings can override it. [Check a download](docs/RELEASE.md#try-a-build)

## Demo

![OpenSkydive fills in a sales sheet in an isolated browser: the user asks for the Revenue and Total formulas, and the model edits the cells one by one](assets/demo-spreadsheet.gif)

*OpenSkydive 0.1.2 completes a sales sheet in an isolated browser. DeepSeek Flash sees only screenshots. It writes four Revenue formulas and the total in 22 steps and 35 seconds. The preview is partly 3x speed. [Full 0:46 MP4 in real time](assets/demo-spreadsheet.mp4) · [Recording details](assets/README.md#spreadsheet-formulas)*

![OpenSkydive 2048 loop test: an isolated Chrome window plays 2048 while the gateway streams one key command per step](assets/demo-2048.gif)

*Earlier isolated-browser 2048 loop test: the 3B policy sends 60 arrow-key steps in a narrowed setup. [Full MP4](assets/demo-2048.mp4)*

![OpenSkydive plays 2048 in an isolated browser: the user types the task into the floating orb, the model presses one arrow key per step, and the user stops it](assets/demo-orb-2048.gif)

*OpenSkydive 0.1.2 plays 2048 in an isolated browser. DeepSeek Flash looks at each screenshot and picks the next arrow key: 54 steps in 81 seconds, score 396, stopped by the user. The preview is partly 5x speed. [Full 1:30 MP4 in real time](assets/demo-orb-2048.mp4) · [Recording details](assets/README.md#2048-with-the-floating-orb)*

OpenSkydive is a desktop assistant that can run on a personal GPU or a server shared by a small team. Give it a goal by voice or text. The desktop client shows proposals, requests confirmation, and executes approved actions. This independent, open-source alternative to Skydive has no affiliation with OpenAI.

**Development preview.** Windows has the most complete desktop support. macOS input and control matching need more testing on real devices. Linux still has gaps in input, permissions, and takeover detection. Start with the virtual desktop. **A. Turn-based inference** supports existing vision APIs and a local 4B model behind a gateway. **B. Continuous sessions** are experimental.

Run `python -m openskydive doctor` before enabling real input. On macOS,
check Screen Recording and Accessibility for the launching application.
On Linux use an X11 session with xdotool and a compatible capture tool.
Wayland is read-only even when XWayland provides a display. Restart the
client after switching display sessions. See the [platform checks](docs/ARCHITECTURE.md#5-actions-controls-and-execution).

[Quickstart](QUICKSTART.md) · [Architecture](docs/ARCHITECTURE.md) · [Routes](docs/ROUTES.md) · [Roadmap](docs/ROADMAP.md) · [Release guide](docs/RELEASE.md) · [Development guidelines](AGENTS.md)

## Choose what to test

Run commands from the repository root.

| Goal | Command | What it tests |
| --- | --- | --- |
| Check installation, UI, and action dispatch | `python -m openskydive demo` | A script operates simulated apps, files, and websites on a virtual desktop. No model calls. |
| Check whether a model can act on screenshots | Start the [local model and gateway](QUICKSTART.md), then run `npm --prefix desktop run start:virtual` | A real model operates a virtual desktop. Check the final state, unwanted actions, and when the agent stops. |

The [4B model trials](benchmarks/2026-12-16-architecture-a.json) include independent checks of the open application, annotation location, selected file, and typed text. A synthetic speech test exposed a truncated English transcript and an extra click. The [evaluation report](docs/EVALUATION.md) includes the conditions and failures. Earlier demonstration footage lacks a verifiable model trace.

On ten [virtual desktop tasks](docs/EVALUATION.md#holo-31-4b-on-vllm), [Holo 3.1 4B on local vLLM](docs/VLLM.md) completed ten with keyboard input in both Step and Continuous. Continuous with separate ASR completed six. The [earlier comparison](docs/EVALUATION.md#local-trials-of-continuous-inference-b) covers Omni, SGLang and speech options. Start with Guide and review transcripts before sending. Real desktop reliability remains unverified.

## Connect your API

OpenSkydive needs a model that can see images. The setup guide asks for it on first launch. To change it later, open **Settings** or choose **Setup guide** in the tray menu.

1. Choose your service: DeepSeek, OpenAI, Claude, Gemini, OpenRouter, Qwen or Ollama. The address, suggested model, and recommended action format are filled in (DeepSeek Flash defaults to the low-latency 1920×1080 `compact` action format).
2. Choose **Get a key**, create a key on the provider's website, and paste it.
3. Choose **Connect and continue**. The client sends one built-in picture, never your screen, and checks that the model clicks the right button. If something is wrong, it says whether the key, the credit or the model is the problem.

Ollama runs on your computer and needs no key. For any other service that accepts images, choose **Other** and enter its address. API use is billed by your provider. A ChatGPT or Claude subscription is usually separate from API credit. [Details and troubleshooting](desktop/README.md#connect-an-api)

## Configure a task

Desktop Settings has three everyday cards: **AI model**, **Voice** and **Permissions**. Pick a service, paste its key and save. The suggested model is already selected. Between tasks you can also change **Permissions** below the input box, or from the orb and tray menus. **Keyboard shortcuts** and **Advanced settings** are collapsed below.

| Mode | What you need | When to use it |
| --- | --- | --- |
| A · Cloud API | A vision endpoint (DeepSeek, OpenAI, Claude, Gemini, OpenRouter, Qwen, or OpenAI-compatible) and an API key | Lowest setup effort. Supports `compact` pixel fast-actions, tool calls, or normalized 0–1000 JSON, plus L0 local shortcuts for simple navigation/app launches and bounded arrow/scroll/annotation bursts. |
| A · Local model / Step gateway | Ollama, a local OpenAI-compatible server, or an OpenSkydive step gateway (`vLLM`, `SGLang`, `Qwen4-35B-A3B`) | Run on a personal GPU or a shared server without sending screenshots to a cloud API. |
| A · Direct API with [Codex CLI](QUICKSTART.md#try-codex-cli) | Existing CLI login and an optional model override | Experimental. Screenshots and instructions go to OpenAI. Choose an independent speech service or leave the microphone off. |
| B · Continuous stream | A gateway advertising `continuous.v1` | Experimental full-duplex mode that streams changing frames during speech. Use native audio on local Omni, streaming ASR, or keyboard only. See the [local setup](QUICKSTART.md#b-local-audiovisual-streaming-on-one-gpu). |

For voice input in A, you can enable the built-in local streaming recognizer (SenseVoice + Silero VAD, included with the client; turn on **Voice** in Settings and save, and its 240 MB model downloads once), connect a separate Whisper-compatible or streaming ASR service, use gateway ASR, or stay keyboard-only. Saying a stop phrase (such as "stop" or "暂停") halts the active task while keeping the microphone ready for the next instruction.

In B, enabling the HUD microphone also starts sending screen updates to the policy gateway, even between tasks. Stop the microphone to end this session. With independent ASR the recognizer receives the audio and the policy receives only the final text and screen observations.

Review the data destinations and execution policy before saving. Choose keyboard-only input to keep the microphone off. The [configuration matrix](docs/ROUTES.md) explains speech recognition, inference, action formats, and permissions.

Direct API and gateway routes share one desktop controller (`actions.v3` / `openskydive.model_output.v2`, with no action schema downgrade) for read-only annotations, corrections, confirmation, UIPI/focus checks, and user takeover. A `done` event reports termination. General outcome verification, automatic planning, and cross-platform control readback are on the [roadmap](docs/ROADMAP.md).

## Models and training

The desktop client and inference gateway share the canonical action protocol. The [v4 export guide](docs/V4_LOCAL.md) and [vLLM guide](docs/VLLM.md) cover serving local Omni, Qwen4, and Holo models behind the gateway. The [training notes](docs/V4_1080P_RL.md) cover supervised fine-tuning, reinforcement learning experiments, and the differences between checkpoints. See the [recording notes](assets/README.md) for the limits of the upstream demonstrations.

## Before using a real desktop

- Real input affects the foreground application. Start with Guide. Switch to Strict if you need input after checking the behavior. Models can propose additional actions after reaching the goal. Press `Ctrl/Cmd + Shift + X` to stop.
- The inference service receives screenshots and task text. Review the separate boundaries for speech, recording, external planning, and accessibility data in [Safety and privacy](docs/SAFETY.md).
- The [documentation index](docs/README.md) covers other providers, multimodal experiments, cache optimizations, and training. Each has its own validation scope.

## Development

Python 3.10+ · [Desktop client](desktop/README.md) · [Apache-2.0](LICENSE)

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

Run the [virtual model check](QUICKSTART.md) before enabling real input. Model weights and datasets have their own terms.
