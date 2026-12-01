"""基岩版游戏本体下载与安装。

现实背景：
- Minecraft for Windows（基岩版）是 Microsoft Store 分发的 MSIX 应用，没有公开的
  裸 .msixbundle 直链（DisplayCatalog 返回的 PackageDownloadUris 是占位符）。
- 但微软提供了官方命令行通道 winget（App Installer），可以用
  `winget install --id 9NBLGGH2JHXJ --source msstore` 从启动器内直接触发
  Store 的下载与安装，全程不需要离开启动器——这就是"在启动器里下载基岩版游戏"。
- 另提供官网安装器（aka.ms 短链）下载作为备选方案。

注意：基岩版是付费游戏，安装时需要登录已购买该游戏的微软账号，这是授权要求，
任何工具都无法绕过。本模块只负责"下载安装"动作，不处理购买/破解。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config, net

# Minecraft for Windows（基岩版）正确的商店产品 ID 与 winget 标识
STORE_ID = "9NBLGGH2JHXJ"
WINGET_ID = "9NBLGGH2JHXJ"
PACKAGE_FAMILY = "Microsoft.MinecraftUWP_8wekyb3d8bbwe"

# 官网安装器短链（会 302 到实际安装器/Store 页面）
OFFICIAL_INSTALLER_URL = "https://aka.ms/minecraftClientGameCoreWindows"
STORE_URL = f"ms-windows-store://pdp/?productid={STORE_ID}"
STORE_WEB = f"https://apps.microsoft.com/detail/{STORE_ID}"


def _win_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def find_winget() -> str | None:
    """定位 winget.exe。"""
    # PATH 查找
    p = shutil.which("winget")
    if p:
        return p
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cand = Path(local) / "Microsoft" / "WindowsApps" / "winget.exe"
            if cand.exists():
                return str(cand)
    return None


def is_installed() -> bool:
    """检测基岩版是否已安装（通过 Appx 包目录）。"""
    if os.name != "nt":
        return False
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return False
    pkgs = Path(local) / "Packages"
    if not pkgs.exists():
        return False
    try:
        for p in pkgs.iterdir():
            if p.name.lower().startswith("microsoft.minecraftuwp"):
                return True
    except OSError:
        pass
    return False


def winget_version() -> str | None:
    exe = find_winget()
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--version"], capture_output=True, timeout=20,
            creationflags=_win_flags(),
        )
        txt = ((out.stdout or b"") + (out.stderr or b"")).decode("utf-8", "replace")
        m = re.search(r"v?\d+\.\d+\.\d+", txt)
        return m.group(0) if m else txt.strip().splitlines()[0] if txt.strip() else None
    except Exception:
        return None


def status() -> dict:
    """返回游戏下载相关的环境状态。"""
    exe = find_winget()
    return {
        "installed": is_installed(),
        "winget": bool(exe),
        "winget_path": exe or "",
        "winget_version": winget_version() if exe else None,
        "store_id": STORE_ID,
        "store_url": STORE_URL,
        "store_web": STORE_WEB,
        "installer_url": OFFICIAL_INSTALLER_URL,
        "can_download": bool(exe),
    }


def _decode(raw: bytes) -> str:
    """winget 在中文 Windows 上按 GBK 输出，先试 UTF-8 再退回 GBK。"""
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _pump_lines(proc: subprocess.Popen, emit) -> None:
    """实时读取 winget 输出行并转成日志事件（兼容 \\r 刷新的进度行）。"""
    buf = b""
    assert proc.stdout is not None
    while True:
        chunk = proc.stdout.read(1)
        if not chunk:
            break
        # bufsize=0 时读到的是 bytes；文本模式下则是 str
        if isinstance(chunk, str):
            buf += chunk.encode("utf-8", "replace")
        else:
            buf += chunk
        if buf.endswith(b"\n") or buf.endswith(b"\r"):
            line = _decode(buf).strip()
            buf = b""
            if line:
                emit({"kind": "log", "message": line})
    tail = _decode(buf).strip()
    if tail:
        emit({"kind": "log", "message": tail})


def install_via_winget(emit) -> dict:
    """用 winget 从 Microsoft Store 安装基岩版，实时输出进度日志。

    返回 {ok, message}。winget 会调起 Store 的下载安装，期间可能需要登录微软账号。
    """
    exe = find_winget()
    if not exe:
        raise RuntimeError(
            "未检测到 winget（应用安装器）。请先在 Microsoft Store 安装“应用安装器”，"
            "或改用“打开商店页面”方式。"
        )
    emit({"kind": "log", "message": f"使用 winget {winget_version() or ''} 从 Microsoft Store 安装…"})
    emit({"kind": "log", "message": f"目标：Minecraft for Windows（ID {STORE_ID}）"})
    emit({"kind": "log", "message": "注意：基岩版为付费游戏，安装时需登录已购买该游戏的微软账号。"})
    emit({"kind": "stage", "message": "installing"})

    cmd = [
        exe, "install", "--id", WINGET_ID, "--source", "msstore",
        "--accept-source-agreements", "--accept-package-agreements",
        "--exact",
    ]
    emit({"kind": "log", "message": " ".join(cmd[:4]) + " …"})

    creationflags = 0
    startupinfo = None
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0, creationflags=creationflags,
        )
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"无法启动 winget：{e}")

    t = threading.Thread(target=_pump_lines, args=(proc, emit), daemon=True)
    t.start()
    try:
        rc = proc.wait(timeout=1800)  # 最长 30 分钟
    except subprocess.TimeoutExpired:
        proc.kill()
        t.join(timeout=3)
        raise RuntimeError("安装超时（30 分钟）。可能需要登录微软账号，请改用“打开商店页面”方式。")
    t.join(timeout=8)

    if rc == 0:
        emit({"kind": "log", "message": "✔ 安装完成，可在开始菜单搜索 Minecraft 启动。"})
        return {"ok": True, "message": "安装完成", "installed": is_installed()}
    err = (
        f"winget 退出码 {rc}。可能是网络问题、未登录微软账号，或账号未购买该游戏。"
        "若商店无法打开，请尝试“打开商店页面”方式手动安装。"
    )
    emit({"kind": "log", "message": "✘ " + err, "level": "error"})
    return {"ok": False, "message": err, "code": rc}


def download_installer(dest_dir: Path | None = None, emit=None) -> dict:
    """下载官网 Minecraft 安装器到启动器目录。"""
    dest_dir = Path(dest_dir) if dest_dir else (config.DATA / "downloads")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "MinecraftInstaller.exe"
    if emit:
        emit({"kind": "log", "message": "从官网下载 Minecraft 安装器…"})
    net.download(OFFICIAL_INSTALLER_URL, dest, timeout=300)
    if emit:
        emit({"kind": "log", "message": f"已保存：{dest}"})
    return {"ok": True, "path": str(dest), "size": dest.stat().st_size}


def launch_installer(path: str = "") -> dict:
    """运行已下载的安装器（交给系统，会弹出安装向导）。"""
    p = Path(path) if path else (config.DATA / "downloads" / "MinecraftInstaller.exe")
    if not p.exists():
        raise FileNotFoundError("安装器不存在，请先下载")
    if os.name == "nt":
        os.startfile(str(p))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return {"ok": True, "path": str(p)}


def open_store(web: bool = False) -> dict:
    """打开 Microsoft Store 的基岩版页面。"""
    import webbrowser
    url = STORE_WEB if web else STORE_URL
    try:
        webbrowser.open(url)
        return {"ok": True, "url": url}
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"无法打开商店：{e}")
