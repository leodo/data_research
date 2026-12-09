# -*- coding: utf-8 -*-
"""把 us_dark 遗留的未压缩 .jsonl 合并进同名 .jsonl.gz，再删除原文件。

背景：2026-12-09 hygiene 门禁发现 `20261208.jsonl` 未 gzip；服务端 gzip 写入
若进程在"先写 raw 再 gzip"之间崩溃，会留下这种文件。本工具只做**追加合并**，
不覆盖、不删除 gz；默认 dry-run，`--apply` 才删除 raw。

用法：
    python tools/us_dark_snapshot_cleanup.py                 # dry-run
    python tools/us_dark_snapshot_cleanup.py --apply         # 合并并删除 raw
"""
from __future__ import annotations

import argparse
import gzip
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "data" / "us_dark" / "snapshots"


def _lines_gz(path: Path) -> int:
    if not path.exists():
        return 0
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return sum(1 for _ in f)


def cleanup(root: Path = DEFAULT, apply: bool = False) -> list[dict]:
    snaps = Path(root)
    if not snaps.exists():
        return []
    out = []
    for raw in sorted(snaps.glob("*.jsonl")):
        gz = raw.with_name(raw.name + ".gz")
        before = _lines_gz(gz)
        data = raw.read_bytes()
        raw_lines = data.count(b"\n")
        if not apply:
            out.append({"raw": raw.name, "gz": gz.name, "before": before,
                        "raw_lines": raw_lines, "after": before + raw_lines,
                        "applied": False, "ok": True, "dry_run": True})
            continue
        with gzip.open(gz, "ab") as f:
            f.write(data)
        after = _lines_gz(gz)
        ok = after >= before + raw_lines
        if ok:
            raw.unlink()
        out.append({"raw": raw.name, "gz": gz.name, "before": before,
                    "raw_lines": raw_lines, "after": after,
                    "applied": bool(ok), "ok": ok, "dry_run": False})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="合并 us_dark 遗留 .jsonl 到 .gz")
    ap.add_argument("--root", default=str(DEFAULT))
    ap.add_argument("--apply", action="store_true", help="真正删除 raw（默认 dry-run）")
    args = ap.parse_args(argv)
    rows = cleanup(Path(args.root), apply=args.apply)
    if not rows:
        print("没有未压缩 .jsonl，无需清理")
        return 0
    for r in rows:
        print(f"{r['raw']} -> {r['gz']}  lines {r['before']}+{r['raw_lines']}={r['after']} "
              f"applied={r['applied']} ok={r['ok']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
