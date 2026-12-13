"""Quick profile test: load (local), measure speed and real VRAM, and check that tool calling works."""
import json
import threading
import time
from pathlib import Path

from . import config, db, events, llm, memory, profiles
from .inference import llamacpp
from .runner import executor
from .system import specs as sysspecs

TOOLS = [{"name": "read_file", "description": "Read a text file from the project and return its contents.",
          "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "file path"}},
                         "required": ["path"]}}]
SPEED_PROMPT = ("Write a short Python function that returns the n-th Fibonacci number iteratively, then explain it "
                "in three sentences.")
TOOL_PROMPT = "Use the read_file tool to open notes/todo.txt. Do not answer from memory; call the tool."


def _gpu_used():
    g = sysspecs.primary_gpu(sysspecs.detect(force=True))
    return (g or {}).get("vram_used_mib")


def _shared():
    a = sysspecs.shared_gpu_usage_mib() or {}
    return max((x.get("shared", 0) for x in a.values()), default=None)


LONG_PROMPT_TOKENS = 15000


def long_prompt(tokens):
    """About `tokens` tokens of real code (LLMDyno's own source, about 3.7 characters a token) and a short request."""
    root = Path(__file__).parent
    text, want = "", int(tokens * 3.7)
    for f in sorted(root.rglob("*.py")):
        if len(text) >= want:
            break
        text += f"\n# ==== {f.relative_to(root).as_posix()}\n" + f.read_text(encoding="utf-8", errors="replace")
    return text[:want] + "\n\nIn three sentences, what does the code above do?"


def _drafts(timings):
    """MTP drafting: how many drafted tokens llama.cpp checked and how many it kept."""
    n, ok = timings.get("draft_n") or 0, timings.get("draft_n_accepted") or 0
    return {"draft_tokens": n or None, "draft_accepted": ok if n else None,
            "draft_acceptance": round(ok / n, 2) if n else None}


def spill_verdict(out):
    """Did VRAM spill into shared system memory (Windows)? The driver spills only once dedicated VRAM is full, and it
    shows as speed: decoding collapses (measured: 22 tok/s where 100 was expected, or 103 → 58 tok/s after a long
    prompt, where it normally falls by a tenth to a fifth). Windows' shared-memory counter alone misleads: llama.cpp's
    pinned buffers grow it by 200-350 MiB, and experts kept in RAM without a memory map by gigabytes, with no spill."""
    grew = out.get("shared_delta_mib") or 0
    short, deep = out.get("decode_tps") or 0, out.get("deep_decode_tps") or 0
    projected = out.get("projected_decode_tps") or 0
    collapsed = bool(short and deep and deep < 0.6 * short)
    slow = bool(short and projected and short < 0.35 * projected)
    total, peak_abs = out.get("vram_total_mib") or 0, out.get("peak_vram_abs_mib") or 0
    near_full = bool(total and peak_abs and peak_abs > total - 400)
    if (collapsed or slow) and (near_full or grew > 384):
        what = (f"decoding fell from {short} to {deep} tok/s after a long prompt" if collapsed else
                f"decoding ran at {short} tok/s where about {projected} was projected")
        return True, (f"{what}, with VRAM full{f' and {grew} MiB in shared system memory' if grew > 384 else ''}: "
                      "this placement spills on this GPU. Raise the safety margin so LLMDyno places less on the GPU, "
                      "lower the context, or free VRAM.")
    return False, None


class _PeakVram:
    """Highest VRAM use while the test runs, sampled twice a second, relative to before the model loaded."""

    def __init__(self, before):
        self.before, self.values = before, []
        self._stop = threading.Event()

    def start(self):
        def loop():
            while not self._stop.is_set():
                g = sysspecs.gpu_usage()
                if g and g[0].get("vram_used_mib") is not None:
                    self.values.append(g[0]["vram_used_mib"])
                self._stop.wait(0.5)
        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()

    def peak_delta(self):
        if not self.values or self.before is None:
            return None
        return round(max(self.values) - self.before)


def tool_check(res):
    calls = res.get("tool_calls") or []
    if not calls:
        return False, "no tool call: the model answered in text" + (f" ({res['text'][:120]!r})" if res.get("text") else "")
    c = calls[0]
    args = c.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return False, f"tool call arguments are not valid JSON: {args[:120]!r}"
    if c.get("name") != "read_file":
        return False, f"called an unknown tool {c.get('name')!r}"
    if not isinstance(args, dict) or "todo" not in str(args.get("path", "")):
        return False, f"unexpected arguments {json.dumps(args)[:120]}"
    return True, f"read_file({json.dumps(args)})"


