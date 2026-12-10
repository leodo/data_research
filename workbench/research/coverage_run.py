# -*- coding: utf-8 -*-
"""W8b 覆盖扩展编排：把「testable 且未测」的序列做成独立 exploratory spec 跑批。

设计见 docs/design/RESEARCH_COVERAGE.md §4（扩展顺序）与 W8b 任务：

* 输入只读：``data/research/coverage.json``（testable 且 odds/ic 未测的 key）；
* 生成两份独立 spec：``specs/coverage_odds_2026Q4.json`` /
  ``specs/coverage_ic_2026Q4.json``（as_of 与现有 spec 一致；preregistered_at 留空）；
* 调 runner（odds）与 runner_alt（ic）时一律 ``--exploratory`` + ``--no-snapshot``，
  ``--out`` 用 ``coverage_*_audit``，且 ``--data-dir`` 指到
  ``data/research/coverage_audits/stage/<kind>``——主 ``odds_audit`` / ``ic_audit`` /
  ``event_audit`` 绝不参与写入与归档；
* 汇总写 ``data/research/coverage_audits/<kind>.json``（n_tested / n_gated /
  status 分布 / 逐格证据 / errors），失败显式记录 error，不伪造数字；
* 汇总完成后重建 ``data/research/coverage.json``（exploratory 轴 additive，不计入
  confirmatory counts，不改变任何 verdict）。

用法：
    python -m workbench.research.coverage_run --dry-run     # 只打印计划（零写）
    python -m workbench.research.coverage_run --write-specs # 只生成/刷新两份 spec
    python -m workbench.research.coverage_run --run         # 真实跑批 + 汇总 + 重建 coverage
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import coverage as CV
from workbench.research import experiment as X
from workbench.research import registry as REG
from workbench.review import catalog as CAT

SCHEMA = 1
KINDS = ("odds", "ic")
DEFAULT_REASON = "W8 覆盖扩展探索"
AUTHOR = "w8-expand"
SPEC_NAMES = {"odds": "coverage_odds_2026Q4", "ic": "coverage_ic_2026Q4"}
OUT_NAMES = {"odds": "coverage_odds_audit", "ic": "coverage_ic_audit"}
# 与现有 specs/odds_2026Q4.json、specs/ic_2026Q4.json 同口径：
# 20 日主检验、60 日稳健性；赔率 60 日 MDE 门槛更严（12pp），IC 无方向门槛。
HORIZONS = {"odds": (20, 60), "ic": (20, 60)}
MIN_EFFECT_PP = {"odds": {20: 4.0, 60: 12.0}, "ic": {20: 0.0, 60: 0.0}}
N_BOOT = {"odds": 2000, "ic": 800}
SPEC_REL_DIR = ("specs",)
AUDITS_REL_DIR = ("research", "coverage_audits")
AS_OF_SPEC = "odds_2026Q4.json"       # 现有 spec 的 as_of 作为数据截断口径


class CoverageRunError(RuntimeError):
    """输入缺失/损坏、计划非法；调用方不得假装成功。"""


# ---------------------------------------------------------------- 路径 / JSON
def _data_root(data_dir=None) -> Path:
    return Path(data_dir or DATA)


def _spec_root(spec_dir=None) -> Path:
    return Path(spec_dir or (ROOT / Path(*SPEC_REL_DIR)))


def audits_dir(data_dir=None) -> Path:
    return _data_root(data_dir) / Path(*AUDITS_REL_DIR)


def coverage_path(data_dir=None) -> Path:
    return _data_root(data_dir) / Path(*CV.REL_DIR)


def _read_json(path, what: str) -> dict:
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise CoverageRunError(f"{what}不可读：{path}：{type(e).__name__}: {e}") from None
    except ValueError as e:
        raise CoverageRunError(f"{what}损坏（JSON 非法）：{path}：{e}") from None
    if not isinstance(obj, dict):
        raise CoverageRunError(f"{what}顶层必须是对象：{path}")
    return obj


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _display(path) -> str:
    """仓库内路径显示成相对 ROOT 的 posix 形式，便于日志与测试断言。"""
    try:
        return Path(path).resolve().relative_to(ROOT.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def _display_in(path, data_root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(data_root).resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def _int_or_none(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _float_or_none(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return round(f, 6) if math.isfinite(f) else None


def _p(value):
    """audit 格子的 p：必须是 [0,1] 有限数，否则视为未测（与 family 口径一致）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f) or f < 0.0 or f > 1.0:
        return None
    return f


