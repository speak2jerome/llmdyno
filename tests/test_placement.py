"""Fast local profiles (0.8.0): MTP drafting, the MoE expert cache, loading without a memory map, and a spill margin
that holds on Windows. Everything here is arithmetic on GGUF metadata, so it runs without a GPU."""
import pytest

from llmdyno import memory, profiles
from llmdyno.inference import llamacpp, placement

MIB = 2**20
GIB = 2**30
ALL = {"mtp": True, "moe_cache": True, "load_mode": True, "override_tensor": True, "draft_ubatch": True}


def meta(n_layer=41, moe=True, layer_gib=0.62, expert_share=0.85, nextn=1, per_layer_gib=10.7):
    """A model shaped like Qwen4-35B-A3B (moe) or Qwen3.8-27B (dense): the last `nextn` layers are MTP layers."""
    lb = int(layer_gib * GIB)
    return {"n_layer": n_layer, "layer_bytes": [lb] * n_layer,
            "expert_bytes": [int(lb * expert_share) if moe else 0] * n_layer,
            "n_head_kv": [2] * n_layer, "n_head": 16, "n_embd": 2048, "recurrent_layers": [i % 4 != 3 for i in range(n_layer)],
            "swa_layers": [False] * n_layer, "key_length": 256, "value_length": 256, "n_vocab": 248320,
            "embd_bytes": int(0.27 * GIB), "output_bytes": int(0.3 * GIB), "tied_embeddings": False,
            "nextn_layers": nextn, "expert_count": 256 if moe else 0, "expert_used": 8 if moe else 0,
            "total_bytes": lb * n_layer + int(per_layer_gib * GIB), "per_layer_embd_bytes": int(per_layer_gib * GIB),
            "ctx_train": 262144}


def params(**kw):
    return profiles.merge(profiles.LOCAL_DEFAULTS, {"ctx": 65536, **kw})


# ------------------------------------------------------------------ MTP
def test_a_dense_model_with_an_mtp_head_drafts_four_tokens_when_it_fits():
    m = meta(n_layer=65, moe=False, layer_gib=0.16, per_layer_gib=0)
    p = placement.resolve(m, params(), free_mib=15700, caps=ALL, ram_avail_mib=50000)
    assert p["mtp"] == "on" and p["mtp_draft_max"] == 4 and p["moe_placement"] == "gpu"
    a = placement.flags(p, ALL)
    assert a[a.index("--spec-type") + 1] == "draft-mtp" and a[a.index("--spec-draft-n-max") + 1] == "4"
    assert "--spec-draft-n-ubatch" not in a            # only with experts on the CPU
    assert p["placement"]["mtp"] is True


def test_mtp_stays_off_without_support_room_or_a_head():
    dense = meta(n_layer=65, moe=False, layer_gib=0.16, per_layer_gib=0)
    assert placement.resolve(dense, params(), 15700, {**ALL, "mtp": False})["mtp"] == "off"     # old llama.cpp
    assert placement.resolve(dense, params(mtp="off"), 15700, ALL)["mtp"] == "off"              # turned off
    assert placement.resolve(meta(moe=False, nextn=0, per_layer_gib=0), params(), 15700, ALL)["mtp"] == "off"
    need_off = memory.estimate(dense, params(mtp="off"))["gpu_total"]
    tight = placement.resolve(dense, params(), need_off + 1024 + 100, ALL)                      # no room for the draft
    assert tight["mtp"] == "off" and any("MTP drafting is off" in n for n in tight["placement"]["notes"])
    forced = placement.resolve(dense, params(mtp="on", mtp_draft_max=2), need_off + 1024 + 100, ALL)
    assert forced["mtp"] == "on" and forced["mtp_draft_max"] == 2                              # the user insisted


def test_the_mtp_layer_and_its_cache_count_only_when_drafting():
    m = meta(n_layer=65, moe=False, layer_gib=0.16, per_layer_gib=0)
    off = memory.estimate(m, params(mtp="off"))
    on = memory.estimate(m, params(mtp="on", mtp_draft_max=4))
    assert on["gpu"]["weights"] > off["gpu"]["weights"] and on["gpu"]["compute"] > off["gpu"]["compute"]
    assert 400 < on["gpu_total"] - off["gpu_total"] < 1500         # measured +0.8 GB for Qwen3.8-27B at 64k
    assert memory.mtp_bytes(m, params()) == (on["gpu_total"] - off["gpu_total"]) * MIB


