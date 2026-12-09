# -*- coding: utf-8 -*-
"""R2-03 manifest⊆REGISTRY 集合门禁 + cb_history 面板 L1。

运行：python -m tests.manifest_contract
"""
from __future__ import annotations

import json

from tests._harness import Suite
from workbench import verify as V
from workbench.core import DATA


def main() -> int:
    s = Suite("manifest contract")
    reg = {e["key"] for e in V.REGISTRY}
    man = DATA / "_manifest.json"
    keys = set()
    if man.exists():
        raw = json.loads(man.read_text(encoding="utf-8"))
        keys = {k for k in raw if k != "_schema"}
    extra = sorted(keys - reg - V.MANIFEST_EXEMPT)
    if man.exists():
        s.check("manifest 数据键 ⊆ REGISTRY ∪ 豁免", not extra, ", ".join(extra))
    else:
        print("  SKIP  生产 _manifest.json 不存在（CI 空数据）")
    def extra_keys(keys, reg, exempt):
        return set(keys) - set(reg) - set(exempt)
    s.check("合成漂移能被抓", extra_keys({"a", "b"}, {"a"}, set()) == {"b"})
    s.check("cb_history 已登记", "cb_history" in reg)
    s.check("option_trade_cal 在显式豁免（同 _trade_calendar，日历缓存章非序列）",
            "option_trade_cal" in V.MANIFEST_EXEMPT)
    s.check("etf_share 宽表盖章在显式豁免（原始采集缓存，非 REGISTRY 序列）",
            "etf_share" in V.MANIFEST_EXEMPT)
    s.check("etf_share_tdx 原始表盖章在显式豁免（非 REGISTRY 序列）",
            "etf_share_tdx" in V.MANIFEST_EXEMPT)
    s.check("etf_share 两条派生序列已登记",
            {"etf_share_total", "etf_share_index"} <= reg)
    e = next((x for x in V.REGISTRY if x["key"] == "cb_history"), None)
    s.check("cb_history 标记 panel", bool(e and e.get("panel")), str(e))
    f = DATA / "cb_cache/history.csv"
    if f.exists() and e:
        ser, df = V.load_entry(e)
        v, r, _ = V.check_l1(e, ser)
        s.check("cb_history L1 PASS", v == "PASS", f"{v} {r}")
        s.check("cb_history 日期无重复", not ser.index.duplicated().any())
        s.check("cb_history 行数 > 日期数", len(df) > len(ser), f"{len(df)}/{len(ser)}")
    else:
        print("  SKIP  生产 cb_history 不存在")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
