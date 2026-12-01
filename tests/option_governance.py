# -*- coding: utf-8 -*-
"""期权专栏治理专项测试（零网络）：节流覆盖 / 合并只增不减 / 窗口清理边界 /
rebase 确定性 / 审计硬缺口判脏 / REGISTRY 覆盖与索引 L1L2。

运行：python -m tests.option_governance
对应整改清单 docs/OPTION_GOVERNANCE_RECTIFICATION.md R1/R2/R4/R5。
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import time
import types
import urllib.request
from pathlib import Path

import pandas as pd

import workbench.core as core
import workbench.option_core as oc

CAL2026 = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-01-01", "2026-12-31")]

CZCE_TXT = (
    "郑商所期权每日行情\n"
    "合约代码|昨结算|今开盘|最高价|最低价|今收盘|今结算|涨跌1|涨跌2|成交量(手)|持仓量|增减量|成交额(万元)|DELTA|隐含波动率|行权量\n"
    "SR609C6000|100|100|110|90|105|106|5|6|1000|5000|100|500|0.5|0.25|0\n"
    "合计|0|0|0|0|0|0|0|0|0|0|0|0|0|0|0\n"
)
SHFE_JSON = {"o_curinstrument": [
    {"INSTRUMENTID": "cu2612C70000", "CLOSEPRICE": "100", "SETTLEMENTPRICE": "101",
     "OPENINTEREST": "500", "OPENINTERESTCHG": "10", "VOLUME": "200"}]}
GFEX_JSON = {"data": [
    {"delivMonth": "si2612-C-7000", "close": "100", "clearPrice": "101",
     "openInterest": "500", "diffI": "10", "volumn": "200"}]}


class _Resp:
    def __init__(self, content=None, payload=None):
        self.content = content
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _mk(net, fn):
    def w(*a, **k):
        net.append(time.monotonic())
        return fn(*a, **k)
    return w


class _Harness:
    """安装零网络 mock + 临时路径 + 节流计数；退出时全部恢复。"""

    def __init__(self):
        self.net = []
        self.thr = []
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def __enter__(self):
        net, thr = self.net, self.thr
        root = self.root
        # 路径隔离
        self._saved = (oc.CHAIN, oc.EOD, oc.SSE_CACHE, oc.EM_CACHE, oc.DCE_CACHE,
                       oc.OWN_IV_CACHE, core.DATA, core._MANIFEST,
                       oc._CAL, oc._CZCE_SEEN, oc.throttle, urllib.request.urlopen,
                       sys.modules.get("akshare"), sys.modules.get("requests"))
        oc.CHAIN = root / "option_chain"
        oc.EOD = oc.CHAIN / "cache" / "eod"
        oc.SSE_CACHE = oc.CHAIN / "cache" / "sse"
        oc.EM_CACHE = oc.CHAIN / "cache" / "em"
        oc.DCE_CACHE = oc.CHAIN / "cache" / "dce"
        oc.OWN_IV_CACHE = root / "own_iv" / "cache"
        for p in (oc.CHAIN, oc.EOD, oc.SSE_CACHE, oc.EM_CACHE, oc.DCE_CACHE, oc.OWN_IV_CACHE):
            p.mkdir(parents=True, exist_ok=True)
        core.DATA = root
        core._MANIFEST = root / "_manifest.json"
        oc._CAL = None
        oc._CZCE_SEEN = None
        oc._STAMPED.clear()
        real_thr = core.throttle

        def counting_thr(*a, **k):
            thr.append(time.monotonic())
            return real_thr(*a, **k)

        oc.throttle = counting_thr
        # urllib（szse / cffex）：模拟连接失败，仍计一次请求
        def fake_urlopen(req, timeout=None):
            net.append(time.monotonic())
            raise ConnectionError("simulated")

        urllib.request.urlopen = fake_urlopen
        # requests（czce/shfe/gfex）
        fake_req = types.ModuleType("requests")

        def fake_get(url, **kw):
            net.append(time.monotonic())
            if "czce" in url:
                return _Resp(content=CZCE_TXT.encode("utf-8"))
            return _Resp(payload=SHFE_JSON)

        def fake_post(url, **kw):
            net.append(time.monotonic())
            return _Resp(payload=GFEX_JSON)

        fake_req.get, fake_req.post = fake_get, fake_post
        sys.modules["requests"] = fake_req
        # akshare
        ak = types.ModuleType("akshare")
        empty = pd.DataFrame()
        ak.calendar_trade_date_hist_sina = _mk(net, lambda: pd.DataFrame(
            {"trade_date": pd.to_datetime(CAL2026)}))
        ak.fund_etf_hist_sina = _mk(net, lambda symbol: pd.DataFrame(
            {"date": ["2026-11-26", "2026-11-27"], "close": [1.0, 1.1]}))
        ak.index_zh_daily_sina = _mk(net, lambda symbol: pd.DataFrame(
            {"date": ["2026-11-26", "2026-11-27"], "close": [4000.0, 4010.0]}))
        ak.option_risk_indicator_sse = _mk(net, lambda date: empty)
        ak.option_current_day_sse = _mk(net, lambda: empty)
        ak.option_current_day_szse = _mk(net, lambda: empty)
        ak.option_daily_stats_sse = _mk(net, lambda date: empty)
        ak.option_daily_stats_szse = _mk(net, lambda date: empty)

        def months(symbol):
            if symbol == "豆粕期权":
                return pd.DataFrame({"合约": ["m2612"]})
            return pd.DataFrame({"合约": []})

        ak.option_commodity_contract_sina = _mk(net, months)
        ak.option_commodity_contract_table_sina = _mk(net, lambda symbol, contract: pd.DataFrame([{
            "行权价": 3000, "看涨合约-最新价": 100, "看涨合约-持仓量": 500,
            "看涨合约-看涨期权合约": "m2612C3000", "看跌合约-最新价": 80,
            "看跌合约-持仓量": 400, "看跌合约-看跌期权合约": "m2612P3000"}]))
        sys.modules["akshare"] = ak
        return self

    def __exit__(self, *exc):
        (oc.CHAIN, oc.EOD, oc.SSE_CACHE, oc.EM_CACHE, oc.DCE_CACHE, oc.OWN_IV_CACHE,
         core.DATA, core._MANIFEST, oc._CAL, oc._CZCE_SEEN, oc.throttle,
         urllib.request.urlopen, old_ak, old_req) = self._saved
        if old_ak is not None:
            sys.modules["akshare"] = old_ak
        else:
            sys.modules.pop("akshare", None)
        if old_req is not None:
            sys.modules["requests"] = old_req
        else:
            sys.modules.pop("requests", None)
        self.tmp.cleanup()
        return False


def _intervals_ok(ts, min_gap=0.33):
    # 名义节流 0.35s；Windows time.sleep 计时粒度（~15.6ms）会早醒数毫秒，
    # 实测相邻间隔可低至 ~0.343s。容差 0.33s 吸收 OS 抖动，不放宽生产节流。
    ts = sorted(ts)
    return all(b - a >= min_gap for a, b in zip(ts, ts[1:]))


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    print("[1/6] 节流覆盖：throttle 次数 == 网络请求次数（mock，零网络）")
    with _Harness() as h:
        n0, t0 = len(h.net), len(h.thr)
        oc._trading_days(2026, 11)                      # 日历 1 请求
        oc.load_px("510050")                            # 标的收盘 1 请求
        oc.load_px("000300")
        check("日历+收盘价逐请求节流", len(h.net) - n0 == 3 and len(h.thr) - t0 == 3,
              f"net={len(h.net)-n0} thr={len(h.thr)-t0}")
        n0, t0 = len(h.net), len(h.thr)
        import workbench.pipeline.build_option_chain as bc
        bc._build_day("2026-11-27", {}, force=True)     # 6 源请求
        check("_build_day 六源+CFFEX 重试全节流", len(h.net) - n0 == 7 and len(h.thr) - t0 == 7,
              f"net={len(h.net)-n0} thr={len(h.thr)-t0}")
        n0, t0 = len(h.net), len(h.thr)
        bc._backfill_commodity(["2026-11-26"])          # 三所 3 请求
        check("backfill 单日三所节流", len(h.net) - n0 == 3 and len(h.thr) - t0 == 3,
              f"net={len(h.net)-n0} thr={len(h.thr)-t0}")
        n0, t0 = len(h.net), len(h.thr)
        oc.dce_rows("2026-11-27")                       # 9 月份清单 + 1 快照
        check("DCE 月份清单+快照节流", len(h.net) - n0 == 10 and len(h.thr) - t0 == 10,
              f"net={len(h.net)-n0} thr={len(h.thr)-t0}")
        n0, t0 = len(h.net), len(h.thr)
        oc.contract_registry()
        oc.official_oi_stats("2026-11-27")
        check("合约清单+持仓汇总节流", len(h.net) - n0 == 4 and len(h.thr) - t0 == 4,
              f"net={len(h.net)-n0} thr={len(h.thr)-t0}")
        check("全程 throttle==请求", len(h.thr) == len(h.net),
              f"thr={len(h.thr)} net={len(h.net)}")
        check("顺序请求间隔≥0.35s", _intervals_ok(h.net), "存在间隔<0.35s")

    print("[2/6] 并发池相邻请求间隔≥0.35s（6 worker 实测）")
    with _Harness() as h:
        oc._trading_days(2026, 11)
        h.net.clear()
        h.thr.clear()
        import workbench.pipeline.build_option_chain as bc
        from concurrent.futures import ThreadPoolExecutor
        days = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"]
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(lambda d: bc._build_day(d, {}, force=True), days))
        check("并发 28 请求全节流（4 日 × 7）", len(h.thr) == len(h.net) == 28,
              f"thr={len(h.thr)} net={len(h.net)}")
        check("并发相邻间隔≥0.35s", _intervals_ok(h.net),
              f"min={min((b-a for a,b in zip(sorted(h.net),sorted(h.net)[1:])), default=0):.3f}")

    print("[3/6] 合并只增不减")
    with _Harness() as h:
        oc._czce_note_seen("SR609@2026", "2026-11-27")
        oc._czce_note_seen("SR609@2026", "2026-11-28")
        check("首见登记取更早（晚到不覆盖）", oc.czce_first_seen("SR609@2026") == "2026-11-27",
              str(oc.czce_first_seen("SR609@2026")))
        oc._czce_note_seen("SR609@2026", "2026-11-20")
        check("首见登记更早可前移", oc.czce_first_seen("SR609@2026") == "2026-11-20")
        # backfill 合并保留既有 cffex 行
        oc.write_eod("2026-11-26", [{"date": "2026-11-26", "underlying": "000852",
                                     "expiry": "2026-12-18", "cp": "C", "strike": 6000,
                                     "iv": 20.0, "close": 100, "oi": 1, "oi_chg": 0,
                                     "volume": 1, "src": "cffex", "mode": "eod"}], {}, {})
        import workbench.pipeline.build_option_chain as bc
        bc._backfill_commodity(["2026-11-26"])
        obj = oc.read_eod("2026-11-26")
        srcs = {r["src"] for r in obj["rows"]}
        check("backfill 合并保留 cffex 历史", "cffex" in srcs and {"czce", "shfe", "gfex"} <= srcs,
              str(srcs))
        # rebase 不削行
        rows = [{"date": "2026-11-27", "underlying": "cu", "expiry": "2026-12-25",
                 "cp": cp, "strike": K, "iv": None, "close": c, "oi": 10, "oi_chg": 1,
                 "volume": 5, "src": "shfe", "mode": "eod"}
                for cp, K, c in (("C", 70000, 100), ("P", 70000, 90),
                                 ("C", 72000, 60), ("P", 72000, 120))]
        n_before = len(rows)
        fwd = oc.apply_forwards(rows, {}, "2026-11-27")
        check("rebase 行数不变", len(rows) == n_before and fwd.get("cu"),
              f"n={len(rows)} fwd={bool(fwd.get('cu'))}")

    print("[4/6] 窗口清理边界（120 日 / 代表品种全历史）")
    with _Harness() as h:
        dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-01", periods=200)]
        cutoff = dates[-120]
        pre = [d for d in dates if d < cutoff][:4]
        fixtures = {
            pre[0]: [{"src": "cffex", "underlying": "000852"}],          # 股指历史 → 留
            pre[1]: [{"src": "czce", "underlying": "SR"}],               # 代表品种 → 留
            pre[2]: [{"src": "czce", "underlying": "AP"}],               # 非代表窗口层 → 删
            pre[3]: [{"src": "sse", "underlying": "510050"}],            # ETF 窗口层 → 删
        }
        for d, rows in fixtures.items():
            (oc.EOD / f"{d}.json").write_text(json.dumps({"date": d, "rows": rows}), encoding="utf-8")
        inwin = dates[-1]
        (oc.EOD / f"{inwin}.json").write_text(
            json.dumps({"date": inwin, "rows": [{"src": "czce", "underlying": "AP"}]}), encoding="utf-8")
        import workbench.pipeline.build_option_chain as bc
        n = bc._prune(dates)
        check("清理 2 个窗口层过期文件", n == 2, f"n={n}")
        check("股指/代表品种历史保留", (oc.EOD / f"{pre[0]}.json").exists()
              and (oc.EOD / f"{pre[1]}.json").exists())
        check("非代表/ETF 过期清理", not (oc.EOD / f"{pre[2]}.json").exists()
              and not (oc.EOD / f"{pre[3]}.json").exists())
        check("窗口内非代表保留", (oc.EOD / f"{inwin}.json").exists())
        # clone 首跑自动回填触发判据（main: auto_hist = not any(d < window[0] for d in eod_dates())）
        window0 = dates[-120]
        has_pre = any(d < window0 for d in oc.eod_dates())
        check("有窗口前历史→不触发自动回填", has_pre is True, str(oc.eod_dates()[:2]))
        for d in oc.eod_dates():
            if d < window0:
                (oc.EOD / f"{d}.json").unlink()
        auto_hist = not any(d < window0 for d in oc.eod_dates())
        check("空窗口前历史→触发自动回填", auto_hist is True)
        # 老用户窗口前历史中段硬缺口 → repair 重跑也自愈（_pre_window_hard_gaps）
        cal8 = [d.replace("-", "") for d in dates[:80]]
        hole = set(dates[30:45])                       # 15 交易日中段缺口
        for d in dates[:80]:
            if d in hole:
                continue
            (oc.EOD / f"{d}.json").write_text(
                json.dumps({"date": d, "rows": [{"src": "cffex", "underlying": "000852"}]}),
                encoding="utf-8")
        ng = bc._pre_window_hard_gaps(window0, cal=cal8)
        check("窗口前中段硬缺口检出", ng >= 1, f"ng={ng}")
        for d in hole:
            (oc.EOD / f"{d}.json").write_text(
                json.dumps({"date": d, "rows": [{"src": "cffex", "underlying": "000852"}]}),
                encoding="utf-8")
        check("缺口补齐后硬缺口归零", bc._pre_window_hard_gaps(window0, cal=cal8) == 0)

    print("[5/6] 离线 rebase/远期合成确定性（同输入两跑哈希一致）")
    ocal = oc._CAL
    oc._CAL = list(CAL2026)          # 预置日历，杜绝到期日计算触发网络
    rows = [{"date": "2026-11-27", "underlying": "cu", "expiry": "2026-12-25",
             "cp": cp, "strike": K, "iv": None, "close": c, "oi": 10, "oi_chg": 1,
             "volume": v, "src": "shfe", "mode": "eod"}
            for cp, K, c, v in (("C", 70000, 100, 50), ("P", 70000, 90, 40),
                                ("C", 72000, 60, 30), ("P", 72000, 120, 20),
                                ("C", 68000, 150, 60), ("P", 68000, 70, 10))]

    def run_hash():
        rs = copy.deepcopy(rows)
        fwd = oc.apply_forwards(rs, {"cu": 71000.0}, "2026-11-27")
        blob = json.dumps({"fwd": fwd, "iv": [r["iv"] for r in rs]}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    h1, h2 = run_hash(), run_hash()
    check("rebase 两跑哈希一致", h1 == h2, f"{h1[:12]} vs {h2[:12]}")
    e1 = oc.czce_expiry_new(2027, 9)
    e2 = oc.czce_expiry_new(2027, 9)
    oc._CAL = ocal
    check("郑商所新规则到期日确定性", e1 == e2 and e1 is not None, str(e1))

    print("[6/6] 审计硬缺口判脏 + REGISTRY 覆盖")
    import workbench.entry.start_site as ss
    import workbench.verify as V
    step = next(s for s in ss.STEPS if s["key"] == "option_chain")
    check("option_chain 步登记 audit", step.get("audit") == "option_eod_audit.json",
          str(step.get("audit")))
    with tempfile.TemporaryDirectory() as tmp:
        odata = ss.DATA
        ss.DATA = tmp
        (Path(tmp) / "option_eod_audit.json").write_text(
            json.dumps({"hard_gaps": [{"start": "2025-09-01", "end": "2025-09-10", "n": 8}]}),
            encoding="utf-8")
        try:
            check("eod 硬缺口计数", ss._audit_hard_gaps(step) == 1)
            ocal, olcd, oprobe = ss._calendar, ss.last_closed_trade_day, step["probe"]
            ss._calendar = lambda: ["20261126", "20261127"]
            ss.last_closed_trade_day = lambda: "2026-11-27"
            step["probe"] = lambda: "2026-11-27"
            try:
                plan, rows, _ = ss.build_plan(only=("option_chain",), ignore_attempts=True)
                row = next(r for r in rows if r["key"] == "option_chain")
                check("日期新鲜仍因硬缺口判脏", row["run"] and "硬缺口" in row["why"], str(row))
            finally:
                ss._calendar, ss.last_closed_trade_day, step["probe"] = ocal, olcd, oprobe
        finally:
            ss.DATA = odata

    opt_keys = ["option_eod", "option_src_czce", "option_src_shfe",
                "option_src_gfex", "option_src_sse", "option_src_dce"]
    check("REGISTRY 含 6 期权键", all(k in V.BY_KEY for k in opt_keys),
          str([k for k in opt_keys if k not in V.BY_KEY]))
    check("期权键 step 归属 option_chain", all(V.BY_KEY[k].get("step") == "option_chain"
          for k in opt_keys if k in V.BY_KEY))
    bad_ref = []
    for k in opt_keys:
        rf = V.BY_KEY.get(k, {}).get("refetch")
        if rf:
            import importlib
            try:
                m = importlib.import_module(rf[0])
                if not callable(getattr(m, rf[1], None)):
                    bad_ref.append(k)
            except Exception:
                bad_ref.append(k)
    check("期权 refetch 函数可导入", not bad_ref, str(bad_ref))
    # 索引产物若已生成（重建后），做零网络 L1/L2；未生成则跳过（首跑前）
    cal = None
    calp = core.DATA / "_trade_calendar.csv"
    if calp.exists():
        today = time.strftime("%Y%m%d")
        cal = [d for d in pd.read_csv(calp)["trade_date"].astype(str).tolist() if d <= today]
    checked = 0
    for k in opt_keys:
        e = V.BY_KEY.get(k)
        if not e or not (core.DATA / e["file"]).exists():
            continue
        s, _ = V.load_entry(e)
        v1, r1, s = V.check_l1(e, s)
        v2, r2, _ = V.check_l2(e, s, cal, True)
        check(f"索引 {k} L1/L2 非 FAIL", "FAIL" not in (v1, v2), f"{v1}/{v2} {r1+r2}")
        checked += 1
    if not checked:
        print("  SKIP  索引产物尚未生成（重建后复核 L1/L2）")

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
