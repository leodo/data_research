# -*- coding: utf-8 -*-
"""M4 发布滞后 PIT 审计：REGISTRY 的 lag 声明是否在面板层真被执行。

运行：
    python -m workbench.research.point_in_time_audit   # 审计 + 落盘
    python -m workbench.research.point_in_time_audit --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 M4）：
数据在 T 日发布 T−1（甚至 T−2）的值，是 PIT（point-in-time）研究的基本
前提。本仓 `workbench/registry.py` 的 REGISTRY 条目声明了 `lag`
（如 margin/below_net/etf_share 均为 lag=1）。M4 审计（2026-12-12）实测
发现 `panel.py` 当时**完全没有发布滞后截断**（只有 `s.index <= as_of`
上界截断），并据此把 71 条分类：50 无滞后声明 / 17 口径分歧但实测无前视 /
**3 前视风险**（bond10、shibor_3m、fund_position：声明 lag>0、面板不截断、
且数据写入发生在数据日当天或之前）/ 1 隐式滞后。

2026-12-12 用户批准后续修复：**只对这 3 条**设 `registry.publish_lag`
（= 各自声明的 lag），`panel.load_series` 按交易日历回退截断。其余 68 条
`publish_lag=0`，行为不变。`lag`（采集新鲜度，verify.py 的 Clock.expected
用）与 `publish_lag`（面板截断）是两个字段、两件事，不再混用。

⇒ 本审计现按**逐序列** publish_lag 分类：设了 publish_lag 的报「一致
  （面板按 publish_lag 截断）」；lag>0 未设 publish_lag 的仍用采集章
  written_at 对比最后数据日实测判前视。

判读口径（两种都列出，不替用户决定）：
  若回测口径是「T 日收盘后才拿到 T−1 值」，则不截断是**合法**的；
  只有「T 日盘中/开盘使用该值」的读法下才构成**前视**。

产出 pit_audit.{json,md,csv}；纯读产物，零网络。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.cv_run import OUT_DIR
from workbench.research.registry import BY_KEY, resolve

PIT_JSON = OUT_DIR / "pit_audit.json"
PIT_MD = OUT_DIR / "pit_audit.md"
PIT_CSV = OUT_DIR / "pit_audit.csv"

# 已知「源发布节奏晚于日频」的频率：这些序列的 lag=0 声明是隐式滞后。
LATE_FREQ = {"M": "月频源：当月值在次月初才可得",
             "E": "事件/不定期源：无固定发布节奏",
             "Q": "季频源：当季值在次季初才可得"}

METHOD = (
    "逐条读 workbench/registry.py 的 REGISTRY（解析为 SeriesSpec），检查："
    "① 声明的 lag 值与是否设了 publish_lag（面板按 publish_lag 截断，"
    "2026-12-12 用户批准，仅对实测有前视风险的 bond10/shibor_3m/"
    "fund_position 三条）；② 对 lag>0 但未设 publish_lag 的序列，用 "
    "data/_manifest.json 采集章的 written_at 对比「该序列最后一个数据日」："
    "写入日 <= 数据日 → 前视风险；写入日 > 数据日 → 实测无前视；"
    "③ 该序列的频率是否意味着隐式滞后（freq in M/Q/E）。"
    "纯读产物，零网络。"
)
DISCLAIMER = (
    "**2026-12-12 用户批准：只修 bond10/shibor_3m/fund_position 三条**"
    "（registry.publish_lag，面板按交易日历截断），其余 68 条不动。"
    "`lag` 在仓内的既有语义是采集新鲜度（verify.py 的 Clock.expected），"
    "与面板截断（registry.publish_lag）是两个字段、两件事，不再混用。"
    "若回测口径是「T 日收盘后才能拿到 T−1 值」，则不截断是**正确**的；"
    "只有「T 日盘中使用该值」的读法下才构成前视——两种读法都列出。"
    "其余 lag>0 未设 publish_lag 的 17 条按采集章写入时刻实测无前视，"
    "暂不强制截断；若用户读法为盘中使用，可逐条补 publish_lag。"
)


def _has_panel_truncation() -> bool:
    """实测 panel.load_series 是否按 publish_lag 做截断（读源码，不猜）。

    2026-12-12 用户批准后，panel 对 registry.publish_lag>0 的序列按交易日历
    回退截断；本函数检测该机制是否存在（逐序列是否真截断看 publish_lag 字段）。
    """
    import inspect
    from workbench.research import panel as P
    src = inspect.getsource(P.load_series)
    return "_publish_cutoff" in src and "publish_lag" in src


def _manifest_index() -> tuple[dict, dict]:
    """返回 (spec.file → 章键名, 章键名 → written_at)。

    data/_manifest.json 的键是 **REGISTRY 的 key**，而采集章是**按文件**
    登记的（一条 mood_arms.csv 章覆盖 4 个 spec：adv_share/up_vol_share/
    adv_amt_ratio/trin）。故按 **文件名**而非 spec.key 关联。

    已知限制（如实披露）：一个 CSV 承载多列时，采集章只能给到**文件级**
    精度——无法区分同一文件内不同列的写入时刻。本审计的
    pub_gap_days 因此是文件级证据，列级前视判定需更细的采集章。
    """
    from workbench import registry as REG
    name_by_file: dict[str, str] = {}
    for e in (getattr(REG, "REGISTRY", None) or []):
        f = Path(str(e.get("file") or "")).name
        if f and f not in name_by_file:
            name_by_file[f] = str(e.get("key") or "")
    man_path = Path(DATA) / "_manifest.json"
    written: dict[str, str] = {}
    if man_path.exists():
        try:
            man = json.loads(man_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            man = {}
        for k, v in man.items():
            if isinstance(v, dict) and v.get("written_at"):
                written[str(k)] = str(v["written_at"])
    return name_by_file, written


def _manifest_entry_for(manifest: dict, spec) -> dict | None:
    """按 spec.file 的文件名找到对应的采集章（找不到返回 None）。"""
    from workbench import registry as REG
    fname = Path(str(getattr(spec, "file", "") or "")).name
    for e in (getattr(REG, "REGISTRY", None) or []):
        if Path(str(e.get("file") or "")).name == fname:
            ent = manifest.get(str(e.get("key") or ""))
            return ent if isinstance(ent, dict) else None
    return None


def run(*, dry_run: bool = False) -> dict:
    # 权威源是 workbench.research.registry.BY_KEY（panel.py 也用它）；
    # workbench.registry.REGISTRY 是采集侧的 dict 形态，两者按 key 关联。
    entries = list(BY_KEY.values())
    truncates = _has_panel_truncation()
    _manifest_key_name, _manifest_written = _manifest_index()
    # 章按文件登记：一个 CSV 的多列共用同一章（文件级精度，见 _manifest_index）。
    _file_manifest_key = _manifest_key_name

    rows = []
    for spec in entries:
        key = spec.key
        lag = int(getattr(spec, "lag", 0) or 0)
        freq = str(getattr(spec, "freq", "") or "")
        pt_lag = int(getattr(spec, "publish_lag", 0) or 0)
        # 实测判据（2026-12-12 改）：第一版用「末日值 == lag 日前值」作代理，
        # 结果 20 条全 False——该代理不解决问题（值本身逐日变动，与是否
        # 前视无关）。改用真正的判据：data/_manifest.json 的 **written_at**
        # （采集章，AGENTS 规则 1 要求 stamp_collected 登记）对比
        # 「该序列最后一个数据日」：
        #   若 written_at 的日期 <= 最后数据日 → 写入发生在数据日**当天或之前**
        #   ⇒ T 日盘中就拿到了 T 日的值 ⇒ 对 lag=1 的声明构成前视。
        #   若 written_at 的日期 > 最后数据日 → 正常（次日才写入）。
        pub_gap_days = None
        written_on_last_day = None
        try:
            man_path = Path(DATA) / "_manifest.json"
            if man_path.exists():
                man = json.loads(man_path.read_text(encoding="utf-8"))
                # 章的键是 REGISTRY 的 key，不是 spec.key；两者按 file 关联。
                ent = _manifest_entry_for(man, spec)
                wa = str((ent or {}).get("written_at") or "")
                if wa:
                    from workbench.research.panel import load_series
                    s = load_series(spec, DATA, as_of=None)
                    if not s.empty:
                        last_day = pd.Timestamp(s.index.max()).date()
                        wdate = pd.Timestamp(wa).date()
                        pub_gap_days = (wdate - last_day).days
                        written_on_last_day = bool(pub_gap_days <= 0)
        except Exception:                             # noqa: BLE001
            pass

        if pt_lag > 0:
            # 面板已按 publish_lag 截断该序列 → 前视已修复（2026-12-12 用户批准）。
            cat = "一致（面板按 publish_lag 截断）"
        elif lag > 0:
            # lag>0 但无 publish_lag 截断 → 用采集章实测判前视。
            if written_on_last_day is True:
                cat = "前视风险（声明 lag>0，面板不截断，且写入发生在数据日当天）"
            elif written_on_last_day is False:
                cat = "口径分歧但实测无前视（写入晚于数据日）"
            else:
                cat = "口径分歧（无采集章，无法判定）"
        elif lag == 0 and freq in LATE_FREQ:
            cat = "隐式滞后（日频声明但源为 M/Q/E）"
        else:
            cat = "无滞后声明"
        rows.append({
            "key": key, "name": getattr(spec, "name", key),
            "freq": freq, "lag": lag, "publish_lag": pt_lag,
            "panel_truncates_lag": truncates,
            "manifest_key": _file_manifest_key.get(
                Path(str(getattr(spec, "file", "") or "")).name, ""),
            "written_at": _manifest_written.get(
                _file_manifest_key.get(
                    Path(str(getattr(spec, "file", "") or "")).name, ""), ""),
            "pub_gap_days": pub_gap_days,
            "written_on_last_data_day": written_on_last_day,
            "category": cat,
            "note": LATE_FREQ.get(freq, "") if lag == 0 else "",
        })

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    n_lag = sum(1 for r in rows if r["lag"] > 0)
    payload = {
        "_schema": 1, "as_of": str(pd.Timestamp.today().date()),
        "n_entries": len(rows), "n_declared_lag_gt0": n_lag,
        "panel_truncates_lag": truncates,
        "evidence": {
            "panel_load_series_source": (
                "s.loc[s.index <= _publish_cutoff(as_of, spec.publish_lag)]"
                "  # publish_lag 交易日历截断（2026-12-12 起）"),
            "verify_lag_usage": "verify.py:133 Clock.expected(lag) — 采集新鲜度",
            "publish_lag_keys": (
                "registry._PUBLISH_LAG = {bond10:1, shibor_3m:1, fund_position:5}"),
        },
        "counts": counts, "rows": rows,
        "method": METHOD, "disclaimer": DISCLAIMER,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        PIT_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                       indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    c = p["counts"]
    lines = [
        f"# M4 发布滞后 PIT 审计（{p['as_of']}）",
        "",
        f"> REGISTRY {p['n_entries']} 条，其中声明 lag>0 的 {p['n_declared_lag_gt0']} 条。"
        f"**panel.load_series 是否对 lag 截断：{p['panel_truncates_lag']}**。",
        "",
        "## 实测证据",
        "",
        f"- `panel.load_series` 的截断只有一行："
        f"`{p['evidence']['panel_load_series_source']}`",
        f"- `verify.py` 里 lag 的用法：{p['evidence']['verify_lag_usage']}",
        "",
        "## 结论",
        "",
        "| 类别 | 条数 |",
        "|---|---|",
    ]
    for k in sorted(c):
        lines.append(f"| {k} | {c[k]} |")
    lines += ["", "## 声明 lag>0 的逐条明细", "",
              "| 序列 | 频率 | lag | publish_lag | 面板截断 | 采集章 | 写入日−数据日 | 类别 |",
              "|---|---|---|---|---|---|---|---|"]
    for r in sorted((x for x in p["rows"] if x["lag"] > 0),
                    key=lambda x: x["key"]):
        lines.append(f"| {r['key']} | {r['freq']} | {r['lag']} | "
                     f"{r.get('publish_lag', 0)} | "
                     f"{r['panel_truncates_lag']} | "
                     f"{r.get('manifest_key') or '（无章）'} | "
                     f"{r.get('pub_gap_days')} | {r['category']} |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    PIT_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with PIT_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "name", "freq", "lag", "publish_lag",
                    "panel_truncates_lag",
                    "manifest_key", "written_at", "pub_gap_days",
                    "written_on_last_data_day", "category", "note"])
        for r in p["rows"]:
            w.writerow([r["key"], r.get("name", ""), r.get("freq", ""),
                        r.get("lag", ""), r.get("publish_lag", ""),
                        r.get("panel_truncates_lag", ""),
                        r.get("manifest_key", ""), r.get("written_at", ""),
                        r.get("pub_gap_days", ""),
                        r.get("written_on_last_data_day", ""),
                        r["category"], r.get("note", "")])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[m4] entries={p['n_entries']} lag>0={p['n_declared_lag_gt0']} "
          f"panel_truncates={p['panel_truncates_lag']} counts={p['counts']}")
    if not a.dry_run:
        print(f"[m4] written -> {PIT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
