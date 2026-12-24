# -*- coding: utf-8 -*-
"""东财板块小单净流入（散户资金脉冲，独立采集步）
====================================================
定位：申万一级行业的「小单净流入」日频序列——东财行业板块资金流里
小单口径最接近散户净买入（小额单=散户+游资拆单混合，非纯散户，页面明示）。

数据链（2026-12-18 P1，六步准入完整走）：
  - 源：datacenter-web.eastmoney.com reportName=RPT_INDUSTRY_FUNDFLOW（实测封禁期存活，
    2026-12-17 单页 128 板块）。字段：BOARD_CODE/BOARD_NAME/TRADE_DATE/CHANGE_RATE/
    NET_INFLOW(主力净额)+NET_INFLOW_RATIO、SUPERDEAL/BIGDEAL/MIDDEAL/SMALLDEAL 各净额+净占比。
    小单口径 = SMALLDEAL_NET / SMALLDEAL_NET_RATIO。历史深度约 120 个交易日。
  - 板块发现：先拉最新交易日单页全板块（代码+名称一次到位），无需 push2 clist。
  - 采集：core.throttle(0.35s) 逐板块请求区间历史，失败重试 2 次后跳过不拖垮全局；
    requests session trust_env=False 绕开本机坏代理（实测系统代理对东财 TLS 握手失败）。
  - 降级：datacenter 双主机（datacenter-web / datacenter）都不可用时回退上次缓存的代码表
    逐板块重抓；首跑且无缓存时抛错让 DAG 下小时重试（不烧 700 次扫描请求）。
  - 映射：东财行业板块名 → 申万一级行业码，关键词规则表（长词优先）。
    未匹配板块进 meta.unmapped 显式暴露，绝不静默丢弃；申万缺板块进 meta.missing。
  - 缓存：data/em_sector_flow.json，按板块按日期只增不减合并（同日覆盖）。
  - 盖章：core.stamp_collected；审计：core.audit_presence 对照交易日历写
    data/em_sector_flow_audit.json（只审计不插值）。
  - 板块成交额由主力净额/主力净占比反推（|占比|<0.05 记不可得，不进分母）。
  - 产物：data/sector_emflow.json/.js（window.SECTOR_EMFLOW），按申万一级聚合：
    今日小单净占比/净额、5 日累计净额、占比自身窗口分位、覆盖板块数。

与 build_sector_crowding 的边界：crowding 是纯派生零网络（module_contract 断言），
本模块是唯一联网采集点；页面双产物并列消费，互不污染对方口径。
"""
from __future__ import annotations

import json
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
import requests

from workbench.core import (DATA, audit_presence, log, stamp_collected, throttle,
                            trade_dates, write_json_js)

CACHE_NAME = "em_sector_flow"          # data/em_sector_flow.json（源缓存+代码表）
OUT_NAME = "sector_emflow"            # data/sector_emflow.json/.js（申万聚合产物）
AUDIT_NAME = "em_sector_flow_audit.json"
VAR = "SECTOR_EMFLOW"
MIN_OWN_PCT = 40                      # 自身分位最少样本数

