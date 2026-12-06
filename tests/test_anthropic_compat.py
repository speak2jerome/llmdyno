"""Claude models that think adaptively: requests are rewritten before they go out, and a 400 that names a thinking
problem is repaired and sent once more, by the run proxy and by host-side calls alike."""
import importlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from llmdyno.proxy import anthropic_compat as compat


@pytest.mark.parametrize("model, adaptive", [
    ("claude-opus-5-5", True), ("claude-sonnet-5-5", True), ("claude-haiku-5-5", True), ("claude-sonnet-5", True),
    ("claude-opus-4-7", True), ("claude-opus-4-8", True), ("claude-fable-5-2", True), ("claude-mythos-5-1", True),
    ("anthropic/claude-sonnet-5-5", True), ("anthropic.claude-opus-5-5", True),
    ("claude-opus-4-6", False), ("claude-sonnet-4-5-20250929", False), ("claude-haiku-4-5", False),
    ("claude-opus-4-20250514", False), ("claude-3-5-sonnet-latest", False), ("claude-opus-4-5@20251101", False),
    ("gpt-6-luna", None), ("", None)])
def test_which_models_think_adaptively(model, adaptive):
    assert compat.thinks_adaptively(model) is adaptive


def test_effort_levels():
    assert compat.effort_for("minimal") == compat.effort_for("none") == "low"
    assert [compat.effort_for(x) for x in ("low", "medium", "high", "xhigh", "max")] == list(compat.EFFORTS)
    assert compat.effort_for(None) is None and compat.effort_for("turbo") is None


def test_rewrite_turns_a_budget_into_adaptive_thinking_with_effort():
    req = {"model": "claude-sonnet-5-5", "thinking": {"type": "enabled", "budget_tokens": 8000, "display": "summarized"},
           "messages": [{"role": "user", "content": "hi"}]}
    changes = compat.rewrite(req, True, "high")
    assert req["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert req["output_config"] == {"effort": "high"} and len(changes) == 2
    # a model that takes budgets is left alone, and an effort the harness set is kept
    old = {"thinking": {"type": "enabled", "budget_tokens": 4000}, "output_config": {"effort": "low"}}
    assert compat.rewrite(old, False, "high") == [] and old["thinking"]["type"] == "enabled"
    mine = {"output_config": {"effort": "low"}}
    compat.rewrite(mine, True, "max")
    assert mine["output_config"] == {"effort": "low"}


def test_repairs_for_one_retry():
    learned, bad = {}, set()
    req = {"thinking": {"type": "enabled", "budget_tokens": 2048}}
    assert compat.repair(req, '{"error":{"message":"thinking.type.enabled is not supported for this model"}}', learned, bad)
    assert req["thinking"] == {"type": "adaptive"} and learned["adaptive"]
    off = {"thinking": {"type": "disabled"}}
    assert compat.repair(off, "thinking type disabled is not supported", learned, bad) and "thinking" not in off
    assert compat.rewrite({"thinking": {"type": "disabled"}}, None, None, learned) == ["thinking disabled -> default"]
    eff = {"output_config": {"effort": "high"}}
    assert compat.repair(eff, "output_config: Extra inputs are not permitted", learned, bad, effort_added=True)
    assert "output_config" not in eff and learned["no_effort"]
    assert compat.repair({"messages": []}, "max_tokens: field required", learned, bad) is None


def test_an_edited_history_loses_its_thinking_blocks_once():
    history = [{"role": "user", "content": "q1"},
               {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "sig-1"},
                                                 {"type": "text", "text": "a1"}]},
               {"role": "user", "content": "q2"}]
    req = {"system": "a changed system prompt", "messages": json.loads(json.dumps(history))}
    err = ("messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a different "
           "conversation. Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior`.")
    bad = set()
    assert compat.repair(req, err, {}, bad).startswith("history edited")
    assert req["messages"][1]["content"] == [{"type": "text", "text": "a1"}] and bad == {"sig-1"}
    # the next turn replays the same block plus a new one: only the refused one goes
    nxt = {"messages": json.loads(json.dumps(history)) + [
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "sig-2"},
                                          {"type": "tool_use", "id": "t", "name": "bash", "input": {}}]}]}
    assert compat.rewrite(nxt, True, None, {}, bad) == ["1 stale thinking block(s) removed"]
    assert [b["type"] for b in nxt["messages"][3]["content"]] == ["thinking", "tool_use"]


class _FakeAnthropic(BaseHTTPRequestHandler):
    """Refuses thinking budgets like a Claude 5.5 model, and records what it was sent."""
    seen: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append(req)
        if (req.get("thinking") or {}).get("type") == "enabled":
            data, status = json.dumps({"type": "error", "error": {
                "type": "invalid_request_error",
                "message": "thinking.type.enabled is not supported for this model. Use thinking.type.adaptive"}}), 400
        else:
            data, status = json.dumps({"type": "message", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                                       "usage": {"input_tokens": 3, "output_tokens": 1}}), 200
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data.encode())


def test_the_proxy_repairs_and_resends(monkeypatch, tmp_path):
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeAnthropic)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    for k, v in {"UPSTREAM": f"http://127.0.0.1:{upstream.server_port}", "API_STYLE": "anthropic",
                 "UPSTREAM_API_KEY": "sk-test", "LEDGERS": "[]", "LEDGER_DIR": str(tmp_path),
                 "PROXY_LOG": str(tmp_path / "proxy.jsonl"), "TRANSCRIPT": str(tmp_path / "t.jsonl"),
                 "ANTHROPIC_THINKING": "", "EFFORT": "high"}.items():
        monkeypatch.setenv(k, v)
    from llmdyno.proxy import llm_proxy
    px = importlib.reload(llm_proxy)
    proxy = ThreadingHTTPServer(("127.0.0.1", 0), px.Handler)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    try:
        import httpx
        body = {"model": "claude-sonnet-5-5", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}],
                "thinking": {"type": "enabled", "budget_tokens": 2048}}
        url = f"http://127.0.0.1:{proxy.server_port}/v1/messages"
        r = httpx.post(url, json=body, headers={"x-api-key": "placeholder"})
        assert r.status_code == 200 and r.json()["content"][0]["text"] == "ok"      # the agent sees one success
        first, second = _FakeAnthropic.seen[-2:]
        assert first["thinking"]["type"] == "enabled" and second["thinking"] == {"type": "adaptive"}
        assert second["output_config"] == {"effort": "high"}
        import time
        log = []
        for _ in range(200):     # the proxy writes its log line just after the reply is sent: wait for a whole line,
            try:                 # not just the file, which can exist (empty or half-written) a moment earlier
                text = (tmp_path / "proxy.jsonl").read_text()
                log = [json.loads(x) for x in text.splitlines() if x.strip()] if text.endswith("\n") else []
            except (OSError, ValueError):
                log = []
            if log:
                break
            time.sleep(0.05)
        assert log, "the proxy wrote no log line within 10 seconds"
        assert log[-1]["repaired"] == "thinking budget -> adaptive" and log[-1]["status"] == 200
        # what it learned is applied up front: the next request goes out right the first time
        n = len(_FakeAnthropic.seen)
        assert httpx.post(url, json=body).status_code == 200 and len(_FakeAnthropic.seen) == n + 1
    finally:
        proxy.shutdown()
        upstream.shutdown()
