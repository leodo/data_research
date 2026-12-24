# -*- coding: utf-8 -*-
"""
两融余额增速、平均维持担保比例与担保比例-指数背离度（公开数据自算）
====================================================================
数据源：akshare.stock_margin_account_info()（沪深两融账户统计，2012-09 起日更，
        接口一次返回全历史，属于"B 类"，整抓即吸收最新数据，无需增量）
        akshare.index_zh_daily_sina('sh000001')（上证综指日线，仅用于背离度对照）

输出：data/mood_margin.csv
  date                日期
  margin_bal          融资余额（亿元）
  growth_60d          融资余额相对 60 个交易日前的增速（%）
  investor_liab       有融资融券负债的投资者数量（名，户均口径的分母）
  bal_per_liab        户均融资余额（万元/户）= 融资余额 / 有负债投资者数量
  bal_per_liab_pct    户均融资余额的滚动 5 年分位（0-100，min_periods=250）
  balance_ratio       两融余额占 A 股流通市值比重（%）[源字段 BALANCE_RATIO]
  trade_amt_ratio     两融交易额占 A 股交易额比重（%）[源字段 TRADE_AMT_RATIO]
  part_rate           两融账户参与率（%）= 参与交易的投资者 ÷ 两融投资者总数
  per_chg60           户均融资余额 60 日变化率（%），水平无关的加杠杆强度
  maintenance_ratio   平均维持担保比例（%）
  sh_close            上证综指收盘点位
  mid_750             担保比例 750 交易日滚动中枢（%）
  safety_gap          安全垫缺口（百分点）= mid_750 − maintenance_ratio
  mnt_chg20           维持担保比例 20 交易日变化（百分点）
  idx_chg20           上证综指 20 交易日涨跌（%）
  divergence          [保留供对照，已不作面板主序列] 背离度（百分点）
                      = mnt_chg20 − 滚动回归预测值，预测来自
                      mnt_chg20 ~ a + b*idx_chg20，750 交易日滚动窗口
                      （min_periods=250），仅用当日及以前数据，无前视偏差

口径说明：融资余额增速反映杠杆资金进出速度，快速上行通常对应情绪亢奋、
         快速下行对应去杠杆/风险偏好收缩；维持担保比例是杠杆安全垫，
         越低越接近强平压力区。担保比例本身与指数涨跌高度同向（市值/负债的
         机械联动），主图用双轴叠加观察同步性。

         户均融资余额（2026-12-01 新增）是公开数据里唯一能刻画「杠杆压在谁身上」
         的粒度：融资余额 ÷ 有融资融券负债的投资者数量。它替代了不可得的
         「两融单笔委托金额分布」——交易所与中证数据只披露汇总金额与户数，
         没有任何「笔数」或「单笔金额」字段（考证见
         docs/research/margin_retail_indicator_review.md）。户均余额抬升=单户融入更多
         （大户加杠杆或存量户加仓），回落=去杠杆或新开户摊薄。历史极值
         2015-06-08 为 171.15 万元/户，崩后三个月回落至 103 万元/户。
         因名义规模随 A 股总市值长期上移，阈值不用固定百分数，改用滚动 5 年分位。
         该序列起点为 2015-05-20 —— 中证数据自此才开始披露投资者户数，
         更早只有融资余额、没有户数，户均无法回补。
         【2026-12-01 二次复核：户均不再单独出卡】分子（融资余额）与分母（有负债
         户数）同向周期、部分对冲，剩下的主要是名义规模与两融客户结构变迁，曲线
         被近年主导（top5% 有 106 天落在 2026 年），2025-04-07 那个大底还落在 77.6
         分位——把底读成顶。同源的 trade_amt_ratio 顶底区分度 65（顶 82/底 17），
         户均只有 53，故卡片改用 trade_amt_ratio，户均列保留在 CSV 供对照。

         两个占比字段（2026-12-01 新增）是这批数据里唯一免疫名义漂移的口径：
         分子分母同为「元」，市场总市值的长期增长被约掉，跨时代可比。
         trade_amt_ratio（两融交易额占 A 股交易额）是日频流量比，顶底最干净：
         顶均 82 分位、底均 17 分位（滚动 3 年标尺，7 个大底无一误判为顶）。
         balance_ratio（两融余额占流通市值）虽同为占比，但分母在暴跌中塌陷更快，
         存量滞后去化会造成「底部反而高分位」的机械失真，实测底均 67 > 顶均 61，
         方向反了，故只作 CSV 参照、不出卡。

         副图用「安全垫缺口」的水平口径：gap = 近 3 年滚动中枢 − 当前值，
         正值=安全垫偏薄、强平压力上升。之所以不用「20 日变化的回归残差」，
         是因为差分把最有信息量的绝对水平差分掉了：实测该残差在 8 个历史
         大底的平均分位 85、在 5 个顶部平均 98（方向反了），而水平缺口在
         底部 94、顶部 49，区分度 +45。滚动中枢而非全历史均值，是为了避免
         担保比例中枢长期上移造成的口径漂移。三者均为结构观察指标，不计入综合情绪分。
"""
import pandas as pd
import requests

