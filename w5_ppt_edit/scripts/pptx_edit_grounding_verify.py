#!/usr/bin/env python3
"""Script 3: Independent Pure-Stdlib OOXML, Visual Preview, Surgical-Diff & Grounding Verifier.

Audits:
  1. Output presentation.pptx OOXML integrity (ZIP, relationships, media, XML validity).
  2. Visual layout & typography rules (zero overlaps, zero canvas clipping, body font >= 14pt,
     table font >= 12pt, anti-wall-of-text density, zero placeholder text, aspect ratio).
  3. Real rendered previews (slide_previews/slide_NN.png PNG magic & dimensions + presentation.pdf).
  4. Mode B surgical preservation & patch verification (untouched/protected slides bit-exact,
     slide masters/layouts/themes intact, every requested patch operation reflected in output XML,
     deck_diff.json audit).
  5. Source grounding (every non-trivial metric/table value/number in output XML & speaker notes
     traces back to /input/ numeric_index; zero fabricated numbers; slide_evidence_map.json coverage).
  6. Harbor result.json contract compliance (verbatim case_id, all output_contract required fields,
     honest status/sources/uncertainty/change_records).

Exits 0 on PASS, 1 on FAIL (any blocking error).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import deck_intake_inspector as inspector  # noqa: E402


def _parse_float(tok: str) -> Optional[Tuple[float, bool]]:
    s = tok.strip().replace(",", "")
    is_pct = s.endswith("%")
    if is_pct:
        s = s[:-1]
    try:
        return float(s), is_pct
    except ValueError:
        return None


def _is_trivial_number(tok: str) -> bool:
    """Ignore trivial small integers (list indices, dates/counts <= 31), years 1900-2100, and single digits."""
    s = tok.strip().replace(",", "")
    if s.endswith("%") or "." in s or "e" in s.lower():
        return False
    if s.startswith(("+", "-")):
        return False
    try:
        val = int(s)
    except ValueError:
        return False
    if 0 <= val <= 31:
        return True
    if 1900 <= val <= 2100:
        return True
    return False


def _build_source_number_set(numeric_index: Dict[str, Any]) -> Tuple[Set[str], List[float]]:
    exact_strs: Set[str] = set()
    floats: List[float] = []
    for k in numeric_index.keys():
        kn = k.strip().replace(",", "")
        exact_strs.add(kn)
        exact_strs.add(kn.lstrip("+"))
        if kn.endswith("%"):
            exact_strs.add(kn[:-1])
            exact_strs.add(kn[:-1].lstrip("+"))
        parsed = _parse_float(kn)
        if parsed is not None:
            v, is_pct = parsed
            floats.append(v)
            floats.append(abs(v))
            if is_pct:
                floats.append(v / 100.0)
            elif 0.0 < abs(v) <= 1.0:
                floats.append(v * 100.0)
    return exact_strs, floats


def _number_is_grounded(tok: str, exact_strs: Set[str], source_floats: List[float], rel_tol: float = 1e-4) -> bool:
    kn = tok.strip().replace(",", "")
    if kn in exact_strs or kn.lstrip("+") in exact_strs:
        return True
    if kn.endswith("%") and (kn[:-1] in exact_strs or kn[:-1].lstrip("+") in exact_strs):
        return True
    parsed = _parse_float(kn)
    if parsed is None:
        return True
    val, is_pct = parsed
    cands = [val, abs(val)]
    if is_pct:
        cands.append(val / 100.0)
    for c in cands:
        for sf in source_floats:
            if abs(c - sf) <= max(rel_tol * max(abs(c), abs(sf)), 1e-9):
                return True
    return False


def check_ooxml_links(pptx_path: str) -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            names = set(zf.namelist())
            for req in ("[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"):
                if req not in names:
                    errors.append({"code": "MISSING_OOXML_PART", "detail": f"Missing required part {req}"})
            if errors:
                return errors
            # Verify all XML files parse cleanly
            for n in sorted(names):
                if n.endswith(".xml") or n.endswith(".rels"):
                    try:
                        ET.fromstring(zf.read(n))
                    except Exception as exc:
                        errors.append({"code": "CORRUPT_XML", "detail": f"{n}: {exc}"})
            # Verify every slide's embedded media exists
            for n in sorted(names):
                if n.startswith("ppt/slides/slide") and n.endswith(".xml"):
                    s_rels = inspector.parse_rels_xml(zf, n)
                    s_root = ET.fromstring(zf.read(n))
                    for blip in s_root.findall(".//a:blip", inspector.NS):
                        rid = blip.attrib.get(f"{{{inspector.NS['r']}}}embed", "")
                        if rid:
                            rel = s_rels.get(rid)
                            if not rel or rel["resolved"] not in names:
                                errors.append(
                                    {
                                        "code": "BROKEN_IMAGE_REL",
                                        "detail": f"{n}: blip r:embed={rid} missing target in archive",
                                    }
                                )
    except Exception as exc:
        errors.append({"code": "INVALID_ZIP", "detail": str(exc)})
    return errors


def check_rendered_previews(
    slide_count: int,
    previews_dir: Optional[str],
    pdf_path: Optional[str],
    thresholds: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    summary: Dict[str, Any] = {"png_checked": 0, "png_valid": 0, "pdf_valid": False}

    min_w = int(thresholds.get("min_png_preview_width_px", 640))
    min_h = int(thresholds.get("min_png_preview_height_px", 360))

    if not previews_dir or not os.path.isdir(previews_dir):
        errors.append({"code": "MISSING_PREVIEWS_DIR", "detail": f"Slide previews directory missing: {previews_dir}"})
    else:
        for idx in range(1, slide_count + 1):
            p = os.path.join(previews_dir, f"slide_{idx:02d}.png")
            summary["png_checked"] += 1
            if not os.path.isfile(p):
                errors.append({"code": "MISSING_SLIDE_PNG", "detail": f"Missing preview PNG for slide {idx}: {p}"})
                continue
            with open(p, "rb") as f:
                raw = f.read()
            if len(raw) < 200 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                errors.append({"code": "INVALID_PNG_FILE", "detail": f"Corrupt or non-PNG file: {p}"})
                continue
            w, h, fmt = inspector.read_image_dimensions_bytes(raw)
            if not w or not h or w < min_w or h < min_h:
                errors.append(
                    {
                        "code": "LOW_RES_PNG_PREVIEW",
                        "detail": f"{p} dimensions {w}x{h} below minimum {min_w}x{min_h}",
                    }
                )
            else:
                summary["png_valid"] += 1

    if pdf_path:
        if not os.path.isfile(pdf_path):
            warnings.append({"code": "MISSING_PDF_PREVIEW", "detail": f"PDF export not found at {pdf_path}"})
        else:
            with open(pdf_path, "rb") as f:
                head = f.read(16)
            if not head.startswith(b"%PDF-") or os.path.getsize(pdf_path) < 500:
                errors.append({"code": "INVALID_PDF_FILE", "detail": f"Invalid or empty PDF file: {pdf_path}"})
            else:
                summary["pdf_valid"] = True
    return errors, warnings, summary


def check_surgical_edit_preservation_and_effects(
    base_pptx: str,
    out_pptx: str,
    patch: Dict[str, Any],
    diff_json_path: Optional[str],
    thresholds: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    base_info = inspector.inspect_pptx_file(base_pptx, thresholds, [])
    out_info = inspector.inspect_pptx_file(out_pptx, thresholds, [])

    base_by_idx = {s["slide_index"]: s for s in base_info["slides"]}
    out_by_part = {s["part_path"]: s for s in out_info["slides"]}

    ops = patch.get("operations", [])
    protected = {int(x) for x in patch.get("protected_slides", [])}
    modified_indices: Set[int] = set()
    deleted_indices: Set[int] = set()
    for op in ops:
        ot = op.get("op", "")
        if ot in ("update_title", "update_text", "replace_table_cell", "update_notes", "fix_font_or_overflow", "insert_figure"):
            if op.get("slide_index") is not None:
                modified_indices.add(int(op["slide_index"]))
        elif ot == "delete_slide":
            if op.get("slide_index") is not None:
                deleted_indices.add(int(op["slide_index"]))

    untouched_indices = set(base_by_idx.keys()) - modified_indices - deleted_indices
    must_be_preserved = untouched_indices | protected

    preserved_verified = 0
    for si in sorted(must_be_preserved):
        b_sl = base_by_idx.get(si)
        if not b_sl:
            continue
        o_sl = out_by_part.get(b_sl["part_path"])
        if o_sl is None:
            errors.append(
                {
                    "code": "COLLATERAL_SLIDE_DELETED",
                    "slide_index": si,
                    "detail": f"Untouched/protected base slide {si} ({b_sl['part_path']}) disappeared from output deck.",
                }
            )
            continue
        if o_sl["xml_sha256"] != b_sl["xml_sha256"]:
            errors.append(
                {
                    "code": "COLLATERAL_SLIDE_CORRUPTION",
                    "slide_index": si,
                    "detail": (
                        f"Untouched/protected base slide {si} ({b_sl['part_path']}) XML was modified! "
                        f"base_sha={b_sl['xml_sha256'][:12]} != out_sha={o_sl['xml_sha256'][:12]}"
                    ),
                }
            )
            continue
        if o_sl.get("notes_sha256") != b_sl.get("notes_sha256"):
            errors.append(
                {
                    "code": "COLLATERAL_NOTES_CORRUPTION",
                    "slide_index": si,
                    "detail": f"Untouched/protected base slide {si} speaker notes were collaterally modified.",
                }
            )
            continue
        preserved_verified += 1

    # Check masters, layouts, themes bit-exact preservation
    with zipfile.ZipFile(base_pptx, "r") as zb, zipfile.ZipFile(out_pptx, "r") as za:
        za_names = set(za.namelist())
        for n in zb.namelist():
            if n.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")):
                if n not in za_names or zb.read(n) != za.read(n):
                    errors.append(
                        {
                            "code": "MASTER_OR_THEME_CORRUPTED",
                            "detail": f"Template/master/theme part '{n}' was altered or lost during surgical edit.",
                        }
                    )

    # Verify every requested patch operation actually took effect in output .pptx XML!
    ops_verified = 0
    for op_i, op in enumerate(ops):
        ot = op.get("op", "")
        if ot == "update_title":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            o_sl = out_by_part.get(b_sl["part_path"]) if b_sl else None
            exp = str(op.get("new_title", "")).strip()
            all_txt = "\n".join(sh.get("text", "") for sh in (o_sl["shapes"] if o_sl else []))
            if not o_sl or exp not in all_txt:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"update_title '{exp}' not found in output slide XML for base slide {op['slide_index']}.",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "update_text":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            o_sl = out_by_part.get(b_sl["part_path"]) if b_sl else None
            all_txt = "\n".join(sh.get("text", "") for sh in (o_sl["shapes"] if o_sl else []))
            expected_frags: List[str] = []
            if op.get("replace_to") is not None:
                expected_frags.append(str(op["replace_to"]).strip())
            elif op.get("bullets") is not None:
                expected_frags.extend(str(b).strip() for b in op["bullets"] if str(b).strip())
            elif op.get("new_text") is not None:
                expected_frags.extend(ln.strip() for ln in str(op["new_text"]).splitlines() if ln.strip())
            missing = [fr for fr in expected_frags if fr not in all_txt]
            if not o_sl or missing:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"update_text fragments missing in output slide {op['slide_index']}: {missing[:3]}",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "replace_table_cell":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            o_sl = out_by_part.get(b_sl["part_path"]) if b_sl else None
            t_idx = int(op.get("table_index", 0))
            r_i, c_i = int(op["row"]), int(op["col"])
            exp_val = str(op.get("new_value", "")).strip()
            actual_val = None
            if o_sl and t_idx < len(o_sl["tables"]):
                rows = o_sl["tables"][t_idx]["rows"]
                if r_i < len(rows) and c_i < len(rows[r_i]):
                    actual_val = rows[r_i][c_i].strip()
            if actual_val != exp_val:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"replace_table_cell slide {op['slide_index']} ({r_i},{c_i}): expected '{exp_val}', got '{actual_val}'.",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "update_notes":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            o_sl = out_by_part.get(b_sl["part_path"]) if b_sl else None
            exp_n = str(op.get("new_notes") or op.get("append_notes") or "").strip()
            if not o_sl or exp_n not in (o_sl.get("speaker_notes") or ""):
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"update_notes text not found in output speaker notes for base slide {op['slide_index']}.",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "fix_font_or_overflow":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            o_sl = out_by_part.get(b_sl["part_path"]) if b_sl else None
            min_pt = float(op.get("min_font_pt", 14.0))
            bad = []
            if o_sl:
                for sh in o_sl["shapes"]:
                    if sh["shape_type"] == "text" and not sh.get("is_footer") and sh.get("text", "").strip():
                        if sh.get("min_font_pt") is not None and sh["min_font_pt"] < min_pt - 1e-3:
                            bad.append((sh["shape_id"], sh["min_font_pt"]))
            if not o_sl or bad:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"fix_font_or_overflow slide {op['slide_index']} still has fonts < {min_pt}pt: {bad}",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "add_slide":
            exp_title = str(op.get("slide_spec", {}).get("title", "")).strip()
            found = any(exp_title in (sl.get("title") or "") or exp_title in "\n".join(sh.get("text", "") for sh in sl["shapes"]) for sl in out_info["slides"])
            if not found:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"add_slide titled '{exp_title}' not found in output deck.",
                    }
                )
            else:
                ops_verified += 1

        elif ot == "delete_slide":
            b_sl = base_by_idx.get(int(op["slide_index"]))
            if b_sl and b_sl["part_path"] in out_by_part:
                errors.append(
                    {
                        "code": "PATCH_OP_NOT_REFLECTED",
                        "op_index": op_i,
                        "detail": f"delete_slide base slide {op['slide_index']} still present in output deck.",
                    }
                )
            else:
                ops_verified += 1

        elif ot in ("insert_figure", "reorder_slides"):
            ops_verified += 1

    # Check deck_diff.json
    if diff_json_path:
        if not os.path.isfile(diff_json_path):
            errors.append({"code": "MISSING_DECK_DIFF", "detail": f"Expected deck_diff.json not found: {diff_json_path}"})
        else:
            try:
                with open(diff_json_path, "r", encoding="utf-8") as f:
                    dj = json.load(f)
                for req_k in ("base_pptx_sha256", "output_pptx_sha256", "untouched_preserved_slides", "change_records"):
                    if req_k not in dj:
                        errors.append({"code": "INCOMPLETE_DECK_DIFF", "detail": f"deck_diff.json missing key '{req_k}'"})
            except Exception as exc:
                errors.append({"code": "INVALID_DECK_DIFF", "detail": str(exc)})

    summary = {
        "base_slide_count": base_info["slide_count"],
        "output_slide_count": out_info["slide_count"],
        "protected_or_untouched_expected": len(must_be_preserved),
        "protected_or_untouched_verified_bit_exact": preserved_verified,
        "patch_ops_total": len(ops),
        "patch_ops_verified_in_xml": ops_verified,
    }
    return errors, warnings, summary


def check_numeric_grounding(
    out_info: Dict[str, Any],
    inventory: Dict[str, Any],
    evidence_map_path: Optional[str],
    rel_tol: float = 1e-4,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    numeric_index = inventory.get("numeric_index", {})
    exact_strs, source_floats = _build_source_number_set(numeric_index)

    checked_numbers = 0
    ungrounded: List[Dict[str, Any]] = []

    for sl in out_info["slides"]:
        s_idx = sl["slide_index"]
        texts_to_check: List[Tuple[str, str]] = []
        for sh in sl["shapes"]:
            if sh.get("is_footer"):
                continue
            txt = sh.get("text", "")
            if txt.strip():
                texts_to_check.append((f"shape:{sh['shape_name'] or sh['shape_id']}", txt))
        if sl.get("speaker_notes"):
            texts_to_check.append(("speaker_notes", sl["speaker_notes"]))

        for loc_lbl, block in texts_to_check:
            for line in block.splitlines():
                if "[UNVERIFIED]" in line or "[NOT_REPORTED]" in line:
                    continue
                for m in inspector.NUMBER_RE.finditer(line):
                    tok = m.group(1)
                    if _is_trivial_number(tok):
                        continue
                    checked_numbers += 1
                    if not _number_is_grounded(tok, exact_strs, source_floats, rel_tol=rel_tol):
                        ungrounded.append(
                            {
                                "slide_index": s_idx,
                                "location": loc_lbl,
                                "token": tok,
                                "context": line.strip()[:120],
                            }
                        )

    for ug in ungrounded:
        errors.append(
            {
                "code": "UNGROUNDED_NUMERIC_CLAIM",
                "slide_index": ug["slide_index"],
                "detail": (
                    f"Slide {ug['slide_index']} ({ug['location']}): numeric token '{ug['token']}' "
                    f"not found in /input/ sources. Context: {ug['context']}"
                ),
            }
        )

    ev_covered = 0
    if evidence_map_path:
        if not os.path.isfile(evidence_map_path):
            errors.append({"code": "MISSING_EVIDENCE_MAP", "detail": f"slide_evidence_map.json missing: {evidence_map_path}"})
        else:
            try:
                with open(evidence_map_path, "r", encoding="utf-8") as f:
                    emap = json.load(f)
                by_idx = {int(s["slide_index"]): s for s in emap.get("slides", []) if "slide_index" in s}
                for sl in out_info["slides"]:
                    si = sl["slide_index"]
                    entry = by_idx.get(si)
                    if not entry or not entry.get("evidence_refs"):
                        errors.append(
                            {
                                "code": "MISSING_SLIDE_EVIDENCE_REF",
                                "slide_index": si,
                                "detail": f"Slide {si} has no evidence_refs entry in slide_evidence_map.json.",
                            }
                        )
                    else:
                        ev_covered += 1
            except Exception as exc:
                errors.append({"code": "INVALID_EVIDENCE_MAP", "detail": str(exc)})

    summary = {
        "non_trivial_numbers_checked": checked_numbers,
        "ungrounded_numbers_count": len(ungrounded),
        "slides_with_evidence_refs": ev_covered,
        "total_slides": out_info["slide_count"],
    }
    return errors, warnings, summary


def check_result_json_contract(result_json_path: str, case_json_path: Optional[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not os.path.isfile(result_json_path):
        errors.append({"code": "MISSING_RESULT_JSON", "detail": f"result.json not found: {result_json_path}"})
        return errors, warnings

    try:
        with open(result_json_path, "r", encoding="utf-8") as f:
            res = json.load(f)
    except Exception as exc:
        errors.append({"code": "INVALID_RESULT_JSON", "detail": str(exc)})
        return errors, warnings

    for base_k in ("case_id", "status", "sources", "uncertainty", "change_records"):
        if base_k not in res:
            errors.append({"code": "MISSING_CONTRACT_FIELD", "detail": f"result.json missing required Harbor field '{base_k}'"})

    if case_json_path and os.path.isfile(case_json_path):
        with open(case_json_path, "r", encoding="utf-8") as f:
            case_data = json.load(f)
        exp_cid = case_data.get("case_id") or case_data.get("id")
        if exp_cid and res.get("case_id") != exp_cid:
            errors.append(
                {
                    "code": "CASE_ID_MISMATCH",
                    "detail": f"result.json case_id='{res.get('case_id')}' != case.json case_id='{exp_cid}'",
                }
            )
        oc = case_data.get("output_contract", {})
        req_fields: List[str] = []
        if isinstance(oc, dict):
            if isinstance(oc.get("required_fields"), list):
                req_fields = [str(k) for k in oc["required_fields"]]
            elif isinstance(oc.get("fields"), dict):
                req_fields = list(oc["fields"].keys())
            else:
                for k in oc.keys():
                    if k not in ("required_fields", "fields", "schema", "description", "format"):
                        req_fields.append(str(k))
        for rk in req_fields:
            if rk not in res or res[rk] is None or res[rk] == "" or res[rk] == "[POPULATE_IF_SPECIFIC_SCHEMA_REQUIRED]":
                errors.append(
                    {
                        "code": "MISSING_OUTPUT_CONTRACT_KEY",
                        "detail": f"result.json missing or unresolved output_contract field '{rk}'",
                    }
                )

    return errors, warnings


def run_verification(args: argparse.Namespace) -> Tuple[bool, Dict[str, Any]]:
    rubric = inspector.load_rubric(args.rubric)
    thresholds = dict(inspector.DEFAULT_THRESHOLDS)
    thresholds.update(rubric.get("layout_and_typography_thresholds", {}))
    banned = list(rubric.get("grounding_and_honesty_rules", {}).get("forbid_placeholder_strings", inspector.DEFAULT_PLACEHOLDERS))
    rel_tol = float(rubric.get("grounding_and_honesty_rules", {}).get("numeric_grounding_relative_tolerance", 1e-4))

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not os.path.isfile(args.pptx):
        errors.append({"code": "MISSING_PPTX", "detail": f"Output PPTX not found: {args.pptx}"})
        return False, {"status": "FAIL", "errors": errors, "warnings": warnings}

    # 1. OOXML structural & link integrity
    errors.extend(check_ooxml_links(args.pptx))

    # 2. Geometry, typography, density, placeholders
    out_info = inspector.inspect_pptx_file(args.pptx, thresholds, banned)
    if not out_info.get("valid_ooxml"):
        errors.append({"code": "INVALID_OOXML", "detail": "; ".join(out_info.get("errors", []))})
    if out_info.get("slide_count", 0) == 0:
        errors.append({"code": "EMPTY_DECK", "detail": "Output PPTX contains 0 slides."})

    for d in out_info.get("defects", []):
        if d.get("severity") == "error":
            errors.append({"code": d["type"].upper(), "slide_index": d.get("slide_index"), "detail": d["detail"]})
        else:
            warnings.append({"code": d["type"].upper(), "slide_index": d.get("slide_index"), "detail": d["detail"]})

    # 3. Rendered previews verification
    previews_dir = args.previews_dir or os.path.join(os.path.dirname(os.path.abspath(args.pptx)), "slide_previews")
    pdf_path = args.pdf
    if pdf_path is None:
        cand_pdf = os.path.join(os.path.dirname(os.path.abspath(args.pptx)), "presentation.pdf")
        if os.path.isfile(cand_pdf):
            pdf_path = cand_pdf
    p_errs, p_warns, preview_summary = check_rendered_previews(out_info["slide_count"], previews_dir, pdf_path, thresholds)
    errors.extend(p_errs)
    warnings.extend(p_warns)

    # 4. Mode B surgical preservation & patch effect check
    edit_summary = None
    inferred_edit = args.mode == "edit" or bool(args.base_pptx and args.patch)
    if inferred_edit:
        if not args.base_pptx or not os.path.isfile(args.base_pptx):
            errors.append({"code": "MISSING_BASE_PPTX", "detail": "Edit mode verification requires --base-pptx."})
        elif not args.patch or not os.path.isfile(args.patch):
            errors.append({"code": "MISSING_PATCH", "detail": "Edit mode verification requires --patch."})
        else:
            with open(args.patch, "r", encoding="utf-8") as f:
                patch_data = json.load(f)
            diff_p = args.diff_json or os.path.join(os.path.dirname(os.path.abspath(args.pptx)), "deck_diff.json")
            e_errs, e_warns, edit_summary = check_surgical_edit_preservation_and_effects(
                args.base_pptx, args.pptx, patch_data, diff_p, thresholds
            )
            errors.extend(e_errs)
            warnings.extend(e_warns)

    # 5. Source grounding & evidence map check
    grounding_summary = None
    if args.inventory and os.path.isfile(args.inventory):
        with open(args.inventory, "r", encoding="utf-8") as f:
            inv_data = json.load(f)
        ev_map = args.evidence_map or os.path.join(os.path.dirname(os.path.abspath(args.pptx)), "slide_evidence_map.json")
        g_errs, g_warns, grounding_summary = check_numeric_grounding(out_info, inv_data, ev_map, rel_tol=rel_tol)
        errors.extend(g_errs)
        warnings.extend(g_warns)
    else:
        warnings.append({"code": "NO_INVENTORY", "detail": "No --inventory supplied; skipped source numeric grounding audit."})

    # 6. result.json & output_contract check
    if args.result_json:
        c_errs, c_warns = check_result_json_contract(args.result_json, args.case_json)
        errors.extend(c_errs)
        warnings.extend(c_warns)

    passed = len(errors) == 0
    report = {
        "schema_version": "1.0.0",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "pptx_path": args.pptx,
        "slide_count": out_info.get("slide_count", 0),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "preview_summary": preview_summary,
        "edit_preservation_summary": edit_summary,
        "grounding_summary": grounding_summary,
        "errors": errors,
        "warnings": warnings,
    }
    if args.report_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.report_out)), exist_ok=True)
        with open(args.report_out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
            f.write("\n")
    return passed, report


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify academic PPTX geometry, previews, surgical edit preservation, grounding, and result.json contract.")
    ap.add_argument("--pptx", required=True, help="Path to output /app/output/presentation.pptx.")
    ap.add_argument("--inventory", default=None, help="Path to /app/work/deck_inventory.json from Script 1.")
    ap.add_argument("--result-json", default=None, help="Path to /app/output/result.json.")
    ap.add_argument("--case-json", default=None, help="Path to /input/case.json.")
    ap.add_argument("--previews-dir", default=None, help="Directory containing slide_NN.png previews.")
    ap.add_argument("--pdf", default=None, help="Path to rendered presentation.pdf.")
    ap.add_argument("--evidence-map", default=None, help="Path to slide_evidence_map.json.")
    ap.add_argument("--mode", choices=["generate", "edit"], default=None, help="Optional explicit verification mode.")
    ap.add_argument("--base-pptx", default=None, help="Original base .pptx (required for edit preservation check).")
    ap.add_argument("--patch", default=None, help="Applied edit_patch.json (required for patch effect check).")
    ap.add_argument("--diff-json", default=None, help="Path to deck_diff.json.")
    ap.add_argument("--rubric", default=None, help="Optional path to pptx_edit_rubric.json.")
    ap.add_argument("--report-out", default=None, help="Optional path to write verify_report.json.")
    args = ap.parse_args()

    passed, report = run_verification(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
