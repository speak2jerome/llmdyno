# Building on LLMDyno

LLMDyno is meant to be a foundation: an application can use its model management, memory fit checks, cloud providers,
run proxy and agent harnesses instead of rebuilding them. This page is the contract for doing that: what is public,
what stays stable, and how to run a profile with your own orchestration.

## Two ways in

**Import it.** Install LLMDyno into your application's environment and `import llmdyno`. Its dependencies are version
ranges (FastAPI, SQLAlchemy, pydantic, httpx, psutil, and `keyring` on macOS and Linux), and CI tests both the
oldest and the newest versions each range allows, so they fit next to an application's own.

```python
import llmdyno

llmdyno.init("/srv/myapp/llmdyno-data")        # optional: a data folder of the application's own
print(llmdyno.API_VERSION)                     # "1.2"
```

**Or keep it in its own environment** and call the command line with `--json`: every public call is a command
(`llmdyno paths --json`, `llmdyno profile launch-spec PROFILE --harness pi --json`). Or start a server and use the
web API, from Python (`llmdyno.connect()`), [JavaScript](JAVASCRIPT.md) or plain HTTP
([web API map](reference/web-api.md)). Commands print one JSON document on stdout; errors go to stderr with a
non-zero exit code.

## What is stable

Everything in `llmdyno.__all__` (the [API reference](reference/index.md)), the methods and properties of the objects
those calls return, and the command line generated from them. `llmdyno.API_VERSION` names the version of that surface:

- the **minor** part goes up when something is added;
- the **major** part goes up when something is removed or changes in a way that can break a caller, after it has been
  deprecated (with a `DeprecationWarning`) for at least one minor release of LLMDyno.

A snapshot of every public name and signature is checked by the test suite (`tests/test_public_api.py`), so the
surface can't change by accident. Check the version at start-up:

```python
major = int(llmdyno.API_VERSION.split(".")[0])
assert major == 1, f"built for LLMDyno API 1.x, found {llmdyno.API_VERSION}"
```

Dictionaries that are part of the contract carry their own version: `launch_spec()` has `spec_version` and
`machine()` has `summary_version`. A new key can appear in them at any time; a key changes meaning or disappears only
with a new version number.

Modules whose names start with an underscore, and everything under `llmdyno.services`, `llmdyno.api`, `llmdyno.runner`,
`llmdyno.db`, `llmdyno.config`, `llmdyno.secrets` and the other engine packages, are internal: they change without
notice.

## Run a profile your own way

`Profile.launch_spec(harness)` says exactly how LLMDyno would run a profile with a harness, built from the code a
benchmark run uses, so an application can run the same thing with its own scheduling:

```python
spec = llmdyno.profile("Qwen 27B 48k").launch_spec("pi", proxy="myapp-llm", session_id="chat-42")
```

