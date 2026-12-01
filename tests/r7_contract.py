# -*- coding: utf-8 -*-
"""R7-03/06 契约：15:30 单源、Clock 收敛、k-chart 环境变量、CFFEX zip 原子/校验。

运行：python -m tests.r7_contract
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from tests._harness import Suite, patched, temp_dir

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("r7 contract")
    clock = (ROOT / "workbench/clock.py").read_text(encoding="utf-8")
    snapshot = (ROOT / "workbench/snapshot.py").read_text(encoding="utf-8")
    futures = (ROOT / "workbench/pipeline/build_futures.py").read_text(encoding="utf-8")
    own = (ROOT / "workbench/pipeline/build_own_iv.py").read_text(encoding="utf-8")
    s.check("15:30 只在 clock 定义", "CLOSE = (15, 30)" in clock
            and "(15, 30)" not in snapshot)
    s.check("snapshot 用 CLOSE", "from workbench.clock import CLOSE" in snapshot
            and "< CLOSE" in snapshot)
    s.check("futures 用 clock.last_closed", "clock().last_closed()" in futures)
    s.check("own_iv 无硬编码 k-chart 路径", "D:\\project\\develop\\k-chart" not in own)
    s.check("own_iv 读 KCHART_DB/KCHART_BARS",
            'os.environ.get("KCHART_DB")' in own and 'os.environ.get("KCHART_BARS")' in own)
    s.check("CFFEX zip 校验", "is_zipfile" in own)
    s.check("CFFEX zip 原子替换", "os.replace(tmp, path)" in own
            and "os.replace(tmp, path)" in (ROOT / "workbench/option_core.py").read_text(encoding="utf-8"))

    repair = (ROOT / "workbench/repair.py").read_text(encoding="utf-8")
    start = (ROOT / "workbench/entry/start_site.py").read_text(encoding="utf-8")
    s.check("repair 不 import entry", "workbench.entry" not in repair)
    s.check("start_site 不 import verify", "from workbench import verify" not in start)
    s.check("REGISTRY 单一模块", (ROOT / "workbench/registry.py").exists()
            and "from workbench.registry import REGISTRY" in start)
    for f in ("build_fear_greed.py", "build_holder_change.py", "rebuild_turnover.py"):
        txt = (ROOT / "workbench/pipeline" / f).read_text(encoding="utf-8")
        s.check(f"{f} 用 core.retry", "retry(" in txt, f)
    oc = (ROOT / "workbench/option_core.py").read_text(encoding="utf-8")
    for fn in ("_czce_daily", "_shfe_daily", "_gfex_daily"):
        i = oc.index(f"def {fn}")
        seg = oc[i:i + 1800]
        s.check(f"{fn} 用 retry", "retry(" in seg, fn)
    s.check("own_iv SSE retry", "retry(lambda: sse_day" in own)

    with temp_dir("wb_import_") as tmp:
        env = dict(os.environ, WORKBENCH_DATA=str(tmp))
        subprocess.run([sys.executable, "-c",
                        "import workbench.option_core, workbench.pipeline.build_own_iv"],
                       cwd=ROOT, env=env, check=True, capture_output=True)
        s.check("import 无目录副作用", not any(tmp.iterdir()))

    # 行为：option_core 下载合法 zip 落盘、坏 zip 不落盘
    import workbench.option_core as oc

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("20200102/IO2002-C-4000.csv",
                   "合约代码,Delta\n" + "IO2002-C-4000,0.5\n" * 100)
    good = buf.getvalue()

    class _Resp:
        def read(self):
            return good

    with temp_dir("wb_cffex_") as tmp:
        with patched(oc, OWN_IV_CACHE=tmp, throttle=lambda: None,
                     stamp_once=lambda *a, **k: None):
            with patched(oc.urllib.request, urlopen=lambda *a, **k: _Resp()):
                p = oc._cffex_zip("202001")
        s.check("合法 CFFEX zip 落盘", p.exists() and zipfile.is_zipfile(p))
        s.check("无 .tmp 残留", not list(p.parent.glob("*.tmp")))

        bad = tmp / "202002.zip"
        with patched(oc, OWN_IV_CACHE=tmp, throttle=lambda: None,
                     stamp_once=lambda *a, **k: None):
            with patched(oc.urllib.request, urlopen=lambda *a, **k: type("R", (), {
                    "read": lambda self: b"<html>bad</html>"})()):
                raised = False
                try:
                    oc._cffex_zip("202002")
                except ValueError:
                    raised = True
        s.check("坏 CFFEX zip 不落盘", raised and not bad.exists())
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
