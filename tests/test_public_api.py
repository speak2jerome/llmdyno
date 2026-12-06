"""The public Python API only changes on purpose: the snapshot in tests/fixtures/public_api.json, taken by
scripts/snapshot_public_api.py, must match the live API, and llmdyno.API_VERSION must move with it (minor for
additions, major for anything removed or changed). Programs building on LLMDyno pin to API_VERSION."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _snapshot_module():
    spec = importlib.util.spec_from_file_location("snapshot_public_api", ROOT / "scripts" / "snapshot_public_api.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_public_api_matches_its_snapshot_and_version():
    live = _snapshot_module().surface()
    saved = json.loads((ROOT / "tests" / "fixtures" / "public_api.json").read_text(encoding="utf-8"))
    if live == saved:
        return
    old_major, old_minor = (int(x) for x in saved["api_version"].split("."))
    new_major, new_minor = (int(x) for x in live["api_version"].split("."))
    removed = [k for part in ("names", "members") for k in saved[part] if k not in live[part]]
    changed = [k for part in ("names", "members") for k in saved[part]
               if k in live[part] and live[part][k] != saved[part][k]]
    added = [k for part in ("names", "members") for k in live[part] if k not in saved[part]]
    if removed or changed:
        assert new_major > old_major, (f"the public API lost or changed {removed + changed}: that breaks programs built "
                                       "on LLMDyno. Keep the old form (deprecate it), or bump the major part of "
                                       "API_VERSION in llmdyno/sdk/__init__.py, then run scripts/snapshot_public_api.py")
    elif added:
        assert (new_major, new_minor) > (old_major, old_minor), (
            f"the public API gained {added}: bump the minor part of API_VERSION in llmdyno/sdk/__init__.py")
    raise AssertionError("the public API changed and API_VERSION was bumped: run python scripts/snapshot_public_api.py "
                         "and commit tests/fixtures/public_api.json")
