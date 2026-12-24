# -*- coding: utf-8 -*-
"""web/ 全量 JS 语法门禁（node --check）。

背景（2026-12-18 复盘页打不开事故）：rvChartsLazy 函数定义插进 var 声明列表
逗号续行中间 → review.js 语法错杀整文件 → 页面停在「数据加载中」。python 侧
门禁（frontend_check/review_contract）只读文本不解析 JS，语法错完全漏报。
本套件补上解析级校验：逐文件 node --check，零网络。node 不在 PATH 时 SKIP
（本地与 CI 双平台均有 node；SKIP 不算绿位——ci.yml 显式跑本套件且失败即红）。

用法：python -m tests.js_syntax_check
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


def main() -> int:
    node = shutil.which("node")
    if not node:
        print("  SKIP  node 不在 PATH")
        return 0
    files = sorted(WEB.rglob("*.js"))
    bad = []
    for f in files:
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append((f.relative_to(ROOT), (r.stderr or r.stdout).strip().splitlines()[-2:]))
    if bad:
        for rel, err in bad:
            print(f"  FAIL  {rel}")
            for line in err:
                print(f"        {line[:160]}")
        return 1
    print(f"  PASS  node --check {len(files)} 个 web/**/*.js 全过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