from workbench.config import MARGIN_GROWTH_WIN
from workbench.core import DATA, TODAY, log, retry, stamp_manifest, throttle

OUT = DATA / "mood_margin.csv"


CHG_WIN = 20      # 变化窗口（交易日）
REG_WIN = 750     # 滚动回归窗口（约 3 年）
REG_MIN = 250     # 回归最小样本（约 1 年）
GAP_WIN = 750     # 安全垫缺口的滚动中枢窗口（约 3 年）
GAP_MIN = 250     # 中枢最小样本（约 1 年）
PER_WIN = 1250    # 户均融资余额滚动分位窗口（约 5 年）
PER_MIN = 250     # 分位最小样本（约 1 年）


def fetch_index_close() -> "pd.Series":
    """上证综指收盘（akshare index_zh_daily_sina），失败返回空 Series 不拖垮两融主链。"""
    import akshare as ak
    try:
        d = ak.index_zh_daily_sina(symbol="sh000001")
        s = pd.to_numeric(d.set_index("date")["close"], errors="coerce")
        s.index = pd.to_datetime(s.index)
        return s[~s.index.duplicated(keep="last")].sort_index()
    except Exception as e:
        log(f"  [sh000001] 抓取失败，背离度将跳过: {type(e).__name__}: {e}")
        return pd.Series(dtype=float)


def calc_divergence(mnt: pd.Series, sh: pd.Series) -> pd.DataFrame:
    """担保比例20日变化 与 指数20日涨跌 的滚动回归残差，只产出有完整历史的日期。"""
    joined = pd.concat(
        [mnt.rename("mnt"), sh.rename("idx")], axis=1, sort=True
    ).sort_index()
    joined["idx"] = joined["idx"].ffill()   # 指数日更、两融 T+1，末日对齐用前值
    dm = joined["mnt"].diff(CHG_WIN)
    di = joined["idx"].pct_change(CHG_WIN) * 100
    cov = di.rolling(REG_WIN, min_periods=REG_MIN).cov(dm)
    var = di.rolling(REG_WIN, min_periods=REG_MIN).var()
    beta = cov / var
    alpha = dm.rolling(REG_WIN, min_periods=REG_MIN).mean() - beta * di.rolling(
        REG_WIN, min_periods=REG_MIN).mean()
    div = dm - (alpha + beta * di)
    return pd.DataFrame({
        "sh_close": joined["idx"],
        "mnt_chg20": dm,
        "idx_chg20": di,
        "divergence": div,
    })


def calc_safety_gap(mnt: pd.Series) -> pd.DataFrame:
    """担保比例相对近 3 年滚动中枢的安全垫缺口（水平口径）。

    强平压力取决于安全垫的绝对水平，而非「变化是否超预期」。用滚动中枢而非
    全历史均值，避免担保比例中枢长期上移带来的口径漂移；只用当日及以前数据，
    无前视偏差。gap = 中枢 − 当前值，正值=安全垫偏薄、压力上升。
    """
    mid = mnt.rolling(GAP_WIN, min_periods=GAP_MIN).mean()
    return pd.DataFrame({
        "mid_750": mid,
        "safety_gap": mid - mnt,
    })


def calc_per_liab(bal: pd.Series, n_liab: pd.Series) -> pd.DataFrame:
    """户均融资余额（万元/户）及其滚动 5 年分位。

    bal 为融资余额（亿元），n_liab 为「有融资融券负债的投资者数量」（名）。
    分母用「有负债的投资者」而非全部两融账户，是因为无负债账户的融资余额为 0，
    计入分母会把户均系统性稀释；有负债户才真正代表当前在加杠杆的人群。

    户数缺失或为 0 的日期置空（不做前值填充，避免把上次分母套到新余额上）。
    分位用滚动窗口而非 expanding：名义规模随 A 股总市值长期上移，expanding
    分位会让近年数值先天偏高，滚动窗口只与相近时代比较。
    """
    n = n_liab.where(n_liab > 0)
    per = bal * 1e8 / n / 1e4
    pct = per.rolling(PER_WIN, min_periods=PER_MIN).rank(pct=True) * 100
    return pd.DataFrame({
        "investor_liab": n_liab,
        "bal_per_liab": per,
        "bal_per_liab_pct": pct,
    })


URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT = "RPTA_WEB_MARGIN_DAILYTRADE"
# 直连该接口取全部列。akshare 的封装只保留 13 列，把两个「占比」字段裁掉了，
# 而这两个恰恰是免疫名义漂移、跨时代可比的口径（见模块 docstring 的复核说明）。
RAW_MAP = {
    "STATISTICS_DATE": "日期",
    "FIN_BALANCE": "融资余额",
    "LOAN_BALANCE": "融券余额",
    "FIN_BUY_AMT": "融资买入额",
    "LOAN_SELL_AMT": "融券卖出额",
    "PERSONAL_INVESTOR_NUM": "个人投资者数量",
    "ORG_INVESTOR_NUM": "机构投资者数量",
    "INVESTOR_NUM": "参与交易的投资者数量",
    "MARGINLIAB_INVESTOR_NUM": "有融资融券负债的投资者数量",
    "AVG_GUARANTEE_RATIO": "平均维持担保比例",
    "BALANCE_RATIO": "两融余额占A股流通市值比重",
    "TRADE_AMT_RATIO": "两融交易额占A股交易额比重",
}


def pull_raw() -> pd.DataFrame:
    """直连东财两融账户统计（columns=ALL），节流 + 重试。

    与 build_holder_change 同模式：每页过 core.throttle()，失败按 retry 退避。
    返回中文列名的 DataFrame；任何一页拿不到就抛异常，由 fetch() 降级回 akshare。
    """
    params = {"reportName": REPORT, "columns": "ALL", "pageSize": "500",
              "sortColumns": "STATISTICS_DATE", "sortTypes": "1",
              "source": "WEB", "client": "WEB"}
    rows, pages, page = [], 0, 1
    while page <= 100:
        params["pageNumber"] = str(page)

        def pull_page(p=page):
            throttle()
            r = requests.get(URL, params={**params, "pageNumber": str(p)}, timeout=30,
                             headers={"User-Agent": "Mozilla/5.0",
                                      "Referer": "https://data.eastmoney.com/"})
            r.raise_for_status()
            return r.json().get("result") or {}

        res = retry(pull_page, attempts=3, base=0.8, factor=1.0, max_sleep=0.8,
                    on_retry=lambda i, e: log(
                        f"    [margin] 第{page}页第{i+1}次失败 {type(e).__name__}"))
        data = res.get("data") or []
        rows.extend(data)
        pages = int(res.get("pages") or 0)
        if not data or page >= pages:
            break
        page += 1
    if len(rows) < 100:
        raise ValueError(f"仅取到 {len(rows)} 行，疑似接口异常")
    d = pd.DataFrame(rows).rename(columns=RAW_MAP)
    d["date"] = pd.to_datetime(d["日期"]).dt.normalize()
    for c in d.columns:
        if c not in ("日期", "date"):
            d[c] = pd.to_numeric(d[c], errors="coerce")
    return d.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)


def calc_retail(d: pd.DataFrame) -> pd.DataFrame:
    """散户维度的两个口径（2026-12-01 新增）。

    part_rate  = 参与交易的投资者数量 ÷ 两融投资者总数（个人户 + 机构户）×100
                  ── 「今天有多少比例的两融账户在动用杠杆」，是公开数据里唯一能切出
                  「散户参与广度」的口径。分母是户数、分子也是户数，天然免疫名义漂移。
    per_chg60  = 户均融资余额 60 日变化率（%）── 「每户加了多少」，水平无关的强度口径。

    实测（滚动3年分位，顶 5 样本 / 底 7 样本）：part_rate 顶均 78.2 / 底均 25.5，
    区分度 52.7，高分位组未来 60 日 −4.79%（唯一方向像样的散户候选）；per_chg60
    顶均 73.7 / 底均 26.2、区分度 47.5。对照：两融开户潮（60 日新增户数/总户数）
    只有 17.6 —— 开户滞后于行情，顶部时往往还没开完；「户数增速 − 余额增速」更是
    方向反了（23.4 / 73.2），因为暴跌时余额跌得比户数快，它实际是余额增速的镜像。
    """
    total = (pd.to_numeric(d["个人投资者数量"], errors="coerce") * 1e4
             + pd.to_numeric(d["机构投资者数量"], errors="coerce"))
    n_active = pd.to_numeric(d["参与交易的投资者数量"], errors="coerce")
    part = (n_active / total.where(total > 0) * 100).clip(0, 100)
    per = (pd.to_numeric(d["融资余额"], errors="coerce") * 1e8
           / pd.to_numeric(d["有融资融券负债的投资者数量"], errors="coerce")
           .where(lambda x: x > 0) / 1e4)
    return pd.DataFrame({
        "part_rate": part,
        "per_chg60": per.pct_change(60) * 100,
    })


