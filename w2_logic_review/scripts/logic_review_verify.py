#!/usr/bin/env python3
"""Script 3: Independent grounding, logic-review quality, false-positive, and contract verifier.

Audits the finalized logic review report (.md) and /app/output/result.json against:
  - <work_dir>/argument_index.json (Script 1 ground-truth sentences, tables, locators, attributions)
  - <work_dir>/logic_audit.json     (Script 2 deterministic findings and coverage)
  - /input/case.json                (verbatim case_id and output_contract)

Catches:
  - Missing output_contract fields or mismatched case_id
  - Fabricated / altered quotes, wrong locators, section-only locators, fabricated numbers
  - Missing premise, conclusion, gap mechanism, 3-axis severity rationale, or concrete revision suggestion
  - Vague non-actionable revision advice ("建议补充论证", "improve logic", etc.)
  - False-positive misreads of cited_other / hypothetical_assumption / intentional_control sentences
  - Forced reject / planted defect verdicts on logically coherent papers
  - Severity flattening and silent omission of coverage gaps (scanned/truncated/failed inputs)
"""

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple


SCHEMA_VERSION = "1.0.0"

VALID_SEVERITIES = {"critical", "major", "minor", "advisory"}
VALID_CATEGORIES = {"factual_error", "insufficient_evidence", "normative_issue", "advisory_suggestion"}
VALID_DIMENSIONS = {
    "factual_grounding", "citation_support", "method_design",
    "statistical_reporting", "argument_chain", "academic_norms"
}
VALID_STATUSES = {"completed", "partial", "needs_review", "failed"}

VAGUE_REVISION_PATTERNS = [
    re.compile(r"^\s*(?:建议|请)?(?:进一步)?(?:补充论证|加强逻辑|完善论证|修改表述|加强分析|补充说明|优化逻辑|提高严谨性|补充实验)[。！!]?\s*$"),
    re.compile(r"^\s*(?:please\s+)?(?:improve|strengthen|clarify|fix|revise|enhance|expand)\s+(?:the\s+)?(?:logic|argument|argumentation|reasoning|discussion|evidence|section|paper|clarity|writing)[\.\!]?\s*$", re.I),
    re.compile(r"^\s*(?:add|provide)\s+(?:more|additional)\s+(?:evidence|analysis|details|arguments?)[\.\!]?\s*$", re.I),
    re.compile(r"^\s*(?:needs?\s+(?:improvement|revision|more\s+evidence|better\s+logic)|revise\s+accordingly)[\.\!]?\s*$", re.I),
]

ACTIONABLE_ANCHOR_RE = re.compile(
    r"(?:\bS\d{3,4}\b|\bTBL\d{2}\b|\bSEC\d{2}\b|\bRQ\d+\b|\bL\d+\b|\bp\.\d+\b|"
    r"replace|rewrite|remove|restore|reconcile|downgrade|qualify|insert|specify|add\s+a\s+|revise\s+|"
    r"替换|改写|删除|降级|限定|补充.*(?:表|节|实验|对照|前提|条件|分析)|修改.*句|对齐|核对)",
    re.I,
)

FORCED_REJECT_RE = re.compile(
    r"\b(?:strong\s+reject|reject|fatal\s+(?:logical\s+)?flaws?|fundamentally\s+flawed|invalid\s+paper|"
    r"major\s+flaws?\s+invalidate|unacceptable\s+logic)\b|"
    r"(?:拒稿|强烈拒稿|严重逻辑硬伤|论证彻底失效|致命逻辑缺陷)",
    re.I,
)

NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])[\-\+]?\d+(?:\.\d+)?(?:\s*%|\s*ms|\s*s\b|\s*pp\b)?")


def normalize_for_match(text: str) -> str:
    s = text.lower()
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extract_output_contract_fields(output_contract: Any) -> List[str]:
    fields: List[str] = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and "name" in item:
                fields.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if "required" in output_contract and isinstance(output_contract["required"], list):
            for k in output_contract["required"]:
                if isinstance(k, str) and k not in fields:
                    fields.append(k)
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            for k in output_contract["properties"].keys():
                if k not in fields:
                    fields.append(k)
        if not fields:
            for k in output_contract.keys():
                if k not in ("type", "description", "title", "$schema", "additionalProperties"):
                    fields.append(k)
    return fields


