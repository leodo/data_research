/* 公共格式化/转义：新代码优先使用；页面内同名局部函数可逐步删除。 */
function esc(s){
  return String(s == null ? "" : s).replace(/[&<>"']/g, function(c){
    return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
  });
}
function escAttr(s){ return esc(s); }
function isNum(v){
  if(v === null || v === undefined || v === "") return false;
  return isFinite(Number(v));
}
function fmt(v, n){
  if(!isNum(v)) return "—";
  return Number(v).toFixed(n === undefined ? 2 : n);
}
function signed(v, n){
  if(!isNum(v)) return "—";
  var x = Number(v);
  return (x > 0 ? "+" : "") + x.toFixed(n === undefined ? 1 : n);
}
function pct(v, n){ return isNum(v) ? fmt(v, n === undefined ? 1 : n) + "%" : "—"; }
