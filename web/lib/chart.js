/* 图表生命周期：统一 dispose/resize，避免切换筛选后实例累积。 */
function disposeAll(list){
  (list || []).forEach(function(c){ try{ c.dispose(); }catch(e){} });
  return [];
}
function resizeAll(list){
  (list || []).forEach(function(c){ try{ c.resize(); }catch(e){} });
}
