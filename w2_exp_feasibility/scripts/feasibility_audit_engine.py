#!/usr/bin/env python3
"""Script 2: Deterministic Quantitative, Bounds, Power, FMEA & Multi-Plan Feasibility Audit Engine.

Consumes /app/work/feasibility_index.json (from Script 1) and produces:
  - /app/work/feasibility_audit.json       (complete 7-axis quantitative audit, FMEA, version diffs, verdict)
  - /app/work/feasibility_draft.md         (optional structured Markdown report draft from template)
  - /app/output/result.json                (optional early honest checkpoint via --init-checkpoint)

Python 3.8+ standard library baseline (pure-Python normal/t statistical power & MDE engine,
with optional scipy.stats refinement when installed).
"""

import argparse
import datetime
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple


ALLOWED_VERDICTS = (
    "feasible",
    "feasible_with_modifications",
    "high_risk_conditional",
    "infeasible",
    "insufficient_information",
)

VERDICT_RANK = {
    "feasible": 5,
    "feasible_with_modifications": 4,
    "high_risk_conditional": 3,
    "insufficient_information": 2,
    "infeasible": 1,
}

DEFAULT_THRESHOLDS = {
    "budget_tight_utilization_ratio": 0.90,
    "schedule_tight_utilization_ratio": 0.90,
    "min_acceptable_power": 0.80,
    "severe_underpower_threshold": 0.50,
    "min_replicates_per_group_warning": 3,
    "default_alpha_for_estimate": 0.05,
    "default_effect_size_cohen_d_for_estimate": 0.8,
    "fmea_high_rpn": 36,
    "fmea_medium_rpn": 16,
}

ETHICS_APPROVAL_GUIDANCE = {
    "human_subjects": {
        "required_tier": "Institutional Review Board (IRB) / Medical Ethics Committee",
        "required_docs": ["Protocol synopsis", "Informed consent form (ICF)", "Sample transfer/de-identification plan", "PI ethics training certificate"],
        "typical_lead_days_note": "Typically 14-60 days [NEEDS_LAB_VERIFICATION]",
    },
    "animal_research": {
        "required_tier": "IACUC / Laboratory Animal Ethics Committee",
        "required_docs": ["IACUC animal protocol (3Rs justification)", "Veterinary care & humane endpoint SOP", "Animal facility housing reservation"],
        "typical_lead_days_note": "Typically 14-45 days [NEEDS_LAB_VERIFICATION]",
    },
    "biosafety": {
        "required_tier": "Institutional Biosafety Committee (IBC) & BSL-rated Facility Sign-off",
        "required_docs": ["Agent risk group assessment", "BSL containment & SOP checklist", "Biohazard waste disposal registration"],
        "typical_lead_days_note": "Typically 7-30 days [NEEDS_LAB_VERIFICATION]",
    },
    "hazardous_chemicals": {
        "required_tier": "EHS / Hazardous & Controlled Chemical Safety Office",
        "required_docs": ["MSDS/SDS dossier", "Fume hood/containment & PPE SOP", "Controlled chemical purchase permit & waste log"],
        "typical_lead_days_note": "Typically 5-21 days [NEEDS_LAB_VERIFICATION]",
    },
    "personal_data": {
        "required_tier": "Data Governance / Privacy Officer (PIPL / GDPR / HIPAA review)",
        "required_docs": ["Data protection impact assessment", "De-identification/encryption protocol", "Data use agreement (DUA)"],
        "typical_lead_days_note": "Typically 10-30 days [NEEDS_LAB_VERIFICATION]",
    },
}


def safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(val).replace(",", ""))
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def safe_int(val: Any) -> Optional[int]:
    f = safe_float(val)
    return int(round(f)) if f is not None else None


# ---------------------------------------------------------------------------
# Pure-Python Statistical Power & Minimum Detectable Effect Engine
# ---------------------------------------------------------------------------

def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation for standard normal inverse CDF (error < 1.15e-9)."""
    if p <= 0.0:
        return -1e9
    if p >= 1.0:
        return 1e9
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        )
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        )
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r) + 1.0
    )


def t_ppf_approx(p: float, df: int) -> float:
    """Cornish-Fisher expansion for Student's t quantile (pure Python fallback)."""
    if df <= 0:
        return norm_ppf(p)
    if df == 1:
        return math.tan(math.pi * (p - 0.5))
    if df == 2:
        return (2.0 * p - 1.0) * math.sqrt(2.0 / max(4.0 * p * (1.0 - p), 1e-12))
    z = norm_ppf(p)
    g1 = (z ** 3 + z) / 4.0
    g2 = (5.0 * z ** 5 + 16.0 * z ** 3 + 3.0 * z) / 96.0
    g3 = (3.0 * z ** 7 + 19.0 * z ** 5 + 17.0 * z ** 3 - 15.0 * z) / 384.0
    g4 = (79.0 * z ** 9 + 776.0 * z ** 7 + 1482.0 * z ** 5 - 1920.0 * z ** 3 - 945.0 * z) / 92160.0
    return z + g1 / df + g2 / (df ** 2) + g3 / (df ** 3) + g4 / (df ** 4)


def two_sample_t_power(n_per_group: int, effect_d: float, alpha: float = 0.05) -> Tuple[float, str]:
    """Compute two-sided two-sample Student t power using scipy.stats if present else pure Python."""
    if n_per_group < 2:
        return 0.0, "insufficient_df"
    df = 2 * n_per_group - 2
    ncp = abs(effect_d) * math.sqrt(n_per_group / 2.0)

    try:
        from scipy import stats  # type: ignore
        t_crit = float(stats.t.ppf(1.0 - alpha / 2.0, df))
        power = float(1.0 - stats.nct.cdf(t_crit, df, ncp) + stats.nct.cdf(-t_crit, df, ncp))
        return max(0.0, min(1.0, power)), "scipy_exact_nct"
    except Exception:
        pass

    # Pure-Python Patnaik/normal-to-noncentral-t approximation (accurate to ~0.01-0.02 even for small df)
    t_crit = t_ppf_approx(1.0 - alpha / 2.0, df)
    # Transform noncentral t critical threshold to normal z via Johnson-Welch approximation
    denom = math.sqrt(1.0 + (t_crit * t_crit) / (2.0 * df))
    z_upper = (t_crit * (1.0 - 1.0 / (4.0 * df)) - ncp) / denom
    z_lower = (-t_crit * (1.0 - 1.0 / (4.0 * df)) - ncp) / denom
    power = (1.0 - norm_cdf(z_upper)) + norm_cdf(z_lower)
    return max(0.0, min(1.0, power)), "pure_python_t_approx"


def required_n_for_power(effect_d: float, target_power: float = 0.80, alpha: float = 0.05, max_n: int = 2000) -> int:
    if effect_d <= 1e-6:
        return max_n
    for n in range(2, max_n + 1):
        pw, _ = two_sample_t_power(n, effect_d, alpha)
        if pw >= target_power:
            return n
    return max_n


def mde_for_n(n_per_group: int, target_power: float = 0.80, alpha: float = 0.05) -> Optional[float]:
    if n_per_group < 2:
        return None
    lo, hi = 0.01, 15.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        pw, _ = two_sample_t_power(n_per_group, mid, alpha)
        if pw < target_power:
            lo = mid
        else:
            hi = mid
    return round(hi, 3)


# ---------------------------------------------------------------------------
# Catalog lookup helpers
# ---------------------------------------------------------------------------

