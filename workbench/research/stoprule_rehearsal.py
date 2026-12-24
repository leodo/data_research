# -*- coding: utf-8 -*-
"""stop_rule 修订规则（specs/directional_oos_v1.json extra.stop_rule_revision_v1）演练。

动机：N19 修订已生效（子格评估 + 剔除 regime 切换年 + 卡片边界），但终考在 2028-12-31；
本模块把修订规则提前跑在现有轨迹上，产出「按修订规则今天会怎么判」的诊断产物，
与旧整格规则对照披露差异。演练仅诊断，不替代终考正式复考。

口径（与 trajectory.py 同机器同参数）：
* 状态子格：compute_states 标签 × 上涨/下跌（60 日动量符号；下跌=上涨补集）；
* 年轨：日历年窗 n>=15，signal_up_rate(tail_q=0.20, n_boot=1200)，方向锚同 directional_run._load_directions；
* 旧规则：整格年轨连续 2 年符号翻转且两年 n>=100 → 触发降级 monitoring；
* 修订规则：子格年轨剔除 regime 切换年（2018、2019，B2 滚动轨迹三格同变证据）后，
  连续 2 年符号翻转且两年子格 n>=100 → 该子格触发；任一子格触发则假设触发。

幂等：同月重复运行不重复追加 trial_log（按条目 id 去重）。零网络、只读生产缓存。

用法：
    python -m workbench.research.stoprule_rehearsal          # 本月到期才写演练产物
    python -m workbench.research.stoprule_rehearsal --force  # 强制重写本月
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research.directional import forward_up, signal_up_rate
from workbench.research.directional_run import AUDIT, _load_directions
from workbench.research.states import compute_states
from workbench.research.trajectory import (N_BOOT, STATE_LABEL, TAIL_Q, YEAR_MIN_N,
                                           _load_spec, _spec_path)

FLIP_MIN_N = 100
REGIME_SWITCH_YEARS = ("2018", "2019")   # B2 滚动轨迹三格同变证据（V3-P4 §结果）
UP_LABEL = "上涨(60日动量>0)"


def _latest_traj(traj_dir: Path) -> tuple[Path, dict] | None:
    files = sorted(traj_dir.glob("*.json"))
    if not files:
        return None
    return files[-1], json.loads(files[-1].read_text(encoding="utf-8"))


def _yearly_edges(mask: pd.Series, pct: pd.Series, up: pd.Series, horizon: int,
                  direction: int, key: str, years: range) -> dict:
    out = {}
    for y in years:
        inwin = (mask.index >= f"{y}-01-01") & (mask.index < f"{y + 1}-01-01")
        ok = mask & inwin & pct.notna() & up.notna()
        n = int(ok.sum())
        if n < YEAR_MIN_N:
            out[str(y)] = [None, n]
            continue
        r = signal_up_rate(pct[ok], up[ok], horizon=horizon, direction=direction,
                           key=key, name=key, tail_q=TAIL_Q, n_boot=N_BOOT)
        out[str(y)] = [r.edge_pp, n]
    return out


def _flip_trigger(yearly: dict, exclude: tuple = ()) -> list:
    ys = [y for y in sorted(yearly) if y not in exclude]
    trig = []
    for a, b in zip(ys, ys[1:]):
        ea, na = yearly[a]
        eb, nb = yearly[b]
        if ea is None or eb is None or na < FLIP_MIN_N or nb < FLIP_MIN_N:
            continue
        if ea != 0 and eb != 0 and (ea > 0) != (eb > 0):
            trig.append([a, b, ea, eb])
    return trig


def build_rehearsal(now: date | None = None, data_dir=DATA,
                    spec_path: Path | None = None) -> dict:
    now = now or date.today()
    root = Path(data_dir)
    traj = _latest_traj(root / "research" / "trajectory")
    if traj is None:
        raise SystemExit("trajectory 周频产物缺失：先跑 workbench.research.trajectory")
    tpath, tpayload = traj
    spec = _load_spec(_spec_path(spec_path))
    mood = json.loads((root / "mood_data.json").read_text(encoding="utf-8"))
    close = pd.Series({pd.Timestamp(d): float(v) for d, v in mood["hs300_close"]}).sort_index()
    states = compute_states(close, pd.DataFrame(mood["turning_panel"]["history"]))
    directions, _names = _load_directions(AUDIT)

    # 子格掩码：状态标签 × 上涨/下跌（下跌=上涨补集，close 索引对齐）
    up_mask = states[UP_LABEL].reindex(close.index).fillna(False).astype(bool) if UP_LABEL in states \
        else pd.Series(False, index=close.index)
    down_mask = ~up_mask
    sub_masks = {"上涨": up_mask, "下跌": down_mask}

    matrix_pct_cache: dict = {}
    hypotheses_out = {}
    for hyp in spec["hypotheses"]:
        key = hyp["key"]
        label = STATE_LABEL[key]
        if label not in states:
            raise SystemExit(f"状态标签 {label!r} 不在 compute_states 输出中")
        base_mask = states[label].reindex(close.index).fillna(False).astype(bool)
        if key not in matrix_pct_cache:
            col = f"{key}__pct_exp"
            matrix = pd.read_csv(root / "factor_matrix.csv")
            s = pd.to_numeric(matrix[col], errors="coerce")
            s.index = pd.to_datetime(matrix["date"])
            matrix_pct_cache[key] = s.reindex(close.index)
        pct = matrix_pct_cache[key]
        up = forward_up(close, int(hyp["horizon"]))
        direction = int(directions[key])
        years = range(2015, now.year + 1)
        old_yearly = tpayload["hypotheses"][key]["yearly"]
        old_trig = _flip_trigger({y: [v[0], v[1]] for y, v in old_yearly.items()})
        sub_out = {}
        for sub, m in sub_masks.items():
            yearly = _yearly_edges(base_mask & m, pct, up, int(hyp["horizon"]),
                                   direction, key, years)
            sub_out[sub] = {"yearly": yearly,
                            "flip_trigger": _flip_trigger(yearly, exclude=REGIME_SWITCH_YEARS),
                            "flip_trigger_old_rule": _flip_trigger(yearly)}
        any_sub = any(sub_out[s]["flip_trigger"] for s in sub_out)
        hypotheses_out[key] = {
            "state": label, "horizon": int(hyp["horizon"]), "direction": direction,
            "old_rule_whole_cell": {"yearly": old_yearly, "trigger": old_trig},
            "sub_cells": sub_out,
            "revised_rule_triggered": bool(any_sub),
            "revised_rule_triggered_subcells": [s for s in sub_out if sub_out[s]["flip_trigger"]],
        }
    return {"month": f"{now.year}-{now.month:02d}", "now": str(now),
            "traj_source": str(tpath), "traj_week": tpayload.get("week"),
            "regime_switch_years_excluded": list(REGIME_SWITCH_YEARS),
            "flip_min_n": FLIP_MIN_N, "year_min_n": YEAR_MIN_N,
            "hypotheses": hypotheses_out}


def _md(payload: dict) -> str:
    lines = [f"# stop_rule 修订规则演练（{payload['month']}；轨迹源 {payload['traj_week']}）", "",
             f"修订规则：子格（状态×涨/跌）年轨剔除 regime 切换年 {payload['regime_switch_years_excluded']} 后",
             f"连续 2 年符号翻转且两年 n>={payload['flip_min_n']} → 触发；旧规则整格同判对照。",
             "演练仅诊断；终考 2028-12-31 按修订规则正式复考。", ""]
    for key, h in payload["hypotheses"].items():
        old = h["old_rule_whole_cell"]
        lines.append(f"## {key}（状态={h['state']}，h={h['horizon']}，方向锚={h['direction']:+d}）")
        lines.append("")
        lines.append(f"旧规则整格触发：{'是 ' + str(old['trigger']) if old['trigger'] else '否'}；"
                     f"修订规则触发：{'是（子格 ' + ','.join(h['revised_rule_triggered_subcells']) + '）' if h['revised_rule_triggered'] else '否'}")
        lines.append("")
        lines.append("| 年 | 整格 edge(n) | 上涨子格 edge(n) | 下跌子格 edge(n) |")
        lines.append("|---|---|---|---|")
        for y in sorted(old["yearly"]):
            ov = old["yearly"][y]
            upv = h["sub_cells"]["上涨"]["yearly"].get(y)
            dnv = h["sub_cells"]["下跌"]["yearly"].get(y)
            def fmt(v): return "—" if v is None or v[0] is None else f"{v[0]:+.1f}({v[1]})"
            lines.append(f"| {y} | {fmt([ov[0], ov[1]])} | {fmt(upv)} | {fmt(dnv)} |")
        lines.append("")
    lines.append("*研究层产物，append-only；不构成投资建议。*")
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, data_dir=DATA) -> bool:
    trial_p = Path(data_dir) / "trial_log.json"
    entry_id = f"V3-REHEARSAL-{payload['month']}"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError) as e:
            core.log(f"[stoprule_rehearsal] trial_log 不可读，按空日志处理：{type(e).__name__}: {e}")
    if any(e.get("id") == entry_id for e in obj["entries"]):
        return False
    trig = {k: v["revised_rule_triggered"] for k, v in payload["hypotheses"].items()}
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V3-FOLLOWUP",
        "desc": f"stop_rule 修订规则演练（子格+剔除 regime 切换年）诊断：{payload['month']}，轨迹源 {payload['traj_week']}",
        "spec": {"flip_min_n": payload["flip_min_n"], "year_min_n": payload["year_min_n"],
                 "excluded_years": payload["regime_switch_years_excluded"],
                 "traj_week": payload["traj_week"]},
        "n_tests": len(payload["hypotheses"]),
        "result": "; ".join(f"{k} 修订规则触发={'是' if v else '否'}" for k, v in trig.items()),
        "decision": "演练仅诊断不替代终考；终考 2028-12-31 按修订规则正式复考",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(now: date | None = None, data_dir=DATA, force: bool = False,
        spec_path: Path | None = None) -> dict:
    root = Path(data_dir)
    try:
        payload = build_rehearsal(now=now, data_dir=data_dir, spec_path=spec_path)
    except SystemExit as e:
        return {"month": f"{(now or date.today()).year}-{(now or date.today()).month:02d}",
                "written": False, "reason": f"构建失败，降级跳过：{e}"}
    month = payload["month"]
    out_dir = root / "research" / "stoprule_rehearsal"
    out_dir.mkdir(parents=True, exist_ok=True)
    jf = out_dir / f"{month}.json"
    mf = out_dir / f"{month}.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf),
                "trial_appended": False}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, data_dir=data_dir)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="stop_rule 修订规则演练（诊断产物）")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--spec", default=str(_spec_path(None)))
    ap.add_argument("--now", default="", help="覆盖当前日期（测试用）")
    args = ap.parse_args(argv)
    now = date.fromisoformat(args.now) if args.now else None
    out = run(now=now, data_dir=args.data_dir, force=args.force, spec_path=Path(args.spec))
    print(f"month={out.get('month')} written={out.get('written')} trial_appended={out.get('trial_appended')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
