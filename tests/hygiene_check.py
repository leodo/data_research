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
    # us_dark 30→40MB（2026-12-11）：保留机制（US_DARK_KEEP_DAYS=7，按 mtime 在 feed
    # 启动时清理）正常工作，但近 7 日快照实测 ~31MB（单日 1.4–8.6MB 波动），原 30MB
    # 预算（2026-12-01 设置、早于数据成熟）低于 7 天稳态。40MB 覆盖稳态留 ~28% 余量，
    # 仍能在日量结构性上涨时报警。DATA_LAYOUT「7 天约 23MB」估算同步偏旧。
    for sub, cap_mb in (("_snapshots", 80), ("us_dark", 40), ("own_iv", 40), ("_backup", 50)):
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
