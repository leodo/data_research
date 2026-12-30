# -*- coding: utf-8 -*-
"""一键启动器：按需更新数据 + 启动本地站点。

数据链按显式 DAG 编排（见 STEPS），情绪链的上游必须先于汇总脚本。

新鲜度判据（2026-11-24 改为逐步骤探针）：
    每一步都登记了「产物文件 → 读取其最后数据日期」的探针，以及允许落后的
    交易日数 lag（T+1 发布的两融/ETF 占比 lag=1，周频 lag=5，月频 lag=45）。
    启动时把每个探针的日期与该步「应到日期」（最近已收盘交易日回退 lag 个交易日）
    比较，只有落后的步骤才跑；某步要跑时，登记了 depends 的下游一并跑（保证
    汇总层不吃旧缓存）。全部最新时只做探针读取，约 1 秒，不联网。

    旧实现只有「全跳过 / 全跑 22 步」两档，且用 data/last_update.json 按天去重：
    同一天里只要跑过一次（哪怕失败），再启动就完全跳过，导致数据停在旧日期；
    而真正要跑时又 22 步全跑，其中交易拥挤度、市场宽度各约 28 分钟，一天一次
    就要 70+ 分钟。

失败节流：
    某步当日失败达 MAX_ATTEMPTS 次后不再自动重试（避免上游源长期故障时每次
    启动都白等超时），记录在 data/step_state.json；手动重试用 --force。

用法：
    python start_site.py             # 逐步骤检查，只增量更新落后的部分
    python start_site.py --dry-run   # 只打印检查结果与执行计划，不动数据
    python start_site.py --force     # 忽略新鲜度，全部步骤按增量口径重跑
    python start_site.py --deep      # 与 --force 同时用：向子脚本传 --force 做全历史重算（很慢）
    python start_site.py --only=cb,mood   # 只允许指定分组（或步骤名）参与更新
    python start_site.py --workers=2      # 按 depends 分层并行（默认 1；需已修跨进程节流）
    python start_site.py --no-schedule    # 关闭每日 16:10–23:10 + 00:10 每小时 + 周六 10:10 的定时增量

启动顺序：先绑定端口开放站点，再把增量更新放到后台线程；旧产物立即可读，
每完成一步刷新 bootstrap_status，页面刷新即可看到新数据。定时检查在后台
增量结束后才启用，二者不会并发抓同一批源。
"""
from __future__ import annotations

import csv
import contextlib
import datetime
import json
import os
import socketserver
import sys
import threading
import time
import webbrowser

from workbench.config import PORT
from workbench.entry.scheduler import (
    MAX_FAST_MISSES, next_fire, next_probe_at as _next_probe_at, slot_tag,
)
from workbench.entry.step import Step
from workbench.paths import ROOT, DATA as DATA_PATH
from workbench.core import atomic_write_text, try_lock
from workbench.logstamp import install as install_log_stamps
from workbench.services import us_dark
from workbench.services import etf_tick_feed, futures_premium_feed, option_feed
from workbench.web.server import SiteHandler

BASE = str(ROOT)
DATA = str(DATA_PATH)
UPDATE_STAMP = os.path.join(DATA, "last_update.json")
STEP_STATE = os.path.join(DATA, "step_state.json")
BOOT_STATUS = os.path.join(DATA, "bootstrap_status.json")
RUN_DIR = os.path.join(DATA, "_runs")
DEFAULT_TIMEOUT = 1800     # 单步 30 分钟；超时杀进程树并判失败

MAX_ATTEMPTS = 2          # 单日单步最大自动尝试次数


# ---------------------------------------------------------------- 日期工具
def _iso(v) -> str | None:
    """把各种日期写法归一成 YYYY-MM-DD；无法识别返回 None。"""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "nat", "none"):
        return None
    s = s.replace("/", "-").replace(".", "-")
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    digits = "".join(ch for ch in s[:8] if ch.isdigit())
    if len(digits) == 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"
    return None


_PROBE_ERRORS: list[str] = []


def _probe_error(where, exc) -> None:
    """探针读失败留痕，不静默吞；返回 None 交给调用方按「无产物」处理。"""
    _PROBE_ERRORS.append(f"{where}: {type(exc).__name__}: {exc}")


