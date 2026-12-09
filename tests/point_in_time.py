# -*- coding: utf-8 -*-
"""点时行业历史契约测试：独立断言，不复制生产逻辑。"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, patched
from workbench.pipeline import build_sector_hist as H


def main() -> int:
    s = Suite("point-in-time")

    # 1) 真实产物存在且结构正确（新 clone / CI 无数据时只跑下面的纯逻辑断言）
    p = Path("data/sw_industry_hist.json")
    if not p.exists():
        print("  SKIP  点时产物依赖检查（本地无 data/sw_industry_hist.json）")
        d = None
    else:
        s.check("点时产物存在", True)
        d = json.loads(p.read_text(encoding="utf-8"))
    if d is not None:
        s.check("顶层键齐全",
                all(k in d for k in ("meta", "prefix_to_industry", "hist")))
        s.check("meta 有覆盖率", "coverage_2015" in d["meta"])
        s.check("覆盖达标", d["meta"]["coverage_2015"] >= 0.9,
                str(d["meta"]["coverage_2015"]))
        s.check("31 个一级前缀", len(d["prefix_to_industry"]) == 31,
                str(len(d["prefix_to_industry"])))
        s.check("行业码都是 801 一级",
                all(str(v).startswith("801") for v in d["prefix_to_industry"].values()))

    # 2) 点时查询：查已知股票，按 start_date 边界取当日行业
    q = H.IndustryAt(d) if d is not None else None
    # 构造最小样本验证 bisect 边界（独立数据，不读生产产物）
    mini = {"hist": {"000001": [["2000-01-01", "801010"],
                                ["2020-01-01", "801780"]]}}
    mq = H.IndustryAt(mini)
    s.check("边界前取旧行业", mq.at("000001", "2019-12-31") == "801010")
    s.check("边界当日取新行业", mq.at("000001", "2020-01-01") == "801780")
    s.check("边界后取新行业", mq.at("000001", "2025-01-01") == "801780")
    s.check("早于首条返回 None", mq.at("000001", "1999-01-01") is None)
    s.check("未知股票返回 None", mq.at("999999", "2020-01-01") is None)
    s.check("None 行业不误判",
            H.IndustryAt({"hist": {"000002": [["2020-01-01", None]]}})
            .at("000002", "2021-01-01") is None)

    # 3) 真实股票：宁德时代 2015 年无分类（当时未上市/未归入），2020 是电力设备。
    # 若用当前成分回算 2015（旧逻辑），会错误地把 300750 归入电力设备。
    if q is not None:
        s.check("300750 2015 无前视", q.at("300750", "2015-06-01") is None,
                str(q.at("300750", "2015-06-01")))
        s.check("300750 2020 电力设备",
                q.at("300750", "2020-06-01") == "801730",
                str(q.at("300750", "2020-06-01")))
        s.check("000001 长期银行", q.at("000001", "2020-06-01") == "801780")

    # 4) 陈旧判定
    import datetime
    today = datetime.date(2026, 12, 10)
    s.check("无缓存视为陈旧", H.is_stale(None, today))
    s.check("今日缓存不陈旧",
            not H.is_stale({"meta": {"as_of": "2026-12-10 00:00:00"}}, today))
    s.check("超期缓存视为陈旧",
            H.is_stale({"meta": {"as_of": "2026-11-01 00:00:00"}}, today))

    # 5) 派生层已接入点时（源码断言，防止回退到当前成分）
    src = Path("workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("派生层用 points 查询", "q.at(code_to_key[code]" in src)
    s.check("派生层输入含点时历史", "build_sector_hist.ensure" in src)
    s.check("派生层剔除无行业行", 'dropna(subset=["p_chase", "p_spike", "p_amt", "industry"])' in src)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
