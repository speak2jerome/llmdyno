"""Use LLMDyno as the foundation of your own application: check the API version you were built for, describe the
machine, see whether llama.cpp is current, and get everything needed to run a profile with your own scheduling.

    python examples/build_on_llmdyno.py                  # machine, paths and llama.cpp status
    python examples/build_on_llmdyno.py "Qwen 27B 32k"   # plus that profile's launch spec for the Pi harness

Needs no Docker, GPU, keys or network (the llama.cpp check asks GitHub when it can and says nothing when it can't).
See docs/BUILDING_ON.md."""
import json
import sys

import llmdyno

# 1. Fail early on an API this program wasn't written for: the major part changes only after a deprecation.
major = int(llmdyno.API_VERSION.split(".")[0])
assert major == 1, f"built for LLMDyno API 1.x, found {llmdyno.API_VERSION}"
print(f"LLMDyno {llmdyno.__version__}, API {llmdyno.API_VERSION}")

# 2. The machine in a stable shape, and where LLMDyno keeps things.
m = llmdyno.machine()
gpu = m["primary_gpu"] or {}
print(f"{m['os']['name']} · {m['cpu']['name']} · {m['ram_gb']} GB RAM · "
      f"{gpu.get('name', 'no GPU')} {gpu.get('vram_gb') or ''}{' GB' if gpu.get('vram_gb') else ''}")
paths = llmdyno.paths()
print(f"data folder: {paths['data_dir']}\nrun proxy:   {paths['proxy_script']}")

# 3. Is the llama.cpp in use current? update_llama_cpp() would install the newest release.
st = llmdyno.llama_cpp_status()
if not st["installed"]:
    print("llama.cpp: not installed (llmdyno.setup() installs it)")
else:
    behind = f", {st['behind']} builds behind {st['latest']}" if st["behind"] else ""
    print(f"llama.cpp:   {st['version']} ({st['backend']}){behind}{'  <- update recommended' if st['outdated'] else ''}")

# 4. Everything needed to run a profile yourself: llama-server's command line, the run proxy and the harness.
if len(sys.argv) > 1:
    spec = llmdyno.profile(sys.argv[1]).launch_spec("pi", proxy="myapp-llm", session_id="demo")
    local = spec.get("local") or {}
    print(json.dumps({"kind": spec["kind"], "model_name": spec["model_name"], "thinking": spec.get("thinking"),
                      "llama_server": (local.get("server") or {}).get("args"),
                      "proxy_env": sorted((spec["proxy"].get("env") or {})),
                      "harness_first_command": spec["harness"]["command_first"]}, indent=2))

# Keys from your own vault, for this process only (nothing is written):
#     with llmdyno.session_keys({"anthropic": my_vault.get("anthropic")}):
#         llmdyno.bench(...)
