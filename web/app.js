/* ===== MCLite Launcher 前端逻辑 ===== */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const state = {
    status: null,
    accounts: [],
    versions: [],
    installed: [],
    java: [],
    config: {},
    currentAccount: "",
    launchVersion: "",
    verType: "release",
    modVersion: "",
    converting: false,
    bedLoaded: false,
    report: null,      // 当前选中版本的完整性报告
    repairing: false,
  };

  // ---------- 基础工具 ----------
  function toast(msg, kind = "") {
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    $("#toastWrap").appendChild(el);
    setTimeout(() => {
      el.style.transition = "opacity .3s, transform .3s";
      el.style.opacity = "0";
      el.style.transform = "translateX(14px)";
      setTimeout(() => el.remove(), 320);
    }, kind === "err" ? 5200 : 3000);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.body ? "POST" : "GET",
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    let data;
    try {
      data = await res.json();
    } catch {
      throw new Error(`服务返回异常 (${res.status})`);
    }
    if (!res.ok || data.ok === false) throw new Error(data.error || `请求失败 (${res.status})`);
    return data;
  }

  async function streamPost(url, body, onEvent) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (!res.ok) {
      const j = await res.json().catch(() => ({}));
      throw new Error(j.error || `请求失败 (${res.status})`);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        let ev;
        try { ev = JSON.parse(line); } catch { continue; }
        onEvent(ev);
      }
    }
  }

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));

  function logLine(text, cls = "") {
    const box = $("#launchLog");
    const d = document.createElement("div");
    if (cls) d.className = "ln-" + cls;
    d.textContent = text;
    box.appendChild(d);
    while (box.childElementCount > 800) box.removeChild(box.firstChild);
    box.scrollTop = box.scrollHeight;
  }

  function setAvatar(el, acc) {
    el.style.backgroundImage = "";
    el.classList.remove("skin-face");
    el.textContent = (acc?.name || "?")[0]?.toUpperCase() || "?";
    if (!acc) return;
    const url = acc.skin || `https://mc-heads.net/avatar/${encodeURIComponent(acc.name)}/64`;
    // 原始皮肤图（本地自定义 / 皮肤站纹理）需要裁剪出脸部
    const rawSkin = !!acc.skin && !/mc-heads\.net/.test(acc.skin);
    const img = new Image();
    img.onload = () => {
      if (rawSkin) el.classList.add("skin-face");
      el.style.backgroundImage = `url("${url}")`;
      el.textContent = "";
    };
    img.src = url;
  }

  // ---------- 页面切换 ----------
  function gotoPage(name, push) {
    const btn = $$(".nav-item").find((b) => b.dataset.page === name);
    const page = $("#page-" + name);
    if (!btn || !page) {
      if (typeof toast === "function") toast("页面不存在：" + name, "err");
      return false;
    }
    $$(".nav-item").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    // 先清掉所有页面的内联 display，避免旧代码或缓存把页面永久藏住
    $$(".page").forEach((p) => {
      p.classList.remove("active");
      p.style.display = "";
    });
    page.classList.add("active");
    page.style.display = "block";
    const main = $(".main");
    if (main) main.scrollTop = 0;
    if (name === "mods") refreshMods();
    if (name === "modpack") loadPacks();
    if (name === "dev") loadDevProjects();
    if (name === "bedrock") loadBedrock();
    if (name === "settings") renderSettings();
    if (name === "doctor") loadDoctor();
    if (name === "backup") loadBackups();
    if (name === "accounts") renderAccounts();
    if (name === "multiplayer") loadMultiplayer();
    if (name === "versions" && !state.versions.length) loadVersions();
    if (push) history.replaceState(null, "", "?page=" + name);
    return true;
  }

  $$(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => gotoPage(btn.dataset.page, true));
  });

  // 游戏内菜单（手机版）可直接调用
  window.mcliteOpenPage = (name) => gotoPage(name, true);

  // ---------- 状态 ----------
  async function loadStatus() {
    try {
      const s = await api("/api/status");
      state.status = s;
      state.accounts = s.accounts || [];
      state.installed = s.versions || [];
      state.java = s.java || [];
      state.config = s.config || {};
      if (!state.currentAccount) {
        state.currentAccount = s.config.last_account || state.accounts[0]?.id || "";
      }
      renderHome();
      renderSideAccount();
      renderSettings();
      renderAccounts();
      maybeShowSupport(s);
    } catch (e) {
      toast("无法连接启动器后端：" + e.message, "err");
    }
  }

  function currentAccount() {
    return state.accounts.find((a) => a.id === state.currentAccount) || null;
  }

  function renderSideAccount() {
    const acc = currentAccount();
    $("#miniName").textContent = acc ? acc.name : "未登录";
    $("#miniType").textContent = acc
      ? (acc.type === "microsoft" ? "微软正版" : "离线账号")
      : "点击选择账号";
    setAvatar($("#miniAvatar"), acc);
  }

  function renderHome() {
    const sel = $("#launchVersion");
    const list = state.installed;
    const prev = state.launchVersion || sel.value;
    sel.innerHTML = "";
    if (!list.length) {
      sel.innerHTML = `<option value="">— 尚未安装任何版本 —</option>`;
    } else {
      for (const v of list) {
        const o = document.createElement("option");
        o.value = v.id;
        const loader = v.loader && v.loader !== "vanilla" ? ` [${v.loader}]` : "";
        o.textContent = v.id + loader + (v.complete === false ? "（缺文件）" : "");
        sel.appendChild(o);
      }
      const keep = list.find((v) => v.id === prev) ? prev : list[0].id;
      sel.value = keep;
      state.launchVersion = keep;
    }
    renderVerMeta();
    renderPlayHint();
    checkLaunchReady();

    const ready = list.filter((v) => v.complete !== false).length;
    $("#statVersions").textContent = ready;
    if (ready < list.length) {
      $("#statVersions").title = `共 ${list.length} 个版本，其中 ${list.length - ready} 个文件不全，点「补齐并启动」可以自动补`;
      $("#statVersions").style.color = "var(--amber)";
    } else {
      $("#statVersions").title = "";
      $("#statVersions").style.color = "";
    }
    $("#statJava").textContent = state.java.length;
    $("#statAccounts").textContent = state.accounts.length;
    $("#envDir").textContent = state.status?.gameDir || "-";
    const j = state.java[0];
    $("#envJava").textContent = j ? `Java ${j.major} · ${j.path}` : "未检测到 Java";

    const mem = state.config.memory || 4096;
    $("#memRange").value = mem;
    $("#memLabel").textContent = mem + " MB";

    refreshModCount();
  }

  function renderVerMeta() {
    const v = state.installed.find((x) => x.id === state.launchVersion);
    const box = $("#verMeta");
    if (!v) { box.innerHTML = ""; return; }
    const tags = [`<span>${esc(v.type)}</span>`];
    if (v.loader && v.loader !== "vanilla") tags.push(`<span>${esc(v.loader)}</span>`);
    if (!v.hasJar) tags.push(`<span style="color:#e8b04a">缺少客户端文件</span>`);
    else if (v.complete === false) tags.push(`<span style="color:#e8b04a">文件不全</span>`);
    box.innerHTML = tags.join("");
  }

  /** 问后端：这个版本缺不缺文件。缺的话主按钮改成「补齐并启动」。 */
  async function checkLaunchReady() {
    const vid = state.launchVersion;
    if (!vid) {
      state.report = null;
      renderPlayHint();
      return;
    }
    try {
      const d = await api(`/api/version/check?version=${encodeURIComponent(vid)}`);
      if (state.launchVersion !== vid) return;   // 期间又换了版本
      state.report = d.report;
    } catch {
      state.report = null;
    }
    renderPlayHint();
  }

  /** 等一个下载任务跑完：返回 {ok, error}。 */
  function waitTask(id, onTick) {
    return new Promise((resolve) => {
      const t0 = Date.now();
      const tick = async () => {
        if (Date.now() - t0 > 30 * 60 * 1000) return resolve({ ok: false, error: "等待超时" });
        try {
          const d = await api("/api/tasks");
          const t = (d.tasks || []).find((x) => x.id === id);
          if (t) {
            if (onTick) onTick(t);
            // tasks.py 的终态是 success / error / canceled，别写成 done
            if (t.status === "success") return resolve({ ok: true });
            if (t.status === "error") return resolve({ ok: false, error: t.error || "下载失败" });
            if (t.status === "canceled") return resolve({ ok: false, error: "已取消" });
          }
        } catch { /* 忽略瞬时错误，继续等 */ }
        setTimeout(tick, 700);
      };
      tick();
    });
  }

  /** 进了游戏再把贴图音效补上：不做这一步，缺的资源就永远缺着没人管。 */
  const bgFill = new Set();
  async function fillAssetsInBackground(version) {
    const r = state.report;
    if (!version || bgFill.has(version)) return;
    if (!r || !r.complete || !(r.assets_missing > 0)) return;
    bgFill.add(version);
    try {
      const d = await api("/api/install", { body: { version } });
      logLine(`还有 ${r.assets_missing} 个贴图/音效文件，正在后台补（不影响游玩）`, "dim");
      waitTask(d.task_id).then((res) => {
        bgFill.delete(version);
        if (res.ok) logLine("资源文件补齐完成", "ok");
      });
    } catch {
      bgFill.delete(version);
    }
  }

  function renderPlayHint() {
    const hint = $("#playHint");
    if (!state.installed.length) {
      hint.textContent = "还没有安装游戏版本，先到「版本」页下载一个";
    } else if (!currentAccount()) {
      hint.textContent = "请先到「账号」页添加一个账号";
    } else if (!state.java.length) {
      hint.textContent = "未检测到 Java，请到「设置」页安装";
    } else if (state.report && !state.report.complete) {
      const r = state.report;
      const mb = Math.max(1, Math.round((r.need_bytes || 0) / 1048576));
      hint.textContent = `这个版本只下了一半：缺 ${r.missing.join("、")}，约 ${mb} MB`;
    } else {
      const acc = currentAccount();
      hint.textContent = `使用 ${acc.name}（${acc.type === "microsoft" ? "正版" : "离线"}）登录`;
    }
    syncPlayLabel();
  }

  /** 缺文件时主按钮写「补齐并启动」，让人知道点下去会发生什么。 */
  function syncPlayLabel() {
    const t = $("#btnPlay .play-text");
    if (!t) return;
    const need = state.report && !state.report.complete;
    t.textContent = need ? "补齐并启动" : "启动游戏";
  }

  async function refreshModCount() {
    try {
      const v = state.launchVersion;
      const d = await api(`/api/mods?version=${encodeURIComponent(v || "")}`);
      $("#statMods").textContent = (d.mods || []).length;
    } catch { /* ignore */ }
  }

  // ---------- 启动 ----------
  $("#launchVersion").addEventListener("change", (e) => {
    state.launchVersion = e.target.value;
    state.report = null;
    renderVerMeta();
    renderPlayHint();
    checkLaunchReady();
    refreshModCount();
  });

  $("#memRange").addEventListener("input", (e) => {
    $("#memLabel").textContent = e.target.value + " MB";
  });
  $("#memRange").addEventListener("change", async (e) => {
    try {
      await api("/api/config", { body: { memory: +e.target.value } });
      state.config.memory = +e.target.value;
    } catch (err) { toast(err.message, "err"); }
  });

  $("#btnPlay").addEventListener("click", async () => {
    const btn = $("#btnPlay");
    if (!state.launchVersion) return toast("请先安装并选择游戏版本", "err");
    if (!currentAccount()) return toast("请先添加账号", "err");
    // 补齐是并发写文件的重活，重复点击会起两个任务同时写同一批文件
    if (state.repairing) return;

    // 先看文件齐不齐：不齐就补齐再启动，别让 launch 抛一句「重新安装该版本」了事
    if (state.report && !state.report.complete) {
      const r = state.report;
      const mb = Math.max(1, Math.round((r.need_bytes || 0) / 1048576));
      btn.disabled = true;
      state.repairing = true;
      $("#launchLog").innerHTML = "";
      logLine(`这个版本缺 ${r.missing.join("、")}（约 ${mb} MB），开始补齐…`, "dim");
      try {
        // quick：只下「不进游戏就报错」的东西（本体/依赖/索引），
        // 几百 MB 的贴图音效不影响启动，等进游戏了再后台慢慢补
        const d = await api("/api/install", { body: { version: state.launchVersion, quick: true } });
        const res = await waitTask(d.task_id, (t) => {
          const pct = Math.round(t.percent || 0);
          btn.querySelector(".play-text").textContent = `补齐中 ${pct}%`;
        });
        if (!res.ok) {
          logLine("补齐失败: " + res.error, "err");
          toast(res.error, "err");
          return;
        }
        logLine("文件补齐完成", "ok");
        await loadStatus();
        await checkLaunchReady();
        if (state.report && !state.report.complete) {
          logLine("还有文件没下全，请再点一次", "err");
          toast("还有文件没补齐", "err");
          return;
        }
      } catch (e) {
        logLine("补齐失败: " + e.message, "err");
        toast(e.message, "err");
        return;
      } finally {
        state.repairing = false;
        btn.disabled = false;
        syncPlayLabel();
      }
    }

    btn.disabled = true;
    btn.querySelector(".play-text").textContent = "启动中…";
    $("#launchLog").innerHTML = "";
    try {
      await streamPost("/api/launch", {
        version: state.launchVersion,
        account: state.currentAccount,
        memory: +$("#memRange").value,
      }, (ev) => {
        if (ev.kind === "log") logLine(ev.message, ev.level === "error" ? "err" : "dim");
        else if (ev.kind === "launching") logLine(ev.message, "ok");
        else if (ev.kind === "started") {
          logLine(`游戏进程已启动 (pid ${ev.pid})`, "ok");
          fillAssetsInBackground(state.launchVersion);
        }
        else if (ev.kind === "game-log") logLine(ev.line, "game");
        else if (ev.kind === "exit") logLine(ev.message, ev.code === 0 ? "ok" : "err");
        else if (ev.kind === "error") logLine("错误: " + ev.message, "err");
      });
    } catch (e) {
      logLine("启动失败: " + e.message, "err");
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      syncPlayLabel();
      loadStatus();
    }
  });

  $("#btnClearLog").addEventListener("click", () => ($("#launchLog").innerHTML = ""));
  $("#btnRefreshHome").addEventListener("click", () => loadStatus());

  $("#miniAccount").addEventListener("click", () => {
    $$(".nav-item").forEach((b) => b.classList.remove("active"));
    $('[data-page="accounts"]').classList.add("active");
    $$(".page").forEach((p) => p.classList.remove("active"));
    $("#page-accounts").classList.add("active");
    renderAccounts();
  });

  // ---------- 版本 / PCL 风格下载中心 ----------
  let pendingVersion = "";
  let selectedLoader = "vanilla";
  let taskTimer = null;
  let hadActiveTask = false;
  let openGroups = null;   // null = 首次渲染，默认展开前 4 个大版本栏

  function groupOfVersion(id) {
    let m;
    if ((m = id.match(/^(\d+\.\d+)/))) return m[1] + ".x";
    if ((m = id.match(/^b(\d+\.\d+)/))) return "Beta " + m[1] + ".x";
    if ((m = id.match(/^a(\d+\.\d+)/))) return "Alpha " + m[1] + ".x";
    if ((m = id.match(/^(\d{2}w\d+[a-z]?)/))) return m[1] + " 周快照";
    return "其他版本";
  }

  async function loadVersions(force = false) {
    const box = $("#versionGroups");
    box.innerHTML = `<div class="pcl-empty"><span class="spinner"></span> 正在获取版本清单…</div>`;
    try {
      const d = await api(`/api/versions?type=${state.verType}${force ? "&refresh=1" : ""}`);
      state.versions = d.versions || [];
      renderVersions();
    } catch (e) {
      box.innerHTML = `<div class="pcl-empty"><strong>获取失败</strong>${esc(e.message)}<br>可到「设置」切换到 BMCLAPI 镜像后重试</div>`;
    }
  }

  function renderVersions() {
    const box = $("#versionGroups");
    const f = ($("#verFilter").value || "").trim().toLowerCase();
    const onlyInstalled = $("#onlyInstalled").checked;
    const installedIds = new Set(state.installed.map((v) => v.id));
    let rows = state.versions.filter((v) => !f || v.id.toLowerCase().includes(f));
    if (onlyInstalled) rows = rows.filter((v) => installedIds.has(v.id));

    if (!rows.length) {
      box.innerHTML = `<div class="pcl-empty"><strong>没有匹配的版本</strong>换个关键词或筛选条件试试</div>`;
      return;
    }

    const groups = {};
    const keys = [];
    for (const v of rows) {
      const key = groupOfVersion(v.id);
      if (!groups[key]) { groups[key] = []; keys.push(key); }
      groups[key].push(v);
    }

    if (openGroups === null) {
      openGroups = new Set(keys.slice(0, 4));
    }
    if (f) {
      // 搜索时展开所有命中的分组
      keys.forEach((k) => openGroups.add(k));
    }

    box.innerHTML = keys.map((key) => `
      <div class="pcl-group ${openGroups.has(key) ? "open" : ""}" data-group="${esc(key)}">
        <div class="pcl-group-title pcl-group-toggle">
          <span class="pg-arrow">▾</span>
          <span>${esc(key)}</span>
          <small>${groups[key].length} 个版本</small>
        </div>
        <div class="pcl-version-grid" ${openGroups.has(key) ? "" : "hidden"}>
          ${groups[key].map((v) => {
            const inst = installedIds.has(v.id);
            const typeInfo = {
              snapshot: ["快照", "snap"],
              old_alpha: ["Alpha", "alpha"],
              old_beta: ["Beta", "beta"],
            }[v.type];
            return `<div class="pcl-ver">
              ${typeInfo ? `<span class="pv-badge ${typeInfo[1]}">${typeInfo[0]}</span>` : ""}
              <div class="pv-id">${esc(v.id)}</div>
              <div class="pv-date">${esc((v.releaseTime || "").slice(0, 10))}</div>
              <button class="pv-btn ${inst ? "installed" : ""}" data-pick-ver="${esc(v.id)}">
                ${inst ? "已安装 · 重装" : "下载"}
              </button>
            </div>`;
          }).join("")}
        </div>
      </div>`).join("");

    $$(".pcl-group-toggle", box).forEach((head) => head.addEventListener("click", () => {
      const group = head.closest(".pcl-group");
      const key = group.dataset.group;
      const opened = group.classList.toggle("open");
      group.querySelector(".pcl-version-grid").hidden = !opened;
      if (opened) openGroups.add(key); else openGroups.delete(key);
    }));

    $$("[data-pick-ver]", box).forEach((b) =>
      b.addEventListener("click", () => openInstallModal(b.dataset.pickVer)));
  }

  function openInstallModal(vid) {
    pendingVersion = vid;
    selectedLoader = "vanilla";
    $("#modalTitle").textContent = "Minecraft " + vid;
    $("#modalVersion").textContent = vid;
    $("#modalVersionName").value = "";
    $("#modalDir").textContent = state.status?.gameDir || "-";
    $("#modalSource").textContent = "下载源：" +
      (state.config.mirror === "bmclapi" ? "BMCLAPI 镜像" : "Mojang 官方");
    $$(".loader-card").forEach((c) =>
      c.classList.toggle("active", c.dataset.loader === "vanilla"));
    $("#installModal").hidden = false;
  }

  function closeInstallModal() { $("#installModal").hidden = true; }
  $("#modalClose").addEventListener("click", closeInstallModal);
  $("#modalCancel").addEventListener("click", closeInstallModal);
  $("#installModal").addEventListener("click", (e) => {
    if (e.target.id === "installModal") closeInstallModal();
  });
  $("#loaderGrid").addEventListener("click", (e) => {
    const c = e.target.closest(".loader-card");
    if (!c) return;
    selectedLoader = c.dataset.loader;
    $$(".loader-card").forEach((x) => x.classList.toggle("active", x === c));
  });

  $("#modalStart").addEventListener("click", async () => {
    if (!pendingVersion) return;
    const btn = $("#modalStart");
    btn.disabled = true;
    btn.textContent = "提交中…";
    try {
      const r = await api("/api/install", {
        body: { version: pendingVersion, fabric: selectedLoader === "fabric" },
      });
      closeInstallModal();
      toast(`已加入下载队列：${pendingVersion}`);
      startTaskPolling();
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "开始下载";
    }
  });

  // ---- 下载任务管理器 ----
  function startTaskPolling() {
    if (taskTimer) return;
    pollTasks();
    taskTimer = setInterval(pollTasks, 900);
  }

  async function pollTasks() {
    try {
      const d = await api("/api/tasks");
      const list = d.tasks || [];
      renderTasks(list);
      const active = list.some((t) => t.status === "running" || t.status === "queued");
      if (hadActiveTask && !active) {
        loadStatus();
        renderVersions();
        // 基岩版附加包下载完成后，刷新已下载列表
        if (state.bedLoaded) loadBedAddons();
        // 基岩版游戏/安装器任务完成后，刷新检测状态
        if (document.querySelector("#page-bedrock.active")) loadBedrock();
      }
      hadActiveTask = active;
    } catch { /* 服务暂不可用时静默 */ }
  }

  function renderTasks(list) {
    const box = $("#taskList");
    $("#taskCount").textContent = list.length;
    if (!list.length) {
      box.innerHTML = `<div style="text-align:center;padding:22px 10px;color:#94a3b8;font-size:11.5px">暂无下载任务<br>在「版本」页选择版本即可开始</div>`;
      return;
    }
    const label = { queued: "排队中", running: "下载中", success: "已完成", error: "失败", canceled: "已取消" };
    box.innerHTML = list.map((t) => {
      const lastLog = (t.logs || []).slice(-1)[0] || "";
      return `<div class="task-card ${esc(t.status)}">
        <div class="tc-top">
          <span class="tc-name">${esc(t.title)}</span>
          <span class="tc-status ${esc(t.status)}">${label[t.status] || t.status}</span>
        </div>
        <div class="tc-stage">${esc(t.stage)}${t.status === "running" && t.current ? " · " + esc(t.current.slice(0, 40)) : ""}</div>
        <div class="tc-track"><div class="tc-fill" style="width:${Math.max(0, Math.min(100, t.percent))}%"></div></div>
        <div class="tc-meta">
          <span>${t.done && t.total ? (t.unit === "bytes" ? fmtBytes(t.done) + " / " + fmtBytes(t.total) : t.done + "/" + t.total + " 项") : ""}</span>
          <span class="task-speed ${t.unit === "bytes" ? "bytes" : ""}">${t.status === "running" ? speedText(t) : (t.elapsed ? t.elapsed + " 秒" : "")}</span>
          <span>${Math.round(t.percent)}%</span>
        </div>
        ${t.status === "error" ? `<div class="tc-log" style="color:#b91c1c">${esc(t.error)}</div>`
          : t.status === "running" && lastLog ? `<div class="tc-log">${esc(lastLog.slice(0, 90))}</div>` : ""}
      </div>`;
    }).join("");
  }

  $("#taskToggle").addEventListener("click", () =>
    $("#taskDock").classList.toggle("collapsed"));
  $("#taskClear").addEventListener("click", async () => {
    try {
      await api("/api/tasks/clear", { body: {} });
      pollTasks();
    } catch (e) { toast(e.message, "err"); }
  });

  $("#verTypeSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $$("#verTypeSeg button").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.verType = b.dataset.type;
    openGroups = null;   // 切换筛选时重置展开状态
    loadVersions();
  });
  $("#verFilter").addEventListener("input", () => renderVersions());
  $("#onlyInstalled").addEventListener("change", () => renderVersions());
  let MIRROR_URL = "";

  async function openMirrorSite() {
    try {
      const d = await api("/api/mirror/site");
      MIRROR_URL = (d.url || "").replace(/\/+$/, "");
      if (!MIRROR_URL) return toast("镜像站还没启动", "err");
      $("#mirrorSiteUrl").textContent = MIRROR_URL;
      $("#mirrorFrame").src = MIRROR_URL + "/";
      $("#mirrorMask").hidden = false;
    } catch (e) { toast("打开镜像站失败：" + e.message, "err"); }
  }

  function closeMirrorSite() {
    $("#mirrorMask").hidden = true;
    $("#mirrorFrame").src = "about:blank";
  }

  $("#btnMirrorSite").addEventListener("click", openMirrorSite);
  $("#mirrorClose").addEventListener("click", closeMirrorSite);
  $("#mirrorReload").addEventListener("click", () => {
    if (MIRROR_URL) $("#mirrorFrame").src = MIRROR_URL + "/?t=" + Date.now();
  });
  $("#mirrorMask").addEventListener("click", (e) => {
    if (e.target === $("#mirrorMask")) closeMirrorSite();
  });

  // 镜像站表格里的「安装到启动器」通过 postMessage 回来
  window.addEventListener("message", async (e) => {
    const d = e.data;
    if (!d || d.type !== "mclite-install" || !d.version) return;
    try {
      await api("/api/mirror/use", { body: { url: MIRROR_URL } });
      await api("/api/install", { body: { version: d.version } });
      startTaskPolling();
      toast("开始从镜像站安装 " + d.version);
    } catch (err) {
      toast("从镜像站安装失败：" + err.message, "err");
    }
  });

  $("#btnReloadVersions").addEventListener("click", async () => {
    try {
      loadVersions(true);
      toast("正在重新拉取版本清单");
    } catch (e) { toast(e.message, "err"); }
  });

  // ---------- 模组 ----------
  $$(".tab").forEach((t) => t.addEventListener("click", () => {
    $$(".tab").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $$(".tab-panel").forEach((p) => p.classList.remove("active"));
    $("#tab-" + t.dataset.tab).classList.add("active");
    if (t.dataset.tab === "browse") {
      if (!$("#mrVersion").options.length) initModDownloadFilters();
      if (!$("#mrList").childElementCount) doMrSearch();
    }
    if (t.dataset.tab === "bedrockmods") loadBedrockMods();
  }));

  async function refreshMods() {
    const sel = $("#modVersionSel");
    const prev = state.modVersion || state.launchVersion;
    sel.innerHTML = state.installed.map((v) =>
      `<option value="${esc(v.id)}">${esc(v.id)}</option>`).join("") ||
      `<option value="">（无已安装版本）</option>`;
    if (state.installed.length) {
      const keep = state.installed.some((v) => v.id === prev) ? prev : state.installed[0].id;
      sel.value = keep;
      state.modVersion = keep;
    }
    await loadLocalMods();
    loadSyncSettings();
  }

  async function loadLocalMods() {
    const box = $("#modList");
    const vid = $("#modVersionSel").value || "";
    state.modVersion = vid;
    box.innerHTML = `<div class="empty"><span class="spinner"></span> 读取模组目录…</div>`;
    try {
      const d = await api(`/api/mods?version=${encodeURIComponent(vid)}`);
      const list = d.mods || [];
      if (!list.length) {
        box.innerHTML = `<div class="empty"><strong>这个版本还没有模组</strong>
          把 .jar 放进 <span class="mono">${esc(d.dir)}</span>，
          或在「Modrinth 下载」页直接搜索安装</div>`;
        return;
      }
      box.innerHTML = list.map((m) => {
        const tags = [];
        if (m.loader && m.loader !== "unknown") tags.push(`<span class="tag ${esc(m.loader)}">${esc(m.loader)}</span>`);
        if (m.version) tags.push(`<span class="tag">${esc(m.version)}</span>`);
        const icon = m.icon
          ? `<div class="mod-icon" style="background-image:url('/api/mods/icon?path=${encodeURIComponent(m.icon_zip)}&entry=${encodeURIComponent(m.icon)}')"></div>`
          : `<div class="mod-icon">${esc((m.name || "?")[0])}</div>`;
        return `<div class="mod-row ${m.enabled ? "" : "disabled"}">
          ${icon}
          <div class="mod-main">
            <strong>${esc(m.name || m.file)}</strong>
            <p>${esc(m.description || m.file)}</p>
          </div>
          <div class="mod-tags">${tags.join("")}</div>
          <div class="mod-actions">
            <button class="switch ${m.enabled ? "on" : ""}" data-toggle="${esc(m.file)}" title="启用/禁用"></button>
            <button class="danger-btn" data-del="${esc(m.file)}" title="删除">×</button>
          </div>
        </div>`;
      }).join("");

      $$("[data-toggle]", box).forEach((b) => b.addEventListener("click", async () => {
        try {
          await api("/api/mods/toggle", { body: { version: state.modVersion, file: b.dataset.toggle } });
          loadLocalMods();
        } catch (e) { toast(e.message, "err"); }
      }));
      $$("[data-del]", box).forEach((b) => b.addEventListener("click", async () => {
        if (!confirm(`确定删除 ${b.dataset.del} ？`)) return;
        try {
          await api("/api/mods/delete", { body: { version: state.modVersion, file: b.dataset.del } });
          toast("已删除");
          loadLocalMods();
          refreshModCount();
        } catch (e) { toast(e.message, "err"); }
      }));
      $("#statMods").textContent = list.length;
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  $("#modVersionSel").addEventListener("change", loadLocalMods);
  $("#btnOpenModsDir").addEventListener("click", async () => {
    try {
      await api(`/api/mods/open?version=${encodeURIComponent(state.modVersion)}`);
    } catch (e) { toast(e.message, "err"); }
  });

  function modBanner(title, detail, actionText, action) {
    const old = $("#modUpdateBanner");
    if (old) old.remove();
    const box = document.createElement("div");
    box.id = "modUpdateBanner";
    box.className = "mod-update-banner";
    box.innerHTML = `<div><strong>${esc(title)}</strong><span>${esc(detail || "")}</span></div>`;
    if (actionText && action) {
      const b = document.createElement("button");
      b.className = "primary-btn";
      b.textContent = actionText;
      b.addEventListener("click", async () => {
        b.disabled = true;
        b.textContent = "处理中…";
        try { await action(); } finally { b.disabled = false; }
      });
      box.appendChild(b);
    }
    $("#modList").prepend(box);
  }

  $("#btnModUpdates").addEventListener("click", async () => {
    const vid = $("#modVersionSel").value || state.modVersion;
    if (!vid) return toast("先选择一个游戏版本");
    try {
      toast("正在检查模组更新…");
      const d = await api(`/api/mods/updates?version=${encodeURIComponent(vid)}`);
      if (!d.total) {
        toast(d.tracked ? "已是最新版本" : "这些模组还不是从启动器安装的，暂时无法追踪更新");
        return;
      }
      const names = (d.updates || []).slice(0, 3).map((u) => `${u.name} → ${u.latest}`).join("；");
      modBanner(`${d.total} 个模组可更新`, names, "全部更新", async () => {
        const r = await api("/api/mods/update-all", { body: { version: vid } });
        toast(`已更新 ${r.updated} 个模组` + (r.errors?.length ? `，${r.errors.length} 个失败` : ""));
        $("#modUpdateBanner")?.remove();
        loadLocalMods();
      });
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnModHealth").addEventListener("click", async () => {
    const vid = $("#modVersionSel").value || state.modVersion;
    if (!vid) return toast("先选择一个游戏版本");
    try {
      const d = await api(`/api/mods/health?version=${encodeURIComponent(vid)}`);
      if (d.ok) return toast(`体检通过：${d.total} 个模组，没有发现重复或坏 jar`);
      const detail = (d.issues || []).join("；") + (d.disabled ? `；${d.disabled} 个已禁用` : "");
      modBanner("模组体检发现问题", detail, "", null);
    } catch (e) { toast(e.message, "err"); }
  });

  function currentLoader() { return $("#mrLoader").value || "fabric"; }
  function installTarget() {
    return $("#mrTarget").value || state.modVersion || state.launchVersion
      || (state.installed[0] && state.installed[0].id) || "";
  }

  function selectModTarget(target) {
    if (!target) return;
    const sel = $("#modVersionSel");
    if (sel && [...sel.options].some((o) => o.value === target)) sel.value = target;
    state.modVersion = target;
  }
  function searchMCVersion() { return $("#mrVersion").value || ""; }

  async function initModDownloadFilters() {
    // 全部 MC 版本（支持任意版本搜索）
    try {
      const d = await api("/api/mc-versions");
      const sel = $("#mrVersion");
      sel.innerHTML = `<option value="">全部版本（自动匹配）</option>` +
        (d.versions || []).map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    } catch { /* 保持默认 */ }
    // 安装目标：已安装版本 + 通用目录
    const tgt = $("#mrTarget");
    const prev = state.modVersion || state.launchVersion;
    tgt.innerHTML = `<option value="">（仅下载到通用目录）</option>` +
      state.installed.map((v) => `<option value="${esc(v.id)}">${esc(v.id)}</option>`).join("");
    if (state.installed.some((v) => v.id === prev)) tgt.value = prev;
  }

  let mrOffset = 0, mrTotal = 0, mrHits = [];

  function mrCard(h) {
    return `<div class="mr-card">
      <div class="mr-head">
        ${h.icon ? `<img src="${esc(h.icon)}" alt="" loading="lazy">` : `<div class="mod-icon">${esc((h.title || "?")[0])}</div>`}
        <div class="mr-title">
          <strong>${esc(h.title)}</strong>
          <span>by ${esc(h.author || "?")}</span>
        </div>
      </div>
      <div class="mr-desc">${esc(h.description || "")}</div>
      <div class="mr-foot">
        <div class="mr-dl"><span>↓ ${fmtNum(h.downloads)}</span><span>♥ ${fmtNum(h.follows)}</span></div>
        <button class="vc-btn accent" data-proj="${esc(h.slug || h.id)}" style="flex:0 0 auto;padding:6px 12px">安装</button>
      </div>
    </div>`;
  }

  function bindMrInstall(root) {
    $$("[data-proj]", root).forEach((b) => {
      if (b.dataset.bound) return;
      b.dataset.bound = "1";
      b.addEventListener("click", async () => {
        const old = b.textContent;
        b.textContent = "安装中…";
        b.disabled = true;
        try {
          const target = installTarget();
          const r = await api("/api/mods/install", {
            body: { version: target, project: b.dataset.proj, loader: currentLoader() },
          });
          const depCount = (r.dependencies || []).length;
          toast(`已安装 ${r.name || r.file}` + (depCount ? `，自动补齐 ${depCount} 个依赖` : "")
            + ((r.target || target) ? ` → ${r.target || target}` : ""));
          selectModTarget(r.target || target);
          loadLocalMods();
          refreshModCount();
        } catch (e) {
          toast(e.message, "err");
        } finally {
          b.textContent = old;
          b.disabled = false;
        }
      });
    });
  }

  async function doMrSearch(more = false) {
    more = more === true;
    const box = $("#mrList");
    const q = $("#mrQuery").value.trim();
    if (!more) {
      mrOffset = 0;
      mrTotal = 0;
      mrHits = [];
      box.innerHTML = `<div class="empty"><span class="spinner"></span> 搜索中…</div>`;
      $("#btnMrMore").hidden = true;
    } else {
      $("#btnMrMore").disabled = true;
      $("#btnMrMore").textContent = "加载中…";
    }
    try {
      const d = await api("/api/mods/search?q=" + encodeURIComponent(q) +
        "&loader=" + encodeURIComponent(currentLoader()) +
        "&mc=" + encodeURIComponent(searchMCVersion()) +
        "&sort=" + encodeURIComponent($("#mrSort").value) +
        "&limit=20&offset=" + mrOffset);
      const hits = d.hits || [];
      mrTotal = Number(d.total || 0) || (mrOffset + hits.length);
      if (!hits.length && !more) {
        box.innerHTML = `<div class="empty"><strong>没有结果</strong>换个关键词试试</div>`;
        $("#mrCountTip").textContent = "共 0 个结果";
        return;
      }
      if (more) {
        box.insertAdjacentHTML("beforeend", hits.map(mrCard).join(""));
      } else {
        box.innerHTML = hits.map(mrCard).join("");
      }
      mrOffset += hits.length;
      $("#mrCountTip").textContent = `共 ${mrTotal} 个结果，已显示 ${mrOffset} 个`;
      $("#btnMrMore").hidden = mrOffset >= mrTotal || hits.length === 0;
      $("#btnMrMore").disabled = false;
      $("#btnMrMore").textContent = "加载更多结果";
      bindMrInstall(box);
    } catch (e) {
      if (!more) box.innerHTML = `<div class="empty"><strong>搜索失败</strong>${esc(e.message)}</div>`;
      else toast(e.message, "err");
      if (more) {
        $("#btnMrMore").disabled = false;
        $("#btnMrMore").textContent = "加载更多结果";
      }
    }
  }

  async function exportEnvRecipe() {
    const vid = $("#modVersionSel").value || state.modVersion || state.launchVersion || "";
    if (!vid) { toast("先在右上角选择一个已安装版本", "err"); return; }
    try {
      const d = await api("/api/env/export?version=" + encodeURIComponent(vid));
      const text = d.text || JSON.stringify(d.recipe || {}, null, 2);
      if (typeof Android !== "undefined" && Android.copyText) {
        Android.copyText(text);
        toast("环境配方已复制，可粘贴保存为 .json");
      } else {
        const blob = new Blob([text], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `MCLite-${(d.recipe && d.recipe.gameVersion) || vid}.mclite-env.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 4000);
        toast("环境配方已导出");
      }
    } catch (e) { toast(e.message, "err"); }
  }

  async function importEnvRecipe(file) {
    if (!file) return;
    try {
      let text = "";
      if (file.text) text = await file.text();
      else text = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(String(fr.result || ""));
        fr.onerror = () => reject(fr.error);
        fr.readAsText(file);
      });
      const recipe = JSON.parse(text);
      toast("正在按配方安装模组，请稍候…");
      const d = await api("/api/env/import", {
        body: { recipe, target: $("#modVersionSel").value || "" },
      });
      toast(d.message || "配方导入完成");
      loadLocalMods();
      refreshModCount();
    } catch (e) { toast(e.message, "err"); }
  }

  function fmtNum(n) {
    n = n || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
    return String(n);
  }

  $("#btnMrSearch").addEventListener("click", () => doMrSearch(false));
  $("#mrQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") doMrSearch(false); });
  $("#mrSort").addEventListener("change", () => doMrSearch(false));
  $("#mrLoader").addEventListener("change", () => doMrSearch(false));
  $("#mrVersion").addEventListener("change", () => doMrSearch(false));

  // ---------- 基岩版模组下载 ----------
  async function loadBedrockMods() {
    // 站点入口（应用内浏览器）
    try {
      const sd = await api("/api/bedrock/sites");
      $("#bedSites").innerHTML = (sd.sites || []).map((s) => `
        <div class="mr-card">
          <div class="mr-head">
            <div class="mod-icon">W</div>
            <div class="mr-title"><strong>${esc(s.name)}</strong><span>应用内打开</span></div>
          </div>
          <div class="mr-desc">${esc(s.note)}</div>
          <div class="mr-foot">
            <span class="muted" style="font-size:11px">在启动器窗口内浏览下载</span>
            <button class="vc-btn accent" data-site="${esc(s.url)}" data-name="${esc(s.name)}"
              style="flex:0 0 auto;padding:6px 12px">打开商店</button>
          </div>
        </div>`).join("");
      $$("#bedSites [data-site]").forEach((b) => b.addEventListener("click", async () => {
        try {
          if (window.pywebview && window.pywebview.api && window.pywebview.api.open_browser) {
            const r = await window.pywebview.api.open_browser(b.dataset.site, b.dataset.name);
            if (r && r.ok) return toast("已在启动器内打开商店窗口");
            if (r && r.error) throw new Error(r.error);
          }
          window.open(b.dataset.site, "_blank", "noopener");
          toast("已在新窗口打开商店");
        } catch (e) { toast(e.message, "err"); }
      }));
    } catch { /* ignore */ }
    // 已下载附加包列表
    await loadBedAddons();
    // 首次进入自动加载热门搜索
    if (!state.bedLoaded) {
      state.bedLoaded = true;
      doBedSearch();
    }
  }

  async function loadBedAddons() {
    try {
      const d = await api("/api/bedrock/addons");
      const list = d.addons || [];
      const box = $("#bedAddonList");
      if (!box) return;
      box.innerHTML = list.length
        ? list.map((a) => `<div class="mod-row">
            <div class="mod-icon">${esc((a.name || "?")[0])}</div>
            <div class="mod-main">
              <strong>${esc(a.name || a.file)}</strong>
              <p>${esc(a.file)} · ${(a.size / 1024 / 1024).toFixed(2)} MB ${a.version ? "· v" + esc(a.version) : ""}</p>
            </div>
            <div class="mod-tags">${(a.packs || []).map((p) => `<span class="tag">${esc(p.type)}</span>`).join("")}</div>
            <div class="mod-actions" style="gap:6px">
              <button class="vc-btn accent" data-bedimport="${esc(a.file)}" style="flex:0 0 auto;padding:6px 11px">导入游戏</button>
            </div>
          </div>`).join("")
        : `<div class="empty"><strong>还没有附加包</strong>在上方搜索下载，或用「基岩版」页的导入功能</div>`;
      $$("[data-bedimport]", box).forEach((b) => b.addEventListener("click", async () => {
        try {
          await api("/api/bedrock/import", { body: { file: b.dataset.bedimport } });
          toast("已交给 Minecraft 导入");
        } catch (e) { toast(e.message, "err"); }
      }));
    } catch { /* ignore */ }
  }

  async function doBedSearch() {
    const box = $("#bedModsList");
    const tip = $("#bedSearchTip");
    const q = $("#bedQuery").value.trim();
    box.innerHTML = `<div class="empty"><span class="spinner"></span> 正在搜索基岩版附加包…</div>`;
    if (tip) { tip.textContent = "正在连接数据源，首次加载可能需要十几秒，请稍候…"; tip.style.color = ""; }
    try {
      const d = await api("/api/bedrock-mods/search?q=" + encodeURIComponent(q));
      const hits = d.hits || [];
      if (d.offline) {
        if (tip) { tip.textContent = "网络暂时不可用，下面是精选的基岩版附加包。联网后重新搜索可获取最新结果。"; tip.style.color = "var(--yellow, #e8b04a)"; }
      } else if (tip) {
        tip.textContent = "数据来自 MCModsHub 聚合目录，仅显示基岩版附加包。点击「下载」后进入下载队列。";
        tip.style.color = "";
      }
      if (!hits.length) {
        box.innerHTML = `<div class="empty"><strong>没有找到基岩版附加包</strong>换个关键词试试，例如 guns / 空岛</div>`;
        return;
      }
      box.innerHTML = hits.map((h) => `
        <div class="mr-card">
          <div class="mr-head">
            ${h.icon ? `<img src="${esc(h.icon)}" alt="" loading="lazy">` : `<div class="mod-icon">${esc((h.name || "?")[0])}</div>`}
            <div class="mr-title">
              <strong>${esc(h.name)}</strong>
              <span>${h.mc_version ? "MC " + esc(h.mc_version) : "基岩版附加包"}${h.downloads ? " · ↓ " + esc(h.downloads) : ""}</span>
            </div>
          </div>
          ${h.description ? `<div class="mr-desc">${esc(h.description)}</div>` : ""}
          <div class="mr-foot">
            <span class="muted" style="font-size:11px">${h.seed ? "精选" : "MCModsHub"}</span>
            <button class="vc-btn accent" data-bedmod="${esc(h.id)}" data-bedname="${esc(h.name)}"
              style="flex:0 0 auto;padding:6px 12px">下载</button>
          </div>
        </div>`).join("");
      $$("[data-bedmod]", box).forEach((b) => b.addEventListener("click", async () => {
        const old = b.textContent;
        b.textContent = "加入中…";
        b.disabled = true;
        try {
          const r = await api("/api/bedrock-mods/download", {
            body: { id: b.dataset.bedmod, name: b.dataset.bedname },
          });
          toast(`已加入下载队列：${b.dataset.bedname}`);
          startTaskPolling();
        } catch (e) {
          toast(e.message, "err");
        } finally {
          b.textContent = old;
          b.disabled = false;
        }
      }));
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>搜索失败</strong>${esc(e.message)}</div>`;
      if (tip) { tip.textContent = e.message; tip.style.color = "var(--red, #ef4444)"; }
    }
  }

  $("#btnBedSearch").addEventListener("click", doBedSearch);
  $("#bedQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") doBedSearch(); });

  $("#btnBedDownload").addEventListener("click", async () => {
    const url = $("#bedUrl").value.trim();
    const st = $("#bedStatus");
    if (!url) return toast("请粘贴下载链接", "err");
    const btn = $("#btnBedDownload");
    btn.disabled = true;
    btn.textContent = "下载中…";
    st.textContent = "正在下载并解析包内容…";
    try {
      const d = await api("/api/bedrock/download", { body: { url } });
      st.textContent = `✔ 已下载：${d.file.file}（${(d.file.packs || []).map((p) => p.type).join(" + ") || "未知包"}）`;
      st.style.color = "var(--green)";
      $("#bedUrl").value = "";
      loadBedrockMods();
      toast("基岩版模组已下载");
    } catch (e) {
      st.textContent = e.message;
      st.style.color = "var(--red)";
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "下载并安装";
    }
  });

  $("#btnImportDownloads").addEventListener("click", async () => {
    try {
      const d = await api("/api/bedrock/import-downloads", { body: {} });
      const n = (d.imported || []).length;
      toast(n ? `已导入 ${n} 个附加包` : "下载目录中没有可导入的附加包");
      loadBedrockMods();
    } catch (e) { toast(e.message, "err"); }
  });
  $("#btnOpenDownloads").addEventListener("click", async () => {
    try { await api("/api/bedrock/open-downloads", { body: {} }); }
    catch (e) { toast(e.message, "err"); }
  });

  // ---------- 基岩版 ----------
  let bedrockInfo = null;

  async function loadBedrock() {
    try {
      const [st, ad, gs] = await Promise.all([
        api("/api/bedrock/status"),
        api("/api/bedrock/addons"),
        api("/api/bedrock/game/status").catch(() => null),
      ]);
      bedrockInfo = st;
      const box = $("#bedrockState");
      box.className = "bedrock-state " + (st.installed ? "ok" : "no");
      box.innerHTML = `<span class="dot"></span>${st.installed
        ? "检测到本机已安装 Minecraft 基岩版"
        : "未检测到基岩版，可用下方按钮一键下载安装"}`;
      // 下载环境信息
      const env = $("#bedrockGameEnv");
      if (env && gs) {
        const wingetOk = gs.winget;
        env.innerHTML = `
          <div class="env-row"><span>winget 安装器</span><code style="color:${wingetOk ? 'var(--green)' : 'var(--yellow,#e8b04a)'}">${wingetOk ? "可用 " + esc(gs.winget_version || "") : "未检测到"}</code></div>
          <div class="env-row"><span>商店产品 ID</span><code>${esc(gs.store_id || "")}</code></div>
          <div class="env-row"><span>下载方式</span><code>${wingetOk ? "启动器直连 Microsoft Store" : "需手动打开商店"}</code></div>`;
        const btn = $("#btnInstallBedrockGame");
        if (btn) {
          btn.disabled = st.installed || !wingetOk;
          btn.textContent = st.installed ? "✔ 已安装基岩版"
            : (wingetOk ? "⬇ 下载并安装基岩版游戏" : "需先安装 winget");
        }
      }
      $("#sourceList").innerHTML = (st.sources || []).map((s) => `
        <a class="source-card" href="${esc(s.url)}" target="_blank" rel="noopener">
          <strong>${esc(s.name)} ↗</strong><span>${esc(s.note)}</span>
        </a>`).join("");
      renderAddons(ad.addons || []);
    } catch (e) {
      toast(e.message, "err");
    }
  }

  function renderAddons(list) {
    const box = $("#addonList");
    if (!list.length) {
      box.innerHTML = `<div class="empty"><strong>还没有附加包</strong>
        用上面的链接下载，或把 .mcaddon 文件放进
        <span class="mono">${esc(bedrockInfo?.addon_dir || "")}</span></div>`;
      return;
    }
    box.innerHTML = list.map((a) => {
      const tags = (a.packs || []).map((p) =>
        `<span class="tag ${p.type === "行为包" ? "fabric" : ""}">${esc(p.type)}</span>`).join("");
      const icon = a.icon
        ? `<div class="mod-icon" style="background-image:url('/api/bedrock/addon/icon?path=${encodeURIComponent(a.icon_zip)}&entry=${encodeURIComponent(a.icon)}')"></div>`
        : `<div class="mod-icon">${esc((a.name || "?")[0])}</div>`;
      const bad = a.error ? `<span class="tag" style="color:#e8b04a">${esc(a.error)}</span>` : "";
      return `<div class="mod-row">
        ${icon}
        <div class="mod-main">
          <strong>${esc(a.name || a.file)}</strong>
          <p>${esc(a.file)} · ${(a.size / 1024 / 1024).toFixed(2)} MB ${a.version ? "· v" + esc(a.version) : ""}</p>
        </div>
        <div class="mod-tags">${tags}${bad}</div>
        <div class="mod-actions" style="gap:6px">
          <button class="vc-btn accent" data-addon-import="${esc(a.file)}" style="flex:0 0 auto;padding:6px 11px">导入游戏</button>
          <button class="danger-btn" data-addon-del="${esc(a.file)}" title="删除">×</button>
        </div>
      </div>`;
    }).join("");

    $$("[data-addon-import]", box).forEach((b) => b.addEventListener("click", async () => {
      try {
        await api("/api/bedrock/import", { body: { file: b.dataset.addonImport } });
        toast("已交给系统打开，Minecraft 会弹出导入提示");
      } catch (e) { toast(e.message, "err"); }
    }));
    $$("[data-addon-del]", box).forEach((b) => b.addEventListener("click", async () => {
      if (!confirm(`确定删除 ${b.dataset.addonDel}？`)) return;
      try {
        await api("/api/bedrock/delete", { body: { file: b.dataset.addonDel } });
        loadBedrock();
      } catch (e) { toast(e.message, "err"); }
    }));
  }

  $("#btnRefreshBedrock").addEventListener("click", loadBedrock);
  $("#btnOpenStore").addEventListener("click", () => api("/api/bedrock/openstore", { body: {} }).catch((e) => toast(e.message, "err")));
  $("#btnOpenStoreWeb").addEventListener("click", () => api("/api/bedrock/openstore", { body: { web: true } }).catch((e) => toast(e.message, "err")));
  $("#btnOpenAddonDir").addEventListener("click", () => api("/api/bedrock/opendir", { body: {} }).catch((e) => toast(e.message, "err")));

  // 基岩版游戏本体：winget 一键安装
  $("#btnInstallBedrockGame").addEventListener("click", async () => {
    const st = $("#bedrockGameStatus");
    if (!confirm("将调用微软官方 winget 从 Microsoft Store 下载并安装《Minecraft for Windows》。\n\n"
      + "安装时可能需要登录已购买该游戏的微软账号。是否继续？")) return;
    const btn = $("#btnInstallBedrockGame");
    btn.disabled = true;
    st.textContent = "已提交安装任务，请在右下角「下载管理」查看实时进度…";
    st.style.color = "";
    try {
      await api("/api/bedrock/game/install", { body: {} });
      startTaskPolling();
      toast("已开始下载安装基岩版游戏，进度见下载管理");
    } catch (e) {
      st.textContent = e.message;
      st.style.color = "var(--red)";
      toast(e.message, "err");
      btn.disabled = false;
    }
  });

  $("#btnDownloadInstaller").addEventListener("click", async () => {
    const st = $("#bedrockGameStatus");
    st.textContent = "正在下载官方安装器…";
    st.style.color = "";
    try {
      await api("/api/bedrock/game/download-installer", { body: {} });
      startTaskPolling();
      toast("安装器下载已加入任务队列");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnLaunchInstaller").addEventListener("click", async () => {
    try {
      await api("/api/bedrock/game/launch-installer", { body: {} });
      toast("已启动安装器，请按系统提示完成安装");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnDownloadAddon").addEventListener("click", async () => {
    const url = $("#addonUrl").value.trim();
    const name = $("#addonName").value.trim();
    const st = $("#addonDownloadStatus");
    if (!url) return toast("请粘贴下载链接", "err");
    const btn = $("#btnDownloadAddon");
    btn.disabled = true;
    btn.textContent = "下载中…";
    st.textContent = "正在下载，请稍候（大文件可能需要几分钟）…";
    try {
      const d = await api("/api/bedrock/download", { body: { url, name } });
      st.textContent = "已保存：" + d.file.file;
      st.style.color = "var(--green)";
      $("#addonUrl").value = "";
      $("#addonName").value = "";
      loadBedrock();
      toast("附加包已下载");
    } catch (e) {
      st.textContent = e.message;
      st.style.color = "var(--red)";
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "下载";
    }
  });

  // ---------- 转换器 ----------
  let pendingDir = "auto";

  $$("[data-pick]").forEach((b) => b.addEventListener("click", () => {
    pendingDir = b.dataset.pick;
    $("#fileInput").click();
  }));

  $("#dropZone").addEventListener("click", () => {
    pendingDir = "auto";
    $("#fileInput").click();
  });

  $("#fileInput").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) doConvert(f, pendingDir);
    e.target.value = "";
  });

  ["dragenter", "dragover"].forEach((ev) =>
    $("#dropZone").addEventListener(ev, (e) => {
      e.preventDefault();
      $("#dropZone").classList.add("hover");
    }));
  ["dragleave", "drop"].forEach((ev) =>
    $("#dropZone").addEventListener(ev, (e) => {
      e.preventDefault();
      $("#dropZone").classList.remove("hover");
    }));
  $("#dropZone").addEventListener("drop", (e) => {
    const f = e.dataTransfer?.files?.[0];
    if (f) doConvert(f, "auto");
  });

  function guessDir(name) {
    const n = name.toLowerCase();
    if (n.endsWith(".jar")) return "java";
    if (n.endsWith(".mcaddon") || n.endsWith(".mcpack")) return "bedrock";
    return "jar";
  }

  async function doConvert(file, dir) {
    if (state.converting) return toast("上一个转换任务还在进行中", "warn");
    state.converting = true;
    const box = $("#convertResult");
    box.hidden = false;
    box.innerHTML = `<div class="empty"><span class="spinner"></span> 正在解析 ${esc(file.name)}…</div>`;

    if (dir === "auto") {
      const g = guessDir(file.name);
      dir = g === "jar" ? "java" : g === "bedrock" ? "bedrock" : "java";
    }
    try {
      const res = await fetch("/api/convert", {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Filename": encodeURIComponent(file.name),
          "X-Direction": dir,
        },
        body: file,
      });
      const data = await res.json();
      if (!res.ok || data.ok === false) throw new Error(data.error || "转换失败");
      renderConvertResult(data, file.name);
      toast("转换完成");
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>转换失败</strong>${esc(e.message)}</div>`;
      toast(e.message, "err");
    } finally {
      state.converting = false;
    }
  }

  function renderConvertResult(data, srcName) {
    const r = data.report || {};
    const box = $("#convertResult");
    const isJ2B = r.direction === "java→bedrock";
    const stats = Object.entries(r.stats || {}).map(([k, v]) =>
      `<div class="cr-stat"><b>${v}</b>${labelOf(k)}</div>`).join("");

    const files = (data.files || []).map((f) => {
      const dl = `<a class="dl-btn" href="/api/convert/download?token=${encodeURIComponent(f.token)}" download>
        ⬇ 下载 ${esc(f.name)} <span class="muted" style="font-weight:400">(${(f.size / 1024).toFixed(0)} KB)</span>
      </a>`;
      const send = /\.mcaddon$/i.test(f.name)
        ? `<button class="dl-btn" data-send="${f.token}" style="cursor:pointer">➜ 送入基岩版目录</button>` : "";
      return dl + send;
    }).join("");

    const converted = (r.converted || []);
    const manual = (r.manual || []);
    const saved = data.dir
      ? `<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0 2px;font-size:11.5px;color:var(--text-3)">
           <span>📁 已自动保存到</span>
           <code style="font-size:11px;word-break:break-all;flex:1 1 220px">${esc(data.dir)}</code>
           <button class="ghost-btn" data-open-convert="${esc(data.dir)}">打开文件夹</button>
         </div>`
      : "";

    box.innerHTML = `
      <div class="cr-head">
        <div>
          <h3>${esc(r.mod?.name || srcName)}</h3>
          <p class="muted" style="font-size:11.5px;margin-top:4px">
            ${isJ2B ? "Java 模组 → 基岩版附加包" : "基岩版附加包 → Java 资源包 + 工程骨架"}
            ${r.mod?.loader ? " · 源加载器: " + esc(r.mod.loader) : ""}
            ${r.mod?.version ? " · 版本 " + esc(r.mod.version) : ""}
          </p>
        </div>
        <div class="cr-files">${files}</div>
      </div>
      ${saved}
      <div class="cr-stats">${stats}</div>
      <div class="cr-section">
        <h4>已自动迁移 ${converted.length} 项</h4>
        ${converted.slice(0, 40).map((c) => `<div class="cr-item">${esc(c)}</div>`).join("") ||
          '<div class="muted" style="font-size:12px">没有可自动迁移的资源（该模组可能只有代码）</div>'}
        ${converted.length > 40 ? `<div class="muted" style="font-size:11.5px;margin-top:8px">… 另有 ${converted.length - 40} 项，详见下载包内 PORTING.md</div>` : ""}
      </div>
      <div class="cr-section">
        <h4>需要人工处理 ${manual.length} 类</h4>
        ${manual.map((m) => `
          <div class="manual-item">
            <strong>${esc(m.item)}</strong>
            <p><b>原因</b>：${esc(m.why)}</p>
            <p style="margin-top:4px"><b>做法</b>：${esc(m.how)}</p>
          </div>`).join("") || '<div class="muted" style="font-size:12px">无</div>'}
      </div>`;
  }

  $("#convertResult").addEventListener("click", async (e) => {
    const open = e.target.closest("[data-open-convert]");
    if (open) {
      try {
        await api("/api/convert/open?dir=" + encodeURIComponent(open.dataset.openConvert));
      } catch (err) { toast(err.message, "err"); }
      return;
    }
    const b = e.target.closest("[data-send]");
    if (!b) return;
    b.disabled = true;
    try {
      const r = await api("/api/bedrock/save-converted", { body: { token: b.dataset.send } });
      toast(`已保存到基岩版目录：${r.file.file}`);
      b.textContent = "✓ 已保存";
    } catch (err) {
      toast(err.message, "err");
      b.disabled = false;
    }
  });

  function labelOf(k) {
    return {
      textures: "贴图", sounds: "音效", models: "模型", blockstates: "方块状态",
      classes: "Java 类", mixins: "Mixin", recipes: "配方", lang_entries: "语言条目",
      langs: "语言文件", scripts: "脚本", entities: "实体", items: "物品定义",
    }[k] || k;
  }

  // ---------- 账号 ----------
  function renderAccounts() {
    const box = $("#accountList");
    if (!state.accounts.length) {
      box.innerHTML = `<div class="empty"><strong>还没有账号</strong>添加一个微软正版账号或离线账号即可开始</div>`;
      return;
    }
    box.innerHTML = state.accounts.map((a) => `
      <div class="acct-block">
        <div class="acct-row ${a.id === state.currentAccount ? "current" : ""}" data-acc="${esc(a.id)}">
          <div class="avatar" data-avatar="${esc(a.id)}">${esc((a.name || "?")[0])}</div>
          <div class="acct-info">
            <strong>${esc(a.name)}</strong>
            <span>${esc(a.uuid || "")}</span>
          </div>
          <span class="badge-type ${a.type === "microsoft" ? "ms" : (a.type === "yggdrasil" ? "ygg" : "offline")}">
            ${a.type === "microsoft" ? "正版" : (a.type === "yggdrasil" ? "外置" : "离线")}</span>
          ${a.id === state.currentAccount ? '<span class="tag installed">当前</span>' : ""}
          ${a.type !== "microsoft" ? `<button class="ghost-btn skin-toggle" data-skin="${esc(a.id)}" title="自定义皮肤">皮肤</button>` : ""}
          <button class="danger-btn" data-accdel="${esc(a.id)}" title="移除">×</button>
        </div>
        <div class="skin-edit" data-skinedit="${esc(a.id)}" hidden>
          <input class="skin-input" placeholder="皮肤 PNG 图片地址，或本机文件路径（如 D:\\skin.png）">
          <button class="primary-btn skin-apply">应用</button>
          <button class="link-btn skin-clear">恢复默认</button>
        </div>
      </div>`).join("");

    state.accounts.forEach((a) => {
      const el = box.querySelector(`[data-avatar="${CSS.escape(a.id)}"]`);
      if (el) setAvatar(el, a);
    });

    $$("[data-acc]", box).forEach((row) => row.addEventListener("click", async (e) => {
      if (e.target.closest("[data-accdel]")) return;
      state.currentAccount = row.dataset.acc;
      try {
        await api("/api/accounts/select", { body: { id: state.currentAccount } });
        renderAccounts();
        renderSideAccount();
        renderPlayHint();
        toast("已切换账号");
      } catch (err) { toast(err.message, "err"); }
    }));

    $$("[data-accdel]", box).forEach((b) => b.addEventListener("click", async () => {
      if (!confirm("确定移除这个账号？")) return;
      try {
        const d = await api("/api/accounts/remove", { body: { id: b.dataset.accdel } });
        state.accounts = d.accounts;
        if (!state.accounts.some((a) => a.id === state.currentAccount)) {
          state.currentAccount = state.accounts[0]?.id || "";
        }
        renderAccounts();
        renderSideAccount();
        renderPlayHint();
      } catch (e) { toast(e.message, "err"); }
    }));

    // ---- 自定义皮肤 ----
    $$(".skin-toggle", box).forEach((btn) => btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const id = btn.dataset.skin;
      const ed = box.querySelector(`[data-skinedit="${CSS.escape(id)}"]`);
      if (ed) ed.hidden = !ed.hidden;
    }));

    $$(".skin-apply", box).forEach((btn) => btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const ed = btn.closest(".skin-edit");
      const id = ed.dataset.skinedit;
      const src = ed.querySelector(".skin-input").value.trim();
      if (!src) return toast("请输入皮肤图片地址或本机路径", "err");
      btn.disabled = true;
      const old = btn.textContent;
      btn.textContent = "应用…";
      try {
        const d = await api("/api/accounts/skin", { body: { id, source: src } });
        state.accounts = d.accounts;
        renderAccounts();
        renderSideAccount();
        toast("皮肤已更新");
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
        btn.textContent = old;
      }
    }));

    $$(".skin-clear", box).forEach((btn) => btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const id = btn.closest(".skin-edit").dataset.skinedit;
      try {
        const d = await api("/api/accounts/skin", { body: { id, source: "" } });
        state.accounts = d.accounts;
        renderAccounts();
        renderSideAccount();
        toast("已恢复默认皮肤");
      } catch (err) { toast(err.message, "err"); }
    }));
  }

  $("#btnAddOffline").addEventListener("click", async () => {
    const name = $("#offlineName").value.trim();
    if (!name) return toast("请输入角色名", "err");
    try {
      const d = await api("/api/accounts/offline", { body: { name } });
      state.accounts = d.accounts;
      state.currentAccount = d.account.id;
      $("#offlineName").value = "";
      renderAccounts();
      renderSideAccount();
      renderPlayHint();
      toast(`离线账号 ${name} 已添加`);
    } catch (e) { toast(e.message, "err"); }
  });

  // ---------- 外置登录（Yggdrasil / LittleSkin） ----------
  let yggProfiles = [];

  async function loadYggStatus() {
    try {
      const d = await api("/api/ygg/status");
      const el = $("#yggComp");
      if (d.installed) {
        el.textContent = "✓ 组件已就绪";
        el.style.color = "var(--green)";
      } else {
        el.textContent = "✗ 组件未安装";
        el.style.color = "var(--amber)";
      }
    } catch { /* ignore */ }
  }
  loadYggStatus();

  $("#btnYggInstall").addEventListener("click", async () => {
    const st = $("#yggStatus");
    st.textContent = "正在下载 authlib-injector 组件…";
    st.style.color = "";
    try {
      await api("/api/ygg/install", { body: {} });
      startTaskPolling();
      toast("组件下载已加入任务队列");
    } catch (e) { toast(e.message, "err"); }
  });

  // 邮箱/密码变化后，拉取角色列表
  async function refreshYggProfiles() {
    const server = $("#yggServer").value.trim();
    const username = $("#yggUser").value.trim();
    const password = $("#yggPass").value;
    const sel = $("#yggProfile");
    const st = $("#yggStatus");
    if (!username || !password) return toast("请先填写邮箱和密码", "err");
    st.textContent = "正在验证账号…";
    st.style.color = "";
    try {
      const d = await api("/api/ygg/profiles", {
        body: { server, username, password },
      });
      yggProfiles = d.profiles || [];
      sel.innerHTML = yggProfiles.length
        ? yggProfiles.map((p) => `<option value="${esc(p.id)}" ${p.id === d.default ? "selected" : ""}>${esc(p.name)}</option>`).join("")
        : `<option value="">该账号没有角色</option>`;
      st.textContent = `✓ 找到 ${yggProfiles.length} 个角色，请选择后登录`;
      st.style.color = "var(--green)";
    } catch (e) {
      yggProfiles = [];
      sel.innerHTML = `<option value="">请先验证账号</option>`;
      st.textContent = e.message;
      st.style.color = "var(--red)";
    }
  }

  $("#btnYggLogin").addEventListener("click", async () => {
    const server = $("#yggServer").value.trim();
    const username = $("#yggUser").value.trim();
    const password = $("#yggPass").value;
    const profile = $("#yggProfile").value;
    const st = $("#yggStatus");
    if (!username || !password) return toast("请输入邮箱和密码", "err");
    const btn = $("#btnYggLogin");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 登录中…';
    st.textContent = "正在登录认证服务器…";
    st.style.color = "";
    try {
      const d = await api("/api/ygg/login", {
        body: { server, username, password, profile },
      });
      state.accounts = d.accounts;
      state.currentAccount = d.account.id;
      $("#yggPass").value = "";
      renderAccounts();
      renderSideAccount();
      renderPlayHint();
      st.textContent = `✓ 已登录 ${d.account.name}，皮肤已同步`;
      st.style.color = "var(--green)";
      toast(`外置账号 ${d.account.name} 已添加`);
    } catch (e) {
      st.textContent = e.message;
      st.style.color = "var(--red)";
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "登录";
    }
  });

  $("#yggPass").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("#btnYggLogin").click(); }
  });
  $("#btnYggRefreshProfiles").addEventListener("click", refreshYggProfiles);

  let pollTimer = null;

  $("#btnMsLogin").addEventListener("click", async () => {
    const btn = $("#btnMsLogin");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 请求登录代码…';
    try {
      const d = await api("/api/accounts/login/start", { body: {} });
      $("#deviceBox").hidden = false;
      $("#deviceCode").textContent = d.user_code;
      $("#deviceLink").href = d.verification_uri;
      $("#deviceLink").textContent = d.verification_uri.replace(/^https?:\/\//, "");
      $("#deviceStatus").textContent = "等待授权…（已在新标签页打开登录页）";
      window.open(d.verification_uri, "_blank", "noopener");

      let stopped = false;
      const started = Date.now();
      const tick = async () => {
        if (stopped) return;
        if (Date.now() - started > (d.expires_in || 900) * 1000) {
          $("#deviceStatus").textContent = "代码已过期，请重新开始";
          stopped = true;
          btn.disabled = false;
          btn.textContent = "使用微软账号登录";
          return;
        }
        try {
          const r = await api("/api/accounts/login/poll", { body: { device_code: d.device_code } });
          if (r.status === "ok") {
            stopped = true;
            state.accounts = r.accounts;
            state.currentAccount = r.account.id;
            $("#deviceBox").hidden = true;
            renderAccounts();
            renderSideAccount();
            renderPlayHint();
            toast(`欢迎，${r.account.name}！正版登录成功`);
            btn.disabled = false;
            btn.textContent = "使用微软账号登录";
            return;
          }
          $("#deviceStatus").textContent = "等待你在浏览器中完成授权…";
        } catch (e) {
          stopped = true;
          $("#deviceStatus").textContent = e.message;
          toast(e.message, "err");
          btn.disabled = false;
          btn.textContent = "使用微软账号登录";
          return;
        }
        pollTimer = setTimeout(tick, (d.interval || 5) * 1000);
      };
      pollTimer = setTimeout(tick, (d.interval || 5) * 1000);
      btn.disabled = false;
      btn.textContent = "重新获取代码";
    } catch (e) {
      toast(e.message, "err");
      btn.disabled = false;
      btn.textContent = "使用微软账号登录";
    }
  });

  // ---------- 设置 ----------
  function renderSettings() {
    $("#setGameDir").value = state.config.game_dir || "";
    const mem = state.config.memory || 4096;
    $("#setMemRange").value = mem;
    $("#setMemLabel").textContent = mem + " MB";
    $("#setJvmArgs").value = state.config.jvm_args || "";
    $("#setClientId").value = state.config.client_id || "";
    $("#setAutoJava").checked = state.config.auto_java !== false;
    const asc = $("#setAutoSelfCheck");
    if (asc) asc.checked = state.config.auto_selfcheck !== false;
    const aas = $("#setAutoAssets");
    if (aas) aas.checked = state.config.auto_assets !== false;
    $$("#mirrorSeg button").forEach((b) =>
      b.classList.toggle("active", b.dataset.mirror === (state.config.mirror || "mojang")));

    const jl = $("#javaList");
    if (!state.java.length) {
      jl.innerHTML = `<div class="empty"><strong>没有检测到 Java</strong>用下面的按钮自动下载，或手动安装后刷新</div>`;
    } else {
      jl.innerHTML = state.java.map((j) => `
        <div class="java-row">
          <span class="java-ver">Java ${j.major}</span>
          <span class="java-path">${esc(j.path)}</span>
        </div>`).join("");
    }
  }

  const sponsorCopy = $("#btnCopySponsor");
  if (sponsorCopy) sponsorCopy.addEventListener("click", async () => {
    const email = "3102327602@qq.com";
    const ok = await copyText(email);
    toast(ok ? "赞助邮箱已复制：" + email : "复制失败，请手动选择邮箱", ok ? "" : "err");
  });

  $("#btnSaveGameDir").addEventListener("click", async () => {
    try {
      const d = await api("/api/config", { body: { game_dir: $("#setGameDir").value.trim() } });
      state.config = d.config;
      toast("游戏目录已保存");
      loadStatus();
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnUseSystemMc").addEventListener("click", async () => {
    if (!confirm("将切换到系统 %APPDATA%\\.minecraft 目录，启动器不会删除其中任何文件。继续？")) return;
    try {
      const d = await api("/api/config", { body: { useSystem: true } });
      state.config = d.config;
      $("#setGameDir").value = d.config.game_dir;
      toast("已切换到系统 .minecraft 目录");
      loadStatus();
    } catch (e) { toast(e.message, "err"); }
  });

  $$("#mirrorSeg button").forEach((b) => b.addEventListener("click", async () => {
    try {
      const d = await api("/api/config", { body: { mirror: b.dataset.mirror } });
      state.config = d.config;
      renderSettings();
      toast("下载源：" + (b.dataset.mirror === "bmclapi" ? "BMCLAPI 镜像" : "Mojang 官方"));
    } catch (e) { toast(e.message, "err"); }
  }));

  $("#setMemRange").addEventListener("input", (e) => {
    $("#setMemLabel").textContent = e.target.value + " MB";
  });
  $("#setMemRange").addEventListener("change", async (e) => {
    try {
      await api("/api/config", { body: { memory: +e.target.value } });
      state.config.memory = +e.target.value;
      toast("默认内存已保存");
    } catch (err) { toast(err.message, "err"); }
  });

  $("#btnSaveJvm").addEventListener("click", async () => {
    try {
      await api("/api/config", { body: { jvm_args: $("#setJvmArgs").value } });
      toast("JVM 参数已保存");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#setAutoJava").addEventListener("change", async (e) => {
    try {
      const d = await api("/api/config", { body: { auto_java: e.target.checked } });
      state.config = d.config;
      toast(e.target.checked ? "Java 自动下载已开启" : "Java 自动下载已关闭");
    } catch (err) { toast(err.message, "err"); e.target.checked = !e.target.checked; }
  });

  const bindCheck = (sel, key, onMsg, offMsg) => {
    const el = $(sel);
    if (!el) return;
    el.addEventListener("change", async (e) => {
      try {
        const d = await api("/api/config", { body: { [key]: e.target.checked } });
        state.config = d.config;
        toast(e.target.checked ? onMsg : offMsg);
      } catch (err) { toast(err.message, "err"); e.target.checked = !e.target.checked; }
    });
  };
  bindCheck("#setAutoSelfCheck", "auto_selfcheck", "启动自检已开启", "启动自检已关闭（仍可手动点「自检」）");
  bindCheck("#setAutoAssets", "auto_assets", "自检会顺带补齐贴图音效", "自检不再下载贴图音效");

  $("#btnSaveClientId").addEventListener("click", async () => {
    const cid = $("#setClientId").value.trim();
    try {
      const d = await api("/api/config", { body: { client_id: cid } });
      state.config = d.config;
      toast(cid ? "微软应用 Client ID 已保存" : "已清空 Client ID");
    } catch (e) { toast(e.message, "err"); }
  });

  $$("[data-java]").forEach((b) => b.addEventListener("click", async () => {
    const major = b.dataset.java;
    b.disabled = true;
    const logBox = $("#javaLog");
    logBox.textContent = "";
    const add = (m) => {
      const d = document.createElement("div");
      d.textContent = m;
      logBox.appendChild(d);
      logBox.scrollTop = logBox.scrollHeight;
    };
    add(`开始安装 Java ${major}…`);
    try {
      await streamPost("/api/java/install", { major: +major }, (ev) => {
        if (ev.kind === "log") add(ev.message);
        else if (ev.kind === "error") add("错误：" + ev.message);
        else if (ev.kind === "done") add("完成");
      });
      toast(`Java ${major} 安装完成`);
      const d = await api("/api/java");
      state.java = d.java;
      renderSettings();
      renderHome();
    } catch (e) {
      add("失败：" + e.message);
      toast(e.message, "err");
    } finally {
      b.disabled = false;
    }
  }));

  // ---------- 联机 ----------
  const mp = { status: null, timer: null, versionsLoaded: false, scanning: false, wasRunning: false };

  async function copyText(text) {
    text = text == null ? "" : String(text);
    // 1) 手机版 WebView 原生桥
    if (typeof Android !== "undefined" && Android.copyText) {
      try { Android.copyText(text); return true; } catch (e) { /* 继续尝试其他方式 */ }
    }
    // 2) 电脑版 pywebview 原生剪贴板
    if (window.pywebview && window.pywebview.api && window.pywebview.api.copy_text) {
      try {
        const r = await window.pywebview.api.copy_text(text);
        if (!r || r.ok !== false) return true;
      } catch (e) { /* 继续 */ }
    }
    // 3) 浏览器 Clipboard API
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) { /* 继续 */ }
    // 4) execCommand 兜底
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.top = "-1000px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      if (ok) return true;
    } catch (e) { /* 继续 */ }
    // 5) 后端系统剪贴板兜底
    try {
      const r = await api("/api/clipboard", { body: { text } });
      return !!r.ok;
    } catch (e) { return false; }
  }

  // Ctrl+C 复制界面上选中的文字（WebView 里原生复制在部分版本不生效）
  document.addEventListener("keydown", async (ev) => {
    if (!(ev.ctrlKey || ev.metaKey) || String(ev.key || "").toLowerCase() !== "c") return;
    const t = ev.target;
    if (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || "")) return;
    const sel = window.getSelection ? window.getSelection() : null;
    const picked = sel ? sel.toString() : "";
    if (!picked) return;
    ev.preventDefault();
    const ok = await copyText(picked);
    toast(ok ? "已复制选中文字" : "复制失败，请重试", ok ? "" : "err");
  });

  async function loadMpVersions() {
    try {
      const d = await api("/api/versions?type=release");
      const list = d.versions || [];
      const installed = new Set(state.installed.map((v) => v.id));
      const sel = $("#mpVersion");
      sel.innerHTML = list.map((v) =>
        `<option value="${esc(v.id)}">${esc(v.id)}${installed.has(v.id) ? "（已安装）" : ""}</option>`).join("");
      const prefer = [state.launchVersion, ...list.filter((v) => installed.has(v.id)).map((v) => v.id)]
        .find((id) => id && list.some((v) => v.id === id));
      if (prefer) sel.value = prefer;
      mp.versionsLoaded = true;
    } catch {
      $("#mpVersion").innerHTML = `<option value="">版本列表加载失败，请到「版本」页刷新</option>`;
    }
  }

  /* ---------------- 跨网络联机 ---------------- */

  const WAN = { loaded: false, info: null, wanAddr: "", ports: {} };
  const TERRA = { busy: false, timer: null, last: null };

  function wanPorts() {
    return {
      java: +$("#mpJavaPort").value || 25565,
      bedrock: +$("#mpBedPort").value || 19132,
    };
  }

  function wanBadge(text, cls) {
    const el = $("#wanBadge");
    el.textContent = text;
    el.className = "wan-badge" + (cls ? " " + cls : "");
  }

  function renderWanAddrs(info) {
    const p = wanPorts();
    const items = [];
    if (info.has_wan6 && info.wan6) {
      items.push({
        tag: "公网 v6", cls: "wan6", addr: info.wan6, port: p.java,
        note: "外网能连，不限网络",
      });
    }
    if (info.public_v4 && !info.cgnat && !info.has_wan6) {
      items.push({
        tag: "公网 v4", cls: "wan6", addr: info.public_v4, port: p.java,
        note: "要先开门 / 端口映射才通",
      });
    }
    if (info.lan4) {
      items.push({
        tag: "内网 v4", cls: "", addr: info.lan4, port: p.java,
        note: "只有同一局域网能连",
      });
    }
    WAN.wanAddr = (info.has_wan6 && info.wan6) ? info.wan6
      : (!info.cgnat && info.public_v4) ? info.public_v4 : "";
    $("#btnWanCopy").disabled = !WAN.wanAddr;

    if (!items.length) {
      $("#wanAddrs").innerHTML = '<div class="muted">没读到可用地址，先连上网。</div>';
      return;
    }
    $("#wanAddrs").innerHTML = items.map((it) => {
      const full = (it.addr.includes(":") ? `[${it.addr}]` : it.addr) + ":" + it.port;
      return `<div class="wan-item">
        <span class="wan-tag ${it.cls}">${it.tag}</span>
        <code>${full}</code>
        <span class="wan-note">${it.note}</span>
        <button class="ghost-btn" data-wan-copy="${full}">复制</button>
      </div>`;
    }).join("");
  }

  async function loadWan(force = false) {
    if (WAN.loaded && !force) return;
    WAN.loaded = true;
    wanBadge("检测中…", "");
    try {
      const d = await api("/api/wan/info");
      WAN.info = d;
      renderWanAddrs(d);
      if (!d.public_v4) {
        wanBadge("查不到公网地址", "bad");
      } else if (d.cgnat) {
        wanBadge(`公网 ${d.public_v4} · 运营商大内网`, "bad");
      } else {
        wanBadge(`公网 ${d.public_v4}`, "ok");
      }
      await checkWanPorts();
    } catch (e) {
      wanBadge("检测失败", "bad");
      $("#wanAddrs").innerHTML = `<div class="muted">${e.message}</div>`;
    }
  }

  async function checkWanPorts() {
    const p = wanPorts();
    try {
      const d = await api(`/api/wan/ports?ports=${p.java},${p.bedrock}`);
      WAN.ports = d.ports || {};
      const j = WAN.ports[String(p.java)] || {};
      const b = WAN.ports[String(p.bedrock)] || {};
      const on = [];
      if (j.tcp) on.push(`Java ${p.java} 有人在听`);
      if (b.udp) on.push(`基岩 ${p.bedrock} 有人在听`);
      $("#wanTip").textContent = on.length
        ? "✓ " + on.join(" · ")
        : `端口没在听：先「开房间」或者让游戏开「对局域网开放」`;
    } catch {
      $("#wanTip").textContent = "端口检测失败";
    }
  }

  async function wanUpnp() {
    const btn = $("#btnWanUpnp");
    const p = wanPorts();
    const ports = Array.from(new Set([p.java, p.bedrock]));
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = "正在找路由器…";
    $("#wanTip").textContent = "正在问路由器能不能开端口…";
    try {
      const results = [];
      for (const port of ports) {
        const d = await api("/api/wan/upnp", { body: { action: "open", port } });
        results.push({ port, ...d.result });
      }
      const okOnes = results.filter((r) => r.ok);
      const bad = results.find((r) => !r.ok);
      if (okOnes.length) {
        const first = okOnes[0];
        WAN.wanAddr = first.addr || WAN.wanAddr;
        $("#btnWanCopy").disabled = !WAN.wanAddr;
        const portList = okOnes.map((r) => r.port).join(" / ");
        wanBadge(`已开门 · ${first.gateway || "路由器"}`, "ok");
        $("#wanTip").textContent =
          `✓ 路由器已把 ${portList} 转给本机${first.addr ? "，外网地址 " + first.addr : ""}` +
          (bad ? `（另一个端口没开成：${bad.error}）` : "");
      }
      if (bad && !okOnes.length) {
        wanBadge(bad.stage === "cgnat" ? "运营商大内网" : "没开成", "bad");
        $("#wanTip").textContent = `${bad.error}${bad.hint ? " —— " + bad.hint : ""}`;
      }
    } catch (e) {
      wanBadge("出错", "bad");
      $("#wanTip").textContent = e.message;
    } finally {
      btn.disabled = false;
      btn.textContent = old;
    }
  }

  async function wanProbe() {
    const raw = ($("#mpJoinAddr").value || "").trim();
    if (!raw) return toast("先填对方给的地址", "err");
    const kind = $("#wanProbeKind").value;
    let host = raw, port = 0;
    const m = /^\[([^\]]+)\](?::(\d+))?$/.exec(raw) || /^([^:]+):(\d+)$/.exec(raw);
    if (m) {
      host = m[1];
      port = m[2] ? +m[2] : 0;
    }
    if (!port) port = kind === "bedrock" ? 19132 : 25565;
    const out = $("#wanProbeOut");
    out.textContent = "正在连一次，最多 4 秒…";
    try {
      const d = await api(`/api/wan/probe?host=${encodeURIComponent(host)}&port=${port}&kind=${kind === "auto" ? "" : kind}`);
      const r = d.result || {};
      if (r.ok && r.type === "bedrock") {
        out.innerHTML = `<b class="ok">通</b> · ${r.motd || "基岩版世界"} · 版本 ${r.version || "?"}`
          + ` · ${r.players}/${r.max} 人 · ${r.ms} ms　网络这层没问题，游戏里直接加这个地址。`;
      } else if (r.ok) {
        out.innerHTML = `<b class="ok">端口通</b> · ${r.ms} ms　能否进去还要看版本、白名单、正版验证。`;
      } else {
        out.innerHTML = `<b class="bad">连不上</b>：${r.error || "未知原因"}`;
      }
    } catch (e) {
      out.innerHTML = `<b class="bad">测试失败</b>：${e.message}`;
    }
  }

  async function loadMultiplayer() {
    if (!mp.versionsLoaded) loadMpVersions();
    loadWan();
    loadTerracotta();
    try {
      if (!mp.status) {
        const info = await api("/api/lan/info");
        $("#mpJavaAddr").textContent = info.java_addr;
        $("#mpBedAddr").textContent = info.bedrock_addr;
      }
    } catch { /* ignore */ }
    if (!$("#mpRooms").innerHTML.trim()) renderMpRooms({ java: [], bedrock: [] });
    await refreshMpStatus();
    if (!mp.timer) mp.timer = setInterval(refreshMpStatus, 2000);
  }

  function renderMpStatus(d) {
    const st = d.state || "idle";
    if (d.java_addr) $("#mpJavaAddr").textContent = d.java_addr;
    if (d.bedrock_addr) $("#mpBedAddr").textContent = d.bedrock_addr;

    const label = {
      idle: "未开房间", preparing: "正在准备服务端与组件…",
      starting: "正在启动服务端…", running: "✓ 房间运行中",
      stopping: "正在关闭…", error: "启动失败",
    }[st] || st;
    const box = $("#mpStatus");
    box.className = "dl-tip";
    box.textContent = st === "error" ? `${label}：${d.error || "未知错误"}` : label;
    box.style.color = st === "error" ? "var(--red)"
      : st === "running" ? "var(--green)" : "";

    const busy = ["preparing", "starting", "running", "stopping"].includes(st);
    $("#btnMpStart").disabled = busy;
    $("#btnMpStop").disabled = !busy;

    const log = $("#mpLog");
    const lines = d.logs || [];
    log.innerHTML = lines.length ? lines.map((l) => `<div>${esc(l)}</div>`).join("")
      : `<span class="muted">还没有日志</span>`;
    log.scrollTop = log.scrollHeight;

    if (st === "running" && !mp.wasRunning) {
      mp.wasRunning = true;
      toast("互通房间已开，亲友现在就能加入了");
    }
    if (st !== "running") mp.wasRunning = false;
  }

  async function refreshMpStatus() {
    if (!$("#page-multiplayer").classList.contains("active")) {
      if (mp.timer) { clearInterval(mp.timer); mp.timer = null; }
      return;
    }
    try {
      const d = await api("/api/crossplay/status");
      mp.status = d;
      renderMpStatus(d);
    } catch { /* ignore */ }
  }

  $("#btnMpStart").addEventListener("click", async () => {
    const version = $("#mpVersion").value;
    if (!version) return toast("请选择要开房间的游戏版本", "err");
    if (!$("#mpEula").checked) return toast("请先勾选同意 Minecraft EULA", "err");
    try {
      await api("/api/crossplay/start", {
        body: {
          version,
          memory: +$("#mpMemory").value || 2048,
          javaPort: +$("#mpJavaPort").value || 25565,
          bedrockPort: +$("#mpBedPort").value || 19132,
          eula: true,
        },
      });
      toast("正在准备并启动房间…");
      await refreshMpStatus();
      if (!mp.timer) mp.timer = setInterval(refreshMpStatus, 2000);
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnMpStop").addEventListener("click", async () => {
    try {
      await api("/api/crossplay/stop", { body: {} });
      toast("正在关闭房间…");
      await refreshMpStatus();
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnMpPrepare").addEventListener("click", async () => {
    const version = $("#mpVersion").value;
    if (!version) return toast("请选择版本", "err");
    try {
      await api("/api/crossplay/prepare", { body: { version } });
      startTaskPolling();
      toast("组件已加入下载队列");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnWanUpnp").addEventListener("click", wanUpnp);
  $("#btnWanProbe").addEventListener("click", wanProbe);

  // ---------------- 陶瓦联机 ----------------
  function terraBadge(text, cls) {
    const b = $("#terraBadge");
    if (!b) return;
    b.textContent = text;
    b.className = "wan-badge" + (cls ? " " + cls : "");
  }

  function terraName() {
    return ($("#terraPlayer").value || "").trim();
  }

  function terraRender(d) {
    TERRA.last = d;
    if (!d || d.ok === false) {
      terraBadge("未启动", "bad");
      $("#terraState").textContent = (d && d.error) || "陶瓦没有启动";
      $("#terraRoomRow").hidden = true;
      $("#terraMembers").textContent = "";
      return;
    }
    const st = String(d.state || "waiting");
    const room = d.room || "";
    const names = { HOST: "房主", LOCAL: "本机", GUEST: "玩家" };
    const members = (d.profiles || []).map((p) =>
      `${p.name || "匿名"}（${names[p.kind] || p.kind || "玩家"}）`).join(" · ");
    $("#terraMembers").textContent = members ? "房间成员：" + members : "";
    $("#terraRoomRow").hidden = !room;
    if (room) $("#terraRoom").textContent = room;

    const map = {
      waiting: ["待机", "", "点「创建房间」开房，或填邀请码加入。"],
      "host-scanning": ["等待局域网世界", "warn",
        "请在游戏里进入存档 → 对局域网开放。陶瓦会自动扫描到端口。"],
      "host-starting": ["正在创建房间…", "warn", "马上就好。"],
      "host-ok": ["房间已就绪", "ok",
        "把邀请码发给 FCL / PCL CE / HMCL 的玩家，他们粘贴即可加入。"],
      "guest-connecting": ["正在连接…", "warn", "正在通过陶瓦 P2P 连接房主。"],
      "guest-starting": ["正在组网…", "warn",
        "NAT 难度：" + (d.difficulty || "UNKNOWN") + "，请稍等。"],
      "guest-ok": ["已加入", "ok",
        "打开游戏的「多人游戏」就能看到局域网房间；直连地址：" + (d.url || "127.0.0.1")],
      exception: ["连接异常", "bad", terraErrorText(d.type)],
    };
    const it = map[st] || [st, "", ""];
    terraBadge(it[0], it[1]);
    $("#terraState").textContent = st === "host-ok"
      ? "房间已就绪，等待其他玩家加入"
      : (st === "guest-ok" ? "已加入房间" : it[0]);
    $("#terraHint").textContent = it[2];

    $("#terraHost").disabled = TERRA.busy || st !== "waiting" && st !== "exception";
    $("#terraJoin").disabled = TERRA.busy || st !== "waiting" && st !== "exception";
    $("#terraLeave").disabled = TERRA.busy || st === "waiting";
  }

  function terraErrorText(type) {
    const m = {
      0: "连不上房主：房间已关闭或网络不稳定。",
      1: "与房主的连接中断。",
      2: "加入方的陶瓦组网崩溃了，点「离开/重置」再试。",
      3: "房主的陶瓦组网崩溃了，请房主重开。",
      4: "房主退出了存档，房间自动关闭。",
      5: "陶瓦协议错误，请更新版本后重试。",
    };
    return m[type] || "连接异常，点「离开/重置」后重试。";
  }

  async function terraRefresh() {
    if (!$("#page-multiplayer").classList.contains("active")) return;
    try {
      const d = await api("/api/terracotta/status");
      terraRender(d);
    } catch (e) {
      terraBadge("不可用", "bad");
      $("#terraState").textContent = e.message;
    }
  }

  function loadTerracotta() {
    terraRefresh();
    if (!TERRA.timer) TERRA.timer = setInterval(terraRefresh, 1500);
  }

  async function terraPrepare() {
    try { await api("/api/terracotta/prepare", { body: {} }); } catch { /* PC 无此接口 */ }
  }

  async function terraHost() {
    if (TERRA.busy) return;
    TERRA.busy = true;
    try {
      await terraPrepare();
      const d = await api("/api/terracotta/start", { body: { player: terraName() } });
      terraRender(d);
      toast("已创建陶瓦房间，请在游戏里开放局域网世界");
    } catch (e) {
      toast("创建房间失败：" + e.message, "err");
    } finally {
      TERRA.busy = false;
      terraRefresh();
    }
  }

  async function terraJoin() {
    const room = ($("#terraCode").value || "").trim();
    if (!room) return toast("先粘贴邀请码", "err");
    if (TERRA.busy) return;
    TERRA.busy = true;
    try {
      await terraPrepare();
      const d = await api("/api/terracotta/join", {
        body: { room, player: terraName() },
      });
      terraRender(d);
      toast("正在加入陶瓦房间…");
    } catch (e) {
      toast("加入失败：" + e.message, "err");
    } finally {
      TERRA.busy = false;
      terraRefresh();
    }
  }

  async function terraLeave() {
    try {
      const d = await api("/api/terracotta/leave", { body: {} });
      terraRender(d);
      toast("已离开陶瓦房间");
    } catch (e) { toast(e.message, "err"); }
  }

  $("#terraHost").addEventListener("click", terraHost);
  $("#terraJoin").addEventListener("click", terraJoin);
  $("#terraLeave").addEventListener("click", terraLeave);

  $("#btnWanCopy").addEventListener("click", async () => {
    if (!WAN.wanAddr) return toast("没有可复制的公网地址", "err");
    const p = wanPorts();
    const addr = (WAN.wanAddr.includes(":") ? `[${WAN.wanAddr}]` : WAN.wanAddr) + ":" + p.java;
    const ok = await copyText(addr);
    toast(ok ? "外网地址已复制" : "复制失败", ok ? "" : "err");
  });

  $("#wanAddrs").addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-wan-copy]");
    if (!b) return;
    const ok = await copyText(b.dataset.wanCopy);
    toast(ok ? "地址已复制" : "复制失败", ok ? "" : "err");
  });

  ["mpJavaPort", "mpBedPort"].forEach((id) => {
    $("#" + id).addEventListener("change", () => {
      if (WAN.info) renderWanAddrs(WAN.info);
      checkWanPorts();
    });
  });

  $("#btnMpShare").addEventListener("click", async () => {
    const d = mp.status || {};
    const text = [
      "=== MCLite 互通联机 ===",
      `Java 版：${d.java_addr || $("#mpJavaAddr").textContent}`,
      `基岩版：${d.bedrock_addr || $("#mpBedAddr").textContent}`,
      d.version ? `版本：${d.version}` : "",
      "同一局域网直接用上面的地址；跨网络点「让路由器开门」，再把外网地址发给对方。",
    ].filter(Boolean).join("\n");
    const ok = await copyText(text);
    toast(ok ? "分享信息已复制" : "复制失败，请手动抄写", ok ? "" : "err");
  });

  $$(".mp-copy").forEach((b) => b.addEventListener("click", async () => {
    const txt = ($("#" + b.dataset.copy)?.textContent || "").trim();
    const ok = await copyText(txt);
    toast(ok ? "已复制 " + txt : "复制失败", ok ? "" : "err");
  }));

  function renderMpRooms(d) {
    const rooms = [
      ...(d.java || []).map((r) => ({ ...r, edition: "java" })),
      ...(d.bedrock || []).map((r) => ({ ...r, edition: "bedrock" })),
    ];
    const box = $("#mpRooms");
    if (!rooms.length) {
      box.innerHTML = `<div class="empty"><strong>没有发现房间</strong>
        让朋友在游戏里「对局域网开放」，或自己在上方开一个互通房间</div>`;
      return;
    }
    box.innerHTML = rooms.map((r) => `
      <div class="mr-card">
        <div class="mr-head">
          <div class="mod-icon">${r.edition === "java" ? "J" : "B"}</div>
          <div class="mr-title">
            <strong>${esc(r.motd || "Minecraft 世界")}</strong>
            <span>${esc(r.host)}:${r.port} · ${r.edition === "java" ? "Java 版" : "基岩版"}${r.version ? " · " + esc(r.version) : ""}</span>
          </div>
        </div>
        <div class="mr-desc">${r.players != null ? `在线 ${r.players}/${r.max}` : "在线人数未知"}</div>
        <div class="mr-foot">
          <span class="muted" style="font-size:11px">${
            r.source === "local" ? "本机" : r.source === "subnet" ? "同网段" : "局域网广播"}</span>
          <button class="vc-btn accent" data-join="${esc(r.host)}:${r.port}" data-edition="${r.edition}"
            style="flex:0 0 auto;padding:6px 12px">加入</button>
        </div>
      </div>`).join("");

    $$("[data-join]", box).forEach((b) => b.addEventListener("click", () => {
      const addr = b.dataset.join;
      if (b.dataset.edition === "bedrock") {
        $("#mpJoinAddr").value = addr;
        return toast("基岩版请在游戏「服务器」里添加该地址（端口 19132）", "err");
      }
      joinServer(addr);
    }));
  }

  $("#btnMpScan").addEventListener("click", async () => {
    if (mp.scanning) return;
    mp.scanning = true;
    const btn = $("#btnMpScan");
    btn.disabled = true;
    btn.textContent = "扫描中…";
    $("#mpScanTip").textContent = "正在扫描同网络…（约 5 秒）";
    try {
      const d = await api("/api/lan/scan?deep=1&duration=3");
      renderMpRooms(d);
      $("#mpScanTip").textContent =
        `找到 ${(d.java || []).length} 个 Java 世界、${(d.bedrock || []).length} 个基岩版世界`;
    } catch (e) {
      toast(e.message, "err");
      $("#mpScanTip").textContent = "扫描失败";
    } finally {
      mp.scanning = false;
      btn.disabled = false;
      btn.textContent = "扫描局域网";
    }
  });

  $("#btnMpJoin").addEventListener("click", () => {
    const addr = $("#mpJoinAddr").value.trim();
    if (!addr) return toast("请输入服务器地址", "err");
    joinServer(addr);
  });

  async function joinServer(addr) {
    if (!state.launchVersion) return toast("请先在「启动」页选择一个版本", "err");
    if (!state.currentAccount) return toast("请先在「账号」页添加并选择一个账号", "err");
    const [host, portStr] = addr.split(":");
    const port = parseInt(portStr || "25565", 10) || 25565;
    document.querySelector('.nav-item[data-page="home"]').click();
    $("#launchLog").innerHTML = "";
    logLine(`正在连接 ${host}:${port} …`, "dim");
    const btn = $("#btnPlay");
    if (btn) btn.disabled = true;
    try {
      await streamPost("/api/launch", {
        version: state.launchVersion,
        account: state.currentAccount,
        memory: +$("#memRange").value,
        server: host,
        serverPort: port,
      }, (ev) => {
        if (ev.kind === "log") logLine(ev.message, ev.level === "error" ? "err" : "dim");
        else if (ev.kind === "launching") logLine(ev.message, "ok");
        else if (ev.kind === "started") {
          logLine(`游戏进程已启动 (pid ${ev.pid})`, "ok");
          fillAssetsInBackground(state.launchVersion);
        }
        else if (ev.kind === "game-log") logLine(ev.line, "game");
        else if (ev.kind === "exit") logLine(ev.message, ev.code === 0 ? "ok" : "err");
        else if (ev.kind === "error") logLine("错误: " + ev.message, "err");
      });
    } catch (e) {
      logLine("启动失败: " + e.message, "err");
      toast(e.message, "err");
    } finally {
      if (btn) btn.disabled = false;
      loadStatus();
    }
  }

  // ---------- 字节格式化 / 速度 ----------
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + " GB";
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
    if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
    return n + " B";
  }

  function speedText(t) {
    return t.unit === "bytes" ? fmtBytes(t.speed) + "/s" : t.speed + " 项/秒";
  }

  // ---------- 主题 ----------
  const THEME_COLORS = {
    starry: "#030a20", dark: "#0d1014", light: "#f4f6fa", midnight: "#070b16",
    forest: "#07110c", ember: "#120b08", sakura: "#fdf3f7",
    ocean: "#04121a", amethyst: "#0b0714", sand: "#f7f1e3",
  };

  function applyTheme(t) {
    if (!THEME_COLORS[t]) t = "dark";
    const light = t === "light" || t === "sakura" || t === "sand";
    document.body.classList.toggle("light", light);
    document.body.classList.toggle("theme-alt", !light && t !== "dark" && t !== "starry");
    document.body.dataset.theme = t;
    $$("#themeSeg button").forEach((b) =>
      b.classList.toggle("active", b.dataset.theme === t));
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", THEME_COLORS[t] || "#0d1014");
    try { localStorage.setItem("mclite.theme", t); } catch { /* 隐私模式 */ }
  }

  let savedTheme = "starry";
  try {
    savedTheme = localStorage.getItem("mclite.theme") || "starry";
    // 旧版默认的深色主题迁移到新的星夜主题；用户手动选过其它主题则保留
    if (savedTheme === "dark" && !localStorage.getItem("mclite.starry_migrated")) {
      savedTheme = "starry";
      localStorage.setItem("mclite.starry_migrated", "1");
    }
  } catch { /* 忽略 */ }
  applyTheme(savedTheme);

  $$("#themeSeg button").forEach((b) =>
    b.addEventListener("click", () => applyTheme(b.dataset.theme)));

  // ---------- 整合包 ----------
  const PACK = { loading: false };

  $$(".pack-tab").forEach((t) => t.addEventListener("click", () => {
    $$(".pack-tab").forEach((x) => x.classList.remove("active"));
    t.classList.add("active");
    $$(".pack-panel").forEach((p) => p.classList.remove("active"));
    $("#ptab-" + t.dataset.ptab).classList.add("active");
    if (t.dataset.ptab === "installed") loadPacks();
    if (t.dataset.ptab === "custom") loadPackBuilder();
  }));

  function packCard(h) {
    return `
      <div class="mr-card">
        <div class="mr-head">
          ${h.icon_url
            ? `<img src="${esc(h.icon_url)}" alt="" loading="lazy">`
            : `<div class="mod-icon">${esc((h.title || "?")[0])}</div>`}
          <div class="mr-title">
            <strong>${esc(h.title)}</strong>
            <span>by ${esc(h.author || "?")} <span class="pack-badge">整合包</span></span>
          </div>
        </div>
        <div class="mr-desc">${esc(h.description || "")}</div>
        <div class="mr-foot">
          <div class="mr-dl"><span>↓ ${fmtNum(h.downloads)}</span><span>♥ ${fmtNum(h.follows)}</span></div>
          <button class="vc-btn accent" data-pack="${esc(h.slug)}"
                  data-title="${esc(h.title)}"
                  style="flex:0 0 auto;padding:6px 12px">安装</button>
        </div>
      </div>`;
  }

  async function doPackSearch() {
    const box = $("#packList");
    const q = $("#packQuery").value.trim();
    if (!q) return toast("先输入整合包名", "err");
    if (PACK.loading) return;
    PACK.loading = true;
    box.innerHTML = `<div class="empty"><span class="spinner"></span> 搜索中…</div>`;
    try {
      const d = await api("/api/modpack/search?q=" + encodeURIComponent(q));
      const hits = d.hits || [];
      box.innerHTML = hits.length
        ? hits.map(packCard).join("")
        : `<div class="empty"><strong>没有结果</strong>换个关键词试试</div>`;
      $$("[data-pack]", box).forEach((b) =>
        b.addEventListener("click", () => installPack(b)));
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>搜索失败</strong>${esc(e.message)}</div>`;
    } finally {
      PACK.loading = false;
    }
  }

  async function installPack(btn) {
    const slug = btn.dataset.pack;
    const name = btn.dataset.title || slug;
    const old = btn.textContent;
    btn.disabled = true;
    btn.textContent = "查版本…";
    try {
      const v = await api("/api/modpack/versions?slug=" + encodeURIComponent(slug));
      const list = v.versions || [];
      if (!list.length) throw new Error("这个整合包没有可用版本");
      const latest = list[0];
      const mc = (latest.game_versions || []).slice(-1)[0] || "";
      btn.textContent = "加入队列…";
      await api("/api/modpack/install", {
        body: { version: latest.id, slug, name, mc },
      });
      toast(`已加入任务队列：${name}${mc ? " · MC " + mc : ""}`);
      const dock = $("#taskDock");
      if (dock) dock.classList.remove("collapsed");
    } catch (e) {
      toast(e.message, "err");
    } finally {
      btn.textContent = old;
      btn.disabled = false;
    }
  }

  async function loadPacks() {
    const box = $("#packInstalledList");
    if (!box) return;
    try {
      const d = await api("/api/modpack/installed");
      const packs = d.packs || [];
      box.innerHTML = packs.length
        ? packs.map((p) => `
          <div class="pack-row">
            <div class="pr-main">
              <strong>${esc(p.name || p.slug)}</strong>
              <span>${esc(p.loader || "vanilla")}${p.loaderVersion ? " " + esc(p.loaderVersion) : ""} · MC ${esc(p.mc || "?")} · ${fmtBytes(p.size)}</span>
              <span title="${esc(p.dir || "")}">${esc(p.dir || "")}</span>
            </div>
            <div class="pr-acts">
              <button class="ghost-btn" data-openpack="${esc(p.slug)}">打开目录</button>
              <button class="ghost-btn" data-delpack="${esc(p.slug)}">删除</button>
            </div>
          </div>`).join("")
        : `<div class="empty"><strong>还没有整合包</strong>去「找整合包」装一个</div>`;

      $$("[data-delpack]", box).forEach((b) => b.addEventListener("click", async () => {
        if (!confirm("删除这个整合包？整个实例目录都会删掉。")) return;
        b.disabled = true;
        try {
          await api("/api/modpack/remove", { body: { slug: b.dataset.delpack } });
          toast("已删除");
          loadPacks();
        } catch (e) {
          toast(e.message, "err");
          b.disabled = false;
        }
      }));

      $$("[data-openpack]", box).forEach((b) => b.addEventListener("click", async () => {
        try {
          await api("/api/modpack/open?slug=" + encodeURIComponent(b.dataset.openpack));
        } catch (e) { toast(e.message, "err"); }
      }));
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  $("#btnPackSearch").addEventListener("click", doPackSearch);
  $("#packQuery").addEventListener("keydown", (e) => {
    if (e.key === "Enter") doPackSearch();
  });
  $("#btnOpenPackDir").addEventListener("click", async () => {
    try { await api("/api/modpack/open"); } catch (e) { toast(e.message, "err"); }
  });

  // ---------- 定制整合包 ----------
  let packBuilderMods = [];

  async function loadPackBuilder() {
    const sel = $("#pkBase");
    if (!sel) return;
    const prev = sel.value || state.modVersion || state.launchVersion;
    sel.innerHTML = state.installed.length
      ? state.installed.map((v) => `<option value="${esc(v.id)}">${esc(v.id)}</option>`).join("")
      : `<option value="">（没有已安装版本，先装一个）</option>`;
    if (state.installed.some((v) => v.id === prev)) sel.value = prev;
    await loadPackBuilderMods();
  }

  async function loadPackBuilderMods() {
    const box = $("#pkMods");
    const vid = $("#pkBase")?.value;
    if (!vid) {
      box.innerHTML = `<div class="empty">先选择一个已安装版本</div>`;
      return;
    }
    box.innerHTML = `<div class="empty"><span class="spinner"></span> 读取模组…</div>`;
    try {
      const d = await api(`/api/mods?version=${encodeURIComponent(vid)}`);
      packBuilderMods = d.mods || [];
      if (!packBuilderMods.length) {
        box.innerHTML = `<div class="empty">这个版本还没有模组</div>`;
        return;
      }
      box.innerHTML = packBuilderMods.map((m) => `
        <label class="pick-mod">
          <input type="checkbox" data-packmod data-file="${esc(m.file)}" checked>
          <span class="pm-main">
            <span class="pm-name">${esc(m.name || m.file)}</span>
            <span class="pm-sub">${esc(m.file)} · ${esc(m.loader || "unknown")}${m.version ? " " + esc(m.version) : ""}${m.enabled === false ? " · 已禁用" : ""}</span>
          </span>
        </label>`).join("");
      const all = $("#pkSelectAll");
      if (all) all.checked = true;
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  $("#pkBase")?.addEventListener("change", loadPackBuilderMods);
  $("#pkSelectAll")?.addEventListener("change", (e) => {
    $$("#pkMods [data-packmod]").forEach((x) => { x.checked = e.target.checked; });
  });

  $("#btnPackBuild")?.addEventListener("click", async () => {
    const vid = $("#pkBase")?.value || "";
    const mods = $$("#pkMods [data-packmod]").filter((x) => x.checked).length;
    if (!vid) return toast("先选择一个已安装版本", "err");
    if (!mods) return toast("至少选一个模组", "err");
    const b = $("#btnPackBuild");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "正在打包…";
    try {
      const d = await api("/api/modpack/custom/build", {
        body: {
          version: vid,
          name: $("#pkName").value.trim() || "自定义整合包",
          pack_version: $("#pkVersion").value.trim() || "1.0.0",
          author: $("#pkAuthor").value.trim(),
          description: $("#pkDesc").value.trim(),
          mods: $$("#pkMods [data-packmod]").filter((x) => x.checked).map((x) => x.dataset.file),
          include_config: !!$("#pkConfig")?.checked,
          include_options: !!$("#pkOptions")?.checked,
          format: $("#pkFormat")?.value || "zip",
          include_resourcepacks: !!$("#pkResourcepacks")?.checked,
          include_shaderpacks: !!$("#pkShaderpacks")?.checked,
          include_saves: !!$("#pkSaves")?.checked,
          include_game: !!$("#pkGame")?.checked,
        },
      });
      const p = d.pack;
      const box = $("#packBuildResult");
      box.hidden = false;
      const detail = p.format === "zip"
        ? `包含 ${p.files} 个文件`
        : `${p.files} 个可下载文件 / ${p.overrides} 个覆盖文件`;
      box.innerHTML = `<strong>已生成：${esc(p.name)}</strong>
        <small>${esc(p.file)} · ${fmtBytes(p.size)} · ${esc(p.format)} · ${detail}</small>
        <button class="ghost-btn" id="btnPackOpenOut">打开导出目录</button>
        <button class="ghost-btn" id="btnPackCopyPath">复制路径</button>`;
      $("#btnPackOpenOut")?.addEventListener("click", async () => {
        try { await api("/api/modpack/open?custom=1"); } catch (e) { toast(e.message, "err"); }
      });
      $("#btnPackCopyPath")?.addEventListener("click", async () => {
        const ok = await copyText(p.path);
        toast(ok ? "路径已复制" : "复制失败", ok ? "" : "err");
      });
      toast(`已生成 ${p.file}`);
    } catch (e) { toast(e.message, "err"); }
    finally { b.disabled = false; b.textContent = old; }
  });

  $("#btnPackImport")?.addEventListener("click", () => $("#pkImportFile")?.click());
  $("#pkImportFile")?.addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    const old = $("#btnPackImport").textContent;
    $("#btnPackImport").disabled = true;
    $("#btnPackImport").textContent = "正在导入…";
    try {
      const res = await fetch(`/api/modpack/import?name=${encodeURIComponent(f.name)}`, {
        method: "POST", body: f,
      });
      const d = await res.json();
      if (!res.ok || !d.ok) throw new Error(d.error || "导入失败");
      toast(`已导入整合包：${d.pack.name}`);
      const tab = $(".pack-tab[data-ptab='installed']");
      if (tab) tab.click();
    } catch (e) { toast(e.message, "err"); }
    finally {
      $("#btnPackImport").disabled = false;
      $("#btnPackImport").textContent = old;
      e.target.value = "";
    }
  });


  // ---------- 开发工作台 ----------
  const DEV = { projects: [], current: null, files: [], path: "" };

  async function loadDevProjects() {
    const box = $("#devProjects");
    if (!box) return;
    try {
      const d = await api("/api/dev/projects");
      DEV.projects = d.projects || [];
      box.innerHTML = DEV.projects.length
        ? DEV.projects.map((p) => `
          <button class="dev-project" data-devproj="${esc(p.id)}">
            <strong>${esc(p.name)}</strong>
            <span>${esc(p.kind)} · MC ${esc(p.mc || "?")} · ${fmtBytes(p.size || 0)}</span>
          </button>`).join("")
        : `<div class="empty">还没有项目，先建一个</div>`;
      $$("[data-devproj]", box).forEach((b) => b.addEventListener("click", () => openDevProject(b.dataset.devproj)));
      if (DEV.current && DEV.projects.some((p) => p.id === DEV.current)) {
        openDevProject(DEV.current);
      } else if (DEV.projects.length && !DEV.current) {
        openDevProject(DEV.projects[0].id);
      }
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  async function openDevProject(pid) {
    const meta = DEV.projects.find((p) => p.id === pid);
    if (!meta) return;
    DEV.current = pid;
    DEV.path = "";
    $("#devTitle").textContent = `${meta.name} · ${meta.kind}`;
    $("#devLog").textContent = "构建日志会显示在这里";
    $("#devEditor").value = "";
    $("#devPath").textContent = "未打开文件";
    $$("[data-devproj]").forEach((b) => b.classList.toggle("active", b.dataset.devproj === pid));
    try {
      const d = await api(`/api/dev/files?project=${encodeURIComponent(pid)}`);
      DEV.files = d.files || [];
      const box = $("#devFiles");
      const texts = DEV.files.filter((f) => f.text);
      box.innerHTML = texts.length
        ? texts.map((f) => `<button class="dev-file" data-devfile="${esc(f.path)}">${esc(f.path)}</button>`).join("")
        : `<div class="empty">没有可编辑的文本文件</div>`;
      $$("[data-devfile]", box).forEach((b) => b.addEventListener("click", () => openDevFile(b.dataset.devfile)));
      if (texts.length) openDevFile(texts[0].path);
    } catch (e) {
      $("#devFiles").innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  async function openDevFile(path) {
    if (!DEV.current) return;
    try {
      const d = await api(`/api/dev/file?project=${encodeURIComponent(DEV.current)}&path=${encodeURIComponent(path)}`);
      DEV.path = path;
      $("#devEditor").value = d.text || "";
      $("#devPath").textContent = path;
      $$("[data-devfile]").forEach((b) => b.classList.toggle("active", b.dataset.devfile === path));
    } catch (e) { toast(e.message, "err"); }
  }

  $("#btnDevCreate")?.addEventListener("click", async () => {
    const b = $("#btnDevCreate");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "创建中…";
    try {
      const d = await api("/api/dev/create", { body: {
        kind: $("#devKind").value, name: $("#devName").value.trim(),
        id: $("#devId").value.trim(), mc: $("#devMc").value.trim() || "1.21.4",
        author: state.config.playerName || state.config.username || "MCLite",
      } });
      toast(`项目已创建：${d.project.name}`);
      DEV.current = d.project.id;
      await loadDevProjects();
    } catch (e) { toast(e.message, "err"); }
    finally { b.disabled = false; b.textContent = old; }
  });

  $("#btnDevSave")?.addEventListener("click", async () => {
    if (!DEV.current) return toast("先打开一个项目", "err");
    let path = DEV.path;
    if (!path) {
      path = prompt("文件路径，例如 src/main/java/com/example/MyMod.java");
      if (!path) return;
    }
    try {
      await api("/api/dev/save", { body: { project: DEV.current, path, text: $("#devEditor").value } });
      toast("已保存");
      DEV.path = path;
      $("#devPath").textContent = path;
      await openDevProject(DEV.current);
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnDevNewFile")?.addEventListener("click", async () => {
    if (!DEV.current) return toast("先打开一个项目", "err");
    const path = prompt("新文件路径（会创建目录），例如 assets/mymod/lang/zh_cn.json");
    if (!path) return;
    try {
      await api("/api/dev/save", { body: { project: DEV.current, path, text: "" } });
      DEV.path = path;
      await openDevProject(DEV.current);
      toast("文件已创建");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnDevBuild")?.addEventListener("click", async () => {
    if (!DEV.current) return toast("先打开一个项目", "err");
    const b = $("#btnDevBuild");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "构建中…";
    $("#devLog").textContent = "正在构建…\nFabric 项目首次构建会下载 Gradle 和依赖，请稍等。";
    try {
      const d = await api("/api/dev/build", { body: { project: DEV.current } });
      $("#devLog").textContent = (d.output || "") + "\n" + (d.message || "");
      toast(d.message || "构建完成");
    } catch (e) {
      $("#devLog").textContent = e.message;
      toast("构建失败", "err");
    } finally { b.disabled = false; b.textContent = old; }
  });

  $("#btnDevInstall")?.addEventListener("click", async () => {
    if (!DEV.current) return toast("先打开一个项目", "err");
    const b = $("#btnDevInstall");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "安装中…";
    try {
      const d = await api("/api/dev/install", { body: {
        project: DEV.current, version: state.modVersion || state.launchVersion || "",
      } });
      $("#devLog").textContent = d.message || "已安装";
      toast(d.message || "已安装");
    } catch (e) { toast(e.message, "err"); }
    finally { b.disabled = false; b.textContent = old; }
  });

  $("#btnDevOpen")?.addEventListener("click", async () => {
    if (!DEV.current) return toast("先打开一个项目", "err");
    try { await api(`/api/dev/open?project=${encodeURIComponent(DEV.current)}`); } catch (e) { toast(e.message, "err"); }
  });

  // ---------- 服务器模组同步 ----------
  function loadSyncSettings() {
    if (!$("#syncUrl")) return;
    $("#syncUrl").value = state.config.sync_url || "";
    $("#syncAuto").checked = !!state.config.sync_auto;
  }

  async function saveSyncSettings() {
    try {
      const d = await api("/api/config", { body: {
        sync_url: $("#syncUrl").value.trim(), sync_auto: !!$("#syncAuto").checked,
      } });
      if (d.config) state.config = d.config;
    } catch (e) { toast(e.message, "err"); }
  }

  $("#syncAuto")?.addEventListener("change", saveSyncSettings);
  $("#syncUrl")?.addEventListener("change", saveSyncSettings);

  $("#btnSyncExport")?.addEventListener("click", async () => {
    const vid = state.modVersion || $("#modVersionSel")?.value || "";
    try {
      const d = await api("/api/sync/export", { body: { version: vid } });
      $("#syncStatus").textContent = `已导出 ${d.file}，含 ${d.mods} 个模组，${fmtBytes(d.size)}；把它上传到服务器或网盘，客户端填地址即可。`;
      toast("同步包已导出");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btnSyncOpen")?.addEventListener("click", async () => {
    try { await api("/api/sync/open"); } catch (e) { toast(e.message, "err"); }
  });

  $("#btnSyncNow")?.addEventListener("click", async () => {
    const vid = state.modVersion || $("#modVersionSel")?.value || "";
    const b = $("#btnSyncNow");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "同步中…";
    try {
      await saveSyncSettings();
      const d = await api("/api/sync/now", { body: { version: vid, url: $("#syncUrl").value.trim() } });
      $("#syncStatus").textContent = `同步完成：新增 ${d.added} / 更新 ${d.updated} / 移除 ${d.removed}，共 ${d.total} 个模组。`;
      toast("服务器模组同步完成");
    } catch (e) {
      $("#syncStatus").textContent = e.message;
      toast(e.message, "err");
    } finally { b.disabled = false; b.textContent = old; }
  });


  // ---------- 意见反馈 ----------
  const FEEDBACK_MAIL = "3102327602@qq.com";

  function feedbackDraft() {
    const text = ($("#fbText")?.value || "").trim();
    const type = $("#fbType")?.value || "其他";
    const contact = ($("#fbContact")?.value || "").trim();
    const includeInfo = !!$("#fbInfo")?.checked;
    const version = state.status?.version || "1.5.0.2";
    const platform = `${navigator.platform || ""} / ${navigator.userAgent || ""}`.slice(0, 180);
    let body = text;
    if (contact) body += `\n\n联系方式：${contact}`;
    if (includeInfo) body += `\n版本：${version}\n环境：${platform}`;
    return { text, type, contact, include_info: includeInfo, version, platform, body };
  }

  function feedbackCheck() {
    const f = feedbackDraft();
    if (!f.text) {
      toast("先写点反馈内容", "err");
      return null;
    }
    return f;
  }

  $("#btnFeedbackSend")?.addEventListener("click", async () => {
    const f = feedbackCheck();
    if (!f) return;
    const b = $("#btnFeedbackSend");
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "正在打开邮件…";
    try {
      const d = await api("/api/feedback", { body: {
        type: f.type, text: f.text, contact: f.contact, include_info: f.include_info,
        version: f.version, platform: f.platform,
      } });
      $("#fbStatus").textContent = d.opened
        ? `已打开邮件客户端，收件人 ${FEEDBACK_MAIL}，正文已经填好；在邮件里点发送即可。`
        : `邮件客户端没有打开，反馈内容已保存到本地；可以复制内容后手动发到 ${FEEDBACK_MAIL}。`;
      toast(d.opened ? "已打开邮件客户端" : "邮件客户端没有打开，请复制内容后手动发送", d.opened ? "" : "err");
    } catch (e) {
      const subject = `[MCLite 反馈] ${f.type}`;
      const href = `mailto:${FEEDBACK_MAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(f.body)}`;
      $("#fbStatus").textContent = `${e.message}；也可以复制内容，手动发到 ${FEEDBACK_MAIL}。`;
      try { window.location.href = href; } catch { /* 忽略 */ }
    } finally { b.disabled = false; b.textContent = old; }
  });

  $("#btnFeedbackCopy")?.addEventListener("click", async () => {
    const f = feedbackCheck();
    if (!f) return;
    const content = `收件人：${FEEDBACK_MAIL}\n类型：${f.type}\n\n${f.body}`;
    const ok = await copyText(content);
    if (ok) {
      $("#fbStatus").textContent = `已复制，直接粘贴发到 ${FEEDBACK_MAIL} 即可。`;
      toast("反馈内容已复制");
    } else {
      toast("复制失败，请手动选中", "err");
    }
  });

  $("#btnFeedbackCopyMail")?.addEventListener("click", async () => {
    const ok = await copyText(FEEDBACK_MAIL);
    toast(ok ? "邮箱地址已复制" : "复制失败", ok ? "" : "err");
  });

  $("#btnFeedbackOpenMail")?.addEventListener("click", async () => {
    const f = feedbackCheck();
    if (!f) return;
    try {
      const d = await api("/api/feedback", { body: {
        type: f.type, text: f.text, contact: f.contact, include_info: f.include_info,
        version: f.version, platform: f.platform,
      } });
      $("#fbStatus").textContent = d.opened
        ? `已打开邮件客户端，收件人 ${FEEDBACK_MAIL}。`
        : `邮件客户端没有打开；请复制内容手动发到 ${FEEDBACK_MAIL}。`;
    } catch (e) { toast(e.message, "err"); }
  });


  // ---------- 自动更新检查 ----------
  (function checkUpdate() {
    const modal = $("#updateModal");
    if (!modal) return;
    const close = () => { modal.hidden = true; };
    $("#updateClose").addEventListener("click", close);
    $("#updateLater").addEventListener("click", close);
    modal.addEventListener("click", (e) => { if (e.target === modal) close(); });

    setTimeout(async () => {
      try {
        const d = await api("/api/update");
        if (!d || !d.ok || !d.has_update) return;
        $("#updateLatest").textContent = "v" + d.latest;
        $("#updateCurrent").textContent = d.current || "?";
        $("#updateNotes").textContent = d.notes || "有新版本可用，建议更新到最新版。";
        $("#updateGo").onclick = () => {
          const url = d.url || d.page;
          if (!url) return;
          try {
            if (typeof Android !== "undefined" && Android.openUrl) Android.openUrl(url);
            else window.open(url, "_blank");
          } catch (e) { window.open(url, "_blank"); }
        };
        modal.hidden = false;
      } catch (e) { /* 离线或 GitHub 限流时静默 */ }
    }, 1800);
  })();


  // ---------- 世界时光机 ----------
  function backupSize(n) {
    n = Number(n || 0);
    if (n > 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(1) + " GB";
    if (n > 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
    if (n > 1024) return (n / 1024).toFixed(0) + " KB";
    return n + " B";
  }

  async function loadBackups() {
    const box = $("#backupList");
    if (!box) return;
    box.innerHTML = '<div class="empty"><span class="spinner"></span> 正在读取快照…</div>';
    try {
      const d = await api("/api/backup/list");
      if (!d.ok) throw new Error(d.error || "读取失败");
      const auto = $("#setAutoBackup");
      if (auto) auto.checked = !!d.auto;
      $("#backupSummary").textContent =
        `${d.count || 0} 份快照  ·  ${d.savesDir || "存档目录"}`;
      if (!d.count) {
        box.innerHTML = `<div class="empty"><strong>还没有快照</strong>下一次启动游戏会自动留档，也可以点右上角「立即备份」。</div>`;
        return;
      }
      box.innerHTML = d.snapshots.map((s) => {
        const worlds = (s.worlds || []).map((w) => `<span class="backup-world">${esc(w)}</span>`).join("")
          || '<span class="backup-world">存档</span>';
        const kind = s.kind === "auto" ? "自动" : s.kind === "manual" ? "手动" : "回滚前";
        const cls = s.kind === "auto" ? "auto" : s.kind === "manual" ? "manual" : "";
        return `<div class="backup-item">
          <div class="backup-time"><b>${esc(s.createdText || s.created || "")}<span class="backup-kind ${cls}">${kind}</span></b>
            <span>${esc(s.id || "")}</span></div>
          <div class="backup-worlds">${worlds}</div>
          <div class="backup-size">${backupSize(s.size)}</div>
          <div class="backup-actions">
            <button class="restore" data-backup-restore="${esc(s.id)}">恢复</button>
            <button class="danger" data-backup-delete="${esc(s.id)}">删除</button>
          </div>
        </div>`;
      }).join("");
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>读取失败</strong>${esc(e.message)}</div>`;
    }
  }

  function bindBackupUI() {
    const now = $("#btnBackupNow");
    if (!now) return;
    now.addEventListener("click", async () => {
      now.disabled = true;
      now.textContent = "备份中…";
      try {
        const d = await api("/api/backup/create", { body: {} });
        if (d.skipped) toast(d.reason || "没有需要备份的存档");
        else toast("已创建快照：" + ((d.snapshot && d.snapshot.worlds) || []).join("、"));
        loadBackups();
      } catch (e) { toast(e.message, "err"); }
      finally { now.disabled = false; now.textContent = "立即备份"; }
    });
    $("#btnBackupRefresh").addEventListener("click", loadBackups);
    $("#btnBackupOpen").addEventListener("click", async () => {
      try { await api("/api/backup/open"); } catch (e) { toast(e.message, "err"); }
    });
    $("#setAutoBackup").addEventListener("change", async (e) => {
      try {
        await api("/api/config", { body: { auto_backup: e.target.checked } });
        toast(e.target.checked ? "已开启启动前自动快照" : "已关闭启动前自动快照");
        loadBackups();
      } catch (err) { toast(err.message, "err"); }
    });
    $("#backupList").addEventListener("click", async (e) => {
      const r = e.target.closest("[data-backup-restore]");
      const d = e.target.closest("[data-backup-delete]");
      if (r) {
        const id = r.dataset.backupRestore;
        if (!confirm("恢复这个快照会覆盖当前存档。继续前会自动再留一份 safety 快照，确定恢复？")) return;
        try {
          const x = await api("/api/backup/restore", { body: { id } });
          toast("已恢复：" + ((x.worlds || []).join("、") || "存档"));
          loadBackups();
        } catch (err) { toast(err.message, "err"); }
      }
      if (d) {
        const id = d.dataset.backupDelete;
        if (!confirm("删除这个快照？删除后无法从启动器恢复。")) return;
        try {
          await api("/api/backup/delete", { body: { id } });
          toast("已删除快照");
          loadBackups();
        } catch (err) { toast(err.message, "err"); }
      }
    });
  }

  bindBackupUI();


  // ---------- 崩溃急救 ----------
  let doctorLast = null;
  let doctorFixes = [];

  function doctorVersion() {
    try { return (state && (state.launchVersion || state.lastVersion)) || ""; } catch { return ""; }
  }

  async function loadDoctor() {
    const box = $("#doctorResult");
    if (!box) return;
    box.innerHTML = '<div class="empty"><span class="spinner"></span> 正在读取日志…</div>';
    try {
      const d = await api("/api/doctor/scan?version=" + encodeURIComponent(doctorVersion()));
      doctorLast = d;
      doctorFixes = [];
      const issues = d.issues || [];
      const summary = `<div class="doctor-summary">
        <b>${esc(d.summary || "")}</b>
        <span>${d.logPath ? "日志：" + esc(d.logPath) : "还没有日志"}</span>
        <span>${d.logTime ? esc(d.logTime) : ""}</span>
        <span>${d.mods || 0} 个模组 · 内存 ${d.memory || "?"} MB</span>
      </div>`;
      if (!issues.length) {
        box.innerHTML = summary + `<div class="empty"><strong>这次没找到明显问题</strong>如果游戏仍然崩溃，把完整 crash-report 发到 GitHub Issue，或者先回滚到上一份存档。</div>`;
        return;
      }
      const cards = issues.map((it) => {
        const sev = it.severity === "error" ? "错误" : it.severity === "warning" ? "警告" : "建议";
        let actions = "";
        if (it.fix) {
          const idx = doctorFixes.length;
          doctorFixes.push(it.fix);
          actions += `<button class="primary" data-doctor-fix="${idx}">${esc(it.fix.label || "执行修复")}</button>`;
        }
        actions += `<button data-doctor-copy="${esc(it.title || "")}">复制问题</button>`;
        const snippet = (it.snippet && it.snippet.length)
          ? `<pre class="doctor-log">${esc(it.snippet.join("\n"))}</pre>` : "";
        return `<div class="doctor-issue ${esc(it.severity || "info")}">
          <div class="doctor-issue-head"><span class="doctor-sev">${sev}</span><b>${esc(it.title || "")}</b></div>
          <p>${esc(it.detail || "")}</p>${snippet}
          <div class="doctor-issue-actions">${actions}</div>
        </div>`;
      }).join("");
      box.innerHTML = summary + cards;
    } catch (e) {
      box.innerHTML = `<div class="empty"><strong>扫描失败</strong>${esc(e.message)}</div>`;
    }
  }

  function bindDoctorUI() {
    const scan = $("#btnDoctorScan");
    if (!scan) return;
    scan.addEventListener("click", loadDoctor);
    $("#btnDoctorExport").addEventListener("click", async () => {
      if (!doctorLast) { toast("先扫描一次日志"); return; }
      try {
        const d = await api("/api/doctor/export", { body: { report: doctorLast.report || "" } });
        await copyText(doctorLast.report || "");
        toast("急救报告已保存：" + (d.path || ""));
      } catch (e) { toast(e.message, "err"); }
    });
    $("#doctorResult").addEventListener("click", async (e) => {
      const fixBtn = e.target.closest("[data-doctor-fix]");
      const copyBtn = e.target.closest("[data-doctor-copy]");
      if (copyBtn) {
        try {
          const ok = await copyText(copyBtn.dataset.doctorCopy || "");
          toast(ok ? "问题描述已复制" : "复制失败，请手动选择文字", ok ? "" : "err");
        } catch (err) { toast("复制失败", "err"); }
        return;
      }
      if (!fixBtn) return;
      const fix = doctorFixes[Number(fixBtn.dataset.doctorFix)];
      if (!fix) return;
      if (fix.action === "restore") {
        if (!confirm("恢复上一份存档快照？当前存档会先自动留一份 safety 快照。")) return;
      }
      fixBtn.disabled = true;
      try {
        const d = await api("/api/doctor/apply", {
          body: { action: fix.action, value: fix.value, version: doctorVersion() },
        });
        toast(d.message || "已执行修复");
        loadDoctor();
      } catch (err) { toast(err.message, "err"); fixBtn.disabled = false; }
    });
  }

  bindDoctorUI();


  // ---------- 启动次数：支持正版 / 赞助 ----------
  let supportShown = false;
  function maybeShowSupport(s) {
    if (supportShown || !s || !s.supportPopup) return;
    const modal = $("#supportModal");
    if (!modal) return;
    supportShown = true;
    const count = Number(s.launchCount || s.supportNext || 10);
    $("#supportCount").textContent = String(count);
    modal.hidden = false;
    const seen = async () => {
      try { await api("/api/support/seen", { body: {} }); } catch (e) { /* 忽略 */ }
    };
    $("#supportLater").addEventListener("click", () => { modal.hidden = true; seen(); });
    $$(".support-choice", modal).forEach((a) => a.addEventListener("click", () => {
      modal.hidden = true; seen();
    }));
  }

  // ---------- 初始化 ----------
  loadStatus();
  startTaskPolling();

  // 给自检脚本留两个入口：跑完自检要刷新首页，报错要用同一套 toast
  window.mcliteRefresh = loadStatus;
  window.mcliteToast = toast;

  // 支持 ?page=multiplayer 这类直达链接（放在初始化最后，此时所有常量都已就绪）
  (function deepLink() {
    const params = new URLSearchParams(location.search);
    const want = params.get("page");
    if (want) gotoPage(want, false);
    const tab = params.get("tab");
    const q = params.get("q");
    if (tab || q) {
      setTimeout(() => {
        if (tab) {
          const b = document.querySelector(`.tab[data-tab="${CSS.escape(tab)}"]`);
          if (b) b.click();
        }
        if (q && $("#mrQuery")) {
          $("#mrQuery").value = q;
          doMrSearch(false);
        }
      }, 450);
    }
  })();
  setInterval(() => {
    // 轻量轮询：保持已安装版本/Java 状态新鲜
    api("/api/installed").then((d) => {
      const ids = d.versions.map((v) => v.id).join(",");
      const old = state.installed.map((v) => v.id).join(",");
      if (ids !== old) loadStatus();
    }).catch(() => {});
  }, 15000);
})();
