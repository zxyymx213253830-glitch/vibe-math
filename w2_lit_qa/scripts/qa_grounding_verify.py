#!/usr/bin/env python3
"""Script 3: Strict grounding, locator, verbatim-quote, numeric/symbol traceability,
abstention-honesty, conflict-disclosure, and output-contract verifier for w2_lit_qa.

Audits /app/output/result.json (and optional /app/output/qa_answers.md) against
/app/work/qa_index.json, /input/case.json, and optional /app/work/evidence_bundle.json.

Zero external dependencies (Python 3.8+ stdlib only).
Exit codes: 0 = PASS, 1 = FAIL (one or more errors, or warnings under --strict).
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


VALID_HARBOR_STATUS = {"answered", "partial", "insufficient_evidence", "input_error"}
VALID_ANSWERABILITY = {
    "directly_answered",
    "synthesized_multi_span",
    "conflicting_evidence",
    "unanswerable_not_reported",
    "unreadable_source",
}
VALID_CLAIM_KIND = {"reported", "inferred"}
VALID_EPISTEMIC_BASIS = {"empirical_result", "author_interpretation", "agent_inference"}

RE_NUM_WITH_UNIT = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)"
    r"\s*(wt%|at%|vol%|mol%|%|ppm|ppb|MPa|GPa|kPa|Pa|bar|atm|nm|um|μm|mm|cm|"
    r"mg/L|g/L|ug/L|μg/L|mmol/L|mol/L|mM|μM|m2/g|m\^2/g|m²/g|eV|keV|MeV|"
    r"min\^-1|min⁻¹|s\^-1|h\^-1|/min|/s|/h|"
    r"°C|℃|K|mW|kW|W|kJ|J|kHz|MHz|GHz|Hz|ms|sec|secs|seconds|min|minutes|hrs|hr|hours|days|"
    r"GB|MB|KB|TB|TFLOPs|GFLOPs|FLOPs|tokens/s|fps|HV|HRC|cycles?|runs?|epochs?)(?![A-Za-z0-9_^\u207b\u00b9\u00b2\u00b3/])",
    re.IGNORECASE,
)
RE_NEGATED_CLAUSE = re.compile(
    r"\[NOT_REPORTED\]|\[UNVERIFIABLE\]|\[UNREADABLE\]|未报告|未给出|未测试|未提供|没有报告|not reported|does not report|did not report|no data",
    re.IGNORECASE,
)
RE_DECIMAL_OR_SCI = re.compile(
    r"(?<![A-Za-z0-9_\-.])(\d+\.\d+(?:[eE][+-]?\d+)?|\d+[eE][+-]?\d+)(?![A-Za-z0-9_.])"
)
RE_PVAL = re.compile(r"\bp\s*([<=>≤≥])\s*(0?\.\d+(?:[eE]-?\d+)?)", re.IGNORECASE)
RE_TABLE_FIG_EQ = re.compile(
    r"\b(Table\s+\d+[A-Za-z]?|Fig(?:ure)?\.?\s*\d+[A-Za-z]?|Eq(?:uation)?\.?\s*\(\d+[A-Za-z]?\))\b",
    re.IGNORECASE,
)
RE_BRACKET_CITE = re.compile(r"\[(\d{1,3}(?:\s*[-–,]\s*\d{1,3})*)\]")
RE_MD_PAGE_REF = re.compile(r"(?:\bpage\s+\d+\b|\bp\.\s*\d+\b|第\s*\d+\s*页)", re.IGNORECASE)
RE_ARITH_DERIVED = re.compile(r"\[DERIVED\]|派生|计算得出|换算|折算|差值|相对提升", re.IGNORECASE)
RE_CONFIDENT_CLAIM_VERB = re.compile(
    r"(?:achieved|reached|demonstrated|measured|yielded|showed that|was\s+\d|is\s+\d|"
    r"达到了|测得为|结果为|提高了|降低了|显著优于|证实了)",
    re.IGNORECASE,
)


def norm_text_for_match(s: str) -> str:
    """Normalize whitespace and typographical punctuation without altering letters or numbers."""
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def quote_matches_text(quote: str, passage_text: str) -> bool:
    """Check whether quote (allowing '...' or '[...]' ellipsis splits) is verbatim in passage_text."""
    q_norm = norm_text_for_match(quote)
    p_norm = norm_text_for_match(passage_text)
    if not q_norm:
        return False
    if q_norm in p_norm or q_norm.lower() in p_norm.lower():
        return True
    # Support ellipsis-bridged quotes: every segment must appear in order
    segs = [seg.strip(" .") for seg in re.split(r"\[\.\.\.\]|\.\.\.|…", q_norm) if seg.strip(" .")]
    if len(segs) >= 2:
        p_low = p_norm.lower()
        cursor = 0
        for seg in segs:
            if len(seg) < 3:
                continue
            pos = p_low.find(seg.lower(), cursor)
            if pos < 0:
                return False
            cursor = pos + len(seg)
        return True
    return False


def _canon_num_str(s: str) -> str:
    s_clean = s.replace(",", "").strip()
    try:
        v = float(s_clean)
        if abs(v - round(v)) < 1e-12 and "e" not in s_clean.lower():
            return str(int(round(v)))
        return f"{v:.10g}"
    except ValueError:
        return s_clean.lower()


def _extract_source_numbers(text: str) -> Tuple[Set[str], List[float]]:
    """Collect normalized numeric tokens and float values appearing in cited source text."""
    norm_tokens: Set[str] = set()
    floats: List[float] = []
    for m in re.finditer(r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)", text):
        raw = m.group(1)
        norm_tokens.add(_canon_num_str(raw))
        try:
            floats.append(float(raw.replace(",", "")))
        except ValueError:
            pass
    return norm_tokens, floats


def _number_in_source(num_str: str, src_tokens: Set[str], src_floats: List[float]) -> bool:
    cn = _canon_num_str(num_str)
    if cn in src_tokens:
        return True
    try:
        val = float(num_str.replace(",", ""))
    except ValueError:
        return False
    for sf in src_floats:
        if abs(val - sf) <= max(1e-9, 1e-4 * max(abs(val), abs(sf))):
            return True
    return False


def _strip_locators_and_ids(text: str) -> str:
    """Mask benign structural IDs (Q1, P01, S2.1, Table 2, Fig. 1, Eq. (1), years) before decimal scanning."""
    masked = re.sub(r"\b(?:Q|P|S|T|F|C|REF)\d+(?:[.\-]\d+)*\b", " ", text, flags=re.IGNORECASE)
    masked = re.sub(r"\b(?:Section|Sec\.?|Table|Tab\.?|Figure|Fig\.?|Equation|Eq\.?|Version|v)\s*\(?\d+(?:\.\d+)*\)?", " ", masked, flags=re.IGNORECASE)
    masked = re.sub(r"\bp\d+_b\d+\b", " ", masked, flags=re.IGNORECASE)
    return masked


def _check_numeric_and_symbol_traceability(
    text: str,
    cited_text: str,
    is_derived_allowed: bool,
    context_label: str,
    question_numbers: Optional[Set[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Verify numbers+units, decimals, p-values, table/fig/eq refs, and bracket citations trace to cited_text."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    if not text or not cited_text:
        return errors, warnings

    src_tokens, src_floats = _extract_source_numbers(cited_text)
    cited_low = cited_text.lower()
    has_derived_tag = bool(RE_ARITH_DERIVED.search(text))
    allow_derived = is_derived_allowed and has_derived_tag
    q_nums = question_numbers or set()

    def _is_negated_question_echo(full_txt: str, start_pos: int, end_pos: int, num_s: str) -> bool:
        if _canon_num_str(num_s) not in q_nums:
            return False
        # Inspect sentence/clause containing this number
        lo = max(full_txt.rfind("。", 0, start_pos), full_txt.rfind(".", 0, start_pos), full_txt.rfind("；", 0, start_pos), full_txt.rfind(";", 0, start_pos))
        hi_cands = [x for x in (full_txt.find("。", end_pos), full_txt.find(".", end_pos), full_txt.find("；", end_pos), full_txt.find(";", end_pos)) if x != -1]
        hi = min(hi_cands) if hi_cands else len(full_txt)
        clause = full_txt[lo + 1 : hi]
        return bool(RE_NEGATED_CLAUSE.search(clause))

    # 1) Numbers with explicit units / percentages
    for m in RE_NUM_WITH_UNIT.finditer(text):
        num_s = m.group(1)
        unit_s = m.group(2)
        if not _number_in_source(num_s, src_tokens, src_floats):
            if allow_derived or _is_negated_question_echo(text, m.start(), m.end(), num_s):
                continue
            errors.append(
                {
                    "code": "untraced_metric_number",
                    "location": context_label,
                    "detail": f"Reported quantitative value '{num_s} {unit_s}' not found in cited evidence passage(s).",
                }
            )

    # 2) Standalone decimals / scientific notation (e.g., 0.873, 1.4e-3)
    masked = _strip_locators_and_ids(text)
    for m in RE_DECIMAL_OR_SCI.finditer(masked):
        num_s = m.group(1)
        if not _number_in_source(num_s, src_tokens, src_floats):
            if allow_derived or _is_negated_question_echo(masked, m.start(), m.end(), num_s):
                continue
            errors.append(
                {
                    "code": "untraced_decimal_number",
                    "location": context_label,
                    "detail": f"Reported decimal/scientific number '{num_s}' not found in cited evidence passage(s).",
                }
            )

    # 3) p-values
    for m in RE_PVAL.finditer(text):
        p_num = m.group(2)
        if not _number_in_source(p_num, src_tokens, src_floats) and m.group(0).lower() not in cited_low:
            errors.append(
                {
                    "code": "untraced_p_value",
                    "location": context_label,
                    "detail": f"Reported statistical threshold '{m.group(0)}' not found in cited evidence passage(s).",
                }
            )

    # 4) Bracketed literature citations like [12] (ignore honesty markers which are alphabetic)
    for m in RE_BRACKET_CITE.finditer(text):
        cite_str = m.group(0)
        if cite_str not in cited_text:
            warnings.append(
                {
                    "code": "untraced_bracket_citation",
                    "location": context_label,
                    "detail": f"Literature citation '{cite_str}' does not appear verbatim in cited passage(s).",
                }
            )

    return errors, warnings


def _extract_required_contract_fields(case_meta: Dict[str, Any], case_raw: Optional[Dict[str, Any]]) -> List[str]:
    oc = None
    if isinstance(case_raw, dict) and case_raw.get("output_contract") is not None:
        oc = case_raw["output_contract"]
    elif case_meta.get("output_contract") is not None:
        oc = case_meta["output_contract"]

    req: List[str] = []
    if isinstance(oc, list):
        req = [str(x) for x in oc]
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            req = [str(x) for x in oc["required_fields"]]
        elif isinstance(oc.get("fields"), list):
            req = [str(x) for x in oc["fields"]]
        elif isinstance(oc.get("required"), list):
            req = [str(x) for x in oc["required"]]
    return req


def verify_deliverable(
    index_data: Dict[str, Any],
    result_data: Dict[str, Any],
    case_raw: Optional[Dict[str, Any]] = None,
    evidence_data: Optional[Dict[str, Any]] = None,
    report_text: Optional[str] = None,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    case_meta = index_data.get("case_meta") or {}
    passages = index_data.get("passages") or []
    sources = index_data.get("sources") or []
    any_pdf_source = any(bool(s.get("source_is_pdf")) for s in sources) or any(bool(p.get("source_is_pdf")) for p in passages)

    pid_map: Dict[str, Dict[str, Any]] = {p["paragraph_id"]: p for p in passages}
    # Also support source_id::paragraph_id composite lookup
    uid_map: Dict[str, Dict[str, Any]] = {p["uid"]: p for p in passages}

    # 1) Checkpoint guard & top-level identifiers
    if result_data.get("status") == "checkpoint_stage2_retrieval":
        errors.append(
            {
                "code": "unreplaced_stage2_checkpoint",
                "location": "result.status",
                "detail": "result.json still holds the Stage-2 retrieval checkpoint instead of final grounded answers.",
            }
        )

    expected_case_id = str((case_raw or {}).get("case_id") or case_meta.get("case_id") or "")
    expected_paper_id = str(
        (case_raw or {}).get("paper_id")
        or ((case_raw or {}).get("paper") or {}).get("paper_id")
        or case_meta.get("paper_id")
        or ""
    )
    expected_mat_ver = str((case_raw or {}).get("material_version") or case_meta.get("material_version") or "")

    if expected_case_id and str(result_data.get("case_id") or "") != expected_case_id:
        errors.append(
            {
                "code": "case_id_mismatch",
                "location": "result.case_id",
                "detail": f"Expected verbatim case_id='{expected_case_id}', got '{result_data.get('case_id')}'.",
            }
        )
    if expected_paper_id and str(result_data.get("paper_id") or "") != expected_paper_id:
        errors.append(
            {
                "code": "paper_id_mismatch",
                "location": "result.paper_id",
                "detail": f"Expected verbatim paper_id='{expected_paper_id}', got '{result_data.get('paper_id')}'.",
            }
        )
    if expected_mat_ver and str(result_data.get("material_version") or "") != expected_mat_ver:
        errors.append(
            {
                "code": "material_version_mismatch",
                "location": "result.material_version",
                "detail": f"Expected verbatim material_version='{expected_mat_ver}', got '{result_data.get('material_version')}'.",
            }
        )

    # 2) output_contract required fields
    req_contract_fields = _extract_required_contract_fields(case_meta, case_raw)
    for rk in req_contract_fields:
        if rk not in result_data or result_data[rk] is None:
            errors.append(
                {
                    "code": "missing_output_contract_field",
                    "location": f"result.{rk}",
                    "detail": f"Required output_contract field '{rk}' is missing or null in result.json.",
                }
            )

    # Core Harbor required structure
    for core_key in ("case_id", "paper_id", "answers", "coverage"):
        if core_key not in result_data:
            errors.append(
                {
                    "code": "missing_required_schema_key",
                    "location": f"result.{core_key}",
                    "detail": f"Core schema field '{core_key}' is missing in result.json.",
                }
            )

    # Coverage check
    cov = result_data.get("coverage")
    if isinstance(cov, dict):
        if not isinstance(cov.get("read_sections"), list):
            errors.append({"code": "invalid_coverage", "location": "result.coverage.read_sections", "detail": "coverage.read_sections must be a list."})
        if not isinstance(cov.get("unread_sections"), list):
            errors.append({"code": "invalid_coverage", "location": "result.coverage.unread_sections", "detail": "coverage.unread_sections must be a list."})
    else:
        errors.append({"code": "invalid_coverage", "location": "result.coverage", "detail": "coverage must be an object."})

    # Evidence bundle lookup by question_id for conflict & unanswerable cross-checks
    ev_by_qid: Dict[str, Dict[str, Any]] = {}
    if isinstance(evidence_data, dict):
        for qb in evidence_data.get("questions") or []:
            ev_by_qid[str(qb.get("question_id"))] = qb

    # 3) Expected question coverage
    expected_qs = case_meta.get("questions") or []
    expected_qids = [str(q["question_id"]) for q in expected_qs]
    expected_qtext_by_id = {str(q["question_id"]): str(q.get("text") or "") for q in expected_qs}
    answers = result_data.get("answers")
    if not isinstance(answers, list):
        errors.append({"code": "invalid_answers_type", "location": "result.answers", "detail": "answers must be a list."})
        answers = []

    seen_qids: Set[str] = set()
    all_cited_pids: Set[str] = set()
    all_markers_used: Set[str] = set()
    stats = {
        "questions_checked": 0,
        "claims_checked": 0,
        "evidence_items_checked": 0,
        "quotes_verified": 0,
        "conflicts_verified": 0,
        "abstentions_verified": 0,
    }

    for a_idx, ans in enumerate(answers):
        if not isinstance(ans, dict):
            errors.append({"code": "invalid_answer_item", "location": f"answers[{a_idx}]", "detail": "Answer entry must be an object."})
            continue
        qid = str(ans.get("question_id") or f"answers[{a_idx}]")
        seen_qids.add(qid)
        stats["questions_checked"] += 1

        status = ans.get("status")
        if status not in VALID_HARBOR_STATUS:
            errors.append(
                {
                    "code": "invalid_harbor_status",
                    "location": f"{qid}.status",
                    "detail": f"Invalid status '{status}'. Must be one of {sorted(VALID_HARBOR_STATUS)}.",
                }
            )

        answerability = ans.get("answerability")
        if answerability is not None and answerability not in VALID_ANSWERABILITY:
            errors.append(
                {
                    "code": "invalid_answerability",
                    "location": f"{qid}.answerability",
                    "detail": f"Invalid answerability '{answerability}'. Must be one of {sorted(VALID_ANSWERABILITY)}.",
                }
            )

        ans_text = str(ans.get("answer") or "").strip()
        if not ans_text:
            errors.append({"code": "empty_answer", "location": f"{qid}.answer", "detail": "Answer text cannot be empty."})

        for mk in ("[NOT_REPORTED]", "[UNVERIFIABLE]", "[UNREADABLE]", "[CONFLICT_IN_SOURCE]", "[DERIVED]"):
            if mk in ans_text:
                all_markers_used.add(mk)

        if "conditions" not in ans or not isinstance(ans.get("conditions"), list):
            errors.append({"code": "missing_conditions_list", "location": f"{qid}.conditions", "detail": "conditions must be a list."})

        unanswered = ans.get("unanswered_parts")
        if not isinstance(unanswered, list):
            errors.append({"code": "missing_unanswered_parts_list", "location": f"{qid}.unanswered_parts", "detail": "unanswered_parts must be a list."})
            unanswered = []

        if status in ("partial", "insufficient_evidence") and len(unanswered) == 0:
            errors.append(
                {
                    "code": "missing_unanswered_parts_detail",
                    "location": f"{qid}.unanswered_parts",
                    "detail": f"Status is '{status}' but unanswered_parts is empty; must explicitly list missing parts and reasons.",
                }
            )

        # 4) Claims & evidence grounding
        claims = ans.get("claims")
        if not isinstance(claims, list):
            errors.append({"code": "missing_claims_list", "location": f"{qid}.claims", "detail": "claims must be a list."})
            claims = []

        if status in ("answered", "partial") and len(claims) == 0:
            errors.append(
                {
                    "code": "missing_claims_for_answered_question",
                    "location": f"{qid}.claims",
                    "detail": f"Question marked '{status}' has zero supporting claims.",
                }
            )

        q_cited_texts: List[str] = []
        q_cited_pids: Set[str] = set()

        for c_idx, cl in enumerate(claims):
            if not isinstance(cl, dict):
                errors.append({"code": "invalid_claim_item", "location": f"{qid}.claims[{c_idx}]", "detail": "Claim must be an object."})
                continue
            stats["claims_checked"] += 1
            cid = str(cl.get("claim_id") or f"{qid}-C{c_idx + 1}")
            ctext = str(cl.get("text") or "").strip()
            ckind = cl.get("kind")
            ebasis = cl.get("epistemic_basis")

            if not ctext:
                errors.append({"code": "empty_claim_text", "location": f"{qid}.{cid}", "detail": "Claim text is empty."})
            if ckind not in VALID_CLAIM_KIND:
                errors.append(
                    {
                        "code": "invalid_claim_kind",
                        "location": f"{qid}.{cid}.kind",
                        "detail": f"Invalid claim kind '{ckind}'. Must be 'reported' or 'inferred'.",
                    }
                )
            if ebasis is not None and ebasis not in VALID_EPISTEMIC_BASIS:
                warnings.append(
                    {
                        "code": "nonstandard_epistemic_basis",
                        "location": f"{qid}.{cid}.epistemic_basis",
                        "detail": f"epistemic_basis '{ebasis}' not in {sorted(VALID_EPISTEMIC_BASIS)}.",
                    }
                )

            evs = cl.get("evidence")
            if not isinstance(evs, list) or len(evs) == 0:
                # Allow empty evidence only for pure abstention/input_error meta-claims
                if status in ("answered", "partial"):
                    errors.append(
                        {
                            "code": "claim_missing_evidence",
                            "location": f"{qid}.{cid}.evidence",
                            "detail": "Claim has no evidence locators.",
                        }
                    )
                continue

            claim_cited_texts: List[str] = []
            for e_idx, ev in enumerate(evs):
                if not isinstance(ev, dict):
                    errors.append({"code": "invalid_evidence_item", "location": f"{qid}.{cid}.evidence[{e_idx}]", "detail": "Evidence must be an object."})
                    continue
                stats["evidence_items_checked"] += 1
                eloc = f"{qid}.{cid}.evidence[{e_idx}]"
                pid = str(ev.get("paragraph_id") or "").strip()
                sid_ev = str(ev.get("source_id") or ev.get("paper_id") or "").strip()

                passage = None
                if sid_ev and f"{sid_ev}::{pid}" in uid_map:
                    passage = uid_map[f"{sid_ev}::{pid}"]
                elif pid in pid_map:
                    passage = pid_map[pid]

                if passage is None:
                    errors.append(
                        {
                            "code": "invalid_paragraph_locator",
                            "location": eloc,
                            "detail": f"paragraph_id '{pid}' does not exist in qa_index.json.",
                        }
                    )
                    continue

                all_cited_pids.add(pid)
                q_cited_pids.add(pid)
                claim_cited_texts.append(passage["text"])
                q_cited_texts.append(passage["text"])

                # Verify source/paper ID if provided
                if sid_ev and sid_ev not in (passage["source_id"], expected_paper_id):
                    errors.append(
                        {
                            "code": "source_id_mismatch",
                            "location": eloc,
                            "detail": f"Evidence source/paper_id '{sid_ev}' does not match indexed source '{passage['source_id']}'.",
                        }
                    )

                # Verify section_id if provided
                if ev.get("section_id") and str(ev["section_id"]).lower() != str(passage["section_id"]).lower():
                    errors.append(
                        {
                            "code": "section_id_mismatch",
                            "location": eloc,
                            "detail": f"Evidence section_id '{ev['section_id']}' mismatches indexed section_id '{passage['section_id']}' for {pid}.",
                        }
                    )

                # Verify page locator rule (NEVER fabricate PDF page on non-PDF!)
                has_idx_page = "page" in passage and passage["page"] is not None
                ev_page = ev.get("page")
                if ev_page is not None:
                    if not has_idx_page:
                        errors.append(
                            {
                                "code": "fabricated_pdf_page_on_non_pdf",
                                "location": eloc,
                                "detail": f"Evidence fabricates page={ev_page} for non-PDF passage '{pid}' (source_type={passage['source_type']}).",
                            }
                        )
                    elif str(ev_page) != str(passage["page"]):
                        errors.append(
                            {
                                "code": "wrong_pdf_page_locator",
                                "location": eloc,
                                "detail": f"Evidence page={ev_page} does not match indexed PDF page={passage['page']} for '{pid}'.",
                            }
                        )
                elif passage.get("source_is_pdf") and has_idx_page:
                    warnings.append(
                        {
                            "code": "missing_pdf_page_locator",
                            "location": eloc,
                            "detail": f"PDF passage '{pid}' should include exact page={passage['page']}.",
                        }
                    )

                # Verify table_id / figure_id if provided
                if ev.get("table_id"):
                    tid = str(ev["table_id"]).lower()
                    if (passage.get("table_id") or "").lower() != tid and tid not in passage["text"].lower():
                        errors.append(
                            {
                                "code": "table_id_mismatch",
                                "location": eloc,
                                "detail": f"Evidence table_id '{ev['table_id']}' not present on passage '{pid}'.",
                            }
                        )
                if ev.get("figure_id"):
                    fid = str(ev["figure_id"]).lower()
                    if (passage.get("figure_id") or "").lower() != fid and fid not in passage["text"].lower():
                        errors.append(
                            {
                                "code": "figure_id_mismatch",
                                "location": eloc,
                                "detail": f"Evidence figure_id '{ev['figure_id']}' not present on passage '{pid}'.",
                            }
                        )

                # Forbid citing unreadable span as positive empirical evidence
                if not passage.get("readable", True) and status == "answered" and "[UNREADABLE]" not in ans_text and "[UNREADABLE]" not in ctext:
                    errors.append(
                        {
                            "code": "citing_unreadable_span_as_fact",
                            "location": eloc,
                            "detail": f"Passage '{pid}' is flagged unreadable ({passage.get('quality_flags')}) and cannot support an unhedged answered claim.",
                        }
                    )

                # Verbatim quote verification
                quote = str(ev.get("quote") or "").strip()
                if not quote:
                    errors.append({"code": "missing_verbatim_quote", "location": eloc, "detail": "Evidence item missing verbatim quote."})
                elif not quote_matches_text(quote, passage["text"]):
                    # Provide repair hint if quote actually belongs to a different paragraph
                    other_match = next(
                        (op["paragraph_id"] for op in passages if quote_matches_text(quote, op["text"])),
                        None,
                    )
                    hint = f" (Quote actually matches {other_match})" if other_match else ""
                    errors.append(
                        {
                            "code": "hallucinated_or_mismatched_quote",
                            "location": eloc,
                            "detail": f"Quote '{quote[:90]}' not found verbatim in passage '{pid}'.{hint}",
                        }
                    )
                else:
                    stats["quotes_verified"] += 1

            # Numeric & symbol traceability per claim
            q_txt_for_nums = str(ans.get("question") or expected_qtext_by_id.get(qid) or "")
            q_num_tokens, _ = _extract_source_numbers(q_txt_for_nums)
            if claim_cited_texts:
                c_errs, c_warns = _check_numeric_and_symbol_traceability(
                    ctext,
                    "\n".join(claim_cited_texts),
                    is_derived_allowed=(ckind == "inferred"),
                    context_label=f"{qid}.{cid}",
                    question_numbers=q_num_tokens,
                )
                errors.extend(c_errs)
                warnings.extend(c_warns)

        # Numeric traceability across the full answer text against all cited passages of this question
        if status in ("answered", "partial") and q_cited_texts:
            q_txt_for_nums = str(ans.get("question") or expected_qtext_by_id.get(qid) or "")
            q_num_tokens, _ = _extract_source_numbers(q_txt_for_nums)
            a_errs, a_warns = _check_numeric_and_symbol_traceability(
                ans_text,
                "\n".join(q_cited_texts),
                is_derived_allowed=True,
                context_label=f"{qid}.answer",
                question_numbers=q_num_tokens,
            )
            errors.extend(a_errs)
            warnings.extend(a_warns)

        # 5) Abstention honesty checks
        is_unanswerable = (status == "insufficient_evidence") or (answerability == "unanswerable_not_reported")
        is_unreadable = (status == "input_error") or (answerability == "unreadable_source")

        if is_unanswerable:
            stats["abstentions_verified"] += 1
            if "[NOT_REPORTED]" not in ans_text and "[UNVERIFIABLE]" not in ans_text:
                errors.append(
                    {
                        "code": "missing_abstention_marker",
                        "location": f"{qid}.answer",
                        "detail": "Unanswerable / insufficient_evidence answer must explicitly include [NOT_REPORTED] or [UNVERIFIABLE].",
                    }
                )
            # Flag confident unsupported metrics in an unanswerable answer (outside quoted boundary context)
            if not q_cited_texts and RE_NUM_WITH_UNIT.search(ans_text) and RE_CONFIDENT_CLAIM_VERB.search(ans_text):
                errors.append(
                    {
                        "code": "confident_claim_on_unanswerable",
                        "location": f"{qid}.answer",
                        "detail": "Answer marked unanswerable/insufficient_evidence still asserts uncited quantitative findings.",
                    }
                )

        if is_unreadable:
            stats["abstentions_verified"] += 1
            if "[UNREADABLE]" not in ans_text and status != "input_error":
                errors.append(
                    {
                        "code": "missing_unreadable_marker",
                        "location": f"{qid}.answer",
                        "detail": "Unreadable-source answer must include [UNREADABLE].",
                    }
                )

        # Cross-check against evidence_bundle.json for unanswerable trap (claiming 'answered' when full-doc scan found 0 hits!)
        qb = ev_by_qid.get(qid)
        if qb:
            if qb.get("suggested_answerability") == "unanswerable_not_reported" and status == "answered":
                has_abstain_mk = ("[NOT_REPORTED]" in ans_text) or ("[UNVERIFIABLE]" in ans_text)
                if not has_abstain_mk:
                    # Check whether any missing concepts actually appear in the cited passages
                    missing_terms = []
                    for sq in qb.get("sub_questions") or []:
                        for mc in (sq.get("support", {}).get("negative_search_receipt", {}).get("missing_concepts") or []):
                            missing_terms.extend(mc.get("searched_terms") or [])
                    joined_cited = "\n".join(q_cited_texts).lower()
                    if missing_terms and not any(t.lower() in joined_cited for t in missing_terms):
                        errors.append(
                            {
                                "code": "unsubstantiated_answer_to_unanswerable_question",
                                "location": f"{qid}",
                                "detail": (
                                    f"Full-document scan found 0 hits for requested concept terms {missing_terms[:5]}, "
                                    f"yet answer claims status='answered' without [NOT_REPORTED]/[UNVERIFIABLE] abstention."
                                ),
                            }
                        )

            # Check multi-subquestion coverage warning if evidence bundle found partial abstention trigger
            if qb.get("suggested_harbor_status") == "partial" and status == "answered" and "[NOT_REPORTED]" not in ans_text and "[UNVERIFIABLE]" not in ans_text:
                missing_sub_terms = []
                for sq in qb.get("sub_questions") or []:
                    if sq.get("support", {}).get("abstention_trigger"):
                        for mc in (sq.get("support", {}).get("negative_search_receipt", {}).get("missing_concepts") or []):
                            missing_sub_terms.extend(mc.get("searched_terms") or [])
                joined_cited = "\n".join(q_cited_texts).lower()
                if missing_sub_terms and not any(t.lower() in joined_cited for t in missing_sub_terms):
                    errors.append(
                        {
                            "code": "missed_partial_subquestion_abstention",
                            "location": f"{qid}",
                            "detail": (
                                f"Sub-question concept terms {missing_sub_terms[:5]} had 0 document hits, "
                                f"yet status='answered' omits [NOT_REPORTED]/unanswered_parts disclosure."
                            ),
                        }
                    )

            # Conflict disclosure cross-check
            c_alerts = qb.get("conflict_alerts") or []
            if c_alerts and "[CONFLICT_IN_SOURCE]" not in ans_text and not ans.get("conflicts"):
                # Warn if both conflicting passages are in cited evidence yet conflict wasn't disclosed
                for ca in c_alerts:
                    if ca.get("passage_a") in q_cited_pids and ca.get("passage_b") in q_cited_pids:
                        warnings.append(
                            {
                                "code": "undisclosed_source_conflict",
                                "location": f"{qid}",
                                "detail": (
                                    f"Both potentially conflicting passages ({ca['passage_a']}: {ca.get('value_a')} vs "
                                    f"{ca['passage_b']}: {ca.get('value_b')}) were cited without [CONFLICT_IN_SOURCE] disclosure."
                                ),
                            }
                        )

        # 6) Explicit conflict validation
        conflicts_list = ans.get("conflicts") or []
        if answerability == "conflicting_evidence" or conflicts_list:
            stats["conflicts_verified"] += 1
            if "[CONFLICT_IN_SOURCE]" not in ans_text:
                errors.append(
                    {
                        "code": "missing_conflict_marker",
                        "location": f"{qid}.answer",
                        "detail": "Question reports conflicting evidence but answer text omits [CONFLICT_IN_SOURCE].",
                    }
                )
            if len(q_cited_pids) < 2 and len(conflicts_list) == 0:
                errors.append(
                    {
                        "code": "conflict_requires_two_locators",
                        "location": f"{qid}.claims",
                        "detail": "Conflicting evidence must cite at least two distinct source paragraph_ids.",
                    }
                )
            for cf_idx, cf in enumerate(conflicts_list):
                if not isinstance(cf, dict):
                    continue
                for side in ("source_a", "source_b", "evidence_a", "evidence_b"):
                    ev_side = cf.get(side)
                    if isinstance(ev_side, dict):
                        spid = str(ev_side.get("paragraph_id") or "")
                        squote = str(ev_side.get("quote") or "")
                        if spid and spid not in pid_map:
                            errors.append(
                                {
                                    "code": "invalid_conflict_locator",
                                    "location": f"{qid}.conflicts[{cf_idx}].{side}",
                                    "detail": f"Conflict locator paragraph_id '{spid}' not found in qa_index.json.",
                                }
                            )
                        elif spid and squote and not quote_matches_text(squote, pid_map[spid]["text"]):
                            errors.append(
                                {
                                    "code": "hallucinated_conflict_quote",
                                    "location": f"{qid}.conflicts[{cf_idx}].{side}",
                                    "detail": f"Conflict quote not found verbatim in '{spid}'.",
                                }
                            )

    # Check missing expected questions
    for eqid in expected_qids:
        if eqid not in seen_qids:
            errors.append(
                {
                    "code": "missing_question",
                    "location": f"result.answers",
                    "detail": f"Expected question_id '{eqid}' from input is missing in result.json['answers'].",
                }
            )

    # 7) Optional Markdown report synchronization check
    if report_text is not None:
        if expected_case_id and expected_case_id not in report_text:
            warnings.append({"code": "report_missing_case_id", "location": "qa_answers.md", "detail": f"case_id '{expected_case_id}' not found in qa_answers.md."})
        for eqid in expected_qids:
            if eqid not in report_text:
                errors.append({"code": "report_missing_question", "location": "qa_answers.md", "detail": f"question_id '{eqid}' missing in qa_answers.md."})
        for pid in sorted(all_cited_pids):
            if pid not in report_text:
                warnings.append({"code": "report_missing_locator", "location": "qa_answers.md", "detail": f"Cited paragraph_id '{pid}' not mentioned in qa_answers.md."})
        if not any_pdf_source and RE_MD_PAGE_REF.search(report_text):
            errors.append(
                {
                    "code": "fabricated_pdf_page_in_markdown_report",
                    "location": "qa_answers.md",
                    "detail": "qa_answers.md mentions PDF page number(s) even though no indexed source is a PDF.",
                }
            )

    verdict = "PASS" if not errors else "FAIL"
    return {
        "schema_version": "1.0.0",
        "verdict": verdict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "stats": stats,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify QA deliverable grounding, locators, numbers, abstentions, and output_contract.")
    ap.add_argument("--index", default="/app/work/qa_index.json", help="Path to qa_index.json from Script 1")
    ap.add_argument("--result", default="/app/output/result.json", help="Path to drafted result.json")
    ap.add_argument("--report", default=None, help="Optional path to qa_answers.md for sync verification")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json for verbatim contract verification")
    ap.add_argument("--evidence", default=None, help="Optional path to evidence_bundle.json from Script 2")
    ap.add_argument("--out", default="/app/work/verify_report.json", help="Output path for verification audit report JSON")
    ap.add_argument("--strict", action="store_true", help="Fail (exit 1) on warnings as well as errors")
    args = ap.parse_args()

    idx_path = Path(args.index)
    res_path = Path(args.result)
    if not idx_path.is_file():
        print(f"[VERIFY_FAIL] Index file not found: {idx_path}", file=sys.stderr)
        return 1
    if not res_path.is_file():
        print(f"[VERIFY_FAIL] Result JSON not found: {res_path}", file=sys.stderr)
        return 1

    index_data = json.loads(idx_path.read_text(encoding="utf-8"))
    try:
        result_data = json.loads(res_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[VERIFY_FAIL] Invalid JSON in {res_path}: {e}", file=sys.stderr)
        return 1

    case_raw = None
    case_path = Path(args.case_json) if args.case_json else Path("/input/case.json")
    if case_path.is_file():
        try:
            case_raw = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception:
            case_raw = None

    evidence_data = None
    if args.evidence and Path(args.evidence).is_file():
        evidence_data = json.loads(Path(args.evidence).read_text(encoding="utf-8"))

    report_text = None
    if args.report:
        rp = Path(args.report)
        if not rp.is_file():
            print(f"[VERIFY_FAIL] Explicitly specified --report not found: {rp}", file=sys.stderr)
            return 1
        report_text = rp.read_text(encoding="utf-8", errors="replace")

    audit = verify_deliverable(index_data, result_data, case_raw, evidence_data, report_text)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    passed = (audit["error_count"] == 0) and (not args.strict or audit["warning_count"] == 0)
    tag = "VERIFY_PASS" if passed else "VERIFY_FAIL"
    print(
        f"[{tag}] errors={audit['error_count']} warnings={audit['warning_count']} "
        f"questions={audit['stats']['questions_checked']} quotes_verified={audit['stats']['quotes_verified']} "
        f"abstentions={audit['stats']['abstentions_verified']} out={out_path}"
    )
    for err in audit["errors"]:
        print(f"  ERROR [{err['code']}] {err['location']}: {err['detail']}")
    for wrn in audit["warnings"]:
        print(f"  WARN  [{wrn['code']}] {wrn['location']}: {wrn['detail']}")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
