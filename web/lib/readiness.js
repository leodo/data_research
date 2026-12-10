/* 数据准备状态：首次抓取期间按页面粒度开关，抓完自动刷新。
 *
 * 约定
 * ----
 * 1. 由 workbench/readiness.py 生成 data/bootstrap_status.json（步骤进度 + 各页产物是否就绪）。
 * 2. 本脚本按「当前文件名」判断这一页的数据状态（page.state 三态）：
 *      missing  → 整页遮罩「正在准备数据」，产物落盘后自动 reload 一次；
 *      stale    → 不遮罩，右下角提示「数据落后 N 天（截至 X）」，内容照常可看；
 *      ready    → 现有行为：抓取进行中显示右下角进度小提示，不挡内容。
 *    旧状态文件没有 page.state 时按 page.ready 布尔处理，行为与旧版一致。
 * 3. 读取不到状态文件（老部署 / 纯静态）时**什么都不做**，保持原有行为。
 * 4. 遮罩上留「仍要查看」出口，避免某一步长期失败把人锁死在等待页。
 */
(function () {
  "use strict";
  // 模块化按需建立的页面由 module_gate.js 全权处理引导（consent + 拉取），
  // 全站 bootstrap 遮罩不能再叠加；但「数据至 = 最新」只是顶栏标记，与遮罩无关，仍执行。
  var GATED = !!window.MODULE_GATE_PAGE;
  var PAGE = (location.pathname.split("/").pop() || "").replace(/\.html?$/i, "");
  var POLL_MS = 10000;
  var timer = null;
  var done = false;

  function rdEsc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function rdSkipKey() { return "rd_skip_" + PAGE; }
  function rdSkipped() {
    try { return sessionStorage.getItem(rdSkipKey()) === "1"; } catch (e) { return false; }
  }
  function rdSetSkip() {
    try { sessionStorage.setItem(rdSkipKey(), "1"); } catch (e) { /* 无痕模式忽略 */ }
  }

  function rdRemove(id) {
    var el = document.getElementById(id);
    if (el && el.parentNode) el.parentNode.removeChild(el);
  }

  function rdPill(st) {
    if (document.getElementById("rdPill")) return;
    var el = document.createElement("div");
    el.id = "rdPill";
    el.style.cssText = "position:fixed;right:16px;bottom:14px;z-index:9997;font-size:12px;" +
      "padding:6px 10px;border-radius:999px;background:var(--bg-card);border:1px solid var(--line);" +
      "color:var(--text-3);box-shadow:var(--shadow);pointer-events:none";
    el.textContent = "数据更新中 " + (st.done || 0) + "/" + (st.total || 0);
    document.body.appendChild(el);
  }

  var PAGE_NAMES = { index: "首页", mood: "情绪面板", review: "每日复盘", daily: "每日报告",
    futures: "期指", cb: "可转债", option: "期权", vix: "VIX", indicators: "指标总览",
    sector: "板块韭菜浓度", storage: "数据体检" };

  function rdStaleText(page) {
    var asOf = String(page.as_of || "").slice(0, 10);
    var days = page.age_days;
    if (typeof days === "number" && days >= 0) {
      return "数据落后 " + days + " 天（截至 " + asOf + "）";
    }
    return "数据可能已过期（截至 " + (asOf || "未知日期") + "）";
  }

  // 某个数据日期是否 == 最新交易日：顶栏与卡片共用同一口径。
  // 精确基准来自 bootstrap_status.latest_trade_day；旧状态文件回退「今天 / 周末紧邻周五」，
  // 节假日等推断不了的场景宁可不标，也绝不把落后数据标成最新。
  function rdIsFresh(asOf, st) {
    asOf = String(asOf || "").slice(0, 10);
    var latest = String((st && st.latest_trade_day) || "").slice(0, 10);
    if (latest && asOf) return latest === asOf;
    if (!asOf) return false;
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var a = new Date(+asOf.slice(0, 4), +asOf.slice(5, 7) - 1, +asOf.slice(8, 10));
    var diff = Math.round((today - a) / 86400000);
    var wd = today.getDay();
    return diff === 0 || (wd === 6 && diff === 1) || (wd === 0 && diff === 2);
  }

  // 顶栏日期：打一个 data-asof 标记，外观统一交给 rdScanFresh（不改写 textContent，
  // 各页 JS 异步写入日期不会把它冲掉）。
  function rdMarkFresh(page) {
    var el = document.getElementById("topDate");
    if (el && page.as_of) el.setAttribute("data-asof", String(page.as_of).slice(0, 10));
  }

  // 全站扫描：凡带 data-asof 的日期标签（顶栏、情绪面板卡片等），日期==最新交易日
  // 就加 .data-fresh。卡片是异步渲染的，用 MutationObserver 兜住「标签晚于状态出现」。
  var _freshSt = null, _mo = null;
  function rdScanFresh() {
    var nodes = document.querySelectorAll("[data-asof]");
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i], asOf = el.getAttribute("data-asof") || "";
      if (_freshSt && rdIsFresh(asOf, _freshSt)) {
        el.classList.add("data-fresh");
        el.setAttribute("title", "已更新至最新交易日 " + asOf);
      } else {
        el.classList.remove("data-fresh");
        el.removeAttribute("title");
      }
    }
  }
  function rdWatchFresh() {
    if (_mo || typeof MutationObserver === "undefined") return;
    var root = document.body || document.documentElement;
    if (!root) return;
    _mo = new MutationObserver(function () { rdScanFresh(); });
    _mo.observe(root, { childList: true, subtree: true });
  }

  // stale 提示：页首/右下角常驻但不遮罩，不拦截点击（pointer-events:none）。
  function rdStale(page) {
    var el = document.getElementById("rdStale");
    if (!el) {
      el = document.createElement("div");
      el.id = "rdStale";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      el.style.cssText = "position:fixed;right:16px;bottom:14px;z-index:9997;font-size:12px;" +
        "padding:6px 10px;border-radius:999px;background:var(--bg-card);border:1px solid var(--line);" +
        "color:var(--text-3);box-shadow:var(--shadow);pointer-events:none";
      document.body.appendChild(el);
    }
    var text = rdStaleText(page);
    if (el.textContent !== text) el.textContent = text;
  }

  function rdReadyLinks(pages) {
    var out = [];
    Object.keys(pages || {}).forEach(function (k) {
      if (pages[k] && pages[k].ready) {
        out.push('<a href="' + rdEsc(k) + '.html" style="color:var(--neu);text-decoration:none">' +
          rdEsc(PAGE_NAMES[k] || k) + "</a>");
      }
    });
    return out.join("、");
  }

  function rdMaskHtml() {
    return '<div id="rdCard" role="status" aria-live="polite" style="max-width:520px;width:100%;' +
      'background:var(--bg-card);border:1px solid var(--line);border-radius:var(--radius);' +
      'box-shadow:var(--shadow);padding:26px 24px">' +
      '<div id="rdTitle" style="font-size:15px;font-weight:700;color:var(--ink);margin-bottom:8px"></div>' +
      '<div id="rdSub" style="font-size:13px;color:var(--text-2);line-height:1.75;margin-bottom:16px"></div>' +
      '<div style="height:8px;border-radius:4px;background:rgba(128,128,128,.16);overflow:hidden">' +
      '<div id="rdBar" style="height:8px;width:0%;background:var(--brand);transition:width .4s"></div></div>' +
      '<div id="rdDone" style="font-size:12px;color:var(--text-3);margin-top:8px"></div>' +
      '<div id="rdReady" style="font-size:12px;color:var(--text-3);margin-top:8px"></div>' +
      '<div style="margin-top:16px"><a href="#" id="rdSkip" style="font-size:12px;color:var(--text-3)">' +
      "仍要查看（数据可能为空）</a></div></div>";
  }

  function rdFill(st) {
    var total = st.total || 0, doneN = st.done || 0;
    var pct = total ? Math.round(doneN / total * 100) : 0;
    var last = st.last ? st.last.label + "（" + String(st.last.at || "").slice(11, 16) + "）" : "—";
    var failed = st.failed || 0;
    var finishing = st.state === "ready" || st.state === "partial";
    var set = function (id, html) {
      var el = document.getElementById(id);
      if (el) el.innerHTML = html;
    };
    set("rdTitle", finishing ? "数据还没准备好" : "首次启动 · 正在准备数据");
    set("rdSub", finishing
      ? (failed ? "有 " + failed + " 个步骤失败，这一页的产物没有生成；可到「刷新」页看详情，重启站点会重试。"
                : "这一步还没有产出，稍后再来。")
      : "这一页需要的数据还没生成。首次抓取通常 2–3 小时（逐股缓存约 33 分钟一趟），产出后本页会自动刷新。");
    var bar = document.getElementById("rdBar");
    if (bar) bar.style.width = pct + "%";
    set("rdDone", "已完成 " + doneN + " / " + total + " 步 · 最近：" + rdEsc(last));
    set("rdReady", rdReadyLinks(st.pages) ? "已可查看：" + rdReadyLinks(st.pages) : "");
  }

  function rdMask(st) {
    if (rdSkipped()) return;
    if (!document.getElementById("rdMask")) {
      var el = document.createElement("div");
      el.id = "rdMask";
      el.style.cssText = "position:fixed;inset:0;z-index:9998;background:var(--bg);display:flex;" +
        "align-items:center;justify-content:center;padding:24px";
      el.innerHTML = rdMaskHtml();
      document.body.appendChild(el);
      var skip = document.getElementById("rdSkip");
      if (skip) {
        skip.addEventListener("click", function (e) {
          e.preventDefault();
          rdSetSkip();
          rdRemove("rdMask");
          done = true;
        });
      }
    }
    rdFill(st);      // 只更新数字，不重建 DOM：避免 10 秒一次的闪烁与焦点丢失
  }

  function rdApply(st) {
    if (!st || !st.pages) return;
    var page = st.pages[PAGE];
    if (!page) {                      // us / refresh 等无产物依赖的页面
      if (!GATED && st.state === "running") rdPill(st);
      return;
    }
    if (page.ready) {
      rdRemove("rdMask");
      rdMarkFresh(page);              // 顶栏打 data-asof 标记
      _freshSt = st;
      rdScanFresh();                  // 顶栏 + 已渲染的卡片
      rdWatchFresh();                 // 卡片异步渲染后再扫
      if (GATED) return;              // 门控页的进度/提示由 module_gate.js 全权负责
      // stale：产物在但数据日期落后 → 只提示不遮罩；旧状态文件无 state 时行为不变。
      if (page.state === "stale") {
        rdRemove("rdPill");
        rdStale(page);
      } else {
        rdRemove("rdStale");
        if (st.state === "running") rdPill(st); else rdRemove("rdPill");
      }
      return;
    }
    // missing（及旧状态文件的 ready=false）：保持整页遮罩。
    if (GATED) return;                // 门控页不叠加全站遮罩，避免两个弹层打架
    rdRemove("rdStale");
    rdMask(st);
  }

  function rdLater() {
    clearTimeout(timer);
    timer = setTimeout(rdCheck, POLL_MS);
  }

  function rdCheck() {
    if (done) return;
    fetch("../data/bootstrap_status.json?t=" + Date.now(), { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (st) {
        if (!st) return;              // 没有状态文件 = 老部署，保持原样
        if (st.pages && st.pages[PAGE] && st.pages[PAGE].ready) {
          if (document.getElementById("rdMask")) { location.reload(); return; }
        }
        rdApply(st);
        if (st.state !== "ready") rdLater();
      })
      .catch(function () { /* 离线/静态托管：静默 */ });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", rdCheck);
  } else {
    rdCheck();
  }
})();