# ------------------------------------------------------------------ where the experts go
def test_a_moe_that_fits_stays_on_the_gpu():
    m = meta(n_layer=24, layer_gib=0.4, per_layer_gib=0)
    p = placement.resolve(m, params(), 15700, ALL, 50000)
    assert p["moe_placement"] == "gpu" and p["n_cpu_moe"] == 0 and not p["moe_cache_mib"]


def test_a_moe_that_does_not_fit_gets_the_expert_cache_with_two_token_drafts():
    m = meta()
    p = placement.resolve(m, params(), 15700, ALL, 50000)
    assert p["moe_placement"] == "cache" and p["n_cpu_moe"] == 41
    assert p["moe_cache_mib"] >= placement.MIN_CACHE_MIB and p["moe_cache_mib"] % 256 == 0
    assert p["mtp"] == "on" and p["mtp_draft_max"] == 2 and p["spec_draft_ubatch"] == 128
    assert memory.estimate(m, p)["gpu_total"] <= 15700 - 1024        # the safety margin holds, draft included
    a = placement.flags(p, ALL)
    assert a[a.index("--n-cpu-moe") + 1] == "41" and a[a.index("--moe-cache-mib") + 1] == str(p["moe_cache_mib"])
    assert ["-ot", "per_layer_token_embd=CPU"] == a[a.index("-ot"):a.index("-ot") + 2]
    assert a[a.index("--load-mode") + 1] == "none"
    alts = {x["moe_placement"] for x in p["placement"]["alternatives"]}
    assert alts == {"layers", "cache"}


def test_without_an_expert_cache_the_fewest_layers_move_and_the_margin_holds():
    m = meta()
    caps = {**ALL, "moe_cache": False}
    p = placement.resolve(m, params(mtp="off"), 15700, caps, 50000)
    assert p["moe_placement"] == "layers" and 0 < p["n_cpu_moe"] < 41
    assert memory.estimate(m, p)["gpu_total"] <= 15700 - 1024
    one_less = memory.estimate(m, {**p, "n_cpu_moe": p["n_cpu_moe"] - 1})["gpu_total"]
    assert one_less > 15700 - 1024                                   # and it is the fewest
    a = placement.flags(p, caps)
    assert "--moe-cache-mib" not in a and a[a.index("--n-cpu-moe") + 1] == str(p["n_cpu_moe"])


def test_a_chosen_placement_is_kept():
    m = meta()
    layers = placement.resolve(m, params(moe_placement="layers", n_cpu_moe=14), 15700, ALL, 50000)
    assert layers["moe_placement"] == "layers" and layers["n_cpu_moe"] == 14
    cache = placement.resolve(m, params(moe_placement="cache", moe_cache_mib=4096, mtp="off"), 15700, ALL, 50000)
    assert cache["moe_placement"] == "cache" and cache["moe_cache_mib"] == 4096
    # a larger safety margin leaves less to the cache
    small = placement.resolve(m, params(fit_margin_mib=3072), 15700, ALL, 50000)
    big = placement.resolve(m, params(), 15700, ALL, 50000)
    assert small["moe_cache_mib"] < big["moe_cache_mib"]


def test_the_memory_check_reports_the_resolved_placement_and_the_prompt_cost():
    m = meta()
    specs = {"gpus": [{"name": "RTX", "vendor": "NVIDIA", "backend": "cuda", "vram_total_mib": 16303,
                       "vram_free_mib": 15700, "bandwidth_gbs": 960, "primary": True}],
             "memory": {"available_bytes": 50 * GIB, "total_bytes": 64 * GIB}, "cpu": {"avx2": True}}
    chk = memory.check(m, params(), specs, os_name="nt", caps=ALL)
    assert chk["placement"]["moe_placement"] == "cache" and chk["params"]["moe_placement"] == "cache"
    assert chk["requested"]["moe_placement"] == "auto" and chk["verdict"] == "fits"
    assert chk["prefill_note"] and "slower" in chk["prefill_note"]
    codes = {w["code"] for w in chk["warnings"]}
    assert "expert_cache" in codes and "mtp" in codes and "spill" not in codes
    assert chk["memory"]["gpu"]["expert_cache"] == round(chk["params"]["moe_cache_mib"] * memory.EXPERT_CACHE_OVERHEAD)


