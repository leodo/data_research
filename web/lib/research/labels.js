/* 研究标签白话层（R20）：徽章/悬停数字的唯一「白话」出处。
 *
 * 浏览器：window.WB.researchLabels；Node：module.exports（供 node:test 直接 require）。
 * tips.*  是悬停文字里引用的短白话片段（mood.js/daily.js 经 labTip() 拼接，
 *         模块缺失时返回空串、页面照旧降级）；
 * helpHtml() 返回可折叠的「徽章说明」卡片（默认收起，纯字符串、零 DOM 依赖）。
 * 措辞纪律：只解释体检状态，不产方向判定；不含预测词
 * （必然/一定/将会/看多/看空/目标价/建议买入/建议卖出）。
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) module.exports = factory(null);
  else {
    root.WB = root.WB || {};
    root.WB.researchLabels = factory(root);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
  "use strict";

  var tips = {
    status: "能不能做统计检验",
    mde: "真实差小于它则测不出，不是没差异",
    balance: "小组天数÷大组天数，越小越一边倒，低于 0.5 判失衡",
    neff: "重叠窗口折算成的独立样本数",
    q: "显著结果里预计的假阳性比例",
    edge: "两组上涨率之差（百分点）",
    audit: "这次体检的日期，超 30 天标过期",
    a2: "终考划重点，开工前锁定",
    d2: "样本内体检站住的组合，非终考",
    d8: "同一规律在其他指数也成立",
    first: "首次样本外正式判卷"
  };

  function row(a, b) {
    return "<tr><td style='padding:3px 8px 3px 0;white-space:nowrap;vertical-align:top'><b>" +
      a + "</b></td><td style='padding:3px 0;vertical-align:top'>" + b + "</td></tr>";
  }

  // 悬停片段拼接：返回「（白话）」或空串；未知 key 返回空串（调用方降级）。
  function labTip(key) {
    var t = tips[key];
    return t ? "（" + t + "）" : "";
  }

  function helpHtml() {
    var badges =
      row("校验·可检验", "数据量够做统计检验。") +
      row("校验·尾部失衡", "热/冷 30% 分组一边倒（平衡数 &lt;0.5），检验结果不可信。") +
      row("校验·功效不足", "能测，但尺子刻度粗：只能测出大效应，小效应会漏检。") +
      row("校验·无数据", "这张卡不在研究引擎覆盖里。") +
      row("过期·××（灰底虚线）", "体检超过 30 天未更新，结论可能过时。") +
      row("赔率已验证 / 无显著 / 样本不足", "20 日赔率检验的判定。全库目前 0 个「已验证」——口径故意严：样本外 + placebo + 控价 + 全局 FDR 四关全过才算。") +
      row("角色徽章（文字+颜色）", "这张卡在研究计划里的角色；颜色=证据等级，D=观察项（不参与当日结论）；悬停=完整研究注记。") +
      row("证据等级 A / B / C / D", "角色徽章的颜色等级：A=跨周期、多指数较稳；B=候选或位置指标；C=状态依赖、机械或偏弱；D=观察项、未入审计（不参与当日结论）。好=A/B（较稳、可参与结论）；弱=C/D（证据不够、仅观察参考）。等级低≠没用，只是证据还不够。");
    var nums =
      row("n_hi / n_lo", "高、低信号组（热/冷尾）的样本天数：指标值落在上尾、下尾（70/30 赔率读法）的天数；n_hi 通常为较大组、n_lo 为较小组。例：上涨家数占比 760/875（均衡），破净率 1521/66（一边倒）。好=两组天数都够（balance 接近 1）；不好=一组天数太少（balance &lt;0.5），检验不可信。") +
      row("尾部平衡", "小组天数÷大组天数；1=完全相等，越小越一边倒。例：0.869=均衡，0.043=严重失衡。好=≥0.8 两组较均衡；不好=&lt;0.5 尾部失衡、结论不可信。") +
      row("n_eff", "有效样本量：连续日的前瞻窗口大量重叠，折算成独立样本后的数量。好=大（独立样本多、结论稳）；不好=小（独立样本少、易假阳/假阴）。") +
      row("20 日 MDE", "最小可检测效应：真实差小于它，检验多半报「无显著」——不是没差异，是尺子不够细。例：MDE 3.6pp 指差小于 3.6 个百分点时多半读不出。好=小（灵敏、测得出小差异）；不好=大（只测得出大效应）。须与 effect 合看：effect &lt; MDE → 分辨不出。") +
      row("q", "假阳性率：宣布「显著」的那批结果里预计混的假货比例。好=&lt;0.05（≤5% 假货）；不好=高（显著结果里假货多）。") +
      row("effect / edge pp", "两组上涨率之差，单位百分点。好=绝对值大且 q 显著；不好=接近 0 或不显著。") +
      row("IC（CI）", "指标与后续收益的相关性（−1~1）；日频 0.0x 属正常；CI 是置信区间。好=CI 不跨 0（显著）；不好=CI 跨 0（不显著）。") +
      row("赔率五态", "已验证 / 先验方向（未达显著）/ 无显著 / 不适用 / 样本不足——70/30 赔率读法的五种判定。") +
      row("A2 预登记", "终考划重点：primary 主目标 / secondary 次目标 / monitoring 观察；首次正式判卷最早 2028-12-31（要攒 24 个月新数据）。") +
      row("D2 存活格", "全库扫描的「状态×指标×周期」组合里，经假阳性校正仍站住的——样本内体检，非终考。") +
      row("D8 可复现", "同一规律在中证 500 / 1000 / 创业板等也成立，非单一指数幻觉。") +
      row("首考", "首次样本外正式判卷的时间与条件。");
    return "<details class='card' style='padding:12px 16px;margin:10px 0'>" +
      "<summary style='cursor:pointer;font-weight:600'>指标标签速查：这些徽章和悬停数字是什么意思？（白话对照表·含例子）</summary>" +
      "<div style='font-size:12px;line-height:1.8;margin-top:10px'>" +
      "<b>一句话：</b>这些标签都是「体检报告」，不是买卖信号——只回答这张卡被研究引擎检查过没有、结果可不可信，不预测方向。" +
      "<table style='border-collapse:collapse;margin:8px 0;width:100%'><tbody>" + badges + "</tbody></table>" +
      "<table style='border-collapse:collapse;margin:8px 0;width:100%'><tbody>" + nums + "</tbody></table>" +
      "<b>最易误会：</b>「无显著 / 尾部失衡 / 功效不足」不等于「指标没用」或「要反着做」，只是当前数据与样本长度下不了结论。<b>未验证 ≠ 反向。</b>" +
      "</div></details>";
  }

  return {
    tips: tips,
    labTip: labTip,
    helpHtml: helpHtml
  };
});
