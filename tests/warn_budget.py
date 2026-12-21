# -*- coding: utf-8 -*-
"""verify 告警预算（本地，有真实数据时运行）。

按原因分类计数，只允许持平或下降：
- provenance：出处未知（目标 0）
- tail：尾部未覆盖（当日数据未发布，允许少量）
- dead：死源尾部豁免（QVix，固定）
- sparse：稀疏源缺口（固定）
- registered：已登记的短缺口/插值（固定）
- hard：其他硬缺口（目标 0）

运行：python -m tests.warn_budget
      python -m tests.warn_budget --optional   # 无报告时跳过（CI 用）
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

from tests._harness import Suite

REPORT = Path(__file__).resolve().parents[1] / "data" / "_verify_report.json"

BUDGET = {
    "provenance": 0,
    "tail": 8,
    "dead": 4,
    "sparse": 2,
    # 2026-12-18 披露上调 6→7：industry_pe_sw_801950 源侧 era 洞（2017-01-23~2021-12-10，
    # SW 官方 API 直询 count=0，p18_repair_attempt R2 证实 / p18_repair_r4 重取一致）经
    # registry.py registered_gaps 登记进 verify 链，从 hard 移入 registered。
    "registered": 7,
    # 2026-12-21 升贴水批披露上调 2→6：futures_{if,ih,ic,im}_annual 四列到期日结构性空值
    # （当月合约到期日年化无定义，verify 报「主列内部空值」）；与既有 qvix/option_src_dce
    # 同性质，非脏数据。IM 列另有非空率结构性缺口入 nonempty 桶。
    "known": 6,
    # 2026-12-21 新增桶=5：IM（中证1000）2022-07-22 才上市，升贴水宽表 IM 四列与既有
    # futures_net_im 同因（2010 起建表、IM 段为空）报「主列非空率 ~26%」；结构性缺口，
    # 非预热度问题（futures_net_im 先例已按 WARN 容忍）。
    "nonempty": 5,
    # 2026-12-18 新增桶=1：option_src_sse 缓存窗口层 133 日超保留期 120（滚动清理失效的
    # 真实运维信号，预先存在；清理工具手动链未挂调度，见审查报告未做清单）。
    "window": 1,
    "hard": 0,
}


def classify(reason: str) -> str:
    if "出处未知" in reason:
        return "provenance"
    if "死源尾部豁免" in reason:
        return "dead"
    if "尾部" in reason:            # 先判死源，再判普通尾部；尾部文案也含“短缺口”
        return "tail"
    if "稀疏源缺口" in reason:
        return "sparse"
    if "短缺口" in reason or "已登记" in reason or "已插值登记" in reason:
        return "registered"
    if "主列内部空值" in reason or "样本过短" in reason:
        return "known"
    if "主列非空率" in reason:
        return "nonempty"
    if "窗口层" in reason:
        return "window"
    if "硬缺口" in reason:
        return "hard"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--optional", action="store_true", help="无报告时跳过")
    a = ap.parse_args()
    s = Suite("warn budget")
    if not REPORT.exists():
        if a.optional:
            print("[warn_budget] 无校验报告，跳过")
            return 0
        s.check("校验报告存在", False, str(REPORT))
        return s.finish()
    rep = json.loads(REPORT.read_text(encoding="utf-8"))
    counts = collections.Counter()
    for rec in (rep.get("entries") or {}).values():
        seen = set()
        for reason in rec.get("reasons") or []:
            cat = classify(reason)
            if cat not in seen:          # 同一条目同一分类只计一次
                counts[cat] += 1
                seen.add(cat)
    print(f"[warn_budget] FAIL={rep.get('n_fail', 0)} 分类计数={dict(counts)}")
    for cat, budget in BUDGET.items():
        s.check(f"{cat} <= {budget}", counts.get(cat, 0) <= budget, str(counts.get(cat, 0)))
    s.check("无未分类告警", counts.get("other", 0) == 0, str(counts.get("other", 0)))
    return s.finish()


if __name__ == "__main__":
    sys.exit(main())
