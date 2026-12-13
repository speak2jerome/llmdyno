"""LLM profiles: a model plus the exact settings it is benchmarked with."""
import json
import time
from pathlib import Path
from .. import __version__, config, db, jobs, memory, profiles, smoke
from ..benchmarks import registry as benches
from ..inference import llamacpp
from .. import errors
from ._common import OS_NAME, _context_table, _full_meta, _get, download


def _profile_out(p, model = None, provider = None):
    d = dict(p)
    d["model"] = model and {k: model[k] for k in ("id", "name", "quant", "repo", "size_bytes", "status")}
    d["provider"] = provider and {k: provider[k] for k in ("id", "name", "vendor", "api_style")}
    if d.get("fit", {}).get("raw"):
        d["fit"] = {k: v for k, v in d["fit"].items() if k != "raw"} | {"has_exact": True}
    return d


def list_profiles():
    with db.Session() as s:
        out = []
        for p in s.query(db.Profile).order_by(db.Profile.created_at).all():
            m = s.get(db.Model, p.model_id) if p.model_id else None
            v = s.get(db.Provider, p.provider_id) if p.provider_id else None
            out.append(_profile_out(db.row(p), db.row(m) if m else None, db.row(v) if v else None))
        return out


def profile_defaults(kind: str = 'local', model_id: str | None = None):
    if kind == "local":
        return profiles.default_local(_full_meta(model_id) if model_id else None)
    return dict(profiles.CLOUD_DEFAULTS)


def _validate(kind, params):
    errs = profiles.validate_local(params) if kind == "local" else profiles.validate_cloud(params)
    if errs:
        raise errors.http(400, "; ".join(errs))


def create_profile(body: dict):
    kind = body.get("kind")
    if kind not in ("local", "cloud"):
        raise errors.http(400, "kind must be local or cloud")
    name = (body.get("name") or "").strip()
    if not name:
        raise errors.http(400, "name is required")
    if kind == "local":
        m = _get(db.Model, body.get("model_id") or "")
        params = profiles.merge(profiles.default_local(m["meta"]), body.get("params"))
    else:
        _get(db.Provider, body.get("provider_id") or "")
        if not (body.get("remote_model") or "").strip():
            raise errors.http(400, "choose a model id")
        params = profiles.merge(profiles.CLOUD_DEFAULTS, body.get("params"))
    _validate(kind, params)
    pid = db.new_id("prof")
    with db.Session() as s:
        s.add(db.Profile(id=pid, name=name, kind=kind, model_id=body.get("model_id") if kind == "local" else None,
                         provider_id=body.get("provider_id") if kind == "cloud" else None,
                         remote_model=(body.get("remote_model") or "").strip(), params=params,
                         pricing=body.get("pricing") or {}, notes=body.get("notes", ""), tags=body.get("tags") or []))
        s.commit()
    return get_profile(pid)


def get_profile(pid: str):
    p = _get(db.Profile, pid)
    m = _get(db.Model, p["model_id"]) if p["model_id"] else None
    v = _get(db.Provider, p["provider_id"]) if p["provider_id"] else None
    return _profile_out(p, m, v)


def patch_profile(pid: str, body: dict):
    p = _get(db.Profile, pid)
    params = profiles.merge(p["params"], body.get("params")) if "params" in body else p["params"]
    if "params" in body and isinstance(body["params"].get("sampling"), dict):
        params["sampling"] = {**p["params"].get("sampling", {}), **body["params"]["sampling"]}
    _validate(p["kind"], params)
    with db.Session() as s:
        obj = s.get(db.Profile, pid)
        assert obj is not None              # checked by _get() above
        for k in ("name", "notes", "tags", "pricing", "remote_model"):
            if k in body:
                setattr(obj, k, body[k].strip() if isinstance(body[k], str) else body[k])
        if not obj.name:
            raise errors.http(400, "name is required")
        obj.params = params
        obj.updated_at = time.time()
        if "params" in body:
            obj.fit = {}
        s.commit()
    return get_profile(pid)


def delete_profile(pid: str):
    with db.Session() as s:
        n = s.query(db.Run).filter(db.Run.profile_id == pid, db.Run.status.in_(["queued", "running", "grading"])).count()
        if n:
            raise errors.http(409, "this profile has queued or running runs")
        s.query(db.Profile).filter(db.Profile.id == pid).delete()
        s.commit()
    return {"ok": True}


def duplicate_profile(pid: str):
    p = _get(db.Profile, pid)
    nid = db.new_id("prof")
    with db.Session() as s:
        s.add(db.Profile(id=nid, name=p["name"] + " (copy)", kind=p["kind"], model_id=p["model_id"],
                         provider_id=p["provider_id"], remote_model=p["remote_model"], params=p["params"],
                         pricing=p["pricing"], notes=p["notes"], tags=p["tags"]))
        s.commit()
    return get_profile(nid)


