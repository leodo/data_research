/* 研究校验（research_cards）查询/标签/过期/跳转目标（W6 Phase A）：唯一实现。
 *
 * 浏览器：window.WB.research；Node：module.exports（供 node:test 直接 require）。
 * 语义对齐原 web/mood.js 的 researchInfo/researchCell/researchStateText/researchBadge
 * 与 web/daily.js 的 dailyResearchBadge；纯函数、不依赖 DOM，缺失数据一律降级为 null/空。
 * 过期判定在浏览器复用 web/lib/research_age.js 的全局唯一实现（页面保证先于本库加载）；
 * Node 单测路径用逐行一致的本地兜底，保证可独立 require。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) module.exports = factory(null);
  else {
    root.WB = root.WB || {};
    root.WB.research = factory(root);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
  "use strict";

  // 与 web/lib/research_age.js 的 RESEARCH_STALE_DAYS 一致（30 天）；仅 Node 兜底/文档用途。
  var STALE_DAYS = 30;
  var hasOwn = Object.prototype.hasOwnProperty;

  // research_cards payload 按 aliases 解析到 by_key 行；未注册/缺数据返回 null。
  // 用 hasOwn 防止 "__proto__"/"constructor" 命中原型链。
  function lookup(cards, key) {
    if (!cards || !key) return null;
    var aliases = cards.aliases || {};
    var canon = hasOwn.call(aliases, key) ? aliases[key] : key;
    var byKey = cards.by_key || {};
    return hasOwn.call(byKey, canon) ? byKey[canon] : null;
  }

  // 取赔率/IC 单元格：优先 20 日，缺失时退化到第一个单元格（与原 researchCell 一致）。
  function cellOf(cells) {
    if (!cells) return null;
    var keys = Object.keys(cells);
    return cells["20"] || (keys.length ? cells[keys[0]] : null) || null;
  }

  // 赔率五态文案；full=true 用于详情段的长文案（与原 researchStateText 一致）。
  function stateLabel(state, full) {
    if (state === "verified") return "已验证";
    if (state === "weak") return full ? "先验方向（未达显著）" : "先验";
    if (state === "null") return full ? "无显著证据" : "无显著";
    if (state === "n/a") return "不适用";
    return "样本不足";
  }

  // 详情段的可检验性文案（含 low_power/no_data，与原 researchSection 一致）。
  function statusLabel(status) {
    if (status === "testable") return "可检验";
    if (status === "unbalanced") return "尾部失衡";
    if (status === "low_power") return "功效不足";
    return "无数据";
  }

  // 徽章的可检验性文案：未知状态按「功效不足」降级（沿用原徽章行为）。
  function badgeStatusLabel(status) {
    if (status === "testable") return "可检验";
    if (status === "unbalanced") return "尾部失衡";
    return "功效不足";
  }

  // 徽章主文案（不含「过期·」前缀，由调用方按 staleOf 拼接）。
  // opts.mode="mood"（默认）：完整 research_cards 行，读 odds.cells 的 20 日单元格；
  // opts.mode="daily"：日报压平行（含 odds_state），用于 daily.js 的校验列。
  function badgeLabel(r, opts) {
    if (!r) return "";
    var mode = (opts && opts.mode) || "mood";
    if (mode === "daily") {
      if (r.odds_state) {
        var ds = r.odds_state === "verified" ? "已验证"
          : (r.odds_state === "null" ? "无显著" : "样本不足");
        return "赔率" + ds;
      }
      return badgeStatusLabel(r.status);
    }
    var c = cellOf((r.odds || {}).cells);
    if (c) return "赔率" + stateLabel(c.state);
    return badgeStatusLabel(r.status);
  }

  // 审计日距今天数：asOf 缺失/非法返回 null。
  // 浏览器复用 research_age.js 的 researchAgeDays（唯一实现）；Node 用同语义兜底。
  function ageDays(asOf, now) {
    if (root && typeof root.researchAgeDays === "function") return root.researchAgeDays(asOf, now);
    if (!asOf) return null;
    var t = Date.parse(String(asOf) + "T00:00:00");
    if (isNaN(t)) return null;
    var n = (now === null || now === undefined) ? Date.now() : now;
    return Math.floor((n - t) / 86400000);
  }

  // 条件格体检块（A2 预登记层级 / D2 存活格 / D8 可复现性）；缺行返回 null。
  // 只读取法：块是样本内体检状态，不是方向信号；未验证 ≠ 反向。
  function conditionalInfo(r) {
    if (!r || typeof r !== "object") return null;
    if (!hasOwn.call(r, "conditional")) return null;
    var c = r.conditional;
    return (c && typeof c === "object" && !Array.isArray(c)) ? c : null;
  }

  // 是否过期：默认阈值复用 research_age.js 的 researchIsStale（严格 >）；显式阈值本地比较。
  function staleOf(asOf, now, staleDays) {
    var custom = staleDays !== null && staleDays !== undefined;
    if (!custom && root && typeof root.researchIsStale === "function") {
      return root.researchIsStale(asOf, now);
    }
    var d = ageDays(asOf, now);
    var limit = custom ? staleDays : STALE_DAYS;
    return d !== null && d > limit;
  }

  // 复盘页研究审计锚点：有赔率组时带 ?k=<canonical>#audit，否则只到 #audit。
  function auditHref(r) {
    if (!r) return "review.html#audit";
    if (!r.odds && !r.odds_state) return "review.html#audit";
    if (!r.key) return "review.html#audit";
    return "review.html?k=" + encodeURIComponent(r.key) + "#audit";
  }

  return {
    STALE_DAYS: STALE_DAYS,
    lookup: lookup,
    cellOf: cellOf,
    conditionalInfo: conditionalInfo,
    stateLabel: stateLabel,
    statusLabel: statusLabel,
    badgeStatusLabel: badgeStatusLabel,
    badgeLabel: badgeLabel,
    ageDays: ageDays,
    staleOf: staleOf,
    auditHref: auditHref
  };
});
