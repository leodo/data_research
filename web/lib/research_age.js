/**
 * 研究校验的“新鲜度”唯一实现：页面按审计日实时算，不依赖构建时的 age 字段。
 * 阈值 30 天：超过后徽章显示“校验过期”，避免把旧审计当当前结论。
 */
(function () {
  "use strict";
  window.RESEARCH_STALE_DAYS = 30;
  window.researchAgeDays = function (asOf, now) {
    if (!asOf) return null;
    var t = Date.parse(String(asOf) + "T00:00:00");
    if (isNaN(t)) return null;
    var n = (now === null || now === undefined) ? Date.now() : now;
    return Math.floor((n - t) / 86400000);
  };
  window.researchIsStale = function (asOf, now) {
    var d = window.researchAgeDays(asOf, now);
    return d !== null && d > window.RESEARCH_STALE_DAYS;
  };
})();
