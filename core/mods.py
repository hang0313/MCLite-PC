"""模组管理：本地扫描 / 启停 / Modrinth 搜索与下载。"""
from __future__ import annotations

import json
import re
import tomllib
import urllib.parse
import zipfile
from pathlib import Path

from . import config, net

MODRINTH = "https://api.modrinth.com/v2"


# ---------------- 本地模组解析 ----------------

def _read_json_in_zip(z: zipfile.ZipFile, name: str) -> dict | None:
    try:
        return json.loads(z.read(name).decode("utf-8", "replace"))
    except Exception:
        return None


def _parse_forge_toml(raw: str) -> dict:
    try:
        data = tomllib.loads(raw)
    except Exception:
        out = {}
        m = re.search(r'modId\s*=\s*"([^"]+)"', raw)
        if m:
            out["modId"] = m.group(1)
        m = re.search(r'version\s*=\s*"([^"]+)"', raw)
        if m:
            out["version"] = m.group(1)
        m = re.search(r'displayName\s*=\s*"([^"]+)"', raw)
        if m:
            out["displayName"] = m.group(1)
        m = re.search(r'description\s*=\s*"([^"]+)"', raw)
        if m:
            out["description"] = m.group(1)
        return out
    for key in ("mods", "mod"):
        arr = data.get(key)
        if isinstance(arr, list) and arr:
            return arr[0] if isinstance(arr[0], dict) else {}
    return {}


def read_jar_meta(path: Path) -> dict:
    meta = {
        "file": path.name,
        "size": path.stat().st_size if path.exists() else 0,
        "name": path.stem.replace(".jar", ""),
        "id": "",
        "version": "",
        "description": "",
        "loader": "unknown",
        "authors": [],
        "mc_version": "",
        "icon": None,
    }
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()

            if "fabric.mod.json" in names:
                d = _read_json_in_zip(z, "fabric.mod.json") or {}
                meta.update({
                    "loader": "fabric",
                    "id": d.get("id", ""),
                    "name": d.get("name") or d.get("id") or meta["name"],
                    "version": str(d.get("version", "")),
                    "description": (d.get("description") or "").strip(),
                })
                a = d.get("authors")
                if isinstance(a, list):
                    meta["authors"] = [x.get("name") if isinstance(x, dict) else str(x) for x in a][:4]
                dep = d.get("depends") or {}
                mv = dep.get("minecraft")
                if isinstance(mv, str):
                    meta["mc_version"] = mv
            elif "quilt.mod.json" in names:
                d = _read_json_in_zip(z, "quilt.mod.json") or {}
                ql = d.get("quilt_loader") or {}
                md = ql.get("metadata") or {}
                meta.update({
                    "loader": "quilt",
                    "id": ql.get("id", ""),
                    "name": md.get("name") or ql.get("id") or meta["name"],
                    "version": str(ql.get("version", "")),
                    "description": (md.get("description") or "").strip(),
                })
            elif "META-INF/neoforge.mods.toml" in names or "META-INF/mods.toml" in names:
                fname = ("META-INF/neoforge.mods.toml" if "META-INF/neoforge.mods.toml" in names
                         else "META-INF/mods.toml")
                d = _parse_forge_toml(z.read(fname).decode("utf-8", "replace"))
                meta.update({
                    "loader": "neoforge" if "neoforge" in fname else "forge",
                    "id": d.get("modId", ""),
                    "name": d.get("displayName") or d.get("modId") or meta["name"],
                    "version": str(d.get("version", "")),
                    "description": (d.get("description") or "").strip(),
                })
                au = d.get("authors")
                if isinstance(au, str):
                    meta["authors"] = [au]
            elif "mcmod.info" in names:
                d = _read_json_in_zip(z, "mcmod.info")
                if isinstance(d, list) and d:
                    d = d[0]
                d = d or {}
                meta.update({
                    "loader": "forge",
                    "id": d.get("modid", ""),
                    "name": d.get("name") or meta["name"],
                    "version": str(d.get("version", "")),
                    "description": d.get("description", ""),
                    "authors": d.get("authorList") or [],
                })
            elif "pack.mcmeta" in names:
                meta["loader"] = "resourcepack"

            # 图标
            for cand in ("icon.png", "pack.png", "assets/icon.png"):
                if cand in names:
                    meta["icon"] = cand
                    break
            meta["icon_zip"] = str(path)
            meta["entries"] = len(names)
            meta["has_classes"] = any(n.endswith(".class") for n in names)
            meta["has_assets"] = any(n.startswith("assets/") for n in names)
    except Exception as e:  # noqa: BLE001
        meta["error"] = str(e)
    return meta


