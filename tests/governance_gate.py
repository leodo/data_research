# -*- coding: utf-8 -*-
"""治理门禁（零网络、静态扫描）：把 DATA_REPAIR_SPEC 的规则变成提交前必过的断言。

防漂移面：
  R1 REGISTRY 完整性（键唯一/freq 合法/step 归属存在/refetch 函数可导入）
  R2 get_or_fetch 的键必须已登记 REGISTRY
  R3 STEPS 完整性（模块可导入/probe 可调用/depends 闭包）+ mood_*.csv 探针步必须有 REGISTRY 覆盖
  R4 出处路径：源缓存写入模块必须 stamp_manifest/get_or_fetch；派生序列靠 run_steps 补章
  R5 daily 型采集模块必须节流（throttle 或 sleep）
  R6 verify/repair 自身不得写数值（无 to_csv）
  R7 新增 mood_*.csv 必须登记 REGISTRY 或进显式中间产物白名单
  R8 AGENTS.md 与 CI workflow 存在且引用规范/套件
  R9 产逐日源缓存的 STEPS 步（含其 workbench 内部导入闭包）必须有 REGISTRY 覆盖或显式豁免
运行：python -m tests.governance_gate
"""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]

# 中间/raw 缓存：非注册序列、可由构建链重算，显式白名单（新增必须在此登记理由）
RAW_INTERMEDIATES = {
    "mood_etf_shares_raw.csv": "ETF 份额原始抓取自缓存，etf_ratio 步重算",
    "etf_share_wide.csv": "36 只宽基 ETF 日频原始宽表（沪市回填+深市快照），etf_share 步重算",
    "etf_share_quarterly.csv": "东财 F10 季末份额锚点，口径分列不进日频",
    "mood_holder_change_raw.csv": "增减持逐年原始缓存，断点续传用",
    "mood_turnover_raw.csv": "换手率官方分段原始缓存，rebuild_turnover 重算",
    "mood_bond10_raw.csv": "bond10 原始抓取自缓存",
    "mood_turnover_sse.csv": "上交所换手率原始段缓存",
    "mood_erp_attrib.csv": "ERP 归因派生中间产物，mood 步重算",
    "mood_turnover_done.csv": "换手率逐日续抓进度标记，非序列",
}

# 产逐日源缓存但尚未登记 REGISTRY 的步：显式豁免+理由（治理侧跟进项，不得用于新栏目消红）
SOURCE_CACHE_EXEMPT = {
    "etf_day": "逐日 .js 派生产物 + tdx_bins 分笔源缓存，非 REGISTRY 日频序列；"
               "结构由 products 契约 + tests.etf_day_check 校验",
}


def scan_perday_cache_writer(src: str) -> bool:
    """模块是否写逐日源缓存：日期变量命名的 .json/.csv/.jsonl  f-string 路径 + 写调用。
    日期命名的派生产物目录（每日报告历史/暗盘快照/每日复盘归档）不算源缓存。"""
    tree = ast.parse(src)
    has_write = any(isinstance(n, ast.Attribute) and n.attr in ("write_text", "to_csv")
                    for n in ast.walk(tree)) or "json.dump" in src
    if not has_write:
        return False
    import re
    dirmap = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.BinOp) \
                and isinstance(n.value.op, ast.Div) and isinstance(n.value.left, ast.Name) \
                and n.value.left.id == "DATA" and isinstance(n.value.right, ast.Constant):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    dirmap[t.id] = n.value.right.value
    skip = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) \
                and isinstance(n.right, ast.JoinedStr) and isinstance(n.left, ast.Name):
            if dirmap.get(n.left.id) in ("daily_reports", "snapshots", "review"):
                skip.add(id(n.right))
    for n in ast.walk(tree):
        if not isinstance(n, ast.JoinedStr) or id(n) in skip:
            continue
        consts = [v.value for v in n.values if isinstance(v, ast.Constant)]
        if not consts or not str(consts[-1]).endswith((".json", ".csv", ".jsonl")):
            continue
        for v in n.values:
            if isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name):
                if re.search(r"date|ds|stem|day|ymd", v.value.id.lower()):
                    return True
    return False


