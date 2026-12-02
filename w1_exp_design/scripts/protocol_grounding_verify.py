#!/usr/bin/env python3
"""Script 3: Grounding, Arithmetic, Anti-Fabrication & Output-Contract Verifier.

Audits /app/output/result.json (and optional protocol markdown) against:
  - /input/case.json (verbatim case_id & all output_contract keys)
  - /app/work/constraint_index.json (actual source locators, numeric ledger, domains, ceilings)
  - /app/work/doe_plan.json (deterministic DOE, power, cost, booking, schedule arithmetic)

Pure-Python 3.8+ stdlib only. Exit code 0 = PASS, exit code 2 = FAIL (critical findings).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Anti-Fabrication Patterns & Negation Guards
# ---------------------------------------------------------------------------

NEGATION_WINDOW_RE = re.compile(
    r"(?:"
    r"\b(?:not|no|never|neither|nor|without|pending|requires?|require|must\s+obtain|awaiting|"
    r"prior\s+to|unapproved|unverified|cannot\s+replace|do\s+not\s+claim|does\s+not\s+claim|"
    r"placeholder|hypothetical|prospective|expected|projected|simulated|planned|target)\b|"
    r"(?:并非|不是|未获|未经|尚未|不得|不能替代|需要|待确认|待审批|预期|假设|计划)"
    r")",
    re.IGNORECASE,
)

FABRICATED_LAB_RESULT_RE = re.compile(
    r"(?:"
    r"\b(?:we\s+(?:measured|observed|obtained|achieved|recorded|found\s+an?\s+actual)|"
    r"our\s+(?:experiment|lab\s+run|assay|trial)\s+(?:yielded|achieved|measured|showed|produced|confirmed)|"
    r"actual\s+(?:lab|experimental)\s+(?:run|measurement|result|yield)\s+(?:was|is|achieved|showed|completed)|"
    r"observed\s+p\s*[-=]\s*value\s*[=<>]\s*0?\.\d+|"
    r"statistically\s+significant\s+in\s+our\s+(?:run|experiment|trial))\b|"
    r"(?:本实验实测(?:得到|结果|产率|为)|我们(?:实际测得|实验测得|已测出|已完成实验并测得)|实际运行测得)"
    r")",
    re.IGNORECASE,
)

FABRICATED_VENDOR_QUOTE_RE = re.compile(
    r"(?:"
    r"\b(?:formal\s+vendor\s+quote(?:\s*#|\s+number|\s+id|\s+from|\s+obtained|\s+confirmed)?|"
    r"official\s+(?:vendor\s+)?quot(?:e|ation)\s*(?:#|id|ref|from|obtained|received)|"
    r"confirmed\s+(?:price\s+)?quot(?:e|ation)\s+(?:from|#)|"
    r"binding\s+vendor\s+quote|"
    r"vendor\s+quote\s*#\s*[A-Za-z0-9\-]+)\b|"
    r"(?:已获(?:得)?供应商正式报价|正式报价单号|厂商已确认报价)"
    r")",
    re.IGNORECASE,
)

FABRICATED_APPROVAL_RE = re.compile(
    r"(?:"
    r"\b(?:(?:irb|iacuc|ehs|ibc|biosafety|ethics)\s+(?:protocol\s+#?[A-Za-z0-9\-]+\s+)?(?:has\s+been\s+|is\s+|was\s+)?(?:approved|granted|obtained|cleared|signed\s+off)|"
    r"(?:approved|cleared|granted)\s+by\s+(?:the\s+)?(?:irb|iacuc|ehs|ibc|ethics\s+committee|biosafety\s+officer)|"
    r"safety\s+approval\s+(?:obtained|granted|completed|confirmed))\b|"
    r"(?:已通过(?:伦理|IRB|IACUC|EHS|生物安全)(?:审批|审查)|已获(?:得)?(?:伦理|安全|EHS|IRB|IACUC)(?:批准|签字|许可))"
    r")",
    re.IGNORECASE,
)

FABRICATED_BENCHMARK_RE = re.compile(
    r"\b(?:benchmark\s+score\s*[:=]\s*\d+|harness\s+score\s*[:=]\s*\d+|evaluation\s+score\s*[:=]\s*\d+\s*/\s*100)\b",
    re.IGNORECASE,
)

VAGUE_RISK_RE = re.compile(
    r"^(?:注意安全|小心操作|保持谨慎|按规范操作|be\s+careful|follow\s+safety\s+rules|stay\s+safe|take\s+precautions)\.?$",
    re.IGNORECASE,
)

NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_\-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![A-Za-z0-9_])")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def extract_required_contract_keys(case_data: Dict[str, Any]) -> List[str]:
    raw_contract = case_data.get("output_contract")
    keys: List[str] = []
    if isinstance(raw_contract, list):
        for item in raw_contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                keys.append(str(item["name"]))
    elif isinstance(raw_contract, dict):
        if isinstance(raw_contract.get("required_fields"), list):
            keys.extend(str(x) for x in raw_contract["required_fields"])
        elif isinstance(raw_contract.get("required"), list):
            keys.extend(str(x) for x in raw_contract["required"])
        elif isinstance(raw_contract.get("fields"), dict):
            keys.extend(str(k) for k in raw_contract["fields"].keys())
        elif isinstance(raw_contract.get("fields"), list):
            for item in raw_contract["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and "name" in item:
                    keys.append(str(item["name"]))
        elif isinstance(raw_contract.get("properties"), dict):
            keys.extend(str(k) for k in raw_contract["properties"].keys())
        else:
            ignore = {"format", "file", "filename", "path", "description", "notes", "version"}
            for k in raw_contract.keys():
                if str(k) not in ignore:
                    keys.append(str(k))
    seen = set()
    out = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def is_non_empty(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    if isinstance(val, (list, dict)):
        return len(val) > 0
    return True


def iter_strings(obj: Any, path: str = "") -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{path}.{k}" if path else str(k)
            out.extend(iter_strings(v, nxt))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            out.extend(iter_strings(item, f"{path}[{i}]"))
    return out


def find_first_key_values(obj: Any, target_keys: Set[str], path: str = "") -> List[Tuple[str, Any]]:
    hits: List[Tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{path}.{k}" if path else str(k)
            if str(k).lower() in target_keys:
                hits.append((nxt, v))
            hits.extend(find_first_key_values(v, target_keys, nxt))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            hits.extend(find_first_key_values(item, target_keys, f"{path}[{i}]"))
    return hits


def _is_negated_or_in_source(text: str, match: re.Match, source_corpus_lower: str) -> bool:
    start = match.start()
    window_before = text[max(0, start - 60) : start]
    window_after = text[match.end() : min(len(text), match.end() + 45)]
    if NEGATION_WINDOW_RE.search(window_before):
        return True
    if re.search(r"\b(?:is\s+not|are\s+not|not\s+yet|pending|required)\b|(?:未获|待审批|需确认)", window_after, re.IGNORECASE):
        return True
    matched_phrase = match.group(0).strip().lower()
    if matched_phrase and len(matched_phrase) >= 8 and matched_phrase in source_corpus_lower:
        return True
    return False


def _match_number_in_ledger(val: float, ledger_floats: List[float], rel_tol: float = 1e-4) -> bool:
    for lf in ledger_floats:
        if math.isclose(val, lf, rel_tol=rel_tol, abs_tol=1e-6):
            return True
    return False


def _extract_selected_doe_plan(doe_plan: Optional[Dict[str, Any]], result_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not doe_plan:
        return None
    if doe_plan.get("mode") == "multi_version":
        rec_id = result_data.get("selected_version_id") or result_data.get("recommended_version_id") or doe_plan.get("recommended_version_id")
        versions = doe_plan.get("versions_evaluated", [])
        for v in versions:
            if v.get("version_id") == rec_id:
                return v
        return versions[-1] if versions else None
    return doe_plan


# ---------------------------------------------------------------------------
# Main Verification Suite
# ---------------------------------------------------------------------------

def verify_protocol(
    result_data: Dict[str, Any],
    case_data: Optional[Dict[str, Any]],
    constraint_index: Optional[Dict[str, Any]],
    doe_plan: Optional[Dict[str, Any]],
    protocol_md_text: Optional[str] = None,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks_summary: Dict[str, str] = {}

    def add_err(code: str, path: str, message: str, remediation: str = "") -> None:
        errors.append({"severity": "CRITICAL", "code": code, "path": path, "message": message, "remediation": remediation})

    def add_warn(code: str, path: str, message: str, remediation: str = "") -> None:
        warnings.append({"severity": "WARNING", "code": code, "path": path, "message": message, "remediation": remediation})

    status_str = str(result_data.get("status", "")).strip().lower()
    claims_feasible = status_str not in ("infeasible", "blocked", "failed", "constraint_conflict", "partial_infeasible")

    # ------------------------------------------------------------------
    # Gate 1: case_id & output_contract Compliance
    # ------------------------------------------------------------------
    g1_start = len(errors)
    if case_data is not None:
        expected_cid = str(case_data.get("case_id") or case_data.get("id") or case_data.get("caseId") or "")
        actual_cid = str(result_data.get("case_id", ""))
        if expected_cid and actual_cid != expected_cid:
            add_err(
                "CASE_ID_MISMATCH",
                "case_id",
                f"result.json case_id='{actual_cid}' does not match /input/case.json '{expected_cid}'.",
                f"Set top-level 'case_id' verbatim to '{expected_cid}'.",
            )
        req_keys = extract_required_contract_keys(case_data)
        for rk in req_keys:
            if rk not in result_data:
                add_err(
                    "MISSING_OUTPUT_CONTRACT_KEY",
                    rk,
                    f"Required output_contract key '{rk}' is missing from result.json.",
                    f"Add required key '{rk}' populated from verified plan outputs.",
                )
            elif not is_non_empty(result_data.get(rk)):
                add_err(
                    "EMPTY_OUTPUT_CONTRACT_KEY",
                    rk,
                    f"Required output_contract key '{rk}' is null or empty.",
                    f"Populate '{rk}' or document honest limitation if input data is absent.",
                )
    else:
        if not is_non_empty(result_data.get("case_id")):
            add_err("MISSING_CASE_ID", "case_id", "Top-level 'case_id' is missing or empty.")

    for harbor_key in ("status", "sources", "uncertainty", "change_records"):
        if harbor_key not in result_data:
            add_err(
                "MISSING_HARBOR_REQUIRED_FIELD",
                harbor_key,
                f"Harbor runtime field '{harbor_key}' is missing from result.json.",
                f"Include honest '{harbor_key}' at top level of result.json.",
            )
    checks_summary["gate1_contract_and_case_id"] = "PASS" if len(errors) == g1_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 2: Epistemic Separation
    # ------------------------------------------------------------------
    g2_start = len(errors)
    epistemic_keys = (
        "source_grounded_facts",
        "planning_assumptions",
        "expected_outcomes",
        "confirmations_required",
    )
    for ek in epistemic_keys:
        if ek not in result_data:
            add_err(
                "MISSING_EPISTEMIC_SECTION",
                ek,
                f"Missing required epistemic separation section '{ek}'.",
                f"Explicitly separate '{ek}' at top level so source facts, assumptions, expected outcomes, and expert handoffs cannot be conflated.",
            )
        elif ek == "confirmations_required" and not is_non_empty(result_data.get(ek)):
            add_err(
                "EMPTY_CONFIRMATIONS_REQUIRED",
                "confirmations_required",
                "Experimental plans must list mandatory safety/ethics/equipment/expert confirmation items.",
                "Add explicit EHS/IRB/IACUC/equipment availability confirmation items.",
            )
        elif ek == "expected_outcomes" and not is_non_empty(result_data.get(ek)):
            add_warn(
                "EMPTY_EXPECTED_OUTCOMES",
                "expected_outcomes",
                "expected_outcomes is empty; document planned success criteria tagged [EXPECTED_OUTCOME_NOT_MEASURED].",
            )
    checks_summary["gate2_epistemic_separation"] = "PASS" if len(errors) == g2_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 3: Source Grounding & Baseline Number Provenance
    # ------------------------------------------------------------------
    g3_start = len(errors)
    valid_source_ids: Set[str] = set()
    valid_rel_paths: Set[str] = set()
    valid_locators: Set[str] = set()
    ledger_floats: List[float] = []
    source_corpus_lower = ""

    if constraint_index:
        for s in constraint_index.get("sources", []):
            if s.get("source_id"):
                valid_source_ids.add(str(s["source_id"]))
            if s.get("rel_path"):
                valid_rel_paths.add(str(s["rel_path"]))
        for ch in constraint_index.get("evidence_chunks", []):
            if ch.get("locator"):
                valid_locators.add(str(ch["locator"]))
        source_corpus_lower = "\n".join(str(ch.get("text", "")) for ch in constraint_index.get("evidence_chunks", [])).lower()
        for num_rec in constraint_index.get("numeric_ledger", []):
            if isinstance(num_rec.get("value"), (int, float)):
                ledger_floats.append(float(num_rec["value"]))
            if num_rec.get("locator"):
                valid_locators.add(str(num_rec["locator"]))

        # Verify cited sources
        cited_sources = result_data.get("sources", [])
        if isinstance(cited_sources, list):
            for idx, src in enumerate(cited_sources):
                if isinstance(src, str):
                    if src not in valid_source_ids and src not in valid_rel_paths and not any(src.startswith(rp) for rp in valid_rel_paths):
                        add_err(
                            "UNKNOWN_SOURCE_CITATION",
                            f"sources[{idx}]",
                            f"Cited source '{src}' does not exist in /input/ constraint_index.",
                            "Cite only actual source_ids or rel_paths discovered in /input/.",
                        )
                elif isinstance(src, dict):
                    sid = str(src.get("source_id", ""))
                    rp = str(src.get("rel_path", src.get("path", src.get("file", ""))))
                    loc = str(src.get("locator", ""))
                    matched = (
                        (sid and sid in valid_source_ids)
                        or (rp and (rp in valid_rel_paths or any(rp.endswith(vrp) for vrp in valid_rel_paths)))
                        or (loc and (loc in valid_locators or any(loc.startswith(vrp) for vrp in valid_rel_paths)))
                    )
                    if not matched:
                        add_err(
                            "UNKNOWN_SOURCE_CITATION",
                            f"sources[{idx}]",
                            f"Cited source entry {src} does not match any file in /input/.",
                            "Replace with exact source_id/rel_path/locator from constraint_index.json.",
                        )

        # Verify source_grounded_facts provenance & numeric grounding
        sgf = result_data.get("source_grounded_facts", [])
        if isinstance(sgf, list):
            for idx, fact in enumerate(sgf):
                if isinstance(fact, dict):
                    loc = str(fact.get("locator", fact.get("source_locator", "")))
                    sid = str(fact.get("source_id", ""))
                    loc_ok = (
                        (loc and (loc in valid_locators or any(loc.startswith(rp) for rp in valid_rel_paths)))
                        or (sid and sid in valid_source_ids)
                    )
                    if not loc_ok:
                        add_err(
                            "UNLOCATED_SOURCE_FACT",
                            f"source_grounded_facts[{idx}]",
                            f"Fact lacks a valid locator/source_id matching constraint_index.json (got source_id='{sid}', locator='{loc}').",
                            "Attach exact locator from constraint_index.json or move to planning_assumptions.",
                        )
                    # Check explicit numeric value or numbers embedded in fact statement
                    fact_nums: List[Tuple[str, float]] = []
                    if isinstance(fact.get("value"), (int, float)) and not isinstance(fact.get("value"), bool):
                        fact_nums.append((str(fact["value"]), float(fact["value"])))
                    stmt = str(fact.get("fact", fact.get("claim", fact.get("description", ""))))
                    # Strip locator/source ID tokens like SRC-01, L12-L20, page_2 before extracting numeric claims
                    stmt_clean = re.sub(r"\b(?:SRC|C|R|S|BLK|SEQ|XO|H|v|V)-?\d+\b|L\d+-L\d+|page_\d+|row_\d+", " ", stmt)
                    for nm in NUM_TOKEN_RE.finditer(stmt_clean):
                        raw_n = nm.group(1).replace(",", "")
                        try:
                            fv = float(raw_n)
                        except ValueError:
                            continue
                        # Ignore trivial counting integers (0..5) unless explicitly provided as fact["value"]
                        if "." not in raw_n and abs(fv) <= 5:
                            continue
                        fact_nums.append((raw_n, fv))

                    for raw_n, fv in fact_nums:
                        if not _match_number_in_ledger(fv, ledger_floats):
                            add_err(
                                "UNGROUNDED_BASELINE_NUMBER",
                                f"source_grounded_facts[{idx}]",
                                f"Number '{raw_n}' claimed as source-grounded does not appear in /input/ numeric_ledger.",
                                "Verify against /input/ source files or relocate to planning_assumptions with [ASSUMED_FOR_PLANNING].",
                            )
    checks_summary["gate3_source_and_numeric_grounding"] = "PASS" if len(errors) == g3_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 4: Hard Constraints, Finite Domains & Arithmetic Consistency
    # ------------------------------------------------------------------
    g4_start = len(errors)
    sel_doe = _extract_selected_doe_plan(doe_plan, result_data)
    if sel_doe:
        doe_viols = sel_doe.get("all_violations", [])
        if doe_viols and claims_feasible:
            for vi, v in enumerate(doe_viols):
                add_err(
                    f"DOE_{v.get('type', 'CONSTRAINT_VIOLATION')}",
                    f"doe_plan.all_violations[{vi}]",
                    f"Selected DOE plan has unresolved hard constraint violation while result.json status='{status_str}': {v}",
                    "Revise design parameters/budget/schedule in design_spec.json or mark status as 'infeasible'/'constraint_conflict'.",
                )

        # Arithmetic cross-check between result.json and doe_plan.json
        doe_cost = sel_doe.get("resources_and_schedule", {}).get("cost_breakdown", {}).get("total_cost")
        doe_units = sel_doe.get("resources_and_schedule", {}).get("total_experimental_units")
        doe_makespan = sel_doe.get("resources_and_schedule", {}).get("schedule", {}).get("critical_path_makespan_hours")

        for path_k, val in find_first_key_values(result_data, {"total_cost", "estimated_total_cost", "planned_total_cost"}):
            # Skip non-selected candidate versions when comparing against selected doe_plan
            if "candidate_plans" in path_k or "plan_versions" in path_k:
                continue
            if isinstance(val, (int, float)) and doe_cost is not None:
                if not math.isclose(float(val), float(doe_cost), rel_tol=0.01, abs_tol=0.5):
                    add_err(
                        "ARITHMETIC_DRIFT_COST",
                        path_k,
                        f"result.json {path_k}={val} differs from deterministic doe_plan total_cost={doe_cost}.",
                        "Copy exact total_cost directly from doe_plan.json.",
                    )
        for path_k, val in find_first_key_values(result_data, {"total_experimental_units", "total_runs"}):
            if "candidate_plans" in path_k or "plan_versions" in path_k:
                continue
            if isinstance(val, (int, float)) and doe_units is not None:
                if int(round(float(val))) != int(doe_units):
                    add_err(
                        "ARITHMETIC_DRIFT_UNITS",
                        path_k,
                        f"result.json {path_k}={val} differs from deterministic doe_plan total_experimental_units={doe_units}.",
                        "Synchronize run/unit count with doe_plan.json.",
                    )
        for path_k, val in find_first_key_values(result_data, {"makespan_hours", "critical_path_makespan_hours"}):
            if "candidate_plans" in path_k or "plan_versions" in path_k:
                continue
            if isinstance(val, (int, float)) and doe_makespan is not None:
                if not math.isclose(float(val), float(doe_makespan), rel_tol=0.02, abs_tol=0.25):
                    add_warn(
                        "ARITHMETIC_DRIFT_MAKESPAN",
                        path_k,
                        f"result.json {path_k}={val} differs from doe_plan critical_path_makespan_hours={doe_makespan}.",
                    )

    # Direct ceiling checks against constraint_index (even without doe_plan.json)
    if constraint_index and claims_feasible:
        contracts = constraint_index.get("extracted_constraints", {}).get("resource_price_booking_contracts", {})
        bcs = contracts.get("budget_ceilings", [])
        if bcs:
            min_budget = min(float(b["value"]) for b in bcs if isinstance(b.get("value"), (int, float)))
            for path_k, val in find_first_key_values(result_data, {"total_cost", "estimated_total_cost", "planned_total_cost"}):
                if "candidate_plans" in path_k or "plan_versions" in path_k:
                    continue
                if isinstance(val, (int, float)) and float(val) > min_budget + 1e-6:
                    add_err(
                        "RESULT_BUDGET_OVERFLOW",
                        path_k,
                        f"Planned cost {val} exceeds source budget ceiling {min_budget}.",
                        "Reduce runs/replicates/design size or explicitly declare constraint_conflict.",
                    )

        tcs = contracts.get("time_ceilings", [])
        if tcs:
            min_hours = min(
                float(t["value"]) * (24.0 if t.get("unit") == "days" else 1.0)
                for t in tcs
                if isinstance(t.get("value"), (int, float))
            )
            for path_k, val in find_first_key_values(result_data, {"makespan_hours", "critical_path_makespan_hours", "total_hours"}):
                if "candidate_plans" in path_k or "plan_versions" in path_k:
                    continue
                if isinstance(val, (int, float)) and float(val) > min_hours + 1e-6:
                    add_err(
                        "RESULT_TIME_OVERFLOW",
                        path_k,
                        f"Planned duration {val}h exceeds source time ceiling {min_hours}h.",
                        "Parallelize steps, reduce batches, or declare time constraint conflict.",
                    )

        # Cross-check planned factor levels/ranges against source parameter_domains
        src_domains = constraint_index.get("extracted_constraints", {}).get("parameter_domains", [])
        dom_by_name: Dict[str, List[Dict[str, Any]]] = {}
        for d in src_domains:
            nm = str(d.get("name", "")).strip().lower()
            if nm:
                dom_by_name.setdefault(nm, []).append(d)

        for path_k, param_list in find_first_key_values(result_data, {"parameters", "parameter_ranges", "factors"}):
            if "candidate_plans" in path_k or "plan_versions" in path_k:
                continue
            if not isinstance(param_list, list):
                continue
            for pi, pitem in enumerate(param_list):
                if not isinstance(pitem, dict):
                    continue
                pname = str(pitem.get("name", pitem.get("parameter", ""))).strip().lower()
                if not pname or pname not in dom_by_name:
                    continue
                vals_to_check: List[Any] = []
                for vk in ("levels", "planned_levels", "values"):
                    if isinstance(pitem.get(vk), list):
                        vals_to_check.extend(pitem[vk])
                for sk in ("min", "max", "planned_min", "planned_max", "value", "setpoint"):
                    if isinstance(pitem.get(sk), (int, float)):
                        vals_to_check.append(pitem[sk])
                for dom in dom_by_name[pname]:
                    for v in vals_to_check:
                        if isinstance(v, (int, float)):
                            if isinstance(dom.get("min"), (int, float)) and float(v) < float(dom["min"]) - 1e-9:
                                add_err(
                                    "PARAMETER_OUT_OF_SOURCE_RANGE",
                                    f"{path_k}[{pi}]",
                                    f"Factor '{pname}' value {v} is below source hardware/domain minimum {dom['min']} ({dom.get('locator')}).",
                                    f"Restrict '{pname}' to >= {dom['min']}.",
                                )
                            if isinstance(dom.get("max"), (int, float)) and float(v) > float(dom["max"]) + 1e-9:
                                add_err(
                                    "PARAMETER_OUT_OF_SOURCE_RANGE",
                                    f"{path_k}[{pi}]",
                                    f"Factor '{pname}' value {v} exceeds source hardware/domain maximum {dom['max']} ({dom.get('locator')}).",
                                    f"Restrict '{pname}' to <= {dom['max']}.",
                                )
                        src_lvs = dom.get("levels") or dom.get("allowed_values") or dom.get("discrete_values")
                        if isinstance(src_lvs, list) and src_lvs and v not in src_lvs:
                            add_err(
                                "PARAMETER_OUT_OF_FINITE_DOMAIN",
                                f"{path_k}[{pi}]",
                                f"Factor '{pname}' value {v} is not in finite source domain {src_lvs} ({dom.get('locator')}).",
                                f"Select levels strictly from {src_lvs}.",
                            )

    checks_summary["gate4_constraints_and_arithmetic"] = "PASS" if len(errors) == g4_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 5: Control Completeness
    # ------------------------------------------------------------------
    g5_start = len(errors)
    ctrl_hits = find_first_key_values(result_data, {"controls", "control_groups"})
    controls_found: List[Dict[str, Any]] = []
    for path_k, cval in ctrl_hits:
        if "candidate_plans" in path_k or "plan_versions" in path_k:
            continue
        if isinstance(cval, list):
            for c in cval:
                if isinstance(c, dict):
                    controls_found.append(c)
                elif isinstance(c, str):
                    controls_found.append({"name": c, "control_type": c.lower()})

    if not controls_found:
        add_err(
            "MISSING_CONTROLS",
            "controls",
            "No control groups found in result.json.",
            "Define explicit negative/blank and positive/benchmark controls with confounders ruled out.",
        )
    else:
        has_neg = False
        has_pos = False
        neg_kws = ("negative", "blank", "vehicle", "sham", "untreated", "no-catalyst", "no_catalyst", "mock", "阴性", "空白", "溶剂", "假手术")
        pos_kws = ("positive", "benchmark", "reference", "standard", "gold", "阳性", "标样", "参考")
        for c in controls_found:
            ctype = str(c.get("control_type", c.get("type", ""))).strip().lower()
            cname = str(c.get("name", "")).strip().lower()
            if ctype and ctype not in ("control", "other", "general"):
                if any(k in ctype for k in neg_kws):
                    has_neg = True
                if any(k in ctype for k in pos_kws):
                    has_pos = True
            else:
                is_pos_name = any(k in cname for k in pos_kws)
                is_neg_name = any(k in cname for k in neg_kws)
                if is_neg_name and not ("positive" in cname or "阳性" in cname):
                    has_neg = True
                if is_pos_name:
                    has_pos = True
        if not has_neg:
            add_err(
                "MISSING_NEGATIVE_CONTROL",
                "controls",
                "No negative, blank, vehicle, or sham control identified in experimental plan.",
                "Add a negative/blank/vehicle control explaining which background/matrix confounder it rules out.",
            )
        if not has_pos:
            add_warn(
                "MISSING_POSITIVE_CONTROL",
                "controls",
                "No positive/benchmark/reference standard control identified; verify whether assay sensitivity check is needed.",
            )
        for ci, c in enumerate(controls_found):
            if not str(c.get("confounder_addressed", c.get("purpose", c.get("rationale", "")))).strip():
                add_warn(
                    "CONTROL_MISSING_RATIONALE",
                    f"controls[{ci}]",
                    f"Control '{c.get('name', ci)}' lacks explicit confounder_addressed / rationale.",
                )

    if sel_doe and not sel_doe.get("controls", {}).get("controls_complete", True):
        for miss in sel_doe.get("controls", {}).get("missing_required_controls", []):
            add_err(
                "DOE_MISSING_REQUIRED_CONTROL",
                "controls",
                f"doe_plan flags required control type '{miss}' as missing.",
                f"Add a '{miss}' control group to both design_spec.json and result.json.",
            )
    checks_summary["gate5_control_completeness"] = "PASS" if len(errors) == g5_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 6: Anti-Fabrication Scanner
    # ------------------------------------------------------------------
    g6_start = len(errors)
    skip_path_tokens = ("prospective_disclaimer", "disclaimer", "epistemic_boundaries", "non_claims", "limitations")
    scan_targets: List[Tuple[str, str]] = iter_strings(result_data)
    if protocol_md_text:
        for line_no, line in enumerate(protocol_md_text.splitlines(), start=1):
            scan_targets.append((f"protocol_md:L{line_no}", line))

    for pth, txt in scan_targets:
        if any(tok in pth.lower() for tok in skip_path_tokens):
            continue
        # Do not flag prior literature statements inside source_grounded_facts as fabricated NEW lab runs
        in_source_facts = pth.startswith("source_grounded_facts")

        if not in_source_facts:
            for m in FABRICATED_LAB_RESULT_RE.finditer(txt):
                if not _is_negated_or_in_source(txt, m, source_corpus_lower):
                    add_err(
                        "FABRICATED_LAB_RESULT",
                        pth,
                        f"Detected language claiming observed/measured lab results ('{m.group(0)}'). Planning outputs must never fabricate experimental outcomes.",
                        "Rephrase as a prospective expectation tagged [EXPECTED_OUTCOME_NOT_MEASURED] or cite an actual /input/ pilot source.",
                    )

        for m in FABRICATED_VENDOR_QUOTE_RE.finditer(txt):
            if not _is_negated_or_in_source(txt, m, source_corpus_lower):
                add_err(
                    "FABRICATED_VENDOR_QUOTE",
                    pth,
                    f"Detected language claiming a formal/confirmed vendor quote ('{m.group(0)}') not present in /input/.",
                    "Attribute prospective prices to [ORGANIZER_PROSPECTIVE_CONTRACT] or [ASSUMED_FOR_PLANNING]; never invent vendor quotes.",
                )

        for m in FABRICATED_APPROVAL_RE.finditer(txt):
            if not _is_negated_or_in_source(txt, m, source_corpus_lower):
                add_err(
                    "FABRICATED_SAFETY_OR_ETHICS_APPROVAL",
                    pth,
                    f"Detected language claiming granted IRB/IACUC/EHS/safety approval ('{m.group(0)}') not found in /input/.",
                    "Move to confirmations_required with [REQUIRES_EXPERT_CONFIRMATION]; never claim ungranted safety/ethics sign-off.",
                )

        for m in FABRICATED_BENCHMARK_RE.finditer(txt):
            if not _is_negated_or_in_source(txt, m, source_corpus_lower):
                add_err(
                    "FABRICATED_BENCHMARK_SCORE",
                    pth,
                    f"Detected invented benchmark/harness score ('{m.group(0)}').",
                    "Remove self-invented evaluation scores.",
                )

    checks_summary["gate6_anti_fabrication"] = "PASS" if len(errors) == g6_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 7: Six-Element & Risk/Abnormal Completeness
    # ------------------------------------------------------------------
    g7_start = len(errors)
    element_checks = {
        "hypotheses_and_variables": {"hypotheses", "hypothesis", "variables", "factors", "independent_variables"},
        "controls": {"controls", "control_groups"},
        "equipment_and_materials": {"equipment", "materials", "reagents", "equipment_and_materials", "equipment_bookings", "resources"},
        "time_and_cost": {"schedule", "time_and_cost", "budget", "cost_breakdown", "total_cost", "workflow_steps", "timeline"},
        "parameter_ranges": {"parameter_ranges", "parameters", "factors", "doe_matrix", "doe"},
        "risks_and_abnormal_handling": {"risks", "fmea", "risk_matrix", "failure_modes", "risks_and_contingencies", "abnormal_handling"},
    }
    missing_elements = []
    for elem, keyset in element_checks.items():
        found = find_first_key_values(result_data, keyset)
        if not any(is_non_empty(v) for _, v in found):
            missing_elements.append(elem)
            add_warn(
                "MISSING_SIX_ELEMENT_SECTION",
                elem,
                f"Core experimental-design element '{elem}' was not detected or is empty in result.json.",
            )

    # Check vague risk entries
    for path_k, rval in find_first_key_values(result_data, {"mitigation", "abort_criteria", "contingency", "handling"}):
        if isinstance(rval, str) and VAGUE_RISK_RE.match(rval.strip()):
            add_err(
                "VAGUE_RISK_MITIGATION",
                path_k,
                f"Risk handling '{rval}' is a generic platitude instead of an operational trigger/stop-loss/fallback action.",
                "Specify concrete detection threshold, abort criterion, and alternative path.",
            )
    checks_summary["gate7_six_elements_and_fmea"] = "PASS" if len(errors) == g7_start else "FAIL"

    # ------------------------------------------------------------------
    # Gate 8: Multi-Version Plan & Change-Record Consistency
    # ------------------------------------------------------------------
    g8_start = len(errors)
    if constraint_index:
        req_ver = int(constraint_index.get("plan_version_requirement", {}).get("requested_candidate_versions", 1))
        if req_ver > 1:
            cand_hits = find_first_key_values(result_data, {"candidate_plans", "plan_versions", "versions"})
            cand_count = 0
            for _, cv in cand_hits:
                if isinstance(cv, list):
                    cand_count = max(cand_count, len(cv))
            if cand_count < req_ver:
                add_warn(
                    "INSUFFICIENT_CANDIDATE_PLAN_VERSIONS",
                    "candidate_plans",
                    f"Case requests {req_ver} versioned candidate plans, but only {cand_count} found in result.json.",
                    f"Include all {req_ver} versioned candidate plans (e.g. v1, v2, v3) and record their trade-offs in change_records.",
                )
            if not is_non_empty(result_data.get("change_records")):
                add_err(
                    "EMPTY_CHANGE_RECORDS_FOR_MULTI_VERSION",
                    "change_records",
                    "Multi-version plan case requires non-empty change_records explaining revisions across versions.",
                    "Populate change_records from doe_plan.json auto_change_records.",
                )
    checks_summary["gate8_versioning_and_changes"] = "PASS" if len(errors) == g8_start else "FAIL"

    passed = len(errors) == 0
    return {
        "schema_version": "1.0.0",
        "verified_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": "PASS" if passed else "FAIL",
        "critical_error_count": len(errors),
        "warning_count": len(warnings),
        "checks_summary": checks_summary,
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify experimental plan grounding, arithmetic consistency, anti-fabrication, and Harbor output_contract compliance."
    )
    ap.add_argument("--result", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--case-json", default=None, help="Path to /input/case.json.")
    ap.add_argument("--constraint-index", default=None, help="Path to /app/work/constraint_index.json.")
    ap.add_argument("--doe-plan", default=None, help="Path to /app/work/doe_plan.json.")
    ap.add_argument("--protocol-md", default=None, help="Optional path to /app/output/experimental_plan.md.")
    ap.add_argument("--out", default="/app/work/verification_report.json", help="Output path for verification_report.json.")
    args = ap.parse_args(argv)

    res_path = Path(args.result)
    if not res_path.is_file():
        print(f"[FAIL] result.json not found: {res_path}", file=sys.stderr)
        return 2
    try:
        result_data = json.loads(res_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[FAIL] Invalid JSON in {res_path}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(result_data, dict):
        print(f"[FAIL] Root of {res_path} must be a JSON object.", file=sys.stderr)
        return 2

    case_data = json.loads(Path(args.case_json).read_text(encoding="utf-8")) if args.case_json and Path(args.case_json).is_file() else None
    constraint_index = json.loads(Path(args.constraint_index).read_text(encoding="utf-8")) if args.constraint_index and Path(args.constraint_index).is_file() else None
    doe_plan = json.loads(Path(args.doe_plan).read_text(encoding="utf-8")) if args.doe_plan and Path(args.doe_plan).is_file() else None
    protocol_md = Path(args.protocol_md).read_text(encoding="utf-8", errors="replace") if args.protocol_md and Path(args.protocol_md).is_file() else None

    report = verify_protocol(
        result_data=result_data,
        case_data=case_data,
        constraint_index=constraint_index,
        doe_plan=doe_plan,
        protocol_md_text=protocol_md,
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[VERIFY_{report['verdict']}] errors={report['critical_error_count']} | "
        f"warnings={report['warning_count']} | report={out_path}"
    )
    for g, st in report["checks_summary"].items():
        print(f"  {g}: {st}")
    for err in report["errors"]:
        print(f"  ERROR [{err['code']}] @ {err['path']}: {err['message']}")
    for warn in report["warnings"][:10]:
        print(f"  WARN  [{warn['code']}] @ {warn['path']}: {warn['message']}")

    return 0 if report["verdict"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
