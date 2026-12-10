/* web/lib/mood/stats.js 的 node:test 单测：范围裁剪 / 快照 / 前瞻统计 / 数据缩放。
 * 运行：node --test web/lib/mood（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const S = require("./stats.js");

function dates(startYear, months) {
  const out = [];
  for (let i = 0; i < months; i++) {
    const y = startYear + Math.floor(i / 12);
    const m = (i % 12) + 1;
    out.push(y + "-" + ("0" + m).slice(-2) + "-01");
  }
  return out;
}
// 60 个月度点（2019-01 ~ 2023-12），pct 从 0 到 59；value 与 pct 同值。
const HIST_DATES = dates(2019, 60);
const HISTORY = HIST_DATES.map((d, i) => ({date: d, value: i, pct: i}));
// 沪深300 交易日历：2000-01-03 起每自然日一个点（纯合成，仅用于索引计算）。
const HS = (() => {
  const ds = [], vs = [], map = {};
  const d = new Date("2000-01-03T00:00:00");
  for (let i = 0; i < 9500; i++) {
    const s = d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2);
    ds.push(s); vs.push(100 + i); map[s] = i;
    d.setDate(d.getDate() + 1);
  }
  return {dates: ds, vals: vs, map: map, n: vs.length};
})();

test("scoreOf/stateOf: 反向翻转与状态分档", () => {
  assert.equal(S.scoreOf(30, false), 30);
  assert.equal(S.scoreOf(30, true), 70);
  assert.equal(S.scoreOf(null, true), null);
  assert.equal(S.stateOf(0), "积极");
  assert.equal(S.stateOf(30), "积极");
  assert.equal(S.stateOf(30.5), "中立");
  assert.equal(S.stateOf(69.9), "中立");
  assert.equal(S.stateOf(70), "谨慎");
  assert.equal(S.stateOf(null), "数据不足");
});

test("med/rstat: 奇偶中位、胜率、空数组", () => {
  assert.equal(S.med([3, 1, 2]), 2);
  assert.equal(S.med([4, 1, 3, 2]), 2.5);
  assert.ok(Number.isNaN(S.med([])));
  assert.deepEqual(S.rstat([]), {n: 0, avg: NaN, med: NaN, win: NaN});
  assert.deepEqual(S.rstat([1, -1, 2]), {n: 3, avg: 2 / 3, med: 1, win: (2 / 3) * 100});
  assert.deepEqual(S.rstat([0, 0]), {n: 2, avg: 0, med: 0, win: 0});
});

test("hsIdx/lastHsIdx: 命中、周末回退、越界", () => {
  assert.equal(S.hsIdx(HS, "2000-01-03"), 0);
  assert.equal(S.hsIdx(HS, "2000-01-04"), 1);
  assert.equal(S.hsIdx(HS, "1999-01-01"), 0);           // 早于起点：第一个点
  assert.equal(S.hsIdx(HS, "2030-01-01"), -1);           // 晚于终点
  assert.equal(S.lastHsIdx(HS, "2000-01-03"), 0);
  assert.equal(S.lastHsIdx(HS, "2000-01-05"), 2);
  assert.equal(S.lastHsIdx(HS, "1999-01-01"), -1);
  assert.equal(S.lastHsIdx({dates: [], map: {}, n: 0}, "2020-01-01"), -1);
});

test("rangeData: all 原样返回；3y/5y 裁剪；样本<5 回退全量", () => {
  assert.equal(S.rangeData(HISTORY, "all", "2023-12-01"), HISTORY);
  const r3 = S.rangeData(HISTORY, "3y", "2023-12-01");
  assert.ok(r3.length >= 5 && r3.length < HISTORY.length);
  assert.equal(r3[0].date, "2020-12-01");                // data_date 往前 3 年
  const r5 = S.rangeData(HISTORY, "5y", "2023-12-01");
  assert.equal(r5[0].date, "2019-01-01");
  assert.equal(S.rangeData(HISTORY, "bogus", "2023-12-01"), HISTORY);
  assert.deepEqual(S.rangeData([], "3y", "2023-12-01"), []);
  // 裁剪后不足 5 个点：回退全量
  const short = HISTORY.slice(-3);
  assert.equal(S.rangeData(short, "3y", "2023-12-01"), short);
});

test("recentYearsStart: 两年起点百分比；短序列返回 0", () => {
  const ds = ["2020-01-01", "2021-01-01", "2022-01-01", "2023-01-01", "2024-01-01"];
  assert.equal(S.recentYearsStart(ds, 2), 40);           // 从 2022-01-01 起（索引 2/5）
  assert.equal(S.recentYearsStart(["2020-01-01"], 2), 0);
  assert.equal(S.recentYearsStart([], 2), 0);
});

test("snapshot: 取 <=date 的最后一点并重算窗口分位/状态", () => {
  const p = {name: "测试", unit: "%", history: HISTORY, reverse: false, freq: "monthly",
             pct_3y: 11, pct_5y: 22, pct_10y: 33, pct_all: 44};
  const snap = S.snapshot(HS, "k", p, "2023-12-01");
  assert.equal(snap.__asOf, "2023-12-01");
  assert.equal(snap.value, 59);
  assert.equal(snap.pct_all, 59);
  assert.equal(snap.score, 59);
  assert.equal(snap.state, "中立");
  assert.equal(snap.history.length, 60);
  assert.equal(snap.reverse, false);
  assert.equal(snap.name, "测试");
  assert.equal(snap.__maxIx, S.lastHsIdx(HS, "2023-12-01"));
  // 反向指标：情绪分 = 100 - pct
  const rev = S.snapshot(HS, "k", Object.assign({}, p, {reverse: true}), "2023-12-01");
  assert.equal(rev.score, 41);
  // 日期早于历史起点 / 缺 history / 缺日期
  assert.equal(S.snapshot(HS, "k", p, "2018-01-01"), null);
  assert.equal(S.snapshot(HS, "k", {history: []}, "2023-12-01"), null);
  assert.equal(S.snapshot(HS, "k", p, ""), null);
});

test("hsBase: 样本不足返回 null；否则每 20 交易日取样统计", () => {
  assert.equal(S.hsBase({n: 60}), null);
  assert.equal(S.hsBase(null), null);
  const vals = [];
  for (let i = 0; i < 121; i++) vals.push(100 + i);
  const base = S.hsBase({n: vals.length, vals: vals});
  assert.ok(base && base.r20.n > 0 && base.r60.n > 0);
  assert.ok(isFinite(base.r20.avg) && isFinite(base.r60.avg));
});

test("fwdCalc: 同分位区间样本不足 / 缺序列的降级", () => {
  assert.deepEqual(S.fwdCalc(HS, [], 50, "pct", 7.5, null),
                   {ok: false, reason: "缺少沪深300收盘价序列或面板历史"});
  const points = HIST_DATES.map((d, i) => ({date: d, pct: 50}));
  // 月度点彼此间隔 >20 个自然日，且 60 个交易日后仍有数据 → 能凑出样本
  const f = S.fwdCalc(HS, points, 50, "pct", 7.5, null);
  assert.equal(f.ok, true);
  assert.ok(f.n >= 8);
  assert.ok(f.lo >= 0 && f.hi <= 100);
  assert.equal(typeof f.first, "string");
  assert.equal(typeof f.last, "string");
  assert.ok(f.r20 && f.r60 && f.r20.n === f.n);
});

test("bucketReturns/btVerdict: 分档收益与方向判定", () => {
  const h = HIST_DATES.map((d, i) => ({date: d, pct: (i * 2) % 101}));
  const low = S.bucketReturns(HS, h, q => q.pct, 0, 35);
  const high = S.bucketReturns(HS, h, q => q.pct, 65, 101);
  assert.ok(low.r20.n > 0 && high.r20.n > 0);
  assert.ok(Array.isArray(low.r20) === false);
  const v = S.btVerdict(low, high);
  assert.ok(v && typeof v.t === "string" && typeof v.sp === "number");
  const small = {r20: S.rstat([]), r60: S.rstat([])};
  assert.equal(S.btVerdict(small, small).t, "样本不足");
});

test("dataZoomOpt: 结构/默认值/自定义 bottom 与 filterMode", () => {
  const cssVar = name => ({"--chart-axis-line": "#eee", "--brand": "#f00",
                           "--chart-axis-label": "#888"}[name] || "");
  const d = S.dataZoomOpt({filterMode: "none", start: 0}, cssVar);
  assert.equal(d.length, 2);
  assert.equal(d[0].type, "inside");
  assert.equal(d[0].filterMode, "none");
  assert.equal(d[0].start, 0);
  assert.equal(d[1].type, "slider");
  assert.equal(d[1].bottom, 8);
  assert.equal(d[1].borderColor, "#eee");
  assert.ok(d[1].fillerColor.indexOf("#f00") === 0);
  const d2 = S.dataZoomOpt({bottom: 4, start: 12}, cssVar);
  assert.equal(d2[1].bottom, 4);
  assert.equal(d2[1].start, 12);
  assert.equal(d2[0].filterMode, "filter");
});

test("mccLevel: 按当前显示观测点截断辅助序列算净广度分位", () => {
  const aux = [];
  for (let i = 0; i < 30; i++) aux.push({date: HIST_DATES[i], net_pct: 29 - i});
  const p = {history: [{date: HIST_DATES[29]}], auxiliary: aux};
  const lv = S.mccLevel(p);
  assert.equal(lv.value, 0);
  assert.equal(lv.pct, 100 / 30);
  assert.equal(lv.date, HIST_DATES[29]);
  assert.equal(S.mccLevel({history: [], auxiliary: aux.slice(0, 10)}), null);
  assert.equal(S.mccLevel({history: [], auxiliary: []}), null);
});

test("turningFresh: 按交易日历数滞后交易日，>=5 标记 stale", () => {
  const cal = [["2024-01-01"], ["2024-01-02"], ["2024-01-03"], ["2024-01-04"], ["2024-01-05"]];
  assert.deepEqual(S.turningFresh({data_date: "2024-01-02"}, cal), {lag: 3, stale: false});
  assert.deepEqual(S.turningFresh({data_date: "2024-01-05"}, cal), {lag: 0, stale: false});
  assert.deepEqual(S.turningFresh({data_date: "2023-12-30"}, cal), {lag: 5, stale: true});
  assert.deepEqual(S.turningFresh({}, cal), {lag: 0, stale: false});
  assert.deepEqual(S.turningFresh({data_date: "2024-01-02"}, null), {lag: 0, stale: false});
});
