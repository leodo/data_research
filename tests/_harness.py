# -*- coding: utf-8 -*-
"""测试小骨架：统一 check/main/临时目录/属性替换。

目标：新测试不再各自复制一份 `check()` + `failures` + `ALL PASS`。
旧测试可以逐步迁移，不强制一次性改完。

用法：
    from tests._harness import Suite
    def main() -> int:
        s = Suite("my test")
        s.check("1+1", 1 + 1 == 2)
        return s.finish()
"""
from __future__ import annotations

import contextlib
import json
import sys
import tempfile
from pathlib import Path

# Windows 控制台默认 GBK；测试 detail 可能含无法编码的字符，统一用 replace 避免测试自身崩溃。
try:
    sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass


class Suite:
    def __init__(self, title: str = ""):
        self.title = title
        self.failures: list[str] = []
        self.checks = 0
        if title:
            print(f"== {title} ==")

    def section(self, name: str) -> None:
        print(f"[{name}]")

    def check(self, name: str, cond, detail: str = "") -> bool:
        self.checks += 1
        if cond:
            print(f"  PASS  {name}")
            return True
        self.failures.append(name)
        print(f"  FAIL  {name}  {detail}")
        return False

    def finish(self) -> int:
        print()
        if self.failures:
            print("FAILED:", ", ".join(self.failures))
            return 1
        if self.checks == 0:
            print("SKIP (no checks executed)")
            return 0
        print("ALL PASS")
        return 0


@contextlib.contextmanager
def temp_dir(prefix: str = "wb_"):
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp:
        yield Path(tmp)


@contextlib.contextmanager
def patched(obj, **attrs):
    """临时替换模块/对象属性，退出时恢复（比手写 save/restore 安全）。"""
    old = {k: getattr(obj, k) for k in attrs}
    try:
        for k, v in attrs.items():
            setattr(obj, k, v)
        yield obj
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


def read_json(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, obj) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    suite = Suite("harness self-test")
    suite.check("check true", True)
    with temp_dir() as tmp:
        write_json(tmp / "a.json", {"x": 1})
        suite.check("json roundtrip", read_json(tmp / "a.json")["x"] == 1)
    class _X:
        a = 1
    with patched(_X, a=2):
        suite.check("patched", _X.a == 2)
    suite.check("patched restored", _X.a == 1)
    raise SystemExit(suite.finish())
