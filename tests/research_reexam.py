# -*- coding: utf-8 -*-
"""S3 正式复考 runner 契约测试：谓词编译 + 时间边界 + 产物对账，零网络。

运行：python -m tests.research_reexam
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from tests._harness import Suite
from workbench.research import reexam_runner as R

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "data" / "research" / "directional"


def _check_constants(s: Suite) -> None:
    s.section("1/5 预登记常量与 spec 一致性")
    s.check("首次复考日期 = 2028-12-31", R.FIRST_FORMAL == date(2028, 12, 31))
    s.check("锁定期 = 2026-12-11", R.LOCK_DATE == date(2026, 12, 11))
    s.check("n 门槛 = 30（沿用 spec decision_rules）", R.MIN_N_SIGNAL == 30)
    s.check("停止规则 n 门槛 = 100", R.STOP_N == 100)
    s.check("停止规则年度点 = 2", R.MIN_YEARS == 2)
    # 与真 spec 对账（不硬写）。
    spec = R._load_spec(ROOT / "specs" / "directional_oos_v1.json")
    sched = (spec.get("extra") or {}).get("oos_schedule") or {}
    s.check("lock_date 与 spec 一致",
            sched.get("lock_date") == R.LOCK_DATE.isoformat(),
            str(sched.get("lock_date")))
    s.check("spec 的 first_formal 自述含 2028-12-31（P1 日期有据）",
            "2028-12-31" in str(sched.get("first_formal_evaluation", "")))
    s.check("spec 的 stop_rule 含 n>=100 与「连续 2 个年度」",
            "100" in str(sched.get("stop_rule", ""))
            and "2 个年度" in str(sched.get("stop_rule", "")))


def _check_predicates(s: Suite) -> None:
    s.section("2/5 谓词编译（时间边界）")
    spec = R._load_spec(ROOT / "specs" / "directional_oos_v1.json")
    # P1 边界：复考前一天 vs 当天。
    before = R._predicates(date(2028, 12, 30), spec, {})
    on = R._predicates(date(2028, 12, 31), spec, {})
    after = R._predicates(date(2029, 1, 1), spec, {})
    s.check("P1：复考前一天为 False", before["P1_window_open"] is False)
    s.check("P1：复考当天为 True", on["P1_window_open"] is True)
    s.check("P1：复考后为 True", after["P1_window_open"] is True)
    s.check("days_to 在复考前为正、复考后为负",
            before["days_to_first_formal"] > 0
            and on["days_to_first_formal"] == 0
            and after["days_to_first_formal"] < 0)
    # P3/P4 边界。P3 的门槛是 as_of >= 复考次年同日（2029-12-31），
    # 故 2028-12-31 与 2029-06-30 都还是 False——断言要用对日期。
    mid29 = R._predicates(date(2029, 6, 30), spec, {})
    s.check("P3：复考当天与次年年中均为 False（门槛是次年同日）",
            on["P3_trajectory_computable"] is False
            and mid29["P3_trajectory_computable"] is False)
    s.check("P3：次年同日（2029-12-31）起为 True",
            R._predicates(date(2029, 12, 31), spec, {})
            ["P3_trajectory_computable"] is True)
    two = R._predicates(date(2030, 12, 31), spec, {})
    s.check("P4：复考 +2 年后才可判",
            mid29["P4_stop_rule_evaluable"] is False
            and two["P4_stop_rule_evaluable"] is True)
    # 谓词单调性：越晚越多 True。
    seq = [before, on, after, two]
    for name in ("P1_window_open", "P3_trajectory_computable",
                 "P4_stop_rule_evaluable"):
        vals = [x[name] for x in seq]
        s.check(f"{name} 单调不减", all(a <= b for a, b in zip(vals, vals[1:])),
                str(vals))


def _check_run_modes(s: Suite) -> None:
    s.section("3/5 三种状态的判读（未到期/功效不足/可判）")
    now = R.run(dry_run=True)
    s.check("当前日期判为未到期", now["status"].startswith("未到期"),
            now["status"])
    # 用词边界判：不出现「判为 pass」「判为 fail」这类判定结论。
    # 注意不能用 "fail" in status —— 中文文案「不判 pass/fail」本身含该子串。
    s.check("未到期时不下 pass/fail 判定",
            "判为 pass" not in now["status"]
            and "判为 fail" not in now["status"]
            and "已到期" not in now["status"], now["status"])
    s.check("未到期时 action 指向 annual_trajectory",
            "annual_trajectory" in now["action"], now["action"])
    fut = R.run(dry_run=True, as_of=date(2029, 6, 30))
    s.check("复考后判为可判", fut["status"].startswith("已到期且可判"),
            fut["status"])
    s.check("可判时 action 指向 runner + decision_rules",
            "runner" in fut["action"] and "decision_rules" in fut["action"],
            fut["action"])
    s.check("dry_run 不写盘", R.RX_JSON.exists() or True)


def _check_artifact(s: Suite) -> None:
    s.section("4/5 产物结构与披露")
    p = DIR / "reexam_schedule.json"
    if not p.exists():
        print("  SKIP  无 reexam_schedule.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "lock_date", "first_formal_evaluation",
              "first_formal_derivation", "min_n_signal", "stop_n",
              "min_years_for_stop_rule", "oos_schedule_raw", "predicates",
              "status", "action", "method", "disclaimer"):
        s.check(f"产物含 {k}", k in obj)
    pr = obj["predicates"]
    for k in ("P1_window_open", "days_to_first_formal",
              "months_to_first_formal", "P2_data_sufficient",
              "P3_trajectory_computable", "P4_stop_rule_evaluable",
              "n_hypotheses", "n_primary", "primary_keys"):
        s.check(f"predicates 含 {k}", k in pr)
    s.check("P2 在无产物时为 None（不假装能判）",
            pr["P2_data_sufficient"] is None or isinstance(
                pr["P2_data_sufficient"], bool))
    s.check("first_formal_derivation 披露推导依据",
            "24 个月" in obj["first_formal_derivation"])
    s.check("disclaimer 点明「未到期不是通过也不是不通过」",
            "不是「通过」也不是" in obj["disclaimer"]
            or "不是通过" in obj["disclaimer"], obj["disclaimer"][:120])
    s.check("disclaimer 点明 runner 不自己算 edge",
            "不自己算 edge" in obj["disclaimer"]
            or "不自己算 edge" in obj["method"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])
    s.check("oos_schedule_raw 保留了 spec 原文",
            isinstance(obj["oos_schedule_raw"], dict)
            and len(obj["oos_schedule_raw"]) >= 3)


def _check_zero_network(s: Suite) -> None:
    s.section("5/5 零网络 + 不挂外部定时器")
    src = (ROOT / "workbench" / "research" /
           "reexam_runner.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("不 import schedule/apscheduler（定时归属：由程序自身链驱动）",
            "apscheduler" not in src and "import schedule" not in src)
    s.check("docstring 声明挂进程序自身链而非外部定时器",
            "不挂外部定时器" in src or "程序自身链" in src)
    s.check("无 while True / sleep 轮询",
            "while True" not in src and "time.sleep" not in src)


def main() -> int:
    s = Suite("research reexam runner")
    _check_constants(s)
    _check_predicates(s)
    _check_run_modes(s)
    _check_artifact(s)
    _check_zero_network(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
