/* 核心格式化/转义（W6 Phase A）：Node 与浏览器共用的唯一实现。
 *
 * 浏览器：window.WB.core；Node：module.exports（供 node:test 直接 require）。
 * 行为与 web/lib/format.js 暴露的全局 esc/escAttr/isNum/fmt/signed/pct 完全一致；
 * 旧页面继续使用全局函数，新代码/新页面统一通过本模块调用（按序加载即可复用）。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) module.exports = factory();
  else {
    root.WB = root.WB || {};
    root.WB.core = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // HTML 文本/属性转义：null/undefined 视为空串，其余一律 String() 后转义五个特殊字符。
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  }
  function escAttr(s) { return esc(s); }

  // 空串/缺失/非数/Infinity 都算「无值」，保证 fmt/signed/pct 一致降级为 —。
  function isNum(v) {
    if (v === null || v === undefined || v === "") return false;
    return isFinite(Number(v));
  }
  function fmt(v, n) {
    if (!isNum(v)) return "—";
    return Number(v).toFixed(n === undefined ? 2 : n);
  }
  function signed(v, n) {
    if (!isNum(v)) return "—";
    var x = Number(v);
    return (x > 0 ? "+" : "") + x.toFixed(n === undefined ? 1 : n);
  }
  function pct(v, n) { return isNum(v) ? fmt(v, n === undefined ? 1 : n) + "%" : "—"; }

  return {esc: esc, escAttr: escAttr, isNum: isNum, fmt: fmt, signed: signed, pct: pct};
});
