"""MCLite 环境配方：把当前版本 + 加载器 + 模组列表导出，朋友可一键复刻。

只包含可公开的信息，不包含账号、令牌、路径。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import config, mods

FORMAT = "mclite-env"
VERSION = 1


def _version_json(version_id: str) -> dict:
    p = config.versions_dir() / version_id / f"{version_id}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def detect_loader(version_id: str, data: dict | None = None) -> tuple[str, str]:
    data = data or _version_json(version_id)
    vid = version_id.lower()
    libs = " ".join(str(x.get("name", "")) for x in (data.get("libraries") or []))
    low = (vid + " " + libs).lower()
    if "fabric-loader" in low or "net.fabricmc:fabric-loader" in low:
        m = re.search(r"fabric-loader[- ]?([\w.]+)", vid)
        return "fabric", m.group(1) if m else ""
    if "neoforge" in low:
        m = re.search(r"neoforge[- ]?([\w.]+)", vid)
        return "neoforge", m.group(1) if m else ""
    if "forge" in low:
        m = re.search(r"forge[- ]?([\w.]+)", vid)
        return "forge", m.group(1) if m else ""
    if "optifine" in low:
        return "optifine", ""
    return "vanilla", ""


def base_version(version_id: str, data: dict | None = None) -> str:
    data = data or _version_json(version_id)
    inherit = str(data.get("inheritsFrom") or "").strip()
    if inherit:
        return inherit
    for pat in (r"^fabric-loader-[\w.]+-(.+)$", r"^neoforge-[\w.]+-(.+)$",
                r"^forge-[\w.]+-(.+)$"):
        m = re.match(pat, version_id)
        if m:
            return m.group(1)
    return version_id


def export_env(version_id: str = "") -> dict:
    vid = version_id or str(config.load().get("last_version") or "").strip()
    if not vid:
        raise ValueError("还没有选择版本")
    vdir = config.versions_dir() / vid
    if not (vdir / f"{vid}.json").is_file():
        raise ValueError(f"版本 {vid} 未安装")
    data = _version_json(vid)
    loader, loader_version = detect_loader(vid, data)
    items = mods.scan(vid)
    recipe_mods = []
    for m in items:
        recipe_mods.append({
            "name": m.get("name") or m.get("file", ""),
            "file": m.get("file", ""),
            "id": m.get("id") or "",
            "version": m.get("version") or "",
            "enabled": bool(m.get("enabled")),
        })
    recipe = {
        "format": FORMAT,
        "formatVersion": VERSION,
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "name": f"{base_version(vid, data)} · {loader}",
        "versionId": vid,
        "gameVersion": base_version(vid, data),
        "loader": loader,
        "loaderVersion": loader_version,
        "memory": int(config.load().get("memory") or 4096),
        "mods": recipe_mods,
        "note": "导入方需要先安装对应的 Minecraft 版本；自动下载只支持带 Modrinth project id 的模组。",
    }
    return {"ok": True, "recipe": recipe,
            "text": json.dumps(recipe, ensure_ascii=False, indent=2)}


def import_env(recipe: dict, target_version: str = "") -> dict:
    if not isinstance(recipe, dict) or recipe.get("format") != FORMAT:
        raise ValueError("不是 MCLite 环境配方")
    game = str(recipe.get("gameVersion") or "").strip()
    target = target_version or game
    if not target:
        raise ValueError("配方里没有游戏版本")
    if not (config.versions_dir() / target / f"{target}.json").is_file():
        raise ValueError(f"请先安装 Minecraft {target}，再导入这个配方")
    loader = str(recipe.get("loader") or "vanilla").lower()
    installed, skipped = [], []
    for m in recipe.get("mods") or []:
        project = str(m.get("id") or "").strip()
        if not project:
            skipped.append({"name": m.get("name") or m.get("file", ""), "reason": "没有 Modrinth ID"})
            continue
        try:
            r = mods.install_from_modrinth(target, project, loader)
            installed.append({"name": m.get("name") or r.get("name"), "file": r.get("file")})
        except Exception as e:  # noqa: BLE001
            skipped.append({"name": m.get("name") or project, "reason": str(e)})
    return {
        "ok": True,
        "target": target,
        "loader": loader,
        "installed": installed,
        "skipped": skipped,
        "message": f"已安装 {len(installed)} 个模组，跳过 {len(skipped)} 个",
    }
