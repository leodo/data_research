/* web/lib/core/format.js 的 node:test 单测：边界/NaN/符号/百分号/UMD 导出。
 * 运行：node --test web/lib（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const core = require("./format.js");

test("UMD: module.exports 暴露完整 API", () => {
  assert.deepEqual(Object.keys(core).sort(),
    ["esc", "escAttr", "fmt", "isNum", "pct", "signed"]);
  for (const name of ["esc", "escAttr", "isNum", "fmt", "signed", "pct"]) {
    assert.equal(typeof core[name], "function", name);
  }
});

test("esc: 五个特殊字符全部转义", () => {
  assert.equal(core.esc("<a href=\"x\">&'</a>"),
    "&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;");
});

test("esc: null/undefined 视为空串，数字/布尔照常 String()", () => {
  assert.equal(core.esc(null), "");
  assert.equal(core.esc(undefined), "");
  assert.equal(core.esc(0), "0");
  assert.equal(core.esc(false), "false");
  assert.equal(core.esc("纯文本"), "纯文本");
});

test("escAttr 与 esc 等价", () => {
  for (const v of [null, undefined, "", "a&b", "<x>", "\"q\"", "it's"]) {
    assert.equal(core.escAttr(v), core.esc(v), String(v));
  }
});

test("isNum: 数字/数字串/0 为真，空串、缺失、NaN、Infinity 为假", () => {
  for (const v of [0, -1, 3.14, "0", "3.14", "-2e3", " 2 "]) {
    assert.equal(core.isNum(v), true, String(v));
  }
  for (const v of [null, undefined, "", "abc", NaN, Infinity, -Infinity]) {
    assert.equal(core.isNum(v), false, String(v));
  }
});

test("fmt: 默认两位小数，n 可覆盖", () => {
  assert.equal(core.fmt(3.14159), "3.14");
  assert.equal(core.fmt(3.14159, 0), "3");
  assert.equal(core.fmt(3.14159, 3), "3.142");
  assert.equal(core.fmt("2.5"), "2.50");
  assert.equal(core.fmt(0), "0.00");
});

test("fmt: 缺失/非法值统一返回 —", () => {
  for (const v of [null, undefined, "", "abc", NaN, Infinity]) {
    assert.equal(core.fmt(v), "—", String(v));
  }
  assert.equal(core.fmt(null, 0), "—");
});

test("signed: 正数带 +，0/负数不带", () => {
  assert.equal(core.signed(2.34, 1), "+2.3");
  assert.equal(core.signed(-2.34, 1), "-2.3");
  assert.equal(core.signed(0, 1), "0.0");
  assert.equal(core.signed(0), "0.0");
  assert.equal(core.signed("1.234", 2), "+1.23");
});

test("signed: 缺失/非法值统一返回 —", () => {
  for (const v of [null, undefined, "", "abc", NaN, Infinity]) {
    assert.equal(core.signed(v), "—", String(v));
  }
});

test("pct: 默认一位小数并追加 %", () => {
  assert.equal(core.pct(12.345), "12.3%");
  assert.equal(core.pct(12.345, 2), "12.35%");
  assert.equal(core.pct(0), "0.0%");
  assert.equal(core.pct(-3.2, 1), "-3.2%");
});

test("pct: 缺失/非法值返回 — 且不追加 %", () => {
  for (const v of [null, undefined, "", "abc", NaN]) {
    assert.equal(core.pct(v), "—", String(v));
  }
});

test("边界：0 与负数不被当成缺失", () => {
  assert.equal(core.fmt(0, 0), "0");
  assert.equal(core.signed(-0.01, 2), "-0.01");
  assert.equal(core.pct(-0.4, 1), "-0.4%");
});
