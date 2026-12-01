# R7-05 性能/体积基线（2026-12-01）

只读测量：`python tools/perf_report.py`，不写 `data/`。

| 产物 | bytes | gzip |
|---|---:|---:|
| mood_data.js | 5,887,839 | 1,107,775 |
| mood_summary.js | 2,988,939 | 605,871 |
| option_chain.js | 6,760,370 | 568,360 |
| option_summary.js | 2,381,022 | 244,888 |

| 热点 | 测量 | 处理 |
|---|---:|---|
| `core.pct_rank` 6041 行 | 1.8ms | 已是 pandas expanding rank，无优化空间 |
| mood_summary JSON 解析 | 31.3ms | R5 已拆分/gzip；首屏用 summary |
| option_summary JSON 解析 | 26.4ms | R5 已拆分/gzip；历史按需 eod.gz |
| CB `history.csv` 全表读写 | 48MB 级 | R7-02 无全量券时 `mode="a"` 追加，全量券 tmp+replace |
| option_chain/cache/eod | 2335 个 .json.gz | R5-02 gzip/ETag/304 |
| breadth_prices | 5580 文件 / 201MB | 逐股缓存，离线复算用；不首屏加载 |
| option_chain 缓存 | 6704 文件 / 479MB | 日档 eod gzip；页面按日取 |
| own_iv 缓存 | 2969 文件 / 30MB | 逐日 IV 缓存，构建用 |
| us_dark 缓存 | 8 文件 / 18.9MB | 快照缓存，服务端读 |
| futures_history | 501 快照 / 26.9MB | 页面按日取单份，不整包加载 |
| mood 全量 JSON dumps | 127ms / 6.58MB 字符 | R5 后首屏改用 summary；全量仅回滚 |

结论：R5 的 summary/gzip 与 R7-02 的 CB 追加写已消除最大的首屏与全表写热点；
`pct_rank` 不是瓶颈。剩余体积热点（mood_data 5.9MB/option_chain 6.8MB）是**旧完整产物保留**，
用于 `?legacy=1` 回滚，不进入首屏预算；逐股/逐日缓存不参与首屏。
