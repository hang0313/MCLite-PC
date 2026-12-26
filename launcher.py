"""MCLite 启动器 —— 主程序（零第三方依赖）。

启动: python launcher.py
"""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid as uuidlib
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import (auth, backup, bedrock, bedrock_game, bedrock_mods, clipboard, config, convert, dev, doctor, feedback, recipe,  # noqa: E402
                  crossplay, java, lan, modpack, mods, mojang, selfcheck, serversync, tasks,
                  terracotta, wan, yggdrasil)

HOST = "127.0.0.1"
PORT = int(os.environ.get("MCLITE_PORT", "8722"))
WEB = config.WEB
APP_VERSION = "1.5.0.3"

# 内存中的临时下载件（转换结果）
_DOWNLOADS: dict[str, tuple[bytes, str, float]] = {}
_DL_LOCK = threading.Lock()
_UPDATE_CACHE: dict = {"at": 0.0, "data": None}

# 进程注册表
_PROCS: list[subprocess.Popen] = []


def _keep_download(data: bytes, filename: str) -> str:
    token = uuidlib.uuid4().hex
    with _DL_LOCK:
        now = time.time()
        for k, (_, _, t) in list(_DOWNLOADS.items()):
            if now - t > 3600:
                _DOWNLOADS.pop(k, None)
        _DOWNLOADS[token] = (data, filename, now)
    return token


class ApiError(Exception):
    pass


# ============================================================
#  业务处理
# ============================================================

def api_status(q: dict) -> dict:
    cfg = config.load()
    js = java.detect()
    vers = mojang.installed_versions()
    accts = auth.list_accounts()
    gd = config.game_dir()
    try:
        launch_count = int(cfg.get("launch_count") or 0)
    except Exception:
        launch_count = 0
    try:
        support_next = int(cfg.get("support_popup_next") or 10)
    except Exception:
        support_next = 10
    return {
        "ok": True,
        "version": APP_VERSION,
        "gameDir": str(gd),
        "systemMc": str(config.system_minecraft()),
        "systemMcExists": config.system_minecraft().exists(),
        "java": js,
        "javaOk": len(js) > 0,
        "versions": vers,
        "accounts": accts,
        "config": cfg,
        "played": _played_stats(vers),
        "launchCount": launch_count,
        "supportPopup": launch_count >= support_next,
        "supportNext": support_next,
    }


def _ver_tuple(s: str) -> tuple[int, ...]:
    m = re.search(r"(\d+(?:\.\d+)*)", s or "")
    if not m:
        return (0,)
    return tuple(int(x) for x in m.group(1).split("."))


def api_update(q: dict) -> dict:
    """检查 GitHub 最新 Release，和当前版本比较。"""
    now = time.time()
    cached = _UPDATE_CACHE.get("data")
    if cached is not None and now - float(_UPDATE_CACHE.get("at") or 0) < 600:
        return cached
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/hang0313/MCLite-PC/releases/latest",
            headers={
                "User-Agent": f"MCLite/{APP_VERSION}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        latest = str(rel.get("tag_name", "")).lstrip("vV")
        notes = str(rel.get("body", ""))
        page = str(rel.get("html_url") or
                   "https://github.com/hang0313/MCLite/releases/latest")
        download = page
        for a in rel.get("assets") or []:
            if str(a.get("name", "")).lower().endswith(".exe"):
                download = a.get("browser_download_url") or page
                break
        data = {
            "ok": True,
            "current": APP_VERSION,
            "latest": latest,
            "has_update": bool(latest) and _ver_tuple(latest) != _ver_tuple(APP_VERSION),
            "url": download,
            "page": page,
            "notes": notes[:4000],
            "channel": "pc",
        }
        _UPDATE_CACHE["at"] = now
        _UPDATE_CACHE["data"] = data
        return data
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "current": APP_VERSION}


def _played_stats(vers: list[dict]) -> list[dict]:
    out = list(vers)
    return out[:60]


# ---------------- 世界时光机 ----------------

def api_backup_list(q: dict) -> dict:
    return backup.list_snapshots()


def api_backup_create(q: dict) -> dict:
    return backup.create("manual", True)


def api_backup_restore(body: dict) -> dict:
    sid = str(body.get("id", "")).strip()
    if not sid:
        raise ApiError("缺少快照 id")
    try:
        return backup.restore(sid)
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"恢复失败：{e}")


def api_backup_delete(body: dict) -> dict:
    sid = str(body.get("id", "")).strip()
    if not sid:
        raise ApiError("缺少快照 id")
    try:
        return backup.delete(sid)
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"删除失败：{e}")


def api_backup_open(q: dict) -> dict:
    backup.open_dir()
    return {"ok": True}


# ---------------- 支持正版 / 赞助提示 ----------------

def api_support_seen(body: dict) -> dict:
    cfg = config.load()
    try:
        count = int(cfg.get("launch_count") or 0)
    except Exception:
        count = 0
    config.save({"support_popup_next": count + 10})
    return {"ok": True, "launchCount": count, "supportNext": count + 10}


# ---------------- 崩溃急救 ----------------

def api_doctor_scan(q: dict) -> dict:
    return doctor.scan(str(q.get("version", [""])[0]).strip())


def api_doctor_apply(body: dict) -> dict:
    action = str(body.get("action", "")).strip()
    version = str(body.get("version", "")).strip()
    value = body.get("value")
    if action == "memory":
        mem = max(1024, min(32768, int(value or 4096)))
        config.save({"memory": mem})
        return {"ok": True, "message": f"内存已调到 {mem} MB，下次启动生效",
                "memory": mem}
    if action == "restore":
        snaps = backup.list_snapshots().get("snapshots", [])
        sid = str(value or (snaps[0]["id"] if snaps else ""))
        if not sid:
            raise ApiError("还没有可用的存档快照")
        return backup.restore(sid)
    if action in ("open_url", "open_mods", "open_log"):
        if action == "open_url":
            u = urllib.parse.urlparse(str(value or ""))
            if u.scheme not in ("http", "https") or not u.netloc:
                raise ApiError("只能打开 http/https 链接")
            webbrowser.open(u.geturl())
        elif action == "open_mods":
            d = config.mods_dir(version or None)
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            p = Path(str(value or "")).resolve()
            base = config.game_dir().resolve()
            if p.suffix.lower() != ".log" or (p != base and base not in p.parents):
                raise ApiError("只能打开游戏目录里的日志")
            if p.is_file():
                os.startfile(str(p))  # type: ignore[attr-defined]
        return {"ok": True}
    if action in ("disable", "disable_many"):
        names = value if isinstance(value, list) else [value]
        d = config.mods_dir(version or None)
        changed = []
        for name in names:
            name = os.path.basename(str(name or ""))
            if not name:
                continue
            p = d / name
            if not p.is_file():
                continue
            target = d / (name + ".disabled") if not name.endswith(".disabled") else p
            if target == p:
                continue
            try:
                p.replace(target)
                changed.append(name)
            except OSError as e:
                raise ApiError(f"禁用 {name} 失败：{e}")
        return {"ok": True, "message": f"已禁用 {len(changed)} 个模组", "changed": changed}
    raise ApiError(f"未知修复动作：{action}")


