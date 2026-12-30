/* 每日复盘 · 图表与位置尺（W6 Phase B2：从 web/review.js 拆出）
 * 浏览器：window.WB.review.charts；Node：module.exports（供 node:test 直接 require）。
 * 依赖：web/lib/core/format.js（esc/isNum）、web/lib/ui.js 的全局 cssVar（浏览器）、
 *       web/lib/chart.js 的 newChartRegistry、web/lib/review/ui.js（rvN/rvS）。
 * 图表实例登记：review.js 用 setRegistry(newChartRegistry()) 注入页面级 registry；
 * 未注入时按需惰性创建，保证 rvCharts/rvInitChart 与拆分前行为一致。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory(null, require("../core/format.js"), require("./ui.js"));
  } else {
    root.WB = root.WB || {};
    root.WB.review = root.WB.review || {};
    root.WB.review.charts = factory(root, null, root.WB.review.ui);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, core, ui) {
  "use strict";

  var F = core || root;
  var esc = F.esc, isNum = F.isNum;
  var rvN = ui.rvN, rvS = ui.rvS;

  var registry = null;
  function setRegistry(r) { registry = r || null; return registry; }
  function getRegistry() {
    if (!registry && typeof newChartRegistry === "function") registry = newChartRegistry();
    return registry;
  }
  // 与页面共享的 CSS 变量取值实现（web/lib/ui.js 全局 cssVar）；不可用时降级空串。
  function cssVar(name) {
    return (root && typeof root.cssVar === "function") ? root.cssVar(name) : "";
  }

  function rvAxisStyle() {
    return {
      axisLabel: { color: cssVar("--chart-axis-label"), fontSize: 10 },
      axisLine: { lineStyle: { color: cssVar("--chart-axis-line") } },
      splitLine: { lineStyle: { color: cssVar("--chart-split") } },
      nameTextStyle: { color: cssVar("--chart-axis-label"), fontSize: 10 }
    };
  }
  function rvBaseOption() {
    return {
      animation: false,
      textStyle: { color: cssVar("--text-2") },
      tooltip: {
        backgroundColor: cssVar("--chart-tip-bg"),
        borderColor: cssVar("--chart-tip-bd"),
        textStyle: { color: cssVar("--chart-tip-fg"), fontSize: 11 }
      },
      legend: { top: 2, right: 8, textStyle: { color: cssVar("--chart-legend"), fontSize: 11 } }
    };
  }
  function rvInitChart(id, option) {
    var el = document.getElementById(id);
    var charts = getRegistry();
    if (!el || !el.clientWidth || !window.echarts || !charts) return;
    var ch = echarts.init(el);
    charts.push(ch);
    ch.setOption(option);
  }

  function rvCharts(data) {
    var charts = getRegistry();
    if (!window.echarts || !charts) return;
    charts.clear();
    var sec = data.sections || {};
    var base = rvBaseOption(), ax = rvAxisStyle();

    // 1) 两轴证据表分组分布（偏热=红 / 偏冷=绿，A 股口径）
    var ev = sec.evidence || {}, groups = ev.groups || [];
    if (groups.length) {
      var o1 = Object.assign({}, base, {
        grid: { left: 46, right: 16, top: 34, bottom: 42 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
        legend: Object.assign({}, base.legend, { data: ["状态偏热", "状态偏冷", "中性"] }),
        xAxis: Object.assign({ type: "category", data: groups.map(function (g) { return g.group; }),
          axisLabel: { color: ax.axisLabel.color, fontSize: 10, interval: 0, rotate: groups.length > 6 ? 24 : 0 },
          axisLine: ax.axisLine }, {}),
        yAxis: Object.assign({ type: "value", name: "序列数" }, ax),
        series: [
          { name: "状态偏热", type: "bar", stack: "证据", data: groups.map(function (g) { return g.hot; }),
            itemStyle: { color: cssVar("--cau") } },
          { name: "状态偏冷", type: "bar", stack: "证据", data: groups.map(function (g) { return g.cold; }),
            itemStyle: { color: cssVar("--pos") } },
          { name: "中性", type: "bar", stack: "证据", data: groups.map(function (g) { return g.neutral; }),
            itemStyle: { color: cssVar("--text-3"), opacity: 0.45 } }
        ]
      });
      rvInitChart("chart-rv-evidence", o1);
    }

    // 2) Brier 校准：预测概率 vs 实际频率
    var cal = (sec.scorecard || {}).calibration || {}, bins = cal.bins || [];
    if (bins.length) {
      var o2 = Object.assign({}, base, {
        grid: { left: 46, right: 16, top: 34, bottom: 34 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
        legend: Object.assign({}, base.legend, { data: ["平均预测概率", "实际发生频率"] }),
        xAxis: { type: "category", data: bins.map(function (b) {
          return rvN(b.lo, 1) + "–" + rvN(b.hi, 1);
        }), axisLabel: ax.axisLabel, axisLine: ax.axisLine },
        yAxis: Object.assign({ type: "value", name: "概率", max: 1, axisLabel: {
          color: ax.axisLabel.color, fontSize: 10,
          formatter: function (v) { return rvN(v * 100, 0) + "%"; }
        }, splitLine: ax.splitLine }, {}),
        series: [
          { name: "平均预测概率", type: "bar", data: bins.map(function (b) { return b.mean_p; }),
            itemStyle: { color: cssVar("--brand") } },
          { name: "实际发生频率", type: "bar", data: bins.map(function (b) { return b.freq; }),
            itemStyle: { color: cssVar("--neu"), opacity: 0.8 } }
        ]
      });
      rvInitChart("chart-rv-calib", o2);
    }

    // 3b) 宽基 ETF 份额：按指数分组，各组独立折线、不堆叠（单位亿份，非资金额）。
    //     不堆叠：图例开关只影响显隐，不会把别的组累加进某组曲线的值。
    //     2026-12-20 前这里是 stack:"share" 面积图，开/关图例会改变 A500 等顶边形状，误导读数。
    var es = sec.etf_share || {}, stackRows = es.stack || [];
    if (stackRows.length) {
      var gkeys = ["hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500"];
      var gname = {hs300: "沪深300", sz50: "上证50", zz500: "中证500", zz1000: "中证1000",
        kcb: "科创50", cyb: "创业板", a500: "A500"};
      var palette = [cssVar("--brand"), cssVar("--neu"), cssVar("--pos"), cssVar("--cau"),
        cssVar("--brand-deep"), cssVar("--text-3"), cssVar("--text-2")];
      var esseries = gkeys.map(function (g, i) {
        return { name: gname[g], type: "line", symbol: "none",
          connectNulls: false, lineStyle: { width: 1.5, color: palette[i % palette.length] },
          itemStyle: { color: palette[i % palette.length] },
          data: stackRows.map(function (x) { return isNum(x[g]) ? x[g] : null; }) };
      });
      var o5 = Object.assign({}, base, {
        grid: { left: 58, right: 18, top: 34, bottom: 46 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis",
          valueFormatter: function (v) { return rvN(v, 1) + " 亿份"; } }),
        legend: Object.assign({}, base.legend, { data: gkeys.map(function (g) { return gname[g]; }) }),
        xAxis: Object.assign({ type: "category", boundaryGap: false,
          data: stackRows.map(function (x) { return x.date; }),
          axisLabel: ax.axisLabel, axisLine: ax.axisLine }, {}),
        yAxis: Object.assign({ type: "value", name: "亿份", scale: false }, ax),
        series: esseries
      });
      rvInitChart("chart-rv-etf-share", o5);
    }

    // 3c) 宽基 ETF 每日净买卖合计柱状图（亿元）：红=净申购 / 绿=净赎回，A股口径
    var fdays = (es.flow || {}).days || [];
    if (fdays.length) {
      var o6 = Object.assign({}, base, {
        grid: { left: 52, right: 16, top: 30, bottom: 40 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis",
          axisPointer: { type: "shadow" },
          formatter: function (ps) {
            var p = ps && ps[0];
            if (!p) return "";
            var d = fdays[p.dataIndex] || {};
            var partial = d.partial || (d.n_funds != null && d.n_funds < 36);
            return esc(String(d.date || "")) + "<br>净买卖 " + rvN(d.net_yi, 1)
              + " 亿元（" + esc(d.n_funds == null ? "—" : String(d.n_funds)) + "/36 只口径"
              + (partial ? "，份额未全齐，待补采完整" : "") + "）";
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
      });
      rvInitChart("chart-rv-etf-flow", o6);
    }

    // 3) 升贴水期限结构：x = 剩余自然日，y = 年化 bp（同口径不混用）
    var bs = sec.basis || {}, prows = bs.rows || [];
    if (prows.length) {
      var palette = [cssVar("--brand"), cssVar("--neu"), cssVar("--pos"), cssVar("--text-3")];
      var series = prows.map(function (p, i) {
        var pts = (p.contracts || []).map(function (c) {
          var v = (c.basis_kind === "spot") ? c.annual_bp : c.calendar_annual;
          return [c.days, (v === null || v === undefined) ? null : v];
        }).filter(function (x) { return x[1] !== null; });
        var kindText = p.kind === "spot" ? "现货" : (p.kind === "mixed" ? "混合口径" : "跨期");
        return { name: p.product + "（" + kindText + "）",
          type: "line", data: pts, connectNulls: true, symbolSize: 6,
          lineStyle: { width: 2, color: palette[i % palette.length] },
          itemStyle: { color: palette[i % palette.length] } };
      });
      var o3 = Object.assign({}, base, {
        grid: { left: 60, right: 18, top: 34, bottom: 40 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "item",
          formatter: function (p) { return p.seriesName + "<br>剩余 " + p.value[0] + " 天 · 年化 " + rvN(p.value[1], 1) + " bp"; } }),
        legend: Object.assign({}, base.legend, { data: series.map(function (s) { return s.name; }) }),
        xAxis: Object.assign({ type: "value", name: "剩余自然日", nameLocation: "middle", nameGap: 26 }, ax),
        yAxis: Object.assign({ type: "value", name: "年化 bp" }, ax),
        series: series
      });
      rvInitChart("chart-rv-basis", o3);
    }
  }

  // 区间尺：横轴是**分位**（0=历史最低，100=历史最高），红点是今天的分位。
  // 三处刻度 10/50/90 与标签同位置；标签写该分位对应的数值。
  // 不用「数值轴 p10→p90」的原因：读者会把它当分位轴，中位落在 33% 就像画错了；
  // 且极值卡片的今日标记会被钉在边缘，十张卡看起来一模一样。
  function rvScale(c) {
    var s = c.scale || {}, t = c.scale_txt || {};
    if (!isNum(c.pct) || c.verdict === "水平含趋势") return "";
    var p = Math.max(1, Math.min(99, c.pct));
    var h = '<div style="margin:8px 0 2px;padding:0 28px">' +
      '<div style="position:relative;height:10px;border-radius:5px;background:rgba(128,128,128,.14)">';
    [10, 50, 90].forEach(function (x) {
      h += '<span style="position:absolute;top:-2px;left:' + x + '%;width:1px;height:14px;' +
        'background:rgba(0,0,0,.22)"></span>';
    });
    h += '<span style="position:absolute;top:-3px;left:' + p + '%;width:12px;height:12px;' +
      'border-radius:50%;background:#e8633a;transform:translateX(-50%);' +
      'box-shadow:0 0 0 2px #fff"></span>';
    h += '</div><div style="position:relative;height:15px;font-size:11px;opacity:.65;margin-top:5px">' +
      '<span style="position:absolute;left:10%;transform:translateX(-50%);white-space:nowrap">' +
      '10% 位 ' + esc(t.p10 || "") + '</span>' +
      '<span style="position:absolute;left:50%;transform:translateX(-50%);white-space:nowrap">' +
      '中位 ' + esc(t.p50 || "") + '</span>' +
      '<span style="position:absolute;left:90%;transform:translateX(-50%);white-space:nowrap">' +
      '90% 位 ' + esc(t.p90 || "") + '</span></div></div>';
    return h;
  }

  // 5/20/60 日三档前瞻：固定量程（±2% 满格），0.00% 不画柱，超过满格加箭头
  function rvHorizonBars(c) {
    var f = c.fwd || {}, rows = [], FULL = 3.0;
    [5, 20, 60].forEach(function (k) {
      var d = f[String(k)];
      if (d && isNum(d.med) && isNum(d.down)) rows.push([k, d]);
    });
    if (!rows.length) return "";
    var h = '<div style="margin:8px 0 2px">' +
      '<div style="font-size:10px;opacity:.45;text-align:right;margin-bottom:2px">' +
      '固定标尺：满格 ±' + FULL + '%，超过加 ›</div>';
    rows.forEach(function (r) {
      var k = r[0], d = r[1], abs = Math.abs(d.med);
      var pos = d.med >= 0, color = pos ? "#e8633a" : "#2aa876";
      var over = abs > FULL;
      var w = Math.min(50, abs / FULL * 50);
      h += '<div style="display:flex;align-items:center;font-size:12px;margin:3px 0">' +
        '<span style="width:42px;opacity:.7">' + k + ' 日</span>' +
        '<span style="width:58px;text-align:right;color:' + color + ';font-weight:600">' +
        esc(rvS(d.med, 2)) + '%</span>' +
        '<span style="position:relative;flex:1;height:12px;margin:0 8px;' +
        'background:rgba(128,128,128,.12);border-radius:6px">' +
        '<span style="position:absolute;left:50%;top:0;width:1px;height:12px;' +
        'background:rgba(128,128,128,.55)"></span>' +
        (w > 0.2
          ? (pos
            ? '<span style="position:absolute;left:50%;top:2px;height:8px;width:' + w +
              '%;background:' + color + ';border-radius:0 4px 4px 0"></span>'
            : '<span style="position:absolute;right:50%;top:2px;height:8px;width:' + w +
              '%;background:' + color + ';border-radius:4px 0 0 4px"></span>')
          : '') +
        (over ? '<span style="position:absolute;' + (pos ? 'right:-13px' : 'left:-13px') +
          ';top:-2px;color:' + color + ';font-size:13px;line-height:14px">' +
          (pos ? '›' : '‹') + '</span>' : '') +
        '</span>' +
        '<span style="width:62px;text-align:right;opacity:.6">下跌 ' +
        esc(rvN(d.down, 0)) + '%</span></div>';
    });
    return h + '</div>';
  }

  return {
    rvAxisStyle: rvAxisStyle, rvBaseOption: rvBaseOption,
    rvInitChart: rvInitChart, rvCharts: rvCharts,
    rvScale: rvScale, rvHorizonBars: rvHorizonBars,
    setRegistry: setRegistry
  };
});
