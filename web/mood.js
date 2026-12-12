/* 情绪面板控制器（W6 Phase B）：本文件只做数据装配、渲染、ECharts 图表、历史回放与事件绑定；
   纯统计 / 判读文案 / 卡片 HTML 在 web/lib/mood/{stats,text,ui}.js（mood.html 先于本文件加载）。 */
(function(){
  "use strict";
  var app = document.getElementById("app");
  if(!assertShape(window.MOOD_DATA, ["data_date", "composite", "panels"])){
    app.innerHTML = '<div class="loading">数据不完整（缺少 data_date/composite/panels）；请先运行 python -m workbench.pipeline.build_mood。</div>';
    return;
  }
  var D = window.MOOD_DATA;
  var panels = D.panels || {};
  var order = D.order || Object.keys(panels);
  var flags = D.proxy_flags || {};
  // W6 Phase B：纯统计/判读文案/卡片 HTML 在 web/lib/mood/（mood.html 先于本文件加载）。
  var M = (window.WB && window.WB.mood) || {};
  var S = M.stats, TXT = M.text, U = M.ui;
  var charts = newChartRegistry();
  var renderOneChart = null;  // 由 moodRenderCharts() 赋值，PCR 标签切换也复用同一渲染器
  // ---------------- ECharts 懒加载（W6 Phase C） ----------------
  // 首屏不再阻塞约 1MB 的 echarts.min.js：真正要画图时才注入（web/lib/lazy_echarts.js）。
  // 加载失败时数值/分位/详细解读/历史回放文字照常可用，只在页首给出可读提示。
  var echartsPending = null;  // 等待图表组件就绪后的渲染请求（最新一次覆盖旧请求）
  function moodChartsUnavailable(err){
    if(window.console) console.warn("mood charts unavailable:", err);
    var host = document.getElementById("app");
    if(!host || document.getElementById("chartLoadWarn")) return;
    var msg = (window.WB && window.WB.lazyECharts)
      ? window.WB.lazyECharts.message(err) : String(err || "未知错误");
    host.insertAdjacentHTML("afterbegin",
      '<div class="note" id="chartLoadWarn" role="alert" style="margin-bottom:14px">'+
      '<b>图表组件（ECharts）加载失败：</b>'+esc(msg)+
      '。当前数值、分位、详细解读与历史回放文字不受影响；请刷新页面重试。</div>');
  }
  function renderChartsWithECharts(){
    if(window.echarts){ moodRenderCharts(); return; }
    var LE = window.WB && window.WB.lazyECharts;
    if(!LE){ moodChartsUnavailable(new Error("缺少 web/lib/lazy_echarts.js")); return; }
    echartsPending = moodRenderCharts;
    LE.ensure().then(function(){
      var run = echartsPending;
      echartsPending = null;
      var warn = document.getElementById("chartLoadWarn");
      if(warn && warn.parentNode) warn.parentNode.removeChild(warn);  // 重试成功后撤掉提示
      if(run) run();
    }).catch(function(err){
      echartsPending = null;
      moodChartsUnavailable(err);
    });
  }
  var range = "all";  // 3y / 5y / 10y / all
  var RANGES = [["3y","近3年"],["5y","近5年"],["10y","近10年"],["all","全部"]];
  var pcrActive = "all";  // PCR 卡片标签：all / hs300 / zz1000；只影响展示，不影响综合分
  // 四个分位格口径不同：前三是「情绪分」在各自窗口内的排名，第四是「原始值」全历史
  // expanding 分位（反向指标方向相反）。hover 提示避免把四格当成同一量纲横向比较。
  var PCT_TIP = TXT.PCT_TIP;
  // 默认显示全历史的卡片：主分项/结构/信号卡默认全显，值同时用作图下提示语。
  // 例外：adv_ratio（上涨家数占比与动能广度）、mcclellan、arms（阿姆氏指标 TRIN）按日频主卡惯例默认只显示最近两年。
  var ALL_HISTORY_HINT = {
    holder_change: "月频序列自 2015-12 以来的完整周期",
    below_net: "历次大底的破净峰值",
    rp: "历次股债性价比极值",
    dgz: "行业低估广度的完整周期",
    pgjj_zsy: "基金赚钱效应的完整周期",
    fx_fe: "新基金发行冷热的完整周期",
    zzpgnh: "持有偏股基金回报的完整周期",
    magic: "神奇指标股债性价比比的完整周期",
    etf300_ratio: "ETF 持仓占流通市值变化的完整周期",
    margin_growth: "两融增速牛熊切换的完整周期"
  };
  function isAllHistoryKey(k){
    if(!k) return false;
    if(k==="adv_ratio") return false;  // 上涨家数占比与动能广度：默认最近 2 年
    if(k==="mcclellan") return false;  // 麦克莱伦摆动值：默认最近 2 年，长历史会把当前波动压平
    if(k==="arms") return false;       // 阿姆氏指标 TRIN：默认最近 2 年，长历史会把当前波动压平
    if(ALL_HISTORY_HINT[k] !== undefined) return true;
    if(k==="crowding" || k==="margin_index" || k==="turning") return true;
    if(order.indexOf(k)>=0) return true;
    var macro = D.macro_order || Object.keys(D.macro_panels||{});
    var signal = D.signal_order || Object.keys(D.signal_panels||{});
    return macro.indexOf(k)>=0 || signal.indexOf(k)>=0;
  }
  // 动态历史结论：build_mood.py 的 build_facts() 每次构建重算；{@key} 替换在 lib/mood/ui.js。
  var expandFacts = U.expandFacts;
  // 判读文案（MEANING / DETAIL / PCT_KEYS）在 lib/mood/text.js；页面只保留 interpretation 组装。
  var MEANING = TXT.MEANING, PCT_KEYS = TXT.PCT_KEYS;
  function interpretation(k,p){
    var s=Number(p.score)||50;
    var pf=Number(p.pct_all)||0;
    // 2026-11-20 复核修复：MEANING 的 low/high 一律按「原始值低/高」撰写，
    // 此前用情绪分 s 判断，导致反向指标(rp/dgz/magic)的解读整体说反：
    // 例 rp 处 97 分位却显示「风险补偿被压缩、情绪偏乐观」。
    // 现统一按原始值历史分位取文案，情绪分仍照常显示。
    var lvl = pf<35?"low":(pf>65?"high":"mid");
    var m = (MEANING[k]||{})[lvl] || "该指标处于历史中性区间。";
    var srcHint = (flags[k]&&flags[k]!=="精确") ? "（"+flags[k]+"口径，仅作方向参考）" : "";
    // 麦克莱伦：卡片分位是「动能」（EMA19−EMA39 的差）的排名，与当日净广度（宽度水平）
    // 常不同向——大面积下跌日摆动值仍可为正。必须把两个分位并列写出来，
    // 否则「5000 家下跌却 64 分位」会被读成数据错误。
    if(k==="mcclellan"){
      var lv=mccLevel(p);
      var head="当前摆动值 <b>"+moodFmt(p.value,2)+"</b>pp（历史 <b>"+moodFmt(pf,0)+"</b> 分位）";
      if(lv) return head+"，当日净广度 <b>"+moodFmt(lv.value,2)+"</b>pp（历史 <b>"+moodFmt(lv.pct,0)+
        "</b> 分位）。两者不同向是正常的：前者是 EMA19−EMA39 的<b>动能</b>分位，后者才是当日<b>宽度水平</b>的分位。"+m+srcHint;
      return head+"。分位对象是 EMA19−EMA39 的<b>动能</b>，不是当日涨跌家数。"+m+srcHint;
    }
    // 结构指标 / 新增观察卡以「原始值历史分位」表述，与卡片显示的数字一致
    if(k==="etf300_ratio" || k==="a_pb" || PCT_KEYS[k]){
      return "当前值 <b>"+moodFmt(p.value,2)+esc(p.unit||"")+"</b>，处于历史 <b>"+moodFmt(pf,0)+"</b> 分位。"+m+srcHint;
    }
    var label = p.score_label ? esc(p.score_label) : "情绪分";
    return "当前值 <b>"+moodFmt(p.value, p.unit==="个"?0:2)+esc(p.unit||"")+"</b>，" + label + " <b>"+moodFmt(s,1)+"</b>（"+esc(p.state||"")+"），原始值处于历史 <b>"+moodFmt(pf,0)+"</b> 分位。"+m+srcHint;
  }
  // ---------------- 分项详细解读：动态诊断 ----------------
  // 沪深300 收盘价（由 build_mood.py 注入），用于「同分位区间的历史前瞻收益」描述统计。
  // 这是可核查的样本统计，不是预测模型：样本重叠、未计成本、宏观环境不同，一律在文案中标注。
  var HS = (function(){
    var a=D.hs300_close||[], ds=[], vs=[], map={};
    for(var i=0;i<a.length;i++){ ds.push(a[i][0]); vs.push(Number(a[i][1])); map[a[i][0]]=i; }
    return {dates:ds, vals:vs, map:map, n:vs.length};
  })();
  // ---------------- 历史回放：point-in-time 重算 ----------------
  // history[i].pct 由 expanding(min_periods=20).rank(pct=True) 生成，每个点只用到
  // 当日为止的数据，因此可严格重建任意历史日的读数，不存在前视偏差。
  // lock=true 时鼠标悬停不再改日期；collapsed=true 时顶部状态条缩成角标
  var replay = {on:false, date:null, timer:null, lock:false, collapsed:false, hoverDate:null};
  function panelByKey(k){
    if(k==="crowding") return D.crowding_panel;
    var p = panels[k] || (D.signal_panels||{})[k] || (D.macro_panels||{})[k] || null;
    if(k==="pcr" && p && p.variants && p.variants[pcrActive]) return p.variants[pcrActive];
    return p;
  }
  // 全历史基准（每 20 个交易日取样）在 lib/mood/stats.js；HS 由本页数据装配生成。
  var HS_BASE = S.hsBase(HS);

  // 纯统计统一走 lib/mood/stats.js（唯一实现，Node 单测覆盖）；页面只保留参数绑定。
  function rangeData(h){ return S.rangeData(h, range, D.data_date); }
  function snapshot(k,p,date){ return S.snapshot(HS, k, p, date); }
  function recentYearsStart(dates, years){ return S.recentYearsStart(dates, years); }
  function dataZoomOpt(cfg){ return S.dataZoomOpt(cfg, cssVar); }

  // 卡片/详细解读 HTML 统一走 lib/mood/ui.js；页面注入数据上下文与页面专属钩子。
  var BT_CTX = {data: D, order: order, panels: panels, hs: HS, hsBase: HS_BASE};
  U.init({
    data: D, order: order, panels: panels, flags: flags, facts: D.facts || {},
    dataDate: D.data_date, hs: HS, hsBase: HS_BASE,
    hooks: {
      interpretation: function(k,p){ return interpretation(k,p); },
      researchBadge: function(key,p){ return researchBadge(key,p); },
      researchSection: function(k,p){ return researchSection(k,p); },
      mccSection: function(k,p){ return mccDiagSection(k,p); },
      chartNote: function(k){ return cardChartNote(k); },
      scoreHint: function(k,p){ return cardScoreHint(k,p); }
    }
  });
  function detailBox(k,p,title){
    if(!p) return "";
    var secs=U.diagSections(k,p);
    return '<div class="detail-box collapsed" data-detail="'+esc(k)+'">'+
      '<div class="detail-hd" data-detail-toggle="1"><span class="dt">'+esc(title||"详细解读")+'</span><span class="dhint">点击标题可收起 / 展开</span></div>'+
      '<div class="detail-body">'+secs.join("")+'</div></div>';
  }

  function compDetailHtml(ctx){
    return '<div class="detail-box collapsed" data-detail="__composite__">'+
      '<div class="detail-hd" data-detail-toggle="1"><span class="dt">详细解读 · 综合情绪分</span><span class="dhint">点击标题可收起 / 展开</span></div>'+
      '<div class="detail-body">'+U.compSections(ctx).join("")+'</div></div>';
  }

  // ---------------- 回放：局部刷新，只改文字与数字，不重建图表 ----------------
  function setReplayDate(date){ if(!date) return; replay.date=date; replay.hoverDate=date; refreshReplay(); }
  // 逐交易日切换（不是自然日）：用注入的沪深300收盘价序列作为交易日历
  var TRADE_DATES = (D.hs300_close||[]).map(function(x){ return x[0]; });
  function stepReplay(delta){
    if(!TRADE_DATES.length) return;
    var cur = replay.date || D.data_date || TRADE_DATES[TRADE_DATES.length-1], i=-1;
    for(var j=0;j<TRADE_DATES.length;j++){ if(TRADE_DATES[j]<=cur) i=j; else break; }
    if(i<0) i=0;
    var ni=Math.max(0,Math.min(TRADE_DATES.length-1,i+delta));
    replay.lock=true;
    setReplayDate(TRADE_DATES[ni]);
  }
  function scheduleReplay(date){
    if(!replay.on || replay.lock || !date || date===replay.date) return;
    if(replay.timer) clearTimeout(replay.timer);
    replay.timer=setTimeout(function(){ setReplayDate(date); },110);
  }
  function refreshReplay(){
    var date=replay.on?replay.date:null, i, j, e;
    var banner=document.getElementById("replayBanner");
    if(banner){
      banner.style.display=date?"flex":"none";
      var bd=document.getElementById("replayBannerDate");
      if(bd) bd.textContent=date||"—";
      banner.classList.toggle("mini",!!replay.collapsed);
    }
    var toolbar=document.getElementById("replayToolbar");
    if(toolbar) toolbar.classList.toggle("on",!!date);
    if(app && app.classList) app.classList.toggle("replay-on",!!date);
    function setTag(db,d){
      if(!db) return;
      var tag=db.querySelector(".replay-tag"), hd=db.querySelector(".detail-hd .dt");
      if(d){
        if(!tag && hd){ tag=document.createElement("span"); tag.className="replay-tag"; hd.appendChild(tag); }
        if(tag) tag.textContent="回放 "+d;
      } else if(tag && tag.parentNode) tag.parentNode.removeChild(tag);
    }
    var boxes=app.querySelectorAll(".panel[data-panel]");
    for(i=0;i<boxes.length;i++){
      var box=boxes[i], k=box.getAttribute("data-panel"), p=panelByKey(k);
      if(!p) continue;
      var q=date?snapshot(k,p,date):null, noData=!!date&&!q, v=q||p;
      var isMain=!!panels[k] || k==="crowding";
      box.classList.toggle("replaying",!!date);
      var cell=function(n){ return box.querySelector('[data-cell="'+n+'"]'); };
      var db=box.querySelector('.detail-box[data-detail]');
      var st=(p.history&&p.history.length)?p.history[0].date:"—";
      if(noData){
        // 数据源起点晚于回放日：绝不能静默显示当前值，否则会把今天的读数当成历史
        if((e=cell("value"))) e.textContent="—";
        if((e=cell("score"))) e.textContent="—";
        for(j=0;j<4;j++){ var c=cell("p"+j); if(c) c.textContent="—"; }
        if((e=cell("interp"))) e.innerHTML='<b>数据解读：</b><b style="color:var(--cau)">'+esc(date)+' 该指标尚无数据</b>（历史起点 '+esc(st)+'），这一天不存在可重现的解读。';
        if(db){ var nd=db.querySelector(".detail-body"); if(nd) nd.innerHTML='<div class="dsec full"><div class="dt">历史回放 · 当日无数据</div>该指标起于 <b>'+esc(st)+'</b>，'+esc(date)+' 尚未开始记录，本页不生成解读。这是各数据源历史起点不同所致，不是计算错误；同页其他卡片照常回放。</div>'; }
      } else {
        if((e=cell("value"))) e.textContent=moodFmt(v.value, p.unit==="个"?0:2);
        if((e=cell("score"))){
          e.textContent=moodFmt(isMain?v.score:v.pct_all, 1);
          if(isMain) e.style.color=stateColor(v.state);
        }
        var arr=[v.pct_3y,v.pct_5y,v.pct_10y,v.pct_all];
        for(j=0;j<4;j++){ var c2=cell("p"+j); if(c2) c2.textContent=moodFmt(arr[j],0); }
        if((e=cell("interp"))) e.innerHTML='<b>数据解读：</b>'+expandFacts(interpretation(k,v));
        if(db){ var body=db.querySelector(".detail-body"); if(body) body.innerHTML=expandFacts(U.diagSections(k,v).join("")); }
      }
      if((e=cell("state")) && isMain){
        e.textContent=noData?"无数据":v.state;
        e.className="pstate "+(noData?"":stateCls(v.state));
      }
      setTag(db,date);
      var aux=box.querySelectorAll('[data-cell="aux"]');
      for(j=0;j<aux.length;j++) aux[j].style.display=date?"none":"";
    }
    var cdb=app.querySelector('.detail-box[data-detail="__composite__"]');
    if(cdb){
      var cbody=cdb.querySelector(".detail-body");
      if(cbody) cbody.innerHTML=expandFacts(U.compSections(date?{date:date}:null).join(""));
      setTag(cdb,date);
    }
    var inp=document.getElementById("replayDate");
    if(inp && date && inp.value!==date) inp.value=date;
    var btn=document.getElementById("replayBtn");
    if(btn) btn.textContent=replay.on?"退出回放":"开启回放";
    var lockBtn=document.getElementById("replayLockBtn");
    if(lockBtn){
      lockBtn.textContent=replay.lock?"解除锁定":"锁定当前日期";
      lockBtn.classList.toggle("locked",replay.lock);
    }
    var bmode=document.getElementById("replayBannerMode");
    if(bmode) bmode.textContent=replay.lock?"日期已锁定":"跟随鼠标（单击图表可锁定）";
    var collapseBtn=document.getElementById("replayCollapse");
    if(collapseBtn) collapseBtn.textContent=replay.collapsed?"展开":"收起";
    var hint=document.getElementById("replayHint");
    if(hint) hint.textContent = !replay.on
      ? "开启后，把鼠标移到任意走势图上即可重现那一天的读数与解读"
      : (replay.lock
          ? "已锁定 "+(date||"—")+" · 鼠标移动不会再切换日期；点「解除锁定」恢复跟随，或用上一天/下一天、← → 逐日切换"
          : "跟随鼠标中 · 单击图表任意位置即可锁定该日，之后可自由移动鼠标；也可用日期框、上一天/下一天或 ← →");
  }
  function bindReplayEvents(){
    for(var i=0;i<charts.length;i++){
      var c=charts.at(i);
      if(c.__replayBound) continue;
      var ds;
      try{ var op=c.getOption(); ds=op&&op.xAxis&&op.xAxis[0]&&op.xAxis[0].data; }catch(err){ continue; }
      if(!ds || !ds.length) continue;
      c.__replayBound=true;
      (function(dates, chart){
        chart.on("updateAxisPointer",function(ev){
          if(!replay.on) return;
          var ai=ev&&ev.axesInfo&&ev.axesInfo[0];
          if(!ai || ai.axisDim!=="x") return;
          var d=(typeof ai.value==="string" && /^\d{4}-/.test(ai.value)) ? ai.value : dates[Number(ai.value)];
          if(!d || !/^\d{4}-\d{2}-\d{2}$/.test(d)) return;
          replay.hoverDate=d;        // 始终记住鼠标所指的那一天（点击时用它）
          if(replay.lock) return;    // 锁定后鼠标移动不再切换日期
          scheduleReplay(d);
        });
        // 单击图表 = 锁定鼠标所指的那一天，之后可自由把鼠标移出图表去读文字
        // 日期来自 axisPointer 而非 convertFromPixel（后者在部分图表返回 null），
        // 因此区间切换/主题重建实例后依然有效；DOM 监听只挂一次。
        var dom=chart.getDom();
        if(!dom || dom.__replayClickBound) return;
        dom.__replayClickBound=true;
        dom.addEventListener("click",function(ev){
          if(!replay.on) return;
          var r=dom.getBoundingClientRect(), px=ev.clientX-r.left, py=ev.clientY-r.top;
          try{  // 点到 dataZoom 滑块等绘图网格外的区域时不锁定
            var inst=(window.echarts&&echarts.getInstanceByDom)?echarts.getInstanceByDom(dom):null;
            if(inst && !inst.containPixel({gridIndex:0},[px,py])) return;
          }catch(e){}
          var d=replay.hoverDate||replay.date;
          if(!d) return;
          replay.lock=true;
          setReplayDate(d);
        });
      })(ds,c);
    }
  }

  var theme = (function(){ try{ return localStorage.getItem("fg_theme")||localStorage.getItem("mood_theme")||"light"; }catch(e){ return "light"; } })();
  function moodApplyTheme(t){
    theme = t;
    document.documentElement.setAttribute("data-theme", t==="dark"?"dark":"light");
    try{ localStorage.setItem("mood_theme", t); localStorage.setItem("fg_theme", t); }catch(e){}
    var btn = document.getElementById("themeToggle");
    if(btn){ btn.querySelector(".tt-ico").textContent = t==="dark"?"☀":"◐"; btn.querySelector(".tt-label").textContent = t==="dark"?"浅色":"暗色"; }
    if(charts.length){ charts.forEach(function(c){ try{ c.dispose(); }catch(e){} }); charts.clear(); renderChartsWithECharts(); }
  }
  moodApplyTheme(theme);

  // 格式化统一走 web/lib/core/format.js（唯一实现）；保留旧页面「null/空串按 0 显示」
  // 的 Number() 语义（历史回放里早期样本缺少窗口分位），避免既有回放读数文案变化。
  function moodFmt(v,n){ return window.WB.core.fmt(v===null||v==="" ? 0 : v, n); }
  // 麦克莱伦「当日净广度」水平分位（纯计算）在 lib/mood/stats.js；同名包装保留兼容。
  function mccLevel(p){ return S.mccLevel(p); }
  function stateCls(st){ return st==="积极"?"s1":(st==="谨慎"?"s3":"s2"); }
  // 扩展观察卡片：HTML 结构在 lib/mood/ui.js；页面专属文案/详情壳在此，通过钩子注入。
  function extraCardHtml(k, p, group, tag, badge){
    return U.extraCardHtml(k, p, group, tag, badge, {detailHtml: detailBox(k, p, "详细解读 · " + (p && p.name || ""))});
  }

  // 麦克莱伦的 score_hint 在数据端容易被读成当日涨跌家数；页面统一改成「动能」措辞。
  function cardScoreHint(k, p){
    return (k==="mcclellan") ? "（越高=短期动能越强；不是当日涨跌家数）" : (p.score_hint||"");
  }

  // 扩展观察卡片的图下说明：页面专属文案，lib/mood/ui.js 通过 chartNote 钩子插入。
  function cardChartNote(k){
    if(k==="holder_change") return '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">月频序列默认显示 <b>2015-12 以来全历史</b>（不套用其他卡片的「最近两年」默认窗口）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。辅助线为滚动 12 月增持/减持总额。</div>';
    if(k==="mcclellan") return '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认只显示<b>最近两年</b>（摆动值是快慢 EMA 之差、量纲小，展开全历史会把当前波动压平）；<b>左轴＝摆动值（动能）</b>，<b style="color:#d98a2b">右轴＝当日净广度（宽度水平）</b>，两条线量级不同、请各看各轴，<b>交点没有含义</b>。顶部「查看区间」可切到 3/5/10 年或全部。</div>';
    if(k==="arms") return '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认只显示<b>最近两年</b>（TRIN 历史极值会被长周期压平，聚焦近两年更易读当前量能分配）；顶部「查看区间」可切到 3/5/10 年或全部，图上滚轮/滑块可继续缩放细节。</div>';
    if(isAllHistoryKey(k) && k!=="holder_change") return '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认显示<b>全历史</b>（'+(ALL_HISTORY_HINT[k] || "便于看完整周期")+'）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。</div>';

    return "";
  }

  // 麦克莱伦专用详细解读段（页面专属：需要 mccLevel 与当日 unit）；lib 的 diagSections 通过钩子插入。
  function mccDiagSection(k, p){
    if(k!=="mcclellan") return null;
    var cur=Number(p.value), unit=esc(p.unit||"");
    var pf=Number(p.pct_all);
    var mccLv=mccLevel(p);
    if(!mccLv) return null;
    return {title:"动能分位 vs 宽度分位 · 两个数字别混用", body:
        '摆动值 <b>'+moodFmt(cur,2)+unit+'</b> 的历史分位 <b>'+moodFmt(pf,0)+'</b>；当日净广度 <b>'+moodFmt(mccLv.value,2)+'pp</b> 的历史分位 <b>'+moodFmt(mccLv.pct,0)+'</b>。'+
        '前者是 EMA19 与 EMA39 的差（短期动能是否强于中期动能），后者是当日涨跌家数的净占比（宽度水平）。'+
        '单日大跌会同时压低两者，但摆动值要先抵消中期均线，所以下跌初期它常仍为正——「大面积下跌 + 动能分位偏中高」并不矛盾，也不是数据错误。'+
        '读<b>当下宽度</b>看净广度分位，读<b>动能方向</b>看摆动值分位。'};
  }
  // 2026-12-09 研究校验：只回答「这张卡的 70/30 赔率读法能不能检验、结论是什么」，
  // 不是方向信号；数据来自 data/research_cards.js，查询/标签/过期/链接统一走
  // web/lib/research/cards.js（唯一实现，Node 单测覆盖），缺失时静默降级。
  var researchCards = (window.WB && window.WB.research) || null;
  // R20 白话层：片段与说明区字符串唯一出处 lib/research/labels.js；模块缺失时全降级。
  var researchLabels = (window.WB && window.WB.researchLabels) || null;
  var rLabTip = researchLabels && typeof researchLabels.labTip === "function"
    ? researchLabels.labTip : function () { return ""; };
  var labelsHelpHtml = researchLabels && typeof researchLabels.helpHtml === "function"
    ? researchLabels.helpHtml() : "";
  function researchMeta(){ return (window.RESEARCH_CARDS && window.RESEARCH_CARDS.meta) || {}; }
  function researchBadge(key,p){
    if(p && p.__asOf) return "";
    var r = researchCards ? researchCards.lookup(window.RESEARCH_CARDS, key) : null;
    if(!r) return "";
    var o = r.odds || {}, c = researchCards.cellOf(o.cells), label, tip;
    var meta = researchMeta();
    var asOf = meta.as_of || "—";
    var age = researchCards.ageDays(meta.as_of);
    var stale = researchCards.staleOf(meta.as_of);
    var staleTxt = stale && age !== null ? "；研究审计已 " + age + " 天未更新" : "";
    label = researchCards.badgeLabel(r);
    if(c){
      tip = "研究引擎 " + (c.h||20) + " 日赔率检验：" + label +
            (c.reason ? "（"+c.reason+"）" : "") +
            "；20 日 MDE " + (r.mde_pp==null ? "—" : moodFmt(r.mde_pp,1)+"pp") + rLabTip("mde") +
            "，尾部平衡 " + (r.balance==null ? "—" : moodFmt(r.balance,2)) + rLabTip("balance") +
            "；审计日 " + (o.as_of||asOf) + rLabTip("audit") + staleTxt;
    } else {
      tip = "研究引擎可验证性：" + label + "；n_eff " +
            (r.n_eff==null ? "—" : moodFmt(r.n_eff,1)) + rLabTip("neff") + "，20 日 MDE " +
            (r.mde_pp==null ? "—" : moodFmt(r.mde_pp,1)+"pp") + rLabTip("mde") + "，尾部平衡 " +
            (r.balance==null ? "—" : moodFmt(r.balance,2)) + rLabTip("balance") + "；审计日 " + asOf + rLabTip("audit") + staleTxt;
    }
    if(stale) label = "过期·" + label;
    var sty = "margin-left:6px;cursor:help;" + (stale
      ? "background:var(--bg-soft);color:var(--text-3);border:1px dashed var(--text-3)"
      : "background:var(--bg-soft);color:var(--text-2)");
    var span = '<span class="ptag" title="'+escAttr(tip)+'" style="'+sty+'">校验·'+esc(label)+'</span>';
    var href = researchCards.auditHref(r);
    return '<a href="'+href+'" style="text-decoration:none;cursor:pointer" title="点击到复盘研究审计">'+span+'</a>';
  }
  function researchSection(key,p){
    if(p && p.__asOf) return "";
    var r = researchCards ? researchCards.lookup(window.RESEARCH_CARDS, key) : null;
    if(!r) return "";
    var meta = researchMeta();
    var st = researchCards.statusLabel(r.status);
    var age = researchCards.ageDays(meta.as_of);
    var stale = researchCards.staleOf(meta.as_of);
    var parts = ["<b>可检验性：</b>"+st+"（尾部平衡 "+(r.balance==null?"—":moodFmt(r.balance,2))+rLabTip("balance")+
      "，n_eff "+(r.n_eff==null?"—":moodFmt(r.n_eff,1))+rLabTip("neff")+
      "，20 日 MDE "+(r.mde_pp==null?"—":moodFmt(r.mde_pp,1)+"pp")+rLabTip("mde")+"）"];
    if(stale) parts.unshift("<span class='warn'>研究审计已 " + age +
      " 天未更新（" + (meta.as_of||"—") + "），以下结论可能过期。</span>");
    var o = r.odds || {}, oc = researchCards.cellOf(o.cells);
    if(oc){
      parts.push("<b>赔率五态：</b>20 日 "+researchCards.stateLabel(oc.state, true)+
        "，effect "+(oc.effect_pp==null?"—":moodFmt(oc.effect_pp,2)+"pp")+rLabTip("edge")+
        "，q "+(oc.q==null?"—":moodFmt(oc.q,3))+rLabTip("q")+
        (oc.reason?"（"+esc(oc.reason)+"）":""));
      var c60 = o.cells && o.cells["60"];
      if(c60) parts.push("60 日 "+researchCards.stateLabel(c60.state, true)+
        "（effect "+(c60.effect_pp==null?"—":moodFmt(c60.effect_pp,2)+"pp")+"）");
    }
    var ic = r.ic || {}, ic20 = researchCards.cellOf(ic.cells);
    if(ic20) parts.push("<b>20 日 IC：</b>"+(ic20.ic==null?"—":moodFmt(ic20.ic,3))+
      "（CI "+(ic20.ci&&ic20.ci[0]!=null?moodFmt(ic20.ci[0],3)+" ~ "+moodFmt(ic20.ci[1],3):"—")+
      "，q "+(ic20.q==null?"—":moodFmt(ic20.q,3))+"，不显著）");
    var ev = r.event || {}, ec = (ev.cells || [])[0];
    if(ec) parts.push("<b>60 日事件：</b>超额 "+(ec.excess_pp==null?"—":moodFmt(ec.excess_pp,2)+"pp")+
      "，胜率 "+(ec.win_pct==null?"—":moodFmt(ec.win_pct,1)+"%")+
      "（基准 "+(ec.base_win_pct==null?"—":moodFmt(ec.base_win_pct,1)+"%")+"）"+
      "，q "+(ec.q==null?"—":moodFmt(ec.q,3))+"，不显著");
    var rr = p && p.research_role;
    if(rr && rr.note) parts.push("<b>研究注记</b>（"+esc(rr.role||"")+"·"+esc(rr.level||"")+"）："+esc(rr.note));
    var ci = researchCards ? researchCards.conditionalInfo(r) : null;
    if(ci && ci.entries && ci.entries.length){
      ci.entries.forEach(function(e){
        var bits = [];
        if(e.a2_tier) bits.push("A2 预登记 "+esc(String(e.a2_tier))+"："+esc(e.a2_cell||"")+
          "，h"+esc(String(e.a2_horizon))+"，sign "+esc(String(e.a2_sign)));
        (e.d2_cells||[]).forEach(function(c){
          // C1 参数稳健性（2026-12-12）：实测 12 个存活格里只有 1 个在
          // tail_q 网格下稳健、4 个只在 20% 这一档成立。不带这个后缀，
          // 读者会把「参数撞出来的」当规律。缺字段时（CI 无该产物）不显示。
          var rb = (c.robust===null||c.robust===undefined) ? "" :
            "；参数稳健性 "+moodFmt(c.robust,2)+
            (c.robust_verdict ? "（"+esc(c.robust_verdict)+"）" : "");
          // M2 体制分层（2026-12-12）：实测 320 格里只有 22.2% 在趋势/震荡
          // 两体制下同样成立、24 格是真反转。不带这个后缀，读者会把
          // 趋势市专属结论当成全体制可用。缺字段时不显示。
          var rg = (c.regime_category) ? "；适用体制："+esc(c.regime_category)+
            ((c.regime_diff_pp===null||c.regime_diff_pp===undefined) ? ""
              : "（两体制 edge 差 "+moodFmt(c.regime_diff_pp,1)+"pp）") : "";
          bits.push("D2 存活格 "+esc(c.state)+" h"+esc(String(c.horizon))+" edge "+
            (c.edge_pp>=0?"+":"")+moodFmt(c.edge_pp,1)+"pp（q "+moodFmt(c.q_cond,3)+"，样本内）"+rb+rg);
        });
        var d8rep = (e.d8||[]).filter(function(x){return x.sig;}).map(function(x){return x.target;});
        if(d8rep.length) bits.push("D8 可复现："+esc(d8rep.join("/"))+"（轨迹见复盘页「条件格轨迹」）");
        if(bits.length) parts.push("<b>条件格校验</b>："+bits.join("；"));
      });
      if(ci.first_evaluation) parts.push("<b>A2 首次复考</b>："+esc(ci.first_evaluation));
      // C3 概率校准（2026-12-12）：候选格概率系统性高估，告诉读者打几折。
      var cb = ci.calibration;
      if(cb && cb.overestimate_pp!=null) parts.push("<b>概率高估</b>："+
        "历史候选格预测均值 "+moodFmt(cb.mean_pred_before,3)+"，实际 "+
        moodFmt(cb.mean_actual,3)+"，系统性高估 "+moodFmt(cb.overestimate_pp,1)+
        "pp——看到高概率请按此打折（"+esc((cb.oof_note||"").slice(0,60))+"…）");
    }
    parts.push("<span class='warn'>未验证 ≠ 反向信号</span>：研究层截至 "+(meta.as_of||"—")+
      " 仍 0 verified；本条只说明这张卡的赔率读法可不可测，不构成方向建议。");
    return parts.join("；")+"。";
  }

  // 研究成效总览（2026-12-12 聚合卡）：把 0 verified、四法收敛、复考时间线集中在
  // 一张卡，省去跨页。①④ 数据驱动读 RESEARCH_CARDS meta；②③ 为研究弧稳定结论，
  // 硬编码叙述（来源：docs/RESEARCH_VALIDITY_PLAN_V1.md §6、trial_log C1/M1/M2/M3/S2
  // 条目；产物 robustness/leadlag/regime/weight_compare/portfolio_layer.json；
  // 复考 specs/directional_oos_v1.json + meta.conditional）。
  function researchSummaryHtml(){
    var meta = researchMeta(), ev = meta.evidence || {};
    var c = ev.confirmatory || {}, f = ev.family || {}, x = ev.exploratory || {};
    if(!c || !f) return "";
    var xo = x.odds || {}, xi = x.ic || {};
    var nConf = (c.odds_tested||0)+(c.ic_tested||0)+(c.event_tested||0);
    var nGated = c.odds_gated||0;
    var html = '<div class="card" data-toc="研究成效总览" data-toc-group="总览" id="toc_research" style="padding:14px 16px">';
    html += '<div style="display:flex;gap:18px;flex-wrap:wrap;align-items:baseline">';
    html += '<b>研究成效总览</b>';
    html += '<span>确认性检验 <b>'+nConf+'</b> 项（全族 '+esc(f.n_tests==null?"—":f.n_tests)+' 项）· <b>0 verified</b> · 全族 q_min <b>'+
      (f.q_min==null?"—":moodFmt(f.q_min,3))+'</b></span>';
    html += '<span>探索性扩展：赔率 '+esc(xo.n_tested==null?"—":xo.n_tested)+' 格测过（'+esc(xo.n_gated==null?"—":xo.n_gated)+
      ' 格不可测，全部 null）；IC '+esc(xi.n_tested==null?"—":xi.n_tested)+' 格测过（无 FDR 显著）</span>';
    html += '</div>';
    html += '<div style="margin-top:8px;font-size:12px;line-height:1.7">'+
      '<b>四法收敛（0 verified 的原因）</b>：C1 参数稳健——12 个存活格仅 1 个稳健；'+
      'M1 领先-滞后——L=0 同期对照显著数=0，「领先」多为同期共动；'+
      'M2 体制分层——仅 22.2% 格体制稳健；M3 合成权重——拟合权重优势大半为样本内自证；'+
      'S2 组合层——0/8 格优于最优单信号。⇒ 现有条件格是<b>体制/参数依赖的同期共动</b>，'+
      '不是可外推的规律。</div>';
    html += '<div style="margin-top:6px;font-size:12px;line-height:1.7;color:var(--text-2)">'+
      '<b>复考时间线</b>：A2 首次复考最早 <b>2028-12-31</b>（需 ≥24 个月新 OOS）；'+
      '停止规则——主/次格连续 2 个年度轨迹翻转且 n≥100 → 降级 monitoring 并登记负面台账。'+
      '（预登记 specs/directional_oos_v1，非本页自创）</div>';
    html += '<div style="margin-top:6px;color:var(--text-2);font-size:12px;line-height:1.7">'+
      '现有指标尚未通过 OOS + placebo + 控价 + 全局 FDR；'+
      (nGated?'另有 '+nGated+' 个赔率格因尾部失衡/样本不足不可测；':'')+
      '研究结论是<b>历史证据与判定</b>，不是次日方向，也不构成任何交易建议；未验证 ≠ 反向。</div>';
    html += '</div>';
    return html;
  }

  function moodRender(){
    var html = "";
    html += '<div class="replay-banner" id="replayBanner" style="display:none">'+
      '<b class="rb-title">历史回放中</b>'+
      '<span class="rb-date" id="replayBannerDate">—</span>'+
      '<span class="rb-detail">的读数与解读 · 只用当日可得数据（point-in-time）· <span id="replayBannerMode">跟随鼠标</span></span>'+
      '<button id="replayCollapse" type="button" class="rb-collapse">收起</button>'+
      '<button id="replayExit" type="button">退出回放</button></div>';
    // 历史回放入口：置于最顶部，避免被综合分详细解读挤出首屏
    html += '<div data-toc="历史回放" data-toc-group="总览" id="toc_replay" style="margin-bottom:14px">'+
      '<div class="replay-toolbar" id="replayToolbar">'+
        '<div class="rt-label"><b>历史回放</b><span class="rt-sub">重现任意历史交易日的读数与解读（只用当时可得数据）</span></div>'+
        '<button class="rt-btn" id="replayBtn" type="button">开启回放</button>'+
        '<input type="date" id="replayDate" class="replay-date" min="2003-01-01" max="'+esc(D.data_date||"")+'" value="'+esc(D.data_date||"")+'">'+
        '<span class="rt-extra">'+
          '<button class="rt-mini" id="replayPrevBtn" type="button" title="上一个交易日（键盘 ←）">‹ 上一天</button>'+
          '<button class="rt-mini" id="replayLockBtn" type="button">锁定当前日期</button>'+
          '<button class="rt-mini" id="replayNextBtn" type="button" title="下一个交易日（键盘 →）">下一天 ›</button>'+
        '</span>'+
        '<span class="rt-hint" id="replayHint">开启后，把鼠标移到任意走势图上即可重现那一天的读数与解读</span>'+
      '</div></div>';
    html += researchSummaryHtml();
    html += labelsHelpHtml;
    // Hero 综合情绪分
    var comp = D.composite || {score:50,state:"中立",history:[]};
    var cs = Number(comp.score)||50;
    var cst = comp.state || (cs<=30?"积极":(cs>=70?"谨慎":"中立"));
    html += '<div class="card" data-toc="市场综合情绪分" data-toc-group="总览" id="toc_overview"><div class="hero">';
    html += '<div class="hero-left"><div style="color:var(--text-3);font-size:13px;margin-bottom:6px">市场综合情绪分 '+U.moodRoleBadge(D.composite)+researchBadge("composite",D.composite)+'</div>';
    html += '<div class="big-num" style="color:'+stateColor(cst)+'">'+moodFmt(cs,1)+'</div>';
    html += '<span class="badge" style="background:'+stateColor(cst)+'">'+esc(cst)+'</span>';
    var compDate=(D.composite&&D.composite.date)||D.data_date||"—";
    html += '<div class="date-line">综合分截至 '+compDate+
      ((D.data_date&&compDate!==D.data_date)?' · 面板数据至 '+D.data_date:'')+'</div></div>';
    html += '<div class="hero-mid"><div style="color:var(--text-2);font-size:13px;line-height:1.8">';
    html += '综合情绪分由 8 个指标的<b>情绪分位</b>加权平均得到。分数越低代表市场情绪越悲观（往往对应底部区域），越高代表越亢奋（往往对应顶部区域）。';
    html += '</div><div class="scale"><div class="pin" style="left:calc('+cs+'% - 1.5px)"></div></div>';
    html += '<div class="scale-labels"><span>0 极度悲观/冰点</span><span>50 中立</span><span>100 极度乐观/亢奋</span></div>';
    html += '<div style="margin-top:10px;color:var(--text-2);font-size:12px;line-height:1.75;background:var(--bg-soft);border-radius:8px;padding:8px 10px;border-left:3px solid var(--cau)">'+
      '<b>尺度定位：</b>这是 <b>1–2 年</b>的位置指标（60 日 IC≈0、500 日最强），<b>不能用于周级择时</b>；'
      + '历史检验显示<b>高波动期信号更强</b>（−0.76 vs −0.46）。微观（1–5 日）与短周期已检验：无预测力。</div>';
    html += '<div id="compV2Tip" style="margin-top:8px;font-size:11.5px;color:var(--text-2)"></div>';
    html += '<div style="margin-top:14px;color:var(--text-3);font-size:11.5px">共 '+order.length+' 个指标 · '+Object.keys(panels).length+' 个有效 · <span class="how" id="howBtn"><span class="q">?</span>查看计算口径</span></div>';
    html += '</div></div>' + compDetailHtml() + '</div>';
    // 每日可信度（L3 元评分）：独立渲染器 confidence_card.js 填充此占位
    html += '<div id="confidenceRoot"></div>';

    // 时间范围切换（作用于全部分项）
    html += '<div class="card range-card"><div class="range-row"><span class="range-label">查看区间</span><div class="ranges" id="rangeBtns">';
    RANGES.forEach(function(r){ html += '<button data-range="'+r[0]+'"'+(r[0]===range?' class="active"':'')+'>'+r[1]+'</button>'; });
    html += '</div><span class="range-hint">切换区间后，曲线支持鼠标拖拽平移、滚轮缩放细节</span><button class="detail-all-btn" id="detailAllBtn" type="button">收起全部详细解读</button></div>';
    html += '<div class="range-row" style="margin-top:9px;flex-wrap:wrap"><span class="range-label">历史回放</span>'+
      '<span class="range-hint">入口在<b>页面最顶部</b>的「历史回放」工具条（也可点左侧目录「总览 → 历史回放」跳转）；开启后把鼠标移到任意走势图即可重现当日读数与解读</span></div></div>';

    // 综合情绪分走势
    var cm = comp.meta || null;
    html += '<div class="card" data-toc="综合情绪分 · 历史走势" data-toc-group="总览" id="toc_comp"><div class="sec-head"><span class="sec-title">综合情绪分 · 历史走势</span><span style="color:var(--text-3);font-size:12px">默认全历史 · 鼠标拖拽平移 · 滚轮缩放 · 双击复位</span></div><div id="compChart" class="chart"></div>';
    if(cm && cm.note){
      html += '<div class="note" style="margin-top:10px"><b>历史口径说明：</b>'+esc(cm.note)+
              (cm.history_start ? ' 本图历史起于 <b>'+esc(cm.history_start)+'</b>' : '')+
              (cm.full_start ? '，全部 '+moodFmt(cm.n_metrics,0)+' 个指标齐备自 <b>'+esc(cm.full_start)+'</b> 起（此前为少指标口径）。' : '。')+
              ' 当前值始终为全部有效指标加权，不受历史口径影响。</div>';
    }
    html += '</div>';

    // 顶底信号与转折点栏目：结论前置，紧跟总览，先给赔率再看支撑证据
    // （共振板 + 7 张明细卡，均不计入综合分）
    var T = D.turning_panel;
    var sp = D.signal_panels || {}, so = D.signal_order || Object.keys(sp);
    if(T || so.length){
      html += '<div class="sec-head sec-a" style="margin-top:22px"><span class="sec-title">顶底信号与转折点</span><span style="color:var(--text-3);font-size:12px">结论前置 · 赔率而非时点 · 全部不计入综合情绪分</span></div>';
      html += U.turningHtml(T, S.turningFresh(T, D.hs300_close));
      if(so.length){
        html += '<div class="panel-grid">';
        so.forEach(function(k){ html += extraCardHtml(k, sp[k], "顶底信号", "顶底指标", "顶底信号"); });
        html += '</div>';
      }
    }

    // 8个指标卡片
    html += '<div class="sec-head sec-b" style="margin-top:24px"><span class="sec-title">分项指标</span><span style="color:var(--text-3);font-size:12px">大图为该指标原始值走势，可拖拽/缩放</span></div>';
    html += '<div class="panel-grid">';
    order.forEach(function(k){
      var p = panels[k];
      if(!p) return;
      var flag = flags[k] || "精确";
      var flagCls = (flag==="精确") ? "exact" : "proxy";
      html += '<div class="panel" data-panel="'+esc(k)+'" data-toc="'+escAttr(p.name)+'" data-toc-group="分项指标" id="toc_'+k+'">';
      html += '<div class="panel-hd"><div><div class="panel-name">'+esc(p.name)+'</div><div class="panel-tags"><span class="ptag '+flagCls+'">'+esc(flag)+'自算</span>'+U.staleTag(p)+U.scaleBadge(k)+U.moodRoleBadge(p)+researchBadge(p.key,p)+'</div></div>';
      html += '<span class="pstate '+stateCls(p.state)+'" data-cell="state">'+esc(p.state)+'</span></div>';
      html += '<div class="panel-body">';
      if(k==="pcr" && p.variants && Object.keys(p.variants).length>1){
        html += '<div class="pcr-tabs" id="pcrVariantTabs">';
        [["all","综合"],["hs300","沪深300"],["zz1000","中证1000"]].forEach(function(v){
          if(!p.variants[v[0]]) return;
          html += '<button type="button" data-pcr="'+v[0]+'" class="'+(v[0]===pcrActive?"active":"")+'">'+v[1]+'</button>';
        });
        html += '<span style="margin-left:auto;color:var(--text-3);font-size:11px;line-height:26px">仅切换展示口径 · 不改综合分</span></div>';
      }
      html += '<div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(p.value, p.unit==="个"?0:2)+'</span><span class="u">'+esc(p.unit||"")+'</span></div>';
      html += '<div class="score-line">情绪分 <b style="color:'+stateColor(p.state)+'" data-cell="score">'+moodFmt(p.score,1)+'</b> / 100</div></div>';
      html += '<div class="panel-pcts">';
      [["近3年",p.pct_3y],["近5年",p.pct_5y],["近10年",p.pct_10y],["全历史",p.pct_all]].forEach(function(it,n){
        html += '<div class="ppct" title="'+PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
      });
      html += '</div></div>';
      html += '<div class="pchart" id="pc_'+k+'"></div>';
      if(isAllHistoryKey(k) && k!=="below_net" && k!=="holder_change"){
        html += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认显示<b>全历史</b>（'+(ALL_HISTORY_HINT[k] || "便于看完整周期")+'）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。</div>';
      }
      html += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+interpretation(k,p)+'</div>';
      // ERP 股债归因联动：低利率可能制造「便宜错觉」，直接挂在 rp 主卡上
      if(p.erp_warning){
        var wl = p.erp_warn_level==="warn";
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:'+(wl?'var(--cau)':'var(--pos)')+';margin-top:7px"><b>股债归因'+(wl?'预警':'复核')+'：</b>'+esc(p.erp_warning)+'</div>';
      }
      // 换手率：主图内叠加"上交所官方口径"虚线供对比
      if(k==="qschsl" && D.compare_panel){
        var cp=D.compare_panel;
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px"><b>口径对比与历史可比性：</b>图中<b>蓝虚线</b>为「上交所官方换手率」（2022起、全程同一口径不拼接），当前 <b>'+moodFmt(cp.value,2)+'%</b>；<b>红实线</b>为还原全市场量级的桥接口径。两者在 2024 年 9 月<b>同步跳升</b>（沪市官方 0.58%→1.55%），已核验为真实放量、非拼接错误。因此绝对换手率在不同「量能时代」间不宜直接比高低——请看<b>紫色点线「历史水位(分位)」（右轴 0–100）</b>：它是全历史 expanding 排名，尺度无关，2018 年 0.65%（水位 7）与 2026 年 1.41%（水位 72）可直接比较。鼠标悬停会出现十字线，横线即为该日历史水位。</div>';
      }
      html += detailBox(k,p,"详细解读 · "+p.name);
      html += '<div class="panel-desc"'+(k==="pcr"?' data-cell="desc"':'')+'>'+esc(p.desc||"")+'</div>';
      html += '<div class="panel-src"'+(k==="pcr"?' data-cell="source"':'')+'>数据源：'+esc(p.source||"")+'</div>';
      html += '</div>';
    });
    html += '</div>';

    // 交易拥挤度（独立情绪指标卡片，不计入综合分）
    var cd = D.crowding_panel;
    if(cd){
      html += '<div class="sec-head sec-c" style="margin-top:22px"><span class="sec-title">交易拥挤度</span><span style="color:var(--text-3);font-size:12px">市场微观结构观察 · 反向情绪指标 · 不计入综合情绪分</span></div>';
      html += '<div class="panel-grid">';
      html += '<div class="panel" data-panel="crowding" data-toc="'+escAttr(cd.name)+'" data-toc-group="交易拥挤度" id="toc_crowding">';
      html += '<div class="panel-hd"><div><div class="panel-name">'+esc(cd.name)+'</div><div class="panel-tags"><span class="ptag exact">精确自算</span><span class="ptag proxy" style="margin-left:6px">反向指标</span>'+U.moodRoleBadge(cd)+researchBadge(cd.key,cd)+'</div></div>';
      html += '<span class="pstate '+stateCls(cd.state)+'" data-cell="state">'+esc(cd.state)+'</span></div>';
      html += '<div class="panel-body"><div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(cd.value,2)+'</span><span class="u">'+esc(cd.unit||"")+'</span></div>';
      html += '<div class="score-line">情绪分 <b style="color:'+stateColor(cd.state)+'" data-cell="score">'+moodFmt(cd.score,1)+'</b> / 100（越高=越拥挤越需警惕）</div></div>';
      html += '<div class="panel-pcts">';
      [["近3年",cd.pct_3y],["近5年",cd.pct_5y],["近10年",cd.pct_10y],["全历史",cd.pct_all]].forEach(function(it,n){
        html += '<div class="ppct" title="'+PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
      });
      html += '</div></div>';
      html += '<div class="pchart" id="pc_crowding" style="height:340px"></div>';
      html += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+interpretation("crowding",cd)+'</div>';
      // 辅助指标摘要
      if(cd.auxiliary && cd.auxiliary.length){
        var ax = cd.auxiliary[cd.auxiliary.length-1];
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px"><b>辅助指标：</b>图中<b>虚线</b>为 Top10% 个股成交额占比（当前 '+moodFmt(ax.top10,1)+'%）；当日 HHI 有效交易个股数约 <b>'+moodFmt(ax.eff_n,0)+'</b> 只（越少=成交越集中于少数个股）。HHI 与 Top10% 是全分布集中度视角，比单一 5% 切点更稳健。</div>';
      }
      html += detailBox("crowding",cd,"详细解读 · "+cd.name);
      html += '<div class="panel-desc">'+esc(cd.desc||"")+'</div>';
      html += '<div class="panel-src">数据源：'+esc(cd.source||"")+'</div>';
      html += '</div>';
      html += '</div>';
    }

    // 估值与宏观比较栏目（公开数据自算，非情绪指标，不进综合分）
    var mp = D.macro_panels || {};
    var mo = D.macro_order || Object.keys(mp);
    if(mo.length){
      html += '<div class="sec-head sec-d" style="margin-top:22px"><span class="sec-title">估值 · 杠杆 · 市场结构</span><span style="color:var(--text-3);font-size:12px">结构观察指标 · 含月频/周频源 · 均不计入综合情绪分</span></div>';
      html += '<div class="panel-grid">';
      mo.forEach(function(k){ html += extraCardHtml(k, mp[k], "结构观察", "结构指标", "市场结构"); });
      html += '</div>';
      // 大小盘 RSI 分化（L4 观察层，归入本段）
      html += '<div id="rsiRoot"></div>';
    }

    html += U.backtestHtml(BT_CTX);
    html += '<div class="note" style="margin-top:12px" data-toc="研究结论与边界" data-toc-group="说明" id="toc_research"><b>研究结论与边界（2026-11-29）：</b>① <b>位置≠时点</b>：底部共振/破净率回答赔率，不回答时点；18 个日频因子没有一个能过 FDR 地预测「未来 60 日不破位且上涨」。② <b>趋势确认≠底部确认</b>：旧 confirm 在精确底的平均值 0.24、精确顶 2.44，已改称趋势确认；底部确认看「回撤≥8% + 昨日 20 日新低今收涨 + 缩量」。③ <b>顶部已饱和</b>：价格位置基准 topC AUC 0.73，RSI/宽度类接近上限，不再加同源顶部指标。④ <b>数据时效是第一阶风险</b>：5 日滞后使 D AUC 降 0.05~0.14，20 日滞后基本失效（0.45~0.48）；请以卡片「数据至」为准。详见 <a href="../reports/顶底状态标签审计-20261129.md" target="_blank" rel="noopener">顶底状态标签审计（Markdown，浏览器打开为纯文本）</a>。卡片徽章：绿=较稳锚，黄=候选/位置，灰=状态依赖/机械，浅灰=观察项/未入审计；<b>鼠标悬停看依据</b>。</div>';
    html += '<div class="note" style="margin-top:18px" data-toc="指标口径说明" data-toc-group="说明" id="toc_note1"><b>说明：</b>「精确自算」= 用公开数据按原站口径直接计算；「代理自算」= 原站依赖不可公开获取的主动基金全样本/全收益指数，此处用可公开获取的同类指数合理替代；「近似自算」= 口径接近但有简化（如以价格分位近似估值分位）。分位为全历史 expanding 口径，会随数据更新略有变化。本页面为透明复刻，非官方数值，仅供研究参考，不构成投资建议。</div>';
    html += '<div class="note" style="margin-top:12px" data-toc="注意事项" data-toc-group="说明" id="toc_note2"><b>注意事项：</b>① 各指标历史起点不同（新基金发行数据源仅回溯至 <b>2023-01</b>、PCR 2021 起、风险溢价 2010 起、换手率 2015 起、部分代理指标可回溯至 2000 年前），选择更长区间时起点晚的指标仅显示其已有数据；② 4 个代理/近似指标与原站口径存在差异，解读仅作方向参考，不宜当作精确择时信号；③ 情绪分越低代表越悲观（常对应底部区域）、越高代表越亢奋（常对应顶部区域），但极值可长期钝化，不等于立刻反转；④ 综合情绪分为 8 项加权平均，未做相关性去重，可能削弱单一极端指标的指示意义；⑤ 交易拥挤度、头部300ETF占比、两融增速、市场宽度、全A PB、破净率、新高新低差、上涨家数占比、RSI14、ERP股债归因、基金股票仓位、M1-M2剪刀差、回购规模、重要股东增减持、阿姆氏指标、宽度综合分、麦克莱伦摆动与共振信号板均为独立观察卡片，不计入综合分；市场宽度与拥挤度的股票池为当前在市A股、存在轻微幸存者偏差，收盘价为未复权口径，除权跳空对横截面统计影响有限；全A PB 为月频（约263个月点），与日频指标不同频，区间切换按数据点计；这些结构指标可作为风险参考但非择时信号；⑥ 顶底信号板的共振度是「多维度同时处于历史极值」的占比，只回答赔率不回答时点：极值可长期钝化，确认条件滞后、回测样本重叠且未计交易成本，阈值未经样本外检验；低利率环境下 ERP 抬升可能来自债券收益率下行而非股票便宜。所有信号仅供研究参考，不构成投资建议。⑦ ERP 股债归因把 rp 变动拆成股票端(1/PE)与债券端(国债收益率)：只有前者上行才代表股票真的变便宜，后者下行只是无风险利率更低；PE 为月频 ffill，股票端贡献呈阶梯状属正常。共振信号板 2026-11-20 由 11 维扩到 13 维（新增 TRIN10 与麦克莱伦摆动值），历史共振度与回测已同步重算，请勿与此前数值直接比较。⑧ 阿姆氏指标 TRIN 主口径为「近似成交量」：用成交额÷收盘价反推股数（实测误差 &lt;0.5%），另附成交额口径(Dollar TRIN)对照。TRIN=(涨家数/跌家数)÷(涨股总量/跌股总量)，代数上等价于「平均每只下跌股量 ÷ 平均每只上涨股量」，衡量的是量在涨跌两组间的分配、不是全市场抛压总量；家数比在极端单边日失去上界会造成两种镜像失真：普跌日（上涨家数占比低于 20%）TRIN 机械偏低，不等于买盘强劲；普涨日（高于 80%）TRIN 机械偏高，不等于恐慌抛售或「超卖底部」。{@arms_sentence}，务必结合上涨家数占比与指数位置一起读。⑨ 基金股票仓位是第三方净值回归的测算值（非季报披露真实持仓，起点 2017-12、周频）；M1-M2 为月频且央行 2024 年调整过 M1 统计范围，前后绝对值不可比；回购规模按方案起始月归档、计划金额未必全部实施且未经市值归一化，长期有规模膨胀趋势；重要股东增减持按<b>公告日</b>归档、金额为「变动股数 × 收盘价」估算且含协议划转与内部转让（会虚增增减持总额），当月为未完结月。这四项请以历史分位与方向为主，勿跨时代比绝对值。⑩ 综合情绪分历史按「当日已有数据的指标加权」还原到 2000 年代，早期参与指标少于 8 个（新基金发行 2023-01 才有数据），与当前 8 指标加权口径不完全可比，当前值不受影响；⑪ 共振信号板的 13 个维度统一对齐到 2015 年起交易日历、分位用 expanding(min_periods=250)，而各单卡用自身全历史、min_periods=20，因此<b>同一指标在两处分位略有差异属口径不同、并非计算错误</b>；⑫ 极端单边日（上涨家数占比低于 20% 或高于 80%）TRIN 会机械失真，该情形下 TRIN 维度已从共振板极值判定中剔除（维度明细标注具体原因），避免与阿姆氏卡片的警示自相矛盾。⑬ 每张卡片的「详细解读」中，<b>同类位置的历史表现</b>由 build_mood.py 注入的沪深300收盘价序列（2002 起交易日）计算：取原始值历史分位落在当前 ±7.5 区间内的历史观测日，按至少间隔 20 个交易日去重，要求有效样本 ≥8 个且具备完整 60 个交易日前瞻数据，再统计其后 20 / 60 交易日收益的均值、中位与上涨概率，并与「每 20 交易日取一个样本」的全历史基准对照；样本不足时本页直接不出统计量。这是<b>描述性统计而非预测</b>：样本区间重叠、未计交易成本与分红、宏观环境不同，分组依据为原始值分位（不区分指标方向），请勿把「同区间均值高于基准」直接读成看涨信号。另注意三套数字不可混用：<b>当前情绪分</b>是绝对水平（0=极悲观、100=极乐观），<b>近3/5/10年分位</b>是情绪分在各自窗口内的相对排名，<b>全历史分位</b>是原始值的 expanding 分位（反向指标方向与窗口分位相反），三者既不能直接相减，也不能横向比较；历史不足 10 年的指标，其 5/10 年窗口覆盖同一段样本，不构成时代对照。详细解读默认全部展开，可用顶部按钮一键收起。⑭ 新增<b>历史回放</b>：开启后把鼠标移到任意走势图（或用日期框）即可重现该日的读数与解读，全部按 point-in-time 重算——原始值分位、近 3/5/10 年窗口分位、近期变化、历史区间与前瞻统计只用该日及之前的数据，前瞻样本还要求「样本日+60 交易日 ≤ 回放日」，无未来函数；数据源起点晚于回放日的卡片明确标注「当日无数据」，不会静默显示当前值。注意判读逻辑/联动/使用边界是<b>现行规则</b>，重现的是「用今天的规则套当日数据」，而非「当天页面真实写过什么」，这样后视验证才不会用到事后修订过的规则。回放默认跟随鼠标，<b>单击走势图任意位置即可锁定该日</b>（锁定后移动鼠标不会再切换日期，点别处可换日），也可用工具条的「上一天 / 下一天」或键盘 ← → 按交易日逐日切换、用日期框跳转（选完自动锁定）；顶部状态条为<b>不透明浮层</b>，点「收起」可缩成右上小角标以免遮挡内容，Esc 退出回放。⑮ 新增<b>解读有效性后视回测</b>：按每个历史日的 PIT 情绪分分「悲观&lt;35 / 亢奋&gt;65」两组，统计其后 20/60 交易日沪深300收益，用「悲观组−亢奋组」60 日均<b>价差</b>判定方向（&gt;1pp 符合预期、&lt;−1pp 方向相反、任一组样本 &lt;8 记样本不足）。这是方向一致性检验而非策略回测：样本重叠、阈值为设定值、未做样本外检验、未计成本，且 A 股中短期动量可能使不少指标呈「方向相反」——那是解读的适用边界，不是计算错误。</div>';

    // 拐点确认层：独立渲染器 confirm_cards.js 在本脚本执行完后填充此占位，
    // 不复用本页 moodRender()/renderOneChart()，不改变任何现有卡片与综合分口径。
    html += '<div id="confirmRoot"></div>';
    // 因子研究层（L0 变换矩阵 + L1 常驻审计）：独立渲染器 factor_audit_cards.js，
    // 在本脚本与 confirm_cards.js 之后执行，最后再重扫一次目录。
    html += '<div id="factorAuditRoot"></div>';
    // L2 周期画像 / L3 每日可信度：独立渲染器 horizon_cards.js
    html += '<div id="horizonRoot"></div>';

    app.className = "";   // 移除初始 loading 态（padding/text-align 会压缩卡片）
    app.innerHTML = expandFacts(html);
    if(window.mountToc) mountToc({app:"#app", bar:"#tocBar", side:"#tocSide", prefix:"mood"});
    if(!document.getElementById("xlinks")){
      app.insertAdjacentHTML("beforeend", '<div class="note" id="xlinks"><b>页间互链：</b>' +
        '<a href="daily.html">每日报告</a> · <a href="indicators.html">恐贪指数</a> · ' +
        '<a href="option.html">波动率曲面</a> · <a href="../reports/顶底状态标签审计-20261129.md">顶底标签审计</a></div>');
    }

    var how = document.getElementById("howBtn");
    if(how) how.addEventListener("click", function(){ document.getElementById("mask").classList.add("show"); });
    var rb = document.getElementById("rangeBtns");
    if(rb) rb.addEventListener("click", function(e){
      var b = e.target.closest ? e.target.closest("button[data-range]") : null;
      if(!b) return;
      range = b.getAttribute("data-range");
      rb.querySelectorAll("button").forEach(function(x){ x.classList.toggle("active", x===b); });
      redrawCharts();
    });
    var ptabs = document.getElementById("pcrVariantTabs");
    if(ptabs) ptabs.addEventListener("click", function(e){
      var b = e.target.closest ? e.target.closest("button[data-pcr]") : null;
      if(b) applyPcrVariant(b.getAttribute("data-pcr"));
    });
    // 详细解读：默认全部展开（与目录一致），可单卡折叠或一键收起
    function syncDetailBtn(){
      var btn=document.getElementById("detailAllBtn"); if(!btn) return;
      var boxes=app.querySelectorAll(".detail-box"), open=0;
      for(var i=0;i<boxes.length;i++) if(!boxes[i].classList.contains("collapsed")) open++;
      btn.textContent = open ? ("收起全部详细解读（"+open+"/"+boxes.length+" 展开）") : "展开全部详细解读";
    }
    var dab=document.getElementById("detailAllBtn");
    if(dab) dab.addEventListener("click", function(){
      var boxes=app.querySelectorAll(".detail-box"), anyOpen=false;
      for(var j=0;j<boxes.length;j++) if(!boxes[j].classList.contains("collapsed")) anyOpen=true;
      for(var m=0;m<boxes.length;m++) boxes[m].classList.toggle("collapsed", anyOpen);
      syncDetailBtn();
    });
    app.onclick=function(e){
      var t=e.target;
      var hd=t&&t.closest?t.closest(".detail-hd[data-detail-toggle]"):null;
      if(!hd || !hd.parentNode) return;
      hd.parentNode.classList.toggle("collapsed");
      syncDetailBtn();
    };
    // 历史回放：开关 / 日期框 / 退出；图表悬停事件在 bindReplayEvents() 里统一挂
    function stopReplay(){ replay.on=false; replay.date=null; replay.lock=false; replay.collapsed=false; replay.hoverDate=null; refreshReplay(); }
    var rbtn=document.getElementById("replayBtn");
    if(rbtn) rbtn.addEventListener("click",function(){
      replay.on=!replay.on;
      if(!replay.on) stopReplay();
      else{
        replay.lock=false;   // 刚开启时默认跟随鼠标
        if(!replay.date){ var ri=document.getElementById("replayDate"); replay.date=(ri&&ri.value)||D.data_date||""; }
        refreshReplay();
      }
    });
    var rdate=document.getElementById("replayDate");
    if(rdate) rdate.addEventListener("change",function(){
      replay.on=true;
      replay.lock=true;     // 手动选日期后不再被鼠标覆盖
      setReplayDate(rdate.value||D.data_date||"");
    });
    var rexit=document.getElementById("replayExit");
    if(rexit) rexit.addEventListener("click",stopReplay);
    var rlock=document.getElementById("replayLockBtn");
    if(rlock) rlock.addEventListener("click",function(){ replay.lock=!replay.lock; refreshReplay(); });
    var rprev=document.getElementById("replayPrevBtn");
    if(rprev) rprev.addEventListener("click",function(){ stepReplay(-1); });
    var rnext=document.getElementById("replayNextBtn");
    if(rnext) rnext.addEventListener("click",function(){ stepReplay(1); });
    var rcol=document.getElementById("replayCollapse");
    if(rcol) rcol.addEventListener("click",function(){ replay.collapsed=!replay.collapsed; refreshReplay(); });
    document.addEventListener("keydown",function(ev){
      if(!replay.on) return;
      var tag=ev.target&&ev.target.tagName;
      if(tag==="INPUT"||tag==="TEXTAREA"||tag==="SELECT") return;
      if(ev.key==="ArrowLeft"){ ev.preventDefault(); stepReplay(-1); }
      else if(ev.key==="ArrowRight"){ ev.preventDefault(); stepReplay(1); }
      else if(ev.key==="Escape"){ stopReplay(); }
    });
    syncDetailBtn();
  }

  function moodRenderCharts(){
    var axisLine = cssVar("--chart-axis-line")||"#e8e8e8";
    var axisLabel = cssVar("--chart-axis-label")||"#8c8c8c";
    var splitLine = cssVar("--chart-split")||"#f3f3f3";
    var tipBg = cssVar("--chart-tip-bg")||"#fff";
    var tipBd = cssVar("--chart-tip-bd")||"#e8e8e8";
    var tipFg = cssVar("--chart-tip-fg")||"#111";
    // 顶底共振度走势（双序列 + 触发线）
    var tEl = document.getElementById("turningChart");
    if(tEl && D.turning_panel && D.turning_panel.history){
      var th = rangeData(D.turning_panel.history);
      var td = th.map(function(x){return x.date;});
      var tb = th.map(function(x){return x.bottom;});
      var tt = th.map(function(x){return x.top;});
      var tc = echarts.init(tEl);
      var bCol = cssVar("--brand")||"#ff4713";
      tc.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11}},
        legend:{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}},
        grid:{left:42,right:18,top:26,bottom:52},
        xAxis:{type:"category",data:td,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:{type:"value",min:0,max:100,interval:25,axisLabel:{color:axisLabel,fontSize:10},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:8,filterMode:"none",start:0}),
        series:[
          {name:"底部共振度",type:"line",data:tb,showSymbol:false,smooth:false,
           lineStyle:{width:2,color:bCol},itemStyle:{color:bCol},areaStyle:{color:bCol+"1c"},
           markLine:{silent:true,symbol:"none",label:{show:true,formatter:"60 触发线",color:axisLabel,fontSize:10,position:"insideEndTop"},
             lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1},data:[{yAxis:60}]}},
          {name:"顶部共振度",type:"line",data:tt,showSymbol:false,smooth:false,
           lineStyle:{width:1.8,color:"#5b8ff9",type:"dashed"},itemStyle:{color:"#5b8ff9"}}
        ]
      });
      charts.push(tc);
    }
    // 综合情绪分走势
    var cc = document.getElementById("compChart");
    if(cc){
      var ch = rangeData((D.composite && D.composite.history) ? D.composite.history : []);
      var dates = ch.map(function(x){return x.date;});
      var vals = ch.map(function(x){return x.score;});
      var chart = echarts.init(cc);
      chart.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:12}},
        grid:{left:42,right:18,top:18,bottom:56},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:11}},
        yAxis:{type:"value",min:0,max:100,interval:25,axisLabel:{color:axisLabel,fontSize:11},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:10,filterMode:"none",start:0}),
        series:[{
          type:"line",data:vals,showSymbol:false,smooth:false,
          lineStyle:{width:2,color:cssVar("--brand")||"#ff4713"},
          itemStyle:{color:cssVar("--brand")||"#ff4713"},
          areaStyle:{color:(cssVar("--brand")||"#ff4713")+"22"},
          markLine:{silent:true,symbol:"none",label:{show:false},lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1},data:[{yAxis:50}]}
        }]
      });
      charts.push(chart);
    }
  // 两融担保比例·安全垫缺口：主图双轴叠加(担保比例/上证综指)+副图水平缺口。
  // 两图共用同一 xAxis 日期序列并通过 echarts.connect 联动缩放/准星，
  // 副图才不会失去时间参照系；主图 xAxis[0] 同时供回放按日期定位。
  function renderMarginIndexChart(p, el){
    var aux = rangeData(p.auxiliary||[]);
    var sub = document.getElementById("pc_margin_index_sub");
    if(!aux.length) return;
    var axisLabel = cssVar("--chart-axis-label")||"#8c8c8c";
    var axisLine = cssVar("--chart-axis-line")||"#e8e8e8";
    var splitLine = cssVar("--chart-split")||"#f3f3f3";
    var tipBg = cssVar("--chart-tip-bg")||"#fff";
    var tipBd = cssVar("--chart-tip-bd")||"#e8e8e8";
    var tipFg = cssVar("--chart-tip-fg")||"#111";
    var dates = aux.map(function(x){return x.date;});
    var mnt = aux.map(function(x){return x.mnt;});
    var sh  = aux.map(function(x){return x.sh;});
    var startPct = 0;
    // 副图必须用 auxiliary 的完整 gap 序列：summary 的 history 会降采样，
    // 若再按日期映射到 history，少量孤立点会被 connectNulls:false 吞掉（只剩最近逐日段）。
    // auxiliary 自带逐日 gap，与主图 dates 完全同源，缩放/准星天然对齐。
    var subVals = aux.map(function(x){ return x.gap==null ? null : Number(x.gap); });
    var mntC="#d98a2b", shC="#4a90d9", warnC="#d94a3d", WARN=240;
    // 维保比例低于 240% 的时段，把上证综指线段单独拆成红色序列。
    // 临界点前一个点同时保留在两条序列里，换色处才不会断线。
    var isWarn = mnt.map(function(v){return v!=null && v<WARN;});
    var shNorm = sh.map(function(v,i){
      return (!isWarn[i] || (i>0&&!isWarn[i-1]) || (i<isWarn.length-1&&!isWarn[i+1])) ? v : null;
    });
    var shRisk = sh.map(function(v,i){
      return (isWarn[i] || (i>0&&isWarn[i-1]) || (i<isWarn.length-1&&isWarn[i+1])) ? v : null;
    });
    var main = echarts.init(el);
    main.setOption({
      tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
        formatter:function(ps){ var s=ps[0]?ps[0].axisValue:""; ps.forEach(function(q){ if(q.value==null)return; s+="<br/>"+q.marker+q.seriesName+"：<b>"+Number(q.value).toFixed(2)+"</b>"; }); return s; }},
      legend:{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}},
      grid:{left:48,right:52,top:30,bottom:52},
      xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
      yAxis:[
        {type:"value",scale:true,name:"担保比例 %",nameTextStyle:{color:mntC,fontSize:10},axisLabel:{color:mntC,fontSize:10},splitLine:{lineStyle:{color:splitLine}}},
        {type:"value",scale:true,position:"right",name:"上证综指",nameTextStyle:{color:shC,fontSize:10},axisLabel:{color:shC,fontSize:10},splitLine:{show:false}}
      ],
      dataZoom:dataZoomOpt({bottom:8,start:startPct}),
      series:[
        {name:"平均维持担保比例",type:"line",yAxisIndex:0,data:mnt,showSymbol:false,smooth:false,lineStyle:{width:2,color:mntC},itemStyle:{color:mntC},
          markLine:{silent:true,symbol:"none",label:{show:true,formatter:"维保 240% 警戒线",color:warnC,fontSize:10,position:"insideEndTop"},
            lineStyle:{color:warnC,type:"dashed",width:1.2,opacity:0.85},data:[{yAxis:WARN}]}},
        {name:"上证综指",type:"line",yAxisIndex:1,data:shNorm,showSymbol:false,smooth:false,lineStyle:{width:1.8,color:shC},itemStyle:{color:shC}},
        {name:"上证综指·维保<240%",type:"line",yAxisIndex:1,data:shRisk,showSymbol:false,smooth:false,lineStyle:{width:2.4,color:warnC},itemStyle:{color:warnC}}
      ]
    });
    charts.push(main);
    if(sub && dates.length){
      var subChart = echarts.init(sub);
      var zColor = cssVar("--chart-mark")||"#d4d4d4";
      subChart.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
          formatter:function(ps){ var s=ps[0]?ps[0].axisValue:""; ps.forEach(function(q){ if(q.value==null)return; s+="<br/>"+q.marker+"安全垫缺口：<b>"+Number(q.value).toFixed(2)+"</b> pp"; }); return s; }},
        grid:{left:48,right:52,top:12,bottom:30},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:{type:"value",scale:true,axisLabel:{color:axisLabel,fontSize:10,formatter:"{value}pp"},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:4,start:startPct}),
        series:[{name:"安全垫缺口",type:"line",data:subVals,connectNulls:false,showSymbol:false,smooth:false,
          lineStyle:{width:1.8,color:stateColor(p.state)},itemStyle:{color:stateColor(p.state)},
          areaStyle:{color:(stateColor(p.state))+"18"},
          markLine:{silent:true,symbol:"none",label:{show:true,formatter:"0 = 近3年中枢",color:axisLabel,fontSize:10,position:"insideEndTop"},
            lineStyle:{color:zColor,type:"dashed",width:1},data:[{yAxis:0}]}}]
      });
      // 主副图联动：任一图滚轮缩放/拖拽滑块，另一图同步窗口；tooltip 与竖向准星同步。
      // 前提是两图 xAxis 类目序列完全一致（见上 valByDate 映射）。
      var linkGroup = "margin_index_link";
      main.group = linkGroup;
      subChart.group = linkGroup;
      echarts.connect(linkGroup);
      charts.push(subChart);
    }
  }

  // 各指标大图（原始值走势，可拖拽/缩放）；key 决定是否在图内叠加对比线
  // 口径：折线一律直连（smooth:false）。这些是日频/周频的离散观测，
  // 平滑插值会在两个观测点之间伪造并不存在的中间值，也会抹掉台阶与尖峰；
  // 需要“更平滑的观感”时，应另加一条真实计算出的均线，而不是改渲染。
  renderOneChart = function(key, id, p){
      var el = document.getElementById(id);
      if(!p || !el || !p.history) return;
      if(key==="margin_index"){ renderMarginIndexChart(p, el); return; }
      var h = rangeData(p.history);
      // 保留足够多点以支持滚轮缩放看细节（上限 3000，避免极端长历史拖慢渲染）
      var step = Math.max(1, Math.ceil(h.length/3000));
      var dates=[], vals=[], pcts=[];
      for(var i=0;i<h.length;i+=step){ dates.push(h[i].date); vals.push(h[i].value); pcts.push(h[i].pct); }
      if(!dates.length) return;
      var hadChart = !!echarts.getInstanceByDom(el);
      var ch2 = hadChart ? echarts.getInstanceByDom(el) : echarts.init(el);
      var col = (key==="breadth_ma200") ? "#4a90d9" : stateColor(p.state);
      var unit = p.unit || "";
      var mainName = (key==="breadth_ma200") ? "站上200日均线占比（主）" : (key==="mcclellan" ? "摆动值（左轴）" : "全市场口径");
      var series = [{name:mainName,type:"line",data:vals,showSymbol:false,smooth:false,lineStyle:{width:2,color:col},itemStyle:{color:col},areaStyle:{color:col+"20"}}];
      var hasLegend=false;
      // 麦克莱伦卡：主系列是摆动值（动能，pp），辅助线是当日净广度（宽度水平，pp）。
      // 两者量级差约 10 倍，同轴会把摆动值压成一条近似平线；辅助线改用右轴，
      // 两条曲线各自可读（左右轴刻度不同，跨轴交点没有含义，图下注释已写明）。
      var auxAxis = (key==="mcclellan");
      // 换手率：叠加"上交所官方口径"虚线（同一坐标系对比）
      if(key==="qschsl" && D.compare_panel && D.compare_panel.history){
        var cmpMap={}; D.compare_panel.history.forEach(function(x){cmpMap[x.date]=x.value;});
        var cmpVals=dates.map(function(d){return cmpMap[d]!=null?cmpMap[d]:null;});
        var cmpColor="#5b8ff9";
        series.push({name:"上交所官方口径",type:"line",data:cmpVals,showSymbol:false,smooth:false,
                     lineStyle:{width:1.8,color:cmpColor,type:"dashed"},itemStyle:{color:cmpColor},connectNulls:true});
        hasLegend=true;
      }
      // 换手率：叠加"历史水位(分位)"——全历史 expanding 分位，尺度无关，可跨越24/9放量台阶直接对比历史
      if(key==="qschsl"){
        series.push({name:"历史水位(分位)",type:"line",yAxisIndex:1,data:pcts,showSymbol:false,smooth:false,
                     lineStyle:{width:1.6,color:"#8b5cf6",type:"dotted"},itemStyle:{color:"#8b5cf6"},connectNulls:true});
        hasLegend=true;
      }
      // 交易拥挤度：叠加 Top10% 辅助线 + 40/50% 阈值参考线
      if(key==="crowding" && p.auxiliary && p.auxiliary.length){
        var auxMap={}; p.auxiliary.forEach(function(x){auxMap[x.date]=x.top10;});
        var auxVals=dates.map(function(d){return auxMap[d]!=null?auxMap[d]:null;});
        var auxColor="#5b8ff9";
        series.push({name:"Top10%占比",type:"line",data:auxVals,showSymbol:false,smooth:false,
                     lineStyle:{width:1.6,color:auxColor,type:"dashed"},itemStyle:{color:auxColor},connectNulls:true});
        // 50% 结构风险阈值线画在主系列上
        series[0].markLine={silent:true,symbol:"none",label:{show:true,formatter:"50% 风险线",color:axisLabel,fontSize:10,position:"insideEndTop"},
          lineStyle:{color:"#e8633a",type:"dashed",width:1,opacity:.7},data:[{yAxis:50}]};
        hasLegend=true;
      }
      // 顶底信号卡：通用辅助线（默认同轴；麦克莱伦的净广度走右轴）
      if(p.aux_lines && p.aux_lines.length && p.auxiliary && p.auxiliary.length){
        var am={}; p.auxiliary.forEach(function(x){ am[x.date]=x; });
        p.aux_lines.forEach(function(al){
          var av=dates.map(function(d){ return (am[d] && am[d][al.field]!=null)?am[d][al.field]:null; });
          var ac=auxAxis?"#d98a2b":(al.color||"#5b8ff9");
          series.push({name:auxAxis?(al.name+"（右轴）"):al.name,type:"line",data:av,showSymbol:false,smooth:false,
                       yAxisIndex:auxAxis?1:0,
                       lineStyle:{width:1.5,color:ac,type:"dashed"},itemStyle:{color:ac},connectNulls:true});
        });
        hasLegend=true;
      }
      // 顶底信号卡：阈值参考线（如 RSI 30/70）
      if(p.mark_lines && p.mark_lines.length){
        series[0].markLine={silent:true,symbol:"none",
          label:{show:true,color:axisLabel,fontSize:10,position:"insideEndTop",
                 formatter:function(x){ return (x.data&&x.data.name)||x.name||""; }},
          lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1,opacity:.8},
          data:p.mark_lines.map(function(m){ return {yAxis:m.y,name:m.label,lineStyle:m.color?{color:m.color}:undefined}; })};
      }
      // 所有卡片默认聚焦最近两年，避免远古极值把当前曲线压平；
      // 用户可拖动滑块/滚轮查看更早数据，纵轴会随窗口自适应。
      // 例外：重要股东增减持是月频（2015-12 起仅百余点），全量展示不会被远古极值压平，
      // 且产业资本行为需要跨周期对照，故从 0% 起点显示全部已有历史；
      // 顶部「查看区间」仍通过 rangeData 生效（用户主动选择时才收窄）。
      // 默认只显示最近两年（adv_ratio / mcclellan / arms）；用户主动点了「查看区间」时
      // rangeData 已把数据裁到该窗口，起点回到 0，避免 3/5/10 年按钮对这两张卡失效。
      var startPct = isAllHistoryKey(key) ? 0 : (range==="all" ? recentYearsStart(dates, 2) : 0);
      var isQschsl = (key==="qschsl");
      // 换手率用双纵轴：左轴换手率%，右轴历史水位分位0-100
      var yAxisCfg = {type:"value",scale:true,axisLabel:{color:axisLabel,fontSize:10,formatter:function(v){return v+" "+esc(unit);}},splitLine:{lineStyle:{color:splitLine}}};
      if(isQschsl){
        yAxisCfg = [
          Object.assign({},yAxisCfg,{name:"换手率",nameTextStyle:{color:axisLabel,fontSize:10}}),
          {type:"value",min:0,max:100,interval:25,position:"right",axisLabel:{color:"#8b5cf6",fontSize:10,formatter:"{value}"},
           name:"水位",nameTextStyle:{color:"#8b5cf6",fontSize:10},splitLine:{show:false}}
        ];
      } else if(auxAxis){
        yAxisCfg = [
          yAxisCfg,
          {type:"value",scale:true,position:"right",
           axisLabel:{color:"#d98a2b",fontSize:10,formatter:function(v){return v+" "+esc(unit);}},
           splitLine:{show:false}}
        ];
      }
      ch2.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
                 formatter:function(ps){
                   var s=ps[0].axisValue;
                   ps.forEach(function(q){
                     if(q.value==null) return;
                     if(q.seriesName==="历史水位(分位)"){ s+="<br/>"+q.marker+q.seriesName+"：<b>"+Number(q.value).toFixed(1)+"</b> / 100"; }
                     else { s+="<br/>"+q.marker+q.seriesName+"：<b>"+q.value+"</b> "+esc(unit); }
                   });
                   return s;
                 }},
        legend: hasLegend?{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}}:undefined,
        grid:{left:48,right:(isQschsl||auxAxis)?44:18,top:hasLegend?26:14,bottom:52},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:yAxisCfg,
        dataZoom:dataZoomOpt({bottom:8,start:startPct}),
        series:series
      }, true);
      if(!hadChart) charts.push(ch2);
    };
    order.forEach(function(k){
      try { renderOneChart(k, "pc_"+k, panelByKey(k)); }
      catch(e){ if(window.console) console.warn("mood chart failed:", k, e); }
    });
    // 交易拥挤度（独立卡片）
    if(D.crowding_panel) try { renderOneChart("crowding", "pc_crowding", D.crowding_panel); }
      catch(e){ if(window.console) console.warn("mood chart failed: crowding", e); }
    // 估值与宏观比较栏目
    var mp=D.macro_panels||{}, mo=D.macro_order||Object.keys(mp);
    mo.forEach(function(k){ renderOneChart(k, "pc_"+k, mp[k]); });
    // 顶底信号明细卡
    var sp=D.signal_panels||{}, so=D.signal_order||Object.keys(sp);
    so.forEach(function(k){ renderOneChart(k, "pc_"+k, sp[k]); });
    bindReplayEvents();
  }

  // PCR 卡片内标签切换：读数/分位/状态/图/详细解读同步切换，综合分与其他卡片不动。
  function applyPcrVariant(key){
    var p = panels.pcr;
    if(!p || !p.variants || !p.variants[key]) return;
    pcrActive = key;
    var v = p.variants[key];
    var tabs = document.getElementById("pcrVariantTabs");
    if(tabs) tabs.querySelectorAll("button[data-pcr]").forEach(function(b){
      b.classList.toggle("active", b.getAttribute("data-pcr")===key);
    });
    var card = document.getElementById("toc_pcr");
    if(!card) return;
    function cell(name){ return card.querySelector('[data-cell="'+name+'"]'); }
    var el;
    if((el=cell("value"))) el.textContent = moodFmt(v.value,2);
    if((el=cell("score"))) el.textContent = moodFmt(v.score,1);
    if((el=cell("state"))){ el.textContent = v.state; el.className = "pstate "+stateCls(v.state); }
    [["p0",v.pct_3y],["p1",v.pct_5y],["p2",v.pct_10y],["p3",v.pct_all]].forEach(function(it){
      var c=cell(it[0]); if(c) c.textContent = moodFmt(it[1],0);
    });
    if((el=cell("interp"))) el.innerHTML = "<b>数据解读：</b>"+interpretation("pcr",v);
    if((el=cell("desc"))) el.textContent = v.desc||"";
    if((el=cell("source"))) el.textContent = "数据源："+(v.source||"");
    var oldBox = card.querySelector(".detail-box");
    if(oldBox) oldBox.outerHTML = detailBox("pcr",v,"详细解读 · PCR · "+v.name);
    if(typeof renderOneChart === "function"){
      try { renderOneChart("pcr","pc_pcr",v); }
      catch(e){ if(window.console) console.warn("pcr variant chart failed:",key,e); }
    }
  }

  function redrawCharts(){
    charts.forEach(function(c){ try{ c.dispose(); }catch(e){} });
    charts.clear();
    renderChartsWithECharts();
  }

  var tb = document.getElementById("themeToggle");
  if(tb) tb.addEventListener("click", function(){ moodApplyTheme(theme==="dark"?"light":"dark"); });
  var cm = document.getElementById("closeModal");
  if(cm) cm.addEventListener("click", function(){ document.getElementById("mask").classList.remove("show"); });
  var mask = document.getElementById("mask");
  if(mask) mask.addEventListener("click", function(e){ if(e.target===mask) mask.classList.remove("show"); });
  window.addEventListener("resize", function(){ charts.forEach(function(c){ try{ c.resize(); }catch(e){} }); });

  var maskStatic = document.getElementById("mask");
  if(maskStatic) maskStatic.innerHTML = expandFacts(maskStatic.innerHTML);

  moodRender();
  // 锚点落地（2026-12-12）：卡片为 JS 渲染，浏览器初始锚点滚动时目标尚不存在；
  // 渲染完成后补滚到 location.hash 目标（首页研究成效卡 → #toc_research）。
  if(location.hash){
    // 渲染后仍有代码滚动页面；延迟到布局 settled 后按 sticky 目录条底边重滚一次。
    setTimeout(function(){
      var _hel = document.getElementById(location.hash.slice(1));
      if(!_hel) return;
      var _bar = document.getElementById("tocBar");
      var _off = _bar ? (_bar.getBoundingClientRect().bottom + 12) : 90;
      var _top = _hel.getBoundingClientRect().top + window.scrollY - _off;
      window.scrollTo(0, Math.max(0, _top));
    }, 400);
  }
  renderChartsWithECharts();
  (function(){
    var V = window.COMPOSITE_V2, el = document.getElementById("compV2Tip");
    if(!V || !V.today || !el) return;
    var tip = "现行 8 指标有效维度仅约 2.2：magic 与 rp 情绪分相关 -0.92、zzpgnh 与 rp -0.81，"
      + "三者基本是同一维度。去重口径去掉 magic 与 zzpgnh，6 指标与现行序列相关 0.995、走势几乎重合；"
      + "因 500 日尺度上独立样本仅 4-5 个，证据不足以判定谁更优，故先作为参考线，未替换官方综合分。";
    el.innerHTML = '<b>去重口径 v2：' + V.today.v2.toFixed(1) + '</b>（as-of ' + esc(V.today.date || "—") + '；6 指标加权，去掉「神奇指标」「股基年化收益」）'
      + ' · 与现行序列相关 ' + V.meta.corr + ' · 8 指标有效维度约 2.2'
      + ' <span style="cursor:help" title="' + tip + '">ⓘ</span>';
  })();

})();
