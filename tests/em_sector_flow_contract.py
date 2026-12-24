# -*- coding: utf-8 -*-
"""板块东财小单资金流（P1）契约测试：六步准入的接线完整性。

断言面：资产元数据注册 / 模块声明与清单一致 / 产物与页面接线 /
采集走 core 节流与盖章 / 缓存只增不减语义 / 存储分级登记 / manifest 豁免。
零网络（源码断言 + 清单比对），不发起任何请求。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("em_sector_flow_contract")

    src = (ROOT / "workbench/pipeline/build_sector_emflow.py").read_text(encoding="utf-8")
    s.check("采集走 core.throttle", "throttle(0.35)" in src)
    s.check("盖章走 core.stamp_collected", "stamp_collected(CACHE_NAME" in src)
    s.check("审计走 core.audit_presence", "audit_presence(all_dates" in src)
    s.check("缓存按日期只增不减合并", "_merge_rows" in src and "sorted(idx)" in src)
    s.check("trust_env=False 绕坏代理", "s.trust_env = False" in src)
    s.check("板块发现降级链（面板发现→缓存代码表）",
             all(k in src for k in ("_DC_HOSTS", "cached_codes", "_build_names")))
    s.check("映射关键词规则表存在", "BOARD_RULES" in src and len(re.findall(r'"80\d{4}"', src)) >= 25)
    s.check("未匹配板块显式暴露", '"unmapped"' in src and '"missing_sw"' in src)

    # 产物与页面接线
    html = (ROOT / "web/sector.html").read_text(encoding="utf-8")
    s.check("sector 页引入 sector_emflow.js", "sector_emflow.js" in html)
    s.check("emflow 缺失时页面降级不崩", "SECTOR_EMFLOW" in html and "尚未建立" in html)
    s.check("资金流与浓度分对照列存在", "浓度分对照" in html)

    # 注册表接线：pages / products / storage / manifest 豁免 / catalog 体积表
    from workbench.pages import BY_KEY as PAGES_BY_KEY, MODULES
    from workbench.products import BY_KEY as PRODUCTS_BY_KEY
    from workbench.storage import STORAGE_POLICY
    from workbench.verify import MANIFEST_EXEMPT
    from workbench.pipeline.build_module_catalog import ASSET_META

    page = PAGES_BY_KEY["sector"]
    s.check("sector 页产品含 sector_emflow", "sector_emflow" in page.products)
    s.check("sector_emflow 产品已注册且挂 sector_emflow 步",
             "sector_emflow" in PRODUCTS_BY_KEY
             and PRODUCTS_BY_KEY["sector_emflow"].step == "sector_emflow")
    mod = next(m for m in MODULES if m.id == "sector")
    s.check("sector 模块资产含 em_sector_flow", "em_sector_flow" in mod.assets)
    s.check("emflow 为并列降级产物非硬前置（执行顺序：crowding 先、emflow best-effort）",
             "sector_emflow" not in mod.prereq_steps)
    s.check("清单步骤末位 == build_step", mod.steps[-1] == mod.build_step)
    s.check("em_sector_flow 进 ASSET_META 体积表", "em_sector_flow" in ASSET_META)
    s.check("em_sector_flow 进 manifest 豁免（字典型缓存先例）", "em_sector_flow" in MANIFEST_EXEMPT)
    keys = {e["key"] for e in STORAGE_POLICY}
    s.check("存储分级登记 em_sector_flow + 审计产物",
             {"em_sector_flow", "em_sector_flow_audit"} <= keys)

    # 冷启动默认清单 vs 运行时清单：steps/desc 必须一致（运行态字段允许差异）
    default_cat = json.loads((ROOT / "web/module_catalog.default.json").read_text(encoding="utf-8"))
    runtime_path = ROOT / "data/module_catalog.json"
    if runtime_path.exists():
        runtime_cat = json.loads(runtime_path.read_text(encoding="utf-8"))
        d_mod = {m["id"]: m for m in default_cat.get("modules", [])}
        r_mod = {m["id"]: m for m in runtime_cat.get("modules", [])}
        s.check("默认清单与运行时清单模块集一致", set(d_mod) == set(r_mod))
        for mid in set(d_mod) & set(r_mod):
            s.check(f"{mid} steps 两侧一致", d_mod[mid].get("steps") == r_mod[mid].get("steps"))
            s.check(f"{mid} desc 两侧一致", d_mod[mid].get("desc") == r_mod[mid].get("desc"))

    # DAG 步注册（start_site STEPS_RAW）
    site = (ROOT / "workbench/entry/start_site.py").read_text(encoding="utf-8")
    s.check("DAG 步 sector_emflow 已注册且带 probe+audit",
             'key="sector_emflow"' in site
             and 'probe=_p_json("sector_emflow.json", "meta.as_of")' in site
             and 'audit="em_sector_flow_audit.json"' in site)

    # 模块构建入口降级不阻断
    mod_src = (ROOT / "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    s.check("模块入口调用 emflow 且失败降级", "build_sector_emflow.main()" in mod_src
             and "降级跳过" in mod_src)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
