# W2 设计：研究可复现数据快照

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [W1 诚信](RESEARCH_INTEGRITY.md)
> 状态：已实现（内容寻址快照 + replay；真实数据验证 115KB/次）

## 1. 问题

研究跑批复现目前只靠两个 hash：

- `spec_sha1`：口径身份；
- `data_sha1 = panel.hash()`：**对齐后 panel** 的 sha1。

但 `data_sha1` 有三个问题：

1. **只覆盖 panel，不覆盖 benchmark**。runner 的前瞻收益来自
   `universe.load_benchmark(...)`；基准序列变了，`data_sha1` 不变，结果会变。
2. **没有原始副本**。`data/` 是可变缓存；源站修订、合并、重抓都会改变历史。
   今天的 `data_sha1` 只能证明“当时输入不同”，不能证明“当时输入是什么”。
3. **旧 audit 无快照**。`data/research/runs/` 存 manifest/results/report，不存
   panel；6 个月后无法重放出同一份 `odds_audit`。

结论：**没有快照的 `verified` 是不可复核的**。W2 的目标是让每个新跑批都带一份
内容寻址、可校验、可重放的输入快照，成本控制在每次 <2MB。

## 2. 目标与非目标

### 目标

- confirmatory 跑批**强制**生成快照；没有快照不允许发布 `verified`；
- 快照包含 panel + benchmark + 日历 + as_of；hash 覆盖全部；
- 同一输入重复跑批**不重复写**（内容寻址去重）；
- 提供 `replay`：只凭 audit + snapshot 重跑，结果与 archive 的 `results` 一致
  （同一 git commit / Python 版本）；
- 快照损坏/篡改可检测，加载失败即中止；
- 旧 audit 不迁移、不伪造；标记 `snapshot: null`。

### 非目标

- 不把整个 `data/` 打包（太大）；
- 不存 ffill 前的原始杂乱序列（存**对齐后**的 panel 即可复现研究）；
- 不保证跨代码版本的逐字节一致（统计实现变了就只能是数值容差）；
- 不引入 parquet/pyarrow 依赖（用 gzip CSV）。

## 3. 不变量

1. 快照只读、内容寻址；目录名 = sha256。
2. 快照包含 `as_of`，加载后所有序列 <= as_of。
3. 同一 sha256 对应唯一字节内容；重复 capture 直接复用。
4. 快照写入原子：临时目录 + rename；失败不留下半份。
5. audit 的 `snapshot.sha256` 必须能在本地重新校验通过，否则 replay 拒绝。

## 4. 存储布局

```text
data/research/snapshots/
├─ _index.json                     # 可选索引（sha → 摘要），可重建
├─ <sha256>/
│  ├─ panel.csv.gz                 # 对齐后的 date × key
│  ├─ benchmark.csv.gz             # date,close（基准）
│  ├─ calendar.txt                 # 每行一个 ISO 日期（对齐日历）
│  └─ manifest.json
```

`manifest.json`：

```json
{
  "_schema": 1,
  "sha256": "9f2c…",
  "panel_sha1": "7250547e…",
  "benchmark_sha1": "3a1b…",
  "as_of": "2026-12-09",
  "benchmark": "hs300",
  "keys": ["below_net_ratio", "erp", "..."],
  "rows": 2899,
  "cols": 6,
  "dtypes": {"date": "datetime64[ns]", "below_net_ratio": "float64"},
  "created_at": "2026-12-10T09:30:00+08:00",
  "producer": {"git_sha": "029432c", "python": "3.12.7"},
  "specs": ["odds_2026Q4"],
  "source": "Panel.load + align + benchmark"
}
```

选择 CSV 而不是 parquet 的理由：不新增依赖；6 条 × 2900 行 gzip 约 300–600KB；
可读、可用 pandas 直接读、diff 友好。

## 5. 规范化与哈希

### 5.1 规范化文本

- 列按 key 字典序；索引列名 `date`，格式 `YYYY-MM-DD`；
- 浮点用 `repr(float)`（Python 最短往返表示，17 位有效）写盘；
- `NaN` 写空串；行尾 `\n`，无 BOM，UTF-8；
- panel 文本 = 表头 + 行；benchmark 文本 = `date,close`；calendar 文本 = 日期行；
- `sha256 = sha256(panel_text + "\0" + benchmark_text + "\0" + calendar_text + "\0" + as_of)`。

### 5.2 gzip 确定性

Python `gzip.open(..., "wt")` 会写入 mtime 与文件名；改用：

```python
with open(path, "wb") as raw:
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as gz:
        gz.write(text.encode("utf-8"))
```

同一文本 → 同一 gz 字节，便于校验与去重。

### 5.3 去重