def api_doctor_export(body: dict) -> dict:
    report = str(body.get("report", ""))
    out_dir = config.DATA / "doctor"
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / time.strftime("MCLite-急救报告-%Y%m%d-%H%M%S.md")
    p.write_text(report or "暂无内容", encoding="utf-8")
    return {"ok": True, "path": str(p), "report": report}


# ---------------- 环境配方 ----------------

def api_env_export(q: dict) -> dict:
    vid = str(q.get("version", [""])[0]).strip()
    try:
        return recipe.export_env(vid)
    except Exception as e:  # noqa: BLE001
        raise ApiError(str(e))


def api_env_import(body: dict) -> dict:
    r = body.get("recipe")
    if not isinstance(r, dict):
        raise ApiError("配方格式不正确")
    try:
        return recipe.import_env(r, str(body.get("target", "")).strip())
    except Exception as e:  # noqa: BLE001
        raise ApiError(str(e))


def api_config(body: dict) -> dict:
    if body.get("useSystem"):
        config.save({"game_dir": str(config.system_minecraft())})
    elif "game_dir" in body:
        p = Path(body["game_dir"]).expanduser()
        config.save({"game_dir": str(p)})
    patch = {k: v for k, v in body.items() if k in config.DEFAULT_CONFIG}
    cfg = config.save(patch)
    config.ensure_dirs()
    return {"ok": True, "config": cfg, "status": api_status({})}


def api_versions(q: dict) -> dict:
    kind = q.get("type", ["release"])[0]
    refresh = bool(q.get("refresh"))
    try:
        data = mojang.manifest(refresh=refresh)
        return {"ok": True, "versions": mojang.list_versions(kind),
                "latest": data.get("latest", {})}
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"获取版本列表失败：{e}")


def api_java_list(q: dict) -> dict:
    return {"ok": True, "java": java.detect(refresh=True)}


def api_accounts_list(q: dict) -> dict:
    return {"ok": True, "accounts": auth.list_accounts(),
            "current": config.load().get("last_account", "")}


def api_account_offline(body: dict) -> dict:
    acc = auth.create_offline(body.get("name", ""))
    accts = auth.add_account(acc)
    config.save({"last_account": acc["id"]})
    return {"ok": True, "accounts": accts, "account": acc}


def api_login_start(body: dict) -> dict:
    d = auth.start_device_flow()
    _LOGIN_SESSIONS[d["device_code"]] = {"created": time.time(), **d}
    return {"ok": True, **d}


_LOGIN_SESSIONS: dict[str, dict] = {}


def api_login_poll(body: dict) -> dict:
    dc = body.get("device_code", "")
    if not dc:
        raise ApiError("缺少 device_code")
    r = auth.poll_device_flow(dc)
    if r["status"] == "pending":
        return {"ok": True, "status": "pending"}
    acc = auth.finish_login(r["tokens"])
    accts = auth.add_account(acc)
    config.save({"last_account": acc["id"]})
    return {"ok": True, "status": "ok", "account": {
        "id": acc["id"], "name": acc["name"], "uuid": acc["uuid"], "type": acc["type"]},
        "accounts": accts}


def api_account_remove(body: dict) -> dict:
    return {"ok": True, "accounts": auth.remove_account(body.get("id", ""))}


# ---------------- Yggdrasil 外置登录 ----------------

def api_ygg_install(emit) -> dict:
    """后台任务：下载 authlib-injector 组件。"""
    emit({"kind": "log", "message": "下载 authlib-injector 组件…"})
    p = yggdrasil.ensure_injector()
    emit({"kind": "log", "message": f"组件就绪：{p}"})
    return {"ok": True, "path": str(p)}


def api_ygg_status(q: dict) -> dict:
    jar = yggdrasil.injector_path()
    return {"ok": True, "installed": bool(jar), "path": str(jar) if jar else "",
            "default_server": yggdrasil.LITTLESKIN}


def api_ygg_profiles(body: dict) -> dict:
    """校验凭据并返回角色列表（不落库），供前端选择角色。"""
    result = yggdrasil.authenticate(
        body.get("server", ""), body.get("username", ""), body.get("password", ""))
    return {"ok": True, "profiles": result["profiles"],
            "default": result["selected"].get("id", ""),
            "api_root": result["api_root"]}


def api_ygg_login(body: dict) -> dict:
    server = body.get("server", "")
    username = body.get("username", "")
    password = body.get("password", "")
    result = yggdrasil.authenticate(server, username, password)
    profiles = result.get("profiles") or []
    # 若指定角色 id，校验是否属于该账号
    want = body.get("profile", "")
    profile = next((p for p in profiles if p["id"] == want), None) or result["selected"]
    if not profile:
        profile = profiles[0] if profiles else result["selected"]
    acc = auth.create_yggdrasil(result, profile)
    accs = auth.add_account(acc)
    config.save({"last_account": acc["id"]})
    return {"ok": True, "accounts": accs, "account": {
        "id": acc["id"], "name": acc["name"], "uuid": acc["uuid"],
        "type": acc["type"], "skin": acc.get("skin", "")}}


def api_account_select(body: dict) -> dict:
    config.save({"last_account": body.get("id", "")})
    return {"ok": True}


# ---------------- 联机（局域网 + Java/基岩互通） ----------------

def api_lan_info(q: dict) -> dict:
    ip = lan.primary_ip()
    return {
        "ok": True, "ip": ip, "ips": lan.local_ips(),
        "java_port": lan.JAVA_DEFAULT_PORT, "bedrock_port": lan.BEDROCK_DEFAULT_PORT,
        "java_addr": f"{ip}:{lan.JAVA_DEFAULT_PORT}",
        "bedrock_addr": f"{ip}:{lan.BEDROCK_DEFAULT_PORT}",
    }


def api_lan_scan(q: dict) -> dict:
    deep = str(q.get("deep", ["1"])[0]).lower() not in ("0", "false", "no")
    duration = float(q.get("duration", ["3"])[0] or 3)
    duration = max(1.0, min(duration, 8.0))
    return {"ok": True, **lan.scan(duration=duration, deep=deep)}


def api_version_check(q: dict) -> dict:
    """这个版本缺不缺文件——启动前问一次，缺什么、要下多少都告诉前端。"""
    vid = str(q.get("version", [""])[0]).strip()
    if not vid:
        raise ApiError("缺少 version")
    return {"ok": True, "report": mojang.version_report(vid)}


def api_mirror_site(q: dict) -> dict:
    try:
        from core import mirror_service
        st = mirror_service.status()
        url = st.get("url") or "http://127.0.0.1:8723"
    except Exception:
        url = config.load().get("mirror_url") or "http://127.0.0.1:8723"
    return {"ok": True, "url": url}


