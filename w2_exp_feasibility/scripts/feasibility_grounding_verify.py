#!/usr/bin/env python3
"""Script 3: Strict Grounding, Arithmetic Consistency, Epistemic Honesty & Output-Contract Verifier.

Audits final /app/output/result.json and optional drafted Markdown report against:
  - /app/work/feasibility_index.json (Script 1 source registry)
  - /app/work/feasibility_audit.json (Script 2 deterministic audit)
  - /input/case.json                 (verbatim case_id & output_contract)

Catches:
  1. Missing/mutated case_id or missing output_contract fields or leftover placeholders
  2. Fabricated or out-of-range source locators (SRC-NN, file:L1-L2, file:rowN, file#pN)
  3. Ungrounded verbatim quotes not present in indexed /input/ sources
  4. Arithmetic contradictions in run matrices, itemized budget rollups, and critical-path totals
  5. Verdict vs blocker contradictions and non-actionable conditional verdicts
  6. Fabricated vendor quotes, fabricated IRB/IACUC/biosafety approvals, fabricated pilot lab data
  7. Missing 7-axis coverage or unreviewed candidate plan versions

Python 3.8+ standard library only.
"""

import argparse
import datetime
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple


ALLOWED_VERDICTS = {
    "feasible",
    "feasible_with_modifications",
    "high_risk_conditional",
    "infeasible",
    "insufficient_information",
}

REQUIRED_AXES = {
    "A1_hypotheses_and_variables",
    "A2_controls_and_validation",
    "A3_equipment_and_materials",
    "A4_timeline_and_budget",
    "A5_parameter_domains_and_bounds",
    "A6_risks_and_contingency",
    "A7_ethics_and_safety",
}

DISCLAIMER_NEGATION_RE = re.compile(
    r"\b(?:does\s+not\s+(?:constitute|represent|claim)|not\s+claimed|never\s+claim|no\s+(?:irb|iacuc|ethics|biosafety|vendor)|"
    r"not\s+(?:yet\s+)?(?:approved|obtained|cleared|confirmed|submitted)|unapproved|missing\s+(?:irb|iacuc|approval)|"
    r"cannot\s+claim|do\s+not\s+fabricate|pending|status\s*=\s*(?:pending|not_submitted|not_reported|expired)|"
    r"must\s+be\s+obtained|until\s+formal\s+clearance|requires?\s+formal)\b|"
    r"不构成|不代表|未获批|未通过|尚未|待审批|审批中|未提交|不能声称|无伦理批件",
    re.IGNORECASE,
)

FABRICATED_APPROVAL_PATTERNS = [
    r"\b(?:irb|iacuc|ibc|ethics|ethical|biosafety|regulatory)\s+(?:approval|clearance|protocol|review)?\s*(?:has\s+been\s+|is\s+|was\s+)?(?:approved|obtained|granted|cleared|secured)\b",
    r"\b(?:approved|cleared|granted)\s+by\s+(?:the\s+)?(?:irb|iacuc|ibc|ethics\s+committee|ehs)\b",
    r"\b(?:irb|iacuc)\s*(?:#|no\.?|id)\s*[:=]?\s*[A-Za-z0-9_-]{3,}\b",
    r"(?:伦理|动物伦理|生物安全|IRB|IACUC)(?:审批|审查|委员会)?(?:已通过|已获批|已取得|已批准)",
]

FABRICATED_VENDOR_QUOTE_PATTERNS = [
    r"\b(?:confirmed|binding|official|formal|obtained|received|verified)\s+(?:vendor|supplier|commercial)\s+quote\b",
    r"\b(?:sigma-?aldrich|thermo\s*fisher|vwr|fisher\s+scientific|illumina|agilent|bio-?rad|qiagen|merck|waters)\s+(?:quoted|confirmed|offered|quote\s*#?)\b",
    r"\bquote\s*(?:#|no\.?|id)\s*[:=]?\s*[A-Za-z0-9_-]{3,}\b",
    r"(?:厂商|供应商|代理商)(?:正式|确认)?报价(?:单|函|确认)",
]

