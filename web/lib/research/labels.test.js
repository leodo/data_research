"use strict";
const { test } = require("node:test");
const assert = require("node:assert");
const L = require("./labels.js");

test("labels: TIPS 片段齐全且非空", () => {
  const keys = ["status", "mde", "balance", "neff", "q", "edge", "audit",
    "a2", "d2", "d8", "first"];
  for (const k of keys) {
    assert.ok(typeof L.tips[k] === "string" && L.tips[k].length >= 4, k);
  }
});

test("labels: helpHtml 含徽章与数字白话对照", () => {
  const h = L.helpHtml();
  assert.ok(h.startsWith("<details") && h.includes("这些徽章和悬停数字是什么意思"));
  for (const t of ["体检报告", "可检验", "尾部失衡", "功效不足", "过期", "赔率已验证",
    "n_eff", "MDE", "尾部平衡", "q", "IC", "赔率五态", "A2 预登记", "D2 存活格",
    "D8 可复现", "首考", "未验证 ≠ 反向"]) {
    assert.ok(h.includes(t), t);
  }
});

test("labels: helpHtml 不含预测词与交易建议", () => {
  const h = L.helpHtml();
  for (const w of ["必然", "一定", "将会", "看多", "看空", "目标价", "建议买入", "建议卖出"]) {
    assert.ok(!h.includes(w), w);
  }
});

test("labels: helpHtml 纯字符串、零 DOM 依赖", () => {
  assert.strictEqual(typeof L.helpHtml(), "string");
  assert.strictEqual(typeof L.tips, "object");
});

test("labels: labTip 包装片段、未知 key 降级空串", () => {
  assert.strictEqual(L.labTip("mde"), "（真实差小于它则测不出，不是没差异）");
  assert.strictEqual(L.labTip("nope"), "");
  assert.strictEqual(L.labTip(undefined), "");
});
