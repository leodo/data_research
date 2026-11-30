# -*- coding: utf-8 -*-
"""项目根与常用目录的唯一来源。

所有模块通过本文件取路径，禁止再用 Path(__file__).parent 推算 data/ 等目录，
否则文件一移动就会读写到错误位置。

测试 / 演练隔离：
    设置环境变量 WORKBENCH_DATA 可把 DATA 指到另一个目录（默认 ROOT/data）。
    只接受已存在的目录，且不能是项目根或其父目录，避免误把根目录当数据目录。
    该开关只影响 data/，不改变 ROOT / WEB / VENDOR / REPORTS / DOCS。
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
VENDOR = ROOT / "vendor"
REPORTS = ROOT / "reports"
DOCS = ROOT / "docs"


def _resolve_data() -> Path:
    raw = os.environ.get("WORKBENCH_DATA", "").strip()
    if not raw:
        return ROOT / "data"
    p = Path(raw).expanduser()
    p = (ROOT / p).resolve() if not p.is_absolute() else p.resolve()
    if not p.exists():
        raise RuntimeError(f"WORKBENCH_DATA 不存在：{p}")
    if not p.is_dir():
        raise RuntimeError(f"WORKBENCH_DATA 不是目录：{p}")
    if p == ROOT or p in ROOT.parents:
        raise RuntimeError(f"WORKBENCH_DATA 不能指向项目根或其父目录：{p}")
    return p


DATA = _resolve_data()
