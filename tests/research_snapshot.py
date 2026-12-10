# -*- coding: utf-8 -*-
"""W2：研究输入快照 + replay（设计 11 条）。

覆盖 docs/design/RESEARCH_SNAPSHOTS.md §9 清单：

1. 合成 panel + benchmark → capture → load，frame 等价（含 NaN / 列顺序）；
2. 同输入 capture 两次 → 同 sha、只写一个目录、文件字节一致；
3. 改一个值 / 改 keys / 改 as_of → sha 变；
4. 篡改 panel.csv.gz 或 manifest → load 报 hash / manifest 错；
5. gzip 确定性：两个根目录写盘字节一致、mtime=0、无 filename；
6. as_of 截断：构造未来行，capture 后 load 不含未来；
7. 缺 benchmark/calendar/manifest 字段 → 拒绝；
8. 非法 sha 路径（``../``、非 64 hex、非字符串）→ 拒绝；
9. replay：合成小 spec 跑一次 → 从快照 replay → results 字段一致；
   跨 git 标 code_changed 并走数值容差；旧 audit → unsupported；
10. ``--no-snapshot``：audit ``snapshot=null``、不写快照、verified=0；
    ``--snapshot <sha>`` 可脱离真实 data/ 从快照跑批；
11. gc：无引用快照可删、有引用不删、dry-run 不删、keep-last 保留最新。

全部临时目录、零网络、不写仓库 data/；合成 panel 只有 450 行，不跑真实 71 序列。
运行：python -m tests.research_snapshot
"""
from __future__ import annotations

import contextlib
import gzip
import io
import json
from dataclasses import asdict
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import workbench.research.panel as PANEL
import workbench.research.universe as UNI
from tests._harness import Suite, temp_dir
from workbench.research import experiment as X
from workbench.research import registry as RB
from workbench.research import replay as RP
from workbench.research import runner as RUN
from workbench.research import snapshot as S

AS_OF = "2025-12-31"
SYNTH_NAME = "snapshot_demo"


@contextlib.contextmanager
def _quiet():
    """吞掉 runner CLI 的摘要打印，保持测试输出可读。"""
    with contextlib.redirect_stdout(io.StringIO()):
        yield


# ---------------------------------------------------------------- 合成数据
def _toy(n: int = 40, seed: int = 1):
    """小 panel（含 NaN、列顺序非字典序）+ benchmark。"""
    idx = pd.bdate_range("2025-01-02", periods=n)
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({
        "zeta": rng.normal(size=n),
        "alpha": rng.normal(size=n),
        "beta": rng.normal(size=n),
    }, index=idx)
    frame.iloc[3, 0] = np.nan
    frame.iloc[10, 1] = np.nan
    frame.index.name = "date"
    bench = pd.Series(np.linspace(100.0, 120.0, n), index=idx, name="hs300")
    return frame, bench


