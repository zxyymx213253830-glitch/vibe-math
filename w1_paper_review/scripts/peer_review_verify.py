#!/usr/bin/env python3
"""Independent grounding, calibration, and output-contract verifier for peer review outputs.

Audits /app/output/result.json (and optional /app/output/review_report.md) against:
  - /app/work/paper_index.json (ground-truth indexed manuscript text, locators, tables, numbers)
  - /app/work/consistency_audit.json (deterministic findings and parse-health diagnostics)
  - /input/case.json (verbatim case_id and output_contract schema requirements)

Catches hallucinated quotes, wrong page/section/paragraph locators, ungrounded manuscript
numbers, missing actionable revision guidance, severity-to-decision miscalibration, hidden
parse limitations, and output_contract violations.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


VERIFY_VERSION = "1.0.0"

VALID_SEVERITIES = {"critical", "major", "minor", "advisory"}
VALID_ISSUE_TYPES = {
    "factual_error",
    "insufficient_evidence",
    "method_flaw",
    "incomplete_reporting",
    "logic_gap",
    "norm_compliance",
    "advisory_suggestion",
}
VALID_STATUSES = {"completed", "partial", "blocked"}

HONESTY_TAGS = (
    "[NOT_REPORTED]",
    "[MISSING_IN_SOURCE]",
    "[UNREADABLE]",
    "[NEEDS_REVIEW]",
    "[UNVERIFIED]",
    "[CITATION_SOURCE_UNAVAILABLE]",
)

STANDARD_THRESHOLDS = {"0.05", "0.01", "0.001", "0.0001", "95", "99", "90", "100", "0", "1", "0.0", "1.0", "0.95", "0.99"}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_lf(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def normalize_text(s: str) -> str:
    """Normalize punctuation, unicode dashes/quotes, and whitespace for robust substring matching."""
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    s = re.sub(r"-\s+\n\s*", "", s)  # undo PDF line-break hyphenation
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def strip_quote_wrappers(q: str) -> str:
    q = q.strip()
    q = re.sub(r'^["\'`“”‘’]+|["\'`“”‘’]+$', "", q).strip()
    q = re.sub(r"^(?:\.\.\.|…)\s*|\s*(?:\.\.\.|…)$", "", q).strip()
    return q


def fuzzy_token_match(needle_norm: str, haystack_norm: str) -> bool:
    """Allow exact normalized substring or >=85% contiguous token overlap for long quotes."""
    if not needle_norm:
        return False
    if needle_norm in haystack_norm:
        return True
    # Try stripping non-alphanumeric punctuation except decimal dots
    n_clean = re.sub(r"[^\w.%+\- ]+", " ", needle_norm)
    n_clean = re.sub(r"\s+", " ", n_clean).strip()
    h_clean = re.sub(r"[^\w.%+\- ]+", " ", haystack_norm)
    h_clean = re.sub(r"\s+", " ", h_clean).strip()
    if n_clean and n_clean in h_clean:
        return True
    n_toks = n_clean.split()
    if len(n_toks) >= 6:
        # Check if 85% of quote tokens appear in order within a localized window of haystack
        h_toks = h_clean.split()
        anchor = n_toks[0]
        win_len = int(len(n_toks) * 1.35) + 3
        for idx, tok in enumerate(h_toks):
            if tok == anchor:
                window_set = set(h_toks[idx: idx + win_len])
                hits = sum(1 for t in n_toks if t in window_set)
                if hits / len(n_toks) >= 0.85:
                    return True
    return False


def extract_required_contract_fields(case_obj: Dict[str, Any]) -> List[str]:
    oc = case_obj.get("output_contract")
    req: List[str] = []
    if isinstance(oc, dict):
        if isinstance(oc.get("required"), list):
            req = [str(x) for x in oc["required"]]
        elif isinstance(oc.get("required_fields"), list):
            req = [str(x) for x in oc["required_fields"]]
        elif isinstance(oc.get("properties"), dict):
            req = list(oc["properties"].keys())
        elif isinstance(oc.get("fields"), dict):
            req = list(oc["fields"].keys())
        elif isinstance(oc.get("fields"), list):
            req = [str(x.get("name") if isinstance(x, dict) else x) for x in oc["fields"]]
        else:
            req = [str(k) for k in oc.keys() if k not in ("description", "version", "notes")]
    elif isinstance(oc, list):
        req = [str(x.get("name") if isinstance(x, dict) else x) for x in oc]
    if "case_id" not in req:
        req.insert(0, "case_id")
    return req


def locate_findings(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    for key in ("findings", "issues", "defects", "review_items", "review_comments", "verified_defects"):
        val = result.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    rr = result.get("review_report")
    if isinstance(rr, dict):
        for key in ("findings", "issues", "defects", "review_items"):
            val = rr.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def build_corpus_maps(index: Dict[str, Any]) -> Dict[str, Any]:
    """Precompute fast lookup tables from paper_index.json for locator, quote, and number grounding."""
    sources_by_id = {s["source_id"]: s for s in index.get("sources", [])}
    sections_by_id = {s["section_id"]: s for s in index.get("sections", [])}
    section_roles = {s["canonical_role"] for s in index.get("sections", [])}
    paras_by_id = {p["paragraph_id"]: p for p in index.get("paragraphs", [])}

    text_by_page: Dict[Tuple[str, int], List[str]] = {}
    text_by_role: Dict[str, List[str]] = {}
    all_chunks: List[Tuple[str, str]] = []  # (locator, normalized_text)

    for p in index.get("paragraphs", []):
        norm = normalize_text(p["text"])
        all_chunks.append((p["locator"], norm))
        text_by_page.setdefault((p["source_id"], int(p["page"])), []).append(norm)
        text_by_role.setdefault(p["section_role"], []).append(norm)

    # Also include formatted table captions and rows in corpus
    for t in index.get("visuals_and_tables", {}).get("defined_tables", []):
        t_src = t.get("source_id", "S01")
        t_page = int(t.get("page", 1))
        t_role = t.get("section_role") or "experiments_results"
        t_loc = t.get("locator", t["table_id"])
        t_parts = [t.get("caption", ""), " ".join(t.get("headers", []))]
        for r in t.get("rows_sample", []):
            t_parts.append(" ".join(str(c) for c in r))
        t_norm = normalize_text(" ".join(t_parts))
        all_chunks.append((t_loc, t_norm))
        text_by_page.setdefault((t_src, t_page), []).append(t_norm)
        text_by_role.setdefault(t_role, []).append(t_norm)
        for cell in t.get("numeric_cells", []):
            lbl = t.get("label_num") or t["table_id"]
            synth_forms = [
                normalize_text(f"Table {lbl} ({cell.get('row', '')} / {cell.get('col', '')}): {cell.get('cell', '')}"),
                normalize_text(f"{cell.get('row', '')} | {cell.get('col', '')} = {cell.get('cell', '')}"),
            ]
            for synth in synth_forms:
                all_chunks.append((t_loc, synth))
                text_by_page.setdefault((t_src, t_page), []).append(synth)
                text_by_role.setdefault(t_role, []).append(synth)

    full_corpus_norm = "\n".join(c[1] for c in all_chunks)

    # Extract all numeric tokens present anywhere in indexed manuscript (normalized forms)
    source_numbers: Set[str] = set()
    for m in re.finditer(r"(?<![A-Za-z0-9_])(-?\d{1,3}(?:,\d{3})+|-?\d+(?:\.\d+)?)\b", full_corpus_norm):
        raw_n = m.group(1).replace(",", "")
        source_numbers.add(raw_n)
        try:
            fv = float(raw_n)
            source_numbers.add(f"{fv:.4g}")
            source_numbers.add(str(int(fv)) if fv.is_integer() else str(fv))
        except ValueError:
            pass

    return {
        "sources_by_id": sources_by_id,
        "sections_by_id": sections_by_id,
        "section_roles": section_roles,
        "paras_by_id": paras_by_id,
        "text_by_page": {k: "\n".join(v) for k, v in text_by_page.items()},
        "text_by_role": {k: "\n".join(v) for k, v in text_by_role.items()},
        "all_chunks": all_chunks,
        "full_corpus_norm": full_corpus_norm,
        "source_numbers": source_numbers,
    }


def extract_attributed_numbers(text: str, strict_all: bool = False) -> List[str]:
    """Extract numeric claims attributed to the manuscript (ignoring computed diffs and standard thresholds)."""
    if not text:
        return []
    # Strip computed difference/delta annotations so we don't flag derived arithmetic differences
    cleaned = re.sub(
        r"\b(?:difference|diff|discrepancy|gap|delta|deviation)\s*(?:=|of|is|:)?\s*-?\d+(?:\.\d+)?\s*(?:%|pp)?",
        " ",
        text,
        flags=re.I,
    )
    # Strip explicit locator tags and table/figure/section/equation indices
    cleaned = re.sub(r"\b(?:S\d+:P\d+|S\d+:sec_\d+|L\d+-L\d+|p\.\d+)\b", " ", cleaned)
    cleaned = re.sub(r"\b(?:Table|Tab\.?|Figure|Fig\.?|Section|Sec\.?|Equation|Eq\.?|Page|Line)\s*\d+[A-Za-z]?\b", " ", cleaned, flags=re.I)
    # Strip year tokens like 2020-2030
    cleaned = re.sub(r"\b(?:19|20)\d{2}\b", " ", cleaned)

    found: List[str] = []
    if strict_all:
        for m in re.finditer(r"(?<![A-Za-z0-9_])(\d{1,3}(?:,\d{3})+|\d+\.\d+|\d+(?=\s*%))", cleaned):
            num = m.group(1).replace(",", "")
            if num not in STANDARD_THRESHOLDS:
                found.append(num)
        return found

    # In description/title prose: check explicit percentage values, sample sizes (n=...), p-values, and metric decimals
    for m in re.finditer(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)\s*%", cleaned):
        num = m.group(1)
        if num not in STANDARD_THRESHOLDS:
            found.append(num)
    for m in re.finditer(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d+)\b", cleaned):
        num = m.group(1).replace(",", "")
        if num not in STANDARD_THRESHOLDS:
            found.append(num)
    for m in re.finditer(r"\bp\s*=\s*(0?\.\d+)\b", cleaned, re.I):
        num = m.group(1)
        if num not in STANDARD_THRESHOLDS:
            found.append(num)
    for m in re.finditer(
        r"\b(?:accuracy|f1|auc|precision|recall|rmse|mae|bleu|rouge|perplexity|score|reports?|achieves?|claims?|shows?)\s*(?:of|=|is|at|:)?\s*(\d+\.\d+)\b",
        cleaned,
        re.I,
    ):
        num = m.group(1)
        if num not in STANDARD_THRESHOLDS:
            found.append(num)
    return found


def number_exists_in_source(num_str: str, source_numbers: Set[str]) -> bool:
    if num_str in source_numbers:
        return True
    try:
        fv = float(num_str)
        if str(fv) in source_numbers or f"{fv:.4g}" in source_numbers:
            return True
        if fv.is_integer() and str(int(fv)) in source_numbers:
            return True
        # Check ratio <-> percentage equivalent (e.g., 0.915 vs 91.5)
        if 0.0 < fv <= 1.0 and str(round(fv * 100.0, 2)) in source_numbers:
            return True
        if 1.0 < fv <= 100.0 and str(round(fv / 100.0, 4)) in source_numbers:
            return True
    except ValueError:
        pass
    return False


def verify_locator_and_quote(
    fid: str,
    locator: str,
    quote: str,
    corpus: Dict[str, Any],
    is_omission_finding: bool,
    errors: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
    stats: Dict[str, int],
) -> None:
    """Validate a single locator + quote pair against the indexed manuscript."""
    if not locator or not str(locator).strip():
        errors.append({
            "code": "MISSING_LOCATOR",
            "finding_id": fid,
            "detail": "Finding lacks an evidence_locator / source location.",
            "fix": "Provide an exact locator from paper_index.json (e.g., S01|p.2|sec:methods|S01:P008|L42-L50).",
        })
        return

    loc_str = str(locator).strip()
    sources_by_id = corpus["sources_by_id"]
    paras_by_id = corpus["paras_by_id"]
    sections_by_id = corpus["sections_by_id"]
    section_roles = corpus["section_roles"]

    claimed_src: Optional[str] = None
    claimed_page: Optional[int] = None
    claimed_pid: Optional[str] = None
    claimed_role: Optional[str] = None
    locator_valid = True

    m_src = re.search(r"\b(S\d{2,})\b", loc_str)
    if m_src:
        claimed_src = m_src.group(1)
        if claimed_src not in sources_by_id:
            locator_valid = False
            errors.append({
                "code": "INVALID_SOURCE_ID",
                "finding_id": fid,
                "detail": f"Locator references unknown source_id '{claimed_src}' (available: {sorted(sources_by_id.keys())}).",
                "fix": "Use a real source_id from paper_index.json.",
            })

    m_page = re.search(r"(?:\bp\.|page\s*)(\d+)\b", loc_str, re.I)
    if m_page:
        claimed_page = int(m_page.group(1))
        src_obj = sources_by_id.get(claimed_src) if claimed_src else (next(iter(sources_by_id.values()), None))
        max_p = src_obj["page_count"] if src_obj else 0
        if max_p > 0 and (claimed_page < 1 or claimed_page > max_p):
            locator_valid = False
            errors.append({
                "code": "INVALID_PAGE_LOCATOR",
                "finding_id": fid,
                "detail": f"Locator cites page {claimed_page}, outside valid range 1..{max_p} for {src_obj['source_id']}.",
                "fix": "Correct page number to match paper_index.json.",
            })

    m_pid = re.search(r"\b(S\d{2,}:P\d+)\b", loc_str)
    if m_pid:
        claimed_pid = m_pid.group(1)
        if claimed_pid not in paras_by_id:
            locator_valid = False
            errors.append({
                "code": "INVALID_PARAGRAPH_ID",
                "finding_id": fid,
                "detail": f"Locator cites non-existent paragraph_id '{claimed_pid}'.",
                "fix": "Use an exact paragraph_id from paper_index.json.",
            })

    m_sid = re.search(r"\b(S\d{2,}:sec_\d+)\b", loc_str)
    if m_sid:
        sid = m_sid.group(1)
        if sid not in sections_by_id:
            locator_valid = False
            errors.append({
                "code": "INVALID_SECTION_ID",
                "finding_id": fid,
                "detail": f"Locator cites non-existent section_id '{sid}'.",
                "fix": "Use an exact section_id from paper_index.json.",
            })

    m_role = re.search(r"\bsec:([a-z_]+)\b", loc_str)
    if m_role:
        cand_role = m_role.group(1)
        if not cand_role.startswith("sec_"):
            claimed_role = cand_role
            if claimed_role not in section_roles and not is_omission_finding:
                locator_valid = False
                errors.append({
                    "code": "INVALID_SECTION_ROLE",
                    "finding_id": fid,
                    "detail": f"Locator cites section role 'sec:{claimed_role}', which does not exist in indexed sections ({sorted(section_roles)}).",
                    "fix": "Use an existing section role from paper_index.json or mark omission with [NOT_REPORTED].",
                })

    if locator_valid:
        stats["locators_verified"] += 1

    # Quote verification
    q_raw = str(quote or "").strip()
    if not q_raw:
        errors.append({
            "code": "MISSING_EVIDENCE_QUOTE",
            "finding_id": fid,
            "detail": "Finding has empty verbatim_quote and no explicit [NOT_REPORTED] / [MISSING_IN_SOURCE] justification.",
            "fix": "Include an exact verbatim excerpt from the manuscript or an explicit [NOT_REPORTED] explanation for omissions.",
        })
        return

    if any(tag in q_raw for tag in HONESTY_TAGS):
        stats["quotes_verified"] += 1
        return

    # Synthetic cross-reference note produced by deterministic audit (e.g., "Referenced 'Table 5' at ...")
    m_ref_note = re.match(r"^Referenced\s+'([^']+)'\s+at\s+", q_raw)
    if m_ref_note:
        q_check = m_ref_note.group(1)
    else:
        q_check = strip_quote_wrappers(q_raw)

    q_norm = normalize_text(q_check)
    if len(q_norm) < 4:
        warnings.append({
            "code": "SHORT_EVIDENCE_QUOTE",
            "finding_id": fid,
            "detail": f"Evidence quote '{q_raw}' is very short (<4 chars); consider quoting the full relevant phrase.",
        })
        return

    # 1. Check whether quote exists anywhere in indexed corpus
    found_anywhere = fuzzy_token_match(q_norm, corpus["full_corpus_norm"])
    if not found_anywhere:
        errors.append({
            "code": "HALLUCINATED_QUOTE",
            "finding_id": fid,
            "detail": f"Verbatim quote not found in indexed manuscript text: \"{q_raw[:180]}\"",
            "fix": "Copy the exact substring verbatim from paper_index.json or mark missing information with [NOT_REPORTED].",
        })
        return

    # 2. Check whether quote actually lives at the claimed paragraph / page / section_role
    mismatch_reasons = []
    if claimed_pid and claimed_pid in paras_by_id:
        p_norm = normalize_text(paras_by_id[claimed_pid]["text"])
        if not fuzzy_token_match(q_norm, p_norm):
            mismatch_reasons.append(f"paragraph {claimed_pid}")
    elif claimed_page is not None:
        src_key = claimed_src or (next(iter(sources_by_id.keys()), "S01"))
        pg_norm = corpus["text_by_page"].get((src_key, claimed_page), "")
        if pg_norm and not fuzzy_token_match(q_norm, pg_norm):
            mismatch_reasons.append(f"page {claimed_page}")
    if claimed_role and claimed_role in corpus["text_by_role"] and not mismatch_reasons:
        if not fuzzy_token_match(q_norm, corpus["text_by_role"][claimed_role]):
            mismatch_reasons.append(f"section '{claimed_role}'")

    if mismatch_reasons:
        actual_loc = next((loc for loc, txt in corpus["all_chunks"] if fuzzy_token_match(q_norm, txt)), "unknown")
        errors.append({
            "code": "LOCATOR_MISMATCH",
            "finding_id": fid,
            "detail": f"Quote exists in manuscript (at {actual_loc}) but NOT at claimed {', '.join(mismatch_reasons)} ({loc_str}).",
            "fix": f"Update evidence_locator to match actual source location ({actual_loc}).",
        })
    else:
        stats["quotes_verified"] += 1


def verify_review(
    result: Dict[str, Any],
    index: Dict[str, Any],
    audit: Optional[Dict[str, Any]],
    case_obj: Dict[str, Any],
    report_md_text: Optional[str] = None,
) -> Dict[str, Any]:
    """Run full verification suite and return structured verify_report payload."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    stats = {
        "contract_fields_checked": 0,
        "findings_checked": 0,
        "locators_verified": 0,
        "quotes_verified": 0,
        "numbers_checked": 0,
        "ungrounded_numbers": 0,
        "facets_covered": 0,
    }

    # 1. Contract & provenance compliance
    expected_case_id = case_obj.get("case_id") or case_obj.get("id")
    actual_case_id = result.get("case_id")
    if expected_case_id and actual_case_id != expected_case_id:
        errors.append({
            "code": "CASE_ID_MISMATCH",
            "finding_id": None,
            "detail": f"result.json case_id='{actual_case_id}' does not match /input/case.json case_id='{expected_case_id}'.",
            "fix": f"Set result.json['case_id'] verbatim to '{expected_case_id}'.",
        })

    req_fields = extract_required_contract_fields(case_obj)
    for field in req_fields:
        stats["contract_fields_checked"] += 1
        if field not in result or result[field] is None:
            errors.append({
                "code": "MISSING_CONTRACT_FIELD",
                "finding_id": None,
                "detail": f"Required output_contract field '{field}' is missing or null in result.json.",
                "fix": f"Populate '{field}' in /app/output/result.json.",
            })

    status = result.get("status")
    if status not in VALID_STATUSES:
        errors.append({
            "code": "INVALID_STATUS",
            "finding_id": None,
            "detail": f"result.json 'status' must be one of {sorted(VALID_STATUSES)}, got '{status}'.",
            "fix": "Set top-level 'status' to 'completed', 'partial', or 'blocked'.",
        })

    for meta_field in ("sources", "uncertainty", "change_records"):
        if meta_field not in result:
            errors.append({
                "code": "MISSING_RUNTIME_METADATA",
                "finding_id": None,
                "detail": f"Required Harbor runtime metadata field '{meta_field}' is missing.",
                "fix": f"Add '{meta_field}' to result.json.",
            })

    if status == "completed":
        raw_dump = json.dumps(result, ensure_ascii=False)
        if "[PENDING_SEMANTIC_REVIEW]" in raw_dump:
            errors.append({
                "code": "UNFINISHED_PLACEHOLDER_IN_FINAL",
                "finding_id": None,
                "detail": "result.json is marked status='completed' but still contains '[PENDING_SEMANTIC_REVIEW]' checkpoint stubs.",
                "fix": "Complete all pending fields or keep status='partial' with explicit uncertainty.",
            })

    # 2. Grounding checks across findings
    corpus = build_corpus_maps(index)
    findings = locate_findings(result)
    inv = index.get("statements_inventory", {})
    finding_ids: List[str] = []

    for idx, f in enumerate(findings, start=1):
        stats["findings_checked"] += 1
        fid = str(f.get("id") or f"F-{idx:02d}")
        finding_ids.append(fid)

        sev = str(f.get("severity") or "").lower().strip()
        itype = str(f.get("issue_type") or f.get("type") or "").lower().strip()
        facet = str(f.get("facet") or f.get("category") or "").strip()
        locator = str(f.get("evidence_locator") or f.get("locator") or f.get("location") or "").strip()
        quote = str(f.get("verbatim_quote") or f.get("evidence_quote") or f.get("quote") or f.get("excerpt") or "").strip()
        fix = str(f.get("actionable_fix") or f.get("recommendation") or f.get("revision_suggestion") or "").strip()
        title = str(f.get("title") or "")
        desc = str(f.get("description") or f.get("rationale") or "")

        if sev not in VALID_SEVERITIES:
            errors.append({
                "code": "INVALID_SEVERITY",
                "finding_id": fid,
                "detail": f"Invalid severity '{sev}'; expected one of {sorted(VALID_SEVERITIES)}.",
                "fix": "Assign calibrated severity: critical, major, minor, or advisory.",
            })
        if itype not in VALID_ISSUE_TYPES:
            errors.append({
                "code": "INVALID_ISSUE_TYPE",
                "finding_id": fid,
                "detail": f"Invalid issue_type '{itype}'; expected one of {sorted(VALID_ISSUE_TYPES)}.",
                "fix": "Classify finding cleanly using the rubric issue_type taxonomy.",
            })
        if not facet:
            errors.append({
                "code": "MISSING_FACET",
                "finding_id": fid,
                "detail": "Finding lacks a review facet label.",
                "fix": "Assign one of the six canonical facets.",
            })
        if sev in ("critical", "major", "minor") and len(fix) < 15:
            errors.append({
                "code": "WEAK_OR_MISSING_ACTIONABLE_FIX",
                "finding_id": fid,
                "detail": f"Defect finding lacks concrete actionable revision guidance (len={len(fix)}).",
                "fix": "Provide a specific, executable revision instruction for the authors.",
            })

        is_omission = any(tag in quote for tag in HONESTY_TAGS) or any(
            kw in (title + " " + desc).lower() for kw in ("missing", "not reported", "omitted", "absent", "dangling", "unresolved")
        )
        verify_locator_and_quote(fid, locator, quote, corpus, is_omission, errors, warnings, stats)

        # Secondary locator/quote if provided
        sec_loc = str(f.get("secondary_locator") or "").strip()
        sec_q = str(f.get("secondary_quote") or "").strip()
        if sec_loc or sec_q:
            verify_locator_and_quote(f"{fid}(secondary)", sec_loc, sec_q, corpus, is_omission, errors, warnings, stats)

        # Numeric grounding check on quote + manuscript-attributed numbers in title/desc
        quote_nums = [] if any(tag in quote for tag in HONESTY_TAGS) else extract_attributed_numbers(quote, strict_all=True)
        prose_nums = extract_attributed_numbers(f"{title}. {desc}", strict_all=False)
        for num in quote_nums + prose_nums:
            stats["numbers_checked"] += 1
            if not number_exists_in_source(num, corpus["source_numbers"]):
                stats["ungrounded_numbers"] += 1
                errors.append({
                    "code": "UNGROUNDED_METRIC_NUMBER",
                    "finding_id": fid,
                    "detail": f"Manuscript-attributed number '{num}' in finding does not appear anywhere in indexed paper_index.json.",
                    "fix": "Verify the exact numeric value from the manuscript and correct any hallucinated or misread digits.",
                })

        # False-omission sanity warning
        low_td = (title + " " + desc).lower()
        if "[NOT_REPORTED]" in quote or "missing" in low_td or "no explicit" in low_td:
            omission_checks = [
                ("limitation", "limitations"),
                ("ethics", "ethics_irb"),
                ("irb", "ethics_irb"),
                ("code availability", "code_availability"),
                ("data availability", "data_availability"),
                ("random seed", "random_seeds_repeats"),
                ("p-value", "statistical_tests"),
            ]
            for kw, inv_key in omission_checks:
                if kw in low_td and inv.get(inv_key):
                    warnings.append({
                        "code": "POSSIBLE_FALSE_OMISSION",
                        "finding_id": fid,
                        "detail": f"Finding claims '{kw}' is missing, but paper_index.json detected {len(inv[inv_key])} candidate hit(s) (e.g., {inv[inv_key][0].get('locator')}).",
                    })
                    break

    # 3. Facet coverage check
    fc = result.get("facet_coverage") or result.get("facet_summary")
    if isinstance(fc, dict):
        stats["facets_covered"] = len(fc)
        if audit and isinstance(audit.get("facet_summary"), dict):
            missing_facets = [k for k in audit["facet_summary"].keys() if k not in fc]
            if missing_facets:
                errors.append({
                    "code": "MISSING_FACET_COVERAGE",
                    "finding_id": None,
                    "detail": f"facet_coverage omits required facet(s): {missing_facets}.",
                    "fix": "Report explicit status (passed / issues_found / needs_review / not_applicable) for all six facets.",
                })
    else:
        warnings.append({
            "code": "MISSING_FACET_COVERAGE_MAP",
            "finding_id": None,
            "detail": "result.json does not include a structured facet_coverage dict across the six review facets.",
        })

    # 4. Severity-to-decision calibration check
    oa = result.get("overall_assessment") or result.get("decision") or result.get("verdict") or ""
    if isinstance(oa, dict):
        decision_str = " ".join(str(oa.get(k, "")) for k in ("decision", "recommendation", "overall_band", "verdict")).lower()
    else:
        decision_str = str(oa).lower()

    crit_n = sum(1 for f in findings if str(f.get("severity", "")).lower() == "critical")
    maj_n = sum(1 for f in findings if str(f.get("severity", "")).lower() == "major")
    mnr_n = sum(1 for f in findings if str(f.get("severity", "")).lower() == "minor")

    if decision_str:
        accept_no_rev = bool(re.search(r"\b(?:strong_accept|accept_as_is|direct_accept|unconditional_accept|publish_as_is)\b", decision_str)) or (
            "accept" in decision_str and "revision" not in decision_str and "minor" not in decision_str and "conditional" not in decision_str
        )
        hard_reject = bool(re.search(r"\b(?:strong_reject|reject)\b", decision_str)) and "major_revision" not in decision_str
        if (crit_n >= 1 or maj_n >= 3) and accept_no_rev:
            errors.append({
                "code": "SEVERITY_DECISION_MISCALIBRATION",
                "finding_id": None,
                "detail": f"Overall assessment '{decision_str.strip()}' contradicts {crit_n} critical and {maj_n} major defect(s).",
                "fix": "Calibrate overall decision to major_revision or reject when substantive critical/major defects exist.",
            })
        if crit_n == 0 and maj_n == 0 and mnr_n <= 2 and hard_reject and status != "blocked":
            errors.append({
                "code": "SEVERITY_DECISION_MISCALIBRATION",
                "finding_id": None,
                "detail": f"Overall assessment '{decision_str.strip()}' is overly harsh given 0 critical, 0 major, and only {mnr_n} minor finding(s).",
                "fix": "Calibrate overall decision proportionally to verified findings (no forced negative verdicts).",
            })

    # 5. Deterministic audit & parse-health reconciliation
    if audit:
        ph = audit.get("parse_health", {})
        severe_parse = [
            w for w in ph.get("warnings", [])
            if w.get("code") in ("LOW_TEXT_PAGE", "PDF_UNREADABLE", "GARBLED_GLYPHS", "OCR_UNAVAILABLE")
        ]
        failed_srcs = [sid for sid, st in ph.get("source_statuses", {}).items() if st in ("failed", "unreadable", "partial")]
        unc = result.get("uncertainty") or []
        gaps = result.get("verification_gaps") or result.get("needs_review") or []
        if (severe_parse or failed_srcs) and status == "completed" and not unc and not gaps:
            errors.append({
                "code": "HIDDEN_PARSE_LIMITATION",
                "finding_id": None,
                "detail": f"Source parsing had severe warnings/partial reads ({len(severe_parse)} warnings, failed/partial={failed_srcs}), yet result.json reports status='completed' with empty uncertainty and verification_gaps.",
                "fix": "Disclose unreadable pages/glyphs in uncertainty & verification_gaps (and set status='partial' if critical sections were unreadable).",
            })

        # Warn if deterministic major defects were silently dropped
        final_codes = {str(f.get("check_code") or "") for f in findings}
        final_facets = {str(f.get("facet") or "") for f in findings}
        change_txt = json.dumps(result.get("change_records", []), ensure_ascii=False) + json.dumps(unc, ensure_ascii=False)
        for d in audit.get("verified_defects", []):
            if d.get("severity") in ("critical", "major"):
                cc = d.get("check_code", "")
                if cc not in final_codes and d.get("facet") not in final_facets and cc not in change_txt:
                    warnings.append({
                        "code": "UNADDRESSED_DETERMINISTIC_MAJOR",
                        "finding_id": d.get("id"),
                        "detail": f"Deterministic audit flagged major defect '{cc}' ({d.get('title')}), which does not appear in final findings or change_records dismissal.",
                    })

    # 6. Markdown report consistency check
    if report_md_text is not None:
        if len(report_md_text.strip()) < 200:
            errors.append({
                "code": "REPORT_MD_TOO_SHORT",
                "finding_id": None,
                "detail": f"Markdown review report is too short ({len(report_md_text.strip())} chars).",
                "fix": "Write a complete structured peer review report following resources/review_report_template.md.",
            })
        low_md = report_md_text.lower()
        required_sections = [
            ("strengths", ("strength", "优点", "优势")),
            ("issues_or_findings", ("issue", "finding", "defect", "问题")),
            ("actionable_revision", ("revision", "action", "recommendation", "修改建议", "checklist")),
            ("uncertainty_or_gaps", ("uncertaint", "limitation", "gap", "needs review", "待复核", "边界")),
        ]
        for sec_name, kws in required_sections:
            if not any(kw in low_md for kw in kws):
                warnings.append({
                    "code": "REPORT_MD_MISSING_SECTION",
                    "finding_id": None,
                    "detail": f"Markdown report appears to omit section '{sec_name}'.",
                })
        for fid in finding_ids:
            if fid not in report_md_text:
                warnings.append({
                    "code": "REPORT_MD_MISSING_FINDING_ID",
                    "finding_id": fid,
                    "detail": f"Finding ID '{fid}' from result.json was not mentioned in review_report.md.",
                })

    return {
        "verify_version": VERIFY_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": actual_case_id,
        "verification_passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "summary_metrics": stats,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify peer review result.json and report against source index and contract.")
    ap.add_argument("--result", default="/app/output/result.json", help="Path to drafted /app/output/result.json.")
    ap.add_argument("--report-md", default=None, help="Optional path to /app/output/review_report.md.")
    ap.add_argument("--index", default="/app/work/paper_index.json", help="Path to /app/work/paper_index.json.")
    ap.add_argument("--audit", default=None, help="Optional path to /app/work/consistency_audit.json.")
    ap.add_argument("--case", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--out", default="/app/work/verify_report.json", help="Output path for verify_report.json.")
    ap.add_argument("--strict", action="store_true", help="Return non-zero exit code on warnings as well as errors.")
    args = ap.parse_args()

    result_path = Path(args.result)
    index_path = Path(args.index)
    case_path = Path(args.case)

    if not result_path.is_file():
        print(f"ERROR: result file not found: {result_path}", file=sys.stderr)
        return 1
    if not index_path.is_file():
        print(f"ERROR: paper_index.json not found: {index_path}", file=sys.stderr)
        return 1

    try:
        result = load_json(result_path)
        if not isinstance(result, dict):
            raise ValueError("Top-level result.json must be a JSON object.")
    except Exception as exc:
        print(f"ERROR: failed to parse result.json: {exc}", file=sys.stderr)
        return 1

    index = load_json(index_path)
    audit = load_json(Path(args.audit)) if args.audit and Path(args.audit).is_file() else None
    case_obj = load_json(case_path) if case_path.is_file() else {}
    report_md_text = Path(args.report_md).read_text(encoding="utf-8", errors="replace") if args.report_md and Path(args.report_md).is_file() else None

    if args.report_md and report_md_text is None:
        report_md_text = ""  # trigger short/missing report error explicitly

    report = verify_review(result, index, audit, case_obj, report_md_text=report_md_text)
    write_json_lf(Path(args.out), report)

    status_tag = "PASS" if report["verification_passed"] else "FAIL"
    print(
        f"[{status_tag}] Verify case_id={report['case_id']} | "
        f"errors={report['error_count']} | warnings={report['warning_count']} | "
        f"findings={report['summary_metrics']['findings_checked']} | "
        f"locators_ok={report['summary_metrics']['locators_verified']} | "
        f"quotes_ok={report['summary_metrics']['quotes_verified']}"
    )
    for err in report["errors"]:
        print(f"  ERROR [{err['code']}] ({err.get('finding_id')}): {err['detail']}")
    for warn in report["warnings"]:
        print(f"  WARN  [{warn['code']}] ({warn.get('finding_id')}): {warn['detail']}")

    if not report["verification_passed"]:
        return 1
    if args.strict and report["warning_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
