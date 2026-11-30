# 修复与加固计划（2026-11-30）

> 状态：完成（2026-11-30）。W0–W6 全部批次完成；本地 24 套件 + `verify --no-network` + ruff 全绿；W5 F32 采用基线棘轮（38 组历史重复登记，未归零），其余见 [remediation/CHECKLIST.md](remediation/CHECKLIST.md)。
> 依据：2026-11-30 项目评审的 37 项发现（F01–F37）
> 上位规范：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)
> 原则：**先测量、后修改；先修真相、后做重构；一类变更一个批次；每批可独立回滚。**

## 目录

- [0. 一页纸](#0-一页纸)
- [1. 现状基线](#1-现状基线)
- [2. 变更治理](#2-变更治理避免改坏的核心)
- [3. 目标设计](#3-目标设计)
- [4. 批次计划](#4-批次计划)
- [5. 质量体系](#5-质量体系)
- [6. 追踪矩阵](#6-追踪矩阵f01f37)
- [7. 时间表](#7-时间表)
- [8. 第一批 48 小时行动清单](#8-第一批-48-小时行动清单)
- [9. 附录](#9-附录常用命令)

---

## 0. 一页纸

### 0.1 三个目标

1. **可信**：系统显示的日期、出处、告警，与数据实际状态一致；门禁能抓住“产物错了”，而不只是“代码形状变了”。
2. **可改**：采集、写入、时间、序列化只有一套公共实现；新增栏目不再复制第 N 套逻辑。
3. **可控**：每次变更都有基线与差异证据、有验收命令、有回滚开关；坏改动在批次边界被挡住。

### 0.2 不做什么（明确边界）

- 不换技术栈：不引入 Web 框架、数据库、前端框架、消息队列、Docker。
- 不升级大版本依赖：本计划不碰 pandas 2.x → 3.x、numpy 大版本；只把“实际在跑的版本”记录准确。
- 不改数据源、不改指标口径、不改页面视觉与栏目结构（除 F 项明确的行为修正）。
- 不删除死源缓存（`mood_qvix.csv`、`fear_greed_qvix_*.csv`），不整表重写历史。
- 不为了“结构好看”搬 `data/`、不重命名已登记的产物文件。
- 不在同一提交里混合“搬家”和“行为修改”。

### 0.3 批次划分

| 批次 | 主题 | 主要发现 | 预计 | 结束标志 |
|---|---|---|---|---|
| **W0** | 基线、量具、分支与 CI 加固 | 评审本身 | 1 天 | 快照可复现；双 OS 门禁绿 |
| **W1a** | 数据真相（日期/出处/校验/修复） | F01–F12 | 4–5 天 | verify 告警降到预算内；契约生效 |
| **W1b** | 用户可见缺陷（前端/端口） | F24、F27–F29 | 2 天 | 主题切换不卡死；页面无已知回归 |
| **W2** | 内核五原语与结构收敛 | F13–F16、F18、F20、F22、F23 | 5–6 天 | 3 个脚本迁移后产物逐值一致 |
| **W3** | 数据成本：逐股缓存合并、期权压缩 | F17、F19 | 3–4 天 | 产物一致；磁盘 ≤ 1.5GB |
| **W4** | DAG 运行器、超时、并行、跨进程节流 | F25、F26 | 3–4 天 | 计划等价；并行产物一致 |
| **W5** | 前端共享层与加载性能 | F30–F32 | 3–4 天 | 重复函数归零；首页 ≤ 1.5MB |
| **W6** | 工程化、文档、数据卫生 | F21、F33–F37 | 2–3 天 | 双 OS CI 绿；文档数字可生成 |

**压缩版（MVP，约 7–8 个工作日）**：W0 + W1a + W1b。做完这段，系统“说的”基本可信，用户可见的卡死/白屏类问题消失；后续批次可以按需推进。

### 0.4 成功度量（可测量）

| 指标 | 现状（2026-11-30） | 目标 |
|---|---|---|
| `verify --no-network` FAIL | 0 | 0（不允许回退） |
| `verify` WARN | 49 / 50 | 分类不超预算（§5.3）：tail≤8、dead=4、sparse≤1、registered≤6、known≤2、provenance=0 |
| 有 manifest 出处的序列 | 19 / 50（31 缺） | 50 / 50（缺的标注 `backfilled`） |
| 页面产品契约覆盖 | 0 个 JSON 产物 | 全部页面产物（15 个） |
| 现有五套门禁 | 全绿 | 全绿 + 新增 5 套（契约/离线/异常预算/告警预算/前端静态） |
| `data/` 体积 | 6.2GB / 24,099 文件 | ≤ 1.5GB（期权压缩 + 逐股缓存合并后） |
| 典型增量刷新 | 17 步约 53 分钟 | ≤ 35 分钟 |
| 首页数据载荷 | 9.38MB | ≤ 1.5MB |
| 前端重复 helper | `esc` 12 份、35 组同名函数 | 0（公共 `web/lib/` 之外） |
| 环境一致性 | 文档 3.13 / 本机 3.12 / CI 3.11 | 统一 3.12，`requirements` 锁实际版本 |

---

## 1. 现状基线

### 1.1 已核实的事实

- 现有五套零网络门禁全绿；`verify --no-network` 0 FAIL、49 WARN / 50 序列。
- `mood_data.json` 的 `data_date` = 构建日（2026-11-29，周日），面板实际止于 11-27。
- `_manifest.json` 只有 22 条记录，其中 19 条对应 `REGISTRY`（31 条序列缺出处）；`verify` 每跑一次会把已有记录的 `written_at` / `commit` 改写为“现在”。
- `data/` 实测 6.2GB / 24,099 文件；`option_chain` 5.4GB；单个 3.77MB 日档 gzip 后 0.35MB（10.7×）。
- 典型增量：17 步 53 分钟；`crowding` 与 `breadth` 相邻两步各约 23–24 分钟。
- 前端 `mood.html` 1,723 行，其中约 1,400 行内联脚本；`vix`/`indicators` 的主题按钮监听器会累积。

### 1.2 五个根因

1. **公共层只抽象了“读”**：`core` 有缓存/日历/分位，但没有统一的写、重试、原子替换、JSON+JS、市场时钟。
2. **校验对象错位**：`verify` 校验输入序列，不校验页面产物；`governance_gate` 扫描源码文本，不运行业务行为。
3. **两套注册表**：`STEPS`（28 步）与 `REGISTRY`（50 序列）靠人工同步，漏登记不会被发现。
4. **失败语义太软**：`returncode == 0` 即成功；降级只打印一行；静默 `except` 60+ 处。
5. **前端没有共享层**：9 个页面各自复制 `esc/fmt/theme/date`，生命周期管理各写各的。

---

## 2. 变更治理（避免改坏的核心）

### 2.1 变更分类

每个提交/PR 必须标注且只属于一类：

| 类 | 含义 | 验收要求 |
|---|---|---|
| **T1** | 行为保持的重构（搬家、抽函数、换实现） | 同一输入下产物**逐值一致**；`diff_products` 0 行；不允许夹带行为修正 |
| **T2** | 有意的行为修正（日期、告警、合并、失败语义） | 差异必须被测试**显式断言**；逐项列出变更行数与原因 |
| **T3** | 数据迁移/格式变更（manifest v2、gzip、缓存合并） | 可逆；有迁移报告、校验和、回滚脚本；先 dry-run 再执行 |
| **T4** | 文档/测试/工具，无运行时影响 | 门禁绿即可；不改产物 |

**禁止**：一个提交里同时出现 T1 和 T2；T3 与代码重构同批。

### 2.2 分支、标签、提交

- W0 开始前打标签：`git tag -a baseline-2026-11-30 -m "before remediation"`。
- 长期分支：`remediation/2026-12`；每个批次一个短分支（`fix/truth`、`refactor/kernel`、`data/compress`…），批次结束合并回长期分支。
- 提交信息沿用现有风格：`fix(truth): …` / `refactor(core): …` / `chore(ci): …`，正文写 F 编号与证据。
- 每批结束打标签：`w1a-truth`、`w2-kernel`…，回滚以标签为单位。

### 2.3 证据包（每个 F 项必须附）

```
F<ID> 变更类：T1/T2/T3/T4
命令：<实际执行的命令>
退出码：<0/1/…>
基线：<snapshot id / 文件 / 行数 / 末日 / canonical sha256>
结果：<0 行差异 | 预期 N 行差异，逐项列出日期/字段/原因>
页面：<HTTP 200 / 关键文本>
回滚：<git revert / 开关 / 迁移脚本反向>
```

没有证据包的项，不算完成。

### 2.4 回滚策略（三层）

1. **代码**：每批一个标签；`git revert` 或 `git reset --hard <tag>`（数据不入库，不受影响）。
2. **运行时开关**（迁移期保留 1–2 周，稳定后删除）：
   - `STOCK_CACHE_SOURCE=legacy|stock_daily`
   - `DAG_RUNNER=legacy|v2`
   - `DAG_WORKERS=1|2`
   - `MANIFEST_VERSION=1|2`（只读兼容，写入始终 v2）
3. **数据**：
   - 小产物迁移前打包到 `data/_backup/<wave>/`；
   - 逐股缓存迁移**只新增目录**，旧目录保留 30 天；
   - 期权 gzip 是**无损**的，每个文件压缩前校验 `gunzip(sha256) == 原文件 sha256`，回滚脚本 `tools/uncompress_option_cache.py`；
   - 隔离件沿用 `data/_quarantine/`，不删除。

### 2.5 七条红线

1. 不手写/手改 `data/` 里的任何数值；迁移只能是确定性转换。
2. 不删除死源缓存；不整表覆盖历史；合并只增不减。
3. 不新增第二套采集/缓存/JSON 双写路径；新代码必须走 `core`。
4. 不静默降级：降级必须写 `meta.degraded`、页面可见、测试断言。
5. 不登记就不算产物：新增页面产物必须进 `products.py`，新增序列必须进 `REGISTRY`/`STEPS`。
6. `data/` 不入库；`data/` 下不新增代码文件。
7. 每个批次必须能在不碰数据的前提下回滚代码，或在不碰代码的前提下回滚数据。

### 2.6 批次评审与停线规则

- 每批结束先自审 diff：只含本批 F 项；无 `data/` 数值改动；无新增第二套采集/缓存路径；测试随代码；文档同步。
- **停线**：G0–G4/G7 任一红，停止下一批，先修红；不允许“先记着、后面一起修”。
- **不顺手改**：发现新问题先登记为 F38+，评估是否进本批；不在本批夹带。
- **回滚演练**：T2/T3 批次必须证明回滚可用——T3 先在样本上执行反向脚本，再全量。
- **计划变更**：本文件是活文档；批次范围变化必须改这里和 CHECKLIST，不允许只在聊天里决定。

自审五问（每个提交都要回答）：
1. 有没有新增第二套采集/缓存/JSON 双写/日期归一？
2. 失败路径是不是又静默了（`except: pass`、只打印类型、降级不记录）？
3. 有没有改动 `data/` 里的数值或产物结构？改了就标 T3 并给回滚。
4. 新增逻辑有没有一条能在“无网络、无生产数据”的 CI 里跑通的测试？
5. 如果现在必须回滚，命令是什么？试过吗？

批次开始前检查（Definition of Ready）：
- [ ] 上一批已打标签、合并、门禁绿；
- [ ] 工作树干净（`git status` 无未提交）；
- [ ] 已取当前基线快照（或确认沿用 W0 基线 + `--as-of`）；
- [ ] 已确认没有正在运行的定时刷新/构建进程；
- [ ] 本批 F 项、验收命令、回滚步骤已写进 CHECKLIST。

### 2.7 演练与冻结窗口

1. **冻结现场**：迁移/重建期间关闭 `start_site.py` 与定时任务，确认无 python 构建子进程。
2. **样本演练**：T3 先在 `data_stage/` 的子集上跑（option 30 天、stock 100 只），通过后再全量。
3. **金丝雀**：后端批次先 `--dry-run`，再单步真跑，再整链；前端批次先单页，再全站。
4. **备份**：小产物打包到 `data/_backup/<wave>/`；`_manifest.json`、`_verify_report.json` 一并备份。
5. **记录**：演练结果、命令、退出码写入 CHECKLIST 的“证据”。

---

## 3. 目标设计

### 3.1 分层

```
┌──────────────────── web/（9 个静态页 + lib/{format,theme,date,nav,chart}.js）────────────────────┐
│  只消费「产品契约」：data/*.js|json；页面启动做 required 检查                                     │
└───────────────────────────────────▲───────────────────────────────────────────────────────────────┘
                                    │ products.py 校验（字段/日期/覆盖/schema）
┌───────────────────────────────────┴───────────────────────────────────────────────────────────────┐
│ workbench/entry：plan.py（纯计划）→ runner.py（超时/并行/日志）→ scheduler.py（下一次触发）        │
│   Step(dataclass) × 27；成功 = rc==0 + 产物契约通过 + 探针前进（或显式 allow_same_date）           │
└───────────────────────────────────▲───────────────────────────────────────────────────────────────┘
                                    │ subprocess -m（隔离、断点续跑不变）
┌───────────────────────────────────┴───────────────────────────────────────────────────────────────┐
│ workbench/pipeline/*（27 个构建脚本；逐步拆成 fetch / compute / emit 三段）                        │
│   ↳ core：clock / retry / atomic_write / merge_series / write_json_js / manifest / products        │
│   ↳ throttle：线程内 + Pool 跨进程同一把锁                                                        │
└───────────────────────────────────▲───────────────────────────────────────────────────────────────┘
                                    │
                         data/（源缓存 → 派生序列 → 页面产物）
```

### 3.2 内核五原语（`workbench/core.py` + `workbench/clock.py`，不拆包，保持 48 处 import 不变）

> 落地顺序：`clock` 由 W1a-F04 先行提供最小实现（供 verify/start_site 使用）；
> 其余四原语在 W2-F14 落地，并把 27 个脚本的重复实现逐批迁入。

```python
# 1) 重试：统一退避，参数化保留各源现状
def retry(fn, *, attempts=3, base=0.5, factor=2.0, max_sleep=8.0, on_retry=None): ...

# 2) 原子写：同目录 tmp + os.replace；失败不留半截
def atomic_write_text(path: Path, text: str) -> None: ...
def atomic_write_bytes(path: Path, data: bytes) -> None: ...

# 3) 序列写入 / 只增不减合并
def write_series(path: Path, s: pd.Series, *, value_col: str | None = None) -> None: ...
def merge_series(path: Path, fresh: pd.Series) -> pd.Series: ...
    # 旧有新无的日期保留；同日新值覆盖；排序去重

# 4) JSON + JS 双写（从 factor_utils 上移；统一 allow_nan=False、逐字节一致、原子）
def write_json_js(name: str, obj: dict, var: str) -> tuple[int, int]: ...

# 5) 市场时钟（唯一 15:30 / 交易日 / lag 语义）
@dataclass(frozen=True)
class Clock:
    calendar: tuple[str, ...]
    close: tuple[int, int] = (15, 30)
    def now(self) -> datetime: ...
    def last_closed(self, now: datetime | None = None) -> date: ...
    def expected(self, lag: int = 0, now: datetime | None = None) -> date: ...
    def session(self, now: datetime | None = None) -> str: ...  # pre/open/closed/off

def clock() -> Clock: ...   # 读 _trade_calendar.csv，7 天有效；失败显式降级
```

迁移规则：
- 保留现有函数签名；`core.py` 继续 re-export 旧名，避免 48 个 import 同时改。
- `get_or_fetch` 增加 `merge=True` 默认，行为从“整表覆写”改为“合并写”；这是 **T2**，必须有“部分窗口不削历史”的回归测试。
- `throttle` 增加 Pool 初始化：
  ```python
  def make_throttle_state(): return mp.Lock(), mp.Value("d", 0.0)
  def init_worker(lock, last): global _MP_LOCK, _MP_LAST; _MP_LOCK, _MP_LAST = lock, last
  ```
  `build_breadth`/`build_crowding` 的 `Pool(..., initializer=core.init_worker, initargs=core.make_throttle_state())`。
  目标：8 进程聚合仍 ≥0.35s/请求，而不是 8/0.35s。

### 3.3 市场时钟（唯一时间语义）

替换点：
- `workbench/verify.py` 的 `cal[-1]` → `clock().last_closed()`；
- `workbench/entry/start_site.py` 的 `last_closed_trade_day` / `expected_date` → `Clock`；
- `workbench/snapshot.py:49`、`workbench/pipeline/build_futures.py:112` 的 `(15,30)` → `Clock.session()`；
- `workbench/services/option_feed.py` 的 `_in_session` → `Clock.session()`（含节假日，当前只看 weekday）。

测试（表驱动，注入固定日历与 now）：
- 交易日 14:15 → 上一交易日；16:00 → 当日；
- 周六/周日/法定假日 → 最近已收盘交易日；
- `lag=1/5/45` → 正确回退；
- 日历缓存过期（最后日期 < today-10）→ 显式 WARN，不静默当最新。

### 3.4 出处清单 v2

```json
{
  "version": 2,
  "entries": {
    "hs300": {
      "source": "sina index_zh_daily_sina sh000300",
      "collector": "workbench.pipeline.build_mood.fetch_hs300",
      "freq": "D",
      "start": "2002-01-04",
      "collected_at": "2026-11-29T23:40:12",
      "collected_commit": "037bedc0d28d",
      "verified_at": "2026-11-30T16:20:00",
      "verdict": "PASS",
      "schema": 2,
      "backfilled": false
    }
  }
}
```

规则：
- `stamp_collected()` 只在采集/写入时调用，写 `collected_at` / `collected_commit`；
- `stamp_verified()` 只在 verify 时调用，**只写** `verified_at` / `verdict` / `verified_commit`；
- 读兼容 v1（`written_at`→`collected_at`，`commit`→`collected_commit`）；写入一律 v2；
- 文件锁 + `os.replace`；`stamp_once` 从 `option_core` 下沉；
- 缺失条目一次性回填：`source` 取 `REGISTRY.source`，`collector` 取 `step` 模块，`collected_at` 取文件 mtime，`backfilled=true`，明确标注“非原始采集时间”。

验收：连续跑两次 verify，`collected_at` 不变、`verified_at` 变化；两个线程并发写 100 条无丢失。

### 3.5 产品契约（`workbench/products.py`）

```python
@dataclass(frozen=True)
class Product:
    key: str                 # "mood"
    file: str                # "mood_data.json"
    step: str                # "mood"
    required: tuple[str, ...]        # 顶层必需键
    date_of: Callable[[dict], str | None]  # 数据日期读取器
    schema: int = 1
    max_lag_days: int = 0    # 允许落后最近收盘交易日的自然日
    min_bytes: int = 64

PRODUCTS = (
    Product("mood", "mood_data.json", "mood",
            ("data_date", "composite", "panels", "order"),
            lambda d: d.get("data_date")),
    Product("index", "index_data.json", "fg",
            ("indices",), lambda d: min((v.get("date") for v in d["indices"].values()), default=None)),
    # … confirm / factor_matrix / horizon_profile / confidence / rsi_breadth /
    #    daily_report / cb_data / futures_data / option_chain / own_iv / vix_panel
)
```

`validate(key)` 检查：文件存在、JSON 可解析、必需键、日期可解析且 ≤ `last_closed + max_lag_days`、`min_bytes`、`schema`。
使用点：
1. `run_steps` 每步成功后校验该步全部产品；失败 → 该步判失败（不再只看 returncode）；
2. `tests.products` 在本地校验生产数据、在 CI 校验 fixtures；
3. 页面启动时做同类 required 检查（`futures.js:782` 已是范式）。

### 3.6 DAG 运行器（`workbench/entry/`）

```python
@dataclass(frozen=True)
class Step:
    key: str; group: str; label: str; module: str
    probe: Callable[[], str | None]
    lag: int = 0
    depends: tuple[str, ...] = ()
    audit: str | None = None
    guard: Callable[[], tuple[bool, str]] | None = None
    timeout: int = 1800
    allow_same_date: bool = False

def build_plan(steps, *, force=False, only=(), now=None) -> Plan: ...
def levels(steps) -> list[list[Step]]: ...          # 拓扑分层
def run(plan, *, workers=1, deep=False) -> RunResult: ...
```

成功判据：
```python
ok = rc == 0
ok &= products_ok(step)                 # 契约
ok &= (probe_after > probe_before) or step.allow_same_date
```
- 失败步骤的下游标记 `blocked`，不执行；
- 每步 `subprocess.run(..., timeout=step.timeout)`；Windows 超时用 `taskkill /F /T /PID` 杀进程树；
- 运行日志：`data/_runs/<YYYYMMDD-HHMMSS>.jsonl`（step/start/duration/rc/probe_before/probe_after/error_tail）+ `latest.json`；
- `--workers` 默认 1；W4 完成跨进程节流后允许 2–3；
- 保留 `--dry-run/--force/--deep/--only/--no-schedule` 语义不变；
- 迁移期 `DAG_RUNNER=legacy|v2`，先 shadow 比较 20 个场景的计划输出，再切默认。

### 3.7 逐股缓存统一（`workbench/stockcache.py`）

```
data/stock_daily/<code>.csv      date,close,amount,volume
```

- `read(code)`、`append_day(code, row)`、`fetch_range(code, start)`、`iter_codes()`；
- `snapshot.fill_one_day` 一次写四列，`build_breadth`/`build_crowding` 共用；
- 迁移脚本 `tools/migrate_stock_cache.py`：
  1. 扫描两个旧目录，按 code+date 求并集；
  2. 报告：只在一边/两边、日期范围、重复日期、冲突值、预计体积；
  3. 写入 `stock_daily`，逐文件校验 close/amount 与旧文件逐值相等；
  4. 开关 `STOCK_CACHE_SOURCE=legacy|stock_daily`，默认 legacy；
  5. 用新缓存重算 `mood_breadth.csv`、`mood_crowding.csv`，与基线逐值一致后切默认；
  6. 旧目录保留 30 天，不删除。
- 验收：两产物逐值一致；`compute` 耗时记录；磁盘不增加（旧目录暂留，30 天后回收）。

### 3.8 期权缓存压缩（无损、可逆）

- 新增 `option_core.resolve_day_cache(dir, ymd)`：优先 `.json`，其次 `.json.gz`；
- 新增 `option_core.read_json_any(path)` 与 `iter_days(dir)`；
- 迁移工具 `tools/compress_option_cache.py`：
  1. `--dry-run` 输出目录/文件数/可省字节；
  2. 逐文件：gzip → 读回 → sha256 与原文件一致 → `os.replace` → 删原文件；
  3. 写 `data/option_chain/cache/_compressed_index.json`（路径/原 sha256/压缩后 sha256）；
  4. 回滚工具 `tools/uncompress_option_cache.py` 按索引恢复；
- 读取点清单（必须全部改到）：`option_core.py` 的 `_czce/_shfe/_gfex/_sse/dce`、`eod` 读写、`eod_dates`、`build_option_chain.py` 的两处 `glob`、`verify.py` 的 `day_cache`、`repair.py` 的隔离路径。
- 验收：抽样 30 天 roundtrip 字节一致；`build_option_chain` 产物 hash 不变；`verify --keys option_*` verdict 不变；磁盘 ≤1.2GB。

### 3.9 前端共享层（`web/lib/`）

| 文件 | 内容 | 替换的目标 |
|---|---|---|
| `format.js` | `esc` / `escAttr` / `fmt` / `signed` / `pct` / `cls` / `isNum` | 12 份 `esc`、多份 `fmt/cls` |
| `theme.js` | 唯一 `applyTheme(mode)`，末尾 `document.dispatchEvent(new CustomEvent("theme:change"))` | 7 份 `applyTheme`、MutationObserver |
| `date.js` | `dayStr` / `shiftYears`（禁止 `toISOString` 参与日期串） | 5 份区间过滤 |
| `nav.js` | `NAV` 单一来源；渲染 topnav/aside；与 `PAGE_MAP` 对齐测试 | 11 处导航复制 |
| `chart.js` | `disposeAll(list)` / `onResize(list)` | 各页自写 dispose/resize |

页面改造顺序（先易后难）：`daily → vix → option → futures → cb → us → indicators → mood`。
`mood.html` 的内联脚本最后搬：先整体外移为 `web/mood.js`（内容不变、行为快照），再拆函数。
`tools/check_web.py`（stdlib 正则）作为门禁：重复函数名、`toISOString`、空 `catch`、`resize` 缺失、`no-store`。

### 3.10 关键取舍（为什么不是别的做法）

| 问题 | 没选的做法 | 本计划 | 理由 |
|---|---|---|---|
| STEPS / REGISTRY 重复 | 立即合并成一张表 | 先加交叉检查，W6 再评估合并 | 合并会同时动 DAG、verify、repair 三处，风险大于收益；先保证“漏登记必红” |
| 数据格式 | 直接上 Parquet/DuckDB | 先 gzip JSON + 统一 CSV 约定 | 零新依赖、可逆、可逐文件校验；Parquet 需要重写全部读写点 |
| 前端工程化 | React/Vite/打包 | 普通 `<script>` 共享库 | 保持“双击即用、零构建”；9 个页面不值得引入工具链 |
| DAG 调度 | 引入 Airflow/队列 | 自研 200 行 runner | 单机 28 步、子进程隔离已够；外部框架会带来部署与依赖负担 |
| 60+ 静默异常 | 一次性全部改写 | 棘轮预算（只减不增）+ 热点修复 | 一次性大 diff 无法逐项验证，容易把噪声当修复 |
| 依赖版本 | 跟着 requirements 升级 pandas 3 | 锁“实际在跑”的版本 | 本计划的目标是加固，不是升级；升级应单独立项、单独验收 |
| 逐股缓存 | 直接删旧目录 | 新目录 + 开关 + 30 天保留 | 旧缓存是重建 40 分钟的资产，必须先证明新缓存逐值一致 |

---

## 4. 批次计划

### W0 — 基线、量具、CI 加固（1 天）

**目标**：在动任何行为之前，先有“能证明改没改坏”的量具。

任务：
1. 打标签、建分支（§2.2）。
2. `tools/snapshot_products.py`：对页面产物与关键序列生成 canonical 快照：
   - JSON：递归剔除易变字段（`generated_at`、`built_at`、`meta.generated_at`、`meta.built_at`），`sort_keys=True` 后 sha256（键顺序变化不算差异）；
   - CSV：解析后按日期排序，对 `date + 数值(round 1e-9)` 生成语义 sha256；raw sha256 / 行数 / 起止日作为辅助信息；
   - 输出 `data/_snapshots/<ts>/index.json` + 每个产物的 canonical gzip（便于字段级 diff）。
3. `tools/diff_products.py`：比较两个快照，输出新增/删除/变更；变更给出行数与字段；`--allow` 白名单；`--as-of` 截断到基线末日（处理跨天自然增长）；异常退出码 1。
4. `tests/_harness.py`：统一 `check()`/`main()`/临时目录上下文；现有测试可先不动，新测试用它。
5. CI：加 `windows-latest` job（跑现有五套 + compileall）；加 `ruff check --select F,E9`（先非阻塞，W6 转阻塞）。
6. `workbench/paths.py` 支持 `WORKBENCH_DATA` 环境变量（默认仍是 `ROOT/data`；拒绝指向根目录/不存在目录），用于样本演练与测试隔离。
7. `tests/fixtures/`：最小合成数据集（3 只股票 × 120 交易日、3 条序列、3 个产品 JSON），配套 `tests/fixtures/_make.py`；产物入库，测试只读。
8. 运行基线快照两次，确认 canonical hash 稳定（易变字段被正确剔除）。

**验收**：
- `python tools/snapshot_products.py --out data/_snapshots/W0` 两次，`index.json` 除时间戳外一致；
- `WORKBENCH_DATA=data_stage python -m workbench.verify --no-network` 只读 staging，不碰生产 `data/`；
- `tests.fixtures` 可在无网络、无生产数据的目录下跑通一个最小 compute；
- 现有五套 + `compileall` 全绿；Windows job 绿；
- 基线快照已保存，作为后续所有 T1 的对照物。

**回滚**：仅新增工具/CI，无运行时影响；删除文件即可。

---

### W1a — 数据真相（3 天）

**目标**：让日期、出处、校验、修复四件事说真话；把 verify 的告警压回预算。

| F | 动作 | 验收 |
|---|---|---|
| F01 | `build_mood` 的 `data_date` 改为 `clock().last_closed()`；页面“数据至”随之正确 | 注入时钟测试：盘前/盘后/周末/假日四种；连续两次构建日期不前进但不再出现非交易日 |
| F02 | manifest v2 + `stamp_collected/stamp_verified` + 文件锁 + 原子写 | 两次 verify 后 `collected_at` 不变；并发 100 条无丢失；v1 可读 |
| F03 | 缺失出处一次性回填（实际 24 条；`backfilled=true`，`collected_at=file mtime`） | 50/50 有条目；预算中 `provenance_unknown=0`；文档披露回填口径 |
| F04 | 新增 `workbench/clock.py`（`last_closed/expected/session`）；`verify` 用它裁尾；日历过期显式 WARN | 14:15 跑 `tail_preclose=0`；周末/假日不误报 |
| F05 | `repair --dry-run` 在 `prune_quarantine`/`run_verify` 之前短路 | dry-run 前后 `data/` 所有文件 mtime 不变（临时目录测试） |
| F06 | 给 `fg` 步登记 `guard=_guard_qvix`（或删除死代码并改文档） | `build_plan` 在 guard 失败时跳过；计划行有原因 |
| F07 | `build_breadth`/`build_crowding` 补 `audit_daily_continuity` + STEPS `audit=` | 人为删 3 天 → 审计 json 有记录；硬缺口 → 探针判脏 |
| F08 | `build_mood` 有效面板 < `min_metrics` 时不发布（保留上一版，非 0 退出） | 3 面板夹具 → 不写 `mood_data.json`；退出码非 0 |
| F09 | `build_cb` 长历史异常时保留上一版 `long` 段并写 `degraded` | mock 抛异常 → 页面长历史仍在，`meta.degraded` 含“长历史” |
| F10 | zz2000 缓存改 TTL + 尾部合并，`--force` 生效 | 过期缓存 + mock 新数据 → 序列推进；`--force` 重抓 |
| F11 | `get_or_fetch` 默认合并写（T2） | 源只回最近 30 天 → 旧历史不丢；同日修正值覆盖 |
| F12 | `products.py` + `tests.products` + `run_steps` 接入 | 故意改坏 `data_date`/删键 → 契约失败；15 个页面产物全登记 |

建议内部顺序：**F04（时钟）→ F01（日期）→ F02（manifest）→ F03（回填）→ F05/F06 → F07/F08/F09/F10/F11 → F12（契约最后接）**。
先做时钟是因为 F01/F04/F12 都依赖它；契约放最后是为了用前面修好的行为做断言基线。

W1a 结束额外动作：
- 重新生成受影响产物（`mood`、`cb`、`breadth`、`crowding`、`confirm`），记录前后差异；
- 跑 `verify --no-network`，确认 WARN 分类落入预算；
- 更新 `DATA_REPAIR_SPEC`/`VERIFY_REPAIR_DESIGN` 中与实现不一致的表述。

**回滚**：按 F 项独立提交；F01/F11 可用开关回退（`MOOD_DATA_DATE=product|today`、`GET_OR_FETCH_MERGE=0`），稳定后删除。

---

### W1b — 用户可见缺陷（1.5 天）

| F | 动作 | 验收 |
|---|---|---|
| F24 | `serve.py` 的 `allow_reuse_address` 与 `start_site` 一致（非 Windows 才开） | Windows 启动两个实例 → 第二个报端口占用 |
| F27 | `vix/indicators` 主题按钮改 `onclick` 或移到只绑定一次；`indicators` 的 resize 只绑一次 | 主题切换 10 次，监听器数量恒定；图表不叠加 |
| F28 | `indicators` 的 `charts=[]` 前 `dispose`；`daily.js` 补 resize；统一 `disposeAll` | 切 5 次指数无残留实例；窗口缩放画布跟随 |
| F29 | `option.js` 轮询加 `AbortController` + 12s 超时 + `visibilityState` 门控；`daily.js` 用 token 防 loading 死锁 | 断网/隐藏标签页不堆积请求；日期切换不卡死 |

验收补充：`tests.smoke` 全绿；9 个页面手工清单（打开、主题、缩放、切换栏目）无控制台报错。

**回滚**：单文件改动，`git revert` 即可。

---

### W2 — 内核五原语与结构收敛（4 天）

| F | 动作 | 验收 |
|---|---|---|
| F14 | 新增 `retry/atomic_write/write_json_js/merge_series`；`clock` 收口（W1a 已最小落地）；`core.py` re-export；`get_or_fetch` 改用 `merge_series` + 原子写 | 单元测试：重试次数/退避、原子写失败不留半截、合并语义、时钟表驱动；W1a 的合并测试仍绿 |
| F16 | 静默异常棘轮：`tests/error_budget.py` 记录每文件数量，新增即失败；per-stock 循环统计失败数并输出 | 预算不增；`build_breadth` 读取失败数在日志可见 |
| F15 | L3 分派改为统一 `fetch_day(date)` 接口；保留旧分支一个版本 | 旧/新 L3 在 10 个样本日结果一致；新增序列不再改 verify |
| F18 | `write_series` + `date` 列约定；`mood_turnover_rate.csv` 迁移；产品 JSON 加 `schema_version` | 所有注册 CSV 首列为 `date`（白名单外 0 例外）；旧文件可读 |
| F20 | `warnings.filterwarnings` 移出 import；`FORCE_REFRESH/TODAY` 改函数（常量保留兼容）；`get_feed()` 加锁 | 导入 `workbench.core` 不再改全局 warnings；测试可注入时钟 |
| F13 | 不合并注册表，先加交叉检查：每个 STEPS 步至少一个 REGISTRY 或 Product；每个 Product 有 step | 新增未登记产物 → 门禁红 |
| F22 | `tests/_harness.py` 迁移 3 个测试文件 | 行为不变，7 份 harness 降到 4 份 |
| F23 | `pyproject.toml` 的 ruff 配置；公共 API 补类型注解 | `ruff check` 0；新函数 100% 注解 |

迁移试点（T1）：`build_breadth`、`build_crowding`、`build_etf_ratio` 改用新原语。
验收：三个脚本的产物与 W0 基线逐值一致（`diff_products` 0 行）；代码行数下降；没有新增 `time.sleep` 重试循环。

建议内部顺序：**F14（原语）→ F16（异常棘轮）→ 三个试点迁移 → F15（L3）→ F18（序列化）→ F20（全局状态）→ F13（交叉检查）→ F22（harness）→ F23（lint/类型）**。
原语先落地，试点才有东西可迁；试点通过后再动 verify 的 L3，风险最小。

**回滚**：`core.py` 只增不改旧签名；试点脚本按提交回退。

---

### W3 — 数据成本（3 天）

**F17 逐股缓存合并**：
- 迁移报告：5580 只，冲突数、覆盖日期、预计体积；
- `stock_daily` 写入 + 逐值校验；
- 开关切默认；`mood_breadth.csv`/`mood_crowding.csv` 与基线逐值一致；
- 超额完成项：`fill_one_day` 一次写四列，两个脚本共用。

**F19 期权压缩**：
- 先 30 天样本 roundtrip；
- 全量压缩（czce/shfe/gfex/eod），保留索引与回滚工具；
- 读取点全部改 `resolve/read_json_any/iter_days`；
- `build_option_chain` 产物 hash 不变；`verify --keys option_*` verdict 不变。

**验收**：
- `data/` ≤1.5GB；旧逐股目录仍在（30 天保留）；
- 回归：五套门禁 + `verify` + `smoke`；
- 记录压缩前后各目录字节数，写入 `docs/DATA_LAYOUT.md`（改为“运行 `tools/data_stats.py` 查看”）。

**Go/No-Go**：
- 逐股迁移报告出现任何“同日冲突值” → **停止**，先查清口径，不进入写入阶段；
- 期权 30 天样本 roundtrip 不是 100% → **停止**，不执行全量压缩。

**回滚**：`STOCK_CACHE_SOURCE=legacy`；`tools/uncompress_option_cache.py` 按索引恢复。

---

### W4 — DAG 运行器、超时、并行（3 天）

- 抽出 `plan.py`/`runner.py`/`scheduler.py`；`Step` dataclass；`STEPS` 改元组。
- 计划 shadow：同一数据下 old/new 计划对 20 个场景（fresh/stale/force/only/attempts/audit gap/guard/upstream）逐项比较。
- runner：超时杀进程树；失败下游 `blocked`；run log JSONL；成功判据 = rc + 契约 + 探针。
- 调度：算 next_fire 代替 20s 轮询；持久化 last_slot，重启不重复。
- 跨进程节流（F26）：`mp.Lock + Value` 注入 Pool；速率测试。
- 并行：`--workers=2`，按 `levels()` 执行；两次运行产物一致。

**验收**：
- 20 个计划场景 0 差异；
- 超时步骤 60s 内被杀、日志有 `timeout`；
- 并行运行 2 次，产物 hash 一致；聚合请求速率 ≥0.35s/请求（测量 20 个请求的总时长）；
- 53 分钟的典型刷新降到 ≤35 分钟（或给出未达标的瓶颈数据）。

**Go/No-Go**：`workers=2` 只有在“速率测试通过 + 两次产物一致 + 无步骤互相踩缓存文件”三条同时满足时才设为默认，否则默认 1，只保留能力。

**回滚**：`DAG_RUNNER=legacy`、`DAG_WORKERS=1`。

---

### W5 — 前端共享层与加载性能（3 天）

- 建 `web/lib/{format,theme,date,nav,chart}.js`；
- 按 `daily → vix → option → futures → cb → us → indicators → mood` 迁移；
- `mood.html` 内联脚本整体外移为 `web/mood.js`（先原样搬，不拆函数）；
- 首页摘要：构建时额外产 `data/home_summary.js`（6 个标量），首页只加载它；
- `server.py` 的静态资源改 `Cache-Control: no-cache`（保留 Last-Modified/304），`/api/*` 保持 `no-store`；
- `tools/check_web.py` 接入 CI。

**验收**：
- `check_web.py` 0 违规：重复 helper 0、`toISOString` 0、空 `catch` 0、`resize` 缺失 0；
- 首页载荷 ≤1.5MB（实测文件大小之和）；mood 页不增加；
- 9 页手工清单通过；`tests.smoke` 全绿；
- 主题切换 10 次、切指数 5 次、窗口缩放三次，无卡死/无残留实例。

**回滚**：页面逐个提交；每个页面可单独 revert；`mood.js` 外移与原内联内容做 diff。

---

### W6 — 工程化、文档、数据卫生（2 天）

| F | 动作 |
|---|---|
| F33 | `requirements.txt` 锁实际版本（Python 3.12 / pandas 2.3.0 / numpy 2.4.2 / akshare 1.20.65 …）；`tools/env_report.py`；CI 用 3.12 |
| F34 | CI 双 OS；`ruff` 转阻塞；新增 `tests.products`/`tests.offline_pipeline`/`tools/check_web.py`；`pip check` |
| F35 | README 压到入口级（≤300 行）；详表进 `docs/`；`docs/README.md` 索引；`CHANGELOG.md`；数据规模改为工具输出 |
| F36 | `data/_review/` 移入 `research/_archive/` 或删除；门禁加“data/ 下无 .py” |
| F37 | `pyproject.toml`（project + ruff + 可选 editable install） |
| F21 | 可选：拆 `build_cb.main`、`build_turning.build`；`build_mood` 只做“装配”，`calc_*` 移入 `mood_panels.py`（T1，快照验收） |

**验收**：双 OS CI 绿；`ruff` 0；文档数字与 `tools/data_stats.py` 一致；README ≤300 行；门禁新增项有负面对照。

---

## 5. 质量体系

### 5.1 测试金字塔

| 层 | 内容 | 运行时机 | 依赖 |
|---|---|---|---|
| L0 静态 | `compileall`、`ruff`、`governance_gate`、`check_web` | 每次提交/CI | 无 |
| L1 单元 | clock、retry、merge、atomic、manifest、pct/audit | 每次提交/CI | 无 |
| L2 契约 | `products`、CSV schema、页面脚本引用 | CI + 本地 | fixtures |
| L3 集成 | `tests.offline_pipeline`（fixtures 上跑 compute）、单步 DAG、smoke 服务器 | CI（部分）/本地 | fixtures/data |
| L4 数据漂移 | `verify` L1/L2/L3 抽样、告警预算 | 本地每日 | 真实数据 |
| L5 手工 | 9 页、主题、缩放、回放、日期切换 | 每个前端批次 | 浏览器 |

### 5.2 门禁清单

| 门 | 命令 | 阻塞 |
|---|---|---|
| G0 | `python -m compileall -q workbench tests tools` + `python -c "import workbench.core, workbench.verify, workbench.repair, workbench.entry.start_site"` | 是 |
| G1 | 现有五套：`tests.governance_gate/verify_repair/turnover_gate/data_governance/option_governance` | 是 |
| G2 | `python -m tests.products`（新） | 是 |
| G3 | `python -m tests.offline_pipeline`（新） | 是 |
| G4 | `python -m tests.error_budget`（新） | 是 |
| G5 | `python -m tests.warn_budget`（新，本地数据） | 本地 |
| G6 | `python -m workbench.verify --no-network` | 本地 |
| G7 | `python tools/check_web.py` | 是 |
| G8 | `python -m tests.smoke`（本地，需 data） | 本地 |
| G9 | `python -m pip check` + `tools/env_report.py` | 是 |

> G2/G3/G4 在 CI 用 `tests/fixtures/` 运行（无生产数据）；本地默认校验生产数据，
> 生产数据缺失时才回退 fixtures，并在输出首行标注模式。

### 5.3 告警预算（防“狼来了”）

`tests/warn_budget.py` 读取 `_verify_report.json`，按原因分类计数，超过预算即失败：

| 分类 | 现状 | W1a 后预算 | 说明 |
|---|---|---|---|
| `provenance` | 31 | 0 | 回填后不再出现 |
| `tail`（普通尾部） | 35（收盘前误报） | 8 | 收盘钟修复后误报归零；仍允许当日源未发布 |
| `dead`（死源尾部） | 4 | 4 | QVIX 死源，固定 |
| `sparse`（稀疏源） | 1 | 1 | bond_idx 源稀疏 |
| `registered`（已登记短缺口/插值） | 6 | 6 | below_net/QVix 等已登记 |
| `known`（内部空值/样本过短） | 2 | 2 | 已知 WARN |
| 其他硬缺口 | 0 | 0 | 出现即失败 |

预算只允许“持平或下降”；要放宽必须改本表并说明理由。`tail` 预算包含“当日源尚未发布”的正常情况，
但收盘前误报必须为 0（由 `tests.clock_check` 的表驱动用例守住）。

### 5.4 数据不变量（每次构建后校验）

1. 行数不减少（append-only 序列）；
2. 末日不倒退；
3. 起始日不后移（除非登记了口径变更）；
4. 无重复日期；
5. 主列在 `REGISTRY.range` 内；
6. T1 变更：canonical hash 必须与基线一致；
7. T2 变更：差异必须与测试断言完全一致（逐日期/字段）。

**基线漂移处理**：修复周期跨天，`data/` 会自然增长。T1 验收以“同一输入缓存、同一 `--as-of` 截断”为准：
- `diff_products.py --as-of <baseline_end>` 只比较基线末日及之前的数据；
- 跨天新增行不计入 T1 差异，但必须在报告中单列“数据自然增长 N 行”；
- 需要完全冻结时，暂停 16:10/18:10/21:10 的定时刷新，只手动跑当前批次相关步骤。

### 5.5 页面验收清单（每批前端改动）

- [ ] 9 个页面 HTTP 200，控制台无 error；
- [ ] 主题切换 10 次：监听器数量不增、图表不叠加；
- [ ] 指数/品种切换 5 次：`echarts.getInstanceByDom` 无残留；
- [ ] 窗口缩放三次：所有图表跟随；
- [ ] mood 历史回放：日期框、前后键、悬停、退出；
- [ ] daily 日期切换：加载态、失败态、超时可恢复；
- [ ] option/us：断网 10s 后恢复，不堆请求；
- [ ] 首页摘要数字与数据文件一致。

### 5.6 风险登记

| # | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | manifest v2 迁移丢条目 | 中 | 高 | 先备份；v1 只读兼容；双跑比对 |
| R2 | 逐股缓存合并错位/丢值 | 中 | 高 | 只新增目录；逐值校验；开关回退；旧目录保留 30 天 |
| R3 | gzip 迁移破坏历史 | 低 | 高 | 逐文件 roundtrip sha256；索引；回滚脚本；先 30 天样本 |
| R4 | core 行为变化影响 27 脚本 | 中 | 高 | 只增接口；3 个试点；T1 快照；分批 |
| R5 | Windows 原子替换/文件锁 | 中 | 中 | 同目录 tmp；重试；Windows CI 单测 |
| R6 | 时间语义改动导致重复/漏更新 | 中 | 高 | 注入时钟表驱动；shadow 计划比较 |
| R7 | 前端大文件外移引入白屏 | 中 | 中 | 原样搬；逐页提交；smoke + 手工 |
| R8 | 计划过大、中途停顿 | 高 | 中 | MVP 6 天；每批独立可交付；标签回滚 |

### 5.7 DoD 模板（每个 F 项）

```
[ ] 变更类已标注（T1/T2/T3/T4）
[ ] 设计说明（新增公共 API/迁移时）
[ ] 单元/契约/快照测试
[ ] 门禁全绿（列出命令与退出码）
[ ] dry-run / 单步金丝雀已跑（后端）
[ ] 页面检查 / smoke 已跑（前端或产物变更）
[ ] 文档同步（DATA_LAYOUT/DESIGN/README）
[ ] 证据包（§2.3）
[ ] 回滚步骤已验证（T2/T3 必须实际演练一次）
[ ] diff 仅含本 F 项，无夹带
```

---

## 6. 追踪矩阵（F01–F37）

> 每个 F 项必须有：批次、验收、证据包。执行时在 [CHECKLIST](remediation/CHECKLIST.md) 勾选。

| ID | 发现（简） | 批次 | 验证 |
|---|---|---|---|
| F01 | mood `data_date` 用构建日 | W1a | 时钟表驱动 + 产品契约 |
| F02 | verify 覆盖 manifest `written_at/commit` | W1a | 两次 verify 对比 |
| F03 | 19/50 序列有出处（31 缺，实际回填 24） | W1a | 预算 `provenance_unknown=0` |
| F04 | verify 收盘前尾部误报 | W1a | 14:15/16:00/周末用例 |
| F05 | repair `--dry-run` 有写入 | W1a | dry-run 前后 mtime |
| F06 | `_guard_qvix` 死代码 | W1a | 计划行含 guard 原因 |
| F07 | 日频审计只覆盖 4 步 | W1a | breadth/crowding 审计 json |
| F08 | 综合分无 min_metrics 断言 | W1a | 3 面板夹具不发布 |
| F09 | build_cb 长历史异常写空 | W1a | mock 异常保留旧段 |
| F10 | zz2000 缓存永久冻结 | W1a | 过期缓存 + mock 推进 |
| F11 | `get_or_fetch` 整表覆写 | W1a | 部分窗口不削历史 |
| F12 | 页面产物无契约 | W1a | `tests.products`（14 产物） |
| F13 | STEPS/REGISTRY 双注册表 | W2 | 交叉检查门禁 |
| F14 | core 缺五原语 | W2 | 单测 + 3 脚本迁移 |
| F15 | L3 按 key 硬编码 | W2 | 旧/新 10 样本一致 |
| F16 | 静默异常 60+ | W2 | 棘轮预算 + 日志 |
| F17 | 逐股缓存双份 | W3 | 两产物逐值一致 |
| F18 | CSV 约定不一/无 schema | W2 | 首列 `date` 白名单 0 例外 |
| F19 | 期权缓存 5.4GB | W3 | roundtrip + 产物 hash |
| F20 | 全局单例/import 期状态 | W2 | 导入不改 warnings；锁测试 |
| F21 | god modules/functions | W6 | T1 快照 |
| F22 | 测试 harness 重复 | W2 | 3 文件迁移 |
| F23 | 类型/格式 | W2 | ruff 0；新函数注解 |
| F24 | serve.py Windows 复用端口 | W1b | 双实例测试 |
| F25 | DAG 串行/只看 rc/无超时 | W4 | 20 场景计划等价 + 超时 |
| F26 | 跨进程节流失效 | W4 | 20 请求总时长 |
| F27 | vix/indicators 监听器累积 | W1b | 切换 10 次计数 |
| F28 | charts 未 dispose/daily 无 resize | W1b | 实例残留/缩放 |
| F29 | option 轮询无超时；daily 死锁 | W1b | 断网/隐藏/切换 |
| F30 | esc 属性位/toISOString/NaN | W5 | `check_web` + 单测 |
| F31 | no-store + 首屏 9.38MB | W5 | 响应头 + 载荷 |
| F32 | 12 份 esc/35 组同名 | W5 | `check_web` 0 |
| F33 | 环境三版本 | W6 | `env_report` + CI |
| F34 | CI 缺 Windows/JS/lint | W6 | 双 OS job |
| F35 | 文档数字过期 | W6 | 数字来自工具 |
| F36 | data/_review 代码污染 | W6 | 门禁“data 无 .py” |
| F37 | 无 pyproject/打包 | W6 | `pyproject.toml` + ruff |

---

## 7. 时间表

| 周 | 批次 | 里程碑 |
|---|---|---|
| 第 1 周 | W0 + W1a 前半 | `w0-baseline` 标签；F01/F04/F02 完成 |
| 第 2 周 | W1a 收尾 + W1b | `w1a-truth` 标签；verify 告警入预算；`w1b-ux` |
| 第 3 周 | W2 | core 原语单测绿；三个试点脚本逐值一致 |
| 第 4 周 | W2 收尾 + W3 前半 | `w2-kernel`；数据迁移 dry-run |
| 第 5 周 | W3 收尾 + W4 | `w3-data`；磁盘 ≤1.5GB；DAG shadow 比较 |
| 第 6 周 | W5 + W6 | `w5-web`、`w6-eng`；双 OS CI 绿；文档收口 |

按每天 4–5 小时有效投入估算，总计约 24–29 个工作日（约 6 周）；若全职投入约 4.5 周。若只有 7–8 天，做 MVP（W0+W1a+W1b）。

---

## 8. 第一批 48 小时行动清单

1. **冻结现场**：关闭 `start_site.py` / 定时任务；确认无 python 构建进程；`git status` 干净。
2. **建分支与标签**：
   ```powershell
   git tag -a baseline-2026-11-30 -m "before remediation"
   git checkout -b remediation/2026-12
   ```
3. **先做量具**：`tools/snapshot_products.py`、`tools/diff_products.py`、`tests/_harness.py`、`workbench/paths.py` 的 `WORKBENCH_DATA` 开关。
4. **取基线**：`python tools/snapshot_products.py --out data/_snapshots/W0`，连跑两次确认稳定。
5. **F01**：改 `build_mood` 的 `data_date`，加时钟测试；重算 mood，页面显示 11-27。
6. **F04**：`verify` 用 `last_closed`；在 14:15 前后各跑一次，记录 `tail` 计数从 35 → 0。
7. **F02**：manifest v2 + 双章；连续两次 verify，diff `collected_at`。
8. **F05**：dry-run 短路；mtime 前后对比。
9. **跑全套**：五套 + `verify` + `smoke`，把证据写入 CHECKLIST。
10. **打标签**：`w1a-truth-part1`。

---

## 9. 附录：常用命令

```powershell
# 基线 / 差异
python tools/snapshot_products.py --out data/_snapshots/W0
python tools/diff_products.py data/_snapshots/W0 data/_snapshots/W1

# 现有门禁
python -m compileall -q workbench tests tools
python -m tests.governance_gate
python -m tests.verify_repair
python -m tests.turnover_gate
python -m tests.data_governance
python -m tests.option_governance
python -m workbench.verify --no-network

# 新增门禁（W1/W2 起）
python -m tests.products
python -m tests.offline_pipeline
python -m tests.error_budget
python -m tests.warn_budget
python tools/check_web.py

# 页面冒烟（需 data）
python -m tests.smoke

# 数据统计（文档数字来源）
python tools/data_stats.py
```
