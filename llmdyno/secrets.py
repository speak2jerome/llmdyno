"""Local secret store for API keys and tokens.

Where a value is kept depends on the system (`backend_name()` says which, `llmdyno doctor` shows it):

* **Windows:** encrypted with DPAPI, bound to the current Windows user, in <data>/secrets.json.
* **macOS:** the login Keychain. **Linux:** the Secret Service (GNOME Keyring, KWallet), both through the `keyring`
  package. secrets.json then only records that the value exists and where.
* **Anywhere else** (a headless Linux server or CI, where no Secret Service runs): <data>/secrets.json in plain text,
  readable only by its owner (mode 600). `llmdyno doctor` warns about it.
* **LLMDYNO_SECRETS=memory:** nothing is written anywhere. Values set in this process (or handed over with
  llmdyno.session_keys()) last as long as the process, and providers fall back to their usual environment variables.

LLMDYNO_SECRETS can also name a backend outright: dpapi, keyring, file or memory. Values stored in plain text by an
older version move into the OS store the first time they are read. Keys are never returned by the API, never written
to logs, and never enter an agent sandbox: only the proxy container receives the key it needs."""
import base64
import contextlib
import ctypes
import hashlib
import json
import os
import threading

from . import config

_lock = threading.Lock()
IS_WIN = os.name == "nt"
SERVICE = "LLMDyno"
BACKENDS = ("auto", "dpapi", "keyring", "file", "memory")

_memory: dict = {}          # values that live only in this process: session_keys(), the memory backend
_store = {"checked": False, "keyring": None, "error": None}


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect):
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    inp = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0x01, ctypes.byref(out)):   # CRYPTPROTECT_UI_FORBIDDEN
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


# ------------------------------------------------------------------ which store
def _wanted():
    v = (os.environ.get("LLMDYNO_SECRETS") or "auto").strip().lower()
    if v not in BACKENDS:
        raise ValueError(f"LLMDYNO_SECRETS={v!r}: use one of {', '.join(BACKENDS)}")
    return v


def _keyring():
    """The OS keyring (macOS Keychain, Linux Secret Service) when one works here, else None. Checked once per
    process with a write, read and delete of a probe value, because a keyring package without a running service
    only fails when used."""
    if _store["checked"]:
        return _store["keyring"]
    _store["checked"] = True
    try:
        import keyring
        kr = keyring.get_keyring()
        mod = type(kr).__module__
        if mod.startswith(("keyring.backends.fail", "keyrings.alt")) or getattr(kr, "priority", 1) <= 0:
            _store["error"] = f"no usable keyring ({type(kr).__name__})"
            return None
        probe = f"probe:{os.getpid()}"
        kr.set_password(SERVICE, probe, "ok")
        ok = kr.get_password(SERVICE, probe) == "ok"
        with contextlib.suppress(Exception):
            kr.delete_password(SERVICE, probe)
        if not ok:
            _store["error"] = "the keyring did not return what was stored"
            return None
        _store["keyring"] = kr
        return kr
    except ImportError:
        _store["error"] = "the keyring package is not installed"
    except Exception as e:  # noqa: BLE001 - KeyringError, a locked or absent Secret Service, D-Bus errors
        _store["error"] = f"{type(e).__name__}: {e}"[:200]
    return None


def backend_name():
    """Where new values go: "dpapi", "keyring" (with the keyring's name), "file" or "memory"."""
    w = _wanted()
    if w == "memory":
        return "memory"
    if w in ("auto", "dpapi") and IS_WIN:
        return "dpapi"
    if w == "file":
        return "file"
    kr = _keyring() if w in ("auto", "keyring") else None
    return f"keyring ({type(kr).__name__})" if kr else "file"