def _sha256_file(path) -> str:
    p = Path(path)
    if not p.exists():
        return ""
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return ""


# ---------------------------------------------------------------- 计划
def load_coverage(data_dir=None) -> dict:
    """读 ``data/research/coverage.json``；缺失/损坏明确报错，不降级为空。"""
    path = coverage_path(data_dir)
    if not path.exists():
        raise CoverageRunError(
            f"缺少 {path}；先跑 python -m workbench.research.coverage")
    return _read_json(path, "覆盖率矩阵")


def select_keys(coverage: dict, kind: str) -> list[str]:
    """筛出 ``verifiability == testable`` 且该 kind ``tested == false`` 的 key。"""
    if kind not in KINDS:
        raise CoverageRunError(f"未知 kind：{kind!r}（只接 {list(KINDS)}）")
    keys = coverage.get("keys")
    if not isinstance(keys, dict) or not keys:
        raise CoverageRunError("coverage.json 无有效 keys（先重建覆盖矩阵）")
    out: list[str] = []
    for key in sorted(keys):
        row = keys.get(key)
        if not isinstance(row, dict):
            continue
        if str(row.get("verifiability") or "") != "testable":
            continue
        kind_row = row.get(kind)
        tested = bool(kind_row.get("tested")) if isinstance(kind_row, dict) else False
        if not tested:
            out.append(str(key))
    return out


def sign_for(key: str) -> tuple[int, str]:
    """方向先验：catalog.stance=高分位对应的当下冷热，赔率符号取其反向。

    ``stance=0``（无方向）或 catalog 未登记 → 按 +1 探索，并显式标明依据。
    这只是 exploratory 的方向假设，不构成任何已验证结论。
    """
    spec = CAT.BY_KEY.get(key)
    if spec is None:
        return 1, "catalog 未登记 stance"
    stance = int(getattr(spec, "stance", 0) or 0)
    if stance not in (-1, 1):
        return 1, f"catalog.stance={stance}（无方向）"
    return -stance, f"catalog.stance={stance}"


def _hypothesis_note(key: str, kind: str, prior: str) -> str:
    name = REG.BY_KEY[key].name if key in REG.BY_KEY else key
    if kind == "ic":
        return f"W8 覆盖扩展：{name}；IC 双侧关联，不设方向先验"
    return f"W8 覆盖扩展：{name}；方向先验 {prior}（仅探索，不翻 verified）"


def build_hypotheses(kind: str, keys: list[str]) -> list[dict]:
    rows: list[dict] = []
    for key in sorted(set(keys)):
        prior, sign = "IC 无方向", 1
        if kind == "odds":
            sign, prior = sign_for(key)
        for h in HORIZONS[kind]:
            rows.append({
                "key": key, "sign": sign, "horizon": int(h),
                "min_effect_pp": float(MIN_EFFECT_PP[kind][h]),
                "kind": kind, "transform": "pct_exp",
                "note": _hypothesis_note(key, kind, prior),
            })
    rows.sort(key=lambda r: (r["key"], r["horizon"]))
    return rows


