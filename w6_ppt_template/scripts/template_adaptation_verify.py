#!/usr/bin/env python3
"""
Script 3: Independent Pure-Stdlib OOXML, Visual Preview, Content Conservation & Harbor Contract Verifier.

Independently audits:
  1. Template Fidelity & OOXML Inheritance (dimensions, aspect ratio, .potx MIME guard,
     slide->slideLayout->slideMaster->theme chain, theme palette, declared [FONT_SUBSTITUTED] fonts)
  2. Geometry, Safe-Zone, Readability & Batch Consistency (zero canvas overflow, zero footer/logo
     collisions, zero pairwise overlaps, text-height overflow check, typography minimums >= 14pt body
     / >= 22pt title, WCAG contrast, image aspect-ratio lock, batch title-anchor stability)
  3. 100% Content Conservation & Evidence Traceability (no dropped slides, 100% source numbers &
     table cells preserved verbatim, speaker notes preserved, figure/table citation grounding)
  4. Exported Render Artifacts (real %PDF- matching slide count, real non-blank PNGs matching slide count)
  5. Harbor Runtime Output Contract (verbatim case_id, all required output_contract keys, honest disclosures)
"""

import argparse
from collections import Counter
import json
import posixpath
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

EMU_PER_INCH = 914400.0
NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = SKILL_ROOT / "resources"

NUM_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?)"
    r"(?![A-Za-z0-9_])"
)
FIG_TABLE_REF_PATTERN = re.compile(
    r"\b(?:Fig(?:ure|\.)?|Table|Tab\.|Eq(?:uation|\.)?)\s*S?\d+[A-Za-z]?\b"
    r"|(?:图|表|公式)\s*S?\d+[A-Za-z]?",
    re.IGNORECASE,
)


