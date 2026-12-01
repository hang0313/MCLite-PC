"""Modrinth 整合包（.mrpack）搜索与一键安装。

.mrpack 本质是个 zip：
    modrinth.index.json   清单：依赖（MC 版本 / 加载器）+ files[]（要下的文件和落盘路径）
    overrides/            要覆盖进实例目录的文件
    client-overrides/     同上，仅客户端

安装流程：下 mrpack → 读 index → 并发下所有 files → 解压 overrides → 写元数据。
每个整合包装在自己的实例目录 modpacks/<slug> 下，互不干扰。
"""
from __future__ import annotations

import json
import shutil
import time
import urllib.parse
import zipfile
from pathlib import Path

from . import config, net

API = "https://api.modrinth.com/v2"
UA_HDR = {"User-Agent": "MCLite/2.0 (Windows)"}


# ---------------- 目录 ----------------

def modpacks_dir() -> Path:
    return config.game_dir() / "modpacks"


def pack_dir(slug: str) -> Path:
    safe = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in (slug or "pack"))
    return modpacks_dir() / safe


# ---------------- 查询 ----------------

def search(query: str, limit: int = 20) -> dict:
    facets = json.dumps([["project_type:modpack"]])
    url = (f"{API}/search?query={urllib.parse.quote(query)}"
           f"&limit={limit}&index=relevance&facets={urllib.parse.quote(facets)}")
    data = net.get_json(url, headers=UA_HDR)
    hits = []
    for h in data.get("hits", []):
        hits.append({
            "slug": h.get("slug", ""),
            "title": h.get("title") or h.get("slug", ""),
            "description": h.get("description") or "",
            "icon_url": h.get("icon_url") or "",
            "downloads": h.get("downloads", 0),
            "author": h.get("author", ""),
            "follows": h.get("follows", 0),
        })
    return {"total": data.get("total_hits", len(hits)), "hits": hits}


def versions(slug: str) -> list[dict]:
    data = net.get_json(f"{API}/project/{urllib.parse.quote(slug)}/version",
                        headers=UA_HDR)
    out = []
    for v in data if isinstance(data, list) else []:
        out.append({
            "id": v.get("id", ""),
            "name": v.get("name") or v.get("version_number", ""),
            "version_number": v.get("version_number", ""),
            "game_versions": v.get("game_versions", []),
            "loaders": v.get("loaders", []),
            "date": (v.get("date_published") or "")[:10],
            "downloads": v.get("downloads", 0),
        })
    return out


def installed() -> list[dict]:
    root = modpacks_dir()
    if not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir():
            continue
        meta = d / "mclite-pack.json"
        if not meta.exists():
            continue
        try:
            info = json.loads(meta.read_text("utf-8"))
        except Exception:
            continue
        info["dir"] = str(d)
        info["size"] = _dir_size(d)
        out.append(info)
    return out


def remove(slug: str) -> None:
    d = pack_dir(slug)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def _dir_size(p: Path) -> int:
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


# ---------------- 安装 ----------------

