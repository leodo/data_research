/* 图表生命周期：统一 dispose/resize，避免切换筛选后实例累积。 */
function disposeAll(list){
  (list || []).forEach(function(c){ try{ c.dispose(); }catch(e){} });
  return [];
}
function resizeAll(list){
  (list || []).forEach(function(c){ try{ c.resize(); }catch(e){} });
}
/* 统一实例登记：新页面/新卡片优先用这个，避免各自维护一份 charts 数组。 */
var ChartRegistry = (function(){
  var list = [];
  return {
    add: function(c){ if(c) list.push(c); return c; },
    resize: function(){ resizeAll(list); },
    dispose: function(){ list = disposeAll(list); return list; },
    count: function(){ return list.length; }
  };
})();
