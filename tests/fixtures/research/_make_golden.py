# -*- coding: utf-8 -*-
"""从生产 data/efficacy_audit.json 提取 L1 golden 快照（只读、确定性）。

用途：R2 的 `tests/research_golden.py` 用它在本地断言「新引擎精确复现 L1」。
约束：
- 只读 data/，不写生产产物；
- 输出排序固定（key, h），不含时间戳，重跑逐字节一致；
- 依赖生产 data/factor_matrix.csv，CI 不重算；CI 用合成 fixture。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "data" / "efficacy_audit.json"
OUT_DIR = ROOT / "tests" / "fixtures" / "research"
OUT = OUT_DIR / "l1_golden.json"


def main() -> int:
    if not SRC.exists():
        raise SystemExit(f"缺少 {SRC}；先运行 python -m workbench.pipeline.audit_efficacy")
    obj = json.loads(SRC.read_text(encoding="utf-8"))
    rows = []
    for r in obj["single"]:
        rows.append({
            "key": r["key"], "h": int(r["h"]), "n": int(r["n"]),
            "ic": r["ic"], "ci_lo": r["ci_lo"], "ci_hi": r["ci_hi"],
            "p": r["p"], "q": r["q"], "ir": r["ir"], "verdict": r["verdict"],
        })
    rows.sort(key=lambda x: (x["key"], x["h"]))
    payload = {
        "_meta": {
            "source": "data/efficacy_audit.json",
            "source_sha256": hashlib.sha256(SRC.read_bytes()).hexdigest(),
            "base_date": obj["meta"]["base_date"],
            "start": obj["meta"]["start"],
            "horizons": obj["meta"]["horizons"],
            "n_tests": len(rows),
            "note": ("L1 主检验 golden 快照；依赖生产 data/factor_matrix.csv，CI 不重算；"
                     "不得手改，重跑 tests/fixtures/research/_make_golden.py 生成。"),
        },
        "rows": rows,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False)
    OUT.write_text(text + "\n", encoding="utf-8")
    print(f"[golden] {len(rows)} 行 -> {OUT.relative_to(ROOT)} "
          f"({OUT.stat().st_size} bytes, sha256={payload['_meta']['source_sha256'][:12]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