def build_spec(kind: str, keys: list[str], *, as_of: str) -> dict:
    """生成一份独立 exploratory spec（dict；JSON 字节确定）。"""
    hyps = build_hypotheses(kind, keys)
    if not hyps:
        raise CoverageRunError(f"{kind}: 没有可跑 hypothesis")
    if kind == "odds":
        note = (f"W8 覆盖扩展 exploratory：coverage.json 中 testable 且 odds 未测的 "
                f"{len(keys)} 条 × 20/60 日、单基准 HS300；20 日主检验，60 日稳健性；"
                "sign 取 catalog.stance 的反向状态先验（无方向按 +1 探索）；"
                "预登记时间为空 = 只作探索，不翻 verified、不进 catalog。")
    else:
        note = (f"W8 覆盖扩展 exploratory：coverage.json 中 testable 且 IC 未测的 "
                f"{len(keys)} 条 × 20/60 日；IC 双侧关联不设方向；"
                "预登记时间为空 = 只作探索，不翻 verified、不进 catalog。")
    return {
        "name": SPEC_NAMES[kind],
        "as_of": as_of,
        "benchmark": "hs300",
        "transform": "pct_exp",
        "n_boot": int(N_BOOT[kind]),
        "min_blocks": 30,
        "min_balance": 0.5,
        "alpha": 0.05,
        "preregistered_at": "",
        "author": AUTHOR,
        "note": note,
        "hypotheses": hyps,
    }


def render_spec(spec: dict) -> str:
    """spec 入库文本：1 空格缩进 + 行尾换行；同 dict 同字节。"""
    return json.dumps(spec, ensure_ascii=False, indent=1, allow_nan=False) + "\n"


def spec_from_dict(spec: dict) -> X.ExperimentSpec:
    """由生成 dict 造 ExperimentSpec（用于预览 spec_sha1，不落盘）。"""
    hyps = tuple(X.Hypothesis(**h) for h in spec.get("hypotheses") or [])
    return X.ExperimentSpec(
        name=spec["name"], as_of=spec["as_of"], hypotheses=hyps,
        benchmark=spec.get("benchmark", "hs300"),
        transform=spec.get("transform", "pct_exp"),
        n_boot=int(spec.get("n_boot", 4000)),
        min_blocks=int(spec.get("min_blocks", 30)),
        min_balance=float(spec.get("min_balance", 0.5)),
        alpha=float(spec.get("alpha", 0.05)),
        preregistered_at=spec.get("preregistered_at", ""),
        author=spec.get("author", ""), note=spec.get("note", ""),
        extra=spec.get("extra") or {},
    )


def default_as_of(spec_dir=None) -> str:
    """现有 odds spec 的 as_of（数据截断口径）；缺失返回空串。"""
    path = _spec_root(spec_dir) / AS_OF_SPEC
    if not path.exists():
        return ""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(obj.get("as_of") or "")[:10]


def resolve_as_of(coverage: dict, spec_dir=None, explicit: str = "") -> str:
    as_of = (str(explicit or "").strip()
             or default_as_of(spec_dir)
             or str(coverage.get("as_of") or "")[:10])
    if not as_of:
        raise CoverageRunError(
            "无法确定 as_of：请显式 --as-of，或先有 specs/odds_2026Q4.json")
    return as_of[:10]


def build_plan(coverage: dict, *, as_of: str, spec_dir=None) -> dict:
    """生成两份 spec 的完整计划（不写盘）；含 spec 文本、路径与 spec_sha1 预览。"""
    root = _spec_root(spec_dir)
    kinds: dict[str, dict] = {}
    for kind in KINDS:
        keys = select_keys(coverage, kind)
        info: dict = {
            "kind": kind,
            "keys": keys,
            "n_keys": len(keys),
            "horizons": list(HORIZONS[kind]) if keys else [],
            "spec_name": SPEC_NAMES[kind],
            "spec_path": str(root / f"{SPEC_NAMES[kind]}.json"),
            "spec": None,
            "spec_text": None,
            "spec_sha1": "",
            "spec_state": "no_keys",
        }
        if keys:
            spec = build_spec(kind, keys, as_of=as_of)
            info.update({
                "spec": spec,
                "spec_text": render_spec(spec),
                "spec_sha1": spec_from_dict(spec).sha1(),
                "spec_state": "planned",
            })
        kinds[kind] = info
    return {"as_of": as_of, "family": str(coverage.get("family") or ""),
            "kinds": kinds}


