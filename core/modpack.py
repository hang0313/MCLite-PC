"""Modrinth 整合包（.mrpack）搜索与一键安装。

.mrpack 本质是个 zip：
    modrinth.index.json   清单：依赖（MC 版本 / 加载器）+ files[]（要下的文件和落盘路径）
    overrides/            要覆盖进实例目录的文件
    client-overrides/     同上，仅客户端

安装流程：下 mrpack → 读 index → 并发下所有 files → 解压 overrides → 写元数据。
每个整合包装在自己的实例目录 modpacks/<slug> 下，互不干扰。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.parse
import uuid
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
    safe = safe.strip(".")
    if not safe:
        raise RuntimeError("非法的整合包 ID")
    return modpacks_dir() / safe


def custom_dir() -> Path:
    return config.game_dir() / "custom-packs"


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


# ---------------- 自定义整合包 ----------------

def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug_of(name: str) -> str:
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "-", (name or "").strip()).strip("-")
    return (s or "custom-pack")[:64]


def _unique_slug(name: str) -> str:
    base = _slug_of(name)
    slug = base
    n = 2
    while pack_dir(slug).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


def _dependencies(version_id: str) -> dict:
    from . import mods
    mc = mods.base_mc_version(version_id) or version_id
    out = {"minecraft": mc}
    m = re.match(r"^fabric-loader-([^-]+)-", version_id or "")
    if m:
        out["fabric-loader"] = m.group(1)
    m = re.match(r"^quilt-loader-([^-]+)-", version_id or "")
    if m:
        out["quilt-loader"] = m.group(1)
    return out


def _remote_version_file(version_id: str) -> dict | None:
    try:
        v = net.get_json(f"{API}/version/{urllib.parse.quote(version_id)}", headers=UA_HDR)
    except Exception:
        return None
    files = v.get("files") or []
    pick = next((f for f in files if f.get("primary")), files[0] if files else None)
    if not pick:
        return None
    return {
        "url": pick.get("url", ""),
        "filename": pick.get("filename", ""),
        "size": int(pick.get("size") or 0),
        "sha1": (pick.get("hashes") or {}).get("sha1", ""),
    }


def _read_tree(root: Path, prefix: str) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    if not root.is_dir():
        return out
    for f in root.rglob("*"):
        if f.is_file():
            out[prefix + f.relative_to(root).as_posix()] = f.read_bytes()
    return out


def build_custom(version_id: str, name: str, pack_version: str = "1.0.0",
                 author: str = "", description: str = "",
                 files: list[str] | None = None, include_config: bool = True,
                 include_options: bool = True, fmt: str = "zip",
                 include_resourcepacks: bool = True, include_shaderpacks: bool = True,
                 include_saves: bool = False, include_game: bool = True) -> dict:
    """从已安装版本里挑内容导出：zip 是自包含的 PCL 风格包，mrpack 是 Modrinth 清单。"""
    from . import mods

    version_id = (version_id or "").strip()
    if not version_id:
        raise RuntimeError("先选择一个已安装的游戏版本")
    if version_id in (".", "..") or "/" in version_id or "\\" in version_id:
        raise RuntimeError("非法的版本 ID")
    vdir = config.versions_dir() / version_id
    if not vdir.exists():
        raise RuntimeError("这个版本还没安装")
    moddir = config.mods_dir(version_id)
    selected = [str(x) for x in (files or [])]
    if not selected:
        raise RuntimeError("至少选一个模组")

    mods_bytes: dict[str, bytes] = {}
    for fname in selected:
        src = moddir / fname
        try:
            src.resolve().relative_to(moddir.resolve())
        except Exception:
            continue
        if not src.is_file():
            continue
        base_name = Path(fname).name
        if base_name.lower().endswith(".disabled"):
            base_name = base_name[:-9]
        mods_bytes[base_name] = src.read_bytes()

    extra: dict[str, bytes] = {}
    if include_config:
        extra.update(_read_tree(vdir / "config", "config/"))
    if include_resourcepacks:
        extra.update(_read_tree(vdir / "resourcepacks", "resourcepacks/"))
    if include_shaderpacks:
        extra.update(_read_tree(vdir / "shaderpacks", "shaderpacks/"))
    if include_saves:
        extra.update(_read_tree(vdir / "saves", "saves/"))
    if include_options:
        for name0 in ("options.txt", "servers.dat"):
            f = vdir / name0
            if f.is_file():
                extra[name0] = f.read_bytes()
    if include_game:
        vj = vdir / f"{version_id}.json"
        if vj.is_file():
            extra[f"versions/{version_id}/{version_id}.json"] = vj.read_bytes()

    outdir = custom_dir()
    outdir.mkdir(parents=True, exist_ok=True)
    slug = _slug_of(name) or "custom-pack"
    deps = _dependencies(version_id)
    pack_name = (name or "自定义整合包").strip()
    pack_ver = (pack_version or "1.0.0").strip()
    meta = {
        "format": "mclite-pack/1",
        "name": pack_name, "version": pack_ver, "author": (author or "").strip(),
        "description": (description or "").strip(), "baseVersion": version_id,
        "mc": deps.get("minecraft", ""), "loader": _loader_name(deps),
        "loaderVersion": _loader_ver(deps),
    }

    if (fmt or "zip").lower() == "mrpack":
        entries: list[dict] = []
        overrides: dict[str, bytes] = {}
        index = mods.load_index(version_id)
        tracked: dict[str, dict] = {}
        for rec in (index.get("projects") or {}).values():
            if rec.get("file"):
                tracked[str(rec["file"])] = rec
        for base_name, data in mods_bytes.items():
            rel = "mods/" + base_name
            rec = tracked.get(base_name)
            remote = None
            if rec and rec.get("version_id"):
                try:
                    remote = _remote_version_file(str(rec["version_id"]))
                except Exception:
                    remote = None
                if remote and remote.get("sha1") and remote["sha1"].lower() != hashlib.sha1(data).hexdigest():
                    remote = None
            if remote and remote.get("url"):
                entries.append({
                    "path": rel, "hashes": {"sha1": remote["sha1"]},
                    "env": {"client": "required", "server": "required"},
                    "downloads": [remote["url"]],
                    "fileSize": remote["size"] or len(data),
                })
            else:
                overrides[rel] = data
        for rel, data in extra.items():
            overrides[rel] = data
        path = outdir / f"{slug}.mrpack"
        tmp = path.with_suffix(".mrpack.tmp")
        idx = {
            "formatVersion": 1, "game": "minecraft", "versionId": pack_ver,
            "name": pack_name, "summary": meta["description"],
            "files": entries, "dependencies": deps,
        }
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("modrinth.index.json", json.dumps(idx, ensure_ascii=False, indent=2))
            for rel, data in overrides.items():
                z.writestr("overrides/" + rel, data)
        tmp.replace(path)
        try:
            (outdir / f"{slug}.txt").write_text(
                f"{pack_name}\n版本 {pack_ver}\n作者 {author or '-'}\n\n{meta['description']}\n",
                encoding="utf-8")
        except OSError:
            pass
        return {"path": str(path), "file": path.name, "slug": slug, "name": pack_name,
                "version": pack_ver, "format": "mrpack", "files": len(entries),
                "overrides": len(overrides), "size": path.stat().st_size,
                "dependencies": deps}

    # PCL 风格的自包含 zip：.minecraft 目录结构
    zip_files: dict[str, bytes] = {}
    for base_name, data in mods_bytes.items():
        zip_files[".minecraft/mods/" + base_name] = data
    for rel, data in extra.items():
        zip_files[".minecraft/" + rel] = data
    zip_files["MCLite/pack.json"] = json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8")
    readme = (
        f"{pack_name} {pack_ver}\n"
        f"作者：{author or '-'}\n"
        f"Minecraft：{deps.get('minecraft', '?')}"
        + (f" / {_loader_name(deps)} {_loader_ver(deps)}".rstrip() if _loader_name(deps) else "")
        + f"\n\n{meta['description']}\n\n"
        "由 MCLite 导出。压缩包内是 .minecraft 目录结构：\n"
        "  .minecraft/mods、config、resourcepacks、shaderpacks、options.txt 等\n"
        "首次导入请先安装对应的 Minecraft 版本和加载器。\n"
    )
    zip_files["README.txt"] = readme.encode("utf-8")
    path = outdir / f"{slug}.zip"
    tmp = path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, data in zip_files.items():
            z.writestr(rel, data)
    tmp.replace(path)
    return {"path": str(path), "file": path.name, "slug": slug, "name": pack_name,
            "version": pack_ver, "format": "zip", "files": len(zip_files),
            "overrides": 0, "size": path.stat().st_size, "dependencies": deps}


def import_pack(path: Path, name_hint: str = "") -> dict:
    """导入 .mrpack 或 PCL 风格 .zip（.minecraft 目录结构）。"""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except zipfile.BadZipFile:
        raise RuntimeError("文件不是 zip / mrpack")
    if "modrinth.index.json" in names:
        return import_mrpack(path, name_hint)

    has_mc = any(n.startswith(".minecraft/") for n in names)
    has_root_mods = any(n.startswith("mods/") for n in names)
    if not has_mc and not has_root_mods:
        raise RuntimeError("压缩包里没有 .minecraft 或 mods 目录")

    meta_in: dict = {}
    try:
        with zipfile.ZipFile(path) as z:
            if "MCLite/pack.json" in names:
                meta_in = json.loads(z.read("MCLite/pack.json").decode("utf-8"))
    except Exception:
        meta_in = {}

    name = str(meta_in.get("name") or "").strip() or name_hint or path.stem or "自定义整合包"
    slug = _unique_slug(name)
    d = pack_dir(slug)
    d.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            rel = info.filename
            if rel.startswith(".minecraft/"):
                rel = rel[len(".minecraft/"):]
            elif rel.startswith("MCLite/"):
                continue
            elif rel == "README.txt" or rel.startswith("PCL/"):
                continue
            elif not has_mc and rel.startswith("mods/"):
                pass
            elif has_mc:
                continue
            if not rel:
                continue
            out = (d / rel).resolve()
            if not _inside(d, out):
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)

    deps = {"minecraft": meta_in.get("mc", "")}
    if meta_in.get("loader") == "fabric" and meta_in.get("loaderVersion"):
        deps["fabric-loader"] = meta_in["loaderVersion"]
    if not meta_in.get("mc"):
        for f in (d / "versions").glob("*/*.json"):
            try:
                vj = json.loads(f.read_text("utf-8"))
                mc = vj.get("inheritsFrom") or vj.get("id") or ""
                if mc:
                    deps["minecraft"] = mc
                    break
            except Exception:
                pass
    meta = {
        "slug": slug,
        "name": name,
        "versionId": str(meta_in.get("version") or ""),
        "versionName": str(meta_in.get("version") or ""),
        "mc": deps.get("minecraft", ""),
        "loader": meta_in.get("loader") or _loader_name(deps),
        "loaderVersion": meta_in.get("loaderVersion") or _loader_ver(deps),
        "author": meta_in.get("author", ""),
        "description": meta_in.get("description", ""),
        "installedAt": time.time(),
        "custom": True,
    }
    (d / "mclite-pack.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    meta["dir"] = str(d)
    meta["size"] = _dir_size(d)
    return meta


def import_mrpack(path: Path, name_hint: str = "") -> dict:
    """导入本地 .mrpack，装成一个独立整合包目录。"""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            if "modrinth.index.json" not in z.namelist():
                raise RuntimeError("不是有效的 mrpack：缺 modrinth.index.json")
            idx = json.loads(z.read("modrinth.index.json").decode("utf-8"))
    except zipfile.BadZipFile:
        raise RuntimeError("文件不是 zip / mrpack")

    deps = idx.get("dependencies") or {}
    name = (idx.get("name") or name_hint or path.stem or "自定义整合包").strip()
    slug = _unique_slug(name)
    d = pack_dir(slug)
    d.mkdir(parents=True, exist_ok=True)

    tasks = []
    skipped = 0
    for f in idx.get("files", []):
        env = f.get("env") or {}
        if env.get("client") == "unsupported":
            skipped += 1
            continue
        rel = str(f.get("path") or "")
        urls = f.get("downloads") or []
        if not rel or not urls:
            continue
        dest = (d / rel).resolve()
        if not _inside(d, dest):
            skipped += 1
            continue
        sha1 = (f.get("hashes") or {}).get("sha1")
        if dest.exists() and sha1 and net.sha1_of(dest) == sha1:
            continue
        tasks.append({"url": urls[0], "path": str(dest), "sha1": sha1,
                      "size": int(f.get("fileSize") or 0), "alts": urls[1:],
                      "tag": "pack"})

    if tasks:
        ok, errs = net.download_batch(tasks, workers=16)
        if errs:
            raise RuntimeError(f"{len(errs)} 个文件下载失败")

    with zipfile.ZipFile(path) as z:
        for prefix in ("overrides/", "client-overrides/"):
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

    meta = {
        "slug": slug,
        "name": name,
        "versionId": idx.get("versionId", ""),
        "versionName": idx.get("versionId", ""),
        "mc": deps.get("minecraft", ""),
        "loader": _loader_name(deps),
        "loaderVersion": _loader_ver(deps),
        "installedAt": time.time(),
        "custom": True,
    }
    (d / "mclite-pack.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    meta["dir"] = str(d)
    meta["size"] = _dir_size(d)
    return meta