def scan(version_id: str | None = None) -> list[dict]:
    d = config.mods_dir(version_id)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.iterdir()):
        if not f.is_file():
            continue
        low = f.name.lower()
        if low.endswith(".jar") or low.endswith(".jar.disabled"):
            m = read_jar_meta(f)
            m["enabled"] = low.endswith(".jar")
            out.append(m)
    return out


def toggle(version_id: str, filename: str) -> dict:
    d = config.mods_dir(version_id)
    p = d / filename
    if not p.exists():
        raise FileNotFoundError(filename)
    if p.name.lower().endswith(".disabled"):
        target = d / p.name[: -len(".disabled")]
    else:
        target = d / (p.name + ".disabled")
    p.rename(target)
    return {"file": target.name, "enabled": target.name.lower().endswith(".jar")}


def delete(version_id: str, filename: str) -> None:
    d = config.mods_dir(version_id)
    p = d / filename
    if p.exists():
        p.unlink()


def icon_bytes(path: str, entry: str) -> bytes | None:
    try:
        with zipfile.ZipFile(path) as z:
            return z.read(entry)
    except Exception:
        return None


# ---------------- Modrinth ----------------

LOADER_FACET = {
    "fabric": "fabric", "forge": "forge", "neoforge": "neoforge",
    "quilt": "quilt", "bukkit": "bukkit", "spigot": "spigot",
    "paper": "paper", "purpur": "purpur", "bungeecord": "bungeecord",
    "velocity": "velocity", "vanilla": None,
}

# 所有可选的 MC 版本（供模组下载页选择，不局限于已安装版本）
def all_mc_versions(limit: int = 0) -> list[str]:
    try:
        from . import mojang
        return [v["id"] for v in mojang.list_versions("all", limit)]
    except Exception:
        return []


def search(query: str, loader: str = "fabric", mc_version: str = "",
           limit: int = 20, offset: int = 0, sort: str = "relevance") -> dict:
    facets = [["project_type:mod"]]
    lf = LOADER_FACET.get(loader)
    if lf:
        facets.append([f"categories:{lf}"])
    if mc_version:
        facets.append([f"versions:{mc_version}"])
    params = {
        "query": query,
        "facets": json.dumps(facets, separators=(",", ":")),
        "limit": str(limit),
        "offset": str(offset),
        "index": sort,
    }
    url = f"{MODRINTH}/search?" + urllib.parse.urlencode(params)
    data = net.get_json(url, headers={"Accept": "application/json"}, timeout=20)
    hits = []
    for h in data.get("hits", []):
        hits.append({
            "id": h.get("project_id"),
            "slug": h.get("slug"),
            "title": h.get("title"),
            "description": h.get("description"),
            "icon": h.get("icon_url"),
            "downloads": h.get("downloads"),
            "follows": h.get("follows"),
            "author": h.get("author"),
            "versions": (h.get("versions") or [])[-6:],
            "categories": h.get("categories", [])[:5],
        })
    return {"total": data.get("total_hits", 0), "hits": hits}


def project_versions(project: str, loader: str = "fabric", mc_version: str = "") -> list[dict]:
    params = {}
    if mc_version:
        params["game_versions"] = json.dumps([mc_version])
    lf = LOADER_FACET.get(loader)
    if lf:
        params["loaders"] = json.dumps([lf])
    url = f"{MODRINTH}/project/{project}/version"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = net.get_json(url, headers={"Accept": "application/json"}, timeout=20)
    out = []
    if isinstance(data, list):
        for v in data:
            files = [f for f in v.get("files", []) if f.get("primary")] or v.get("files", [])
            if not files:
                continue
            f = files[0]
            out.append({
                "version_id": v.get("id"),
                "name": v.get("name"),
                "number": v.get("version_number"),
                "game_versions": v.get("game_versions", []),
                "loaders": v.get("loaders", []),
                "date": v.get("date_published"),
                "downloads": v.get("downloads", 0),
                "file": {
                    "url": f.get("url"),
                    "filename": f.get("filename"),
                    "size": f.get("size", 0),
                    "sha1": (f.get("hashes") or {}).get("sha1"),
                },
            })
    return out


