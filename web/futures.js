/* 期指持仓页：CFFEX 前20会员净多空。
 * 数据由 workbench/pipeline/build_futures.py 生成到 data/futures_data.js。
 * 展示原则：先把「方向（净持仓）」和「动作（净变化）」分开，再看多空拆解与价仓关系。
 */
(function () {
  "use strict";
  var D = window.FUTURES_DATA;
  var PRODS = ["IF", "IH", "IC", "IM"];
  var state = { trend: "TOTAL", quad: "IF", seatProduct: "ALL", seatSort: "net_asc", seatQuery: "" };
  var charts = { flow: null, trend: null, quad: null };
  var REVIEW = { snap: null, idx: null, cache: {}, compare: 5, range: 120, loading: false, token: 0 };
  var reviewTimer = null;
  function isNum(v) { return v !== null && v !== undefined && v !== "" && isFinite(Number(v)); }
  function futuresNum(v, d) {
    d = d == null ? 0 : d;
    if (!isNum(v)) return "—";
    return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function sgn(v, d) {
    if (!isNum(v)) return "—";
    return (Number(v) > 0 ? "+" : "") + futuresNum(v, d == null ? 0 : d);
  }
  function futuresPct(v, d) {
    if (!isNum(v)) return "—";
    return sgn(v, d == null ? 2 : d) + "%";
  }
  function amt(v) {
    if (!isNum(v)) return "—";
    return sgn(v, 1) + " 亿";
  }
  function futuresCls(v) { return Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : ""; }

  function chgWord(net, chg) {
    if (!isNum(chg) || Number(chg) === 0) return "持平";
    if (Number(net) < 0) return Number(chg) < 0 ? "净空增加" : "净空减少";
    if (Number(net) > 0) return Number(chg) > 0 ? "净多增加" : "净多减少";
    return Number(chg) > 0 ? "转为净多" : "转为净空";
  }
  function chgTag(net, chg, text) {
    var w = text || chgWord(net, chg);
    var c = /净多增加|净空减少|转为净多/.test(w) ? "bull" : /净空增加|净多减少|转为净空/.test(w) ? "bear" : "mute";
    return '<span class="tag ' + c + '">' + esc(w) + "</span>";
  }
  function actionTag(a) {
    var c = /多增空减|只增多/.test(a) ? "bull" : /多减空增|只增空/.test(a) ? "bear"
      : /双增/.test(a) ? "warn" : "mute";
    return '<span class="tag ' + c + '">' + esc(a || "—") + "</span>";
  }
  function divTag(s) {
    var c = /背离|价涨仓空|价跌仓多/.test(s) ? "warn" : "neutral";
    return '<span class="pill ' + c + '">' + esc(s || "—") + "</span>";
  }
  function stanceOf(v) { return Number(v) > 0 ? "净多" : Number(v) < 0 ? "净空" : "平衡"; }
  /* 净持仓水平统一写成「净空 111,408」：方向词在前，避免把 −111,408 读成空单总量。 */
  function netLevel(v) {
    if (!isNum(v)) return "—";
    return stanceOf(v) + " " + futuresNum(Math.abs(Number(v)));
  }
  function netLevelHand(v) { return isNum(v) ? netLevel(v) + " 手" : "—"; }
  /* 净变化的方向词：净空/净多 × 增加/减少（净变化 = 多单变化 − 空单变化）。
   * 「增加」= 净持仓绝对值变大（离 0 更远），「减少」= 绝对值变小（趋向平衡）。
   * 2026-12-04 由「扩大/收窄」改为「增加/减少」：与「多单变化 / 空单变化」同一套动词，
   * 少一层行话；语义与四态一一对应，这两种实现（chgWord / shiftWord）必须保持一致。 */
  function shiftWord(net, chg) {
    if (!isNum(chg) || Number(chg) === 0) return "净持仓持平";
    var n = Number(net), c = Number(chg);
    if (n < 0) return c > 0 ? "净空减少" : "净空增加";
    if (n > 0) return c > 0 ? "净多增加" : "净多减少";
    return c > 0 ? "转为净多" : "转为净空";
  }
  function changePhrase(net, chg) {
    if (!isNum(chg) || Number(chg) === 0) return "净持仓持平";
    return shiftWord(net, chg) + " " + futuresNum(Math.abs(Number(chg))) + " 手";
  }
  function grossPair(o) {
    if (!o || !isNum(o.long_oi) || !isNum(o.short_oi)) return "";
    return "空单 " + futuresNum(o.short_oi) + " − 多单 " + futuresNum(o.long_oi);
  }
  function balanceBar(long, short) {
    if (!isNum(long) || !isNum(short) || Number(long) + Number(short) <= 0) return "";
    var l = Number(long), s = Number(short), tot = l + s;
    return '<div class="bal"><div class="bal-bar">' +
      '<i class="b-long" style="width:' + (l / tot * 100).toFixed(2) + '%"></i>' +
      '<i class="b-short" style="width:' + (s / tot * 100).toFixed(2) + '%"></i></div>' +
      '<div class="bal-lab"><span class="up">多单 ' + futuresNum(l) + ' 手</span>' +
      '<span class="down">空单 ' + futuresNum(s) + ' 手</span></div></div>';
  }
  function histDates() { return (D && D.history && D.history.date) || []; }
  function activeIdx() {
    var n = histDates().length;
    return REVIEW.idx == null ? n - 1 : REVIEW.idx;
  }
  function activeN() { return Math.max(1, activeIdx() + 1); }
  function activeData() {
    if (REVIEW.snap) return REVIEW.snap;
    return { date: D.meta.date, summary: D.summary, products: D.products,
             members: D.members, movers: D.movers };
  }
  function histSlice(h) {
    var end = activeIdx() + 1, out = {};
    Object.keys(h || {}).forEach(function (k) {
      out[k] = Array.isArray(h[k]) ? h[k].slice(0, end) : h[k];
    });
    return out;
  }
  function productSpark(p) {
    var h = D.products[p] && D.products[p].history;
    if (!h || !h.net) return [];
    return h.net.slice(0, activeIdx() + 1);
  }
  function pctState(p) {
    if (!isNum(p)) return ["—", "mute"];
    if (Number(p) >= 70) return ["偏多", "bull"];
    if (Number(p) <= 30) return ["偏空", "bear"];
    return ["中性", "mute"];
  }
  function topProducts(by, n) {
    var arr = Object.keys(by || {}).map(function (k) { return [k, by[k]]; })
      .sort(function (a, b) { return Math.abs(b[1]) - Math.abs(a[1]); });
    return arr.slice(0, n || 2).map(function (x) { return x[0] + " " + sgn(x[1]); }).join(" · ");
  }

  /* ---------------- 迷你走势 ---------------- */
  function futuresSpark(values, color) {
    var v = (values || []).filter(isNum).slice(-60).map(Number);
    if (v.length < 2) return "";
    var lo = Math.min.apply(null, v.concat([0])), hi = Math.max.apply(null, v.concat([0]));
    var span = hi - lo || 1;
    var pts = v.map(function (x, i) {
      var px = i / (v.length - 1) * 100;
      var py = 34 - (x - lo) / span * 30 - 2;
      return px.toFixed(2) + "," + py.toFixed(2);
    }).join(" ");
    var area = "0,34 " + pts + " 100,34";
    return '<svg class="spark" viewBox="0 0 100 34" preserveAspectRatio="none" aria-hidden="true">' +
      '<polygon points="' + area + '" fill="' + color + '" opacity=".08"></polygon>' +
      '<polyline points="' + pts + '" fill="none" stroke="' + color + '" stroke-width="1.4" ' +
      'stroke-linejoin="round" stroke-linecap="round"></polyline></svg>';
  }

  /* ---------------- 顶部总览 ---------------- */
  function renderSummary() {
    var A = activeData(), s = A.summary;
    if (!s) return;
    var pctv = isNum(s.net_pct) ? Math.max(0, Math.min(100, s.net_pct)) : 50;
    var noteBits = [];
    noteBits.push("前20合计" + netLevel(s.total_net) + " 手");
    noteBits.push("较上一披露日" + changePhrase(s.total_net, s.total_net_chg));
    if (s.citic_share != null) noteBits.push("中信占前20" + (s.total_net < 0 ? "净空" : "净多") +
      "的 " + futuresNum(s.citic_share, 1) + "%" + (isNum(s.citic_net_pct) ? "（近" + futuresNum(activeN()) + "日 " +
      futuresNum(s.citic_net_pct, 1) + "% 分位）" : ""));
    noteBits.push("国泰君安" + netLevel(s.gtja_net) + " 手");
    var ifp = (A.products && A.products.IF) ? A.products.IF.price_chg_pct : null;
    var div = s.price_net_div && s.price_net_div !== "—" ? "；IF " + futuresPct(ifp) +
      "，呈「" + s.price_net_div + "」" : "";
    $("heroNote").innerHTML = "<b>" + esc(A.date) + "</b> · " + esc(noteBits.join("，")) + esc(div) + "。";

    var hasGross = isNum(s.total_long) && isNum(s.total_short);
    function memberRow(name, net, chg) {
      var chgTxt = changePhrase(net, chg);
      return '<div class="row"><span class="nm">' + esc(name) + '</span><span>' +
        '<span class="num ' + futuresCls(net) + '">' + esc(netLevel(net)) + '</span>' +
        '<span class="chg ' + futuresCls(chg) + '" title="较上一披露日 ' + esc(chgTxt) + '">较上日 ' + esc(chgTxt) + '</span>' +
        '</span></div>';
    }
    $("summary").innerHTML =
      '<div class="box">' +
        '<div class="k">前20合计净持仓</div>' +
        '<div class="v ' + futuresCls(s.total_net) + '" title="净持仓 ' + sgn(s.total_net) + ' 手' +
          (hasGross ? '（' + esc(grossPair({ long_oi: s.total_long, short_oi: s.total_short })) + '）' : '') + '">' +
          esc(netLevel(s.total_net)) + '<small>手</small></div>' +
        (hasGross ? '<div class="net-eq">空单 ' + futuresNum(s.total_short) + ' − 多单 ' + futuresNum(s.total_long) +
          ' = ' + esc(netLevel(s.total_net)) + ' 手</div>' : '') +
        (hasGross ? balanceBar(s.total_long, s.total_short) : '') +
        '<div class="s">净名义 ' + amt(s.total_amt) + ' · 净持仓占比 ' + futuresPct(s.net_ratio) + '</div>' +
        '<div class="pctbar"><i style="left:' + pctv + '%"></i></div>' +
        '<div class="s">近' + futuresNum(activeN()) + '日分位 <b>' + futuresNum(s.net_pct, 1) + '%</b> · 历史位置 ' +
          '<span class="tag ' + pctState(s.net_pct)[1] + '">' + pctState(s.net_pct)[0] + '</span>' +
          '（0%=最空，100%=最多）</div>' +
      '</div>' +
      '<div class="box">' +
        '<div class="k">当日净变化 ' + chgTag(s.total_net, s.total_net_chg) + '</div>' +
        '<div class="v ' + futuresCls(s.total_net_chg) + '">' + (isNum(s.total_net_chg) ? futuresNum(Math.abs(s.total_net_chg)) : "—") + '<small>手</small></div>' +
        '<div class="s">多单变化 <b class="up">' + sgn(s.total_long_chg) + '</b> / 空单变化 <b class="down">' +
          sgn(s.total_short_chg) + '</b>（四品种合计）</div>' +
        '<div class="s">净变化 = 多单变化 − 空单变化 → <b class="' + futuresCls(s.total_net_chg) + '">' +
          esc(changePhrase(s.total_net, s.total_net_chg)) + '</b></div>' +
        '<div class="s">连续 <b>' + futuresNum(Math.abs(s.net_chg_streak || 0)) + '</b> 日' +
          (s.net_chg_streak ? esc(shiftWord(s.total_net, s.total_net_chg)) : "—") + '</div>' +
        '<div class="s">' + divTag(s.price_net_div) + ' IF 主力 ' + futuresPct(ifp) + '</div>' +
      '</div>' +
      '<div class="box">' +
        '<div class="rows-h"><span>会员</span><span>净持仓（手） / 较上日变化</span></div>' +
        '<div class="rows">' +
          memberRow("中信期货", s.citic_net, s.citic_net_chg) +
          memberRow("国泰君安", s.gtja_net, s.gtja_net_chg) +
          memberRow("其他前20会员", s.other_net, s.other_net_chg) +
        '</div>' +
        '<div class="s">中信' + (s.citic_net < 0 ? "净空" : "净多") + '分位 ' + futuresNum(s.citic_net_pct, 1) +
          '%' + (s.citic_share != null ? ' · 占前20 ' + futuresNum(s.citic_share, 1) + '%' : '') +
          ' · 国君' + (s.gtja_net < 0 ? "净空" : "净多") + '分位 ' + futuresNum(s.gtja_net_pct, 1) + '%</div>' +
      '</div>';
  }

  /* ---------------- 品种卡片 ---------------- */
  function futuresCard(p) {
    var x = activeData().products[p];
    if (!x) return "";
    var streak = Math.abs(x.net_chg_streak || 0);
    var streakTxt = streak ? "连续" + streak + "日" + chgWord(x.net_oi, x.net_chg) : "";
    return '<div class="prod-card" style="--pc:' + x.color + '">' +
      '<div class="prod-head"><div><span class="prod-code">' + esc(p) + '</span>' +
        '<span class="prod-name">' + esc(x.name) + '</span></div>' +
        '<div class="prod-px">' + esc(x.price_contract || "主力") + '<br><b>' + futuresNum(x.price, 1) + '</b> ' +
        '<span class="' + futuresCls(x.price_chg_pct) + '">' + futuresPct(x.price_chg_pct) + '</span></div></div>' +
      '<div class="prod-net"><span class="n ' + futuresCls(x.net_oi) + '" title="净持仓 ' + sgn(x.net_oi) + ' 手' +
        (grossPair(x) ? '（' + esc(grossPair(x)) + '）' : '') + '">' + esc(netLevel(x.net_oi)) + '<small>手</small></span>' +
        '<span class="amt">' + amt(x.net_amt) + '</span></div>' +
      '<div class="prod-chg"><span>日变化 <b class="' + futuresCls(x.net_chg) + '">' +
        (isNum(x.net_chg) ? futuresNum(Math.abs(x.net_chg)) : "—") + ' 手</b> ' +
        chgTag(x.net_oi, x.net_chg) + '</span><span class="sub2">多单 <b class="up">' + sgn(x.long_chg) +
        '</b> / 空单 <b class="down">' + sgn(x.short_chg) + '</b></span></div>' +
      '<div class="prod-mid">' +
        '<div class="m"><div class="k">多单 / TOP5</div><div class="v up">' + futuresNum(x.long_oi) +
          ' <span class="muted" style="font-size:10px">' + futuresNum(x.top5_long_share, 1) + '%</span></div></div>' +
        '<div class="m"><div class="k">空单 / TOP5</div><div class="v down">' + futuresNum(x.short_oi) +
          ' <span class="muted" style="font-size:10px">' + futuresNum(x.top5_short_share, 1) + '%</span></div></div>' +
      '</div>' +
      '<div class="prod-foot"><div class="foot-net">' +
        '中信 ' + esc(netLevel(x.citic.net_oi)) + ' <span class="' + futuresCls(x.citic.net_chg) + '">较上日 ' +
        esc(changePhrase(x.citic.net_oi, x.citic.net_chg)) + '</span><br>' +
        '国君 ' + esc(netLevel(x.gtja.net_oi)) + ' <span class="' + futuresCls(x.gtja.net_chg) + '">较上日 ' +
        esc(changePhrase(x.gtja.net_oi, x.gtja.net_chg)) + '</span></div>' +
        '<div class="tags">' + divTag(x.price_net_div) + (streakTxt ? '<span class="pill neutral">' + esc(streakTxt) + "</span>" : "") +
        '</div></div>' +
      futuresSpark(productSpark(p), x.color) +
      '<div class="s" style="margin-top:2px">净持仓分位 ' + futuresNum(x.net_pct, 1) + '% · 历史位置 ' +
        '<span class="tag ' + pctState(x.net_pct)[1] + '">' + pctState(x.net_pct)[0] + '</span>' +
        ' · 净持仓占比 ' + futuresPct(x.net_ratio) + '</div>' +
      "</div>";
  }

  function renderProducts() {
    $("productCards").innerHTML = PRODS.map(futuresCard).join("");
  }

  /* ---------------- 今日解读：按多空两侧机械拆解，不做观点推断 ---------------- */
  /* 净变化 = 多单变化 − 空单变化。同一净变化可能来自完全不同的一侧，卡片只描述"谁在动"。 */
  function interpAction(l, s) {
    var L = isNum(l) ? Number(l) : null, S = isNum(s) ? Number(s) : null;
    if (L === null || S === null) return "—";
    if (L > 0 && S > 0) return "双增";
    if (L < 0 && S < 0) return "双减";
    if (L > 0 && S < 0) return "多增空减";
    if (L < 0 && S > 0) return "多减空增";
    if (L > 0) return "只增多";
    if (L < 0) return "只减多";
    if (S > 0) return "只增空";
    if (S < 0) return "只减空";
    return "持平";
  }

  function interpWhy(l, s) {
    var L = Number(l) || 0, S = Number(s) || 0, d = L - S;
    if (!L && !S) return "两侧均未动";
    if (L > 0 && S > 0) return d > 0 ? "双增，多单多增 " + futuresNum(d) + " 手"
      : d < 0 ? "双增，空单多增 " + futuresNum(-d) + " 手" : "双增，两侧增量相同";
    if (L < 0 && S < 0) return d > 0 ? "双减，空单多减 " + futuresNum(d) + " 手"
      : d < 0 ? "双减，多单多减 " + futuresNum(-d) + " 手" : "双减，两侧减量相同";
    if (L > 0 && S < 0) return "多增空减（换手）";
    if (L < 0 && S > 0) return "多减空增（换手）";
    if (L > 0) return "仅多单增加 " + futuresNum(L) + " 手";
    if (L < 0) return "仅多单减少 " + futuresNum(-L) + " 手";
    if (S > 0) return "仅空单增加 " + futuresNum(S) + " 手";
    return "仅空单减少 " + futuresNum(-S) + " 手";
  }

  /* 回看模式下用同一份 history 的 PIT 切片，不引入之后的数据。 */
  function interpAgo(n) {
    var h = D.history, i = activeIdx();
    if (!h || !h.total_net || i - n < 0) return null;
    var a = h.total_net[i - n], b = h.total_net[i];
    return (isNum(a) && isNum(b)) ? Number(b) - Number(a) : null;
  }

  function interpShortChg() {
    var h = D.history, i = activeIdx();
    if (!h || !h.net_short || i <= 0) return null;
    var a = h.net_short[i - 1], b = h.net_short[i];
    return (isNum(a) && isNum(b)) ? Number(b) - Number(a) : null;
  }

  function renderInterpret() {
    var el = $("interpBody");
    if (!el) return;
    var A = activeData(), s = A.summary || {}, P = A.products || {};
    if (!isNum(s.total_net)) {
      el.innerHTML = '<div class="note">当日没有可拆解的持仓数据。</div>';
      return;
    }
    var net = Number(s.total_net), chg = Number(s.total_net_chg) || 0;
    var lc = isNum(s.total_long_chg) ? Number(s.total_long_chg) : 0;
    var sc = isNum(s.total_short_chg) ? Number(s.total_short_chg) : 0;
    var dom = Math.max(Math.abs(lc), Math.abs(sc));
    var sig;
    if (!dom) sig = "两侧均无变化";
    else if (Math.abs(chg) > dom * 1.2) sig = "净变化超过任一侧变动，来自一增一减的换手";
    else if (Math.abs(chg) < dom * 0.15) sig = "净变化仅相当于较大一侧变动的 " + Math.round(Math.abs(chg) / dom * 100) + "%，属多空对开，净方向信息弱";
    else sig = "净变化约为较大一侧变动的 " + Math.round(Math.abs(chg) / dom * 100) + "%";

    var lead = "<b>" + esc(A.date || s.date || "") + "</b> 前20合计 <b>" + esc(netLevelHand(net)) + "</b>（净持仓占比 " +
      futuresPct(s.net_ratio) + "），较上日 <b>" + esc(changePhrase(net, chg)) + "</b>；多单 <b>" + sgn(lc) +
      "</b>、空单 <b>" + sgn(sc) + "</b>（" + esc(interpWhy(lc, sc)) + "）。" + esc(sig) + "。";

    var rows = "", chgs = [], divs = [];
    ["IF", "IH", "IC", "IM"].forEach(function (p) {
      var o = P[p];
      if (!o) return;
      if (isNum(o.net_chg)) chgs.push(Number(o.net_chg));
      if (o.price_net_div) divs.push(o.price_net_div);
      rows += "<tr><td><b>" + p + "</b><span class='sub'>" + esc(o.name) + " · 主力 " + futuresPct(o.price_chg_pct) + "</span></td>" +
        "<td>" + esc(netLevel(o.net_oi)) + "</td>" +
        "<td class='" + futuresCls(o.net_chg) + "'>" + esc(changePhrase(o.net_oi, o.net_chg)) + "</td>" +
        "<td class='up'>" + sgn(o.long_chg) + "</td>" +
        "<td class='down'>" + sgn(o.short_chg) + "</td>" +
        "<td>" + actionTag(interpAction(o.long_chg, o.short_chg)) + "</td>" +
        "<td>" + esc(o.price_net_div || "—") + "</td></tr>";
    });

    var same = chgs.length && chgs.every(function (v) { return v > 0; }) ? 1
      : chgs.length && chgs.every(function (v) { return v < 0; }) ? -1 : 0;
    var agree = same === 1 ? "四品种净变化同向，全部往净多端走（净空减少 / 净多增加），跨品种一致性较高"
      : same === -1 ? "四品种净变化同向，全部往净空端走（净空增加 / 净多减少），跨品种一致性较高"
        : "品种间净变化方向分化，单看合计会掩盖结构";

    var uniq = [];
    divs.forEach(function (d) { if (uniq.indexOf(d) < 0) uniq.push(d); });
    var divTxt = !uniq.length ? "—" : uniq.length === 1 ? "四品种均为「" + uniq[0] + "」" : "品种间不一致（" + uniq.join(" / ") + "）";

    var citic = Number(s.citic_net), gtja = Number(s.gtja_net), other = Number(s.other_net);
    var agoNs = [], ago = [];
    [5, 20, 60].forEach(function (n) {
      var d = interpAgo(n);
      if (d === null) return;
      agoNs.push(n);
      ago.push("<span style='display:inline-block'>" + n + " 日" + esc(changePhrase(net, d)) + "</span>");
    });

    var shortD = interpShortChg();
    var shortTxt = shortD === null ? "" : "，较上日" + (shortD < 0 ? "减少 " : shortD > 0 ? "增加 " : "持平 ") +
      (shortD === 0 ? "" : futuresNum(Math.abs(shortD)) + " 手");

    var streakProd = null;
    ["IF", "IH", "IC", "IM"].forEach(function (p) {
      var o = P[p];
      if (!o || !isNum(o.net_chg_streak) || Number(o.net_chg_streak) < 2) return;
      if (!streakProd || Number(o.net_chg_streak) > Number(streakProd.net_chg_streak)) streakProd = o;
    });

    var box1 = "<div class='interp-box'><h4>结构：空头在谁手里？</h4>" +
      "<div class='li'>中信 <b>" + esc(netLevelHand(citic)) + "</b>（较上日 " + esc(changePhrase(citic, s.citic_net_chg)) +
      "），占前20净空 <b>" + futuresNum(s.citic_share, 1) + "%</b></div>" +
      "<div class='li'>国泰君安 <b>" + esc(netLevelHand(gtja)) + "</b>（较上日 " + esc(changePhrase(gtja, s.gtja_net_chg)) + "）</div>" +
      "<div class='li'>其他前20 <b>" + esc(netLevelHand(other)) + "</b>（较上日 " + esc(changePhrase(other, s.other_net_chg)) + "）</div>" +
      "<div class='li'>净空席位合计 <b>" + futuresNum(s.net_short) + " 手 / " + futuresNum(s.net_short_n) +
      " 席</b>" + shortTxt + "：只加总净持仓为负的会员，避免多空互抵。</div></div>";

    var box2 = "<div class='interp-box'><h4>位置与价仓</h4>" +
      "<div class='li'>历史位置：近 <b>" + futuresNum(activeN()) + " 日</b>分位 <b>" + futuresNum(s.net_pct, 1) +
      "%</b>（0%=最空，100%=最多），z=" + futuresNum(s.net_z, 2) + "</div>" +
      "<div class='li'>连续性：<b>" + (s.net_chg_streak ? "连续 " + futuresNum(s.net_chg_streak) + " 日" + esc(shiftWord(net, chg)) : "无同向连续") + "</b>" +
      (streakProd ? "；" + streakProd.code + " 已连续 " + futuresNum(streakProd.net_chg_streak) + " 日" +
        esc(shiftWord(streakProd.net_oi, streakProd.net_chg)) + "（近 " + futuresNum(activeN()) + " 日分位 " +
        futuresNum(streakProd.net_pct, 1) + "%）" : "") + "</div>" +
      (ago.length ? "<div class='li'>较 " + agoNs.join(" / ") + " 个交易日前：" +
        ago.join("<span style='color:var(--text-3)'> · </span>") + "</div>" : "") +
      "<div class='li'>价仓（主力合约）：" + divTxt + "</div>" +
      "<div class='li'>按页面口径，" + (uniq.length === 1 && /价跌仓多|价涨仓空/.test(uniq[0])
        ? "属<b>背离</b>（价格与净持仓变化方向相反），不是反转信号" : "需结合价格方向逐品种看") + "。</div></div>";

    el.innerHTML = "<div class='interp-lead'>" + lead + "</div>" +
      "<div class='tbl-wrap' style='max-height:none;border:0'><table class='interp-table'><thead><tr>" +
      "<th>品种</th><th>净持仓</th><th>净变化</th><th>多单变化</th><th>空单变化</th><th>两侧</th><th>价仓</th></tr></thead><tbody>" +
      rows + "</tbody></table></div>" +
      "<div class='scroll-hint'>表格较宽，可左右滑动查看全部列</div>" +
      "<div class='note' style='margin-top:8px'>" + esc(agree) + "。净变化 = 多单变化 − 空单变化；「双增 / 双减」只描述两侧动作，不代表看多 / 看空。</div>" +
      "<div class='interp-grid' style='margin-top:12px'>" + box1 + box2 + "</div>" +
      "<div class='interp-note'><b>读法提醒</b> · 净变化只说明净暴露，可能来自多单也可能来自空单，不等于「新开多 / 新开空」 · " +
      "空头增加可能是套保 / 对冲（中性、雪球、期现套利），多头增加也可能是空头回补或现金替代 · " +
      "前20会员、逐合约加总、T 日盘后披露，上下榜与换月会造成跳变 · " +
      "当日变化取交易所「较上一交易日增减」，N 日累计为快照点位差，两者可能不完全相等 · 本卡为机械拆解，不构成观点或建议。</div>";
  }

  /* ---------------- 多空拆解 ---------------- */
  function renderFlowTable() {
    var rows = "", P = activeData().products;
    PRODS.forEach(function (p) {
      var x = P[p];
      if (!x) return;
      var items = [["前20合计", x], ["中信期货", x.citic], ["国泰君安", x.gtja], ["其他前20", x.other]];
      items.forEach(function (it, i) {
        var name = it[0], o = it[1];
        var nr = isNum(o.net_ratio) ? o.net_ratio : (o.net_oi / ((o.long_oi + o.short_oi) || 1) * 100);
        rows += '<tr class="' + (i === 0 ? "hl" : "") + '">' +
          (i === 0 ? '<td rowspan="4"><b>' + p + '</b><span class="sub">' + esc(x.name) + "</span></td>" : "") +
          '<td class="mem">' + esc(name) + "</td>" +
          '<td class="up">' + sgn(o.long_chg) + "</td>" +
          '<td class="down">' + sgn(o.short_chg) + "</td>" +
          '<td class="' + futuresCls(o.net_chg) + '"><b>' + esc(changePhrase(o.net_oi, o.net_chg)) + "</b></td>" +
          '<td class="' + futuresCls(o.net_oi) + '"><b>' + esc(netLevel(o.net_oi)) + "</b></td>" +
          '<td class="' + futuresCls(nr) + '">' + futuresPct(nr) + "</td>" +
          "<td>" + actionTag(o.action || (o.long_chg >= 0 && o.short_chg >= 0 ? "双增" : "双减")) + "</td></tr>";
      });
    });
    $("flowTable").innerHTML =
      "<thead><tr><th>品种</th><th>席位</th><th>多单变化</th><th>空单变化</th>" +
      '<th>净变化<div class="th-sub">净空/净多 增加/减少</div></th>' +
      '<th>净持仓<div class="th-sub">净空 / 净多（手）</div></th>' +
      '<th>净持仓占比<div class="th-sub">负=偏空</div></th><th>动作</th></tr></thead><tbody>' + rows + "</tbody>";
  }

  function chartColors() {
    var cs = getComputedStyle(document.documentElement);
    return {
      up: cs.getPropertyValue("--up").trim() || "#ff4713",
      down: cs.getPropertyValue("--down").trim() || "#00875a",
      ink: cs.getPropertyValue("--ink").trim() || "#111",
      text: cs.getPropertyValue("--text-2").trim() || "#4d4d4d",
      muted: cs.getPropertyValue("--text-3").trim() || "#8c8c8c",
      line: cs.getPropertyValue("--line").trim() || "#e8e8e8",
      soft: cs.getPropertyValue("--bg-soft").trim() || "#fafafa",
      card: cs.getPropertyValue("--bg-card").trim() || "#fff",
      amber: "#f59e0b", blue: "#3b82f6", violet: "#8b5cf6"
    };
  }
  function futuresInit(id) {
    // 2026-12-19 空图修复：守卫重入原先只 futuresInit(id) 重建实例不 setOption →
    // trendChart/flowChart/quadChart 空白。改重入全量重渲染三图（含 setOption）。
    if(!window.echarts){if(window.WB&&window.WB.lazyECharts)window.WB.lazyECharts.ensure().then(futuresRenderCharts);return;}
        var el = $(id);
    if (!el) return null;
    var old = echarts.getInstanceByDom(el);
    if (old) old.dispose();
    return echarts.init(el);
  }

  function renderFlowChart() {
    var c = chartColors(), P = activeData().products;
    var longData = PRODS.map(function (p) {
      var v = P[p].long_chg;
      return { value: v, label: { position: v >= 0 ? "top" : "bottom" } };
    });
    var shortData = PRODS.map(function (p) {
      var v = P[p].short_chg;
      return { value: v, label: { position: v >= 0 ? "top" : "bottom" } };
    });
    var netData = PRODS.map(function (p) { return P[p].net_chg; });
    charts.flow = futuresInit("flowChart");
    if (!charts.flow) return;
    charts.flow.setOption({
      animationDuration: 500,
      color: [c.up, c.down, c.ink],
      grid: { left: 76, right: 24, top: 42, bottom: 34 },
      legend: { top: 8, right: 10, textStyle: { color: c.text, fontSize: 11 } },
      tooltip: {
        trigger: "axis", axisPointer: { type: "shadow" },
        backgroundColor: c.card, borderColor: c.line, textStyle: { color: c.ink, fontSize: 12 },
        formatter: function (ps) {
          var i = ps[0].dataIndex, p = PRODS[i], x = P[p];
          return "<b>" + p + " " + esc(x.name) + "</b><br>" +
            "多单变化：<span style='color:" + c.up + "'>" + sgn(x.long_chg) + "</span> 手<br>" +
            "空单变化：<span style='color:" + c.down + "'>" + sgn(x.short_chg) + "</span> 手<br>" +
            "净变化：<b>" + esc(changePhrase(x.net_oi, x.net_chg)) + "</b><br>" +
            "净持仓：" + esc(netLevelHand(x.net_oi)) + "（" + esc(grossPair(x)) + "）";
        }
      },
      xAxis: {
        type: "category", data: PRODS.map(function (p) { return p + " " + D.products[p].name; }),
        axisLine: { lineStyle: { color: c.line } }, axisTick: { show: false },
        axisLabel: { color: c.text, fontSize: 11 }
      },
      yAxis: {
        type: "value", name: "变化（手）", nameTextStyle: { color: c.muted, fontSize: 10 },
        axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return sgn(v); } },
        splitLine: { lineStyle: { color: c.line, type: "dashed" } }
      },
      series: [
        {
          name: "多单变化", type: "bar", data: longData, barMaxWidth: 34,
          itemStyle: { color: c.up, borderRadius: [3, 3, 0, 0] },
          labelLayout: { hideOverlap: true },
          label: { show: true, position: "top", color: c.up, fontSize: 10, formatter: function (p) { return sgn(p.value); } }
        },
        {
          name: "空单变化", type: "bar", data: shortData, barMaxWidth: 34,
          itemStyle: { color: c.down, borderRadius: [0, 0, 3, 3] },
          labelLayout: { hideOverlap: true },
          label: { show: true, position: "bottom", color: c.down, fontSize: 10, formatter: function (p) { return sgn(p.value); } }
        },
        {
          name: "净变化", type: "line", data: netData, symbol: "circle", symbolSize: 6,
          lineStyle: { color: c.ink, width: 1.6, type: "dashed" }, itemStyle: { color: c.ink },
          label: { show: true, position: "right", color: c.ink, fontSize: 10, formatter: function (p) { return sgn(p.value); } }
        }
      ]
    });
  }

  /* ---------------- 趋势 ---------------- */
  function trendSeries() {
    var p = state.trend, h, net, citic, gtja, shortSum, shortN, price, label;
    // 趋势图是全历史折线：不随回看日截断（PIT 截断只作用于卡片/表格/四象限），
    // 回看日仅以竖线标记；区间窗口仍由 rvRange 的 dataZoom 控制。
    if (p === "TOTAL") {
      h = D.history; net = h.total_net; citic = h.citic_net; gtja = h.gtja_net;
      shortSum = h.net_short; shortN = h.net_short_n;
      price = h.IF_price_norm; label = "前20合计";
    } else {
      h = D.products[p].history; net = h.net; citic = h.citic_net; gtja = h.gtja_net;
      shortSum = h.net_short; shortN = h.net_short_n;
      price = h.price_norm; label = p + " 前20";
    }
    return { h: h, net: net, citic: citic, gtja: gtja, shortSum: shortSum, shortN: shortN,
             price: price, label: label };
  }

  function renderTrendTabs() {
    var html = '<button data-t="TOTAL" class="' + (state.trend === "TOTAL" ? "active" : "") + '">合计</button>';
    PRODS.forEach(function (p) {
      html += '<button data-t="' + p + '" class="' + (state.trend === p ? "active" : "") + '">' + p +
        '<span class="n">' + esc(D.products[p].name) + "</span></button>";
    });
    $("trendTabs").innerHTML = html;
    $("trendTabs").querySelectorAll("button").forEach(function (b) {
      b.onclick = function () { state.trend = b.getAttribute("data-t"); renderTrendTabs(); renderTrendChart(); };
    });
  }

  function renderTrendChart() {
    var c = chartColors(), t = trendSeries(), h = t.h;
    var dates = h.date || [];
    var n = dates.length;
    var range = Number(REVIEW.range) || 0;
    var start = (range > 0 && n > range) ? Math.max(0, 100 - range / n * 100) : 0;
    charts.trend = futuresInit("trendChart");
    if (!charts.trend) return;
    var pColor = state.trend === "TOTAL" ? c.up : D.products[state.trend].color;
    charts.trend.setOption({
      animationDuration: 500,
      color: [pColor, c.amber, c.blue, c.violet, c.muted],
      grid: { left: 76, right: 56, top: 44, bottom: 58 },
      legend: { type: "scroll", top: 8, left: 150, right: 16, textStyle: { color: c.text, fontSize: 11 } },
      tooltip: {
        trigger: "axis", backgroundColor: c.card, borderColor: c.line,
        textStyle: { color: c.ink, fontSize: 12 },
        formatter: function (ps) {
          var out = "<b>" + ps[0].axisValue + "</b>";
          ps.forEach(function (x) {
            if (x.seriesName === "主力价格") return;
            if (x.seriesName === "净空席位合计") {
              var cnt = t.shortN && t.shortN[x.dataIndex];
              out += "<br>" + x.marker + "净空席位合计：净空 " + futuresNum(x.value) + " 手" +
                (isNum(cnt) ? "（" + futuresNum(cnt) + " 席）" : "");
              return;
            }
            out += "<br>" + x.marker + x.seriesName + "：" + esc(netLevelHand(x.value));
          });
          var px = ps.filter(function (x) { return x.seriesName === "主力价格"; })[0];
          if (px) out += "<br><span style='color:" + c.muted + "'>主力价格指数：" + futuresNum(px.value, 2) + "</span>";
          return out;
        }
      },
      xAxis: {
        type: "category", data: dates, boundaryGap: false,
        axisLine: { lineStyle: { color: c.line } }, axisTick: { show: false },
        axisLabel: { color: c.muted, fontSize: 10, hideOverlap: true }
      },
      yAxis: [
        {
          type: "value", name: "净持仓 / 净空（手）", nameTextStyle: { color: c.muted, fontSize: 10 },
          axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return futuresNum(v); } },
          splitLine: { lineStyle: { color: c.line, type: "dashed" } }
        },
        {
          type: "value", name: "价格指数", nameTextStyle: { color: c.muted, fontSize: 10 },
          axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return futuresNum(v, 0); } },
          splitLine: { show: false }
        }
      ],
      dataZoom: [{ type: "inside", start: start, end: 100, zoomOnMouseWheel: true, moveOnMouseMove: true, moveOnMouseWheel: false },
        { type: "slider", height: 16, bottom: 8, start: start, end: 100,
          borderColor: c.line, fillerColor: "rgba(128,128,128,.12)",
          handleStyle: { color: c.muted }, textStyle: { color: c.muted, fontSize: 9 } }],
      series: [
        {
          name: t.label, type: "line", data: t.net, symbol: "none", smooth: false,
          lineStyle: { width: 2.2, color: pColor },
          areaStyle: { color: pColor, opacity: 0.08 },
          markLine: { silent: true, symbol: "none",
            data: REVIEW.idx != null && dates[REVIEW.idx]
              ? [{ yAxis: 0 }, { xAxis: dates[REVIEW.idx],
                  lineStyle: { color: c.brand, type: "solid", width: 1.2 },
                  label: { show: true, formatter: "回看日", position: "insideEndTop", color: c.brand,
                    fontSize: 9, backgroundColor: c.card, padding: [2, 4], borderRadius: 3 } }]
              : [{ yAxis: 0 }],
            lineStyle: { color: c.line, type: "dashed" },
            label: { show: true, formatter: "0=多空分界", position: "insideEndTop", color: c.muted,
              fontSize: 9, backgroundColor: c.card, padding: [2, 4], borderRadius: 3 } }
        },
        { name: "中信期货", type: "line", data: t.citic, symbol: "none", lineStyle: { width: 1.5, color: c.amber } },
        { name: "国泰君安", type: "line", data: t.gtja, symbol: "none", lineStyle: { width: 1.5, color: c.blue } },
        { name: "净空席位合计", type: "line", data: t.shortSum, symbol: "none",
          lineStyle: { width: 1.4, color: c.violet, type: "dotted" } },
        {
          name: "主力价格", type: "line", yAxisIndex: 1, data: t.price, symbol: "none",
          lineStyle: { width: 1.1, color: c.muted, type: "dashed" }
        }
      ]
    });
    var capIdx = REVIEW.idx != null ? REVIEW.idx : n - 1;
    var A = activeData();
    var pname = state.trend === "TOTAL" ? "前20合计" : state.trend + " 前20";
    var chg = state.trend === "TOTAL" ? A.summary.total_net_chg : A.products[state.trend].net_chg;
    var label = REVIEW.idx != null ? "回看" : "最新";
    var txt = label + " " + (dates[capIdx] || "") + "：" + pname + " " + netLevelHand(t.net[capIdx]) +
      "，日变化 " + (isNum(chg) ? esc(changePhrase(t.net[capIdx], chg)) : "—");
    if (state.trend !== "TOTAL") txt += "；中信 " + netLevelHand(t.citic[capIdx]) + "，国君 " + netLevelHand(t.gtja[capIdx]);
    if (isNum(t.shortSum && t.shortSum[capIdx])) {
      txt += "；净空席位合计 " + futuresNum(t.shortSum[capIdx]) + " 手（" +
        futuresNum(t.shortN && t.shortN[capIdx]) + " 席）";
    }
    if (REVIEW.idx != null) txt += "。趋势线为全历史口径不随回看日截断（竖线=回看日）";
    $("trendNote").textContent = txt +
      "。净空席位合计=所有净空会员的净空之和（正数=净空手数，虚线；合计按会员四品种合计，分品种不可相加）；" +
      "拖动下方滑块可看更长历史；价格指数用主力合约日收益连乘，避免换月跳空。";
  }

  /* ---------------- 席位表 ---------------- */
  function renderSeatTabs() {
    var opts = [["ALL", "全部"]].concat(PRODS.map(function (p) { return [p, p]; }));
    var html = opts.map(function (o) {
      return '<button data-p="' + o[0] + '" class="' + (state.seatProduct === o[0] ? "active" : "") + '">' +
        o[1] + "</button>";
    }).join("");
    $("seatTabs").innerHTML = html;
    $("seatTabs").querySelectorAll("button").forEach(function (b) {
      b.onclick = function () { state.seatProduct = b.getAttribute("data-p"); renderSeatTabs(); renderSeat(); };
    });
  }

  function seatRows() {
    var A = activeData(), rows;
    if (state.seatProduct === "ALL") {
      rows = (A.members || []).map(function (x) { return Object.assign({}, x); });
    } else {
      rows = ((A.products[state.seatProduct] || {}).members || []).map(function (x) {
        return Object.assign({}, x, { by_product: (function () { var o = {}; o[state.seatProduct] = x.net_oi; return o; })() });
      });
    }
    var q = (state.seatQuery || "").trim().toLowerCase();
    if (q) rows = rows.filter(function (x) { return String(x.member).toLowerCase().indexOf(q) >= 0; });
    var s = state.seatSort;
    rows.sort(function (a, b) {
      if (s === "net_desc") return b.net_oi - a.net_oi;
      if (s === "chg_asc") return a.net_chg - b.net_chg;
      if (s === "chg_desc") return b.net_chg - a.net_chg;
      if (s === "long_chg") return b.long_chg - a.long_chg;
      if (s === "short_chg") return b.short_chg - a.short_chg;
      return a.net_oi - b.net_oi;
    });
    return rows;
  }

  function renderSeat() {
    var all = state.seatProduct === "ALL";
    var rows = seatRows();
    var head = "<thead><tr><th>#</th><th>会员</th>" +
      "<th>多单</th><th>空单</th>" +
      '<th>净持仓<div class="th-sub">净空 / 净多（手）</div></th>' +
      '<th>净持仓占比<div class="th-sub">负=偏空</div></th>' +
      "<th>多单变化</th><th>空单变化</th>" +
      '<th>净变化<div class="th-sub">净空/净多 增加/减少</div></th><th>动作</th></tr></thead>';
    var body = rows.map(function (x, i) {
      var hl = /^(中信期货|国泰君安)/.test(x.member);
      var nr = x.net_ratio != null ? x.net_ratio : (x.net_oi / ((x.long_oi + x.short_oi) || 1) * 100);
      var sub = all ? topProducts(x.by_product, 2) : "";
      return '<tr class="' + (hl ? "hl" : "") + '">' +
        "<td>" + (i + 1) + "</td>" +
        '<td class="mem">' + esc(x.member) + (sub ? '<span class="sub">' + esc(sub) + "</span>" : "") + "</td>" +
        '<td class="up">' + futuresNum(x.long_oi) + "</td>" +
        '<td class="down">' + futuresNum(x.short_oi) + "</td>" +
        '<td class="' + futuresCls(x.net_oi) + '"><b>' + esc(netLevel(x.net_oi)) + "</b></td>" +
        '<td class="' + futuresCls(nr) + '">' + futuresPct(nr) + "</td>" +
        '<td class="up">' + sgn(x.long_chg) + "</td>" +
        '<td class="down">' + sgn(x.short_chg) + "</td>" +
        '<td class="' + futuresCls(x.net_chg) + '"><b>' + esc(changePhrase(x.net_oi, x.net_chg)) + "</b></td>" +
        "<td>" + actionTag(x.action) + "</td></tr>";
    }).join("");
    $("seatTable").innerHTML = head + "<tbody>" + body + "</tbody>";
  }

  /* ---------------- 榜单 ---------------- */
  function moverList(items, dir) {
    if (!items || !items.length) return '<div class="note">暂无数据</div>';
    return items.map(function (x, i) {
      var top = topProducts(x.by_product, 2);
      return '<div class="mover"><div class="rk">' + (i + 1) + "</div>" +
        '<div class="nm">' + esc(x.member) + (top ? "<small>" + esc(top) + "</small>" : "") + "</div>" +
        '<div class="vv ' + (dir > 0 ? "up" : "down") + '">' +
        (isNum(x.net_chg) ? futuresNum(Math.abs(x.net_chg)) : "—") +
        "<small>" + esc(chgWord(x.net_oi, x.net_chg)) + " · 净持仓 " +
        esc(netLevelHand(x.net_oi)) + "</small></div></div>";
    }).join("");
  }

  function renderMovers() {
    var M = activeData().movers || {};
    $("moversLong").innerHTML = moverList(M.long_add, 1);
    $("moversShort").innerHTML = moverList(M.short_add, -1);
  }

  /* ---------------- 价仓四象限 ---------------- */
  function renderQuadTabs() {
    var opts = [["TOTAL", "合计"]].concat(PRODS.map(function (p) { return [p, p]; }));
    $("quadTabs").innerHTML = opts.map(function (o) {
      return '<button data-q="' + o[0] + '" class="' + (state.quad === o[0] ? "active" : "") + '">' + o[1] + "</button>";
    }).join("");
    $("quadTabs").querySelectorAll("button").forEach(function (b) {
      b.onclick = function () { state.quad = b.getAttribute("data-q"); renderQuadTabs(); renderQuadChart(); };
    });
  }

  function renderQuadChart() {
    var c = chartColors(), p = state.quad;
    var h, xs, ys;
    if (p === "TOTAL") {
      h = histSlice(D.history); xs = h.IF_price_chg; ys = h.total_net_chg;
    } else {
      h = histSlice(D.products[p].history); xs = h.price_chg; ys = h.net_chg;
    }
    var pts = [];
    for (var i = 0; i < (h.date || []).length; i++) {
      if (isNum(xs[i]) && isNum(ys[i])) pts.push([Number(xs[i]), Number(ys[i]), h.date[i]]);
    }
    pts = pts.slice(-120);
    var cur = pts[pts.length - 1];
    var body = pts.slice(0, -1).map(function (x) { return [x[0], x[1], x[2]]; });
    var limX = Math.max(1, Math.max.apply(null, pts.map(function (x) { return Math.abs(x[0]); })) * 1.08);
    var limY = Math.max(1, Math.max.apply(null, pts.map(function (x) { return Math.abs(x[1]); })) * 1.08);
    charts.quad = futuresInit("quadChart");
    if (!charts.quad) return;
    charts.quad.setOption({
      animationDuration: 400,
      grid: { left: 52, right: 18, top: 28, bottom: 42 },
      tooltip: {
        backgroundColor: c.card, borderColor: c.line, textStyle: { color: c.ink, fontSize: 12 },
        formatter: function (x) {
          var d = x.data;
          return "<b>" + esc(d[2] || "") + "</b><br>主力涨跌：" + futuresPct(d[0]) + "<br>净变化：" +
            (isNum(d[1]) ? (Number(d[1]) >= 0 ? "偏多 " : "偏空 ") + futuresNum(Math.abs(d[1])) + " 手" : "—");
        }
      },
      xAxis: {
        type: "value", name: (p === "TOTAL" ? "IF" : p) + " 主力涨跌 %",
        nameTextStyle: { color: c.muted, fontSize: 10 }, nameLocation: "middle", nameGap: 26,
        min: -limX, max: limX,
        axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return v + "%"; } },
        splitLine: { lineStyle: { color: c.line, type: "dashed" } },
        axisLine: { lineStyle: { color: c.line } }
      },
      yAxis: {
        type: "value", name: "净变化（手）", nameTextStyle: { color: c.muted, fontSize: 10 },
        min: -limY, max: limY,
        axisLabel: { color: c.muted, fontSize: 10, formatter: function (v) { return futuresNum(v); } },
        splitLine: { lineStyle: { color: c.line, type: "dashed" } }
      },
      series: [
        {
          type: "scatter", data: body, symbolSize: 5,
          itemStyle: { color: c.muted, opacity: 0.45 },
          markArea: {
            silent: true,
            data: [
              [{ xAxis: 0, yAxis: 0, itemStyle: { color: "rgba(255,71,19,.055)" },
                 label: { show: true, position: "insideTopRight", color: c.up, fontSize: 10, formatter: "价涨仓多" } },
               { xAxis: limX, yAxis: limY }],
              [{ xAxis: -limX, yAxis: 0, itemStyle: { color: "rgba(0,135,90,.045)" },
                 label: { show: true, position: "insideTopLeft", color: c.down, fontSize: 10, formatter: "价跌仓多" } },
               { xAxis: 0, yAxis: limY }],
              [{ xAxis: 0, yAxis: -limY, itemStyle: { color: "rgba(0,135,90,.055)" },
                 label: { show: true, position: "insideBottomRight", color: c.down, fontSize: 10, formatter: "价涨仓空" } },
               { xAxis: limX, yAxis: 0 }],
              [{ xAxis: -limX, yAxis: -limY, itemStyle: { color: "rgba(255,71,19,.045)" },
                 label: { show: true, position: "insideBottomLeft", color: c.up, fontSize: 10, formatter: "价跌仓空" } },
               { xAxis: 0, yAxis: 0 }]
            ]
          },
          markLine: { silent: true, symbol: "none", lineStyle: { color: c.line, type: "dashed" },
            data: [{ xAxis: 0 }, { yAxis: 0 }], label: { show: false } }
        },
        {
          type: "scatter", data: cur ? [cur] : [], symbolSize: 11,
          itemStyle: { color: c.up, borderColor: c.card, borderWidth: 2 },
          label: { show: true, position: "top", color: c.up, fontSize: 10,
                   formatter: REVIEW.idx != null ? "回看日" : "今日" }
        }
      ]
    });
  }

  /* ---------------- 方法说明 / 主题 ---------------- */
  function renderMethod() {
    var m = D.meta, A = activeData();
    $("methodNote").innerHTML = (m.caveats || []).map(function (x) { return "· " + esc(x); }).join("<br>") +
      "<br>· 样本：" + esc(m.start) + " ~ " + esc(A.date) + "，共 " + futuresNum(activeN()) + " 个交易日（回看模式为 PIT 截断）；" +
      "数据源：<a href='" + esc(m.source_url) + "' target='_blank' rel='noopener' style='color:var(--brand)'>中金所成交持仓排名</a>。" +
      " 数据构建：" + esc(m.generated_at) + "。";
  }

  /* ---------------- 历史回看 ---------------- */
  function updateCompare() {
    var dates = histDates(), i = activeIdx(), el = $("rvCompareText");
    if (!el) return;
    var cmp = Math.max(1, Number(REVIEW.compare) || 5);
    if (!dates.length || i <= 0) { el.textContent = "无更早数据"; return; }
    var j = Math.max(0, i - cmp), actual = i - j;
    var total = (D.history && D.history.total_net) || [];
    var citic = (D.history && D.history.citic_net) || [];
    var pn = (D.history && D.history.IF_price_norm) || [];
    var dn = isNum(total[i]) && isNum(total[j]) ? Number(total[i]) - Number(total[j]) : null;
    var dc = isNum(citic[i]) && isNum(citic[j]) ? Number(citic[i]) - Number(citic[j]) : null;
    var dp = isNum(pn[i]) && isNum(pn[j]) && Number(pn[j]) !== 0
      ? (Number(pn[i]) / Number(pn[j]) - 1) * 100 : null;
    el.innerHTML = "较 <b>" + actual + "</b> 日前：前20 <b class='" + futuresCls(dn) + "'>" +
      (isNum(dn) ? esc(changePhrase(total[i], dn)) : "—") + "</b> · 中信 <b class='" + futuresCls(dc) + "'>" +
      (isNum(dc) ? sgn(dc) + " 手" : "—") + "</b> · IF <b class='" + futuresCls(dp) + "'>" + futuresPct(dp) + "</b>";
  }

  function renderReviewUI() {
    var dates = histDates(), n = dates.length;
    if (!n) return;
    var i = Math.max(0, Math.min(n - 1, activeIdx())), active = i < n - 1;
    var d = activeData().date || dates[i];
    var dateEl = $("rvDate"), sl = $("rvSlider");
    if (dateEl) { dateEl.min = dates[0]; dateEl.max = dates[n - 1]; dateEl.value = d; }
    if (sl) { sl.min = 0; sl.max = n - 1; sl.value = i; }
    $("rvPrev").disabled = i <= 0;
    $("rvNext").disabled = i >= n - 1;
    $("rvLatest").disabled = !active;
    $("reviewBadge").className = "pill " + (active ? "warn" : "neutral");
    $("reviewBadge").textContent = active ? "回看 " + d : "最新";
    $("reviewBar").classList.toggle("active", active);
    $("rvStatus").className = "rv-status";
    $("rvStatus").textContent = active
      ? "第 " + (i + 1) + "/" + n + " 个交易日 · 卡片/表格/图表截止 " + d + "（PIT）"
      : "最新交易日 " + d + " · 拖动滑块或选日期回看";
    $("heroDate").textContent = d;
    $("heroRange").textContent = dates[0] + " ~ " + d;
    $("topDate").textContent = "数据 " + d;
    updateCompare();
  }

  function updateURL(date) {
    try {
      var u = new URL(location.href);
      if (date) u.searchParams.set("d", date); else u.searchParams.delete("d");
      history.replaceState(null, "", u.pathname + u.search + u.hash);
    } catch (e) {}
  }

  function loadReview(date) {
    var dates = histDates(), i = dates.indexOf(date);
    if (i < 0) {
      $("rvStatus").className = "rv-status err";
      $("rvStatus").textContent = "没有 " + date + " 的回看快照";
      return;
    }
    var token = ++REVIEW.token;
    if (i === dates.length - 1) {
      REVIEW.snap = null; REVIEW.idx = null; REVIEW.loading = false;
      futuresRenderAll(); updateURL(null);
      return;
    }
    if (REVIEW.cache[date]) {
      REVIEW.snap = REVIEW.cache[date]; REVIEW.idx = i; REVIEW.loading = false;
      futuresRenderAll(); updateURL(date);
      return;
    }
    REVIEW.loading = true;
    $("rvStatus").className = "rv-status";
    $("rvStatus").textContent = "加载 " + date + " 的回看快照…";
    fetch("../data/futures_history/" + date + ".json", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (snap) {
        if (token !== REVIEW.token) return;
        REVIEW.cache[date] = snap; REVIEW.snap = snap; REVIEW.idx = i;
        REVIEW.loading = false;
        futuresRenderAll(); updateURL(date);
      })
      .catch(function (err) {
        if (token !== REVIEW.token) return;
        REVIEW.loading = false;
        $("rvStatus").className = "rv-status err";
        $("rvStatus").textContent = "回看 " + date + " 加载失败：" + err.message;
      });
  }

  function initReview() {
    var dates = histDates();
    if (!dates.length) return;
    $("rvRange").value = String(REVIEW.range);
    $("rvCompare").value = String(REVIEW.compare);
    $("rvDate").onchange = function () { if (this.value) loadReview(this.value); };
    $("rvPrev").onclick = function () { loadReview(dates[Math.max(0, activeIdx() - 1)]); };
    $("rvNext").onclick = function () { loadReview(dates[Math.min(dates.length - 1, activeIdx() + 1)]); };
    $("rvLatest").onclick = function () { loadReview(dates[dates.length - 1]); };
    $("rvRange").onchange = function () {
      REVIEW.range = Number(this.value) || 0;
      renderTrendChart();
    };
    $("rvCompare").onchange = function () {
      REVIEW.compare = Number(this.value) || 5;
      updateCompare();
    };
    $("rvSlider").oninput = function () {
      $("rvStatus").className = "rv-status";
      $("rvStatus").textContent = "松开后加载 " + dates[Number(this.value)] + " …";
    };
    $("rvSlider").onchange = function () {
      clearTimeout(reviewTimer);
      loadReview(dates[Number(this.value)]);
    };
    renderReviewUI();
    var qd = null;
    try { qd = new URLSearchParams(location.search).get("d"); } catch (e) {}
    if (qd && dates.indexOf(qd) >= 0) {
      if (qd === dates[dates.length - 1]) updateURL(null);
      else loadReview(qd);
    }
  }

  function futuresRenderAll() {
    renderSummary();
    renderInterpret();
    renderProducts();
    renderFlowTable();
    renderTrendTabs();
    renderSeatTabs();
    renderSeat();
    renderMovers();
    renderQuadTabs();
    renderMethod();
    futuresRenderCharts();
    renderReviewUI();
  }

  function syncThemeButton() {
    var t = document.documentElement.getAttribute("data-theme") || "light";
    var b = $("themeToggle");
    if (!b) return;
    b.querySelector(".tt-ico").textContent = t === "dark" ? "☀" : "◐";
    b.querySelector(".tt-label").textContent = t === "dark" ? "浅色" : "暗色";
  }

  function setTheme(t) {
    document.documentElement.setAttribute("data-theme", t);
    try { localStorage.setItem("fg_theme", t); } catch (e) {}
    syncThemeButton();
    futuresRenderCharts();
  }

  function futuresRenderCharts() {
    renderFlowChart();
    renderTrendChart();
    renderQuadChart();
  }

  function futuresBind() {
    $("themeToggle").onclick = function () {
      var t = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      setTheme(t);
    };
    $("seatSort").onchange = function () { state.seatSort = this.value; renderSeat(); };
    var timer = null;
    $("seatSearch").oninput = function () {
      var v = this.value;
      clearTimeout(timer);
      timer = setTimeout(function () { state.seatQuery = v; renderSeat(); }, 120);
    };
    var rz = null;
    window.addEventListener("resize", function () {
      clearTimeout(rz);
      rz = setTimeout(function () {
        Object.keys(charts).forEach(function (k) { if (charts[k]) charts[k].resize(); });
      }, 120);
    });
  }

  function futuresBoot() {
    if (!D || !D.meta || !D.products) {
      $("summary").innerHTML = '<div class="note">没有读到 data/futures_data.js。请先运行 <b>python -m workbench.pipeline.build_futures</b> 生成数据。</div>';
      return;
    }
    syncThemeButton();
    futuresBind();
    futuresRenderAll();
    initReview();
  }

  futuresBoot();
})();
