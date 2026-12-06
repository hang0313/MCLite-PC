"""模组管理：本地扫描 / 启停 / Modrinth 搜索与下载。"""
from __future__ import annotations

import json
import re
import time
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
                "dependencies": v.get("dependencies", []),
                "project_id": v.get("project_id", ""),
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


# ---------------- 安装索引 / 依赖 / 更新 ----------------

INDEX_FILE = ".mclite-mods.json"


def _index_path(version_id: str) -> Path:
    return config.mods_dir(version_id) / INDEX_FILE


def load_index(version_id: str) -> dict:
    try:
        return json.loads(_index_path(version_id).read_text(encoding="utf-8"))
    except Exception:
        return {"projects": {}}


def save_index(version_id: str, data: dict) -> None:
    d = config.mods_dir(version_id)
    d.mkdir(parents=True, exist_ok=True)
    try:
        _index_path(version_id).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def pick_version(project: str, loader: str, mc: str) -> dict:
    vers = project_versions(project, loader, mc)
    if not vers:
        all_vers = project_versions(project, loader, "")
        vers = [v for v in all_vers if not v.get("game_versions")][:1]
    if not vers:
        raise RuntimeError(f"没有找到适配 Minecraft {mc} 的 {loader} 模组")
    return vers[0]


def _download_one(version_id_mc: str, project: str, loader: str, mc: str,
                  index: dict, force: bool = False) -> dict:
    d = config.mods_dir(version_id_mc)
    proj = index.setdefault("projects", {})
    old = proj.get(project)
    if old and not force:
        f = d / old.get("file", "")
        if f.exists():
            return {"file": old.get("file"), "name": old.get("name", project),
                    "size": f.stat().st_size, "skipped": True, "dependencies": [],
                    "target": version_id_mc, "enabled": not (d / (f.name + ".disabled")).exists()}
    v = pick_version(project, loader, mc)
    dest = d / v["file"]["filename"]
    net.download(v["file"]["url"], dest, v["file"].get("sha1"),
                 size=int(v["file"].get("size") or 0))
    disabled = d / (dest.name + ".disabled")
    if disabled.exists():
        try:
            disabled.unlink()
        except OSError:
            pass
    if old and old.get("file") and old["file"] != dest.name:
        try:
            (d / old["file"]).unlink()
        except OSError:
            pass
        try:
            (d / (old["file"] + ".disabled")).unlink()
        except OSError:
            pass
    proj[project] = {
        "name": v["name"], "file": dest.name, "version_id": v.get("version_id", ""),
        "version_number": v.get("number", ""), "loader": loader, "mc": mc,
        "project": project, "installed_at": time.time(),
    }
    save_index(version_id_mc, index)
    return {"file": dest.name, "name": v["name"], "size": v["file"]["size"],
            "mc_versions": v.get("game_versions", []), "loaders": v.get("loaders", []),
            "target": version_id_mc, "enabled": True, "dependencies": [],
            "version_id": v.get("version_id", "")}


def install_from_modrinth(version_id_mc: str, project: str, loader: str = "fabric") -> dict:
    version_id_mc = (version_id_mc or "").strip()
    if not version_id_mc:
        version_id_mc = str(config.load().get("last_version") or "").strip()
    if not version_id_mc:
        raise RuntimeError("先选择一个已安装的游戏版本")
    mc = base_mc_version(version_id_mc)
    index = load_index(version_id_mc)
    seen: set[str] = set()
    installed: list[dict] = []
    failed: list[str] = []

    def one(proj: str, depth: int) -> dict | None:
        proj = (proj or "").strip()
        if not proj or proj in seen or depth > 5 or len(installed) >= 25:
            return None
        seen.add(proj)
        try:
            rec = _download_one(version_id_mc, proj, loader, mc, index, force=(depth == 0))
        except Exception as e:
            failed.append(f"{proj}: {e}")
            return None
        installed.append(rec)
        v = pick_version(proj, loader, mc) if depth == 0 else None
        deps = v.get("dependencies", []) if v else []
        # 依赖信息用刚下载的版本再查一次太贵，这里直接从索引里补
        if not deps:
            try:
                deps = pick_version(proj, loader, mc).get("dependencies", [])
            except Exception:
                deps = []
        for dep in deps:
            if str(dep.get("dependency_type") or "") != "required":
                continue
            one(str(dep.get("project_id") or ""), depth + 1)
        return rec

    primary = one(project, 0)
    if not primary:
        raise RuntimeError("安装失败：" + ("；".join(failed[:3]) or "未知错误"))
    primary["dependencies"] = [r for r in installed[1:] if r.get("file")]
    primary["installed_count"] = len(installed)
    primary["failed_dependencies"] = failed
    return primary


def check_updates(version_id: str) -> dict:
    index = load_index(version_id)
    d = config.mods_dir(version_id)
    updates = []
    for proj, rec in (index.get("projects") or {}).items():
        f = d / str(rec.get("file") or "")
        if not f.exists():
            continue
        try:
            latest = pick_version(proj, str(rec.get("loader") or "fabric"), str(rec.get("mc") or ""))
        except Exception:
            continue
        if latest.get("version_id") and latest.get("version_id") != rec.get("version_id"):
            updates.append({
                "project": proj, "name": rec.get("name") or latest.get("name"),
                "current": rec.get("version_number") or rec.get("version_id"),
                "latest": latest.get("number") or latest.get("name"),
                "current_file": rec.get("file"),
                "new_file": latest["file"]["filename"],
            })
    return {"updates": updates, "total": len(updates), "tracked": len(index.get("projects") or {})}


def update_all(version_id: str) -> dict:
    index = load_index(version_id)
    updated = 0
    errors = []
    d = config.mods_dir(version_id)
    for proj, rec in list((index.get("projects") or {}).items()):
        try:
            latest = pick_version(proj, str(rec.get("loader") or "fabric"), str(rec.get("mc") or ""))
            if not latest.get("version_id") or latest.get("version_id") == rec.get("version_id"):
                continue
            old_file = str(rec.get("file") or "")
            dest = d / latest["file"]["filename"]
            net.download(latest["file"]["url"], dest, latest["file"].get("sha1"),
                         size=int(latest["file"].get("size") or 0))
            if old_file and old_file != dest.name:
                try:
                    (d / old_file).unlink()
                except OSError:
                    pass
                try:
                    (d / (old_file + ".disabled")).unlink()
                except OSError:
                    pass
            rec.update({"name": latest.get("name"), "file": dest.name,
                        "version_id": latest.get("version_id", ""),
                        "version_number": latest.get("number", "")})
            index["projects"][proj] = rec
            updated += 1
        except Exception as e:
            errors.append(f"{rec.get('name') or proj}: {e}")
    save_index(version_id, index)
    return {"updated": updated, "errors": errors}


def health(version_id: str) -> dict:
    mods = scan(version_id)
    ids: dict[str, list[str]] = {}
    broken = []
    disabled = 0
    for m in mods:
        if not m.get("enabled"):
            disabled += 1
        if m.get("loader") == "unknown" or not m.get("id"):
            broken.append(m.get("file"))
            continue
        ids.setdefault(str(m.get("id")), []).append(m.get("file"))
    duplicates = [{"id": k, "files": v} for k, v in ids.items() if len(v) > 1]
    issues = []
    if duplicates:
        issues.append(f"{len(duplicates)} 个模组重复")
    if broken:
        issues.append(f"{len(broken)} 个 jar 无法识别")
    return {"ok": not issues, "issues": issues, "duplicates": duplicates,
            "broken": broken, "disabled": disabled, "total": len(mods)}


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
