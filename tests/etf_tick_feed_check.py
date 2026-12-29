# -*- coding: utf-8 -*-
"""ETF 逐笔净买入盘中服务：回填 / 补采 / 跨日 / 状态（合成腾讯帧，零网络）。

运行：python -m tests.etf_tick_feed_check
"""
from __future__ import annotations

from tests._harness import Suite, patched
import workbench.services.etf_tick_feed as M


def _raw(seq, date="20261229"):
    # 偶数 B、奇数 S；seq 0 为 B 10 手 / 100 元，之后按 seq 递增量级
    side = "B" if seq % 2 == 0 else "S"
    vol = 10 + seq
    amt = 100 * (10 + seq)
    clock = "09:%02d:%02d" % ((seq // 60) % 60, seq % 60)
    return f"{seq}/{clock}/2.421/0.000/{vol}/{amt}/{side}"


class Source:
    """模拟腾讯：items 按 seq 升序；fetch 返回 ≤cursor 的最新 100 笔（降序）。"""

    def __init__(self, n=250, date="20261229"):
        self.date = date
        self.items = [_raw(i, date) for i in range(n)]

    def fetch(self, tx_code, cursor=None, limit=100):
        pool = self.items if cursor is None else [x for x in self.items
                                                  if int(x.split("/")[0]) <= cursor]
        batch = pool[-limit:][::-1]
        return {"data": {"data": batch, "date": self.date}}


def main() -> int:
    s = Suite("etf tick feed check")
    s.check("tx code 沪深", M._tx_code("512100") == "sh512100")
    s.check("tx code 深市", M._tx_code("159919") == "sz159919")
    s.check("norm code", M._norm_code("sh512100") == "512100" and M._norm_code("999999") is None)

    src = Source(n=250)
    feed = M.EtfTickFeed()
    st = feed._get_state("512100")
    import workbench.config as cfg
    import tempfile as _tf
    from pathlib import Path as _P
    _tmp_cache = _P(_tf.mkdtemp()) / "etf_tick"  # 隔离 _snapshot，避免污染真实缓存
    with patched(M, _fetch_batch=src.fetch, CACHE_DIR=_tmp_cache), \
            patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
        feed._backfill_sync(st)
    exp_hand = sum((10 + i) if i % 2 == 0 else -(10 + i) for i in range(250))
    exp_amt = sum(100 * (10 + i) if i % 2 == 0 else -100 * (10 + i) for i in range(250))
    s.check("回填 n=250", len(st["points"]) == 250 and st["last_seq"] == 249, str(len(st["points"])))
    s.check("回填 final_hand", st["cum_hand"] == exp_hand, f"{st['cum_hand']} vs {exp_hand}")
    s.check("回填 final_amount", st["cum_amount"] == exp_amt, f"{st['cum_amount']} vs {exp_amt}")
    s.check("回填 status/date", st["status"] == "ready" and st["date"] == "20261229")
    s.check("回填首点 M 不计逻辑", st["points"][0] == ["09:00:00", 10, 1000, 1000, 10], str(st["points"][0]))
    # 毛成交额：每笔全计（B+S+M），首点 10 手×100 元
    s.check("回填首点累计成交额", st["points"][0][3] == 1000 and st["cum_turnover"] ==
            sum(100 * (10 + i) for i in range(250)), f"{st['points'][0]} cum_turnover={st['cum_turnover']}")

    # 补采：新增 11 笔（seq 250–260），只追加新笔
    src.items.extend(_raw(i) for i in range(250, 261))
    with patched(M, _fetch_batch=src.fetch, CACHE_DIR=_tmp_cache), \
            patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
        added = feed._catchup_sync(st)
    s.check("补采只追加 11 笔", added and len(st["points"]) == 261 and st["last_seq"] == 260,
            str(len(st["points"])))
    with patched(M, _fetch_batch=src.fetch, CACHE_DIR=_tmp_cache), \
            patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
        no_new = feed._catchup_sync(st)
    s.check("补采无新笔返回 False", no_new is False)

    # 跨日：日期变化 → 清零重拉
    src.date = "20261230"
    src.items = [_raw(i, "20261230") for i in range(10)]
    with patched(M, _fetch_batch=src.fetch, CACHE_DIR=_tmp_cache), \
            patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
        feed._catchup_sync(st)
    s.check("跨日清零重拉", st["date"] == "20261230" and len(st["points"]) == 10
            and st["last_seq"] == 9, f"{st['date']} n={len(st['points'])}")

    # 磁盘快照预载：内存空时读留档，再只补缺失段（不整天重拉）
    import json as _json
    import tempfile
    from pathlib import Path as _Path
    with tempfile.TemporaryDirectory() as td:
        cache_dir = _Path(td) / "etf_tick"
        (cache_dir / "20261229").mkdir(parents=True)
        (cache_dir / "20261229" / "512100.json").write_text(
            _json.dumps({"code": "512100", "date": "20261229", "last_seq": 9,
                         "last_time": "09:00:09",
                         "points": [["09:00:00", 10, 1000, 1000, 10],
                                    ["09:00:09", -9, -900, 1900, 19]]}, ensure_ascii=False),
            encoding="utf-8")
        fresh = M.EtfTickFeed()
        fst = fresh._get_state("512100")
        with patched(M, CACHE_DIR=cache_dir), patched(M, _fetch_batch=src.fetch), \
                patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
            fresh._sync_once(fst)  # src 仍为 20261230/10 笔 → 日期不一致兜底整天重拉
        s.check("快照预载后日期不一致重拉", fst["date"] == "20261230" and len(fst["points"]) == 10,
                f"{fst['date']} n={len(fst['points'])}")
    # 同日快照：最新批 last_seq 不超缓存 → 不追加，状态 ready（独立临时目录，避开上一子检查落盘）
    with tempfile.TemporaryDirectory() as td2:
        cache_dir2 = _Path(td2) / "etf_tick"
        (cache_dir2 / "20261229").mkdir(parents=True)
        (cache_dir2 / "20261229" / "512100.json").write_text(
            _json.dumps({"code": "512100", "date": "20261229", "last_seq": 9,
                         "last_time": "09:00:09",
                         "points": [["09:00:00", 10, 1000, 1000, 10],
                                    ["09:00:09", -9, -900, 1900, 19]]}, ensure_ascii=False),
            encoding="utf-8")
        src2 = Source(n=10)  # 20261229，seq 0–9
        fst2_feed = M.EtfTickFeed()
        fst2 = fst2_feed._get_state("512100")
        with patched(M, CACHE_DIR=cache_dir2), patched(M, _fetch_batch=src2.fetch), \
                patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
            fresh2 = fst2_feed._sync_once(fst2)
        s.check("快照预载同日不重拉", fresh2 is False and len(fst2["points"]) == 2
                and fst2["status"] == "ready" and fst2["cum_hand"] == -9
                and fst2["hi_hand"] == (10, "09:00:00") and fst2["lo_hand"] == (-9, "09:00:09"),
                f"n={len(fst2['points'])} status={fst2['status']} cum={fst2['cum_hand']}")

    # 历史快照（last_seq=-1，分钟精度）不参与实时预载：_sync_once 应整天重拉、cum 不叠加
    with tempfile.TemporaryDirectory() as td3:
        cache_dir3 = _Path(td3) / "etf_tick"
        (cache_dir3 / "20261229").mkdir(parents=True)
        (cache_dir3 / "20261229" / "512100.json").write_text(
            _json.dumps({"code": "512100", "date": "20261229", "last_seq": -1,
                         "last_time": "15:29",
                         "points": [["09:25", 10, 1000, 1000],
                                    ["15:29", -9, -900, 1900]]}, ensure_ascii=False),
            encoding="utf-8")
        src3 = Source(n=10)  # 20261229，seq 0–9
        fst3_feed = M.EtfTickFeed()
        fst3 = fst3_feed._get_state("512100")
        with patched(M, CACHE_DIR=cache_dir3), patched(M, _fetch_batch=src3.fetch), \
                patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
            fst3_feed._sync_once(fst3)
        s.check("历史快照不叠加整天重拉", len(fst3["points"]) == 10 and fst3["last_seq"] == 9
                and fst3["cum_hand"] == -5 and fst3["status"] == "ready",
                f"n={len(fst3['points'])} last_seq={fst3['last_seq']} cum={fst3['cum_hand']}")

    # 污染快照（历史段 4 元素 + 实时段 5 元素、last_seq>=0）也须整天重拉
    with tempfile.TemporaryDirectory() as td4:
        cache_dir4 = _Path(td4) / "etf_tick"
        (cache_dir4 / "20261229").mkdir(parents=True)
        (cache_dir4 / "20261229" / "512100.json").write_text(
            _json.dumps({"code": "512100", "date": "20261229", "last_seq": 9,
                         "last_time": "09:00:09",
                         "points": [["09:25", 10, 1000, 1000],
                                    ["09:00:09", -9, -900, 1900, 19]]}, ensure_ascii=False),
            encoding="utf-8")
        src4 = Source(n=10)  # 20261229，seq 0–9
        fst4_feed = M.EtfTickFeed()
        fst4 = fst4_feed._get_state("512100")
        with patched(M, CACHE_DIR=cache_dir4), patched(M, _fetch_batch=src4.fetch), \
                patched(cfg, ETF_TICK_BATCH_SLEEP=0.0):
            fst4_feed._sync_once(fst4)
        s.check("混合污染快照整天重拉", len(fst4["points"]) == 10 and fst4["last_seq"] == 9
                and fst4["cum_hand"] == -5 and fst4["status"] == "ready",
                f"n={len(fst4['points'])} last_seq={fst4['last_seq']} cum={fst4['cum_hand']}")

    # state()：不启 worker，返回缓存点
    feed._ensure_worker = lambda code: None
    payload = feed.state("512100", "amount")
    s.check("state 返回缓存", payload["ok"] and payload["n"] == 10 and payload["date"] == "20261230")
    s.check("state 未知代码", not feed.state("999999")["ok"])

    # 历史日：通达信合成行（price ×10、vol 手、buyorsell 0=B/1=S/其余 M）
    tdx_rows = [
        {"time": "09:25", "price": 24.21, "vol": 100, "buyorsell": 0},   # B +100 手
        {"time": "09:26", "price": 24.21, "vol": 40, "buyorsell": 1},    # S -40 手
        {"time": "09:27", "price": 24.21, "vol": 10, "buyorsell": 2},    # M 不计
        {"time": "09:28", "price": 24.21, "vol": 0, "buyorsell": 8},     # vol 0 过滤
    ]
    summ = M._history_summary("512100", "20261228", tdx_rows)
    s.check("历史 final_hand", summ["final_hand"] == 60, str(summ["final_hand"]))
    s.check("历史 final_amount", summ["final_amount"] == 14526,
            f"{summ['final_amount']} vs 14526")  # 净 60 手 × 2.421 元 × 100 股/手
    # 毛成交额：100+40+10 手全计 = 150 手 × 2.421 × 100
    s.check("历史 final_turnover", summ["final_turnover"] == 36315, str(summ["final_turnover"]))
    s.check("历史点数/过滤", len(summ["points"]) == 3, str(len(summ["points"])))
    s.check("历史首点", summ["points"][0] == ["09:25", 100, 24210, 24210, 100],
            str(summ["points"][0]))  # 100 手 × 2.421 × 100
    s.check("历史 hi/lo", summ["hi_hand"] == [100, "09:25"] and summ["lo_hand"] == [60, "09:26"],
            f"{summ['hi_hand']} {summ['lo_hand']}")
    s.check("历史日期校验", M._valid_date("20261228") and not M._valid_date("2026-12-28"))

    def fake_day(code, date, count=None):
        return [{"time": "15:29", "price": 24.21, "vol": 1, "buyorsell": 0}] if count else tdx_rows

    hist_feed = M.EtfTickFeed()
    with patched(M, _tdx_fetch_day=fake_day), patched(M, _tdx_day_has_data=lambda c, d: d in ("20261227", "20261229")):
        hp = hist_feed.state("512100", "amount", date="20261228")
        again = hist_feed.state("512100", "hand", date="20261228")  # 命中缓存
    s.check("历史 state", hp["ok"] and hp["history"] and hp["status"] == "ready" and hp["n"] == 3
            and hp["final_hand"] == 60, f"n={hp['n']} final={hp['final_hand']}")
    s.check("历史 prev/next", hp["prev_date"] == "20261227" and hp["next_date"] == "20261229",
            f"{hp['prev_date']} {hp['next_date']}")
    s.check("历史缓存命中", again["n"] == 3 and again["metric"] == "hand")
    s.check("历史非法日期", not hist_feed.state("512100", "amount", date="2026-12-28")["ok"])
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
