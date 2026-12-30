/* ETF 逐笔净买入弹窗：点击复盘「逐只留存比」代码/名称打开。
 * 服务端按 seq 增量（首次回填全天、再开只补缺失段、关闭后心跳 TTL 定格）；
 * 前端未就绪时 1 秒轮询，ready 后 10 秒轮询。口径：B 加、S 减、M 不计。
 * 默认看最新交易日（腾讯实时）；日期选择 / 前后翻页走通达信历史分笔（静态，分钟精度）。
 */
(function () {
  "use strict";

  var current = null;  // {code, name, metric, timer, chart, lastPayload, viewDate, liveDate}

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(v, metric) {
    if (v == null || !isFinite(v)) return "—";
    if (metric === "turnover") return (v / 10000).toFixed(1) + " 万元";
    var sign = v > 0 ? "+" : "";
    if (metric === "amount") return sign + (v / 10000).toFixed(1) + " 万元";
    return sign + v.toLocaleString("en-US") + " 手";
  }
  function fmtDate(d) {
    if (!d || !/^\d{8}$/.test(d)) return "—";
    return d.slice(0, 4) + "-" + d.slice(4, 6) + "-" + d.slice(6);
  }

  function close() {
    if (!current) return;
    if (current.timer) clearTimeout(current.timer);
    if (current.chart) { try { current.chart.dispose(); } catch (e) {} }
    var el = document.getElementById("etfTickModal");
    if (el) el.remove();
    current = null;
  }

  function setLoading(text) {
    var el = document.getElementById("etfTickLoading");
    if (!el) return;
    el.style.display = "flex";
    if (text) {
      var t = document.getElementById("etfTickLoadingText");
      if (t) t.textContent = text;
    }
  }
  function hideLoading() {
    var el = document.getElementById("etfTickLoading");
    if (el) el.style.display = "none";
  }

  function buildModal(code, name, metric, date) {
    close();
    metric = (metric === "hand" || metric === "amount" || metric === "turnover") ? metric : "amount";
    var overlay = document.createElement("div");
    overlay.id = "etfTickModal";
    overlay.className = "etf-tick-overlay";
    overlay.innerHTML =
      '<div class="etf-tick-dialog" role="dialog" aria-label="逐笔净买入曲线">' +
      '<div class="etf-tick-head"><b id="etfTickTitle"></b>' +
      '<span id="etfTickMeta" class="etf-tick-meta"></span>' +
      '<span class="etf-tick-tools">' +
      '<button type="button" id="etfTickPrev">‹ 前一交易日</button>' +
      '<input type="date" id="etfTickDate" aria-label="选择日期">' +
      '<button type="button" id="etfTickNext">后一交易日 ›</button>' +
      '<button type="button" id="etfTickPrevEtf">‹ 上一ETF</button>' +
      '<span id="etfTickNavPos" class="etf-tick-nav-pos"></span>' +
      '<button type="button" id="etfTickNextEtf">下一ETF ›</button>' +
      '<button type="button" data-metric="amount" class="etf-tick-metric">净买入·金额</button>' +
      '<button type="button" data-metric="hand" class="etf-tick-metric">净买入·手数</button>' +
      '<button type="button" data-metric="turnover" class="etf-tick-metric">累计成交额</button>' +
      '<button type="button" id="etfTickClose">关闭</button>' +
      '</span></div>' +
      '<div id="etfTickSummary" class="etf-tick-summary">加载中…</div>' +
      '<div class="etf-tick-chart-wrap">' +
      '<div id="etfTickChart" style="height:360px;width:100%"></div>' +
      '<div id="etfTickLoading" class="etf-tick-loading">' +
      '<div class="etf-tick-loadbar"><i></i></div>' +
      '<div id="etfTickLoadingText" class="etf-tick-loading-text">加载中…</div>' +
      '</div></div>' +
      '<div class="etf-tick-note">最新交易日：腾讯 getMingxiV2 分笔（约 3 秒一笔合并），首次打开回填全天、再打开只补缺失段；' +
      '净买入 B 加、S 减、M（中性盘）不计；累计成交额为 B+S+M 全部成交金额之和；' +
      '历史日期：通达信行情服务器分笔（分钟精度，B 加、S 减、M（中性盘）不计）；关闭弹窗后服务端停轮询，last_seq 定格。</div>' +
      '</div>';
    document.body.appendChild(overlay);
    current = { code: code, name: name, metric: metric, timer: null, chart: null,
                lastPayload: null,
                viewDate: /^\d{8}$/.test(date || "") ? date : null, liveDate: null };
    var navList = navListFor(code);
    var navIdx = -1;
    for (var ni = 0; ni < navList.length; ni++) {
      if (navList[ni].code === code) { navIdx = ni; break; }
    }
    current.nav = { list: navList, idx: navIdx >= 0 ? navIdx : 0 };
    updateNav();
    overlay.querySelectorAll(".etf-tick-metric").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-metric") === metric);
    });
    document.getElementById("etfTickTitle").textContent =
      name + "（" + code + "）· " + (metric === "turnover" ? "累计成交额" : "逐笔净买入");
    overlay.addEventListener("click", function (e) {
      if (e.target === overlay) close();
      if (e.target.id === "etfTickClose") close();
      if (e.target.id === "etfTickPrev") { gotoDate(current.lastPayload && current.lastPayload.prev_date); return; }
      if (e.target.id === "etfTickNext") { gotoDate(current.lastPayload && current.lastPayload.next_date); return; }
      if (e.target.id === "etfTickPrevEtf") { gotoEtf(-1); return; }
      if (e.target.id === "etfTickNextEtf") { gotoEtf(1); return; }
      var mb = e.target.closest && e.target.closest(".etf-tick-metric");
      if (mb && current) {
        current.metric = mb.getAttribute("data-metric");
        overlay.querySelectorAll(".etf-tick-metric").forEach(function (b) {
          b.classList.toggle("on", b.getAttribute("data-metric") === current.metric);
        });
        document.getElementById("etfTickTitle").textContent =
          current.name + "（" + current.code + "）· " + (current.metric === "turnover" ? "累计成交额" : "逐笔净买入");
        if (current.lastPayload) {
          current.catchingUp = (current.lastPayload.status === "backfilling");
          renderMeta(current.lastPayload); draw(current.lastPayload);
        }
      }
    });
    var dateInput = document.getElementById("etfTickDate");
    if (dateInput) {
      dateInput.addEventListener("change", function () {
        if (!current || !dateInput.value) return;
        gotoDate(dateInput.value.replace(/-/g, ""));
      });
    }
    document.addEventListener("keydown", function escClose(e) {
      if (e.key === "Escape" && current) { close(); document.removeEventListener("keydown", escClose); }
    });
    poll();
  }

  // 翻页范围：优先当日表当前筛选列表（window.__ETF_NAV，成交额降序）；
  // 不在其中（如结构卡打开）则回退到当日数据同指数全集；都没有则只此一只。
  function navListFor(code) {
    var reg = window.__ETF_NAV;
    if (Array.isArray(reg) && reg.length) {
      for (var i = 0; i < reg.length; i++) {
        if (reg[i] && reg[i].code === code) return reg;
      }
    }
    var data = window.ETF_DAY_DATA;
    if (data && Array.isArray(data.rows)) {
      var self = null;
      data.rows.forEach(function (r) { if (r.code === code) self = r; });
      if (self) {
        var pool = self.group
          ? data.rows.filter(function (r) { return r.group === self.group; })
          : data.rows;
        return pool.map(function (r) {
          return { code: r.code, name: r.name, date: r.date };
        });
      }
    }
    return [{ code: code, name: "", date: "" }];
  }

  function updateNav() {
    var prev = document.getElementById("etfTickPrevEtf");
    var next = document.getElementById("etfTickNextEtf");
    var pos = document.getElementById("etfTickNavPos");
    if (!current || !current.nav) return;
    var list = current.nav.list, idx = current.nav.idx;
    if (prev) prev.disabled = idx <= 0;
    if (next) next.disabled = idx >= list.length - 1;
    if (pos) pos.textContent = list.length > 1 ? ("同指数 " + (idx + 1) + "/" + list.length) : "";
  }

  function gotoEtf(delta) {
    if (!current || !current.nav) return;
    var idx = current.nav.idx + delta;
    if (idx < 0 || idx >= current.nav.list.length) return;
    var entry = current.nav.list[idx];
    buildModal(entry.code, entry.name || entry.code, current.metric,
               current.viewDate || entry.date);
  }

  function gotoDate(d) {
    if (!current || !d || !/^\d{8}$/.test(d)) return;
    current.viewDate = (d === current.liveDate) ? null : d;  // 选到最新日 → 回实时
    if (current.timer) clearTimeout(current.timer);
    setLoading("加载中…");
    poll();
  }

  function schedule(ms) {
    if (!current) return;
    if (current.timer) clearTimeout(current.timer);
    current.timer = setTimeout(poll, ms);
  }

  function poll() {
    if (!current) return;
    var code = current.code;
    var url = "/api/etf_tick/state?code=" + encodeURIComponent(code) + "&metric=" + current.metric;
    if (current.viewDate) url += "&date=" + current.viewDate;
    fetch(url, { cache: "no-store" })
      .then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      })
      .then(function (d) {
        if (!current || current.code !== code) return;
        current.lastPayload = d;
        if (!current.viewDate && d.date) current.liveDate = d.date;
        var di = document.getElementById("etfTickDate");
        if (di && d.date && /^\d{8}$/.test(d.date)) {
          di.value = d.date.slice(0, 4) + "-" + d.date.slice(4, 6) + "-" + d.date.slice(6);
        }
        renderMeta(d);
        if (d.ok && d.points && d.points.length) {
          // 有半天缓存也要给补齐反馈：补段进行中遮罩不隐藏、显示已收笔数
          current.catchingUp = (d.status === "backfilling");
          draw(d);
          if (current.catchingUp) setLoading("补齐中…已收 " + (d.n || 0) + " 笔");
          else hideLoading();
        }
        else if (d.ok) setLoading(d.status === "backfilling"
          ? "回填中…已收 " + (d.n || 0) + " 笔"
          : (d.history && !d.n ? "当日暂无分笔数据（历史源未返回）" : "加载中…"));
        else setLoading("加载失败：" + (d.error || "无数据"));
        if (d.history) return;  // 历史日静态，不轮询
        schedule(d.ok && d.status === "ready" ? 10000 : 1000);
      })
      .catch(function () {
        if (!current) return;
        var sum = document.getElementById("etfTickSummary");
        if (sum) sum.textContent = "请求失败，1 秒后重试…";
        setLoading("请求失败，1 秒后重试…");
        schedule(1000);
      });
  }

  function renderMeta(d) {
    var meta = document.getElementById("etfTickMeta");
    var sum = document.getElementById("etfTickSummary");
    if (!meta || !sum) return;
    var prev = document.getElementById("etfTickPrev");
    var next = document.getElementById("etfTickNext");
    if (prev) prev.disabled = !d.ok || !d.prev_date;
    if (next) next.disabled = !d.ok || !d.next_date;
    if (!d.ok) { meta.textContent = ""; sum.textContent = d.error || "无数据"; return; }
    meta.textContent = fmtDate(d.date) + " · " + (d.n || 0) + " 笔 · 截至 " + (d.last_time || "—");
    var metric = current ? current.metric : "amount";
    var fin = metric === "amount" ? d.final_amount : (metric === "turnover" ? d.final_turnover : d.final_hand);
    var hi = metric === "amount" ? d.hi_amount : (metric === "turnover" ? null : d.hi_hand);
    var lo = metric === "amount" ? d.lo_amount : (metric === "turnover" ? null : d.lo_hand);
    var status = d.history ? "历史（通达信）" : (d.status === "ready" ? "实时" : (d.status === "error" ? "采集异常" : "回填中…"));
    sum.innerHTML = "状态：" + esc(status) +
      (d.err ? "（" + esc(d.err) + "）" : "") +
      " · " + (metric === "turnover" ? "累计成交额" : "净买入") + " <b>" + esc(fmt(fin, metric)) + "</b>" +
      (hi ? " · 最高 " + esc(fmt(hi[0], metric)) + "（" + esc(hi[1]) + "）" : "") +
      (lo ? " · 最低 " + esc(fmt(lo[0], metric)) + "（" + esc(lo[1]) + "）" : "");
  }

  function draw(d) {
    var el = document.getElementById("etfTickChart");
    if (!el || !current) return;
    var idx = current.metric === "amount" ? 2 : (current.metric === "turnover" ? 3 : 1);
    // 横轴用“交易分钟”坐标：09:15–11:30 映射 0–135，13:00 起接续（135+），
    // 午休段折掉不占宽。横轴固定全天窗口 09:15–15:30（0–285），
    // 不随首末数据点收窄：未到时段右侧留空，曲线随轮询向右生长。
    function toMin(t) {
      var parts = String(t || "").split(":");
      if (parts.length < 2) return null;
      var m = (parseInt(parts[0], 10) || 0) * 60 + (parseInt(parts[1], 10) || 0);
      if (parts.length > 2) m += (parseInt(parts[2], 10) || 0) / 60;
      return m;
    }
    function toTradeMin(m) {
      if (m == null) return null;
      if (m <= 690) return m - 555;              // 09:15–11:30 → 0–135
      if (m >= 780) return 135 + (m - 780);      // 13:00 起接续
      return 135;                                // 午休段（无数据）夹到边界
    }
    function fmtTrade(v) {
      var t = v <= 135 ? 555 + v : 780 + (v - 135);
      var m = Math.round(v);
      var mm = Math.round(t);
      return String(Math.floor(mm / 60)).padStart(2, "0") + ":" + String(mm % 60).padStart(2, "0");
    }
    var data = d.points.map(function (p) { return [toTradeMin(toMin(p[0])), p[idx]]; })
      .filter(function (p) { return p[0] != null; });
    // 成交量柱：按分钟聚合每笔手数（第 5 列），与折线同图、右轴
    var volByMin = {};
    d.points.forEach(function (p) {
      var tm = toTradeMin(toMin(p[0]));
      if (tm == null || !p[4]) return;
      var k = Math.floor(tm);
      volByMin[k] = (volByMin[k] || 0) + p[4];
    });
    var volData = Object.keys(volByMin).map(Number).sort(function (a, b) { return a - b; })
      .map(function (k) { return [k, volByMin[k]]; });
    var unit = current.metric === "hand" ? "手" : "万元";
    function axisFmt(v) { return current.metric === "hand" ? v.toLocaleString("en-US") : (v / 10000).toFixed(0); }
    function volFmt(v) { return v.toLocaleString("en-US"); }
    var xMin = 0;    // 09:15
    var xMax = 285;  // 15:30（含盘后定价），全天固定窗口
    function ensureDraw() {
      if (!current || !document.getElementById("etfTickChart")) return;
      if (!window.echarts) return;
      if (!current.chart) current.chart = echarts.init(el);
      current.chart.setOption({
        animation: false,
        grid: { left: 56, right: 56, top: 24, bottom: 42 },
        tooltip: { trigger: "axis",
                   formatter: function (params) {
                     var t = fmtTrade(params[0] && params[0].value && params[0].value[0]);
                     var s = "<b>" + t + "</b>";
                     params.forEach(function (p) {
                       s += "<br/>" + p.marker + " " + p.seriesName + "：<b>" +
                         (p.seriesIndex === 1 ? volFmt(p.value[1]) + " 手" : fmt(p.value[1], current.metric)) + "</b>";
                     });
                     return s;
                   },
                   axisPointer: { label: { formatter: function (p) { return fmtTrade(p.value); } } } },
        xAxis: { type: "value", min: xMin, max: xMax, interval: 15,
                  axisLabel: { fontSize: 10, hideOverlap: true, formatter: fmtTrade },
                  axisPointer: { label: { formatter: function (p) { return fmtTrade(p.value); } } } },
        yAxis: [
          { type: "value", name: (current.metric === "turnover" ? "累计成交额" : "累计净买入") + "（" + unit + "）",
            axisLabel: { formatter: axisFmt, fontSize: 10 } },
          { type: "value", position: "right", name: "成交量（手）",
            axisLabel: { formatter: volFmt, fontSize: 10 }, splitLine: { show: false } }
        ],
        series: [
          { name: current.metric === "turnover" ? "累计成交额" : "累计净买入", type: "line", data: data,
            yAxisIndex: 0, z: 3,
            showSymbol: false, lineStyle: { width: 1.4 } },
          { name: "成交量", type: "bar", data: volData,
            yAxisIndex: 1, z: 1, barWidth: 2,
            itemStyle: { color: "#6ea8d8", opacity: 0.55 } }
        ]
      }, true);
      if (current.catchingUp) {
        setLoading("补齐中…已收 " + ((current.lastPayload && current.lastPayload.n) || 0) + " 笔");
      } else {
        hideLoading();
      }
    }
    if (window.echarts) { ensureDraw(); return; }
    if (window.WB && window.WB.lazyECharts) {
      window.WB.lazyECharts.ensure().then(ensureDraw).catch(function () {
        var sum = document.getElementById("etfTickSummary");
        if (sum) sum.textContent = "图表脚本加载失败，请刷新重试";
        setLoading("图表脚本加载失败，请刷新重试");
      });
    }
  }

  document.addEventListener("click", function (e) {
    var t = e.target.closest && e.target.closest("[data-etf-code]");
    if (!t) return;
    e.preventDefault();
    buildModal(t.getAttribute("data-etf-code"), t.getAttribute("data-etf-name") || t.getAttribute("data-etf-code"),
               t.getAttribute("data-etf-metric"), t.getAttribute("data-etf-date"));
  });
})();
