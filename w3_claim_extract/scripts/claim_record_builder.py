#!/usr/bin/env python3
"""Deterministic claim & quantitative data structuring, cross-check, and export engine.

Supports three operational modes:
  1. --init-checkpoint <result.json>
     Writes an immediate honest Stage-2 partial Harbor checkpoint preserving case_id
     and all output_contract keys within tight execution budgets (64 calls / 900s).
  2. --auto-seed <extraction_draft.json>
     Generates a locator-anchored draft skeleton from source_index.json (parsed tables,
     target-field slots, figure-only alerts, cross-source conflict hints) without
     guessing any unprinted numbers.
  3. --draft <extraction_draft.json> --out-json ... --out-csv ... --out-md ... --out-result ...
     Normalizes claims, quantitative data records, and 1-to-1 target-field results;
     runs deterministic cross-checks (text-vs-table conflicts, cited-work misattribution,
     epistemic hedging mismatch, missing units/conditions/error-bar definitions, figure-only
     register); and exports clean JSON, RFC-4180 CSV, Markdown report, and Harbor result.json.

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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = "1.0.0"

VALID_FIELD_STATUSES = {"reported", "not_reported", "source_conflict", "extraction_failed"}
VALID_CLAIM_STANCES = {
    "author_finding",
    "cited_prior_work",
    "methodological_note",
    "limitation",
    "speculative_hypothesis",
}
VALID_EPISTEMIC_STRENGTHS = {"definitive", "qualified", "suggestive", "speculative"}
VALID_ATTRIBUTIONS = {"author_own", "cited_prior_work", "background_context", "mixed_comparison"}

DIMENSIONLESS_METRICS = {
    "auc", "auroc", "auprc", "f1", "f1-score", "r2", "r^2", "r²", "mcc",
    "iou", "dice", "bleu", "rouge", "rouge-1", "rouge-2", "rouge-l", "map",
    "perplexity", "ppl", "hr", "or", "rr", "irr", "correlation", "pearson",
    "spearman", "kappa", "cohen", "count", "ratio", "score", "index", "ph",
}

CSV_COLUMNS = [
    "data_id",
    "field_id",
    "status",
    "attribution",
    "subject_or_method",
    "metric",
    "raw_value",
    "numeric_value",
    "unit",
    "error_value",
    "error_type",
    "sample_size",
    "baseline",
    "delta_vs_baseline",
    "p_value",
    "condition",
    "source_file",
    "page",
    "section_id",
    "paragraph_id",
    "table_id",
    "row_index",
    "col_index",
    "figure_id",
    "verbatim_quote",
]

RE_NUM_PARSE = re.compile(
    r"(?P<num>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?:\s*(?:[eE](?P<exp1>[+-]?\d+)|[×x]\s*10\^?(?P<exp2>[+-]?\d+)))?"
)
RE_CITED_STRONG = re.compile(
    r"(\b[A-Z][A-Za-z\-]+(?:\s+and\s+[A-Z][A-Za-z\-]+|\s+et\s+al\.?)\s*(?:\(\d{4}[a-z]?\)|\[\d+(?:[,\-–\s]+\d+)*\])|"
    r"\b(?:prior|previous|earlier|literature|published)\s+(?:work|study|studies|report|reports|baseline|method)\b|"
    r"\b(?:reported|shown|found|achieved|demonstrated)\s+by\s+[A-Z][A-Za-z\-]+|"
    r"(?:前人研究|已有研究|先前研究|据报道))",
    re.UNICODE,
)
RE_AUTHOR_STRONG = re.compile(
    r"(\b(?:we|our|this\s+study|this\s+work|this\s+paper|the\s+present\s+study|here\s+we)\b|(?:本文|本研究|我们提出|我们发现|我们的))",
    re.I | re.UNICODE,
)
RE_HEDGING_STRONG = re.compile(
    r"\b(may|might|could|possibly|potentially|speculate|hypothesize|suggests?|indicates?|appears?\s+to|preliminary)\b|"
    r"(可能|或许|推测|假设|提示|初步表明)",
    re.I | re.UNICODE,
)


def normalize_ws(text: Any) -> str:
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def parse_numeric_scalar(raw: Any) -> Optional[float]:
    """Parse first numeric value from raw string without modifying raw_value. Never invents 0."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if math.isnan(raw) or math.isinf(raw):
            return None
        return float(raw)
    s = normalize_ws(raw)
    if not s:
        return None
    if s.startswith("[") and s.endswith("]"):
        return None
    if s.lower() in ("nan", "none", "null", "n/a", "na", "not reported", "not_reported", "-", "—"):
        return None
    m = RE_NUM_PARSE.search(s)
    if not m:
        return None
    base = float(m.group("num").replace(",", ""))
    exp = m.group("exp1") or m.group("exp2")
    if exp is not None:
        val = base * (10.0 ** int(exp))
    else:
        val = base
    if math.isnan(val) or math.isinf(val):
        return None
    return val


def extract_required_contract_keys(output_contract: Any) -> List[str]:
    """Extract all required output keys declared in /input/case.json output_contract."""
    keys: List[str] = []
    if not output_contract:
        return keys
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        for list_key in ("required_fields", "required", "top_level_fields", "mandatory_fields"):
            v = output_contract.get(list_key)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str):
                        keys.append(item)
                    elif isinstance(item, dict) and item.get("name"):
                        keys.append(str(item["name"]))
        schema = output_contract.get("schema")
        if isinstance(schema, dict) and isinstance(schema.get("required"), list):
            for item in schema["required"]:
                if isinstance(item, str):
                    keys.append(item)
        fields_obj = output_contract.get("fields")
        if isinstance(fields_obj, dict):
            keys.extend(str(k) for k in fields_obj.keys())
        elif isinstance(fields_obj, list):
            for item in fields_obj:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and (item.get("name") or item.get("field")):
                    keys.append(str(item.get("name") or item.get("field")))
        # If output_contract itself is a flat mapping {field_name: description_str}
        meta_keys = {"required_fields", "required", "top_level_fields", "mandatory_fields", "schema", "fields", "format", "version", "description", "notes"}
        if not keys:
            for k in output_contract.keys():
                if k not in meta_keys:
                    keys.append(str(k))
    # Deduplicate while preserving order
    dedup: List[str] = []
    for k in keys:
        if k and k not in dedup:
            dedup.append(k)
    return dedup


