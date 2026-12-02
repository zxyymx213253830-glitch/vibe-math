#!/usr/bin/env python3
"""Grounding, anti-bias calibration, and Harbor output_contract verifier.

Audits /app/output/result.json and optional /app/output/stat_review_report.md
against /app/work/stat_index.json, /app/work/stat_audit.json, and /input/case.json.

Verifies:
  1. Verbatim case_id and full output_contract field completeness
  2. Verbatim quote grounding in indexed sources
  3. Exact locator validity (source_id, page, section_id, paragraph_id, table_id, line bounds)
  4. Reported number / test-statistic grounding (excluding recomputed audit fields)
  5. Anti-bias severity calibration (no forced defects; [NOT_REPORTED] != verified_error)
  6. Honesty marker and [UNREADABLE] propagation into uncertainty
  7. 5-core and 6-broad facet coverage accounting

Outputs:
  - <work_dir>/grounding_audit.json (or --out)
"""

import argparse
import json
import os
import re
import sys

SCHEMA_VERSION = "1.0.0"

PLACEHOLDER_PATTERNS = [
    re.compile(r"^\s*(?:TODO|TBD|FIXME|PLACEHOLDER|INSERT\s+HERE|<\s*[^>]+\s*>)\s*$", re.I),
]

CORE_5_FACETS = {
    "study_design", "variable_definition", "statistical_methods",
    "sample_size_power", "result_reporting",
}
BROAD_6_FACETS = {
    "fact_verification", "citation_support", "method_design",
    "statistical_reporting", "inference_chain", "academic_norms",
}


def norm_text(s):
    if not s:
        return ""
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_for_match(s):
    s = norm_text(s).lower()
    s = s.strip('"\' ')
    s = re.sub(r"^\.\.\.\s*|\s*\.\.\.$", "", s).strip()
    return s


def extract_numeric_tokens(text):
    """Extract numeric tokens with normalized variants for source checking."""
    toks = re.findall(r"(?<![A-Za-z0-9_])(?:\d+\.\d+|\.\d+|\d{2,})(?![A-Za-z0-9_])", text or "")
    out = []
    for t in toks:
        variants = {t}
        if t.startswith("."):
            variants.add("0" + t)
        elif t.startswith("0."):
            variants.add(t[1:])
        try:
            fv = float(t)
            if "." in t:
                stripped = f"{fv:g}"
                variants.add(stripped)
        except ValueError:
            pass
        out.append((t, variants))
    return out


def parse_required_contract_keys(case_data, case_brief):
    keys = []
    if isinstance(case_brief, dict):
        oc = case_brief.get("output_contract")
        if isinstance(oc, dict) and isinstance(oc.get("required_keys"), list):
            keys.extend([str(k) for k in oc["required_keys"]])
    if isinstance(case_data, dict):
        raw = case_data.get("output_contract")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item not in keys:
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name") and str(item["name"]) not in keys:
                    keys.append(str(item["name"]))
        elif isinstance(raw, dict):
            for list_key in ("required_fields", "required"):
                if isinstance(raw.get(list_key), list):
                    for k in raw[list_key]:
                        if isinstance(k, str) and k not in keys:
                            keys.append(k)
            props = raw.get("properties") or raw.get("fields") or raw.get("schema")
            if isinstance(props, dict) and not keys:
                for k in props.keys():
                    if k not in keys:
                        keys.append(k)
            if not keys:
                meta = {"version", "format", "path", "description", "notes"}
                for k in raw.keys():
                    if k not in meta and k not in keys:
                        keys.append(k)
    return keys


def is_placeholder_value(val):
    if val is None:
        return True
    if isinstance(val, str):
        if not val.strip():
            return True
        for pat in PLACEHOLDER_PATTERNS:
            if pat.match(val):
                return True
    return False


def flatten_reported_strings(obj):
    out = []
    if obj is None:
        return out
    if isinstance(obj, (int, float)):
        out.append(str(obj))
    elif isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, list):
        for x in obj:
            out.extend(flatten_reported_strings(x))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            # Skip metadata keys that are computed/derived labels rather than raw reported numbers
            if str(k).lower() in {"p_value_count", "significant_p_count", "max_detected_n", "valid_range"}:
                continue
            out.extend(flatten_reported_strings(v))
    return out


