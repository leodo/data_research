# -*- coding: utf-8 -*-
"""模块引导冷启动 / P0-P1 回归测试。

覆盖上一轮 review 修掉的 7 个缺陷，全部为独立断言：
  P0-1 新 clone（空 data/）边际量 327MB < 500MB 仍必须 consent（请求数超标）
  P0-2 data/ 清单缺失时入库默认清单可 fallback，且判定为需 consent
  P0-3 POST 无 Origin / 跨站 Origin 一律 403；同源放行
  P1-1 行业映射陈旧会重抓、失败沿用旧缓存
  P1-2 股票数下界单一常量，三处引用一致
  P1-3 catalog 刷新失败不再被静默吞掉
  P1-4 陈旧 running 状态被判为 error 而非无限轮询

运行：python -m tests.module_coldstart
"""
from __future__ import annotations

import datetime
import io
import json

from tests._harness import Suite, patched, temp_dir


class _H:
    """最小 handler：够 handle_api 用，不发真实网络。"""

    def __init__(self, path: str, origin: str = "", body: bytes = b""):
        self.path = path
        self.headers = {"Origin": origin} if origin else {}
        self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None
        self.sent: dict[str, str] = {}

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.sent[k] = v

    def end_headers(self):
        pass


def main() -> int:
    s = Suite("module coldstart / P0-P1")

    s.section("1/7 P0-1 新 clone 边际量小但仍需 consent")
    from workbench.pipeline import build_module_catalog as cat
    with temp_dir() as empty:
        with patched(cat, DATA=empty):
            m = cat.build()["modules"][0]
        s.check("空 data 边际体积 <500MB", m["marginal_mb"] < 500, str(m["marginal_mb"]))
        s.check("空 data 请求数 >500", m["est_requests"] > 500, str(m["est_requests"]))
        s.check("仍判定需 consent", m["consent_required"] is True)
        s.check("体积与请求数双超才更严", m["marginal_mb"] > 0 and m["est_requests"] > 0)

    s.section("2/7 P0-2 入库默认清单可冷启动 fallback")
    default_path = cat.DEFAULT_OUT
    s.check("默认清单随代码入库存在", default_path.exists(), str(default_path))
    d = json.loads(default_path.read_text(encoding="utf-8"))
    dm = d["modules"][0]
    s.check("默认清单标记需 consent", dm["consent_required"] is True)
    s.check("默认清单所有资产视为缺失", all(not a["present"] for a in dm["assets"]))
    s.check("默认清单体积按最坏估计", dm["marginal_mb"] > 300, str(dm["marginal_mb"]))
    s.check("默认清单与注册表同 id", dm["id"] == cat.MODULES[0]["id"])

    s.section("3/7 P0-3 POST 同源 Origin 强制校验")
    from workbench.services import module_build as mb
    body = b'{"id":"sector"}'
    with patched(mb, _current=None):
        h = _H("/api/module/build", origin="", body=body)
        mb.handle_api(h, "POST")
        s.check("无 Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/build", origin="http://evil.example", body=body)
        mb.handle_api(h, "POST")
        s.check("跨站 Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/build", origin="null", body=body)
        mb.handle_api(h, "POST")
        s.check("null Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/status?id=sector", origin="")
        mb.handle_api(h, "GET")
        s.check("只读 GET 无 Origin 仍可用", h.status == 200, str(h.status))

    s.section("4/7 P1-1 行业映射陈旧检测")
    from workbench.pipeline import build_sector_cons as cons
    today = datetime.date(2026, 12, 10)
    s.check("无缓存视为陈旧", cons.is_stale(None, today))
    s.check("新缓存不陈旧",
            not cons.is_stale({"meta": {"as_of": "2026-12-09 00:00:00"}}, today))
    old = {"meta": {"as_of": "2026-11-01 00:00:00"}}
    s.check("超 7 天视为陈旧", cons.is_stale(old, today))
    s.check("坏 as_of 视为陈旧", cons.is_stale({"meta": {}}, today))
    # 真实行为：陈旧缓存 + 重抓失败 → 沿用旧缓存（源不可达不丢历史）
    stale = {"meta": {"as_of": "2026-11-01 00:00:00", "n_codes": 4902}}
    def boom():
        raise RuntimeError("源不可达")
    with patched(cons, load=lambda: stale, fetch=boom):
        got = cons.ensure()
    s.check("重抓失败沿用旧缓存", got is stale)
    src = __import__("pathlib").Path(cons.__file__).read_text(encoding="utf-8")
    s.check("ensure 有沿用旧缓存分支", "沿用旧缓存" in str(src))
    s.check("陈旧检测接入 ensure", "is_stale(cached)" in str(src))

    s.section("5/7 P1-2 股票数下界单一常量")
    from workbench.config import STOCK_FULL_CODES
    s.check("下界=5400", STOCK_FULL_CODES == 5400, str(STOCK_FULL_CODES))
    s.check("catalog 引用共享常量",
            cat.ASSETS["stock_daily"]["expect_files"] == STOCK_FULL_CODES)
    mod_src = __import__("pathlib").Path(
        "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    cons_src = __import__("pathlib").Path(cons.__file__).read_text(encoding="utf-8")
    s.check("sector module 引用共享常量", "STOCK_FULL_CODES" in mod_src)
    s.check("行业映射引用共享常量", "STOCK_FULL_CODES" in cons_src)
    s.check("不再硬编码 4000", "< 4000" not in mod_src and "< 4000" not in cons_src)

    s.section("6/7 P1-3 catalog 刷新失败传播")
    crowd_src = __import__("pathlib").Path(
        "workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("刷新调用无 try 包裹", "try:" not in crowd_src.split("refresh_catalog()")[0][-120:])
    s.check("不再静默吞刷新异常", "刷新模块清单失败" not in crowd_src)

    s.section("7/7 P1-4 陈旧 running 状态重置")
    with temp_dir() as td:
        fake_status = td / "status.json"
        fake_status.write_text(json.dumps({
            "state": "running", "module": "sector", "progress": 35,
            "updated_at": "2026-12-01 00:00:00",
        }), encoding="utf-8")
        with patched(mb, STATUS=fake_status, _current=None):
            h = _H("/api/module/status?id=sector")
            mb.handle_api(h, "GET")
            out = json.loads(h.wfile.getvalue())
        s.check("陈旧 running 被判 error", out["state"] == "error", str(out))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
