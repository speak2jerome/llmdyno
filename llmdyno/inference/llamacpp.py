"""llama.cpp: install prebuilt releases, run llama-server, and dry-run memory fits with llama-fit-params."""
import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
import zipfile
from pathlib import Path

import httpx
import psutil

from .. import config
from ..system import specs as sysspecs
from . import placement

RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=12"
IS_WIN = os.name == "nt"
EXE = ".exe" if IS_WIN else ""


# ------------------------------------------------------------------ release assets
# Release assets are named like llama-b12606-bin-win-cuda-13.5-x64.zip, llama-b12606-bin-macos-arm64.tar.gz or
# llama-b12606-bin-ubuntu-vulkan-arm64.tar.gz; CUDA builds come with a separate cudart-llama-... runtime archive.
# The names are parsed rather than hardcoded because the CUDA/ROCm/OpenVINO versions move with every few releases.
ASSET_RE = re.compile(r"^llama-(?P<tag>b\d+)-bin-(?P<os>win|ubuntu|macos|linux)-(?P<spec>.+?)\.(?:zip|tar\.gz)$")
CUDART_RE = re.compile(r"^cudart-llama-(?:b\d+-)?bin-(?P<os>win|ubuntu)-cuda-(?P<ver>[\d.]+)-(?P<arch>x64|arm64)\."
                       r"(?:zip|tar\.gz)$")
ARCHES = ("x64", "arm64", "s390x")
OS_KEYS = {"windows": ("win",), "linux": ("ubuntu", "linux"), "macos": ("macos",)}


def parse_asset(name):
    """-> {os, arch, backend, version, flavor} for a llama.cpp binary archive, or None for anything else."""
    m = ASSET_RE.match(name)
    if not m:
        return None
    toks = m.group("spec").split("-")
    arch = next((t for t in toks if t in ARCHES), None)
    if not arch:
        return None
    ver = next((t for t in toks if re.fullmatch(r"\d+(\.\d+)+", t)), None)
    rest = [t for t in toks if t != arch and t != ver]
    os_ = m.group("os")
    if not rest:                                   # ubuntu-x64 is the CPU build; macos-arm64 includes Metal
        backend = "metal" if os_ == "macos" and arch == "arm64" else "cpu"
    elif rest[0] == "opencl":
        backend = "opencl-" + "-".join(rest[1:]) if rest[1:] else "opencl"
    else:
        backend = rest[0]
    flavor = "-".join(rest[1:]) if backend in ("sycl",) else ""
    return {"tag": m.group("tag"), "os": os_, "arch": arch, "backend": backend, "version": ver, "flavor": flavor}


def _ver_key(v):
    return tuple(int(x) for x in (v or "0").split("."))


def pick_assets(assets, os_family, arch, variant):
    """Main archive (plus the CUDA runtime archive when there is one) for a variant id such as 'cuda-13', 'cuda-12',
    'vulkan', 'metal', 'rocm', 'sycl', 'openvino', 'opencl-adreno' or 'cpu' on this OS/arch. None if absent."""
    want_backend, _, want_major = variant.partition("-") if variant.startswith("cuda-") else (variant, "", "")
    cands = []
    for a in assets:
        p = parse_asset(a["name"])
        if not p or p["os"] not in OS_KEYS[os_family] or p["arch"] != arch or p["backend"] != want_backend:
            continue
        if want_major and not (p["version"] or "").startswith(want_major + "."):
            continue
        if p["backend"] == "sycl" and p["flavor"] not in ("", "fp16"):
            continue                               # fp16 is the faster SYCL build; fp32 is for old iGPUs
        cands.append((p, a))
    if not cands:
        return None
    p, main = max(cands, key=lambda c: _ver_key(c[0]["version"]))
    if p["backend"] != "cuda":
        return [main]
    rt = next((a for a in assets if (m := CUDART_RE.match(a["name"])) and m["os"] == p["os"] and m["arch"] == arch
               and m["ver"] == p["version"]), None)
    return [main, rt] if rt else ([main] if os_family != "windows" else None)   # Windows needs the CUDA DLLs


def available_backends(assets, os_family, arch):
    """Every variant id this release offers for the OS/arch (used to show what can be installed)."""
    out = set()
    for a in assets:
        p = parse_asset(a["name"])
        if p and p["os"] in OS_KEYS[os_family] and p["arch"] == arch:
            out.add(f"cuda-{p['version'].split('.')[0]}" if p["backend"] == "cuda" and p["version"] else p["backend"])
    return out


VARIANT_LABEL = {"cuda-13": "CUDA 13", "cuda-12": "CUDA 12", "vulkan": "Vulkan", "metal": "Metal", "rocm": "ROCm",
                 "sycl": "SYCL", "openvino": "OpenVINO", "opencl-adreno": "OpenCL (Adreno)", "cpu": "CPU only"}


