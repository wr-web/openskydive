# OpenSkydive documentation

A provides turn-based inference. B is an independent experiment in continuous sessions. For current behavior, use reproducible tests and the implementation. For planned behavior, use the latest applicable architecture decision.

## Find a guide

| Question | Where to look |
| --- | --- |
| How do I try a real model? | [Quickstart](../QUICKSTART.md) · [Desktop launch modes](../desktop/README.md) |
| What are the development rules? | [AGENTS.md](../AGENTS.md) · [Claude entry point](../CLAUDE.md) · [Decisions](decisions/README.md) · [Windows UI & release gates](decisions/2026-12-26-gate-windows-packaging-on-complete-ui-suites.md) · [Step speech revisions](decisions/2026-12-27-bind-step-speech-to-task-revisions.md) |
| Which component owns each step and when does control return to the user? | [Architecture v1](ARCHITECTURE.md) |
| How do models emit actions and clients normalize them (including MTP and confidence)? | [Action protocols](protocols/README.md) · [Model output v2](protocols/model-output-v2.md) · [Client compatibility v2](protocols/client-compat-v2.md) · [v1 (frozen)](protocols/model-output-v1.md) |
| How do presets, speech, caches, model providers, and action formats fit together? | [Routes and compatibility](ROUTES.md) |
| What leaves the device and what can execute? | [Safety and data boundaries](SAFETY.md) |
| What comes next and how can changes be rolled back? | [Roadmap](ROADMAP.md) |
| How do I verify a download, rehearse a release or roll back a package? | [Release guide](RELEASE.md) |
| How do we measure latency, correctness, and cost? | [Evaluation protocol](EVALUATION.md) · [Windows application trials](EVALUATION.md#windows-application-trials) · [Windows results](../benchmarks/2026-12-22-windows-apps.json) · [A virtual desktop trials](../benchmarks/2026-12-16-architecture-a.json) · [Trial harness](../benchmarks/turn_smoke.py) · [Earlier virtual CLI trials](../benchmarks/2026-12-16-virtual-cli.json) · [Diagnostic snapshot](../benchmarks/2026-12-16-4070.json) · [Historical media](../assets/README.md) |
| How do we detect unintended changes to defaults? | [Contract tests](../tests/test_maintenance_contract.py) |
| What did the local speech and video experiments measure? | [B results and limitations](EVALUATION.md#local-trials-of-continuous-inference-b) · [Per-trial results](../benchmarks/2026-12-17-continuous.json) · [Media replay](../benchmarks/continuous_smoke.py) · [Speech task replay](../benchmarks/voice_replay.py) |
| How do I load a merged Omni policy? | [Experimental v4 export and optional Holo refinement](V4_LOCAL.md) |
| How do I connect the next-architecture Qwen4-35B-A3B preset? | [Qwen4 gateway integration](QWEN4_INTEGRATION.md) · [Desktop client preset](QWEN4_CLIENT.md) |
| How do I connect the legacy Holo4-35B-A3B preset? | [Holo4 gateway integration](HOLO4_INTEGRATION.md) · [Desktop client preset](HOLO4_CLIENT.md) |
| How do I turn raw screen-recording videos into protocol-v2 action data? | [Video → dataset pipeline](../training/video_pipeline/README.md) · [Raw video source catalog](../training/video_pipeline/SOURCES.md) |
| How do I process multimodal shards on multiple machines and verify a training archive? | [Multimodal data pipeline](../training/dataflow/README.md) |

## Research and historical material

These pages preserve earlier experiments and reproduction instructions. Their recommendations and priorities do not define current product defaults.

- **Systems** — [Latency and tiers](LATENCY_AND_TIERS.md), [full duplex](FULL_DUPLEX.md), [SGLang baseline experiments](BASELINE_OPTIMIZATIONS.md), [Qwen vision streaming](QWEN_STREAM.md), [Holo 4B on local vLLM or SGLang](VLLM.md), [Qwen4-35B-A3B gateway integration](QWEN4_INTEGRATION.md), [Qwen4 desktop client preset](QWEN4_CLIENT.md), [legacy Holo4-35B-A3B gateway integration](HOLO4_INTEGRATION.md), [legacy Holo4 desktop client preset](HOLO4_CLIENT.md).
- **Upstream results** — [v4 training, grounding and reinforcement learning](V4_1080P_RL.md) and [Holo speech experiments](../training/results/holo_omni/README.md). These are external measurements.
- **Offline training** — [Tools and scripts](../training/README.md), [Qwen4-35B-A3B training architecture](QWEN4_TRAINING.md), [current TLive-Omni-9B + v2 plan](OMNI_V2_TRAINING_PLAN.md), [Omni training (historical)](OMNI_TRAINING.md), [earlier training plan](TRAINING_PLAN.md), [v3 experiments](V3_EXPERIMENTS.md), [datasets and models](DATASETS_AND_MODELS.md), [synthetic UI data](SYNTHETIC_UI_DATASET.md).
- **Examples and research** — [Virtual desktop tasks](../examples/tasks.md), [historical product research](REVERSE_ENGINEERING.md). Hypotheses about other products do not establish how they work.
- **History** — [Legacy decision log (D001–D181, archived)](DECISIONS.md). To inspect the earlier architecture description in a checkout containing that revision, run `git show b19c86d:docs/ARCHITECTURE.md`. Keep a single current specification.
