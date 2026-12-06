"""Cloud vendors and OpenAI-compatible endpoints, connection tests and price lookup."""
import json
import re
import time

import httpx

from .. import config

# api_style: openai-chat (Chat Completions), openai-responses (Responses API), anthropic (Messages API)
VENDORS = [
    {"id": "openai", "name": "OpenAI", "base_url": "https://api.openai.com/v1", "api_style": "openai-responses",
     "styles": {"openai-responses": "https://api.openai.com/v1", "openai-chat": "https://api.openai.com/v1"},
     "keys_url": "https://platform.openai.com/api-keys", "openrouter_prefix": "openai",
     "notes": "Automatic prompt caching; the Responses API keeps reasoning between turns."},
    {"id": "anthropic", "name": "Anthropic (Claude)", "base_url": "https://api.anthropic.com", "api_style": "anthropic",
     "styles": {"anthropic": "https://api.anthropic.com", "openai-chat": "https://api.anthropic.com/v1"},
     "keys_url": "https://console.anthropic.com/settings/keys", "openrouter_prefix": "anthropic",
     "notes": "Use the native Messages API: prompt caching and extended thinking are not available on the OpenAI-compatible endpoint."},
    {"id": "google", "name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
     "api_style": "openai-chat", "styles": {"openai-chat": "https://generativelanguage.googleapis.com/v1beta/openai"},
     "keys_url": "https://aistudio.google.com/apikey", "openrouter_prefix": "google",
     "notes": "OpenAI-compatible endpoint with implicit caching; reasoning_effort maps to thinking budgets."},
    {"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.deepseek.com/v1", "anthropic": "https://api.deepseek.com/anthropic"},
     "keys_url": "https://platform.deepseek.com/api_keys", "openrouter_prefix": "deepseek",
     "notes": "Context caching on disk is automatic and billed at the cache-hit price."},
    {"id": "moonshot", "name": "Moonshot (Kimi)", "base_url": "https://api.moonshot.ai/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.moonshot.ai/v1", "anthropic": "https://api.moonshot.ai/anthropic"},
     "keys_url": "https://platform.moonshot.ai/console/api-keys", "openrouter_prefix": "moonshotai",
     "notes": "Some Kimi coding models require thinking to be enabled."},
    {"id": "zai", "name": "Z.ai (GLM)", "base_url": "https://api.z.ai/api/paas/v4", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.z.ai/api/paas/v4", "anthropic": "https://api.z.ai/api/anthropic"},
     "keys_url": "https://z.ai/manage-apikey/apikey-list", "openrouter_prefix": "z-ai",
     "notes": "No Responses API, so Codex CLI cannot use GLM directly."},
    {"id": "qwen", "name": "Alibaba Qwen (Model Studio)", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
     "api_style": "openai-chat", "styles": {"openai-chat": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"},
     "keys_url": "https://modelstudio.console.alibabacloud.com/", "openrouter_prefix": "qwen",
     "notes": "International endpoint; mainland accounts use dashscope.aliyuncs.com."},
    {"id": "minimax", "name": "MiniMax", "base_url": "https://api.minimax.io/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.minimax.io/v1", "anthropic": "https://api.minimax.io/anthropic"},
     "keys_url": "https://platform.minimax.io/user-center/basic-information/interface-key", "openrouter_prefix": "minimax"},
    {"id": "xai", "name": "xAI (Grok)", "base_url": "https://api.x.ai/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.x.ai/v1", "openai-responses": "https://api.x.ai/v1"},
     "keys_url": "https://console.x.ai/", "openrouter_prefix": "x-ai"},
    {"id": "mistral", "name": "Mistral", "base_url": "https://api.mistral.ai/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.mistral.ai/v1"}, "keys_url": "https://console.mistral.ai/api-keys",
     "openrouter_prefix": "mistralai"},
    {"id": "openrouter", "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://openrouter.ai/api/v1"}, "keys_url": "https://openrouter.ai/settings/keys",
     "openrouter_prefix": "", "notes": "One key for hundreds of models; prices come from OpenRouter itself."},
    {"id": "groq", "name": "Groq", "base_url": "https://api.groq.com/openai/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.groq.com/openai/v1"}, "keys_url": "https://console.groq.com/keys"},
    {"id": "together", "name": "Together AI", "base_url": "https://api.together.xyz/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.together.xyz/v1"}, "keys_url": "https://api.together.ai/settings/api-keys"},
    {"id": "fireworks", "name": "Fireworks AI", "base_url": "https://api.fireworks.ai/inference/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.fireworks.ai/inference/v1"}, "keys_url": "https://fireworks.ai/account/api-keys"},
    {"id": "cerebras", "name": "Cerebras", "base_url": "https://api.cerebras.ai/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "https://api.cerebras.ai/v1"}, "keys_url": "https://cloud.cerebras.ai/"},
    {"id": "litellm", "name": "LiteLLM proxy", "base_url": "http://host.docker.internal:4000/v1", "api_style": "openai-chat",
     "styles": {"openai-chat": "", "openai-responses": "", "anthropic": ""}, "key_optional": True,
     "keys_url": "https://docs.litellm.ai/docs/proxy/quick_start",
     "notes": "Run `litellm --model bedrock/... ` (or a config) on this machine: Azure OpenAI, Bedrock, Vertex AI and "
              "100+ providers behind one OpenAI-compatible endpoint. The key is the proxy's master key, if it has one. "
              "Prices come from LiteLLM's own table when the litellm package is installed."},
    {"id": "custom", "name": "Custom OpenAI-compatible", "base_url": "http://host.docker.internal:11434/v1",
     "api_style": "openai-chat", "styles": {"openai-chat": "", "openai-responses": "", "anthropic": ""}, "key_optional": True,
     "keys_url": "", "notes": "Ollama (:11434/v1), LM Studio (:1234/v1), vLLM or SGLang (:8000/v1), or any gateway. "
                              "Use host.docker.internal to reach a server on this machine from the sandbox proxy."},
]
BY_ID = {v["id"]: v for v in VENDORS}
# vendors whose endpoint may run without a key (a local server, a LiteLLM proxy without a master key)
KEYLESS = {v["id"] for v in VENDORS if v.get("key_optional")}
# OpenAI-compatible servers people run on their own machine, by their usual port
LOCAL_SERVERS = [("ollama", "Ollama", 11434), ("lmstudio", "LM Studio", 1234), ("vllm", "vLLM", 8000),
                 ("sglang", "SGLang", 30000), ("llamacpp", "llama.cpp server", 8080), ("litellm", "LiteLLM proxy", 4000)]


