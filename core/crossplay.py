"""Java ↔ 基岩版互通联机。

思路和 GeyserMC 官方一致：在同一个世界里同时开两个入口——
Java 玩家走 TCP 25565，基岩玩家走 UDP 19132，由 Geyser 把基岩协议
翻译成 Java 协议后转给本地 Java 服务端，于是两边能进同一个世界。

本模块负责：准备服务端与 Geyser 组件、生成配置、拉起/停止进程、
收集运行日志与状态。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from . import config, java, lan, mojang, net

GEYSER_URL = ("https://download.geysermc.org/v2/projects/geyser/"
              "versions/latest/builds/latest/downloads/standalone")

_LOCK = threading.RLock()
_LOG: deque[str] = deque(maxlen=500)
_STATE: dict = {
    "state": "idle",          # idle | preparing | starting | running | stopping | error
    "version": "",
    "memory": 0,
    "java_port": lan.JAVA_DEFAULT_PORT,
    "bedrock_port": lan.BEDROCK_DEFAULT_PORT,
    "error": "",
    "started_at": 0,
}
_SERVER: subprocess.Popen | None = None
_GEYSER: subprocess.Popen | None = None
_READERS: list[threading.Thread] = []


# ---------------- 路径 ----------------

def base_dir() -> Path:
    d = config.DATA / "crossplay"
    d.mkdir(parents=True, exist_ok=True)
    return d


def geyser_dir() -> Path:
    d = base_dir() / "geyser"
    d.mkdir(parents=True, exist_ok=True)
    return d


def geyser_jar() -> Path:
    return geyser_dir() / "Geyser-Standalone.jar"


def server_dir(version: str) -> Path:
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", version)[:60] or "server"
    d = base_dir() / ("server-" + safe)
    d.mkdir(parents=True, exist_ok=True)
    return d


def server_jar(version: str) -> Path:
    return server_dir(version) / "server.jar"


# ---------------- 日志 ----------------

def _log(msg: str) -> None:
    line = time.strftime("%H:%M:%S ") + str(msg).rstrip()
    with _LOCK:
        _LOG.append(line)


def logs(limit: int = 120) -> list[str]:
    with _LOCK:
        return list(_LOG)[-limit:]


def _clear_logs() -> None:
    with _LOCK:
        _LOG.clear()


# ---------------- 组件准备 ----------------

def geyser_ready() -> bool:
    p = geyser_jar()
    return p.is_file() and p.stat().st_size > 1024 * 1024


def server_ready(version: str) -> bool:
    p = server_jar(version)
    return p.is_file() and p.stat().st_size > 1024 * 1024


def ensure_geyser(emit=None) -> Path:
    """下载 Geyser standalone（约 17 MB），已存在则复用。"""
    dest = geyser_jar()
    if geyser_ready():
        return dest
    emit = emit or (lambda ev: None)
    emit({"kind": "log", "message": "下载 Geyser 互通组件…"})
    _log("下载 Geyser 互通组件…")
    tmp = dest.with_suffix(".part")
    if tmp.exists():
        tmp.unlink()
    net.download(GEYSER_URL, tmp, timeout=300)
    tmp.replace(dest)
    _log(f"Geyser 就绪：{dest.name}")
    return dest


def server_url(version: str) -> str:
    """从版本 JSON 里取官方服务端下载地址。"""
    data = mojang.resolve(version)
    url = ((data.get("downloads") or {}).get("server") or {}).get("url", "")
    if not url:
        raise RuntimeError(f"{version} 没有官方服务端（该版本可能只提供客户端）")
    return url


def ensure_server(version: str, emit=None) -> Path:
    """下载该版本的官方服务端 jar。"""
    dest = server_jar(version)
    if server_ready(version):
        return dest
    emit = emit or (lambda ev: None)
    emit({"kind": "log", "message": f"下载 {version} 官方服务端…"})
    _log(f"下载 {version} 官方服务端…")
    tmp = dest.with_suffix(".part")
    if tmp.exists():
        tmp.unlink()
    net.download(server_url(version), tmp, timeout=600)
    tmp.replace(dest)
    _log(f"服务端就绪：{dest.name}（{dest.stat().st_size / 1024 / 1024:.1f} MB）")
    return dest


def prepare(version: str, emit=None) -> dict:
    """一次性准备好服务端 + Geyser。"""
    emit = emit or (lambda ev: None)
    ensure_server(version, emit)
    ensure_geyser(emit)
    return {"ok": True, "server": str(server_jar(version)), "geyser": str(geyser_jar())}


# ---------------- 配置生成 ----------------

def _write_server_properties(version: str, java_port: int) -> None:
    d = server_dir(version)
    props = {
        "online-mode": "false",
        "server-port": str(java_port),
        "server-ip": "",
        "motd": "MCLite 互通联机 · Java + 基岩版",
        "max-players": "20",
        "view-distance": "8",
        "simulation-distance": "6",
        "level-name": "world",
        "allow-flight": "true",
        "spawn-protection": "0",
        "enable-command-block": "false",
        "white-list": "false",
        "pvp": "true",
        "difficulty": "normal",
        "gamemode": "survival",
    }
    (d / "server.properties").write_text(
        "\n".join(f"{k}={v}" for k, v in props.items()) + "\n", "utf-8")


def _write_geyser_config(java_port: int, bedrock_port: int) -> None:
    """Geyser 2.x 配置：基岩端口 + 指向本地 Java 服务端 + 离线认证。

    只写必要节点，其余由 Geyser 启动时自动补全默认值。
    """
    d = geyser_dir()
    cfg = (
        "bedrock:\n"
        "  address: 0.0.0.0\n"
        f"  port: {bedrock_port}\n"
        "remote:\n"
        "  address: 127.0.0.1\n"
        f"  port: {java_port}\n"
        "  auth-type: offline\n"
        "  allow-password-authentication: true\n"
    )
    (d / "config.yml").write_text(cfg, "utf-8")


# ---------------- 进程 ----------------

def _decode(raw: bytes) -> str:
    """Java 在中文 Windows 上按 GBK 输出，先试 UTF-8 再退回 GBK。"""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _popen(cmd: list[str], cwd: Path, tag: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        cmd, cwd=str(cwd),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        bufsize=0,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    def pump() -> None:
        assert proc.stdout is not None
        buf = b""
        while True:
            try:
                chunk = proc.stdout.read(1)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            buf += chunk
            if chunk in (b"\n", b"\r"):
                line = _decode(buf).strip()
                buf = b""
                if line:
                    _log(f"[{tag}] {line}")
        tail = _decode(buf).strip()
        if tail:
            _log(f"[{tag}] {tail}")

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    _READERS.append(t)
    return proc


def _java_for_geyser(emit=None) -> str:
    """Geyser 需要 Java 17+。"""
    for j in java.detect():
        if (j.get("major") or 0) >= 17:
            return j["path"]
    emit = emit or (lambda ev: None)
    emit({"kind": "log", "message": "未找到 Java 17+，自动下载 Java 21…"})
    _log("未找到 Java 17+，自动下载 Java 21…")
    return str(java.install_mojang(21))


def _wait_for(predicate, timeout: float, what: str,
              proc: subprocess.Popen | None = None) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        if _STATE["state"] == "error":
            return False
        if proc is not None and proc.poll() is not None:
            _log(f"{what}失败：进程已退出（代码 {proc.returncode}）")
            return False
        time.sleep(0.4)
    _log(f"等待{what}超时（{int(timeout)}s）")
    return False


def _launch(version: str, memory: int, java_port: int, bedrock_port: int,
            accept_eula: bool) -> None:
    global _SERVER, _GEYSER
    try:
        _STATE.update({"state": "preparing", "error": "", "version": version,
                       "memory": memory, "java_port": java_port,
                       "bedrock_port": bedrock_port})
        _log(f"准备 {version} 互通联机…")

        sj = ensure_server(version)
        gj = ensure_geyser()
        sjava = java.ensure_java(version, on_log=_log)
        gjava = _java_for_geyser()
        _log(f"服务端 Java：{sjava}")
        _log(f"Geyser Java：{gjava}")

        _write_server_properties(version, java_port)
        _write_geyser_config(java_port, bedrock_port)
        if accept_eula:
            (server_dir(version) / "eula.txt").write_text(
                "# 由 MCLite 写入：用户已在启动器中同意 Minecraft EULA\n"
                "eula=true\n", "utf-8")

        _STATE["state"] = "starting"
        _log("启动 Java 服务端…")
        _SERVER = _popen([
            sjava, f"-Xms{min(memory, 1024)}M", f"-Xmx{memory}M",
            "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
            "-jar", str(sj), "nogui",
        ], server_dir(version), "服务端")

        def server_up() -> bool:
            return any("Done (" in l or "For help, type" in l for l in logs(60))

        if not _wait_for(server_up, 300, "服务端就绪", _SERVER):
            raise RuntimeError("服务端未能启动，请查看日志")

        _log("Java 服务端已就绪，启动基岩互通网关…")
        _GEYSER = _popen([
            gjava, "-Xms256M", "-Xmx512M",
            "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
            "-jar", str(gj),
        ], geyser_dir(), "Geyser")

        def geyser_up() -> bool:
            return any(("Started Geyser on" in l) or ("Started Geyser" in l)
                       for l in logs(40))

        if not _wait_for(geyser_up, 180, "基岩网关就绪", _GEYSER):
            raise RuntimeError("Geyser 未能启动，请查看日志")

        _STATE.update({"state": "running", "started_at": int(time.time())})
        _log("✅ 互通房间已开：Java 与基岩版玩家均可加入")
    except Exception as e:  # noqa: BLE001
        _STATE.update({"state": "error", "error": str(e)})
        _log(f"启动失败：{e}")
        _kill_all()


def start(version: str, memory: int = 2048, java_port: int = 25565,
          bedrock_port: int = 19132, accept_eula: bool = False) -> dict:
    """异步启动互通房间（立即返回，进度看 status）。"""
    with _LOCK:
        if _STATE["state"] in ("preparing", "starting", "running"):
            return {"ok": False, "error": "已有房间在运行中", "status": status()}
        _clear_logs()
        _STATE.update({"state": "preparing", "error": "", "version": version,
                       "memory": memory, "java_port": java_port,
                       "bedrock_port": bedrock_port, "started_at": 0})
    threading.Thread(target=_launch, daemon=True,
                     args=(version, memory, java_port, bedrock_port, accept_eula)).start()
    return {"ok": True, "status": status()}


def _kill_all() -> None:
    global _SERVER, _GEYSER
    for proc, name in ((_GEYSER, "Geyser"), (_SERVER, "服务端")):
        if not proc or proc.poll() is not None:
            continue
        try:
            if name == "服务端" and proc.stdin:
                proc.stdin.write(b"stop\n")
                proc.stdin.flush()
        except (OSError, ValueError):
            pass
    for proc in (_GEYSER, _SERVER):
        if not proc or proc.poll() is not None:
            continue
        try:
            proc.wait(timeout=12)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
    _SERVER = _GEYSER = None


def stop() -> dict:
    with _LOCK:
        if _STATE["state"] == "idle":
            return {"ok": True, "status": status()}
        _STATE["state"] = "stopping"
        _log("正在关闭房间…")
    threading.Thread(target=_stop_worker, daemon=True).start()
    return {"ok": True, "status": status()}


def _stop_worker() -> None:
    _kill_all()
    with _LOCK:
        _STATE.update({"state": "idle", "started_at": 0})
    _log("房间已关闭")


def status() -> dict:
    with _LOCK:
        st = dict(_STATE)
    # 进程意外退出要反映到状态里
    if st["state"] in ("starting", "running"):
        dead = [n for n, p in (("服务端", _SERVER), ("Geyser", _GEYSER))
                if p is not None and p.poll() is not None]
        if dead:
            st["state"] = "error"
            st["error"] = f"{'、'.join(dead)}已退出"
    ip = lan.primary_ip()
    st["lan_ip"] = ip
    st["java_addr"] = f"{ip}:{st['java_port']}"
    st["bedrock_addr"] = f"{ip}:{st['bedrock_port']}"
    st["localhost_java"] = f"127.0.0.1:{st['java_port']}"
    st["localhost_bedrock"] = f"127.0.0.1:{st['bedrock_port']}"
    st["server_downloaded"] = server_ready(st["version"]) if st["version"] else False
    st["geyser_downloaded"] = geyser_ready()
    st["logs"] = logs(120)
    return st


# ---------------- 加入服务器 ----------------

def join_java(host: str, port: int) -> dict:
    """给 Java 客户端拼一条直连参数，由调用方交给启动流程。"""
    return {"ok": True, "host": host, "port": int(port),
            "args": ["--server", host, "--port", str(int(port))]}


def share_text(version: str = "") -> str:
    st = status()
    lines = [
        "=== MCLite 互通联机房间 ===",
        f"Java 版：{st['java_addr']}",
        f"基岩版：{st['bedrock_addr']}",
    ]
    if version:
        lines.append(f"版本：{version}")
    lines.append("同一 WiFi 下可直接用上面的地址加入；跨网络需要把这两个端口映射出去。")
    return "\n".join(lines)
