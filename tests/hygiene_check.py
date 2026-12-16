# -*- coding: utf-8 -*-
"""data/ 卫生：不允许脚本/字节码混入产物目录；迁移备份单独计数。

运行：python -m tests.hygiene_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

DATA = Path(__file__).resolve().parents[1] / "data"


def main() -> int:
    s = Suite("hygiene check")
    py = [p for p in DATA.rglob("*.py")]
    pyc = [p for p in DATA.rglob("*.pyc")] + [p for p in DATA.rglob("__pycache__")]
    bak = [p for p in DATA.rglob("*.bak")]
    s.check("data 无 .py 脚本", not py, str([str(p) for p in py[:3]]))
    s.check("data 无字节码/__pycache__", not pyc, str([str(p) for p in pyc[:3]]))
    # 迁移备份允许临时存在，但必须可枚举，不能混成常规数据
    s.check("迁移备份可枚举（≤20）", len(bak) <= 20, f"{len(bak)} 个")
    for pat, cap in (("*.log", 30), ("*.err", 10), ("*.png", 20), ("*.tmp.*", 0)):
        fs = list(DATA.rglob(pat))
        s.check(f"{pat} ≤ {cap}", len(fs) <= cap, f"{len(fs)} 个")
    # us_dark 40→48MB（2026-12-12）：保留机制（US_DARK_KEEP_DAYS=7，按 mtime 在
    # feed 启动时清理）**已验证正常工作**——8 个快照的 mtime 全在 7 天窗口内
    # （D−7 至 D 的边界效应下最多可存在 8 个文件），清理没坏。涨的是稳态：
    # 近 7 个完整日实测单日 1.39–8.56MB、均值 5.29MB/日，8 文件共 41.44MB
    # （含当日仍在写入的快照，日终可达 ~45MB）。原 40MB（2026-12-11 设，
    # 基于当时 ~31MB 稳态）低于新稳态。48MB 对 41.4–45MB 留 ~7–16% 余量，
    # 仍能在日量结构性上涨时报警——若日均持续超过 ~6MB 需重评上限。
    # DATA_LAYOUT / FEATURES 的「7 天约 23MB」估算同步更新。
    # 2026-12-17 us_dark 48→64MB：日快照增速上行（实测稳态 48.9MB，7 天保留制不变）；
    # 披露见提交 dfed91f 后续治理提交说明。
    for sub, cap_mb in (("_snapshots", 80), ("us_dark", 64), ("own_iv", 40), ("_backup", 50)):
        p = DATA / sub
        mb = (sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1048576
              if p.exists() else 0)
        s.check(f"{sub} ≤ {cap_mb}MB", mb <= cap_mb, f"{mb:.1f}MB")
    snaps = DATA / "us_dark" / "snapshots"
    raw = list(snaps.glob("*.jsonl")) if snaps.exists() else []
    s.check("暗盘快照已 gzip（无未压缩 .jsonl）", not raw, str([p.name for p in raw[:3]]))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
