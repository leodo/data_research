# -*- coding: utf-8 -*-
"""研究层序列注册表：**唯一**的 canonical key、别名、原生频率与发布滞后。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §5、§9。原则：

* canonical key 以 review.catalog 的展示 key 为准（below_net_ratio，而不是 below_net）；
* L0 旧 key 只作 aliases，不再新增第二套命名；
* 不在 L0 因子矩阵里的序列（rp/dgz/fx_fe/...）用 ``kind="mood_json"`` 直接读
  ``data/mood_data.json`` 的卡片刻度，避免再复制一份文件路径；
* 原生频率（D/W/M）与发布滞后（lag）在这里声明，Panel 负责对齐，不在这里 ffill。

零网络、只读、无副作用；本模块只做声明与解析。
"""
from __future__ import annotations

from dataclasses import dataclass

from workbench.review.catalog import SPECS as _REVIEW_SPECS


@dataclass(frozen=True)
class SeriesSpec:
    """一条研究序列的唯一声明。"""

    key: str
    name: str
    group: str
    file: str
    field: str
    freq: str = "D"                 # D / W / M，原生频率
    lag: int = 0                    # 发布滞后（交易日）；0 表示收盘可见。
    #                           采集新鲜度语义（verify.py 的 Clock.expected 用）。
    publish_lag: int = 0            # 面板截断（交易日）：panel.load_series 在 as_of
    #                           回退 publish_lag 个交易日后再截断；0 = 不截断。
    #                           与 lag 分开：lag 是采集侧声明，publish_lag 是面板侧
    #                           强制执行（M4 审计后仅对实测有前视风险的序列设置）。
    unit: str = ""
    kind: str = "csv"               # csv | own_iv | mood_json
    aliases: tuple[str, ...] = ()   # 旧 key / 卡片 key
    source: str = ""
    start: str | None = None        # 可选：该序列自己的可用起点
    note: str = ""

    def __post_init__(self) -> None:
        if self.freq not in ("D", "W", "M"):
            raise ValueError(f"{self.key}: freq 只能是 D/W/M，得到 {self.freq!r}")
        if self.lag < 0:
            raise ValueError(f"{self.key}: lag 不能为负")
        if self.publish_lag < 0:
            raise ValueError(f"{self.key}: publish_lag 不能为负")
        if not self.key or self.key != self.key.strip():
            raise ValueError(f"非法 key：{self.key!r}")
        if self.key in self.aliases:
            raise ValueError(f"{self.key}: alias 不能等于 canonical key")
        for a in self.aliases:
            if not a or a != a.strip():
                raise ValueError(f"{self.key}: 非法 alias {a!r}")


# review 序列的原生频率覆盖：默认日频；低频不强行塞进日频矩阵。
_REVIEW_META: dict[str, dict] = {
    "fund_position": {"freq": "W"},
    "m1m2_gap": {"freq": "M"},
    "holder_net12": {"freq": "M"},
    "repurchase12": {"freq": "M"},
}

# 面板截断（publish_lag）覆盖：M4 PIT 审计（2026-12-12）实测，以下 3 条声明
# lag>0 但数据写入发生在数据日当天或之前（pub_gap_days<=0），面板又不截断，
# 构成前视风险。仅对这 3 条强制面板截断（publish_lag = 声明的 lag）；其余
# lag>0 的 17 条实测写入晚于数据日（无前视），publish_lag 保持 0 不动。
# 值与各自 lag 一致：bond10/shibor_3m 日频 lag=1，fund_position 周频 lag=5。
_PUBLISH_LAG: dict[str, int] = {
    "bond10": 1,
    "shibor_3m": 1,
    "fund_position": 5,
}

# L0 旧 key -> canonical review key。只映射"同一张卡/同一序列"的别名；
# 概念不同（如 margin_growth 与 mnt_chg20）不硬映射，另建 canonical。
_L0_ALIASES: dict[str, str] = {
    "rp": "erp",
    "erp_attrib": "erp",
    "qschsl": "turnover_rate",
    "etf300_ratio": "etf_ratio",
    "margin_turnover": "trade_amt_ratio",
    "margin_participation": "part_rate",
    "margin_index": "safety_gap",
    "breadth_ma200": "pct_above_ma200",
    "below_net": "below_net_ratio",
    "nhnl": "nh_nl",
    "adv_ratio": "adv_share",
    "hs300_rsi": "rsi14",
    "arms": "trin",
    "mcclellan": "mcc_osc",
    "m1m2": "m1m2_gap",
    "repurchase": "repurchase12",
    "holder_change": "holder_net12",
}