def ensure_specs(plan: dict, *, write: bool = True) -> dict:
    """把计划里的 spec 与 ``specs/`` 现状对账：missing/stale → 写（write=True）。"""
    result: dict = {"written": [], "fresh": [], "stale": [], "missing": [],
                    "skipped": []}
    for kind in KINDS:
        info = plan["kinds"][kind]
        if not info["keys"]:
            info["spec_state"] = "no_keys"
            result["skipped"].append(kind)
            continue
        path = Path(info["spec_path"])
        if not path.exists():
            state = "missing"
        else:
            try:
                current = path.read_text(encoding="utf-8")
            except OSError as e:
                raise CoverageRunError(
                    f"spec 不可读：{path}：{type(e).__name__}: {e}") from None
            state = "fresh" if current == info["spec_text"] else "stale"
        if state != "fresh":
            result[state].append(str(path))
            if write:
                core.atomic_write_text(path, info["spec_text"])
                state = "written"
                result["written"].append(str(path))
        else:
            result["fresh"].append(str(path))
        info["spec_state"] = state
    return result


# ---------------------------------------------------------------- 跑批
def _invoke_default(kind: str, spec_path: str, stage_dir: Path, reason: str) -> dict:
    """真实调用 runner/runner_alt：exploratory + no_snapshot + 独立 out/data_dir。"""
    spec = X.ExperimentSpec.from_json(spec_path)
    common = dict(write=True, artifacts=False, trial_log=False,
                  out_name=OUT_NAMES[kind], no_snapshot=True,
                  exploratory=True, reason=reason, data_dir=stage_dir)
    if kind == "odds":
        from workbench.research import runner as RUN
        payload, _manifest, _results = RUN.run(spec, **common)
    else:
        from workbench.research import runner_alt as RUN_ALT
        payload, _manifest, _results = RUN_ALT.run(spec, **common)
    return payload


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, SystemExit):
        args = getattr(exc, "code", None)
        if isinstance(args, str) and args.strip():
            return args.strip()
        if args in (None, 0):
            return "SystemExit（无消息）"
        return f"SystemExit({args!r})"
    return f"{type(exc).__name__}: {exc}"


def _cells_summary(results: list[dict]) -> tuple:
    """逐格证据 + 计数；无效/非法数字一律 None（不伪造）。"""
    statuses = Counter(str(r.get("status")) for r in results if r.get("status"))
    verdicts = Counter(str(r.get("verdict")) for r in results if r.get("verdict"))
    cells = []
    keys_tested, keys_seen = set(), set()
    for row in results:
        key = str(row.get("key") or "")
        if not key:
            continue
        keys_seen.add(key)
        if _p(row.get("p")) is not None:
            keys_tested.add(key)
        cell = {"key": key, "h": row.get("h"), "p": _p(row.get("p")),
                "q": _float_or_none(row.get("q"))}
        if row.get("status"):
            cell["status"] = str(row["status"])
        if row.get("verdict"):
            cell["verdict"] = str(row["verdict"])
        cells.append(cell)
    cells.sort(key=lambda c: (c["key"], c["h"] if isinstance(c["h"], int) else -1))
    return cells, dict(sorted(statuses.items())), dict(sorted(verdicts.items())), \
        sorted(keys_tested), sorted(keys_seen)


