<p align="center">
  <img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/banner.svg" alt="LLMDyno: a pixel-art dinosaur with a rocket strapped to its back, running on a treadmill" width="100%">
</p>

<p align="center">
  <a href="https://github.com/speak2jerome/llmdyno/actions/workflows/ci.yml"><img src="https://github.com/speak2jerome/llmdyno/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/speak2jerome/llmdyno/releases"><img src="https://img.shields.io/github/v/release/speak2jerome/llmdyno?include_prereleases&label=release" alt="Latest release"></a>
  <!-- The PyPI badge reads PyPI's JSON API directly: shields.io's own /pypi/v badge is cached for six hours, so it
       showed the previous version for most of a release day. This one is cached for two minutes. -->
  <a href="https://pypi.org/project/llmdyno/"><img src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fpypi.org%2Fpypi%2Fllmdyno%2Fjson&query=%24.info.version&prefix=v&label=pypi&color=orange" alt="PyPI version"></a>
  <a href="https://www.npmjs.com/package/llmdyno"><img src="https://img.shields.io/npm/v/llmdyno" alt="npm"></a>
  <a href="https://speak2jerome.github.io/llmdyno/"><img src="https://img.shields.io/badge/docs-speak2jerome.github.io-blue" alt="Documentation"></a>
  <a href="https://github.com/speak2jerome/llmdyno/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey" alt="Windows, Linux and macOS">
  <img src="https://img.shields.io/badge/arch-x86--64%20%7C%20ARM64%20%7C%20Apple%20Silicon-lightgrey" alt="x86-64, ARM64 and Apple Silicon">
</p>

# LLMDyno

**LLMDyno is an open-source benchmark for running local and cloud LLMs as coding agents.** You pick models (GGUF files
through llama.cpp on your own GPU, or APIs such as OpenAI, Anthropic, Gemini, DeepSeek, Kimi and Qwen), pick an agent
harness (Pi, OpenCode, Codex CLI, Qwen Code, Crush, Aider, mini-SWE-agent, or your own agent), and LLMDyno runs real
multi-file coding tasks in offline Docker sandboxes. Hidden tests grade the result, LLM judges can review the code
blind, and a dashboard compares correctness, code quality, speed, VRAM and cost. Local models run as fast as your GPU
allows: LLMDyno drafts tokens with a model's own MTP head and keeps a mixture of experts that doesn't fit in RAM with a
GPU cache of its busiest experts (on an RTX 5080, Qwen3.8-27B goes from 66 to 129 tok/s and Qwen4-35B-A3B from 87 to
181).
You can drive it from the web dashboard, from Python (`pip install llmdyno`), from the command line, or from
JavaScript and TypeScript (`npx llmdyno`, `npm install llmdyno`).

Besides its own tasks it runs **SWE-bench** (Verified, Lite or the 50-task Verified mini, graded by the official
harness) and the **Aider polyglot** benchmark, and shows **Artificial Analysis** reference numbers next to your own
measurements. It works on Windows, Linux and macOS, on x86-64, ARM64 and Apple Silicon.

It's a dyno for models: it measures what a model actually does on your machine, with your settings, rather than what
a leaderboard says it does on someone else's.