# L0 有、review 没有的序列：canonical 仍用旧 key，数据直接从 mood_data.json 读。
_L0_ONLY: tuple[dict, ...] = (
    dict(key="dgz", name="低估指数行业", group="宏观", file="mood_data.json",
         field="panels.dgz", unit="个", kind="mood_json",
         note="申万 31 行业处于低分位的个数；L0 主指标"),
    dict(key="fx_fe", name="新基金发行", group="资金", file="mood_data.json",
         field="panels.fx_fe", unit="亿份", kind="mood_json",
         note="近 90 日募集份额滚动均值；L0 主指标"),
    dict(key="pgjj_zsy", name="正收益偏股基金占比", group="资金", file="mood_data.json",
         field="panels.pgjj_zsy", unit="%", kind="mood_json",
         note="上证基金指数近 1 年为正的天数占比；代理指标"),
    dict(key="zzpgnh", name="股基滚动年化收益", group="价格", file="mood_data.json",
         field="panels.zzpgnh", unit="%", kind="mood_json",
         note="上证基金指数相对 3 年前的年化；代理指标"),
    dict(key="magic", name="神奇指标", group="顶底", file="mood_data.json",
         field="panels.magic", unit="—", kind="mood_json",
         note="沪深300 / 中债综合财富指数比价；代理指标"),
    dict(key="a_pb", name="全A市净率中位数（月频）", group="宏观", file="mood_data.json",
         field="macro_panels.a_pb", unit="倍", freq="M", kind="mood_json",
         note="月频；不是日频序列"),
    dict(key="margin_growth", name="融资余额60日增速", group="杠杆", file="mood_data.json",
         field="macro_panels.margin_growth", unit="%", kind="mood_json",
         note="60 日增速；与 mnt_chg20 口径不同，不合并"),
    dict(key="composite", name="综合情绪分(8项加权)", group="汇总", file="mood_data.json",
         field="composite", unit="分", freq="W", kind="mood_json",
         note="周频；history 字段是 score 不是 value"),
)


def _build() -> tuple[tuple[SeriesSpec, ...], dict[str, str]]:
    alias_map: dict[str, list[str]] = {}
    for old, canon in _L0_ALIASES.items():
        alias_map.setdefault(canon, []).append(old)

    specs: list[SeriesSpec] = []
    for s in _REVIEW_SPECS:
        meta = _REVIEW_META.get(s.key, {})
        specs.append(SeriesSpec(
            key=s.key, name=s.name, group=s.group, file=s.file, field=s.field,
            freq=meta.get("freq", "D"), lag=s.lag_days, unit=s.unit, kind=s.kind,
            aliases=tuple(sorted(alias_map.get(s.key, ()))),
            publish_lag=_PUBLISH_LAG.get(s.key, 0),
            note=s.note,
        ))
    for d in _L0_ONLY:
        item = dict(d)
        item["aliases"] = tuple(sorted(alias_map.get(item["key"], ())))
        specs.append(SeriesSpec(**item))

    by_key: dict[str, SeriesSpec] = {}
    aliases: dict[str, str] = {}
    for spec in specs:
        if spec.key in by_key:
            raise ValueError(f"重复 canonical key：{spec.key}")
        by_key[spec.key] = spec
        for a in spec.aliases:
            if a in by_key or a in aliases:
                raise ValueError(f"重复 alias：{a}")
            aliases[a] = spec.key
    return tuple(specs), aliases


SPECS, ALIASES = _build()
BY_KEY = {s.key: s for s in SPECS}

# L0 的 28 个因子 key：17 个别名 + 8 个 L0-only + 3 个与 review 同 key 的。
_L0_SAME_KEY: tuple[str, ...] = ("pcr", "fund_position", "breadth_score")
L0_KEYS: tuple[str, ...] = tuple(sorted(
    set(_L0_ALIASES) | {d["key"] for d in _L0_ONLY} | set(_L0_SAME_KEY)))


def canonical_key(key: str) -> str:
    """返回 canonical key；未知 key 抛 KeyError（不静默兜底）。"""
    if key in BY_KEY:
        return key
    try:
        return ALIASES[key]
    except KeyError:
        raise KeyError(f"未注册的序列 key：{key!r}") from None


def resolve(key: str) -> SeriesSpec:
    """按 canonical key 或 alias 取 SeriesSpec。"""
    return BY_KEY[canonical_key(key)]


def keys() -> tuple[str, ...]:
    return tuple(s.key for s in SPECS)


def aliases_of(key: str) -> tuple[str, ...]:
    return resolve(key).aliases
