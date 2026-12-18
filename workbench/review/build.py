# -*- coding: utf-8 -*-
"""复盘编排：装载 → PIT 截断 → 逐章节 → 组装 → 归档 → 发布。

用法：
    python -m workbench.review.build                     # 按最新已落盘数据生成
    python -m workbench.review.build --as-of 2026-12-04  # 指定历史日（回看/测试）
    python -m workbench.review.build --no-archive        # 不写归档（契约测试用）

零网络、零新序列：只读已落盘产物，输出 data/review_data.json/.js 与
data/review/YYYY-MM-DD.json（只增不减）。
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.review import analytics as A
from workbench.review.catalog import ODDS_VERIFIED_KEYS, SPECS
from workbench.review.contract import (ARCHIVE_NAME, DISCLAIMER, PRODUCT_NAME,
                                      SCHEMA_VERSION, SectionContext)
from workbench.review.sections import SECTIONS
from workbench.review import sources

# 日期命名的派生产物目录（与 daily_reports 同类），不是源缓存。
# 字面量 DATA / "review" 是治理门禁 scan_perday_cache_writer 识别白名单的依据，
# 与 contract.ARCHIVE_NAME 的一致性在导入时校验，防止两边各自漂移。
ARCHIVE = DATA / "review"
if ARCHIVE.name != ARCHIVE_NAME:
    raise RuntimeError("review 归档目录与 contract.ARCHIVE_NAME 不一致")


def log(msg):
    print(f"[review] {msg}", flush=True)


def jsonable(v):
    """递归清洗：np 标量 → Python 标量，NaN/Inf → None。防止写产物时炸掉。"""
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return float(v) if np.isfinite(float(v)) else None
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat()
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    return v


def resolve_as_of(raw: dict, override: str | None = None) -> pd.Timestamp:
    if override:
        return pd.Timestamp(override).normalize()
    cands = []
    dr = raw.get("daily_report")
    if isinstance(dr, dict):
        d = (dr.get("meta") or {}).get("data_date")
        if d:
            cands.append(pd.Timestamp(d))
    m = raw.get("mood_data")
    if isinstance(m, dict) and m.get("data_date"):
        cands.append(pd.Timestamp(m["data_date"]))
    if cands:
        return max(cands).normalize()
    return core.today()


def load_states(data_dir: Path = DATA) -> pd.Series:
    p = Path(data_dir) / "mood_cn_stress.csv"
    if not p.exists():
        return pd.Series(dtype=str)
    try:
        df = pd.read_csv(p)
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        return df.dropna(subset=["date"]).set_index("date")["state"].dropna()
    except (OSError, ValueError, KeyError) as e:
        core.log(f"[review] cn_stress 状态序列不可用：{type(e).__name__}: {e}")
        return pd.Series(dtype=str)


def _load_research_json(root: Path, subdir: str, filename: str) -> dict:
    """加载 data/research/<subdir>/<filename>，缺失或损坏返回空 dict。"""
    p = root / "research" / subdir / filename
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _narrative(ctx: SectionContext, sections: dict) -> list[str]:
    """规则生成，不调 LLM；每个数字都能在 payload 里找到出处。

    2026-12-17 可读性增强（纯文本层，不新增序列）：
    1. 数据行后新增「今日定调」：综合分/状态/顶底概率/较上一归档日 Δ，
       来源 daily_report.snapshot 与 daily_reports 归档，缺失时优雅降级。
    2. 异常行逐项附历史含义（ANOMALY_SEMANTICS 静态表）+ 状态轴/赔率轴；
       分位与 z 方向严重不一致时显式标注「z 不做读数」（分布长尾/位移）。
    3. 两轴证据的偏热/偏冷各点名异常分 top3，不再只给计数。
    4. 判断结算给出维持触发项 + 校准对照基线（恒0.5 / 事件率），讲清好坏。
    """
    out = []
    lineage = sections.get("lineage", {})
    out.append(
        f"数据至 {ctx.date}；{lineage.get('n_total', 0)} 条序列中 "
        f"{lineage.get('n_fresh', 0)} 条按各自滞后口径视为到位，"
        f"{lineage.get('n_stale', 0)} 条截止日落后、"
        f"{lineage.get('n_missing', 0)} 条本次缺失（详见数据血缘）。")
    sc = sections.get("scorecard", {}) or {}
    tone = _tone_line(ctx, sc)
    if tone:
        out.append(tone)
    rows = (sections.get("anomalies", {}) or {}).get("rows") or []
    if rows:
        tops = [r for r in rows[:3] if r.get("pct") is not None]
        out.append("今日最反常：" + ("；".join(_anomaly_text(r) for r in tops) or "无有效分位")
                   + "。异常只表示历史上少见，不是方向信号；全表见证据章。")
    ev = sections.get("evidence", {}) or {}
    st_c, od_c = ev.get("stance_counts") or {}, ev.get("odds_counts") or {}
    os_c = ev.get("odds_state_counts") or {}
    if os_c:
        no_concl = (os_c.get("null", 0) + os_c.get("insufficient", 0)
                    + os_c.get("unverified", 0))
        odds_text = (f"赔率轴（研究审计五态）verified {os_c.get('verified', 0)} 项、"
                     f"先验 {os_c.get('weak', 0)} 项、无结论 {no_concl} 项、"
                     f"不适用 {os_c.get('n/a', 0)} 项；"
                     f"catalog 带依据 {len(ev.get('verified') or [])} 条、"
                     f"其中审计通过 {os_c.get('verified', 0)} 条；")
    else:
        odds_text = (f"赔率轴有项目内依据 {len(ev.get('verified') or [])} 项、"
                     f"未验证 {od_c.get('未验证', 0)} 项；")
    def _top_stance(stance: str) -> str:
        sub = sorted((r for r in rows if r.get("stance") == stance
                      and r.get("pct") is not None),
                     key=lambda r: r.get("score") or 0, reverse=True)[:3]
        return "、".join(f"{r['name']} {r['pct']:.0f} 分位" for r in sub)

    hot_top, cold_top = _top_stance("状态偏热"), _top_stance("状态偏冷")
    out.append(
        f"两轴证据：状态偏热 {st_c.get('状态偏热', 0)} 项"
        + (f"（异常分 top3：{hot_top}）" if hot_top else "")
        + f"、偏冷 {st_c.get('状态偏冷', 0)} 项"
        + (f"（top3：{cold_top}）" if cold_top else "")
        + f"、中性/无方向 {st_c.get('状态中性', 0) + st_c.get('无方向', 0)} 项；"
        + odds_text +
        f"状态与赔率反向 {len(ev.get('conflicts') or [])} 项。刻意不给综合分。")
    for line in ((sections.get("structure", {}) or {}).get("lines") or [])[:4]:
        out.append(line)
    st = sc.get("settlement") or {}
    cal = sc.get("calibration") or {}
    triggered = [r.get("label") for r in (st.get("rows") or [])
                 if r.get("cur_class") == "triggered"]
    settle = (f"判断结算：上一归档日 {st.get('prev_date') or '—'} 的 {st.get('n', 0)} 条观察项，"
              f"今日 {sc.get('n_changed', 0)} 条状态变化"
              + (f"；维持触发：{'、'.join(triggered)}" if triggered else "") + "。")
    if cal.get("n"):
        cal_bits = [f"概率校准 Brier {_fmt_num(cal.get('score'))}（样本 {cal['n']} 条）"]
        for base_key, edge_key, label in (("baseline_always50", "edge_vs_50", "恒0.5基线"),
                                          ("baseline_rate", "edge_vs_rate", "事件率基线")):
            if cal.get(base_key) is not None and cal.get(edge_key) is not None:
                cal_bits.append(f"{label} {cal[base_key]:.3f}（{_edge_txt(cal[edge_key])}）")
        settle += "；".join(cal_bits) + f"；等级：{cal.get('grade') or '样本不足'}。"
    out.append(settle)
    hy = sections.get("hygiene", {}) or {}
    out.append(f"读法约束今日动态命中 {hy.get('n_hit', 0)} 条，长期边界 "
               f"{hy.get('n_always', 0)} 条；数据不删、不插值，只改解读方式。")
    out.append(DISCLAIMER)
    return out


# 异常项静态语义表：(低分位含义, 高分位含义)，键为 anomalies 行 key。
# 只解释位置的历史含义，不做方向预测；未知键降级为无注释，不编造。
ANOMALY_SEMANTICS: dict[str, tuple[str, str]] = {
    "bond10": ("10 年国债收益率处历史极低分位：无风险利率极低，对股票估值是支撑",
               "10 年国债收益率处历史极高分位：对股票的折价压力大"),
    "erp": ("股权风险溢价处历史极低分位：股票相对债券偏贵",
            "股权风险溢价处历史极高分位：股票相对债券便宜，赔率偏有利"),
    "below_net_ratio": ("破净率处历史极低分位：系统性悲观已出清",
                        "破净率处历史极高分位：系统性悲观，历史上与大底高度重合"),
    "etf_share_total": ("宽基ETF份额处历史极低分位：净申购已退潮",
                        "宽基ETF份额处历史极高分位：被动/国家队资金持续净申购（份额≠金额≠持有人归因）"),
    "aaa_spread": ("AAA5Y 信用利差处低分位：信用风险偏好宽松",
                   "AAA5Y 信用利差处历史极高分位：信用风险规避"),
    "ad_line": ("腾落线处历史极低位：市场内部广度弱",
                "腾落线处历史极高位：市场内部广度强"),
    "pcr": ("ETF期权PCR处低分位：历史对应底部区域且其后60日收益更好",
            "ETF期权PCR处历史极高分位：历史对应偏弱区域"),
}


def _fmt_num(x) -> str:
    return "—" if x is None else f"{x:.3f}"


def _edge_txt(x) -> str:
    """校准相对基线的好坏一句话；|edge|<0.005 视为持平，不说成优势。"""
    if x is None:
        return "无对照"
    if x > 0.005:
        return f"比它好 {x:.3f}"
    if x < -0.005:
        return f"比它差 {abs(x):.3f}"
    return "与它持平"


def _pct_z_conflict(pct, z) -> bool:
    """分位与 z 方向严重不一致：分布长尾/位移时 z 不能当读数。"""
    if pct is None or z is None:
        return False
    return (pct <= 25 and z >= 2) or (pct >= 75 and z <= -2)


def _anomaly_text(r: dict) -> str:
    pct, z = r.get("pct"), r.get("z")
    bits = [f"{r.get('name')} {pct:.0f} 分位"]
    sem = ANOMALY_SEMANTICS.get(r.get("key") or "")
    if sem:
        bits.append(sem[0] if pct <= 50 else sem[1])
    if z is not None:
        bits.append(f"z {z:+.2f}"
                    + ("（与分位方向不一致：分布长尾/位移，z 不做读数）"
                       if _pct_z_conflict(pct, z) else "，与分位一致"))
    stance = r.get("stance")
    if stance and stance != "无方向":
        bits.append(f"状态轴：{stance}")
    odds = r.get("odds")
    if odds and odds != "未验证":
        bits.append(f"赔率轴：{odds}")
    return "；".join(bits)


def _tone_line(ctx: SectionContext, sc: dict) -> str | None:
    """今日定调一句：综合分/状态/顶底概率/较上一归档日 Δ；源缺失返回 None。"""
    snap = (ctx.payload("daily_report") or {}).get("snapshot") or {}
    comp, state = snap.get("composite"), snap.get("state")
    if comp is None or not state:
        return None
    bits = [f"今日定调：综合情绪分 {comp:.2f}（{state}）"]
    bot, top = snap.get("bottom"), snap.get("top")
    if bot is not None and top is not None:
        bits.append(f"底部概率 {bot:.1f}% / 顶部概率 {top:.1f}%")
    prev_date = (sc.get("settlement") or {}).get("prev_date")
    if prev_date:
        prev_comp = ((ctx.reports.get(prev_date) or {}).get("snapshot") or {}).get("composite")
        if prev_comp is not None:
            bits.append(f"较上一归档日（{prev_date}）综合分 {comp - prev_comp:+.2f}")
    bits.append("定调是位置判断，不是择时信号")
    return "；".join(bits) + "。"


def _archive_snapshot(root: Path, date: str, payload: dict) -> None:
    """写当日完整快照（与页面产物同源）。

    生产根目录走模块常量 ARCHIVE（治理白名单可识别的日期命名派生产物目录）；
    测试传入临时目录时用等价的字符串拼接，语义一致、不额外引入日期写点。
    """
    path = ARCHIVE / f"{date}.json" if root == DATA else root / ARCHIVE_NAME / (date + ".json")
    core.atomic_write_text(path, json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


def _archive_index(out: dict, date: str, index_path: Path) -> list[dict]:
    """只增不减：同日重跑覆盖当天，绝不删除任何历史日。

    index.json 损坏不能简单重建为「只有今天」——那会抹掉回看入口。
    兜底从目录里的 YYYY-MM-DD.json 文件名恢复日期（摘要字段可缺省，
    前端对缺字段显示「—」），再走同日覆盖。
    """
    def _valid_item(x):
        return (isinstance(x, dict)
                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(x.get("date") or "")) is not None)

    items = []
    if index_path.exists():
        try:
            old = json.loads(index_path.read_text(encoding="utf-8"))
            raw_items = (old.get("items") or []) if isinstance(old, dict) else []
            # 畸形项（字符串 / 缺 date / 非法日期）不能进索引：否则后面 sort 或
            # items[0]["date"] 会抛异常，回看入口反而被一条坏记录拖垮。
            items = [x for x in raw_items if _valid_item(x) and x["date"] != date]
        except (OSError, ValueError, TypeError, AttributeError) as e:
            core.log(f"[review] 归档索引不可读，从归档文件名恢复：{type(e).__name__}: {e}")
            items = []
    known = {x.get("date") for x in items}
    for p in sorted(index_path.parent.glob("20*.json")):
        stem = p.stem
        if stem != "index" and stem != date and stem not in known \
                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", stem):
            items.append({"date": stem})       # 有快照但索引漏了：补回入口
            known.add(stem)
    items = [x for x in items if x.get("date") != date]
    a = (out["sections"].get("anomalies") or {}).get("rows") or []
    ev = out["sections"].get("evidence") or {}
    st_c = ev.get("stance_counts") or {}
    os_c = ev.get("odds_state_counts") or {}
    summary = {
        "date": date,
        "generated_at": out["meta"]["generated_at"],
        "top": [r["name"] for r in a[:3]],
        "hot": st_c.get("状态偏热"), "cold": st_c.get("状态偏冷"),
        "n_verified": os_c.get("verified", len(ev.get("verified") or [])),
        "n_conflicts": len(ev.get("conflicts") or []),
        "n_changed": (out["sections"].get("scorecard") or {}).get("n_changed"),
        "n_hygiene": (out["sections"].get("hygiene") or {}).get("n_hit"),
    }
    items.append(summary)
    items.sort(key=lambda x: str(x.get("date")), reverse=True)
    core.atomic_write_text(index_path, json.dumps(
        {"generated_at": out["meta"]["generated_at"], "latest": items[0]["date"],
         "dates": [x["date"] for x in items], "items": items},
        ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return items


def build_payload(as_of=None, data_dir=DATA, do_archive=True, publish=True) -> dict:
    """组装当日 payload。

    ``do_archive=False`` 只跳过归档写入；``publish=False`` 再跳过页面产物（json/js），
    用于避免「产物更新、归档没更新」的不同源状态（CLI 的 ``--no-archive`` 即如此）。
    """
    t0 = time.time()
    root = Path(data_dir)
    raw = sources.load_raw(root)
    as_of = resolve_as_of(raw, as_of)
    date = as_of.date().isoformat()
    log(f"as_of={date}，装载已落盘产物（零网络）")

    raw["_basis_quotes"] = sources.load_basis_quotes(as_of, data_dir=root)
    raw["_eod_pcr"] = sources.load_eod_pcr(as_of, data_dir=root)
    raw["_stress_states"] = load_states(root)
    raw["_etf_share"] = sources.load_etf_share(as_of, data_dir=root)
    # V5 因子深化产物（只读派生层，零网络）
    raw["v5_factor_deep"] = _load_research_json(root, "v5_factor_deep", "panel_v5.json")
    raw["v5_triggers"] = _load_research_json(root, "v5_factor_deep", "triggers_v5.json")
    raw["v5_step3456"] = _load_research_json(root, "v5_factor_deep", "panel_v5_step3456.json")
    frame, lineage, missing = sources.load_frame(SPECS, as_of, data_dir=root)
    turning = sources.load_turning(raw, as_of)
    reports = sources.load_reports(root)
    ctx = SectionContext(frame=frame, specs=SPECS, lineage=lineage, raw=raw,
                         turning=turning, reports=reports, as_of=as_of)
    if missing:
        ctx.errors.append(f"缺失序列 {len(missing)} 条：{', '.join(missing[:8])}")

    sections: dict[str, dict] = {}
    for sec in SECTIONS:
        try:
            payload = sec.build(ctx)
            if not isinstance(payload, dict) or "title" not in payload:
                raise ValueError(f"{sec.key} 返回结构不合法")
            sections[sec.key] = payload
        except Exception as e:  # 逐章节降级，不让一个模块拖垮整份复盘
            ctx.note_error(sec.key, e)
            sections[sec.key] = {"title": sec.title, "degraded": True,
                                 "reason": f"{type(e).__name__}: {e}"}
            log(f"  章节 {sec.key} 降级：{type(e).__name__}: {e}")

    out = {
        "schema_version": SCHEMA_VERSION,
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "as_of": date, "data_date": date,
            "method": "零网络派生复盘；分位统一 core.pct_rank(expanding, min_periods=20)",
            "disclaimer": DISCLAIMER,
            "pit": {"rule": "所有序列在 as_of 截断；?d= 回看读当日归档快照，不用今天规则重算",
                    "lag_unit": "交易观测点（以各序列日期并集近似，不是自然日）"},
            "axes": {"stance": "状态轴：高 PIT 分位对应的当下冷热，所有序列都可给",
                     "odds": "赔率轴：只有带项目内审计依据的序列给结论，其余标未验证",
                     "verified_keys": list(ODDS_VERIFIED_KEYS)},
            "compat": {"min_reader": SCHEMA_VERSION,
                       "note": "v1 单轴 direction / v2 无 source_keys 且坐标表分两处；"
                               "回看按当日快照降级渲染，不用今天规则重算"},
            "archive": {"dir": f"data/{ARCHIVE_NAME}", "index": "index.json", "latest": date,
                        "policy": "只增不减，同日重跑覆盖当天"},
            "n_sections": len(SECTIONS), "n_degraded": sum(1 for s in sections.values() if s.get("degraded")),
            "build_seconds": None,
        },
        "source_keys": [x["key"] for x in lineage],
        "sections": sections,
        "narrative": _narrative(ctx, sections),
        "history_index": [],
    }

    archive_dir = Path(data_dir) / ARCHIVE_NAME
    index_path = archive_dir / "index.json"
    if do_archive:
        archive_dir.mkdir(parents=True, exist_ok=True)
        items = _archive_index(jsonable(out), date, index_path)
        out["history_index"] = items[:60]

    out = jsonable(out)                              # 归档快照与页面产物逐字节同源
    out["meta"]["build_seconds"] = round(time.time() - t0, 2)
    if do_archive:
        _archive_snapshot(root, date, out)
    if not publish:
        # 只算不发布：避免「产物是今天口径、归档还是昨天口径」的不同源状态。
        log(f"完成 {date}：{len(SECTIONS)} 章节、{len(lineage)} 序列、"
            f"降级 {out['meta']['n_degraded']}；--no-archive 未写产物/归档，"
            f"用时 {out['meta']['build_seconds']}s")
        return out
    n1, n2 = core.write_json_js(PRODUCT_NAME, out, "REVIEW_DATA", data_dir=data_dir)
    log(f"完成 {date}：{len(SECTIONS)} 章节、{len(lineage)} 序列、"
        f"降级 {out['meta']['n_degraded']}，json {n1}B / js {n2}B，用时 {out['meta']['build_seconds']}s")
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="生成每日复盘面板数据（零网络）")
    ap.add_argument("--as-of", help="指定复盘日 YYYY-MM-DD，默认取最新已落盘数据日")
    ap.add_argument("--no-archive", action="store_true",
                    help="只计算并打印，不写归档也不写产物（调试用）")
    ap.add_argument("--publish", action="store_true",
                    help="与 --no-archive 同用时仍写页面产物（会与归档不同源，仅调试）")
    # DAG runner 在 --deep 时给每个子模块追加 --force；复盘是纯派生步，
    # 每次运行都全量重算，没有 deep/增量之分，这里只接受参数不做分支。
    ap.add_argument("--force", action="store_true", help="兼容 --deep 透传（派生步无增量口径）")
    args = ap.parse_args(argv)
    build_payload(as_of=args.as_of, do_archive=not args.no_archive,
                  publish=(not args.no_archive) or args.publish)


if __name__ == "__main__":
    main()
