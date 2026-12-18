/* 每日报告 · 当日全景（读 data/daily_report.js） */
(function(){
  "use strict";
  var app = document.getElementById("app");
  var D = window.DAILY_REPORT;
  if(!D){ app.innerHTML = '<div class="loading">未找到 data/daily_report.js，请先运行 python -m workbench.pipeline.build_daily_report</div>'; return; }

  var theme = (function(){ try{ return localStorage.getItem("fg_theme")||localStorage.getItem("daily_theme")||"light"; }catch(e){ return "light"; } })();
  var charts = newChartRegistry();
  function dailyDisposeCharts(){
    charts.forEach(function(c){ try{ c.dispose(); }catch(e){} });
    charts.clear();
  }
  var LATEST = D;
  var HISTORY = (D.history_index || []).slice();
  var curDate = D.meta.data_date;
  var loadingDate = false;
  var loadSeq = 0;          // 日期切换令牌：后发请求覆盖先发，避免旧响应回写

  function dailyApplyTheme(t){
    theme = t;
    document.documentElement.setAttribute("data-theme", t==="dark"?"dark":"light");
    try{ localStorage.setItem("daily_theme", t); localStorage.setItem("fg_theme", t); }catch(e){}
    var b = document.getElementById("themeToggle");
    if(b){ b.querySelector(".tt-ico").textContent = t==="dark"?"☀":"◐"; b.querySelector(".tt-label").textContent = t==="dark"?"浅色":"暗色"; }
  }
  // 格式化统一走 web/lib/core/format.js（唯一实现）；空串按 0 显示，与旧 Number() 语义一致。
  var coreFmt = (window.WB && window.WB.core) || null;
  function dailyFmt(v,n){ return coreFmt.fmt(v==="" ? 0 : v, n); }
  function dailySigned(v,n){ return coreFmt.signed(v==="" ? 0 : v, n); }
  function dailyPct(v,n){ return v===null||v===undefined ? "—" : dailyFmt(v, n===undefined?1:n)+"%"; }
  function dailyCls(v){ if(v===null||v===undefined) return "flat"; return v>0?"pos":(v<0?"neg":"flat"); }

  function dailyRoleBadge(r){
    if(!r) return "";
    var lv = r.level||"C";
    return '<span class="ptag '+lv+'" title="'+esc(r.note||"")+'">'+esc(r.role||"—")+'</span>';
  }

  // 研究校验列：与情绪卡片同一份 data/research_cards；查询/标签/过期/链接统一走
  // web/lib/research/cards.js（唯一实现，Node 单测覆盖），缺失显示 —。
  var researchCards = (window.WB && window.WB.research) || null;
  // R20 白话层：片段与说明区字符串唯一出处 lib/research/labels.js；模块缺失时全降级。
  var researchLabels = (window.WB && window.WB.researchLabels) || null;
  var rLabTip = researchLabels && typeof researchLabels.labTip === "function"
    ? researchLabels.labTip : function () { return ""; };
  var labelsHelpHtml = researchLabels && typeof researchLabels.helpHtml === "function"
    ? researchLabels.helpHtml() : "";
  function dailyResearchBadge(r){
    if(!r || !researchCards) return '<span class="muted">—</span>';
    var meta = (D.meta||{}).research||{};
    var age = researchCards.ageDays(meta.as_of);
    var stale = researchCards.staleOf(meta.as_of);
    var label = researchCards.badgeLabel(r, {mode:"daily"});
    var tip = "可检验性="+(r.status||"—")+rLabTip("status")+
      "；20日 MDE="+(r.mde_pp===null||r.mde_pp===undefined?"—":dailyFmt(r.mde_pp,1)+"pp")+rLabTip("mde")+
      "；尾部平衡="+(r.balance===null||r.balance===undefined?"—":dailyFmt(r.balance,2))+rLabTip("balance")+
      "；审计="+(r.as_of||"—")+rLabTip("audit")+"；只说明 70/30 赔率读法可不可测，不是方向";
    if(r.conditional && r.conditional.series && r.conditional.series.length) {
      // 一个 canonical 行可能挂多条 l0 序列（rp 与 erp_attrib 同映射 erp）：
      // 按序列逐条显示，避免 D2 格数把两张卡混成一个数（2026-12-12 拆单卡）。
      // 白话标签紧贴各自的术语，不堆在句尾（否则三个括号连排、且 a2 会贴到 D2 上）。
      var many = r.conditional.series.length > 1;
      var segs = [];
      r.conditional.series.forEach(function(s){
        var bits = [];
        if(s.tiers && s.tiers.length) bits.push("A2 终考预登记 "+s.tiers.join("/")+rLabTip("a2"));
        if(s.n_d2_cells) bits.push("D2 存活格 "+s.n_d2_cells+rLabTip("d2"));
        if(s.d8_replicated && s.d8_replicated.length) bits.push("D8 可复现 "+s.d8_replicated.join("/")+rLabTip("d8"));
        if(bits.length) segs.push((many && s.l0_key ? s.l0_key+"：" : "")+bits.join("，"));
      });
      if(segs.length) tip += "；"+segs.join("；");
      tip += "；首考 "+(r.conditional.first_evaluation||"—")+rLabTip("first");
    }
    if(stale) { label = "过期·" + label; tip += "；研究审计已 " + age + " 天未更新"; }
    var sty = "cursor:help;" + (stale
      ? "background:var(--bg-soft);color:var(--text-3);border:1px dashed var(--text-3)"
      : "background:var(--bg-soft);color:var(--text-2)");
    var span = '<span class="ptag" style="'+sty+'" title="'+esc(tip)+'">'+esc(label)+'</span>';
    var href = researchCards.auditHref(r);
    return '<a href="'+href+'" style="text-decoration:none;cursor:pointer" title="点击到复盘研究审计">'+span+'</a>';
  }

  // 视角切换与跳转共用当前回看日，避免用户从历史日跳过去后落回最新。
  function dailyReviewHref(){
    return "review.html" + (/^\d{4}-\d{2}-\d{2}$/.test(curDate) ? "?d="+encodeURIComponent(curDate) : "");
  }

  function dateBarHtml(){
    if(!HISTORY.length) return "";
    var opts = HISTORY.map(function(x){
      return '<option value="'+esc(x.date)+'"'+(x.date===curDate?' selected':'')+'>'+esc(x.date)+
        ' · 综合 '+dailyFmt(x.composite,1)+' · 底部 '+dailyFmt(x.bottom,0)+'</option>';
    }).join("");
    var idx = HISTORY.findIndex(function(x){ return x.date===curDate; });
    var prev = (idx>=0 && idx<HISTORY.length-1) ? HISTORY[idx+1].date : "";
    var next = (idx>0) ? HISTORY[idx-1].date : "";
    var oldest = HISTORY[HISTORY.length-1].date;
    return '<div class="datebar"><button id="prevDate" title="更早"'+(prev?'':' disabled')+'>‹</button>'+
      '<select id="dateSel">'+opts+'</select>'+
      '<button id="nextDate" title="更新"'+(next?'':' disabled')+'>›</button>'+
      '<span class="hint" id="dateHint">历史报告 '+HISTORY.length+' 天 · 从 '+esc(oldest)+' 起（功能上线日）</span></div>';
  }

  function loadDate(date){
    if(!date || date===curDate) return;
    var seq = ++loadSeq;
    loadingDate = true;
    var hint = document.getElementById("dateHint");
    if(hint) hint.textContent = "加载 "+date+" …";
    if(date===LATEST.meta.data_date){
      D = LATEST; curDate = date; loadingDate = false; dailyRender();
      try{ window.history.replaceState(null,"","?d="+date); }catch(e){}
      return;
    }
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = setTimeout(function(){ if(ctrl) ctrl.abort(); }, 15000);
    var opts = {cache:"no-store"};
    if(ctrl) opts.signal = ctrl.signal;
    fetch("../data/daily_reports/"+encodeURIComponent(date)+".json", opts)
      .then(function(r){ if(!r.ok) throw new Error("HTTP "+r.status); return r.json(); })
      .then(function(obj){
        clearTimeout(timer);
        if(seq !== loadSeq) return;          // 已被更新的请求取代
        D = obj; curDate = date; loadingDate = false; dailyRender();
        try{ window.history.replaceState(null,"","?d="+date); }catch(e){}
      })
      .catch(function(err){
        clearTimeout(timer);
        if(seq !== loadSeq) return;
        loadingDate = false;
        if(hint) hint.textContent = "加载失败："+err.message+"（仅保留最新报告）";
      });
  }

  function heroHtml(){
    var s=D.snapshot, c=s.confidence||{}, fg=s.fear_greed||{}, m=D.meta;
    var state=s.state||"—";
    var h='<div class="card"><div class="hero">';
    h+='<div class="hero-left"><div style="color:var(--text-3);font-size:13px">市场综合情绪分</div>';
    h+='<div class="big-num" style="color:'+stateColor(state)+'">'+dailyFmt(s.composite,1)+'</div>';
    h+='<span class="badge" style="background:'+stateColor(state)+'">'+esc(state)+'</span>';
    h+='<div class="date-line">综合分至 '+esc(s.date||"—")+
      (s.data_date&&s.data_date!==s.date?' · 面板数据至 '+esc(s.data_date):'')+
      ' · 报告生成 '+esc(m.generated_at||"—")+'</div></div>';
    h+='<div class="hero-mid"><div class="state-line">'+esc(state)+' · 反转核心'+(s.bc_core?"已成立":"未成立")+'</div>';
    h+='<div style="color:var(--text-2);font-size:12.5px;line-height:1.7">这是「当日状态 + 多窗口历史条件分布」，不是点位预测。综合分越低越悲观，底部共振越高越接近历史极值；确认层只回答时点是否转向。</div>';
    h+='<div class="kpi-grid">';
    h+='<div class="kpi"><div class="k">底部共振</div><div class="v" style="color:var(--pos)">'+dailyFmt(s.bottom,1)+'</div><div class="s">维度 fear ≥70 的占比 · 触发线 60</div></div>';
    h+='<div class="kpi"><div class="k">顶部共振</div><div class="v" style="color:var(--cau)">'+dailyFmt(s.top,1)+'</div><div class="s">维度 fear ≤20 的占比 · 触发线 60</div></div>';
    h+='<div class="kpi"><div class="k">趋势确认</div><div class="v">'+dailyFmt(s.trend_confirm,0)+' / 3</div><div class="s">顺势，偏顶部；不是底部确认</div></div>';
    h+='<div class="kpi"><div class="k">底部确认</div><div class="v">'+dailyFmt(s.bottom_confirm,0)+' / 3</div><div class="s">回撤≥8% / 昨20日新低今收涨 / 缩量</div></div>';
    h+='<div class="kpi"><div class="k">恐贪指数</div><div class="v">'+dailyFmt(fg.n,0)+' / 7</div><div class="s">可用指数 · 数据至 '+esc(fg.date||"—")+'</div></div>';
    h+='<div class="kpi"><div class="k">每日可信度</div><div class="v">'+dailyFmt(c.total,1)+'</div><div class="s">'+esc(c.level||"—")+' · 数据/证据/尺度</div></div>';
    h+='</div></div></div>';
    h+='<div class="source-row">';
    h+='<span class="source">情绪面板 '+esc(D.sources.mood||"—")+'</span>';
    h+='<span class="source">确认层 '+esc(D.sources.confirm||"—")+'</span>';
    h+='<span class="source">可信度 '+esc(D.sources.confidence||"—")+'</span>';
    h+='<span class="source'+(D.sources.fear_greed_n<7?" warn":"")+'">恐贪 '+esc(D.sources.fear_greed||"—")+' · '+dailyFmt(D.sources.fear_greed_n,0)+'/7</span>';
    h+='<span class="source">样本 '+esc(D.meta.start)+' 起 '+dailyFmt(D.meta.n_days,0)+' 个交易日</span>';
    h+='</div></div>';
    return h;
  }

  function reportHtml(){
    var h='<div class="card" data-toc="当日报告" data-toc-group="当日"><div class="sec-head"><span class="sec-title">当日报告</span><span class="sec-sub">自动生成 · 数字来自本地数据 · 不调用模型</span></div>';
    (D.sections||[]).forEach(function(s){
      h+='<div class="report-sec"><h3>'+esc(s.title)+'</h3><p>'+esc(s.text)+'</p></div>';
    });
    h+='</div>';
    return h;
  }

  function horizonHtml(){
    var h='<div class="card" data-toc="多窗口历史条件分布" data-toc-group="当日"><div class="sec-head"><span class="sec-title">多窗口历史条件分布</span><span class="sec-sub">同状态 / 相似历史日的未来收益，不是点位预测</span></div>';
    h+='<div class="hz-wrap"><table class="hz"><thead><tr><th>窗口</th><th>匹配</th><th>上涨概率</th><th>中位</th><th>10–90% 区间</th><th>全样本</th><th>优势</th><th>n / 有效 n</th><th>置信度</th></tr></thead><tbody>';
    (D.horizons||[]).forEach(function(x){
      var s=x.stats||{}, b=x.base||{}, match={exact:"严格同状态",relaxed:"放宽同状态",analog:"相似历史日"}[x.primary]||x.primary;
      h+='<tr><td><b>'+esc(x.label)+'</b></td><td class="muted">'+esc(match)+'</td>';
      h+='<td>'+dailyPct(s.p_up)+'</td><td class="'+dailyCls(s.median)+'">'+dailySigned(s.median,2)+'%</td>';
      h+='<td class="muted">['+dailySigned(s.q10,2)+'%, '+dailySigned(s.q90,2)+'%]</td>';
      h+='<td class="muted">'+dailyPct(b.p_up)+'</td>';
      h+='<td class="'+dailyCls(x.edge_up)+'"><b>'+dailySigned(x.edge_up,1)+'pp</b></td>';
      h+='<td class="muted">'+dailyFmt(s.n,0)+' / '+dailyFmt(x.n_eff,1)+'</td>';
      h+='<td><b>'+esc(x.confidence)+'</b> · '+esc(x.grade)+'</td></tr>';
    });
    h+='</tbody></table></div>';
    var h20=(D.horizons||[]).filter(function(x){return x.h===20;})[0]||{};
    h+='<div class="match-note">严格同状态 = 综合分档 × 底部共振档 × 反转核心；相似历史日 = 5 维状态标准化后 k=200 最近邻。20 日有效样本约 '+dailyFmt(h20.n_eff,1)+' 个不重叠窗口，只能作概率参考；1/5 日通常无显著优势。</div>';
    h+='<div class="chart" id="distChart"></div>';
    h+='<div class="match-note" id="chartNote"></div>';
    var ana=(h20.analogs||[]);
    if(ana.length){
      h+='<div style="font-size:12.5px;font-weight:700;color:var(--text-2);margin:14px 0 6px">相似历史日（20 日窗口，按 20 个交易日去重）</div>';
      h+='<div class="hz-wrap"><table class="hz"><thead><tr><th>日期</th><th>相似度</th><th>当日综合</th><th>当日底部</th><th>此后 20 日</th><th>此后 60 日</th></tr></thead><tbody>';
      ana.forEach(function(a){
        h+='<tr><td><b>'+esc(a.date)+'</b></td><td>'+dailyFmt(a.similarity,3)+'</td><td>'+dailyFmt(a.composite,1)+'</td><td>'+dailyFmt(a.bottom,0)+'</td>';
        h+='<td class="'+dailyCls(a.fwd20)+'">'+(a.fwd20===null||a.fwd20===undefined?'—':dailySigned(a.fwd20,2)+'%')+'</td>';
        h+='<td class="'+dailyCls(a.fwd60)+'">'+(a.fwd60===null||a.fwd60===undefined?'—':dailySigned(a.fwd60,2)+'%')+'</td></tr>';
      });
      var years = [];
      ana.forEach(function(a){ var y=String(a.date).slice(0,4); if(years.indexOf(y)<0) years.push(y); });
      var anaNote = "这 5 天是状态最接近的历史日，不是「必然重演」；同状态内部差异可能很大，不能把上涨概率当保证。"+
        (years.length<=2 ? " 相似日集中在 "+years.join("、")+"，注意单一行情主导。" : "");
      h+='</tbody></table></div><div class="match-note">'+esc(anaNote)+'</div>';
    }
    h+='</div>';
    return h;
  }

  function overviewHtml(){
    var h='<div class="card" data-toc="全指标总览" data-toc-group="总览"><div class="sec-head"><span class="sec-title">全指标总览</span><span class="sec-sub">'+dailyFmt((D.overview||[]).length,0)+' 张卡 · 现值 / 情绪分 / 角色在此看 · <a href="'+esc(dailyReviewHref())+'" style="color:var(--brand-deep)">PIT 分位与赔率依据见每日复盘</a>（分位口径不同，勿直接对照）· 点击指标名跳情绪面板</span></div>';
    h+='<div class="filters" id="ovFilters"><button class="active" data-group="all">全部</button><button data-group="分项指标">分项</button><button data-group="结构观察">结构</button><button data-group="顶底信号">顶底</button><button data-group="交易拥挤度">拥挤</button></div>';
    h+='<div class="ov-wrap"><table class="ov"><thead><tr><th>组</th><th>指标</th><th>现值</th><th>全历史分位</th><th>情绪分</th><th>状态</th><th>角色</th><th>校验</th><th>今日 Δ分位</th><th>数据至</th></tr></thead><tbody>';
    (D.overview||[]).forEach(function(r){
      var v = r.value;
      var unit = r.unit||"";
      var vs = v===null||v===undefined?"—":(unit==="个"?dailyFmt(v,0):dailyFmt(v,2)+(unit?esc(unit):""));
      h+='<tr data-group="'+esc(r.group)+'">';
      h+='<td class="muted">'+esc(r.group)+'</td>';
      h+='<td><a href="'+esc(r.link)+'">'+esc(r.name)+'</a></td>';
      h+='<td>'+vs+'</td><td>'+dailyFmt(r.pct,0)+'</td><td><b style="color:'+stateColor(r.state)+'">'+dailyFmt(r.score,0)+'</b></td>';
      h+='<td>'+esc(r.state||"—")+'</td><td>'+dailyRoleBadge(r.role)+'</td><td>'+dailyResearchBadge(r.research)+'</td>';
      h+='<td class="'+dailyCls(r.delta_pct)+'"'+(r.delta_span?' title="跨 '+r.delta_span+' 天"':'')+'>'+(r.delta_pct===null||r.delta_pct===undefined?"—":dailySigned(r.delta_pct,1))+'</td>';
      h+='<td class="muted">'+esc(r.data_date||"—")+'</td></tr>';
    });
    h+='</tbody></table></div>';
    h+='<div class="match-note">角色徽章来自 2026-11-29 顶底状态标签审计：绿 A=较稳锚，黄 B=候选/位置，灰 C=状态依赖/机械/弱，浅灰 D=观察项/未入日频审计；悬停看依据。校验列来自研究引擎同一份 <span class="src">research_cards</span>：只说明 70/30 赔率读法可不可测，不是方向。</div></div>';
    h+=labelsHelpHtml;
    return h;
  }

  function observationsHtml(){
    var h='<div class="card" data-toc="观察清单" data-toc-group="观察"><div class="sec-head"><span class="sec-title">明日 / 5 日 / 20 日观察清单</span><span class="sec-sub">发布当日待验证判断 · <a href="'+esc(dailyReviewHref())+'" style="color:var(--brand-deep)">在每日复盘「判断结算」里跨日核对与 Brier 校准</a> · 不构成买卖建议</span></div><div class="obs">';
    (D.observations||[]).forEach(function(o){
      var st=o.status||"";
      var k = /已触发|已突破|已触及/.test(st)?"on":(/接近/.test(st)?"near":"off");
      h+='<div class="obs-item"><div class="t">'+esc(o.label)+'<span class="sig '+k+'">'+esc(st)+'</span></div>';
      h+='<div class="v">'+esc(o.current===null||o.current===undefined?"—":o.current)+'</div>';
      h+='<div class="c">条件：'+esc(o.condition)+' · '+esc(o.note||"")+'</div></div>';
    });
    h+='</div></div>';
    return h;
  }

  function footHtml(){
    var s=D.sources||{}, rmeta=D.meta.research||{};
    var rline = rmeta.available && rmeta.as_of
      ? '研究校验截至 '+esc(rmeta.as_of)+'（可检验 '+dailyFmt((rmeta.counts||{}).testable,0)+' / 尾部失衡 '+dailyFmt((rmeta.counts||{}).unbalanced,0)+' / 功效不足 '+dailyFmt((rmeta.counts||{}).low_power,0)+'）'
      : '研究校验暂不可用（缺 data/verifiability.json）';
    return '<div class="card foot"><b>方法与边界：</b>'+esc(D.meta.method)+'。所有概率/分位/区间都是历史条件分布，不是收益预测；样本重叠、未计交易成本与分红，1/5 日通常无显著优势，20/60 日有效样本很少。恐贪指数当前 '+dailyFmt(s.fear_greed_n,0)+'/7 可用、数据至 '+esc(s.fear_greed||"—")+'；其余数据日见卡片。'+
      '<br><b>数据源：</b>情绪面板 '+esc(s.mood||"—")+'、确认层 '+esc(s.confirm||"—")+'、可信度 '+esc(s.confidence||"—")+'。'+
      '<br><b>研究依据：</b><a href="../reports/顶底状态标签审计-20261129.md" target="_blank" rel="noopener" style="color:var(--brand-deep)">顶底状态标签审计（Markdown）</a> · '+rline+' · 校验只说明赔率读法可不可测，不是方向；仅供研究参考，不构成投资建议。</div>';
  }

  function dailyRender(){
    dailyDisposeCharts();
    var h = (typeof window.dailyViewSwitch==="function" ? window.dailyViewSwitch("report", curDate) : "")+
      dateBarHtml()+heroHtml()+reportHtml()+horizonHtml()+overviewHtml()+observationsHtml()+footHtml();
    app.className="";
    app.innerHTML=h;
    document.getElementById("topDate").textContent = "数据至 "+(D.meta.data_date||"—");
    dailyBind();
    renderChart();
  }

  function dailyBind(){
    var fs=document.getElementById("ovFilters");
    if(fs){
      fs.addEventListener("click",function(e){
        var b=e.target.closest("button[data-group]"); if(!b) return;
        fs.querySelectorAll("button").forEach(function(x){x.classList.remove("active");});
        b.classList.add("active");
        var g=b.getAttribute("data-group");
        document.querySelectorAll(".ov tbody tr").forEach(function(tr){
          tr.style.display = (g==="all"||tr.getAttribute("data-group")===g)?"":"none";
        });
      });
    }
    var sel=document.getElementById("dateSel");
    if(sel) sel.addEventListener("change",function(){ loadDate(sel.value); });
    var idx=HISTORY.findIndex(function(x){ return x.date===curDate; });
    var prev=document.getElementById("prevDate"), next=document.getElementById("nextDate");
    if(prev) prev.addEventListener("click",function(){
      if(idx>=0 && idx<HISTORY.length-1) loadDate(HISTORY[idx+1].date);
    });
    if(next) next.addEventListener("click",function(){
      if(idx>0) loadDate(HISTORY[idx-1].date);
    });
    var tt=document.getElementById("themeToggle");
    if(tt) tt.onclick=function(){
      dailyApplyTheme(theme==="dark"?"light":"dark");
      dailyRender();
    };
  }

  function bins(vals, lo, hi, step){
    var n=Math.max(1,Math.round((hi-lo)/step)), arr=new Array(n).fill(0);
    vals.forEach(function(v){ var k=Math.floor((v-lo)/step); if(k<0)k=0; if(k>=n)k=n-1; arr[k]++; });
    var total=vals.length||1;
    return arr.map(function(c){ return +(c/total*100).toFixed(1); });
  }

  function renderChart(){
    if(!window.echarts){if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(renderChart);return;}
        var el=document.getElementById("distChart"); if(!el||!window.echarts) return;
    var h20=(D.horizons||[]).filter(function(x){return x.h===20;})[0]; if(!h20) return;
    var a=h20.dist20||[], b=h20.base20||[];
    if(!a.length||!b.length) return;
    var all=a.concat(b);
    var lo=Math.max(-20,Math.floor(Math.min.apply(null,all)));
    var hi=Math.min(20,Math.ceil(Math.max.apply(null,all)));
    if(hi<=lo) hi=lo+1;
    var step=Math.max(0.5, Math.round((hi-lo)/18*2)/2);
    var n=Math.max(1,Math.round((hi-lo)/step));
    var ca=bins(a,lo,hi,step), cb=bins(b,lo,hi,step);
    var cats=[]; for(var i=0;i<n;i++){ cats.push((lo+i*step).toFixed(1)); }
    var ch=echarts.init(el);
    charts.push(ch);
    ch.setOption({
      animation:false,
      grid:{left:44,right:18,top:38,bottom:36},
      tooltip:{trigger:"axis",axisPointer:{type:"shadow"},valueFormatter:function(v){return v+"%";}},
      legend:{data:["同状态样本","全样本"],top:2,right:8,textStyle:{color:cssVar("--text-2"),fontSize:11}},
      xAxis:{type:"category",data:cats,name:"20日收益 %",nameLocation:"middle",nameGap:24,
             axisLabel:{color:cssVar("--text-3"),fontSize:10},axisLine:{lineStyle:{color:cssVar("--line")}}},
      yAxis:{type:"value",name:"组内占比 %",nameTextStyle:{color:cssVar("--text-3"),fontSize:10},
             axisLabel:{color:cssVar("--text-3"),fontSize:10},splitLine:{lineStyle:{color:cssVar("--line")}}},
      series:[
        {name:"同状态样本",type:"bar",data:ca,itemStyle:{color:cssVar("--brand")},barGap:"10%"},
        {name:"全样本",type:"bar",data:cb,itemStyle:{color:cssVar("--text-3"),opacity:0.35}}
      ]
    });
    var note=document.getElementById("chartNote");
    if(note) note.textContent="同状态样本 n="+a.length+"，中位 "+dailySigned(h20.stats.median,2)+"%，10–90% ["+dailySigned(h20.stats.q10,2)+"%, "+dailySigned(h20.stats.q90,2)+"%]；灰色为全样本。柱高为组内占比（两组分别归一化到 100%）。";
  }

  window.addEventListener("resize",function(){ charts.forEach(function(c){try{c.resize();}catch(e){}}); });

  dailyApplyTheme(theme);
  var initDate = null;
  try{ initDate = new URLSearchParams(location.search).get("d"); }catch(e){}
  if(initDate && initDate!==curDate && HISTORY.some(function(x){ return x.date===initDate; })) loadDate(initDate);
  else dailyRender();
})();
