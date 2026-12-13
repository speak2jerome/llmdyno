"""Fixes for problems found while building on LLMDyno: key storage, trusted networks, finding the running server,
draft heads and speed projections, llama.cpp architecture support, builds without buildx and reference runs."""
import json
import os
import sys

import pytest

from llmdyno import auth, config, secrets, servers


# ------------------------------------------------------------------ key storage
class FakeKeyring:
    """Stands in for the macOS Keychain or the Linux Secret Service."""
    priority = 5

    def __init__(self):
        self.items = {}

    def set_password(self, service, account, value):
        self.items[(service, account)] = value

    def get_password(self, service, account):
        return self.items.get((service, account))

    def delete_password(self, service, account):
        self.items.pop((service, account), None)


@pytest.fixture
def store(monkeypatch, tmp_path):
    """A fresh data folder and key store for one test."""
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(secrets, "_memory", {})
    monkeypatch.setattr(secrets, "_store", {"checked": False, "keyring": None, "error": None})
    monkeypatch.setattr(secrets, "IS_WIN", False)
    return tmp_path


def _on_disk(folder):
    return json.loads((folder / "secrets.json").read_text())


def test_keys_go_to_the_os_keyring_and_old_plain_ones_move_there(store, monkeypatch):
    kr = FakeKeyring()
    monkeypatch.setitem(secrets._store, "checked", True)
    monkeypatch.setitem(secrets._store, "keyring", kr)
    secrets.set("provider:p1", "sk-secret-value")
    assert _on_disk(store) == {"provider:p1": {"keyring": True}}            # no value in the file
    assert "sk-secret-value" in kr.items.values() and secrets.get("provider:p1") == "sk-secret-value"
    assert secrets.status()["encrypted"] and secrets.backend_name().startswith("keyring")
    # a value an older version wrote in plain text moves into the keyring the first time it is read
    d = _on_disk(store)
    d["provider:old"] = {"plain": "sk-old-value"}
    (store / "secrets.json").write_text(json.dumps(d))
    assert secrets.get("provider:old") == "sk-old-value"
    assert _on_disk(store)["provider:old"] == {"keyring": True}
    secrets.delete("provider:p1")
    assert "provider:p1" not in _on_disk(store) and "sk-secret-value" not in kr.items.values()


def test_without_a_keyring_the_file_is_used_and_doctor_says_so(store, monkeypatch):
    monkeypatch.setitem(secrets._store, "checked", True)
    monkeypatch.setitem(secrets._store, "error", "no usable keyring (fail.Keyring)")
    secrets.set("provider:p1", "sk-x")
    assert _on_disk(store) == {"provider:p1": {"plain": "sk-x"}}
    st = secrets.status()
    assert st["backend"] == "file" and not st["encrypted"] and "fail.Keyring" in st["note"]
    if sys.platform != "win32":
        assert oct((store / "secrets.json").stat().st_mode)[-3:] == "600"


def test_memory_mode_writes_nothing(store, monkeypatch):
    monkeypatch.setenv("LLMDYNO_SECRETS", "memory")
    secrets.set("provider:p1", "sk-mem")
    assert secrets.get("provider:p1") == "sk-mem" and secrets.has("provider:p1")
    assert not (store / "secrets.json").exists() or _on_disk(store) == {}
    assert secrets.status()["backend"] == "memory"
    monkeypatch.setenv("LLMDYNO_SECRETS", "nonsense")
    with pytest.raises(ValueError):
        secrets.backend_name()


def test_keyring_entries_are_kept_apart_per_data_folder(store, monkeypatch, tmp_path_factory):
    kr = FakeKeyring()
    monkeypatch.setitem(secrets._store, "checked", True)
    monkeypatch.setitem(secrets._store, "keyring", kr)
    secrets.set("api_token", "one")
    monkeypatch.setattr(config, "DATA", tmp_path_factory.mktemp("other"))
    secrets.set("api_token", "two")
    assert len(kr.items) == 2 and secrets.get("api_token") == "two"


