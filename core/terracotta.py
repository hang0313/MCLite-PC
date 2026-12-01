"""陶瓦联机（Terracotta）PC 集成。

和 FCL / PCL CE / HMCL 使用同一套 Terracotta 协议：
  - 房主：创建房间 -> 扫描本机 Minecraft 局域网端口 -> 显示邀请码
  - 加入：输入邀请码 -> 连接 -> Terracotta 会在本机广播服务器
  - 邀请码格式完全互通（U/...、PCL2CE、Scaffolding）

Terracotta 自带 HTTP API，我们启动它的 --hmcl 模式拿到随机端口，然后调用：
  GET /state
  GET /state/scanning?player=...
  GET /state/guesting?room=...&player=...
  GET /state/ide
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import config

_LOCK = threading.Lock()
_PROC: subprocess.Popen | None = None
_PORT = 0
_PORT_FILE: Path | None = None
_EXE: Path | None = None


def _exe() -> Path:
    global _EXE
    if _EXE and _EXE.is_file():
        return _EXE
    candidates = [
        config.RES / "tools" / "terracotta" / "terracotta.exe",
        config.ROOT / "tools" / "terracotta" / "terracotta.exe",
        Path(__file__).resolve().parent.parent / "tools" / "terracotta" / "terracotta.exe",
    ]
    for p in candidates:
        if p.is_file():
            _EXE = p
            return p
    raise RuntimeError("没有找到 terracotta.exe（应在 tools/terracotta 下）")


def _http(path: str, timeout: float = 4.0) -> dict:
    url = f"http://127.0.0.1:{_PORT}{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "MCLite/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8")) if raw else {}


def _wait_port() -> int:
    global _PORT, _PORT_FILE
    if _PORT:
        return _PORT
    if _PORT_FILE is None:
        fd, name = tempfile.mkstemp(prefix="mclite-terracotta-", suffix=".json")
        os.close(fd)
        _PORT_FILE = Path(name)
        _PORT_FILE.unlink(missing_ok=True)
    assert _PORT_FILE is not None
    try:
        _PORT_FILE.unlink()
    except OSError:
        pass
    exe = _exe()
    creation = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    _PROC = subprocess.Popen(
        [str(exe), "--hmcl", str(_PORT_FILE)],
        cwd=str(exe.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creation,
    )
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            if _PORT_FILE.is_file():
                data = json.loads(_PORT_FILE.read_text(encoding="utf-8"))
                port = int(data.get("port") or 0)
                if port:
                    _PORT = port
                    return port
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError("陶瓦启动超时：没有拿到 HTTP 端口")


def status() -> dict:
    """启动陶瓦并返回当前状态；失败返回 {ok:false,error}。"""
    with _LOCK:
        try:
            _wait_port()
            st = _http("/state")
            st["ok"] = True
            st["port"] = _PORT
            return st
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}


def _ensure() -> None:
    with _LOCK:
        _wait_port()


def scanning(player: str = "") -> dict:
    try:
        _ensure()
        q = urllib.parse.urlencode({"player": player}) if player else ""
        _http("/state/scanning" + (("?" + q) if q else ""))
        return status()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def guesting(room: str, player: str = "") -> dict:
    try:
        _ensure()
        params = {"room": room}
        if player:
            params["player"] = player
        _http("/state/guesting?" + urllib.parse.urlencode(params))
        return status()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def waiting() -> dict:
    try:
        _ensure()
        _http("/state/ide")
        return status()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def stop() -> dict:
    global _PROC, _PORT, _PORT_FILE
    with _LOCK:
        try:
            if _PORT:
                try:
                    _http("/panic?peaceful=true", timeout=2)
                except Exception:
                    pass
        finally:
            if _PROC and _PROC.poll() is None:
                try:
                    _PROC.terminate()
                except Exception:
                    pass
            _PROC = None
            _PORT = 0
            if _PORT_FILE:
                try:
                    _PORT_FILE.unlink()
                except OSError:
                    pass
                _PORT_FILE = None
    return {"ok": True}


def meta() -> dict:
    try:
        _ensure()
        return _http("/meta")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