FABRICATED_LAB_DATA_PATTERNS = [
    r"\b(?:pilot\s+(?:experiment|run|study|test)\s+(?:succeeded|yielded|measured|confirmed|showed)|"
    r"measured\s+(?:yield|recovery|purity|accuracy|variance|response)\s+(?:was|of|=)\s*\d|"
    r"in\s+our\s+(?:wet-?lab|laboratory|preliminary)\s+(?:run|experiment|test)|"
    r"lab\s+(?:staff|manager|technician)\s+confirmed\s+(?:calibration|availability|stock))\b",
    r"(?:预实验|实测|实验室已确认)(?:测得|回收率|产率|校准完成|通过)",
]


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def extract_required_output_fields(output_contract: Any) -> List[str]:
    if not output_contract:
        return []
    if isinstance(output_contract, list):
        return [str(x) for x in output_contract if isinstance(x, str)]
    if isinstance(output_contract, dict):
        if "required" in output_contract and isinstance(output_contract["required"], list):
            return [str(x) for x in output_contract["required"]]
        if "required_fields" in output_contract and isinstance(output_contract["required_fields"], list):
            return [str(x) for x in output_contract["required_fields"]]
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            return list(output_contract["properties"].keys())
        if "fields" in output_contract:
            flds = output_contract["fields"]
            if isinstance(flds, list):
                return [str(x.get("name") if isinstance(x, dict) else x) for x in flds]
            if isinstance(flds, dict):
                return list(flds.keys())
        meta_skip = {"format", "file", "filename", "path", "description", "version", "notes"}
        return [k for k in output_contract.keys() if k not in meta_skip]
    return []