def variants(s=None):
    """Backend builds that make sense on this machine, best first."""
    s = s or sysspecs.detect()
    g = sysspecs.primary_gpu(s)
    fam, arch = s["os"].get("family") or sysspecs.os_family(), s["os"]["arch"]
    out = []
    if fam == "macos":
        if arch == "arm64":
            out.append({"id": "metal", "ok": True, "why": "Apple GPU through Metal, using unified memory"})
        out.append({"id": "cpu", "ok": True, "why": "Intel Mac: CPU build" if arch == "x64" else "no GPU acceleration"})
    else:
        if g and g["vendor"] == "NVIDIA":
            try:
                major = int(str(g.get("driver", "0")).split(".")[0])
            except ValueError:
                major = 0
            new_cuda = major >= 580
            out += [{"id": "cuda-13", "ok": new_cuda,
                     "why": "best for this GPU" if new_cuda else "needs NVIDIA driver 580 or newer"},
                    {"id": "cuda-12", "ok": True, "why": "for older drivers"}]
            out.sort(key=lambda v: not v["ok"])
        elif g and g["vendor"] == "AMD":
            out += [{"id": "vulkan", "ok": True, "why": "works on most Radeon GPUs"},
                    {"id": "rocm", "ok": True, "why": "faster on supported Radeon GPUs"}]
        elif g and g["vendor"] == "Intel":
            out += [{"id": "vulkan", "ok": True, "why": "works on Arc GPUs"},
                    {"id": "sycl", "ok": True, "why": "Intel oneAPI build"},
                    {"id": "openvino", "ok": True, "why": "Intel OpenVINO build"}]
        elif g and g.get("backend") == "opencl-adreno":
            out.append({"id": "opencl-adreno", "ok": True, "why": "Snapdragon Adreno GPU"})
        out += [{"id": "vulkan", "ok": True, "why": "generic GPU build"},
                {"id": "cpu", "ok": True, "why": "no GPU acceleration"}]
    seen, uniq = set(), []
    for v in out:
        if v["id"] not in seen:
            seen.add(v["id"])
            uniq.append({**v, "label": VARIANT_LABEL.get(v["id"], v["id"])})
    return uniq


def find_release(variant, os_family=None, arch=None):
    """Newest release whose assets for `variant` on this OS/arch are fully uploaded (fresh builds upload over a few
    minutes, so the very newest tag can be incomplete)."""
    os_family = os_family or sysspecs.os_family()
    arch = arch or sysspecs.norm_arch()
    r = httpx.get(RELEASES_API, timeout=30, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    for rel in r.json():
        if not re.fullmatch(r"b\d+", rel["tag_name"]):
            continue
        assets = [a for a in rel.get("assets", []) if a.get("state", "uploaded") == "uploaded"]
        chosen = pick_assets(assets, os_family, arch, variant)
        if chosen:
            return {"tag": rel["tag_name"], "published_at": rel["published_at"], "assets": chosen}
    raise RuntimeError(f"no recent llama.cpp release has a {VARIANT_LABEL.get(variant, variant)} build for "
                       f"{os_family}/{arch}")


def build_number(version):
    """11871 from "b11871", "version: 0.7.0-dev (build 11871, commit …)" or "version: 11871 (…)"; None if unknown."""
    m = re.search(r"\bb(\d{3,})\b", str(version or "")) or re.search(r"build\s+(\d+)", str(version or "")) \
        or re.search(r"version:\s*(\d+)\s*\(", str(version or ""))
    return int(m.group(1)) if m else None


def installed():
    s = config.get("llama_cpp")
    p = Path(s.get("path") or "")
    server = p / f"llama-server{EXE}" if p.is_dir() else p
    ok = server.is_file()
    build = build_number(s.get("version")) if ok else None
    return {"installed": ok, "path": str(server) if ok else "", "dir": str(server.parent) if ok else "",
            "version": f"b{build}" if build else s.get("version", ""), "build": build,
            "backend": s.get("backend", "")}


# ------------------------------------------------------------------ is it current?
# llama.cpp publishes a build for nearly every merged change, 20 to 40 a day. New model architectures, tokenizers and
# speed-ups arrive that way, so a build a few weeks old can be unable to load a new model or noticeably slower.
OUTDATED_BUILDS = 100                     # about four days of releases
_LATEST_TTL_S = 6 * 3600
# Changes that move LLMDyno's measured speeds: speculative decoding (MTP drafting) and MoE expert offload. A newer build
# that touches them is worth knowing about even when the installed one is otherwise recent.
SPEED_CHANGE_RE = re.compile(r"\b(spec(ulative)?|draft|mtp|moe|moe-cache|n-cpu-moe|experts?|offload)\b", re.I)


def _release_title(body):
    """The change a llama.cpp release was cut for: the first line of its notes that is not markup."""
    for line in (body or "").splitlines():
        line = line.strip()
        if line and not line.startswith("<"):
            return line[:200]
    return ""


def latest_release(refresh=False):
    """{tag, build, published_at, checked_at, recent} for llama.cpp's newest release, asked of GitHub at most every six
    hours (kept in <data>/cache/llama_cpp_latest.json); `recent` lists the last hundred builds with the change each was
    cut for. None when GitHub can't be reached and nothing is cached."""
    cache = config.DATA / "cache" / "llama_cpp_latest.json"
    old = None
    try:
        old = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if old and not refresh and time.time() - old.get("checked_at", 0) < _LATEST_TTL_S and "recent" in old:
        return old
    try:
        r = httpx.get(RELEASES_API.replace("per_page=12", "per_page=100"), timeout=10,
                      headers={"Accept": "application/vnd.github+json"})
        r.raise_for_status()
        rels = [x for x in r.json() if re.fullmatch(r"b\d+", x.get("tag_name", ""))]
        rel = rels[0]
    except (httpx.HTTPError, IndexError, ValueError, KeyError):
        return old
    out = {"tag": rel["tag_name"], "build": int(rel["tag_name"][1:]), "published_at": rel.get("published_at"),
           "checked_at": time.time(),
           "recent": [{"build": int(x["tag_name"][1:]), "title": _release_title(x.get("body"))} for x in rels]}
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out), encoding="utf-8")
    except OSError:
        pass
    return out