def api_mirror_use(data: dict) -> dict:
    url = str(data.get("url") or "").strip().rstrip("/")
    if not url:
        raise ApiError("镜像站地址为空")
    config.save({"mirror": "mclite", "mirror_url": url})
    return {"ok": True, "url": url}


def api_terracotta_status(q: dict) -> dict:
    return terracotta.status()


def api_terracotta_start(data: dict) -> dict:
    player = str(data.get("player") or "").strip()
    return terracotta.scanning(player)


def api_terracotta_join(data: dict) -> dict:
    room = str(data.get("room") or "").strip()
    if not room:
        raise ApiError("请填写陶瓦邀请码")
    player = str(data.get("player") or "").strip()
    return terracotta.guesting(room, player)


def api_terracotta_leave() -> dict:
    return terracotta.waiting()


def api_wan_info(q: dict) -> dict:
    """跨网络联机要用的本机情况：地址清单 + 公网 IP + 是不是 CGNAT。"""
    check = str(q.get("public", ["1"])[0]).lower() not in ("0", "false", "no")
    return {"ok": True, **wan.info(check_public=check)}


def api_wan_ports(q: dict) -> dict:
    raw = str(q.get("ports", ["19132,25565"])[0])
    ports = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ports.append(int(part))
    return {"ok": True, "ports": wan.listening(ports[:8])}


def api_wan_probe(q: dict) -> dict:
    host = str(q.get("host", [""])[0]).strip()
    try:
        port = int(str(q.get("port", ["19132"])[0]))
    except ValueError:
        raise ApiError("端口不是数字")
    kind = str(q.get("kind", [""])[0]).strip()
    # 结果单独放 result：probe 失败时它自己也带 ok:False，
    # 直接铺平会让前端的 api() 把「连不上」当成接口错误抛出来
    return {"ok": True, "result": wan.probe(host, port, kind)}


def api_wan_share(q: dict) -> dict:
    host = str(q.get("host", [""])[0]).strip()
    try:
        port = int(str(q.get("port", ["19132"])[0]))
    except ValueError:
        raise ApiError("端口不是数字")
    edition = str(q.get("edition", ["java"])[0])
    note = str(q.get("note", [""])[0])
    return {"ok": True, "text": wan.share_text(host, port, edition, note)}


def api_crossplay_status(q: dict) -> dict:
    return {"ok": True, **crossplay.status()}


def api_crossplay_prepare(version: str, emit) -> dict:
    """后台任务：提前下载服务端与 Geyser 组件。"""

    def e(ev):
        if ev.get("kind") == "log":
            emit({"kind": "log", "message": ev.get("message", "")})

    return crossplay.prepare(version, e)


def api_crossplay_start(body: dict) -> dict:
    version = body.get("version", "")
    if not version:
        raise ApiError("请选择用于开房间的版本")
    memory = int(body.get("memory") or 2048)
    memory = max(1024, min(memory, 16384))
    java_port = int(body.get("javaPort") or lan.JAVA_DEFAULT_PORT)
    bedrock_port = int(body.get("bedrockPort") or lan.BEDROCK_DEFAULT_PORT)
    for p in (java_port, bedrock_port):
        if not (1 <= p <= 65535):
            raise ApiError("端口必须在 1-65535 之间")
    r = crossplay.start(version, memory, java_port, bedrock_port,
                        bool(body.get("eula")))
    if not r.get("ok"):
        raise ApiError(r.get("error", "启动失败"))
    return {"ok": True, "status": r["status"]}


def api_crossplay_stop(body: dict) -> dict:
    return {"ok": True, **crossplay.stop()}


def api_crossplay_share(q: dict) -> dict:
    st = crossplay.status()
    return {"ok": True, "text": crossplay.share_text(st.get("version", "")), "status": st}


def _last_version_id() -> str:
    return config.load().get("last_version", "") or ""
def api_account_skin(body: dict) -> dict:
    """设置/清除账号自定义皮肤。source 为空表示清除。"""
    acc_id = body.get("id", "")
    source = (body.get("source") or "").strip()
    if not acc_id:
        raise ApiError("缺少账号 ID")
    if not source:
        r = auth.clear_account_skin(acc_id)
        return {"ok": True, "cleared": True, **r}
    r = auth.set_account_skin(acc_id, source)
    return {"ok": True, **r}


def api_mojang_versions(q: dict) -> dict:
    return api_versions(q)


# ---------------- 安装 ----------------

def run_install(version_id: str, emit, also_fabric: str | None = None, quick: bool = False):
    # 解决继承依赖
    try:
        data = mojang.resolve(version_id)
        parent = data.get("inheritsFrom")
        if parent:
            pdir = config.versions_dir() / parent
            if not (pdir / f"{parent}.jar").exists():
                emit({"kind": "log", "message": f"先安装父版本 {parent}"})
                mojang.Installer(parent, emit).run(fetch_assets=not quick)
    except Exception as e:  # noqa: BLE001
        emit({"kind": "log", "level": "error", "message": f"依赖检查失败：{e}"})

    res = mojang.Installer(version_id, emit).run(fetch_assets=not quick)

    # 自动下载该版本所需的 Java（可通过设置关闭）
    if config.load().get("auto_java", True):
        try:
            need = java.needed_for(version_id)
            jp = java.ensure_java(
                version_id,
                on_progress=lambda d, t: emit({"kind": "progress", "stage": "java",
                                               "done": d, "total": t,
                                               "percent": d / t * 100 if t else 0}),
                on_log=lambda m: emit({"kind": "log", "message": m}),
            )
            emit({"kind": "log", "message": f"Java {need} 已就绪: {jp}"})
            res["java"] = jp
        except Exception as e:  # noqa: BLE001
            emit({"kind": "log", "level": "warn",
                  "message": f"Java 自动下载失败：{e}（游戏仍可手动安装 Java 后启动）"})

    if also_fabric:
        loaders = mods.fabric_loaders(version_id)
        lv = next((l["version"] for l in loaders if l["stable"]), None) or (
            loaders[0]["version"] if loaders else None)
        if lv:
            f = mods.install_fabric(version_id, lv, emit)
            emit({"kind": "log", "message": f"Fabric 已就绪: {f['version']}"})
            res["fabric"] = f["version"]
        else:
            emit({"kind": "log", "level": "warn", "message": "未找到适配的 Fabric 版本"})
    return res


def api_fabric_install(version_id: str, emit):
    loaders = mods.fabric_loaders(version_id)
    if not loaders:
        raise ApiError("该版本没有可用的 Fabric 加载器")
    lv = next((l["version"] for l in loaders if l["stable"]), loaders[0]["version"])
    emit({"kind": "log", "message": f"安装 Fabric {lv} for {version_id}"})
    return mods.install_fabric(version_id, lv, emit)


# ---------------- 启动 ----------------

