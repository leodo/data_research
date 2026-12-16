# -*- coding: utf-8 -*-
"""P9 轨迹自动化：directional_oos_v1 四格的滚动 edge 轨迹周频自动更新。

动机（docs/research/RESEARCH_PLAN_V3.md §P9）：specs/directional_oos_v1.json 承诺
「年度轨迹汇报（B2 方法）」；此前 B2 靠手写 runtime/b2_rolling.py（gitignored、
进门禁不可复现）。本模块把同一方法挂进 workbench.research.refresh 周频链：
每周自动落一份轨迹产物并追加一条 trial_log（append-only）。

口径（预登记，与 specs/directional_oos_v1.json 对齐）：
* 生产口径：因子分位取 data/factor_matrix.csv 的 ``<key>__pct_exp`` 列
  （spec basis_note：终考用生产口径，Tier2 扩展口径仅作轨迹证据——本模块
  统一用生产口径，不混入 runtime/bond10_ext.csv 扩展轨）；
* 状态：workbench.research.states.compute_states（与 D2/directional_oos_v1 同机器）；
* edge：workbench.research.directional.signal_up_rate（tail_q=0.20、n_boot=1200，
  与 B2 同参数）；滚动 3 年窗步长 6 月（2015-01-01 起）+ 日历年轨（min n=15）；
* 方向锚：directional_run._load_directions(AUDIT) 的审计符号，不重选。

幂等：同一周重复运行不重复落盘、不重复追加 trial_log（按周文件存在性与
trial entry id 去重）。零网络、只读生产缓存、只写 data/research/trajectory/。

用法：
    python -m workbench.research.trajectory            # 本周到期才写
    python -m workbench.research.trajectory --force    # 强制重写本周
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research.directional import forward_up, signal_up_rate
from workbench.research.directional_run import AUDIT, _load_directions
from workbench.research.states import compute_states
from workbench.research.refresh import week_key

SPEC_PATH = Path("specs") / "directional_oos_v1.json"
TAIL_Q = 0.20
N_BOOT = 1200
ROLL_MIN_N = 20
YEAR_MIN_N = 15
START_YEAR = 2015
EXT_START_YEAR = 2005  # 扩展轨滚动起点（2002-01-04 起缓存 + expanding(min_periods=250) 暖机后）

# 终考专用扩展轨键：rp/erp_attrib 卡 history.pct 窗口 2002-base（生产矩阵窗 2016 起，
# 扩展轨仅作轨迹语境不替代 stop_rule 监控口径）。见 docs/research/V3_P10_bond10_ext.md §4。
EXT_KEYS = ("rp", "erp_attrib")

# 预登记映射：spec hypothesis key → compute_states 状态标签（与 B2 TARGETS 同标签）。
STATE_LABEL = {
    "margin_participation": "低波动(RV20分位<30)",
    "rp": "高波动(RV20分位>=70)",
    "erp_attrib": "高波动(RV20分位>=70)",
    "qschsl": "上涨(60日动量>0)",
}


def _spec_path(path: Path | None = None) -> Path:
    return path or SPEC_PATH


def _load_spec(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _hs300(mood: dict) -> pd.Series:
    return pd.Series({pd.Timestamp(d): float(v) for d, v in mood["hs300_close"]}).sort_index()


def _pct_series(matrix: pd.DataFrame, key: str, index: pd.DatetimeIndex) -> pd.Series:
    col = f"{key}__pct_exp"
    if col not in matrix.columns:
        raise SystemExit(f"factor_matrix 缺列 {col}（key={key}）；不静默降级")
    s = pd.to_numeric(matrix[col], errors="coerce")
    s.index = pd.to_datetime(matrix["date"])
    return s.reindex(index)


def _card_pct_2002(mood: dict, key: str, index: pd.DatetimeIndex) -> pd.Series:
    """rp/erp_attrib 卡 history.pct（2002-base expanding，生产同一定义）对齐到日历索引。"""
    if key == "rp":
        hist = mood["panels"]["rp"]["history"]
    elif key == "erp_attrib":
        hist = mood["macro_panels"]["erp_attrib"]["history"]
    else:
        raise SystemExit(f"扩展轨键 {key!r} 无卡 history 映射；不静默降级")
    vals = {}
    for d in hist:
        p = d.get("pct")
        vals[pd.Timestamp(d["date"])] = float(p) if p is not None else float("nan")
    s = pd.Series(vals).sort_index()
    return s.reindex(index)


def _edges(mask: pd.Series, pct: pd.Series, up: pd.Series, horizon: int,
           direction: int, key: str, min_n: int) -> list:
    ok = mask & pct.notna() & up.notna()
    if int(ok.sum()) < min_n:
        return [(None, int(ok.sum()), None)]
    r = signal_up_rate(pct[ok], up[ok], horizon=horizon, direction=direction,
                        key=key, name=key, tail_q=TAIL_Q, n_boot=N_BOOT)
    return [(r.edge_pp, int(ok.sum()), r.p_shift)]


def build_trajectory(now: date | None = None, data_dir=DATA,
                     spec_path: Path | None = None) -> dict:
    now = now or date.today()
    root = Path(data_dir)
    spec = _load_spec(_spec_path(spec_path))
    mood = json.loads((root / "mood_data.json").read_text(encoding="utf-8"))
    matrix = pd.read_csv(root / "factor_matrix.csv")
    close = _hs300(mood)
    states = compute_states(close, pd.DataFrame(mood["turning_panel"]["history"]))
    directions, _names = _load_directions(AUDIT)

    up_full = {h: forward_up(close, h) for h in (20, 60)}
    starts = pd.date_range(f"{START_YEAR}-01-01", pd.Timestamp(now), freq="6MS")
    years = list(range(START_YEAR, now.year + 1))

    out = {"week": week_key(now), "now": str(now),
           "caliber": "factor_matrix pct_exp（生产口径）",
           "spec_sha1": hashlib.sha1(Path(_spec_path(spec_path)).read_bytes()).hexdigest()[:12],
           "hypotheses": {}}
    for hyp in spec["hypotheses"]:
        key = hyp["key"]
        label = STATE_LABEL[key]
        if label not in states:
            raise SystemExit(f"状态标签 {label!r} 不在 compute_states 输出中；不静默降级")
        mask = states[label].reindex(close.index).fillna(False).astype(bool)
        pct = _pct_series(matrix, key, close.index)
        up = up_full[int(hyp["horizon"])]
        direction = int(directions[key])
        rolling = []
        for t0 in starts:
            t1 = t0 + pd.DateOffset(years=3)
            inwin = (close.index >= t0) & (close.index < t1)
            row = _edges(mask & inwin, pct, up, int(hyp["horizon"]), direction, key, ROLL_MIN_N)[0]
            rolling.append([str(t0.date()), row[0], row[1], row[2]])
        yearly = {}
        for y in years:
            inwin = (close.index >= f"{y}-01-01") & (close.index < f"{y + 1}-01-01")
            row = _edges(mask & inwin, pct, up, int(hyp["horizon"]), direction, key, YEAR_MIN_N)[0]
            yearly[str(y)] = [row[0], row[1]]
        out["hypotheses"][key] = {
            "state": label, "horizon": int(hyp["horizon"]), "sign": int(hyp["sign"]),
            "tier": hyp.get("tier", "primary"), "rolling3y": rolling, "yearly": yearly,
        }

    # 终考专用扩展轨（rp/erp_attrib 2002-base，无条件）：同 B2 方法同参数，仅窗口与口径不同。
    ext_starts = pd.date_range(f"{EXT_START_YEAR}-01-01", pd.Timestamp(now), freq="6MS")
    ext_years = list(range(EXT_START_YEAR, now.year + 1))
    ext = {}
    for hyp in spec["hypotheses"]:
        key = hyp["key"]
        if key not in EXT_KEYS:
            continue
        pct2 = _card_pct_2002(mood, key, close.index)
        if pct2.notna().sum() < ROLL_MIN_N:
            raise SystemExit(f"扩展轨 {key} 2002-base pct 有效日不足 {ROLL_MIN_N}；不静默降级")
        up2 = up_full[int(hyp["horizon"])]
        direction = int(directions[key])
        uncond = pd.Series(True, index=close.index)
        rolling2 = []
        for t0 in ext_starts:
            t1 = t0 + pd.DateOffset(years=3)
            inwin = (close.index >= t0) & (close.index < t1)
            row = _edges(uncond & inwin, pct2, up2, int(hyp["horizon"]), direction, key, ROLL_MIN_N)[0]
            rolling2.append([str(t0.date()), row[0], row[1], row[2]])
        yearly2 = {}
        for y in ext_years:
            inwin = (close.index >= f"{y}-01-01") & (close.index < f"{y + 1}-01-01")
            row = _edges(uncond & inwin, pct2, up2, int(hyp["horizon"]), direction, key, YEAR_MIN_N)[0]
            yearly2[str(y)] = [row[0], row[1]]
        ext[key] = {"horizon": int(hyp["horizon"]), "rolling3y": rolling2, "yearly": yearly2}
    out["ext_2002"] = ext
    return out


def _md(payload: dict) -> str:
    lines = [f"# directional_oos_v1 轨迹（{payload['week']}，口径：{payload['caliber']}）", ""]
    for key, h in payload["hypotheses"].items():
        lines.append(f"## {key}（状态={h['state']}，h={h['horizon']}，tier={h['tier']}）")
        lines.append("")
        lines.append("| 滚动窗起点 | edge_pp | n | p_shift |")
        lines.append("|---|---:|---:|---:|")
        for t0, edge, n, p in h["rolling3y"]:
            e = "—" if edge is None else f"{edge:+.1f}"
            ps = "—" if p is None else f"{p:.3f}"
            lines.append(f"| {t0} | {e} | {n} | {ps} |")
        lines.append("")
        yline = "  ".join(
            f"{y}:{'NA' if v[0] is None else f'{v[0]:+.0f}({v[1]})'}"
            for y, v in h["yearly"].items())
        lines.append(f"日历年：{yline}")
        lines.append("")
    if payload.get("ext_2002"):
        lines.append("## 扩展口径轨（rp/erp 2002-base，终考专用语境）")
        lines.append("")
        lines.append("口径：mood_data 卡 history.pct（与生产 pct_exp 同一定义 expanding 分位，"
                     "窗口自 2002-01-04）；不进入 stop_rule 监控（监控用生产矩阵口径）；仅轨迹语境。")
        lines.append("")
        for key, h in payload["ext_2002"].items():
            lines.append(f"### {key}（h={h['horizon']}，无条件）")
            lines.append("")
            lines.append("| 滚动窗起点 | edge_pp | n | p_shift |")
            lines.append("|---|---:|---:|---:|")
            for t0, edge, n, p in h["rolling3y"]:
                e = "—" if edge is None else f"{edge:+.1f}"
                ps = "—" if p is None else f"{p:.3f}"
                lines.append(f"| {t0} | {e} | {n} | {ps} |")
            lines.append("")
            yline2 = "  ".join(
                f"{y}:{'NA' if v[0] is None else f'{v[0]:+.0f}({v[1]})'}"
                for y, v in h["yearly"].items())
            lines.append(f"日历年：{yline2}")
            lines.append("")
        lines.append("披露：rp 与 erp_attrib 卡 history 现值逐日相同（rp=ep−bond10 与 erp 列同源），"
                     "两扩展轨数值将一致；存量卡片构造，非本轮引入。")
        lines.append("")
    lines.append("*研究层产物，append-only；不构成投资建议。*")
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, entry_id: str, data_dir=DATA) -> bool:
    """trial_log append-only；同 id 已存在则跳过（周幂等）。返回是否追加。"""
    trial_p = Path(data_dir) / "trial_log.json"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError) as e:
            core.log(f"[trajectory] trial_log 不可读，按空日志处理：{type(e).__name__}: {e}")
    if any(e.get("id") == entry_id for e in obj["entries"]):
        return False
    latest = {k: h["rolling3y"][-1] for k, h in payload["hypotheses"].items()}
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V3-P9",
        "desc": f"directional_oos_v1 轨迹周频自动更新（B2 方法，生产口径 pct_exp）：{payload['week']}",
        "spec_sha1": payload["spec_sha1"],
        "spec": {"caliber": payload["caliber"], "tail_q": TAIL_Q, "n_boot": N_BOOT,
                 "windows": "rolling3y step 6MS + yearly", "n_hypotheses": len(payload["hypotheses"])},
        "n_tests": len(payload["hypotheses"]),
        "result": "; ".join(f"{k} 末窗 edge={('NA' if v[1] is None else round(v[1], 1))}pp(n={v[2]})"
                             for k, v in latest.items()),
        "decision": "轨迹为语境不替代正式复考；stop_rule 监控（连续 2 年翻转且 n>=100 降级）",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(now: date | None = None, data_dir=DATA, force: bool = False,
        spec_path: Path | None = None) -> dict:
    root = Path(data_dir)
    missing = [n for n in ("mood_data.json", "factor_matrix.csv") if not (root / n).exists()]
    spec_p = _spec_path(spec_path)
    if not spec_p.exists():
        missing.append(str(spec_p))
    if missing:
        return {"week": week_key(now or date.today()), "written": False,
                "reason": f"输入缺失，降级跳过：{missing}", "trial_appended": False}
    try:
        payload = build_trajectory(now=now, data_dir=data_dir, spec_path=spec_path)
    except SystemExit as e:
        return {"week": week_key(now or date.today()), "written": False,
                "reason": f"构建失败，降级跳过：{e}", "trial_appended": False}
    wk = payload["week"]
    out_dir = root / "research" / "trajectory"
    out_dir.mkdir(parents=True, exist_ok=True)
    jf = out_dir / f"{wk}.json"
    mf = out_dir / f"{wk}.md"
    if jf.exists() and not force:
        return {"week": wk, "written": False, "json": str(jf), "md": str(mf),
                "trial_appended": False}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, f"V3-P9-{wk}", data_dir=data_dir)
    return {"week": wk, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="directional_oos_v1 轨迹周频自动更新")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--spec", default=str(SPEC_PATH))
    ap.add_argument("--now", default="", help="覆盖当前日期（测试用）")
    args = ap.parse_args(argv)
    now = date.fromisoformat(args.now) if args.now else None
    out = run(now=now, data_dir=args.data_dir, force=args.force,
              spec_path=Path(args.spec))
    print(f"week={out['week']} written={out['written']} trial_appended={out['trial_appended']}")
    print(f"  json={out['json']}")
    print(f"  md={out['md']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
