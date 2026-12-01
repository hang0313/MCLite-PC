"""模组转换器：Java(jar) <-> 基岩版(mcaddon/mcpack)。

设计原则（重要）：
- 资源层（贴图/语言/音效）与声明层（物品/方块定义）可以**自动转换**，这两部分是真转换。
- 逻辑层（Java 字节码 / mixin  <->  基岩 JS 脚本）在语法与运行时上不可自动等价翻译，
  本模块会生成**移植工程骨架 + 逐项清单**，把工作量变成可执行的 TODO，而不是假装能一键转换。
"""
from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from pathlib import Path

from . import config

NS_UUID = uuid.UUID("6f6d2d63-1a2b-4c3d-9e8f-0a1b2c3d4e5f")

TEXTURE_SLOTS = {
    "item": "items",
    "items": "items",
    "block": "blocks",
    "blocks": "blocks",
}
BEDROCK_SLOT_TO_JAVA = {"items": "item", "blocks": "block"}


# ---------------- 工具 ----------------

def _safe(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", name)


def _det_uuid(*parts: str) -> str:
    return str(uuid.uuid5(NS_UUID, "|".join(parts)))


def _read_zip(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


def _png_icon() -> bytes:
    """生成一个 128x128 的占位 pack_icon。用最小合法 PNG。"""
    import struct
    import zlib
    w = h = 64
    raw = b""
    for y in range(h):
        raw += b"\x00"
        for x in range(w):
            # 渐变紫绿格子
            if (x // 8 + y // 8) % 2 == 0:
                raw += bytes((86, 198, 122, 255))
            else:
                raw += bytes((40, 44, 58, 255))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    return png


def _mcmeta_manifest(name: str, modid: str, desc: str, kind: str,
                     version: str = "1.0.0") -> dict:
    ver = [int(x) for x in re.findall(r"\d+", version)[:3]] or [1, 0, 0]
    while len(ver) < 3:
        ver.append(0)
    header = {
        "name": name,
        "description": desc or f"Converted from Java mod: {modid}",
        "uuid": _det_uuid(modid, kind, "header"),
        "version": ver,
        "min_engine_version": [1, 20, 50],
    }
    modules = [{
        "type": "data" if kind == "bp" else "resources",
        "uuid": _det_uuid(modid, kind, "module"),
        "version": ver,
    }]
    return {"format_version": 2, "header": header, "modules": modules}


# =========================================================
#  Java 模组  ->  基岩版 addon
# =========================================================

def _parse_java_meta(z: zipfile.ZipFile) -> dict:
    info = {"id": "", "name": "", "version": "", "description": "", "loader": "unknown",
            "authors": []}
    names = set(z.namelist())
    try:
        if "fabric.mod.json" in names:
            d = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"))
            info.update(id=d.get("id", ""), name=d.get("name") or d.get("id", ""),
                        version=str(d.get("version", "")),
                        description=d.get("description") or "", loader="fabric")
            a = d.get("authors") or []
            info["authors"] = [x.get("name") if isinstance(x, dict) else str(x) for x in a][:5]
        elif "META-INF/mods.toml" in names or "META-INF/neoforge.mods.toml" in names:
            f = ("META-INF/neoforge.mods.toml" if "META-INF/neoforge.mods.toml" in names
                 else "META-INF/mods.toml")
            raw = z.read(f).decode("utf-8", "replace")
            try:
                import tomllib
                t = tomllib.loads(raw)
                m = (t.get("mods") or [{}])[0]
                info.update(id=m.get("modId", ""), name=m.get("displayName") or m.get("modId", ""),
                            version=str(m.get("version", "")),
                            description=m.get("description") or "",
                            loader="neoforge" if "neoforge" in f else "forge")
            except Exception:
                g = lambda k: (re.search(k + r'\s*=\s*"([^"]*)"', raw) or [None, ""])[1]
                info.update(id=g("modId"), name=g("displayName") or g("modId"),
                            version=g("version"), description=g("description"), loader="forge")
    except Exception:
        pass
    return info


def _java_lang(z: zipfile.ZipFile, names: list[str], modid: str) -> dict:
    cands = [n for n in names if re.match(r"assets/[^/]+/lang/en_us\.json$", n)]
    merged = {}
    for c in cands:
        try:
            merged.update(json.loads(z.read(c).decode("utf-8", "replace")))
        except Exception:
            continue
    return merged


def java_to_bedrock(data: bytes, filename: str, on_log=None) -> dict:
    log = on_log or (lambda m, l="info": None)
    report = {
        "direction": "java→bedrock",
        "source": filename,
        "mod": {},
        "converted": [],
        "manual": [],
        "stats": {},
    }
    out = io.BytesIO()
    z = _read_zip(data)
    names = z.namelist()
    meta = _parse_java_meta(z)
    modid = (meta.get("id") or Path(filename).stem).lower()
    modid = re.sub(r"[^a-z0-9_]", "_", modid) or "mod"
    report["mod"] = meta
    log(f"识别模组: {meta.get('name') or modid} ({meta.get('loader')})")

    # 扫描资源
    textures: list[tuple[str, str, bytes]] = []  # (slot, name, png)
    for n in names:
        m = re.match(r"assets/[^/]+/textures/(item|items|block|blocks|entity|gui)/(.+)\.png$", n)
        if not m:
            continue
        slot, rel = m.group(1), m.group(2)
        slot = {"item": "items", "items": "items", "block": "blocks",
                "blocks": "blocks", "entity": "entity", "gui": "gui"}[slot]
        try:
            textures.append((slot, rel, z.read(n)))
        except Exception:
            continue
    lang = _java_lang(z, names, modid)

    sounds = [n for n in names if re.match(r"assets/[^/]+/sounds/.+\.(ogg|wav|fsb)$", n)]
    models = [n for n in names if re.match(r"assets/[^/]+/models/.+\.json$", n)]
    blockstates = [n for n in names if re.match(r"assets/[^/]+/blockstates/.+\.json$", n)]
    classes = [n for n in names if n.endswith(".class")]
    mixins = [n for n in names if re.match(r".*mixins?.*\.json$", n)]
    recipes = [n for n in names if re.match(r"data/[^/]+/recipes?/.+\.json$", n)]

    report["stats"] = {
        "textures": len(textures), "sounds": len(sounds), "models": len(models),
        "blockstates": len(blockstates), "classes": len(classes),
        "mixins": len(mixins), "recipes": len(recipes), "lang_entries": len(lang),
    }

    # --- 构建资源包 ---
    rp = zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED)
    manifest = _mcmeta_manifest(meta.get("name") or modid, modid,
                                (meta.get("description") or "")[:200], "rp",
                                meta.get("version") or "1.0.0")
    rp.writestr("manifest.json", json.dumps(manifest, indent=2))
    rp.writestr("pack_icon.png", _png_icon())
    rp.writestr("texts/languages.json", json.dumps(["en_US"], indent=2))

    item_textures = {}
    lang_lines = []
    for slot, rel, png in textures:
        base = rel.split("/")[-1]
        if slot in ("items", "blocks"):
            tname = f"{modid}_{_safe(base)}"
            rp.writestr(f"textures/{slot}/{tname}.png", png)
            item_textures.setdefault(slot, {})[tname] = f"textures/{slot}/{tname}"
            report["converted"].append(f"纹理 {slot}/{rel}.png → textures/{slot}/{tname}.png")
            # 语言键
            for k, v in lang.items():
                if base in k:
                    lang_lines.append(f"item.{modid}:{_safe(base)}={v}")
                    break
        elif slot == "entity":
            rp.writestr(f"textures/entity/{rel}.png", png)
            report["converted"].append(f"实体纹理 entity/{rel}.png")
        else:
            rp.writestr(f"textures/gui/{rel}.png", png)

    if item_textures:
        rp.writestr("textures/item_texture.json", json.dumps({
            "resource_pack_name": modid,
            "texture_name": "atlas.items",
            "texture_data": {k: {"textures": v} for k, v in item_textures.get("items", {}).items()},
        }, indent=2))
        rp.writestr("textures/terrain_texture.json", json.dumps({
            "resource_pack_name": modid,
            "texture_name": "atlas.terrain",
            "padding": 8, "num_mip_levels": 4,
            "texture_data": {k: {"textures": v} for k, v in item_textures.get("blocks", {}).items()},
        }, indent=2))

    for n in sounds:
        try:
            rp.writestr("sounds/" + n.split("/sounds/", 1)[1], z.read(n))
        except Exception:
            continue
    if sounds:
        report["converted"].append(f"音效文件 ×{len(sounds)} → sounds/")

    if lang_lines:
        rp.writestr("texts/en_US.lang", "\n".join(sorted(set(lang_lines))))
        report["converted"].append(f"语言条目 ×{len(set(lang_lines))} → texts/en_US.lang")
    else:
        rp.writestr("texts/en_US.lang", f"pack.name={meta.get('name') or modid}\n")

    # --- 行为包：为每个物品纹理生成基础物品定义 ---
    bp_out = io.BytesIO()
    bp = zipfile.ZipFile(bp_out, "w", zipfile.ZIP_DEFLATED)
    bp_manifest = _mcmeta_manifest(meta.get("name") or modid, modid,
                                   (meta.get("description") or "")[:200], "bp",
                                   meta.get("version") or "1.0.0")
    bp.writestr("manifest.json", json.dumps(bp_manifest, indent=2))
    bp.writestr("pack_icon.png", _png_icon())

    items_dir = config.mods_dir() / "_converted"  # 仅用于占位，不落盘
    generated = 0
    for tname in item_textures.get("items", {}):
        short = tname.replace(f"{modid}_", "", 1)
        display = next((l.split("=", 1)[1] for l in lang_lines if short in l), short)
        item_def = {
            "format_version": "1.20.50",
            "minecraft:item": {
                "description": {
                    "identifier": f"{modid}:{_safe(short)}",
                    "menu_category": {"category": "items", "group": "itemGroup.name.miscFood"
                                      if "food" in short else "itemGroup.name.items"},
                },
                "components": {
                    "minecraft:icon": {"texture": tname},
                    "minecraft:display_name": {"value": display},
                    "minecraft:max_stack_size": 64,
                },
            },
        }
        bp.writestr(f"items/{modid}_{_safe(short)}.json", json.dumps(item_def, indent=2))
        generated += 1
    if generated:
        report["converted"].append(f"自动生成基岩版物品定义 ×{generated}（可在 items/ 下调整）")

    rp.close()
    bp.close()

    # --- 合成 mcaddon ---
    addon = io.BytesIO()
    with zipfile.ZipFile(addon, "w", zipfile.ZIP_DEFLATED) as az:
        az.writestr(f"{modid}_RP/", b"")
        # 重写内层：直接用 rp/bp 内容
        rp2 = zipfile.ZipFile(io.BytesIO(out.getvalue()))
        for n in rp2.namelist():
            if n.endswith("/"):
                continue
            az.writestr(f"{modid}_RP/{n}", rp2.read(n))
        bp2 = zipfile.ZipFile(io.BytesIO(bp_out.getvalue()))
        for n in bp2.namelist():
            if n.endswith("/"):
                continue
            az.writestr(f"{modid}_BP/{n}", bp2.read(n))

    # --- 人工清单 ---
    if classes:
        report["manual"].append({
            "item": f"Java 逻辑代码 {len(classes)} 个 .class",
            "why": "字节码无法翻译为基岩版脚本，基岩版使用 JavaScript(Script API) 且有完全不同的 API。",
            "how": "在 BP/scripts/ 下重写：方块/物品交互用 @minecraft/server 的 world.beforeEvents，"
                   "GUI 用 @minecraft/server-ui 重做。",
        })
    if mixins:
        report["manual"].append({
            "item": f"Mixin 注入 {len(mixins)} 处",
            "why": "Mixin 修改的是 JVM 字节码，基岩版无对应机制。",
            "how": "改用事件监听 / 组件覆写（item/block components）实现同等效果。",
        })
    if models:
        report["manual"].append({
            "item": f"物品/方块模型 {len(models)} 个",
            "why": "Java 的 JSON 模型格式（elements/faces）与基岩版 geometry 格式不兼容。",
            "how": "用 Blockbench 打开 Java 模型，导出为基岩版 geometry；或改用扁平 2D 贴图（textures/items）。",
        })
    if blockstates:
        report["manual"].append({
            "item": f"blockstates {len(blockstates)} 个",
            "why": "基岩版方块状态通过 blocks/*.json 的 components 与 permutations 定义。",
            "how": "按 blocks/<id>.json 重写 states 与 permutations。",
        })
    if recipes:
        report["manual"].append({
            "item": f"合成配方 {len(recipes)} 条",
            "why": "Java 配方 JSON 与基岩版 recipe 格式字段不同。",
            "how": "转为 BP/recipes/*.json，pattern/keys 结构改为基岩版格式。",
        })

    addon_bytes = addon.getvalue()
    addon_name = f"{modid}_bedrock.mcaddon"
    report["output"] = {"name": addon_name, "size": len(addon_bytes)}
    log(f"生成 {addon_name}（{len(addon_bytes)/1024:.0f} KB），自动迁移 {len(report['converted'])} 项")
    return {"report": report, "bytes": addon_bytes, "filename": addon_name}


# =========================================================
#  基岩版 addon  ->  Java 资源包 + 模组骨架
# =========================================================

START_END_RE = re.compile(r"\$\(([^)]+)\)")


def _bedrock_manifest(z: zipfile.ZipFile, base: str) -> dict:
    p = f"{base}/manifest.json" if base else "manifest.json"
    try:
        return json.loads(z.read(p).decode("utf-8", "replace"))
    except Exception:
        return {}


def _bedrock_lang(z: zipfile.ZipFile, base: str) -> dict:
    out = {}
    for cand in (f"{base}/texts/en_US.lang", f"{base}/texts/en_GB.lang", "texts/en_US.lang"):
        try:
            raw = z.read(cand).decode("utf-8", "replace")
        except Exception:
            continue
        for line in raw.splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
        if out:
            break
    return out


def bedrock_to_java(data: bytes, filename: str, on_log=None) -> dict:
    log = on_log or (lambda m, l="info": None)
    report = {"direction": "bedrock→java", "source": filename, "mod": {},
              "converted": [], "manual": [], "stats": {}}
    z = _read_zip(data)
    names = z.namelist()

    # 找出 pack 根：可能是单包，也可能是 mcaddon 里含 BP/RP
    roots = sorted({n.split("/")[0] for n in names if "/" in n})
    packs = []
    for r in [""] + roots:
        m = _bedrock_manifest(z, r)
        if m:
            packs.append((r, m))
            log(f"发现包: {r or '(根)'} → {m.get('header', {}).get('name', '未命名')}")
    if not packs:
        raise RuntimeError("这不是有效的基岩版整合包：找不到 manifest.json")

    header = packs[0][1].get("header", {})
    name = header.get("name") or Path(filename).stem
    ns = re.sub(r"[^a-z0-9_]", "_", name.lower()) or "addon"
    version = ".".join(str(x) for x in header.get("version", [1, 0, 0]))
    report["mod"] = {"name": name, "version": version, "namespace": ns,
                     "packs": len(packs)}

    textures, langs, scripts, entities, items_json, recipes = [], {}, [], [], [], []
    for r, m in packs:
        pre = (r + "/") if r else ""
        for n in names:
            if not n.startswith(pre):
                continue
            rel = n[len(pre):]
            if re.match(r"textures/(items|blocks|entity)/.+\.png$", rel):
                try:
                    textures.append((rel, z.read(n)))
                except Exception:
                    continue
            elif re.match(r"texts/[a-zA-Z_]+\.lang$", rel):
                lang = _bedrock_lang(z, r)
                if lang:
                    langs[rel] = lang
            elif re.match(r"scripts/.+\.js$", rel):
                scripts.append(rel)
            elif re.match(r"entities/.+\.json$", rel):
                entities.append((rel, n))
            elif re.match(r"items/.+\.json$", rel):
                items_json.append((rel, n))
            elif re.match(r"recipes/.+\.json$", rel):
                recipes.append((rel, n))

    report["stats"] = {"textures": len(textures), "langs": len(langs),
                       "scripts": len(scripts), "entities": len(entities),
                       "items": len(items_json), "recipes": len(recipes)}

    # --- Java 资源包 ---
    rp = io.BytesIO()
    with zipfile.ZipFile(rp, "w", zipfile.ZIP_DEFLATED) as zz:
        zz.writestr("pack.mcmeta", json.dumps({
            "pack": {"pack_format": 15,
                     "description": f"{name} — converted from Bedrock addon"}
        }, indent=2))
        zz.writestr("pack.png", _png_icon())
        for rel, png in textures:
            slot = rel.split("/")[1]           # items / blocks / entity
            jslot = BEDROCK_SLOT_TO_JAVA.get(slot, slot)
            base = Path(rel).stem.replace(f"{ns}_", "")
            zz.writestr(f"assets/{ns}/textures/{jslot}/{base}.png", png)
            report["converted"].append(f"{rel} → assets/{ns}/textures/{jslot}/{base}.png")

        # lang: item.ns:x=名  ->  item.ns.x
        for rel, lang in langs.items():
            loc = Path(rel).stem  # en_US
            mapped = {}
            for k, v in lang.items():
                if k.startswith(("pack.", "pack.name")) or "=" in k:
                    continue
                if ":" in k and "." in k:
                    ns_part, rest = k.split(".", 1)
                    ident = rest.replace(":", ".")
                    mapped[f"{ns_part}.{ident}"] = v
                else:
                    mapped[k] = v
            zz.writestr(f"assets/{ns}/lang/{loc.lower()}.json",
                        json.dumps(mapped, ensure_ascii=False, indent=2))
            report["converted"].append(f"{rel} → assets/{ns}/lang/{loc.lower()}.json "
                                       f"({len(mapped)} 条)")

        # 物品模型 + 基础物品定义
        item_ids = []
        for rel, full in items_json:
            try:
                d = json.loads(z.read(full).decode("utf-8", "replace"))
            except Exception:
                continue
            desc = (d.get("minecraft:item") or {}).get("description") or {}
            ident = desc.get("identifier") or f"{ns}:{Path(rel).stem}"
            tex = ((((d.get("minecraft:item") or {}).get("components") or {})
                    .get("minecraft:icon") or {}).get("texture")) or ident.split(":")[-1]
            short = str(tex).replace(f"{ns}_", "")
            item_ids.append({"id": ident, "texture": short})
            zz.writestr(f"assets/{ns}/models/item/{short}.json", json.dumps({
                "parent": "item/generated",
                "textures": {"layer0": f"{ns}:item/{short}"}
            }, indent=2))
            report["converted"].append(f"物品 {ident} → Java 物品模型 item/{short}.json")

        # 音效
        snd = [n for n in names if re.search(r"/sounds/.+\.(ogg|wav)$", n)]
        for n in snd:
            try:
                zz.writestr("assets/" + ns + "/sounds/" + n.split("/sounds/", 1)[1], z.read(n))
            except Exception:
                continue
        if snd:
            report["converted"].append(f"音效 ×{len(snd)} → assets/{ns}/sounds/")

    # --- Fabric 模组骨架 ---
    skel = io.BytesIO()
    class_name = "".join(p.capitalize() for p in re.split(r"[_\-\s]+", ns)) or "Addon"
    item_todos = "".join(
        f'        // - 物品 {i["id"]} 需要注册\n' for i in item_ids[:40]
    )
    with zipfile.ZipFile(skel, "w", zipfile.ZIP_DEFLATED) as zz:
        zz.writestr("fabric.mod.json", json.dumps({
            "schemaVersion": 1,
            "id": ns,
            "version": version,
            "name": name,
            "description": f"由 {Path(filename).name} 转换生成的移植工程骨架",
            "authors": ["converted-by-MCLite"],
            "license": "MIT",
            "environment": "*",
            "entrypoints": {"main": [f"com.{ns}.{class_name}"]},
            "depends": {"fabricloader": ">=0.15.0", "minecraft": ">=1.20", "java": ">=17"},
        }, indent=2))
        zz.writestr("build.gradle", f"""plugins {{
    id 'fabric-loom' version '1.6-SNAPSHOT'
    id 'maven-publish'
}}
version = '{version}'
group = 'com.{ns}'
base {{ archivesName = '{ns}' }}
repositories {{ mavenCentral() }}
dependencies {{
    minecraft "com.mojang:minecraft:1.20.1"
    mappings "net.fabricmc:yarn:1.20.1+build.10:v2"
    modImplementation "net.fabricmc:fabric-loader:0.15.11"
    modImplementation "net.fabricmc.fabric-api:fabric-api:0.92.2+1.20.1"
}}
processResources {{
    inputs.property "version", project.version
    filesMatching("fabric.mod.json") {{ expand "version": project.version }}
}}
""")
        zz.writestr(f"src/main/java/com/{ns}/{class_name}.java", f"""package com.{ns};

import net.fabricmc.api.ModInitializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class {class_name} implements ModInitializer {{
    public static final String MOD_ID = "{ns}";
    public static final Logger LOGGER = LoggerFactory.getLogger(MOD_ID);

    @Override
    public void onInitialize() {{
        LOGGER.info("[{ns}] 移植工程已加载");
        // TODO: 按「移植清单」把基岩版行为逐项补上
{item_todos}    }}
}}
""")
        for it in item_ids:
            zz.writestr(f"src/main/resources/assets/{ns}/models/item/{it['texture']}.json",
                        json.dumps({"parent": "item/generated",
                                    "textures": {"layer0": f"{ns}:item/{it['texture']}"}},
                                   indent=2))
        zz.writestr("PORTING.md", _porting_md(report, item_ids, scripts))

    rp_bytes = rp.getvalue()
    skel_bytes = skel.getvalue()

    if scripts:
        report["manual"].append({
            "item": f"行为包脚本 {len(scripts)} 个 JavaScript 文件",
            "why": "基岩版 Script API（world/player/entity 事件）与 Java 的注册式 API 完全不同。",
            "how": "在骨架的 onInitialize() 中改写为 Registry.register(...) / UseBlockCallback 等 Fabric 事件。",
        })
    if entities:
        report["manual"].append({
            "item": f"自定义实体 {len(entities)} 个",
            "why": "基岩版实体定义（entities/*.json + 几何体 + 动画控制器）没有 Java 等价格式。",
            "how": "Java 实体需要 EntityType + 渲染器 + EntityModel 代码，建议参考 Fabric 官方实体示例重写。",
        })
    if recipes:
        report["manual"].append({
            "item": f"配方 {len(recipes)} 条",
            "why": "基岩版配方字段（tags/priority/unlock）与 Java 版不同。",
            "how": "转为 data/{ns}/recipes/*.json，把 minecraft:recipe_shaped 改为 minecraft:crafting_shaped。",
        })
    report["manual"].append({
        "item": "资源包已可直接使用",
        "why": "贴图、语言、物品模型已按 Java 版结构生成。",
        "how": f"把 {ns}_resourcepack.zip 放入 resourcepacks/ 即可加载；模组骨架在 {ns}_fabric_skeleton.zip。",
    })

    report["output"] = {
        "resourcepack": {"name": f"{ns}_resourcepack.zip", "size": len(rp_bytes)},
        "skeleton": {"name": f"{ns}_fabric_skeleton.zip", "size": len(skel_bytes)},
    }
    log(f"生成资源包与 Fabric 骨架，自动迁移 {len(report['converted'])} 项")
    return {"report": report, "bytes": rp_bytes, "filename": f"{ns}_resourcepack.zip",
            "extra": {"bytes": skel_bytes, "filename": f"{ns}_fabric_skeleton.zip"}}


def _porting_md(report: dict, items: list[dict], scripts: list[str]) -> str:
    lines = [f"# {report['mod'].get('name')} 移植工程",
             "",
             f"来源：{report['source']}",
             f"命名空间：`{report['mod'].get('namespace')}`",
             "",
             "## 已自动完成", ""]
    for c in report["converted"][:60]:
        lines.append(f"- {c}")
    lines += ["", "## 待人工实现", ""]
    for m in report["manual"]:
        lines.append(f"### {m['item']}")
        lines.append(f"- 原因：{m['why']}")
        lines.append(f"- 做法：{m['how']}")
        lines.append("")
    if items:
        lines += ["## 物品注册清单", "", "```java"]
        for it in items:
            cls = "".join(p.capitalize() for p in re.split(r"[:_]", it["id"].split(":")[-1]))
            lines.append(f'public static final Item {cls.upper()} = '
                         f'Registry.register(Registries.ITEM, new Identifier("{it["id"]}"), '
                         f'new Item(new Item.Settings()));')
        lines += ["```", ""]
    if scripts:
        lines += ["## 脚本文件对照", ""]
        for s in scripts:
            lines.append(f"- `{s}` → 需在 Java 侧改写")
    lines += ["", "---", "本文件由 MCLite 模组转换器自动生成。"]
    return "\n".join(lines)
