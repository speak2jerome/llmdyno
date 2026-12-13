# Troubleshooting

Most problems show up in one of four places: the **Setup** page (or `llmdyno doctor`), the plan's preflight, the
**Activity** page (every background job keeps its log), and a run's **Logs** tab. Start there; the sections below
cover what they most often say.

## Docker

**"Docker is not running: start Docker Desktop (or the docker service) and try again."**
On Windows and macOS, "Start Docker Desktop" on the Setup page (or `llmdyno start-docker`) starts it; it takes about a
minute. On Linux, start the service (`sudo systemctl start docker`).

**Docker Desktop doesn't start on Windows.** A crashed Docker Desktop can leave stale socket folders behind that stop
the next start. When LLMDyno finds them, the Setup page offers "Fix Docker Desktop start-up" (`llmdyno repair-docker`),
which moves those folders aside; images, containers and settings are untouched. Avoid Docker Desktop's "Reset to
factory defaults", which deletes every image.

**"permission denied" talking to Docker on Linux.** Add your user to the `docker` group (`sudo usermod -aG docker
$USER`), then log out and in again.

**"docker build failed with exit code 125 … Docker refused the build command itself."** Docker without the buildx
plugin (common with Homebrew's `docker` and some Linux packages) doesn't know newer build flags. LLMDyno checks for
buildx and builds without those flags when it is missing, so this should not happen any more; if it does, install
buildx: Docker Desktop includes it, Homebrew has `brew install docker-buildx` (follow its note about the plugin
folder), and Linux distributions package it as `docker-buildx-plugin` or `docker-buildx`. The Setup page has a
"Docker buildx" row, and the error ends with the last lines Docker printed.

**Runs fail with out-of-memory errors inside the sandbox.** Give Docker Desktop more memory (at least 8 GB; on Windows
it is the WSL 2 limit). The Setup page shows the current limit and how to raise it.

**SWE-bench is very slow on an ARM machine.** Its task images are x86-64 only and run under emulation (Rosetta in
Docker Desktop on Apple Silicon, QEMU on Linux), two to five times slower. That is expected; the preflight warns about
it.

## Local models and llama.cpp

**"llama.cpp is not installed; install it on the Setup page."** Download and install it there, or point LLMDyno at
your own build with "Use an existing folder" (`llmdyno use-llama-cpp PATH`). `llmdyno setup --llama-cpp cuda-13` (or
`cuda-12`, `vulkan`, `metal`, `cpu`, …) picks a build.

**The CUDA 13 build is marked as not usable.** It needs NVIDIA driver 580 or newer. Update the driver, or use the
CUDA 12 build.

**"llama-server exited during load" or "did not become ready".** Open the run's **Logs** tab (or `Run.server_log()`):
the llama-server log says why. The usual causes are not enough memory (see below), a context size the model doesn't
support, or a GGUF file this llama.cpp build is too old for (update llama.cpp, below).

**"llama.cpp … is … builds behind the newest release".** llama.cpp publishes new builds every day, and LLMDyno
compares yours with the newest one (asked of GitHub at most every six hours). From 200 builds behind, about a week,
the Setup page shows "Update to …", `llmdyno doctor` lists it and a plan's preflight warns. The update downloads the
newest release of the same build (CUDA 13, Metal, …) and switches to it, keeping the previous LLMDyno-installed build
and deleting older ones. From the command line: `llmdyno update-llama-cpp` (`--variant cuda-12` to pick another
build); from Python: `llmdyno.update_llama_cpp()`; `llmdyno.llama_cpp_status()` says where you stand. If you
pointed LLMDyno at your own folder, the update installs a release into the data folder and leaves yours alone. It is
refused while a plan or quick test has a model loaded, and every local run records the build it used, so update
between comparisons.

**"The installed llama.cpp … does not know …, so it can't load this model."** The model uses an architecture or
tokenizer newer than your llama.cpp build (a new model family's pre-tokenizer, for example). The fit check, the
profile check and the plan preflight look for it in the installed llama.cpp before you download or run anything.
Update llama.cpp on the Setup page (or `llmdyno update-llama-cpp`); if the newest build still lacks it, llama.cpp
doesn't support that model yet. When the check can't read the build (a custom build with an unusual layout), it says
nothing rather than guessing.

**"… is a draft head for speculative decoding, not a model to run on its own".** Some repositories ship MTP or EAGLE
heads (files with `mtp`, `eagle`, `draft` or `medusa` in the name) next to the model. They speed up a model they are
paired with and can't be benchmarked alone. The quick fit leaves them out, and importing a folder skips them.

**The projected speed looks too high, or too low.** The projection adds up the bytes read per generated token, on the
GPU and from system RAM (with the expert cache's share served from the GPU), divides by effective bandwidth, adds a
fixed cost per layer, and multiplies by the speed-up measured for MTP drafting. It was fitted on an RTX 5080 with
llama.cpp b13171; a different GPU, driver, build or text (draft acceptance depends on it) moves it either way. The
quick test measures the real speed.

**"port 18180 is used by …".** Another program holds llama-server's port. Change the llama-server port in Settings.

**The profile is projected to spill or run out of memory.** In the profile editor, the Memory fit panel offers fixes:
a q8_0 KV cache, a shorter context, or moving MoE experts or layers to the CPU. Close programs that hold VRAM
(browsers and games use a lot); LLMDyno re-measures free VRAM right before every model load, so a run can fail even
though the profile fitted when you made it.

**Benchmarks are much slower than expected on Windows.** Check for a "spilled to RAM" badge on the run or profile.
When VRAM runs out, the NVIDIA driver moves memory into system RAM instead of failing, and the model runs five to
twenty times slower. A placement can fit after loading and still spill once a long prompt grows llama.cpp's buffers
(measured: 103 tok/s with an empty context, 58 after 15k tokens), which is why LLMDyno keeps a safety margin free
(1 GB by default; raise it in the profile editor, or `fit_margin_mib=`, if runs still spill) and why the quick test
sends a 15k-token prompt. LLMDyno refuses to load a profile that would spill unless the plan allows it, and flags runs
where spill happened anyway. In the NVIDIA Control Panel, setting "CUDA - Sysmem Fallback Policy" to "Prefer No
Sysmem Fallback" makes the driver fail instead.

**Task Manager shows gigabytes of "shared GPU memory" with a mixture of experts, but nothing is slow.** With the
experts in system RAM and the model loaded without a memory map, Windows counts that RAM as shared GPU memory (14 GB
for Qwen4-35B-A3B with the expert cache). It is not a spill: the driver spills only once dedicated VRAM is full, and
LLMDyno flags spill only when VRAM is full and decoding slows down.

**Prompts are slower with the expert cache.** Expected: keeping the experts in system RAM with a GPU cache of the
busiest makes generation faster but processes prompts about three times slower (Qwen4-35B-A3B: about 800 instead of
2,800 tokens a second). For prompt-heavy work, set "Where the experts go" to "By layer" (`moe_placement="layers"`).

**"llama-server would not start with MTP drafting, so it runs without it".** The installed llama.cpp turned down
the model's multi-token-prediction head (an older build, or a model whose MTP layer it doesn't support). The run
carries on without drafting. Update llama.cpp, or set MTP to Off to skip the attempt.

**Sandboxes can't reach llama-server (Linux with Colima or another Docker VM).** llama-server listens on Docker's
bridge gateway on Linux, which a Docker running in a VM may not reach. Set `llama_bind_host` in `settings.json` (see
[Configuration](CONFIGURATION.md)) to an address the VM can reach.

## Downloads

**"this repository is gated or private".** Add a Hugging Face token (Settings, or `llmdyno set-hf-token`) and accept
the model's terms on huggingface.co with the same account.

**"checksum mismatch … the partial file was removed, retry the download".** The file arrived damaged. Download it
again; it starts from scratch.

**"not enough disk space".** The message says how much is needed and free. Free space, or move the models folder to
another disk in Settings (files already downloaded are not moved).

**A download stopped.** Downloads resume where they stopped: **Resume** on the Models page (Downloads tab), or
`model.resume()`.

## Cloud providers

**"no API key for …".** Add a key on the Cloud providers page, pass `api_key=`, or set the provider's environment
variable (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, …; the full list is in [Configuration](CONFIGURATION.md)).

**Runs stop with a budget error.** The proxy refuses requests once a provider's budget (or the plan's) is used up.
Raise the budget on the provider card, or **Reset spend counter** if the spend was from earlier work; the provider
still bills what was used. Judging and quick tests count toward the provider's spend too.

**Rate limits (429) or upstream errors (502).** The provider refused or failed the request. Lower the plan's "Cloud runs
in parallel", wait, or check the provider's status page. **Test** on the provider card checks the key and the endpoint.

**Claude answers 400: "thinking.type.enabled is not supported" or "budget_tokens".** Claude Opus 4.7 and later, Sonnet
5 and later, Haiku 5.5 and the Fable and Mythos models accept only adaptive thinking. LLMDyno's run proxy and its own
calls rewrite thinking budgets to `{"type": "adaptive"}` and send the profile's reasoning effort as
`output_config.effort`. If you still see this, the harness or proxy is from an older LLMDyno: rebuild the harness image
on the Harnesses page. Opus 5.5 and Sonnet 5.5 also refuse `"disabled"`; the proxy drops it after the first refusal.

**Claude answers 400: "Invalid `signature` in `thinking` block".** A thinking block from earlier in the conversation was
sent back after the conversation changed (the system prompt or an earlier turn was edited), and the API no longer
accepts it. The run proxy removes the thinking blocks and sends the request once more, so runs carry on; the request
is marked `repaired` in the run's proxy log. In your own application, keep the system prompt fixed for a conversation.

**The key storage row on the Setup page says "plain text in secrets.json".** No working key store was found (common on
a Linux server without a desktop session). Keys are in a file only your user can read. Install and unlock a Secret
Service (`gnome-keyring`, or KWallet) and restart LLMDyno to move them there, or set `LLMDYNO_SECRETS=memory` and give
keys through environment variables. See [Configuration](CONFIGURATION.md#secrets).

**"… speaks openai-responses; … offers …".** The harness and the provider share no API. The plan builder's
compatibility grid shows which pairs work; pick another harness (Pi and OpenCode speak all three APIs).

## Plans and runs

**The plan won't start.** The preflight lists what blocks it, most with a button to fix it: an image not built,
Docker not running, a model not downloaded, a missing key. From Python, `PreflightError.problems` has the same list.

**"Some profiles carry serious risks".** A profile is projected to spill or run out of memory. Fix the profile, or
tick "I understand" (`acknowledge_risks=True`) to run anyway with the results flagged.

**Runs failed.** Open a failed run: the **Logs** tab has the harness's output per stage, the **Transcript** shows what
the model did, and the error is at the top. Common causes are a timeout (raise the plan's timeout multiplier for slow
models), a model that doesn't call tools, and the memory problems above. **Retry failed** on the plan runs them again.

**"interrupted by a server restart".** LLMDyno was stopped while the plan ran. Its finished runs are kept and the plan
is paused: **Resume** continues it.

**"The untouched workspace already passes …" when validating a benchmark.** The hidden tests don't measure the agent's
work: the starter code already passes them. See [Writing a benchmark](BENCHMARKS.md#validation).

**"The reference_command exited with code …" when validating a benchmark.** The command that builds the reference
solution's outputs (a training script, say) failed in the sandbox. It runs offline, as the agent's own commands do,
for at most `reference_timeout_s` seconds; the validation log shows its output.

## Results

**The Results page is empty.** It shows finished runs only. The bundled sample is left out once you have plans of your
own; pick it in the Plans filter, or with `results(include_sample=True)`.

**"Not a like-for-like comparison".** The configurations ran different benchmarks, so their scores don't compare.
"Only shared benchmarks" keeps the ones all of them ran.

**Scores differ from another machine's.** Check the weights (Results page or `results()`), the pass threshold and the
efficiency reference: they change the final score. Every run also records the LLMDyno version that scored it.

## Remote access

**401, or "refused the connection".** The request needs the access token. It was printed once when the server first
started with `--host`; `llmdyno token --show` on the server prints it again, `--link` gives a sign-in link, and
`--rotate` makes a new one. On a network you control, `llmdyno serve --trust` drops the token for its machines (see
[A trusted network](REMOTE.md#a-trusted-network)).

**`llmdyno token` prints a token the server rejects.** The token belongs to a data folder. Since 0.7, `llmdyno token`
finds the folder of the server running on this machine and says which one it used; with several servers it asks for
`--data`. Older versions used the default folder unless `LLMDYNO_DATA` was set.

**401 on the server's own machine.** Open it as `http://127.0.0.1:8777` or `http://localhost:8777`. A request that
names the machine any other way (its host name or LAN address) counts as remote and needs the token.

**"LLMDyno refused a request from the web page at …" (403).** A page from another website tried to use LLMDyno through
your browser, and was refused. If it was your own tool, call the API from a program instead of a web page, or serve
the page from `localhost`.

**Requests through a reverse proxy need no token.** The proxy isn't sending `X-Forwarded-For`; see
[Remote mode](REMOTE.md#https-and-reverse-proxies).

**Live updates don't arrive.** Something blocks the WebSocket at `/ws` (a proxy without WebSocket support, for
example). The dashboard shows "Reconnecting…"; the library and the JS client fall back to polling for status changes.

## JavaScript and npx

**`npx llmdyno` says it found no way to run LLMDyno.** Install LLMDyno with pip, or install uv or pipx; or point
`LLMDYNO_PYTHON` at a Python that has LLMDyno. `LLMDYNO_LAUNCHER_DRY_RUN=1 npx llmdyno` shows what it would run.

**"the server runs LLMDyno X and this client is Y".** The npm client and the server differ in their first two version
numbers. Install the matching versions (`npm install llmdyno@X`).

**The client fails in a browser.** The server sends no CORS headers, so the client works in a browser only on pages the
LLMDyno server serves itself. Use it from Node.

## The library

**`TypeError: … unknown … setting`.** A profile setting name is misspelt; the message lists the known ones.

**Plans from a script and the dashboard collide.** Running plans from a script and from the web app at the same time
on one machine is not supported: both would load models onto the same GPU. Start plans from one place, or drive the
running server from the script with `llmdyno.connect("http://127.0.0.1:8777")`.

**Nothing happens until Ctrl+C.** `bench()` waits for the plan; `bench(..., wait=False)` returns the plan at once.

## Getting help

Open an [issue](https://github.com/speak2jerome/llmdyno/issues) with the output of `llmdyno --version` and
`llmdyno doctor`, what you did, and the error. A run's **Logs** tab is usually the most useful thing to include.
Agents never see your API keys, so their logs can't contain them, but read what you paste anyway. Report security problems privately, as described in
[SECURITY.md](https://github.com/speak2jerome/llmdyno/blob/main/SECURITY.md).
