(function(){
  var theme=(function(){try{return localStorage.getItem('fg_theme')||'light';}catch(e){return 'light';}})();
  function apply(t){theme=t;document.documentElement.setAttribute('data-theme',t==='dark'?'dark':'light');
    try{localStorage.setItem('fg_theme',t);}catch(e){}
    var b=document.getElementById('themeToggle');
    if(b){b.querySelector('.tt-ico').textContent=t==='dark'?'☀':'◐';b.querySelector('.tt-label').textContent=t==='dark'?'浅色':'暗色';}}
  apply(theme);
  var tt=document.getElementById('themeToggle');
  if(tt) tt.onclick=function(){apply(theme==='dark'?'light':'dark');};
  function set(id,html){var e=document.getElementById(id);if(e)e.innerHTML=html;}
  var H=window.HOME_SUMMARY||{}, fg=H.fg||{}, mo=H.mood||{}, fu=H.futures||{}, cb=H.cb||{};
  if(fg.n!=null){
    set('fgStats','<div class="stat"><div class="k">指数数量</div><div class="v">'+fg.n+'</div></div>'+
      (fg.unavailable?'<div class="stat"><div class="k">暂缺</div><div class="v" style="color:var(--text-3);font-size:15px">'+fg.unavailable+' 个（隐波源故障）</div></div>':'')+
      '<div class="stat"><div class="k">最悲观指数</div><div class="v" style="color:var(--cau)">'+esc(fg.worst_name||'—')+' '+(fg.worst_value==null?'—':Number(fg.worst_value).toFixed(1))+'</div></div>');
  }
  if(mo.score!=null){
    set('moodStats','<div class="stat"><div class="k">综合情绪分</div><div class="v" style="color:var(--neu)">'+Number(mo.score).toFixed(1)+'</div></div>'+
      '<div class="stat"><div class="k">指标数量</div><div class="v">'+(mo.n_panels||0)+'</div></div>');
  }
  if(fu.total_net!=null){
    var ff=function(v){return (v>0?'+':'')+Number(v).toLocaleString('zh-CN');};
    var dir=function(v){return v<0?'净空':v>0?'净多':'平衡';};
    var mag=function(v){return Math.abs(Number(v)).toLocaleString('zh-CN');};
    // 与 futures.html 同一套词：净空/净多 × 增加/减少；0 或缺失写「持平」
    var fchg=Number(fu.total_net_chg);
    var shift=!isFinite(fchg)||fchg===0?'持平':(fu.total_net<0?(fchg>0?'净空减少':'净空增加'):(fchg>0?'净多增加':'净多减少'));
    set('futStats','<div class="stat"><div class="k">前20净持仓</div><div class="v" style="color:'+(fu.total_net<0?'var(--down)':'var(--up)')+'">'+dir(fu.total_net)+' '+mag(fu.total_net)+' 手</div></div>'+
      '<div class="stat"><div class="k">今日变化（'+shift+'）</div><div class="v" style="color:'+(fu.total_net_chg<0?'var(--down)':'var(--up)')+';font-size:15px">'+ff(fu.total_net_chg)+' 手</div></div>'+
      '<div class="stat"><div class="k">中信净持仓</div><div class="v" style="font-size:15px">'+dir(fu.citic_net)+' '+mag(fu.citic_net)+' 手</div></div>');
  }
  if(cb.count!=null){
    set('cbStats','<div class="stat"><div class="k">全市场</div><div class="v" style="color:#14b8a6">'+cb.count+' 只</div></div>'+
      '<div class="stat"><div class="k">中位溢价率</div><div class="v">'+Number(cb.mid_premium).toFixed(1)+'%</div></div>'+
      '<div class="stat"><div class="k">平均双低</div><div class="v">'+Number(cb.dblow).toFixed(1)+'</div></div>');
  }
  // 研究成效总览入口卡（2026-12-12）：已验证数与复考日期读 RESEARCH_CARDS meta；
  // 四法收敛叙述在卡片文案硬编码（来源 RESEARCH_VALIDITY_PLAN §6 + trial_log）。
  var RC=window.RESEARCH_CARDS||{}, rmeta=RC.meta||{}, rev=(rmeta.evidence||{}).confirmatory||{};
  var rfe=((rmeta.conditional||{}).first_evaluation||"").match(/20\d{2}-\d{2}-\d{2}/);
  if(rev.n_verified!=null){
    set('resStats','<div class="stat"><div class="k">已验证</div><div class="v">'+rev.n_verified+'</div></div>'+
      '<div class="stat"><div class="k">首次复考</div><div class="v" style="font-size:15px">'+(rfe?rfe[0]:'—')+'</div></div>');
  }
  if(H.as_of){var d=document.getElementById('topDate');if(d)d.textContent='数据至 '+H.as_of;}
})();
