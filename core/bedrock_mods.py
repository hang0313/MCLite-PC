"""基岩版模组搜索与下载（数据源：MCModsHub，聚合 CurseForge/Modrinth）。

该站提供 JSON-LD 结构化元数据与自托管 R2 直链，无需 API Key：
- 搜索：GET /search?q=xxx  -> JSON-LD ItemList（url + name）
- 详情：GET /mod/<id>      -> JSON-LD SoftwareApplication + .mcaddon/.mcpack 直链

设计要点：
- 慢网络友好：短超时 + 重试 + 15 分钟缓存 + 过期缓存兜底。
- 离线兜底：内置一批真实基岩附加包的种子条目，网络不可用时仍可浏览/搜索。
- 抓取只读取公开页面信息并下载公开文件，不涉及登录或付费内容。
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import net

BASE = "https://mcmodshub.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
}
FILE_RE = re.compile(r"https://[^\"'<>\s]+?\.(?:mcaddon|mcpack|zip)(?:\?[^\"'<>\s]*)?", re.I)

# Java 加载器关键词：搜索卡片的 .badges 里若出现这些，说明是 Java 版，基岩版要排除
JAVA_LOADERS = {"fabric", "forge", "neoforge", "quilt", "bukkit", "spigot",
                "paper", "purpur", "bungeecord", "velocity", "modloader"}

# 搜索结果卡片：<a class="card" href="/mod/ID"> ... <div class="badges"> ... </div> <h3>名</h3> <p class="sum">简介</p> <span class="dl">下载量</span>
CARD_RE = re.compile(
    r'<a class="card" href="/mod/(\d+)">(.*?)</a>', re.S)
CARD_VER_RE = re.compile(r'class="b ver"[^>]*>([^<]+)<')
CARD_BADGES_RE = re.compile(r'<div class="badges">(.*?)</div>', re.S)
CARD_NAME_RE = re.compile(r'<h3>([^<]+)</h3>')
CARD_SUM_RE = re.compile(r'<p class="sum">(.*?)</p>', re.S)
CARD_DL_RE = re.compile(r'<span class="dl">([^<]+)</span>')
CARD_THUMB_RE = re.compile(r'<img class="thumb" src="([^"]+)"')

# ---------------------------------------------------------------- 离线种子
# 真实的基岩版附加包（来自 MCModsHub 官方目录），网络不可用时用于浏览与搜索兜底。
# 只存 id/name/关键词，图标与直链在联网后从详情页获取。
SEED_MODS: list[dict] = [
    {"id": "64278", "name": "Expansive Biomes", "kw": "biome world terrain 群系 地形"},
    {"id": "64151", "name": "Durability Armor Viewer", "kw": "armor durability tool 护甲 耐久"},
    {"id": "64256", "name": "More Ores [Achievement Friendly]", "kw": "ore mining 矿石 挖矿"},
    {"id": "64147", "name": "Project Walker - Zombie Apocalypse", "kw": "zombie mob apocalypse 僵尸 怪物"},
    {"id": "64156", "name": "Fast Craft & Fast Loot", "kw": "craft loot utility 合成 战利品"},
    {"id": "72109", "name": "Lucky Skyblock V5", "kw": "skyblock map 空岛 地图"},
    {"id": "72093", "name": "OP Tool Smith + Mod", "kw": "tool op 工具 武器"},
    {"id": "72051", "name": "Lucky Flat World V3", "kw": "flat world map 平坦世界 地图"},
    {"id": "72198", "name": "Part II - OP Tool Smith + Mod", "kw": "tool op 工具 武器"},
    {"id": "72017", "name": "One Block + [v1.0]", "kw": "oneblock map 单方块 空岛"},
    {"id": "72022", "name": "Lucky One Block", "kw": "oneblock map 单方块 空岛"},
    {"id": "72021", "name": "Tryzz's Skyblock Adventure", "kw": "skyblock adventure map 空岛 冒险"},
    {"id": "64173", "name": "GUNS 3D Mod and Addon Pack (Simple Arsenal)", "kw": "gun weapon pvp 枪 武器"},
    {"id": "64167", "name": "Mr. Nido's Guns Add-on", "kw": "gun weapon pvp 枪 武器"},
    {"id": "65031", "name": "Simple Guns by Four", "kw": "gun weapon pvp 枪 武器"},
    {"id": "64206", "name": "Arsenal | 3D Guns", "kw": "gun weapon pvp 枪 武器"},
    {"id": "64154", "name": "Twixxel's Stalkers - Bedrock Edition", "kw": "horror mob 恐怖 怪物"},
    {"id": "64149", "name": "Evil Hunter - Bedrock Edition", "kw": "horror mob 恐怖 怪物"},
    {"id": "64246", "name": "The Broken Script (Bedrock)", "kw": "horror mob 恐怖 怪物"},
    {"id": "64170", "name": "True Survival - Zombie Apocalypse", "kw": "survival zombie 生存 僵尸"},
]


def _seed_hits(query: str) -> list[dict]:
    q = (query or "").strip().lower()
    items = SEED_MODS
    if q:
        items = [m for m in SEED_MODS
                 if q in m["name"].lower() or q in m["kw"].lower()]
        if not items:
            items = SEED_MODS[:12]  # 无匹配则给热门
    return [{
        "id": m["id"],
        "name": m["name"],
        "url": f"{BASE}/mod/{m['id']}",
        "icon": f"https://files.mcmodshub.com/thumb/curseforge/{m['id']}.webp",
        "mc_version": "",
        "downloads": "",
        "seed": True,
    } for m in items]


# ---------------------------------------------------------------- 网络层
_cache: dict[str, tuple[float, str]] = {}
CACHE_TTL = 900  # 15 分钟


def _fetch(url: str, retries: int = 2, timeout: int = 20) -> str:
    """短超时 + 重试 + 缓存，过期缓存兜底。慢网络下不会无限阻塞。"""
    cached = _cache.get(url)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    last: Exception | None = None
    for i in range(retries):
        try:
            req = net._req(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                text = r.read().decode("utf-8", "replace")
            if len(text) > 200:  # 避免缓存错误页
                _cache[url] = (time.time(), text)
            return text
        except Exception as e:  # noqa: BLE001
            last = e
            if i < retries - 1:
                time.sleep(0.5)
    if cached:  # 网络失败时用过期缓存
        return cached[1]
    raise RuntimeError(f"数据源暂时不可用：{last}")


def _ld_blocks(html: str) -> list[dict]:
    out: list[dict] = []
    for m in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S
    ):
        try:
            d = json.loads(m.group(1).strip())
        except Exception:
            continue
        out += d if isinstance(d, list) else [d]
    return out


def _parse_cards(html: str) -> list[dict]:
    """从搜索/目录页解析模组卡片，并过滤掉 Java 版（带加载器徽章的）。"""
    hits: list[dict] = []
    seen: set[str] = set()
    for m in CARD_RE.finditer(html):
        mid, body = m.group(1), m.group(2)
        if mid in seen:
            continue
        # 判断加载器徽章：badges 区域里除版本号外若含 Java 加载器词，跳过
        badges_m = CARD_BADGES_RE.search(body)
        badge_text = badges_m.group(1).lower() if badges_m else ""
        is_java = any(loader in badge_text for loader in JAVA_LOADERS)
        if is_java:
            continue
        name_m = CARD_NAME_RE.search(body)
        ver_m = CARD_VER_RE.search(body)
        sum_m = CARD_SUM_RE.search(body)
        dl_m = CARD_DL_RE.search(body)
        thumb_m = CARD_THUMB_RE.search(body)
        seen.add(mid)
        hits.append({
            "id": mid,
            "name": (name_m.group(1).strip() if name_m else mid),
            "url": f"{BASE}/mod/{mid}",
            "icon": (thumb_m.group(1) if thumb_m
                     else f"https://files.mcmodshub.com/thumb/curseforge/{mid}.webp"),
            "mc_version": (ver_m.group(1).strip() if ver_m else ""),
            "description": (re.sub(r"\s+", " ", sum_m.group(1)).strip() if sum_m else ""),
            "downloads": (dl_m.group(1).strip() if dl_m else ""),
            "seed": False,
        })
    return hits


def search(query: str, page: int = 1, limit: int = 24) -> dict:
    """搜索基岩版模组。网络失败时回退到离线种子。返回 {total, hits, offline, query}。"""
    q = (query or "").strip()
    try:
        urls = []
        if q:
            urls.append(f"{BASE}/search?" + urllib.parse.urlencode({"q": q}))
            urls.append(f"{BASE}/bedrock?" + urllib.parse.urlencode({"q": q}))
        else:
            urls.append(f"{BASE}/bedrock")
        hits: list[dict] = []
        for url in urls:
            try:
                html = _fetch(url)
            except Exception:
                continue
            hits = _parse_cards(html)
            if hits:
                break
        if hits:
            start = (page - 1) * limit
            return {"total": len(hits), "hits": hits[start:start + limit],
                    "offline": False, "query": q or "热门基岩附加包"}
    except Exception:
        pass
    # 离线兜底
    seeds = _seed_hits(q)
    return {"total": len(seeds), "hits": seeds[:limit], "offline": True,
            "query": q or "热门基岩附加包"}


def detail(mod_id: str) -> dict:
    """获取模组详情与下载直链。"""
    mod_id = str(mod_id).strip()
    if not mod_id.isdigit():
        raise ValueError("无效的模组 ID")
    html = _fetch(f"{BASE}/mod/{mod_id}")
    info: dict = {"id": mod_id, "url": f"{BASE}/mod/{mod_id}", "name": "",
                  "description": "", "icon": None, "file": None, "filename": "",
                  "size": "", "mc_version": "", "updated": "", "edition": ""}
    for b in _ld_blocks(html):
        if not isinstance(b, dict) or b.get("@type") != "SoftwareApplication":
            continue
        info["name"] = str(b.get("name", "")) or info["name"]
        desc = str(b.get("description", ""))
        info["description"] = desc[:600]
        imgs = b.get("image") or []
        if isinstance(imgs, list) and imgs:
            info["icon"] = imgs[0]
        elif isinstance(imgs, str):
            info["icon"] = imgs
        info["size"] = str(b.get("fileSize", ""))
        info["mc_version"] = str(b.get("softwareRequirements", ""))
        info["updated"] = str(b.get("dateModified", ""))
    # 版本/版本类型兜底：正文里的 "Edition: Minecraft Bedrock"
    if re.search(r"Edition:\s*Minecraft\s*Bedrock", html, re.I):
        info["edition"] = "Bedrock"
    # 直链：优先 .mcaddon/.mcpack，zip 最后
    urls = [u.replace("&amp;", "&") for u in FILE_RE.findall(html)]
    # 排除缩略图 CDN 与明显非下载资源
    urls = [u for u in urls if "files.mcmodshub.com" not in u]
    priority = sorted(urls, key=lambda u: 0 if u.lower().endswith((".mcaddon", ".mcpack")) else 1)
    if priority:
        info["file"] = priority[0]
        info["filename"] = urllib.parse.unquote(priority[0].split("?")[0].rstrip("/").split("/")[-1])
    if not info["file"]:
        raise RuntimeError("该模组详情页没有找到直链（可能仅支持应用内下载），请改用「应用内商店」方式")
    return info


def download(mod_id: str, dest_dir: Path | None = None) -> dict:
    """下载模组到基岩附加包目录。"""
    from . import bedrock  # 局部导入避免循环

    d = detail(mod_id)
    dest_dir = Path(dest_dir) if dest_dir else bedrock.addon_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = _safe_name(d.get("filename") or f"{d['id']}.mcpack")
    dest = dest_dir / name
    stem, suffix = dest.stem, dest.suffix
    i = 1
    while dest.exists():
        dest = dest_dir / f"{stem}({i}){suffix}"
        i += 1
    net.download(d["file"], dest, timeout=300)
    info = bedrock.parse_addon(dest)
    return {
        "id": d["id"], "name": d["name"] or info["name"], "file": info,
        "path": str(dest), "mc_version": d["mc_version"], "size": d["size"],
    }


def _safe_name(name: str) -> str:
    name = re.sub(r"[<>:|\?*\"\\/]", "_", str(name)).strip()
    return name[:120] or "addon.mcpack"
