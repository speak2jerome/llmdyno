"""Record LLMDyno's public Python API (every name in llmdyno.__all__, its signature, and the public methods and
properties of its classes) in tests/fixtures/public_api.json, with the API_VERSION it belongs to.

    python scripts/snapshot_public_api.py          # after a deliberate change, once API_VERSION is bumped
    python scripts/snapshot_public_api.py --check  # exit 1 if the API differs from the snapshot

tests/test_public_api.py compares the live API with this file: additions need a minor API_VERSION bump, and a
removed name or a changed signature needs a major one. Programs building on LLMDyno rely on that promise.
"""
import inspect
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "fixtures" / "public_api.json"
sys.path.insert(0, str(ROOT))


def _sig(obj) -> str:
    try:
        return str(inspect.signature(obj))
    except (TypeError, ValueError):
        return "(...)"


def surface() -> dict:
    os.environ.setdefault("LLMDYNO_DATA", tempfile.mkdtemp(prefix="llmdyno-api-"))
    import llmdyno
    from llmdyno import lib
    names, members = {}, {}
    for name in sorted(lib.__all__):
        obj = getattr(lib, name)
        if inspect.isclass(obj):
            names[name] = "class"
            if issubclass(obj, BaseException):
                continue
            for attr, val in sorted(vars(obj).items()):
                if attr.startswith("_"):
                    continue
                if isinstance(val, property):
                    members[f"{name}.{attr}"] = "property"
                elif inspect.isfunction(val):
                    members[f"{name}.{attr}"] = _sig(val)
        elif callable(obj):
            names[name] = _sig(obj)
        else:
            names[name] = f"= {obj!r}" if name != "API_VERSION" else "constant"
    return {"api_version": llmdyno.API_VERSION, "names": names, "members": members}


def main() -> int:
    data = surface()
    if "--check" in sys.argv:
        current = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        return 0 if current == data else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(data['names'])} names, {len(data['members'])} members, "
          f"API {data['api_version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
