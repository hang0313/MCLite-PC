"""MCLite 急救中心：读崩溃日志，给出能直接点的修复动作。

不是把 latest.log 原样丢给用户，而是：
- 识别 OOM / Java 版本 / 重复模组 / Fabric API 缺失 / Mixin / 图形驱动 / 坏 jar
- 每个问题带一个「能直接执行」的 fix
- 恢复动作直接接世界时光机
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import backup, config, mods

TAIL = 600_000


def _read_tail(path: Path, limit: int = TAIL) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - limit))
            data = f.read()
        return data.decode("utf-8", "replace")
    except Exception:
        return ""


def _latest_log() -> tuple[Path | None, str]:
    game = config.game_dir()
    candidates: list[tuple[float, Path, str]] = []
    for p, kind in [
        (game / "logs" / "latest.log", "latest.log"),
        (game / "logs" / "debug.log", "debug.log"),
    ]:
        if p.is_file():
            candidates.append((p.stat().st_mtime, p, kind))
    crash_dir = game / "crash-reports"
    if crash_dir.is_dir():
        for p in crash_dir.glob("crash-*.txt"):
            if p.is_file():
                candidates.append((p.stat().st_mtime, p, "crash-report"))
    if not candidates:
        return None, ""
    candidates.sort(reverse=True)
    return candidates[0][1], candidates[0][2]


def _latest_memory() -> int:
    try:
        return int(config.load().get("memory") or 4096)
    except Exception:
        return 4096


def _duplicate_mods(items: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for m in items:
        if not m.get("enabled"):
            continue
        key = (m.get("id") or re.sub(r"[-_ ]?\d[\w.\-+]*$", "", str(m.get("name", "")))).lower()
        if not key:
            continue
        groups.setdefault(key, []).append(m)
    out = []
    for key, arr in groups.items():
        if len(arr) > 1:
            out.append({"key": key, "mods": arr})
    return out


def _snippet_around(text: str, needle: str, radius: int = 2) -> list[str]:
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        if needle and needle.lower() in line.lower():
            out.extend(lines[max(0, i - radius): min(len(lines), i + radius + 1)])
            if len(out) > 18:
                break
    return out[:18]


def scan(version: str = "") -> dict:
    log_path, kind = _latest_log()
    text = _read_tail(log_path) if log_path else ""
    lower = text.lower()
    mod_items = mods.scan(version or None)
    snaps = backup.list_snapshots().get("snapshots", [])
    latest_snap = snaps[0] if snaps else None
    mem = _latest_memory()

    issues: list[dict] = []

    def add(i: dict) -> None:
        if not any(x.get("id") == i.get("id") for x in issues):
            issues.append(i)

    restore_fix = ({"action": "restore", "value": latest_snap.get("id"), "label": "回到上一份存档快照"}
                   if latest_snap else None)

    if "outofmemoryerror" in lower or "java heap space" in lower:
        new_mem = min(16384, max(4096, mem * 2))
        add({
            "id": "oom", "severity": "error", "title": "内存不够，游戏被 Java 杀掉了",
            "detail": f"日志里有 OutOfMemoryError。当前分配 {mem} MB，建议先调到 {new_mem} MB；如果还炸，再检查模组是否吃内存。",
            "fix": {"action": "memory", "value": new_mem, "label": f"内存调到 {new_mem} MB"},
            "snippet": _snippet_around(text, "OutOfMemoryError"),
        })

    if "unsupportedclassversionerror" in lower or "java.lang.classformaterror" in lower:
        add({
            "id": "java_version", "severity": "error", "title": "Java 版本不对",
            "detail": "游戏或某个模组要求的 Java 版本和当前不一致。1.8.9 用 Java 8，1.17+ 用 Java 17/21；别拿 Java 21 去开 1.8.9。",
            "fix": None,
            "snippet": _snippet_around(text, "UnsupportedClassVersionError"),
        })

    dups = _duplicate_mods(mod_items)
    for d in dups[:3]:
        files = [m.get("file", "") for m in d["mods"]]
        add({
            "id": "duplicate_" + d["key"], "severity": "warning",
            "title": "同一个模组装了两份：" + d["key"],
            "detail": "重复模组很容易让 Mixin / 注册表炸掉。建议只保留一个版本，其余禁用。",
            "fix": {"action": "disable_many", "value": files[1:],
                    "label": "禁用多余的 " + str(len(files) - 1) + " 个"},
            "files": files,
        })

    if "net/fabricmc/api" in lower or "fabric-api" in lower and "noclassdeffounderror" in lower:
        add({
            "id": "fabric_api", "severity": "error", "title": "缺少 Fabric API",
            "detail": "日志显示模组在找 net.fabricmc.api，但 mods 目录里没有 Fabric API。去 Modrinth 下载对应游戏版本的 Fabric API 放进 mods。",
            "fix": {"action": "open_url", "value": "https://modrinth.com/mod/fabric-api",
                    "label": "打开 Fabric API 下载页"},
        })

    m = re.search(r"(?:Mod File|Suspected Mod|Mod File:)\s*[:\-]?\s*([^\r\n]+\.jar)", text, re.I)
    suspect = m.group(1).strip() if m else ""
    suspect_name = Path(suspect.replace("\\", "/")).name if suspect else ""
    if suspect_name and any(x in lower for x in ("mixin", "noclassdeffounderror", "nosuchmethoderror", "exception in thread")):
        add({
            "id": "suspect_mod", "severity": "error", "title": "疑似模组冲突：" + suspect_name,
            "detail": "崩溃堆栈指向这个模组。可以先禁用它再启动；如果游戏正常，再逐个排查它的依赖。",
            "fix": {"action": "disable", "value": suspect_name, "label": "禁用 " + suspect_name},
            "snippet": _snippet_around(text, suspect_name),
        })

    if "mixin" in lower and ("apply failed" in lower or "mixintransformererror" in lower or "mixin apply" in lower):
        if not any(i["id"] == "suspect_mod" for i in issues):
            add({
                "id": "mixin", "severity": "error", "title": "Mixin 注入失败",
                "detail": "通常是模组版本和游戏/加载器不匹配，或两个模组改了同一个类。先禁用最近加的模组，再检查 Forge/Fabric 版本。",
                "fix": None,
                "snippet": _snippet_around(text, "mixin"),
            })

    if "glfw error" in lower or "failed to create window" in lower or "opengl" in lower and "error" in lower:
        add({
            "id": "graphics", "severity": "warning", "title": "图形 / GLFW 初始化失败",
            "detail": "不一定是模组问题。更新显卡驱动；笔记本双显卡时强制用独显；或把渲染方式改成 OpenGL/软件渲染再试。",
            "fix": None,
            "snippet": _snippet_around(text, "GLFW"),
        })

    if ("zip end header not found" in lower or "invalid mod file" in lower
            or "not a valid mod file" in lower or "corrupt" in lower and "jar" in lower):
        add({
            "id": "corrupt_jar", "severity": "error", "title": "有模组 jar 损坏 / 下载不完整",
            "detail": "某个 .jar 不是完整的 zip。删掉最近下载的模组重新下载；或者用「启动自检」补齐版本文件。",
            "fix": {"action": "open_mods", "label": "打开 mods 目录"},
        })

    if not issues and text and any(x in lower for x in ("crash", "exception", "error")):
        add({
            "id": "generic_crash", "severity": "warning", "title": "游戏异常退出",
            "detail": "日志里有报错，但没有命中已知规则。可以先回到上一份存档快照，再禁用最近新增的模组。",
            "fix": restore_fix,
            "snippet": _snippet_around(text, "Exception"),
        })

    if issues and restore_fix and not any((i.get("fix") or {}).get("action") == "restore" for i in issues):
        issues.append({
            "id": "restore", "severity": "info", "title": "先保住存档",
            "detail": "不管是什么原因，先把世界回滚到上一份快照，再排查模组/Java，至少不会丢进度。",
            "fix": restore_fix,
            "snippet": [],
        })

    severity_rank = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda x: severity_rank.get(x.get("severity"), 9))
    report_lines = []
    if log_path:
        report_lines.append(f"日志：{log_path}")
    report_lines.append(f"版本：{version or '未指定'}")
    report_lines.append(f"内存：{mem} MB")
    report_lines.append(f"模组：{len(mod_items)} 个（启用 {sum(1 for m in mod_items if m.get('enabled'))}）")
    if latest_snap:
        report_lines.append(f"最近快照：{latest_snap.get('createdText')}  {latest_snap.get('id')}")
    for i in issues:
        report_lines.append(f"[{i['severity']}] {i['title']}：{i['detail']}")
    if text:
        report_lines.append("")
        report_lines.append("日志末尾：")
        report_lines.append("\n".join(text.splitlines()[-30:]))
    return {
        "ok": True,
        "source": kind,
        "logPath": str(log_path) if log_path else "",
        "logTime": time.strftime("%Y-%m-%d %H:%M", time.localtime(log_path.stat().st_mtime)) if log_path else "",
        "memory": mem,
        "mods": len(mod_items),
        "modsEnabled": sum(1 for m in mod_items if m.get("enabled")),
        "latestSnapshot": latest_snap,
        "issues": issues,
        "summary": ("发现 %d 个问题" % len(issues)) if issues else "没有发现明显的崩溃原因",
        "report": "\n".join(report_lines),
        "hasCrash": bool(text) and any(x in lower for x in ("crash", "exception", "error")),
    }
