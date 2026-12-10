# -*- coding: utf-8 -*-
"""R10 + W1b：IC / 事件 runner（runner_alt）跑批契约 + 诚信/快照/归档/全局 FDR。

始终跑，全临时目录 + 合成小 spec（不读仓库 data/、不跑真实 71 序列）：
1. spec 契约（只读 specs/）：IC 20 格全是 ic；event 6 格全是 event 且 tail 合法；
   IC/event 已 confirmatory 预登记；runner_alt 拒绝 odds spec；
2. 无锁 + confirmatory → SystemExit（检查先于 Panel.load），不写 audit/registry/快照；
3. 无锁 + --exploratory --reason → 跑通，audit mode=exploratory、n_verified=0、
   promotion_blocked_by 含 exploratory，不写 registry；缺 reason 拒绝；
   confirmatory + --no-snapshot 拒绝；exploratory + --no-snapshot 可跑（snapshot=null）；
4. 改 spec 后 confirmatory → 拒绝（错误含两个 hash 与 relock/exploratory 指引）；
5. --relock --reason → registry 追加新条目（supersedes 旧），audit confirmatory；
6. 写 audit 前旧 audit 归档到 data/research/audits/，内容 sha256 一致、索引只增；
   audit meta 带 mode/spec_registry_sha1/preregistered_sha1/family/global_q_min/snapshot；
   归档失败 → 中止且不覆盖旧 audit；
7. 默认 capture 快照：manifest/payload meta.snapshot 一致、同输入去重；
   --no-snapshot → snapshot=null + promotion_blocked_by 含 no_snapshot；
   --snapshot <sha256> 可脱离 data/ 从快照跑；快照 as_of 不符/互斥参数拒绝；
8. 全局 FDR：IC/event 的 tested 格子参与族内全局 BH（global_q_min 手算一致）；
   缺全局 q（缺成员 audit / 无 families）→ global_q_min=null 且 blocked 含 global_fdr；
   IC 落盘格子作为 event 的族内 peer 一起进全局 BH；0 verified 不因 global q 变 verified；
9. 旧 audit（无 W1 字段）兼容：可被归档，新 audit 带全 W1 字段；
10. CLI 参数：--no-snapshot/--snapshot-root/--registry/--families/--data-dir 可用，
    互斥参数报错，confirmatory 写 audit；
11. 生产 data/ 只读冒烟（CI 无 data 时 SKIP）。

运行：python -m tests.research_runner_alt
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
from workbench.research import runner_alt as RA

ROOT = Path(__file__).resolve().parents[1]
AS_OF = "2025-12-31"
FAMILY = "alt_family"


# ---------------------------------------------------------------- 小工具
@contextlib.contextmanager
def _quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


@contextlib.contextmanager
def _quiet_err():
    with contextlib.redirect_stderr(io.StringIO()):
        yield


def _read_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_json(path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _run_expect_exit(fn) -> str:
    """跑 fn，返回 SystemExit 消息/退出码；其它异常返回 ``__EXC__`` 前缀。"""
    try:
        fn()
    except SystemExit as e:
        code = e.code
        return code if isinstance(code, str) else str(code or "")
    except Exception as e:                                    # noqa: BLE001 - 测试要显式暴露
        return f"__EXC__ {type(e).__name__}: {e}"
    return ""


def _snap_dirs(root) -> list[Path]:
    base = Path(root)
    if not base.is_dir():
        return []
    return [p for p in base.iterdir()
            if p.is_dir() and not p.name.startswith(".tmp-")]


# ---------------------------------------------------------------- 合成输入 / spec
def _synth_inputs(n: int = 450, seed: int = 11):
    """两条 iid 序列 + 一条只有 25 个观测的短序列（事件 gated 用）。"""
    idx = pd.bdate_range("2024-01-01", periods=n)
    rng = np.random.default_rng(seed)
    raw = pd.DataFrame({
        "alt_alpha": rng.normal(0.0, 1.0, n),
        "alt_beta": rng.normal(0.0, 1.0, n),
    }, index=idx)
    raw["alt_tiny"] = np.nan
    raw.iloc[:25, raw.columns.get_loc("alt_tiny")] = rng.normal(0.0, 1.0, 25)
    raw.index.name = "date"
    returns = rng.normal(0.0005, 0.01, n)
    bench = pd.Series(3000.0 * np.exp(np.cumsum(returns)), index=idx, name="hs300")
    specs = (
        RB.SeriesSpec(key="alt_alpha", name="合成A", group="测试", file="f", field="x"),
        RB.SeriesSpec(key="alt_beta", name="合成B", group="测试", file="f", field="y"),
        RB.SeriesSpec(key="alt_tiny", name="合成短序列", group="测试", file="f", field="z"),
    )
    return raw, bench, specs


def _ic_spec(name: str = "alt_ic_demo") -> X.ExperimentSpec:
    return X.ExperimentSpec(
        name=name, as_of=AS_OF,
        hypotheses=(
            X.Hypothesis("alt_alpha", 1, 5, 0.0, kind="ic"),
            X.Hypothesis("alt_beta", 1, 10, 0.0, kind="ic"),
        ),
        benchmark="hs300", transform="pct_exp", n_boot=200, min_blocks=20,
        min_balance=0.01, alpha=0.05,
        preregistered_at="2025-12-01T00:00:00+08:00",
        author="w1b-test", note="合成小面板；零网络、临时目录",
    )


def _event_spec(name: str = "alt_event_demo") -> X.ExperimentSpec:
    return X.ExperimentSpec(
        name=name, as_of=AS_OF,
        hypotheses=(
            X.Hypothesis("alt_alpha", 1, 5, 0.0, kind="event", tail="high"),
            X.Hypothesis("alt_beta", 1, 10, 0.0, kind="event", tail="low"),
            X.Hypothesis("alt_tiny", 1, 5, 0.0, kind="event", tail="high"),
        ),
        benchmark="hs300", transform="pct_exp", n_boot=200, min_blocks=20,
        min_balance=0.01, alpha=0.05,
        preregistered_at="2025-12-01T00:00:00+08:00",
        author="w1b-test", note="合成小面板；事件 gated 覆盖",
    )


@contextlib.contextmanager
def _patched_inputs(raw: pd.DataFrame, bench: pd.Series, specs):
    """把 Panel.load / universe.load_benchmark 换成合成数据（不读真实 data/）。"""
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


def _run(spec: X.ExperimentSpec, **kwargs):
    """在合成输入上跑 runner_alt（不读真实 data/）。"""
    raw, bench, specs = _synth_inputs()
    with _patched_inputs(raw, bench, specs):
        return RA.run(spec, **kwargs)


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


def _write_families(path: Path, members: list[str]) -> None:
    _write_json(path, {"_schema": 1, "families": {
        FAMILY: {"desc": "测试族", "members": list(members), "alpha": 0.05}}})


# ---------------------------------------------------------------- 1 spec 契约
def _spec_contract(s: Suite) -> None:
    s.section("1/11 spec 契约（只读 specs/，零网络）")
    ic = X.ExperimentSpec.from_json(ROOT / "specs" / "ic_2026Q4.json")
    ev = X.ExperimentSpec.from_json(ROOT / "specs" / "event_2026Q4.json")
    s.check("IC 20 格", len(ic.hypotheses) == 20, str(len(ic.hypotheses)))
    s.check("event 6 格", len(ev.hypotheses) == 6, str(len(ev.hypotheses)))
    s.check("IC 全是 ic", all(h.kind == "ic" for h in ic.hypotheses))
    s.check("event 全是 event", all(h.kind == "event" for h in ev.hypotheses))
    s.check("event tail 合法", all(h.tail in ("high", "low") for h in ev.hypotheses))
    for spec in (ic, ev):
        try:
            entry = L.effective_lock(spec.name)
        except L.RegistryError:
            entry = None
        s.check(f"{spec.name} 已 confirmatory 预登记（registry hash 一致）",
                entry is not None and entry["spec_sha1"] == spec.sha1(),
                str(entry and entry["spec_sha1"][:12]))
    odds = X.ExperimentSpec(
        name="odds", as_of=AS_OF,
        hypotheses=(X.Hypothesis("hs300", 1, 20, 1.0, kind="odds"),))
    odds_msg = _run_expect_exit(lambda: RA.run(
        odds, write=False, artifacts=False, trial_log=False))
    s.check("runner_alt 拒绝 odds spec",
            bool(odds_msg) and not odds_msg.startswith("__EXC__"), odds_msg)


# ---------------------------------------------------------------- 2 无锁拒绝
def _no_lock(s: Suite) -> None:
    s.section("2/11 无锁 + confirmatory → SystemExit（check 先于 Panel.load）")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        with mock.patch.object(RA.Panel, "load",
                               side_effect=AssertionError("Panel.load 不应被调用")):
            msg = _run_expect_exit(lambda: _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("无锁拒绝 confirmatory", bool(msg) and not msg.startswith("__EXC__"), msg)
        s.check("错误含未锁定与 lock 提示", "未锁定" in msg and "lock" in msg, msg)
        s.check("拒绝时不写 audit", not (data / "ic_audit.json").exists())
        s.check("拒绝时不建 registry", not registry.exists())
        s.check("拒绝时不建快照", not _snap_dirs(snap))


# ---------------------------------------------------------------- 3 exploratory
def _exploratory(s: Suite) -> None:
    s.section("3/11 无锁 + --exploratory --reason → 跑通、永不 verified、不写 registry")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry, families = tmp / "registry.json", tmp / "families.json"
        _write_families(families, [spec.name])
        with _quiet():
            payload, manifest, results = _run(
                spec, write=True, exploratory=True, reason="敏感性检查",
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
        audit_path = data / "ic_audit.json"
        s.check("exploratory 跑通并写 audit", audit_path.exists())
        audit = _read_json(audit_path)
        meta = audit.get("meta") or {}
        s.check("audit mode=exploratory", meta.get("mode") == "exploratory",
                str(meta.get("mode")))
        s.check("exploratory_reason 落盘",
                meta.get("exploratory_reason") == "敏感性检查",
                str(meta.get("exploratory_reason")))
        s.check("exploratory verified=0",
                meta.get("n_verified") == 0 and payload["meta"]["n_verified"] == 0
                and manifest.n_verified == 0,
                f'{meta.get("n_verified")}/{payload["meta"]["n_verified"]}')
        s.check("promotion_blocked_by 含 exploratory",
                "exploratory" in (meta.get("promotion_blocked_by") or []),
                str(meta.get("promotion_blocked_by")))
        s.check("exploratory 不写 registry", not registry.exists())
        s.check("manifest mode/family/snapshot 字段",
                manifest.mode == "exploratory" and manifest.family == FAMILY
                and len(manifest.snapshot_sha256) == 64,
                f"{manifest.mode}/{manifest.family}/{manifest.snapshot_sha256[:8]}")
        s.check("audit meta 有 snapshot",
                (meta.get("snapshot") or {}).get("sha256") == manifest.snapshot_sha256,
                str(meta.get("snapshot")))
        run_manifests = sorted(
            (data / "research" / "runs").glob("*/manifest.json"))
        s.check("run artifacts 的 manifest 含 snapshot（data_dir 生效）",
                bool(run_manifests)
                and _read_json(run_manifests[-1]).get("snapshot_sha256")
                == manifest.snapshot_sha256,
                str(run_manifests[-1] if run_manifests else None))
        entry = _read_json(data / "trial_log.json")["entries"][-1]
        s.check("trial_log 记 mode/family/snapshot",
                entry.get("mode") == "exploratory"
                and entry.get("family") == FAMILY
                and len(entry.get("snapshot_sha256") or "") == 64,
                str({k: entry.get(k) for k in ("mode", "family")}))
        s.check("exploratory JSON 严格可序列化",
                bool(json.dumps(audit, ensure_ascii=False, allow_nan=False)))
        msg_reason = _run_expect_exit(lambda: _run(
            spec, write=True, exploratory=True, reason="",
            data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("--exploratory 缺 reason → SystemExit",
                bool(msg_reason) and "--reason" in msg_reason, msg_reason)
        msg_snap = _run_expect_exit(lambda: _run(
            spec, write=True, no_snapshot=True,
            data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("confirmatory + --no-snapshot → SystemExit",
                bool(msg_snap) and "快照" in msg_snap, msg_snap)
        # exploratory 允许 --no-snapshot：audit snapshot=null，blocked 含两个原因
        data_ns, snap_ns = tmp / "data_ns", tmp / "snap_ns"
        with _quiet():
            _p4, m4, _r4 = _run(
                spec, write=True, exploratory=True, reason="无快照敏感性",
                no_snapshot=True, data_dir=data_ns, snapshot_root=snap_ns,
                registry_path=registry)
        audit_ns = _read_json(data_ns / "ic_audit.json")
        blocked_ns = audit_ns["meta"].get("promotion_blocked_by") or []
        s.check("exploratory + --no-snapshot 可跑（snapshot=null / blocked 两原因）",
                audit_ns["meta"].get("snapshot") is None
                and m4.snapshot_sha256 == ""
                and "no_snapshot" in blocked_ns and "exploratory" in blocked_ns,
                str(blocked_ns))


# ---------------------------------------------------------------- 4 改 spec
def _changed_spec(s: Suite) -> None:
    s.section("4/11 改 spec 后 confirmatory → 拒绝（含两个 hash 与出口指引）")
    spec = _ic_spec()
    changed = replace(spec, alpha=0.10)
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        L.lock(spec, registry_path=registry)
        with mock.patch.object(RA.Panel, "load",
                               side_effect=AssertionError("Panel.load 不应被调用")):
            msg = _run_expect_exit(lambda: _run(
                changed, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("改 spec 拒绝", bool(msg) and not msg.startswith("__EXC__"), msg)
        s.check("错误含锁定 hash", spec.sha1()[:12] in msg, msg)
        s.check("错误含当前 hash", changed.sha1()[:12] in msg, msg)
        s.check("错误含 relock/exploratory 指引",
                "relock" in msg and "exploratory" in msg, msg)
        s.check("拒绝时不写 audit", not (data / "ic_audit.json").exists())


# ---------------------------------------------------------------- 5 relock
def _relock(s: Suite) -> None:
    s.section("5/11 --relock --reason → 追加新锁，audit confirmatory")
    spec = _ic_spec()
    v2 = replace(spec, alpha=0.10)
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry = tmp / "registry.json"
        L.lock(spec, registry_path=registry)
        with _quiet():
            payload, manifest, _results = _run(
                v2, write=True, artifacts=False, trial_log=False,
                relock=True, reason="修正 α 口径",
                data_dir=data, snapshot_root=snap, registry_path=registry)
        entries = _read_json(registry)["entries"]
        s.check("relock 追加第 2 条", len(entries) == 2, str(len(entries)))
        s.check("旧条目保留", entries[0]["spec_sha1"] == spec.sha1())
        s.check("supersedes 指向旧锁",
                entries[1]["supersedes"] == spec.sha1(), str(entries[1]["supersedes"]))
        s.check("reason 写进 note", "修正 α 口径" in entries[1]["note"], entries[1]["note"])
        audit = _read_json(data / "ic_audit.json")
        meta = audit["meta"]
        s.check("relock audit 为 confirmatory 且 spec_sha1=v2",
                meta.get("mode") == "confirmatory"
                and meta.get("spec_sha1") == v2.sha1(),
                f'{meta.get("mode")}/{str(meta.get("spec_sha1"))[:12]}')
        s.check("audit registry/preregistered sha1 40 位",
                len(meta.get("spec_registry_sha1") or "") == 40
                and len(meta.get("preregistered_sha1") or "") == 40,
                str({k: len(meta.get(k) or "") for k in
                     ("spec_registry_sha1", "preregistered_sha1")}))
        s.check("manifest mode=confirmatory/registry sha1 40",
                manifest.mode == "confirmatory"
                and len(manifest.spec_registry_sha1) == 40
                and len(manifest.preregistered_sha1) == 40)
        msg = _run_expect_exit(lambda: _run(
            v2, write=True, relock=True, reason="",
            data_dir=data, snapshot_root=snap, registry_path=registry))
        s.check("--relock 缺 reason → SystemExit",
                bool(msg) and "--reason" in msg, msg)


# ---------------------------------------------------------------- 6 归档
def _archive(s: Suite) -> None:
    s.section("6/11 归档：第二次跑批前旧 audit → audits/，sha256 一致，索引只增")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry, families = tmp / "registry.json", tmp / "families.json"
        _write_families(families, [spec.name])
        L.lock(spec, registry_path=registry)
        with _quiet():
            _p1, m1, _r1 = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
            first_text = (data / "ic_audit.json").read_text(encoding="utf-8")
            _p2, m2, _r2 = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
        arch_dir = data / "research" / "audits" / spec.name
        files = sorted(arch_dir.glob("*.json"))
        s.check("归档 1 份旧 audit", len(files) == 1, str([f.name for f in files]))
        s.check("归档内容 == 第一次 audit",
                bool(files) and files[0].read_text(encoding="utf-8") == first_text)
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
        audit = _read_json(data / "ic_audit.json")
        meta = audit.get("meta") or {}
        s.check("confirmatory audit 字段齐全",
                meta.get("mode") == "confirmatory"
                and len(meta.get("spec_registry_sha1") or "") == 40
                and len(meta.get("preregistered_sha1") or "") == 40
                and meta.get("family") == FAMILY
                and "global_q_min" in meta
                and (meta.get("snapshot") or {}).get("sha256") == m2.snapshot_sha256,
                str({k: meta.get(k) for k in ("mode", "family")}))
        s.check("confirmatory audit verified=0",
                meta.get("n_verified") == 0
                and all(r.get("status") != "verified" for r in audit["results"]))
        s.check("重复跑同输入 snapshot 去重",
                m1.snapshot_sha256 == m2.snapshot_sha256
                and len(_snap_dirs(snap)) == 1,
                str(len(_snap_dirs(snap))))

    # 归档失败（audits 路径被占用）→ 中止，不覆盖旧 audit
    with temp_dir() as raw_tmp2:
        tmp2 = Path(raw_tmp2)
        data2 = tmp2 / "data"
        data2.mkdir()
        (data2 / "research").mkdir()
        (data2 / "research" / "audits").write_text("occupied", encoding="utf-8")
        registry2 = tmp2 / "registry.json"
        L.lock(spec, registry_path=registry2)
        sentinel = json.dumps({"meta": {"experiment": spec.name,
                                        "spec_sha1": spec.sha1()},
                               "results": []}, ensure_ascii=False)
        stale = data2 / "ic_audit.json"
        stale.write_text(sentinel, encoding="utf-8")
        msg = _run_expect_exit(lambda: _run(
            spec, write=True, artifacts=False, trial_log=False,
            data_dir=data2, snapshot_root=tmp2 / "snapshots",
            registry_path=registry2))
        s.check("归档失败 → SystemExit 且不覆盖旧 audit",
                bool(msg) and "归档失败" in msg
                and stale.read_text(encoding="utf-8") == sentinel, msg)


# ---------------------------------------------------------------- 7 快照
def _snapshot(s: Suite) -> None:
    s.section("7/11 默认 capture 快照 / --no-snapshot / --snapshot 复现")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        with _quiet():
            p1, m1, r1 = _run(spec, write=False, artifacts=False, trial_log=False,
                              data_dir=data, snapshot_root=snap)
        sha = m1.snapshot_sha256
        s.check("默认 capture 得到 64 位 sha", len(sha) == 64, sha)
        s.check("read-only 不写 audit", not (data / "ic_audit.json").exists())
        s.check("payload meta.snapshot 与 manifest 一致",
                p1["meta"]["snapshot"] == {"sha256": sha, "as_of": AS_OF},
                str(p1["meta"].get("snapshot")))
        s.check("同输入只写一个快照目录", len(_snap_dirs(snap)) == 1,
                str(len(_snap_dirs(snap))))
        with _quiet():
            p2, m2, _r2 = _run(spec, write=False, artifacts=False, trial_log=False,
                               data_dir=data, snapshot_root=snap)
        s.check("重复跑快照去重（同 sha）",
                m2.snapshot_sha256 == sha and len(_snap_dirs(snap)) == 1)

        snap2 = tmp / "snapshots2"
        with _quiet():
            p3, m3, _r3 = _run(spec, write=False, artifacts=False, trial_log=False,
                               no_snapshot=True, data_dir=data,
                               snapshot_root=snap2)
        s.check("--no-snapshot 不写 ref", m3.snapshot_sha256 == "",
                m3.snapshot_sha256)
        s.check("--no-snapshot meta.snapshot=null", p3["meta"]["snapshot"] is None,
                str(p3["meta"].get("snapshot")))
        s.check("--no-snapshot 不写快照目录", not _snap_dirs(snap2))
        s.check("--no-snapshot promotion_blocked_by 含 no_snapshot",
                "no_snapshot" in (p3["meta"].get("promotion_blocked_by") or []),
                str(p3["meta"].get("promotion_blocked_by")))

        with mock.patch.object(RA.Panel, "load",
                               side_effect=AssertionError("从快照跑不应读 data/")):
            p4, m4, r4 = RA.run(
                spec, write=False, artifacts=False, trial_log=False,
                snapshot=sha, snapshot_root=snap, data_dir=data)
        s.check("--snapshot 从快照加载（不读 data/）", len(r4) == len(r1)
                and len(r1) == 2, str(len(r4)))
        s.check("快照加载 payload/manifest sha 一致",
                p4["meta"]["snapshot"] == {"sha256": sha, "as_of": AS_OF}
                and m4.snapshot_sha256 == sha)

        bad = replace(spec, as_of="2025-12-30")
        msg = _run_expect_exit(lambda: RA.run(
            bad, write=False, artifacts=False, trial_log=False,
            snapshot=sha, snapshot_root=snap, data_dir=data))
        s.check("快照 as_of 与 spec 不符 → 拒绝",
                bool(msg) and "as_of" in msg, msg)
        msg_both = _run_expect_exit(lambda: RA.run(
            spec, write=False, artifacts=False, trial_log=False,
            snapshot=sha, no_snapshot=True, snapshot_root=snap, data_dir=data))
        s.check("snapshot 与 no_snapshot 互斥 → 拒绝",
                bool(msg_both) and "不能同时使用" in msg_both, msg_both)


# ---------------------------------------------------------------- 8 全局 FDR
def _global_fdr(s: Suite) -> None:
    s.section("8/11 全局 FDR：tested 格子入族；缺 q → global_fdr 阻断")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry, families = tmp / "registry.json", tmp / "families.json"
        _write_families(families, [spec.name])
        L.lock(spec, registry_path=registry)
        with _quiet():
            payload, manifest, _results = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
        meta = payload["meta"]
        tests = [{"id": FAM.cell_id(spec.name, r, {"kind": "ic"}), "p": r["p"]}
                 for r in payload["results"] if r["p"] is not None]
        expected = min(t["q_global"] for t in FAM.compute_global(tests))
        s.check("family 记录为测试族",
                meta.get("family") == FAMILY and manifest.family == FAMILY,
                str(meta.get("family")))
        s.check("global_q_min 由本轮 tested 格子手算一致",
                meta.get("global_q_min") is not None
                and abs(float(meta["global_q_min"]) - expected) < 1e-9,
                f'{meta.get("global_q_min")} vs {expected}')
        s.check("n_tested 与参与全局 FDR 的格子数一致",
                meta.get("n_tested") == len(tests), f'{meta.get("n_tested")}/{len(tests)}')
        s.check("global q 不把 0 verified 变 verified",
                meta.get("n_verified") == 0 and manifest.n_verified == 0)

        # 缺族内成员 audit → runtime_global 失败 → global_q_min=null + global_fdr 阻断
        families_peer = tmp / "families_peer.json"
        _write_families(families_peer, [spec.name, "peer_missing"])
        data2, snap2 = tmp / "data2", tmp / "snapshots2"
        with _quiet():
            p2, m2, _r2 = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data2, snapshot_root=snap2,
                registry_path=registry, families_path=families_peer)
        meta2 = p2["meta"]
        s.check("缺成员 audit → global_q_min=null",
                meta2.get("global_q_min") is None, str(meta2.get("global_q_min")))
        s.check("缺全局 q 仍记录 family", meta2.get("family") == FAMILY,
                str(meta2.get("family")))
        s.check("promotion_blocked_by 含 global_fdr",
                "global_fdr" in (meta2.get("promotion_blocked_by") or []),
                str(meta2.get("promotion_blocked_by")))
        s.check("confirmatory 缺全局 q 的阻断集 == [global_fdr]",
                meta2.get("promotion_blocked_by") == ["global_fdr"],
                str(meta2.get("promotion_blocked_by")))

        # 无 families 文件 → 无族、global_q_min=null、global_fdr 阻断
        data3, snap3 = tmp / "data3", tmp / "snapshots3"
        with _quiet():
            p3, _m3, _r3 = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data3, snapshot_root=snap3,
                registry_path=registry, families_path=tmp / "no_families.json")
        s.check("无 families → family=null/global_q_min=null",
                p3["meta"].get("family") is None
                and p3["meta"].get("global_q_min") is None,
                str({k: p3["meta"].get(k) for k in ("family", "global_q_min")}))
        s.check("无 families → blocked 含 global_fdr",
                "global_fdr" in (p3["meta"].get("promotion_blocked_by") or []),
                str(p3["meta"].get("promotion_blocked_by")))

        # event：gated 格子（p=null）不进全局 FDR，tested 参与
        ev = _event_spec()
        L.lock(ev, registry_path=registry)
        families_ev = tmp / "families_ev.json"
        _write_families(families_ev, [ev.name])
        with _quiet():
            pe, me, _re = _run(
                ev, write=True, artifacts=False, trial_log=False,
                data_dir=tmp / "data_ev", snapshot_root=tmp / "snapshots_ev",
                registry_path=registry, families_path=families_ev)
        meta_ev = pe["meta"]
        tested_ev = [{"id": FAM.cell_id(ev.name, r, {"kind": "event"}), "p": r["p"]}
                     for r in pe["results"] if r["p"] is not None]
        expected_ev = min(t["q_global"] for t in FAM.compute_global(tested_ev))
        s.check("event gated 格子 p=null（不参与全局 FDR）",
                any(r.get("key") == "alt_tiny" and r.get("p") is None
                    for r in pe["results"]),
                str([(r.get("key"), r.get("p")) for r in pe["results"]]))
        s.check("event n_tested = tested 格子数、n_gated >= 1",
                meta_ev.get("n_tested") == len(tested_ev)
                and meta_ev.get("n_gated") == 3 - len(tested_ev),
                f'{meta_ev.get("n_tested")}/{meta_ev.get("n_gated")}')
        s.check("event global_q_min 只由 tested 格子手算一致",
                meta_ev.get("global_q_min") is not None
                and abs(float(meta_ev["global_q_min"]) - expected_ev) < 1e-9,
                f'{meta_ev.get("global_q_min")} vs {expected_ev}')
        s.check("event audit 0 verified",
                meta_ev.get("n_verified") == 0
                and all(r.get("status") != "verified" for r in pe["results"]))

        # 跨 spec：IC 已落盘 audit 作为 event 的族内 peer，一起进全局 BH
        families_both = tmp / "families_both.json"
        _write_families(families_both, [spec.name, ev.name])
        with _quiet():
            pc, _mc, _rc = _run(
                ev, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=tmp / "snapshots_ev2",
                registry_path=registry, families_path=families_both)
        cur_ev = [{"id": FAM.cell_id(ev.name, r, {"kind": "event"}), "p": r["p"]}
                  for r in pc["results"] if r["p"] is not None]
        peer_ic, _cells, _tested = FAM.tests_from_audit(
            spec.name, _read_json(data / "ic_audit.json"))
        scored_both = FAM.compute_global(peer_ic + cur_ev)
        cur_ids = {t["id"] for t in cur_ev}
        expected_both = min(t["q_global"] for t in scored_both
                            if t["id"] in cur_ids)
        s.check("跨 spec：IC 落盘格子作为 peer 参与 event 全局 BH",
                bool(peer_ic) and pc["meta"].get("global_q_min") is not None
                and abs(float(pc["meta"]["global_q_min"]) - expected_both) < 1e-9,
                f'{pc["meta"].get("global_q_min")} vs {expected_both} '
                f'(peers={len(peer_ic)})')


# ---------------------------------------------------------------- 9 旧 audit
def _legacy_audit(s: Suite) -> None:
    s.section("9/11 旧 audit（无 W1 字段）兼容：先归档，新 audit 带全字段")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry, families = tmp / "registry.json", tmp / "families.json"
        _write_families(families, [spec.name])
        L.lock(spec, registry_path=registry)
        legacy = {
            "schema_version": 1,
            "meta": {"experiment": spec.name, "as_of": AS_OF, "kind": "ic",
                     "spec_sha1": spec.sha1(),
                     "generated_at": "2026-01-01T00:00:00+08:00"},
            "results": [{"key": "alt_alpha", "h": 5, "p": 0.5, "q": 0.5}],
        }
        audit_path = data / "ic_audit.json"
        before = json.dumps(legacy, ensure_ascii=False)
        audit_path.write_text(before, encoding="utf-8")
        with _quiet():
            _p, _m, _r = _run(
                spec, write=True, artifacts=False, trial_log=False,
                data_dir=data, snapshot_root=snap,
                registry_path=registry, families_path=families)
        arch_dir = data / "research" / "audits" / spec.name
        files = sorted(arch_dir.glob("*.json"))
        s.check("旧 audit 已归档", len(files) == 1, str([f.name for f in files]))
        s.check("归档字节 == 旧 audit",
                bool(files) and files[0].read_text(encoding="utf-8") == before)
        index = _read_json(data / "research" / "audits" / "index.json")
        s.check("索引 sha256 对应旧 audit",
                index["entries"][-1]["sha256"] == _sha256(before))
        meta = _read_json(audit_path)["meta"]
        s.check("新 audit schema_version=1 且带全 W1 字段",
                _read_json(audit_path).get("schema_version") == 1
                and {"mode", "spec_registry_sha1", "preregistered_sha1",
                     "family", "global_q_min", "exploratory_reason",
                     "snapshot", "promotion_blocked_by"} <= set(meta),
                str(sorted(meta)))


# ---------------------------------------------------------------- 10 CLI
def _cli(s: Suite) -> None:
    s.section("10/11 CLI：参数可解析、互斥报错、confirmatory 写 audit")
    spec = _ic_spec()
    with temp_dir() as raw_tmp:
        tmp = Path(raw_tmp)
        data, snap = tmp / "data", tmp / "snapshots"
        data.mkdir()
        registry, families = tmp / "registry.json", tmp / "families.json"
        _write_families(families, [spec.name])
        spec_path = tmp / "spec.json"
        _write_spec(spec_path, spec)
        raw, bench, specs = _synth_inputs()
        base = ["--spec", str(spec_path)]
        paths = ["--snapshot-root", str(snap), "--registry", str(registry),
                 "--families", str(families)]
        with _patched_inputs(raw, bench, specs), _quiet():
            rc = RA.main(base + ["--no-write", "--no-artifacts", "--no-trial-log"]
                         + paths)
        s.check("CLI 只读跑批 exit 0", rc == 0, str(rc))
        s.check("CLI 只读不写 audit/registry",
                not (data / "ic_audit.json").exists() and not registry.exists())
        with _quiet_err():
            msg = _run_expect_exit(lambda: RA.main(
                base + ["--snapshot", "a" * 64, "--no-snapshot"]))
        s.check("--snapshot/--no-snapshot 互斥 exit 2", msg == "2", msg)
        with _quiet_err():
            msg2 = _run_expect_exit(lambda: RA.main(
                base + ["--relock", "--exploratory", "--reason", "x"]))
        s.check("--relock/--exploratory 互斥 exit 2", msg2 == "2", msg2)
        L.lock(spec, registry_path=registry)
        with _patched_inputs(raw, bench, specs), _quiet():
            rc2 = RA.main(base + ["--no-artifacts", "--no-trial-log",
                                  "--data-dir", str(data)] + paths)
        s.check("CLI confirmatory exit 0", rc2 == 0, str(rc2))
        audit = _read_json(data / "ic_audit.json")
        s.check("CLI confirmatory 写 audit（mode/kind/snapshot 正确）",
                audit["meta"].get("mode") == "confirmatory"
                and audit["meta"].get("kind") == "ic"
                and len((audit["meta"].get("snapshot") or {}).get("sha256") or "") == 64,
                str({k: audit["meta"].get(k) for k in ("mode", "kind")}))


# ---------------------------------------------------------------- 生产只读冒烟
def _product_smoke(s: Suite) -> None:
    s.section("11/11 生产 data/ 只读冒烟（CI 无 data 时 SKIP）")
    if not (ROOT / "data" / "mood_data.json").exists():
        print("  SKIP  无生产 data/mood_data.json（CI 正常）")
        return
    ic = X.ExperimentSpec.from_json(ROOT / "specs" / "ic_2026Q4.json")
    ev = X.ExperimentSpec.from_json(ROOT / "specs" / "event_2026Q4.json")
    with temp_dir() as raw_tmp:
        snap = Path(raw_tmp) / "snapshots"
        with _quiet():
            p_ic, m_ic, r_ic = RA.run(
                ic, write=False, artifacts=False, trial_log=False,
                snapshot_root=snap, data_dir=Path(raw_tmp) / "data")
            p_ev, m_ev, r_ev = RA.run(
                ev, write=False, artifacts=False, trial_log=False,
                snapshot_root=snap, data_dir=Path(raw_tmp) / "data")
    s.check("IC 20 格结果", len(r_ic) == 20, str(len(r_ic)))
    s.check("IC kind 标记", p_ic["meta"]["kind"] == "ic")
    s.check("IC q 已赋值", all(r.q is not None for r in r_ic))
    s.check("IC JSON 严格", bool(json.dumps(p_ic, ensure_ascii=False, allow_nan=False)))
    s.check("IC 默认 capture 快照", len(m_ic.snapshot_sha256) == 64,
            m_ic.snapshot_sha256)
    s.check("event 6 格结果", len(r_ev) == 6, str(len(r_ev)))
    s.check("event kind 标记", p_ev["meta"]["kind"] == "event")
    s.check("event q 已赋值", all(r.q is not None for r in r_ev))
    s.check("event JSON 严格", bool(json.dumps(p_ev, ensure_ascii=False, allow_nan=False)))


# ---------------------------------------------------------------- main
def main() -> int:
    s = Suite("research runner_alt (R10 + W1b)")
    _spec_contract(s)
    _no_lock(s)
    _exploratory(s)
    _changed_spec(s)
    _relock(s)
    _archive(s)
    _snapshot(s)
    _global_fdr(s)
    _legacy_audit(s)
    _cli(s)
    _product_smoke(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
