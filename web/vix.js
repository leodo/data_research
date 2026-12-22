/* VIX 面板：每个指数一张独立图 + 浮动快速导航；读 data/vix_panel.js */
(function(){
  "use strict";
  var app=document.getElementById("app");
  var D=window.VIX_PANEL;
  var CS=window.CN_STRESS||null;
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

  function cnStateText(s){return {calm:"平静",watch:"观察",stress:"压力",capitulation:"极值"}[s]||s;}
  function cnCat(c){return {equity:"权益",breadth:"宽度杠杆",credit:"信用利率"}[c]||c;}
  function cnUnit(c,v){
    if(v===null||v===undefined) return "—";
    var x=Number(v); if(!isFinite(x)) return "—";
    if(c.key==="aaa_spread"||c.key==="term_spread") return (x*100).toFixed(0)+"bp";
    if(c.unit==="%") return x.toFixed(2)+"%";
    return x.toFixed(2);
  }
  function cnFlag(on){return '<span class="cn-flag '+(on?"on":"off")+'">'+(on?"●":"—")+'</span>';}
  function cnPctOf(arr,cur){
    if(!arr||!arr.length||cur===null||cur===undefined) return null;
    var n=0, d=0;
    for(var i=0;i<arr.length;i++){var v=arr[i];if(v!==null&&v!==undefined&&isFinite(v)){d++;if(v<=cur)n++;}}
    return d?n/d*100:null;
  }
  function cnVerdict(L,th,hist){
    var lvPct=cnPctOf(hist.map(function(x){return x.level;}),L.level);
    var fpPct=cnPctOf(hist.map(function(x){return x.fast;}),L.fast);
    var spPct=cnPctOf(hist.map(function(x){return x.slow;}),L.slow);
    var st=L.state||"calm", stTxt=cnStateText(st);
    var lead;
    if(st==="capitulation") lead="多项压力同时冲到极值，且指数回撤已深——历史上这是出清区，不是逃生区。";
    else if(st==="stress") lead="多项压力已进入高位，<b>状态是压力</b>：适合确认风险，不适合据此猜底。";
    else if(st==="watch") lead="压力已抬升到观察档，但还没到全面恶化，属于<b>需要盯住、不必动作</b>的阶段。";
    else if(lvPct!==null&&lvPct>=80) lead="标签写着「"+stTxt+"」，但压力水平已在历史 <b>"+vixFmt(lvPct,0)+" 分位</b>——水平偏高、快速恶化还没跟上，属于<b>压力在积累、尚未扩散</b>。";
    else lead="压力水平处于历史 <b>"+vixFmt(lvPct,0)+" 分位</b>，整体不高；状态为「"+stTxt+"」。";
    var gapL=th.watch_level-L.level, gapF=th.watch_fast-L.fast, gapS=th.watch_slow-L.slow;
    var near=[];
    if(gapL>0&&gapL<0.2) near.push("level 距 watch 门槛 "+vixFmt(th.watch_level,2)+" 仅差 "+vixFmt(gapL,3));
    if(gapF>0&&gapF<=2) near.push("fast 距 watch 门槛 "+vixFmt(th.watch_fast,0)+" 差 "+vixFmt(gapF,0)+" 项");
    if(gapS>0&&gapS<=2) near.push("slow 距 watch 门槛 "+vixFmt(th.watch_slow,0)+" 差 "+vixFmt(gapS,0)+" 项");
    var watchTip=near.length?near.join("；")+"，边际变化值得留意":"三个读数离下一档都有距离，暂无需动作";
    return '<div class="cn-verdict"><div class="vh">当前怎么看 <span class="pill">'+esc(L.date)+' · '+esc(stTxt)+'</span></div>'+
      '<p class="vp">'+lead+' 本面板是<b>压力状态/确认层</b>，回答“市场有多紧张、扩散到哪儿了”，<b>不回答“该不该买”</b>。</p>'+
      '<div class="vw"><b>位置：</b>level '+vixFmt(L.level,2)+'（历史 '+vixFmt(lvPct,0)+' 分位）· fast '+vixFmt(L.fast,0)+'/'+vixFmt((CS.meta&&CS.meta.n_components)||11,0)+'（'+vixFmt(fpPct,0)+' 分位）· slow '+vixFmt(L.slow,0)+'/'+vixFmt((CS.meta&&CS.meta.n_components)||11,0)+'（'+vixFmt(spPct,0)+' 分位）· 沪深300 回撤 '+vixFmt(L.dd*100,1)+'%<br>'+
      '<b>盯什么：</b>'+esc(watchTip)+'。fast 是“最近 10 天有多少项突然恶化”，慢广度 slow 高而 fast 低 = 慢性积累；两者一起抬升才是<b>扩散</b>。</div></div>';
  }
  function cnGuide(){
    return '<div class="cn-guide">'+
      '<div class="gs"><b>① 先看 level（上图）</b>压力水平，三类别 z 等权后取 5 日均线。站上虚线 watch='+vixFmt(((CS.meta&&CS.meta.thresholds)||{}).watch_level,2)+' 表示整体压力抬升；这是“有多紧”，不是方向。</div>'+
      '<div class="gs"><b>② 再看 fast / slow（下图）</b>柱=fast（10 日恶化项数），线=slow（60 日）。柱突然变高=短期多项一起恶化；只有慢线高=慢性积累。两者同升才叫扩散。</div>'+
      '<div class="gs"><b>③ 最后看分项表</b>按 z 排大小：z 高=该项比过去 2 年异常；Δz 高=最近在恶化。看是权益自身、宽度还是信用在推，配合“类别覆盖”判断是否跨类。</div>'+
      '</div>';
  }
  function cnMore(th){
    var rows=[
      ['calm','平静','level &lt; '+vixFmt(th.watch_level,2)+' 且 fast &lt; '+vixFmt(th.watch_fast,0)+' 且 slow &lt; '+vixFmt(th.watch_slow,0)],
      ['watch','观察','level ≥ '+vixFmt(th.watch_level,2)+' 或 fast ≥ '+vixFmt(th.watch_fast,0)+' 或 slow ≥ '+vixFmt(th.watch_slow,0)],
      ['stress','压力','level ≥ '+vixFmt(th.stress_level,2)+' 或 fast ≥ '+vixFmt(th.stress_fast,0)+' 或 slow ≥ '+vixFmt(th.stress_slow,0)],
      ['capitulation','极值','level ≥ '+vixFmt(th.capitulation_level,2)+' 且 沪深300 回撤 ≤ '+vixFmt((th.capitulation_dd||-0.2)*100,0)+'%']
    ];
    var cur=CS.latest.state||"calm";
    var tab='<table class="cn-lvtab"><thead><tr><th>状态</th><th>含义</th><th>触发条件（满足任一，极值除外）</th></tr></thead><tbody>'+
      rows.map(function(r){return '<tr class="'+(r[0]===cur?"cur":"")+'"><td>'+cnStateText(r[0])+(r[0]===cur?' ← 当前':'')+'</td><td>'+r[1]+'</td><td>'+r[2]+'</td></tr>';}).join('')+'</tbody></table>';
    return '<div class="cn-more">'+
      '<details><summary>状态分档：calm / watch / stress / capitulation 怎么划分</summary>'+tab+'</details>'+
      '<details><summary>术语小抄：z、Δz、level、fast / slow、类别覆盖</summary><div class="cn-gloss">'+
        '<div><b>z</b>｜相对过去 504 个交易日（约 2 年）的偏离倍数，+2 即高于常态 2 个标准差，截断在 ±3；数值越大越异常。</div>'+
        '<div><b>Δz10 / Δz60</b>｜当前 z 减 10 / 60 天前的 z，衡量“恶化速度”。&gt;0.5 算明显恶化，对应表中“快 / 慢”圆点。</div>'+
        '<div><b>level</b>｜权益(3项) / 宽度杠杆(5项) / 信用利率(3项) 三类分别取均值，再等权合成为一个数；图上画 5 日均线更平滑。</div>'+
        '<div><b>fast / slow</b>｜11 项里有多少项最近 10 / 60 天 Δz&gt;0.5（0–11）。这是广度（覆盖面），不是强度。</div>'+
        '<div><b>类别覆盖</b>｜3 个类别里有几类出现恶化。同样是 7 项，3/3 比集中在同一类更能说明全面性。</div>'+
        '<div><b>方向已统一</b>｜所有分项按“压力变大为正”处理：如站上200日线占比、两融变化取反向，所以 z 越高一律=压力越大。</div>'+
      '</div></details>'+
      '<details><summary>为什么强调“不是抄底信号”</summary><div class="cn-gloss" style="grid-template-columns:1fr">'+
        '<div>Phase 0 检验：fast≥7 对沪深300 局部底（回撤≤-10%）5% 内命中 54.5%、10% 内 86.4%，中位领先 3 天；但对深底（回撤≤-20%）5% 内只有 18.2%，且 2015-2020 分样本仅 30%。所以它能<b>确认压力已扩散</b>，却不能单独用来抄底。详见 research/cn_stress_phase0.md。</div>'+
      '</div></details></div>';
  }
  function cnStressCard(){
    if(!CS||!CS.latest) return "";
    var L=CS.latest, st=L.state||"unknown";
    var N=(CS.meta&&CS.meta.n_components)||11;
    var th=(CS.meta&&CS.meta.thresholds)||{};
    var hist=CS.history||[];
    var rows=(CS.components||[]).map(function(c){
      return '<tr><td>'+esc(c.name)+'</td><td>'+esc(cnCat(c.category))+'</td><td>'+cnUnit(c,c.value)+'</td>'+
        '<td class="'+(c.z>=0.5?"neg":"")+'">'+vixSigned(c.z,2)+'</td>'+
        '<td class="'+(c.dz10>=0.5?"neg":"")+'">'+vixSigned(c.dz10,2)+'</td>'+
        '<td class="'+(c.dz60>=0.5?"neg":"")+'">'+vixSigned(c.dz60,2)+'</td>'+
        '<td>'+cnFlag(c.flag_fast)+'</td><td>'+cnFlag(c.flag_slow)+'</td></tr>';
    }).join("");
    return '<section class="card cn-stress" id="cnStress">'+
      '<div class="sec-head"><div><div class="sec-title">A 股压力面板 · '+N+' 项</div>'+
      '<div class="sec-sub">11 项按压力方向统一：权益 / 宽度杠杆 / 信用利率三类等权；fast/slow = 10/60 日 Δz&gt;0.5 的分项数</div></div>'+
      '<div class="sec-sub">数据至 <b>'+esc(L.date)+'</b> · 门槛 watch '+vixFmt(th.watch_level,2)+' / stress '+vixFmt(th.stress_level,2)+'</div></div>'+
      cnVerdict(L,th,hist)+
      '<div class="kpi-grid">'+
        '<div class="kpi"><div class="k">状态</div><div class="v cn-state '+esc(st)+'">'+esc(cnStateText(st))+'</div><div class="d">level '+vixFmt(L.level,2)+' · dd '+vixSigned(L.dd*100,1)+'%</div></div>'+
        '<div class="kpi"><div class="k">水平 level</div><div class="v">'+vixFmt(L.level,2)+'</div><div class="d">权益 '+vixSigned(L.equity,2)+' · 宽度 '+vixSigned(L.breadth,2)+' · 信用 '+vixSigned(L.credit,2)+'</div></div>'+
        '<div class="kpi"><div class="k">快广度 fast</div><div class="v">'+vixFmt(L.fast,0)+' / '+N+'</div><div class="d">10 日 Δz&gt;0.5 · 类别覆盖 '+vixFmt(L.fast_cat,0)+'/3</div></div>'+
        '<div class="kpi"><div class="k">慢广度 slow</div><div class="v">'+vixFmt(L.slow,0)+' / '+N+'</div><div class="d">60 日 Δz&gt;0.5 · 类别覆盖 '+vixFmt(L.slow_cat,0)+'/3</div></div>'+
      '</div>'+
      cnGuide()+
      '<div class="cn-chart" id="cnStressChart"></div>'+
      '<div class="table-wrap" style="margin-top:12px"><table class="vix"><thead><tr><th title="按压力方向统一后的分项；z 越高=比过去两年越异常">分项</th><th>类别</th><th>当前值</th><th title="相对过去 504 个交易日的标准差倍数，截断 ±3">z</th><th title="当前 z − 10 日前 z；&gt;0.5 记为快">10日Δz</th><th title="当前 z − 60 日前 z；&gt;0.5 记为慢">60日Δz</th><th title="最近 10 天是否明显恶化">快</th><th title="最近 60 天是否明显恶化">慢</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
      cnMore(th)+
      '<div class="cn-note"><b>图怎么读：</b>上图 level 的 5 日均线 + watch / stress 两条虚线；下图 fast（柱）/ slow（线）是恶化项数（0–'+N+'）；默认最近 2 年，滚轮缩放 / 拖拽平移 / 底部滑块，KPI 为当日值。'+
      '<br><b>来源：</b>HS300/宽度/两融/破净/50ETF IV + SHIBOR 3M + 中债 AAA-国债、10Y-1Y；口径见 docs/FEATURES.md。</div>'+
      '</section>';
  }
  function cnStart(dates, years){
    if(!dates||dates.length<2) return 0;
    years=years||2;
    var last=new Date(dates[dates.length-1]+"T00:00:00");
    if(isNaN(last.getTime())) return 0;
    var cut=new Date(last.getTime()); cut.setFullYear(cut.getFullYear()-years);
    var cutStr=cut.getFullYear()+"-"+("0"+(cut.getMonth()+1)).slice(-2)+"-"+("0"+cut.getDate()).slice(-2);
    var i=0; while(i<dates.length&&dates[i]<cutStr) i++;
    if(i<=0) return 0;
    if(i>=dates.length-1) i=dates.length-2;
    return i/dates.length*100;
  }
  function cnStressRenderChart(){
    var el=document.getElementById("cnStressChart");
    if(!el||!CS) return;
    if(!window.echarts){if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(cnStressRenderChart);return;}
    
    var h=CS.history||[]; if(!h.length) return;
    var th=(CS.meta&&CS.meta.thresholds)||{};
    var ch=echarts.init(el); charts.push(ch);
    var dates=h.map(function(x){return x.date;});
    var level=h.map(function(x){return x.level;});
    var level5=level.map(function(_,i){if(i<4)return null;var t=0;for(var j=i-4;j<=i;j++)t+=level[j];return +(t/5).toFixed(3);});
    var fast=h.map(function(x){return x.fast;});
    var slow=h.map(function(x){return x.slow;});
    var start=cnStart(dates,2);
    var ax=cssVar("--text-3"), line=cssVar("--line");
    ch.setOption({
      animation:false,
      color:["#0f766e","#2563eb","#7c3aed"],
      legend:{data:["level(5d)","fast","slow"],textStyle:{color:ax,fontSize:10},top:2},
      tooltip:{trigger:"axis",axisPointer:{type:"cross"}},
      axisPointer:{link:[{xAxisIndex:"all"}]},
      grid:[
        {left:50,right:24,top:34,height:"42%"},
        {left:50,right:24,top:"60%",height:"20%"}
      ],
      xAxis:[
        {type:"category",data:dates,gridIndex:0,boundaryGap:false,
         axisLabel:{show:false},axisLine:{lineStyle:{color:line}},axisTick:{show:false},splitLine:{show:false}},
        {type:"category",data:dates,gridIndex:1,boundaryGap:false,
         axisLabel:{color:ax,fontSize:9,hideOverlap:true},
         axisLine:{lineStyle:{color:line}},axisTick:{show:false},splitLine:{show:false}}
      ],
      yAxis:[
        {type:"value",gridIndex:0,name:"level",nameTextStyle:{color:ax,fontSize:9},min:-1.5,max:2,
         axisLabel:{color:ax,fontSize:9},splitLine:{lineStyle:{color:line}}},
        {type:"value",gridIndex:1,name:"count",nameTextStyle:{color:ax,fontSize:9},min:0,max:11,
         axisLabel:{color:ax,fontSize:9},splitLine:{show:false}}
      ],
      dataZoom:[
        {type:"inside",xAxisIndex:[0,1],start:start,end:100,zoomOnMouseWheel:true,moveOnMouseMove:true,moveOnMouseWheel:false},
        {type:"slider",xAxisIndex:[0,1],start:start,end:100,height:16,bottom:4,borderColor:line,
         fillerColor:"rgba(15,118,110,.12)",handleStyle:{color:"#0f766e"},
         dataBackground:{lineStyle:{color:line,opacity:.6},areaStyle:{color:line,opacity:.15}},
         textStyle:{color:ax,fontSize:9},brushSelect:false}
      ],
      series:[
        {name:"level(5d)",type:"line",xAxisIndex:0,yAxisIndex:0,data:level5,symbol:"none",smooth:true,
         lineStyle:{width:2,color:"#0f766e"},itemStyle:{color:"#0f766e"},areaStyle:{color:"rgba(15,118,110,.08)"},
         markLine:{silent:true,symbol:"none",lineStyle:{type:"dashed",width:1,color:"#dc2626"},
           label:{fontSize:9,color:ax},
           data:[{yAxis:th.watch_level,name:"watch"},{yAxis:th.stress_level,name:"stress"}]}},
        {name:"fast",type:"bar",xAxisIndex:1,yAxisIndex:1,data:fast,
         itemStyle:{color:"#2563eb",opacity:.55},barMaxWidth:6},
        {name:"slow",type:"line",xAxisIndex:1,yAxisIndex:1,data:slow,symbol:"none",
         lineStyle:{width:1.4,color:"#7c3aed"},itemStyle:{color:"#7c3aed"}}
      ]
    });
  }

  function vixRender(){
    var cards=(D.cards||[]).slice().sort(function(a,b){return b.latest-a.latest;});
    var stack='<div class="chart-stack">'+rangeBar()+cards.map(idxCard).join("")+'</div>';
    app.className="";
    app.innerHTML=cnStressCard()+vixHero()+'<div class="vix-layout">'+stack+vixQuickNav()+'</div>'+validation()+method();
    document.getElementById("topDate").textContent="数据至 "+(D.meta.data_date||"—");
    vixBind();
    vixRenderCharts();
    cnStressRenderChart();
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
    if(!window.echarts){if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(vixRenderCharts);return;}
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
        // 日频序列用直线段：cubic 平滑会在尖峰处过冲制造假鼓包；虚线/实线仍区分 RV20 代理与官方 IV
        series:[{type:"line",data:data,symbol:"none",smooth:false,connectNulls:true,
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