def quote_matches_source(quote: str, target_text: str) -> bool:
    """Verify quote verbatim grounding against target_text (allows whitespace norm and '...' ellipses)."""
    if not quote or not target_text:
        return False
    nq = normalize_for_match(quote).strip('"\'` ')
    nt = normalize_for_match(target_text)
    if not nq:
        return False
    if nq in nt:
        return True
    # Allow ellipsis-separated segments ("first part ... second part")
    parts = [p.strip() for p in re.split(r"\s*(?:\.\.\.|…)\s*", nq) if len(p.strip()) >= 6]
    if len(parts) >= 2 and all(p in nt for p in parts):
        return True
    return False


def table_quote_matches(quote: str, tbl: Dict[str, Any]) -> bool:
    """Verify a table premise/evidence summary against actual table label, headers, row labels, and cell values."""
    if not quote or not tbl:
        return False
    corpus_parts = [tbl.get("label", ""), tbl.get("caption", "")]
    corpus_parts.extend(tbl.get("headers", []))
    for r in tbl.get("rows", []):
        corpus_parts.append(r.get("row_label", ""))
        corpus_parts.extend(str(v) for v in r.get("cells", {}).values())
    corpus = normalize_for_match(" ".join(corpus_parts))

    nq = normalize_for_match(quote)
    if nq in corpus:
        return True
    # Verify all numbers in the quote appear in the table (or are exact deltas between two table numbers)
    table_nums: List[float] = []
    for e in tbl.get("numeric_entries", []):
        table_nums.append(float(e["value"]))
    # Check label or caption keywords match
    label_tok = normalize_for_match(tbl.get("label", ""))
    if label_tok and label_tok not in nq and normalize_for_match(tbl.get("table_id", "")) not in nq:
        # Check if at least one row label matches
        row_hits = any(normalize_for_match(r.get("row_label", "")) in nq for r in tbl.get("rows", []) if r.get("row_label"))
        if not row_hits:
            return False
    # Strip known table labels/headers/row_labels before checking quantitative numbers
    # so identifiers like 'Baseline-FP32', 'ResNet-50', 'CIFAR-10', 'F1' are not mistaken for cell metrics.
    q_scan = re.sub(r"\b(?:table|tab\.|tbl)\s*\d+[a-z]?\b", " ", nq, flags=re.I)
    known_names = [tbl.get("caption", "")] + list(tbl.get("headers", [])) + [r.get("row_label", "") for r in tbl.get("rows", [])]
    for kn in sorted({normalize_for_match(x) for x in known_names if x}, key=len, reverse=True):
        if len(kn) >= 2:
            q_scan = q_scan.replace(kn, " ")
    for m in re.finditer(r"(?<![a-z_])[\-\+]?\d+(?:\.\d+)?(?![a-z_])", q_scan):
        try:
            v = float(m.group(0))
        except ValueError:
            continue
        direct = any(abs(v - tn) < 0.05 for tn in table_nums)
        delta = any(abs(abs(a - b) - abs(v)) < 0.06 for a in table_nums for b in table_nums)
        if not direct and not delta:
            return False
    return True


def extract_all_manuscript_numbers(arg_index: Dict[str, Any]) -> Set[float]:
    nums: Set[float] = set()
    for s in arg_index.get("sentences", []):
        for m in re.finditer(r"[\-\+]?\d+(?:\.\d+)?", s.get("text", "")):
            try:
                nums.add(float(m.group(0)))
            except ValueError:
                pass
    for t in arg_index.get("tables", []):
        for e in t.get("numeric_entries", []):
            try:
                nums.add(float(e["value"]))
            except (ValueError, KeyError):
                pass
        for m in re.finditer(r"[\-\+]?\d+(?:\.\d+)?", t.get("caption", "") + " " + t.get("label", "")):
            try:
                nums.add(float(m.group(0)))
            except ValueError:
                pass
    return nums