def step_module_closure(step_module: str) -> list[str]:
    """步模块 + 其直接 workbench 内部导入（期权经 option_core 写缓存这类间接面）。"""
    mods = [step_module]
    p = BASE / (step_module.replace(".", "/") + ".py")
    if not p.exists():
        return mods
    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("workbench"):
            mods.append(n.module)
            for a in n.names:
                mods.append(n.module + "." + a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.startswith("workbench"):
                    mods.append(a.name)
    return mods


def scan_get_or_fetch_keys(src: str) -> set[str]:
    keys = set()
    for node in ast.walk(ast.parse(src)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "get_or_fetch" and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            keys.add(node.args[0].value)
    return keys


def scan_csv_assigns(src: str) -> set[str]:
    """任意层级的 NAME = DATA / "mood_*.csv" / "fear_greed_*.csv" 常量赋值。"""
    out = set()
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        v = node.value
        if (isinstance(v, ast.BinOp) and isinstance(v.op, ast.Div)
                and isinstance(v.left, ast.Name) and v.left.id == "DATA"
                and isinstance(v.right, ast.Constant) and isinstance(v.right.value, str)):
            name = v.right.value
            if name.endswith(".csv") and (name.startswith("mood_") or name.startswith("fear_greed_")):
                out.add(name)
    return out


def scan_probe_csv(steps_src: str) -> dict[str, str]:
    """STEPS 里 probe=_p_csv("mood_*.csv") 的 key→文件名。"""
    out = {}
    for node in ast.walk(ast.parse(steps_src)):
        if not (isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "STEPS" for t in node.targets)):
            continue
        for elt in getattr(node.value, "elts", []):
            if not isinstance(elt, ast.Dict):
                continue
            fields = {}
            for k, v in zip(elt.keys, elt.values):
                if isinstance(k, ast.Constant):
                    fields[k.value] = v
            key = fields.get("key")
            probe = fields.get("probe")
            if (isinstance(key, ast.Constant) and isinstance(probe, ast.Call)
                    and isinstance(probe.func, ast.Name) and probe.func.id == "_p_csv"
                    and probe.args and isinstance(probe.args[0], ast.Constant)):
                fn = probe.args[0].value
                if isinstance(fn, str) and fn.startswith("mood_"):
                    out[key.value] = fn
    return out


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    from workbench import verify as V
    from workbench.entry import start_site as ss

    reg_files = {e["file"] for e in V.REGISTRY}
    reg_keys = {e["key"] for e in V.REGISTRY}

    print("[1/10] REGISTRY 完整性")
    check("键唯一", len(reg_keys) == len(V.REGISTRY))
    bad_freq = [e["key"] for e in V.REGISTRY if e["freq"] not in ("D", "W", "M", "E")]
    check("freq 合法", not bad_freq, str(bad_freq))
    bad_step = [e["key"] for e in V.REGISTRY if e.get("step") not in ss.BY_KEY]
    check("step 归属存在", not bad_step, str(bad_step))
    bad_ref = []
    for e in V.REGISTRY:
        rf = e.get("refetch")
        if not rf:
            continue
        try:
            m = importlib.import_module(rf[0])
            if not callable(getattr(m, rf[1], None)):
                bad_ref.append(e["key"])
        except Exception:
            bad_ref.append(e["key"])
    check("refetch 函数可导入", not bad_ref, str(bad_ref))

    print("[2/10] get_or_fetch 键已登记")
    used = set()
    for p in (BASE / "workbench").rglob("*.py"):
        used |= scan_get_or_fetch_keys(p.read_text(encoding="utf-8"))
    check("无未登记键", used <= reg_keys, str(used - reg_keys))

    print("[3/10] STEPS 完整性与探针覆盖")
    bad_mod, bad_probe, bad_dep = [], [], []
    for s in ss.STEPS:
        # 静态编译断言：部分模块 import 即执行（L0/L1），门禁与 CI 无数据环境不得触发副作用
        p = BASE / (s["module"].replace(".", "/") + ".py")
        try:
            ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            bad_mod.append(s["key"])
        if not callable(s.get("probe")):
            bad_probe.append(s["key"])
        if not set(s.get("depends", ())) <= set(ss.BY_KEY):
            bad_dep.append(s["key"])
    check("模块存在且可编译", not bad_mod, str(bad_mod))
    check("probe 可调用", not bad_probe, str(bad_probe))
    check("depends 闭包", not bad_dep, str(bad_dep))
    probes = scan_probe_csv((BASE / "workbench/entry/start_site.py").read_text(encoding="utf-8"))
    uncovered = [k for k, fn in probes.items()
                 if not any(e["file"] == fn and e.get("step") == k for e in V.REGISTRY)]
    check("mood_csv 探针步有 REGISTRY 覆盖", not uncovered, str(uncovered))

    print("[4/10] 出处路径（源盖章 / 派生补章）")
    src_of = {}
    for p in (BASE / "workbench").rglob("*.py"):
        src_of[str(p.relative_to(BASE)).replace("\\", "/")] = p.read_text(encoding="utf-8")
    bad_stamp = []
    for e in V.REGISTRY:
        rf = e.get("refetch")
        if not rf:
            continue
        src = src_of.get(rf[0].replace(".", "/") + ".py", "")
        if "stamp_manifest" not in src and "get_or_fetch" not in src:
            bad_stamp.append(e["key"])
    check("源写入模块有盖章路径", not bad_stamp, str(bad_stamp))
    run_src = src_of.get("workbench/entry/start_site.py", "")
    check("run_steps 有派生补章", "_stamp_step_outputs" in run_src)

    print("[5/10] daily 型采集节流")
    bad_thr = []
    for e in V.REGISTRY:
        rf = e.get("refetch")
        if not rf or rf[2] != "daily":
            continue
        src = src_of.get(rf[0].replace(".", "/") + ".py", "")
        if "throttle(" not in src and "sleep(" not in src:
            bad_thr.append(e["key"])
    check("daily 模块有节流", not bad_thr, str(bad_thr))

    print("[6/10] 校验/修复器不写数值")
    for name in ("workbench/verify.py", "workbench/repair.py"):
        check(f"{name} 无 to_csv", ".to_csv(" not in src_of.get(name, ""))

    print("[7/10] 新增 mood_csv 必须登记或白名单")
    unreg = {}
    for rel, src in src_of.items():
        if not rel.startswith("workbench/"):
            continue
        for fn in scan_csv_assigns(src):
            if fn not in reg_files and fn not in RAW_INTERMEDIATES:
                unreg.setdefault(fn, []).append(rel)
    check("无未登记 mood_csv", not unreg, str(unreg))
    bad_prov = []
    for rel, src in src_of.items():
        if not rel.startswith("workbench/"):
            continue
        for fn in scan_csv_assigns(src) & reg_files:
            entries = [e for e in V.REGISTRY if e["file"] == fn]
            direct = "stamp_manifest" in src or "get_or_fetch" in src
            derived = all(e.get("step") in ss.BY_KEY for e in entries) and "_stamp_step_outputs" in run_src
            if not direct and not derived:
                bad_prov.append(f"{rel}:{fn}")
    check("注册文件写入有出处路径", not bad_prov, str(bad_prov))

    print("[8/10] 约束载体存在")
    agents = BASE / "AGENTS.md"
    ok_agents = agents.exists() and "DATA_REPAIR_SPEC" in agents.read_text(encoding="utf-8") \
        and "REGISTRY" in agents.read_text(encoding="utf-8")
    check("AGENTS.md 引用规范与注册表", ok_agents)
    ci = BASE / ".github/workflows/ci.yml"
    ci_src = ci.read_text(encoding="utf-8") if ci.exists() else ""
    need = ("tests.verify_repair", "tests.turnover_gate", "tests.data_governance",
            "tests.governance_gate", "tests.option_governance")
    check("CI 跑零网络五套件", all(n in ci_src for n in need))

    print("[9/10] 逐日源缓存步 REGISTRY 覆盖（含导入闭包）")
    uncovered_src = []
    for s in ss.STEPS:
        writer = False
        for m in step_module_closure(s["module"]):
            p = BASE / (m.replace(".", "/") + ".py")
            if p.exists() and scan_perday_cache_writer(p.read_text(encoding="utf-8")):
                writer = True
                break
        if not writer:
            continue
        covered = any(e.get("step") == s["key"] for e in V.REGISTRY)
        if not covered and s["key"] not in SOURCE_CACHE_EXEMPT:
            uncovered_src.append(s["key"])
    check("逐日源缓存步已登记或显式豁免", not uncovered_src,
          f"{uncovered_src}（整改见 docs/OPTION_GOVERNANCE_RECTIFICATION.md R2）")
    check("豁免表均有理由", all(isinstance(v, str) and v for v in SOURCE_CACHE_EXEMPT.values()))

    print("[10/10] 负面对照（门禁抓得住漂移）")
    check("未登记 get_or_fetch 键被抓", scan_get_or_fetch_keys('get_or_fetch("ghost_key", f)') == {"ghost_key"})
    check("未登记 mood_csv 赋值被抓", scan_csv_assigns('OUT = DATA / "mood_ghost.csv"') == {"mood_ghost.csv"})
    check("非 mood 赋值不误报", scan_csv_assigns('OUT = DATA / "index_data.csv"') == set())
    check("repair 写数值会被抓", ".to_csv(" in 'df.to_csv(OUT)')
    check("逐日缓存写点被抓", scan_perday_cache_writer(
        '(EOD / f"{date_s}.json").write_text("{}")'))
    check("非逐日产物不误报", not scan_perday_cache_writer(
        '(DATA / "mood_data.json").write_text("{}")'))
    check("日期命名派生产物不误报", not scan_perday_cache_writer(
        'ARCHIVE = DATA / "daily_reports"\n(ARCHIVE / f"{date}.json").write_text("{}")'))
    check("复盘归档目录不误报", not scan_perday_cache_writer(
        'ARCHIVE = DATA / "review"\n(ARCHIVE / f"{date}.json").write_text("{}")'))

    print("[11/11] STEPS / REGISTRY / Product 交叉")
    from workbench import products as P

    covered = {e.get("step") for e in V.REGISTRY if e.get("step")}
    covered |= {p.step for p in P.PRODUCTS if p.step}
    missing_step = [s["key"] for s in ss.STEPS if s["key"] not in covered]
    check("每个 STEPS 步至少一个序列/产品覆盖", not missing_step, str(missing_step))
    bad_prod = [p.key for p in P.PRODUCTS if p.step and p.step not in ss.BY_KEY]
    check("产品归属步骤存在", not bad_prod, str(bad_prod))
    missing_l3 = [e["key"] for e in V.REGISTRY
                  if (e.get("refetch") or (None, None, None))[2] == "daily"
                  and not e.get("l3") and not e["key"].startswith("option_src_")]
    check("daily L3 走统一 l3 接口", not missing_l3, str(missing_l3))

    print("[12/13] B 类整表写盘走 guarded_write_frame")
    b_class = ["workbench/pipeline/build_pb.py", "workbench/pipeline/build_money_supply.py",
               "workbench/pipeline/build_fund_position.py", "workbench/pipeline/build_margin.py"]
    bad_b = [p for p in b_class
             if "guarded_write_frame" not in src_of.get(p, "") or ".to_csv(OUT" in src_of.get(p, "")]
    check("B 类 builder 无自写守卫/直接 to_csv(OUT", not bad_b, str(bad_b))

    print("[13/13] STEPS 模块形态与规范步数")
    no_guard = [s["key"] for s in ss.STEPS
                if "__main__" not in src_of.get(s["module"].replace(".", "/") + ".py", "")]
    check("STEPS 模块都有 __main__ 守卫", not no_guard, str(no_guard))
    import re as _re
    spec = BASE / "docs/DATA_REPAIR_SPEC.md"
    spec_txt = spec.read_text(encoding="utf-8") if spec.exists() else ""
    m_dag = _re.search(r"DAG (\d+) 步", spec_txt)
    check("规范 §1 步数与 STEPS 一致", bool(m_dag) and int(m_dag.group(1)) == len(ss.STEPS),
          f"spec={m_dag.group(1) if m_dag else None} STEPS={len(ss.STEPS)}")

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