# ------------------------------------------------------------------ loading
def test_tensors_on_the_cpu_load_without_a_memory_map_when_the_ram_allows():
    m = meta()
    roomy = placement.resolve(m, params(), 15700, ALL, ram_avail_mib=50000)
    assert roomy["load_mode"] == "none"
    short = placement.resolve(m, params(), 15700, ALL, ram_avail_mib=20000)   # experts + n-gram table ≈ 25 GB
    assert short["load_mode"] == "mmap" and any("memory map" in n for n in short["placement"]["notes"])
    # the n-gram table is resident only without a memory map
    assert memory.estimate(m, roomy)["cpu"]["weights"] - memory.estimate(m, short)["cpu"]["weights"] > 10_000
    dense = placement.resolve(meta(n_layer=65, moe=False, layer_gib=0.16, per_layer_gib=0), params(), 15700, ALL, 50000)
    assert dense["load_mode"] is None and "--load-mode" not in placement.flags(dense, ALL)


def test_old_mmap_settings_map_onto_the_build_in_use():
    p = {"load_mode": None, "no_mmap": True, "mlock": True}
    assert placement.flags(p, {"load_mode": True})[-2:] == ["--load-mode", "mlock"]
    assert placement.flags({"load_mode": None, "mlock": True}, {"load_mode": True})[-2:] == ["--load-mode", "mmap+mlock"]
    assert placement.flags(p, {}) == ["--no-mmap", "--mlock"]          # builds before --load-mode


def test_capabilities_are_read_from_the_servers_help():
    text = ("--spec-type none,draft-simple,draft-mtp\n--moe-cache-mib N\n-lm, --load-mode MODE\n"
            "-ot, --override-tensor <pattern>=<buffer type>\n--spec-draft-n-ubatch N\n")
    assert llamacpp.parse_capabilities(text) == {**ALL, "known": True}
    old = llamacpp.parse_capabilities("--no-mmap\n--mlock\n--n-cpu-moe N\n")
    assert not old["mtp"] and not old["moe_cache"] and not old["load_mode"]


def test_server_args_carry_the_resolved_settings(monkeypatch):
    monkeypatch.setattr(llamacpp, "binary", lambda name: name)
    monkeypatch.setattr(llamacpp, "capabilities", lambda: ALL)
    p = placement.resolve(meta(), params(), 15700, ALL, 50000)
    a = llamacpp.server_args("model.gguf", profiles.launch_params(p), 18180)
    assert "--moe-cache-mib" in a and "draft-mtp" in a and "--no-mmap" not in a and "--mlock" not in a
    raw = llamacpp.server_args("model.gguf", profiles.launch_params(params(no_mmap=True)), 18180)
    assert raw[raw.index("--load-mode") + 1] == "none"                 # unresolved profiles still start


def test_a_server_that_refuses_mtp_starts_without_it(monkeypatch):
    srv = llamacpp.Server()
    seen = []

    def start(model_path, p, log_path, host="127.0.0.1", timeout=900, ctx=None):
        seen.append(p.get("mtp"))
        if p.get("mtp") == "on":
            raise RuntimeError("llama-server exited during load:\nerror: draft-mtp is not supported for this model")
        return 4.2

    monkeypatch.setattr(srv, "start", start)
    p = {"mtp": "on", "mtp_draft_max": 2, "spec_draft_ubatch": 128, "placement": {"mtp": True, "notes": []}}
    load_s, used = srv.start_profile("m.gguf", p, "log")
    assert load_s == 4.2 and seen == ["on", "off"] and used["mtp"] == "off"
    assert "would not start with MTP" in used["placement"]["notes"][0]
    with pytest.raises(RuntimeError):                                   # without MTP a failure is a failure
        monkeypatch.setattr(srv, "start", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("out of memory")))
        srv.start_profile("m.gguf", {"mtp": "off"}, "log")


# ------------------------------------------------------------------ spill
def test_spill_needs_full_vram_and_a_speed_collapse():
    from llmdyno import smoke
    fine = {"decode_tps": 106.9, "deep_decode_tps": 103.1, "shared_delta_mib": 2835, "peak_vram_abs_mib": 15517,
            "vram_total_mib": 16303}                       # experts in RAM grew the shared counter; nothing spilled
    assert smoke.spill_verdict(fine) == (False, None)
    spilled = {"decode_tps": 103.0, "deep_decode_tps": 58.5, "shared_delta_mib": 900, "peak_vram_abs_mib": 16100,
               "vram_total_mib": 16303}
    assert smoke.spill_verdict(spilled)[0]
    crawled = {"decode_tps": 22.7, "deep_decode_tps": 18.4, "projected_decode_tps": 100, "shared_delta_mib": 120,
               "peak_vram_abs_mib": 16250, "vram_total_mib": 16303}
    assert smoke.spill_verdict(crawled)[0]


