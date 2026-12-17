# -*- coding: utf-8 -*-
"""章节插件注册表：新增一个章节 = 加一个模块 + 在这里加一行。"""
from __future__ import annotations

from workbench.review.contract import Section
from workbench.review.sections import (anomalies, audit, basis, breadth, capital, etf_share,
                                       evidence, factor_deep, hygiene, lineage, narrative, options,
                                       regimes, scorecard, structure, trajectory,
                                       verifiability, volatility)

SECTIONS: tuple[Section, ...] = (
    # ① 今天发生了什么
    Section("narrative", "叙事复盘", narrative.build, 5),
    Section("anomalies", "今日异常", anomalies.build, 10),
    # ② 账本：唯一的全量序列表，后面所有章节都是它的观点或引用
    Section("evidence", "两轴证据表", evidence.build, 30),
    # ③ 派生：结构、维度、资金、定价、状态、结算
    Section("structure", "结构解读", structure.build, 40),
    Section("breadth", "宽广度结构", breadth.build, 50),
    Section("volatility", "波动率结构", volatility.build, 60),
    Section("capital", "资金与杠杆归因", capital.build, 70),
    Section("etf_share", "宽基ETF份额", etf_share.build, 75),
    Section("basis", "升贴水期限结构", basis.build, 80),
    Section("options", "期权 PCR 结构", options.build, 90),
    Section("regimes", "状态转移", regimes.build, 100),
    Section("trajectory", "条件格轨迹", trajectory.build, 105),
    Section("scorecard", "判断结算", scorecard.build, 110),
    # ④ 口径与边界：元信息集中在末尾，不再夹在账本与结构之间
    Section("verifiability", "可验证性总览", verifiability.build, 118),
    Section("audit", "研究审计", audit.build, 120),
    Section("factor_deep", "因子深化", factor_deep.build, 122),
    Section("hygiene", "失真与降级标注", hygiene.build, 125),
    Section("lineage", "数据血缘", lineage.build, 130),
)

BY_KEY = {s.key: s for s in SECTIONS}
