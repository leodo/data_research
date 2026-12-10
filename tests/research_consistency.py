# -*- coding: utf-8 -*-
"""W8 §6：三处 research 副本（research_cards / daily_report / review_data）的
``cards_sha1`` 一致性契约。

断言口径（docs/design/RESEARCH_COVERAGE.md §6）：

* 三份产物嵌入的 research ``as_of`` 相同（同一天的研究快照）→ ``cards_sha1`` 必须一致；
* 不同日构建（``as_of`` 不同）→ 允许不同，只要求各自带上 as_of，不能误报；
* 任何一处被手改 / 卡片内容变了副本没跟上 → 判红。

零网络；构建链在临时目录里跑（不读写仓库 data/）。真实产物只在「三处都已是新格式」
时做只读核对，旧产物（无 cards_sha1）显式 SKIP。

运行：python -m tests.research_consistency
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from tests._harness import Suite, temp_dir
from workbench import core
from workbench.pipeline import build_daily_report as BDF
from workbench.research import cards as C
from workbench.review import build as RB

ROOT = Path(__file__).resolve().parents[1]
STALE = "0" * 64


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- 最小研究输入
def _research_inputs(root: Path, as_of: str, variant: int = 1) -> None:
    """verifiability + odds/ic audit 的最小输入（cards.build 只读这三份）。"""
    bottom_status = "testable" if variant == 1 else "low_power"
    _write_json(root / "verifiability.json", {
        "schema_version": 1,
        "meta": {"as_of": as_of},
        "rows": [
            {"key": "below_net_ratio", "name": "破净率", "group": "估值",
             "scope": "global", "status": "unbalanced", "n": 2600, "balance": 0.04,
             "n_eff": 131.5, "mde_pp": 3.14, "power_reason": "尾部失衡"},
            {"key": "bottom_score", "name": "底部共振", "group": "顶底",
             "scope": "global", "status": bottom_status, "n": 2600, "balance": 0.55,
             "n_eff": 40.0, "mde_pp": 2.0, "power_reason": ""},
            {"key": "composite", "name": "综合分", "group": "汇总",
             "scope": "none", "status": "unbalanced", "n": 120, "balance": 0.5,
             "n_eff": 5.0, "mde_pp": None, "power_reason": "周频"},
        ],
    })
    _write_json(root / "odds_audit.json", {
        "schema_version": 1,
        "meta": {"experiment": "odds_2026Q4", "as_of": as_of,
                 "spec_sha1": "a" * 40,
                 "generated_at": as_of + "T00:00:00Z"},
        "results": [
            {"key": "below_net_ratio", "h": 20, "p": None, "q": None,
             "status": "insufficient", "reason": "尾部分组不平衡",
             "balance": 0.04, "n_eff": 131.5},
            {"key": "bottom_score", "h": 20, "p": 0.26, "q": 0.6112,
             "status": "null", "reason": "CI 可排除 min_effect",
             "balance": 0.55, "n_eff": 40.0},
        ],
        "by_key": {
            "bottom_score": {"20": {"h": 20, "status": "null", "effect_pp": -1.2,
                                    "q": 0.6112, "balance": 0.55, "n_eff": 40.0,
                                    "reason": "CI 可排除 min_effect"}},
        },
    })
    _write_json(root / "ic_audit.json", {
        "schema_version": 1,
        "meta": {"experiment": "ic_2026Q4", "as_of": as_of, "kind": "ic",
                 "spec_sha1": "b" * 40,
                 "generated_at": as_of + "T00:00:00Z"},
        "results": [
            {"key": "bottom_score", "h": 20, "ic": 0.0785, "p": 0.4, "q": 0.8},
        ],
        "by_key": {
            "bottom_score": [{"h": 20, "ic": 0.0785, "ci_lo": -0.06,
                              "ci_hi": 0.21, "q": 0.8}],
        },
    })


# ---------------------------------------------------------------- 最小日报输入
def _daily_inputs(root: Path, as_of: str) -> None:
    """mood_data/confirm_data/confidence_data/index_data 最小结构（模拟历史 130 日）。"""
    idx = pd.bdate_range(end=as_of, periods=130)
    rng = np.random.default_rng(7)
    hs = 4000.0 + np.cumsum(rng.normal(0, 20, len(idx)))
    turning = [{"date": d.strftime("%Y-%m-%d"),
                "bottom": 40.0 + (i % 10), "top": 50.0 + (i % 7),
                "confirm": 1, "bottom_confirm": 1, "hs300": float(hs[i])}
               for i, d in enumerate(idx)]
    composite = [{"date": d.strftime("%Y-%m-%d"), "score": 35.0} for d in idx]
    _write_json(root / "mood_data.json", {
        "data_date": as_of,
        "turning_panel": {"history": turning, "current": {"state": "中性"}},
        "composite": {"history": composite, "date": as_of, "score": 35.0},
        "composite_date": as_of,
        "panels": {}, "macro_panels": {}, "signal_panels": {},
        "order": [], "macro_order": [], "signal_order": [],
    })
    _write_json(root / "confirm_data.json", {"data_date": as_of})
    _write_json(root / "confidence_data.json", {"today": {"date": as_of}})
    _write_json(root / "index_data.json", {"indices": {}, "unavailable": []})


def _run_daily(root: Path, research_payload: dict) -> dict:
    """在临时目录跑真实 build_daily_report.main()（只读输入、写临时产物）。"""
    def _write(name, obj, var, **kwargs):
        return core.write_json_js(name, obj, var, data_dir=root)

    with mock.patch.object(BDF, "DATA", root), \
            mock.patch.object(BDF, "ARCHIVE", root / "daily_reports"), \
            mock.patch.object(BDF, "write_json_js", _write), \
            mock.patch("workbench.research.refresh.run_if_due",
                       return_value={"ran": False}), \
            mock.patch("workbench.research.cards.publish",
                       lambda data_dir=None: research_payload), \
            mock.patch("workbench.ops.status.write_status",
                       return_value={"alerts": []}):
        BDF.main()
    return json.loads((root / "daily_report.json").read_text(encoding="utf-8"))


def _run_review(root: Path, as_of: str) -> dict:
    """在临时目录跑真实复盘组装（不归档、不发布 → 零写盘）。"""
    return RB.build_payload(as_of=as_of, data_dir=root, do_archive=False,
                            publish=False)


# ---------------------------------------------------------------- 一致性断言
def _entries(cards: dict, daily: dict, review: dict) -> dict:
    cmeta = cards.get("meta") or {}
    dmeta = ((daily.get("meta") or {}).get("research") or {})
    rmeta = (((review.get("sections") or {}).get("audit") or {}).get("research")
             or {})
    return {
        "cards": {"available": bool(cards.get("available")),
                  "as_of": cmeta.get("as_of"),
                  "sha1": cmeta.get("cards_sha1")},
        "daily": {"available": bool(dmeta.get("available")),
                  "as_of": dmeta.get("as_of"),
                  "sha1": dmeta.get("cards_sha1")},
        "review": {"available": bool(rmeta.get("available")),
                   "as_of": rmeta.get("as_of"),
                   "sha1": rmeta.get("cards_sha1")},
    }


def _consistency(cards: dict, daily: dict, review: dict) -> dict:
    """同日（嵌入 research as_of 相同）三处 cards_sha1 必须一致；不同日允许不同。"""
    entries = _entries(cards, daily, review)
    if not all(p["available"] for p in entries.values()):
        return {"ok": True, "same_as_of": False, "entries": entries,
                "skipped": "研究校验降级（available=False），不参与一致性断言",
                "errors": []}
    as_ofs = [p["as_of"] for p in entries.values()]
    same = all(a is not None for a in as_ofs) and len(set(as_ofs)) == 1
    errors: list[str] = []
    if same:
        missing = [name for name, p in entries.items() if not p["sha1"]]
        if missing:
            errors.append(f"同日 as_of={as_ofs[0]} 但缺 cards_sha1：{missing}")
        elif len({p["sha1"] for p in entries.values()}) > 1:
            detail = ", ".join(f"{name}={p['sha1']}" for name, p in entries.items())
            errors.append(f"同日 as_of={as_ofs[0]} 的 cards_sha1 不一致：{detail}")
    return {"ok": not errors, "same_as_of": same, "as_ofs": as_ofs,
            "entries": entries, "errors": errors}


def _same_day_case(s: Suite) -> None:
    with temp_dir("wb_consistency_same_") as root:
        _research_inputs(root, "2026-12-10")
        cards = C.build(data_dir=root)
        _write_json(root / "research_cards.json", cards)
        _daily_inputs(root, "2026-12-10")
        daily = _run_daily(root, cards)
        review = _run_review(root, "2026-12-10")
        out = _consistency(cards, daily, review)
        s.check("同日三处 cards_sha1 一致", out["ok"] and out["same_as_of"], str(out))
        csha = cards["meta"]["cards_sha1"]

        dres = (daily.get("meta") or {}).get("research") or {}
        s.check("daily meta.research 带 cards_sha1",
                dres.get("cards_sha1") == csha, str(dres.get("cards_sha1")))
        s.check("daily 旧 research 字段保留",
                {"available", "as_of", "counts"} <= set(dres), str(sorted(dres)))
        rres = (((review.get("sections") or {}).get("audit") or {}).get("research")
                or {})
        s.check("review sections.audit.research 带 cards_sha1",
                rres.get("cards_sha1") == csha, str(rres.get("cards_sha1")))
        s.check("review 旧 research 字段保留",
                {"available", "as_of", "counts"} <= set(rres), str(sorted(rres)))
        s.check("卡片内容哈希自洽", csha == C.cards_sha1(cards))

        # 人为改一处 → 红（三处都仍是同日 as_of）
        daily_bad = json.loads(json.dumps(daily))
        daily_bad["meta"]["research"]["cards_sha1"] = STALE
        bad = _consistency(cards, daily_bad, review)
        s.check("daily 改一处判红", not bad["ok"] and
                any("daily" in e for e in bad["errors"]), str(bad["errors"]))
        review_bad = json.loads(json.dumps(review))
        review_bad["sections"]["audit"]["research"]["cards_sha1"] = STALE
        bad = _consistency(cards, daily, review_bad)
        s.check("review 改一处判红", not bad["ok"] and
                any("review" in e for e in bad["errors"]), str(bad["errors"]))
        cards_changed = json.loads(json.dumps(cards))
        cards_changed["by_key"]["bottom_score"]["status"] = "verified"
        cards_changed["meta"]["cards_sha1"] = C.cards_sha1(cards_changed)
        bad = _consistency(cards_changed, daily, review)
        s.check("卡片内容变更未同步副本判红", not bad["ok"], str(bad["errors"]))

        # 缺字段（旧格式副本混进同日）也算不一致
        daily_old = json.loads(json.dumps(daily))
        daily_old["meta"]["research"].pop("cards_sha1", None)
        bad = _consistency(cards, daily_old, review)
        s.check("同日缺 cards_sha1 判红", not bad["ok"] and
                any("缺 cards_sha1" in e for e in bad["errors"]), str(bad["errors"]))
        return cards


def _different_day_case(s: Suite, cards_a: dict) -> None:
    with temp_dir("wb_consistency_diff_") as root:
        # B 日：研究内容与 as_of 都变了 → 新哈希
        _research_inputs(root, "2026-12-11", variant=2)
        cards_b = C.build(data_dir=root)
        s.check("不同日卡片哈希不同（内容也变了）",
                cards_b["meta"]["cards_sha1"] != cards_a["meta"]["cards_sha1"])
        _write_json(root / "research_cards.json", cards_b)
        _daily_inputs(root, "2026-12-11")
        daily_b = _run_daily(root, cards_b)
        # review 嵌的还是 A 日旧卡片（真实世界里回看归档就是旧副本）
        _write_json(root / "research_cards.json", cards_a)
        review_b = _run_review(root, "2026-12-11")
        out = _consistency(cards_b, daily_b, review_b)
        s.check("不同日不误报", out["ok"] and not out["same_as_of"], str(out))
        s.check("不同日各自保留 as_of", out["entries"]["cards"]["as_of"] == "2026-12-11"
                and out["entries"]["daily"]["as_of"] == "2026-12-11"
                and out["entries"]["review"]["as_of"] == "2026-12-10",
                str(out["entries"]))
        # 伪装成同日 → 必须红（不同副本不能靠改 as_of 蒙混）
        forged = json.loads(json.dumps(review_b))
        forged["sections"]["audit"]["research"]["as_of"] = "2026-12-11"
        bad = _consistency(cards_b, daily_b, forged)
        s.check("不同副本伪装同日判红", not bad["ok"], str(bad["errors"]))


def _production_case(s: Suite) -> None:
    """真实产物只读核对：三处都已是新格式时才断言；旧格式显式 SKIP。"""
    paths = {name: ROOT / "data" / f"{name}.json"
             for name in ("research_cards", "daily_report", "review_data")}
    if not all(p.exists() for p in paths.values()):
        print("  SKIP  生产产物不全，跳过只读一致核对（CI 正常）")
        return
    loaded = {name: json.loads(paths[name].read_text(encoding="utf-8"))
              for name in paths}
    entries = _entries(loaded["research_cards"], loaded["daily_report"],
                       loaded["review_data"])
    if not all(p["sha1"] for p in entries.values()):
        print("  SKIP  生产产物尚未按 W8 重新构建（无 cards_sha1）")
        return
    out = _consistency(loaded["research_cards"], loaded["daily_report"],
                       loaded["review_data"])
    s.check("生产三处 cards_sha1 一致（同 as_of 时）", out["ok"], str(out["errors"]))


def main() -> int:
    s = Suite("research consistency")
    cards_a = _same_day_case(s)
    _different_day_case(s, cards_a)
    _production_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