LLMDyno is part of [Zynxtech open source](https://zynxtech.in/), built by [Jerome Eliezer](https://zynxtech.in/about/).
Project page: [zynxtech.in/projects/llmdyno](https://zynxtech.in/projects/llmdyno/) · Docs: [speak2jerome.github.io/llmdyno](https://speak2jerome.github.io/llmdyno/).

<p align="center"><img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/results.png" alt="LLMDyno results dashboard: leaderboard with vendor logos, per-benchmark heatmap and radar chart" width="100%"></p>

## Contents

- [Why LLMDyno](#why-llmdyno)
- [Features](#features)
- [Quick start](#quick-start) · [Use it from Python](#use-it-from-python) · [Use it from JavaScript](#use-it-from-javascript-and-typescript) · [Documentation](#documentation)
- [Round 1 results: 15 configurations on an RTX 5080](#round-1-results-15-configurations-on-an-rtx-5080)
- [Public benchmarks: SWE-bench, Aider polyglot, Artificial Analysis](#public-benchmarks-swe-bench-aider-polyglot-artificial-analysis)
- [How it works](#how-it-works)
- [Supported harnesses, providers and hardware](#supported-harnesses-providers-and-hardware)
- [FAQ](#faq)
- [Contributing](#contributing) · [Releases and versioning](#releases-and-versioning) · [Author](#author) · [License](#license)

## Why LLMDyno

Public leaderboards answer "which model is best on a datacenter GPU at full precision". If you run models locally,
the questions that matter are different:

- **Does it fit?** A 27B model at 3 bits with a 48k context either fits in 16 GB of VRAM or it doesn't. On Windows,
  "doesn't" often means the driver quietly spills into system RAM and runs 5-20x slower without an error.
- **Which quant, which context, which KV cache type?** Q2 vs Q3 vs IQ3, f16 vs q8_0 cache, experts on the CPU or not.
- **Does it work as an agent?** Tool calling, multi-step edits and running tests matter more than one-shot answers.
- **How does it compare with the API I'd otherwise pay for**, per task, in dollars and minutes?

LLMDyno answers those with your hardware, your models and your settings, and keeps every transcript so you can see why
a model failed.

## Features

**Hardware-aware setup**
- Detects CPU features (AVX2/AVX-512 on x86-64; NEON, dot product, i8mm and SVE on ARM), RAM, NVIDIA/AMD/Intel/Apple
  GPUs, driver, CUDA version, disks and Docker on Windows, Linux and macOS.
- Installs a matching prebuilt [llama.cpp](https://github.com/ggml-org/llama.cpp) build for your OS and CPU
  architecture (CUDA 12/13, Metal, Vulkan, ROCm, SYCL, OpenVINO, OpenCL for Adreno, or CPU), or uses yours. When
  llama.cpp moves on (it ships new builds daily), the Setup page offers a one-click update, and every run records the
  build it used.
- On Apple Silicon it plans memory around the GPU's share of unified memory (the Metal working-set limit), not the
  whole RAM, and tells you how to raise that limit.

**Models and memory fit**
- Search Hugging Face, check the fit before you download, then download with resume and SHA-256 verification.
- A VRAM projection from the GGUF header alone: weights per layer, KV cache (sliding-window, shared-KV, hybrid
  recurrent and MLA layers), compute buffers and CUDA overhead. Checked against `llama-fit-params`: mean error -4 MiB,
  worst case 66 MiB across 84 configurations.
- Warnings before you run: out of memory, **VRAM spilling into shared memory**, CPU offload, context shorter than the
  task needs, risky KV quantization, missing tool-calling support, and a model architecture your llama.cpp build
  can't load yet. Most come with a one-click fix.
- As fast as the hardware allows, worked out for your GPU at every load: models with a built-in MTP head draft tokens
  with it (lossless; Qwen3.8-27B on an RTX 5080 goes from 66 to 129 tok/s), a mixture of experts that doesn't fit
  keeps its experts in RAM with a GPU cache of the busiest (Qwen4-35B-A3B with MTP: 87 → 181 tok/s), and every placement
  keeps a safety margin so Windows doesn't spill. The fit, the quick test and the editor show what it chose and what
  it costs in prompt speed.
- A decode-speed projection from your GPU's memory bandwidth, the placement and MTP drafting, which leaves out the
  separate draft files (MTP, EAGLE) some repositories ship next to the model.

<img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/profile-editor.png" alt="LLM profile editor with live VRAM projection, spill warning and context chart" width="100%">

**LLM profiles**: a model plus its exact settings (context, KV cache, offload, MoE experts on CPU, sampling, reasoning).
A quick test loads the model and measures real VRAM, generation and prompt speed (also after a 15k-token prompt,
where spills show), MTP draft acceptance and tool calling in under a minute.

**Cloud providers**: OpenAI, Anthropic, Google Gemini, DeepSeek, Moonshot (Kimi), Z.ai, Qwen, MiniMax, xAI, Mistral,
OpenRouter, Groq, Together, Fireworks, Cerebras, a LiteLLM proxy, or any OpenAI-compatible endpoint (Ollama,
LM Studio, vLLM, SGLang, llama-server). Keys stay on your machine, in the system's key store (DPAPI on Windows, the
Keychain on macOS, the Secret Service on Linux), and never enter a sandbox. Spend caps per provider and per plan are
enforced by a proxy, so a looping agent can't run up a bill. The same proxy keeps Claude's newest models working with
every harness: it turns thinking budgets into adaptive thinking, sends the profile's reasoning effort, and recovers
when a changed conversation invalidates earlier thinking.

**Agent harnesses**: seven agent harnesses in offline Docker sandboxes, each run against the same tasks, plus custom
harnesses from a manifest and your own Python or TypeScript agent (LangGraph, the OpenAI Agents SDK, the Vercel AI
SDK, Mastra, …). A proxy records every request, so transcripts (thinking, tool calls, results)
look the same whichever harness ran.

<img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/run-transcript.png" alt="Live run transcript with tool calls, token counts and decode speed" width="100%">

**Benchmarks**: six built-in tasks with hidden tests (a CLI smoke test, a Flask site, a FastAPI service with a
TypeScript client, a five-stage iterative build, a data pipeline with a churn model, and a bug-fix task). Write your
own in the editor; a validator checks that the starter fails and the reference passes. Import SWE-bench and the Aider
polyglot benchmark from the Benchmarks page (see below).

**Plans**: profiles × harnesses × benchmarks × iterations. Preflight checks compatibility, memory and budget; local
runs share the GPU one model at a time while cloud runs go in parallel. Pause, resume, retry and cancel at any point.

**Judging**: blind, shuffled LLM code review with an editable rubric and as many judges as you like, local or cloud,
run after a plan from the Judging page or `llmdyno.review()`. LLMDyno reports how much the judges agree and whether
a judge favours its own vendor's models.

**Python API and command line**: `import llmdyno` and do all of the above from a script or notebook: `cloud_model()`,
`local_model()`, `bench()`, `Results.to_pandas()`. Every call is also a `llmdyno` command. Same engine and data
folder as the app, and it can drive LLMDyno on another machine. The public API is versioned (`llmdyno.API_VERSION`)
and checked by the test suite, so applications can build on it.

**JavaScript and TypeScript**: `npx llmdyno` starts it, and the `llmdyno` npm package is a typed client with every
operation of the web API.

**Results dashboard**: weighted leaderboard with 95% confidence intervals, per-benchmark heatmap, radar profiles, a
cost/speed/quality scatter with the Pareto front, consistency (pass@k, pass^k), token use, harness comparison, rubric
heatmap, side-by-side compare, and CSV/JSON export. Vendor and model-family logos everywhere.

**Panic stop**: one red button (or Ctrl+Shift+X, on a Mac too) cancels every run and job, removes every sandbox and
proxy container and kills llama-server, after a confirmation.

**A mascot with a job**: the pixel dino sprints on its treadmill while a benchmark runs, sits on the podium while
judges deliberate, and freezes red on a panic stop. The browser tab icon and title follow along, so you can see
progress from another tab.

<p align="center">
  <img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/dyno-running.svg" alt="Animated mascot: running a benchmark" width="120">
  <img src="https://raw.githubusercontent.com/speak2jerome/llmdyno/main/docs/images/dyno-judging.svg" alt="Animated mascot: waiting on the podium while judges review" width="120">
</p>

## Quick start

**Requirements**: Windows 10/11, Linux or macOS 13+, on x86-64 or ARM64 (Apple Silicon included), Python 3.11+, and
Docker (Docker Desktop on Windows and macOS; Docker Engine on Linux, with your user in the `docker` group). A GPU is
recommended for local models (NVIDIA, AMD, Intel, or any Apple Silicon Mac); cloud-only use works without one.
The first setup downloads several GB (sandbox images, llama.cpp), plus the models you choose. The
[getting started guide](https://speak2jerome.github.io/llmdyno/GETTING_STARTED/) walks through it.

From PyPI:

```bash
pip install llmdyno
llmdyno serve --open        # the web app; or use it from Python (below)
```

Or with Node 22+ and no Python setup of your own: `npx llmdyno` (it runs LLMDyno through an installed copy, uv or
pipx).

Or from a clone, with a setup script that creates a virtual environment for you:

```bash
git clone https://github.com/speak2jerome/llmdyno.git
cd llmdyno
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
```

Linux and macOS:

```bash
./setup.sh
```

The setup script creates a virtual environment, installs LLMDyno (editable, so data goes to `./data`) and starts it
at <http://127.0.0.1:8777>; `-NoStart` / `--no-start` skips the start. The first-run wizard checks your system,
installs llama.cpp and builds the sandbox images. To start it again later:

```bash
.venv/bin/llmdyno serve --open        # Windows: .venv\Scripts\llmdyno serve --open
```

Want to look around first? **Settings → Sample results** loads the round-1 study below, so the dashboard has data
before you run anything.

Other commands: `llmdyno doctor` (check dependencies), `llmdyno setup` (install what is missing),
`llmdyno update-llama-cpp` (move to the newest llama.cpp release), `llmdyno specs` (print the detected hardware),
`llmdyno --version`, and every library call as a command (`llmdyno list-models`,
`llmdyno bench ...`, `llmdyno run transcript RUN_ID`, `--json` for scripts); `llmdyno --help` lists them, and the
[command line reference](https://speak2jerome.github.io/llmdyno/reference/cli/) has them all. Data lives in `./data` inside the checkout, or for a pip
install in `%LOCALAPPDATA%\LLMDyno`, `~/Library/Application Support/LLMDyno` or `~/.local/share/llmdyno`;
`LLMDYNO_DATA` or `--data DIR` picks another folder, and `llmdyno data-dir` prints the one in use. See
[configuration](https://speak2jerome.github.io/llmdyno/CONFIGURATION/).

## Use it from Python

Everything the app does is also a library. Describe the models, call `bench()`, get scored results:

```python
import llmdyno

gpt = llmdyno.cloud_model("openai", "gpt-6-luna", reasoning_effort="low", budget_usd=2)   # key from OPENAI_API_KEY;
                                                                     # $2 hard cap for the OpenAI provider
qwen = llmdyno.local_model("unsloth/Qwen3.8-27B-GGUF", quant="UD-Q3_K_XL", ctx=49152)    # downloads once

results = llmdyno.bench([gpt, qwen], benchmarks="suite_quick", harnesses="pi")
print(results)                      # leaderboard; .to_csv(), .open() for the dashboard, .to_pandas() with [pandas]
llmdyno.review(results.plan_ids, judges=[gpt])   # optional: blind code review by judge profiles
```

`llmdyno.setup()` installs what is missing (images, llama.cpp). `bench()` checks the plan before it starts and raises
`PreflightError` with the reasons, and Ctrl+C cancels cleanly. The library shares the app's data folder, so plans
started from Python appear in the dashboard.

The library can do everything the dashboard does, and every call is also a command
(`llmdyno run transcript RUN_ID --view tool-calls`). It also connects to the tools you already use:
- pandas, polars and notebooks;
- charts like the dashboard's;
- MLflow, Weights & Biases, Langfuse and OpenTelemetry;
- LiteLLM and Ollama, and the Hugging Face Hub;
- your own LangGraph, OpenAI Agents SDK, smolagents or PydanticAI agent;
- Inspect AI, and pytest and CI regression checks.

With `llmdyno.connect("http://gpu-box:8777", token=...)` (after `llmdyno serve --host 0.0.0.0` there), it drives
LLMDyno on another machine.

Its dependencies are version ranges, tested at both ends, so it installs next to your own packages. An application
can run LLMDyno's profiles with its own scheduling (`Profile.launch_spec()`), hand over keys from its own vault
(`llmdyno.session_keys()`), and check the API version it was built for.

See [the Python library and CLI](https://speak2jerome.github.io/llmdyno/LIBRARY/), [integrations](https://speak2jerome.github.io/llmdyno/INTEGRATIONS/) and
[remote mode](https://speak2jerome.github.io/llmdyno/REMOTE/). Runnable examples and notebooks are in
[examples/](https://github.com/speak2jerome/llmdyno/tree/main/examples). Building an application on top of LLMDyno?
[Building on LLMDyno](https://speak2jerome.github.io/llmdyno/BUILDING_ON/) covers the stable API (`llmdyno.API_VERSION`),
running a profile with your own orchestration, and keeping keys in your own vault.

## Use it from JavaScript and TypeScript

`npx llmdyno` starts LLMDyno. It uses an installed copy, or runs it through uv or pipx. The `llmdyno` npm package
is a typed client with the same calls as the Python library:

```ts
import { connect } from "llmdyno";

const dyno = await connect();                     // http://127.0.0.1:8777, or another machine with a token
const results = await dyno.bench("Qwen3.8 27B Q3_K_XL 32k", { benchmarks: "suite_quick", harnesses: "pi" });
console.table(results.leaderboard());
```

`connect()` reads `LLMDYNO_URL` and `LLMDYNO_TOKEN` for a server on another machine. Your own TypeScript agent can
be benchmarked too. Templates for the Vercel AI SDK, Mastra, LangGraph.js and the
OpenAI Agents SDK are in
[examples/agents/ts](https://github.com/speak2jerome/llmdyno/tree/main/examples/agents/ts). See the
[JavaScript and TypeScript guide](https://speak2jerome.github.io/llmdyno/JAVASCRIPT/).

## Documentation

The [documentation site](https://speak2jerome.github.io/llmdyno/) has guides and references, all checked against the code:

- [Getting started](https://speak2jerome.github.io/llmdyno/GETTING_STARTED/): install, set up, run a first benchmark four ways.
- [The dashboard](https://speak2jerome.github.io/llmdyno/DASHBOARD/): every page, button and warning of the web app.
- [Python library and CLI](https://speak2jerome.github.io/llmdyno/LIBRARY/), [integrations](https://speak2jerome.github.io/llmdyno/INTEGRATIONS/),
  [remote mode](https://speak2jerome.github.io/llmdyno/REMOTE/), [JavaScript and TypeScript](https://speak2jerome.github.io/llmdyno/JAVASCRIPT/).
- [Building on LLMDyno](https://speak2jerome.github.io/llmdyno/BUILDING_ON/): the stable API, launch specs, keys and providers for applications.
- [Writing a benchmark](https://speak2jerome.github.io/llmdyno/BENCHMARKS/), [adding a harness](https://speak2jerome.github.io/llmdyno/HARNESSES/).
- [Configuration](https://speak2jerome.github.io/llmdyno/CONFIGURATION/): the data folder, settings, environment variables and ports.
- [Troubleshooting](https://speak2jerome.github.io/llmdyno/TROUBLESHOOTING/): Docker, VRAM, downloads, runs and remote access.
- Reference: [the Python API](https://speak2jerome.github.io/llmdyno/reference/), [every command](https://speak2jerome.github.io/llmdyno/reference/cli/) and
  [every web API route](https://speak2jerome.github.io/llmdyno/reference/web-api/).

## Round 1 results: 15 configurations on an RTX 5080

Five agentic tasks, the Pi harness, one iteration per task, judged blind by two models. Local models ran fully on an
RTX 5080 (16 GB) with llama.cpp; nothing spilled into system memory. Scores are out of 100: 50% hidden-test
correctness, 15% instruction following, 25% code quality (static analysis, behaviour probes and judge reviews) and
10% efficiency. The full data ships with LLMDyno as the sample results.

| # | Configuration | Score | Correct | Quality | Decode tok/s | Wall time (5 tasks) | Peak VRAM |
|---|---|---|---|---|---|---|---|
| 1 | GPT-6 Luna (API) | **94.3** | 100% | 80 | 181 | 9 min | cloud |
| 2 | Qwen3.8 27B UD-Q3_K_XL | **90.9** | 100% | 78 | 53 | 23 min | 14.9 GB |
| 3 | Qwen3.8 27B UD-IQ3_XXS | 90.7 | 97% | 82 | 60 | 19 min | 14.6 GB |
| 4 | Qwen3.8 27B UD-Q2_K_XL | 90.1 | 99% | 80 | 63 | 26 min | 13.3 GB |
| 5 | Qwen3.6 35B-A3B MXFP4 (experts on CPU) | 89.0 | 97% | 74 | 75 | 20 min | 14.7 GB |
| 6 | Gemma 4 26B-A4B UD-Q3_K_XL | 87.2 | 95% | 72 | 143 | 18 min | 14.8 GB |
| 7 | Qwen3.6 35B-A3B UD-IQ3_XXS | 86.6 | 89% | 69 | 163 | 9 min | 14.6 GB |
| 8 | Gemma 4 26B-A4B UD-IQ3_XXS | 85.1 | 94% | 63 | 157 | 13 min | 14.6 GB |
| 9 | Gemma 4 12B Q8_0 | 80.6 | 95% | 64 | 55 | 51 min | 15.2 GB |
| 10 | Qwen3.5 9B Q8_0 | 72.0 | 77% | 55 | 81 | 25 min | 12.7 GB |
| 11 | Gemma 4 12B QAT Q4_0 | 70.9 | 76% | 59 | 86 | 36 min | 9.8 GB |
| 12 | gpt-oss-20b MXFP4 | 48.5 | 33% | 46 | 178 | 10 min | 14.5 GB |
| 13 | Gemma 4 E4B Q8_0 | 43.4 | 27% | 40 | 110 | 11 min | 8.5 GB |
| 14 | Gemma 4 E4B QAT Q4_0 | 42.2 | 29% | 36 | 132 | 12 min | 6.3 GB |
| 15 | Gemma 4 E2B Q8_0 | 39.7 | 23% | 33 | 187 | 9 min | 5.1 GB |

What stood out:

- **A 16 GB card got within 3.4 points of a frontier API.** Qwen3.8 27B at 3 bits passed every hidden test on all
  five tasks. It took 23 minutes against the API's 9, for about a cent of electricity.
- **For the 27B dense model, the quant barely mattered.** Q3_K_XL, IQ3_XXS and even Q2_K_XL landed within 0.8 points
  of each other. At 12B it mattered a lot: Gemma 4 12B dropped from 80.6 (Q8_0) to 70.9 (QAT Q4_0).
- **Speed and quality are separate axes.** gpt-oss-20b and Gemma 4 E2B decode at 178-187 tok/s and fail most tasks.
  The fastest strong local option was the Qwen3.6 35B-A3B MoE: nine minutes for 86.6.
- **For the MoE, a bigger quant with experts in system RAM beat a smaller quant on the GPU.** Qwen3.6 35B-A3B in
  MXFP4 with the experts on the CPU: 97% correct at 75 tok/s. The same model in IQ3_XXS, fully on the GPU: 89% at
  163 tok/s.
- **Small models fall apart on agentic work.** Gemma 4 E2B and E4B passed about a quarter of the hidden tests; the
  9B Qwen managed 77%.
- **The judges agreed.** Claude and GPT-6 Luna scored the same 75 runs with a correlation of 0.879 (mean gap 0.85
  on a 10-point scale). Luna showed no self-preference: relative to Claude it was, if anything, 0.5 points harder
  on its own model's runs.

These are five tasks with one iteration each, so treat single-digit gaps as noise. LLMDyno reports confidence
intervals once you run more iterations.

## Public benchmarks: SWE-bench, Aider polyglot, Artificial Analysis

LLMDyno's own tasks tell you how a setup does on work like yours. Public benchmarks tell you how it compares with
everyone else's numbers. **Benchmarks → Import SWE-bench / polyglot** brings them in as ordinary benchmarks, so they
go into suites and plans like any other task and every harness can run them.

**SWE-bench** ([swebench.com](https://www.swebench.com)). Pick Verified (500 tasks), Lite (300) or Verified mini (50,
a good first run). Each task is a real GitHub issue. The agent works inside the task's official Docker image, with the
repository at `/testbed` and its Python environment ready, and never sees the tests. When it finishes, LLMDyno takes
its changes as a git diff against the task's base commit and grades them with the official `swebench` harness
(installed into its own virtual environment from the Setup page). A task counts as resolved only if every
FAIL_TO_PASS and PASS_TO_PASS test passes, exactly as on the public leaderboard. **SWE-bench predictions** on a plan
exports the patches in the standard JSONL format, so you can re-grade or submit them elsewhere.

**Aider polyglot** ([leaderboard](https://aider.chat/docs/leaderboards/)). 225 hard Exercism exercises in C++, Go,
Java, JavaScript, Python and Rust. They run in a toolchain image LLMDyno builds once (about 4 GB) with every test
enabled, the way Aider runs them; an exercise is solved when all of its tests pass. One difference: Aider gives the
model two tries with the test output in between, while LLMDyno's agents run the tests themselves as often as they
like, so solved rates are close to Aider's numbers but not identical.

**Artificial Analysis** ([artificialanalysis.ai](https://artificialanalysis.ai)). Add a free API key in Settings and
the Results page shows each profile's model with its public Intelligence Index, output speed, time to first token and
3:1 blended price, next to the speed and correctness LLMDyno measured on your machine. Matching is automatic by model
name and you can correct it per profile. Data is cached and refreshed at most twice a day, well inside the free
tier's 100 requests per day, and always shown with a link back to the source.

How harnesses run inside someone else's image: each harness is also built once as a small portable runtime (Node, the
agent CLI and ripgrep, or a standalone Python for Aider and mini-SWE-agent) and mounted into the task image, so
nothing is rebuilt per task.

## How it works

```mermaid
flowchart LR
  UI[Web UI<br/>React + ECharts] <-->|REST + WebSocket| API[LLMDyno server<br/>FastAPI, SQLite, job runner]
  API -->|starts| LS[llama-server<br/>your GPU]
  API -->|per run| PX[Logging proxy<br/>keys, budgets, transcript]
  API -->|per stage| SB[Agent sandbox<br/>Docker, no internet]
  SB -->|OpenAI / Anthropic API calls| PX
  PX --> LS
  PX --> CL[Cloud APIs]
  API -->|after the run| GR[Grader sandbox<br/>hidden tests, static analysis]
  API -->|blind review| JD[LLM judges]
```

- The agent's sandbox has no network except a private Docker network to its own proxy. The proxy holds the real API
  key, enforces spend caps, fixes chat-template quirks for local models and writes a harness-neutral transcript.
- Hidden tests and code-quality probes run in a separate sandbox after the agent finishes, so the agent never sees them.
- Everything runs as one Python process with SQLite; Docker is only used for the sandboxes.

More detail: [docs/ARCHITECTURE.md](https://github.com/speak2jerome/llmdyno/blob/main/docs/ARCHITECTURE.md). Adding things: [harnesses](https://github.com/speak2jerome/llmdyno/blob/main/docs/HARNESSES.md),
[benchmarks](https://github.com/speak2jerome/llmdyno/blob/main/docs/BENCHMARKS.md).

## Supported harnesses, providers and hardware

| Harness | Version | APIs | Notes |
|---|---|---|---|
| [Pi](https://github.com/earendil-works/pi) | 1.4.0 | OpenAI Chat, Responses, Anthropic | minimal coding agent |
| [OpenCode](https://opencode.ai) | 1.19.4 | OpenAI Chat, Responses, Anthropic | terminal agent with sessions |
| [Codex CLI](https://github.com/openai/codex) | 0.164.0 | Responses | OpenAI's agent |
| [Qwen Code](https://github.com/QwenLM/qwen-code) | 0.26.1 | OpenAI Chat | Gemini CLI fork for Qwen |
| [Crush](https://github.com/charmbracelet/crush) | 0.98.2 | OpenAI Chat, Anthropic | Charm's Go agent |
| [Aider](https://aider.chat) | 0.86.2 | OpenAI Chat | edits from replies, works without tool calls |
| [mini-SWE-agent](https://mini-swe-agent.com) | 2.4.6 | OpenAI Chat | one bash tool |
| Custom | any | any | JSON manifest: image, config files, command |

**Providers**: OpenAI, Anthropic, Google Gemini, DeepSeek, Moonshot (Kimi), Z.ai (GLM), Qwen (DashScope), MiniMax,
xAI, Mistral, OpenRouter, Groq, Together, Fireworks, Cerebras, a LiteLLM proxy (Azure OpenAI, Bedrock, Vertex AI and
more behind it), and any OpenAI-compatible URL (vLLM, SGLang, LM Studio, Ollama, llama-server).

**Hardware and platforms**:

| Platform | llama.cpp build | GPU telemetry | Notes |
|---|---|---|---|
| Windows 10/11, x86-64 | CUDA 12/13, Vulkan, ROCm, SYCL, OpenVINO, CPU | VRAM, power, temperature, shared-memory spill | tested most |
| Linux, x86-64 | CUDA 12/13, Vulkan, ROCm, SYCL, OpenVINO, CPU | VRAM, power, temperature | |
| macOS 13+, Apple Silicon | Metal | GPU memory in use, utilisation | unified memory: plans against the Metal working-set limit; power needs root, so local runs have no energy cost |
| Linux, ARM64 (Graviton, Ampere, Grace, Raspberry Pi 5) | CPU, Vulkan, CUDA 13 (Grace) | NVIDIA if present | |
| macOS, Intel | CPU | – | no GPU acceleration |
| Windows on ARM (Snapdragon X) | CPU, OpenCL for Adreno, Vulkan | – | experimental |

SWE-bench's task images are x86-64 only. On ARM64 machines they run under emulation (Rosetta in Docker Desktop on
Apple Silicon, QEMU binfmt on Linux), which works but makes the test runs two to five times slower; LLMDyno warns you
in the plan preflight. Everything else, including the sandbox, harness and polyglot images, builds natively for ARM64.

## FAQ

### What is LLMDyno?
A local web app, Python library and command line that benchmarks LLMs as coding agents. It runs agent harnesses
against coding tasks with hidden tests, on local models (llama.cpp) or cloud APIs, and compares correctness, code quality, speed, VRAM and cost.

### How is it different from SWE-bench or Aider's leaderboard?
Those publish fixed results for fixed setups. LLMDyno is a tool you run yourself, so you can test the exact quant,
context size, KV cache and harness you'd actually use, on your own GPU, and compare them with cloud models on equal terms.
It can also run SWE-bench and the Aider polyglot benchmark themselves, graded the official way, so your numbers line up
with the public ones.

### Does it run on a Mac or on ARM?
Yes. On Apple Silicon it installs the Metal build of llama.cpp and treats the GPU's share of unified memory as its
budget, which by default is about two thirds of RAM on Macs up to 36 GB and three quarters above that. Linux on ARM64
and Windows on ARM work too; see the platform table above.

### Will my model fit in VRAM?
LLMDyno estimates it from the GGUF header before you download, and checks it exactly with `llama-fit-params` once the
file is on disk. It warns about out-of-memory, spilling into shared memory, CPU offload and context limits, and
re-checks free VRAM right before each model loads, because browsers and games use VRAM too.

### How fast will a local model run?
As fast as your GPU allows, without tuning flags yourself. Each time a model loads, LLMDyno works out its placement
for the free VRAM: models with a built-in multi-token-prediction head draft tokens with it (llama.cpp checks every
one, so answers don't change), and a mixture of experts too big for the GPU keeps its experts in RAM with a GPU cache
of the busiest. The fit shows the projected speed before you download, and the quick test measures it, prompt speed
included: the expert cache is fastest for generation but about three times slower on long prompts, and you can
choose. See [the Library guide](https://speak2jerome.github.io/llmdyno/LIBRARY/#speed-mtp-drafting-the-expert-cache-and-loading).

### What is "VRAM spilling" and why does it matter?
On Windows, NVIDIA drivers move GPU memory into system RAM when VRAM runs out (Sysmem Fallback) instead of failing.
The model keeps working, 5-20x slower, so benchmark numbers quietly become wrong. LLMDyno watches the shared-memory
counters during runs and flags affected results.

### Can a runaway agent run up my API bill?
Each provider and each plan has a hard budget. The proxy between the agent and the API refuses requests once the
budget is reached, and it counts spend even for requests that are cut off mid-stream. The panic stop halts everything.

### Are my API keys safe?
Keys are kept in your system's key store: encrypted with DPAPI on Windows, in the Keychain on macOS and in the Secret
Service (GNOME Keyring, KWallet) on Linux. On a machine without one, such as a headless server, they go in a file only
your user can read, and `llmdyno doctor` tells you. `LLMDYNO_SECRETS=memory` stores none at all. Only the per-run
proxy container receives a key; agents get a placeholder key and have no internet access.

### Does it work with the newest Claude models?
Yes. Claude Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5 and the Fable and Mythos models refuse the thinking
budgets most harnesses send. LLMDyno's proxy rewrites those requests to adaptive thinking with the profile's
reasoning effort, so every harness works with them. Which models need it is asked of Anthropic's Models API.

### Can I build my own application on LLMDyno?
Yes; that is what the public API is for. It is versioned (`llmdyno.API_VERSION`) and guarded by a test, so a name
can't change without notice. [Building on LLMDyno](https://speak2jerome.github.io/llmdyno/BUILDING_ON/) covers launch
specs for your own orchestration, keys from your own vault, provider headers and the machine summary.

### Which harness should I use?
Run the same models through several and compare; the dashboard has a harness comparison chart. In our smoke tests
Pi, OpenCode, Qwen Code, Aider and mini-SWE-agent each passed 7/7 hidden tests with Qwen3.8 27B, and Crush and
Codex CLI passed 6/7.

### Can I add my own benchmark?
Yes. Use the editor in the app, or write a folder with a prompt, starter files, hidden tests and an optional
reference solution. See [docs/BENCHMARKS.md](https://github.com/speak2jerome/llmdyno/blob/main/docs/BENCHMARKS.md).

### Does it work without a GPU?
Yes, for cloud models. Local models also run on the CPU, but agentic tasks with long contexts will be very slow, and
LLMDyno tells you so up front.

### Can I run it on a GPU server and use it from my laptop?
Yes. Start it with `llmdyno serve --host 0.0.0.0` on the server; other machines then need the access token it prints
(`llmdyno token --link` gives a sign-in link). On a home or lab network you control, `--trust 192.168.1.0/24` lets
its machines in without the token. See [remote mode](https://speak2jerome.github.io/llmdyno/REMOTE/).

### Something doesn't work. Where do I look?
Run `llmdyno doctor`, then see [troubleshooting](https://speak2jerome.github.io/llmdyno/TROUBLESHOOTING/). If that doesn't help, open an
[issue](https://github.com/speak2jerome/llmdyno/issues) with the output.

## Contributing

Bug reports, new benchmarks, harness adapters and provider presets are welcome. See [CONTRIBUTING.md](https://github.com/speak2jerome/llmdyno/blob/main/CONTRIBUTING.md).
Please report security issues privately as described in [SECURITY.md](https://github.com/speak2jerome/llmdyno/blob/main/SECURITY.md).

## Releases and versioning

LLMDyno follows [Semantic Versioning](https://semver.org). It is in the 0.x series: minor releases may change the
data layout or database schema (with automatic migrations), and patch releases only fix bugs. The public Python API
has its own version, `llmdyno.API_VERSION` (1.0 in LLMDyno 0.7, 1.1 in 0.8.0, 1.2 since 0.9.0): it changes incompatibly only in a new major
version, after a deprecation. Every run records the LLMDyno version and, for local models, the llama.cpp build that
produced it, and exports carry the version in the file name. See [CHANGELOG.md](https://github.com/speak2jerome/llmdyno/blob/main/CHANGELOG.md) and
[docs/RELEASING.md](https://github.com/speak2jerome/llmdyno/blob/main/docs/RELEASING.md).

## Author

LLMDyno is made by [Jerome Eliezer](https://zynxtech.in/about/) and published as part of [Zynxtech](https://zynxtech.in/), which makes open-source
tools for AI coding agents and more. Contact: [jeromeeliezer@zynxtech.in](mailto:jeromeeliezer@zynxtech.in).

## License

MIT, see [LICENSE](https://github.com/speak2jerome/llmdyno/blob/main/LICENSE). Third-party components and trademarks are listed in [NOTICE.md](https://github.com/speak2jerome/llmdyno/blob/main/NOTICE.md). If you use
LLMDyno in research, please cite it ([CITATION.cff](https://github.com/speak2jerome/llmdyno/blob/main/CITATION.cff)).