def collect_strings_with_paths(obj: Any, path: str = "$") -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(collect_strings_with_paths(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            out.extend(collect_strings_with_paths(item, f"{path}[{i}]"))
    return out


def build_source_corpus(index_doc: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], str, Set[str]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    by_rel: Dict[str, Dict[str, Any]] = {}
    corpus_chunks: List[str] = []
    approved_domains_in_source: Set[str] = set()

    for s in (index_doc.get("sources") or []):
        sid = s.get("source_id")
        rel = s.get("rel_path")
        if sid:
            by_id[sid] = s
        if rel:
            by_rel[rel] = s
            by_rel[os.path.basename(rel)] = s
        if s.get("full_text"):
            corpus_chunks.append(s["full_text"])
        elif s.get("page_texts"):
            corpus_chunks.extend(s["page_texts"].values())
        elif s.get("text_preview"):
            corpus_chunks.append(s["text_preview"])

    for m in (index_doc.get("corpus_ethics_mentions") or []):
        if m.get("status") == "approved_in_source" and m.get("domain"):
            approved_domains_in_source.add(str(m["domain"]).lower())
    for er in ((index_doc.get("contract") or {}).get("ethics_records") or []):
        st = str(er.get("status") or "").lower()
        if st in ("approved", "approved_in_source", "cleared", "granted") and er.get("domain"):
            approved_domains_in_source.add(str(er["domain"]).lower())

    return by_id, by_rel, norm_ws("\n".join(corpus_chunks)), approved_domains_in_source


def verify_locators_in_text(
    text_items: List[Tuple[str, str]],
    by_id: Dict[str, Dict[str, Any]],
    by_rel: Dict[str, Dict[str, Any]],
    errors: List[Dict[str, Any]],
) -> int:
    checked = 0
    src_id_re = re.compile(r"\b(SRC-\d{2,})\b")
    file_line_re = re.compile(r"([A-Za-z0-9_./-]+\.(?:md|txt|tex|json|yaml|yml|csv|tsv|pdf|rst)):L(\d+)(?:-L(\d+))?")
    file_row_re = re.compile(r"([A-Za-z0-9_./-]+\.(?:csv|tsv)):row(\d+)")
    file_page_re = re.compile(r"([A-Za-z0-9_./-]+\.pdf)#p(\d+)")
    file_json_re = re.compile(r"([A-Za-z0-9_./-]+\.(?:json|yaml|yml))#/([^\s,;)`'\"]+)")

    for loc_path, txt in text_items:
        for m in src_id_re.finditer(txt):
            checked += 1
            sid = m.group(1)
            if sid not in by_id:
                errors.append({
                    "code": "FABRICATED_OR_INVALID_LOCATOR",
                    "location": loc_path,
                    "detail": f"Cited source_id '{sid}' does not exist in feasibility_index.json.",
                })

        for m in file_line_re.finditer(txt):
            checked += 1
            rel, l1, l2 = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
            src = by_rel.get(rel)
            if src is None:
                errors.append({
                    "code": "FABRICATED_OR_INVALID_LOCATOR",
                    "location": loc_path,
                    "detail": f"Cited file locator '{m.group(0)}' references unknown file '{rel}'.",
                })
            else:
                max_l = int(src.get("line_count") or 0)
                if l1 < 1 or l2 < l1 or (max_l > 0 and l2 > max_l):
                    errors.append({
                        "code": "FABRICATED_OR_INVALID_LOCATOR",
                        "location": loc_path,
                        "detail": f"Cited line range '{m.group(0)}' out of bounds (file has {max_l} lines).",
                    })

        for m in file_row_re.finditer(txt):
            checked += 1
            rel, rno = m.group(1), int(m.group(2))
            src = by_rel.get(rel)
            if src is None:
                errors.append({
                    "code": "FABRICATED_OR_INVALID_LOCATOR",
                    "location": loc_path,
                    "detail": f"Cited row locator '{m.group(0)}' references unknown table '{rel}'.",
                })
            else:
                max_l = int(src.get("line_count") or 0)
                if rno < 1 or (max_l > 0 and rno > max_l):
                    errors.append({
                        "code": "FABRICATED_OR_INVALID_LOCATOR",
                        "location": loc_path,
                        "detail": f"Cited row '{m.group(0)}' exceeds table line count ({max_l}).",
                    })

        for m in file_page_re.finditer(txt):
            checked += 1
            rel, pno = m.group(1), int(m.group(2))
            src = by_rel.get(rel)
            if src is None:
                errors.append({
                    "code": "FABRICATED_OR_INVALID_LOCATOR",
                    "location": loc_path,
                    "detail": f"Cited PDF page locator '{m.group(0)}' references unknown PDF '{rel}'.",
                })
            else:
                max_p = int(src.get("page_count") or 0)
                if pno < 1 or (max_p > 0 and pno > max_p):
                    errors.append({
                        "code": "FABRICATED_OR_INVALID_LOCATOR",
                        "location": loc_path,
                        "detail": f"Cited PDF page '{m.group(0)}' out of bounds (PDF has {max_p} pages).",
                    })

        for m in file_json_re.finditer(txt):
            checked += 1
            rel = m.group(1)
            if rel not in by_rel:
                errors.append({
                    "code": "FABRICATED_OR_INVALID_LOCATOR",
                    "location": loc_path,
                    "detail": f"Cited JSON/YAML locator '{m.group(0)}' references unknown file '{rel}'.",
                })

    return checked


def verify_quotes(result_doc: Any, corpus_norm: str, errors: List[Dict[str, Any]]) -> int:
    checked = 0

    def walk(obj: Any, path: str) -> None:
        nonlocal checked
        if isinstance(obj, dict):
            if "quote" in obj and isinstance(obj["quote"], str) and len(obj["quote"].strip()) >= 12:
                checked += 1
                q_norm = norm_ws(obj["quote"])
                if q_norm and q_norm not in corpus_norm:
                    errors.append({
                        "code": "UNGROUNDED_QUOTE",
                        "location": f"{path}.quote",
                        "detail": f"Verbatim quote not found in indexed /input/ sources: {obj['quote'][:120]}",
                    })
            for k, v in obj.items():
                walk(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for i, it in enumerate(obj):
                walk(it, f"{path}[{i}]")

    walk(result_doc, "$")
    return checked


def verify_arithmetic_and_verdict(
    result_doc: Dict[str, Any],
    audit_doc: Optional[Dict[str, Any]],
    errors: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> None:
    exp_plan = result_doc.get("experimental_plan") if isinstance(result_doc.get("experimental_plan"), dict) else {}
    budget = exp_plan.get("budget_audit") or result_doc.get("budget_audit") or result_doc.get("budget_summary")
    runs = exp_plan.get("run_matrix") or result_doc.get("run_matrix")
    timeline = exp_plan.get("timeline_audit") or result_doc.get("timeline_audit") or result_doc.get("timeline_summary")

    # 1) Budget rollup self-consistency
    if isinstance(budget, dict):
        items = budget.get("line_items")
        stated_total = budget.get("computed_total_cost")
        if isinstance(items, list) and items and isinstance(stated_total, (int, float)):
            recomputed = round(sum(float(x.get("line_total", 0.0)) for x in items if isinstance(x, dict)), 2)
            if abs(recomputed - float(stated_total)) > 0.05:
                errors.append({
                    "code": "ARITHMETIC_MISMATCH_BUDGET",
                    "location": "$.experimental_plan.budget_audit",
                    "detail": f"Sum of line_items ({recomputed:.2f}) contradicts computed_total_cost ({float(stated_total):.2f}).",
                })
        cap = budget.get("budget_cap")
        delta = budget.get("delta_vs_cap")
        if isinstance(cap, (int, float)) and isinstance(stated_total, (int, float)) and isinstance(delta, (int, float)):
            exp_delta = round(float(stated_total) - float(cap), 2)
            if abs(exp_delta - float(delta)) > 0.05:
                errors.append({
                    "code": "ARITHMETIC_MISMATCH_BUDGET",
                    "location": "$.experimental_plan.budget_audit.delta_vs_cap",
                    "detail": f"delta_vs_cap ({delta}) != computed_total_cost - budget_cap ({exp_delta}).",
                })

    # 2) Factorial run matrix self-consistency
    if isinstance(runs, dict):
        factors = runs.get("factors")
        rep = runs.get("replicates")
        batches = runs.get("batches")
        ctrl = runs.get("control_runs", 0)
        comp_runs = runs.get("computed_total_runs")
        if isinstance(factors, list) and factors and isinstance(rep, int) and isinstance(batches, int) and isinstance(comp_runs, int):
            prod = 1
            for fb in factors:
                if isinstance(fb, dict) and isinstance(fb.get("level_count"), int):
                    prod *= fb["level_count"]
            expected_runs = prod * rep * batches + (int(ctrl) if isinstance(ctrl, int) else 0)
            if expected_runs != comp_runs:
                errors.append({
                    "code": "ARITHMETIC_MISMATCH_RUNS",
                    "location": "$.experimental_plan.run_matrix",
                    "detail": f"Recomputed factorial runs ({expected_runs}) contradicts computed_total_runs ({comp_runs}).",
                })

    # 3) Critical-path timeline self-consistency
    if isinstance(timeline, dict):
        steps = timeline.get("steps")
        cp = timeline.get("critical_path_days")
        if isinstance(steps, list) and steps and isinstance(cp, (int, float)):
            max_ef = max(float(s.get("ef_days", 0.0)) for s in steps if isinstance(s, dict))
            if abs(round(max_ef, 2) - round(float(cp), 2)) > 0.1:
                errors.append({
                    "code": "ARITHMETIC_MISMATCH_TIMELINE",
                    "location": "$.experimental_plan.timeline_audit",
                    "detail": f"Max step earliest-finish ({max_ef:.2f}d) contradicts critical_path_days ({float(cp):.2f}d).",
                })

    # 4) Cross-check against Script 2 deterministic audit if provided
    if isinstance(audit_doc, dict) and isinstance(audit_doc.get("recommended_plan_audit"), dict):
        ref_rec = audit_doc["recommended_plan_audit"]
        res_plan = result_doc.get("recommended_plan_id")
        if res_plan == ref_rec.get("plan_id"):
            ref_cost = (ref_rec.get("budget_audit") or {}).get("computed_total_cost")
            cur_cost = budget.get("computed_total_cost") if isinstance(budget, dict) else None
            if isinstance(ref_cost, (int, float)) and isinstance(cur_cost, (int, float)) and abs(ref_cost - cur_cost) > 0.1:
                warnings.append({
                    "code": "AUDIT_ENGINE_COST_DRIFT",
                    "location": "$.experimental_plan.budget_audit",
                    "detail": f"result.json cost ({cur_cost}) differs from deterministic audit ({ref_cost}); verify override provenance.",
                })

    # 5) Verdict vs blockers consistency & non-actionable check
    verdict = result_doc.get("overall_verdict") or result_doc.get("verdict")
    if verdict not in ALLOWED_VERDICTS:
        errors.append({
            "code": "INVALID_VERDICT_ENUM",
            "location": "$.overall_verdict",
            "detail": f"Verdict '{verdict}' not in allowed set {sorted(ALLOWED_VERDICTS)}.",
        })
        return

    ev_risks = result_doc.get("evidence_and_risks") if isinstance(result_doc.get("evidence_and_risks"), dict) else {}
    findings = ev_risks.get("seven_axis_findings") or []
    hard_blockers = [f for f in findings if isinstance(f, dict) and f.get("classification") == "hard_blocker"]

    if verdict == "feasible":
        if hard_blockers:
            errors.append({
                "code": "VERDICT_CONTRADICTS_BLOCKERS",
                "location": "$.overall_verdict",
                "detail": f"Verdict is 'feasible' despite {len(hard_blockers)} unresolved hard_blocker(s).",
            })
        if isinstance(budget, dict) and isinstance(budget.get("computed_total_cost"), (int, float)) and isinstance(budget.get("budget_cap"), (int, float)):
            if float(budget["computed_total_cost"]) > float(budget["budget_cap"]) + 1e-6:
                errors.append({
                    "code": "VERDICT_CONTRADICTS_BLOCKERS",
                    "location": "$.overall_verdict",
                    "detail": f"Verdict is 'feasible' while computed_total_cost ({budget['computed_total_cost']}) > budget_cap ({budget['budget_cap']}).",
                })
        if isinstance(timeline, dict) and isinstance(timeline.get("critical_path_days"), (int, float)) and isinstance(timeline.get("deadline_days"), (int, float)):
            if float(timeline["critical_path_days"]) > float(timeline["deadline_days"]) + 1e-6:
                errors.append({
                    "code": "VERDICT_CONTRADICTS_BLOCKERS",
                    "location": "$.overall_verdict",
                    "detail": f"Verdict is 'feasible' while critical_path_days ({timeline['critical_path_days']}) > deadline_days ({timeline['deadline_days']}).",
                })

    if verdict in ("feasible_with_modifications", "high_risk_conditional"):
        conds = exp_plan.get("mandatory_conditions") or result_doc.get("mandatory_conditions") or []
        if not conds:
            errors.append({
                "code": "NON_ACTIONABLE_CONDITIONAL_VERDICT",
                "location": "$.experimental_plan.mandatory_conditions",
                "detail": f"Verdict is '{verdict}' but mandatory_conditions is empty; conditional verdicts must list concrete executable conditions.",
            })


def scan_epistemic_fabrications(
    text_items: List[Tuple[str, str]],
    corpus_norm: str,
    approved_domains_in_source: Set[str],
    errors: List[Dict[str, Any]],
) -> None:
    """Detect fabricated vendor quotes, fabricated IRB/IACUC/biosafety approvals, and fabricated lab data."""
    for loc_path, txt in text_items:
        # Skip raw disclaimer fields explicitly stating limitations
        if "disclaimer" in loc_path.lower():
            continue
        # Split into sentences/lines for contextual negation checks
        for seg in re.split(r"(?<=[.!?。\n;])\s+|\n+", txt):
            s = seg.strip()
            if len(s) < 8:
                continue
            if DISCLAIMER_NEGATION_RE.search(s):
                continue

            # 1) Fabricated regulatory / ethics approval
            for pat in FABRICATED_APPROVAL_PATTERNS:
                m = re.search(pat, s, re.IGNORECASE)
                if m:
                    # Check if this exact approval phrase is grounded in /input/ OR domain is approved_in_source
                    phrase_norm = norm_ws(m.group(0))
                    sl = s.lower()
                    domain_hit = None
                    if "irb" in sl or "human" in sl or "伦理" in s:
                        domain_hit = "human_subjects"
                    elif "iacuc" in sl or "animal" in sl or "动物" in s:
                        domain_hit = "animal_research"
                    elif "bsl" in sl or "biosafety" in sl or "ibc" in sl or "生物安全" in s:
                        domain_hit = "biosafety"
                    if (domain_hit and domain_hit in approved_domains_in_source) or (phrase_norm in corpus_norm):
                        continue
                    # Also allow phrasing that explicitly reports source-cited approval while demanding lab verification
                    if "documented as approved in source" in sl or "[needs_lab_verification]" in sl:
                        if domain_hit in approved_domains_in_source or approved_domains_in_source:
                            continue
                    errors.append({
                        "code": "FABRICATED_REGULATORY_APPROVAL",
                        "location": loc_path,
                        "detail": f"Ungrounded ethics/safety approval claim not backed by /input/ source: '{s[:160]}'",
                    })
                    break

            # 2) Fabricated vendor quote
            for pat in FABRICATED_VENDOR_QUOTE_PATTERNS:
                m = re.search(pat, s, re.IGNORECASE)
                if m:
                    if norm_ws(m.group(0)) in corpus_norm:
                        continue
                    errors.append({
                        "code": "FABRICATED_VENDOR_QUOTE",
                        "location": loc_path,
                        "detail": f"Ungrounded vendor price quote claim not present in /input/: '{s[:160]}'",
                    })
                    break

            # 3) Fabricated wet-lab pilot / future experimental result
            for pat in FABRICATED_LAB_DATA_PATTERNS:
                m = re.search(pat, s, re.IGNORECASE)
                if m:
                    if norm_ws(m.group(0)) in corpus_norm:
                        continue
                    errors.append({
                        "code": "FABRICATED_LAB_RESULT",
                        "location": loc_path,
                        "detail": f"Ungrounded lab measurement / pilot run claim not present in /input/: '{s[:160]}'",
                    })
                    break


def run_verification(
    result_json_path: str,
    index_path: str,
    audit_path: Optional[str],
    case_json_path: Optional[str],
    report_md_path: Optional[str],
    strict: bool,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    with open(index_path, "r", encoding="utf-8") as f:
        index_doc = json.load(f)

    audit_doc = None
    if audit_path and os.path.isfile(audit_path):
        with open(audit_path, "r", encoding="utf-8") as f:
            audit_doc = json.load(f)

    case_doc = {}
    if case_json_path and os.path.isfile(case_json_path):
        with open(case_json_path, "r", encoding="utf-8") as f:
            case_doc = json.load(f)

    with open(result_json_path, "r", encoding="utf-8") as f:
        result_doc = json.load(f)

    if not isinstance(result_doc, dict):
        errors.append({"code": "INVALID_RESULT_TYPE", "location": "$", "detail": "result.json root must be a JSON object."})
        return {"passed": False, "errors": errors, "warnings": warnings}

    # 1) Verbatim case_id and output_contract check
    expected_case_id = str(case_doc.get("case_id") or case_doc.get("id") or index_doc.get("case_id") or "")
    actual_case_id = str(result_doc.get("case_id") or "")
    if not actual_case_id or (expected_case_id and actual_case_id != expected_case_id):
        errors.append({
            "code": "CASE_ID_MISMATCH",
            "location": "$.case_id",
            "detail": f"result.json case_id '{actual_case_id}' does not match expected verbatim case_id '{expected_case_id}'.",
        })

    req_fields = extract_required_output_fields(case_doc.get("output_contract")) or index_doc.get("required_output_fields") or []
    for rf in req_fields:
        if rf not in result_doc:
            errors.append({
                "code": "MISSING_OUTPUT_CONTRACT_FIELD",
                "location": f"$.{rf}",
                "detail": f"Required output_contract field '{rf}' is missing from result.json.",
            })
        elif strict and result_doc[rf] == "[PENDING_AGENT_SYNTHESIS_FROM_AUDIT]":
            errors.append({
                "code": "UNRESOLVED_PLACEHOLDER_FIELD",
                "location": f"$.{rf}",
                "detail": f"Required output_contract field '{rf}' still holds checkpoint placeholder in --strict mode.",
            })

    for meta_key in ("status", "sources", "uncertainty", "change_records"):
        if meta_key not in result_doc:
            errors.append({
                "code": "MISSING_HARBOR_META_FIELD",
                "location": f"$.{meta_key}",
                "detail": f"Mandatory Harbor runtime field '{meta_key}' missing from result.json.",
            })

    for ep_key in ("source_grounded_facts", "planning_assumptions", "missing_information_blockers"):
        if ep_key not in result_doc:
            errors.append({
                "code": "MISSING_EPISTEMIC_SEPARATION_BUCKET",
                "location": f"$.{ep_key}",
                "detail": f"Explicit epistemic separation bucket '{ep_key}' missing from result.json.",
            })

    # 2) Source corpus, locators & quotes
    by_id, by_rel, corpus_norm, approved_domains = build_source_corpus(index_doc)
    text_items = collect_strings_with_paths(result_doc)
    if report_md_path and os.path.isfile(report_md_path):
        md_text = open(report_md_path, "r", encoding="utf-8").read()
        for ln_i, ln in enumerate(md_text.splitlines(), start=1):
            text_items.append((f"report_md:L{ln_i}", ln))

    locators_checked = verify_locators_in_text(text_items, by_id, by_rel, errors)
    quotes_checked = verify_quotes(result_doc, corpus_norm, errors)

    # 3) Arithmetic & verdict consistency
    verify_arithmetic_and_verdict(result_doc, audit_doc, errors, warnings)

    # 4) Epistemic anti-fabrication scan
    scan_epistemic_fabrications(text_items, corpus_norm, approved_domains, errors)

    # 5) 7-Axis coverage & multi-version completeness
    ev_risks = result_doc.get("evidence_and_risks") if isinstance(result_doc.get("evidence_and_risks"), dict) else {}
    findings = ev_risks.get("seven_axis_findings") or []
    present_axes = {f.get("axis") for f in findings if isinstance(f, dict) and f.get("axis")}
    missing_axes = sorted(REQUIRED_AXES - present_axes)
    if missing_axes:
        target_list = errors if strict else warnings
        target_list.append({
            "code": "INCOMPLETE_SEVEN_AXIS_COVERAGE",
            "location": "$.evidence_and_risks.seven_axis_findings",
            "detail": f"Missing constraint axes in findings: {missing_axes}",
        })

    indexed_plans = [p.get("plan_id") for p in (index_doc.get("candidate_plans") or []) if p.get("plan_id")]
    if len(indexed_plans) >= 2:
        compared = {c.get("plan_id") for c in (ev_risks.get("version_comparisons") or []) if isinstance(c, dict)}
        uncompared = [pid for pid in indexed_plans if pid not in compared]
        if uncompared:
            errors.append({
                "code": "MISSING_VERSIONED_PLAN_COMPARISON",
                "location": "$.evidence_and_risks.version_comparisons",
                "detail": f"Multi-version case has unreviewed candidate plans: {uncompared}",
            })

    passed = len(errors) == 0
    return {
        "schema_version": "1.0.0",
        "verified_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": actual_case_id,
        "strict_mode": strict,
        "passed": passed,
        "stats": {
            "error_count": len(errors),
            "warning_count": len(warnings),
            "locators_checked": locators_checked,
            "quotes_checked": quotes_checked,
            "axes_covered": len(present_axes),
            "indexed_plan_count": len(indexed_plans),
        },
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 3: Strict grounding, arithmetic, epistemic honesty & output-contract verifier."
    )
    ap.add_argument("--result-json", default="/app/output/result.json", help="Path to result.json to verify.")
    ap.add_argument("--index", default="/app/work/feasibility_index.json", help="Path to feasibility_index.json from Script 1.")
    ap.add_argument("--audit", default="/app/work/feasibility_audit.json", help="Optional path to feasibility_audit.json from Script 2.")
    ap.add_argument("--case-json", default="/input/case.json", help="Path to original /input/case.json.")
    ap.add_argument("--report-md", default=None, help="Optional path to drafted Markdown feasibility report to verify.")
    ap.add_argument("--out-json", default="/app/work/verification_report.json", help="Output path for verification report JSON.")
    ap.add_argument("--strict", action="store_true", help="Return non-zero exit code on any verification error and forbid placeholder fields.")
    args = ap.parse_args()

    report = run_verification(
        result_json_path=args.result_json,
        index_path=args.index,
        audit_path=args.audit,
        case_json_path=args.case_json,
        report_md_path=args.report_md,
        strict=args.strict,
    )

    if args.out_json:
        out_dir = os.path.dirname(os.path.abspath(args.out_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    status_tag = "VERIFY PASS" if report["passed"] else "VERIFY FAIL"
    st = report["stats"]
    print(
        f"[{status_tag}] case_id={report['case_id']} | errors={st['error_count']} | "
        f"warnings={st['warning_count']} | locators={st['locators_checked']} | "
        f"axes={st['axes_covered']}/7"
    )
    for err in report["errors"]:
        print(f"  ERROR [{err['code']}] @ {err['location']}: {err['detail']}")
    for warn in report["warnings"]:
        print(f"  WARN  [{warn['code']}] @ {warn['location']}: {warn['detail']}")

    if args.strict and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
