"""Java 运行时探测与下载。"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import net
from .config import DATA

RUNTIMES = DATA / "runtimes"

# 各 MC 版本建议的 Java 主版本
def required_major(mc_version: str) -> int:
    """根据版本号推断所需 Java 主版本。

    规则：1.20.5+ / 1.21+ / 新编号(25.x、26.x…) → 21；1.18~1.20.4 → 17；更早 → 8。
    """
    v = mc_version.split("-")[0]
    parts = []
    for seg in v.split("."):
        m = re.match(r"^\d+", seg)
        if not m:
            break
        parts.append(int(m.group()))
    if not parts:
        return 21
    major, minor = parts[0], (parts[1] if len(parts) > 1 else 0)
    patch = parts[2] if len(parts) > 2 else 0
    # 新编号体系（25.x / 26.x 等，实际是 1.21 之后的版本）
    if major >= 2:
        return 21
    # 1.x 体系
    if minor > 20 or (minor == 20 and patch >= 5):
        return 21
    if minor >= 17:
        return 17
    return 8


def required_from_version_json(version_id: str) -> int | None:
    """从版本元数据中的 javaVersion 字段读取，最准确。"""
    try:
        from . import mojang
        vj = mojang.resolve(version_id)
        jv = vj.get("javaVersion") or {}
        m = jv.get("majorVersion")
        if m:
            return int(m)
        # 继承链上查找
        for v in vj.get("_chain", []):
            jv2 = mojang.version_json(v).get("javaVersion") or {}
            if jv2.get("majorVersion"):
                return int(jv2["majorVersion"])
    except Exception:
        pass
    return None


def needed_for(mc_version: str) -> int:
    """综合判断所需 Java 主版本。"""
    return required_from_version_json(mc_version) or required_major(mc_version)


def component_for(mc_version: str) -> str | None:
    """从版本元数据读取 Mojang 运行时组件名（如 java-runtime-epsilon）。"""
    try:
        from . import mojang
        vj = mojang.resolve(mc_version)
        comp = (vj.get("javaVersion") or {}).get("component")
        if comp:
            return comp
        for v in vj.get("_chain", []):
            comp = (mojang.version_json(v).get("javaVersion") or {}).get("component")
            if comp:
                return comp
    except Exception:
        pass
    return None


def _java_version_of(java_exe: Path) -> int | None:
    try:
        out = subprocess.run(
            [str(java_exe), "-XshowSettings:properties", "-version"],
            capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Java 在中文 Windows 上会混用 GBK/UTF-8，必须容错解码
        txt = ((out.stderr or b"").decode("utf-8", "replace")
               + (out.stdout or b"").decode("utf-8", "replace"))
        # java.specification.version 在 Java 8 上是 "1.8"，不处理会被认成 major 1
        m = re.search(r"java\.specification\.version\s*=\s*(\d+)(?:\.(\d+))?", txt)
        if m:
            major = int(m.group(1))
            if major == 1 and m.group(2):
                return int(m.group(2))
            return major
        m = re.search(r'version "(\d+)(?:\.(\d+))?', txt)
        if m:
            major = int(m.group(1))
            return 8 if major == 1 else major
    except Exception:
        return None
    return None


def _candidate_paths() -> list[Path]:
    out: list[Path] = []
    exe = "java.exe" if os.name == "nt" else "java"
    p = os.environ.get("JAVA_HOME")
    if p:
        out.append(Path(p) / "bin" / exe)
    which = shutil.which("java")
    if which:
        out.append(Path(which))
    for base in [
        Path("C:/Program Files/Java"),
        Path("C:/Program Files/Eclipse Adoptium"),
        Path("C:/Program Files/Microsoft"),
        Path("C:/Program Files/Zulu"),
        Path("C:/Program Files/BellSoft"),
        Path("C:/Program Files (x86)/Java"),
        Path.home() / ".jdks",
    ]:
        if base.exists():
            try:
                for d in sorted(base.iterdir(), reverse=True):
                    out.append(d / "bin" / exe)
                    out.append(d / "jre" / "bin" / exe)
            except OSError:
                pass
    if RUNTIMES.exists():
        try:
            for d in sorted(RUNTIMES.iterdir(), reverse=True):
                out.append(d / "bin" / exe)
                out.append(d / "jre" / "bin" / exe)
        except OSError:
            pass
    return out


_cache: list[dict] | None = None


def detect(refresh: bool = False) -> list[dict]:
    """返回 [{path, major, version}]，按 major 降序去重。"""
    global _cache
    if _cache is not None and not refresh:
        return _cache
    seen: set[str] = set()
    result: list[dict] = []
    for c in _candidate_paths():
        try:
            if not c.is_file():
                continue
            key = str(c.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            major = _java_version_of(c)
            if major:
                result.append({"path": str(c), "major": major,
                               "name": c.parent.parent.name})
        except OSError:
            continue
    result.sort(key=lambda x: x["major"], reverse=True)
    _cache = result
    return result


# ---------------- 下载 Java (Adoptium) ----------------

_ADOPTIUM_API = "https://api.adoptium.net/v3"


def fetch_releases(major: int = 21) -> list[dict]:
    url = (f"{_ADOPTIUM_API}/assets/latest/{major}/hotspot"
           "?architecture=x64&image_type=jre&os=windows&vendor=eclipse")
    try:
        data = net.get_json(url, timeout=20)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    out = []
    for k in ("binary", "release_name"):
        pass
    binary = data.get("binary") or {}
    pkg = binary.get("package") or {}
    link = pkg.get("link") or ""
    name = pkg.get("name") or f"Temurin-{major}.zip"
    if link:
        out.append({
            "major": major,
            "release": data.get("release_name", f"jre-{major}"),
            "url": link,
            "filename": name,
            "size": pkg.get("size", 0),
            "checksum": pkg.get("checksum", ""),
        })
    return out


def install(major: int, on_progress=None, on_log=None) -> Path:
    """下载并解压 JRE，返回 java.exe 路径。"""
    rels = fetch_releases(major)
    if not rels:
        raise RuntimeError(f"无法获取 Java {major} 下载地址（网络或镜像不可达）")
    rel = rels[0]
    RUNTIMES.mkdir(parents=True, exist_ok=True)
    zip_path = RUNTIMES / rel["filename"]
    if on_log:
        on_log(f"下载 Java {major}: {rel['release']}")
    net.download(rel["url"], zip_path, size=int(rel.get("size") or 0))
    target = RUNTIMES / f"jre-{major}"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    if on_log:
        on_log("解压中…")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        root = names[0].split("/")[0] if names else ""
        z.extractall(target)
    src = target / root if root and (target / root).is_dir() else target
    for child in list(src.iterdir()):
        shutil.move(str(child), str(target / child.name))
    if src != target and src.exists():
        shutil.rmtree(src, ignore_errors=True)
    try:
        zip_path.unlink()
    except OSError:
        pass
    exe = target / "bin" / ("java.exe" if os.name == "nt" else "java")
    if not exe.exists():
        raise RuntimeError("解压后未找到 java 可执行文件")
    detect(refresh=True)
    if on_log:
        on_log(f"Java {major} 安装完成: {exe}")
    return exe


# ---------------- Mojang 官方运行时 ----------------

MOJANG_RUNTIME_MANIFEST = (
    "https://launchermeta.mojang.com/v1/products/"
    "java-runtime/2ec0cc96c44e5a76b9c8b7c39df7210883d12871/all.json"
)

# major -> Mojang runtime 组件名（按优先级）
_COMPONENTS = {
    8: ["jre-legacy", "java-runtime-alpha"],
    17: ["java-runtime-beta"],
    21: ["java-runtime-gamma", "java-runtime-delta"],
}


def _platform_key() -> str:
    if os.name == "nt":
        return "windows-x64" if platform.machine().lower() in ("x86_64", "amd64", "x64") else "windows-x86"
    if platform.system().lower() == "darwin":
        return "osx-arm64" if platform.machine().lower() == "arm64" else "osx-x64"
    return "linux-x64"


def _walk_runtime_files(files: dict, prefix: str = "") -> list[tuple[str, dict]]:
    """递归展开 Mojang runtime manifest 的文件表，返回 (相对路径, file节点)。"""
    out = []
    for name, node in (files or {}).items():
        if not isinstance(node, dict):
            continue
        typ = node.get("type")
        if typ == "directory":
            out += _walk_runtime_files(node.get("files") or {}, prefix + name + "/")
        elif typ == "file":
            out.append((prefix + name, node))
    return out


def install_mojang(major: int, on_progress=None, on_log=None, component: str | None = None) -> Path:
    """用 Mojang 官方 JRE 运行时安装（PCL/HMCL 同款来源）。"""
    pk = _platform_key()
    log = on_log or (lambda m: None)
    log(f"获取 Mojang 官方 Java {major} 运行时清单…")
    all_data = net.get_json(MOJANG_RUNTIME_MANIFEST, timeout=30)
    plat_data = all_data.get(pk) or {}
    entry = None
    candidates = ([component] if component else []) + _COMPONENTS.get(major, [])
    for comp in candidates:
        arr = plat_data.get(comp) or []
        if arr:
            entry = arr[0]
            break
    if not entry:
        raise RuntimeError(f"Mojang 未提供当前平台 {pk} 的 Java {major} 运行时")
    mani_url = (entry.get("manifest") or {}).get("url")
    if not mani_url:
        raise RuntimeError("运行时清单缺少下载地址")
    mani = net.get_json(mani_url, timeout=30)
    files = _walk_runtime_files(mani.get("files") or {})
    # 只下载当前平台目录 + 根目录共享文件
    tasks = []
    for rel, node in files:
        if rel.startswith(("windows-x64/", "windows-x86/", "osx-", "linux-")) and not rel.startswith(pk + "/"):
            continue
        raw = ((node.get("downloads") or {}).get("raw") or {})
        if not raw.get("url"):
            continue
        target = RUNTIMES / f"java-{major}" / rel
        tasks.append({"url": raw["url"], "path": str(target), "sha1": raw.get("sha1")})

    log(f"下载 Java {major} 运行时文件 {len(tasks)} 个…")
    if not tasks:
        raise RuntimeError("运行时文件表为空")

    def on_prog(done, total):
        if on_progress:
            on_progress(done, total)

    ok, errs = net.download_batch(tasks, workers=24, on_progress=on_prog)
    if errs:
        raise RuntimeError(f"{len(errs)} 个运行时文件下载失败：{errs[0]}")

    # 处理可执行权限（非 Windows）
    if os.name != "nt":
        for rel, node in files:
            if node.get("executable"):
                p = RUNTIMES / f"java-{major}" / rel
                if p.exists():
                    p.chmod(0o755)

    exe = RUNTIMES / f"java-{major}" / "bin" / ("java.exe" if os.name == "nt" else "java")
    if not exe.exists():
        # 有些版本在 windows-x64/ 子目录下
        alt = RUNTIMES / f"java-{major}" / pk / "bin" / ("java.exe" if os.name == "nt" else "java")
        if alt.exists():
            exe = alt
        else:
            raise RuntimeError("运行时解压后未找到 java 可执行文件")
    detect(refresh=True)
    log(f"Java {major} 自动安装完成：{exe}")
    return exe


def ensure_java(mc_version: str, preferred: str = "", on_progress=None, on_log=None) -> str:
    """确保有可运行该版本的 Java；没有则自动下载，返回 java 路径。"""
    need = needed_for(mc_version)
    have = pick_for(mc_version, preferred)
    if have:
        majors = [j["major"] for j in detect()]
        # 精确匹配优先；新版 MC 组件指定版本时，低于需求的旧 Java 不能凑合
        if need <= 8 and need in majors:
            return have
        if need > 8 and any(m >= need for m in majors):
            return have
        if need == 8 and majors and min(majors) == 8:
            return have
    log = on_log or (lambda m: None)
    log(f"未找到匹配的 Java {need}，正在自动下载…")
    comp = component_for(mc_version)
    try:
        p = str(install_mojang(need, on_progress=on_progress, on_log=log, component=comp))
    except Exception as e:  # noqa: BLE001
        log(f"Mojang 运行时下载失败（{e}），尝试 Adoptium…")
        p = str(install(need, on_progress=on_progress, on_log=log))
    # 新装的运行时在 RUNTIMES 目录，缓存不清掉下次还会说「没有 Java」
    global _cache
    _cache = None
    return p


def pick_for(mc_version: str, preferred: str = "") -> str | None:
    """挑选一个合适的 java 路径。

    以版本元数据里的 javaVersion 为准：26.x 要 Java 25，硬编码表只认到 21，
    真拿 21 去启动会 UnsupportedClassVersionError。
    """
    if preferred and Path(preferred).is_file():
        return preferred
    try:
        need = needed_for(mc_version)
    except Exception:  # noqa: BLE001
        need = required_major(mc_version)
    js = detect()
    if not js:
        return None
    exact = [j for j in js if j["major"] == need]
    if exact:
        return exact[0]["path"]
    newer = [j for j in js if j["major"] > need]
    if newer:
        return newer[-1]["path"]  # 最接近的更高版本
    return js[0]["path"]
