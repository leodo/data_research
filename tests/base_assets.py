# -*- coding: utf-8 -*-
"""回测底座状态契约（W3 Phase 0）：状态 schema / 枚举 / stale / 索引 / dry-run / 只读。

全部零网络、零仓库 data 写入：合成样本都建在临时目录；真实 data 只做只读 scan 探针，
无数据时 SKIP。生产模块的「只读不删」用 AST 断言锁死。

运行：python -m tests.base_assets
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import io
import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.entry import base_assets as B

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.datetime(2026, 12, 10, 18, 20, 0)  # 周四（18:10 增量之后）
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
    s.section("1/9 常量与状态枚举")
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


# ---------------------------------------------------------------------------
# 2) stale_days 纯函数（注入 now / 日历）
# ---------------------------------------------------------------------------
def _check_stale(s: Suite) -> None:
    s.section("2/9 stale_days 纯函数（注入 now/日历）")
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
    s.section("3/9 状态记录 / 状态文件 schema")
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
    s.section("4/9 索引重建（缺失才扫描）")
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
    s.section("5/9 有效索引不覆盖 / 坏索引重建")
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


# ---------------------------------------------------------------------------
# 6) dry-run 零写盘
# ---------------------------------------------------------------------------
def _check_dry_run(s: Suite) -> None:
    s.section("6/9 --dry-run 不写任何文件")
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
    s.section("7/9 无 data / 半成品 data：不崩、不猜")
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
    s.section("8/9 只读 AST：无删除/移动/网络调用")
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
    network = modules & {"akshare", "requests", "urllib", "urllib3", "http",
                         "socket", "shutil", "subprocess"}
    s.check("生产模块不 import 网络/删除库", not network, str(sorted(network)))
    s.check("生产模块只经 core.atomic_write_text 落盘",
            "atomic_write_text" in modules or "atomic_write_text" in src)
    s.check("生产模块路径在授权写范围内", path.name == "base_assets.py"
            and path.parent.name == "entry", str(path))


# ---------------------------------------------------------------------------
# 9) 真实 data 只读探针（无数据 SKIP）
# ---------------------------------------------------------------------------
def _check_real_data(s: Suite) -> None:
    s.section("9/9 真实 data 只读扫描（本地有数据时）")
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


def main() -> int:
    s = Suite("base assets contract (W3 Phase 0)")
    _check_constants(s)
    _check_stale(s)
    _check_schema(s)
    _check_rebuild(s)
    _check_index_reuse(s)
    _check_dry_run(s)
    _check_missing_data(s)
    _check_readonly_ast(s)
    _check_real_data(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
