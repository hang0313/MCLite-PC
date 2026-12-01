"""Mojang 版本清单、游戏安装与启动参数组装。"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import zipfile
from pathlib import Path

from . import config, net

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
RESOURCES = "https://resources.download.minecraft.net"

MIRRORS = {
    "mojang": {},
    "bmclapi": {
        "https://piston-meta.mojang.com": "https://bmclapi2.bangbang93.com",
        "https://launchermeta.mojang.com": "https://bmclapi2.bangbang93.com",
        "https://launcher.mojang.com": "https://bmclapi2.bangbang93.com",
        "https://resources.download.minecraft.net": "https://bmclapi2.bangbang93.com/assets",
        "https://libraries.minecraft.net": "https://bmclapi2.bangbang93.com/maven",
    },
}

_manifest_cache: dict | None = None


def apply_mirror(url: str) -> str:
    cfg = config.load()
    if cfg.get("mirror") == "mclite":
        base = str(cfg.get("mirror_url") or "http://127.0.0.1:8723").rstrip("/")
        table = {
            "https://piston-meta.mojang.com": base,
            "https://launchermeta.mojang.com": base,
            "https://launcher.mojang.com": base,
            "https://piston-data.mojang.com": base,
            "https://resources.download.minecraft.net": base + "/assets",
            "https://libraries.minecraft.net": base + "/maven",
        }
    else:
        table = MIRRORS.get(cfg.get("mirror", "mojang"), {})
    for src, dst in table.items():
        if url.startswith(src):
            return dst + url[len(src):]
    return url


def make_task(url: str, path, sha1=None, size=0, tag: str = "") -> dict:
    """组一个下载任务：镜像地址在前，官方地址作为回退，避免镜像抽风就装不上。"""
    mirrored = apply_mirror(url)
    t = {"url": mirrored, "path": str(path), "sha1": sha1,
         "size": int(size or 0), "tag": tag}
    if mirrored != url:
        t["alts"] = [url]
    return t


def os_name() -> str:
    s = platform.system().lower()
    return {"windows": "windows", "darwin": "osx", "linux": "linux"}.get(s, "windows")


def arch() -> str:
    m = platform.machine().lower()
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m in ("x86", "i386", "i686"):
        return "x86"
    return "x64"


def _natives_ok(path_lower: str) -> bool:
    """这个 natives 包是不是给当前系统 + 当前 CPU 架构的。

    Mojang 会把 windows 和 windows-arm64 的同名包一起列出来，名字里只差一个后缀。
    不筛的话两者都解压到同一目录，后写的赢——x64 机器上会拿到 ARM64 的 dll，
    启动时报 Can't load ARM 64-bit .dll on a AMD 64-bit platform。
    """
    osn = os_name()
    names = ("natives-" + osn,) if osn != "osx" else ("natives-osx", "natives-macos")
    if not any(n in path_lower for n in names):
        return False
    plat = arch()
    if "arm64" in path_lower or "aarch64" in path_lower:
        return plat == "arm64"
    if "-x86" in path_lower:
        return plat == "x86"
    return plat in ("x64", "arm64")     # 不带架构后缀 = 该系统的默认（x64）


# ---------------- 版本清单 ----------------

def manifest(refresh: bool = False) -> dict:
    global _manifest_cache
    cache_file = config.DATA / "version_manifest.json"
    if not refresh and _manifest_cache is not None:
        return _manifest_cache
    if not refresh and cache_file.exists():
        try:
            data = json.loads(cache_file.read_text("utf-8"))
            if data.get("versions"):
                _manifest_cache = data
                return data
        except Exception:
            pass
    data = net.get_json(apply_mirror(MANIFEST_URL), timeout=25)
    config.DATA.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(data), "utf-8")
    _manifest_cache = data
    return data


def list_versions(kind: str = "release", limit: int = 0) -> list[dict]:
    """返回版本清单。limit=0 表示不截断，返回全部版本。"""
    data = manifest()
    out = []
    for v in data.get("versions", []):
        t = v.get("type")
        if kind == "old":
            if t not in ("old_alpha", "old_beta"):
                continue
        elif kind != "all" and t != kind:
            continue
        out.append({"id": v["id"], "type": t, "releaseTime": v.get("releaseTime")})
        if limit and len(out) >= limit:
            break
    return out


def version_json(version_id: str, force: bool = False) -> dict:
    vdir = config.versions_dir() / version_id
    jf = vdir / f"{version_id}.json"
    if jf.exists() and not force:
        try:
            return json.loads(jf.read_text("utf-8"))
        except Exception:
            pass
    entry = next((v for v in manifest()["versions"] if v["id"] == version_id), None)
    if not entry:
        raise RuntimeError(f"版本清单中找不到 {version_id}")
    data = net.get_json(apply_mirror(entry["url"]), timeout=25)
    vdir.mkdir(parents=True, exist_ok=True)
    jf.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    return data


def version_report(version_id: str) -> dict:
    """这个版本在本地到底缺什么。

    只查「点了补齐就能修好」的三样：client.jar、依赖库、资源索引。
    不查 loose 资源对象（几百上千个，逐个数太慢，缺了也能启动）。
    启动前先看这份报告，比让 launch 抛一句「重新安装该版本」有用得多。
    """
    rep: dict = {
        "version": version_id, "has_json": False, "complete": False,
        "jar": False, "jar_need": 0, "jar_path": "",
        "libs_total": 0, "libs_missing": 0, "libs_need": 0,
        "index": False, "index_need": 0,
        "missing": [], "need_bytes": 0,
    }
    vdir = config.versions_dir() / version_id
    jf = vdir / f"{version_id}.json"
    if not jf.exists():
        rep["missing"].append("版本描述文件")
        return rep
    rep["has_json"] = True

    try:
        data = resolve(version_id)
    except Exception as e:  # noqa: BLE001
        rep["error"] = f"读不到版本信息：{e}"
        return rep

    # 1) client.jar —— 继承版本时 jar 落在链头的父版本目录
    chain = data.get("_chain") or [version_id]
    root = chain[0]
    jar = config.versions_dir() / root / f"{root}.jar"
    client = (data.get("downloads") or {}).get("client") or {}
    want = int(client.get("size") or 0)
    rep["jar_path"] = str(jar)
    if jar.exists() and jar.stat().st_size > 0:
        got = jar.stat().st_size
        rep["jar"] = True
        if want and got != want:
            # 大小对不上多半是断了，按缺的字节算
            rep["jar"] = False
            rep["jar_need"] = max(want - got, 0)
            rep["missing"].append(f"客户端 jar 不完整（{got // 1024} KB / 需要 {want // 1024} KB）")
        else:
            rep["jar_need"] = 0
    else:
        rep["jar_need"] = want
        rep["missing"].append("客户端 jar" + (f"（{want // 1048576} MB）" if want else ""))

    # 2) 依赖库
    for lib in data.get("libraries", []):
        if not rule_allows(lib.get("rules")):
            continue
        art = (lib.get("downloads") or {}).get("artifact")
        if not art or not art.get("path"):
            continue
        rep["libs_total"] += 1
        fp = config.libraries_dir() / art["path"]
        if fp.exists() and fp.stat().st_size > 0:
            continue
        rep["libs_missing"] += 1
        rep["libs_need"] += int(art.get("size") or 0)
    if rep["libs_missing"]:
        rep["missing"].append(f"依赖库 {rep['libs_missing']} 个（{rep['libs_need'] // 1048576} MB）")

    # 3) 资源索引（真正的那几百个资源对象不在这里数）
    assets_name = data.get("assets", "legacy")
    idx = config.assets_dir() / "indexes" / f"{assets_name}.json"
    rep["index"] = idx.exists() and idx.stat().st_size > 0
    if not rep["index"]:
        rep["index_need"] = int(((data.get("assetIndex") or {}).get("size")) or 0)
        rep["missing"].append("资源索引")

    rep["need_bytes"] = rep["jar_need"] + rep["libs_need"] + rep["index_need"]
    rep["complete"] = rep["jar"] and rep["libs_missing"] == 0 and rep["index"]

    # 4) 散装资源对象（贴图/音效）：缺了照样能进游戏，只用来决定「要不要后台补」
    rep["assets_missing"] = 0
    if rep["index"]:
        try:
            aidx = json.loads(idx.read_text("utf-8"))
            objs = (aidx.get("objects") or {})
            obase = config.assets_dir() / "objects"
            for o in objs.values():
                h = o.get("hash") or ""
                if len(h) >= 2 and not (obase / h[:2] / h).exists():
                    rep["assets_missing"] += 1
        except Exception:  # noqa: BLE001
            rep["assets_missing"] = 0
    return rep


def installed_versions() -> list[dict]:
    """已安装的版本（有 json + client.jar 或继承链完整）。"""
    out = []
    vdir = config.versions_dir()
    if not vdir.exists():
        return out
    for d in sorted(vdir.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        jf = d / f"{d.name}.json"
        if not jf.exists():
            continue
        try:
            data = json.loads(jf.read_text("utf-8"))
        except Exception:
            continue
        jar = d / f"{d.name}.jar"
        # 继承版本（Fabric 之类）的 jar 在父版本目录里，这里只看自己目录会误判
        if not jar.exists() and data.get("inheritsFrom"):
            root = (data.get("inheritsFrom") or d.name)
            jar = vdir / root / f"{root}.jar"
        has_jar = jar.exists() and jar.stat().st_size > 0
        libs = config.libraries_dir()
        has_libs = libs.exists() and any(libs.iterdir())
        out.append({
            "id": d.name,
            "type": data.get("type", "unknown"),
            "inheritsFrom": data.get("inheritsFrom"),
            "hasJar": has_jar,
            "complete": bool(has_jar and has_libs),
            "loader": detect_loader(data),
            "time": int(jf.stat().st_mtime),
        })
    return out


def detect_loader(vjson: dict) -> str:
    mid = (vjson.get("mainClass") or "").lower()
    lid = (vjson.get("id") or "").lower()
    if "fabric" in mid or "fabric" in lid:
        return "fabric"
    if "quilt" in mid:
        return "quilt"
    if "neoforge" in mid or "neoforge" in lid:
        return "neoforge"
    if "forge" in mid or "forge" in lid or "bootstraplauncher" in mid:
        return "forge"
    if "optifine" in lid:
        return "optifine"
    return "vanilla"


# ---------------- 规则 / 继承 ----------------

def rule_allows(rules: list | None, features: dict | None = None) -> bool:
    if not rules:
        return True
    feats = features or {}
    allowed = False
    for r in rules:
        action = r.get("action")
        ok = True
        ro = r.get("os")
        if ro:
            if ro.get("name") and ro["name"] != os_name():
                ok = False
            if ok and ro.get("arch") and ro["arch"] != arch():
                ok = False
            if ok and ro.get("version"):
                try:
                    if not re.search(ro["version"], platform.release()):
                        ok = False
                except re.error:
                    ok = False
        rf = r.get("features")
        if ok and rf:
            for k, v in rf.items():
                if bool(feats.get(k)) != bool(v):
                    ok = False
                    break
        if ok:
            allowed = action == "allow"
    return allowed


def resolve(version_id: str, _depth: int = 0) -> dict:
    """处理 inheritsFrom，把父版本内容合并进来。"""
    data = version_json(version_id)
    parent_id = data.get("inheritsFrom")
    if not parent_id or _depth > 5:
        data.setdefault("_chain", [version_id])
        return data
    parent = resolve(parent_id, _depth + 1)
    merged = dict(parent)
    for k, v in data.items():
        if k == "libraries":
            merged["libraries"] = list(parent.get("libraries", [])) + list(v)
        elif k in ("arguments",):
            pa = parent.get("arguments", {})
            merged["arguments"] = {
                "game": pa.get("game", []) + v.get("game", []),
                "jvm": pa.get("jvm", []) + v.get("jvm", []),
            }
        elif k == "id":
            merged["id"] = v
        else:
            merged[k] = v
    chain = list(parent.get("_chain", []))
    chain.append(version_id)
    merged["_chain"] = chain
    merged["_version_id"] = version_id
    return merged


# ---------------- 安装 ----------------

class Installer:
    def __init__(self, version_id: str, emit):
        self.version_id = version_id
        self.emit = emit  # fn(event_dict)
        self.chain = []

    def log(self, msg: str, level: str = "info"):
        self.emit({"kind": "log", "level": level, "message": msg})

    def progress(self, stage: str, done: int, total: int):
        self.emit({"kind": "progress", "stage": stage, "done": done, "total": total,
                   "percent": (done / total * 100) if total else 0})

    def run(self, fetch_assets: bool = True) -> dict:
        vid = self.version_id
        self.log(f"解析版本 {vid}")
        data = resolve(vid)
        self.chain = data.get("_chain", [vid])
        vdir = config.versions_dir() / vid
        vdir.mkdir(parents=True, exist_ok=True)

        tasks: list[dict] = []

        # 1) client.jar
        client = data.get("downloads", {}).get("client")
        jar_path = vdir / f"{vid}.jar"
        if client and client.get("url"):
            dst = config.versions_dir() / data.get("jar_version_id", vid) / f"{data.get('jar_version_id', vid)}.jar"
            # 继承版本时 jar 属于父版本
            jar_target = config.versions_dir() / (data.get("_chain") or [vid])[0] / f"{(data.get('_chain') or [vid])[0]}.jar"
            tasks.append(make_task(client["url"], jar_target, client.get("sha1"),
                                   client.get("size", 0), "client.jar"))
        else:
            jar_target = jar_path

        # 2) logging 配置
        logging_cfg = data.get("logging", {}).get("client", {})
        log_arg = None
        if logging_cfg.get("file", {}).get("url"):
            lf = config.DATA / "log4j" / Path(logging_cfg["file"]["id"] + ".xml").name
            tasks.append(make_task(logging_cfg["file"]["url"], lf,
                                   logging_cfg["file"].get("sha1"),
                                   logging_cfg["file"].get("size", 0), "log4j"))
            log_arg = (str(lf), logging_cfg.get("argument"))

        # 3) libraries
        natives: list[tuple[Path, str]] = []
        for lib in data.get("libraries", []):
            if not rule_allows(lib.get("rules")):
                continue
            dl = lib.get("downloads", {}) or {}
            art = dl.get("artifact")
            if art and art.get("url"):
                p = config.libraries_dir() / art["path"]
                # natives jar 识别：必须同时对上系统和 CPU 架构
                if _natives_ok(art["path"].lower()):
                    natives.append((p, "jar"))
                tasks.append(make_task(art["url"], p, art.get("sha1"),
                                       art.get("size", 0), "library"))
            # 老式 natives classifier
            nat = lib.get("natives")
            if nat:
                classifier = nat.get(os_name())
                if classifier:
                    classifier = classifier.replace(
                        "${arch}", "64" if arch() in ("x64", "arm64") else "32")
                    cdl = (dl.get("classifiers") or {}).get(classifier)
                    if cdl and cdl.get("url"):
                        p = config.libraries_dir() / cdl["path"]
                        natives.append((p, "jar"))
                        tasks.append(make_task(cdl["url"], p, cdl.get("sha1"),
                                               cdl.get("size", 0), "native"))

        # 4) assets
        asset_index = data.get("assetIndex", {})
        assets_name = data.get("assets", "legacy")
        index_path = config.assets_dir() / "indexes" / f"{assets_name}.json"
        if asset_index.get("url"):
            tasks.append(make_task(asset_index["url"], index_path, asset_index.get("sha1"),
                                   asset_index.get("size", 0), "asset-index"))

        self.log(f"需要下载 {len(tasks)} 个文件（游戏本体/依赖/索引）")
        if tasks:
            # 文件数和字节数是同一个阶段的两个视角，别用两个阶段名
            # （否则前端百分比会在两者之间来回跳，看起来像退进度）
            byte_mode = {"on": False}

            def on_prog(done, total):
                if byte_mode["on"]:      # 字节进度更准，优先用它
                    return
                if done % 5 == 0 or done == total:
                    self.progress("下载文件", done, total)

            def on_bytes(done, total, speed):
                if total:
                    byte_mode["on"] = True
                self.emit({"kind": "progress", "stage": "下载文件", "unit": "bytes",
                           "done": done, "total": total,
                           "percent": (done / total * 100) if total else 0})

            ok, errs = net.download_batch(tasks, workers=48, on_progress=on_prog,
                                          on_bytes=on_bytes)
            self.log(f"基础文件完成 {ok}/{len(tasks)}")
            if errs:
                for e in errs[:6]:
                    self.log(e, "error")
                raise RuntimeError(f"{len(errs)} 个文件下载失败，请重试或切换到 BMCLAPI 镜像")

        # 5) natives 解压
        if natives:
            nd = config.versions_dir() / vid / "natives"
            nd.mkdir(parents=True, exist_ok=True)
            for jar, _ in natives:
                if not jar.exists():
                    continue
                try:
                    with zipfile.ZipFile(jar) as z:
                        for n in z.namelist():
                            if n.endswith("/") or n.startswith("META-INF"):
                                continue
                            if "." not in Path(n).name:
                                continue
                            with z.open(n) as src, open(nd / Path(n).name, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                except Exception as e:  # noqa: BLE001
                    self.log(f"解压 natives 失败 {jar.name}: {e}", "warn")
            self.log(f"已解压 natives -> {nd}")

        # 6) assets objects（几百 MB 的贴图音效，缺了照样能进游戏）
        if not fetch_assets:
            self.log("跳过资源文件（不影响启动，稍后会自动补齐）")
        elif index_path.exists():
            try:
                idx = json.loads(index_path.read_text("utf-8"))
            except Exception:
                idx = {}
            objects = idx.get("objects", {}) or {}
            if objects:
                atasks = []
                for name, o in objects.items():
                    h = o["hash"]
                    p = config.assets_dir() / "objects" / h[:2] / h
                    if p.exists():
                        continue
                    atasks.append(make_task(f"{RESOURCES}/{h[:2]}/{h}", p, h,
                                            o.get("size", 0), "asset"))
                self.log(f"资源文件待下载 {len(atasks)} / 共 {len(objects)}")
                if atasks:
                    abytes = {"on": False}

                    def on_aprog(done, total):
                        if abytes["on"]:
                            return
                        if done % 50 == 0 or done == total:
                            self.progress("资源文件", done, total)

                    def on_abytes(done, total, speed):
                        if total:
                            abytes["on"] = True
                        self.emit({"kind": "progress", "stage": "资源文件", "unit": "bytes",
                                   "done": done, "total": total,
                                   "percent": (done / total * 100) if total else 0})

                    _, aerr = net.download_batch(atasks, workers=96, on_progress=on_aprog,
                                                 on_bytes=on_abytes)
                    if aerr:
                        self.log(f"{len(aerr)} 个资源文件下载失败（游戏仍可启动，部分贴图/音效可能缺失）", "warn")
                # virtual / map_to_resources
                virt = idx.get("virtual") or idx.get("map_to_resources")
                if virt:
                    vroot = config.game_dir() / ("resources" if virt is True else virt)
                    if isinstance(virt, str) and virt == "map_to_resources":
                        vroot = config.game_dir() / "resources"
                    elif isinstance(virt, str):
                        vroot = config.assets_dir() / virt
                    vroot.mkdir(parents=True, exist_ok=True)
                    for name, o in objects.items():
                        h = o["hash"]
                        src = config.assets_dir() / "objects" / h[:2] / h
                        dst = vroot / name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        if src.exists() and not dst.exists():
                            try:
                                shutil.copy2(src, dst)
                            except OSError:
                                pass
                    self.log(f"已生成 legacy 资源目录 {vroot}")

        # 7) 写回版本 json（确保存在）
        vj = vdir / f"{vid}.json"
        if not vj.exists():
            raw = version_json(vid)
            vj.write_text(json.dumps(raw, ensure_ascii=False), "utf-8")

        self.progress("done", 1, 1)
        self.log(f"✔ {vid} 安装完成")
        return {"version": vid, "dir": str(vdir)}


# ---------------- 启动参数 ----------------

def _expand(arg: str, ctx: dict) -> str:
    for k, v in ctx.items():
        arg = arg.replace("${" + k + "}", str(v))
    return arg


def _ensure_natives_subdir(data: dict, natives_dir: Path) -> None:
    """新版 MC（26.x）把 java.library.path 指到 natives/java 子目录，
    而安装器把所有 dll 平铺在 natives/ 下，不放一份进去就会报
    「Failed to locate library: lwjgl.dll」。这一步幂等，每次启动顺手补上。
    """
    try:
        jvm = (data.get("arguments") or {}).get("jvm") or []
        if "natives_directory}/java" not in json.dumps(jvm, ensure_ascii=False):
            return
        sub = natives_dir / "java"
        sub.mkdir(parents=True, exist_ok=True)
        for f in natives_dir.iterdir():
            if not f.is_file() or f.suffix.lower() not in (".dll", ".so", ".dylib"):
                continue
            dst = sub / f.name
            if not dst.exists():
                shutil.copy2(f, dst)
    except OSError:
        pass


def build_command(version_id: str, account: dict, java_path: str, memory_mb: int = 4096,
                  extra_jvm: str = "", width: int = 0, height: int = 0,
                  server: str = "", server_port: int = 0) -> tuple[list[str], Path]:
    data = resolve(version_id)
    chain = data.get("_chain", [version_id])
    is_modern = bool(data.get("arguments"))

    # classpath
    vdir = config.versions_dir() / version_id
    natives_dir = vdir / "natives"
    natives_dir.mkdir(parents=True, exist_ok=True)
    _ensure_natives_subdir(data, natives_dir)

    libs: list[str] = []
    for lib in data.get("libraries", []):
        if not rule_allows(lib.get("rules")):
            continue
        art = (lib.get("downloads") or {}).get("artifact")
        if art and art.get("path"):
            p = config.libraries_dir() / art["path"]
            if p.exists() and "natives" not in art["path"].lower():
                libs.append(str(p))

    # 继承链上的 jar
    jars = []
    for cid in chain:
        j = config.versions_dir() / cid / f"{cid}.jar"
        if j.exists():
            jars.append(str(j))
    if not jars:
        # 把「缺什么」说清楚：这句话会直接显示在运行日志里，
        # 只说「重新安装该版本」会让人以为要重下整个包。
        try:
            rep = version_report(version_id)
            detail = "、".join(rep.get("missing") or []) or "客户端文件"
            size = rep.get("need_bytes") or 0
            extra = f"，约 {max(1, round(size / 1048576))} MB" if size else ""
        except Exception:  # noqa: BLE001
            detail, extra = "客户端文件", ""
        raise RuntimeError(f"这个版本没有装全：缺 {detail}{extra}。回首页点「补齐并启动」会自动补上")
    sep = ";" if os.name == "nt" else ":"
    classpath = sep.join(libs + jars)

    # log4j 参数
    log4j_line = None
    lcfg = (data.get("logging") or {}).get("client") or {}
    if lcfg.get("file", {}).get("url"):
        f = lcfg["file"]
        cands = list((config.DATA / "log4j").glob("*.xml"))
        if cands:
            log4j_line = (lcfg.get("argument") or "").replace("${path}", str(cands[0]))

    asset_index = data.get("assetIndex", {}) or {}
    assets_index_name = data.get("assets", "legacy")

    uuid = account.get("uuid", "")
    token = account.get("access_token") or "0"
    acc_type = account.get("type")
    user_type = "msa" if acc_type == "microsoft" else "legacy"
    # Yggdrasil 外置登录：鉴权服务端点在 agent 内改写，user_type 用 msa
    is_ygg = acc_type == "yggdrasil"
    if is_ygg:
        user_type = "msa"

    ctx = {
        "auth_player_name": account.get("name", "Player"),
        "version_name": version_id,
        "game_directory": str(config.game_dir()),
        "assets_root": str(config.assets_dir()),
        "assets_index_name": assets_index_name,
        "auth_uuid": uuid.replace("-", ""),
        "auth_access_token": token,
        "auth_session": f"token:{token}:{uuid.replace('-', '')}",
        "clientid": account.get("client_id", ""),
        "auth_xuid": account.get("xuid", ""),
        "user_type": user_type,
        "version_type": data.get("type", "release"),
        "natives_directory": str(natives_dir),
        "launcher_name": "MCLite",
        "launcher_version": "1.0",
        "classpath": classpath,
        "classpath_separator": sep,
        "library_directory": str(config.libraries_dir()),
        "resolution_width": width or 854,
        "resolution_height": height or 480,
        "user_properties": "{}",
        "game_assets": str(config.assets_dir() / "virtual" / "legacy"),
    }

    cmd: list[str] = [java_path]
    cmd += [f"-Xmx{memory_mb}M", f"-Xms{min(memory_mb, 1024)}M",
            "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8"]

    if is_modern:
        jvm_args = data["arguments"].get("jvm", [])
        for a in jvm_args:
            if isinstance(a, str):
                cmd.append(_expand(a, ctx))
            elif isinstance(a, dict) and rule_allows(a.get("rules")):
                v = a.get("value")
                vals = v if isinstance(v, list) else [v]
                for x in vals:
                    if x:
                        cmd.append(_expand(x, ctx))
    else:
        cmd += ["-Djava.library.path=" + str(natives_dir), "-cp", classpath]

    # Yggdrasil 外置登录：在所有 -cp 之前注入 authlib-injector
    if is_ygg:
        from . import yggdrasil
        api_root = account.get("api_root") or yggdrasil.LITTLESKIN
        jar = yggdrasil.injector_path()
        if not jar:
            raise RuntimeError(
                "缺少 authlib-injector。请到「账号」页点击外置登录的“安装组件”后重试。"
            )
        cmd.append(yggdrasil.javaagent_arg(jar, api_root))

    if log4j_line:
        cmd.append(_expand(log4j_line, ctx))
    if extra_jvm.strip():
        import shlex
        cmd += shlex.split(extra_jvm)

    cmd.append(data.get("mainClass", "net.minecraft.client.main.Main"))

    if is_modern:
        for a in data["arguments"].get("game", []):
            if isinstance(a, str):
                cmd.append(_expand(a, ctx))
            elif isinstance(a, dict) and rule_allows(a.get("rules")):
                v = a.get("value")
                vals = v if isinstance(v, list) else [v]
                for x in vals:
                    if x:
                        cmd.append(_expand(x, ctx))
    else:
        import shlex
        legacy = data.get("minecraftArguments", "")
        cmd += [_expand(x, ctx) for x in shlex.split(legacy)]

    # 联机：直连指定服务器
    if server:
        cmd += ["--server", server, "--port", str(server_port or 25565)]

    return cmd, config.game_dir()
