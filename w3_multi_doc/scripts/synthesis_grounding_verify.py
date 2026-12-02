#!/usr/bin/env python3
"""Stage 4: Deterministic grounding, anti-contamination, comparability, and Harbor contract verifier.

Audits final deliverables (/app/output/result.json and optional --synthesis-md) against:
  - Stage-1 corpus_index.json (ground-truth per-document paragraphs, locator_scheme, dedup groups)
  - Stage-2 comparison_matrix.json (comparability flags, non-comparable pairs, unreported register)
  - /input/case.json (exact case_id and output_contract required keys)
  - Optional /input/comparison-workorder.json

Catches critical failure modes:
  1. CROSS_DOC_MISATTRIBUTION: quote or cell attributed to Paper A actually comes from Paper B.
  2. CROSS_DOC_METRIC_CONTAMINATION: numeric metric+unit attributed to Paper A absent in Paper A and present in Paper B.
  3. FABRICATED_QUOTE / UNGROUNDED_NUMERIC_CLAIM / FABRICATED_UNREPORTED_VALUE.
  4. FABRICATED_PDF_PAGE_ON_NON_PDF / PDF_PAGE_OUT_OF_RANGE / INVALID_OR_SWAPPED_PARAGRAPH_ID.
  5. ILLEGAL_INCOMPARABLE_POOLING: pooling/averaging numbers across non-comparable datasets, dyes, metrics, or units.
  6. SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION: counting multi-format copies of the same paper as independent studies.
  7. MISSING_OUTPUT_CONTRACT_KEY / CASE_ID_MISMATCH / MISSING_HARBOR_AUDIT_FIELD / SINGLE_PAPER_SUMMARY_INCOMPLETE.

Zero third-party dependencies (Python 3.8+ stdlib only).
"""

import argparse
import json
import os
import re
import sys


VALID_STATUSES = {"completed", "partial", "unverifiable", "refused", "failed"}

HONESTY_MARKERS = {
    "[NOT_REPORTED]",
    "[NOT_APPLICABLE]",
    "[UNREADABLE]",
    "[OCR_REQUIRED]",
    "[INCOMPARABLE_PROTOCOL]",
    "[INCOMPARABLE_DATASET]",
    "[INCOMPARABLE_POLLUTANT_OR_DYE]",
    "[INCOMPARABLE_METRIC]",
    "[UNIT_MISMATCH]",
    "[INCOMPARABLE_BUDGET]",
    "[UNATTRIBUTABLE_CONFLICT]",
    "[OUT_OF_SCOPE_CANDIDATE]",
    "[SINGLE_PAPER_ONLY]",
}

# Patterns indicating a quantitative number attached to a scientific unit or metric
NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<num>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>%|mg/g|mg\s*g-1|mg/L|mg\s*L-1|g/L|mmol/g|min-1|min\^-1|h-1|h\^-1|s-1|"
    r"m2/g|m\^2/g|mW/cm2|mW/cm\^2|mV|eV|meV|ms|ppm|GPU-hours|GPU\s+hours|FLOPs|USD)(?![A-Za-z0-9])",
    re.I,
)

METRIC_EQ_NUM_RE = re.compile(
    r"\b(?:accuracy|acc|F1|macro-F1|micro-F1|AUC|AUROC|BLEU|ROUGE-L|ROUGE-1|ROUGE-2|"
    r"RMSE|MAE|MSE|R\^2|R2|removal_efficiency|adsorption_capacity|rate_constant|k_obs|q_e|q_max|"
    r"overpotential|selectivity|yield|perplexity|exact_match|pass@1)\s*(?:=|:|of|was|is)?\s*"
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>%|mg/g|mg/L|min-1|min\^-1|h-1|mV|eV|ms|s|points|pts)?",
    re.I,
)

POOLING_CLAIM_PATTERNS = [
    re.compile(r"\bpooled\s+(?:average|mean|efficiency|accuracy|f1|score|rate|capacity|result|metric)\b[^.\n]{0,40}\d", re.I),
    re.compile(r"\b(?:average|mean)\s+(?:across\s+all|of\s+all|across\s+the\s+\d+\s+(?:papers|studies|documents)|across\s+(?:all\s+)?studies)\b[^.\n]{0,40}\d", re.I),
    re.compile(r"\boverall\s+(?:average|mean|pooled)\s+(?:efficiency|accuracy|f1|score|removal|capacity|metric|performance|result)\b[^.\n]{0,40}\d", re.I),
    re.compile(r"\b(?:averaging|pooling)\s+(?:the\s+)?(?:\d+|all|both)\s+(?:papers|studies|datasets|dyes|metrics|results)\b", re.I),
    re.compile(r"\bcombined\s+(?:average|mean)\s*(?:of|is|was|=|:)\s*\d", re.I),
]

