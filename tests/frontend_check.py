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

    s.section("1/5 静态服务端口复用")
    serve = read("workbench/entry/serve.py")
    s.check("serve 与 start_site 一致（Windows 不复用）",
            'allow_reuse_address = (os.name != "nt")' in serve)

    s.section("2/5 主题按钮不累积监听器")
    vix = read("web/vix.js")
    s.check("vix 用 onclick 覆盖主题", "tt.onclick" in vix)
    s.check("vix 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in vix)
    ind = read("web/indicators.html")
    s.check("indicators 用 onclick 覆盖主题", "tt.onclick" in ind)
    s.check("indicators 不再给主题 addEventListener",
            'tt.addEventListener("click"' not in ind)

    s.section("3/5 图表 dispose / resize")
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

    s.section("4/5 轮询超时与加载令牌")
    opt = read("web/option.js")
    s.check("option 轮询有 AbortController", "AbortController" in opt)
    s.check("option 轮询有超时", "12000" in opt)
    s.check("option 有 visibilitychange", "visibilitychange" in opt)
    s.check("option 由 startPolling 管理定时器", "function startPolling" in opt)
    s.check("option eod 15s 超时", "15000" in opt and "ensureDay" in opt)
    s.check("daily 有 loadSeq 令牌", "loadSeq" in daily)
    s.check("daily 加载有超时", "15000" in daily)

    s.section("5/5 期指持仓：净持仓方向词与多空拆解")
    fut = read("web/futures.js")
    s.check("净持仓水平统一走 netLevel", "function netLevel(" in fut and "esc(netLevel(x.net_oi))" in fut)
    s.check("总览有多空总量拆解", "function grossPair(" in fut and "balanceBar(s.total_long, s.total_short)" in fut)
    s.check("表格净持仓不再直接写有符号数", 'esc(netLevel(o.net_oi))' in fut and 'esc(netLevel(x.net_oi))' in fut)
    s.check("多空拆解图 y 轴显示符号", "formatter: function (v) { return sgn(v); }" in fut)
    s.check("净变化四种方向明示", all(x in fut for x in ("净空扩大", "净空收窄", "净多扩大", "净多收窄")))
    s.check("会员行用 changePhrase", "changePhrase(net, chg)" in fut)
    s.check("表格净变化用 changePhrase",
            "changePhrase(o.net_oi, o.net_chg)" in fut and "changePhrase(x.net_oi, x.net_chg)" in fut)
    s.check("当日净变化大数字不带正负号",
            "futuresNum(Math.abs(s.total_net_chg))" in fut
            and "sgn(s.total_net_chg) + '<small>手</small>'" not in fut)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
