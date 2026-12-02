#!/usr/bin/env python3
"""Script 3: Independent Pure-Stdlib Visual-Geometry, Scientific-Grounding & Harbor Contract Verifier.

Zero third-party dependencies (Python 3.8+ stdlib only).
Audits diagram.svg, rendered diagram.png & diagram.pdf, diagram_provenance.json, and result.json
against diagram_source_index.json and /input/case.json across 5 independent gates:
  Gate 1: True editable layered vector SVG structure & CJK font-stack safety
  Gate 2: Visual geometry (zero text overlap, zero canvas clipping, font >= 11px, WCAG 2.1 contrast, legend completeness)
  Gate 3: Real rendered PNG & PDF preview binary header & dimension validation
  Gate 4: Scientific grounding (zero fabricated parameters/units, provenance locator validity, flow direction consistency, required components)
  Gate 5: Harbor result.json contract (exact case_id, all output_contract keys, honest status/sources/uncertainty/change_records)
"""
import argparse
import json
import math
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone


SCRIPT_VERSION = "1.0.0"

# Named CSS colors (subset covering standard palette & SVG defaults)
CSS_NAMED_COLORS = {
    "white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "gray": "#808080", "grey": "#808080", "silver": "#c0c0c0",
    "navy": "#000080", "teal": "#008080", "orange": "#ffa500", "yellow": "#ffff00",
    "purple": "#800080", "maroon": "#800000", "olive": "#808000", "lime": "#00ff00",
    "aqua": "#00ffff", "cyan": "#00ffff", "magenta": "#ff00ff", "lightgray": "#d3d3d3",
    "lightgrey": "#d3d3d3", "darkgray": "#a9a9a9", "darkblue": "#00008b", "darkgreen": "#006400",
    "darkred": "#8b0000", "slategray": "#708090", "whitesmoke": "#f5f5f5",
}

CJK_FONT_HINTS = (
    "noto sans cjk", "noto sans sc", "source han", "wenquanyi", "yahei", "simhei",
    "simsun", "pingfang", "hiragino", "droid sans fallback", "songti", "heiti", "kaiti", "fangsong",
)

UNIT_PATTERN = (
    r"(?:°C|℃|K|MPa|kPa|hPa|Pa|mbar|bar|atm|Torr|psi|"
    r"nm|μm|um|mm|cm|"
    r"mL/min|μL/min|uL/min|L/min|mL/h|L/h|sccm|SLM|cm3/min|"
    r"kW|mW|μW|uW|W(?![a-zA-Z])|"
    r"kV|mV|μV|V(?![a-zA-Z])|"
    r"mA|μA|uA|nA|A(?![a-zA-Z])|"
    r"GHz|MHz|kHz|Hz|"
    r"mg/mL|μg/mL|ug/mL|ng/mL|g/L|mg/L|mol/L|mmol/L|mM|μM|uM|nM|pM|M(?![a-zA-Z])|"
    r"wt%|vol%|mol%|%|ppm|ppb|"
    r"kg|mg|μg|ug|ng|g(?![a-zA-Z])|"
    r"mL|μL|uL|nL|L(?![a-zA-Z])|"
    r"hours|hour|hrs|hr|min|ms|μs|us|ns|ps|fs|days|day|weeks|week|months|month|h(?![a-zA-Z])|s(?![a-zA-Z])|"
    r"rpm|×g|xg|kDa|Da|bp|kb|Mb|mmHg|Ω|kΩ|MΩ|ohm)"
)

PARAM_RE = re.compile(
    r"(?<!\w)(?:pH\s*(?:=|:|~)?\s*\d+(?:\.\d+)?(?:\s*(?:[-–~]|to)\s*\d+(?:\.\d+)?)?|"
    r"[+-]?\d+(?:\.\d+)?(?:\s*(?:±|\+/-|[-–~]|to)\s*\d+(?:\.\d+)?)?\s*"
    + UNIT_PATTERN
    + r")(?!\w)"
)


def parse_hex_color(col):
    """Parse hex, rgb(), or CSS named color to (R, G, B) in [0..255], or None."""
    if not col:
        return None
    s = col.strip().lower()
    if s in ("none", "transparent") or s.startswith("url("):
        return None
    if s in CSS_NAMED_COLORS:
        s = CSS_NAMED_COLORS[s]
    if s.startswith("#"):
        hx = s[1:]
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        if len(hx) >= 6:
            try:
                return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))
            except ValueError:
                return None
    m = re.match(r"rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", s)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def relative_luminance(rgb):
    """WCAG 2.1 relative luminance for (R, G, B) in [0..255]."""
    def chan(c):
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * chan(rgb[0]) + 0.7152 * chan(rgb[1]) + 0.0722 * chan(rgb[2])


