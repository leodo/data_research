# tests/fixtures — 最小夹具

用途：给 CI / 离线测试提供一套不依赖生产 `data/`、不联网的数据。

- `stocks/`：3 只股票 × 120 个交易日（date, close, amount, volume）
- `series/`：3 条日频序列（hs300 / breadth / turnover）
- `products/`：3 个最小页面产物（mood_data / index_data / confirm_data），字段与真实产物同名
- `futures/`：期指门禁的 1 日生产快照裁剪（`_provenance.json` 记录来源/sha256；非合成）
- `research/`：研究引擎的 L1 golden 快照（生产输出，非合成；见该目录 README）

约定：
- `stocks/series/products` 为**合成数据**，数值无经济含义，禁止用于任何分析或对照。
- `futures/` 为生产快照的**单日裁剪**，仅用于校验门禁代码路径，不得用于分析；由 `_make_futures.py` 可重现。
- 生成脚本 `_make.py` 是确定性的（固定 seed、固定起始日、不写时间戳）；重跑应逐字节一致。
- 修改夹具必须同步 `tests/fixtures_check.py` 的断言，并在提交信息里说明原因。
- 测试只读，不要在测试运行时写回本目录。

```powershell
python tests/fixtures/_make.py   # 重新生成
python -m tests.fixtures_check   # 自检
```
