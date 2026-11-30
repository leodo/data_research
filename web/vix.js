/* VIX 面板：每个指数一张独立图 + 浮动快速导航；读 data/vix_panel.js */
(function(){
  "use strict";
  var app=document.getElementById("app");
  var D=window.VIX_PANEL;
  if(!D){ app.innerHTML='<div class="loading">未找到 data/vix_panel.js，请先运行 python -m workbench.pipeline.build_vix_panel</div>'; return; }

  var theme=(function(){try{return localStorage.getItem("fg_theme")||"light";}catch(e){return "light";}})();
  var range="all";
  var charts=newChartRegistry();
  var spy=null;
  var onScroll=null;
  var onResize=null;

  function vixApplyTheme(t){
    theme=t;
    document.documentElement.setAttribute("data-theme",t==="dark"?"dark":"light");
    try{localStorage.setItem("fg_theme",t);}catch(e){}
    var b=document.getElementById("themeToggle");
    if(b){ b.querySelector(".tt-ico").textContent=t==="dark"?"☀":"◐"; b.querySelector(".tt-label").textContent=t==="dark"?"浅色":"暗色"; }
  }
  function vixFmt(v,n){var x=Number(v);if(v===null||v===undefined||!isFinite(x))return "—";return x.toFixed(n===undefined?2:n);}
  function vixSigned(v,n){if(v===null||v===undefined)return "—";var x=Number(v);if(!isFinite(x))return "—";return (x>0?"+":"")+x.toFixed(n===undefined?2:n);}
  function vixCls(v){if(v===null||v===undefined)return "";return v>0?"pos":(v<0?"neg":"");}
  function badge(s){return '<span class="badge '+(s==="own"?"own":"rv")+'">'+(s==="own"?"自建IV":"RV20代理")+'</span>';}
  function vixStateColor(v){return v>=40?"var(--cau)":(v>=25?"var(--brand-deep)":(v>=18?"var(--neu)":"var(--pos)"));}

  function vixHero(){
    var m=D.meta;
    return '<div class="card"><div class="hero"><div><h1>自建 VIX · 30 日期权波动率</h1>'+
      '<div class="sub">每个指数一张独立图，默认展示全部可用历史；按最新值从高到低排列。右侧「快速切换」固定在视口内，点击即平滑跳到对应指数。'+
      '<br>自建近似 VIX，不是交易所官方指数；上证50 2015 起、沪深300 2019 起，500/1000/科创50 受期权上市日限制；创业板/中证2000 为 RV20 代理（虚线），RV20 在暴涨/暴跌后都会上升，不能用来判断“恐慌是否下降”。</div></div>'+
      '<div class="stamp">数据至 <b>'+esc(m.data_date)+'</b><br>'+vixFmt(m.own_n,0)+' 条自建IV · '+vixFmt(m.rv_n,0)+' 条 RV 代理<br>'+esc(m.start)+' 起 '+vixFmt(m.n_dates,0)+' 个交易日</div></div></div>';
  }

  function rangeBar(){
    return '<div class="rangebar"><div class="ranges" id="ranges"><button data-range="1y">1 年</button><button data-range="3y">3 年</button><button data-range="all" class="active">全部</button></div>'+
      '<span class="note">默认全部历史 · 滚轮缩放 · 拖拽平移 · <button id="resetZoom" class="resetbtn">重置缩放</button></span></div>';
  }

  function idxCard(c){
    return '<section class="card idx-card" id="vix-'+esc(c.key)+'" data-key="'+esc(c.key)+'">'+
      '<div class="idx-head"><div>'+
        '<div class="idx-title"><span class="dot" style="background:'+esc(c.color)+'"></span>'+esc(c.name)+' '+badge(c.source)+'</div>'+
        '<div class="idx-meta">'+esc(c.start)+' 起 · '+vixFmt(c.n,0)+' 个样本 · 最新 '+esc(c.date)+'</div>'+
      '</div><div class="idx-latest"><span class="v" style="color:'+vixStateColor(c.latest)+'">'+vixFmt(c.latest,2)+'</span></div></div>'+
      '<div class="idx-meta">日变化 <span class="'+vixCls(c.d1)+'">'+vixSigned(c.d1,2)+'</span> · 20 日变化 <span class="'+vixCls(c.d20)+'">'+vixSigned(c.d20,2)+'</span> · 1 年分位 '+vixFmt(c.pct_1y,0)+'% · 全历史分位 '+vixFmt(c.pct_all,0)+'% · 区间 '+vixFmt(c.min,1)+' ~ '+vixFmt(c.max,1)+'</div>'+
      '<div class="idx-chart" id="chart-'+esc(c.key)+'"></div>'+
      '<div class="idx-foot"><span>'+(c.source==="own"?"来源：交易所官方期权日线（CFFEX / 上交所）":"来源：RV20 已实现波动率（非隐含波动率）")+'</span><span>'+esc(D.meta.method.split("；")[0])+'</span></div>'+
      '</section>';
  }

  function vixQuickNav(){
    var cards=(D.cards||[]).slice().sort(function(a,b){return b.latest-a.latest;});
    var h='<aside class="quick" id="quickNav"><h3>快速切换</h3>';
    cards.forEach(function(c){
      h+='<button class="qitem" data-target="'+esc(c.key)+'"><span class="dot" style="background:'+esc(c.color)+'"></span>'+
        '<span class="nm">'+esc(c.name)+'</span><span class="vv">'+vixFmt(c.latest,1)+'</span><span class="tag">'+(c.source==="own"?"IV":"RV")+'</span></button>';
    });
    h+='<button class="totop" id="totop">↑ 回到顶部</button></aside>';
    return h;
  }

  function validation(){
    var v=D.meta.validation||{}, names={hs300:"沪深300",zz500:"中证500",zz1000:"中证1000","50":"上证50"};
    var keys=Object.keys(v).filter(function(k){return v[k]&&v[k].length;});
    if(!keys.length) return "";
    var h='<div class="card"><div class="sec-head"><span class="sec-title">与现有口径对照</span><span class="sec-sub">重叠期均值差 / 相关；不是官方 VIX</span></div><div class="val-grid">';
    keys.forEach(function(k){
      var rows=v[k].map(function(r){return esc(r.source)+'：n='+vixFmt(r.n,0)+'，均值差 '+vixSigned(r.mean_diff,2)+'pp，相关 '+vixFmt(r.corr,3);}).join("<br>");
      h+='<div class="val-item"><b>'+esc(names[k]||k)+'</b><br>'+rows+'</div>';
    });
    h+='</div></div>';
    return h;
  }

  function method(){
    return '<div class="card foot note"><b>口径：</b>'+esc(D.meta.method)+'。<br>'+
      '<b>来源：</b>沪深300/中证1000 → CFFEX 官方 IO/MO 月度 zip（Black-Scholes 反推）；上证50 → 上交所 510050 官方期权（2015 起，长历史）；中证500/科创50 → 上交所官方期权风险指标（直接 IV）；全市场 → 50/300/500 等权；创业板/中证2000 → RV20。'+
      '<br><b>边界：</b>'+esc(D.meta.note)+' 未计分红/股息率，到期日按交易所规则近似；不同来源的历史分位不可直接比较。'+
      '<br><b>关联：</b><a href="indicators.html" style="color:var(--brand-deep)">恐贪指数</a> · <a href="daily.html" style="color:var(--brand-deep)">每日报告</a></div>';
  }

  function vixRender(){
    var cards=(D.cards||[]).slice().sort(function(a,b){return b.latest-a.latest;});
    var stack='<div class="chart-stack">'+rangeBar()+cards.map(idxCard).join("")+'</div>';
    app.className="";
    app.innerHTML=vixHero()+'<div class="vix-layout">'+stack+vixQuickNav()+'</div>'+validation()+method();
    document.getElementById("topDate").textContent="数据至 "+(D.meta.data_date||"—");
    vixBind();
    vixRenderCharts();
    setupSpy();
  }

  function vixBind(){
    var rs=document.getElementById("ranges");
    if(rs){
      rs.addEventListener("click",function(e){
        var b=e.target.closest("button[data-range]"); if(!b) return;
        range=b.getAttribute("data-range");
        rs.querySelectorAll("button").forEach(function(x){x.classList.toggle("active",x===b);});
        vixRenderCharts();
      });
    }
    document.querySelectorAll(".qitem").forEach(function(b){
      b.addEventListener("click",function(){
        var key=b.getAttribute("data-target");
        setActive(key);
        var el=document.getElementById("vix-"+key);
        if(el) el.scrollIntoView({behavior:"smooth",block:"start"});
      });
    });
    var top=document.getElementById("totop");
    if(top) top.onclick=function(){window.scrollTo({top:0,behavior:"smooth"});};
    var rz=document.getElementById("resetZoom");
    if(rz) rz.onclick=function(){vixRenderCharts();};
    var tt=document.getElementById("themeToggle");
    // 主题按钮在 #app 之外，addEventListener 会在每次 render 后累积；用 onclick 覆盖。
    if(tt) tt.onclick=function(){vixApplyTheme(theme==="dark"?"light":"dark");vixRender();};
    if(onResize) window.removeEventListener("resize",onResize);
    onResize=function(){charts.forEach(function(c){try{c.resize();}catch(e){}});};
    window.addEventListener("resize",onResize);
  }

  function cutoff(){
    var latest=new Date(D.meta.data_date+"T00:00:00");
    if(range==="1y") return new Date(latest.getTime()-365*86400000);
    if(range==="3y") return new Date(latest.getTime()-3*365*86400000);
    return new Date(0);
  }

  function vixRenderCharts(){
    charts.forEach(function(c){try{c.dispose();}catch(e){}});charts.clear();
    var cut=cutoff();
    (D.cards||[]).forEach(function(c){
      var el=document.getElementById("chart-"+c.key); if(!el||!window.echarts) return;
      var data=(D.series[c.key]||[]).filter(function(p){return new Date(p.date+"T00:00:00")>=cut;}).map(function(p){return [p.date,p.value];});
      if(!data.length) return;
      var ch=echarts.init(el); charts.push(ch);
      ch.setOption({
        animation:false,
        grid:{left:46,right:14,top:12,bottom:26},
        tooltip:{trigger:"axis",valueFormatter:function(v){return v===null||v===undefined?"—":Number(v).toFixed(2)+"%";}},
        xAxis:{type:"time",axisLabel:{color:cssVar("--text-3"),fontSize:9},axisLine:{lineStyle:{color:cssVar("--line")}},splitLine:{show:false}},
        yAxis:{type:"value",min:0,axisLabel:{color:cssVar("--text-3"),fontSize:9,formatter:"{value}%"},
          splitLine:{lineStyle:{color:cssVar("--line")}},axisLine:{show:true,lineStyle:{color:cssVar("--line")}}},
        dataZoom:[{type:"inside",start:0,end:100,throttle:50,
          zoomOnMouseWheel:true,moveOnMouseMove:true,moveOnMouseWheel:false}],
        series:[{type:"line",data:data,symbol:"none",smooth:true,connectNulls:true,
          lineStyle:{width:2,color:c.color,type:c.source==="own"?"solid":"dashed"},
          itemStyle:{color:c.color},areaStyle:{opacity:0.07,color:c.color}}]
      });
    });
  }

  function setActive(key){
    document.querySelectorAll(".qitem").forEach(function(b){b.classList.toggle("active",b.getAttribute("data-target")===key);});
  }

  function setupSpy(){
    if(spy) spy.disconnect();
    if(onScroll) window.removeEventListener("scroll",onScroll);
    var cards=Array.from(document.querySelectorAll(".idx-card"));
    if(!cards.length) return;
    onScroll=function(){
      var y=window.scrollY+120, cur=cards[0];
      cards.forEach(function(c){if(c.offsetTop<=y) cur=c;});
      if(window.innerHeight+window.scrollY>=document.body.offsetHeight-4) cur=cards[cards.length-1];
      setActive(cur.getAttribute("data-key"));
    };
    window.addEventListener("scroll",onScroll,{passive:true});
    spy=new IntersectionObserver(function(){onScroll();},{rootMargin:"-30% 0px -60% 0px"});
    cards.forEach(function(c){spy.observe(c);});
    onScroll();
  }

  vixApplyTheme(theme);
  vixRender();
})();
