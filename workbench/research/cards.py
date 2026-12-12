# -*- coding: utf-8 -*-
"""把研究引擎的「可检验性 / 赔率五态 / IC」压成卡片可直接消费的校验元数据。

设计边界（docs/RESEARCH_ENGINE_DESIGN.md §15）：
* 只做**展示用校验**：告诉读者这张卡的 70/30 赔率读法是否可测、检验结论是什么；
* 不产生方向信号、不重算 p 值；未验证 ≠ 反向；
* 只读 `data/verifiability.json` / `odds_audit.json` / `ic_audit.json`，零网络；
* 条件格校验（conditional）另读 `data/research/directional/{conditional,replicate}.json`
  与仓库内 `specs/directional_oos_v1.json`，压成每卡 A2 预登记层级 / D2 存活格 /
  D8 可复现性；仍是**样本内体检状态**，不是终考结论；来源全缺时无 conditional 块；
* 输出 `data/research_cards.json/.js`（`window.RESEARCH_CARDS` 前缀），页面缺失时静默降级。

用法：python -m workbench.research.cards
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import registry as R

# cards_sha1 覆盖的字段：页面三处副本（research_cards / daily / review）只对
# 研究结论本体做一致性断言，meta（as_of、计数、note）与展示无关的字段不参与哈希。
SHA_FIELDS = ("aliases", "by_key")


def canonical_body(payload: dict) -> dict:
    """哈希输入的 canonical 形态：只取 SHA_FIELDS，缺失按空对象处理。"""
    body = {}
    for name in SHA_FIELDS:
        value = payload.get(name)
        body[name] = value if isinstance(value, dict) else {}
    return body


def cards_sha1(payload: dict) -> str:
    """研究卡片内容哈希：sha256(canonical JSON(aliases + by_key))。

    canonical 规则：键排序、无多余空白的分隔符、UTF-8；同一 payload 任意
    插入顺序/运行时重排都得到同一哈希。meta 不参与哈希，避免「改展示字段
    也让三处副本失配」以及自引用（meta.cards_sha1 本身）。
    """
    raw = json.dumps(canonical_body(payload), ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _num(x, nd=3):
    if x is None or isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    if not math.isfinite(f):
        return None
    return round(f, nd)


def _load(name: str, data_dir=DATA) -> dict | None:
    p = Path(data_dir) / name
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _odds_item(cells: dict) -> dict:
    out = {}
    for h, c in sorted(cells.items(), key=lambda kv: int(kv[0])):
        out[str(h)] = {
            "h": c.get("h"),
            "state": c.get("status"),
            "effect_pp": _num(c.get("effect_pp"), 2),
            "q": _num(c.get("q"), 4),
            "balance": _num(c.get("balance"), 3),
            "n_eff": _num(c.get("n_eff"), 1),
            "reason": c.get("reason") or "",
        }
    return out


def _empty(reason: str) -> dict:
    return {
        "schema_version": 1,
        "available": False,
        "meta": {
            "as_of": None, "verifiability_as_of": None,
            "odds_as_of": None, "ic_as_of": None, "event_as_of": None,
            "n_keys": 0, "counts": {}, "n_odds": 0, "n_ic": 0, "n_event": 0,
            "evidence": {}, "cards_sha1": None,
            "reason": reason,
            "note": "研究校验产物缺失；卡片降级为不显示校验，不阻塞构建。",
        },
        "aliases": {},
        "by_key": {},
    }


def _robustness(data_dir=DATA) -> dict:
    """C1 参数稳健性评级索引：(state, key, horizon) → {robust, verdict}。

    只读 ``data/research/directional/robustness.json``；缺文件返回 {}
    （CI 无该产物时 d2_cells 不带稳健性字段，前端降级为不显示）。
    """
    rob = _load("research/directional/robustness.json", data_dir) or {}
    idx: dict[tuple, dict] = {}
    for c in rob.get("cells") or []:
        idx[(str(c.get("state")), str(c.get("key")), c.get("horizon"))] = {
            "robust": c.get("robust"),
            "verdict": c.get("verdict") or "",
            "n_tail_q": c.get("n_tail_q"),
            "n_sig": c.get("n_sig"),
        }
    return idx


def _regime(data_dir=DATA) -> dict:
    """M2 体制分层索引：(state, key, horizon) → {category, diff_pp}。

    只读 ``data/research/directional/regime.json``；缺文件返回 {}
    （CI 无该产物时 d2_cells 不带体制字段，前端降级为不显示）。

    2026-12-12 M2：实测 D2 的 320 格里只有 71 格（22.2%）在趋势/震荡
    两个体制下同样成立，24 格是「真反转」（两侧 |edge| 都 >=10pp 但
    符号相反）。不带这个信息，读者会把「只在趋势市成立」的格当成
    全体制可用——这正是 M2 判据要求的：卡片必须标注适用体制。
    """
    reg = _load("research/directional/regime.json", data_dir) or {}
    idx: dict[tuple, dict] = {}
    for c in reg.get("summary") or []:
        cat = str(c.get("category") or "")
        idx[(str(c.get("state")), str(c.get("key")), c.get("horizon"))] = {
            "category": cat,
            "diff_pp": c.get("diff_pp"),
            "edge_trend_pp": c.get("edge_trend_pp"),
            "edge_range_pp": c.get("edge_range_pp"),
            # 「需打适用体制标签」= 真反转或两侧都强的幅度差异大。
            "regime_dependent": cat in (
                "真反转（两侧同号检验都强）", "幅度差异大"),
        }
    return idx


def _conditional(data_dir=DATA) -> dict:
    """条件格体检状态块：A2 预登记（specs）+ D2 存活格 + D8 可复现性。

    只读 ``data/research/directional/{conditional,replicate,robustness}.json``
    与仓库内 ``specs/directional_oos_v1.json``；三个来源全缺时返回 {}
    （CI 无 conditional 块）。
    tier 从 hypothesis note 提取（tier=xxx），sign/horizon 取结构化字段；
    D2 格为样本内存活（sig_fdr_cond），不是终考结论。

    2026-12-12 C1：每个 D2 格附参数稳健性评级（robust/verdict），
    因为实测 12 个存活格里只有 1 个在 tail_q 网格下稳健、4 个只在
    20% 这一档成立——不带这个信息，读者会把「参数撞出来的」当规律。
    """
    cond = _load("research/directional/conditional.json", data_dir) or {}
    rep = _load("research/directional/replicate.json", data_dir) or {}
    rob_idx = _robustness(data_dir)
    reg_idx = _regime(data_dir)
    spec: dict = {}
    sp = ROOT / "specs" / "directional_oos_v1.json"
    if sp.exists():
        try:
            spec = json.loads(sp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            spec = {}
    crows = [r for r in (cond.get("rows") or []) if r.get("sig_fdr_cond")]
    rrows = rep.get("rows") or []
    hyps = spec.get("hypotheses") or []
    extra = spec.get("extra") or {}
    cell_defs = extra.get("cell_definitions") or {}
    sched = extra.get("oos_schedule") or {}
    rules = extra.get("decision_rules") or {}
    keys = ({r.get("key") for r in crows} | {r.get("key") for r in rrows}
            | {h.get("key") for h in hyps})
    entries = []
    for k in sorted(x for x in keys if x):
        e: dict = {"l0_key": k}
        for h in hyps:
            if h.get("key") == k:
                e["a2_sign"] = h.get("sign")
                e["a2_horizon"] = h.get("horizon")
                mt = re.search(r"tier=(\w+)", str(h.get("note") or ""))
                e["a2_tier"] = mt.group(1) if mt else None
                e["a2_cell"] = cell_defs.get(k) or ""
        e["d2_cells"] = [
            {"state": r.get("state"), "horizon": r.get("horizon"),
             "edge_pp": _num(r.get("edge_pp"), 1), "q_cond": _num(r.get("q_cond"), 4),
             "direction": r.get("direction"), "n_signal": r.get("n_signal"),
             # C1 稳健性（缺 robustness.json 时不挂字段，前端自然降级）。
             **({"robust": rob_idx[(str(r.get("state")), str(r.get("key")),
                                    r.get("horizon"))]["robust"],
                 "robust_verdict": rob_idx[(str(r.get("state")), str(r.get("key")),
                                            r.get("horizon"))]["verdict"]}
                if (str(r.get("state")), str(r.get("key")), r.get("horizon"))
                in rob_idx else {}),
            # M2 体制分层（缺 regime.json 时不挂字段，前端自然降级）。
            # 实测 D2 的 320 格里只有 22.2% 在趋势/震荡两体制下同样成立，
            # 故「适用体制」必须进卡片，否则读者会把趋势市专属结论
            # 当成全体制可用。
            **({"regime_category": reg_idx[_k]["category"],
                "regime_diff_pp": reg_idx[_k]["diff_pp"],
                "regime_dependent": reg_idx[_k]["regime_dependent"]}
               if (_k := (str(r.get("state")), str(r.get("key")),
                          r.get("horizon"))) in reg_idx else {})}
            for r in crows if r.get("key") == k]
        e["d8"] = [
            {"target": r.get("target"), "state": r.get("state"), "horizon": r.get("horizon"),
             "edge_pp": _num(r.get("edge_pp"), 1), "q": _num(r.get("q"), 4),
             "sig": bool(r.get("sig")), "verdict": r.get("verdict") or ""}
            for r in rrows if r.get("key") == k]
        entries.append(e)
    if not entries:
        return {}
    # C3 概率校准（2026-12-12）：D4 walk-forward 的候选格概率系统性高估
    # 17.7pp（预测 0.669 vs 实际 0.492）。把这个事实挂到 conditional 块，
    # 读者看到卡片里的概率时知道要打多少折。缺 calibration.json 时不挂。
    cal = _load("research/directional/calibration.json", data_dir) or {}
    calib_summary = None
    if cal.get("available"):
        _bp = (cal.get("before") or {}).get("mean_pred")
        _ba = (cal.get("before") or {}).get("mean_actual")
        # _num 只做四舍五入不换算单位：0.1767 传 nd=1 会得到 0.2，
        # 必须显式 ×100 才是「高估 17.7pp」。
        _ovr = (_num((_bp - _ba) * 100, 1)
                if isinstance(_bp, (int, float)) and isinstance(_ba, (int, float))
                else None)
        calib_summary = {
            "n": cal.get("n"),
            "mean_pred_before": _bp,
            "mean_actual": _ba,
            "overestimate_pp": _ovr,
            "brier_before": (cal.get("before") or {}).get("brier"),
            "brier_after": (cal.get("after") or {}).get("brier"),
            "oof_note": cal.get("oof_note") or "",
            "disclaimer": cal.get("disclaimer") or "",
        }
    return {
        "as_of": spec.get("as_of") or cond.get("as_of"),
        "spec": spec.get("name") or "directional_oos_v1",
        "locked": str(spec.get("preregistered_at") or "")[:10] or None,
        "first_evaluation": sched.get("first_formal_evaluation"),
        "pass_rule": rules.get("pass"),
        "stop_rule": sched.get("stop_rule"),
        "calibration": calib_summary,
        "entries": entries,
        "note": "条件格=样本内体检（D2 全样本存活格，经严格切分/Tier2/B1 placebo 校准"
                "3/12 为真信号）；未验证 ≠ 反向；终考=未来 OOS（directional_oos_v1）。",
    }


def build(data_dir=DATA, allow_missing: bool = False) -> dict:
    ver = _load("verifiability.json", data_dir)
    if ver is None:
        if allow_missing:
            return _empty(f"缺少 {Path(data_dir) / 'verifiability.json'}")
        raise SystemExit(f"缺少 {Path(data_dir) / 'verifiability.json'}，先跑 "
                         "python -m workbench.research.verifiability")
    odds = _load("odds_audit.json", data_dir) or {}
    ic = _load("ic_audit.json", data_dir) or {}
    event = _load("event_audit.json", data_dir) or {}
    family = _load("research/family/efficacy_v1.json", data_dir) or {}
    cov_odds = _load("research/coverage_audits/odds.json", data_dir) or {}
    cov_ic = _load("research/coverage_audits/ic.json", data_dir) or {}
    odds_by = odds.get("by_key") or {}
    ic_by = ic.get("by_key") or {}
    event_by = event.get("by_key") or {}

    rows = {}
    for row in ver.get("rows") or []:
        key = row.get("key")
        if not key:
            continue
        item = {
            "key": key,
            "name": row.get("name") or key,
            "group": row.get("group") or "",
            "scope": row.get("scope") or "none",
            "status": row.get("status") or "no_data",
            "n": row.get("n"),
            "balance": _num(row.get("balance"), 3),
            "n_eff": _num(row.get("n_eff"), 1),
            "mde_pp": _num(row.get("mde_pp"), 2),
            "power_reason": row.get("power_reason") or "",
        }
        oc = odds_by.get(key)
        if oc:
            item["odds"] = {
                "as_of": (odds.get("meta") or {}).get("as_of"),
                "cells": _odds_item(oc),
            }
        icc = ic_by.get(key)
        if icc:
            cells = {}
            for c in icc:
                cells[str(c.get("h"))] = {
                    "h": c.get("h"),
                    "ic": _num(c.get("ic"), 4),
                    "ci": [_num(c.get("ci_lo"), 4), _num(c.get("ci_hi"), 4)],
                    "q": _num(c.get("q"), 4),
                }
            item["ic"] = {
                "as_of": (ic.get("meta") or {}).get("as_of"),
                "cells": cells,
            }
        ec = event_by.get(key)
        if ec:
            item["event"] = {
                "as_of": (event.get("meta") or {}).get("as_of"),
                "cells": [
                    {
                        "tail": c.get("tail"), "h": c.get("h"),
                        "n_events": c.get("n_events"),
                        "excess_pp": _num(c.get("excess_pp"), 2),
                        "win_pct": _num(c.get("win_pct"), 1),
                        "base_win_pct": _num(c.get("base_win_pct"), 1),
                        "q": _num(c.get("q"), 4),
                        "p": _num(c.get("p"), 4),
                    }
                    for c in ec
                ],
            }
        rows[key] = item

    # 条件格体检状态：按 canonical key 挂到对应行（rp/erp_attrib 同映射 erp，合并 entries）。
    cond_block = _conditional(data_dir)
    n_cond = 0
    if cond_block:
        protocol = {k: v for k, v in cond_block.items() if k != "entries"}
        by_canon: dict[str, list] = {}
        for e in cond_block["entries"]:
            canon = R.ALIASES.get(e["l0_key"], e["l0_key"])
            by_canon.setdefault(canon, []).append(e)
        for canon in sorted(by_canon):
            if canon in rows:
                rows[canon]["conditional"] = dict(protocol, entries=by_canon[canon])
                n_cond += 1

    aliases = {a: c for a, c in R.ALIASES.items() if c in rows}
    counts = {}
    for it in rows.values():
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    odds_meta = odds.get("meta") or {}
    ic_meta = ic.get("meta") or {}
    event_meta = event.get("meta") or {}
    ev_confirm = {
        "odds_tested": odds_meta.get("n_tested"),
        "odds_gated": odds_meta.get("n_gated"),
        "ic_tested": ic_meta.get("n_tested"),
        "event_tested": event_meta.get("n_tested"),
        "n_verified": int(odds_meta.get("n_verified") or 0)
                      + int(ic_meta.get("n_verified") or 0)
                      + int(event_meta.get("n_verified") or 0),
    }
    ev_explor = {
        "odds": {
            "n_tested": cov_odds.get("n_tested"),
            "n_gated": cov_odds.get("n_gated"),
            "q_min": cov_odds.get("family_q_min"),
            "statuses": cov_odds.get("statuses") or {},
        },
        "ic": {
            "n_tested": cov_ic.get("n_tested"),
            "n_gated": cov_ic.get("n_gated"),
            "q_min": cov_ic.get("family_q_min"),
        },
    }
    evidence = {
        "confirmatory": ev_confirm,
        "family": {
            "name": family.get("family"),
            "n_tests": family.get("n_tests"),
            "n_cells": family.get("n_cells"),
            "q_min": family.get("q_min"),
        },
        "exploratory": ev_explor,
    }
    payload = {
        "schema_version": 1,
        "available": True,
        "meta": {
            "as_of": (ver.get("meta") or {}).get("as_of"),
            "verifiability_as_of": (ver.get("meta") or {}).get("as_of"),
            "odds_as_of": (odds.get("meta") or {}).get("as_of"),
            "ic_as_of": (ic.get("meta") or {}).get("as_of"),
            "event_as_of": (event.get("meta") or {}).get("as_of"),
            "n_keys": len(rows),
            "counts": counts,
            "n_odds": len(odds_by),
            "n_ic": len(ic_by),
            "n_event": len(event_by),
            "n_conditional": n_cond,
            "conditional": ({k: v for k, v in cond_block.items() if k != "entries"}
                            if cond_block else None),
            "evidence": evidence,
            "note": "展示用研究校验：status=可检验性；odds=20/60 日赔率五态；"
                    "ic=20/60 日 IC；event=60 日事件研究；"
                    "conditional=条件格体检（A2 预登记层级/D2 存活格/D8 可复现性，"
                    "样本内状态非终考）。只读产物，未验证不等于反向，"
                    "禁止用 effect 符号挑方向。"
                    "cards_sha1=sha256(canonical JSON(aliases+by_key))，供日报/复盘副本对账。",
        },
        "aliases": dict(sorted(aliases.items())),
        "by_key": rows,
    }
    payload["meta"]["cards_sha1"] = cards_sha1(payload)
    return payload


def write(payload: dict, data_dir=DATA) -> dict:
    njson, njs = core.write_json_js("research_cards", payload, "RESEARCH_CARDS",
                                    data_dir=data_dir)
    return {"json_bytes": njson, "js_bytes": njs}


def publish(data_dir=DATA) -> dict:
    """构建链调用：有输入就发布，缺输入返回 available=False 且不写空文件。"""
    payload = build(data_dir, allow_missing=True)
    if payload.get("available"):
        write(payload, data_dir)
    return payload


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究校验 -> 卡片元数据")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--allow-missing", action="store_true",
                    help="缺 verifiability.json 时输出 available=False（构建链用）")
    args = ap.parse_args(argv)
    payload = build(args.data_dir, allow_missing=args.allow_missing)
    if not payload.get("available"):
        print(f"研究校验不可用：{payload['meta'].get('reason')}")
        return 0
    size = write(payload, args.data_dir)
    m = payload["meta"]
    print(f"=== research cards {m['as_of']} ===")
    print(f"序列 {m['n_keys']}；可检验性 {m['counts']}；"
          f"赔率 {m['n_odds']} 组；IC {m['n_ic']} 组；"
          f"cards_sha1={str(m.get('cards_sha1') or '')[:8]}")
    print(f"输出 data/research_cards.json ({size['json_bytes']}B) / .js")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
