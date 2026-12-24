# -*- coding: utf-8 -*-
"""W4 docs_contract：文档里的计数/集合/链接与代码实测对账（只查会随代码变化的量）。

原则
----
1. 正则提取稳定短语，不解析 Markdown AST；错误信息带原文片段，便于定位。
2. 期望值一律来自代码实测（PAGES / STEPS / CHECKLIST 标题），不手写常量。
3. 历史叙述（如“旧实现只有全跑 22 步”）显式豁免并注明原因，不允许静默跳过。
4. 零网络；研究文档新鲜度节需要 data/trial_log.json（存在性缺失时降级跳过不红）。

运行：python -m tests.docs_contract
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from tests._harness import Suite
from workbench.entry.start_site import BY_KEY as STEPS_BY_KEY
from workbench.entry.start_site import STEPS
from workbench.pages import PAGES

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
README = ROOT / "README.md"
OPERATIONS = DOCS / "OPERATIONS.md"
INDEX = DOCS / "INDEX.md"
CHECKLIST = DOCS / "research" / "CHECKLIST.md"
PLAN = DOCS / "research" / "RESEARCH_PLAN_V3.md"
RESEARCH_INDEX = DOCS / "research" / "INDEX.md"
RESEARCH_DIR = DOCS / "research"
TRIAL_LOG = ROOT / "data" / "trial_log.json"

# 相对链接：普通链接与图片链接；只取目标，标题/锚点后处理。
LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*([^)\s]+)")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")


def _snippet(text: str, start: int, end: int, pad: int = 28) -> str:
    a = max(0, start - pad)
    b = min(len(text), end + pad)
    return "…" + text[a:b].replace("\n", " ") + "…"


def _line_no(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _line_at(text: str, pos: int) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:] if end < 0 else text[start:end]


def _counted(s: Suite, label: str, text: str, matches, expected: int) -> None:
    """对一组数字声明逐个断言 == expected，报错带原文片段。"""
    if not matches:
        s.check(f"{label} 存在", False, "未找到计数短语")
        return
    for m in matches:
        number = int(m.group(1))
        s.check(f"{label} {number} == {expected}", number == expected,
                _snippet(text, m.start(), m.end()))


def _check_readme(s: Suite) -> None:
    s.section("1/6 README 页面/DAG/页面表")
    text = README.read_text(encoding="utf-8")
    pages_total, steps_total = len(PAGES), len(STEPS)

    _counted(s, "README 页面数", text,
             list(re.finditer(r"(\d+)\s*个页面", text)), pages_total)
    _counted(s, "README DAG 步数", text,
             list(re.finditer(r"DAG\s*(\d+)\s*步", text)), steps_total)
    _counted(s, "README 步数", text,
             list(re.finditer(r"(\d+)\s*步", text)), steps_total)
    _counted(s, "README app.css 共用页数", text,
             list(re.finditer(r"(\d+)\s*页共用", text)), pages_total)
    from tools.doc_stats import stats
    _counted(s, "README pipeline 脚本数", text,
             list(re.finditer(r"(\d+)\s*个 pipeline 脚本", text)),
             stats()["pipeline_scripts"])

    rows = re.findall(r"^\|\s*[^|]+\|\s*`http://localhost:8040/", text, re.M)
    s.check(f"README 页面表行数 {len(rows)} == {pages_total}",
            len(rows) == pages_total, str(len(rows)))
    missing = [p.path for p in PAGES
               if f"http://localhost:8040/{p.path}" not in text]
    s.check("README 页面表覆盖全部页面", not missing, str(missing))


def _check_operations(s: Suite) -> None:
    s.section("2/6 OPERATIONS 步数与页面就绪口径")
    text = OPERATIONS.read_text(encoding="utf-8")
    steps_total = len(STEPS)
    review_depends = len(STEPS_BY_KEY["review"].depends)

    matches = list(re.finditer(r"(\d+)\s*个步骤|(\d+)\s*步", text))
    s.check("OPERATIONS 含步数计数", bool(matches), "未找到“N 个步骤 / N 步”")
    for m in matches:
        number = int(m.group(1) or m.group(2))
        line = _line_at(text, m.start())
        snippet = _snippet(text, m.start(), m.end())
        if "旧实现" in line or "旧版" in line:
            # 2026-11-24 之前的旧编排（22 步），属于历史叙述，不随 STEPS 变化；
            # 只允许它保持“不是当前步数”，以免有人把历史数字当成当前口径。
            s.check(f"OPERATIONS 旧实现段落按历史口径豁免（{number} 步）",
                    number != steps_total,
                    f"历史段落不应等于当前 STEPS={steps_total}；{snippet}")
            continue
        if "依赖" in text[max(0, m.start() - 6):m.start()]:
            s.check(f"OPERATIONS 依赖步数 {number} == review.depends {review_depends}",
                    number == review_depends, snippet)
            continue
        s.check(f"OPERATIONS 总步数 {number} == STEPS {steps_total}",
                number == steps_total, snippet)

    pairs = re.findall(r"([a-z_]+)→([a-z0-9_]+\.json)", text)
    expected = {p.key: p.artifact for p in PAGES if p.gated}
    s.check("OPERATIONS 含页面就绪映射", bool(pairs), "未找到 “页面→产物” 列表")
    s.check("OPERATIONS 页面就绪条目无重复", len(pairs) == len(dict(pairs)),
            str(len(pairs)))
    s.check("OPERATIONS 页面就绪映射 == gated 页面",
            dict(pairs) == expected,
            f"文档={dict(pairs)}；注册表={expected}")
    # 进度条形态 [n/N] 与「数据准备中 n/N」也必须等于当前步数
    for m in re.finditer(r"\[n/(\d+)\]|数据准备中\s*\d+/(\d+)", text):
        number = int(m.group(1) or m.group(2))
        s.check(f"OPERATIONS 进度分母 {number} == STEPS {steps_total}",
                number == steps_total, _snippet(text, m.start(), m.end()))


def _check_index(s: Suite) -> None:
    s.section("3/6 INDEX 研究批次区间")
    text = INDEX.read_text(encoding="utf-8")
    checklist = CHECKLIST.read_text(encoding="utf-8")
    batches = [int(n) for n in re.findall(r"^##\s*R(\d+)\b", checklist, re.M)]
    s.check("research/CHECKLIST 有 R 批次标题", bool(batches), "未找到 “## R<n>”")
    if not batches:
        return
    first, latest = min(batches), max(batches)
    matches = list(re.finditer(r"R(\d+)\s*[–\-—]\s*R(\d+)", text))
    s.check("INDEX 含批次区间 R<n>–R<m>", bool(matches), "未找到 “R0–R17” 形式")
    for m in matches:
        got = (int(m.group(1)), int(m.group(2)))
        s.check(f"INDEX 批次区间 R{got[0]}–R{got[1]} == CHECKLIST R{first}–R{latest}",
                got == (first, latest), _snippet(text, m.start(), m.end()))


def _check_links(s: Suite) -> None:
    s.section("4/6 docs 相对链接存在（http 除外）")
    files = sorted(DOCS.rglob("*.md"))
    s.check("docs/ 下有 Markdown 文档", bool(files), str(DOCS))
    total = 0
    for md in files:
        text = md.read_text(encoding="utf-8")
        bad: list[str] = []
        for m in LINK_RE.finditer(text):
            raw = m.group(1).strip()
            if not raw or raw.startswith("#"):
                continue
            if SCHEME_RE.match(raw) or raw.startswith("//"):
                continue
            target = raw
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            target = unquote(target.split("#", 1)[0])
            if not target:
                continue
            total += 1
            if not (md.parent / target).exists():
                # 2026-12-25 CI 无数据适配：生成产物链接在 CI 全新 clone 中无法校验时跳过——
                # ① 根整体缺失（runtime/ 未入库）；② 生成产物后缀（.png 图表/.log 日志）缺失
                # （research/ 有 50 个跟踪 md 但图表产物不入库）；③ data/ 链接且 data/research
                # 树缺失（CI data/ 仅 trial_log.json）。本地各产物存在时仍照旧断言，不放宽生产门禁。
                _rel_parts = None
                try:
                    _rel_parts = (md.parent / target).resolve().relative_to(ROOT.resolve()).parts
                except (OSError, ValueError):
                    pass
                if _rel_parts and _rel_parts[0] in ("data", "research", "runtime"):
                    _root = ROOT / _rel_parts[0]
                    _suffix = Path(*_rel_parts).suffix.lower()
                    if (not _root.exists()
                            or _suffix in (".png", ".log")
                            or (_rel_parts[0] == "data" and not (ROOT / "data" / "research").exists())):
                        continue
                bad.append(f"L{_line_no(text, m.start())} {_snippet(text, m.start(), m.end())}")
        rel = md.relative_to(ROOT).as_posix()
        s.check(f"{rel} 相对链接存在", not bad, "; ".join(bad[:6]))
    s.check("docs 相对链接总数 > 0", total > 0, str(total))


def _check_research_docs(s: Suite) -> None:
    """研究文档新鲜度：trial_log T_V3_* 条目 ↔ PLAN §5 总报告 ↔ §2 总览 ↔ INDEX 覆盖四方对账。

    2026-12-17 补：P2c 行缺失曾无门禁捕获（人工补齐），本节把该盲区固化为断言。
    trial_log.json 缺失时降级跳过（不红），与其余节口径一致。
    """
    s.section("5/6 研究文档新鲜度（trial_log ↔ PLAN §5/§2 ↔ INDEX）")
    if not TRIAL_LOG.exists():
        s.check("trial_log.json 缺失降级跳过", True, str(TRIAL_LOG))
        return
    try:
        entries = json.loads(TRIAL_LOG.read_text(encoding="utf-8"))["entries"]
    except (OSError, ValueError, KeyError) as e:
        s.check("trial_log.json 可解析", False, f"{type(e).__name__}: {e}")
        return
    v3_ids = sorted({str(e.get("id", "")) for e in entries
                     if str(e.get("id", "")).startswith("T_V3_")})
    s.check("trial_log 含 T_V3_* 条目", bool(v3_ids), str(v3_ids))
    # failure_mode 分类学断言（2026-12-17 混杂审计层 1）：每条 T_V3_* 必须有 failure_mode
    # 且取值在枚举内；data_confounded/method_artifact/power_insufficient 必须有 confounder_detail。
    FM_ENUM = {"true_null", "data_confounded", "method_artifact",
               "power_insufficient", "regime_dependent", "not_applicable"}
    FM_DETAIL_REQUIRED = {"data_confounded", "method_artifact", "power_insufficient"}
    fm_bad, detail_bad = [], []
    for e in entries:
        eid = str(e.get("id", ""))
        if not eid.startswith("T_V3_"):
            continue
        fm = e.get("failure_mode")
        if fm not in FM_ENUM:
            fm_bad.append((eid, fm))
        elif fm in FM_DETAIL_REQUIRED and not str(e.get("confounder_detail", "")).strip():
            detail_bad.append(eid)
    s.check("T_V3_* 条目 failure_mode 在枚举内", not fm_bad, str(fm_bad[:5]))
    s.check("data_confounded/method_artifact/power_insufficient 必有 confounder_detail",
            not detail_bad, str(detail_bad[:5]))
    plan_text = PLAN.read_text(encoding="utf-8") if PLAN.exists() else ""
    s.check("RESEARCH_PLAN_V3.md 存在", bool(plan_text), str(PLAN))
    idx_text = RESEARCH_INDEX.read_text(encoding="utf-8") if RESEARCH_INDEX.exists() else ""
    s.check("research/INDEX.md 存在", bool(idx_text), str(RESEARCH_INDEX))
    if not plan_text:
        return
    # §5 总报告表覆盖每个 T_V3_* id（按 token 变体匹配：T_V3_P2B→P2b、T_V3_STOPRULE→STOPRULE）
    sec5 = plan_text.split("## 5.")[1].split("## 6.")[0] if "## 5." in plan_text else ""
    s.check("PLAN §5 总报告节存在", bool(sec5))
    missing5 = []
    sec5_lower = sec5.lower()
    for i in v3_ids:
        token = i.split("T_V3_", 1)[1]
        # 大小写不敏感 + 下划线前缀匹配：T_V3_P2C_XSECT_Z 等子实验 id 的 base token（p2c）
        # 应被主阶段行覆盖；逐前缀检查任一命中即视为覆盖
        tl = token.lower()
        # base token（首个下划线前）匹配主阶段行；子实验 id（P2C_XSECT_Z）由主阶段行 P2c 覆盖
        base = tl.split("_", 1)[0]
        if base not in sec5_lower:
            missing5.append(i)
    s.check("PLAN §5 总报告覆盖全部 T_V3_* id", not missing5, str(missing5))
    # §2 阶段总览表含扩展行 P2b/P2c/P10（防总览表滞后于 §5）
    sec2 = plan_text.split("## 2.")[1].split("## 3.")[0] if "## 2." in plan_text else ""
    for token in ("P2b", "P2c", "P10"):
        s.check(f"PLAN §2 总览含 {token} 行", token in sec2, token)
    # INDEX 表覆盖全部 T_V3_* id（字面 id 列）
    missing_idx = [i for i in v3_ids if i not in idx_text]
    s.check("INDEX.md 覆盖全部 T_V3_* id", not missing_idx, str(missing_idx))
    # INDEX 引用的阶段文档文件存在
    refs = sorted(set(re.findall(r"V3_P\d+[A-Za-z_]*\.md", idx_text)))
    missing_files = [r for r in refs if not (RESEARCH_DIR / r).exists()]
    s.check("INDEX 引用的 V3_P*.md 文件存在", not missing_files, str(missing_files))
    # trial_log 重复 id 必须在 INDEX 披露节显式登记（append-only 历史不动，但碰撞必须可见）
    dup = [k for k, c in Counter(str(e.get("id", "")) for e in entries).items() if c > 1]
    if dup:
        disclosed = all(d in idx_text for d in dup)
        s.check("trial_log 重复 id 已在 INDEX 披露", disclosed, str(dup))


def main() -> int:
    s = Suite("docs contract")
    _check_readme(s)
    _check_operations(s)
    _check_index(s)
    _check_links(s)
    _check_research_docs(s)
    s.section("6/6 汇总")
    s.check("所有被覆盖文档存在",
            all(p.exists() for p in (README, OPERATIONS, INDEX, CHECKLIST, PLAN, RESEARCH_INDEX)),
            str([p.name for p in (README, OPERATIONS, INDEX, CHECKLIST, PLAN, RESEARCH_INDEX) if not p.exists()]))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
