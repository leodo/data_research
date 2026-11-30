/* 共享 UI 小工具：只放跨页语义完全一致的实现。 */
function $(id){ return document.getElementById(id); }
function cssVar(name){
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function cv(name, fallback){
  var v = cssVar(name);
  return v || fallback;
}
function f(v, suffix){
  if(v === null || v === undefined || v === "" || (typeof v === "number" && !isFinite(v))) return "—";
  return String(v) + (suffix || "");
}
function kpi(k, v, unit, sub){
  return '<div class="kpi"><div class="k"><span>' + k + '</span></div><div class="v">' + v +
         (unit ? '<small>' + unit + '</small>' : '') + '</div><div class="s">' + sub + '</div></div>';
}
function stateColor(st){
  return st==="积极" ? cssVar("--pos") : (st==="谨慎" ? cssVar("--cau") : cssVar("--neu"));
}
