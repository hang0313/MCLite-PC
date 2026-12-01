"""启动自检：启动器一打开就查关键文件，缺了/坏了自动补。

和手机版 SelfCheck 是同一套产品逻辑，只是 PC 没有「运行环境」「存储授权」
这两步。检查顺序也是修复顺序：

  1. Java 运行时：当前版本要的 Java 没装就自动下载（AutoDL / Mojang / Adoptium）
  2. 版本文件：client jar / 依赖库 / 资源索引缺哪个补哪个（先快补，几百 MB
     的贴图音效不挡启动）
  3. 贴图音效：不挡启动，修完上面两步再后台慢慢补（可关）
  4. 账号：只提示，不替用户建号

state() 要快：只看磁盘和内存缓存，不联网等清单；run() 才做真下载。
"""

from __future__ import annotations

from . import auth, config, java, mojang

# 贴图音效这种「不挡启动」的东西要不要自动补，设置里可以关掉
DEFAULT_AUTO_ASSETS = True


# ---------------------------------------------------------------- 目标版本

def _pick_target(installed: list[dict]) -> str:
    """优先上次启动的版本，否则取已安装列表里最新的那个。"""
    ids = [v.get("id", "") for v in installed if v.get("id")]
    if not ids:
        return ""
    last = str(config.load().get("last_version") or "").strip()
    if last and last in ids:
        return last
    return ids[0]


def _need_major(vid: str) -> int:
    if not vid:
        return 21
    try:
        return int(java.needed_for(vid))
    except Exception:  # noqa: BLE001
        return java.required_major(vid)


def _java_ready(need: int, js: list[dict] | None = None) -> bool:
    majors = [int(j.get("major") or 0) for j in (js if js is not None else java.detect())]
    if need <= 8:
        return need in majors
    return any(m >= need for m in majors)


# ---------------------------------------------------------------- 快速状态

def state() -> dict:
    installed = mojang.installed_versions()
    target = _pick_target(installed)
    need = _need_major(target)
    js = java.detect()
    game = mojang.version_report(target) if target else {}

    rep = {
        "ok": True,
        # PC 没有这两件事，但前端和手机版共用一套渲染，字段照给
        "storageOk": True,
        "runtimeReady": True,
        "java": {
            "needed": need,
            "ready": _java_ready(need, js),
            "available": [int(j.get("major") or 0) for j in js],
        },
        "game": {
            "installed": len(installed),
            "targetVersion": target,
            "ready": bool(game.get("complete")),
            "hasJson": bool(game.get("has_json")),
            "jar": bool(game.get("jar")),
            "libsMissing": int(game.get("libs_missing") or 0),
            "index": bool(game.get("index")),
            "assetsMissing": int(game.get("assets_missing") or 0),
            "needBytes": int(game.get("need_bytes") or 0),
            "missing": list(game.get("missing") or [])[:6],
        },
        "targetVersion": target,
        "accountCount": len(auth.list_accounts()),
        "autoSelfCheck": bool(config.load().get("auto_selfcheck", True)),
        "autoAssets": _auto_assets(),
    }
    rep["needRun"] = bool(target) and (
        not rep["java"]["ready"]
        or not rep["game"]["ready"]
        or (rep["game"]["assetsMissing"] > 0 and _auto_assets())
    )
    return rep


def _auto_assets() -> bool:
    try:
        return bool(config.load().get("auto_assets", DEFAULT_AUTO_ASSETS))
    except Exception:  # noqa: BLE001
        return DEFAULT_AUTO_ASSETS


# ---------------------------------------------------------------- 执行修复

