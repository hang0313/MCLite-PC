"""基岩版（Windows / Bedrock Edition）支持：安装检测与附加包管理。

说明：
- 基岩版游戏本体由 Microsoft Store 分发（MSIX 包），没有公开的直接下载安装接口，
  因此启动器只做「检测 + 一键打开商店安装」，不伪装成能直接下载游戏本体。
- 基岩版模组（.mcaddon / .mcpack / .zip）可以管理、下载并交给游戏导入，这部分是真功能。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import webbrowser
import zipfile
from pathlib import Path

from . import config, net

# Minecraft for Windows（基岩版）正确的商店产品 ID
STORE_ID = "9NBLGGH2JHXJ"
STORE_URL = f"ms-windows-store://pdp/?productid={STORE_ID}"
STORE_WEB = f"https://apps.microsoft.com/detail/{STORE_ID}"

# 常用的基岩版附加包来源（仅给出入口，由用户自行获取直链）
SOURCES = [
    {"name": "CurseForge · Bedrock", "url": "https://www.curseforge.com/minecraft-bedrock/addons",
     "note": "最大的附加包库，部分文件需登录下载"},
    {"name": "MCPEDL", "url": "https://mcpedl.com/",
     "note": "老牌基岩版资源站，直接提供 .mcaddon 下载"},
    {"name": "Minecraft 官方市场", "url": "https://www.minecraft.net/en-us/marketplace",
     "note": "官方付费内容（需正版账号）"},
]


def addon_dir() -> Path:
    d = config.DATA / "bedrock_addons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def detect() -> dict:
    """检测本机是否已安装基岩版。"""
    paths: list[str] = []
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        pkgs = Path(local) / "Packages"
        if pkgs.exists():
            try:
                for p in pkgs.iterdir():
                    if p.name.lower().startswith(("microsoft.minecraftuwp", "microsoft.minecraft")):
                        paths.append(str(p))
            except OSError:
                pass
    for p in (
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "WindowsApps",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps",
    ):
        if p.exists():
            try:
                for child in p.iterdir():
                    if "minecraftuwp" in child.name.lower():
                        paths.append(str(child))
            except OSError:
                pass
    return {
        "installed": bool(paths),
        "paths": paths[:5],
        "store_url": STORE_URL,
        "store_web": STORE_WEB,
        "addon_dir": str(addon_dir()),
        "sources": SOURCES,
    }


def parse_addon(path: Path) -> dict:
    info = {
        "file": path.name,
        "size": path.stat().st_size if path.exists() else 0,
        "name": path.stem,
        "version": "",
        "uuid": "",
        "packs": [],
        "error": None,
    }
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            for n in names:
                if not n.lower().endswith("manifest.json"):
                    continue
                try:
                    d = json.loads(z.read(n).decode("utf-8", "replace"))
                except Exception:
                    continue
                h = d.get("header") or {}
                mods = d.get("modules") or []
                types = [m.get("type", "") for m in mods]
                if not info["name"] or info["name"] == path.stem:
                    info["name"] = h.get("name") or info["name"]
                if not info["version"]:
                    info["version"] = ".".join(str(x) for x in (h.get("version") or []))
                if not info["uuid"]:
                    info["uuid"] = h.get("uuid", "")
                info["packs"].append({
                    "path": n,
                    "name": h.get("name", ""),
                    "type": "行为包" if "data" in types else (
                        "资源包" if "resources" in types else "附加包"),
                    "version": ".".join(str(x) for x in (h.get("version") or [])),
                })
            info["icon"] = next((n for n in names if n.lower().endswith("pack_icon.png")), None)
            info["icon_zip"] = str(path)
            if not info["packs"]:
                info["error"] = "包内没有找到 manifest.json"
    except Exception as e:  # noqa: BLE001
        info["error"] = f"无法解析：{e}"
    return info


def list_addons() -> list[dict]:
    d = addon_dir()
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file() and f.suffix.lower() in (".mcaddon", ".mcpack", ".zip"):
            out.append(parse_addon(f))
    return out


def _safe_filename(name: str) -> str:
    name = re.sub(r"[<>:|?*\"\\/]", "_", name).strip()
    return name[:120] or "addon.mcaddon"


def download(url: str, suggested: str = "") -> dict:
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("只支持 http:// 或 https:// 下载链接")
    name = _safe_filename(suggested or url.split("?")[0].rstrip("/").split("/")[-1])
    if not re.search(r"\.(mcaddon|mcpack|zip)$", name, re.I):
        name += ".mcaddon"
    dest = addon_dir() / name
    stem = dest.stem
    i = 1
    while dest.exists():
        dest = addon_dir() / f"{stem}({i}){dest.suffix}"
        i += 1
    net.download(url, dest, timeout=300)
    info = parse_addon(dest)
    return {"file": info, "path": str(dest)}


def save_bytes(filename: str, data: bytes) -> dict:
    """保存转换器产出的 mcaddon 到基岩版目录。"""
    dest = addon_dir() / _safe_filename(filename)
    stem, suffix = dest.stem, dest.suffix
    i = 1
    while dest.exists():
        dest = addon_dir() / f"{stem}({i}){suffix}"
        i += 1
    dest.write_bytes(data)
    return {"file": parse_addon(dest), "path": str(dest)}


def import_addon(filename: str) -> None:
    """交给系统用 Minecraft 打开，触发游戏内导入。"""
    p = addon_dir() / _safe_filename(filename)
    if not p.exists():
        raise FileNotFoundError(filename)
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(p)])


def delete_addon(filename: str) -> None:
    p = addon_dir() / _safe_filename(filename)
    if p.exists():
        p.unlink()


def import_from_downloads(source: str = "") -> list[dict]:
    """从系统下载目录/指定目录导入 .mcaddon/.mcpack/.zip 到启动器附加包目录。"""
    src = Path(source).expanduser() if source else Path.home() / "Downloads"
    if not src.is_dir():
        raise ValueError(f"目录不存在：{src}")
    imported = []
    for f in sorted(src.iterdir()):
        if not f.is_file() or f.suffix.lower() not in (".mcaddon", ".mcpack", ".zip"):
            continue
        dest = addon_dir() / f.name
        if dest.exists():
            continue
        # 跳过正在下载中的临时文件
        if f.stat().st_size < 100:
            continue
        shutil.copy2(f, dest)
        imported.append(parse_addon(dest))
    return imported


def open_downloads() -> str:
    d = Path.home() / "Downloads"
    d.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(d))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(d)])
    return str(d)


def open_dir() -> str:
    d = addon_dir()
    if os.name == "nt":
        os.startfile(str(d))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(d)])
    return str(d)


def open_store(web: bool = False) -> None:
    webbrowser.open(STORE_WEB if web else STORE_URL)
