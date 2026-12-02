#!/usr/bin/env python3
"""Script 3: Independent strict grounding & contract verifier for academic manuscripts.

Audits:
  - Final editable manuscript (.md or .tex)
  - /app/output/evidence_ledger.json (optional or auto-discovered)
  - /app/output/result.json
against:
  - /app/work/materials_index.json
  - /app/work/imrad_audit.json (optional)
  - /input/case.json

Verifies zero fabricated numbers/deltas/hyperparameters/p-values, zero fabricated
citations/DOIs, Abstract-vs-Results numerical parity, figure/table cross-reference
integrity, source conflict/missing-field disclosures, and verbatim case_id +
output_contract compliance.

Python 3.8+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_VERSION = "1.0.0"

UNCERTAINTY_TAG_RE = re.compile(
    r"\[(?:MISSING_IN_SOURCE|NEEDS_CITATION|CONFLICT_IN_SOURCE|UNVERIFIED|UNREADABLE|ESTIMATED)[^\]]*\]"
)

TITLE_STOPWORDS = {
    "the", "and", "for", "with", "from", "into", "over", "under", "using", "based",
    "study", "analysis", "approach", "method", "model", "learning", "neural", "journal",
    "proceedings", "conference", "international", "ieee", "acm", "vol", "pp", "doi",
}


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def extract_required_contract_fields(case_data: Dict[str, Any]) -> Tuple[str, List[str]]:
    case_id = str(
        case_data.get("case_id")
        or case_data.get("id")
        or case_data.get("task_id")
        or case_data.get("sample_id")
        or ""
    )
    raw_contract = case_data.get("output_contract")
    req_fields: List[str] = []
    if isinstance(raw_contract, list):
        req_fields = [str(x) for x in raw_contract]
    elif isinstance(raw_contract, dict):
        if isinstance(raw_contract.get("required_fields"), list):
            req_fields = [str(x) for x in raw_contract["required_fields"]]
        elif isinstance(raw_contract.get("required"), list):
            req_fields = [str(x) for x in raw_contract["required"]]
        elif isinstance(raw_contract.get("fields"), list):
            req_fields = [str(x) for x in raw_contract["fields"]]
        elif isinstance(raw_contract.get("schema"), dict) and isinstance(raw_contract["schema"].get("required"), list):
            req_fields = [str(x) for x in raw_contract["schema"]["required"]]
        elif isinstance(raw_contract.get("properties"), dict):
            req_fields = list(raw_contract["properties"].keys())
        else:
            req_fields = [k for k in raw_contract.keys() if k not in ("description", "format", "notes", "version")]
    return case_id, req_fields


def build_grounded_numeric_pool(materials_index: Dict[str, Any]) -> Dict[str, List[float]]:
    raw_vals: List[float] = []
    delta_vals: List[float] = []
    derived_vals: List[float] = []

    for n in materials_index.get("numbers_index", []):
        v = n.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v):
            raw_vals.append(float(v))

    for p in materials_index.get("parameters", []):
        v = p.get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v):
            raw_vals.append(float(v))

    for d in materials_index.get("computed_deltas", []):
        for k in ("delta_abs", "delta_pct", "target_value", "baseline_value"):
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v):
                delta_vals.append(float(v))

    for tbl in materials_index.get("tables", []):
        n_rows = tbl.get("n_rows")
        if isinstance(n_rows, int):
            derived_vals.append(float(n_rows))
        for cs in tbl.get("column_stats", []):
            for k in ("min", "max", "mean", "std", "count"):
                v = cs.get(k)
                if isinstance(v, (int, float)):
                    derived_vals.append(float(v))

    # Structural counts (number of tables, bibliography entries, source files)
    derived_vals.append(float(len(materials_index.get("tables", []))))
    derived_vals.append(float(len(materials_index.get("bibliography", []))))
    src_files = [f for f in materials_index.get("files", []) if f.get("role") == "source_material"]
    derived_vals.append(float(len(src_files)))

    return {"raw": raw_vals, "deltas": delta_vals, "derived": derived_vals}


def is_value_grounded(val: float, decimals: int, kind: str, unit: str, pool: Dict[str, List[float]]) -> Tuple[bool, str]:
    """Precision-aware grounding check against raw values, computed deltas, and table stats."""
    all_raw = pool["raw"]
    all_deltas = pool["deltas"]
    all_derived = pool["derived"]

    # Strict tolerance: integers for hyperparams/sample_sizes require exact match;
    # decimals allow rounding tolerance half-ULP at reported decimal precision.
    if decimals == 0:
        tol_raw = 1e-6 if kind in ("hyperparam", "sample_size", "integer_unit") else 0.505
    else:
        tol_raw = max(0.55 * (10 ** (-decimals)), 1e-7)

    # 1. Exact/rounded match against raw source numbers
    for c in all_raw:
        if abs(val - c) <= tol_raw:
            return True, "raw_source"
        if kind == "delta" and abs(abs(val) - abs(c)) <= tol_raw:
            return True, "raw_source_sign"
        # Allow decimal <-> percentage scaling (e.g. 0.912 in CSV reported as 91.2%)
        if unit in ("%", "pp") and abs(val / 100.0 - c) <= max(tol_raw / 100.0, 5.5e-4):
            return True, "raw_source_pct_scaled"
        if not unit and decimals >= 2 and 0.0 < abs(val) < 1.0 and abs(val * 100.0 - c) <= max(tol_raw * 100.0, 0.055):
            return True, "raw_source_frac_scaled"

    # 2. Computed deltas (absolute diff or relative % change)
    tol_delta = max(0.55 * (10 ** (-decimals)), 1e-5) if decimals > 0 else 0.55
    for d in all_deltas:
        if abs(val - d) <= tol_delta or abs(abs(val) - abs(d)) <= tol_delta:
            return True, "computed_delta"
        if unit in ("%", "pp") and abs(val / 100.0 - d) <= max(tol_delta / 100.0, 5.5e-4):
            return True, "computed_delta_scaled"

    # 3. Table summary stats (min, max, mean, std, row counts)
    for dv in all_derived:
        if abs(val - dv) <= tol_raw:
            return True, "table_stat_or_count"

    return False, "ungrounded"


def split_body_and_references(text: str) -> Tuple[str, str, int]:
    """Split manuscript into body and references section, returning (body, refs, ref_start_line)."""
    lines = text.splitlines()
    ref_start = None
    for idx, line in enumerate(lines, start=1):
        s = line.strip()
        if re.match(r"^(?:#{1,3}\s*(?:\d+\.?\s*)?|\\section\*?\{)(?:references|bibliography|works cited|参考文献|引用文献)\}?$", s, re.I):
            ref_start = idx
            break
    if ref_start is None:
        return text, "", len(lines) + 1
    body = "\n".join(lines[: ref_start - 1])
    refs = "\n".join(lines[ref_start:])
    return body, refs, ref_start


def extract_manuscript_claims_numeric(body_text: str) -> List[Dict[str, Any]]:
    """Extract all quantitative claims (metrics, deltas, hyperparams, p-values, table cells) with line numbers."""
    claims: List[Dict[str, Any]] = []
    lines = body_text.splitlines()
    in_code_fence = False

    for lineno, raw_line in enumerate(lines, start=1):
        s = raw_line.strip()
        if s.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or not s:
            continue
        # Skip heading lines, markdown table alignment rows, metadata lines
        if re.match(r"^#{1,4}\s+", s) or re.match(r"^\|?[\s:-]+\|[\s|:-]+$", s):
            continue
        if re.match(r"^\*\*(?:Authors|Affiliation|Target Venue|作者|单位|目标期刊)", s, re.I):
            continue

        # Line explicitly marked uncertain/estimated/missing
        line_has_uncertainty = bool(UNCERTAINTY_TAG_RE.search(s))

        # Clean non-claim numeric patterns (URLs, DOIs, standards like GB/T 7714-2015, cross-refs, citations, CI level labels)
        cleaned = re.sub(r"https?://\S+", " ", s)
        cleaned = re.sub(r"\b10\.\d{4,9}/\S+", " ", cleaned)
        cleaned = UNCERTAINTY_TAG_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\bGB/T\s*7714(?:-\d{4})?\b", " ", cleaned, flags=re.I)
        cleaned = re.sub(r"\bAPA\s*\d+(?:th|st|nd|rd)?\b", " ", cleaned, flags=re.I)
        cleaned = re.sub(r"\\tag\{\d+\}", " ", cleaned)
        cleaned = re.sub(r"\[\d+(?:\s*[-–,]\s*\d+)*\]", " ", cleaned)
        cleaned = re.sub(r"(?:Table|Tab\.?|Figure|Fig\.?|Eq\.?|Equation|Section|Sec\.?|Contribution|贡献|表|图|式|公式|第)\s*[(\[]?\s*[S]?\d+(?:\.\d+)*\s*[)\]]?", " ", cleaned, flags=re.I)
        # Strip standard confidence-level label ("95% CI", "99% confidence interval", "95%置信区间") while keeping interval bounds!
        cleaned = re.sub(r"\b(?:90|95|99)%\s*(?:CI|confidence\s+interval|置信区间)\b", " CI ", cleaned, flags=re.I)
        # Strip standalone author-year citation years like (Smith et al., 2023)
        cleaned = re.sub(r"[\(（][A-Za-z\u4e00-\u9fff][^()（）]{1,80}(?:19|20)\d{2}[a-z]?[\)）]", " ", cleaned)
        # Strip conventional threshold declarations like "significance level alpha = 0.05" / "显著性水平 α = 0.05"
        cleaned = re.sub(r"(?:significance\s+(?:level|threshold)|alpha|α|显著性水平)\s*(?:of|=|:|为)?\s*0\.0[15]\b", " ", cleaned, flags=re.I)

        seen_spans: List[Tuple[int, int]] = []

        def overlaps(sp: Tuple[int, int]) -> bool:
            return any(not (sp[1] <= a or sp[0] >= b) for a, b in seen_spans)

        # 1. Sample size: n = 120 / N = 500
        for m in re.finditer(r"\b[nN]\s*=\s*(\d+(?:,\d{3})*)\b", cleaned):
            seen_spans.append(m.span())
            claims.append({
                "line": lineno,
                "raw": m.group(0),
                "value": float(m.group(1).replace(",", "")),
                "decimals": 0,
                "unit": "",
                "kind": "sample_size",
                "has_uncertainty_tag": line_has_uncertainty,
                "snippet": s[:160],
            })

        # 2. Statistical p-values: p < 0.001, p = 0.023
        for m in re.finditer(r"\bp\s*([<>≤≥=])\s*(0?\.\d+(?:[eE][+-]?\d+)?|\d+(?:\.\d+)?[eE][+-]?\d+)", cleaned, re.I):
            seen_spans.append(m.span())
            raw_v = m.group(2)
            dec = len(raw_v.split(".")[1]) if "." in raw_v and "e" not in raw_v.lower() else 4
            claims.append({
                "line": lineno,
                "raw": m.group(0),
                "value": float(raw_v),
                "decimals": dec,
                "unit": "",
                "kind": "p_value",
                "has_uncertainty_tag": line_has_uncertainty,
                "snippet": s[:160],
            })

        # 3. Hyperparameters (lr, batch size, epochs, seed, k-fold, dropout)
        hp_patterns = [
            r"\b(?:learning\s+rate|lr|batch[_\s-]?size|epochs?|seed|random\s+seed|dropout|weight[_\s-]?decay|hidden[_\s-]?(?:dim|size)|layers?|heads?)\s*(?:=|of|:|was|is)?\s*(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b",
            r"(?:学习率|批大小|批次大小|训练轮次|轮次|随机种子|丢弃率)\s*(?:=|为|:|：)?\s*(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)",
            r"\b(\d+)\s*(?:-?fold|epochs)\b",
        ]
        for pat in hp_patterns:
            for m in re.finditer(pat, cleaned, re.I):
                if overlaps(m.span()):
                    continue
                seen_spans.append(m.span())
                raw_v = m.group(1)
                dec = len(raw_v.split(".")[1]) if "." in raw_v and "e" not in raw_v.lower() else (4 if "e" in raw_v.lower() else 0)
                claims.append({
                    "line": lineno,
                    "raw": m.group(0),
                    "value": float(raw_v),
                    "decimals": dec,
                    "unit": "",
                    "kind": "hyperparam",
                    "has_uncertainty_tag": line_has_uncertainty,
                    "snippet": s[:160],
                })

        # 4. Percentages, deltas, decimals, scientific notation, unitized measurements, and markdown table numbers
        is_table_row = s.startswith("|") and s.count("|") >= 2
        num_pat = re.compile(
            r"(?<![A-Za-z0-9_./-])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
            r"(%|pp|ms|s|Hz|kHz|MHz|GHz|KB|MB|GB|TB|mm|cm|m|km|mg|g|kg|mL|L|dB|°C|K|mol|mM|μM|uM)?(?![A-Za-z0-9_])"
        )
        for m in num_pat.finditer(cleaned):
            if overlaps(m.span()):
                continue
            raw_num = m.group(1)
            unit = m.group(2) or ""
            is_float = ("." in raw_num) or ("e" in raw_num.lower())
            is_signed = raw_num.startswith(("+", "-"))
            val = float(raw_num.replace(",", ""))

            # Skip standalone prose integers without unit/decimal/sign unless inside a table row
            if not unit and not is_float and not is_signed:
                if not is_table_row:
                    continue
                # Skip plain integer table index 1, 2, 3 if very small? Keep values >= 10 or in numeric columns
                if 1900 <= val <= 2099:
                    continue

            # Skip standalone 4-digit publication years without unit/decimal
            if not unit and not is_float and 1900 <= abs(val) <= 2099:
                continue

            seen_spans.append(m.span())
            dec = len(raw_num.split(".")[1]) if "." in raw_num and "e" not in raw_num.lower() else (4 if "e" in raw_num.lower() else 0)
            kind = "delta" if is_signed else ("percentage" if unit in ("%", "pp") else ("integer_unit" if (unit and not is_float) else "metric"))
            claims.append({
                "line": lineno,
                "raw": raw_num + unit,
                "value": val,
                "decimals": dec,
                "unit": unit,
                "kind": kind,
                "has_uncertainty_tag": line_has_uncertainty,
                "snippet": s[:160],
            })

    return claims


def build_bib_lookup(bibliography: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_key: Dict[str, Dict[str, Any]] = {}
    by_doi: Dict[str, Dict[str, Any]] = {}
    by_author_year: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    all_entries: List[Dict[str, Any]] = []

    for e in bibliography:
        all_entries.append(e)
        ck = (e.get("citekey") or "").strip().lower()
        if ck:
            by_key[ck] = e
        doi = (e.get("doi") or "").strip().lower()
        if doi:
            by_doi[doi] = e
        yr = (e.get("year") or "").strip()[:4]
        for sn in e.get("surnames") or []:
            by_author_year.setdefault((sn.lower(), yr), []).append(e)
            # Also index without year for metadata-mismatch detection
            by_author_year.setdefault((sn.lower(), ""), []).append(e)
    return {"by_key": by_key, "by_doi": by_doi, "by_author_year": by_author_year, "all": all_entries}


def title_keywords(text: str) -> Set[str]:
    words = {w.lower() for w in re.findall(r"[A-Za-z]{4,}|[\u4e00-\u9fff]{2,}", text)}
    return words - TITLE_STOPWORDS


def verify_citations_and_references(
    body_text: str,
    refs_text: str,
    ref_start_line: int,
    bib_lookup: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    clean_body = UNCERTAINTY_TAG_RE.sub(" ", body_text)
    all_bib = bib_lookup["all"]
    by_key = bib_lookup["by_key"]
    by_doi = bib_lookup["by_doi"]
    by_ay = bib_lookup["by_author_year"]

    # 1. Verify every Reference section entry against materials_index.bibliography
    parsed_refs: List[Dict[str, Any]] = []
    verified_ref_nums: Set[int] = set()

    for idx, line in enumerate(refs_text.splitlines(), start=ref_start_line):
        s = line.strip()
        if not s or len(s) < 15 or s.startswith("#"):
            continue
        rm = re.match(r"^(?:\[(\d+)\]|(\d+)\.|\-\s*)\s*(.+)$", s)
        ref_num = int(rm.group(1) or rm.group(2)) if rm and (rm.group(1) or rm.group(2)) else None
        rbody = rm.group(3).strip() if rm else s
        rlow = rbody.lower()
        yr_m = re.search(r"\b((?:19|20)\d{2})\b", rbody)
        yr = yr_m.group(1) if yr_m else ""
        doi_m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", rbody)
        doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""

        matched_entry: Optional[Dict[str, Any]] = None
        if doi and doi.lower() in by_doi:
            matched_entry = by_doi[doi.lower()]
        else:
            # Match by surname + year or strong title keyword overlap
            r_kws = title_keywords(rbody)
            best_score = 0
            best_cand = None
            for cand in all_bib:
                c_yr = (cand.get("year") or "")[:4]
                c_surnames = [sn.lower() for sn in (cand.get("surnames") or []) if len(sn) >= 2]
                sn_hit = any(sn in rlow for sn in c_surnames)
                c_kws = title_keywords(cand.get("title") or cand.get("raw_reference") or "")
                overlap = len(r_kws & c_kws)
                score = (3 if sn_hit else 0) + (2 if (yr and c_yr and yr == c_yr) else 0) + min(overlap, 5)
                if (sn_hit and yr and c_yr == yr) or (overlap >= 3 and (not yr or not c_yr or yr == c_yr)):
                    if score > best_score:
                        best_score = score
                        best_cand = cand
            matched_entry = best_cand

        parsed_refs.append({"line": idx, "num": ref_num, "text": rbody, "matched": matched_entry is not None})

        if matched_entry is None:
            errors.append({
                "code": "fabricated_reference",
                "line": idx,
                "reference": rbody[:160],
                "message": f"Line {idx}: Reference entry does not match any bibliography record in /input/.",
            })
        else:
            if ref_num is not None:
                verified_ref_nums.add(ref_num)
            # Check DOI fidelity if manuscript states a DOI
            src_doi = (matched_entry.get("doi") or "").strip().lower()
            if doi and src_doi and doi.lower() != src_doi:
                errors.append({
                    "code": "fabricated_or_mismatched_doi",
                    "line": idx,
                    "claimed_doi": doi,
                    "source_doi": matched_entry.get("doi"),
                    "message": f"Line {idx}: Claimed DOI '{doi}' does not match source DOI '{matched_entry.get('doi')}'.",
                })
            elif doi and not src_doi and "[UNVERIFIED]" not in rbody:
                errors.append({
                    "code": "fabricated_or_mismatched_doi",
                    "line": idx,
                    "claimed_doi": doi,
                    "message": f"Line {idx}: Reference includes DOI '{doi}', which is absent from /input/ bibliography (possible hallucinated DOI).",
                })
            # Check year fidelity
            src_yr = (matched_entry.get("year") or "")[:4]
            if yr and src_yr and yr != src_yr:
                errors.append({
                    "code": "citation_year_mismatch",
                    "line": idx,
                    "claimed_year": yr,
                    "source_year": src_yr,
                    "message": f"Line {idx}: Reference year {yr} contradicts source year {src_yr} ({matched_entry.get('locator')}).",
                })

    # 2. Verify every inline citation in body against materials_index.bibliography
    cites_checked = 0

    # 2a. Author-year parenthetical and narrative citations
    ay_cites: List[Tuple[int, str, str, str]] = []
    for lineno, ln in enumerate(clean_body.splitlines(), start=1):
        for m in re.finditer(r"[\(（]([^()（）]{4,140}(?:19|20)\d{2}[a-z]?[^()（）]{0,40})[\)）]", ln):
            for seg in re.split(r"[;；]", m.group(1)):
                seg = seg.strip()
                cm = re.search(
                    r"([A-Z][A-Za-z'-]+|[\u4e00-\u9fff]{2,4})(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'-]+|&\s*[A-Z][A-Za-z'-]+)|等|和[\u4e00-\u9fff]{2,4})?[,，\s]+((?:19|20)\d{2})",
                    seg,
                )
                if cm:
                    ay_cites.append((lineno, cm.group(1).lower(), cm.group(2), seg))
        for m in re.finditer(
            r"\b([A-Z][A-Za-z'-]+|[\u4e00-\u9fff]{2,4})(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'-]+|&\s*[A-Z][A-Za-z'-]+)|等)\s*[\(（]((?:19|20)\d{2})[\)）]",
            ln,
        ):
            ay_cites.append((lineno, m.group(1).lower(), m.group(2), m.group(0)))

    for lineno, sn, yr, raw in ay_cites:
        cites_checked += 1
        if (sn, yr) in by_ay:
            continue
        if (sn, "") in by_ay:
            src_years = sorted({e.get("year", "") for e in by_ay[(sn, "")]})
            errors.append({
                "code": "citation_year_mismatch",
                "line": lineno,
                "citation": raw,
                "message": f"Line {lineno}: Inline citation '{raw}' has year {yr}, but /input/ bibliography lists {sn} with year(s) {src_years}.",
            })
        else:
            errors.append({
                "code": "fabricated_citation",
                "line": lineno,
                "citation": raw,
                "message": f"Line {lineno}: Inline citation '{raw}' does not exist in /input/ bibliography.",
            })

    # 2b. LaTeX / Pandoc keys
    for lineno, ln in enumerate(clean_body.splitlines(), start=1):
        for m in re.finditer(r"\\cite[pt]?\{([^}]+)\}|\[@([A-Za-z0-9_:-]+)\]", ln):
            raw_keys = m.group(1) or m.group(2)
            for k in raw_keys.split(","):
                k = k.strip()
                if not k:
                    continue
                cites_checked += 1
                if k.lower() not in by_key:
                    errors.append({
                        "code": "fabricated_citation",
                        "line": lineno,
                        "citation": k,
                        "message": f"Line {lineno}: Citation key '{k}' does not exist in /input/ bibliography.",
                    })

    # 2c. Numeric inline citations [1], [1-3]
    for lineno, ln in enumerate(clean_body.splitlines(), start=1):
        for m in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", ln):
            for part in re.split(r"\s*,\s*", m.group(1)):
                nums: List[int] = []
                if "-" in part or "–" in part:
                    a, b = re.split(r"\s*[-–]\s*", part, maxsplit=1)
                    if a.isdigit() and b.isdigit() and int(b) - int(a) <= 30:
                        nums = list(range(int(a), int(b) + 1))
                elif part.isdigit():
                    nums = [int(part)]
                for num in nums:
                    cites_checked += 1
                    if num not in verified_ref_nums and not (1 <= num <= len(parsed_refs) and parsed_refs[num - 1]["matched"]):
                        errors.append({
                            "code": "fabricated_citation",
                            "line": lineno,
                            "citation": f"[{num}]",
                            "message": f"Line {lineno}: Numeric citation '[{num}]' does not resolve to a source-verified Reference entry.",
                        })

    stats = {"inline_citations_checked": cites_checked, "reference_entries_checked": len(parsed_refs)}
    return errors, warnings, stats


def verify_result_json(
    result_path: Path,
    case_path: Optional[Path],
    materials_index: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not result_path.is_file():
        errors.append({"code": "missing_result_json", "message": f"Required result.json does not exist: {result_path}"})
        return errors, warnings, {}

    try:
        res = load_json(result_path)
    except Exception as exc:
        errors.append({"code": "invalid_result_json", "message": f"Failed to parse result.json: {exc}"})
        return errors, warnings, {}

    if not isinstance(res, dict):
        errors.append({"code": "invalid_result_json", "message": "result.json root must be a JSON object."})
        return errors, warnings, {}

    # Validate verbatim case_id and output_contract fields against case.json
    if case_path and case_path.is_file():
        case_data = load_json(case_path)
        expected_id, req_fields = extract_required_contract_fields(case_data)
        actual_id = str(res.get("case_id", ""))
        if expected_id and actual_id != expected_id:
            errors.append({
                "code": "case_id_mismatch",
                "expected": expected_id,
                "actual": actual_id,
                "message": f"result.json case_id '{actual_id}' does not match /input/case.json '{expected_id}'.",
            })
        for field in req_fields:
            if field not in res or res[field] is None or res[field] == "":
                errors.append({
                    "code": "missing_output_contract_field",
                    "field": field,
                    "message": f"Required output_contract field '{field}' is missing or empty in result.json.",
                })
            elif res.get("status") == "completed" and isinstance(res[field], str) and "[PENDING_DRAFT" in res[field]:
                errors.append({
                    "code": "unfinished_placeholder_in_completed_result",
                    "field": field,
                    "message": f"Field '{field}' still contains a checkpoint placeholder while status='completed'.",
                })

    # Standard Harbor required metadata fields
    status = res.get("status")
    if status not in ("completed", "partial", "blocked"):
        errors.append({
            "code": "invalid_status",
            "message": f"result.json 'status' must be one of completed/partial/blocked, got: {status!r}.",
        })
    for meta_key in ("sources", "uncertainty", "change_records"):
        if meta_key not in res:
            errors.append({
                "code": "missing_harbor_metadata",
                "field": meta_key,
                "message": f"result.json missing required Harbor provenance field '{meta_key}'.",
            })
    if isinstance(res.get("sources"), list) and len(res["sources"]) == 0:
        warnings.append({"code": "empty_sources_list", "message": "result.json 'sources' list is empty."})

    # Verify artifact_paths exist and check rendered preview requirement for Office/LaTeX outputs
    artifacts = res.get("artifact_paths") or []
    if isinstance(artifacts, list):
        has_office_or_tex = False
        has_preview = False
        for ap_str in artifacts:
            ap_p = Path(ap_str)
            if not ap_p.is_file():
                errors.append({
                    "code": "missing_artifact_file",
                    "path": ap_str,
                    "message": f"Declared artifact path does not exist on disk: {ap_str}",
                })
            ext = ap_p.suffix.lower()
            if ext in (".docx", ".pptx", ".xlsx", ".tex"):
                has_office_or_tex = True
            if ext in (".pdf", ".png"):
                has_preview = True
        if has_office_or_tex and not has_preview:
            unc_blob = json.dumps(res.get("uncertainty", []), ensure_ascii=False).lower()
            if "render" not in unc_blob and "preview" not in unc_blob and "soffice" not in unc_blob and "pdflatex" not in unc_blob:
                warnings.append({
                    "code": "missing_rendered_preview",
                    "message": "Editable Office/LaTeX output declared without a rendered PDF/PNG preview or honest renderer-unavailable note in uncertainty.",
                })

    # Check source conflicts disclosure
    conflicts = materials_index.get("conflicts", [])
    if conflicts:
        res_conflicts = res.get("conflicts") or []
        res_blob = json.dumps(res, ensure_ascii=False)
        if not res_conflicts and "[CONFLICT_IN_SOURCE]" not in res_blob:
            errors.append({
                "code": "undisclosed_source_conflict",
                "message": f"{len(conflicts)} cross-file source conflict(s) detected during intake were not disclosed in result.json.",
            })

    return errors, warnings, res


def verify_evidence_ledger(
    ledger_path: Optional[Path],
    materials_index: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    if not ledger_path or not ledger_path.is_file():
        warnings.append({"code": "missing_evidence_ledger", "message": "evidence_ledger.json not found; provenance coverage cannot be audited."})
        return errors, warnings, 0

    try:
        raw = load_json(ledger_path)
    except Exception as exc:
        errors.append({"code": "invalid_evidence_ledger", "message": f"Failed to parse evidence_ledger.json: {exc}"})
        return errors, warnings, 0

    claims = raw if isinstance(raw, list) else (raw.get("claims") if isinstance(raw, dict) else None)
    if not isinstance(claims, list) or len(claims) == 0:
        errors.append({"code": "empty_evidence_ledger", "message": "evidence_ledger.json must contain a non-empty list of claims."})
        return errors, warnings, 0

    known_files = {f["path"] for f in materials_index.get("files", [])}
    known_basenames = {Path(p).name for p in known_files}

    for idx, item in enumerate(claims, start=1):
        if not isinstance(item, dict):
            errors.append({"code": "malformed_ledger_entry", "index": idx, "message": f"Ledger entry #{idx} is not an object."})
            continue
        for req_k in ("claim_id", "section", "verification_status"):
            if not item.get(req_k):
                errors.append({"code": "incomplete_ledger_entry", "index": idx, "message": f"Ledger entry #{idx} missing '{req_k}'."})
        status = item.get("verification_status", "")
        locs = item.get("source_locators") or []
        if status in ("verified", "derived", "conflict") and not locs:
            errors.append({
                "code": "ledger_missing_locator",
                "claim_id": item.get("claim_id"),
                "message": f"Ledger claim '{item.get('claim_id')}' marked '{status}' without source_locators.",
            })
        for loc in locs:
            if not isinstance(loc, str) or loc.upper() == "N/A":
                continue
            fname = loc.split(":", 1)[0].strip()
            if fname and fname not in known_files and Path(fname).name not in known_basenames:
                errors.append({
                    "code": "fabricated_source_locator",
                    "claim_id": item.get("claim_id"),
                    "locator": loc,
                    "message": f"Ledger claim '{item.get('claim_id')}' cites nonexistent source file '{fname}'.",
                })

    return errors, warnings, len(claims)


def run_verification(
    manuscript_path: Path,
    materials_index_path: Path,
    result_json_path: Path,
    case_json_path: Optional[Path] = None,
    evidence_ledger_path: Optional[Path] = None,
    imrad_audit_path: Optional[Path] = None,
    strict: bool = False,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not manuscript_path.is_file():
        return {
            "schema_version": SCRIPT_VERSION,
            "status": "FAIL",
            "error_count": 1,
            "warning_count": 0,
            "errors": [{"code": "missing_manuscript", "message": f"Manuscript not found: {manuscript_path}"}],
            "warnings": [],
        }

    materials_index = load_json(materials_index_path)
    text = manuscript_path.read_text(encoding="utf-8-sig")
    body_text, refs_text, ref_start = split_body_and_references(text)

    # Disclosed uncertainties found in manuscript
    disclosed_markers = sorted(set(UNCERTAINTY_TAG_RE.findall(text)))

    # 1. Verify result.json & output_contract
    r_errs, r_warns, res_obj = verify_result_json(result_json_path, case_json_path, materials_index)
    errors.extend(r_errs)
    warnings.extend(r_warns)

    # 2. Verify every reported number / delta / hyperparam / p-value against materials_index
    pool = build_grounded_numeric_pool(materials_index)
    num_claims = extract_manuscript_claims_numeric(body_text)
    grounded_count = 0
    for c in num_claims:
        ok, match_type = is_value_grounded(c["value"], c["decimals"], c["kind"], c["unit"], pool)
        if ok:
            grounded_count += 1
        elif c["has_uncertainty_tag"]:
            warnings.append({
                "code": "unverified_number_with_disclosure",
                "line": c["line"],
                "value": c["raw"],
                "message": f"Line {c['line']}: Value '{c['raw']}' not in /input/, but line carries explicit uncertainty marker.",
            })
        else:
            errors.append({
                "code": "ungrounded_numeric_claim",
                "line": c["line"],
                "value": c["raw"],
                "kind": c["kind"],
                "snippet": c["snippet"],
                "message": f"Line {c['line']}: Reported {c['kind']} '{c['raw']}' cannot be traced to any value or computed delta in /input/.",
            })

    # 3. Verify every citation & reference entry against materials_index.bibliography
    bib_lookup = build_bib_lookup(materials_index.get("bibliography", []))
    c_errs, c_warns, cite_stats = verify_citations_and_references(body_text, refs_text, ref_start, bib_lookup)
    errors.extend(c_errs)
    warnings.extend(c_warns)

    # 4. Verify source conflicts disclosed in manuscript if present
    conflicts = materials_index.get("conflicts", [])
    if conflicts and "[CONFLICT_IN_SOURCE]" not in text and not (res_obj.get("conflicts") or []):
        errors.append({
            "code": "undisclosed_source_conflict",
            "message": f"Manuscript and result.json failed to disclose {len(conflicts)} cross-file source conflict(s).",
        })

    # 5. Check uncaptioned image fabrication
    for ms in materials_index.get("missing_signals", []):
        if ms.get("field", "").startswith("figure_caption_"):
            marker = ms.get("recommended_marker", "")
            unc_text = json.dumps(res_obj.get("uncertainty", []), ensure_ascii=False) + json.dumps(res_obj.get("missing_in_source", []), ensure_ascii=False)
            if marker not in text and marker not in unc_text and "[MISSING_IN_SOURCE:" not in text:
                warnings.append({
                    "code": "undisclosed_missing_figure_caption",
                    "field": ms["field"],
                    "message": f"Uncaptioned source image ({ms['detail']}) was not disclosed with {marker}.",
                })

    # 6. Import/propagate IMRaD coherence audit findings if provided
    if imrad_audit_path and imrad_audit_path.is_file():
        audit = load_json(imrad_audit_path)
        for ae in audit.get("errors", []):
            code = ae.get("code", "imrad_coherence_error")
            errors.append({
                "code": code,
                "source_auditor": "imrad_coherence_audit",
                "message": ae.get("message", ""),
                "detail": ae,
            })
        if strict:
            for aw in audit.get("warnings", []):
                warnings.append({
                    "code": aw.get("code", "imrad_coherence_warning"),
                    "source_auditor": "imrad_coherence_audit",
                    "message": aw.get("message", ""),
                })

    # 7. Verify evidence_ledger.json
    if evidence_ledger_path is None:
        auto_ledger = result_json_path.parent / "evidence_ledger.json"
        if auto_ledger.is_file():
            evidence_ledger_path = auto_ledger
    l_errs, l_warns, ledger_count = verify_evidence_ledger(evidence_ledger_path, materials_index)
    errors.extend(l_errs)
    warnings.extend(l_warns)

    status = "PASS" if not errors else "FAIL"
    return {
        "schema_version": SCRIPT_VERSION,
        "status": status,
        "strict_mode": strict,
        "manuscript": str(manuscript_path),
        "result_json": str(result_json_path),
        "evidence_ledger": str(evidence_ledger_path) if evidence_ledger_path else None,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "disclosed_uncertainties": disclosed_markers,
        "stats": {
            "numbers_checked": len(num_claims),
            "numbers_grounded": grounded_count,
            "inline_citations_checked": cite_stats["inline_citations_checked"],
            "reference_entries_checked": cite_stats["reference_entries_checked"],
            "ledger_claims_checked": ledger_count,
        },
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Strict grounding & contract verifier for academic manuscripts.")
    ap.add_argument("--manuscript", required=True, help="Path to final editable manuscript (.md or .tex).")
    ap.add_argument("--materials-index", required=True, help="Path to /app/work/materials_index.json.")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--case-json", default=None, help="Path to /input/case.json for case_id & output_contract check.")
    ap.add_argument("--evidence-ledger", default=None, help="Path to /app/output/evidence_ledger.json.")
    ap.add_argument("--imrad-audit", default=None, help="Optional path to /app/work/imrad_audit.json.")
    ap.add_argument("--output", default="/app/work/verification_report.json", help="Output path for verification report JSON.")
    ap.add_argument("--strict", action="store_true", help="Fail with exit code 1 on any grounding/contract/coherence error.")
    args = ap.parse_args()

    report = run_verification(
        manuscript_path=Path(args.manuscript),
        materials_index_path=Path(args.materials_index),
        result_json_path=Path(args.result_json),
        case_json_path=Path(args.case_json) if args.case_json else None,
        evidence_ledger_path=Path(args.evidence_ledger) if args.evidence_ledger else None,
        imrad_audit_path=Path(args.imrad_audit) if args.imrad_audit else None,
        strict=args.strict,
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    st = report.get("stats", {})
    print(
        f"[GROUNDING VERIFY {report['status']}] errors={report['error_count']} warnings={report['warning_count']} "
        f"nums={st.get('numbers_grounded', 0)}/{st.get('numbers_checked', 0)} "
        f"cites={st.get('inline_citations_checked', 0)} refs={st.get('reference_entries_checked', 0)} "
        f"ledger={st.get('ledger_claims_checked', 0)}"
    )
    if report["status"] != "PASS":
        for e in report["errors"][:10]:
            print(f"  ERROR [{e.get('code')}]: {e.get('message')}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
