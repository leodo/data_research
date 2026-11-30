/* 图表生命周期：统一 dispose/resize，避免切换筛选后实例累积。 */
function disposeAll(list){
  (list || []).forEach(function(c){ try{ c.dispose(); }catch(e){} });
  return [];
}
function resizeAll(list){
  (list || []).forEach(function(c){ try{ c.resize(); }catch(e){} });
}
function assertShape(obj, keys){
  if(!obj) return false;
  for(var i=0;i<keys.length;i++){ if(obj[keys[i]]===undefined || obj[keys[i]]===null) return false; }
  return true;
}
/* 统一实例登记：newChartRegistry() 可给每个页面一个独立作用域；
 * 兼容数组用法（push/forEach/length/clear），便于旧页面平滑迁移。 */
function newChartRegistry(){
  var list = [];
  return {
    push: function(c){ if(c) list.push(c); return list.length; },
    forEach: function(fn){ return list.forEach(fn); },
    at: function(i){ return list[i]; },
    get length(){ return list.length; },
    clear: function(){ list = disposeAll(list); return list; },
    add: function(c){ if(c) list.push(c); return c; },
    resize: function(){ resizeAll(list); },
    dispose: function(){ list = disposeAll(list); return list; },
    count: function(){ return list.length; }
  };
}
var ChartRegistry = newChartRegistry();
