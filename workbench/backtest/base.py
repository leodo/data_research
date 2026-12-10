# -*- coding: utf-8 -*-
"""回测底座消费者守卫（W3 Phase 2）。

设计依据：``docs/design/BACKTEST_BASE_OPS.md`` §3（新鲜度契约）、§6（消费者契约）、
§7（失败与安全）。

职责边界
--------
- **只读** ``data/base_assets_status.json``；不扫描底座数据目录、不写任何文件、
  不联网、不删改数据。状态由 :mod:`workbench.entry.base_assets` 维护（Phase 0/2）。
- 回测 / 研究脚本在入口调一次 :func:`assert_fresh`，stale 时抛 :class:`StaleBaseError`；
  允许显式放宽 ``allow_stale_days``，但返回记录里会带上实际使用的限值，便于报告
  复现「当时用了多宽松的口径」。
- 缺状态文件 / 状态损坏 / schema 不符时抛 :class:`BaseAssetsStatusError` 并给出
  重建命令，**绝不静默跳过新鲜度校验**（设计 §6：缺状态必须明确报错）。
- :func:`load_adj` 先过新鲜度守卫再读 CSV；路径只接受 ``sh/sz/bj + 6 位数字``，
  拒绝路径穿越。

用法::

    from workbench.backtest.base import assert_fresh, load_adj

    assert_fresh("stock_daily_adj")            # 默认允许落后 3 个交易日
    df = load_adj("sh600000")                  # 守卫 + 读 data/stock_daily_adj/sh600000.csv
    df = load_adj("sh600000", allow_stale_days=7)   # 显式放宽（报告须注明）
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from workbench.paths import DATA

#: 状态文件 schema（与 workbench.entry.base_assets.SCHEMA 对齐）
SCHEMA = 1
STATUS_NAME = "base_assets_status.json"
ADJ_DIR = "stock_daily_adj"
ADJ_COLUMNS: tuple[str, ...] = ("date", "close")

#: 资产 key（与设计 §3、base_assets_status.json 的 assets keys 一致）
ADJ = "stock_daily_adj"
DELISTED = "delisted"
SECTOR_HIST = "sw_industry_hist"
SECTOR_CONS = "sw_industry_cons"
ASSETS: tuple[str, ...] = (ADJ, DELISTED, SECTOR_HIST, SECTOR_CONS)

#: 默认允许滞后：设计 §3（adj 按交易日，其余自然日）。
#: tests/base_assets.py 会断言与 workbench.entry.base_assets.MAX_LAG 一致，防止两处漂移。
MAX_LAG: dict[str, int] = {ADJ: 3, DELISTED: 45, SECTOR_HIST: 45, SECTOR_CONS: 45}

#: 这些状态没有可判定的新鲜度（或明确不可用），消费者必须拒绝。
_REJECT_STATES = ("error", "absent", "unknown")

_CODE_RE = re.compile(r"^(?:sh|sz|bj)\d{6}$")


class BaseAssetError(RuntimeError):
    """回测底座不可用 / 状态不满足契约的基类。"""


class BaseAssetsStatusError(BaseAssetError):
    """base_assets_status.json 缺失、损坏或 schema 不符（不允许静默跳过）。"""


class StaleBaseError(BaseAssetError):
    """底座过期（stale_days 超限）或状态不可用（error/absent/unknown）。

    设计 §6：stale 时消费者拒绝，除非调用方显式 ``allow_stale_days=...`` 放宽。
    """


# ---------------------------------------------------------------------------
# 状态文件（只读）
# ---------------------------------------------------------------------------
def status_path(data_dir: str | Path | None = None) -> Path:
    """状态文件路径；``data_dir`` 可注入（测试/演练隔离，默认仓库 data/）。"""
    root = Path(data_dir) if data_dir is not None else DATA
    return root / STATUS_NAME


def read_status(*, data_dir: str | Path | None = None) -> dict[str, Any]:
    """读取并做最小校验的底座状态；缺失/损坏/schema 不符抛 BaseAssetsStatusError。"""
    path = status_path(data_dir)
    if not path.is_file():
        raise BaseAssetsStatusError(
            f"缺少回测底座状态：{path}。请先生成状态："
            "`python -m workbench.entry.base_assets --status`"
            "（或等 start_site 调度线程的 run_due 自动维护）；"
            "消费者不允许在无状态下静默放行。")
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BaseAssetsStatusError(
            f"回测底座状态不可读：{path}（{type(e).__name__}: {e}）；"
            "可删掉后用 `python -m workbench.entry.base_assets --status` 重建") from e
    if not isinstance(obj, dict):
        raise BaseAssetsStatusError(
            f"回测底座状态格式错误：{path} 顶层不是 object（{type(obj).__name__}）")
    schema = obj.get("_schema")
    if schema != SCHEMA:
        raise BaseAssetsStatusError(
            f"回测底座状态 schema 不符：{path} _schema={schema!r}（期望 {SCHEMA}）；"
            "可能由旧版本生成，请重建后再消费")
    assets = obj.get("assets")
    if not isinstance(assets, dict) or not assets:
        raise BaseAssetsStatusError(
            f"回测底座状态缺少 assets 映射：{path}（assets={type(assets).__name__}）")
    return obj


# ---------------------------------------------------------------------------
# 新鲜度守卫
# ---------------------------------------------------------------------------
def _limit_for(key: str, rec: dict[str, Any], allow_stale_days: int | None) -> int:
    """实际使用的滞后上限：显式参数 > 状态记录自带 max_lag_days > 默认 MAX_LAG。"""
    if allow_stale_days is not None:
        if (isinstance(allow_stale_days, bool)
                or not isinstance(allow_stale_days, int)
                or allow_stale_days < 0):
            raise ValueError(
                f"allow_stale_days 必须是非负整数，收到 {allow_stale_days!r}")
        return allow_stale_days
    recorded = rec.get("max_lag_days")
    if isinstance(recorded, int) and not isinstance(recorded, bool) and recorded >= 0:
        return recorded
    if key in MAX_LAG:
        return MAX_LAG[key]
    raise BaseAssetError(
        f"未知回测底座 key：{key!r}；合法值 {sorted(MAX_LAG)}")


def assert_fresh(key: str, allow_stale_days: int | None = None, *,
                 data_dir: str | Path | None = None) -> dict[str, Any]:
    """断言某个底座在允许滞后内；返回状态记录副本（带实际使用的 ``allow_stale_days``）。

    设计 §6 语义：
    - ``state == "error"`` -> 拒绝；
    - ``stale_days > limit`` -> 拒绝（limit 默认为该资产契约值，可显式放宽）；
    - Phase 0 扩展的 ``absent`` / ``unknown``（无法判定新鲜度）-> 拒绝（fail closed）；
    - ``ok`` / ``partial`` / 放宽后仍在上限内的 ``stale`` -> 通过。
    """
    status = read_status(data_dir=data_dir)
    assets = status["assets"]
    rec = assets.get(key)
    if not isinstance(rec, dict):
        raise BaseAssetError(
            f"状态文件未登记回测底座 {key!r}（已登记：{sorted(assets)}）")
    limit = _limit_for(key, rec, allow_stale_days)
    state = rec.get("state")
    if state == "error":
        note = rec.get("note") or "构建失败且无可用旧产物"
        raise StaleBaseError(f"{key} 不可用（state=error）：{note}")
    if state in _REJECT_STATES:
        raise StaleBaseError(
            f"{key} 新鲜度不可判定（state={state}，as_of={rec.get('as_of')!r}）；"
            "先跑 `python -m workbench.entry.base_assets --status` 或补数据后再消费")
    stale_days = rec.get("stale_days")
    if isinstance(stale_days, bool) or not isinstance(stale_days, int) or stale_days < 0:
        raise StaleBaseError(
            f"{key} 状态缺少有效 stale_days（{stale_days!r}），拒绝消费：{rec}")
    if stale_days > limit:
        raise StaleBaseError(
            f"{key} 已落后 {stale_days} 天（允许 {limit}）；"
            "先跑 `python -m workbench.entry.base_assets --due` 维护，"
            "或在确认口径后显式 allow_stale_days=... 放宽")
    out = dict(rec)
    out["allow_stale_days"] = limit
    return out


# ---------------------------------------------------------------------------
# 复权价加载
# ---------------------------------------------------------------------------
def _check_code(code: str) -> str:
    if not isinstance(code, str) or not _CODE_RE.match(code):
        raise ValueError(
            f"复权代码格式非法：{code!r}（应为 sh/sz/bj + 6 位数字，如 sh600000）；"
            "拒绝路径穿越")
    return code


def load_adj(code: str, *, allow_stale_days: int | None = None,
             data_dir: str | Path | None = None) -> Any:
    """先 :func:`assert_fresh` 再读 ``data/stock_daily_adj/{code}.csv``，返回 DataFrame。

    只读：不写缓存、不联网。缺文件抛 FileNotFoundError（带状态 as_of 便于排查）；
    CSV 缺 ``date/close`` 列抛 BaseAssetError。
    """
    rec = assert_fresh(ADJ, allow_stale_days, data_dir=data_dir)
    _check_code(code)
    root = Path(data_dir) if data_dir is not None else DATA
    path = root / ADJ_DIR / f"{code}.csv"
    if not path.is_file():
        raise FileNotFoundError(
            f"复权底座缺文件：{path}（状态 as_of={rec.get('as_of')!r}）；"
            "先跑 `python -m workbench.entry.base_assets --due` 补齐")
    import pandas as pd

    try:
        df = pd.read_csv(path)
    except (OSError, ValueError, pd.errors.EmptyDataError) as e:
        raise BaseAssetError(
            f"复权文件不可读：{path}（{type(e).__name__}: {e}）") from e
    missing = [c for c in ADJ_COLUMNS if c not in df.columns]
    if missing:
        raise BaseAssetError(
            f"复权文件缺列：{path} 缺 {missing}（实际 {list(df.columns)}）")
    return df
