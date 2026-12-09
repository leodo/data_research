# 模块化首次引导与共享数据复用设计（2026-12-09）

## 目标

新用户从 GitHub clone 后，不再全站一刀切拉取数据，而是**按模块/功能/页面**自主选择建立哪些：
- 数据量大（默认阈值 500MB）才弹 consent，展示真实数据评估，用户确认后才拉取；
- 数据量小则静默建立，不打扰；
- 用户可"暂不建立"，只留一个引导入口，随时可建；
- 一旦建立，自动纳入每日增量维护。

## 决策记录

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 页面形态 | 独立新页面 `sector.html` | 与"该页面"语义一致，独立 URL |
| 触发机制 | localhost 受控 POST 接口 | 真正"点击即拉取"，且不破坏静态站定位 |
| 首次范围 | 全量历史 | 页面要有回看深度 |
| 引导粒度 | 模块级、阈值触发 | 用户明确要求：只有大数据模块才引导 |

## 共享数据复用（硬约定）

用户 2026-12-09 明确要求：后续所有页面设计必须考虑数据共享场景，避免重复请求/重复维护/数据不一致。

本功能的实现严格遵守：

1. **唯一生产者**：逐股行情只有 `workbench/stockcache.py` 统一层（`stock_daily/` 四列），
   `breadth_prices/` 与 `crowding_amounts/` 是 legacy/dual 副源。
2. **消费者只读**：`build_sector_crowding.py` 只通过 `stockcache.read()` 读，
   不自己抓、不写任何 `mood_*.csv`、不碰共享目录。
3. **依赖声明**：sector step 在 `STEPS` 中 `depends=("crowding",)`；共享 asset 变更由
   `scheduler` + probe 自动触发重算，不各自拉取。
4. **边际量评估**：consent 卡片只报真正缺失的数据（本地已有的共享缓存不计入），
   避免已有其他模块的用户被 330MB 吓退。
5. **一次抓取**：`build_sector_module.py` 复用 `build_crowding.get_universe/fetch_all`，
   不自建第二套采集或节流代码。

## 数据流

```
stock_daily (共享层，唯一生产者)
   ├── mood / breadth / crowding (既有消费者)
   └── sector  (新消费者，只读)
         ├── build_sector_cons.ensure()   行业映射（独立共享 asset）
         ├── build_sector_crowding.build() 三因子派生
         └── write_json_js → sector_crowding.json/.js
```

## 模块清单（声明式）

`workbench/pipeline/build_module_catalog.py` 的 `MODULES` 是唯一注册表。新增模块 = 加一行：

```python
dict(id=..., page=..., title=..., artifact=..., assets=[...],
     build_step=..., threshold_mb=500, desc=...)
```

`ASSETS` 声明每个共享 asset 的体积与存在判定。清单输出 `data/module_catalog.json`，
前端 `web/lib/module_gate.js` 读取后按当前页面名匹配。

## 服务端受控接口

- `POST /api/module/build  {id}` —— 启动后台构建（白名单 id，单任务锁）
- `GET  /api/module/status?id=...` —— 轮询进度

安全约束（由 `tests.security_http` / `tests.security_api` 覆盖）：
- 仅 localhost（`SiteHandler._host_ok`）
- Origin 同源白名单（仅回显 localhost/127.0.0.1/::1）
- 模块 id 白名单，拒绝任意 id
- 单任务锁，拒绝并发构建
- 500 不回异常文本，带 request_id
- 错误/进度写 `data/module_build_status.json`（运行时产物，不入库）

## 板块浓度口径

三因子（当日全市场横截面百分位，越高越"韭菜"）：
1. `chase20` = 20 日收益
2. `amt_spike` = 20 日均额 / 120 日均额
3. `amt_rank` = 个股成交额在所属行业内的百分位

个股分 = 三者等权平均；行业分 = 行业内个股分均值；行业分位 = 当日 31 行业横截面排名。

**边界**：这是**行为代理**，不是真实散户持股比例（账户级数据不可得）。不复权价的
除权跳空污染约 0.47% 观测（抽样 62.8 万条），看板可接受、回测需复权。无资金流/龙虎榜
历史（接口不可用），无历史成分（当前截面映射）。因此页面明示"仅供描述盘面，不作预测信号"。

## 已知局限 / 未做

- 历史成分映射：当前 `index_stock_cons` 只给当前成分，点时回测需历史成分（未做）。
- 复权价：未接入；若未来要严谨回测，需补逐股复权（约 6000 次请求、近 1GB）。
- 资金流因子 `elg_net_20`：东财历史接口超时/限流，同花顺只有当日截面，放弃。
- 构建进度目前是粗粒度（10%/35%/100%），逐股抓取的细粒度进度未透传到前端。

## 验证

- `python -m tests.module_contract` —— 模块清单/白名单/共享层只读/页面接线
- `python -m tests.security_http` / `security_api` —— 接口安全
- `python -m tests.governance_gate` / `products_check` / `readiness_check` / `nav_contract` —— 门禁
- 实测：`python -m workbench.pipeline.build_sector_module` 全量 59s，产出 2.4MB / 31 行业 / 2781 日
