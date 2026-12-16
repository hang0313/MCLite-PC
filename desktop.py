"""MCLite 桌面入口 —— 打包为 exe 后双击运行，使用原生 WebView 窗口。

不依赖外部浏览器，界面内嵌在系统窗口里；Python 后端在后台线程中提供本地服务。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config  # noqa: E402
from launcher import Handler  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> None:
    config.ensure_dirs()

    # 镜像服务合在启动器里：手机和 PC 在同一 WiFi 时自动发现。
    try:
        from core import mirror_service
        mirror_service.start(config.ROOT / "mirror_data", 8723)
    except Exception as e:  # noqa: BLE001
        print(f"[mirror] 未启动（端口被占用或数据缺失）：{e}")

    port = free_port()

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    import webview

    class Api:
        """暴露给前端 JS 的原生能力。"""
        _browser_windows = []

        def open_browser(self, url: str, title: str = "基岩版模组商店"):
            """在应用内打开内嵌浏览器窗口浏览模组站。"""
            if not str(url).startswith(("https://", "http://")):
                return {"ok": False, "error": "无效的网址"}
            try:
                w = webview.create_window(
                    title or "模组商店", url,
                    width=1180, height=800, min_size=(900, 600),
                    background_color="#ffffff", resizable=True,
                )
                Api._browser_windows.append(w)
                return {"ok": True}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}

        def open_external(self, url: str):
            """用系统浏览器打开（兜底）。"""
            import webbrowser
            try:
                webbrowser.open(url)
                return {"ok": True}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}

        def copy_text(self, text: str):
            """WebView 里 navigator.clipboard 不可靠，复制直接走系统剪贴板。"""
            try:
                from core import clipboard
                ok = clipboard.set_text(text)
                return {"ok": bool(ok), "error": "" if ok else "系统剪贴板被占用"}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}

    api = Api()
    webview.create_window(
        "MCLite · 我的世界启动器",
        f"http://127.0.0.1:{port}/",
        js_api=api,
        width=1240,
        height=820,
        min_size=(1000, 640),
        background_color="#0d1014",
        resizable=True,
    )
    webview.start()
    # 关闭窗口时顺手结束陶瓦子进程，避免下次端口锁残留
    try:
        from core import terracotta
        terracotta.stop()
    except Exception:
        pass
    # webview 窗口关闭后，后台服务线程随进程一起结束
    os._exit(0)


if __name__ == "__main__":
    main()