def _csv_last(path, col=None) -> str | None:
    """读 CSV 最后一行指定列的日期。col=None 表示取首列（索引列常存日期）。"""
    try:
        with open(path, newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            header = next(r, None)
            if not header:
                return None
            i = header.index(col) if (col and col in header) else 0
            last = None
            for row in r:
                if row and len(row) > i and row[i].strip():
                    last = row[i]
            return _iso(last)
    except Exception as e:
        return _probe_error(path, e)


def _p_etf_share_complete() -> str | None:
    """宽表探针：取「当日全成分齐（36/36）」的最大日期。

    深交所官方 xlsx 凌晨才发布、TDX 恒滞后一天，周五晚宽表末行恒为「沪市满、深市空」。
    旧探针 _csv_last 只看末行日期：末行==应到日→判新鲜跳过 run_backfill→唯一能补深市
    当日的 xlsx 合并步骤锁死，深市值拖到次交易日才被动补进（复盘净买卖柱状图恒滞后一天，
    2026-12-25 用户可见：最后一根柱子停在 12-24）。退回上一个完整日→own<exp→每小时重跑
    补深市 xlsx，数据就绪即自愈。无完整日（深市接入前 2025-12-09）沿用旧探针避免恒 None 空转。
    """
    path = os.path.join(DATA, "etf_share_wide.csv")
    try:
        from workbench.etf_universe import CODES
        import pandas as pd
        df = pd.read_csv(path, dtype=str)
        df["_d"] = pd.to_datetime(df.iloc[:, 0], errors="coerce")
        df = df.set_index("_d").reindex(columns=list(CODES))
        complete = df.notna().all(axis=1)
        if not complete.any():
            return _csv_last(path)
        return complete[complete].index.max().strftime("%Y-%m-%d")
    except Exception as e:
        return _probe_error(path, e)


def _json_date(path, *keys) -> str | None:
    """依次尝试 keys 里的路径取值（支持 'meta.date' 这种点号路径）。"""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        return _probe_error(path, e)
    for k in keys:
        cur = d
        for part in k.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                cur = None
                break
        got = _iso(cur)
        if got:
            return got
    return None


def _file_day(path) -> str | None:
    """文件修改日期的自然日（用于没有数据日期字段的派生层）。"""
    try:
        return datetime.date.fromtimestamp(os.path.getmtime(path)).isoformat()
    except Exception:
        return None


_CAL: list | None = None
_CAL_DAY: str | None = None


def _calendar() -> list[str] | None:
    """最近 200 天交易日（YYYYMMDD）。覆盖月频 lag=45，带 8 秒超时。

    60 天窗口只够 ~42 个交易日，lag=45 会被钳到窗口首日，月频探针因此失真。
    """
    global _CAL, _CAL_DAY
    today = datetime.date.today().isoformat()
    if _CAL is not None and _CAL_DAY == today:
        return _CAL or None
    box: dict = {}

    def work():
        try:
            from workbench.core import trade_dates
            start = (datetime.date.today() - datetime.timedelta(days=200)).strftime("%Y%m%d")
            box["v"] = trade_dates(start)
        except Exception:
            box["v"] = []

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(8)
    _CAL = sorted(box.get("v") or [])
    _CAL_DAY = today
    return _CAL or None


def _weekday_days(n=140) -> list[str]:
    """工作日近似交易日（无网络时的兜底，忽略法定节假日）。"""
    today = datetime.date.today()
    out = []
    for i in range(n):
        d = today - datetime.timedelta(days=i)
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
    return sorted(out)


def _clock():
    from workbench.clock import Clock

    return Clock(tuple(_calendar() or _weekday_days()))


def last_closed_trade_day() -> str:
    """最近一个「已经收盘且数据可获取」的交易日，YYYY-MM-DD。"""
    try:
        return _clock().last_closed().isoformat()
    except Exception:  # 日历异常时保持旧兜底，不让启动器整体失败
        return datetime.date.today().isoformat()


def expected_date(lag: int = 0) -> str:
    """某步「应到」的数据日期 = 最近收盘交易日回退 lag 个交易日。"""
    try:
        return _clock().expected(lag).isoformat()
    except Exception:
        return last_closed_trade_day()


# ---------------------------------------------------------------- 步骤登记
def _p_csv(name, col=None):
    return lambda: _csv_last(os.path.join(DATA, name), col)


def _p_json(name, *keys):
    return lambda: _json_date(os.path.join(DATA, name), *keys)


def _p_file(name):
    return lambda: _file_day(os.path.join(DATA, name))


def _p_futures():
    """期指步：最新 payload、回看索引、最新回看快照三者日期必须一致。"""
    d = _json_date(os.path.join(DATA, "futures_data.json"), "meta.data_date")
    if not d:
        return None
    h = _csv_last(os.path.join(DATA, "futures_history", "index.csv"), "date")
    if h != d:
        return None
    if not os.path.exists(os.path.join(DATA, "futures_history", f"{d}.json")):
        return None
    return d


def _p_etf_day():
    """宽基 ETF 当日一览：meta.date（YYYYMMDD 转 ISO）；盘中档（complete=False）不算
    到位——收盘表未到当日时返回 None，让 16:10 档重算全天口径。"""
    path = os.path.join(DATA, "etf_day.js")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text.startswith("window.ETF_DAY_DATA="):
            text = text[len("window.ETF_DAY_DATA="):].rstrip(";\n")
        meta = json.loads(text).get("meta") or {}
        return _iso(meta.get("date")) if meta.get("complete") else None
    except Exception as e:
        return _probe_error(path, e)


def _p_etf_structure():
    """宽基 ETF 份额结构：data/etf_structure.js 的 meta.date（ISO）。"""
    path = os.path.join(DATA, "etf_structure.js")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text.startswith("window.ETF_STRUCTURE="):
            text = text[len("window.ETF_STRUCTURE="):].rstrip(";\n")
        return _iso((json.loads(text).get("meta") or {}).get("date"))
    except Exception as e:
        return _probe_error(path, e)


def _p_index_min():
    """恐贪指数的产物是多指数字典。2026-12-18 级联修复：取 max 而非 min——
    zz2000 等个别指数结构性 T+1（发布滞后），min 会让 fg 每小时判 stale 并拖动
    vix_panel/daily_report/review 全链小时级重跑。max=最新可得指数日期，
    整包落后才触发重建；个别指数滞后由其自身审计兜底。"""
    try:
        with open(os.path.join(DATA, "index_data.json"), encoding="utf-8") as f:
            d = json.load(f)
        ds = [_iso(v.get("date")) for v in (d.get("indices") or {}).values() if v.get("date")]
        ds = [x for x in ds if x]
        return max(ds) if ds else None
    except Exception:
        return None


def _p_mood():
    """情绪面板探针：2026-12-18 级联修复——只看主产物 mood_data.json 的 data_date。
    全市场 mood_pcr.csv 结构性 T+1（末行恒落后一个交易日），旧实现 min(主产物, 三PCR源)
    让 mood 每小时判 stale，拖动 confirm/cn_stress/factor_matrix/audit_efficacy/
    horizon_profile/daily_confidence/daily_report/option_chain/home_summary/review
    共 11 步小时级重跑并反复污染 composite_contract 冻结基线。PCR 滞后改由
    mood 自身日频重建（16:10+）吸收；三 PCR 源 csv 的覆盖由各自审计兜底。"""
    return _json_date(os.path.join(DATA, "mood_data.json"), "data_date")


# lag = 允许落后的交易日数：0 日频当日可获取，1 为 T+1 发布，5 周频，45 月频。
# depends = 该步读了哪些步骤的产物；上游本次跑了，本步也必须重算，避免吃旧缓存。
STEPS_RAW = [
    # ---- 恐贪链 ----
    dict(key="own_iv", group="fg", label="自建IV(交易所期权)",
         module="workbench.pipeline.build_own_iv", probe=_p_json("own_iv.json", "meta.data_date"), lag=0),
    dict(key="fg", group="fg", label="恐贪指数(7指数)",
         module="workbench.pipeline.build_fear_greed", probe=_p_index_min, lag=0,
         depends=("own_iv",)),
    dict(key="vix_panel", group="fg", label="VIX面板(自建波动率)",
         module="workbench.pipeline.build_vix_panel", probe=_p_json("vix_panel.json", "meta.data_date"), lag=0,
         depends=("own_iv", "fg")),

    # ---- 情绪链上游（互不依赖，可各自独立增量）----
    dict(key="turnover", group="mood", label="全市场换手率",
         module="workbench.pipeline.rebuild_turnover", probe=_p_csv("mood_turnover_rate.csv"), lag=0,
         audit="mood_turnover_audit.json"),
    dict(key="crowding", group="mood", label="交易拥挤度",
         module="workbench.pipeline.build_crowding", probe=_p_csv("mood_crowding.csv", "date"), lag=0,
         audit="mood_crowding_audit.json"),
    dict(key="etf_ratio", group="mood", label="300ETF占比",
         module="workbench.pipeline.build_etf_ratio", probe=_p_csv("mood_etf_ratio.csv"), lag=1,
         audit="mood_etf_ratio_audit.json"),
    # 2026-12-26 探针修复：深市官方 xlsx 凌晨发布、TDX 恒滞后一天，宽表末行恒为
    # 「沪市满、深市空」；旧探针只看末行日期→判新鲜跳过 run_backfill→深市当日值锁死到
    # 次交易日。改取「全成分齐」最大日期→残缺日判 stale→每小时补深市 xlsx 自愈。
    dict(key="etf_share", group="etf", label="宽基ETF份额(36只)",
         module="workbench.pipeline.build_etf_share", probe=_p_etf_share_complete, lag=0,
         audit="etf_share_audit.json"),
    # 宽基 ETF 当日一览（36 只）：读宽表份额 + 收盘表 + 通达信分笔分箱，派生层；
    # 依赖 etf_share 先行，避免吃旧宽表。
    dict(key="etf_day", group="etf", label="宽基ETF当日一览(36只)",
         module="workbench.pipeline.build_etf_day", probe=_p_etf_day, lag=0,
         depends=("etf_share",)),
    # 份额结构（走势/留存比）：复盘第 8 节拆出的结构层，读同一份宽表，派生层。
    dict(key="etf_structure", group="etf", label="宽基ETF份额结构",
         module="workbench.pipeline.build_etf_structure", probe=_p_etf_structure, lag=0,
         depends=("etf_share",)),
    # 2026-12-18 lag 1→0：原 lag=1 期望日=T-1 与宽表尾恒相等→探针恒判新鲜→小时轮永不补当日
    # （用户见「每日净买卖合计」停在 T-1）。lag=0 期望日=当日：源未发布时每小时重抓一次
    # （SSE 当日 xlsx 1 请求+TDX 35 请求/轮，与 breadth lag=0 惯例同量级），发布后探针前进自动停。
    dict(key="margin", group="mood", label="两融余额增速",
         module="workbench.pipeline.build_margin", probe=_p_csv("mood_margin.csv", "date"), lag=1),
    dict(key="pb", group="mood", label="全A PB(月频)",
         module="workbench.pipeline.build_pb", probe=_p_csv("mood_a_pb.csv", "date"), lag=1),
         # 2026-12-18 lag 0→1（agent-2 P2#7）：月频源行为月末行+偶发当日行，源不写当日行时
         # own=上月末<expected(当日) 每小时无限重抓；lag=1 容忍 T+1。
    dict(key="breadth", group="mood", label="全A市场宽度",
         module="workbench.pipeline.build_breadth", probe=_p_csv("mood_breadth.csv", "date"), lag=0,
         audit="mood_breadth_audit.json"),
    dict(key="below_net", group="mood", label="破净率",
         module="workbench.pipeline.build_below_net", probe=_p_csv("mood_below_net.csv", "date"), lag=1),
    # 申万官方行业估值日频（V3-P2c 准入）：swsresearch index_analysis 一级行业 pe×31，
    # T+1 早晨发布（lag=1，对齐 margin 惯例不进 _REQUIRE_ADVANCE）；探针锚定 801010
    # （2003 起全窗覆盖行业）；审计 industry_pe_sw_audit.json 顶层 hard_gaps=最近窗口判脏。
    dict(key="industry_val", group="mood", label="申万行业估值（31 一级行业 PE 日频，T+1 发布）",
         module="workbench.pipeline.build_industry_pe",
         probe=_p_csv("mood_industry_pe_sw_801010.csv", "date"), lag=1,
         audit="industry_pe_sw_audit.json"),
    dict(key="breadth_extra", group="mood", label="宽度扩展包",
         module="workbench.pipeline.build_breadth_extra", probe=_p_csv("mood_breadth_extra.csv", "date"), lag=0),
    dict(key="arms", group="mood", label="阿姆氏指标与宽广度体系",
         module="workbench.pipeline.build_arms", probe=_p_csv("mood_arms.csv", "date"), lag=0,
         depends=("breadth", "turnover")),
    dict(key="fund_position", group="mood", label="基金股票仓位",
         module="workbench.pipeline.build_fund_position", probe=_p_csv("mood_fund_position.csv", "date"), lag=5),
    dict(key="money_supply", group="mood", label="M1-M2 剪刀差",
         module="workbench.pipeline.build_money_supply", probe=_p_csv("mood_m1m2.csv", "date"), lag=45),
    dict(key="repurchase", group="mood", label="A股回购规模",
         module="workbench.pipeline.build_repurchase", probe=_p_csv("mood_repurchase.csv", "date"), lag=45),
    dict(key="holder_change", group="mood", label="重要股东增减持",
         module="workbench.pipeline.build_holder_change", probe=_p_csv("mood_holder_change.csv", "date"), lag=45),

    # ---- 汇总层：只读上游产物，上游一动就必须重算 ----
    dict(key="mood", group="mood", label="情绪面板(综合)",
         module="workbench.pipeline.build_mood", probe=_p_mood, lag=0,
         audit="bond10_audit.json",
         depends=("turnover", "crowding", "etf_ratio", "margin", "pb", "breadth", "below_net",
                   "breadth_extra", "arms", "fund_position", "money_supply", "repurchase",
                   "holder_change")),
    dict(key="confirm", group="mood", label="拐点确认层(背离/涨跌停/VRP)",
         module="workbench.pipeline.build_confirm", probe=_p_json("confirm_data.json", "data_date"), lag=0,
         depends=("mood", "fg")),
    dict(key="cn_stress", group="mood", label="A股压力面板(SHIBOR/信用利差)",
         module="workbench.pipeline.build_cn_stress",
         probe=_p_json("cn_stress.json", "meta.data_date"), lag=0,
         audit="cn_stress_audit.json",
         depends=("mood", "confirm", "own_iv", "margin", "breadth", "below_net")),

    # ---- L0→L4：全部读上游产物，L0 落后或其上游动了才跑 ----
    dict(key="factor_matrix", group="mood", label="L0 因子变换矩阵(双轨PIT)",
         module="workbench.pipeline.build_factor_matrix", probe=_p_csv("factor_matrix.csv", "date"), lag=0,
         depends=("mood",)),
    dict(key="audit_efficacy", group="mood", label="L1 常驻效力审计(FDR/条件IC)",
         module="workbench.pipeline.audit_efficacy", probe=_p_json("efficacy_audit.json", "meta.base_date"), lag=0,
         depends=("factor_matrix",)),
    dict(key="horizon_profile", group="mood", label="L2 周期画像(18周期/可信度)",
         module="workbench.pipeline.build_horizon_profile", probe=_p_file("horizon_profile.json"), lag=0,
         depends=("factor_matrix",)),
    dict(key="daily_confidence", group="mood", label="L3 每日可信度(元评分)",
         module="workbench.pipeline.build_daily_confidence", probe=_p_file("confidence_data.json"), lag=0,
         depends=("horizon_profile", "audit_efficacy")),
    dict(key="rsi_breadth", group="mood", label="L4 大小盘RSI分化(观察)",
         module="workbench.pipeline.build_rsi_breadth", probe=_p_json("rsi_breadth.json", "today.date"), lag=0,
         depends=("breadth",)),
    dict(key="daily_report", group="mood", label="每日报告(当日全景/多窗口)",
         module="workbench.pipeline.build_daily_report", probe=_p_json("daily_report.json", "meta.data_date"), lag=0,
         depends=("mood", "confirm", "daily_confidence", "rsi_breadth", "fg")),

    # ---- 可转债：独立链 ----
    dict(key="cb", group="cb", label="可转债数据(指数/双低/强赎/新债)",
         module="workbench.pipeline.build_cb", probe=_p_json("cb_data.json", "meta.date"), lag=0),

    # ---- 期权专栏：独立链 ----
    dict(key="option_chain", group="option", label="期权合约链(微笑/持仓)",
         module="workbench.pipeline.build_option_chain",
         probe=_p_json("option_chain.json", "meta.data_date"), lag=1,
         audit="option_eod_audit.json", depends=("mood", "own_iv")),
    # 2026-12-18 lag 0→1（agent-2 P2#8）：源晚发布时探针停 T-1 判失败每小时白烧全链抓取；
    # lag=1 容忍发布滞后，源当日发布后探针前进自然触发一次抓取。

    # ---- 期指持仓：独立链（收盘后披露，T日傍晚可用）----
    dict(key="futures", group="futures", label="期指持仓(前20会员净多空+回看)",
         module="workbench.pipeline.build_futures",
         probe=_p_futures, lag=0,
         audit="futures_audit.json"),
    # ---- 期指升贴水/换月划算度：复用 futures 日行情缓存 + 东财现货日K，派生步零额外期货抓取 ----
    dict(key="futures_premium", group="futures", label="期指升贴水(换月划算度)",
         module="workbench.pipeline.build_futures_premium",
         probe=_p_json("futures_premium_data.json", "meta.data_date"), lag=0,
         depends=("futures",), audit="futures_premium_audit.json"),

    # ---- 板块韭菜浓度：纯派生步，只读 stockcache 共享层 + 行业映射，零网络 ----
    dict(key="sector", group="mood", label="板块韭菜浓度(交易拥挤代理)",
         module="workbench.pipeline.build_sector_crowding",
         probe=_p_json("sector_crowding.json", "meta.as_of"), lag=0),
    # 2026-12-18 depends=("crowding",) 删除（agent-2 P2#9）：build_sector_crowding 只读
    # stockcache stock_daily + sw_industry_hist.json，不读 mood_crowding.csv（grep 0 命中）；
    # crowding 每次更新无谓拖 sector 重算。module_contract 独立重算 requires 保持自洽。

    # ---- 板块散户资金脉冲：东财板块日频资金流（小单口径），独立采集步 ----
    dict(key="sector_emflow", group="mood", label="板块小单资金流(东财散户口径)",
         module="workbench.pipeline.build_sector_emflow",
         probe=_p_json("sector_emflow.json", "meta.as_of"), lag=0,
         audit="em_sector_flow_audit.json"),

    # ---- 存储体检：纯派生步，只读扫 data/ 元数据 + manifest，零网络、只读、不删文件 ----
    dict(key="storage", group="mood", label="数据体检(存储占用/可清理性分级)",
         module="workbench.pipeline.build_storage_report",
         probe=_p_json("storage_report.json", "generated_at"), lag=0,
         depends=("sector",)),

    # ---- 首页摘要：只读上面四个页面产物，产出 <2KB 首页数据 ----
    dict(key="home_summary", group="mood", label="首页摘要(轻量)",
         module="workbench.pipeline.build_home_summary",
         probe=_p_json("home_summary.json", "as_of"), lag=0,
         depends=("mood", "fg", "cb", "futures")),

    # ---- 每日复盘：纯派生步，零网络、零新序列；读完所有上游产物再归档 ----
    dict(key="review", group="review", label="每日复盘(结构解释/判断结算/归档)",
         module="workbench.review.build",
         probe=_p_json("review_data.json", "meta.as_of"), lag=0,
         depends=("mood", "confirm", "cn_stress", "fg", "daily_report", "futures",
                  "option_chain", "own_iv", "vix_panel", "audit_efficacy", "home_summary",
                  "etf_share")),
]

# 源端步骤必须让探针日期前进；派生/低频率步骤允许同日重算（上游更新触发）。
_REQUIRE_ADVANCE = {"own_iv", "turnover", "crowding", "breadth", "cb",
                    "option_chain", "futures", "futures_premium"}
STEPS = tuple(
    Step(**{**d, "require_advance": d["key"] in _REQUIRE_ADVANCE})
    for d in STEPS_RAW
)
BY_KEY = {s["key"]: s for s in STEPS}


# ---------------------------------------------------------------- 状态读写
def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    try:
        atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))
    except Exception as e:
        print(f"[提示] 写入 {os.path.basename(path)} 失败：{e}", flush=True)


