# -*- coding: utf-8 -*-
from pathlib import Path

# 1) mirror_service: serve mobile_versions.json
p = Path(r"D:\启动器\core\mirror_service.py")
t = p.read_text(encoding="utf-8")
old = '''            if path == "/mc/game/version_manifest_v2.json":
                return self.json(rewrite_manifest(manifest_raw(), base))'''
new = '''            if path == "/mc/game/version_manifest_v2.json":
                return self.json(rewrite_manifest(manifest_raw(), base))
            if path == "/mobile_versions.json":
                f = DATA / "mobile_versions.json"
                if f.is_file():
                    body = f.read_bytes()
                    return self.raw(body, "application/json; charset=utf-8")
                return self.json({"count": 0, "versions": []})'''
if old not in t:
    print("route marker missing")
t = t.replace(old, new)
# add raw helper before html
marker = "    def html(self, text: str, code: int = 200):"
helper = '''    def raw(self, body: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

'''
if helper not in t and marker in t:
    t = t.replace(marker, helper + marker, 1)
p.write_text(t, encoding="utf-8", newline="\n")

# 2) site: add mobile all-versions section + JS
p = Path(r"D:\启动器\core\mirror_web.py")
t = p.read_text(encoding="utf-8")
marker = '<h2>Java 运行时</h2>'
block = '''<h2>手机版专区（全部正式版）</h2>
<div class="java" id="mobileList"><div class="card">加载中…</div></div>
<h2>Java 运行时</h2>'''
if "手机版专区" not in t:
    if marker not in t:
        print("mobile section marker missing")
    t = t.replace(marker, block, 1)
old_js = "load();\n</script>"
new_js = '''load();
fetch('mobile_versions.json').then(r=>r.json()).then(m=>{
  const box=document.getElementById('mobileList');
  const list=m.versions||[];
  box.innerHTML=list.length?list.map(id=>`<div class="card"><a href="version/${encodeURIComponent(id)}/json" target="_blank">${id}</a>
    <button class="mini" onclick="install('${id}')">安装到启动器</button></div>`).join(''):'<div class="card">还没有手机版清单</div>';
}).catch(()=>{});
</script>'''
if "mobile_versions.json" not in t:
    if old_js not in t:
        print("js marker missing")
    t = t.replace(old_js, new_js, 1)
p.write_text(t, encoding="utf-8", newline="\n")
print("pc site mobile list done")
