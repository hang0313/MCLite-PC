# -*- coding: utf-8 -*-
from pathlib import Path

p = Path(r"D:\启动器\core\mirror_web.py")
t = p.read_text(encoding="utf-8")

t = t.replace(
    "tr:hover td{background:#0d1b14}",
    "tr:hover td{background:#0d1b14}\n"
    "button.mini{background:#173a26;color:#bfffd3;border:1px solid #2b6a43;"
    "border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;margin-left:6px}",
)
old_row = (
    '  <td><a href="version/${encodeURIComponent(v.id)}/json" target="_blank">JSON</a>'
    ' · <a href="version/${encodeURIComponent(v.id)}/client">客户端</a></td></tr>`).join(\'\');'
)
new_row = (
    '  <td><a href="version/${encodeURIComponent(v.id)}/json" target="_blank">JSON</a>'
    ' · <a href="version/${encodeURIComponent(v.id)}/client">客户端</a>'
    '<button class="mini" onclick="install(\'${v.id}\')">安装到启动器</button></td></tr>`).join(\'\');'
)
if old_row not in t:
    print("row MISS")
t = t.replace(old_row, new_row)

old_fn = "function copyAddr(){navigator.clipboard&&navigator.clipboard.writeText($('#addr').value)}"
new_fn = (
    "function copyAddr(){navigator.clipboard&&navigator.clipboard.writeText($('#addr').value)}\n"
    "function install(id){\n"
    "  if(window.parent!==window){window.parent.postMessage({type:'mclite-install',version:id},'*');}\n"
    "  else {window.open('version/'+encodeURIComponent(id)+'/json','_blank');}\n"
    "}"
)
if old_fn not in t:
    print("fn MISS")
t = t.replace(old_fn, new_fn)
p.write_text(t, encoding="utf-8", newline="\n")
print("done")
