/* 日期工具：禁止用 toISOString 做日期串运算（UTC+8 会退一天）。 */
function dayStr(d){
  var y = d.getFullYear();
  var m = ("0" + (d.getMonth() + 1)).slice(-2);
  var day = ("0" + d.getDate()).slice(-2);
  return y + "-" + m + "-" + day;
}
function shiftYears(dateStr, years){
  var p = String(dateStr).slice(0, 10).split("-");
  var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
  d.setFullYear(d.getFullYear() - years);
  return dayStr(d);
}
