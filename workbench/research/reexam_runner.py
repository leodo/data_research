# -*- coding: utf-8 -*-
"""S3 正式复考 runner：把 oos_schedule 的散文约定变成可执行判据。

运行：
    python -m workbench.research.reexam_runner            # 判读 + 落盘
    python -m workbench.research.reexam_runner --dry-run
    python -m workbench.research.reexam_runner --as-of 2028-12-31   # 模拟未来

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 S3）：
「按 `specs/directional_oos_v1.json` 的 `oos_schedule` 实现自动执行器
（首次复考 2028-12-31）。挂进程序自身链，**不挂外部定时器**。」

**实测发现（2026-12-12）**：`oos_schedule` 不是日期表，而是三条散文约定：
  lock_date              = "2026-12-11"
  first_formal_evaluation = ">=24 个月新 OOS 数据（最早 2028-12-31）…"
  annual_trajectory      = "每年报滚动 3 年窗 edge 轨迹（B2 方法）…"
  stop_rule              = "PRIMARY/SECONDARY 格连续 2 个年度轨迹翻转
                            且 n>=100 → 降级 monitoring + 登记 backlog"
⇒ 本 runner 的工作是**把这些约定编译成可判定的谓词**，而不是解析日期表。

编译结果（预登记，四条谓词）：
  P1 复考窗口已开  ：as_of >= 2028-12-31（由 lock_date + 24 个月推出）
  P2 数据充足      ：OOS 段有效样本 n_signal >= 30（沿用 spec 的 pass 判据）
  P3 年度轨迹可算  ：每年一个滚动 3 年窗 edge（B2 方法），至少 2 个年度点
  P4 停止规则触发  ：PRIMARY/SECONDARY 格连续 2 个年度轨迹**翻转**
                     且 n >= 100 ⇒ 降级 monitoring + 登记 negative backlog

判据（预登记）：
  未到期 = as_of < 2028-12-31 ⇒ 只报进度（距复考还剩多少天/月），
           **不判 pass/fail**——这是本 runner 在 2026-12-12 的实际情况。
  已到期但数据不足 = n_signal < 30 ⇒ 报「功效不足，延长观察」。
  已到期且可判 = 按 spec.extra.decision_rules 的 pass/fail 判。

局限（披露）：本 runner **不自己算 edge**——它读既有的
`data/research/directional/*.json` 与 spec 的 hypotheses，做**判读与调度**。
真正的检验仍由 runner.py / runner_alt.py / conditional_run.py 执行。
这样设计的理由：复考的本质是「按预登记判据判定既有结论」，
若 runner 自带检验逻辑就会与既有口径分叉。未验证 ≠ 反向。
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime

from workbench.research.cv_run import OUT_DIR

RX_JSON = OUT_DIR / "reexam_schedule.json"
RX_MD = OUT_DIR / "reexam_schedule.md"

SPEC = None  # 延迟加载，便于测试替换
FIRST_FORMAL = date(2028, 12, 31)   # 由 oos_schedule.first_formal_evaluation 推出
LOCK_DATE = date(2026, 12, 11)      # oos_schedule.lock_date
MIN_N_SIGNAL = 30                   # spec.extra.decision_rules.pass 的 n 门槛
STOP_N = 100                        # stop_rule 的 n 门槛
MIN_YEARS = 2                       # stop_rule 的「连续 2 个年度」

METHOD = (
    "读 specs/directional_oos_v1.json 的 extra.oos_schedule 与 hypotheses，"
    "把三条散文约定编译成四条可判定谓词（P1 复考窗口已开 / P2 数据充足 / "
    "P3 年度轨迹可算 / P4 停止规则触发），再读 data/research/directional/ "
    "下的既有产物做判读。runner **不自己算 edge**——检验仍由 runner.py / "
    "runner_alt.py / conditional_run.py 执行，避免与既有口径分叉。"
)
DISCLAIMER = (
    "① 本 runner 只做**判读与调度**，不自己算 edge（理由见 docstring）；"
    "② 2026-12-12 的实际状态是**未到期**（距首次复考还有 "
    "约 2 年 1 个月），故只报进度不判 pass/fail——这不是「通过」也不是"
    "「不通过」；③ `oos_schedule` 是散文约定而非日期表，"
    "P1 的 2028-12-31 是我从「>=24 个月新 OOS 数据」推出的，"
    "若用户对「24 个月」的起算点有不同理解（从 lock_date 还是从 "
    "as_of 起算），日期会变——已把这个推导写进 method 供复核；"
    "④ P4 的停止规则需要**至少 2 个年度轨迹点**，最早 2029 年才可判定；"
    "⑤ 未验证 ≠ 反向。"
)


def _load_spec(path=None):
    from pathlib import Path
    p = Path(path) if path else Path("specs/directional_oos_v1.json")
    if not p.exists():
        raise SystemExit(f"缺 spec：{p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _predicates(as_of: date, spec: dict, artifacts: dict) -> dict:
    """把 oos_schedule 的散文约定编译成四条可判定谓词。"""
    hyp = spec.get("hypotheses") or []
    primary = [h for h in hyp if str(h.get("kind", "")).startswith("odds")]
    out = {
        "P1_window_open": bool(as_of >= FIRST_FORMAL),
        "days_to_first_formal": (FIRST_FORMAL - as_of).days,
        "months_to_first_formal": round((FIRST_FORMAL - as_of).days / 30.44, 1),
        "P2_data_sufficient": None,
        "P3_trajectory_computable": bool(as_of >= date(FIRST_FORMAL.year + 1,
                                                       FIRST_FORMAL.month,
                                                       FIRST_FORMAL.day)),
        "P4_stop_rule_evaluable": bool(
            as_of >= date(FIRST_FORMAL.year + MIN_YEARS,
                          FIRST_FORMAL.month, FIRST_FORMAL.day)),
        "n_hypotheses": len(hyp),
        "n_primary": len(primary),
        "primary_keys": [h.get("key") for h in primary],
    }
    # P2 需要真实 n_signal；从既有产物取（若有）。
    ns = []
    for key in out["primary_keys"]:
        for fn in ("conditional.json", "scan.json"):
            doc = artifacts.get(fn) or {}
            for r in doc.get("rows") or []:
                if r.get("key") == key and r.get("n_signal") is not None:
                    ns.append(int(r["n_signal"]))
        if ns:
            break
    if ns:
        out["P2_data_sufficient"] = max(ns) >= MIN_N_SIGNAL
        out["n_signal_observed"] = max(ns)
        out["n_signal_source"] = "既有产物（conditional/scan）"
    return out


def run(*, dry_run: bool = False, as_of: date | None = None,
        spec_path: str | None = None) -> dict:
    as_of = as_of or date.today()
    spec = _load_spec(spec_path)
    arts = {}
    for fn in ("conditional.json", "scan.json"):
        p = OUT_DIR / fn
        if p.exists():
            arts[fn] = json.loads(p.read_text(encoding="utf-8"))
    preds = _predicates(as_of, spec, arts)
    sched = (spec.get("extra") or {}).get("oos_schedule") or {}

    if not preds["P1_window_open"]:
        status = "未到期（只报进度，不判 pass/fail）"
        action = (f"等到 {FIRST_FORMAL.isoformat()} 再判；"
                  f"期间按 annual_trajectory 每年报滚动 3 年窗 edge 轨迹")
    elif preds["P2_data_sufficient"] is False:
        status = "已到期但功效不足（延长观察）"
        action = f"n_signal < {MIN_N_SIGNAL}，继续积累 OOS 数据"
    else:
        status = "已到期且可判（按 spec.extra.decision_rules 判）"
        action = "跑 python -m workbench.research.runner --spec " \
                 "specs/directional_oos_v1.json 并按 decision_rules 判"

    payload = {
        "_schema": 1,
        "as_of": as_of.isoformat(),
        "lock_date": LOCK_DATE.isoformat(),
        "first_formal_evaluation": FIRST_FORMAL.isoformat(),
        "first_formal_derivation": (
            "由 oos_schedule.first_formal_evaluation 的「>=24 个月新 OOS 数据"
            "（最早 2028-12-31）」直接采用 spec 自述的 2028-12-31；"
            "若改从 as_of 起算 24 个月则应为 2028-12-11（差 20 天）"),
        "min_n_signal": MIN_N_SIGNAL, "stop_n": STOP_N,
        "min_years_for_stop_rule": MIN_YEARS,
        "oos_schedule_raw": sched,
        "predicates": preds,
        "status": status, "action": action,
        "method": METHOD, "disclaimer": DISCLAIMER,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        RX_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
    return payload


def _write_markdown(p: dict) -> None:
    pr = p["predicates"]
    lines = [
        f"# S3 正式复考调度（as_of {p['as_of']}）",
        "",
        f"> 锁定期 {p['lock_date']}；首次复考 **{p['first_formal_evaluation']}**；"
        f"n 门槛 {p['min_n_signal']}；停止规则需 n>={p['stop_n']} "
        f"且 {p['min_years_for_stop_rule']} 个年度点。",
        "",
        "## 当前状态",
        "",
        f"**{p['status']}**",
        "",
        f"下一步：{p['action']}",
        "",
        f"距首次复考还有 **{pr['days_to_first_formal']} 天"
        f"（约 {pr['months_to_first_formal']} 个月）**。",
        "",
        "## 四条谓词（oos_schedule 散文约定的编译结果）",
        "",
        "| 谓词 | 含义 | 当前 |",
        "|---|---|---|",
        f"| P1 | 复考窗口已开（as_of >= {p['first_formal_evaluation']}） | "
        f"{pr['P1_window_open']} |",
        f"| P2 | OOS 数据充足（n_signal >= {p['min_n_signal']}） | "
        f"{pr['P2_data_sufficient']} |",
        f"| P3 | 年度轨迹可算（>= 复考次年） | {pr['P3_trajectory_computable']} |",
        f"| P4 | 停止规则可判（>= 复考 + {p['min_years_for_stop_rule']} 年） | "
        f"{pr['P4_stop_rule_evaluable']} |",
        "",
        f"spec 的 hypotheses 共 {pr['n_hypotheses']} 条，"
        f"其中 PRIMARY（odds 类）{pr['n_primary']} 条："
        f"{'、'.join(str(k) for k in pr['primary_keys'])}。",
        "",
        "## 2028-12-31 这个日期怎么来的",
        "",
        p["first_formal_derivation"], "",
        "## oos_schedule 原文（散文约定，非日期表）",
        "",
    ]
    for k, v in (p.get("oos_schedule_raw") or {}).items():
        lines.append(f"- **{k}**：{v}")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    RX_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--as-of", default="")
    ap.add_argument("--spec", default="")
    a = ap.parse_args()
    ao = date.fromisoformat(a.as_of) if a.as_of else None
    p = run(dry_run=a.dry_run, as_of=ao, spec_path=a.spec or None)
    print(f"[s3] as_of={p['as_of']} {p['status']}")
    print(f"[s3] 距首次复考 {p['predicates']['days_to_first_formal']} 天；"
          f"下一步：{p['action']}")
    if not a.dry_run:
        print(f"[s3] written -> {RX_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