def build_index_lookups(source_index: Dict[str, Any]) -> Dict[str, Any]:
    docs_by_file: Dict[str, Dict[str, Any]] = {}
    paras_by_id: Dict[str, Dict[str, Any]] = {}
    tables_by_id: Dict[str, Dict[str, Any]] = {}
    figs_by_id: Dict[str, Dict[str, Any]] = {}
    for doc in source_index.get("documents", []):
        docs_by_file[doc["source_file"]] = doc
        for p in doc.get("paragraphs", []):
            paras_by_id[p["paragraph_id"]] = p
        for t in doc.get("tables", []):
            tables_by_id[t["table_id"]] = t
        for f in doc.get("figures", []):
            figs_by_id[f["figure_id"]] = f
    return {
        "docs_by_file": docs_by_file,
        "paras_by_id": paras_by_id,
        "tables_by_id": tables_by_id,
        "figs_by_id": figs_by_id,
    }


def sanitize_locator(loc: Any, lookups: Dict[str, Any], warnings: List[str], ctx_id: str) -> Dict[str, Any]:
    if not isinstance(loc, dict):
        loc = {}
    src = normalize_ws(loc.get("source_file")) or None
    pid = normalize_ws(loc.get("paragraph_id")) or None
    tid = normalize_ws(loc.get("table_id")) or None
    fid = normalize_ws(loc.get("figure_id")) or None
    sid = normalize_ws(loc.get("section_id")) or None
    page = loc.get("page")

    # Infer source_file from known paragraph/table/figure if omitted
    if not src:
        if pid and pid in lookups["paras_by_id"]:
            src = lookups["paras_by_id"][pid]["source_file"]
        elif tid and tid in lookups["tables_by_id"]:
            src = lookups["tables_by_id"][tid]["source_file"]
        elif fid and fid in lookups["figs_by_id"]:
            src = lookups["figs_by_id"][fid]["source_file"]

    doc = lookups["docs_by_file"].get(src) if src else None
    is_pdf = bool(doc and doc.get("is_pdf"))

    # PDF-only page hygiene: never invent page for non-PDF sources
    if page is not None and doc is not None and not is_pdf:
        warnings.append(f"{ctx_id}: stripped invalid page={page} on non-PDF source '{src}'.")
        page = None
    elif page is None and is_pdf:
        if pid and pid in lookups["paras_by_id"]:
            page = lookups["paras_by_id"][pid].get("page")
        elif tid and tid in lookups["tables_by_id"]:
            t_obj = lookups["tables_by_id"][tid]
            r_idx = loc.get("row_index")
            if r_idx is not None:
                for r in t_obj.get("rows", []):
                    if r.get("row_index") == r_idx:
                        page = r.get("page")
                        break
            if page is None and t_obj.get("pages"):
                page = t_obj["pages"][0]
        elif fid and fid in lookups["figs_by_id"]:
            page = lookups["figs_by_id"][fid].get("page")

    if not sid and pid and pid in lookups["paras_by_id"]:
        sid = lookups["paras_by_id"][pid].get("section_id")

    return {
        "source_file": src,
        "page": int(page) if isinstance(page, (int, float)) and not isinstance(page, bool) else None,
        "section_id": sid,
        "paragraph_id": pid,
        "table_id": tid,
        "row_index": int(loc["row_index"]) if isinstance(loc.get("row_index"), (int, float)) and not isinstance(loc.get("row_index"), bool) else None,
        "col_index": int(loc["col_index"]) if isinstance(loc.get("col_index"), (int, float)) and not isinstance(loc.get("col_index"), bool) else None,
        "figure_id": fid,
        "line_range": loc.get("line_range"),
    }


def make_auto_seed(source_index: Dict[str, Any], case_brief: Dict[str, Any]) -> Dict[str, Any]:
    """Build a zero-hallucination structured draft skeleton from deterministic index data."""
    target_fields = source_index.get("target_fields") or []
    tf_cands = case_brief.get("target_field_candidates") or {}

    seeded_fields: List[Dict[str, Any]] = []
    for tf in target_fields:
        fid = tf["field_id"]
        cands = tf_cands.get(fid, [])
        top = cands[0] if cands else None
        loc: Dict[str, Any] = {}
        if top:
            loc["source_file"] = top.get("source_file")
            loc["page"] = top.get("page")
            if top.get("kind") == "paragraph":
                loc["section_id"] = top.get("section_id")
                loc["paragraph_id"] = top.get("paragraph_id")
            elif top.get("kind") == "table_row":
                loc["table_id"] = top.get("table_id")
                loc["row_index"] = top.get("row_index")
        seeded_fields.append({
            "field_id": fid,
            "status": "not_reported" if not cands else "extraction_failed",
            "scalar": None,
            "raw_value": "[NOT_REPORTED]" if not cands else "[EXTRACTION_FAILED]",
            "units": tf.get("expected_unit") or "[NOT_REPORTED]",
            "error_value": "[NOT_REPORTED]",
            "error_type": "[NOT_REPORTED]",
            "statistic": tf.get("expected_statistic") or "[NOT_REPORTED]",
            "sample_size": "[NOT_REPORTED]",
            "experimental_condition": tf.get("condition_hint") or "[NOT_REPORTED]",
            "comparator": tf.get("comparator_hint") or "[NOT_REPORTED]",
            "attribution": "author_own",
            "source_locator": loc,
            "verbatim_quote": "",
            "notes": (
                "No candidate evidence matched keywords; verify whether genuinely absent in source before keeping not_reported."
                if not cands
                else f"Review {len(cands)} candidate locator(s) in case_brief.json and verify semantically before setting status=reported."
            ),
            "_candidate_hints": cands[:3],
        })

    # Seed quantitative table rows deterministically (preserving exact cell values & locators)
    seeded_records: List[Dict[str, Any]] = []
    rec_seq = 0
    for doc in source_index.get("documents", []):
        for t in doc.get("tables", []):
            headers = t.get("headers") or []
            for r in t.get("rows", []):
                row_subject = r["cells"][0]["text"] if r.get("cells") else f"row_{r['row_index']}"
                for c in r.get("cells", [])[1:]:
                    if not c.get("quant_spans"):
                        continue
                    rec_seq += 1
                    span0 = c["quant_spans"][0]
                    raw_val = c["text"]
                    num_val = parse_numeric_scalar(span0.get("value") or raw_val)
                    unit = span0.get("unit") or "[NOT_REPORTED]"
                    err_val = span0.get("error") or "[NOT_REPORTED]"
                    err_type = span0.get("error_type") or ("[ERROR_TYPE_NOT_REPORTED]" if span0.get("error") else "[NOT_REPORTED]")
                    seeded_records.append({
                        "data_id": f"D_TBL_{rec_seq:03d}",
                        "field_id": None,
                        "status": "reported",
                        "attribution": "author_own",
                        "subject_or_method": row_subject,
                        "metric": c.get("header") or f"col_{c['col_index']}",
                        "raw_value": raw_val,
                        "numeric_value": num_val,
                        "unit": unit,
                        "error_value": err_val,
                        "error_type": err_type,
                        "sample_size": "[NOT_REPORTED]",
                        "baseline": "[NOT_REPORTED]",
                        "delta_vs_baseline": "[NOT_REPORTED]",
                        "p_value": "[NOT_REPORTED]",
                        "condition": normalize_ws(t.get("caption")) or "[NOT_REPORTED]",
                        "source_locator": {
                            "source_file": doc["source_file"],
                            "page": r.get("page"),
                            "section_id": None,
                            "paragraph_id": None,
                            "table_id": t["table_id"],
                            "row_index": r["row_index"],
                            "col_index": c["col_index"],
                            "figure_id": None,
                        },
                        "verbatim_quote": f"{row_subject} | {c.get('header', '')}: {raw_val}",
                    })

    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": source_index.get("case_id"),
        "status": "partial",
        "summary": "Auto-seeded structural skeleton from deterministic parser; awaiting semantic review of claims, conditions, comparators, and target fields.",
        "field_results": seeded_fields,
        "claims": [],
        "data_records": seeded_records[:150],
        "conflicts": [
            {
                "conflict_id": f"CF_{idx + 1:03d}",
                "tag": "[CONFLICT_IN_SOURCE]",
                "metric": h.get("metric"),
                "severity": "needs_review",
                "source_a": h.get("text_occurrence"),
                "source_b": h.get("table_occurrence"),
                "description": h.get("note"),
            }
            for idx, h in enumerate(source_index.get("cross_source_conflict_hints") or [])
        ],
        "unreported_and_figure_only": [
            {
                "item_id": f"UF_{idx + 1:03d}",
                "status": "extraction_failed",
                "tag": "[FIGURE_ONLY_UNREADABLE]",
                "label": f.get("figure_ref"),
                "source_locator": {
                    "source_file": f.get("source_file"),
                    "page": f.get("page"),
                    "paragraph_id": f.get("paragraph_id"),
                    "figure_id": f.get("figure_id"),
                },
                "reason": f.get("reason"),
            }
            for idx, f in enumerate(source_index.get("figure_only_candidates") or [])
        ],
        "uncertainty": list(source_index.get("runtime_warnings") or []),
        "extra_contract_fields": {},
    }


