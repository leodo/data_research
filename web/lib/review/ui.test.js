/* web/lib/review/ui.js 的 node:test 单测：原语边界 / 转义 / 两轴 pill 分支。
 * 运行：node --test web/lib/review（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const ui = require("./ui.js");

const NAMES = ["rvN", "rvS", "rvP", "rvPill", "rvStancePill", "rvOddsPill", "rvLevelPill",
  "rvStatusPill", "rvKpi", "rvMini", "rvWarn", "rvNote", "rvBar", "rvTable", "rvBullets", "rvFoot"];

test("UMD: 暴露 16 个渲染原语", () => {
  assert.deepEqual(Object.keys(ui).sort(), NAMES.slice().sort());
  for (const name of NAMES) assert.equal(typeof ui[name], "function", name);
});

test("rvN/rvS/rvP: 默认位数与缺失值降级", () => {
  assert.equal(ui.rvN(3.14159), "3.14");
  assert.equal(ui.rvN(3.14159, 0), "3");
  assert.equal(ui.rvN(null), "—");
  assert.equal(ui.rvS(2.34), "+2.34");
  assert.equal(ui.rvS(-2.34, 1), "-2.3");
  assert.equal(ui.rvS(undefined), "—");
  assert.equal(ui.rvP(12.345), "12.3%");
  assert.equal(ui.rvP(null), "—");
});

test("rvPill: class 默认 mid，文本转义", () => {
  assert.equal(ui.rvPill("偏热", "bull"), '<span class="pill bull">偏热</span>');
  assert.equal(ui.rvPill(""), '<span class="pill mid">—</span>');
  assert.equal(ui.rvPill("<x>"), '<span class="pill mid">&lt;x&gt;</span>');
});

test("rvStancePill: 偏热=bull / 偏冷=bear / 其余=mid", () => {
  assert.ok(ui.rvStancePill("状态偏热").includes('pill bull'));
  assert.ok(ui.rvStancePill("状态偏冷").includes('pill bear'));
  assert.ok(ui.rvStancePill("状态中性").includes('pill mid'));
  assert.ok(ui.rvStancePill(undefined).includes("中性"));
});

test("rvOddsPill: verified 优先、赔率偏差=bear、未验证=mid", () => {
  assert.ok(ui.rvOddsPill("赔率偏有利").includes('pill bull'));
  assert.ok(ui.rvOddsPill(undefined, "verified").includes('pill bull'));
  assert.ok(ui.rvOddsPill(undefined, "verified").includes("已验证"));
  assert.ok(ui.rvOddsPill("赔率偏差").includes('pill bear'));
  assert.ok(ui.rvOddsPill(undefined).includes("未验证"));
  assert.ok(ui.rvOddsPill("未验证").includes('pill mid'));
});

test("rvLevelPill: 长期/命中/warn/说明/异常分支", () => {
  assert.ok(ui.rvLevelPill("warn", true, true).includes("长期适用"));
  assert.ok(ui.rvLevelPill("warn", true).includes("读法要改"));
  assert.ok(ui.rvLevelPill("warn", false).includes("未命中"));
  assert.ok(ui.rvLevelPill("info").includes("说明"));
  assert.ok(ui.rvLevelPill("error").includes("异常"));
  assert.ok(ui.rvLevelPill("ok", true).includes("命中"));
  assert.ok(ui.rvLevelPill("ok", false).includes("正常"));
});

test("rvStatusPill: triggered=warn / near=info / 其余=mid", () => {
  assert.ok(ui.rvStatusPill("已触发", "triggered").includes('pill warn'));
  assert.ok(ui.rvStatusPill("接近", "near").includes('pill info'));
  assert.ok(ui.rvStatusPill("未成立", "off").includes('pill mid'));
  assert.ok(ui.rvStatusPill(null).includes("—"));
});

test("rvKpi/rvMini: 标签与副标题转义，值按 HTML 透传", () => {
  assert.equal(ui.rvKpi("<k>", "<b>v</b>", "<s>"),
    '<div class="kpi"><div class="k">&lt;k&gt;</div><div class="v"><b>v</b></div>' +
    '<div class="s">&lt;s&gt;</div></div>');
  assert.equal(ui.rvMini("<t>", "<i>v</i>"),
    '<div class="mini"><div class="t">&lt;t&gt;</div><div class="v"><i>v</i></div><div class="s"></div></div>');
});

test("rvWarn/rvNote/rvFoot: 转义与口径/边界字段", () => {
  assert.equal(ui.rvWarn("<script>"), '<div class="warnbox">&lt;script&gt;</div>');
  assert.equal(ui.rvNote({}), '<div class="note"></div>');
  assert.equal(ui.rvNote({method: "m&m", disclaimer: "d"}),
    '<div class="note"><b>口径</b>：m&amp;m<br><b>边界</b>：d</div>');
  assert.equal(ui.rvFoot({method: "m"}), ui.rvNote({method: "m"}));
});

test("rvBar: 缺失返回 —，分位夹在 0–100 并保留一位小数", () => {
  assert.equal(ui.rvBar("abc"), "—");
  assert.equal(ui.rvBar(null), "—");
  assert.equal(ui.rvBar(50.44),
    '<div style="min-width:78px"><span>50.4</span><div class="bar"><i style="width:50.4%"></i></div></div>');
  assert.ok(ui.rvBar(120).includes("width:100.0%"));
  assert.ok(ui.rvBar(-5).includes("width:0.0%"));
});

test("rvTable: 空表给 colspan 与默认文案；表头转义、单元格按调用方 HTML 透传", () => {
  const empty = ui.rvTable(["A", "B"], []);
  assert.ok(empty.includes('<td colspan="2">无数据</td>'));
  assert.ok(ui.rvTable(["A"], [], "").includes('colspan="1">无数据'));
  assert.ok(ui.rvTable(["<h>"], []).includes("&lt;h&gt;"));
  const body = ui.rvTable(["A"], [["x"], [1]]);
  assert.ok(body.includes("<th>A</th>") && body.includes("<td>x</td>") && body.includes("<td>1</td>"));
});

test("rvBullets: 空返回空串，条目转义", () => {
  assert.equal(ui.rvBullets([]), "");
  assert.equal(ui.rvBullets(null), "");
  assert.equal(ui.rvBullets(["<a>", "b"]), '<ul class="narr"><li>&lt;a&gt;</li><li>b</li></ul>');
});
