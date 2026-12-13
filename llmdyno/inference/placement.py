"""How a local profile runs on this machine: where a mixture-of-experts model's experts live, whether the model's own
multi-token-prediction (MTP) head drafts tokens, and how the file is loaded.

A profile stores choices (`moe_placement`, `mtp`, `load_mode`, each "auto" by default); `resolve()` turns them into
concrete settings for one GPU, from the model's GGUF metadata, the free VRAM, the RAM and what the installed llama.cpp
offers. `llamacpp.server_args()` then writes the flags. Everything here is arithmetic, so it is tested without a GPU.

The numbers behind the defaults were measured on an RTX 5080 16 GB with llama.cpp b13171 (CHANGELOG, 0.8.0):
- MTP drafting doubles a dense model's decode speed when the whole model is on the GPU (Qwen3.8-27B, n-max 4), and
  adds about a quarter for a mixture of experts whose experts live in RAM (Qwen4-35B-A3B with the expert cache,
  n-max 2). With the card full, MTP made a model slower, so it only goes on when the spill margin still holds.
- For a mixture of experts that does not fit, keeping every expert in RAM with a GPU cache of the busy ones
  (`--moe-cache-mib`) generates faster than moving whole layers' experts to the CPU (`--n-cpu-moe N`), but processes
  prompts about three times slower.
- With tensors on the CPU, `--load-mode none` (no memory map) is faster for both prompts and generation."""
from __future__ import annotations

import math

MIB = 2**20
MTP_MODES = ("auto", "on", "off")
PLACEMENTS = ("auto", "gpu", "layers", "cache")
LOAD_MODES = ("auto", "mmap", "none")
DEFAULT_MARGIN_MIB = 1024        # kept free on the GPU: the Windows driver spills instead of failing below that
DRAFT_UBATCH_CPU_EXPERTS = 128   # a small draft batch spares VRAM when the experts are in RAM (Unsloth's setting)
MIN_CACHE_MIB = 1024             # below this an expert cache helps too little to be worth its prompt-speed cost
RAM_RESERVE_MIB = 6144           # left for the OS, the server's own buffers and the benchmark's containers


def draft_default(meta, experts_on_cpu):
    """Tokens to draft per step. Measured: 4 for a dense model on the GPU (Qwen3.8-27B: 2 → 120, 3 → 122,
    4 → 130 tok/s), 2 for a mixture of experts whose experts are in RAM (more drafts mean more experts to verify).
    A mixture of experts wholly on the GPU sits between the two; 3 is not measured."""
    if not meta.get("expert_count"):
        return 4
    return 2 if experts_on_cpu else 3


def has_mtp(meta):
    return int(meta.get("nextn_layers") or 0) > 0


def mtp_supported(meta, caps):
    """The installed llama.cpp can draft with this model's MTP head."""
    return has_mtp(meta) and bool((caps or {}).get("mtp"))


