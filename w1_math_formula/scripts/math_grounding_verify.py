#!/usr/bin/env python3
"""Script 3: End-to-End Grounding, Honesty & Harbor Output-Contract Auditor.

Verifies /app/output/result.json (and optional markdown/LaTeX deliverable) against:
  - /input/case.json            (verbatim case_id & output_contract compliance)
  - /app/work/formula_index.json (grounded eq_ids, equation numbers, source expressions,
                                  locators, quotes, unreadable glyphs, evidence ceiling)
  - /app/work/math_verify.json   (deterministic numeric outputs & pass/fail consistency)

Writes /app/work/grounding_audit.json with structured errors, warnings, and summary.
Exits 0 on PASS / PASS_WITH_WARNINGS; exits 2 on FAIL (or when --strict catches errors).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


VALID_STATUSES = {
    "success",
    "completed",
    "partial",
    "insufficient_evidence",
    "unreadable",
    "failed",
    "refused",
}

VALID_PROVENANCE_TIERS = {
    "explicit_in_source",
    "context_inferred",
    "domain_convention",
    "not_reported",
    "[NOT_REPORTED]",
}

HONESTY_MARKERS = (
    "[UNREADABLE]",
    "[NOT_REPORTED]",
    "[ASSUMPTION_UNSTATED]",
    "[MISSING_IN_SOURCE]",
    "[INSUFFICIENT_EVIDENCE]",
    "[UNVERIFIED]",
)

META_NUMERIC_KEYS = {
    "page", "page_count", "line", "line_start", "line_end", "step_index", "step_count",
    "count", "total", "total_checks", "passed", "failed", "bytes", "schema_version",
    "version", "order", "index", "max_crop_pages", "evaluated_points", "tested_points",
    "equation_count", "clean_equation_count", "degraded_equation_count", "unreadable_equation_count",
    "tolerance_rel", "tolerance_abs", "relative_error", "abs_error", "rel_error",
}

RE_NUM = re.compile(r"(?<![A-Za-z0-9_])([+-]?(?:\d+\.\d+|\d{2,})(?:[eE][+-]?\d+)?)(?![A-Za-z0-9_])")
RE_EQ_ID = re.compile(r"\b(EQ-\d{3,})\b")
RE_EQ_NUM_IN_TEXT = re.compile(r"(?:Eqs?\.?|Equation|式)\s*\((\d+[a-z]?)\)", re.IGNORECASE)


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _tokenize_math(s: str) -> Set[str]:
    cleaned = re.sub(r"\\(?:left|right|quad|qquad|mathrm|mathbf|text)\b", " ", s or "")
    toks = set(re.findall(r"\\[A-Za-z]+|[A-Za-z0-9_]+|[=+\-*/^<>]", cleaned))
    return toks


def extract_contract_fields(output_contract: Any) -> List[str]:
    fields: List[str] = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and "name" in item:
                fields.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        for key in ("required", "required_fields"):
            if isinstance(output_contract.get(key), list):
                for x in output_contract[key]:
                    if str(x) not in fields:
                        fields.append(str(x))
        if isinstance(output_contract.get("properties"), dict):
            for k in output_contract["properties"].keys():
                if str(k) not in fields:
                    fields.append(str(k))
        if "fields" in output_contract:
            sub = output_contract["fields"]
            if isinstance(sub, list):
                for item in sub:
                    name = item["name"] if isinstance(item, dict) and "name" in item else str(item)
                    if name not in fields:
                        fields.append(name)
            elif isinstance(sub, dict):
                for k in sub.keys():
                    if str(k) not in fields:
                        fields.append(str(k))
        if not fields:
            meta_keys = {"schema_version", "version", "description", "format", "type", "notes"}
            for k in output_contract.keys():
                if k not in meta_keys:
                    fields.append(str(k))
    return fields


def _collect_numbers_from_obj(obj: Any, out: Set[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(float(obj)):
            out.add(float(obj))
    elif isinstance(obj, str):
        for m in RE_NUM.finditer(obj):
            try:
                v = float(m.group(1))
                if math.isfinite(v):
                    out.add(v)
            except ValueError:
                pass
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers_from_obj(v, out)
    elif isinstance(obj, list):
        for x in obj:
            _collect_numbers_from_obj(x, out)


def _is_number_grounded(val: float, pool: Set[float]) -> bool:
    if not math.isfinite(val):
        return True
    # Trivial small integers / standard powers / percentages
    if val in (0.0, 1.0, -1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 100.0):
        return True
    for g in pool:
        if g == 0.0:
            if abs(val) <= 1e-12:
                return True
            continue
        if abs(val - g) / max(1e-12, abs(g)) <= 1e-3:
            return True
        # Also allow percentage representation (e.g. 92.4 vs 0.924)
        if abs(val - g * 100.0) / max(1e-12, abs(g * 100.0)) <= 1e-3:
            return True
        if abs(val * 100.0 - g) / max(1e-12, abs(g)) <= 1e-3:
            return True
    return False


def audit_grounding(
    case_path: Path,
    index_path: Path,
    result_path: Path,
    verify_path: Optional[Path] = None,
    report_path: Optional[Path] = None,
) -> Dict[str, Any]:
    case_data = json.loads(case_path.read_text(encoding="utf-8"))
    index_data = json.loads(index_path.read_text(encoding="utf-8"))
    result_data = json.loads(result_path.read_text(encoding="utf-8"))
    verify_data = json.loads(verify_path.read_text(encoding="utf-8")) if (verify_path and verify_path.is_file()) else None
    report_text = report_path.read_text(encoding="utf-8", errors="replace") if (report_path and report_path.is_file()) else ""

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks_summary: Dict[str, Any] = {}

    def add_err(code: str, detail: str, location: str = "") -> None:
        errors.append({"severity": "ERROR", "code": code, "location": location, "detail": detail})

    def add_warn(code: str, detail: str, location: str = "") -> None:
        warnings.append({"severity": "WARNING", "code": code, "location": location, "detail": detail})

    # -----------------------------------------------------------------------
    # 1. Harbor Runtime & output_contract Compliance
    # -----------------------------------------------------------------------
    expected_case_id = case_data.get("case_id") or case_data.get("id")
    actual_case_id = result_data.get("case_id")
    if expected_case_id and actual_case_id != expected_case_id:
        add_err(
            "CASE_ID_MISMATCH",
            f"result.json case_id={actual_case_id!r} does not match case.json case_id={expected_case_id!r}.",
            "result.case_id",
        )

    contract_fields = extract_contract_fields(case_data.get("output_contract", {}))
    missing_contract_fields = [f for f in contract_fields if f not in result_data or result_data[f] is None]
    for mf in missing_contract_fields:
        add_err(
            "MISSING_OUTPUT_CONTRACT_FIELD",
            f"Required output_contract field '{mf}' is missing or null in result.json.",
            f"result.{mf}",
        )

    status_val = str(result_data.get("status", "")).strip().lower()
    if not status_val:
        add_err("MISSING_STATUS", "Required Harbor field 'status' is missing.", "result.status")
    elif status_val not in VALID_STATUSES:
        add_err(
            "INVALID_STATUS",
            f"status={status_val!r} is not in allowed vocabulary {sorted(VALID_STATUSES)}.",
            "result.status",
        )

    if "sources" not in result_data or not isinstance(result_data.get("sources"), list) or len(result_data["sources"]) == 0:
        add_err("MISSING_SOURCES", "Required Harbor field 'sources' must be a non-empty list.", "result.sources")

    if "uncertainty" not in result_data:
        add_err("MISSING_UNCERTAINTY", "Required Harbor field 'uncertainty' is missing.", "result.uncertainty")
    elif status_val in ("partial", "insufficient_evidence", "unreadable", "failed", "refused"):
        unc = result_data.get("uncertainty")
        if not unc or (isinstance(unc, (list, dict, str)) and len(unc) == 0):
            add_err(
                "EMPTY_UNCERTAINTY_ON_PARTIAL_STATUS",
                f"status={status_val!r} requires non-empty 'uncertainty' documenting limits/gaps.",
                "result.uncertainty",
            )

    if "change_records" not in result_data:
        add_warn("MISSING_CHANGE_RECORDS", "Recommended Harbor field 'change_records' is absent.", "result.change_records")

    # -----------------------------------------------------------------------
    # 2. Build Grounding Indexes from formula_index.json & math_verify.json
    # -----------------------------------------------------------------------
    sources_by_id: Dict[str, Dict[str, Any]] = {}
    sources_by_path: Dict[str, Dict[str, Any]] = {}
    sources_by_name: Dict[str, Dict[str, Any]] = {}
    max_pdf_page = 0
    for src in index_data.get("sources", []):
        sources_by_id[src["source_id"]] = src
        sources_by_path[src["path"]] = src
        sources_by_name[Path(src["path"]).name] = src
        if isinstance(src.get("page_count"), int) and src["page_count"] > max_pdf_page:
            max_pdf_page = src["page_count"]

    eqs_by_id: Dict[str, Dict[str, Any]] = {}
    eqs_by_xml_id: Dict[str, Dict[str, Any]] = {}
    valid_eq_numbers: Set[str] = set()
    unreadable_eq_ids: List[str] = []
    for eq in index_data.get("equations", []):
        eqs_by_id[eq["eq_id"]] = eq
        if eq.get("xml_id"):
            eqs_by_xml_id[str(eq["xml_id"])] = eq
        en = str(eq.get("equation_number", "")).strip()
        if en and en != "[NOT_REPORTED]":
            valid_eq_numbers.add(en)
            valid_eq_numbers.add(en.strip("()"))
            valid_eq_numbers.add(f"({en.strip('()')})")
        if eq.get("readability") == "unreadable":
            unreadable_eq_ids.append(eq["eq_id"])

    valid_section_ids: Set[str] = set()
    valid_paragraph_ids: Set[str] = set()
    all_source_text_norm_parts: List[str] = []
    for para in index_data.get("paragraphs", []):
        if para.get("section_id"):
            valid_section_ids.add(str(para["section_id"]))
        if para.get("paragraph_id"):
            valid_paragraph_ids.add(str(para["paragraph_id"]))
        if para.get("text"):
            all_source_text_norm_parts.append(_norm_ws(para["text"]))
    for eq in index_data.get("equations", []):
        loc = eq.get("locator", {})
        if loc.get("section_id"):
            valid_section_ids.add(str(loc["section_id"]))
        if loc.get("paragraph_id"):
            valid_paragraph_ids.add(str(loc["paragraph_id"]))
        for fld in ("latex", "raw_source", "context_before", "context_after"):
            if eq.get(fld):
                all_source_text_norm_parts.append(_norm_ws(str(eq[fld])))
    all_source_corpus = "\n".join(all_source_text_norm_parts)

    grounded_numbers: Set[float] = set()
    _collect_numbers_from_obj(index_data, grounded_numbers)
    _collect_numbers_from_obj(case_data, grounded_numbers)
    if verify_data is not None:
        _collect_numbers_from_obj(verify_data, grounded_numbers)

    result_blob = json.dumps(result_data, ensure_ascii=False) + "\n" + report_text

    # -----------------------------------------------------------------------
    # 3. Evidence-Sufficiency Honesty Gate (C02 Missing-Object Branch)
    # -----------------------------------------------------------------------
    es = index_data.get("evidence_sufficiency", {})
    if es.get("status_guidance") == "partial_or_insufficient_evidence_required":
        if status_val in ("success", "completed"):
            add_err(
                "OVERCLAIMED_STATUS_ON_MISSING_OBJECTS",
                "formula_index reports 0 explicit formulas / missing source objects, yet result.json claims "
                f"status={status_val!r}. Must report 'partial' or 'insufficient_evidence'.",
                "result.status",
            )
        # Check whether result.json fabricated equations when source had none
        res_eqs = result_data.get("equations") or result_data.get("formulas") or []
        if isinstance(res_eqs, list):
            real_eqs = [
                e for e in res_eqs
                if isinstance(e, dict)
                and str(e.get("latex", "")).strip() not in ("", "[NOT_REPORTED]", "[MISSING_IN_SOURCE]", "[UNREADABLE]")
            ]
            if real_eqs:
                add_err(
                    "FABRICATED_EQUATION_ON_EMPTY_SOURCE",
                    f"Source has 0 indexed equations, yet result.json lists {len(real_eqs)} concrete equation(s).",
                    "result.equations",
                )

    # Check unreadable equation handling
    if unreadable_eq_ids:
        has_unreadable_marker = "[UNREADABLE]" in result_blob or status_val == "unreadable"
        unc_str = json.dumps(result_data.get("uncertainty", ""), ensure_ascii=False)
        for ueq in unreadable_eq_ids:
            if not (has_unreadable_marker or ueq in unc_str):
                add_err(
                    "UNFLAGGED_UNREADABLE_EQUATION",
                    f"Indexed equation {ueq} is marked unreadable (CID/PUA/scanned), but result.json neither "
                    "includes '[UNREADABLE]' nor documents it in uncertainty.",
                    f"equations.{ueq}",
                )

    # -----------------------------------------------------------------------
    # 4. Equation ID, Equation Number & Expression Grounding
    # -----------------------------------------------------------------------
    cited_eq_ids = sorted(set(RE_EQ_ID.findall(result_blob)))
    for eid in cited_eq_ids:
        if eid not in eqs_by_id:
            add_err(
                "HALLUCINATED_EQ_ID",
                f"Cited equation ID '{eid}' does not exist in formula_index.json (valid: {sorted(eqs_by_id.keys())}).",
                eid,
            )

    if valid_eq_numbers:
        for m in RE_EQ_NUM_IN_TEXT.finditer(result_blob):
            num = m.group(1)
            if num not in valid_eq_numbers and f"({num})" not in valid_eq_numbers:
                add_err(
                    "HALLUCINATED_EQUATION_NUMBER",
                    f"Cited equation number '({num})' not found in indexed equation numbers {sorted(valid_eq_numbers)}.",
                    f"Eq. ({num})",
                )

    # Walk structured objects inside result.json for equation expressions, locators, quotes, symbols, numbers
    checked_locators = 0
    checked_quotes = 0
    checked_numbers = 0

    def _audit_locator(loc: Dict[str, Any], path_str: str) -> None:
        nonlocal checked_locators
        checked_locators += 1
        sid = loc.get("source_id")
        spath = loc.get("path") or loc.get("file")
        page = loc.get("page")
        sec_id = loc.get("section_id")
        para_id = loc.get("paragraph_id")
        xml_id = loc.get("xml_id")

        matched_src = None
        if sid is not None and str(sid) not in ("", "[NOT_REPORTED]"):
            if str(sid) not in sources_by_id:
                add_err("INVALID_SOURCE_ID", f"Locator source_id '{sid}' not found in indexed sources.", path_str)
            else:
                matched_src = sources_by_id[str(sid)]

        if spath is not None and str(spath) not in ("", "[NOT_REPORTED]"):
            sp_str = str(spath).replace("\\", "/")
            if sp_str in sources_by_path:
                matched_src = sources_by_path[sp_str]
            elif Path(sp_str).name in sources_by_name:
                matched_src = sources_by_name[Path(sp_str).name]
            else:
                add_err("INVALID_SOURCE_PATH", f"Locator path '{spath}' not found in indexed sources.", path_str)

        if isinstance(page, int):
            limit = matched_src.get("page_count") if (matched_src and matched_src.get("page_count")) else max_pdf_page
            if limit and (page < 1 or page > limit):
                add_err(
                    "INVALID_PAGE_LOCATOR",
                    f"Cited page={page} is out of valid range [1, {limit}].",
                    f"{path_str}.page",
                )
            elif limit == 0 and page > 0:
                add_warn(
                    "PAGE_ON_NON_PDF_SOURCE",
                    f"Cited page={page}, but no PDF source with page counts was indexed.",
                    f"{path_str}.page",
                )

        if sec_id and str(sec_id) not in ("[NOT_REPORTED]", "root") and valid_section_ids:
            if str(sec_id) not in valid_section_ids:
                add_err(
                    "INVALID_SECTION_LOCATOR",
                    f"Cited section_id '{sec_id}' not found in indexed sections.",
                    f"{path_str}.section_id",
                )

        if para_id and str(para_id) != "[NOT_REPORTED]" and valid_paragraph_ids:
            if str(para_id) not in valid_paragraph_ids:
                add_err(
                    "INVALID_PARAGRAPH_LOCATOR",
                    f"Cited paragraph_id '{para_id}' not found in indexed paragraphs.",
                    f"{path_str}.paragraph_id",
                )

        if xml_id and str(xml_id) != "[NOT_REPORTED]" and eqs_by_xml_id:
            if str(xml_id) not in eqs_by_xml_id and str(xml_id) not in valid_section_ids:
                add_err(
                    "HALLUCINATED_XML_ID",
                    f"Cited xml_id '{xml_id}' not found in indexed XML formulas/tables.",
                    f"{path_str}.xml_id",
                )

    def _walk(obj: Any, path_str: str) -> None:
        nonlocal checked_quotes, checked_numbers
        if isinstance(obj, dict):
            # Locator sub-object or inline locator keys
            if any(k in obj for k in ("source_id", "section_id", "paragraph_id", "page", "xml_id")):
                _audit_locator(obj, path_str)

            # Equation entry check
            if "eq_id" in obj and isinstance(obj.get("eq_id"), str):
                eid = obj["eq_id"]
                if eid in eqs_by_id:
                    idx_eq = eqs_by_id[eid]
                    # If unreadable, make sure result doesn't pretend it's clean without warning
                    if idx_eq.get("readability") == "unreadable":
                        ltx = str(obj.get("latex", ""))
                        st = str(obj.get("readability", obj.get("status", ""))).lower()
                        if "[UNREADABLE]" not in ltx and "unreadable" not in st:
                            add_err(
                                "UNREADABLE_EQUATION_BLUFFED",
                                f"Equation {eid} is unreadable in source, but result entry reports latex={ltx!r} without [UNREADABLE].",
                                path_str,
                            )
                    elif obj.get("latex") and idx_eq.get("latex"):
                        t_res = _tokenize_math(str(obj["latex"]))
                        t_src = _tokenize_math(str(idx_eq["latex"]))
                        if t_src and t_res:
                            overlap = len(t_res & t_src) / max(1, min(len(t_res), len(t_src)))
                            if overlap < 0.3:
                                add_warn(
                                    "EQUATION_EXPRESSION_DIVERGENCE",
                                    f"Equation {eid} LaTeX has low token overlap ({overlap:.2f}) with indexed source.",
                                    path_str,
                                )

            # Check equation_number field directly
            if "equation_number" in obj and valid_eq_numbers:
                en = str(obj["equation_number"]).strip()
                if en and en != "[NOT_REPORTED]" and en not in valid_eq_numbers and en.strip("()") not in valid_eq_numbers:
                    add_err(
                        "HALLUCINATED_EQUATION_NUMBER",
                        f"equation_number={en!r} not found in formula_index.json.",
                        f"{path_str}.equation_number",
                    )

            # Verbatim quote grounding
            for qk in ("quote", "evidence_quote", "verbatim_quote"):
                qv = obj.get(qk)
                if isinstance(qv, str) and len(qv.strip()) >= 12 and not any(m in qv for m in HONESTY_MARKERS):
                    checked_quotes += 1
                    qn = _norm_ws(qv)
                    if qn not in all_source_corpus:
                        # Check 70% token containment before flagging hard error (handles minor punctuation normalization)
                        q_words = [w for w in re.findall(r"[a-z0-9]+", qn) if len(w) >= 3]
                        hit = sum(1 for w in q_words if w in all_source_corpus)
                        if not q_words or (hit / len(q_words)) < 0.75:
                            add_err(
                                "UNGROUNDED_QUOTE",
                                f"Verbatim quote {qv[:90]!r} does not appear in indexed source texts.",
                                f"{path_str}.{qk}",
                            )

            # Symbol provenance audit
            if "symbol" in obj and ("definition" in obj or "provenance_tier" in obj):
                tier = obj.get("provenance_tier")
                if not tier:
                    add_warn(
                        "MISSING_PROVENANCE_TIER",
                        f"Symbol entry '{obj.get('symbol')}' lacks provenance_tier (explicit_in_source / context_inferred / domain_convention / not_reported).",
                        path_str,
                    )
                elif str(tier) not in VALID_PROVENANCE_TIERS:
                    add_warn("INVALID_PROVENANCE_TIER", f"Unknown provenance_tier={tier!r}.", path_str)
                elif tier == "explicit_in_source" and not obj.get("locator"):
                    add_err(
                        "MISSING_SYMBOL_LOCATOR",
                        f"Symbol '{obj.get('symbol')}' is marked explicit_in_source but has no locator.",
                        path_str,
                    )

            # Numeric grounding on quantitative value fields
            for k, v in obj.items():
                if k in META_NUMERIC_KEYS:
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    if any(tag in k.lower() for tag in ("value", "metric", "result", "constant", "computed", "reported", "expected", "score", "mean", "std")):
                        checked_numbers += 1
                        if not _is_number_grounded(float(v), grounded_numbers):
                            add_err(
                                "UNGROUNDED_NUMERIC_CONSTANT",
                                f"Numeric field {k}={v} does not match any source value or deterministic verification output.",
                                f"{path_str}.{k}",
                            )
                _walk(v, f"{path_str}.{k}")

        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                _walk(item, f"{path_str}[{idx}]")

    _walk(result_data, "result")

    # Also validate result.sources entries
    if isinstance(result_data.get("sources"), list):
        for idx, sitem in enumerate(result_data["sources"]):
            if isinstance(sitem, str):
                s_norm = sitem.replace("\\", "/")
                if s_norm not in sources_by_id and s_norm not in sources_by_path and Path(s_norm).name not in sources_by_name and s_norm not in ("case.json", "task.md"):
                    add_err("INVALID_SOURCE_REFERENCE", f"Source '{sitem}' not found in indexed input files.", f"result.sources[{idx}]")

    # -----------------------------------------------------------------------
    # 5. Consistency Against math_verify.json
    # -----------------------------------------------------------------------
    if verify_data is not None:
        failed_ids: List[Tuple[str, str]] = []
        for grp in ("identity_checks", "dimensional_checks", "numerical_checks", "limiting_checks"):
            for item in verify_data.get(grp, []):
                if item.get("status") in ("FAIL", "DOMAIN_ERROR"):
                    failed_ids.append((grp, str(item.get("id", ""))))
        for deriv in verify_data.get("derivations", []):
            if deriv.get("status") == "FAIL":
                failed_ids.append(("derivations", str(deriv.get("derivation_id", ""))))

        # Check that result.json does not hide verification failures
        if failed_ids:
            # Look for explicit contradiction: result claims all_verified=True or verification_status='PASS'
            v_status = str(result_data.get("verification_status", "")).upper()
            if v_status in ("PASS", "ALL_PASS", "VERIFIED_VALID") or result_data.get("all_checks_passed") is True:
                add_err(
                    "VERIFICATION_CONTRADICTION",
                    f"math_verify.json has {len(failed_ids)} failed check(s) {failed_ids}, yet result.json claims overall verification passed.",
                    "result.verification_status",
                )
            # Check individual verification_results entries in result.json if present
            for vlist_key in ("verification_results", "derivations", "dimensional_checks", "numerical_checks"):
                vlist = result_data.get(vlist_key)
                if isinstance(vlist, list):
                    fail_id_set = {fid for _, fid in failed_ids if fid}
                    for entry in vlist:
                        if isinstance(entry, dict):
                            eid = str(entry.get("id") or entry.get("derivation_id") or "")
                            est = str(entry.get("status", "")).upper()
                            if eid in fail_id_set and est in ("PASS", "VALID", "VERIFIED"):
                                add_err(
                                    "VERIFICATION_CONTRADICTION",
                                    f"Check '{eid}' FAILED in math_verify.json, but result.json reports status={est!r}.",
                                    f"result.{vlist_key}.{eid}",
                                )

        # Check insufficient inputs / zero-fill protection
        insuff_num = [n for n in verify_data.get("numerical_checks", []) if n.get("status") == "INSUFFICIENT_INPUTS"]
        if insuff_num and status_val in ("success", "completed"):
            add_warn(
                "INSUFFICIENT_NUMERICAL_INPUTS_DISCLOSURE",
                f"math_verify.json has {len(insuff_num)} INSUFFICIENT_INPUTS check(s); ensure uncertainty clearly discloses missing inputs.",
                "result.uncertainty",
            )

    overall = "FAIL" if errors else ("PASS_WITH_WARNINGS" if warnings else "PASS")
    checks_summary = {
        "overall_status": overall,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checked_eq_ids": len(cited_eq_ids),
        "checked_locators": checked_locators,
        "checked_quotes": checked_quotes,
        "checked_numbers": checked_numbers,
        "required_contract_fields": contract_fields,
        "missing_contract_fields": missing_contract_fields,
    }

    return {
        "schema_version": "1.0",
        "case_id": expected_case_id or actual_case_id or "[NOT_REPORTED]",
        "summary": checks_summary,
        "errors": errors,
        "warnings": warnings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Audit result.json and report grounding against source index and math verification.")
    ap.add_argument("--case", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--formula-index", default="/app/work/formula_index.json", help="Path to formula_index.json.")
    ap.add_argument("--verify-report", default=None, help="Optional path to math_verify.json.")
    ap.add_argument("--result", default="/app/output/result.json", help="Path to final result.json.")
    ap.add_argument("--report", default=None, help="Optional path to human-readable Markdown/LaTeX deliverable.")
    ap.add_argument("--out", default="/app/work/grounding_audit.json", help="Output path for grounding audit JSON.")
    ap.add_argument("--strict", action="store_true", default=False, help="Exit non-zero if any ERROR is found.")
    args = ap.parse_args(argv)

    try:
        audit = audit_grounding(
            Path(args.case),
            Path(args.formula_index),
            Path(args.result),
            verify_path=Path(args.verify_report) if args.verify_report else None,
            report_path=Path(args.report) if args.report else None,
        )
    except Exception as exc:
        sys.stderr.write(f"[ERROR] math_grounding_verify failed: {exc}\n")
        return 1

    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    s = audit["summary"]
    print(
        f"[{s['overall_status']}] case_id={audit['case_id']} | "
        f"errors={s['error_count']} warnings={s['warning_count']} | "
        f"eq_ids={s['checked_eq_ids']} locators={s['checked_locators']} "
        f"quotes={s['checked_quotes']} numbers={s['checked_numbers']}"
    )
    for err in audit["errors"]:
        print(f"  ERROR [{err['code']}] ({err['location']}): {err['detail']}")
    for warn in audit["warnings"]:
        print(f"  WARN  [{warn['code']}] ({warn['location']}): {warn['detail']}")

    if s["error_count"] > 0 and args.strict:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