def probe_local_servers(timeout=0.5):
    """Which OpenAI-compatible servers answer on this machine, with their models. Ports are checked in parallel."""
    import concurrent.futures

    def probe(entry):
        sid, name, port = entry
        url = f"http://127.0.0.1:{port}/v1"
        try:
            r = httpx.get(f"{url}/models", timeout=timeout)
            data = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            return None
        return {"id": sid, "name": name, "port": port, "url": url,
                "docker_url": f"http://host.docker.internal:{port}/v1",
                "models": sorted(m.get("id") for m in data["data"] if isinstance(m, dict) and m.get("id"))}
    with concurrent.futures.ThreadPoolExecutor(len(LOCAL_SERVERS)) as pool:
        return [x for x in pool.map(probe, LOCAL_SERVERS) if x]


def litellm_price(model_id):
    """Price per 1M tokens from LiteLLM's own table (when the litellm package is installed)."""
    try:
        import litellm
    except ImportError:
        return None
    c = litellm.model_cost.get(model_id) or litellm.model_cost.get(model_id.split("/", 1)[-1])
    if not c or not c.get("input_cost_per_token"):
        return None
    per_m = lambda v: None if v is None else round(v * 1e6, 6)   # noqa: E731
    return {"id": model_id, "name": model_id, "context": c.get("max_input_tokens"),
            "input": per_m(c.get("input_cost_per_token")), "output": per_m(c.get("output_cost_per_token")),
            "cached": per_m(c.get("cache_read_input_token_cost")), "source": "litellm", "match": "exact"}


def secret_name(provider_id):
    return f"provider:{provider_id}"


# the environment variables each vendor's key is usually in
ENV_KEYS = {
    "openai": ["OPENAI_API_KEY"], "anthropic": ["ANTHROPIC_API_KEY"], "google": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "deepseek": ["DEEPSEEK_API_KEY"], "moonshot": ["MOONSHOT_API_KEY"], "zai": ["ZAI_API_KEY"],
    "qwen": ["DASHSCOPE_API_KEY"], "minimax": ["MINIMAX_API_KEY"], "xai": ["XAI_API_KEY"],
    "mistral": ["MISTRAL_API_KEY"], "openrouter": ["OPENROUTER_API_KEY"], "groq": ["GROQ_API_KEY"],
    "together": ["TOGETHER_API_KEY"], "fireworks": ["FIREWORKS_API_KEY"], "cerebras": ["CEREBRAS_API_KEY"],
    "litellm": ["LITELLM_API_KEY", "LITELLM_MASTER_KEY"],
}


def env_key(vendor):
    """(variable, value) of the first set environment variable for this vendor's key, or (None, None)."""
    import os
    for var in ENV_KEYS.get(vendor, []):
        if os.environ.get(var):
            return var, os.environ[var].strip()
    return None, None