def check_profile(body: dict):
    """Live memory check for the profile editor. exact=true also runs llama-fit-params (local files only)."""
    from ..hub import hf
    hf.refresh_meta(body["model_id"])
    m = _get(db.Model, body["model_id"])
    params = profiles.merge(profiles.default_local(m["meta"]), body.get("params"))
    errs = profiles.validate_local(params)
    if errs:
        return {"errors": errs}
    fit = None
    # free memory counts this profile's own llama-server as free, so the editor's "Runs as" and check() don't show a
    # worse placement because the model is loaded
    specs, basis, key = llamacpp.placement_inputs(m, force=bool(body.get("exact")))
    if body.get("exact") and m["status"] == "ready" and llamacpp.installed()["installed"]:
        try:
            fit = llamacpp.fit_params(Path(m["local_dir"]) / m["files"][0],
                                      profiles.launch_params(llamacpp.resolve(m["meta"], params, specs,
                                                                              llamacpp.model_files_of(m))),
                                      int(config.get("default_vram_margin_mib")))
        except Exception as e:  # noqa: BLE001 - fall back to the estimate
            fit = {"error": str(e)}
    bench_list = [benches.get(b) for b in body.get("benchmark_ids", []) if b]
    chk = memory.check(m["meta"], params, specs, fit=fit if fit and fit.get("devices") else None, os_name=OS_NAME,
                       benchmarks=bench_list, basis=basis, stable_key=key)
    support = llamacpp.arch_support(m["meta"])
    if support["supported"] is False:
        chk["warnings"].insert(0, memory.warning("danger", "llama_cpp_arch", support["note"]))
    chk["llama_cpp"] = support
    if fit and fit.get("devices") and body.get("profile_id"):
        with db.Session() as s:
            obj = s.get(db.Profile, body["profile_id"])
            if obj:
                obj.fit = {"verdict": chk["verdict"], "at": time.time(), "memory": chk["memory"], "raw": fit}
                s.commit()
    chk["fit_error"] = (fit or {}).get("error")
    chk["contexts"] = _context_table(m["meta"], params)
    return chk


def smoke_profile(pid: str):
    p = _get(db.Profile, pid)
    return {"job_id": jobs.submit("smoke", f"Test profile {p['name']}", smoke.run, {"profile_id": pid}, ref=pid)}


def export_profile(pid: str):
    p = get_profile(pid)
    out = {"llmdyno_profile": 1, "llmdyno_version": __version__, "name": p["name"], "kind": p["kind"], "params": p["params"],
           "pricing": p["pricing"], "notes": p["notes"], "tags": p["tags"], "remote_model": p["remote_model"],
           "model": p["model"] and {"repo": p["model"]["repo"], "name": p["model"]["name"], "quant": p["model"]["quant"]},
           "provider_vendor": p["provider"] and p["provider"]["vendor"]}
    return download(json.dumps(out, indent=2), f'{p["name"]}.profile.json', "application/json")


def import_profile(body: dict):
    if body.get("llmdyno_profile") != 1:
        raise errors.http(400, "not a LLMDyno profile file")
    with db.Session() as s:
        if body["kind"] == "local":
            want = body.get("model") or {}
            m = next((m for m in s.query(db.Model).all() if m.repo == want.get("repo") and m.quant == want.get("quant")), None)
            if not m:
                raise errors.http(409, f"download {want.get('repo')} {want.get('quant')} first, then import again")
            return create_profile({"kind": "local", "name": body["name"], "model_id": m.id, "params": body["params"],
                                   "notes": body.get("notes", ""), "tags": body.get("tags") or []})
        prov = next((v for v in s.query(db.Provider).all() if v.vendor == body.get("provider_vendor")), None)
        if not prov:
            raise errors.http(409, f"add a {body.get('provider_vendor')} provider first, then import again")
        return create_profile({"kind": "cloud", "name": body["name"], "provider_id": prov.id,
                               "remote_model": body.get("remote_model"), "params": body["params"],
                               "pricing": body.get("pricing") or {}, "notes": body.get("notes", "")})


