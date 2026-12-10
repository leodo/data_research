/* 情绪面板纯统计函数（W6 Phase B）：从 web/mood.js 抽出的纯计算，行为等价。
 *
 * 浏览器：window.WB.mood.stats；Node：module.exports（供 node:test 直接 require）。
 * 无 DOM 依赖；日期/序列由调用方显式传入（页面在 mood.js 里绑定 D/HS 等上下文）。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) module.exports = factory();
  else {
    root.WB = root.WB || {};
    root.WB.mood = root.WB.mood || {};
    root.WB.mood.stats = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  // 日期串：禁止 toISOString（UTC+8 会退一天），与 web/lib/date.js 的 dayStr 同语义。
  function fmtDay(d){
    return d.getFullYear()+"-"+("0"+(d.getMonth()+1)).slice(-2)+"-"+("0"+d.getDate()).slice(-2);
  }

  function scoreOf(pct,rev){ return pct==null?null:(rev?100-pct:pct); }
  function stateOf(s){ return s==null?"数据不足":(s<=30?"积极":(s>=70?"谨慎":"中立")); }

  function med(a){ if(!a.length) return NaN; var s=a.slice().sort(function(x,y){return x-y;}); var m=s.length>>1; return s.length%2?s[m]:(s[m-1]+s[m])/2; }
  function rstat(a){
    if(!a.length) return {n:0,avg:NaN,med:NaN,win:NaN};
    var s=0,w=0; for(var i=0;i<a.length;i++){ s+=a[i]; if(a[i]>0) w++; }
    return {n:a.length,avg:s/a.length,med:med(a),win:w/a.length*100};
  }

  function hsIdx(hs, date){                 // 二分找 >= date 的第一个交易日
    if(!hs.n) return -1;
    var hit=hs.map[date];
    if(hit!==undefined) return hit;
    var lo=0, hi=hs.n-1, ans=-1;
    while(lo<=hi){ var mid=(lo+hi)>>1; if(hs.dates[mid]>=date){ ans=mid; hi=mid-1; } else lo=mid+1; }
    return ans;
  }

  function lastHsIdx(hs, date){
    var lo=0,hi=hs.n-1,ans=-1;
    while(lo<=hi){ var m=(lo+hi)>>1; if(hs.dates[m]<=date){ ans=m; lo=m+1; } else hi=m-1; }
    return ans;
  }

  function snapshot(hs, k, p, date){
    if(!p || !p.history || !p.history.length || !date) return null;
    var h=p.history, lo=0, hi=h.length-1, i=-1;
    while(lo<=hi){ var m=(lo+hi)>>1; if(h[m].date<=date){ i=m; lo=m+1; } else hi=m-1; }
    if(i<0) return null;
    var pt=h[i], rev=p.reverse===true, s=scoreOf(pt.pct,rev), sub=h.slice(0,i+1);
    function winPct(years){
      if(s==null) return null;
      var cut=(parseInt(date.slice(0,4),10)-years)+date.slice(4);
      var a=[],q;
      for(q=0;q<sub.length;q++){
        if(sub[q].pct==null || sub[q].date<cut) continue;
        a.push(scoreOf(sub[q].pct,rev));
      }
      if(a.length<20) return null;
      var c=0; for(q=0;q<a.length;q++) if(a[q]<=s) c++;
      return c/a.length*100;
    }
    return {key:k,name:p.name,unit:p.unit,value:pt.value,pct_all:pt.pct,score:s,
            state:stateOf(s),pct_3y:winPct(3),pct_5y:winPct(5),pct_10y:winPct(10),
            reverse:rev,history:sub,freq:p.freq,desc:p.desc,source:p.source,
            auxiliary:p.auxiliary,
            n_history:p.n_history,history_step:p.history_step,
            __asOf:date,__maxIx:lastHsIdx(hs, date)};
  }

  // 全历史基准：每 20 个交易日取一个样本，避免与自身过度重叠；样本不足 61 点返回 null。
  function hsBase(hs){
    if(!hs || hs.n<61) return null;
    var a20=[],a60=[];
    for(var i=0;i+60<hs.n;i+=20){
      a20.push((hs.vals[i+20]/hs.vals[i]-1)*100);
      a60.push((hs.vals[i+60]/hs.vals[i]-1)*100);
    }
    return {r20:rstat(a20),r60:rstat(a60)};
  }

  function rangeData(h, range, dataDate){
    if(!h || !h.length) return [];
    if(range==="all") return h;
    var yrs={"3y":3,"5y":5,"10y":10}[range];
    if(!yrs) return h;
    var base=new Date((dataDate||h[h.length-1].date)+"T00:00:00");
    base.setFullYear(base.getFullYear()-yrs);
    var cut=fmtDay(base);
    var out=h.filter(function(x){ return x.date>=cut; });
    return out.length>=5?out:h;
  }

  function fwdCalc(hs, points, cur, key, band, maxIx){
    // maxIx：回放日对应的沪深300索引。回放时只允许「样本日+60交易日 ≤ 回放日」的
    // 已完结样本参与，否则等于偷看未来，就不是那一天的解读了。
    band=band||7.5;
    if(!hs.n || !points || !points.length || !isFinite(cur))
      return {ok:false,reason:"缺少沪深300收盘价序列或面板历史"};
    var a20=[],a60=[],last=-1e9,firstD="",lastD="";
    for(var i=0;i<points.length;i++){
      var raw=points[i][key];
      if(raw==null || raw==="" || points[i].date<hs.dates[0]) continue;  // 无分位 / 早于指数起点，不参与
      var v=Number(raw);
      if(!isFinite(v) || Math.abs(v-cur)>band) continue;
      var ix=hsIdx(hs, points[i].date);
      if(ix<0 || ix+60>=hs.n || (maxIx!=null && ix+60>maxIx) || ix-last<20) continue;
      a20.push((hs.vals[ix+20]/hs.vals[ix]-1)*100);
      a60.push((hs.vals[ix+60]/hs.vals[ix]-1)*100);
      if(!firstD) firstD=points[i].date;
      lastD=points[i].date; last=ix;
    }
    if(a20.length<8) return {ok:false,n:a20.length,reason:"样本不足"};
    return {ok:true,n:a20.length,r20:rstat(a20),r60:rstat(a60),first:firstD,last:lastD,
            lo:Math.max(0,cur-band),hi:Math.min(100,cur+band)};
  }

  function bucketReturns(hs, h, valFn, lo, hi){
    var a20=[],a60=[],last=-1e9;
    for(var i=0;i<h.length;i++){
      var s=valFn(h[i]);
      if(s==null || !isFinite(s) || !(s>=lo && s<hi) || h[i].date<hs.dates[0]) continue;
      var ix=hsIdx(hs, h[i].date);
      if(ix<0 || ix+60>=hs.n || ix-last<20) continue;
      a20.push((hs.vals[ix+20]/hs.vals[ix]-1)*100);
      a60.push((hs.vals[ix+60]/hs.vals[ix]-1)*100);
      last=ix;
    }
    return {r20:rstat(a20),r60:rstat(a60)};
  }

  function btVerdict(low,high){
    if(low.r60.n<8 || high.r60.n<8) return {t:"样本不足",c:"bt-flat",sp:NaN};
    // 用「悲观组 − 亢奋组」价差判定，比各自与基准比较更稳健：不受市场整体
    // 涨跌、样本期落在牛市还是熊市影响，直接检验方向本身是否成立。
    var sp=low.r60.avg-high.r60.avg;
    if(sp>1) return {t:"符合预期",c:"bt-good",sp:sp};
    if(sp>0.5) return {t:"弱符合",c:"",sp:sp};
    if(sp<-1) return {t:"方向相反",c:"bt-bad",sp:sp};
    if(sp<-0.5) return {t:"弱相反",c:"",sp:sp};
    return {t:"不显著",c:"bt-flat",sp:sp};
  }

  function recentYearsStart(dates, years){
    if(!dates || dates.length < 2) return 0;
    years = years || 2;
    var last = new Date(dates[dates.length-1]+"T00:00:00");
    if(isNaN(last.getTime())) return 0;
    var cut = new Date(last.getTime());
    cut.setFullYear(cut.getFullYear() - years);
    var cutStr = cut.getFullYear()+"-"+("0"+(cut.getMonth()+1)).slice(-2)+"-"+("0"+cut.getDate()).slice(-2);
    var i = 0;
    while(i < dates.length && dates[i] < cutStr) i++;
    if(i <= 0) return 0;
    if(i >= dates.length-1) i = dates.length-2;
    return i / dates.length * 100;
  }

  function dataZoomOpt(cfg, cssVar){
    cfg = cfg || {};
    var fm = cfg.filterMode || "filter";
    var start = (cfg.start===undefined) ? 0 : cfg.start;
    var slider = cssVar("--chart-axis-line")||"#e8e8e8";
    var handle = cssVar("--brand")||"#ff4713";
    var txt = cssVar("--chart-axis-label")||"#8c8c8c";
    return [
      {type:"inside", xAxisIndex:0, filterMode:fm, start:start, zoomOnMouseWheel:true, moveOnMouseMove:true, moveOnMouseWheel:false},
      {type:"slider", xAxisIndex:0, filterMode:fm, start:start, height:18, bottom:cfg.bottom||8, borderColor:slider,
       backgroundColor:"transparent", fillerColor:(handle+"22"), handleStyle:{color:handle},
       dataBackground:{lineStyle:{color:slider,opacity:.6},areaStyle:{color:slider,opacity:.15}},
       selectedDataBackground:{lineStyle:{color:handle},areaStyle:{color:handle+"33"}},
       textStyle:{color:txt,fontSize:10}, brushSelect:false}
    ];
  }

  function mccLevel(p){
    var aux=(p&&p.auxiliary)||[], h=(p&&p.history)||[], arr=[], last=null, i;
    // 以「当前显示的那个观测点」为准（首页用降采样 history，回放时未必等于回放日），
    // 保证净广度与摆动值取同一天，而不是一个用快照日、一个用回放日。
    var asOf=h.length?h[h.length-1].date:"";
    for(i=0;i<aux.length;i++){
      var d=aux[i].date, v=Number(aux[i].net_pct);
      if(asOf && d>asOf) break;
      if(!isFinite(v)) continue;
      arr.push(v); last=v;
    }
    if(last==null || arr.length<20) return null;
    var c=0; for(i=0;i<arr.length;i++){ if(arr[i]<=last) c++; }
    return {value:last,pct:c/arr.length*100,date:asOf};
  }

  function turningFresh(T, calendar){
    var last = T && T.data_date;
    if(!last) return {lag:0, stale:false};
    var cal = calendar || [], lag = 0;
    for(var i=0;i<cal.length;i++){ if(cal[i][0] > last) lag++; }
    return {lag:lag, stale:lag>=5};
  }

  return {
    scoreOf: scoreOf, stateOf: stateOf, med: med, rstat: rstat,
    hsIdx: hsIdx, lastHsIdx: lastHsIdx, snapshot: snapshot, hsBase: hsBase,
    rangeData: rangeData, fwdCalc: fwdCalc, bucketReturns: bucketReturns,
    btVerdict: btVerdict, recentYearsStart: recentYearsStart, dataZoomOpt: dataZoomOpt,
    mccLevel: mccLevel, turningFresh: turningFresh
  };
});
