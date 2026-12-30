# -*- coding: utf-8 -*-
"""R7-01 build_mood 拆分契约：orchestrate 只保留 main，sources/panels 在 mood_core。"""
from __future__ import annotations

import ast
import tempfile
from pathlib import Path
from unittest import mock

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def _defs(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def main() -> int:
    s = Suite("mood split contract")
    core = ROOT / "workbench/pipeline/mood_core.py"
    entry = ROOT / "workbench/pipeline/build_mood.py"
    s.check("mood_core 存在", core.exists())
    defs = _defs(core)
    for fn in ("load_sources", "calc_rp", "make_panel", "write_output", "build_composite",
               "fetch_pcr_index", "pcr_hs300_day", "pcr_zz1000_day"):
        s.check(f"mood_core 含 {fn}", fn in defs, fn)
    s.check("入口只保留 main", _defs(entry) <= {"main"}, str(_defs(entry)))
    tree = ast.parse(entry.read_text(encoding="utf-8"))
    s.check("入口 import mood_core",
            any(isinstance(n, ast.ImportFrom) and (n.module or "").endswith("mood_core")
                for n in tree.body))

    # 纯源 fetcher 抽到 mood_sources；mood_core 重导出，REGISTRY 路径不变
    sources = ROOT / "workbench/pipeline/mood_sources.py"
    s.check("mood_sources 存在", sources.exists())
    src_defs = _defs(sources)
    for fn in ("fetch_fund_issue", "fetch_fund_index", "fetch_hs300", "fetch_bond_idx"):
        s.check(f"mood_sources 定义 {fn}", fn in src_defs, fn)
        s.check(f"mood_core 不再定义 {fn}（重导出）", fn not in defs, fn)
    import importlib
    mc = importlib.import_module("workbench.pipeline.mood_core")
    ms = importlib.import_module("workbench.pipeline.mood_sources")
    for fn in ("fetch_fund_issue", "fetch_fund_index", "fetch_hs300", "fetch_bond_idx"):
        s.check(f"{fn} 重导出为同一对象", getattr(mc, fn) is getattr(ms, fn))
    from workbench.registry import REGISTRY
    reg = {e["key"]: e for e in REGISTRY}
    for key in ("fund_issue", "fund_index", "hs300", "bond_idx"):
        rf = reg[key]["refetch"]
        s.check(f"{key} refetch 经 mood_core 可解析",
                getattr(importlib.import_module(rf[0]), rf[1]) is getattr(ms, rf[1]))

    # PCR 晚到追补：由 core.get_or_fetch 的日期门控统一处理（pcr_max_age_hours 已并入）
    src = core.read_text(encoding="utf-8")
    s.check("PCR 使用日期门控", 'get_or_fetch("pcr", fetch_pcr, max_age_hours=12' in src
            and "retry_hours=0.5" in src and "def pcr_max_age_hours" not in src)

    # 情绪步探针：2026-12-18 级联修复后只看主产物 mood_data.json 的 data_date。
    # 全市场 mood_pcr.csv 结构性 T+1（末行恒落后一个交易日），旧 min(主产物,三PCR)
    # 让 mood 每小时判 stale 并拖动 11 个派生步小时级重跑、反复污染 composite 冻结基线。
    from workbench.entry import start_site as ss
    with tempfile.TemporaryDirectory() as td:
        Path(td, "mood_pcr.csv").write_text("date,pcr\n2026-12-01,1.2\n", encoding="utf-8")
        Path(td, "mood_data.json").write_text('{"data_date":"2026-12-02"}', encoding="utf-8")
        with mock.patch.object(ss, "DATA", td):
            s.check("情绪探针取主产物日期（PCR 结构性滞后不再拖动）",
                    ss._p_mood() == "2026-12-02", str(ss._p_mood()))
        step = next(x for x in ss.STEPS if x["key"] == "mood")
        s.check("情绪步使用新探针", step["probe"] is ss._p_mood)

    # 风格 PCR（IO/MO）不进探针：主产物自判，PCR 滞后由 mood 日频重建吸收
    with tempfile.TemporaryDirectory() as td:
        for name in ("mood_pcr.csv", "mood_pcr_hs300.csv", "mood_pcr_zz1000.csv"):
            Path(td, name).write_text("date,v\n2026-12-02,0.7\n", encoding="utf-8")
        Path(td, "mood_data.json").write_text('{"data_date":"2026-12-02"}', encoding="utf-8")
        with mock.patch.object(ss, "DATA", td):
            s.check("三条 PCR 都到位时探针为当日", ss._p_mood() == "2026-12-02", str(ss._p_mood()))
        Path(td, "mood_pcr_zz1000.csv").write_text("date,v\n2026-12-01,0.7\n", encoding="utf-8")
        with mock.patch.object(ss, "DATA", td):
            s.check("风格 PCR 落后时探针不回退（主产物自判）",
                    ss._p_mood() == "2026-12-02", str(ss._p_mood()))

    for key, start in (("pcr_hs300", "2019-12-23"), ("pcr_zz1000", "2022-07-22")):
        e = reg.get(key) or {}
        s.check(f"{key} 登记为日频源", e.get("freq") == "D" and e.get("start") == start,
                f"freq={e.get('freq')} start={e.get('start')}")
        s.check(f"{key} 有逐日 L3 校验", bool(e.get("l3")) and e.get("refetch", [None, None, None])[2] == "daily")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
