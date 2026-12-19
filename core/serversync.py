"""服务器模组同步：导出同步包，客户端按清单替换 mods / config。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from . import config


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug(s: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_-]+", "_", s or "sync")
    return s.strip("_")[:40] or "sync"


def _meta(version_id: str) -> dict:
    from . import mods
    mc = mods.base_mc_version(version_id)
    loader = ""
    if version_id.startswith("fabric-loader-"):
        loader = "fabric"
    return {"mc": mc, "loader": loader}


def _state_path(version_id: str) -> Path:
    return config.mods_dir(version_id) / ".mclite-sync-state.json"


def export_sync(version_id: str) -> dict:
    version_id = (version_id or "").strip()
    if not version_id:
        raise RuntimeError("先选择一个已安装版本")
    if version_id in (".", "..") or "/" in version_id or "\\" in version_id:
        raise RuntimeError("非法的版本 ID")
    moddir = config.mods_dir(version_id)
    moddir.mkdir(parents=True, exist_ok=True)
    outdir = config.game_dir() / "server-sync"
    outdir.mkdir(parents=True, exist_ok=True)
    name = _slug(version_id)
    path = outdir / f"{name}.mclite-sync.zip"
    files = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(moddir.iterdir()):
            if not f.is_file():
                continue
            if not (f.name.lower().endswith(".jar") or f.name.lower().endswith(".jar.disabled")):
                continue
            if f.name.lower().endswith(".disabled"):
                continue
            files.append({"file": f.name, "sha1": _sha1(f), "size": f.stat().st_size})
            z.write(f, "mods/" + f.name)
        vdir = config.versions_dir() / version_id
        if (vdir / "config").is_dir():
            for f in (vdir / "config").rglob("*"):
                if f.is_file():
                    z.write(f, "config/" + f.relative_to(vdir / "config").as_posix())
        for n in ("options.txt", "servers.dat"):
            if (vdir / n).is_file():
                z.write(vdir / n, n)
        manifest = {"format": "mclite-sync/1", "name": version_id, "mc": _meta(version_id)["mc"],
                    "loader": _meta(version_id)["loader"], "files": files,
                    "createdAt": time.time()}
        z.writestr("sync.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return {"ok": True, "path": str(path), "file": path.name, "mods": len(files),
            "size": path.stat().st_size, "mc": manifest["mc"]}


def sync_from_url(version_id: str, url: str) -> dict:
    version_id = (version_id or "").strip()
    url = (url or "").strip()
    if not version_id:
        raise RuntimeError("先选择一个已安装版本")
    if version_id in (".", "..") or "/" in version_id or "\\" in version_id:
        raise RuntimeError("非法的版本 ID")
    if not url:
        raise RuntimeError("先填同步包地址")
    if not url.lower().startswith(("http://", "https://")):
        raise RuntimeError("同步地址要以 http:// 或 https:// 开头")
    moddir = config.mods_dir(version_id)
    moddir.mkdir(parents=True, exist_ok=True)
    fd, tmpname = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    tmp = Path(tmpname)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "MCLite/2.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        return sync_from_file(version_id, tmp)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def sync_from_file(version_id: str, path: Path) -> dict:
    version_id = (version_id or "").strip()
    path = Path(path)
    moddir = config.mods_dir(version_id)
    moddir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        if "sync.json" not in z.namelist():
            raise RuntimeError("同步包缺少 sync.json")
        manifest = json.loads(z.read("sync.json").decode("utf-8"))
        if manifest.get("format") != "mclite-sync/1":
            raise RuntimeError("同步包格式不支持")
        wanted = {str(m.get("file")): m for m in manifest.get("files", []) if m.get("file")}
        old = set()
        try:
            old = set(json.loads(_state_path(version_id).read_text("utf-8")).get("files", []))
        except Exception:
            old = set()
        added = updated = 0
        for name, rec in wanted.items():
            safe = Path(name).name
            dest = moddir / safe
            data = z.read("mods/" + name) if ("mods/" + name) in z.namelist() else None
            if data is None:
                continue
            sha = hashlib.sha1(data).hexdigest()
            if dest.exists() and _sha1(dest) == sha:
                continue
            if dest.exists():
                updated += 1
            else:
                added += 1
            dest.write_bytes(data)
        removed = 0
        for name in old - set(wanted):
            p = moddir / Path(name).name
            if p.exists():
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        # 配置只覆盖清单里带上的文件，不删除本地配置
        for info in z.infolist():
            if info.is_dir():
                continue
            rel = info.filename
            if rel.startswith("config/") or rel in ("options.txt", "servers.dat"):
                out = (config.versions_dir() / version_id / rel).resolve()
                base = (config.versions_dir() / version_id).resolve()
                if out != base and base not in out.parents:
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    _state_path(version_id).write_text(json.dumps({"files": sorted(wanted), "at": time.time()},
                                                 ensure_ascii=False, indent=2), "utf-8")
    return {"ok": True, "added": added, "updated": updated, "removed": removed,
            "total": len(wanted), "name": manifest.get("name", "")}
