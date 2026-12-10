# -*- coding: utf-8 -*-
"""抓取进度快照 + 页面就绪判定：给前端一个「数据准备中 / 数据落后」的只读信号。

背景
----
`data/` 不入库，新 clone 第一次启动要全量抓 2–3 小时（逐股缓存约 33 分钟一趟）。
这段时间页面拿不到产物，旧做法是各卡片自行降级成「—」，读者分不清是「没数据」
还是「没信号」。这里把编排层的步骤状态压成一个稳定的小 JSON，前端轮询它即可。

设计约束
--------
1. **只写一个状态文件**（`data/bootstrap_status.json`），不是数据缓存，不参与
   verify/repair，不进 REGISTRY——它描述「抓取到哪一步」，不描述行情。
2. **纯函数生成**：输入是计划（list[dict]）与 `step_state.json` 的 steps 段，
   输出可 JSON 序列化的 dict，便于测试与回放。
3. **单一事实源**（W4 Phase 2）：页面集合与主产物从 `workbench.pages.PAGES` 派生，
   本模块不再维护第二份「页面 → 文件」清单；`PAGES` 只保留为兼容别名（一个版本）。
4. **三态就绪**：`missing`（产物缺失，前端整页遮罩）/ `stale`（产物在但数据日期
   落后超过页面阈值，前端只提示、不遮罩）/ `ready`。只改变提示，不改变「缺失才
   遮罩」的产品行为。
5. 前端契约见 `web/lib/readiness.js`：字段只增不改，旧字段 `file`/`ready` 保留。
"""
from __future__ import annotations

import datetime
import json
import logging
import os

_LOG = logging.getLogger(__name__)
from typing import Any

from workbench.pages import PAGES as PAGE_SPECS
from workbench.pages import PageSpec
from workbench.pages import READINESS as _READINESS
from workbench.products import BY_KEY as PRODUCTS_BY_KEY

STATUS_NAME = "bootstrap_status.json"

# 兼容别名：旧调用方/运维脚本用 readiness.PAGES[page] 取主产物文件名。
# Phase 2 起派生自 workbench.pages.READINESS（gated 页面），一个版本后删除。
PAGES: dict[str, str] = dict(_READINESS)

# 单页就绪三态；快照顶层 state（running/partial/ready）是「本轮抓取」状态，互不冲突。
PAGE_MISSING = "missing"
PAGE_STALE = "stale"
PAGE_READY = "ready"

# 状态取值：running=还在跑；partial=有步骤失败仍可跑；ready=全部到位
STATE_RUNNING = "running"
STATE_PARTIAL = "partial"
STATE_READY = "ready"


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_day(raw: Any) -> datetime.date | None:
    """把 Product.date_of() 的返回值解析成 date；非法/缺失一律 None（不抛错）。"""
    if raw is None:
        return None
    try:
        return datetime.date.fromisoformat(str(raw).strip()[:10])
    except (TypeError, ValueError) as exc:
        _LOG.warning("readiness 日期非法 %r: %s", raw, exc)
        return None


def _as_of(product, path: str) -> datetime.date | None:
    """用 Product 自己的日期函数读产物日期；无日期函数（storage）返回 None。

    读取/解析失败同样返回 None：readiness 只做粗判，坏了由 products_check/verify 负责；
    这里不因为「文件在但读不出日期」就遮罩（保持旧行为：存在即开放）。
    每次快照重新读文件：run_steps 每步刷新一次，11 个产物总体开销可忽略，
    不做 mtime 缓存（Windows mtime 粒度内同尺寸改写会读到旧日期）。
    """
    date_of = getattr(product, "date_of", None)
    if date_of is None:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError) as exc:
        _LOG.warning("readiness 读产物失败 %s: %s", path, exc)
        return None
    if not isinstance(obj, dict):
        return None
    try:
        return _parse_day(date_of(obj))
    except Exception as exc:  # noqa: BLE001 - 日期函数对坏结构可能抛任意异常
        _LOG.warning("readiness 日期函数失败 %s: %s", path, exc)
        return None


