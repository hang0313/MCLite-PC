"""MCLite 自建镜像服务。

- 局域网 HTTP 镜像：Minecraft 版本清单 / 版本 JSON / 客户端 jar / 依赖库 /
  资源索引与资源对象 / Android Java 运行时。
- 首次请求不存在的文件时，会从 BMCLAPI 拉取并缓存到本地，之后直连镜像。
- 也支持用 `--sync-meta/--sync-java` 预先把版本清单和 Java 运行时补齐。
- UDP 8724 响应局域网发现，手机版启动时自动找到这个镜像。

用法：
    python mirror_server.py                 # 启动（自动补齐清单）
    python mirror_server.py --sync-meta     # 只同步全量版本清单/JSON
    python mirror_server.py --sync-java     # 只同步 Java 8/17/21
    python mirror_server.py --prefetch 1.21.4 1.20.1
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from .mirror_web import HTML
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
DATA = APP / "mirror_data"
UPSTREAM = "https://bmclapi2.bangbang93.com"
PORT = int(os.environ.get("MCLITE_MIRROR_PORT", "8723"))
DISCOVERY_PORT = int(os.environ.get("MCLITE_MIRROR_DISCOVERY", "8724"))
UA = "MCLiteMirror/1.0 (+lan)"
JAVA_FILES = {
    "jre8.tar.xz": ("https://github.com/StepanTheFlowey/Amethyst-Android/releases/download"
                    "/build-2/jre8-android-arm64-20260101-release.tar.xz", 27978260),
    "jre17.tar.xz": ("https://github.com/PojavLauncherTeam/android-openjdk-build-multiarch"
                     "/releases/download/jre17-ec28559/jre17-arm64-20210825-release.tar.xz", 38065004),
    "jre21.tar.xz": ("https://github.com/StepanTheFlowey/Amethyst-Android/releases/download"
                     "/build-2/jre21-android-arm64-20260104-release.tar.xz", 28668544),
}
META_LOCK = threading.Lock()
FETCH_GUARD = threading.Lock()
FETCH_LOCKS: dict[str, threading.Lock] = {}


# ============================================================
#  基础工具
# ============================================================

def ensure_dirs() -> None:
    for d in ("versions", "libraries", "assets/indexes", "assets/objects", "java", "runtime", "cache"):
        (DATA / d).mkdir(parents=True, exist_ok=True)


def configure(data_dir: str | Path | None = None, port: int | None = None) -> None:
    """由启动器调用：指定数据目录和端口。"""
    global DATA, PORT
    if data_dir:
        DATA = Path(data_dir)
    if port:
        PORT = int(port)
    ensure_dirs()


def start(data_dir: str | Path | None = None, port: int = 8723):
    """在启动器进程里启动镜像 HTTP + UDP 发现，返回 HTTPServer。

    端口被占用（例如独立镜像 exe 已开着）时抛 OSError，由调用方忽略即可。
    """
    configure(data_dir, port)
    if not (DATA / "manifest.json").is_file():
        print(f"[mirror] 数据目录还没有版本清单：{DATA}（可运行 --sync-meta 补齐）")
    threading.Thread(target=discovery_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"[mirror] 已启动 http://{lan_ip()}:{PORT}/  数据: {DATA}")
    return srv


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def fetch(url: str, dest: Path, timeout: int = 90) -> None:
    """下载到本地缓存；已有且非空就跳过。"""
    if dest.is_file() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    key = str(dest.resolve())
    with FETCH_GUARD:
        lock = FETCH_LOCKS.setdefault(key, threading.Lock())
    with lock:
        # 同一文件被多段 Range 请求同时命中时，只让第一个连接去上游，
        # 其它线程等它下完直接读缓存，避免多个 .tmp 互相覆盖。
        if dest.is_file() and dest.stat().st_size > 0:
            return
        tmp = dest.with_name(dest.name + ".tmp")
        last = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(1 << 18)
                        if not chunk:
                            break
                        f.write(chunk)
                if tmp.stat().st_size <= 0:
                    raise IOError("空文件")
                tmp.replace(dest)
                return
            except Exception as e:  # noqa: BLE001
                last = e
                try:
                    tmp.unlink()
                except OSError:
                    pass
                time.sleep(0.5 * (attempt + 1))
        raise IOError(f"下载失败 {url}: {last}")


def fetch_json(url: str) -> dict:
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(0.5 * (attempt + 1))
    return {}


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return "127.0.0.1"


def all_lan_ips() -> list[str]:
    ips = set()
    try:
        for host in socket.gethostbyname_ex(socket.gethostname())[2]:
            ips.add(host)
    except Exception:
        pass
    ips.add(lan_ip())
    return sorted(i for i in ips if not i.startswith("127."))


# ============================================================
#  元数据 / 改写
# ============================================================

def manifest_raw() -> dict:
    path = DATA / "manifest.json"
    if not path.is_file():
        with META_LOCK:
            if not path.is_file():
                write_json(path, fetch_json(UPSTREAM + "/mc/game/version_manifest_v2.json"))
    return read_json(path, {}) or {}


def version_raw(vid: str) -> dict:
    path = DATA / "versions" / f"{vid}.json"
    if not path.is_file():
        with META_LOCK:
            if not path.is_file():
                write_json(path, fetch_json(UPSTREAM + f"/version/{urllib.parse.quote(vid)}/json"))
    return read_json(path, {}) or {}


def rewrite_manifest(raw: dict, base: str) -> dict:
    out = dict(raw)
    versions = []
    for v in raw.get("versions", []):
        one = dict(v)
        one["url"] = f"{base}/version/{urllib.parse.quote(str(v.get('id', '')))}/json"
        versions.append(one)
    out["versions"] = versions
    return out


def rewrite_version(raw: dict, vid: str, base: str) -> dict:
    """把 Mojang 下载地址全部改到本镜像。"""
    out = json.loads(json.dumps(raw))
    dl = out.get("downloads")
    if isinstance(dl, dict) and isinstance(dl.get("client"), dict):
        dl["client"]["url"] = f"{base}/version/{urllib.parse.quote(vid)}/client"

    for lib in out.get("libraries", []) or []:
        if not isinstance(lib, dict):
            continue
        downloads = lib.get("downloads") or {}
        art = downloads.get("artifact")
        if isinstance(art, dict) and art.get("path"):
            art["url"] = f"{base}/maven/{urllib.parse.quote(art['path'])}"
        for key, cls in (downloads.get("classifiers") or {}).items():
            if isinstance(cls, dict) and cls.get("path"):
                cls["url"] = f"{base}/maven/{urllib.parse.quote(cls['path'])}"
        # 少数老版本用 name 字段拼 maven 路径
        if not art and lib.get("name"):
            parts = str(lib["name"]).split(":")
            if len(parts) == 3:
                group, name, ver = parts
                path = group.replace(".", "/") + "/" + name + "/" + ver + "/" + name + "-" + ver + ".jar"
                lib["url"] = f"{base}/maven/{urllib.parse.quote(path)}"

    ai = out.get("assetIndex")
    if isinstance(ai, dict) and ai.get("id"):
        ai["url"] = f"{base}/assets/indexes/{urllib.parse.quote(str(ai['id']))}.json"
    return out


def status() -> dict:
    versions = list((DATA / "versions").glob("*.json"))
    jars = [p for p in (DATA / "versions").glob("*.jar")]
    libs = [p for p in (DATA / "libraries").rglob("*") if p.is_file()]
    java = [p.name for p in (DATA / "java").glob("*")
            if p.is_file() and not p.name.endswith(".tmp")]
    return {
        "ok": True,
        "name": "MCLite 镜像源",
        "versionJsons": len(versions),
        "clientJars": len(jars),
        "libraries": len(libs),
        "java": java,
        "url": f"http://{lan_ip()}:{PORT}",
        "uptime": int(time.time() - START),
    }


START = time.time()


# ============================================================
#  HTTP
# ============================================================

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.route(False)

    def do_GET(self):
        self.route(True)

    # ---- 响应 ----

    def raw(self, body: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def html(self, text: str, code: int = 200):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
    def json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def file(self, path: Path, ctype: str = "application/octet-stream"):
        try:
            size = path.stat().st_size
        except OSError:
            return self.json({"ok": False, "error": "文件不存在"}, 404)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d+)-(\d*)", rng)
            if not m:
                return self.json({"ok": False, "error": "Range 不合法"}, 416)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
            if start >= size:
                return self.json({"ok": False, "error": "Range 越界"}, 416)
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 18, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)

    # ---- 路由 ----

    def route(self, _body: bool):
        try:
            path = urllib.parse.urlparse(self.path).path
            host = self.headers.get("Host") or f"127.0.0.1:{PORT}"
            base = "http://" + host

            if path in ("/health", "/mirror/status"):
                return self.json(status())
            if path == "/mc/game/version_manifest_v2.json":
                return self.json(rewrite_manifest(manifest_raw(), base))
            if path == "/mobile_versions.json":
                f = DATA / "mobile_versions.json"
                if f.is_file():
                    body = f.read_bytes()
                    return self.raw(body, "application/json; charset=utf-8")
                return self.json({"count": 0, "versions": []})
            if path.startswith("/version/"):
                return self.version_route(path, base)
            if path.startswith("/maven/"):
                return self.maven_route(path)
            if path.startswith("/assets/indexes/"):
                return self.asset_index_route(path)
            if path.startswith("/assets/"):
                return self.asset_object_route(path)
            if path.startswith("/java/"):
                return self.java_route(path)
            if path == "/":
                return self.html(HTML)
            return self.json({"ok": False, "error": "未找到 " + path}, 404)
        except Exception as e:  # noqa: BLE001
            try:
                return self.json({"ok": False, "error": str(e)}, 500)
            except Exception:
                return

    def version_route(self, path: str, base: str):
        parts = path.strip("/").split("/")
        # /version/<id>/json | /version/<id>/client
        if len(parts) != 3 or parts[0] != "version":
            return self.json({"ok": False, "error": "路径不合法"}, 404)
        vid = urllib.parse.unquote(parts[1])
        kind = parts[2]
        if kind == "json":
            raw = version_raw(vid)
            if not raw:
                return self.json({"ok": False, "error": "版本不存在"}, 404)
            return self.json(rewrite_version(raw, vid, base))
        if kind == "client":
            dest = DATA / "versions" / f"{vid}.jar"
            if not dest.is_file():
                fetch(UPSTREAM + f"/version/{urllib.parse.quote(vid)}/client", dest, timeout=180)
            return self.file(dest, "application/java-archive")
        return self.json({"ok": False, "error": "未知版本资源"}, 404)

    def maven_route(self, path: str):
        rel = urllib.parse.unquote(path[len("/maven/"):])
        if not rel or ".." in rel:
            return self.json({"ok": False, "error": "路径不合法"}, 400)
        dest = DATA / "libraries" / rel
        if not dest.is_file():
            fetch(UPSTREAM + "/maven/" + rel, dest, timeout=120)
        return self.file(dest, "application/java-archive")

    def asset_index_route(self, path: str):
        name = urllib.parse.unquote(path[len("/assets/indexes/"):])
        if not name or "/" in name or ".." in name:
            return self.json({"ok": False, "error": "路径不合法"}, 400)
        dest = DATA / "assets" / "indexes" / name
        if not dest.is_file():
            fetch(UPSTREAM + "/assets/indexes/" + name, dest, timeout=60)
        return self.file(dest, "application/json")

    def asset_object_route(self, path: str):
        rel = urllib.parse.unquote(path[len("/assets/"):])
        if not re.match(r"^[0-9a-f]{2}/[0-9a-f]{40}$", rel):
            return self.json({"ok": False, "error": "资源路径不合法"}, 400)
        dest = DATA / "assets" / "objects" / rel
        if not dest.is_file():
            fetch(UPSTREAM + "/assets/" + rel, dest, timeout=90)
        return self.file(dest, "application/octet-stream")

    def java_route(self, path: str):
        name = os.path.basename(urllib.parse.unquote(path[len("/java/"):]))
        dest = DATA / "java" / name
        if not dest.is_file():
            return self.json({"ok": False, "error": "镜像里没有 " + name}, 404)
        return self.file(dest, "application/x-xz")


# ============================================================
#  局域网发现
# ============================================================

def discovery_loop():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", DISCOVERY_PORT))
    except Exception as e:  # noqa: BLE001
        print(f"[discovery] 绑定 {DISCOVERY_PORT} 失败：{e}")
        return
    print(f"[discovery] UDP {DISCOVERY_PORT} 已就绪")
    while True:
        try:
            data, addr = sock.recvfrom(4096)
            if not data.startswith(b"MCLITE_DISCOVER"):
                continue
            reply = json.dumps({
                "ok": True, "name": "MCLite 镜像源",
                "url": f"http://{lan_ip()}:{PORT}",
            }).encode("utf-8")
            sock.sendto(reply, addr)
        except Exception:
            continue


# ============================================================
#  同步工具
# ============================================================

def sync_meta(workers: int = 16) -> None:
    ensure_dirs()
    man = fetch_json(UPSTREAM + "/mc/game/version_manifest_v2.json")
    write_json(DATA / "manifest.json", man)
    ids = [v.get("id") for v in man.get("versions", []) if v.get("id")]
    print(f"[meta] 版本 {len(ids)} 个，开始同步 JSON…")

    def one(vid: str):
        dest = DATA / "versions" / f"{vid}.json"
        if dest.is_file() and dest.stat().st_size > 0:
            return vid, True
        try:
            fetch(UPSTREAM + f"/version/{urllib.parse.quote(vid)}/json", dest, timeout=60)
            return vid, True
        except Exception as e:  # noqa: BLE001
            return vid, str(e)

    done = 0
    failed = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(one, v) for v in ids]):
            vid, ok = fut.result()
            done += 1
            if ok is not True:
                failed.append(vid)
            if done % 50 == 0 or done == len(ids):
                print(f"[meta] {done}/{len(ids)} 失败 {len(failed)}")
    print(f"[meta] 完成：{len(ids) - len(failed)}/{len(ids)}")


def sync_java() -> None:
    ensure_dirs()
    for name, (url, size) in JAVA_FILES.items():
        dest = DATA / "java" / name
        if dest.is_file() and dest.stat().st_size == size:
            print(f"[java] {name} 已存在")
            continue
        print(f"[java] 下载 {name} ({size / 1048576:.1f} MB)…")
        try:
            fetch(url, dest, timeout=300)
            print(f"[java] {name} 完成 {dest.stat().st_size} 字节")
        except Exception as e:  # noqa: BLE001
            print(f"[java] {name} 失败：{e}")


def prefetch_version(vid: str, with_assets: bool = False) -> None:
    ensure_dirs()
    raw = fetch_json(UPSTREAM + f"/version/{urllib.parse.quote(vid)}/json")
    if not raw:
        print(f"[prefetch] {vid} 版本 JSON 拉取失败")
        return
    write_json(DATA / "versions" / f"{vid}.json", raw)
    # client
    try:
        dest = DATA / "versions" / f"{vid}.jar"
        if not dest.is_file():
            print(f"[prefetch] {vid} 客户端 jar")
            fetch(UPSTREAM + f"/version/{urllib.parse.quote(vid)}/client", dest, timeout=180)
    except Exception as e:  # noqa: BLE001
        print(f"[prefetch] {vid} jar 失败：{e}")
    # libraries
    libs = []
    for lib in raw.get("libraries", []) or []:
        downloads = lib.get("downloads") or {}
        for key in ("artifact",):
            art = downloads.get(key)
            if isinstance(art, dict) and art.get("path") and art.get("url"):
                libs.append(art["path"])
        for cls in (downloads.get("classifiers") or {}).values():
            if isinstance(cls, dict) and cls.get("path"):
                libs.append(cls["path"])
    print(f"[prefetch] {vid} 依赖库 {len(libs)} 个")
    for rel in libs:
        dest = DATA / "libraries" / rel
        if dest.is_file():
            continue
        try:
            fetch(UPSTREAM + "/maven/" + rel, dest, timeout=90)
        except Exception as e:  # noqa: BLE001
            print(f"[prefetch] 库失败 {rel}: {e}")
    # asset index
    ai = raw.get("assetIndex") or {}
    if ai.get("id"):
        name = f"{ai['id']}.json"
        dest = DATA / "assets" / "indexes" / name
        if not dest.is_file():
            try:
                fetch(UPSTREAM + "/assets/indexes/" + name, dest, timeout=60)
            except Exception as e:  # noqa: BLE001
                print(f"[prefetch] 资源索引失败：{e}")
        if with_assets and dest.is_file():
            idx = read_json(dest, {}) or {}
            objs = list((idx.get("objects") or {}).values())
            print(f"[prefetch] {vid} 资源对象 {len(objs)} 个")
            for o in objs:
                h = o.get("hash") or ""
                if len(h) < 2:
                    continue
                rel = f"{h[:2]}/{h}"
                fp = DATA / "assets" / "objects" / rel
                if fp.is_file():
                    continue
                try:
                    fetch(UPSTREAM + "/assets/" + rel, fp, timeout=60)
                except Exception:
                    pass


POPULAR = ["1.21.4", "1.21.1", "1.20.1", "1.20.4", "1.19.4", "1.18.2",
           "1.17.1", "1.16.5", "1.12.2", "1.8.9", "1.7.10"]


def main() -> None:
    global PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync-meta", action="store_true")
    ap.add_argument("--sync-java", action="store_true")
    ap.add_argument("--prefetch", nargs="*", default=[])
    ap.add_argument("--popular", action="store_true")
    ap.add_argument("--with-assets", action="store_true")
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()

    PORT = args.port
    ensure_dirs()

    if args.sync_meta:
        sync_meta()
        return
    if args.sync_java:
        sync_java()
        return
    if args.prefetch or args.popular:
        ids = list(args.prefetch)
        if args.popular:
            ids += POPULAR
        for vid in dict.fromkeys(ids):
            prefetch_version(vid, args.with_assets)
        return

    # 启动前保证有清单；没有就同步一次（只清单，不阻塞太久）
    if not (DATA / "manifest.json").is_file():
        try:
            sync_meta()
        except Exception as e:  # noqa: BLE001
            print(f"[meta] 初始化失败：{e}")

    ip = lan_ip()
    print("=" * 60)
    print("  MCLite 镜像源")
    print(f"  数据目录 : {DATA}")
    print(f"  本机地址 : http://{ip}:{PORT}/")
    for extra in all_lan_ips():
        if extra != ip:
            print(f"  其它网卡 : http://{extra}:{PORT}/")
    print(f"  健康检查 : http://{ip}:{PORT}/health")
    print(f"  局域网发现 : UDP {DISCOVERY_PORT}")
    print("=" * 60)

    threading.Thread(target=discovery_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()