"""Which LLMDyno servers run on this machine, so that commands acting on "the server" (llmdyno token) use the data
folder the running server uses instead of whatever folder they would open by default.

`llmdyno serve` writes ~/.llmdyno/servers/<port>.json ({pid, port, host, data_dir, version, url, trusted_networks,
started}) and removes it when it stops; entries whose process is gone are cleaned up when read."""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path

import psutil


def registry_dir() -> Path:
    return Path(os.environ.get("LLMDYNO_SERVERS_DIR") or (Path.home() / ".llmdyno" / "servers"))


def register(port: int, host: str, data_dir, version: str, trusted=()) -> Path:
    d = registry_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{int(port)}.json"
    shown = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    p.write_text(json.dumps({"pid": os.getpid(), "port": int(port), "host": host, "data_dir": str(data_dir),
                             "version": version, "url": f"http://{shown}:{int(port)}",
                             "trusted_networks": list(trusted), "started": time.time()}, indent=1), encoding="utf-8")
    return p


def unregister(path: Path) -> None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError):
        pass


def running() -> list[dict]:
    """The servers that are still running, newest first."""
    out = []
    d = registry_dir()
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("pid") and psutil.pid_exists(int(rec["pid"])):
            out.append(rec)
        else:
            p.unlink(missing_ok=True)
    return sorted(out, key=lambda r: -(r.get("started") or 0))


def lan_address() -> str | None:
    """This machine's address on its local network (the interface the default route uses), for sign-in links."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))            # a documentation address: nothing is sent, it only picks a route
        ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        s.close()