def quote_is_grounded(quote, source_id, by_source_corpus, full_corpus):
    q = norm_for_match(quote)
    if len(q) < 6:
        return True, "short_or_empty"
    target = by_source_corpus.get(source_id, "") if source_id else ""
    if target and q in target:
        return True, "exact_in_source"
    if q in full_corpus:
        return True, "exact_in_corpus"
    # Support ellipsis-split fragments ("part A ... part B")
    if "..." in q:
        parts = [p.strip() for p in q.split("...") if len(p.strip()) >= 8]
        if parts and all((p in target or p in full_corpus) for p in parts):
            return True, "ellipsis_fragments_exact"
    # Punctuation-stripped check (helps when PDF wraps hyphens/spaces differently)
    q_alnum = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", q).strip()
    if len(q_alnum) >= 10:
        corpus_alnum = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", target or full_corpus)
        if q_alnum in corpus_alnum:
            return True, "alnum_normalized_match"
        if target:
            full_alnum = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", full_corpus)
            if q_alnum in full_alnum:
                return True, "alnum_corpus_match"
    # Diagnostic token overlap
    q_toks = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", q))
    c_toks = set(re.findall(r"[a-z0-9\u4e00-\u9fff]{2,}", target or full_corpus))
    overlap = len(q_toks & c_toks) / len(q_toks) if q_toks else 0.0
    return False, f"unmatched (token_overlap={overlap:.2f})"