def normalize_and_crosscheck(
    draft: Dict[str, Any],
    source_index: Dict[str, Any],
    case_brief: Dict[str, Any],
) -> Dict[str, Any]:
    lookups = build_index_lookups(source_index)
    warnings: List[str] = []
    citation_warnings: List[Dict[str, Any]] = []
    epistemic_warnings: List[Dict[str, Any]] = []
    missing_unit_warnings: List[Dict[str, Any]] = []
    missing_condition_warnings: List[Dict[str, Any]] = []
    missing_error_type_warnings: List[Dict[str, Any]] = []

    # 1. Normalize claims
    norm_claims: List[Dict[str, Any]] = []
    for idx, c in enumerate(draft.get("claims") or [], start=1):
        if not isinstance(c, dict):
            continue
        cid = normalize_ws(c.get("claim_id")) or f"CLM_{idx:03d}"
        stance = normalize_ws(c.get("claim_stance") or "author_finding").lower()
        if stance not in VALID_CLAIM_STANCES:
            warnings.append(f"{cid}: unknown claim_stance '{stance}', mapped to 'author_finding'.")
            stance = "author_finding"
        strength = normalize_ws(c.get("epistemic_strength") or "qualified").lower()
        if strength not in VALID_EPISTEMIC_STRENGTHS:
            warnings.append(f"{cid}: unknown epistemic_strength '{strength}', mapped to 'qualified'.")
            strength = "qualified"

        ev_list: List[Dict[str, Any]] = []
        raw_ev = c.get("evidence") or []
        if isinstance(raw_ev, dict):
            raw_ev = [raw_ev]
        for ev in raw_ev:
            if not isinstance(ev, dict):
                continue
            loc = sanitize_locator(ev.get("source_locator") or ev, lookups, warnings, cid)
            quote = normalize_ws(ev.get("verbatim_quote") or ev.get("quote"))
            ev_list.append({"source_locator": loc, "verbatim_quote": quote})

            # Cross-check: cited-work misattribution risk
            pid = loc.get("paragraph_id")
            p_obj = lookups["paras_by_id"].get(pid) if pid else None
            probe_txt = quote or (p_obj["text"] if p_obj else "")
            if stance == "author_finding" and probe_txt:
                if RE_CITED_STRONG.search(probe_txt) and not RE_AUTHOR_STRONG.search(probe_txt):
                    citation_warnings.append({
                        "item_id": cid,
                        "kind": "claim",
                        "tag": "[CITED_PRIOR_WORK]",
                        "paragraph_id": pid,
                        "reason": "Claim labeled author_finding appears grounded in prior-work citation sentence.",
                    })
                if strength == "definitive" and RE_HEDGING_STRONG.search(probe_txt):
                    epistemic_warnings.append({
                        "item_id": cid,
                        "kind": "claim",
                        "paragraph_id": pid,
                        "reason": "Claim labeled epistemic_strength=definitive, but evidence quote contains hedging cues.",
                    })

        conds = c.get("conditions")
        if isinstance(conds, str):
            conds = [conds] if conds.strip() else []
        elif not isinstance(conds, list):
            conds = []
        scopes = c.get("scope_boundaries")
        if isinstance(scopes, str):
            scopes = [scopes] if scopes.strip() else []
        elif not isinstance(scopes, list):
            scopes = []

        norm_claims.append({
            "claim_id": cid,
            "claim_text": normalize_ws(c.get("claim_text")),
            "claim_stance": stance,
            "epistemic_strength": strength,
            "conditions": [normalize_ws(x) for x in conds if normalize_ws(x)],
            "scope_boundaries": [normalize_ws(x) for x in scopes if normalize_ws(x)],
            "linked_data_ids": [normalize_ws(x) for x in (c.get("linked_data_ids") or []) if normalize_ws(x)],
            "evidence": ev_list,
        })

    # 2. Normalize quantitative data_records
    norm_records: List[Dict[str, Any]] = []
    for idx, rec in enumerate(draft.get("data_records") or [], start=1):
        if not isinstance(rec, dict):
            continue
        did = normalize_ws(rec.get("data_id")) or f"DAT_{idx:03d}"
        status = normalize_ws(rec.get("status") or "reported").lower()
        if status not in VALID_FIELD_STATUSES:
            warnings.append(f"{did}: invalid status '{status}', defaulted to 'extraction_failed'.")
            status = "extraction_failed"
        attr = normalize_ws(rec.get("attribution") or "author_own").lower()
        if attr not in VALID_ATTRIBUTIONS:
            attr = "author_own"

        raw_val = normalize_ws(rec.get("raw_value"))
        if status in ("not_reported", "extraction_failed"):
            num_val = None
            if not raw_val or raw_val in ("0", "0.0"):
                raw_val = "[NOT_REPORTED]" if status == "not_reported" else "[EXTRACTION_FAILED]"
        else:
            num_val = parse_numeric_scalar(rec.get("numeric_value"))
            if num_val is None:
                num_val = parse_numeric_scalar(raw_val)

        unit = normalize_ws(rec.get("unit") or rec.get("units")) or "[NOT_REPORTED]"
        err_val = normalize_ws(rec.get("error_value")) or "[NOT_REPORTED]"
        err_type = normalize_ws(rec.get("error_type")) or "[NOT_REPORTED]"
        if err_val not in ("", "[NOT_REPORTED]") and err_type in ("", "[NOT_REPORTED]"):
            err_type = "[ERROR_TYPE_NOT_REPORTED]"
            missing_error_type_warnings.append({
                "item_id": did,
                "reason": f"Error bar '{err_val}' lacks explicit dispersion type (SD/SEM/95% CI/IQR).",
            })

        metric = normalize_ws(rec.get("metric"))
        condition = normalize_ws(rec.get("condition") or rec.get("experimental_condition")) or "[NOT_REPORTED]"
        if status == "reported":
            if unit == "[NOT_REPORTED]" and metric.lower() not in DIMENSIONLESS_METRICS and not any(k in metric.lower() for k in DIMENSIONLESS_METRICS):
                missing_unit_warnings.append({"item_id": did, "metric": metric, "reason": "Reported quantitative record has [NOT_REPORTED] unit."})
            if condition == "[NOT_REPORTED]":
                missing_condition_warnings.append({"item_id": did, "metric": metric, "reason": "Reported quantitative record lacks bound experimental condition."})

        loc = sanitize_locator(rec.get("source_locator") or rec, lookups, warnings, did)
        quote = normalize_ws(rec.get("verbatim_quote") or rec.get("quote"))

        # Attribution check on data_record
        if attr == "author_own" and status == "reported":
            pid = loc.get("paragraph_id")
            p_obj = lookups["paras_by_id"].get(pid) if pid else None
            probe = quote or (p_obj["text"] if p_obj else "")
            if probe and RE_CITED_STRONG.search(probe) and not RE_AUTHOR_STRONG.search(probe):
                citation_warnings.append({
                    "item_id": did,
                    "kind": "data_record",
                    "tag": "[CITED_PRIOR_WORK]",
                    "paragraph_id": pid,
                    "reason": "Data record labeled author_own matches prior-work citation cues.",
                })

        norm_records.append({
            "data_id": did,
            "field_id": normalize_ws(rec.get("field_id")) or None,
            "status": status,
            "attribution": attr,
            "subject_or_method": normalize_ws(rec.get("subject_or_method")) or "[NOT_REPORTED]",
            "metric": metric or "[NOT_REPORTED]",
            "raw_value": raw_val or "[NOT_REPORTED]",
            "numeric_value": num_val,
            "unit": unit,
            "error_value": err_val,
            "error_type": err_type,
            "sample_size": normalize_ws(rec.get("sample_size")) or "[NOT_REPORTED]",
            "baseline": normalize_ws(rec.get("baseline") or rec.get("comparator")) or "[NOT_REPORTED]",
            "delta_vs_baseline": normalize_ws(rec.get("delta_vs_baseline")) or "[NOT_REPORTED]",
            "p_value": normalize_ws(rec.get("p_value")) or "[NOT_REPORTED]",
            "condition": condition,
            "source_locator": loc,
            "verbatim_quote": quote,
        })

    # 3. Normalize field_results (strict 1-to-1 with /input/target-fields.json if present)
    draft_fields_by_id: Dict[str, Dict[str, Any]] = {}
    for fr in draft.get("field_results") or []:
        if isinstance(fr, dict) and fr.get("field_id"):
            draft_fields_by_id[str(fr["field_id"]).strip()] = fr

    target_fields = source_index.get("target_fields") or []
    ordered_fids: List[str] = [tf["field_id"] for tf in target_fields] if target_fields else list(draft_fields_by_id.keys())

    norm_fields: List[Dict[str, Any]] = []
    for fid in ordered_fids:
        raw_fr = draft_fields_by_id.get(fid)
        if raw_fr is None:
            warnings.append(f"Requested target field_id '{fid}' missing from draft; auto-populated as extraction_failed.")
            norm_fields.append({
                "field_id": fid,
                "status": "extraction_failed",
                "scalar": None,
                "raw_value": "[EXTRACTION_FAILED]",
                "units": "[NOT_REPORTED]",
                "error_value": "[NOT_REPORTED]",
                "error_type": "[NOT_REPORTED]",
                "statistic": "[NOT_REPORTED]",
                "sample_size": "[NOT_REPORTED]",
                "experimental_condition": "[NOT_REPORTED]",
                "comparator": "[NOT_REPORTED]",
                "attribution": "author_own",
                "paragraph_id": None,
                "source_locator": {},
                "verbatim_quote": "",
                "conflict_details": None,
                "notes": "Requested field_id was omitted from draft.",
            })
            continue

        status = normalize_ws(raw_fr.get("status") or "not_reported").lower()
        if status not in VALID_FIELD_STATUSES:
            warnings.append(f"field_id '{fid}': invalid status '{status}', defaulted to 'extraction_failed'.")
            status = "extraction_failed"

        raw_val = normalize_ws(raw_fr.get("raw_value"))
        if status in ("not_reported", "extraction_failed"):
            scalar = None
            if not raw_val or raw_val in ("0", "0.0"):
                raw_val = "[NOT_REPORTED]" if status == "not_reported" else "[EXTRACTION_FAILED]"
        else:
            scalar = parse_numeric_scalar(raw_fr.get("scalar"))
            if scalar is None:
                scalar = parse_numeric_scalar(raw_val)

        loc = sanitize_locator(raw_fr.get("source_locator") or raw_fr, lookups, warnings, f"field:{fid}")
        pid = normalize_ws(raw_fr.get("paragraph_id")) or loc.get("paragraph_id")
        if pid and not loc.get("paragraph_id"):
            loc["paragraph_id"] = pid
        quote = normalize_ws(raw_fr.get("verbatim_quote") or raw_fr.get("quote"))
        attr = normalize_ws(raw_fr.get("attribution") or "author_own").lower()
        if attr not in VALID_ATTRIBUTIONS:
            attr = "author_own"

        err_val = normalize_ws(raw_fr.get("error_value")) or "[NOT_REPORTED]"
        err_type = normalize_ws(raw_fr.get("error_type")) or "[NOT_REPORTED]"
        if err_val not in ("", "[NOT_REPORTED]") and err_type in ("", "[NOT_REPORTED]"):
            err_type = "[ERROR_TYPE_NOT_REPORTED]"

        norm_fields.append({
            "field_id": fid,
            "status": status,
            "scalar": scalar,
            "raw_value": raw_val or ("[NOT_REPORTED]" if status == "not_reported" else "[EXTRACTION_FAILED]"),
            "units": normalize_ws(raw_fr.get("units") or raw_fr.get("unit")) or "[NOT_REPORTED]",
            "error_value": err_val,
            "error_type": err_type,
            "statistic": normalize_ws(raw_fr.get("statistic") or raw_fr.get("metric")) or "[NOT_REPORTED]",
            "sample_size": normalize_ws(raw_fr.get("sample_size")) or "[NOT_REPORTED]",
            "experimental_condition": normalize_ws(raw_fr.get("experimental_condition") or raw_fr.get("condition")) or "[NOT_REPORTED]",
            "comparator": normalize_ws(raw_fr.get("comparator") or raw_fr.get("baseline")) or "[NOT_REPORTED]",
            "attribution": attr,
            "paragraph_id": pid,
            "source_locator": loc,
            "verbatim_quote": quote,
            "conflict_details": raw_fr.get("conflict_details"),
            "notes": normalize_ws(raw_fr.get("notes")),
        })

    # 4. Detect internal numeric conflicts across normalized data_records
    conflicts: List[Dict[str, Any]] = []
    seen_conflict_keys: set = set()
    for cf in draft.get("conflicts") or []:
        if isinstance(cf, dict):
            item = dict(cf)
            item.setdefault("tag", "[CONFLICT_IN_SOURCE]")
            conflicts.append(item)
            seen_conflict_keys.add(normalize_ws(item.get("metric")).lower())

    grouped: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for rec in norm_records:
        if rec["status"] == "reported" and rec["numeric_value"] is not None:
            k = (
                rec["subject_or_method"].lower(),
                rec["metric"].lower(),
                rec["condition"].lower(),
            )
            grouped.setdefault(k, []).append(rec)

    cf_seq = len(conflicts)
    for (subj, met, cond), items in grouped.items():
        vals = sorted({round(r["numeric_value"], 8) for r in items if r["numeric_value"] is not None})
        if len(vals) >= 2:
            # Distinguish rounding from material discrepancy
            span_diff = max(vals) - min(vals)
            rel_diff = span_diff / max(abs(vals[0]), 1e-9)
            severity = "rounding_difference" if (span_diff <= 0.05 and rel_diff <= 0.01) else "material_conflict"
            cf_seq += 1
            conflicts.append({
                "conflict_id": f"CF_{cf_seq:03d}",
                "tag": "[CONFLICT_IN_SOURCE]",
                "subject_or_method": subj,
                "metric": met,
                "condition": cond,
                "severity": severity,
                "values_observed": [
                    {
                        "data_id": r["data_id"],
                        "raw_value": r["raw_value"],
                        "numeric_value": r["numeric_value"],
                        "unit": r["unit"],
                        "source_locator": r["source_locator"],
                    }
                    for r in items
                ],
                "description": f"Conflicting values {vals} detected across sources for ({subj}, {met}) under condition '{cond}'.",
            })

    # Merge any unacknowledged index-level text-vs-table conflict hints
    for hint in source_index.get("cross_source_conflict_hints") or []:
        mk = normalize_ws(hint.get("metric")).lower()
        if mk and mk not in seen_conflict_keys and not any(normalize_ws(c.get("metric")).lower() == mk for c in conflicts):
            cf_seq += 1
            conflicts.append({
                "conflict_id": f"CF_{cf_seq:03d}",
                "tag": "[CONFLICT_IN_SOURCE]",
                "metric": hint.get("metric"),
                "severity": "needs_review",
                "source_a": hint.get("text_occurrence"),
                "source_b": hint.get("table_occurrence"),
                "description": hint.get("note"),
            })

    # 5. Unreported & figure-only register
    unreported_register: List[Dict[str, Any]] = []
    seen_uf: set = set()
    for item in draft.get("unreported_and_figure_only") or []:
        if isinstance(item, dict):
            key = (normalize_ws(item.get("label")), normalize_ws(item.get("tag")))
            seen_uf.add(key)
            unreported_register.append(item)

    for fr in norm_fields:
        if fr["status"] in ("not_reported", "extraction_failed"):
            tag = "[FIGURE_ONLY_UNREADABLE]" if "figure" in fr["notes"].lower() or fr["raw_value"] == "[FIGURE_ONLY_UNREADABLE]" else (
                "[NOT_REPORTED]" if fr["status"] == "not_reported" else "[EXTRACTION_FAILED]"
            )
            key = (fr["field_id"], tag)
            if key not in seen_uf:
                seen_uf.add(key)
                unreported_register.append({
                    "item_id": f"UF_FIELD_{fr['field_id']}",
                    "field_id": fr["field_id"],
                    "status": fr["status"],
                    "tag": tag,
                    "label": fr["field_id"],
                    "source_locator": fr["source_locator"],
                    "reason": fr["notes"] or f"Target field {fr['field_id']} marked {fr['status']}.",
                })

    for fc in source_index.get("figure_only_candidates") or []:
        key = (normalize_ws(fc.get("figure_ref")), "[FIGURE_ONLY_UNREADABLE]")
        if key not in seen_uf:
            seen_uf.add(key)
            unreported_register.append({
                "item_id": f"UF_FIG_{len(unreported_register) + 1:03d}",
                "status": "extraction_failed",
                "tag": "[FIGURE_ONLY_UNREADABLE]",
                "label": fc.get("figure_ref"),
                "source_locator": {
                    "source_file": fc.get("source_file"),
                    "page": fc.get("page"),
                    "paragraph_id": fc.get("paragraph_id"),
                    "figure_id": fc.get("figure_id"),
                },
                "reason": fc.get("reason"),
            })

    # 6. Sources and uncertainty
    sources = [
        {
            "source_file": d["source_file"],
            "format": d["format"],
            "is_pdf": d["is_pdf"],
            "backend": d["backend"],
            "status": d["status"],
            "page_count": d["page_count"],
            "sha256": d.get("sha256"),
        }
        for d in source_index.get("documents", [])
    ]
    uncertainty: List[str] = []
    for u in (draft.get("uncertainty") or []) + (source_index.get("runtime_warnings") or []) + warnings:
        su = normalize_ws(u)
        if su and su not in uncertainty:
            uncertainty.append(su)

    overall_status = normalize_ws(draft.get("status") or "completed").lower()
    if overall_status not in ("completed", "partial", "insufficient_evidence", "failed"):
        overall_status = "partial"
    if not sources:
        overall_status = "insufficient_evidence"

    return {
        "schema_version": SCHEMA_VERSION,
        "extraction_rubric_ref": "resources/extraction_schema_rubric.json",
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "case_id": draft.get("case_id") or source_index.get("case_id"),
        "status": overall_status,
        "summary": normalize_ws(draft.get("summary")) or "Structured conclusions, experimental conditions, and quantitative data records extracted with verbatim provenance.",
        "field_results": norm_fields,
        "claims": norm_claims,
        "data_records": norm_records,
        "conflicts": conflicts,
        "unreported_and_figure_only": unreported_register,
        "quality_checks": {
            "builder_warnings": warnings,
            "citation_attribution_warnings": citation_warnings,
            "epistemic_hedging_warnings": epistemic_warnings,
            "missing_unit_warnings": missing_unit_warnings,
            "missing_condition_warnings": missing_condition_warnings,
            "missing_error_type_warnings": missing_error_type_warnings,
        },
        "sources": sources,
        "uncertainty": uncertainty,
        "extra_contract_fields": draft.get("extra_contract_fields") if isinstance(draft.get("extra_contract_fields"), dict) else {},
    }