def test_benchmark_runs_flag_spill_only_with_vram_full(tmp_path):
    import json

    from llmdyno.runner import metrics
    rows = [{"ts": 1 + i, "power_w": 200, "vram_mib": v, "vram_total_mib": 16303, "util_pct": 90, "shared_mib": s}
            for i, (v, s) in enumerate([(15300, 1000), (15517, 3835), (15500, 3835)])]
    path = tmp_path / "gpu.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows))
    assert metrics.gpu_metrics(path, 0, 10, baseline_shared=1000)["spill_detected"] is False
    rows[1]["vram_mib"] = 16200
    path.write_text("\n".join(json.dumps(r) for r in rows))
    assert metrics.gpu_metrics(path, 0, 10, baseline_shared=1000)["spill_detected"] is True


# ------------------------------------------------------------------ settings, metadata, the update check
def test_new_settings_are_validated():
    assert not profiles.validate_local(params())
    assert profiles.LOCAL_DEFAULTS["mtp"] == "auto" and profiles.LOCAL_DEFAULTS["moe_placement"] == "auto"
    errs = profiles.validate_local(params(mtp="sometimes", moe_placement="disk", load_mode="lazy", mtp_draft_max=0,
                                          moe_cache_mib=-1))
    assert len(errs) == 5


def test_draft_acceptance_reaches_run_metrics(tmp_path):
    import json

    from llmdyno.runner import metrics
    recs = [{"ts": 1, "timings": {"prompt_n": 100, "predicted_n": 50, "prompt_ms": 50, "predicted_ms": 500,
                                  "draft_n": 40, "draft_n_accepted": 30}},
            {"ts": 2, "timings": {"prompt_n": 10, "predicted_n": 50, "prompt_ms": 5, "predicted_ms": 500,
                                  "draft_n": 40, "draft_n_accepted": 20}}]
    path = tmp_path / "proxy.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in recs))
    out = metrics.proxy_metrics(path)
    assert out["draft_tokens"] == 80 and out["draft_accepted"] == 50 and out["draft_acceptance"] == 0.625


def test_old_model_summaries_are_refreshed_from_the_local_headers(monkeypatch, tmp_path):
    from llmdyno import db
    from llmdyno.hub import gguf, hf
    f = tmp_path / "m.gguf"
    f.write_bytes(b"GGUF")
    with db.Session() as s:
        row = db.Model(id=db.new_id("mdl"), name="refresh-test", repo="x/y", quant="Q4", local_dir=str(tmp_path), files=["m.gguf"],
                       status="ready", meta={"arch": "qwen4exp"}, size_bytes=4)
        s.add(row)
        s.commit()
        mid = row.id
    monkeypatch.setattr(gguf, "read_model", lambda paths: {"meta_version": gguf.META_VERSION, "arch": "qwen4exp",
                                                           "per_layer_embd_bytes": 123})
    try:
        assert hf.refresh_meta(mid)["per_layer_embd_bytes"] == 123
        monkeypatch.setattr(gguf, "read_model", lambda paths: pytest.fail("a current summary is not read again"))
        assert hf.refresh_meta(mid)["per_layer_embd_bytes"] == 123
    finally:
        with db.Session() as s:
            s.delete(s.get(db.Model, mid))
            s.commit()


def test_newer_builds_that_change_drafting_or_moe_offload_are_named(monkeypatch):
    monkeypatch.setattr(llamacpp, "installed", lambda: {"installed": True, "path": "x", "dir": "x", "version": "b13019",
                                                        "build": 13019, "backend": "cuda-13"})
    monkeypatch.setattr(llamacpp, "variants", lambda s=None: [{"id": "cuda-13", "ok": True, "label": "CUDA 13"}])
    monkeypatch.setattr(llamacpp, "latest_release", lambda refresh=False: {
        "tag": "b13171", "build": 13171, "published_at": "2026-12-11T06:49:18Z", "checked_at": 0, "recent": [
            {"build": 13171, "title": "vulkan : support LIGHTNING_INDEXER on devices without fp16 (#33937)"},
            {"build": 13146, "title": "moe-cache : look up and fill the cache within the graph (#33963)"},
            {"build": 13100, "title": "speculative : faster draft-mtp verification (#33000)"},
            {"build": 13000, "title": "moe : older change (#32000)"}]})
    st = llamacpp.update_status()
    assert st["behind"] == 152 and st["outdated"]                     # 100 builds is the threshold now
    assert st["speed_changes"] == ["b13146: moe-cache : look up and fill the cache within the graph (#33963)",
                                   "b13100: speculative : faster draft-mtp verification (#33000)"]
    assert "speculative decoding or MoE offload" in st["note"]


