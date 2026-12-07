# -*- coding: utf-8 -*-
"""昨日判断 → 今日验证：即时状态迁移 + 长期概率校准台账。"""
from __future__ import annotations

from workbench.review import forecasts as F

TITLE = "判断结算"


def build(ctx) -> dict:
    settle = F.settle_observations(ctx)
    calib = F.calibration(ctx)
    changed = [r for r in settle["rows"] if r["verdict"] not in ("维持", "今日无对应观察项")]
    return {
        "title": TITLE,
        "settlement": settle, "calibration": calib,
        "n_changed": len(changed), "changed": changed[:6],
        "n_reports": len(ctx.reports),
        "method": "上一层为当日即时结算（不需前瞻）；下一层为 Brier 概率校准，"
                  "概率取自截至信息截止日的 PIT 历史基率，只结算已完结窗口",
        "disclaimer": calib.get("grade") or "样本不足，不下准不准结论",
    }
