# -*- coding: utf-8 -*-
"""声明式序列目录：**唯一**记录「哪个文件、哪一列、高分位怎么读」的地方。

所有章节只通过这里声明的 key 取数，不在各自文件里硬编码文件名。
新增一条序列 = 加一行 SeriesSpec，无需改 analytics / sections / build。
字段均按 2026-12-07 生产数据实测表头填写。

两轴方向（v2，详见 contract.SeriesSpec）：

* ``stance`` = 高分位对应的**当下状态**（偏热/偏冷），所有序列都可给；
* ``odds``   = 高分位对应的**中期赔率**，只给项目内已有量化审计依据的 5 条，
  其余必须是 0（未验证）。这是硬红线：research/negative_results_backlog.md
  的 N1/N3/N4/N7 已把会员净持仓、尾盘贴水+隐波、顶底时点、极值共振的
  次日预测回测「全灭」，不许借复盘面板复活成新的预测器。

最容易被读反的两条（v1 曾把口径混用）：

* **破净率**：高 = 系统性悲观（状态偏冷），但历史上与历次大底重合、
  长期赔率较好（赔率偏有利）。两件事同时成立，不是「搞反了」。
* **持仓 PCR**：A 股为**顺周期**，高 = 情绪偏热/位置偏高（状态偏热），
  低 = 已在底部区域且其后 60 日收益更好（高 PCR 赔率偏差）。与美股
  教科书的反向解读相反，见 web/mood.js 的 pcr 事实卡。
"""
from __future__ import annotations

from workbench.review.contract import SeriesSpec