def status():
    """{backend, encrypted, note} for doctor and the docs."""
    name = backend_name()
    if name == "dpapi":
        return {"backend": name, "encrypted": True, "note": "encrypted with DPAPI for this Windows user"}
    if name.startswith("keyring"):
        return {"backend": name, "encrypted": True, "note": "kept in the system keyring"}
    if name == "memory":
        return {"backend": name, "encrypted": True,
                "note": "never written: keys last for the process (LLMDYNO_SECRETS=memory)"}
    why = _store.get("error") or ("LLMDYNO_SECRETS=file" if _wanted() == "file" else "no keyring")
    return {"backend": name, "encrypted": False,
            "note": f"plain text in secrets.json, readable only by you ({why})"}


def _account(name):
    """Keyring entries are named per data folder, so two data folders never share or overwrite a key."""
    folder = hashlib.sha1(str(config.DATA).encode()).hexdigest()[:12]
    return f"{folder}:{name}"


# ------------------------------------------------------------------ secrets.json
def _path():
    return config.DATA / "secrets.json"


def _load():
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d):
    config.DATA.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    if not IS_WIN:
        os.chmod(tmp, 0o600)
    os.replace(tmp, _path())


def _write(d, name, value):
    """Store value under name in the chosen backend; d is secrets.json's content, updated in place."""
    backend = backend_name()
    if backend == "memory":
        _memory[name] = value
        d.pop(name, None)
        return
    if backend == "dpapi":
        d[name] = {"dpapi": base64.b64encode(_dpapi(value.encode(), True)).decode()}
        return
    kr = _keyring() if backend.startswith("keyring") else None
    if kr is not None:
        try:
            kr.set_password(SERVICE, _account(name), value)
            d[name] = {"keyring": True}
            return
        except Exception as e:  # noqa: BLE001 - the keyring was locked or went away: keep the value, in the file
            _store["error"] = f"{type(e).__name__}: {e}"[:200]
    d[name] = {"plain": value}


# ------------------------------------------------------------------ the API
def set(name, value):  # noqa: A001 - mirrors dict-like API
    value = (value or "").strip()
    with _lock:
        d = _load()
        old = d.get(name) or {}
        if old.get("keyring") and not value:
            kr = _keyring()
            if kr is not None:
                with contextlib.suppress(Exception):
                    kr.delete_password(SERVICE, _account(name))
        _memory.pop(name, None)
        if not value:
            d.pop(name, None)
        else:
            _write(d, name, value)
        _save(d)


def get(name):
    if name in _memory:
        return _memory[name]
    with _lock:
        d = _load()
        v = d.get(name)
        if not v:
            return None
        if "dpapi" in v:
            try:
                return _dpapi(base64.b64decode(v["dpapi"]), False).decode()
            except OSError:
                return None
        if v.get("keyring"):
            kr = _keyring()
            try:
                return kr.get_password(SERVICE, _account(name)) if kr is not None else None
            except Exception:  # noqa: BLE001
                return None
        plain = v.get("plain")
        if plain and backend_name() not in ("file", "memory"):
            _write(d, name, plain)                    # an older version's plain-text value: move it into the store
            if "plain" not in d[name]:
                _save(d)
        return plain


def has(name):
    if name in _memory:
        return True
    with _lock:
        return name in _load()


def delete(name):
    set(name, "")


def masked(name):
    v = get(name)
    if not v:
        return None
    return f"{v[:3]}…{v[-4:]}" if len(v) > 10 else "•" * len(v)


def remember(values, persist=False):
    """Make values available under their names. persist=False keeps them in this process only, never written."""
    for name, value in values.items():
        if persist:
            set(name, value)
        elif value:
            _memory[name] = str(value).strip()


def forget(names):
    for name in names:
        _memory.pop(name, None)


def migrate():
    """Move every plain-text value into the OS store, when one is in use. Returns how many moved."""
    if backend_name() in ("file", "memory"):
        return 0
    moved = 0
    with _lock:
        d = _load()
        for name, v in list(d.items()):
            if isinstance(v, dict) and v.get("plain"):
                _write(d, name, v["plain"])
                moved += "plain" not in d[name]
        if moved:
            _save(d)
    return moved
