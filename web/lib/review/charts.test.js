/* web/lib/review/charts.js 的 node:test 单测：位置尺与三档前瞻条（纯 HTML，不依赖 DOM）。
 * 运行：node --test web/lib/review（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const charts = require("./charts.js");

test("UMD: 暴露 6 个图表/尺函数 + setRegistry", () => {
  assert.deepEqual(Object.keys(charts).sort(),
    ["rvAxisStyle", "rvBaseOption", "rvCharts", "rvHorizonBars", "rvInitChart", "rvScale", "setRegistry"]);
  assert.equal(charts.setRegistry(null), null);
});

test("rvScale: 非法/缺失分位与「水平含趋势」不画尺", () => {
  assert.equal(charts.rvScale({}), "");
  assert.equal(charts.rvScale({pct: null}), "");
  assert.equal(charts.rvScale({pct: "abc"}), "");
  assert.equal(charts.rvScale({pct: 50, verdict: "水平含趋势"}), "");
});

test("rvScale: 分位夹在 1–99，刻度标签位置固定", () => {
  assert.ok(charts.rvScale({pct: 50, scale_txt: {p10: "a", p50: "b", p90: "c"}}).includes("left:50%"));
  assert.ok(charts.rvScale({pct: 200}).includes("left:99%"));
  assert.ok(charts.rvScale({pct: -5}).includes("left:1%"));
  const h = charts.rvScale({pct: 50, scale_txt: {p10: "<p10>", p50: "50", p90: "90"}});
  assert.ok(h.includes("&lt;p10&gt;") && h.includes("10% 位") && h.includes("90% 位"));
});

test("rvHorizonBars: 无 fwd 返回空串；只渲染含 med/down 的档位", () => {
  assert.equal(charts.rvHorizonBars({}), "");
  assert.equal(charts.rvHorizonBars({fwd: {"5": {med: 1}}}), "");
  const h = charts.rvHorizonBars({fwd: {"5": {med: 1.234, down: 2}, "20": {med: -0.5, down: 3}}});
  assert.ok(h.includes("5 日") && h.includes("20 日"));
  assert.ok(!h.includes("60 日"));
  assert.ok(h.includes("+1.23%") && h.includes("-0.50%"));
  assert.ok(h.includes("#e8633a") && h.includes("#2aa876"));
  assert.ok(h.includes("下跌 2%"));
});

test("rvHorizonBars: 超过满格加方向箭头", () => {
  assert.ok(charts.rvHorizonBars({fwd: {"5": {med: 4.5, down: 1}}}).includes("›"));
  assert.ok(charts.rvHorizonBars({fwd: {"5": {med: -4.5, down: 1}}}).includes("‹"));
});
