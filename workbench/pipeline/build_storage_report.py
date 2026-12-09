# -*- coding: utf-8 -*-
"""存储体检报告生成器（纯派生、零网络、只读）
=============================================
把 workbench.storage.scan() 的结果写成 data/storage_report.json/.js。

设计约束：
- 只读扫描 data/ 文件系统元数据（大小/文件数/时间）+ 读 _manifest.json 出处，
  **不打开任何数据文件的内容、不删任何文件、不发任何网络请求**；
- 分级单一来源在 workbench.storage.STORAGE_POLICY，本脚本不重复定义；
- 走 core.write_json_js 唯一出口，页面产物可被 build chain 重建；
- 每次运行重算（产物小，<100KB），无缓存、无 stamp（不是采集序列）。

输出：data/storage_report.json + .js（window.STORAGE_REPORT）
"""
from __future__ import annotations

from workbench.core import log, write_json_js
from workbench.storage import scan

OUT_NAME = "storage_report"
VAR = "STORAGE_REPORT"


def build() -> dict:
    return scan()


def main() -> None:
    obj = build()
    n, _ = write_json_js(OUT_NAME, obj, VAR)
    s = obj["summary"]
    log(f"[storage] 输出 {OUT_NAME}.json/.js（{n} 字符）："
        f"总 {s['total_mb']}MB / {s['n_assets']} 项资产，"
        f"可自由清理 {s['free_mb']}MB，重建昂贵 {s['costly_mb']}MB，"
        f"共享核心 {s['shared_mb']}MB，未分类 {s['n_unclassified']} 项")


if __name__ == "__main__":
    main()
