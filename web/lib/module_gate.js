/* 模块化首次引导：按页面/功能决定是否建立，数据量大才需 consent。
 *
 * 约定
 * ----
 * 1. 读 data/module_catalog.json（由 build_module_catalog 生成），按当前页面文件名匹配模块。
 * 2. 模块产物已在 → 什么都不做，页面正常渲染。
 * 3. 产物缺失 + 边际数据量 > 阈值 → 展示 consent 卡片，列清数据大小/请求数/耗时/共享说明。
 * 4. 产物缺失 + 数据量小 → 静默触发建立（不打扰用户）。
 * 5. 用户点「建立」→ POST /api/module/build {id} → 轮询 /api/module/status → 完成后 reload。
 * 6. 用户点「暂不建立」→ 只留一个小引导条，localStorage 记住，不再弹卡片。
 * 7. 离线/静态托管（无 API/无清单）→ 静默降级，不阻断页面。
 *
 * 这是通用库：新增模块只需在 build_module_catalog.MODULES 加一行 + 页面引入本脚本。
 */
(function () {
  "use strict";

  // 告诉 readiness.js：本页的引导由 module_gate 全权负责，勿叠加全站遮罩。
  window.MODULE_GATE_PAGE = true;

  var PAGE = (location.pathname.split("/").pop() || "").replace(/\.html?$/i, "");
  var POLL_MS = 2500;
  var timer = null;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function closetKey(id) { return "mg_declined_" + id; }
  function declined(id) {
    try { return localStorage.getItem(closetKey(id)) === "1"; } catch (e) { return false; }
  }
  function setDeclined(id, v) {
    try { v ? localStorage.setItem(closetKey(id), "1") : localStorage.removeItem(closetKey(id)); }
    catch (e) { /* 无痕模式忽略 */ }
  }
  function el(id) { return document.getElementById(id); }
  function fmtMb(v) {
    v = Number(v) || 0;
    return v >= 1024 ? (v / 1024).toFixed(2) + " GB" : (v >= 1 ? v.toFixed(0) : v.toFixed(2)) + " MB";
  }

  function cardHtml(m) {
    var assets = (m.assets || []).map(function (a) {
      var tag = a.present
        ? '<span style="color:var(--pos)">已在本地</span>'
        : '<span style="color:var(--cau)">需下载 ' + fmtMb(a.missing_mb) + "</span>";
      return "<li><b>" + esc(a.label) + "</b> · " + tag +
        '<div style="color:var(--text-3);font-size:11px">' + esc(a.note || "") + "</div></li>";
    }).join("");
    return '<div id="mgMask" style="position:fixed;inset:0;z-index:9996;background:var(--bg);' +
      'display:flex;align-items:center;justify-content:center;padding:20px">' +
      '<div role="dialog" aria-modal="true" aria-labelledby="mgTitle" style="max-width:560px;width:100%;' +
      'background:var(--bg-card);border:1px solid var(--line);border-radius:var(--radius);' +
      'box-shadow:var(--shadow);padding:26px 26px 22px">' +
      '<div style="font-size:11px;color:var(--text-3);margin-bottom:6px">首次使用 · 按模块建立</div>' +
      '<div id="mgTitle" style="font-size:19px;font-weight:800;color:var(--ink);margin-bottom:10px">' +
      esc(m.title) + "</div>" +
      '<div style="font-size:12.5px;color:var(--text-2);line-height:1.8;margin-bottom:14px">' +
      esc(m.desc || "") + "</div>" +
      '<div style="background:var(--brand-soft);border:1px solid var(--line);border-left:3px solid var(--brand);' +
      'border-radius:8px;padding:12px 14px;margin-bottom:14px;font-size:12px;line-height:1.8;color:var(--text-2)">' +
      "<b>数据量评估（边际）</b>：需下载 <b style='color:var(--brand-deep)'>" + fmtMb(m.marginal_mb) +
      "</b>，约 " + (m.est_requests || 0) + " 次请求，预计 " + (m.est_minutes || 1) + " 分钟。" +
      '<div style="color:var(--text-3);font-size:11px;margin-top:4px">共享数据只下载一次，其他模块复用，不会重复拉取。</div>' +
      "</div>" +
      '<ul style="margin:0 0 16px;padding-left:20px">' + assets + "</ul>" +
      '<div id="mgProgress" style="display:none;margin-bottom:14px">' +
      '<div style="font-size:12px;color:var(--text-2);margin-bottom:6px" id="mgMsg">正在建立…</div>' +
      '<div style="height:8px;border-radius:4px;background:rgba(128,128,128,.16);overflow:hidden">' +
      '<div id="mgBar" style="height:8px;width:0%;background:var(--brand);transition:width .4s"></div></div></div>' +
      '<div style="display:flex;gap:10px;flex-wrap:wrap">' +
      '<button id="mgBuild" style="border:1px solid var(--brand);background:var(--brand);color:#fff;' +
      'border-radius:8px;padding:9px 18px;font-size:13px;cursor:pointer">建立这个模块</button>' +
      '<button id="mgLater" style="border:1px solid var(--line);background:var(--bg-soft);' +
      'color:var(--text-2);border-radius:8px;padding:9px 18px;font-size:13px;cursor:pointer">暂不建立</button>' +
      "</div></div></div>";
  }

  function showTeaser(m) {
    if (el("mgTeaser")) return;
    var b = document.createElement("div");
    b.id = "mgTeaser";
    b.style.cssText = "position:fixed;right:16px;bottom:14px;z-index:9995;font-size:12px;" +
      "background:var(--bg-card);border:1px solid var(--line);border-radius:999px;" +
      "padding:7px 14px;box-shadow:var(--shadow);color:var(--text-2)";
    b.innerHTML = "模块「" + esc(m.title) + "」尚未建立 · " +
      '<a href="#" id="mgTeaserBuild" style="color:var(--brand);text-decoration:none">现在建立</a>';
    document.body.appendChild(b);
    el("mgTeaserBuild").addEventListener("click", function (e) {
      e.preventDefault();
      setDeclined(m.id, false);
      if (b.parentNode) b.parentNode.removeChild(b);
      showConsent(m);
    });
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store"
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); });
  }

  function poll(m) {
    clearTimeout(timer);
    timer = setTimeout(function () {
      fetch("/api/module/status?id=" + encodeURIComponent(m.id) + "&t=" + Date.now(),
            { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (st) {
          if (!st) return;
          var bar = el("mgBar"), msg = el("mgMsg");
          if (bar) bar.style.width = (st.progress || 0) + "%";
          if (msg) msg.textContent = st.message || "正在建立…";
          if (st.state === "done") { location.reload(); return; }
          if (st.state === "error") {
            if (msg) msg.textContent = "建立失败：" + (st.error || "未知原因") + "。可稍后重试。";
            return;
          }
          poll(m);
        })
        .catch(function () { poll(m); });
    }, POLL_MS);
  }

  function startBuild(m) {
    var btn = el("mgBuild"), prog = el("mgProgress");
    if (btn) btn.disabled = true;
    if (prog) prog.style.display = "block";
    post("/api/module/build", { id: m.id })
      .then(function (res) {
        if (!res.ok || res.j.error) {
          var msg = el("mgMsg");
          if (msg) msg.textContent = "启动失败：" + (res.j.error || "服务不可用");
          return;
        }
        poll(m);
      })
      .catch(function () {
        var msg = el("mgMsg");
        if (msg) msg.textContent = "无法连接本地服务，请确认站点服务正在运行。";
      });
  }

  function showConsent(m) {
    if (el("mgMask")) return;
    var wrap = document.createElement("div");
    wrap.innerHTML = cardHtml(m);
    document.body.appendChild(wrap.firstChild);
    el("mgBuild").addEventListener("click", function () { startBuild(m); });
    el("mgLater").addEventListener("click", function () {
      setDeclined(m.id, true);
      var mask = el("mgMask");
      if (mask && mask.parentNode) mask.parentNode.removeChild(mask);
      showTeaser(m);
    });
  }

  function run(m) {
    if (m.artifact_ready) return;             // 已建：不打扰
    if (declined(m.id)) { showTeaser(m); return; }
    if (m.consent_required) { showConsent(m); return; }
    // 小数据：静默建立
    post("/api/module/build", { id: m.id }).catch(function () { /* 离线降级 */ });
  }

  function pickModule(cat) {
    if (!cat || !cat.modules) return null;
    return cat.modules.find(function (x) { return x.page === PAGE + ".html"; }) || null;
  }

  function init() {
    // data/ 不入库：新 clone 首次打开时 data/module_catalog.json 不存在。
    // 先读运行时清单（反映真实边际量），读不到再回退到随代码入库的冷启动清单。
    fetch("../data/module_catalog.json?t=" + Date.now(), { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (cat) {
        var m = pickModule(cat);
        if (m) return m;
        return fetch("web/module_catalog.default.json?t=" + Date.now(),
                     { cache: "no-store" })
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(pickModule);
      })
      .then(function (m) {
        if (m) run(m);
      })
      .catch(function () { /* 老部署/静态托管：保持原样 */ });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.ModuleGate = { init: init };
})();
