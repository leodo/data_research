# -*- coding: utf-8 -*-
"""回测底座契约（W3 Phase 0 状态 + Phase 2 调度）：状态 schema / 枚举 / stale / 索引 /
dry-run / run_due 到期判定 / 独立锁 / 失败不删旧 / start_site 钩子 / 只读。

全部零网络、零仓库 data 写入：合成样本都建在临时目录；真实 data 只做只读 scan 探针，
无数据时 SKIP。run_due 的执行用注入 runner（不启动真实 builder、不联网）。
生产模块的「只读不删」用 AST 断言锁死；start_site 调度钩子只做静态断言（不实际跑站点）。

运行：python -m tests.base_assets
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.entry import base_assets as B

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.datetime(2026, 12, 10, 18, 20, 0)  # 周四（18:10 增量之后）
SAT = datetime.datetime(2026, 12, 12, 10, 10, 0)  # 12 月第二个周六
SAT_FIRST = datetime.datetime(2026, 12, 5, 10, 10, 0)  # 12 月第一个周六
# 2026-12 上旬交易日（12/1 周二 ~ 12/10 周四，剔除周末）
CAL = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
       "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]


# ---------------------------------------------------------------------------
# 合成 fixture
# ---------------------------------------------------------------------------
def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, ensure_ascii=False))


def _write_csv(path: Path, dates: list[str]) -> None:
    _write(path, "date,close\n" + "".join(f"{d},1.0\n" for d in dates))


def _snapshot(root: Path) -> dict[str, bytes]:
    """目录内全部文件 -> 内容快照（用于证明 dry-run 零写盘 / 数据零改动）。"""
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


@contextlib.contextmanager
def _quiet():
    """吞掉被测 CLI 的摘要输出，保持测试自己的 PASS/FAIL 可读。"""
    with contextlib.redirect_stdout(io.StringIO()):
        yield


def _main_quiet(argv: list[str]) -> int:
    with _quiet():
        return B.main(argv)


def _make_fixture(root: Path) -> None:
    """四类底座的合成样本（小到毫秒级，但字段与真实产物一致）。"""
    # 市场清单：4 只，其中 1 只北交所 → adj expected=3（与 build_adj_close 同口径）
    for code in ("sh600000", "sh600001", "sz000001", "bj920000"):
        _write_csv(root / "stock_daily" / f"{code}.csv", ["2026-12-09"])
    _write(root / B.CALENDAR_NAME,
           "trade_date\n" + "".join(f"{d.replace('-', '')}\n" for d in CAL))

    # 复权底座：2 只，末日期 2026-12-09；隔离区 2 个文件；留一个非 CSV 文件证明不删
    for code in ("sh600000", "sz000001"):
        _write_csv(root / B.ADJ / f"{code}.csv",
                   ["2026-12-07", "2026-12-08", "2026-12-09"])
    _write(root / B.ADJ / "README.txt", "派生索引由 base_assets 生成，勿手改\n")
    for name in ("sh600076.nonpositive.csv", "bj920090.bj.csv"):
        _write_csv(root / "stock_daily_adj_bad" / name, ["2026-01-05"])

    # 退市池：名单 3 只，可用 2 只，1 个隔离件，quality.json 标记 1 只跳空
    _write_json(root / B.DELISTED / "list.json", {
        "meta": {"n": 3, "as_of": "2026-12-10 00:58:00"},
        "members": {c: {"delist_date": "2024-01-02", "exchange": c[:2]}
                    for c in ("600001", "600002", "600003")},
    })
    for code in ("sh600001", "sh600002"):
        _write_csv(root / B.DELISTED / f"{code}.csv", ["2026-12-02", "2026-12-06"])
    _write_json(root / B.DELISTED / "quality.json", {
        "meta": {"gap_threshold": 0.5},
        "suspicious": {"sh600001": [{"date": "2024-01-03", "return": 0.66}]},
    })
    _write_csv(root / "delisted_bad" / "sh600003.nonpositive.csv", ["2024-01-02"])

    # 点时行业：hist 新鲜（as_of 2026-12-01），cons 超期（as_of 2026-10-01）
    _write_json(root / B.SECTOR_FILES[B.SECTOR_HIST], {"meta": {
        "as_of": "2026-12-01 00:00:00", "n_codes": 5944,
        "coverage_2015": 0.9973, "n_records": 12942}})
    _write_json(root / B.SECTOR_FILES[B.SECTOR_CONS], {"meta": {
        "as_of": "2026-10-01 00:00:00", "n_codes": 4902, "n_industries": 31}})

    # 采集出处：last_run 来源
    _write_json(root / B.MANIFEST_NAME, {
        B.ADJ: {"collected_at": "2026-12-10T01:28:37"},
        "delisted_list": {"collected_at": "2026-12-10T00:58:00"},
        B.SECTOR_HIST: {"collected_at": "2026-12-10T00:43:10"},
        B.SECTOR_CONS: {"collected_at": "2026-12-09T23:31:57"},
    })


def _run_fixture(s: Suite, tmp: Path) -> tuple[dict, dict, dict]:
    """跑一次合成 fixture，返回 (run 结果, 状态对象, 索引对象字典)。"""
    result = B.run(data_dir=tmp, now=NOW)
    status = json.loads((tmp / B.STATUS_NAME).read_text(encoding="utf-8"))
    indexes = {
        "adj": json.loads((tmp / B.ADJ / B.ADJ_INDEX_NAME).read_text(encoding="utf-8")),
        "delisted": json.loads((tmp / B.DELISTED / B.DELISTED_INDEX_NAME)
                               .read_text(encoding="utf-8")),
    }
    return result, status, indexes


# ---------------------------------------------------------------------------
# 1) 常量 / 枚举 / 阈值
# ---------------------------------------------------------------------------
def _check_constants(s: Suite) -> None:
    s.section("1/13 常量与状态枚举")
    s.check("状态 schema = 1", B.SCHEMA == 1)
    s.check("设计四值齐备", {"ok", "stale", "partial", "error"} <= set(B.STATES),
            str(B.STATES))
    s.check("Phase 0 扩展 unknown/absent", {"unknown", "absent"} <= set(B.STATES),
            str(B.STATES))
    s.check("四类底座", B.ASSETS == (B.ADJ, B.DELISTED, B.SECTOR_HIST, B.SECTOR_CONS))
    s.check("adj 允许滞后 3 交易日",
            B.MAX_LAG[B.ADJ] == 3 and B.LAG_UNIT[B.ADJ] == "trading_day")
    s.check("delisted/sector 允许滞后 45",
            all(B.MAX_LAG[k] == 45 for k in (B.DELISTED, B.SECTOR_HIST, B.SECTOR_CONS)))
    s.check("delisted/sector 按自然日",
            all(B.LAG_UNIT[k] == "day"
                for k in (B.DELISTED, B.SECTOR_HIST, B.SECTOR_CONS)))
    # Phase 2 调度常量（设计 §5.1）
    s.check("维护锁独立于 DAG（_base_assets.lock）", B.LOCK_NAME == "_base_assets.lock")
    s.check("到期档期 = 设计 §5.1（18:10 / 周六 10:10）",
            B.ADJ_SLOT == (18, 10) and B.WEEKLY_SLOT == (10, 10),
            f"{B.ADJ_SLOT}/{B.WEEKLY_SLOT}")
    s.check("单任务超时 5400 秒", B.TASK_TIMEOUT == 5400, str(B.TASK_TIMEOUT))
    s.check("任务表与顺序常量一致", set(B.TASKS) == set(B.TASK_ORDER),
            f"{sorted(B.TASKS)} vs {sorted(B.TASK_ORDER)}")
    s.check("任务只复用现有 builder 且声明资产",
            all(t["module"].startswith("workbench.pipeline.build_") and t["keys"]
                for t in B.TASKS.values()))
    for name, task in B.TASKS.items():
        s.check(f"{name} 的 builder 模块可导入", importlib.util.find_spec(task["module"])
                is not None, task["module"])
    # 消费者守卫与生产状态共用同一套阈值/资产集合（防两处漂移）
    from workbench.backtest.base import ASSETS as GUARD_ASSETS, MAX_LAG as GUARD_MAX_LAG
    s.check("消费者守卫资产集合与生产一致", GUARD_ASSETS == B.ASSETS,
            f"{GUARD_ASSETS} vs {B.ASSETS}")
    s.check("消费者守卫滞后阈值与生产一致", GUARD_MAX_LAG == B.MAX_LAG,
            f"{GUARD_MAX_LAG} vs {B.MAX_LAG}")


# ---------------------------------------------------------------------------
# 2) stale_days 纯函数（注入 now / 日历）
# ---------------------------------------------------------------------------
def _check_stale(s: Suite) -> None:
    s.section("2/13 stale_days 纯函数（注入 now/日历）")
    d = datetime.date
    s.check("自然日滞后", B.natural_days_between(d(2026, 12, 6), d(2026, 12, 10)) == 4)
    s.check("未来 as_of 不产生负滞后",
            B.natural_days_between(d(2026, 12, 11), d(2026, 12, 10)) == 0)
    s.check("交易日滞后用注入日历",
            B.trading_days_between(d(2026, 12, 4), d(2026, 12, 10), CAL) == 4)
    s.check("当日不计滞后",
            B.trading_days_between(d(2026, 12, 10), d(2026, 12, 10), CAL) == 0)
    no_0808 = [x for x in CAL if x != "2026-12-08"]
    s.check("日历可被注入（尊重非交易日）",
            B.trading_days_between(d(2026, 12, 4), d(2026, 12, 10), no_0808) == 3)
    s.check("无日历退回自然工作日",
            B.trading_days_between(d(2026, 12, 4), d(2026, 12, 10), None) == 4)
    s.check("日历尾部按工作日补齐",
            B.trading_days_between(d(2026, 12, 4), d(2026, 12, 10), CAL[:-2]) == 4)

    def state(**kw):
        base = dict(as_of=d(2026, 12, 7), now=NOW, max_lag=3, lag_unit="trading_day",
                    calendar=CAL)
        base.update(kw)
        return B.compute_state(**base)

    st, lag = state()
    s.check("lag == 阈值不判 stale", st == B.STATE_OK and lag == 3, f"{st}/{lag}")
    st, lag = state(as_of=d(2026, 12, 4))
    s.check("lag > 阈值判 stale", st == B.STATE_STALE and lag == 4, f"{st}/{lag}")
    st, _ = B.compute_state(as_of=d(2026, 10, 1), now=NOW, max_lag=45,
                            lag_unit="day", calendar=CAL)
    s.check("自然日超 45 判 stale", st == B.STATE_STALE, st)
    s.check("partial（未超期）",
            state(as_of=d(2026, 12, 9), partial=True)[0] == B.STATE_PARTIAL)
    s.check("stale 优先于 partial（消费者最该看到超期）",
            state(as_of=d(2026, 12, 4), partial=True)[0] == B.STATE_STALE)
    s.check("error 优先", state(as_of=d(2026, 12, 9), error=True)[0] == B.STATE_ERROR)
    s.check("absent 无产物", B.compute_state(
        as_of=None, now=NOW, max_lag=3, present=False)[0] == B.STATE_ABSENT)
    s.check("unknown 有产物但无 as_of", B.compute_state(
        as_of=None, now=NOW, max_lag=3)[0] == B.STATE_UNKNOWN)


# ---------------------------------------------------------------------------
# 3) 状态 schema（纯函数）
# ---------------------------------------------------------------------------
def _check_schema(s: Suite) -> None:
    s.section("3/13 状态记录 / 状态文件 schema")
    rec = B.asset_record(B.ADJ, now=NOW, as_of=datetime.date(2026, 12, 9),
                         n_files=5200, expected=5225,
                         last_run="2026-12-10T01:28:37", calendar=CAL)
    needed = {"state", "as_of", "stale_days", "n_files", "coverage",
              "last_run", "partial", "note"}
    s.check("设计字段齐全", needed <= set(rec), str(sorted(rec)))
    s.check("状态在枚举内", rec["state"] in B.STATES, rec["state"])
    s.check("coverage = n/expected", rec["coverage"] == round(5200 / 5225, 4),
            str(rec["coverage"]))
    s.check("stale_days 为交易日", rec["stale_days"] == 1, str(rec["stale_days"]))
    s.check("partial 默认 False", rec["partial"] is False)
    absent = B.asset_record(B.DELISTED, now=NOW, present=False)
    s.check("absent 记录字段仍齐全", needed <= set(absent), str(sorted(absent)))
    s.check("absent 的 as_of/stale 为 None",
            absent["as_of"] is None and absent["stale_days"] is None)
    status = B.build_status({B.ADJ: rec, "not_an_asset": rec}, now=NOW)
    s.check("_schema/generated_at/assets 齐备",
            status["_schema"] == 1 and bool(status["generated_at"])
            and set(status["assets"]) == {B.ADJ})
    s.check("generated_at 带时区且可解析",
            datetime.datetime.fromisoformat(status["generated_at"]).tzinfo is not None,
            status["generated_at"])


# ---------------------------------------------------------------------------
# 4) 索引重建
# ---------------------------------------------------------------------------
def _check_rebuild(s: Suite) -> None:
    s.section("4/13 索引重建（缺失才扫描）")
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)
        result, status, indexes = _run_fixture(s, td)
        after = _snapshot(td)

        adj = indexes["adj"]
        s.check("adj 索引字段与设计一致", set(adj) == set(B.ADJ_INDEX_FIELDS),
                str(sorted(adj)))
        s.check("adj 索引 n_files=2", adj["n_files"] == 2, str(adj["n_files"]))
        s.check("adj 索引 expected=3（来自 stock_daily 非 bj）",
                adj["expected"] == 3, str(adj["expected"]))
        s.check("adj 索引 last/min 日期",
                adj["last_date"] == "2026-12-09" and adj["min_date"] == "2026-12-07",
                f'{adj["last_date"]}~{adj["min_date"]}')
        s.check("adj 索引 coverage", adj["coverage"] == 0.6667, str(adj["coverage"]))
        s.check("adj 索引 quarantined=2", adj["quarantined"] == 2, str(adj["quarantined"]))
        s.check("adj 索引 generated_at 注入时钟",
                adj["generated_at"].startswith("2026-12-10T18:20:00"), adj["generated_at"])

        dl = indexes["delisted"]
        s.check("delisted 索引字段与设计一致",
                set(dl) == set(B.DELISTED_INDEX_FIELDS), str(sorted(dl)))
        s.check("delisted 索引 n_codes=2", dl["n_codes"] == 2, str(dl["n_codes"]))
        s.check("delisted 索引 last_date", dl["last_date"] == "2026-12-06", str(dl["last_date"]))
        s.check("delisted 索引 n_bad=1", dl["n_bad"] == 1, str(dl["n_bad"]))
        s.check("delisted 索引 n_gap_flagged=1",
                dl["n_gap_flagged"] == 1, str(dl["n_gap_flagged"]))

        s.check("状态文件含四资产", set(status["assets"]) == set(B.ASSETS),
                str(sorted(status["assets"])))
        a = status["assets"][B.ADJ]
        s.check("adj 状态 ok / as_of / last_run",
                a["state"] == "ok" and a["as_of"] == "2026-12-09"
                and a["last_run"] == "2026-12-10T01:28:37", str(a))
        s.check("adj 状态 coverage=2/3", a["coverage"] == 0.6667, str(a["coverage"]))
        dstate = status["assets"][B.DELISTED]
        s.check("delisted 状态 ok / n_files=2 / coverage=2/3",
                dstate["state"] == "ok" and dstate["n_files"] == 2
                and dstate["coverage"] == 0.6667, str(dstate))
        s.check("delisted as_of 取名单刷新时间（非行情末日）",
                dstate["as_of"] == "2026-12-10", str(dstate["as_of"]))
        s.check("hist 状态 ok（as_of 2026-12-01，9 天 ≤45）",
                status["assets"][B.SECTOR_HIST]["state"] == "ok",
                str(status["assets"][B.SECTOR_HIST]))
        s.check("hist coverage 取 meta.coverage_2015",
                status["assets"][B.SECTOR_HIST]["coverage"] == 0.9973)
        s.check("cons 状态 stale（as_of 2026-10-01，70 天 >45）",
                status["assets"][B.SECTOR_CONS]["state"] == "stale",
                str(status["assets"][B.SECTOR_CONS]))
        s.check("状态 generated_at 注入时钟",
                status["generated_at"].startswith("2026-12-10T18:20:00"),
                status["generated_at"])
        s.check("用本地交易日历", result["calendar_source"] == "local_cache",
                result["calendar_source"])

        added = set(after) - set(before)
        s.check("只新增状态与两个索引（不改既有文件）",
                added == {B.STATUS_NAME, f"{B.ADJ}/{B.ADJ_INDEX_NAME}",
                          f"{B.DELISTED}/{B.DELISTED_INDEX_NAME}"}, str(sorted(added)))
        changed = [rel for rel in before if after.get(rel) != before[rel]]
        s.check("既有数据文件零改动（内容逐字节）", not changed, str(changed[:3]))
        s.check("非 CSV 文件未被删", (td / B.ADJ / "README.txt").exists())
        s.check("写盘清单=状态+2 索引", len(result["wrote"]) == 3, str(result["wrote"]))


# ---------------------------------------------------------------------------
# 5) 有效索引不覆盖 / 损坏或残缺索引重建
# ---------------------------------------------------------------------------
def _check_index_reuse(s: Suite) -> None:
    s.section("5/13 有效索引不覆盖 / 坏索引重建")
    with temp_dir() as td:
        _make_fixture(td)
        B.run(data_dir=td, now=NOW)
        idx_path = td / B.ADJ / B.ADJ_INDEX_NAME
        dl_path = td / B.DELISTED / B.DELISTED_INDEX_NAME
        custom = {"n_files": 99, "expected": 3, "last_date": "2026-12-08",
                  "min_date": "2024-01-02", "coverage": 0.5,
                  "generated_at": "2026-01-01T00:00:00+08:00", "quarantined": 7}
        text = json.dumps(custom, ensure_ascii=False)
        idx_path.write_text(text, encoding="utf-8")
        dl_custom = {"n_codes": 88, "last_date": "2026-12-01",
                     "generated_at": "2026-01-01T00:00:00+08:00",
                     "n_bad": 5, "n_gap_flagged": 6}
        dl_text = json.dumps(dl_custom, ensure_ascii=False)
        dl_path.write_text(dl_text, encoding="utf-8")
        # 索引之后又新落了一个 csv：有效索引优先，不应触发 5000+ 文件重扫
        _write_csv(td / B.ADJ / "sh600002.csv", ["2026-12-10"])

        result = B.run(data_dir=td, now=NOW)
        status = json.loads((td / B.STATUS_NAME).read_text(encoding="utf-8"))
        s.check("有效 adj 索引不覆盖", idx_path.read_text(encoding="utf-8") == text)
        s.check("有效 delisted 索引不覆盖", dl_path.read_text(encoding="utf-8") == dl_text)
        s.check("有效索引被复用（不重扫新文件）",
                status["assets"][B.ADJ]["n_files"] == 99,
                str(status["assets"][B.ADJ]["n_files"]))
        s.check("复用索引的 as_of/coverage 来自索引",
                status["assets"][B.ADJ]["as_of"] == "2026-12-08"
                and status["assets"][B.ADJ]["coverage"] == 0.5)
        s.check("复用 delisted 索引", status["assets"][B.DELISTED]["n_files"] == 88,
                str(status["assets"][B.DELISTED]["n_files"]))
        s.check("复用时不写索引（只写状态）",
                [p for p in result["wrote"] if p.endswith(B.STATUS_NAME)]
                == result["wrote"], str(result["wrote"]))

        idx_path.write_text("{oops", encoding="utf-8")
        with _quiet():
            B.run(data_dir=td, now=NOW)
        repaired = json.loads(idx_path.read_text(encoding="utf-8"))
        s.check("损坏索引被扫描重建", repaired["n_files"] == 3, str(repaired))
        s.check("重建索引字段合法", set(repaired) == set(B.ADJ_INDEX_FIELDS))

        dl_path.write_text(json.dumps({"n_codes": "bad"}), encoding="utf-8")
        B.run(data_dir=td, now=NOW)
        dl_repaired = json.loads(dl_path.read_text(encoding="utf-8"))
        s.check("残缺 delisted 索引重建", set(dl_repaired) == set(B.DELISTED_INDEX_FIELDS)
                and dl_repaired["n_codes"] == 2, str(dl_repaired))

    with temp_dir() as td:
        # 回归（2026-12-16 修复）：索引自报超期且文件在索引生成后推进 -> 必须重建取真值，
        # 否则 base_assets stale 告警随交易日只增不减、永不自愈（本次修复的真实故障）
        _make_fixture(td)
        stale_text = json.dumps({
            "n_files": 99, "expected": 3, "last_date": "2026-12-03",
            "min_date": "2024-01-02", "coverage": 0.5,
            "generated_at": "2026-01-01T00:00:00+08:00", "quarantined": 7,
        }, ensure_ascii=False)
        stale_path = td / B.ADJ / B.ADJ_INDEX_NAME
        stale_path.write_text(stale_text, encoding="utf-8")
        result = B.run(data_dir=td, now=NOW)
        status = json.loads((td / B.STATUS_NAME).read_text(encoding="utf-8"))
        repaired = json.loads(stale_path.read_text(encoding="utf-8"))
        s.check("超期索引+文件已推进 -> 重建", repaired["n_files"] == 2
                and repaired["last_date"] == "2026-12-09", str(repaired))
        s.check("重建后状态回 ok（告警自愈）",
                status["assets"][B.ADJ]["state"] == "ok"
                and status["assets"][B.ADJ]["as_of"] == "2026-12-09",
                str(status["assets"][B.ADJ]))
        s.check("重建原因写入 note", "扫描重建" in status["assets"][B.ADJ]["note"],
                status["assets"][B.ADJ]["note"])

    with temp_dir() as td:
        # 回归：索引自报超期但生成后文件未变 -> 复用（上次扫描即真值，
        # 真实滞后时避免逐时重扫；超期状态本身不被掩盖）
        _make_fixture(td)
        kept_text = json.dumps({
            "n_files": 88, "expected": 3, "last_date": "2026-12-03",
            "min_date": "2024-01-02", "coverage": 0.5,
            "generated_at": "2026-12-10T18:20:00+08:00", "quarantined": 7,
        }, ensure_ascii=False)
        kept_path = td / B.ADJ / B.ADJ_INDEX_NAME
        kept_path.write_text(kept_text, encoding="utf-8")
        old_ts = datetime.datetime.fromisoformat("2026-12-10T10:00:00+08:00").timestamp()
        for fp in sorted((td / B.ADJ).glob("*.csv")):
            os.utime(fp, (old_ts, old_ts))
        result = B.run(data_dir=td, now=NOW)
        status = json.loads((td / B.STATUS_NAME).read_text(encoding="utf-8"))
        s.check("超期索引+文件未变 -> 复用不重扫",
                status["assets"][B.ADJ]["n_files"] == 88,
                str(status["assets"][B.ADJ]))
        s.check("复用不掩盖真实超期", status["assets"][B.ADJ]["state"] == "stale",
                str(status["assets"][B.ADJ]))
        s.check("复用不重写 adj 索引",
                kept_path.read_text(encoding="utf-8") == kept_text
                and not any(p.startswith(f"{B.ADJ}/") for p in result["wrote"]),
                str(result["wrote"]))


# ---------------------------------------------------------------------------
# 6) dry-run 零写盘
# ---------------------------------------------------------------------------
def _check_dry_run(s: Suite) -> None:
    s.section("6/13 --dry-run 不写任何文件")
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)
        result = B.run(dry_run=True, data_dir=td, now=NOW)
        after = _snapshot(td)
        s.check("dry-run 文件树/内容零变化", before == after,
                str(sorted(set(after) - set(before))))
        s.check("dry-run 标记为真且 wrote 为空",
                result["dry_run"] is True and result["wrote"] == [], str(result["wrote"]))
        s.check("dry-run 仍算出完整状态",
                set(result["status"]["assets"]) == set(B.ASSETS))
        s.check("dry-run 报告待写索引",
                len(result["pending_indexes"]) == 2, str(result["pending_indexes"]))
        s.check("dry-run 不创建状态文件", not (td / B.STATUS_NAME).exists())
        s.check("dry-run 不创建 adj 索引", not (td / B.ADJ / B.ADJ_INDEX_NAME).exists())
        s.check("dry-run 不创建 delisted 索引",
                not (td / B.DELISTED / B.DELISTED_INDEX_NAME).exists())

    with temp_dir() as empty:
        before = _snapshot(empty)
        result = B.run(dry_run=True, data_dir=empty, now=NOW)
        s.check("空目录 dry-run 不建目录", _snapshot(empty) == before == {})
        s.check("空目录 dry-run 四资产 absent",
                {r["state"] for r in result["status"]["assets"].values()}
                == {B.STATE_ABSENT})
        rc = _main_quiet(["--dry-run", "--data-dir", str(empty),
                          "--now", "2026-12-10T18:20:00"])
        s.check("空目录 CLI --dry-run 退出 0", rc == 0, str(rc))


# ---------------------------------------------------------------------------
# 7) 无 data / 半成品 data：unknown/absent，不崩
# ---------------------------------------------------------------------------
def _check_missing_data(s: Suite) -> None:
    s.section("7/13 无 data / 半成品 data：不崩、不猜")
    with temp_dir() as td:
        rc = _main_quiet(["--status", "--data-dir", str(td),
                          "--now", "2026-12-10T18:20:00"])
        status = B.load_status(td)
        s.check("空 data --status 退出 0", rc == 0, str(rc))
        s.check("空 data 仍写状态文件", isinstance(status, dict), str(type(status)))
        s.check("空 data 四资产 absent",
                status is not None and all(r["state"] == B.STATE_ABSENT
                                           for r in status["assets"].values()),
                str(status))
        s.check("状态可读回且 schema 正确",
                status is not None and status["_schema"] == B.SCHEMA)

    with temp_dir() as td:
        (td / B.ADJ).mkdir(parents=True)
        (td / B.DELISTED).mkdir(parents=True)
        result = B.run(data_dir=td, now=NOW)
        states = {k: v["state"] for k, v in result["status"]["assets"].items()}
        s.check("空产物目录 -> unknown（有目录无 CSV）",
                states[B.ADJ] == B.STATE_UNKNOWN and states[B.DELISTED] == B.STATE_UNKNOWN,
                str(states))
        s.check("空产物不写空索引",
                not (td / B.ADJ / B.ADJ_INDEX_NAME).exists()
                and not (td / B.DELISTED / B.DELISTED_INDEX_NAME).exists())
        s.check("空产物 note 说明未写索引",
                "未写空索引" in result["status"]["assets"][B.ADJ]["note"],
                result["status"]["assets"][B.ADJ]["note"])

    with temp_dir() as td:
        _write(td / B.SECTOR_FILES[B.SECTOR_HIST], "{oops")
        with _quiet():
            result = B.run(dry_run=True, data_dir=td, now=NOW)
        s.check("损坏的 sector json -> error",
                result["status"]["assets"][B.SECTOR_HIST]["state"] == B.STATE_ERROR,
                str(result["status"]["assets"][B.SECTOR_HIST]))
        s.check("缺失 sector cons -> absent",
                result["status"]["assets"][B.SECTOR_CONS]["state"] == B.STATE_ABSENT)

    with temp_dir() as td:
        _write_json(td / B.SECTOR_FILES[B.SECTOR_HIST], {"hist": {}})
        with _quiet():
            result = B.run(dry_run=True, data_dir=td, now=NOW)
        rec = result["status"]["assets"][B.SECTOR_HIST]
        s.check("缺 meta.as_of -> unknown 且说明原因",
                rec["state"] == B.STATE_UNKNOWN and "as_of" in rec["note"], str(rec))

    with temp_dir() as td:
        # 退市池 as_of 用名单刷新时间：行情末日再新，名单 70 天没刷也算 stale
        _write_json(td / B.DELISTED / "list.json", {
            "meta": {"as_of": "2026-10-01 00:00:00"},
            "members": {"600001": {"delist_date": "2009-12-29", "exchange": "sh"}},
        })
        _write_csv(td / B.DELISTED / "sh600001.csv", ["2026-12-06"])
        with _quiet():
            result = B.run(dry_run=True, data_dir=td, now=NOW)
        rec = result["status"]["assets"][B.DELISTED]
        s.check("delisted 新鲜度按名单刷新时间判定",
                rec["state"] == B.STATE_STALE and rec["as_of"] == "2026-10-01"
                and rec["stale_days"] == 70, str(rec))


# ---------------------------------------------------------------------------
# 8) 只读 AST 断言（不删不网）
# ---------------------------------------------------------------------------
def _check_readonly_ast(s: Suite) -> None:
    s.section("8/13 只读 AST：无删除/移动/网络调用（维护仅子进程复用 builder）")
    path = Path(B.__file__)
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden_calls = {"unlink", "rmtree", "remove", "rmdir", "rename"}
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name) else "")
        if name in forbidden_calls:
            hits.append(f"L{node.lineno}:{name}")
    s.check("生产模块无删除/移动调用", not hits, str(hits[:5]))

    # open() 只允许读模式：数据文件不允许被本模块写入
    write_modes: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "open"):
            continue
        mode = node.args[1].value if len(node.args) > 1 and isinstance(
            node.args[1], ast.Constant) else "r"
        if any(ch in str(mode) for ch in "wax+"):
            write_modes.append(f"L{node.lineno}:{mode}")
    s.check("open() 全为只读模式", not write_modes, str(write_modes))

    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module.split(".")[0])
    # subprocess 是 Phase 2 维护通道（跑现有 builder），不算采集；网络库仍必须为空
    network = modules & {"akshare", "requests", "urllib", "urllib3", "http",
                         "socket"}
    s.check("生产模块不 import 网络库", not network, str(sorted(network)))

    # 维护通道：只经 logstamp 子进程调现有 builder，输出直通控制台，不 shell、不 capture
    popen_lines = [f"L{n.lineno}" for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and isinstance(n.func.value, ast.Name)
                   and n.func.value.id == "subprocess" and n.func.attr == "Popen"]
    s.check("只用 subprocess.Popen 启动 builder", len(popen_lines) == 1, str(popen_lines))
    s.check("builder 命令经 workbench.logstamp 启动",
            '"workbench.logstamp"' in src)
    s.check("不起 shell / 不 capture 子进程输出",
            "shell=True" not in src and "capture_output" not in src)
    for module in ("workbench.pipeline.build_adj_close",
                   "workbench.pipeline.build_delisted",
                   "workbench.pipeline.build_sector_hist"):
        s.check(f"维护命令引用现有 builder：{module}", module in src)

    s.check("生产模块只经 core.atomic_write_text 落盘",
            "atomic_write_text" in modules or "atomic_write_text" in src)
    s.check("生产模块路径在授权写范围内", path.name == "base_assets.py"
            and path.parent.name == "entry", str(path))


# ---------------------------------------------------------------------------
# 9) 真实 data 只读探针（无数据 SKIP）
# ---------------------------------------------------------------------------
def _check_real_data(s: Suite) -> None:
    s.section("9/13 真实 data 只读扫描（本地有数据时）")
    real = ROOT / "data"
    adj_dir = real / B.ADJ
    if not (adj_dir.is_dir() and any(adj_dir.glob("*.csv"))):
        print("  SKIP  真实 data 只读扫描（本地无 data/stock_daily_adj）")
        return

    def stat_of(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    watch = (real / B.STATUS_NAME, adj_dir / B.ADJ_INDEX_NAME,
             real / B.DELISTED / B.DELISTED_INDEX_NAME)
    before = [stat_of(p) for p in watch]
    result = B.scan(real, now=NOW)  # scan 只读；写盘只发生在 run
    after = [stat_of(p) for p in watch]
    s.check("真实 data 可扫描且四资产齐全",
            set(result["status"]["assets"]) == set(B.ASSETS))
    s.check("scan 不改状态/索引文件", before == after, str(zip(before, after)))
    adj_rec = result["status"]["assets"][B.ADJ]
    s.check("真实 adj 扫描结果自洽",
            adj_rec["n_files"] is None or adj_rec["n_files"] > 0, str(adj_rec))


# ---------------------------------------------------------------------------
# 10) run_due 到期判定（纯函数，注入 now/status）
# ---------------------------------------------------------------------------
def _status_with(last_run: dict[str, str | None] | None = None) -> dict:
    """构造最小合法状态对象；last_run[key]='YYYY-MM-DD' 表示该资产当天已成功跑过。"""
    last_run = last_run or {}
    assets: dict[str, dict] = {}
    for key in B.ASSETS:
        day = last_run.get(key)
        assets[key] = {
            "state": B.STATE_OK, "as_of": "2026-12-09", "stale_days": 0,
            "last_run": f"{day}T08:00:00" if day else None,
            "n_files": 1, "coverage": 1.0, "partial": False, "note": "",
            "max_lag_days": B.MAX_LAG[key], "lag_unit": B.LAG_UNIT[key],
        }
    return {"_schema": B.SCHEMA, "generated_at": "2026-12-10T18:20:00+08:00",
            "assets": assets}


def _names(tasks) -> list[str]:
    return [t["name"] for t in tasks]


def _check_due_plan(s: Suite) -> None:
    s.section("10/13 run_due 到期判定（设计 §5.1，纯函数）")
    # 周四（普通工作日）：18:10 前不跑，18:10 后跑 adj 增量
    s.check("周四 17:00 未到期",
            B.due_tasks(datetime.datetime(2026, 12, 10, 17, 0)) == [])
    s.check("周四 18:09 未到期",
            B.due_tasks(datetime.datetime(2026, 12, 10, 18, 9)) == [])
    s.check("周四 18:10 到期 adj 增量",
            _names(B.due_tasks(NOW)) == [B.TASK_ADJ_INCREMENTAL],
            str(_names(B.due_tasks(NOW))))
    s.check("周四 18:10 已跑过（last_run=今天）不再跑",
            B.due_tasks(NOW, status=_status_with({B.ADJ: "2026-12-10"})) == [])
    s.check("状态缺失按未跑过处理（到期即跑）",
            _names(B.due_tasks(NOW, status=None)) == [B.TASK_ADJ_INCREMENTAL])
    s.check("状态损坏按未跑过处理（不静默放过）",
            _names(B.due_tasks(NOW, status={"oops": 1})) == [B.TASK_ADJ_INCREMENTAL])

    # 周六：10:10 前不跑；10:10 后 delisted + adj 全量修复（与增量互斥）
    s.check("周六 09:00 未到期",
            B.due_tasks(datetime.datetime(2026, 12, 12, 9, 0)) == [])
    sat = _names(B.due_tasks(SAT))
    s.check("周六 10:10 到期 delisted + adj_full",
            sat == [B.TASK_DELISTED, B.TASK_ADJ_FULL], str(sat))
    s.check("周六不重复排 adj 增量", B.TASK_ADJ_INCREMENTAL not in sat, str(sat))
    s.check("周六 delisted 已跑则只补 adj_full",
            _names(B.due_tasks(SAT, status=_status_with(
                {B.DELISTED: "2026-12-12"}))) == [B.TASK_ADJ_FULL])
    s.check("周六全部跑过则无任务",
            B.due_tasks(SAT, status=_status_with(
                {B.DELISTED: "2026-12-12", B.ADJ: "2026-12-12"})) == [])
    late = _names(B.due_tasks(datetime.datetime(2026, 12, 12, 18, 20)))
    s.check("周六错过 10:10（晚间开机）补周任务且不排增量",
            late == [B.TASK_DELISTED, B.TASK_ADJ_FULL], str(late))

    # 月首周六：加 sector（hist/cons 都要今天跑过才算完成）
    first = _names(B.due_tasks(SAT_FIRST))
    s.check("月首周六 10:10 加 sector",
            first == [B.TASK_DELISTED, B.TASK_ADJ_FULL, B.TASK_SECTOR], str(first))
    s.check("非月首周六不加 sector", B.TASK_SECTOR not in _names(B.due_tasks(SAT)))
    s.check("月首周六 sector 已跑（hist+cons 都有 last_run）不再跑",
            B.TASK_SECTOR not in _names(B.due_tasks(SAT_FIRST, status=_status_with({
                B.DELISTED: "2026-12-05", B.ADJ: "2026-12-05",
                B.SECTOR_HIST: "2026-12-05", B.SECTOR_CONS: "2026-12-05"}))))
    s.check("月首周六 sector 只跑了一半仍到期",
            _names(B.due_tasks(SAT_FIRST, status=_status_with({
                B.DELISTED: "2026-12-05", B.ADJ: "2026-12-05",
                B.SECTOR_HIST: "2026-12-05"}))) == [B.TASK_SECTOR])

    # 命令拼接：经 logstamp 起现有 builder，参数与设计对应
    cmd = B.task_command(B.TASKS[B.TASK_ADJ_FULL])
    s.check("adj 全量修复命令 = logstamp + build_adj_close --repair",
            cmd[1:] == ["-m", "workbench.logstamp",
                        "workbench.pipeline.build_adj_close", "--repair"], str(cmd))
    s.check("任务超时统一 5400s",
            all(t["timeout"] == B.TASK_TIMEOUT for t in B.TASKS.values()))
    s.check("sector 任务同时维护 hist/cons",
            set(B.TASKS[B.TASK_SECTOR]["keys"]) == {B.SECTOR_HIST, B.SECTOR_CONS})
    s.check("adj 两个任务都维护 stock_daily_adj",
            all(B.TASKS[n]["keys"] == (B.ADJ,)
                for n in (B.TASK_ADJ_INCREMENTAL, B.TASK_ADJ_FULL)))

    # _merge_override：失败只升 partial，不把 stale 降成 ok、不覆盖 note
    stale = {"state": B.STATE_STALE, "stale_days": 9, "partial": False, "note": "旧"}
    B._merge_override(stale, {"partial": True, "note": "run_due 失败"})
    s.check("失败叠加不覆盖 stale",
            stale["state"] == B.STATE_STALE and stale["partial"] is True
            and "run_due 失败" in stale["note"], str(stale))
    ok_rec = {"state": B.STATE_OK, "stale_days": 0, "partial": False, "note": ""}
    B._merge_override(ok_rec, {"partial": True, "note": "boom"})
    s.check("ok + 失败 -> partial", ok_rec["state"] == B.STATE_PARTIAL, str(ok_rec))


# ---------------------------------------------------------------------------
# 11) run_due 执行 / 独立锁 / 失败不删旧（注入 runner，零网络）
# ---------------------------------------------------------------------------
def _check_run_due_exec(s: Suite) -> None:
    s.section("11/13 run_due 执行 / 独立锁 / 失败不删旧")
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)
        calls: list[str] = []

        def runner(task):
            calls.append(task["name"])
            return {"ok": True, "rc": 0, "duration_s": 0.0}

        with _quiet():
            result = B.run_due(NOW, data_dir=td, runner=runner)
        s.check("到期任务被执行", calls == [B.TASK_ADJ_INCREMENTAL], str(calls))
        s.check("返回 ran/busy/due 字段",
                result["ran"] == [B.TASK_ADJ_INCREMENTAL]
                and result["busy"] is False
                and result["due"] == [B.TASK_ADJ_INCREMENTAL], str(result)[:300])
        s.check("执行后写状态与索引",
                (td / B.STATUS_NAME).is_file()
                and any(p.endswith(B.STATUS_NAME) for p in result["wrote"]),
                str(result["wrote"]))
        # fixture 的 _manifest 已登记 adj 今天采集（last_run=今天）-> 同日不重复跑
        with _quiet():
            again = B.run_due(NOW, data_dir=td, runner=runner)
        s.check("同日已成功（last_run=今天）不重复执行",
                again["due"] == [] and again["ran"] == [] and len(calls) == 1,
                f"{again['due']} / {calls}")
        after = _snapshot(td)
        added = set(after) - set(before)
        changed = [rel for rel in before if after.get(rel) != before[rel]]
        s.check("既有数据零改动（只新增状态/索引/锁）", not changed, str(changed[:3]))
        s.check("新增文件 = 状态 + 两个索引 + 独立锁",
                added == {B.STATUS_NAME, f"{B.ADJ}/{B.ADJ_INDEX_NAME}",
                          f"{B.DELISTED}/{B.DELISTED_INDEX_NAME}", B.LOCK_NAME},
                str(sorted(added)))
        status = json.loads((td / B.STATUS_NAME).read_text(encoding="utf-8"))
        s.check("执行后状态可读且 adj ok",
                status["assets"][B.ADJ]["state"] == B.STATE_OK,
                str(status["assets"][B.ADJ]))

    # 失败注入：rc != 0 不抛、不删旧数据、状态标 partial
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)

        def boom(task):
            return {"ok": False, "rc": 2, "error": "模拟源超时"}

        with _quiet():
            result = B.run_due(NOW, data_dir=td, runner=boom)
        after = _snapshot(td)
        changed = [rel for rel in before if after.get(rel) != before[rel]]
        s.check("失败不抛异常（继续写状态/日志）",
                result["ran"] == [B.TASK_ADJ_INCREMENTAL]
                and result["results"][B.TASK_ADJ_INCREMENTAL]["ok"] is False,
                str(result)[:300])
        s.check("失败不删/不改旧数据", not changed, str(changed[:3]))
        s.check("失败后旧文件全部仍在", all((td / rel).is_file() for rel in before))
        rec = json.loads((td / B.STATUS_NAME).read_text(
            encoding="utf-8"))["assets"][B.ADJ]
        s.check("失败状态标 partial 且 note 记录原因",
                rec["state"] == B.STATE_PARTIAL and rec["partial"] is True
                and "模拟源超时" in rec["note"], str(rec))

    # runner 自身抛异常：同样被捕获（维护失败不得影响站点）
    with temp_dir() as td:
        _make_fixture(td)

        def raiser(task):
            raise RuntimeError("runner 炸了")

        with _quiet():
            result = B.run_due(NOW, data_dir=td, runner=raiser)
        rec = result["results"][B.TASK_ADJ_INCREMENTAL]
        s.check("runner 抛异常被捕获并写 error",
                rec["ok"] is False and "runner 炸了" in rec["error"], str(rec))

    # 写状态失败（磁盘/权限）：保留旧状态，不向上抛
    with temp_dir() as td:
        _make_fixture(td)
        with patched(B, run=lambda **kw: (_ for _ in ()).throw(OSError("disk full"))):
            with _quiet():
                result = B.run_due(NOW, data_dir=td,
                                   runner=lambda task: {"ok": True, "rc": 0})
        s.check("写状态失败不向上抛（保留旧状态）",
                result.get("status_error", "").startswith("OSError: disk full"),
                str(result.get("status_error")))

    # 锁冲突：另一实例在维护 -> busy，不执行、零写盘
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)

        def must_not_call(task):
            raise AssertionError("锁冲突时不得执行任务")

        with patched(B, try_lock=lambda p: None):
            with _quiet():
                result = B.run_due(NOW, data_dir=td, runner=must_not_call)
        s.check("锁冲突返回 busy 且不执行",
                result["busy"] is True and result["ran"] == []
                and result["due"] == [B.TASK_ADJ_INCREMENTAL], str(result)[:300])
        s.check("锁冲突零写盘（不建状态/索引）", _snapshot(td) == before)

    # dry-run：不取锁、不执行、零写盘
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)
        with _quiet():
            result = B.run_due(NOW, data_dir=td, dry_run=True, runner=must_not_call)
        s.check("dry-run 报告到期任务与命令",
                result["dry_run"] is True and len(result["planned"]) == 1
                and result["planned"][0]["cmd"][2:] == [
                    "workbench.logstamp", "workbench.pipeline.build_adj_close"],
                str(result.get("planned")))
        s.check("dry-run 零写盘且不建锁",
                _snapshot(td) == before and not (td / B.LOCK_NAME).exists())

    # 未到期：零写盘、不执行
    with temp_dir() as td:
        _make_fixture(td)
        _write_json(td / B.STATUS_NAME, _status_with({B.ADJ: "2026-12-10"}))
        before = _snapshot(td)
        with _quiet():
            result = B.run_due(NOW, data_dir=td, runner=must_not_call)
        s.check("未到期不执行且零写盘",
                result["due"] == [] and result["ran"] == [] and _snapshot(td) == before,
                str(result["due"]))


# ---------------------------------------------------------------------------
# 12) --due CLI（dry-run 零写盘 / 退出码 0）
# ---------------------------------------------------------------------------
def _check_due_cli(s: Suite) -> None:
    s.section("12/13 --due CLI（--now 注入 / dry-run 零写盘）")
    with temp_dir() as td:
        _make_fixture(td)
        before = _snapshot(td)
        rc = _main_quiet(["--due", "--dry-run", "--data-dir", str(td),
                          "--now", "2026-12-10T18:20:00"])
        s.check("--due --dry-run 退出 0", rc == 0, str(rc))
        s.check("--due --dry-run 零写盘", _snapshot(td) == before)
        s.check("--due --dry-run 不创建锁/状态",
                not (td / B.LOCK_NAME).exists() and not (td / B.STATUS_NAME).exists())
        rc = _main_quiet(["--due", "--dry-run", "--data-dir", str(td),
                          "--now", "2026-12-10T17:00:00"])
        s.check("未到档期 --due --dry-run 仍退出 0", rc == 0, str(rc))
    with temp_dir() as td:
        rc = _main_quiet(["--due", "--dry-run", "--data-dir", str(td)])
        s.check("空 data 目录 --due --dry-run 不崩", rc == 0, str(rc))
        s.check("空 data 目录 --due --dry-run 不建目录",
                not any(td.iterdir()))


# ---------------------------------------------------------------------------
# 13) start_site 调度钩子（静态断言，不实际跑站点）
# ---------------------------------------------------------------------------
def _calls_in(stmts) -> list[ast.Call]:
    out: list[ast.Call] = []
    for stmt in stmts:
        out.extend(n for n in ast.walk(stmt) if isinstance(n, ast.Call))
    return out


def _is_named_call(node: ast.Call, name: str) -> bool:
    return isinstance(node.func, ast.Name) and node.func.id == name


def _is_attr_call(node: ast.Call, attr: str) -> bool:
    return isinstance(node.func, ast.Attribute) and node.func.attr == attr


def _check_start_site_hook(s: Suite) -> None:
    s.section("13/13 start_site 调度钩子（静态断言，不实际跑站点）")
    path = ROOT / "workbench" / "entry" / "start_site.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}

    helper = funcs.get("_run_base_assets_due")
    s.check("提供 _run_base_assets_due best-effort 包装", helper is not None)
    if helper is None:
        return
    run_due_calls = [c for c in _calls_in(helper.body) if _is_attr_call(c, "run_due")]
    s.check("包装内调用 base_assets.run_due()", len(run_due_calls) == 1,
            str(len(run_due_calls)))
    catches = [n for n in ast.walk(helper) if isinstance(n, ast.ExceptHandler)
               and (n.type is None
                    or (isinstance(n.type, ast.Name) and n.type.id == "Exception"))]
    s.check("包装内 try/except 吞异常（不阻塞站点）", bool(catches),
            f"{len(catches)} handler")
    s.check("异常只写日志（包装内无 raise）",
            not [n for n in ast.walk(helper) if isinstance(n, ast.Raise)])

    kick = funcs.get("_kick_base_assets_due")
    s.check("提供 _kick_base_assets_due 线程入口", kick is not None)
    if kick is not None:
        thread_ok = False
        for node in ast.walk(kick):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "Thread"):
                continue
            kws = {kw.arg: kw.value for kw in node.keywords}
            target = kws.get("target")
            daemon = kws.get("daemon")
            if (isinstance(target, ast.Name) and target.id == "_run_base_assets_due"
                    and isinstance(daemon, ast.Constant) and daemon.value is True):
                thread_ok = True
        s.check("底座维护在 daemon 线程跑（不阻塞主线程）", thread_ok)

    sched = funcs.get("scheduled_refresh")
    s.check("scheduled_refresh 存在", sched is not None)
    if sched is not None:
        kick_calls = [c for c in _calls_in(sched.body) if _is_named_call(c, "_kick_base_assets_due")]
        s.check("定时增量后触发一次 _kick", len(kick_calls) == 1, str(len(kick_calls)))
        finally_ok = False
        for node in ast.walk(sched):
            if (isinstance(node, ast.Try) and _calls_in(node.finalbody)
                    and any(_is_named_call(c, "_kick_base_assets_due")
                            for c in _calls_in(node.finalbody))):
                finally_ok = True
        s.check("钩子在 finally 里触发（增量异常也触发）", finally_ok)
    s.check("钩子只在定时路径调用（启动路径不阻塞）",
            len([c for c in ast.walk(tree)
                 if isinstance(c, ast.Call) and _is_named_call(c, "_kick_base_assets_due")]) == 1)
    s.check("run_due 仅在包装内调用一次", src.count("run_due(") == 1,
            str(src.count("run_due(")))

    # 顶层 import 不引入 base_assets（延迟到钩子内，启动更快）
    top_modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            top_modules.add(node.module)
        elif isinstance(node, ast.Import):
            top_modules.update(a.name for a in node.names)
    s.check("base_assets 延迟导入（不加重站点启动）",
            "workbench.entry.base_assets" not in top_modules, str(sorted(top_modules)))
    s.check("--no-schedule 仍控制调度器",
            'schedule = "--no-schedule" not in argv' in src
            and "if schedule:\n        start_scheduler(only=only)" in src)


def main() -> int:
    s = Suite("base assets contract (W3 Phase 0+2)")
    _check_constants(s)
    _check_stale(s)
    _check_schema(s)
    _check_rebuild(s)
    _check_index_reuse(s)
    _check_dry_run(s)
    _check_missing_data(s)
    _check_readonly_ast(s)
    _check_real_data(s)
    _check_due_plan(s)
    _check_run_due_exec(s)
    _check_due_cli(s)
    _check_start_site_hook(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
