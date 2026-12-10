/* 每日复盘 · 通用渲染原语（W6 Phase B2：从 web/review.js 拆出）
 * 浏览器：window.WB.review.ui；Node：module.exports（供 node:test 直接 require）。
 * 仅依赖 web/lib/core/format.js 的 esc/fmt/signed/pct/isNum，不依赖 DOM 与页面状态。
 * review.js 保留同名局部别名（rvN/rvS/...），旧调用点与语义不变。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory(null, require("../core/format.js"));
  } else {
    root.WB = root.WB || {};
    root.WB.review = root.WB.review || {};
    root.WB.review.ui = factory(root, null);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, core) {
  "use strict";

  var F = core || root;
  var esc = F.esc, fmt = F.fmt, signed = F.signed, pct = F.pct, isNum = F.isNum;

  function rvN(v, n) { return fmt(v, n === undefined ? 2 : n); }
  function rvS(v, n) { return signed(v, n === undefined ? 2 : n); }
  function rvP(v, n) { return pct(v, n === undefined ? 1 : n); }

  function rvPill(text, cls) {
    return '<span class="pill ' + (cls || "mid") + '">' + esc(text || "—") + '</span>';
  }
  // A 股口径：状态偏热=红、状态偏冷=绿（--cau / --pos 随主题切换）
  // v2 起「方向」拆成状态轴与赔率轴，两者互不替代；未验证的赔率显式标灰。
  function rvStancePill(d) {
    if (d === "状态偏热") return rvPill(d, "bull");
    if (d === "状态偏冷") return rvPill(d, "bear");
    return rvPill(d || "中性", "mid");
  }
  function rvOddsPill(d, state) {
    if (state === "verified" || d === "赔率偏有利" || d === "赔率偏差") {
      return rvPill(d || "已验证", d === "赔率偏差" ? "bear" : "bull");
    }
    if (!d) return rvPill("未验证", "mid");
    return rvPill(d, "mid");
  }
  function rvLevelPill(level, hit, always) {
    if (always) return rvPill("长期适用", "info");
    if (level === "warn") return rvPill(hit ? "读法要改" : "未命中", hit ? "warn" : "ok");
    if (level === "info") return rvPill("说明", "info");
    if (level === "error") return rvPill("异常", "warn");
    return rvPill(hit ? "命中" : "正常", hit ? "warn" : "ok");
  }
  function rvStatusPill(text, cls) {
    var m = cls === "triggered" ? "warn" : (cls === "near" ? "info" : "mid");
    return '<span class="pill ' + m + '">' + esc(text || "—") + '</span>';
  }
  function rvKpi(k, v, sub) {
    return '<div class="kpi"><div class="k">' + esc(k) + '</div>' +
      '<div class="v">' + v + '</div><div class="s">' + esc(sub || "") + '</div></div>';
  }
  function rvMini(t, v, sub) {
    return '<div class="mini"><div class="t">' + esc(t) + '</div>' +
      '<div class="v">' + v + '</div><div class="s">' + (sub || "") + '</div></div>';
  }
  function rvWarn(text) {
    return '<div class="warnbox">' + esc(text) + '</div>';
  }
  function rvNote(sec) {
    var h = '<div class="note">';
    if (sec.method) h += '<b>口径</b>：' + esc(sec.method) + '<br>';
    if (sec.disclaimer) h += '<b>边界</b>：' + esc(sec.disclaimer);
    return h + '</div>';
  }
  function rvBar(p) {
    if (!isNum(p)) return "—";
    var w = Math.max(0, Math.min(100, Number(p)));
    return '<div style="min-width:78px"><span>' + rvN(p, 1) + '</span>' +
      '<div class="bar"><i style="width:' + w.toFixed(1) + '%"></i></div></div>';
  }
  function rvTable(head, body, emptyText) {
    var h = '<div class="tables"><table class="d"><thead><tr>';
    head.forEach(function (x) { h += '<th>' + esc(x) + '</th>'; });
    h += '</tr></thead><tbody>';
    if (!body || !body.length) {
      h += '<tr><td colspan="' + head.length + '">' + esc(emptyText || "无数据") + '</td></tr>';
    } else {
      body.forEach(function (r) {
        h += '<tr>';
        r.forEach(function (c) { h += '<td>' + c + '</td>'; });
        h += '</tr>';
      });
    }
    return h + '</tbody></table></div>';
  }
  function rvBullets(items) {
    if (!items || !items.length) return "";
    return '<ul class="narr">' + items.map(function (x) {
      return '<li>' + esc(x) + '</li>';
    }).join("") + '</ul>';
  }
  function rvFoot(sec) { return rvNote(sec); }

  return {
    rvN: rvN, rvS: rvS, rvP: rvP,
    rvPill: rvPill, rvStancePill: rvStancePill, rvOddsPill: rvOddsPill,
    rvLevelPill: rvLevelPill, rvStatusPill: rvStatusPill,
    rvKpi: rvKpi, rvMini: rvMini, rvWarn: rvWarn, rvNote: rvNote,
    rvBar: rvBar, rvTable: rvTable, rvBullets: rvBullets, rvFoot: rvFoot
  };
});
