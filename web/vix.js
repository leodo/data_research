/* VIX 面板：读 data/vix_panel.js */
(function(){
  "use strict";
  var app=document.getElementById("app");
  var D=window.VIX_PANEL;
  if(!D){ app.innerHTML='<div class="loading">未找到 data/vix_panel.js，请先运行 python -m workbench.pipeline.build_vix_panel</div>'; return; }

  var theme=(function(){try{return localStorage.getItem("fg_theme")||"light";}catch(e){return "light";}})();
  var range="3y";
  var selected=new Set((D.cards||[]).map(function(c){return c.key;}));
  var charts=[];

  function applyTheme(t){
    theme=t;
    document.documentElement.setAttribute("data-theme",t==="dark"?"dark":"light");
    try{localStorage.setItem("fg_theme",t);}catch(e){}
    var b=document.getElementById("themeToggle");
    if(b){ b.querySelector(".tt-ico").textContent=t==="dark"?"☀":"◐"; b.querySelector(".tt-label").textContent=t==="dark"?"浅色":"暗色"; }
  }
  function fmt(v,n){var x=Number(v);if(v===null||v===undefined||!isFinite(x))return "—";return x.toFixed(n===undefined?2:n);}
  function signed(v,n){if(v===null||v===undefined)return "—";var x=Number(v);if(!isFinite(x))return "—";return (x>0?"+":"")+x.toFixed(n===undefined?2:n);}
  function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c];});}
  function cls(v){if(v===null||v===undefined)return "";return v>0?"pos":(v<0?"neg":"");}
  function srcBadge(s){return '<span class="badge '+(s==="own"?"own":"rv")+'">'+(s==="own"?"自建IV":"RV20代理")+'</span>';}
  function stateColor(v){return v>=40?"var(--cau)":(v>=25?"var(--brand-deep)":(v>=18?"var(--neu)":"var(--pos)"));}

  function kpis(){
    var h='<div class="kpi-grid">';
    (D.cards||[]).forEach(function(c){
      var on=selected.has(c.key);
      h+='<div class="kpi'+(on?'':' off')+'" data-key="'+esc(c.key)+'">';
      h+='<div class="k">'+esc(c.name)+'<span class="src '+(c.source==="own"?"own":"rv")+'">'+(c.source==="own"?"自建IV":"RV20")+'</span></div>';
      h+='<div class="v" style="color:'+stateColor(c.latest)+'">'+fmt(c.latest,2)+'</div>';
      h+='<div class="d">日变化 <span class="'+cls(c.d1)+'">'+signed(c.d1,2)+'</span> · 1年分位 '+fmt(c.pct_1y,0)+'% · 数据至 '+esc(c.date)+'</div>';
      h+='</div>';
    });
    h+='</div>';
    return h;
  }

  function hero(){
    var m=D.meta, own=m.own_n||0, rv=m.rv_n||0;
    return '<div class="card"><div class="hero"><div><h1>自建 VIX · 30 日期权波动率</h1>'+
      '<div class="sub">把沪深300、中证500、中证1000、科创50、上证50、全市场的期权链，按近月/次近月 ATM 方差插值成 30 日年化波动率；创业板/中证2000 暂用 RV20。'+
      '<br>这是<b>自建近似 VIX</b>，不是交易所官方指数；不同来源不可直接比较绝对水平。</div></div>'+
      '<div class="stamp">数据至 <b>'+esc(m.data_date)+'</b><br>'+own+' 条自建IV · '+rv+' 条 RV 代理<br>'+esc(m.start)+' 起 '+fmt(m.n_dates,0)+' 个交易日</div></div>'+
      kpis()+'</div>';
  }

  function chartCard(){
    var h='<div class="card"><div class="sec-head"><span class="sec-title">历史 VIX 走势</span><span class="sec-sub">点击上方卡片或下方标签切换曲线 · 虚线=RV20代理</span></div>';
    h+='<div class="toolrow"><div class="ranges" id="ranges"><button data-range="1y">1 年</button><button data-range="3y" class="active">3 年</button><button data-range="all">全部</button></div>';
    h+='<div class="chips" id="chips">';
    (D.cards||[]).forEach(function(c){
      h+='<button data-key="'+esc(c.key)+'" class="'+(selected.has(c.key)?"active":"")+'"><span class="dot" style="background:'+esc(c.color)+'"></span>'+esc(c.name)+'</button>';
    });
    h+='</div></div>';
    h+='<div class="chart" id="vixChart"></div><div class="legend-note">纵轴为年化波动率（%）。自建IV 用交易所官方期权日线；RV20 为 20 日已实现波动率，不是隐含波动率。</div></div>';
    return h;
  }

  function table(){
    var h='<div class="card"><div class="sec-head"><span class="sec-title">指数快照</span><span class="sec-sub">日变化 / 20日变化 / 1年分位 / 全历史分位</span></div>';
    h+='<div class="table-wrap"><table class="vix"><thead><tr><th>指数</th><th>最新 VIX</th><th>日变化</th><th>20日变化</th><th>1年分位</th><th>全历史分位</th><th>区间</th><th>来源</th><th>样本</th></tr></thead><tbody>';
    (D.cards||[]).forEach(function(c){
      h+='<tr><td><b>'+esc(c.name)+'</b></td><td style="color:'+stateColor(c.latest)+';font-weight:700">'+fmt(c.latest,2)+'</td>';
      h+='<td class="'+cls(c.d1)+'">'+signed(c.d1,2)+'</td><td class="'+cls(c.d20)+'">'+signed(c.d20,2)+'</td>';
      h+='<td>'+fmt(c.pct_1y,0)+'%</td><td>'+fmt(c.pct_all,0)+'%</td>';
      h+='<td>'+fmt(c.min,1)+' ~ '+fmt(c.max,1)+'</td><td>'+srcBadge(c.source)+'</td><td>'+fmt(c.n,0)+'</td></tr>';
    });
    h+='</tbody></table></div></div>';
    return h;
  }

  function validation(){
    var v=D.meta.validation||{}, names={hs300:"沪深300",zz500:"中证500",zz1000:"中证1000","50":"上证50"};
    var keys=Object.keys(v).filter(function(k){return v[k]&&v[k].length;});
    if(!keys.length) return "";
    var h='<div class="card"><div class="sec-head"><span class="sec-title">与现有口径对照</span><span class="sec-sub">重叠期均值差 / 相关；不是官方 VI</span></div><div class="val-grid">';
    keys.forEach(function(k){
      var rows=v[k].map(function(r){return esc(r.source)+'：n='+fmt(r.n,0)+'，均值差 '+signed(r.mean_diff,2)+'pp，相关 '+fmt(r.corr,3);}).join("<br>");
      h+='<div class="val-item"><b>'+esc(names[k]||k)+'</b><br>'+rows+'</div>';
    });
    h+='</div></div>';
    return h;
  }

  function method(){
    return '<div class="card foot note"><b>口径：</b>'+esc(D.meta.method)+'。<br>'+
      '<b>来源：</b>沪深300/中证1000/上证50 → CFFEX 官方 IO/MO/HO 月度 zip（Black-Scholes 反推）；中证500/科创50 → 上交所官方期权风险指标（直接 IV）；全市场 → 50/300/500 等权；创业板/中证2000 → RV20。'+
      '<br><b>边界：</b>'+esc(D.meta.note)+' 未计分红/股息率，到期日按交易所规则近似；不同来源的历史分位不可直接比较。'+
      '<br><b>关联：</b><a href="indicators.html" style="color:var(--brand-deep)">恐贪指数</a> · <a href="daily.html" style="color:var(--brand-deep)">每日报告</a></div>';
  }

  function render(){
    app.className="";
    app.innerHTML=hero()+chartCard()+table()+validation()+method();
    document.getElementById("topDate").textContent="数据至 "+(D.meta.data_date||"—");
    bind();
    renderChart();
  }

  function toggle(key){
    if(selected.has(key)) selected.delete(key); else selected.add(key);
    if(!selected.size){ selected.add(key); }
    document.querySelectorAll(".kpi[data-key]").forEach(function(el){el.classList.toggle("off",!selected.has(el.getAttribute("data-key")));});
    document.querySelectorAll("#chips button").forEach(function(el){el.classList.toggle("active",selected.has(el.getAttribute("data-key")));});
    renderChart();
  }

  function bind(){
    document.querySelectorAll(".kpi[data-key]").forEach(function(el){el.addEventListener("click",function(){toggle(el.getAttribute("data-key"));});});
    document.querySelectorAll("#chips button").forEach(function(el){el.addEventListener("click",function(){toggle(el.getAttribute("data-key"));});});
    document.querySelectorAll("#ranges button").forEach(function(el){el.addEventListener("click",function(){
      range=el.getAttribute("data-range");
      document.querySelectorAll("#ranges button").forEach(function(x){x.classList.toggle("active",x===el);});
      renderChart();
    });});
    var tt=document.getElementById("themeToggle");
    if(tt) tt.addEventListener("click",function(){applyTheme(theme==="dark"?"light":"dark");charts.forEach(function(c){try{c.dispose();}catch(e){}});charts=[];render();});
  }

  function cutoff(){
    var latest=new Date(D.meta.data_date+"T00:00:00");
    if(range==="1y") return new Date(latest.getTime()-365*86400000);
    if(range==="3y") return new Date(latest.getTime()-3*365*86400000);
    return new Date("2000-01-01");
  }

  function renderChart(){
    var el=document.getElementById("vixChart"); if(!el||!window.echarts) return;
    charts.forEach(function(c){try{c.dispose();}catch(e){}});charts=[];
    var ch=echarts.init(el); charts.push(ch);
    var cut=cutoff();
    var cards=(D.cards||[]).filter(function(c){return selected.has(c.key);});
    var series=cards.map(function(c){
      var data=(D.series[c.key]||[]).filter(function(p){return new Date(p.date+"T00:00:00")>=cut;}).map(function(p){return [p.date,p.value];});
      return {name:c.name,type:"line",data:data,symbol:"none",smooth:true,connectNulls:true,
        lineStyle:{width:c.source==="own"?2:1.6,type:c.source==="own"?"solid":"dashed",color:c.color},
        itemStyle:{color:c.color},emphasis:{focus:"series"}};
    });
    ch.setOption({
      animation:false,
      color:cards.map(function(c){return c.color;}),
      grid:{left:52,right:26,top:28,bottom:48},
      tooltip:{trigger:"axis",axisPointer:{type:"line"},valueFormatter:function(v){return v===null||v===undefined?"—":Number(v).toFixed(2)+"%";}},
      xAxis:{type:"time",axisLabel:{color:cssVar("--text-3"),fontSize:10},axisLine:{lineStyle:{color:cssVar("--line")}},splitLine:{show:false}},
      yAxis:{type:"value",name:"年化波动率 %",nameTextStyle:{color:cssVar("--text-3"),fontSize:10},
        axisLabel:{color:cssVar("--text-3"),fontSize:10,formatter:"{value}%"},splitLine:{lineStyle:{color:cssVar("--line")}}},
      dataZoom:[{type:"inside",throttle:50}],
      series:series
    });
    if(!series.length){ el.innerHTML='<div class="loading">至少选择一条曲线</div>'; }
  }

  applyTheme(theme);
  render();
})();
