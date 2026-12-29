/* 侧栏唯一来源：14 页共用；HTML 里的旧侧栏只作无 JS 兜底。 */
(function () {
  "use strict";
  var NAV = [
    { title: "工作台", items: [["index.html", "◈", "首页"], ["refresh.html", "◷", "更新说明"], ["storage.html", "▤", "数据体检"]] },
    { title: "市场数据", items: [
      ["futures.html", "⇄", "期指持仓"],
      ["futures_premium.html", "⇅", "期指升贴水"],
      ["etf.html", "▣", "宽基 ETF"],
      ["us.html", "◭", "暗盘行情"],
      ["cb.html", "◎", "可转债"]
    ] },
    { title: "工具指标", items: [
      ["indicators.html", "⚑", "恐贪指数"],
      ["mood.html", "◉", "情绪面板"],
      ["daily.html", "▦", "每日报告", "发布"],
      ["review.html", "◫", "每日复盘", "结算"],
      ["sector.html", "◧", "板块韭菜浓度"],
      ["vix.html", "∿", "VIX 面板"]
    ] },
    { title: "期权", items: [["option.html", "⌥", "波动率曲面"]] }
  ];
  function current() {
    var f = (location.pathname.split("/").pop() || "index.html").toLowerCase();
    return f || "index.html";
  }
  window.NAV = NAV;
  function render() {
    var side = document.querySelector("aside.sidebar");
    if (!side) return;
    var logo = side.querySelector(".logo");
    var toc = side.querySelector("#tocSide");
    side.innerHTML = "";
    if (logo) side.appendChild(logo);
    var last = null;
    NAV.forEach(function (g) {
      var group = document.createElement("div");
      group.className = "nav-group";
      var title = document.createElement("div");
      title.className = "nav-title";
      title.textContent = g.title;
      group.appendChild(title);
      g.items.forEach(function (it) {
        var a = document.createElement("a");
        a.className = "nav-item" + (it[0] === current() ? " active" : "");
        a.href = it[0];
        var ico = document.createElement("span");
        ico.className = "ico";
        ico.textContent = it[1];
        a.appendChild(ico);
        a.appendChild(document.createTextNode(" " + it[2]));
        // 角标标明「发布 / 结算」两视角，属于同一工作流而非两个重复入口。
        if (it[3]) {
          var tag = document.createElement("span");
          tag.className = "nav-tag";
          tag.textContent = it[3];
          a.appendChild(tag);
        }
        group.appendChild(a);
      });
      side.appendChild(group);
      last = group;
    });
    var active = side.querySelector(".nav-item.active");
    if (toc) {
      var host = active && active.parentNode ? active.parentNode : (last || side);
      host.appendChild(toc);
    }
    if (active && window.innerWidth <= 700) {
      try { active.scrollIntoView({ block: "nearest", inline: "nearest" }); } catch (e) {}
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", render);
  else render();
})();
