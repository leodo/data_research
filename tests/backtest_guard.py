# -*- coding: utf-8 -*-
"""回测消费者新鲜度守卫契约（W3 Phase 2）：状态读取 / assert_fresh / load_adj / 只读。

设计依据：docs/design/BACKTEST_BASE_OPS.md §3（新鲜度契约）、§6（消费者契约）、
§9（测试 4/9 条）、§10（伪造 stale 状态后必须拒绝）。

全部零网络、零仓库 data 写入：合成状态/CSV 都建在临时目录；真实 data 只读探针，
无状态文件时 SKIP。生产模块的只读性用 AST 断言锁死。

运行：python -m tests.backtest_guard
"""
from __future__ import annotations

import ast
import datetime
import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.backtest import base as G

ROOT = Path(__file__).resolve().parents[1]
ADJ = G.ADJ


# ---------------------------------------------------------------------------
# 合成 fixture
# ---------------------------------------------------------------------------
def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_json(path: Path, obj) -> None:
    _write(path, json.dumps(obj, ensure_ascii=False))


def _rec(key: str = ADJ, **over) -> dict:
    rec = {
        "state": "ok", "as_of": "2026-12-09", "stale_days": 1,
        "n_files": 5200, "expected": 5225, "coverage": 0.995,
        "last_run": "2026-12-10T18:20:00+08:00", "partial": False, "note": "",
        "max_lag_days": G.MAX_LAG[key], "lag_unit": "trading_day",
    }
    rec.update(over)
    return rec


def _status(assets: dict[str, dict] | None = None, **top) -> dict:
    if assets is None:
        assets = {key: _rec(key, stale_days=1, max_lag_days=G.MAX_LAG[key])
                  for key in G.ASSETS}
    obj = {"_schema": G.SCHEMA, "generated_at": "2026-12-10T18:20:00+08:00",
           "assets": assets}
    obj.update(top)
    return obj


def _write_status(root: Path, obj: dict) -> Path:
    path = root / G.STATUS_NAME
    _write_json(path, obj)
    return path


def _write_adj(root: Path, code: str = "sh600000") -> Path:
    path = root / G.ADJ_DIR / f"{code}.csv"
    _write(path, "date,close\n2026-12-09,1.0\n2026-12-10,1.1\n")
    return path


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _raises(fn, exc_type) -> Exception | None:
    try:
        fn()
    except exc_type as e:  # noqa: PERF203 - 测试里显式捕获目标异常
        return e
    return None


# ---------------------------------------------------------------------------
# 1) 状态文件缺失 / 损坏 / schema 不符 -> 明确报错（不静默）
# ---------------------------------------------------------------------------
def _check_read_status(s: Suite) -> None:
    s.section("1/6 状态文件缺失/损坏/schema 不符：明确报错")
    with temp_dir("wb_guard_") as td:
        err = _raises(lambda: G.read_status(data_dir=td), G.BaseAssetsStatusError)
        s.check("缺状态抛 BaseAssetsStatusError", err is not None)
        msg = str(err or "")
        s.check("缺状态报错含文件路径", G.STATUS_NAME in msg, msg[:200])
        s.check("缺状态报错给重建命令", "workbench.entry.base_assets" in msg, msg[:200])
        s.check("错误类型是 BaseAssetError 子类",
                isinstance(err, G.BaseAssetError))

        _write(td / G.STATUS_NAME, "{oops")
        err = _raises(lambda: G.read_status(data_dir=td), G.BaseAssetsStatusError)
        s.check("损坏 JSON 明确报错", err is not None and "不可读" in str(err), str(err)[:200])

        _write_json(td / G.STATUS_NAME, ["not", "an", "object"])
        err = _raises(lambda: G.read_status(data_dir=td), G.BaseAssetsStatusError)
        s.check("顶层非 object 明确报错", err is not None and "格式错误" in str(err),
                str(err)[:200])

        _write_json(td / G.STATUS_NAME, {"_schema": 99, "assets": {ADJ: _rec()}})
        err = _raises(lambda: G.read_status(data_dir=td), G.BaseAssetsStatusError)
        s.check("schema 版本不符明确报错", err is not None and "schema" in str(err),
                str(err)[:200])

        _write_json(td / G.STATUS_NAME, {"_schema": G.SCHEMA, "assets": {}})
        err = _raises(lambda: G.read_status(data_dir=td), G.BaseAssetsStatusError)
        s.check("assets 为空明确报错", err is not None and "assets" in str(err),
                str(err)[:200])

        obj = _status()
        _write_json(td / G.STATUS_NAME, obj)
        s.check("合法状态可读取", G.read_status(data_dir=td) == obj)
        s.check("status_path 指向 base_assets_status.json",
                G.status_path(td) == td / G.STATUS_NAME,
                str(G.status_path(td)))


