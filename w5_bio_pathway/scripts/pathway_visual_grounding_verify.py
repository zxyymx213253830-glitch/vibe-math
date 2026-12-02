#!/usr/bin/env python3
"""Script 3: Independent pure-stdlib dual visual-geometry + SBGN semantic + biological
grounding + quantitative data + Harbor output_contract verifier.

Audits bio_pathway.svg, rendered PNG & PDF previews, pathway_provenance.json, and
result.json against Script 1's pathway_source_index.json and /input/case.json.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hex_to_rgb(hx: str) -> Optional[Tuple[int, int, int]]:
    s = (hx or "").strip()
    if not s or s.lower() in ("none", "transparent"):
        return None
    named = {
        "white": "#FFFFFF", "black": "#000000", "red": "#FF0000",
        "green": "#008000", "blue": "#0000FF", "gray": "#808080", "grey": "#808080",
    }
    if s.lower() in named:
        s = named[s.lower()]
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) == 6 and re.match(r"^[0-9a-fA-F]{6}$", h):
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", s, re.I)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])


def wcag_contrast(fg: Tuple[int, int, int], bg: Tuple[int, int, int]) -> float:
    l1, l2 = relative_luminance(fg), relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def estimate_text_width(text: str, font_px: float) -> float:
    w = 0.0
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f":
            w += font_px * 0.98
        elif ch in "ijlI1!|.,:; ":
            w += font_px * 0.30
        elif ch.isupper() or ch in "MW@#%":
            w += font_px * 0.62
        else:
            w += font_px * 0.50
    return w


def parse_translate(tr: str) -> Tuple[float, float]:
    tx, ty = 0.0, 0.0
    for m in re.finditer(r"translate\(\s*([-+]?[0-9.]+)(?:[\s,]+([-+]?[0-9.]+))?\s*\)", tr or ""):
        tx += float(m.group(1))
        ty += float(m.group(2) or 0.0)
    return tx, ty


def parse_float(val: Optional[str], default: float = 0.0) -> float:
    if val is None:
        return default
    m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)", str(val))
    return float(m.group(0)) if m else default


def rect_intersection_area(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    x_ov = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    y_ov = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return x_ov * y_ov


def point_in_rect(px: float, py: float, r: Tuple[float, float, float, float]) -> bool:
    return r[0] - 1.0 <= px <= r[2] + 1.0 and r[1] - 1.0 <= py <= r[3] + 1.0


def normalize_token(s: str) -> str:
    return re.sub(r"[\s_\-]+", "", (s or "").lower())


# ---------------------------------------------------------------------------
# SVG Visual Geometry & SBGN Semantic Audit
# ---------------------------------------------------------------------------

def audit_svg(svg_path: Path) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    metrics: Dict[str, Any] = {}

    if not svg_path.is_file():
        errors.append({"code": "MISSING_SVG", "message": f"Editable SVG not found: {svg_path}"})
        return {"errors": errors, "warnings": warnings, "metrics": metrics, "entities": [], "edges": []}

    try:
        tree = ET.parse(str(svg_path))
        root = tree.getroot()
    except Exception as exc:
        errors.append({"code": "SVG_XML_INVALID", "message": f"Invalid SVG XML: {exc}"})
        return {"errors": errors, "warnings": warnings, "metrics": metrics, "entities": [], "edges": []}

    vb_str = root.attrib.get("viewBox", "").strip()
    if vb_str:
        nums = [float(x) for x in re.split(r"[\s,]+", vb_str) if x]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            vx, vy, vw, vh = nums
        else:
            errors.append({"code": "SVG_MISSING_VIEWBOX", "message": f"Malformed viewBox: {vb_str}"})
            vx, vy, vw, vh = 0.0, 0.0, 1000.0, 700.0
    else:
        errors.append({"code": "SVG_MISSING_VIEWBOX", "message": "SVG lacks explicit viewBox attribute"})
        vx, vy = 0.0, 0.0
        vw = parse_float(root.attrib.get("width"), 1000.0)
        vh = parse_float(root.attrib.get("height"), 700.0)

    metrics["viewBox"] = [vx, vy, vw, vh]

    # Inventory <defs> markers and classify which are genuine T-bars vs arrowheads
    marker_defs: Dict[str, str] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] == "marker":
            mid = el.attrib.get("id", "")
            inner = ET.tostring(el, encoding="unicode")
            has_line = "<line" in inner
            has_poly_or_path = ("<polygon" in inner or "<path" in inner)
            low = mid.lower()
            if ("tbar" in low or "inhibit" in low or "blunt" in low) and (has_line or not has_poly_or_path):
                marker_defs[mid] = "tbar"
            elif "dot" in low or "circle" in inner and not has_poly_or_path:
                marker_defs[mid] = "dot"
            elif "diamond" in low or "uncertain" in low:
                marker_defs[mid] = "diamond"
            else:
                marker_defs[mid] = "arrow"

    # Walk DOM collecting layers, filled shapes (for WCAG bg), texts, entities, edges, legend
    layer_ids: Set[str] = set()
    filled_shapes: List[Tuple[Tuple[float, float, float, float], Tuple[int, int, int], str]] = []
    text_items: List[Dict[str, Any]] = []
    svg_entities: List[Dict[str, Any]] = []
    svg_edges: List[Dict[str, Any]] = []
    comp_rects: Dict[str, Tuple[float, float, float, float]] = {}
    legend_elem: Optional[ET.Element] = None
    shape_clip_count = 0

    def walk(el: ET.Element, ox: float, oy: float, parent_group_id: str) -> None:
        nonlocal legend_elem, shape_clip_count
        tag = el.tag.split("}")[-1]
        if tag == "defs":
            return
        tx, ty = parse_translate(el.attrib.get("transform", ""))
        nx, ny = ox + tx, oy + ty
        eid = el.attrib.get("id", "")

        if tag == "g":
            if eid:
                layer_ids.add(eid)
                if eid == "layer_legend" or "legend" in eid.lower():
                    legend_elem = el
            if el.attrib.get("data-entity-id"):
                # Compute bounding box of child shapes
                sbxs: List[Tuple[float, float, float, float]] = []
                for ch in el:
                    ctag = ch.tag.split("}")[-1]
                    if ctag == "rect":
                        rx = parse_float(ch.attrib.get("x")) + nx
                        ry = parse_float(ch.attrib.get("y")) + ny
                        rw = parse_float(ch.attrib.get("width"))
                        rh = parse_float(ch.attrib.get("height"))
                        sbxs.append((rx, ry, rx + rw, ry + rh))
                    elif ctag == "ellipse":
                        ecx = parse_float(ch.attrib.get("cx")) + nx
                        ecy = parse_float(ch.attrib.get("cy")) + ny
                        erx = parse_float(ch.attrib.get("rx"))
                        ery = parse_float(ch.attrib.get("ry"))
                        sbxs.append((ecx - erx, ecy - ery, ecx + erx, ecy + ery))
                    elif ctag == "polygon":
                        pts = [float(v) for v in re.split(r"[\s,]+", ch.attrib.get("points", "").strip()) if v]
                        xs = [pts[i] + nx for i in range(0, len(pts) - 1, 2)]
                        ys = [pts[i + 1] + ny for i in range(0, len(pts) - 1, 2)]
                        if xs and ys:
                            sbxs.append((min(xs), min(ys), max(xs), max(ys)))
                bbox = (
                    (min(b[0] for b in sbxs), min(b[1] for b in sbxs), max(b[2] for b in sbxs), max(b[3] for b in sbxs))
                    if sbxs else None
                )
                svg_entities.append({
                    "id": el.attrib.get("data-entity-id", eid),
                    "symbol": el.attrib.get("data-symbol", ""),
                    "kind": el.attrib.get("data-kind", ""),
                    "compartment": el.attrib.get("data-compartment", ""),
                    "refs": [r.strip() for r in el.attrib.get("data-refs", "").split(",") if r.strip()],
                    "bbox": bbox,
                })
            if el.attrib.get("data-edge-id"):
                path_el = None
                for ch in el:
                    if ch.tag.split("}")[-1] in ("path", "line", "polyline"):
                        path_el = ch
                        break
                svg_edges.append({
                    "id": el.attrib.get("data-edge-id", eid),
                    "source": el.attrib.get("data-source", ""),
                    "target": el.attrib.get("data-target", ""),
                    "type": el.attrib.get("data-type", ""),
                    "polarity": el.attrib.get("data-polarity", ""),
                    "evidence": el.attrib.get("data-evidence", ""),
                    "refs": [r.strip() for r in el.attrib.get("data-refs", "").split(",") if r.strip()],
                    "marker_end": path_el.attrib.get("marker-end", "") if path_el is not None else "",
                    "marker_start": path_el.attrib.get("marker-start", "") if path_el is not None else "",
                    "stroke_dasharray": path_el.attrib.get("stroke-dasharray", "") if path_el is not None else "",
                    "stroke": path_el.attrib.get("stroke", "") if path_el is not None else "",
                })
            if el.attrib.get("data-compartment") and not el.attrib.get("data-entity-id"):
                cname = el.attrib["data-compartment"]
                for ch in el:
                    if ch.tag.split("}")[-1] == "rect":
                        rx = parse_float(ch.attrib.get("x")) + nx
                        ry = parse_float(ch.attrib.get("y")) + ny
                        rw = parse_float(ch.attrib.get("width"))
                        rh = parse_float(ch.attrib.get("height"))
                        comp_rects[cname] = (rx, ry, rx + rw, ry + rh)
                        break
            for ch in el:
                walk(ch, nx, ny, eid or parent_group_id)
            return

        if tag == "svg":
            for ch in el:
                walk(ch, nx, ny, parent_group_id)
            return

        # Record filled shapes for background luminance lookup & canvas clipping
        fill_rgb = hex_to_rgb(el.attrib.get("fill", ""))
        shape_rect: Optional[Tuple[float, float, float, float]] = None
        if tag == "rect":
            x = parse_float(el.attrib.get("x")) + nx
            y = parse_float(el.attrib.get("y")) + ny
            w = parse_float(el.attrib.get("width"))
            h = parse_float(el.attrib.get("height"))
            shape_rect = (x, y, x + w, y + h)
        elif tag == "ellipse":
            cx = parse_float(el.attrib.get("cx")) + nx
            cy = parse_float(el.attrib.get("cy")) + ny
            rx = parse_float(el.attrib.get("rx"))
            ry = parse_float(el.attrib.get("ry"))
            shape_rect = (cx - rx, cy - ry, cx + rx, cy + ry)
        elif tag == "circle":
            cx = parse_float(el.attrib.get("cx")) + nx
            cy = parse_float(el.attrib.get("cy")) + ny
            r = parse_float(el.attrib.get("r"))
            shape_rect = (cx - r, cy - r, cx + r, cy + r)
        elif tag == "polygon":
            pts = [float(v) for v in re.split(r"[\s,]+", el.attrib.get("points", "").strip()) if v]
            xs = [pts[i] + nx for i in range(0, len(pts) - 1, 2)]
            ys = [pts[i + 1] + ny for i in range(0, len(pts) - 1, 2)]
            if xs and ys:
                shape_rect = (min(xs), min(ys), max(xs), max(ys))

        if shape_rect is not None:
            if fill_rgb is not None:
                filled_shapes.append((shape_rect, fill_rgb, parent_group_id))
            if (
                shape_rect[0] < vx - 8.0
                or shape_rect[1] < vy - 8.0
                or shape_rect[2] > vx + vw + 8.0
                or shape_rect[3] > vy + vh + 8.0
            ):
                shape_clip_count += 1

        # Also catch edges without wrapper <g data-edge-id> (e.g. edited external SVGs)
        if tag in ("path", "line", "polyline") and not parent_group_id.startswith("edge_") and not parent_group_id.startswith("layer_legend") and "legend" not in parent_group_id.lower():
            if el.attrib.get("data-type") or el.attrib.get("data-polarity"):
                svg_edges.append({
                    "id": eid or f"raw_{len(svg_edges)+1}",
                    "source": el.attrib.get("data-source", ""),
                    "target": el.attrib.get("data-target", ""),
                    "type": el.attrib.get("data-type", ""),
                    "polarity": el.attrib.get("data-polarity", ""),
                    "evidence": el.attrib.get("data-evidence", ""),
                    "refs": [r.strip() for r in el.attrib.get("data-refs", "").split(",") if r.strip()],
                    "marker_end": el.attrib.get("marker-end", ""),
                    "marker_start": el.attrib.get("marker-start", ""),
                    "stroke_dasharray": el.attrib.get("stroke-dasharray", ""),
                    "stroke": el.attrib.get("stroke", ""),
                })

        if tag == "text":
            txt = " ".join("".join(el.itertext()).split())
            if not txt:
                return
            x = parse_float(el.attrib.get("x")) + nx
            y = parse_float(el.attrib.get("y")) + ny
            fs = parse_float(el.attrib.get("font-size"), 12.0)
            anchor = el.attrib.get("text-anchor", "start")
            db = el.attrib.get("dominant-baseline", "auto")
            tw = estimate_text_width(txt, fs)
            th = fs * 1.05
            if anchor == "middle":
                x1, x2 = x - tw / 2.0, x + tw / 2.0
            elif anchor == "end":
                x1, x2 = x - tw, x
            else:
                x1, x2 = x, x + tw
            if db in ("central", "middle"):
                y1, y2 = y - th / 2.0, y + th / 2.0
            else:
                y1, y2 = y - th * 0.85, y + th * 0.15

            text_items.append({
                "id": eid or f"text_{len(text_items)+1}",
                "group": parent_group_id,
                "text": txt,
                "font_size": fs,
                "font_weight": el.attrib.get("font-weight", "normal"),
                "font_family": el.attrib.get("font-family", ""),
                "fill": el.attrib.get("fill", "#14202B"),
                "bbox": (x1, y1, x2, y2),
                "cx": (x1 + x2) / 2.0,
                "cy": (y1 + y2) / 2.0,
            })

    walk(root, 0.0, 0.0, "root")

    # 1. Semantic layers check
    if not any("entities" in lid or lid.startswith("node_") for lid in layer_ids):
        warnings.append({"code": "SVG_MISSING_ENTITY_LAYER", "message": "No semantic entity layer (<g id='layer_entities'> or node_*) found."})
    if not any("interactions" in lid or lid.startswith("edge_") for lid in layer_ids):
        warnings.append({"code": "SVG_MISSING_INTERACTION_LAYER", "message": "No semantic interaction layer (<g id='layer_interactions'> or edge_*) found."})

    # 2. Text overlap & canvas clipping & font-size & WCAG contrast
    overlaps = 0
    for i in range(len(text_items)):
        ti = text_items[i]
        bi = ti["bbox"]
        # Font size gate
        if ti["font_size"] < 11.0:
            errors.append({
                "code": "TINY_FONT_SIZE",
                "element": ti["id"],
                "text": ti["text"],
                "font_size": ti["font_size"],
                "message": f"Text '{ti['text']}' has unreadable font-size {ti['font_size']}px (< 11px minimum).",
            })
        if not ti["font_family"]:
            warnings.append({"code": "MISSING_FONT_FAMILY", "element": ti["id"], "message": f"Text '{ti['text']}' lacks explicit font-family."})
        # Canvas clipping gate
        if bi[0] < vx - 3.0 or bi[1] < vy - 3.0 or bi[2] > vx + vw + 3.0 or bi[3] > vy + vh + 3.0:
            errors.append({
                "code": "CANVAS_CLIPPING",
                "element": ti["id"],
                "text": ti["text"],
                "bbox": [round(v, 1) for v in bi],
                "viewBox": [vx, vy, vw, vh],
                "message": f"Text '{ti['text']}' clips outside SVG viewBox.",
            })
        # WCAG contrast gate against topmost covering filled shape
        fg_rgb = hex_to_rgb(ti["fill"]) or (20, 32, 43)
        bg_rgb = (255, 255, 255)
        for srect, srgb, _ in reversed(filled_shapes):
            if point_in_rect(ti["cx"], ti["cy"], srect):
                bg_rgb = srgb
                break
        ratio = wcag_contrast(fg_rgb, bg_rgb)
        min_ratio = 3.0 if (ti["font_size"] >= 18.0 or (ti["font_size"] >= 14.0 and ti["font_weight"] == "bold")) else 4.5
        if ratio < min_ratio:
            errors.append({
                "code": "LOW_WCAG_CONTRAST",
                "element": ti["id"],
                "text": ti["text"],
                "contrast_ratio": round(ratio, 2),
                "min_required": min_ratio,
                "message": f"Text '{ti['text']}' fails WCAG 2.1 AA contrast ({ratio:.2f}:1 < {min_ratio}:1).",
            })
        # Pairwise text-box overlap check
        for j in range(i + 1, len(text_items)):
            tj = text_items[j]
            bj = tj["bbox"]
            inter = rect_intersection_area(bi, bj)
            if inter > 12.0:
                overlaps += 1
                errors.append({
                    "code": "TEXT_OVERLAP",
                    "elements": [ti["id"], tj["id"]],
                    "texts": [ti["text"], tj["text"]],
                    "overlap_area_px2": round(inter, 1),
                    "message": f"Overlapping text labels: '{ti['text']}' and '{tj['text']}' (overlap={inter:.1f} px^2).",
                })

    if shape_clip_count > 0:
        errors.append({
            "code": "CANVAS_CLIPPING",
            "message": f"{shape_clip_count} geometric shape(s) extend outside the SVG viewBox.",
        })

    # 3. SBGN Interaction Marker & Dashed Speculation Semantics
    has_inhibition_edge = False
    has_dashed_edge = False
    for edge in svg_edges:
        etype = edge["type"].lower()
        pol = edge["polarity"].lower()
        ev = edge["evidence"].lower()
        me = edge["marker_end"]
        dash = edge["stroke_dasharray"].strip().lower()

        is_inhibit = pol in ("negative", "inhibition", "inhibit", "repression") or etype in (
            "inhibition", "repression", "degradation", "hypothesized_inhibition", "indirect_inhibition"
        )
        is_spec = ev in ("hypothesized", "speculative", "indirect", "putative") or etype.startswith(("hypothesized_", "indirect_"))

        if is_inhibit:
            has_inhibition_edge = True
            m = re.search(r"#([A-Za-z0-9_-]+)", me)
            mid = m.group(1) if m else ""
            m_kind = marker_defs.get(mid, "missing")
            if m_kind != "tbar":
                errors.append({
                    "code": "INHIBITION_WRONG_MARKER",
                    "edge_id": edge["id"],
                    "source": edge["source"],
                    "target": edge["target"],
                    "marker_end": me or "none",
                    "resolved_marker_kind": m_kind,
                    "message": f"Inhibition edge '{edge['id']}' ({edge['source']} -> {edge['target']}) MUST use a blunt T-bar marker, not '{me or 'none'}' ({m_kind}).",
                })
        if is_spec:
            has_dashed_edge = True
            if not dash or dash == "none":
                errors.append({
                    "code": "HYPOTHESIZED_NOT_DASHED",
                    "edge_id": edge["id"],
                    "source": edge["source"],
                    "target": edge["target"],
                    "evidence": ev,
                    "message": f"Hypothesized/indirect edge '{edge['id']}' ({edge['source']} -> {edge['target']}) MUST use a dashed stroke-dasharray, not solid.",
                })

    # 4. Receptor transmembrane placement check
    if "plasma_membrane" in comp_rects:
        mb = comp_rects["plasma_membrane"]
        for ent in svg_entities:
            if ent["kind"] in ("receptor", "ion_channel") and ent["compartment"] == "plasma_membrane" and ent["bbox"]:
                eb = ent["bbox"]
                # Verify receptor vertical interval intersects the membrane bilayer
                if eb[3] < mb[1] - 4.0 or eb[1] > mb[3] + 4.0:
                    errors.append({
                        "code": "RECEPTOR_COMPARTMENT_MISMATCH",
                        "entity_id": ent["id"],
                        "symbol": ent["symbol"],
                        "message": f"Transmembrane receptor '{ent['symbol']}' does not straddle the plasma membrane bilayer.",
                    })

    # 5. Legend completeness check
    if legend_elem is None:
        warnings.append({"code": "LEGEND_MISSING", "message": "No <g id='layer_legend'> found in SVG."})
    else:
        leg_xml = ET.tostring(legend_elem, encoding="unicode")
        if has_inhibition_edge and not re.search(r"tbar|inhibit", leg_xml, re.I):
            errors.append({"code": "LEGEND_INCOMPLETE", "message": "Canvas has inhibition T-bar edges but legend lacks a T-bar entry."})
        if has_dashed_edge and "stroke-dasharray" not in leg_xml:
            errors.append({"code": "LEGEND_INCOMPLETE", "message": "Canvas has dashed hypothesized/indirect edges but legend lacks a dashed edge entry."})

    metrics.update({
        "text_count": len(text_items),
        "text_overlaps": overlaps,
        "entity_count": len(svg_entities),
        "edge_count": len(svg_edges),
        "markers_defined": len(marker_defs),
        "has_legend": legend_elem is not None,
    })
    return {"errors": errors, "warnings": warnings, "metrics": metrics, "entities": svg_entities, "edges": svg_edges}


# ---------------------------------------------------------------------------
# Preview PNG & PDF Audit
# ---------------------------------------------------------------------------

def audit_previews(png_path: Optional[Path], pdf_path: Optional[Path]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    info: Dict[str, Any] = {}

    if png_path is not None:
        if not png_path.is_file():
            errors.append({"code": "MISSING_PNG_PREVIEW", "message": f"Rendered PNG preview missing: {png_path}"})
            info["png"] = {"exists": False}
        else:
            raw = png_path.read_bytes()
            ok = raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24
            w, h = struct.unpack(">II", raw[16:24]) if ok else (0, 0)
            info["png"] = {"exists": True, "valid_magic": ok, "width_px": w, "height_px": h, "size_bytes": len(raw)}
            if not ok:
                errors.append({"code": "INVALID_PNG_MAGIC", "message": f"PNG preview does not have valid PNG signature: {png_path}"})
            elif w < 300 or h < 200 or len(raw) < 3000:
                errors.append({"code": "DEGENERATE_PNG_PREVIEW", "message": f"PNG preview is too small/blank ({w}x{h}, {len(raw)} bytes)."})

    if pdf_path is not None:
        if not pdf_path.is_file():
            errors.append({"code": "MISSING_PDF_PREVIEW", "message": f"Rendered PDF preview missing: {pdf_path}"})
            info["pdf"] = {"exists": False}
        else:
            raw = pdf_path.read_bytes()
            ok = raw.startswith(b"%PDF-") and len(raw) >= 1000
            info["pdf"] = {"exists": True, "valid_magic": raw.startswith(b"%PDF-"), "size_bytes": len(raw)}
            if not ok:
                errors.append({"code": "INVALID_PDF_MAGIC", "message": f"PDF preview is invalid or empty: {pdf_path}"})

    return errors, info


# ---------------------------------------------------------------------------
# Biological Grounding & Quantitative Data Cross-Check
# ---------------------------------------------------------------------------

def audit_biological_grounding(
    svg_entities: List[Dict[str, Any]],
    svg_edges: List[Dict[str, Any]],
    provenance_path: Optional[Path],
    source_index_path: Optional[Path],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    stats: Dict[str, Any] = {}

    if not source_index_path or not source_index_path.is_file():
        warnings.append({"code": "NO_SOURCE_INDEX", "message": "pathway_source_index.json not provided; skipped source corpus grounding."})
        return errors, warnings, stats

    idx = json.loads(source_index_path.read_text(encoding="utf-8"))
    prov = json.loads(provenance_path.read_text(encoding="utf-8")) if (provenance_path and provenance_path.is_file()) else {}

    # Build source corpus & valid source file set
    valid_source_files: Set[str] = {Path(f["rel_path"]).name for f in idx.get("source_files", [])}
    valid_source_files.update(f["rel_path"] for f in idx.get("source_files", []))

    corpus_parts = [b.get("text", "") for b in idx.get("text_blocks", [])]
    for tbl in idx.get("quantitative_tables", []):
        for row in tbl.get("rows", []):
            corpus_parts.append(str(row.get("entity", "")))
            corpus_parts.extend(str(v) for v in row.get("values", {}).values())
    corpus_lower = " \n ".join(corpus_parts).lower()
    corpus_norm = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", corpus_lower)

    source_entity_norms: Set[str] = {normalize_token(e["symbol"]) for e in idx.get("entities", [])}

    def symbol_in_source(sym: str) -> bool:
        if not sym:
            return False
        s_low = sym.strip().lower()
        if s_low in corpus_lower:
            return True
        s_norm = normalize_token(sym)
        if s_norm in source_entity_norms:
            return True
        # Check multi-word or slash-delimited complexes (e.g. "TSC1/TSC2" or "Cell Proliferation")
        parts = [p.strip() for p in re.split(r"[/:\s()]+", s_low) if len(p.strip()) >= 2]
        if parts and all((p in corpus_lower or p in corpus_norm or normalize_token(p) in source_entity_norms) for p in parts):
            return True
        return False

    # Merge SVG entities + provenance entities
    ent_id_to_sym: Dict[str, str] = {}
    prov_ent_by_id = {e["id"]: e for e in prov.get("entities", [])}
    checked_entities = svg_entities if svg_entities else [
        {
            "id": e["id"], "symbol": e.get("label", e["id"]),
            "kind": e.get("kind", ""), "compartment": e.get("compartment", ""),
            "refs": e.get("source_refs", []),
        }
        for e in prov.get("entities", [])
    ]

    for ent in checked_entities:
        eid = ent["id"]
        sym = ent.get("symbol") or prov_ent_by_id.get(eid, {}).get("label", eid)
        ent_id_to_sym[eid] = sym
        refs = ent.get("refs") or prov_ent_by_id.get(eid, {}).get("source_refs", [])
        if not symbol_in_source(sym):
            errors.append({
                "code": "FABRICATED_ENTITY",
                "entity_id": eid,
                "symbol": sym,
                "message": f"Entity '{sym}' (id={eid}) does not appear in any /input/ source document or table.",
            })
        if not refs:
            warnings.append({
                "code": "ENTITY_MISSING_SOURCE_REF",
                "entity_id": eid,
                "symbol": sym,
                "message": f"Entity '{sym}' has empty source_refs locator list.",
            })
        else:
            for r in refs:
                fname = r.split(":")[0].strip()
                if valid_source_files and fname and fname not in valid_source_files and Path(fname).name not in valid_source_files:
                    errors.append({
                        "code": "UNGROUNDED_SOURCE_REF",
                        "entity_id": eid,
                        "source_ref": r,
                        "message": f"Source locator '{r}' for entity '{sym}' references a file not present in /input/.",
                    })

    # Interaction polarity & speculation grounding vs Script 1 extracted cues
    cues_by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for cue in idx.get("interaction_cues", []):
        k = (normalize_token(cue["source"]), normalize_token(cue["target"]))
        cues_by_pair.setdefault(k, []).append(cue)

    conflict_pairs: Set[Tuple[str, str]] = {
        (normalize_token(c["source"]), normalize_token(c["target"]))
        for c in idx.get("polarity_conflicts", [])
    }

    checked_edges = svg_edges if svg_edges else prov.get("interactions", [])
    for edge in checked_edges:
        src_sym = ent_id_to_sym.get(edge.get("source", ""), edge.get("source", ""))
        tgt_sym = ent_id_to_sym.get(edge.get("target", ""), edge.get("target", ""))
        pair_key = (normalize_token(src_sym), normalize_token(tgt_sym))
        matching_cues = cues_by_pair.get(pair_key, [])

        pol = edge.get("polarity", "").lower()
        ev = edge.get("evidence", "").lower()

        if matching_cues and pair_key not in conflict_pairs:
            src_pols = {c["inferred_polarity"] for c in matching_cues if c["inferred_polarity"] in ("positive", "negative")}
            if len(src_pols) == 1:
                expected_pol = next(iter(src_pols))
                if pol in ("positive", "negative") and pol != expected_pol:
                    errors.append({
                        "code": "POLARITY_FLIPPED_VS_SOURCE",
                        "edge_id": edge.get("id", ""),
                        "source": src_sym,
                        "target": tgt_sym,
                        "drawn_polarity": pol,
                        "source_polarity": expected_pol,
                        "source_locators": [c["locator"] for c in matching_cues[:3]],
                        "message": (
                            f"Edge '{edge.get('id', '')}' ({src_sym} -> {tgt_sym}) draws polarity '{pol}' "
                            f"but /input/ source explicitly states '{expected_pol}' ({matching_cues[0]['locator']})."
                        ),
                    })
            # Check speculative promotion to solid direct
            if all(c["evidence_strength"] == "hypothesized" for c in matching_cues):
                if ev == "direct":
                    errors.append({
                        "code": "SPECULATIVE_PROMOTED_TO_DIRECT",
                        "edge_id": edge.get("id", ""),
                        "source": src_sym,
                        "target": tgt_sym,
                        "source_locators": [c["locator"] for c in matching_cues[:3]],
                        "message": (
                            f"Edge '{edge.get('id', '')}' ({src_sym} -> {tgt_sym}) is speculative/hypothesized in source "
                            f"({matching_cues[0]['locator']}) but drawn as direct proven interaction."
                        ),
                    })

        # Validate edge source_refs point to real files
        refs = edge.get("refs") or edge.get("source_refs") or []
        for r in refs:
            fname = r.split(":")[0].strip()
            if valid_source_files and fname and fname not in valid_source_files and Path(fname).name not in valid_source_files:
                errors.append({
                    "code": "UNGROUNDED_SOURCE_REF",
                    "edge_id": edge.get("id", ""),
                    "source_ref": r,
                    "message": f"Edge '{edge.get('id', '')}' references non-existent input file '{r}'.",
                })

    # Quantitative data cross-check against /input/ CSV/TSV tables
    table_lookup: Dict[str, List[Dict[str, float]]] = {}
    for tbl in idx.get("quantitative_tables", []):
        for row in tbl.get("rows", []):
            ek = normalize_token(row.get("entity", ""))
            if ek:
                table_lookup.setdefault(ek, []).append({k.lower(): v for k, v in row.get("numeric", {}).items()})

    for pe in prov.get("entities", []):
        qdata = pe.get("data") or {}
        if not qdata:
            continue
        ek = normalize_token(pe.get("label", pe["id"]))
        src_rows = table_lookup.get(ek, [])
        for k, v in qdata.items():
            if not isinstance(v, (int, float)):
                continue
            kl = k.lower()
            matched = any(kl in r and abs(r[kl] - float(v)) <= 1e-2 for r in src_rows)
            if not matched:
                # Also accept if numeric value literally appears in paper text corpus
                val_str = f"{float(v):.2f}"
                val_str1 = f"{float(v):.1f}"
                if val_str not in corpus_lower and val_str1 not in corpus_lower and str(v) not in corpus_lower:
                    errors.append({
                        "code": "DATA_VALUE_MISMATCH",
                        "entity_id": pe["id"],
                        "field": k,
                        "plotted_value": v,
                        "message": f"Quantitative value {k}={v} on entity '{pe.get('label', pe['id'])}' not found in /input/ source tables or text.",
                    })

    stats["entities_checked"] = len(checked_entities)
    stats["edges_checked"] = len(checked_edges)
    return errors, warnings, stats


# ---------------------------------------------------------------------------
# Harbor result.json & output_contract Audit
# ---------------------------------------------------------------------------

def audit_harbor_contract(result_path: Optional[Path], case_json_path: Optional[Path]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if result_path is None:
        return errors, warnings

    if not result_path.is_file():
        errors.append({"code": "MISSING_RESULT_JSON", "message": f"Missing required Harbor result.json: {result_path}"})
        return errors, warnings

    try:
        res = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append({"code": "INVALID_RESULT_JSON", "message": f"result.json JSON parse error: {exc}"})
        return errors, warnings

    for core_key in ("case_id", "status", "sources", "uncertainty", "change_records"):
        if core_key not in res:
            errors.append({"code": "MISSING_CORE_RESULT_FIELD", "field": core_key, "message": f"result.json missing required field '{core_key}'."})

    if case_json_path and case_json_path.is_file():
        case_data = json.loads(case_json_path.read_text(encoding="utf-8"))
        expected_id = case_data.get("case_id")
        if expected_id is not None and res.get("case_id") != expected_id:
            errors.append({
                "code": "CASE_ID_MISMATCH",
                "expected": expected_id,
                "actual": res.get("case_id"),
                "message": f"result.json case_id '{res.get('case_id')}' does not match /input/case.json '{expected_id}'.",
            })

        contract = case_data.get("output_contract", {})
        req_keys: List[str] = []
        if isinstance(contract, dict):
            if isinstance(contract.get("required_fields"), list):
                req_keys.extend(str(k) for k in contract["required_fields"])
            elif isinstance(contract.get("fields"), list):
                req_keys.extend(str(k) for k in contract["fields"])
            else:
                req_keys.extend(str(k) for k in contract.keys() if k not in ("description", "notes", "format"))
        elif isinstance(contract, list):
            req_keys.extend(str(k) for k in contract)

        for rk in req_keys:
            if rk not in res or res[rk] is None:
                errors.append({
                    "code": "MISSING_CONTRACT_FIELD",
                    "field": rk,
                    "message": f"result.json missing output_contract required field '{rk}'.",
                })

    return errors, warnings


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Script 3: Independent visual-geometry, SBGN semantic, biological grounding, and Harbor contract verifier."
    )
    ap.add_argument("--svg", required=True, help="Editable SVG path to audit (e.g. /app/output/bio_pathway.svg)")
    ap.add_argument("--png", default="", help="Rendered 300-DPI PNG preview path (e.g. /app/output/bio_pathway.png)")
    ap.add_argument("--pdf", default="", help="Rendered vector PDF preview path (e.g. /app/output/bio_pathway.pdf)")
    ap.add_argument("--provenance", default="", help="Pathway provenance JSON path (e.g. /app/output/pathway_provenance.json)")
    ap.add_argument("--source-index", default="", help="Script 1 pathway_source_index.json path")
    ap.add_argument("--case-json", default="", help="/input/case.json path")
    ap.add_argument("--result-json", default="", help="/app/output/result.json path")
    ap.add_argument("--out-report", default="", help="Optional path to write full pathway_verify_report.json")
    ap.add_argument("--finalize-result", action="store_true", help="Write verification_summary and final status back into --result-json")
    args = ap.parse_args()

    svg_res = audit_svg(Path(args.svg))
    prev_errs, prev_info = audit_previews(
        Path(args.png) if args.png else None,
        Path(args.pdf) if args.pdf else None,
    )
    g_errs, g_warns, g_stats = audit_biological_grounding(
        svg_res["entities"],
        svg_res["edges"],
        Path(args.provenance) if args.provenance else None,
        Path(args.source_index) if args.source_index else None,
    )
    c_errs, c_warns = audit_harbor_contract(
        Path(args.result_json) if args.result_json else None,
        Path(args.case_json) if args.case_json else None,
    )

    all_errors = svg_res["errors"] + prev_errs + g_errs + c_errs
    all_warnings = svg_res["warnings"] + g_warns + c_warns
    passed = len(all_errors) == 0

    report = {
        "schema_version": "1.0.0",
        "verified_at": now_iso(),
        "passed": passed,
        "error_count": len(all_errors),
        "warning_count": len(all_warnings),
        "error_codes": sorted({e["code"] for e in all_errors}),
        "svg_metrics": svg_res["metrics"],
        "preview_checks": prev_info,
        "grounding_stats": g_stats,
        "errors": all_errors,
        "warnings": all_warnings,
    }

    if args.out_report:
        rp = Path(args.out_report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.finalize_result and args.result_json and Path(args.result_json).is_file():
        res_p = Path(args.result_json)
        res_obj = json.loads(res_p.read_text(encoding="utf-8"))
        res_obj["verification_summary"] = {
            "passed": passed,
            "error_count": len(all_errors),
            "warning_count": len(all_warnings),
            "error_codes": report["error_codes"],
            "verified_at": report["verified_at"],
            "report_path": args.out_report or None,
        }
        res_obj["status"] = "completed" if passed else "partial_needs_revision"
        res_p.write_text(json.dumps(res_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "passed": passed,
        "error_count": len(all_errors),
        "warning_count": len(all_warnings),
        "error_codes": report["error_codes"],
    }, ensure_ascii=False))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
