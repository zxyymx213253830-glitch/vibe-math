#!/usr/bin/env python3
"""Script 2: Deterministic Grant-Logic, Traceability, Budget/Timeline Arithmetic & Reviewer-Readiness Auditor.

Audits a structured grant plan (/app/work/grant_plan.json) and/or proposal draft (.md/.tex)
against /app/work/grant_index.json and resources/grant_review_rubric.json:
  1. End-to-end closed traceability: Aim -> Work Package -> Method -> Milestone -> Deliverable -> Budget
  2. Exact Decimal arithmetic verification: category subtotals, grand total, funding cap,
     indirect/overhead rate bounds, milestone window [1..duration], and person-month totals
  3. Seven-element (E1..E7) & mandatory call-section compliance
  4. Reviewer-readiness & anti-boilerplate linting (hype superlatives, policy slogan stacking,
     prior-work contrast in innovation, risk/contingency fallbacks, quantifiable deliverables)
  5. Optional Stage-2 early checkpoint writer (--init-checkpoint /app/output/result.json)

Baseline: Python 3.8+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_HYPE_ZH = [
    "首次提出", "国内外首次", "国际首创", "国内首创", "国际领先", "世界领先",
    "国内领先", "填补空白", "填补国内空白", "填补国际空白", "颠覆性创新",
    "颠覆性突破", "划时代", "彻底解决", "完美解决", "必将产生重大影响",
    "无可比拟", "绝对领先",
]
DEFAULT_HYPE_EN = [
    "first ever", "first-ever", "world-leading", "world leading",
    "unprecedented breakthrough", "revolutionary breakthrough", "paradigm shift",
    "fill the gap completely", "solve once and for all", "guarantee success",
    "undoubtedly transform", "unmatched performance",
]
DEFAULT_SLOGAN_ZH = [
    "积极响应国家重大战略", "符合国家重大战略需求", "具有极其重要的战略意义",
    "迫在眉睫的重大需求", "具有广阔的应用前景和显著的经济效益",
]
DEFAULT_SLOGAN_EN = [
    "of paramount strategic importance to the nation",
    "urgent societal imperative",
    "transformative impact across all of science",
]

SEVEN_ELEMENTS = [
    ("E1_rationale", "立项依据", r"立项依据|研究意义|background|significance|rationale"),
    ("E2_scientific_questions", "科学问题", r"科学问题|核心假设|scientific\s+question|central\s+hypothesis|hypothes"),
    ("E3_objectives", "研究目标", r"研究目标|specific\s+aim|research\s+objective|aims?\b"),
    ("E4_research_contents", "研究内容", r"研究内容|work\s+package|research\s+content|tasks?\b"),
    ("E5_innovation", "特色与创新点", r"创新|特色|innovation|novelty|distinctive"),
    ("E6_methodology_and_plan", "技术路线与研究方案", r"技术路线|研究方案|年度计划|研究计划|methodology|approach|research\s+strategy|work\s+plan|timeline|milestone"),
    ("E7_foundation_and_feasibility", "研究基础与可行性", r"研究基础|工作条件|可行性|经费预算|foundation|feasibility|preliminary|investigator|environment|budget"),
]

SHARED_BUDGET_TAGS = {"ALL", "SHARED", "INDIRECT", "OVERHEAD", "PROJECT_WIDE", "MANAGEMENT", "COMMON"}


def to_decimal(val: Any) -> Optional[Decimal]:
    """Safely convert int/float/str to exact Decimal."""
    if val is None or isinstance(val, bool):
        return None
    try:
        s = str(val).replace(",", "").strip()
        if not s:
            return None
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


def write_json_lf(path: Path, data: Any) -> None:
    """Write UTF-8 JSON with guaranteed LF line endings (Python 3.8+ compatible)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def load_rubric(rubric_path: Optional[Path]) -> Dict[str, Any]:
    """Load rubric JSON if available, else return safe defaults."""
    candidates: List[Path] = []
    if rubric_path:
        candidates.append(rubric_path)
    candidates.append(Path(__file__).resolve().parent.parent / "resources" / "grant_review_rubric.json")
    for cand in candidates:
        if cand.is_file():
            try:
                return json.loads(cand.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {
        "hype_blacklist": {"zh": DEFAULT_HYPE_ZH, "en": DEFAULT_HYPE_EN},
        "slogan_blacklist": {"zh": DEFAULT_SLOGAN_ZH, "en": DEFAULT_SLOGAN_EN},
    }


def extract_draft_sections(draft_text: str) -> List[Tuple[str, int, str]]:
    """Parse markdown or LaTeX sections into (heading, line_no, body_text)."""
    lines = draft_text.splitlines()
    sections: List[Tuple[str, int, str]] = []
    cur_heading = "preamble"
    cur_line = 1
    buf: List[str] = []

    md_h = re.compile(r"^(#{1,6})\s+(.+)$")
    tex_h = re.compile(r"^\\(?:sub)*section\*?\{([^}]+)\}")

    for idx, line in enumerate(lines, 1):
        s = line.strip()
        m1 = md_h.match(s)
        m2 = tex_h.match(s)
        if m1 or m2:
            if buf:
                sections.append((cur_heading, cur_line, "\n".join(buf)))
            cur_heading = (m1.group(2) if m1 else m2.group(1)).strip()  # type: ignore[union-attr]
            cur_line = idx
            buf = [line]
        else:
            buf.append(line)
    if buf:
        sections.append((cur_heading, cur_line, "\n".join(buf)))
    return sections


def infer_plan_from_draft(draft_text: str) -> Dict[str, Any]:
    """Best-effort deterministic extraction of Aims/WPs/Milestones/Risks from draft prose when --plan is omitted."""
    aim_ids = sorted(set(re.findall(r"\b(AIM-\d+)\b", draft_text)))
    wp_ids = sorted(set(re.findall(r"\b(WP-\d+)\b", draft_text)))
    mtd_ids = sorted(set(re.findall(r"\b(MTD-\d+)\b", draft_text)))
    del_ids = sorted(set(re.findall(r"\b(DEL-\d+)\b", draft_text)))
    rsk_ids = sorted(set(re.findall(r"\b(RSK-\d+)\b", draft_text)))

    # Parse pipe-table rows that map AIM -> WP -> MTD -> M1-M12 -> DEL -> BUD -> RSK
    aims: List[Dict[str, Any]] = [{"id": aid, "title": aid} for aid in aim_ids]
    wps: List[Dict[str, Any]] = []
    methods: List[Dict[str, Any]] = []
    milestones: List[Dict[str, Any]] = []
    deliverables: List[Dict[str, Any]] = []
    risks: List[Dict[str, Any]] = []

    seen_wp: Set[str] = set()
    seen_mtd: Set[str] = set()
    seen_del: Set[str] = set()
    seen_rsk: Set[str] = set()

    for line in draft_text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        row_aims = re.findall(r"\b(AIM-\d+)\b", s)
        row_wps = re.findall(r"\b(WP-\d+)\b", s)
        row_mtds = re.findall(r"\b(MTD-\d+)\b", s)
        row_dels = re.findall(r"\b(DEL-\d+)\b", s)
        row_rsks = re.findall(r"\b(RSK-\d+)\b", s)
        row_span = re.search(r"\bM(\d+)\s*[-–~to]+\s*M?(\d+)\b", s, re.IGNORECASE)

        if row_wps and row_aims:
            for w in row_wps:
                if w not in seen_wp:
                    seen_wp.add(w)
                    wps.append({"id": w, "aim_id": row_aims[0], "title": w})
        if row_mtds and (row_wps or row_aims):
            for m in row_mtds:
                if m not in seen_mtd:
                    seen_mtd.add(m)
                    methods.append({"id": m, "wp_id": row_wps[0] if row_wps else "", "aim_id": row_aims[0] if row_aims else ""})
        if row_span and (row_wps or row_aims):
            milestones.append(
                {
                    "id": f"MS-{len(milestones) + 1}",
                    "wp_id": row_wps[0] if row_wps else "",
                    "aim_id": row_aims[0] if row_aims else "",
                    "start_month": int(row_span.group(1)),
                    "end_month": int(row_span.group(2)),
                    "description": s[:140],
                }
            )
        if row_dels and (row_wps or row_aims):
            for d in row_dels:
                if d not in seen_del:
                    seen_del.add(d)
                    deliverables.append(
                        {"id": d, "wp_id": row_wps[0] if row_wps else "", "aim_id": row_aims[0] if row_aims else "", "metric": s[:180]}
                    )
        if row_rsks:
            for r in row_rsks:
                if r not in seen_rsk:
                    seen_rsk.add(r)
                    cells = [c.strip() for c in s.strip("|").split("|")]
                    risks.append(
                        {
                            "id": r,
                            "aim_id": row_aims[0] if row_aims else "",
                            "wp_id": row_wps[0] if row_wps else "",
                            "failure_mode": cells[2] if len(cells) > 2 else s[:100],
                            "fallback_plan": cells[-1] if len(cells) > 3 else "",
                        }
                    )

    for w in wp_ids:
        if w not in seen_wp:
            wps.append({"id": w, "aim_id": "", "title": w})
    for m in mtd_ids:
        if m not in seen_mtd:
            methods.append({"id": m, "wp_id": "", "aim_id": ""})
    for d in del_ids:
        if d not in seen_del:
            deliverables.append({"id": d, "wp_id": "", "aim_id": "", "metric": d})
    for r in rsk_ids:
        if r not in seen_rsk:
            risks.append({"id": r, "aim_id": "", "wp_id": "", "failure_mode": r, "fallback_plan": ""})

    return {
        "inferred_from_draft": True,
        "aims": aims,
        "work_packages": wps,
        "methods": methods,
        "milestones": milestones,
        "deliverables": deliverables,
        "risks": risks,
    }


def as_id_list(val: Any) -> List[str]:
    """Normalize string or list of strings into list of IDs."""
    if isinstance(val, str):
        return [x.strip() for x in re.split(r"[,;/\s]+", val) if x.strip()]
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    return []


def audit_traceability(plan: Dict[str, Any], findings: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Verify closed graph: Aim -> Work Package -> Method -> Milestone -> Deliverable -> Budget."""
    aims = plan.get("aims") or []
    wps = plan.get("work_packages") or plan.get("research_contents") or []
    methods = plan.get("methods") or []
    milestones = plan.get("milestones") or []
    deliverables = plan.get("deliverables") or []
    budget_obj = plan.get("budget") or {}

    aim_ids: Set[str] = {str(a.get("id", "")).strip() for a in aims if a.get("id")}
    wp_ids: Set[str] = {str(w.get("id", "")).strip() for w in wps if w.get("id")}
    wp_to_aims: Dict[str, Set[str]] = {}

    aim_has_wp: Dict[str, Set[str]] = {aid: set() for aid in aim_ids}
    aim_has_mtd: Dict[str, Set[str]] = {aid: set() for aid in aim_ids}
    aim_has_ms: Dict[str, Set[str]] = {aid: set() for aid in aim_ids}
    aim_has_del: Dict[str, Set[str]] = {aid: set() for aid in aim_ids}
    aim_has_bud: Dict[str, Set[str]] = {aid: set() for aid in aim_ids}
    wp_has_mtd: Dict[str, Set[str]] = {wid: set() for wid in wp_ids}
    wp_has_ms: Dict[str, Set[str]] = {wid: set() for wid in wp_ids}
    wp_has_del: Dict[str, Set[str]] = {wid: set() for wid in wp_ids}

    if not aim_ids:
        findings.append(
            {
                "severity": "ERROR",
                "code": "NO_AIMS_DEFINED",
                "location": "plan.aims",
                "message": "No structured Aims (AIM-1, AIM-2, ...) found to audit end-to-end traceability.",
            }
        )

    # 1. Work Packages -> Aims
    for w in wps:
        wid = str(w.get("id", "")).strip()
        linked = as_id_list(w.get("aim_id") or w.get("aim_ids"))
        wp_to_aims[wid] = set()
        if not linked:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "ORPHAN_WORK_PACKAGE",
                    "location": f"work_packages.{wid}",
                    "message": f"Work package '{wid}' is not linked to any Aim.",
                }
            )
            continue
        for aid in linked:
            if aid not in aim_ids:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"work_packages.{wid}",
                        "message": f"Work package '{wid}' references unknown Aim ID '{aid}'.",
                    }
                )
            else:
                aim_has_wp[aid].add(wid)
                wp_to_aims[wid].add(aid)

    # 2. Methods -> WPs / Aims
    for m in methods:
        mid = str(m.get("id", "")).strip()
        l_wps = as_id_list(m.get("wp_id") or m.get("wp_ids"))
        l_aims = as_id_list(m.get("aim_id") or m.get("aim_ids"))
        if not l_wps and not l_aims:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "ORPHAN_METHOD",
                    "location": f"methods.{mid}",
                    "message": f"Method '{mid}' is not linked to any Work Package or Aim.",
                }
            )
            continue
        for wid in l_wps:
            if wid not in wp_ids:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"methods.{mid}",
                        "message": f"Method '{mid}' references unknown WP ID '{wid}'.",
                    }
                )
            else:
                wp_has_mtd[wid].add(mid)
                for aid in wp_to_aims.get(wid, set()):
                    aim_has_mtd[aid].add(mid)
        for aid in l_aims:
            if aid not in aim_ids:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"methods.{mid}",
                        "message": f"Method '{mid}' references unknown Aim ID '{aid}'.",
                    }
                )
            else:
                aim_has_mtd[aid].add(mid)

    # 3. Milestones -> WPs / Aims
    for ms in milestones:
        msid = str(ms.get("id", "")).strip()
        l_wps = as_id_list(ms.get("wp_id") or ms.get("wp_ids"))
        l_aims = as_id_list(ms.get("aim_id") or ms.get("aim_ids"))
        if not l_wps and not l_aims:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "ORPHAN_MILESTONE",
                    "location": f"milestones.{msid}",
                    "message": f"Milestone '{msid}' is not linked to any Work Package or Aim.",
                }
            )
            continue
        for wid in l_wps:
            if wid not in wp_ids:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"milestones.{msid}",
                        "message": f"Milestone '{msid}' references unknown WP ID '{wid}'.",
                    }
                )
            else:
                wp_has_ms[wid].add(msid)
                for aid in wp_to_aims.get(wid, set()):
                    aim_has_ms[aid].add(msid)
        for aid in l_aims:
            if aid not in aim_ids:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"milestones.{msid}",
                        "message": f"Milestone '{msid}' references unknown Aim ID '{aid}'.",
                    }
                )
            else:
                aim_has_ms[aid].add(msid)

    # 4. Deliverables -> WPs / Aims + quantifiability check
    vague_re = re.compile(
        r"^(?:取得重要进展|获得良好效果|完成相关研究|achieve\s+good\s+results|make\s+progress|improve\s+performance)$",
        re.IGNORECASE,
    )
    quant_re = re.compile(
        r"(?:\d|%|>=|<=|≤|≥|±|AUC|F1|RMSE|MAE|p\s*<|代码|开源|数据集|工具|验证|测试|基准|论文|专利|报告|software|dataset|benchmark|code|validation|protocol|report|\[TO_BE_CONFIRMED_BY_PI\])",
        re.IGNORECASE,
    )
    for d in deliverables:
        did = str(d.get("id", "")).strip()
        l_wps = as_id_list(d.get("wp_id") or d.get("wp_ids"))
        l_aims = as_id_list(d.get("aim_id") or d.get("aim_ids"))
        if not l_wps and not l_aims:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "ORPHAN_DELIVERABLE",
                    "location": f"deliverables.{did}",
                    "message": f"Deliverable '{did}' has no linked Work Package or Aim.",
                }
            )
        else:
            for wid in l_wps:
                if wid not in wp_ids:
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "BROKEN_ID_REFERENCE",
                            "location": f"deliverables.{did}",
                            "message": f"Deliverable '{did}' references unknown WP ID '{wid}'.",
                        }
                    )
                else:
                    wp_has_del[wid].add(did)
                    for aid in wp_to_aims.get(wid, set()):
                        aim_has_del[aid].add(did)
            for aid in l_aims:
                if aid not in aim_ids:
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "BROKEN_ID_REFERENCE",
                            "location": f"deliverables.{did}",
                            "message": f"Deliverable '{did}' references unknown Aim ID '{aid}'.",
                        }
                    )
                else:
                    aim_has_del[aid].add(did)
        metric_txt = str(d.get("metric") or d.get("criteria") or d.get("description") or "").strip()
        if not metric_txt or vague_re.match(metric_txt) or not quant_re.search(metric_txt):
            findings.append(
                {
                    "severity": "WARN",
                    "code": "VAGUE_DELIVERABLE",
                    "location": f"deliverables.{did}",
                    "message": f"Deliverable '{did}' lacks a quantifiable threshold or concrete verifiable artifact ('{metric_txt[:80]}').",
                }
            )

    # 5. Budget items -> WPs / Aims
    all_budget_items: List[Dict[str, Any]] = []
    if isinstance(budget_obj, dict):
        for cat in budget_obj.get("categories") or []:
            cat_name = str(cat.get("name", ""))
            is_ind = bool(cat.get("is_indirect")) or bool(re.search(r"indirect|overhead|间接|管理费|F&A", cat_name, re.I))
            for it in cat.get("items") or []:
                it_copy = dict(it)
                it_copy["_category"] = cat_name
                it_copy["_is_indirect"] = is_ind or bool(it.get("is_indirect"))
                all_budget_items.append(it_copy)
        for it in budget_obj.get("items") or []:
            it_copy = dict(it)
            it_copy["_category"] = str(it.get("category", ""))
            it_copy["_is_indirect"] = bool(it.get("is_indirect")) or bool(
                re.search(r"indirect|overhead|间接|管理费|F&A", it_copy["_category"], re.I)
            )
            all_budget_items.append(it_copy)

    linked_budget_count = 0
    for idx, it in enumerate(all_budget_items, 1):
        bid = str(it.get("id") or f"BUD-{idx}")
        if it.get("_is_indirect"):
            linked_budget_count += 1
            continue
        l_wps = as_id_list(it.get("wp_id") or it.get("wp_ids") or it.get("linked_wp"))
        l_aims = as_id_list(it.get("aim_id") or it.get("aim_ids"))
        if not l_wps and not l_aims:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "UNLINKED_BUDGET_ITEM",
                    "location": f"budget.{bid}",
                    "message": f"Budget item '{bid}' ({it.get('description', it.get('_category', ''))}) is not linked to any Work Package or Aim.",
                }
            )
            continue
        valid_link = False
        for token in l_wps + l_aims:
            if token.upper() in SHARED_BUDGET_TAGS:
                valid_link = True
                for aid in aim_ids:
                    aim_has_bud[aid].add(bid)
            elif token in wp_ids:
                valid_link = True
                for aid in wp_to_aims.get(token, set()):
                    aim_has_bud[aid].add(bid)
            elif token in aim_ids:
                valid_link = True
                aim_has_bud[token].add(bid)
            else:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BROKEN_ID_REFERENCE",
                        "location": f"budget.{bid}",
                        "message": f"Budget item '{bid}' references unknown WP/Aim ID '{token}'.",
                    }
                )
        if valid_link:
            linked_budget_count += 1

    # 6. Check every Aim has complete downstream chain
    fully_traced_aims = 0
    aim_matrix: Dict[str, Dict[str, Any]] = {}
    for aid in sorted(aim_ids):
        missing_links: List[str] = []
        if not aim_has_wp[aid]:
            missing_links.append("work_package")
        if not aim_has_mtd[aid]:
            missing_links.append("method")
        if not aim_has_ms[aid]:
            missing_links.append("milestone")
        if not aim_has_del[aid]:
            missing_links.append("deliverable")
        if missing_links:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "ORPHAN_AIM",
                    "location": f"aims.{aid}",
                    "message": f"Aim '{aid}' has broken end-to-end traceability; missing linked: {', '.join(missing_links)}.",
                }
            )
        else:
            fully_traced_aims += 1
        aim_matrix[aid] = {
            "work_packages": sorted(aim_has_wp[aid]),
            "methods": sorted(aim_has_mtd[aid]),
            "milestones": sorted(aim_has_ms[aid]),
            "deliverables": sorted(aim_has_del[aid]),
            "budget_items": sorted(aim_has_bud[aid]),
            "complete": len(missing_links) == 0,
        }

    # Also verify WPs have methods and deliverables
    for wid in sorted(wp_ids):
        if not wp_has_mtd[wid] and methods:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "WP_MISSING_METHOD",
                    "location": f"work_packages.{wid}",
                    "message": f"Work package '{wid}' has no linked Method in technical route.",
                }
            )
        if not wp_has_del[wid] and deliverables:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "WP_MISSING_DELIVERABLE",
                    "location": f"work_packages.{wid}",
                    "message": f"Work package '{wid}' has no linked Deliverable/KPI.",
                }
            )

    return {
        "aim_count": len(aim_ids),
        "wp_count": len(wp_ids),
        "method_count": len(methods),
        "milestone_count": len(milestones),
        "deliverable_count": len(deliverables),
        "budget_item_count": len(all_budget_items),
        "aims_fully_traced": fully_traced_aims,
        "aims_fully_traced_ratio": round(fully_traced_aims / len(aim_ids), 4) if aim_ids else 0.0,
        "budget_items_linked_ratio": round(linked_budget_count / len(all_budget_items), 4) if all_budget_items else None,
        "aim_matrix": aim_matrix,
    }


def audit_budget_and_timeline(
    plan: Dict[str, Any],
    grant_index: Dict[str, Any],
    findings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Run exact Decimal arithmetic checks on budget, overhead, person-months, and timeline windows."""
    call_c = grant_index.get("funding_call_constraints", {})
    budget_obj = plan.get("budget") or {}
    tol = Decimal("0.01")

    # Determine authoritative constraints (index takes precedence if present)
    idx_cap = call_c.get("funding_cap", {}).get("amount")
    cap_dec = to_decimal(idx_cap) if idx_cap is not None else to_decimal(budget_obj.get("funding_cap"))
    idx_ind = call_c.get("indirect_rate_max", {}).get("value")
    ind_max = to_decimal(idx_ind) if idx_ind is not None else to_decimal(budget_obj.get("indirect_rate_max"))
    if ind_max is not None and ind_max > Decimal("1"):
        ind_max = ind_max / Decimal("100")

    idx_dur = call_c.get("duration_months", {}).get("value")
    dur_months: Optional[int] = int(idx_dur) if idx_dur is not None else (
        int(plan["project_duration_months"]) if plan.get("project_duration_months") is not None else None
    )

    # Budget arithmetic
    computed_direct = Decimal("0")
    computed_indirect = Decimal("0")
    cat_summaries: List[Dict[str, Any]] = []
    has_budget = False

    if isinstance(budget_obj, dict) and (budget_obj.get("categories") or budget_obj.get("items")):
        has_budget = True
        categories = budget_obj.get("categories") or []
        if not categories and budget_obj.get("items"):
            grouped: Dict[str, List[Dict[str, Any]]] = {}
            for it in budget_obj["items"]:
                cname = str(it.get("category", "Direct Costs"))
                grouped.setdefault(cname, []).append(it)
            categories = [{"name": k, "items": v} for k, v in grouped.items()]

        for cat in categories:
            cname = str(cat.get("name", "Uncategorized"))
            is_ind = bool(cat.get("is_indirect")) or bool(re.search(r"indirect|overhead|间接|管理费|F&A", cname, re.I))
            cat_sum = Decimal("0")
            for idx, it in enumerate(cat.get("items") or [], 1):
                amt = to_decimal(it.get("amount"))
                if amt is None:
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "BUDGET_INVALID_AMOUNT",
                            "location": f"budget.{cname}.item_{idx}",
                            "message": f"Non-numeric budget amount in category '{cname}': {it.get('amount')!r}",
                        }
                    )
                    continue
                if amt < Decimal("0"):
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "BUDGET_NEGATIVE_AMOUNT",
                            "location": f"budget.{cname}.item_{idx}",
                            "message": f"Negative budget amount ({amt}) in category '{cname}'.",
                        }
                    )
                cat_sum += amt
                if is_ind or bool(it.get("is_indirect")):
                    computed_indirect += amt
                else:
                    computed_direct += amt

            decl_sub = to_decimal(cat.get("declared_subtotal") if "declared_subtotal" in cat else cat.get("subtotal"))
            if decl_sub is not None and abs(decl_sub - cat_sum) > tol:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BUDGET_CATEGORY_SUBTOTAL_MISMATCH",
                        "location": f"budget.{cname}",
                        "message": f"Category '{cname}' declared subtotal ({decl_sub}) != exact sum of items ({cat_sum}); delta={decl_sub - cat_sum}.",
                    }
                )
            cat_summaries.append(
                {
                    "category": cname,
                    "is_indirect": is_ind,
                    "computed_subtotal": str(cat_sum),
                    "declared_subtotal": str(decl_sub) if decl_sub is not None else None,
                    "match": True if (decl_sub is None or abs(decl_sub - cat_sum) <= tol) else False,
                }
            )

        # Standalone declared indirect cost if not modeled as a category
        if computed_indirect == Decimal("0") and budget_obj.get("indirect_cost") is not None:
            ind_val = to_decimal(budget_obj.get("indirect_cost"))
            if ind_val is not None:
                if ind_val < Decimal("0"):
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "BUDGET_NEGATIVE_AMOUNT",
                            "location": "budget.indirect_cost",
                            "message": f"Negative indirect_cost ({ind_val}).",
                        }
                    )
                computed_indirect = ind_val

        computed_grand = computed_direct + computed_indirect
        decl_direct = to_decimal(budget_obj.get("declared_direct_total"))
        decl_indirect = to_decimal(budget_obj.get("declared_indirect_total"))
        decl_grand = to_decimal(
            budget_obj.get("declared_grand_total")
            if "declared_grand_total" in budget_obj
            else budget_obj.get("grand_total")
        )

        if decl_direct is not None and abs(decl_direct - computed_direct) > tol:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "BUDGET_DIRECT_TOTAL_MISMATCH",
                    "location": "budget.declared_direct_total",
                    "message": f"Declared direct total ({decl_direct}) != computed direct sum ({computed_direct}).",
                }
            )
        if decl_indirect is not None and abs(decl_indirect - computed_indirect) > tol:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "BUDGET_INDIRECT_TOTAL_MISMATCH",
                    "location": "budget.declared_indirect_total",
                    "message": f"Declared indirect total ({decl_indirect}) != computed indirect sum ({computed_indirect}).",
                }
            )
        if decl_grand is not None and abs(decl_grand - computed_grand) > tol:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "BUDGET_GRAND_TOTAL_MISMATCH",
                    "location": "budget.declared_grand_total",
                    "message": f"Declared grand total ({decl_grand}) != computed grand total ({computed_grand}); delta={decl_grand - computed_grand}.",
                }
            )

        # Cap check
        if cap_dec is not None:
            effective_total = max(computed_grand, decl_grand) if decl_grand is not None else computed_grand
            if effective_total > cap_dec + tol:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "BUDGET_EXCEEDS_FUNDING_CAP",
                        "location": "budget.grand_total",
                        "message": f"Total budget ({effective_total}) exceeds funding cap ({cap_dec}) by {effective_total - cap_dec}.",
                    }
                )

        # Indirect / overhead rate check
        rate_basis = str(budget_obj.get("indirect_rate_basis", "direct")).lower()
        ind_rate: Optional[Decimal] = None
        denom = computed_grand if rate_basis == "total" else computed_direct
        if denom > Decimal("0") and computed_indirect > Decimal("0"):
            ind_rate = (computed_indirect / denom).quantize(Decimal("0.0001"))
            if ind_max is not None and ind_rate > ind_max + Decimal("0.0005"):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "INDIRECT_RATE_EXCEEDED",
                        "location": "budget.indirect_cost",
                        "message": f"Indirect rate ({ind_rate:.2%} of {rate_basis}) exceeds maximum allowed rate ({ind_max:.2%}).",
                    }
                )
    else:
        computed_grand = Decimal("0")
        ind_rate = None

    # Person-month arithmetic check
    personnel = budget_obj.get("personnel") if isinstance(budget_obj, dict) else None
    pm_total = Decimal("0")
    if isinstance(personnel, list) and personnel:
        for idx, p in enumerate(personnel, 1):
            pname = str(p.get("name") or p.get("role") or f"person_{idx}")
            pm = to_decimal(p.get("person_months"))
            if pm is None:
                continue
            if pm < Decimal("0"):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "PERSON_MONTH_INVALID",
                        "location": f"budget.personnel.{pname}",
                        "message": f"Negative person-months ({pm}) for '{pname}'.",
                    }
                )
            pm_total += pm
            if dur_months is not None and pm > Decimal(str(dur_months)):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "PERSON_MONTH_EXCEEDS_DURATION",
                        "location": f"budget.personnel.{pname}",
                        "message": f"Person-months ({pm}) for '{pname}' exceeds project duration ({dur_months} months).",
                    }
                )
            if p.get("annual_person_months") is not None:
                apm = to_decimal(p["annual_person_months"])
                if apm is not None and apm > Decimal("12"):
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "PERSON_MONTH_EXCEEDS_ANNUAL_MAX",
                            "location": f"budget.personnel.{pname}",
                            "message": f"Annual person-months ({apm}) for '{pname}' exceeds 12.0 months/year.",
                        }
                    )
        decl_pm = to_decimal(budget_obj.get("declared_total_person_months"))
        if decl_pm is not None and abs(decl_pm - pm_total) > tol:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "PERSON_MONTH_TOTAL_MISMATCH",
                    "location": "budget.declared_total_person_months",
                    "message": f"Declared total person-months ({decl_pm}) != sum of personnel ({pm_total}).",
                }
            )

    # Timeline window verification
    milestones = plan.get("milestones") or []
    ms_out_of_window = 0
    for ms in milestones:
        msid = str(ms.get("id", "MS"))
        s_m = ms.get("start_month")
        e_m = ms.get("end_month")
        if s_m is None or e_m is None:
            continue
        try:
            si, ei = int(s_m), int(e_m)
        except (ValueError, TypeError):
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MILESTONE_INVALID_MONTH",
                    "location": f"milestones.{msid}",
                    "message": f"Non-integer month bounds for milestone '{msid}': start={s_m}, end={e_m}.",
                }
            )
            continue
        if si < 1 or ei < si:
            ms_out_of_window += 1
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MILESTONE_INVALID_RANGE",
                    "location": f"milestones.{msid}",
                    "message": f"Invalid month range M{si}-M{ei} for milestone '{msid}' (must satisfy 1 <= start <= end).",
                }
            )
        if dur_months is not None and (si > dur_months or ei > dur_months):
            ms_out_of_window += 1
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MILESTONE_OUT_OF_WINDOW",
                    "location": f"milestones.{msid}",
                    "message": f"Milestone '{msid}' (M{si}-M{ei}) falls outside project duration (1..{dur_months} months).",
                }
            )

    return {
        "has_budget": has_budget,
        "computed_direct_total": str(computed_direct),
        "computed_indirect_total": str(computed_indirect),
        "computed_grand_total": str(computed_grand),
        "funding_cap": str(cap_dec) if cap_dec is not None else None,
        "indirect_rate_computed": str(ind_rate) if ind_rate is not None else None,
        "indirect_rate_max": str(ind_max) if ind_max is not None else None,
        "category_summaries": cat_summaries,
        "computed_total_person_months": str(pm_total) if pm_total > Decimal("0") else None,
        "duration_months": dur_months,
        "milestones_checked": len(milestones),
        "milestones_out_of_window": ms_out_of_window,
    }