def run(emit) -> dict:
    """后台任务入口。emit 是 launcher.run_install 用的同一个事件函数。"""
    def log(msg: str, level: str = ""):
        ev = {"kind": "log", "message": msg}
        if level:
            ev["level"] = level
        emit(ev)

    def progress(stage: str, done: int, total: int):
        emit({"kind": "progress", "stage": stage, "done": done, "total": total,
              "percent": (done / total * 100) if total else 0})

    installed = mojang.installed_versions()
    target = _pick_target(installed)
    result = {
        "storageOk": True,
        "runtimeReady": True,
        "targetVersion": target,
        "javaMajor": _need_major(target),
        "javaReady": False,
        "gameReady": False,
        "assetsFilled": 0,
        "accountCount": len(auth.list_accounts()),
    }

    if not target:
        log("还没有安装任何 Java 版，自检只做检查，不替你下载整套游戏")
        log("到「下载」页装一个版本，之后每次启动都会自动检查并补齐")
        result["summary"] = "未安装任何版本"
        result["needInstall"] = True
        return result

    need = _need_major(target)
    result["javaMajor"] = need
    log(f"目标版本：{target}")

    # ---------- 1. Java ----------
    if _java_ready(need):
        result["javaReady"] = True
        log(f"Java {need}：已安装")
    elif not config.load().get("auto_java", True):
        log(f"缺少 Java {need}，但设置里关掉了「自动下载 Java」", "warn")
    else:
        log(f"缺少 Java {need}，开始自动下载…")
        try:
            jp = java.ensure_java(
                target,
                on_progress=lambda d, t: progress("下载 Java", int(d), int(t)),
                on_log=lambda m: log(m),
            )
            result["javaPath"] = str(jp)
            result["javaReady"] = _java_ready(need)
            log(f"Java {need} 已就绪：{jp}")
        except Exception as e:  # noqa: BLE001
            log(f"Java {need} 自动下载失败：{e}", "warn")

    # ---------- 2. 版本文件 ----------
    rep = mojang.version_report(target)
    if rep.get("complete"):
        result["gameReady"] = True
        log(f"游戏文件：完整（{target}）")
    else:
        miss = "、".join(rep.get("missing") or []) or "未知"
        log(f"游戏文件不全（{miss}），开始补齐…")
        try:
            parent = ""
            try:
                parent = str((mojang.resolve(target) or {}).get("inheritsFrom") or "")
            except Exception:  # noqa: BLE001
                parent = ""
            if parent:
                pdir = config.versions_dir() / parent
                if not (pdir / f"{parent}.jar").exists():
                    log(f"先补齐父版本 {parent}")
                    mojang.Installer(parent, emit).run(fetch_assets=False)
            mojang.Installer(target, emit).run(fetch_assets=False)
            rep = mojang.version_report(target)
            result["gameReady"] = bool(rep.get("complete"))
            if result["gameReady"]:
                log("补齐完成")
            else:
                log("补齐结束但仍不完整（可再点一次「重新自检」）", "warn")
        except Exception as e:  # noqa: BLE001
            log(f"补齐失败：{e}", "warn")

    # ---------- 3. 贴图音效（不挡启动） ----------
    missing = int(rep.get("assets_missing") or 0)
    if missing <= 0:
        pass
    elif not _auto_assets():
        log(f"还缺 {missing} 个贴图/音效文件（设置里关了自动补齐，进游戏后也能玩）", "warn")
    elif not result["gameReady"]:
        log(f"游戏本体还没修好，贴图音效先跳过（差 {missing} 个）", "warn")
    else:
        log(f"补齐贴图音效（缺 {missing} 个，不影响启动，慢慢下）…")
        try:
            mojang.Installer(target, emit).run(fetch_assets=True)
            left = int(mojang.version_report(target).get("assets_missing") or 0)
            result["assetsFilled"] = max(missing - left, 0)
            log(f"贴图音效补齐完成（补了 {result['assetsFilled']} 个）"
                if left == 0 else f"贴图音效还差 {left} 个，下次启动继续")
        except Exception as e:  # noqa: BLE001
            log(f"贴图音效补齐中断：{e}", "warn")

    # ---------- 4. 账号 ----------
    accounts = result["accountCount"]
    if accounts == 0:
        log("还没有账号：启动前请到「账号」页加一个离线账号", "warn")

    result["summary"] = _summary(result)
    return result


def _summary(r: dict) -> str:
    parts = []
    parts.append(f"Java {r['javaMajor']} " + ("OK" if r["javaReady"] else "未就绪"))
    parts.append(f"游戏 {r['targetVersion']} " + ("OK" if r["gameReady"] else "未就绪"))
    if r.get("assetsFilled"):
        parts.append(f"补了 {r['assetsFilled']} 个资源")
    if r.get("accountCount", 0) == 0:
        parts.append("请添加账号")
    return " · ".join(parts)