def verify_review(
    arg_index: Dict[str, Any],
    logic_audit: Dict[str, Any],
    result_json: Dict[str, Any],
    report_md: str,
    case_json: Dict[str, Any],
    strict: bool = False,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks_passed: List[str] = []

    def add_err(code: str, msg: str, detail: Optional[Dict[str, Any]] = None) -> None:
        rec = {"code": code, "message": msg}
        if detail:
            rec["detail"] = detail
        errors.append(rec)

    def add_warn(code: str, msg: str, detail: Optional[Dict[str, Any]] = None) -> None:
        rec = {"code": code, "message": msg}
        if detail:
            rec["detail"] = detail
        warnings.append(rec)

    # Index lookup maps
    sentence_map = {s["sentence_id"]: s for s in arg_index.get("sentences", [])}
    table_map = {t["table_id"]: t for t in arg_index.get("tables", [])}
    figure_map = {f["figure_id"]: f for f in arg_index.get("figures", [])}
    section_ids = {sc["section_id"] for sc in arg_index.get("sections", [])}
    source_ids = {src["source_id"] for src in arg_index.get("sources", [])}
    all_sent_text = "\n".join(s["text"] for s in arg_index.get("sentences", []))
    manuscript_nums = extract_all_manuscript_numbers(arg_index)

    # =========================================================================
    # 1. CONTRACT & PROVENANCE VERIFICATION
    # =========================================================================
    expected_case_id = str(case_json.get("case_id", "")).strip()
    actual_case_id = str(result_json.get("case_id", "")).strip()
    if expected_case_id and actual_case_id != expected_case_id:
        add_err(
            "CASE_ID_MISMATCH",
            f"result.json case_id '{actual_case_id}' does not match verbatim case.json case_id '{expected_case_id}'.",
        )
    else:
        checks_passed.append("verbatim_case_id_match")

    required_fields = extract_output_contract_fields(case_json.get("output_contract", {}))
    missing_contract = [f for f in required_fields if f not in result_json or result_json[f] is None]
    if missing_contract:
        add_err(
            "MISSING_OUTPUT_CONTRACT_FIELD",
            f"result.json is missing required output_contract field(s): {', '.join(missing_contract)}.",
            {"missing_fields": missing_contract},
        )
    else:
        checks_passed.append("output_contract_fields_complete")

    for meta_key in ("status", "sources", "uncertainty", "change_records"):
        if meta_key not in result_json or result_json[meta_key] is None:
            add_err("MISSING_HARBOR_METADATA", f"result.json missing required Harbor metadata field '{meta_key}'.")

    status_val = result_json.get("status")
    if status_val not in VALID_STATUSES:
        add_err("INVALID_STATUS", f"result.json status '{status_val}' not in {sorted(VALID_STATUSES)}.")

    # Coverage honesty check
    cov = arg_index.get("coverage", {})
    if not cov.get("is_complete_text", True):
        unc_items = result_json.get("unchecked_items") or []
        unc_text = json.dumps(result_json.get("uncertainty", []), ensure_ascii=False).lower()
        has_disclosure = bool(unc_items) or any(k in unc_text for k in ("incomplete", "unreadable", "scanned", "truncat", "garbled", "failed", "缺失", "截断", "扫描", "无法解析"))
        if not has_disclosure:
            add_err(
                "UNREPORTED_COVERAGE_GAP",
                "Source ingestion had unreadable/scanned/garbled/truncated/failed inputs, but result.json did not disclose this in unchecked_items or uncertainty.",
            )
        else:
            checks_passed.append("honest_coverage_gap_disclosure")
    else:
        checks_passed.append("complete_source_coverage")

    # =========================================================================
    # 2. ISSUE GROUNDING, LOCATOR PRECISION, SCHEMA & ACTIONABLE REVISIONS
    # =========================================================================
    issues = result_json.get("issues")
    if issues is None:
        # Support alias keys if custom output_contract used them
        for alt in ("findings", "review_findings", "logic_issues", "defects"):
            if isinstance(result_json.get(alt), list):
                issues = result_json[alt]
                break
    if not isinstance(issues, list):
        add_err("INVALID_ISSUES_FIELD", "result.json must contain a list under 'issues' (or contract alias).")
        issues = []

    def check_anchor(iss_id: str, role: str, obj: Any) -> Tuple[bool, Optional[Dict[str, Any]]]:
        if not isinstance(obj, dict):
            add_err("MISSING_ANCHOR_OBJECT", f"{iss_id} missing structured '{role}' object with 'text' and 'locator'.")
            return False, None
        txt = str(obj.get("text", "")).strip()
        loc = obj.get("locator")
        if not txt:
            add_err("EMPTY_ANCHOR_TEXT", f"{iss_id} '{role}.text' is empty.")
            return False, None
        if not isinstance(loc, dict) or not loc:
            add_err("MISSING_LOCATOR", f"{iss_id} '{role}.locator' is missing or empty.")
            return False, None

        src_id = loc.get("source_id")
        sec_id = loc.get("section_id")
        sid = loc.get("sentence_id")
        tid = loc.get("table_id")
        fid = loc.get("figure_id")
        pid = loc.get("paragraph_id")

        if src_id and source_ids and src_id not in source_ids:
            add_err("INVALID_SOURCE_ID", f"{iss_id} '{role}' cites non-existent source_id '{src_id}'.")
            return False, loc
        if sec_id and section_ids and sec_id not in section_ids:
            add_err("INVALID_SECTION_ID", f"{iss_id} '{role}' cites non-existent section_id '{sec_id}'.")
            return False, loc

        # Reject coarse section-only locators
        if not (sid or tid or fid or (pid and loc.get("line_start") is not None)):
            add_err(
                "COARSE_LOCATOR_ONLY",
                f"{iss_id} '{role}' provides only a coarse section locator without sentence_id/table_id/figure_id/line locator.",
                {"locator": loc},
            )
            return False, loc

        if sid:
            if sid not in sentence_map:
                add_err("INVALID_SENTENCE_ID", f"{iss_id} '{role}' cites non-existent sentence_id '{sid}'.")
                return False, loc
            real_s = sentence_map[sid]
            real_loc = real_s["locator"]
            # Verify locator consistency (page, section_id, source_id)
            if loc.get("page") is not None and real_loc.get("page") is not None and int(loc["page"]) != int(real_loc["page"]):
                add_err(
                    "LOCATOR_PAGE_MISMATCH",
                    f"{iss_id} '{role}' claims page {loc['page']} for {sid}, but actual page is {real_loc['page']}.",
                )
            if sec_id and real_loc.get("section_id") and sec_id != real_loc["section_id"]:
                add_err(
                    "LOCATOR_SECTION_MISMATCH",
                    f"{iss_id} '{role}' claims section {sec_id} for {sid}, but actual section is {real_loc['section_id']}.",
                )
            if src_id and real_loc.get("source_id") and src_id != real_loc["source_id"]:
                add_err(
                    "LOCATOR_SOURCE_MISMATCH",
                    f"{iss_id} '{role}' claims source {src_id} for {sid}, but actual source is {real_loc['source_id']}.",
                )
            if not quote_matches_source(txt, real_s["text"]):
                add_err(
                    "HALLUCINATED_OR_MISMATCHED_QUOTE",
                    f"{iss_id} '{role}.text' does not match verbatim source sentence {sid}.",
                    {"claimed_quote": txt[:160], "actual_sentence": real_s["text"][:160]},
                )
                return False, loc
        elif tid:
            if tid not in table_map:
                add_err("INVALID_TABLE_ID", f"{iss_id} '{role}' cites non-existent table_id '{tid}'.")
                return False, loc
            if not table_quote_matches(txt, table_map[tid]):
                add_err(
                    "HALLUCINATED_TABLE_QUOTE",
                    f"{iss_id} '{role}.text' does not match actual contents/numbers of {tid}.",
                    {"claimed_quote": txt[:160], "table_id": tid},
                )
                return False, loc
        elif fid:
            if fid not in figure_map:
                add_err("INVALID_FIGURE_ID", f"{iss_id} '{role}' cites non-existent figure_id '{fid}'.")
                return False, loc
            real_f = figure_map[fid]
            if not quote_matches_source(txt, f"{real_f['label']}: {real_f['caption']}"):
                add_err("HALLUCINATED_FIGURE_QUOTE", f"{iss_id} '{role}.text' does not match actual caption of {fid}.")
                return False, loc
        else:
            # Paragraph + line fallback: verify quote appears somewhere in indexed manuscript
            if not quote_matches_source(txt, all_sent_text):
                add_err("HALLUCINATED_OR_MISMATCHED_QUOTE", f"{iss_id} '{role}.text' was not found verbatim in the manuscript.")
                return False, loc

        return True, loc

    grounded_crit_major = 0
    severities_seen: List[str] = []
    categories_seen: Set[str] = set()

    for idx, iss in enumerate(issues):
        iss_id = str(iss.get("issue_id", f"ISSUE#{idx + 1}"))

        ok_p, prem_loc = check_anchor(iss_id, "premise", iss.get("premise"))
        ok_c, claim_loc = check_anchor(iss_id, "conclusion_or_claim", iss.get("conclusion_or_claim"))

        # Gap mechanism
        gap = str(iss.get("gap_mechanism", "")).strip()
        if len(gap) < 20:
            add_err("MISSING_OR_TRIVIAL_GAP_MECHANISM", f"{iss_id} missing substantive 'gap_mechanism' (>=20 chars).")

        # Severity & 3-axis rationale
        sev = str(iss.get("severity", "")).lower().strip()
        if sev not in VALID_SEVERITIES:
            add_err("INVALID_SEVERITY", f"{iss_id} has invalid severity '{sev}' (expected one of {sorted(VALID_SEVERITIES)}).")
        else:
            severities_seen.append(sev)
            if ok_p and ok_c and sev in ("critical", "major"):
                grounded_crit_major += 1

        rat = iss.get("severity_rationale")
        if not isinstance(rat, dict):
            add_err("MISSING_SEVERITY_RATIONALE", f"{iss_id} missing 3-axis 'severity_rationale' object.")
        else:
            for axis in ("affects_main_conclusion", "remediability", "affects_reproducibility_or_validity"):
                if axis not in rat or not rat[axis]:
                    add_err("INCOMPLETE_SEVERITY_RATIONALE", f"{iss_id} severity_rationale missing required axis '{axis}'.")

        # Category & Dimension
        cat = str(iss.get("issue_category", "")).strip()
        if cat not in VALID_CATEGORIES:
            add_err("INVALID_ISSUE_CATEGORY", f"{iss_id} has invalid issue_category '{cat}' (expected one of {sorted(VALID_CATEGORIES)}).")
        else:
            categories_seen.add(cat)

        dim = str(iss.get("review_dimension", "")).strip()
        if dim not in VALID_DIMENSIONS:
            add_err("INVALID_REVIEW_DIMENSION", f"{iss_id} has invalid review_dimension '{dim}'.")

        # Concrete actionable revision suggestion check
        rev = str(iss.get("revision_suggestion", "")).strip()
        if len(rev) < 25:
            add_err("MISSING_OR_TOO_SHORT_REVISION", f"{iss_id} missing actionable 'revision_suggestion' (>=25 chars).")
        elif any(pat.match(rev) for pat in VAGUE_REVISION_PATTERNS) or (len(rev) < 55 and not ACTIONABLE_ANCHOR_RE.search(rev)):
            add_err(
                "NON_ACTIONABLE_REVISION_SUGGESTION",
                f"{iss_id} revision_suggestion is generic/vague rather than sentence-level actionable: '{rev}'.",
            )

        # False-positive attribution misread check
        if isinstance(claim_loc, dict) and claim_loc.get("sentence_id") in sentence_map:
            cs = sentence_map[claim_loc["sentence_id"]]
            attr = cs.get("attribution", "author_claim")
            iss_type = str(iss.get("issue_type", ""))
            if attr in ("cited_other", "hypothetical_assumption", "intentional_control") and iss_type != "citation_support_gap":
                # Only allow if gap_mechanism explicitly addresses why this non-author frame is genuinely problematic
                if not re.search(r"\b(?:misattribut|mischaracteriz|cited\s+paper|external\s+reference)\b|(?:转引错误|引用失实)", gap, re.I):
                    add_err(
                        "FALSE_POSITIVE_ATTRIBUTION_MISREAD",
                        f"{iss_id} flags sentence {cs['sentence_id']} as an author logical flaw, but Script 1 classified it as '{attr}' (protected non-defect context).",
                        {"sentence_id": cs["sentence_id"], "attribution": attr},
                    )

        # Numeric grounding inside gap_mechanism (catch fabricated statistics/measurements)
        # Skip locator tokens like SEC01, S0012, TBL01, L12, p.2, RQ1, ISS-001
        gap_clean = re.sub(r"\b(?:SEC|TBL|FIG|RQ|HYP|CTB|MA|EV|FND|CLM|LIM|DM|ISS\-?|S|P|L)\d+(?:\-\d+)?\b", " ", gap)
        gap_clean = re.sub(r"\bp\.\d+\b|\b(?:Table|Tab\.|Figure|Fig\.|Section)\s*\d+\b", " ", gap_clean, flags=re.I)
        for nm in re.finditer(r"[\-\+]?\d+(?:\.\d+)?\s*(?:%|ms|s\b|pp\b|x\b|×)", gap_clean, re.I):
            val_m = re.search(r"[\-\+]?\d+(?:\.\d+)?", nm.group(0))
            if not val_m:
                continue
            v = float(val_m.group(0))
            direct = any(abs(v - mn) < 0.05 for mn in manuscript_nums)
            delta = any(abs(abs(a - b) - abs(v)) < 0.06 for a in manuscript_nums for b in manuscript_nums)
            if not direct and not delta and manuscript_nums:
                add_err(
                    "FABRICATED_NUMERIC_EVIDENCE",
                    f"{iss_id} gap_mechanism cites numeric figure '{nm.group(0)}' not grounded in manuscript text/tables or exact deltas.",
                    {"figure": nm.group(0)},
                )

    if issues and not any(e["code"].startswith(("HALLUCINATED", "INVALID_", "COARSE_LOCATOR")) for e in errors):
        checks_passed.append("all_issue_locators_and_quotes_grounded")

    # =========================================================================
    # 3. CALIBRATION, ZERO-PLANTED-DEFECT GUARDRAIL & AUDIT RECALL
    # =========================================================================
    # Check severity flattening
    if len(issues) >= 3 and len(categories_seen) >= 2 and len(set(severities_seen)) == 1 and severities_seen[0] in ("major", "minor"):
        add_warn(
            "SEVERITY_FLATTENING_WARNING",
            f"All {len(issues)} issues across multiple categories ({sorted(categories_seen)}) share identical severity '{severities_seen[0]}'; verify calibration.",
        )

    # Zero-planted-defect / forced-reject check on clean papers
    audit_crit_major = (
        logic_audit.get("severity_summary", {}).get("critical", 0)
        + logic_audit.get("severity_summary", {}).get("major", 0)
    )
    verdict_blob = " ".join(
        str(result_json.get(k, ""))
        for k in ("overall_assessment", "verdict", "decision", "recommendation", "summary")
    )
    if audit_crit_major == 0 and grounded_crit_major == 0:
        if FORCED_REJECT_RE.search(verdict_blob) or FORCED_REJECT_RE.search(report_md[:1500]):
            add_err(
                "FORCED_REJECT_ON_CLEAN_PAPER",
                "Zero critical/major logic flaws were verified in the manuscript, yet the review issues a reject / fatal-flaw verdict.",
            )
        else:
            checks_passed.append("zero_planted_defect_calibration_ok")
    elif grounded_crit_major > 0:
        if str(result_json.get("overall_assessment", "")) == "logically_coherent_no_verified_flaws":
            add_err(
                "VERDICT_SEVERITY_MISMATCH",
                f"result.json reports {grounded_crit_major} critical/major issue(s) but sets overall_assessment='logically_coherent_no_verified_flaws'.",
            )
        else:
            checks_passed.append("verdict_matches_severity_profile")

    # Check that deterministic Script-2 critical/major issues were not silently dropped
    dismissed = result_json.get("adjudicated_dismissals", [])
    dismissed_ids = {d.get("issue_id") for d in dismissed if isinstance(d, dict)}
    reported_sigs = {
        (i.get("issue_type"), (i.get("conclusion_or_claim", {}).get("locator") or {}).get("sentence_id"))
        for i in issues
    }
    for a_iss in logic_audit.get("issues", []):
        if a_iss.get("severity") in ("critical", "major"):
            sig = (a_iss.get("issue_type"), (a_iss.get("conclusion_or_claim", {}).get("locator") or {}).get("sentence_id"))
            if sig not in reported_sigs and a_iss.get("issue_id") not in dismissed_ids:
                add_warn(
                    "DROPPED_DETERMINISTIC_FINDING",
                    f"Deterministic Script-2 finding {a_iss['issue_id']} ({a_iss['issue_type']}) is absent from result.json['issues'] and not explained in 'adjudicated_dismissals'.",
                )

    # =========================================================================
    # 4. MARKDOWN REPORT GROUNDING & SYNC VERIFICATION
    # =========================================================================
    if not report_md.strip():
        add_err("EMPTY_REPORT_MD", "logic_review_report.md is missing or empty.")
    else:
        if expected_case_id and expected_case_id not in report_md:
            add_err("REPORT_MISSING_CASE_ID", f"logic_review_report.md does not contain verbatim case_id '{expected_case_id}'.")

        for iss in issues:
            iid = str(iss.get("issue_id", ""))
            if iid and iid not in report_md:
                add_err("REPORT_MISSING_ISSUE_ID", f"Issue '{iid}' present in result.json is missing from logic_review_report.md.")

        # Check blockquotes in report_md that are explicitly paired with a sentence ID S\d{4}
        lines = report_md.splitlines()
        for idx_ln, ln in enumerate(lines):
            bq = re.match(r"^\s*>\s*\"(.{18,})\"\s*$", ln.strip())
            if bq:
                q_txt = bq.group(1).strip()
                prev_ctx = lines[idx_ln - 1] if idx_ln > 0 else ""
                sid_m = re.search(r"\b(S\d{4})\b", prev_ctx)
                tid_m = re.search(r"\b(TBL\d{2})\b", prev_ctx)
                if sid_m and sid_m.group(1) in sentence_map:
                    if not quote_matches_source(q_txt, sentence_map[sid_m.group(1)]["text"]):
                        add_err(
                            "REPORT_HALLUCINATED_BLOCKQUOTE",
                            f"Blockquote in report_md under {sid_m.group(1)} does not match actual manuscript sentence.",
                            {"sentence_id": sid_m.group(1), "quote": q_txt[:140]},
                        )
                elif tid_m and tid_m.group(1) in table_map:
                    if not table_quote_matches(q_txt, table_map[tid_m.group(1)]):
                        add_err(
                            "REPORT_HALLUCINATED_TABLE_QUOTE",
                            f"Blockquote in report_md under {tid_m.group(1)} does not match actual table contents.",
                            {"table_id": tid_m.group(1), "quote": q_txt[:140]},
                        )

        checks_passed.append("report_md_sync_checked")

    passed = (len(errors) == 0) and (not strict or len(warnings) == 0)
    verdict = "PASS" if (len(errors) == 0 and len(warnings) == 0) else ("PASS_WITH_WARNINGS" if len(errors) == 0 and not strict else "FAIL")

    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": actual_case_id or expected_case_id,
        "verdict": verdict,
        "passed": passed,
        "strict_mode": strict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks_passed": checks_passed,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "reported_issues": len(issues),
            "grounded_critical_or_major": grounded_crit_major,
            "deterministic_critical_or_major": audit_crit_major,
            "required_contract_fields": len(required_fields),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify logic review report and result.json grounding & contract compliance.")
    ap.add_argument("--argument-index", required=True, help="Path to argument_index.json (Script 1)")
    ap.add_argument("--logic-audit", required=True, help="Path to logic_audit.json (Script 2)")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json")
    ap.add_argument("--report-md", required=True, help="Path to /app/output/logic_review_report.md")
    ap.add_argument("--case-json", required=True, help="Path to /input/case.json")
    ap.add_argument("--out", required=True, help="Path to write verify_report.json")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures (non-zero exit code)")
    args = ap.parse_args()

    with open(args.argument_index, "r", encoding="utf-8") as f:
        arg_index = json.load(f)
    with open(args.logic_audit, "r", encoding="utf-8") as f:
        logic_audit = json.load(f)
    with open(args.result_json, "r", encoding="utf-8") as f:
        result_json = json.load(f)
    with open(args.case_json, "r", encoding="utf-8") as f:
        case_json = json.load(f)
    report_md = open(args.report_md, "r", encoding="utf-8").read() if os.path.isfile(args.report_md) else ""

    report = verify_review(arg_index, logic_audit, result_json, report_md, case_json, strict=args.strict)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(
        f"[logic_review_verify] verdict={report['verdict']} | case_id={report['case_id']} "
        f"| errors={report['error_count']} | warnings={report['warning_count']} "
        f"| reported_issues={report['stats']['reported_issues']}"
    )
    for err in report["errors"]:
        print(f"  ERROR [{err['code']}]: {err['message']}")
    for wrn in report["warnings"]:
        print(f"  WARN  [{wrn['code']}]: {wrn['message']}")

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