def api_launch(body: dict, emit):
    vid = body.get("version")
    acc_id = body.get("account") or config.load().get("last_account")
    if not vid:
        raise ApiError("未选择版本")
    if not acc_id:
        raise ApiError("请先选择一个账号")
    acc = auth.get_account(acc_id)
    if not acc:
        raise ApiError("账号不存在，请重新选择")

    cfg = config.load()
    emit({"kind": "log", "message": "校验账号令牌…"})
    acc = auth.ensure_valid(acc)
    auth.update_account(acc)

    emit({"kind": "log", "message": "选择 Java 运行时…"})
    jpath = java.pick_for(vid, cfg.get("java_path", ""))
    # 一定要过一遍 ensure_java：它会判断「有这个 Java 但版本不对」的情况
    # （1.8.9 只认 Java 8，拿 21 去启动会直接崩）
    if cfg.get("auto_java", True):
        try:
            jpath = java.ensure_java(
                vid, cfg.get("java_path", ""),
                on_progress=lambda d, t: emit({"kind": "progress", "stage": "java",
                                               "done": d, "total": t,
                                               "percent": d / t * 100 if t else 0}),
                on_log=lambda m: emit({"kind": "log", "message": m}),
            )
        except Exception as e:  # noqa: BLE001
            raise ApiError(f"Java {java.needed_for(vid)} 自动下载失败：{e}")
    if not jpath:
        need = java.needed_for(vid)
        raise ApiError(f"未检测到 Java {need}，请到「设置」中安装，或开启自动下载。")
    emit({"kind": "log", "message": f"Java: {jpath}"})

    # 外置登录：确保 authlib-injector 组件就绪
    if acc.get("type") == "yggdrasil" and not yggdrasil.injector_path():
        emit({"kind": "log", "message": "首次外置登录，正在下载 authlib-injector 组件…"})
        try:
            yggdrasil.ensure_injector()
        except Exception as e:  # noqa: BLE001
            raise ApiError(f"外置登录组件下载失败：{e}")

    mem = int(body.get("memory") or cfg.get("memory") or 4096)
    emit({"kind": "log", "message": f"组装启动参数（{mem} MB 内存）…"})
    cmd, cwd = mojang.build_command(vid, acc, jpath, mem,
                                   body.get("jvmArgs", cfg.get("jvm_args", "")),
                                   int(body.get("width") or 0), int(body.get("height") or 0),
                                   str(body.get("server") or ""),
                                   int(body.get("serverPort") or 0))
    emit({"kind": "log", "message": "命令: " + " ".join(cmd[:4]) + " … (共 %d 参数)" % len(cmd)})

    # 世界时光机：启动前自动留档（世界没变化时指纹会跳过）
    try:
        b = backup.auto_before_launch()
        if b.get("skipped"):
            if b.get("reason") == "存档没有变化":
                emit({"kind": "log", "message": "世界时光机：存档没有变化，跳过重复快照"})
        else:
            names = "、".join(b.get("snapshot", {}).get("worlds", [])) or "存档"
            emit({"kind": "log", "message": f"世界时光机：已为 {names} 留档"})
    except Exception as e:  # noqa: BLE001
        emit({"kind": "log", "message": f"世界时光机：本次快照失败，已跳过（{e}）"})

    config.mods_dir(vid).mkdir(parents=True, exist_ok=True)
    if cfg.get("sync_auto") and str(cfg.get("sync_url") or "").strip():
        emit({"kind": "log", "message": "服务器模组同步：检查更新…"})
        try:
            sr = serversync.sync_from_url(vid, str(cfg.get("sync_url") or ""))
            emit({"kind": "log", "message": f"服务器模组同步：新增 {sr.get('added', 0)} / 更新 {sr.get('updated', 0)} / 移除 {sr.get('removed', 0)}"})
        except Exception as e:  # noqa: BLE001
            emit({"kind": "log", "level": "warn", "message": f"服务器模组同步失败，继续启动：{e}"})
    cwd.mkdir(parents=True, exist_ok=True)
    emit({"kind": "launching", "message": "正在启动 Minecraft…"})

    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.PIPE, creationflags=flags,
        encoding="utf-8", errors="replace", bufsize=1,
    )
    _PROCS.append(proc)
    try:
        count = int(config.load().get("launch_count") or 0) + 1
        config.save({"launch_count": count})
    except Exception:
        pass
    emit({"kind": "started", "pid": proc.pid})

    q: queue.Queue = queue.Queue()

    def reader():
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                q.put(line.rstrip())
        except Exception:
            pass
        q.put(None)

    threading.Thread(target=reader, daemon=True).start()

    deadline = time.time() + 3
    while True:
        try:
            line = q.get(timeout=0.5)
        except queue.Empty:
            if time.time() > deadline and proc.poll() is not None:
                break
            if time.time() > deadline + 600:
                break
            continue
        if line is None:
            break
        emit({"kind": "game-log", "line": line})
        deadline = time.time()

    rc = proc.wait()
    emit({"kind": "exit", "code": rc,
          "message": "游戏已退出" if rc == 0 else f"游戏异常退出 (code {rc})"})
    try:
        _PROCS.remove(proc)
    except ValueError:
        pass


# ---------------- 模组 ----------------

def api_mods_list(q: dict) -> dict:
    vid = q.get("version", [""])[0]
    items = mods.scan(vid or None)
    return {"ok": True, "mods": items, "dir": str(config.mods_dir(vid or None))}


def api_mods_updates(q: dict) -> dict:
    vid = q.get("version", [""])[0]
    return {"ok": True, **mods.check_updates(vid)}


def api_mods_update_all(body: dict) -> dict:
    return {"ok": True, **mods.update_all(body.get("version", ""))}


def api_mods_health(q: dict) -> dict:
    vid = q.get("version", [""])[0]
    return {"ok": True, **mods.health(vid)}


def api_clipboard(body: dict) -> dict:
    text = body.get("text", "")
    ok = clipboard.set_text(text)
    return {"ok": bool(ok), "error": "" if ok else "系统剪贴板被占用"}


def api_mods_toggle(body: dict) -> dict:
    return {"ok": True, **mods.toggle(body.get("version", ""), body.get("file", ""))}


def api_mods_delete(body: dict) -> dict:
    mods.delete(body.get("version", ""), body.get("file", ""))
    return {"ok": True}


# ---------------- 整合包 ----------------

def api_modpack_search(q: dict) -> dict:
    return {"ok": True, **modpack.search(
        q.get("q", [""])[0],
        int(q.get("limit", ["20"])[0]),
    )}


def api_modpack_versions(q: dict) -> dict:
    slug = q.get("slug", [""])[0]
    if not slug:
        raise ApiError("缺少 slug")
    return {"ok": True, "versions": modpack.versions(slug)}


def api_modpack_installed() -> dict:
    return {"ok": True, "packs": modpack.installed()}


