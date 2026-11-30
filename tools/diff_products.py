#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""比较两个 canonical 快照，给 T1/T2 变更提供逐项差异证据。

用法：
    python tools/diff_products.py data/_snapshots/W0 data/_snapshots/W1
    python tools/diff_products.py A B --as-of 2026-11-27
    python tools/diff_products.py A B --allow mood_data,index_data

退出码：0 = 无未允许差异；1 = 有未允许的新增/删除/变更；2 = 快照读取失败。
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load_index(d: Path) -> dict:
    p = d / "index.json"
    if not p.exists():
        raise FileNotFoundError(f"快照缺少 index.json：{d}")
    return json.loads(p.read_text(encoding="utf-8"))


def read_gz(d: Path, name: str) -> bytes:
    with gzip.open(d / "canonical" / name, "rb") as f:
        return f.read()


def safe_name(key: str) -> str:
    return key.replace("/", "__")


def product_changes(a: dict, b: dict, max_keys: int = 12) -> list[str]:
    """顶层字段级差异摘要（只用于已判定 hash 不同的产品）。"""
    keys = sorted(set(a) | set(b))
    out = []
    for k in keys:
        va, vb = a.get(k, "<missing>"), b.get(k, "<missing>")
        if json.dumps(va, ensure_ascii=False, sort_keys=True) == \
                json.dumps(vb, ensure_ascii=False, sort_keys=True):
            continue
        def brief(v):
            if isinstance(v, dict):
                return f"dict({len(v)})"
            if isinstance(v, list):
                return f"list({len(v)})"
            s = str(v)
            return s[:60] + ("…" if len(s) > 60 else "")
        out.append(f"{k}: {brief(va)} -> {brief(vb)}")
        if len(out) >= max_keys:
            out.append(f"…（仅列前 {max_keys} 个字段）")
            break
    return out


def series_diff(d_a: Path, d_b: Path, key: str, as_of: str | None,
                max_rows: int = 8) -> dict:
    ta = read_gz(d_a, safe_name(key) + ".csv.gz").decode("utf-8")
    tb = read_gz(d_b, safe_name(key) + ".csv.gz").decode("utf-8")
    la, lb = ta.splitlines(), tb.splitlines()
    ha, hb = (la[0] if la else ""), (lb[0] if lb else "")
    ma = {ln.split(",", 1)[0]: ln.split(",", 1)[1] if "," in ln else ""
          for ln in la[1:] if ln}
    mb = {ln.split(",", 1)[0]: ln.split(",", 1)[1] if "," in ln else ""
          for ln in lb[1:] if ln}
    if as_of:
        ma = {k: v for k, v in ma.items() if k <= as_of}
        mb = {k: v for k, v in mb.items() if k <= as_of}
    added = sorted(set(mb) - set(ma))
    removed = sorted(set(ma) - set(mb))
    changed = sorted(k for k in set(ma) & set(mb) if ma[k] != mb[k])
    return {
        "header_changed": ha != hb,
        "header_a": ha, "header_b": hb,
        "added": added, "removed": removed, "changed": changed,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="比较两个产品/序列 canonical 快照")
    ap.add_argument("a", help="基线快照目录")
    ap.add_argument("b", help="新快照目录")
    ap.add_argument("--as-of", default=None, help="CSV 只比较该日期及之前（YYYY-MM-DD）")
    ap.add_argument("--allow", default="", help="逗号分隔的 key/glob，允许变化且不计失败")
    ap.add_argument("--max-rows", type=int, default=8, help="每个序列最多列出的差异行数")
    a = ap.parse_args()
    only = tuple(x.strip() for x in a.allow.split(",") if x.strip())

    try:
        ia, ib = load_index(Path(a.a)), load_index(Path(a.b))
    except Exception as e:
        print(f"[diff] 读取快照失败：{type(e).__name__}: {e}")
        return 2

    def allowed(key: str) -> bool:
        return any(fnmatch.fnmatch(key, pat) for pat in only)

    bad = 0
    for kind in ("products", "series"):
        ka, kb = ia.get(kind, {}), ib.get(kind, {})
        added = sorted(set(kb) - set(ka))
        removed = sorted(set(ka) - set(kb))

        def changed_key(k: str) -> bool:
            a_rec, b_rec = ka[k], kb[k]
            sa, sb = a_rec.get("sha256"), b_rec.get("sha256")
            if sa and sb:
                return sa != sb
            return a_rec.get("bytes") != b_rec.get("bytes")

        changed = sorted(k for k in set(ka) & set(kb) if changed_key(k))
        print(f"\n[{kind}] 共 {len(set(ka) | set(kb))} 项："
              f"新增 {len(added)} / 删除 {len(removed)} / 变更 {len(changed)}")
        for label, keys in (("新增", added), ("删除", removed)):
            for k in keys:
                if allowed(k):
                    print(f"  [允许] {label} {k}")
                else:
                    bad += 1
                    print(f"  [FAIL] {label} {k}")
        for k in changed:
            if allowed(k):
                print(f"  [允许] 变更 {k}")
                continue
            bad += 1
            print(f"  [FAIL] 变更 {k}  {ka[k].get('path', '')}")
            if kind == "series":
                try:
                    d = series_diff(Path(a.a), Path(a.b), k, a.as_of,
                                    max_rows=a.max_rows)
                except Exception as e:
                    print(f"    !! 无法展开差异：{type(e).__name__}: {e}")
                    continue
                if d["header_changed"]:
                    print(f"    列变化：{d['header_a']} -> {d['header_b']}")
                for name in ("added", "removed", "changed"):
                    rows = d[name]
                    if rows:
                        shown = ", ".join(rows[:a.max_rows])
                        more = "" if len(rows) <= a.max_rows else f" …(+{len(rows)-a.max_rows})"
                        print(f"    {name}: {len(rows)} 行  {shown}{more}")
            else:
                try:
                    oa = json.loads(read_gz(Path(a.a), k + ".json.gz"))
                    ob = json.loads(read_gz(Path(a.b), k + ".json.gz"))
                    for line in product_changes(oa, ob):
                        print(f"    {line}")
                except Exception as e:
                    print(f"    !! 无法展开差异：{type(e).__name__}: {e}")

    print()
    if bad:
        print(f"DIFF FAILED：{bad} 项未允许差异")
        return 1
    print("DIFF OK：无未允许差异")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
