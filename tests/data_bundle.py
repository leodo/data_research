# -*- coding: utf-8 -*-
"""离线数据包（tools/data_bundle.py）契约：导出/检查/导入、路径安全、冲突语义。

覆盖 docs/design/MODULE_ROLLOUT.md §5/§7：
  1. export → inspect → import 到临时目录：hash 一致、文件数一致、排除规则生效；
  2. 路径穿越（``../``）/绝对路径/反斜杠/符号链接一律拒绝，且不落任何文件；
  3. import 冲突默认不覆盖，``--force`` 才覆盖；不删除 data-root 里的无关文件；
  4. inspect 检测包内容篡改（data 文件 / MANIFEST）；
  5. CLI main() 退出码与脚本入口可用；``--verify`` 钩子可替换且失败会报错。

全部临时目录、零网络；不写仓库 data/。
运行：python -m tests.data_bundle
"""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

from tests._harness import Suite, patched, temp_dir
from tools import data_bundle as db

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_data(root: Path) -> None:
    """合成 data/：sector（dir+file asset）、vix（tree+file asset）、core 的 glob asset。"""
    for code in ("000001", "000002", "600000"):
        _write(root / "stock_daily" / f"{code}.csv", "date,close\n2026-12-09,1\n")
    _write(root / "stock_daily" / "bad.log", "should not ship")
    _write(root / "stock_daily" / "_bad" / "x.csv", "should not ship")
    _write(root / "sw_industry_cons.json", '{"meta": {"as_of": "2026-12-09"}}')
    _write(root / "sector_crowding.json", '{"meta": {"as_of": "2026-12-09"}}')
    _write(root / "sector_crowding.js", "window.SECTOR={};")
    _write(root / "own_iv" / "hs300.csv", "date,iv\n2026-12-09,12.3\n")
    _write(root / "own_iv" / "cache" / "days" / "2026-12-09.json", "{}")
    _write(root / "own_iv" / "_quarantine" / "bad.json", "should not ship")
    _write(root / "own_iv" / "run.log", "should not ship")
    _write(root / "index_data.json", '{"indices": {}}')
    _write(root / "vix_panel.json", '{"meta": {"data_date": "2026-12-09"}}')
    _write(root / "mood_hs300.csv", "date,close\n")
    _write(root / "mood_qvix.csv", "date,iv\n")
    _write(root / "factor_matrix.csv", "date,f1\n")
    _write(root / "mood_data.json", '{"data_date": "2026-12-09"}')
    _write(root / "mood_data.js", "window.MOOD_DATA={};")


