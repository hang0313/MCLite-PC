"""世界时光机：启动前自动快照存档，支持时间线回滚。

不是普通的「备份文件夹」：
- 每次启动前自动留档
- 用文件大小 + 修改时间做指纹，世界没变就不重复备份
- 回滚前会再留一份 safety 快照，避免回滚本身把当前进度弄丢
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import config

BACKUP_DIR = config.DATA / "backups" / "saves"
INDEX_FILE = BACKUP_DIR / "index.json"
LOCK = threading.RLock()
MAX_AUTO = 12
MAX_TOTAL = 40


def _load_index() -> dict:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("snapshots"), list):
            return data
    except Exception:
        pass
    return {"snapshots": []}


def _save_index(data: dict) -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INDEX_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(INDEX_FILE)


def saves_dir() -> Path:
    return config.game_dir() / "saves"


def _fingerprint(saves: Path) -> str:
    h = hashlib.sha1()
    if not saves.is_dir():
        return ""
    for p in sorted(saves.rglob("*")):
        if not p.is_file():
            continue
        if p.name == "session.lock":
            continue
        try:
            st = p.stat()
            rel = p.relative_to(saves).as_posix()
            h.update(f"{rel}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8"))
        except OSError:
            continue
    return h.hexdigest()


def _worlds(saves: Path) -> list[str]:
    if not saves.is_dir():
        return []
    return sorted(p.name for p in saves.iterdir() if p.is_dir() and (p / "level.dat").is_file())


def _zip_saves(dest: Path, saves: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(saves.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(saves)
            z.write(p, Path("saves") / rel)
    tmp.replace(dest)


def list_snapshots() -> dict:
    with LOCK:
        data = _load_index()
        items = []
        for s in data["snapshots"]:
            f = BACKUP_DIR / str(s.get("file", ""))
            if not f.is_file():
                continue
            s = dict(s)
            s["path"] = str(f)
            s["size"] = f.stat().st_size
            items.append(s)
        items.sort(key=lambda x: x.get("created", ""), reverse=True)
        return {
            "ok": True,
            "dir": str(BACKUP_DIR),
            "auto": bool(config.load().get("auto_backup", True)),
            "snapshots": items,
            "count": len(items),
            "savesDir": str(saves_dir()),
        }


def create(kind: str = "manual", force: bool = False) -> dict:
    """创建快照。kind: auto / manual / before-restore。"""
    saves = saves_dir()
    if not saves.is_dir() or not any(saves.rglob("*")):
        return {"ok": True, "skipped": True, "reason": "还没有存档"}
    fp = _fingerprint(saves)
    with LOCK:
        data = _load_index()
        last = next((s for s in data["snapshots"] if s.get("kind") == "auto"), None)
        if kind == "auto" and not force and last and last.get("fingerprint") == fp:
            return {"ok": True, "skipped": True, "reason": "存档没有变化",
                    "snapshot": last}
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        pid = f"{stamp}-{kind}"
        name = f"{pid}.zip"
        dest = BACKUP_DIR / name
        n = 1
        while dest.exists():
            name = f"{stamp}-{kind}-{n}.zip"
            dest = BACKUP_DIR / name
            n += 1
        _zip_saves(dest, saves)
        item = {
            "id": pid if not dest.name.startswith(f"{pid}-") else dest.stem,
            "file": name,
            "kind": kind,
            "created": datetime.now().isoformat(timespec="seconds"),
            "createdText": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "size": dest.stat().st_size,
            "worlds": _worlds(saves),
            "fingerprint": fp,
        }
        data["snapshots"].insert(0, item)
        # 保留：自动快照最多 12 份；总量最多 40；手动不主动删
        autos = [s for s in data["snapshots"] if s.get("kind") == "auto"]
        for old in autos[MAX_AUTO:]:
            try:
                (BACKUP_DIR / old["file"]).unlink(missing_ok=True)
            except OSError:
                pass
            data["snapshots"].remove(old)
        if len(data["snapshots"]) > MAX_TOTAL:
            for old in data["snapshots"][MAX_TOTAL:]:
                try:
                    (BACKUP_DIR / old["file"]).unlink(missing_ok=True)
                except OSError:
                    pass
                data["snapshots"].remove(old)
        _save_index(data)
        item["path"] = str(dest)
        return {"ok": True, "skipped": False, "snapshot": item}


def restore(snapshot_id: str) -> dict:
    with LOCK:
        data = _load_index()
        item = next((s for s in data["snapshots"] if s.get("id") == snapshot_id), None)
        if not item:
            raise ValueError("快照不存在")
        src = BACKUP_DIR / item["file"]
        if not src.is_file():
            raise ValueError("快照文件已丢失")
        saves = saves_dir()
        # 回滚前先留一份，避免回滚把当前世界覆盖掉
        try:
            create("before-restore", True)
        except Exception:
            pass
        tmp = BACKUP_DIR / f".restore-{int(time.time())}"
        old = BACKUP_DIR / f".old-{int(time.time())}"
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(src) as z:
                for member in z.infolist():
                    target = (tmp / member.filename).resolve()
                    base = tmp.resolve()
                    if target != base and base not in target.parents:
                        raise ValueError("快照包含非法路径")
                    z.extract(member, tmp)
            extracted = tmp / "saves"
            if not extracted.is_dir():
                raise ValueError("快照结构不正确")
            saves.parent.mkdir(parents=True, exist_ok=True)
            if saves.exists():
                shutil.move(str(saves), str(old))
            shutil.move(str(extracted), str(saves))
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.rmtree(old, ignore_errors=True)
            return {"ok": True, "restored": item, "worlds": _worlds(saves)}
        except Exception:
            if old.exists() and not saves.exists():
                shutil.move(str(old), str(saves))
            shutil.rmtree(tmp, ignore_errors=True)
            raise


def delete(snapshot_id: str) -> dict:
    with LOCK:
        data = _load_index()
        item = next((s for s in data["snapshots"] if s.get("id") == snapshot_id), None)
        if not item:
            raise ValueError("快照不存在")
        try:
            (BACKUP_DIR / item["file"]).unlink(missing_ok=True)
        except OSError:
            pass
        data["snapshots"].remove(item)
        _save_index(data)
        return {"ok": True, "deleted": snapshot_id}


def open_dir() -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(str(BACKUP_DIR))  # type: ignore[attr-defined]
    elif sys_platform() == "darwin":
        import subprocess
        subprocess.Popen(["open", str(BACKUP_DIR)])
    else:
        import subprocess
        subprocess.Popen(["xdg-open", str(BACKUP_DIR)])


def sys_platform() -> str:
    import sys
    return sys.platform


def auto_before_launch() -> dict:
    if not config.load().get("auto_backup", True):
        return {"ok": True, "skipped": True, "reason": "自动快照已关闭"}
    return create("auto")