# ------------------------------------------------------------------ trusted networks
def test_trusted_networks(monkeypatch):
    monkeypatch.delenv("LLMDYNO_TRUSTED_NETWORKS", raising=False)
    lan = {"host": "192.168.1.20:8777"}
    assert not auth.is_trusted("192.168.1.30", lan)                          # nothing trusted by default
    monkeypatch.setenv("LLMDYNO_TRUSTED_NETWORKS", "192.168.1.0/24")
    assert auth.is_trusted("192.168.1.30", lan)
    assert auth.is_trusted("192.168.1.30", {"host": "gpu-box:8777"})         # a single-label name
    assert auth.is_trusted("192.168.1.30", {"host": "gpu-box.local"})
    assert not auth.is_trusted("192.168.2.30", lan)                          # another network
    assert not auth.is_trusted("192.168.1.30", {"host": "evil.example:8777"})  # DNS rebinding to the LAN address
    assert not auth.is_trusted("192.168.1.30", {**lan, "x-forwarded-for": "1.2.3.4"})
    monkeypatch.setenv("LLMDYNO_ALLOWED_HOSTS", "llmdyno.home.example.org")
    assert auth.is_trusted("192.168.1.30", {"host": "llmdyno.home.example.org"})
    monkeypatch.setenv("LLMDYNO_TRUSTED_NETWORKS", "private")
    assert auth.is_trusted("10.1.2.3", {"host": "10.0.0.9"}) and not auth.is_trusted("8.8.8.8", {"host": "10.0.0.9"})
    # the dashboard's own page on the LAN address is same-origin; another site is not
    assert auth.cross_site({"host": "192.168.1.20:8777", "origin": "http://192.168.1.20:8777"}) is None
    assert auth.cross_site({"host": "192.168.1.20:8777", "origin": "https://evil.example"}) == "https://evil.example"


def test_serve_refuses_trust_without_a_host():
    from llmdyno import cli
    assert cli.main(["serve", "--trust", "192.168.1.0/24"]) == 2
    assert cli.main(["serve", "--host", "0.0.0.0", "--trust", "not-a-network"]) == 2


# ------------------------------------------------------------------ the running server's data folder
def test_token_uses_the_running_servers_data_folder(monkeypatch, tmp_path, capsys):
    from llmdyno import cli, lib
    monkeypatch.setenv("LLMDYNO_SERVERS_DIR", str(tmp_path / "servers"))
    monkeypatch.delenv("LLMDYNO_DATA", raising=False)
    server_data = tmp_path / "server-data"
    before = config.DATA
    rec = servers.register(8799, "0.0.0.0", server_data, "test")
    try:
        assert [r["port"] for r in servers.running()] == [8799]
        assert cli.main(["token", "--show"]) == 0
        out = capsys.readouterr()
        assert str(server_data) in out.err and out.out.strip()
        assert (server_data / "secrets.json").exists()                     # made in the server's folder
        cli.main(["token", "--link"])
        assert "#token=" + out.out.strip() in capsys.readouterr().out
        # two servers on different folders: it asks which one
        servers.register(8800, "127.0.0.1", tmp_path / "elsewhere", "test")
        assert cli.main(["token"]) == 2 and "--data" in capsys.readouterr().err
    finally:
        servers.unregister(rec)
        lib.init(before)
    # a record whose process is gone is cleaned up
    stale = tmp_path / "servers" / "9999.json"
    stale.write_text(json.dumps({"pid": 2 ** 22 + 12345, "port": 9999, "data_dir": "x"}))
    assert all(r["port"] != 9999 for r in servers.running()) and not stale.exists()


# ------------------------------------------------------------------ models
def test_draft_heads_are_not_quants():
    from llmdyno.hub import hf
    for path in ("MTP/mtp-gemma-4-E2B-it-Q8_0.gguf", "eagle3-gpt-oss-20b-Q8_0.gguf", "draft-model-Q4_K_M.gguf"):
        assert hf.is_draft(path), path
    for path in ("gemma-4-E2B-it-Q8_0.gguf", "Qwen3.8-27B-UD-Q3_K_XL.gguf", "mmproj-F16.gguf", "smtp-tool-Q8.gguf"):
        assert not hf.is_draft(path), path
    assert hf.is_draft_arch("gemma4-assistant") and hf.is_draft_arch("eagle3") and not hf.is_draft_arch("gemma4")