def _today(value: Any = None) -> datetime.date:
    """接受 date/datetime/ISO 字符串，缺省取本机今天（不做交易日换算）。"""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    parsed = _parse_day(value)
    return parsed or datetime.date.today()


def page_status(page: PageSpec, data_dir: str | None, today: datetime.date) -> dict:
    """单页就绪：产物缺失=missing；有产物但日期落后超阈值=stale；否则 ready。

    `ready` 保持旧语义（产物文件存在），stale 时仍为 True —— 前端据此只提示不遮罩。
    数据日期取页面主产物（`page.products[0]`）的 Product.date_of；无日期产物
    （如 storage 的扫描时刻快照）按设计例外处理：不看日期、有文件即 ready。
    """
    rel = page.artifact or ""
    exists = False
    if data_dir and rel:
        exists = os.path.exists(os.path.join(str(data_dir), rel))
    as_of: datetime.date | None = None
    if exists and page.products:
        product = PRODUCTS_BY_KEY.get(page.products[0])
        if product is not None:
            as_of = _as_of(product, os.path.join(str(data_dir), rel))
    age_days = (today - as_of).days if as_of is not None else None
    stale = age_days is not None and age_days > page.max_lag_days
    if not exists:
        state = PAGE_MISSING
    elif stale:
        state = PAGE_STALE
    else:
        state = PAGE_READY
    return {
        "file": rel,
        "ready": exists,
        "state": state,
        "as_of": as_of.isoformat() if as_of is not None else None,
        "age_days": age_days,
        "stale": stale,
    }


def pages_status(data_dir: str | None = None,
                 today: str | datetime.date | None = None) -> dict:
    """每个 gated 页面能否开放：产物存在性 + 数据日期粗判（missing/stale/ready）。"""
    day = _today(today)
    out = {}
    for page in PAGE_SPECS:
        if not page.gated:
            continue
        out[page.key] = page_status(page, data_dir, day)
    return out


def snapshot(plan, state: dict, *, started_at: str | None = None,
             finished: bool = False, today: str | None = None,
             data_dir: str | None = None,
             latest_trade_day: str | None = None) -> dict:
    """把计划与步骤状态压成前端要的一份快照。

    plan: [{"key","label",...}]，即本轮要跑的步骤
    state: step_state["steps"]，形如 {key: {"date","ok","at","note"}}
    latest_trade_day: 最近已收盘交易日（由启动器注入，保持本函数纯函数），
        前端据此把「数据至 X」且 X 等于该日的页面标成最新。
    """
    today = today or datetime.date.today().isoformat()
    steps, done, failed, last = [], 0, 0, None
    for s in plan or []:
        key, label = s.get("key"), s.get("label") or s.get("key")
        rec = state.get(key) if isinstance(state.get(key), dict) else {}
        fresh = rec.get("date") == today
        ok = bool(rec.get("ok")) if fresh else None
        if fresh and ok is True:
            status = "done"
            done += 1
        elif fresh and ok is False:
            status = "failed"
            failed += 1
        else:
            status = "pending"
        item = {"key": key, "label": label, "status": status,
                "at": rec.get("at") if fresh else None}
        steps.append(item)
        if status in ("done", "failed"):
            last = item

    total = len(steps)
    if finished and total and done == total:
        state_name = STATE_READY
    elif finished:
        state_name = STATE_PARTIAL
    else:
        state_name = STATE_RUNNING
    return {
        "updated_at": _now(),
        "started_at": started_at,
        # 最近已收盘交易日：前端「数据至 X = 最新」判定基准（缺字段时回退 age_days）。
        "latest_trade_day": latest_trade_day,
        "state": state_name,
        "total": total,
        "done": done,
        "failed": failed,
        "last": last,
        "steps": steps,
        # 页面条目：旧字段 file/ready 保留，新增 state/as_of/age_days/stale。
        "pages": pages_status(data_dir, today=today),
    }


def write(path: str, data: dict) -> bool:
    """原子写；失败只返回 False，绝不让状态文件拖垮编排。"""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return True
    except OSError:
        return False
