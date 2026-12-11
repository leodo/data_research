/* web/lib/research/cards.js 的 node:test 单测：别名查询/大小写/标签/过期边界/链接目标。
 * 运行：node --test web/lib（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const RC = require("./cards.js");

// 固定日期：2026-01/02 在北半球/南半球主要时区都没有夏令时切换，天数差可精确断言。
const AS_OF = "2026-01-09";
const DAY_30 = Date.parse("2026-02-08T00:00:00");
const DAY_31 = Date.parse("2026-02-09T00:00:00");
const SAME_DAY = Date.parse("2026-01-09T00:00:00");

const CARDS = {
  schema_version: 1,
  aliases: {below_net: "below_net_ratio", margin_index: "safety_gap"},
  meta: {as_of: AS_OF},
  by_key: {
    below_net_ratio: {
      key: "below_net_ratio", status: "unbalanced", n_eff: 143.9, mde_pp: 3.58, balance: 0.051,
      odds: {as_of: AS_OF, cells: {"20": {h: 20, state: "insufficient"}, "60": {h: 60, state: "weak"}}},
    },
    safety_gap: {key: "safety_gap", status: "testable", odds: {as_of: AS_OF,
      cells: {"20": {h: 20, state: "null"}}}},
    pcr: {key: "pcr", status: "testable", odds: {as_of: AS_OF,
      cells: {"20": {h: 20, state: "verified"}, "60": {h: 60, state: "verified"}}}},
    composite: {key: "composite", status: "unbalanced", n_eff: 71.5, mde_pp: 3.52, balance: 0.304},
  },
};

test("UMD: module.exports 暴露完整 API", () => {
  assert.deepEqual(Object.keys(RC).sort(),
    ["STALE_DAYS", "ageDays", "auditHref", "badgeLabel", "badgeStatusLabel",
      "cellOf", "conditionalInfo", "lookup", "staleOf", "stateLabel", "statusLabel"]);
  assert.equal(RC.STALE_DAYS, 30);
});

test("lookup: 直接 key 与别名都能解析到同一行", () => {
  const byAlias = RC.lookup(CARDS, "below_net");
  assert.equal(byAlias, CARDS.by_key.below_net_ratio);
  assert.equal(RC.lookup(CARDS, "below_net_ratio"), CARDS.by_key.below_net_ratio);
  assert.equal(RC.lookup(CARDS, "margin_index"), CARDS.by_key.safety_gap);
  assert.equal(RC.lookup(CARDS, "composite").status, "unbalanced");
});

test("lookup: 大小写敏感，大写 key 不命中", () => {
  assert.equal(RC.lookup(CARDS, "BELOW_NET"), null);
  assert.equal(RC.lookup(CARDS, "Composite"), null);
});

test("lookup: 缺失数据/空 key/别名指向未注册 key 返回 null", () => {
  assert.equal(RC.lookup(null, "pcr"), null);
  assert.equal(RC.lookup(undefined, "pcr"), null);
  assert.equal(RC.lookup({}, "pcr"), null);
  assert.equal(RC.lookup(CARDS, ""), null);
  assert.equal(RC.lookup(CARDS, null), null);
  assert.equal(RC.lookup({aliases: {ghost: "nope"}, by_key: {}}, "ghost"), null);
});

test("lookup: 不命中原型链（__proto__/constructor）", () => {
  assert.equal(RC.lookup(CARDS, "__proto__"), null);
  assert.equal(RC.lookup(CARDS, "constructor"), null);
  assert.equal(RC.lookup({aliases: {}, by_key: {}}, "toString"), null);
});

test("cellOf: 优先 20 日单元格，缺失时取第一个", () => {
  const cell20 = {"20": {h: 20}, "60": {h: 60}};
  assert.equal(RC.cellOf(cell20), cell20["20"]);
  assert.equal(RC.cellOf({"60": {h: 60}}).h, 60);
  assert.equal(RC.cellOf(null), null);
  assert.equal(RC.cellOf(undefined), null);
  assert.equal(RC.cellOf({}), null);
  // 与原 researchCell 一致：20 日为 null 时不再向后找（首 key 也是 20）
  assert.equal(RC.cellOf({"20": null, "60": {h: 60}}), null);
});

test("stateLabel: 五态短文案", () => {
  assert.equal(RC.stateLabel("verified"), "已验证");
  assert.equal(RC.stateLabel("weak"), "先验");
  assert.equal(RC.stateLabel("null"), "无显著");
  assert.equal(RC.stateLabel("n/a"), "不适用");
  assert.equal(RC.stateLabel("insufficient"), "样本不足");
  assert.equal(RC.stateLabel(undefined), "样本不足");
  assert.equal(RC.stateLabel("VERIFIED"), "样本不足");
});

test("stateLabel: full=true 的长文案", () => {
  assert.equal(RC.stateLabel("weak", true), "先验方向（未达显著）");
  assert.equal(RC.stateLabel("null", true), "无显著证据");
  assert.equal(RC.stateLabel("verified", true), "已验证");
  assert.equal(RC.stateLabel("n/a", true), "不适用");
  assert.equal(RC.stateLabel("insufficient", true), "样本不足");
});

test("statusLabel: 详情段可检验性（含 no_data 降级）", () => {
  assert.equal(RC.statusLabel("testable"), "可检验");
  assert.equal(RC.statusLabel("unbalanced"), "尾部失衡");
  assert.equal(RC.statusLabel("low_power"), "功效不足");
  assert.equal(RC.statusLabel("no_data"), "无数据");
  assert.equal(RC.statusLabel(undefined), "无数据");
});

test("badgeStatusLabel: 徽章口径未知状态降级为功效不足", () => {
  assert.equal(RC.badgeStatusLabel("testable"), "可检验");
  assert.equal(RC.badgeStatusLabel("unbalanced"), "尾部失衡");
  assert.equal(RC.badgeStatusLabel("low_power"), "功效不足");
  assert.equal(RC.badgeStatusLabel("no_data"), "功效不足");
  assert.equal(RC.badgeStatusLabel(undefined), "功效不足");
});

test("badgeLabel(mood): 有赔率组读 20 日单元格状态", () => {
  assert.equal(RC.badgeLabel(CARDS.by_key.pcr), "赔率已验证");
  assert.equal(RC.badgeLabel(CARDS.by_key.below_net_ratio), "赔率样本不足");
  assert.equal(RC.badgeLabel(CARDS.by_key.safety_gap), "赔率无显著");
  assert.equal(RC.badgeLabel({status: "testable", odds: {cells: {"20": {state: "weak"}}}}), "赔率先验");
  assert.equal(RC.badgeLabel({status: "testable", odds: {cells: {"20": {state: "n/a"}}}}), "赔率不适用");
});

test("badgeLabel(mood): 无赔率组读可检验性", () => {
  assert.equal(RC.badgeLabel(CARDS.by_key.composite), "尾部失衡");
  assert.equal(RC.badgeLabel({status: "testable"}), "可检验");
  assert.equal(RC.badgeLabel({status: "unbalanced"}), "尾部失衡");
  assert.equal(RC.badgeLabel({status: "low_power"}), "功效不足");
  assert.equal(RC.badgeLabel({status: "no_data"}), "功效不足");
  assert.equal(RC.badgeLabel(null), "");
});

test("badgeLabel(daily): 日报压平行按 odds_state 出文案", () => {
  const row = (oddsState, status) => ({key: "pcr", status: status, odds_state: oddsState});
  assert.equal(RC.badgeLabel(row("verified"), {mode: "daily"}), "赔率已验证");
  assert.equal(RC.badgeLabel(row("null"), {mode: "daily"}), "赔率无显著");
  assert.equal(RC.badgeLabel(row("weak"), {mode: "daily"}), "赔率样本不足");
  assert.equal(RC.badgeLabel(row("insufficient"), {mode: "daily"}), "赔率样本不足");
  assert.equal(RC.badgeLabel(row(undefined, "testable"), {mode: "daily"}), "可检验");
  assert.equal(RC.badgeLabel(row(undefined, "unbalanced"), {mode: "daily"}), "尾部失衡");
  assert.equal(RC.badgeLabel(row(undefined, "low_power"), {mode: "daily"}), "功效不足");
  assert.equal(RC.badgeLabel(row(null, "no_data"), {mode: "daily"}), "功效不足");
  assert.equal(RC.badgeLabel(null, {mode: "daily"}), "");
});

test("ageDays: 同日 0 天，跨日按自然日向下取整", () => {
  assert.equal(RC.ageDays(AS_OF, SAME_DAY), 0);
  assert.equal(RC.ageDays(AS_OF, DAY_30), 30);
  assert.equal(RC.ageDays(AS_OF, DAY_31), 31);
});

test("ageDays: 未来日期返回负数（不判过期）", () => {
  assert.equal(RC.ageDays("2026-02-09", DAY_30), -1);
  assert.equal(RC.staleOf("2026-02-09", DAY_30), false);
});

test("ageDays: 缺失/非法审计日返回 null", () => {
  for (const v of [null, undefined, "", 0, "not-a-date", "2026-13-01"]) {
    assert.equal(RC.ageDays(v, DAY_30), null, String(v));
  }
});

test("ageDays: 不传 now 时用当前时间（返回数字）", () => {
  const d = RC.ageDays(AS_OF);
  assert.equal(typeof d, "number");
  assert.ok(Number.isFinite(d));
});

test("staleOf: 严格大于 30 天才过期（30 天整不判过期）", () => {
  assert.equal(RC.staleOf(AS_OF, DAY_30), false, "30 天应恰好未过期");
  assert.equal(RC.staleOf(AS_OF, DAY_31), true);
  assert.equal(RC.staleOf(AS_OF, SAME_DAY), false);
  assert.equal(RC.staleOf(null, DAY_31), false);
  assert.equal(RC.staleOf("not-a-date", DAY_31), false);
});

test("staleOf: 阈值可覆盖（测试/未来配置用）", () => {
  assert.equal(RC.staleOf(AS_OF, DAY_30, 7), true);
  assert.equal(RC.staleOf(AS_OF, SAME_DAY, 0), false);
  assert.equal(RC.staleOf(AS_OF, Date.parse("2026-01-10T00:00:00"), 0), true);
  assert.equal(RC.staleOf(AS_OF, DAY_30, null), false);  // null 阈值回退默认 30
});

test("浏览器加载时复用 research_age.js 的过期唯一实现", () => {
  // 以浏览器方式执行 cards.js（无 module => 挂 window.WB.research），
  // 并注入哨兵版 researchAgeDays/researchIsStale，证明 ageDays/staleOf 确实委托全局实现。
  const sandbox = {console};
  sandbox.window = sandbox;
  let ageCalls = 0;
  let staleCalls = 0;
  sandbox.researchAgeDays = () => { ageCalls++; return 7; };
  sandbox.researchIsStale = () => { staleCalls++; return true; };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "cards.js"), "utf8"), sandbox,
    {filename: "cards.js"});
  const browserRC = sandbox.WB.research;
  assert.equal(typeof browserRC.lookup, "function");
  assert.equal(browserRC.ageDays(AS_OF), 7);
  assert.equal(ageCalls, 1);
  assert.equal(browserRC.staleOf(AS_OF), true);
  assert.equal(staleCalls, 1);
  // 显式阈值不调全局 researchIsStale，但 ageDays 仍走唯一实现
  assert.equal(browserRC.staleOf(AS_OF, Date.now(), 5), true);
  assert.equal(staleCalls, 1);
});

test("auditHref: 有赔率组带规范化 key，无赔率组只到 #audit", () => {
  assert.equal(RC.auditHref(CARDS.by_key.pcr), "review.html?k=pcr#audit");
  assert.equal(RC.auditHref(CARDS.by_key.composite), "review.html#audit");
  assert.equal(RC.auditHref({key: "pcr", status: "testable"}), "review.html#audit");
  assert.equal(RC.auditHref(null), "review.html#audit");
  assert.equal(RC.auditHref({odds: {cells: {}}}), "review.html#audit");
});

test("auditHref: 日报压平行用 odds_state 判断并编码 key", () => {
  assert.equal(RC.auditHref({key: "pcr", odds_state: "verified"}),
    "review.html?k=pcr#audit");
  assert.equal(RC.auditHref({key: "a b&c", odds_state: "null"}),
    "review.html?k=a%20b%26c#audit");
  assert.equal(RC.auditHref({key: "pcr", odds_state: null}), "review.html#audit");
});

test("conditionalInfo: 有条件格块返回对象，缺失/非法降级 null", () => {
  const row = {
    key: "part_rate",
    conditional: {spec: "directional_oos_v1", entries: [{l0_key: "margin_participation"}]},
  };
  assert.equal(RC.conditionalInfo(row), row.conditional);
  assert.deepEqual(RC.conditionalInfo(row).entries[0].l0_key, "margin_participation");
  assert.equal(RC.conditionalInfo({key: "x"}), null);
  assert.equal(RC.conditionalInfo(null), null);
  assert.equal(RC.conditionalInfo(undefined), null);
  assert.equal(RC.conditionalInfo({conditional: null}), null);
  assert.equal(RC.conditionalInfo({conditional: "bad"}), null);
  assert.equal(RC.conditionalInfo({conditional: []}), null);
});