def base_mc_version(version_id: str) -> str:
    """从 Fabric/Forge 版本 id 或 inheritsFrom 里取真正的 MC 版本。"""
    vid = (version_id or "").strip()
    if not vid:
        return ""
    try:
        p = config.versions_dir() / vid / f"{vid}.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        inherit = str(data.get("inheritsFrom") or "").strip()
        if inherit:
            return inherit
    except Exception:
        pass
    m = re.search(r"(1\.\d+(?:\.\d+)?)", vid)
    return m.group(1) if m else vid


def install_from_modrinth(version_id_mc: str, project: str, loader: str = "fabric") -> dict:
    version_id_mc = (version_id_mc or "").strip()
    if not version_id_mc:
        version_id_mc = str(config.load().get("last_version") or "").strip()
    if not version_id_mc:
        raise RuntimeError("先选择一个已安装的游戏版本")
    mc = base_mc_version(version_id_mc)
    # 严格按目标版本筛选，避免把 1.21.1 的模组塞进 26.2
    vers = project_versions(project, loader, mc)
    if not vers:
        # 有些模组不上报版本号，这时才退回到只按加载器筛选
        all_vers = project_versions(project, loader, "")
        vers = [v for v in all_vers if not v.get("game_versions")][:1]
    if not vers:
        raise RuntimeError(f"没有找到适配 Minecraft {mc} 的 {loader} 模组")
    v = vers[0]
    d = config.mods_dir(version_id_mc)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / v["file"]["filename"]
    net.download(v["file"]["url"], dest, v["file"].get("sha1"),
                 size=int(v["file"].get("size") or 0))
    # 如果同名文件以前被禁用，重新下载后自动启用
    disabled = d / (dest.name + ".disabled")
    if disabled.exists():
        try:
            disabled.unlink()
        except OSError:
            pass
    return {"file": dest.name, "name": v["name"], "size": v["file"]["size"],
            "mc_versions": v.get("game_versions", []), "loaders": v.get("loaders", []),
            "target": version_id_mc, "enabled": True}


# ---------------- 加载器安装 ----------------

FABRIC_META = "https://meta.fabricmc.net/v2"


def fabric_loaders(mc_version: str) -> list[dict]:
    try:
        data = net.get_json(f"{FABRIC_META}/versions/loader/{mc_version}", timeout=20)
        out = []
        for x in data[:20]:
            lo = x.get("loader", {})
            out.append({"version": lo.get("version"), "stable": lo.get("stable", False)})
        return out
    except Exception:
        return []


def install_fabric(mc_version: str, loader_version: str, emit) -> dict:
    """安装 Fabric 加载器：下载 profile json 并落地为 versions/<id>/<id>.json。"""
    vid = f"fabric-loader-{loader_version}-{mc_version}"
    emit({"kind": "log", "message": f"获取 Fabric {loader_version} / MC {mc_version} 配置"})
    profile = net.get_json(
        f"{FABRIC_META}/versions/loader/{mc_version}/{loader_version}/profile/json", timeout=25)
    profile["id"] = vid
    profile["inheritsFrom"] = mc_version
    vdir = config.versions_dir() / vid
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / f"{vid}.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2), "utf-8")

    # Fabric 依赖库
    libs = [l for l in profile.get("libraries", []) if l.get("name")]
    tasks = []
    for l in libs:
        url = l.get("url") or "https://maven.fabricmc.net/"
        name = l["name"]
        parts = name.split(":")
        if len(parts) < 3:
            continue
        group, artifact, ver = parts[0], parts[1], parts[2]
        rel = f"{group.replace('.', '/')}/{artifact}/{ver}/{artifact}-{ver}.jar"
        tasks.append({"url": url.rstrip("/") + "/" + rel,
                      "path": str(config.libraries_dir() / rel)})
    emit({"kind": "log", "message": f"下载 {len(tasks)} 个 Fabric 依赖"})
    if tasks:
        ok, errs = net.download_batch(tasks, workers=24,
                                      on_progress=lambda d, t: emit(
                                          {"kind": "progress", "stage": "fabric", "done": d,
                                           "total": t, "percent": d / t * 100 if t else 0}))
        emit({"kind": "log", "message": f"Fabric 依赖 {ok}/{len(tasks)}"})
        if errs:
            emit({"kind": "log", "level": "warn", "message": errs[0]})
    return {"version": vid}
