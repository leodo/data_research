/* 情绪面板卡片/详细解读 HTML 渲染（W6 Phase B）：从 web/mood.js 抽出的纯字符串构造。
 *
 * 浏览器：window.WB.mood.ui；Node：module.exports（供 node:test 直接 require）。
 * 页面用 init({data,order,panels,flags,facts,dataDate,hs,hsBase,hooks}) 注入上下文：
 * 研究校验徽章/详情、页面专属图表注释与研究段由 mood.js 的钩子提供，本库不直接依赖页面。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory(root, require("./stats.js"), require("./text.js"), require("../core/format.js"));
  } else {
    root.WB = root.WB || {};
    root.WB.mood = root.WB.mood || {};
    root.WB.mood.ui = factory(root, root.WB.mood.stats, root.WB.mood.text, root.WB.core);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root, stats, text, core) {
  "use strict";

  var esc = core.esc, escAttr = core.escAttr;
  // 与页面 moodFmt 同语义：null/空串按 0 显示（历史回放早期样本缺少窗口分位）。
  function moodFmt(v, n){ return core.fmt(v===null||v==="" ? 0 : v, n); }

  var ctx = {data:null, order:[], panels:{}, flags:{}, facts:{}, dataDate:"", hs:null, hsBase:null, hooks:{}};
  function init(o){
    o = o || {};
    if(o.data) ctx.data = o.data;
    if(o.order) ctx.order = o.order;
    if(o.panels) ctx.panels = o.panels;
    if(o.flags) ctx.flags = o.flags;
    if(o.facts) ctx.facts = o.facts;
    if(o.dataDate !== undefined) ctx.dataDate = o.dataDate;
    if(o.hs) ctx.hs = o.hs;
    if(o.hsBase !== undefined) ctx.hsBase = o.hsBase;
    if(o.hooks) ctx.hooks = o.hooks;
    return API;
  }
  // 页面钩子：不存在时返回 null，调用方按缺失降级。
  function hook(name, a, b){
    var fn = ctx.hooks && ctx.hooks[name];
    return fn ? fn(a, b) : null;
  }
  function hsBase(){ return ctx.hsBase; }

  // 动态历史结论：build_mood.py 的 build_facts() 每次构建重算，前端只做 {@key} 替换。
  // 源码里凡涉及会随数据漂移的数字，一律不得写死，必须走这里。
  function factVal(k){ return ctx.facts[k]==null ? "—" : String(ctx.facts[k]); }
  function expandFacts(s){ return String(s==null?"":s).replace(/\{@(\w+)\}/g,function(m,k){ return factVal(k); }); }
  function escFacts(s){ return esc(expandFacts(s)); }

  function retHtml(v){
    if(!isFinite(v)) return "—";
    var c=v>=0?"var(--cau)":"var(--pos)";   // 涨红跌绿
    return '<span style="color:'+c+';font-weight:700">'+(v>=0?"+":"")+moodFmt(v,2)+'%</span>';
  }

  function fwdTable(f,label){
    var h='<table class="detail-tbl"><thead><tr><th>样本组</th><th>样本数</th><th>20日均收益</th><th>20日中位</th><th>20日胜率</th><th>60日均收益</th><th>60日胜率</th></tr></thead><tbody>';
    function row(nm,s20,s60){
      h+='<tr><td>'+esc(nm)+'</td><td>'+s20.n+'</td><td>'+retHtml(s20.avg)+'</td><td>'+retHtml(s20.med)+'</td><td>'+moodFmt(s20.win,1)+'%</td><td>'+retHtml(s60.avg)+'</td><td>'+moodFmt(s60.win,1)+'%</td></tr>';
    }
    row(label,f.r20,f.r60);
    if(hsBase()) row("全历史基准",hsBase().r20,hsBase().r60);
    return h+'</tbody></table>';
  }

  function fwdSection(f,label,what,isReplay){
    var pit = isReplay ? ' <span class="warn">回放口径：</span>只统计<b>该日之前已完结</b>的样本（样本日+60 交易日 ≤ 回放日），不使用任何未来数据。' : '';
    if(!f.ok){
      return '<div class="dsec full"><div class="dt">同类位置的历史表现（沪深300前瞻收益）</div>'+
        '当前分位 ±7.5 区间内可回溯的有效样本'+(f.n==null?"":' <b>'+f.n+'</b> 个')+
        '（要求 ≥8 个且具备完整 60 个交易日前瞻数据），'+
        (f.reason==="样本不足"?'<b>样本不足，本页不给出统计量</b>，以免小样本造成误导。':'缺少计算所需数据。')+
        pit+' 常见原因：该指标历史起点较晚、当前读数接近历史极值、或数据源为月/周频。</div>';
    }
    var b=hsBase();
    var cmp="";
    if(b){
      var d20=f.r20.avg-b.r20.avg, d60=f.r60.avg-b.r60.avg;
      cmp=' 与全历史基准相比，20 日均值'+(d20>=0?'高 ':'低 ')+moodFmt(Math.abs(d20),2)+'pp、60 日均值'+(d60>=0?'高 ':'低 ')+moodFmt(Math.abs(d60),2)+'pp'+
          (Math.abs(d20)<0.5&&Math.abs(d60)<0.5?'，差异很小，不宜据此推断方向。':'。');
    }
    return '<div class="dsec full"><div class="dt">同类位置的历史表现（沪深300前瞻收益）</div>'+
      '把历史上'+what+'落在 <b>'+moodFmt(f.lo,1)+'~'+moodFmt(f.hi,1)+'</b> 区间的观测日取出，按至少间隔 20 个交易日去重，得到 <b>'+f.n+'</b> 个样本（'+esc(f.first)+' ~ '+esc(f.last)+'），统计其后 20 / 60 个交易日的沪深300 收益：'+pit+
      fwdTable(f,label)+cmp+
      '<div style="margin-top:5px;color:var(--text-3);font-size:10.5px">读法：这是<b>描述性统计</b>，只回答「历史上处于相似位置时，指数之后通常怎么走」，不回答「这次会怎么走」。样本区间彼此重叠、未计交易成本与分红、宏观环境不同，且本指标与指数收益之间并无因果关系；若样本数偏少或均值与基准接近，请直接忽略差异。胜率=收益为正的比例。</div></div>';
  }

  function diagSections(k,p){
    var out=[], h=p.history||[], cur=Number(p.value), pf=Number(p.pct_all), s=Number(p.score);
    var unit=esc(p.unit||""), rev=p.reverse===true;
    function add(t,body,full){ out.push('<div class="dsec'+(full?' full':'')+'"><div class="dt">'+t+'</div>'+body+'</div>'); }
    // 0) 回放口径（仅回放时出现，放在最前面避免被当成当前数据）
    if(p.__asOf){
      add("历史回放 · point-in-time 重算，非当前数据",
        '当前显示的是 <b>'+esc(p.__asOf)+'</b> 的读数与解读。原始值分位、近 3/5/10 年窗口分位、近期变化、历史区间、前瞻统计<b>全部只用该日及之前的数据</b>重算（该指标截至该日共 <b>'+(p.n_history||h.length)+'</b> 个观测点）。'+
        ' <span class="warn">重要区别：</span>判读逻辑、联动观察与使用边界是<b>现行规则</b>，不是当天网站真实展示过的文案——重现的是「用今天的规则套用当日数据会得到什么」，而非「当天页面写过什么」。这样后视镜验证才不会用到事后修订过的规则。',true);
    }
    // 1) 当前读数
    var lastD=h.length?h[h.length-1].date:"—", firstD=h.length?h[0].date:"—";
    var freqTxt=p.freq==="monthly"?"月频":(p.freq==="weekly"?"周频":"日频");
    var custLabel = (p.score_label && p.score_label!=="历史分位" && p.score_label!=="情绪分") ? esc(p.score_label) : null;
    add("当前读数 · 三个数字别混淆",
      '<div class="kv"><span>当前值 <b>'+moodFmt(cur,2)+unit+'</b></span>'+
      '<span>原始值全历史分位 <b>'+moodFmt(pf,0)+'</b> / 100</span>'+
      '<span>'+(custLabel||"情绪分")+' <b>'+moodFmt(s,1)+'</b> / 100（'+esc(p.state||"")+'）</span></div>'+
      '<div style="margin-top:4px">「原始值分位」越高＝指标数值本身越高；'+(custLabel?'「'+custLabel+'」'+(p.score_hint?esc(p.score_hint):'为本卡专用口径，方向与情绪分不同')+'，<b>不可与页面其他卡的「情绪分越高越乐观」混用</b>。':'「情绪分」统一为越高越乐观/亢奋'+(rev?'，<b>本卡为反向指标，已把分位翻转</b>（100−分位）':'，本卡为正向指标，两者数值一致')+'。')+
      '历史样本 <b>'+(p.n_history||h.length)+'</b> 个观测点（'+freqTxt+'），覆盖 '+esc(firstD)+' ~ '+esc(lastD)+'。</div>',false);
    // 1b) 页面专属扩展段（麦克莱伦动能分位 vs 宽度分位）：由 mood.js 的 mccSection 钩子提供
    var extraSec = hook("mccSection", k, p);
    if(extraSec) add(extraSec.title, extraSec.body, false);
    // 2) 跨周期位置
    var w3=Number(p.pct_3y), w5=Number(p.pct_5y), w10=Number(p.pct_10y);
    var span=(h.length&&firstD!=="—")?(new Date(lastD+"T00:00:00")-new Date(firstD+"T00:00:00"))/(365.25*86400000):0;
    var dTxt;
    if(!isFinite(w3)||!isFinite(w10)) dTxt="窗口样本不足，无法做跨周期比较。";
    else if(span<10.5) dTxt="该指标历史仅约 <b>"+moodFmt(span,1)+"</b> 年（起点 "+esc(firstD)+"），近 5 / 10 年窗口实际覆盖的是同一段数据，<b>不构成独立的时代对照</b>，不能据此判断中枢是否漂移；跨时代比较请先看注意事项中各数据源的起点。";
    else if(Math.abs(w3-w10)<8) dTxt="近 3 年与近 10 年窗口分位接近，当前读数在不同长度窗口里的相对位置大体一致，没有明显的时代漂移。";
    else if(w3>w10) dTxt="近 3 年窗口分位（<b>"+moodFmt(w3,0)+"</b>）高于近 10 年（<b>"+moodFmt(w10,0)+"</b>），即近三年内「情绪分 ≤ 当前值」的交易日占比更高，说明近三年情绪整体比长历史更靠近当前这一端，同一个读数放回近三年<b>没那么极端</b>。";
    else dTxt="近 3 年窗口分位（<b>"+moodFmt(w3,0)+"</b>）低于近 10 年（<b>"+moodFmt(w10,0)+"</b>），即近三年内「情绪分 ≤ 当前值」的交易日占比更低，说明近三年情绪整体高于当前水平，同一个读数放回近三年<b>显得更极端（更偏低）</b>。";
    var rel3=(w3<35?"偏低端（更悲观）":(w3>65?"偏高端（更乐观）":"居中"));
    add("跨周期位置 · 窗口分位对比",
      '<div class="kv"><span>近3年 <b>'+moodFmt(w3,0)+'</b></span><span>近5年 <b>'+moodFmt(w5,0)+'</b></span><span>近10年 <b>'+moodFmt(w10,0)+'</b></span></div>'+
      '<div style="margin-top:4px">窗口分位的含义：把当前情绪分放回近 3/5/10 年的情绪分序列中，它分别排在第 <b>'+moodFmt(w3,0)+'/'+moodFmt(w5,0)+'/'+moodFmt(w10,0)+'</b> 位（越高＝相对该窗口越乐观）；当前读数相对近三年处于 <b>'+rel3+'</b>。'+dTxt+
      ' <span class="warn">口径提醒：</span>当前情绪分 <b>'+moodFmt(s,0)+'</b> 是<b>绝对水平</b>（0=极悲观、100=极乐观），窗口分位是<b>相对排名</b>，两者不是同一量纲、不能相减；卡片「全历史」格子显示的是<b>原始值</b>的 expanding 分位'+(rev?'（本卡为反向指标，方向与窗口分位相反）':'')+'，同样不可与窗口分位横向比较。跨时代比较请统一用分位、并留意指标中枢漂移。</div>',false);
    // 3) 近期变化
    if(h.length>2){
      var n=Math.min(20,h.length-1), a=h[h.length-1-n], b=h[h.length-1];
      var dv=Number(b.value)-Number(a.value);
      var rel=(isFinite(Number(a.value))&&Math.abs(Number(a.value))>0.01)?dv/Math.abs(Number(a.value))*100:null;
      var dp=(a.pct!=null&&b.pct!=null)?Number(b.pct)-Number(a.pct):null;
      var step=p.freq==="monthly"?"20 个月度观测点（约 20 个月）":(p.freq==="weekly"?"20 个周度观测点（约 20 周）":"20 个日度观测点（约 20 个交易日）");
      var mag=rel!=null?Math.abs(rel):Math.abs(dv);
      var dir=mag<1?"基本走平":(dv>0?"上行":"下行");
      add("近期变化 · 看方向不看单点",
        '最近 '+step+'：原始值由 <b>'+moodFmt(a.value,2)+unit+'</b> 变为 <b>'+moodFmt(b.value,2)+unit+'</b>，'+
        '绝对变化 <b>'+(dv>=0?"+":"")+moodFmt(dv,2)+unit+'</b>'+(rel!=null?'（相对 '+(rel>=0?"+":"")+moodFmt(rel,1)+'%）':'')+'，判断为 <b>'+dir+'</b>；'+
        '同期原始值历史分位 '+(a.pct==null?"—":moodFmt(a.pct,0))+' → '+(b.pct==null?"—":moodFmt(b.pct,0))+
        (dp==null?'':'（'+(dp>=0?"+":"")+moodFmt(dp,1)+' 个百分点）')+'。'+
        ' 单点跳变常由数据源发布节奏或消息面造成，请结合曲线形态与更平滑的辅助线判断。',false);
    }
    // 4) 历史区间位置
    if(h.length){
      var mn=Infinity,mx=-Infinity;
      for(var i=0;i<h.length;i++){ var v=Number(h[i].value); if(!isFinite(v)) continue; if(v<mn)mn=v; if(v>mx)mx=v; }
      if(isFinite(mn)&&isFinite(mx)){
        var pos=(mx>mn)?(cur-mn)/(mx-mn)*100:50;
        var dHi=(mx!==0)?(mx-cur)/Math.abs(mx)*100:null;
        add("历史区间位置 · 与分位不是一回事",
          '全历史原始值区间 <b>'+moodFmt(mn,2)+' ~ '+moodFmt(mx,2)+unit+'</b>，当前值落在区间的 <b>'+moodFmt(pos,1)+'%</b> 位置（0%=历史最低、100%=历史最高）'+
          (dHi!=null?'，距历史最高约 '+moodFmt(Math.abs(dHi),1)+'%（相对最高值）':'')+'。'+
          ' 注意：区间位置按<b>数值距离</b>算，会被极端值拉长；卡片分位按<b>排序名次</b>算，更稳健。两者不一致是正常的，判断极端程度以分位为准。',false);
      }
    }
    // 5) 同分位区间前瞻统计
    out.push(fwdSection(stats.fwdCalc(ctx.hs, h, pf, "pct", 7.5, p.__maxIx),"同分位区间","原始值历史分位",!!p.__asOf));
    // 6~8) 静态判读知识
    var d=text.DETAIL[k]||{};
    add("判读逻辑 · 这个指标在衡量什么",d.logic||"请结合卡片下方的指标说明与数据源理解该指标的构造与方向。",true);
    var rs=hook("researchSection", k, p);
    if(rs) add("研究校验 · 这张卡能不能做赔率/IC 检验",rs,false);
    add("联动观察 · 该和哪些卡片一起看",d.cross||"建议与本页其他宽度/估值/资金类卡片交叉验证，避免单一指标下结论。",false);
    add("使用边界 · 常见误读",'<span class="warn">注意：</span>'+(d.caveat||"分位为全历史 expanding 口径，随数据更新会小幅变化；极值可长期钝化，不等于立刻反转。所有卡片仅供研究参考，不构成投资建议。"),false);
    return out;
  }

  // 综合情绪分的详细解读：构成明细 + 当前位置 + 同分数区间的历史表现
  // ctx={date} 为回放：历史截断到该日、各分项用快照、前瞻统计限定 PIT。
  function compSections(opt){
    var comp=ctx.data.composite||{}, date=opt&&opt.date, isRep=!!date;
    var ch=(comp.history||[]).slice(), cs=Number(comp.score)||50, cstate=comp.state||"中立";
    if(isRep){
      var cut=[]; for(var z=0;z<ch.length;z++){ if(ch[z].date<=date) cut.push(ch[z]); else break; }
      ch=cut;
      if(ch.length){ cs=Number(ch[ch.length-1].score)||0; cstate=stats.stateOf(cs); }
    }
    var out=[];
    if(isRep && !ch.length){
      return ['<div class="dsec full"><div class="dt">历史回放 · 当日无数据</div>'+esc(date)+' 早于综合情绪分历史起点，本页不生成该日的综合分解读。这是数据源起点差异，不是计算错误。</div>'];
    }
    if(isRep) out.push('<div class="dsec full"><div class="dt">历史回放 · point-in-time 重算，非当前数据</div>'+
      '当前综合分与 8 个分项均重算到 <b>'+esc(date)+'</b>：分项情绪分用各自<b>截至该日</b>的 expanding 分位，综合分取该周度历史点，前瞻统计只用该日之前已完结的样本。<span class="warn">判读规则仍是现行版本</span>，不是当天页面真实展示过的文案。</div>');
    var rows=[];
    ctx.order.forEach(function(k){
      var p=ctx.panels[k]; if(!p) return;
      var q=isRep?stats.snapshot(ctx.hs, k, p, date):p; if(!q) return;
      rows.push({name:p.name,value:q.value,unit:q.unit,score:Number(q.score),state:q.state,
                 flag:ctx.flags[k]||"精确",reverse:q.reverse===true});
    });
    rows.sort(function(a,b){ return a.score-b.score; });
    var lo=rows[0], hi=rows[rows.length-1];
    var t='<div class="dsec full"><div class="dt">这个分数怎么来的 · 8 个分项'+(isRep?esc(date)+' 读数':'当前读数')+'</div>'+
      '<table class="detail-tbl"><thead><tr><th>指标</th><th>当前值</th><th>情绪分</th><th>状态</th><th>方向</th><th>口径</th></tr></thead><tbody>';
    rows.forEach(function(r){
      t+='<tr><td>'+esc(r.name)+'</td><td>'+moodFmt(r.value,2)+esc(r.unit||"")+'</td><td><b>'+moodFmt(r.score,1)+'</b></td><td>'+esc(r.state)+'</td><td>'+(r.reverse?"反向":"正向")+'</td><td>'+esc(r.flag)+'</td></tr>';
    });
    t+='</tbody></table><div style="margin-top:5px">综合分 = 上述 8 个<b>情绪分</b>的加权平均 = <b>'+moodFmt(cs,1)+'</b>。'+
      (lo&&hi?'当前最悲观的是「'+esc(lo.name)+'」（'+moodFmt(lo.score,1)+'），最乐观的是「'+esc(hi.name)+'」（'+moodFmt(hi.score,1)+'）；两者差值 '+moodFmt(hi.score-lo.score,1)+' 分，'+
       (hi.score-lo.score>60?'说明各分项分歧很大，加权平均会掩盖单一极端信号。':'说明各分项方向相对一致。'):'')+
      ' 交易拥挤度、结构观察、顶底信号与共振板<b>均不计入</b>综合分。</div></div>';
    out.push(t);
    var pctNow=50;
    if(ch.length){
      var cnt=0; for(var i=0;i<ch.length;i++){ if(Number(ch[i].score)<=cs) cnt++; }
      pctNow=cnt/ch.length*100;
    }
    out.push('<div class="dsec"><div class="dt">'+(isRep?'当日位置':'当前位置')+'</div>'+
      '综合分 <b>'+moodFmt(cs,1)+'</b>（'+esc(cstate)+'），在截至'+(isRep?esc(date):'今日')+'的 <b>'+ch.length+'</b> 个周度历史点中处于 <b>'+moodFmt(pctNow,1)+'%</b> 分位；距中立线 50 有 <b>'+(cs>=50?"+":"")+moodFmt(cs-50,1)+'</b> 分。'+
      ' 分数越低＝情绪越悲观（常对应底部区域），越高＝越亢奋（常对应顶部区域）。</div>');
    var meta=comp.meta||{};
    out.push('<div class="dsec"><div class="dt">怎么读 · 使用边界</div>'+
      '综合分是<b>情绪温度计，不是择时信号</b>：① 8 项按权重加权（rp/magic 0.7、zzpgnh 0.8、其余 1.0），未做相关性去重，多个同源指标会互相强化，也可能稀释单一极端信号；② 4 项为代理/近似口径，方向参考为主；'+
      '③ 历史按「当日已有数据的指标加权」还原至 <b>'+esc(meta.history_start||"2000 年代")+'</b>，全部 '+moodFmt(meta.n_metrics||8,0)+' 项齐备自 <b>'+esc(meta.full_start||"—")+'</b> 起，早期口径与当前不完全可比；'+
      '④ 极值可长期钝化，低分不等于立刻反弹、高分不等于立刻见顶；⑤ 历史周频点与当前日度更新不同频。</div>');
    out.push(fwdSection(stats.fwdCalc(ctx.hs, ch, cs, "score", 7.5, isRep?stats.lastHsIdx(ctx.hs, date):null),"同分数区间","综合情绪分",isRep));
    return out;
  }

  // 扩展观察卡片统一渲染（结构观察 / 顶底信号共用），新增指标只需在 signal_order 或 macro_order 登记
  function extraCardHtml(k, p, group, tag, badge, opts){
    if(!p) return "";
    var h = "";
    h += '<div class="panel" data-panel="'+esc(k)+'" style="border-style:dashed" data-toc="'+escAttr(p.name)+'" data-toc-group="'+esc(group)+'" id="toc_'+k+'">';
    var freqTag = p.freq ? '<span class="ptag" style="margin-left:6px">'+(p.freq==="monthly"?"月频":(p.freq==="weekly"?"周频":esc(p.freq)))+'</span>' : '';
    h += '<div class="panel-hd"><div><div class="panel-name">'+esc(p.name)+'</div><div class="panel-tags"><span class="ptag exact">公开自算</span><span class="ptag proxy" style="margin-left:6px">'+esc(tag)+'</span>'+freqTag+staleTag(p,p.freq)+scaleBadge(k)+moodRoleBadge(p)+(hook("researchBadge", p.key, p) || "")+'</div></div>';
    h += '<span class="pstate" data-cell="badge" style="background:var(--bg-soft);color:var(--text-2)">'+esc(badge||group)+'</span></div>';
    h += '<div class="panel-body"><div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(p.value,2)+'</span><span class="u">'+esc(p.unit||"")+'</span></div>';
    // 麦克莱伦的 score_hint 在数据端写的是「短期买盘越强」，容易被读成当日涨跌家数；
    // 前端统一改成「动能」措辞（Python 端下次重建也会同步为新文案）。
    var scoreHint = hook("scoreHint", k, p) || "";
    h += '<div class="score-line">'+esc(p.score_label||"历史分位")+' <b style="color:var(--ink)" data-cell="score">'+moodFmt(p.pct_all,0)+'</b> / 100'+esc(scoreHint)+'</div></div>';
    h += '<div class="panel-pcts">';
    [["近3年",p.pct_3y],["近5年",p.pct_5y],["近10年",p.pct_10y],["全历史",p.pct_all]].forEach(function(it,n){
      h += '<div class="ppct" title="'+text.PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
    });
    h += '</div></div>';
    h += '<div class="pchart" id="pc_'+k+'"'+(k==="margin_index"?' style="height:300px"':'')+'></div>';
    if(k==="margin_index"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">上图：<b style="color:#d98a2b">平均维持担保比例(左,%)</b> 与 <b style="color:#4a90d9">上证综指(右,点)</b>；维保低于 240% 的时段指数线段<b style="color:#d94a3d">标红</b>，虚线为 240% 警戒线；下图：<b>安全垫缺口</b> = 近 3 年滚动中枢 − 当前担保比例(pp)，0 轴以上=安全垫偏薄/强平压力区，历史底部多在此出现峰值。<b>两图联动</b>：滚轮缩放或拖动任一图的滑块，另一图同步到同一时间窗口，鼠标悬停也共用同一根竖向准星。</div>';
      h += '<div class="pchart" id="pc_margin_index_sub" style="height:170px;margin-top:2px"></div>';
    }
    h += hook("chartNote", k) || "";
    h += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+(hook("interpretation", k, p) || "")+'</div>';
    if(p.aux_text) h += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px">'+esc(p.aux_text)+'</div>';
    h += (opts && opts.detailHtml) || "";
    h += '<div class="panel-desc">'+esc(p.desc||"")+'</div>';
    h += '<div class="panel-src">数据源：'+esc(p.source||"")+'</div>';
    h += '</div>';
    return h;
  }

  // 顶底共振信号板：多维度共振度 + 维度明细 + 前瞻收益胜率回测
  function turningHtml(T, fresh){
    if(!T || !T.current) return "";
    var c=T.current, th=T.thresholds||{}, lv=c.level||"mid";
    var hits=(T.dims||[]).filter(function(x){return x.is_bottom;}).length;
    var h="";
    h += '<div class="card" data-toc="顶底共振信号板" data-toc-group="顶底信号" id="toc_turning">';
    h += '<div class="sec-head"><span class="sec-title">顶底共振信号板</span><span class="sig-state '+esc(lv)+'">'+esc(c.state)+'</span></div>';
    h += '<div style="color:var(--text-3);font-size:11.5px;line-height:1.7">把 '+c.n_dims+' 个不同来源的序列统一成 fear 分位（0=极热/顶部，100=极冷/底部），统计处于极值的维度占比；再用「趋势确认」（顺势）与「底部反转确认」（回撤中止跌日）两套独立条件判断是否转向。数据截至 '+esc(T.data_date||"")+'。</div>';
    var tf = fresh || {lag:0, stale:false};
    h += '<div style="font-size:11px;color:'+(tf.stale?'var(--cau)':'var(--text-3)')+';margin:1px 0 8px">数据至 '+esc(T.data_date||"—")+' · 滞后 '+tf.lag+' 个交易日'+(tf.stale?' · <b>≥5 日：底部时点信号显著变弱</b>':'')+'</div>';
    h += '<div class="sig-kpis">';
    h += '<div class="sig-kpi"><div class="k">底部共振度</div><div class="v" style="color:var(--pos)">'+moodFmt(c.bottom_score,1)+'</div><div class="s">'+hits+' / '+c.n_valid+' 个有效维度触发极值 · 触发线 '+moodFmt(th.trigger,0)+'</div></div>';
    h += '<div class="sig-kpi"><div class="k">顶部共振度</div><div class="v" style="color:var(--cau)">'+moodFmt(c.top_score,1)+'</div><div class="s">维度 fear ≤ '+moodFmt(th.top_pct,0)+' 的占比 · 触发线 '+moodFmt(th.trigger,0)+'</div></div>';
    h += '<div class="sig-kpi"><div class="k">趋势确认</div><div class="v" style="color:var(--neu)">'+moodFmt(c.confirm,0)+' <span style="font-size:15px;color:var(--text-3)">/ 3</span></div><div class="s">指数20日动量转正 / 200日宽度5日回升 / NH-NL 5日回升 · <b>顺势，偏顶部</b></div></div>';
    h += '<div class="sig-kpi"><div class="k">底部确认</div><div class="v" style="color:var(--neu)">'+moodFmt(c.bottom_confirm,0)+' <span style="font-size:15px;color:var(--text-3)">/ 3</span></div><div class="s">回撤≥8% / 昨20日新低今收涨 / 缩量 · 反转核心 '+((c.bc_core===true)?'<b style="color:var(--pos)">已成立</b>':'未成立')+'</div></div>';
    h += '</div>';
    h += '<div class="panel-interp"><b>当前判断：</b>'+esc(c.state)+'。';
    if(c.level==="bottom"){
      h += '底部共振度已达 '+moodFmt(c.bottom_score,1)+'，说明「赔率」处在历史有利位置；趋势确认 '+moodFmt(c.confirm,0)+'/3、底部确认 '+moodFmt(c.bottom_confirm,0)+'/3。';
      if(c.bc_core===true){
        h += '<b>底部反转核心已成立</b>（回撤≥8% + 昨日创20日新低且今日收涨）：历史同组 20 日内出现精确底 45.8%（基准 31.3%）、区间底 58.3%（基准 29.8%），但它不保证不再破位，属于<b>左侧反转候选</b>，不是右侧买点。';
      }else{
        h += '底部反转核心尚未成立（需回撤≥8% 且昨日创20日新低、今日收涨）；趋势确认只说明价格/宽度在顺势修复，<b>不等于底部确认</b>。';
      }
    }
    else if(c.level==="top") h += '多维指标同时偏热，需关注结构风险与拥挤度变化。';
    else h += '各维度未形成一致极值，处于常态区间。';
    if(c.divergence_bottom) h += ' <span class="sig-flag">底部动能背离</span>指数创60日新低但宽度未同步创新低，抛压有衰竭迹象。';
    if(c.divergence_top) h += ' <span class="sig-flag top">顶部动能背离</span>指数创60日新高但宽度未同步创新高。';
    h += '</div>';
    var revs = (T.triggers||[]).filter(function(x){ return x.confirm_type==="底部反转"; });
    if(revs.length){
      var rv = revs[0];
      h += '<div style="font-size:11.5px;color:var(--text-2);margin-top:7px">最近底部反转触发：<b>'+esc(rv.date)+'</b>（底部共振 '+moodFmt(rv.bottom_score,1)+'，底部确认 '+rv.confirm+'/3）；此后 20 日 '+(rv.ret20==null?'<span style="color:var(--text-3)">未到期</span>':moodFmt(rv.ret20,2)+'%')+'。</div>';
    }
    h += '<div class="sig-chart" id="turningChart"></div>';
    h += '<div style="color:var(--text-3);font-size:11px;margin-top:2px">橙实线=底部共振度，蓝虚线=顶部共振度；灰色虚线为 '+moodFmt(th.trigger,0)+' 触发线。拖拽/滚轮可缩放。</div>';

    h += '<div class="sig-sub">维度明细（fear 分位：越高越接近底部）</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>维度</th><th>当前值</th><th>原始分位</th><th>fear</th><th>近5日</th><th>判定</th><th>数据末日</th></tr></thead><tbody>';
    (T.dims||[]).forEach(function(d){
      var cls=d.is_bottom?" class=\"hit\"":(d.is_top?" class=\"hit-top\"":"");
      var judge=d.masked?(d.masked_label||'已剔除·单边日'):(d.is_bottom?'底部极值':(d.is_top?'顶部极值':'中性'));
      h += '<tr'+cls+'><td>'+esc(d.name)+'</td><td>'+(d.value==null?"—":moodFmt(d.value,2)+esc(d.unit||""))+'</td><td>'+(d.pct==null?"—":moodFmt(d.pct,1))+'</td><td><b>'+(d.fear==null?"—":moodFmt(d.fear,1))+'</b></td><td>'+esc(d.trend||"—")+'</td><td class="'+(d.is_bottom?"dim-hit":(d.is_top?"dim-top":""))+'">'+judge+'</td><td>'+esc(d.last_date||"—")+'</td></tr>';
    });
    h += '</tbody></table></div>';

    h += '<div class="sig-sub">历史胜率回测（沪深300 前瞻收益，触发日按 '+moodFmt(th.gap,0)+' 交易日去重）</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>分组</th><th>样本数</th><th>20日胜率</th><th>20日均值</th><th>20日中位</th><th>60日胜率</th><th>60日均值</th></tr></thead><tbody>';
    (T.backtest||[]).forEach(function(b){
      h += '<tr><td>'+esc(b.label)+'</td><td>'+b.n+'</td><td>'+(b.win20==null?"—":moodFmt(b.win20,1)+"%")+'</td><td>'+(b.avg20==null?"—":moodFmt(b.avg20,2)+"%")+'</td><td>'+(b.med20==null?"—":moodFmt(b.med20,2)+"%")+'</td><td>'+(b.win60==null?"—":moodFmt(b.win60,1)+"%")+'</td><td>'+(b.avg60==null?"—":moodFmt(b.avg60,2)+"%")+'</td></tr>';
    });
    h += '</tbody></table></div>';
    var bt={}; (T.backtest||[]).forEach(function(b){ bt[b.key]=b; });
    function btTxt(key,n){ var b=bt[key]; return b ? (moodFmt(b["win"+n],1)+'% / '+moodFmt(b["avg"+n],2)+'%') : "—"; }
    h += '<div class="panel-interp" style="border-left-color:var(--neu)"><b>回测怎么读：</b>「底部极值未确认」组 60 日胜率/均值 '+btTxt("bottom_extreme",60)+'，高于基准，说明极值本身提供赔率；新「底部反转确认」（回撤≥8% + 昨日20日新低今收涨）20 日 '+btTxt("bottom_reversal",20)+'、60 日 '+btTxt("bottom_reversal",60)+'，优于基准但不及单纯极值组；旧「趋势确认」20 日 '+btTxt("bottom_confirm",20)+'、60 日 '+btTxt("bottom_confirm",60)+'，没有稳定超额——它是顺势/顶部确认，等它转正确认时最左侧修复段往往已过。顶部警戒样本很少，20 日仍常上涨（趋势惯性），60 日才转弱，说明顶部钝化比底部更常见。</div>';

    h += '<div class="sig-sub">最近触发日</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>日期</th><th>类型</th><th>底部共振</th><th>确认</th><th>此后20日</th><th>此后60日</th></tr></thead><tbody>';
    (T.triggers||[]).forEach(function(x){
      var f=function(v){ return v==null?'<span style="color:var(--text-3)">未到期</span>':(v>=0?'<span style="color:var(--cau)">+'+moodFmt(v,2)+'%</span>':'<span style="color:var(--pos)">'+moodFmt(v,2)+'%</span>'); };
      h += '<tr><td>'+esc(x.date)+'</td><td>'+esc(x.kind)+'</td><td>'+moodFmt(x.bottom_score,1)+'</td><td>'+x.confirm+'/3'+(x.confirm_type==='底部反转'?'<span style="font-size:10px;color:var(--pos)"> 反转</span>':'')+'</td><td>'+f(x.ret20)+'</td><td>'+f(x.ret60)+'</td></tr>';
    });
    h += '</tbody></table></div>';
    h += '<div class="note" style="margin-top:16px"><b>方法与局限：</b>'+esc(T.disclaimer||"")+' '+moodFmt(c.n_dims,0)+' 个维度为 ERP、破净率、200日宽度、NH-NL、换手率、PCR、两融增速、全A PB、股基3年年化、BIAS20、RSI14、阿姆氏 TRIN10、麦克莱伦摆动值（后两者由 build_arms.py 产出，缺失时自动跳过）；分位为全历史 expanding(min_periods='+moodFmt(th.min_hist,0)+')，月频数据最多前向填充45个交易日。需注意：低利率环境下 ERP 抬升可能来自债券收益率下行而非股票便宜；共振板 2026-11-20 由 11 维扩到 13 维，历史共振度与回测已重算，勿与此前数值直接比较。极端单边日（上涨家数占比 &lt;20% 或 &gt;80%）TRIN 会因家数比失真而机械偏低或偏高，该情形下的 TRIN 维度已剔除'+(T.masked_reason?'（当前：'+esc(T.masked_reason)+'）':'')+'，当前'+( (T.masked_dims||[]).length ? '剔除：'+esc((T.masked_dims||[]).join('、')) : '无剔除维度')+'；共振板分位统一用 2015 年起日历与 min_periods=250，与单卡全历史分位略有差异属口径不同。{@arms_sentence}，勿把 TRIN 高位一律读作「超卖底部」。</div>';
    h += '</div>';
    return h;
  }

  function backtestHtml(bt){
    if(!bt.hs || !bt.hs.n || !bt.hsBase) return "";
    var rows=[], cnt={"符合预期":0,"弱符合":0,"不显著":0,"弱相反":0,"方向相反":0,"样本不足":0};
    function metricFn(p){ var rev=p.reverse===true; return function(q){ return q.pct==null?null:(rev?100-q.pct:q.pct); }; }
    function run(name,h,valFn,grp){
      if(!h || !h.length) return;
      var low=stats.bucketReturns(bt.hs, h, valFn, 0, 35), high=stats.bucketReturns(bt.hs, h, valFn, 65, 101);
      var v=stats.btVerdict(low, high);
      cnt[v.t]=(cnt[v.t]||0)+1;
      rows.push({name:name,grp:grp,low:low,high:high,v:v});
    }
    bt.order.forEach(function(k){ if(bt.panels[k]) run(bt.panels[k].name,bt.panels[k].history,metricFn(bt.panels[k]),"分项"); });
    var mp=bt.data.macro_panels||{}, mo=bt.data.macro_order||Object.keys(mp);
    mo.forEach(function(k){ if(mp[k]) run(mp[k].name,mp[k].history,metricFn(mp[k]),"结构"); });
    var sp=bt.data.signal_panels||{}, so=bt.data.signal_order||Object.keys(sp);
    so.forEach(function(k){ if(sp[k]) run(sp[k].name,sp[k].history,metricFn(sp[k]),"顶底"); });
    if(bt.data.crowding_panel) run(bt.data.crowding_panel.name,bt.data.crowding_panel.history,metricFn(bt.data.crowding_panel),"拥挤度");
    if(bt.data.composite && bt.data.composite.history) run("综合情绪分",bt.data.composite.history,function(q){return Number(q.score);},"总览");
    var b20=bt.hsBase.r20, b60=bt.hsBase.r60;
    var h='<div class="card" data-toc="解读有效性后视回测" data-toc-group="说明" id="toc_backtest">';
    h+='<div class="sec-head"><span class="sec-title">解读有效性后视回测 · 这个体系的方向到底准不准</span><span style="color:var(--text-3);font-size:12px">本页实时计算 · 数据截至 '+esc(bt.data.data_date||"")+'</span></div>';
    h+='<div style="color:var(--text-2);font-size:12px;line-height:1.8">把每个指标历史上每一天的<b>当日情绪分</b>（由该日 expanding 分位得到，反向指标已翻转，<b>不含未来数据</b>）分成「悲观 &lt;35」与「亢奋 &gt;65」两组，按至少间隔 20 交易日去重、要求完整 60 日前瞻，统计此后 20 / 60 个交易日的沪深300收益。若解读体系的方向成立，<b>悲观组之后的收益应系统性高于亢奋组</b>。判定用「悲观组 − 亢奋组」60 日均收益<b>价差</b>：&gt;1pp 符合预期、0.5~1pp 弱符合、±0.5pp 内不显著、&lt;−0.5pp 弱相反、&lt;−1pp 方向相反。价差不受市场整体涨跌影响，比单独看绝对正负可靠；表中仍列出全历史基准供对照。</div>';
    h+='<div style="display:flex;flex-wrap:wrap;gap:7px;margin:11px 0 4px">';
    Object.keys(cnt).forEach(function(k){
      var col=(k==="符合预期"||k==="弱符合")?"var(--pos)":((k==="方向相反"||k==="弱相反")?"var(--cau)":"var(--text-3)");
      h+='<span style="border:1px solid var(--line);background:var(--bg-soft);border-radius:6px;padding:4px 9px;font-size:11.5px;color:var(--text-2)">'+esc(k)+' <b style="color:'+col+'">'+cnt[k]+'</b> 项</span>';
    });
    h+='<span style="border:1px solid var(--line);background:var(--bg-soft);border-radius:6px;padding:4px 9px;font-size:11.5px;color:var(--text-2)">共 <b>'+rows.length+'</b> 项 · 基准 '+b60.n+' 个样本 / 60日均 '+retHtml(b60.avg)+' / 胜率 '+moodFmt(b60.win,1)+'%</span></div>';
    h+='<div class="bt-scroll"><table class="backtest-tbl"><thead><tr><th>指标</th><th>类</th><th>悲观组 n</th><th>20日均</th><th>60日均</th><th>60日胜率</th><th>亢奋组 n</th><th>20日均</th><th>60日均</th><th>60日胜率</th><th>价差(60日)</th><th>方向判定</th></tr></thead><tbody>';
    rows.forEach(function(r){
      var L=r.low, H=r.high, dash='<span style="color:var(--text-3)">—</span>';
      function cell(st){ return st.n<1?dash:retHtml(st.avg); }
      h+='<tr><td>'+esc(r.name)+'</td><td style="color:var(--text-3)">'+esc(r.grp)+'</td>'+
        '<td>'+(L.r60.n||dash)+'</td><td>'+cell(L.r20)+'</td><td>'+cell(L.r60)+'</td><td>'+(L.r60.n?moodFmt(L.r60.win,1)+'%':dash)+'</td>'+
        '<td>'+(H.r60.n||dash)+'</td><td>'+cell(H.r20)+'</td><td>'+cell(H.r60)+'</td><td>'+(H.r60.n?moodFmt(H.r60.win,1)+'%':dash)+'</td>'+
        '<td>'+(isFinite(r.v.sp)?retHtml(r.v.sp):dash)+'</td><td class="'+r.v.c+'">'+esc(r.v.t)+'</td></tr>';
    });
    h+='<tr class="total"><td>全历史基准（每 20 交易日取样）</td><td>—</td><td>'+b60.n+'</td><td>'+retHtml(b20.avg)+'</td><td>'+retHtml(b60.avg)+'</td><td>'+moodFmt(b60.win,1)+'%</td><td colspan="6" style="text-align:left;color:var(--text-3);font-weight:400">价差 = 悲观组 60 日均 − 亢奋组 60 日均；任一组样本 &lt;8 记为样本不足</td></tr>';
    h+='</tbody></table></div>';
    h+='<div class="note" style="margin-top:12px"><b>怎么读 / 使用边界：</b>若不少指标落在「弱相反 / 方向相反」，通常不是计算错误，而是 A 股在中短期存在<b>动量/趋势延续</b>：情绪亢奋常出现在上涨中段而非末端，情绪悲观也常延续数月，均值回归未必在 60 个交易日内兑现——这正是后视镜要揭示的「解读适用边界」。对方向相反的指标，可用上方<b>历史回放</b>跳到它的极端日，看当天解读说了什么、之后指数实际怎么走，逐日核对而非只看汇总。<br>这是<b>方向一致性检验，不是策略回测</b>：① 分组阈值为本页设定、未经样本外检验；② 同一指标的相邻观测高度自相关，虽按 20 交易日去重，收益窗口仍重叠，显著性被高估；③ 未计交易成本、滑点与分红，宏观环境跨期不同；④ 分位为 expanding 口径，早期样本短、判定不稳定；⑤ 指标与指数收益之间并无因果关系，不能据「符合预期」直接推出可交易信号；⑥ 本表是<b>事后视角</b>（用全历史检验），而历史回放是<b>当日视角</b>（只用当时可得数据），两者互补但不可混为一谈；⑦ 数字随每次数据更新自动重算，无需 AI 参与；⑧ 本表固定为<b>事后全历史视角</b>，不随上方「历史回放」切换——回放是当日视角（只用当时可得数据），两者互补但不能混用。</div>';
    h+='</div>';
    return h;
  }

  // 展示标准 v1：只给粗粒度尺度，不给精确带宽（R2 已证明精确带不可移植）
  function scaleBadge(k){
    var H = root.HORIZON_PROFILE; if(!H || !H[k]) return "";
    var s = H[k], t, c, tip;
    if(s.regime === "状态依赖（方向反转）"){
      t = "尺度·状态依赖"; c = "proxy";
      tip = "高/低波动、均线上/下四种状态下 IC 方向相反：牛市偏动量、熊市偏反转，不能当单一方向信号";
    } else if(s.verdict === "可用尺度"){
      t = "尺度·长端" + (s.onset ? ("（起效 " + s.onset + " 日）") : ""); c = "exact";
      tip = "长端有效；微观与短周期已检验，无预测力";
    } else if(s.verdict === "待验证"){
      t = "尺度·长端（待验证）"; c = "proxy";
      tip = "剖面形状成立但未过严格显著，只能当假设";
    } else if(s.verdict === "效应可见·统计不可证"){
      t = "尺度·长端（弱证据）"; c = "proxy";
      tip = "|IC| 大，但循环平移零分布同样宽：慢变量与趋势共线，单市场无法区分";
    } else {
      t = "尺度·不明确"; c = "proxy";
      tip = "换任何周期都没有稳定结构";
    }
    return '<span class="ptag '+c+'" title="'+escAttr(tip)+'" style="margin-left:6px;cursor:help">'+esc(t)+'</span>';
  }

  // 2026-11-29 研究角色徽章：A=较稳锚，B=候选/位置，C=状态依赖/机械/弱，D=观察项/未入审计
  function moodRoleBadge(p){
    var r = p && p.research_role; if(!r) return "";
    var cls = r.level==="A" ? "exact" : (r.level==="B" ? "proxy" : "");
    var sty = r.level==="D"
      ? 'margin-left:6px;background:var(--bg-soft);color:var(--text-3);cursor:help'
      : (r.level==="C"
        ? 'margin-left:6px;background:var(--bg-soft);color:var(--text-2);cursor:help'
        : 'margin-left:6px;cursor:help');
    return '<span class="ptag '+cls+'" title="'+escAttr(r.note||"")+'" style="'+sty+'">'+esc(r.role)+'</span>';
  }

  // 各指标数据源发布节奏不同，标注真实末日；低频源用更宽的阈值，避免把「月频尚未发布」误报成故障
  function staleTag(p, freq){
    if(!p || !p.history || !p.history.length) return "";
    var last = p.history[p.history.length-1].date;
    var base = ctx.dataDate || last;
    var lag = Math.round((new Date(base+"T00:00:00") - new Date(last+"T00:00:00"))/86400000);
    var lim = freq==="monthly"?45:(freq==="weekly"?14:3);
    // data-asof 由 readiness.js 统一识别：末日==最新交易日时挂 .data-fresh 变醒目。
    // data-freq 让顶栏徽标区分「日频真实落后」与「周/月频天然滞后」，只有前者才
    // 压住「最新」绿标——否则破净率这类 T+1 慢源会让徽标和卡片日期自相矛盾。
    // 标红的滞后标签也带标记，但末日落后于基准日，扫描时不会被误标为最新。
    var fattr = ' data-freq="'+(freq||"daily")+'"';
    if(lag > lim){
      return '<span class="ptag" data-asof="'+esc(last)+'"'+fattr+' style="background:var(--cau-bg);color:var(--cau);margin-left:6px" title="'+(freq?"低频数据源":"该数据源发布较慢")+'，末日 '+esc(last)+'">数据至 '+esc(last)+' · 滞后'+lag+'天</span>';
    }
    return '<span data-asof="'+esc(last)+'"'+fattr+' style="color:var(--text-3);font-size:11px;margin-left:6px">数据至 '+esc(last)+'</span>';
  }

  var API = {
    init: init,
    factVal: factVal, expandFacts: expandFacts, escFacts: escFacts, retHtml: retHtml,
    fwdTable: fwdTable, fwdSection: fwdSection, diagSections: diagSections,
    compSections: compSections, extraCardHtml: extraCardHtml, turningHtml: turningHtml,
    backtestHtml: backtestHtml, scaleBadge: scaleBadge, moodRoleBadge: moodRoleBadge,
    staleTag: staleTag
  };
  return API;
});