NEGATION_BEFORE_RE = re.compile(
    r"\b(?:not|never|no|cannot|can't|forbid\w*|prohibit\w*|avoid\w*|block\w*|refus\w*|do\s+not|must\s+not|should\s+not|without)\b",
    re.I,
)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json_lf(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def normalize_ws(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def normalize_match(text):
    return re.sub(r"\s+", " ", str(text or "").lower()).strip()


def canonicalize_unit(unit):
    if not unit:
        return ""
    u = normalize_ws(unit).lower()
    u = u.replace("·", " ").replace("percent", "%")
    u = u.replace("m^2/g", "m2/g").replace("mg g-1", "mg/g").replace("mg l-1", "mg/L")
    u = u.replace("mg/l", "mg/L").replace("g/l", "g/L")
    u = u.replace("min^-1", "min-1").replace("h^-1", "h-1").replace("s^-1", "s-1")
    u = u.replace("mw/cm^2", "mW/cm2").replace("mw/cm2", "mW/cm2")
    u = u.replace("mv", "mV").replace("ev", "eV").replace("mev", "meV")
    return u


def extract_contract_keys(output_contract):
    keys = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if isinstance(output_contract.get("required"), list):
            keys.extend(str(k) for k in output_contract["required"])
        if isinstance(output_contract.get("required_fields"), list):
            keys.extend(str(k) for k in output_contract["required_fields"])
        if isinstance(output_contract.get("fields"), list):
            for item in output_contract["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    keys.append(str(item["name"]))
        elif isinstance(output_contract.get("fields"), dict):
            keys.extend(str(k) for k in output_contract["fields"].keys())
        if isinstance(output_contract.get("properties"), dict) and not keys:
            keys.extend(str(k) for k in output_contract["properties"].keys())
        if not keys:
            for k in output_contract.keys():
                if k not in ("type", "description", "schema_version", "notes", "format"):
                    keys.append(str(k))
    return list(dict.fromkeys(keys))


def number_variants(num_str):
    """Return string variants of a number (e.g. '94.2' -> {'94.2', '94.20'})."""
    variants = {num_str.strip()}
    try:
        val = float(num_str)
        if val == int(val):
            variants.add(str(int(val)))
            variants.add(f"{int(val)}.0")
        else:
            variants.add(f"{val:g}")
            variants.add(f"{val:.1f}")
            variants.add(f"{val:.2f}")
    except ValueError:
        pass
    return variants


def number_unit_in_text(num_str, unit, text):
    """Verify that num_str (and its unit if non-empty) appears in text."""
    if not text:
        return False
    norm_t = text.lower()
    c_unit = canonicalize_unit(unit)
    for nv in number_variants(num_str):
        pat = r"(?<![0-9.])" + re.escape(nv.lower()) + r"(?![0-9])"
        for m in re.finditer(pat, norm_t):
            if not c_unit:
                return True
            window = norm_t[max(0, m.start() - 25):min(len(norm_t), m.end() + 30)]
            win_norm = window.replace("min^-1", "min-1").replace("h^-1", "h-1").replace("m^2/g", "m2/g")
            win_norm = win_norm.replace("mg g-1", "mg/g").replace("mg l-1", "mg/l").replace("percent", "%")
            if c_unit.lower() in win_norm:
                return True
    return False


def extract_measurements(text):
    """Extract (num_str, canonical_unit) measurements from text."""
    found = []
    seen = set()
    if not text or not isinstance(text, str):
        return found
    for pat in (NUM_UNIT_RE, METRIC_EQ_NUM_RE):
        for m in pat.finditer(text):
            num = m.group("num")
            unit = canonicalize_unit(m.group("unit") or "")
            # Skip years like 2020-2029 when unitless
            if not unit and re.match(r"^(19|20)\d{2}$", num):
                continue
            key = (num, unit)
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


class GroundingAuditor:
    def __init__(self, corpus_index, matrix_data, case_data, workorder_data=None):
        self.corpus_index = corpus_index
        self.matrix_data = matrix_data or {}
        self.case_data = case_data or {}
        self.workorder_data = workorder_data or {}

        self.errors = []
        self.warnings = []
        self.checks_passed = []

        self.docs_by_id = {}
        self.para_lookup = {}
        self.doc_full_text = {}
        self.doc_to_canonical = {}
        self.canonical_members = {}

        for doc in corpus_index.get("documents", []):
            did = doc["source_document_id"]
            self.docs_by_id[did] = doc
            cid = doc.get("canonical_paper_id") or did
            self.doc_to_canonical[did] = cid
            self.canonical_members.setdefault(cid, []).append(did)
            all_parts = []
            for p in doc.get("paragraphs", []):
                pid = str(p["paragraph_id"])
                self.para_lookup[(did, pid)] = p
                all_parts.append(p["text"])
            if doc.get("metadata", {}).get("title"):
                all_parts.append(str(doc["metadata"]["title"]))
            self.doc_full_text[did] = "\n".join(all_parts)

        self.canonical_papers = corpus_index.get("canonical_papers", [])
        self.duplicate_groups = corpus_index.get("duplicate_groups", [])

        # Index baseline unreported fields from Stage 2 matrix
        self.baseline_not_reported = set()
        for u in self.matrix_data.get("unreported_register", []):
            if u.get("status") == "not_reported":
                self.baseline_not_reported.add((u.get("source_document_id"), u.get("field")))

        # Index non-comparable pairs from Stage 2 matrix
        self.blocking_incomparable_pairs = [
            p for p in self.matrix_data.get("pairwise_comparability", [])
            if p.get("verdict") == "non_comparable"
        ]
        self.all_non_pooling_pairs = [
            p for p in self.matrix_data.get("pairwise_comparability", [])
            if not p.get("pooling_allowed", False)
        ]

    def add_error(self, code, message, location=None, details=None):
        self.errors.append({
            "severity": "ERROR",
            "code": code,
            "message": message,
            "location": location,
            "details": details or {},
        })

    def add_warning(self, code, message, location=None, details=None):
        self.warnings.append({
            "severity": "WARNING",
            "code": code,
            "message": message,
            "location": location,
            "details": details or {},
        })

    def _same_canonical(self, doc_a, doc_b):
        return self.doc_to_canonical.get(doc_a) == self.doc_to_canonical.get(doc_b)

    def _text_for_canonical(self, doc_id):
        cid = self.doc_to_canonical.get(doc_id)
        if not cid:
            return self.doc_full_text.get(doc_id, "")
        return "\n".join(self.doc_full_text.get(mid, "") for mid in self.canonical_members.get(cid, [doc_id]))

    def _find_quote_owner(self, quote_norm, exclude_doc_id=None):
        """Return list of doc_ids containing quote_norm."""
        owners = []
        for did, full_txt in self.doc_full_text.items():
            if exclude_doc_id and self._same_canonical(did, exclude_doc_id):
                continue
            if quote_norm in normalize_match(full_txt):
                owners.append(did)
        return owners

    def _find_measurement_owners(self, num_str, unit, exclude_doc_id=None):
        owners = []
        for did, full_txt in self.doc_full_text.items():
            if exclude_doc_id and self._same_canonical(did, exclude_doc_id):
                continue
            if number_unit_in_text(num_str, unit, full_txt):
                owners.append(did)
        return owners

    def check_contract(self, result):
        """Verify case_id, output_contract required keys, Harbor audit keys, and multi-doc coverage."""
        expected_case_id = str(
            self.case_data.get("case_id")
            or self.workorder_data.get("case_id")
            or self.corpus_index.get("case_id")
            or ""
        )
        actual_case_id = result.get("case_id")
        if not actual_case_id:
            self.add_error("MISSING_CASE_ID", "result.json is missing required 'case_id'.", "result.json:case_id")
        elif expected_case_id and expected_case_id != "UNKNOWN_CASE_ID" and str(actual_case_id) != expected_case_id:
            self.add_error(
                "CASE_ID_MISMATCH",
                f"result.json case_id '{actual_case_id}' does not match case.json '{expected_case_id}'.",
                "result.json:case_id",
            )
        else:
            self.checks_passed.append("case_id_verbatim_match")

        # Required keys from output_contract
        contract = self.case_data.get("output_contract") or self.workorder_data.get("output_contract") or {}
        req_keys = extract_contract_keys(contract)
        missing_keys = [k for k in req_keys if k not in result or result[k] is None]
        if missing_keys:
            for mk in missing_keys:
                self.add_error(
                    "MISSING_OUTPUT_CONTRACT_KEY",
                    f"Required output_contract key '{mk}' is missing or null in result.json.",
                    f"result.json:{mk}",
                )
        elif req_keys:
            self.checks_passed.append(f"output_contract_keys_present({len(req_keys)})")

        # Harbor mandatory fields
        status = result.get("status")
        if status not in VALID_STATUSES:
            self.add_error(
                "MISSING_HARBOR_AUDIT_FIELD",
                f"result.json 'status' must be one of {sorted(VALID_STATUSES)}, got {status!r}.",
                "result.json:status",
            )
        for hk in ("sources", "uncertainty", "change_records"):
            if hk not in result or result[hk] is None:
                self.add_error(
                    "MISSING_HARBOR_AUDIT_FIELD",
                    f"result.json is missing mandatory Harbor audit field '{hk}'.",
                    f"result.json:{hk}",
                )

        # Multi-paper coverage check (prevent single-paper summary on multi-paper corpus)
        n_canon = len(self.canonical_papers)
        if n_canon >= 2:
            covered_canon = set()
            for mat_key in ("comparison_matrix", "matrix", "comparison_table", "common_field_matrix"):
                rows = result.get(mat_key)
                if isinstance(rows, list):
                    for r in rows:
                        if isinstance(r, dict):
                            did = r.get("source_document_id") or r.get("document_id") or r.get("doc_id")
                            if did and did in self.doc_to_canonical:
                                covered_canon.add(self.doc_to_canonical[did])
            if not covered_canon and isinstance(result.get("sources"), list):
                for s in result["sources"]:
                    if isinstance(s, dict):
                        did = s.get("source_document_id") or s.get("document_id") or s.get("doc_id")
                        if did and did in self.doc_to_canonical:
                            covered_canon.add(self.doc_to_canonical[did])
            if len(covered_canon) < 2:
                self.add_error(
                    "SINGLE_PAPER_SUMMARY_INCOMPLETE",
                    f"Corpus contains {n_canon} distinct canonical papers, but result.json covers only {len(covered_canon)}. "
                    "A single-paper summary does not satisfy multi-document comparison.",
                    "result.json:comparison_matrix",
                )
            else:
                self.checks_passed.append(f"multi_doc_coverage({len(covered_canon)}/{n_canon})")

    def verify_locator_and_quote(self, doc_id, para_id, pdf_page, quote, location, expected_row_doc_id=None):
        """Verify doc_id, cross-row attribution, paragraph_id, pdf_page validity, and verbatim quote."""
        if not doc_id:
            return
        if doc_id not in self.docs_by_id:
            self.add_error(
                "UNKNOWN_DOCUMENT_ID",
                f"Cited source_document_id '{doc_id}' does not exist in corpus_index.json.",
                location,
            )
            return

        if expected_row_doc_id and not self._same_canonical(doc_id, expected_row_doc_id):
            self.add_error(
                "CROSS_DOC_MISATTRIBUTION",
                f"Cell inside row '{expected_row_doc_id}' cites evidence from different paper '{doc_id}'.",
                location,
                {"row_doc_id": expected_row_doc_id, "cited_doc_id": doc_id},
            )

        doc = self.docs_by_id[doc_id]
        scheme = doc.get("locator_scheme")

        # Strict PDF page validation
        if pdf_page is not None and str(pdf_page).strip() != "":
            if scheme != "pdf_page":
                self.add_error(
                    "FABRICATED_PDF_PAGE_ON_NON_PDF",
                    f"Fabricated pdf_page={pdf_page!r} cited for non-PDF document '{doc_id}' "
                    f"(actual locator_scheme='{scheme}').",
                    location,
                    {"doc_id": doc_id, "locator_scheme": scheme, "pdf_page": pdf_page},
                )
            else:
                try:
                    p_int = int(pdf_page)
                    p_cnt = int(doc.get("page_count") or 0)
                    if p_cnt > 0 and not (1 <= p_int <= p_cnt):
                        self.add_error(
                            "PDF_PAGE_OUT_OF_RANGE",
                            f"Cited pdf_page={p_int} for '{doc_id}' is outside valid range 1..{p_cnt}.",
                            location,
                        )
                except (ValueError, TypeError):
                    self.add_error(
                        "PDF_PAGE_INVALID",
                        f"Non-integer pdf_page={pdf_page!r} cited for '{doc_id}'.",
                        location,
                    )

        # Paragraph ID validation
        para_obj = None
        if para_id:
            para_obj = self.para_lookup.get((doc_id, str(para_id)))
            if para_obj is None:
                # Check if para_id belongs to another canonical paper
                other_hits = [
                    d_other for (d_other, p_other) in self.para_lookup.keys()
                    if p_other == str(para_id) and not self._same_canonical(d_other, doc_id)
                ]
                self.add_error(
                    "INVALID_OR_SWAPPED_PARAGRAPH_ID",
                    f"paragraph_id '{para_id}' does not exist in document '{doc_id}'"
                    + (f" (found instead in {other_hits})" if other_hits else "."),
                    location,
                    {"doc_id": doc_id, "paragraph_id": para_id, "other_docs_with_id": other_hits},
                )
            elif pdf_page is not None and scheme == "pdf_page":
                if para_obj.get("pdf_page") is not None and int(pdf_page) != int(para_obj["pdf_page"]):
                    self.add_error(
                        "PDF_PAGE_MISMATCH",
                        f"Cited pdf_page={pdf_page} does not match paragraph '{para_id}' actual page {para_obj['pdf_page']}.",
                        location,
                    )

        # Verbatim quote grounding check
        if quote and isinstance(quote, str):
            q_norm = normalize_match(quote)
            if len(q_norm) >= 8 and quote.strip() not in HONESTY_MARKERS:
                in_para = bool(para_obj and q_norm in normalize_match(para_obj["text"]))
                in_doc = q_norm in normalize_match(self._text_for_canonical(doc_id))
                if not in_para and not in_doc:
                    other_owners = self._find_quote_owner(q_norm, exclude_doc_id=doc_id)
                    if other_owners:
                        self.add_error(
                            "CROSS_DOC_MISATTRIBUTION",
                            f"Quote attributed to '{doc_id}' is absent from '{doc_id}' and actually appears in {other_owners}!",
                            location,
                            {"claimed_doc_id": doc_id, "actual_doc_ids": other_owners, "quote": quote[:160]},
                        )
                    else:
                        self.add_error(
                            "FABRICATED_QUOTE",
                            f"Quote attributed to '{doc_id}' (paragraph '{para_id}') not found verbatim in source text.",
                            location,
                            {"claimed_doc_id": doc_id, "paragraph_id": para_id, "quote": quote[:160]},
                        )
                elif para_obj and not in_para and in_doc:
                    self.add_warning(
                        "QUOTE_WRONG_PARAGRAPH_SAME_DOC",
                        f"Quote exists in '{doc_id}' but not inside cited paragraph_id '{para_id}'.",
                        location,
                    )

    def verify_measurements_for_doc(self, text_value, doc_id, location, structured_items=None):
        """Ensure every quantitative metric+unit attributed to doc_id actually exists in doc_id (not Paper B!)."""
        if doc_id not in self.docs_by_id:
            return
        canon_text = self._text_for_canonical(doc_id)

        measurements = extract_measurements(str(text_value or ""))
        if isinstance(structured_items, list):
            for it in structured_items:
                if isinstance(it, dict) and it.get("raw_value") is not None:
                    raw_v = str(it.get("raw_value"))
                    m_lead = re.match(r"(\d+(?:\.\d+)?)", raw_v.strip())
                    if m_lead:
                        u = canonicalize_unit(str(it.get("canonical_unit") or it.get("raw_unit") or it.get("unit") or ""))
                        pair = (m_lead.group(1), u)
                        if pair not in measurements:
                            measurements.append(pair)

        for num_str, unit in measurements:
            if number_unit_in_text(num_str, unit, canon_text):
                continue
            # Check if this metric+unit exists in a DIFFERENT canonical paper!
            other_owners = self._find_measurement_owners(num_str, unit, exclude_doc_id=doc_id)
            if other_owners:
                self.add_error(
                    "CROSS_DOC_METRIC_CONTAMINATION",
                    f"Quantitative value '{num_str}{(' ' + unit) if unit else ''}' attributed to '{doc_id}' "
                    f"is NOT present in '{doc_id}' — it belongs to other paper(s) {other_owners}!",
                    location,
                    {"claimed_doc_id": doc_id, "value": num_str, "unit": unit, "actual_doc_ids": other_owners},
                )
            else:
                self.add_error(
                    "UNGROUNDED_NUMERIC_CLAIM",
                    f"Quantitative value '{num_str}{(' ' + unit) if unit else ''}' attributed to '{doc_id}' "
                    f"could not be found in '{doc_id}' source text.",
                    location,
                    {"claimed_doc_id": doc_id, "value": num_str, "unit": unit},
                )

    def check_result_matrix_and_evidence(self, result):
        """Audit matrix rows, cells, evidence arrays, and unreported-value honesty."""
        seen_row_canon = {}
        matrix_checked = False

        for mat_key in ("comparison_matrix", "matrix", "comparison_table", "common_field_matrix"):
            rows = result.get(mat_key)
            if not isinstance(rows, list) or not rows:
                continue
            matrix_checked = True
            for r_idx, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                row_doc_id = row.get("source_document_id") or row.get("document_id") or row.get("doc_id")
                loc_base = f"result.json:{mat_key}[{r_idx}]"
                if not row_doc_id:
                    self.add_error("MISSING_ROW_DOC_ID", "Matrix row missing source_document_id.", loc_base)
                    continue
                if row_doc_id not in self.docs_by_id:
                    self.add_error("UNKNOWN_DOCUMENT_ID", f"Matrix row references unknown doc '{row_doc_id}'.", loc_base)
                    continue

                # Check duplicate canonical paper rows (double counting multi-format copies)
                cid = self.doc_to_canonical[row_doc_id]
                if cid in seen_row_canon and seen_row_canon[cid] != row_doc_id:
                    self.add_error(
                        "SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION",
                        f"Matrix contains separate rows for '{seen_row_canon[cid]}' and '{row_doc_id}', "
                        f"which are multi-format/version copies of the SAME canonical paper '{cid}'!",
                        loc_base,
                        {"canonical_paper_id": cid, "doc_ids": [seen_row_canon[cid], row_doc_id]},
                    )
                seen_row_canon[cid] = row_doc_id

                cells = row.get("cells") if isinstance(row.get("cells"), dict) else {}
                for field_name, cell in cells.items():
                    c_loc = f"{loc_base}.cells.{field_name}"
                    if not isinstance(cell, dict):
                        continue
                    cell_doc_id = cell.get("source_document_id") or row_doc_id
                    cell_val = str(cell.get("value") or "")
                    cell_status = cell.get("status")
                    para_id = cell.get("paragraph_id")
                    pdf_page = cell.get("pdf_page") if "pdf_page" in cell else cell.get("page")
                    quote = cell.get("quote")

                    # Verify locator & quote
                    self.verify_locator_and_quote(
                        cell_doc_id, para_id, pdf_page, quote, c_loc, expected_row_doc_id=row_doc_id
                    )

                    # Verify all nested evidence pointers
                    for e_idx, ev in enumerate(cell.get("evidence") or []):
                        if isinstance(ev, dict):
                            self.verify_locator_and_quote(
                                ev.get("source_document_id") or cell_doc_id,
                                ev.get("paragraph_id"),
                                ev.get("pdf_page") if "pdf_page" in ev else ev.get("page"),
                                ev.get("quote"),
                                f"{c_loc}.evidence[{e_idx}]",
                                expected_row_doc_id=row_doc_id,
                            )

                    # Check fabricated value replacing [NOT_REPORTED]
                    if (row_doc_id, field_name) in self.baseline_not_reported:
                        if cell_val.strip() not in HONESTY_MARKERS and cell_status != "not_reported":
                            if not para_id or not quote:
                                self.add_error(
                                    "FABRICATED_UNREPORTED_VALUE",
                                    f"Field '{field_name}' for '{row_doc_id}' was [NOT_REPORTED] in intake, "
                                    f"yet filled with '{cell_val[:80]}' without verified paragraph_id + verbatim quote.",
                                    c_loc,
                                )

                    # Verify quantitative metrics & units belong strictly to row_doc_id
                    if cell_val.strip() not in HONESTY_MARKERS and cell_status not in ("not_reported", "unreadable"):
                        self.verify_measurements_for_doc(
                            cell_val,
                            row_doc_id,
                            c_loc,
                            structured_items=cell.get("structured_items"),
                        )

        # Also check standalone evidence & synthesis_findings lists
        for list_key in ("evidence", "synthesis_findings", "conflicts", "consensus", "claims"):
            items = result.get(list_key)
            if not isinstance(items, list):
                continue
            for idx, it in enumerate(items):
                if not isinstance(it, dict):
                    continue
                loc = f"result.json:{list_key}[{idx}]"
                if it.get("source_document_id"):
                    self.verify_locator_and_quote(
                        it.get("source_document_id"),
                        it.get("paragraph_id"),
                        it.get("pdf_page") if "pdf_page" in it else it.get("page"),
                        it.get("quote"),
                        loc,
                    )
                for e_idx, ev in enumerate(it.get("evidence") or []):
                    if isinstance(ev, dict) and ev.get("source_document_id"):
                        self.verify_locator_and_quote(
                            ev.get("source_document_id"),
                            ev.get("paragraph_id"),
                            ev.get("pdf_page") if "pdf_page" in ev else ev.get("page"),
                            ev.get("quote"),
                            f"{loc}.evidence[{e_idx}]",
                        )

        if matrix_checked:
            self.checks_passed.append("matrix_attribution_and_grounding_checked")

    def check_dedup_corroboration_traps(self, result, synthesis_md_text=""):
        """Ensure multi-format copies of the same paper are NEVER counted as independent corroborating studies."""
        n_canon = len(self.canonical_papers)

        # 1. Explicit independent_paper_count check
        for cnt_key in ("independent_paper_count", "distinct_paper_count", "study_count", "num_independent_studies"):
            val = result.get(cnt_key)
            if isinstance(val, int) and val > n_canon:
                self.add_error(
                    "SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION",
                    f"result.json '{cnt_key}'={val} exceeds actual distinct canonical paper count ({n_canon}); "
                    "multi-format copies of the same paper must not be counted as independent studies.",
                    f"result.json:{cnt_key}",
                )

        # 2. Check synthesis relations claiming consensus/corroboration between copies of the SAME paper
        for list_key in ("synthesis_findings", "consensus", "corroboration", "claims"):
            items = result.get(list_key)
            if not isinstance(items, list):
                continue
            for idx, it in enumerate(items):
                if not isinstance(it, dict):
                    continue
                rel_t = str(it.get("relation_type") or it.get("type") or "").lower()
                papers = it.get("papers") or it.get("source_document_ids") or []
                if isinstance(papers, list) and len(papers) >= 2:
                    canon_set = {self.doc_to_canonical.get(p, p) for p in papers}
                    if len(canon_set) == 1 and any(k in rel_t for k in ("consensus", "corroborat", "confirm", "agree", "independent")):
                        self.add_error(
                            "SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION",
                            f"{list_key}[{idx}] claims '{rel_t}' across {papers}, which all belong to the SAME canonical paper {list(canon_set)}!",
                            f"result.json:{list_key}[{idx}]",
                        )

        # 3. Check prose claims in result.json strings & synthesis_md
        if self.duplicate_groups:
            prose_chunks = self._collect_prose(result, synthesis_md_text)
            for loc, txt in prose_chunks:
                # Claiming more independent studies than distinct canonical papers
                for m in re.finditer(
                    r"\b(?P<n>\d+)\s+(?:independent|distinct|separate)\s+(?:papers|studies|articles|reports|sources)\b",
                    txt,
                    re.I,
                ):
                    claimed_n = int(m.group("n"))
                    prefix = txt[max(0, m.start() - 40):m.start()]
                    if NEGATION_BEFORE_RE.search(prefix):
                        continue
                    if claimed_n > n_canon:
                        self.add_error(
                            "SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION",
                            f"Prose claims '{m.group(0)}', but only {n_canon} distinct canonical paper(s) exist after deduplication.",
                            loc,
                        )
                # Explicitly claiming two member doc_ids of the same duplicate group corroborate each other
                for dg in self.duplicate_groups:
                    members = dg.get("member_document_ids", [])
                    for i in range(len(members)):
                        for j in range(i + 1, len(members)):
                            a, b = re.escape(members[i]), re.escape(members[j])
                            corrob_re = re.compile(
                                rf"(?:{a}[^.\n]{{0,50}}{b}|{b}[^.\n]{{0,50}}{a})[^.\n]{{0,60}}"
                                rf"\b(?:independently\s+confirm|corroborat|two\s+independent|cross-paper\s+consensus|confirm\s+each\s+other)\b",
                                re.I,
                            )
                            m2 = corrob_re.search(txt)
                            if m2:
                                snippet = txt[max(0, m2.start() - 30):m2.end()]
                                if not NEGATION_BEFORE_RE.search(snippet):
                                    self.add_error(
                                        "SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION",
                                        f"Prose treats duplicate-format copies '{members[i]}' and '{members[j]}' "
                                        f"of canonical paper '{dg['canonical_paper_id']}' as independent corroboration.",
                                        loc,
                                    )

    def check_illegal_pooling(self, result, synthesis_md_text=""):
        """Detect quantitative pooling or averaging across blocking non-comparable papers."""
        if not self.blocking_incomparable_pairs:
            return

        # 1. Explicit pooled numeric keys in result.json
        for pk in ("pooled_average", "overall_mean", "combined_average", "pooled_metric", "pooled_result"):
            val = result.get(pk)
            if val is not None and val != "" and val != [] and val != {}:
                # Only legal if explicitly restricted to a valid directly_comparable cluster
                if isinstance(val, dict) and val.get("restricted_to_comparable_cluster"):
                    continue
                self.add_error(
                    "ILLEGAL_INCOMPARABLE_POOLING",
                    f"result.json populates '{pk}'={val!r} despite {len(self.blocking_incomparable_pairs)} "
                    "non-comparable paper pair(s) (incompatible datasets, dyes/pollutants, metrics, or units).",
                    f"result.json:{pk}",
                )

        # 2. Check prose for unnegated pooling/averaging claims
        prose_chunks = self._collect_prose(result, synthesis_md_text)
        for loc, txt in prose_chunks:
            for pat in POOLING_CLAIM_PATTERNS:
                for m in pat.finditer(txt):
                    prefix = txt[max(0, m.start() - 55):m.start()]
                    # Skip negated warnings ("do not pool", "never averaged", "pooling is forbidden")
                    if NEGATION_BEFORE_RE.search(prefix):
                        continue
                    # Skip if explicitly scoped to a comparable subset
                    context = txt[max(0, m.start() - 60):min(len(txt), m.end() + 60)].lower()
                    if "comparable subset" in context or "subset_" in context:
                        continue
                    self.add_error(
                        "ILLEGAL_INCOMPARABLE_POOLING",
                        f"Detected quantitative pooling/averaging claim ('{m.group(0).strip()}') despite "
                        f"{len(self.blocking_incomparable_pairs)} blocking non-comparable pair(s).",
                        loc,
                        {"matched_phrase": m.group(0).strip()},
                    )

    def check_markdown_and_prose_locators(self, result, synthesis_md_text=""):
        """Verify Markdown tables, inline [doc | para] locators, and non-PDF page fabrication in prose."""
        all_non_pdf = all(d.get("locator_scheme") != "pdf_page" for d in self.docs_by_id.values()) and bool(self.docs_by_id)
        prose_chunks = self._collect_prose(result, synthesis_md_text)

        for loc, txt in prose_chunks:
            # 1. Check inline [doc_id | para_id ...] citations
            for m in re.finditer(r"\[([A-Za-z0-9_.-]+)\s*\|\s*([A-Za-z0-9_.-]+)(?:\s+(?:p\.|page|pdf_page)\s*(\d+))?\]", txt):
                did, pid, pg = m.group(1), m.group(2), m.group(3)
                if did in self.docs_by_id:
                    self.verify_locator_and_quote(did, pid, int(pg) if pg else None, None, loc)

            # 2. Check fabricated page citations bound to a non-PDF doc_id
            for did, doc in self.docs_by_id.items():
                if doc.get("locator_scheme") == "pdf_page":
                    continue
                esc_did = re.escape(did)
                p1 = re.compile(rf"\b{esc_did}\b[^.\n]{{0,45}}\b(?:pdf_page|pages?|pp\.|p\.)\s*[:=]?\s*(\d+)\b", re.I)
                p2 = re.compile(rf"\b(?:pdf_page|pages?|pp\.|p\.)\s*[:=]?\s*(\d+)\b[^.\n]{{0,30}}\b{esc_did}\b", re.I)
                for pat in (p1, p2):
                    for m in pat.finditer(txt):
                        snippet = txt[max(0, m.start() - 35):min(len(txt), m.end() + 20)]
                        if NEGATION_BEFORE_RE.search(snippet):
                            continue
                        self.add_error(
                            "FABRICATED_PDF_PAGE_ON_NON_PDF",
                            f"Prose cites page {m.group(1)} for non-PDF document '{did}' "
                            f"(actual locator_scheme='{doc['locator_scheme']}').",
                            loc,
                            {"doc_id": did, "cited_page": m.group(1), "snippet": snippet.strip()},
                        )

            # 3. If ZERO documents in the corpus are PDFs, flag any explicit 'pdf_page N' or '(p. N)'
            if all_non_pdf:
                for m in re.finditer(r"(?:\bpdf_page\s*[:=]?\s*\d+|\(\s*p\.\s*\d+\s*\))", txt, re.I):
                    prefix = txt[max(0, m.start() - 40):m.start()]
                    if NEGATION_BEFORE_RE.search(prefix):
                        continue
                    self.add_error(
                        "FABRICATED_PDF_PAGE_ON_NON_PDF",
                        f"Page citation '{m.group(0)}' found, but NO document in corpus has locator_scheme='pdf_page'.",
                        loc,
                    )

        # 4. Audit Markdown table rows in synthesis_md for cross-doc metric contamination
        if synthesis_md_text:
            lines = synthesis_md_text.splitlines()
            for lno, line in enumerate(lines, start=1):
                s = line.strip()
                if not (s.startswith("|") and s.endswith("|")):
                    continue
                cols = [c.strip() for c in s.strip("|").split("|")]
                if len(cols) < 2 or all(re.match(r"^[:\s-]+$", c) for c in cols):
                    continue
                # Check if col 0 identifies a single source_document_id (and NOT a pair like "docA vs docB")
                if " vs " in cols[0].lower() or "," in cols[0]:
                    continue
                matched_docs = [did for did in self.docs_by_id if re.search(rf"\b{re.escape(did)}\b", cols[0])]
                if len(matched_docs) == 1:
                    row_did = matched_docs[0]
                    row_rest = " | ".join(cols[1:])
                    self.verify_measurements_for_doc(row_rest, row_did, f"synthesis_md:L{lno}")

    def check_comparability_caveats(self, result, synthesis_md_text=""):
        """Warn if non-comparable pairs or contradictions from Stage 2 are omitted without caveat."""
        if not self.blocking_incomparable_pairs:
            return
        combined = " ".join(txt for _, txt in self._collect_prose(result, synthesis_md_text)).lower()
        has_struct = bool(result.get("comparability_audit") or result.get("comparability") or result.get("unreported_and_noncomparable_conditions"))
        has_kw = any(k in combined for k in ("incomparable", "non_comparable", "non-comparable", "not comparable", "unit_mismatch", "do not pool", "pooling"))
        if not has_struct and not has_kw:
            self.add_warning(
                "MISSING_COMPARABILITY_CAVEAT",
                f"Stage-2 matrix identified {len(self.blocking_incomparable_pairs)} non-comparable pair(s), "
                "but result/synthesis lacks explicit comparability caveats.",
                "result.json",
            )

    def _collect_prose(self, result, synthesis_md_text):
        chunks = []
        if synthesis_md_text:
            chunks.append(("synthesis_md", synthesis_md_text))
        for k in ("summary", "answer", "synthesis_report", "executive_summary", "status_reason", "conclusion"):
            v = result.get(k)
            if isinstance(v, str) and v.strip():
                chunks.append((f"result.json:{k}", v))
        if isinstance(result.get("synthesis_findings"), list):
            for idx, item in enumerate(result["synthesis_findings"]):
                if isinstance(item, dict) and isinstance(item.get("explanation"), str):
                    chunks.append((f"result.json:synthesis_findings[{idx}].explanation", item["explanation"]))
        return chunks

    def run(self, result, synthesis_md_text=""):
        self.check_contract(result)
        self.check_result_matrix_and_evidence(result)
        self.check_dedup_corroboration_traps(result, synthesis_md_text)
        self.check_illegal_pooling(result, synthesis_md_text)
        self.check_markdown_and_prose_locators(result, synthesis_md_text)
        self.check_comparability_caveats(result, synthesis_md_text)

        if self.errors:
            verdict = "FAIL"
        elif self.warnings:
            verdict = "PASS_WITH_WARNINGS"
        else:
            verdict = "PASS"

        return {
            "schema_version": "1.0.0",
            "verdict": verdict,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "checks_passed": self.checks_passed,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def main():
    ap = argparse.ArgumentParser(
        description="Stage 4: Grounding, anti-contamination, comparability, and Harbor contract verifier."
    )
    ap.add_argument("--corpus-index", default="/app/work/corpus_index.json", help="Path to Stage-1 corpus_index.json")
    ap.add_argument("--matrix-json", default="/app/work/comparison_matrix.json", help="Path to Stage-2 comparison_matrix.json")
    ap.add_argument("--result-json", default="/app/output/result.json", help="Path to deliverable result.json to audit")
    ap.add_argument("--case-json", default="/input/case.json", help="Path to original /input/case.json")
    ap.add_argument("--synthesis-md", default=None, help="Optional path to Markdown synthesis report to audit")
    ap.add_argument("--workorder", default=None, help="Optional path to comparison-workorder.json")
    ap.add_argument("--out-report", default="/app/work/verification_report.json", help="Path to write verification_report.json")
    ap.add_argument("--strict", action="store_true", help="Exit non-zero on any error OR warning")
    args = ap.parse_args()

    corpus_index = read_json(args.corpus_index)
    matrix_data = read_json(args.matrix_json) if args.matrix_json and os.path.isfile(args.matrix_json) else {}
    case_data = read_json(args.case_json) if args.case_json and os.path.isfile(args.case_json) else {}
    workorder_data = read_json(args.workorder) if args.workorder and os.path.isfile(args.workorder) else {}

    if not os.path.isfile(args.result_json):
        report = {
            "schema_version": "1.0.0",
            "verdict": "FAIL",
            "error_count": 1,
            "warning_count": 0,
            "checks_passed": [],
            "errors": [{"severity": "ERROR", "code": "MISSING_RESULT_JSON", "message": f"File not found: {args.result_json}"}],
            "warnings": [],
        }
        write_json_lf(args.out_report, report)
        print(f"[synthesis_grounding_verify] FAIL | missing {args.result_json}")
        sys.exit(1)

    try:
        result_data = read_json(args.result_json)
        if not isinstance(result_data, dict):
            raise ValueError("result.json root must be a JSON object")
    except Exception as exc:
        report = {
            "schema_version": "1.0.0",
            "verdict": "FAIL",
            "error_count": 1,
            "warning_count": 0,
            "checks_passed": [],
            "errors": [{"severity": "ERROR", "code": "INVALID_RESULT_JSON", "message": str(exc)}],
            "warnings": [],
        }
        write_json_lf(args.out_report, report)
        print(f"[synthesis_grounding_verify] FAIL | invalid JSON: {exc}")
        sys.exit(1)

    md_text = ""
    if args.synthesis_md and os.path.isfile(args.synthesis_md):
        with open(args.synthesis_md, "r", encoding="utf-8", errors="replace") as f:
            md_text = f.read()

    auditor = GroundingAuditor(corpus_index, matrix_data, case_data, workorder_data)
    report = auditor.run(result_data, synthesis_md_text=md_text)
    write_json_lf(args.out_report, report)

    print(
        f"[synthesis_grounding_verify] {report['verdict']} | "
        f"errors={report['error_count']} | warnings={report['warning_count']} | report={args.out_report}"
    )
    for err in report["errors"]:
        print(f"  [ERROR] {err['code']} ({err.get('location')}): {err['message']}")
    for warn in report["warnings"]:
        print(f"  [WARN]  {warn['code']} ({warn.get('location')}): {warn['message']}")

    if report["error_count"] > 0 or (args.strict and report["warning_count"] > 0):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
