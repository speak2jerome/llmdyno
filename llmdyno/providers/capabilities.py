"""What a cloud model accepts, asked of its provider and remembered.

For Anthropic-style endpoints: does the model take a thinking budget, or only adaptive thinking? The Models API says
so (`capabilities.thinking.types.enabled.supported`); the answer is cached for a week in
<data>/cache/model_capabilities.json. When the endpoint has no Models API (a gateway, no network), the model's name
decides (proxy/anthropic_compat.thinks_adaptively)."""
from __future__ import annotations

import json
import threading
import time

from .. import config
from ..proxy import anthropic_compat
from . import registry

WEEK = 7 * 86400
_lock = threading.Lock()


def _cache_path():
    return config.DATA / "cache" / "model_capabilities.json"


def _load() -> dict:
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    p = _cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)


def _ask_anthropic(base_url: str, model: str, key: str | None, headers: dict | None) -> dict | None:
    import httpx
    base = registry.host_url(base_url).rstrip("/")
    url = f"{base}/models/{model}" if base.endswith("/v1") else f"{base}/v1/models/{model}"
    h = {**registry.auth_headers("anthropic", key or ""), **(headers or {})}
    h.setdefault("anthropic-version", "2023-06-01")
    r = httpx.get(url, headers=h, timeout=10)
    if r.status_code != 200:
        return None
    caps = (r.json() or {}).get("capabilities") or {}
    types = (caps.get("thinking") or {}).get("types") or {}
    if not types:
        return None
    return {"budget": bool((types.get("enabled") or {}).get("supported")),
            "adaptive": bool((types.get("adaptive") or {}).get("supported")),
            "effort": bool((caps.get("effort") or {}).get("supported", True))}


def anthropic_thinking(base_url: str, model: str, key: str | None = None, headers: dict | None = None,
                       ask: bool = True) -> dict:
    """{"adaptive": True/False/None, "effort": bool, "source": "models api" | "name" | "cache"}. adaptive=True means
    the model refuses thinking budgets, so requests must use adaptive thinking and output_config.effort."""
    cache_key = f"{registry.host_url(base_url).rstrip('/')}|{model}"
    with _lock:
        hit = _load().get(cache_key)
    if isinstance(hit, dict) and time.time() - float(hit.get("at") or 0) < WEEK:
        return {"adaptive": hit.get("adaptive_only"), "effort": hit.get("effort", True), "source": "cache"}
    found = None
    if ask:
        try:
            found = _ask_anthropic(base_url, model, key, headers)
        except Exception:  # noqa: BLE001 - no Models API there, no network: the name decides
            found = None
    if found is None:
        return {"adaptive": anthropic_compat.thinks_adaptively(model), "effort": True, "source": "name"}
    adaptive_only = found["adaptive"] and not found["budget"]
    with _lock:
        data = _load()
        data[cache_key] = {"at": time.time(), "adaptive_only": adaptive_only, "effort": found["effort"]}
        _save(data)
    return {"adaptive": adaptive_only, "effort": found["effort"], "source": "models api"}
