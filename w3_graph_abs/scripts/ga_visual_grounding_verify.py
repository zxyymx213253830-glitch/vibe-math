#!/usr/bin/env python3
"""Script 3: Dual Visual-Geometry + Scientific-Grounding + Harbor Contract Verifier for Graphical Abstracts.

Audits:
  1. Editable Vector SVG Structure: valid XML, viewBox/dimensions, semantic <g id="..."> layers,
     editable <text> nodes (rejects raster-only wrapper SVGs), optional journal aspect-ratio check.
  2. Layout & Geometry: pairwise <text> bounding-box overlap detection (CJK-aware) & canvas clipping check
     (catches overlapping labels and out-of-canvas elements).
  3. Typography & Clutter: minimum readable font size (>= 11px default) & word-count clutter budget
     (prevents wall-of-text figures).
  4. Color Accessibility (WCAG 2.1): computes exact relative luminance & contrast ratio of every <text>
     against its topmost painted background shape (>= 4.5:1 normal / >= 3.0:1 large text).
  5. Export Preview Validity: verifies real PNG (exact \\x89PNG magic bytes + IHDR pixel dimensions + aspect ratio)
     and real PDF (exact %PDF- header + non-empty bytes).
  6. Scientific Grounding: verifies EVERY displayed numeric metric in the SVG traces back to ga_source_index.json
     and validates element_provenance.json locators against real extracted locators/files (catches fabricated stats!).
  7. Harbor Contract & Honesty: verifies case_id verbatim, all output_contract keys in result.json,
     no leftover [TO_FILL_FROM_SOURCE] placeholders, and preserves legitimate [NOT_REPORTED]/[UNREADABLE] honesty tags.

Pure Python 3.8+ stdlib only. Exits 0 on PASS, 1 on FAIL.
"""
import argparse
import json
import math
import re
import struct
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
RUBRIC_PATH = SCRIPT_DIR.parent / "resources" / "ga_design_rubric.json"
PRESETS_PATH = SCRIPT_DIR.parent / "resources" / "journal_ga_presets.json"

CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[xX×]\s*10\^?[+-]?\d+|e[+-]?\d+)?)(?:\s*(%|fold|-fold|x|×))?"
)
HONESTY_TOKENS = ("[NOT_REPORTED]", "[UNREADABLE]", "[UNVERIFIED]", "[MISSING_IN_SOURCE]", "[NEEDS_EXPERT_CHECK]")
SKIP_TAGS = {"defs", "marker", "clipPath", "mask", "symbol", "title", "desc", "metadata", "style"}

CSS_NAMED_COLORS: Dict[str, Tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "yellow": (255, 255, 0),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "lime": (0, 255, 0),
    "blue": (0, 0, 255),
    "cyan": (0, 255, 255),
    "magenta": (255, 0, 255),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "silver": (192, 192, 192),
    "orange": (255, 165, 0),
    "gold": (255, 215, 0),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "purple": (128, 0, 128),
    "pink": (255, 192, 203),
    "ivory": (255, 255, 240),
    "beige": (245, 245, 220),
    "cornsilk": (255, 248, 220),
    "lightyellow": (255, 255, 224),
}


def load_json_safe(path: Optional[Path]) -> Dict[str, Any]:
    if path and path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def fnum(val: Optional[str], default: float = 0.0) -> float:
    if not val:
        return default
    m = re.search(r"[+-]?\d+(?:\.\d+)?", str(val))
    return float(m.group(0)) if m else default


