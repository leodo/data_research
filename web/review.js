/* 每日复盘 · 页面装配器（W6 Phase B2：渲染函数已拆到 web/lib/review/）
 * 数据源：data/review_data.js（window.REVIEW_DATA）+ data/review/YYYY-MM-DD.json（?d= 回看）
 * 结构：渲染原语在 lib/review/ui.js、图表在 lib/review/charts.js、章节渲染器在
 *       lib/review/sections.js；本文件只保留 RV_ORDER/RV_META/RV_RENDER 装配、
 *       页首/日期回看/加载与事件。章节注册表与后端 workbench/review/sections/__init__.py
 *       的 SECTIONS 一一对应：新增章节 = 后端加插件 + sections.js 加渲染函数 + 这里注册一行。
 * 硬规则：页面绝不现抓行情、绝不重算历史；?d= 只读取当日归档快照。
 */
(function () {
  "use strict";

  var app = document.getElementById("app");
  var LATEST = window.REVIEW_DATA;
  if (!LATEST) {
    app.innerHTML = '<div class="loading">未找到 data/review_data.js，请先运行 python -m workbench.review.build</div>';
    return;
  }

  // 渲染库由 review.html 在页面脚本之前按依赖顺序加载（format/chart/ui → review/*）。
  var RVLIB = window.WB && window.WB.review;
  if (!RVLIB || !RVLIB.ui || !RVLIB.charts || !RVLIB.sections) {
    app.innerHTML = '<div class="loading">复盘渲染库未加载（web/lib/review/*.js），请检查 review.html 脚本顺序</div>';
    return;
  }
  var UI = RVLIB.ui, CH = RVLIB.charts, S = RVLIB.sections;

  var D = LATEST;
  var curDate = (LATEST.meta || {}).as_of || "";
  var HIST = (LATEST.history_index || []).slice().sort(function (a, b) {
    return String(b.date).localeCompare(String(a.date));
  });
  var loadSeq = 0;
  var theme = (function () {
    try { return localStorage.getItem("fg_theme") || localStorage.getItem("review_theme") || "light"; }
    catch (e) { return "light"; }
  })();
  var charts = (typeof newChartRegistry === "function") ? newChartRegistry() : null;
  CH.setRegistry(charts);

  // ------------------------------------------------------------ 兼容别名
  // 拆分前这些函数都在本文件作用域内；保留同名别名，旧调用点与外部脚本零改动。
  var rvN = UI.rvN, rvS = UI.rvS, rvP = UI.rvP;
  var rvPill = UI.rvPill, rvStancePill = UI.rvStancePill, rvOddsPill = UI.rvOddsPill,
    rvLevelPill = UI.rvLevelPill, rvStatusPill = UI.rvStatusPill;
  var rvKpi = UI.rvKpi, rvMini = UI.rvMini, rvWarn = UI.rvWarn, rvNote = UI.rvNote,
    rvBar = UI.rvBar, rvTable = UI.rvTable, rvBullets = UI.rvBullets, rvFoot = UI.rvFoot;
  var rvAxisStyle = CH.rvAxisStyle, rvBaseOption = CH.rvBaseOption,
  rvInitChart = CH.rvInitChart, rvCharts = CH.rvCharts,
    rvScale = CH.rvScale, rvHorizonBars = CH.rvHorizonBars;
  // 2026-12-18 lazy_echarts 扩展回归修复：review.html 无 eager echarts 标签，
  // rvCharts 执行时 window.echarts 未就绪会整体静默跳过（五张图全空占位）。
  // 定义必须落在 var 声明列表之外（上一版插在逗号续行中间直接语法错杀整文件）。
  function rvChartsLazy(D) {
    if (window.echarts) { rvCharts(D); return; }
    if (window.WB && window.WB.lazyECharts) {
      window.WB.lazyECharts.ensure().then(function () { rvCharts(D); });
    }
  }
  var rvAnomalies = S.rvAnomalies, rvScorecard = S.rvScorecard, rvEvidence = S.rvEvidence,
    rvVerifiability = S.rvVerifiability, rvAudit = S.rvAudit, rvStructure = S.rvStructure,
    rvHygiene = S.rvHygiene, rvBreadth = S.rvBreadth, rvVolatility = S.rvVolatility,
    rvCapital = S.rvCapital, rvEtfShare = S.rvEtfShare, rvBasis = S.rvBasis,
    rvOptions = S.rvOptions, rvMatrixTable = S.rvMatrixTable, rvRegimes = S.rvRegimes,
    rvTrajectory = S.rvTrajectory,
    rvIdentity = S.rvIdentity, rvLineage = S.rvLineage, rvFallback = S.rvFallback,
    rvNarrative = S.rvNarrative, rvFactorDeep = S.rvFactorDeep;

  // ------------------------------------------------------------ 注册表（与后端 SECTIONS 一一对应）
  // 顺序 = 四段：今天 → 账本 → 派生 → 口径与边界（后端 order 见 sections/__init__.py）
  var RV_ORDER = ["narrative", "anomalies", "evidence", "structure", "breadth", "volatility",
    "capital", "etf_share", "basis", "options", "regimes", "trajectory", "scorecard",
    "verifiability", "audit", "factor_deep", "hygiene", "lineage"];
  var RV_META = {
    narrative: { group: "① 今天发生了什么", label: "叙事复盘", sub: "导读 + 今天这三件事 + 10 张指标卡", home: true },
    anomalies: { group: "① 今天发生了什么", label: "今日异常", sub: "历史上少见 ≠ 方向信号", home: true },
    evidence: { group: "② 账本", label: "两轴证据表", sub: "状态 / 赔率分开，保留分歧" },
    structure: { group: "③ 派生", label: "结构解读", sub: "几个独立市场讲的是不是同一个故事" },
    breadth: { group: "③ 派生", label: "宽广度结构", sub: "票的广度 vs 钱的广度" },
    volatility: { group: "③ 派生", label: "波动率结构", sub: "VRP / spot-vol / IV 分位差" },
    capital: { group: "③ 派生", label: "资金与杠杆", sub: "价—量—杠杆归因" },
    etf_share: { group: "③ 派生", label: "宽基ETF份额", sub: "每日结论：近 N 日净买卖合计 + 各组留存刻度；结构（走势/留存比表）见宽基 ETF 页" },
    basis: { group: "③ 派生", label: "升贴水期限结构", sub: "现货 / 跨期降级口径" },
    options: { group: "③ 派生", label: "期权 PCR", sub: "只比 PIT 分位" },
    regimes: { group: "③ 派生", label: "状态转移", sub: "体制变化是过程，不是事件" },
    trajectory: { group: "③ 派生", label: "条件格轨迹", sub: "B2 滚动 3 年窗 edge · A2 预登记状态" },
    scorecard: { group: "③ 派生", label: "判断结算", sub: "昨日判断今天对没对" },
    verifiability: { group: "④ 口径与边界", label: "可验证性总览", sub: "71 序列：能不能检验 / MDE / 平衡" },
    audit: { group: "④ 口径与边界", label: "研究审计", sub: "赔率/IC 证据、OOS 与五态判定" },
    factor_deep: { group: "④ 口径与边界", label: "因子深化", sub: "V5 离散触发器 · 状态分层 · 残余 IC" },
    hygiene: { group: "④ 口径与边界", label: "失真与降级", sub: "哪些卡片今天不能照常读" },
    lineage: { group: "④ 口径与边界", label: "数据血缘", sub: "每个数字的出处与截止日" }
  };

  var RV_RENDER = {
    narrative: rvNarrative,
    anomalies: rvAnomalies, scorecard: rvScorecard, hygiene: rvHygiene,
    evidence: rvEvidence, audit: rvAudit, verifiability: rvVerifiability, structure: rvStructure, breadth: rvBreadth,
    volatility: rvVolatility, capital: rvCapital, etf_share: rvEtfShare, basis: rvBasis,
    options: rvOptions, regimes: rvRegimes, trajectory: rvTrajectory, lineage: rvLineage,
    factor_deep: rvFactorDeep
  };

  // ------------------------------------------------------------ 页首 / 日期回看
  function rvDateBar() {
    var opts = HIST.map(function (x) {
      var v2 = x.hot !== undefined || x.cold !== undefined;
      var a = v2 ? (x.hot === undefined ? "—" : x.hot) : (x.bull === undefined ? "—" : x.bull);
      var b = v2 ? (x.cold === undefined ? "—" : x.cold) : (x.bear === undefined ? "—" : x.bear);
      var tag = v2 ? "偏热/偏冷" : "旧口径 偏多/偏空";
      return '<option value="' + esc(x.date) + '"' + (x.date === curDate ? " selected" : "") + '>' +
        esc(x.date) + ' · ' + tag + ' ' + esc(a) + ' / ' + esc(b) + '</option>';
    }).join("");
    var idx = -1;
    HIST.forEach(function (x, i) { if (x.date === curDate) idx = i; });
    var prev = (idx >= 0 && idx < HIST.length - 1) ? HIST[idx + 1].date : "";
    var next = (idx > 0) ? HIST[idx - 1].date : "";
    var h = '<div class="datebar" id="rvDateBar">' +
      '<button type="button" id="prevDate" title="更早"' + (prev ? "" : " disabled") + '>‹</button>' +
      '<select id="dateSel" aria-label="选择复盘交易日">' + opts + '</select>' +
      '<button type="button" id="nextDate" title="更新"' + (next ? "" : " disabled") + '>›</button>';
    if (curDate !== (LATEST.meta || {}).as_of) {
      h += '<button type="button" id="toLatest">回到最新</button>';
    }
    h += '<span class="hint" id="dateHint">归档 ' + esc(HIST.length) + ' 天' +
      (HIST.length ? ' · 最早 ' + esc(HIST[HIST.length - 1].date) : '') +
      ' · 只增不减，回看读当日快照</span></div>';
    return h;
  }

  function rvHeader(data) {
    var m = data.meta || {};
    var ev = (data.sections || {}).evidence || {};
    var hy = (data.sections || {}).hygiene || {};
    var sc = (data.sections || {}).scorecard || {};
    var lin = (data.sections || {}).lineage || {};
    var st = ev.stance_counts || {};
    var h = (typeof window.dailyViewSwitch === "function" ? window.dailyViewSwitch("review", curDate) : "") +
      rvDateBar();
    // v1 归档只有单轴 direction；回看时明确标旧口径，绝不拿今天的规则重算历史。
    if (!ev.stance_counts) {
      h += rvWarn("此归档为 v1 单轴方向口径（偏多/偏空），与当前两轴口径不可横向比较；"
        + "页面按当日快照原样展示，不用今天的规则重算。");
    }
    h += '<div class="card" data-toc="总览" data-toc-group="首页">' +
      '<div class="sec-head"><span class="sec-title">每日复盘 · ' + esc(m.as_of || "—") + '</span>' +
      '<span class="sec-sub">生成 ' + esc(m.generated_at || "—") +
      ' · ' + esc(m.n_sections || 0) + ' 章节 / 降级 ' + esc(m.n_degraded || 0) +
      ' · 构建 ' + esc(rvN(m.build_seconds, 2)) + 's · 零网络</span></div>';
    h += '<div class="kpi-grid">' +
      rvKpi("序列总数", esc(lin.n_total || 0), "声明式目录统一取数") +
      rvKpi("按口径到位", esc(lin.n_fresh || 0), "各自滞后内视为到位") +
      rvKpi("截止日落后", esc(lin.n_stale || 0), "详见失真标注") +
      rvKpi("状态偏热 / 偏冷",
        esc(st["状态偏热"] === undefined ? (ev.bull || 0) : st["状态偏热"]) + " / " +
        esc(st["状态偏冷"] === undefined ? (ev.bear || 0) : st["状态偏冷"]),
        // catalog 带项目内依据的条数 ≠ 研究审计 verified 条数，措辞分开，避免两个「已验证」打架。
        "catalog 有依据 " + esc((ev.verified || []).length) + " 条") +
      rvKpi("判断状态变化", esc(sc.n_changed || 0), "上一归档日观察项结算") +
      rvKpi("读法约束命中", esc(hy.n_hit || 0), "长期边界 " + esc(hy.n_always || 0) + " 条") +
      '</div>';
    h += rvBullets(data.narrative || []);
    h += '<div class="note"><b>归档</b>：' + esc((m.archive || {}).dir || "data/review") +
      ' · ' + esc((m.archive || {}).policy || "只增不减") +
      '；<b>PIT</b>：' + esc((m.pit || {}).rule || "所有序列在 as_of 截断") + '</div>';
    h += rvWarn(m.disclaimer || "本页为盘后派生复盘，不是点位预测。");
    return h + '</div>';
  }

  // ------------------------------------------------------------ 渲染 / 事件
  function rvRender() {
    if (charts) charts.clear();
    var sec = D.sections || {};
    var keys = [];
    RV_ORDER.forEach(function (k) { if (sec[k]) keys.push(k); });
    Object.keys(sec).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });

    var html = rvHeader(D);
    keys.forEach(function (k) {
      var s = sec[k] || {};
      var meta = RV_META[k] || { group: "其他章节", label: s.title || k, sub: "", home: false };
      var fn = RV_RENDER[k] || rvFallback;
      var body;
      try { body = fn(s, D); }
      catch (e) { body = rvWarn("前端渲染降级：" + (e && e.message ? e.message : e)); }
      if (meta.home) {
        html += '<div class="card" data-toc="' + esc(meta.label) + '" data-toc-group="' + esc(meta.group) + '">' +
          '<div class="sec-head"><span class="sec-title">' + esc(s.title || meta.label) + '</span>' +
          '<span class="sec-sub">' + esc(meta.sub) + '</span></div>' + body + '</div>';
      } else {
        html += '<details class="sec" data-toc="' + esc(meta.label) + '" data-toc-group="' +
          esc(meta.group) + '"><summary>' + esc(s.title || meta.label) +
          '<span>' + esc(meta.sub) + '</span></summary><div class="sec-body">' + body + '</div></details>';
      }
    });

    app.className = "";
    app.innerHTML = html;
    var td = document.getElementById("topDate");
    if (td) td.textContent = "数据至 " + (D.meta || {}).as_of +
      (curDate !== (LATEST.meta || {}).as_of ? " · 回看 " + curDate : "");
    if (window.mountToc) {
      mountToc({ app: "#app", bar: "#tocBar", side: "#tocSide", prefix: "review" });
    }
    // 目录跳转 / hash 直达时，自动展开对应的折叠章节
    try {
      if (location.hash) {
        var el = document.getElementById(decodeURIComponent(location.hash.slice(1)));
        if (el && el.tagName === "DETAILS") el.open = true;
      }
    } catch (e) { /* 忽略非法 hash */ }
    rvChartsLazy(D);
  }

  function rvApplyTheme(t) {
    theme = t === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("fg_theme", theme); localStorage.setItem("review_theme", theme); }
    catch (e) { /* localStorage 不可用时仅本次生效 */ }
    var b = document.getElementById("themeToggle");
    if (b) {
      var ico = b.querySelector(".tt-ico"), lab = b.querySelector(".tt-label");
      if (ico) ico.textContent = theme === "dark" ? "☀" : "◐";
      if (lab) lab.textContent = theme === "dark" ? "浅色" : "暗色";
    }
  }

  function rvHasDate(d) {
    return HIST.some(function (x) { return x.date === d; });
  }
  function rvDateIndex(d) {
    for (var i = 0; i < HIST.length; i++) if (HIST[i].date === d) return i;
    return -1;
  }
  function rvHint(msg) {
    var el = document.getElementById("dateHint");
    if (el) el.textContent = msg;
  }
  function rvLoadDate(date) {
    if (!date || date === curDate || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return;
    var seq = ++loadSeq;
    rvHint("加载 " + date + " …");
    if (date === (LATEST.meta || {}).as_of) {
      D = LATEST; curDate = date; rvRender();
      try { window.history.replaceState(null, "", "?d=" + date); } catch (e) { /* 非 http 环境 */ }
      return;
    }
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, 15000);
    var opts = { cache: "no-store" };
    if (ctrl) opts.signal = ctrl.signal;
    fetch("../data/review/" + encodeURIComponent(date) + ".json", opts)
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (obj) {
        clearTimeout(timer);
        if (seq !== loadSeq) return;
        if (!obj || !obj.meta || !obj.sections) throw new Error("归档快照结构不合法");
        D = obj; curDate = obj.meta.as_of || date; rvRender();
        try { window.history.replaceState(null, "", "?d=" + date); } catch (e) { /* 非 http 环境 */ }
      })
      .catch(function (err) {
        clearTimeout(timer);
        if (seq !== loadSeq) return;
        if (rvHasDate(date)) {
          rvHint("加载失败：" + err.message + "（保留当前复盘，归档目录需由服务端放行）");
          return;
        }
        // 日报归档起始更早，从日报历史日跳过来时复盘可能没有该日快照：
        // 明确说明并回到最新 URL，不把缺归档伪装成数据错误。
        rvHint("该日尚无复盘归档，已显示最新复盘；当日事实请回每日报告查看。");
        try { window.history.replaceState(null, "", location.pathname); } catch (e) { /* 非 http 环境 */ }
      });
  }

  function rvRefreshIndex() {
    if (typeof fetch !== "function") return;
    fetch("../data/review/index.json", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (obj) {
        var items = obj.items || (obj.dates || []).map(function (d) { return { date: d }; });
        if (!items.length || items.length <= HIST.length) return;
        HIST = items.slice().sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); });
        var host = document.getElementById("rvDateBar");
        if (host) {
          var tmp = document.createElement("div");
          tmp.innerHTML = rvDateBar();
          host.parentNode.replaceChild(tmp.firstChild, host);
        }
        rvHint("归档 " + HIST.length + " 天 · 最早 " + HIST[HIST.length - 1].date +
          " · 只增不减，回看读当日快照");
      })
      .catch(function (e) { /* 无 index.json 时用内嵌索引，功能不降级 */ });
  }

  function rvBind() {
    app.onclick = function (e) {
      var t = e.target.closest("button");
      if (!t) return;
      var idx = rvDateIndex(curDate);
      if (t.id === "prevDate" && idx >= 0 && idx < HIST.length - 1) rvLoadDate(HIST[idx + 1].date);
      else if (t.id === "nextDate" && idx > 0) rvLoadDate(HIST[idx - 1].date);
      else if (t.id === "toLatest") rvLoadDate((LATEST.meta || {}).as_of);
    };
    app.onchange = function (e) {
      var t = e.target;
      if (t.id === "dateSel") { rvLoadDate(t.value); return; }
      if (t.id === "rvVerifyStatus") {
        var vt = document.getElementById("rvVerifyTable");
        if (!vt) return;
        Array.prototype.forEach.call(vt.querySelectorAll("tbody tr[data-status]"), function (tr) {
          tr.style.display = (t.value === "all" || tr.getAttribute("data-status") === t.value) ? "" : "none";
        });
        return;
      }
      var tableId = t.id === "evGroup" ? "evTable" : (t.id === "linGroup" ? "linTable" : "");
      if (!tableId) return;
      var table = document.getElementById(tableId);
      if (!table) return;
      Array.prototype.forEach.call(table.querySelectorAll("tbody tr[data-group]"), function (tr) {
        tr.style.display = (t.value === "all" || tr.getAttribute("data-group") === t.value) ? "" : "none";
      });
    };
    app.oninput = function (e) {
      if (!e.target || e.target.id !== "rvVerifyQ") return;
      var vt = document.getElementById("rvVerifyTable");
      if (!vt) return;
      var q = String(e.target.value || "").toLowerCase();
      Array.prototype.forEach.call(vt.querySelectorAll("tbody tr[data-text]"), function (tr) {
        tr.style.display = (tr.getAttribute("data-text") || "").indexOf(q) >= 0 ? "" : "none";
      });
    };
    // toggle 不冒泡，用捕获阶段；展开图表所在折叠卡后重算尺寸
    app.addEventListener("toggle", function (e) {
      if (e.target && e.target.tagName === "DETAILS" && e.target.open) {
        setTimeout(function () { rvChartsLazy(D); }, 0);
      }
    }, true);
    // 目录点击前展开对应 details（捕获阶段先于 mountToc 的 bar/side 处理器）
    document.addEventListener("click", function (e) {
      var t = e.target.closest(".toc-item, [data-go]");
      if (!t) return;
      var id = t.getAttribute("data-id") || t.getAttribute("data-go");
      var el = document.getElementById(id);
      if (el && el.tagName === "DETAILS") el.open = true;
    }, true);
    var tt = document.getElementById("themeToggle");
    if (tt) tt.onclick = function () { rvApplyTheme(theme === "dark" ? "light" : "dark"); rvRender(); };
    window.addEventListener("resize", function () { if (charts) charts.resize(); });
  }

  rvApplyTheme(theme);
  rvBind();
  rvRender();
  var initDate = null;
  try { initDate = new URLSearchParams(location.search).get("d"); } catch (e) { /* 老浏览器忽略 */ }
  if (initDate && initDate !== curDate && /^\d{4}-\d{2}-\d{2}$/.test(initDate)) rvLoadDate(initDate);
  rvRefreshIndex();
})();