def match_catalog_entry(catalog: Dict[str, Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    if not query or not catalog:
        return None
    q = query.strip().lower()
    if query in catalog:
        return catalog[query]
    for k, v in catalog.items():
        if k.lower() == q or str(v.get("name", "")).lower() == q or str(v.get("model", "")).lower() == q:
            return v
    for k, v in catalog.items():
        hay = f"{k} {v.get('name', '')} {v.get('model', '')}".lower()
        if q in hay or (len(k) >= 3 and k.lower() in q):
            return v
    return None


def norm_param_key(name: str) -> str:
    s = name.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "temp": "temperature_c",
        "temp_c": "temperature_c",
        "temperature": "temperature_c",
        "incubation_temp_c": "temperature_c",
        "centrifuge_rpm": "rpm",
        "speed_rpm": "rpm",
        "gpu_vram_gb": "vram_gb",
        "memory_gb": "vram_gb",
        "gpu_memory_gb": "vram_gb",
        "job_walltime_h": "walltime_h",
        "runtime_h": "walltime_h",
        "pressure": "pressure_bar",
        "voltage": "voltage_v",
    }
    return aliases.get(s, s)


# ---------------------------------------------------------------------------
# Core Per-Plan Audit
# ---------------------------------------------------------------------------

def audit_single_plan(
    plan: Dict[str, Any],
    contract: Dict[str, Any],
    index_doc: Dict[str, Any],
    thresholds: Dict[str, Any],
) -> Dict[str, Any]:
    plan_id = str(plan.get("plan_id") or "plan_default")
    version_label = str(plan.get("version_label") or plan_id)
    plan_locator = str(plan.get("source_locator") or "input_corpus")
    prose = plan.get("prose_signals") or {}
    design = plan.get("experimental_design") or {}

    findings: List[Dict[str, Any]] = []
    source_grounded_facts: List[Dict[str, Any]] = []
    planning_assumptions: List[Dict[str, Any]] = []
    missing_information_blockers: List[Dict[str, Any]] = []
    confirmations_and_gates: List[Dict[str, Any]] = []
    fmea_items: List[Dict[str, Any]] = []
    redesign_options: List[Dict[str, Any]] = []

    def add_finding(axis: str, check_id: str, classification: str, title: str, detail: str, locator: str, action: str, resource_state: str = "n/a") -> None:
        findings.append({
            "axis": axis,
            "check_id": check_id,
            "classification": classification,  # pass | hard_blocker | solvable_constraint | assumption_risk | missing_info_gap
            "title": title,
            "detail": detail,
            "locator": locator,
            "resource_state": resource_state,
            "action": action,
        })
        if classification == "missing_info_gap":
            missing_information_blockers.append({
                "axis": axis,
                "item": title,
                "detail": detail,
                "locator": locator,
                "tag": "[NOT_REPORTED]",
            })

    # -----------------------------------------------------------------------
    # AXIS 1: Hypotheses, Variables & Readouts
    # -----------------------------------------------------------------------
    hyps = plan.get("hypotheses") or prose.get("hypotheses") or []
    if isinstance(hyps, str):
        hyps = [{"text": hyps, "locator": plan_locator}]
    readouts = plan.get("readout_criteria") or plan.get("acceptance_criteria") or prose.get("readout_criteria") or []
    if isinstance(readouts, str):
        readouts = [{"text": readouts, "locator": plan_locator}]

    if hyps:
        source_grounded_facts.append({"axis": "A1_hypotheses_and_variables", "fact": f"Plan states {len(hyps)} hypothesis/objective statement(s)", "locator": hyps[0].get("locator", plan_locator) if isinstance(hyps[0], dict) else plan_locator})
        add_finding("A1_hypotheses_and_variables", "C01_testable_hypothesis", "pass", "Testable hypothesis present", "Objective/hypothesis documented in source.", plan_locator, "Confirm primary endpoint alignment with PI.")
    else:
        add_finding("A1_hypotheses_and_variables", "C01_testable_hypothesis", "missing_info_gap", "Testable hypothesis not explicitly stated [NOT_REPORTED]", "No explicit hypothesis or testable primary research question extracted from plan.", plan_locator, "Define an explicit falsifiable hypothesis with quantitative direction before execution.")

    if readouts:
        source_grounded_facts.append({"axis": "A1_hypotheses_and_variables", "fact": f"Plan defines {len(readouts)} readout/acceptance criterion(a)", "locator": readouts[0].get("locator", plan_locator) if isinstance(readouts[0], dict) else plan_locator})
        add_finding("A1_hypotheses_and_variables", "C02_variables_and_readouts", "pass", "Readout/pass-fail criteria documented", "Quantitative endpoint or acceptance criteria found.", plan_locator, "Verify readout instrument LOD/LOQ covers expected signal range.")
    else:
        add_finding("A1_hypotheses_and_variables", "C02_variables_and_readouts", "solvable_constraint", "Missing quantitative pass/fail readout criteria [NOT_REPORTED]", "Plan does not state explicit quantitative success/failure or assay readout thresholds.", plan_locator, "Add explicit quantitative primary endpoint, assay metric, and pass/fail decision threshold.")

    # -----------------------------------------------------------------------
    # AXIS 4a (Computed early so Budget/Timeline/Power use exact run counts)
    # Sample / Run Matrix Arithmetic
    # -----------------------------------------------------------------------
    factors = design.get("factors") or prose.get("factors") or []
    factor_breakdown: List[Dict[str, Any]] = []
    factorial_conditions = 1
    has_factors = False
    for f in factors:
        if isinstance(f, dict):
            lv = f.get("levels")
            lv_count = len(lv) if isinstance(lv, list) else safe_int(lv)
            fname = str(f.get("name") or f"factor_{len(factor_breakdown) + 1}")
            if lv_count and lv_count > 0:
                has_factors = True
                factorial_conditions *= lv_count
                factor_breakdown.append({"name": fname, "level_count": lv_count, "levels": lv if isinstance(lv, list) else None})
        elif isinstance(f, int) and f > 0:
            has_factors = True
            factorial_conditions *= f
            factor_breakdown.append({"name": f"factor_{len(factor_breakdown) + 1}", "level_count": f, "levels": None})

    raw_rep = design.get("replicates")
    if raw_rep is None and isinstance(prose.get("replicates"), dict):
        raw_rep = prose["replicates"].get("value")
    replicates_reported = safe_int(raw_rep) is not None
    replicates = safe_int(raw_rep) if replicates_reported else 1
    if not replicates_reported:
        planning_assumptions.append({
            "axis": "A4_timeline_and_budget",
            "assumption": "Replicates count was not reported; arithmetic uses replicates=1 as a lower-bound placeholder [ASSUMED_FOR_ESTIMATE].",
            "tag": "[ASSUMED_FOR_ESTIMATE]",
        })

    raw_batches = design.get("batches")
    if raw_batches is None and isinstance(prose.get("batches"), dict):
        raw_batches = prose["batches"].get("value")
    batches = safe_int(raw_batches) if safe_int(raw_batches) is not None else 1

    control_runs = safe_int(design.get("control_runs")) or 0

    raw_explicit_runs = design.get("explicit_total_runs") or plan.get("stated_total_runs")
    if raw_explicit_runs is None and isinstance(prose.get("explicit_total_runs"), dict):
        raw_explicit_runs = prose["explicit_total_runs"].get("value")
    explicit_total_runs = safe_int(raw_explicit_runs)

    if has_factors:
        computed_total_runs = factorial_conditions * replicates * batches + control_runs
        formula_str = f"({' * '.join(str(fb['level_count']) for fb in factor_breakdown)}) * {replicates} replicates * {batches} batches + {control_runs} controls = {computed_total_runs}"
    elif explicit_total_runs is not None:
        computed_total_runs = explicit_total_runs
        formula_str = f"explicit_total_runs = {computed_total_runs}"
    elif replicates_reported:
        groups = safe_int(design.get("groups")) or 2
        computed_total_runs = groups * replicates * batches + control_runs
        formula_str = f"{groups} groups * {replicates} replicates * {batches} batches + {control_runs} controls = {computed_total_runs}"
        if design.get("groups") is None:
            planning_assumptions.append({
                "axis": "A4_timeline_and_budget",
                "assumption": "Group count defaulted to 2 (treatment vs control) for total run estimate [ASSUMED_FOR_ESTIMATE].",
                "tag": "[ASSUMED_FOR_ESTIMATE]",
            })
    else:
        computed_total_runs = None
        formula_str = "[NOT_REPORTED] (neither factorial matrix nor explicit total run count provided)"

    run_matrix = {
        "factors": factor_breakdown,
        "factorial_conditions": factorial_conditions if has_factors else None,
        "replicates": replicates if replicates_reported else None,
        "batches": batches,
        "control_runs": control_runs,
        "computed_total_runs": computed_total_runs,
        "explicit_total_runs": explicit_total_runs,
        "formula": formula_str,
        "arithmetic_mismatch": False,
    }

    if computed_total_runs is not None:
        source_grounded_facts.append({"axis": "A4_timeline_and_budget", "fact": f"Computed total runs = {computed_total_runs} ({formula_str})", "locator": plan_locator})
        if explicit_total_runs is not None and has_factors and explicit_total_runs != computed_total_runs:
            run_matrix["arithmetic_mismatch"] = True
            add_finding(
                "A4_timeline_and_budget",
                "C08_combinatorial_run_arithmetic",
                "hard_blocker",
                f"Factorial run arithmetic contradiction: stated {explicit_total_runs} vs actual {computed_total_runs}",
                f"Plan prose/header states {explicit_total_runs} total runs, but exact factorial expansion yields {formula_str}.",
                plan_locator,
                f"Reconcile design matrix: either budget/schedule for all {computed_total_runs} runs or adopt a fractional factorial/screening subset.",
            )
        else:
            add_finding("A4_timeline_and_budget", "C08_combinatorial_run_arithmetic", "pass", f"Run matrix arithmetic verified ({computed_total_runs} runs)", formula_str, plan_locator, "Lock run randomization sheet before execution.")
    else:
        add_finding("A4_timeline_and_budget", "C08_combinatorial_run_arithmetic", "missing_info_gap", "Sample / run count not reported [NOT_REPORTED]", "Neither factor-level grid nor total run count is stated in plan.", plan_locator, "Specify exact experimental conditions, replicates, batches, and control run counts.")

    # -----------------------------------------------------------------------
    # AXIS 2: Controls, Replication & Statistical Power
    # -----------------------------------------------------------------------
    controls_struct = plan.get("controls") or []
    controls_prose = prose.get("controls_found") or []
    has_neg = False
    has_pos = False
    has_qc = False
    control_summary: List[str] = []

    for c in controls_struct:
        cstr = json.dumps(c, ensure_ascii=False).lower() if isinstance(c, dict) else str(c).lower()
        control_summary.append(str(c.get("type") or c.get("name") or c) if isinstance(c, dict) else str(c))
        if any(k in cstr for k in ("negative", "blank", "vehicle", "sham", "untreated", "baseline", "阴性", "空白", "基线")):
            has_neg = True
        if any(k in cstr for k in ("positive", "reference", "standard", "阳性")):
            has_pos = True
        if any(k in cstr for k in ("qc", "quality", "calibration", "internal", "质控")):
            has_qc = True
    for cp in controls_prose:
        ct = cp.get("type", "")
        control_summary.append(ct)
        if ct in ("negative_control", "blank_or_vehicle", "baseline_control"):
            has_neg = True
        if ct == "positive_control":
            has_pos = True
        if ct == "qc_gate":
            has_qc = True

    if has_neg and (has_pos or has_qc):
        add_finding("A2_controls_and_validation", "C03_control_design", "pass", "Negative/baseline and positive/QC controls present", f"Detected controls: {', '.join(sorted(set(control_summary)))}.", plan_locator, "Document quantitative QC pass/fail gates in lab SOP.")
    elif has_neg or has_pos or has_qc:
        missing_parts = []
        if not has_neg:
            missing_parts.append("negative/blank/baseline control")
        if not has_pos:
            missing_parts.append("positive/reference control")
        if not has_qc:
            missing_parts.append("in-process QC gate")
        add_finding("A2_controls_and_validation", "C03_control_design", "solvable_constraint", f"Incomplete control/QC suite (missing {', '.join(missing_parts)})", f"Only partial controls detected: {', '.join(sorted(set(control_summary)))}.", plan_locator, f"Add {', '.join(missing_parts)} and include them in total run/reagent arithmetic.")
    else:
        add_finding("A2_controls_and_validation", "C03_control_design", "solvable_constraint", "No negative, positive, or QC controls documented [NOT_REPORTED]", "Plan omits explicit control groups and quality-control gates.", plan_locator, "Insert negative/vehicle control, positive reference control, and pre-analysis QC pass/fail gate.")

    # Statistical power & MDE analysis
    raw_n = design.get("per_group_n")
    if raw_n is None and isinstance(prose.get("per_group_n"), dict):
        raw_n = prose["per_group_n"].get("value")
    if raw_n is None and replicates_reported:
        raw_n = replicates
    per_group_n = safe_int(raw_n)

    raw_d = design.get("effect_size_d")
    if raw_d is None and isinstance(prose.get("effect_size_d"), dict):
        raw_d = prose["effect_size_d"].get("value")
    effect_d_source = safe_float(raw_d)
    if effect_d_source is not None:
        effect_d = effect_d_source
        effect_d_basis = "source_grounded"
    else:
        effect_d = float(thresholds["default_effect_size_cohen_d_for_estimate"])
        effect_d_basis = "[ASSUMED_FOR_ESTIMATE]"
        planning_assumptions.append({
            "axis": "A2_controls_and_validation",
            "assumption": f"Effect size Cohen's d was not stated; power evaluated at benchmark large effect d={effect_d} [ASSUMED_FOR_ESTIMATE].",
            "tag": "[ASSUMED_FOR_ESTIMATE]",
        })

    raw_alpha = design.get("alpha")
    if raw_alpha is None and isinstance(prose.get("alpha"), dict):
        raw_alpha = prose["alpha"].get("value")
    alpha_source = safe_float(raw_alpha)
    if alpha_source is not None:
        alpha = alpha_source
        alpha_basis = "source_grounded"
    else:
        alpha = float(thresholds["default_alpha_for_estimate"])
        alpha_basis = "[ASSUMED_FOR_ESTIMATE]"
        planning_assumptions.append({
            "axis": "A2_controls_and_validation",
            "assumption": f"Significance level alpha was not stated; power evaluated at two-sided alpha={alpha} [ASSUMED_FOR_ESTIMATE].",
            "tag": "[ASSUMED_FOR_ESTIMATE]",
        })

    power_target = float(design.get("power_target") or thresholds["min_acceptable_power"])
    stat_audit: Dict[str, Any] = {
        "per_group_n": per_group_n,
        "effect_size_d": effect_d,
        "effect_size_basis": effect_d_basis,
        "alpha": alpha,
        "alpha_basis": alpha_basis,
        "target_power": power_target,
        "achieved_power": None,
        "power_method": None,
        "required_n_for_target_power": None,
        "mde_cohen_d_at_target_power": None,
        "status": "not_reported",
    }

    if per_group_n is None:
        add_finding("A2_controls_and_validation", "C04_statistical_power_and_replicates", "missing_info_gap", "Per-group sample size n not reported [NOT_REPORTED]", "Cannot verify statistical power without per-group replicate count n.", plan_locator, "Specify biological replicate count n per group and expected effect size / variance.")
    elif per_group_n < 2:
        stat_audit["achieved_power"] = 0.0
        stat_audit["status"] = "impossible_df"
        add_finding("A2_controls_and_validation", "C04_statistical_power_and_replicates", "hard_blocker", f"Per-group sample size n={per_group_n} cannot estimate variance", "At least n>=2 per group is required for within-group variance estimation (and much higher for adequate power).", plan_locator, f"Increase per-group biological replicates to at least n={required_n_for_power(effect_d, power_target, alpha)} (for d={effect_d}, power={power_target}).")
    else:
        pw, method = two_sample_t_power(per_group_n, effect_d, alpha)
        n_req = required_n_for_power(effect_d, power_target, alpha)
        mde = mde_for_n(per_group_n, power_target, alpha)
        stat_audit.update({
            "achieved_power": round(pw, 4),
            "power_method": method,
            "required_n_for_target_power": n_req,
            "mde_cohen_d_at_target_power": mde,
        })
        if pw < float(thresholds["severe_underpower_threshold"]):
            stat_audit["status"] = "severely_underpowered"
            add_finding(
                "A2_controls_and_validation",
                "C04_statistical_power_and_replicates",
                "solvable_constraint",
                f"Severely underpowered design: n={per_group_n}/group yields power={pw:.2f} (target {power_target:.2f})",
                f"At alpha={alpha} ({alpha_basis}) and Cohen's d={effect_d} ({effect_d_basis}), n={per_group_n}/group achieves only {pw:.1%} power (MDE at 80% power is d={mde}; reaching 80% power at d={effect_d} requires n={n_req}/group).",
                plan_locator,
                f"Either increase n/group from {per_group_n} to >= {n_req}, narrow primary contrast / paired design to boost SNR, or explicitly re-scope this run as a pilot variance-estimation study.",
            )
            fmea_items.append({
                "risk_id": f"FMEA-{len(fmea_items)+1:02d}",
                "axis": "A2_controls_and_validation",
                "failure_mode": f"False-negative inconclusive study due to severe underpower (n={per_group_n}, power={pw:.2f})",
                "severity": 4, "likelihood": 4, "detectability": 3, "rpn": 48,
                "fallback_path": f"Convert to staged pilot (estimate SD first) or expand to n={n_req}/group by dropping lower-priority factor levels.",
                "human_stop_go_gate": "Biostatistician/PI sign-off on minimum clinically/scientifically meaningful effect size and power >= 0.80.",
                "locator": plan_locator,
            })
            redesign_options.append({
                "option_id": f"OPT-{len(redesign_options)+1:02d}",
                "target_issue": "severe_underpower",
                "proposal": f"Increase biological replicates per group from n={per_group_n} to n={n_req} (or use paired within-subject/block design) to achieve >= {power_target:.0%} power at d={effect_d}.",
                "quantified_impact": f"Power improves from {pw:.1%} to >= {power_target:.0%}; MDE tightens from d={mde} to d={effect_d}; requires +{n_req - per_group_n} replicates per group.",
            })
        elif pw < power_target:
            stat_audit["status"] = "moderately_underpowered"
            add_finding(
                "A2_controls_and_validation",
                "C04_statistical_power_and_replicates",
                "solvable_constraint",
                f"Moderately underpowered design: n={per_group_n}/group yields power={pw:.2f} (< {power_target:.2f})",
                f"At alpha={alpha} ({alpha_basis}) and d={effect_d} ({effect_d_basis}), power is {pw:.1%} (MDE={mde}; n={n_req}/group needed for {power_target:.0%}).",
                plan_locator,
                f"Increase n/group from {per_group_n} to {n_req} or verify larger prior effect size >= {mde} from literature.",
            )
        else:
            stat_audit["status"] = "adequate"
            add_finding("A2_controls_and_validation", "C04_statistical_power_and_replicates", "pass", f"Statistical power adequate: n={per_group_n}/group achieves power={pw:.2f}", f"Exceeds target {power_target:.2f} at d={effect_d} ({effect_d_basis}), alpha={alpha} ({alpha_basis}); MDE={mde}.", plan_locator, "Record pre-specified statistical analysis plan before unblinding.")

    # -----------------------------------------------------------------------
    # AXIS 3 & 4b: Equipment, Materials, 4-State Availability & Budget Rollup
    # -----------------------------------------------------------------------
    eq_catalog = contract.get("equipment_catalog") or {}
    mat_catalog = contract.get("material_catalog") or {}
    eq_reqs = plan.get("equipment_requirements") or []
    mat_reqs = plan.get("material_requirements") or []
    steps = plan.get("steps") or []

    # Also infer equipment references from steps if equipment_requirements was empty
    seen_eq_names = {str(e.get("equipment_id") or e.get("name")) for e in eq_reqs if isinstance(e, dict)}
    for st in steps:
        if isinstance(st, dict) and st.get("equipment_id"):
            eid = str(st["equipment_id"])
            if eid not in seen_eq_names:
                eq_reqs.append({"equipment_id": eid, "name": eid, "locator": st.get("locator", plan_locator)})
                seen_eq_names.add(eid)

    equipment_audit: List[Dict[str, Any]] = []
    material_audit: List[Dict[str, Any]] = []
    budget_line_items: List[Dict[str, Any]] = []
    max_reagent_lead_days = 0.0
    max_booking_wait_days = 0.0
    missing_pricing_items: List[str] = []

    # Audit Equipment & Booking Costs
    for req in eq_reqs:
        if not isinstance(req, dict):
            req = {"name": str(req)}
        qname = str(req.get("equipment_id") or req.get("name") or "")
        req_loc = str(req.get("locator") or plan_locator)
        cat = match_catalog_entry(eq_catalog, qname)
        hours_needed = safe_float(req.get("hours_needed") or req.get("hours"))
        if hours_needed is None:
            # Sum from matching steps
            step_hrs = 0.0
            for st in steps:
                if isinstance(st, dict) and str(st.get("equipment_id") or "").lower() == qname.lower():
                    h = safe_float(st.get("occupancy_hours") or st.get("equipment_hours")) or 0.0
                    mult = (computed_total_runs or 1) if st.get("per_run") else (batches if st.get("per_batch") else 1)
                    step_hrs += h * mult
            hours_needed = step_hrs if step_hrs > 0 else None

        if cat is None:
            equipment_audit.append({"name": qname, "state": "unspecified", "catalog_locator": "[NOT_REPORTED]", "hours_needed": hours_needed})
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "missing_info_gap", f"Equipment '{qname}' not found in resource contract [NOT_REPORTED]", f"Required instrument '{qname}' is absent from organizer equipment catalog; cannot assume availability.", req_loc, f"Verify whether '{qname}' is available in-house, outsourceable, or needs procurement.")
            continue

        state = cat.get("state", "unspecified")
        cat_loc = str(cat.get("locator") or "resource_contract")
        source_grounded_facts.append({"axis": "A3_equipment_and_materials", "fact": f"Equipment '{cat.get('name')}' state={state}, hourly_rate={cat.get('hourly_rate')}, booking_wait_days={cat.get('booking_wait_days')}", "locator": cat_loc})

        wait_d = safe_float(cat.get("booking_wait_days")) or 0.0
        if state == "outsourceable" and safe_float(cat.get("outsource_turnaround_days")) is not None:
            wait_d = safe_float(cat.get("outsource_turnaround_days")) or 0.0
        max_booking_wait_days = max(max_booking_wait_days, wait_d)

        max_tot_h = safe_float(cat.get("max_total_hours"))
        line_cost = None
        pricing_basis = "[NOT_REPORTED]"
        if state == "outsourceable" and safe_float(cat.get("outsource_cost")) is not None:
            oc = float(cat["outsource_cost"])
            if cat.get("outsource_per_run") and computed_total_runs:
                line_cost = round(oc * computed_total_runs, 2)
                pricing_basis = f"outsource {oc}/run * {computed_total_runs} runs ({cat_loc})"
            else:
                line_cost = round(oc, 2)
                pricing_basis = f"outsource flat fee {oc} ({cat_loc})"
        elif hours_needed is not None and safe_float(cat.get("hourly_rate")) is not None:
            hr = float(cat["hourly_rate"])
            line_cost = round(hours_needed * hr, 2)
            pricing_basis = f"{hours_needed:.2f} h * {hr}/h ({cat_loc})"
        elif hours_needed is not None and safe_float(cat.get("hourly_rate")) is None:
            missing_pricing_items.append(f"equipment:{qname}")

        if line_cost is not None:
            budget_line_items.append({
                "item": cat.get("name", qname),
                "category": "equipment_booking" if state != "outsourceable" else "outsourcing",
                "qty": hours_needed if state != "outsourceable" else (computed_total_runs if cat.get("outsource_per_run") else 1),
                "unit": "hours" if state != "outsourceable" else "service",
                "pricing_basis": pricing_basis,
                "line_total": line_cost,
                "state": state,
                "locator": cat_loc,
            })

        equipment_audit.append({
            "equipment_id": cat.get("equipment_id", qname),
            "name": cat.get("name", qname),
            "state": state,
            "hours_needed": hours_needed,
            "max_total_hours": max_tot_h,
            "booking_wait_days": wait_d,
            "backup_count": cat.get("backup_count"),
            "line_cost": line_cost,
            "catalog_locator": cat_loc,
        })

        if state == "unavailable":
            # Look for an available or outsourceable alternative in catalog
            alt = None
            for cid, cval in eq_catalog.items():
                if cid != cat.get("equipment_id") and cval.get("state") in ("available", "outsourceable"):
                    if cval.get("category") and cval.get("category") == cat.get("category"):
                        alt = cval
                        break
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "hard_blocker", f"Required equipment '{cat.get('name')}' is UNAVAILABLE (不具备)", f"Contract ({cat_loc}) lists '{cat.get('name')}' as unavailable.", cat_loc, f"Replace with available/outsourceable alternative ({alt['name'] if alt else 'none listed in contract'}) or reschedule after commissioning.", resource_state=state)
            if alt:
                redesign_options.append({
                    "option_id": f"OPT-{len(redesign_options)+1:02d}",
                    "target_issue": f"unavailable_equipment:{cat.get('name')}",
                    "proposal": f"Substitute unavailable '{cat.get('name')}' with contract-listed '{alt.get('name')}' (state={alt.get('state')}, locator={alt.get('locator')}).",
                    "quantified_impact": f"Booking wait={alt.get('booking_wait_days', 0)}d, rate={alt.get('hourly_rate', alt.get('outsource_cost', '[NOT_REPORTED]'))}.",
                })
        elif state == "needs_procurement":
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "solvable_constraint", f"Equipment '{cat.get('name')}' requires procurement (需采购)", f"Procurement lead/wait time={wait_d}d ({cat_loc}).", cat_loc, "Initiate procurement early and verify delivery fits critical-path deadline.", resource_state=state)
        elif state == "outsourceable":
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "pass", f"Equipment '{cat.get('name')}' available via outsourcing (可外协)", f"Turnaround={wait_d}d, cost={line_cost} ({cat_loc}).", cat_loc, "Confirm core facility SLA and sample shipping chain before start.", resource_state=state)
        elif state == "unspecified":
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "missing_info_gap", f"Equipment '{cat.get('name')}' availability state unspecified [NOT_REPORTED]", f"Catalog entry ({cat_loc}) omits operational availability state.", cat_loc, "Confirm physical availability and booking slot with lab manager.", resource_state=state)
        else:
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "pass", f"Equipment '{cat.get('name')}' available (已具备)", f"Booking wait={wait_d}d ({cat_loc}).", cat_loc, "Lock booking calendar reservation.", resource_state=state)

        if hours_needed is not None and max_tot_h is not None and hours_needed > max_tot_h:
            add_finding("A3_equipment_and_materials", "C05_equipment_spec_and_state", "hard_blocker", f"Equipment '{cat.get('name')}' booking capacity exceeded ({hours_needed:.1f}h > {max_tot_h:.1f}h)", f"Plan requires {hours_needed:.1f}h vs contract allocation cap {max_tot_h:.1f}h ({cat_loc}).", cat_loc, f"Reduce runs/occupancy by >= {hours_needed - max_tot_h:.1f}h or split across an alternate instrument.", resource_state=state)

        if cat.get("backup_count") == 0 and state == "available":
            fmea_items.append({
                "risk_id": f"FMEA-{len(fmea_items)+1:02d}",
                "axis": "A6_risks_and_contingency",
                "failure_mode": f"Single-point equipment failure on '{cat.get('name')}' (backup_count=0)",
                "severity": 4, "likelihood": 2, "detectability": 3, "rpn": 24,
                "fallback_path": "Pre-verify preventative maintenance log, schedule mid-project buffer slot, and identify external core backup.",
                "human_stop_go_gate": "Equipment engineer sign-off on calibration & uptime status 48h pre-run.",
                "locator": cat_loc,
            })

    # Audit Materials / Reagents & Cost Rollup
    for req in mat_reqs:
        if not isinstance(req, dict):
            req = {"name": str(req)}
        qname = str(req.get("material_id") or req.get("reagent_id") or req.get("name") or "")
        req_loc = str(req.get("locator") or plan_locator)
        cat = match_catalog_entry(mat_catalog, qname)

        qty_per_run = safe_float(req.get("qty_per_run"))
        explicit_qty = safe_float(req.get("total_qty") or req.get("qty"))
        if explicit_qty is not None:
            req_qty = explicit_qty
            qty_formula = f"explicit {explicit_qty}"
        elif qty_per_run is not None and computed_total_runs is not None:
            req_qty = round(qty_per_run * computed_total_runs, 6)
            qty_formula = f"{qty_per_run}/run * {computed_total_runs} runs = {req_qty}"
        else:
            req_qty = None
            qty_formula = "[NOT_REPORTED]"

        if cat is None:
            material_audit.append({"name": qname, "state": "unspecified", "required_qty": req_qty, "catalog_locator": "[NOT_REPORTED]"})
            missing_pricing_items.append(f"material:{qname}")
            add_finding("A3_equipment_and_materials", "C06_reagents_and_lead_times", "missing_info_gap", f"Material '{qname}' absent from price/inventory contract [NOT_REPORTED]", f"Required material '{qname}' has no catalog pricing, stock, or lead time in /input/.", req_loc, f"Obtain verified catalog entry (stock, pack size, unit price, lead time) for '{qname}'.")
            continue

        state = cat.get("state", "unspecified")
        cat_loc = str(cat.get("locator") or "price_contract")
        stock_qty = safe_float(cat.get("stock_qty")) or 0.0
        pack_size = safe_float(cat.get("pack_size"))
        pack_price = safe_float(cat.get("pack_price"))
        unit_price = safe_float(cat.get("unit_price"))
        lead_d = safe_float(cat.get("lead_time_days")) or 0.0

        # Determine net quantity to purchase vs use from stock
        needs_order = (state == "needs_procurement") or (req_qty is not None and state == "available" and cat.get("stock_qty") is not None and req_qty > stock_qty)
        if needs_order and lead_d > 0:
            max_reagent_lead_days = max(max_reagent_lead_days, lead_d)

        billable_qty = req_qty
        if req_qty is not None and state == "available" and cat.get("stock_qty") is not None and cat.get("bill_stock_at_zero"):
            billable_qty = max(0.0, req_qty - stock_qty)

        line_cost = None
        pricing_basis = "[NOT_REPORTED]"
        packs_needed = None
        if billable_qty is not None:
            if pack_size and pack_size > 0 and pack_price is not None:
                packs_needed = int(math.ceil(billable_qty / pack_size))
                line_cost = round(packs_needed * pack_price, 2)
                pricing_basis = f"ceil({billable_qty:g} / {pack_size:g}) = {packs_needed} pack(s) * {pack_price} ({cat_loc})"
            elif unit_price is not None:
                line_cost = round(billable_qty * unit_price, 2)
                pricing_basis = f"{billable_qty:g} * {unit_price}/{cat.get('unit', 'unit')} ({cat_loc})"
            else:
                missing_pricing_items.append(f"material:{qname}")
        else:
            missing_pricing_items.append(f"material:{qname}")

        if line_cost is not None:
            budget_line_items.append({
                "item": cat.get("name", qname),
                "category": "reagent_material",
                "qty": billable_qty,
                "unit": cat.get("unit", req.get("unit", "unit")),
                "packs_needed": packs_needed,
                "pricing_basis": pricing_basis,
                "line_total": line_cost,
                "state": "needs_procurement" if needs_order else state,
                "locator": cat_loc,
            })

        material_audit.append({
            "material_id": cat.get("material_id", qname),
            "name": cat.get("name", qname),
            "state": "needs_procurement" if (needs_order and state == "available") else state,
            "required_qty": req_qty,
            "qty_formula": qty_formula,
            "stock_qty": cat.get("stock_qty"),
            "packs_needed": packs_needed,
            "lead_time_days": lead_d if needs_order else 0.0,
            "line_cost": line_cost,
            "catalog_locator": cat_loc,
        })

        if state == "unavailable":
            add_finding("A3_equipment_and_materials", "C06_reagents_and_lead_times", "hard_blocker", f"Material '{cat.get('name')}' is UNAVAILABLE (不具备)", f"Contract ({cat_loc}) marks material unavailable/discontinued.", cat_loc, "Identify validated substitute reagent or revise protocol chemistry.", resource_state=state)
        elif needs_order:
            add_finding("A3_equipment_and_materials", "C06_reagents_and_lead_times", "solvable_constraint", f"Material '{cat.get('name')}' needs procurement (需采购, lead={lead_d:g}d)", f"Required {req_qty} vs in-stock {stock_qty}; lead time={lead_d:g}d ({cat_loc}).", cat_loc, f"Order single-lot quantity >= {req_qty} immediately and factor {lead_d:g}d lead time into critical path.", resource_state="needs_procurement")
            if packs_needed and packs_needed >= 2:
                fmea_items.append({
                    "risk_id": f"FMEA-{len(fmea_items)+1:02d}",
                    "axis": "A6_risks_and_contingency",
                    "failure_mode": f"Multi-pack reagent lot-to-lot variation for '{cat.get('name')}' ({packs_needed} packs)",
                    "severity": 3, "likelihood": 3, "detectability": 3, "rpn": 27,
                    "fallback_path": "Request single matched lot number on purchase order; run bridging QC standard across lots if split.",
                    "human_stop_go_gate": "Verify COA lot numbers on receipt before batch 1 preparation.",
                    "locator": cat_loc,
                })
        elif state == "unspecified":
            add_finding("A3_equipment_and_materials", "C06_reagents_and_lead_times", "missing_info_gap", f"Material '{cat.get('name')}' stock state unspecified [NOT_REPORTED]", f"Catalog ({cat_loc}) does not report availability status.", cat_loc, "Check physical inventory and expiration date.", resource_state=state)
        else:
            add_finding("A3_equipment_and_materials", "C06_reagents_and_lead_times", "pass", f"Material '{cat.get('name')}' available in stock (已具备)", f"Required {req_qty} <= stock {stock_qty} ({cat_loc}).", cat_loc, "Reserve required lot and check expiry date.", resource_state=state)

    # Extra fixed costs from plan
    for fc in (plan.get("fixed_costs") or []):
        if isinstance(fc, dict) and safe_float(fc.get("amount")) is not None:
            budget_line_items.append({
                "item": str(fc.get("name") or "fixed_cost"),
                "category": "fixed_fee",
                "qty": 1,
                "unit": "flat",
                "pricing_basis": str(fc.get("basis") or "stated in plan"),
                "line_total": round(float(fc["amount"]), 2),
                "state": "contracted",
                "locator": str(fc.get("locator") or plan_locator),
            })

    # Sample supply check (C07)
    sample_supply = contract.get("sample_supply") or {}
    sample_per_run = safe_float(design.get("sample_volume_per_run"))
    total_sample_needed = None
    if sample_supply:
        avail_s = safe_float(sample_supply.get("available_qty"))
        s_unit = sample_supply.get("unit", "samples")
        s_loc = str(sample_supply.get("locator") or "sample_supply")
        if sample_per_run is not None and computed_total_runs is not None:
            total_sample_needed = round(sample_per_run * computed_total_runs, 4)
        elif computed_total_runs is not None and s_unit.lower() in ("samples", "specimens", "aliquots", "animals", "patients", "tubes", "例", "个"):
            total_sample_needed = float(computed_total_runs)
        if avail_s is not None and total_sample_needed is not None:
            if total_sample_needed > avail_s:
                add_finding("A3_equipment_and_materials", "C07_sample_source_and_storage", "hard_blocker", f"Sample supply deficit: need {total_sample_needed:g} > available {avail_s:g} {s_unit}", f"Computed requirement exceeds documented sample stock ({s_loc}).", s_loc, f"Reduce runs or per-run volume to fit <= {avail_s:g} {s_unit}, or secure additional approved cohort.", resource_state="unavailable")
            else:
                add_finding("A3_equipment_and_materials", "C07_sample_source_and_storage", "pass", f"Sample supply sufficient ({total_sample_needed:g} <= {avail_s:g} {s_unit})", f"Storage={sample_supply.get('storage_condition', '[NOT_REPORTED]')}, shelf_life={sample_supply.get('shelf_life_days', '[NOT_REPORTED]')}d ({s_loc}).", s_loc, "Verify cold-chain and aliquot integrity before day 1.", resource_state="available")
        else:
            add_finding("A3_equipment_and_materials", "C07_sample_source_and_storage", "missing_info_gap", "Sample volume/quantity adequacy cannot be calculated [NOT_REPORTED]", "Either required sample per run or available sample stock is missing.", s_loc, "Document per-run sample consumption and verified stock quantity.")
    else:
        add_finding("A3_equipment_and_materials", "C07_sample_source_and_storage", "missing_info_gap", "Sample source & storage specification not reported [NOT_REPORTED]", "No sample supply manifest or storage/shelf-life constraints documented in /input/.", plan_locator, "Document sample provenance, available count/volume, and cold-chain stability.")

    # Budget Rollup vs Cap (C09)
    budget_cap = contract.get("budget_cap")
    budget_currency = contract.get("budget_currency", "USD")
    budget_cap_loc = contract.get("budget_cap_locator") or "[NOT_REPORTED]"
    exact_total_cost = round(sum(item["line_total"] for item in budget_line_items), 2) if budget_line_items else None
    stated_cost_total = safe_float(plan.get("stated_cost_total"))

    budget_audit: Dict[str, Any] = {
        "currency": budget_currency,
        "budget_cap": budget_cap,
        "budget_cap_locator": budget_cap_loc,
        "line_items": budget_line_items,
        "computed_total_cost": exact_total_cost,
        "stated_cost_total": stated_cost_total,
        "missing_pricing_items": missing_pricing_items,
        "delta_vs_cap": None,
        "utilization_ratio": None,
        "status": "not_reported",
    }

    if stated_cost_total is not None and exact_total_cost is not None and abs(stated_cost_total - exact_total_cost) > max(1.0, 0.01 * exact_total_cost):
        add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "solvable_constraint", f"Plan stated cost ({stated_cost_total:.2f}) contradicts itemized rollup ({exact_total_cost:.2f})", f"Exact sum of contract line items is {exact_total_cost:.2f} {budget_currency}, differing from plan's stated {stated_cost_total:.2f}.", plan_locator, "Replace plan's prose cost estimate with exact itemized rollup.")

    if budget_cap is None:
        budget_audit["status"] = "missing_budget_cap"
        add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "missing_info_gap", "Budget cap not reported [NOT_REPORTED]", f"Computed partial/full cost={exact_total_cost}, but no budget ceiling is specified in /input/.", plan_locator, "Confirm funding ceiling with PI/grant manager before purchasing.")
    elif exact_total_cost is None:
        budget_audit["status"] = "missing_itemized_prices"
        add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "missing_info_gap", "Itemized costs cannot be summed [NOT_REPORTED]", f"Budget cap is {budget_cap} {budget_currency} ({budget_cap_loc}), but required items lack pricing.", budget_cap_loc, "Populate unit/pack prices and hourly rates from organizer/core contract.")
    else:
        delta = round(exact_total_cost - budget_cap, 2)
        ratio = round(exact_total_cost / max(budget_cap, 1e-9), 4)
        budget_audit["delta_vs_cap"] = delta
        budget_audit["utilization_ratio"] = ratio
        if exact_total_cost > budget_cap:
            overrun_pct = (delta / max(budget_cap, 1e-9)) * 100.0
            budget_audit["status"] = "over_budget"
            add_finding(
                "A4_timeline_and_budget",
                "C09_budget_rollup_vs_cap",
                "hard_blocker",
                f"Budget cap exceeded: {exact_total_cost:.2f} > {budget_cap:.2f} {budget_currency} (+{overrun_pct:.1f}%)",
                f"Itemized rollup ({len(budget_line_items)} items) exceeds cap ({budget_cap_loc}) by {delta:.2f} {budget_currency} ({overrun_pct:.1f}%). Missing prices: {len(missing_pricing_items)}.",
                budget_cap_loc,
                f"Cut >= {delta:.2f} {budget_currency} via fractional factorial reduction, pack sharing, or alternate lower-rate instrument.",
            )
            if has_factors and computed_total_runs and computed_total_runs >= 36:
                reduced_runs = max(12, int(round(computed_total_runs / 4.0)))
                est_new_cost = round(exact_total_cost * (reduced_runs / computed_total_runs), 2)
                redesign_options.append({
                    "option_id": f"OPT-{len(redesign_options)+1:02d}",
                    "target_issue": "factorial_budget_explosion",
                    "proposal": f"Replace full factorial ({computed_total_runs} runs) with 2-stage fractional factorial / D-optimal screening ({reduced_runs} runs) followed by confirmation on top 2 conditions.",
                    "quantified_impact": f"Estimated variable cost drops from ~{exact_total_cost:.2f} to ~{est_new_cost:.2f} {budget_currency} (vs cap {budget_cap:.2f}) [ASSUMED_FOR_ESTIMATE proportional scaling].",
                })
        elif ratio >= float(thresholds["budget_tight_utilization_ratio"]):
            budget_audit["status"] = "tight_margin"
            add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "assumption_risk", f"Tight budget margin: {exact_total_cost:.2f} / {budget_cap:.2f} {budget_currency} ({ratio:.1%})", f"Only {-delta:.2f} {budget_currency} ({(1 - ratio):.1%}) contingency remains for repeat/failed runs.", budget_cap_loc, "Reserve 10-15% contingency for QC re-runs or lock fixed-price core service.")
        else:
            budget_audit["status"] = "within_budget"
            add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "pass", f"Budget within cap: {exact_total_cost:.2f} / {budget_cap:.2f} {budget_currency} ({ratio:.1%})", f"Remaining headroom = {-delta:.2f} {budget_currency} ({budget_cap_loc}).", budget_cap_loc, "Track actual reagent drawdowns per batch.")

    # -----------------------------------------------------------------------
    # AXIS 4c: Critical-Path Schedule Engine (C10)
    # -----------------------------------------------------------------------
    deadline_days = contract.get("deadline_days")
    deadline_loc = contract.get("deadline_locator") or "[NOT_REPORTED]"
    work_hours_per_day = safe_float((contract.get("staffing_constraints") or {}).get("max_labor_hours_per_day"))
    if work_hours_per_day is None:
        work_hours_per_day = 8.0
        if steps:
            planning_assumptions.append({
                "axis": "A4_timeline_and_budget",
                "assumption": "Active equipment/labor hours converted to days at 8.0 working hours/day (passive wait/incubation at 24.0 h/day) [ASSUMED_FOR_ESTIMATE].",
                "tag": "[ASSUMED_FOR_ESTIMATE]",
            })

    # Include ethics approval lead time if any triggered ethics record is not approved and has lead_time_days
    ethics_lead_days = 0.0
    for er in (contract.get("ethics_records") or []):
        st = str(er.get("status") or "not_reported").lower()
        if st not in ("approved", "approved_in_source", "cleared", "granted"):
            ld = safe_float(er.get("lead_time_days"))
            if ld is not None:
                ethics_lead_days = max(ethics_lead_days, ld)

    step_schedule: List[Dict[str, Any]] = []
    ef_map: Dict[str, float] = {}
    pred_map: Dict[str, Optional[str]] = {}
    prereq_wait_days = max(max_reagent_lead_days, max_booking_wait_days, ethics_lead_days)

    for idx_s, st in enumerate(steps):
        if not isinstance(st, dict):
            continue
        sid = str(st.get("step_id") or f"S{idx_s + 1:02d}")
        sname = str(st.get("name") or sid)
        deps = st.get("depends_on") or []
        if isinstance(deps, str):
            deps = [deps]

        mult = (computed_total_runs or 1) if st.get("per_run") else (batches if st.get("per_batch") else 1)
        # Parallel capacity divisor if specified (e.g. batch_parallelism=8 samples at once)
        par_cap = safe_float(st.get("parallel_capacity")) or 1.0
        eff_mult = math.ceil(mult / max(par_cap, 1.0)) if (st.get("per_run") and par_cap > 1.0) else mult

        occ_h = (safe_float(st.get("occupancy_hours") or st.get("equipment_hours")) or 0.0) * eff_mult
        lab_h = (safe_float(st.get("labor_hours")) or 0.0) * eff_mult
        wait_h = (safe_float(st.get("wait_hours") or st.get("incubation_hours")) or 0.0) * (batches if st.get("per_batch") else (eff_mult if st.get("per_run") else 1))
        turn_h = (safe_float(st.get("turnaround_hours")) or 0.0)
        step_lead_d = safe_float(st.get("lead_time_days")) or 0.0
        direct_d = safe_float(st.get("duration_days"))

        # Check equipment-specific max_hours_per_day
        eq_hpd = work_hours_per_day
        if st.get("equipment_id"):
            eq_entry = match_catalog_entry(eq_catalog, str(st["equipment_id"]))
            if eq_entry and safe_float(eq_entry.get("max_hours_per_day")):
                eq_hpd = float(eq_entry["max_hours_per_day"])

        if direct_d is not None:
            dur_days = round(direct_d + step_lead_d, 4)
        else:
            active_days = max(occ_h / max(eq_hpd, 1.0), lab_h / max(work_hours_per_day, 1.0))
            passive_days = (wait_h + turn_h) / 24.0
            dur_days = round(active_days + passive_days + step_lead_d, 4)

        if deps:
            best_dep = None
            es = 0.0
            for d_id in deps:
                val = ef_map.get(d_id, 0.0)
                if val >= es:
                    es = val
                    best_dep = d_id
        else:
            es = prereq_wait_days if idx_s == 0 else 0.0
            best_dep = "PREREQ_WAIT" if (idx_s == 0 and prereq_wait_days > 0) else None
            # If no explicit depends_on on subsequent steps and sequential not disabled, chain sequentially
            if idx_s > 0 and not st.get("parallel_start") and all(not (isinstance(x, dict) and x.get("depends_on")) for x in steps):
                prev_id = step_schedule[-1]["step_id"]
                es = ef_map[prev_id]
                best_dep = prev_id

        ef = round(es + dur_days, 4)
        ef_map[sid] = ef
        pred_map[sid] = best_dep
        step_schedule.append({
            "step_id": sid,
            "name": sname,
            "depends_on": deps,
            "occupancy_hours": round(occ_h, 2),
            "labor_hours": round(lab_h, 2),
            "wait_hours": round(wait_h, 2),
            "turnaround_hours": round(turn_h, 2),
            "step_lead_days": step_lead_d,
            "duration_days": dur_days,
            "es_days": round(es, 3),
            "ef_days": round(ef, 3),
            "locator": str(st.get("locator") or plan_locator),
        })

    critical_path_days: Optional[float] = None
    critical_path_steps: List[str] = []
    bottleneck_step: Optional[Dict[str, Any]] = None
    if step_schedule:
        end_step = max(step_schedule, key=lambda x: x["ef_days"])
        critical_path_days = round(end_step["ef_days"], 2)
        cur: Optional[str] = end_step["step_id"]
        visited = set()
        while cur and cur != "PREREQ_WAIT" and cur not in visited:
            visited.add(cur)
            critical_path_steps.append(cur)
            cur = pred_map.get(cur)
        critical_path_steps.reverse()
        bottleneck_step = max(step_schedule, key=lambda x: x["duration_days"])
    elif prereq_wait_days > 0:
        critical_path_days = round(prereq_wait_days, 2)

    timeline_audit: Dict[str, Any] = {
        "deadline_days": deadline_days,
        "deadline_locator": deadline_loc,
        "prereq_lead_days": {
            "max_reagent_lead_days": max_reagent_lead_days,
            "max_booking_wait_days": max_booking_wait_days,
            "ethics_approval_lead_days": ethics_lead_days,
            "effective_prereq_wait_days": prereq_wait_days,
        },
        "steps": step_schedule,
        "critical_path_days": critical_path_days,
        "critical_path_steps": critical_path_steps,
        "bottleneck_step": bottleneck_step["step_id"] if bottleneck_step else None,
        "slack_days": None,
        "status": "not_reported",
    }

    if deadline_days is None:
        timeline_audit["status"] = "missing_deadline"
        add_finding("A4_timeline_and_budget", "C10_critical_path_vs_deadline", "missing_info_gap", "Project deadline not reported [NOT_REPORTED]", f"Computed critical path={critical_path_days}d, but no target deadline is provided in /input/.", plan_locator, "Confirm milestone deadline to verify schedule slack.")
    elif critical_path_days is None:
        timeline_audit["status"] = "missing_step_durations"
        add_finding("A4_timeline_and_budget", "C10_critical_path_vs_deadline", "missing_info_gap", "Step durations missing for critical-path audit [NOT_REPORTED]", f"Deadline is {deadline_days}d ({deadline_loc}), but protocol steps lack occupancy/labor/wait durations.", deadline_loc, "Break protocol into stepwise occupancy, labor, wait, and turnaround durations.")
    else:
        slack = round(deadline_days - critical_path_days, 2)
        timeline_audit["slack_days"] = slack
        util = critical_path_days / max(deadline_days, 1e-9)
        if critical_path_days > deadline_days:
            timeline_audit["status"] = "over_deadline"
            add_finding(
                "A4_timeline_and_budget",
                "C10_critical_path_vs_deadline",
                "hard_blocker",
                f"Schedule deadline exceeded: critical path {critical_path_days:.2f}d > deadline {deadline_days:.2f}d (overrun {-slack:.2f}d)",
                f"Prereq wait={prereq_wait_days:.1f}d (reagent={max_reagent_lead_days:.1f}d, booking={max_booking_wait_days:.1f}d, ethics={ethics_lead_days:.1f}d) + critical path steps {critical_path_steps}; top bottleneck={timeline_audit['bottleneck_step']}.",
                deadline_loc,
                f"Compress critical path by >= {-slack:.2f}d via parallel batching, fractional design, or pre-ordering long-lead reagents.",
            )
        elif util >= float(thresholds["schedule_tight_utilization_ratio"]):
            timeline_audit["status"] = "tight_schedule"
            add_finding("A4_timeline_and_budget", "C10_critical_path_vs_deadline", "assumption_risk", f"Tight schedule slack: {critical_path_days:.2f}d / {deadline_days:.2f}d (slack={slack:.2f}d)", f"Schedule utilization is {util:.1%}; any single equipment delay or failed batch breaches deadline.", deadline_loc, "Pre-book backup slot and start procurement/ethics filing immediately.")
        else:
            timeline_audit["status"] = "within_deadline"
            add_finding("A4_timeline_and_budget", "C10_critical_path_vs_deadline", "pass", f"Schedule feasible: {critical_path_days:.2f}d <= {deadline_days:.2f}d (slack={slack:.2f}d)", f"Critical path steps: {critical_path_steps} ({deadline_loc}).", deadline_loc, "Lock Gantt milestones and booking windows.")

    # Check sample shelf-life vs critical path
    shelf_life = safe_float(sample_supply.get("shelf_life_days")) if sample_supply else None
    if shelf_life is not None and critical_path_days is not None and critical_path_days > shelf_life:
        add_finding("A3_equipment_and_materials", "C07_sample_source_and_storage", "hard_blocker", f"Critical path ({critical_path_days:.1f}d) exceeds sample shelf-life ({shelf_life:.1f}d)", "Samples degrade before protocol completes.", str(sample_supply.get("locator") or plan_locator), "Shorten prerequisite wait (ethics/procurement) before sample collection or upgrade cryo-storage.")

    # -----------------------------------------------------------------------
    # AXIS 5: Physical, Instrumental & Finite Parameter Domain Bounds (C11, C12)
    # -----------------------------------------------------------------------
    op_params = plan.get("operating_parameters") or []
    finite_domains = contract.get("finite_parameter_domains") or {}
    bounds_audit: List[Dict[str, Any]] = []

    # Build map of equipment limits across required + cataloged equipment
    eq_limit_map: Dict[str, List[Tuple[str, str, float, str]]] = {}
    for eid, eq in eq_catalog.items():
        lims = eq.get("limits") if isinstance(eq.get("limits"), dict) else {}
        combined = dict(lims)
        for lk in ("max_temp_c", "min_temp_c", "max_rpm", "vram_gb", "max_walltime_h", "max_pressure_bar", "max_voltage_v", "lod", "loq"):
            if eq.get(lk) is not None and lk not in combined:
                combined[lk] = eq[lk]
        for lk, lv in combined.items():
            fv = safe_float(lv)
            if fv is not None:
                eq_limit_map.setdefault(lk, []).append((eid, str(eq.get("name", eid)), fv, str(eq.get("locator", "resource_contract"))))

    limit_check_rules = {
        "temperature_c": [("max_temp_c", "max"), ("min_temp_c", "min")],
        "rpm": [("max_rpm", "max")],
        "vram_gb": [("vram_gb", "max")],
        "walltime_h": [("max_walltime_h", "max")],
        "pressure_bar": [("max_pressure_bar", "max")],
        "voltage_v": [("max_voltage_v", "max")],
        "concentration": [("lod", "min")],
    }

    any_param_violation = False
    for p in op_params:
        if not isinstance(p, dict):
            continue
        raw_name = str(p.get("param_name") or p.get("name") or "")
        canon_name = norm_param_key(raw_name)
        val = p.get("value")
        num_val = safe_float(val)
        unit = str(p.get("unit") or "")
        tol = p.get("tolerance")
        tol_basis = str(p.get("tolerance_basis") or "not_reported")
        eq_ref = p.get("equipment_ref") or p.get("equipment_id")
        p_loc = str(p.get("locator") or plan_locator)

        rec = {
            "param_name": raw_name,
            "canonical_name": canon_name,
            "value": val,
            "unit": unit,
            "tolerance": tol,
            "tolerance_basis": tol_basis,
            "status": "unchecked",
            "checks": [],
            "locator": p_loc,
        }

        # 1) Check against equipment limits
        if num_val is not None and canon_name in limit_check_rules:
            for lim_key, bound_dir in limit_check_rules[canon_name]:
                candidates = eq_limit_map.get(lim_key, [])
                if eq_ref:
                    filtered = [c for c in candidates if str(eq_ref).lower() in (c[0].lower(), c[1].lower())]
                    if filtered:
                        candidates = filtered
                for eid, ename, lim_val, lim_loc in candidates:
                    violated = (num_val > lim_val) if bound_dir == "max" else (num_val < lim_val)
                    rec["checks"].append({
                        "kind": "equipment_limit",
                        "equipment": ename,
                        "limit_key": lim_key,
                        "limit_val": lim_val,
                        "passed": not violated,
                        "limit_locator": lim_loc,
                    })
                    if violated:
                        any_param_violation = True
                        rec["status"] = "out_of_bounds"
                        op_sym = ">" if bound_dir == "max" else "<"
                        add_finding(
                            "A5_parameter_domains_and_bounds",
                            "C11_instrument_physical_bounds",
                            "hard_blocker",
                            f"Physical/instrument bound violated: {raw_name}={num_val} {unit} {op_sym} {ename} {lim_key}={lim_val}",
                            f"Plan parameter ({p_loc}) exceeds hardware specification of '{ename}' ({lim_loc}).",
                            f"{p_loc}; {lim_loc}",
                            f"Clamp {raw_name} within {ename} spec ({'<=' if bound_dir == 'max' else '>='} {lim_val}) or migrate step to higher-capacity instrument.",
                        )
                        fmea_items.append({
                            "risk_id": f"FMEA-{len(fmea_items)+1:02d}",
                            "axis": "A5_parameter_domains_and_bounds",
                            "failure_mode": f"Hardware failure / run abort: {raw_name}={num_val} breaches {ename} {lim_key}={lim_val}",
                            "severity": 5, "likelihood": 5, "detectability": 2, "rpn": 50,
                            "fallback_path": f"Reduce {raw_name} to <= {lim_val} (or use gradient checkpointing/batch split for VRAM, alternate rotor/oven for RPM/temp).",
                            "human_stop_go_gate": "Instrument custodian sign-off required before loading protocol.",
                            "locator": f"{p_loc}; {lim_loc}",
                        })
                    elif rec["status"] == "unchecked":
                        rec["status"] = "within_bounds"

        # 2) Check against explicit finite parameter domains
        dom = finite_domains.get(raw_name) or finite_domains.get(canon_name)
        if dom:
            dom_loc = str(dom.get("locator") or "finite_parameter_domains")
            dom_ok = True
            reason = ""
            if "allowed_values" in dom and isinstance(dom["allowed_values"], list):
                allowed = dom["allowed_values"]
                matched = False
                for av in allowed:
                    if num_val is not None and safe_float(av) is not None:
                        if abs(num_val - float(av)) <= 1e-9:
                            matched = True
                            break
                    elif str(val).strip().lower() == str(av).strip().lower():
                        matched = True
                        break
                if not matched:
                    dom_ok = False
                    reason = f"{val} not in allowed finite domain {allowed}"
            if dom_ok and num_val is not None:
                if dom.get("min") is not None and num_val < float(dom["min"]):
                    dom_ok = False
                    reason = f"{num_val} < domain min {dom['min']}"
                if dom.get("max") is not None and num_val > float(dom["max"]):
                    dom_ok = False
                    reason = f"{num_val} > domain max {dom['max']}"
            rec["checks"].append({"kind": "finite_domain", "domain": dom, "passed": dom_ok, "limit_locator": dom_loc})
            if not dom_ok:
                any_param_violation = True
                rec["status"] = "domain_violation"
                add_finding(
                    "A5_parameter_domains_and_bounds",
                    "C12_finite_domain_and_tolerances",
                    "hard_blocker",
                    f"Finite parameter domain violated for '{raw_name}': {reason}",
                    f"Plan value ({p_loc}) lies outside organizer contract finite domain ({dom_loc}).",
                    f"{p_loc}; {dom_loc}",
                    f"Snap '{raw_name}' to a valid value in contract domain ({dom_loc}).",
                )
            elif rec["status"] == "unchecked":
                rec["status"] = "within_domain"

        if tol and tol_basis in ("not_reported", ""):
            add_finding("A5_parameter_domains_and_bounds", "C12_finite_domain_and_tolerances", "assumption_risk", f"Unjustified parameter tolerance on '{raw_name}' ({tol}) [NOT_REPORTED]", f"Tolerance stated at {p_loc} without SOP, manual, or literature basis.", p_loc, "Cite equipment calibration manual or SOP tolerance basis.")

        bounds_audit.append(rec)

    if not op_params:
        add_finding("A5_parameter_domains_and_bounds", "C11_instrument_physical_bounds", "missing_info_gap", "Operating parameters not reported [NOT_REPORTED]", "No quantitative operating parameters (temp/RPM/VRAM/walltime/concentration) extracted for bounds checking.", plan_locator, "Enumerate critical operating setpoints, tolerances, and instrument limits.")
    elif not any_param_violation:
        add_finding("A5_parameter_domains_and_bounds", "C11_instrument_physical_bounds", "pass", f"All {len(op_params)} checked operating parameters satisfy known bounds/domains", "Zero instrument limit or finite-domain violations detected.", plan_locator, "Verify instrument calibration certificate prior to execution.")

    # -----------------------------------------------------------------------
    # AXIS 6: Risks & Contingency Paths (C13, C14)
    # -----------------------------------------------------------------------
    fallbacks = plan.get("contingencies") or plan.get("fallbacks") or prose.get("fallbacks_found") or []
    if fallbacks:
        add_finding("A6_risks_and_contingency", "C14_degradation_and_escalation_gates", "pass", f"Fallback / exception handling documented ({len(fallbacks)} item(s))", "Protocol specifies explicit degradation or stop-go handling.", plan_locator, "Confirm human escalation contacts before start.")
    else:
        add_finding("A6_risks_and_contingency", "C14_degradation_and_escalation_gates", "solvable_constraint", "No explicit exception handling or fallback path documented [NOT_REPORTED]", "Protocol lacks degradation paths and stop-go escalation criteria for equipment failure, parameter excursion, or QC fail.", plan_locator, "Add concrete fallback SOP, batch abort criteria, and PI/EHS escalation triggers.")

    # -----------------------------------------------------------------------
    # AXIS 7: Ethics, Biosafety & Chemical Safety Compliance (C15, C16)
    # -----------------------------------------------------------------------
    plan_ethics = plan.get("ethics_mentions") or []
    corpus_ethics = index_doc.get("corpus_ethics_mentions") or []
    contract_ethics = contract.get("ethics_records") or []

    # Merge triggered compliance domains
    triggered_domains: Dict[str, Dict[str, Any]] = {}
    for m in (plan_ethics + corpus_ethics):
        dom = m.get("domain")
        if not dom:
            continue
        if dom not in triggered_domains:
            triggered_domains[dom] = {"domain": dom, "status": m.get("status", "not_reported"), "locators": [m.get("locator")], "quotes": [m.get("quote", "")]}
        else:
            triggered_domains[dom]["locators"].append(m.get("locator"))
            if triggered_domains[dom]["status"] == "not_reported" and m.get("status") != "not_reported":
                triggered_domains[dom]["status"] = m.get("status")

    for rec in contract_ethics:
        dom = str(rec.get("domain") or "biosafety").lower()
        st_raw = str(rec.get("status") or "not_reported").lower()
        norm_st = "approved_in_source" if st_raw in ("approved", "approved_in_source", "cleared", "granted") else (
            "pending" if st_raw in ("pending", "submitted", "in_review") else (
                "not_submitted" if st_raw in ("not_submitted", "unapproved", "missing", "none") else (
                    "expired" if st_raw == "expired" else "not_reported"
                )
            )
        )
        triggered_domains[dom] = {
            "domain": dom,
            "status": norm_st,
            "approval_id": rec.get("approval_id"),
            "lead_time_days": safe_float(rec.get("lead_time_days")),
            "required_tier": rec.get("required_tier"),
            "locators": [str(rec.get("locator") or "ethics_records")],
            "quotes": [json.dumps(rec, ensure_ascii=False)[:180]],
        }

    ethics_audit: List[Dict[str, Any]] = []
    if not triggered_domains:
        add_finding("A7_ethics_and_safety", "C15_safety_hazard_and_bsl", "missing_info_gap", "Safety / ethics applicability not explicitly attested [NOT_REPORTED]", "No animal/human/BSL/chemical hazard triggers found, and no explicit 'exempt/low-risk' attestation documented.", plan_locator, "Record explicit PI/EHS confirmation of biosafety level (e.g. BSL-1/non-human/non-hazardous) before start.")
        confirmations_and_gates.append({
            "gate_id": f"GATE-{len(confirmations_and_gates)+1:02d}",
            "category": "safety_and_ethics",
            "item": "Confirm whether any human/animal samples, regulated reagents, or BSL>=2 agents are involved [NEEDS_LAB_VERIFICATION].",
            "status": "unconfirmed",
        })
    else:
        for dom, info in triggered_domains.items():
            guide = ETHICS_APPROVAL_GUIDANCE.get(dom, {"required_tier": "EHS / Ethics Review", "required_docs": ["Safety/ethics filing"], "typical_lead_days_note": "[NEEDS_LAB_VERIFICATION]"})
            st = info["status"]
            loc_str = "; ".join(sorted(set(x for x in info["locators"] if x)))
            check_id = "C15_safety_hazard_and_bsl" if dom in ("biosafety", "hazardous_chemicals") else "C16_ethics_irb_iacuc_privacy"
            entry = {
                "domain": dom,
                "required_tier": info.get("required_tier") or guide["required_tier"],
                "documented_status": st,
                "approval_id": info.get("approval_id"),
                "lead_time_days": info.get("lead_time_days"),
                "required_docs": guide["required_docs"],
                "lead_time_note": f"{info['lead_time_days']}d (contract)" if info.get("lead_time_days") is not None else guide["typical_lead_days_note"],
                "locator": loc_str,
            }
            ethics_audit.append(entry)

            if st == "approved_in_source":
                add_finding("A7_ethics_and_safety", check_id, "pass", f"Compliance domain '{dom}' documented as approved in source", f"Source ({loc_str}) cites approval status (id={info.get('approval_id', '[NOT_REPORTED]')}); independent institutional verification still required [NEEDS_LAB_VERIFICATION].", loc_str, "Verify approval expiration date and scope cover exact protocol modifications [NEEDS_LAB_VERIFICATION].")
                confirmations_and_gates.append({
                    "gate_id": f"GATE-{len(confirmations_and_gates)+1:02d}",
                    "category": "safety_and_ethics",
                    "item": f"Verify institutional validity and scope of source-cited '{dom}' approval ({loc_str}) [NEEDS_LAB_VERIFICATION].",
                    "status": "needs_verification",
                })
            else:
                cls = "hard_blocker" if st in ("not_submitted", "expired") else "solvable_constraint"
                if st == "not_reported":
                    cls = "hard_blocker"
                add_finding(
                    "A7_ethics_and_safety",
                    check_id,
                    cls,
                    f"Mandatory compliance gate UNCLEARED for '{dom}' (status={st})",
                    f"Triggered at {loc_str}. Required authority: {entry['required_tier']}. Approval status is '{st}' — execution CANNOT start until formal clearance is obtained.",
                    loc_str,
                    f"Submit {', '.join(guide['required_docs'][:3])} to {entry['required_tier']} ({entry['lead_time_note']}).",
                )
                fmea_items.append({
                    "risk_id": f"FMEA-{len(fmea_items)+1:02d}",
                    "axis": "A7_ethics_and_safety",
                    "failure_mode": f"Compliance hold / regulatory violation on '{dom}' (status={st})",
                    "severity": 5, "likelihood": 4, "detectability": 2, "rpn": 40,
                    "fallback_path": "Defer wet-lab/human/animal steps until formal clearance; execute only dry-run/non-regulated buffer optimization if permitted.",
                    "human_stop_go_gate": f"Written {entry['required_tier']} approval number required prior to Day 0.",
                    "locator": loc_str,
                })
                confirmations_and_gates.append({
                    "gate_id": f"GATE-{len(confirmations_and_gates)+1:02d}",
                    "category": "safety_and_ethics",
                    "item": f"Obtain formal {entry['required_tier']} clearance for '{dom}' (current documented status: {st}) [NEEDS_LAB_VERIFICATION].",
                    "status": "blocking_stop_go_gate",
                })

    # Add source contradiction findings if any
    for c_anom in (index_doc.get("anomalies") or {}).get("internal_contradictions", []):
        add_finding("A4_timeline_and_budget", "C09_budget_rollup_vs_cap", "solvable_constraint", f"Source contradiction: {c_anom['type']} [CONFLICT_IN_SOURCE]", c_anom["detail"], json.dumps(c_anom["values"]), "Reconcile conflicting contract/protocol constraint values with organizer/PI.")

    # -----------------------------------------------------------------------
    # Calibrated 5-Tier Verdict Decision Rule
    # -----------------------------------------------------------------------
    hard_blockers = [f for f in findings if f["classification"] == "hard_blocker"]
    solvable_constraints = [f for f in findings if f["classification"] == "solvable_constraint"]
    assumption_risks = [f for f in findings if f["classification"] == "assumption_risk"]
    missing_gaps = [f for f in findings if f["classification"] == "missing_info_gap"]

    # Determine if core baseline info is too sparse to judge feasibility
    missing_core_signals = 0
    if computed_total_runs is None:
        missing_core_signals += 1
    if budget_audit["status"] in ("missing_budget_cap", "missing_itemized_prices"):
        missing_core_signals += 1
    if timeline_audit["status"] in ("missing_deadline", "missing_step_durations"):
        missing_core_signals += 1
    if not op_params:
        missing_core_signals += 1
    if not eq_reqs and not mat_reqs:
        missing_core_signals += 1

    # Classify hard blockers into physical/structural infeasibility vs compliance/conditional blockers
    physical_or_severe_blockers = []
    conditional_blockers = []
    for hb in hard_blockers:
        if hb["axis"] == "A7_ethics_and_safety" and "status=pending" in hb["title"]:
            conditional_blockers.append(hb)
        elif hb["check_id"] == "C09_budget_rollup_vs_cap" and budget_audit.get("utilization_ratio") is not None and budget_audit["utilization_ratio"] <= 1.15:
            conditional_blockers.append(hb)
        elif hb["check_id"] == "C10_critical_path_vs_deadline" and deadline_days and critical_path_days and (critical_path_days / deadline_days) <= 1.15:
            conditional_blockers.append(hb)
        else:
            physical_or_severe_blockers.append(hb)

    high_rpn_count = sum(1 for r in fmea_items if r["rpn"] >= int(thresholds["fmea_high_rpn"]))

    if missing_core_signals >= 3 and not physical_or_severe_blockers:
        verdict = "insufficient_information"
        verdict_rationale = (
            f"Cannot reliably certify feasibility without fabrication: {missing_core_signals}/5 core baseline inputs "
            f"(run matrix, budget/pricing, schedule/deadline, operating parameters, resource list) are [NOT_REPORTED]."
        )
    elif physical_or_severe_blockers:
        # Distinguish total infeasibility vs high_risk_conditional (e.g. if ONLY ethics not_submitted with no physical/budget/time violation)
        non_ethics_severe = [b for b in physical_or_severe_blockers if b["axis"] != "A7_ethics_and_safety"]
        if non_ethics_severe:
            verdict = "infeasible"
            verdict_rationale = (
                f"Plan is INFEASIBLE as written due to {len(non_ethics_severe)} hard physical/resource/arithmetic blocker(s) "
                f"(+ {len(physical_or_severe_blockers) - len(non_ethics_severe)} ethics/safety hard blocker(s)): "
                + "; ".join(b["title"] for b in physical_or_severe_blockers[:3])
            )
        else:
            verdict = "high_risk_conditional"
            verdict_rationale = (
                f"Plan is HIGH-RISK CONDITIONAL: technically/resource-wise evaluable, but blocked from starting by "
                f"{len(physical_or_severe_blockers)} uncleared mandatory ethics/safety gate(s): "
                + "; ".join(b["title"] for b in physical_or_severe_blockers[:3])
            )
    elif conditional_blockers or stat_audit.get("status") == "severely_underpowered" or high_rpn_count >= 2:
        verdict = "high_risk_conditional"
        verdict_rationale = (
            f"Plan is HIGH-RISK CONDITIONAL due to {len(conditional_blockers)} near-threshold hard constraint(s), "
            f"statistical status={stat_audit.get('status')}, and {high_rpn_count} high-RPN risk(s)."
        )
    elif solvable_constraints:
        verdict = "feasible_with_modifications"
        verdict_rationale = (
            f"Plan is FEASIBLE WITH MODIFICATIONS: zero unresolved hard physical/budget/schedule blockers, "
            f"but {len(solvable_constraints)} concrete modification(s) must be executed before Day 0."
        )
    else:
        verdict = "feasible"
        verdict_rationale = (
            "Plan is FEASIBLE within all verified contract bounds (budget, critical-path schedule, physical/domain limits, "
            "statistical power, and documented compliance), subject only to routine pre-run confirmation gates."
        )

    mandatory_conditions = [f"[{f['classification'].upper()}] {f['action']} (ref: {f['locator']})" for f in (hard_blockers + solvable_constraints)]

    return {
        "plan_id": plan_id,
        "version_label": version_label,
        "source_locator": plan_locator,
        "verdict": verdict,
        "verdict_rationale": verdict_rationale,
        "counts": {
            "hard_blockers": len(hard_blockers),
            "solvable_constraints": len(solvable_constraints),
            "assumption_risks": len(assumption_risks),
            "missing_info_gaps": len(missing_gaps),
            "high_rpn_risks": high_rpn_count,
        },
        "mandatory_conditions": mandatory_conditions,
        "run_matrix": run_matrix,
        "budget_audit": budget_audit,
        "timeline_audit": timeline_audit,
        "parameter_bounds_audit": bounds_audit,
        "statistical_power_audit": stat_audit,
        "equipment_audit": equipment_audit,
        "material_audit": material_audit,
        "ethics_safety_audit": ethics_audit,
        "seven_axis_findings": findings,
        "fmea_risks": fmea_items,
        "redesign_options": redesign_options,
        "epistemic_ledger": {
            "source_grounded_facts": source_grounded_facts,
            "planning_assumptions": planning_assumptions,
            "missing_information_blockers": missing_information_blockers,
            "confirmations_and_gates": confirmations_and_gates,
        },
    }