def test_placement_checks_read_free_vram_now(monkeypatch):
    from llmdyno.system import specs as sysspecs
    cached = {"gpus": [{"index": 0, "vendor": "NVIDIA", "name": "RTX", "vram_total_mib": 16303, "vram_free_mib": 900,
                        "vram_used_mib": 15403}], "memory": {}}
    monkeypatch.setattr(sysspecs, "gpu_usage", lambda: [{"index": 0, "vram_used_mib": 600.0, "vram_total_mib": 16303}])
    monkeypatch.setattr(sysspecs, "IS_MAC", False)
    live = sysspecs.with_live_vram(cached)
    assert live["gpus"][0]["vram_free_mib"] == 15703 and cached["gpus"][0]["vram_free_mib"] == 900   # a model unloaded since


# ------------------------------------------------------------------ the answer doesn't change when the model is loaded
class _FakeProc:
    """A llama-server as psutil sees it: name, listening port, private memory."""

    def __init__(self, pid, port, private_mib):
        self.pid, self.info, self._port, self._private = pid, {"pid": pid, "name": "llama-server.exe"}, port, private_mib

    def net_connections(self, kind="tcp"):
        import collections

        import psutil
        addr = collections.namedtuple("addr", "ip port")("127.0.0.1", self._port)
        return [collections.namedtuple("conn", "laddr status")(addr, psutil.CONN_LISTEN)]

    def memory_full_info(self):
        import collections
        return collections.namedtuple("mfi", "uss")(self._private * 2**20)

    def memory_info(self):
        import collections
        return collections.namedtuple("mi", "rss private")(self._private * 2**20 * 2, self._private * 2**20)


def _machine(monkeypatch, tmp_path, free_mib, running=(), served="/models/qwen4-00001.gguf"):
    """A 16 GB card with `free_mib` free now, the given llama-servers running, and /props answering `served`."""
    import httpx
    import psutil

    from llmdyno import config
    from llmdyno.system import specs as sysspecs
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(llamacpp, "capabilities", lambda: ALL)
    monkeypatch.setattr(sysspecs, "with_live_vram", lambda s: s)
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: list(running))
    monkeypatch.setattr(sysspecs, "process_vram_mib", lambda pids: {p.pid: p.vram for p in running if p.pid in pids})
    monkeypatch.setattr(httpx, "get", lambda url, timeout=3: type("R", (), {"json": lambda self: {"model_path": served}})())
    return {"gpus": [{"index": 0, "vendor": "NVIDIA", "name": "RTX", "vram_total_mib": 16303, "vram_free_mib": free_mib}],
            "memory": {"available_bytes": 42 * GIB, "total_bytes": 64 * GIB}}


def _server(pid=4242, port=18180, vram=14032, private=9000):
    s = _FakeProc(pid, port, private)
    s.vram = vram
    return s


def _flags(p):
    return placement.flags(p, ALL)


def test_the_answer_is_the_same_with_the_profiles_own_server_running(monkeypatch, tmp_path):
    files = ["/models/qwen4-00001.gguf", "/models/qwen4-00002.gguf"]
    m = meta()
    idle = llamacpp.resolve(m, params(), _machine(monkeypatch, tmp_path, 15325), files, 18180)
    assert idle["moe_placement"] == "cache" and idle["mtp"] == "on" and idle["load_mode"] == "none"
    srv = _server()
    loaded_specs = _machine(monkeypatch, tmp_path, 15325 - 14032, running=[srv])
    loaded = llamacpp.resolve(m, params(), loaded_specs, files, 18180)
    assert _flags(loaded) == _flags(idle)
    b = loaded["placement"]["basis"]
    assert b["excluded"][0]["pid"] == 4242 and b["excluded"][0]["why"] == "serves this profile's model"
    assert b["vram_free_mib"] == 15325
    # and without the remembered answer, worked out again from the basis alone
    (tmp_path / "cache" / "placements.json").unlink()
    assert _flags(llamacpp.resolve(m, params(), loaded_specs, files, 18180)) == _flags(idle)