# ---------------------------------------------------------------------------
# 2) assert_fresh：通过 / stale 拒绝 / 显式放宽 / error 拒绝
# ---------------------------------------------------------------------------
def _check_assert_fresh(s: Suite) -> None:
    s.section("2/6 assert_fresh：ok/partial 通过、stale 拒绝、放宽、error 拒绝")
    with temp_dir("wb_guard_") as td:
        def fresh(rec: dict, **kw) -> dict:
            _write_status(td, _status({ADJ: rec}))
            return G.assert_fresh(ADJ, **kw, data_dir=td)

        base = _rec(state="ok", stale_days=1, max_lag_days=3)
        out = fresh(base)
        s.check("ok 通过并返回记录", out["state"] == "ok", str(out)[:200])
        s.check("返回记录带实际限值 allow_stale_days=3",
                out["allow_stale_days"] == 3, str(out.get("allow_stale_days")))
        s.check("返回记录是副本（不改状态文件内容）",
                out is not base, "assert_fresh 修改了状态记录")

        out = fresh(_rec(state="partial", stale_days=2, max_lag_days=3))
        s.check("partial（未超期）通过", out["state"] == "partial")

        err = _raises(lambda: fresh(_rec(state="stale", stale_days=5, max_lag_days=3)),
                      G.StaleBaseError)
        s.check("stale 拒绝（StaleBaseError）", err is not None)
        msg = str(err or "")
        s.check("stale 报错含实际/允许天数", "5" in msg and "3" in msg, msg[:300])
        s.check("stale 报错给 allow_stale_days 出路",
                "allow_stale_days" in msg, msg[:300])

        out = fresh(_rec(state="stale", stale_days=5, max_lag_days=3),
                    allow_stale_days=7)
        s.check("显式放宽 allow_stale_days=7 通过",
                out["state"] == "stale" and out["allow_stale_days"] == 7,
                str(out)[:200])

        err = _raises(lambda: fresh(_rec(state="ok", stale_days=1, max_lag_days=3),
                                    allow_stale_days=0), G.StaleBaseError)
        s.check("显式收紧 allow_stale_days=0 拒绝", err is not None, str(err)[:200])

        err = _raises(lambda: fresh(_rec(state="error", as_of=None, stale_days=None)),
                      G.StaleBaseError)
        s.check("state=error 拒绝", err is not None and "error" in str(err), str(err)[:200])

        for state in ("absent", "unknown"):
            err = _raises(lambda st=state: fresh(_rec(state=st, as_of=None,
                                                      stale_days=None)),
                          G.StaleBaseError)
            s.check(f"state={state}（不可判定）拒绝", err is not None,
                    str(err)[:200])

        err = _raises(lambda: fresh(_rec(stale_days=None)), G.StaleBaseError)
        s.check("stale_days=None 拒绝（不静默放行）", err is not None, str(err)[:200])
        err = _raises(lambda: fresh(_rec(stale_days="x")), G.StaleBaseError)
        s.check("stale_days 非法类型拒绝", err is not None, str(err)[:200])
        err = _raises(lambda: fresh(_rec(stale_days=-1)), G.StaleBaseError)
        s.check("stale_days 负数拒绝", err is not None, str(err)[:200])

        _write_status(td, _status({ADJ: _rec()}))
        err = _raises(lambda: G.assert_fresh("not_an_asset", data_dir=td),
                      G.BaseAssetError)
        s.check("未登记 key 拒绝", err is not None and "未登记" in str(err), str(err)[:200])

        for bad in (-1, True, "7", 3.5):
            err = _raises(lambda v=bad: G.assert_fresh(
                ADJ, allow_stale_days=v, data_dir=td), ValueError)
            s.check(f"allow_stale_days={bad!r} 抛 ValueError", err is not None)