def fetch():
    """优先直连全字段（含两个占比），失败降级 akshare（缺占比列，卡片自动跳过）。"""
    try:
        d = pull_raw().set_index("date")
    except Exception as e:
        log(f"  [margin] 直连取数失败（{type(e).__name__}: {e}），降级 akshare（无占比列）")
        import akshare as ak
        d = ak.stock_margin_account_info()
        d["date"] = pd.to_datetime(d["日期"])
        d = d.sort_values("date").set_index("date")

    bal = pd.to_numeric(d["融资余额"], errors="coerce")
    mnt = pd.to_numeric(d["平均维持担保比例"], errors="coerce")
    n_liab = pd.to_numeric(d["有融资融券负债的投资者数量"], errors="coerce")
    growth = (bal / bal.shift(MARGIN_GROWTH_WIN) - 1.0) * 100

    out = pd.DataFrame({
        "margin_bal": bal,
        "growth_60d": growth,
        "maintenance_ratio": mnt,
    })
    out = out.join(calc_per_liab(bal, n_liab), how="left")
    for col, src in (("balance_ratio", "两融余额占A股流通市值比重"),
                     ("trade_amt_ratio", "两融交易额占A股交易额比重")):
        out[col] = pd.to_numeric(d[src], errors="coerce") if src in d.columns else float("nan")
    out = out.join(calc_retail(d), how="left")
    extra = calc_divergence(mnt, fetch_index_close())
    out = out.join(extra, how="left")
    out = out.join(calc_safety_gap(mnt), how="left")
    out = out[out.index <= TODAY].dropna(subset=["margin_bal"])
    return out


def main():
    df = fetch()
    # 2026-12-18 agent-1 P1：整表覆盖加覆盖度守卫（源降级部分历史时保留旧缓存）。
    if OUT.exists():
        try:
            _old = pd.read_csv(OUT, index_col=0, parse_dates=True)
            if len(_old) and df.index.max() < _old.index.max():
                log(f"[margin] 源覆盖倒退（新末 {df.index.max().date()} < 旧缓存末 {_old.index.max().date()}），保留旧缓存")
                return
        except Exception as e:
            log(f"[margin] 覆盖度守卫读取旧缓存失败，按新数据覆盖：{type(e).__name__}")
    df.to_csv(OUT, date_format="%Y-%m-%d")
    stamp_manifest("margin", source="em stock_margin_account_info",
                   collector="workbench.pipeline.build_margin.main",
                   start=str(df.index.min().date()))
    log(f"输出 {OUT.name}：{len(df)} 行，{df.index.min().date()} ~ {df.index.max().date()}")
    log(f"融资余额 {df['margin_bal'].iloc[-1]:.2f} 亿；"
        f"{MARGIN_GROWTH_WIN}日增速 {df['growth_60d'].iloc[-1]:.2f}%；"
        f"平均维持担保比例 {df['maintenance_ratio'].iloc[-1]:.2f}%")
    if "bal_per_liab" in df and df["bal_per_liab"].notna().any():
        last = df[df["bal_per_liab"].notna()].iloc[-1]
        pct = last.get("bal_per_liab_pct")
        pct_txt = f"，滚动5年分位 {pct:.1f}%" if pd.notna(pct) else "，滚动5年分位不足样本"
        log(f"户均融资余额：{last.name.date()} = {last['bal_per_liab']:.2f} 万元/户"
            f"（有负债投资者 {last['investor_liab']:.0f} 名）{pct_txt}")
    if "safety_gap" in df and df["safety_gap"].notna().any():
        last = df[df["safety_gap"].notna()].iloc[-1]
        log(f"安全垫缺口：末日 {last.name.date()} = {last['safety_gap']:.2f}pp"
            f"（担保比例 {last['maintenance_ratio']:.2f}% vs 近3年中枢 {last['mid_750']:.2f}%）")
    if "divergence" in df and df["divergence"].notna().any():
        last = df[df["divergence"].notna()].iloc[-1]
        log(f"[对照] 变化回归残差：末日 {last.name.date()} = {last['divergence']:.2f}pp"
            f"（同期担保比例20日变化 {last['mnt_chg20']:.2f}pp、上证综指20日 {last['idx_chg20']:.2f}%）")


if __name__ == "__main__":
    main()