# 东财行业板块名关键词 → 申万一级行业码（长词/特指在前，避免误匹配）。
BOARD_RULES: tuple[tuple[str, str], ...] = (
    ("化学制药", "801150"), ("生物制药", "801150"), ("生物制品", "801150"),
    ("医疗器械", "801150"), ("医药商业", "801150"), ("医疗服务", "801150"),
    ("中药", "801150"), ("制药", "801150"),
    ("半导体", "801080"), ("电子元件", "801080"), ("光学光电子", "801080"),
    ("消费电子", "801080"), ("电子化学品", "801080"), ("其他电子", "801080"),
    # 2026-12-18 agent-3 披露：电子化学品Ⅱ 在申万一级归属基础化工(801030)而非电子(801080)；
    # 此处按东财板块名就近归电子，与申万口径存在约 1 个二级行业的错位，影响面已注释不调整规则。
    ("元件", "801080"),
    ("计算机设备", "801750"), ("软件服务", "801750"), ("软件开发", "801750"),
    ("互联网服务", "801750"), ("IT服务", "801750"),
    ("通信设备", "801770"), ("通信服务", "801770"),
    ("房地产开发", "801180"), ("房地产服务", "801180"),
    ("装修建材", "801710"), ("建材", "801710"), ("非金属材料", "801710"),
    ("装修装饰", "801720"), ("工程咨询", "801720"), ("房屋建设", "801720"),
    ("基础建设", "801720"), ("专业工程", "801720"), ("工程建设", "801720"),
    ("建筑装饰", "801720"),
    ("水泥", "801710"), ("玻璃", "801710"),
    ("普钢", "801040"), ("特钢", "801040"), ("冶钢", "801040"), ("钢铁", "801040"),
    ("能源金属", "801050"), ("贵金属", "801050"), ("小金属", "801050"),
    ("工业金属", "801050"), ("金属新材料", "801050"), ("有色金属", "801050"),
    ("化学制品", "801030"), ("化学原料", "801030"), ("化学纤维", "801030"),
    ("橡胶", "801030"), ("塑料", "801030"), ("农化制品", "801030"),
    ("化肥", "801030"), ("农药", "801030"),
    ("造纸", "801140"), ("包装", "801140"), ("家居用品", "801140"),
    ("文娱用品", "801140"),
    ("白酒", "801120"), ("调味", "801120"), ("酿酒", "801120"),
    ("饮料", "801120"), ("食品", "801120"),
    ("农产品加工", "801010"), ("农业综合", "801010"), ("种植业", "801010"),
    ("渔业", "801010"), ("饲料", "801010"), ("兽药", "801010"),
    ("动物保健", "801010"), ("林业", "801010"), ("养殖", "801010"),
    ("厨卫电器", "801110"), ("家电", "801110"), ("照明", "801110"),
    ("服装", "801130"), ("服饰", "801130"), ("纺织", "801130"),
    ("乘用车", "801880"), ("商用车", "801880"), ("摩托车", "801880"),
    ("汽车整车", "801880"), ("汽车零部件", "801880"), ("汽车服务", "801880"),
    ("航运港口", "801170"), ("铁路公路", "801170"), ("航空机场", "801170"),
    ("港口航运", "801170"), ("物流", "801170"),
    ("电力行业", "801160"), ("燃气", "801160"), ("电力", "801160"),
    ("环境治理", "801970"), ("环保", "801970"),
    ("影视", "801760"), ("电视广播", "801760"), ("游戏", "801760"),
    ("出版", "801760"), ("广告营销", "801760"), ("数字媒体", "801760"),
    ("媒体", "801760"),
    ("旅游酒店", "801210"), ("旅游零售", "801210"), ("旅游及景区", "801210"),
    ("旅游", "801210"), ("酒店餐饮", "801210"), ("酒店", "801210"),
    ("餐饮", "801210"), ("专业服务", "801210"), ("体育", "801210"),
    ("教育", "801210"),
    ("个护用品", "801980"), ("化妆品", "801980"), ("医疗美容", "801980"),
    ("美容护理", "801980"),
    ("饰品", "801200"), ("珠宝首饰", "801200"), ("专业连锁", "801200"),
    ("互联网电商", "801200"), ("炼化及贸易", "801960"), ("贸易", "801200"),
    ("商业贸易", "801200"), ("一般零售", "801200"), ("专业零售", "801200"),
    ("综合行业", "801230"), ("综合", "801230"),
    ("工程机械", "801890"), ("专用设备", "801890"), ("通用设备", "801890"),
    ("轨交设备", "801890"), ("自动化设备", "801890"), ("仪器仪表", "801890"),
    ("机械行业", "801890"),
    ("电网设备", "801730"), ("电源设备", "801730"), ("光伏设备", "801730"),
    ("风电设备", "801730"), ("电池", "801730"), ("电机", "801730"),
    ("地面兵装", "801740"), ("航海装备", "801740"), ("航空装备", "801740"),
    ("航天装备", "801740"), ("航天航空", "801740"), ("船舶", "801740"),
    ("军工电子", "801740"), ("军工", "801740"),
    ("煤炭开采", "801950"), ("焦炭", "801950"), ("煤炭", "801950"),
    ("油服工程", "801960"), ("石油开采", "801960"), ("石油行业", "801960"),
    ("油气开采", "801960"), ("炼化", "801960"), ("石油", "801960"),
    ("银行", "801780"), ("证券", "801790"), ("保险", "801790"),
    ("多元金融", "801790"),
)