def main():
    ap = argparse.ArgumentParser(
        description="Verify grounding, calibration, and output_contract compliance of review outputs."
    )
    ap.add_argument("--result-json", default="/app/output/result.json", help="Path to result.json.")
    ap.add_argument("--work-dir", default="/app/work", help="Directory containing stat_index.json, case_brief.json, stat_audit.json.")
    ap.add_argument("--report-md", default=None, help="Optional path to stat_review_report.md.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json.")
    ap.add_argument("--out", default=None, help="Output path for grounding_audit.json (defaults to <work-dir>/grounding_audit.json).")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures (exit code 1).")
    args = ap.parse_args()

    errors = []
    warnings = []

    out_path = args.out or os.path.join(args.work_dir, "grounding_audit.json")
    index_path = os.path.join(args.work_dir, "stat_index.json")
    brief_path = os.path.join(args.work_dir, "case_brief.json")
    audit_path = os.path.join(args.work_dir, "stat_audit.json")

    if not os.path.isfile(args.result_json):
        errors.append(f"Missing result.json at {args.result_json}")
        report = {"schema_version": SCHEMA_VERSION, "verdict": "FAIL", "errors": errors, "warnings": warnings, "metrics": {}}
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(f"[review_grounding_verify] FAIL errors={len(errors)}")
        sys.exit(1)

    try:
        with open(args.result_json, "r", encoding="utf-8") as f:
            result = json.load(f)
    except Exception as exc:
        errors.append(f"Invalid JSON in {args.result_json}: {exc}")
        result = {}

    if not isinstance(result, dict):
        errors.append("result.json top-level value must be a JSON object.")
        result = {}

    stat_index = {}
    if os.path.isfile(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            stat_index = json.load(f)
    else:
        errors.append(f"Missing stat_index.json at {index_path}; cannot verify grounding.")

    case_brief = {}
    if os.path.isfile(brief_path):
        with open(brief_path, "r", encoding="utf-8") as f:
            case_brief = json.load(f)

    stat_audit = {}
    if os.path.isfile(audit_path):
        with open(audit_path, "r", encoding="utf-8") as f:
            stat_audit = json.load(f)

    case_data = {}
    if args.case_json and os.path.isfile(args.case_json):
        try:
            with open(args.case_json, "r", encoding="utf-8") as f:
                case_data = json.load(f)
        except Exception as exc:
            warnings.append(f"Could not parse case.json at {args.case_json}: {exc}")

    # 1. Contract & case_id verification
    expected_case_id = None
    if case_data.get("case_id") is not None:
        expected_case_id = str(case_data["case_id"])
    elif case_brief.get("case_id") and case_brief.get("case_id") != "[MISSING_CASE_ID]":
        expected_case_id = str(case_brief["case_id"])

    actual_case_id = result.get("case_id")
    if expected_case_id is not None:
        if actual_case_id != expected_case_id:
            errors.append(f"case_id mismatch: expected '{expected_case_id}', got '{actual_case_id}'.")
    elif not actual_case_id:
        errors.append("result.json missing 'case_id'.")

    harbor_meta_keys = ["case_id", "status", "sources", "uncertainty", "change_records"]
    missing_harbor = [k for k in harbor_meta_keys if k not in result]
    for k in missing_harbor:
        errors.append(f"result.json missing required Harbor runtime metadata field '{k}'.")

    req_contract_keys = parse_required_contract_keys(case_data, case_brief)
    missing_contract = []
    placeholder_contract = []
    for k in req_contract_keys:
        if k not in result:
            missing_contract.append(k)
            errors.append(f"result.json missing required output_contract field '{k}'.")
        elif is_placeholder_value(result[k]):
            placeholder_contract.append(k)
            errors.append(f"output_contract field '{k}' contains empty or unresolved placeholder value.")

    contract_completeness = (
        (len(req_contract_keys) - len(missing_contract) - len(placeholder_contract)) / len(req_contract_keys)
        if req_contract_keys else 1.0
    )

    # Build source index lookup tables
    sources_by_id = {s["source_id"]: s for s in stat_index.get("sources", [])}
    valid_sections = {s["section_id"] for s in stat_index.get("sections", [])}
    valid_paragraphs = {p["paragraph_id"] for p in stat_index.get("paragraphs", [])}
    valid_tables = {t["table_id"] for t in stat_index.get("tables", [])}

    by_source_chunks = {}
    all_chunks = []
    for p in stat_index.get("paragraphs", []):
        txt = norm_for_match(p.get("text", ""))
        by_source_chunks.setdefault(p["source_id"], []).append(txt)
        all_chunks.append(txt)
    for t in stat_index.get("tables", []):
        raw_t = t.get("raw_text") or ""
        row_t = " \n ".join(" | ".join(str(c) for c in r) for r in [t.get("headers", [])] + t.get("rows", []))
        for chunk in (raw_t, row_t):
            if chunk:
                txt = norm_for_match(chunk)
                by_source_chunks.setdefault(t["source_id"], []).append(txt)
                all_chunks.append(txt)
    for s in stat_index.get("sections", []):
        txt = norm_for_match(s.get("title", ""))
        by_source_chunks.setdefault(s["source_id"], []).append(txt)
        all_chunks.append(txt)

    by_source_corpus = {sid: " \n ".join(chunks) for sid, chunks in by_source_chunks.items()}
    full_corpus = " \n ".join(all_chunks)
    extraction_health = stat_index.get("extraction_health", "ok")

    # 2, 3, 4, 5: Inspect all findings and sound_practices
    findings = result.get("findings") if isinstance(result.get("findings"), list) else []
    sound_practices = result.get("sound_practices") if isinstance(result.get("sound_practices"), list) else []
    all_items = [("finding", f) for f in findings] + [("sound_practice", sp) for sp in sound_practices]

    quotes_checked = 0
    quotes_grounded = 0
    locators_checked = 0
    locators_valid = 0
    reported_nums_checked = 0
    reported_nums_grounded = 0
    calibration_errors = 0

    for kind, item in all_items:
        if not isinstance(item, dict):
            errors.append(f"Non-object entry in {kind} list.")
            continue
        fid = item.get("finding_id") or item.get("id") or "UNNAMED"
        cat = item.get("category", "sound_practice" if kind == "sound_practice" else "")
        sev = item.get("severity", "")
        quote = item.get("quote", "")
        loc = item.get("locator") if isinstance(item.get("locator"), dict) else {}
        evidence = str(item.get("evidence", ""))
        marker = item.get("honesty_marker") or ""

        # Locator validity check
        if extraction_health != "empty_or_unreadable" and loc:
            locators_checked += 1
            loc_ok = True
            sid = loc.get("source_id")
            if sid and sid != "NONE":
                if sid not in sources_by_id:
                    errors.append(f"{fid}: invalid locator source_id '{sid}' not in stat_index.")
                    loc_ok = False
                else:
                    smeta = sources_by_id[sid]
                    pg = loc.get("page")
                    if pg is not None and smeta.get("page_count") is not None:
                        if not isinstance(pg, int) or pg < 1 or pg > smeta["page_count"]:
                            errors.append(f"{fid}: page {pg} out of bounds for {sid} (1..{smeta['page_count']}).")
                            loc_ok = False
                    ln = loc.get("line_start")
                    if ln is not None and smeta.get("line_count", 0) > 0:
                        if not isinstance(ln, int) or ln < 1 or ln > smeta["line_count"] + 5:
                            errors.append(f"{fid}: line_start {ln} out of bounds for {sid} (1..{smeta['line_count']}).")
                            loc_ok = False
            sec_id = loc.get("section_id")
            if sec_id and sec_id not in valid_sections and sec_id not in valid_tables and sec_id != "S0":
                errors.append(f"{fid}: invalid section_id '{sec_id}' not in stat_index.")
                loc_ok = False
            para_id = loc.get("paragraph_id")
            if para_id and para_id not in valid_paragraphs and para_id not in valid_tables and para_id != "P0":
                errors.append(f"{fid}: invalid paragraph_id '{para_id}' not in stat_index.")
                loc_ok = False
            tbl_id = loc.get("table_id")
            if tbl_id and tbl_id not in valid_tables:
                errors.append(f"{fid}: invalid table_id '{tbl_id}' not in stat_index.")
                loc_ok = False
            if loc_ok:
                locators_valid += 1
        elif cat == "verified_error" and not loc and not item.get("locator_text"):
            errors.append(f"{fid}: verified_error lacks a source locator (possible ungrounded/forced defect).")

        # Quote grounding check
        if quote and extraction_health != "empty_or_unreadable":
            quotes_checked += 1
            ok, reason = quote_is_grounded(quote, loc.get("source_id"), by_source_corpus, full_corpus)
            if ok:
                quotes_grounded += 1
            else:
                errors.append(f"{fid}: ungrounded quote not found in indexed source ({reason}): '{quote[:100]}'")

        # Reported number grounding check (strictly excludes item['computed'])
        reported_obj = item.get("reported")
        if reported_obj is not None and extraction_health != "empty_or_unreadable":
            rep_strs = flatten_reported_strings(reported_obj)
            for rs in rep_strs:
                for raw_tok, variants in extract_numeric_tokens(rs):
                    reported_nums_checked += 1
                    target_c = by_source_corpus.get(loc.get("source_id"), full_corpus) if loc.get("source_id") else full_corpus
                    if any((v in target_c or v in full_corpus) for v in variants):
                        reported_nums_grounded += 1
                    else:
                        errors.append(f"{fid}: ungrounded reported numeric value '{raw_tok}' not found in source text.")

        # Anti-bias & severity calibration checks
        if cat == "sound_practice" and sev in {"critical", "major"}:
            calibration_errors += 1
            errors.append(f"{fid}: calibration violation — sound_practice cannot have severity '{sev}'.")
        if cat == "advisory_suggestion" and sev in {"critical", "major"}:
            calibration_errors += 1
            errors.append(f"{fid}: calibration violation — advisory_suggestion cannot have severity '{sev}'.")
        if cat == "verified_error":
            if not evidence.strip():
                calibration_errors += 1
                errors.append(f"{fid}: verified_error has empty evidence (unsubstantiated defect verdict).")
            if marker == "[NOT_REPORTED]":
                calibration_errors += 1
                errors.append(f"{fid}: calibration violation — '[NOT_REPORTED]' omission must be 'insufficient_evidence' or 'reporting_standard', not 'verified_error'.")
        if cat == "insufficient_evidence":
            if "[NOT_REPORTED]" not in (evidence + " " + str(item.get("title", "")) + " " + marker):
                warnings.append(f"{fid}: insufficient_evidence item should include explicit '[NOT_REPORTED]' marker.")
        if cat == "needs_verification":
            combined = evidence + " " + str(item.get("title", "")) + " " + marker
            if "[NEEDS_VERIFICATION]" not in combined and "[UNREADABLE]" not in combined:
                warnings.append(f"{fid}: needs_verification item should include explicit '[NEEDS_VERIFICATION]' or '[UNREADABLE]' marker.")

    # 6. Markdown report grounding check (optional --report-md)
    report_quotes_checked = 0
    report_quotes_grounded = 0
    if args.report_md:
        if not os.path.isfile(args.report_md):
            errors.append(f"Specified report markdown file does not exist: {args.report_md}")
        else:
            with open(args.report_md, "r", encoding="utf-8", errors="replace") as f:
                md_text = f.read()
            # Check Verbatim Quote lines in markdown report
            for m in re.finditer(r'(?:Verbatim\s+Quote|Quote)\s*[:：]\s*"([^"\n]{12,400})"', md_text, re.I):
                q = m.group(1)
                if extraction_health != "empty_or_unreadable":
                    report_quotes_checked += 1
                    ok, reason = quote_is_grounded(q, None, by_source_corpus, full_corpus)
                    if ok:
                        report_quotes_grounded += 1
                    else:
                        errors.append(f"report_md: ungrounded Verbatim Quote ({reason}): '{q[:100]}'")
            # Check out-of-bounds page references when PDF sources exist
            pdf_max_pages = max(
                (s["page_count"] for s in stat_index.get("sources", []) if s.get("page_count") is not None),
                default=None,
            )
            if pdf_max_pages is not None:
                for pm in re.finditer(r"\b(?:page|p\.)\s*(\d{1,4})\b", md_text, re.I):
                    pno = int(pm.group(1))
                    if pno < 1 or pno > pdf_max_pages:
                        errors.append(f"report_md: cited page {pno} exceeds maximum source page count ({pdf_max_pages}).")

    # 7. Unreadable warning propagation & deterministic critical finding retention
    unreadable_warns = [w for w in stat_index.get("warnings", []) if "[UNREADABLE]" in w]
    unc_text = json.dumps(result.get("uncertainty", []), ensure_ascii=False)
    if unreadable_warns and "[UNREADABLE]" not in unc_text:
        errors.append("Source extraction produced [UNREADABLE] warnings, but result.json['uncertainty'] failed to disclose '[UNREADABLE]'.")

    if stat_audit:
        det_crit = [f for f in stat_audit.get("findings", []) if f.get("category") == "verified_error" and f.get("severity") == "critical"]
        res_ver = [f for f in findings if isinstance(f, dict) and f.get("category") == "verified_error"]
        if det_crit and not res_ver:
            warnings.append(
                f"Deterministic stat_audit.json detected {len(det_crit)} critical verified_error finding(s), but result.json contains 0 verified_error items; verify whether they were deliberately resolved and logged in change_records."
            )

    # 8. Facet coverage check (5 core + 6 broad)
    fc = result.get("facet_coverage")
    if isinstance(fc, dict):
        c5 = fc.get("core_5_facets") if isinstance(fc.get("core_5_facets"), dict) else {}
        b6 = fc.get("broad_6_facets") if isinstance(fc.get("broad_6_facets"), dict) else {}
        miss_c5 = sorted(CORE_5_FACETS - set(c5.keys()))
        miss_b6 = sorted(BROAD_6_FACETS - set(b6.keys()))
        if miss_c5:
            warnings.append(f"result.json facet_coverage missing core facets: {miss_c5}")
        if miss_b6:
            warnings.append(f"result.json facet_coverage missing broad facets: {miss_b6}")
    else:
        warnings.append("result.json missing structured 'facet_coverage' dictionary covering the 5 core and 6 broad facets.")

    if errors:
        verdict = "FAIL"
    elif warnings:
        verdict = "PASS_WITH_WARNINGS"
    else:
        verdict = "PASS"

    total_q = quotes_checked + report_quotes_checked
    total_q_ok = quotes_grounded + report_quotes_grounded
    metrics = {
        "contract_completeness": round(contract_completeness, 4),
        "quotes_checked": total_q,
        "quotes_grounded": total_q_ok,
        "quote_grounding_rate": round(total_q_ok / total_q, 4) if total_q else 1.0,
        "locators_checked": locators_checked,
        "locators_valid": locators_valid,
        "locator_validity_rate": round(locators_valid / locators_checked, 4) if locators_checked else 1.0,
        "reported_numbers_checked": reported_nums_checked,
        "reported_numbers_grounded": reported_nums_grounded,
        "reported_number_grounding_rate": round(reported_nums_grounded / reported_nums_checked, 4) if reported_nums_checked else 1.0,
        "severity_calibration_ok": calibration_errors == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
    }

    audit_report = {
        "schema_version": SCHEMA_VERSION,
        "case_id": actual_case_id,
        "verdict": verdict,
        "metrics": metrics,
        "errors": errors,
        "warnings": warnings,
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(audit_report, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(
        f"[review_grounding_verify] verdict={verdict} errors={len(errors)} warnings={len(warnings)} "
        f"quotes={total_q_ok}/{total_q} locators={locators_valid}/{locators_checked} "
        f"reported_nums={reported_nums_grounded}/{reported_nums_checked} "
        f"contract={metrics['contract_completeness']:.2f}"
    )
    for e in errors:
        print(f"  ERROR: {e}")
    for w in warnings:
        print(f"  WARN: {w}")

    if verdict == "FAIL" or (args.strict and verdict != "PASS"):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
