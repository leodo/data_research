/* 宽基 ETF 份额结构（从每日复盘第 8 节拆出）：读 ../data/etf_structure.js
 * （window.ETF_STRUCTURE）。结构层常驻本页；每日复盘只保留 lines 叙述结论。
 * 图表走 WB.lazyECharts 懒加载；逐只表代码/名称复用 etf_tick_modal 的
 * document 级 [data-etf-code] 委托绑定，点开当日逐笔净买入曲线。
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(v, n) {
    return v == null || v === "" || (typeof v === "number" && !isFinite(v)) ? "—"
      : Number(v).toFixed(n == null ? 2 : n);
  }
  function signed(v, n) {
    if (v == null || v === "" || (typeof v === "number" && !isFinite(v))) return "—";
    return (v > 0 ? "+" : "") + Number(v).toFixed(n == null ? 2 : n);
  }
  function cssVar(name) {
    return (typeof window.cssVar === "function") ? window.cssVar(name) : "";
  }
  function retBar(p) {
    if (p == null || typeof p !== "number" || !isFinite(p)) return "—";
    var w = Math.max(0, Math.min(100, p));
    return '<span>' + p.toFixed(1) + '%</span><div class="bar"><i style="width:' + w.toFixed(1) + '%"></i></div>';
  }

  var GKEYS = ["hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500"];
  var GNAME = { hs300: "沪深300", sz50: "上证50", zz500: "中证500", zz1000: "中证1000",
    kcb: "科创50", cyb: "创业板", a500: "A500" };

  function mini(k, v, s) {
    return '<div class="mini"><div class="mk">' + esc(k) + '</div>' +
      '<div class="mv">' + v + '</div><div class="ms">' + esc(s) + '</div></div>';
  }

  function renderLineage(el, lin) {
    el.innerHTML = '<div class="mini-grid">' +
      mini("纳入标的", esc(lin.n_funds || 0) + " 只", "按指数分组的份额走势（各组独立、不堆叠）；份额≠资金额") +
      mini("日频覆盖 / 降级快照", esc(lin.n_history_full || 0) + " / " + esc(lin.n_snapshot_only || 0),
        "沪市交易所日频 / 深市 TDX cnfebd 回填") +
      mini("TDX 回填", esc(lin.n_tdx_backfill || 0) + " 只 / " + esc(lin.tdx_rows || 0) + " 行",
        "按真实截止日回填，与官方表逐份对账") +
      mini("深市起点", esc(lin.szse_start || "—"), "更早无免费日频源，留空不伪造") +
      "</div>";
  }

  function renderIndexTable(el, indexTotal) {
    var rows = GKEYS.map(function (g) {
      var r = (indexTotal || {})[g] || {};
      return "<tr><td>" + esc(GNAME[g]) + "</td><td>" + num(r.cur, 0) + "</td><td>" + num(r.peak, 0) +
        "</td><td>" + retBar(r.retention_pct) + "</td><td>" + esc(r.peak_date || "—") + "</td><td>" +
        esc(r.cur_date || "—") + "</td><td>" + esc(r.basis || "—") + "</td><td class=\"note-cell\">" +
        esc(r.note || "") + "</td></tr>";
    }).join("");
    el.innerHTML = "<thead><tr><th>指数组</th><th>当前亿份</th><th>峰值亿份</th><th>留存比</th>" +
      "<th>峰值日</th><th>当前日</th><th>口径</th><th>提示</th></tr></thead><tbody>" + rows + "</tbody>";
  }

  function renderFundTable(el, funds) {
    var rows = (funds || []).map(function (r) {
      var link = '<button type="button" class="etf-tick-link" data-etf-code="' + esc(r.code) +
        '" data-etf-name="' + esc(r.name) + '" title="盘中逐笔净买入曲线（腾讯分笔，B 加 / S 减）">' + esc(r.code) + "</button>";
      var nlink = '<button type="button" class="etf-tick-link" data-etf-code="' + esc(r.code) +
        '" data-etf-name="' + esc(r.name) + '" title="盘中逐笔净买入曲线（腾讯分笔，B 加 / S 减）">' + esc(r.name) + "</button>";
      return "<tr><td>" + link + "</td><td>" + nlink + "</td><td>" + esc(r.index) + "</td><td>" +
        num(r.cur, 1) + "</td><td>" + num(r.peak, 2) + "</td><td>" + retBar(r.retention_pct) +
        "</td><td>" + retBar(r.quarter_retention) + "</td><td>" + esc(r.peak_date || "—") + "</td><td>" +
        signed(r.daily_z, 1) + "</td><td>" + esc(r.basis || "") + "</td></tr>";
    }).join("");
    el.innerHTML = "<thead><tr><th>代码</th><th>名称</th><th>指数</th><th>当前亿份</th><th>日频峰值</th>" +
      "<th>日频留存比</th><th>季末锚点留存比</th><th>峰值日</th><th>日变更 z</th><th>口径</th></tr></thead><tbody>" +
      (rows || '<tr><td colspan="10">无数据</td></tr>') + "</tbody>";
  }

  function drawCharts(data) {
    var stackRows = data.stack || [];
    var fdays = (data.flow || {}).days || [];
    if (!stackRows.length && !fdays.length) return;
    function ensure() {
      if (window.echarts && window.echarts.init) return Promise.resolve(window.echarts);
      if (window.WB && window.WB.lazyECharts) return window.WB.lazyECharts.ensure();
      return Promise.reject(new Error("图表脚本不可用"));
    }
    ensure().then(function () {
      var base = {
        animation: false,
        textStyle: { color: cssVar("--text-2") },
        tooltip: { backgroundColor: cssVar("--chart-tip-bg"), borderColor: cssVar("--chart-tip-bd"),
          textStyle: { color: cssVar("--chart-tip-fg"), fontSize: 11 } },
        legend: { top: 2, right: 8, textStyle: { color: cssVar("--chart-legend"), fontSize: 11 } }
      };
      var ax = {
        axisLabel: { color: cssVar("--chart-axis-label"), fontSize: 10 },
        axisLine: { lineStyle: { color: cssVar("--chart-axis-line") } },
        splitLine: { lineStyle: { color: cssVar("--chart-split") } },
        nameTextStyle: { color: cssVar("--chart-axis-label"), fontSize: 10 }
      };
      function init(id, option) {
        var el = document.getElementById(id);
        if (!el || !el.clientWidth) return;
        var ch = window.echarts.init(el);
        if (typeof ChartRegistry !== "undefined" && ChartRegistry) ChartRegistry.push(ch);
        ch.setOption(option);
      }
      if (stackRows.length) {
        var palette = [cssVar("--brand"), cssVar("--neu"), cssVar("--pos"), cssVar("--cau"),
          cssVar("--brand-deep"), cssVar("--text-3"), cssVar("--text-2")];
        var series = GKEYS.map(function (g, i) {
          return { name: GNAME[g], type: "line", symbol: "none", connectNulls: false,
            lineStyle: { width: 1.5, color: palette[i % palette.length] },
            itemStyle: { color: palette[i % palette.length] },
            data: stackRows.map(function (x) { return typeof x[g] === "number" ? x[g] : null; }) };
        });
        init("chart-etf-share", Object.assign({}, base, {
          grid: { left: 58, right: 18, top: 34, bottom: 46 },
          tooltip: Object.assign({}, base.tooltip, { trigger: "axis",
            valueFormatter: function (v) { return num(v, 1) + " 亿份"; } }),
          legend: Object.assign({}, base.legend, { data: GKEYS.map(function (g) { return GNAME[g]; }) }),
          xAxis: Object.assign({ type: "category", boundaryGap: false,
            data: stackRows.map(function (x) { return x.date; }),
            axisLabel: ax.axisLabel, axisLine: ax.axisLine }, {}),
          yAxis: Object.assign({ type: "value", name: "亿份", scale: false }, ax),
          series: series
        }));
      }
      if (fdays.length) {
        init("chart-etf-flow", Object.assign({}, base, {
          grid: { left: 52, right: 16, top: 30, bottom: 40 },
          tooltip: Object.assign({}, base.tooltip, { trigger: "axis",
            axisPointer: { type: "shadow" },
            formatter: function (ps) {
              var p = ps && ps[0];
              if (!p) return "";
              var d = fdays[p.dataIndex] || {};
              var partial = d.partial || (d.n_funds != null && d.n_funds < 36);
              return esc(String(d.date || "")) + "<br>净买卖 " + num(d.net_yi, 1) +
                " 亿元（" + esc(d.n_funds == null ? "—" : String(d.n_funds)) + "/36 只口径" +
                (partial ? "，份额未全齐，待补采完整" : "") + "）";
            } }),
          xAxis: Object.assign({ type: "category",
            data: fdays.map(function (x) { return String(x.date || "").slice(5); }),
            axisLabel: ax.axisLabel, axisLine: ax.axisLine }, {}),
          yAxis: Object.assign({ type: "value", name: "亿元" }, ax),
          series: [{ name: "每日净买卖合计", type: "bar",
            data: fdays.map(function (x) {
              return { value: x.net_yi,
                itemStyle: { color: x.net_yi >= 0 ? cssVar("--cau") : cssVar("--pos") } };
            }) }]
        }));
      }
    }).catch(function () { /* 图表脚本失败不影响数值与表格 */ });
  }

  function render() {
    var data = window.ETF_STRUCTURE;
    var body = document.getElementById("etfStructureBody");
    if (!body) return;
    if (!data || !Array.isArray(data.fund_retention)) {
      body.innerHTML = '<div class="note">份额结构未生成：先运行 python -m workbench.pipeline.build_etf_structure</div>';
      return;
    }
    var meta = data.meta || {};
    var stamp = document.getElementById("structDate");
    if (stamp) stamp.textContent = meta.date || "—";
    renderLineage(document.getElementById("structLineage"), data.lineage || {});
    var flowNote = document.getElementById("structFlowNote");
    var fdays = (data.flow || {}).days || [];
    if (flowNote) {
      var lastDay = fdays[fdays.length - 1] || {};
      var partialNote = (lastDay.partial || (lastDay.n_funds != null && lastDay.n_funds < 36))
        ? " 最新一日份额未全齐，先按已发布只数显示，补齐后自动更新。" : "";
      flowNote.textContent = fdays.length
        ? "口径：Σ(当日份额−最近可得份额)×当日收盘（新浪日收盘），份额口径不齐的基金当日跳过（各日口径基金数见柱状图悬停）；近 "
          + fdays.length + " 日合计约 " + num((data.flow || {}).total_yi, 0) +
          " 亿元（净申购 " + num((data.flow || {}).n_pos, 0) + " 天 / 净赎回 "
          + (fdays.length - ((data.flow || {}).n_pos || 0)) + " 天）。" + partialNote
          + "净买卖额≠国家队仓位，公开数据不揭示申赎主体。"
        : "暂无近 21 个完整交易日净买卖合计。";
    }
    renderIndexTable(document.getElementById("structIndexTable"), data.index_total || {});
    renderFundTable(document.getElementById("structFundTable"), data.fund_retention || []);
    var note = document.getElementById("structNote");
    if (note) {
      note.innerHTML = (meta.method ? "<b>口径</b>：" + esc(meta.method) + "<br>" : "") +
        (meta.disclaimer ? "<b>边界</b>：" + esc(meta.disclaimer) : "");
    }
    drawCharts(data);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", render);
  } else {
    render();
  }
})();
