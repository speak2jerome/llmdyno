"""Building on LLMDyno: launch specs, paths, the machine summary, providers' extra headers, profiles on an existing
provider and keys handed over for a process. Runs in-process and through the web API (remote mode)."""
import pytest
from conftest import write_gguf

import llmdyno
from llmdyno.providers import capabilities


@pytest.fixture(autouse=True)
def no_models_api(monkeypatch):
    """Never ask a real provider's Models API: the model name decides."""
    monkeypatch.setattr(capabilities, "_ask_anthropic", lambda *a, **k: None)


def test_paths_and_machine(sdk_backend):
    p = llmdyno.paths()
    assert p["api_version"] == llmdyno.API_VERSION and p["proxy_script"].endswith("llm_proxy.py")
    assert {"data_dir", "models_dir", "runs_dir", "llama_cpp", "llama_port", "port", "harnesses"} <= set(p)
    assert any(h["id"] == "pi" and h["image"].startswith("llmdyno-harness-pi") for h in p["harnesses"])
    m = llmdyno.machine()
    assert m["summary_version"] == 1 and {"os", "cpu", "ram_gb", "gpus", "primary_gpu", "docker", "notes"} <= set(m)
    assert {"name", "family", "arch", "supported"} <= set(m["os"])


def test_launch_spec_for_a_local_profile(sdk_backend, tmp_path):
    write_gguf(tmp_path / "Spec-Test-Q8_0.gguf")
    prof = llmdyno.local_model(path=tmp_path / "Spec-Test-Q8_0.gguf", name=f"spec local {sdk_backend}", ctx=4096,
                               quiet=True)
    try:
        s = prof.launch_spec("pi", proxy="my-proxy", session_id="s1")
        assert s["spec_version"] == 1 and s["kind"] == "local" and s["api_style"] in ("openai-chat", "openai-responses")
        server = s["local"]["server"]
        assert s["local"]["model_exists"]
        assert ("-m" in server["args"]) if server["args"] else "llama.cpp is not installed" in server["error"]
        assert s["proxy"]["env"]["COMPAT_LOCAL"] == "1" and s["proxy"]["upstream"].endswith(str(s["local"]["server"]["port"]))
        assert "key" not in s["proxy"]
        h = s["harness"]
        assert h["id"] == "pi" and "$PROMPT" in h["command_first"] and h["home"] == "/home/agent"
        assert any("my-proxy" in str(v) for v in list(h["files"].values()) + list(h["env"].values()))
    finally:
        prof.delete()


def test_launch_spec_for_claude_rewrites_thinking_and_guards_the_key(sdk_backend):
    prov = llmdyno.add_provider("anthropic", api_key="sk-ant-test-123456", name=f"Spec Anthropic {sdk_backend}",
                                headers={"anthropic-workspace": "ws-1"})
    try:
        assert prov["headers"] == {"anthropic-workspace": "ws-1"}
        prof = prov.cloud_model("claude-sonnet-5-5", name=f"spec claude {sdk_backend}", pricing=None,
                                reasoning_effort="high")
        assert prof["provider_id"] == prov.id and prof["remote_model"] == "claude-sonnet-5-5"
        assert prov.cloud_model("claude-sonnet-5-5", name=f"spec claude {sdk_backend}", pricing=None,
                                reasoning_effort="high").id == prof.id       # the same arguments give the same profile
        s = prof.launch_spec("pi")
        assert s["api_style"] == "anthropic" and s["thinking"] == "adaptive" and s["effort"] == "high"
        env = s["proxy"]["env"]
        assert env["ANTHROPIC_THINKING"] == "adaptive" and env["EFFORT"] == "high"
        assert '"anthropic-workspace": "ws-1"' in env["EXTRA_HEADERS"] and "key" not in s["proxy"]
        assert s["provider"]["id"] == prov.id
        if sdk_backend == "local":
            assert prof.launch_spec("pi", include_key=True)["proxy"]["key"] == "sk-ant-test-123456"
        else:
            with pytest.raises(llmdyno.ForbiddenError):
                prof.launch_spec("pi", include_key=True)
        with pytest.raises(llmdyno.InvalidError):
            prov.update(headers={"x-api-key": "sneaky"})                     # keys have their own store
        prov.update(headers={})
        assert prov.refresh()["headers"] == {}
        prof.delete()
    finally:
        prov.delete()


def test_session_keys_live_only_in_this_process(sdk_backend):
    prov = llmdyno.add_provider("groq", name=f"Session keys {sdk_backend}")
    try:
        if sdk_backend == "remote":
            with pytest.raises(llmdyno.ForbiddenError):
                llmdyno.session_keys({prov.id: "gsk-1"})
            return
        from llmdyno import secrets
        from llmdyno.providers import registry
        name = registry.secret_name(prov.id)
        with llmdyno.session_keys({f"Session keys {sdk_backend}": "gsk-session-1"}):
            assert registry.provider_key(prov.refresh().to_dict()) == "gsk-session-1"
            assert prov.refresh().has_key
            assert name not in secrets._load()                              # nothing was written
        assert secrets.get(name) is None
    finally:
        prov.delete()


def test_a_providers_key_can_come_from_the_environment(sdk_backend, monkeypatch):
    prov = llmdyno.add_provider("mistral", name=f"Env key {sdk_backend}")
    try:
        monkeypatch.setenv("MISTRAL_API_KEY", "env-key-12345678")
        if sdk_backend == "local":
            from llmdyno.providers import registry
            assert registry.provider_key(prov.refresh().to_dict()) == "env-key-12345678"
        d = prov.refresh()
        assert d.has_key and d["key_source"] == "env:MISTRAL_API_KEY" and d["key_hint"] == "$MISTRAL_API_KEY"
    finally:
        prov.delete()