def test_memory_held_by_other_programs_still_counts(monkeypatch, tmp_path):
    files = ["/models/qwen4-00001.gguf"]
    m = meta()
    idle = llamacpp.resolve(m, params(), _machine(monkeypatch, tmp_path, 15325), files, 18180)
    # another app's server of another file on the same port: its 9 GB stays taken, and the answer gets smaller
    other = _server(pid=777, vram=9000)
    busy = llamacpp.resolve(m, params(), _machine(monkeypatch, tmp_path, 15325 - 9000, running=[other],
                                                  served="C:/elsewhere/qwen4-00001.gguf"), files, 18180)
    assert busy["placement"]["basis"]["excluded"] == []
    assert (busy.get("moe_cache_mib") or 0) < idle["moe_cache_mib"]
    # a server on a different port is not ours either, even for the same file
    far = _server(pid=778, port=18999, vram=9000)
    elsewhere = llamacpp.resolve(m, params(), _machine(monkeypatch, tmp_path, 15325 - 9000, running=[far]), files, 18180)
    assert elsewhere["placement"]["basis"]["excluded"] == []


def test_a_server_llmdyno_started_counts_as_free_whatever_it_serves(monkeypatch, tmp_path):
    import json
    srv = _server(pid=5150, port=18180)
    specs = _machine(monkeypatch, tmp_path, 15325 - 14032, running=[srv], served="/models/another-model.gguf")
    (tmp_path / "cache").mkdir(parents=True, exist_ok=True)
    (tmp_path / "cache" / "llama_server.json").write_text(json.dumps({"pid": 5150, "port": 18180,
                                                                     "model": "/models/another-model.gguf"}))
    out = llamacpp.resolve(meta(), params(), specs, ["/models/qwen4-00001.gguf"], 18180)
    assert out["placement"]["basis"]["excluded"][0]["why"] == "started by LLMDyno"
    assert out["moe_placement"] == "cache" and out["mtp"] == "on"


def test_remembered_answers_survive_small_drifts_but_not_real_changes(monkeypatch, tmp_path):
    from llmdyno import config
    monkeypatch.setattr(config, "DATA", tmp_path)
    m, key = meta(), "/models/qwen4-00001.gguf"
    first = placement.resolve_stable(m, params(), 15325, ALL, 42000, key=key)
    near = placement.resolve_stable(m, params(), 15325 - 200, ALL, 41000, key=key)      # the desktop took 200 MiB
    assert near["placement"]["basis"]["reused"] and _flags(near) == _flags(first)
    taken = placement.resolve_stable(m, params(), 15325 - 2000, ALL, 42000, key=key)     # a game took 2 GB
    assert not taken["placement"]["basis"]["reused"] and taken["moe_cache_mib"] < first["moe_cache_mib"]
    changed = placement.resolve_stable(m, params(fit_margin_mib=2048), 15325, ALL, 42000, key=key)
    assert not changed["placement"]["basis"]["reused"]                                  # a setting changed


def test_per_process_vram_is_read_from_windows_counters(monkeypatch):
    from llmdyno.system import specs as sysspecs
    monkeypatch.setattr(sysspecs, "IS_WIN", True)
    monkeypatch.setattr(sysspecs, "run", lambda args, timeout=15: (0, "pid_24816_luid_0x00000000_0x000166bf_phys_0="
                                                                      "3848273920\npid_999_luid_x_phys_0=1048576\n", ""))
    assert sysspecs.process_vram_mib([24816, 999]) == {24816: 3670, 999: 1}


def test_update_can_reset_settings_with_an_empty_default():
    from llmdyno.sdk import profiles as sdk_profiles
    nullable = {k for k, v in profiles.LOCAL_DEFAULTS.items() if v is None}
    assert sdk_profiles.LOCAL_RESETTABLE == nullable
    assert sdk_profiles.CLOUD_RESETTABLE == {k for k, v in profiles.CLOUD_DEFAULTS.items() if v is None}
    out = sdk_profiles.profile_params("local", {"mtp_draft_max": None, "ctx": None, "temperature": None})
    assert out == {"mtp_draft_max": None, "sampling": {"temperature": None}}     # ctx None still means "not given"