def compute_version_diffs(plan_audits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    diffs = []
    for i in range(len(plan_audits) - 1):
        a = plan_audits[i]
        b = plan_audits[i + 1]
        c_a = a["budget_audit"].get("computed_total_cost")
        c_b = b["budget_audit"].get("computed_total_cost")
        t_a = a["timeline_audit"].get("critical_path_days")
        t_b = b["timeline_audit"].get("critical_path_days")
        r_a = a["run_matrix"].get("computed_total_runs")
        r_b = b["run_matrix"].get("computed_total_runs")
        diffs.append({
            "from_plan": a["plan_id"],
            "to_plan": b["plan_id"],
            "run_delta": (r_b - r_a) if (r_a is not None and r_b is not None) else None,
            "cost_delta": round(c_b - c_a, 2) if (c_a is not None and c_b is not None) else None,
            "critical_path_delta_days": round(t_b - t_a, 2) if (t_a is not None and t_b is not None) else None,
            "hard_blocker_delta": b["counts"]["hard_blockers"] - a["counts"]["hard_blockers"],
            "verdict_transition": f"{a['verdict']} -> {b['verdict']}",
        })
    return diffs


def select_recommended_plan(plan_audits: List[Dict[str, Any]]) -> Dict[str, Any]:
    def rank_key(pa: Dict[str, Any]) -> Tuple[int, int, int, float, float]:
        vr = VERDICT_RANK.get(pa["verdict"], 0)
        hb = pa["counts"]["hard_blockers"]
        sc = pa["counts"]["solvable_constraints"]
        cost = pa["budget_audit"].get("computed_total_cost")
        days = pa["timeline_audit"].get("critical_path_days")
        return (
            vr,
            -hb,
            -sc,
            -(cost if cost is not None else 1e12),
            -(days if days is not None else 1e12),
        )
    return max(plan_audits, key=rank_key)


def render_draft_markdown(audit_doc: Dict[str, Any], index_doc: Dict[str, Any], template_path: Optional[str]) -> str:
    rec = audit_doc["recommended_plan_audit"]
    sources = index_doc.get("sources") or []

    prov_rows = "\n".join(
        f"| `{s['source_id']}` | `{s['rel_path']}` | `{s['detected_role']}` | `{s['sha256_prefix']}` | "
        f"{s['page_count']}p / {s['line_count']}L | `{s['parse_status']}` |"
        for s in sources
    ) or "| - | [NOT_REPORTED] | - | - | - | - |"

    comp_rows = "\n".join(
        f"| `{p['plan_id']}` | {p['run_matrix']['computed_total_runs'] if p['run_matrix']['computed_total_runs'] is not None else '[NOT_REPORTED]'} | "
        f"{p['budget_audit']['computed_total_cost'] if p['budget_audit']['computed_total_cost'] is not None else '[NOT_REPORTED]'} / {p['budget_audit']['budget_cap'] if p['budget_audit']['budget_cap'] is not None else '[NOT_REPORTED]'} | "
        f"{p['timeline_audit']['critical_path_days'] if p['timeline_audit']['critical_path_days'] is not None else '[NOT_REPORTED]'}d / {p['timeline_audit']['deadline_days'] if p['timeline_audit']['deadline_days'] is not None else '[NOT_REPORTED]'}d | "
        f"{sum(1 for b in p['parameter_bounds_audit'] if b['status'] in ('out_of_bounds', 'domain_violation'))} | "
        f"{p['statistical_power_audit']['achieved_power'] if p['statistical_power_audit']['achieved_power'] is not None else '[NOT_REPORTED]'} | "
        f"{p['counts']['hard_blockers']} | {p['counts']['solvable_constraints']} | {p['counts']['missing_info_gaps']} | `{p['verdict']}` |"
        for p in audit_doc["plan_audits"]
    )

    seven_rows = "\n".join(
        f"| `{f['axis']}` | `{f['check_id']}` | {f['title']} | `{f['locator']}` | `{f['resource_state']}` | `{f['classification']}` | {f['action']} |"
        for f in rec["seven_axis_findings"]
    )

    budget_rows = "\n".join(
        f"| {li['item']} | `{li['category']}` | {li['qty']} {li['unit']} | {li['pricing_basis']} | {li['line_total']:.2f} | `{li['state']}` | `{li['locator']}` |"
        for li in rec["budget_audit"]["line_items"]
    ) or "| [NOT_REPORTED] | - | - | - | - | - | - |"
    if rec["budget_audit"]["computed_total_cost"] is not None:
        budget_rows += f"\n| **TOTAL** | - | - | Cap: {rec['budget_audit']['budget_cap']} {rec['budget_audit']['currency']} | **{rec['budget_audit']['computed_total_cost']:.2f}** | `{rec['budget_audit']['status']}` | `{rec['budget_audit']['budget_cap_locator']}` |"

    cp_set = set(rec["timeline_audit"]["critical_path_steps"])
    timeline_rows = "\n".join(
        f"| `{st['step_id']}` | {st['name']} | occ={st['occupancy_hours']}h, lab={st['labor_hours']}h, wait={st['wait_hours']}h, lead={st['step_lead_days']}d | "
        f"{','.join(st['depends_on']) or '-'} | {st['ef_days']}d | {'YES' if st['step_id'] in cp_set else 'no'} | `{st['locator']}` |"
        for st in rec["timeline_audit"]["steps"]
    ) or "| [NOT_REPORTED] | No stepwise durations in source | - | - | - | - | - |"

    pb_rows = "\n".join(
        f"| `{pb['param_name']}` | {pb['value']} {pb['unit']} | {json.dumps([c.get('limit_val', c.get('domain')) for c in pb['checks']], ensure_ascii=False)} | `{pb['tolerance_basis']}` | `{pb['status']}` | `{pb['locator']}` |"
        for pb in rec["parameter_bounds_audit"]
    ) or "| [NOT_REPORTED] | - | - | - | - | - |"

    fmea_rows = "\n".join(
        f"| `{r['risk_id']}` | `{r['axis']}` | {r['failure_mode']} | {r['severity']} | {r['likelihood']} | {r['detectability']} | **{r['rpn']}** | {r['fallback_path']} | {r['human_stop_go_gate']} | `{r['locator']}` |"
        for r in rec["fmea_risks"]
    ) or "| - | - | No elevated FMEA failure modes triggered | - | - | - | - | Routine monitoring | Standard pre-run sign-off | - |"

    cond_list = "\n".join(f"{i+1}. {c}" for i, c in enumerate(rec["mandatory_conditions"])) or "1. Complete routine pre-run instrument calibration & safety checklist `[NEEDS_LAB_VERIFICATION]`."
    diff_notes = "\n".join(
        f"- `{d['from_plan']} -> {d['to_plan']}`: verdict `{d['verdict_transition']}`, run_delta={d['run_delta']}, cost_delta={d['cost_delta']}, critical_path_delta={d['critical_path_delta_days']}d, hard_blocker_delta={d['hard_blocker_delta']}"
        for d in audit_doc["version_diffs"]
    ) or "- Single plan evaluated; no multi-version diff applicable."

    rm = rec["run_matrix"]
    run_block = f"- **Formula**: `{rm['formula']}`\n- **Computed Total Runs**: `{rm['computed_total_runs']}` (Explicit in plan: `{rm['explicit_total_runs']}`, Mismatch: `{rm['arithmetic_mismatch']}`)"

    sp = rec["statistical_power_audit"]
    power_block = (
        f"- **Per-Group Sample Size `n`**: `{sp['per_group_n']}`\n"
        f"- **Assumed/Source Parameters**: `alpha={sp['alpha']}` ({sp['alpha_basis']}), `Cohen's d={sp['effect_size_d']}` ({sp['effect_size_basis']}), target power=`{sp['target_power']}`\n"
        f"- **Achieved Power**: `{sp['achieved_power']}` (method: `{sp['power_method']}`)\n"
        f"- **Required `n` for Target Power**: `{sp['required_n_for_target_power']}` | **MDE at Target Power**: `d={sp['mde_cohen_d_at_target_power']}`\n"
        f"- **Status**: `{sp['status']}`"
    )

    redesign_block = "\n".join(
        f"- **{o['option_id']} ({o['target_issue']})**: {o['proposal']} — *Impact*: {o['quantified_impact']}"
        for o in rec["redesign_options"]
    ) or "- No major redesign required beyond mandatory pre-execution checklist items."

    ep = rec["epistemic_ledger"]
    facts_block = "\n".join(f"- {x['fact']} (`{x['locator']}`)" for x in ep["source_grounded_facts"]) or "- None extracted."
    assump_block = "\n".join(f"- {x['assumption']}" for x in ep["planning_assumptions"]) or "- None required."
    miss_block = "\n".join(f"- `{x['axis']}`: {x['item']} — {x['detail']} (`{x['locator']}`)" for x in ep["missing_information_blockers"]) or "- None."
    conf_block = "\n".join(f"- `{g['gate_id']}` [{g['status']}]: {g['item']}" for g in ep["confirmations_and_gates"]) or "- Standard PI/EHS pre-execution sign-off `[NEEDS_LAB_VERIFICATION]`."

    replacements = {
        "{{case_id}}": str(audit_doc["case_id"]),
        "{{status}}": "audit_complete_provisional",
        "{{recommended_plan_id}}": str(rec["plan_id"]),
        "{{overall_verdict}}": str(rec["verdict"]),
        "{{source_count}}": str(len(sources)),
        "{{provenance_rows}}": prov_rows,
        "{{executive_summary}}": rec["verdict_rationale"],
        "{{mandatory_conditions_list}}": cond_list,
        "{{version_comparison_rows}}": comp_rows,
        "{{version_diff_notes}}": diff_notes,
        "{{seven_axis_rows}}": seven_rows,
        "{{run_matrix_block}}": run_block,
        "{{budget_rows}}": budget_rows,
        "{{timeline_rows}}": timeline_rows,
        "{{parameter_bounds_rows}}": pb_rows,
        "{{statistical_power_block}}": power_block,
        "{{fmea_rows}}": fmea_rows,
        "{{redesign_options_block}}": redesign_block,
        "{{source_grounded_facts_block}}": facts_block,
        "{{planning_assumptions_block}}": assump_block,
        "{{missing_information_blockers_block}}": miss_block,
        "{{confirmation_items_block}}": conf_block,
        "{{change_records_and_uncertainty_block}}": (
            f"- Generated deterministically by `feasibility_audit_engine.py` at `{audit_doc['generated_at_utc']}`.\n"
            f"- Missing pricing items: `{rec['budget_audit']['missing_pricing_items']}`.\n"
            f"- All planning numbers reflect prospective organizer contracts, NOT binding vendor quotes or institutional approvals."
        ),
    }

    if template_path and os.path.isfile(template_path):
        text = open(template_path, "r", encoding="utf-8").read()
    else:
        text = "# Experimental Protocol Feasibility Assessment Report\n\n- Case: `{{case_id}}`\n- Verdict: `{{overall_verdict}}`\n\n{{executive_summary}}\n"

    for k, v in replacements.items():
        text = text.replace(k, v)
    return text


def build_checkpoint_result(audit_doc: Dict[str, Any], index_doc: Dict[str, Any], status: str = "partial_checkpoint") -> Dict[str, Any]:
    """Build schema-valid /app/output/result.json preserving verbatim case_id & all output_contract keys."""
    rec = audit_doc["recommended_plan_audit"]
    sources_list = [
        {
            "source_id": s["source_id"],
            "rel_path": s["rel_path"],
            "role": s["detected_role"],
            "sha256_prefix": s["sha256_prefix"],
        }
        for s in (index_doc.get("sources") or [])
    ]

    result: Dict[str, Any] = {
        "case_id": audit_doc["case_id"],
        "status": status,
        "overall_verdict": rec["verdict"],
        "verdict": rec["verdict"],
        "recommended_plan_id": rec["plan_id"],
        "verdict_rationale": rec["verdict_rationale"],
        "experimental_plan": {
            "recommended_plan_id": rec["plan_id"],
            "version_label": rec["version_label"],
            "run_matrix": rec["run_matrix"],
            "budget_audit": rec["budget_audit"],
            "timeline_audit": rec["timeline_audit"],
            "parameter_bounds_audit": rec["parameter_bounds_audit"],
            "statistical_power_audit": rec["statistical_power_audit"],
            "mandatory_conditions": rec["mandatory_conditions"],
            "redesign_options": rec["redesign_options"],
        },
        "evidence_and_risks": {
            "seven_axis_findings": rec["seven_axis_findings"],
            "fmea_risks": rec["fmea_risks"],
            "equipment_audit": rec["equipment_audit"],
            "material_audit": rec["material_audit"],
            "version_comparisons": [
                {
                    "plan_id": p["plan_id"],
                    "version_label": p["version_label"],
                    "verdict": p["verdict"],
                    "computed_total_runs": p["run_matrix"]["computed_total_runs"],
                    "computed_total_cost": p["budget_audit"]["computed_total_cost"],
                    "critical_path_days": p["timeline_audit"]["critical_path_days"],
                    "counts": p["counts"],
                }
                for p in audit_doc["plan_audits"]
            ],
            "version_diffs": audit_doc["version_diffs"],
        },
        "confirmations_and_gates": {
            "ethics_safety_audit": rec["ethics_safety_audit"],
            "confirmations": rec["epistemic_ledger"]["confirmations_and_gates"],
            "epistemic_disclaimer": "Prospective feasibility audit grounded in /input/ sources only; does not represent actual lab approval, vendor quotes, regulatory sign-off, or measured future responses.",
        },
        "source_grounded_facts": rec["epistemic_ledger"]["source_grounded_facts"],
        "planning_assumptions": rec["epistemic_ledger"]["planning_assumptions"],
        "missing_information_blockers": rec["epistemic_ledger"]["missing_information_blockers"],
        "sources": sources_list,
        "uncertainty": {
            "missing_info_gap_count": rec["counts"]["missing_info_gaps"],
            "assumption_risk_count": rec["counts"]["assumption_risks"],
            "missing_pricing_items": rec["budget_audit"]["missing_pricing_items"],
            "anomalies": index_doc.get("anomalies", {}),
        },
        "change_records": [
            {
                "timestamp_utc": audit_doc["generated_at_utc"],
                "stage": status,
                "note": "Deterministic 7-axis quantitative audit and early contract checkpoint generated by feasibility_audit_engine.py.",
            }
        ],
    }

    # Ensure EVERY organizer-required output_contract field is explicitly populated
    req_fields = index_doc.get("required_output_fields") or []
    alias_map = {
        "feasibility_verdict": result["overall_verdict"],
        "summary": result["verdict_rationale"],
        "executive_summary": result["verdict_rationale"],
        "recommended_plan": result["recommended_plan_id"],
        "selected_plan": result["recommended_plan_id"],
        "plan_comparison": result["evidence_and_risks"]["version_comparisons"],
        "plan_comparisons": result["evidence_and_risks"]["version_comparisons"],
        "risks": result["evidence_and_risks"]["fmea_risks"],
        "fmea": result["evidence_and_risks"]["fmea_risks"],
        "mitigations": result["experimental_plan"]["redesign_options"],
        "redesign_options": result["experimental_plan"]["redesign_options"],
        "conditions": result["experimental_plan"]["mandatory_conditions"],
        "mandatory_conditions": result["experimental_plan"]["mandatory_conditions"],
        "budget_summary": result["experimental_plan"]["budget_audit"],
        "timeline_summary": result["experimental_plan"]["timeline_audit"],
        "confirmation_items": result["confirmations_and_gates"]["confirmations"],
        "missing_information": result["missing_information_blockers"],
        "assumptions": result["planning_assumptions"],
        "evidence": result["source_grounded_facts"],
        "constraints_audit": result["evidence_and_risks"]["seven_axis_findings"],
    }
    for field in req_fields:
        if field not in result:
            if field in alias_map:
                result[field] = alias_map[field]
            else:
                result[field] = "[PENDING_AGENT_SYNTHESIS_FROM_AUDIT]"

    return result


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 2: Deterministic quantitative, bounds, power, FMEA & multi-plan feasibility audit engine."
    )
    ap.add_argument("--index", default="/app/work/feasibility_index.json", help="Input feasibility_index.json from Script 1.")
    ap.add_argument("--rubric", default=None, help="Optional path to feasibility_rubric.json.")
    ap.add_argument("--template", default=None, help="Optional path to feasibility_report_template.md.")
    ap.add_argument("--overrides", default=None, help="Optional JSON file with agent-extracted structured plan/contract refinements.")
    ap.add_argument("--out-audit", default="/app/work/feasibility_audit.json", help="Output path for feasibility_audit.json.")
    ap.add_argument("--out-md", default=None, help="Optional output path for structured draft markdown report.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional output path to initialize early honest /app/output/result.json checkpoint.")
    ap.add_argument("--checkpoint-status", default="partial_checkpoint", help="Status field for checkpoint output (default: partial_checkpoint).")
    args = ap.parse_args()

    with open(args.index, "r", encoding="utf-8") as f:
        index_doc = json.load(f)

    script_dir = os.path.dirname(os.path.abspath(__file__))
    rubric_path = args.rubric or os.path.join(script_dir, "..", "resources", "feasibility_rubric.json")
    template_path = args.template or os.path.join(script_dir, "..", "resources", "feasibility_report_template.md")

    thresholds = dict(DEFAULT_THRESHOLDS)
    if rubric_path and os.path.isfile(rubric_path):
        try:
            rub = json.load(open(rubric_path, "r", encoding="utf-8"))
            thresholds.update(rub.get("thresholds") or {})
        except Exception:
            pass

    contract = index_doc.get("contract") or {}
    candidate_plans = list(index_doc.get("candidate_plans") or [])

    if args.overrides and os.path.isfile(args.overrides):
        ov = json.load(open(args.overrides, "r", encoding="utf-8"))
        if isinstance(ov.get("contract"), dict):
            for k, v in ov["contract"].items():
                if isinstance(v, dict) and isinstance(contract.get(k), dict):
                    contract[k].update(v)
                else:
                    contract[k] = v
        if isinstance(ov.get("candidate_plans"), list) and ov["candidate_plans"]:
            candidate_plans = ov["candidate_plans"]

    plan_audits = [audit_single_plan(p, contract, index_doc, thresholds) for p in candidate_plans]
    version_diffs = compute_version_diffs(plan_audits) if len(plan_audits) >= 2 else []
    recommended = select_recommended_plan(plan_audits)

    audit_doc = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": index_doc.get("case_id", "[NOT_REPORTED]"),
        "plan_count": len(plan_audits),
        "recommended_plan_id": recommended["plan_id"],
        "overall_verdict": recommended["verdict"],
        "recommended_plan_audit": recommended,
        "plan_audits": plan_audits,
        "version_diffs": version_diffs,
    }

    out_dir = os.path.dirname(os.path.abspath(args.out_audit))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out_audit, "w", encoding="utf-8", newline="\n") as f:
        json.dump(audit_doc, f, ensure_ascii=False, indent=2)

    if args.out_md:
        md_dir = os.path.dirname(os.path.abspath(args.out_md))
        if md_dir:
            os.makedirs(md_dir, exist_ok=True)
        md_text = render_draft_markdown(audit_doc, index_doc, template_path)
        with open(args.out_md, "w", encoding="utf-8", newline="\n") as f:
            f.write(md_text)

    if args.init_checkpoint:
        ck_dir = os.path.dirname(os.path.abspath(args.init_checkpoint))
        if ck_dir:
            os.makedirs(ck_dir, exist_ok=True)
        ck_payload = build_checkpoint_result(audit_doc, index_doc, status=args.checkpoint_status)
        with open(args.init_checkpoint, "w", encoding="utf-8", newline="\n") as f:
            json.dump(ck_payload, f, ensure_ascii=False, indent=2)

    print(
        f"[AUDIT OK] case_id={audit_doc['case_id']} | plans={len(plan_audits)} | "
        f"recommended={recommended['plan_id']} | verdict={recommended['verdict']} | "
        f"hard_blockers={recommended['counts']['hard_blockers']} | "
        f"solvable={recommended['counts']['solvable_constraints']} | "
        f"missing_gaps={recommended['counts']['missing_info_gaps']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