def _csv_clean(val: Any, is_numeric: bool = False) -> str:
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return ""
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        return f"{val:g}"
    s = normalize_ws(val)
    if s.lower() in ("nan", "none", "null"):
        return "" if is_numeric else "[NOT_REPORTED]"
    return s


def export_csv(records: List[Dict[str, Any]], out_csv: Path) -> None:
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
    writer.writeheader()
    for r in records:
        loc = r.get("source_locator") or {}
        row = {
            "data_id": _csv_clean(r.get("data_id")),
            "field_id": _csv_clean(r.get("field_id")),
            "status": _csv_clean(r.get("status")),
            "attribution": _csv_clean(r.get("attribution")),
            "subject_or_method": _csv_clean(r.get("subject_or_method")),
            "metric": _csv_clean(r.get("metric")),
            "raw_value": _csv_clean(r.get("raw_value")),
            "numeric_value": _csv_clean(r.get("numeric_value"), is_numeric=True),
            "unit": _csv_clean(r.get("unit")),
            "error_value": _csv_clean(r.get("error_value")),
            "error_type": _csv_clean(r.get("error_type")),
            "sample_size": _csv_clean(r.get("sample_size")),
            "baseline": _csv_clean(r.get("baseline")),
            "delta_vs_baseline": _csv_clean(r.get("delta_vs_baseline")),
            "p_value": _csv_clean(r.get("p_value")),
            "condition": _csv_clean(r.get("condition")),
            "source_file": _csv_clean(loc.get("source_file")),
            "page": _csv_clean(loc.get("page"), is_numeric=True),
            "section_id": _csv_clean(loc.get("section_id")),
            "paragraph_id": _csv_clean(loc.get("paragraph_id")),
            "table_id": _csv_clean(loc.get("table_id")),
            "row_index": _csv_clean(loc.get("row_index"), is_numeric=True),
            "col_index": _csv_clean(loc.get("col_index"), is_numeric=True),
            "figure_id": _csv_clean(loc.get("figure_id")),
            "verbatim_quote": _csv_clean(r.get("verbatim_quote")),
        }
        writer.writerow(row)
    out_csv.write_text(buf.getvalue(), encoding="utf-8", newline="\n")