_SW_NAMES = {
    "801010": "农林牧渔", "801030": "基础化工", "801040": "钢铁", "801050": "有色金属",
    "801080": "电子", "801110": "家用电器", "801120": "食品饮料", "801130": "纺织服饰",
    "801140": "轻工制造", "801150": "医药生物", "801160": "公用事业", "801170": "交通运输",
    "801180": "房地产", "801200": "商贸零售", "801210": "社会服务", "801230": "综合",
    "801710": "建筑材料", "801720": "建筑装饰", "801730": "电力设备", "801740": "国防军工",
    "801750": "计算机", "801760": "传媒", "801770": "通信", "801780": "银行",
    "801790": "非银金融", "801880": "汽车", "801890": "机械设备", "801950": "煤炭",
    "801960": "石油石化", "801970": "环保", "801980": "美容护理",
}

_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://quote.eastmoney.com/"}
_DC_HOSTS = ("https://datacenter-web.eastmoney.com", "https://datacenter.eastmoney.com")
_DC_PARAMS = {"reportName": "RPT_INDUSTRY_FUNDFLOW", "columns": "ALL", "pageSize": 500,
              "sortColumns": "TRADE_DATE", "sortTypes": "-1"}


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False   # 本机系统代理对东财 TLS 握手失败，绕开
    s.headers.update(_HEADERS)
    return s


def _match_sw(name: str) -> str | None:
    for kw, sw in BOARD_RULES:
        if kw in name:
            return sw
    return None


def _dc_get(sess: requests.Session, params: dict) -> list[dict] | None:
    """datacenter 双主机请求；返回 result.data 列表或 None。"""
    for host in _DC_HOSTS:
        throttle(0.35)
        try:
            r = sess.get(host + "/api/data/v1/get", params=params, timeout=15)
            j = r.json()
            res = j.get("result")
            if res and res.get("data"):
                return res["data"]
            if j.get("message") and "不存在" not in str(j.get("message")):
                continue  # 报表级错误换主机再试一次无益，直接下一主机
        except Exception as e:  # noqa: BLE001 - 单源失败不拖垮全局
            log(f"[emflow] datacenter 请求失败({host.split('//')[1].split('.')[0]}): "
                f"{type(e).__name__}")
    return None


def _discover_names(sess: requests.Session, latest_date: str) -> dict[str, str]:
    """最新交易日单页全板块 → {BOARD_CODE: BOARD_NAME}。发现与历史解耦。"""
    rows = _dc_get(sess, {**_DC_PARAMS, "filter": f"(TRADE_DATE='{latest_date}')"})
    if not rows:
        return {}
    return {r["BOARD_CODE"]: r.get("BOARD_NAME") or "" for r in rows if r.get("BOARD_CODE")}


