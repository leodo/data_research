
(function(){
  "use strict";
  var app = document.getElementById("app");
  if(!assertShape(window.MOOD_DATA, ["data_date", "composite", "panels"])){
    app.innerHTML = '<div class="loading">数据不完整（缺少 data_date/composite/panels）；请先运行 python -m workbench.pipeline.build_mood。</div>';
    return;
  }
  var D = window.MOOD_DATA;
  var panels = D.panels || {};
  var order = D.order || Object.keys(panels);
  var flags = D.proxy_flags || {};
  var charts = newChartRegistry();
  var renderOneChart = null;  // 由 moodRenderCharts() 赋值，PCR 标签切换也复用同一渲染器
  var range = "all";  // 3y / 5y / 10y / all
  var RANGES = [["3y","近3年"],["5y","近5年"],["10y","近10年"],["all","全部"]];
  var pcrActive = "all";  // PCR 卡片标签：all / hs300 / zz1000；只影响展示，不影响综合分
  // 四个分位格口径不同：前三是「情绪分」在各自窗口内的排名，第四是「原始值」全历史
  // expanding 分位（反向指标方向相反）。hover 提示避免把四格当成同一量纲横向比较。
  var PCT_TIP = ["情绪分在近 3 年窗口内的排名", "情绪分在近 5 年窗口内的排名",
                 "情绪分在近 10 年窗口内的排名",
                 "原始值的全历史 expanding 分位；与前三格口径不同，反向指标方向相反，不可横向比较"];
  // 默认显示全历史的卡片：主分项/结构/信号卡默认全显，值同时用作图下提示语。
  // 例外：adv_ratio（上涨家数占比与动能广度）、mcclellan、arms（阿姆氏指标 TRIN）按日频主卡惯例默认只显示最近两年。
  var ALL_HISTORY_HINT = {
    holder_change: "月频序列自 2015-12 以来的完整周期",
    below_net: "历次大底的破净峰值",
    rp: "历次股债性价比极值",
    dgz: "行业低估广度的完整周期",
    pgjj_zsy: "基金赚钱效应的完整周期",
    fx_fe: "新基金发行冷热的完整周期",
    zzpgnh: "持有偏股基金回报的完整周期",
    magic: "神奇指标股债性价比比的完整周期",
    etf300_ratio: "ETF 持仓占流通市值变化的完整周期",
    margin_growth: "两融增速牛熊切换的完整周期"
  };
  function isAllHistoryKey(k){
    if(!k) return false;
    if(k==="adv_ratio") return false;  // 上涨家数占比与动能广度：默认最近 2 年
    if(k==="mcclellan") return false;  // 麦克莱伦摆动值：默认最近 2 年，长历史会把当前波动压平
    if(k==="arms") return false;       // 阿姆氏指标 TRIN：默认最近 2 年，长历史会把当前波动压平
    if(ALL_HISTORY_HINT[k] !== undefined) return true;
    if(k==="crowding" || k==="margin_index" || k==="turning") return true;
    if(order.indexOf(k)>=0) return true;
    var macro = D.macro_order || Object.keys(D.macro_panels||{});
    var signal = D.signal_order || Object.keys(D.signal_panels||{});
    return macro.indexOf(k)>=0 || signal.indexOf(k)>=0;
  }
  // 动态历史结论：build_mood.py 的 build_facts() 每次构建重算，前端只做 {@key} 替换。
  // 源码里凡涉及会随数据漂移的数字，一律不得写死，必须走这里。
  var FACTS = D.facts || {};
  function factVal(k){ return FACTS[k]==null ? "—" : String(FACTS[k]); }
  function expandFacts(s){ return String(s==null?"":s).replace(/\{@(\w+)\}/g,function(m,k){ return factVal(k); }); }
  function escFacts(s){ return esc(expandFacts(s)); }
  // 各指标在高/低/中情绪分时的解读文案（score 高=乐观）
  var MEANING = {
    rp:         {low:"风险补偿被压缩，权益相对债券性价比偏低、情绪偏乐观。", high:"股票相对债券的补偿充分，往往对应底部区域。", mid:"股债性价比处于历史中枢附近。"},
    dgz:        {low:"处于低估状态的行业偏少，市场整体估值偏高。", high:"低估行业众多，市场整体处于低位区域。", mid:"低估行业数量中性。"},
    fx_fe:      {low:"新基金发行清淡，资金入场意愿弱，常对应市场底部。", high:"新基金发行火爆，资金亢奋，需警惕过热。", mid:"新基金发行处于常态水平。"},
    pgjj_zsy:   {low:"正收益基金占比低，基民普遍浮亏，常对应底部。", high:"正收益基金占比高，赚钱效应强、情绪偏热。", mid:"基金赚钱效应中性。"},
    qschsl:     {low:"换手率低迷、交投清淡，量能处于冰点。", high:"换手率高企、交易火热，需警惕过热。", mid:"换手率处于常态区间。"},
    qschsl_sse: {low:"沪市官方换手率低迷、交投清淡。", high:"沪市官方换手率高企、交易火热。", mid:"沪市官方换手率处于常态区间。"},
    pcr:        {low:"PCR 处于低位。A股持仓 PCR 为顺周期指标：低位往往对应市场已在底部区域、情绪悲观；相对 PCR 高位组，其后 60 日收益更好，但未必高于全历史基准，偏布局机会。", high:"PCR 处于高位，市场情绪偏热、位置偏高，其后 60 日收益相对低位组偏弱，需谨慎。", mid:"PCR 处于常态区间。"},
    zzpgnh:     {low:"持有偏股基金的回报低迷，常对应中长期底部。", high:"持有回报丰厚，情绪偏乐观。", mid:"持有回报处于历史中枢。"},
    magic:      {low:"股票相对债券的表现偏弱，历史上常对应底部区域。", high:"股票显著强于债券，需警惕拥挤与过热。", mid:"股债比价处于均衡区间。"},
    etf300_ratio:{low:"头部300ETF占沪深300流通市值比例偏低，被动资金定价力量较弱。", high:"头部300ETF占比处于高位，被动资金定价力量与拥挤度上升，反映汇金等资金增持宽基ETF。", mid:"头部300ETF占比处于历史中枢。"},
    crowding:   {low:"成交相对分散、微观结构较健康（低位区间），交易拥挤风险小。", high:"成交明显集中于少数头部个股（高位区间，尤其>50%时为结构风险信号），抱团拥挤、结构脆弱，历史上常对应阶段性高低点或风格切换，需警惕。", mid:"成交集中度处于上升趋势中（40~50% 附近），需关注局部过热。"},
    margin_growth:{low:"融资余额增速转负且持续走低，杠杆资金主动撤离、风险偏好收缩，历史上常对应调整或底部区域。", high:"融资余额快速扩张，加杠杆意愿强、情绪偏亢奋，需关注后续去杠杆压力。", mid:"融资余额进出处于常态水平。"},
    margin_index:{low:"安全垫缺口为负或处历史低位：担保比例高于近 3 年中枢，杠杆安全垫偏厚、强平风险小，多对应情绪平稳或偏热阶段。", high:"安全垫缺口为正且处历史高位：担保比例明显低于近 3 年中枢、安全垫偏薄，强平压力上升；2026-11 审计时 8 个大底中有 6 个在此区间出现峰值（描述性快照，随数据更新变化），若叠加指数快速下跌需警惕被动去杠杆。", mid:"担保比例处于近 3 年常态水平，杠杆安全垫不薄不厚。"},
    margin_turnover:{low:"两融交易额占比处于低位：杠杆资金基本不参与定价，历史上多对应调整末段或底部区域，赔率好但可长期钝化。", high:"两融交易额占比处于高位：杠杆资金主导定价、换手由借钱买的人推动，样本内 2014-15 那轮极端就在这一侧；它是同步确认而非前瞻信号，等它到极端时往往已在亢奋中后段。", mid:"两融交易额占比处于历史中位，杠杆资金参与度常态。"},
    margin_participation:{low:"两融账户参与率极低：开户的、加杠杆的人都不在场，散户对杠杆毫无兴趣，历史上多对应调整末段或底部区域（如 2018 全年）。", high:"两融账户参与率处于高位：相当比例的信用账户当天在动用杠杆，散户集体在场、情绪亢奋；2026-11 审计实测高分位组未来 60 日平均 −4.79%（描述性快照，非当前值、随数据更新变化），是这批散户口径里唯一方向像样的。", mid:"两融账户参与率处于历史中位，散户杠杆活跃度常态。"},
    breadth_ma200:{low:"仅少数个股站上200日均线，市场普跌、内部动能弱，超卖状态常对应底部区域。", high:"多数个股站上200日均线，普涨且趋势强、情绪偏热；若指数创新高而宽度走低则提示涨势由少数权重股支撑。", mid:"站上长均线的个股占比处于历史中枢。"},
    a_pb:       {low:"全A市净率处于历史低分位，整体估值便宜、长期赔率较好。", high:"全A市净率处于历史高分位，整体估值偏贵。", mid:"全市场估值中枢处于历史中位。"},
    below_net:  {low:"破净个股极少，市场极少以低于净资产定价，通常不在底部区域。", high:"破净个股占比处于历史高位，资产折价极端、系统性悲观，历史上与 998/1664/2440/2635 等大底重合，长期赔率较好但可长期钝化。", mid:"破净率处于历史中枢。"},
    nhnl:       {low:"创60日新低个股远多于创新高，抛压广泛、市场内部动能极弱；若指数创新低而本指标不再创新低，即为底部动能背离。", high:"创新高个股显著多于创新低，普涨且内部动能强；若指数创新高而本指标走低，提示涨势收窄。", mid:"新高新低家数大体均衡。"},
    adv_ratio:  {low:"上涨家数占比极低、普跌明显，需观察 20 日动量广度与多头排列是否同步回升来确认修复的全面性。", high:"上涨家数占比高、普涨，情绪偏热。", mid:"涨跌家数处于常态分布。"},
    hs300_rsi:  {low:"沪深300 RSI14 处于超卖区，短期跌幅急促；强势下跌趋势中 RSI 可长期钝化，需与宽度、破净率等结构指标共振才有参考意义。", high:"RSI14 处于超买区，短期涨势急促，需关注过热。", mid:"RSI14 处于中性区间。"},
    erp_attrib: {low:"风险补偿被压缩，权益相对债券性价比偏低；若此时国债收益率也处在历史低位，尤其要警惕「利率下行造成的便宜错觉」。", high:"风险补偿处于历史高位，请务必结合下方股债归因结论判断抬升来自股票变便宜还是无风险利率下行。", mid:"风险补偿处于历史中枢，股债两端贡献大体均衡。"},
    fund_position:{low:"基金股票仓位处历史低位，机构现金充裕、潜在买盘足，历史上多对应底部区域。", high:"仓位处历史高位，机构弹药消耗充分、增量买盘有限，需警惕阶段性高位与拥挤。", mid:"机构仓位处于常态区间。"},
    m1m2:      {low:"M1-M2 剪刀差处历史低位（多为负值），资金沉淀为定期与储蓄、风险偏好低，历史上常对应底部区域。", high:"剪刀差处历史高位（较历史多数时候更高，通常为负值收窄或转正），资金活化程度上升、流入实体与风险资产，行情往往同步或滞后转强；注意高位也可能是负值只是没那么深，须看当前值的正负。", mid:"货币活化程度处于常态，正负号请以「当前值」为准。"},
    repurchase:{low:"回购规模处历史低位，产业资本尚未大规模用真金白银表态。", high:"回购规模处历史高位，产业资本集中认可自家股票低估，历史上多见于市场底部或政策鼓励期（如2018Q4、2024回购增持再贷款）。", mid:"回购规模处于常态。"},
    holder_change:{low:"滚动净增持处历史低位（通常已转为净减持）：大股东集中兑现，多见于估值偏高、行情亢奋阶段；但要先扣除协议划转与内部转让造成的虚增总额，再判断是不是真的在卖。", high:"滚动净增持处历史高位：产业资本集中净买入，多见于市场底部或政策鼓励期，若与紧邻的「回购规模」同步放量则底部证据更强。", mid:"滚动净增持处历史中性区间；此处只按历史分位判档，当前是净增持还是净减持请以「当前值」正负号为准，勿把「中性分位」读成「净额为零」。"},
    arms:      {low:"TRIN 处历史低位：平均每只上涨股的成交量大于下跌股。但极端普跌日上涨家数极少、家数比趋近 0 会把 TRIN 机械压低——若此时只有少数上涨股吸走大量成交，那是资金抱团叠加全面失血，并不等于买盘强劲，须结合上涨家数占比判断。", high:"TRIN 处历史高位：平均每只下跌股的成交量大于上涨股，即量能相对集中在下跌股。成因有两种且方向相反：① 恐慌抛售日全市场无差别卖出；② A 股更常见的普涨日——上涨家数太多、单只上涨股量能被摊薄，而少数下跌股承接了相对集中的量。{@arms_sentence}，因此不能一律读作「抛压主导 / 超卖底部机会」，请结合上涨家数占比与指数位置判断。", mid:"TRIN 处于 0.5~2.0 的常态区间，涨跌两组的量能分配大致均衡。"},
    breadth_score:{low:"市场宽广度综合分处历史低位：普跌、内部动能枯竭，历史上多对应底部区域，但低宽度可长期钝化。", high:"宽度综合分处高位：普涨、内部健康、情绪偏热；若指数创新高而宽度回落，提示涨势由少数权重股支撑。", mid:"市场内部参与度处于中枢。"},
    mcclellan: {low:"动能已明显转弱、短期卖压占优；深度负值后开始收敛，常是下跌动能衰竭的早期迹象。注意它衡量的是动能（EMA19−EMA39 的差），不是当日涨跌家数。", high:"短期动能强于中期、买盘占优，情绪偏热；但它不是当日涨跌家数，单日普跌后仍可能停在高位。", mid:"短期动能与中期动能大体持平、方向未定；单日普跌后仍可能停在这里——这里的「均衡」说的是动能，不是当日涨跌家数均衡。"}
  };
  // 这些新卡以「原始值历史分位」表述（与卡片显示的数字一致），不套用情绪分语义
  var PCT_KEYS = {erp_attrib:1,fund_position:1,m1m2:1,repurchase:1,holder_change:1,arms:1,breadth_score:1,mcclellan:1};
  function interpretation(k,p){
    var s=Number(p.score)||50;
    var pf=Number(p.pct_all)||0;
    // 2026-11-20 复核修复：MEANING 的 low/high 一律按「原始值低/高」撰写，
    // 此前用情绪分 s 判断，导致反向指标(rp/dgz/magic)的解读整体说反：
    // 例 rp 处 97 分位却显示「风险补偿被压缩、情绪偏乐观」。
    // 现统一按原始值历史分位取文案，情绪分仍照常显示。
    var lvl = pf<35?"low":(pf>65?"high":"mid");
    var m = (MEANING[k]||{})[lvl] || "该指标处于历史中性区间。";
    var srcHint = (flags[k]&&flags[k]!=="精确") ? "（"+flags[k]+"口径，仅作方向参考）" : "";
    // 麦克莱伦：卡片分位是「动能」（EMA19−EMA39 的差）的排名，与当日净广度（宽度水平）
    // 常不同向——大面积下跌日摆动值仍可为正。必须把两个分位并列写出来，
    // 否则「5000 家下跌却 64 分位」会被读成数据错误。
    if(k==="mcclellan"){
      var lv=mccLevel(p);
      var head="当前摆动值 <b>"+moodFmt(p.value,2)+"</b>pp（历史 <b>"+moodFmt(pf,0)+"</b> 分位）";
      if(lv) return head+"，当日净广度 <b>"+moodFmt(lv.value,2)+"</b>pp（历史 <b>"+moodFmt(lv.pct,0)+
        "</b> 分位）。两者不同向是正常的：前者是 EMA19−EMA39 的<b>动能</b>分位，后者才是当日<b>宽度水平</b>的分位。"+m+srcHint;
      return head+"。分位对象是 EMA19−EMA39 的<b>动能</b>，不是当日涨跌家数。"+m+srcHint;
    }
    // 结构指标 / 新增观察卡以「原始值历史分位」表述，与卡片显示的数字一致
    if(k==="etf300_ratio" || k==="a_pb" || PCT_KEYS[k]){
      return "当前值 <b>"+moodFmt(p.value,2)+esc(p.unit||"")+"</b>，处于历史 <b>"+moodFmt(pf,0)+"</b> 分位。"+m+srcHint;
    }
    var label = p.score_label ? esc(p.score_label) : "情绪分";
    return "当前值 <b>"+moodFmt(p.value, p.unit==="个"?0:2)+esc(p.unit||"")+"</b>，" + label + " <b>"+moodFmt(s,1)+"</b>（"+esc(p.state||"")+"），原始值处于历史 <b>"+moodFmt(pf,0)+"</b> 分位。"+m+srcHint;
  }
  // ---------------- 分项详细解读：静态判读知识 ----------------
  // logic=机制与形态 / cross=该和谁对照 / caveat=使用边界与常见误读。
  // 与卡片下方的 desc/source 分工：那里讲「怎么算、数据从哪来」，这里讲「怎么读、容易错在哪」。
  var DETAIL = {
    rp: {
      logic:"ERP = 1/PE − 10年国债收益率，衡量持有股票相对无风险利率多拿多少补偿。数值抬升只有两条路径：股票端 1/PE 上行（真的变便宜），或债券端利率下行（只是无风险利率更低）。分位高=补偿充分、历史上多对应底部区域，但它只回答「贵不贵」，不回答「何时涨」。月频 PE 按交易日前向填充，月内数值呈阶梯状属正常。",
      cross:"先看同页「ERP 股债归因」：若债券端贡献占主导，高 ERP 只是「便宜错觉」；再用「全A PB 中位数」「破净率」交叉验证估值是否真的低；与「神奇指标」对照股债估值比与已实现回报比是否一致。",
      caveat:"整体法 PE 的 E 随盈利周期波动，盈利下行会机械抬高 1/PE，未必是价格便宜；ERP 高位可长期钝化；10年国债日频数据自 2010 起，早期历史由数据源决定。反向指标：卡片情绪分已翻转（分位越高、情绪分越低）。"
    },
    dgz: {
      logic:"把申万 31 个一级行业收盘价的全历史 expanding 分位 <30% 记为「低估」，统计个数。它衡量低估的<b>广度</b>而非深度：只有少数行业低估=结构性便宜，多数行业同时低估=系统性便宜。看趋势（个数是否持续扩张）比看单点更有效。",
      cross:"与「全A PB 中位数」「破净率」对照：三者同步才是估值层面的共识；若低估行业数多而 PB 中位数不低，说明便宜集中在少数传统行业，属于风格分化而非全市场低估。与「市场宽广度综合分」可分辨估值低与动能弱是否同源。",
      caveat:"用<b>价格分位近似估值分位</b>，行业盈利变化会让价格低而估值不低；expanding 分位带后视成分，早期样本短、判定不稳定；行业指数为价格指数不含分红。反向指标，情绪分已翻转。"
    },
    fx_fe: {
      logic:"近 90 日窗口内各发行日的平均募集份额（不是窗口合计，也不是合计÷90）。发行热度是居民资金入场的滞后映射：行情好→爆款频出→单日份额高；冰点期→募集困难/延长募集→份额低。观察它与指数的<b>时间差</b>比观察绝对数值更有意义。",
      cross:"与「正收益偏股基金占比」「股基滚动年化收益」构成「赚钱效应→申购意愿→发行放量」链条；与「基金股票仓位」对照，可区分是场外新增资金入场还是存量机构加仓。",
      caveat:"东财接口仅回溯至 <b>2023-01</b>（约 3.8 年样本），没有 2015/2018/2020 等典型牛熊，分位的跨时代可比性明显弱于其他指标；发行节奏还受审批与渠道排期影响，并非纯情绪。综合分在 2023-02 前不含本指标。"
    },
    pgjj_zsy: {
      logic:"以上证基金指数近 1 年收益为正的天数在 252 日滚动窗口中的占比，代理「过去一年买偏股基金赚钱的概率」。占比高=赚钱效应扩散、申购意愿强；占比低=普遍套牢、情绪冰点。属于慢变量，方向比水平更重要。",
      cross:"与「股基滚动年化收益」看同一批持有人的短/长期体感；与「新基金发行」看赚钱效应是否传导为申购行为；与「基金股票仓位」看机构行为是否与持有人体感背离。",
      caveat:"用单一基金指数代替全市场偏股基金全样本，忽略个基分化；「近 1 年为正」只看方向不看幅度；252 日滚动窗口使信号滞后约半年，拐点识别能力弱。"
    },
    qschsl: {
      logic:"成交额 ÷ 总市值，衡量筹码换手速度。高=分歧大、交易火热、情绪亢奋；低=交投冰点。A 股存在「量能时代」台阶：2024-09 沪市官方口径 0.58%→1.55% 是真实放量，绝对数值跨时代不可直接比，请改看图中<b>紫色「历史水位(分位)」线（右轴 0–100）</b>——它是全历史 expanding 排名，尺度无关。",
      cross:"与「交易拥挤度」区分：换手率看总量热度，拥挤度看成交分布；两者同高=又热又抱团，结构更脆弱。与「上涨家数占比」对照可判断放量是普涨还是多空分歧。",
      caveat:"2022 年前沪市无官方换手率，用深市×稳定比例桥接，桥接段只保证形态与量级可比，不宜把绝对值当精确值；单日换手率在极端行情易失真，建议看 10~20 日平滑；分位为 expanding 口径，会随数据更新小幅变化。"
    },
    qschsl_sse: {
      logic:"上交所官方每日股票换手率，2022 起全程同一口径、不拼接深市、不做系数换算，专门用来验证上方「全市场换手率」桥接口径是否可靠。两者在 2024-09 同步跳升，已核验为真实放量而非拼接错误。",
      cross:"与「全市场换手率」主图同图对照；形态一致说明桥接没有引入人为断点。",
      caveat:"只覆盖沪市，数值系统性低于全市场；起点 2022、样本较短；不参与综合情绪分，也不单独做情绪判断。"
    },
    pcr: {
      logic:"上交所 ETF 期权未平仓认沽/认购持仓比，综合 50/300/500/科创50ETF 等 5 个标的。A 股实证为<b>顺周期</b>：PCR 与指数同向，低位往往对应市场已在底部区域、此后收益更好；高位对应情绪偏热、位置偏高。这与美股常用的反向解读相反，是本页面最容易被读反的指标。",
      cross:"与「沪深300 RSI14 / BIAS20」对照短期位置；与「顶底共振信号板」看是否与其他极值同步触发；与「两融余额增速」对照杠杆资金与期权保护需求。",
      caveat:"持仓量 PCR 受期权到期、移仓与做市商对冲影响，日度噪声大；样本自 2021 起，未覆盖完整牛熊；卡片提到的「低 15% 分位未来 60 日 {@pcr_low60}%」是 {@pcr_start} 以来的历史描述统计（{@pcr_low_n} 个样本、全历史基准 {@pcr_base60}%），数字随每次数据更新自动重算，非预测。"
    },
    zzpgnh: {
      logic:"往前 3 年买入并持有偏股基金的年化回报，代理中长期持有人的真实体感。深度负值=长期套牢、赎回压力大，常对应底部；明显正值=赚钱效应积累、情绪偏热。3 年窗口让它非常平滑，适合判断周期位置而非择时。",
      cross:"与「正收益偏股基金占比」（1 年体感）、「新基金发行」（申购行为）连成完整链条；与「基金股票仓位」看机构行为与持有人体感是否背离。",
      caveat:"用上证基金指数代理全样本偏股基金，不含分红与个基 alpha；3 年窗口重叠严重，相邻读数高度自相关，不能当作独立样本；不同基期读数受起点行情影响。"
    },
    magic: {
      logic:"沪深300价格指数 ÷ 中债综合财富指数的归一化比价，衡量股债长期相对强弱。比价低=股票长期跑输债券、权益被冷落，历史上多对应底部；比价快速抬升=股票显著跑赢、拥挤与过热风险上升。归一化起点只影响绝对数值，趋势与分位不受影响。",
      cross:"与「A股风险溢价」同属股债比较：ERP 看估值补偿，神奇指标看已实现回报，两者背离时值得深究；与「ERP 股债归因」一起分辨低利率环境的影响。",
      caveat:"用<b>价格指数</b>而非全收益指数、未计股息，长期会系统性低估股票端回报；债券端财富指数含利息再投资；代理口径与原站（沪深300全收益 vs 偏债基金指数）不同，仅作方向参考。正向指标：比价越低，情绪分越低（2026-11-24 由反向纠正为正向，不再翻转）。"
    },
    etf300_ratio: {
      logic:"三只上交所头部 300ETF 规模 ÷ 沪深300 流通市值，衡量被动资金对大盘核心资产的边际定价权。2024 年以来的趋势性抬升主要对应汇金等资金增持宽基 ETF，属于<b>市场结构变化</b>，本身不含情绪方向判断。",
      cross:"与「交易拥挤度」对照：被动资金集中在大盘权重，若同时出现成交向头部集中，指数层面定价更依赖少数资金；与「两融余额增速」区分中长期配置盘与短期杠杆盘。",
      caveat:"分子仅含上交所 3 只 ETF（深市 159919 因接口不可用未纳入），低估被动资金总规模；分母以指数点位×流通市值锚线性代理；比例上行既可能是 ETF 增持，也可能是分母市值缩水，须结合绝对规模读。不进综合分。"
    },
    margin_growth: {
      logic:"融资余额相对 60 个交易日前的变动率，看的是杠杆资金进出的<b>速度</b>而非绝对规模。快速上行=加杠杆、风险偏好抬升；转负并持续走低=主动去杠杆，常出现在调整后半段或底部区域。斜率由负转正往往比绝对水平更早给出线索。",
      cross:"与卡内「平均维持担保比例」看杠杆安全垫（越低越接近强平压力区）；与「全市场换手率」「上涨家数占比」判断去杠杆是否接近尾声。",
      caveat:"两融标的范围与监管规则多次调整，长期可比性弱于纯价量指标；60 日窗口有基期效应；融资余额不含场外杠杆与其他增量资金，不能代表全市场杠杆水平。"
    },
    margin_index: {
      logic:"副图「安全垫缺口」= 平均维持担保比例的近 3 年（750 交易日）滚动中枢 − 当前担保比例，单位百分点。正=当前担保比例低于自身中枢、安全垫偏薄、强平压力上升；负=安全垫偏厚。用中枢差而非绝对水平，是为了规避担保比例中枢长期上移带来的口径漂移，只用当日及以前数据、无前视。主图把担保比例与上证综指放在双轴叠加：两者因「市值/负债」机械联动而高度同向，叠加是为了看同步性——指数快速下跌而缺口同步冲高时，才是被动去杠杆值得警惕的组合；维保低于 240% 的时段把指数线段标红，并画 240% 虚线警戒位。",
      cross:"与另两张两融卡分工：「融资余额60日增速」看杠杆资金的<b>进出速度</b>，「两融交易额占成交额」看<b>参与程度</b>，本卡看存量<b>安全垫厚度</b>——参与度高且安全垫薄（脆弱）与参与度高但安全垫厚（强势加杠杆）是两种完全不同的状态。与「全市场换手率」「上涨家数占比」对照，可判断下跌是普跌还是集中在高杠杆账户。",
      caveat:"<span class=\"warn\">注意：</span>本卡的「风险分位」方向与情绪分相反——<b>越高越谨慎</b>（安全垫越薄、强平压力越大），不可与页面其他卡的「情绪分越高越乐观」混用。240% 是经验警戒线、不是官方平仓线，真实强平阈值因券商与标的而异；中枢取 750 日<b>均值</b>而非中位数，对极端值敏感；担保比例受市值与负债机械联动，与指数高度同向，不是独立择时信号。早期副图曾用「20 日变化的滚动回归残差」，实测在历史顶部比底部更极端（区分度 −12，截至 2026-11 的描述性统计），无法作顶底参照，故弃用；残差列仍保留在 CSV 供对照。数据起点受两融统计披露限制，不含场外配资。本卡为结构观察指标，不计入综合情绪分。"
    },
    margin_turnover: {
      logic:"两融交易额 ÷ A 股成交额，衡量<b>有多少成交是借钱做出来的</b>。分子分母同为成交金额，A 股总市值的长期增长被约掉，是这批两融数据里跨时代最可比的一根；日频流量比也不吃存量累积。越往上=杠杆资金主导定价越明显。",
      cross:"与「融资余额60日增速」分工：本卡看杠杆资金<b>参与度</b>（今天的成交里杠杆占多少），增速看杠杆资金<b>进出速度</b>；与「两融担保比例·安全垫缺口」合看能区分「参与度高但安全垫厚」（强势加杠杆）与「参与度高且安全垫薄」（脆弱）。与「全市场换手率」「交易拥挤度」对照，可判断放量是杠杆推动还是普涨。",
      caveat:"它是<b>同步/状态指标，不是前瞻择时因子</b>：高分位组未来 60 日收益并不更差，等它到极端时行情往往已在亢奋中后段。全历史 95 分位那条线主要由 2014-15 那轮传染病式加杠杆贡献（数据自 2012-09 起，不含 2007 那一轮），2016 年后的常态区间明显更窄，所以<b>别把绝对数值跨时代直接比</b>，以分位为准。两融标的范围与折算率规则多次调整，长期可比性弱于纯量价指标；不含场外配资。不进综合分。"
    },
    margin_participation: {
      logic:"参与交易的投资者数量 ÷ 两融投资者总数。分子分母都是<b>户数</b>，天然免疫名义规模漂移。它回答的是「今天有多少比例的两融账户在动用杠杆」——<b>广度</b>，不是强度；强度看下面「户均加杠杆速度」那一项。",
      cross:"与「两融交易额占成交额」分工：那张看成交里杠杆占多少（市场层面），这张看有多少散户在动（账户层面）；两者同高=量价齐热。与「融资余额60日增速」对照可分辨「参与广但余额没涨」（散户小额频繁交易）与「余额也涨」（真加杠杆）。与「两融担保比例·安全垫缺口」合看，判断这股参与热情是否已经透支安全垫。",
      caveat:"这是公开数据里<b>最接近</b>「散户加杠杆」的口径，但不是它本身——交易所与中证数据都不披露账户资产分层或单笔委托金额，所以「单笔10万以下占比」这类指标无法公开复刻。样本自 <b>2015-04</b>（中证数据开始披露投资者户数），只覆盖一轮完整牛熊。另两个散户口径实测更差：<b>开户潮</b>（60日新增户数/总户数）顶均仅 43 分位——牛市中期才想起来开户，创天量时行情已走完；<b>户数增速−余额增速</b>方向反了（顶 23/底 73），因为暴跌时余额跌得比户数快，它其实是余额增速的镜像。「参与交易」也含卖券还款，不等于全是新增借钱。不进综合分。"
    },
    breadth_ma200: {
      logic:"长期趋势参与度：>70% 普涨、趋势强；<20% 普跌、超卖。最关键的用法是<b>背离</b>——指数创新高而该占比走低，说明涨势由少数权重股支撑；指数创新低而占比不再创新低，说明抛压集中在少数个股、内部已在修复。",
      cross:"与「市场宽广度综合分」「NH-NL」「上涨家数占比」构成宽度三叉验证；本卡看长期趋势，综合分看多维度合成；与「顶底共振信号板」的 200 日宽度 5 日回升确认条件直接对应。",
      caveat:"个股收盘价未复权，除权跳空会让个股短暂「跌破」均线；需上市满 200 个交易日才纳入，新股大量上市会改变分母；股票池为当前在市 A 股，存在轻微幸存者偏差。日频横截面自算，非官方数据。"
    },
    a_pb: {
      logic:"全市场估值中枢，用<b>中位数</b>而非整体法，不易被少数超大市值股拉动；辅助的加权平均 PB 对小盘股更敏感，两者背离提示大小盘估值分化。月频（约 263 个月点），与页面日频指标不同频，区间切换按数据点计。",
      cross:"与「破净率」看极端折价的广度、与「低估指数行业」看便宜是集中还是普遍、与「A股风险溢价」看股债相对性价比；与「基金股票仓位」对照估值与机构实际行为。",
      caveat:"PB 不含盈利质量，亏损侵蚀净资产会让 PB 显得偏高；净值为季度快照，价格日变而净资产滞后；月频样本量远小于日频卡，分位精度较低，单月跳动不宜过度解读。"
    },
    below_net: {
      logic:"破净个股数 ÷ 全A公司数。市场愿意以低于净资产的价格卖出大量公司，是系统性悲观最硬的证据之一；按年度峰值自动取历史前 4 大底：{@bn_peaks}。它给的是<b>赔率不是时点</b>：高位可维持数月，且顶部预测力明显弱于底部。",
      cross:"与「全A PB 中位数」「A股风险溢价」验证便宜是否真实；与「NH-NL」「宽度综合分」看抛压是否开始收敛；与「顶底共振信号板」看是否形成多维极值共振。",
      caveat:"因子公司剔除规则不同，与东财等外部口径可能有 1~2 个百分点差异；银行地产等重资产行业权重变化会结构性影响读数；PB<1 可能是资产质量折价而非低估。反向指标：卡片顶部显示原始值分位，情绪分已翻转。"
    },
    nhnl: {
      logic:"创 60 日新高个股占比 − 创新低个股占比（百分点）。大幅为负=普跌、抛压广泛；由极负值持续收敛，往往是下跌动能衰竭的早期迹象。核心用法仍是<b>背离</b>：指数创 60 日新低而 NH-NL 不再创新低，说明下跌只剩少数权重股贡献。",
      cross:"与「上涨家数占比 / 腾落线」「站上200日线占比」共同确认宽度修复是否全面；与共振板的「底部动能背离」标记直接对应；与「沪深300 RSI14」看指数动量与内部动能是否同步。",
      caveat:"60 日窗口对快速 V 型反转不敏感；需上市满 60 个交易日才纳入，新股潮会稀释占比；未复权价格的除权跳空会制造假新低。单日极值常由消息面驱动，建议看 5 日均值。"
    },
    adv_ratio: {
      logic:"短周期参与度：收盘价高于前一日收盘的个股占比。单日噪声大，重点是它是否与 <b>20 日动量广度、多头排列占比</b>同步回升——同步才是全面修复；只有指数反弹而宽度不跟，通常是指标股拉动。腾落线(ADL)是每日净广度的累计值，绝对值无意义，看它是否仍与指数同步创新低。",
      cross:"与「NH-NL」「麦克莱伦摆动值」看短/中期宽度动能；与「交易拥挤度」判断涨跌是否集中在头部；与「市场宽广度综合分」看单维度与合成读数是否一致。",
      caveat:"单日涨跌家数受停牌、一字板、除权影响；横截面为当前在市 A 股，存在幸存者偏差；极高/极低的单日占比常由突发消息驱动，不宜线性外推。"
    },
    hs300_rsi: {
      logic:"Wilder RSI(14)，<30 超卖、>70 超买，衡量的是短期涨跌<b>速度</b>。强势下跌趋势中 RSI 可在 30 下方长期钝化，单独用阈值抄底容易被趋势碾过；BIAS20 为负说明指数在 20 日均线下方，负值越深短期跌幅越急，MA60 位置给出中期趋势背景。",
      cross:"与「破净率」「站上200日线占比」「宽度综合分」等结构性指标共振，才具备赔率意义；与共振板的趋势确认（指数 20 日动量转正）和底部确认对照；与「PCR」看短期位置是否互相印证。",
      caveat:"只覆盖沪深300，不反映中小盘；14 日窗口短、信号频繁；价格指数不含分红；30/70 是教科书阈值，未按 A 股样本优化，历史分位比固定阈值更可靠。"
    },
    erp_attrib: {
      logic:"把近 250 交易日 rp 变动拆成股票端 Δ(1/PE) 与债券端 −Δ(10年国债收益率)。<b>只有股票端上行才代表股票真的变便宜</b>；债券端下行只是无风险利率更低，此时用 ERP 高历史分位判断「便宜」会系统性高估权益性价比。图中红/橙/蓝三线同轴，可直接看出抬升由谁贡献。",
      cross:"必须与上方「A股风险溢价」主卡一起读：本卡显示<b>原始值分位</b>，主卡显示<b>翻转后的情绪分</b>，两者方向相反，勿混用；再与 10年国债历史分位、「全A PB 中位数」交叉验证。",
      caveat:"PE 为月频 ffill，股票端贡献呈阶梯状属正常；「便宜错觉」的债券端占比阈值是经验设定，未经样本外检验；低利率环境下 ERP 中枢本身会系统性抬升，跨时代分位比较需谨慎。"
    },
    fund_position: {
      logic:"机构已经加了多少仓：高仓位=弹药消耗充分、增量买盘有限，历史上多对应情绪偏热与阶段性高位；低仓位=现金充裕、潜在买盘足，多对应底部区域。看近 4 周变化与 12 周均线的方向，比看单点水平更能识别加减仓。",
      cross:"与「新基金发行」区分存量仓位与增量资金；与「股基滚动年化收益」对照机构行为与持有人体感；与「两融余额增速」看机构与杠杆资金是否同向。",
      caveat:"这是第三方用基金净值<b>回归测算</b>的估计值，并非季报披露的真实持仓，不同机构口径可差 1~3 个百分点；起点 2017-12、周频样本较短；风格剧烈切换时测算误差放大。请以历史分位与方向为主。"
    },
    m1m2: {
      logic:"M1 以企业活期存款为主，M2 还含居民储蓄与定期存款。剪刀差走阔或由负转正=资金「活化」、流入实体与风险资产，历史上常领先或同步于行情；深度为负=资金沉淀、风险偏好低。看 3 月均线的方向比看单月跳变更可靠。",
      cross:"与「两融余额增速」对照宏观流动性是否传导到杠杆资金；与「A股风险溢价 / ERP 股债归因」对照低利率环境；与「回购规模」共同观察实体与产业资本的行为。",
      caveat:"央行 2024 年起调整 M1 统计范围（纳入个人活期存款与非银支付备付金），<b>前后绝对值不可比</b>；月频且常修订，末月数据可能回溯调整；剪刀差受基数效应影响大，勿跨时代比绝对值。"
    },
    repurchase: {
      logic:"滚动 12 月计划回购金额，是产业资本用真金白银表达「自家股票便宜」的行为，放量常见于市场底部或政策鼓励期（2018Q4、2024 年回购增持再贷款）。同时看「已实施 / 计划」比例，可判断表态是否落地，而非只发预案。",
      cross:"与「破净率」「全A PB 中位数」一起作为底部辅助证据；与紧邻的「重要股东增减持」对照公司买与股东买是否同向；与「顶底共振信号板」的底部分位对照；与「M1-M2」看企业资金环境是否配合。",
      caveat:"计划金额取预案上下限均值、未必全部实施；已回购金额按方案起始月归档而非实际实施月；金额未经市值归一化，长期有规模膨胀趋势，<b>务必以历史分位与相对变化为主</b>。"
    },
    holder_change: {
      logic:"滚动 12 月「增持估算额 − 减持估算额」。回购是公司拿自有资金买回股份，增减持是大股东/董监高买卖自家股份，同属产业资本表态但主体不同；净增持放量常出现在底部或政策鼓励期，净减持放量多见于行情亢奋期。图上橙/蓝虚线分别是增持与减持<b>总额</b>，净额为二者之差——三条线要一起看：净额为负但增持总额同步抬升，说明买卖都活跃，不等于单边看空。",
      cross:"与紧邻的「A股回购规模」对照公司买与股东买是否同向，两张卡连排便于比较；与「破净率」「全A PB 中位数」作为底部辅助证据；与「顶底共振信号板」的底部分位对照。方向性仍需本页「解读有效性后视验证」表检验，不宜直接当择时信号。",
      caveat:"① 金额 = |变动股数|(万股) × 变动时收盘价<b>估算</b>，不是公告披露的成交金额（接口成交均价缺失约 63%）；② 按<b>公告日</b>归档而非变动日，披露本身有滞后；③ 含大宗交易、协议转让与内部划转——同一笔划转常同时记一笔增持和一笔减持，净额抵消但会<b>虚增增减持总额</b>，卡片文字给出「仅二级市场占比」界定口径；④ 当月为未完结月，滚动值会继续变化；⑤ 2015 年前样本稀疏，作图自 2015-12 起（首个有效月点）；⑥ 金额未经市值归一化，以历史分位与相对变化为主，不宜跨时代比绝对值。"
    },
    arms: {
      logic:"TRIN=(涨家数/跌家数)÷(涨股总量/跌股总量)，代数上等价于「平均每只下跌股量 ÷ 平均每只上涨股量」，衡量量在涨跌两组之间的<b>分配</b>，不是全市场抛压总量。A 股齐涨齐跌使家数比在极端单边日失去上界：普跌日 TRIN 机械偏低（并非买盘强劲），普涨日 TRIN 机械偏高（并非恐慌抛售）。曲线上 TRIN>2 的样本中普涨日占绝大多数、恐慌日极少（2026-12-03 快照：98 日中 69 日普涨、1 日恐慌，随数据更新变化），教科书「>2=恐慌超卖/底部机会」<b>不可机械套用</b>。",
      cross:"必须与「上涨家数占比」同时读：先判断当天是普涨、普跌还是均衡，再解释 TRIN；与「市场宽广度综合分」「麦克莱伦摆动值」确认量价宽度；共振板已在上涨占比 <20% 或 >80% 的单边日剔除 TRIN 维度。",
      caveat:"主口径用成交额÷收盘价反推股数（实测误差 <0.5%），另附成交额口径对照；10 日平滑能降噪但不能消除家数比的结构性失真；极端单边日读数应直接忽略，改看宽度指标；本卡显示原始值分位，不做方向翻转。"
    },
    breadth_score: {
      logic:"把站上 MA200/MA60 占比、NH-NL、上涨家数占比、20 日动量广度、多头排列占比各自取全历史 expanding 分位后<b>等权合成</b> 0~100。高=普涨、内部健康；低=普跌、内部动能枯竭。比单一口径更稳健，但也更平滑、更滞后。紫虚线为 Zweig 宽度推力 EMA10：由 ≤40% 在 10 日内快速升破 61.5%，是经典的底部反转确认信号。",
      cross:"与「站上200日线占比」「NH-NL」「上涨家数占比」三张单卡核对合成来源是否一致；与「顶底共振信号板」的趋势确认/底部确认对照；与「沪深300 RSI14」看指数动量与内部动能是否背离。",
      caveat:"等权合成未做相关性去重，多个高度相关的宽度维度会被重复计入；分位随历史累积变化；Zweig 推力在 2026-11 审计时全历史仅触发 14 次、样本很少（描述性快照，随数据更新变化），61.5% 阈值来自美股经验，未做 A 股样本外检验。"
    },
    mcclellan: {
      logic:"用净广度占比 (涨−跌)/有效股票数×100 的 EMA19 − EMA39 得摆动值，Summation 为其累计和。它是<b>动能</b>指标：正=短期（19 日）动能强于中期（39 日），负=反之；上穿 0=短期买盘相对转强，<b>深度负值后开始收敛</b>常是下跌动能衰竭的早期迹象。它<b>不直接等于当日涨跌家数</b>——大面积下跌的单日只按 EMA 权重摊进快线，慢线本身更低时差值仍可为正。Summation 是长期趋势，与指数背离时提示内部参与度不足。",
      cross:"与「上涨家数占比」「NH-NL」对照短中期宽度；与「市场宽广度综合分」区分动能与水平；与共振板的宽度回升确认条件呼应。判断「当下市场多差」看净广度，判断「下跌动能在加强还是衰竭」看摆动值。",
      caveat:"经典版本用净涨跌<b>家数</b>，但 A 股上市公司数由 2015 年约 2800 增至 2026 年约 5500，绝对量纲随时代膨胀，故此处改用占比(pp)，<b>不要直接照搬教科书 ±100 等阈值</b>；EMA 是指数加权、带长尾，不是等权均值，所以「EMA19 > EMA39」与「最近 19 日等权均值 > 39 日等权均值」可能相反，单日大跌对这种差值的影响被权重摊薄；EMA19/39 为经典参数，未按 A 股优化。"
    },
    crowding: {
      logic:"前 5% 个股成交额 ÷ 全A总成交额，衡量成交向少数头部个股的集中程度。经验阈值：<40% 分散健康、40~50% 集中度上升需关注、>50% 结构风险。越高=抱团越紧、结构越脆弱，历史上常对应阶段性高低点或风格切换，但<b>不是单独择时信号</b>。",
      cross:"与「全市场换手率」区分总量热度与分布集中；与卡内 HHI 有效个股数、Top10% 占比交叉验证（全分布视角比单一 5% 切点稳健）；与「头部300ETF占比」看被动资金是否加剧集中。",
      caveat:"股票池为当前在市 A 股（含北交所），早期存在轻微幸存者偏差；5% 切点对股票总数变化敏感；成交额受涨跌停、停牌影响。反向情绪指标：数值越高情绪分越高（越谨慎），不计入综合分。"
    }
  };

  function rangeData(h){
    if(!h || !h.length) return [];
    if(range==="all") return h;
    var yrs={"3y":3,"5y":5,"10y":10}[range];
    if(!yrs) return h;
    var base=new Date((D.data_date||h[h.length-1].date)+"T00:00:00");
    base.setFullYear(base.getFullYear()-yrs);
    var cut=dayStr(base);
    var out=h.filter(function(x){ return x.date>=cut; });
    return out.length>=5?out:h;
  }

  // ---------------- 分项详细解读：动态诊断 ----------------
  // 沪深300 收盘价（由 build_mood.py 注入），用于「同分位区间的历史前瞻收益」描述统计。
  // 这是可核查的样本统计，不是预测模型：样本重叠、未计成本、宏观环境不同，一律在文案中标注。
  var HS = (function(){
    var a=D.hs300_close||[], ds=[], vs=[], map={};
    for(var i=0;i<a.length;i++){ ds.push(a[i][0]); vs.push(Number(a[i][1])); map[a[i][0]]=i; }
    return {dates:ds, vals:vs, map:map, n:vs.length};
  })();
  function hsIdx(date){                 // 二分找 >= date 的第一个交易日
    if(!HS.n) return -1;
    var hit=HS.map[date];
    if(hit!==undefined) return hit;
    var lo=0, hi=HS.n-1, ans=-1;
    while(lo<=hi){ var mid=(lo+hi)>>1; if(HS.dates[mid]>=date){ ans=mid; hi=mid-1; } else lo=mid+1; }
    return ans;
  }
  // ---------------- 历史回放：point-in-time 重算 ----------------
  // history[i].pct 由 expanding(min_periods=20).rank(pct=True) 生成，每个点只用到
  // 当日为止的数据，因此可严格重建任意历史日的读数，不存在前视偏差。
  // lock=true 时鼠标悬停不再改日期；collapsed=true 时顶部状态条缩成角标
  var replay = {on:false, date:null, timer:null, lock:false, collapsed:false, hoverDate:null};
  function lastHsIdx(date){
    var lo=0,hi=HS.n-1,ans=-1;
    while(lo<=hi){ var m=(lo+hi)>>1; if(HS.dates[m]<=date){ ans=m; lo=m+1; } else hi=m-1; }
    return ans;
  }
  function scoreOf(pct,rev){ return pct==null?null:(rev?100-pct:pct); }
  function stateOf(s){ return s==null?"数据不足":(s<=30?"积极":(s>=70?"谨慎":"中立")); }
  function panelByKey(k){
    if(k==="crowding") return D.crowding_panel;
    var p = panels[k] || (D.signal_panels||{})[k] || (D.macro_panels||{})[k] || null;
    if(k==="pcr" && p && p.variants && p.variants[pcrActive]) return p.variants[pcrActive];
    return p;
  }
  function snapshot(k,p,date){
    if(!p || !p.history || !p.history.length || !date) return null;
    var h=p.history, lo=0, hi=h.length-1, i=-1;
    while(lo<=hi){ var m=(lo+hi)>>1; if(h[m].date<=date){ i=m; lo=m+1; } else hi=m-1; }
    if(i<0) return null;
    var pt=h[i], rev=p.reverse===true, s=scoreOf(pt.pct,rev), sub=h.slice(0,i+1);
    function winPct(years){
      if(s==null) return null;
      var cut=(parseInt(date.slice(0,4),10)-years)+date.slice(4);
      var a=[],q;
      for(q=0;q<sub.length;q++){
        if(sub[q].pct==null || sub[q].date<cut) continue;
        a.push(scoreOf(sub[q].pct,rev));
      }
      if(a.length<20) return null;
      var c=0; for(q=0;q<a.length;q++) if(a[q]<=s) c++;
      return c/a.length*100;
    }
    return {key:k,name:p.name,unit:p.unit,value:pt.value,pct_all:pt.pct,score:s,
            state:stateOf(s),pct_3y:winPct(3),pct_5y:winPct(5),pct_10y:winPct(10),
            reverse:rev,history:sub,freq:p.freq,desc:p.desc,source:p.source,
            auxiliary:p.auxiliary,
            n_history:p.n_history,history_step:p.history_step,
            __asOf:date,__maxIx:lastHsIdx(date)};
  }
  function med(a){ if(!a.length) return NaN; var s=a.slice().sort(function(x,y){return x-y;}); var m=s.length>>1; return s.length%2?s[m]:(s[m-1]+s[m])/2; }
  function rstat(a){
    if(!a.length) return {n:0,avg:NaN,med:NaN,win:NaN};
    var s=0,w=0; for(var i=0;i<a.length;i++){ s+=a[i]; if(a[i]>0) w++; }
    return {n:a.length,avg:s/a.length,med:med(a),win:w/a.length*100};
  }
  // 全历史基准：每 20 个交易日取一个样本，避免与自身过度重叠
  var HS_BASE = (function(){
    if(HS.n<61) return null;
    var a20=[],a60=[];
    for(var i=0;i+60<HS.n;i+=20){
      a20.push((HS.vals[i+20]/HS.vals[i]-1)*100);
      a60.push((HS.vals[i+60]/HS.vals[i]-1)*100);
    }
    return {r20:rstat(a20),r60:rstat(a60)};
  })();
  function sPct(v){ return isFinite(v)?((v>=0?"+":"")+moodFmt(v,2)+"%"):"—"; }
  function retHtml(v){
    if(!isFinite(v)) return "—";
    var c=v>=0?"var(--cau)":"var(--pos)";   // 涨红跌绿
    return '<span style="color:'+c+';font-weight:700">'+(v>=0?"+":"")+moodFmt(v,2)+'%</span>';
  }
  // 同分区间样本：按至少间隔 20 个交易日去重，需完整 60 交易日前瞻数据；样本 <8 不出统计
  function fwdCalc(points, cur, key, band, maxIx){
    // maxIx：回放日对应的沪深300索引。回放时只允许「样本日+60交易日 ≤ 回放日」的
    // 已完结样本参与，否则等于偷看未来，就不是那一天的解读了。
    band=band||7.5;
    if(!HS.n || !points || !points.length || !isFinite(cur))
      return {ok:false,reason:"缺少沪深300收盘价序列或面板历史"};
    var a20=[],a60=[],last=-1e9,firstD="",lastD="";
    for(var i=0;i<points.length;i++){
      var raw=points[i][key];
      if(raw==null || raw==="" || points[i].date<HS.dates[0]) continue;  // 无分位 / 早于指数起点，不参与
      var v=Number(raw);
      if(!isFinite(v) || Math.abs(v-cur)>band) continue;
      var ix=hsIdx(points[i].date);
      if(ix<0 || ix+60>=HS.n || (maxIx!=null && ix+60>maxIx) || ix-last<20) continue;
      a20.push((HS.vals[ix+20]/HS.vals[ix]-1)*100);
      a60.push((HS.vals[ix+60]/HS.vals[ix]-1)*100);
      if(!firstD) firstD=points[i].date;
      lastD=points[i].date; last=ix;
    }
    if(a20.length<8) return {ok:false,n:a20.length,reason:"样本不足"};
    return {ok:true,n:a20.length,r20:rstat(a20),r60:rstat(a60),first:firstD,last:lastD,
            lo:Math.max(0,cur-band),hi:Math.min(100,cur+band)};
  }
  function fwdTable(f,label){
    var h='<table class="detail-tbl"><thead><tr><th>样本组</th><th>样本数</th><th>20日均收益</th><th>20日中位</th><th>20日胜率</th><th>60日均收益</th><th>60日胜率</th></tr></thead><tbody>';
    function row(nm,s20,s60){
      h+='<tr><td>'+esc(nm)+'</td><td>'+s20.n+'</td><td>'+retHtml(s20.avg)+'</td><td>'+retHtml(s20.med)+'</td><td>'+moodFmt(s20.win,1)+'%</td><td>'+retHtml(s60.avg)+'</td><td>'+moodFmt(s60.win,1)+'%</td></tr>';
    }
    row(label,f.r20,f.r60);
    if(HS_BASE) row("全历史基准",HS_BASE.r20,HS_BASE.r60);
    return h+'</tbody></table>';
  }
  function fwdSection(f,label,what,isReplay){
    var pit = isReplay ? ' <span class="warn">回放口径：</span>只统计<b>该日之前已完结</b>的样本（样本日+60 交易日 ≤ 回放日），不使用任何未来数据。' : '';
    if(!f.ok){
      return '<div class="dsec full"><div class="dt">同类位置的历史表现（沪深300前瞻收益）</div>'+
        '当前分位 ±7.5 区间内可回溯的有效样本'+(f.n==null?"":' <b>'+f.n+'</b> 个')+
        '（要求 ≥8 个且具备完整 60 个交易日前瞻数据），'+
        (f.reason==="样本不足"?'<b>样本不足，本页不给出统计量</b>，以免小样本造成误导。':'缺少计算所需数据。')+
        pit+' 常见原因：该指标历史起点较晚、当前读数接近历史极值、或数据源为月/周频。</div>';
    }
    var b=HS_BASE;
    var cmp="";
    if(b){
      var d20=f.r20.avg-b.r20.avg, d60=f.r60.avg-b.r60.avg;
      cmp=' 与全历史基准相比，20 日均值'+(d20>=0?'高 ':'低 ')+moodFmt(Math.abs(d20),2)+'pp、60 日均值'+(d60>=0?'高 ':'低 ')+moodFmt(Math.abs(d60),2)+'pp'+
          (Math.abs(d20)<0.5&&Math.abs(d60)<0.5?'，差异很小，不宜据此推断方向。':'。');
    }
    return '<div class="dsec full"><div class="dt">同类位置的历史表现（沪深300前瞻收益）</div>'+
      '把历史上'+what+'落在 <b>'+moodFmt(f.lo,1)+'~'+moodFmt(f.hi,1)+'</b> 区间的观测日取出，按至少间隔 20 个交易日去重，得到 <b>'+f.n+'</b> 个样本（'+esc(f.first)+' ~ '+esc(f.last)+'），统计其后 20 / 60 个交易日的沪深300 收益：'+pit+
      fwdTable(f,label)+cmp+
      '<div style="margin-top:5px;color:var(--text-3);font-size:10.5px">读法：这是<b>描述性统计</b>，只回答「历史上处于相似位置时，指数之后通常怎么走」，不回答「这次会怎么走」。样本区间彼此重叠、未计交易成本与分红、宏观环境不同，且本指标与指数收益之间并无因果关系；若样本数偏少或均值与基准接近，请直接忽略差异。胜率=收益为正的比例。</div></div>';
  }

  function diagSections(k,p){
    var out=[], h=p.history||[], cur=Number(p.value), pf=Number(p.pct_all), s=Number(p.score);
    var unit=esc(p.unit||""), rev=p.reverse===true;
    function add(t,body,full){ out.push('<div class="dsec'+(full?' full':'')+'"><div class="dt">'+t+'</div>'+body+'</div>'); }
    // 0) 回放口径（仅回放时出现，放在最前面避免被当成当前数据）
    if(p.__asOf){
      add("历史回放 · point-in-time 重算，非当前数据",
        '当前显示的是 <b>'+esc(p.__asOf)+'</b> 的读数与解读。原始值分位、近 3/5/10 年窗口分位、近期变化、历史区间、前瞻统计<b>全部只用该日及之前的数据</b>重算（该指标截至该日共 <b>'+(p.n_history||h.length)+'</b> 个观测点）。'+
        ' <span class="warn">重要区别：</span>判读逻辑、联动观察与使用边界是<b>现行规则</b>，不是当天网站真实展示过的文案——重现的是「用今天的规则套用当日数据会得到什么」，而非「当天页面写过什么」。这样后视镜验证才不会用到事后修订过的规则。',true);
    }
    // 1) 当前读数
    var lastD=h.length?h[h.length-1].date:"—", firstD=h.length?h[0].date:"—";
    var freqTxt=p.freq==="monthly"?"月频":(p.freq==="weekly"?"周频":"日频");
    var custLabel = (p.score_label && p.score_label!=="历史分位" && p.score_label!=="情绪分") ? esc(p.score_label) : null;
    add("当前读数 · 三个数字别混淆",
      '<div class="kv"><span>当前值 <b>'+moodFmt(cur,2)+unit+'</b></span>'+
      '<span>原始值全历史分位 <b>'+moodFmt(pf,0)+'</b> / 100</span>'+
      '<span>'+(custLabel||"情绪分")+' <b>'+moodFmt(s,1)+'</b> / 100（'+esc(p.state||"")+'）</span></div>'+
      '<div style="margin-top:4px">「原始值分位」越高＝指标数值本身越高；'+(custLabel?'「'+custLabel+'」'+(p.score_hint?esc(p.score_hint):'为本卡专用口径，方向与情绪分不同')+'，<b>不可与页面其他卡的「情绪分越高越乐观」混用</b>。':'「情绪分」统一为越高越乐观/亢奋'+(rev?'，<b>本卡为反向指标，已把分位翻转</b>（100−分位）':'，本卡为正向指标，两者数值一致')+'。')+
      '历史样本 <b>'+(p.n_history||h.length)+'</b> 个观测点（'+freqTxt+'），覆盖 '+esc(firstD)+' ~ '+esc(lastD)+'。</div>',false);
    // 1b) 麦克莱伦专用：动能分位与宽度分位是两个不同的东西，必须并排解释
    if(k==="mcclellan"){
      var mccLv=mccLevel(p);
      if(mccLv) add("动能分位 vs 宽度分位 · 两个数字别混用",
        '摆动值 <b>'+moodFmt(cur,2)+unit+'</b> 的历史分位 <b>'+moodFmt(pf,0)+'</b>；当日净广度 <b>'+moodFmt(mccLv.value,2)+'pp</b> 的历史分位 <b>'+moodFmt(mccLv.pct,0)+'</b>。'+
        '前者是 EMA19 与 EMA39 的差（短期动能是否强于中期动能），后者是当日涨跌家数的净占比（宽度水平）。'+
        '单日大跌会同时压低两者，但摆动值要先抵消中期均线，所以下跌初期它常仍为正——「大面积下跌 + 动能分位偏中高」并不矛盾，也不是数据错误。'+
        '读<b>当下宽度</b>看净广度分位，读<b>动能方向</b>看摆动值分位。',false);
    }
    // 2) 跨周期位置
    var w3=Number(p.pct_3y), w5=Number(p.pct_5y), w10=Number(p.pct_10y);
    var span=(h.length&&firstD!=="—")?(new Date(lastD+"T00:00:00")-new Date(firstD+"T00:00:00"))/(365.25*86400000):0;
    var dTxt;
    if(!isFinite(w3)||!isFinite(w10)) dTxt="窗口样本不足，无法做跨周期比较。";
    else if(span<10.5) dTxt="该指标历史仅约 <b>"+moodFmt(span,1)+"</b> 年（起点 "+esc(firstD)+"），近 5 / 10 年窗口实际覆盖的是同一段数据，<b>不构成独立的时代对照</b>，不能据此判断中枢是否漂移；跨时代比较请先看注意事项中各数据源的起点。";
    else if(Math.abs(w3-w10)<8) dTxt="近 3 年与近 10 年窗口分位接近，当前读数在不同长度窗口里的相对位置大体一致，没有明显的时代漂移。";
    else if(w3>w10) dTxt="近 3 年窗口分位（<b>"+moodFmt(w3,0)+"</b>）高于近 10 年（<b>"+moodFmt(w10,0)+"</b>），即近三年内「情绪分 ≤ 当前值」的交易日占比更高，说明近三年情绪整体比长历史更靠近当前这一端，同一个读数放回近三年<b>没那么极端</b>。";
    else dTxt="近 3 年窗口分位（<b>"+moodFmt(w3,0)+"</b>）低于近 10 年（<b>"+moodFmt(w10,0)+"</b>），即近三年内「情绪分 ≤ 当前值」的交易日占比更低，说明近三年情绪整体高于当前水平，同一个读数放回近三年<b>显得更极端（更偏低）</b>。";
    var rel3=(w3<35?"偏低端（更悲观）":(w3>65?"偏高端（更乐观）":"居中"));
    add("跨周期位置 · 窗口分位对比",
      '<div class="kv"><span>近3年 <b>'+moodFmt(w3,0)+'</b></span><span>近5年 <b>'+moodFmt(w5,0)+'</b></span><span>近10年 <b>'+moodFmt(w10,0)+'</b></span></div>'+
      '<div style="margin-top:4px">窗口分位的含义：把当前情绪分放回近 3/5/10 年的情绪分序列中，它分别排在第 <b>'+moodFmt(w3,0)+'/'+moodFmt(w5,0)+'/'+moodFmt(w10,0)+'</b> 位（越高＝相对该窗口越乐观）；当前读数相对近三年处于 <b>'+rel3+'</b>。'+dTxt+
      ' <span class="warn">口径提醒：</span>当前情绪分 <b>'+moodFmt(s,0)+'</b> 是<b>绝对水平</b>（0=极悲观、100=极乐观），窗口分位是<b>相对排名</b>，两者不是同一量纲、不能相减；卡片「全历史」格子显示的是<b>原始值</b>的 expanding 分位'+(rev?'（本卡为反向指标，方向与窗口分位相反）':'')+'，同样不可与窗口分位横向比较。跨时代比较请统一用分位、并留意指标中枢漂移。</div>',false);
    // 3) 近期变化
    if(h.length>2){
      var n=Math.min(20,h.length-1), a=h[h.length-1-n], b=h[h.length-1];
      var dv=Number(b.value)-Number(a.value);
      var rel=(isFinite(Number(a.value))&&Math.abs(Number(a.value))>0.01)?dv/Math.abs(Number(a.value))*100:null;
      var dp=(a.pct!=null&&b.pct!=null)?Number(b.pct)-Number(a.pct):null;
      var step=p.freq==="monthly"?"20 个月度观测点（约 20 个月）":(p.freq==="weekly"?"20 个周度观测点（约 20 周）":"20 个日度观测点（约 20 个交易日）");
      var mag=rel!=null?Math.abs(rel):Math.abs(dv);
      var dir=mag<1?"基本走平":(dv>0?"上行":"下行");
      add("近期变化 · 看方向不看单点",
        '最近 '+step+'：原始值由 <b>'+moodFmt(a.value,2)+unit+'</b> 变为 <b>'+moodFmt(b.value,2)+unit+'</b>，'+
        '绝对变化 <b>'+(dv>=0?"+":"")+moodFmt(dv,2)+unit+'</b>'+(rel!=null?'（相对 '+(rel>=0?"+":"")+moodFmt(rel,1)+'%）':'')+'，判断为 <b>'+dir+'</b>；'+
        '同期原始值历史分位 '+(a.pct==null?"—":moodFmt(a.pct,0))+' → '+(b.pct==null?"—":moodFmt(b.pct,0))+
        (dp==null?'':'（'+(dp>=0?"+":"")+moodFmt(dp,1)+' 个百分点）')+'。'+
        ' 单点跳变常由数据源发布节奏或消息面造成，请结合曲线形态与更平滑的辅助线判断。',false);
    }
    // 4) 历史区间位置
    if(h.length){
      var mn=Infinity,mx=-Infinity;
      for(var i=0;i<h.length;i++){ var v=Number(h[i].value); if(!isFinite(v)) continue; if(v<mn)mn=v; if(v>mx)mx=v; }
      if(isFinite(mn)&&isFinite(mx)){
        var pos=(mx>mn)?(cur-mn)/(mx-mn)*100:50;
        var dHi=(mx!==0)?(mx-cur)/Math.abs(mx)*100:null;
        add("历史区间位置 · 与分位不是一回事",
          '全历史原始值区间 <b>'+moodFmt(mn,2)+' ~ '+moodFmt(mx,2)+unit+'</b>，当前值落在区间的 <b>'+moodFmt(pos,1)+'%</b> 位置（0%=历史最低、100%=历史最高）'+
          (dHi!=null?'，距历史最高约 '+moodFmt(Math.abs(dHi),1)+'%（相对最高值）':'')+'。'+
          ' 注意：区间位置按<b>数值距离</b>算，会被极端值拉长；卡片分位按<b>排序名次</b>算，更稳健。两者不一致是正常的，判断极端程度以分位为准。',false);
      }
    }
    // 5) 同分位区间前瞻统计
    out.push(fwdSection(fwdCalc(h,pf,"pct",7.5,p.__maxIx),"同分位区间","原始值历史分位",!!p.__asOf));
    // 6~8) 静态判读知识
    var d=DETAIL[k]||{};
    add("判读逻辑 · 这个指标在衡量什么",d.logic||"请结合卡片下方的指标说明与数据源理解该指标的构造与方向。",true);
    var rs=researchSection(k,p);
    if(rs) add("研究校验 · 这张卡能不能做赔率/IC 检验",rs,false);
    add("联动观察 · 该和哪些卡片一起看",d.cross||"建议与本页其他宽度/估值/资金类卡片交叉验证，避免单一指标下结论。",false);
    add("使用边界 · 常见误读",'<span class="warn">注意：</span>'+(d.caveat||"分位为全历史 expanding 口径，随数据更新会小幅变化；极值可长期钝化，不等于立刻反转。所有卡片仅供研究参考，不构成投资建议。"),false);
    return out;
  }

  function detailBox(k,p,title){
    if(!p) return "";
    var secs=diagSections(k,p);
    return '<div class="detail-box collapsed" data-detail="'+esc(k)+'">'+
      '<div class="detail-hd" data-detail-toggle="1"><span class="dt">'+esc(title||"详细解读")+'</span><span class="dhint">点击标题可收起 / 展开</span></div>'+
      '<div class="detail-body">'+secs.join("")+'</div></div>';
  }

  // 综合情绪分的详细解读：构成明细 + 当前位置 + 同分数区间的历史表现
  // ctx={date} 为回放：历史截断到该日、各分项用快照、前瞻统计限定 PIT。
  function compSections(ctx){
    var comp=D.composite||{}, date=ctx&&ctx.date, isRep=!!date;
    var ch=(comp.history||[]).slice(), cs=Number(comp.score)||50, cstate=comp.state||"中立";
    if(isRep){
      var cut=[]; for(var z=0;z<ch.length;z++){ if(ch[z].date<=date) cut.push(ch[z]); else break; }
      ch=cut;
      if(ch.length){ cs=Number(ch[ch.length-1].score)||0; cstate=stateOf(cs); }
    }
    var out=[];
    if(isRep && !ch.length){
      return ['<div class="dsec full"><div class="dt">历史回放 · 当日无数据</div>'+esc(date)+' 早于综合情绪分历史起点，本页不生成该日的综合分解读。这是数据源起点差异，不是计算错误。</div>'];
    }
    if(isRep) out.push('<div class="dsec full"><div class="dt">历史回放 · point-in-time 重算，非当前数据</div>'+
      '当前综合分与 8 个分项均重算到 <b>'+esc(date)+'</b>：分项情绪分用各自<b>截至该日</b>的 expanding 分位，综合分取该周度历史点，前瞻统计只用该日之前已完结的样本。<span class="warn">判读规则仍是现行版本</span>，不是当天页面真实展示过的文案。</div>');
    var rows=[];
    order.forEach(function(k){
      var p=panels[k]; if(!p) return;
      var q=isRep?snapshot(k,p,date):p; if(!q) return;
      rows.push({name:p.name,value:q.value,unit:q.unit,score:Number(q.score),state:q.state,
                 flag:flags[k]||"精确",reverse:q.reverse===true});
    });
    rows.sort(function(a,b){ return a.score-b.score; });
    var lo=rows[0], hi=rows[rows.length-1];
    var t='<div class="dsec full"><div class="dt">这个分数怎么来的 · 8 个分项'+(isRep?esc(date)+' 读数':'当前读数')+'</div>'+
      '<table class="detail-tbl"><thead><tr><th>指标</th><th>当前值</th><th>情绪分</th><th>状态</th><th>方向</th><th>口径</th></tr></thead><tbody>';
    rows.forEach(function(r){
      t+='<tr><td>'+esc(r.name)+'</td><td>'+moodFmt(r.value,2)+esc(r.unit||"")+'</td><td><b>'+moodFmt(r.score,1)+'</b></td><td>'+esc(r.state)+'</td><td>'+(r.reverse?"反向":"正向")+'</td><td>'+esc(r.flag)+'</td></tr>';
    });
    t+='</tbody></table><div style="margin-top:5px">综合分 = 上述 8 个<b>情绪分</b>的加权平均 = <b>'+moodFmt(cs,1)+'</b>。'+
      (lo&&hi?'当前最悲观的是「'+esc(lo.name)+'」（'+moodFmt(lo.score,1)+'），最乐观的是「'+esc(hi.name)+'」（'+moodFmt(hi.score,1)+'）；两者差值 '+moodFmt(hi.score-lo.score,1)+' 分，'+
       (hi.score-lo.score>60?'说明各分项分歧很大，加权平均会掩盖单一极端信号。':'说明各分项方向相对一致。'):'')+
      ' 交易拥挤度、结构观察、顶底信号与共振板<b>均不计入</b>综合分。</div></div>';
    out.push(t);
    var pctNow=50;
    if(ch.length){
      var cnt=0; for(var i=0;i<ch.length;i++){ if(Number(ch[i].score)<=cs) cnt++; }
      pctNow=cnt/ch.length*100;
    }
    out.push('<div class="dsec"><div class="dt">'+(isRep?'当日位置':'当前位置')+'</div>'+
      '综合分 <b>'+moodFmt(cs,1)+'</b>（'+esc(cstate)+'），在截至'+(isRep?esc(date):'今日')+'的 <b>'+ch.length+'</b> 个周度历史点中处于 <b>'+moodFmt(pctNow,1)+'%</b> 分位；距中立线 50 有 <b>'+(cs>=50?"+":"")+moodFmt(cs-50,1)+'</b> 分。'+
      ' 分数越低＝情绪越悲观（常对应底部区域），越高＝越亢奋（常对应顶部区域）。</div>');
    var meta=comp.meta||{};
    out.push('<div class="dsec"><div class="dt">怎么读 · 使用边界</div>'+
      '综合分是<b>情绪温度计，不是择时信号</b>：① 8 项按权重加权（rp/magic 0.7、zzpgnh 0.8、其余 1.0），未做相关性去重，多个同源指标会互相强化，也可能稀释单一极端信号；② 4 项为代理/近似口径，方向参考为主；'+
      '③ 历史按「当日已有数据的指标加权」还原至 <b>'+esc(meta.history_start||"2000 年代")+'</b>，全部 '+moodFmt(meta.n_metrics||8,0)+' 项齐备自 <b>'+esc(meta.full_start||"—")+'</b> 起，早期口径与当前不完全可比；'+
      '④ 极值可长期钝化，低分不等于立刻反弹、高分不等于立刻见顶；⑤ 历史周频点与当前日度更新不同频。</div>');
    out.push(fwdSection(fwdCalc(ch,cs,"score",7.5,isRep?lastHsIdx(date):null),"同分数区间","综合情绪分",isRep));
    return out;
  }
  function compDetailHtml(ctx){
    return '<div class="detail-box collapsed" data-detail="__composite__">'+
      '<div class="detail-hd" data-detail-toggle="1"><span class="dt">详细解读 · 综合情绪分</span><span class="dhint">点击标题可收起 / 展开</span></div>'+
      '<div class="detail-body">'+compSections(ctx).join("")+'</div></div>';
  }

  // ---------------- 回放：局部刷新，只改文字与数字，不重建图表 ----------------
  function setReplayDate(date){ if(!date) return; replay.date=date; replay.hoverDate=date; refreshReplay(); }
  // 逐交易日切换（不是自然日）：用注入的沪深300收盘价序列作为交易日历
  var TRADE_DATES = (D.hs300_close||[]).map(function(x){ return x[0]; });
  function stepReplay(delta){
    if(!TRADE_DATES.length) return;
    var cur = replay.date || D.data_date || TRADE_DATES[TRADE_DATES.length-1], i=-1;
    for(var j=0;j<TRADE_DATES.length;j++){ if(TRADE_DATES[j]<=cur) i=j; else break; }
    if(i<0) i=0;
    var ni=Math.max(0,Math.min(TRADE_DATES.length-1,i+delta));
    replay.lock=true;
    setReplayDate(TRADE_DATES[ni]);
  }
  function scheduleReplay(date){
    if(!replay.on || replay.lock || !date || date===replay.date) return;
    if(replay.timer) clearTimeout(replay.timer);
    replay.timer=setTimeout(function(){ setReplayDate(date); },110);
  }
  function refreshReplay(){
    var date=replay.on?replay.date:null, i, j, e;
    var banner=document.getElementById("replayBanner");
    if(banner){
      banner.style.display=date?"flex":"none";
      var bd=document.getElementById("replayBannerDate");
      if(bd) bd.textContent=date||"—";
      banner.classList.toggle("mini",!!replay.collapsed);
    }
    var toolbar=document.getElementById("replayToolbar");
    if(toolbar) toolbar.classList.toggle("on",!!date);
    if(app && app.classList) app.classList.toggle("replay-on",!!date);
    function setTag(db,d){
      if(!db) return;
      var tag=db.querySelector(".replay-tag"), hd=db.querySelector(".detail-hd .dt");
      if(d){
        if(!tag && hd){ tag=document.createElement("span"); tag.className="replay-tag"; hd.appendChild(tag); }
        if(tag) tag.textContent="回放 "+d;
      } else if(tag && tag.parentNode) tag.parentNode.removeChild(tag);
    }
    var boxes=app.querySelectorAll(".panel[data-panel]");
    for(i=0;i<boxes.length;i++){
      var box=boxes[i], k=box.getAttribute("data-panel"), p=panelByKey(k);
      if(!p) continue;
      var q=date?snapshot(k,p,date):null, noData=!!date&&!q, v=q||p;
      var isMain=!!panels[k] || k==="crowding";
      box.classList.toggle("replaying",!!date);
      var cell=function(n){ return box.querySelector('[data-cell="'+n+'"]'); };
      var db=box.querySelector('.detail-box[data-detail]');
      var st=(p.history&&p.history.length)?p.history[0].date:"—";
      if(noData){
        // 数据源起点晚于回放日：绝不能静默显示当前值，否则会把今天的读数当成历史
        if((e=cell("value"))) e.textContent="—";
        if((e=cell("score"))) e.textContent="—";
        for(j=0;j<4;j++){ var c=cell("p"+j); if(c) c.textContent="—"; }
        if((e=cell("interp"))) e.innerHTML='<b>数据解读：</b><b style="color:var(--cau)">'+esc(date)+' 该指标尚无数据</b>（历史起点 '+esc(st)+'），这一天不存在可重现的解读。';
        if(db){ var nd=db.querySelector(".detail-body"); if(nd) nd.innerHTML='<div class="dsec full"><div class="dt">历史回放 · 当日无数据</div>该指标起于 <b>'+esc(st)+'</b>，'+esc(date)+' 尚未开始记录，本页不生成解读。这是各数据源历史起点不同所致，不是计算错误；同页其他卡片照常回放。</div>'; }
      } else {
        if((e=cell("value"))) e.textContent=moodFmt(v.value, p.unit==="个"?0:2);
        if((e=cell("score"))){
          e.textContent=moodFmt(isMain?v.score:v.pct_all, 1);
          if(isMain) e.style.color=stateColor(v.state);
        }
        var arr=[v.pct_3y,v.pct_5y,v.pct_10y,v.pct_all];
        for(j=0;j<4;j++){ var c2=cell("p"+j); if(c2) c2.textContent=moodFmt(arr[j],0); }
        if((e=cell("interp"))) e.innerHTML='<b>数据解读：</b>'+expandFacts(interpretation(k,v));
        if(db){ var body=db.querySelector(".detail-body"); if(body) body.innerHTML=expandFacts(diagSections(k,v).join("")); }
      }
      if((e=cell("state")) && isMain){
        e.textContent=noData?"无数据":v.state;
        e.className="pstate "+(noData?"":stateCls(v.state));
      }
      setTag(db,date);
      var aux=box.querySelectorAll('[data-cell="aux"]');
      for(j=0;j<aux.length;j++) aux[j].style.display=date?"none":"";
    }
    var cdb=app.querySelector('.detail-box[data-detail="__composite__"]');
    if(cdb){
      var cbody=cdb.querySelector(".detail-body");
      if(cbody) cbody.innerHTML=expandFacts(compSections(date?{date:date}:null).join(""));
      setTag(cdb,date);
    }
    var inp=document.getElementById("replayDate");
    if(inp && date && inp.value!==date) inp.value=date;
    var btn=document.getElementById("replayBtn");
    if(btn) btn.textContent=replay.on?"退出回放":"开启回放";
    var lockBtn=document.getElementById("replayLockBtn");
    if(lockBtn){
      lockBtn.textContent=replay.lock?"解除锁定":"锁定当前日期";
      lockBtn.classList.toggle("locked",replay.lock);
    }
    var bmode=document.getElementById("replayBannerMode");
    if(bmode) bmode.textContent=replay.lock?"日期已锁定":"跟随鼠标（单击图表可锁定）";
    var collapseBtn=document.getElementById("replayCollapse");
    if(collapseBtn) collapseBtn.textContent=replay.collapsed?"展开":"收起";
    var hint=document.getElementById("replayHint");
    if(hint) hint.textContent = !replay.on
      ? "开启后，把鼠标移到任意走势图上即可重现那一天的读数与解读"
      : (replay.lock
          ? "已锁定 "+(date||"—")+" · 鼠标移动不会再切换日期；点「解除锁定」恢复跟随，或用上一天/下一天、← → 逐日切换"
          : "跟随鼠标中 · 单击图表任意位置即可锁定该日，之后可自由移动鼠标；也可用日期框、上一天/下一天或 ← →");
  }
  function bindReplayEvents(){
    for(var i=0;i<charts.length;i++){
      var c=charts.at(i);
      if(c.__replayBound) continue;
      var ds;
      try{ var op=c.getOption(); ds=op&&op.xAxis&&op.xAxis[0]&&op.xAxis[0].data; }catch(err){ continue; }
      if(!ds || !ds.length) continue;
      c.__replayBound=true;
      (function(dates, chart){
        chart.on("updateAxisPointer",function(ev){
          if(!replay.on) return;
          var ai=ev&&ev.axesInfo&&ev.axesInfo[0];
          if(!ai || ai.axisDim!=="x") return;
          var d=(typeof ai.value==="string" && /^\d{4}-/.test(ai.value)) ? ai.value : dates[Number(ai.value)];
          if(!d || !/^\d{4}-\d{2}-\d{2}$/.test(d)) return;
          replay.hoverDate=d;        // 始终记住鼠标所指的那一天（点击时用它）
          if(replay.lock) return;    // 锁定后鼠标移动不再切换日期
          scheduleReplay(d);
        });
        // 单击图表 = 锁定鼠标所指的那一天，之后可自由把鼠标移出图表去读文字
        // 日期来自 axisPointer 而非 convertFromPixel（后者在部分图表返回 null），
        // 因此区间切换/主题重建实例后依然有效；DOM 监听只挂一次。
        var dom=chart.getDom();
        if(!dom || dom.__replayClickBound) return;
        dom.__replayClickBound=true;
        dom.addEventListener("click",function(ev){
          if(!replay.on) return;
          var r=dom.getBoundingClientRect(), px=ev.clientX-r.left, py=ev.clientY-r.top;
          try{  // 点到 dataZoom 滑块等绘图网格外的区域时不锁定
            var inst=(window.echarts&&echarts.getInstanceByDom)?echarts.getInstanceByDom(dom):null;
            if(inst && !inst.containPixel({gridIndex:0},[px,py])) return;
          }catch(e){}
          var d=replay.hoverDate||replay.date;
          if(!d) return;
          replay.lock=true;
          setReplayDate(d);
        });
      })(ds,c);
    }
  }

  var theme = (function(){ try{ return localStorage.getItem("fg_theme")||localStorage.getItem("mood_theme")||"light"; }catch(e){ return "light"; } })();
  function moodApplyTheme(t){
    theme = t;
    document.documentElement.setAttribute("data-theme", t==="dark"?"dark":"light");
    try{ localStorage.setItem("mood_theme", t); localStorage.setItem("fg_theme", t); }catch(e){}
    var btn = document.getElementById("themeToggle");
    if(btn){ btn.querySelector(".tt-ico").textContent = t==="dark"?"☀":"◐"; btn.querySelector(".tt-label").textContent = t==="dark"?"浅色":"暗色"; }
    if(charts.length){ charts.forEach(function(c){ try{ c.dispose(); }catch(e){} }); charts.clear(); moodRenderCharts(); }
  }
  moodApplyTheme(theme);

  function moodFmt(v,n){ var x=Number(v); if(!isFinite(x)) return "—"; return x.toFixed(n===undefined?2:n); }
  // 麦克莱伦卡的「当日净广度」水平分位：与 p.pct_all 同口径（截至当日的 expanding 名次，
  // min_periods=20 在序列末端与全样本名次等价）；按「当前显示观测点」截断，不看未来数据。
  // 只在 p.auxiliary 存在时给出（完整版 mood_data.js 与首页用的 mood_summary.js 都带全量辅助序列）。
  function mccLevel(p){
    var aux=(p&&p.auxiliary)||[], h=(p&&p.history)||[], arr=[], last=null, i;
    // 以「当前显示的那个观测点」为准（首页用降采样 history，回放时未必等于回放日），
    // 保证净广度与摆动值取同一天，而不是一个用快照日、一个用回放日。
    var asOf=h.length?h[h.length-1].date:"";
    for(i=0;i<aux.length;i++){
      var d=aux[i].date, v=Number(aux[i].net_pct);
      if(asOf && d>asOf) break;
      if(!isFinite(v)) continue;
      arr.push(v); last=v;
    }
    if(last==null || arr.length<20) return null;
    var c=0; for(i=0;i<arr.length;i++){ if(arr[i]<=last) c++; }
    return {value:last,pct:c/arr.length*100,date:asOf};
  }
  function stateCls(st){ return st==="积极"?"s1":(st==="谨慎"?"s3":"s2"); }
  // 各指标数据源发布节奏不同，标注真实末日；低频源用更宽的阈值，避免把「月频尚未发布」误报成故障
  function staleTag(p, freq){
    if(!p || !p.history || !p.history.length) return "";
    var last = p.history[p.history.length-1].date;
    var base = D.data_date || last;
    var lag = Math.round((new Date(base+"T00:00:00") - new Date(last+"T00:00:00"))/86400000);
    var lim = freq==="monthly"?45:(freq==="weekly"?14:3);
    if(lag > lim){
      return '<span class="ptag" style="background:var(--cau-bg);color:var(--cau);margin-left:6px" title="'+(freq?"低频数据源":"该数据源发布较慢")+'，末日 '+esc(last)+'">数据至 '+esc(last)+' · 滞后'+lag+'天</span>';
    }
    return '<span style="color:var(--text-3);font-size:11px;margin-left:6px">数据至 '+esc(last)+'</span>';
  }


  // 扩展观察卡片统一渲染（结构观察 / 顶底信号共用），新增指标只需在 signal_order 或 macro_order 登记
  function extraCardHtml(k, p, group, tag, badge){
    if(!p) return "";
    var h = "";
    h += '<div class="panel" data-panel="'+esc(k)+'" style="border-style:dashed" data-toc="'+escAttr(p.name)+'" data-toc-group="'+esc(group)+'" id="toc_'+k+'">';
    var freqTag = p.freq ? '<span class="ptag" style="margin-left:6px">'+(p.freq==="monthly"?"月频":(p.freq==="weekly"?"周频":esc(p.freq)))+'</span>' : '';
    h += '<div class="panel-hd"><div><div class="panel-name">'+esc(p.name)+'</div><div class="panel-tags"><span class="ptag exact">公开自算</span><span class="ptag proxy" style="margin-left:6px">'+esc(tag)+'</span>'+freqTag+staleTag(p,p.freq)+scaleBadge(k)+moodRoleBadge(p)+researchBadge(p.key,p)+'</div></div>';
    h += '<span class="pstate" data-cell="badge" style="background:var(--bg-soft);color:var(--text-2)">'+esc(badge||group)+'</span></div>';
    h += '<div class="panel-body"><div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(p.value,2)+'</span><span class="u">'+esc(p.unit||"")+'</span></div>';
    // 麦克莱伦的 score_hint 在数据端写的是「短期买盘越强」，容易被读成当日涨跌家数；
    // 前端统一改成「动能」措辞（Python 端下次重建也会同步为新文案）。
    var scoreHint = (k==="mcclellan") ? "（越高=短期动能越强；不是当日涨跌家数）" : (p.score_hint||"");
    h += '<div class="score-line">'+esc(p.score_label||"历史分位")+' <b style="color:var(--ink)" data-cell="score">'+moodFmt(p.pct_all,0)+'</b> / 100'+esc(scoreHint)+'</div></div>';
    h += '<div class="panel-pcts">';
    [["近3年",p.pct_3y],["近5年",p.pct_5y],["近10年",p.pct_10y],["全历史",p.pct_all]].forEach(function(it,n){
      h += '<div class="ppct" title="'+PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
    });
    h += '</div></div>';
    h += '<div class="pchart" id="pc_'+k+'"'+(k==="margin_index"?' style="height:300px"':'')+'></div>';
    if(k==="margin_index"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">上图：<b style="color:#d98a2b">平均维持担保比例(左,%)</b> 与 <b style="color:#4a90d9">上证综指(右,点)</b>；维保低于 240% 的时段指数线段<b style="color:#d94a3d">标红</b>，虚线为 240% 警戒线；下图：<b>安全垫缺口</b> = 近 3 年滚动中枢 − 当前担保比例(pp)，0 轴以上=安全垫偏薄/强平压力区，历史底部多在此出现峰值。<b>两图联动</b>：滚轮缩放或拖动任一图的滑块，另一图同步到同一时间窗口，鼠标悬停也共用同一根竖向准星。</div>';
      h += '<div class="pchart" id="pc_margin_index_sub" style="height:170px;margin-top:2px"></div>';
    }
    if(k==="holder_change"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">月频序列默认显示 <b>2015-12 以来全历史</b>（不套用其他卡片的「最近两年」默认窗口）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。辅助线为滚动 12 月增持/减持总额。</div>';
    }
    if(k==="mcclellan"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认只显示<b>最近两年</b>（摆动值是快慢 EMA 之差、量纲小，展开全历史会把当前波动压平）；<b>左轴＝摆动值（动能）</b>，<b style="color:#d98a2b">右轴＝当日净广度（宽度水平）</b>，两条线量级不同、请各看各轴，<b>交点没有含义</b>。顶部「查看区间」可切到 3/5/10 年或全部。</div>';
    } else if(k==="arms"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认只显示<b>最近两年</b>（TRIN 历史极值会被长周期压平，聚焦近两年更易读当前量能分配）；顶部「查看区间」可切到 3/5/10 年或全部，图上滚轮/滑块可继续缩放细节。</div>';
    } else if(isAllHistoryKey(k) && k!=="holder_change"){
      h += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认显示<b>全历史</b>（'+(ALL_HISTORY_HINT[k] || "便于看完整周期")+'）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。</div>';
    }
    h += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+interpretation(k,p)+'</div>';
    if(p.aux_text) h += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px">'+esc(p.aux_text)+'</div>';
    h += detailBox(k,p,"详细解读 · "+p.name);
    h += '<div class="panel-desc">'+esc(p.desc||"")+'</div>';
    h += '<div class="panel-src">数据源：'+esc(p.source||"")+'</div>';
    h += '</div>';
    return h;
  }

  // 顶底共振信号板：多维度共振度 + 维度明细 + 前瞻收益胜率回测
  function turningHtml(T){
    if(!T || !T.current) return "";
    var c=T.current, th=T.thresholds||{}, lv=c.level||"mid";
    var hits=(T.dims||[]).filter(function(x){return x.is_bottom;}).length;
    var h="";
    h += '<div class="card" data-toc="顶底共振信号板" data-toc-group="顶底信号" id="toc_turning">';
    h += '<div class="sec-head"><span class="sec-title">顶底共振信号板</span><span class="sig-state '+esc(lv)+'">'+esc(c.state)+'</span></div>';
    h += '<div style="color:var(--text-3);font-size:11.5px;line-height:1.7">把 '+c.n_dims+' 个不同来源的序列统一成 fear 分位（0=极热/顶部，100=极冷/底部），统计处于极值的维度占比；再用「趋势确认」（顺势）与「底部反转确认」（回撤中止跌日）两套独立条件判断是否转向。数据截至 '+esc(T.data_date||"")+'。</div>';
    var tf = turningFresh(T);
    h += '<div style="font-size:11px;color:'+(tf.stale?'var(--cau)':'var(--text-3)')+';margin:1px 0 8px">数据至 '+esc(T.data_date||"—")+' · 滞后 '+tf.lag+' 个交易日'+(tf.stale?' · <b>≥5 日：底部时点信号显著变弱</b>':'')+'</div>';
    h += '<div class="sig-kpis">';
    h += '<div class="sig-kpi"><div class="k">底部共振度</div><div class="v" style="color:var(--pos)">'+moodFmt(c.bottom_score,1)+'</div><div class="s">'+hits+' / '+c.n_valid+' 个有效维度触发极值 · 触发线 '+moodFmt(th.trigger,0)+'</div></div>';
    h += '<div class="sig-kpi"><div class="k">顶部共振度</div><div class="v" style="color:var(--cau)">'+moodFmt(c.top_score,1)+'</div><div class="s">维度 fear ≤ '+moodFmt(th.top_pct,0)+' 的占比 · 触发线 '+moodFmt(th.trigger,0)+'</div></div>';
    h += '<div class="sig-kpi"><div class="k">趋势确认</div><div class="v" style="color:var(--neu)">'+moodFmt(c.confirm,0)+' <span style="font-size:15px;color:var(--text-3)">/ 3</span></div><div class="s">指数20日动量转正 / 200日宽度5日回升 / NH-NL 5日回升 · <b>顺势，偏顶部</b></div></div>';
    h += '<div class="sig-kpi"><div class="k">底部确认</div><div class="v" style="color:var(--neu)">'+moodFmt(c.bottom_confirm,0)+' <span style="font-size:15px;color:var(--text-3)">/ 3</span></div><div class="s">回撤≥8% / 昨20日新低今收涨 / 缩量 · 反转核心 '+((c.bc_core===true)?'<b style="color:var(--pos)">已成立</b>':'未成立')+'</div></div>';
    h += '</div>';
    h += '<div class="panel-interp"><b>当前判断：</b>'+esc(c.state)+'。';
    if(c.level==="bottom"){
      h += '底部共振度已达 '+moodFmt(c.bottom_score,1)+'，说明「赔率」处在历史有利位置；趋势确认 '+moodFmt(c.confirm,0)+'/3、底部确认 '+moodFmt(c.bottom_confirm,0)+'/3。';
      if(c.bc_core===true){
        h += '<b>底部反转核心已成立</b>（回撤≥8% + 昨日创20日新低且今日收涨）：历史同组 20 日内出现精确底 45.8%（基准 31.3%）、区间底 58.3%（基准 29.8%），但它不保证不再破位，属于<b>左侧反转候选</b>，不是右侧买点。';
      }else{
        h += '底部反转核心尚未成立（需回撤≥8% 且昨日创20日新低、今日收涨）；趋势确认只说明价格/宽度在顺势修复，<b>不等于底部确认</b>。';
      }
    }
    else if(c.level==="top") h += '多维指标同时偏热，需关注结构风险与拥挤度变化。';
    else h += '各维度未形成一致极值，处于常态区间。';
    if(c.divergence_bottom) h += ' <span class="sig-flag">底部动能背离</span>指数创60日新低但宽度未同步创新低，抛压有衰竭迹象。';
    if(c.divergence_top) h += ' <span class="sig-flag top">顶部动能背离</span>指数创60日新高但宽度未同步创新高。';
    h += '</div>';
    var revs = (T.triggers||[]).filter(function(x){ return x.confirm_type==="底部反转"; });
    if(revs.length){
      var rv = revs[0];
      h += '<div style="font-size:11.5px;color:var(--text-2);margin-top:7px">最近底部反转触发：<b>'+esc(rv.date)+'</b>（底部共振 '+moodFmt(rv.bottom_score,1)+'，底部确认 '+rv.confirm+'/3）；此后 20 日 '+(rv.ret20==null?'<span style="color:var(--text-3)">未到期</span>':moodFmt(rv.ret20,2)+'%')+'。</div>';
    }
    h += '<div class="sig-chart" id="turningChart"></div>';
    h += '<div style="color:var(--text-3);font-size:11px;margin-top:2px">橙实线=底部共振度，蓝虚线=顶部共振度；灰色虚线为 '+moodFmt(th.trigger,0)+' 触发线。拖拽/滚轮可缩放。</div>';

    h += '<div class="sig-sub">维度明细（fear 分位：越高越接近底部）</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>维度</th><th>当前值</th><th>原始分位</th><th>fear</th><th>近5日</th><th>判定</th><th>数据末日</th></tr></thead><tbody>';
    (T.dims||[]).forEach(function(d){
      var cls=d.is_bottom?" class=\"hit\"":(d.is_top?" class=\"hit-top\"":"");
      var judge=d.masked?(d.masked_label||'已剔除·单边日'):(d.is_bottom?'底部极值':(d.is_top?'顶部极值':'中性'));
      h += '<tr'+cls+'><td>'+esc(d.name)+'</td><td>'+(d.value==null?"—":moodFmt(d.value,2)+esc(d.unit||""))+'</td><td>'+(d.pct==null?"—":moodFmt(d.pct,1))+'</td><td><b>'+(d.fear==null?"—":moodFmt(d.fear,1))+'</b></td><td>'+esc(d.trend||"—")+'</td><td class="'+(d.is_bottom?"dim-hit":(d.is_top?"dim-top":""))+'">'+judge+'</td><td>'+esc(d.last_date||"—")+'</td></tr>';
    });
    h += '</tbody></table></div>';

    h += '<div class="sig-sub">历史胜率回测（沪深300 前瞻收益，触发日按 '+moodFmt(th.gap,0)+' 交易日去重）</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>分组</th><th>样本数</th><th>20日胜率</th><th>20日均值</th><th>20日中位</th><th>60日胜率</th><th>60日均值</th></tr></thead><tbody>';
    (T.backtest||[]).forEach(function(b){
      h += '<tr><td>'+esc(b.label)+'</td><td>'+b.n+'</td><td>'+(b.win20==null?"—":moodFmt(b.win20,1)+"%")+'</td><td>'+(b.avg20==null?"—":moodFmt(b.avg20,2)+"%")+'</td><td>'+(b.med20==null?"—":moodFmt(b.med20,2)+"%")+'</td><td>'+(b.win60==null?"—":moodFmt(b.win60,1)+"%")+'</td><td>'+(b.avg60==null?"—":moodFmt(b.avg60,2)+"%")+'</td></tr>';
    });
    h += '</tbody></table></div>';
    var bt={}; (T.backtest||[]).forEach(function(b){ bt[b.key]=b; });
    function btTxt(key,n){ var b=bt[key]; return b ? (moodFmt(b["win"+n],1)+'% / '+moodFmt(b["avg"+n],2)+'%') : "—"; }
    h += '<div class="panel-interp" style="border-left-color:var(--neu)"><b>回测怎么读：</b>「底部极值未确认」组 60 日胜率/均值 '+btTxt("bottom_extreme",60)+'，高于基准，说明极值本身提供赔率；新「底部反转确认」（回撤≥8% + 昨日20日新低今收涨）20 日 '+btTxt("bottom_reversal",20)+'、60 日 '+btTxt("bottom_reversal",60)+'，优于基准但不及单纯极值组；旧「趋势确认」20 日 '+btTxt("bottom_confirm",20)+'、60 日 '+btTxt("bottom_confirm",60)+'，没有稳定超额——它是顺势/顶部确认，等它转正确认时最左侧修复段往往已过。顶部警戒样本很少，20 日仍常上涨（趋势惯性），60 日才转弱，说明顶部钝化比底部更常见。</div>';

    h += '<div class="sig-sub">最近触发日</div><div class="sig-tbl-wrap"><table class="sig-table"><thead><tr><th>日期</th><th>类型</th><th>底部共振</th><th>确认</th><th>此后20日</th><th>此后60日</th></tr></thead><tbody>';
    (T.triggers||[]).forEach(function(x){
      var f=function(v){ return v==null?'<span style="color:var(--text-3)">未到期</span>':(v>=0?'<span style="color:var(--cau)">+'+moodFmt(v,2)+'%</span>':'<span style="color:var(--pos)">'+moodFmt(v,2)+'%</span>'); };
      h += '<tr><td>'+esc(x.date)+'</td><td>'+esc(x.kind)+'</td><td>'+moodFmt(x.bottom_score,1)+'</td><td>'+x.confirm+'/3'+(x.confirm_type==='底部反转'?'<span style="font-size:10px;color:var(--pos)"> 反转</span>':'')+'</td><td>'+f(x.ret20)+'</td><td>'+f(x.ret60)+'</td></tr>';
    });
    h += '</tbody></table></div>';
    h += '<div class="note" style="margin-top:16px"><b>方法与局限：</b>'+esc(T.disclaimer||"")+' '+moodFmt(c.n_dims,0)+' 个维度为 ERP、破净率、200日宽度、NH-NL、换手率、PCR、两融增速、全A PB、股基3年年化、BIAS20、RSI14、阿姆氏 TRIN10、麦克莱伦摆动值（后两者由 build_arms.py 产出，缺失时自动跳过）；分位为全历史 expanding(min_periods='+moodFmt(th.min_hist,0)+')，月频数据最多前向填充45个交易日。需注意：低利率环境下 ERP 抬升可能来自债券收益率下行而非股票便宜；共振板 2026-11-20 由 11 维扩到 13 维，历史共振度与回测已重算，勿与此前数值直接比较。极端单边日（上涨家数占比 &lt;20% 或 &gt;80%）TRIN 会因家数比失真而机械偏低或偏高，该情形下的 TRIN 维度已剔除'+(T.masked_reason?'（当前：'+esc(T.masked_reason)+'）':'')+'，当前'+( (T.masked_dims||[]).length ? '剔除：'+esc((T.masked_dims||[]).join('、')) : '无剔除维度')+'；共振板分位统一用 2015 年起日历与 min_periods=250，与单卡全历史分位略有差异属口径不同。{@arms_sentence}，勿把 TRIN 高位一律读作「超卖底部」。</div>';
    h += '</div>';
    return h;
  }

  // ---------------- 解读有效性后视回测 ----------------
  // 验证对象不是某条文案，而是整个体系的方向假设：情绪分低(悲观)之后应涨、
  // 高(亢奋)之后应跌。分档用每个历史日的 PIT 情绪分，无未来函数；收益用沪深300。
  function bucketReturns(h, valFn, lo, hi){
    var a20=[],a60=[],last=-1e9;
    for(var i=0;i<h.length;i++){
      var s=valFn(h[i]);
      if(s==null || !isFinite(s) || !(s>=lo && s<hi) || h[i].date<HS.dates[0]) continue;
      var ix=hsIdx(h[i].date);
      if(ix<0 || ix+60>=HS.n || ix-last<20) continue;
      a20.push((HS.vals[ix+20]/HS.vals[ix]-1)*100);
      a60.push((HS.vals[ix+60]/HS.vals[ix]-1)*100);
      last=ix;
    }
    return {r20:rstat(a20),r60:rstat(a60)};
  }
  function btVerdict(low,high){
    if(low.r60.n<8 || high.r60.n<8) return {t:"样本不足",c:"bt-flat",sp:NaN};
    // 用「悲观组 − 亢奋组」价差判定，比各自与基准比较更稳健：不受市场整体
    // 涨跌、样本期落在牛市还是熊市影响，直接检验方向本身是否成立。
    var sp=low.r60.avg-high.r60.avg;
    if(sp>1) return {t:"符合预期",c:"bt-good",sp:sp};
    if(sp>0.5) return {t:"弱符合",c:"",sp:sp};
    if(sp<-1) return {t:"方向相反",c:"bt-bad",sp:sp};
    if(sp<-0.5) return {t:"弱相反",c:"",sp:sp};
    return {t:"不显著",c:"bt-flat",sp:sp};
  }
  function backtestHtml(){
    if(!HS.n || !HS_BASE) return "";
    var rows=[], cnt={"符合预期":0,"弱符合":0,"不显著":0,"弱相反":0,"方向相反":0,"样本不足":0};
    function metricFn(p){ var rev=p.reverse===true; return function(q){ return q.pct==null?null:(rev?100-q.pct:q.pct); }; }
    function run(name,h,valFn,grp){
      if(!h || !h.length) return;
      var low=bucketReturns(h,valFn,0,35), high=bucketReturns(h,valFn,65,101);
      var v=btVerdict(low,high);
      cnt[v.t]=(cnt[v.t]||0)+1;
      rows.push({name:name,grp:grp,low:low,high:high,v:v});
    }
    order.forEach(function(k){ if(panels[k]) run(panels[k].name,panels[k].history,metricFn(panels[k]),"分项"); });
    var mp=D.macro_panels||{}, mo=D.macro_order||Object.keys(mp);
    mo.forEach(function(k){ if(mp[k]) run(mp[k].name,mp[k].history,metricFn(mp[k]),"结构"); });
    var sp=D.signal_panels||{}, so=D.signal_order||Object.keys(sp);
    so.forEach(function(k){ if(sp[k]) run(sp[k].name,sp[k].history,metricFn(sp[k]),"顶底"); });
    if(D.crowding_panel) run(D.crowding_panel.name,D.crowding_panel.history,metricFn(D.crowding_panel),"拥挤度");
    if(D.composite && D.composite.history) run("综合情绪分",D.composite.history,function(q){return Number(q.score);},"总览");
    var b20=HS_BASE.r20, b60=HS_BASE.r60;
    var h='<div class="card" data-toc="解读有效性后视回测" data-toc-group="说明" id="toc_backtest">';
    h+='<div class="sec-head"><span class="sec-title">解读有效性后视回测 · 这个体系的方向到底准不准</span><span style="color:var(--text-3);font-size:12px">本页实时计算 · 数据截至 '+esc(D.data_date||"")+'</span></div>';
    h+='<div style="color:var(--text-2);font-size:12px;line-height:1.8">把每个指标历史上每一天的<b>当日情绪分</b>（由该日 expanding 分位得到，反向指标已翻转，<b>不含未来数据</b>）分成「悲观 &lt;35」与「亢奋 &gt;65」两组，按至少间隔 20 交易日去重、要求完整 60 日前瞻，统计此后 20 / 60 个交易日的沪深300收益。若解读体系的方向成立，<b>悲观组之后的收益应系统性高于亢奋组</b>。判定用「悲观组 − 亢奋组」60 日均收益<b>价差</b>：&gt;1pp 符合预期、0.5~1pp 弱符合、±0.5pp 内不显著、&lt;−0.5pp 弱相反、&lt;−1pp 方向相反。价差不受市场整体涨跌影响，比单独看绝对正负可靠；表中仍列出全历史基准供对照。</div>';
    h+='<div style="display:flex;flex-wrap:wrap;gap:7px;margin:11px 0 4px">';
    Object.keys(cnt).forEach(function(k){
      var col=(k==="符合预期"||k==="弱符合")?"var(--pos)":((k==="方向相反"||k==="弱相反")?"var(--cau)":"var(--text-3)");
      h+='<span style="border:1px solid var(--line);background:var(--bg-soft);border-radius:6px;padding:4px 9px;font-size:11.5px;color:var(--text-2)">'+esc(k)+' <b style="color:'+col+'">'+cnt[k]+'</b> 项</span>';
    });
    h+='<span style="border:1px solid var(--line);background:var(--bg-soft);border-radius:6px;padding:4px 9px;font-size:11.5px;color:var(--text-2)">共 <b>'+rows.length+'</b> 项 · 基准 '+b60.n+' 个样本 / 60日均 '+retHtml(b60.avg)+' / 胜率 '+moodFmt(b60.win,1)+'%</span></div>';
    h+='<div class="bt-scroll"><table class="backtest-tbl"><thead><tr><th>指标</th><th>类</th><th>悲观组 n</th><th>20日均</th><th>60日均</th><th>60日胜率</th><th>亢奋组 n</th><th>20日均</th><th>60日均</th><th>60日胜率</th><th>价差(60日)</th><th>方向判定</th></tr></thead><tbody>';
    rows.forEach(function(r){
      var L=r.low, H=r.high, dash='<span style="color:var(--text-3)">—</span>';
      function cell(st){ return st.n<1?dash:retHtml(st.avg); }
      h+='<tr><td>'+esc(r.name)+'</td><td style="color:var(--text-3)">'+esc(r.grp)+'</td>'+
        '<td>'+(L.r60.n||dash)+'</td><td>'+cell(L.r20)+'</td><td>'+cell(L.r60)+'</td><td>'+(L.r60.n?moodFmt(L.r60.win,1)+'%':dash)+'</td>'+
        '<td>'+(H.r60.n||dash)+'</td><td>'+cell(H.r20)+'</td><td>'+cell(H.r60)+'</td><td>'+(H.r60.n?moodFmt(H.r60.win,1)+'%':dash)+'</td>'+
        '<td>'+(isFinite(r.v.sp)?retHtml(r.v.sp):dash)+'</td><td class="'+r.v.c+'">'+esc(r.v.t)+'</td></tr>';
    });
    h+='<tr class="total"><td>全历史基准（每 20 交易日取样）</td><td>—</td><td>'+b60.n+'</td><td>'+retHtml(b20.avg)+'</td><td>'+retHtml(b60.avg)+'</td><td>'+moodFmt(b60.win,1)+'%</td><td colspan="6" style="text-align:left;color:var(--text-3);font-weight:400">价差 = 悲观组 60 日均 − 亢奋组 60 日均；任一组样本 &lt;8 记为样本不足</td></tr>';
    h+='</tbody></table></div>';
    h+='<div class="note" style="margin-top:12px"><b>怎么读 / 使用边界：</b>若不少指标落在「弱相反 / 方向相反」，通常不是计算错误，而是 A 股在中短期存在<b>动量/趋势延续</b>：情绪亢奋常出现在上涨中段而非末端，情绪悲观也常延续数月，均值回归未必在 60 个交易日内兑现——这正是后视镜要揭示的「解读适用边界」。对方向相反的指标，可用上方<b>历史回放</b>跳到它的极端日，看当天解读说了什么、之后指数实际怎么走，逐日核对而非只看汇总。<br>这是<b>方向一致性检验，不是策略回测</b>：① 分组阈值为本页设定、未经样本外检验；② 同一指标的相邻观测高度自相关，虽按 20 交易日去重，收益窗口仍重叠，显著性被高估；③ 未计交易成本、滑点与分红，宏观环境跨期不同；④ 分位为 expanding 口径，早期样本短、判定不稳定；⑤ 指标与指数收益之间并无因果关系，不能据「符合预期」直接推出可交易信号；⑥ 本表是<b>事后视角</b>（用全历史检验），而历史回放是<b>当日视角</b>（只用当时可得数据），两者互补但不可混为一谈；⑦ 数字随每次数据更新自动重算，无需 AI 参与；⑧ 本表固定为<b>事后全历史视角</b>，不随上方「历史回放」切换——回放是当日视角（只用当时可得数据），两者互补但不能混用。</div>';
    h+='</div>';
    return h;
  }


  // 展示标准 v1：只给粗粒度尺度，不给精确带宽（R2 已证明精确带不可移植）
  function scaleBadge(k){
    var H = window.HORIZON_PROFILE; if(!H || !H[k]) return "";
    var s = H[k], t, c, tip;
    if(s.regime === "状态依赖（方向反转）"){
      t = "尺度·状态依赖"; c = "proxy";
      tip = "高/低波动、均线上/下四种状态下 IC 方向相反：牛市偏动量、熊市偏反转，不能当单一方向信号";
    } else if(s.verdict === "可用尺度"){
      t = "尺度·长端" + (s.onset ? ("（起效 " + s.onset + " 日）") : ""); c = "exact";
      tip = "长端有效；微观与短周期已检验，无预测力";
    } else if(s.verdict === "待验证"){
      t = "尺度·长端（待验证）"; c = "proxy";
      tip = "剖面形状成立但未过严格显著，只能当假设";
    } else if(s.verdict === "效应可见·统计不可证"){
      t = "尺度·长端（弱证据）"; c = "proxy";
      tip = "|IC| 大，但循环平移零分布同样宽：慢变量与趋势共线，单市场无法区分";
    } else {
      t = "尺度·不明确"; c = "proxy";
      tip = "换任何周期都没有稳定结构";
    }
    return '<span class="ptag '+c+'" title="'+escAttr(tip)+'" style="margin-left:6px;cursor:help">'+esc(t)+'</span>';
  }

  // 2026-11-29 研究角色徽章：A=较稳锚，B=候选/位置，C=状态依赖/机械/弱，D=观察项/未入审计
  function moodRoleBadge(p){
    var r = p && p.research_role; if(!r) return "";
    var cls = r.level==="A" ? "exact" : (r.level==="B" ? "proxy" : "");
    var sty = r.level==="D"
      ? 'margin-left:6px;background:var(--bg-soft);color:var(--text-3);cursor:help'
      : (r.level==="C"
        ? 'margin-left:6px;background:var(--bg-soft);color:var(--text-2);cursor:help'
        : 'margin-left:6px;cursor:help');
    return '<span class="ptag '+cls+'" title="'+escAttr(r.note||"")+'" style="'+sty+'">'+esc(r.role)+'</span>';
  }

  // 2026-12-09 研究校验：只回答「这张卡的 70/30 赔率读法能不能检验、结论是什么」，
  // 不是方向信号；数据来自 data/research_cards.js，缺失时静默降级。
  function researchInfo(key){
    var R = window.RESEARCH_CARDS; if(!R || !key) return null;
    var aliases = R.aliases || {};
    return (R.by_key || {})[aliases[key] || key] || null;
  }
  function researchCell(cells){
    if(!cells) return null;
    return cells["20"] || cells[Object.keys(cells)[0]] || null;
  }
  function researchStateText(s, full){
    if(s==="verified") return "已验证";
    if(s==="weak") return full ? "先验方向（未达显著）" : "先验";
    if(s==="null") return full ? "无显著证据" : "无显著";
    if(s==="n/a") return "不适用";
    return "样本不足";
  }
  function researchBadge(key,p){
    if(p && p.__asOf) return "";
    var r = researchInfo(key); if(!r) return "";
    var o = r.odds || {}, c = researchCell(o.cells), label, tip;
    var meta = window.RESEARCH_CARDS.meta || {};
    var asOf = meta.as_of || "—";
    var age = window.researchAgeDays ? window.researchAgeDays(meta.as_of) : null;
    var stale = window.researchIsStale ? window.researchIsStale(meta.as_of) : false;
    var staleTxt = stale && age !== null ? "；研究审计已 " + age + " 天未更新" : "";
    if(c){
      label = "赔率" + researchStateText(c.state);
      tip = "研究引擎 " + (c.h||20) + " 日赔率检验：" + label +
            (c.reason ? "（"+c.reason+"）" : "") +
            "；20 日 MDE " + (r.mde_pp==null ? "—" : moodFmt(r.mde_pp,1)+"pp") +
            "，尾部平衡 " + (r.balance==null ? "—" : moodFmt(r.balance,2)) +
            "；审计日 " + (o.as_of||asOf) + staleTxt;
    } else {
      label = r.status==="testable" ? "可检验" : (r.status==="unbalanced" ? "尾部失衡" : "功效不足");
      tip = "研究引擎可验证性：" + label + "；n_eff " +
            (r.n_eff==null ? "—" : moodFmt(r.n_eff,1)) + "，20 日 MDE " +
            (r.mde_pp==null ? "—" : moodFmt(r.mde_pp,1)+"pp") + "，尾部平衡 " +
            (r.balance==null ? "—" : moodFmt(r.balance,2)) + "；审计日 " + asOf + staleTxt;
    }
    if(stale) label = "过期·" + label;
    var sty = "margin-left:6px;cursor:help;" + (stale
      ? "background:var(--bg-soft);color:var(--text-3);border:1px dashed var(--text-3)"
      : "background:var(--bg-soft);color:var(--text-2)");
    var span = '<span class="ptag" title="'+escAttr(tip)+'" style="'+sty+'">校验·'+esc(label)+'</span>';
    var href = r.odds
      ? "review.html?k="+encodeURIComponent(r.key)+"#audit"
      : "review.html#audit";
    return '<a href="'+href+'" style="text-decoration:none;cursor:pointer" title="点击到复盘研究审计">'+span+'</a>';
  }
  function researchSection(key,p){
    if(p && p.__asOf) return "";
    var r = researchInfo(key); if(!r) return "";
    var meta = window.RESEARCH_CARDS.meta || {};
    var st = r.status==="testable" ? "可检验" : (r.status==="unbalanced" ? "尾部失衡" : (r.status==="low_power" ? "功效不足" : "无数据"));
    var age = window.researchAgeDays ? window.researchAgeDays(meta.as_of) : null;
    var stale = window.researchIsStale ? window.researchIsStale(meta.as_of) : false;
    var parts = ["<b>可检验性：</b>"+st+"（尾部平衡 "+(r.balance==null?"—":moodFmt(r.balance,2))+
      "，n_eff "+(r.n_eff==null?"—":moodFmt(r.n_eff,1))+
      "，20 日 MDE "+(r.mde_pp==null?"—":moodFmt(r.mde_pp,1)+"pp")+"）"];
    if(stale) parts.unshift("<span class='warn'>研究审计已 " + age +
      " 天未更新（" + (meta.as_of||"—") + "），以下结论可能过期。</span>");
    var o = r.odds || {}, oc = researchCell(o.cells);
    if(oc){
      parts.push("<b>赔率五态：</b>20 日 "+researchStateText(oc.state, true)+
        "，effect "+(oc.effect_pp==null?"—":moodFmt(oc.effect_pp,2)+"pp")+
        "，q "+(oc.q==null?"—":moodFmt(oc.q,3))+
        (oc.reason?"（"+esc(oc.reason)+"）":""));
      var c60 = o.cells && o.cells["60"];
      if(c60) parts.push("60 日 "+researchStateText(c60.state, true)+
        "（effect "+(c60.effect_pp==null?"—":moodFmt(c60.effect_pp,2)+"pp")+"）");
    }
    var ic = r.ic || {}, ic20 = researchCell(ic.cells);
    if(ic20) parts.push("<b>20 日 IC：</b>"+(ic20.ic==null?"—":moodFmt(ic20.ic,3))+
      "（CI "+(ic20.ci&&ic20.ci[0]!=null?moodFmt(ic20.ci[0],3)+" ~ "+moodFmt(ic20.ci[1],3):"—")+
      "，q "+(ic20.q==null?"—":moodFmt(ic20.q,3))+"，不显著）");
    parts.push("<span class='warn'>未验证 ≠ 反向信号</span>：研究层截至 "+(meta.as_of||"—")+
      " 仍 0 verified；本条只说明这张卡的赔率读法可不可测，不构成方向建议。");
    return parts.join("；")+"。";
  }

  // 共振板数据时效：按沪深300交易日历数「T.data_date 之后还有几个交易日」
  function turningFresh(T){
    var last = T && T.data_date;
    if(!last) return {lag:0, stale:false};
    var cal = D.hs300_close || [], lag = 0;
    for(var i=0;i<cal.length;i++){ if(cal[i][0] > last) lag++; }
    return {lag:lag, stale:lag>=5};
  }

  function moodRender(){
    var html = "";
    html += '<div class="replay-banner" id="replayBanner" style="display:none">'+
      '<b class="rb-title">历史回放中</b>'+
      '<span class="rb-date" id="replayBannerDate">—</span>'+
      '<span class="rb-detail">的读数与解读 · 只用当日可得数据（point-in-time）· <span id="replayBannerMode">跟随鼠标</span></span>'+
      '<button id="replayCollapse" type="button" class="rb-collapse">收起</button>'+
      '<button id="replayExit" type="button">退出回放</button></div>';
    // 历史回放入口：置于最顶部，避免被综合分详细解读挤出首屏
    html += '<div data-toc="历史回放" data-toc-group="总览" id="toc_replay" style="margin-bottom:14px">'+
      '<div class="replay-toolbar" id="replayToolbar">'+
        '<div class="rt-label"><b>历史回放</b><span class="rt-sub">重现任意历史交易日的读数与解读（只用当时可得数据）</span></div>'+
        '<button class="rt-btn" id="replayBtn" type="button">开启回放</button>'+
        '<input type="date" id="replayDate" class="replay-date" min="2003-01-01" max="'+esc(D.data_date||"")+'" value="'+esc(D.data_date||"")+'">'+
        '<span class="rt-extra">'+
          '<button class="rt-mini" id="replayPrevBtn" type="button" title="上一个交易日（键盘 ←）">‹ 上一天</button>'+
          '<button class="rt-mini" id="replayLockBtn" type="button">锁定当前日期</button>'+
          '<button class="rt-mini" id="replayNextBtn" type="button" title="下一个交易日（键盘 →）">下一天 ›</button>'+
        '</span>'+
        '<span class="rt-hint" id="replayHint">开启后，把鼠标移到任意走势图上即可重现那一天的读数与解读</span>'+
      '</div></div>';
    // Hero 综合情绪分
    var comp = D.composite || {score:50,state:"中立",history:[]};
    var cs = Number(comp.score)||50;
    var cst = comp.state || (cs<=30?"积极":(cs>=70?"谨慎":"中立"));
    html += '<div class="card" data-toc="市场综合情绪分" data-toc-group="总览" id="toc_overview"><div class="hero">';
    html += '<div class="hero-left"><div style="color:var(--text-3);font-size:13px;margin-bottom:6px">市场综合情绪分 '+moodRoleBadge(D.composite)+researchBadge("composite",D.composite)+'</div>';
    html += '<div class="big-num" style="color:'+stateColor(cst)+'">'+moodFmt(cs,1)+'</div>';
    html += '<span class="badge" style="background:'+stateColor(cst)+'">'+esc(cst)+'</span>';
    var compDate=(D.composite&&D.composite.date)||D.data_date||"—";
    html += '<div class="date-line">综合分截至 '+compDate+
      ((D.data_date&&compDate!==D.data_date)?' · 面板数据至 '+D.data_date:'')+'</div></div>';
    html += '<div class="hero-mid"><div style="color:var(--text-2);font-size:13px;line-height:1.8">';
    html += '综合情绪分由 8 个指标的<b>情绪分位</b>加权平均得到。分数越低代表市场情绪越悲观（往往对应底部区域），越高代表越亢奋（往往对应顶部区域）。';
    html += '</div><div class="scale"><div class="pin" style="left:calc('+cs+'% - 1.5px)"></div></div>';
    html += '<div class="scale-labels"><span>0 极度悲观/冰点</span><span>50 中立</span><span>100 极度乐观/亢奋</span></div>';
    html += '<div style="margin-top:10px;color:var(--text-2);font-size:12px;line-height:1.75;background:var(--bg-soft);border-radius:8px;padding:8px 10px;border-left:3px solid var(--cau)">'+
      '<b>尺度定位：</b>这是 <b>1–2 年</b>的位置指标（60 日 IC≈0、500 日最强），<b>不能用于周级择时</b>；'
      + '历史检验显示<b>高波动期信号更强</b>（−0.76 vs −0.46）。微观（1–5 日）与短周期已检验：无预测力。</div>';
    html += '<div id="compV2Tip" style="margin-top:8px;font-size:11.5px;color:var(--text-2)"></div>';
    html += '<div style="margin-top:14px;color:var(--text-3);font-size:11.5px">共 '+order.length+' 个指标 · '+Object.keys(panels).length+' 个有效 · <span class="how" id="howBtn"><span class="q">?</span>查看计算口径</span></div>';
    html += '</div></div>' + compDetailHtml() + '</div>';
    // 每日可信度（L3 元评分）：独立渲染器 confidence_card.js 填充此占位
    html += '<div id="confidenceRoot"></div>';

    // 时间范围切换（作用于全部分项）
    html += '<div class="card range-card"><div class="range-row"><span class="range-label">查看区间</span><div class="ranges" id="rangeBtns">';
    RANGES.forEach(function(r){ html += '<button data-range="'+r[0]+'"'+(r[0]===range?' class="active"':'')+'>'+r[1]+'</button>'; });
    html += '</div><span class="range-hint">切换区间后，曲线支持鼠标拖拽平移、滚轮缩放细节</span><button class="detail-all-btn" id="detailAllBtn" type="button">收起全部详细解读</button></div>';
    html += '<div class="range-row" style="margin-top:9px;flex-wrap:wrap"><span class="range-label">历史回放</span>'+
      '<span class="range-hint">入口在<b>页面最顶部</b>的「历史回放」工具条（也可点左侧目录「总览 → 历史回放」跳转）；开启后把鼠标移到任意走势图即可重现当日读数与解读</span></div></div>';

    // 综合情绪分走势
    var cm = comp.meta || null;
    html += '<div class="card" data-toc="综合情绪分 · 历史走势" data-toc-group="总览" id="toc_comp"><div class="sec-head"><span class="sec-title">综合情绪分 · 历史走势</span><span style="color:var(--text-3);font-size:12px">默认全历史 · 鼠标拖拽平移 · 滚轮缩放 · 双击复位</span></div><div id="compChart" class="chart"></div>';
    if(cm && cm.note){
      html += '<div class="note" style="margin-top:10px"><b>历史口径说明：</b>'+esc(cm.note)+
              (cm.history_start ? ' 本图历史起于 <b>'+esc(cm.history_start)+'</b>' : '')+
              (cm.full_start ? '，全部 '+moodFmt(cm.n_metrics,0)+' 个指标齐备自 <b>'+esc(cm.full_start)+'</b> 起（此前为少指标口径）。' : '。')+
              ' 当前值始终为全部有效指标加权，不受历史口径影响。</div>';
    }
    html += '</div>';

    // 顶底信号与转折点栏目：结论前置，紧跟总览，先给赔率再看支撑证据
    // （共振板 + 7 张明细卡，均不计入综合分）
    var T = D.turning_panel;
    var sp = D.signal_panels || {}, so = D.signal_order || Object.keys(sp);
    if(T || so.length){
      html += '<div class="sec-head sec-a" style="margin-top:22px"><span class="sec-title">顶底信号与转折点</span><span style="color:var(--text-3);font-size:12px">结论前置 · 赔率而非时点 · 全部不计入综合情绪分</span></div>';
      html += turningHtml(T);
      if(so.length){
        html += '<div class="panel-grid">';
        so.forEach(function(k){ html += extraCardHtml(k, sp[k], "顶底信号", "顶底指标", "顶底信号"); });
        html += '</div>';
      }
    }

    // 8个指标卡片
    html += '<div class="sec-head sec-b" style="margin-top:24px"><span class="sec-title">分项指标</span><span style="color:var(--text-3);font-size:12px">大图为该指标原始值走势，可拖拽/缩放</span></div>';
    html += '<div class="panel-grid">';
    order.forEach(function(k){
      var p = panels[k];
      if(!p) return;
      var flag = flags[k] || "精确";
      var flagCls = (flag==="精确") ? "exact" : "proxy";
      html += '<div class="panel" data-panel="'+esc(k)+'" data-toc="'+escAttr(p.name)+'" data-toc-group="分项指标" id="toc_'+k+'">';
      html += '<div class="panel-hd"><div><div class="panel-name">'+esc(p.name)+'</div><div class="panel-tags"><span class="ptag '+flagCls+'">'+esc(flag)+'自算</span>'+staleTag(p)+scaleBadge(k)+moodRoleBadge(p)+researchBadge(p.key,p)+'</div></div>';
      html += '<span class="pstate '+stateCls(p.state)+'" data-cell="state">'+esc(p.state)+'</span></div>';
      html += '<div class="panel-body">';
      if(k==="pcr" && p.variants && Object.keys(p.variants).length>1){
        html += '<div class="pcr-tabs" id="pcrVariantTabs">';
        [["all","综合"],["hs300","沪深300"],["zz1000","中证1000"]].forEach(function(v){
          if(!p.variants[v[0]]) return;
          html += '<button type="button" data-pcr="'+v[0]+'" class="'+(v[0]===pcrActive?"active":"")+'">'+v[1]+'</button>';
        });
        html += '<span style="margin-left:auto;color:var(--text-3);font-size:11px;line-height:26px">仅切换展示口径 · 不改综合分</span></div>';
      }
      html += '<div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(p.value, p.unit==="个"?0:2)+'</span><span class="u">'+esc(p.unit||"")+'</span></div>';
      html += '<div class="score-line">情绪分 <b style="color:'+stateColor(p.state)+'" data-cell="score">'+moodFmt(p.score,1)+'</b> / 100</div></div>';
      html += '<div class="panel-pcts">';
      [["近3年",p.pct_3y],["近5年",p.pct_5y],["近10年",p.pct_10y],["全历史",p.pct_all]].forEach(function(it,n){
        html += '<div class="ppct" title="'+PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
      });
      html += '</div></div>';
      html += '<div class="pchart" id="pc_'+k+'"></div>';
      if(isAllHistoryKey(k) && k!=="below_net" && k!=="holder_change"){
        html += '<div style="color:var(--text-3);font-size:11px;margin:-10px 0 6px">本图默认显示<b>全历史</b>（'+(ALL_HISTORY_HINT[k] || "便于看完整周期")+'）；顶部「查看区间」仍可主动收窄，图上滚轮/滑块可继续缩放细节。</div>';
      }
      html += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+interpretation(k,p)+'</div>';
      // ERP 股债归因联动：低利率可能制造「便宜错觉」，直接挂在 rp 主卡上
      if(p.erp_warning){
        var wl = p.erp_warn_level==="warn";
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:'+(wl?'var(--cau)':'var(--pos)')+';margin-top:7px"><b>股债归因'+(wl?'预警':'复核')+'：</b>'+esc(p.erp_warning)+'</div>';
      }
      // 换手率：主图内叠加"上交所官方口径"虚线供对比
      if(k==="qschsl" && D.compare_panel){
        var cp=D.compare_panel;
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px"><b>口径对比与历史可比性：</b>图中<b>蓝虚线</b>为「上交所官方换手率」（2022起、全程同一口径不拼接），当前 <b>'+moodFmt(cp.value,2)+'%</b>；<b>红实线</b>为还原全市场量级的桥接口径。两者在 2024 年 9 月<b>同步跳升</b>（沪市官方 0.58%→1.55%），已核验为真实放量、非拼接错误。因此绝对换手率在不同「量能时代」间不宜直接比高低——请看<b>紫色点线「历史水位(分位)」（右轴 0–100）</b>：它是全历史 expanding 排名，尺度无关，2018 年 0.65%（水位 7）与 2026 年 1.41%（水位 72）可直接比较。鼠标悬停会出现十字线，横线即为该日历史水位。</div>';
      }
      html += detailBox(k,p,"详细解读 · "+p.name);
      html += '<div class="panel-desc"'+(k==="pcr"?' data-cell="desc"':'')+'>'+esc(p.desc||"")+'</div>';
      html += '<div class="panel-src"'+(k==="pcr"?' data-cell="source"':'')+'>数据源：'+esc(p.source||"")+'</div>';
      html += '</div>';
    });
    html += '</div>';

    // 交易拥挤度（独立情绪指标卡片，不计入综合分）
    var cd = D.crowding_panel;
    if(cd){
      html += '<div class="sec-head sec-c" style="margin-top:22px"><span class="sec-title">交易拥挤度</span><span style="color:var(--text-3);font-size:12px">市场微观结构观察 · 反向情绪指标 · 不计入综合情绪分</span></div>';
      html += '<div class="panel-grid">';
      html += '<div class="panel" data-panel="crowding" data-toc="'+escAttr(cd.name)+'" data-toc-group="交易拥挤度" id="toc_crowding">';
      html += '<div class="panel-hd"><div><div class="panel-name">'+esc(cd.name)+'</div><div class="panel-tags"><span class="ptag exact">精确自算</span><span class="ptag proxy" style="margin-left:6px">反向指标</span>'+moodRoleBadge(cd)+researchBadge(cd.key,cd)+'</div></div>';
      html += '<span class="pstate '+stateCls(cd.state)+'" data-cell="state">'+esc(cd.state)+'</span></div>';
      html += '<div class="panel-body"><div class="panel-val"><div class="v"><span data-cell="value">'+moodFmt(cd.value,2)+'</span><span class="u">'+esc(cd.unit||"")+'</span></div>';
      html += '<div class="score-line">情绪分 <b style="color:'+stateColor(cd.state)+'" data-cell="score">'+moodFmt(cd.score,1)+'</b> / 100（越高=越拥挤越需警惕）</div></div>';
      html += '<div class="panel-pcts">';
      [["近3年",cd.pct_3y],["近5年",cd.pct_5y],["近10年",cd.pct_10y],["全历史",cd.pct_all]].forEach(function(it,n){
        html += '<div class="ppct" title="'+PCT_TIP[n]+'"><div class="k">'+it[0]+'分位</div><div class="v" data-cell="p'+n+'">'+moodFmt(it[1],0)+'</div></div>';
      });
      html += '</div></div>';
      html += '<div class="pchart" id="pc_crowding" style="height:340px"></div>';
      html += '<div class="panel-interp" data-cell="interp"><b>数据解读：</b>'+interpretation("crowding",cd)+'</div>';
      // 辅助指标摘要
      if(cd.auxiliary && cd.auxiliary.length){
        var ax = cd.auxiliary[cd.auxiliary.length-1];
        html += '<div class="panel-interp" data-cell="aux" style="border-left-color:var(--text-3);margin-top:7px"><b>辅助指标：</b>图中<b>虚线</b>为 Top10% 个股成交额占比（当前 '+moodFmt(ax.top10,1)+'%）；当日 HHI 有效交易个股数约 <b>'+moodFmt(ax.eff_n,0)+'</b> 只（越少=成交越集中于少数个股）。HHI 与 Top10% 是全分布集中度视角，比单一 5% 切点更稳健。</div>';
      }
      html += detailBox("crowding",cd,"详细解读 · "+cd.name);
      html += '<div class="panel-desc">'+esc(cd.desc||"")+'</div>';
      html += '<div class="panel-src">数据源：'+esc(cd.source||"")+'</div>';
      html += '</div>';
      html += '</div>';
    }

    // 估值与宏观比较栏目（公开数据自算，非情绪指标，不进综合分）
    var mp = D.macro_panels || {};
    var mo = D.macro_order || Object.keys(mp);
    if(mo.length){
      html += '<div class="sec-head sec-d" style="margin-top:22px"><span class="sec-title">估值 · 杠杆 · 市场结构</span><span style="color:var(--text-3);font-size:12px">结构观察指标 · 含月频/周频源 · 均不计入综合情绪分</span></div>';
      html += '<div class="panel-grid">';
      mo.forEach(function(k){ html += extraCardHtml(k, mp[k], "结构观察", "结构指标", "市场结构"); });
      html += '</div>';
      // 大小盘 RSI 分化（L4 观察层，归入本段）
      html += '<div id="rsiRoot"></div>';
    }

    html += backtestHtml();
    html += '<div class="note" style="margin-top:12px" data-toc="研究结论与边界" data-toc-group="说明" id="toc_research"><b>研究结论与边界（2026-11-29）：</b>① <b>位置≠时点</b>：底部共振/破净率回答赔率，不回答时点；18 个日频因子没有一个能过 FDR 地预测「未来 60 日不破位且上涨」。② <b>趋势确认≠底部确认</b>：旧 confirm 在精确底的平均值 0.24、精确顶 2.44，已改称趋势确认；底部确认看「回撤≥8% + 昨日 20 日新低今收涨 + 缩量」。③ <b>顶部已饱和</b>：价格位置基准 topC AUC 0.73，RSI/宽度类接近上限，不再加同源顶部指标。④ <b>数据时效是第一阶风险</b>：5 日滞后使 D AUC 降 0.05~0.14，20 日滞后基本失效（0.45~0.48）；请以卡片「数据至」为准。详见 <a href="../reports/顶底状态标签审计-20261129.md" target="_blank" rel="noopener">顶底状态标签审计（Markdown，浏览器打开为纯文本）</a>。卡片徽章：绿=较稳锚，黄=候选/位置，灰=状态依赖/机械，浅灰=观察项/未入审计；<b>鼠标悬停看依据</b>。</div>';
    html += '<div class="note" style="margin-top:18px" data-toc="指标口径说明" data-toc-group="说明" id="toc_note1"><b>说明：</b>「精确自算」= 用公开数据按原站口径直接计算；「代理自算」= 原站依赖不可公开获取的主动基金全样本/全收益指数，此处用可公开获取的同类指数合理替代；「近似自算」= 口径接近但有简化（如以价格分位近似估值分位）。分位为全历史 expanding 口径，会随数据更新略有变化。本页面为透明复刻，非官方数值，仅供研究参考，不构成投资建议。</div>';
    html += '<div class="note" style="margin-top:12px" data-toc="注意事项" data-toc-group="说明" id="toc_note2"><b>注意事项：</b>① 各指标历史起点不同（新基金发行数据源仅回溯至 <b>2023-01</b>、PCR 2021 起、风险溢价 2010 起、换手率 2015 起、部分代理指标可回溯至 2000 年前），选择更长区间时起点晚的指标仅显示其已有数据；② 4 个代理/近似指标与原站口径存在差异，解读仅作方向参考，不宜当作精确择时信号；③ 情绪分越低代表越悲观（常对应底部区域）、越高代表越亢奋（常对应顶部区域），但极值可长期钝化，不等于立刻反转；④ 综合情绪分为 8 项加权平均，未做相关性去重，可能削弱单一极端指标的指示意义；⑤ 交易拥挤度、头部300ETF占比、两融增速、市场宽度、全A PB、破净率、新高新低差、上涨家数占比、RSI14、ERP股债归因、基金股票仓位、M1-M2剪刀差、回购规模、重要股东增减持、阿姆氏指标、宽度综合分、麦克莱伦摆动与共振信号板均为独立观察卡片，不计入综合分；市场宽度与拥挤度的股票池为当前在市A股、存在轻微幸存者偏差，收盘价为未复权口径，除权跳空对横截面统计影响有限；全A PB 为月频（约263个月点），与日频指标不同频，区间切换按数据点计；这些结构指标可作为风险参考但非择时信号；⑥ 顶底信号板的共振度是「多维度同时处于历史极值」的占比，只回答赔率不回答时点：极值可长期钝化，确认条件滞后、回测样本重叠且未计交易成本，阈值未经样本外检验；低利率环境下 ERP 抬升可能来自债券收益率下行而非股票便宜。所有信号仅供研究参考，不构成投资建议。⑦ ERP 股债归因把 rp 变动拆成股票端(1/PE)与债券端(国债收益率)：只有前者上行才代表股票真的变便宜，后者下行只是无风险利率更低；PE 为月频 ffill，股票端贡献呈阶梯状属正常。共振信号板 2026-11-20 由 11 维扩到 13 维（新增 TRIN10 与麦克莱伦摆动值），历史共振度与回测已同步重算，请勿与此前数值直接比较。⑧ 阿姆氏指标 TRIN 主口径为「近似成交量」：用成交额÷收盘价反推股数（实测误差 &lt;0.5%），另附成交额口径(Dollar TRIN)对照。TRIN=(涨家数/跌家数)÷(涨股总量/跌股总量)，代数上等价于「平均每只下跌股量 ÷ 平均每只上涨股量」，衡量的是量在涨跌两组间的分配、不是全市场抛压总量；家数比在极端单边日失去上界会造成两种镜像失真：普跌日（上涨家数占比低于 20%）TRIN 机械偏低，不等于买盘强劲；普涨日（高于 80%）TRIN 机械偏高，不等于恐慌抛售或「超卖底部」。{@arms_sentence}，务必结合上涨家数占比与指数位置一起读。⑨ 基金股票仓位是第三方净值回归的测算值（非季报披露真实持仓，起点 2017-12、周频）；M1-M2 为月频且央行 2024 年调整过 M1 统计范围，前后绝对值不可比；回购规模按方案起始月归档、计划金额未必全部实施且未经市值归一化，长期有规模膨胀趋势；重要股东增减持按<b>公告日</b>归档、金额为「变动股数 × 收盘价」估算且含协议划转与内部转让（会虚增增减持总额），当月为未完结月。这四项请以历史分位与方向为主，勿跨时代比绝对值。⑩ 综合情绪分历史按「当日已有数据的指标加权」还原到 2000 年代，早期参与指标少于 8 个（新基金发行 2023-01 才有数据），与当前 8 指标加权口径不完全可比，当前值不受影响；⑪ 共振信号板的 13 个维度统一对齐到 2015 年起交易日历、分位用 expanding(min_periods=250)，而各单卡用自身全历史、min_periods=20，因此<b>同一指标在两处分位略有差异属口径不同、并非计算错误</b>；⑫ 极端单边日（上涨家数占比低于 20% 或高于 80%）TRIN 会机械失真，该情形下 TRIN 维度已从共振板极值判定中剔除（维度明细标注具体原因），避免与阿姆氏卡片的警示自相矛盾。⑬ 每张卡片的「详细解读」中，<b>同类位置的历史表现</b>由 build_mood.py 注入的沪深300收盘价序列（2002 起交易日）计算：取原始值历史分位落在当前 ±7.5 区间内的历史观测日，按至少间隔 20 个交易日去重，要求有效样本 ≥8 个且具备完整 60 个交易日前瞻数据，再统计其后 20 / 60 交易日收益的均值、中位与上涨概率，并与「每 20 交易日取一个样本」的全历史基准对照；样本不足时本页直接不出统计量。这是<b>描述性统计而非预测</b>：样本区间重叠、未计交易成本与分红、宏观环境不同，分组依据为原始值分位（不区分指标方向），请勿把「同区间均值高于基准」直接读成看涨信号。另注意三套数字不可混用：<b>当前情绪分</b>是绝对水平（0=极悲观、100=极乐观），<b>近3/5/10年分位</b>是情绪分在各自窗口内的相对排名，<b>全历史分位</b>是原始值的 expanding 分位（反向指标方向与窗口分位相反），三者既不能直接相减，也不能横向比较；历史不足 10 年的指标，其 5/10 年窗口覆盖同一段样本，不构成时代对照。详细解读默认全部展开，可用顶部按钮一键收起。⑭ 新增<b>历史回放</b>：开启后把鼠标移到任意走势图（或用日期框）即可重现该日的读数与解读，全部按 point-in-time 重算——原始值分位、近 3/5/10 年窗口分位、近期变化、历史区间与前瞻统计只用该日及之前的数据，前瞻样本还要求「样本日+60 交易日 ≤ 回放日」，无未来函数；数据源起点晚于回放日的卡片明确标注「当日无数据」，不会静默显示当前值。注意判读逻辑/联动/使用边界是<b>现行规则</b>，重现的是「用今天的规则套当日数据」，而非「当天页面真实写过什么」，这样后视验证才不会用到事后修订过的规则。回放默认跟随鼠标，<b>单击走势图任意位置即可锁定该日</b>（锁定后移动鼠标不会再切换日期，点别处可换日），也可用工具条的「上一天 / 下一天」或键盘 ← → 按交易日逐日切换、用日期框跳转（选完自动锁定）；顶部状态条为<b>不透明浮层</b>，点「收起」可缩成右上小角标以免遮挡内容，Esc 退出回放。⑮ 新增<b>解读有效性后视回测</b>：按每个历史日的 PIT 情绪分分「悲观&lt;35 / 亢奋&gt;65」两组，统计其后 20/60 交易日沪深300收益，用「悲观组−亢奋组」60 日均<b>价差</b>判定方向（&gt;1pp 符合预期、&lt;−1pp 方向相反、任一组样本 &lt;8 记样本不足）。这是方向一致性检验而非策略回测：样本重叠、阈值为设定值、未做样本外检验、未计成本，且 A 股中短期动量可能使不少指标呈「方向相反」——那是解读的适用边界，不是计算错误。</div>';

    // 拐点确认层：独立渲染器 confirm_cards.js 在本脚本执行完后填充此占位，
    // 不复用本页 moodRender()/renderOneChart()，不改变任何现有卡片与综合分口径。
    html += '<div id="confirmRoot"></div>';
    // 因子研究层（L0 变换矩阵 + L1 常驻审计）：独立渲染器 factor_audit_cards.js，
    // 在本脚本与 confirm_cards.js 之后执行，最后再重扫一次目录。
    html += '<div id="factorAuditRoot"></div>';
    // L2 周期画像 / L3 每日可信度：独立渲染器 horizon_cards.js
    html += '<div id="horizonRoot"></div>';

    app.className = "";   // 移除初始 loading 态（padding/text-align 会压缩卡片）
    app.innerHTML = expandFacts(html);
    if(window.mountToc) mountToc({app:"#app", bar:"#tocBar", side:"#tocSide", prefix:"mood"});
    if(!document.getElementById("xlinks")){
      app.insertAdjacentHTML("beforeend", '<div class="note" id="xlinks"><b>页间互链：</b>' +
        '<a href="daily.html">每日报告</a> · <a href="indicators.html">恐贪指数</a> · ' +
        '<a href="option.html">波动率曲面</a> · <a href="../reports/顶底状态标签审计-20261129.md">顶底标签审计</a></div>');
    }

    var how = document.getElementById("howBtn");
    if(how) how.addEventListener("click", function(){ document.getElementById("mask").classList.add("show"); });
    var rb = document.getElementById("rangeBtns");
    if(rb) rb.addEventListener("click", function(e){
      var b = e.target.closest ? e.target.closest("button[data-range]") : null;
      if(!b) return;
      range = b.getAttribute("data-range");
      rb.querySelectorAll("button").forEach(function(x){ x.classList.toggle("active", x===b); });
      redrawCharts();
    });
    var ptabs = document.getElementById("pcrVariantTabs");
    if(ptabs) ptabs.addEventListener("click", function(e){
      var b = e.target.closest ? e.target.closest("button[data-pcr]") : null;
      if(b) applyPcrVariant(b.getAttribute("data-pcr"));
    });
    // 详细解读：默认全部展开（与目录一致），可单卡折叠或一键收起
    function syncDetailBtn(){
      var btn=document.getElementById("detailAllBtn"); if(!btn) return;
      var boxes=app.querySelectorAll(".detail-box"), open=0;
      for(var i=0;i<boxes.length;i++) if(!boxes[i].classList.contains("collapsed")) open++;
      btn.textContent = open ? ("收起全部详细解读（"+open+"/"+boxes.length+" 展开）") : "展开全部详细解读";
    }
    var dab=document.getElementById("detailAllBtn");
    if(dab) dab.addEventListener("click", function(){
      var boxes=app.querySelectorAll(".detail-box"), anyOpen=false;
      for(var j=0;j<boxes.length;j++) if(!boxes[j].classList.contains("collapsed")) anyOpen=true;
      for(var m=0;m<boxes.length;m++) boxes[m].classList.toggle("collapsed", anyOpen);
      syncDetailBtn();
    });
    app.onclick=function(e){
      var t=e.target;
      var hd=t&&t.closest?t.closest(".detail-hd[data-detail-toggle]"):null;
      if(!hd || !hd.parentNode) return;
      hd.parentNode.classList.toggle("collapsed");
      syncDetailBtn();
    };
    // 历史回放：开关 / 日期框 / 退出；图表悬停事件在 bindReplayEvents() 里统一挂
    function stopReplay(){ replay.on=false; replay.date=null; replay.lock=false; replay.collapsed=false; replay.hoverDate=null; refreshReplay(); }
    var rbtn=document.getElementById("replayBtn");
    if(rbtn) rbtn.addEventListener("click",function(){
      replay.on=!replay.on;
      if(!replay.on) stopReplay();
      else{
        replay.lock=false;   // 刚开启时默认跟随鼠标
        if(!replay.date){ var ri=document.getElementById("replayDate"); replay.date=(ri&&ri.value)||D.data_date||""; }
        refreshReplay();
      }
    });
    var rdate=document.getElementById("replayDate");
    if(rdate) rdate.addEventListener("change",function(){
      replay.on=true;
      replay.lock=true;     // 手动选日期后不再被鼠标覆盖
      setReplayDate(rdate.value||D.data_date||"");
    });
    var rexit=document.getElementById("replayExit");
    if(rexit) rexit.addEventListener("click",stopReplay);
    var rlock=document.getElementById("replayLockBtn");
    if(rlock) rlock.addEventListener("click",function(){ replay.lock=!replay.lock; refreshReplay(); });
    var rprev=document.getElementById("replayPrevBtn");
    if(rprev) rprev.addEventListener("click",function(){ stepReplay(-1); });
    var rnext=document.getElementById("replayNextBtn");
    if(rnext) rnext.addEventListener("click",function(){ stepReplay(1); });
    var rcol=document.getElementById("replayCollapse");
    if(rcol) rcol.addEventListener("click",function(){ replay.collapsed=!replay.collapsed; refreshReplay(); });
    document.addEventListener("keydown",function(ev){
      if(!replay.on) return;
      var tag=ev.target&&ev.target.tagName;
      if(tag==="INPUT"||tag==="TEXTAREA"||tag==="SELECT") return;
      if(ev.key==="ArrowLeft"){ ev.preventDefault(); stepReplay(-1); }
      else if(ev.key==="ArrowRight"){ ev.preventDefault(); stepReplay(1); }
      else if(ev.key==="Escape"){ stopReplay(); }
    });
    syncDetailBtn();
  }

  // 滚动条默认窗口：只显示最近两年。按序列末尾日期向前推 2 年，
  // 换算成 dataZoom 的起点百分比；不足两年的短序列保持全显。
  // 底部滑块仍可拖动、滚轮仍可缩放，随时查看更早数据。
  function recentYearsStart(dates, years){
    if(!dates || dates.length < 2) return 0;
    years = years || 2;
    var last = new Date(dates[dates.length-1]+"T00:00:00");
    if(isNaN(last.getTime())) return 0;
    var cut = new Date(last.getTime());
    cut.setFullYear(cut.getFullYear() - years);
    var cutStr = cut.getFullYear()+"-"+("0"+(cut.getMonth()+1)).slice(-2)+"-"+("0"+cut.getDate()).slice(-2);
    var i = 0;
    while(i < dates.length && dates[i] < cutStr) i++;
    if(i <= 0) return 0;
    if(i >= dates.length-1) i = dates.length-2;
    return i / dates.length * 100;
  }

  // 通用 dataZoom：内部滚轮缩放+拖拽平移 + 底部滑块
  // filterMode:'filter' 让纵轴随窗口内数据自动重算(yAxis 需 scale/auto)；
  // 'none' 则纵轴锁定全量范围(用于固定 0-100 的情绪分图)。
  function dataZoomOpt(cfg){
    cfg = cfg || {};
    var fm = cfg.filterMode || "filter";
    var start = (cfg.start===undefined) ? 0 : cfg.start;
    var slider = cssVar("--chart-axis-line")||"#e8e8e8";
    var handle = cssVar("--brand")||"#ff4713";
    var txt = cssVar("--chart-axis-label")||"#8c8c8c";
    return [
      {type:"inside", xAxisIndex:0, filterMode:fm, start:start, zoomOnMouseWheel:true, moveOnMouseMove:true, moveOnMouseWheel:false},
      {type:"slider", xAxisIndex:0, filterMode:fm, start:start, height:18, bottom:cfg.bottom||8, borderColor:slider,
       backgroundColor:"transparent", fillerColor:(handle+"22"), handleStyle:{color:handle},
       dataBackground:{lineStyle:{color:slider,opacity:.6},areaStyle:{color:slider,opacity:.15}},
       selectedDataBackground:{lineStyle:{color:handle},areaStyle:{color:handle+"33"}},
       textStyle:{color:txt,fontSize:10}, brushSelect:false}
    ];
  }

  function moodRenderCharts(){
    var axisLine = cssVar("--chart-axis-line")||"#e8e8e8";
    var axisLabel = cssVar("--chart-axis-label")||"#8c8c8c";
    var splitLine = cssVar("--chart-split")||"#f3f3f3";
    var tipBg = cssVar("--chart-tip-bg")||"#fff";
    var tipBd = cssVar("--chart-tip-bd")||"#e8e8e8";
    var tipFg = cssVar("--chart-tip-fg")||"#111";
    // 顶底共振度走势（双序列 + 触发线）
    var tEl = document.getElementById("turningChart");
    if(tEl && D.turning_panel && D.turning_panel.history){
      var th = rangeData(D.turning_panel.history);
      var td = th.map(function(x){return x.date;});
      var tb = th.map(function(x){return x.bottom;});
      var tt = th.map(function(x){return x.top;});
      var tc = echarts.init(tEl);
      var bCol = cssVar("--brand")||"#ff4713";
      tc.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11}},
        legend:{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}},
        grid:{left:42,right:18,top:26,bottom:52},
        xAxis:{type:"category",data:td,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:{type:"value",min:0,max:100,interval:25,axisLabel:{color:axisLabel,fontSize:10},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:8,filterMode:"none",start:0}),
        series:[
          {name:"底部共振度",type:"line",data:tb,showSymbol:false,smooth:false,
           lineStyle:{width:2,color:bCol},itemStyle:{color:bCol},areaStyle:{color:bCol+"1c"},
           markLine:{silent:true,symbol:"none",label:{show:true,formatter:"60 触发线",color:axisLabel,fontSize:10,position:"insideEndTop"},
             lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1},data:[{yAxis:60}]}},
          {name:"顶部共振度",type:"line",data:tt,showSymbol:false,smooth:false,
           lineStyle:{width:1.8,color:"#5b8ff9",type:"dashed"},itemStyle:{color:"#5b8ff9"}}
        ]
      });
      charts.push(tc);
    }
    // 综合情绪分走势
    var cc = document.getElementById("compChart");
    if(cc){
      var ch = rangeData((D.composite && D.composite.history) ? D.composite.history : []);
      var dates = ch.map(function(x){return x.date;});
      var vals = ch.map(function(x){return x.score;});
      var chart = echarts.init(cc);
      chart.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:12}},
        grid:{left:42,right:18,top:18,bottom:56},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:11}},
        yAxis:{type:"value",min:0,max:100,interval:25,axisLabel:{color:axisLabel,fontSize:11},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:10,filterMode:"none",start:0}),
        series:[{
          type:"line",data:vals,showSymbol:false,smooth:false,
          lineStyle:{width:2,color:cssVar("--brand")||"#ff4713"},
          itemStyle:{color:cssVar("--brand")||"#ff4713"},
          areaStyle:{color:(cssVar("--brand")||"#ff4713")+"22"},
          markLine:{silent:true,symbol:"none",label:{show:false},lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1},data:[{yAxis:50}]}
        }]
      });
      charts.push(chart);
    }
  // 两融担保比例·安全垫缺口：主图双轴叠加(担保比例/上证综指)+副图水平缺口。
  // 两图共用同一 xAxis 日期序列并通过 echarts.connect 联动缩放/准星，
  // 副图才不会失去时间参照系；主图 xAxis[0] 同时供回放按日期定位。
  function renderMarginIndexChart(p, el){
    var aux = rangeData(p.auxiliary||[]);
    var sub = document.getElementById("pc_margin_index_sub");
    if(!aux.length) return;
    var axisLabel = cssVar("--chart-axis-label")||"#8c8c8c";
    var axisLine = cssVar("--chart-axis-line")||"#e8e8e8";
    var splitLine = cssVar("--chart-split")||"#f3f3f3";
    var tipBg = cssVar("--chart-tip-bg")||"#fff";
    var tipBd = cssVar("--chart-tip-bd")||"#e8e8e8";
    var tipFg = cssVar("--chart-tip-fg")||"#111";
    var dates = aux.map(function(x){return x.date;});
    var mnt = aux.map(function(x){return x.mnt;});
    var sh  = aux.map(function(x){return x.sh;});
    var startPct = 0;
    // 副图必须用 auxiliary 的完整 gap 序列：summary 的 history 会降采样，
    // 若再按日期映射到 history，少量孤立点会被 connectNulls:false 吞掉（只剩最近逐日段）。
    // auxiliary 自带逐日 gap，与主图 dates 完全同源，缩放/准星天然对齐。
    var subVals = aux.map(function(x){ return x.gap==null ? null : Number(x.gap); });
    var mntC="#d98a2b", shC="#4a90d9", warnC="#d94a3d", WARN=240;
    // 维保比例低于 240% 的时段，把上证综指线段单独拆成红色序列。
    // 临界点前一个点同时保留在两条序列里，换色处才不会断线。
    var isWarn = mnt.map(function(v){return v!=null && v<WARN;});
    var shNorm = sh.map(function(v,i){
      return (!isWarn[i] || (i>0&&!isWarn[i-1]) || (i<isWarn.length-1&&!isWarn[i+1])) ? v : null;
    });
    var shRisk = sh.map(function(v,i){
      return (isWarn[i] || (i>0&&isWarn[i-1]) || (i<isWarn.length-1&&isWarn[i+1])) ? v : null;
    });
    var main = echarts.init(el);
    main.setOption({
      tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
        formatter:function(ps){ var s=ps[0]?ps[0].axisValue:""; ps.forEach(function(q){ if(q.value==null)return; s+="<br/>"+q.marker+q.seriesName+"：<b>"+Number(q.value).toFixed(2)+"</b>"; }); return s; }},
      legend:{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}},
      grid:{left:48,right:52,top:30,bottom:52},
      xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
      yAxis:[
        {type:"value",scale:true,name:"担保比例 %",nameTextStyle:{color:mntC,fontSize:10},axisLabel:{color:mntC,fontSize:10},splitLine:{lineStyle:{color:splitLine}}},
        {type:"value",scale:true,position:"right",name:"上证综指",nameTextStyle:{color:shC,fontSize:10},axisLabel:{color:shC,fontSize:10},splitLine:{show:false}}
      ],
      dataZoom:dataZoomOpt({bottom:8,start:startPct}),
      series:[
        {name:"平均维持担保比例",type:"line",yAxisIndex:0,data:mnt,showSymbol:false,smooth:false,lineStyle:{width:2,color:mntC},itemStyle:{color:mntC},
          markLine:{silent:true,symbol:"none",label:{show:true,formatter:"维保 240% 警戒线",color:warnC,fontSize:10,position:"insideEndTop"},
            lineStyle:{color:warnC,type:"dashed",width:1.2,opacity:0.85},data:[{yAxis:WARN}]}},
        {name:"上证综指",type:"line",yAxisIndex:1,data:shNorm,showSymbol:false,smooth:false,lineStyle:{width:1.8,color:shC},itemStyle:{color:shC}},
        {name:"上证综指·维保<240%",type:"line",yAxisIndex:1,data:shRisk,showSymbol:false,smooth:false,lineStyle:{width:2.4,color:warnC},itemStyle:{color:warnC}}
      ]
    });
    charts.push(main);
    if(sub && dates.length){
      var subChart = echarts.init(sub);
      var zColor = cssVar("--chart-mark")||"#d4d4d4";
      subChart.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
          formatter:function(ps){ var s=ps[0]?ps[0].axisValue:""; ps.forEach(function(q){ if(q.value==null)return; s+="<br/>"+q.marker+"安全垫缺口：<b>"+Number(q.value).toFixed(2)+"</b> pp"; }); return s; }},
        grid:{left:48,right:52,top:12,bottom:30},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:{type:"value",scale:true,axisLabel:{color:axisLabel,fontSize:10,formatter:"{value}pp"},splitLine:{lineStyle:{color:splitLine}}},
        dataZoom:dataZoomOpt({bottom:4,start:startPct}),
        series:[{name:"安全垫缺口",type:"line",data:subVals,connectNulls:false,showSymbol:false,smooth:false,
          lineStyle:{width:1.8,color:stateColor(p.state)},itemStyle:{color:stateColor(p.state)},
          areaStyle:{color:(stateColor(p.state))+"18"},
          markLine:{silent:true,symbol:"none",label:{show:true,formatter:"0 = 近3年中枢",color:axisLabel,fontSize:10,position:"insideEndTop"},
            lineStyle:{color:zColor,type:"dashed",width:1},data:[{yAxis:0}]}}]
      });
      // 主副图联动：任一图滚轮缩放/拖拽滑块，另一图同步窗口；tooltip 与竖向准星同步。
      // 前提是两图 xAxis 类目序列完全一致（见上 valByDate 映射）。
      var linkGroup = "margin_index_link";
      main.group = linkGroup;
      subChart.group = linkGroup;
      echarts.connect(linkGroup);
      charts.push(subChart);
    }
  }

  // 各指标大图（原始值走势，可拖拽/缩放）；key 决定是否在图内叠加对比线
  // 口径：折线一律直连（smooth:false）。这些是日频/周频的离散观测，
  // 平滑插值会在两个观测点之间伪造并不存在的中间值，也会抹掉台阶与尖峰；
  // 需要“更平滑的观感”时，应另加一条真实计算出的均线，而不是改渲染。
  renderOneChart = function(key, id, p){
      var el = document.getElementById(id);
      if(!p || !el || !p.history) return;
      if(key==="margin_index"){ renderMarginIndexChart(p, el); return; }
      var h = rangeData(p.history);
      // 保留足够多点以支持滚轮缩放看细节（上限 3000，避免极端长历史拖慢渲染）
      var step = Math.max(1, Math.ceil(h.length/3000));
      var dates=[], vals=[], pcts=[];
      for(var i=0;i<h.length;i+=step){ dates.push(h[i].date); vals.push(h[i].value); pcts.push(h[i].pct); }
      if(!dates.length) return;
      var hadChart = !!echarts.getInstanceByDom(el);
      var ch2 = hadChart ? echarts.getInstanceByDom(el) : echarts.init(el);
      var col = (key==="breadth_ma200") ? "#4a90d9" : stateColor(p.state);
      var unit = p.unit || "";
      var mainName = (key==="breadth_ma200") ? "站上200日均线占比（主）" : (key==="mcclellan" ? "摆动值（左轴）" : "全市场口径");
      var series = [{name:mainName,type:"line",data:vals,showSymbol:false,smooth:false,lineStyle:{width:2,color:col},itemStyle:{color:col},areaStyle:{color:col+"20"}}];
      var hasLegend=false;
      // 麦克莱伦卡：主系列是摆动值（动能，pp），辅助线是当日净广度（宽度水平，pp）。
      // 两者量级差约 10 倍，同轴会把摆动值压成一条近似平线；辅助线改用右轴，
      // 两条曲线各自可读（左右轴刻度不同，跨轴交点没有含义，图下注释已写明）。
      var auxAxis = (key==="mcclellan");
      // 换手率：叠加"上交所官方口径"虚线（同一坐标系对比）
      if(key==="qschsl" && D.compare_panel && D.compare_panel.history){
        var cmpMap={}; D.compare_panel.history.forEach(function(x){cmpMap[x.date]=x.value;});
        var cmpVals=dates.map(function(d){return cmpMap[d]!=null?cmpMap[d]:null;});
        var cmpColor="#5b8ff9";
        series.push({name:"上交所官方口径",type:"line",data:cmpVals,showSymbol:false,smooth:false,
                     lineStyle:{width:1.8,color:cmpColor,type:"dashed"},itemStyle:{color:cmpColor},connectNulls:true});
        hasLegend=true;
      }
      // 换手率：叠加"历史水位(分位)"——全历史 expanding 分位，尺度无关，可跨越24/9放量台阶直接对比历史
      if(key==="qschsl"){
        series.push({name:"历史水位(分位)",type:"line",yAxisIndex:1,data:pcts,showSymbol:false,smooth:false,
                     lineStyle:{width:1.6,color:"#8b5cf6",type:"dotted"},itemStyle:{color:"#8b5cf6"},connectNulls:true});
        hasLegend=true;
      }
      // 交易拥挤度：叠加 Top10% 辅助线 + 40/50% 阈值参考线
      if(key==="crowding" && p.auxiliary && p.auxiliary.length){
        var auxMap={}; p.auxiliary.forEach(function(x){auxMap[x.date]=x.top10;});
        var auxVals=dates.map(function(d){return auxMap[d]!=null?auxMap[d]:null;});
        var auxColor="#5b8ff9";
        series.push({name:"Top10%占比",type:"line",data:auxVals,showSymbol:false,smooth:false,
                     lineStyle:{width:1.6,color:auxColor,type:"dashed"},itemStyle:{color:auxColor},connectNulls:true});
        // 50% 结构风险阈值线画在主系列上
        series[0].markLine={silent:true,symbol:"none",label:{show:true,formatter:"50% 风险线",color:axisLabel,fontSize:10,position:"insideEndTop"},
          lineStyle:{color:"#e8633a",type:"dashed",width:1,opacity:.7},data:[{yAxis:50}]};
        hasLegend=true;
      }
      // 顶底信号卡：通用辅助线（默认同轴；麦克莱伦的净广度走右轴）
      if(p.aux_lines && p.aux_lines.length && p.auxiliary && p.auxiliary.length){
        var am={}; p.auxiliary.forEach(function(x){ am[x.date]=x; });
        p.aux_lines.forEach(function(al){
          var av=dates.map(function(d){ return (am[d] && am[d][al.field]!=null)?am[d][al.field]:null; });
          var ac=auxAxis?"#d98a2b":(al.color||"#5b8ff9");
          series.push({name:auxAxis?(al.name+"（右轴）"):al.name,type:"line",data:av,showSymbol:false,smooth:false,
                       yAxisIndex:auxAxis?1:0,
                       lineStyle:{width:1.5,color:ac,type:"dashed"},itemStyle:{color:ac},connectNulls:true});
        });
        hasLegend=true;
      }
      // 顶底信号卡：阈值参考线（如 RSI 30/70）
      if(p.mark_lines && p.mark_lines.length){
        series[0].markLine={silent:true,symbol:"none",
          label:{show:true,color:axisLabel,fontSize:10,position:"insideEndTop",
                 formatter:function(x){ return (x.data&&x.data.name)||x.name||""; }},
          lineStyle:{color:cssVar("--chart-mark")||"#d4d4d4",type:"dashed",width:1,opacity:.8},
          data:p.mark_lines.map(function(m){ return {yAxis:m.y,name:m.label,lineStyle:m.color?{color:m.color}:undefined}; })};
      }
      // 所有卡片默认聚焦最近两年，避免远古极值把当前曲线压平；
      // 用户可拖动滑块/滚轮查看更早数据，纵轴会随窗口自适应。
      // 例外：重要股东增减持是月频（2015-12 起仅百余点），全量展示不会被远古极值压平，
      // 且产业资本行为需要跨周期对照，故从 0% 起点显示全部已有历史；
      // 顶部「查看区间」仍通过 rangeData 生效（用户主动选择时才收窄）。
      // 默认只显示最近两年（adv_ratio / mcclellan / arms）；用户主动点了「查看区间」时
      // rangeData 已把数据裁到该窗口，起点回到 0，避免 3/5/10 年按钮对这两张卡失效。
      var startPct = isAllHistoryKey(key) ? 0 : (range==="all" ? recentYearsStart(dates, 2) : 0);
      var isQschsl = (key==="qschsl");
      // 换手率用双纵轴：左轴换手率%，右轴历史水位分位0-100
      var yAxisCfg = {type:"value",scale:true,axisLabel:{color:axisLabel,fontSize:10,formatter:function(v){return v+" "+esc(unit);}},splitLine:{lineStyle:{color:splitLine}}};
      if(isQschsl){
        yAxisCfg = [
          Object.assign({},yAxisCfg,{name:"换手率",nameTextStyle:{color:axisLabel,fontSize:10}}),
          {type:"value",min:0,max:100,interval:25,position:"right",axisLabel:{color:"#8b5cf6",fontSize:10,formatter:"{value}"},
           name:"水位",nameTextStyle:{color:"#8b5cf6",fontSize:10},splitLine:{show:false}}
        ];
      } else if(auxAxis){
        yAxisCfg = [
          yAxisCfg,
          {type:"value",scale:true,position:"right",
           axisLabel:{color:"#d98a2b",fontSize:10,formatter:function(v){return v+" "+esc(unit);}},
           splitLine:{show:false}}
        ];
      }
      ch2.setOption({
        tooltip:{trigger:"axis",axisPointer:crossPointer(),backgroundColor:tipBg,borderColor:tipBd,textStyle:{color:tipFg,fontSize:11},
                 formatter:function(ps){
                   var s=ps[0].axisValue;
                   ps.forEach(function(q){
                     if(q.value==null) return;
                     if(q.seriesName==="历史水位(分位)"){ s+="<br/>"+q.marker+q.seriesName+"：<b>"+Number(q.value).toFixed(1)+"</b> / 100"; }
                     else { s+="<br/>"+q.marker+q.seriesName+"：<b>"+q.value+"</b> "+esc(unit); }
                   });
                   return s;
                 }},
        legend: hasLegend?{show:true,top:0,right:8,itemWidth:16,itemHeight:8,textStyle:{color:axisLabel,fontSize:10}}:undefined,
        grid:{left:48,right:(isQschsl||auxAxis)?44:18,top:hasLegend?26:14,bottom:52},
        xAxis:{type:"category",data:dates,boundaryGap:false,axisLine:{lineStyle:{color:axisLine}},axisLabel:{color:axisLabel,fontSize:10,hideOverlap:true}},
        yAxis:yAxisCfg,
        dataZoom:dataZoomOpt({bottom:8,start:startPct}),
        series:series
      }, true);
      if(!hadChart) charts.push(ch2);
    };
    order.forEach(function(k){
      try { renderOneChart(k, "pc_"+k, panelByKey(k)); }
      catch(e){ if(window.console) console.warn("mood chart failed:", k, e); }
    });
    // 交易拥挤度（独立卡片）
    if(D.crowding_panel) try { renderOneChart("crowding", "pc_crowding", D.crowding_panel); }
      catch(e){ if(window.console) console.warn("mood chart failed: crowding", e); }
    // 估值与宏观比较栏目
    var mp=D.macro_panels||{}, mo=D.macro_order||Object.keys(mp);
    mo.forEach(function(k){ renderOneChart(k, "pc_"+k, mp[k]); });
    // 顶底信号明细卡
    var sp=D.signal_panels||{}, so=D.signal_order||Object.keys(sp);
    so.forEach(function(k){ renderOneChart(k, "pc_"+k, sp[k]); });
    bindReplayEvents();
  }

  // PCR 卡片内标签切换：读数/分位/状态/图/详细解读同步切换，综合分与其他卡片不动。
  function applyPcrVariant(key){
    var p = panels.pcr;
    if(!p || !p.variants || !p.variants[key]) return;
    pcrActive = key;
    var v = p.variants[key];
    var tabs = document.getElementById("pcrVariantTabs");
    if(tabs) tabs.querySelectorAll("button[data-pcr]").forEach(function(b){
      b.classList.toggle("active", b.getAttribute("data-pcr")===key);
    });
    var card = document.getElementById("toc_pcr");
    if(!card) return;
    function cell(name){ return card.querySelector('[data-cell="'+name+'"]'); }
    var el;
    if((el=cell("value"))) el.textContent = moodFmt(v.value,2);
    if((el=cell("score"))) el.textContent = moodFmt(v.score,1);
    if((el=cell("state"))){ el.textContent = v.state; el.className = "pstate "+stateCls(v.state); }
    [["p0",v.pct_3y],["p1",v.pct_5y],["p2",v.pct_10y],["p3",v.pct_all]].forEach(function(it){
      var c=cell(it[0]); if(c) c.textContent = moodFmt(it[1],0);
    });
    if((el=cell("interp"))) el.innerHTML = "<b>数据解读：</b>"+interpretation("pcr",v);
    if((el=cell("desc"))) el.textContent = v.desc||"";
    if((el=cell("source"))) el.textContent = "数据源："+(v.source||"");
    var oldBox = card.querySelector(".detail-box");
    if(oldBox) oldBox.outerHTML = detailBox("pcr",v,"详细解读 · PCR · "+v.name);
    if(typeof renderOneChart === "function"){
      try { renderOneChart("pcr","pc_pcr",v); }
      catch(e){ if(window.console) console.warn("pcr variant chart failed:",key,e); }
    }
  }

  function redrawCharts(){
    charts.forEach(function(c){ try{ c.dispose(); }catch(e){} });
    charts.clear();
    moodRenderCharts();
  }

  var tb = document.getElementById("themeToggle");
  if(tb) tb.addEventListener("click", function(){ moodApplyTheme(theme==="dark"?"light":"dark"); });
  var cm = document.getElementById("closeModal");
  if(cm) cm.addEventListener("click", function(){ document.getElementById("mask").classList.remove("show"); });
  var mask = document.getElementById("mask");
  if(mask) mask.addEventListener("click", function(e){ if(e.target===mask) mask.classList.remove("show"); });
  window.addEventListener("resize", function(){ charts.forEach(function(c){ try{ c.resize(); }catch(e){} }); });

  var maskStatic = document.getElementById("mask");
  if(maskStatic) maskStatic.innerHTML = expandFacts(maskStatic.innerHTML);

  moodRender();
  moodRenderCharts();
  (function(){
    var V = window.COMPOSITE_V2, el = document.getElementById("compV2Tip");
    if(!V || !V.today || !el) return;
    var tip = "现行 8 指标有效维度仅约 2.2：magic 与 rp 情绪分相关 -0.92、zzpgnh 与 rp -0.81，"
      + "三者基本是同一维度。去重口径去掉 magic 与 zzpgnh，6 指标与现行序列相关 0.995、走势几乎重合；"
      + "因 500 日尺度上独立样本仅 4-5 个，证据不足以判定谁更优，故先作为参考线，未替换官方综合分。";
    el.innerHTML = '<b>去重口径 v2：' + V.today.v2.toFixed(1) + '</b>（as-of ' + esc(V.today.date || "—") + '；6 指标加权，去掉「神奇指标」「股基年化收益」）'
      + ' · 与现行序列相关 ' + V.meta.corr + ' · 8 指标有效维度约 2.2'
      + ' <span style="cursor:help" title="' + tip + '">ⓘ</span>';
  })();

})();
