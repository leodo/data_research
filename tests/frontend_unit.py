# -*- coding: utf-8 -*-
"""W6 前端纯函数单测：用 node:test 跑 web/lib/**/*.test.js。

运行：python -m tests.frontend_unit
策略与 tests.browser_smoke 相同：系统无 node 时 SKIP（不算失败）；
有 node 则 `node --test <测试文件...>`，退出码原样透传（node 失败 => 本测试失败）。
零网络：只执行本地 node:test 文件。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "web" / "lib"
# 交付清单中的单测；新增 *.test.js 会被 glob 自动带上，无需改这里。
EXPECTED = ("core/format.test.js", "research/cards.test.js", "research/labels.test.js")
TIMEOUT_S = 300


def _page_script(page: str) -> str:
    return f'src="{page[:-len(".html")]}.js"'


def _check_page_loads_lib(s: Suite, page: str) -> None:
    """页面按序加载：research_age.js -> core/format.js -> research/cards.js -> research/labels.js -> 页面脚本。"""
    txt = (ROOT / "web" / page).read_text(encoding="utf-8")
    names = ("lib/research_age.js", "lib/core/format.js", "lib/research/cards.js",
             "lib/research/labels.js")
    order = []
    for marker in names + (_page_script(page),):
        s.check(f"{page} 加载 {marker}", marker in txt, marker)
        order.append(txt.index(marker) if marker in txt else -1)
    s.check(f"{page} lib 在页面脚本之前且顺序正确", all(a < b for a, b in zip(order, order[1:])),
            str(order))


def main() -> int:
    s = Suite("frontend unit")
    node = shutil.which("node")
    if not node:
        print("  SKIP  系统无 node（与 playwright 同策略）")
        return s.finish()

    files = sorted(p for p in LIB.glob("**/*.test.js") if p.is_file())
    s.check("发现 web/lib node 单测", bool(files), f"{LIB}/**/*.test.js")
    for rel in EXPECTED:
        s.check(f"存在 {rel}", (LIB / rel).is_file(), rel)
    _check_page_loads_lib(s, "mood.html")
    _check_page_loads_lib(s, "daily.html")
    if s.failures:
        return s.finish()

    cmd = [node, "--test"] + [p.relative_to(ROOT).as_posix() for p in files]
    print("  RUN  " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT), timeout=TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        print(f"  FAIL  node --test 超时（>{TIMEOUT_S}s）")
        return 1
    if proc.returncode != 0:
        # exit code 透传：node 的失败码就是本测试的失败码
        print(f"  FAIL  node --test exit {proc.returncode}")
        return proc.returncode
    s.check(f"node --test 通过（{len(files)} 个文件）", True)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