def _success_summary(kind: str, payload: dict, *, plan: dict, stage_dir: Path,
                     data_root: Path, reason: str) -> dict:
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    results = [r for r in (payload.get("results") or []) if isinstance(r, dict)]
    cells, statuses, verdicts, keys_tested, keys_seen = _cells_summary(results)
    info = plan["kinds"][kind]
    n_cells = _int_or_none(meta.get("n_cells"))
    if n_cells is None:
        n_cells = len(results)
    n_tested = _int_or_none(meta.get("n_tested"))
    if n_tested is None:
        n_tested = sum(1 for c in cells if c["p"] is not None)
    n_gated = _int_or_none(meta.get("n_gated"))
    if n_gated is None:
        n_gated = max(0, n_cells - n_tested)
    audit = stage_dir / f"{OUT_NAMES[kind]}.json"
    alpha = 0.05
    try:
        alpha = float((info.get("spec") or {}).get("alpha", 0.05))
    except (TypeError, ValueError):
        alpha = 0.05
    return {
        "schema_version": SCHEMA,
        "kind": kind,
        "status": "ok",
        "mode": str(meta.get("mode") or "exploratory"),
        "reason": str(meta.get("exploratory_reason") or reason),
        "spec_name": str(meta.get("experiment") or info["spec_name"]),
        "spec_sha1": str(meta.get("spec_sha1") or info["spec_sha1"]),
        "as_of": str(meta.get("as_of") or plan["as_of"]),
        "family": str(meta.get("family") or ""),
        "generated_at": _now(),
        "alpha": alpha,
        "n_series": _int_or_none(meta.get("n_series")) or len(keys_seen),
        "n_cells": n_cells,
        "n_tested": n_tested,
        "n_gated": n_gated,
        "statuses": statuses,
        "verdicts": verdicts,
        "keys_selected": list(info["keys"]),
        "keys_tested": keys_tested,
        "keys_gated": [k for k in info["keys"] if k in keys_seen
                       and k not in keys_tested],
        "keys_missing": [k for k in info["keys"] if k not in keys_seen],
        "cells": cells,
        "global_q_min": _float_or_none(meta.get("global_q_min")),
        "family_q_min": _float_or_none(meta.get("family_q_min")),
        "promotion_blocked_by": sorted(str(x) for x in
                                       (meta.get("promotion_blocked_by") or [])),
        "audit": _display_in(audit, data_root),
        "audit_sha256": _sha256_file(audit),
        "errors": [],
        "error": "",
    }


def _error_summary(kind: str, *, plan: dict, reason: str, error: str) -> dict:
    info = plan["kinds"][kind]
    return {
        "schema_version": SCHEMA,
        "kind": kind,
        "status": "error",
        "mode": "exploratory",
        "reason": reason,
        "spec_name": info["spec_name"],
        "spec_sha1": info["spec_sha1"],
        "as_of": plan["as_of"],
        "family": plan.get("family") or "",
        "generated_at": _now(),
        "alpha": 0.05,
        "n_series": None,
        "n_cells": None,
        "n_tested": None,
        "n_gated": None,
        "statuses": {},
        "verdicts": {},
        "keys_selected": list(info["keys"]),
        "keys_tested": [],
        "keys_gated": [],
        "keys_missing": list(info["keys"]),
        "cells": [],
        "global_q_min": None,
        "family_q_min": None,
        "promotion_blocked_by": [],
        "audit": "",
        "audit_sha256": "",
        "errors": [error],
        "error": error,
    }


def no_keys_summary(kind: str, *, plan: dict, reason: str) -> dict:
    info = plan["kinds"][kind]
    summary = _error_summary(kind, plan=plan, reason=reason, error="")
    summary.update({"status": "no_keys", "errors": [],
                    "keys_selected": [], "keys_missing": []})
    return summary


def _write_summary(base: Path, kind: str, summary: dict) -> Path:
    path = base / CV.EXPLORATORY_FILES[kind]
    core.atomic_write_text(
        path, json.dumps(summary, ensure_ascii=False, indent=1, allow_nan=False) + "\n")
    return path


