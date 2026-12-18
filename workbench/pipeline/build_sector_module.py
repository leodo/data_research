# -*- coding: utf-8 -*-
"""sector 模块按需构建入口（consent 后的后台任务调用）。

不经过 start_site 全局运行锁：直接复用现有 pipeline 函数
  - 共享逐股缓存：build_crowding.get_universe / fetch_all（统一节流+盖章）
  - 行业映射：build_sector_cons.ensure
  - 板块浓度：build_sector_crowding.build + write_json_js
不自建任何采集/节流代码，不写 mood_*.csv，不碰共享目录以外的东西。
"""
from __future__ import annotations

import time

from workbench.config import STOCK_FULL_CODES
from workbench.core import log
from workbench import stockcache
from workbench.pipeline import build_crowding, build_sector_crowding, build_sector_emflow


def main() -> None:
    t0 = time.time()
    # 1) 确保共享逐股缓存存在：直接复用 build_crowding 的抓取（走 core.throttle）。
    #    下界与 module_catalog / 行业映射统一引用 STOCK_FULL_CODES，禁止各自口径。
    codes = stockcache.codes()
    if len(codes) < STOCK_FULL_CODES:
        log(f"[sector_module] 共享缓存仅 {len(codes)} 只（下界 {STOCK_FULL_CODES}），"
            f"调用 build_crowding 补齐…")
        universe = build_crowding.get_universe()
        build_crowding.fetch_all(universe)
        codes = stockcache.codes()
        if len(codes) < STOCK_FULL_CODES:
            # 补齐失败就不能用残缺池子出浓度，否则用户拿到静默失真的产物。
            raise RuntimeError(f"逐股缓存补齐后仍只有 {len(codes)} 只 "
                               f"< {STOCK_FULL_CODES}，中止构建")
    else:
        log(f"[sector_module] 共享缓存已就绪（{len(codes)} 只），跳过抓取")

    # 2) 行业映射（缓存优先）+ 3) 板块浓度派生 + 产物落盘。
    build_sector_crowding.main()

    # 4) 东财板块小单资金流（独立采集步产物）。东财 IP 级封禁时失败不阻断
    #    模块构建——浓度产物才是主体，页面侧对缺产物有降级展示。
    try:
        build_sector_emflow.main()
    except Exception as e:  # noqa: BLE001 - 单源失败降级
        log(f"[sector_module] emflow 抓取失败（降级跳过）: {type(e).__name__}: {e}")
    log(f"[sector_module] 模块构建完成，总耗时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