def provider_key(provider):
    """The key to use for a provider: the saved one (or one handed over with session_keys()), else the vendor's
    usual environment variable of this process, read at the moment it is needed and never saved. A server started
    with ANTHROPIC_API_KEY set can use it for an Anthropic provider that has no saved key."""
    from .. import secrets
    if not provider:
        return None
    saved = secrets.get(secret_name(provider["id"]))
    return saved or env_key(provider.get("vendor"))[1]


def auth_headers(api_style, key):
    if not key:
        return {}
    if api_style == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {key}"}


def host_url(url):
    """The sandbox proxy reaches host services via host.docker.internal; this process reaches them via localhost."""
    return re.sub(r"//host\.docker\.internal(?=[:/])", "//127.0.0.1", url)


def list_models(base_url, api_style, key, timeout=20, headers=None):
    """GET <base>/models. Returns sorted model ids; raises with a readable message on auth or network errors.
    headers: the provider's extra headers, sent along with the key."""
    url = host_url(base_url).rstrip("/")
    url = f"{url}/v1/models" if api_style == "anthropic" and not url.endswith("/v1") else f"{url}/models"
    t0 = time.time()
    try:
        r = httpx.get(url, headers={**auth_headers(api_style, key), **(headers or {})}, timeout=timeout, params={"limit": 1000}
                      if api_style == "anthropic" else None)
    except httpx.HTTPError as e:
        raise ConnectionError(f"could not reach {url}: {type(e).__name__}") from e
    if r.status_code in (401, 403):
        raise PermissionError(f"{r.status_code}: the API key was rejected")
    if r.status_code >= 400:
        raise ConnectionError(f"{r.status_code} from {url}: {r.text[:200]}")
    data = r.json()
    items = data.get("data") if isinstance(data, dict) else data
    ids = sorted({(m.get("id") or m.get("name") or "").removeprefix("models/") for m in items or [] if isinstance(m, dict)})
    return {"models": [i for i in ids if i], "latency_ms": round((time.time() - t0) * 1000)}


# ------------------------------------------------------------------ pricing via the OpenRouter public catalog
_OR_URL = "https://openrouter.ai/api/v1/models"


def openrouter_catalog(max_age_s=86400):
    cp = config.DATA / "cache" / "openrouter_models.json"
    if cp.exists() and time.time() - cp.stat().st_mtime < max_age_s:
        return json.loads(cp.read_text(encoding="utf-8"))
    r = httpx.get(_OR_URL, timeout=30)
    r.raise_for_status()
    rows = []
    for m in r.json().get("data", []):
        p = m.get("pricing") or {}
        f = lambda k, p=p: round(float(p[k]) * 1e6, 4) if p.get(k) not in (None, "", "-1") else None   # noqa: E731
        rows.append({"id": m["id"], "name": m.get("name"), "context": m.get("context_length"),
                     "input": f("prompt"), "output": f("completion"), "cached": f("input_cache_read"),
                     "tools": "tools" in (m.get("supported_parameters") or []),
                     "reasoning": "reasoning" in (m.get("supported_parameters") or [])})
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def lookup_price(vendor_id, model_id):
    """Best match in the OpenRouter catalog: exact '<prefix>/<model>', then normalised equality, then prefix.
    LiteLLM models ("bedrock/anthropic.claude-…") use LiteLLM's own price table first."""
    if vendor_id == "litellm":
        hit = litellm_price(model_id)
        if hit:
            return hit
        model_id = model_id.split("/")[-1]
    try:
        cat = openrouter_catalog()
    except (httpx.HTTPError, OSError, ValueError):
        return None
    prefix = (BY_ID.get(vendor_id) or {}).get("openrouter_prefix")
    cands = [m for m in cat if not m["id"].endswith(":batch") and not m["id"].endswith(":free")]
    tag = lambda m, how: {**m, "match": how} if m else None   # noqa: E731
    if vendor_id == "openrouter":
        return tag(next((m for m in cands if m["id"] == model_id), None), "exact")
    if prefix:
        hit = next((m for m in cands if m["id"] == f"{prefix}/{model_id}"), None)
        if hit:
            return tag(hit, "exact")
        same_vendor = [m for m in cands if m["id"].startswith(prefix + "/")]
    else:
        same_vendor = cands
    nm = _norm(model_id.split("/")[-1])
    hit = next((m for m in same_vendor if _norm(m["id"].split("/")[-1]) == nm), None)
    if hit:
        return tag(hit, "exact")
    pref = sorted((m for m in same_vendor if _norm(m["id"].split("/")[-1]).startswith(nm) or nm.startswith(
        _norm(m["id"].split("/")[-1]))), key=lambda m: abs(len(m["id"]) - len(model_id)))
    return tag(pref[0], "approximate") if pref else None