def _fmt_loc(loc: Dict[str, Any]) -> str:
    if not isinstance(loc, dict):
        return "[NOT_REPORTED]"
    parts: List[str] = []
    if loc.get("source_file"):
        parts.append(str(loc["source_file"]))
    if loc.get("page") is not None:
        parts.append(f"p.{loc['page']}")
    if loc.get("section_id"):
        parts.append(str(loc["section_id"]))
    if loc.get("paragraph_id"):
        parts.append(str(loc["paragraph_id"]))
    if loc.get("table_id"):
        tref = str(loc["table_id"])
        if loc.get("row_index") is not None:
            tref += f":r{loc['row_index']}"
        if loc.get("col_index") is not None:
            tref += f":c{loc['col_index']}"
        parts.append(tref)
    if loc.get("figure_id"):
        parts.append(str(loc["figure_id"]))
    return " / ".join(parts) if parts else "[NOT_REPORTED]"


def _md_esc(val: Any) -> str:
    return normalize_ws(val).replace("|", "\\|")


def export_markdown_report(bundle: Dict[str, Any], out_md: Path) -> None:
    src_summary = ", ".join(
        "`{sf}` ({fmt}, {st})".format(sf=s["source_file"], fmt=s["format"], st=s["status"])
        for s in bundle.get("sources", [])
    ) or "[NONE]"
    lines: List[str] = [
        "# Scientific Claim & Quantitative Data Extraction Report",
        "",
        f"- **Case ID**: `{bundle.get('case_id') or '[NOT_REPORTED]'}`",
        f"- **Run Status**: `{bundle.get('status')}`",
        f"- **Schema / Rubric**: `{bundle.get('schema_version')}` (`{bundle.get('extraction_rubric_ref')}`)",
        f"- **Generated At (UTC)**: `{bundle.get('generated_at')}`",
        f"- **Sources Indexed**: {src_summary}",
        "",
        "## 1. Executive Summary",
        "",
        bundle.get("summary", ""),
        "",
    ]

    if bundle.get("field_results"):
        lines.extend([
            "## 2. Target Fields Extraction Ledger (`target-fields.json`)",
            "",
            "| Field ID | Status | Raw Value | Scalar | Units | Error | Statistic | Condition | Comparator | Attribution | Locator | Verbatim Quote |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|",
        ])
        for fr in bundle["field_results"]:
            err = fr["error_value"] if fr["error_value"] == "[NOT_REPORTED]" else f"{fr['error_value']} ({fr['error_type']})"
            lines.append(
                "| "
                + " | ".join([
                    _md_esc(fr["field_id"]),
                    f"`{fr['status']}`",
                    _md_esc(fr["raw_value"]),
                    _md_esc("" if fr["scalar"] is None else fr["scalar"]),
                    _md_esc(fr["units"]),
                    _md_esc(err),
                    _md_esc(fr["statistic"]),
                    _md_esc(fr["experimental_condition"]),
                    _md_esc(fr["comparator"]),
                    f"`{fr['attribution']}`",
                    _md_esc(_fmt_loc(fr["source_locator"])),
                    _md_esc(fr["verbatim_quote"][:140]),
                ])
                + " |"
            )
        lines.append("")

    lines.extend([
        "## 3. Key Conclusions Ledger (Author Findings vs. Cited Prior Work vs. Speculation)",
        "",
    ])
    stance_order = [
        ("author_finding", "Author's Own Findings"),
        ("limitation", "Limitations & Scope Boundaries"),
        ("speculative_hypothesis", "Speculative Hypotheses / Suggestions"),
        ("cited_prior_work", "Cited Prior Work (`[CITED_PRIOR_WORK]`)"),
        ("methodological_note", "Methodological Notes"),
    ]
    if not bundle.get("claims"):
        lines.append("_No claims recorded._\n")
    else:
        for stance_key, heading in stance_order:
            subset = [c for c in bundle["claims"] if c["claim_stance"] == stance_key]
            if not subset:
                continue
            lines.append(f"### {heading}")
            lines.append("")
            for c in subset:
                ev_str = "; ".join(f"{_fmt_loc(e['source_locator'])} — \"{e['verbatim_quote'][:140]}\"" for e in c.get("evidence", [])) or "[NOT_REPORTED]"
                cond_str = "; ".join(c.get("conditions", [])) or "[NOT_REPORTED]"
                scope_str = "; ".join(c.get("scope_boundaries", [])) or "[NOT_REPORTED]"
                lines.append(f"- **{c['claim_id']}** (`{c['epistemic_strength']}`): {c['claim_text']}")
                lines.append(f"  - **Conditions**: {cond_str}")
                lines.append(f"  - **Scope / Limits**: {scope_str}")
                lines.append(f"  - **Linked Data IDs**: {', '.join(c.get('linked_data_ids', [])) or '[NONE]'}")
                lines.append(f"  - **Evidence**: {ev_str}")
            lines.append("")

    lines.extend([
        "## 4. Structured Quantitative Data Table",
        "",
    ])
    if not bundle.get("data_records"):
        lines.append("_No quantitative data records extracted._\n")
    else:
        lines.extend([
            "| Data ID | Status | Attr | Subject / Method | Metric | Raw Value | Unit | Error | n | Baseline | p-value | Condition | Locator |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ])
        for r in bundle["data_records"]:
            err = r["error_value"] if r["error_value"] == "[NOT_REPORTED]" else f"{r['error_value']} ({r['error_type']})"
            lines.append(
                "| "
                + " | ".join([
                    _md_esc(r["data_id"]),
                    f"`{r['status']}`",
                    f"`{r['attribution']}`",
                    _md_esc(r["subject_or_method"]),
                    _md_esc(r["metric"]),
                    _md_esc(r["raw_value"]),
                    _md_esc(r["unit"]),
                    _md_esc(err),
                    _md_esc(r["sample_size"]),
                    _md_esc(r["baseline"]),
                    _md_esc(r["p_value"]),
                    _md_esc(r["condition"]),
                    _md_esc(_fmt_loc(r["source_locator"])),
                ])
                + " |"
            )
        lines.append("")

    lines.extend([
        "## 5. Cross-Source Conflicts Log (`[CONFLICT_IN_SOURCE]`)",
        "",
    ])
    if not bundle.get("conflicts"):
        lines.append("_No cross-source numeric conflicts detected._\n")
    else:
        for cf in bundle["conflicts"]:
            lines.append(f"- **{cf.get('conflict_id', 'CF')}** `{cf.get('tag', '[CONFLICT_IN_SOURCE]')}` (`{cf.get('severity', 'needs_review')}`): {cf.get('description', '')}")
        lines.append("")

    lines.extend([
        "## 6. Unreported & Figure-Only Register (`[NOT_REPORTED]` vs `[FIGURE_ONLY_UNREADABLE]`)",
        "",
    ])
    if not bundle.get("unreported_and_figure_only"):
        lines.append("_No unreported or figure-only items registered._\n")
    else:
        for u in bundle["unreported_and_figure_only"]:
            lines.append(f"- **{u.get('item_id', 'UF')}** `{u.get('tag', '[NOT_REPORTED]')}` (`{u.get('status', 'not_reported')}`): **{u.get('label', '')}** at `{_fmt_loc(u.get('source_locator') or {})}` — {u.get('reason', '')}")
        lines.append("")

    lines.extend([
        "## 7. Uncertainty, Quality Alerts & Reproducibility",
        "",
    ])
    qc = bundle.get("quality_checks") or {}
    lines.append(f"- Citation misattribution alerts: `{len(qc.get('citation_attribution_warnings', []))}`")
    lines.append(f"- Epistemic hedging alerts: `{len(qc.get('epistemic_hedging_warnings', []))}`")
    lines.append(f"- Missing unit alerts: `{len(qc.get('missing_unit_warnings', []))}`")
    lines.append(f"- Missing condition alerts: `{len(qc.get('missing_condition_warnings', []))}`")
    lines.append(f"- Missing error-bar type alerts: `{len(qc.get('missing_error_type_warnings', []))}`")
    if bundle.get("uncertainty"):
        lines.append("")
        lines.append("### Uncertainty & Runtime Notes")
        for u in bundle["uncertainty"]:
            lines.append(f"- {u}")
    lines.append("")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def build_harbor_result(
    bundle: Dict[str, Any],
    source_index: Dict[str, Any],
    artifact_paths: Dict[str, str],
    stage_note: str,
    existing_result_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Assemble /app/output/result.json honoring case_id and ALL output_contract fields."""
    prev_changes: List[Dict[str, Any]] = []
    if existing_result_path and existing_result_path.is_file():
        try:
            prev = json.loads(existing_result_path.read_text(encoding="utf-8"))
            if isinstance(prev.get("change_records"), list):
                prev_changes = list(prev["change_records"])
        except Exception:
            pass

    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    change_records = prev_changes + [
        {
            "timestamp": now_utc,
            "stage": stage_note,
            "summary": (
                f"status={bundle['status']}, fields={len(bundle['field_results'])}, "
                f"claims={len(bundle['claims'])}, data_records={len(bundle['data_records'])}, "
                f"conflicts={len(bundle['conflicts'])}"
            ),
        }
    ]

    result: Dict[str, Any] = {
        "case_id": source_index.get("case_id") if source_index.get("case_id") is not None else bundle.get("case_id"),
        "status": bundle["status"],
        "summary": bundle["summary"],
        "field_results": bundle["field_results"],
        "claims": bundle["claims"],
        "data_records": bundle["data_records"],
        "conflicts": bundle["conflicts"],
        "unreported_and_figure_only": bundle["unreported_and_figure_only"],
        "sources": bundle["sources"],
        "uncertainty": bundle["uncertainty"],
        "change_records": change_records,
        "artifacts": artifact_paths,
        "extraction_rubric_ref": bundle.get("extraction_rubric_ref"),
    }

    # Merge any user-provided custom contract fields first
    for k, v in (bundle.get("extra_contract_fields") or {}).items():
        result[k] = v

    # Ensure every key declared in /input/case.json output_contract is present!
    required_keys = extract_required_contract_keys(source_index.get("output_contract"))
    alias_map: Dict[str, Any] = {
        "case_id": result["case_id"],
        "status": result["status"],
        "summary": result["summary"],
        "answer": result["summary"],
        "fields": result["field_results"],
        "extracted_fields": result["field_results"],
        "target_field_results": result["field_results"],
        "field_extractions": result["field_results"],
        "results": result["field_results"] if result["field_results"] else result["data_records"],
        "conclusions": result["claims"],
        "claims": result["claims"],
        "records": result["data_records"],
        "data": result["data_records"],
        "data_records": result["data_records"],
        "quantitative_records": result["data_records"],
        "extracted_data": result["data_records"],
        "conflicts": result["conflicts"],
        "unreported": result["unreported_and_figure_only"],
        "unreported_fields": result["unreported_and_figure_only"],
        "sources": result["sources"],
        "evidence": [
            {"claim_id": c["claim_id"], "evidence": c["evidence"]}
            for c in result["claims"]
        ],
        "uncertainty": result["uncertainty"],
        "change_records": result["change_records"],
        "artifacts": result["artifacts"],
        "report": artifact_paths.get("extraction_report_md", ""),
    }
    for req_k in required_keys:
        if req_k not in result:
            if req_k in alias_map:
                result[req_k] = alias_map[req_k]
            else:
                result[req_k] = "[NOT_REPORTED]"

    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="Deterministic claim & quantitative data builder and Harbor exporter.")
    ap.add_argument("--source-index", required=True, help="Path to /app/work/source_index.json.")
    ap.add_argument("--case-brief", default=None, help="Optional path to /app/work/case_brief.json.")
    ap.add_argument("--init-checkpoint", default=None, help="Write Stage-2 early honest partial result.json checkpoint.")
    ap.add_argument("--auto-seed", default=None, help="Write zero-hallucination draft skeleton JSON.")
    ap.add_argument("--draft", default=None, help="Agent-refined extraction draft JSON to build final outputs.")
    ap.add_argument("--out-json", default=None, help="Output path for claims_and_data.json.")
    ap.add_argument("--out-csv", default=None, help="Output path for extracted_data.csv.")
    ap.add_argument("--out-md", default=None, help="Output path for extraction_report.md.")
    ap.add_argument("--out-result", default=None, help="Output path for Harbor /app/output/result.json.")
    args = ap.parse_args()

    idx_path = Path(args.source_index)
    if not idx_path.is_file():
        print(f"ERROR: source_index.json not found: {idx_path}", file=sys.stderr)
        sys.exit(2)
    source_index = json.loads(idx_path.read_text(encoding="utf-8"))
    case_brief: Dict[str, Any] = {}
    if args.case_brief and Path(args.case_brief).is_file():
        case_brief = json.loads(Path(args.case_brief).read_text(encoding="utf-8"))

    if args.auto_seed:
        seed = make_auto_seed(source_index, case_brief)
        p = Path(args.auto_seed)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(seed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"[claim_record_builder] auto-seed written -> {p} (fields={len(seed['field_results'])}, table_records={len(seed['data_records'])})")

    if args.init_checkpoint:
        seed = make_auto_seed(source_index, case_brief)
        seed["status"] = "partial"
        seed["summary"] = (
            "Stage-2 early checkpoint after deterministic source indexing. "
            "Table records and target-field locators are seeded; semantic verification of claims, "
            "conditions, comparators, and final field readings is in progress."
        )
        bundle = normalize_and_crosscheck(seed, source_index, case_brief)
        ckpt_path = Path(args.init_checkpoint)
        result_obj = build_harbor_result(
            bundle,
            source_index,
            artifact_paths={"source_index_json": str(idx_path)},
            stage_note="stage2_early_checkpoint",
            existing_result_path=ckpt_path,
        )
        ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        ckpt_path.write_text(json.dumps(result_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"[claim_record_builder] checkpoint written -> {ckpt_path} (case_id={result_obj.get('case_id')})")

    if args.draft:
        draft_path = Path(args.draft)
        if not draft_path.is_file():
            print(f"ERROR: draft JSON not found: {draft_path}", file=sys.stderr)
            sys.exit(2)
        draft = json.loads(draft_path.read_text(encoding="utf-8"))
        bundle = normalize_and_crosscheck(draft, source_index, case_brief)

        artifacts: Dict[str, str] = {}
        if args.out_json:
            oj = Path(args.out_json)
            oj.parent.mkdir(parents=True, exist_ok=True)
            oj.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            artifacts["claims_and_data_json"] = str(oj)
        if args.out_csv:
            oc = Path(args.out_csv)
            export_csv(bundle["data_records"], oc)
            artifacts["extracted_data_csv"] = str(oc)
        if args.out_md:
            om = Path(args.out_md)
            export_markdown_report(bundle, om)
            artifacts["extraction_report_md"] = str(om)
        if args.out_result:
            ores = Path(args.out_result)
            result_obj = build_harbor_result(
                bundle,
                source_index,
                artifact_paths=artifacts,
                stage_note="stage3_structured_build",
                existing_result_path=ores,
            )
            ores.parent.mkdir(parents=True, exist_ok=True)
            ores.write_text(json.dumps(result_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

        qc = bundle["quality_checks"]
        print(
            f"[claim_record_builder] OK | status={bundle['status']} "
            f"fields={len(bundle['field_results'])} claims={len(bundle['claims'])} "
            f"records={len(bundle['data_records'])} conflicts={len(bundle['conflicts'])} "
            f"alerts(cite={len(qc['citation_attribution_warnings'])},hedge={len(qc['epistemic_hedging_warnings'])},"
            f"unit={len(qc['missing_unit_warnings'])},cond={len(qc['missing_condition_warnings'])})"
        )

    if not any((args.init_checkpoint, args.auto_seed, args.draft)):
        print("ERROR: specify at least one action: --init-checkpoint, --auto-seed, or --draft", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
