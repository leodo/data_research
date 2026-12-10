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

  // 顶栏日期：历史页面自带 #topDate，各页 JS 会写「数据至 X」。统一徽标 #wbDateBadge
  // 接管日期显示后，这个旧标签必须隐藏，否则同屏出现两个「数据 X 最新」药丸（见
  // 期指持仓页）。futures 的回看日期另由 heroDate/reviewBadge 呈现，不受影响。
  function rdHideLegacyTopDate() {
    var el = document.getElementById("topDate");
    if (el) el.style.display = "none";
  }
  // 隐藏后不再给它打 data-asof，避免无意义的 .data-fresh 标记；其余 [data-asof]
  // （情绪面板卡片等）照常由 rdScanFresh 标记。
  function rdMarkFresh(page) {
    var el = document.getElementById("topDate");
    if (el && el.style.display !== "none" && page.as_of)
      el.setAttribute("data-asof", String(page.as_of).slice(0, 10));
  }

  // 全站扫描：凡带 data-asof 的日期标签（顶栏、情绪面板卡片等），日期==最新交易日
  // 就加 .data-fresh。卡片是异步渲染的，用 MutationObserver 兜住「标签晚于状态出现」。
  // 关键：构建中（state=running）一律不标绿——数据还在写，末日「看着最新」不代表稳定；
  // 等本轮收尾（ready/partial）才显示绿色药丸，避免边抓边亮误导读者。
  var _freshSt = null, _mo = null;
  function rdBuilding(st) {
    return !!st && st.state === "running";
  }
  function rdScanFresh() {
    var building = rdBuilding(_freshSt);
    var nodes = document.querySelectorAll("[data-asof]");
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i], asOf = el.getAttribute("data-asof") || "";
      if (!building && _freshSt && rdIsFresh(asOf, _freshSt)) {
        el.classList.add("data-fresh");
        el.setAttribute("title", "已更新至最新交易日 " + asOf);
      } else {
        el.classList.remove("data-fresh");
        if (!building) el.removeAttribute("title");
      }
    }
  }

  // 全站统一顶栏徽标：所有页面（含无 #topDate 的 index/indicators/mood 等）都插一个，
  // 由 readiness 全权控制文案与配色，避免各页 JS 各写一份导致「有的有、有的没有」。
  var _badge = null, _badgeSig = null;
  // 页内「日频」卡片的最早末日：主产物日期（综合口径）不能代表每张卡片。
  // 破净率/PCR/两融等源 T+1 发布，末日天然比综合口径晚一天；只看 page.as_of
  // 会出现「徽标最新、卡片昨天」的自相矛盾。周/月频卡片（data-freq!=daily）
  // 本就按自己的节奏发布，不参与判定，否则永远压着最新标。
  function rdMinDailyCardAsOf() {
    var nodes = document.querySelectorAll("[data-asof][data-freq='daily']");
    var min = null;
    for (var i = 0; i < nodes.length; i++) {
      var a = String(nodes[i].getAttribute("data-asof") || "").slice(0, 10);
      if (!a) continue;
      if (min === null || a < min) min = a;
    }
    return min;
  }
  function rdBadge(st, page) {
    var host = document.querySelector(".topbar .right") || document.querySelector(".topbar");
    if (!host) return;                       // storage 等无顶栏页面：跳过
    if (!_badge || !document.getElementById("wbDateBadge")) {
      _badge = document.createElement("span");
      _badge.id = "wbDateBadge";
      _badge.className = "wb-badge";
      _badge.setAttribute("role", "status");
      _badge.setAttribute("aria-live", "polite");
      var anchor = host.querySelector(".theme-toggle");
      if (anchor && anchor.parentNode === host) host.insertBefore(_badge, anchor);
      else host.appendChild(_badge);
    }
    // 先把目标状态算成一个 sig；签名相同就完全不碰 DOM，避免重绘自身触发
    // MutationObserver → 再次 rdBadge 的死循环（卡片异步渲染后需重算徽标）。
    var cls, text, title, tag = null;
    if (rdBuilding(st)) {                    // 构建中：显示进度，不显示最新药丸
      var done = st.done || 0, total = st.total || 0;
      cls = "wb-badge is-building";
      text = "更新中 " + done + "/" + total;
      title = "正在更新数据（" + done + "/" + total + " 步），完成后显示数据日期";
    } else     rdHideLegacyTopDate();               // 统一徽标接管日期：隐藏页面自带的 #topDate
    if (!page || !page.as_of) {        // 无产物依赖页面（us/refresh）：不显示日期
      cls = "wb-badge"; text = ""; title = null;
    } else {
      var asOf = String(page.as_of).slice(0, 10);
      var fresh = rdIsFresh(asOf, st);
      // 综合口径最新，但页内有日频卡片还没到最新交易日 → 不标绿，中性提示部分滞后。
      // 这样徽标与卡片日期一致，不会一边说「最新」一边某张卡写着昨天。
      var cardMin = fresh ? rdMinDailyCardAsOf() : null;
      if (fresh && cardMin && cardMin < asOf) {
        var lagDays = Math.round((new Date(asOf + "T00:00:00") -
          new Date(cardMin + "T00:00:00")) / 86400000);
        cls = "wb-badge is-partial";
        text = "数据至 " + asOf + " · 部分卡片滞后";
        title = "综合指标已更新至 " + asOf + "；部分日频卡片数据源发布较慢，末日为 " +
          cardMin + "（滞后 " + lagDays + " 天），各卡片已标注真实日期";
      } else if (page.state === "stale" || !fresh) {
        cls = "wb-badge" + (page.state === "stale" ? " is-stale" : "");
        text = "数据至 " + asOf;
        if (page.state === "stale") {
          var days = page.age_days;
          text += " · 落后" + (typeof days === "number" ? days + " 天" : "（见卡片）");
          title = "数据日期落后，相关卡片可能显示旧值";
        }
      } else {
        cls = "wb-badge is-fresh";
        text = "数据至 " + asOf;
        tag = "最新";
        title = "已更新至最新交易日 " + asOf;
      }
    }
    var sig = cls + "|" + text + "|" + (title || "") + "|" + (tag || "");
    if (sig === _badgeSig) return;
    _badgeSig = sig;
    var b = _badge;
    b.style.display = (!page || !page.as_of) && !rdBuilding(st) ? "none" : "";
    b.className = cls;
    b.textContent = text;
    if (tag) { var t = document.createElement("b"); t.textContent = tag; b.appendChild(t); }
    if (title) b.setAttribute("title", title); else b.removeAttribute("title");
  }
  // 卡片异步渲染完后重算徽标：首次 rdBadge 时卡片可能还没画出来，cardMin 为空
  // 会先标绿；等情绪面板插入带 data-asof 的卡片后必须再判一次，改成「部分卡片滞后」。
  // rdBadge 有 sig 缓存，重绘自身不会再触发本观察器。
  function rdWatchFresh() {
    if (_mo || typeof MutationObserver === "undefined") return;
    var root = document.body || document.documentElement;
    if (!root) return;
    _mo = new MutationObserver(function () {
      rdScanFresh();
      if (_freshSt) rdBadge(_freshSt, _freshSt.pages ? _freshSt.pages[PAGE] : null);
    });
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
    _freshSt = st;
    rdBadge(st, page);                // 全站统一顶栏徽标（构建中=进度，完成=日期/最新）
    if (!page) {                      // us / refresh 等无产物依赖的页面
      if (!GATED && st.state === "running") rdPill(st);
      return;
    }
    if (page.ready) {
      rdRemove("rdMask");
      rdMarkFresh(page);              // 顶栏打 data-asof 标记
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

  function rdLater(delay) {
    clearTimeout(timer);
    timer = setTimeout(rdCheck, delay || POLL_MS);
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
        // 构建中每 10s 跟进度；收尾后降到 60s 低频确认——既让「更新中→最新」这次
        // 切换能被渲染，也能感知下一轮定时增量重新进入 running。
        rdLater(st.state === "ready" ? 60000 : POLL_MS);
      })
      .catch(function () { /* 离线/静态托管：静默 */ });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", rdCheck);
  } else {
    rdCheck();
  }
})();