def api_modpack_open(q: dict | None = None) -> dict:
    slug = (q or {}).get("slug", [""])[0]
    if (q or {}).get("custom"):
        d = modpack.custom_dir()
    else:
        d = modpack.pack_dir(slug) if slug else modpack.modpacks_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(d)])
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"无法打开目录: {e}")
    return {"ok": True, "dir": str(d)}


def api_modpack_custom_build(body: dict) -> dict:
    meta = modpack.build_custom(
        body.get("version", ""), body.get("name", "自定义整合包"),
        body.get("pack_version", "1.0.0"), body.get("author", ""),
        body.get("description", ""), body.get("mods") or [],
        bool(body.get("include_config", True)), bool(body.get("include_options", True)),
        str(body.get("format", "zip")),
        bool(body.get("include_resourcepacks", True)),
        bool(body.get("include_shaderpacks", True)),
        bool(body.get("include_saves", False)),
        bool(body.get("include_game", True)))
    return {"ok": True, "pack": meta}


def api_modpack_import(raw: bytes, filename: str) -> dict:
    if not raw:
        raise ApiError("没有收到文件")
    tmpdir = modpack.custom_dir()
    tmpdir.mkdir(parents=True, exist_ok=True)
    tmp = tmpdir / f".import-{uuidlib.uuid4().hex}.mrpack"
    try:
        tmp.write_bytes(raw)
        meta = modpack.import_pack(tmp, Path(filename).stem)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return {"ok": True, "pack": meta}


def api_modpack_install(body: dict, emit) -> dict:
    vid = body.get("version", "")
    slug = body.get("slug", "")
    if not vid or not slug:
        raise ApiError("缺少 version 或 slug")
    meta = modpack.install(vid, slug, emit, title=body.get("name") or "")
    return {"ok": True, "pack": meta}


def api_dev_projects() -> dict:
    return {"ok": True, "projects": dev.list_projects()}


def api_dev_create(body: dict) -> dict:
    meta = dev.create_project(body.get("kind", ""), body.get("name", ""),
                              body.get("id", ""), body.get("mc", "1.21.4"),
                              body.get("author", "MCLite"), body.get("version", "1.0.0"))
    return {"ok": True, "project": meta}


def api_dev_files(q: dict) -> dict:
    return {"ok": True, **dev.list_files(q.get("project", [""])[0])}


def api_dev_file(q: dict) -> dict:
    return {"ok": True, "text": dev.read_file(q.get("project", [""])[0], q.get("path", [""])[0])}


def api_dev_save(body: dict) -> dict:
    dev.save_file(body.get("project", ""), body.get("path", ""), body.get("text", ""))
    return {"ok": True}


def api_dev_delete(body: dict) -> dict:
    dev.delete_file(body.get("project", ""), body.get("path", ""))
    return {"ok": True}


def api_dev_build(body: dict) -> dict:
    return dev.build_project(body.get("project", ""))


def api_dev_install(body: dict) -> dict:
    return dev.install_artifact(body.get("project", ""), body.get("version", ""))


def api_dev_open(q: dict) -> dict:
    d = dev._project_dir(q.get("project", [""])[0])
    if not d.exists():
        raise ApiError("项目不存在")
    try:
        if os.name == "nt":
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(d)])
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"无法打开目录: {e}")
    return {"ok": True, "dir": str(d)}


def api_sync_export(body: dict) -> dict:
    return serversync.export_sync(body.get("version", ""))


def api_feedback(body: dict) -> dict:
    return feedback.send(body)


def api_sync_now(body: dict) -> dict:
    return serversync.sync_from_url(body.get("version", ""), body.get("url", ""))


def api_sync_open() -> dict:
    d = config.game_dir() / "server-sync"
    d.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(d)])
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"无法打开目录: {e}")
    return {"ok": True, "dir": str(d)}


def api_mods_search(q: dict) -> dict:
    return {"ok": True, **mods.search(
        q.get("q", [""])[0],
        q.get("loader", ["fabric"])[0],
        q.get("mc", [""])[0],
        int(q.get("limit", ["20"])[0]),
        int(q.get("offset", ["0"])[0]),
        q.get("sort", ["relevance"])[0],
    )}


def api_mods_versions(q: dict) -> dict:
    return {"ok": True, "versions": mods.project_versions(
        q.get("project", [""])[0], q.get("loader", ["fabric"])[0], q.get("mc", [""])[0])}


def api_mc_versions(q: dict) -> dict:
    return {"ok": True, "versions": mods.all_mc_versions()}


def api_mods_install(body: dict) -> dict:
    target = str(body.get("version") or "").strip()
    if not target:
        target = str(config.load().get("last_version") or "").strip()
    if not target:
        raise ApiError("先选择一个已安装的游戏版本，再安装模组")
    return {"ok": True, **mods.install_from_modrinth(
        target, body.get("project", ""), body.get("loader", "fabric"))}


def api_mods_icon(q: dict) -> bytes | None:
    path = q.get("path", [""])[0]
    entry = q.get("entry", [""])[0]
    if not path or not entry:
        return None
    return mods.icon_bytes(path, entry)


def api_mods_open(q: dict) -> dict:
    vid = q.get("version", [""])[0]
    d = config.mods_dir(vid or None)
    d.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(d))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(d)])
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"无法打开目录: {e}")
    return {"ok": True, "dir": str(d)}


# ---------------- 转换 ----------------

def converted_root() -> Path:
    p = config.DATA / "converted"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe_folder(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return (s[:60] or "converted")


def api_convert(data: bytes, filename: str, direction: str) -> dict:
    if len(data) < 100:
        raise ApiError("文件为空或损坏")
    if len(data) > 200 * 1024 * 1024:
        raise ApiError("文件超过 200 MB，请拆分后重试")
    low = filename.lower()
    if direction == "auto":
        direction = "java" if low.endswith((".jar", ".zip")) and not low.endswith(
            (".mcaddon", ".mcpack")) else "bedrock"

    if direction == "java":
        res = convert.java_to_bedrock(data, filename)
    else:
        res = convert.bedrock_to_java(data, filename)

    rep = res["report"]
    # 每个转换结果自动落到 data/converted/<模组名>/，一个模组一个文件夹。
    # 文件同时留一份在内存里给「下载」按钮，用户也可以直接打开文件夹拿走。
    base = ((rep.get("mod") or {}).get("name") or Path(filename).stem or "converted")
    folder = converted_root() / _safe_folder(str(base))
    try:
        if folder.exists():
            shutil.rmtree(folder)
    except OSError:
        pass
    folder.mkdir(parents=True, exist_ok=True)

    def save_one(name: str, blob: bytes) -> dict:
        target = folder / name
        target.write_bytes(blob)
        return {"name": name, "size": len(blob), "path": str(target)}

    primary = save_one(res["filename"], res["bytes"])
    token = _keep_download(res["bytes"], res["filename"])
    primary["token"] = token
    out = {"ok": True, "report": rep, "dir": str(folder), "files": [primary]}
    if res.get("extra"):
        extra = save_one(res["extra"]["filename"], res["extra"]["bytes"])
        t2 = _keep_download(res["extra"]["bytes"], res["extra"]["filename"])
        extra["token"] = t2
        out["files"].append(extra)
    return out


def api_convert_open(q: dict) -> dict:
    raw = str(q.get("dir", [""])[0]).strip()
    root = converted_root().resolve()
    target = Path(raw).resolve() if raw else root
    try:
        target.relative_to(root)
    except ValueError:
        raise ApiError("目录不在转换目录内")
    target.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"无法打开目录: {e}")
    return {"ok": True, "dir": str(target)}