def resolve(meta, params, free_mib, caps, ram_avail_mib=None, unified=False):
    """Concrete settings for `params` on a GPU with `free_mib` free (desktop already excluded). Returns the params
    with concrete values (moe_placement gpu/layers/cache, n_cpu_moe, moe_cache_mib, mtp on/off, mtp_draft_max,
    spec_draft_ubatch, load_mode, cpu_tensors) and a `placement` report: what was chosen, why, and the alternatives."""
    from .. import memory

    caps = caps or {}
    p = dict(params)
    notes = []
    margin = int(p.get("fit_margin_mib") if p.get("fit_margin_mib") is not None else DEFAULT_MARGIN_MIB)
    budget = (free_mib or 0) - margin
    moe = bool(meta.get("expert_count"))
    n_layer = int(meta.get("n_layer") or 0)
    on_gpu = p.get("gpu_layers", "all") in ("all", None, -1, 999)

    # --- MTP: may it run at all?
    want_mtp = p.get("mtp", "auto")
    mtp_ok = mtp_supported(meta, caps) and on_gpu and want_mtp != "off"
    if want_mtp == "on" and not mtp_ok:
        notes.append("MTP is on but " + ("the model has no MTP head" if not has_mtp(meta) else
                     "the installed llama.cpp has no draft-mtp" if not caps.get("mtp") else
                     "layers are on the CPU") + ", so it is off")

    def gpu_need(q):
        return memory.estimate(meta, q)["gpu_total"]

    # --- where the experts go
    chosen = p.get("moe_placement") or "auto"
    if not moe or unified or not on_gpu:
        chosen = "gpu"
    alternatives = []
    if moe and chosen in ("auto", "cache", "layers", "gpu"):
        base = {**p, "moe_cache_mib": 0, "mtp": "off"}
        fits_all = gpu_need({**base, "n_cpu_moe": 0}) <= budget
        layers_n = 0 if fits_all else _min_cpu_layers(meta, base, budget, gpu_need)
        if chosen == "layers" and p.get("n_cpu_moe"):
            layers_n = int(p["n_cpu_moe"])
        cache_mib = 0
        if caps.get("moe_cache"):
            cache_mib = _cache_size(meta, {**base, "n_cpu_moe": n_layer}, budget, gpu_need, p.get("moe_cache_mib"))
        if chosen == "auto":
            if fits_all:
                chosen = "gpu"
            elif cache_mib >= MIN_CACHE_MIB:
                chosen = "cache"
            else:
                chosen = "layers"
        if not fits_all:
            alternatives.append({"moe_placement": "layers", "n_cpu_moe": layers_n})
            if caps.get("moe_cache"):
                alternatives.append({"moe_placement": "cache", "n_cpu_moe": n_layer, "moe_cache_mib": cache_mib})
        if chosen == "cache" and not caps.get("moe_cache"):
            notes.append("the installed llama.cpp has no expert cache (--moe-cache-mib), so experts move by layer")
            chosen = "layers"
        if chosen == "gpu":
            p.update(n_cpu_moe=0, moe_cache_mib=0)
        elif chosen == "layers":
            p.update(n_cpu_moe=layers_n, moe_cache_mib=0)
        else:
            p.update(n_cpu_moe=n_layer, moe_cache_mib=cache_mib)
    elif not moe:
        p.update(n_cpu_moe=0, moe_cache_mib=0)
    p["moe_placement"] = chosen if moe else "gpu"
    experts_on_cpu = moe and (p.get("n_cpu_moe") or 0) > 0

    # --- MTP: does the draft fit next to the chosen placement?
    p["mtp"] = "off"
    p["mtp_draft_max"] = None
    p["spec_draft_ubatch"] = None
    if mtp_ok:
        n_max = int(params.get("mtp_draft_max") or draft_default(meta, experts_on_cpu))
        trial = {**p, "mtp": "on", "mtp_draft_max": n_max,
                 "spec_draft_ubatch": DRAFT_UBATCH_CPU_EXPERTS if experts_on_cpu else None}
        if p["moe_placement"] == "cache" and not params.get("moe_cache_mib"):
            # the cache gives up what the draft needs
            trial["moe_cache_mib"] = max(0, int((p["moe_cache_mib"] - _mtp_cost_mib(meta, trial) /
                                                 memory.EXPERT_CACHE_OVERHEAD) // 256 * 256))
        if gpu_need(trial) <= budget or want_mtp == "on":
            p.update({k: trial[k] for k in ("mtp", "mtp_draft_max", "spec_draft_ubatch", "moe_cache_mib")})
            if gpu_need(trial) > budget:
                notes.append("MTP is on although it leaves less than the safety margin free")
        else:
            notes.append(f"MTP drafting is off: it needs about {_mtp_cost_mib(meta, trial)} MiB more than the "
                         f"{budget + margin} MiB free less the {margin} MiB margin")

    # --- loading: no memory map when tensors live on the CPU, if the RAM allows it
    cpu_tensors = ["per_layer_token_embd"] if (meta.get("per_layer_embd_bytes") or 0) and caps.get("override_tensor") else []
    p["cpu_tensors"] = cpu_tensors
    want_load = p.get("load_mode") or "auto"
    if p.get("no_mmap"):                     # the setting older profiles used
        want_load = "none"
    if want_load == "auto":
        on_cpu = experts_on_cpu or bool(cpu_tensors)
        if on_cpu and caps.get("load_mode"):
            resident = memory.estimate(meta, {**p, "load_mode": "none"})["cpu_total"]
            if ram_avail_mib is None or resident + RAM_RESERVE_MIB <= ram_avail_mib:
                want_load = "none"
            else:
                want_load = "mmap"
                notes.append(f"kept the memory map: loading everything would need {resident / 1024:.1f} GB of RAM "
                             f"and {(ram_avail_mib or 0) / 1024:.1f} GB is free")
        else:
            want_load = None
    p["load_mode"] = want_load

    report = {"moe_placement": p["moe_placement"], "n_cpu_moe": p.get("n_cpu_moe") or 0, "n_layer": n_layer,
              "moe_cache_mib": p.get("moe_cache_mib") or 0, "mtp": p["mtp"] == "on",
              "mtp_draft_max": p.get("mtp_draft_max"), "load_mode": p["load_mode"], "cpu_tensors": cpu_tensors,
              "margin_mib": margin, "notes": notes, "alternatives": alternatives}
    p["placement"] = report
    return p


# A remembered answer is kept while the basis stays near the one it was made for. Small drifts (the desktop taking
# 100 MiB more, the few MiB a llama-server's own counter differs from an idle reading) must not flip the 256 MiB
# rounding of the expert cache, which would make an application restart a running server for nothing. Less free
# memory than this tolerance means other programs really took it, and the answer is made again; the spill margin
# is never loosened by more than the decrease tolerance.
STABLE_DECREASE_MIB = 256
STABLE_INCREASE_MIB = 768
STABLE_RAM_DECREASE_MIB = 2048
STABLE_RAM_INCREASE_MIB = 8192
RESOLVED_KEYS = ("moe_placement", "n_cpu_moe", "moe_cache_mib", "mtp", "mtp_draft_max", "spec_draft_ubatch",
                 "load_mode", "cpu_tensors")


def resolve_stable(meta, params, free_mib, caps, ram_avail_mib=None, unified=False, key=None, basis=None):
    """resolve(), remembering the answer per model file (key) in <data>/cache/placements.json: the same settings,
    llama.cpp features and roughly the same free memory return the same answer. The placement report carries the
    basis it was made on (`basis`: vram_free_mib, ram_free_mib, excluded, reused)."""
    import hashlib
    import json
    import time

    from .. import config
    fresh = resolve(meta, params, free_mib, caps, ram_avail_mib, unified)
    basis = {**(basis or {}), "vram_free_mib": round(free_mib or 0),
             "ram_free_mib": round(ram_avail_mib) if ram_avail_mib is not None else None}
    if not key:
        fresh["placement"] = {**fresh["placement"], "basis": {**basis, "reused": False}}
        return fresh
    sig = hashlib.sha1(json.dumps([{k: v for k, v in params.items() if k != "placement"},
                                   {k: v for k, v in (caps or {}).items() if k != "assumed"}, bool(unified)],
                                  sort_keys=True, default=str).encode()).hexdigest()
    path = config.DATA / "cache" / "placements.json"
    try:
        store = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        store = {}
    prev = store.get(str(key))
    if prev and prev.get("sig") == sig and _within(free_mib, prev.get("vram"), STABLE_DECREASE_MIB,
                                                    STABLE_INCREASE_MIB) and \
            _within(ram_avail_mib, prev.get("ram"), STABLE_RAM_DECREASE_MIB, STABLE_RAM_INCREASE_MIB):
        out = {**params, **prev["resolved"]}
        out["placement"] = {**prev["placement"], "basis": {**basis, "reused": True,
                                                           "decided_on": {"vram_free_mib": prev.get("vram"),
                                                                          "ram_free_mib": prev.get("ram")}}}
        return out
    store[str(key)] = {"sig": sig, "vram": round(free_mib or 0),
                       "ram": round(ram_avail_mib) if ram_avail_mib is not None else None,
                       "resolved": {k: fresh.get(k) for k in RESOLVED_KEYS}, "placement": fresh["placement"],
                       "at": time.time()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store), encoding="utf-8")
    except OSError:
        pass
    fresh["placement"] = {**fresh["placement"], "basis": {**basis, "reused": False}}
    return fresh


def _within(now, then, decrease, increase):
    if now is None or then is None:
        return now is None and then is None
    return then - decrease <= now <= then + increase


def _min_cpu_layers(meta, q, budget, gpu_need):
    """Fewest layers whose experts must move to the CPU (--n-cpu-moe N) to fit."""
    n_layer = int(meta.get("n_layer") or 0)
    lo, hi = 0, n_layer
    while lo < hi:
        mid = (lo + hi) // 2
        if gpu_need({**q, "n_cpu_moe": mid}) <= budget:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _cache_size(meta, q, budget, gpu_need, fixed=None):
    """The expert cache takes what is left after everything else, rounded down to 256 MiB, and never more than
    the experts themselves."""
    from .. import memory
    if fixed:
        return int(fixed)
    left = (budget - gpu_need({**q, "moe_cache_mib": 0})) / memory.EXPERT_CACHE_OVERHEAD
    experts = sum(meta.get("expert_bytes") or []) / MIB
    return int(max(0, min(left, experts)) // 256 * 256)


def _mtp_cost_mib(meta, q):
    from .. import memory
    return int(math.ceil(memory.mtp_bytes(meta, q) / MIB))


def flags(p, caps=None):
    """llama-server flags for the settings resolve() made concrete (only what the installed build understands)."""
    caps = caps or {}
    a = []
    if p.get("moe_placement") == "cache" and p.get("moe_cache_mib"):
        a += ["--n-cpu-moe", str(p["n_cpu_moe"]), "--moe-cache-mib", str(p["moe_cache_mib"])]
    elif p.get("n_cpu_moe"):
        a += ["--n-cpu-moe", str(p["n_cpu_moe"])]
    if p.get("mtp") == "on":
        a += ["--spec-type", "draft-mtp", "--spec-draft-n-max", str(p["mtp_draft_max"])]
        if p.get("spec_draft_ubatch"):
            a += ["--spec-draft-n-ubatch", str(p["spec_draft_ubatch"])]
    for t in p.get("cpu_tensors") or []:
        a += ["-ot", f"{t}=CPU"]
    load = p.get("load_mode")
    if p.get("no_mmap") and load in (None, "auto"):     # the setting profiles before 0.8 used
        load = "none"
    if caps.get("load_mode"):
        if p.get("mlock"):
            load = "mlock" if load == "none" else "mmap+mlock"
        if load in ("none", "mmap", "mlock", "mmap+mlock"):
            a += ["--load-mode", load]
    else:                                      # builds before --load-mode
        if load == "none" or p.get("no_mmap"):
            a += ["--no-mmap"]
        if p.get("mlock"):
            a += ["--mlock"]
    return a
