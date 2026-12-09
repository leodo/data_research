# -*- coding: utf-8 -*-
"""复权价与退市池契约测试：独立断言，不复制生产逻辑。"""
from __future__ import annotations

import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.pipeline import build_adj_close as A
from workbench.pipeline import build_delisted as D


@contextmanager
def isolated_dirs(module, *attrs):
    """测试期把模块的目录常量指向临时目录，结束后严格还原。"""
    old = {a: getattr(module, a) for a in attrs}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for a in attrs:
            setattr(module, a, root / a)
        try:
            yield root
        finally:
            for a, v in old.items():
                setattr(module, a, v)


def main() -> int:
    s = Suite("adj-contract")

    # 1) 已知结论：腾讯 qfq 减法复权会产生负价，hfq 不会（硬编码实测事实）
    s.check("qfq 负价事实被记录",
            "减法复权" in Path("workbench/pipeline/build_adj_close.py").read_text(encoding="utf-8"))
    s.check("使用 hfq 而非 qfq",
            'adjust="hfq"' in Path("workbench/pipeline/build_adj_close.py").read_text(encoding="utf-8"))

    # 2) 质量判定是独立可测的纯函数（不复刻生产逻辑）
    good = pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "close": [1.0, 1.1]})
    neg_df = pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "close": [1.0, -0.2]})
    gap_df = pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "close": [1.0, 2.2]})
    s.check("hfq 正常样本通过", A.quality_reason(good) is None)
    s.check("hfq 负价被拒", A.quality_reason(neg_df) == "nonpositive")
    s.check("hfq 跳空被拒", A.quality_reason(gap_df) == "gap")
    s.check("退市池允许跳空（保留并标记）", D.quality_reason(gap_df) is None)
    s.check("退市池拒绝负价", D.quality_reason(neg_df) == "nonpositive")
    s.check("跳空日期可机读", D.gap_dates(gap_df)[0]["date"] == "2024-01-03")

    # 3) 隔离与自愈：临时目录里验证 repair_cache 不会漏掉 bj / 坏文件
    with isolated_dirs(A, "ADIR", "QUARANTINE"):
        A.ADIR.mkdir(parents=True, exist_ok=True)
        (A.ADIR / "good.csv").write_text("date,close\n2024-01-02,1.0\n", encoding="utf-8")
        (A.ADIR / "bj1.csv").write_text("date,close\n2024-01-02,1.0\n", encoding="utf-8")
        (A.ADIR / "bad1.csv").write_text("date,close\n2024-01-02,1.0\n2024-01-03,-2.0\n", encoding="utf-8")
        counts = A.repair_cache()
        s.check("repair 隔离 bj", counts.get("bj") == 1, str(counts))
        s.check("repair 隔离负价", counts.get("nonpositive") == 1, str(counts))
        s.check("repair 保留好文件", [f.name for f in A.ADIR.glob("*.csv")] == ["good.csv"])

    # 4) 已落盘的复权缓存全量扫描（新 clone / CI 无数据时跳过）
    adj_dir = Path("data/stock_daily_adj")
    files = list(adj_dir.glob("*.csv"))
    if len(files) >= 3:
        s.check("有复权缓存样本", True, str(len(files)))
        s.check("无北交所残留", not [f for f in files if f.name.startswith("bj")])
        checked = neg = gaps = 0
        for fp in files:
            d = pd.read_csv(fp)
            if d.empty or "close" not in d:
                continue
            checked += 1
            if (d["close"] <= 0).any():
                neg += 1
            r = d["close"] / d["close"].shift(1) - 1
            if r.abs().max() > 0.5:
                gaps += 1
        s.check("hfq 无负价", neg == 0, f"负价文件 {neg}/{checked}")
        s.check("hfq 无极端跳空", gaps == 0, f"跳空文件 {gaps}/{checked}")
        # 300750 实测：不复权 -41.82% 跳空，hfq 修正为 -14.37%
        p = adj_dir / "sz300750.csv"
        if p.exists():
            d = pd.read_csv(p)
            r = (d["close"] / d["close"].shift(1) - 1).min()
            s.check("300750 hfq 无 -41% 跳空", r > -0.25, f"{r*100:.1f}%")
    else:
        print("  SKIP  复权缓存依赖检查（本地无 stock_daily_adj 数据）")

    # 4) 新鲜度容差：避免每日全量重抓
    cutoff = A._fresh_cutoff()
    s.check("新鲜度截止非自然日", len(cutoff) == 8, cutoff)

    # 5) 退市池：名单存在、字段完整、与共享层隔离（无数据时跳过）
    lp = Path("data/delisted/list.json")
    qp = Path("data/delisted/quality.json")
    available = list(Path("data/delisted").glob("*.csv"))
    if lp.exists():
        obj = json.loads(lp.read_text(encoding="utf-8"))
        s.check("退市名单存在", True)
        s.check("名单有成员", len(obj.get("members", {})) > 300,
                str(len(obj.get("members", {}))))
        sample = next(iter(obj["members"].values()))
        s.check("成员含退市日期", "delist_date" in sample)
        s.check("成员含交易所", "exchange" in sample)

        # 6) 退市质量报告：负价已隔离，极端跳空显式标记（不静默丢弃）
        s.check("退市质量报告存在", qp.exists())
        if qp.exists():
            q = json.loads(qp.read_text(encoding="utf-8"))
            sus = q.get("suspicious", {})
            s.check("跳空清单非空", len(sus) > 0, str(len(sus)))
            s.check("跳空记录含日期", all(
                bool(v) and "date" in v[0] for v in sus.values()))
        s.check("退市可用池非空", len(available) >= 300, str(len(available)))
        neg_delisted = 0
        for fp in available:
            d = pd.read_csv(fp)
            if not d.empty and (d["close"] <= 0).any():
                neg_delisted += 1
        s.check("退市池无负价", neg_delisted == 0,
                f"负价文件 {neg_delisted}/{len(available)}")
        s.check("退市坏文件隔离区存在", Path("data/delisted_bad").exists())
        s.check("复权坏文件隔离区存在", Path("data/stock_daily_adj_bad").exists())
    else:
        print("  SKIP  退市池依赖检查（本地无 data/delisted）")
    s.check("退市目录独立于共享层", str(D.ADIR).endswith("delisted"))
    s.check("复权目录独立于共享层", str(A.ADIR).endswith("stock_daily_adj"))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
