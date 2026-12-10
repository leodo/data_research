# -*- coding: utf-8 -*-
"""实验管理：预登记 spec、稳定 hash、manifest、run id。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §8。纪律：

* spec 是**入库**的 JSON；运行前算 ``spec_sha1``，运行后改 spec 只能标 exploratory；
* ``data_sha1`` 来自 Panel.hash()，同一份输入重跑必须同 hash；
* manifest 记录 git/python/n_tests/n_gated，方便复现与审计；
* 不在本模块跑检验、不写产物（那是 runner/report 的事）。
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

from workbench.paths import ROOT


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha1_of(obj) -> str:
    return hashlib.sha1(canonical_json(obj).encode("utf-8")).hexdigest()


def git_sha() -> str:
    """本地 git HEAD；取不到就写空串，不阻塞研究。"""
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, encoding="utf-8", timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_run_id(name: str) -> str:
    return f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{name}"


@dataclass(frozen=True)
class Hypothesis:
    key: str
    sign: int
    horizon: int
    min_effect_pp: float
    kind: str = "odds"          # odds | ic | event
    transform: str = "pct_exp"  # pct_exp | pct_r250 | ...
    tail: str = "high"          # event: high | low
    note: str = ""

    def __post_init__(self):
        if not self.key:
            raise ValueError("hypothesis.key 不能为空")
        if self.sign not in (-1, 1):
            raise ValueError(f"{self.key}: sign 只能是 -1/1（无方向请别登记）")
        if self.horizon <= 0:
            raise ValueError(f"{self.key}: horizon 必须为正")
        if self.kind not in ("odds", "ic", "event"):
            raise ValueError(f"{self.key}: kind 只能是 odds/ic/event")
        if self.tail not in ("high", "low"):
            raise ValueError(f"{self.key}: tail 只能是 high/low")
        if self.min_effect_pp < 0:
            raise ValueError(f"{self.key}: min_effect_pp 不能为负")
        if not self.transform:
            raise ValueError(f"{self.key}: transform 不能为空")


@dataclass(frozen=True)
class ExperimentSpec:
    name: str
    as_of: str
    hypotheses: tuple[Hypothesis, ...]
    benchmark: str = "hs300"
    transform: str = "pct_exp"
    n_boot: int = 4000
    min_blocks: int = 30
    min_balance: float = 0.5
    alpha: float = 0.05
    preregistered_at: str = ""
    author: str = ""
    note: str = ""
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.name or not self.name.strip():
            raise ValueError("experiment.name 不能为空")
        if not self.hypotheses:
            raise ValueError("experiment 至少一个 hypothesis")
        seen = set()
        for h in self.hypotheses:
            k = (h.key, h.horizon, h.kind)
            if k in seen:
                raise ValueError(f"重复 hypothesis：{k}")
            seen.add(k)
        if self.n_boot < 200:
            raise ValueError("n_boot 太小，至少 200")
        if self.min_blocks < 4:
            raise ValueError("min_blocks 太小")
        if not 0 < self.min_balance <= 1:
            raise ValueError("min_balance 必须在 (0, 1]")

    @property
    def series(self) -> list[str]:
        return sorted({h.key for h in self.hypotheses})

    @property
    def horizons(self) -> list[int]:
        return sorted({h.horizon for h in self.hypotheses})

    @property
    def preregistered(self) -> bool:
        return bool(self.preregistered_at.strip())

    def canonical(self) -> dict:
        return {
            "name": self.name, "as_of": self.as_of,
            "benchmark": self.benchmark, "transform": self.transform,
            "n_boot": self.n_boot, "min_blocks": self.min_blocks,
            "min_balance": self.min_balance, "alpha": self.alpha,
            "hypotheses": [asdict(h) for h in sorted(
                self.hypotheses, key=lambda x: (x.key, x.horizon, x.kind))],
            "preregistered_at": self.preregistered_at, "author": self.author,
            "note": self.note, "extra": self.extra,
        }

    def sha1(self) -> str:
        return sha1_of(self.canonical())

    @classmethod
    def from_json(cls, path) -> "ExperimentSpec":
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
        hs = tuple(Hypothesis(**h) for h in obj.get("hypotheses") or [])
        return cls(
            name=obj["name"], as_of=obj["as_of"], hypotheses=hs,
            benchmark=obj.get("benchmark", "hs300"),
            transform=obj.get("transform", "pct_exp"),
            n_boot=int(obj.get("n_boot", 4000)),
            min_blocks=int(obj.get("min_blocks", 30)),
            min_balance=float(obj.get("min_balance", 0.5)),
            alpha=float(obj.get("alpha", 0.05)),
            preregistered_at=obj.get("preregistered_at", ""),
            author=obj.get("author", ""), note=obj.get("note", ""),
            extra=obj.get("extra") or {},
        )


@dataclass
class Manifest:
    experiment: str
    spec_sha1: str
    data_sha1: str
    as_of: str
    git_sha: str
    python: str
    n_series: int
    n_cells: int
    n_tested: int
    n_gated: int
    n_verified: int
    family_q_min: float | None
    seed_policy: str
    preregistered: bool
    started_at: str
    finished_at: str = ""
    snapshot_sha256: str = ""       # W2：内容寻址输入快照；旧 manifest 无此字段
    mode: str = "confirmatory"      # W1：confirmatory / exploratory / legacy
    family: str = ""                # W1：所属试验族（specs/families.json）
    spec_registry_sha1: str = ""    # W1：运行前 specs/registry.json 内容 sha1
    preregistered_sha1: str = ""    # W1：锁定条目指纹（lock.entry_sha1）

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, obj: dict) -> "Manifest":
        """兼容读取旧 manifest JSON（缺 ``snapshot_sha256`` 等新字段时取默认值）。"""
        data = dict(obj or {})
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def make_manifest(spec: ExperimentSpec, *, data_sha1: str, n_cells: int,
                  n_tested: int, n_gated: int, n_verified: int,
                  family_q_min: float | None, started_at: str,
                  snapshot_sha256: str = "", mode: str = "confirmatory",
                  family: str = "", spec_registry_sha1: str = "",
                  preregistered_sha1: str = "") -> Manifest:
    return Manifest(
        experiment=spec.name, spec_sha1=spec.sha1(), data_sha1=data_sha1,
        as_of=spec.as_of, git_sha=git_sha(), python=platform.python_version(),
        n_series=len(spec.series), n_cells=n_cells, n_tested=n_tested,
        n_gated=n_gated, n_verified=n_verified, family_q_min=family_q_min,
        seed_policy="per-test sha1(experiment|key|kind|horizon)",
        preregistered=spec.preregistered, started_at=started_at,
        finished_at=utc_now(), snapshot_sha256=snapshot_sha256, mode=mode,
        family=family, spec_registry_sha1=spec_registry_sha1,
        preregistered_sha1=preregistered_sha1)