def update_status(refresh=False):
    """How the llama.cpp LLMDyno uses compares with the newest release: {installed, version, build, backend, managed,
    latest, latest_build, published_at, behind, outdated, variant, note}. `variant` is the build an update installs
    (the one in use, or the best for this machine when you pointed LLMDyno at your own folder)."""
    inst = installed()
    managed = inst["backend"] not in ("", "existing")
    try:
        best = next((v["id"] for v in variants() if v.get("ok")), "cpu")
    except Exception:  # noqa: BLE001 - detection problems must not hide the version check
        best = "cpu"
    out = {"installed": inst["installed"], "version": inst["version"], "build": inst["build"],
           "backend": inst["backend"], "managed": managed, "variant": inst["backend"] if managed else best,
           "latest": None, "latest_build": None, "published_at": None, "behind": None, "outdated": False, "note": None}
    rel = latest_release(refresh)
    if rel:
        out.update(latest=rel["tag"], latest_build=rel["build"], published_at=rel.get("published_at"))
    if not inst["installed"] or not rel:
        return out
    if inst["build"] is None:
        out["note"] = "the installed llama-server doesn't report a build number, so LLMDyno can't tell how old it is"
        return out
    out["behind"] = max(0, rel["build"] - inst["build"])
    out["outdated"] = out["behind"] >= OUTDATED_BUILDS
    # newer builds that change speculative decoding or MoE offload, the code LLMDyno's speed settings rely on
    out["speed_changes"] = [f"b{x['build']}: {x['title']}" for x in rel.get("recent") or []
                            if x["build"] > inst["build"] and SPEED_CHANGE_RE.search(x.get("title") or "")][:8]
    if out["outdated"]:
        out["note"] = (f"llama.cpp {inst['version']} is {out['behind']} builds behind the newest release ({rel['tag']}"
                       f"{', ' + str(rel['published_at'])[:10] if rel.get('published_at') else ''}). Newer builds load "
                       "newer models and are often faster.")
    if out["speed_changes"]:
        out["note"] = ((out["note"] + " " if out["note"] else "") +
                       f"{len(out['speed_changes'])} newer build(s) change speculative decoding or MoE offload, "
                       "which LLMDyno's speed settings use.")
    return out


def _prune_old_builds(keep, ctx=None):
    """After an install, delete LLMDyno's own older builds in <data>/bin/llama.cpp, keeping the new one and the one
    before it (to go back to). Folders you pointed LLMDyno at elsewhere are never touched."""
    root = config.path("bin_dir") / "llama.cpp"
    builds = sorted((d for d in root.iterdir() if d.is_dir() and re.match(r"b\d+-", d.name)
                     and not d.name.endswith(".partial")),
                    key=lambda d: (build_number(d.name) or 0, d.stat().st_mtime), reverse=True)
    kept = [d for d in builds if d.resolve() == Path(keep).resolve()][:1] or builds[:1]
    for d in builds:
        if d in kept or len(kept) < 2:
            if d not in kept:
                kept.append(d)
            continue
        try:
            shutil.rmtree(d)
            if ctx:
                ctx.log(f"Removed the older build {d.name}")
        except OSError as e:                       # a build still in use (Windows locks running files) stays
            if ctx:
                ctx.log(f"Kept {d.name}: {e}")


