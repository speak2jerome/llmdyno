"""Cloud providers: vendors, keys, budgets, connection tests and price lookup."""
import time
from .. import db, secrets
from ..providers import registry as providers
from .. import errors
from ._common import _get


def list_vendors():
    return providers.VENDORS


def _provider_out(p):
    d = dict(p)
    saved = secrets.has(providers.secret_name(p["id"]))
    var = None if saved else providers.env_key(p["vendor"])[0]
    d["has_key"] = saved or bool(var)
    d["key_source"] = "saved" if saved else (f"env:{var}" if var else None)     # env: read when used, never saved
    d["key_hint"] = secrets.masked(providers.secret_name(p["id"])) if saved else (f"${var}" if var else None)
    from .. import llm
    d["spent_usd"] = round(llm.ledger_spent(p["id"]), 6)
    return d


def _clean_headers(h):
    """A provider's extra headers: names and values as strings. Auth headers are refused here, because the key has its
    own encrypted store."""
    if h is None:
        return {}
    if not isinstance(h, dict):
        raise errors.http(400, "headers must be an object of header names and values")
    out = {}
    for k, v in h.items():
        k = str(k).strip()
        if not k or any(c in k for c in " :\r\n"):
            raise errors.http(400, f"bad header name {k!r}")
        if k.lower() in ("authorization", "x-api-key", "api-key", "proxy-authorization"):
            raise errors.http(400, f"{k} carries the key: save the key with the provider's key setting instead")
        out[k] = str(v)
    return out


def list_providers():
    with db.Session() as s:
        return [_provider_out(db.row(p)) for p in s.query(db.Provider).order_by(db.Provider.created_at).all()]


def create_provider(body: dict):
    vendor = providers.BY_ID.get(body.get("vendor"))
    if not vendor:
        raise errors.http(400, "unknown vendor")
    style = body.get("api_style") or vendor["api_style"]
    if style not in vendor["styles"]:
        raise errors.http(400, f"{vendor['name']} supports {', '.join(vendor['styles'])}")
    base = (body.get("base_url") or vendor["styles"].get(style) or vendor["base_url"]).strip()
    if not base.startswith(("http://", "https://")):
        raise errors.http(400, "base URL must start with http:// or https://")
    budget = float(body.get("budget_usd", 5))
    if budget < 0:
        raise errors.http(400, "budget cannot be negative")
    pid = db.new_id("prov")
    with db.Session() as s:
        s.add(db.Provider(id=pid, vendor=vendor["id"], name=(body.get("name") or vendor["name"]).strip(), base_url=base,
                          api_style=style, budget_usd=budget, headers=_clean_headers(body.get("headers"))))
        s.commit()
    if body.get("api_key"):
        secrets.set(providers.secret_name(pid), body["api_key"])
    return _provider_out(_get(db.Provider, pid))


def patch_provider(pid: str, body: dict):
    p = _get(db.Provider, pid)
    vendor = providers.BY_ID.get(p["vendor"], providers.BY_ID["custom"])
    with db.Session() as s:
        obj = s.get(db.Provider, pid)
        assert obj is not None              # checked by _get() above
        if "name" in body:
            obj.name = body["name"].strip() or obj.name
        if "budget_usd" in body:
            if float(body["budget_usd"]) < 0:
                raise errors.http(400, "budget cannot be negative")
            obj.budget_usd = float(body["budget_usd"])
        if "api_style" in body:
            if body["api_style"] not in vendor["styles"]:
                raise errors.http(400, f"{vendor['name']} supports {', '.join(vendor['styles'])}")
            obj.api_style = body["api_style"]
            if p["vendor"] != "custom":
                obj.base_url = vendor["styles"][body["api_style"]] or obj.base_url
        if "base_url" in body:
            if not body["base_url"].startswith(("http://", "https://")):
                raise errors.http(400, "base URL must start with http:// or https://")
            obj.base_url = body["base_url"].strip()
        if "headers" in body:
            obj.headers = _clean_headers(body["headers"])
        s.commit()
    return _provider_out(_get(db.Provider, pid))


def set_provider_key(pid: str, body: dict):
    _get(db.Provider, pid)
    secrets.set(providers.secret_name(pid), body.get("api_key", ""))
    return _provider_out(_get(db.Provider, pid))


def del_provider_key(pid: str):
    secrets.delete(providers.secret_name(pid))
    return _provider_out(_get(db.Provider, pid))


def test_provider(pid: str):
    p = _get(db.Provider, pid)
    key = providers.provider_key(p)
    if not key and p["vendor"] not in providers.KEYLESS:
        raise errors.http(400, "add an API key first")
    try:
        res = providers.list_models(p["base_url"], p["api_style"], key, headers=p.get("headers") or {})
        ok, err = True, None
    except (PermissionError, ConnectionError) as e:
        res, ok, err = {"models": [], "latency_ms": None}, False, str(e)
    with db.Session() as s:
        obj = s.get(db.Provider, pid)
        assert obj is not None              # checked by _get() above
        obj.last_check = {"ok": ok, "error": err, "at": time.time(), "latency_ms": res["latency_ms"], "n_models": len(res["models"])}
        if ok:
            obj.models_cache = res["models"]
        s.commit()
    return {"ok": ok, "error": err, "models": res["models"], "latency_ms": res["latency_ms"]}


def reset_spend(pid: str):
    from .. import llm
    _get(db.Provider, pid)
    llm.ledger_reset(f"provider_{pid}")
    return _provider_out(_get(db.Provider, pid))


def delete_provider(pid: str):
    with db.Session() as s:
        n = s.query(db.Profile).filter(db.Profile.provider_id == pid).count()
        if n:
            raise errors.http(409, f"{n} profile(s) use this provider; delete them first")
        s.query(db.Provider).filter(db.Provider.id == pid).delete()
        s.commit()
    secrets.delete(providers.secret_name(pid))
    return {"ok": True}


def local_servers():
    """OpenAI-compatible servers running on this machine (Ollama, LM Studio, vLLM, SGLang, llama.cpp, LiteLLM)."""
    return providers.probe_local_servers()


def pricing_lookup(vendor: str, model: str):
    hit = providers.lookup_price(vendor, model)
    return {"match": hit}
