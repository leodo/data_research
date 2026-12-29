/* web/lib/review/sections.js 的 node:test 单测：注册表完整性 / 章节渲染与转义 / 降级路径。
 * 运行：node --test web/lib/review（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const S = require("./sections.js");

const KEYS = ["narrative", "anomalies", "evidence", "structure", "breadth", "volatility",
  "capital", "etf_share", "basis", "options", "regimes", "trajectory", "scorecard",
  "verifiability", "audit", "factor_deep", "hygiene", "lineage"];
const RENDERERS = ["rvAnomalies", "rvScorecard", "rvEvidence", "rvVerifiability", "rvAudit",
  "rvStructure", "rvHygiene", "rvBreadth", "rvVolatility", "rvCapital", "rvEtfShare", "rvBasis",
  "rvOptions", "rvMatrixTable", "rvRegimes", "rvTrajectory", "rvIdentity", "rvLineage",
  "rvFallback", "rvNarrative", "rvFactorDeep"];

test("UMD: RV_RENDER 覆盖 18 章且每章有渲染器", () => {
  assert.deepEqual(Object.keys(S.RV_RENDER).sort(), KEYS.slice().sort());
  for (const key of KEYS) assert.equal(typeof S.RV_RENDER[key], "function", key);
  for (const name of RENDERERS) assert.equal(typeof S[name], "function", name);
  assert.equal(Object.keys(S.RV_RENDER).length, 18);
});

test("全部章节渲染器对空对象不抛异常且返回 HTML 片段", () => {
  for (const key of KEYS) {
    const html = S.RV_RENDER[key]({}, {});
    assert.equal(typeof html, "string", key);
    assert.ok(html.length > 0, key);
  }
});

test("rvAnomalies: 表格转义 + 相关性破裂条目", () => {
  const sec = {
    n_scanned: 3, rows: [{name: "<x>", group: "G", value: 1.234, unit: "u", change: -2, pct: 95,
      band: "历史高位", delta_pct: 3, z: 1.5, stance: "状态偏热", odds: "赔率偏有利",
      odds_state: "verified", date: "2026-12-09"}],
    pairs: [{name_a: "A", da: 1, name_b: "B", db: -1, date: "2026-12-09", hist_corr: 0.8, kind: "反向"}]
  };
  const h = S.rvAnomalies(sec);
  assert.ok(h.includes("&lt;x&gt;"));
  assert.ok(h.includes("相关性破裂"));
  assert.ok(h.includes("pairs") === false && h.includes("历史上同向"));
});

test("rvEvidence: 归档日透传 daily.html?d=，并含分组筛选与全指标总览链接", () => {
  const sec = { stance_counts: {"状态偏热": 1}, odds_counts: {}, verified: [], conflicts: [],
    groups: [{group: "G", n: 1, hot: 1, cold: 0, neutral: 0, extreme: []}], rows: [] };
  const h = S.rvEvidence(sec, {meta: {as_of: "2026-12-09"}});
  assert.ok(h.includes("daily.html?d=2026-12-09"));
  assert.ok(h.includes("全指标总览") && h.includes('id="evGroup"'));
  const noDate = S.rvEvidence(sec, {meta: {as_of: "not-a-date"}});
  assert.ok(noDate.includes("daily.html") && !noDate.includes("daily.html?d="));
  assert.ok(S.rvEvidence(sec, {}).includes("daily.html"));
});

test("rvScorecard: 状态迁移/Brier 基线/平凡事件剔除文案", () => {
  const sec = {
    n_changed: 1,
    settlement: {prev_date: "2026-12-08", cur_date: "2026-12-09", n: 1, rows: [
      {label: "L", condition: "C", prev_status: "未成立", prev_class: "off",
       cur_status: "已触发", cur_class: "triggered", verdict: "转为触发", note: "N"}]},
    calibration: {score: 0.2, baseline_always50: 0.25, baseline_rate: 0.3, n: 2, pending: 1,
      event_rate: 0.5, edge_vs_50: 0.05, grade: "样本不足", baseline_note: "in-sample",
      horizon: 5, bins: [], records: [], trivial: [], n_trivial: 0, unmapped: []}
  };
  const h = S.rvScorecard(sec);
  assert.ok(h.includes("即时结算") && h.includes("转为触发") && h.includes("pill warn"));
  assert.ok(h.includes("Brier 概率校准") && h.includes("in-sample"));
  assert.ok(h.includes("剔除的平凡事件") && h.includes("无平凡事件"));
  assert.ok(h.includes("chart-rv-calib"));
});

test("rvLineage: 备注按 key 回退证据表，同页渲染逐序列血缘", () => {
  const data = {sections: {evidence: {rows: [{key: "k1", note: "来自证据表"}]}}};
  const sec = {n_total: 1, n_fresh: 1, n_stale: 0, n_missing: 0, section_errors: [],
    products: [{name: "P", as_of: "2026-12-09", available: true}],
    groups: {G: 1}, known_boundaries: ["边界"],
    sources: [{key: "k1", group: "G", name: "N", file: "f", field: "x", as_of: "2026-12-09",
      n: 10, lag_days: 0, lag_obs: 0, fresh: true, missing: false, note: ""}]};
  const h = S.rvLineage(sec, data);
  assert.ok(h.includes("来自证据表") && h.includes("逐序列血缘") && h.includes('id="linGroup"'));
  assert.ok(S.rvIdentity(data).k1.note === "来自证据表");
});

test("rvFallback: 未知章节列字段；degraded 走告警并优先 reason", () => {
  const h = S.rvFallback({title: "T", foo: "bar", n: 3}, {});
  assert.ok(h.includes("<td>foo</td>") && h.includes("<td>bar</td>") && h.includes("<td>n</td>"));
  const g = S.rvFallback({title: "T", degraded: true, reason: "构建异常"}, {});
  assert.ok(g.includes("章节降级：构建异常"));
});

test("rvNarrative: 卡片/位置尺/前瞻条/折叠说明齐全，degraded 告警", () => {
  const sec = {degraded: "D", market: "M", lead: [], summary: "S", cards: []};
  assert.ok(S.rvNarrative(sec).includes("叙事章节降级：D"));
  const card = {key: "k", name: "卡", now: "1", pct: 50, band: "中位", plain: "p", headline: "H",
    body: ["B"], closing: "C", how: ["怎么看"], fwd: {"5": {med: 1.2, down: 2}},
    analogs: [{date: "2020-01-01", fwd20: 1.5}], scale_txt: {p10: "a", p50: "b", p90: "c"}};
  const h = S.rvNarrative({cards: [card]}, {});
  assert.ok(h.includes('id="narr-k"') && h.includes("怎么看这一项") && h.includes("5 日"));
  assert.ok(h.includes("同档最近 1 次") && h.includes("20 个交易日"));
  assert.ok(h.includes("左:50%") || h.includes("left:50%"));
  assert.ok(!h.includes("研究背景"));
});

test("rvNarrative: 研究背景行与章级注记渲染；缺失时不出现", () => {
  const card = {key: "k", name: "卡", now: "1", pct: 50, band: "中位", plain: "p",
    headline: "H", body: ["B"], closing: "C", how: [], fwd: {},
    research: "研究背景（只读体检，未验证 ≠ 反向）：可检验性=可检验。"};
  const sec = {cards: [card], research_note: "研究背景：本期 1 张叙事卡中 1 张有研究校验条目。"};
  const h = S.rvNarrative(sec, {});
  assert.ok(h.includes("研究背景（只读体检，未验证 ≠ 反向）：可检验性=可检验。"));
  assert.ok(h.includes("本期 1 张叙事卡中 1 张有研究校验条目"));
  const bare = S.rvNarrative({cards: [{key: "k2", name: "卡2", closing: "C"}]}, {});
  assert.ok(!bare.includes("研究背景"));
});

test("rvNarrative: 导读（今天变了什么/这些数怎么读）、分位较昨日与走势小图渲染；缺失时不出现", () => {
  const card = {key: "k", name: "卡", now: "1", pct: 50, band: "中位", plain: "p",
    headline: "H", body: ["B"], closing: "C", how: [], fwd: {}, chg: "+0.10 个百分点",
    pct_chg: 1.2, spark: [1, 2, 1.5, 3], scale: {p50: 2}};
  const sec = {cards: [card], digest: {
    changes: ["卡 历史分位 50（较昨日 +1.2，中位）"],
    caveats: ["卡 数据截至 12-10，不做当日归因"]}};
  const h = S.rvNarrative(sec, {});
  assert.ok(h.includes("今天变了什么") && h.includes("这些数怎么读"));
  assert.ok(h.includes("卡 历史分位 50（较昨日 +1.2，中位）"));
  assert.ok(h.includes("分位较昨日") && h.includes("+1.2"));
  assert.ok(h.includes("<svg") && h.includes("近 4 个交易日走势"));
  const bare = S.rvNarrative({cards: [{key: "k2", name: "卡2", closing: "C"}]}, {});
  assert.ok(!bare.includes("今天变了什么") && !bare.includes("<svg") && !bare.includes("分位较昨日"));
});

test("rvStructure/rvEtfShare: 坐标表唯一、ETF 双口径表与图表占位", () => {
  const st = S.rvStructure({quadrants: [], consensus: [], coordinates: []});
  assert.equal(st.split('<span class="sec-title">历史同分位坐标</span>').length - 1, 1);
  // 2026-12-30 拆分：结构层（走势/留存比表）迁入 etf.html；复盘只留结论 + 链接。
  const es = S.rvEtfShare({});
  assert.ok(es.includes('href="etf.html"') && !es.includes("chart-rv-etf-share"));
  const slim = S.rvEtfShare({
    flow: { days: [{ date: "2026-12-29" }, { date: "2026-12-28" }], total_yi: 2024.6, n_pos: 1 },
    lines: ["近 2 个交易日 36 只合计净买卖约 +2024.6 亿元"],
  });
  assert.ok(slim.includes("近 2 个交易日净买卖合计") && slim.includes("2025 亿元"));
  assert.ok(slim.includes("近 2 个交易日 36 只合计净买卖约 +2024.6 亿元"));
});

test("rvTrajectory: 缺数据降级告警；有数据渲染 A2 状态 + 窗表 + 样本不足标记", () => {
  const deg = S.rvTrajectory({available: false, reason: "缺 mood_data"});
  assert.ok(deg.includes("不显示条件格轨迹") && deg.includes("缺 mood_data"));
  const sec = {
    available: true,
    a2: {locked: "2026-12-11", first_evaluation: "最早 2028-12-31",
      pass_rule: "同号 ∧ q<0.05 ∧ |edge|>=5pp", stop_rule: "连续 2 年翻转且 n>=100 降级"},
    cells: [{
      key: "part_rate", name: "两融参与率", state: "低波动(RV20分位<30)", horizon: 60,
      direction: -1, a2_tier: "primary", available: true,
      windows: [
        {start: "2015-01-01", n: 10, edge_pp: null, p_shift: null, insufficient: true},
        {start: "2021-07-01", n: 90, edge_pp: 30.8, p_shift: 0.01, insufficient: false},
      ],
    }],
    method: "M", disclaimer: "D",
  };
  const h = S.rvTrajectory(sec);
  assert.ok(h.includes("PRIMARY"));
  assert.ok(h.includes("最早 2028-12-31"));
  assert.ok(h.includes("样本不足"));
  assert.ok(h.includes("30.8"));
  assert.ok(h.includes("连续 2 年翻转且 n&gt;=100 降级"));
  assert.ok(h.includes("sign −1"));
  const empty = S.rvTrajectory({});
  assert.ok(typeof empty === "string" && empty.length > 0);
});
