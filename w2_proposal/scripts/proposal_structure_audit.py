#!/usr/bin/env python3
"""Deterministic structural coherence, closed-loop traceability, Gantt/DAG schedule,
budget-fit, and defense-readiness auditor for thesis proposals and research plans.

Checks the four core proposal pillars:
  1. Grounded & Falsifiable (立得住): Known-Unknown-To-Be-Verified gaps -> 1-3 focused RQs
  2. Closed-Loop Alignment (对得上): Gap -> RQ -> Objective -> Chapter -> Route -> Validation -> Schedule -> Outcome
  3. Feasible Schedule & Resources (排得开): Horizon bounds, DAG dependency chronology, critical path, budget arithmetic
  4. Risk & Academic Rigor (说得清): 4-category risks (trigger/impact/fallback/gate), key problems, scope boundaries

Also supports --init-checkpoint /app/output/result.json to write an honest early Stage-2
Harbor checkpoint preserving case_id and all output_contract fields.
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict, deque
from datetime import datetime, timezone


REQUIRED_RISK_CATEGORIES = (
    "data_acquisition",
    "method_feasibility",
    "schedule_progress",
    "ethics_compliance",
)

RISK_CATEGORY_ALIASES = {
    "data_acquisition": {"data_acquisition", "data", "数据", "数据获取", "样本", "样本获取", "data_access"},
    "method_feasibility": {"method_feasibility", "method", "technical", "methodology", "方法", "方法可行性", "技术", "技术可行性", "算法"},
    "schedule_progress": {"schedule_progress", "schedule", "progress", "timeline", "进度", "进度风险", "工期", "排期"},
    "ethics_compliance": {"ethics_compliance", "ethics", "compliance", "irb", "privacy", "伦理", "合规", "伦理与合规", "伦理合规", "隐私", "安全合规"},
}

BOILERPLATE_PATTERNS = [
    re.compile(r"随着(人工智能|科技|信息技术|大数据|社会经济|时代)的(飞速|快速|不断|蓬勃)发展"),
    re.compile(r"近年来[，,]\s*[^\n。]{0,25}(受到了广泛关注|取得了长足进步|日新月异|发展迅猛)"),
    re.compile(r"\bwith\s+the\s+rapid\s+development\s+of\b", re.I),
    re.compile(r"\bin\s+recent\s+years,?\s+[^.\n]{0,40}\bhas\s+attracted\s+(?:widespread|increasing)\s+attention\b", re.I),
    re.compile(r"\bplays\s+an?\s+(?:increasingly\s+)?important\s+role\s+in\s+modern\s+society\b", re.I),
]

BROAD_TITLE_PATTERNS = [
    re.compile(r"^(?:人工智能|机器学习|深度学习|大数据|生物医学|新能源|材料科学)(?:的)?研究$"),
    re.compile(r"^基于(?:人工智能|深度学习|机器学习)的(?:方法|技术|应用)研究$"),
    re.compile(r"^(?:A\s+)?Study\s+on\s+(?:AI|Artificial\s+Intelligence|Machine\s+Learning|Deep\s+Learning)$", re.I),
    re.compile(r"^(?:Research\s+on\s+)(?:Machine\s+Learning|Deep\s+Learning|Data\s+Science|Big\s+Data)$", re.I),
]


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def as_list(val):
    if val is None:
        return []
    if isinstance(val, list):
        return val
    return [val]


def canonical_risk_category(raw_cat):
    norm = re.sub(r"[\s\-/]+", "_", str(raw_cat or "").strip().lower())
    for canon, aliases in RISK_CATEGORY_ALIASES.items():
        if norm in aliases or any(a in norm for a in aliases):
            return canon
    return norm or "uncategorized"


def parse_month_number(val):
    """Extract numeric month index from int/float or strings like 'M6', 'Month 12', '第8个月', 'Q2'."""
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val or "").strip()
    if not s:
        return None
    mq = re.search(r"(?:^|\b)[Qq](\d+)\b", s)
    if mq:
        return float(int(mq.group(1)) * 3)
    mq_zh = re.search(r"第\s*(\d+)\s*季度", s)
    if mq_zh:
        return float(int(mq_zh.group(1)) * 3)
    mm = re.search(r"(?:[Mm](?:onth)?\s*|第\s*)(\d+(?:\.\d+)?)\s*(?:个月|月)?", s)
    if mm:
        return float(mm.group(1))
    md = re.fullmatch(r"\d+(?:\.\d+)?", s)
    if md:
        return float(s)
    return None


def audit_proposal_structure(plan, index_data, draft_text=None, rubric=None):
    errors = []
    warnings = []

    def add_err(code, msg, target=None):
        errors.append({"severity": "ERROR", "code": code, "message": msg, "target": target})

    def add_warn(code, msg, target=None):
        warnings.append({"severity": "WARNING", "code": code, "message": msg, "target": target})

    # Normalize sections with forgiving field aliases
    title = str(plan.get("title") or "").strip()
    background_text = str(plan.get("background_text") or plan.get("background_summary") or "").strip()
    gaps = as_list(plan.get("background_and_gaps") or plan.get("gaps"))
    rqs = as_list(plan.get("research_questions") or plan.get("rqs"))
    key_problems = as_list(plan.get("key_scientific_problems") or plan.get("key_problems"))
    innovation_bounds = plan.get("innovation_boundaries") or {}
    objectives = as_list(plan.get("objectives"))
    chapters = as_list(plan.get("research_contents") or plan.get("chapters"))
    steps = as_list(plan.get("technical_route") or plan.get("steps"))
    phases = as_list(plan.get("schedule_milestones") or plan.get("phases") or plan.get("schedule"))
    risks = as_list(plan.get("risks"))
    outcomes = as_list(plan.get("expected_outcomes") or plan.get("outcomes"))

    # Resolve horizon & budget constraints from index or plan
    canon_c = (index_data or {}).get("canonical_constraints") or {}
    horizon_months = plan.get("horizon_months")
    if horizon_months is None:
        horizon_months = canon_c.get("horizon_months")
    else:
        horizon_months = float(horizon_months)

    budget_cap = plan.get("budget_cap")
    if budget_cap is None:
        budget_cap = canon_c.get("budget_cap_normalized")
    else:
        budget_cap = float(budget_cap)

    # --- 1. Title & Academic Rigor ---
    if not title:
        add_err("MISSING_TITLE", "Proposal title is empty.", "title")
    else:
        if len(title) < 6 or any(p.match(title) for p in BROAD_TITLE_PATTERNS):
            add_err("OVERLY_BROAD_TITLE", f"Proposal title appears overly broad or unscoped: '{title}'.", "title")
        elif len(title) > 160:
            add_warn("OVERLY_LONG_TITLE", f"Proposal title exceeds 160 characters ({len(title)} chars).", "title")

    # Check boilerplate filler in background_text and draft_text
    scan_text = "\n".join([background_text, (draft_text or "")[:1500]]).strip()
    for pat in BOILERPLATE_PATTERNS:
        m = pat.search(scan_text)
        if m:
            add_err(
                "GENERIC_BOILERPLATE_OPENING",
                f"Detected generic cliché filler phrase ('{m.group(0)}'); replace with concrete Known-Unknown-TBV domain evidence.",
                "background",
            )
            break

    if not key_problems:
        add_err(
            "MISSING_KEY_SCIENTIFIC_PROBLEMS",
            "No key scientific/technical problems (关键科学问题) declared.",
            "key_scientific_problems",
        )

    non_goals = []
    if isinstance(innovation_bounds, dict):
        non_goals = as_list(
            innovation_bounds.get("explicit_non_goals_or_limits")
            or innovation_bounds.get("limits")
            or innovation_bounds.get("non_goals")
        )
    elif isinstance(innovation_bounds, list):
        non_goals = innovation_bounds
    if not non_goals:
        add_warn(
            "MISSING_INNOVATION_BOUNDARIES",
            "Innovation scope boundaries / explicit non-goals are missing; state what is NOT claimed.",
            "innovation_boundaries",
        )

    # --- 2. Element 1: Background & Known-Unknown-TBV Gaps ---
    gap_ids = set()
    if not gaps:
        add_err("MISSING_GAPS", "No Known-Unknown-To-Be-Verified gap statements provided.", "background_and_gaps")
    for gi, g in enumerate(gaps, 1):
        if not isinstance(g, dict):
            continue
        gid = str(g.get("gap_id") or f"G{gi}")
        gap_ids.add(gid)
        for fld in ("known", "unknown", "to_be_verified"):
            if not str(g.get(fld) or "").strip():
                add_err("INCOMPLETE_GAP_TRIPLET", f"Gap {gid} missing '{fld}' field (Known-Unknown-TBV).", gid)
        srefs = as_list(g.get("source_refs") or g.get("evidence_locators"))
        if not srefs:
            add_err("UNGROUNDED_GAP", f"Gap {gid} has no source_refs/evidence locators from /input/.", gid)

    # --- 3. Element 2: Research Questions ---
    rq_ids = set()
    rq_to_gaps = {}
    if not rqs:
        add_err("NO_RESEARCH_QUESTIONS", "No research questions defined.", "research_questions")
    elif len(rqs) > 5:
        add_warn("EXCESSIVE_RQ_COUNT", f"Defined {len(rqs)} research questions; recommend converging to 1-3 focused RQs.", "research_questions")

    for ri, rq in enumerate(rqs, 1):
        if not isinstance(rq, dict):
            continue
        rqid = str(rq.get("rq_id") or f"RQ{ri}")
        rq_ids.add(rqid)
        stmt = str(rq.get("statement") or "").strip()
        if len(stmt) < 12:
            add_err("VAGUE_RESEARCH_QUESTION", f"{rqid} statement is too short or vague: '{stmt}'.", rqid)
        lgaps = [str(x) for x in as_list(rq.get("linked_gap_ids") or rq.get("gap_ids")) if x]
        rq_to_gaps[rqid] = lgaps
        if not lgaps:
            add_err("UNMOTIVATED_RQ", f"{rqid} does not trace back to any background gap_id.", rqid)
        else:
            for lg in lgaps:
                if gap_ids and lg not in gap_ids:
                    add_err("UNKNOWN_GAP_REF", f"{rqid} references unknown gap_id '{lg}'.", rqid)
        if not str(rq.get("falsifiable_hypothesis") or rq.get("falsification_criterion") or "").strip():
            add_warn("MISSING_FALSIFIABILITY", f"{rqid} lacks an explicit falsifiable hypothesis or test criterion.", rqid)

    # Check orphan gaps
    referenced_gaps = {g for glist in rq_to_gaps.values() for g in glist}
    for gid in sorted(gap_ids - referenced_gaps):
        add_warn("ORPHAN_GAP", f"Gap {gid} is not linked to any research question.", gid)

    # --- 4. Element 3: Objectives ---
    obj_ids = set()
    rq_to_objs = defaultdict(list)
    if not objectives:
        add_err("MISSING_OBJECTIVES", "No measurable research objectives provided.", "objectives")
    for oi, obj in enumerate(objectives, 1):
        if not isinstance(obj, dict):
            continue
        oid = str(obj.get("obj_id") or f"OBJ{oi}")
        obj_ids.add(oid)
        lrqs = [str(x) for x in as_list(obj.get("linked_rq_ids") or obj.get("rq_ids")) if x]
        if not lrqs:
            add_err("DISCONNECTED_OBJECTIVE", f"Objective {oid} is not linked to any RQ.", oid)
        for lr in lrqs:
            if rq_ids and lr not in rq_ids:
                add_err("UNKNOWN_RQ_REF", f"Objective {oid} references unknown RQ '{lr}'.", oid)
            rq_to_objs[lr].append(oid)
        missing_crit = [
            f for f in ("metric", "target_threshold", "sample_or_dataset", "baseline_or_control", "timepoint")
            if not str(obj.get(f) or "").strip()
        ]
        if missing_crit:
            add_err(
                "INCOMPLETE_OBJECTIVE_CRITERIA",
                f"Objective {oid} missing verifiable acceptance criteria field(s): {', '.join(missing_crit)}.",
                oid,
            )

    # --- 5. Element 4a: Research Contents / Chapters ---
    ch_ids = set()
    rq_to_chs = defaultdict(list)
    if not chapters:
        add_err("MISSING_RESEARCH_CONTENTS", "No research contents / thesis chapters defined.", "research_contents")
    for ci, ch in enumerate(chapters, 1):
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("ch_id") or f"CH{ci}")
        ch_ids.add(cid)
        lrqs = [str(x) for x in as_list(ch.get("linked_rq_ids") or ch.get("rq_ids")) if x]
        if not lrqs:
            add_err("DISCONNECTED_CHAPTER", f"Chapter/Content {cid} does not serve any research question.", cid)
        for lr in lrqs:
            if rq_ids and lr not in rq_ids:
                add_err("UNKNOWN_RQ_REF", f"Chapter {cid} references unknown RQ '{lr}'.", cid)
            rq_to_chs[lr].append(cid)

    # --- 6. Element 4b: Technical Route & Validation Plan ---
    step_ids = set()
    step_map = {}
    rq_to_steps = defaultdict(list)
    rq_has_valid_val = defaultdict(bool)
    if not steps:
        add_err("MISSING_TECHNICAL_ROUTE", "No technical route steps defined.", "technical_route")
    for si, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            continue
        sid = str(st.get("step_id") or f"S{si}")
        step_ids.add(sid)
        step_map[sid] = st
        lrqs = [str(x) for x in as_list(st.get("linked_rq_ids") or st.get("rq_ids")) if x]
        lchs = [str(x) for x in as_list(st.get("linked_ch_ids") or st.get("ch_ids")) if x]
        if not lrqs:
            add_err("DISCONNECTED_TECH_STEP", f"Technical step {sid} is not linked to any RQ.", sid)
        for lr in lrqs:
            if rq_ids and lr not in rq_ids:
                add_err("UNKNOWN_RQ_REF", f"Step {sid} references unknown RQ '{lr}'.", sid)
            rq_to_steps[lr].append(sid)
        for lc in lchs:
            if ch_ids and lc not in ch_ids:
                add_err("UNKNOWN_CHAPTER_REF", f"Step {sid} references unknown chapter '{lc}'.", sid)
        if not as_list(st.get("inputs")) or not as_list(st.get("outputs")):
            add_err("INCOMPLETE_STEP_IO", f"Step {sid} must specify both 'inputs' and 'outputs'.", sid)

        val_obj = st.get("validation") or {}
        if isinstance(val_obj, dict):
            v_metrics = as_list(val_obj.get("metrics"))
            v_baselines = as_list(val_obj.get("baselines"))
            v_datasets = as_list(val_obj.get("datasets"))
            if v_metrics and v_baselines:
                for lr in lrqs:
                    rq_has_valid_val[lr] = True
            elif v_metrics or v_baselines or v_datasets:
                add_warn(
                    "PARTIAL_VALIDATION_SPEC",
                    f"Step {sid} validation spec should include metrics, baselines, and datasets.",
                    sid,
                )

    # --- 7. Element 5: Schedule, Gantt Arithmetic, DAG Dependencies & Budget ---
    step_to_phases = defaultdict(list)
    phase_intervals = {}
    phase_budgets = []
    max_end_month = 0.0
    min_start_month = None
    covered_months = set()

    if not phases:
        add_err("MISSING_SCHEDULE", "No schedule phases / milestones provided.", "schedule_milestones")

    for pi, ph in enumerate(phases, 1):
        if not isinstance(ph, dict):
            continue
        pid = str(ph.get("phase_id") or f"P{pi}")
        sm = parse_month_number(ph.get("start_month"))
        em = parse_month_number(ph.get("end_month"))
        if sm is None or em is None:
            add_err("INVALID_PHASE_RANGE", f"Phase {pid} missing parseable start_month/end_month.", pid)
        elif sm <= 0 or em < sm:
            add_err("INVALID_PHASE_RANGE", f"Phase {pid} has invalid month range [{sm}, {em}].", pid)
        else:
            phase_intervals[pid] = (sm, em)
            max_end_month = max(max_end_month, em)
            min_start_month = sm if min_start_month is None else min(min_start_month, sm)
            for m_i in range(int(sm), int(em) + 1):
                covered_months.add(m_i)

        p_steps = [str(x) for x in as_list(ph.get("step_ids")) if x]
        if not p_steps:
            add_warn("EMPTY_PHASE_STEPS", f"Phase {pid} has no linked technical route step_ids.", pid)
        for sid in p_steps:
            if step_ids and sid not in step_ids:
                add_err("UNKNOWN_STEP_IN_PHASE", f"Phase {pid} references unknown step_id '{sid}'.", pid)
            step_to_phases[sid].append(pid)

        delivs = as_list(ph.get("deliverables"))
        acc = str(ph.get("acceptance_criteria") or "").strip()
        if not delivs or not acc:
            add_err(
                "INCOMPLETE_MILESTONE",
                f"Phase {pid} must declare both deliverables and acceptance_criteria.",
                pid,
            )

        if ph.get("budget_allocation") is not None:
            try:
                phase_budgets.append((pid, float(ph["budget_allocation"])))
            except (TypeError, ValueError):
                add_err("INVALID_BUDGET_VALUE", f"Phase {pid} has non-numeric budget_allocation.", pid)

    # Horizon compliance check
    if horizon_months is not None and max_end_month > 0:
        if max_end_month > horizon_months + 1e-6:
            add_err(
                "TIMELINE_EXCEEDS_HORIZON",
                f"Scheduled end month ({max_end_month}) exceeds allowed horizon ({horizon_months} months).",
                "schedule_milestones",
            )
        elif max_end_month < horizon_months * 0.65:
            add_warn(
                "TIMELINE_UNDERUTILIZED",
                f"Schedule ends at month {max_end_month}, well under {horizon_months}-month horizon; verify thesis defense/writing buffer.",
                "schedule_milestones",
            )

    # Timeline gap check
    if min_start_month is not None and max_end_month >= 1:
        uncovered = [m for m in range(1, int(max_end_month) + 1) if m not in covered_months]
        if uncovered:
            add_warn("TIMELINE_GAP", f"Schedule has uncovered month(s) with no active phase: {uncovered}.", "schedule_milestones")

    # Workload skew check
    if len(phases) >= 3 and len(step_ids) >= 4:
        for pi, ph in enumerate(phases, 1):
            if not isinstance(ph, dict):
                continue
            pid = str(ph.get("phase_id") or f"P{pi}")
            cnt = len(as_list(ph.get("step_ids")))
            if cnt / max(1, len(step_ids)) > 0.65:
                add_warn(
                    "WORKLOAD_SKEW",
                    f"Phase {pid} concentrates {cnt}/{len(step_ids)} technical steps (>65%); rebalance milestones.",
                    pid,
                )

    # Unscheduled steps check
    for sid in sorted(step_ids):
        if not step_to_phases.get(sid):
            add_err("UNSCHEDULED_STEP", f"Technical route step {sid} is not scheduled in any phase.", sid)

    # Budget arithmetic check
    total_allocated_budget = round(sum(v for _, v in phase_budgets), 2) if phase_budgets else None
    if budget_cap is not None and total_allocated_budget is not None:
        if total_allocated_budget > budget_cap * 1.001:
            add_err(
                "BUDGET_EXCEEDS_CAP",
                f"Sum of phase budget allocations ({total_allocated_budget}) exceeds budget cap ({budget_cap}).",
                "budget",
            )
    if plan.get("stated_budget_total") is not None and total_allocated_budget is not None:
        stated_b = float(plan["stated_budget_total"])
        if abs(stated_b - total_allocated_budget) > max(1.0, stated_b * 0.005):
            add_err(
                "BUDGET_ARITHMETIC_MISMATCH",
                f"Stated budget total ({stated_b}) does not equal sum of itemized allocations ({total_allocated_budget}).",
                "budget",
            )

    # DAG Dependency, Chronology, Critical Path & Parallel Track computation
    adj = defaultdict(list)
    indeg = {sid: 0 for sid in step_ids}
    step_window = {}
    for sid in step_ids:
        ivs = [phase_intervals[pid] for pid in step_to_phases.get(sid, []) if pid in phase_intervals]
        if ivs:
            step_window[sid] = (min(x[0] for x in ivs), max(x[1] for x in ivs))

    for sid, st in step_map.items():
        deps = [str(d) for d in as_list(st.get("depends_on")) if d]
        for dep in deps:
            if dep == sid:
                add_err("DEPENDENCY_CYCLE", f"Step {sid} depends on itself.", sid)
                continue
            if dep not in step_ids:
                add_err("UNKNOWN_DEPENDENCY", f"Step {sid} depends on unknown step_id '{dep}'.", sid)
                continue
            adj[dep].append(sid)
            indeg[sid] += 1
            # Chronological check
            if dep in step_window and sid in step_window:
                u_s, u_e = step_window[dep]
                v_s, v_e = step_window[sid]
                if v_s < u_s or v_e < u_e:
                    add_err(
                        "DEPENDENCY_TIMELINE_INVERSION",
                        f"Step {sid} (M{v_s:g}-M{v_e:g}) depends on {dep} (M{u_s:g}-M{u_e:g}), but finishes or starts earlier than prerequisite.",
                        f"{dep}->{sid}",
                    )
                elif v_s < u_e:
                    add_warn(
                        "FAST_TRACK_OVERLAP",
                        f"Step {sid} (starts M{v_s:g}) overlaps prerequisite {dep} (ends M{u_e:g}); verify partial-handoff feasibility.",
                        f"{dep}->{sid}",
                    )

    # Topological sort & Critical Path
    q = deque([s for s, deg in indeg.items() if deg == 0])
    topo = []
    while q:
        u = q.popleft()
        topo.append(u)
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    has_cycle = len(topo) < len(step_ids)
    critical_path = []
    critical_path_months = 0.0
    if has_cycle:
        cyc_nodes = sorted(step_ids - set(topo))
        add_err("DEPENDENCY_CYCLE", f"Dependency cycle detected involving steps: {', '.join(cyc_nodes)}.", "technical_route")
    elif topo:
        def step_dur(s):
            if s in step_window:
                return max(1.0, step_window[s][1] - step_window[s][0] + 1.0)
            return 1.0

        dist = {s: step_dur(s) for s in topo}
        prev = {s: None for s in topo}
        for u in topo:
            for v in adj[u]:
                cand = dist[u] + step_dur(v)
                if cand > dist[v]:
                    dist[v] = cand
                    prev[v] = u
        end_node = max(topo, key=lambda s: dist[s])
        critical_path_months = round(dist[end_node], 2)
        cur = end_node
        while cur is not None:
            critical_path.append(cur)
            cur = prev[cur]
        critical_path.reverse()

    # Reachability for Parallel Tracks detection (independent steps with overlapping months)
    reachable = {s: set() for s in step_ids}
    if not has_cycle:
        for u in reversed(topo):
            for v in adj[u]:
                reachable[u].add(v)
                reachable[u].update(reachable[v])

    parallel_tracks = []
    sorted_sids = sorted(step_window.keys())
    for i in range(len(sorted_sids)):
        for j in range(i + 1, len(sorted_sids)):
            a, b = sorted_sids[i], sorted_sids[j]
            if b in reachable[a] or a in reachable[b]:
                continue
            a_s, a_e = step_window[a]
            b_s, b_e = step_window[b]
            ov_s, ov_e = max(a_s, b_s), min(a_e, b_e)
            if ov_s <= ov_e:
                parallel_tracks.append({
                    "steps": [a, b],
                    "overlap_months": [ov_s, ov_e],
                })

    # --- 8. Element 6: Risks & Contingency Plans ---
    covered_risk_cats = set()
    if not risks:
        add_err("MISSING_RISK_PLAN", "No risks or fallback contingency plans defined.", "risks")
    for rki, rk in enumerate(risks, 1):
        if not isinstance(rk, dict):
            continue
        rkid = str(rk.get("risk_id") or f"R{rki}")
        cat = canonical_risk_category(rk.get("category"))
        if cat in REQUIRED_RISK_CATEGORIES:
            covered_risk_cats.add(cat)
        missing_rf = [
            f for f in ("description", "trigger_signal", "impact_scope", "fallback_plan", "decision_timepoint")
            if not str(rk.get(f) or "").strip()
        ]
        if missing_rf:
            add_err(
                "INCOMPLETE_RISK_ENTRY",
                f"Risk {rkid} ({cat}) missing required field(s): {', '.join(missing_rf)}.",
                rkid,
            )
        dt_month = parse_month_number(rk.get("decision_timepoint"))
        if horizon_months is not None and dt_month is not None and dt_month > horizon_months + 1e-6:
            add_err(
                "RISK_GATE_OUT_OF_HORIZON",
                f"Risk {rkid} decision_timepoint (M{dt_month:g}) exceeds project horizon ({horizon_months} months).",
                rkid,
            )

    for req_cat in REQUIRED_RISK_CATEGORIES:
        if req_cat not in covered_risk_cats:
            add_err(
                f"MISSING_RISK_CATEGORY:{req_cat}",
                f"Risk register does not cover mandatory risk category '{req_cat}'.",
                "risks",
            )

    # --- 9. Element 7: Expected Outcomes ---
    rq_to_outcomes = defaultdict(list)
    if not outcomes:
        add_err("MISSING_EXPECTED_OUTCOMES", "No expected outcomes defined.", "expected_outcomes")
    for oi, out in enumerate(outcomes, 1):
        if not isinstance(out, dict):
            continue
        oid = str(out.get("out_id") or f"OUT{oi}")
        lrqs = [str(x) for x in as_list(out.get("linked_rq_ids") or out.get("rq_ids")) if x]
        if not lrqs:
            add_warn("DISCONNECTED_OUTCOME", f"Expected outcome {oid} is not mapped to any RQ.", oid)
        for lr in lrqs:
            if rq_ids and lr not in rq_ids:
                add_err("UNKNOWN_RQ_REF", f"Outcome {oid} references unknown RQ '{lr}'.", oid)
            rq_to_outcomes[lr].append(oid)
        if not str(out.get("assessment_criteria") or out.get("verification_method") or "").strip():
            add_err("MISSING_OUTCOME_ASSESSMENT", f"Expected outcome {oid} lacks verifiable assessment_criteria.", oid)

    # --- 10. Closed-Loop Traceability Matrix per RQ ---
    traceability_matrix = []
    closed_loop_count = 0
    for rqid in sorted(rq_ids):
        l_gaps = rq_to_gaps.get(rqid, [])
        l_objs = rq_to_objs.get(rqid, [])
        l_chs = rq_to_chs.get(rqid, [])
        l_steps = rq_to_steps.get(rqid, [])
        l_phases = sorted({p for s in l_steps for p in step_to_phases.get(s, [])})
        l_outs = rq_to_outcomes.get(rqid, [])
        has_val = bool(rq_has_valid_val.get(rqid, False))

        if not l_objs:
            add_err("UNMAPPED_RQ_NO_OBJECTIVE", f"{rqid} has no linked measurable Objective.", rqid)
        if not l_chs:
            add_err("UNMAPPED_RQ_NO_CHAPTER", f"{rqid} has no linked Research Content / Chapter.", rqid)
        if not l_steps:
            add_err("UNMAPPED_RQ_NO_TECH_STEP", f"{rqid} has no linked Technical Route step.", rqid)
        if not has_val:
            add_err("UNMAPPED_RQ_NO_VALIDATION", f"{rqid} has no complete Validation Plan (metrics + baselines).", rqid)
        if not l_phases:
            add_err("UNMAPPED_RQ_UNSCHEDULED", f"{rqid} is not mapped to any scheduled Milestone/Phase.", rqid)
        if not l_outs:
            add_err("UNMAPPED_RQ_NO_OUTCOME", f"{rqid} has no linked Expected Outcome.", rqid)

        is_closed = all([l_gaps, l_objs, l_chs, l_steps, has_val, l_phases, l_outs])
        if is_closed:
            closed_loop_count += 1
        traceability_matrix.append({
            "rq_id": rqid,
            "gaps": l_gaps,
            "objectives": l_objs,
            "chapters": l_chs,
            "tech_steps": l_steps,
            "has_validation_with_baselines": has_val,
            "schedule_phases": l_phases,
            "expected_outcomes": l_outs,
            "is_closed_loop": is_closed,
        })

    closed_loop_ratio = round(closed_loop_count / len(rq_ids), 3) if rq_ids else 0.0

    # Generate ready-to-paste Markdown traceability table + Mermaid Route & Gantt diagrams
    md_trace_lines = [
        "| RQ | Gap(s) | Objective(s) | Chapter(s) | Tech Step(s) | Validation (Metrics+Baselines) | Phase(s) | Outcome(s) | Closed-Loop |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in traceability_matrix:
        md_trace_lines.append(
            f"| {row['rq_id']} | {', '.join(row['gaps']) or 'MISSING'} | {', '.join(row['objectives']) or 'MISSING'} "
            f"| {', '.join(row['chapters']) or 'MISSING'} | {', '.join(row['tech_steps']) or 'MISSING'} "
            f"| {'YES' if row['has_validation_with_baselines'] else 'MISSING'} | {', '.join(row['schedule_phases']) or 'MISSING'} "
            f"| {', '.join(row['expected_outcomes']) or 'MISSING'} | {'PASS' if row['is_closed_loop'] else 'BROKEN'} |"
        )

    mermaid_route_lines = ["flowchart LR"]
    for sid in sorted(step_ids):
        nm = str(step_map[sid].get("name") or sid).replace('"', "'")
        win = step_window.get(sid)
        wtxt = f" (M{win[0]:g}-M{win[1]:g})" if win else ""
        mermaid_route_lines.append(f'    {sid}["{sid}: {nm}{wtxt}"]')
    for u, vs in adj.items():
        for v in vs:
            mermaid_route_lines.append(f"    {u} --> {v}")

    mermaid_gantt_lines = ["| Phase | Months | Steps | Deliverables | Acceptance Criteria |", "|---|---|---|---|---|"]
    for pi, ph in enumerate(phases, 1):
        if not isinstance(ph, dict):
            continue
        pid = str(ph.get("phase_id") or f"P{pi}")
        nm = str(ph.get("name") or pid)
        iv = phase_intervals.get(pid)
        iv_txt = f"M{iv[0]:g}-M{iv[1]:g}" if iv else "TBD"
        mermaid_gantt_lines.append(
            f"| {pid}: {nm} | {iv_txt} | {', '.join(as_list(ph.get('step_ids')))} "
            f"| {'; '.join(str(d) for d in as_list(ph.get('deliverables')))} "
            f"| {str(ph.get('acceptance_criteria') or '')} |"
        )

    # Diagnostic readiness scorecard (clearly marked internal structural diagnostic, NOT benchmark score)
    seven_elements_present = {
        "1_background_and_gaps": bool(gaps),
        "2_problem_definition_rqs": bool(rqs),
        "3_objectives": bool(objectives),
        "4_technical_route_and_contents": bool(chapters and steps),
        "5_schedule_milestones": bool(phases),
        "6_risks_4_categories": len(covered_risk_cats) == len(REQUIRED_RISK_CATEGORIES),
        "7_expected_outcomes": bool(outcomes),
    }

    verdict = "PASS" if not errors else "FAIL"
    audit_obj = {
        "schema_version": "proposal_audit.v1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "seven_elements_coverage": seven_elements_present,
        "closed_loop_coverage_ratio": closed_loop_ratio,
        "traceability_matrix": traceability_matrix,
        "schedule_analysis": {
            "horizon_months": horizon_months,
            "scheduled_max_end_month": max_end_month,
            "within_horizon": (horizon_months is None) or (max_end_month <= horizon_months + 1e-6),
            "dependency_cycle_detected": has_cycle,
            "topological_order": topo,
            "critical_path_steps": critical_path,
            "critical_path_duration_months": critical_path_months,
            "parallel_tracks": parallel_tracks,
            "budget_cap": budget_cap,
            "total_allocated_budget": total_allocated_budget,
        },
        "risk_coverage": {
            "covered_categories": sorted(covered_risk_cats),
            "missing_categories": sorted(set(REQUIRED_RISK_CATEGORIES) - covered_risk_cats),
        },
        "generated_artifacts": {
            "markdown_traceability_table": "\n".join(md_trace_lines),
            "mermaid_technical_route": "\n".join(mermaid_route_lines),
            "markdown_schedule_table": "\n".join(mermaid_gantt_lines),
        },
        "internal_structural_readiness": {
            "note": "Deterministic structural diagnostic only; NOT an official platform benchmark score.",
            "rubric_loaded": bool(rubric),
            "seven_elements_complete": all(seven_elements_present.values()),
            "closed_loop_complete": closed_loop_ratio == 1.0 and len(rq_ids) > 0,
            "schedule_and_dag_valid": not has_cycle and ((horizon_months is None) or (max_end_month <= horizon_months + 1e-6)),
        },
    }
    return audit_obj


def build_early_checkpoint(case_data, index_data, plan, audit_obj):
    """Build an honest Stage-2 partial Harbor result.json preserving case_id and output_contract fields."""
    case_id = (case_data or {}).get("case_id") or (index_data or {}).get("case_id") or "UNKNOWN_CASE_ID"
    req_fields = list((index_data or {}).get("output_contract_required_fields") or [])
    if not req_fields and isinstance(case_data, dict):
        oc = case_data.get("output_contract")
        if isinstance(oc, dict):
            for k in ("required_fields", "required"):
                if isinstance(oc.get(k), list):
                    req_fields.extend(str(x) for x in oc[k])
            if isinstance(oc.get("fields"), dict):
                req_fields.extend(str(x) for x in oc["fields"].keys())
            elif isinstance(oc.get("properties"), dict):
                req_fields.extend(str(x) for x in oc["properties"].keys())
            if not req_fields:
                req_fields.extend(str(x) for x in oc.keys() if x not in {"version", "format", "description", "notes"})
        elif isinstance(oc, list):
            req_fields.extend(str(x) for x in oc if isinstance(x, str))
    req_fields = list(dict.fromkeys(req_fields))

    missing_tags = [m["tag"] for m in (index_data or {}).get("missing_in_source", [])]
    conflict_tags = [c["tag"] for c in (index_data or {}).get("source_conflicts", [])]
    degraded = (index_data or {}).get("degraded_or_unreadable_files", [])

    sources_out = [
        {"source_id": s["source_id"], "file": s["file"], "status": s["status"]}
        for s in (index_data or {}).get("sources", [])
    ]

    result = {
        "case_id": case_id,
        "status": "partial_checkpoint",
        "stage": "stage2_structure_audited",
        "title": plan.get("title") or "[TO_BE_CONFIRMED]",
        "proposal_plan_summary": {
            "seven_elements_coverage": audit_obj["seven_elements_coverage"],
            "closed_loop_coverage_ratio": audit_obj["closed_loop_coverage_ratio"],
            "structural_audit_verdict": audit_obj["verdict"],
            "error_count": audit_obj["error_count"],
        },
        "sources": sources_out,
        "uncertainty": {
            "missing_material": missing_tags,
            "undeterminable": conflict_tags + [
                f"[TO_BE_CONFIRMED] Structural audit has {audit_obj['error_count']} unresolved error(s) pending Stage-3 prose drafting."
            ],
            "execution_failure": [f"[UNREADABLE:{d['file']}] {d['reason']}" for d in degraded],
        },
        "change_records": [
            {
                "stage": "stage2_checkpoint",
                "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "action": "Generated early structural checkpoint after deterministic closed-loop & schedule audit.",
                "remaining_work": "Draft full editable proposal manuscript, populate all final output_contract fields, and run Stage-4 grounding verification.",
            }
        ],
    }

    # Ensure every field required by output_contract exists cleanly as an honest partial placeholder
    for fld in req_fields:
        if fld not in result:
            result[fld] = f"[PARTIAL_CHECKPOINT_PENDING:{fld}]"
    return result


def main():
    ap = argparse.ArgumentParser(description="Audit thesis proposal / research plan structural coherence and schedule.")
    ap.add_argument("--index", required=True, help="Path to proposal_index.json from Script 1.")
    ap.add_argument("--plan", required=True, help="Path to structured proposal_plan.json.")
    ap.add_argument("--draft-md", default=None, help="Optional drafted Markdown proposal for boilerplate/prose checks.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json (used for --init-checkpoint).")
    ap.add_argument("--rubric", default=None, help="Optional path to proposal_defense_rubric.json.")
    ap.add_argument("--out", default="/app/work/proposal_audit.json", help="Output path for audit report JSON.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2 early checkpoint result.json.")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any structural ERROR is found.")
    args = ap.parse_args()

    index_data = load_json(args.index) if os.path.isfile(args.index) else {}
    plan = load_json(args.plan)
    case_data = load_json(args.case_json) if (args.case_json and os.path.isfile(args.case_json)) else {}
    rubric = load_json(args.rubric) if (args.rubric and os.path.isfile(args.rubric)) else None
    draft_text = None
    if args.draft_md and os.path.isfile(args.draft_md):
        with open(args.draft_md, "r", encoding="utf-8") as f:
            draft_text = f.read()

    audit_obj = audit_proposal_structure(plan, index_data, draft_text=draft_text, rubric=rubric)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(audit_obj, f, ensure_ascii=False, indent=2)

    if args.init_checkpoint:
        ckpt = build_early_checkpoint(case_data, index_data, plan, audit_obj)
        os.makedirs(os.path.dirname(os.path.abspath(args.init_checkpoint)), exist_ok=True)
        with open(args.init_checkpoint, "w", encoding="utf-8", newline="\n") as f:
            json.dump(ckpt, f, ensure_ascii=False, indent=2)
        print(f"  checkpoint -> {args.init_checkpoint}")

    print(
        f"[{audit_obj['verdict']}] proposal_structure_audit | errors={audit_obj['error_count']} "
        f"| warnings={audit_obj['warning_count']} | closed_loop={audit_obj['closed_loop_coverage_ratio']:.2f} "
        f"| critical_path={'->'.join(audit_obj['schedule_analysis']['critical_path_steps']) or 'N/A'}"
    )
    for err in audit_obj["errors"]:
        print(f"  ERROR [{err['code']}] ({err.get('target')}): {err['message']}")
    for warn in audit_obj["warnings"]:
        print(f"  WARN  [{warn['code']}] ({warn.get('target')}): {warn['message']}")

    if args.strict and audit_obj["error_count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
