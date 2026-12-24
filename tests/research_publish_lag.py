# -*- coding: utf-8 -*-
"""publish_lag 面板截断契约测试：验证 + cutoff 计算 + 截断行为，零网络。

2026-12-12 用户批准：仅 bond10/shibor_3m/fund_position 三条设 publish_lag，
panel.load_series 按交易日历回退截断；其余 68 条 publish_lag=0 行为不变。

运行：python -m tests.research_publish_lag
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.research import panel as P
from workbench.research.registry import BY_KEY, SeriesSpec

# 合成交易日历（9 个交易日，跳过 12-05/06 周末），用于确定性 cutoff 测试。
_CAL = ["20261201", "20261202", "20261203", "20261204", "20261207",
        "20261208", "20261209", "20261210", "20261211"]


def _check_validation(s: Suite) -> None:
    s.section("1/4 publish_lag 验证与 registry 一致性")
    # 默认 0（向后兼容）：不传 publish_lag 时不得改变既有构造。
    sp = SeriesSpec(key="t0", name="t", group="g", file="f", field="x")
    s.check("默认 publish_lag=0（向后兼容）", sp.publish_lag == 0)
    # 负值拒绝。
    try:
        SeriesSpec(key="tn", name="t", group="g", file="f", field="x",
                   publish_lag=-1)
        raised = False
    except ValueError:
        raised = True
    s.check("publish_lag<0 抛 ValueError", raised)
    # registry 覆盖表恰为三条。
    from workbench.research import registry as R
    s.check("registry._PUBLISH_LAG 恰为三条",
            R._PUBLISH_LAG == {"bond10": 1, "shibor_3m": 1, "fund_position": 5},
            str(R._PUBLISH_LAG))
    # BY_KEY 反映；其余 68 条为 0。
    s.check("BY_KEY 三条 publish_lag 与声明 lag 一致",
            all(BY_KEY[k].publish_lag == BY_KEY[k].lag
                for k in ("bond10", "shibor_3m", "fund_position")))
    n_nonzero = sum(1 for sp in BY_KEY.values() if sp.publish_lag > 0)
    s.check("全表仅 3 条 publish_lag>0（其余 68 条=0）",
            n_nonzero == 3 and len(BY_KEY) == 71, f"nonzero={n_nonzero}")


def _check_cutoff(s: Suite) -> None:
    s.section("2/4 _publish_cutoff 交易日历回退（注入已知日历）")
    saved = P._CAL_TAGS
    try:
        P._CAL_TAGS = list(_CAL)
        a = pd.Timestamp("2026-12-11")
        s.check("lag=0 → as_of 本身",
                P._publish_cutoff(a, 0) == a)
        s.check("lag=1 → 回退 1 个交易日（12-10）",
                P._publish_cutoff(a, 1) == pd.Timestamp("2026-12-10"))
        s.check("lag=5 → 回退 5 个交易日（12-04，跳过周末）",
                P._publish_cutoff(a, 5) == pd.Timestamp("2026-12-04"))
        # 无日历 → 退化为自然日。
        P._CAL_TAGS = []
        s.check("无日历时退化为自然日截断",
                P._publish_cutoff(a, 1) == pd.Timestamp("2026-12-10"))
        # 日历早于 as_of 的范围裁剪：as_of 之前的交易日才参与。
        P._CAL_TAGS = ["20261201", "20261202"]
        s.check("as_of 之后的日历日不参与回退",
                P._publish_cutoff(pd.Timestamp("2026-12-02"), 1)
                == pd.Timestamp("20261201"))
    finally:
        P._CAL_TAGS = saved


def _check_load_series_truncation(s: Suite) -> None:
    s.section("3/4 load_series 合成数据截断（确定性）")
    saved = P._CAL_TAGS
    tmp = tempfile.mkdtemp()
    try:
        P._CAL_TAGS = list(_CAL)
        # 合成序列：9 个交易日，值 1..9。
        dates = pd.to_datetime([f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in _CAL])
        pd.DataFrame({"date": dates, "value": range(1, 10)}).to_csv(
            Path(tmp) / "synth.csv", index=False)
        last = pd.Timestamp("2026-12-11")

        def _load(pl: int) -> pd.Series:
            spec = SeriesSpec(key="synth", name="合成", group="测试",
                              file="synth.csv", field="value",
                              publish_lag=pl)
            return P.load_series(spec, data_dir=tmp, as_of=last)

        s.check("publish_lag=0 → 看到末日（值 9）",
                _load(0).index.max() == last and _load(0).iloc[-1] == 9.0)
        s.check("publish_lag=1 → 藏起末日，看到 12-10（值 8）",
                _load(1).index.max() == pd.Timestamp("2026-12-10")
                and _load(1).iloc[-1] == 8.0)
        s.check("publish_lag=5 → 看到 12-04（值 4）",
                _load(5).index.max() == pd.Timestamp("2026-12-04")
                and _load(5).iloc[-1] == 4.0)
        s.check("截断只藏尾部、不改动已见值（重叠日期逐位相同）",
                _load(1).equals(
                    _load(0).loc[_load(0).index <= pd.Timestamp("2026-12-10")]))
    finally:
        P._CAL_TAGS = saved


def _check_real_series(s: Suite) -> None:
    s.section("4/4 真实三条集成：末日被藏、其余不动")
    # 2026-12-25 CI 无数据适配：三条真实序列全空（CI clone data/ 仅 trial_log.json）时
    # 逐条 FAIL 是环境噪音而非口径回归；整节 SKIP 同 research_cost_layer 口径。
    # 本地有数据时序列非空照旧断言，不放宽生产门禁。
    _series = {k: P.load_series(BY_KEY[k], as_of=None)
               for k in ("bond10", "shibor_3m", "fund_position")}
    if all(v.empty for v in _series.values()):
        print("  SKIP  三条真实序列全空（CI 无 data/），真实序列集成跳过")
        return
    for k in ("bond10", "shibor_3m", "fund_position"):
        spec = BY_KEY[k]
        s_all = _series[k]
        if s_all.empty:
            s.check(f"{k} 非空", False, "空序列")
            continue
        last = s_all.index.max()
        s_trunc = P.load_series(spec, as_of=last)
        s.check(f"{k}（pl={spec.publish_lag}）末日被藏",
                not s_trunc.empty and s_trunc.index.max() < last,
                f"last={last.date()} trunc={s_trunc.index.max().date() if not s_trunc.empty else None}")
    # 对照：publish_lag=0 的序列末日不动。
    for k in ("erp", "pcr"):
        spec = BY_KEY[k]
        s_all = P.load_series(spec, as_of=None)
        if s_all.empty:
            continue
        last = s_all.index.max()
        s_trunc = P.load_series(spec, as_of=last)
        s.check(f"{k}（pl=0）末日不动",
                not s_trunc.empty and s_trunc.index.max() == last)


def main() -> int:
    s = Suite("research publish_lag")
    _check_validation(s)
    _check_cutoff(s)
    _check_load_series_truncation(s)
    _check_real_series(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
