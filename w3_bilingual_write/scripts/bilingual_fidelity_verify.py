#!/usr/bin/env python3
"""Script 3: Independent Strict Bilingual Fidelity, Epistemic & Harbor Schema Verifier.

Independently audits the generated bilingual manuscript, standalone target
manuscript, locked glossary, alignment audit, and Harbor /app/output/result.json
against bilingual_index.json and /input/case.json.

Verifies:
  1. Harbor contract: verbatim case_id, all output_contract fields, deliverable files on disk.
  2. 100% unit coverage (zero silently dropped paragraphs/captions/tables/footnotes/references).
  3. Exact numerical, decimal-precision, ZH<->EN magnitude, p-value, and SI/unit fidelity.
  4. Substantive equation fidelity and balanced LaTeX delimiters.
  5. 100% citation (LaTeX/numeric/author-year), footnote, and typed cross-reference fidelity.
  6. Epistemic & logical conservation: negation polarity, hedging ceiling, causality vs.
     correlation, quantifier scope, and zero promotional hype injection.
  7. Cross-section locked glossary consistency & Chinglish/translationese register audit.
  8. Zero mojibake/CID corruption & honest uncertainty/conflict surfacing.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _bilingual_core import (  # noqa: E402
    SMALL_INT_WORDS,
    detect_garble_or_mojibake,
    detect_register_issues,
    extract_citations,
    extract_crossrefs,
    extract_epistemic_profile,
    extract_equations_and_latex,
    extract_numeric_and_unit_anchors,
    extract_output_contract_keys,
    load_rubric,
    read_text_with_fallback,
    term_in_text,
    write_json,
)


def _load_json(path: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not path:
        return None, "Path not provided"
    if not os.path.isfile(path):
        return None, f"File not found: {path}"
    try:
        text, _enc, _warn = read_text_with_fallback(path)
        return json.loads(text), None
    except Exception as exc:
        return None, f"JSON parse error in {path}: {exc}"


def _dec(val_str: str) -> Optional[Decimal]:
    try:
        return Decimal(val_str)
    except (InvalidOperation, ValueError):
        return None


def _small_int_word_in_text(val_int: int, text: str) -> bool:
    if val_int not in SMALL_INT_WORDS:
        return False
    en_pat, zh_pat = SMALL_INT_WORDS[val_int]
    return bool(re.search(en_pat, text, re.I) or re.search(zh_pat, text))


def _verify_numeric_and_units(
    uid: str,
    src_text: str,
    tgt_text: str,
    rubric: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Compare all numeric, magnitude, precision, p-value, and unit anchors between source and target."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    src_info = extract_numeric_and_unit_anchors(src_text, rubric)
    tgt_info = extract_numeric_and_unit_anchors(tgt_text, rubric)

    src_anchors = src_info["anchors"]
    tgt_anchors = tgt_info["anchors"]

    # Check p-values strictly (comparator + exact value)
    tgt_pvals = tgt_info["p_values"]
    for sp in src_info["p_values"]:
        matched_p = any(
            tp["comparator"] == sp["comparator"] and _dec(tp["value"]) == _dec(sp["value"])
            for tp in tgt_pvals
        )
        if not matched_p:
            errors.append({
                "code": "P_VALUE_MISMATCH",
                "unit_id": uid,
                "source_anchor": sp["raw"],
                "message": f"Unit {uid}: statistical p-value '{sp['raw']}' missing or altered in target.",
            })

    # Match each source numeric anchor
    tgt_vals_with_idx = [(i, _dec(a["value"]), a) for i, a in enumerate(tgt_anchors)]
    used_tgt = set()

    for sa in src_anchors:
        if sa["kind"] == "p_value":
            continue
        sval = _dec(sa["value"])
        if sval is None:
            continue

        # 1. Look for exact canonical numeric match (preferring matching percent/unit group)
        candidates = [
            (i, ta) for i, tv, ta in tgt_vals_with_idx
            if tv is not None and tv == sval and i not in used_tgt
        ]
        # Allow reuse if same number is validly referenced once in merged expression
        if not candidates:
            candidates = [(i, ta) for i, tv, ta in tgt_vals_with_idx if tv is not None and tv == sval]

        if candidates:
            # Prefer exact percent & unit_group match
            best_i, best_ta = candidates[0]
            for i, ta in candidates:
                if ta["is_percent"] == sa["is_percent"] and ta["unit_group"] == sa["unit_group"]:
                    best_i, best_ta = i, ta
                    break
            used_tgt.add(best_i)

            # Check percent symbol preservation
            if sa["is_percent"] and not best_ta["is_percent"]:
                errors.append({
                    "code": "PERCENT_SYMBOL_DROPPED",
                    "unit_id": uid,
                    "source_anchor": sa["raw"],
                    "target_anchor": best_ta["raw"],
                    "message": f"Unit {uid}: percentage '{sa['raw']}' lost '%' marker in target ('{best_ta['raw']}').",
                })

            # Check scientific unit preservation
            if sa["unit_group"] and sa["unit_group"] != "percent":
                # Accept if matched anchor has same unit_group OR unit group appears anywhere in target
                tgt_groups = {ta["unit_group"] for _, _, ta in tgt_vals_with_idx if ta["unit_group"]}
                if best_ta["unit_group"] != sa["unit_group"] and sa["unit_group"] not in tgt_groups:
                    errors.append({
                        "code": "UNIT_MISMATCH",
                        "unit_id": uid,
                        "source_anchor": sa["raw"],
                        "expected_unit_group": sa["unit_group"],
                        "target_anchor": best_ta["raw"],
                        "message": f"Unit {uid}: unit mismatch for '{sa['raw']}' (expected unit group '{sa['unit_group']}', target has '{best_ta['raw']}').",
                    })

            # Check trailing significant decimal precision loss (e.g., 0.050 -> 0.05) for non-magnitude scalars
            if (
                not sa["is_magnitude"]
                and not best_ta["is_magnitude"]
                and sa["decimal_places"] > best_ta["decimal_places"]
                and sa["decimal_places"] >= 2
            ):
                warnings.append({
                    "code": "SIGNIFICANT_FIG_DRIFT",
                    "unit_id": uid,
                    "source_anchor": sa["raw"],
                    "target_anchor": best_ta["raw"],
                    "message": f"Unit {uid}: decimal precision reduced from {sa['decimal_places']} to {best_ta['decimal_places']} places ('{sa['raw']}' -> '{best_ta['raw']}').",
                })
            continue

        # 2. Allow small bare prose integers (1..10 without decimals, units, %, or n=) to be spelled as words
        if (
            not sa["is_percent"]
            and not sa["is_magnitude"]
            and not sa["unit_group"]
            and not sa["has_stat_prefix"]
            and sa["decimal_places"] == 0
            and sval == int(sval)
            and 1 <= int(sval) <= 10
            and _small_int_word_in_text(int(sval), tgt_text)
        ):
            continue

        # 3. Diagnose specific failure class: magnitude 10x error vs rounding vs dropped number
        mag_hit = None
        round_hit = None
        if sval != 0:
            for _i, tv, ta in tgt_vals_with_idx:
                if tv is None or tv == 0:
                    continue
                ratio = tv / sval
                if ratio in (Decimal("10"), Decimal("100"), Decimal("1000"), Decimal("0.1"), Decimal("0.01"), Decimal("0.001")):
                    mag_hit = ta["raw"]
                    break
                rel_diff = abs(tv - sval) / abs(sval)
                if rel_diff <= Decimal("0.05"):
                    round_hit = ta["raw"]

        if mag_hit is not None:
            errors.append({
                "code": "MAGNITUDE_ERROR",
                "unit_id": uid,
                "source_anchor": sa["raw"],
                "suspected_target": mag_hit,
                "message": f"Unit {uid}: order-of-magnitude conversion error for '{sa['raw']}' (target contains '{mag_hit}', off by power of 10).",
            })
        elif round_hit is not None:
            errors.append({
                "code": "NUMBER_MISMATCH",
                "unit_id": uid,
                "source_anchor": sa["raw"],
                "suspected_target": round_hit,
                "message": f"Unit {uid}: numeric value altered or rounded ('{sa['raw']}' vs target '{round_hit}').",
            })
        else:
            errors.append({
                "code": "NUMBER_MISMATCH",
                "unit_id": uid,
                "source_anchor": sa["raw"],
                "message": f"Unit {uid}: source number '{sa['raw']}' (canonical={sa['value']}) missing in target.",
            })

    return errors, warnings


def _verify_equations(uid: str, src_text: str, tgt_text: str) -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    src_eq = extract_equations_and_latex(src_text)
    tgt_eq = extract_equations_and_latex(tgt_text)

    for be in tgt_eq["balance_errors"]:
        errors.append({
            "code": "UNBALANCED_LATEX",
            "unit_id": uid,
            "message": f"Unit {uid}: {be}",
        })

    tgt_norms = [e["normalized"] for e in tgt_eq["equations"]]
    tgt_compact = re.sub(r"\s+", "", tgt_text)
    for se in src_eq["substantive_equations"]:
        norm = se["normalized"]
        if norm in tgt_norms:
            continue
        # Fallback: normalized core appears in target text (handles inline $...$ <-> plain math)
        if len(norm) >= 3 and norm in tgt_compact:
            continue
        errors.append({
            "code": "EQUATION_MISMATCH",
            "unit_id": uid,
            "source_equation": se["raw"],
            "message": f"Unit {uid}: substantive equation '{se['raw'][:80]}' missing or altered in target.",
        })
    return errors


def _verify_citations_and_crossrefs(uid: str, src_text: str, tgt_text: str) -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    sc = extract_citations(src_text)
    tc = extract_citations(tgt_text)

    for key in sc["latex_keys"]:
        if key not in tc["latex_keys"]:
            errors.append({
                "code": "CITATION_DROP",
                "unit_id": uid,
                "citation": key,
                "message": f"Unit {uid}: LaTeX citation key '\\cite{{{key}}}' missing in target.",
            })

    for nid in sc["numeric_ids"]:
        if nid not in tc["numeric_ids"]:
            errors.append({
                "code": "CITATION_DROP",
                "unit_id": uid,
                "citation": f"[{nid}]",
                "message": f"Unit {uid}: numeric citation '[{nid}]' missing in target.",
            })

    for ay in sc["author_years"]:
        if ay not in tc["author_years"]:
            surname, year = ay.split(":", 1)
            # Tolerate transliterated Chinese surname if year + nearby citation still present only if CJK surname
            if re.search(r"[\u4e00-\u9fff]", surname) and year in tgt_text:
                continue
            errors.append({
                "code": "CITATION_DROP",
                "unit_id": uid,
                "citation": ay,
                "message": f"Unit {uid}: author-year citation '{ay}' missing in target.",
            })

    for fid in sc["footnote_ids"]:
        if fid not in tc["footnote_ids"]:
            errors.append({
                "code": "FOOTNOTE_DROP",
                "unit_id": uid,
                "footnote": f"[^{fid}]",
                "message": f"Unit {uid}: footnote marker '[^{fid}]' missing in target.",
            })

    srefs = extract_crossrefs(src_text)
    trefs = {(r["kind"], r["id"]) for r in extract_crossrefs(tgt_text)}
    for sr in srefs:
        if (sr["kind"], sr["id"]) not in trefs:
            errors.append({
                "code": "CROSSREF_MISMATCH",
                "unit_id": uid,
                "source_ref": sr["raw"],
                "expected": f"{sr['kind']}:{sr['id']}",
                "message": f"Unit {uid}: cross-reference '{sr['raw']}' ({sr['kind']} {sr['id']}) missing or mismatched in target.",
            })

    return errors


def _verify_epistemic_and_logic(
    uid: str,
    role: str,
    src_text: str,
    tgt_text: str,
    adaptations: List[Dict[str, Any]],
    rubric: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Verify negation polarity, hedging ceiling, correlation-vs-causation, quantifier scope, and zero hype."""
    if role in ("equation_block", "reference"):
        return []

    errors: List[Dict[str, Any]] = []
    se = extract_epistemic_profile(src_text, rubric)
    te = extract_epistemic_profile(tgt_text, rubric)

    ops = {str(a.get("operation", "")).lower() for a in adaptations if isinstance(a, dict)}
    neg_explained = bool(ops & {"antonym_restructure", "double_negation_simplification", "polarity_preserving_paraphrase"})

    # 1. Negation conservation
    if len(se["negation_cues"]) > 0 and len(te["negation_cues"]) == 0 and not neg_explained:
        errors.append({
            "code": "NEGATION_MISMATCH",
            "unit_id": uid,
            "source_cues": se["negation_cues"],
            "target_cues": [],
            "message": f"Unit {uid}: source negation ({se['negation_cues']}) dropped or flipped in target.",
        })
    elif len(se["negation_cues"]) == 0 and len(te["negation_cues"]) > 0 and not neg_explained:
        errors.append({
            "code": "NEGATION_MISMATCH",
            "unit_id": uid,
            "source_cues": [],
            "target_cues": te["negation_cues"],
            "message": f"Unit {uid}: unexpected negation ({te['negation_cues']}) introduced in target without source polarity cue.",
        })

    # 2. Hedging escalation
    src_has_hedge = se["min_hedge_level"] in (1, 2)
    src_has_l1 = "1" in se["hedge_levels"]
    tgt_has_l1_l2 = ("1" in te["hedge_levels"]) or ("2" in te["hedge_levels"])
    if se["max_hedge_level"] < 4 and te["max_hedge_level"] == 4:
        errors.append({
            "code": "HEDGING_ESCALATION",
            "unit_id": uid,
            "source_hedges": se["hedge_levels"],
            "target_categorical": te["hedge_levels"].get("4", []),
            "message": (
                f"Unit {uid}: epistemic hedging escalated to categorical proof "
                f"({te['hedge_levels'].get('4', [])}) not supported by source."
            ),
        })
    elif src_has_l1 and not tgt_has_l1_l2 and te["max_hedge_level"] >= 3:
        errors.append({
            "code": "HEDGING_ESCALATION",
            "unit_id": uid,
            "source_hedges": se["hedge_levels"],
            "target_hedges": te["hedge_levels"],
            "message": (
                f"Unit {uid}: tentative hedging ({se['hedge_levels'].get('1', [])}) dropped and escalated "
                f"to strong empirical/proof claim ({te['hedge_levels']})."
            ),
        })

    # 3. Correlation-to-causation shift
    if se["correlation_cues"] and not se["causal_cues"] and te["causal_cues"]:
        errors.append({
            "code": "CORRELATION_TO_CAUSATION",
            "unit_id": uid,
            "source_correlation": se["correlation_cues"],
            "target_causal": te["causal_cues"],
            "message": (
                f"Unit {uid}: correlation statement ({se['correlation_cues']}) escalated into causal claim "
                f"({te['causal_cues']})."
            ),
        })

    # 4. Quantifier scope escalation
    if se["restricted_quantifiers"] and not se["universal_quantifiers"] and te["universal_quantifiers"]:
        errors.append({
            "code": "QUANTIFIER_ESCALATION",
            "unit_id": uid,
            "source_quantifiers": se["restricted_quantifiers"],
            "target_universal": te["universal_quantifiers"],
            "message": (
                f"Unit {uid}: restricted scope ({se['restricted_quantifiers']}) escalated to universal claim "
                f"({te['universal_quantifiers']})."
            ),
        })

    # 5. Promotional hype injection
    if te["promotional_hype"] and not se["promotional_hype"]:
        errors.append({
            "code": "PROMOTIONAL_HYPE_INJECTED",
            "unit_id": uid,
            "matched": te["promotional_hype"],
            "message": f"Unit {uid}: promotional/non-academic phrasing ({te['promotional_hype']}) injected without basis in source.",
        })

    return errors