def _tar_entries(path: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    with tarfile.open(path, "r:gz") as tf:
        for member in tf.getmembers():
            stream = tf.extractfile(member)
            if stream is not None:
                out[member.name] = stream.read()
    return out


def _make_tar(path: Path, entries: dict[str, bytes], *,
              symlink: str | None = None) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            tf.addfile(info, io.BytesIO(data))
        if symlink:
            info = tarfile.TarInfo(symlink)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tf.addfile(info)
    return path


def _copy_tar(src: Path, dst: Path, *, replace: dict[str, bytes] | None = None,
              extra: dict[str, bytes] | None = None) -> Path:
    """复制数据包，按需替换成员内容/追加成员（制造被篡改的包）。"""
    replace = replace or {}
    with tarfile.open(src, "r:gz") as tf, tarfile.open(dst, "w:gz") as out:
        for member in tf.getmembers():
            stream = tf.extractfile(member)
            data = stream.read() if stream is not None else b""
            data = replace.get(member.name, data)
            info = tarfile.TarInfo(member.name)
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o644
            out.addfile(info, io.BytesIO(data))
        for name, data in (extra or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            out.addfile(info, io.BytesIO(data))
    return dst


def _rel_files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def _expect_raises(fn) -> str:
    try:
        fn()
    except db.BundleError as e:
        return str(e)
    return ""


def main() -> int:
    s = Suite("data bundle")

    s.section("1/7 导出 → 检查（包结构/schema/排除规则）")
    with temp_dir("wb_bundle_") as td:
        src = td / "src"
        _make_data(src)
        out = td / "bundle.tar.gz"
        summary = db.export_bundle(["sector", "vix"], out, data_root=src)
        s.check("导出文件存在", out.is_file(), str(out))
        s.check("导出模块顺序保持", summary["modules"] == ["sector", "vix"],
                str(summary["modules"]))
        entries = _tar_entries(out)
        members = set(entries)
        s.check("包内含 bundle.json/MANIFEST", {"data_bundle/bundle.json",
                                               "data_bundle/MANIFEST.sha256"} <= members,
                str(sorted(members))[:200])
        data_members = sorted(m for m in members if m.startswith("data_bundle/data/"))
        s.check("打包文件数 == 摘要 n_files", len(data_members) == summary["n_files"],
                f"{len(data_members)} vs {summary['n_files']}")
        expect = {
            "stock_daily/000001.csv", "stock_daily/000002.csv", "stock_daily/600000.csv",
            "sw_industry_cons.json", "sector_crowding.json", "sector_crowding.js",
            "own_iv/hs300.csv", "own_iv/cache/days/2026-12-09.json",
            "index_data.json", "vix_panel.json",
        }
        got = {m[len("data_bundle/data/"):] for m in data_members}
        s.check("打包内容 == 模块 asset + 页面产物", got == expect,
                f"缺={sorted(expect - got)}；多={sorted(got - expect)}")
        s.check("跳过隔离区/坏缓存/日志",
                not any(part in m for m in got
                        for part in ("_quarantine", "_bad", ".log")),
                str(sorted(got)))
        bundle = json.loads(entries["data_bundle/bundle.json"].decode("utf-8"))
        s.check("bundle.json schema", bundle["schema"] == db.SCHEMA, str(bundle.get("schema")))
        s.check("bundle.json files 字段齐全",
                all({"path", "size", "sha256"} <= set(f) for f in bundle["files"]))
        s.check("bundle.json sha256 全部 64hex",
                all(len(f["sha256"]) == 64 and int(f["sha256"], 16) >= 0
                    for f in bundle["files"]))
        s.check("bundle.json n_files/total_bytes 自洽",
                bundle["n_files"] == len(bundle["files"])
                and bundle["total_bytes"] == sum(f["size"] for f in bundle["files"]))
        manifest = entries["data_bundle/MANIFEST.sha256"].decode("utf-8").splitlines()
        s.check("MANIFEST 覆盖 bundle.json + 全部文件",
                len(manifest) == len(bundle["files"]) + 1
                and "bundle.json" in manifest[0], f"lines={len(manifest)}")
        info = db.inspect_bundle(out)
        s.check("inspect 通过且摘要一致",
                info["schema"] == db.SCHEMA and info["modules"] == ["sector", "vix"]
                and info["n_files"] == summary["n_files"], str(info)[:200])

        s.section("2/7 导入 roundtrip（内容/文件数一致、不动无关文件）")
        restore = td / "restore"
        restore.mkdir()
        _write(restore / "unrelated.txt", "keep me")
        result = db.import_bundle(out, data_root=restore)
        s.check("首次导入全部写入", result["imported"] == summary["n_files"]
                and result["skipped"] == 0, str(result)[:160])
        s.check("导入后文件集合一致",
                _rel_files(restore) - {"unrelated.txt"} == expect,
                f"缺={sorted(expect - _rel_files(restore))}")
        same = all((restore / rel).read_bytes() == (src / rel).read_bytes() for rel in expect)
        s.check("导入内容与源一致", same)
        s.check("导入不删除无关文件", (restore / "unrelated.txt").is_file())
        fresh = td / "fresh" / "data"
        fresh_result = db.import_bundle(out, data_root=fresh)
        s.check("可还原到不存在的 data/（新机器场景）",
                fresh_result["imported"] == summary["n_files"] and fresh.is_dir()
                and (fresh / "stock_daily" / "000001.csv").is_file(),
                str(fresh_result)[:160])

        s.section("3/7 冲突默认不覆盖 / --force 覆盖")
        target = restore / "stock_daily" / "000001.csv"
        target.write_text("tampered", encoding="utf-8")
        again = db.import_bundle(out, data_root=restore)
        s.check("默认冲突全部跳过", again["imported"] == 0
                and again["skipped"] == summary["n_files"], str(again)[:160])
        s.check("默认不覆盖已有内容", target.read_text(encoding="utf-8") == "tampered")
        s.check("skip 明细含冲突文件", "stock_daily/000001.csv" in again["skipped_paths"],
                str(again["skipped_paths"])[:160])
        forced = db.import_bundle(out, data_root=restore, force=True)
        s.check("--force 覆盖全部", forced["imported"] == summary["n_files"]
                and forced["skipped"] == 0, str(forced)[:160])
        s.check("--force 后内容恢复", target.read_bytes()
                == (src / "stock_daily" / "000001.csv").read_bytes())

        s.section("4/7 路径穿越/绝对路径/链接/未登记成员 一律拒绝")
        for idx, (bad_name, tag) in enumerate((
            ("data_bundle/data/../evil.txt", ".."),
            ("data_bundle/../evil.txt", ".."),
            ("/etc/passwd", "绝对路径"),
            ("C:/evil.txt", "盘符"),
            ("data_bundle\\data\\evil.txt", "反斜杠"),
        )):
            bad = _make_tar(td / "bad.tar.gz", {bad_name: b"x"})
            err = _expect_raises(lambda p=bad: db.inspect_bundle(p))
            s.check(f"拒绝不安全路径（{tag}）", bool(err) and "拒绝" in err, err[:120])
            dest = td / f"restore_{idx}"
            dest.mkdir()
            err = _expect_raises(lambda p=bad, d=dest: db.import_bundle(p, data_root=d))
            s.check(f"恶意包不落文件（{tag}）",
                    bool(err) and not (dest / "evil.txt").exists(),
                    f"err={err[:80]} files={_rel_files(dest)}")
        link_tar = _make_tar(td / "link.tar.gz", {}, symlink="data_bundle/data/evil.txt")
        err = _expect_raises(lambda: db.inspect_bundle(link_tar))
        s.check("拒绝符号链接成员", "非普通文件" in err, err[:120])
        extra_tar = _copy_tar(out, td / "extra.tar.gz",
                             extra={"data_bundle/data/evil.txt": b"x"})
        err = _expect_raises(lambda: db.inspect_bundle(extra_tar))
        s.check("拒绝未登记成员", "未登记" in err or "不一致" in err, err[:120])
        dup_tar = td / "dup.tar.gz"
        with tarfile.open(dup_tar, "w:gz") as tf:
            for _ in range(2):
                info = tarfile.TarInfo("data_bundle/bundle.json")
                info.size = 2
                info.mtime = 0
                tf.addfile(info, io.BytesIO(b"{}"))
        err = _expect_raises(lambda: db.inspect_bundle(dup_tar))
        s.check("拒绝重复成员名", "重复" in err, err[:120])
        rec = db.inspect_bundle(out)
        s.check("合法包仍可检查", rec["n_files"] == summary["n_files"])

        s.section("5/7 篡改检测（data 内容 / MANIFEST）")
        target_member = "data_bundle/data/sector_crowding.json"
        tampered = _copy_tar(out, td / "tampered.tar.gz",
                             replace={target_member: b'{"meta": {"hacked": true}}'})
        err = _expect_raises(lambda: db.inspect_bundle(tampered))
        s.check("检测 data 文件篡改", "sha256" in err or "大小" in err, err[:120])
        manifest_member = "data_bundle/MANIFEST.sha256"
        lines = entries[manifest_member].decode("utf-8").splitlines()
        cut = ("\n".join(lines[:-1]) + "\n").encode("utf-8")
        tampered_mf = _copy_tar(out, td / "mf.tar.gz", replace={manifest_member: cut})
        err = _expect_raises(lambda: db.inspect_bundle(tampered_mf))
        s.check("检测 MANIFEST 缺行", "MANIFEST" in err or "不一致" in err, err[:120])

        s.section("6/7 模块选择与空数据")
        s.check("未知模块导出报错",
                bool(_expect_raises(lambda: db.export_bundle(
                    ["nope"], td / "x.tar.gz", data_root=src))))
        s.check("空模块列表报错",
                bool(_expect_raises(lambda: db.export_bundle(
                    [], td / "x.tar.gz", data_root=src))))
        empty = td / "empty"
        empty.mkdir()
        s.check("无数据模块导出报错",
                bool(_expect_raises(lambda: db.export_bundle(
                    ["sector"], td / "x.tar.gz", data_root=empty))))
        s.check("模块列表容错空格/去重",
                db._parse_modules(" sector , vix ,sector ") == ["sector", "vix"],
                str(db._parse_modules(" sector , vix ,sector ")))
        core_out = td / "core.tar.gz"
        db.export_bundle(["core", "sector"], core_out, data_root=src)
        core_info = db.inspect_bundle(core_out)
        core_paths = {entry["path"] for entry in core_info["files"]}
        s.check("只读 core 也可打包（glob/dir asset）",
                core_info["modules"] == ["core", "sector"]
                and "data/mood_hs300.csv" in core_paths
                and "data/factor_matrix.csv" in core_paths,
                f"modules={core_info['modules']} paths={sorted(core_paths)[:6]}")
        s.check("共享 asset 跨模块去重",
                len(core_paths) == len(core_info["files"])
                and sum(1 for p in core_paths if p.startswith("data/stock_daily/")) == 3,
                str(sorted(core_paths))[:200])
        s.check("排除规则覆盖 _quarantine/_bad/.tmp/日志",
                db.is_excluded(PurePosixPath("_quarantine/a.csv"))
                and db.is_excluded(PurePosixPath("stock_daily_adj_bad/a.csv"))
                and db.is_excluded(PurePosixPath("own_iv/.tmp/x"))
                and db.is_excluded(PurePosixPath("_runs/module_cb.log"))
                and not db.is_excluded(PurePosixPath("stock_daily/000001.csv")))

        s.section("7/7 CLI 退出码与 --verify 钩子")
        out2 = td / "cli.tar.gz"
        rc = db.main(["export", "--modules", "sector", "--out", str(out2),
                      "--data-root", str(src)])
        s.check("CLI export exit 0", rc == 0 and out2.is_file(), f"rc={rc}")
        rc = db.main(["inspect", str(out2)])
        s.check("CLI inspect exit 0", rc == 0, f"rc={rc}")
        restore2 = td / "restore_cli"
        restore2.mkdir()
        rc = db.main(["import", str(out2), "--data-root", str(restore2)])
        s.check("CLI import exit 0", rc == 0, f"rc={rc}")
        rc = db.main(["inspect", str(tampered)])
        s.check("CLI 篡改包 exit 非 0", rc != 0, f"rc={rc}")
        rc = db.main(["export", "--modules", "nope", "--out", str(td / "y.tar.gz"),
                      "--data-root", str(src)])
        s.check("CLI 未知模块 exit 非 0", rc != 0, f"rc={rc}")
        # Windows 控制台代码页 GBK：子进程输出含 GBK 字节，strict utf-8 解码会让
        # reader thread 崩溃、stdout 变 None（2026-12-21 既有红修复）。
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "data_bundle.py"), "inspect", str(out)],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120)
        s.check("脚本入口可直接运行", proc.returncode == 0
                and db.SCHEMA in proc.stdout, proc.stderr[-160:])

        calls = []
        with patched(db, _run_verify=lambda: (calls.append(1), 0)[1]):
            verified = db.import_bundle(out2, data_root=restore2, force=True, verify=True)
        s.check("--verify 钩子被调用且成功", calls == [1] and verified["verify"] == "ok",
                str(verified)[:160])
        with patched(db, _run_verify=lambda: 1):
            err = _expect_raises(
                lambda: db.import_bundle(out2, data_root=restore2, force=True, verify=True))
        s.check("--verify 失败时报错", bool(err) and "verify" in err, err[:120])

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