# ---------------- 基岩版 ----------------

def api_bedrock_status(q: dict) -> dict:
    return {"ok": True, **bedrock.detect()}


def api_bedrock_addons(q: dict) -> dict:
    return {"ok": True, "addons": bedrock.list_addons()}


def api_bedrock_download(body: dict) -> dict:
    return {"ok": True, **bedrock.download(body.get("url", ""), body.get("name", ""))}


BEDROCK_BROWSER_SITES = [
    {"name": "CurseForge · Bedrock Addons", "url": "https://www.curseforge.com/minecraft-bedrock/addons",
     "note": "全球最大基岩版附加包库"},
    {"name": "MCPEDL", "url": "https://mcpedl.com/addons/",
     "note": "老牌基岩版模组站"},
    {"name": "mc-addons.com", "url": "https://mc-addons.com/mods/",
     "note": "基岩版附加包下载站"},
]


def api_bedrock_sites(q: dict) -> dict:
    return {"ok": True, "sites": BEDROCK_BROWSER_SITES}


# ---------------- 基岩版模组商店（站内搜索 + 下载） ----------------

def api_bedrock_mods_search(q: dict) -> dict:
    query = q.get("q", [""])[0]
    page = int(q.get("page", ["1"])[0] or 1)
    limit = int(q.get("limit", ["24"])[0] or 24)
    return {"ok": True, **bedrock_mods.search(query, page=page, limit=limit)}


def api_bedrock_mods_detail(q: dict) -> dict:
    mid = q.get("id", [""])[0]
    if not mid:
        raise ApiError("缺少模组 ID")
    return {"ok": True, "mod": bedrock_mods.detail(mid)}


def run_bedrock_mod_download(mod_id: str, emit) -> dict:
    emit({"kind": "log", "message": f"解析模组 {mod_id} 的下载信息…"})
    d = bedrock_mods.detail(mod_id)
    emit({"kind": "log", "message": f"下载 {d.get('name') or mod_id}（{d.get('size') or '未知大小'}）…"})
    res = bedrock_mods.download(mod_id)
    emit({"kind": "log", "message": f"已保存到 {res['path']}"})
    return res


def api_bedrock_game_status(q: dict) -> dict:
    """基岩版游戏本体下载环境状态。"""
    return {"ok": True, **bedrock_game.status()}


def run_bedrock_game_install(emit) -> dict:
    """后台任务：用 winget 安装基岩版游戏本体。"""
    return bedrock_game.install_via_winget(emit)


def run_bedrock_installer_download(emit) -> dict:
    """后台任务：下载官网安装器。"""
    return bedrock_game.download_installer(emit=emit)


def api_bedrock_import_downloads(body: dict) -> dict:
    return {"ok": True, "imported": bedrock.import_from_downloads(body.get("source", ""))}


def api_bedrock_save_converted(body: dict) -> dict:
    token = body.get("token", "")
    with _DL_LOCK:
        item = _DOWNLOADS.get(token)
    if not item:
        raise ApiError("转换结果已过期，请重新转换")
    data, name, _ = item
    return {"ok": True, **bedrock.save_bytes(name, data)}


# ============================================================
#  HTTP
# ============================================================