```python
def capture(panel, bench, as_of, keys, benchmark, specs) -> Ref:
    text = canonical(panel, bench, keys)      # 不写盘
    sha = sha256(text)
    d = ROOT / sha
    if d.exists():
        verify_manifest(d)                    # 失败则报错，不静默复用
        return Ref(sha, d)
    tmp = ROOT / f".tmp-{uuid4().hex}"
    write_files(tmp, text)
    os.replace(tmp, d)                        # 同一卷内原子
    return Ref(sha, d)
```

## 6. 与 runner 集成

### 6.1 跑批前 capture

```python
panel = Panel.load(spec.series, as_of=spec.as_of)
hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
cal = pd.DatetimeIndex(hs.index)
panel = panel.align(cal)
ref = snapshot.capture(panel, hs, spec.as_of, spec.series, spec.benchmark, [spec.name])
```

- confirmatory：capture 失败 → 中止，不写 audit；
- exploratory：可 `--no-snapshot`，但 audit 标 `snapshot:null` 且不可 `verified`；
- manifest 增 `snapshot_sha256`；audit meta 增
  `"snapshot": {"sha256": "...", "as_of": "..."}`。

### 6.2 从快照回放

```bash
python -m workbench.research.replay \
  --audit data/research/audits/odds_2026Q4/20261210T013000Z__64e8519a7c53.json \
  --out /tmp/replay
```

流程：

1. 读 audit 的 `meta.spec_registry_sha1`/spec 路径与 `snapshot.sha256`；
2. 校验快照；
3. 用快照 panel/benchmark 替代 `Panel.load`；
4. 调 `runner.run(spec, write=False, artifacts=False, trial_log=False, snapshot=ref)`；
5. 比较 `results` 的 `key/h/effect_pp/q/status`（浮点容差 1e-9）与 audit 归档；
6. 输出 `replay.json`：`{match: true/false, git_sha_match, deltas}`。

- `git_sha` 不同：默认只做数值容差比较，并标 `code_changed=true`；不宣称逐字节。
- 同一 commit：要求逐字段一致（浮点用 repr 比较）。

## 7. 生命周期与清理

- 默认**只增不删**；快照是审计证据，不是缓存。
- `python -m workbench.research.snapshot --gc --keep-last 200` 可选：
  - 只删没有 audit 引用的快照；
  - 保留 `_index.json` 记录；
  - 打印删除清单，`--apply` 才执行。
- 存储分级：B（重建昂贵/审计证据），建议保留全部；单次 0.3–2MB。
- `_index.json` 可重建：扫描目录 + manifest，不参与校验。

## 8. 失败模式

| 场景 | 行为 |
|---|---|
| sha 目录已存在但 manifest 损坏 | 报错，不复用、不覆盖；人工处理 |
| 写盘失败/磁盘满 | 中止跑批，临时目录清理 |
| 加载时 hash 不匹配 | 拒绝 replay，指出 manifest vs 实际 |
| 快照缺 benchmark/calendar | 拒绝，视为损坏 |
| 旧 audit 无 snapshot | replay 明确 `unsupported`，不假装成功 |
| 同一 as_of 不同 keys | sha 不同，各自快照（不去重错） |

## 9. 测试清单（`tests/research_snapshot.py`）

1. 合成 panel + benchmark → capture → load，frame 等价（含 NaN/顺序）；
2. 同输入 capture 两次 → 同 sha、目录只有一个、文件字节一致；
3. 改一个值 → sha 变；
4. 篡改 `panel.csv.gz` → load 报 hash 错；
5. gzip 确定性：两次写盘字节一致（mtime=0）；
6. `as_of` 截断：构造未来行，capture 后 load 不含未来；
7. 缺 benchmark 的 manifest → 拒绝；
8. 目录路径非法（`../`、非 64 hex）→ 拒绝；
9. replay：小合成 spec 跑一次 → 从快照 replay → results 字段一致；
10. `--no-snapshot` 的 exploratory audit → `snapshot:null` 且 `verified=0`；
11. gc：无引用快照可删，有引用不删；`--dry-run` 不删。

全部临时目录、零网络。

## 10. 验收

```bash
python -m tests.research_snapshot
python -m workbench.research.runner --spec specs/odds_2026Q4.json --no-write --no-artifacts
# 产出 audit 后：
python -m workbench.research.replay --audit data/research/audits/odds_2026Q4/<file>.json
```

通过标准：新 audit 带 `snapshot.sha256`；`replay` 在同一 commit 下 `match=true`；
快照大小 <2MB/次；现有 audit 无变化。

## 11. 迁移与风险

- 旧 audit：`snapshot:null`；不补造；`replay` 对旧 audit 返回 `unsupported`。
- 代码版本变化：replay 标 `code_changed=true`，只做数值容差比较；不宣称可复现
  统计实现变更。
- 浮点格式：固定 `repr` 与 6 位显示分离；显示仍用 6 位，快照用 repr。
- 存储：CSV 比 parquet 大 2–3 倍，但无依赖、可读；若未来 >5GB 再评估 parquet。
