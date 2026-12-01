# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"D:\启动器\web\index.html")
t = p.read_text(encoding="utf-8")
# Remove stray single-quote lines produced by earlier shell edits
t = "\n".join(line for line in t.splitlines() if line.strip() != "'")
start = t.find('<div class="modal-mask" id="mirrorMask"')
if start < 0:
    raise SystemExit("modal missing")
end = t.find("</div>\n'</body>", start)
# The modal ends with three closing divs; locate its explicit end marker
end_marker = '<iframe id="mirrorFrame" title="MCLite 镜像站" style="flex:1;width:100%;border:0;background:#fff"></iframe>\n  </div>\n</div>'
end = t.find(end_marker, start)
if end < 0:
    raise SystemExit("modal end missing")
end += len(end_marker)
modal = t[start:end]
t = t[:start] + t[end:]
# Insert modal before app.js
script = '<script src="app.js"></script>'
if script not in t:
    raise SystemExit("script marker missing")
t = t.replace(script, modal + "\n\n" + script, 1)
# clean possible leftovers
t = t.replace("</body>\n'", "</body>")
p.write_text(t, encoding="utf-8", newline="\n")
print("moved modal")
