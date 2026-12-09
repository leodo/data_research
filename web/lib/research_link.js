/**
 * 复盘页的研究行高亮：从 ?k=<canonical> 找到「研究审计」表的对应行。
 * 不依赖 review.js 的内部状态：等表格渲染后按 key 定位，失败静默（#audit 仍可滚动）。
 */
(function () {
  "use strict";
  function query(name) {
    var m = new RegExp("[?&]" + name + "=([^&]+)").exec(location.search || "");
    return m ? decodeURIComponent(m[1].replace(/\+/g, " ")) : "";
  }
  function findTable() {
    var tables = document.querySelectorAll("table");
    for (var i = 0; i < tables.length; i++) {
      var text = tables[i].textContent || "";
      if (text.indexOf("可检验性") >= 0 && text.indexOf("n_eff") >= 0) return tables[i];
    }
    return null;
  }
  function highlight() {
    var key = query("k");
    if (!key) return;
    var tries = 0;
    var timer = setInterval(function () {
      tries += 1;
      var table = findTable();
      if (table) {
        var spans = table.querySelectorAll("td span.src");
        for (var i = 0; i < spans.length; i++) {
          if ((spans[i].textContent || "").trim() !== key) continue;
          var tr = spans[i].closest("tr");
          if (tr) {
            tr.style.outline = "2px solid var(--brand-deep, #c0392b)";
            tr.style.outlineOffset = "-2px";
            tr.style.background = "var(--bg-soft, #fff7e6)";
            tr.scrollIntoView({ block: "center" });
          }
          clearInterval(timer);
          return;
        }
      }
      if (tries >= 50) clearInterval(timer);
    }, 100);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", highlight);
  else highlight();
})();
