#!/usr/bin/env python3
"""Independent strict grounding & Harbor contract verifier for claim/data extraction.

Audits claims_and_data.json, extracted_data.csv, and /app/output/result.json
against source_index.json, /input/case.json, and /input/target-fields.json (when present).

Catches:
  - Missing or mismatched case_id or missing output_contract required fields
  - Missing/duplicate target field_ids or absent fields coerced to 0
  - Fabricated PDF page numbers on non-PDF sources (Markdown, LaTeX, JATS/XML, DOCX, CSV)
  - Out-of-range PDF pages or page mismatches with paragraph/table locators
  - Non-existent paragraph_id / section_id / table_id / row_index / col_index / figure_id
  - Unmatched verbatim quotes
  - Hallucinated numeric values, units, error bars, p-values, or sample sizes
  - Fabricated numbers attributed to figure-only plots whose captions lack numbers
  - Cited prior-work findings promoted to author_finding / author_own
  - Hedged/speculative quotes overstated as definitive conclusions
  - Dropped explicit experimental/applicability conditions
  - CSV delimiter defects, NaN/None/null leakage, or JSON/CSV row mismatch

Exit code: 0 on PASS, 2 on FAIL (in --strict mode, enabled by default).
Zero external dependencies (Python 3.8+ stdlib only).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

VALID_FIELD_STATUSES = {"reported", "not_reported", "source_conflict", "extraction_failed"}
VALID_HARBOR_STATUSES = {"completed", "partial", "insufficient_evidence", "failed"}
FORBIDDEN_CSV_TOKENS = {"nan", "none", "null", "undefined", "#ref!", "#value!", "#n/a", "inf", "-inf"}

UNIT_SYNONYMS: Dict[str, List[str]] = {
    "%": ["%", "percent", "percentage", "pct"],
    "pp": ["pp", "percentage point", "percentage points", "pct pt"],
    "°c": ["°c", "℃", "degc", "c", "celsius"],
    "℃": ["°c", "℃", "degc", "celsius"],
    "μm": ["μm", "um", "µm", "micrometer", "micromolar", "micron"],
    "um": ["μm", "um", "µm", "micrometer", "micromolar", "micron"],
    "μg/ml": ["μg/ml", "ug/ml", "µg/ml"],
    "ug/ml": ["μg/ml", "ug/ml", "µg/ml"],
    "s": ["s", "sec", "secs", "second", "seconds"],
    "ms": ["ms", "msec", "millisecond", "milliseconds"],
    "h": ["h", "hr", "hrs", "hour", "hours"],
    "d": ["d", "day", "days"],
    "min": ["min", "mins", "minute", "minutes"],
    "mg/kg": ["mg/kg", "mg kg-1", "mg/kg/day"],
    "mah/g": ["mah/g", "mah g-1", "mah g−1"],
    "fold": ["fold", "-fold", "x", "×"],
    "x": ["x", "×", "fold", "-fold"],
}

DIMENSIONLESS_TOKENS = {
    "", "[not_reported]", "[unit_not_reported]", "dimensionless", "unitless",
    "ratio", "score", "index", "count", "none", "-", "n/a",
}

RE_NUM_TOKEN = re.compile(
    r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+|\s*[×x]\s*10\^?[+-]?\d+)?"
)
RE_CITED_PRIOR_CLAUSE = re.compile(
    r"(\b[A-Z][A-Za-z\-]+(?:\s+and\s+[A-Z][A-Za-z\-]+|\s+et\s+al\.?)\s*(?:\(\d{4}[a-z]?\)|\[\d+(?:[,\-–\s]+\d+)*\])|"
    r"\(\s*[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s*\d{4}[a-z]?\s*\)|"
    r"\b(?:prior|previous|earlier|existing|literature|published)\s+(?:work|works|study|studies|report|reports|baseline|baselines|method|methods)\b|"
    r"\b(?:reported|shown|found|demonstrated|achieved|observed)\s+(?:by|in)\s+(?:[A-Z][A-Za-z\-]+|\[\d+\])|"
    r"(?:前人研究|已有研究|先前研究|文献\s*\[\d+\]|据报道))",
    re.UNICODE,
)
RE_AUTHOR_OWN_CLAUSE = re.compile(
    r"(\b(?:we|our|this\s+study|this\s+work|this\s+paper|the\s+present\s+study|here\s+we|proposed\s+(?:method|model|system|framework))\b|"
    r"(?:本文|本研究|我们提出|我们发现|我们的))",
    re.I | re.UNICODE,
)
RE_HEDGING_CUE = re.compile(
    r"\b(may|might|could|possibly|potentially|speculate|speculative|hypothesize|suggests?|suggesting|appears?\s+to|tends?\s+to|preliminary)\b|"
    r"(可能|或许|推测|假设|提示|初步表明|倾向于)",
    re.I | re.UNICODE,
)
RE_EXPLICIT_CONDITION = re.compile(
    r"(\b(?:at|under|after|for|with)\s+(?:\d+(?:\.\d+)?\s*(?:°C|℃|K|mg/kg|mg/L|mM|μM|uM|nM|h|hr|hrs|hours?|days?|weeks?|months?|epochs?|MPa|kPa|bar|V|mV|W|Hz|GHz)|pH\s*\d+(?:\.\d+)?)\b|"
    r"\b(?:under\s+(?:zero-shot|few-shot|in\s+vitro|in\s+vivo|fasting|anaerobic|low-resource|high-load|noisy|blinded))\b|"
    r"\b(?:in\s+(?:elderly|pediatric|diabetic|stage\s+[IVX]+|adult|male|female|treated|untreated)\s+(?:patients?|subjects?|cohort|mice|rats))\b|"
    r"\b(?:on\s+(?:the\s+)?[A-Z][A-Za-z0-9\-_]{2,}(?:\s+(?:test|val|validation|benchmark|dataset|split|cohort)))\b|"
    r"\bonly\s+(?:when|for|in|under|at)\s+[^.,;]{3,60})",
    re.I | re.UNICODE,
)


def norm_match_text(text: Any) -> str:
    if text is None:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = s.replace("\u00ad", "")  # soft hyphen
    s = re.sub(r"[–—−]", "-", s)
    s = re.sub(r"[“”]", '"', s)
    s = re.sub(r"[‘’]", "'", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def text_contains_quote(needle: str, haystack: str) -> bool:
    n = norm_match_text(needle)
    h = norm_match_text(haystack)
    if not n:
        return True
    if n in h:
        return True
    # Hyphenated PDF line-wrap tolerance ("experi- mental" -> "experimental")
    h_dehyph = re.sub(r"([a-z])-\s+([a-z])", r"\1\2", h)
    n_dehyph = re.sub(r"([a-z])-\s+([a-z])", r"\1\2", n)
    if n_dehyph in h_dehyph:
        return True
    # Strip trailing/leading punctuation tolerance
    n_trim = n_dehyph.strip(" .,;:\"'()[]")
    return bool(n_trim and len(n_trim) >= 4 and n_trim in h_dehyph)


def extract_numbers_from_text(text: str) -> List[Tuple[str, float]]:
    out: List[Tuple[str, float]] = []
    for m in RE_NUM_TOKEN.finditer(text or ""):
        raw = m.group(0).strip()
        try:
            s = raw.replace(",", "")
            s = re.sub(r"\s*[×x]\s*10\^?", "e", s)
            val = float(s)
            if not math.isnan(val) and not math.isinf(val):
                out.append((raw, val))
        except ValueError:
            continue
    return out


def value_grounded_in_corpus(raw_value: str, numeric_value: Any, corpus: str) -> bool:
    if text_contains_quote(raw_value, corpus):
        return True
    corpus_nums = extract_numbers_from_text(corpus)
    # Check raw_value numeric tokens
    rv_nums = extract_numbers_from_text(raw_value or "")
    if rv_nums:
        for _, rv in rv_nums:
            if not any(math.isclose(rv, cv, rel_tol=1e-7, abs_tol=1e-9) for _, cv in corpus_nums):
                return False
        return True
    if isinstance(numeric_value, (int, float)) and not isinstance(numeric_value, bool):
        return any(math.isclose(float(numeric_value), cv, rel_tol=1e-7, abs_tol=1e-9) for _, cv in corpus_nums)
    return False


def unit_grounded_in_corpus(unit: str, corpus: str) -> bool:
    u_norm = norm_match_text(unit)
    if u_norm in DIMENSIONLESS_TOKENS:
        return True
    h = norm_match_text(corpus)
    candidates = [u_norm] + UNIT_SYNONYMS.get(u_norm, [])
    for cand in candidates:
        c = norm_match_text(cand)
        if not c:
            continue
        if len(c) <= 2 and c.isalpha():
            # Word-boundary match for short 1-2 letter units like "s", "m", "h", "g", "k", "v", "a"
            if re.search(rf"(?:\d\s*|/|\b){re.escape(c)}(?:\b|/|\^|-)", h):
                return True
        else:
            if c in h:
                return True
    return False


def extract_required_contract_keys(output_contract: Any) -> List[str]:
    keys: List[str] = []
    if not output_contract:
        return keys
    if isinstance(output_contract, list):
        for it in output_contract:
            if isinstance(it, str):
                keys.append(it)
            elif isinstance(it, dict) and it.get("name"):
                keys.append(str(it["name"]))
    elif isinstance(output_contract, dict):
        for lk in ("required_fields", "required", "top_level_fields", "mandatory_fields"):
            v = output_contract.get(lk)
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, str):
                        keys.append(it)
                    elif isinstance(it, dict) and it.get("name"):
                        keys.append(str(it["name"]))
        schema = output_contract.get("schema")
        if isinstance(schema, dict) and isinstance(schema.get("required"), list):
            keys.extend(str(x) for x in schema["required"] if isinstance(x, str))
        fobj = output_contract.get("fields")
        if isinstance(fobj, dict):
            keys.extend(str(k) for k in fobj.keys())
        elif isinstance(fobj, list):
            for it in fobj:
                if isinstance(it, str):
                    keys.append(it)
                elif isinstance(it, dict) and (it.get("name") or it.get("field")):
                    keys.append(str(it.get("name") or it.get("field")))
        meta_keys = {"required_fields", "required", "top_level_fields", "mandatory_fields", "schema", "fields", "format", "version", "description", "notes"}
        if not keys:
            for k in output_contract.keys():
                if k not in meta_keys:
                    keys.append(str(k))
    dedup: List[str] = []
    for k in keys:
        if k and k not in dedup:
            dedup.append(k)
    return dedup


def load_target_field_ids(source_index: Dict[str, Any], target_fields_path: Optional[Path]) -> List[str]:
    if target_fields_path and target_fields_path.is_file():
        raw = json.loads(target_fields_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [str(x.get("field_id") or x.get("id") or x) if isinstance(x, dict) else str(x) for x in raw]
        if isinstance(raw, dict):
            for k in ("fields", "target_fields", "targets", "items", "schema", "extraction_fields"):
                if isinstance(raw.get(k), list):
                    return [str(x.get("field_id") or x.get("id") or x) if isinstance(x, dict) else str(x) for x in raw[k]]
            return [k for k in raw.keys() if k not in ("version", "schema_version", "case_id", "description", "notes", "metadata")]
    return [tf["field_id"] for tf in (source_index.get("target_fields") or []) if isinstance(tf, dict) and tf.get("field_id")]


def _clause_around_value(text: str, raw_value: str) -> str:
    """Extract the local clause/sentence around raw_value for precision attribution auditing."""
    if not text:
        return ""
    # Split on clause/sentence boundaries (while keeping abbreviations like et al. intact)
    clauses = re.split(r"(?:(?<!\bal)(?<!\bFig)(?<!\bTab)\.\s+|;\s+|\b(?:whereas|while|compared\s+with|in\s+contrast\s+to|versus|vs\.)\b)", text, flags=re.I)
    if raw_value:
        rv_norm = norm_match_text(raw_value)
        for cl in clauses:
            if rv_norm and rv_norm in norm_match_text(cl):
                return cl.strip()
        rv_nums = extract_numbers_from_text(raw_value)
        if rv_nums:
            target_num = rv_nums[0][1]
            for cl in clauses:
                if any(math.isclose(target_num, v, rel_tol=1e-7, abs_tol=1e-9) for _, v in extract_numbers_from_text(cl)):
                    return cl.strip()
    return text


def verify_all(
    source_index: Dict[str, Any],
    case_json: Optional[Dict[str, Any]],
    claims_bundle: Dict[str, Any],
    result_json: Optional[Dict[str, Any]],
    csv_path: Optional[Path],
    expected_field_ids: List[str],
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    def add_err(code: str, item_id: str, detail: str) -> None:
        errors.append({"severity": "ERROR", "code": code, "item_id": item_id, "detail": detail})

    def add_warn(code: str, item_id: str, detail: str) -> None:
        warnings.append({"severity": "WARN", "code": code, "item_id": item_id, "detail": detail})

    # Build source index lookups
    docs_by_file: Dict[str, Dict[str, Any]] = {}
    paras_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    paras_by_id: Dict[str, Dict[str, Any]] = {}
    secs_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    tables_by_id: Dict[str, Dict[str, Any]] = {}
    figs_by_id: Dict[str, Dict[str, Any]] = {}
    doc_full_text: Dict[str, str] = {}

    for doc in source_index.get("documents", []):
        sf = doc["source_file"]
        docs_by_file[sf] = doc
        text_parts: List[str] = []
        for s in doc.get("sections", []):
            secs_by_key[(sf, s["section_id"])] = s
        for p in doc.get("paragraphs", []):
            paras_by_key[(sf, p["paragraph_id"])] = p
            paras_by_id[p["paragraph_id"]] = p
            text_parts.append(p.get("text", ""))
        for t in doc.get("tables", []):
            tables_by_id[t["table_id"]] = t
            text_parts.append(t.get("caption", ""))
            text_parts.append(t.get("raw_text", ""))
        for f in doc.get("figures", []):
            figs_by_id[f["figure_id"]] = f
            text_parts.append(f.get("caption", ""))
        doc_full_text[sf] = "\n".join(text_parts)

    # 1. Harbor case.json + output_contract + result.json checks
    if result_json is None:
        add_err("MISSING_RESULT_JSON", "result.json", "Harbor result.json was not provided or could not be loaded.")
    else:
        if case_json is not None:
            exp_cid = case_json.get("case_id")
            got_cid = result_json.get("case_id")
            if exp_cid is not None and got_cid != exp_cid:
                add_err("CASE_ID_MISMATCH", "result.json", f"Expected verbatim case_id='{exp_cid}', got '{got_cid}'.")
            req_keys = extract_required_contract_keys(case_json.get("output_contract"))
            for rk in req_keys:
                if rk not in result_json or result_json[rk] is None:
                    add_err("MISSING_OUTPUT_CONTRACT_KEY", "result.json", f"Required output_contract key '{rk}' missing or null in result.json.")
        if result_json.get("status") not in VALID_HARBOR_STATUSES:
            add_err("INVALID_HARBOR_STATUS", "result.json", f"result.json status='{result_json.get('status')}' not in {sorted(VALID_HARBOR_STATUSES)}.")
        for core_key in ("sources", "uncertainty", "change_records"):
            if core_key not in result_json:
                add_err("MISSING_HARBOR_CORE_FIELD", "result.json", f"Harbor result.json missing required provenance field '{core_key}'.")

    # Helper to verify a single locator and return its exact evidence corpus + metadata
    def audit_locator(loc: Any, quote: str, item_id: str, require_locator: bool) -> Tuple[str, Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(loc, dict) or not any(loc.get(k) is not None for k in ("source_file", "paragraph_id", "table_id", "figure_id", "section_id")):
            if require_locator:
                add_err("MISSING_SOURCE_LOCATOR", item_id, "Reported item has no source_locator.")
            return "", None, None, None, None

        sf = loc.get("source_file")
        pid = loc.get("paragraph_id")
        tid = loc.get("table_id")
        fid = loc.get("figure_id")
        sid = loc.get("section_id")
        page = loc.get("page")

        if not sf:
            if pid and pid in paras_by_id:
                sf = paras_by_id[pid]["source_file"]
            elif tid and tid in tables_by_id:
                sf = tables_by_id[tid]["source_file"]
            elif fid and fid in figs_by_id:
                sf = figs_by_id[fid]["source_file"]

        if not sf or sf not in docs_by_file:
            add_err("UNKNOWN_SOURCE_FILE", item_id, f"source_file '{sf}' does not exist in source_index.json.")
            return "", None, None, None, None

        doc = docs_by_file[sf]
        is_pdf = bool(doc.get("is_pdf"))

        # CRITICAL: Catch fabricated PDF page numbers on non-PDF sources!
        if page is not None and not is_pdf:
            add_err(
                "FABRICATED_PAGE_ON_NON_PDF",
                item_id,
                f"Locator specifies page={page} on non-PDF source '{sf}' (format={doc.get('format')}); page numbers are allowed ONLY on PDF sources.",
            )
        if page is not None and is_pdf:
            pcount = doc.get("page_count") or 0
            if not isinstance(page, int) or isinstance(page, bool) or page < 1 or page > pcount:
                add_err("INVALID_PDF_PAGE_RANGE", item_id, f"Locator page={page} out of valid PDF range [1..{pcount}] for '{sf}'.")

        if sid and (sf, sid) not in secs_by_key:
            add_err("INVALID_SECTION_ID", item_id, f"section_id '{sid}' not found in '{sf}'.")

        corpus_parts: List[str] = []
        para_obj = None
        tbl_obj = None
        fig_obj = None
        cell_text_exact: Optional[str] = None

        if pid:
            para_obj = paras_by_key.get((sf, pid))
            if para_obj is None:
                add_err("INVALID_PARAGRAPH_ID", item_id, f"paragraph_id '{pid}' not found in '{sf}'.")
            else:
                if is_pdf and page is not None and para_obj.get("page") is not None and para_obj["page"] != page:
                    add_err("PAGE_MISMATCH_WITH_PARAGRAPH", item_id, f"Locator page={page} disagrees with {pid} actual page={para_obj['page']}.")
                corpus_parts.append(para_obj.get("text", ""))
                if quote and not text_contains_quote(quote, para_obj.get("text", "")):
                    add_err("QUOTE_NOT_IN_PARAGRAPH", item_id, f"verbatim_quote not found in {pid} of '{sf}'.")

        if tid:
            tbl_obj = tables_by_id.get(tid)
            if tbl_obj is None or tbl_obj.get("source_file") != sf:
                add_err("INVALID_TABLE_ID", item_id, f"table_id '{tid}' not found in '{sf}'.")
            else:
                r_idx = loc.get("row_index")
                c_idx = loc.get("col_index")
                corpus_parts.append(tbl_obj.get("caption", ""))
                corpus_parts.append(" ".join(tbl_obj.get("headers") or []))
                if r_idx is not None:
                    row_match = next((r for r in tbl_obj.get("rows", []) if r.get("row_index") == r_idx), None)
                    if row_match is None:
                        add_err("INVALID_TABLE_ROW", item_id, f"row_index={r_idx} not found in table '{tid}'.")
                    else:
                        if is_pdf and page is not None and row_match.get("page") is not None and row_match["page"] != page:
                            add_err("PAGE_MISMATCH_WITH_TABLE", item_id, f"Locator page={page} disagrees with {tid}:r{r_idx} actual page={row_match['page']}.")
                        row_cells_txt = " | ".join(c["text"] for c in row_match.get("cells", []))
                        if c_idx is not None:
                            cell_match = next((c for c in row_match.get("cells", []) if c.get("col_index") == c_idx), None)
                            if cell_match is None:
                                add_err("INVALID_TABLE_COL", item_id, f"col_index={c_idx} not found in {tid}:r{r_idx}.")
                            else:
                                # Keep exact cell + header + row label + caption (and preserve para text if composite locator)
                                cell_text_exact = cell_match.get("text", "")
                                row_label = row_match["cells"][0]["text"] if row_match.get("cells") else ""
                                cell_bundle = [
                                    cell_text_exact,
                                    cell_match.get("header", ""),
                                    row_label,
                                    tbl_obj.get("caption", ""),
                                ]
                                if para_obj is not None:
                                    corpus_parts = [para_obj.get("text", "")] + cell_bundle
                                else:
                                    corpus_parts = cell_bundle
                        else:
                            corpus_parts.append(row_cells_txt)
                else:
                    corpus_parts.append(tbl_obj.get("raw_text", ""))

        if fid:
            fig_obj = figs_by_id.get(fid)
            if fig_obj is None or fig_obj.get("source_file") != sf:
                add_err("INVALID_FIGURE_ID", item_id, f"figure_id '{fid}' not found in '{sf}'.")
            else:
                if is_pdf and page is not None and fig_obj.get("page") is not None and fig_obj["page"] != page:
                    add_err("PAGE_MISMATCH_WITH_FIGURE", item_id, f"Locator page={page} disagrees with {fid} actual page={fig_obj['page']}.")
                corpus_parts.append(fig_obj.get("caption", ""))

        # If only page + source_file provided (for PDF) without para/table/fig, scope to that page's text
        if not corpus_parts and is_pdf and page is not None:
            page_paras = [p["text"] for p in doc.get("paragraphs", []) if p.get("page") == page]
            page_tables = [t["raw_text"] for t in doc.get("tables", []) if page in (t.get("pages") or [])]
            corpus_parts.extend(page_paras + page_tables)
            if quote and not text_contains_quote(quote, "\n".join(corpus_parts)):
                add_err("QUOTE_NOT_ON_PDF_PAGE", item_id, f"verbatim_quote not found on page {page} of '{sf}'.")

        return "\n".join(corpus_parts), para_obj, tbl_obj, fig_obj, cell_text_exact

    def audit_quant_item(
        item_id: str,
        status: str,
        attribution: str,
        raw_value: str,
        scalar: Any,
        unit: str,
        error_value: str,
        p_value: str,
        sample_size: str,
        condition: str,
        loc: Any,
        quote: str,
    ) -> None:
        if status not in VALID_FIELD_STATUSES:
            add_err("INVALID_STATUS", item_id, f"Status '{status}' not in {sorted(VALID_FIELD_STATUSES)}.")
            return

        # Organizer v2 rule: an absent field is NOT zero!
        if status in ("not_reported", "extraction_failed"):
            if scalar is not None:
                add_err(
                    "ABSENT_FIELD_COERCED_TO_NUMBER",
                    item_id,
                    f"Item marked status='{status}' must have scalar/numeric_value=null, got {scalar!r}.",
                )
            # Still validate locator if one was given (e.g., pointing to a figure-only plot)
            if isinstance(loc, dict) and any(loc.get(k) is not None for k in ("source_file", "paragraph_id", "table_id", "figure_id")):
                audit_locator(loc, "", item_id, require_locator=False)
            return

        # For status in ("reported", "source_conflict"): require grounded evidence!
        corpus, para_obj, tbl_obj, fig_obj, cell_text_exact = audit_locator(loc, quote, item_id, require_locator=True)
        if not corpus:
            return

        if cell_text_exact is not None and not value_grounded_in_corpus(raw_value, scalar, cell_text_exact):
            add_err(
                "VALUE_NOT_IN_TABLE_CELL",
                item_id,
                f"Reported value '{raw_value}' does not match cited table cell content '{cell_text_exact}'.",
            )

        sf = loc.get("source_file") if isinstance(loc, dict) else None
        # Check figure-only value fabrication!
        if fig_obj is not None and tbl_obj is None and para_obj is None:
            if not value_grounded_in_corpus(raw_value, scalar, fig_obj.get("caption", "")):
                add_err(
                    "FABRICATED_FIGURE_ONLY_VALUE",
                    item_id,
                    f"Value '{raw_value}' cites only {fig_obj['figure_id']} whose caption does not contain that number; must be marked [FIGURE_ONLY_UNREADABLE] / extraction_failed.",
                )
                return

        if not value_grounded_in_corpus(raw_value, scalar, corpus):
            # Specific diagnostic if paragraph references a figure without numeric value
            if para_obj and para_obj.get("figure_refs") and not para_obj.get("quant_spans"):
                add_err(
                    "FABRICATED_FIGURE_ONLY_VALUE",
                    item_id,
                    f"Value '{raw_value}' is not printed in {para_obj['paragraph_id']} (which references figure {para_obj['figure_refs']} without numbers); do not read/guess values from plots.",
                )
            else:
                add_err(
                    "HALLUCINATED_VALUE",
                    item_id,
                    f"Reported value raw='{raw_value}' (scalar={scalar}) is NOT grounded in cited source locator.",
                )

        # Unit grounding
        if unit and not unit_grounded_in_corpus(unit, corpus):
            # Allow unit stated in table caption/headers already in corpus; if missing there, check parent section heading/first paragraph
            add_err(
                "HALLUCINATED_OR_CONVERTED_UNIT",
                item_id,
                f"Unit '{unit}' is not present in the cited source locator (never fabricate or silently convert units).",
            )

        # Error bar grounding
        if error_value and norm_match_text(error_value) not in DIMENSIONLESS_TOKENS:
            if not value_grounded_in_corpus(error_value, None, corpus):
                add_err("UNGROUNDED_ERROR_VALUE", item_id, f"Error bar '{error_value}' is not present in cited source locator.")

        # p-value grounding
        if p_value and norm_match_text(p_value) not in DIMENSIONLESS_TOKENS:
            if not value_grounded_in_corpus(p_value, None, corpus):
                add_err("UNGROUNDED_P_VALUE", item_id, f"p-value '{p_value}' is not present in cited source locator.")

        # Sample size grounding (allow same-document Methods/Abstract/Caption grounding)
        if sample_size and norm_match_text(sample_size) not in DIMENSIONLESS_TOKENS:
            if not value_grounded_in_corpus(sample_size, None, corpus):
                full_doc_txt = doc_full_text.get(sf or "", "")
                if not value_grounded_in_corpus(sample_size, None, full_doc_txt):
                    add_err("UNGROUNDED_SAMPLE_SIZE", item_id, f"Sample size '{sample_size}' not found in cited locator or anywhere in '{sf}'.")

        # Prior-work misattribution firewall (clause-level precision)
        if attribution == "author_own":
            source_txt = quote or (para_obj.get("text", "") if para_obj else "")
            if source_txt:
                local_clause = _clause_around_value(source_txt, raw_value)
                if RE_CITED_PRIOR_CLAUSE.search(local_clause) and not RE_AUTHOR_OWN_CLAUSE.search(local_clause):
                    add_err(
                        "CITED_WORK_PROMOTED_TO_AUTHOR_FINDING",
                        item_id,
                        f"Item marked attribution='author_own', but supporting clause attributes result to cited prior work: '{local_clause[:180]}'",
                    )

        # Dropped applicability / experimental condition guard
        cond_norm = norm_match_text(condition)
        if cond_norm in ("", "[not_reported]"):
            cond_probe = para_obj.get("text", "") if para_obj else corpus
            m_cond = RE_EXPLICIT_CONDITION.search(cond_probe)
            if m_cond:
                add_err(
                    "DROPPED_EXPERIMENTAL_CONDITION",
                    item_id,
                    f"Source explicitly states experimental condition '{m_cond.group(0)}', but record condition is missing/[NOT_REPORTED].",
                )

    # 2. Audit target field_results (1-to-1 coverage)
    field_results = claims_bundle.get("field_results") or []
    seen_fids: List[str] = []
    for idx, fr in enumerate(field_results, start=1):
        fid = str(fr.get("field_id") or f"field_{idx}")
        if fid in seen_fids:
            add_err("DUPLICATE_TARGET_FIELD_ID", fid, f"Duplicate field_id '{fid}' in field_results.")
        seen_fids.append(fid)
        loc = dict(fr.get("source_locator") or {})
        if fr.get("paragraph_id") and not loc.get("paragraph_id"):
            loc["paragraph_id"] = fr["paragraph_id"]
        audit_quant_item(
            item_id=f"field:{fid}",
            status=str(fr.get("status") or ""),
            attribution=str(fr.get("attribution") or "author_own"),
            raw_value=str(fr.get("raw_value") or ""),
            scalar=fr.get("scalar"),
            unit=str(fr.get("units") or fr.get("unit") or ""),
            error_value=str(fr.get("error_value") or ""),
            p_value=str(fr.get("p_value") or ""),
            sample_size=str(fr.get("sample_size") or ""),
            condition=str(fr.get("experimental_condition") or fr.get("condition") or ""),
            loc=loc,
            quote=str(fr.get("verbatim_quote") or ""),
        )

    if expected_field_ids:
        missing_fids = [fid for fid in expected_field_ids if fid not in seen_fids]
        for mf in missing_fids:
            add_err("MISSING_TARGET_FIELD_ID", mf, f"Requested target field_id '{mf}' from target-fields.json is absent from field_results.")
        extra_fids = [fid for fid in seen_fids if fid not in expected_field_ids]
        for ef in extra_fids:
            add_warn("EXTRA_TARGET_FIELD_ID", ef, f"field_id '{ef}' was not listed in target-fields.json.")

    # 3. Audit data_records
    data_records = claims_bundle.get("data_records") or []
    for idx, rec in enumerate(data_records, start=1):
        did = str(rec.get("data_id") or f"DAT_{idx:03d}")
        audit_quant_item(
            item_id=did,
            status=str(rec.get("status") or ""),
            attribution=str(rec.get("attribution") or "author_own"),
            raw_value=str(rec.get("raw_value") or ""),
            scalar=rec.get("numeric_value"),
            unit=str(rec.get("unit") or ""),
            error_value=str(rec.get("error_value") or ""),
            p_value=str(rec.get("p_value") or ""),
            sample_size=str(rec.get("sample_size") or ""),
            condition=str(rec.get("condition") or ""),
            loc=rec.get("source_locator") or {},
            quote=str(rec.get("verbatim_quote") or ""),
        )

    # 4. Audit claims (locators, quotes, attribution firewall, epistemic hedging, conditions)
    for idx, clm in enumerate(claims_bundle.get("claims") or [], start=1):
        cid = str(clm.get("claim_id") or f"CLM_{idx:03d}")
        stance = str(clm.get("claim_stance") or "")
        strength = str(clm.get("epistemic_strength") or "")
        ev_list = clm.get("evidence") or []
        if not ev_list:
            add_err("CLAIM_MISSING_EVIDENCE", cid, "Claim has empty evidence list; every claim must cite verbatim provenance.")
            continue
        any_condition_in_source = None
        for ev in ev_list:
            loc = ev.get("source_locator") or {}
            quote = str(ev.get("verbatim_quote") or "")
            corpus, para_obj, _, _, _ = audit_locator(loc, quote, cid, require_locator=True)
            probe = quote or (para_obj.get("text", "") if para_obj else corpus)
            if not probe:
                continue
            if stance == "author_finding":
                if RE_CITED_PRIOR_CLAUSE.search(probe) and not RE_AUTHOR_OWN_CLAUSE.search(probe):
                    add_err(
                        "CITED_WORK_PROMOTED_TO_AUTHOR_FINDING",
                        cid,
                        f"Claim marked claim_stance='author_finding', but supporting quote cites prior work: '{probe[:180]}'",
                    )
                if strength == "definitive" and RE_HEDGING_CUE.search(probe):
                    add_err(
                        "HEDGED_CLAIM_OVERSTATED",
                        cid,
                        f"Claim marked epistemic_strength='definitive', but supporting quote contains hedging/speculative wording: '{probe[:180]}'",
                    )
            m_cond = RE_EXPLICIT_CONDITION.search(probe)
            if m_cond and any_condition_in_source is None:
                any_condition_in_source = m_cond.group(0)
        if stance == "author_finding" and any_condition_in_source and not (clm.get("conditions") or []):
            add_err(
                "DROPPED_EXPERIMENTAL_CONDITION",
                cid,
                f"Author finding evidence states explicit condition '{any_condition_in_source}', but claim.conditions is empty.",
            )

    # 5. Audit CSV hygiene and JSON/CSV consistency
    csv_summary: Dict[str, Any] = {"checked": False}
    if csv_path is not None:
        if not csv_path.is_file():
            add_err("MISSING_CSV_FILE", str(csv_path), f"Expected CSV output not found: {csv_path}")
        else:
            raw_bytes = csv_path.read_bytes()
            if b"\x00" in raw_bytes:
                add_err("CSV_BINARY_NUL", str(csv_path), "CSV contains NUL bytes.")
            try:
                csv_text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                add_err("CSV_ENCODING_ERROR", str(csv_path), f"CSV is not valid UTF-8: {exc}")
                csv_text = ""
            if csv_text:
                rows = list(csv.reader(io.StringIO(csv_text)))
                if not rows:
                    add_err("CSV_EMPTY", str(csv_path), "CSV has no header row.")
                else:
                    hdr = rows[0]
                    expected_ncols = len(hdr)
                    data_rows = rows[1:]
                    csv_summary = {"checked": True, "columns": expected_ncols, "row_count": len(data_rows)}
                    for r_i, row in enumerate(data_rows, start=2):
                        if len(row) != expected_ncols:
                            add_err(
                                "CSV_DELIMITER_OR_COLUMN_DEFECT",
                                f"csv:line_{r_i}",
                                f"Row {r_i} has {len(row)} columns, expected {expected_ncols}.",
                            )
                        for c_i, cell in enumerate(row):
                            if cell.strip().lower() in FORBIDDEN_CSV_TOKENS:
                                col_name = hdr[c_i] if c_i < len(hdr) else f"col_{c_i}"
                                add_err(
                                    "CSV_FORBIDDEN_NAN_OR_NULL",
                                    f"csv:line_{r_i}:{col_name}",
                                    f"Forbidden literal '{cell}' found in CSV cell (use empty string or explicit [NOT_REPORTED]).",
                                )
                    if len(data_rows) != len(data_records):
                        add_err(
                            "CSV_JSON_COUNT_MISMATCH",
                            "extracted_data.csv",
                            f"CSV has {len(data_rows)} data rows, while claims_and_data.json has {len(data_records)} data_records.",
                        )

    # 6. Check unacknowledged index-level conflicts
    idx_hints = source_index.get("cross_source_conflict_hints") or []
    reported_conflicts = claims_bundle.get("conflicts") or []
    has_conflict_status = any(fr.get("status") == "source_conflict" for fr in field_results) or any(
        r.get("status") == "source_conflict" for r in data_records
    )
    if idx_hints and not reported_conflicts and not has_conflict_status:
        add_warn(
            "UNACKNOWLEDGED_CONFLICT_HINT",
            "conflicts",
            f"source_index flagged {len(idx_hints)} text-vs-table numeric discrepancy hint(s), but conflicts list is empty.",
        )

    passed = len(errors) == 0
    return {
        "schema_version": "1.0.0",
        "verified_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "PASS" if passed else "FAIL",
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checked_counts": {
            "field_results": len(field_results),
            "expected_target_fields": len(expected_field_ids),
            "claims": len(claims_bundle.get("claims") or []),
            "data_records": len(data_records),
            "csv": csv_summary,
        },
        "errors": errors,
        "warnings": warnings,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Independent strict grounding & Harbor contract verifier.")
    ap.add_argument("--source-index", required=True, help="Path to /app/work/source_index.json.")
    ap.add_argument("--case-json", default=None, help="Path to /input/case.json.")
    ap.add_argument("--target-fields", default=None, help="Optional override path to /input/target-fields.json.")
    ap.add_argument("--claims-json", required=True, help="Path to /app/output/claims_and_data.json.")
    ap.add_argument("--csv", default=None, help="Path to /app/output/extracted_data.csv.")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--out-audit", default=None, help="Output path for verification_audit.json.")
    ap.add_argument("--no-strict", action="store_true", help="Exit 0 even if errors are detected.")
    args = ap.parse_args()

    source_index = json.loads(Path(args.source_index).read_text(encoding="utf-8"))
    claims_bundle = json.loads(Path(args.claims_json).read_text(encoding="utf-8"))

    case_json = None
    if args.case_json and Path(args.case_json).is_file():
        case_json = json.loads(Path(args.case_json).read_text(encoding="utf-8"))

    result_json = None
    if args.result_json and Path(args.result_json).is_file():
        result_json = json.loads(Path(args.result_json).read_text(encoding="utf-8"))

    tf_path: Optional[Path] = Path(args.target_fields) if args.target_fields else None
    if tf_path is None and args.case_json:
        cand = Path(args.case_json).parent / "target-fields.json"
        if cand.is_file():
            tf_path = cand
    expected_fids = load_target_field_ids(source_index, tf_path)

    csv_path = Path(args.csv) if args.csv else None

    report = verify_all(
        source_index=source_index,
        case_json=case_json,
        claims_bundle=claims_bundle,
        result_json=result_json,
        csv_path=csv_path,
        expected_field_ids=expected_fids,
    )

    if args.out_audit:
        oa = Path(args.out_audit)
        oa.parent.mkdir(parents=True, exist_ok=True)
        oa.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(
        f"[extraction_grounding_verify] {report['status']} | "
        f"errors={report['error_count']} warnings={report['warning_count']} "
        f"(fields={report['checked_counts']['field_results']}/{report['checked_counts']['expected_target_fields']}, "
        f"claims={report['checked_counts']['claims']}, records={report['checked_counts']['data_records']})"
    )
    for err in report["errors"][:20]:
        print(f"  ERROR [{err['code']}] ({err['item_id']}): {err['detail']}")
    for warn in report["warnings"][:10]:
        print(f"  WARN  [{warn['code']}] ({warn['item_id']}): {warn['detail']}")

    if report["error_count"] > 0 and not args.no_strict:
        sys.exit(2)


if __name__ == "__main__":
    main()