def audit_reviewer_readiness_and_sections(
    plan: Dict[str, Any],
    draft_text: str,
    grant_index: Dict[str, Any],
    rubric: Dict[str, Any],
    findings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Audit 7-element completeness, mandatory call sections, hype/slogans, prior contrast, and risk fallback."""
    sections = extract_draft_sections(draft_text) if draft_text else []
    heading_blob = "\n".join(h for h, _, _ in sections)
    plan_elems = plan.get("seven_elements") if isinstance(plan.get("seven_elements"), dict) else {}

    # 1. Seven elements coverage
    element_status: Dict[str, bool] = {}
    for ekey, elabel, pat in SEVEN_ELEMENTS:
        in_plan = bool(plan_elems.get(ekey))
        in_draft = bool(re.search(pat, heading_blob, re.IGNORECASE)) if heading_blob else False
        # Also allow plan lists to satisfy E3/E4/E6
        if not in_plan:
            if ekey == "E3_objectives" and plan.get("aims"):
                in_plan = True
            elif ekey == "E4_research_contents" and (plan.get("work_packages") or plan.get("research_contents")):
                in_plan = True
            elif ekey == "E6_methodology_and_plan" and (plan.get("methods") and plan.get("milestones")):
                in_plan = True
        present = in_plan or in_draft
        element_status[ekey] = present
        if not present:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISSING_SEVEN_ELEMENT",
                    "location": ekey,
                    "message": f"Required grant element '{ekey}' ({elabel}) is missing from plan and draft.",
                }
            )

    # 2. Mandatory sections from call/workorder
    mandatory_secs = grant_index.get("funding_call_constraints", {}).get("mandatory_sections") or []
    combined_titles = heading_blob + "\n" + json.dumps(plan_elems, ensure_ascii=False) + "\n" + draft_text[:4000]
    missing_mandatory: List[str] = []
    for msec in mandatory_secs:
        sec_name = str(msec.get("section", "")).strip()
        if not sec_name:
            continue
        # Match direct label or mapped 7-element pattern
        matched = sec_name.lower() in combined_titles.lower()
        if not matched:
            for ekey, elabel, pat in SEVEN_ELEMENTS:
                if elabel in sec_name or sec_name in elabel:
                    if element_status.get(ekey):
                        matched = True
                        break
        if not matched and re.search(r"经费|预算|budget", sec_name, re.I):
            if plan.get("budget") or re.search(r"经费|预算|budget", combined_titles, re.I):
                matched = True
        if not matched:
            missing_mandatory.append(sec_name)
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISSING_MANDATORY_CALL_SECTION",
                    "location": f"mandatory_section:{sec_name}",
                    "message": f"Mandatory section '{sec_name}' required by input call/workorder ({msec.get('locator')}) is absent.",
                }
            )

    # 3. Hype & Policy Slogan Linter
    hype_list = list(rubric.get("hype_blacklist", {}).get("zh", DEFAULT_HYPE_ZH)) + list(
        rubric.get("hype_blacklist", {}).get("en", DEFAULT_HYPE_EN)
    )
    slogan_list = list(rubric.get("slogan_blacklist", {}).get("zh", DEFAULT_SLOGAN_ZH)) + list(
        rubric.get("slogan_blacklist", {}).get("en", DEFAULT_SLOGAN_EN)
    )

    text_to_scan = draft_text if draft_text else json.dumps(plan, ensure_ascii=False)
    hype_hits: List[Dict[str, Any]] = []
    slogan_hits: List[Dict[str, Any]] = []

    for line_no, line in enumerate(text_to_scan.splitlines(), 1):
        # Skip explicit anti-hype meta-notes or quoted prohibitions
        if re.search(r"(?:严禁使用|禁止使用|避免使用|avoid\s+hype|not\s+claim|do\s+not\s+use)", line, re.I):
            continue
        for phrase in hype_list:
            if re.search(re.escape(phrase), line, re.IGNORECASE):
                hype_hits.append({"phrase": phrase, "line": line_no, "snippet": line.strip()[:140]})
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "HYPE_CLICHE_DETECTED",
                        "location": f"line:{line_no}",
                        "message": f"Unverifiable superlative/hype phrase '{phrase}' detected. Replace with concrete technical delta against cited prior work.",
                    }
                )
        for phrase in slogan_list:
            if re.search(re.escape(phrase), line, re.IGNORECASE):
                slogan_hits.append({"phrase": phrase, "line": line_no, "snippet": line.strip()[:140]})

    if len(slogan_hits) >= 3:
        findings.append(
            {
                "severity": "ERROR",
                "code": "POLICY_SLOGAN_STACKING",
                "location": "rationale",
                "message": f"Detected {len(slogan_hits)} unsupported policy slogan phrases stacked without literature/bottleneck grounding.",
            }
        )
    elif slogan_hits:
        for sh in slogan_hits:
            findings.append(
                {
                    "severity": "WARN",
                    "code": "POLICY_SLOGAN_DETECTED",
                    "location": f"line:{sh['line']}",
                    "message": f"Generic policy slogan '{sh['phrase']}' detected; verify it is grounded in an input call requirement or replace with scientific bottleneck evidence.",
                }
            )

    # 4. Innovation prior-work contrast check
    innov_text = ""
    if isinstance(plan_elems.get("E5_innovation"), str):
        innov_text += plan_elems["E5_innovation"] + "\n"
    elif isinstance(plan_elems.get("E5_innovation"), (dict, list)):
        innov_text += json.dumps(plan_elems["E5_innovation"], ensure_ascii=False) + "\n"
    for h, _, body in sections:
        if re.search(r"创新|特色|innovation|novelty", h, re.IGNORECASE):
            innov_text += body + "\n"

    if innov_text.strip():
        has_prior_ref = bool(
            re.search(
                r"(?:\[SRC-\d{4}\]|\[DOC-\d{2}\]|\[\d{1,3}\]|\\cite\{|"
                r"[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?\s*\(?(?:19|20)\d{2}\)?|"
                r"对比|相较于|相比已有|compared\s+(?:with|to)|unlike\s+prior|baseline)",
                innov_text,
                re.IGNORECASE,
            )
        )
        if not has_prior_ref:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "INNOVATION_MISSING_PRIOR_CONTRAST",
                    "location": "E5_innovation",
                    "message": "Innovation section does not contrast proposed contributions against named prior works or [SRC-xxxx] baselines.",
                }
            )

    # 5. Risk & Contingency check
    risks = plan.get("risks") or []
    high_risk_aims = [str(a.get("id")) for a in (plan.get("aims") or []) if a.get("high_risk")]
    high_risk_wps = [str(w.get("id")) for w in (plan.get("work_packages") or []) if w.get("high_risk")]

    valid_risks = [
        r for r in risks
        if str(r.get("failure_mode") or r.get("risk") or "").strip()
        and str(r.get("fallback_plan") or r.get("contingency") or r.get("mitigation") or "").strip()
    ]
    if not valid_risks:
        # Check draft text for explicit risk + fallback language if no structured risks
        has_draft_risk = bool(
            draft_text
            and re.search(r"(?:风险|技术难点|pitfall|risk\s+mitigation|potential\s+pitfall)", draft_text, re.I)
            and re.search(r"(?:备选方案|替代方案|预案|contingency|fallback|alternative\s+approach)", draft_text, re.I)
        )
        if not has_draft_risk:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISSING_RISK_CONTINGENCY",
                    "location": "plan.risks",
                    "message": "No concrete risk/failure mode with actionable fallback/contingency plan found.",
                }
            )
    else:
        covered_targets: Set[str] = set()
        for r in valid_risks:
            covered_targets.update(as_id_list(r.get("aim_id") or r.get("aim_ids")))
            covered_targets.update(as_id_list(r.get("wp_id") or r.get("wp_ids")))
        for hr in high_risk_aims + high_risk_wps:
            if hr not in covered_targets:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "HIGH_RISK_MISSING_CONTINGENCY",
                        "location": f"risks.{hr}",
                        "message": f"High-risk target '{hr}' lacks a dedicated risk entry with concrete fallback plan.",
                    }
                )

    return {
        "seven_elements_present": element_status,
        "seven_elements_complete_count": sum(1 for v in element_status.values() if v),
        "missing_mandatory_call_sections": missing_mandatory,
        "hype_hits_count": len(hype_hits),
        "slogan_hits_count": len(slogan_hits),
        "valid_risk_contingencies_count": len(valid_risks),
    }


def write_early_checkpoint(
    checkpoint_path: Path,
    grant_index: Dict[str, Any],
    alignment_report: Dict[str, Any],
    plan: Dict[str, Any],
) -> None:
    """Write an honest early Stage-2 partial /app/output/result.json conforming to output_contract."""
    case_id = grant_index.get("case_id", "[MISSING_IN_SOURCE:case_id]")
    req_keys: List[str] = grant_index.get("output_contract_required_keys") or []
    missing_fields = grant_index.get("missing_fields") or []

    uncertainty_items = [
        f"{m['tag']}: {m['reason']}" for m in missing_fields
    ]
    uncertainty_items.append(
        "[PARTIAL_CHECKPOINT]: Stage-2 structural plan and alignment checkpoint saved early; full prose draft and Stage-4 grounding verification pending."
    )

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": "partial",
        "limits": [
            "Early Stage-2 checkpoint created before full prose generation and Stage-4 grounding audit.",
            "Replace with status='completed' only after draft generation and grant_grounding_verify.py PASS.",
        ],
        "sources": [
            {
                "doc_id": d["doc_id"],
                "rel_path": d["rel_path"],
                "role": d["inferred_role"],
                "attribution": d["attribution_default"],
            }
            for d in grant_index.get("documents", [])
        ],
        "uncertainty": uncertainty_items,
        "change_records": [
            {
                "stage": "stage2_early_checkpoint",
                "action": "Initialized schema-valid partial result.json with verified alignment & missing-source inventory.",
            }
        ],
        "alignment_summary": {
            "alignment_status": alignment_report["status"],
            "error_count": alignment_report["error_count"],
            "warning_count": alignment_report["warning_count"],
            "traceability": alignment_report["traceability"],
            "budget_and_timeline": alignment_report["budget_and_timeline"],
        },
    }

    # Ensure every original output_contract required key is honestly populated
    for k in req_keys:
        if k in payload:
            continue
        kl = k.lower()
        if any(w in kl for w in ("proposal", "draft", "manuscript", "text", "content", "section")):
            payload[k] = "[PARTIAL_CHECKPOINT: Full prose draft in progress; structured plan validated in /app/work/grant_plan.json]"
        elif any(w in kl for w in ("trace", "align", "matrix", "mapping", "element")):
            payload[k] = alignment_report["traceability"]["aim_matrix"]
        elif any(w in kl for w in ("source", "evidence", "citation", "reference")):
            payload[k] = payload["sources"]
        elif any(w in kl for w in ("gap", "missing", "uncert", "confirm", "risk")):
            payload[k] = uncertainty_items
        elif any(w in kl for w in ("budget", "cost")):
            payload[k] = alignment_report["budget_and_timeline"]
        elif any(w in kl for w in ("plan", "milestone", "timeline")):
            payload[k] = plan.get("milestones", [])
        else:
            payload[k] = f"[PARTIAL_CHECKPOINT: Pending Stage-3/4 completion for field '{k}']"

    write_json_lf(checkpoint_path, payload)


def run_audit(
    index_path: Path,
    plan_path: Optional[Path],
    draft_path: Optional[Path],
    rubric_path: Optional[Path],
    out_path: Path,
    checkpoint_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute full alignment, arithmetic, and reviewer-readiness audit."""
    grant_index = json.loads(index_path.read_text(encoding="utf-8"))
    rubric = load_rubric(rubric_path)
    draft_text = draft_path.read_text(encoding="utf-8") if (draft_path and draft_path.is_file()) else ""

    if plan_path and plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    elif draft_text:
        plan = infer_plan_from_draft(draft_text)
    else:
        plan = {}

    findings: List[Dict[str, Any]] = []
    trace_summary = audit_traceability(plan, findings)
    arith_summary = audit_budget_and_timeline(plan, grant_index, findings)
    rev_summary = audit_reviewer_readiness_and_sections(plan, draft_text, grant_index, rubric, findings)

    errors = [f for f in findings if f["severity"] == "ERROR"]
    warnings = [f for f in findings if f["severity"] == "WARN"]
    status = "FAIL" if errors else ("WARN" if warnings else "PASS")

    report: Dict[str, Any] = {
        "schema_version": "1.0",
        "case_id": grant_index.get("case_id", "[MISSING_IN_SOURCE:case_id]"),
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "traceability": trace_summary,
        "budget_and_timeline": arith_summary,
        "reviewer_readiness": rev_summary,
        "findings": findings,
    }

    write_json_lf(out_path, report)
    if checkpoint_path is not None:
        write_early_checkpoint(checkpoint_path, grant_index, report, plan)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 2/4 Grant Alignment, Arithmetic, Reviewer-Readiness Auditor & Early Checkpointer."
    )
    ap.add_argument("--index", required=True, help="Path to grant_index.json produced by grant_intake_extract.py.")
    ap.add_argument("--plan", default="", help="Optional path to structured grant_plan.json.")
    ap.add_argument("--draft", default="", help="Optional path to proposal draft (.md or .tex).")
    ap.add_argument("--rubric", default="", help="Optional path to grant_review_rubric.json.")
    ap.add_argument("--out", default="/app/work/grant_alignment.json", help="Output path for grant_alignment.json.")
    ap.add_argument("--init-checkpoint", default="", help="Optional path to write honest Stage-2 partial result.json.")
    ap.add_argument("--allow-partial", action="store_true", help="Return exit code 0 even on findings (for Stage-2 checkpointing).")
    args = ap.parse_args()

    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"[ERROR] Index file not found: {index_path}", file=sys.stderr)
        return 2
    plan_path = Path(args.plan) if args.plan else None
    draft_path = Path(args.draft) if args.draft else None
    if not (plan_path and plan_path.is_file()) and not (draft_path and draft_path.is_file()):
        print("[ERROR] At least one existing --plan or --draft file must be provided.", file=sys.stderr)
        return 2

    report = run_audit(
        index_path=index_path,
        plan_path=plan_path,
        draft_path=draft_path,
        rubric_path=Path(args.rubric) if args.rubric else None,
        out_path=Path(args.out),
        checkpoint_path=Path(args.init_checkpoint) if args.init_checkpoint else None,
    )
    print(
        f"[{report['status']}] Grant alignment audit | case_id={report['case_id']} "
        f"| errors={report['error_count']} | warnings={report['warning_count']} "
        f"| aims_traced={report['traceability']['aims_fully_traced']}/{report['traceability']['aim_count']} "
        f"| 7elements={report['reviewer_readiness']['seven_elements_complete_count']}/7"
    )
    for f in report["findings"][:20]:
        print(f"  - [{f['severity']}] {f['code']} ({f['location']}): {f['message']}")
    if args.init_checkpoint:
        print(f"[CHECKPOINT] Honest partial result written to {args.init_checkpoint}")
    if report["status"] == "FAIL" and not args.allow_partial:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
