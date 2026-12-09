# -*- coding: utf-8 -*-
"""抓取进度快照：给前端一个「数据准备中」的只读信号。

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
3. 前端契约见 `web/lib/readiness.js`：字段只增不改，缺失时按「已就绪」处理。
"""
from __future__ import annotations

import datetime
import json
import os

STATUS_NAME = "bootstrap_status.json"

# 页面 → 它真正需要的产物文件。用「文件存在」判定页面能否开放，
# 而不是猜步骤：产物一落盘，对应页面就打开，天然形成「一批一批开放」。
PAGES = {
    "index": "home_summary.json",
    "mood": "mood_data.json",
    "review": "review_data.json",
    "sector": "sector_crowding.json",
    "storage": "storage_report.json",
    "daily": "daily_report.json",
    "futures": "futures_data.json",
    "cb": "cb_data.json",
    "option": "option_chain.json",
    "vix": "vix_panel.json",
    "indicators": "index_data.json",
}

# 状态取值：running=还在跑；partial=有步骤失败仍可跑；ready=全部到位
STATE_RUNNING = "running"
STATE_PARTIAL = "partial"
STATE_READY = "ready"


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def pages_status(data_dir: str | None = None) -> dict:
    """每个页面能否开放：只看它的产物文件是否存在。"""
    out = {}
    for page, rel in PAGES.items():
        exists = bool(data_dir) and os.path.exists(os.path.join(data_dir, rel))
        out[page] = {"file": rel, "ready": exists}
    return out


def snapshot(plan, state: dict, *, started_at: str | None = None,
             finished: bool = False, today: str | None = None,
             data_dir: str | None = None) -> dict:
    """把计划与步骤状态压成前端要的一份快照。

    plan: [{"key","label",...}]，即本轮要跑的步骤
    state: step_state["steps"]，形如 {key: {"date","ok","at","note"}}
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
        "state": state_name,
        "total": total,
        "done": done,
        "failed": failed,
        "last": last,
        "steps": steps,
        "pages": pages_status(data_dir),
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