def _step_state() -> dict:
    st = _load_json(STEP_STATE, {})
    if not isinstance(st, dict) or not isinstance(st.get("steps"), dict):
        st = {"steps": {}}
    return st


_STATE_LOCK = threading.Lock()


def _record_state(key, ok, note=""):
    with _STATE_LOCK:
        st = _step_state()
        today = datetime.date.today().isoformat()
        recs = st["steps"]
        rec = recs.get(key) if isinstance(recs.get(key), dict) else {}
        if rec.get("date") != today:
            rec = {"date": today, "attempts": 0}
        rec["attempts"] = int(rec.get("attempts", 0)) + 1
        rec["ok"] = bool(ok)
        rec["at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if note:
            rec["note"] = note
        recs[key] = rec
        _write_json(STEP_STATE, st)


def _alert(msg: str) -> None:
    try:
        path = os.path.join(DATA, "_alerts.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError as e:
        print(f"[提示] 写 _alerts.log 失败：{type(e).__name__}", flush=True)


def _write_stamp(ok: bool, notes: str):
    """人读的汇总标记；失败同时写 _alerts.log，便于事后定位。"""
    _write_json(UPDATE_STAMP, {
        "date": datetime.date.today().isoformat(),
        "attempted_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ok": bool(ok),
        "notes": notes,
    })
    if not ok:
        _alert(notes)


# ---------------------------------------------------------------- 计划
def check_deps() -> tuple[bool, str]:
    """更新前检查关键 akshare 接口，避免版本漂移时连跑 20 多个脚本、刷满 traceback。"""
    try:
        import akshare as ak
    except Exception as e:  # noqa: BLE001
        return False, f"无法导入 akshare：{type(e).__name__}: {e}"
    need = ("calendar_trade_date_hist_sina", "index_zh_daily_sina", "stock_zh_a_spot_sina")
    missing = [n for n in need if not hasattr(ak, n)]
    if missing:
        return False, (f"当前 akshare {getattr(ak, '__version__', '?')} 缺少接口："
                       f"{', '.join(missing)}；请运行 python -m pip install -r requirements.txt")
    return True, f"akshare {getattr(ak, '__version__', '?')}"



def _audit_hard_gaps(s) -> int:
    from workbench.entry import plan as _plan

    return _plan.audit_hard_gaps(s, DATA)


def _obs_sink(src: str):
    """探针观察落账：每次探针记一行 refresh_obs.jsonl，供时窗学习。"""
    from workbench.entry import refresh_obs as _ro

    def sink(s, own, exp):
        _ro.record_probe(s["key"], own, exp, src=src)
    return sink


def build_plan(force_all=False, only=(), ignore_attempts=False,
               src="startup") -> tuple[list, list, str]:
    """兼容入口：构造 PlanContext 并调用纯计划器。"""
    from workbench.entry import plan as _plan

    ctx = _plan.PlanContext(
        steps=STEPS, data_dir=DATA, state=_step_state()["steps"],
        today=datetime.date.today().isoformat(),
        base=last_closed_trade_day(), expected_date=expected_date,
        audit_hard_gaps=_audit_hard_gaps, max_attempts=MAX_ATTEMPTS,
        obs_sink=_obs_sink(src),
    )
    return _plan.build_plan(ctx, force_all=force_all, only=only,
                            ignore_attempts=ignore_attempts)


def print_plan(rows, base, plan, terse=False) -> None:
    from workbench.entry import plan as _plan

    _plan.print_plan(rows, base, plan, terse=terse)


# ---------------------------------------------------------------- 执行
def _stamp_step_outputs(s):
    """步骤成功后给其产物补出处章；只补未登记/collector unknown 的键，
    不覆盖 get_or_fetch 等采集函数的精确登记。派生序列由此获得出处。"""
    try:
        from pathlib import Path

        from workbench.registry import REGISTRY
        from workbench.core import stamp_manifest
        data_dir = Path(DATA)          # start_site.DATA 是 str，不能直接 / 拼接
        mp = data_dir / "_manifest.json"
        m = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
        for e in REGISTRY:
            if e.get("step") != s["key"] or not (data_dir / e["file"]).exists():
                continue
            if (m.get(e["key"]) or {}).get("collector") not in (None, "unknown"):
                continue
            stamp_manifest(e["key"], source=e.get("source", "unknown"),
                           collector=s["module"] + ".main", freq=e["freq"])
    except Exception as ex:
        print(f"[出处] {s['key']} 补章失败：{type(ex).__name__}: {ex}", flush=True)



def _validate_step(key):
    from workbench import products as P

    return P.validate_step(key)


def run_steps(plan, deep=False, force=False, workers=1) -> bool:
    """兼容入口：把 start_site 的路径/状态/校验回调注入 runner。

    同时维护 `data/bootstrap_status.json`：前端据此显示「数据准备中 12/33」，
    每完成一步刷新一次，整轮结束置 ready/partial。状态文件写失败不影响编排。
    """
    from workbench.entry import runner as _runner
    from workbench import readiness

    started = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _status(finished=False):
        readiness.write(BOOT_STATUS, readiness.snapshot(
            plan, _step_state().get("steps", {}), started_at=started, finished=finished,
            data_dir=DATA, latest_trade_day=last_closed_trade_day()))

    def _record(key, ok, note=""):
        _record_state(key, ok, note)
        try:
            from workbench.entry import refresh_obs as _ro
            _ro.record_run(key, ok, note)
        except Exception:
            pass
        _status()

    _status()
    ctx = _runner.RunnerContext(
        base=BASE, step_state_path=STEP_STATE, run_dir=RUN_DIR,
        stamp_outputs=_stamp_step_outputs, record_state=_record,
        validate_step=_validate_step, default_timeout=DEFAULT_TIMEOUT,
        workers=workers,
    )
    try:
        ok = _runner.run_steps(plan, ctx, deep=deep, force=force, workers=workers)
    finally:
        _status(finished=True)
    return ok


# ---------------------------------------------------------------- 定时增量
# 数据不是同一时点就绪：日频约 16 点后、T+1 傍晚、周/月频更慢，且个别源会
# 到晚上才补发。因此收盘后 16:10–23:10 每小时检查一次 + 次日 00:10 一档
# （深市 xlsx 常在 23:10 后至午夜发布），只跑探针落后的步骤；
# 已到位的步骤跳过，不再重复抓。周六另有 10:10 的周频档。
# 长驻进程里若上一轮补数还没结束，下一时点直接跳过，避免重叠抓取同一批源。

_REFRESH_BUSY = False
# 定时轮当日连续失败计数（2026-12-18 退避机制，agent-2 P2#4）；次日重置。
_SCHED_FAIL_DAY = ""
_SCHED_FAIL_N = 0
SCHED_STATE = os.path.join(DATA, "_scheduler_done.json")
_BASE_DUE_THREAD = None
_BASE_DUE_LOCK = threading.Lock()


def _sched_state_load() -> dict:
    """读定时状态文件（重启续跑用）；缺失/坏文件返回空 dict。"""
    st = _load_json(SCHED_STATE, {})
    return st if isinstance(st, dict) else {}


def _sched_save_done(done) -> None:
    """持久化当日已触发的时点 tag；写失败只影响重启去重，不阻塞调度。"""
    try:
        st = _sched_state_load()
        st["done"] = sorted(done)
        _write_json(SCHED_STATE, st)
    except Exception:
        pass


def _sched_save_fail() -> None:
    """持久化连续失败计数（当日）；与 done 共用同一状态文件。"""
    try:
        st = _sched_state_load()
        st["fail_day"] = _SCHED_FAIL_DAY
        st["fail_n"] = _SCHED_FAIL_N
        _write_json(SCHED_STATE, st)
    except Exception:
        pass


def _run_base_assets_due():
    """底座到期维护（设计 BACKTEST_BASE_OPS §5.1）：best-effort，异常只写日志。

    底座不在 daily DAG：独立锁 data/_base_assets.lock + 独立线程，失败不阻塞站点、
    不删旧产物；是否到期由 base_assets.run_due 用状态文件判定。
    """
    try:
        from workbench.entry import base_assets as _base_assets
        result = _base_assets.run_due()
        if result.get("busy"):
            print("[底座] 上一轮维护仍在进行，本次跳过。", flush=True)
            return
        ran = result.get("ran") or []
        if not ran:
            print("[底座] 维护检查完成：未到档期或今日已成功跑过。", flush=True)
            return
        ok = all((r or {}).get("ok") for r in result.get("results", {}).values())
        print(f"[底座] 到期维护 {len(ran)} 项：{ran}"
              f"（{'全部成功' if ok else '部分失败，已写状态；下一轮重试'}）", flush=True)
    except Exception as e:  # noqa: BLE001 - 维护失败绝不能拖垮站点
        print(f"[底座] run_due 异常（不影响站点）：{type(e).__name__}: {e}", flush=True)


def _kick_base_assets_due():
    """在 daemon 线程里跑一次底座到期检查；不阻塞定时增量/站点主循环。"""
    global _BASE_DUE_THREAD
    with _BASE_DUE_LOCK:
        if _BASE_DUE_THREAD is not None and _BASE_DUE_THREAD.is_alive():
            print("[底座] 上一轮维护线程未结束，本次跳过。", flush=True)
            return
        _BASE_DUE_THREAD = threading.Thread(
            target=_run_base_assets_due, daemon=True, name="base-assets-due")
        _BASE_DUE_THREAD.start()


def scheduled_refresh(only=()):
    """到点检查一次新鲜度；只重算落后/上游已更新的步骤。"""
    global _REFRESH_BUSY
    if _REFRESH_BUSY:
        print("[定时] 上一轮补数尚未结束，本次跳过（下一时点再检查）。", flush=True)
        return
    _REFRESH_BUSY = True
    print("\n[定时] 检查增量数据…", flush=True)   # 行首时间戳由 logstamp 统一加，不在这里重复
    try:
        from workbench.clock import reset_clock
        reset_clock()          # 长驻进程跨日后丢弃旧交易日历
    except Exception:
        pass
    try:
        plan, rows, base = build_plan(only=only, ignore_attempts=True,
                                      src="schedule")
        if not plan:
            print(f"[定时] 全部最新（{len(rows)} 步均已到位），本次不抓。", flush=True)
            return
        # 2026-12-18 当日连续失败退避（agent-2 P2#4）：定时轮 ignore_attempts=True 绕过
        # MAX_ATTEMPTS 节流，持久失败步骤每小时重试 8 次（东财封禁期 emflow 每轮 ~259 请求
        # 砸封禁源）。同日连续 3 轮整体失败后跳过余下轮次，次日重置。
        global _SCHED_FAIL_DAY, _SCHED_FAIL_N
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        if _SCHED_FAIL_DAY != today:
            _SCHED_FAIL_DAY, _SCHED_FAIL_N = today, 0
            _sched_save_fail()
        if _SCHED_FAIL_N >= 3:
            print(f"[定时] 当日已连续 {_SCHED_FAIL_N} 轮整体失败，跳过余下轮次（次日重置）。",
                  flush=True)
            return
        print_plan(rows, base, plan, terse=True)
        deps_ok, deps_msg = check_deps()
        if not deps_ok:
            print(f"[定时] 依赖不满足，跳过：{deps_msg}", flush=True)
            return
        ok = run_steps(plan)
        if not ok:
            _SCHED_FAIL_N = _SCHED_FAIL_N + 1
            _sched_save_fail()
        _write_stamp(ok, f"定时增量：执行 {len(plan)} 步 / 共 {len(rows)} 步")
        # 2026-12-18 周六到期归档挂链（agent-7 P2）：snapshot_cleanup 原仅手动运行，
        # 按 AGENTS 调度归属挂进程序自身周六轮；只移动不删除、可恢复、零网络。
        if datetime.datetime.now().weekday() == 5:
            try:
                import subprocess
                r = subprocess.run(
                    [sys.executable, str(ROOT / "tools" / "snapshot_cleanup.py"),
                     "--apply", "--yes"],
                    capture_output=True, text=True, timeout=300)
                tail = (r.stdout or "").strip().splitlines()
                print(f"[定时] 周六快照到期归档 rc={r.returncode} "
                      f"{tail[-1] if tail else ''}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"[定时] 快照归档异常：{type(e).__name__}: {e}", flush=True)
        print(f"[定时] {'完成' if ok else '部分失败'}；下一小时只补仍未到位的步骤。", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[定时] 检查/更新异常：{type(e).__name__}: {e}", flush=True)
    finally:
        _REFRESH_BUSY = False
        # 定时增量之后触发一次底座到期检查（独立锁/线程，失败只写日志，不阻塞站点）
        _kick_base_assets_due()
        # 顺手重算时窗文件（零网络，读 refresh_obs），供更新说明页展示
        try:
            from workbench.pipeline import build_refresh_windows as _brw
            _brw.build()
        except Exception:
            pass


def start_scheduler(only=()):
    """守护线程：自适应探针循环（2026-12-30 时窗学习）。

    两路并存：
    1) 固定整点档（16:10–23:10 + 次日 00:10，周六 10:10）——原有兜底节奏，
       样本不足的步骤全部走这里，窗口外的滞后步骤也只能在整点档补数；
    2) 已学习时窗的步骤：窗口前 30 分钟预探一次（只探不补），窗口内每
       120s 起按 1.5 倍退避探到 600s，探到仍滞后且正处窗口内才立即补当前
       这一步骤（只跑该步，不重跑整条 DAG）。
    时窗每小时重算一次（合并 refresh_obs.jsonl 与 data/_runs 历史 advanced
    构建作为冷启动样本）；观察日志启动时截断到最近 5000 条。
    """
    global _SCHED_FAIL_DAY, _SCHED_FAIL_N
    # 重启续跑：只保留当日 tag（次日自动过期），失败计数当日才恢复。
    st = _sched_state_load()
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    done = {t for t in st.get("done", []) if isinstance(t, str) and t.startswith(today)}
    if st.get("fail_day") == today and isinstance(st.get("fail_n"), int):
        _SCHED_FAIL_DAY, _SCHED_FAIL_N = today, st["fail_n"]
    try:
        from workbench.entry import refresh_obs as _ro
        _ro.prune_obs()
    except Exception:
        pass

    def _load_windows():
        try:
            from workbench.entry import refresh_obs as _ro
            return _ro.learn_windows(_ro.load_obs(), use_runs=True)
        except Exception:
            return {}

    def loop():
        windows = {}
        last_windows_load = None
        next_probe = {}      # key -> 下次探针时刻（仅有时窗的步）
        misses = {}          # key -> 窗口内连续 miss 计数
        suspended = {}       # key -> exp：窗口内连续补不到已暂停快速重试
        done_exp = {}        # key -> 已确认到位的 exp
        slot_due = next_fire(datetime.datetime.now())
        while True:
            now = datetime.datetime.now()
            if last_windows_load is None or \
                    (now - last_windows_load).total_seconds() > 3600:
                windows = _load_windows()
                last_windows_load = now
            # 1) 固定整点档（含周六 10:10 全量计划）：与原调度一致的兜底节奏
            if now >= slot_due:
                tag = slot_tag(slot_due)
                if tag not in done:
                    done.add(tag)
                    scheduled_refresh(only=only)
                    # 刷新完成后才落盘：中途崩溃重启时该时点可重跑（增量幂等）。
                    _sched_save_done(done)
                slot_due = next_fire(datetime.datetime.now())
            # 2) 已学习时窗内的自适应探针（无时窗的步交给上面的整点档）
            for s in STEPS:
                if only and s["group"] not in only and s["key"] not in only:
                    continue
                key = s["key"]
                try:
                    exp = expected_date(int(s.get("lag", 0)))
                except Exception:
                    continue
                if done_exp.get(key) == exp:
                    continue
                if suspended.get(key) == exp:
                    continue     # 已熔断：本日交回整点档，不再高频重试
                w = windows.get(key)
                if not w:
                    continue
                pair = (w["start_min"], w["end_min"])
                nxt = next_probe.get(key)
                if nxt is None:
                    next_probe[key] = _next_probe_at(now, pair)
                    continue
                if now < nxt:
                    continue
                try:
                    plan1, _rows1, _base1 = build_plan(only=[key],
                                                       src="schedule")
                except Exception as e:  # noqa: BLE001 - 单步探针失败不拖垮循环
                    print(f"[定时] {key} 探针异常：{type(e).__name__}: {e}",
                          flush=True)
                    next_probe[key] = now + datetime.timedelta(minutes=5)
                    continue
                now_min = now.hour * 60 + now.minute
                if not plan1:
                    done_exp[key] = exp
                    misses[key] = 0
                    next_probe[key] = _next_probe_at(now, pair)
                elif w["start_min"] <= now_min <= w["end_min"]:
                    # 窗口内且仍滞后：只补当前这一步，避免全 DAG 每几分钟重跑；
                    # 下游由整点档全量计划或自身时窗收敛。
                    scheduled_refresh(only=(key,))
                    misses[key] = misses.get(key, 0) + 1
                    if misses[key] >= MAX_FAST_MISSES:
                        # 连续补不到（源挂了/永久改期）：本日停止快速重试，交回整点档
                        suspended[key] = exp
                        print(f"[定时] {key} 窗口内连续 {misses[key]} 次未补到，"
                              "暂停快速重试，回到整点档", flush=True)
                    else:
                        next_probe[key] = _next_probe_at(datetime.datetime.now(),
                                                         pair, misses[key])
                    break          # 状态已变，回到外层重新评估
                else:
                    # 窗口前预探/窗口后探针：只记录不补数，等下一个探针时刻
                    next_probe[key] = _next_probe_at(now, pair)
            time.sleep(30)

    threading.Thread(target=loop, daemon=True, name="daily-scheduler").start()
    print("[定时] 已启用：自适应探针（时窗内 2–10 分钟一探、窗口外整点兜底），"
          "周六 10:10 同样跑全量计划；--no-schedule 可关闭", flush=True)


FEED = None
FEED_OPTION = None
FEED_PREMIUM = None
FEED_TICK = None


class Handler(SiteHandler):
    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "Forbidden host")
            return
        # 暗盘行情接口：同一进程内的采集线程，按需连接 Hyperliquid WS
        if FEED is not None and FEED.handle_api(self):
            return
        # 期权盘中接口：东财快照按需轮询
        if FEED_OPTION is not None and FEED_OPTION.handle_api(self):
            return
        # 期指升贴水盘中接口：东财 CFFEX 期货报价 + 指数实时价按需轮询
        if FEED_PREMIUM is not None and FEED_PREMIUM.handle_api(self):
            return
        # ETF 逐笔盘中接口：腾讯分笔按 seq 增量（点击单只才采集）
        if FEED_TICK is not None and FEED_TICK.handle_api(self):
            return
        super().do_GET()


class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    # Windows 的 SO_REUSEADDR 语义与 POSIX 相反：它允许第二个进程绑定已在监听的端口，
    # 于是两个实例会同时「监听成功」、请求随机落到其中之一（且各自持有不同的数据进程）。
    # 因此仅在非 Windows 上启用端口复用，让重复启动直接报「端口被占用」。
    allow_reuse_address = (os.name != "nt")


def main():
    """单实例入口：拿不到 data/_run.lock 立即退出 2。"""
    install_log_stamps()   # 控制台每行带 [MM-DD HH:MM:SS]，长驻窗口才分得清哪天/哪一轮
    lock = try_lock(os.path.join(DATA, "_run.lock"))
    if lock is None:
        print("[退出] 已有 start_site/更新器实例在运行（data/_run.lock 被占用）", flush=True)
        return 2
    try:
        return _main_locked()
    finally:
        lock.release()


def _main_locked():
    global FEED, FEED_OPTION, FEED_PREMIUM, FEED_TICK
    os.chdir(BASE)
    # P2 R1-01 迁移窗口：默认双写 stock_daily + legacy，保证回滚不丢日期。
    # 审计通过、切换 stock_daily 为主源后删除本行（或显式设 STOCK_CACHE_DUAL=0）。
    os.environ.setdefault("STOCK_CACHE_DUAL", "1")
    print("=" * 54)
    print("  投研指标工作台 · 本地站点启动器")
    print("=" * 54)

    argv = sys.argv[1:]
    force = "--force" in argv
    deep = "--deep" in argv
    dry = "--dry-run" in argv
    schedule = "--no-schedule" not in argv
    unsafe_parallel = "--unsafe-parallel" in argv
    only = ()
    workers = 1
    for a in argv:
        if a.startswith("--only="):
            only = tuple(x.strip() for x in a.split("=", 1)[1].split(",") if x.strip())
        elif a.startswith("--workers="):
            with contextlib.suppress(ValueError):
                workers = max(1, int(a.split("=", 1)[1]))
    if workers > 1 and not unsafe_parallel:
        print("[提示] --workers>1 需显式加 --unsafe-parallel（跨进程节流/单源风控未完全验证）；本次按 1 运行。",
              flush=True)
        workers = 1

    plan, rows, base = build_plan(force_all=force, only=only)
    print_plan(rows, base, plan)

    if dry:
        print("[干跑] 仅检查，不执行更新、不启动服务。", flush=True)
        return

    if plan:
        deps_ok, deps_msg = check_deps()
        print(f"[检查] 运行依赖：{deps_msg}", flush=True)
        if not deps_ok:
            print("[跳过] 依赖不满足，本次不更新数据，直接使用现有数据启动。", flush=True)
            print("[提示] 修复后重新运行即可：python -m pip install -r requirements.txt", flush=True)
            plan = []
        elif deep:
            print("[提示] --deep：将向子脚本传 --force 做全历史重算，耗时很长", flush=True)

    # 先绑定端口：端口被占时直接失败，不启动后台采集白抓一轮。
    # SITE_BIND 默认 127.0.0.1（本机开发）；远程部署设 0.0.0.0 对外服务，
    # 并配 SITE_ALLOWED_HOSTS 放行公网 Host（见 workbench/web/server.py::_host_ok）。
    bind_host = os.environ.get("SITE_BIND", "127.0.0.1")
    try:
        httpd = ThreadedServer((bind_host, PORT), Handler)
    except OSError as e:
        print(f"[错误] 端口 {PORT} 启动失败：{e}", flush=True)
        print("[提示] 可能已有服务在运行；关闭其他实例后重试，或修改 workbench/config.py 的 PORT。", flush=True)
        sys.exit(1)

    # 站点先于更新开放：旧产物立即可访问，页面 readiness 只提示「数据落后」不遮罩；
    # 每完成一步产物落盘 + bootstrap_status 刷新，刷新页面即可看到该步的新数据。
    url = f"http://localhost:{PORT}/index.html"
    print(f"[服务] {url}", flush=True)
    print("[提示] 按 Ctrl+C 停止服务；关闭此窗口也会停止。", flush=True)

    # 暗盘行情：只启动线程，真正连接 Hyperliquid WS 要等页面心跳（按需采集）
    FEED = us_dark.get_feed()
    print("[暗盘行情] 行情接口 /api/usdark/* 已挂载（页面打开期间保持连接，含后台标签页）", flush=True)

    # 期权盘中：只启动线程，真正轮询东财要等页面心跳（按需采集）
    FEED_OPTION = option_feed.get_feed()
    print("[期权专栏] 行情接口 /api/option/* 已挂载（页面可见时才轮询东财）", flush=True)

    # 期指升贴水盘中：只启动线程，交易时段且有观察者才轮询东财（按需采集）
    FEED_PREMIUM = futures_premium_feed.get_feed()
    print("[期指升贴水] 行情接口 /api/futures_premium/* 已挂载（交易时段页面可见时才轮询东财）", flush=True)

    # ETF 逐笔盘中：只建单例，真正回填/轮询要等弹窗心跳（按需采集）
    FEED_TICK = etf_tick_feed.get_feed()
    print("[ETF逐笔] 行情接口 /api/etf_tick/* 已挂载（点击单只按需增量采集）", flush=True)

    # 服务起来后自动打开浏览器（--no-browser 可关闭，供后台/测试启动）
    def open_browser():
        time.sleep(1.2)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    if "--no-browser" not in argv:
        threading.Thread(target=open_browser, daemon=True).start()

    def _bootstrap_collect():
        """后台增量：独占 _REFRESH_BUSY，结束后才启用定时检查，避免重复抓同一批源。"""
        global _REFRESH_BUSY
        if not plan:
            print("[跳过] 全部数据均为最新，直接启动。", flush=True)
        else:
            _REFRESH_BUSY = True
            try:
                print(f"[后台] 开始增量更新 {len(plan)} 步；站点已开放，可边看边更新。", flush=True)
                ok = run_steps(plan, deep=deep, force=force, workers=workers)
                _write_stamp(ok, f"逐步骤增量：执行 {len(plan)} 步 / 共 {len(rows)} 步")
                if not ok:
                    print("[提示] 部分步骤失败，相关卡片可能显示旧数据（下一时点会重试）。", flush=True)
                else:
                    print("[后台] 增量更新全部完成。", flush=True)
            finally:
                _REFRESH_BUSY = False
        if schedule:
            start_scheduler(only=only)

    if plan:
        threading.Thread(target=_bootstrap_collect, daemon=True, name="bootstrap-collect").start()
    elif schedule:
        start_scheduler(only=only)

    try:
        with httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[退出] 服务已停止。", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