def test_speed_projection_counts_a_cost_per_layer():
    from llmdyno import memory
    gpu = {"bandwidth_gbs": 960}

    def model(n_layer, layer_bytes, expert_share=0.0, experts=0):
        return {"n_layer": n_layer, "layer_bytes": [layer_bytes] * n_layer,
                "expert_bytes": [layer_bytes * expert_share] * n_layer, "expert_count": experts,
                "expert_used": 8 if experts else 0, "output_bytes": 0.3e9, "total_bytes": n_layer * layer_bytes}

    dense = model(64, 0.16e9)
    assert 60 < memory.decode_tps_estimate(dense, {}, None, gpu) < 75       # Qwen3.8-27B: 66 tok/s measured
    # each layer costs a fixed time per token on top of the bytes it reads, more for a mixture of experts
    flat = memory.decode_tps_estimate(model(40, 0.33e9, 0.97, 256), {}, None, gpu)
    no_layers = 1 / (1 / flat - 40 * memory.PER_LAYER_S["moe"])
    assert no_layers > flat
    tiny = model(4, 0.02e9)
    assert memory.decode_tps_estimate(tiny, {}, None, gpu) < 13000            # no longer 55,000
    # MTP drafting multiplies; experts read from RAM slow it; a GPU cache of them wins some of that back
    assert memory.decode_tps_estimate(dense, {"mtp": "on", "mtp_draft_max": 4}, None, gpu) > \
        1.8 * memory.decode_tps_estimate(dense, {}, None, gpu)
    moe = model(41, 0.42e9, 0.8, 256)
    by_layer = memory.decode_tps_estimate(moe, {"n_cpu_moe": 41}, None, gpu)
    cached = memory.decode_tps_estimate(moe, {"n_cpu_moe": 41, "moe_cache_mib": 8192}, None, gpu)
    assert memory.decode_tps_estimate(moe, {}, None, gpu) > cached > by_layer


def test_architecture_support_is_read_from_the_llama_library(monkeypatch, tmp_path):
    from llmdyno.inference import llamacpp
    lib = tmp_path / ("llama.dll" if os.name == "nt" else "libllama.so")
    lib.write_bytes(b"\x00llama\x00rwkv6qwen2\x00gemma4\x00qwen35\x00llama-bpe\x00")
    (tmp_path / f"llama-server{llamacpp.EXE}").write_bytes(b"")
    monkeypatch.setattr(llamacpp, "installed", lambda: {"installed": True, "dir": str(tmp_path),
                                                        "path": str(tmp_path / "llama-server"),
                                                        "version": "version: 1 (build 12844, commit x)"})
    llamacpp._names_cache.clear()
    assert llamacpp.arch_support({"arch": "qwen2", "tokenizer_pre": "llama-bpe"})["supported"] is True
    r = llamacpp.arch_support({"arch": "qwen35", "tokenizer_pre": "qwen4"})
    assert r["supported"] is False and r["missing"] == ["qwen4"] and "build 12844" in r["note"]
    assert llamacpp.arch_support({})["supported"] is None


# ------------------------------------------------------------------ docker and benchmarks
class _Ctx:
    cancelled = False

    def __init__(self):
        self.lines = []

    def log(self, s):
        self.lines.append(s)

    def progress(self, *a):
        pass

    def check(self):
        pass


def test_builds_work_without_buildx_and_failures_say_why(monkeypatch, tmp_path):
    from llmdyno.harnesses import images
    seen = {}

    class Proc:
        def __init__(self, args, **kw):
            seen.update(args=args, env=kw.get("env"))
            self.stdout = iter(["unknown flag: --progress\n", "See 'docker build --help'.\n"])
            self.returncode = 125

        def wait(self):
            return self.returncode

        def kill(self):
            pass

    monkeypatch.setattr(images.subprocess, "Popen", Proc)
    monkeypatch.setattr(images, "has_buildx", lambda: False)
    ctx = _Ctx()
    with pytest.raises(RuntimeError) as e:
        images._stream_build(ctx, ["docker", "build", "-t", "x"], tmp_path)
    assert "--progress" not in seen["args"] and seen["env"]["DOCKER_BUILDKIT"] == "0"
    assert "buildx" in str(e.value) and "unknown flag" in str(e.value)
    monkeypatch.setattr(images, "has_buildx", lambda: True)
    with pytest.raises(RuntimeError):
        images._stream_build(_Ctx(), ["docker", "build", "-t", "x"], tmp_path)
    assert seen["args"][-3:] == ["--progress", "plain", "."]


