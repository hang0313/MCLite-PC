"""全局配置与路径管理。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from pathlib import Path

if getattr(sys, "frozen", False):
    # PyInstaller 单文件模式：静态资源在临时解压目录，用户数据放 exe 同目录
    ROOT = Path(sys.executable).resolve().parent
    RES = Path(getattr(sys, "_MEIPASS", ROOT))
else:
    ROOT = Path(__file__).resolve().parent.parent
    RES = ROOT

DATA = ROOT / "data"
# 游戏文件单独放一个同级文件夹，和启动器文件分开
GAME_ROOT = Path(os.environ.get("MCLITE_GAME_ROOT") or (ROOT.parent / "MCLite游戏文件"))
WEB = RES / "web"
CONFIG_FILE = DATA / "config.json"

DEFAULT_CONFIG = {
    # 游戏根目录，留空表示使用启动器自带的 data/game
    "game_dir": "",
    # 微软登录用的 Azure 应用 ID（需自行注册并向 Mojang 申请应用白名单）
    "client_id": "",
    # 默认分配内存（MB）
    "memory": 4096,
    # 额外 JVM 参数
    "jvm_args": "",
    # 显示版本类型：release / snapshot / all
    "version_type": "release",
    # 首选 Java 路径，留空自动探测
    "java_path": "",
    # 缺少匹配 Java 时自动下载 Mojang 官方运行时
    "auto_java": True,
    # 打开启动器就检查游戏文件，缺了/坏了自动补
    "auto_selfcheck": True,
    # 自检顺带补贴图音效（不挡启动，几百 MB；按流量计费时可以关）
    "auto_assets": True,
    # 每次启动前自动给存档留一份快照（世界时光机）
    "auto_backup": True,
    # 启动次数与「支持正版 / 赞助」提示
    "launch_count": 0,
    "support_popup_next": 10,
    # 下载源：默认走国内镜像（失败会自动回退官方源，所以默认开更划算）
    "mirror": "bmclapi",
    # 自建镜像站地址（mirror 设为 mclite 时使用）
    "mirror_url": "",
    # 一次性迁移标记（老配置默认是官方源，升级后切到镜像；用户之后改回来不会再被覆盖）
    "mirror_migrated": False,
    # 1.3.2 起：启动器和游戏文件分文件夹
    "layout_migrated": False,
    # 服务器模组同步
    "sync_url": "",
    "sync_auto": False,
}

_lock = threading.Lock()


def migrate_once() -> None:
    """升级后只跑一次：把老配置的「Mojang 官方」切成 BMCLAPI 镜像。

    只对确实存在、且还没迁移过的配置文件生效；之后用户在设置里怎么选都不会再被改。
    """
    if not CONFIG_FILE.exists():
        return
    try:
        cfg = json.loads(CONFIG_FILE.read_text("utf-8"))
    except Exception:
        return
    if cfg.get("mirror_migrated"):
        return
    cfg["mirror"] = "bmclapi"
    cfg["mirror_migrated"] = True
    try:
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    except OSError:
        pass


def ensure_layout() -> None:
    """1.3.2 新布局：旧的 data/game 搬到同级的「MCLite游戏文件」。"""
    cfg = load()
    if cfg.get("layout_migrated"):
        return
    legacy = DATA / "game"
    # 用户自己指定了游戏目录就尊重用户
    if str(cfg.get("game_dir") or "").strip():
        save({"layout_migrated": True})
        return
    if legacy.exists() and not GAME_ROOT.exists():
        try:
            GAME_ROOT.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy), str(GAME_ROOT))
        except Exception:
            # 搬不动就退回旧目录，别让启动器打不开
            save({"game_dir": str(legacy), "layout_migrated": True})
            return
    save({"layout_migrated": True})


def ensure_dirs() -> None:
    ensure_layout()
    DATA.mkdir(parents=True, exist_ok=True)
    game_dir().mkdir(parents=True, exist_ok=True)


def load() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text("utf-8")))
        except Exception:
            pass
    return cfg


def save(patch: dict) -> dict:
    with _lock:
        cfg = load()
        for k in DEFAULT_CONFIG:
            if k in patch:
                cfg[k] = patch[k]
        DATA.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    return cfg


def game_dir() -> Path:
    cfg = load()
    p = cfg.get("game_dir") or ""
    if p.strip():
        return Path(os.path.expandvars(p)).expanduser()
    return GAME_ROOT


def system_minecraft() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / ".minecraft"
    return Path.home() / ".minecraft"


def versions_dir() -> Path:
    return game_dir() / "versions"


def libraries_dir() -> Path:
    return game_dir() / "libraries"


def assets_dir() -> Path:
    return game_dir() / "assets"


def mods_dir(version_id: str | None = None) -> Path:
    if version_id:
        vid = str(version_id)
        if vid in (".", "..") or "/" in vid or "\\" in vid or "\x00" in vid:
            raise ValueError("非法的版本 ID")
        return versions_dir() / version_id / "mods"
    return game_dir() / "mods"


def accounts_file() -> Path:
    return DATA / "accounts.json"


def load_accounts() -> list:
    f = accounts_file()
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            return []
    return []


def save_accounts(accounts: list) -> None:
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        accounts_file().write_text(json.dumps(accounts, ensure_ascii=False, indent=2), "utf-8")