def normalize_hex(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    s = val.strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{6}", s):
        return f"#{s}"
    return None


def hex_to_rgb01(color: str) -> Tuple[float, float, float]:
    h = (normalize_hex(color) or "#000000").lstrip("#")
    return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0


def relative_luminance(color: str) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = hex_to_rgb01(color)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def wcag_contrast(c1: str, c2: str) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def rect_intersection_area(a: Dict[str, float], b: Dict[str, float]) -> float:
    ax1, ay1 = a["left_in"], a["top_in"]
    ax2, ay2 = ax1 + a["width_in"], ay1 + a["height_in"]
    bx1, by1 = b["left_in"], b["top_in"]
    bx2, by2 = bx1 + b["width_in"], by1 + b["height_in"]
    iw = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    ih = max(0.0, min(ay2, by2) - max(ay1, by1))
    return iw * ih


def resolve_rel_target(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    d = posixpath.dirname(base_part)
    return posixpath.normpath(posixpath.join(d, target))


def read_rels(zf: zipfile.ZipFile, part_path: str) -> Dict[str, Dict[str, str]]:
    if not part_path:
        rp = "_rels/.rels"
    else:
        d = posixpath.dirname(part_path)
        fn = posixpath.basename(part_path)
        rp = posixpath.join(d, "_rels", f"{fn}.rels") if d else f"_rels/{fn}.rels"
    out: Dict[str, Dict[str, str]] = {}
    if rp not in zf.namelist():
        return out
    root = ET.fromstring(zf.read(rp))
    for rel in root.findall("rel:Relationship", NS):
        rid = rel.attrib.get("Id", "")
        tgt = rel.attrib.get("Target", "")
        if rid:
            out[rid] = {
                "type": rel.attrib.get("Type", ""),
                "target": tgt,
                "resolved": resolve_rel_target(part_path, tgt),
            }
    return out


def parse_xfrm(el: Optional[ET.Element]) -> Optional[Dict[str, float]]:
    if el is None:
        return None
    off = el.find("a:off", NS)
    ext = el.find("a:ext", NS)
    if off is None or ext is None:
        return None
    try:
        x = int(off.attrib.get("x", "0"))
        y = int(off.attrib.get("y", "0"))
        cx = int(ext.attrib.get("cx", "0"))
        cy = int(ext.attrib.get("cy", "0"))
    except ValueError:
        return None
    return {
        "left_in": round(x / EMU_PER_INCH, 4),
        "top_in": round(y / EMU_PER_INCH, 4),
        "width_in": round(cx / EMU_PER_INCH, 4),
        "height_in": round(cy / EMU_PER_INCH, 4),
    }


def resolve_clr(el: Optional[ET.Element], scheme: Dict[str, str]) -> Optional[str]:
    if el is None:
        return None
    sr = el.find("a:srgbClr", NS)
    if sr is not None:
        return normalize_hex(sr.attrib.get("val"))
    sy = el.find("a:sysClr", NS)
    if sy is not None:
        return normalize_hex(sy.attrib.get("lastClr") or sy.attrib.get("val"))
    sc = el.find("a:schemeClr", NS)
    if sc is not None:
        v = sc.attrib.get("val", "")
        alias = {"tx1": "dk1", "tx2": "dk2", "bg1": "lt1", "bg2": "lt2"}.get(v, v)
        return scheme.get(alias)
    return None


def parse_image_dims_bytes(data: bytes) -> Tuple[Optional[int], Optional[int]]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h)
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i, n = 2, len(data)
        while i + 9 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                    return int(w), int(h)
                break
            if seg_len < 2:
                break
            i += seg_len
    try:
        from PIL import Image
        import io

        with Image.open(io.BytesIO(data)) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None, None


def char_width_em(ch: str) -> float:
    code = ord(ch)
    if 0x2E80 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF:
        return 1.04
    if ch in "MW@#%&":
        return 0.85
    if ch.isupper():
        return 0.64
    if ch in "ilI1.,:;'|![]()":
        return 0.34
    if ch == " ":
        return 0.30
    return 0.56


def estimate_textbox_height_in(paras: List[Tuple[str, float, int]], box_w_in: float) -> float:
    total = 0.12
    for txt, pt, lvl in paras:
        if not txt.strip():
            continue
        avail = max(0.4, box_w_in - 0.20 - 0.20 * min(lvl, 3))
        max_em = (avail * 72.0) / max(pt, 6.0)
        line_count = 0
        for raw in txt.splitlines() or [""]:
            w_em = sum(char_width_em(c) for c in raw)
            line_count += max(1, int(w_em / max(max_em, 1.0)) + (1 if (w_em % max(max_em, 1.0)) > 0.01 and w_em > max_em else 0))
        total += line_count * (pt * 1.24 / 72.0) + 0.06
    return round(total, 4)


def is_png_non_blank(png_path: Path) -> Tuple[bool, str]:
    raw = png_path.read_bytes()
    if len(raw) < 32 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return False, "invalid_png_magic"
    try:
        from PIL import Image, ImageStat

        with Image.open(png_path) as im:
            rgb = im.convert("RGB")
            st = ImageStat.Stat(rgb)
            max_std = max(st.stddev) if st.stddev else 0.0
            if max_std < 1.0:
                return False, f"blank_or_solid_image(stddev={max_std:.2f})"
            return True, f"ok(stddev={max_std:.1f})"
    except Exception:
        # Pure-stdlib heuristic: compressed IDAT payload for a non-trivial rendered slide > 4 KB
        if len(raw) < 2500:
            return False, f"suspiciously_small_png({len(raw)} bytes)"
        return True, f"ok_size_check({len(raw)} bytes)"


def normalize_num_token(tok: str) -> str:
    return tok.strip().replace(",", "")


def verify_all(
    pptx_path: Path,
    index: Dict[str, Any],
    rubric: Dict[str, Any],
    diff_data: Optional[Dict[str, Any]],
    result_data: Optional[Dict[str, Any]],
    case_data: Optional[Dict[str, Any]],
    pdf_path: Optional[Path],
    preview_dir: Optional[Path],
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks: Dict[str, Any] = {}

    def add_err(gate: str, code: str, msg: str, slide: Optional[int] = None) -> None:
        item: Dict[str, Any] = {"gate": gate, "code": code, "message": msg}
        if slide is not None:
            item["slide"] = slide
        errors.append(item)

    def add_warn(gate: str, code: str, msg: str, slide: Optional[int] = None) -> None:
        item: Dict[str, Any] = {"gate": gate, "code": code, "message": msg}
        if slide is not None:
            item["slide"] = slide
        warnings.append(item)

    tf_thr = rubric.get("template_fidelity_thresholds", {})
    geo_thr = rubric.get("geometry_and_layout_thresholds", {})
    exp_thr = rubric.get("export_render_thresholds", {})

    if not pptx_path.is_file():
        add_err("template_fidelity", "MISSING_PPTX", f"Output PPTX not found: {pptx_path}")
        return {"status": "FAIL", "error_count": len(errors), "warning_count": len(warnings), "errors": errors, "warnings": warnings, "checks": checks}

    # ---------- GATE 1 & 2: Direct OOXML Inspection ----------
    tmpl_expected = index.get("target_template", {})
    exp_w_emu = int(tmpl_expected.get("width_emu", 12192000))
    exp_h_emu = int(tmpl_expected.get("height_emu", 6858000))
    exp_ar = exp_w_emu / float(exp_h_emu) if exp_h_emu else 16.0 / 9.0

    output_slide_count = 0
    out_all_numbers: List[str] = []
    out_all_table_cells: List[str] = []
    out_all_fig_refs: List[str] = []
    out_fonts_used: Set[str] = set()
    slides_with_notes: Set[int] = set()
    content_title_tops: List[float] = []
    content_title_lefts: List[float] = []
    content_body_fonts: List[Set[str]] = []
    non_cover_footer_flags: List[bool] = []

    try:
        zf = zipfile.ZipFile(pptx_path, "r")
    except Exception as e:
        add_err("template_fidelity", "INVALID_ZIP", f"Output PPTX is not a valid ZIP archive: {e}")
        return {"status": "FAIL", "error_count": len(errors), "warning_count": len(warnings), "errors": errors, "warnings": warnings, "checks": checks}

    with zf:
        names = set(zf.namelist())
        if "[Content_Types].xml" not in names or "ppt/presentation.xml" not in names:
            add_err("template_fidelity", "CORRUPT_OOXML", "Missing [Content_Types].xml or ppt/presentation.xml")
            return {"status": "FAIL", "error_count": len(errors), "warning_count": len(warnings), "errors": errors, "warnings": warnings, "checks": checks}

        ct_text = zf.read("[Content_Types].xml").decode("utf-8", errors="replace")
        if tf_thr.get("forbid_potx_mime_in_output", True) and "presentationml.template.main+xml" in ct_text:
            add_err("template_fidelity", "POTX_MIME_NOT_CONVERTED", "Output .pptx still carries .potx template MIME type in [Content_Types].xml")

        pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
        pres_rels = read_rels(zf, "ppt/presentation.xml")
        sld_sz = pres_root.find("p:sldSz", NS)
        if sld_sz is None:
            add_err("template_fidelity", "MISSING_SLIDE_SIZE", "ppt/presentation.xml missing p:sldSz")
            out_w_emu, out_h_emu = 0, 0
        else:
            out_w_emu = int(sld_sz.attrib.get("cx", "0"))
            out_h_emu = int(sld_sz.attrib.get("cy", "0"))

        out_w_in = round(out_w_emu / EMU_PER_INCH, 4)
        out_h_in = round(out_h_emu / EMU_PER_INCH, 4)
        out_ar = out_w_emu / float(out_h_emu) if out_h_emu else 0.0
        dim_tol = int(tf_thr.get("slide_dimension_tolerance_emu", 25400))
        ar_tol = float(tf_thr.get("aspect_ratio_tolerance", 0.01))

        if abs(out_w_emu - exp_w_emu) > dim_tol or abs(out_h_emu - exp_h_emu) > dim_tol or abs(out_ar - exp_ar) > ar_tol:
            add_err(
                "template_fidelity",
                "ASPECT_RATIO_MISMATCH",
                f"Output dimensions {out_w_in}x{out_h_in} in (AR={out_ar:.3f}) do not match target template "
                f"{round(exp_w_emu/EMU_PER_INCH,4)}x{round(exp_h_emu/EMU_PER_INCH,4)} in (AR={exp_ar:.3f}).",
            )

        # Parse theme colors from output package
        out_scheme: Dict[str, str] = {}
        theme_parts = sorted(n for n in names if re.match(r"ppt/theme/theme\d+\.xml$", n))
        if not theme_parts:
            add_err("template_fidelity", "MISSING_THEME", "Output .pptx contains no ppt/theme/theme*.xml part")
        else:
            troot = ET.fromstring(zf.read(theme_parts[0]))
            cs = troot.find(".//a:clrScheme", NS)
            if cs is not None:
                for slot in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"):
                    node = cs.find(f"a:{slot}", NS)
                    if node is not None:
                        c = resolve_clr(node, {})
                        if c:
                            out_scheme[slot] = c

        if tmpl_expected.get("source_type") == "ooxml_template" and tf_thr.get("require_theme_color_match_when_template_supplied", True):
            exp_colors = tmpl_expected.get("colors", {})
            for key in ("dk1", "lt1", "accent1", "accent2"):
                if exp_colors.get(key) and out_scheme.get(key) and exp_colors[key].upper() != out_scheme[key].upper():
                    add_err(
                        "template_fidelity",
                        "THEME_COLOR_MISMATCH",
                        f"Output theme slot '{key}' is {out_scheme[key]}, expected template color {exp_colors[key]}.",
                    )

        # Master background & protected zones (combining index protected zones + actual master geometry)
        master_part = None
        for rinfo in pres_rels.values():
            if rinfo["type"].endswith("/slideMaster") and rinfo["resolved"] in names:
                master_part = rinfo["resolved"]
                break
        if not master_part:
            add_err("template_fidelity", "MISSING_MASTER", "Output .pptx has no linked slideMaster")

        bg_hex = out_scheme.get("lt1", "#FFFFFF")
        footer_bar_bg = bg_hex
        master_protected: List[Dict[str, Any]] = list(tmpl_expected.get("master_protected_zones", []))
        if master_part:
            mroot = ET.fromstring(zf.read(master_part))
            sf = mroot.find("p:cSld/p:bg/p:bgPr/a:solidFill", NS)
            c_bg = resolve_clr(sf, out_scheme)
            if c_bg:
                bg_hex = c_bg
                footer_bar_bg = c_bg
        for z in master_protected:
            if z.get("role") == "footer_bar" and z.get("fill_color") and z.get("bbox", {}).get("height_in", 0) >= 0.25:
                footer_bar_bg = z["fill_color"]
                break

        # Enumerate slides in exact sldIdLst order
        slide_parts: List[str] = []
        sld_id_lst = pres_root.find("p:sldIdLst", NS)
        if sld_id_lst is not None:
            for sid in sld_id_lst.findall("p:sldId", NS):
                rid = sid.attrib.get(f"{{{NS['r']}}}id", "")
                if rid in pres_rels:
                    slide_parts.append(pres_rels[rid]["resolved"])
        output_slide_count = len(slide_parts)
        if output_slide_count == 0:
            add_err("template_fidelity", "ZERO_SLIDES", "Output .pptx contains 0 slides in p:sldIdLst")

        # Inspect every slide
        canvas_tol = float(geo_thr.get("canvas_overflow_tolerance_in", 0.04))
        prot_tol = float(geo_thr.get("protected_zone_collision_tolerance_sq_in", 0.015))
        ov_tol = float(geo_thr.get("pairwise_shape_overlap_tolerance_sq_in", 0.03))
        th_ratio_max = float(geo_thr.get("text_height_overflow_ratio_max", 1.18))
        min_title_pt = float(geo_thr.get("min_title_font_pt", 22.0))
        min_body_pt = float(geo_thr.get("min_body_font_pt", 14.0))
        min_tbl_pt = float(geo_thr.get("min_table_font_pt", 11.0))
        min_cap_pt = float(geo_thr.get("min_caption_font_pt", 10.5))
        min_ftr_pt = float(geo_thr.get("min_footer_font_pt", 8.0))
        max_img_ar_err = float(geo_thr.get("max_image_aspect_ratio_error", 0.03))
        wcag_norm = float(geo_thr.get("wcag_contrast_normal_min", 4.5))
        wcag_large = float(geo_thr.get("wcag_contrast_large_min", 3.0))

        for s_idx, spart in enumerate(slide_parts, start=1):
            if spart not in names:
                add_err("template_fidelity", "MISSING_SLIDE_PART", f"Missing slide part referenced by presentation: {spart}", s_idx)
                continue
            s_root = ET.fromstring(zf.read(spart))
            s_rels = read_rels(zf, spart)

            # Verify slide -> slideLayout -> slideMaster inheritance chain
            layout_part = None
            notes_part = None
            for rinfo in s_rels.values():
                if rinfo["type"].endswith("/slideLayout"):
                    layout_part = rinfo["resolved"]
                elif rinfo["type"].endswith("/notesSlide"):
                    notes_part = rinfo["resolved"]

            if not layout_part or layout_part not in names:
                add_err("template_fidelity", "BROKEN_LAYOUT_LINK", f"Slide {s_idx} does not link to a valid slideLayout part", s_idx)
            else:
                l_rels = read_rels(zf, layout_part)
                has_master = any(ri["type"].endswith("/slideMaster") and ri["resolved"] in names for ri in l_rels.values())
                if not has_master:
                    add_err("template_fidelity", "BROKEN_MASTER_LINK", f"Slide {s_idx} layout '{layout_part}' lacks a valid slideMaster link", s_idx)

            # Check speaker notes
            if notes_part and notes_part in names:
                n_root = ET.fromstring(zf.read(notes_part))
                ntxt = " ".join(
                    (t.text or "").strip()
                    for sp in n_root.findall(".//p:sp", NS)
                    if (sp.find("p:nvSpPr/p:nvPr/p:ph", NS) is None or sp.find("p:nvSpPr/p:nvPr/p:ph", NS).attrib.get("type") != "sldNum")
                    for t in sp.findall(".//a:t", NS)
                    if (t.text or "").strip()
                ).strip()
                if ntxt:
                    slides_with_notes.add(s_idx)

            # Gather shapes & geometry on slide
            sp_tree = s_root.find("p:cSld/p:spTree", NS)
            if sp_tree is None:
                continue

            slide_boxes: List[Dict[str, Any]] = []
            slide_title_pt: Optional[float] = None
            slide_body_pts: List[float] = []
            slide_body_fonts_here: Set[str] = set()
            has_footer_here = False
            is_cover_slide = (s_idx == 1)

            for sp in sp_tree.findall("p:sp", NS):
                nv = sp.find("p:nvSpPr", NS)
                cNvPr = nv.find("p:cNvPr", NS) if nv is not None else None
                sp_name = (cNvPr.attrib.get("name", "") if cNvPr is not None else "").lower()
                ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                ph_type = ph.attrib.get("type", "") if ph is not None else ""
                bbox = parse_xfrm(sp.find("p:spPr/a:xfrm", NS))
                sp_fill = resolve_clr(sp.find("p:spPr/a:solidFill", NS), out_scheme)
                tx = sp.find("p:txBody", NS)

                paras_meta: List[Tuple[str, float, int]] = []
                run_pts: List[float] = []
                run_colors: List[Tuple[str, float, bool]] = []
                slide_sp_text_parts: List[str] = []

                if tx is not None:
                    for p in tx.findall("a:p", NS):
                        pPr = p.find("a:pPr", NS)
                        lvl = int(pPr.attrib.get("lvl", "0")) if pPr is not None else 0
                        p_texts: List[str] = []
                        p_pt = 14.0
                        for r in p.findall("a:r", NS):
                            t = r.find("a:t", NS)
                            txt = t.text if (t is not None and t.text) else ""
                            rPr = r.find("a:rPr", NS)
                            pt = int(rPr.attrib["sz"]) / 100.0 if (rPr is not None and "sz" in rPr.attrib) else 14.0
                            bold = (rPr.attrib.get("b") == "1") if rPr is not None else False
                            if txt.strip():
                                p_texts.append(txt)
                                p_pt = pt
                                run_pts.append(pt)
                                clr = resolve_clr(rPr.find("a:solidFill", NS) if rPr is not None else None, out_scheme)
                                if clr:
                                    run_colors.append((clr, pt, bold))
                            if rPr is not None:
                                for ft in ("a:latin", "a:ea", "a:cs"):
                                    fn = rPr.find(ft, NS)
                                    if fn is not None and fn.attrib.get("typeface"):
                                        tf_name = fn.attrib["typeface"]
                                        if not tf_name.startswith("+"):
                                            out_fonts_used.add(tf_name)
                        joined_p = "".join(p_texts).strip()
                        if joined_p:
                            paras_meta.append((joined_p, p_pt, lvl))
                            slide_sp_text_parts.append(joined_p)

                full_sp_text = "\n".join(slide_sp_text_parts)
                is_footer = (
                    "footer" in sp_name
                    or "slide_number" in sp_name
                    or ph_type in ("ftr", "sldNum", "dt")
                    or (bbox is not None and bbox["top_in"] >= out_h_in * 0.88 and len(full_sp_text) <= 120)
                )
                is_caption = "caption" in sp_name
                is_title = (
                    ph_type in ("title", "ctrTitle")
                    or sp_name.startswith("title_")
                    or (bbox is not None and not is_footer and bbox["top_in"] <= out_h_in * 0.22 and any(pt >= 22.0 for pt in run_pts))
                )
                is_subtitle = ph_type == "subTitle" or sp_name.startswith("subtitle_")
                if ph_type == "ctrTitle":
                    is_cover_slide = True

                if is_footer:
                    has_footer_here = True
                else:
                    # Collect scientific numbers & fig/table refs from non-footer content
                    out_all_numbers.extend(extract_significant_numbers(full_sp_text))
                    out_all_fig_refs.extend(extract_fig_refs(full_sp_text))

                if bbox is None:
                    continue

                role = "footer" if is_footer else ("title" if is_title else ("subtitle" if is_subtitle else ("caption" if is_caption else "body")))

                # Canvas overflow check
                if (
                    bbox["left_in"] < -canvas_tol
                    or bbox["top_in"] < -canvas_tol
                    or bbox["left_in"] + bbox["width_in"] > out_w_in + canvas_tol
                    or bbox["top_in"] + bbox["height_in"] > out_h_in + canvas_tol
                ):
                    add_err(
                        "geometry",
                        "CANVAS_OVERFLOW",
                        f"Slide {s_idx} {role} '{sp_name}' extends outside slide bounds {out_w_in}x{out_h_in} in: {bbox}",
                        s_idx,
                    )

                # Protected zone (footer/logo) collision check
                for z in master_protected:
                    zb = z.get("bbox")
                    if not zb:
                        continue
                    zrole = z.get("role", "")
                    if role == "footer" and zrole in ("footer_bar", "placeholder_ftr", "placeholder_sldNum"):
                        continue
                    area = rect_intersection_area(bbox, zb)
                    if area > prot_tol:
                        add_err(
                            "geometry",
                            "PROTECTED_ZONE_COLLISION",
                            f"Slide {s_idx} {role} '{sp_name}' collides with template {zrole} '{z.get('name', '')}' (overlap={area:.3f} sq in)",
                            s_idx,
                        )

                # Font size readability gate
                if run_pts:
                    min_pt_here = min(run_pts)
                    if role == "title":
                        slide_title_pt = min_pt_here
                        if min_pt_here < min_title_pt:
                            add_err("geometry", "TITLE_FONT_TOO_SMALL", f"Slide {s_idx} title font {min_pt_here}pt < minimum {min_title_pt}pt", s_idx)
                        if not is_cover_slide and bbox["top_in"] < out_h_in * 0.25:
                            content_title_tops.append(bbox["top_in"])
                            content_title_lefts.append(bbox["left_in"])
                    elif role == "body":
                        slide_body_pts.append(min_pt_here)
                        if min_pt_here < min_body_pt:
                            add_err("geometry", "BODY_FONT_TOO_SMALL", f"Slide {s_idx} body font {min_pt_here}pt < minimum {min_body_pt}pt (text crammed)", s_idx)
                        if tx is not None:
                            for fn in tx.findall(".//a:latin", NS):
                                if fn.attrib.get("typeface"):
                                    slide_body_fonts_here.add(fn.attrib["typeface"])
                    elif role == "caption" and min_pt_here < min_cap_pt:
                        add_err("geometry", "CAPTION_FONT_TOO_SMALL", f"Slide {s_idx} caption font {min_pt_here}pt < minimum {min_cap_pt}pt", s_idx)
                    elif role == "footer" and min_pt_here < min_ftr_pt:
                        add_err("geometry", "FOOTER_FONT_TOO_SMALL", f"Slide {s_idx} footer font {min_pt_here}pt < minimum {min_ftr_pt}pt", s_idx)

                # Text capacity / overflow check
                if paras_meta and role in ("body", "title"):
                    est_h = estimate_textbox_height_in(paras_meta, bbox["width_in"])
                    if est_h > bbox["height_in"] * th_ratio_max:
                        add_err(
                            "geometry",
                            "TEXT_BOX_OVERFLOW",
                            f"Slide {s_idx} {role} '{sp_name}' estimated text height {est_h:.2f}in exceeds box height {bbox['height_in']:.2f}in",
                            s_idx,
                        )

                # WCAG contrast check
                effective_bg = sp_fill or (footer_bar_bg if role == "footer" else bg_hex)
                for fg_clr, pt, bold in run_colors:
                    ratio = wcag_contrast(fg_clr, effective_bg)
                    is_large = pt >= 22.0 or (pt >= 18.0 and bold)
                    req = wcag_large if is_large else wcag_norm
                    if ratio < req:
                        add_err(
                            "geometry",
                            "WCAG_CONTRAST_LOW",
                            f"Slide {s_idx} {role} color {fg_clr} on {effective_bg} contrast {ratio}:1 < {req}:1",
                            s_idx,
                        )
                        break

                # Skip full-slide decorative backgrounds for pairwise overlap
                if not (bbox["width_in"] >= out_w_in * 0.92 and bbox["height_in"] >= out_h_in * 0.85):
                    slide_boxes.append({"name": sp_name or role, "role": role, "bbox": bbox})

            # Native tables on slide
            for gf in sp_tree.findall("p:graphicFrame", NS):
                tbl = gf.find(".//a:tbl", NS)
                if tbl is None:
                    continue
                bbox = parse_xfrm(gf.find("p:xfrm", NS))
                if bbox:
                    if (
                        bbox["left_in"] < -canvas_tol
                        or bbox["top_in"] < -canvas_tol
                        or bbox["left_in"] + bbox["width_in"] > out_w_in + canvas_tol
                        or bbox["top_in"] + bbox["height_in"] > out_h_in + canvas_tol
                    ):
                        add_err("geometry", "TABLE_CANVAS_OVERFLOW", f"Slide {s_idx} table extends outside slide bounds: {bbox}", s_idx)
                    for z in master_protected:
                        zb = z.get("bbox")
                        if zb and rect_intersection_area(bbox, zb) > prot_tol:
                            add_err(
                                "geometry",
                                "TABLE_PROTECTED_ZONE_COLLISION",
                                f"Slide {s_idx} table collides with template {z.get('role')} '{z.get('name', '')}'",
                                s_idx,
                            )
                    slide_boxes.append({"name": "table", "role": "table", "bbox": bbox})

                for tc in tbl.findall(".//a:tc", NS):
                    ctext = " ".join((t.text or "").strip() for t in tc.findall(".//a:t", NS) if (t.text or "").strip()).strip()
                    if ctext:
                        out_all_table_cells.append(ctext)
                        out_all_numbers.extend(extract_significant_numbers(ctext))
                    for rPr in tc.findall(".//a:rPr", NS):
                        if "sz" in rPr.attrib:
                            tpt = int(rPr.attrib["sz"]) / 100.0
                            if tpt < min_tbl_pt:
                                add_err("geometry", "TABLE_FONT_TOO_SMALL", f"Slide {s_idx} table cell font {tpt}pt < {min_tbl_pt}pt", s_idx)
                        for ft in ("a:latin", "a:ea", "a:cs"):
                            fn = rPr.find(ft, NS)
                            if fn is not None and fn.attrib.get("typeface") and not fn.attrib["typeface"].startswith("+"):
                                out_fonts_used.add(fn.attrib["typeface"])

            # Pictures on slide (aspect-ratio distortion + safe-zone check)
            for pic in sp_tree.findall("p:pic", NS):
                bbox = parse_xfrm(pic.find("p:spPr/a:xfrm", NS))
                blip = pic.find(".//a:blip", NS)
                rid = blip.attrib.get(f"{{{NS['r']}}}embed", "") if blip is not None else ""
                mpart = s_rels.get(rid, {}).get("resolved") if rid else None
                if bbox:
                    if (
                        bbox["left_in"] < -canvas_tol
                        or bbox["top_in"] < -canvas_tol
                        or bbox["left_in"] + bbox["width_in"] > out_w_in + canvas_tol
                        or bbox["top_in"] + bbox["height_in"] > out_h_in + canvas_tol
                    ):
                        add_err("geometry", "IMAGE_CANVAS_OVERFLOW", f"Slide {s_idx} image extends outside slide bounds: {bbox}", s_idx)
                    for z in master_protected:
                        zb = z.get("bbox")
                        if zb and rect_intersection_area(bbox, zb) > prot_tol:
                            add_err(
                                "geometry",
                                "IMAGE_PROTECTED_ZONE_COLLISION",
                                f"Slide {s_idx} image collides with template {z.get('role')} '{z.get('name', '')}'",
                                s_idx,
                            )
                    slide_boxes.append({"name": "picture", "role": "picture", "bbox": bbox})
                    if mpart and mpart in names and bbox["height_in"] > 0:
                        nw, nh = parse_image_dims_bytes(zf.read(mpart))
                        if nw and nh:
                            nat_ar = nw / float(nh)
                            disp_ar = bbox["width_in"] / float(bbox["height_in"])
                            err_ar = abs(disp_ar - nat_ar) / nat_ar
                            if err_ar > max_img_ar_err:
                                add_err(
                                    "geometry",
                                    "IMAGE_ASPECT_DISTORTED",
                                    f"Slide {s_idx} image '{mpart}' distorted: natural AR={nat_ar:.3f} vs displayed AR={disp_ar:.3f} (err={err_ar:.1%})",
                                    s_idx,
                                )

            # Typography hierarchy check: title > body
            if slide_title_pt is not None and slide_body_pts and slide_title_pt <= max(slide_body_pts):
                add_err(
                    "geometry",
                    "TYPOGRAPHY_HIERARCHY_BROKEN",
                    f"Slide {s_idx} title size ({slide_title_pt}pt) is not larger than body size ({max(slide_body_pts)}pt)",
                    s_idx,
                )

            # Pairwise overlap check among content shapes
            for i in range(len(slide_boxes)):
                for j in range(i + 1, len(slide_boxes)):
                    b1, b2 = slide_boxes[i], slide_boxes[j]
                    area = rect_intersection_area(b1["bbox"], b2["bbox"])
                    if area > ov_tol:
                        add_err(
                            "geometry",
                            "SHAPE_OVERLAP",
                            f"Slide {s_idx} shapes '{b1['name']}' and '{b2['name']}' overlap by {area:.3f} sq in",
                            s_idx,
                        )

            if slide_body_fonts_here:
                content_body_fonts.append(slide_body_fonts_here)
            if not is_cover_slide:
                non_cover_footer_flags.append(has_footer_here)

    # Batch multi-slide consistency checks
    if len(content_title_tops) >= 2:
        top_jitter = max(content_title_tops) - min(content_title_tops)
        left_jitter = max(content_title_lefts) - min(content_title_lefts)
        if top_jitter > float(geo_thr.get("batch_title_top_jitter_max_in", 0.18)):
            add_err("geometry", "BATCH_TITLE_TOP_DRIFT", f"Content slide title top position varies by {top_jitter:.3f}in across slides")
        if left_jitter > float(geo_thr.get("batch_title_left_jitter_max_in", 0.25)):
            add_err("geometry", "BATCH_TITLE_LEFT_DRIFT", f"Content slide title left margin varies by {left_jitter:.3f}in across slides")
    if len(non_cover_footer_flags) >= 2 and any(non_cover_footer_flags) and not all(non_cover_footer_flags):
        add_err("geometry", "BATCH_FOOTER_INCONSISTENT", "Footer/slide-number presence is inconsistent across content slides")
    if len(content_body_fonts) >= 2:
        first_f = content_body_fonts[0]
        if any(f != first_f for f in content_body_fonts[1:]):
            add_err("geometry", "BATCH_FONT_INCONSISTENT", f"Body font family drifts across slides: {[sorted(s) for s in content_body_fonts]}")

    # Font substitution disclosure gate
    expected_subs = tmpl_expected.get("font_substitutions", [])
    declared_subs = (diff_data or {}).get("font_substitutions", [])
    allowed_fonts: Set[str] = set()
    for v in (tmpl_expected.get("fonts_raw") or {}).values():
        if v:
            allowed_fonts.add(str(v).lower())
    for info in (tmpl_expected.get("font_audit") or {}).values():
        if isinstance(info, dict) and info.get("resolved"):
            allowed_fonts.add(str(info["resolved"]).lower())
    for ds in declared_subs:
        if ds.get("substitute_font"):
            allowed_fonts.add(str(ds["substitute_font"]).lower())

    if expected_subs:
        diff_has_tag = any(s.get("tag") == "[FONT_SUBSTITUTED]" for s in declared_subs) or any(
            u.get("tag") == "[FONT_SUBSTITUTED]" for u in (diff_data or {}).get("uncertainty", [])
        )
        if diff_data is not None and not diff_has_tag:
            add_err(
                "template_fidelity",
                "UNDECLARED_FONT_SUBSTITUTION",
                "Target template requested missing font(s), but adaptation_diff.json lacks [FONT_SUBSTITUTED] disclosure.",
            )
        if result_data is not None:
            res_text = json.dumps(result_data, ensure_ascii=False)
            if "[FONT_SUBSTITUTED]" not in res_text:
                add_err(
                    "template_fidelity",
                    "RESULT_MISSING_FONT_DISCLOSURE",
                    "Target template requested missing font(s), but result.json lacks [FONT_SUBSTITUTED] disclosure.",
                )

    for used_f in sorted(out_fonts_used):
        if allowed_fonts and used_f.lower() not in allowed_fonts:
            add_err(
                "template_fidelity",
                "UNDECLARED_SLIDE_FONT",
                f"Output slides use undeclared font '{used_f}' not matching template or declared [FONT_SUBSTITUTED] fallback.",
            )

    # ---------- GATE 3: Content Conservation & Evidence Traceability ----------
    src_deck = index.get("source_deck")
    src_docs = index.get("source_documents", [])

    if src_deck:
        src_slide_count = int(src_deck.get("slide_count", 0))
        if output_slide_count < src_slide_count:
            add_err(
                "content_conservation",
                "DROPPED_SOURCE_SLIDES",
                f"Output has {output_slide_count} slides, fewer than source deck's {src_slide_count} slides (slide(s) dropped).",
            )

        # Check every source slide index is mapped in diff / result
        if diff_data is not None:
            mapped_src = {d.get("source_slide_index") for d in diff_data.get("slide_diffs", []) if d.get("source_slide_index") is not None}
            missing_src_slides = [i for i in range(1, src_slide_count + 1) if i not in mapped_src]
            if missing_src_slides:
                add_err(
                    "content_conservation",
                    "UNMAPPED_SOURCE_SLIDES",
                    f"Source slide(s) {missing_src_slides} are missing from adaptation_diff.json mapping.",
                )

        # 100% source scientific number conservation
        src_nums: List[str] = []
        for sl in src_deck.get("slides", []):
            sl_parts = [sl.get("title", ""), sl.get("subtitle", "")]
            sl_parts.extend(b.get("text", "") for b in sl.get("bullets", []))
            for tb in sl.get("tables", []):
                for row in tb.get("rows", []):
                    sl_parts.extend(row)
            src_nums.extend(extract_significant_numbers("\n".join(sl_parts)))

        src_counter = Counter(src_nums)
        out_counter = Counter(out_all_numbers)
        missing_nums = []
        for num, cnt in src_counter.items():
            if out_counter[num] < cnt:
                missing_nums.append(f"{num} (src={cnt}, out={out_counter[num]})")
        if missing_nums:
            add_err(
                "content_conservation",
                "LOST_OR_ALTERED_NUMBERS",
                f"Source deck scientific numbers not conserved verbatim in output PPTX: {', '.join(missing_nums[:12])}",
            )

        # 100% source table cell conservation
        src_cells = [c["text"].strip() for c in src_deck.get("all_table_cells", []) if c.get("text", "").strip()]
        out_cell_counter = Counter(c.strip() for c in out_all_table_cells if c.strip())
        src_cell_counter = Counter(src_cells)
        missing_cells = []
        for cell_txt, cnt in src_cell_counter.items():
            if out_cell_counter[cell_txt] < cnt:
                missing_cells.append(f"'{cell_txt}' (src={cnt}, out={out_cell_counter[cell_txt]})")
        if missing_cells:
            add_err(
                "content_conservation",
                "ALTERED_OR_LOST_TABLE_CELLS",
                f"Source table cell(s) altered or dropped during adaptation: {', '.join(missing_cells[:10])}",
            )

        # Speaker notes conservation
        src_noted = [sl["slide_index"] for sl in src_deck.get("slides", []) if (sl.get("notes") or "").strip()]
        if src_noted and len(slides_with_notes) < len(src_noted):
            add_err(
                "content_conservation",
                "LOST_SPEAKER_NOTES",
                f"Source deck had speaker notes on {len(src_noted)} slide(s), but output has notes on only {len(slides_with_notes)} slide(s).",
            )
    elif src_docs:
        # Paper-to-deck grounding check for figure/table references
        valid_refs = {r.lower() for d in src_docs for r in d.get("all_fig_table_refs", [])}
        for ref in out_all_fig_refs:
            if valid_refs and ref.lower() not in valid_refs:
                add_warn("content_conservation", "UNGROUNDED_FIG_TABLE_REF", f"Slide cites '{ref}' which was not found verbatim in extracted source documents.")

    # ---------- GATE 4: Exported PDF & PNG Preview Gate ----------
    resolved_pdf = pdf_path or (Path(diff_data["artifacts"]["pdf"]) if diff_data and diff_data.get("artifacts", {}).get("pdf") else None)
    resolved_pdir = preview_dir or (Path(diff_data["artifacts"]["preview_dir"]) if diff_data and diff_data.get("artifacts", {}).get("preview_dir") else None)

    pdf_pages_verified = None
    if resolved_pdf is None or not resolved_pdf.is_file():
        add_err("export_render", "MISSING_PDF_PREVIEW", f"Rendered PDF preview missing: {resolved_pdf}")
    else:
        raw_pdf = resolved_pdf.read_bytes()
        if not raw_pdf.startswith(b"%PDF-") or len(raw_pdf) < int(exp_thr.get("min_pdf_bytes", 1024)):
            add_err("export_render", "INVALID_PDF", f"Rendered PDF is invalid or too small ({len(raw_pdf)} bytes): {resolved_pdf}")
        else:
            try:
                from pypdf import PdfReader  # type: ignore

                pdf_pages_verified = len(PdfReader(str(resolved_pdf)).pages)
            except Exception:
                try:
                    import pymupdf  # type: ignore

                    doc = pymupdf.open(str(resolved_pdf))
                    pdf_pages_verified = len(doc)
                    doc.close()
                except Exception:
                    pdf_pages_verified = None
            if pdf_pages_verified is not None and pdf_pages_verified != output_slide_count:
                add_err(
                    "export_render",
                    "PDF_PAGE_COUNT_MISMATCH",
                    f"Rendered PDF has {pdf_pages_verified} page(s), expected {output_slide_count} slides.",
                )

    png_verified_count = 0
    if resolved_pdir is None or not resolved_pdir.is_dir():
        add_err("export_render", "MISSING_PREVIEW_DIR", f"Slide preview PNG directory missing: {resolved_pdir}")
    else:
        min_pw = int(exp_thr.get("min_png_width_px", 640))
        min_ph = int(exp_thr.get("min_png_height_px", 360))
        for i in range(1, output_slide_count + 1):
            pfile = resolved_pdir / f"slide_{i:02d}.png"
            if not pfile.is_file():
                add_err("export_render", "MISSING_SLIDE_PNG", f"Missing rendered preview image: {pfile.name}", i)
                continue
            raw_png = pfile.read_bytes()
            if raw_png[:8] != b"\x89PNG\r\n\x1a\n":
                add_err("export_render", "INVALID_PNG_MAGIC", f"Invalid PNG header in {pfile.name}", i)
                continue
            pw, ph = parse_image_dims_bytes(raw_png)
            if not pw or not ph or pw < min_pw or ph < min_ph:
                add_err("export_render", "PNG_TOO_SMALL", f"Preview {pfile.name} resolution {pw}x{ph} < {min_pw}x{min_ph}", i)
                continue
            png_ar = pw / float(ph)
            if abs(png_ar - exp_ar) / exp_ar > 0.03:
                add_err("export_render", "PNG_ASPECT_MISMATCH", f"Preview {pfile.name} AR={png_ar:.3f} does not match target AR={exp_ar:.3f}", i)
                continue
            ok_nb, nb_msg = is_png_non_blank(pfile)
            if not ok_nb:
                add_err("export_render", "BLANK_PNG_PREVIEW", f"Preview {pfile.name} appears blank: {nb_msg}", i)
                continue
            png_verified_count += 1

    # ---------- GATE 5: Harbor Runtime Output Contract Gate ----------
    if result_data is None:
        add_err("output_contract", "MISSING_RESULT_JSON", "result.json was not supplied or does not exist.")
    else:
        exp_case_id = str(
            (case_data or {}).get("case_id")
            or (case_data or {}).get("id")
            or index.get("case_constraints", {}).get("case_id")
            or ""
        )
        got_case_id = str(result_data.get("case_id", ""))
        if exp_case_id and exp_case_id != "[NOT_REPORTED]" and got_case_id != exp_case_id:
            add_err("output_contract", "CASE_ID_MISMATCH", f"result.json case_id='{got_case_id}' != expected '{exp_case_id}'")

        # Check required keys from case.json output_contract
        req_keys: List[str] = list(index.get("case_constraints", {}).get("required_result_keys", []))
        if case_data:
            oc = case_data.get("output_contract") or case_data.get("required_outputs") or {}
            if isinstance(oc, dict):
                extra = oc.get("required_fields") or oc.get("result_json_fields") or oc.get("fields") or list(oc.keys())
                for k in extra:
                    if str(k) not in req_keys:
                        req_keys.append(str(k))
            elif isinstance(oc, list):
                for k in oc:
                    if str(k) not in req_keys:
                        req_keys.append(str(k))

        core_keys = ["case_id", "status", "sources", "slide_evidence_map", "uncertainty", "change_records", "render_records"]
        for k in list(dict.fromkeys(core_keys + req_keys)):
            if k not in result_data or result_data[k] is None:
                add_err("output_contract", "MISSING_CONTRACT_KEY", f"result.json missing required output_contract key '{k}'")

        ev_map = result_data.get("slide_evidence_map")
        if isinstance(ev_map, list):
            if len(ev_map) != output_slide_count:
                add_err("output_contract", "EVIDENCE_MAP_COUNT_MISMATCH", f"slide_evidence_map has {len(ev_map)} entries, expected {output_slide_count}")
            for item in ev_map:
                if not isinstance(item, dict) or not str(item.get("source_locator", "")).strip():
                    add_err("output_contract", "EMPTY_SOURCE_LOCATOR", f"slide_evidence_map entry missing source_locator: {item}")

    checks = {
        "output_slide_count": output_slide_count,
        "output_dimensions_in": [out_w_in, out_h_in],
        "target_dimensions_in": [round(exp_w_emu / EMU_PER_INCH, 4), round(exp_h_emu / EMU_PER_INCH, 4)],
        "fonts_used_in_slides": sorted(out_fonts_used),
        "slides_with_notes": len(slides_with_notes),
        "pdf_pages_verified": pdf_pages_verified,
        "png_previews_verified": png_verified_count,
        "numbers_extracted_count": len(out_all_numbers),
        "table_cells_extracted_count": len(out_all_table_cells),
    }

    status = "PASS" if len(errors) == 0 else "FAIL"
    return {
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
    }


def extract_significant_numbers(text: str) -> List[str]:
    """Extracts scientific numbers verbatim (decimals, %, sci-notation, multi-digit, signed)."""
    if not text:
        return []
    out: List[str] = []
    for m in NUM_PATTERN.finditer(text):
        tok = normalize_num_token(m.group(0))
        # Ignore isolated single digits 0-9 unless signed/percent/decimal (avoids slide/section ordinal noise)
        if re.fullmatch(r"\d", tok):
            continue
        out.append(tok)
    return out


def extract_fig_refs(text: str) -> List[str]:
    if not text:
        return []
    return [re.sub(r"\s+", " ", m.group(0).strip()) for m in FIG_TABLE_REF_PATTERN.finditer(text)]


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Independently verify adapted .pptx template fidelity, geometry, visual previews, content conservation, and Harbor contract."
    )
    ap.add_argument("--pptx", required=True, help="Adapted output .pptx file to audit")
    ap.add_argument("--index", required=True, help="Path to template_source_index.json from Script 1")
    ap.add_argument("--diff", default=None, help="Path to adaptation_diff.json from Script 2")
    ap.add_argument("--result", default=None, help="Path to /app/output/result.json")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json")
    ap.add_argument("--pdf", default=None, help="Path to rendered PDF preview")
    ap.add_argument("--preview-dir", default=None, help="Path to slide_NN.png preview directory")
    ap.add_argument("--out-audit", default=None, help="Optional JSON path to write verification audit report")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as errors")
    args = ap.parse_args()

    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    rubric = json.loads((RESOURCES_DIR / "template_adaptation_rubric.json").read_text(encoding="utf-8"))
    diff_data = json.loads(Path(args.diff).read_text(encoding="utf-8")) if (args.diff and Path(args.diff).is_file()) else None
    result_data = json.loads(Path(args.result).read_text(encoding="utf-8")) if (args.result and Path(args.result).is_file()) else None
    case_data = json.loads(Path(args.case_json).read_text(encoding="utf-8")) if (args.case_json and Path(args.case_json).is_file()) else None

    report = verify_all(
        pptx_path=Path(args.pptx),
        index=index,
        rubric=rubric,
        diff_data=diff_data,
        result_data=result_data,
        case_data=case_data,
        pdf_path=Path(args.pdf) if args.pdf else None,
        preview_dir=Path(args.preview_dir) if args.preview_dir else None,
    )

    if args.strict and report["warning_count"] > 0:
        report["status"] = "FAIL"

    if args.out_audit:
        op = Path(args.out_audit)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"[VERIFY {report['status']}] errors={report['error_count']} warnings={report['warning_count']} "
        f"slides={report['checks'].get('output_slide_count', 0)} "
        f"pngs={report['checks'].get('png_previews_verified', 0)} "
        f"pdf_pages={report['checks'].get('pdf_pages_verified')}"
    )
    for e in report["errors"]:
        s_tag = f" [slide {e['slide']}]" if "slide" in e else ""
        print(f"  ERROR [{e['gate']}/{e['code']}]{s_tag}: {e['message']}")
    for w in report["warnings"]:
        s_tag = f" [slide {w['slide']}]" if "slide" in w else ""
        print(f"  WARN  [{w['gate']}/{w['code']}]{s_tag}: {w['message']}")

    sys.exit(0 if report["status"] == "PASS" else 1)


if __name__ == "__main__":
    main()