def test_a_reference_command_runs_before_the_reference_is_graded(monkeypatch, tmp_path):
    import llmdyno
    from llmdyno.benchmarks import registry, validate
    from llmdyno.runner import sandbox
    spec = {"id": "refcmd_test", "title": "Reference command", "stages": [{"prompt": "make out.txt", "timeout_s": 60}],
            "workspace_files": {"make.py": "open('out.txt','w').write('ok')\n"},
            "hidden_tests": {"test_out.py": "def test_out():\n    assert open('out.txt').read() == 'ok'\n"},
            "reference_files": {"make.py": "open('out.txt','w').write('ok')\n"}, "reference_command": "python make.py"}
    b = llmdyno.create_benchmark(spec)
    try:
        assert registry.get("refcmd_test")["reference_command"] == "python make.py"
        assert registry.custom_spec("refcmd_test")["reference_command"] == "python make.py"
        ran = []
        monkeypatch.setattr(sandbox, "run_in_workspace", lambda ws, cmd, t, image=None: ran.append((cmd, image)) or
                            {"exit_code": 0, "output": "fine"})
        grades = iter([{"correctness": 0.0, "tests_total": 1, "tests_passed": 0, "checks_total": 0},
                       {"correctness": 0.0, "tests_total": 1, "tests_passed": 0, "checks_total": 0}])
        monkeypatch.setattr(sandbox, "grade", lambda *a, **k: next(grades))
        ctx = _Ctx()
        ctx.params = {"benchmark_id": "refcmd_test"}
        validate.validate(ctx)
        assert ran == [("python make.py", None)] and ctx.result["reference_run"]["exit_code"] == 0
        assert any("fails 1 hidden test" in p for p in ctx.result["problems"])
    finally:
        b.delete()


# ------------------------------------------------------------------ schema 2 and the Models API
def test_a_06_database_gains_provider_headers(tmp_path):
    import sqlite3

    from sqlalchemy import create_engine

    from llmdyno import db
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)                          # the providers table as 0.6 created it, at schema 1
    con.execute("CREATE TABLE providers (id VARCHAR PRIMARY KEY, vendor VARCHAR, name VARCHAR, base_url VARCHAR, "
                "api_style VARCHAR, has_key BOOLEAN, budget_usd FLOAT, spent_usd FLOAT, models_cache JSON, "
                "last_check JSON, created_at FLOAT)")
    con.execute("INSERT INTO providers VALUES ('prov_a','openai','OpenAI','https://api.openai.com/v1','openai-chat',"
                "0,5,0,'[]','{}',0)")
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()
    eng = create_engine(f"sqlite:///{path}")
    db.Base.metadata.create_all(eng)
    db._migrate(eng)
    con = sqlite3.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION == 2
    assert con.execute("SELECT name, headers FROM providers").fetchone() == ("OpenAI", "{}")


def test_the_models_api_decides_and_is_remembered(monkeypatch, store):
    from llmdyno.providers import capabilities
    asked = []

    def ask(base, model, key, headers):
        asked.append(model)
        return {"budget": model == "claude-opus-4-6", "adaptive": True, "effort": True}
    monkeypatch.setattr(capabilities, "_ask_anthropic", ask)
    assert capabilities.anthropic_thinking("https://api.anthropic.com", "claude-sonnet-5-5")["adaptive"] is True
    assert capabilities.anthropic_thinking("https://api.anthropic.com", "claude-opus-4-6")["adaptive"] is False
    again = capabilities.anthropic_thinking("https://api.anthropic.com", "claude-sonnet-5-5")
    assert again["source"] == "cache" and asked == ["claude-sonnet-5-5", "claude-opus-4-6"]
    # no Models API (a gateway, no network): the model's name decides
    monkeypatch.setattr(capabilities, "_ask_anthropic", lambda *a: None)
    r = capabilities.anthropic_thinking("http://gateway:4000", "anthropic/claude-haiku-5-5")
    assert r == {"adaptive": True, "effort": True, "source": "name"}


def test_route_walker_sees_the_api_on_any_fastapi_layout():
    """FastAPI 0.13x+ keeps included routers as single entries in app.routes; the remote backend, the parity check
    and the JS client generator must still see every /api route through llmdyno.api.introspect."""
    from llmdyno.api.introspect import api_routes
    from llmdyno.sdk.remote import route_table
    paths = {p for p, _ in api_routes()}
    assert "/api/health" in paths and "/api/settings/hf-token" in {p for p in paths if p.startswith("/api/settings")}
    assert len(route_table()) > 50 and "settings.set_hf_token" in route_table()


# ------------------------------------------------------------------ keeping llama.cpp current
def test_build_numbers_are_read_from_every_version_format():
    from llmdyno.inference import llamacpp
    assert llamacpp.build_number("b11871") == 11871
    assert llamacpp.build_number("version: 0.7.0-dev (build 11871, commit b3fa69955)") == 11871
    assert llamacpp.build_number("version: 13034 (abc123)") == 13034
    assert llamacpp.build_number("b12606-cuda-13") == 12606
    assert llamacpp.build_number("my own build") is None and llamacpp.build_number(None) is None


