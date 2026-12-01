"""镜像站首页 HTML（PC 内置镜像用）。"""
HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MCLite 镜像站</title>
<style>
:root{--bg:#070d0a;--panel:#0f1c15;--line:#1d3a2a;--green:#6ee7a0;--text:#e6f7ec;--muted:#88a895}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(900px 500px at 10% -10%,#12351f,transparent 60%),var(--bg);color:var(--text);font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif}
header{padding:26px 6vw 18px;border-bottom:1px solid var(--line)}
h1{margin:0;font-size:26px;letter-spacing:.5px}h1 span{color:var(--green)}
.sub{color:var(--muted);margin-top:4px}
main{max-width:1180px;margin:0 auto;padding:22px 6vw 60px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px}
.card b{display:block;font-size:22px;color:var(--green)}
.tools{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0}
input{flex:1 1 260px;background:#08120d;border:1px solid var(--line);color:var(--text);border-radius:9px;padding:9px 12px;font-size:13px;outline:none}
input:focus{border-color:var(--green)}
button{background:var(--green);color:#04140b;border:0;border-radius:9px;padding:9px 14px;font-weight:700;cursor:pointer}
button.ghost{background:#13251b;color:var(--text);border:1px solid var(--line)}
h2{font-size:17px;margin:24px 0 10px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:8px 9px;border-bottom:1px solid #14271c}
th{color:var(--muted);font-weight:600;position:sticky;top:0;background:#0b1610}
tr:hover td{background:#0d1b14}
button.mini{background:#173a26;color:#bfffd3;border:1px solid #2b6a43;border-radius:6px;padding:3px 8px;font-size:11px;cursor:pointer;margin-left:6px}
a{color:var(--green);text-decoration:none}a:hover{text-decoration:underline}
.tag{display:inline-block;padding:1px 7px;border-radius:6px;border:1px solid var(--line);color:var(--muted);font-size:11px}
.java{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}
.note{background:#0c1a13;border:1px solid var(--line);border-radius:12px;padding:14px;color:var(--muted);font-size:12.5px;margin-top:18px}
code{font-family:ui-monospace,Consolas,monospace;color:#b9ffd1}
</style></head><body>
<header><h1>MCLite <span>镜像站</span></h1>
<div class="sub">Minecraft Java 版本 / 依赖库 / 资源 / Java 运行时 · 局域网自建镜像</div></header>
<main>
<div class="cards">
  <div class="card">版本 JSON<b id="cVer">—</b></div>
  <div class="card">已缓存客户端<b id="cJar">—</b></div>
  <div class="card">已缓存依赖库<b id="cLib">—</b></div>
  <div class="card">Java 运行时<b id="cJava">—</b></div>
</div>
<div class="tools">
  <input id="addr" readonly>
  <button onclick="copyAddr()">复制镜像地址</button>
  <button class="ghost" onclick="load()">刷新</button>
</div>
<h2>手机版推荐</h2>
<div class="card" style="display:flex;align-items:center;gap:14px;flex-wrap:wrap">
  <div style="flex:1 1 260px"><b style="font-size:18px">Minecraft 1.20.1 · 手机优化</b>
  <div class="sub">已预置客户端、依赖库和资源，手机版可直接安装；Java 17 已内置在 APK。</div></div>
  <button onclick="install('1.20.1')">安装到启动器</button>
</div>
<h2>手机版专区（全部正式版）</h2>
<div class="java" id="mobileList"><div class="card">加载中…</div></div>
<h2>Java 运行时</h2><div class="java" id="java">加载中…</div>
<h2>游戏版本</h2>
<div class="tools"><input id="q" placeholder="搜索版本，例如 1.20.1 / 1.8.9" oninput="render()">
<span class="tag" id="count"></span></div>
<div style="max-height:62vh;overflow:auto;border:1px solid var(--line);border-radius:12px">
<table><thead><tr><th>版本</th><th>类型</th><th>发布时间</th><th>文件</th></tr></thead><tbody id="rows"></tbody></table>
</div>
<div class="note">
  <b>手机版怎么用：</b>手机和电脑连同一个 WiFi → 手机「设置 → 自建镜像源 → 自动发现」；
  或在镜像地址栏填本页地址。版本 JSON、客户端、依赖库、资源会优先从这台机器取，缺的自动缓存。<br>
  <b>浏览器直接下载：</b>点版本右侧的「JSON / 客户端」即可；Java 运行时点上面的文件。
</div>
</main>
<script>
let all=[];
const $=s=>document.querySelector(s);
async function load(){
  try{
    const h=await (await fetch('health')).json();
    $('#cVer').textContent=h.versionJsons||0;
    $('#cJar').textContent=h.clientJars||0;
    $('#cLib').textContent=h.libraries||0;
    $('#cJava').textContent=(h.java||[]).length;
    $('#addr').value=h.url||location.origin;
    const box=$('#java');
    box.innerHTML=(h.java||[]).length?(h.java||[]).map(n=>`<div class="card"><a href="java/${encodeURIComponent(n)}">${n}</a><div class="sub">点击下载</div></div>`).join(''):'<div class="card">还没有 Java 文件，先运行 --sync-java</div>';
    const m=await (await fetch('mc/game/version_manifest_v2.json')).json();
    all=(m.versions||[]).map(v=>({id:v.id,type:v.type,time:(v.releaseTime||v.time||'').slice(0,10)}));
    $('#count').textContent=all.length+' 个版本';
    render();
  }catch(e){$('#rows').innerHTML='<tr><td colspan="4">加载失败：'+e+'</td></tr>'}
}
function render(){
  const q=($('#q').value||'').toLowerCase();
  const rows=all.filter(v=>!q||v.id.toLowerCase().includes(q));
  $('#rows').innerHTML=rows.map(v=>`<tr><td><b>${v.id}</b></td><td><span class="tag">${v.type}</span></td><td>${v.time}</td>
  <td><a href="version/${encodeURIComponent(v.id)}/json" target="_blank">JSON</a> · <a href="version/${encodeURIComponent(v.id)}/client">客户端</a><button class="mini" onclick="install('${v.id}')">安装到启动器</button></td></tr>`).join('');
}
function copyAddr(){navigator.clipboard&&navigator.clipboard.writeText($('#addr').value)}
function install(id){
  if(window.parent!==window){window.parent.postMessage({type:'mclite-install',version:id},'*');}
  else {window.open('version/'+encodeURIComponent(id)+'/json','_blank');}
}
load();
fetch('mobile_versions.json').then(r=>r.json()).then(m=>{
  const box=document.getElementById('mobileList');
  const list=m.versions||[];
  box.innerHTML=list.length?list.map(id=>`<div class="card"><a href="version/${encodeURIComponent(id)}/json" target="_blank">${id}</a>
    <button class="mini" onclick="install('${id}')">安装到启动器</button></div>`).join(''):'<div class="card">还没有手机版清单</div>';
}).catch(()=>{});
</script></body></html>"""
