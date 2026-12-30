/* 宽基 ETF 当日一览：读 ../data/etf_day.js（window.ETF_DAY_DATA）。
 * 点击 ETF 打开逐笔累计成交额曲线（etf_tick_modal.js，metric=turnover）。
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function yi(v) { return v == null ? "—" : (v / 1e8).toFixed(2); }          // 元 → 亿元
  function yiSigned(v) { return v == null ? "—" : (v > 0 ? "+" : "") + (v / 1e8).toFixed(2); }
  function yiFen(v) { return v == null ? "—" : (v > 0 ? "+" : "") + (v / 1e8).toFixed(2); } // 份 → 亿份
  function fmtDate(d) {
    if (!d || typeof d !== "string") return "—";
    if (/^\d{8}$/.test(d)) return d.slice(0, 4) + "-" + d.slice(4, 6) + "-" + d.slice(6);
    if (/^\d{4}-\d{2}-\d{2}$/.test(d)) return d;
    return "—";
  }
  function pctCls(p) { return p == null ? "" : (p > 0 ? "up" : p < 0 ? "down" : ""); }

  // 按指数筛选：顺序与 workbench.etf_universe.GROUPS 一致，行 group 字段由构建器写入
  var GROUP_ORDER = ["hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500",
                     "cyb50", "sz100", "zz800", "msci_a50", "sh180", "sh180fin"];
  var GROUP_LABEL = { hs300: "300", sz50: "50", zz500: "500", zz1000: "1000",
                      kcb: "科创50", cyb: "创业板", a500: "A500", cyb50: "创业板50",
                      sz100: "深证100", zz800: "中证800", msci_a50: "MSCI A50",
                      sh180: "上证180", sh180fin: "上证180金融" };
  var etfFilter = "all";  // 跨翻日保留；"all" = 显示全部

  function render() {
    var data = window.ETF_DAY_DATA;
    if (!data || !Array.isArray(data.rows)) {
      var note = document.getElementById("heroNote");
      if (note) note.textContent = "数据未生成：先运行 python -m workbench.pipeline.build_etf_day";
      return;
    }
    var meta = data.meta || {};
    var rows = data.rows;

    // 盘中档（complete=false）或最新日落后于今天（工作日）时，顶部提示数据口径
    var todayD = new Date();
    var todayStr = todayD.getFullYear() + String(todayD.getMonth() + 1).padStart(2, "0") +
      String(todayD.getDate()).padStart(2, "0");
    var isWeekday = todayD.getDay() >= 1 && todayD.getDay() <= 5;
    var dayNote = "";
    if (meta.complete === false) {
      dayNote = "盘中数据：成交额取当日快照截至目前，半小时分箱为盘中分钟 K 口径（已走时段 vs 前 20 日同段平均），收盘与涨跌待收盘表更新后补齐；收盘后 16:10 以通达信分笔重算全天口径。";
    } else if (dayIdx === 0 && isWeekday && String(meta.date || "").replace(/-/g, "") < todayStr) {
      dayNote = "今日（" + fmtDate(todayStr) + "）数据尚未生成，当前显示上一交易日 " + fmtDate(meta.date) + "。";
    }

    // 份额是否已更新到数据日：逐只看 share_date（YYYY-MM-DD）是否等于数据日
    function isShareFresh(r) {
      return !!(r.share_date && String(r.share_date).replace(/-/g, "") === String(r.date || "").replace(/-/g, ""));
    }
    var freshCount = rows.filter(isShareFresh).length;
    var sharePartial = freshCount > 0 && freshCount < rows.length;

    var hd = document.getElementById("heroDate");
    if (hd) hd.textContent = fmtDate(meta.date);
    var top = document.getElementById("topDate");
    if (top) top.textContent = "数据日 " + fmtDate(meta.date);
    var hr = document.getElementById("heroRange");
    if (hr) hr.textContent = "覆盖 " + rows.length + " 只宽基 ETF · " +
      (sharePartial ? "份额部分更新：已更新 " + freshCount + "/" + rows.length + " 只当日份额（其余取最新已公布日）"
        : "份额口径 " + fmtDate(meta.share_date || ""));

    var totalYi = yi(meta.total_turnover);
    // 部分更新时只汇总已更新到数据日的几只，其余仍是最新已公布日口径
    var freshRows = rows.filter(isShareFresh);
    var freshFenSum = freshRows.reduce(function (a, r) { return a + (r.share_change || 0); }, 0);
    var freshYiSum = freshRows.reduce(function (a, r) { return a + (r.share_amount || 0); }, 0);
    var shareYi = freshCount === 0 ? "—" : (sharePartial ? "部分" : (meta.share_change_amount == null ? "—" : yiSigned(meta.share_change_amount)));
    var shareFen = (freshCount === 0 || meta.share_change_shares == null) ? "—" : yiFen(meta.share_change_shares);
    var busiest = meta.busiest_slot || "—";
    var busiestRatio = meta.busiest_ratio == null ? "—" : meta.busiest_ratio.toFixed(2) + "×";
    var busiestYi = meta.busiest_amount == null ? "—" : yi(meta.busiest_amount);
    var hs300Pct = meta.hs300_pct == null ? "—" : (meta.hs300_pct > 0 ? "+" : "") + meta.hs300_pct.toFixed(2) + "%";
    var shareSub;
    if (freshCount === 0) {
      shareSub = "当日份额尚未公布（最新已公布日 " + fmtDate(meta.share_date || "") +
        (meta.share_date_prev ? " vs " + fmtDate(meta.share_date_prev) : "") + "）。";
    } else if (sharePartial) {
      shareSub = "已更新 " + freshCount + "/" + rows.length + " 只当日份额，合计份额变化 " + yiFen(freshFenSum) +
        " 亿份（约 " + yiSigned(freshYiSum) + " 亿元）；其余 " + (rows.length - freshCount) +
        " 只取最新已公布日 " + fmtDate(meta.share_date || "") +
        (meta.share_date_prev ? " vs " + fmtDate(meta.share_date_prev) : "") + "；约合按最新份额日收盘折算。";
    } else {
      shareSub = "份额 " + shareFen + " 亿份（" + fmtDate(meta.share_date || "") +
        (meta.share_date_prev ? " vs " + fmtDate(meta.share_date_prev) : "") +
        "）；约合按最新份额日收盘折算。";
    }

    var sum = document.getElementById("summary");
    if (sum) {
      sum.innerHTML =
        '<div class="box"><div class="k">36 只宽基 ETF 全天成交</div>' +
        '<div class="v">' + totalYi + '<small>亿元</small></div>' +
        '<div class="s">按当日快照 / 通达信分笔合计口径，含 15:05–15:30 盘后定价（归入 14:30–15:00 箱）。</div></div>' +
        '<div class="box"><div class="k">全天最放量半小时</div>' +
        '<div class="v">' + esc(busiest) + '<small>' + busiestYi + ' 亿元</small></div>' +
        '<div class="s">较平时 ' + busiestRatio + '（前 20 个交易日同段平均）。</div></div>' +
        '<div class="box"><div class="k">份额变化（最新公布日 vs 上一公布日）</div>' +
        '<div class="v">' + shareYi + '<small>' + (sharePartial ? "已更新 " + freshCount + "/" + rows.length + " 只当日份额" : "亿元") + '</small></div>' +
        '<div class="s">' + shareSub + '</div></div>' +
        '<div class="box"><div class="k">沪深 300（最新已公布）</div>' +
        '<div class="v ' + pctCls(meta.hs300_pct) + '">' + hs300Pct + '</div>' +
        '<div class="s">截至 ' + fmtDate(meta.hs300_date || "") + '（mood_hs300.csv，T+1 发布，可能滞后一日）。</div></div>';
    }
    var heroNote = document.getElementById("heroNote");
    if (heroNote) {
      heroNote.textContent = (dayNote ? dayNote + " " : "") + (meta.method || "") +
        (meta.caveats && meta.caveats.length ? " " + meta.caveats.join(" ") : "");
    }

    // 按指数筛选：统计各组只数，生成按钮；选中组只显示该组 ETF（汇总卡仍为全部 36 只）
    var counts = {};
    rows.forEach(function (r) { if (r.group) counts[r.group] = (counts[r.group] || 0) + 1; });
    if (etfFilter !== "all" && !counts[etfFilter]) etfFilter = "all";
    var filterEl = document.getElementById("etfFilter");
    if (filterEl) {
      var btns = ['<button type="button" data-filter="all" aria-pressed="' +
        (etfFilter === "all") + '" class="' + (etfFilter === "all" ? "active" : "") +
        '">显示全部 <span class="cnt">' + rows.length + '</span></button>'];
      GROUP_ORDER.forEach(function (g) {
        if (!counts[g]) return;
        btns.push('<button type="button" data-filter="' + g + '" aria-pressed="' +
          (etfFilter === g) + '" class="' + (etfFilter === g ? "active" : "") + '">' +
          esc(GROUP_LABEL[g] || g) + ' <span class="cnt">' + counts[g] + '</span></button>');
      });
      filterEl.innerHTML = btns.join("");
      Array.prototype.forEach.call(filterEl.querySelectorAll("button"), function (b) {
        b.onclick = function () { etfFilter = b.getAttribute("data-filter"); render(); };
      });
    }
    var shown = etfFilter === "all" ? rows : rows.filter(function (r) { return r.group === etfFilter; });
    // 供逐笔弹框「上一只/下一只 ETF」翻页：当前筛选列表（成交额降序），
    // 弹框内只在这份列表里翻页；结构卡/复盘打开时弹框回退到同指数全集。
    window.__ETF_NAV = shown.map(function (r) {
      return { code: r.code, name: r.name, date: r.date };
    });

    var table = document.getElementById("etfTable");
    if (table) {
      var head =
        '<thead><tr>' +
        '<th style="text-align:left">ETF<span class="th-sub">点击打开逐笔累计成交额曲线</span></th>' +
        '<th>涨跌<span class="th-sub">收盘 vs 前日收盘</span></th>' +
        '<th>成交额<span class="th-sub">亿元（当日快照 / 分笔合计）</span></th>' +
        '<th>最放量时段<span class="th-sub">半小时 · 亿元</span></th>' +
        '<th>较平时<span class="th-sub">前 20 日同段平均</span></th>' +
        '<th>份额变化<span class="th-sub">' +
          (freshCount === rows.length && rows.length
            ? fmtDate(meta.share_date || "") + ' vs ' + fmtDate(meta.share_date_prev || "")
            : sharePartial
              ? '已更新 ' + freshCount + '/' + rows.length + ' 只当日份额 · 其余最新已公布日 vs 上一公布日'
              : '最新已公布日 vs 上一公布日') +
        '</span></th>' +
        '<th>约合<span class="th-sub">亿元</span></th>' +
        '<th>规模<span class="th-sub">亿元（最新份额 × 当日收盘）</span></th>' +
        "</tr></thead><tbody>";
      var body = shown.length ? shown.map(function (r) {
        var pct = r.pct == null ? "—" : (r.pct > 0 ? "+" : "") + r.pct.toFixed(2) + "%";
        return "<tr>" +
          '<td><button type="button" class="etf-tick-link" data-etf-code="' + esc(r.code) + '" data-etf-name="' + esc(r.name) + '" data-etf-metric="amount" data-etf-date="' + esc(r.date) + '">' + esc(r.display || (r.name + " · " + r.code)) + "</button></td>" +
          '<td class="' + pctCls(r.pct) + '">' + pct + "</td>" +
          "<td>" + yi(r.turnover) + "</td>" +
          "<td>" + esc(r.busiest_slot || "—") +
            (r.busiest_amount != null ? " · " + yi(r.busiest_amount) + " 亿" : "") + "</td>" +
          '<td class="' + (r.busiest_ratio != null && r.busiest_ratio > 3 ? "ratio-hi" : "") + '">' +
            (r.busiest_ratio == null ? "—" : r.busiest_ratio.toFixed(2) + "×") + "</td>" +
          '<td class="' + (isShareFresh(r) ? pctCls(r.share_change) : "") + '">' + (isShareFresh(r) ? yiFen(r.share_change) : "—") + "</td>" +
          '<td class="' + (isShareFresh(r) ? pctCls(r.share_amount) : "") + '">' + (isShareFresh(r) ? yiSigned(r.share_amount) : "—") + "</td>" +
          "<td>" + yi(r.scale) + "</td></tr>";
      }).join("") : '<tr><td colspan="8" class="muted">该指数暂无数据</td></tr>';
      table.innerHTML = head + body + "</tbody>";
    }

    var mn = document.getElementById("methodNote");
    if (mn) {
      mn.textContent = (dayNote ? dayNote + " " : "") + "方法：" + (meta.method || "") + " 份额口径：" + fmtDate(meta.share_date || "") +
        (meta.share_date_prev ? " vs " + fmtDate(meta.share_date_prev) : "") + "。" +
        (meta.caveats && meta.caveats.length ? " " + meta.caveats.join(" ") : "");
    }
  }

  function syncThemeButton() {
    var t = document.documentElement.getAttribute("data-theme") || "light";
    var b = document.getElementById("themeToggle");
    if (!b) return;
    b.querySelector(".tt-ico").textContent = t === "dark" ? "☀" : "◐";
    b.querySelector(".tt-label").textContent = t === "dark" ? "浅色" : "暗色";
  }

  function bindTheme() {
    var b = document.getElementById("themeToggle");
    if (!b) return;
    b.onclick = function () {
      var t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", t);
      try { localStorage.setItem("fg_theme", t); } catch (e) {}
      syncThemeButton();
    };
    syncThemeButton();
  }

  var dayDates = (window.ETF_DAY_INDEX && Array.isArray(window.ETF_DAY_INDEX.dates))
    ? window.ETF_DAY_INDEX.dates : [];
  var dayIdx = 0, daySeq = 0, dayLoaded = null;

  function updatePager() {
    var p = document.getElementById("etfPrevDay"), n = document.getElementById("etfNextDay");
    if (p) p.disabled = dayIdx >= dayDates.length - 1;  // 前一交易日 = 更早
    if (n) n.disabled = dayIdx <= 0;                    // 后一交易日 = 更新
  }

  function loadDay(i) {
    if (!dayDates.length) { render(); updatePager(); return; }
    dayIdx = Math.max(0, Math.min(i, dayDates.length - 1));
    updatePager();
    var d = dayDates[dayIdx];
    if (dayLoaded === d) { render(); return; }
    var seq = ++daySeq;
    var s = document.createElement("script");
    s.src = "../data/etf_day/" + d + ".js";
    s.onload = function () { if (seq === daySeq) { dayLoaded = d; render(); } };
    s.onerror = function () { if (seq === daySeq) { dayLoaded = d; render(); } };  // 兜底：保留上一份数据
    document.head.appendChild(s);
  }

  function bindPager() {
    var p = document.getElementById("etfPrevDay"), n = document.getElementById("etfNextDay");
    if (p) p.onclick = function () { loadDay(dayIdx + 1); };
    if (n) n.onclick = function () { loadDay(dayIdx - 1); };
    updatePager();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { bindTheme(); bindPager(); loadDay(0); });
  } else {
    bindTheme(); bindPager(); loadDay(0);
  }
})();
