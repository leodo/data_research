/* web/lib/mood/ui.js 的 node:test 单测：上下文注入 / 卡片与详细解读 HTML 组装（无 DOM）。
 * 运行：node --test web/lib/mood（或 python -m tests.frontend_unit）。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const S = require("./stats.js");
const UI = require("./ui.js");

// ---- 合成沪深300（每自然日一点，覆盖 2000-01-03 起 200 天）----
const HS = (() => {
  const ds = [], vs = [], map = {};
  const d = new Date("2000-01-03T00:00:00");
  for (let i = 0; i < 200; i++) {
    const s = d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2);
    ds.push(s); vs.push(100 + i); map[s] = i;
    d.setDate(d.getDate() + 1);
  }
  return {dates: ds, vals: vs, map: map, n: vs.length};
})();
const HS_BASE = S.hsBase(HS);
assert.ok(HS_BASE, "fixture hsBase");

// ---- 面板/数据 fixture ----
const HIST = HS.dates.slice(0, 40).map((d, i) => ({date: d, value: i, pct: i * 2}));
const PANEL = {
  name: "测试指标", unit: "%", value: 78, score: 70, state: "谨慎", pct_all: 78,
  pct_3y: 60, pct_5y: 65, pct_10y: 70, freq: "daily", desc: "测试说明", source: "测试来源",
  history: HIST, reverse: false, research_role: {level: "A", role: "锚", note: "说明"},
  key: "rp", score_label: "情绪分"
};
const PANELS = {rp: PANEL};
const DATA = {
  composite: {
    score: 42, state: "中立", date: "2000-02-05",
    history: [{date: "2000-01-15", score: 40}, {date: "2000-02-01", score: 42}],
    meta: {history_start: "2000", full_start: "2000", n_metrics: 8}
  },
  macro_panels: {}, signal_panels: {},
  data_date: "2000-02-11"
};
const HOOKS = {
  interpretation: (k, p) => "解读:" + k + "=" + p.value,
  researchBadge: (key, p) => '<span class="research-badge">' + key + "</span>",
  researchSection: (k, p) => "研究段:" + k,
  mccSection: (k, p) => (k === "mcclellan" ? {title: "动能分位 vs 宽度分位 · 两个数字别混用", body: "BODY"} : null),
  chartNote: k => (k === "holder_change" ? '<div class="chart-note">CHART</div>' : ""),
  scoreHint: (k, p) => (k === "mcclellan" ? "HINT" : "")
};

test("init: 注入上下文并返回 API", () => {
  const api = UI.init({
    data: DATA, order: ["rp"], panels: PANELS, flags: {rp: "精确"},
    facts: {bn_as_of: "2024-01-01"}, dataDate: DATA.data_date,
    hs: HS, hsBase: HS_BASE, hooks: HOOKS
  });
  assert.equal(api, UI);
  assert.equal(typeof UI.extraCardHtml, "function");
  assert.equal(typeof UI.backtestHtml, "function");
});

test("factVal/expandFacts: {@key} 替换与缺失降级", () => {
  assert.equal(UI.factVal("bn_as_of"), "2024-01-01");
  assert.equal(UI.factVal("missing"), "—");
  assert.equal(UI.expandFacts("a {@bn_as_of} b"), "a 2024-01-01 b");
  assert.equal(UI.expandFacts(null), "");
  assert.equal(UI.escFacts("<b>{@bn_as_of}</b>"), "&lt;b&gt;2024-01-01&lt;/b&gt;");
});

test("retHtml: 正负/非数格式", () => {
  assert.ok(UI.retHtml(1.234).indexOf("+1.23%") >= 0);
  assert.ok(UI.retHtml(-0.5).indexOf("-0.50%") >= 0);
  assert.ok(UI.retHtml(1.2).indexOf("var(--cau)") >= 0);
  assert.ok(UI.retHtml(-1.2).indexOf("var(--pos)") >= 0);
  assert.equal(UI.retHtml(NaN), "—");
  assert.equal(UI.retHtml(Infinity), "—");
});

test("scaleBadge: 依 HORIZON_PROFILE 生成尺度徽章，缺失返回空串", () => {
  assert.equal(UI.scaleBadge("rp"), "");
  globalThis.HORIZON_PROFILE = {
    rp: {verdict: "可用尺度", onset: "20"},
    dgz: {regime: "状态依赖（方向反转）"},
    magic: {verdict: "待验证"},
    qschsl: {verdict: "效应可见·统计不可证"},
    pcr: {verdict: "其他"}
  };
  try {
    assert.ok(UI.scaleBadge("rp").indexOf("尺度·长端") >= 0);
    assert.ok(UI.scaleBadge("rp").indexOf("起效 20 日") >= 0);
    assert.ok(UI.scaleBadge("dgz").indexOf("尺度·状态依赖") >= 0);
    assert.ok(UI.scaleBadge("magic").indexOf("待验证") >= 0);
    assert.ok(UI.scaleBadge("qschsl").indexOf("弱证据") >= 0);
    assert.ok(UI.scaleBadge("pcr").indexOf("尺度·不明确") >= 0);
  } finally {
    delete globalThis.HORIZON_PROFILE;
  }
});

test("moodRoleBadge: A/D 等级样式与标题转义", () => {
  assert.ok(UI.moodRoleBadge({research_role: {level: "A", role: "锚", note: "a<b"}}).indexOf("ptag exact") >= 0);
  const d = UI.moodRoleBadge({research_role: {level: "D", role: "观察", note: "x"}});
  assert.ok(d.indexOf("观察") >= 0 && d.indexOf("cursor:help") >= 0);
  assert.equal(UI.moodRoleBadge(null), "");
  assert.equal(UI.moodRoleBadge({}), "");
});

test("staleTag: 按 dataDate 计算滞后并按频率阈值标黄", () => {
  const old = {history: [{date: "2000-01-01"}]};
  assert.ok(UI.staleTag(old, "daily").indexOf("滞后") >= 0);
  const fresh = {history: [{date: DATA.data_date}]};
  const freshTag = UI.staleTag(fresh, "daily");
  assert.ok(freshTag.indexOf("数据至") >= 0);
  // 末日打 data-asof 标记，供 readiness.js 判断是否最新（卡片/顶栏同一套）
  assert.ok(freshTag.indexOf('data-asof="' + DATA.data_date + '"') >= 0, freshTag);
  const oldTag = UI.staleTag(old, "daily");
  assert.ok(oldTag.indexOf('data-asof="2000-01-01"') >= 0, oldTag);
  // 频率标记：缺省按日频，低频按实际值——供顶栏徽标区分真实落后与天然滞后
  assert.ok(freshTag.indexOf('data-freq="daily"') >= 0, freshTag);
  assert.ok(UI.staleTag(fresh, "monthly").indexOf('data-freq="monthly"') >= 0);
  assert.equal(UI.staleTag(null), "");
  assert.equal(UI.staleTag({history: []}), "");
});

test("fwdTable/fwdSection: 基准对照与样本不足降级", () => {
  const st = S.rstat([1, 2, 3]);
  const f = {ok: true, n: 9, r20: st, r60: st, first: "2000-01-05", last: "2000-02-01", lo: 42.5, hi: 57.5};
  const tbl = UI.fwdTable(f, "测试组");
  assert.ok(tbl.indexOf("测试组") >= 0 && tbl.indexOf("全历史基准") >= 0);
  const sec = UI.fwdSection(f, "测试组", "原始值历史分位", true);
  assert.ok(sec.indexOf("42.5~57.5") >= 0 && sec.indexOf("回放口径") >= 0);
  const bad = UI.fwdSection({ok: false, n: 3, reason: "样本不足"}, "测试组", "x", false);
  assert.ok(bad.indexOf("样本不足") >= 0 && bad.indexOf("不给出统计量") >= 0);
  const missing = UI.fwdSection({ok: false, reason: "缺少"}, "测试组", "x", false);
  assert.ok(missing.indexOf("缺少计算所需数据") >= 0);
});

test("diagSections: 当前读数/窗口/近期/区间/前瞻/判读/联动/边界 + 钩子", () => {
  const out = UI.diagSections("rp", PANEL).join("");
  assert.ok(out.indexOf("当前读数 · 三个数字别混淆") >= 0);
  assert.ok(out.indexOf("跨周期位置 · 窗口分位对比") >= 0);
  assert.ok(out.indexOf("近期变化 · 看方向不看单点") >= 0);
  assert.ok(out.indexOf("历史区间位置 · 与分位不是一回事") >= 0);
  assert.ok(out.indexOf("同类位置的历史表现") >= 0);
  assert.ok(out.indexOf("判读逻辑") >= 0 && out.indexOf("联动观察") >= 0 && out.indexOf("使用边界") >= 0);
  assert.ok(out.indexOf("研究段:rp") >= 0);
  // 回放口径段
  const rep = UI.diagSections("rp", Object.assign({}, PANEL, {__asOf: "2000-02-01"})).join("");
  assert.ok(rep.indexOf("历史回放 · point-in-time") >= 0);
  // 麦克莱伦扩展段钩子
  const mcc = UI.diagSections("mcclellan", Object.assign({}, PANEL, {key: "mcclellan"})).join("");
  assert.ok(mcc.indexOf("动能分位 vs 宽度分位") >= 0 && mcc.indexOf("BODY") >= 0);
});

test("compSections: 分项构成表/当前位置/边界/前瞻，回放截断", () => {
  const out = UI.compSections(null).join("");
  assert.ok(out.indexOf("这个分数怎么来的") >= 0);
  assert.ok(out.indexOf("测试指标") >= 0);
  assert.ok(out.indexOf("当前位置") >= 0);
  assert.ok(out.indexOf("怎么读 · 使用边界") >= 0);
  const rep = UI.compSections({date: "2000-01-20"}).join("");
  assert.ok(rep.indexOf("历史回放 · point-in-time") >= 0);
  // 早于历史起点：当日无数据
  const early = UI.compSections({date: "1999-12-01"}).join("");
  assert.ok(early.indexOf("当日无数据") >= 0);
});

test("extraCardHtml: 结构观察卡（研究徽章/图注/分位提示/详情壳由钩子注入）", () => {
  const panel = Object.assign({}, PANEL, {
    name: "结构卡", key: "holder_change",
    score_label: "历史分位", score_hint: "",
    auxiliary: [{date: "2000-01-05", net_pct: 1}]
  });
  const html = UI.extraCardHtml("holder_change", panel, "结构观察", "结构指标", "市场结构",
                                {detailHtml: '<div class="detail-box collapsed">DETAIL</div>'});
  assert.ok(html.indexOf('data-panel="holder_change"') >= 0);
  assert.ok(html.indexOf("结构观察") >= 0 && html.indexOf("市场结构") >= 0);
  assert.ok(html.indexOf('class="chart-note"') >= 0);
  assert.ok(html.indexOf("解读:holder_change=78") >= 0);
  assert.ok(html.indexOf("research-badge") >= 0);
  assert.ok(html.indexOf("DETAIL") >= 0);
  assert.ok(html.indexOf("测试说明") >= 0 && html.indexOf("测试来源") >= 0);
  assert.equal(UI.extraCardHtml("x", null, "g", "t", "b"), "");
});

test("turningHtml: 共振板 KPI/维度表/回测表/触发日/局限", () => {
  const T = {
    data_date: "2000-02-11", disclaimer: "局限说明",
    current: {level: "bottom", state: "底部", n_dims: 13, n_valid: 13, bottom_score: 80,
              top_score: 10, confirm: 1, bottom_confirm: 2, bc_core: true},
    thresholds: {trigger: 60, top_pct: 20, gap: 20, min_hist: 250},
    dims: [{name: "维度A", value: 1, pct: 90, fear: 90, trend: "↑", is_bottom: true,
            is_top: false, last_date: "2000-02-11", unit: "%"}],
    backtest: [{key: "bottom_extreme", label: "底部极值", n: 10, win20: 60, avg20: 2,
                med20: 1, win60: 70, avg60: 4}],
    triggers: [{date: "2000-02-01", kind: "底部", bottom_score: 80, confirm: 2,
                confirm_type: "底部反转", ret20: 1.5, ret60: null}]
  };
  const html = UI.turningHtml(T, {lag: 1, stale: false});
  assert.ok(html.indexOf("顶底共振信号板") >= 0);
  assert.ok(html.indexOf("底部共振度") >= 0 && html.indexOf("顶部共振度") >= 0);
  assert.ok(html.indexOf("维度明细") >= 0 && html.indexOf("历史胜率回测") >= 0);
  assert.ok(html.indexOf("最近触发日") >= 0 && html.indexOf("方法与局限") >= 0);
  assert.ok(html.indexOf("滞后 1 个交易日") >= 0);
  assert.equal(UI.turningHtml(null), "");
});

test("backtestHtml: 有基准时渲染判定表，缺基准返回空串", () => {
  assert.equal(UI.backtestHtml({hs: null, hsBase: null}), "");
  const out = UI.backtestHtml({
    data: DATA, order: ["rp"], panels: PANELS, hs: HS, hsBase: HS_BASE
  });
  assert.ok(out.indexOf("解读有效性后视回测") >= 0);
  assert.ok(out.indexOf("全历史基准（每 20 交易日取样）") >= 0);
  assert.ok(out.indexOf("测试指标") >= 0);
});