def launch_spec(pid: str, harness: str = "pi", proxy: str = "llmdyno-proxy", session_id: str = "llmdyno",
                port: int | None = None, include_key: bool = False):
    """How to run a profile with a harness outside LLMDyno's own runner, built from the same functions a benchmark run
    uses: the llama-server command line (local profiles), the run proxy's script and environment, and the harness's
    files, environment and commands. include_key adds the provider's API key; it is only honoured in-process (the web
    API never returns keys). spec_version changes only when the shape does."""
    from ..harnesses import catalog
    from ..llm import ledger_dir, ledger_spent
    from ..runner import executor, sandbox
    try:
        prof, model, prov = executor.load_profile(pid)
    except KeyError as e:
        raise errors.http(404, f"no profile {pid}") from e
    try:
        h = catalog.get(harness, executor.custom_harnesses())
    except KeyError as e:
        raise errors.http(404, f"no harness {harness}") from e
    try:
        upstream, style, model_name, key = executor.endpoint(prof, model, prov, h)
    except ValueError as e:
        raise errors.http(409, str(e)) from e
    p = prof["params"] or {}
    out = {"spec_version": 1, "llmdyno_version": __version__, "kind": prof["kind"], "api_style": style,
           "model_name": model_name, "local": None, "provider": None, "thinking": None, "effort": None}
    if prof["kind"] == "local":
        if not model:
            raise errors.http(409, f"the profile {prof['name']!r} has no model file any more")
        path = Path(model["local_dir"]) / model["files"][0]
        lport = int(port or config.get("llama_port"))
        host = sandbox.llama_bind_host()
        # the automatic settings (expert placement, MTP drafting, loading) are resolved for this machine now, the way
        # a benchmark run would resolve them, so an application gets the same speed from the same arguments
        # sized against the machine, not against this profile's own server on `port` if it is already running
        resolved = llamacpp.resolve(model.get("meta") or {}, p, model_files=llamacpp.model_files_of(model),
                                    port=lport) if model.get("meta") else p
        try:
            args, problem = llamacpp.server_args(path, profiles.launch_params(resolved), lport, host), None
        except (RuntimeError, ValueError, errors.LLMDynoError) as e:    # no llama.cpp: the rest still holds
            args, problem = None, str(e)
        pl = resolved.get("placement") or {}
        out["local"] = {"model_path": str(path), "model_exists": path.exists(), "model": model["name"],
                        "quant": model.get("quant"),
                        "server": {"args": args, "error": problem, "host": host, "port": lport,
                                   "llama_dir": llamacpp.installed().get("dir")},
                        "placement": {k: pl.get(k) for k in ("moe_placement", "n_cpu_moe", "n_layer", "moe_cache_mib", "mtp",
                                                             "mtp_draft_max", "load_mode", "cpu_tensors", "margin_mib",
                                                             "notes", "basis")} if pl else None,
                        "llama_cpp": llamacpp.arch_support(model.get("meta"))}
        upstream = f"http://host.docker.internal:{lport}"
        ledgers = []
    else:
        if not key and prov and prov["vendor"] not in _keyless():
            raise errors.http(409, f"no API key is saved for {prov['name']}")
        thinking, effort = executor.thinking_settings(prof, prov, style, upstream, model_name, key)
        out.update(thinking=thinking, effort=effort)
        ledgers = [{"name": f"provider_{prov['id']}", "budget": prov["budget_usd"]}] \
            if prov and prov["vendor"] != "custom" else []
        out["provider"] = {"id": prov["id"], "name": prov["name"], "vendor": prov["vendor"],
                           "budget_usd": prov["budget_usd"], "spent_usd": round(ledger_spent(prov["id"]), 6)} \
            if prov else None
    env = sandbox.proxy_env(upstream, style, prof.get("pricing") if prof["kind"] != "local" else None, ledgers,
                            executor.provider_headers(prov), prof["kind"] == "local", out["thinking"], out["effort"],
                            writer=proxy)
    out["proxy"] = {"script": str(sandbox.PROXY_DIR / "llm_proxy.py"), "dir": str(sandbox.PROXY_DIR), "alias": proxy,
                    "port": 8081, "upstream": upstream, "env": env, "ledger_dir": str(ledger_dir()),
                    "mounts": {"/logs": "where proxy.jsonl and transcript.jsonl are written",
                               "/budget": "ledger_dir", "/app": "dir (read-only)"}}
    if include_key:
        out["proxy"]["key"] = key or ""
    rc = executor.run_ctx(prof, style, model_name, proxy, session_id)
    out["profile"] = {"id": prof["id"], "name": prof["name"], "kind": prof["kind"], "params": p,
                      "pricing": prof.get("pricing") or {}, "remote_model": prof.get("remote_model") or None,
                      "ctx": rc.ctx, "max_tokens": rc.max_tokens}
    out["harness"] = {"id": h.id, "name": h.name, "version": h.version, "image": h.image(), "api_style": style,
                      "apis": list(h.apis), "multi_stage": h.multi_stage, "tool_style": getattr(h, "tool_style", "native"),
                      "home": catalog.HOME, "workspace": catalog.WORKSPACE, "files": h.files(rc), "env": h.env(rc),
                      "command_first": h.command(rc, 1, 2), "command_continue": h.command(rc, 2, 2)}
    return out


def _keyless():
    from ..providers import registry
    return registry.KEYLESS
