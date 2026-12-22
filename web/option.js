/* 波动率曲面：每标的微笑曲线（当日实线/昨日虚线）+ 认购认沽日增仓红绿柱 + 标的价竖线。
   收盘读 data/option_chain.js；盘中轮询 /api/option/state。设计见 docs/OPTION_SECTION_DESIGN.md */
(function(){
  "use strict";
  var app=document.getElementById("app");
  var D=window.OPTION_CHAIN;
  if(!assertShape(D, ["meta", "chains", "schema_version"]) || D.schema_version !== 1
     || !D.meta.data_date || !D.meta.targets){
    app.innerHTML='<div class="loading">数据不完整（缺少 meta/chains/targets）；请先运行 python -m workbench.pipeline.build_option_chain。</div>';
    return;
  }

  var theme=(function(){try{return localStorage.getItem("fg_theme")||"light";}catch(e){return "light";}})();
  var dates=D.meta.dates||[];
  var selDate=D.meta.data_date;
  var live=null;                 // 盘中 state
  var lastEtag=null;             // 轮询增量
  var extra={};                  // 按需 fetch 的历史日
  var expSel={};                 // 每标的选中的到期月
  var charts=newChartRegistry();
  var chartByCode={};
  // 全品种后卡片数十张：echarts 进入视口（含 240px 预渲染）才初始化，避免首屏一次 init 全部
  // 零尺寸视口（隐藏面板/嵌入预览）下 IO 永不触发，退化为全量初始化
  var pending={}, lazyObs=(window.IntersectionObserver&&window.innerHeight>0)?new IntersectionObserver(function(es){
    es.forEach(function(en){
      if(!en.isIntersecting)return;
      var code=en.target.getAttribute("data-code"), fn=pending[code];
      if(fn){delete pending[code];lazyObs.unobserve(en.target);fn();}
    });
  },{rootMargin:"240px 0px"}):null;
  var POLL=60000, pollTimer=null, pollAbort=null;
  function optionFmt(v,n){var x=Number(v);if(v===null||v===undefined||!isFinite(x))return "—";return x.toFixed(n===undefined?2:n);}
  function optionSigned(v,n){if(v===null||v===undefined)return "—";var x=Number(v);if(!isFinite(x))return "—";return (x>0?"+":"")+x.toFixed(n===undefined?2:n);}
  function optionCls(v){if(v===null||v===undefined)return "";return v>0?"pos":(v<0?"neg":"");}
  function prevOf(d){var i=dates.indexOf(d);return i>0?dates[i-1]:null;}

  function optionApplyTheme(t){
    theme=t;document.documentElement.setAttribute("data-theme",t==="dark"?"dark":"light");
    try{localStorage.setItem("fg_theme",t);}catch(e){}
    var b=document.getElementById("themeToggle");
    if(b){b.querySelector(".tt-ico").textContent=t==="dark"?"☀":"◐";b.querySelector(".tt-label").textContent=t==="dark"?"浅色":"暗色";}
  }

  function dayObj(d){ return (D.chains&&D.chains[d])||extra[d]||null; }

  function ensureDay(d){
    if(!d||dayObj(d))return Promise.resolve();
    var ctrl=(typeof AbortController!=="undefined")?new AbortController():null;
    var timer=setTimeout(function(){if(ctrl)ctrl.abort();},15000);
    var opts=ctrl?{signal:ctrl.signal}:{};
    return fetch("../data/option_chain/cache/eod/"+d+".json",opts)
      .then(function(r){if(!r.ok) throw new Error("eod missing");return r.json();})
      .catch(function(){
        return fetch("../data/option_chain/cache/eod/"+d+".json.gz",opts)
          .then(function(r){return r.json();});
      })
      .then(function(o){extra[d]=o;})
      .catch(function(){})
      .then(function(){clearTimeout(timer);});
  }

  // 当前视图：盘中且选最新日 → today=live, yesterday=最近收盘；否则收盘口径
  function getView(){
    if(live&&live.mode==="live"&&selDate===D.meta.data_date){
      return {cur:{date:live.date,rows:live.rows,px:live.px||{},fwd:live.fwd||{}},
              prev:dayObj(D.meta.data_date),live:true,ts:live.ts};
    }
    return {cur:dayObj(selDate),prev:dayObj(prevOf(selDate)),live:false,ts:selDate};
  }

  function rowsFor(obj,code){ return obj?obj.rows.filter(function(r){return r.underlying===code;}):[]; }
  function expiries(rows){ var s={};rows.forEach(function(r){s[r.expiry]=1;});return Object.keys(s).sort(); }

  // 微笑：每行权价取虚值一侧 IV（K<S 用 P，K>S 用 C，ATM 均值）；虚值缺失留空不借实值侧
  function smile(rows,S){
    var by={};
    rows.forEach(function(r){ (by[r.strike]=by[r.strike]||{})[r.cp]=r; });
    return Object.keys(by).map(Number).sort(function(a,b){return a-b;}).map(function(K){
      var c=by[K].C,p=by[K].P,iv=null;
      if(S!=null&&K<S) iv=p&&p.iv!=null?p.iv:null;
      else if(S!=null&&K>S) iv=c&&c.iv!=null?c.iv:null;
      else { var a=c&&c.iv!=null?c.iv:null,b=p&&p.iv!=null?p.iv:null;
             iv=(a!=null&&b!=null)?(a+b)/2:(a!=null?a:b); }
      return {K:K,iv:iv,C:c,P:p};
    });
  }

  // 剔除孤立反推异常点：IV 超过邻域（左右各至多 2 个有效点）中位数 2.5 倍视为失稳，不画
  function trimSpikes(sm){
    var out=sm.map(function(x){return {K:x.K,iv:x.iv,C:x.C,P:x.P};});
    sm.forEach(function(x,i){
      if(x.iv==null)return;
      var nb=[];
      for(var j=i-1;j>=0&&nb.length<2;j--)if(sm[j].iv!=null)nb.push(sm[j].iv);
      for(var k=i+1;k<sm.length&&nb.length<4;k++)if(sm[k].iv!=null)nb.push(sm[k].iv);
      if(!nb.length)return;
      nb.sort(function(a,b){return a-b;});
      var m=nb[Math.floor(nb.length/2)];
      if(m>0&&x.iv>2.5*m)out[i].iv=null;
    });
    return out;
  }

  // ATM：远期 ±2% 带内双侧 IV 中位数（抗单档 parity 噪声）；带内空时退微笑插值/最近档
  function atmIv(rows,F,sm){
    if(F==null)return null;
    var vs=rows.filter(function(r){return r.iv!=null&&Math.abs(r.strike/F-1)<=0.02;}).map(function(r){return r.iv;});
    if(vs.length){vs.sort(function(a,b){return a-b;});return vs[Math.floor(vs.length/2)];}
    if(!sm||!sm.length)return null;
    var pts=sm.filter(function(x){return x.iv!=null;});
    if(!pts.length)return null;
    for(var i=1;i<pts.length;i++){
      var a=pts[i-1],b=pts[i];
      if(a.K<=F&&b.K>=F)return b.K===a.K?a.iv:a.iv+(b.iv-a.iv)*(F-a.K)/(b.K-a.K);
    }
    var best=null,bd=1e9;
    pts.forEach(function(x){var d=Math.abs(x.K/F-1);if(d<bd){bd=d;best=x.iv;}});
    return best;
  }

  function optionHero(){
    var m=D.meta;
    return '<div class="card"><div class="hero"><div><h1>波动率曲面 · 微笑曲线与持仓增减</h1>'+
      '<div class="sub">每标的一张图：当日 IV 微笑（实线）与昨日（灰虚线）对比，昨日持仓浅色柱 + 日增仓深色柱（认购红/认沽绿），竖线为合成远期（今实/昨虚）。'+
      '横轴为行权价，到期月可切换；两日对比锁定同一到期月。标的按股指 / ETF / 商品·所分组；商品无现货锚，微笑与竖线用合成远期。收盘口径来自交易所官方源，盘中口径来自东财实时快照（自动降级）。</div></div>'+
      '<div class="stamp">数据至 <b>'+esc(m.data_date)+'</b><br>'+dates.length+' 个交易日可用<br>'+esc(m.method.split("；")[0].split("（")[0])+'</div></div></div>';
  }

  function toolbar(){
    var opts=dates.slice().reverse().map(function(d){return '<option value="'+d+'"'+(d===selDate?' selected':'')+'>'+d+'</option>';}).join("");
    return '<div class="toolbar"><div class="grp"><label>交易日</label><select id="dateSel">'+opts+'</select>'+
      '<span id="modeNote" class="mode-badge eod">收盘口径</span></div>'+
      '<div class="grp note">滚轮缩放 · 拖拽平移 · 悬停查看持仓明细</div></div>';
  }

  function optionGroupOf(code){
    var t=D.meta.targets[code]||{};
    if(t.kind==="index")return "股指期权";
    if(t.kind==="etf")return "ETF 期权";
    var ex={shfe:"上期所",czce:"郑商所",gfex:"广期所",dce:"大商所"}[t.ex]||t.ex||"";
    return "商品期权 · "+ex;
  }

  function srcLabel(src){
    return {sse:"SSE 官方IV",szse:"SZSE Delta反推",cffex:"CFFEX BS反推",em:"东财实时",
            czce:"郑商所官方IV",shfe:"上期所 BS反推",gfex:"广期所 BS反推",dce:"sina 快照 BS反推"}[src]||src||"交易所官方";
  }

  function optionCard(code){
    var t=D.meta.targets[code]||{name:code};
    return '<section class="card opt-card" id="opt-'+code+'" data-key="'+code+'">'+
      '<div class="opt-head"><div>'+
        '<div class="opt-title"><span class="dot" style="background:var(--brand)"></span>'+esc(t.name)+' <span class="code">'+code+'</span></div>'+
        '<div class="opt-meta" id="meta-'+code+'"></div>'+
        '<div class="exp-tabs" id="exp-'+code+'"></div>'+
      '</div><div class="opt-atm"><div class="v" id="atm-'+code+'">—</div><div class="k">平值隐波 <span id="atmd-'+code+'"></span></div></div></div>'+
      '<div class="opt-chart" id="chart-'+code+'"></div>'+
      '<div class="opt-foot"><span id="foot-'+code+'"></span><span>IV 左轴% · 增仓右轴张</span></div>'+
      '</section>';
  }

  function optionQuickNav(codes){
    var h='<aside class="quick" id="quickNav"><h3>快速切换</h3>',g="";
    codes.forEach(function(c){var t=D.meta.targets[c]||{name:c};
      var gg=optionGroupOf(c);
      if(gg!==g){h+='<div class="qgroup">'+esc(gg)+'</div>';g=gg;}
      h+='<button class="qitem" data-target="'+c+'"><span class="dot" style="background:var(--brand)"></span><span class="nm">'+esc(t.name)+'</span></button>';});
    h+='<button class="totop" id="totop">↑ 回到顶部</button></aside>';
    return h;
  }

  function activeCodes(){
    var v=getView(); if(!v.cur)return [];
    var seen={};v.cur.rows.forEach(function(r){seen[r.underlying]=1;});
    // 盘中无商品源：商品卡回退最近收盘对，仍列出
    if(v.live){var e=dayObj(D.meta.data_date);if(e)e.rows.forEach(function(r){seen[r.underlying]=1;});}
    // JS 对象纯数字键按数值升序枚举，展示顺序必须用显式 target_order
    var order=D.meta.target_order||Object.keys(D.meta.targets);
    return order.filter(function(c){return seen[c];});
  }

  function optionRender(){
    var codes=activeCodes();
    app.className="";
    var stack="",g="";
    codes.forEach(function(c){
      var gg=optionGroupOf(c);
      if(gg!==g){stack+='<div class="opt-group">'+esc(gg)+'</div>';g=gg;}
      stack+=optionCard(c);
    });
    app.innerHTML=optionHero()+toolbar()+'<div class="opt-layout"><div class="chart-stack">'+
      stack+'</div>'+optionQuickNav(codes)+'</div>'+
      '<div class="card note"><b>口径：</b>'+esc(D.meta.method)+'。ETF 持仓柱按标的信任锚提供：东财快照逐合约持仓求和须与交易所官方每日汇总一致（差≤0.5%）才回灌，周末陈旧快照自动拒绝并明示；更早历史仅 IV 对比；CFFEX 含全历史官方持仓柱。'+
      '微笑取虚值侧 IV、平滑绘制，剔除孤立反推异常点（IV &gt; 邻域中位数 2.5 倍）；今日深色实线 / 昨日同色浅色虚线。'+
      '持仓柱=昨日持仓（浅色）与当日日增（深色）同档叠加，认购红/认沽绿；竖线为合成远期（今实/昨虚）。'+
      '商品期权为美式，BS 欧式反推含早期溢价偏差（认沽侧略高）；大商所官方接口被反爬，用 sina 当日快照、日增靠逐日快照差分（首日无日增）。'+
      '商品覆盖四所全部上市品种（59 个）；分层历史：代表品种保留全历史，其余品种仅最近窗口（回看限窗口，卡脚注明）。'+
      '商品到期日按交易所规则推算；超出交易日历覆盖的远月（次年起）用工作日近似，可能与官方差 1 天。'+
      '<br><b>来源：</b>SSE 官方隐含波动率 / SZSE Delta 反推 / CFFEX 收盘价 BS 反推 / 郑商所官方隐含波动率 / 上期所·广期所收盘价 BS 反推 / 大商所 sina 快照；盘中为东财最新价 BS 反推（商品无盘中源，盘中模式商品卡回退收盘对并在卡脚注明）。r=2%，q=0。</div>';
    document.getElementById("topDate").textContent="数据至 "+D.meta.data_date;
    optionBind();
    Promise.all([ensureDay(selDate),ensureDay(prevOf(selDate))]).then(function(){
      optionRenderCharts();updateMode();
    });
  }

  function optionBind(){
    var ds=document.getElementById("dateSel");
    if(ds)ds.addEventListener("change",function(){
      selDate=ds.value;
      // 选中日与其前一日都要在内存，否则昨日曲线/竖线/持仓对比缺腿
      Promise.all([ensureDay(selDate),ensureDay(prevOf(selDate))]).then(function(){optionRenderCharts();updateMode();});
      updateMode();
    });
    document.querySelectorAll(".qitem").forEach(function(b){
      b.addEventListener("click",function(){var el=document.getElementById("opt-"+b.getAttribute("data-target"));
        if(el)el.scrollIntoView({behavior:"smooth",block:"start"});});
    });
    var top=document.getElementById("totop");
    if(top)top.addEventListener("click",function(){window.scrollTo({top:0,behavior:"smooth"});});
  }

  function bindGlobalUI(){
    var tt=document.getElementById("themeToggle");
    if(tt)tt.addEventListener("click",function(){optionApplyTheme(theme==="dark"?"light":"dark");optionRender();});
    window.addEventListener("resize",function(){charts.resize();});
  }

  function updateMode(){
    var v=getView();
    var badge=document.getElementById("modeBadge"),note=document.getElementById("modeNote");
    var txt=v.live?("盘中快照 "+(v.ts||"").slice(11,16)):"收盘 "+(v.cur?v.cur.date:"—");
    if(badge){badge.textContent=txt;badge.className="mode-badge "+(v.live?"live":"eod");}
    if(note){note.textContent=txt;note.className="mode-badge "+(v.live?"live":"eod");}
  }

  function optionRenderCharts(keepCharts){
    if(!keepCharts){ charts.clear(); chartByCode={}; }
    if(lazyObs)lazyObs.disconnect();
    pending={};
    var v=getView(); if(!v.cur)return;
    var codes=activeCodes();
    codes.forEach(function(code){
      try {
      // 商品无盘中源：盘中模式下商品卡用最近收盘对（今=最新收盘，昨=其前一日）
      var isComm=(D.meta.targets[code]||{}).kind==="commodity";
      var curObj=v.cur, prevObj=v.prev;
      if(v.live&&isComm){curObj=dayObj(D.meta.data_date);prevObj=dayObj(prevOf(D.meta.data_date));}
      if(!curObj)return;
      var cur=rowsFor(curObj,code), prev=rowsFor(prevObj,code);
      var exps=expiries(cur);
      if(!exps.length){
        var m0=document.getElementById("meta-"+code);
        if(m0)m0.innerHTML="<span class='warn'>该日无此品种链（历史窗口外）</span>";
        var a0=document.getElementById("atm-"+code);if(a0)a0.textContent="—";
        var d0=document.getElementById("atmd-"+code);if(d0)d0.innerHTML="";
        var f0=document.getElementById("foot-"+code);if(f0)f0.textContent="";
        return;
      }
      var exp=expSel[code]&&exps.indexOf(expSel[code])>=0?expSel[code]:exps[0];
      expSel[code]=exp;
      var S=curObj.px?curObj.px[code]:null, Sp=prevObj&&prevObj.px?prevObj.px[code]:null;
      // 定价锚=每到期月 parity 合成远期（缺失退现货）；微笑虚值侧/竖线/ATM 都用它
      var fwd=(curObj.fwd||{})[code]||{}, fwdP=((prevObj&&prevObj.fwd)||{})[code]||{};
      var cR=cur.filter(function(r){return r.expiry===exp;});
      var pR=prev.filter(function(r){return r.expiry===exp;});
      var F=fwd[exp]!=null?fwd[exp]:S, Fp=fwdP[exp]!=null?fwdP[exp]:Sp;
      var smT=trimSpikes(smile(cR,F)), smP=trimSpikes(smile(pR,Fp));
      var atmT=atmIv(cR,F,smT), atmP=atmIv(pR,Fp,smP);
      // 柱只画在曲线展示的行权价窗口内，避免深虚值离群柱撑乱右轴
      var win=smT.filter(function(x){return x.iv!=null;});
      if(!win.length)win=smP.filter(function(x){return x.iv!=null;});
      var kmin=win.length?win[0].K:-Infinity, kmax=win.length?win[win.length-1].K:Infinity;
      function inWin(r){return r.strike>=kmin&&r.strike<=kmax;}
      function oiY(r){return r.oi!=null?(r.oi_chg!=null?r.oi-r.oi_chg:r.oi):null;}
      var barCY=cR.filter(function(r){return r.cp==="C"&&oiY(r)!=null&&inWin(r);}).map(function(r){return [r.strike,oiY(r)];});
      var barPY=cR.filter(function(r){return r.cp==="P"&&oiY(r)!=null&&inWin(r);}).map(function(r){return [r.strike,oiY(r)];});
      var barC=cR.filter(function(r){return r.cp==="C"&&r.oi_chg!=null&&inWin(r);}).map(function(r){return [r.strike,r.oi_chg];});
      var barP=cR.filter(function(r){return r.cp==="P"&&r.oi_chg!=null&&inWin(r);}).map(function(r){return [r.strike,r.oi_chg];});
      var hasBars=barC.length>0||barP.length>0;
      var hasOI=barCY.length>0||barPY.length>0;
      var maxAbs=0,minChg=0;barC.concat(barP).forEach(function(p){maxAbs=Math.max(maxAbs,Math.abs(p[1]));minChg=Math.min(minChg,p[1]);});
      var maxOI=0;barCY.concat(barPY).forEach(function(p){maxOI=Math.max(maxOI,p[1]);});

      // 到期月 tab
      var tabEl=document.getElementById("exp-"+code);
      if(tabEl){tabEl.innerHTML=exps.map(function(e){
        var days=Math.round((new Date(e)-new Date(curObj.date))/86400000);
        return '<button data-exp="'+esc(e)+'" class="'+(e===exp?'active':'')+'">'+esc(e.slice(2,7).replace("-","/"))+'<span class="d">'+days+'天</span></button>';
      }).join("");
        tabEl.querySelectorAll("button").forEach(function(b){
          b.addEventListener("click",function(){expSel[code]=b.getAttribute("data-exp");optionRenderCharts();});});
      }
      var metaEl=document.getElementById("meta-"+code);
      if(metaEl){
        // 商品无现货序列：只显示合成远期锚
        var spotSeg=S!=null?("标的价 <b>"+optionFmt(S,3)+"</b> · 昨日 "+optionFmt(Sp,3)+" · "):"";
        metaEl.innerHTML=spotSeg+"合成远期 <b>"+optionFmt(F,2)+"</b> · 到期 "+esc(exp)+" · 合约 "+cR.length+(pR.length?"":" · <span class='warn'>昨日无此到期月</span>");
      }
      var atmEl=document.getElementById("atm-"+code);
      if(atmEl)atmEl.textContent=optionFmt(atmT,2);
      var atmdEl=document.getElementById("atmd-"+code);
      if(atmdEl){var d=(atmT!=null&&atmP!=null)?atmT-atmP:null;
        atmdEl.innerHTML='<span class="'+optionCls(d)+'">'+optionSigned(d,2)+'</span>';}
      var footEl=document.getElementById("foot-"+code);
      if(footEl){
        var src0=cR.length?cR[0].src:"";
        var dceNote=(src0==="dce"&&!hasBars)?" · 日增待快照积累":"";
        var tierNote=(isComm&&(D.meta.deep_hist||[]).indexOf(code)<0)?" · 回看限最近窗口":"";
        footEl.textContent="来源 "+(v.live&&src0==="em"?"东财实时":srcLabel(src0)+(v.live?"（收盘）":""))+" · "+(curObj.date||"")
          +(hasBars||hasOI?"":" · 该日无逐合约持仓")+dceNote+tierNote;
      }

      var el=document.getElementById("chart-"+code);
      if(!el)return;   // echarts 缺失不在这里 return：draw 调用点已带 WB.lazyECharts.ensure() 懒加载守卫（79d8a61 批次遗漏）
      var curve=cssVar("--neu")||"#1e88ff";
      var gray=cssVar("--text-3")||"#999";
      var red="#ef4444",green="#22c55e";
      var lineT=smT.filter(function(x){return x.iv!=null;}).map(function(x){return [x.K,x.iv];});
      var lineP=smP.filter(function(x){return x.iv!=null;}).map(function(x){return [x.K,x.iv];});
      var mark=[];
      if(F!=null)mark.push({xAxis:F,lineStyle:{color:curve,type:"solid",width:1.5},label:{show:false}});
      if(Fp!=null)mark.push({xAxis:Fp,lineStyle:{color:gray,type:"dashed",width:1},label:{show:false}});

      var series=[];
      // 昨仓浅色柱 + 日增深色柱同档叠加（barGap -100%），认购/认沽两组并列
      if(hasOI){
        series.push({name:"认购昨仓",type:"bar",yAxisIndex:1,data:barCY,z:1,itemStyle:{color:red,opacity:.3},barWidth:8});
        series.push({name:"认购日增",type:"bar",yAxisIndex:1,data:barC,z:2,itemStyle:{color:red,opacity:.9},barWidth:8,barGap:"-100%"});
        series.push({name:"认沽昨仓",type:"bar",yAxisIndex:1,data:barPY,z:1,itemStyle:{color:green,opacity:.3},barWidth:8,barGap:"20%"});
        series.push({name:"认沽日增",type:"bar",yAxisIndex:1,data:barP,z:2,itemStyle:{color:green,opacity:.9},barWidth:8,barGap:"-100%"});
      } else if(hasBars){
        series.push({name:"认购日增",type:"bar",yAxisIndex:1,data:barC,z:2,itemStyle:{color:red,opacity:.9},barWidth:8});
        series.push({name:"认沽日增",type:"bar",yAxisIndex:1,data:barP,z:2,itemStyle:{color:green,opacity:.9},barWidth:8,barGap:"20%"});
      }
      series.push({name:"昨日",type:"line",data:lineP,smooth:true,symbol:"circle",symbolSize:3,showSymbol:true,
        lineStyle:{color:curve,opacity:.3,width:1.2,type:"dashed"},itemStyle:{color:curve,opacity:.3},connectNulls:false,z:2});
      series.push({name:"今日",type:"line",data:lineT,smooth:true,symbol:"emptyCircle",symbolSize:5,showSymbol:true,
        lineStyle:{color:curve,width:2.5},itemStyle:{color:curve},connectNulls:false,z:3,
        markLine:{symbol:"none",silent:true,data:mark}});

      var opt={
        animation:false,
        grid:{left:46,right:52,top:30,bottom:30},
        legend:{data:["今日","昨日"].concat(hasOI?["认购昨仓","认购日增","认沽昨仓","认沽日增"]:(hasBars?["认购日增","认沽日增"]:[])),top:0,textStyle:{color:cssVar("--text-2"),fontSize:11},itemWidth:14},
        tooltip:{trigger:"axis",axisPointer:{type:"cross"},
          formatter:function(ps){
            if(!ps.length)return "";
            var K=ps[0].axisValue;
            var hit=smT.filter(function(x){return x.K==K;})[0]||{};
            var ph=smP.filter(function(x){return x.K==K;})[0]||{};
            var h="<b>行权价 "+K+"</b><br>";
            h+="今日 IV："+optionFmt(hit.iv,2)+"% · 昨日："+optionFmt(ph.iv,2)+"%<br>";
            if(hit.C)h+="<span style='color:"+red+"'>认购</span> 昨仓 "+optionFmt(oiY(hit.C),0)+" · 今仓 "+optionFmt(hit.C.oi,0)+" · 日增 "+optionSigned(hit.C.oi_chg,0)+" · 昨日增 "+optionSigned(ph.C&&ph.C.oi_chg,0)+"<br>";
            if(hit.P)h+="<span style='color:"+green+"'>认沽</span> 昨仓 "+optionFmt(oiY(hit.P),0)+" · 今仓 "+optionFmt(hit.P.oi,0)+" · 日增 "+optionSigned(hit.P.oi_chg,0)+" · 昨日增 "+optionSigned(ph.P&&ph.P.oi_chg,0);
            return h;
          }},
        xAxis:{type:"value",scale:true,axisLabel:{color:cssVar("--text-3"),fontSize:10},
          axisLine:{lineStyle:{color:cssVar("--line")}},splitLine:{show:false}},
        yAxis:[
          {type:"value",scale:true,axisLabel:{color:cssVar("--text-3"),fontSize:10,formatter:"{value}%"},
            splitLine:{lineStyle:{color:cssVar("--line")}}},
          {type:"value",min:(hasBars||hasOI)?minChg:null,max:(hasBars||hasOI)?Math.max(maxOI,maxAbs,1):null,
            axisLabel:{color:cssVar("--text-3"),fontSize:10},splitLine:{show:false}}
        ],
        dataZoom:[{type:"inside",xAxisIndex:0,zoomOnMouseWheel:true,moveOnMouseMove:true,moveOnMouseWheel:false}],
        series:series
      };
      var draw=function(){
        var ch=chartByCode[code];
        if(!ch){ ch=echarts.init(el); chartByCode[code]=ch; charts.push(ch); }
        ch.setOption(opt, true);
      };
      if(lazyObs){el.setAttribute("data-code",code);pending[code]=function(){if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(draw);else draw();};lazyObs.observe(el);}
      else if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(draw);else draw();
      } catch(e){ if(window.console) console.warn("option card failed:", code, e); }
    });
    updateMode();
  }

  function optionPoll(){
    if(document.hidden) return;
    if(pollAbort){ try{ pollAbort.abort(); }catch(e){} }
    pollAbort = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var ctrl = pollAbort;
    var timer = setTimeout(function(){ if(ctrl) ctrl.abort(); }, 12000);
    var opts = {headers:{}};
    if(ctrl) opts.signal = ctrl.signal;
    if(lastEtag) opts.headers["If-None-Match"] = lastEtag;
    fetch("/api/option/state", opts).then(function(r){
      if(r.status===304) return null;
      lastEtag = r.headers.get("ETag") || lastEtag;
      return r.json();
    }).then(function(s){
      clearTimeout(timer);
      if(!s) return;
      if(s&&s.ok&&s.mode==="live"){live=s;if(selDate===D.meta.data_date)optionRenderCharts(true);else updateMode();}
      else {live=null;updateMode();}
    }).catch(function(){
      clearTimeout(timer);
      live=null;updateMode();
    });
  }

  function startPolling(){
    if(pollTimer){ clearInterval(pollTimer); pollTimer=null; }
    if(document.hidden) return;
    optionPoll();
    pollTimer=setInterval(optionPoll,POLL);
  }

  document.addEventListener("visibilitychange",function(){
    if(document.hidden){
      if(pollTimer){ clearInterval(pollTimer); pollTimer=null; }
      if(pollAbort){ try{ pollAbort.abort(); }catch(e){} }
    }else{
      startPolling();
    }
  });

  bindGlobalUI();
  optionApplyTheme(theme);
  optionRender();
  startPolling();
})();