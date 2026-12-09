# tests/fixtures/research — 研究引擎 golden 夹具

- `l1_golden.json`：L1 主检验 60 行快照（key / h / n / ic / ci / p / q / ir / verdict）。
  来源 `data/efficacy_audit.json`；`_meta.source_sha256` 记录生成时源文件哈希。
- 生成：`python tests/fixtures/research/_make_golden.py`（只读 `data/`，排序固定、无时间戳，重跑逐字节一致）。
- 用途：R2 的本地 golden 复现——新引擎必须在同一份 `factor_matrix.csv` 上复现这 60 行。
- 边界：这是**生产输出快照**，不是合成数据；CI 没有生产 `factor_matrix.csv`，所以 CI 不重算，
  只用 `tests/fixtures/series` 的合成面板做 known-answer 测试。
- 约定：不得手改；修改必须重跑生成器并在提交信息里说明原因。
