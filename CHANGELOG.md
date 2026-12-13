# Changelog

All notable changes to LLMDyno are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

While LLMDyno is 0.x, a minor release (0.2.0) may change the HTTP API, the data folder layout or the database schema.
Schema changes always ship with an automatic migration; a data folder written by a newer release is refused rather
than modified. Patch releases (0.1.1) never change the API, the data folder or the schema: they fix bugs, and may
update packaging, documentation and metadata. The public Python API has its own version, `llmdyno.API_VERSION`
(1.0 from 0.7.0): its major part changes only when something is removed or changed incompatibly, after a deprecation.

## [Unreleased]

## [0.9.0] - 2026-12-13

`launch_spec()`, `check()`, `estimate()` and the profile editor now give the same answer whether or not the profile's
own model is running. Before, they sized the expert cache, MTP drafting and the loading mode against the memory free
at the moment of the call, so an application asking again while LLMDyno's last answer was loaded got a worse layout,
saw different arguments and replaced its fast server with a slow one. Reported from Tharavu Labs on an RTX 5080 16 GB
with Qwen4-35B-A3B UD-IQ4_XS at 64k: the second call returned `--n-cpu-moe 41 --load-mode mmap` with no expert cache
and no MTP, 47-52 tok/s; a third, with that server running, returned a 5.9 GB cache. Now, on the same card and
llama.cpp b13171, calling `launch_spec(port=18180)`, starting llama-server with its arguments on 18180 and calling
again returns identical arguments (expert cache 9,984 MiB, MTP 2, `--load-mode none`), and that layout generates at
160-163 tok/s; Qwen3.8-27B keeps MTP on while loaded (115 tok/s).

### Changed

- Placement decisions count this profile's own llama-server as free: the one LLMDyno started (recorded in
  `<data>/cache/llama_server.json`), and the one on the requested port serving the profile's model file (asked through
  its `/props`). Its VRAM comes from Windows' per-process GPU counters (`nvidia-smi` reports N/A per process under the
  Windows display driver), or `nvidia-smi` on Linux; its RAM is its private working set. Memory held by other programs,
  another app's server included, still counts as taken, and the spill margin is unchanged.
- Answers are remembered per model file (`<data>/cache/placements.json`) and kept while the free memory stays within
  256 MiB less / 768 MiB more VRAM of the basis they were made on, so small drifts don't flip the expert cache's
  rounding; a setting change or a real change in what other programs hold gives a new answer.
- `launch_spec()["local"]["placement"]` and `check()["placement"]` carry `basis`: the free VRAM and RAM the answer was
  sized against, the servers counted as free (`excluded`: pid, port, why, VRAM, RAM) and whether it was remembered.
- The public API version is 1.2.

### Fixed

- `Profile.update(setting=None)` ignored `None`, so a setting with an empty default (`mtp_draft_max`,
  `moe_cache_mib`, threads, batch sizes, `reasoning_budget`, sampling values) could not be reset from Python. `None` now
  resets those; for other settings it still means "not given".

## [0.8.0] - 2026-12-13

Local profiles now run as fast as the hardware allows. Measured on an RTX 5080 16 GB (960 GB/s), Ryzen 9 9900X3D,
64 GB DDR5, Windows 11, llama.cpp b13171, 64k context, q8_0 KV cache, 600-token answers at temperature 1.0 (tok/s
from an empty context / after 15k tokens of context):

| Model | Before (0.7) | Now, automatically | Prompt tok/s | Drafts accepted | Peak VRAM |
|---|---|---|---|---|---|
| Qwen3.8-27B UD-IQ3_XXS (dense) | 66 / 61 | 129 / 113: MTP, 4 tokens | 2,060 | 61% / 57% | 14.5 GB |
| Qwen4-35B-A3B UD-IQ3_XXS (MoE) | 87 / 87 (`--n-cpu-moe 14`) | 181 / 166: expert cache 10 GB, MTP 2 | 1,590 → 825 | 77% / 70% | 15.1 GB |
| Qwen4-35B-A3B UD-IQ4_XS (MoE) | 77 / 79 (`--n-cpu-moe 20`) | 172 / 161: expert cache 10 GB, MTP 2 | 1,010 → 650 | 75% / 76% | 15.1 GB |