def run(ctx):
    pid = ctx.params["profile_id"]
    prof, model, prov = executor.load_profile(pid)
    out = {"at": time.time(), "ok": False}
    try:
        if prof["kind"] == "local":
            if not model or model["status"] != "ready":
                raise RuntimeError("the model file is not downloaded yet")
            ctx.progress(0.05, "waiting for the GPU")
            with executor.GPU_LOCK:
                spec = sysspecs.detect(force=True)
                pspecs, pbasis, pkey = llamacpp.placement_inputs(model, specs=spec)
                chk = memory.check(model["meta"], prof["params"], pspecs, os_name="nt" if sysspecs.IS_WIN else "posix",
                                   basis=pbasis, stable_key=pkey)
                out["projected_gpu_mib"] = chk["memory"]["gpu_total"]
                out["projected_decode_tps"] = chk.get("decode_tps_estimate")
                before, shared0 = _gpu_used(), _shared()
                ctx.progress(0.15, "loading the model")
                paths = [str(Path(model["local_dir"]) / f) for f in model["files"]]
                log = config.path("runs_dir") / "_smoke" / f"server_{pid}.log"
                peak = _PeakVram(before)
                try:
                    out["load_s"], launch = llamacpp.server.start_profile(paths[0], profiles.launch_params(chk["params"]),
                                                                          log, ctx=ctx)
                    pl = launch.get("placement") or chk.get("placement") or {}     # the former after an MTP fallback
                    out["placement"] = {k: v for k, v in pl.items() if k != "alternatives"}
                    after = _gpu_used()
                    out["vram_used_mib"] = (after - before) if after is not None and before is not None else None
                    peak.start()
                    ctx.progress(0.4, "measuring speed")
                    r1 = llm.complete(prof, None, SPEED_PROMPT, max_tokens=400, json_mode=False)
                    t = (r1.get("usage") or {}).get("timings") or {}
                    out.update({"decode_tps": round(t.get("predicted_per_second") or 0, 1) or None,
                                "sample": r1["text"][:400]})
                    out.update(_drafts(t))
                    # a long prompt: buffers grow with it, and on Windows a placement that fit after loading can spill
                    # here (measured: 103 tok/s with an empty context, 58 after 15k tokens); it also measures prompt speed
                    n_long = min(LONG_PROMPT_TOKENS, int(chk["params"]["ctx"]) // 2)
                    ctx.progress(0.6, f"a {n_long // 1000}k-token prompt")
                    r3 = llm.complete(prof, None, long_prompt(n_long), max_tokens=200, json_mode=False)
                    t3 = (r3.get("usage") or {}).get("timings") or {}
                    out.update({"prefill_tps": round(t3.get("prompt_per_second") or 0, 1) or None,
                                "long_prompt_tokens": t3.get("prompt_n"),
                                "deep_decode_tps": round(t3.get("predicted_per_second") or 0, 1) or None})
                    ctx.progress(0.8, "checking tool calls")
                    r2 = llm.complete(prof, None, TOOL_PROMPT, max_tokens=1024, json_mode=False, tools=TOOLS)
                    out["tool_call_ok"], out["tool_call_detail"] = tool_check(r2)
                finally:
                    peak.stop()
                    shared1 = _shared()
                    out["shared_delta_mib"] = (shared1 - shared0) if shared1 is not None and shared0 is not None else None
                    out["peak_vram_mib"] = peak.peak_delta()
                    out["peak_vram_abs_mib"] = round(max(peak.values)) if peak.values else None
                    out["vram_total_mib"] = (chk.get("gpu") or {}).get("total_mib")
                    llamacpp.server.stop()
            spill, why = spill_verdict(out)
            out["spill_detected"] = spill
            out["ok"] = out["tool_call_ok"] and not spill
            if spill:
                out["error"] = why
        else:
            ctx.progress(0.2, "calling the provider")
            t0 = time.time()
            r1 = llm.complete(prof, prov, SPEED_PROMPT, max_tokens=600, json_mode=False)
            out["latency_s"] = round(time.time() - t0, 2)
            gen = (r1.get("usage") or {}).get("output") or 0
            out["decode_tps"] = round(gen / max(out["latency_s"], 0.01), 1) if gen else None
            out["sample"] = r1["text"][:400]
            ctx.progress(0.6, "checking tool calls")
            r2 = llm.complete(prof, prov, TOOL_PROMPT, max_tokens=2048, json_mode=False, tools=TOOLS)
            out["tool_call_ok"], out["tool_call_detail"] = tool_check(r2)
            out["cost_usd"] = round((r1.get("cost_usd") or 0) + (r2.get("cost_usd") or 0), 6)
            out["ok"] = out["tool_call_ok"]
    except Exception as e:  # noqa: BLE001 - the error is the test result
        out["error"] = f"{type(e).__name__}: {e}"[:800]
        ctx.log(out["error"])
    with db.Session() as s:
        p = s.get(db.Profile, pid)
        p.smoke = out
        s.commit()
    events.publish("profiles", "update", {"id": pid, "smoke": out})
    ctx.result = out
