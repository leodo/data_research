# -*- coding: utf-8 -*-
"""控制台时间戳：给站点 / 流水线的 print 输出加 `[MM-DD HH:MM:SS]` 前缀。

背景：启动器是长驻控制台，`[暗盘行情] ...`、`[定时] ...`、`[完成] ...` 混在一起，
没有时间就无法判断某行是刚发生的还是昨天留下的；`data/_alerts.log` 有时间，控制台没有。

实现：包一层 sys.stdout / sys.stderr，只在「行首」加戳。tqdm 一类用 `\\r` 原地刷新的
进度条原样透传（不被切碎、也不加戳），普通 print / traceback 逐行加戳。
子进程由 runner 通过 `python -m workbench.logstamp <module>` 启动，同样生效；
`WORKBENCH_NO_LOG_TS=1` 可整体关闭（调试 / 兼容用）。
"""
from __future__ import annotations

import datetime
import os
import sys
import threading

_MARK = "_wb_logstamp"


def _off() -> bool:
    env = os.environ.get("WORKBENCH_NO_LOG_TS")
    return env is not None and env.strip().lower() not in ("", "0", "false", "no")


def _prefix() -> str:
    return "[" + datetime.datetime.now().strftime("%m-%d %H:%M:%S") + "] "


class _Stamped:
    """行首加戳的流包装；其余属性（encoding / buffer / fileno…）透传。"""

    __slots__ = ("_stream", "_at_start", "_lock", "_wb_logstamp")

    def __init__(self, stream):
        object.__setattr__(self, "_stream", stream)
        object.__setattr__(self, "_at_start", True)
        object.__setattr__(self, "_lock", threading.Lock())
        object.__setattr__(self, "_wb_logstamp", True)

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def write(self, text):
        if not text:
            return 0
        try:
            return self._write_stamped(text)
        except Exception:  # noqa: BLE001 - 日志包装绝不能弄坏站点输出
            return self._stream.write(text)

    def _write_stamped(self, text):
        with self._lock:
            out = []
            parts = text.split("\n")
            last = len(parts) - 1
            for i, seg in enumerate(parts):
                if seg:
                    if self._at_start and "\r" not in seg:
                        out.append(_prefix())
                        self._at_start = False
                    out.append(seg)
                    if seg.endswith("\r"):
                        # 回车会覆盖当前行行首，后续内容不再补戳
                        self._at_start = False
                if i != last:
                    out.append("\n")
                    self._at_start = True
            self._stream.write("".join(out))
            return len(text)

    def flush(self):
        self._stream.flush()

    def isatty(self):
        try:
            return bool(self._stream.isatty())
        except Exception:  # noqa: BLE001
            return False

    def fileno(self):
        return self._stream.fileno()


def stamp_stream(stream):
    """返回加时间戳的包装流；空流、已包装或开关关闭时原样返回。"""
    if stream is None or getattr(stream, _MARK, False) or _off():
        return stream
    return _Stamped(stream)


def install():
    """幂等地把 sys.stdout / sys.stderr 换成加戳流。"""
    if _off():
        return
    sys.stdout = stamp_stream(sys.stdout)
    sys.stderr = stamp_stream(sys.stderr)


def main(argv=None):
    """子进程入口：python -m workbench.logstamp <module> [args...]。"""
    import runpy

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("用法：python -m workbench.logstamp <module> [args...]")
        return 2
    install()
    module, rest = args[0], args[1:]
    sys.argv = [module] + rest
    runpy.run_module(module, run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