LLMDyno's own quick test (`Profile.test()`, thinking left on as agents use it, so fewer drafts are accepted than in the
table) on new 64k profiles with every setting on auto: Qwen3.8-27B UD-IQ3_XXS 107-119 tok/s (MTP 4, 46-54% accepted,
peak 14.4 GB of 16.3); Qwen4-35B-A3B UD-IQ3_XXS 163-167 tok/s with prompts at 720-770 tok/s (expert cache 9.5-10 GB,
MTP 2, 70-78% accepted, peak 14.7-15.2 GB); UD-IQ4_XS 155-161 tok/s, prompts 600-620 tok/s, peak 14.9-15.3 GB. No run
spilled; a placement forced to spill (4 layers' experts in RAM) is flagged before it runs.

### Added

- **MTP drafting.** Models with a built-in multi-token-prediction head (`nextn_predict_layers`, such as every Unsloth
  quant of Qwen3.8-27B and Qwen4-35B-A3B) draft tokens with it (`--spec-type draft-mtp`). llama.cpp verifies every
  drafted token, so answers are unchanged. New local settings `mtp` (`auto`, `on`, `off`) and `mtp_draft_max` (4 for
  a dense model on the GPU, 2 with experts in RAM; on Qwen3.8-27B 2 / 3 / 4 tokens gave 113 / 125 / 129 tok/s).
  `auto` turns it on when the installed llama.cpp supports it and the draft (+0.8 GB on the 27B at 64k) fits with the
  safety margin; with the card full it made a mixture of experts slower. If llama-server refuses MTP, it starts again
  without it.
- **The GPU expert cache.** `moe_placement` (`auto`, `gpu`, `cache`, `layers`) and `moe_cache_mib`: a mixture of
  experts that doesn't fit keeps every expert in RAM with a GPU cache of the busiest (`--n-cpu-moe <all>
  --moe-cache-mib M`, M being what the rest and the margin leave), faster for generation than moving whole layers
  (Qwen4-35B-A3B UD-IQ3_XXS without MTP: 123 tok/s against 107 at the best layer count) but about three times slower
  for prompts. The fit, the profile editor ("Runs as") and the quick test state both speeds.
- `load_mode` (`auto`, `mmap`, `none`): tensors kept in RAM load without a memory map when the RAM holds them
  (`--load-mode none`; on Qwen4-35B-A3B with 8 layers' experts in RAM, prompts went from 2,201 to 2,786 tok/s in
  the measurements that prompted this release), and per-layer token tables (Qwen4's
  n-gram table, Gemma's per-layer embeddings) are pinned to the CPU with `-ot per_layer_token_embd=CPU`. Loading the
  n-gram table into RAM counts in the fit (10.7 GB for Qwen4-35B-A3B).
- The quick test (`Profile.test()`) sends a 15k-token prompt besides the short one, and reports prompt speed,
  generation speed after the long prompt, the share of MTP drafts accepted, peak VRAM and the placement. Benchmark
  runs record draft acceptance next to decode speed, and what the automatic settings resolved to (`snapshot.launch`).
- `launch_spec()` returns the same speed flags in `local.server.args` and the resolution in `local.placement`, so
  applications built on LLMDyno get the speed without changes.
- `llama_cpp_status()` names newer llama.cpp builds that change speculative decoding or MoE offload
  (`speed_changes`), and the Setup page lists them.

### Changed

- Every placement keeps `fit_margin_mib` (1 GB) of VRAM free, checked at the profile's full context: on Windows the
  driver spills instead of failing, and a placement that fits after loading can spill once a long prompt grows the
  buffers. Less than the margin is "tight".
- Spill detection no longer trusts Windows' shared-memory counter alone: experts loaded into RAM grow it by 14-17 GB
  with nothing spilled. It now needs dedicated VRAM nearly full together with growth, and the quick test also looks
  for decoding that collapses after a long prompt.
- The speed projection counts the bytes read per token on the GPU and from RAM, the expert cache's hit rate, a cost
  per layer whose experts the CPU computes, and the MTP speed-up; fitted on llama.cpp b13171 (within about 5% on the
  configurations above). The quick fit for Qwen3.8-27B said 52.8 tok/s; it now says 126.
- `llama_cpp_status()` calls a build outdated from 100 builds behind (was 200).
- The public API version is 1.1: new profile settings, no removals.
- Model summaries carry a version; ones written by older releases are refreshed from the local GGUF headers the
  next time a profile uses them.

### Fixed

- Current llama.cpp builds (b13171 among them) no longer have `--no-mmap` and `--mlock`; profiles with `no_mmap` or
  `mlock` failed to start on them. Both map onto `--load-mode` now (older builds still get the old flags).
- The spill fix offered "Offload experts of N layers" even when every expert was already in RAM.

## [0.7.1] - 2026-12-07

### Added

- `examples/build_on_llmdyno.py`: the API version check, `machine()`, `paths()`, `llama_cpp_status()` and
  `launch_spec()` in one script that needs no Docker, GPU or keys.

### Changed

- The README, the npm README and every guide describe 0.7.0: key storage, trusted networks, the API version, launch
  specs, Claude thinking through the proxy, dependency ranges and llama.cpp updates. Statements left over from 0.6
  (dependencies pinned to exact versions, keys encrypted only on Windows) are gone.

## [0.7.0] - 2026-12-07

These changes come from building an application on LLMDyno. They make it a foundation other projects can rely on:
a versioned public API, keys in the system's key store, and Claude's newest models working through every harness.

### Added

- **A stable public API for applications** (see the new guide, Building on LLMDyno):
  - `llmdyno.API_VERSION` ("1.0") versions the public Python API separately from the package. A test compares every
    public name and signature with a saved snapshot, so the API can't change without the version moving with it.
  - `Profile.launch_spec(harness)` says how LLMDyno would run a profile, for applications that schedule their own
    agents: the llama-server command line, the run proxy's script and environment, and the harness's files,
    environment and commands. Also `llmdyno profile launch-spec`, `GET /api/profiles/{id}/launch-spec` and
    `launchSpec()` in the JavaScript client. The API key is never included over HTTP.
  - `Provider.cloud_model(model)` makes a profile on a provider you already have.
  - Providers take extra `headers` sent with every request (a workspace id, a gateway's routing header):
    `add_provider(headers=)`, `Provider.update(headers=)`. Auth headers are refused there; the key stays separate.
  - `llmdyno.paths()` (data folder, run proxy script, llama.cpp, ports, harness images) and `llmdyno.machine()`, a
    machine summary with a version number of its own, from Python, the command line, the web API and JavaScript.
  - `llmdyno.session_keys({provider: key})` hands keys over for the process without writing them anywhere, for
    applications with a vault of their own.
- **Keys in the system's key store on macOS and Linux:** the Keychain and the Secret Service (through `keyring`, now a
  dependency there), one entry per data folder. Keys saved in plain text by older versions move there the first time
  they are read. `LLMDYNO_SECRETS` picks a backend (`dpapi`, `keyring`, `file`, `memory`); with `memory` nothing is
  written and providers without a saved key use their vendor's environment variable. A "Key storage" row on the Setup
  page and in `llmdyno doctor` says where keys are.
- **Trusted networks:** `llmdyno serve --host 0.0.0.0 --trust 192.168.1.0/24` (or `--trust private`, or
  `LLMDYNO_TRUSTED_NETWORKS`) lets machines on networks you control use LLMDyno without the token. Only direct requests
  to an IP address or a local host name count, so proxies and DNS rebinding still need it.
- `llmdyno token --show` prints the existing token and `--link` a sign-in link for the running server.
- Benchmarks can set `reference_command` (and `reference_timeout_s`): validation runs it on the reference solution,
  offline in the sandbox, before grading it, for tasks whose grader reads what the solution produces.
- The fit check, the profile check and the plan preflight check that the installed llama.cpp knows the model's
  architecture and tokenizer, and say so before you download a model it can't load.
- A "Docker buildx" row on the Setup page when the plugin is missing.
- **Keeping llama.cpp current.** llama.cpp ships new builds every day, and LLMDyno only picked the newest one when it
  first installed it. Now it compares the build in use with the newest release (asked of GitHub at most every six
  hours). From about a week behind (200 builds) the Setup page offers "Update to b…", `llmdyno doctor` lists it and
  a plan's preflight warns. `llmdyno.update_llama_cpp()` (`llmdyno update-llama-cpp`) installs the newest release of
  the same build and switches to it, keeping the previous LLMDyno-installed build and deleting older ones;
  `llama_cpp_status()` (`GET /api/system/llama-cpp`) says where you stand. Updates wait while a model is loaded.
- Every local run records the llama.cpp build it used (`snapshot.llama_cpp`).

### Changed

- **Dependencies are version ranges instead of exact pins** (FastAPI, uvicorn, SQLAlchemy, pydantic, httpx, psutil,
  python-multipart), tested at both ends, so LLMDyno installs next to an application's own packages.
- Database schema 2 adds the providers' `headers` column; data folders are upgraded automatically.
- `llmdyno token` without `--data` or `LLMDYNO_DATA` acts on the data folder of the server running on this machine,
  says which folder it used, and asks for `--data` when several servers run with different folders.
- The quick fit's speed projection counts a fixed cost per layer, and leaves out draft heads (MTP, EAGLE) shipped next
  to a model. It projected up to 3,600 tokens/s for some models; on the models we measured it is now within 10%.
- Draft heads are listed apart from the quants in a repository, refused by the fit check, and skipped when a folder
  is imported.

### Fixed

- **Claude Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5, Fable and Mythos** refused every request that asked
  for a thinking budget (400). The run proxy and LLMDyno's own calls now send adaptive thinking to those models,
  with the profile's reasoning effort as `output_config.effort`. Which models need it is asked of the provider's Models
  API and cached for a week. The proxy also drops `disabled` thinking for models that refuse it.
- A changed system prompt or an edited earlier turn made Claude refuse a conversation whose history held signed
  thinking blocks. The proxy now removes those blocks, sends the request once more, and keeps them out of later
  requests in the run.
- `llmdyno setup` and image builds failed with exit code 125 on Docker without buildx (Homebrew's docker, some Linux
  packages). Builds now work without it, and a failing build reports Docker's last lines with what to do.
- `Benchmark.validate()` graded a reference solution's files without running it, so tasks whose grader reads the
  solution's outputs always failed validation.
- With FastAPI 0.13x and later, the library's remote mode found no API routes, and the parity check and the JavaScript
  client generator saw none either: newer FastAPI keeps included routers nested.

### Security

- On macOS and Linux, API keys are no longer kept in plain text when a key store is available.

## [0.6.3] - 2026-11-22

### Added

- **Documentation:** new pages for getting started, the dashboard (every page and button), configuration (the data
  folder, every setting, environment variables, ports, key storage) and troubleshooting. A command line reference and
  a web API map (each route with its Python call, command and JavaScript method) are generated from the code, and a
  test fails when they fall behind. The changelog is on the docs site, and `examples/` has an index.
- `llmdyno setup --llama-cpp VARIANT` picks the llama.cpp build from the command line (`cuda-13`, `metal`, `cpu`, …),
  as `setup(llama_cpp=...)` already could.
- Tests that the committed web UI loads files that exist, that the repository's `llms.txt` matches the docs site's, and
  that the docs site has every page in its navigation with no broken links to headings.

### Changed

- The README's PyPI badge reads PyPI's JSON API. shields.io caches its usual PyPI badge for six hours, so after a
  release it kept showing the old version.
- Every public library call and object has a docstring, which also gives every command its help text.
- The guides were checked against the code and corrected. Among the fixes:
  - API keys are encrypted only on Windows; on Linux and macOS they are kept in a file only your user can read.
  - A reverse proxy in front of a remote server must send `X-Forwarded-For`, or its requests count as local and need
    no token. nginx doesn't send it by default; the remote mode guide now shows the line to add.
  - A benchmark needs `"workspace"` in `benchmark.json` for its starter files to be used.
  - `budget_usd` in `cloud_model()` is the provider's shared cap, and `Plan.resume()` waits unless `wait=False`.
  - The JavaScript guide documents every client method, option, event and error.
- The release instructions and `scripts/bump_version.py` stage new files (`git add -A`): `git commit -am` would leave
  out the rebuilt UI's new files.
- The plan builder starts from the "Cloud runs in parallel" default in Settings instead of always 3.
- The examples say what they need, `swebench_mini.py` takes the profile to use, and the CI example caps each pull
  request's spend instead of using up the provider's budget.

### Security

- **Web pages can no longer use LLMDyno through your browser.** Requests from your own machine need no token, and two
  kinds of web page could exploit that. A page that made its own domain resolve to 127.0.0.1 (DNS rebinding) could
  call the whole API. Any page could send requests that change things, such as starting a plan, stopping everything or
  changing settings, and open the live event stream. Now a request counts as local only when its `Host` is
  `localhost`, `127.0.0.1` or `[::1]`, and a browser request from a page on another site is refused (403), WebSocket
  included. The dashboard, the library, the command line and the JavaScript client work as before.

### Fixed

- Waiting on a job that a server restart interrupted (`Job.wait()`, `watch()`, `bench()` while the server restarts)
  never returned, in Python and in the JavaScript client.
- The plan preflight compared a cloud estimate with the provider's whole budget, ignoring what had been spent.
- The notebook live panel always showed "–" for GPU use and VRAM.
- `llmdyno results --plans` and `llmdyno review --plans` took only one plan.
- `Results.plot.pareto()` drew instruction following, efficiency and pass@k from 0 to 1 instead of 0 to 100.
- Command help was cut off at "e.g.".
- The Hugging Face token field in Settings reported "Token saved" even when saving failed.
- The first-run wizard said ARM support was planned; it has been supported since 0.2.0.

## [0.6.2] - 2026-11-22

### Added

- `codemeta.json` with the project's metadata in a machine-readable form; the version script keeps it current.

### Changed

- LLMDyno is part of [Zynxtech open source](https://zynxtech.in/), by Jerome Eliezer. The package metadata on PyPI and
  npm, `CITATION.cff`, the license and the contact addresses now say so. The project page,
  https://zynxtech.in/projects/llmdyno/, is the homepage on PyPI, npm and GitHub.
- The docs site's structured data names the author and publisher, using the same IDs as zynxtech.in. Its footer links to
  the project page, GitHub, PyPI and npm.

## [0.6.1] - 2026-11-22

### Changed

- The README has an npm badge.
- Releases now publish the npm package automatically: npm's trusted publishing is set up for the Release workflow's
  npm job (added in 0.6.0) and switched on, so packages carry provenance and no token is stored.

### Fixed

- The JavaScript docs said the client runs in browsers, Bun and Deno. It is tested on Node 22 and 24 only. In a
  browser it works only on pages that the LLMDyno server serves itself, because the server sends no CORS headers.
- `Profile.check()` in the JavaScript client threw at once for a cloud profile instead of returning a rejected
  promise.

## [0.6.0] - 2026-11-22

### Added

- **LLMDyno for JavaScript and TypeScript**, as the `llmdyno` npm package:
  - `npx llmdyno` starts LLMDyno through an installed copy, uv or pipx, and passes any arguments to the command
    line.
  - A typed client with no dependencies, for Node 22+, Bun, Deno and browsers: `connect()`, `bench()`,
    `cloudModel()`, plans, runs, transcripts, results, typed errors, and live events with `for await (… of
    watch(plan))`.
  - Every one of the web API's 116 operations is typed under `dyno.api`. The list is generated from the server's
    routes by `scripts/gen_js_client.py`, and a test keeps it current.
- **Benchmark your own TypeScript agent:** `node_harness("agent.ts:run")` (and `llmdyno node-harness`) runs it on
  Node 24 in the sandbox. Templates are in `examples/agents/ts` for the Vercel AI SDK, Mastra, LangGraph.js and the
  OpenAI Agents SDK.
- **CI and releases:** a CI job tests the client on Node 22 and 24, including against a live server, and the
  Release workflow can publish it to npm with provenance (see docs/RELEASING.md).

### Changed

- The documentation site is live at https://speak2jerome.github.io/llmdyno/. The README and the package's
  Documentation link now point to it.
- The docs site has share previews, page descriptions, structured data and an `llms.txt` for AI assistants, and the
  package summary and keywords mention the Python library and its integrations.

## [0.5.0] - 2026-11-22

There is no 0.4.0. Full library parity, the integrations and remote mode ship together in this release.

### Added

- **The library can do everything the dashboard does.** Every web API route has a library call, and a test keeps it
  that way. New objects with their methods: `Model`, `Provider`, `Harness`, `Benchmark`, `Suite`, `Run`,
  `Transcript`, `Settings` and `Job`. Among the new calls:
  - models: `search_models()`, `repo_info()`, `estimate()` (fit before downloading), `download_model()`,
    `import_models()`, `recommended_models()`, `Model.contexts()`, `.profile()`, `.pause()`, `.resume()`, `.delete()`;
  - profiles: `Profile.duplicate()`, `.export()`, `import_profile()`, `profile_defaults()`, and `update()` for the name,
    notes, tags and pricing;
  - providers: `provider()`, `add_provider()`, `Provider.test()`, `.models()`, keys, budget and spend, `vendors()`,
    `lookup_price()`;
  - harnesses: `harness()`, `Harness.build()`, `.dockerfile()`, `.preview()`, runtimes, custom harnesses;
  - benchmarks: `benchmark()`, `create_benchmark()`, `Benchmark.update()`, `.duplicate()`, `.export()`, `.validate()`,
    `import_benchmark()`, suites, and the SWE-bench and polyglot setup calls;
  - runs: `run()`, `Run.transcript()` with `turns()`, `tool_calls()`, `thinking()` and `usage()`, `.files()`,
    `.read_file()`, `.download()`, `.log()`, `.gpu()`, `.requests()`, `.retry()`, `.regrade()`, `.cancel()`;
  - plans: `Plan.retry()`, `.rename()`, `.delete()`, `.get_runs()`;
  - results: every Results-page option (`benchmarks=`, `pass_threshold=`, `quality_weights=`, `efficiency_ref=`),
    `cells()`, `rubric()`, `agreement()`, `reviews()`, `reference()`, `export()`, `save_weights()`, the sample data;
  - judging: `review()` with a custom rubric, guidance and single runs, `judge_defaults()`, `reviews()`,
    `delete_reviews()`;
  - Artificial Analysis, settings, Hugging Face token, specs, GPU, jobs, cleanup, panic and Docker repair.
- **Command line for everything**: every library call is a `llmdyno` command, generated from the library
  (`llmdyno list-models`, `llmdyno run transcript RUN_ID --view tool-calls`, `--json` for scripts). A test keeps the
  two in step.
- `llmdyno.watch(plan or run or job)` yields live events (run and plan changes, GPU samples, job progress and, with
  `transcript=True`, every agent event and model request). `bench()`, `Plan.wait()` and `Plan.resume()` take
  `on_event=`. Live events no longer need the web server to be running.
- `llmdyno.aio`: every library function as a coroutine, plus `aio.watch()` and `aio.call()`.
- `llmdyno.job(id)` and the `Job` object (status, progress, log, `wait()`, `cancel()`).
- Library objects expose their data: `obj["field"]`, `obj.get()`, `obj.to_dict()` and `obj.refresh()`.
- The full error family is public: `InvalidError`, `ForbiddenError`, `RiskNotAcknowledgedError`, `RateLimitError`,
  `UpstreamError` and `InsufficientStorageError` join `NotFoundError`, `ConflictError` and `PreflightError`.
- **Integrations** with mainstream libraries, each an optional extra (`pip install "llmdyno[all]"` for all of them;
  a missing one says what to install). See docs/INTEGRATIONS.md.
  - Data and notebooks: `to_pandas()`, `to_polars()` and `to_parquet()` for every table and transcripts; rich tables
    for `Results`, `Plan` and `Run` in Jupyter; `Plan.live()` widget; tqdm progress in `bench()`.
  - Charts like the dashboard's: `results.plot.leaderboard()`, `.heatmap()`, `.pareto()`, `.radar()`, `.tokens()`,
    in matplotlib or plotly.
  - Tracking and tracing: `log_to_mlflow()`, `log_to_wandb()` (offline works), `log_to_langfuse()` and `to_otel()`
    (GenAI semantic conventions, real timestamps); `bench(auto_log=...)`.
  - Model gateways: a LiteLLM vendor and `litellm_model()` (Azure OpenAI, Bedrock, Vertex AI, …, prices from
    LiteLLM's table), `local_servers()`, `ollama_model()` and `openai_compatible()`; the Hugging Face token from
    `hf auth login` is reused; `Results.push_to_hub()` and `load_results_from_hub()`.
  - Your own agent: `python_harness("my_agent:run", requirements=[...])` benchmarks a Python agent in the same
    sandbox as the built-in harnesses, with templates for LangGraph, the OpenAI Agents SDK, smolagents and PydanticAI.
  - Inspect AI: `inspect_task()`, `import_inspect_samples()`, `Results.to_inspect_log()`.
  - CI: `llmdyno ci --baseline ... --max-drop 2` and `compare_results()`, a pytest plugin
    (`@pytest.mark.llmdyno(min_score=...)`), and a GitHub Actions workflow in examples/ci.
- **Remote mode**: `llmdyno serve --host 0.0.0.0` asks other machines for an access token (made on first use, shown
  once, `llmdyno token --rotate` replaces it) and logs the changes they make; `llmdyno.connect(url, token)` sends every
  library call to that server, with live events over its WebSocket; `--url` / `--api-token` on every command; the web
  UI asks for the token when opened from another machine. Requests from the server's own machine need nothing, as
  before. See docs/REMOTE.md.
- A documentation site (MkDocs) with guides and an API reference generated from the code, and example notebooks that
  CI runs.

### Changed

- Internals: the web API's logic moved into `llmdyno/services` (one module per area) and the library into
  `llmdyno/sdk`, both over the same services. The HTTP API is unchanged: every endpoint answers with the same status,
  headers and body as in 0.3.1.
- `cloud_model()` saves the given or environment API key every time instead of comparing it with the stored one first
  (same result, and it works without reading the secret store).
- Library calls raise the same errors the web API answers with (a missing benchmark is `NotFoundError`, a built-in one
  you try to edit is `ForbiddenError`, …) instead of Python's `KeyError` or `PermissionError`; the mapping lives in one
  place, `llmdyno.errors.from_exception`, used by both.
- The `custom` vendor is no longer the only one that may run without an API key: vendors carry `key_optional`
  (`custom` and the new `litellm`).
- The library is type-checked: pyright strict on `llmdyno.sdk` and `llmdyno.errors` (fully typed signatures),
  standard on the services, web API, CLI and integrations; CI runs it with every extra installed.

### Fixed

- Uploading a file that is not a zip as a benchmark answered with a server error; it now says what is wrong (400).
- A dependency action posted without an `action` answered with a server error; it is now a 400 naming the problem.

## [0.3.1] - 2026-11-22

### Added

- LLMDyno is on PyPI: `pip install llmdyno`. Releases publish there automatically through trusted publishing.

### Fixed

- The README's images and links are absolute, so they work on the PyPI project page too (a test keeps them that way).

## [0.3.0] - 2026-11-22

### Added

- **Python library**: `import llmdyno` gives the whole app as an API: `cloud_model()` and `local_model()` (download or
  register GGUF files), `bench()` with a preflight that raises `PreflightError` before anything starts, `Results`
  with `leaderboard()`, `runs()`, `to_pandas()`, `to_csv()`, `to_json()` and `open()`, plus `setup()`, `doctor()`,
  SWE-bench and polyglot imports, LLM-judge `review()` and `serve()`. Long operations print progress and Ctrl+C cancels
  them cleanly. It uses the same data folder as the app, so plans run from Python show up in the dashboard.
  `import llmdyno` stays instant: the API loads on first use. Guide: docs/LIBRARY.md; examples in examples/.
- The release workflow can publish to PyPI (trusted publishing), switched on with the `PUBLISH_PYPI` repository
  variable.

### Fixed

- `CITATION.cff` and the bug-report template said 0.3.0 in the 0.2.0 release: the version test bumped the real files
  instead of its temporary copies. The test now redirects every file the bump script writes and fails if it touches
  the repository.

## [0.2.0] - 2026-11-21

### Added

- **Apple Silicon and ARM64**: LLMDyno now runs on macOS (Apple Silicon), Linux on ARM64 and Windows on ARM, as well
  as x86-64. Detection covers ARM CPU features (NEON, dot product, i8mm, SVE), performance and efficiency cores,
  Apple GPUs (chip, GPU cores, bandwidth) and Qualcomm Adreno. The Setup page explains the Metal memory limit and
  offers the command to raise it, and on ARM64 hosts it notes that SWE-bench images need x86-64 emulation.
- **llama.cpp builds for every platform**: release assets are parsed instead of hard-coded, so the installer picks
  the right archive for the OS, CPU architecture and backend (CUDA 12/13, Metal, Vulkan, ROCm, SYCL, OpenVINO,
  OpenCL for Adreno, CPU) and keeps working when llama.cpp moves to a new CUDA version (it just did, to 13.5).
- **Unified memory**: on Apple Silicon the memory check plans against the GPU's share of unified memory, reports
  going over it as out of memory (swap) rather than a spill, and offers smaller context or quant fixes instead of
  CPU offload. Runs record GPU memory in use and utilisation from IOAccelerator statistics.
- **SWE-bench**: import Verified, Lite or Verified mini from the official datasets. Agents work inside each task's
  official image; patches are graded by the official `swebench` harness (installed into its own venv from Setup), so
  "resolved" means what it means on the leaderboard. Validate grades a task's gold patch. Plans export their patches
  in the SWE-bench predictions format.
- **Aider polyglot**: import the 225 exercises (C++, Go, Java, JavaScript, Python, Rust) with suites per language,
  and build the toolchain image from Setup. Every test is enabled, the original tests are restored before grading,
  and an exercise is solved only when all of them pass.
- **Artificial Analysis reference**: with a free API key (Settings), Results shows each profile's model with its
  Intelligence Index, output speed, TTFT and 3:1 blended price next to what LLMDyno measured, with attribution.
  Matches are automatic and can be corrected per profile.
- **Portable harness runtimes**: each harness can be built once into a self-contained folder that is mounted into
  any benchmark image, which is how every harness runs SWE-bench and polyglot tasks. Benchmarks can name their own
  image (`env` in `benchmark.json`), so custom tasks can use this too.
- Results: a Public benchmarks card (SWE-bench resolved rate, polyglot solved rate per language).
- **Re-grade**: a finished run can be graded again from the workspace (or SWE-bench patch) it left behind, without
  running the agent again, for when a grader is fixed after the fact. Token, time and GPU figures are kept.
- CI runs on Apple Silicon, Linux ARM64 and Windows on ARM; `scripts/platform_probe.py` prints what LLMDyno detects.

### Changed

- `setup.sh` accepts macOS and ARM64. Docker Desktop on macOS can be started from Setup, with a Homebrew install
  command when it is missing.
- On macOS the data folder for pip installs is `~/Library/Application Support/LLMDyno`.
- llama-server's bind address can be overridden with the `llama_bind_host` setting.

### Fixed

- Setup spots Docker Desktop on Windows stuck at start-up ("The file cannot be accessed by the system") because a
  crash left socket files behind, and offers a one-click fix that moves them aside. "Reset to factory defaults",
  which Docker suggests, would delete every image.
- Setup loads on Apple Silicon Macs where macOS does not report the CPU frequency (psutil raised "'pmgr' entry
  was not found"), as seen on GitHub's macOS runners.
- Setup, Harnesses and the import dialog load on machines without Docker installed; before, the missing `docker`
  command crashed them.
- Leaderboard bars add up to the final score when a configuration has no code-quality score (before, they were
  scaled as if quality counted as zero while the score left it out).

## [0.1.0] - 2026-10-26

First public release.

### Added

- **Setup**: detects the OS, CPU (AVX2/AVX-512), RAM, NVIDIA/AMD/Intel GPUs, driver and CUDA version, disks and Docker
  on x86-64 Windows and Linux; a guided first-run wizard installs or points to Docker and a matching prebuilt
  llama.cpp release (CUDA 12/13, Vulkan, ROCm, SYCL or CPU).
- **Models**: Hugging Face search with a memory-fit check before download; resumable downloads with SHA-256
  verification; import of existing GGUF folders; GGUF metadata read over HTTP range requests.
- **Memory projection**: per-layer KV cache (sliding-window, shared-KV, hybrid recurrent and MLA layers), compute
  buffers and CUDA overhead, checked against `llama-fit-params`; warnings for out-of-memory, VRAM spilling into
  shared system memory (Windows Sysmem Fallback), CPU offload, context limits and risky sampling settings.
- **LLM profiles** for local (llama.cpp) and cloud models, with one-click fixes, an exact memory check and a quick
  test that measures real VRAM, speed and tool calling.
- **Cloud providers**: OpenAI, Anthropic, Google Gemini, DeepSeek, Moonshot (Kimi), Z.ai, Qwen, MiniMax, xAI,
  Mistral, OpenRouter, Groq, Together, Fireworks, Cerebras and any OpenAI-compatible endpoint; keys encrypted at
  rest (DPAPI on Windows); per-provider and per-plan spend caps enforced by a proxy.
- **Harnesses**: Pi, OpenCode, Codex CLI, Qwen Code, Crush, Aider and mini-SWE-agent in offline Docker sandboxes,
  plus custom harnesses from a JSON manifest.
- **Benchmarks**: six built-in tasks with hidden tests, a benchmark editor, suites, zip import/export and a grader
  validator that checks the starter fails and the reference passes.
- **Plans**: profiles × harnesses × benchmarks × iterations, preflight checks, live transcripts for every harness,
  GPU telemetry, pause, resume, retry and cancel.
- **Judging**: blind, shuffled LLM code review with an editable rubric, any number of judges, judge agreement and
  self-preference statistics.
- **Results dashboard**: leaderboard with confidence intervals, per-benchmark heatmap, radar, cost/speed scatter
  with a Pareto front, consistency (pass@k, pass^k), token use, harness comparison, rubric heatmap, side-by-side
  compare, adjustable weights and CSV/JSON export.
- **Panic stop**: one button (Ctrl+Shift+X) that cancels every job and run, removes all sandbox and proxy
  containers and kills llama-server.
- **Mascot**: an animated pixel dinosaur on a treadmill that shows what the app is doing; the browser tab icon and
  title follow it.
- Bundled sample results: 15 configurations × 5 tasks on an RTX 5080, judged by two models.

[Unreleased]: https://github.com/speak2jerome/llmdyno/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/speak2jerome/llmdyno/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/speak2jerome/llmdyno/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/speak2jerome/llmdyno/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/speak2jerome/llmdyno/compare/v0.6.3...v0.7.0
[0.6.3]: https://github.com/speak2jerome/llmdyno/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/speak2jerome/llmdyno/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/speak2jerome/llmdyno/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/speak2jerome/llmdyno/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/speak2jerome/llmdyno/compare/v0.3.1...v0.5.0
[0.3.1]: https://github.com/speak2jerome/llmdyno/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/speak2jerome/llmdyno/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/speak2jerome/llmdyno/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/speak2jerome/llmdyno/releases/tag/v0.1.0