def wcag_contrast_ratio(rgb1, rgb2):
    l1 = relative_luminance(rgb1)
    l2 = relative_luminance(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def parse_style_dict(style_str):
    out = {}
    for part in (style_str or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def get_svg_prop(el, key, default=None):
    if key in el.attrib:
        return el.attrib[key]
    sd = parse_style_dict(el.attrib.get("style", ""))
    return sd.get(key.lower(), default)


def mat_mul(a, b):
    return [[a[r][0]*b[0][c] + a[r][1]*b[1][c] + a[r][2]*b[2][c] for c in range(3)] for r in range(3)]


def apply_mat(m, x, y):
    return (m[0][0]*x + m[0][1]*y + m[0][2], m[1][0]*x + m[1][1]*y + m[1][2])


def parse_transform(tstr):
    m = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if not tstr:
        return m
    for fn, argstr in re.findall(r"(translate|scale|rotate|matrix)\s*\(([^)]+)\)", tstr):
        vals = [float(v) for v in re.findall(r"[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?", argstr, re.I)]
        if fn == "translate" and len(vals) >= 1:
            tx = vals[0]
            ty = vals[1] if len(vals) > 1 else 0.0
            m = mat_mul(m, [[1, 0, tx], [0, 1, ty], [0, 0, 1]])
        elif fn == "scale" and len(vals) >= 1:
            sx = vals[0]
            sy = vals[1] if len(vals) > 1 else sx
            m = mat_mul(m, [[sx, 0, 0], [0, sy, 0], [0, 0, 1]])
        elif fn == "rotate" and len(vals) >= 1:
            ang = math.radians(vals[0])
            ca, sa = math.cos(ang), math.sin(ang)
            if len(vals) >= 3:
                cx, cy = vals[1], vals[2]
                m = mat_mul(m, [[1, 0, cx], [0, 1, cy], [0, 0, 1]])
                m = mat_mul(m, [[ca, -sa, 0], [sa, ca, 0], [0, 0, 1]])
                m = mat_mul(m, [[1, 0, -cx], [0, 1, -cy], [0, 0, 1]])
            else:
                m = mat_mul(m, [[ca, -sa, 0], [sa, ca, 0], [0, 0, 1]])
        elif fn == "matrix" and len(vals) >= 6:
            a, b, c, d, e, f = vals[:6]
            m = mat_mul(m, [[a, c, e], [b, d, f], [0, 0, 1]])
    return m


def estimate_text_width(text, font_size):
    total = 0.0
    for ch in text or "":
        o = ord(ch)
        if 0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF:
            total += 0.98 * font_size
        elif ch in "MW@#%&":
            total += 0.74 * font_size
        elif ch in "ilI1.,:;|!'\" ":
            total += 0.32 * font_size
        elif ch.isupper():
            total += 0.64 * font_size
        else:
            total += 0.52 * font_size
    return total


def parse_viewbox(root):
    vb = root.attrib.get("viewBox", "")
    nums = [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", vb)]
    if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
        return tuple(nums), True
    wm = re.search(r"([+-]?\d+(?:\.\d+)?)", root.attrib.get("width", ""))
    hm = re.search(r"([+-]?\d+(?:\.\d+)?)", root.attrib.get("height", ""))
    if wm and hm and float(wm.group(1)) > 0 and float(hm.group(1)) > 0:
        return (0.0, 0.0, float(wm.group(1)), float(hm.group(1))), False
    return None, False


def normalize_unit_token(u):
    u = u.strip()
    mapping = {
        "℃": "°c", "°c": "°c", "c": "°c",
        "μm": "um", "um": "um",
        "μl": "ul", "ul": "ul",
        "μl/min": "ul/min", "ul/min": "ul/min",
        "μg/ml": "ug/ml", "ug/ml": "ug/ml",
        "μg": "ug", "ug": "ug",
        "μm": "um", "μw": "uw", "μa": "ua", "μv": "uv", "μs": "us",
        "hrs": "h", "hr": "h", "hour": "h", "hours": "h", "h": "h",
        "days": "day", "weeks": "week", "months": "month",
        "×g": "xg", "xg": "xg",
        "ohm": "ω", "ω": "ω", "Ω": "ω",
    }
    low = u.lower()
    return mapping.get(low, low)


def extract_param_signatures(text):
    """Extract normalized (numeric_values_tuple, normalized_unit, raw_str) from text."""
    sigs = []
    for m in PARAM_RE.finditer(text or ""):
        raw = " ".join(m.group(0).split())
        if raw.lower().startswith("ph"):
            nums = tuple(round(float(x), 6) for x in re.findall(r"\d+(?:\.\d+)?", raw))
            sigs.append((nums, "ph", raw))
            continue
        um = re.search(UNIT_PATTERN + r"$", raw)
        if not um:
            continue
        unit_norm = normalize_unit_token(um.group(0))
        num_part = raw[:um.start()]
        nums = tuple(round(float(x), 6) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", num_part))
        if nums:
            sigs.append((nums, unit_norm, raw))
    return sigs


def verify_png_file(png_path):
    """Pure-stdlib PNG header + IHDR dimension verifier."""
    if not png_path or not os.path.isfile(png_path):
        return False, "PNG file missing", {}
    sz = os.path.getsize(png_path)
    if sz < 200:
        return False, f"PNG file too small ({sz} bytes)", {"bytes": sz}
    with open(png_path, "rb") as f:
        hdr = f.read(32)
    if not hdr.startswith(b"\x89PNG\r\n\x1a\n"):
        return False, "Invalid PNG magic header", {"bytes": sz}
    if hdr[12:16] != b"IHDR":
        return False, "Missing PNG IHDR chunk", {"bytes": sz}
    width, height = struct.unpack(">II", hdr[16:24])
    if width < 300 or height < 200:
        return False, f"PNG dimensions too small ({width}x{height})", {"bytes": sz, "width": width, "height": height}
    return True, "ok", {"bytes": sz, "width": width, "height": height}


def verify_pdf_file(pdf_path):
    """Pure-stdlib PDF header & EOF verifier."""
    if not pdf_path or not os.path.isfile(pdf_path):
        return False, "PDF file missing", {}
    sz = os.path.getsize(pdf_path)
    if sz < 200:
        return False, f"PDF file too small ({sz} bytes)", {"bytes": sz}
    with open(pdf_path, "rb") as f:
        data = f.read()
    if not data.startswith(b"%PDF-"):
        return False, "Invalid PDF header (missing %PDF-)", {"bytes": sz}
    if b"%%EOF" not in data[-1024:]:
        return False, "Truncated PDF (missing %%EOF)", {"bytes": sz}
    return True, "ok", {"bytes": sz}


def parse_output_contract_keys(case_obj):
    oc = case_obj.get("output_contract")
    if isinstance(oc, list):
        return [str(x) for x in oc]
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            return [str(x) for x in oc["required_fields"]]
        if isinstance(oc.get("required"), list):
            return [str(x) for x in oc["required"]]
        if isinstance(oc.get("fields"), dict):
            return list(oc["fields"].keys())
        if isinstance(oc.get("fields"), list):
            return [str(x) for x in oc["fields"]]
        return [k for k in oc.keys() if k not in ("description", "format", "version", "notes", "schema_version")]
    return []


def run_verification(svg_path, png_path, pdf_path, prov_path, source_index_path, case_json_path, result_json_path):
    errors = []
    warnings = []
    metrics = {}

    def add_err(code, msg, detail=None):
        rec = {"code": code, "message": msg}
        if detail is not None:
            rec["detail"] = detail
        errors.append(rec)

    def add_warn(code, msg, detail=None):
        rec = {"code": code, "message": msg}
        if detail is not None:
            rec["detail"] = detail
        warnings.append(rec)

    # -------------------------------------------------------------------------
    # GATE 1 & GATE 2: SVG STRUCTURE + VISUAL GEOMETRY AUDIT
    # -------------------------------------------------------------------------
    svg_texts = []
    svg_text_boxes = []
    svg_shapes = []  # (aabb, fill_rgb, tag, id)
    svg_flow_types = set()
    legend_flow_types = set()
    legend_strokes = set()
    edge_strokes = set()
    has_legend_group = False
    legend_has_content = False
    has_cjk_text = False
    declared_fonts = []

    if not svg_path or not os.path.isfile(svg_path):
        add_err("MISSING_SVG", f"Editable SVG not found: {svg_path}")
        root = None
    else:
        try:
            tree = ET.parse(svg_path)
            root = tree.getroot()
        except ET.ParseError as e:
            add_err("INVALID_SVG_XML", f"SVG is not valid XML: {e}")
            root = None

    if root is not None:
        rtag = root.tag.split("}")[-1]
        if rtag != "svg":
            add_err("INVALID_SVG_ROOT", f"Root element is <{rtag}>, expected <svg>")

        vb, has_vb = parse_viewbox(root)
        if vb is None:
            add_err("MISSING_VIEWBOX", "SVG lacks valid viewBox and width/height dimensions")
            vx, vy, vw, vh = 0.0, 0.0, 1200.0, 800.0
        else:
            vx, vy, vw, vh = vb
            if not has_vb:
                add_warn("NO_VIEWBOX_ATTR", "SVG relies on width/height without explicit viewBox attribute")
        metrics["canvas"] = {"vx": vx, "vy": vy, "vw": vw, "vh": vh}

        # Collect declared fonts from <style> and attributes
        named_groups = []
        vector_prim_count = 0
        image_raster_count = 0
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "style" and el.text:
                for fm in re.findall(r"font-family\s*:\s*([^;}\n]+)", el.text, re.I):
                    declared_fonts.append(fm.strip())
            ff = get_svg_prop(el, "font-family")
            if ff:
                declared_fonts.append(ff)
            if tag == "g" and el.attrib.get("id"):
                gid = el.attrib["id"]
                named_groups.append(gid)
                if "legend" in gid.lower():
                    has_legend_group = True
                    if len(list(el)) > 0:
                        legend_has_content = True
            if tag in ("rect", "circle", "ellipse", "polygon", "polyline", "line", "path"):
                vector_prim_count += 1
            if tag == "image":
                href = el.attrib.get("href") or el.attrib.get("{http://www.w3.org/1999/xlink}href") or ""
                if "data:image/" in href:
                    image_raster_count += 1

        if image_raster_count > 0 and vector_prim_count < 5:
            add_err("RASTER_ONLY_SVG", "SVG embeds a raster screenshot instead of true editable vector primitives.")
        if len(named_groups) < 2:
            add_warn("FEW_SEMANTIC_LAYERS", f"Only {len(named_groups)} named <g id=...> layer groups found; prefer layered SVG.")

        # Walk DOM in paint order to capture exact transformed shapes, text boxes, flows, and legend items
        def walk_dom(el, pmat, in_legend=False, in_edges=False, parent_bg_rgb=(255, 255, 255)):
            nonlocal has_cjk_text
            tag = el.tag.split("}")[-1]
            if tag in ("defs", "metadata", "title", "desc", "style"):
                return
            cmat = mat_mul(pmat, parse_transform(el.attrib.get("transform", "")))
            eid = el.attrib.get("id", "")
            now_legend = in_legend or ("legend" in eid.lower())
            now_edges = in_edges or (eid == "layer-edges") or bool(el.attrib.get("data-edge-id") and el.attrib.get("data-from"))

            # Track flow types on edges and legend
            ft = el.attrib.get("data-flow-type")
            if ft:
                if now_legend:
                    legend_flow_types.add(ft)
                elif el.attrib.get("data-edge-id") or now_edges:
                    svg_flow_types.add(ft)

            if tag in ("g", "svg"):
                for ch in el:
                    walk_dom(ch, cmat, now_legend, now_edges, parent_bg_rgb)
                return

            fill_raw = get_svg_prop(el, "fill", "none")
            stroke_raw = get_svg_prop(el, "stroke", "none")
            fill_rgb = parse_hex_color(fill_raw)
            stroke_rgb = parse_hex_color(stroke_raw)

            if now_edges and tag in ("path", "line", "polyline") and stroke_raw and stroke_raw != "none":
                edge_strokes.add(stroke_raw.lower())
            if now_legend and tag in ("path", "line", "polyline", "rect") and stroke_raw and stroke_raw != "none":
                legend_strokes.add(stroke_raw.lower())

            # Geometry tracking for clipping and background fill lookup
            if tag == "rect":
                x = float(el.attrib.get("x", 0))
                y = float(el.attrib.get("y", 0))
                w = float(el.attrib.get("width", 0))
                h = float(el.attrib.get("height", 0))
                p1 = apply_mat(cmat, x, y)
                p2 = apply_mat(cmat, x + w, y + h)
                aabb = (min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1]))
                if fill_rgb is not None:
                    svg_shapes.append((aabb, fill_rgb, tag, eid))
                check_clip(aabb, f"rect#{eid or 'anon'}")

            elif tag == "circle":
                cx, cy = apply_mat(cmat, float(el.attrib.get("cx", 0)), float(el.attrib.get("cy", 0)))
                r = float(el.attrib.get("r", 0))
                aabb = (cx - r, cy - r, cx + r, cy + r)
                if fill_rgb is not None:
                    svg_shapes.append((aabb, fill_rgb, tag, eid))
                check_clip(aabb, f"circle#{eid or 'anon'}")

            elif tag == "ellipse":
                cx, cy = apply_mat(cmat, float(el.attrib.get("cx", 0)), float(el.attrib.get("cy", 0)))
                rx, ry = float(el.attrib.get("rx", 0)), float(el.attrib.get("ry", 0))
                aabb = (cx - rx, cy - ry, cx + rx, cy + ry)
                if fill_rgb is not None:
                    svg_shapes.append((aabb, fill_rgb, tag, eid))
                check_clip(aabb, f"ellipse#{eid or 'anon'}")

            elif tag == "polygon":
                nums = [float(v) for v in re.findall(r"[+-]?\d+(?:\.\d+)?", el.attrib.get("points", ""))]
                pts = [apply_mat(cmat, nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
                if pts:
                    aabb = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
                    if fill_rgb is not None:
                        svg_shapes.append((aabb, fill_rgb, tag, eid))
                    check_clip(aabb, f"polygon#{eid or 'anon'}")

            elif tag == "text":
                base_x = float(el.attrib.get("x", 0))
                base_y = float(el.attrib.get("y", 0))
                fs_raw = str(get_svg_prop(el, "font-size", "12"))
                fs_m = re.search(r"(\d+(?:\.\d+)?)", fs_raw)
                fs = float(fs_m.group(1)) if fs_m else 12.0
                fw = str(get_svg_prop(el, "font-weight", "normal")).lower()
                is_bold = fw in ("bold", "600", "700", "800", "900")
                anchor = str(get_svg_prop(el, "text-anchor", "start")).lower()
                t_rgb = parse_hex_color(get_svg_prop(el, "fill", "#000000")) or (0, 0, 0)

                tspans = [ch for ch in el if ch.tag.split("}")[-1] == "tspan"]
                text_items = []
                if tspans:
                    cur_y = base_y
                    for ts in tspans:
                        tstr = (ts.text or "").strip()
                        tx_r = float(ts.attrib.get("x", base_x))
                        if "y" in ts.attrib:
                            cur_y = float(ts.attrib["y"])
                        elif "dy" in ts.attrib:
                            dy_s = ts.attrib["dy"]
                            dy_v = float(re.sub(r"[^0-9.\-+]", "", dy_s) or 0)
                            if "em" in dy_s:
                                dy_v *= fs
                            cur_y += dy_v
                        if tstr:
                            text_items.append((tx_r, cur_y, tstr))
                else:
                    tstr = " ".join("".join(el.itertext()).split())
                    if tstr:
                        text_items.append((base_x, base_y, tstr))

                for tx_r, ty_r, tstr in text_items:
                    if re.search(r"[\u4e00-\u9fff]", tstr):
                        has_cjk_text = True
                    px, py = apply_mat(cmat, tx_r, ty_r)
                    tw = estimate_text_width(tstr, fs)
                    if anchor == "middle":
                        x1, x2 = px - tw / 2.0, px + tw / 2.0
                    elif anchor == "end":
                        x1, x2 = px - tw, px
                    else:
                        x1, x2 = px, px + tw
                    y1 = py - fs * 0.72
                    y2 = py + fs * 0.16
                    tbox = (x1, y1, x2, y2)

                    # Find topmost painted background shape containing text midpoint
                    mid_x, mid_y = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    bg_rgb = (255, 255, 255)
                    for sb, srgb, _, _ in svg_shapes:
                        if sb[0] - 1 <= mid_x <= sb[2] + 1 and sb[1] - 1 <= mid_y <= sb[3] + 1:
                            bg_rgb = srgb

                    svg_texts.append({
                        "id": eid,
                        "text": tstr,
                        "font_size": fs,
                        "is_bold": is_bold,
                        "text_rgb": t_rgb,
                        "bg_rgb": bg_rgb,
                        "bbox": tbox,
                    })
                    svg_text_boxes.append((tbox, tstr, eid))

                    # Gate 2a: Minimum readable font size (>= 11px)
                    if fs < 11.0:
                        add_err("MIN_FONT_SIZE", f"Text '{tstr[:40]}' has font-size {fs}px < 11px minimum.", {"id": eid, "font_size": fs})

                    # Gate 2b: Canvas clipping on text
                    check_clip(tbox, f"text '{tstr[:32]}'")

                    # Gate 2d: WCAG 2.1 contrast check
                    cr = wcag_contrast_ratio(t_rgb, bg_rgb)
                    min_cr = 3.0 if (fs >= 18.0 or (fs >= 14.0 and is_bold)) else 4.5
                    if cr < min_cr:
                        add_err(
                            "LOW_WCAG_CONTRAST",
                            f"Text '{tstr[:40]}' contrast ratio {cr:.2f}:1 < WCAG AA {min_cr}:1 (fg={t_rgb}, bg={bg_rgb}).",
                            {"id": eid, "contrast": round(cr, 2), "required": min_cr},
                        )

        clip_reported = [0]

        def check_clip(box, desc):
            tol = 4.0
            if box[0] < vx - tol or box[1] < vy - tol or box[2] > vx + vw + tol or box[3] > vy + vh + tol:
                clip_reported[0] += 1
                if clip_reported[0] <= 15:
                    add_err(
                        "CANVAS_CLIPPING",
                        f"Element {desc} extends outside viewBox ({vx},{vy},{vw},{vh}): bbox={[round(v, 1) for v in box]}",
                    )

        ident = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        walk_dom(root, ident)

        if not svg_texts:
            add_err("NO_EDITABLE_TEXT", "SVG contains zero <text> elements (labels missing or converted to outlines).")

        # CJK font-family safety check
        if has_cjk_text:
            joined_fonts = " ".join(declared_fonts).lower()
            if not any(h in joined_fonts for h in CJK_FONT_HINTS):
                add_err(
                    "MISSING_CJK_FONT_STACK",
                    "SVG contains CJK characters but declares no CJK-capable font family (risk of tofu boxes on export).",
                    {"declared_fonts": declared_fonts},
                )

        # Gate 2c: Pairwise text-box overlap check
        overlap_count = 0
        for i in range(len(svg_text_boxes)):
            b1, t1, id1 = svg_text_boxes[i]
            for j in range(i + 1, len(svg_text_boxes)):
                b2, t2, id2 = svg_text_boxes[j]
                ow = min(b1[2], b2[2]) - max(b1[0], b2[0])
                oh = min(b1[3], b2[3]) - max(b1[1], b2[1])
                if ow > 2.5 and oh > 2.5:
                    overlap_count += 1
                    if overlap_count <= 15:
                        add_err(
                            "TEXT_OVERLAP",
                            f"Text overlap between '{t1[:35]}' and '{t2[:35]}' (overlap {ow:.1f}x{oh:.1f}px).",
                            {"a": t1, "b": t2, "bbox_a": [round(v, 1) for v in b1], "bbox_b": [round(v, 1) for v in b2]},
                        )

        # Gate 2e: Multi-flow legend completeness
        multi_flow_needed = len(svg_flow_types) >= 2 or len(edge_strokes) >= 2
        if multi_flow_needed:
            if not has_legend_group or not legend_has_content:
                add_err(
                    "MISSING_LEGEND",
                    f"Diagram uses multiple flow types ({sorted(svg_flow_types or edge_strokes)}) but lacks a populated legend group.",
                )
            elif svg_flow_types:
                missing_ft = sorted(svg_flow_types - legend_flow_types)
                if missing_ft:
                    add_err(
                        "INCOMPLETE_LEGEND",
                        f"Legend omits flow types used in diagram: {missing_ft}",
                        {"used": sorted(svg_flow_types), "in_legend": sorted(legend_flow_types)},
                    )

        metrics["svg_text_count"] = len(svg_texts)
        metrics["svg_named_layers"] = named_groups
        metrics["svg_flow_types"] = sorted(svg_flow_types)
        metrics["text_overlap_count"] = overlap_count

    # -------------------------------------------------------------------------
    # GATE 3: RENDERED PREVIEW INTEGRITY (PNG & PDF)
    # -------------------------------------------------------------------------
    png_ok, png_msg, png_meta = verify_png_file(png_path)
    if not png_ok:
        add_err("INVALID_PNG_PREVIEW", f"Rendered PNG check failed ({png_path}): {png_msg}", png_meta)
    metrics["png"] = png_meta

    pdf_ok, pdf_msg, pdf_meta = verify_pdf_file(pdf_path)
    if not pdf_ok:
        add_err("INVALID_PDF_PREVIEW", f"Rendered PDF check failed ({pdf_path}): {pdf_msg}", pdf_meta)
    metrics["pdf"] = pdf_meta

    # -------------------------------------------------------------------------
    # GATE 4: SCIENTIFIC GROUNDING & ANTI-HALLUCINATION AUDIT
    # -------------------------------------------------------------------------
    src_index = None
    if source_index_path and os.path.isfile(source_index_path):
        with open(source_index_path, "r", encoding="utf-8") as f:
            src_index = json.load(f)
    else:
        add_warn("NO_SOURCE_INDEX", f"Source index not found at {source_index_path}; grounding checks degraded.")

    case_obj = {}
    if case_json_path and os.path.isfile(case_json_path):
        with open(case_json_path, "r", encoding="utf-8") as f:
            case_obj = json.load(f)

    prov_obj = None
    if prov_path and os.path.isfile(prov_path):
        with open(prov_path, "r", encoding="utf-8") as f:
            prov_obj = json.load(f)
    else:
        add_err("MISSING_PROVENANCE", f"Provenance mapping file not found: {prov_path}")

    if src_index is not None:
        # Build source corpus & parameter signature index
        corpus_parts = [seg.get("text", "") for seg in src_index.get("segments", [])]
        corpus_parts.append(src_index.get("case_meta", {}).get("task_md_excerpt", ""))
        corpus_parts.append(json.dumps(case_obj, ensure_ascii=False))
        full_corpus = "\n".join(corpus_parts)
        full_corpus_lower = full_corpus.lower()

        src_param_sigs = extract_param_signatures(full_corpus)
        # Index by (numeric_value, normalized_unit) so ranges like 20-80 °C match 20 °C or 80 °C cleanly too
        src_val_unit_pairs = set()
        src_all_units = set()
        for nums, unorm, _ in src_param_sigs:
            src_all_units.add(unorm)
            for v in nums:
                src_val_unit_pairs.add((v, unorm))
            src_val_unit_pairs.add((nums, unorm))

        known_files = {m["path"] for m in src_index.get("files_manifest", [])}
        known_basenames = {os.path.basename(p) for p in known_files}

        # Check 4a: Every parameter (number + unit) in SVG text MUST trace back to source corpus
        svg_all_text = "\n".join(t["text"] for t in svg_texts)
        svg_params = extract_param_signatures(svg_all_text)
        fabricated_params = []
        for nums, unorm, raw_p in svg_params:
            matched = False
            if (nums, unorm) in src_val_unit_pairs:
                matched = True
            elif all((v, unorm) in src_val_unit_pairs for v in nums):
                matched = True
            elif raw_p.lower() in full_corpus_lower:
                matched = True
            if not matched:
                fabricated_params.append(raw_p)
                add_err(
                    "FABRICATED_PARAMETER",
                    f"Parameter '{raw_p}' rendered in SVG does not appear in any source document.",
                    {"parameter": raw_p, "values": list(nums), "unit": unorm},
                )
        metrics["svg_parameters_checked"] = len(svg_params)
        metrics["fabricated_parameters"] = fabricated_params

        # Check 4b: Provenance locator audit on every node & edge
        if prov_obj is not None:
            node_ids = {n["id"] for n in prov_obj.get("nodes", [])}
            node_labels = {n["id"]: n.get("label", n["id"]) for n in prov_obj.get("nodes", [])}

            for n in prov_obj.get("nodes", []):
                loc = str(n.get("source_locator", "")).strip()
                if not loc:
                    add_err("UNGROUNDED_ELEMENT", f"Node '{n['id']}' ({n.get('label', '')}) lacks a source_locator in provenance.")
                else:
                    file_part = loc.split(":")[0].strip()
                    if known_files and file_part not in known_files and os.path.basename(file_part) not in known_basenames and not loc.startswith("["):
                        add_err("INVALID_LOCATOR", f"Node '{n['id']}' references unknown source file '{file_part}' in locator '{loc}'.")

            for e in prov_obj.get("edges", []):
                u, v = e.get("from", ""), e.get("to", "")
                if node_ids and (u not in node_ids or v not in node_ids):
                    add_err("DANGLING_EDGE", f"Edge '{e.get('id')}' connects unknown node(s): {u} -> {v}")
                loc = str(e.get("source_locator", "")).strip()
                if not loc:
                    add_err("UNGROUNDED_ELEMENT", f"Edge '{e.get('id')}' ({u} -> {v}) lacks a source_locator in provenance.")
                else:
                    file_part = loc.split(":")[0].strip()
                    if known_files and file_part not in known_files and os.path.basename(file_part) not in known_basenames and not loc.startswith("["):
                        add_err("INVALID_LOCATOR", f"Edge '{e.get('id')}' references unknown source file '{file_part}' in locator '{loc}'.")

            # Check 4c: Flow direction consistency against explicit source connections / case.json required_connections
            src_directed = []
            for c in src_index.get("extracted_entities", {}).get("connections", []):
                src_directed.append((c["from"].lower(), c["to"].lower(), c.get("source_locator", "")))
            for rc in case_obj.get("required_connections", []) or []:
                if isinstance(rc, dict) and rc.get("from") and rc.get("to"):
                    src_directed.append((str(rc["from"]).lower(), str(rc["to"]).lower(), "case.json"))

            for e in prov_obj.get("edges", []):
                if e.get("flow_type") == "feedback":
                    continue
                u_lbl = node_labels.get(e.get("from", ""), e.get("from", "")).lower()
                v_lbl = node_labels.get(e.get("to", ""), e.get("to", "")).lower()
                if not u_lbl or not v_lbl:
                    continue
                # Check if source has v -> u and NOT u -> v
                forward_match = any((sf in u_lbl or u_lbl in sf) and (st in v_lbl or v_lbl in st) for sf, st, _ in src_directed)
                reverse_match = any((sf in v_lbl or v_lbl in sf) and (st in u_lbl or u_lbl in st) for sf, st, _ in src_directed)
                if reverse_match and not forward_match:
                    add_err(
                        "REVERSED_FLOW_DIRECTION",
                        f"Edge '{e.get('id')}' ({u_lbl} -> {v_lbl}) appears reversed relative to source connection ({v_lbl} -> {u_lbl}).",
                    )

        # Check 4d: Required components from case.json
        req_comps = case_obj.get("required_components") or case_obj.get("required_entities") or []
        svg_lower = svg_all_text.lower()
        for rc in req_comps:
            rc_s = str(rc).strip()
            if rc_s and rc_s.lower() not in svg_lower:
                add_err("MISSING_REQUIRED_COMPONENT", f"Required component '{rc_s}' from case.json not found in SVG text.")

        # Check 4f: Honesty markers count
        nr_count = len(re.findall(r"\[(?:NOT_REPORTED|UNVERIFIED|UNREADABLE)\]", svg_all_text))
        metrics["honesty_markers_in_svg"] = nr_count

    # -------------------------------------------------------------------------
    # GATE 5: HARBOR RESULT.JSON OUTPUT CONTRACT
    # -------------------------------------------------------------------------
    if result_json_path:
        if not os.path.isfile(result_json_path):
            add_err("MISSING_RESULT_JSON", f"Harbor result.json not found at {result_json_path}")
        else:
            try:
                with open(result_json_path, "r", encoding="utf-8") as f:
                    res_obj = json.load(f)
            except Exception as e:
                add_err("INVALID_RESULT_JSON", f"result.json is not valid JSON: {e}")
                res_obj = None

            if isinstance(res_obj, dict):
                expected_cid = case_obj.get("case_id")
                if expected_cid and res_obj.get("case_id") != expected_cid:
                    add_err("CASE_ID_MISMATCH", f"result.json case_id '{res_obj.get('case_id')}' != case.json '{expected_cid}'")
                if res_obj.get("status") not in ("completed", "partial", "failed"):
                    add_err("INVALID_STATUS", f"result.json status must be completed|partial|failed, got '{res_obj.get('status')}'")
                for meta_k in ("sources", "uncertainty", "change_records"):
                    if meta_k not in res_obj:
                        add_err("MISSING_HARBOR_FIELD", f"result.json missing required Harbor field '{meta_k}'")
                for req_k in parse_output_contract_keys(case_obj):
                    if req_k not in res_obj or res_obj[req_k] is None or res_obj[req_k] == "":
                        add_err("MISSING_CONTRACT_FIELD", f"result.json missing or empty output_contract field '{req_k}'")

    status = "PASS" if not errors else "FAIL"
    return {
        "schema_version": "1.0.0",
        "tool": "diagram_visual_grounding_verify.py",
        "tool_version": SCRIPT_VERSION,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "metrics": metrics,
    }


def main():
    ap = argparse.ArgumentParser(
        description="Independent visual-geometry, scientific-grounding, preview-integrity, and Harbor contract verifier."
    )
    ap.add_argument("--svg", required=True, help="Path to editable /app/output/diagram.svg.")
    ap.add_argument("--png", required=True, help="Path to rendered /app/output/diagram.png.")
    ap.add_argument("--pdf", required=True, help="Path to rendered /app/output/diagram.pdf.")
    ap.add_argument("--provenance", required=True, help="Path to /app/output/diagram_provenance.json.")
    ap.add_argument("--source-index", default="/app/work/diagram_source_index.json", help="Path to Script 1 source index JSON.")
    ap.add_argument("--case-json", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--result-json", default=None, help="Path to /app/output/result.json.")
    ap.add_argument("--report", default="/app/work/verify_report.json", help="Output path for JSON verification report.")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any ERROR is found.")
    args = ap.parse_args()

    report = run_verification(
        svg_path=args.svg,
        png_path=args.png,
        pdf_path=args.pdf,
        prov_path=args.provenance,
        source_index_path=args.source_index,
        case_json_path=args.case_json,
        result_json_path=args.result_json,
    )

    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "status": report["status"],
        "error_count": report["error_count"],
        "warning_count": report["warning_count"],
        "error_codes": [e["code"] for e in report["errors"]],
        "report": args.report,
    }, ensure_ascii=False, indent=2))

    if args.strict and report["error_count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