class Handler(BaseHTTPRequestHandler):
    server_version = "MCLite/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音
        pass

    # ---- 基础响应 ----
    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, data: bytes, ctype: str, extra: dict | None = None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _file(self, path: Path):
        if not path.exists() or not path.is_file():
            self._json({"ok": False, "error": "not found"}, 404)
            return
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".js":
            ctype = "text/javascript"
        if path.suffix in (".html", ".css", ".js", ".json", ".svg"):
            ctype += "; charset=utf-8"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ---- 流式 ----
    def _stream_open(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def _chunk(self, obj: dict):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
        self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    def _stream_close(self):
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _stream_run(self, fn):
        self._stream_open()
        try:
            fn(self._chunk)
            self._chunk({"kind": "done"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._chunk({"kind": "error", "message": str(e)})
            except Exception:
                pass
        finally:
            try:
                self._stream_close()
            except Exception:
                pass

    # ---- 解析 ----
    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return b""
        return self.rfile.read(n)

    def _json_body(self) -> dict:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ApiError("请求类型必须是 application/json")
        raw = self._body()
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("请求体不是合法 JSON")

    def _query(self) -> dict:
        parsed = urllib.parse.urlparse(self.path)
        return urllib.parse.parse_qs(parsed.query)

    # ---- 路由 ----
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = self._query()
        try:
            if path.startswith("/api/"):
                self._api_get(path, q)
                return
            # 静态
            rel = path.lstrip("/") or "index.html"
            target = (WEB / rel).resolve()
            web_root = WEB.resolve()
            if target != web_root and web_root not in target.parents:
                self._json({"ok": False, "error": "forbidden"}, 403)
                return
            if target.is_dir():
                target = target / "index.html"
            self._file(target)
        except ApiError as e:
            self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json({"ok": False, "error": str(e)}, 500)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = self._query()
        try:
            if path == "/api/install":
                body = self._json_body()
                vid = body.get("version")
                if not vid:
                    raise ApiError("未指定版本")
                with_fabric = bool(body.get("fabric"))
                quick = bool(body.get("quick"))
                title = vid + (" + Fabric" if with_fabric else "")
                same = tasks.manager.find_active("game", title)
                if same:  # 已经在下了，让前端跟着看同一个任务
                    self._json({"ok": True, "task_id": same.id, "joined": True})
                    return
                tid = tasks.manager.submit(
                    "game",
                    title,
                    lambda emit: run_install(vid, emit, "fabric" if with_fabric else None,
                                             quick=quick),
                )
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/selfcheck/run":
                same = tasks.manager.find_active("selfcheck", "启动自检")
                if same:   # 已经在自检了，让前端跟着看同一个任务
                    self._json({"ok": True, "task_id": same.id, "joined": True})
                    return
                tid = tasks.manager.submit("selfcheck", "启动自检",
                                           lambda emit: selfcheck.run(emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/fabric/install":
                body = self._json_body()
                vid = body.get("version", "")
                tid = tasks.manager.submit(
                    "fabric", f"Fabric · {vid}",
                    lambda emit: api_fabric_install(vid, emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/bedrock-mods/download":
                body = self._json_body()
                mid = body.get("id", "")
                name = body.get("name", "") or mid
                if not mid:
                    raise ApiError("缺少模组 ID")
                tid = tasks.manager.submit(
                    "bedrock", f"附加包 · {name}",
                    lambda emit: run_bedrock_mod_download(mid, emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/modpack/install":
                body = self._json_body()
                slug = body.get("slug") or ""
                vid = body.get("version") or ""
                if not slug or not vid:
                    raise ApiError("缺少 version 或 slug")
                title = body.get("name") or slug
                mcv = body.get("mc") or ""
                label = f"整合包 · {title}" + (f" (MC {mcv})" if mcv else "")
                tid = tasks.manager.submit(
                    "pack", label,
                    lambda emit, _b=dict(body): api_modpack_install(_b, emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/modpack/remove":
                body = self._json_body()
                modpack.remove(body.get("slug") or "")
                self._json({"ok": True})
                return
            if path == "/api/modpack/custom/build":
                return self._json(api_modpack_custom_build(self._json_body()))
            if path == "/api/modpack/import":
                raw = self._body()
                filename = q.get("name", ["pack.mrpack"])[0]
                return self._json(api_modpack_import(raw, filename))
            if path == "/api/dev/create":
                return self._json(api_dev_create(self._json_body()))
            if path == "/api/dev/save":
                return self._json(api_dev_save(self._json_body()))
            if path == "/api/dev/delete":
                return self._json(api_dev_delete(self._json_body()))
            if path == "/api/dev/build":
                return self._json(api_dev_build(self._json_body()))
            if path == "/api/dev/install":
                return self._json(api_dev_install(self._json_body()))
            if path == "/api/sync/export":
                return self._json(api_sync_export(self._json_body()))
            if path == "/api/sync/now":
                return self._json(api_sync_now(self._json_body()))
            if path == "/api/feedback":
                return self._json(api_feedback(self._json_body()))
            if path == "/api/ygg/install":
                self._json_body()
                tid = tasks.manager.submit(
                    "ygg", "安装外置登录组件",
                    lambda emit: api_ygg_install(emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/bedrock/game/install":
                self._json_body()  # 兼容空 body
                tid = tasks.manager.submit(
                    "game", "基岩版游戏本体",
                    lambda emit: run_bedrock_game_install(emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/bedrock/game/download-installer":
                self._json_body()
                tid = tasks.manager.submit(
                    "game", "下载官方安装器",
                    lambda emit: run_bedrock_installer_download(emit))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/launch":
                body = self._json_body()
                self._stream_run(lambda emit: api_launch(body, emit))
                return
            if path == "/api/java/install":
                body = self._json_body()
                major = int(body.get("major", 21))
                tid = tasks.manager.submit(
                    "java", f"Java {major}",
                    lambda emit: java.install(
                        major, on_log=lambda m: emit({"kind": "log", "message": m})))
                self._json({"ok": True, "task_id": tid})
                return
            if path == "/api/wan/upnp":
                body = self._json_body()
                act = str(body.get("action") or "open")
                try:
                    port = int(body.get("port") or 19132)
                except (TypeError, ValueError):
                    raise ApiError("端口不是数字")
                if act == "close":
                    self._json({"ok": True, "result": wan.upnp_close(port)})
                else:
                    self._json({"ok": True, "result": wan.upnp_open(port)})
                return
            if path == "/api/tasks/clear":
                self._json({"ok": True, "removed": tasks.manager.clear_finished()})
                return
            if path == "/api/tasks/cancel":
                body = self._json_body()
                self._json({"ok": tasks.manager.cancel(body.get("id", ""))})
                return
            if path == "/api/convert":
                fname = urllib.parse.unquote(self.headers.get("X-Filename", "upload.jar"))
                direction = self.headers.get("X-Direction", "auto")
                data = self._body()
                self._json(api_convert(data, fname, direction))
                return

            body = self._json_body()
            self._api_post(path, body, q)
        except ApiError as e:
            self._json({"ok": False, "error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json({"ok": False, "error": str(e)}, 500)

    def _api_get(self, path: str, q: dict):
        if path == "/api/status":
            return self._json(api_status(q))
        if path == "/api/update":
            return self._json(api_update(q))
        if path == "/api/backup/list":
            return self._json(api_backup_list(q))
        if path == "/api/backup/open":
            return self._json(api_backup_open(q))
        if path == "/api/doctor/scan":
            return self._json(api_doctor_scan(q))
        if path == "/api/env/export":
            return self._json(api_env_export(q))
        if path == "/api/versions":
            return self._json(api_versions(q))
        if path == "/api/version/check":
            return self._json(api_version_check(q))
        if path == "/api/installed":
            return self._json({"ok": True, "versions": mojang.installed_versions()})
        if path == "/api/selfcheck":
            return self._json(selfcheck.state())
        if path == "/api/java":
            return self._json(api_java_list(q))
        if path == "/api/accounts":
            return self._json(api_accounts_list(q))
        if path == "/api/ygg/status":
            return self._json(api_ygg_status(q))
        if path == "/api/lan/info":
            return self._json(api_lan_info(q))
        if path == "/api/lan/scan":
            return self._json(api_lan_scan(q))
        if path == "/api/wan/info":
            return self._json(api_wan_info(q))
        if path == "/api/mirror/site":
            return self._json(api_mirror_site(q))
        if path == "/api/terracotta/status":
            return self._json(api_terracotta_status(q))
        if path == "/api/wan/ports":
            return self._json(api_wan_ports(q))
        if path == "/api/wan/probe":
            return self._json(api_wan_probe(q))
        if path == "/api/wan/share":
            return self._json(api_wan_share(q))
        if path == "/api/crossplay/status":
            return self._json(api_crossplay_status(q))
        if path == "/api/crossplay/share":
            return self._json(api_crossplay_share(q))
        if path == "/api/mods":
            return self._json(api_mods_list(q))
        if path == "/api/mods/updates":
            return self._json(api_mods_updates(q))
        if path == "/api/mods/health":
            return self._json(api_mods_health(q))
        if path == "/api/mods/search":
            return self._json(api_mods_search(q))
        if path == "/api/modpack/search":
            return self._json(api_modpack_search(q))
        if path == "/api/modpack/versions":
            return self._json(api_modpack_versions(q))
        if path == "/api/modpack/installed":
            return self._json(api_modpack_installed())
        if path == "/api/modpack/open":
            return self._json(api_modpack_open(q))
        if path == "/api/dev/projects":
            return self._json(api_dev_projects())
        if path == "/api/dev/files":
            return self._json(api_dev_files(q))
        if path == "/api/dev/file":
            return self._json(api_dev_file(q))
        if path == "/api/dev/open":
            return self._json(api_dev_open(q))
        if path == "/api/sync/open":
            return self._json(api_sync_open())
        if path == "/api/mods/versions":
            return self._json(api_mods_versions(q))
        if path == "/api/mc-versions":
            return self._json(api_mc_versions(q))
        if path == "/api/mods/icon":
            data = api_mods_icon(q)
            if data is None:
                return self._json({"ok": False}, 404)
            return self._bytes(data, "image/png", {"Cache-Control": "max-age=3600"})
        if path == "/api/mods/open":
            return self._json(api_mods_open(q))
        if path == "/api/tasks":
            return self._json({"ok": True, "tasks": tasks.manager.list()})
        if path == "/api/bedrock/status":
            return self._json(api_bedrock_status(q))
        if path == "/api/bedrock/game/status":
            return self._json(api_bedrock_game_status(q))
        if path == "/api/bedrock/addons":
            return self._json(api_bedrock_addons(q))
        if path == "/api/bedrock/sites":
            return self._json(api_bedrock_sites(q))
        if path == "/api/bedrock-mods/search":
            return self._json(api_bedrock_mods_search(q))
        if path == "/api/bedrock-mods/detail":
            return self._json(api_bedrock_mods_detail(q))
        if path == "/api/skin":
            acc_id = q.get("id", [""])[0]
            data = auth.account_skin_bytes(acc_id) if acc_id else None
            if data is None:
                return self._json({"ok": False, "error": "没有自定义皮肤"}, 404)
            return self._bytes(data, "image/png", {"Cache-Control": "no-store"})
        if path == "/api/bedrock/addon/icon":
            p = q.get("path", [""])[0]
            entry = q.get("entry", [""])[0]
            data = mods.icon_bytes(p, entry) if p and entry else None
            if data is None:
                return self._json({"ok": False}, 404)
            return self._bytes(data, "image/png", {"Cache-Control": "max-age=3600"})
        if path == "/api/convert/download":
            token = q.get("token", [""])[0]
            with _DL_LOCK:
                item = _DOWNLOADS.get(token)
            if not item:
                return self._json({"ok": False, "error": "文件已过期"}, 404)
            data, name, _ = item
            quoted = urllib.parse.quote(name)
            return self._bytes(data, "application/octet-stream", {
                "Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})
        if path == "/api/convert/open":
            return self._json(api_convert_open(q))
        self._json({"ok": False, "error": f"未知接口 {path}"}, 404)

    def _api_post(self, path: str, body: dict, q: dict):
        if path == "/api/ygg/profiles":
            return self._json(api_ygg_profiles(body))
        if path == "/api/ygg/login":
            return self._json(api_ygg_login(body))
        if path == "/api/config":
            return self._json(api_config(body))
        if path == "/api/backup/create":
            return self._json(api_backup_create(body))
        if path == "/api/backup/restore":
            return self._json(api_backup_restore(body))
        if path == "/api/backup/delete":
            return self._json(api_backup_delete(body))
        if path == "/api/doctor/apply":
            return self._json(api_doctor_apply(body))
        if path == "/api/doctor/export":
            return self._json(api_doctor_export(body))
        if path == "/api/env/import":
            return self._json(api_env_import(body))
        if path == "/api/support/seen":
            return self._json(api_support_seen(body))
        if path == "/api/accounts/offline":
            return self._json(api_account_offline(body))
        if path == "/api/accounts/login/start":
            return self._json(api_login_start(body))
        if path == "/api/accounts/login/poll":
            return self._json(api_login_poll(body))
        if path == "/api/accounts/remove":
            return self._json(api_account_remove(body))
        if path == "/api/accounts/select":
            return self._json(api_account_select(body))
        if path == "/api/accounts/skin":
            return self._json(api_account_skin(body))
        if path == "/api/crossplay/prepare":
            version = body.get("version", "")
            if not version:
                raise ApiError("请选择版本")
            tid = tasks.manager.submit(
                "crossplay", f"准备联机组件 · {version}",
                lambda emit: api_crossplay_prepare(version, emit))
            return self._json({"ok": True, "task_id": tid})
        if path == "/api/crossplay/start":
            return self._json(api_crossplay_start(body))
        if path == "/api/crossplay/stop":
            return self._json(api_crossplay_stop(body))
        if path == "/api/terracotta/prepare":
            return self._json({"ok": True, "granted": True})
        if path == "/api/mirror/use":
            return self._json(api_mirror_use(body))
        if path == "/api/terracotta/start":
            return self._json(api_terracotta_start(body))
        if path == "/api/terracotta/join":
            return self._json(api_terracotta_join(body))
        if path == "/api/terracotta/leave":
            return self._json(api_terracotta_leave())
        if path == "/api/terracotta/stop":
            return self._json(terracotta.stop())
        if path == "/api/mods/toggle":
            return self._json(api_mods_toggle(body))
        if path == "/api/mods/delete":
            return self._json(api_mods_delete(body))
        if path == "/api/mods/install":
            return self._json(api_mods_install(body))
        if path == "/api/mods/update-all":
            return self._json(api_mods_update_all(body))
        if path == "/api/clipboard":
            return self._json(api_clipboard(body))
        if path == "/api/bedrock/download":
            return self._json(api_bedrock_download(body))
        if path == "/api/bedrock/save-converted":
            return self._json(api_bedrock_save_converted(body))
        if path == "/api/bedrock/import-downloads":
            return self._json(api_bedrock_import_downloads(body))
        if path == "/api/bedrock/open-downloads":
            return self._json({"ok": True, "dir": bedrock.open_downloads()})
        if path == "/api/bedrock/import":
            bedrock.import_addon(body.get("file", ""))
            return self._json({"ok": True})
        if path == "/api/bedrock/delete":
            bedrock.delete_addon(body.get("file", ""))
            return self._json({"ok": True})
        if path == "/api/bedrock/opendir":
            return self._json({"ok": True, "dir": bedrock.open_dir()})
        if path == "/api/bedrock/openstore":
            bedrock.open_store(web=bool(body.get("web")))
            return self._json({"ok": True})
        if path == "/api/bedrock/game/open-store":
            return self._json(bedrock_game.open_store(web=bool(body.get("web"))))
        if path == "/api/bedrock/game/launch-installer":
            return self._json(bedrock_game.launch_installer(body.get("path", "")))
        if path == "/api/shutdown":
            self._json({"ok": True})
            threading.Timer(0.4, lambda: os._exit(0)).start()
            return
        self._json({"ok": False, "error": f"未知接口 {path}"}, 404)


def main():
    config.ensure_dirs()
    config.migrate_once()
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("image/svg+xml", ".svg")
    # 镜像服务合在启动器里：PC 启动器一开，手机就能在局域网发现
    try:
        from core import mirror_service
        mirror_service.start(config.ROOT / "mirror_data", 8723)
    except Exception as e:  # noqa: BLE001
        print(f"[mirror] 未启动（端口被占用或数据缺失）：{e}")
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print("=" * 56)
    print("  MCLite 启动器")
    print(f"  游戏目录: {config.game_dir()}")
    print(f"  服务地址: {url}")
    print("  关闭此窗口即退出启动器")
    print("=" * 56)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        try:
            terracotta.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