def _verify_glossary_independent(
    aligned_units: List[Dict[str, Any]],
    glossary_data: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Independently re-verify locked terminology across every aligned unit."""
    errors: List[Dict[str, Any]] = []
    terms = [
        t for t in glossary_data.get("terms", [])
        if isinstance(t, dict) and t.get("status") != "ignored" and t.get("source") and t.get("target")
    ]
    introduced_acronyms = set()

    for u in aligned_units:
        tgt = u.get("target_text", "")
        src = u.get("source_text", "")
        if not tgt.strip():
            continue
        overridden = {
            str(a.get("term", "")).strip().lower()
            for a in (u.get("adaptations") or [])
            if isinstance(a, dict) and a.get("operation") == "term_override"
        }
        for term in terms:
            src_forms = [term["source"]] + [a for a in term.get("source_aliases", []) if a]
            if not any(term_in_text(sf, src) for sf in src_forms):
                continue
            acr = str(term.get("acronym", "")).strip()
            if acr and acr in tgt:
                introduced_acronyms.add(acr)
            tgt_forms = [term["target"]] + [a for a in term.get("target_aliases", []) if a]
            ok = any(term_in_text(tf, tgt) for tf in tgt_forms) or (
                bool(acr and acr in introduced_acronyms and term_in_text(acr, tgt))
            )
            if not ok and term["source"].lower() not in overridden and str(term.get("term_id", "")).lower() not in overridden:
                errors.append({
                    "code": "GLOSSARY_DRIFT",
                    "unit_id": u["unit_id"],
                    "section": u.get("section", ""),
                    "role": u.get("role", ""),
                    "source_term": term["source"],
                    "expected_target": term["target"],
                    "message": (
                        f"Unit {u['unit_id']} ({u.get('section', '')} / {u.get('role', '')}): "
                        f"locked term '{term['source']}' -> '{term['target']}' not preserved in target."
                    ),
                })
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 3: Independent strict bilingual fidelity & Harbor schema verifier.")
    ap.add_argument("--index", required=True, help="Path to bilingual_index.json.")
    ap.add_argument("--glossary", default=None, help="Path to glossary_locked.json or glossary_draft.json.")
    ap.add_argument("--audit", required=True, help="Path to alignment_audit.json from Script 2.")
    ap.add_argument("--result", required=True, help="Path to Harbor /app/output/result.json.")
    ap.add_argument("--case", default="/input/case.json", help="Path to Harbor /input/case.json.")
    ap.add_argument("--rubric", default=None, help="Path to bilingual_style_rubric.json.")
    ap.add_argument("--report", default="/app/work/verify_report.json", help="Path to write verification report JSON.")
    ap.add_argument("--strict-style", action="store_true", help="Promote Chinglish/translationese warnings to hard failures.")
    ap.add_argument("--allow-partial", action="store_true", help="Allow partial checkpoints without failing on pending units.")
    args = ap.parse_args()

    rubric = load_rubric(args.rubric)
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    index_data, err = _load_json(args.index)
    if err or not index_data:
        errors.append({"code": "INPUT_INVALID", "message": f"Cannot read index: {err}"})
    audit_data, err = _load_json(args.audit)
    if err or not audit_data:
        errors.append({"code": "INPUT_INVALID", "message": f"Cannot read alignment_audit: {err}"})
    result_data, err = _load_json(args.result)
    if err or not result_data:
        errors.append({"code": "RESULT_INVALID", "message": f"Cannot read result.json: {err}"})
    glossary_data, _ = _load_json(args.glossary) if args.glossary else ({}, None)
    case_data, _ = _load_json(args.case) if args.case and os.path.isfile(args.case) else ({}, None)

    if errors:
        report = {"overall_status": "FAIL", "error_count": len(errors), "warning_count": 0, "errors": errors, "warnings": warnings}
        write_json(args.report, report)
        print(f"[VERIFY FAIL] {errors[0]['message']}")
        return 1

    assert index_data is not None and audit_data is not None and result_data is not None
    glossary_data = glossary_data or {}
    case_data = case_data or {}

    # 1. Harbor result.json schema & verbatim case_id check
    expected_case_id = str(case_data.get("case_id") or index_data.get("case_id") or "")
    actual_case_id = str(result_data.get("case_id") or "")
    if expected_case_id and actual_case_id != expected_case_id:
        errors.append({
            "code": "CASE_ID_MISMATCH",
            "expected": expected_case_id,
            "actual": actual_case_id,
            "message": f"result.json case_id '{actual_case_id}' does not match case.json '{expected_case_id}'.",
        })

    for req_key in extract_output_contract_keys(case_data):
        if req_key not in result_data or result_data[req_key] is None:
            errors.append({
                "code": "SCHEMA_MISSING_KEY",
                "key": req_key,
                "message": f"Required output_contract key '{req_key}' missing or null in result.json.",
            })

    for base_key in ("status", "sources", "uncertainty", "change_records"):
        if base_key not in result_data:
            errors.append({
                "code": "SCHEMA_MISSING_KEY",
                "key": base_key,
                "message": f"Required Harbor metadata field '{base_key}' missing in result.json.",
            })

    # Verify deliverables on disk & check mojibake / unfinished placeholders
    deliverables = result_data.get("target_deliverables") or audit_data.get("deliverables") or {}
    standalone_disk_text = ""
    for dname, dpath in deliverables.items():
        if not dpath:
            continue
        if not os.path.isfile(dpath):
            errors.append({
                "code": "DELIVERABLE_MISSING",
                "deliverable": dname,
                "path": dpath,
                "message": f"Declared deliverable '{dname}' does not exist on disk: {dpath}",
            })
            continue
        content, _enc, _w = read_text_with_fallback(dpath)
        if not content.strip():
            errors.append({
                "code": "DELIVERABLE_EMPTY",
                "deliverable": dname,
                "path": dpath,
                "message": f"Declared deliverable '{dname}' is empty: {dpath}",
            })
        if dname == "target_manuscript":
            standalone_disk_text = content
        for g in detect_garble_or_mojibake(content):
            errors.append({
                "code": "MOJIBAKE_DETECTED",
                "deliverable": dname,
                "message": f"Deliverable '{dname}': {g}",
            })
        if result_data.get("status") == "completed" and "[PENDING_TRANSLATION" in content:
            errors.append({
                "code": "UNFINISHED_PLACEHOLDER_LEAK",
                "deliverable": dname,
                "message": f"Deliverable '{dname}' still contains [PENDING_TRANSLATION] despite status='completed'.",
            })

    # 2. Coverage & unit-by-unit fidelity verification
    aligned_by_id: Dict[str, Dict[str, Any]] = {
        u["unit_id"]: u for u in audit_data.get("aligned_units", []) if isinstance(u, dict) and u.get("unit_id")
    }
    direction = str(index_data.get("direction") or "zh2en")
    target_lang = "en" if direction == "zh2en" else ("zh" if direction == "en2zh" else "bilingual")

    # Group N:1 merged source texts into their destination target unit so anchors are checked jointly
    merged_sources: Dict[str, List[str]] = {}
    for su in index_data["units"]:
        uid = su["unit_id"]
        au = aligned_by_id.get(uid)
        if au and au.get("merged_into"):
            dest = str(au["merged_into"])
            merged_sources.setdefault(dest, []).append(su["source_text"])

    verified_units = 0
    for su in index_data["units"]:
        uid = su["unit_id"]
        au = aligned_by_id.get(uid)
        if not au:
            errors.append({
                "code": "MISSING_UNIT",
                "unit_id": uid,
                "role": su["role"],
                "message": f"Source unit {uid} ({su['section']} / {su['role']}) was dropped from aligned_units.",
            })
            continue

        if au.get("merged_into"):
            dest = str(au["merged_into"])
            if dest not in aligned_by_id or not aligned_by_id[dest].get("target_text", "").strip():
                errors.append({
                    "code": "BROKEN_MERGE_TARGET",
                    "unit_id": uid,
                    "merged_into": dest,
                    "message": f"Unit {uid} declares merged_into='{dest}', which does not exist or is empty.",
                })
            else:
                verified_units += 1
            continue

        tgt_text = str(au.get("target_text", ""))
        if not tgt_text.strip():
            if not args.allow_partial:
                errors.append({
                    "code": "MISSING_UNIT",
                    "unit_id": uid,
                    "role": su["role"],
                    "message": f"Source unit {uid} ({su['section']} / {su['role']}) has empty target_text.",
                })
            continue

        verified_units += 1
        effective_src = su["source_text"]
        if uid in merged_sources:
            effective_src = effective_src + "\n" + "\n".join(merged_sources[uid])

        # Verify target unit actually landed in standalone target_manuscript.md on disk
        if standalone_disk_text and tgt_text.strip() not in standalone_disk_text:
            errors.append({
                "code": "DELIVERABLE_SYNC_MISMATCH",
                "unit_id": uid,
                "message": f"Unit {uid} target_text in alignment_audit.json is missing from target_manuscript.md on disk.",
            })

        # Numeric, precision, magnitude & unit check
        n_errs, n_warns = _verify_numeric_and_units(uid, effective_src, tgt_text, rubric)
        errors.extend(n_errs)
        warnings.extend(n_warns)

        # Equation & LaTeX balance check
        errors.extend(_verify_equations(uid, effective_src, tgt_text))

        # Citation, footnote & cross-reference check
        errors.extend(_verify_citations_and_crossrefs(uid, effective_src, tgt_text))

        # Epistemic & logical conservation check
        errors.extend(
            _verify_epistemic_and_logic(
                uid, su["role"], effective_src, tgt_text, au.get("adaptations") or [], rubric
            )
        )

        # Mojibake check on unit
        for g in detect_garble_or_mojibake(tgt_text):
            errors.append({"code": "MOJIBAKE_DETECTED", "unit_id": uid, "message": f"Unit {uid}: {g}"})

        # Chinglish / translationese register audit
        if su["role"] not in ("equation_block", "reference"):
            reg_hits = detect_register_issues(tgt_text, target_lang, rubric)
            for rh in reg_hits:
                rec = {
                    "code": "REGISTER_CLICHE_LEAK",
                    "unit_id": uid,
                    "rule_id": rh["rule_id"],
                    "matched": rh["matched"],
                    "suggestion": rh["suggestion"],
                    "message": f"Unit {uid}: {rh['rule_id']} matched '{rh['matched']}'. {rh['suggestion']}",
                }
                if args.strict_style and rh.get("severity") == "warning":
                    errors.append(rec)
                else:
                    warnings.append(rec)

    # 3. Independent glossary consistency check
    errors.extend(_verify_glossary_independent(audit_data.get("aligned_units", []), glossary_data))

    # 4. Honesty surfacing check for unresolved glossary conflicts
    if glossary_data.get("conflicts"):
        unc_text = json.dumps(result_data.get("uncertainty", []), ensure_ascii=False)
        if "GLOSSARY_CONFLICT" not in unc_text:
            warnings.append({
                "code": "SUPPRESSED_UNCERTAINTY",
                "message": "Glossary contains conflicts, but result.json['uncertainty'] does not record [GLOSSARY_CONFLICT].",
            })

    overall = "PASS" if not errors else "FAIL"
    error_codes: Dict[str, int] = {}
    for e in errors:
        c = e.get("code", "UNKNOWN")
        error_codes[c] = error_codes.get(c, 0) + 1

    report = {
        "schema_version": "1.0.0",
        "case_id": expected_case_id or actual_case_id,
        "overall_status": overall,
        "strict_style": bool(args.strict_style),
        "allow_partial": bool(args.allow_partial),
        "units_total": len(index_data["units"]),
        "units_verified": verified_units,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "error_breakdown": error_codes,
        "errors": errors,
        "warnings": warnings,
    }
    write_json(args.report, report)

    print(
        f"[VERIFY {overall}] case_id={report['case_id']} units={verified_units}/{len(index_data['units'])} "
        f"errors={len(errors)} warnings={len(warnings)}"
    )
    if errors:
        for e in errors[:10]:
            print(f"  ERROR [{e.get('code')}]: {e.get('message')}")
        if len(errors) > 10:
            print(f"  ... and {len(errors) - 10} more error(s); inspect {args.report}")
    return 0 if overall == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