def _fetch_board_range(sess: requests.Session, bk: str, start: str) -> list[dict] | None:
    """单板块区间历史；解析失败/无数据返回 None。"""
    rows = _dc_get(sess, {**_DC_PARAMS,
                          "filter": f'(BOARD_CODE="{bk}")(TRADE_DATE>=\'{start}\')'})
    if not rows:
        return None
    out = []
    for r in rows:
        try:
            d = str(r.get("TRADE_DATE", ""))[:10]
            sm_net = float(r["SMALLDEAL_NET"])
            sm_ratio = float(r["SMALLDEAL_NET_RATIO"])
            main_net = float(r["NET_INFLOW"])
            main_ratio = float(r["NET_INFLOW_RATIO"])
            amt = main_net / (main_ratio / 100.0) if abs(main_ratio) >= 0.05 else None
            out.append({"date": d, "sm_net": sm_net, "sm_ratio": sm_ratio,
                        "main_net": main_net, "amt": amt})
        except (KeyError, ValueError, TypeError) as e:
            log(f"[emflow] {bk} 行解析跳过: {type(e).__name__}")
            continue
    return out or None


def _iso(d: str) -> str:
    """trade_dates 返回 YYYYMMDD，报表过滤器要 YYYY-MM-DD。"""
    d = str(d).strip()
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 and d.isdigit() else d


def _build_names(sess: requests.Session, cache_codes: dict[str, str]) -> dict[str, str]:
    """板块名发现：最新交易日面板优先（无数据回退前 2 个交易日）；
    全部失败回退缓存代码表（名称留空走规则匹配降级）。"""
    cal = trade_dates(start="2026-12-01")
    for d in reversed(cal[-3:]):
        names = _discover_names(sess, _iso(d))
        if names:
            return names
    log("[emflow] 发现面板不可用，沿用缓存代码表")
    return cache_codes


def _merge_rows(old: list[dict], new: list[dict]) -> list[dict]:
    """按日期只增不减合并；同日新值覆盖（与 get_or_fetch 合并语义一致）。"""
    idx = {r["date"]: r for r in old}
    for r in new:
        idx[r["date"]] = r
    return [idx[d] for d in sorted(idx)]


def _own_pct(vals: list[float]) -> float | None:
    """自身窗口分位：今日值在可用历史中的位置（样本不足 MIN_OWN_PCT 记 None）。"""
    if not vals or len(vals) < MIN_OWN_PCT:
        return None
    return round(float((np.array(vals) <= vals[-1]).mean()) * 100, 1)