SPECS: tuple[SeriesSpec, ...] = (
    # ---- 宽度与参与（票 / 钱 / 累积线）----
    SeriesSpec("adv_share", "mood_arms.csv", "adv_share", "上涨家数占比", "宽度",
               stance=1, unit="%", note="每票一票，不看涨幅"),
    SeriesSpec("up_vol_share", "mood_arms.csv", "up_vol_share", "上涨股成交量占比", "宽度",
               stance=1, unit="%", note="钱的广度"),
    SeriesSpec("adv_amt_ratio", "mood_arms.csv", "adv_amt_ratio", "涨/跌成交额比", "宽度", stance=1),
    SeriesSpec("trin", "mood_arms.csv", "trin", "阿姆氏 TRIN", "宽度",
               stance=0, note="普涨/普跌日双向机械失真，故不给方向"),
    SeriesSpec("net_pct", "mood_breadth_advance.csv", "net_pct", "当日净广度", "宽度",
               stance=1, unit="pp"),
    SeriesSpec("breadth_score", "mood_breadth_advance.csv", "breadth_score", "宽度综合分", "宽度",
               stance=1, note="0–100 综合分；状态转移章节按 30/70 绝对阈值分档"),
    SeriesSpec("mcc_osc", "mood_breadth_advance.csv", "mcc_osc", "McClellan 摆动值", "宽度",
               stance=1, unit="pp", note="EMA19−EMA39 动能差，不等于当日涨跌家数"),
    SeriesSpec("mcc_sum", "mood_breadth_advance.csv", "mcc_sum", "McClellan 总和", "宽度", stance=1),
    SeriesSpec("bt_ema", "mood_breadth_advance.csv", "bt_ema", "Zweig 宽度推力 EMA10", "宽度",
               stance=1, unit="%", note="A 股阈值须本地重标定"),
    SeriesSpec("ad_line", "mood_breadth_extra.csv", "ad_line", "腾落线 ADL", "宽度",
               stance=1, note="只看斜率与指数分岔，绝对值无意义"),
    SeriesSpec("nh_nl", "mood_breadth_extra.csv", "nh_nl", "新高−新低", "宽度", stance=1),
    SeriesSpec("mom20_ratio", "mood_breadth_extra.csv", "mom20_ratio", "20 日动量广度", "宽度",
               stance=1, unit="%"),
    SeriesSpec("pct_above_ma200", "mood_breadth.csv", "pct_above_ma200", "站上 200 日线占比", "宽度",
               stance=1, unit="%"),
    SeriesSpec("pct_above_ma60", "mood_breadth.csv", "pct_above_ma60", "站上 60 日线占比", "宽度",
               stance=1, unit="%"),

    # ---- 拥挤度 ----
    SeriesSpec("top5_ratio", "mood_crowding.csv", "top5_ratio", "成交额前 5 占比", "拥挤",
               stance=0, unit="%", note="越高越靠少数票撑指数，属结构脆弱度，不直接映射冷热"),
    SeriesSpec("effective_n", "mood_crowding.csv", "effective_n", "有效股票数", "拥挤", stance=1),
    SeriesSpec("total_amt_yi", "mood_crowding.csv", "total_amt_yi", "全市场成交额", "拥挤",
               stance=1, unit="亿"),

    # ---- 价格 / 量能 ----
    SeriesSpec("hs300", "mood_confirm.csv", "hs300", "沪深 300", "价格", stance=1, unit="点"),
    SeriesSpec("amount_yi", "mood_confirm.csv", "amount_yi", "两市成交额", "价格", stance=1, unit="亿"),
    SeriesSpec("vol_ratio20", "mood_confirm.csv", "vol_ratio20", "量比 20 日", "价格", stance=1),
    SeriesSpec("rsi14", "mood_tech.csv", "rsi14", "沪深 300 RSI14", "价格", stance=1,
               note="超买只描述状态，不反向推赔率"),
    SeriesSpec("turnover_rate", "mood_turnover_rate.csv", "turnover_rate", "全市场换手率", "价格",
               stance=1, unit="%", note="2022 起沪市口径换算，绝对值有 10–20% 误差"),

    # ---- 波动率（高波动 = 压力高；但赔率方向未被验证，N1/N3 已灭）----
    SeriesSpec("rv20", "mood_confirm.csv", "rv20", "已实现波动 RV20", "波动率", stance=-1, unit="%"),
    SeriesSpec("vrp", "mood_confirm.csv", "vrp", "方差风险溢价 VRP", "波动率", stance=0, unit="pp",
               note="隐波−已实现，只作结构解释，不作预测"),
    SeriesSpec("qvix", "mood_confirm.csv", "qvix", "QVIX", "波动率", stance=-1, unit="%"),
    SeriesSpec("qvix_300etf", "mood_qvix.csv", "qvix_300etf", "QVIX 缓存(300ETF)", "波动率",
               stance=-1, unit="%", note="死源孤本：optbbs 不可达，禁删禁覆盖"),
    SeriesSpec("downside_share", "mood_confirm.csv", "downside_share", "下行占比", "波动率",
               stance=-1, unit="%"),
    SeriesSpec("iv_hs300", "own_iv.json", "hs300", "自建 IV · 沪深300", "波动率",
               stance=-1, unit="%", note="交易所官方期权反推", kind="own_iv"),
    SeriesSpec("iv_zz1000", "own_iv.json", "zz1000", "自建 IV · 中证1000", "波动率",
               stance=-1, unit="%", kind="own_iv"),
    SeriesSpec("iv_zz500", "own_iv.json", "zz500", "自建 IV · 中证500", "波动率",
               stance=-1, unit="%", kind="own_iv"),
    SeriesSpec("iv_50", "own_iv.json", "50", "自建 IV · 上证50", "波动率",
               stance=-1, unit="%", kind="own_iv"),
    SeriesSpec("iv_kcb", "own_iv.json", "kcb", "自建 IV · 科创50", "波动率",
               stance=-1, unit="%", note="官方 IV 缺失时用 RV20 代理", kind="own_iv"),

    # ---- 期权 PCR ----
    SeriesSpec("pcr", "mood_pcr.csv", "pcr", "ETF 期权持仓 PCR", "期权",
               stance=1, odds=-1,
               note="A 股顺周期：高 PCR=情绪偏热/位置偏高，低 PCR 对应底部",
               evidence="web/mood.js pcr 事实卡：低位对应底部区域且其后 60 日收益更好，"
                        "高位组偏弱；与美股反向解读相反"),
    SeriesSpec("pcr_hs300", "mood_pcr_hs300.csv", "hs300", "IO 沪深300 PCR", "期权",
               stance=1, note="只比分位，绝对值不可跨标的比；未单独审计赔率方向"),
    SeriesSpec("pcr_zz1000", "mood_pcr_zz1000.csv", "zz1000", "MO 中证1000 PCR", "期权",
               stance=1, note="只比分位，绝对值不可跨标的比；未单独审计赔率方向"),

    # ---- 杠杆与资金（注意各自截止日；lag_days 单位是交易观测点）----
    SeriesSpec("margin_bal", "mood_margin.csv", "margin_bal", "两融余额", "杠杆",
               stance=1, lag_days=1, unit="亿",
               note="T+1 发布；同步/状态指标非择时；水平长期上行（秩相关>0.85），"
                    "分位仅示高于过去——冷热参照 60 日增速（叙事卡口径）"),
    SeriesSpec("trade_amt_ratio", "mood_margin.csv", "trade_amt_ratio", "两融交易额占比", "杠杆",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("part_rate", "mood_margin.csv", "part_rate", "两融账户参与率", "杠杆",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("maintenance_ratio", "mood_margin.csv", "maintenance_ratio", "维持担保比例", "杠杆",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("safety_gap", "mood_margin.csv", "safety_gap", "两融安全垫缺口", "杠杆",
               stance=-1, lag_days=1, note="T+1"),
    SeriesSpec("divergence", "mood_margin.csv", "divergence", "杠杆/价格背离", "杠杆",
               stance=0, lag_days=1, note="T+1，同步指标非择时，无稳定方向"),
    SeriesSpec("idx_chg20", "mood_margin.csv", "idx_chg20", "指数 20 日变化", "杠杆",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("mnt_chg20", "mood_margin.csv", "mnt_chg20", "两融 20 日变化", "杠杆",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("etf_ratio", "mood_etf_ratio.csv", "ratio", "头部 300ETF 占比", "资金",
               stance=1, lag_days=1, unit="%", note="T+1"),
    SeriesSpec("etf_share_total", "etf_share_total.csv", "total_yi", "宽基ETF份额合计", "资金",
               stance=0, lag_days=1, unit="亿份",
               note="35 只宽基 ETF 份额；沪市交易所日频自 2018 回填，深市 TDX F10 cnfebd "
                    "日频回填约一年（逐份对账一致）；份额是状态量非资金额，"
                    "申赎主体不公开；季末口径另表"),
    SeriesSpec("etf_share_index", "etf_share_index.csv", "hs300", "宽基ETF份额·沪深300组", "资金",
               stance=0, lag_days=1, unit="亿份",
               note="此列仅沪深300组（指数分组表还有另外 6 组，见复盘章节）；"
                    "组内深市成分自 2025-12 起由 TDX 回填；不同 ETF 净值不同，份额相加不是资金额"),
    SeriesSpec("fund_position", "mood_fund_position.csv", "position", "基金股票仓位", "资金",
               stance=1, lag_days=5, unit="%", note="周频净值回归测算值，非真实持仓"),
    SeriesSpec("holder_net12", "mood_holder_change.csv", "net_amt_roll12", "股东净增持(滚动12月)", "资金",
               stance=1, lag_days=45, unit="亿", note="按公告日归档、金额为估算；方向性仍需后视验证"),
    SeriesSpec("repurchase12", "mood_repurchase.csv", "done_amt_roll12", "回购实施额(滚动12月)", "资金",
               stance=1, lag_days=45, unit="亿", note="按方案起始月归档；方向性仍需后视验证"),

    # ---- 压力与宏观 ----
    SeriesSpec("stress_level", "mood_cn_stress.csv", "level", "A 股压力水平", "压力",
               stance=-1, unit="z", note="状态层，不是抄底信号"),
    SeriesSpec("stress_fast", "mood_cn_stress.csv", "fast", "压力快变量(10日)", "压力",
               stance=-1, unit="项", note="0–11；分样本领先性不稳（30% vs 75%）"),
    SeriesSpec("stress_slow", "mood_cn_stress.csv", "slow", "压力慢变量(60日)", "压力",
               stance=-1, unit="项", note="0–11"),
    SeriesSpec("bond10", "mood_bond10.csv", "bond10", "10 年国债", "宏观",
               stance=0, lag_days=1, unit="%", note="利率下行对 A 股方向不稳健"),
    SeriesSpec("aaa_spread", "mood_aaa_spread.csv", "aaa_spread", "AAA5Y 信用利差", "宏观",
               stance=-1, lag_days=1, unit="bp", note="利差扩大=信用压力上行"),
    SeriesSpec("term_spread", "mood_term_spread.csv", "term_spread", "期限利差", "宏观",
               stance=0, lag_days=1, unit="bp", note="A 股压力方向不稳健"),
    SeriesSpec("shibor_3m", "mood_shibor_3m.csv", "shibor_3m", "SHIBOR 3M", "宏观",
               stance=-1, lag_days=1, unit="%", note="资金价格上行=流动性压力"),
    SeriesSpec("erp", "mood_erp_attrib.csv", "erp", "股权风险溢价", "宏观",
               stance=0, odds=1, unit="%",
               note="高分位=股相对债便宜；须用 bond_share（ERP 变动中债券端占比）"
                    "排除低利率造成的便宜错觉",
               evidence="web/mood.js ERP 股债归因卡 + research/顶底状态标签审计-20261129.md："
                        "风险溢价可识别「区域」不擅「那一天」（0.49~0.57）"),
    # 2026-12-13 更正：原 bond_pct 规格名为「ERP 变动中债券端占比」，实际指向的列是
    # pct_rank(bond10)（收益率自身分位），名不副实；改读真正的 bond_share 列
    # （近 250 日 ΔERP 中利率下行的贡献占比，mood_core.py 产出）。
    SeriesSpec("bond_share", "mood_erp_attrib.csv", "bond_share", "ERP 变动中债券端占比", "宏观",
               stance=0, unit="%",
               note="近250日 ΔERP 中利率下行贡献占比；≥60% 且股端未变便宜=低利率便宜错觉"
                    "（mood_core ERP_ILLUSION_SHARE 口径）；归因用，不单独给方向"),
    SeriesSpec("below_net_ratio", "mood_below_net.csv", "below_net_ratio", "破净率", "宏观",
               stance=-1, odds=1, lag_days=1, unit="%",
               note="高=系统性悲观（状态偏冷）；同时是历史大底特征（赔率偏有利），"
                    "给的是赔率不是时点，可长期钝化",
               evidence="research/顶底状态标签审计-20261129.md：高分位偏底有效，"
                        "高端 93.6 命中区间底 56.2% vs 基准 30.5%（1.84×）；web/mood.js 破净率卡"),
    SeriesSpec("m1m2_gap", "mood_m1m2.csv", "gap", "M1-M2 剪刀差", "宏观",
               stance=1, lag_days=45, unit="pp", note="月频；2024 年统计口径调整，前后不可比"),

    # ---- 顶底层 ----
    SeriesSpec("bottom_score", "mood_turning.csv", "bottom_score", "底部共振度", "顶底",
               stance=-1, odds=1, note="高分位=市场处底部区域（状态偏冷）、中期赔率较好",
               evidence="research/顶底状态标签审计-20261129.md 区间底标签 + web/mood.js 底部共振卡；"
                        "能识别区域不擅时点"),
    SeriesSpec("top_score", "mood_turning.csv", "top_score", "顶部共振度", "顶底",
               stance=1, odds=-1, note="高分位=市场偏热、赔率转差；可长期钝化",
               evidence="research/顶底状态标签审计-20261129.md 区间顶标签"),
    SeriesSpec("bc_dd", "mood_turning.csv", "bc_dd", "底部回撤", "顶底",
               stance=0, unit="%", note="回撤幅度本身不含方向结论"),
)

BY_KEY = {s.key: s for s in SPECS}

# 赔率轴只在这些有项目内审计依据的序列上成立；章节/前端据此显式标「未验证」。
ODDS_VERIFIED_KEYS = tuple(s.key for s in SPECS if s.odds)

# 赔率轴的需求分级（v1，2026-12-09 研究引擎接入时新增）：
#   strong = 产品上有赔率断言/需要审计结论；weak = 只有方向先验；none = 状态量，不适用。
# 这不是"已验证"；验证结果只看 data/odds_audit.json 的 verdict。
ODDS_SCOPE: dict[str, str] = {
    "below_net_ratio": "strong",
    "erp": "strong",
    "bottom_score": "strong",
    "top_score": "strong",
    "pcr": "strong",
    "safety_gap": "strong",
    "mnt_chg20": "weak",
    "part_rate": "weak",
    "fund_position": "weak",
}


def odds_scope(key: str) -> str:
    """返回 none / weak / strong；未登记一律 none，不在展示层临时发明口径。"""
    scope = ODDS_SCOPE.get(key, "none")
    if scope not in ("none", "weak", "strong"):
        raise ValueError(f"{key}: 非法 odds_scope {scope!r}")
    return scope


# 相关性破裂只在这些「同属一个故事」的配对里找，避免全组合碰出伪相关。
DIVERGENCE_PAIRS: tuple[tuple[str, str], ...] = (
    ("adv_share", "up_vol_share"),
    ("net_pct", "mcc_osc"),
    ("pct_above_ma200", "top5_ratio"),
    ("iv_hs300", "vrp"),
    ("pcr_hs300", "pcr_zz1000"),
    ("margin_bal", "idx_chg20"),
    ("stress_level", "below_net_ratio"),
    ("hs300", "breadth_score"),
    ("rv20", "qvix"),
)

# 跨市场「故事」视图（v3）：与 ``SeriesSpec.group`` 正交，不是第二套分类。
#
# * ``group`` 是**互斥**的序列分类（10 组，和恰为 63），用于证据表/血缘表的分组与筛选；
# * ``story`` 是**跨组**的阅读视角（5 个），成员可重叠（``pcr`` 同时属于估值与期权结构）、
#   **不可求和**；它只回答「这几条序列今天讲的是不是同一个故事」。
#
# 每条 story 显式声明 ``groups``（取自哪些互斥分组）与 ``keys``（成员），
# 让「故事 ≠ 分组」在数据结构上可见，而不是靠两个同名词组骗过读者。
STORY_GROUPS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("估值/赔率", "便宜是不是真的便宜", ("宏观", "顶底", "期权"),
     ("below_net_ratio", "erp", "bottom_score", "pcr")),
    ("参与/宽度", "多数票有没有参与", ("宽度",),
     ("adv_share", "up_vol_share", "net_pct", "breadth_score", "pct_above_ma200")),
    ("波动/压力", "风险定价是否同步", ("波动率", "压力"),
     ("rv20", "qvix", "iv_hs300", "stress_level")),
    ("杠杆/资金", "增量资金是否跟随", ("杠杆", "资金"),
     ("margin_bal", "mnt_chg20", "part_rate", "etf_ratio")),
    ("期权结构", "三标的 PCR 是否同向", ("期权",),
     ("pcr", "pcr_hs300", "pcr_zz1000")),
)

# 导入即校验：story 是「视图」不是分类，写错就该在 import 时炸，而不是在页面上看起来像分类。
_GROUP_NAMES = {s.group for s in SPECS}
_SPEC_KEYS = {s.key for s in SPECS}
for _story, _question, _groups, _keys in STORY_GROUPS:
    if len(_keys) < 2:
        raise ValueError(f"story {_story}: 至少要有 2 个成员")
    if not set(_groups) <= _GROUP_NAMES:
        raise ValueError(f"story {_story}: groups={_groups} 不在 catalog.group 里")
    if not set(_keys) <= _SPEC_KEYS:
        raise ValueError(f"story {_story}: 成员不在 catalog.SPECS 里")