def install(version_id: str, slug: str, emit, title: str = "") -> dict:
    def log(msg: str, level: str = "info"):
        emit({"kind": "log", "level": level, "message": msg})

    def progress(stage: str, done: int, total: int, unit: str = "item"):
        emit({"kind": "progress", "stage": stage, "unit": unit, "done": done,
              "total": total, "percent": (done / total * 100) if total else 0})

    log(f"读取整合包版本 {version_id}")
    v = net.get_json(f"{API}/version/{version_id}", headers=UA_HDR)

    pack_file = None
    for f in v.get("files", []):
        name = f.get("filename", "")
        if name.endswith(".mrpack"):
            pack_file = f
            break
        if pack_file is None and f.get("primary"):
            pack_file = f
    if not pack_file:
        raise RuntimeError("这个版本没有 .mrpack 文件")

    # 优先用项目标题（搜索结果的 name），别再拿版本号当包名
    name = (title or "").strip() or v.get("name") or slug
    d = pack_dir(slug)
    d.mkdir(parents=True, exist_ok=True)

    # 1) 下整合包本体
    pack_path = d / ".pack.mrpack"
    progress("整合包本体", 0, 1)
    net.download(pack_file["url"], pack_path, (pack_file.get("hashes") or {}).get("sha1"),
                 timeout=180, alts=None, size=int(pack_file.get("size") or 0))
    progress("整合包本体", 1, 1)
    log(f"整合包本体已下载 {pack_path.stat().st_size / 1024:.0f} KB")

    # 2) 读 index
    with zipfile.ZipFile(pack_path) as z:
        if "modrinth.index.json" not in z.namelist():
            raise RuntimeError("不是有效的 mrpack：缺 modrinth.index.json")
        idx = json.loads(z.read("modrinth.index.json").decode("utf-8"))

    deps = idx.get("dependencies") or {}
    log(f"目标：MC {deps.get('minecraft', '?')} / "
        f"{_loader_name(deps) or 'vanilla'} {_loader_ver(deps)}".rstrip())

    # 3) 组装文件任务
    tasks = []
    skipped = 0
    for f in idx.get("files", []):
        env = f.get("env") or {}
        if env.get("client") == "unsupported":
            skipped += 1
            continue
        rel = f.get("path", "")
        urls = f.get("downloads") or []
        if not rel or not urls:
            continue
        dest = (d / rel).resolve()
        if not _inside(d, dest):
            skipped += 1
            log(f"跳过越界路径 {rel}", "warn")
            continue
        size = int(f.get("fileSize") or 0)
        sha1 = (f.get("hashes") or {}).get("sha1")
        if dest.exists() and sha1 and net.sha1_of(dest) == sha1:
            continue
        tasks.append({"url": urls[0], "path": str(dest), "sha1": sha1,
                      "size": size, "alts": urls[1:], "tag": "pack"})

    total_bytes = sum(t["size"] for t in tasks)
    log(f"需要下载 {len(tasks)} 个文件（跳过 {skipped} 个仅服务端/越界条目），"
        f"共 {total_bytes / 1048576:.1f} MB")

    if tasks:
        def on_bytes(done, total, speed):
            progress("整合包文件", done, total, "bytes")

        def on_file(done, total):
            emit({"kind": "log", "message": f"文件 {done}/{total}"})

        ok, errs = net.download_batch(tasks, workers=32, on_progress=on_file,
                                      on_bytes=on_bytes)
        if errs:
            for e in errs[:5]:
                log(e, "error")
            raise RuntimeError(f"{len(errs)} 个文件下载失败，重试会跳过已下好的")

    # 4) 解压 overrides（先 overrides 再 client-overrides，后者覆盖前者）
    with zipfile.ZipFile(pack_path) as z:
        for prefix in ("overrides/", "client-overrides/"):
            count = 0
            for info in z.infolist():
                if info.is_dir() or not info.filename.startswith(prefix):
                    continue
                rel = info.filename[len(prefix):]
                if not rel:
                    continue
                out = (d / rel).resolve()
                if not _inside(d, out):
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                count += 1
            if count:
                log(f"{prefix.rstrip('/')} 已覆盖 {count} 个文件")

    # 5) 元数据
    meta = {
        "slug": slug,
        "name": name,
        "versionId": version_id,
        "versionName": v.get("version_number", ""),
        "mc": deps.get("minecraft", ""),
        "loader": _loader_name(deps),
        "loaderVersion": _loader_ver(deps),
        "installedAt": time.time(),
    }
    (d / "mclite-pack.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    try:
        pack_path.unlink()
    except OSError:
        pass
    log(f"安装完成：{name}")
    progress("完成", 1, 1)

    meta["dir"] = str(d)
    meta["size"] = _dir_size(d)
    return meta


def _loader_name(deps: dict) -> str:
    for key, name in (("fabric-loader", "fabric"), ("quilt-loader", "quilt"),
                      ("forge", "forge"), ("neoforge", "neoforge")):
        if deps.get(key):
            return name
    return ""


def _loader_ver(deps: dict) -> str:
    for key in ("fabric-loader", "quilt-loader", "forge", "neoforge"):
        if deps.get(key):
            return str(deps[key])
    return ""


def _inside(base: Path, target: Path) -> bool:
    """挡住 ../ 与绝对路径逃逸。"""
    try:
        b = base.resolve()
        return target == b or b in target.parents
    except Exception:  # noqa: BLE001
        return False
