# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"D:\启动器\core\mirror_web.py")
t = p.read_text(encoding="utf-8")
marker = '<h2>Java 运行时</h2>'
block = '''<h2>手机版推荐</h2>
<div class="card" style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
  <div style="flex:1 1 260px"><b style="font-size:18px">Minecraft 1.20.1 · 手机优化</b>
  <div class="sub">已预置客户端、依赖库和资源，手机版可直接安装；Java 17 已内置在 APK。</div></div>
  <button onclick="install('1.20.1')">安装到启动器</button>
</div>
<h2>Java 运行时</h2>'''
if "手机版推荐" not in t:
    if marker not in t:
        raise SystemExit("marker missing")
    t = t.replace(marker, block, 1)
p.write_text(t, encoding="utf-8", newline="\n")
print("pc mobile card added")