def _check_limit_source(s: Suite) -> None:
    s.section("3/6 默认限值来源：状态记录 max_lag_days 优先，缺省回落契约常量")
    s.check("契约常量与设计一致（adj=3 / 其余=45）",
            G.MAX_LAG == {ADJ: 3, "delisted": 45,
                          "sw_industry_hist": 45, "sw_industry_cons": 45},
            str(G.MAX_LAG))
    with temp_dir("wb_guard_") as td:
        # 记录自带更宽契约（例如未来 adj 放宽到 5）：默认按记录值判定
        _write_status(td, _status({ADJ: _rec(stale_days=4, max_lag_days=5)}))
        out = G.assert_fresh(ADJ, data_dir=td)
        s.check("默认限值用状态记录 max_lag_days=5", out["allow_stale_days"] == 5,
                str(out.get("allow_stale_days")))
        # 记录缺 max_lag_days：回落到 MAX_LAG（adj=3），4 天必须拒绝
        rec = _rec(stale_days=4)
        rec.pop("max_lag_days")
        _write_status(td, _status({ADJ: rec}))
        err = _raises(lambda: G.assert_fresh(ADJ, data_dir=td), G.StaleBaseError)
        s.check("记录缺 max_lag_days 时回落 3 并拒绝 4 天", err is not None,
                str(err)[:200])


# ---------------------------------------------------------------------------
# 4) load_adj：先守卫后读盘、路径安全、只读
# ---------------------------------------------------------------------------
def _check_load_adj(s: Suite) -> None:
    s.section("4/6 load_adj：先新鲜度守卫、路径安全、只读")
    with temp_dir("wb_guard_") as td:
        _write_status(td, _status())
        _write_adj(td)
        before = _snapshot(td)
        df = G.load_adj("sh600000", data_dir=td)
        s.check("load_adj 返回 DataFrame", len(df) == 2 and {"date", "close"} <= set(df),
                str(df)[:200])
        s.check("load_adj 只读（文件树零变化）", _snapshot(td) == before)

        # stale：守卫必须先于读文件（csv 不存在也应抛 StaleBaseError 而非 FileNotFoundError）
        with temp_dir("wb_guard_") as td2:
            _write_status(td2, _status({ADJ: _rec(state="stale", stale_days=9,
                                                 max_lag_days=3)}))
            err = _raises(lambda: G.load_adj("sh600000", data_dir=td2),
                          G.StaleBaseError)
            s.check("stale 先抛 StaleBaseError（不读文件）",
                    err is not None and not (td2 / G.ADJ_DIR / "sh600000.csv").exists(),
                    str(err)[:200])
            # 显式放宽后可继续（仍无文件 -> FileNotFoundError，证明守卫已放行）
            err = _raises(lambda: G.load_adj("sh600000", allow_stale_days=30,
                                             data_dir=td2), FileNotFoundError)
            s.check("显式放宽后放行到读文件（缺文件报 FileNotFoundError）",
                    err is not None and "缺文件" in str(err), str(err)[:200])

        with temp_dir("wb_guard_") as td3:
            _write_status(td3, _status())
            err = _raises(lambda: G.load_adj("sh600000", data_dir=td3),
                          FileNotFoundError)
            s.check("新鲜但缺文件给明确 FileNotFoundError",
                    err is not None and G.ADJ_DIR in str(err), str(err)[:200])

        with temp_dir("wb_guard_") as td4:
            _write_status(td4, _status())
            _write(td4 / G.ADJ_DIR / "sh600000.csv", "date\n2026-12-09\n")
            err = _raises(lambda: G.load_adj("sh600000", data_dir=td4),
                          G.BaseAssetError)
            s.check("CSV 缺 close 列明确报错", err is not None and "缺列" in str(err),
                    str(err)[:200])

        with temp_dir("wb_guard_") as td5:
            _write_status(td5, _status())
            for bad in ("../evil", "..\\evil", "sh60000", "sh6000000", "600000", ""):
                err = _raises(lambda c=bad: G.load_adj(c, data_dir=td5), ValueError)
                s.check(f"非法代码 {bad!r} 拒绝（防路径穿越）", err is not None)

        with temp_dir("wb_guard_") as td6:
            err = _raises(lambda: G.load_adj("sh600000", data_dir=td6),
                          G.BaseAssetsStatusError)
            s.check("load_adj 也会先要求状态文件", err is not None, str(err)[:200])