def binary(name):
    inst = installed()
    if not inst["installed"]:
        raise RuntimeError("llama.cpp is not installed; install it on the Setup page")
    p = Path(inst["dir"]) / f"{name}{EXE}"
    if not p.exists():
        raise RuntimeError(f"{p.name} is missing from the llama.cpp folder {inst['dir']}")
    return str(p)


def version_of(server_path):
    try:
        p = subprocess.run([server_path, "--version"], capture_output=True, text=True, timeout=30,
                           creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        out = p.stdout + p.stderr
        m = re.search(r"build\s+(\d+)", out) or re.search(r"version:\s*(\d+)\s*\(", out)
        return f"b{m.group(1)}" if m else out.strip().splitlines()[0][:60]
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return ""


def use_existing(path):
    """Point LLMDyno at a llama.cpp folder the user already has."""
    p = Path(path)
    server = p / f"llama-server{EXE}" if p.is_dir() else p
    if not server.is_file():
        raise FileNotFoundError(f"llama-server{EXE} not found in {path}")
    ver = version_of(str(server))
    config.save_settings({"llama_cpp": {"path": str(server.parent), "version": ver, "backend": "existing"}})
    return installed()


def _download(url, dest, ctx, frac0, frac1):
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                ctx.check()
                f.write(chunk)
                done += len(chunk)
                if total:
                    ctx.progress(frac0 + (frac1 - frac0) * done / total,
                                 f"downloading {dest.name}: {done / 2**20:.0f} / {total / 2**20:.0f} MiB")


def _extract(archive, target):
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(target)
    else:
        with tarfile.open(archive) as t:
            t.extractall(target, filter="data")


def install(ctx):
    variant = ctx.params["variant"]
    if server.running():
        # switching builds halfway through a plan would mix two llama.cpp versions in one set of results
        raise RuntimeError("a local model is loaded (a plan or quick test is using llama.cpp); update llama.cpp "
                           "after it finishes")
    before = installed()
    ctx.log(f"Looking for the newest llama.cpp release with a {variant} build ...")
    rel = find_release(variant)
    target = config.path("bin_dir") / "llama.cpp" / f"{rel['tag']}-{variant}"
    tmp = target.with_name(target.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    n = len(rel["assets"])
    for i, a in enumerate(rel["assets"]):
        ctx.log(f"Downloading {a['name']} ({a['size'] / 2**20:.0f} MiB)")
        arch = tmp / a["name"]
        _download(a["browser_download_url"], arch, ctx, 0.05 + 0.8 * i / n, 0.05 + 0.8 * (i + 1) / n)
        ctx.progress(None, f"extracting {a['name']}")
        _extract(arch, tmp)
        arch.unlink()
    servers = list(tmp.rglob(f"llama-server{EXE}"))
    if not servers:
        raise RuntimeError("archive did not contain llama-server")
    bindir = servers[0].parent
    if not IS_WIN:
        for f in bindir.iterdir():
            if f.is_file() and not f.suffix:
                f.chmod(0o755)
    if sysspecs.IS_MAC:
        # Gatekeeper refuses to run quarantined binaries; downloads made by some tools carry the flag
        subprocess.run(["xattr", "-cr", str(tmp)], capture_output=True, timeout=60)
    # the CUDA runtime archive extracts next to the binaries on Windows; on Linux keep libs beside the server
    if bindir != tmp:
        for f in tmp.iterdir():
            if f.is_file():
                shutil.move(str(f), bindir / f.name)
    shutil.rmtree(target, ignore_errors=True)
    tmp.rename(target)
    exe = next(target.rglob(f"llama-server{EXE}"))
    ver = version_of(str(exe)) or rel["tag"]
    config.save_settings({"llama_cpp": {"path": str(exe.parent), "version": ver, "backend": variant}})
    ctx.log(f"Installed llama.cpp {ver} ({variant}) at {exe.parent}"
            + (f", replacing {before['version']}" if before["installed"] and before["version"] != ver else ""))
    _prune_old_builds(target, ctx)
    latest_release(refresh=True)
    ctx.result = installed()


# ------------------------------------------------------------------ what the installed build offers
_caps_cache: dict = {}


def capabilities():
    """Features of the installed llama-server, read from its own --help (cached per binary): MTP drafting, the MoE
    expert cache, --load-mode (which replaced --no-mmap and --mlock), tensor overrides and the draft batch size."""
    inst = installed()
    if not inst["installed"]:
        return {}
    try:
        key = (inst["path"], os.path.getmtime(inst["path"]))
    except OSError:
        return {}
    if _caps_cache.get("key") != key:
        try:
            proc = subprocess.run([inst["path"], "--help"], capture_output=True, text=True, timeout=60,
                                  encoding="utf-8", errors="replace",
                                  creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
            text = (proc.stdout or "") + (proc.stderr or "")
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        _caps_cache.update(key=key, caps=parse_capabilities(text))
    return dict(_caps_cache["caps"])


def parse_capabilities(help_text):
    t = help_text or ""
    return {"mtp": "draft-mtp" in t, "moe_cache": "--moe-cache-mib" in t, "load_mode": "--load-mode" in t,
            "override_tensor": "--override-tensor" in t, "draft_ubatch": "--spec-draft-n-ubatch" in t,
            "known": bool(t)}


def resolve(meta, params, specs=None, model_files=None, port=None):
    """The profile's settings made concrete for this machine: expert placement, MTP, loading (see placement). They are
    sized against the machine, not against what this profile's own llama-server holds (decision_basis), and the same
    inputs give the same answer (placement.resolve_stable)."""
    from ..system import specs as sysspecs
    s, basis = decision_basis(specs or sysspecs.detect(), model_files, port)
    g = sysspecs.primary_gpu(s)
    free = (g.get("vram_free_mib") or g.get("vram_total_mib") or 0) if g else 0
    ram = (s.get("memory") or {}).get("available_bytes")
    key = str(model_files[0]) if model_files else None
    return placement.resolve_stable(meta, params, free, capabilities(), ram / 2**20 if ram else None,
                                    unified=bool(g and g.get("unified")), key=key, basis=basis)


# ------------------------------------------------------------------ memory our own servers hold
def _norm(path):
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError):
        return os.path.normcase(str(path))


def _started_record():
    """The llama-server this data folder's LLMDyno started last (pid, port, model), while it runs."""
    try:
        return json.loads((config.DATA / "cache" / "llama_server.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _private_ram_mib(proc):
    """RAM a process would give back when it exits: its private working set (unique set size). Pages of a
    memory-mapped model file are left out, because the OS already counts those as available (they are file cache),
    and so is memory committed but not resident (Windows' "private bytes" counts that)."""
    try:
        return round(proc.memory_full_info().uss / 2**20)
    except (psutil.AccessDenied, AttributeError, OSError):
        mi = proc.memory_info()
        return round(max(0, mi.rss - getattr(mi, "shared", 0)) / 2**20)


def own_servers(model_files=None, port=None):
    """llama-server processes whose memory a placement decision should treat as free, because loading the profile
    would replace them: the one LLMDyno started itself, and the one listening on `port` that serves one of
    `model_files` (asked through its /props). Each with the VRAM (per-process counters, else the server's own buffer
    log) and RAM it holds. Servers of other programs or other model files are not listed: their memory stays taken."""
    files = {_norm(f) for f in model_files or []}
    rec = _started_record() or {}
    found = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if "llama-server" not in (proc.info.get("name") or "").lower():
                continue
            ports = sorted({c.laddr.port for c in proc.net_connections(kind="tcp")
                            if c.status == psutil.CONN_LISTEN and c.laddr})
            why = None
            if rec.get("pid") == proc.pid or (server.proc is not None and server.proc.pid == proc.pid):
                why = "started by LLMDyno"
            elif port and int(port) in ports and files:
                try:
                    served = httpx.get(f"http://127.0.0.1:{int(port)}/props", timeout=3).json().get("model_path")
                except (httpx.HTTPError, ValueError):
                    served = None
                if served and _norm(served) in files:
                    why = "serves this profile's model"
            if why:
                found.append({"pid": proc.pid, "port": ports[0] if ports else None, "why": why,
                              "ram_mib": _private_ram_mib(proc)})
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    if found:
        vram = sysspecs.process_vram_mib([h["pid"] for h in found])
        for h in found:
            h["vram_mib"] = vram.get(h["pid"])
            if h["vram_mib"] is None and server.proc is not None and server.proc.pid == h["pid"]:
                bufs = (server.load_report().get("buffers") or {})
                h["vram_mib"] = round(sum(v for dev, b in bufs.items() if dev.upper().startswith(("CUDA", "ROCM",
                                     "VULKAN", "METAL", "SYCL")) for v in b.values())) or None
    return found


def model_files_of(model):
    """The local files of a model row (first shard first), or []."""
    if not model or not model.get("files") or not model.get("local_dir"):
        return []
    return [Path(model["local_dir"]) / f for f in model["files"]]


def placement_inputs(model, port=None, specs=None, force=False):
    """(specs, basis, stable key) for memory.check() on a model: free memory counting this profile's own servers as
    free, and the model file that keys the remembered answer."""
    files = model_files_of(model)
    s, basis = decision_basis(specs or sysspecs.detect(force=force), files, port or int(config.get("llama_port")))
    return s, basis, (str(files[0]) if files else None)


def decision_basis(specs, model_files=None, port=None):
    """The specs a placement decision uses: VRAM and RAM free now, plus what this profile's own servers hold
    (own_servers). Returns (specs, basis) with basis = {vram_free_mib, ram_free_mib, excluded: [...]}."""
    s = sysspecs.with_live_vram(specs)
    try:
        held = own_servers(model_files, port)
    except Exception:  # noqa: BLE001 - a process scan must never break a launch
        held = []
    g = sysspecs.primary_gpu(s)
    add_v = sum(h.get("vram_mib") or 0 for h in held)
    add_r = sum(h.get("ram_mib") or 0 for h in held)
    if g and add_v:
        total = g.get("vram_total_mib") or 0
        s = {**s, "gpus": [{**x, "vram_free_mib": min(total, (x.get("vram_free_mib") or 0) + add_v)} if x is g else x
                           for x in s["gpus"]]}
        g = sysspecs.primary_gpu(s)
    mem = dict(s.get("memory") or {})
    if add_r and mem.get("available_bytes") is not None:
        mem["available_bytes"] = min(mem.get("total_bytes") or 1e18, mem["available_bytes"] + add_r * 2**20)
        s = {**s, "memory": mem}
    basis = {"vram_free_mib": round(g.get("vram_free_mib") or 0) if g else None,
             "ram_free_mib": round(mem["available_bytes"] / 2**20) if mem.get("available_bytes") else None,
             "excluded": held}
    return s, basis


# ------------------------------------------------------------------ arguments
def server_args(model_path, p, port, host="127.0.0.1"):
    """llama-server command line for a profile's parameters (see profiles.LOCAL_DEFAULTS)."""
    a = [binary("llama-server"), "-m", str(model_path), "--host", host, "--port", str(port), "--jinja", "--metrics",
         "-c", str(p["ctx"]), "--parallel", str(p.get("parallel", 1)), "--no-mmproj"]
    a += ["-ngl", "all" if p.get("gpu_layers", "all") in ("all", 999, -1) else str(p["gpu_layers"])]
    a += ["--fit", "on" if p.get("auto_fit") else "off"]
    a += ["-fa", p.get("flash_attn", "on"), "-ctk", p.get("cache_k", "f16"), "-ctv", p.get("cache_v", "f16")]
    for flag, key in (("-t", "threads"), ("-b", "batch"), ("-ub", "ubatch")):
        if p.get(key):
            a += [flag, str(p[key])]
    # expert placement, MTP drafting, CPU-side tables and the loading mode, as resolve() decided them
    a += placement.flags(p, capabilities())
    if p.get("swa_full"):
        a += ["--swa-full"]
    s = p.get("sampling") or {}
    for flag, key in (("--temp", "temperature"), ("--top-p", "top_p"), ("--top-k", "top_k"), ("--min-p", "min_p"),
                      ("--repeat-penalty", "repeat_penalty"), ("--presence-penalty", "presence_penalty")):
        if s.get(key) is not None:
            a += [flag, str(s[key])]
    if p.get("template_kwargs"):
        a += ["--chat-template-kwargs", json.dumps(p["template_kwargs"])]
    if p.get("reasoning_budget") is not None:
        a += ["--reasoning-budget", str(p["reasoning_budget"])]
    a += [str(x) for x in p.get("extra_args", [])]
    return a


FIT_ROW = re.compile(r"\|\s+-\s+(?P<dev>[^|]+?)\s+\|\s+(?P<total>\d+)\s+=\s+(?P<free>\d+)\s+\+\s+\(\s*(?P<self>\d+)\s+=\s+"
                     r"(?P<model>\d+)\s+\+\s+(?P<ctx>\d+)\s+\+\s+(?P<compute>\d+)\)")
HOST_ROW = re.compile(r"\|\s+-\s+Host\s+\|\s+(?P<self>\d+)\s+=\s+(?P<model>\d+)\s+\+\s+(?P<ctx>\d+)\s+\+\s+(?P<compute>\d+)")


def fit_params(model_path, p, margin_mib=1024):
    """Dry-run allocation for the profile's exact arguments. Returns the memory breakdown in MiB:
    the first table is the profile as configured, plus what llama.cpp's auto-fit would change."""
    args = server_args(model_path, p, 0)[1:]
    # keep only arguments llama-fit-params understands (it shares llama's common params)
    drop = {"--host", "--port", "--metrics", "--jinja", "--no-mmproj", "--parallel", "--chat-template-kwargs",
            "--reasoning-budget", "--fit"}
    keep, i = [], 0
    while i < len(args):
        if args[i] in drop:
            i += 1 if args[i] in ("--metrics", "--jinja", "--no-mmproj") else 2
            continue
        keep.append(args[i])
        i += 1
    cmd = [binary("llama-fit-params"), *keep, "-fitt", str(margin_mib), "-lv", "4"]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=240,
                          creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
    text = proc.stdout + "\n" + proc.stderr
    devices, host = [], None
    first = True
    for line in text.splitlines():
        m = FIT_ROW.search(line)
        if m and first:
            devices.append({k: (int(v) if v.isdigit() else v.strip()) for k, v in m.groupdict().items()})
        h = HOST_ROW.search(line)
        if h and first:
            host = {k: int(v) for k, v in h.groupdict().items()}
            first = False   # the first device+host table describes the requested configuration
    fitted = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    ngl = re.search(r"-ngl\s+(\d+)", fitted)
    reduce = re.search(r"need to reduce device memory by (\d+) MiB", text)
    failed = "failed to fit" in text.lower() or proc.returncode != 0
    return {"ok": not failed or bool(devices), "devices": devices, "host": host, "fitted_args": fitted,
            "fitted_ngl": int(ngl.group(1)) if ngl else None, "short_by_mib": int(reduce.group(1)) if reduce else 0,
            "seconds": round(time.time() - t0, 1), "returncode": proc.returncode,
            "log_tail": "\n".join(text.strip().splitlines()[-12:])}


# ------------------------------------------------------------------ server lifecycle
def free_port(port):
    """A llama-server left over from a crash (or a second LLMDyno) still holding our port is killed; anything
    else on the port is an error the user has to resolve, so we never kill a process we did not start."""
    try:
        conns = [c for c in psutil.net_connections("tcp") if c.laddr and c.laddr.port == port and c.status == "LISTEN"]
    except (psutil.AccessDenied, OSError):
        return
    for c in conns:
        try:
            p = psutil.Process(c.pid)
            if "llama-server" in p.name().lower():
                p.kill()
                p.wait(10)
            else:
                raise RuntimeError(f"port {port} is used by {p.name()} (pid {c.pid}); change the llama.cpp port in "
                                   "Settings or close that program")
        except (psutil.NoSuchProcess, psutil.TimeoutExpired):
            continue


class Server:
    """One llama-server process at a time (the GPU is exclusive)."""

    def __init__(self):
        self.proc = None
        self.model_path = None
        self.args = None
        self.log_path = None
        self.port = None
        self._logf = None
        self.lock = threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, model_path, params, log_path, host="127.0.0.1", timeout=900, ctx=None):
        self.stop()
        port = int(config.get("llama_port"))
        free_port(port)
        args = server_args(model_path, params, port, host)
        log_path = Path(log_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._logf = open(log_path, "a", encoding="utf-8", errors="replace")
        self._logf.write(f"\n==== {time.ctime()} {' '.join(args)}\n")
        self._logf.flush()
        self.proc = subprocess.Popen(args, stdout=self._logf, stderr=subprocess.STDOUT,
                                     creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        self.model_path, self.args, self.log_path, self.port = str(model_path), args, log_path, port
        try:      # so placement decisions in any LLMDyno process count this server's memory as free (own_servers)
            rec = config.DATA / "cache" / "llama_server.json"
            rec.parent.mkdir(parents=True, exist_ok=True)
            rec.write_text(json.dumps({"pid": self.proc.pid, "port": port, "model": str(model_path),
                                       "started": time.time()}), encoding="utf-8")
        except OSError:
            pass
        t0 = time.time()
        while time.time() - t0 < timeout:
            if ctx:
                ctx.check()
            if self.proc.poll() is not None:
                tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]
                raise RuntimeError("llama-server exited during load:\n" + "\n".join(tail))
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=3).json().get("status") == "ok":
                    return round(time.time() - t0, 1)
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(1.5)
        self.stop()
        raise TimeoutError(f"llama-server did not become ready within {timeout}s")

    def start_profile(self, model_path, params, log_path, host="127.0.0.1", timeout=900, ctx=None):
        """start() with settings resolve() made concrete. If llama-server will not start with MTP drafting (a build
        or a model that turns it down), it starts again without it, so a run never fails for the speed-up alone.
        Returns (load seconds, the settings it runs with)."""
        try:
            return self.start(model_path, params, log_path, host, timeout, ctx), params
        except RuntimeError as e:
            if params.get("mtp") != "on":
                raise
            why = next((ln.strip() for ln in reversed(str(e).splitlines()) if ln.strip()), "")[:200]
            p = {**params, "mtp": "off", "mtp_draft_max": None, "spec_draft_ubatch": None}
            pl = dict(p.get("placement") or {})
            pl.update(mtp=False, mtp_draft_max=None,
                      notes=[*pl.get("notes", []), f"llama-server would not start with MTP drafting, so it runs "
                                                    f"without it ({why})"])
            p["placement"] = pl
            if ctx:
                ctx.log(f"llama-server refused MTP drafting; starting without it: {why}")
            return self.start(model_path, p, log_path, host, timeout, ctx), p

    def stop(self, force=False):
        """force=True kills at once (panic stop); otherwise llama-server gets 30 s to exit cleanly."""
        with self.lock:
            proc, self.proc = self.proc, None
            logf, self._logf = self._logf, None
        if proc and proc.poll() is None:
            if force:
                proc.kill()
            else:
                proc.terminate()
            try:
                proc.wait(5 if force else 30)
            except subprocess.TimeoutExpired:
                proc.kill()
        if logf:
            logf.close()
        rec = _started_record()
        if proc and rec and rec.get("pid") == proc.pid:
            try:
                (config.DATA / "cache" / "llama_server.json").unlink()
            except OSError:
                pass

    def props(self):
        return httpx.get(f"http://127.0.0.1:{self.port}/props", timeout=10).json()

    def load_report(self):
        """What llama-server actually did: offloaded layers, buffer sizes, fit adjustments."""
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except (OSError, AttributeError):
            return {}
        text = text[text.rfind("==== "):]
        rep = {}
        m = re.search(r"offloaded (\d+)/(\d+) layers to GPU", text)
        if m:
            rep["offloaded_layers"], rep["total_layers"] = int(m.group(1)), int(m.group(2))
        for kind, pat in (("model", r"(\w+)\s+model buffer size\s*=\s*([\d.]+) MiB"),
                          ("kv", r"(\w+)\s+KV buffer size\s*=\s*([\d.]+) MiB"),
                          ("compute", r"(\w+)\s+compute buffer size\s*=\s*([\d.]+) MiB")):
            for dev, mib in re.findall(pat, text):
                rep.setdefault("buffers", {}).setdefault(dev, {}).setdefault(kind, 0.0)
                rep["buffers"][dev][kind] += float(mib)
        fit = re.findall(r"common_params_fit_impl: (.+)", text)
        if fit:
            rep["fit_notes"] = fit[-6:]
        m = re.search(r"n_ctx(?:_seq)?\s*=\s*(\d+)", text)
        if m:
            rep["n_ctx"] = int(m.group(1))
        return rep


server = Server()


# ------------------------------------------------------------------ does this build know the model?
_names_cache: dict = {}


def _library_bytes():
    """The installed llama.cpp library (or, for a static build, llama-server itself) as bytes, or None."""
    inst = installed()
    if not inst.get("installed"):
        return None, None
    d = Path(inst.get("dir") or Path(inst["path"]).parent)
    for cand in (d / "llama.dll", d / "libllama.so", d / "libllama.dylib", d.parent / "lib" / "libllama.so",
                 d.parent / "lib" / "libllama.dylib", Path(inst["path"])):
        if cand.is_file():
            key = (str(cand), cand.stat().st_mtime)
            if _names_cache.get("key") != key:
                _names_cache.update(key=key, data=cand.read_bytes())
            return _names_cache["data"], inst
    return None, inst


def arch_support(meta):
    """Can the installed llama.cpp load this model? Every architecture and pre-tokenizer name a build supports is
    compiled into its library as a string, so a name that isn't there means "unknown model architecture" or "unknown
    pre-tokenizer type" when the model loads. Worth knowing before a 20 GB download. Returns {supported: True, False or
    None (no llama.cpp, or nothing to check), names checked, missing, build, note}."""
    names = list(dict.fromkeys(n for n in ((meta or {}).get("arch"), (meta or {}).get("tokenizer_pre"))
                               if n and n != "default"))
    data, inst = _library_bytes()
    build = re.search(r"build (\d+)", (inst or {}).get("version") or "")
    build = build.group(1) if build else None
    if data is None or not names:
        return {"supported": None, "checked": names, "missing": [], "build": build, "note": None}
    # the linker may merge a name into the end of a longer one ("qwen2" inside "rwkv6qwen2"), so look for the name
    # and its terminating null byte rather than a whole string
    missing = [n for n in names if (n.encode() + b"\x00") not in data]
    note = None
    if missing:
        what = " and ".join(f"'{n}'" for n in missing)
        note = (f"The installed llama.cpp{f' (build {build})' if build else ''} does not know {what}, so it can't load "
                "this model. Update llama.cpp on the Setup page (or llmdyno.update_llama_cpp()) before downloading.")
    return {"supported": not missing, "checked": names, "missing": missing, "build": build, "note": note}