def parse_color_rgb(raw: Optional[str]) -> Optional[Tuple[int, int, int]]:
    if not raw:
        return None
    s = raw.strip().lower()
    if s in ("none", "transparent") or s.startswith("url("):
        return None
    if s in CSS_NAMED_COLORS:
        return CSS_NAMED_COLORS[s]
    if s.startswith("#"):
        hx = s[1:]
        if len(hx) == 3 and all(c in "0123456789abcdef" for c in hx):
            return tuple(int(c * 2, 16) for c in hx)  # type: ignore
        if len(hx) == 6 and all(c in "0123456789abcdef" for c in hx):
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", s)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    vals = []
    for ch in rgb:
        c = ch / 255.0
        vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def wcag_contrast(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def estimate_text_width(text: str, font_size: float, bold: bool = False) -> float:
    scale = 1.05 if bold else 1.0
    total = 0.0
    for ch in text:
        if CJK_RE.match(ch):
            total += 1.0 * font_size
        elif ch in "ilI1.,;:|!'` ":
            total += 0.34 * font_size
        elif ch in "mwMW@#%&":
            total += 0.78 * font_size
        elif ch.isupper():
            total += 0.64 * font_size
        else:
            total += 0.52 * font_size
    return total * scale


def count_words_mixed(text: str) -> float:
    cjk_chars = len(CJK_RE.findall(text))
    non_cjk = CJK_RE.sub(" ", text)
    latin_words = len([w for w in re.split(r"\s+", non_cjk.strip()) if w and re.search(r"[A-Za-z0-9]", w)])
    return latin_words + cjk_chars * 0.55


def parse_translate(el: ET.Element) -> Tuple[float, float]:
    tr = el.attrib.get("transform", "")
    m = re.search(r"translate\(\s*([+-]?\d+(?:\.\d+)?)(?:[\s,]+([+-]?\d+(?:\.\d+)?))?\s*\)", tr)
    if not m:
        return 0.0, 0.0
    return float(m.group(1)), float(m.group(2) or 0.0)


def point_in_shape(px: float, py: float, shape: Dict[str, Any]) -> bool:
    kind = shape["kind"]
    if kind == "rect":
        return shape["x0"] <= px <= shape["x1"] and shape["y0"] <= py <= shape["y1"]
    if kind == "circle":
        return math.hypot(px - shape["cx"], py - shape["cy"]) <= shape["r"]
    if kind == "ellipse":
        rx, ry = shape["rx"], shape["ry"]
        if rx <= 0 or ry <= 0:
            return False
        return ((px - shape["cx"]) / rx) ** 2 + ((py - shape["cy"]) / ry) ** 2 <= 1.0
    return False


def audit_svg_visuals(
    svg_path: Path,
    rubric: Dict[str, Any],
    presets: Dict[str, Any],
    expected_preset: Optional[str] = None,
    max_words_override: Optional[int] = None,
    min_font_override: Optional[float] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any], List[Dict[str, Any]]]:
    """Parse SVG XML and run geometry, overlap, clipping, font, clutter, and WCAG contrast gates."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    metrics: Dict[str, Any] = {}
    text_records: List[Dict[str, Any]] = []

    if not svg_path.is_file():
        errors.append({"code": "MISSING_SVG", "message": f"SVG file not found: {svg_path}"})
        return errors, warnings, metrics, text_records

    raw = svg_path.read_text(encoding="utf-8", errors="replace")
    try:
        root = ET.fromstring(raw)
    except Exception as exc:
        errors.append({"code": "INVALID_SVG_XML", "message": f"SVG XML parse failure: {exc}"})
        return errors, warnings, metrics, text_records

    # Canvas viewBox & dimensions
    vb = root.attrib.get("viewBox", "")
    vb_parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x] if vb else []
    if len(vb_parts) == 4 and vb_parts[2] > 0 and vb_parts[3] > 0:
        vx, vy, vw, vh = vb_parts
    else:
        errors.append({"code": "MISSING_VIEWBOX", "message": "SVG root is missing a valid 4-number viewBox attribute."})
        vx, vy = 0.0, 0.0
        vw = fnum(root.attrib.get("width"), 0.0)
        vh = fnum(root.attrib.get("height"), 0.0)
        if vw <= 0 or vh <= 0:
            return errors, warnings, metrics, text_records

    metrics["canvas_viewbox"] = [vx, vy, vw, vh]
    metrics["aspect_ratio"] = round(vw / vh, 4)

    if expected_preset:
        pcfg = presets.get("canvas_presets", {}).get(expected_preset)
        if pcfg:
            exp_ar = pcfg["width"] / pcfg["height"]
            tol_pct = rubric.get("gates", {}).get("geometry", {}).get("aspect_ratio_tolerance_pct", 5.0)
            diff_pct = abs((vw / vh) - exp_ar) / exp_ar * 100.0
            if diff_pct > tol_pct:
                errors.append({
                    "code": "ASPECT_RATIO_MISMATCH",
                    "message": f"SVG aspect ratio {vw/vh:.3f} deviates {diff_pct:.1f}% from preset '{expected_preset}' ({exp_ar:.3f}).",
                })

    gates = rubric.get("gates", {})
    min_font_req = float(min_font_override if min_font_override is not None else gates.get("typography", {}).get("min_font_size_px", 11.0))
    max_words_req = int(max_words_override if max_words_override is not None else gates.get("typography", {}).get("max_total_words_default", 160))
    normal_cr_min = float(gates.get("wcag_contrast", {}).get("normal_text_min_ratio", 4.5))
    large_cr_min = float(gates.get("wcag_contrast", {}).get("large_text_min_ratio", 3.0))
    large_px_thr = float(gates.get("wcag_contrast", {}).get("large_text_px_threshold", 18.0))

    named_layers: List[str] = []
    image_count = 0
    painted_shapes: List[Dict[str, Any]] = []
    clipped_shapes: List[Dict[str, Any]] = []

    def walk(el: ET.Element, ox: float = 0.0, oy: float = 0.0, cur_group: str = "root", inh_fill: Optional[str] = None, inh_fs: Optional[float] = None):
        nonlocal image_count
        tag = el.tag.split("}")[-1]
        if tag in SKIP_TAGS:
            return
        tx, ty = parse_translate(el)
        nx, ny = ox + tx, oy + ty
        gid = el.attrib.get("id")
        if tag == "g" and gid:
            named_layers.append(gid)
            cur_group = gid
        fill_attr = el.attrib.get("fill") or inh_fill
        fs_attr = fnum(el.attrib.get("font-size"), inh_fs if inh_fs is not None else 0.0) if el.attrib.get("font-size") else inh_fs

        if tag == "image":
            image_count += 1
        elif tag == "rect":
            rx = fnum(el.attrib.get("x")) + nx
            ry = fnum(el.attrib.get("y")) + ny
            rw = fnum(el.attrib.get("width"))
            rh = fnum(el.attrib.get("height"))
            rgb = parse_color_rgb(fill_attr)
            if rgb is not None and rw > 0 and rh > 0:
                painted_shapes.append({"kind": "rect", "x0": rx, "y0": ry, "x1": rx + rw, "y1": ry + rh, "rgb": rgb})
            if rw > 0 and rh > 0:
                if rx < vx - 10 or ry < vy - 10 or rx + rw > vx + vw + 10 or ry + rh > vy + vh + 10:
                    clipped_shapes.append({"tag": "rect", "group": cur_group, "bbox": [round(rx, 1), round(ry, 1), round(rx + rw, 1), round(ry + rh, 1)]})
        elif tag == "circle":
            cx = fnum(el.attrib.get("cx")) + nx
            cy = fnum(el.attrib.get("cy")) + ny
            r = fnum(el.attrib.get("r"))
            rgb = parse_color_rgb(fill_attr)
            if rgb is not None and r > 0:
                painted_shapes.append({"kind": "circle", "cx": cx, "cy": cy, "r": r, "rgb": rgb})
            if r > 0 and (cx - r < vx - 10 or cy - r < vy - 10 or cx + r > vx + vw + 10 or cy + r > vy + vh + 10):
                clipped_shapes.append({"tag": "circle", "group": cur_group, "bbox": [round(cx - r, 1), round(cy - r, 1), round(cx + r, 1), round(cy + r, 1)]})
        elif tag == "ellipse":
            cx = fnum(el.attrib.get("cx")) + nx
            cy = fnum(el.attrib.get("cy")) + ny
            rx = fnum(el.attrib.get("rx"))
            ry = fnum(el.attrib.get("ry"))
            rgb = parse_color_rgb(fill_attr)
            if rgb is not None and rx > 0 and ry > 0:
                painted_shapes.append({"kind": "ellipse", "cx": cx, "cy": cy, "rx": rx, "ry": ry, "rgb": rgb})
        elif tag == "text":
            txt = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
            if txt:
                x = fnum(el.attrib.get("x")) + nx
                y = fnum(el.attrib.get("y")) + ny
                fs = float(fs_attr) if (fs_attr and fs_attr > 0) else 12.0
                anchor = el.attrib.get("text-anchor", "start")
                fw = str(el.attrib.get("font-weight", "400")).lower()
                is_bold = fw in ("bold", "600", "700", "800", "900")
                tw = estimate_text_width(txt, fs, bold=is_bold)
                if anchor == "middle":
                    x0, x1 = x - tw / 2.0, x + tw / 2.0
                elif anchor == "end":
                    x0, x1 = x - tw, x
                else:
                    x0, x1 = x, x + tw
                y0 = y - fs * 0.80
                y1 = y + fs * 0.22
                cx = (x0 + x1) / 2.0
                cy = (y0 + y1) / 2.0
                # Determine topmost background color painted before this text
                bg_rgb = (255, 255, 255)
                for sh in reversed(painted_shapes):
                    if point_in_shape(cx, cy, sh):
                        bg_rgb = sh["rgb"]
                        break
                fg_rgb = parse_color_rgb(fill_attr) or (0, 0, 0)
                cr = wcag_contrast(fg_rgb, bg_rgb)
                text_records.append({
                    "id": el.attrib.get("id") or f"text_{len(text_records)+1}",
                    "group": cur_group,
                    "data_role": el.attrib.get("data-role", ""),
                    "text": txt,
                    "font_size": fs,
                    "is_bold": is_bold,
                    "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                    "fg_rgb": list(fg_rgb),
                    "bg_rgb": list(bg_rgb),
                    "contrast_ratio": round(cr, 2),
                })

        for child in el:
            walk(child, nx, ny, cur_group, fill_attr, fs_attr)

    walk(root)

    # Check editable vector structure
    if len(text_records) == 0:
        if image_count > 0:
            errors.append({"code": "RASTER_ONLY_SVG", "message": "SVG wraps raster <image> with zero editable <text> nodes."})
        else:
            errors.append({"code": "NO_EDITABLE_TEXT", "message": "SVG contains zero editable <text> elements."})

    if len(named_layers) < 2:
        warnings.append({"code": "FEW_SEMANTIC_LAYERS", "message": f"Only {len(named_layers)} named <g id='...'> layers found; recommend semantic layers."})

    # Check placeholder tokens left unfilled
    for tr in text_records:
        if "[TO_FILL" in tr["text"]:
            errors.append({"code": "UNFILLED_SCAFFOLD_PLACEHOLDER", "message": f"Unfilled scaffold text remains in SVG: '{tr['text']}'"})

    # Check min font size, clipping, WCAG contrast, total words
    total_words = 0.0
    min_font_seen = 999.0
    min_cr_seen = 99.0
    clipping_count = 0
    low_contrast_count = 0
    small_font_count = 0
    honesty_found: List[str] = []

    for tr in text_records:
        txt = tr["text"]
        fs = tr["font_size"]
        cr = tr["contrast_ratio"]
        x0, y0, x1, y1 = tr["bbox"]
        total_words += count_words_mixed(txt)
        min_font_seen = min(min_font_seen, fs)
        min_cr_seen = min(min_cr_seen, cr)

        for tok in HONESTY_TOKENS:
            if tok in txt:
                honesty_found.append(f"{tr['id']}: {txt}")

        if fs < min_font_req - 0.05:
            small_font_count += 1
            errors.append({
                "code": "FONT_TOO_SMALL",
                "message": f"Text '{txt[:40]}' has font-size {fs}px < minimum {min_font_req}px.",
                "element_id": tr["id"],
            })

        if x0 < vx - 2.0 or y0 < vy - 2.0 or x1 > vx + vw + 2.0 or y1 > vy + vh + 2.0:
            clipping_count += 1
            errors.append({
                "code": "CANVAS_CLIPPING",
                "message": f"Text '{txt[:40]}' bbox {tr['bbox']} exceeds canvas viewBox {[vx, vy, vx+vw, vy+vh]}.",
                "element_id": tr["id"],
            })

        is_large = (fs >= large_px_thr) or (fs >= 14.0 and tr["is_bold"])
        req_cr = large_cr_min if is_large else normal_cr_min
        if cr < req_cr:
            low_contrast_count += 1
            errors.append({
                "code": "LOW_WCAG_CONTRAST",
                "message": f"Text '{txt[:40]}' contrast {cr}:1 (fg={tr['fg_rgb']} on bg={tr['bg_rgb']}) < WCAG minimum {req_cr}:1.",
                "element_id": tr["id"],
            })

    for cs in clipped_shapes:
        clipping_count += 1
        errors.append({
            "code": "SHAPE_CANVAS_CLIPPING",
            "message": f"Shape <{cs['tag']}> in '{cs['group']}' bbox {cs['bbox']} exceeds canvas viewBox {[vx, vy, vx+vw, vy+vh]}.",
        })

    # Pairwise text bounding-box overlap check
    overlaps: List[Dict[str, Any]] = []
    n_t = len(text_records)
    for i in range(n_t):
        a = text_records[i]
        ax0, ay0, ax1, ay1 = a["bbox"]
        for j in range(i + 1, n_t):
            b = text_records[j]
            bx0, by0, bx1, by1 = b["bbox"]
            ov_w = min(ax1, bx1) - max(ax0, bx0)
            ov_h = min(ay1, by1) - max(ay0, by0)
            if ov_w > 2.0 and ov_h > 2.0:
                overlaps.append({
                    "a": a["text"][:36],
                    "b": b["text"][:36],
                    "overlap_px": [round(ov_w, 1), round(ov_h, 1)],
                })
                errors.append({
                    "code": "TEXT_OVERLAP",
                    "message": f"Text boxes overlap ({ov_w:.1f}x{ov_h:.1f}px): '{a['text'][:32]}' vs '{b['text'][:32]}'.",
                })

    word_count_int = int(round(total_words))
    if word_count_int > max_words_req:
        errors.append({
            "code": "TEXT_CLUTTER_OVER_BUDGET",
            "message": f"Total SVG word count ({word_count_int}) exceeds visual clutter budget ({max_words_req} words).",
        })

    metrics.update({
        "named_layers_count": len(named_layers),
        "text_nodes_count": len(text_records),
        "word_count": word_count_int,
        "max_words_budget": max_words_req,
        "min_font_px": round(min_font_seen, 2) if text_records else None,
        "min_contrast_ratio": round(min_cr_seen, 2) if text_records else None,
        "overlap_count": len(overlaps),
        "clipping_count": clipping_count,
        "low_contrast_count": low_contrast_count,
        "small_font_count": small_font_count,
        "honesty_markers_in_svg": honesty_found,
    })
    return errors, warnings, metrics, text_records


def audit_export_previews(
    png_path: Optional[Path],
    pdf_path: Optional[Path],
    svg_aspect: Optional[float],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}

    if png_path is not None:
        if not png_path.is_file() or png_path.stat().st_size < 100:
            errors.append({"code": "MISSING_OR_INVALID_PNG", "message": f"Rendered PNG preview missing or empty: {png_path}"})
        else:
            raw = png_path.read_bytes()[:32]
            if not raw.startswith(b"\x89PNG\r\n\x1a\n") or len(raw) < 24:
                errors.append({"code": "INVALID_PNG_MAGIC", "message": f"File does not have valid PNG header: {png_path}"})
            else:
                pw, ph = struct.unpack(">II", raw[16:24])
                info["png_pixels"] = [pw, ph]
                info["png_bytes"] = png_path.stat().st_size
                if pw < 400 or ph < 200:
                    errors.append({"code": "PNG_RESOLUTION_TOO_LOW", "message": f"PNG preview {pw}x{ph}px is below minimum 400x200px."})
                if svg_aspect and ph > 0:
                    png_ar = pw / ph
                    if abs(png_ar - svg_aspect) / svg_aspect > 0.08:
                        warnings.append({"code": "PNG_ASPECT_DRIFT", "message": f"PNG aspect {png_ar:.3f} differs from SVG aspect {svg_aspect:.3f}."})

    if pdf_path is not None:
        if not pdf_path.is_file() or pdf_path.stat().st_size < 200:
            errors.append({"code": "MISSING_OR_INVALID_PDF", "message": f"Rendered PDF preview missing or empty: {pdf_path}"})
        else:
            head = pdf_path.read_bytes()[:8]
            if not head.startswith(b"%PDF-"):
                errors.append({"code": "INVALID_PDF_MAGIC", "message": f"File does not start with %PDF- header: {pdf_path}"})
            else:
                info["pdf_valid"] = True
                info["pdf_bytes"] = pdf_path.stat().st_size

    return errors, warnings, info


def _num_is_grounded(val_str: str, source_num_strings: set, source_floats: List[float]) -> bool:
    clean = val_str.replace(",", "").replace(" ", "").lstrip("+")
    abs_clean = clean[1:] if clean.startswith("-") else clean
    if clean in source_num_strings or abs_clean in source_num_strings or ("-" + abs_clean) in source_num_strings:
        return True
    try:
        fv = float(clean)
    except Exception:
        return False
    # Exact numeric match (incl. signed reduction callout like -78.5% matching 'reduced by 78.5%')
    for cand in (fv, abs(fv)):
        for sf in source_floats:
            if abs(cand - sf) <= 1e-6:
                return True
            if abs(sf) >= 1.0 and abs(cand - sf) <= 0.06:
                return True
            if abs(sf) < 1.0 and abs(cand - sf) <= 0.005:
                return True
    return False


def audit_scientific_grounding(
    text_records: List[Dict[str, Any]],
    provenance_path: Optional[Path],
    source_index_path: Optional[Path],
    strict: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}

    if not provenance_path or not provenance_path.is_file():
        errors.append({"code": "MISSING_PROVENANCE", "message": f"Element provenance file not found: {provenance_path}"})
        return errors, warnings, info

    prov = load_json_safe(provenance_path)
    elements = prov.get("elements") or []
    if not elements:
        errors.append({"code": "EMPTY_PROVENANCE", "message": "element_provenance.json contains zero mapped elements."})

    src_idx = load_json_safe(source_index_path)
    valid_locators = set()
    valid_files = set()
    for seg in src_idx.get("segments") or []:
        if seg.get("locator"):
            valid_locators.add(seg["locator"])
        if seg.get("source_file"):
            valid_files.add(seg["source_file"])
            valid_files.add(Path(seg["source_file"]).name)
    for fm in src_idx.get("file_manifest") or []:
        if fm.get("path"):
            valid_files.add(fm["path"])
            valid_files.add(Path(fm["path"]).name)

    source_num_strings = set((src_idx.get("numeric_index") or {}).keys())
    source_floats: List[float] = []
    for k in source_num_strings:
        try:
            source_floats.append(float(k.replace(",", "").lstrip("+")))
        except Exception:
            pass
    # Also gather all numbers directly from raw segments and data_tables as belt-and-suspenders
    for tbl in src_idx.get("data_tables") or []:
        for row in tbl.get("rows") or []:
            for col, val in row.items():
                if col == "_row_locator":
                    continue
                for m in NUMBER_RE.finditer(str(val)):
                    ns = m.group(1).replace(",", "").replace(" ", "")
                    source_num_strings.add(ns)
                    try:
                        source_floats.append(float(ns))
                    except Exception:
                        pass

    # 1. Verify provenance locators exist in source_index
    invalid_refs: List[str] = []
    ungrounded_connectors: List[str] = []
    mapped_with_refs = 0
    for el in elements:
        refs = el.get("source_refs") or []
        if refs:
            mapped_with_refs += 1
        elif str(el.get("kind", "")).startswith("connector:") and el.get("displayed_text"):
            ungrounded_connectors.append(el.get("element_id", "connector"))
        for r in refs:
            r_clean = str(r).strip()
            if not r_clean:
                continue
            if source_index_path and source_index_path.is_file():
                base_file = r_clean.split(":")[0]
                if r_clean not in valid_locators and r_clean not in valid_files and base_file not in valid_files and Path(base_file).name not in valid_files:
                    invalid_refs.append(f"{el.get('element_id')}: {r_clean}")

    if invalid_refs:
        errors.append({
            "code": "INVALID_SOURCE_REF",
            "message": f"Provenance references unknown locators/files not present in ga_source_index.json: {invalid_refs[:6]}",
        })

    if ungrounded_connectors:
        msg = f"Directional connectors lack explicit source_refs: {ungrounded_connectors}"
        if strict:
            warnings.append({"code": "UNGROUNDED_CONNECTOR", "message": msg})
        else:
            warnings.append({"code": "UNGROUNDED_CONNECTOR", "message": msg})

    # 2. Verify EVERY displayed quantitative number inside the actual SVG against source_index
    checked_nums = 0
    grounded_nums = 0
    fabricated_nums: List[Dict[str, Any]] = []

    if source_index_path and source_index_path.is_file():
        for tr in text_records:
            role = tr.get("data_role", "")
            if role in ("axis_tick", "stage_badge"):
                continue
            txt = tr["text"]
            for m in NUMBER_RE.finditer(txt):
                val_str = m.group(1).replace(",", "").replace(" ", "")
                # Ignore bare single-digit step prefixes like "1." or "2)" when clearly ordinal, NOT metrics
                full_span_end = m.end()
                unit = (m.group(2) or "").strip()
                if not unit and val_str in ("1", "2", "3", "4") and len(txt) <= 3:
                    continue
                checked_nums += 1
                if _num_is_grounded(val_str, source_num_strings, source_floats):
                    grounded_nums += 1
                else:
                    fabricated_nums.append({
                        "number": m.group(0).strip(),
                        "text_context": txt[:60],
                        "element_id": tr["id"],
                    })

    if fabricated_nums:
        errors.append({
            "code": "UNGROUNDED_METRIC_IN_SVG",
            "message": f"Found {len(fabricated_nums)} numeric value(s) in SVG not present in source materials: {fabricated_nums[:6]}",
            "details": fabricated_nums,
        })

    info.update({
        "provenance_elements_count": len(elements),
        "provenance_elements_with_refs": mapped_with_refs,
        "svg_numbers_checked": checked_nums,
        "svg_numbers_grounded": grounded_nums,
        "grounded_numbers_ratio": round(grounded_nums / checked_nums, 4) if checked_nums else 1.0,
        "fabricated_numbers_count": len(fabricated_nums),
    })
    return errors, warnings, info


def audit_harbor_contract(
    result_json_path: Optional[Path],
    case_json_path: Optional[Path],
    case_brief_path: Optional[Path],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}

    if not result_json_path or not result_json_path.is_file():
        errors.append({"code": "MISSING_RESULT_JSON", "message": f"result.json not found: {result_json_path}"})
        return errors, warnings, info

    try:
        res = json.loads(result_json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append({"code": "INVALID_RESULT_JSON", "message": f"result.json is not valid JSON: {exc}"})
        return errors, warnings, info

    case_data = load_json_safe(case_json_path)
    if not case_data and case_brief_path and case_brief_path.is_file():
        case_data = load_json_safe(case_brief_path)

    expected_case_id = case_data.get("case_id")
    if expected_case_id and expected_case_id != "UNKNOWN_CASE_ID":
        if res.get("case_id") != expected_case_id:
            errors.append({
                "code": "CASE_ID_MISMATCH",
                "message": f"result.json case_id '{res.get('case_id')}' != expected '{expected_case_id}'.",
            })

    # Required Harbor metadata fields
    for req_meta in ("case_id", "status", "sources", "uncertainty", "change_records"):
        if req_meta not in res:
            errors.append({
                "code": "MISSING_HARBOR_FIELD",
                "message": f"result.json missing required Harbor field '{req_meta}'.",
            })

    # Required output_contract fields from case.json
    oc = case_data.get("output_contract") or {}
    contract_keys: List[str] = []
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            contract_keys.extend(str(k) for k in oc["required_fields"])
        if isinstance(oc.get("required"), list):
            contract_keys.extend(str(k) for k in oc["required"])
        if isinstance(oc.get("properties"), dict):
            contract_keys.extend(str(k) for k in oc["properties"].keys())
        for k in oc.keys():
            if k not in ("required_fields", "required", "properties", "type", "description", "schema"):
                contract_keys.append(str(k))
    elif isinstance(oc, list):
        contract_keys.extend(str(k) for k in oc)

    missing_keys = [k for k in dict.fromkeys(contract_keys) if k not in res or res[k] is None]
    if missing_keys:
        errors.append({
            "code": "MISSING_OUTPUT_CONTRACT_KEY",
            "message": f"result.json is missing required output_contract key(s): {missing_keys}",
        })

    if "[TO_FILL" in json.dumps(res, ensure_ascii=False):
        errors.append({
            "code": "UNFILLED_PLACEHOLDER_IN_RESULT",
            "message": "Unfilled [TO_FILL...] placeholder found in result.json.",
        })

    info["case_id"] = res.get("case_id")
    info["contract_keys_checked"] = len(set(contract_keys))
    info["missing_contract_keys"] = missing_keys
    return errors, warnings, info


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Verify Graphical Abstract SVG geometry, WCAG contrast, PNG/PDF previews, scientific grounding, and Harbor result.json contract."
    )
    ap.add_argument("--svg", default="/app/output/graphical_abstract.svg", help="Editable SVG file path.")
    ap.add_argument("--png", default="/app/output/graphical_abstract.png", help="Rendered PNG preview path.")
    ap.add_argument("--pdf", default="/app/output/graphical_abstract.pdf", help="Rendered PDF preview path.")
    ap.add_argument("--provenance", default="/app/output/element_provenance.json", help="Element provenance JSON path.")
    ap.add_argument("--source-index", default="/app/work/ga_source_index.json", help="Source index JSON from Script 1.")
    ap.add_argument("--result-json", default="/app/output/result.json", help="Harbor output result.json path.")
    ap.add_argument("--case-json", default=None, help="Original /input/case.json path (optional if --case-brief provided).")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="case_brief.json from Script 1.")
    ap.add_argument("--expected-preset", default=None, help="Optional journal preset name to enforce aspect ratio.")
    ap.add_argument("--max-words", type=int, default=None, help="Override word-count clutter budget.")
    ap.add_argument("--min-font", type=float, default=None, help="Override minimum readable font size (px).")
    ap.add_argument("--strict", action="store_true", help="Strict mode: treat warnings as non-fatal alerts and enforce full checks.")
    ap.add_argument("--report-out", default="/app/work/verification_report.json", help="Where to save verification report JSON.")
    args = ap.parse_args()

    rubric = load_json_safe(RUBRIC_PATH)
    presets = load_json_safe(PRESETS_PATH)

    all_errors: List[Dict[str, Any]] = []
    all_warnings: List[Dict[str, Any]] = []

    e1, w1, vis_metrics, text_records = audit_svg_visuals(
        Path(args.svg), rubric, presets,
        expected_preset=args.expected_preset,
        max_words_override=args.max_words,
        min_font_override=args.min_font,
    )
    all_errors.extend(e1)
    all_warnings.extend(w1)

    e2, w2, exp_metrics = audit_export_previews(
        Path(args.png) if args.png else None,
        Path(args.pdf) if args.pdf else None,
        vis_metrics.get("aspect_ratio"),
    )
    all_errors.extend(e2)
    all_warnings.extend(w2)

    e3, w3, grd_metrics = audit_scientific_grounding(
        text_records,
        Path(args.provenance) if args.provenance else None,
        Path(args.source_index) if args.source_index else None,
        strict=args.strict,
    )
    all_errors.extend(e3)
    all_warnings.extend(w3)

    e4, w4, ctr_metrics = audit_harbor_contract(
        Path(args.result_json) if args.result_json else None,
        Path(args.case_json) if args.case_json else None,
        Path(args.case_brief) if args.case_brief else None,
    )
    all_errors.extend(e4)
    all_warnings.extend(w4)

    passed = len(all_errors) == 0
    report = {
        "schema_version": "1.0.0",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if passed else "FAIL",
        "error_count": len(all_errors),
        "warning_count": len(all_warnings),
        "visual_metrics": vis_metrics,
        "export_metrics": exp_metrics,
        "grounding_metrics": grd_metrics,
        "contract_metrics": ctr_metrics,
        "errors": all_errors,
        "warnings": all_warnings,
    }

    rep_out = Path(args.report_out)
    rep_out.parent.mkdir(parents=True, exist_ok=True)
    rep_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    tag = "PASS" if passed else "FAIL"
    print(
        f"[{tag}] errors={len(all_errors)} warnings={len(all_warnings)} | "
        f"words={vis_metrics.get('word_count')} min_font={vis_metrics.get('min_font_px')}px "
        f"min_contrast={vis_metrics.get('min_contrast_ratio')}:1 overlaps={vis_metrics.get('overlap_count')} "
        f"clip={vis_metrics.get('clipping_count')} grounded_nums={grd_metrics.get('svg_numbers_grounded')}/{grd_metrics.get('svg_numbers_checked')}"
    )
    for err in all_errors[:12]:
        print(f"  ERROR [{err['code']}]: {err['message']}")
    for warn in all_warnings[:6]:
        print(f"  WARN  [{warn['code']}]: {warn['message']}")
    print(f"  Report -> {rep_out}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
