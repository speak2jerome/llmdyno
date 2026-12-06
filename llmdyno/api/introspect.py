"""The web server's routes, with their full paths, for the parity check, the remote backend and the generated clients.

FastAPI up to 0.12x copies an included router's routes into app.routes with the prefix applied. Newer releases keep
the router as one entry (an included-router object holding the original router and its include prefix), so walking
app.routes alone misses every /api route there. This walks both layouts."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any


def walk(routes: Iterable[Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """(full path, route) for every route, descending into included routers."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None and hasattr(inner, "routes"):
            ctx = getattr(r, "include_context", None)
            yield from walk(inner.routes, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        yield prefix + getattr(r, "path", ""), r


def app_routes(app: Any = None) -> list[tuple[str, Any]]:
    """(full path, route) for every route of LLMDyno's web server (or of `app`)."""
    if app is None:
        from ..server import app
    return list(walk(app.routes))


def api_routes(app: Any = None) -> list[tuple[str, Any]]:
    """(full path, route) for the FastAPI endpoint routes only (no WebSocket, docs or static files)."""
    from fastapi.routing import APIRoute
    return [(p, r) for p, r in app_routes(app) if isinstance(r, APIRoute)]