def _frame_equal(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    if list(a.columns) != list(b.columns):
        return False
    if not a.index.equals(b.index):
        return False
    return bool(np.array_equal(a.to_numpy(dtype=float), b.to_numpy(dtype=float),
                               equal_nan=True))


def _snap_dirs(root) -> list[Path]:
    base = Path(root)
    if not base.is_dir():
        return []
    return [p for p in base.iterdir()
            if p.is_dir() and not p.name.startswith(".tmp-")]


# ---------------------------------------------------------------- 合成 spec / 输入
def _synth_inputs(n: int = 450, seed: int = 7):
    """合成研究输入：两条 iid 序列 + 随机游走基准（不读 data/）。"""
    idx = pd.bdate_range("2024-01-01", periods=n)
    rng = np.random.default_rng(seed)
    raw = pd.DataFrame({
        "snap_alpha": rng.normal(0.0, 1.0, n),
        "snap_beta": rng.normal(0.0, 1.0, n),
    }, index=idx)
    raw.index.name = "date"
    returns = rng.normal(0.0005, 0.01, n)
    bench = pd.Series(3000.0 * np.exp(np.cumsum(returns)), index=idx, name="hs300")
    specs = (
        RB.SeriesSpec(key="snap_alpha", name="合成A", group="测试", file="f", field="x"),
        RB.SeriesSpec(key="snap_beta", name="合成B", group="测试", file="f", field="x"),
    )
    return raw, bench, specs


def _synth_spec() -> X.ExperimentSpec:
    return X.ExperimentSpec(
        name=SYNTH_NAME, as_of=AS_OF,
        hypotheses=(
            X.Hypothesis("snap_alpha", 1, 5, 100.0, kind="odds"),
            X.Hypothesis("snap_beta", -1, 10, 100.0, kind="odds"),
        ),
        benchmark="hs300", transform="pct_exp", n_boot=200, min_blocks=20,
        min_balance=0.5, alpha=0.05,
        preregistered_at="2025-12-01T00:00:00+08:00",
        author="w2-test", note="合成小面板；零网络、临时目录",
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


def _write_spec_json(path: Path, spec: X.ExperimentSpec) -> None:
    obj = {
        "name": spec.name, "as_of": spec.as_of, "benchmark": spec.benchmark,
        "transform": spec.transform, "n_boot": spec.n_boot,
        "min_blocks": spec.min_blocks, "min_balance": spec.min_balance,
        "alpha": spec.alpha, "preregistered_at": spec.preregistered_at,
        "author": spec.author, "note": spec.note,
        "hypotheses": [asdict(h) for h in spec.hypotheses],
    }
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _read_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 各节
def _roundtrip(s: Suite) -> None:
    s.section("1/11 capture → load 往返（含 NaN/列顺序）")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, ["zeta", "alpha", "beta"], "hs300",
                        ["roundtrip"], root=root)
        snap = S.load(ref.sha256, root=root)
        expected = frame.loc[:, sorted(frame.columns)].copy()
        s.check("sha256 为 64 位 hex", S._HEX64.fullmatch(ref.sha256) is not None,
                ref.sha256)
        s.check("目录名 == sha", ref.path.name == ref.sha256, str(ref.path))
        s.check("load 后 panel 等价（含 NaN）",
                _frame_equal(expected, snap.panel.frame),
                f"{expected.shape} vs {snap.panel.frame.shape}")
        s.check("列按字典序", list(snap.panel.frame.columns)
                == ["alpha", "beta", "zeta"], str(list(snap.panel.frame.columns)))
        s.check("benchmark 等价",
                bool(np.array_equal(snap.benchmark.to_numpy(), bench.to_numpy(),
                                    equal_nan=True)))
        s.check("calendar == benchmark 日期",
                snap.calendar.equals(pd.DatetimeIndex(bench.index)))
        s.check("panel 标 aligned", snap.panel.meta.get("aligned") is True,
                str(snap.panel.meta))
        s.check("manifest 字段齐全",
                set(S.MANIFEST_FIELDS) <= set(snap.manifest),
                str(sorted(set(S.MANIFEST_FIELDS) - set(snap.manifest))))
        s.check("manifest schema/as_of/rows/cols",
                snap.manifest["_schema"] == S.SCHEMA and snap.manifest["as_of"] == AS_OF
                and snap.manifest["rows"] == len(frame)
                and snap.manifest["cols"] == 3
                and snap.manifest["keys"] == ["alpha", "beta", "zeta"]
                and snap.manifest["benchmark"] == "hs300"
                and snap.manifest["specs"] == ["roundtrip"],
                str({k: snap.manifest.get(k) for k in
                     ("rows", "cols", "keys", "benchmark", "specs")}))
        s.check("ref as_of 记录", snap.ref.as_of == AS_OF, snap.ref.as_of)
        s.check("manifest 摘要可重算",
                snap.manifest["panel_sha1"] == S._sha1_text(
                    S.canonical_panel(expected, ["alpha", "beta", "zeta"])))


def _dedupe(s: Suite) -> None:
    s.section("2/11 去重：同输入只写一份、字节一致")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        r1 = S.capture(frame, bench, AS_OF, root=root)
        before = {p.name: p.read_bytes() for p in r1.path.iterdir()}
        r2 = S.capture(frame.copy(), bench.copy(), AS_OF, root=root)
        after = {p.name: p.read_bytes() for p in r2.path.iterdir()}
        dirs = _snap_dirs(root)
        s.check("同输入同 sha", r1.sha256 == r2.sha256, f"{r1.sha256} vs {r2.sha256}")
        s.check("只写一个目录", len(dirs) == 1, str([p.name for p in dirs]))
        s.check("目录路径相同", r1.path == r2.path)
        s.check("去重不重写（四文件字节一致）", before == after, str(sorted(before)))
        s.check("无 .tmp 残留", not list(root.glob(".tmp-*")))


def _sha_changes(s: Suite) -> None:
    s.section("3/11 内容/口径变化 → sha 变化")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        base = S.capture(frame, bench, AS_OF, root=root)
        changed = frame.copy()
        changed.iloc[0, 0] = float(changed.iloc[0, 0]) + 1.0
        r_value = S.capture(changed, bench, AS_OF, root=root)
        r_keys = S.capture(frame, bench, AS_OF, ["alpha", "beta"], root=root)
        r_asof = S.capture(frame, bench, "2025-12-30", root=root)
        s.check("改一个值 sha 变", r_value.sha256 != base.sha256)
        s.check("同 as_of 不同 keys sha 变（不去重错）",
                r_keys.sha256 != base.sha256 and r_keys.sha256 != r_value.sha256)
        s.check("不同 as_of sha 变", r_asof.sha256 != base.sha256)
        s.check("三个快照各自落盘", len(_snap_dirs(root)) == 4,
                str(len(_snap_dirs(root))))


def _tamper(s: Suite) -> None:
    s.section("4/11 篡改检测：panel / manifest 被改即拒绝")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        panel_file = ref.path / S.PANEL_FILE
        text = gzip.decompress(panel_file.read_bytes()).decode("utf-8")
        tampered = text.replace("2025-01-02", "2025-01-03", 1)
        panel_file.write_bytes(S.gzip_bytes(tampered))
        ok, detail = False, ""
        try:
            S.load(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("篡改 panel.csv.gz → load 报 hash 错", ok and "hash" in detail, detail)

    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        manifest = _read_json(ref.path / S.MANIFEST_FILE)
        manifest["as_of"] = "2025-01-01"
        (ref.path / S.MANIFEST_FILE).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        ok, detail = False, ""
        try:
            S.verify(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("篡改 manifest.as_of → verify 拒绝", ok and "hash" in detail, detail)

    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        manifest = _read_json(ref.path / S.MANIFEST_FILE)
        manifest["sha256"] = "f" * 64
        (ref.path / S.MANIFEST_FILE).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        ok, detail = False, ""
        try:
            S.verify(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("篡改 manifest.sha256 → 拒绝", ok, detail)


def _gzip_determinism(s: Suite) -> None:
    s.section("5/11 gzip 确定性（mtime=0 / 无 filename）")
    frame, bench = _toy()
    with temp_dir() as tmp:
        r1 = S.capture(frame, bench, AS_OF, root=Path(tmp) / "a")
        r2 = S.capture(frame, bench, AS_OF, root=Path(tmp) / "b")
        same = all((r1.path / name).read_bytes() == (r2.path / name).read_bytes()
                   for name in (S.PANEL_FILE, S.BENCHMARK_FILE, S.CALENDAR_FILE))
        s.check("不同根目录写盘字节一致", same)
        raw = (r1.path / S.PANEL_FILE).read_bytes()
        s.check("gzip mtime=0", raw[4:8] == b"\x00\x00\x00\x00", repr(raw[4:8]))
        s.check("gzip 无 filename 标志", (raw[3] & 0x08) == 0, hex(raw[3]))
        text = gzip.decompress(raw).decode("utf-8")
        s.check("解压 == 规范化文本",
                text == S.canonical_panel(frame, ["alpha", "beta", "zeta"]))
        s.check("文本 UTF-8 无 BOM 且以换行结尾",
                text.endswith("\n") and not text.startswith("\ufeff"))


def _as_of_truncation(s: Suite) -> None:
    s.section("6/11 as_of 截断：快照不含未来行")
    idx = pd.bdate_range("2025-12-22", periods=10)
    frame = pd.DataFrame({"a": np.arange(10.0), "b": np.arange(10.0) ** 2},
                         index=idx)
    frame.index.name = "date"
    bench = pd.Series(np.linspace(100.0, 110.0, 10), index=idx, name="hs300")
    as_of = "2025-12-30"
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, as_of, root=root)
        snap = S.load(ref.sha256, root=root)
        expected_rows = int((idx <= pd.Timestamp(as_of)).sum())
        s.check("panel 不含未来行",
                snap.panel.frame.index.max() <= pd.Timestamp(as_of)
                and len(snap.panel.frame) == expected_rows,
                f"max={snap.panel.frame.index.max()} rows={len(snap.panel.frame)}")
        s.check("benchmark 不含未来行",
                snap.benchmark.index.max() <= pd.Timestamp(as_of))
        s.check("calendar 不含未来行", snap.calendar.max() <= pd.Timestamp(as_of))
        s.check("manifest.rows = 截断后行数", snap.manifest["rows"] == expected_rows,
                str(snap.manifest["rows"]))


def _missing_parts(s: Suite) -> None:
    s.section("7/11 缺件 / 字段缺失 → 拒绝")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        (ref.path / S.BENCHMARK_FILE).unlink()
        ok, detail = False, ""
        try:
            S.load(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("缺 benchmark.csv.gz → 拒绝", ok and "benchmark" in detail, detail)

    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        (ref.path / S.CALENDAR_FILE).unlink()
        ok, detail = False, ""
        try:
            S.verify(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("缺 calendar.txt → 拒绝", ok and "calendar" in detail, detail)

    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        manifest = _read_json(ref.path / S.MANIFEST_FILE)
        del manifest["benchmark_sha1"]
        (ref.path / S.MANIFEST_FILE).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        ok, detail = False, ""
        try:
            S.verify(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("manifest 缺 benchmark_sha1 → 拒绝",
                ok and "benchmark_sha1" in detail, detail)

    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        manifest = _read_json(ref.path / S.MANIFEST_FILE)
        manifest["_schema"] = 99
        (ref.path / S.MANIFEST_FILE).write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        ok, detail = False, ""
        try:
            S.verify(ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("manifest schema 不支持 → 拒绝", ok and "schema" in detail, detail)

    ok, detail = False, ""
    try:
        S.capture(frame, pd.Series(dtype=float), AS_OF, root=Path(tmp) / "empty")
    except S.SnapshotError as e:
        ok, detail = True, str(e)
    s.check("空 benchmark 拒绝 capture", ok and "benchmark" in detail, detail)


def _path_safety(s: Suite) -> None:
    s.section("8/11 路径安全：非法 sha 一律拒绝")
    frame, bench = _toy()
    with temp_dir() as tmp:
        root = Path(tmp) / "snapshots"
        ref = S.capture(frame, bench, AS_OF, root=root)
        bad = ["", "..", "../" + ref.sha256, "abc/def", "a" * 63,
               "g" * 64, ref.sha256.upper(), ref.sha256 + "/x", "/etc/passwd",
               None, 123]
        rejected = 0
        details: list[str] = []
        for value in bad:
            try:
                S.load(value, root=root)
            except S.SnapshotError as e:
                rejected += 1
                details.append(str(e))
            else:
                details.append(f"未拒绝：{value!r}")
        s.check("11 种非法 sha 全部拒绝", rejected == len(bad), "; ".join(details[:3]))
        ok, detail = False, ""
        try:
            S.verify("../" + ref.sha256, root=root)
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("verify 同样拒绝路径穿越", ok, detail)
        ok, detail = False, ""
        try:
            S.verify_dir(Path(tmp) / "no-such-dir")
        except S.SnapshotError as e:
            ok, detail = True, str(e)
        s.check("verify_dir 不存在的目录 → 拒绝", ok, detail)
        snap = S.load(ref.sha256, root=root)
        s.check("load 的 ref 与 capture 一致",
                snap.ref.sha256 == ref.sha256 and snap.ref.path == ref.path)


def _replay(s: Suite) -> None:
    s.section("9/11 replay：快照 + audit → 重跑一致")
    spec = _synth_spec()
    raw, bench, specs = _synth_inputs()
    with temp_dir() as tmp:
        tmp = Path(tmp)
        snap_root = tmp / "snapshots"
        with _patched_inputs(raw, bench, specs):
            payload, manifest, results = RUN.run(
                spec, write=False, artifacts=False, trial_log=False,
                snapshot_root=snap_root)
        snap_sha = manifest.snapshot_sha256
        s.check("跑批默认 capture 并写 ref", len(snap_sha) == 64, snap_sha)
        s.check("audit meta.snapshot 正确",
                payload["meta"]["snapshot"] == {"sha256": snap_sha, "as_of": AS_OF},
                str(payload["meta"].get("snapshot")))
        s.check("manifest JSON 兼容字段",
                X.Manifest.from_dict(manifest.as_dict()).snapshot_sha256 == snap_sha)
        s.check("payload JSON 严格可序列化",
                bool(json.dumps(payload, ensure_ascii=False, allow_nan=False)))
        audit_path = tmp / "audit.json"
        audit_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        spec_path = tmp / "spec.json"
        _write_spec_json(spec_path, spec)

        out = tmp / "replay-out"
        with _quiet():
            rc = RP.main(["--audit", str(audit_path), "--out", str(out),
                          "--spec", str(spec_path), "--snapshot-root", str(snap_root)])
        rep = _read_json(out / "replay.json")
        s.check("同 git replay 退出码 0", rc == 0, f"rc={rc}")
        s.check("同 git match=True 且逐字段无 delta",
                rep["supported"] is True and rep["match"] is True
                and rep["git_sha_match"] is True and rep["code_changed"] is False
                and rep["deltas"] == [],
                f"match={rep.get('match')} deltas={rep.get('deltas')[:2]}")
        s.check("replay data_sha1 与归档一致", rep["data_sha1_match"] is True,
                str(rep.get("data_sha1_match")))
        s.check("replay 复用快照（无新增目录）",
                len(_snap_dirs(snap_root)) == 1, str(len(_snap_dirs(snap_root))))

        old_git = json.loads(json.dumps(payload, ensure_ascii=False))
        old_git["meta"]["git_sha"] = "0" * 40
        old_git_path = tmp / "audit-old-git.json"
        old_git_path.write_text(json.dumps(old_git, ensure_ascii=False),
                                encoding="utf-8")
        out_tol = tmp / "replay-tol"
        with _quiet():
            rc_tol = RP.main(["--audit", str(old_git_path), "--out", str(out_tol),
                              "--spec", str(spec_path), "--snapshot-root", str(snap_root)])
        rep_tol = _read_json(out_tol / "replay.json")
        s.check("跨 git 标 code_changed 且数值容差匹配",
                rc_tol == 0 and rep_tol["code_changed"] is True
                and rep_tol["git_sha_match"] is False
                and rep_tol["match"] is True
                and rep_tol["tolerance"] == RP.DEFAULT_TOLERANCE,
                f"match={rep_tol.get('match')} tol={rep_tol.get('tolerance')}")

        old_audit = {"schema_version": 1, "meta": {
            "experiment": spec.name, "as_of": spec.as_of,
            "spec_sha1": spec.sha1(), "data_sha1": manifest.data_sha1,
            "git_sha": X.git_sha()}, "results": payload["results"]}
        old_path = tmp / "audit-no-snapshot.json"
        old_path.write_text(json.dumps(old_audit, ensure_ascii=False),
                            encoding="utf-8")
        out_old = tmp / "replay-old"
        with _quiet():
            rc_old = RP.main(["--audit", str(old_path), "--out", str(out_old),
                              "--spec", str(spec_path), "--snapshot-root", str(snap_root)])
        rep_old = _read_json(out_old / "replay.json")
        s.check("旧 audit 明确 unsupported（不假装成功）",
                rc_old == 2 and rep_old["supported"] is False
                and rep_old["reason"] == "no_snapshot",
                f"rc={rc_old} reason={rep_old.get('reason')}")


def _no_snapshot(s: Suite) -> None:
    s.section("10/11 --no-snapshot 与 --snapshot CLI")
    spec = _synth_spec()
    raw, bench, specs = _synth_inputs()
    with temp_dir() as tmp:
        tmp = Path(tmp)
        snap_root = tmp / "snapshots"
        spec_path = tmp / "spec.json"
        _write_spec_json(spec_path, spec)
        with _patched_inputs(raw, bench, specs):
            payload, manifest, results = RUN.run(
                spec, write=False, artifacts=False, trial_log=False,
                no_snapshot=True, snapshot_root=snap_root)
        s.check("no_snapshot 不写 ref", manifest.snapshot_sha256 == "",
                manifest.snapshot_sha256)
        s.check("audit meta.snapshot=null", payload["meta"]["snapshot"] is None,
                str(payload["meta"].get("snapshot")))
        s.check("不写快照目录", not _snap_dirs(snap_root))
        s.check("no_snapshot 下 verified=0（无快照不可 verified）",
                payload["meta"]["n_verified"] == 0,
                str(payload["meta"].get("n_verified")))
        s.check("no_snapshot payload JSON 严格",
                bool(json.dumps(payload, ensure_ascii=False, allow_nan=False)))

        with _patched_inputs(raw, bench, specs):
            with _quiet():
                rc = RUN.main(["--spec", str(spec_path), "--no-snapshot",
                               "--no-write", "--no-artifacts", "--no-trial-log",
                               "--snapshot-root", str(snap_root)])
        s.check("CLI --no-snapshot 可跑且退出码 0", rc == 0, f"rc={rc}")
        s.check("CLI --no-snapshot 仍不写快照", not _snap_dirs(snap_root))

        ref = S.capture(raw, bench, AS_OF, spec.series, spec.benchmark, [spec.name],
                        root=snap_root)
        with _quiet():
            rc_snap = RUN.main(["--spec", str(spec_path), "--snapshot", ref.sha256,
                                "--no-write", "--no-artifacts", "--no-trial-log",
                                "--snapshot-root", str(snap_root)])
        s.check("CLI --snapshot 从快照加载（不读真实 data/）", rc_snap == 0,
                f"rc={rc_snap}")


def _gc(s: Suite) -> None:
    s.section("11/11 gc：无引用可删 / 有引用不删 / dry-run / keep-last")
    frame, bench = _toy()
    with temp_dir() as tmp:
        tmp = Path(tmp)
        root = tmp / "snapshots"
        refs = []
        for i in range(3):
            variant = frame.copy()
            variant.iloc[0, 0] = float(i)
            refs.append(S.capture(variant, bench, AS_OF, root=root))
        audits = tmp / "audits" / "exp"
        audits.mkdir(parents=True)
        (audits / "a.json").write_text(json.dumps(
            {"meta": {"snapshot": {"sha256": refs[0].sha256}}}), encoding="utf-8")
        plan = S.gc(root=root, audit_dirs=[tmp / "audits"], keep_last=0, apply=False)
        s.check("dry-run 列出无引用快照",
                set(plan["delete"]) == {refs[1].sha256, refs[2].sha256},
                str(plan["delete"]))
        s.check("dry-run 不删除", all(r.path.exists() for r in refs))
        s.check("有引用的快照不在删除清单", refs[0].sha256 not in plan["delete"])

        applied = S.gc(root=root, audit_dirs=[tmp / "audits"], keep_last=0, apply=True)
        s.check("apply 删除无引用", not refs[1].path.exists() and not refs[2].path.exists(),
                str(applied["deleted"]))
        s.check("apply 保留有引用", refs[0].path.exists())
        index = _read_json(root / S.INDEX_FILE)
        s.check("_index.json 可重建", len(index["snapshots"]) == 1,
                str(index.get("snapshots")))

        root2 = tmp / "snapshots2"
        recent = []
        for i in range(3):
            variant = frame.copy()
            variant.iloc[1, 0] = float(i) + 10
            recent.append(S.capture(variant, bench, AS_OF, root=root2))
        out = S.gc(root=root2, refs=set(), keep_last=2, apply=True)
        kept = {p.name for p in _snap_dirs(root2)}
        s.check("keep-last 保留最新 2 个且只删 1 个",
                len(out["delete"]) == 1 and kept == {recent[1].sha256, recent[2].sha256},
                f"kept={kept} delete={out['delete']}")


def main() -> int:
    s = Suite("research snapshot")
    _roundtrip(s)
    _dedupe(s)
    _sha_changes(s)
    _tamper(s)
    _gzip_determinism(s)
    _as_of_truncation(s)
    _missing_parts(s)
    _path_safety(s)
    _replay(s)
    _no_snapshot(s)
    _gc(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