def test_the_newest_release_is_cached_and_survives_github_being_down(monkeypatch, store):
    import httpx

    from llmdyno.inference import llamacpp
    calls = []

    class R:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"tag_name": "server-test"}, {"tag_name": "b13034", "published_at": "2026-12-06T10:00:00Z"}]

    def get(url, **kw):
        calls.append(url)
        return R()

    monkeypatch.setattr(httpx, "get", get)
    first = llamacpp.latest_release()
    assert first["tag"] == "b13034" and first["build"] == 13034
    assert llamacpp.latest_release()["tag"] == "b13034" and len(calls) == 1          # cached for six hours

    def down(url, **kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "get", down)
    assert llamacpp.latest_release(refresh=True)["tag"] == "b13034"                  # the last answer, not an error


def _llama(monkeypatch, build, backend, latest=13034):
    from llmdyno.inference import llamacpp
    monkeypatch.setattr(llamacpp, "installed", lambda: {"installed": True, "path": "x", "dir": "x",
                                                        "version": f"b{build}", "build": build, "backend": backend})
    monkeypatch.setattr(llamacpp, "latest_release", lambda refresh=False: {
        "tag": f"b{latest}", "build": latest, "published_at": "2026-12-06T10:00:00Z", "checked_at": 0})
    monkeypatch.setattr(llamacpp, "variants", lambda s=None: [{"id": "cuda-13", "ok": True, "label": "CUDA 13"},
                                                              {"id": "cpu", "ok": True, "label": "CPU only"}])
    return llamacpp


def test_update_status_says_how_far_behind_and_what_an_update_installs(monkeypatch):
    llamacpp = _llama(monkeypatch, 11871, "existing")
    st = llamacpp.update_status()
    assert st["behind"] == 1163 and st["outdated"] and not st["managed"] and st["variant"] == "cuda-13"
    assert "1163 builds behind" in st["note"] and "b13034" in st["note"]
    llamacpp = _llama(monkeypatch, 13000, "cpu")
    st = llamacpp.update_status()
    assert st["behind"] == 34 and not st["outdated"] and st["managed"] and st["variant"] == "cpu"


def test_setup_offers_an_update_when_llama_cpp_is_behind(monkeypatch):
    from llmdyno.system import deps
    _llama(monkeypatch, 11871, "existing")
    rows = {d["id"]: d for d in deps.check()}
    row = rows["llama_cpp_version"]
    assert not row["ok"] and row["level"] == "recommended"
    act = row["actions"][0]
    assert act["id"] == "install_llama" and act["label"] == "Update to b13034" and "your folder is left" in act["confirm"]
    _llama(monkeypatch, 13034, "cuda-13")
    row = {d["id"]: d for d in deps.check()}["llama_cpp_version"]
    assert row["ok"] and row["actions"] == [] and "newest release" in row["detail"]


def test_updates_wait_for_a_loaded_model_and_old_builds_are_pruned(monkeypatch, tmp_path):
    from llmdyno.inference import llamacpp
    monkeypatch.setattr(llamacpp.server, "running", lambda: True)
    ctx = _Ctx()
    ctx.params = {"variant": "cpu"}
    with pytest.raises(RuntimeError, match="after it finishes"):
        llamacpp.install(ctx)
    root = tmp_path / "bin"
    for name in ("b11000-cpu", "b12000-cpu", "b12500-cuda-13", "b13034-cuda-13", "b13034-cuda-13.partial"):
        (root / "llama.cpp" / name).mkdir(parents=True)
    monkeypatch.setattr(config, "path", lambda key: root)
    llamacpp._prune_old_builds(root / "llama.cpp" / "b13034-cuda-13", ctx)
    left = sorted(p.name for p in (root / "llama.cpp").iterdir())
    assert left == ["b12500-cuda-13", "b13034-cuda-13", "b13034-cuda-13.partial"]   # new, previous, in-progress


def test_update_llama_cpp_does_nothing_when_current(monkeypatch):
    import llmdyno
    from llmdyno.sdk import system
    calls = []
    _llama(monkeypatch, 13034, "cuda-13")
    monkeypatch.setattr(system, "_dep", lambda *a, **k: calls.append(a) or {"job_id": "j"})
    st = llmdyno.update_llama_cpp(quiet=True)
    assert st["behind"] == 0 and calls == []
