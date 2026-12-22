/* 股指期货升贴水 / 换月划算度渲染。独立于 futures.js 持仓渲染，只读 window.FUTURES_PREMIUM_DATA
 * （data/futures_premium_data.js，由 workbench.pipeline.build_futures_premium 生成）。
 * 盘中交易时段轮询 /api/futures_premium/state 覆盖当日合约表（实时价重算基差/年化）；
 * 历史图表始终用收盘日线口径。产物缺失时优雅降级，不影响持仓区块。 */
(function () {
  var D = window.FUTURES_PREMIUM_DATA;
  var PRODS = ["IM", "IC", "IF", "IH"];
  var charts = {};
  var state = { product: "IM", live: null, pollTimer: null, premTerm: "当月", premMode: "rate" };

  var PREM_TERMS = {
    "当月": { br: "basis_rate", an: "annual", bs: "basis", sp: "spread_pts", sa: "spread_annual", next: "下月" },
    "下月": { br: "n_basis_rate", an: "n_annual", bs: "n_basis", sp: "spn_pts", sa: "spn_ann", next: "当季" },
    "当季": { br: "q3_basis_rate", an: "q3_annual", bs: "q3_basis", sp: "spq3_pts", sa: "spq3_ann", next: "下季" },
    "下季": { br: "q4_basis_rate", an: "q4_annual", bs: "q4_basis", sp: "spq4_pts", sa: "spq4_ann", next: "当月" }
  };

  function $(id) { return document.getElementById(id); }
  function premEsc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }
  function premIsNum(v) { return v != null && isFinite(Number(v)); }
  function f2(v) { return premIsNum(v) ? Number(v).toFixed(2) : "—"; }
  function premSgn(v, d) {
    if (!premIsNum(v)) return "—";
    var n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(d == null ? 2 : d);
  }
  function cls(v) { return !premIsNum(v) ? "muted" : (Number(v) >= 0 ? "up" : "down"); }

  function premChartColors() {
    var cs = getComputedStyle(document.documentElement);
    return {
      up: cs.getPropertyValue("--up").trim() || "#e0402f",
      down: cs.getPropertyValue("--down").trim() || "#0a8a5c",
      ink: cs.getPropertyValue("--ink").trim() || "#1a1a1a",
      text: cs.getPropertyValue("--text-2").trim() || "#555",
      muted: cs.getPropertyValue("--text-3").trim() || "#999",
      line: cs.getPropertyValue("--line").trim() || "#e8e8e8",
      card: cs.getPropertyValue("--bg-card").trim() || "#fff",
      brand: cs.getPropertyValue("--brand").trim() || "#2563eb",
      amber: "#f59e0b", violet: "#8b5cf6"
    };
  }

  function premInit(id) {
    if (!window.echarts) {
      if (window.WB && window.WB.lazyECharts) window.WB.lazyECharts.ensure().then(renderCharts);
      return null;
    }
    var el = $(id);
    if (!el) return null;
    var old = echarts.getInstanceByDom(el);
    if (old) old.dispose();
    return echarts.init(el);
  }

  /* ---------------- 当日合约表 ---------------- */
  function currentRows() {
    var p = D.products[state.product];
    if (!p) return null;
    if (state.live && state.live.mode === "live") {
      var ld = state.live.live_data;
      if (ld && ld.rows && ld.rows.length) return { rows: ld.rows, spot: ld.spot, live: true };
    }
    return { rows: p.rows, spot: null, live: false };
  }

  function renderTable() {
    var cur = currentRows();
    var badge = $("premiumBadge");
    if (!cur) { if (badge) badge.textContent = "无数据"; return; }
    if (badge) {
      // 现货按品种各自缓存：某品种现货缺全局最新日时该品种行会退回其最后有现货之日
      // （2026-12-22 zz1000 缺 12-22 → IM 行实为 12-21 收盘）。徽标必须用品种自身日期，
      // 否则全局日期给过期价格背书。
      var prodDate = (D.products[state.product] || {}).date || D.meta.data_date;
      var lag = prodDate !== D.meta.data_date;
      badge.textContent = cur.live
        ? "盘中实时 " + (state.live.ts || "").slice(11, 16)
        : "收盘口径 " + (prodDate || "—") + (lag ? "（现货滞后全局日）" : "");
      badge.title = lag ? ("该品种现货缓存末日为 " + prodDate +
        "，落后全局最新日 " + D.meta.data_date + "；表内价格为该日收盘口径") : "";
      badge.className = "pill " + (cur.live ? "bull" : "neutral");
    }
    var head = "<thead><tr>" +
      "<th>期次</th><th>合约</th><th>到期日</th><th>剩余天数</th>" +
      "<th>期货收盘</th><th>涨跌幅</th><th>现货收盘</th>" +
      "<th>基差(点)</th><th>基差率%</th><th>年化收益%</th><th>相对当月价差</th><th>当月窗口统计</th><th>标记</th>" +
      "</tr></thead>";
    var body = "<tbody>";
    cur.rows.forEach(function (r) {
      var chg = premIsNum(r.chg_pct) ? '<span class="' + cls(r.chg_pct) + '">' + premSgn(r.chg_pct) + "%</span>" : "—";
      var tag = r.best ? '<span class="tag bull">最划算</span>' : '<span class="tag mute">—</span>';
      body += '<tr class="' + (r.best ? "hl" : "") + '">' +
        "<td>" + premEsc(r.term_label) + "</td>" +
        '<td class="mem">' + premEsc(r.instrument) + "</td>" +
        "<td>" + premEsc(r.expire_date ? r.expire_date.slice(0, 4) + "-" + r.expire_date.slice(4, 6) + "-" + r.expire_date.slice(6, 8) : "—") + "</td>" +
        "<td>" + (premIsNum(r.days_left) ? r.days_left : "—") + "</td>" +
        "<td><b>" + f2(r.future_close) + "</b></td>" +
        "<td>" + chg + "</td>" +
        "<td>" + f2(r.spot_close) + "</td>" +
        '<td class="' + cls(r.basis) + '">' + premSgn(r.basis, 1) + "</td>" +
        '<td class="' + cls(r.basis_rate) + '">' + premSgn(r.basis_rate) + "</td>" +
        '<td class="' + (premIsNum(r.annual_return) && r.annual_return >= 0 ? "up" : "muted") + '">' +
        (premIsNum(r.annual_return) ? f2(r.annual_return) : "—") + "</td>" +
        "<td style='font-size:11px'>" + vsCurCell(r.vs_cur) + "</td>" +
        "<td style='font-size:11px'>" + winCell(r.win) + "</td>" +
        "<td>" + tag + "</td></tr>";
    });
    body += "</tbody>";
    $("premiumTable").innerHTML = head + body;
  }

  /* ---------------- 图表 ---------------- */
  function premSyncBtns(container, attr, val) {
    if (!container || !container.querySelectorAll) return;
    var btns = container.querySelectorAll("button[" + attr + "]");
    Array.prototype.forEach.call(btns, function (b2) {
      if (b2.getAttribute(attr) === val) b2.classList.add("on");
      else b2.classList.remove("on");
    });
  }

  function renderCharts() {
    var p = D.products[state.product];
    if (!p || !p.history) return;
    var c = premChartColors(), h = p.history, dates = h.date || [];
    // 默认窗口：最近 4 个日历月（自数据末日回推 4 个月的首个交易日）
    var start = 0;
    if (dates.length) {
      var lastD = dates[dates.length - 1];
      var ly = parseInt(lastD.slice(0, 4), 10), lm = parseInt(lastD.slice(5, 7), 10) - 4;
      if (lm <= 0) { lm += 12; ly -= 1; }
      var cut = ly + "-" + (lm < 10 ? "0" : "") + lm + "-" + lastD.slice(8, 10);
      var idx = dates.length - 1;
      for (var i0 = 0; i0 < dates.length; i0++) { if (dates[i0] >= cut) { idx = i0; break; } }
      start = dates.length > 1 ? idx / (dates.length - 1) * 100 : 0;
    }
    var t = PREM_TERMS[state.premTerm] || PREM_TERMS["当月"];
    var isRate = state.premMode !== "abs";
    var leftData = isRate ? h[t.br] : h[t.bs];
    var pairName = state.premTerm + "−" + t.next;

    var rateTitle = $("premRateTitle");
    if (rateTitle) rateTitle.textContent = state.premTerm + "合约：" +
      (isRate ? "升贴水率% 与 年化收益%（默认近4月）" : "基差点与 年化收益%（默认近4月）");
    var rate = premInit("premiumRateChart");
    if (rate) {
      rate.setOption({
        animationDuration: 400,
        color: [c.brand, c.amber],
        grid: { left: 58, right: 58, top: 40, bottom: 30 },
        legend: { top: 6, textStyle: { color: c.text, fontSize: 11 } },
        tooltip: {
          trigger: "axis", backgroundColor: c.card, borderColor: c.line,
          textStyle: { color: c.ink, fontSize: 12 },
          formatter: function (ps) {
            var out = "<b>" + ps[0].axisValue + "</b>";
            ps.forEach(function (x) {
              var unit = x.seriesName.indexOf("基差点") >= 0 ? "点" : "%";
              out += "<br>" + x.marker + x.seriesName + "：<b>" +
                (premIsNum(x.value) ? Number(x.value).toFixed(2) + unit : "—") + "</b>";
            });
            return out;
          }
        },
        xAxis: { type: "category", data: dates, axisLabel: { color: c.muted, fontSize: 10 },
                 axisLine: { lineStyle: { color: c.line } } },
        yAxis: [
          { type: "value", name: isRate ? "基差率%" : "基差点", nameTextStyle: { color: c.muted, fontSize: 10 },
            axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return isRate ? v + "%" : v; } },
            splitLine: { lineStyle: { color: c.line, type: "dashed" } } },
          { type: "value", name: "年化%", nameTextStyle: { color: c.muted, fontSize: 10 },
            axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return v + "%"; } },
            splitLine: { show: false } }
        ],
        dataZoom: [{ type: "inside", start: start, end: 100 }],
        series: [
          { name: state.premTerm + (isRate ? "基差率" : "基差点"), type: "line", data: leftData, symbol: "none",
            lineStyle: { width: 1.6, color: c.brand },
            areaStyle: { color: c.brand, opacity: 0.06 } },
          { name: state.premTerm + "年化收益", type: "line", data: h[t.an], symbol: "none",
            lineStyle: { width: 1.6, color: c.amber }, yAxisIndex: 1 }
        ]
      });
    }

    var spTitle = $("premSpreadTitle");
    if (spTitle) spTitle.textContent = pairName + (isRate
      ? " 年化差（百分点，正=" + state.premTerm + "贴水更深、展期有利）"
      : " 价差（点，正=" + pairName + "价差为正）");
    var spread = premInit("premiumSpreadChart");
    if (spread) {
      spread.setOption({
        animationDuration: 400,
        color: [c.violet],
        grid: { left: 58, right: 24, top: 40, bottom: 30 },
        tooltip: {
          trigger: "axis", backgroundColor: c.card, borderColor: c.line,
          textStyle: { color: c.ink, fontSize: 12 },
          formatter: function (ps) {
            var x = ps[0];
            var unit = isRate ? " pp" : " 点";
            return "<b>" + x.axisValue + "</b><br>" + pairName + (isRate ? "年化差" : "价差") + "：<b>" +
              (premIsNum(x.value) ? Number(x.value).toFixed(2) + unit : "—") + "</b>" +
              (premIsNum(x.value) && x.value > 0 ? "<br><span style='color:" + c.up + "'>" + state.premTerm + "贴水更深，展期有利</span>" : "");
          }
        },
        xAxis: { type: "category", data: dates, axisLabel: { color: c.muted, fontSize: 10 },
                 axisLine: { lineStyle: { color: c.line } } },
        yAxis: { type: "value", name: isRate ? "百分点" : "点", nameTextStyle: { color: c.muted, fontSize: 10 },
                 axisLabel: { color: c.muted, fontSize: 10 },
                 splitLine: { lineStyle: { color: c.line, type: "dashed" } } },
        dataZoom: [{ type: "inside", start: start, end: 100 }],
        series: [{ name: pairName + (isRate ? "年化差" : "价差"), type: "line",
                   data: isRate ? h[t.sa] : h[t.sp], symbol: "none",
                   lineStyle: { width: 1.6, color: c.violet },
                   areaStyle: { color: c.violet, opacity: 0.08 },
                   markLine: { silent: true, symbol: "none",
                     lineStyle: { color: c.muted, type: "dashed", width: 1 },
                     data: [{ yAxis: 0 }] } }]
      });
    }
  }

  /* ---------------- 标签页与解读 ---------------- */
  function renderTabs() {
    var html = "";
    PRODS.forEach(function (p) {
      if (!D.products[p]) return;
      html += '<button data-p="' + p + '" class="' + (state.product === p ? "active" : "") + '">' + p +
        '<span class="n">' + premEsc(D.products[p].name) + "</span></button>";
    });
    var el = $("premiumTabs");
    if (!el) return;
    el.innerHTML = html;
    el.querySelectorAll("button").forEach(function (b) {
      b.onclick = function () {
        state.product = b.getAttribute("data-p");
        state.live = null;
        renderTabs(); renderTable(); premRenderSummary(); renderRolls(); renderMonthly(); renderCharts(); pollLive(true);
      };
    });
  }

  function vsCurCell(v) {
    if (!v || !premIsNum(v.pts)) return '<span class="muted">—</span>';
    return premSgn(v.pts, 1) + " 点<br><span class='" + cls(v.annual) + "'>年化 " + premSgn(v.annual) + "%</span>";
  }

  function renderRolls() {
    var el = $("premiumRolls");
    if (!el) return;
    var p = D.products[state.product];
    var rs = (p && p.rolls) || [];
    if (!rs.length) { el.innerHTML = "<tbody><tr><td>无换月数据</td></tr></tbody>"; return; }
    var head = "<thead><tr><th>换月日</th><th>到期合约</th><th>下月合约</th>" +
      "<th>结算价差(点)</th><th>结算价差年化%</th><th>T−1观察价差(点)</th><th>T−1观察年化%</th>" +
      "<th>当月−当季(点)</th><th>当月−下季(点)</th></tr></thead>";
    var body = "<tbody>";
    // 实时对行置顶（取数日=数据日，最新），其余月度换月日按日期倒序
    var list = rs.slice().reverse();
    list = list.filter(function (e) { return e.live; }).concat(
      list.filter(function (e) { return !e.live; }));
    list.forEach(function (e) {
      body += "<tr data-rd='" + premEsc(e.roll_date) + "'" + ((e.partial || e.live) ? ' class="hl"' : "") + ">" +
        "<td>" + premEsc(e.roll_date) + (e.live ? ' <span class="tag mute">实时对</span>' : (e.partial ? ' <span class="tag mute">进行中</span>' : "")) + "</td>" +
        '<td class="mem">' + premEsc(e.expiring || "—") + "</td>" +
        '<td class="mem">' + premEsc(e.next_inst || "—") + "</td>" +
        '<td class="' + cls(e.next_pts) + '">' + (premIsNum(e.next_pts) ? premSgn(e.next_pts, 1) : "—") + "</td>" +
        '<td class="' + cls(e.next_annual) + '">' + (premIsNum(e.next_annual) ? premSgn(e.next_annual) : "—") + "</td>" +
        '<td>' + (premIsNum(e.obs_pts) ? premSgn(e.obs_pts, 1) : "—") + "</td>" +
        '<td class="' + cls(e.obs_annual) + '">' + (premIsNum(e.obs_annual) ? premSgn(e.obs_annual) : "—") + "</td>" +
        '<td>' + (premIsNum(e.q3_pts) ? premSgn(e.q3_pts, 1) : "—") + "</td>" +
        '<td>' + (premIsNum(e.q4_pts) ? premSgn(e.q4_pts, 1) : "—") + "</td></tr>";
    });
    body += "</tbody>";
    el.innerHTML = head + body;
    if (!el._delegated) {
      el._delegated = true;
      el.addEventListener("click", function (ev) {
        var tr = ev.target && ev.target.closest ? ev.target.closest("tr[data-rd]") : null;
        if (tr && tr.getAttribute) openRollModal(state.product, tr.getAttribute("data-rd"));
      });
    }
  }

  /* ---------------- 换月价差弹框：每日曲线 ---------------- */
  var rollState = { prod: null, rd: null, range: 6 };

  function rollCutoff(rd, months) {
    if (months === "all") return "0000-00-00";
    var y = parseInt(rd.slice(0, 4), 10), m = parseInt(rd.slice(5, 7), 10) - months;
    while (m <= 0) { m += 12; y -= 1; }
    return y + "-" + (m < 10 ? "0" + m : m) + "-" + rd.slice(8, 10);
  }

  function openRollModal(prod, rd) {
    rollState.prod = prod;
    rollState.rd = rd;
    var mask = $("rollMask");
    if (!mask) return;
    if (mask.classList) mask.classList.add("show");
    else mask.className = "mask show";
    renderRollModal();
  }

  function closeRollModal() {
    var mask = $("rollMask");
    if (!mask) return;
    if (mask.classList) mask.classList.remove("show");
    else mask.className = "mask";
  }

  function renderRollModal() {
    var p = D.products[rollState.prod];
    if (!p || !p.history) return;
    var h = p.history, dates = h.date || [];
    var cut = rollCutoff(rollState.rd, rollState.range);
    var idx = [];
    for (var i = 0; i < dates.length; i++) if (dates[i] >= cut) idx.push(i);
    var ds = idx.map(function (i) { return dates[i]; });
    var pts = idx.map(function (i) { return h.spread_pts ? h.spread_pts[i] : null; });
    var ann = idx.map(function (i) { return h.spread_annual ? h.spread_annual[i] : null; });
    var rolls = (p.rolls || []).filter(function (e) { return ds.indexOf(e.roll_date) >= 0; });
    var e0 = null;
    (p.rolls || []).forEach(function (e) { if (e.roll_date === rollState.rd) e0 = e; });
    var title = $("rollModalTitle");
    if (title) title.textContent = (p.name || rollState.prod) + " 当月−下月每日价差 · 换月日 " + rollState.rd +
      (e0 && e0.expiring ? "（" + e0.expiring + " → " + (e0.next_inst || "—") + "）" : "");
    var note = $("rollModalNote");
    if (note) {
      var le = null;
      (p.rolls || []).forEach(function (e) { if (e.live && e.roll_date === rollState.rd) le = e; });
      note.innerHTML = le
        ? "实时对（非第三个周五换月日，取数日=数据日当日）：结算价差 <b>" + premSgn(le.next_pts, 1) +
          "</b> 点 / 年化 <b>" + premSgn(le.next_annual) + "%</b>；当日收盘观察 " + premSgn(le.obs_pts, 1) +
          " 点 / 年化 " + premSgn(le.obs_annual) + "%。曲线左轴=每日当月−下月收盘价差（点），右轴=当月−下月年化差（pp）。"
        : e0
        ? "该换月日：结算价差 <b>" + premSgn(e0.next_pts, 1) + "</b> 点 / 年化 <b>" + premSgn(e0.next_annual) +
          "%</b>；T−1 观察 " + premSgn(e0.obs_pts, 1) + " 点 / 年化 " + premSgn(e0.obs_annual) +
          "%。曲线左轴=每日当月−下月收盘价差（点），右轴=当月−下月年化差（pp），虚线=换月日。"
        : "曲线左轴=每日当月−下月收盘价差（点），右轴=当月−下月年化差（pp），虚线=换月日。";
    }
    var c = premChartColors();
    var inst = premInit("rollChart");
    if (inst) {
      inst.setOption({
        animationDuration: 300,
        color: [c.violet, c.amber],
        grid: { left: 58, right: 58, top: 56, bottom: 62 },
        legend: { top: 2, type: "scroll", textStyle: { color: c.text, fontSize: 11 } },
        tooltip: {
          trigger: "axis", backgroundColor: c.card, borderColor: c.line,
          textStyle: { color: c.ink, fontSize: 12 },
          formatter: function (ps) {
            var out = "<b>" + ps[0].axisValue + "</b>";
            ps.forEach(function (x) {
              out += "<br>" + x.marker + x.seriesName + "：<b>" +
                (premIsNum(x.value) ? Number(x.value).toFixed(2) : "—") + "</b>";
            });
            return out;
          }
        },
        xAxis: { type: "category", data: ds,
          axisLabel: { color: c.muted, fontSize: 10,
            interval: function (i, v) {
              if (ds.length <= 160) return i === 0 || ds[i - 1].slice(0, 7) !== v.slice(0, 7);
              return ["01", "04", "07", "10"].indexOf(v.slice(8, 10)) >= 0;
            },
            formatter: function (v) { return v.slice(0, 7); } } },
        yAxis: [
          { type: "value", name: "价差点", nameTextStyle: { color: c.muted, fontSize: 10 },
            axisLabel: { color: c.muted, fontSize: 10 },
            splitLine: { lineStyle: { color: c.line, type: "dashed" } } },
          { type: "value", name: "年化差pp", nameTextStyle: { color: c.muted, fontSize: 10 },
            axisLabel: { color: c.muted, fontSize: 10 }, splitLine: { show: false } }
        ],
        dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
        series: [
          { name: "当月−下月价差(点)", type: "line", data: pts, symbol: "none",
            lineStyle: { width: 1.6, color: c.violet },
            areaStyle: { color: c.violet, opacity: 0.07 },
            markLine: { silent: true, symbol: "none",
              lineStyle: { color: c.muted, type: "dashed", width: 1 },
              data: rolls.map(function (e) { return { xAxis: e.roll_date }; }) } },
          { name: "当月−下月年化差(pp)", type: "line", data: ann, symbol: "none",
            lineStyle: { width: 1.2, color: c.amber }, yAxisIndex: 1 }
        ]
      });
    }
  }

  function winCell(w) {
    if (!w) return '<span class="muted">—</span>';
    var parts = [];
    if (premIsNum(w.first_basis)) parts.push("月初 " + premSgn(w.first_basis, 1));
    if (premIsNum(w.p80)) parts.push("P80 " + premSgn(w.p80, 1));
    if (premIsNum(w.p20)) parts.push("P20 " + premSgn(w.p20, 1));
    if (premIsNum(w.avg_basis_excl)) parts.push("月均 " + premSgn(w.avg_basis_excl, 1));
    var y = premIsNum(w.avg_yield_excl) ? premSgn(w.avg_yield_excl) + "%/月" : "—";
    parts.push("收益率 " + y);
    return parts.join("<br>");
  }

  function premRenderSummary() {
    var el = $("premiumSummary");
    if (!el) return;
    var p = D.products[state.product];
    if (!p || !premIsNum(p.avg_month_basis_12m)) { el.textContent = "该品种无完整月度窗口数据"; return; }
    var n = premIsNum(p.n_months_win) ? p.n_months_win : 12;
    var basisTxt = p.avg_month_basis_12m < 0
      ? "平均每月贴水 <b>" + f2(Math.abs(p.avg_month_basis_12m)) + "</b> 点/月"
      : "平均每月升水 <b>" + premSgn(p.avg_month_basis_12m, 1) + "</b> 点/月";
    var lm = p.latest_month;
    var lmTxt = lm && premIsNum(lm.first_basis)
      ? "最近完整月（" + premEsc(lm.month) + " " + premEsc(lm.instrument) + "）月初基差 <b>" + premSgn(lm.first_basis, 1) +
        "</b> 点（" + premSgn(lm.first_yield) + "%）" : "";
    var p80Txt = premIsNum(p.p80_month_median_12m)
      ? "月度贴水水平（近 " + n + " 月 P80 中位数）<b>" + premSgn(p.p80_month_median_12m, 1) + "</b> 点" +
        (premIsNum(p.p20_month_median_12m) ? "、深端 P20 中位数 <b>" + premSgn(p.p20_month_median_12m, 1) + "</b> 点" : "") + "；" : "";
    var rollTxt = premIsNum(p.roll_next_annual_12m_avg)
      ? "持续多头换月利润口径（结算价口径）——近 " + n + " 月当月−下月价差年化均值 <b class='" + cls(p.roll_next_annual_12m_avg) + "'>" + premSgn(p.roll_next_annual_12m_avg) +
        "%</b>（中位数 " + premSgn(p.roll_next_annual_12m_median) + "%）；" : "";
    el.innerHTML = rollTxt + p80Txt + "月均贴水 " + basisTxt +
      "；月均换月收益率 <b class='" + cls(-p.avg_month_yield_12m) + "'>" + premSgn(p.avg_month_yield_12m) +
      "%</b>（正=贴水对多头有利）。" + (lmTxt ? lmTxt + "。" : "");
  }

  function renderMonthly() {
    var el = $("premiumMonthly");
    if (!el) return;
    var p = D.products[state.product];
    var ms = (p && p.months) || [];
    if (!ms.length) { el.innerHTML = "<tbody><tr><td>无月度数据</td></tr></tbody>"; return; }
    var head = "<thead><tr><th>月份</th><th>当月合约</th><th>月初基差(点)</th>" +
      "<th>月内P80(点·浅端)</th><th>月内P20(点·深端)</th>" +
      "<th>月均基差·剔最后5日</th><th>月均收益率%</th><th>月均年化%</th></tr></thead>";
    var body = "<tbody>";
    ms.slice().reverse().forEach(function (m) {
      body += "<tr" + (m.partial ? ' class="hl"' : "") + ">" +
        "<td>" + premEsc(m.month) + (m.partial ? ' <span class="tag mute">进行中</span>' : "") + "</td>" +
        '<td class="mem">' + premEsc(m.instrument || "—") + "</td>" +
        '<td class="' + cls(m.first_basis) + '">' + premSgn(m.first_basis, 1) + "</td>" +
        '<td class="' + cls(m.p80) + '">' + (premIsNum(m.p80) ? premSgn(m.p80, 1) : "—") + "</td>" +
        '<td class="' + cls(m.p20) + '">' + (premIsNum(m.p20) ? premSgn(m.p20, 1) : "—") + "</td>" +
        '<td class="' + cls(m.avg_basis_excl) + '">' + (premIsNum(m.avg_basis_excl) ? premSgn(m.avg_basis_excl, 1) : "—") + "</td>" +
        '<td class="' + cls(-m.avg_yield_excl) + '">' + (premIsNum(m.avg_yield_excl) ? premSgn(m.avg_yield_excl) : "—") + "</td>" +
        '<td class="' + (premIsNum(m.avg_annual) && m.avg_annual >= 0 ? "up" : "muted") + '">' +
        (premIsNum(m.avg_annual) ? premSgn(m.avg_annual) : "—") + "</td></tr>";
    });
    body += "</tbody>";
    el.innerHTML = head + body;
  }

  function renderNote() {
    var el = $("premiumNote");
    if (!el) return;
    var p = D.products[state.product];
    var bits = [];
    if (p && p.best_instrument) {
      bits.push("当日最划算：<b>" + premEsc(p.best_instrument) + "</b>（年化 " + f2(p.best_annual) + "%）");
    }
    if (D.summary && premIsNum(D.summary.best_annual)) {
      bits.push("四品种最高：<b>" + premEsc(D.summary.best_product || "—") + "</b> 年化 " + f2(D.summary.best_annual) + "%");
    }
    if (p && premIsNum(p.annual_pct)) {
      bits.push("当月年化处于自身历史 <b>" + f2(p.annual_pct) + "%</b> 分位（0%=最深贴水）");
    }
    bits.push("到期日按合约代码第三个周五推算；基差=期货收盘−现货收盘（负=贴水）；" +
      "年化=(现货−期货)/期货×365/剩余天数×100，为正表示贴水对多头持有到期有利。");
    bits.push("盘中实时价来自东财 CFFEX 列表与指数快照（仅交易时段、页面可见时轮询），收盘后自动降级为中金所日线口径。");
    el.innerHTML = bits.join("；") + "。";
  }

  function renderAll() { renderTabs(); renderTable(); premRenderSummary(); renderRolls(); renderMonthly(); renderCharts(); renderNote(); }

  /* ---------------- 盘中实时轮询 ---------------- */
  function inSession() {
    var n = new Date();
    var d = n.getDay();
    if (d === 0 || d === 6) return false;
    var hm = n.getHours() * 60 + n.getMinutes();
    return (hm >= 570 && hm <= 690) || (hm >= 780 && hm <= 900);
  }

  function pollLive(immediate) {
    if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
    if (!inSession() || document.hidden) { state.live = null; renderTable(); return; }
    var ctrl = null;
    var to = setTimeout(function () { if (ctrl) ctrl.abort(); }, 8000);
    try {
      ctrl = new AbortController();
      fetch("/api/futures_premium/state?product=" + encodeURIComponent(state.product),
            { signal: ctrl.signal })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          clearTimeout(to);
          if (j && j.ok && j.mode === "live") {
            var ts = j.ts || "";
            if (!state.live || state.live.ts !== ts) { state.live = j; renderTable(); }
          } else if (state.live) {
            state.live = null; renderTable();
          }
        })
        .catch(function () { clearTimeout(to); });
    } catch (e) { clearTimeout(to); }
    state.pollTimer = setTimeout(function () { pollLive(false); }, 15000);
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    if (!D || !D.meta || !D.products || !Object.keys(D.products).length) {
      var el = $("premiumNote");
      if (el) el.innerHTML = '未读到 <b>data/futures_premium_data.js</b>。请先运行 ' +
        '<b>python -m workbench.pipeline.build_futures_premium</b>（或等待 start_site 的 futures_premium 步生成）。';
      var card = $("premiumCard");
      if (card) card.style.display = "";
      return;
    }
    renderAll();
    pollLive(true);
    var hd = $("heroDate");
    if (hd && D.meta && D.meta.data_date) hd.textContent = D.meta.data_date;
    var tt = $("themeToggle");

    function syncThemeBtn() {
      var t = document.documentElement.getAttribute("data-theme") || "light";
      if (!tt) return;
      var ico = tt.querySelector(".tt-ico"), lab = tt.querySelector(".tt-label");
      if (ico) ico.textContent = t === "dark" ? "☀" : "◐";
      if (lab) lab.textContent = t === "dark" ? "浅色" : "暗色";
    }
    if (tt) tt.onclick = function () {
      var t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", t);
      try { localStorage.setItem("fg_theme", t); } catch (e) {}
      syncThemeBtn();
      renderCharts();
    };
    syncThemeBtn();
    var closeBtn = $("rollModalClose");
    if (closeBtn) closeBtn.addEventListener("click", closeRollModal);
    var mask = $("rollMask");
    if (mask) mask.addEventListener("click", function (ev) { if (ev.target === mask) closeRollModal(); });
    var rb = $("rollRangeBtns");
    if (rb) rb.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-range]") : null;
      if (!btn) return;
      rollState.range = btn.getAttribute("data-range") === "all" ? "all" : parseInt(btn.getAttribute("data-range"), 10);
      var btns = rb.querySelectorAll ? rb.querySelectorAll("button[data-range]") : [];
      Array.prototype.forEach.call(btns, function (b2) {
        if (b2.getAttribute("data-range") === btn.getAttribute("data-range")) b2.classList.add("on");
        else b2.classList.remove("on");
      });
      renderRollModal();
    });
    var tb = $("premTermBtns");
    if (tb) tb.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-term]") : null;
      if (!btn) return;
      state.premTerm = btn.getAttribute("data-term");
      premSyncBtns(tb, "data-term", state.premTerm);
      renderCharts();
    });
    var mb = $("premModeBtns");
    if (mb) mb.addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-mode]") : null;
      if (!btn) return;
      state.premMode = btn.getAttribute("data-mode");
      premSyncBtns(mb, "data-mode", state.premMode);
      renderCharts();
    });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") closeRollModal(); });
    document.addEventListener("visibilitychange", function () { if (!document.hidden) pollLive(true); });
    window.addEventListener("resize", function () {
      Object.keys(charts).forEach(function (k) { if (charts[k]) charts[k].resize(); });
      var a = $("premiumRateChart"), b = $("premiumSpreadChart"), rc = $("rollChart");
      [a, b, rc].forEach(function (el) {
        if (!el) return;
        var inst = window.echarts && echarts.getInstanceByDom(el);
        if (inst) inst.resize();
      });
    });
    var mo = new MutationObserver(function () { renderCharts(); });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  window.premRollModal = {
    open: openRollModal, close: closeRollModal,
    setRange: function (r) { rollState.range = r; renderRollModal(); },
    state: rollState
  };

  window.premAPI = { state: state, renderCharts: renderCharts, renderAll: renderAll };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
