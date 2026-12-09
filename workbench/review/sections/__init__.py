# -*- coding: utf-8 -*-
"""章节插件注册表：新增一个章节 = 加一个模块 + 在这里加一行。"""
from __future__ import annotations

from workbench.review.contract import Section
from workbench.review.sections import (anomalies, audit, basis, breadth, capital, etf_share,
                                       evidence, hygiene, lineage, narrative, options,
                                       regimes, scorecard, structure, volatility)

SECTIONS: tuple[Section, ...] = (
    Section("narrative", "叙事复盘", narrative.build, 5),
    Section("anomalies", "今日异常", anomalies.build, 10),
    Section("scorecard", "判断结算", scorecard.build, 20),
    Section("evidence", "两轴证据表", evidence.build, 30),
    Section("audit", "研究审计", audit.build, 32),
    Section("structure", "结构解读", structure.build, 35),
    Section("hygiene", "失真与降级标注", hygiene.build, 40),
    Section("breadth", "宽广度结构", breadth.build, 50),
    Section("volatility", "波动率结构", volatility.build, 60),
    Section("capital", "资金与杠杆归因", capital.build, 70),
    Section("etf_share", "宽基ETF份额", etf_share.build, 75),
    Section("basis", "升贴水期限结构", basis.build, 80),
    Section("options", "期权 PCR 结构", options.build, 90),
    Section("regimes", "状态转移", regimes.build, 100),
    Section("lineage", "数据血缘", lineage.build, 110),
)

BY_KEY = {s.key: s for s in SECTIONS}