def build() -> dict[str, Any]:
    t0 = time.time()
    cache_path = DATA / f"{CACHE_NAME}.json"
    cache: dict[str, Any] = {"meta": {"boards": {}}, "boards": {}}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 缓存损坏视为无缓存重抓
            log("[emflow] 缓存损坏，重建")
    cached_codes = {bk: b.get("name", "") for bk, b in (cache.get("boards") or {}).items()}

    sess = _session()
    names = _build_names(sess, cached_codes)
    boards_out: dict[str, dict] = {}
    unmapped: list[dict] = []
    ok = 0
    # 增量起点：全局缓存末日期前 1 天兜底；单板块各自缓存末日期前 1 天优先
    # （板块间发布节奏不同，全局起点会在落后板块留中间洞；agent-3 审查披露）。
    global_start = "2026-06-01"
    cache_dates = [r["date"] for b in (cache.get("boards") or {}).values()
                   for r in b.get("rows") or []]
    if cache_dates:
        global_start = (pd.Timestamp(max(cache_dates)) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    for bk, name in sorted(names.items()):
        sw = _match_sw(name)
        if sw is None:
            unmapped.append({"code": bk, "name": name})
            continue
        old = (cache.get("boards") or {}).get(bk, {}).get("rows") or []
        board_start = global_start
        if old:
            bd = max(r["date"] for r in old)
            board_start = (pd.Timestamp(bd) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        new = None
        for attempt in range(2):
            new = _fetch_board_range(sess, bk, board_start)
            if new is not None:
                break
        if new is None:
            if old:  # 抓取失败保留旧行，绝不清空
                boards_out[bk] = {"name": name, "sw": sw, "rows": old}
            continue
        rows = _merge_rows(old, new)
        boards_out[bk] = {"name": name, "sw": sw, "rows": rows}
        ok += 1
    if not boards_out:
        raise ValueError("东财板块资金流全部抓取失败")

    # 申万一级聚合：小单净额求和；成交额由净额/占比反推求和后算加权占比。
    by_sw: dict[str, dict[str, dict]] = {}
    for bk, b in boards_out.items():
        for r in b["rows"]:
            d = by_sw.setdefault(b["sw"], {})
            e = d.setdefault(r["date"], {"sm": 0.0, "amt": 0.0, "n": 0})
            e["sm"] += r["sm_net"]
            e["n"] += 1
            if r["amt"] is not None:
                e["amt"] += r["amt"]
    rows_out = []
    for sw, d in sorted(by_sw.items()):
        dates = sorted(d)
        sm_series = [d[x]["sm"] for x in dates]
        ratio_series = [(d[x]["sm"] / d[x]["amt"] * 100) if d[x]["amt"] > 0 else None
                        for x in dates]
        ratios = [v for v in ratio_series if v is not None]
        last5 = sm_series[-5:]
        rows_out.append({
            "code": sw, "name": _SW_NAMES.get(sw, sw),
            "sm_net_today_yi": round(sm_series[-1] / 1e8, 2),
            "sm_ratio_today": round(ratio_series[-1], 2) if ratio_series[-1] is not None else None,
            "sm_5d_yi": round(sum(last5) / 1e8, 2),
            "ratio_pct_own": _own_pct(ratios),
            "n_boards": d[dates[-1]]["n"],
            "n_days": len(dates),
        })
    rows_out.sort(key=lambda r: r["sm_5d_yi"], reverse=True)
    all_dates = sorted({r["date"] for b in boards_out.values() for r in b["rows"]})
    as_of = all_dates[-1] if all_dates else ""

    # 审计：对照交易日历只审覆盖不插值（AGENTS.md 规则 2/6）。
    audit = None
    try:
        cal = trade_dates(start="2026-01-01")
        audit = audit_presence(all_dates, cal, label="em_sector_flow")
        (DATA / AUDIT_NAME).write_text(json.dumps(audit, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - 审计失败不阻断产物
        log(f"[emflow] 审计失败: {type(e).__name__}: {e}")

    missing = sorted(set(_SW_NAMES) - set(by_sw))
    obj = {
        "meta": {
            "as_of": as_of,
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": "em datacenter RPT_INDUSTRY_FUNDFLOW（行业板块日频资金流）",
            "disclaimer": ("小单口径=东财小额单净流入，散户+游资拆单混合，非纯散户；"
                           "历史深度约 120 个交易日，仅短期脉冲参照，不作长期拥挤口径；"
                           "板块成交额由净额/净占比反推；东财行业板块→申万一级为关键词人工映射，"
                           "未匹配板块见 unmapped"),
            "n_boards_ok": ok,
            "unmapped": unmapped,
            "missing_sw": missing,
            "board_map": {bk: {"name": b["name"], "sw": b["sw"]}
                          for bk, b in boards_out.items()},
            "audit": audit,
        },
        "rows": rows_out,
    }
    cache["meta"]["boards"] = {bk: {"name": b["name"], "sw": b["sw"]}
                               for bk, b in boards_out.items()}
    cache["boards"] = boards_out
    cache["meta"]["as_of"] = as_of
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    stamp_collected(CACHE_NAME, source=obj["meta"]["source"],
                     collector="workbench.pipeline.build_sector_emflow", freq="D",
                     start=all_dates[0] if all_dates else None)
    log(f"[emflow] {ok} 板块抓取成功 / 未匹配 {len(unmapped)} / 申万缺 {len(missing)}"
        f" / 止于 {as_of}，耗时 {time.time()-t0:.0f}s")
    return obj


def main() -> None:
    obj = build()
    n, _ = write_json_js(OUT_NAME, obj, VAR)
    from workbench.pipeline.build_module_catalog import main as refresh_catalog
    refresh_catalog()
    log(f"[emflow] 输出 {OUT_NAME}.json/.js（{n} 字符），{len(obj['rows'])} 行业")


if __name__ == "__main__":
    main()