# ---------------------------------------------------------------------------
# 5) 只读 AST：无写盘/网络/删除调用
# ---------------------------------------------------------------------------
def _check_readonly_ast(s: Suite) -> None:
    s.section("5/6 守卫模块只读 AST（无写盘/网络/删除）")
    path = Path(G.__file__)
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"unlink", "rmtree", "remove", "rmdir", "rename", "replace",
                 "to_csv", "write_text", "write_bytes", "mkdir"}
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = (func.attr if isinstance(func, ast.Attribute)
                    else func.id if isinstance(func, ast.Name) else "")
            if name in forbidden:
                hits.append(f"L{node.lineno}:{name}")
    s.check("无删除/写盘调用", not hits, str(hits[:5]))

    write_modes = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "open"):
            mode = node.args[1].value if len(node.args) > 1 and isinstance(
                node.args[1], ast.Constant) else "r"
            if any(ch in str(mode) for ch in "wax+"):
                write_modes.append(f"L{node.lineno}:{mode}")
    s.check("无写模式 open", not write_modes, str(write_modes))
    s.check("不 import 网络/子进程库",
            not ({"akshare", "requests", "urllib", "urllib3", "http", "socket",
                  "subprocess"} & _import_roots(tree)), str(_import_roots(tree)))
    s.check("不落盘（无 atomic_write_text / write_json）",
            "atomic_write_text" not in src and "write_json_js" not in src)
    for fn in ("read_status", "assert_fresh", "load_adj"):
        s.check(f"{fn} 支持 data_dir 注入（测试/演练隔离）",
                f"def {fn}(" in src and "data_dir" in src)
    # 包入口 re-export 契约（回测脚本 from workbench.backtest import ... 可用）
    init_src = (ROOT / "workbench" / "backtest" / "__init__.py").read_text(encoding="utf-8")
    for name in ("assert_fresh", "load_adj", "read_status", "StaleBaseError",
                 "BaseAssetsStatusError", "MAX_LAG"):
        s.check(f"包入口导出 {name}", name in init_src)


def _import_roots(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.add(node.module.split(".")[0])
    return out


# ---------------------------------------------------------------------------
# 6) 真实状态只读探针（无状态文件 SKIP）
# ---------------------------------------------------------------------------
def _check_real_status(s: Suite) -> None:
    s.section("6/6 真实 base_assets_status.json 只读探针（本地有则验）")
    path = ROOT / "data" / G.STATUS_NAME
    if not path.is_file():
        print("  SKIP  真实底座状态（本地无 data/base_assets_status.json）")
        return
    st = path.stat()
    obj = G.read_status()
    s.check("真实状态可读且资产集合非空",
            isinstance(obj.get("assets"), dict) and bool(obj["assets"]), str(list(
                (obj.get("assets") or {}).keys())))
    s.check("读取不影响状态文件", path.stat().st_mtime_ns == st.st_mtime_ns
            and path.stat().st_size == st.st_size)
    for key in G.ASSETS:
        rec = (obj.get("assets") or {}).get(key)
        if not isinstance(rec, dict):
            continue
        s.check(f"真实状态 {key} 的 state 合法",
                rec.get("state") in ("ok", "stale", "partial", "error",
                                     "unknown", "absent"),
                str(rec.get("state")))
    s.check("真实状态 generated_at 可解析",
            isinstance(obj.get("generated_at"), str)
            and datetime.datetime.fromisoformat(obj["generated_at"]) is not None,
            str(obj.get("generated_at")))


def main() -> int:
    s = Suite("backtest guard contract (W3 Phase 2)")
    _check_read_status(s)
    _check_assert_fresh(s)
    _check_limit_source(s)
    _check_load_adj(s)
    _check_readonly_ast(s)
    _check_real_status(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