def run_plan(data_dir=None, *, spec_dir=None, as_of: str = "",
             reason: str = DEFAULT_REASON, invoke=None, update_coverage: bool = True,
             families_path=None) -> dict:
    """执行覆盖扩展：确保 spec → 跑 kind → 写汇总 → （可选）重建 coverage.json。"""
    data_root = _data_root(data_dir)
    coverage = load_coverage(data_dir)
    as_of = resolve_as_of(coverage, spec_dir, as_of)
    plan = build_plan(coverage, as_of=as_of, spec_dir=spec_dir)
    plan["reason"] = reason
    spec_state = ensure_specs(plan, write=True)
    base = audits_dir(data_dir)
    invoke = invoke or _invoke_default
    summaries: dict[str, dict] = {}
    errors: list[str] = []
    for kind in KINDS:
        info = plan["kinds"][kind]
        if not info["keys"]:
            summary = no_keys_summary(kind, plan=plan, reason=reason)
            _write_summary(base, kind, summary)
            summaries[kind] = summary
            continue
        stage_dir = base / "stage" / kind
        try:
            payload = invoke(kind, info["spec_path"], stage_dir, reason)
        except (SystemExit, Exception) as e:  # noqa: BLE001 —— 跑批失败要留审计，不中断另一 kind
            msg = _error_text(e)
            summary = _error_summary(kind, plan=plan, reason=reason, error=msg)
            _write_summary(base, kind, summary)
            summaries[kind] = summary
            errors.append(f"{kind}: {msg}")
            continue
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            msg = "runner 返回 payload 非法（缺 results）"
            summary = _error_summary(kind, plan=plan, reason=reason, error=msg)
            _write_summary(base, kind, summary)
            summaries[kind] = summary
            errors.append(f"{kind}: {msg}")
            continue
        summary = _success_summary(kind, payload, plan=plan, stage_dir=stage_dir,
                                   data_root=data_root, reason=reason)
        _write_summary(base, kind, summary)
        summaries[kind] = summary
        if summary["error"]:
            errors.append(f"{kind}: {summary['error']}")

    coverage_file = ""
    coverage_errors: list[str] = []
    if update_coverage:
        try:
            payload = CV.build(data_dir=data_dir, families_path=families_path)
            coverage_file = str(CV.write(payload, data_dir))
        except CV.CoverageError as e:
            coverage_errors.append(f"coverage 重建失败：{e}")
    errors.extend(coverage_errors)
    return {
        "schema_version": SCHEMA,
        "as_of": as_of,
        "reason": reason,
        "plan": plan,
        "spec_state": spec_state,
        "summaries": summaries,
        "coverage_path": coverage_file,
        "coverage_error": "; ".join(coverage_errors),
        "outputs": [str(base / CV.EXPLORATORY_FILES[k]) for k in KINDS],
        "errors": errors,
    }


# ---------------------------------------------------------------- 打印
def _print_plan(plan: dict, spec_state: dict, *, data_dir=None,
                update_coverage: bool = True) -> None:
    print("=== W8 覆盖扩展 exploratory 计划 ===")
    print(f"as_of={plan['as_of']} family={plan['family'] or '—'} "
          f"reason={plan.get('reason') or DEFAULT_REASON}")
    for kind in KINDS:
        info = plan["kinds"][kind]
        if not info["keys"]:
            print(f"{kind}: 0 条未测 testable（跳过）")
            continue
        print(f"{kind}: n_keys={info['n_keys']} horizons={info['horizons']} "
              f"spec={_display(info['spec_path'])} ({info['spec_state']}) "
              f"spec_sha1={info['spec_sha1'][:12]} "
              f"n_cells={len(info['spec']['hypotheses'])}")
        print("  keys: " + ", ".join(info["keys"]))
    written = spec_state.get("written") or []
    if written:
        print(f"spec 将写入：{', '.join(_display(p) for p in written)}")
    base = audits_dir(data_dir)
    print(f"汇总输出：{_display(base)}/{{{','.join(CV.EXPLORATORY_FILES[k] for k in KINDS)}}}")
    print("  （runner 的 data_dir 指向其 stage/<kind>/，绝不写主 odds/ic/event audit）")
    if update_coverage:
        print(f"跑批后将重建：{_display(coverage_path(data_dir))}（exploratory 轴 additive）")
    print("dry-run：零写；--run 实际以 --exploratory 跑批")


