# pyright: strict, reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false, reportUnknownLambdaType=false
"""For programs that build on LLMDyno: where it keeps things, this machine in a stable shape, and API keys handed over
for the length of a process. See docs/BUILDING_ON.md."""
from __future__ import annotations

import contextlib
from collections.abc import Generator
from typing import Any

from ..errors import ForbiddenError, NotFoundError
from ._core import call, covers

__all__ = ["paths", "machine", "session_keys"]


@covers("GET /api/system/paths")
def paths() -> dict[str, Any]:
    """Where this LLMDyno keeps things: data_dir, models_dir, runs_dir, the run proxy (proxy_dir, proxy_script), the
    installed llama.cpp (llama_cpp), the ports (port, llama_port), the sandbox image, and each built-in harness with
    its image; plus llmdyno_version and api_version."""
    return call("system.runtime_paths")


@covers("GET /api/system/machine")
def machine(refresh: bool = False) -> dict[str, Any]:
    """This machine in a stable shape (summary_version 1): os {name, family, arch, supported}, cpu {name, cores,
    threads, avx2, neon}, ram_gb, ram_free_gb, gpus [{name, vendor, backend, vram_gb, vram_free_gb, bandwidth_gbs,
    unified_memory, driver}], primary_gpu, docker {installed, running, version, buildx} and notes. specs() has
    everything LLMDyno detects, in a shape that may grow."""
    return call("system.machine_summary", refresh=refresh)


def _secret_names(keys: dict[str, str]) -> dict[str, str]:
    """{provider id, name or vendor: key} -> {secret name: key}."""
    from ..providers.registry import secret_name
    providers = call("providers.list_providers")
    out: dict[str, str] = {}
    for ref, key in keys.items():
        hit = ([p for p in providers if p["id"] == ref] or [p for p in providers if p["name"] == ref]
               or [p for p in providers if p["vendor"] == ref])
        if not hit:
            raise NotFoundError(f"no provider {ref!r} to give a key to")
        for p in hit:
            out[secret_name(p["id"])] = key
    return out


@contextlib.contextmanager
def _scoped(names: list[str]) -> Generator[None, None, None]:
    from .. import secrets
    try:
        yield
    finally:
        secrets.forget(names)


def session_keys(keys: dict[str, str]) -> contextlib.AbstractContextManager[None]:
    """Hand API keys to LLMDyno for this process only, without writing them anywhere: {provider id, name or vendor:
    key}. Every call that needs a provider's key (benchmarks, quick tests, judging, launch_spec(include_key=True))
    finds it while the process runs. Use it as a context manager to drop the keys again at the end:

        with llmdyno.session_keys({"anthropic": vault.get("anthropic")}):
            llmdyno.bench(...)

    For programs that keep keys in a vault of their own; LLMDYNO_SECRETS=memory makes LLMDyno itself write no key
    anywhere. Works in-process only: over remote mode keys stay on the server, so this raises ForbiddenError."""
    from .. import secrets
    from ._backend import LocalBackend, backend
    if not isinstance(backend(), LocalBackend):
        raise ForbiddenError("session_keys() works in the LLMDyno server's own process; over remote mode, save the key "
                             "on the server with Provider.set_key()")
    named = _secret_names(keys)
    secrets.remember(named)
    return _scoped(list(named))