| Key | What it holds |
|---|---|
| `spec_version` | `1`. |
| `kind`, `api_style`, `model_name` | Local or cloud, the API the harness speaks, and the model id to request (`local-model` for llama-server). |
| `local` | For local profiles: the model file (`model_path`, `model_exists`), `server.args` (the full llama-server command line), `server.host` and `server.port`, `placement` (what the automatic settings resolved to: `moe_placement`, `n_cpu_moe`, `moe_cache_mib`, `mtp`, `mtp_draft_max`, `load_mode`, `cpu_tensors`, `margin_mib`, `notes`, and `basis`, the free memory it was sized against and the servers counted as free), and `llama_cpp` (whether the installed build knows the model's architecture). `server.args` is null with `server.error` set when llama.cpp isn't installed. |
| `proxy` | The run proxy: `script` (llm_proxy.py, standard library only), `dir`, `alias` and `port`, `upstream`, and `env`, the environment to start it with: prices, budget ledgers, extra headers, and for Claude models the thinking settings below. `ledger_dir` is the host folder to mount at `/budget` so spend counts toward LLMDyno's budgets. |
| `provider` | For cloud profiles: id, name, vendor, budget and spend so far. |
| `thinking`, `effort` | For Claude models: `"adaptive"` when the model refuses thinking budgets, and the effort the proxy sends. |
| `profile` | The profile's id, name, settings, pricing, context and output limit. |
| `harness` | Its image, home and workspace folders, the `files` to write into its home folder, its `env`, and `command_first` and `command_continue` (stage 1 and later stages; `$PROMPT` holds the prompt). |

For local profiles, `server.args` carries the speed settings a benchmark run would use: MTP drafting with the model's
own head, the MoE expert cache or layer placement, `--load-mode none` and CPU-side token tables (see
[the Library guide](LIBRARY.md#speed-mtp-drafting-the-expert-cache-and-loading)). They are sized against the
machine, not against your own server: the llama-server listening on `port` that serves this profile's model file
(asked through its `/props`), and any llama-server LLMDyno started itself, count as free, while memory held by other
programs (the desktop, a game, another app's server) counts as taken. So asking again while the server from the last
answer runs returns the same `server.args`, and comparing arguments to decide whether to restart is safe. Small
drifts (the desktop taking a few hundred MiB) keep the remembered answer; a real change in what other programs hold
gives a new one. `local.placement.basis` says what an answer was based on:

```python
spec["local"]["placement"]["basis"]
# {"vram_free_mib": 15400, "ram_free_mib": 60024, "reused": False,
#  "excluded": [{"pid": 15316, "port": 18180, "why": "serves this profile's model", "vram_mib": 14032, "ram_mib": 18081}]}
```

VRAM per process comes from Windows' GPU counters, or `nvidia-smi` on Linux; RAM is the server's private working
set (available RAM already counts the model file's cache, so the RAM figure can be generous). If llama-server refuses
to start with MTP drafting, drop `--spec-type draft-mtp` and the `--spec-draft-*` arguments; LLMDyno's own runner
does that by itself.

The API key is not in the spec. `launch_spec(include_key=True)` adds it as `proxy.key`, in-process only: over the web
API keys never leave the server, so the call raises `ForbiddenError` there. Start the proxy with that key as
`UPSTREAM_API_KEY`.

### The run proxy and Claude

The proxy sits between a harness and the model. Besides recording the transcript and enforcing budgets, it keeps
Anthropic requests acceptable to current Claude models:

- Claude Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5, and the Fable and Mythos models refuse thinking budgets
  (`thinking: {"type": "enabled", "budget_tokens": N}`, a 400). The proxy rewrites them to
  `{"type": "adaptive"}`.
- The profile's reasoning effort goes to `output_config.effort`, which harnesses don't write.
- A thinking block replayed after the conversation changed (a new system prompt, an edited earlier turn) makes the API
  refuse the request. The proxy strips the thinking blocks, sends the request once more, and strips the same blocks
  from later requests up front.

Which models think adaptively is asked of the provider's Models API and kept for a week; without one, the model's name
decides. LLMDyno's own calls (judging, quick tests) follow the same rules. If your application talks to Claude
directly, keep its system prompt fixed for a conversation, and add later instructions as mid-conversation
`role: "system"` messages, so its thinking stays valid.

## Keys

API keys are kept per system (see [Configuration](CONFIGURATION.md#secrets)): DPAPI on Windows, the Keychain on macOS,
the Secret Service on Linux, and an owner-only file where none of those exists. For an application with a vault of its
own, two ways keep keys out of LLMDyno's storage entirely:

```python
with llmdyno.session_keys({"anthropic": vault.get("anthropic"), "prov_8f2c…": vault.get("work-openai")}):
    llmdyno.bench(...)          # every call in this process that needs those keys finds them
```

- `llmdyno.session_keys({provider: key})` hands keys over for the process, by provider id, name or vendor, and drops
  them when the `with` block ends. Nothing is written.
- `LLMDYNO_SECRETS=memory` makes LLMDyno write no key anywhere. A provider with no key then uses its vendor's usual
  environment variable (`ANTHROPIC_API_KEY`, …) at the moment it needs one, so a server started with those variables
  set works for the dashboard and the command line too.

## Providers, profiles and models

| To | Call |
|---|---|
| Add a provider, with headers sent on every request (a workspace id, a gateway's routing header) | `llmdyno.add_provider(vendor, api_key=, budget_usd=, headers=)`; change them with `Provider.update(headers=)` |
| Make a profile on a provider you already have | `llmdyno.provider(id_or_name).cloud_model(model, reasoning_effort=…)` |
| Make a cloud profile, creating the provider if needed | `llmdyno.cloud_model(vendor, model, …)` |
| Make a local profile from a file or a download | `llmdyno.local_model(repo, quant=)` or `local_model(path=)`; `Model.profile()` for a model already here |
| Check the fit before downloading | `llmdyno.estimate(repo, quant, ctx=)`: the verdict, warnings, projected speed, and `check.llama_cpp`, whether the installed llama.cpp can load it |
| Know where things are | `llmdyno.paths()`: data folder, run proxy script, llama.cpp, ports, harness images |
| Describe the machine | `llmdyno.machine()`: OS, CPU, RAM, GPUs with memory and bandwidth, Docker with buildx |
| Follow a plan | `llmdyno.plan(id).refresh().to_dict()`, `llmdyno.watch(plan)` |

[examples/build_on_llmdyno.py](https://github.com/speak2jerome/llmdyno/blob/main/examples/build_on_llmdyno.py) puts
the version check, `machine()`, `paths()`, `llama_cpp_status()` and `launch_spec()` together in one short script.

## Coming from internals

If your integration used LLMDyno's internals, these are the public replacements:

| Internal | Public |
|---|---|
| `llmdyno.sdk._core.call(...)` | The library call for it (the [web API map](reference/web-api.md) lists one for every operation) |
| `runner.executor.load_profile`, `endpoint`, `run_ctx`, `harnesses.catalog.get`, `inference.llamacpp.server_args`, `profiles.launch_params` | `Profile.launch_spec(harness)` |
| `sdk.profiles._upsert_profile` with a provider id | `Provider.cloud_model(model, …)` |
| Patching `secrets.get` with handed-over keys | `llmdyno.session_keys()`, or `LLMDYNO_SECRETS=memory` |
| Reading a key back out of `secrets` to move it into a vault | Not needed: keys are in the OS keyring on macOS and Linux now; to keep them out of LLMDyno, use the two ways above |
| Patching `providers.registry.auth_headers` for extra headers | `Provider.update(headers=…)`; the proxy and the connection test send them |
| `config.DATA`, `llamacpp.installed()`, the proxy folder | `llmdyno.paths()` |
| `system.specs.detect()` and guessing its keys | `llmdyno.machine()` |
| `db.init()` before calling the library | Nothing: the first call opens the data folder (`llmdyno.init(folder)` to choose one) |
| Deciding per Claude model whether it takes a thinking budget | The proxy decides (see above); `launch_spec()["thinking"]` reports it |
| Capping projected speeds that couldn't be right | `estimate()` now leaves out draft heads and counts a cost per layer |
