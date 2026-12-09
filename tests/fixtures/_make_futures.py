# -*- coding: utf-8 -*-
"""Regenerate tests/fixtures/futures from the current production snapshot.

只做裁剪/复制，不手写数值；用于证明夹具可重现。
运行：python tests/fixtures/_make_futures.py
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "data"
OUT = Path(__file__).resolve().parent / "futures"


def _sha256(path: Path) -> str:
    """按**换行归一化后的字节**取哈希（CRLF→LF）。

    夹具在仓库里是 LF，Windows 检出会转成 CRLF（core.autocrlf），若直接对
    `read_bytes()` 取哈希，同一份夹具在 Windows/Linux 上会得到不同摘要，
    CI 就会「Windows 绿、Ubuntu 红」。哈希只用于证明夹具未被手改，
    与行尾无关，因此统一归一化。
    """
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main() -> int:
    OUT.mkdir(exist_ok=True)
    (OUT / "futures_history").mkdir(exist_ok=True)
    pay = json.loads((SRC / "futures_data.json").read_text(encoding="utf-8"))
    latest = pay["meta"]["date"]
    for key in ("date", "total_net", "net_pct"):
        if key in pay.get("history", {}):
            pay["history"][key] = pay["history"][key][-1:]
    for p in pay.get("products", {}).values():
        for key in ("date", "net", "net_pct"):
            if key in p.get("history", {}):
                p["history"][key] = p["history"][key][-1:]
    pay["meta"]["n_dates"] = len(pay["history"]["date"])
    (OUT / "futures_data.json").write_text(json.dumps(pay, ensure_ascii=False), encoding="utf-8")
    src_snap = SRC / "futures_history" / f"{latest}.json"
    (OUT / "futures_history" / f"{latest}.json").write_bytes(src_snap.read_bytes())
    row = next(r for r in csv.DictReader((SRC / "futures_net.csv").open(encoding="utf-8"))
               if r["date"] == latest)
    with (OUT / "futures_net.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=row.keys(), lineterminator="\n")
        w.writeheader()
        w.writerow(row)
    snap = json.loads(src_snap.read_text(encoding="utf-8"))
    with (OUT / "futures_history" / "index.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["date", "n_members", "n_products"], lineterminator="\n")
        w.writeheader()
        w.writerow({"date": latest, "n_members": len(snap["members"]), "n_products": 4})
    files = ["futures_data.json", "futures_net.csv",
             "futures_history/index.csv", f"futures_history/{latest}.json"]
    prov = {"source": f"data/futures_data.json + data/futures_net.csv + data/futures_history/{latest}.json",
            "source_date": latest, "generator": "tests/fixtures/_make_futures.py",
            "note": "one-day subset derived from production; no hand-written values; PIT skipped when history <20",
            "sha256": {f: _sha256(OUT / f) for f in files}}
    (OUT / "_provenance.json").write_text(json.dumps(prov, ensure_ascii=False, indent=1), encoding="utf-8")
    print("fixture", latest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
