/* 每日复盘 · 事后只读渲染器
 * 数据源：data/review_data.js（window.REVIEW_DATA）+ data/review/YYYY-MM-DD.json（?d= 回看）
 * 架构：章节渲染器注册表 RV_RENDER 与后端 workbench/review/sections/__init__.py 的
 *       SECTIONS 一一对应。新增章节 = 后端加一个插件 + 这里加一个渲染函数 + 注册一行。
 * 硬规则：页面绝不现抓行情、绝不重算历史；?d= 只读取当日归档快照。
 */
(function () {
  "use strict";

  var app = document.getElementById("app");
  var LATEST = window.REVIEW_DATA;
  if (!LATEST) {
    app.innerHTML = '<div class="loading">未找到 data/review_data.js，请先运行 python -m workbench.review.build</div>';
    return;
  }

  var D = LATEST;
  var curDate = (LATEST.meta || {}).as_of || "";
  var HIST = (LATEST.history_index || []).slice().sort(function (a, b) {
    return String(b.date).localeCompare(String(a.date));
  });
  var loadSeq = 0;
  var theme = (function () {
    try { return localStorage.getItem("fg_theme") || localStorage.getItem("review_theme") || "light"; }
    catch (e) { return "light"; }
  })();
  var charts = (typeof newChartRegistry === "function") ? newChartRegistry() : null;

  // ------------------------------------------------------------ 通用原语
  function rvN(v, n) { return fmt(v, n === undefined ? 2 : n); }
  function rvS(v, n) { return signed(v, n === undefined ? 2 : n); }
  function rvP(v, n) { return pct(v, n === undefined ? 1 : n); }

  function rvPill(text, cls) {
    return '<span class="pill ' + (cls || "mid") + '">' + esc(text || "—") + '</span>';
  }
  // A 股口径：状态偏热=红、状态偏冷=绿（--cau / --pos 随主题切换）
  // v2 起「方向」拆成状态轴与赔率轴，两者互不替代；未验证的赔率显式标灰。
  function rvStancePill(d) {
    if (d === "状态偏热") return rvPill(d, "bull");
    if (d === "状态偏冷") return rvPill(d, "bear");
    return rvPill(d || "中性", "mid");
  }
  function rvOddsPill(d, state) {
    if (state === "verified" || d === "赔率偏有利" || d === "赔率偏差") {
      return rvPill(d || "已验证", d === "赔率偏差" ? "bear" : "bull");
    }
    if (!d) return rvPill("未验证", "mid");
    return rvPill(d, "mid");
  }
  function rvLevelPill(level, hit, always) {
    if (always) return rvPill("长期适用", "info");
    if (level === "warn") return rvPill(hit ? "读法要改" : "未命中", hit ? "warn" : "ok");
    if (level === "info") return rvPill("说明", "info");
    if (level === "error") return rvPill("异常", "warn");
    return rvPill(hit ? "命中" : "正常", hit ? "warn" : "ok");
  }
  function rvStatusPill(text, cls) {
    var m = cls === "triggered" ? "warn" : (cls === "near" ? "info" : "mid");
    return '<span class="pill ' + m + '">' + esc(text || "—") + '</span>';
  }
  function rvKpi(k, v, sub) {
    return '<div class="kpi"><div class="k">' + esc(k) + '</div>' +
      '<div class="v">' + v + '</div><div class="s">' + esc(sub || "") + '</div></div>';
  }
  function rvMini(t, v, sub) {
    return '<div class="mini"><div class="t">' + esc(t) + '</div>' +
      '<div class="v">' + v + '</div><div class="s">' + (sub || "") + '</div></div>';
  }
  function rvWarn(text) {
    return '<div class="warnbox">' + esc(text) + '</div>';
  }
  function rvNote(sec) {
    var h = '<div class="note">';
    if (sec.method) h += '<b>口径</b>：' + esc(sec.method) + '<br>';
    if (sec.disclaimer) h += '<b>边界</b>：' + esc(sec.disclaimer);
    return h + '</div>';
  }
  function rvBar(p) {
    if (!isNum(p)) return "—";
    var w = Math.max(0, Math.min(100, Number(p)));
    return '<div style="min-width:78px"><span>' + rvN(p, 1) + '</span>' +
      '<div class="bar"><i style="width:' + w.toFixed(1) + '%"></i></div></div>';
  }
  function rvTable(head, body, emptyText) {
    var h = '<div class="tables"><table class="d"><thead><tr>';
    head.forEach(function (x) { h += '<th>' + esc(x) + '</th>'; });
    h += '</tr></thead><tbody>';
    if (!body || !body.length) {
      h += '<tr><td colspan="' + head.length + '">' + esc(emptyText || "无数据") + '</td></tr>';
    } else {
      body.forEach(function (r) {
        h += '<tr>';
        r.forEach(function (c) { h += '<td>' + c + '</td>'; });
        h += '</tr>';
      });
    }
    return h + '</tbody></table></div>';
  }
  function rvBullets(items) {
    if (!items || !items.length) return "";
    return '<ul class="narr">' + items.map(function (x) {
      return '<li>' + esc(x) + '</li>';
    }).join("") + '</ul>';
  }
  function rvFoot(sec) { return rvNote(sec); }

  // ------------------------------------------------------------ 章节渲染器
  function rvAnomalies(sec) {
    var rows = (sec.rows || []).map(function (r) {
      return [esc(r.name), esc(r.group),
        esc(rvN(r.value, 2)) + esc(r.unit || ""), esc(rvS(r.change, 2)),
        rvBar(r.pct) + " " + rvPill(r.band, "mid"), esc(rvS(r.delta_pct, 1)),
        esc(rvS(r.z, 2)), rvStancePill(r.stance), rvOddsPill(r.odds_label || r.odds, r.odds_state),
        '<span class="src">' + esc(r.date || "—") + '</span>'];
    });
    var h = rvWarn("异常 = 历史上少见，不等于方向信号；状态与赔率是两件事，必须结合两轴证据表读。共扫描 " +
      esc(sec.n_scanned || 0) + " 条序列。");
    h += rvTable(["序列", "分组", "当前值", "较前值", "PIT 分位", "分位变化", "变化 z",
      "状态轴", "赔率轴", "数据日"], rows);
    var pairs = sec.pairs || [];
    if (pairs.length) {
      h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">相关性破裂</span>' +
        '<span class="sec-sub">历史上同向的两条序列，在共同最后一日走了不同方向</span></div>';
      h += rvBullets(pairs.map(function (p) {
        return esc(p.name_a) + " Δ" + rvS(p.da, 2) + " vs " + esc(p.name_b) + " Δ" + rvS(p.db, 2) +
          "（共同日 " + esc(p.date || "—") + "）；历史 Δ 相关 " + rvN(p.hist_corr, 3) +
          " → " + esc(p.kind);
      }));
    }
    return h + rvFoot(sec);
  }

  function rvScorecard(sec) {
    var st = sec.settlement || {}, cal = sec.calibration || {};
    var srows = (st.rows || []).map(function (r) {
      var changed = r.verdict !== "维持" && r.verdict !== "今日无对应观察项";
      return [esc(r.label), esc(r.condition), rvStatusPill(r.prev_status, r.prev_class),
        rvStatusPill(r.cur_status, r.cur_class),
        (changed ? '<span class="pill warn">变化</span> ' : "") + esc(r.verdict),
        esc(r.note || "")];
    });
    var h = '<div class="sec-head"><span class="sec-title">即时结算 · 状态迁移</span>' +
      '<span class="sec-sub">上一归档日 ' + esc(st.prev_date || "—") + ' → ' + esc(st.cur_date || "—") +
      '，共 ' + esc(st.n || 0) + ' 条观察项，' + esc(sec.n_changed || 0) + ' 条状态变化</span></div>';
    h += rvTable(["观察项", "触发条件", "上一归档日", "今日", "判定", "说明"], srows);

    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">Brier 概率校准</span>' +
      '<span class="sec-sub">概率来自 PIT 历史基率，只结算已完结的 ' + esc(cal.horizon || 5) + ' 日窗口</span></div>';
    h += '<div class="kpi-grid">' +
      rvKpi("Brier 分数", esc(rvN(cal.score, 4)), "越低越好；只报分数不下结论") +
      rvKpi("恒 0.5 基线", esc(rvN(cal.baseline_always50, 4)), "无信息基线") +
      rvKpi("全历史基率基线", esc(rvN(cal.baseline_rate, 4)), "不看状态的常值基线") +
      rvKpi("已完结样本", esc(rvN(cal.n, 0)), "未完结 pending " + esc(cal.pending || 0)) +
      rvKpi("事件发生率", esc(rvP((cal.event_rate || 0) * 100, 1)), "已完结样本内") +
      rvKpi("相对基线优势", esc(rvN(cal.edge_vs_50, 4)), "对恒 0.5；样本不足不作结论") +
      '</div>';
    h += rvWarn(cal.grade || "样本不足，只报分数不下准不准结论");
    if (cal.baseline_note) h += '<div class="note">' + esc(cal.baseline_note) + '</div>';
    h += '<div id="chart-rv-calib" style="height:210px;width:100%"></div>';

    var bins = (cal.bins || []).map(function (b) {
      return [esc(rvN(b.lo, 2)) + "–" + esc(rvN(b.hi, 2)), esc(rvN(b.n, 0)),
        esc(rvP((b.mean_p || 0) * 100, 1)), esc(rvP((b.freq || 0) * 100, 1)),
        b.interpretable ? '<span class="pill ok">可解读</span>' : '<span class="pill mid">样本少</span>'];
    });
    h += rvTable(["概率区间", "样本 n", "平均预测概率", "实际发生频率", "可解读"], bins);
    var recs = (cal.records || []).map(function (r) {
      return [esc(r.date), esc(r.label), esc(rvN(r.p, 4)), esc(rvN(r.y, 0)),
        esc(rvN(r.prior_n, 0)), esc(rvN(r.brier, 4)), esc(r.basis || "")];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">已结算事件明细</span>' +
      '<span class="sec-sub">y=1 表示事件在窗口内成立</span></div>';
    h += rvTable(["信息截止日", "事件", "预测 p", "结果 y", "基率样本", "Brier", "概率来源"], recs);
    var triv = (cal.trivial || []).map(function (r) {
      return [esc(r.date), esc(r.label), '<span style="white-space:normal">' + esc(r.reason) + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">剔除的平凡事件</span>' +
      '<span class="sec-sub">共 ' + esc(cal.n_trivial || triv.length) +
      ' 条：发布时条件已成立，拿来评分会把 Brier 虚低</span></div>';
    h += rvTable(["信息截止日", "事件", "剔除原因"], triv, "无平凡事件");
    if ((cal.unmapped || []).length) {
      h += rvBullets(["未映射观察项：" + cal.unmapped.join("、")]);
    }
    return h + rvFoot(sec);
  }

  // 与日报互链时透传当前归档日；日报历史比复盘长，目标页自行处理无归档日。
  function rvDailyHref() {
    return "daily.html" + (/^\d{4}-\d{2}-\d{2}$/.test(curDate) ? "?d=" + encodeURIComponent(curDate) : "");
  }

  function rvEvidence(sec) {
    var sc = sec.stance_counts || {}, oc = sec.odds_counts || {}, os = sec.odds_state_counts || {};
    var verified = sec.verified || [], conflicts = sec.conflicts || [];
    var hasState = Object.keys(os).length > 0;
    var verifiedN = hasState ? (os.verified || 0) : verified.length;
    var noConclusion = hasState
      ? (os["null"] || 0) + (os.insufficient || 0) + (os.unverified || 0)
      : (oc["未验证"] || 0);
    var h = '<div class="kpi-grid">' +
      rvKpi("状态偏热", esc(sc["状态偏热"] || 0), "当下状态，不是预测") +
      rvKpi("状态偏冷", esc(sc["状态偏冷"] || 0), "当下状态，不是预测") +
      rvKpi("中性/无方向", esc((sc["状态中性"] || 0) + (sc["无方向"] || 0)), "分位居中或方向未定义") +
      rvKpi("赔率已验证", esc(verifiedN), "研究审计 verified") +
      rvKpi("赔率无结论", esc(noConclusion), "样本不足/无显著证据/未测；不适用 " + (os["n/a"] || 0)) +
      rvKpi("两轴反向", esc(conflicts.length), "分歧本身是信息，不加权") +
      '</div>';
    h += '<div id="chart-rv-evidence" style="height:220px;width:100%"></div>';

    var groups = sec.groups || [];
    var grows = groups.map(function (g) {
      var ex = (g.extreme || []).map(function (x) {
        return esc(x.name) + " " + rvN(x.pct, 1) + " " + esc(x.stance);
      }).join("；") || "—";
      return [esc(g.group), esc(g.n), esc(g.hot), esc(g.cold), esc(g.neutral),
        '<span style="white-space:normal">' + ex + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:12px"><span class="sec-title">分组汇总</span>' +
      '<span class="sec-sub">互斥分组的计数与极值条目；「组内是否一致」见结构解读的故事组</span></div>';
    h += rvTable(["分组", "序列数", "偏热", "偏冷", "中性", "分位极值"], grows);

    var vrows = verified.map(function (r) {
      return [esc(r.name), rvBar(r.pct), rvStancePill(r.stance),
        rvOddsPill(r.odds_label || r.odds, r.odds_state),
        '<span style="white-space:normal">' + esc(r.evidence || "—") + '</span>',
        '<span class="src">' + esc(r.date || "—") + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">历史赔率依据（catalog）</span>' +
      '<span class="sec-sub">catalog 里带 evidence 的条目；不等同于本轮研究审计 verified</span></div>';
    h += rvTable(["序列", "PIT 分位", "状态轴", "赔率轴", "项目内依据", "数据日"], vrows);
    if (conflicts.length) {
      h += '<div class="sec-head" style="margin-top:12px"><span class="sec-title">状态 × 赔率反向</span>' +
        '<span class="sec-sub">两件事同时成立，不是方向搞反</span></div>';
      h += rvBullets(conflicts.map(function (r) {
        return esc(r.name) + " " + rvN(r.pct, 1) + " 分位：" + esc(r.text);
      }));
    }

    var all = sec.rows || [];
    var opts = ['<option value="all">全部分组</option>'].concat(groups.map(function (g) {
      return '<option value="' + esc(g.group) + '">' + esc(g.group) + '（' + esc(g.n) + '）</option>';
    })).join("");
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">逐序列证据</span>' +
      '<span class="sec-sub"><select id="evGroup" aria-label="按分组过滤">' + opts + '</select> 共 ' +
      esc(all.length) + ' 条 · 本表只给 expanding PIT 分位与两轴结论；' +
      '<a href="' + esc(rvDailyHref()) + '" style="color:var(--brand-deep)">现值 / 情绪分 / 角色见每日报告·全指标总览</a>' +
      '（两表分位口径不同，勿直接对照）</span></div>';
    h += '<div class="tables"><table class="d" id="evTable"><thead><tr>' +
      '<th>序列</th><th>分组</th><th>当前值</th><th>PIT 分位</th><th>分位变化</th>' +
      '<th>历史带</th><th>状态轴</th><th>赔率轴</th><th>数据日</th><th>备注</th></tr></thead><tbody>';
    all.forEach(function (r) {
      h += '<tr data-group="' + esc(r.group) + '">' +
        '<td>' + esc(r.name) + '</td><td>' + esc(r.group) + '</td>' +
        '<td>' + esc(rvN(r.value, 2)) + esc(r.unit || "") + '</td>' +
        '<td>' + rvBar(r.pct) + '</td><td>' + esc(rvS(r.delta_pct, 1)) + '</td>' +
        '<td>' + rvPill(r.band, "mid") + '</td>' +
        '<td>' + rvStancePill(r.stance) + '</td><td>' + rvOddsPill(r.odds_label || r.odds, r.odds_state) + '</td>' +
        '<td><span class="src">' + esc(r.date || "—") + '</span></td>' +
        '<td style="white-space:normal" title="' + esc(r.evidence || r.note || "") + '">' +
        esc(r.note || "") + '</td></tr>';
    });
    h += '</tbody></table></div>';
    return h + rvFoot(sec);
  }

  function rvVerifiability(sec) {
    if (!sec.available) {
      return rvWarn("本轮没有 data/research_cards.json 或研究校验为空；不显示可验证性结论。") +
        rvFoot(sec);
    }
    var c = sec.counts || {}, m = sec.meta || {};
    var h = '<div class="kpi-grid">' +
      rvKpi("可检验", esc(c.testable || 0), "平衡通过且 MDE≤阈值") +
      rvKpi("尾部失衡", esc(c.unbalanced || 0), "70/30 分组不可读") +
      rvKpi("功效不足", esc(c.low_power || 0), "MDE 超过最小效应") +
      rvKpi("序列", esc(m.n_keys || 0), "赔率 " + esc(m.n_odds || 0) + " / IC " + esc(m.n_ic || 0)) +
      '</div>';
    h += rvWarn("可检验性不是有效性；testable 只表示这张卡能做 20 日赔率检验。审计日 " +
      (m.as_of || "—") + "；0 verified 时不翻 catalog，unbalanced/low_power 不是反向信号。");
    h += '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:10px 0">' +
      '<select id="rvVerifyStatus" style="padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg)">' +
      '<option value="all">全部状态</option><option value="testable">可检验</option>' +
      '<option value="unbalanced">尾部失衡</option><option value="low_power">功效不足</option>' +
      '<option value="no_data">无数据</option></select>' +
      '<input id="rvVerifyQ" placeholder="搜索 key / 名称" style="padding:4px 8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);width:220px">' +
      '<span class="src">共 ' + (sec.rows || []).length + ' 条</span></div>';
    h += '<div class="tables"><table class="d" id="rvVerifyTable"><thead><tr>' +
      '<th>序列</th><th>组</th><th>可检验性</th><th>n</th><th>平衡</th><th>n_eff</th>' +
      '<th>MDE(pp)</th><th>赔率五态</th><th>IC(20d/q)</th></tr></thead><tbody>';
    (sec.rows || []).forEach(function (r) {
      var label = r.status === "testable" ? "可检验"
        : (r.status === "unbalanced" ? "尾部失衡"
          : (r.status === "low_power" ? "功效不足" : "无数据"));
      var odds = r.odds_state
        ? (r.odds_state === "verified" ? "已验证"
          : (r.odds_state === "null" ? "无显著" : "样本不足"))
        : "—";
      var text = (String(r.key || "") + " " + String(r.name || "")).toLowerCase();
      h += '<tr data-status="' + escAttr(r.status || "") + '" data-text="' + escAttr(text) + '">' +
        '<td><b>' + esc(r.name || r.key) + '</b> <span class="src">' + esc(r.key) + '</span></td>' +
        '<td>' + esc(r.group || "—") + '</td><td>' + esc(label) + '</td>' +
        '<td>' + esc(r.n === null || r.n === undefined ? "—" : r.n) + '</td>' +
        '<td>' + esc(r.balance === null || r.balance === undefined ? "—" : rvN(r.balance, 2)) + '</td>' +
        '<td>' + esc(r.n_eff === null || r.n_eff === undefined ? "—" : rvN(r.n_eff, 1)) + '</td>' +
        '<td>' + esc(r.mde_pp === null || r.mde_pp === undefined ? "—" : rvN(r.mde_pp, 2)) + '</td>' +
        '<td>' + esc(odds) + '</td>' +
        '<td>' + esc(r.ic === null || r.ic === undefined ? "—" : rvN(r.ic, 3) + " / " + rvN(r.ic_q, 3)) + '</td></tr>';
    });
    h += '</tbody></table></div>';
    return h + rvFoot(sec);
  }

  function rvAudit(sec) {
    if (!sec.available) {
      return rvWarn("本轮没有 data/odds_audit.json 或审计为空；赔率轴只显示 catalog 的历史依据，不给新结论。") +
        rvFoot(sec);
    }
    var c = sec.counts || {}, m = sec.meta || {};
    var h = '<div class="kpi-grid">' +
      rvKpi("研究审计 verified", esc(c.verified || 0), "OOS + placebo + 控价全过") +
      rvKpi("weak", esc(c.weak || 0), "方向一致但证据不足") +
      rvKpi("null", esc(c.null || 0), "CI 可排除最小效应") +
      rvKpi("insufficient", esc(c.insufficient || 0), "样本/平衡/功效不足") +
      rvKpi("可测格子", esc(m.n_tested || 0), "共 " + esc(m.n_cells || 0) + " 格") +
      '</div>';
    h += rvWarn("研究审计是历史证据，不是次日方向；" + (m.experiment || "—") +
      " @ " + (m.as_of || "—") + "；0 verified 时不翻 catalog。" +
      (sec.research && sec.research.available
        ? " 可检验性 " + (sec.research.counts.testable || 0) + " / 尾部失衡 " +
          (sec.research.counts.unbalanced || 0) + " / 功效不足 " +
          (sec.research.counts.low_power || 0) + "（" + (sec.research.as_of || "—") +
          "，与情绪卡片/日报同一份 research_cards）"
        : " 研究校验暂不可用。"));
    var rows = (sec.rows || []).map(function (r) {
      var ci = Array.isArray(r.ci_pp) && r.ci_pp[0] !== null
        ? "[" + rvN(r.ci_pp[0], 2) + ", " + rvN(r.ci_pp[1], 2) + "]"
        : "—";
      var yn = function (v) { return v === true ? "✓" : (v === false ? "×" : "—"); };
      var power = r.power === "testable" ? "可检验"
        : (r.power === "unbalanced" ? "尾部失衡"
          : (r.power === "low_power" ? "功效不足" : "—"));
      return [esc(r.name || r.key) + ' <span class="src">' + esc(r.key) + '</span>',
        esc(r.h || "—") + "日", esc(rvS(r.effect_pp, 2)),
        ci, esc(r.q === null || r.q === undefined ? "—" : rvN(r.q, 3)),
        esc(r.n_eff === null || r.n_eff === undefined ? "—" : rvN(r.n_eff, 1)),
        esc(r.mde_group_pp === null || r.mde_group_pp === undefined ? "—" : rvN(r.mde_group_pp, 1)),
        '<span class="src">' + esc(power) + '</span>',
        yn(r.wf_pass), yn(r.placebo_ok),
        rvPill(r.status || "—", r.status === "verified" ? "bull" : "mid") +
        (r.reason ? ' <span class="src">' + esc(r.reason) + '</span>' : '')];
    });
    h += rvTable(["序列", "周期", "效应(pp)", "95%CI", "q", "n_eff", "MDE(pp)",
      "可检验性", "OOS", "placebo", "判定"], rows);
    return h + rvFoot(sec);
  }

  function rvStructure(sec) {
    var h = '';
    // 结构主线由页首摘要渲染（结构章不再重复同一段文字，v3）。
    // 1) 状态 × 赔率四象限
    var qs = sec.quadrants || [];
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">状态 × 赔率四象限</span>' +
      '<span class="sec-sub">只放有项目内审计依据的序列；空白象限是常态，不是漏算</span></div>';
    h += '<div class="grid2">' + qs.map(function (q) {
      return rvMini('<span style="font-size:12px">' + esc(q.label) + '（' + esc(q.n) + '）</span>',
        '<span style="font-size:13px">' + esc((q.items || []).map(function (x) {
          return x.name + " " + rvN(x.pct, 1);
        }).join("、") || "—") + '</span>', esc(q.text));
    }).join("") + '</div>';

    // 2) 跨市场共识 / 分歧（story = 跨组视图，成员可重叠、不可求和）
    var cs = sec.consensus || [];
    var crows = cs.map(function (c) {
      var detail = (c.items || []).map(function (x) {
        return esc(x.name) + " " + rvN(x.pct, 1) +
          (x.normalized ? "→偏热 " + rvN(x.hot_pct, 1) : " (无方向)");
      }).join("；") || "—";
      var grp = '<div class="src">取自 ' + esc((c.groups || []).join(" / ") || "—") + '</div>';
      return [esc(c.group) + grp, '<span style="white-space:normal">' + esc(c.question) + '</span>',
        esc(c.n), esc(rvN(c.spread, 1)),
        (c.verdict.indexOf("分岔") >= 0 ? rvPill(c.verdict, "warn") : rvPill(c.verdict, "mid")),
        '<span style="white-space:normal">' + detail + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">跨市场共识 / 分歧</span>' +
      '<span class="sec-sub">故事是跨组视图（成员可重叠、不可求和）：先按 stance 把反向指标归一成' +
      '「状态偏热程度分位」，再在同一故事内部比分歧</span></div>';
    h += rvTable(["故事组", "要回答的问题", "序列数", "冷热分位差", "结论", "归一后分位明细"], crows);

    // 3) 便宜度股债归因
    var v = sec.valuation || {};
    if (v.available) {
      h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">便宜度股债归因</span>' +
        '<span class="sec-sub">便宜是股端真便宜，还是低利率造成的错觉</span></div>';
      h += '<div class="grid2">' +
        rvMini('<span style="font-size:12px">估值三证据同步性</span>',
          '<span style="font-size:12px">' + esc(v.sync) + '</span>', "ERP / 破净率 / 底部共振度") +
        rvMini('<span style="font-size:12px">股端 vs 债端</span>',
          '<span style="font-size:12px">' + esc(v.illusion) + '</span>',
          "债券端贡献 " + rvN(v.bond_pct_pct, 1) + " 分位") + '</div>';
      h += rvTable(["序列", "PIT 分位", "历史带", "数据日"], (v.rows || []).map(function (r) {
        return [esc(r.name), rvBar(r.pct), rvPill(r.band, "mid"),
          '<span class="src">' + esc(r.date || "—") + '</span>'];
      }));
    }

    // 4) 历史同分位坐标
    var co = sec.coordinates || [];
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">历史同分位坐标</span>' +
      '<span class="sec-sub">纯历史定位：不给之后收益分布，不构成预测器</span></div>';
    h += rvTable(["序列", "当前分位", "历史带", "同类观测点", "最近几次（间隔≥20 观测点）"],
      co.map(function (r) {
        var a = r.analogues || {};
        return [esc(r.name), rvBar(r.pct), rvPill(r.band, "mid"),
          esc(a.n_total || 0) + "（" + rvP(a.share, 1) + "）",
          '<span style="white-space:normal">' + ((a.items || []).map(function (x) {
            return esc(x.date) + "(" + rvN(x.pct, 0) + "分位/" + rvN(x.value, 2) + ")";
          }).join("、") || "—") + '</span>'];
      }));
    return h + rvFoot(sec);
  }

  function rvHygiene(sec) {
    var h = '';
    if (sec.n_hit) h += rvWarn("本日 " + esc(sec.n_hit) + " 条读法约束动态命中，另有 " +
      esc(sec.n_always || 0) + " 条长期边界。数据不删、不插值，只改解读方式。");
    else if (sec.n_always) h += rvWarn("本日无动态命中；" + esc(sec.n_always) + " 条长期边界仍然适用。");
    var rows = (sec.rows || []).map(function (r) {
      return [esc(r.name), rvLevelPill(r.level, r.hit, r.always), r.hit ? "是" : "否",
        '<span style="white-space:normal">' + esc(r.detail || "") + '</span>',
        '<span style="white-space:normal">' + esc(r.action || "") + '</span>'];
    });
    h += rvTable(["规则", "级别", "命中", "依据", "读法调整"], rows);
    var stale = (sec.stale || []).map(function (s) {
      return [esc(s.name), esc(s.as_of), esc(s.lag_obs), esc(s.lag_days),
        '<span class="src stale">截止日落后</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">截止日落后序列</span>' +
      '<span class="sec-sub">每个数字标自己的截止日，绝不做当日归因</span></div>';
    h += rvTable(["序列", "截止日", "落后观测点", "允许滞后", "状态"], stale, "无落后序列");
    var missing = (sec.missing || []).map(function (m) {
      return [esc(m.name || m.key || m), "—", "—", "—", '<span class="pill warn">本次缺失</span>'];
    });
    if (missing.length) {
      h += '<div class="sec-head" style="margin-top:12px"><span class="sec-title">本次缺失</span></div>';
      h += rvTable(["序列", "截止日", "落后观测点", "允许滞后", "状态"], missing);
    }
    return h + rvFoot(sec);
  }

  function rvBreadth(sec) {
    var tm = sec.ticket_vs_money || {}, ad = sec.ad_line_split || {},
      fs = sec.fast_slow || {}, cc = sec.concentration || {};
    var h = '<div class="grid2">' +
      rvMini("票的广度 vs 钱的广度",
        rvN(tm.adv_share, 1) + "% → " + rvN(tm.up_vol_share, 1) + "%",
        "差 " + rvS(tm.gap, 2) + "pp · " + esc(tm.verdict || "")) +
      rvMini("ADL 与指数分岔", esc(ad.text || "—"),
        "沪深300 20日 " + rvS(ad.hs300_chg20, 2) + "% · ADL 20日 " + rvS(ad.ad_line_chg20, 1)) +
      rvMini("快宽度 vs 慢宽度", rvS(fs.osc, 2) + " / " + rvS(fs.net, 2),
        fs.normal_divergence ? "常规背离形态" : "未出现常规背离") +
      rvMini("成交额集中度", rvN(cc.top5_ratio, 2) + "%",
        "有效票数 " + rvN(cc.effective_n, 0) + " · 前5占比历史 " + rvN(cc.top5_pct, 1) + " 分位") +
      '</div>';
    var rows = (sec.rows || []).map(function (r) {
      return [esc(r.name), esc(rvN(r.value, 2)) + esc(r.unit || ""), rvBar(r.pct),
        esc(rvS(r.change20, 2)), '<span class="src">' + esc(r.date || "—") + '</span>'];
    });
    h += rvTable(["指标", "当前值", "PIT 分位", "20 日变化", "数据日"], rows);
    return h + rvFoot(sec);
  }

  function rvVolatility(sec) {
    var sv = sec.spot_vol || {}, q = sec.quadrant || {};
    var h = '<div class="grid2">' +
      rvMini("股跌—隐波相关（60日）", rvN(sv.corr60, 3),
        "前 60 日 " + rvN(sv.corr_prev60, 3) + " · " + esc(sv.text || "")) +
      rvMini("VRP 四象限", esc(q.state || "—"),
        "IV " + rvN(q.iv, 2) + " − RV " + rvN(q.rv, 2) + " = " + rvN(q.vrp, 2) + "pp") +
      rvMini("自建 IV 分位差", rvN(sec.iv_pct_spread, 1) + " 分位",
        "多标的 IV 历史位置离散度，看风格分化") +
      '</div>';
    var rows = (sec.rows || []).map(function (r) {
      return [esc(r.name), esc(rvN(r.value, 2)), rvBar(r.pct),
        rvPill(r.band, "mid"), esc(rvS(r.z, 2)),
        '<span class="src">' + esc(r.date || "—") + '</span>'];
    });
    h += rvTable(["指标", "当前值", "PIT 分位", "历史带", "水平 z", "数据日"], rows);
    return h + rvFoot(sec);
  }

  function rvCapital(sec) {
    var tw = sec.three_way || {}, wl = sec.who_levers || {}, sf = sec.safety || {};
    var h = '<div class="grid2">' +
      rvMini("价—量—杠杆 20 日方向", esc(tw.verdict || "—"),
        "指数 " + rvS(tw.idx_chg20, 2) + "% · 两融 " + rvS(tw.margin_chg20, 2) +
        "% · 换手 " + rvS(tw.turnover_chg20, 3)) +
      rvMini("谁在加杠杆", esc(wl.label || "—"),
        "参与率 " + rvN(wl.part_rate_pct, 1) + " 分位 · 余额 20 日 " + rvS(wl.margin_chg20, 2) + "%") +
      rvMini("安全垫距离", rvN(sf.safety_gap, 2),
        "维保比例 " + rvN(sf.maintenance_ratio, 2) + "% · 历史 " + rvN(sf.maintenance_pct, 1) + " 分位") +
      '</div>';
    var rows = (sec.flows || []).map(function (r) {
      return [esc(r.name), '<span class="src' + (r.fresh ? "" : " stale") + '">' + esc(r.as_of || "—") + '</span>',
        esc(r.lag_days), esc(rvN(r.value, 2)), rvBar(r.pct),
        r.fresh ? '<span class="pill ok">按口径到位</span>' : '<span class="pill warn">落后</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">四方增量资金截止日对照</span>' +
      '<span class="sec-sub">不同发布频率绝不混做当日归因</span></div>';
    h += rvTable(["资金口径", "数据截止日", "允许滞后(交易日)", "当前值", "PIT 分位", "到位"], rows);
    if ((sec.as_of_distinct || []).length) {
      h += rvBullets(["本卡出现的不同截止日：" + sec.as_of_distinct.join("、")]);
    }
    return h + rvFoot(sec);
  }

  function rvEtfShare(sec) {
    var lin = sec.lineage || {};
    var h = '<div class="grid2">' +
      rvMini("纳入标的", esc(lin.n_funds || 0) + " 只",
        "按指数分组的份额堆积；份额≠资金额") +
      rvMini("日频覆盖 / 降级快照", esc(lin.n_history_full || 0) + " / " + esc(lin.n_snapshot_only || 0),
        "沪市交易所日频 / 深市 TDX cnfebd 回填") +
      rvMini("TDX 回填", esc(lin.n_tdx_backfill || 0) + " 只 / " + esc(lin.tdx_rows || 0) + " 行",
        "按真实截止日回填，与官方表逐份对账") +
      rvMini("深市起点", esc(lin.szse_start || "—"),
        "更早无免费日频源，留空不伪造") +
      '</div>';
    h += '<div id="chart-rv-etf-share" style="height:270px;width:100%"></div>';
    h += '<div class="note"><b>读图</b>：纵轴为<b>亿份</b>（各 ETF 净值不同，份额相加不是资金额）；'
      + '周频抽样只做展示，<b>深市成分自 2025-12 起由 TDX 回填</b>，起点前后成分变化不等于申购潮。'
      + '</div>';
    var gkeys = ["hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500"];
    var gname = {hs300: "沪深300", sz50: "上证50", zz500: "中证500", zz1000: "中证1000",
      kcb: "科创50", cyb: "创业板", a500: "A500"};
    var irows = gkeys.map(function (g) {
      var r = (sec.index_total || {})[g] || {};
      return [esc(gname[g]), esc(rvN(r.cur, 0)), esc(rvN(r.peak, 0)), rvBar(r.retention_pct),
        '<span class="src">' + esc(r.peak_date || "—") + '</span>',
        '<span class="pill info">' + esc(r.basis || "—") + '</span>',
        '<span>' + esc(r.note || "") + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">指数分组 · 同口径留存比</span>' +
      '<span class="sec-sub">当前 ÷ 同序列日频历史峰值；沪深300/500/1000/A500 组内深市成分自 2025-12 起计入</span></div>';
    h += rvTable(["指数组", "当前亿份", "峰值亿份", "留存比", "峰值日", "口径", "提示"], irows);
    var frows = (sec.fund_retention || []).map(function (r) {
      return [esc(r.code), esc(r.name), esc(r.index),
        esc(rvN(r.cur, 1)), esc(rvN(r.peak, 2)),
        rvBar(r.retention_pct), rvBar(r.quarter_retention),
        '<span class="src">' + esc(r.peak_date || "—") + '</span>',
        esc(rvS(r.daily_z, 1)),
        '<span class="pill ' + (r.exchange === "SSE" ? "ok" : "info") + '">' +
          esc(r.basis || "") + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">逐只留存比</span>' +
      '<span class="sec-sub">沪市=交易所日频；深市=TDX F10 日频（与官方表逐份对账一致）；'
      + '东财季末份额只作交叉锚点，口径不同、绝不互除</span></div>';
    h += rvTable(["代码", "名称", "指数", "当前亿份", "日频峰值", "日频留存比",
      "季末锚点留存比", "峰值日", "日变更 z", "口径"], frows);
    h += rvBullets(sec.lines);
    return h + rvFoot(sec);
  }

  function rvBasis(sec) {
    var h = '';
    if ((sec.stale_spot_products || []).length) {
      var why = [];
      var lagged = sec.lagged_spot_products || [], never = sec.no_spot_products || [];
      if (lagged.length) why.push(esc(lagged.join("、")) + " 现货滞后超过 5 天容忍度");
      if (never.length) why.push(esc(never.join("、")) + " 全期无现货映射");
      h += rvWarn((why.join("；") || "现货序列不齐") +
        "；本日这些合约走同日跨期年化价差降级口径，跨品种比较必须用同一口径。");
    }
    h += '<div id="chart-rv-basis" style="height:240px;width:100%"></div>';
    var cs = sec.cross_style || {};
    var h2 = '<div class="grid2">' +
      rvMini("跨品种对冲需求", rvN(cs.diff, 1) + " bp",
        esc(cs.metric || "") + " · IC " + rvN(cs.IC, 1) + " / IM " + rvN(cs.IM, 1)) +
      rvMini("结论", '<span style="font-size:13px">' + esc(cs.text || "—") + '</span>',
        esc(cs.note || "")) +
      '</div>';
    h += h2;

    var rows = [];
    (sec.rows || []).forEach(function (p) {
      (p.contracts || []).forEach(function (c) {
        rows.push([esc(p.product), esc(c.contract), esc(c.days),
          esc(rvN(c.close, 1)), c.spot === null || c.spot === undefined ? "—" : esc(rvN(c.spot, 1)),
          esc(rvN(c.basis_bp, 1)), esc(rvN(c.annual_bp, 1)),
          esc(rvN(c.calendar_bp, 1)), esc(rvN(c.calendar_annual, 1)),
          c.basis_kind === "spot" ? '<span class="pill ok">现货</span>' : '<span class="pill info">跨期</span>',
          esc(rvN(c.oi, 0))]);
      });
    });
    h += rvTable(["品种", "合约", "剩余天数", "期货收盘", "现货", "基差 bp", "年化 bp",
      "跨期 bp", "跨期年化", "口径", "持仓量"], rows);
    var dec = (sec.decomposition || []).map(function (r) {
      return [esc(r.product), esc(r.contract), esc(rvS(r.fut_chg, 3)) + "%",
        esc(rvS(r.spot_chg, 3)) + "%", esc(rvS(r.basis_chg, 1)) + " bp", esc(r.driver || "")];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">基差变化归因</span>' +
      '<span class="sec-sub">仅有现货映射的合约可拆期货端 / 现货端</span></div>';
    h += rvTable(["品种", "合约", "期货日涨跌", "现货日涨跌", "基差变化", "主导端"], dec,
      "本日无可拆的现货口径合约");
    return h + rvFoot(sec);
  }

  function rvOptions(sec) {
    var q = sec.quadrant || {};
    var h = '<div class="grid2">' +
      rvMini("PCR 分位差", rvN(sec.pct_spread, 1) + " 分位",
        "三标的只比 PIT 分位，绝对值不可跨标的比") +
      rvMini("PCR × IV 象限", '<span style="font-size:13px">' + esc(q.text || "—") + '</span>',
        "PCR " + rvN(q.pcr_pct, 1) + " 分位 · IV " + rvN(q.iv_pct, 1) + " 分位；" + esc(q.note || "")) +
      '</div>';
    var rows = (sec.rows || []).map(function (r) {
      return [esc(r.name), esc(rvN(r.value, 3)), rvBar(r.pct), esc(rvS(r.delta_pct, 1)),
        rvPill(r.band, "mid"), '<span class="src">' + esc(r.date || "—") + '</span>'];
    });
    h += rvTable(["PCR 序列", "当前值", "PIT 分位", "分位日变化", "历史带", "数据日"], rows);
    var vv = (sec.volume_vs_oi || []).map(function (r) {
      return [esc(r.underlying), esc(rvN(r.volume_pcr, 3)), esc(rvN(r.oi_pcr, 3)),
        esc(rvS(r.gap, 3)), '<span style="white-space:normal">' + esc(r.text || "") + '</span>'];
    });
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">成交 PCR vs 持仓 PCR</span>' +
      '<span class="sec-sub">逐合约 EOD 聚合 · 仅 ' + esc((sec.eod_days || []).length) +
      ' 个交易日（' + esc((sec.eod_days || [])[0] || "—") + ' 起），样本不足只展示不解读</span></div>';
    h += rvTable(["标的", "成交 PCR", "持仓 PCR", "差值", "流量 vs 存量"], vv);
    return h + rvFoot(sec);
  }

  function rvMatrixTable(block) {
    if (!block || !block.matrix) return "";
    var states = block.states || [];
    var head = ["当前状态", "样本 n"].concat(states.map(function (s) { return "→ " + esc(s); }));
    var body = states.map(function (s) {
      var m = block.matrix[s] || {};
      var cells = states.map(function (t) {
        var p = (m.p || {})[t], n = (m.next || {})[t] || 0;
        return '<span title="转移次数 ' + esc(n) + '">' +
          (p === undefined ? "—" : esc(rvN(p * 100, 1)) + "%") + '</span>';
      });
      return [rvPill(s, s === block.current ? "warn" : "mid"), esc(m.total || 0)].concat(cells);
    });
    return rvTable(head, body);
  }

  function rvRegimes(sec) {
    var st = sec.stress || {}, br = sec.breadth || {};
    var next = sec.next_from_current || {};
    var h = '<div class="kpi-grid">' +
      rvKpi("当前压力状态", esc(st.current || "—"), "已持续 " + esc(st.current_run || 0) + " 个交易日") +
      rvKpi("状态样本", esc(st.n || 0), "一阶转移计数") +
      rvKpi("当前宽度状态", esc(br.current || "—"), "已持续 " + esc(br.current_run || 0) + " 个交易日") +
      rvKpi("宽度样本", esc(br.n || 0), "30/70 分档状态化") +
      '</div>';
    h += '<div class="sec-head"><span class="sec-title">压力状态一阶转移矩阵</span>' +
      '<span class="sec-sub">行和为 100%（末日不计）；悬停看转移次数</span></div>';
    h += rvMatrixTable(st);
    var avg = st.avg_run || {};
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">平均停留天数 / 从当前状态出发</span></div>';
    h += rvBullets(Object.keys(avg).map(function (k) {
      return esc(k) + "：平均停留 " + rvN(avg[k], 1) + " 天" +
        (k === st.current ? "；下一步经验频率 " + Object.keys(next).map(function (t) {
          return esc(t) + " " + rvN((next[t] || 0) * 100, 1) + "%";
        }).join(" / ") : "");
    }));
    h += '<div class="sec-head" style="margin-top:12px"><span class="sec-title">宽度状态转移矩阵</span>' +
      '<span class="sec-sub">' + esc(br.method || "") + '</span></div>';
    h += rvMatrixTable(br);
    return h + rvFoot(sec);
  }

  // v3：序列身份只在证据表落一份，血缘表按 key 取备注；v2 归档仍有内联 note。
  function rvIdentity() {
    var out = {};
    var rows = (((D || {}).sections || {}).evidence || {}).rows || [];
    rows.forEach(function (r) { if (r && r.key) out[r.key] = r; });
    return out;
  }

  function rvLineage(sec) {
    var ident = rvIdentity();
    var h = '<div class="kpi-grid">' +
      rvKpi("序列总数", esc(sec.n_total || 0), "声明式目录 catalog.SPECS") +
      rvKpi("按口径到位", esc(sec.n_fresh || 0), "各自滞后口径内") +
      rvKpi("截止日落后", esc(sec.n_stale || 0), "标日期，不做当日归因") +
      rvKpi("本次缺失", esc(sec.n_missing || 0), "显示「—」不插值") +
      rvKpi("章节降级", esc((sec.section_errors || []).length), "逐章节隔离，不拖垮整页") +
      '</div>';
    var prod = (sec.products || []).map(function (p) {
      return [esc(p.name), '<span class="src' + (p.available ? "" : " stale") + '">' +
        esc(p.as_of || "无日期字段") + '</span>',
        p.available ? '<span class="pill ok">可用</span>' : '<span class="pill warn">缺失</span>'];
    });
    h += rvTable(["上游产物", "数据截止日", "状态"], prod);
    var gs = sec.groups || {};
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">序列分组</span></div>' +
      '<div>' + Object.keys(gs).map(function (k) {
        return '<span class="src" style="margin-right:6px">' + esc(k) + ' ' + esc(gs[k]) + '</span>';
      }).join("") + '</div>';
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">已知数据边界</span></div>';
    h += rvBullets(sec.known_boundaries || []);

    var all = sec.sources || [];
    var opts = ['<option value="all">全部分组</option>'].concat(Object.keys(gs).map(function (g) {
      return '<option value="' + esc(g) + '">' + esc(g) + '（' + esc(gs[g]) + '）</option>';
    })).join("");
    h += '<div class="sec-head" style="margin-top:14px"><span class="sec-title">逐序列血缘</span>' +
      '<span class="sec-sub"><select id="linGroup" aria-label="按分组过滤">' + opts + '</select> 共 ' +
      esc(all.length) + ' 条</span></div>';
    h += '<div class="tables"><table class="d" id="linTable"><thead><tr>' +
      '<th>序列</th><th>分组</th><th>源文件</th><th>字段</th><th>截止日</th><th>样本 n</th>' +
      '<th>允许滞后</th><th>观测滞后</th><th>状态</th><th>备注</th></tr></thead><tbody>';
    all.forEach(function (r) {
      h += '<tr data-group="' + esc(r.group) + '">' +
        '<td>' + esc(r.name) + '</td><td>' + esc(r.group) + '</td>' +
        '<td>' + esc(r.file) + '</td><td>' + esc(r.field) + '</td>' +
        '<td><span class="src' + (r.fresh ? "" : " stale") + '">' + esc(r.as_of || "—") + '</span></td>' +
        '<td>' + esc(r.n) + '</td><td>' + esc(r.lag_days) + '</td><td>' + esc(r.lag_obs) + '</td>' +
        '<td>' + (r.missing ? '<span class="pill warn">缺失</span>' :
          (r.fresh ? '<span class="pill ok">到位</span>' : '<span class="pill info">按口径滞后</span>')) + '</td>' +
        '<td style="white-space:normal">' + esc(r.note || (ident[r.key] || {}).note || "") + '</td></tr>';
    });
    h += '</tbody></table></div>';
    if ((sec.section_errors || []).length) {
      h += rvWarn("章节降级：" + sec.section_errors.join(" / "));
    }
    return h + rvFoot(sec);
  }

  function rvFallback(sec, data) {
    if (sec.degraded) {
      return rvWarn("章节降级：" + (sec.reason || "构建时异常")) + rvNote(sec);
    }
    var rows = Object.keys(sec).filter(function (k) {
      return k !== "title" && typeof sec[k] !== "object";
    }).map(function (k) {
      return [esc(k), esc(String(sec[k]))];
    });
    return rvTable(["字段", "值"], rows) + rvNote(sec);
  }

  // ------------------------------------------------------------ 注册表（与后端 SECTIONS 一一对应）
  // 顺序 = 四段：今天 → 账本 → 派生 → 口径与边界（后端 order 见 sections/__init__.py）
  var RV_ORDER = ["narrative", "anomalies", "evidence", "structure", "breadth", "volatility",
    "capital", "etf_share", "basis", "options", "regimes", "scorecard", "verifiability", "audit",
    "hygiene", "lineage"];
  var RV_META = {
    narrative: { group: "① 今天发生了什么", label: "叙事复盘", sub: "三段话 + 10 张指标卡", home: true },
    anomalies: { group: "① 今天发生了什么", label: "今日异常", sub: "历史上少见 ≠ 方向信号", home: true },
    evidence: { group: "② 账本", label: "两轴证据表", sub: "状态 / 赔率分开，保留分歧" },
    structure: { group: "③ 派生", label: "结构解读", sub: "几个独立市场讲的是不是同一个故事" },
    breadth: { group: "③ 派生", label: "宽广度结构", sub: "票的广度 vs 钱的广度" },
    volatility: { group: "③ 派生", label: "波动率结构", sub: "VRP / spot-vol / IV 分位差" },
    capital: { group: "③ 派生", label: "资金与杠杆", sub: "价—量—杠杆归因" },
    etf_share: { group: "③ 派生", label: "宽基ETF份额", sub: "累计堆积 / 同口径留存比（非仓位）" },
    basis: { group: "③ 派生", label: "升贴水期限结构", sub: "现货 / 跨期降级口径" },
    options: { group: "③ 派生", label: "期权 PCR", sub: "只比 PIT 分位" },
    regimes: { group: "③ 派生", label: "状态转移", sub: "体制变化是过程，不是事件" },
    scorecard: { group: "③ 派生", label: "判断结算", sub: "昨日判断今天对没对" },
    verifiability: { group: "④ 口径与边界", label: "可验证性总览", sub: "71 序列：能不能检验 / MDE / 平衡" },
    audit: { group: "④ 口径与边界", label: "研究审计", sub: "赔率/IC 证据、OOS 与五态判定" },
    hygiene: { group: "④ 口径与边界", label: "失真与降级", sub: "哪些卡片今天不能照常读" },
    lineage: { group: "④ 口径与边界", label: "数据血缘", sub: "每个数字的出处与截止日" }
  };
  // 区间尺：横轴是**分位**（0=历史最低，100=历史最高），红点是今天的分位。
  // 三处刻度 10/50/90 与标签同位置；标签写该分位对应的数值。
  // 不用「数值轴 p10→p90」的原因：读者会把它当分位轴，中位落在 33% 就像画错了；
  // 且极值卡片的今日标记会被钉在边缘，十张卡看起来一模一样。
  function rvScale(c) {
    var s = c.scale || {}, t = c.scale_txt || {};
    if (!isNum(c.pct) || c.verdict === "水平含趋势") return "";
    var p = Math.max(1, Math.min(99, c.pct));
    var h = '<div style="margin:8px 0 2px;padding:0 28px">' +
      '<div style="position:relative;height:10px;border-radius:5px;background:rgba(128,128,128,.14)">';
    [10, 50, 90].forEach(function (x) {
      h += '<span style="position:absolute;top:-2px;left:' + x + '%;width:1px;height:14px;' +
        'background:rgba(0,0,0,.22)"></span>';
    });
    h += '<span style="position:absolute;top:-3px;left:' + p + '%;width:12px;height:12px;' +
      'border-radius:50%;background:#e8633a;transform:translateX(-50%);' +
      'box-shadow:0 0 0 2px #fff"></span>';
    h += '</div><div style="position:relative;height:15px;font-size:11px;opacity:.65;margin-top:5px">' +
      '<span style="position:absolute;left:10%;transform:translateX(-50%);white-space:nowrap">' +
      '10% 位 ' + esc(t.p10 || "") + '</span>' +
      '<span style="position:absolute;left:50%;transform:translateX(-50%);white-space:nowrap">' +
      '中位 ' + esc(t.p50 || "") + '</span>' +
      '<span style="position:absolute;left:90%;transform:translateX(-50%);white-space:nowrap">' +
      '90% 位 ' + esc(t.p90 || "") + '</span></div></div>';
    return h;
  }

  // 5/20/60 日三档前瞻：固定量程（±2% 满格），0.00% 不画柱，超过满格加箭头
  function rvHorizonBars(c) {
    var f = c.fwd || {}, rows = [], FULL = 3.0;
    [5, 20, 60].forEach(function (k) {
      var d = f[String(k)];
      if (d && isNum(d.med) && isNum(d.down)) rows.push([k, d]);
    });
    if (!rows.length) return "";
    var h = '<div style="margin:8px 0 2px">' +
      '<div style="font-size:10px;opacity:.45;text-align:right;margin-bottom:2px">' +
      '固定标尺：满格 ±' + FULL + '%，超过加 ›</div>';
    rows.forEach(function (r) {
      var k = r[0], d = r[1], abs = Math.abs(d.med);
      var pos = d.med >= 0, color = pos ? "#e8633a" : "#2aa876";
      var over = abs > FULL;
      var w = Math.min(50, abs / FULL * 50);
      h += '<div style="display:flex;align-items:center;font-size:12px;margin:3px 0">' +
        '<span style="width:42px;opacity:.7">' + k + ' 日</span>' +
        '<span style="width:58px;text-align:right;color:' + color + ';font-weight:600">' +
        esc(rvS(d.med, 2)) + '%</span>' +
        '<span style="position:relative;flex:1;height:12px;margin:0 8px;' +
        'background:rgba(128,128,128,.12);border-radius:6px">' +
        '<span style="position:absolute;left:50%;top:0;width:1px;height:12px;' +
        'background:rgba(128,128,128,.55)"></span>' +
        (w > 0.2
          ? (pos
            ? '<span style="position:absolute;left:50%;top:2px;height:8px;width:' + w +
              '%;background:' + color + ';border-radius:0 4px 4px 0"></span>'
            : '<span style="position:absolute;right:50%;top:2px;height:8px;width:' + w +
              '%;background:' + color + ';border-radius:4px 0 0 4px"></span>')
          : '') +
        (over ? '<span style="position:absolute;' + (pos ? 'right:-13px' : 'left:-13px') +
          ';top:-2px;color:' + color + ';font-size:13px;line-height:14px">' +
          (pos ? '›' : '‹') + '</span>' : '') +
        '</span>' +
        '<span style="width:62px;text-align:right;opacity:.6">下跌 ' +
        esc(rvN(d.down, 0)) + '%</span></div>';
    });
    return h + '</div>';
  }

  // 叙事复盘：结论先行 + 位置条 + 三个锚 + 「怎么看这一项」折叠
  function rvNarrative(sec) {
    var h = '';
    if (sec.degraded) return rvWarn("叙事章节降级：" + sec.degraded) + rvFoot(sec);
    if (sec.market) {
      h += '<div style="font-size:14px;margin:0 0 12px">' + esc(sec.market) + '</div>';
    }
    (sec.lead || []).forEach(function (p) {
      h += '<div style="margin:0 0 10px;font-size:14px;line-height:1.7">' +
        '<b>' + esc(p.title) + '。</b>' + esc(p.text) + '</div>';
    });
    if (sec.summary) {
      h += '<div style="margin:12px 0;padding:10px 12px;border-left:3px solid #5b8ff9;' +
        'background:rgba(91,143,249,.08);font-size:14px;font-weight:600">' + esc(sec.summary) + '</div>';
    }
    if (sec.cards && sec.cards.length) {
      h += '<div style="font-size:12px;opacity:.75;margin:4px 0 2px;line-height:1.9">跳到：' +
        sec.cards.map(function (c) {
          return '<a href="#narr-' + esc(c.key) + '" style="margin-right:10px">' +
            esc(c.name) + '</a>';
        }).join("") + '</div>';
    }
    (sec.cards || []).forEach(function (c) {
      h += '<div id="narr-' + esc(c.key) + '" style="background:var(--bg-card);' +
        'border:1px solid var(--line);border-radius:var(--radius);margin:12px 0;overflow:hidden">';
      // 标题栏：色条 + 加粗标题 + 右侧当前值，用 --bg-soft 与正文区分开
      h += '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;' +
        'padding:10px 14px;background:var(--bg-soft);border-bottom:1px solid var(--line)">' +
        '<span style="display:flex;align-items:center;gap:8px;min-width:0">' +
        '<span style="display:inline-block;width:4px;height:16px;border-radius:2px;' +
        'background:var(--brand);flex:none"></span>' +
        '<b style="font-size:16px;color:var(--ink);letter-spacing:.02em;overflow:hidden;' +
        'text-overflow:ellipsis;white-space:nowrap">' + esc(c.name) + '</b></span>' +
        '<span style="font-size:16px;font-weight:700;color:var(--ink);white-space:nowrap">' +
        esc(c.now) + '</span></div>';
      h += '<div style="padding:10px 14px 14px">';
      h += rvScale(c);
      var posTxt = isNum(c.pct) ? ("历史 " + rvN(c.pct, 0) + "% 分位（" + c.band + "）") : c.band;
      h += '<div style="font-size:12px;opacity:.75;margin:2px 0 8px">' + esc(posTxt) + ' · ' +
        esc(c.plain || "") +
        (c.chg ? ' · 较上一交易日 ' + esc(c.chg) : '') +
        (c.lag ? ' · ' + esc(c.lag) : '') + '</div>';
      h += '<div style="font-weight:600;margin:6px 0">' + esc(c.headline) + '</div>';
      (c.body || []).forEach(function (b) {
        h += '<div style="font-size:13px;margin:4px 0;line-height:1.6">' + esc(b) + '</div>';
      });
      if (c.fwd_note) {
        h += '<div style="font-size:13px;margin:8px 0 0">' + esc(c.fwd_note) + '</div>';
      }
      h += rvHorizonBars(c);
      if (c.analogs && c.analogs.length) {
        var items = c.analogs.map(function (a) {
          return esc(a.date) + '（' + (isNum(a.fwd20) ? esc(rvS(a.fwd20, 1)) + '%' : '—') + '）';
        }).join('、');
        h += '<div style="font-size:12px;opacity:.75;margin:4px 0 0">同档最近 ' +
          c.analogs.length + ' 次，括号内为之后 20 个交易日沪深300：' + items + '</div>';
      }
      h += '<div style="font-size:13px;margin:8px 0 0"><b>' + esc(c.closing) + '</b></div>';
      if (c.how && c.how.length) {
        h += '<div style="margin-top:8px;font-size:12px;line-height:1.7;opacity:.85">' +
          '<span style="font-weight:600">怎么看这一项：</span>';
        c.how.forEach(function (x) { h += '<div>· ' + esc(x) + '</div>'; });
        h += '</div>';
      }
      h += '</div></div>';
    });
    return h + rvFoot(sec);
  }

  var RV_RENDER = {
    narrative: rvNarrative,
    anomalies: rvAnomalies, scorecard: rvScorecard, hygiene: rvHygiene,
    evidence: rvEvidence, audit: rvAudit, verifiability: rvVerifiability, structure: rvStructure, breadth: rvBreadth,
    volatility: rvVolatility, capital: rvCapital, etf_share: rvEtfShare, basis: rvBasis,
    options: rvOptions, regimes: rvRegimes, lineage: rvLineage
  };

  // ------------------------------------------------------------ 页首 / 日期回看
  function rvDateBar() {
    var opts = HIST.map(function (x) {
      var v2 = x.hot !== undefined || x.cold !== undefined;
      var a = v2 ? (x.hot === undefined ? "—" : x.hot) : (x.bull === undefined ? "—" : x.bull);
      var b = v2 ? (x.cold === undefined ? "—" : x.cold) : (x.bear === undefined ? "—" : x.bear);
      var tag = v2 ? "偏热/偏冷" : "旧口径 偏多/偏空";
      return '<option value="' + esc(x.date) + '"' + (x.date === curDate ? " selected" : "") + '>' +
        esc(x.date) + ' · ' + tag + ' ' + esc(a) + ' / ' + esc(b) + '</option>';
    }).join("");
    var idx = -1;
    HIST.forEach(function (x, i) { if (x.date === curDate) idx = i; });
    var prev = (idx >= 0 && idx < HIST.length - 1) ? HIST[idx + 1].date : "";
    var next = (idx > 0) ? HIST[idx - 1].date : "";
    var h = '<div class="datebar" id="rvDateBar">' +
      '<button type="button" id="prevDate" title="更早"' + (prev ? "" : " disabled") + '>‹</button>' +
      '<select id="dateSel" aria-label="选择复盘交易日">' + opts + '</select>' +
      '<button type="button" id="nextDate" title="更新"' + (next ? "" : " disabled") + '>›</button>';
    if (curDate !== (LATEST.meta || {}).as_of) {
      h += '<button type="button" id="toLatest">回到最新</button>';
    }
    h += '<span class="hint" id="dateHint">归档 ' + esc(HIST.length) + ' 天' +
      (HIST.length ? ' · 最早 ' + esc(HIST[HIST.length - 1].date) : '') +
      ' · 只增不减，回看读当日快照</span></div>';
    return h;
  }

  function rvHeader(data) {
    var m = data.meta || {};
    var ev = (data.sections || {}).evidence || {};
    var hy = (data.sections || {}).hygiene || {};
    var sc = (data.sections || {}).scorecard || {};
    var lin = (data.sections || {}).lineage || {};
    var st = ev.stance_counts || {};
    var h = (typeof window.dailyViewSwitch === "function" ? window.dailyViewSwitch("review", curDate) : "") +
      rvDateBar();
    // v1 归档只有单轴 direction；回看时明确标旧口径，绝不拿今天的规则重算历史。
    if (!ev.stance_counts) {
      h += rvWarn("此归档为 v1 单轴方向口径（偏多/偏空），与当前两轴口径不可横向比较；"
        + "页面按当日快照原样展示，不用今天的规则重算。");
    }
    h += '<div class="card" data-toc="总览" data-toc-group="首页">' +
      '<div class="sec-head"><span class="sec-title">每日复盘 · ' + esc(m.as_of || "—") + '</span>' +
      '<span class="sec-sub">生成 ' + esc(m.generated_at || "—") +
      ' · ' + esc(m.n_sections || 0) + ' 章节 / 降级 ' + esc(m.n_degraded || 0) +
      ' · 构建 ' + esc(rvN(m.build_seconds, 2)) + 's · 零网络</span></div>';
    h += '<div class="kpi-grid">' +
      rvKpi("序列总数", esc(lin.n_total || 0), "声明式目录统一取数") +
      rvKpi("按口径到位", esc(lin.n_fresh || 0), "各自滞后内视为到位") +
      rvKpi("截止日落后", esc(lin.n_stale || 0), "详见失真标注") +
      rvKpi("状态偏热 / 偏冷",
        esc(st["状态偏热"] === undefined ? (ev.bull || 0) : st["状态偏热"]) + " / " +
        esc(st["状态偏冷"] === undefined ? (ev.bear || 0) : st["状态偏冷"]),
        // catalog 带项目内依据的条数 ≠ 研究审计 verified 条数，措辞分开，避免两个「已验证」打架。
        "catalog 有依据 " + esc((ev.verified || []).length) + " 条") +
      rvKpi("判断状态变化", esc(sc.n_changed || 0), "上一归档日观察项结算") +
      rvKpi("读法约束命中", esc(hy.n_hit || 0), "长期边界 " + esc(hy.n_always || 0) + " 条") +
      '</div>';
    h += rvBullets(data.narrative || []);
    h += '<div class="note"><b>归档</b>：' + esc((m.archive || {}).dir || "data/review") +
      ' · ' + esc((m.archive || {}).policy || "只增不减") +
      '；<b>PIT</b>：' + esc((m.pit || {}).rule || "所有序列在 as_of 截断") + '</div>';
    h += rvWarn(m.disclaimer || "本页为盘后派生复盘，不是点位预测。");
    return h + '</div>';
  }

  // ------------------------------------------------------------ 图表（主题色来自 CSS 变量）
  function rvAxisStyle() {
    return {
      axisLabel: { color: cssVar("--chart-axis-label"), fontSize: 10 },
      axisLine: { lineStyle: { color: cssVar("--chart-axis-line") } },
      splitLine: { lineStyle: { color: cssVar("--chart-split") } },
      nameTextStyle: { color: cssVar("--chart-axis-label"), fontSize: 10 }
    };
  }
  function rvBaseOption() {
    return {
      animation: false,
      textStyle: { color: cssVar("--text-2") },
      tooltip: {
        backgroundColor: cssVar("--chart-tip-bg"),
        borderColor: cssVar("--chart-tip-bd"),
        textStyle: { color: cssVar("--chart-tip-fg"), fontSize: 11 }
      },
      legend: { top: 2, right: 8, textStyle: { color: cssVar("--chart-legend"), fontSize: 11 } }
    };
  }
  function rvInitChart(id, option) {
    var el = document.getElementById(id);
    if (!el || !el.clientWidth || !window.echarts || !charts) return;
    var ch = echarts.init(el);
    charts.push(ch);
    ch.setOption(option);
  }

  function rvCharts(data) {
    if (!window.echarts || !charts) return;
    charts.clear();
    var sec = data.sections || {};
    var base = rvBaseOption(), ax = rvAxisStyle();

    // 1) 两轴证据表分组分布（偏热=红 / 偏冷=绿，A 股口径）
    var ev = sec.evidence || {}, groups = ev.groups || [];
    if (groups.length) {
      var o1 = Object.assign({}, base, {
        grid: { left: 46, right: 16, top: 34, bottom: 42 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
        legend: Object.assign({}, base.legend, { data: ["状态偏热", "状态偏冷", "中性"] }),
        xAxis: Object.assign({ type: "category", data: groups.map(function (g) { return g.group; }),
          axisLabel: { color: ax.axisLabel.color, fontSize: 10, interval: 0, rotate: groups.length > 6 ? 24 : 0 },
          axisLine: ax.axisLine }, {}),
        yAxis: Object.assign({ type: "value", name: "序列数" }, ax),
        series: [
          { name: "状态偏热", type: "bar", stack: "证据", data: groups.map(function (g) { return g.hot; }),
            itemStyle: { color: cssVar("--cau") } },
          { name: "状态偏冷", type: "bar", stack: "证据", data: groups.map(function (g) { return g.cold; }),
            itemStyle: { color: cssVar("--pos") } },
          { name: "中性", type: "bar", stack: "证据", data: groups.map(function (g) { return g.neutral; }),
            itemStyle: { color: cssVar("--text-3"), opacity: 0.45 } }
        ]
      });
      rvInitChart("chart-rv-evidence", o1);
    }

    // 2) Brier 校准：预测概率 vs 实际频率
    var cal = (sec.scorecard || {}).calibration || {}, bins = cal.bins || [];
    if (bins.length) {
      var o2 = Object.assign({}, base, {
        grid: { left: 46, right: 16, top: 34, bottom: 34 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis", axisPointer: { type: "shadow" } }),
        legend: Object.assign({}, base.legend, { data: ["平均预测概率", "实际发生频率"] }),
        xAxis: { type: "category", data: bins.map(function (b) {
          return rvN(b.lo, 1) + "–" + rvN(b.hi, 1);
        }), axisLabel: ax.axisLabel, axisLine: ax.axisLine },
        yAxis: Object.assign({ type: "value", name: "概率", max: 1, axisLabel: {
          color: ax.axisLabel.color, fontSize: 10,
          formatter: function (v) { return rvN(v * 100, 0) + "%"; }
        }, splitLine: ax.splitLine }, {}),
        series: [
          { name: "平均预测概率", type: "bar", data: bins.map(function (b) { return b.mean_p; }),
            itemStyle: { color: cssVar("--brand") } },
          { name: "实际发生频率", type: "bar", data: bins.map(function (b) { return b.freq; }),
            itemStyle: { color: cssVar("--neu"), opacity: 0.8 } }
        ]
      });
      rvInitChart("chart-rv-calib", o2);
    }

    // 3b) 宽基 ETF 份额堆积：按指数分组，单位亿份（非资金额）；深市起点由章节文字标注
    var es = sec.etf_share || {}, stackRows = es.stack || [];
    if (stackRows.length) {
      var gkeys = ["hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500"];
      var gname = {hs300: "沪深300", sz50: "上证50", zz500: "中证500", zz1000: "中证1000",
        kcb: "科创50", cyb: "创业板", a500: "A500"};
      var palette = [cssVar("--brand"), cssVar("--neu"), cssVar("--pos"), cssVar("--cau"),
        cssVar("--brand-deep"), cssVar("--text-3"), cssVar("--text-2")];
      var esseries = gkeys.map(function (g, i) {
        return { name: gname[g], type: "line", stack: "share", symbol: "none",
          connectNulls: false, lineStyle: { width: 1, color: palette[i % palette.length] },
          itemStyle: { color: palette[i % palette.length] },
          areaStyle: { opacity: 0.42 },
          data: stackRows.map(function (x) { return isNum(x[g]) ? x[g] : null; }) };
      });
      var o5 = Object.assign({}, base, {
        grid: { left: 58, right: 18, top: 34, bottom: 46 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "axis",
          valueFormatter: function (v) { return rvN(v, 1) + " 亿份"; } }),
        legend: Object.assign({}, base.legend, { data: gkeys.map(function (g) { return gname[g]; }) }),
        xAxis: Object.assign({ type: "category", boundaryGap: false,
          data: stackRows.map(function (x) { return x.date; }),
          axisLabel: ax.axisLabel, axisLine: ax.axisLine }, {}),
        yAxis: Object.assign({ type: "value", name: "亿份", scale: false }, ax),
        series: esseries
      });
      rvInitChart("chart-rv-etf-share", o5);
    }

    // 3) 升贴水期限结构：x = 剩余自然日，y = 年化 bp（同口径不混用）
    var bs = sec.basis || {}, prows = bs.rows || [];
    if (prows.length) {
      var palette = [cssVar("--brand"), cssVar("--neu"), cssVar("--pos"), cssVar("--text-3")];
      var series = prows.map(function (p, i) {
        var pts = (p.contracts || []).map(function (c) {
          var v = (c.basis_kind === "spot") ? c.annual_bp : c.calendar_annual;
          return [c.days, (v === null || v === undefined) ? null : v];
        }).filter(function (x) { return x[1] !== null; });
        var kindText = p.kind === "spot" ? "现货" : (p.kind === "mixed" ? "混合口径" : "跨期");
        return { name: p.product + "（" + kindText + "）",
          type: "line", data: pts, connectNulls: true, symbolSize: 6,
          lineStyle: { width: 2, color: palette[i % palette.length] },
          itemStyle: { color: palette[i % palette.length] } };
      });
      var o3 = Object.assign({}, base, {
        grid: { left: 60, right: 18, top: 34, bottom: 40 },
        tooltip: Object.assign({}, base.tooltip, { trigger: "item",
          formatter: function (p) { return p.seriesName + "<br>剩余 " + p.value[0] + " 天 · 年化 " + rvN(p.value[1], 1) + " bp"; } }),
        legend: Object.assign({}, base.legend, { data: series.map(function (s) { return s.name; }) }),
        xAxis: Object.assign({ type: "value", name: "剩余自然日", nameLocation: "middle", nameGap: 26 }, ax),
        yAxis: Object.assign({ type: "value", name: "年化 bp" }, ax),
        series: series
      });
      rvInitChart("chart-rv-basis", o3);
    }
  }

  // ------------------------------------------------------------ 渲染 / 事件
  function rvRender() {
    if (charts) charts.clear();
    var sec = D.sections || {};
    var keys = [];
    RV_ORDER.forEach(function (k) { if (sec[k]) keys.push(k); });
    Object.keys(sec).forEach(function (k) { if (keys.indexOf(k) < 0) keys.push(k); });

    var html = rvHeader(D);
    keys.forEach(function (k) {
      var s = sec[k] || {};
      var meta = RV_META[k] || { group: "其他章节", label: s.title || k, sub: "", home: false };
      var fn = RV_RENDER[k] || rvFallback;
      var body;
      try { body = fn(s, D); }
      catch (e) { body = rvWarn("前端渲染降级：" + (e && e.message ? e.message : e)); }
      if (meta.home) {
        html += '<div class="card" data-toc="' + esc(meta.label) + '" data-toc-group="' + esc(meta.group) + '">' +
          '<div class="sec-head"><span class="sec-title">' + esc(s.title || meta.label) + '</span>' +
          '<span class="sec-sub">' + esc(meta.sub) + '</span></div>' + body + '</div>';
      } else {
        html += '<details class="sec" data-toc="' + esc(meta.label) + '" data-toc-group="' +
          esc(meta.group) + '"><summary>' + esc(s.title || meta.label) +
          '<span>' + esc(meta.sub) + '</span></summary><div class="sec-body">' + body + '</div></details>';
      }
    });

    app.className = "";
    app.innerHTML = html;
    var td = document.getElementById("topDate");
    if (td) td.textContent = "数据至 " + (D.meta || {}).as_of +
      (curDate !== (LATEST.meta || {}).as_of ? " · 回看 " + curDate : "");
    if (window.mountToc) {
      mountToc({ app: "#app", bar: "#tocBar", side: "#tocSide", prefix: "review" });
    }
    // 目录跳转 / hash 直达时，自动展开对应的折叠章节
    try {
      if (location.hash) {
        var el = document.getElementById(decodeURIComponent(location.hash.slice(1)));
        if (el && el.tagName === "DETAILS") el.open = true;
      }
    } catch (e) { /* 忽略非法 hash */ }
    rvCharts(D);
  }

  function rvApplyTheme(t) {
    theme = t === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("fg_theme", theme); localStorage.setItem("review_theme", theme); }
    catch (e) { /* localStorage 不可用时仅本次生效 */ }
    var b = document.getElementById("themeToggle");
    if (b) {
      var ico = b.querySelector(".tt-ico"), lab = b.querySelector(".tt-label");
      if (ico) ico.textContent = theme === "dark" ? "☀" : "◐";
      if (lab) lab.textContent = theme === "dark" ? "浅色" : "暗色";
    }
  }

  function rvHasDate(d) {
    return HIST.some(function (x) { return x.date === d; });
  }
  function rvDateIndex(d) {
    for (var i = 0; i < HIST.length; i++) if (HIST[i].date === d) return i;
    return -1;
  }
  function rvHint(msg) {
    var el = document.getElementById("dateHint");
    if (el) el.textContent = msg;
  }
  function rvLoadDate(date) {
    if (!date || date === curDate || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return;
    var seq = ++loadSeq;
    rvHint("加载 " + date + " …");
    if (date === (LATEST.meta || {}).as_of) {
      D = LATEST; curDate = date; rvRender();
      try { window.history.replaceState(null, "", "?d=" + date); } catch (e) { /* 非 http 环境 */ }
      return;
    }
    var ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
    var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, 15000);
    var opts = { cache: "no-store" };
    if (ctrl) opts.signal = ctrl.signal;
    fetch("../data/review/" + encodeURIComponent(date) + ".json", opts)
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (obj) {
        clearTimeout(timer);
        if (seq !== loadSeq) return;
        if (!obj || !obj.meta || !obj.sections) throw new Error("归档快照结构不合法");
        D = obj; curDate = obj.meta.as_of || date; rvRender();
        try { window.history.replaceState(null, "", "?d=" + date); } catch (e) { /* 非 http 环境 */ }
      })
      .catch(function (err) {
        clearTimeout(timer);
        if (seq !== loadSeq) return;
        if (rvHasDate(date)) {
          rvHint("加载失败：" + err.message + "（保留当前复盘，归档目录需由服务端放行）");
          return;
        }
        // 日报归档起始更早，从日报历史日跳过来时复盘可能没有该日快照：
        // 明确说明并回到最新 URL，不把缺归档伪装成数据错误。
        rvHint("该日尚无复盘归档，已显示最新复盘；当日事实请回每日报告查看。");
        try { window.history.replaceState(null, "", location.pathname); } catch (e) { /* 非 http 环境 */ }
      });
  }

  function rvRefreshIndex() {
    if (typeof fetch !== "function") return;
    fetch("../data/review/index.json", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (obj) {
        var items = obj.items || (obj.dates || []).map(function (d) { return { date: d }; });
        if (!items.length || items.length <= HIST.length) return;
        HIST = items.slice().sort(function (a, b) { return String(b.date).localeCompare(String(a.date)); });
        var host = document.getElementById("rvDateBar");
        if (host) {
          var tmp = document.createElement("div");
          tmp.innerHTML = rvDateBar();
          host.parentNode.replaceChild(tmp.firstChild, host);
        }
        rvHint("归档 " + HIST.length + " 天 · 最早 " + HIST[HIST.length - 1].date +
          " · 只增不减，回看读当日快照");
      })
      .catch(function (e) { /* 无 index.json 时用内嵌索引，功能不降级 */ });
  }

  function rvBind() {
    app.onclick = function (e) {
      var t = e.target.closest("button");
      if (!t) return;
      var idx = rvDateIndex(curDate);
      if (t.id === "prevDate" && idx >= 0 && idx < HIST.length - 1) rvLoadDate(HIST[idx + 1].date);
      else if (t.id === "nextDate" && idx > 0) rvLoadDate(HIST[idx - 1].date);
      else if (t.id === "toLatest") rvLoadDate((LATEST.meta || {}).as_of);
    };
    app.onchange = function (e) {
      var t = e.target;
      if (t.id === "dateSel") { rvLoadDate(t.value); return; }
      if (t.id === "rvVerifyStatus") {
        var vt = document.getElementById("rvVerifyTable");
        if (!vt) return;
        Array.prototype.forEach.call(vt.querySelectorAll("tbody tr[data-status]"), function (tr) {
          tr.style.display = (t.value === "all" || tr.getAttribute("data-status") === t.value) ? "" : "none";
        });
        return;
      }
      var tableId = t.id === "evGroup" ? "evTable" : (t.id === "linGroup" ? "linTable" : "");
      if (!tableId) return;
      var table = document.getElementById(tableId);
      if (!table) return;
      Array.prototype.forEach.call(table.querySelectorAll("tbody tr[data-group]"), function (tr) {
        tr.style.display = (t.value === "all" || tr.getAttribute("data-group") === t.value) ? "" : "none";
      });
    };
    app.oninput = function (e) {
      if (!e.target || e.target.id !== "rvVerifyQ") return;
      var vt = document.getElementById("rvVerifyTable");
      if (!vt) return;
      var q = String(e.target.value || "").toLowerCase();
      Array.prototype.forEach.call(vt.querySelectorAll("tbody tr[data-text]"), function (tr) {
        tr.style.display = (tr.getAttribute("data-text") || "").indexOf(q) >= 0 ? "" : "none";
      });
    };
    // toggle 不冒泡，用捕获阶段；展开图表所在折叠卡后重算尺寸
    app.addEventListener("toggle", function (e) {
      if (e.target && e.target.tagName === "DETAILS" && e.target.open) {
        setTimeout(function () { rvCharts(D); }, 0);
      }
    }, true);
    // 目录点击前展开对应 details（捕获阶段先于 mountToc 的 bar/side 处理器）
    document.addEventListener("click", function (e) {
      var t = e.target.closest(".toc-item, [data-go]");
      if (!t) return;
      var id = t.getAttribute("data-id") || t.getAttribute("data-go");
      var el = document.getElementById(id);
      if (el && el.tagName === "DETAILS") el.open = true;
    }, true);
    var tt = document.getElementById("themeToggle");
    if (tt) tt.onclick = function () { rvApplyTheme(theme === "dark" ? "light" : "dark"); rvRender(); };
    window.addEventListener("resize", function () { if (charts) charts.resize(); });
  }

  rvApplyTheme(theme);
  rvBind();
  rvRender();
  var initDate = null;
  try { initDate = new URLSearchParams(location.search).get("d"); } catch (e) { /* 老浏览器忽略 */ }
  if (initDate && initDate !== curDate && /^\d{4}-\d{2}-\d{2}$/.test(initDate)) rvLoadDate(initDate);
  rvRefreshIndex();
})();
