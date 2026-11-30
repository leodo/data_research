# -*- coding: utf-8 -*-
"""前端/静态服务轻量回归：用源码断言锁住 W1b 的几类“易复发”缺陷。

不替代浏览器手工验收；只防止把已修的生命周期/超时逻辑改回去。
运行：python -m tests.frontend_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def main() -> int:
    s = Suite("frontend check")

    s.section("1/2 静态服务端口复用")
    serve = read("workbench/entry/serve.py")
    s.check("serve 与 start_site 一致（Windows 不复用）",
            'allow_reuse_address = (os.name != "nt")' in serve)

    s.section("2/2 主题按钮不累积监听器")
    vix = read("web/vix.js")
    s.check("vix 用 onclick 覆盖主题", "tt.onclick" in vix)
    s.check("vix 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in vix)
    ind = read("web/indicators.html")
    s.check("indicators 用 onclick 覆盖主题", "tt.onclick" in ind)
    s.check("indicators 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in ind)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
