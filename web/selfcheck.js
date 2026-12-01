/* ===== MCLite PC：启动自检 =====
 *
 * 启动器一打开就查：Java 有没有、版本文件全不全、贴图音效缺多少。
 * 缺什么就自动下载什么，进度走后台任务（关掉弹窗也会继续跑）。
 *
 * 和手机版 SelfCheck 是同一套逻辑，只是没有「存储授权 / 运行环境」两步。
 */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function toast(msg, kind = "") {
    if (typeof window.mcliteToast === "function") {
      window.mcliteToast(msg, kind);
      return;
    }
    const wrap = $("#toastWrap");
    if (!wrap) return;
    const el = document.createElement("div");
    el.className = "toast " + kind;
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => el.remove(), kind === "err" ? 5200 : 3200);
  }

  async function japi(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.body ? "POST" : "GET",
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    let data;
    try {
      data = await res.json();
    } catch {
      throw new Error("服务返回异常 (" + res.status + ")");
    }
    if (!res.ok || data.ok === false) throw new Error(data.error || "请求失败");
    return data;
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  // ---------------- 弹窗 ----------------

  let mask = null;
  let state = null;      // /api/selfcheck 的快照
  let result = null;     // 任务跑完的 result
  let taskId = null;
  let done = false;

  function ensure() {
    if (mask) return;
    mask = document.createElement("div");
    mask.id = "scMask";
    mask.className = "sc-mask";
    mask.hidden = true;
    mask.innerHTML = `
      <div class="sc-box">
        <div class="sc-head">
          <div>
            <strong>启动自检</strong>
            <span id="scSub">检查缺失组件并自动下载</span>
          </div>
          <button class="sc-x" id="scClose" title="关闭（下载会在后台继续）">×</button>
        </div>
        <div class="sc-steps" id="scSteps"></div>
        <div class="sc-track"><i id="scFill"></i></div>
        <div class="sc-log" id="scLog">准备自检…</div>
        <div id="scNote"></div>
        <div class="sc-actions">
          <button class="ghost-btn" id="scAccount">去账号</button>
          <button class="ghost-btn" id="scRerun">重新自检</button>
          <button class="ghost-btn" id="scSettings">下载设置</button>
          <button class="primary-btn" id="scLater">后台继续</button>
        </div>
      </div>`;
    document.body.appendChild(mask);

    mask.addEventListener("click", (e) => { if (e.target === mask) open(false); });
    $("#scClose").addEventListener("click", () => open(false));
    $("#scLater").addEventListener("click", () => {
      if (done) {
        open(false);
        refreshPage();
      } else {
        open(false);
      }
    });
    $("#scAccount").addEventListener("click", () => {
      open(false);
      const b = document.querySelector('.nav-item[data-page="accounts"]');
      if (b) b.click();
    });
    $("#scSettings").addEventListener("click", () => {
      open(false);
      const b = document.querySelector('.nav-item[data-page="settings"]');
      if (b) b.click();
    });
    $("#scRerun").addEventListener("click", () => {
      sessionStorage.removeItem("mclite.sc.done");
      run();
    });
  }

  function open(v) {
    if (mask) mask.hidden = !v;
  }

  function step(icon, title, detail, cls) {
    return `<div class="sc-step ${cls || ""}">
      <span class="sc-ico">${icon}</span>
      <span class="sc-txt">${esc(title)}<small>${esc(detail || "")}</small></span>
    </div>`;
  }

  function render(d, res) {
    const st = d || {};
    const game = st.game || {};
    const jv = st.java || {};
    const javaNeeded = (res && res.javaMajor) || jv.needed || 21;
    const javaReady = res ? !!res.javaReady : !!jv.ready;
    const gameReady = res ? !!res.gameReady : !!game.ready;
    const target = (res && res.targetVersion) || st.targetVersion || game.targetVersion || "";
    const accounts = res && typeof res.accountCount === "number" ? res.accountCount
      : (typeof st.accountCount === "number" ? st.accountCount : 0);
    const assetsMissing = game.assetsMissing || 0;
    const filled = res && res.assetsFilled ? res.assetsFilled : 0;

    const gameDetail = !target
      ? "还没有安装任何版本，到「下载」页装一个"
      : (gameReady ? target + " 文件完整"
        : (game.missing && game.missing.length
          ? target + "：" + game.missing.join("、")
          : target + " 需要补齐"));

    const rows = [
      step(javaReady ? "✓" : "!", "Java " + javaNeeded,
        javaReady ? "运行时已就绪" : "缺少 Java " + javaNeeded + "，自检会自动下载",
        javaReady ? "ok" : "warn"),
      step(gameReady ? "✓" : "!", "游戏文件 · client jar / 依赖库 / 资源索引",
        gameDetail, gameReady ? "ok" : "warn"),
      step(assetsMissing === 0 ? "✓" : (filled ? "✓" : "!"), "贴图音效",
        assetsMissing === 0 ? "资源文件完整"
          : (filled ? ("补了 " + filled + " 个，还剩 " + assetsMissing + " 个")
            : ("缺 " + assetsMissing + " 个（不挡启动，可后台补）")),
        (assetsMissing === 0 || filled) ? "ok" : "warn"),
      step(accounts > 0 ? "✓" : "!", "账号",
        accounts > 0 ? "已保存 " + accounts + " 个账号" : "还没有账号，启动前请添加一个离线账号",
        accounts > 0 ? "ok" : "warn"),
    ];
    const box = $("#scSteps");
    if (box) box.innerHTML = rows.join("");
  }

  function setLog(text) {
    const el = $("#scLog");
    if (el) el.textContent = text;
  }

  function appendLog(line) {
    const el = $("#scLog");
    if (!el) return;
    el.textContent = (el.textContent ? el.textContent + "\n" : "") + line;
    el.scrollTop = el.scrollHeight;
  }

  function notes(st, res, ok, error) {
    const out = [];
    const game = st.game || {};
    if (!(res ? res.javaReady : (st.java || {}).ready)) {
      out.push("Java 没装上时游戏起不来：可在「设置 → Java 运行时」里手动重试，或换个版本。");
    }
    if (!res && game.installed === 0) {
      out.push("你还没装任何 Java 版：自检只做检查，不会替你下几百 MB 的游戏本体，去「下载」页挑一个版本吧。");
    }
    if ((res ? res.accountCount : st.accountCount) === 0) {
      out.push("还没有账号：点「去账号」加一个离线账号（名字随便），启动需要它。");
    }
    if (ok) out.push("自检结束。之后每次打开启动器都会自动检查一遍，坏了就补。");
    if (!ok && error) out.push("自检中断：" + error + "（可点「重新自检」再来一次）");
    return out;
  }

  function finish(ok, error) {
    done = ok;
    const st = state || {};
    const fill = $("#scFill");
    if (fill) fill.style.width = ok ? "100%" : "0%";
    const sub = $("#scSub");
    if (sub) {
      sub.textContent = ok
        ? "自检完成 · " + ((result && result.summary) || "")
        : "自检未完成：" + (error || "未知原因");
    }
    render(st, ok ? result || {} : null);
    const allGood = ok && result && result.javaReady && result.gameReady
      && result.accountCount > 0;
    const box = $("#scNote");
    if (box) {
      const lines = notes(st, ok ? result : null, ok, error);
      box.innerHTML = lines.length
        ? `<div class="sc-note ${allGood ? "good" : ""}">${lines.map(esc).join("<br>")}</div>`
        : "";
    }
    const later = $("#scLater");
    if (later) later.textContent = ok ? "关闭" : "后台继续";
    toast(ok ? ("自检完成：" + ((result && result.summary) || "")) : ("自检失败：" + (error || "")),
      ok ? "" : "err");
    refreshPage();
  }

  function refreshPage() {
    if (typeof window.mcliteRefresh === "function") {
      try { window.mcliteRefresh(); } catch { /* 页面可能还在初始化 */ }
    }
  }

  async function watch(id) {
    for (let i = 0; i < 7200; i++) {
      let d;
      try {
        d = await japi("/api/tasks");
      } catch {
        await sleep(900);
        continue;
      }
      const t = (d.tasks || []).find((x) => x.id === id);
      if (!t) { await sleep(800); continue; }
      const pct = Math.max(0, Math.min(100, t.percent || 0));
      const fill = $("#scFill");
      if (fill) fill.style.width = pct + "%";
      const sub = $("#scSub");
      if (sub) {
        sub.textContent = (t.stage || "自检中")
          + (t.current ? " · " + String(t.current).slice(0, 48) : "")
          + " · " + Math.round(pct) + "%";
      }
      const logs = (t.logs || []).slice(-14);
      if (logs.length) setLog(logs.join("\n"));
      if (t.status === "success") {
        result = t.result || {};
        finish(true, "");
        return;
      }
      if (t.status === "error" || t.status === "canceled") {
        result = t.result || {};
        finish(false, t.error || (t.status === "canceled" ? "已取消" : "未知错误"));
        return;
      }
      await sleep(800);
    }
    finish(false, "等待超时");
  }

  async function run() {
    ensure();
    open(true);
    result = null;
    done = false;
    const sub = $("#scSub");
    if (sub) sub.textContent = "正在提交自检任务…";
    const fill = $("#scFill");
    if (fill) fill.style.width = "0%";
    const note = $("#scNote");
    if (note) note.innerHTML = "";
    setLog("检查 Java 运行时、版本文件、贴图音效…");
    const later = $("#scLater");
    if (later) later.textContent = "后台继续";
    try {
      const r = await japi("/api/selfcheck/run", { body: {} });
      taskId = r.task_id;
      sessionStorage.setItem("mclite.sc.done", "1");
      await watch(taskId);
    } catch (e) {
      finish(false, e.message);
    }
  }

  // ---------------- 对外 ----------------

  async function check(force) {
    ensure();
    let d;
    try {
      d = await japi("/api/selfcheck");
      state = d;
    } catch (e) {
      if (force) toast("自检失败：" + e.message, "err");
      return;
    }
    render(d, null);
    markBadge(d.needRun);

    if (force) {
      open(true);
      result = null;
      done = false;
      const fill = $("#scFill");
      if (fill) fill.style.width = d.needRun ? "0%" : "100%";
      const later = $("#scLater");
      if (later) later.textContent = d.needRun ? "后台继续" : "关闭";
      const sub = $("#scSub");
      if (sub) {
        sub.textContent = d.needRun ? "发现缺失项，准备自动补齐…" : "全部就绪";
      }
      setLog(d.needRun ? "发现缺失项，开始自动补齐…" : "全部就绪，没有需要下载的东西。");
      const note = $("#scNote");
      if (note) {
        const lines = notes(d, null, true, "");
        note.innerHTML = lines.length ? `<div class="sc-note">${lines.map(esc).join("<br>")}</div>` : "";
      }
    }

    if (d.needRun && (force || (d.autoSelfCheck !== false
      && sessionStorage.getItem("mclite.sc.done") !== "1"))) {
      await run();
    } else if (force) {
      toast(d.needRun ? "有缺失项，点「重新自检」开始修复" : "自检通过：没有需要下载的组件");
    }
  }

  function markBadge(bad) {
    const btn = $("#btnSelfCheck");
    if (!btn) return;
    const has = btn.querySelector(".gc-dot");
    if (bad && !has) {
      const dot = document.createElement("i");
      dot.className = "gc-dot";
      dot.title = "有缺失项，点这里修复";
      btn.appendChild(dot);
    } else if (!bad && has) {
      has.remove();
    }
  }

  window.MCLiteSelfCheck = { check, run: () => run() };

  // ---------------- 启动 ----------------

  const btn = $("#btnSelfCheck");
  if (btn) btn.addEventListener("click", () => check(true));

  // 打开就查一次：缺什么补什么。同一次会话只自动跑一遍，
  // 弹窗里的「重新自检」可以手动再来。
  setTimeout(() => check(false), 1500);
})();
