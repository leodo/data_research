# CHANGELOG

## 2026-11-30 — VIX 现货缓存修复

- `build_own_iv.load_px` 改为每次抓取并与旧缓存合并，修复“缓存存在就永远用旧价”：11-30 中证1000 MO 曾用 11-27 的 5982 现货反推，IV 虚高到 48.42；用 11-30 收盘 6265 重算为 **33.91**（日变化 -10.52）。
- VIX 页面补充说明：创业板/中证2000 是 RV20 已实现波动率，暴涨/暴跌后都会上升，不能用来判断“恐慌是否下降”。

## 2026-11-30 — 期指持仓页：净持仓改「方向词 + 手数」

- 反馈「−111,408 手」看不出是多单还是空单：总览、品种卡、席位表、多空拆解表、榜单、图表 tooltip 的净持仓水平统一写成「净空 111,408 手」；顶部新增「符号怎么读」说明条，明确数字是差额、不是空单总量。
- 总览第一卡新增多空总量拆解（空单 1,107,991 − 多单 996,583 = 净空 111,408 手）与红/绿比例条；第三卡改为「净持仓 / 较上日」并补单位。
- 净变化保留正负号并解释为「多单变化 − 空单变化」；连续天数与对比文案由「净增多/净增空」改为「净空收窄/扩大」。
- 修正多空拆解图 y 轴取绝对值导致负号消失的问题；趋势图 0 线标注「0=多空分界」；tooltip 带多空总量。
- 首页期指摘要同步方向词。
- 验证：`tests.frontend_check`、`tests.futures_history_gate`、`tests.products_check --fixtures`、`tests.smoke`、`tests.data_governance`、`tools/check_web.py` 通过；Playwright 1440/390、深/浅色、PIT `?d=2026-11-27` 无 console error、无横向溢出。

## 2026-11-30 — 整改批次 W0–W6

- **W0 基线**：CI 双 OS、fixtures/paths/clock、error/warn 预算、AGENTS 硬规则。
- **W1a 真相**：REGISTRY 50 序列 L1/L2/L3、verify/repair、连续性审计、manifest v2。
- **W1b 前端**：9 页主题/图表生命周期/轮询/竞态修复、smoke。
- **W2 内核**：retry/atomic/merge/clock、`write_series` date 列 0 例外、schema_version 试点、L3 统一分派、harness 迁移、ruff 配置。
- **W3 数据成本**：`stock_daily` 统一逐股缓存（5580 只/1150 万行）、期权缓存 gzip（5.4GB→0.45GB）、`data_stats`。
- **W4 DAG**：Step/plan/runner/scheduler 拆分、超时杀进程树、JSONL run log、探针前进判据、`--workers=2`、跨进程节流。
- **W5 前端**：`web/lib/{format,date,chart}.js`、`check_web`、首页 `home_summary.js`（358B 替代 9MB）、mood.js 外移。
- **W6 工程化**：requirements 实际版本、CI 3.12、env_report、README 拆分、docs 索引、data 卫生门禁。

### 已知未清零

- F32 已归零：11 处 esc、3 处 `$`、kpi/cv/f/cssVar/stateColor 下沉 lib，其余同名私有函数按页前缀重命名；`check_web` 重复 0，Playwright 9 页 0 错误。
- `data/` 两个 legacy 逐股目录保留 30 天，清理后约 1.16GB。
- 远端 GitHub Actions 尚未在真实 push 上跑过；本地等价套件全绿。
