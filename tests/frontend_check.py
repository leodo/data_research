# -*- coding: utf-8 -*-
"""前端/静态服务轻量回归：用源码断言锁住 W1b 的几类“易复发”缺陷。

不替代浏览器手工验收；只防止把已修的生命周期/超时逻辑改回去。
运行：python -m tests.frontend_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def main() -> int:
    s = Suite("frontend check")

    s.section("1/7 静态服务端口复用")
    serve = read("workbench/entry/serve.py")
    s.check("serve 与 start_site 一致（Windows 不复用）",
            'allow_reuse_address = (os.name != "nt")' in serve)

    s.section("2/7 主题按钮不累积监听器")
    vix = read("web/vix.js")
    s.check("vix 用 onclick 覆盖主题", "tt.onclick" in vix)
    s.check("vix 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in vix)
    ind = read("web/indicators.html")
    s.check("indicators 用 onclick 覆盖主题", "tt.onclick" in ind)
    s.check("indicators 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in ind)

    s.section("3/7 图表 dispose / resize")
    s.check("indicators 有 disposeCharts", "function indicatorsDisposeCharts" in ind)
    s.check("indicators render 前 dispose",
            "indicatorsDisposeCharts();\n    app.innerHTML" in ind)
    daily = read("web/daily.js")
    s.check("daily 有 disposeCharts", "function dailyDisposeCharts" in daily)
    s.check("daily render 前 dispose", "dailyDisposeCharts();\n    var h" in daily)
    s.check("daily 有 resize 监听", 'addEventListener("resize"' in daily)
    s.check("RSI 用 ChartRegistry", "ChartRegistry.add" in read("web/rsi_breadth_card.js")
            and "ChartRegistry.dispose" in read("web/rsi_breadth_card.js"))
    s.check("mood/option 缺字段守卫",
            "assertShape(window.MOOD_DATA" in read("web/mood.js")
            and "assertShape(D, [\"meta\", \"chains\", \"schema_version\"])" in read("web/option.js"))

    s.section("4/7 轮询超时与加载令牌")
    opt = read("web/option.js")
    s.check("option 轮询有 AbortController", "AbortController" in opt)
    s.check("option 轮询有超时", "12000" in opt)
    s.check("option 有 visibilitychange", "visibilitychange" in opt)
    s.check("option 由 startPolling 管理定时器", "function startPolling" in opt)
    s.check("option eod 15s 超时", "15000" in opt and "ensureDay" in opt)
    s.check("daily 有 loadSeq 令牌", "loadSeq" in daily)
    s.check("daily 加载有超时", "15000" in daily)

    s.section("5/7 期指持仓：净持仓方向词与多空拆解")
    fut = read("web/futures.js")
    s.check("净持仓水平统一走 netLevel", "function netLevel(" in fut and "esc(netLevel(x.net_oi))" in fut)
    s.check("总览有多空总量拆解", "function grossPair(" in fut and "balanceBar(s.total_long, s.total_short)" in fut)
    s.check("表格净持仓不再直接写有符号数", 'esc(netLevel(o.net_oi))' in fut and 'esc(netLevel(x.net_oi))' in fut)
    s.check("多空拆解图 y 轴显示符号", "formatter: function (v) { return sgn(v); }" in fut)
    s.check("净变化四种方向明示", all(x in fut for x in ("净空增加", "净空减少", "净多增加", "净多减少")))
    s.check("净变化不再用收窄/扩大",
            not any(x in fut for x in ("净空收窄", "净空扩大", "净多扩大", "净多收窄")))
    home = read("web/index_home.js")
    s.check("首页净变化同一套词",
            "'净空减少'" in home and "'净多增加'" in home and "净空收窄" not in home)
    s.check("今日解读卡存在", 'id="interpretCard"' in read("web/futures.html")
            and "function renderInterpret(" in fut and "function interpAgo(" in fut)
    s.check("解读卡只描述净暴露", "净变化只说明净暴露" in fut and "套保 / 对冲" in fut)
    s.check("解读卡按两侧拆解", "function interpAction(" in fut and "function interpWhy(" in fut)
    s.check("会员行用 changePhrase", "changePhrase(net, chg)" in fut)
    s.check("表格净变化用 changePhrase",
            "changePhrase(o.net_oi, o.net_chg)" in fut and "changePhrase(x.net_oi, x.net_chg)" in fut)
    s.check("当日净变化大数字不带正负号",
            "futuresNum(Math.abs(s.total_net_chg))" in fut
            and "sgn(s.total_net_chg) + '<small>手</small>'" not in fut)
    s.section("6/7 A 股压力卡")
    vixhtml = read("web/vix.html")
    vixjs = read("web/vix.js")
    s.check("vix 加载 cn_stress.js",
            '<script src="../data/cn_stress.js"></script>' in vixhtml and
            vixhtml.find("cn_stress.js") < vixhtml.find("vix.js"))
    s.check("vix 有压力卡渲染",
            "function cnStressCard" in vixjs and "function cnStressRenderChart" in vixjs)
    s.check("压力卡图表进 dispose 注册",
            "charts.push(ch)" in vixjs and "cnStressRenderChart();" in vixjs)
    s.check("压力卡标注非抄底信号", "不是抄底信号" in vixjs)

    s.section("7/8 图表缩放一致性")
    cfm = read("web/confirm_cards.js")
    s.check("拐点确认三图共用 cfmZoom", cfm.count("dataZoom: cfmZoom(t, cfmStart(") == 3,
            str(cfm.count("dataZoom: cfmZoom(t, cfmStart(")))
    s.check("拐点确认滚轮缩放", "zoomOnMouseWheel: true" in cfm)
    s.check("拐点确认底部滑块", 'type: "slider"' in cfm)
    s.check("压力卡滚轮缩放 + 滑块",
            "zoomOnMouseWheel:true" in vixjs and 'type:"slider"' in vixjs)
    s.check("压力卡双 panel（上 level / 下广度）",
            "grid:[" in vixjs and "xAxis:[" in vixjs and 'name:"count"' in vixjs)
    s.check("压力卡 legend 颜色与系列一致",
            'itemStyle:{color:"#7c3aed"}' in vixjs and 'itemStyle:{color:"#2563eb"' in vixjs)
    s.check("期指趋势图显式滚轮缩放", "zoomOnMouseWheel: true" in read("web/futures.js"))
    s.check("期指趋势图含净空席位合计", "净空席位合计" in fut and "t.shortSum" in fut
            and "净空席位合计：净空 " in fut)

    s.section("8/9 默认全历史窗口")
    moodjs = read("web/mood.js")
    s.check("综合情绪分走势默认全历史",
            'dataZoom:dataZoomOpt({bottom:10,filterMode:"none",start:0})' in moodjs
            and "默认全历史 · 鼠标拖拽平移" in moodjs)
    s.check("全部分项/结构/信号卡默认全历史（adv_ratio / mcclellan / arms 例外）",
            "function isAllHistoryKey(k)" in moodjs
            and "var startPct = isAllHistoryKey(key) ? 0" in moodjs
            and "D.macro_order || Object.keys(D.macro_panels" in moodjs
            and "D.signal_order || Object.keys(D.signal_panels" in moodjs)
    s.check("麦克莱伦默认最近两年 + 区间按钮可覆盖",
            'if(k==="mcclellan") return false;' in moodjs
            and 'range==="all" ? recentYearsStart(dates, 2) : 0' in moodjs)
    s.check("阿姆氏指标默认最近两年 + 区间按钮可覆盖",
            'if(k==="arms") return false;' in moodjs
            and 'range==="all" ? recentYearsStart(dates, 2) : 0' in moodjs)
    s.check("麦克莱伦图辅助线走右轴（动能/宽度量级不同）",
            'var auxAxis = (key==="mcclellan")' in moodjs
            and "yAxisIndex:auxAxis?1:0" in moodjs
            and "右轴＝当日净广度" in moodjs)
    s.check("麦克莱伦解读并列动能分位与净广度分位",
            "function mccLevel(p)" in moodjs
            and "动能分位 vs 宽度分位" in moodjs
            and "前者是 EMA19−EMA39 的<b>动能</b>分位" in moodjs)
    s.check("麦克莱伦分位提示改为动能措辞",
            "（越高=短期动能越强；不是当日涨跌家数）" in moodjs)
    s.check("共振板与两融担保副图默认全历史",
            "dataZoom:dataZoomOpt({bottom:8,filterMode:\"none\",start:0})" in moodjs
            and "var startPct = 0;" in moodjs)
    s.check("全历史提示覆盖结构/信号卡",
            'if(isAllHistoryKey(k) && k!=="holder_change")' in moodjs
            and 'if(isAllHistoryKey(k) && k!=="below_net" && k!=="holder_change")' in moodjs)

    s.section("9/9 PCR 品种切换标签")
    s.check("PCR 标签状态变量", "var pcrActive = \"all\"" in moodjs)
    s.check("PCR 三标签渲染", '[["all","综合"],["hs300","沪深300"],["zz1000","中证1000"]]' in moodjs
            and 'data-pcr="'+'\''+'+v[0]+'+'\''+'"' in moodjs)
    s.check("PCR 切换函数", "function applyPcrVariant(key)" in moodjs)
    s.check("图表按当前标签渲染", 'panelByKey(k)' in moodjs and 'if(k==="pcr" && p && p.variants' in moodjs)
    s.check("PCR 切换复用同一渲染器",
            "var renderOneChart = null" in moodjs
            and "renderOneChart = function(key, id, p){" in moodjs
            and "function renderOneChart(" not in moodjs)
    s.check("PCR 切换不销毁图表实例",
            'typeof renderOneChart === "function"' in moodjs
            and "echarts.getInstanceByDom(chartEl)" not in moodjs)
    s.check("PCR 图表实例复用并全量替换配置",
            "var hadChart = !!echarts.getInstanceByDom(el)" in moodjs
            and "if(!hadChart) charts.push(ch2);" in moodjs
            and "}, true);" in moodjs)
    s.check("PCR 标签样式", ".pcr-tabs button.active" in read("web/mood.html"))

    s.section("10/10 暗盘行情切后台继续刷新")
    usjs = read("web/us.js")
    s.check("刷新门控只看视口（后台继续轮询）",
            "S.active = S.inView;" in usjs and "var on = S.inView;" in usjs)
    s.check("不再用可见性参与门控",
            'document.visibilityState !== "hidden" && S.inView' not in usjs)
    s.check("切回前台立即补询",
            'if(document.visibilityState !== "hidden") usPoll();' in usjs)
    s.check("后台不显示已暂停", "浏览器标签页不可见" not in usjs)
    s.check("页面说明为后台也记录", "切到后台也照常记录" in usjs)
    s.check("轮询在途去重", "if(!isActive() || S.inflight) return;" in usjs)
    s.check("K 线失败 30 秒退避", "S.candleFailCoin === coin" in usjs
            and "30 秒后自动重试" in usjs)
    s.check("K 线在途去重", "S.candleLoading" in usjs)

    s.section("11/11 ECharts 懒加载（W6 Phase C）")
    lazy = read("web/lib/lazy_echarts.js")
    s.check("懒加载器 Promise 化且只注入一次",
            "function ensure()" in lazy and "Promise" in lazy
            and "if (loading) return loading;" in lazy)
    s.check("加载失败有回退链（绝对路径 + 解析期同步 + 可重试）",
            'FALLBACK = "/vendor/echarts.min.js"' in lazy
            and "document.write" in lazy and "loading = null" in lazy)
    for page, page_js in (("mood.html", "mood.js"), ("sector.html", "")):
        html = read(f"web/{page}")
        s.check(f"{page} 不再阻塞加载 echarts",
                '<script src="../vendor/echarts.min.js"></script>' not in html)
        s.check(f"{page} 懒加载器先于页面脚本",
                'src="lib/lazy_echarts.js"' in html
                and html.find("lib/lazy_echarts.js") < html.find(page_js or "sector_crowding.js"))
    moodjs = read("web/mood.js")
    s.check("mood 图表初始化等待懒加载器",
            "lazyECharts" in moodjs and "renderChartsWithECharts" in moodjs
            and "moodChartsUnavailable" in moodjs)
    # 2026-12-18 拐点确认层空占位回归锁：mood.html 懒加载后卡片脚本执行时
    # window.echarts 未就绪，同步 init 静默跳过/抛错→空占位。三卡必须门控重绘。
    for card in ("confirm_cards", "factor_audit_cards", "rsi_breadth_card"):
        s.check(f"{card} 图表门控懒加载器就绪后重绘",
                "lazyECharts" in read(f"web/{card}.js")
                and "ensure().then" in read(f"web/{card}.js"))
    # 2026-12-18 复盘页回归锁：review.html 无 eager echarts，rvCharts 必须经懒加载门控；
    # rsi_breadth_card 不得再有 typeof echarts 早退（早退会挡住门控重绘）。
    s.check("review 页懒加载器接入且 rvCharts 门控重绘",
            "lib/lazy_echarts.js" in read("web/review.html")
            and "rvChartsLazy" in read("web/review.js")
            and "ensure().then" in read("web/review.js"))
    s.check("rsi_breadth_card 无 echarts 早退挡门控",
            'typeof echarts === "undefined") return' not in read("web/rsi_breadth_card.js"))
    sector = read("web/sector.html")
    s.check("sector 图表初始化等待懒加载器",
            "lazyECharts" in sector and "sectorWithCharts" in sector)
    s.check("sector 默认 summary + ?full=1 全量回退",
            "sector_crowding.js" in sector and "sector_crowding_full.js" in sector
            and "full=1" in sector)
    # 2026-12-18 lazy_echarts 扩展锁定：8 图表页 eager 1.03MB 阻塞加载改懒加载守卫，
    # review.html 无 echarts 消费直接删 tag。防回归：页面不得再引 eager vendor 标签。
    for page in ("cb", "daily", "futures", "indicators", "option", "us", "vix"):
        h = read(f"web/{page}.html")
        s.check(f"{page} 懒加载器接入且无 eager vendor 标签",
                "lib/lazy_echarts.js" in h
                and '<script src="../vendor/echarts.min.js"></script>' not in h)
    # 守卫重入函数存在性：懒加载守卫的 then(重入) 目标函数必须真实存在，防改名静默断链。
    _GUARD_FNS = {"cb": ("cbMk",), "daily": ("renderChart",), "futures": ("futuresInit",),
                  "indicators": ("drawMain", "drawFactors"), "option": ("draw",),
                  "us": ("initCharts",), "vix": ("cnStressRenderChart", "vixRenderCharts")}
    for page, fns in _GUARD_FNS.items():
        blob = read(f"web/{page}.html")
        js_p = ROOT / f"web/{page}.js"
        if js_p.exists():          # indicators 无独立 js（内联在 html）
            blob += js_p.read_text(encoding="utf-8")
        s.check(f"{page} 守卫重入函数存在", all(f in blob for f in fns),
                str([f for f in fns if f not in blob]))
    s.check("review 无 eager vendor 标签（改懒加载器）",
            '<script src="../vendor/echarts.min.js"></script>' not in read("web/review.html"))
    # 2026-12-19 空图修复锁定：守卫重入必须全量重渲染（含 setOption）；
    # 只重建实例的重入会让卡片空白（用户实测 futures 净持仓趋势卡空白）。
    _fj = read("web/futures.js")
    s.check("futures 守卫重入为全量重渲染 futuresRenderCharts",
            ".then(futuresRenderCharts)" in _fj)
    _cb = read("web/cb.js")
    s.check("cb 守卫重入为全量重渲染 dispose+cbRenderAll",
            "cbDisposeCharts();cbRenderAll();" in _cb)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