def _print_run(out: dict) -> None:
    print("=== W8 覆盖扩展 exploratory 跑批 ===")
    st = out["spec_state"]
    print(f"as_of={out['as_of']} reason={out['reason']} "
          f"spec_written={len(st.get('written') or [])} "
          f"spec_fresh={len(st.get('fresh') or [])}")
    for kind in KINDS:
        s = out["summaries"][kind]
        if s["status"] == "ok":
            print(f"{kind}: n_series={s['n_series']} n_cells={s['n_cells']} "
                  f"n_tested={s['n_tested']} n_gated={s['n_gated']} "
                  f"statuses={s['statuses']} verdicts={s['verdicts']} "
                  f"q_min={s['family_q_min']}")
        elif s["status"] == "no_keys":
            print(f"{kind}: 无未测 testable key（跳过）")
        else:
            print(f"{kind}: ERROR {s['error']}")
    for path in out["outputs"]:
        print(f"written={_display(path)}")
    if out["coverage_path"]:
        print(f"coverage written={_display(out['coverage_path'])}")
    elif out["coverage_error"]:
        print(f"  WARN  {out['coverage_error']}")
    for err in out["errors"]:
        print(f"  FAIL  {err}")


# ---------------------------------------------------------------- CLI
def main(argv=None, *, invoke=None) -> int:
    ap = argparse.ArgumentParser(
        description="W8b 覆盖扩展 exploratory 跑批（独立 audit，不写主 audit）")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划（零写；默认动作）")
    ap.add_argument("--run", action="store_true", help="真实跑批 + 汇总 + 重建 coverage")
    ap.add_argument("--write-specs", action="store_true", help="只生成/刷新两份 spec")
    ap.add_argument("--data-dir", default="", help="data 目录（默认 data/；测试用临时目录）")
    ap.add_argument("--spec-dir", default="", help="spec 目录（默认 specs/）")
    ap.add_argument("--as-of", default="", help="覆盖 as_of（默认与现有 spec 一致）")
    ap.add_argument("--reason", default=DEFAULT_REASON, help="exploratory 公开理由")
    ap.add_argument("--families", default="", help="families.json 路径（重建 coverage 用）")
    ap.add_argument("--no-update-coverage", action="store_true",
                    help="跑完不重建 data/research/coverage.json")
    args = ap.parse_args(argv)
    if sum(bool(x) for x in (args.run, args.write_specs, args.dry_run)) > 1:
        ap.error("--run / --write-specs / --dry-run 只能选一个")
    data_dir = args.data_dir or None
    spec_dir = args.spec_dir or None
    families_path = args.families or None
    try:
        if args.run:
            out = run_plan(data_dir, spec_dir=spec_dir, as_of=args.as_of,
                           reason=args.reason, invoke=invoke,
                           update_coverage=not args.no_update_coverage,
                           families_path=families_path)
            _print_run(out)
            return 2 if out["errors"] else 0
        coverage = load_coverage(data_dir)
        as_of = resolve_as_of(coverage, spec_dir, args.as_of)
        plan = build_plan(coverage, as_of=as_of, spec_dir=spec_dir)
        plan["reason"] = args.reason
        spec_state = ensure_specs(plan, write=bool(args.write_specs))
        if args.write_specs:
            print(f"spec 对账（as_of={as_of}）：")
            for path in spec_state["written"]:
                print(f"  written={_display(path)}")
            for path in spec_state["fresh"]:
                print(f"  fresh={_display(path)}")
            for kind in spec_state["skipped"]:
                print(f"  {kind}: 无未测 testable key，未生成 spec")
            return 0
        _print_plan(plan, spec_state, data_dir=data_dir,
                    update_coverage=not args.no_update_coverage)
        return 0
    except CoverageRunError as e:
        print(f"[coverage_run] 拒绝：{e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
