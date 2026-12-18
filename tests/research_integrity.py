# -*- coding: utf-8 -*-
"""W1：研究诚信（预登记强制 / exploratory / 审计归档 / 全局 FDR）测试。

覆盖 docs/design/RESEARCH_INTEGRITY.md §8 的 12 条，外加 D5 扩展（第 13 条）：

13. ``directional_v1`` 预登记（D5）：family 登记且不并入 efficacy_v1（W8b）、spec 可
    加载、未锁拒绝 confirmatory、锁定后放行、exploratory 永不 verified、global_q 存在。

1. 无锁 + confirmatory → SystemExit，错误含 lock 提示（先于 Panel.load）；
2. 无锁 + exploratory → 跑通，audit ``mode=exploratory``，``verified=0``；
3. 锁定后同 hash → 通过；重复 lock 为确认、不重复追加；
4. 改 spec 后 confirmatory → SystemExit，错误含两个 hash；
5. ``--relock`` → registry 追加，旧条目保留，``supersedes`` 正确；
6. ``preregistered_at`` 为空/晚于 ``locked_at`` → 拒绝 confirmatory；
7. 旧 audit 迁移 → registry 有 legacy 条目，audit 数字/字节不变；
8. 归档：第二次跑批前旧 audit 复制到 ``audits/``，sha256 一致，索引只增；
9. family 全局 BH known-answer + ``--check`` 与 audits 一致；
10. 全局 q 不过 / 缺失 → ``verified`` 被阻断，``promotion_blocked_by`` 含 global_fdr；
11. registry 损坏 → 拒绝且不写 audit；
12. 归档失败（路径被占用）→ 不覆盖旧 audit。

另有：audit/manifest/trial_log 的 W1 字段、family ``--backfill`` 只动 meta。
全部临时目录、零网络；不写仓库 ``specs/registry.json`` 与 ``data/``。
运行：python -m tests.research_integrity
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from dataclasses import asdict, replace
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import workbench.research.panel as PANEL
import workbench.research.universe as UNI
from tests._harness import Suite, temp_dir
from workbench.research import experiment as X
from workbench.research import family as FAM
from workbench.research import lock as L
from workbench.research import registry as RB
from workbench.research import report as R
from workbench.research import runner as RUN
from workbench.research import verdict as V
from workbench.research.power import PowerResult
from workbench.paths import ROOT

AS_OF = "2025-12-31"
SPEC_NAME = "integrity_demo"


# ---------------------------------------------------------------- 小工具
@contextlib.contextmanager
def _quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


def _read_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_json(path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_expect_exit(fn) -> str:
    """跑 fn，返回 SystemExit 消息；没退出返回空串；其它异常返回 ``__EXC__`` 前缀。"""
    try:
        fn()
    except SystemExit as e:
        code = e.code
        return code if isinstance(code, str) else str(code or "")
    except Exception as e:                                    # noqa: BLE001 - 测试要显式暴露
        return f"__EXC__ {type(e).__name__}: {e}"
    return ""


# ---------------------------------------------------------------- 合成输入
def _synth_inputs(n: int = 450, seed: int = 11):
    idx = pd.bdate_range("2024-01-01", periods=n)
    rng = np.random.default_rng(seed)
    raw = pd.DataFrame({
        "integ_alpha": rng.normal(0.0, 1.0, n),
        "integ_beta": rng.normal(0.0, 1.0, n),
    }, index=idx)
    raw.index.name = "date"
    returns = rng.normal(0.0005, 0.01, n)
    bench = pd.Series(3000.0 * np.exp(np.cumsum(returns)), index=idx, name="hs300")
    specs = (
        RB.SeriesSpec(key="integ_alpha", name="合成A", group="测试", file="f", field="x"),
        RB.SeriesSpec(key="integ_beta", name="合成B", group="测试", file="f", field="y"),
    )
    return raw, bench, specs


def _synth_spec() -> X.ExperimentSpec:
    return X.ExperimentSpec(
        name=SPEC_NAME, as_of=AS_OF,
        hypotheses=(
            X.Hypothesis("integ_alpha", 1, 5, 100.0, kind="odds"),
            X.Hypothesis("integ_beta", -1, 10, 100.0, kind="odds"),
        ),
        benchmark="hs300", transform="pct_exp", n_boot=200, min_blocks=20,
        min_balance=0.01, alpha=0.05,
        preregistered_at="2025-12-01T00:00:00+08:00",
        author="w1-test", note="合成小面板；零网络、临时目录",
    )


@contextlib.contextmanager
def _patched_inputs(raw: pd.DataFrame, bench: pd.Series, specs):
    by_key = {s.key: s for s in specs}

    def _resolve(key):
        return by_key[key]

    def _load_series(spec, data_dir=None, as_of=None):
        out = raw[spec.key].copy()
        if as_of is not None:
            out = out.loc[out.index <= pd.Timestamp(as_of)]
        return out

    def _load_benchmark(name="hs300", data_dir=None, as_of=None):
        out = bench.copy()
        if as_of is not None:
            out = out.loc[out.index <= pd.Timestamp(as_of)]
        return out

    with mock.patch.object(PANEL, "resolve", _resolve), \
            mock.patch.object(PANEL, "load_series", _load_series), \
            mock.patch.object(UNI, "load_benchmark", _load_benchmark):
        yield


def _write_spec(path: Path, spec: X.ExperimentSpec) -> None:
    obj = {
        "name": spec.name, "as_of": spec.as_of, "benchmark": spec.benchmark,
        "transform": spec.transform, "n_boot": spec.n_boot,
        "min_blocks": spec.min_blocks, "min_balance": spec.min_balance,
        "alpha": spec.alpha, "preregistered_at": spec.preregistered_at,
        "author": spec.author, "note": spec.note,
        "hypotheses": [asdict(h) for h in spec.hypotheses],
    }
    _write_json(path, obj)


def _write_families(path: Path, members: list[str], fid: str = "integrity_family",
                    alpha: float = 0.05) -> None:
    _write_json(path, {"_schema": 1, "families": {
        fid: {"desc": "测试族", "members": list(members), "alpha": alpha}}})


def _patched_run(spec: X.ExperimentSpec, *, data_dir, snapshot_root,
                 registry_path=None, families_path=None, write=True,
                 exploratory=False, reason="", trial_log=False):
    """在合成输入上跑 runner（不读真实 data/）。"""
    raw, bench, specs = _synth_inputs()
    with _patched_inputs(raw, bench, specs):
        return RUN.run(spec, write=write, artifacts=False, trial_log=trial_log,
                       data_dir=data_dir, snapshot_root=snapshot_root,
                       registry_path=registry_path, families_path=families_path,
                       exploratory=exploratory, reason=reason)


# ---------------------------------------------------------------- 1 无锁拒绝
def _no_lock(s: Suite) -> None:
    s.section("1/12 无锁 + confirmatory → SystemExit（check 先于 Panel.load）")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        msg = _run_expect_exit(lambda: L.ensure_run_allowed(spec, registry_path=registry))
        s.check("无锁拒绝 confirmatory", bool(msg) and not msg.startswith("__EXC__"), msg)
        s.check("错误含 lock 与未锁定提示",
                "未锁定" in msg and "lock" in msg, msg)
        raw, bench, specs = _synth_inputs()
        with _patched_inputs(raw, bench, specs), \
                mock.patch.object(RUN.Panel, "load",
                                  side_effect=AssertionError("Panel.load 不应被调用")):
            msg2 = _run_expect_exit(lambda: RUN.run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("runner 在加载 panel 前拒绝", bool(msg2) and not msg2.startswith("__EXC__"),
                msg2)
        s.check("拒绝时不写 audit", not (data / "odds_audit.json").exists())
        s.check("拒绝时不建 registry", not registry.exists())


# ---------------------------------------------------------------- 2 exploratory
def _exploratory(s: Suite) -> None:
    s.section("2/12 无锁 + exploratory → 跑通，mode=exploratory，verified=0")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        families = tmp / "families.json"
        _write_families(families, [spec.name])
        with _quiet():
            payload, manifest, results = _patched_run(
                spec, data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families,
                exploratory=True, reason="敏感性检查", trial_log=True)
        audit_path = data / "odds_audit.json"
        s.check("exploratory 跑通并写 audit", audit_path.exists())
        audit = _read_json(audit_path)
        meta = audit.get("meta") or {}
        s.check("audit mode=exploratory", meta.get("mode") == "exploratory",
                str(meta.get("mode")))
        s.check("exploratory_reason 落盘", meta.get("exploratory_reason") == "敏感性检查",
                str(meta.get("exploratory_reason")))
        s.check("exploratory verified=0",
                meta.get("n_verified") == 0 and payload["meta"]["n_verified"] == 0,
                f'{meta.get("n_verified")}/{payload["meta"]["n_verified"]}')
        s.check("promotion_blocked_by 含 exploratory",
                "exploratory" in (meta.get("promotion_blocked_by") or []),
                str(meta.get("promotion_blocked_by")))
        s.check("exploratory 不写 registry", not registry.exists())
        s.check("manifest mode/family/snapshot 字段",
                manifest.mode == "exploratory" and manifest.family == "integrity_family"
                and len(manifest.snapshot_sha256) == 64,
                f"{manifest.mode}/{manifest.family}/{manifest.snapshot_sha256[:8]}")
        s.check("audit meta 有 snapshot",
                (meta.get("snapshot") or {}).get("sha256") == manifest.snapshot_sha256)
        log = _read_json(data / "trial_log.json")
        entry = log["entries"][-1]
        s.check("trial_log 记 mode/family/snapshot",
                entry.get("mode") == "exploratory"
                and entry.get("family") == "integrity_family"
                and len(entry.get("snapshot_sha256") or "") == 64,
                str({k: entry.get(k) for k in ("mode", "family")}))
        s.check("exploratory JSON 严格可序列化",
                bool(json.dumps(audit, ensure_ascii=False, allow_nan=False)))
        # exploratory 必须带 --reason；confirmatory 强制快照（W2）
        msg_reason = _run_expect_exit(lambda: _patched_run(
            spec, data_dir=data, snapshot_root=snap,
            registry_path=registry, families_path=families,
            exploratory=True, reason=""))
        s.check("--exploratory 缺 reason → SystemExit",
                bool(msg_reason) and "--reason" in msg_reason, msg_reason)
        registry2 = tmp / "registry2.json"
        L.lock(spec, registry_path=registry2)
        raw, bench, specs = _synth_inputs()
        with _patched_inputs(raw, bench, specs), \
                mock.patch.object(RUN.Panel, "load",
                                  side_effect=AssertionError("Panel.load 不应被调用")):
            msg_snap = _run_expect_exit(lambda: RUN.run(
                spec, write=True, artifacts=False, trial_log=False,
                no_snapshot=True, data_dir=data, snapshot_root=snap,
                registry_path=registry2))
        s.check("confirmatory + --no-snapshot → SystemExit",
                bool(msg_snap) and "快照" in msg_snap, msg_snap)


# ---------------------------------------------------------------- 3 锁定/确认
def _lock_confirm(s: Suite) -> None:
    s.section("3/12 锁定后同 hash → 通过；重复 lock 只确认不追加")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        registry = tmp / "registry.json"
        spec_path = tmp / "spec.json"
        _write_spec(spec_path, spec)
        with _quiet():
            rc = L.main(["--spec", str(spec_path), "--author", "tester",
                         "--registry", str(registry)])
        s.check("lock CLI exit 0", rc == 0, str(rc))
        entries = _read_json(registry)["entries"]
        s.check("追加 1 条锁", len(entries) == 1, str(len(entries)))
        s.check("条目字段齐全",
                {"name", "spec_sha1", "registered_at", "locked_at", "author",
                 "mode", "supersedes"} <= set(entries[0]))
        with _quiet():
            rc2 = L.main(["--spec", str(spec_path), "--author", "tester",
                          "--registry", str(registry)])
        s.check("同 hash 再 lock 为确认（exit 0）", rc2 == 0, str(rc2))
        s.check("确认不重复追加", len(_read_json(registry)["entries"]) == 1)
        decision = L.ensure_run_allowed(spec, registry_path=registry)
        s.check("ensure 返回 confirmatory", decision.mode == "confirmatory", decision.mode)
        s.check("registry_sha1 40 位", len(decision.registry_sha1) == 40
                and decision.registry_sha1.isalnum())
        s.check("preregistered_sha1 40 位", len(decision.preregistered_sha1()) == 40)
        s.check("lock 记录 preregistered_at",
                entries[0]["registered_at"] == spec.preregistered_at,
                entries[0]["registered_at"])


# ---------------------------------------------------------------- 4 改 spec
def _changed_spec(s: Suite) -> None:
    s.section("4/12 改 spec 后 confirmatory → 拒绝（含两个 hash）")
    spec = _synth_spec()
    changed = replace(spec, alpha=0.10)
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        L.lock(spec, registry_path=registry)
        msg = _run_expect_exit(lambda: L.ensure_run_allowed(
            changed, registry_path=registry))
        s.check("改 spec 拒绝", bool(msg) and not msg.startswith("__EXC__"), msg)
        s.check("错误含锁定 hash", spec.sha1()[:12] in msg, msg)
        s.check("错误含当前 hash", changed.sha1()[:12] in msg, msg)
        s.check("错误含 relock 与 exploratory 指引",
                "relock" in msg and "exploratory" in msg, msg)
        raw, bench, specs = _synth_inputs()
        with _patched_inputs(raw, bench, specs), \
                mock.patch.object(RUN.Panel, "load",
                                  side_effect=AssertionError("Panel.load 不应被调用")):
            msg2 = _run_expect_exit(lambda: RUN.run(
                changed, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("runner 同样拒绝", bool(msg2) and not msg2.startswith("__EXC__"), msg2)
        s.check("拒绝时不写 audit", not (data / "odds_audit.json").exists())


# ---------------------------------------------------------------- 5 relock
def _relock(s: Suite) -> None:
    s.section("5/12 --relock → 追加新条目，旧条目保留，supersedes 正确")
    spec = _synth_spec()
    v2 = replace(spec, alpha=0.10)
    v3 = replace(spec, alpha=0.20)
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        registry = tmp / "registry.json"
        L.lock(spec, registry_path=registry)
        try:
            L.relock(v2, reason="", registry_path=registry)
            missing_reason_ok = False
        except L.LockError:
            missing_reason_ok = True
        s.check("relock 缺 reason 拒绝", missing_reason_ok)
        entry = L.relock(v2, reason="修正 α 口径", registry_path=registry)
        entries = _read_json(registry)["entries"]
        s.check("relock 追加第 2 条", len(entries) == 2, str(len(entries)))
        s.check("旧条目保留（v1 仍在）", entries[0]["spec_sha1"] == spec.sha1())
        s.check("supersedes 指向上一条",
                entries[1]["supersedes"] == spec.sha1(), str(entries[1]["supersedes"]))
        s.check("reason 写进 note", "修正 α 口径" in entries[1]["note"], entries[1]["note"])
        s.check("新锁可 confirmatory",
                L.ensure_run_allowed(v2, registry_path=registry).mode == "confirmatory")
        changed_path = tmp / "spec_v3.json"
        _write_spec(changed_path, v3)
        with _quiet():
            rc = L.main(["--spec", str(changed_path), "--relock", "--reason",
                         "CLI relock", "--registry", str(registry)])
        entries = _read_json(registry)["entries"]
        s.check("relock CLI exit 0", rc == 0, str(rc))
        s.check("CLI relock 追加第 3 条", len(entries) == 3, str(len(entries)))
        s.check("CLI relock supersedes 正确",
                entries[2]["supersedes"] == v2.sha1(), str(entries[2]["supersedes"]))
        s.check("relock 后旧锁仍可追溯（条目 1 未变）",
                entries[0]["spec_sha1"] == spec.sha1()
                and entries[0]["locked_at"] <= entries[1]["locked_at"])
    # runner --relock --reason：先追加锁再跑（真正写 audit）
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        v2 = replace(spec, alpha=0.10)
        L.lock(spec, registry_path=registry)
        raw, bench, specs = _synth_inputs()
        with _patched_inputs(raw, bench, specs), _quiet():
            RUN.run(
                v2, write=True, artifacts=False, trial_log=False,
                relock=True, reason="runner relock 改 α",
                data_dir=data, snapshot_root=snap, registry_path=registry)
        entries = _read_json(registry)["entries"]
        s.check("runner --relock 追加锁", len(entries) == 2, str(len(entries)))
        s.check("runner --relock supersedes 旧锁",
                entries[1]["supersedes"] == spec.sha1(), str(entries[1]["supersedes"]))
        audit = _read_json(data / "odds_audit.json")
        s.check("runner --relock 跑通并写 audit",
                audit["meta"]["spec_sha1"] == v2.sha1()
                and audit["meta"]["mode"] == "confirmatory",
                str(audit["meta"]["spec_sha1"])[:12])


# ---------------------------------------------------------------- 6 预登记时间
def _prereg(s: Suite) -> None:
    s.section("6/12 preregistered_at 为空/晚于 locked_at → 拒绝")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        future = replace(spec, preregistered_at="2030-01-01T00:00:00+08:00")
        reg_future = tmp / "reg_future.json"
        L.lock(future, registry_path=reg_future)
        msg_future = _run_expect_exit(lambda: L.ensure_run_allowed(
            future, registry_path=reg_future))
        s.check("预登记晚于锁拒绝", bool(msg_future)
                and not msg_future.startswith("__EXC__"), msg_future)
        s.check("错误指出 preregistered_at", "preregistered_at" in msg_future, msg_future)
        s.check("错误给出 exploratory 出口", "exploratory" in msg_future, msg_future)
        empty = replace(spec, preregistered_at="")
        reg_empty = tmp / "reg_empty.json"
        L.lock(empty, registry_path=reg_empty)
        msg_empty = _run_expect_exit(lambda: L.ensure_run_allowed(
            empty, registry_path=reg_empty))
        s.check("预登记为空拒绝", bool(msg_empty)
                and not msg_empty.startswith("__EXC__"), msg_empty)
        s.check("空预登记提示写时间或 exploratory",
                "preregistered_at" in msg_empty and "exploratory" in msg_empty, msg_empty)


# ---------------------------------------------------------------- 7 迁移
def _migration(s: Suite) -> None:
    s.section("7/12 旧 audit 迁移 → registry 有 legacy 条目，audit 不变")
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data = tmp / "data"
        data.mkdir()
        registry = tmp / "registry.json"
        legacy_audit = {
            "schema_version": 1,
            "meta": {"experiment": "legacy_demo", "spec_sha1": "a" * 40,
                     "as_of": "2026-01-01",
                     "generated_at": "2026-01-01T00:00:00+08:00"},
            "results": [{"key": "x", "h": 20, "p": 0.02, "q": 0.02}],
        }
        audit_path = data / "demo_audit.json"
        _write_json(audit_path, legacy_audit)
        before = audit_path.read_text(encoding="utf-8")
        with _quiet():
            rc = L.main(["--import-audits", "--data-dir", str(data),
                         "--registry", str(registry), "--author", "migrator"])
        s.check("import-audits CLI exit 0", rc == 0, str(rc))
        entries = _read_json(registry)["entries"]
        s.check("导入 1 条 legacy 条目", len(entries) == 1, str(len(entries)))
        entry = entries[0]
        s.check("legacy 条目标记 mode/source",
                entry["mode"] == "legacy" and entry["source"] == "legacy",
                f'{entry["mode"]}/{entry["source"]}')
        s.check("legacy spec_sha1 来自 audit meta", entry["spec_sha1"] == "a" * 40)
        s.check("legacy locked_at 来自 audit generated_at",
                entry["locked_at"] == "2026-01-01T00:00:00+08:00",
                entry["locked_at"])
        s.check("迁移不改 audit 字节",
                _sha256(audit_path.read_text(encoding="utf-8")) == _sha256(before))
        with _quiet():
            rc2 = L.main(["--import-audits", "--data-dir", str(data),
                          "--registry", str(registry)])
        s.check("重复迁移幂等（不重复追加）",
                rc2 == 0 and len(_read_json(registry)["entries"]) == 1)
        s.check("legacy 条目不能授权 confirmatory",
                L.effective_lock("legacy_demo", registry_path=registry) is None)


# ---------------------------------------------------------------- 8 归档
def _archive(s: Suite) -> None:
    s.section("8/12 归档：第二次跑批前旧 audit → audits/，sha256 一致，索引只增")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        families = tmp / "families.json"
        _write_families(families, [spec.name])
        L.lock(spec, registry_path=registry)
        with _quiet():
            _p1, m1, _r1 = _patched_run(
                spec, data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
            first_text = (data / "odds_audit.json").read_text(encoding="utf-8")
            _p2, m2, _r2 = _patched_run(
                spec, data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
        arch_dir = data / "research" / "audits" / spec.name
        files = sorted(arch_dir.glob("*.json"))
        s.check("归档 1 份旧 audit", len(files) == 1, str([f.name for f in files]))
        s.check("归档内容 == 第一次 audit", files
                and files[0].read_text(encoding="utf-8") == first_text)
        index = _read_json(data / "research" / "audits" / "index.json")
        entry = index["entries"][0]
        s.check("索引 sha256 与归档一致",
                entry["sha256"] == _sha256(first_text), entry["sha256"][:12])
        s.check("索引字段齐全",
                {"experiment", "path", "written_at", "spec_sha1", "mode", "sha256"}
                <= set(entry), str(sorted(entry)))
        s.check("索引 experiment/spec_sha1 正确",
                entry["experiment"] == spec.name
                and entry["spec_sha1"] == spec.sha1())
        s.check("索引 append-only（两次跑后仍 1 条）", len(index["entries"]) == 1)
        audit = _read_json(data / "odds_audit.json")
        meta = audit.get("meta") or {}
        s.check("confirmatory audit 字段",
                meta.get("mode") == "confirmatory"
                and len(meta.get("spec_registry_sha1") or "") == 40
                and len(meta.get("preregistered_sha1") or "") == 40
                and meta.get("family") == "integrity_family"
                and "global_q_min" in meta,
                str({k: meta.get(k) for k in ("mode", "family")}))
        s.check("重复跑同输入 snapshot 去重",
                m1.snapshot_sha256 == m2.snapshot_sha256
                and len(list((snap).glob("*"))) == 1,
                str(len(list(snap.glob("*")))))
        chosen = FAM.latest_audit(spec.name, data_dir=data)
        s.check("latest_audit 优先顶层最新产物",
                chosen is not None and chosen[0].name == "odds_audit.json",
                str(chosen and chosen[0]))
        (data / "odds_audit.json").rename(data / "moved_away.json")
        fallback = FAM.latest_audit(spec.name, data_dir=data)
        s.check("顶层缺失时回退归档",
                fallback is not None
                and fallback[0].parent.resolve() == arch_dir.resolve(),
                str(fallback and fallback[0]))


# ---------------------------------------------------------------- 9 family
def _family(s: Suite) -> None:
    s.section("9/12 family 全局 BH known-answer + --check + --backfill")
    # known-answer 1：手算 BH q（n=4 全相等）
    scored = FAM.compute_global([{"id": f"t{i}", "p": p} for i, p in enumerate(
        [0.01, 0.02, 0.03, 0.04])])
    s.check("BH known-answer p=.01-.04 → q=.04",
            all(abs(t["q_global"] - 0.04) < 1e-9 for t in scored),
            str([t["q_global"] for t in scored]))
    # known-answer 2：n=3，q = [.03, .03, .04]（按输入顺序）
    scored2 = FAM.compute_global([{"id": "a", "p": 0.01}, {"id": "b", "p": 0.04},
                                  {"id": "c", "p": 0.02}])
    qmap = {t["id"]: t["q_global"] for t in scored2}
    s.check("BH known-answer n=3 手算 q",
            abs(qmap["a"] - 0.03) < 1e-9 and abs(qmap["c"] - 0.03) < 1e-9
            and abs(qmap["b"] - 0.04) < 1e-9, str(qmap))
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data = tmp / "data"
        data.mkdir()
        families = tmp / "families.json"
        _write_families(families, ["fam_a", "fam_b"], fid="test_fam")
        audit_a = {
            "schema_version": 1,
            "meta": {"experiment": "fam_a", "spec_sha1": "b" * 40,
                     "as_of": "2026-01-01", "generated_at": "2026-01-01T00:00:00+08:00",
                     "n_cells": 3, "n_tested": 2},
            "results": [{"key": "x", "h": 20, "p": 0.01, "q": 0.03, "status": "weak"},
                        {"key": "y", "h": 20, "p": 0.04, "q": 0.04, "status": "weak"},
                        {"key": "z", "h": 20, "p": None, "status": "insufficient"}],
        }
        audit_b = {
            "schema_version": 1,
            "meta": {"experiment": "fam_b", "spec_sha1": "c" * 40,
                     "as_of": "2026-01-01", "generated_at": "2026-01-01T00:00:00+08:00",
                     "kind": "ic", "n_cells": 2, "n_tested": 1},
            "results": [{"key": "x", "h": 20, "p": 0.02},
                        {"key": "y", "h": 60, "p": None}],
        }
        _write_json(data / "odds_audit.json", audit_a)
        _write_json(data / "ic_audit.json", audit_b)
        report = FAM.build("test_fam", data_dir=data, families_path=families)
        s.check("family n_tests = tested 格子数（3）", report["n_tests"] == 3,
                str(report["n_tests"]))
        s.check("family n_cells = 全部格子数（5）", report["n_cells"] == 5,
                str(report["n_cells"]))
        s.check("family q_min 手算 .03", report["q_min"] is not None
                and abs(report["q_min"] - 0.03) < 1e-9, str(report["q_min"]))
        s.check("family 报告落 data/research/family/",
                (data / "research" / "family" / "test_fam.json").exists())
        s.check("family 成员 2 个", len(report["members"]) == 2,
                str([m["name"] for m in report["members"]]))
        s.check("family tests 带 id/p/q_global",
                all({"id", "p", "q_global"} <= set(t) for t in report["tests"]))
        with _quiet():
            rc = FAM.main(["--family", "test_fam", "--check",
                           "--data-dir", str(data), "--families", str(families)])
        s.check("family --check exit 0", rc == 0, str(rc))
        # backfill：只追加 meta 字段、不改 results
        before_results = json.dumps(_read_json(data / "odds_audit.json")["results"],
                                    sort_keys=True)
        with _quiet():
            out = FAM.backfill("test_fam", data_dir=data, families_path=families)
        s.check("backfill 更新 2 个 audit", out["n_updated"] == 2, str(out["n_updated"]))
        meta_a = _read_json(data / "odds_audit.json")["meta"]
        s.check("backfill 补 mode=legacy", meta_a.get("mode") == "legacy",
                str(meta_a.get("mode")))
        s.check("backfill 补 global_q_min", meta_a.get("global_q_min") is not None
                and abs(meta_a["global_q_min"] - 0.03) < 1e-9,
                str(meta_a.get("global_q_min")))
        after_results = json.dumps(_read_json(data / "odds_audit.json")["results"],
                                   sort_keys=True)
        s.check("backfill 不改 results", before_results == after_results)
        # 篡改报告 → --check 失败
        report_path = data / "research" / "family" / "test_fam.json"
        tampered = _read_json(report_path)
        tampered["n_tests"] = 99
        _write_json(report_path, tampered)
        with _quiet():
            rc_bad = FAM.main(["--family", "test_fam", "--check",
                               "--data-dir", str(data), "--families", str(families)])
        s.check("篡改 n_tests → --check exit 2", rc_bad == 2, str(rc_bad))


# ---------------------------------------------------------------- 10 全局阻断
def _global_gate(s: Suite) -> None:
    s.section("10/12 全局 q 不过/缺失 → verified 被阻断 + promotion_blocked_by")
    spec = _synth_spec()
    power = PowerResult(n_eff=100.0, mde_ic=0.1, mde_group_pp=1.0,
                        passed=True, reason="")
    kw = dict(sign=1, effect_pp=10.0, q=0.01, ci_pp=(2.0, 18.0), power=power,
              price_controlled_pp=8.0, wf_pass=True, placebo_ok=True)
    ok = V.decide(global_q=0.01, **kw)
    s.check("全条件（含全局 q）→ verified", ok.status == "verified", ok.reason)
    bad = V.decide(global_q=0.5, **kw)
    s.check("全局 q=.5 → 非 verified", bad.status != "verified", bad.status)
    s.check("reason 指出全局 FDR", "全局 FDR" in bad.reason, bad.reason)
    missing = V.decide(global_q=None, **kw)
    s.check("全局 q 缺失 → 非 verified", missing.status != "verified", missing.status)
    exp = V.decide(global_q=0.01, mode="exploratory", **kw)
    s.check("exploratory 永不 verified", exp.status != "verified"
            and "confirmatory" in exp.reason, exp.reason)
    legacy = V.decide(global_q=0.01, mode="legacy", **kw)
    s.check("legacy 永不 verified", legacy.status != "verified", legacy.status)
    nosnap = V.decide(global_q=0.01, snapshot_ok=False, **kw)
    s.check("无快照永不 verified", nosnap.status != "verified"
            and "快照" in nosnap.reason, nosnap.reason)
    manifest = X.Manifest(
        experiment=spec.name, spec_sha1=spec.sha1(), data_sha1="d" * 40,
        as_of=AS_OF, git_sha="", python="3.12", n_series=2, n_cells=2,
        n_tested=2, n_gated=0, n_verified=0, family_q_min=0.9,
        seed_policy="per-test", preregistered=True, started_at=X.utc_now(),
        mode="confirmatory")
    payload = R.build_payload(spec, manifest, [], {"family_q_min": 0.9},
                              mode="confirmatory", global_q_min=0.5,
                              family="integrity_family")
    meta = payload["meta"]
    s.check("payload promotion_blocked_by 含 global_fdr",
            "global_fdr" in (meta.get("promotion_blocked_by") or []),
            str(meta.get("promotion_blocked_by")))
    s.check("payload 记录 global_q_min/mode/family",
            meta.get("global_q_min") == 0.5 and meta.get("mode") == "confirmatory"
            and meta.get("family") == "integrity_family")
    payload_exp = R.build_payload(spec, manifest, [], {},
                                  mode="exploratory", global_q_min=0.5)
    blocked = payload_exp["meta"].get("promotion_blocked_by") or []
    s.check("exploratory payload 阻断含 exploratory/no_snapshot",
            "exploratory" in blocked and "no_snapshot" in blocked, str(blocked))


# ---------------------------------------------------------------- 11 registry 损坏
def _corrupt_registry(s: Suite) -> None:
    s.section("11/12 registry 损坏 → 拒绝且不写 audit")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        for name, text, needle in (
                ("bad_json.json", "{not-json", "损坏"),
                ("bad_schema.json", json.dumps({"_schema": 9, "entries": []}),
                 "schema")):
            registry = tmp / name
            registry.write_text(text, encoding="utf-8")
            msg = _run_expect_exit(lambda: L.ensure_run_allowed(
                spec, registry_path=registry))
            s.check(f"{name} 拒绝 confirmatory", bool(msg)
                    and not msg.startswith("__EXC__"), msg)
            s.check(f"{name} 错误含 git checkout/损坏提示",
                    ("git checkout" in msg or needle in msg), msg)
            raw, bench, specs = _synth_inputs()
            with _patched_inputs(raw, bench, specs), \
                    mock.patch.object(RUN.Panel, "load",
                                      side_effect=AssertionError("Panel.load 不应被调用")):
                msg2 = _run_expect_exit(lambda: RUN.run(
                    spec, write=True, artifacts=False, trial_log=False,
                    data_dir=data, snapshot_root=snap, registry_path=registry))
            s.check(f"{name} runner 拒绝", bool(msg2)
                    and not msg2.startswith("__EXC__"), msg2)
            s.check(f"{name} 不写 audit", not (data / "odds_audit.json").exists())


# ---------------------------------------------------------------- 12 归档失败
def _archive_failure(s: Suite) -> None:
    s.section("12/12 归档失败（audits 路径被占用）→ 不覆盖旧 audit")
    spec = _synth_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        (data / "research").mkdir()
        blocker = data / "research" / "audits"
        blocker.write_text("occupied", encoding="utf-8")
        sentinel = json.dumps({"meta": {"experiment": spec.name,
                                        "spec_sha1": spec.sha1()},
                               "results": []}, ensure_ascii=False)
        audit_path = data / "odds_audit.json"
        audit_path.write_text(sentinel, encoding="utf-8")
        registry = tmp / "registry.json"
        families = tmp / "families.json"
        _write_families(families, [spec.name])
        L.lock(spec, registry_path=registry)
        raw, bench, specs = _synth_inputs()
        with _patched_inputs(raw, bench, specs), _quiet():
            msg = _run_expect_exit(lambda: RUN.run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families))
        s.check("归档失败 → SystemExit", bool(msg)
                and not msg.startswith("__EXC__"), msg)
        s.check("错误指出归档失败", "归档失败" in msg, msg)
        s.check("旧 audit 未被覆盖",
                audit_path.read_text(encoding="utf-8") == sentinel)
        s.check("没有写出半份新 audit",
                not (data / "odds_audit.json.tmp").exists())


# ---------------------------------------------------------------- 13 directional_v1 (D5)
def _directional_v1(s: Suite) -> None:
    s.section("13/13 directional_v1 预登记（D5）：未锁拒绝 / exploratory 不 verified / global_q 存在")
    # 结构：directional_v1 family 已登记（独立于 efficacy_v1，W8b）+ spec 可加载。
    families = FAM.load_families()
    s.check("directional_v1 family 已登记",
            "directional_v1" in families["families"],
            str(list(families["families"])))
    s.check("directional_v1 不并入 efficacy_v1（W8b）",
            "directional_v1" not in families["families"]["efficacy_v1"]["members"])
    spec = X.ExperimentSpec.from_json(ROOT / "specs" / "directional_v1.json")
    s.check("directional_v1 spec 可加载", spec.name == "directional_v1", spec.name)
    s.check("spec 含 4 个稳健假设（rp/erp_attrib/dgz/margin_participation）",
            {h.key for h in spec.hypotheses} == {"rp", "erp_attrib", "dgz",
                                                 "margin_participation"},
            str([h.key for h in spec.hypotheses]))
    # 未锁拒绝：临时空 registry + 真实 directional_v1 spec → confirmatory 被拒。
    with temp_dir() as raw_tmp:
        registry = Path(raw_tmp) / "reg.json"
        msg = _run_expect_exit(lambda: L.ensure_run_allowed(
            spec, registry_path=registry))
        s.check("未锁 directional_v1 拒绝 confirmatory",
                bool(msg) and not msg.startswith("__EXC__"), msg)
        s.check("拒绝含 lock/未锁定提示",
                ("lock" in msg or "未锁定" in msg), msg)
        # 临时锁定后 → confirmatory 放行。
        with contextlib.redirect_stdout(io.StringIO()):
            L.lock(spec, registry_path=registry)
        decision = L.ensure_run_allowed(spec, registry_path=registry)
        s.check("锁定后 directional_v1 → confirmatory",
                decision.mode == "confirmatory", decision.mode)
    # exploratory 永不 verified（promotion 门槛不放宽）。
    power = PowerResult(n_eff=100.0, mde_ic=0.1, mde_group_pp=1.0,
                        passed=True, reason="")
    kw = dict(sign=1, effect_pp=10.0, q=0.01, ci_pp=(2.0, 18.0), power=power,
              price_controlled_pp=8.0, wf_pass=True, placebo_ok=True)
    exp = V.decide(global_q=0.01, mode="exploratory", **kw)
    s.check("exploratory 永不 verified", exp.status != "verified"
            and "confirmatory" in exp.reason, exp.reason)
    # global_q 存在：directional_v1 检验格子的族全局 BH 可计算。
    tests = [{"id": f"directional_v1:{k}:odds:60", "p": p}
             for k, p in (("rp", 0.001), ("erp_attrib", 0.002), ("dgz", 0.01),
                          ("margin_participation", 0.05))]
    scored = FAM.compute_global(tests, 0.05)
    s.check("global_q 全部计算", all(t.get("q_global") is not None for t in scored),
            str([t.get("q_global") for t in scored]))
    s.check("global_q_min 存在且手算正确（min p=.001 → q=.004）",
            scored and abs(scored[0]["q_global"] - 0.004) < 1e-9,
            str(scored[0]["q_global"] if scored else None))


# ---------------------------------------------------------------- 14 directional_promote 恒等契约
def _directional_promote_identity(s: Suite) -> None:
    """2026-12-18 agent-5 P2：audit↔conditional.json 恒等契约（原 §13 只验 family 登记）。

    directional_promote.build_audit 是 conditional.json rows 的纯投影；本检查锁定
    投影不漂移：meta 计数/as_of/mode 与逐格字段恒等。无产物时 SKIP（CI 无数据）。
    """
    s.section("14/14 directional_promote audit↔conditional.json 恒等契约")
    cond_p = ROOT / "data" / "research" / "directional" / "conditional.json"
    audit_p = ROOT / "data" / "directional_v1_audit.json"
    if not (cond_p.exists() and audit_p.exists()):
        print("  SKIP  无 conditional.json 或 directional_v1_audit.json（CI 正常）")
        return
    cond = json.loads(cond_p.read_text(encoding="utf-8"))
    audit = json.loads(audit_p.read_text(encoding="utf-8"))
    rows, results = cond.get("rows", []), audit.get("results", [])
    meta = audit.get("meta", {})
    s.check("meta.n_cells == len(rows)", meta.get("n_cells") == len(rows),
            f"{meta.get('n_cells')} vs {len(rows)}")
    n_tested = sum(1 for r in rows if r.get("p_shift") is not None)
    s.check("meta.n_tested == p_shift 非空计数", meta.get("n_tested") == n_tested,
            f"{meta.get('n_tested')} vs {n_tested}")
    s.check("meta.as_of 与 conditional 一致", meta.get("as_of") == cond.get("as_of"),
            f"{meta.get('as_of')} vs {cond.get('as_of')}")
    s.check("meta.experiment/mode 锁定", meta.get("experiment") == "directional_v1"
            and meta.get("mode") == "exploratory", str(meta.get("experiment")))
    s.check("results 与 rows 等长", len(results) == len(rows),
            f"{len(results)} vs {len(rows)}")
    mismatch = []
    for i, (r, res) in enumerate(zip(rows, results)):
        for ak, ck in (("key", "key"), ("h", "horizon"), ("state", "state"),
                        ("p", "p_shift"), ("q", "q_cond"), ("status", "verdict"),
                        ("edge_pp", "edge_pp"), ("p_up", "p_up"),
                        ("n_signal", "n_signal")):
            if res.get(ak) != r.get(ck):
                mismatch.append((i, ak, res.get(ak), r.get(ck)))
    s.check("逐格字段恒等（key/h/state/p/q/status/edge/pp_up/n_signal）",
            not mismatch, str(mismatch[:5]))


# ---------------------------------------------------------------- main
def main() -> int:
    s = Suite("research integrity (W1)")
    _no_lock(s)
    _exploratory(s)
    _lock_confirm(s)
    _changed_spec(s)
    _relock(s)
    _prereg(s)
    _migration(s)
    _archive(s)
    _family(s)
    _global_gate(s)
    _corrupt_registry(s)
    _archive_failure(s)
    _directional_v1(s)
    _directional_promote_identity(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
