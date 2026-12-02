#!/usr/bin/env python3
"""Script 2: Dual-Mode Academic PPTX Compiler, Surgical OOXML Patch Engine & Preview Renderer.

Supports two core modes:
  1. Mode A (--mode generate):
     Compiles a grounded deck_spec.json into a clean 16:9 editable presentation.pptx
     (supporting --backend auto|python-pptx|stdlib-ooxml and optional --template inheritance),
     with native tables, aspect-preserved figures, grounded charts, speaker notes,
     and slide_evidence_map.json. Supports --scaffold to generate an initial deck_spec.json.
  2. Mode B (--mode edit):
     Applies declarative surgical operations (update_title, update_text, replace_table_cell,
     update_notes, fix_font_or_overflow, insert_figure, add_slide, delete_slide, reorder_slides)
     to an existing --base-pptx while preserving untouched slides byte-for-byte along with
     slide masters, layouts, themes, logos, and footers. Emits deck_diff.json and deck_diff.md.

Always renders real inspectable presentation.pdf and slide_previews/slide_NN.png via:
  soffice + (pdftoppm | pymupdf) -> matplotlib OOXML-XML direct renderer -> stdlib PNG fallback.
Supports --init-checkpoint /app/output/result.json for Stage-2 early checkpointing.
"""

from __future__ import annotations

import argparse
import copy
import io
import json
import math
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from xml.sax.saxutils import escape as xml_escape

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import deck_intake_inspector as inspector  # noqa: E402

EMU_PER_INCH = 914400

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}

# Register OOXML namespaces so ElementTree preserves clean standard prefixes on modified XML
for _prefix, _uri in [
    ("p", NS["p"]),
    ("a", NS["a"]),
    ("r", NS["r"]),
    ("c", NS["c"]),
    ("mc", "http://schemas.openxmlformats.org/markup-compatibility/2006"),
    ("p14", "http://schemas.microsoft.com/office/powerpoint/2010/main"),
    ("p15", "http://schemas.microsoft.com/office/powerpoint/2012/main"),
    ("a14", "http://schemas.microsoft.com/office/drawing/2010/main"),
    ("v", "urn:schemas-microsoft-com:vml"),
    ("o", "urn:schemas-microsoft-com:office:office"),
    ("cp", "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"),
    ("dc", "http://purl.org/dc/elements/1.1/"),
    ("dcterms", "http://purl.org/dc/terms/"),
    ("xsi", "http://www.w3.org/2001/XMLSchema-instance"),
]:
    ET.register_namespace(_prefix, _uri)

DEFAULT_THEME = {
    "font_family": "DejaVu Sans",
    "primary_hex": "#1B365D",
    "accent_hex": "#0077B6",
    "bg_hex": "#FFFFFF",
    "surface_hex": "#F4F7FA",
    "text_hex": "#1F2933",
    "muted_hex": "#52606D",
    "highlight_hex": "#E3F2FD",
    "border_hex": "#CBD5E1",
}


def in_to_emu(inches: float) -> int:
    return int(round(inches * EMU_PER_INCH))


def clean_hex(hex_str: Optional[str], fallback: str = "1F2933") -> str:
    if not hex_str:
        return fallback
    s = hex_str.strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{6}", s):
        return s
    return fallback


def pt_to_sz(pt: float) -> str:
    return str(int(round(pt * 100)))


def choose_body_font_pt(lines: List[str], box_w: float, box_h: float, start_pt: float = 17.0, min_pt: float = 14.0) -> float:
    text = "\n".join(lines)
    if not text.strip():
        return start_pt
    pt = start_pt
    while pt > min_pt:
        ratio = inspector.estimate_text_fill_ratio(
            text, {"left_in": 0.0, "top_in": 0.0, "width_in": box_w, "height_in": box_h}, pt
        )
        if ratio <= 1.05:
            return round(pt, 1)
        pt -= 1.0
    return round(min_pt, 1)


def aspect_fit_box(
    nat_w: Optional[int], nat_h: Optional[int], left: float, top: float, max_w: float, max_h: float
) -> Tuple[float, float, float, float]:
    if not nat_w or not nat_h or nat_w <= 0 or nat_h <= 0:
        return left, top, max_w, max_h
    nat_ar = nat_w / nat_h
    box_ar = max_w / max_h
    if nat_ar >= box_ar:
        w = max_w
        h = w / nat_ar
    else:
        h = max_h
        w = h * nat_ar
    x = left + (max_w - w) / 2.0
    y = top + (max_h - h) / 2.0
    return round(x, 4), round(y, 4), round(w, 4), round(h, 4)


def make_chart_png(chart_cfg: Dict[str, Any], out_path: str, theme: Dict[str, str]) -> Optional[str]:
    """Render a crisp, data-grounded publication chart PNG via matplotlib (returns path or None)."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None

    categories = [str(c) for c in chart_cfg.get("categories", [])]
    series_list = chart_cfg.get("series", [])
    if not categories or not series_list:
        return None

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    chart_type = chart_cfg.get("chart_type", "bar").lower()
    primary = "#" + clean_hex(theme.get("primary_hex"), "1B365D")
    accent = "#" + clean_hex(theme.get("accent_hex"), "0077B6")
    palette = [primary, accent, "#2A9D8F", "#E76F51", "#6D597A", "#E9C46A"]

    fig, ax = plt.subplots(figsize=(6.8, 4.4), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#FAFCFF")

    x_idx = list(range(len(categories)))
    n_ser = len(series_list)

    if chart_type == "line":
        for s_i, ser in enumerate(series_list):
            vals = [float(v) for v in ser.get("values", [])[: len(categories)]]
            col = palette[s_i % len(palette)]
            ax.plot(x_idx[: len(vals)], vals, marker="o", linewidth=2.4, markersize=6, label=str(ser.get("name", f"S{s_i+1}")), color=col)
            for xi, v in zip(x_idx[: len(vals)], vals):
                ax.annotate(f"{v:g}", (xi, v), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=9, fontweight="bold", color=col)
        ax.set_xticks(x_idx)
        ax.set_xticklabels(categories, fontsize=10)
    else:
        width = min(0.72 / max(n_ser, 1), 0.36)
        offsets = [(i - (n_ser - 1) / 2.0) * width for i in range(n_ser)]
        for s_i, ser in enumerate(series_list):
            vals = [float(v) for v in ser.get("values", [])[: len(categories)]]
            xs = [x + offsets[s_i] for x in x_idx[: len(vals)]]
            col = palette[s_i % len(palette)]
            bars = ax.bar(xs, vals, width=width * 0.92, label=str(ser.get("name", f"S{s_i+1}")), color=col, edgecolor="white", linewidth=0.8)
            for b, v in zip(bars, vals):
                ax.text(
                    b.get_x() + b.get_width() / 2.0,
                    b.get_height(),
                    f"{v:g}",
                    ha="center",
                    va="bottom",
                    fontsize=9,
                    fontweight="bold",
                    color="#1F2933",
                )
        ax.set_xticks(x_idx)
        ax.set_xticklabels(categories, fontsize=10)

    if chart_cfg.get("title"):
        ax.set_title(str(chart_cfg["title"]), fontsize=12, fontweight="bold", color=primary, pad=12)
    if chart_cfg.get("x_label"):
        ax.set_xlabel(str(chart_cfg["x_label"]), fontsize=10, color="#334E68")
    if chart_cfg.get("y_label"):
        ax.set_ylabel(str(chart_cfg["y_label"]), fontsize=10, color="#334E68")
    ax.grid(axis="y", linestyle="--", alpha=0.35, color="#94A3B8")
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if n_ser > 1:
        ax.legend(frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=9)
    # Give headroom for value labels
    ymin, ymax = ax.get_ylim()
    if ymax > 0:
        ax.set_ylim(ymin, ymax * 1.14)
    fig.tight_layout()
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path


# ---------------------------------------------------------------------------
# Pure-Stdlib OOXML XML Builders
# ---------------------------------------------------------------------------

def _ooxml_rect_shape(
    shape_id: int,
    name: str,
    left: float,
    top: float,
    width: float,
    height: float,
    fill_hex: Optional[str] = None,
    border_hex: Optional[str] = None,
    border_pt: float = 1.0,
    paragraphs_xml: str = "",
    v_anchor: str = "t",
    ph_xml: str = "",
) -> str:
    fill_part = (
        f'<a:solidFill><a:srgbClr val="{clean_hex(fill_hex)}"/></a:solidFill>'
        if fill_hex
        else "<a:noFill/>"
    )
    ln_part = (
        f'<a:ln w="{int(round(border_pt * 12700))}"><a:solidFill><a:srgbClr val="{clean_hex(border_hex)}"/></a:solidFill></a:ln>'
        if border_hex
        else "<a:ln><a:noFill/></a:ln>"
    )
    tx_body = (
        f'<p:txBody><a:bodyPr wrap="square" lIns="82000" tIns="50000" rIns="82000" bIns="50000" anchor="{v_anchor}">'
        f"<a:normAutofit/></a:bodyPr><a:lstStyle/>"
        f"{paragraphs_xml if paragraphs_xml else '<a:p><a:endParaRPr lang=\"en-US\"/></a:p>'}</p:txBody>"
    )
    return (
        f"<p:sp>"
        f"<p:nvSpPr>"
        f'<p:cNvPr id="{shape_id}" name="{xml_escape(name)}"/>'
        f'<p:cNvSpPr txBox="1"/>'
        f"<p:nvPr>{ph_xml}</p:nvPr>"
        f"</p:nvSpPr>"
        f"<p:spPr>"
        f'<a:xfrm><a:off x="{in_to_emu(left)}" y="{in_to_emu(top)}"/><a:ext cx="{in_to_emu(width)}" cy="{in_to_emu(height)}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        f"{fill_part}{ln_part}"
        f"</p:spPr>"
        f"{tx_body}"
        f"</p:sp>"
    )


def _ooxml_paragraph(
    text: str,
    font_pt: float,
    color_hex: str,
    font_family: str,
    bold: bool = False,
    italic: bool = False,
    align: str = "l",
    bullet: bool = False,
    space_after_pt: float = 6.0,
) -> str:
    b_attr = ' b="1"' if bold else ""
    i_attr = ' i="1"' if italic else ""
    spc_after = f'<a:spcAft><a:spcPts val="{int(round(space_after_pt * 100))}"/></a:spcAft>' if space_after_pt > 0 else ""
    if bullet:
        ppr = (
            f'<a:pPr algn="{align}" marL="240000" indent="-180000">'
            f"{spc_after}"
            f'<a:buFont typeface="{xml_escape(font_family)}"/>'
            f'<a:buChar char="•"/>'
            f"</a:pPr>"
        )
    else:
        ppr = f'<a:pPr algn="{align}">{spc_after}<a:buNone/></a:pPr>'

    rpr = (
        f'<a:rPr lang="en-US" sz="{pt_to_sz(font_pt)}"{b_attr}{i_attr} dirty="0">'
        f'<a:solidFill><a:srgbClr val="{clean_hex(color_hex)}"/></a:solidFill>'
        f'<a:latin typeface="{xml_escape(font_family)}"/>'
        f'<a:ea typeface="{xml_escape(font_family)}"/>'
        f"</a:rPr>"
    )
    return f"<a:p>{ppr}<a:r>{rpr}<a:t>{xml_escape(text)}</a:t></a:r></a:p>"


def _ooxml_table_shape(
    shape_id: int,
    name: str,
    left: float,
    top: float,
    width: float,
    height: float,
    headers: List[str],
    rows: List[List[str]],
    theme: Dict[str, str],
    highlight_row: Optional[int] = None,
) -> str:
    font_family = theme["font_family"]
    primary = clean_hex(theme["primary_hex"], "1B365D")
    surface = clean_hex(theme["surface_hex"], "F4F7FA")
    text_c = clean_hex(theme["text_hex"], "1F2933")
    hl_c = clean_hex(theme.get("highlight_hex"), "E3F2FD")
    border_c = clean_hex(theme.get("border_hex"), "CBD5E1")

    ncols = max(len(headers), max((len(r) for r in rows), default=1))
    all_rows: List[Tuple[bool, bool, List[str]]] = []
    if headers:
        all_rows.append((True, False, list(headers) + [""] * (ncols - len(headers))))
    for r_idx, r in enumerate(rows):
        padded = [str(c) for c in r] + [""] * (ncols - len(r))
        is_hl = highlight_row is not None and r_idx == highlight_row
        all_rows.append((False, is_hl, padded))

    nrows = max(len(all_rows), 1)
    col_w_emu = max(in_to_emu(width) // max(ncols, 1), 100000)
    row_h_emu = max(in_to_emu(height) // nrows, 180000)
    cell_font_pt = 14.0 if (ncols <= 5 and nrows <= 6) else 13.0

    grid_cols = "".join(f'<a:gridCol w="{col_w_emu}"/>' for _ in range(ncols))

    def cell_borders() -> str:
        ln = f'<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:srgbClr val="{border_c}"/></a:solidFill></a:ln>'
        return (
            ln.replace("<a:ln ", "<a:lnL ").replace("</a:ln>", "</a:lnL>")
            + ln.replace("<a:ln ", "<a:lnR ").replace("</a:ln>", "</a:lnR>")
            + ln.replace("<a:ln ", "<a:lnT ").replace("</a:ln>", "</a:lnT>")
            + ln.replace("<a:ln ", "<a:lnB ").replace("</a:ln>", "</a:lnB>")
        )

    tr_parts: List[str] = []
    for idx, (is_hdr, is_hl, vals) in enumerate(all_rows):
        if is_hdr:
            bg = primary
            fg = "FFFFFF"
            bold = True
        elif is_hl:
            bg = hl_c
            fg = primary
            bold = True
        else:
            bg = "FFFFFF" if (idx % 2 == 1) else surface
            fg = text_c
            bold = False
        tc_parts: List[str] = []
        for c_i, val in enumerate(vals):
            align = "l" if c_i == 0 else "ctr"
            p_xml = _ooxml_paragraph(val, cell_font_pt, fg, font_family, bold=bold, align=align, bullet=False, space_after_pt=0.0)
            tc_parts.append(
                f"<a:tc>"
                f'<a:txBody><a:bodyPr wrap="square" lIns="65000" tIns="45000" rIns="65000" bIns="45000" anchor="ctr"/>'
                f"<a:lstStyle/>{p_xml}</a:txBody>"
                f'<a:tcPr anchor="ctr">{cell_borders()}<a:solidFill><a:srgbClr val="{bg}"/></a:solidFill></a:tcPr>'
                f"</a:tc>"
            )
        tr_parts.append(f'<a:tr h="{row_h_emu}">{"".join(tc_parts)}</a:tr>')

    return (
        f"<p:graphicFrame>"
        f"<p:nvGraphicFramePr>"
        f'<p:cNvPr id="{shape_id}" name="{xml_escape(name)}"/>'
        f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr>'
        f"<p:nvPr/>"
        f"</p:nvGraphicFramePr>"
        f'<p:xfrm><a:off x="{in_to_emu(left)}" y="{in_to_emu(top)}"/><a:ext cx="{in_to_emu(width)}" cy="{in_to_emu(height)}"/></p:xfrm>'
        f"<a:graphic>"
        f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid_cols}</a:tblGrid>{"".join(tr_parts)}</a:tbl>'
        f"</a:graphicData>"
        f"</a:graphic>"
        f"</p:graphicFrame>"
    )


def _ooxml_pic_shape(shape_id: int, name: str, rel_id: str, left: float, top: float, width: float, height: float) -> str:
    return (
        f"<p:pic>"
        f"<p:nvPicPr>"
        f'<p:cNvPr id="{shape_id}" name="{xml_escape(name)}"/>'
        f'<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr>'
        f"<p:nvPr/>"
        f"</p:nvPicPr>"
        f"<p:blipFill>"
        f'<a:blip r:embed="{rel_id}"/>'
        f"<a:stretch><a:fillRect/></a:stretch>"
        f"</p:blipFill>"
        f"<p:spPr>"
        f'<a:xfrm><a:off x="{in_to_emu(left)}" y="{in_to_emu(top)}"/><a:ext cx="{in_to_emu(width)}" cy="{in_to_emu(height)}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        f"</p:spPr>"
        f"</p:pic>"
    )


def build_slide_ooxml_xml(
    slide_spec: Dict[str, Any],
    slide_num: int,
    total_slides: int,
    canvas_w: float,
    canvas_h: float,
    theme: Dict[str, str],
    footer_text: str,
    work_dir: str,
    media_collector: List[Tuple[str, bytes, str]],
    next_rel_id_start: int = 3,
    deck_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[str, List[Tuple[str, str, str]], str]:
    """Build a complete valid <p:sld> XML string, extra slide rels [(rid, type, target)], and notes text."""
    sx = canvas_w / 13.333
    sy = canvas_h / 7.5

    def X(v: float) -> float:
        return round(v * sx, 4)

    def Y(v: float) -> float:
        return round(v * sy, 4)

    font_family = theme["font_family"]
    primary = clean_hex(theme["primary_hex"], "1B365D")
    accent = clean_hex(theme["accent_hex"], "0077B6")
    bg_hex = clean_hex(theme["bg_hex"], "FFFFFF")
    surface = clean_hex(theme["surface_hex"], "F4F7FA")
    text_c = clean_hex(theme["text_hex"], "1F2933")
    muted = clean_hex(theme["muted_hex"], "52606D")
    border_c = clean_hex(theme.get("border_hex"), "CBD5E1")

    layout = slide_spec.get("layout", "bullets")
    title = str(slide_spec.get("title", "")).strip()
    subtitle = str(slide_spec.get("subtitle", "")).strip()
    bullets = [str(b).strip() for b in slide_spec.get("bullets", []) if str(b).strip()]
    callout = str(slide_spec.get("callout", "")).strip()
    ev_refs = slide_spec.get("evidence_refs", [])
    ev_short = ""
    if ev_refs:
        tags = []
        for er in ev_refs[:3]:
            sf = os.path.basename(str(er.get("source_file", "")))
            loc = str(er.get("locator", ""))
            if sf and loc:
                tags.append(f"{sf} ({loc})")
            elif sf or loc:
                tags.append(sf or loc)
        if tags:
            ev_short = "Source: " + "; ".join(tags)

    shapes_xml: List[str] = []
    extra_rels: List[Tuple[str, str, str]] = []
    next_id = 2
    next_rid = next_rel_id_start

    def alloc_id() -> int:
        nonlocal next_id
        cur = next_id
        next_id += 1
        return cur

    def add_media_file(img_path: str) -> Optional[Tuple[str, Optional[int], Optional[int]]]:
        nonlocal next_rid
        if not img_path or not os.path.isfile(img_path):
            return None
        with open(img_path, "rb") as f:
            raw = f.read()
        w_px, h_px, fmt = inspector.read_image_dimensions_bytes(raw)
        ext = os.path.splitext(img_path)[1].lower().lstrip(".")
        if ext not in ("png", "jpg", "jpeg", "gif", "bmp"):
            ext = "png" if fmt == "png" else "jpeg"
        media_name = f"image_s{slide_num}_{len(media_collector) + 1}.{ext}"
        media_part = f"ppt/media/{media_name}"
        media_collector.append((media_part, raw, ext))
        rid = f"rId{next_rid}"
        next_rid += 1
        extra_rels.append(
            (
                rid,
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                f"../media/{media_name}",
            )
        )
        return rid, w_px, h_px

    if layout == "title":
        # Decorative left stripe (empty text -> excluded from overlap checks)
        shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Accent Stripe", 0.0, 0.0, X(0.28), Y(7.5), fill_hex=primary))
        shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Accent Line", X(0.90), Y(3.40), X(3.20), Y(0.05), fill_hex=accent))

        title_pt = 32.0 if len(title) <= 65 else 26.0
        shapes_xml.append(
            _ooxml_rect_shape(
                alloc_id(),
                "Title",
                X(0.90),
                Y(1.45),
                X(11.60),
                Y(1.85),
                paragraphs_xml=_ooxml_paragraph(title, title_pt, primary, font_family, bold=True, space_after_pt=4.0),
                v_anchor="b",
            )
        )
        sub_txt = subtitle or (deck_meta.get("subtitle", "") if deck_meta else "")
        if sub_txt:
            shapes_xml.append(
                _ooxml_rect_shape(
                    alloc_id(),
                    "Subtitle",
                    X(0.90),
                    Y(3.62),
                    X(11.60),
                    Y(1.10),
                    paragraphs_xml=_ooxml_paragraph(sub_txt, 19.0, accent, font_family, bold=False, space_after_pt=4.0),
                )
            )
        meta_lines: List[str] = []
        if deck_meta and deck_meta.get("authors"):
            meta_lines.append(str(deck_meta["authors"]))
        if deck_meta and deck_meta.get("venue_or_date"):
            meta_lines.append(str(deck_meta["venue_or_date"]))
        if bullets:
            meta_lines.extend(bullets[:3])
        if meta_lines:
            p_meta = "".join(_ooxml_paragraph(ln, 15.0, muted, font_family, space_after_pt=6.0) for ln in meta_lines)
            shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Author Metadata", X(0.90), Y(4.92), X(11.60), Y(1.50), paragraphs_xml=p_meta))

    elif layout == "section_divider":
        shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Top Band", 0.0, 0.0, X(13.333), Y(0.18), fill_hex=primary))
        shapes_xml.append(
            _ooxml_rect_shape(
                alloc_id(),
                "Title",
                X(0.90),
                Y(2.30),
                X(11.50),
                Y(1.40),
                paragraphs_xml=_ooxml_paragraph(title, 30.0, primary, font_family, bold=True),
                v_anchor="b",
            )
        )
        if subtitle:
            shapes_xml.append(
                _ooxml_rect_shape(
                    alloc_id(),
                    "Subtitle",
                    X(0.90),
                    Y(3.90),
                    X(11.50),
                    Y(1.10),
                    paragraphs_xml=_ooxml_paragraph(subtitle, 18.0, muted, font_family),
                )
            )
    else:
        # Standard content slide chrome: top accent bar, assertion title, thin divider
        shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Top Bar", 0.0, 0.0, X(13.333), Y(0.06), fill_hex=primary))
        title_pt = 23.0 if len(title) <= 68 else (21.0 if len(title) <= 88 else 20.0)
        shapes_xml.append(
            _ooxml_rect_shape(
                alloc_id(),
                "Title",
                X(0.60),
                Y(0.24),
                X(12.13),
                Y(0.86),
                paragraphs_xml=_ooxml_paragraph(title, title_pt, primary, font_family, bold=True, space_after_pt=0.0),
                v_anchor="ctr",
            )
        )
        shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Header Divider", X(0.60), Y(1.16), X(12.13), Y(0.03), fill_hex=accent))

        if layout == "two_column":
            col_h = Y(4.15) if callout else Y(5.30)
            l_head = str(slide_spec.get("left_heading", "Key Aspect A")).strip()
            r_head = str(slide_spec.get("right_heading", "Key Aspect B")).strip()
            l_buls = [str(b).strip() for b in slide_spec.get("left_bullets", []) if str(b).strip()]
            r_buls = [str(b).strip() for b in slide_spec.get("right_bullets", []) if str(b).strip()]
            if not l_buls and not r_buls and bullets:
                mid = max(1, len(bullets) // 2)
                l_buls, r_buls = bullets[:mid], bullets[mid:]
            l_pt = choose_body_font_pt([l_head] + l_buls, X(5.80), col_h, start_pt=16.0, min_pt=14.0)
            r_pt = choose_body_font_pt([r_head] + r_buls, X(5.80), col_h, start_pt=16.0, min_pt=14.0)
            l_xml = _ooxml_paragraph(l_head, max(l_pt + 1.0, 16.0), primary, font_family, bold=True, space_after_pt=8.0) + "".join(
                _ooxml_paragraph(b, l_pt, text_c, font_family, bullet=True, space_after_pt=7.0) for b in l_buls
            )
            r_xml = _ooxml_paragraph(r_head, max(r_pt + 1.0, 16.0), primary, font_family, bold=True, space_after_pt=8.0) + "".join(
                _ooxml_paragraph(b, r_pt, text_c, font_family, bullet=True, space_after_pt=7.0) for b in r_buls
            )
            shapes_xml.append(
                _ooxml_rect_shape(alloc_id(), "Left Column", X(0.60), Y(1.36), X(5.85), col_h, fill_hex=surface, border_hex=border_c, paragraphs_xml=l_xml)
            )
            shapes_xml.append(
                _ooxml_rect_shape(alloc_id(), "Right Column", X(6.88), Y(1.36), X(5.85), col_h, fill_hex=surface, border_hex=border_c, paragraphs_xml=r_xml)
            )
            if callout:
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Callout",
                        X(0.60),
                        Y(5.70),
                        X(12.13),
                        Y(0.95),
                        fill_hex="EBF5FB",
                        border_hex=accent,
                        paragraphs_xml=_ooxml_paragraph(callout, 15.0, primary, font_family, bold=True, space_after_pt=0.0),
                        v_anchor="ctr",
                    )
                )

        elif layout == "table":
            tbl_cfg = slide_spec.get("table", {})
            caption = str(tbl_cfg.get("caption", "")).strip()
            headers = [str(h) for h in tbl_cfg.get("headers", [])]
            rows = [[str(c) for c in r] for r in tbl_cfg.get("rows", [])]
            hl_row = tbl_cfg.get("highlight_row")
            t_top = Y(1.38)
            if caption:
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Table Caption",
                        X(0.60),
                        Y(1.32),
                        X(12.13),
                        Y(0.46),
                        paragraphs_xml=_ooxml_paragraph(caption, 14.5, muted, font_family, bold=True, space_after_pt=0.0),
                    )
                )
                t_top = Y(1.86)
            has_bottom = bool(callout or bullets)
            t_h = Y(3.62) if has_bottom else Y(4.75)
            if headers or rows:
                shapes_xml.append(
                    _ooxml_table_shape(
                        alloc_id(),
                        "Data Table",
                        X(0.60),
                        t_top,
                        X(12.13),
                        t_h,
                        headers,
                        rows,
                        theme,
                        highlight_row=hl_row,
                    )
                )
            if callout or bullets:
                bottom_txt = callout if callout else "  |  ".join(bullets[:2])
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Table Takeaway",
                        X(0.60),
                        Y(5.68),
                        X(12.13),
                        Y(0.98),
                        fill_hex="EBF5FB",
                        border_hex=accent,
                        paragraphs_xml=_ooxml_paragraph(bottom_txt, 14.5, primary, font_family, bold=True, space_after_pt=0.0),
                        v_anchor="ctr",
                    )
                )

        elif layout in ("figure_and_bullets", "chart_and_bullets"):
            img_path = None
            caption = ""
            fallback_table_data = None

            if layout == "chart_and_bullets":
                chart_cfg = slide_spec.get("chart", {})
                caption = str(chart_cfg.get("title", "")).strip()
                if chart_cfg.get("source_ref"):
                    caption = f"{caption} ({chart_cfg['source_ref']})" if caption else f"Source: {chart_cfg['source_ref']}"
                chart_out = os.path.join(work_dir, "charts", f"{slide_spec.get('slide_id', f'slide_{slide_num}')}.png")
                img_path = make_chart_png(chart_cfg, chart_out, theme)
                if not img_path:
                    # Graceful zero-dep fallback: render native editable data table from exact chart series!
                    cats = [str(c) for c in chart_cfg.get("categories", [])]
                    sers = chart_cfg.get("series", [])
                    hdrs = [str(chart_cfg.get("x_label", "Category"))] + [str(s.get("name", "Value")) for s in sers]
                    trows = []
                    for ci, cat in enumerate(cats):
                        row = [cat] + [str(s.get("values", [])[ci]) if ci < len(s.get("values", [])) else "[NOT_REPORTED]" for s in sers]
                        trows.append(row)
                    fallback_table_data = (hdrs, trows)
            else:
                fig_cfg = slide_spec.get("figure", {})
                img_path = fig_cfg.get("image_path")
                caption = str(fig_cfg.get("caption", "")).strip()

            media_added = add_media_file(img_path) if img_path else None
            if media_added:
                rid, nat_w, nat_h = media_added
                px, py, pw, ph = aspect_fit_box(nat_w, nat_h, X(0.60), Y(1.38), X(6.65), Y(4.55))
                shapes_xml.append(_ooxml_pic_shape(alloc_id(), "Figure", rid, px, py, pw, ph))
            elif fallback_table_data:
                shapes_xml.append(
                    _ooxml_table_shape(alloc_id(), "Chart Data Table", X(0.60), Y(1.42), X(6.65), Y(4.45), fallback_table_data[0], fallback_table_data[1], theme)
                )
            else:
                # Honest missing-figure notice box (not a fake curve!)
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Missing Figure Notice",
                        X(0.60),
                        Y(1.42),
                        X(6.65),
                        Y(4.45),
                        fill_hex=surface,
                        border_hex=border_c,
                        paragraphs_xml=_ooxml_paragraph(
                            "[NOT_REPORTED] Source figure image unavailable in /input/.", 15.0, muted, font_family, italic=True, align="ctr"
                        ),
                        v_anchor="ctr",
                    )
                )

            if caption:
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Figure Caption",
                        X(0.60),
                        Y(6.05),
                        X(6.65),
                        Y(0.62),
                        paragraphs_xml=_ooxml_paragraph(caption, 14.0, muted, font_family, italic=True, align="ctr", space_after_pt=0.0),
                        v_anchor="ctr",
                    )
                )

            b_lines = bullets or ([callout] if callout else [])
            b_pt = choose_body_font_pt(b_lines, X(5.18), Y(5.25), start_pt=16.0, min_pt=14.0)
            b_xml = "".join(_ooxml_paragraph(b, b_pt, text_c, font_family, bullet=True, space_after_pt=9.0) for b in b_lines)
            if callout and bullets:
                b_xml += _ooxml_paragraph(callout, max(b_pt, 14.0), primary, font_family, bold=True, bullet=False, space_after_pt=4.0)
            shapes_xml.append(
                _ooxml_rect_shape(alloc_id(), "Key Takeaways", X(7.55), Y(1.38), X(5.18), Y(5.28), fill_hex=surface, border_hex=border_c, paragraphs_xml=b_xml)
            )

        else:
            # Default bullets / conclusion layout
            box_h = Y(4.10) if callout else Y(5.22)
            b_pt = choose_body_font_pt(bullets, X(12.13), box_h, start_pt=18.0, min_pt=14.0)
            b_xml = "".join(_ooxml_paragraph(b, b_pt, text_c, font_family, bullet=True, space_after_pt=10.0) for b in bullets)
            shapes_xml.append(_ooxml_rect_shape(alloc_id(), "Body", X(0.60), Y(1.40), X(12.13), box_h, paragraphs_xml=b_xml))
            if callout:
                shapes_xml.append(
                    _ooxml_rect_shape(
                        alloc_id(),
                        "Callout",
                        X(0.60),
                        Y(5.68),
                        X(12.13),
                        Y(0.98),
                        fill_hex="EBF5FB",
                        border_hex=accent,
                        paragraphs_xml=_ooxml_paragraph(callout, 15.0, primary, font_family, bold=True, space_after_pt=0.0),
                        v_anchor="ctr",
                    )
                )

    # Footer band (y >= 0.86 * canvas_h -> strictly footer band)
    ftr_parts = [p for p in (footer_text, ev_short) if p]
    ftr_joined = "  |  ".join(ftr_parts)
    if ftr_joined:
        shapes_xml.append(
            _ooxml_rect_shape(
                alloc_id(),
                "Footer",
                X(0.60),
                Y(6.92),
                X(10.60),
                Y(0.38),
                paragraphs_xml=_ooxml_paragraph(ftr_joined[:125], 10.5, muted, font_family, space_after_pt=0.0),
                ph_xml='<p:ph type="ftr" sz="quarter" idx="11"/>',
            )
        )
    shapes_xml.append(
        _ooxml_rect_shape(
            alloc_id(),
            "Slide Number",
            X(11.45),
            Y(6.92),
            X(1.28),
            Y(0.38),
            paragraphs_xml=_ooxml_paragraph(f"{slide_num} / {total_slides}", 10.5, muted, font_family, align="r", space_after_pt=0.0),
            ph_xml='<p:ph type="sldNum" sz="quarter" idx="12"/>',
        )
    )

    sld_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sld xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        "<p:cSld>"
        f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg_hex}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        "<p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f'{"".join(shapes_xml)}'
        "</p:spTree>"
        "</p:cSld>"
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        "</p:sld>"
    )

    notes_txt = str(slide_spec.get("speaker_notes", "")).strip()
    if not notes_txt:
        notes_txt = f"Present key claim: {title}."
    if ev_short and ev_short not in notes_txt:
        notes_txt = f"{notes_txt}\n[{ev_short}]"
    return sld_xml, extra_rels, notes_txt


def build_notes_slide_xml(notes_text: str) -> str:
    paras = "".join(
        f'<a:p><a:r><a:rPr lang="en-US" dirty="0"/><a:t>{xml_escape(ln)}</a:t></a:r></a:p>'
        for ln in (notes_text.splitlines() or [""])
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:notes xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
        "<p:spPr/>"
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody>"
        "</p:sp>"
        "</p:spTree></p:cSld>"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>"
        "</p:notes>"
    )


def _static_ooxml_scaffold_parts(theme: Dict[str, str], deck_title: str, slide_count: int) -> Dict[str, str]:
    """Minimal, fully PowerPoint/LibreOffice compliant OOXML support XML parts."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ff = xml_escape(theme["font_family"])
    pri = clean_hex(theme["primary_hex"], "1B365D")
    acc = clean_hex(theme["accent_hex"], "0077B6")
    txt = clean_hex(theme["text_hex"], "1F2933")
    bg = clean_hex(theme["bg_hex"], "FFFFFF")
    surf = clean_hex(theme["surface_hex"], "F4F7FA")

    rels_root = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS["pr"]}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        "</Relationships>"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{xml_escape(deck_title)}</dc:title>"
        "<dc:creator>Academic PPT Generate and Edit Skill</dc:creator>"
        f'<dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>'
        f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:modified>'
        "</cp:coreProperties>"
    )
    app_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        "<Application>Academic PPT Skill (OOXML)</Application>"
        f"<Slides>{slide_count}</Slides>"
        "</Properties>"
    )
    theme_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<a:theme xmlns:a="{NS["a"]}" name="AcademicTheme">'
        "<a:themeElements>"
        '<a:clrScheme name="AcademicPalette">'
        f'<a:dk1><a:srgbClr val="{txt}"/></a:dk1>'
        f'<a:lt1><a:srgbClr val="{bg}"/></a:lt1>'
        f'<a:dk2><a:srgbClr val="{pri}"/></a:dk2>'
        f'<a:lt2><a:srgbClr val="{surf}"/></a:lt2>'
        f'<a:accent1><a:srgbClr val="{acc}"/></a:accent1>'
        '<a:accent2><a:srgbClr val="2A9D8F"/></a:accent2>'
        '<a:accent3><a:srgbClr val="E76F51"/></a:accent3>'
        '<a:accent4><a:srgbClr val="6D597A"/></a:accent4>'
        '<a:accent5><a:srgbClr val="457B9D"/></a:accent5>'
        '<a:accent6><a:srgbClr val="E9C46A"/></a:accent6>'
        f'<a:hlink><a:srgbClr val="{acc}"/></a:hlink>'
        '<a:folHlink><a:srgbClr val="6D597A"/></a:folHlink>'
        "</a:clrScheme>"
        '<a:fontScheme name="AcademicFonts">'
        f'<a:majorFont><a:latin typeface="{ff}"/><a:ea typeface="{ff}"/><a:cs typeface="{ff}"/></a:majorFont>'
        f'<a:minorFont><a:latin typeface="{ff}"/><a:ea typeface="{ff}"/><a:cs typeface="{ff}"/></a:minorFont>'
        "</a:fontScheme>"
        '<a:fmtScheme name="AcademicFmt">'
        '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="28575"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        "<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle>"
        "<a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>"
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
        "</a:fmtScheme>"
        "</a:themeElements>"
        "<a:objectDefaults/><a:extraClrSchemeLst/>"
        "</a:theme>"
    )
    slide_master_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldMaster xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        "<p:cSld>"
        f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        "<p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "</p:spTree></p:cSld>"
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/><p:sldLayoutId id="2147483650" r:id="rId2"/></p:sldLayoutIdLst>'
        '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles>'
        "</p:sldMaster>"
    )
    slide_master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS["pr"]}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )
    layout1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldLayout xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}" type="title" preserve="1">'
        '<p:cSld name="Title Slide"><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )
    layout2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldLayout xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}" type="blank" preserve="1">'
        '<p:cSld name="Academic Content"><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )
    layout_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS["pr"]}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        "</Relationships>"
    )
    notes_master_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:notesMaster xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        "</p:spTree></p:cSld>"
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        "<p:notesStyle/>"
        "</p:notesMaster>"
    )
    notes_master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS["pr"]}">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )
    pres_props = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:presentationPr xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}"/>'
    )
    view_props = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:viewPr xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        '<p:normalViewPr><p:restoredLeft sz="15620"/><p:restoredTop sz="94660"/></p:normalViewPr>'
        '<p:slideViewPr><p:cSldViewPr><p:cViewPr varScale="1"><p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale>'
        '<p:origin x="0" y="0"/></p:cViewPr><p:guideLst/></p:cSldViewPr></p:slideViewPr>'
        "</p:viewPr>"
    )
    table_styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<a:tblStyleLst xmlns:a="{NS["a"]}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'
    )

    return {
        "_rels/.rels": rels_root,
        "docProps/core.xml": core_xml,
        "docProps/app.xml": app_xml,
        "ppt/theme/theme1.xml": theme_xml,
        "ppt/slideMasters/slideMaster1.xml": slide_master_xml,
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": slide_master_rels,
        "ppt/slideLayouts/slideLayout1.xml": layout1_xml,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": layout_rels,
        "ppt/slideLayouts/slideLayout2.xml": layout2_xml,
        "ppt/slideLayouts/_rels/slideLayout2.xml.rels": layout_rels,
        "ppt/notesMasters/notesMaster1.xml": notes_master_xml,
        "ppt/notesMasters/_rels/notesMaster1.xml.rels": notes_master_rels,
        "ppt/presProps.xml": pres_props,
        "ppt/viewProps.xml": view_props,
        "ppt/tableStyles.xml": table_styles,
    }


def generate_pptx_stdlib(
    spec: Dict[str, Any],
    out_pptx: str,
    work_dir: str,
    template_pptx: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a standards-compliant editable .pptx using pure Python stdlib OOXML ZIP+XML."""
    theme = dict(DEFAULT_THEME)
    if isinstance(spec.get("theme"), dict):
        theme.update({k: v for k, v in spec["theme"].items() if v})

    canvas = spec.get("canvas_inches", {})
    canvas_w = float(canvas.get("width", 13.333))
    canvas_h = float(canvas.get("height", 7.5))

    template_used = None
    tpl_entries: Dict[str, bytes] = {}
    tpl_layout_for_title = "../slideLayouts/slideLayout1.xml"
    tpl_layout_for_body = "../slideLayouts/slideLayout2.xml"

    tpl_path = template_pptx or spec.get("template_pptx")
    if tpl_path and os.path.isfile(tpl_path):
        try:
            tinfo = inspector.inspect_pptx_file(tpl_path, inspector.DEFAULT_THRESHOLDS, [])
            if tinfo.get("valid_ooxml"):
                template_used = tpl_path
                canvas_w = float(tinfo["canvas_inches"]["width"])
                canvas_h = float(tinfo["canvas_inches"]["height"])
                t_colors = tinfo.get("theme", {}).get("colors", {})
                if t_colors.get("dk2"):
                    theme["primary_hex"] = t_colors["dk2"]
                if t_colors.get("accent1"):
                    theme["accent_hex"] = t_colors["accent1"]
                if tinfo.get("theme", {}).get("minor_font"):
                    theme["font_family"] = tinfo["theme"]["minor_font"]
                with zipfile.ZipFile(tpl_path, "r") as zt:
                    for name in zt.namelist():
                        if not name.startswith(("ppt/slides/", "ppt/notesSlides/")):
                            tpl_entries[name] = zt.read(name)
                layouts = [l["part_path"] for l in tinfo.get("slide_layouts", [])]
                if layouts:
                    tpl_layout_for_title = "../" + layouts[0].replace("ppt/", "", 1)
                    tpl_layout_for_body = "../" + (layouts[1] if len(layouts) > 1 else layouts[0]).replace("ppt/", "", 1)
        except Exception:
            template_used = None

    slides_spec = spec.get("slides", [])
    total_slides = len(slides_spec)
    footer_text = str(spec.get("footer_text", spec.get("deck_title", ""))).strip()
    deck_meta = {
        "deck_title": spec.get("deck_title", ""),
        "subtitle": spec.get("subtitle", ""),
        "authors": spec.get("authors", ""),
        "venue_or_date": spec.get("venue_or_date", ""),
    }

    parts: Dict[str, bytes] = {}
    if template_used and tpl_entries:
        parts.update(tpl_entries)
        # Ensure notesMaster exists
        scaffold = _static_ooxml_scaffold_parts(theme, spec.get("deck_title", "Academic Presentation"), total_slides)
        for req_k in (
            "ppt/notesMasters/notesMaster1.xml",
            "ppt/notesMasters/_rels/notesMaster1.xml.rels",
            "ppt/presProps.xml",
            "ppt/viewProps.xml",
            "ppt/tableStyles.xml",
            "docProps/core.xml",
            "docProps/app.xml",
        ):
            if req_k not in parts:
                parts[req_k] = scaffold[req_k].encode("utf-8")
    else:
        scaffold = _static_ooxml_scaffold_parts(theme, spec.get("deck_title", "Academic Presentation"), total_slides)
        for k, v in scaffold.items():
            parts[k] = v.encode("utf-8")

    media_collector: List[Tuple[str, bytes, str]] = []
    media_exts: Set[str] = set()
    pres_sld_ids: List[str] = []
    pres_rels_entries: List[str] = [
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="notesMasters/notesMaster1.xml"/>',
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>',
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>',
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>',
    ]
    ct_overrides: List[str] = [
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
        '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
        '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
        '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>',
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
        '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
    ]

    # Add overrides for all slideMasters, slideLayouts, themes present in parts
    for p_name in sorted(parts.keys()):
        if p_name.startswith("ppt/slideMasters/") and p_name.endswith(".xml"):
            ct_overrides.append(
                f'<Override PartName="/{p_name}" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
            )
        elif p_name.startswith("ppt/slideLayouts/") and p_name.endswith(".xml"):
            ct_overrides.append(
                f'<Override PartName="/{p_name}" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
            )
        elif p_name.startswith("ppt/theme/") and p_name.endswith(".xml"):
            ct_overrides.append(
                f'<Override PartName="/{p_name}" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
            )

    for idx, sl in enumerate(slides_spec, start=1):
        sld_xml, extra_rels, notes_txt = build_slide_ooxml_xml(
            sl,
            idx,
            total_slides,
            canvas_w,
            canvas_h,
            theme,
            footer_text,
            work_dir,
            media_collector,
            next_rel_id_start=3,
            deck_meta=deck_meta,
        )
        parts[f"ppt/slides/slide{idx}.xml"] = sld_xml.encode("utf-8")
        parts[f"ppt/notesSlides/notesSlide{idx}.xml"] = build_notes_slide_xml(notes_txt).encode("utf-8")

        layout_tgt = tpl_layout_for_title if sl.get("layout") == "title" else tpl_layout_for_body
        s_rels_items = [
            f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="{layout_tgt}"/>',
            f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{idx}.xml"/>',
        ]
        for rid, rtype, tgt in extra_rels:
            s_rels_items.append(f'<Relationship Id="{rid}" Type="{rtype}" Target="{tgt}"/>')
        parts[f"ppt/slides/_rels/slide{idx}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{NS["pr"]}">{"".join(s_rels_items)}</Relationships>'
        ).encode("utf-8")

        parts[f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{NS["pr"]}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
            f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{idx}.xml"/>'
            "</Relationships>"
        ).encode("utf-8")

        p_rid = f"rId{5 + idx}"
        pres_sld_ids.append(f'<p:sldId id="{255 + idx}" r:id="{p_rid}"/>')
        pres_rels_entries.append(
            f'<Relationship Id="{p_rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>'
        )
        ct_overrides.append(
            f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )
        ct_overrides.append(
            f'<Override PartName="/ppt/notesSlides/notesSlide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
        )

    for mpart, mbytes, mext in media_collector:
        parts[mpart] = mbytes
        media_exts.add(mext.lower())

    # If template had existing media, keep their extensions registered
    for p_name in parts.keys():
        if p_name.startswith("ppt/media/"):
            e = os.path.splitext(p_name)[1].lower().lstrip(".")
            if e:
                media_exts.add(e)

    parts["ppt/presentation.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:presentation xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}" xmlns:p="{NS["p"]}">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
        f"<p:sldIdLst>{''.join(pres_sld_ids)}</p:sldIdLst>"
        f'<p:sldSz cx="{in_to_emu(canvas_w)}" cy="{in_to_emu(canvas_h)}"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "<p:defaultTextStyle/>"
        "</p:presentation>"
    ).encode("utf-8")

    parts["ppt/_rels/presentation.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{NS["pr"]}">{"".join(pres_rels_entries)}</Relationships>'
    ).encode("utf-8")

    ext_mime = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "bmp": "image/bmp",
        "emf": "image/x-emf",
        "wmf": "image/x-wmf",
    }
    ct_defaults = [
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
    ]
    for ext in sorted(media_exts):
        ct_defaults.append(f'<Default Extension="{ext}" ContentType="{ext_mime.get(ext, "application/octet-stream")}"/>')

    parts["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Types xmlns="{NS["ct"]}">{"".join(ct_defaults)}{"".join(ct_overrides)}</Types>'
    ).encode("utf-8")

    os.makedirs(os.path.dirname(os.path.abspath(out_pptx)), exist_ok=True)
    with zipfile.ZipFile(out_pptx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k in sorted(parts.keys()):
            zf.writestr(k, parts[k])

    return {
        "backend_used": "stdlib-ooxml",
        "template_inherited": template_used,
        "slide_count": total_slides,
        "canvas_inches": {"width": canvas_w, "height": canvas_h},
        "output_pptx": out_pptx,
        "output_sha256": inspector.sha256_file(out_pptx),
    }


def generate_pptx_python_pptx(
    spec: Dict[str, Any],
    out_pptx: str,
    work_dir: str,
    template_pptx: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate editable .pptx via python-pptx when installed (native editable charts & tables)."""
    from pptx import Presentation  # type: ignore
    from pptx.chart.data import CategoryChartData  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.chart import XL_CHART_TYPE  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE  # type: ignore
    from pptx.enum.text import PP_ALIGN  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore

    theme = dict(DEFAULT_THEME)
    if isinstance(spec.get("theme"), dict):
        theme.update({k: v for k, v in spec["theme"].items() if v})

    def rgb(h: str) -> RGBColor:
        c = clean_hex(h)
        return RGBColor(int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))

    tpl_path = template_pptx or spec.get("template_pptx")
    template_used = None
    if tpl_path and os.path.isfile(tpl_path):
        prs = Presentation(tpl_path)
        template_used = tpl_path
        # Clear any placeholder slides in template while keeping masters/layouts/themes
        while len(prs.slides) > 0:
            rId = prs.slides._sldIdLst[0].rId
            prs.part.drop_rel(rId)
            del prs.slides._sldIdLst[0]
    else:
        prs = Presentation()
        canvas = spec.get("canvas_inches", {})
        prs.slide_width = Inches(float(canvas.get("width", 13.333)))
        prs.slide_height = Inches(float(canvas.get("height", 7.5)))

    canvas_w = prs.slide_width / EMU_PER_INCH
    canvas_h = prs.slide_height / EMU_PER_INCH
    sx, sy = canvas_w / 13.333, canvas_h / 7.5

    blank_layout = prs.slide_layouts[-1]
    for lo in prs.slide_layouts:
        if "blank" in (lo.name or "").lower():
            blank_layout = lo
            break

    slides_spec = spec.get("slides", [])
    total = len(slides_spec)
    footer_text = str(spec.get("footer_text", spec.get("deck_title", ""))).strip()
    ff = theme["font_family"]

    for idx, sl in enumerate(slides_spec, start=1):
        slide = prs.slides.add_slide(blank_layout)
        layout = sl.get("layout", "bullets")
        title = str(sl.get("title", "")).strip()
        subtitle = str(sl.get("subtitle", "")).strip()
        bullets = [str(b).strip() for b in sl.get("bullets", []) if str(b).strip()]
        callout = str(sl.get("callout", "")).strip()

        def add_box(l: float, t: float, w: float, h: float, fill: Optional[str] = None, border: Optional[str] = None):
            sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(l * sx), Inches(t * sy), Inches(w * sx), Inches(h * sy))
            if fill:
                sh.fill.solid()
                sh.fill.fore_color.rgb = rgb(fill)
            else:
                sh.fill.background()
            if border:
                sh.line.color.rgb = rgb(border)
                sh.line.width = Pt(1)
            else:
                sh.line.fill.background()
            sh.text_frame.word_wrap = True
            return sh

        if layout == "title":
            add_box(0.0, 0.0, 0.28, 7.5, fill=theme["primary_hex"])
            tb = slide.shapes.add_textbox(Inches(0.90 * sx), Inches(1.45 * sy), Inches(11.60 * sx), Inches(1.85 * sy))
            tb.text_frame.word_wrap = True
            p = tb.text_frame.paragraphs[0]
            p.text = title
            p.font.name = ff
            p.font.size = Pt(32 if len(title) <= 65 else 26)
            p.font.bold = True
            p.font.color.rgb = rgb(theme["primary_hex"])
            sub_txt = subtitle or str(spec.get("subtitle", ""))
            if sub_txt:
                sb = slide.shapes.add_textbox(Inches(0.90 * sx), Inches(3.62 * sy), Inches(11.60 * sx), Inches(1.10 * sy))
                sb.text_frame.word_wrap = True
                sp = sb.text_frame.paragraphs[0]
                sp.text = sub_txt
                sp.font.name = ff
                sp.font.size = Pt(19)
                sp.font.color.rgb = rgb(theme["accent_hex"])
            meta_lines = [x for x in (spec.get("authors"), spec.get("venue_or_date")) if x]
            if meta_lines:
                mb = slide.shapes.add_textbox(Inches(0.90 * sx), Inches(4.92 * sy), Inches(11.60 * sx), Inches(1.40 * sy))
                mb.text_frame.word_wrap = True
                for mi, ln in enumerate(meta_lines):
                    mp = mb.text_frame.paragraphs[0] if mi == 0 else mb.text_frame.add_paragraph()
                    mp.text = str(ln)
                    mp.font.name = ff
                    mp.font.size = Pt(15)
                    mp.font.color.rgb = rgb(theme["muted_hex"])
        else:
            add_box(0.0, 0.0, 13.333, 0.06, fill=theme["primary_hex"])
            tb = slide.shapes.add_textbox(Inches(0.60 * sx), Inches(0.24 * sy), Inches(12.13 * sx), Inches(0.86 * sy))
            tb.text_frame.word_wrap = True
            tp = tb.text_frame.paragraphs[0]
            tp.text = title
            tp.font.name = ff
            tp.font.size = Pt(23 if len(title) <= 68 else 20)
            tp.font.bold = True
            tp.font.color.rgb = rgb(theme["primary_hex"])
            add_box(0.60, 1.16, 12.13, 0.03, fill=theme["accent_hex"])

            if layout == "table":
                tbl_cfg = sl.get("table", {})
                hdrs = [str(h) for h in tbl_cfg.get("headers", [])]
                rows = [[str(c) for c in r] for r in tbl_cfg.get("rows", [])]
                all_r = ([hdrs] if hdrs else []) + rows
                if all_r:
                    ncols = max(len(r) for r in all_r)
                    t_shape = slide.shapes.add_table(len(all_r), ncols, Inches(0.60 * sx), Inches(1.85 * sy), Inches(12.13 * sx), Inches(3.65 * sy))
                    tbl = t_shape.table
                    for ri, rvals in enumerate(all_r):
                        for ci in range(ncols):
                            cell = tbl.cell(ri, ci)
                            cell.text = rvals[ci] if ci < len(rvals) else ""
                            p0 = cell.text_frame.paragraphs[0]
                            p0.font.name = ff
                            p0.font.size = Pt(14 if ncols <= 5 else 13)
                            if ri == 0:
                                cell.fill.solid()
                                cell.fill.fore_color.rgb = rgb(theme["primary_hex"])
                                p0.font.bold = True
                                p0.font.color.rgb = rgb("FFFFFF")
                            else:
                                p0.font.color.rgb = rgb(theme["text_hex"])
            elif layout == "chart_and_bullets":
                chart_cfg = sl.get("chart", {})
                cats = [str(c) for c in chart_cfg.get("categories", [])]
                sers = chart_cfg.get("series", [])
                if cats and sers:
                    cdata = CategoryChartData()
                    cdata.categories = cats
                    for ser in sers:
                        cdata.add_series(str(ser.get("name", "Series")), [float(v) for v in ser.get("values", [])[: len(cats)]])
                    ctype = XL_CHART_TYPE.LINE_MARKERS if chart_cfg.get("chart_type") == "line" else XL_CHART_TYPE.COLUMN_CLUSTERED
                    slide.shapes.add_chart(ctype, Inches(0.60 * sx), Inches(1.40 * sy), Inches(6.65 * sx), Inches(4.60 * sy), cdata)
                bb = add_box(7.55, 1.38, 5.18, 5.28, fill=theme["surface_hex"], border=theme["border_hex"])
                b_pt = choose_body_font_pt(bullets, 5.18 * sx, 5.28 * sy, 16.0, 14.0)
                for bi, btxt in enumerate(bullets):
                    bp = bb.text_frame.paragraphs[0] if bi == 0 else bb.text_frame.add_paragraph()
                    bp.text = f"• {btxt}"
                    bp.font.name = ff
                    bp.font.size = Pt(b_pt)
                    bp.font.color.rgb = rgb(theme["text_hex"])
            elif layout == "figure_and_bullets":
                fig_cfg = sl.get("figure", {})
                ipath = fig_cfg.get("image_path")
                if ipath and os.path.isfile(ipath):
                    nw, nh, _ = inspector.read_image_dimensions_file(ipath)
                    px, py, pw, ph = aspect_fit_box(nw, nh, 0.60 * sx, 1.38 * sy, 6.65 * sx, 4.55 * sy)
                    slide.shapes.add_picture(ipath, Inches(px), Inches(py), Inches(pw), Inches(ph))
                bb = add_box(7.55, 1.38, 5.18, 5.28, fill=theme["surface_hex"], border=theme["border_hex"])
                b_pt = choose_body_font_pt(bullets, 5.18 * sx, 5.28 * sy, 16.0, 14.0)
                for bi, btxt in enumerate(bullets):
                    bp = bb.text_frame.paragraphs[0] if bi == 0 else bb.text_frame.add_paragraph()
                    bp.text = f"• {btxt}"
                    bp.font.name = ff
                    bp.font.size = Pt(b_pt)
                    bp.font.color.rgb = rgb(theme["text_hex"])
            elif layout == "two_column":
                col_h = 4.15 if callout else 5.30
                lb = add_box(0.60, 1.36, 5.85, col_h, fill=theme["surface_hex"], border=theme["border_hex"])
                rb = add_box(6.88, 1.36, 5.85, col_h, fill=theme["surface_hex"], border=theme["border_hex"])
                for box_sh, hd, blist in [
                    (lb, sl.get("left_heading", "Part A"), sl.get("left_bullets", [])),
                    (rb, sl.get("right_heading", "Part B"), sl.get("right_bullets", [])),
                ]:
                    p0 = box_sh.text_frame.paragraphs[0]
                    p0.text = str(hd)
                    p0.font.name = ff
                    p0.font.size = Pt(17)
                    p0.font.bold = True
                    p0.font.color.rgb = rgb(theme["primary_hex"])
                    b_pt = choose_body_font_pt([str(x) for x in blist], 5.80 * sx, col_h * sy, 16.0, 14.0)
                    for btxt in blist:
                        bp = box_sh.text_frame.add_paragraph()
                        bp.text = f"• {btxt}"
                        bp.font.name = ff
                        bp.font.size = Pt(b_pt)
                        bp.font.color.rgb = rgb(theme["text_hex"])
            else:
                bh = 4.10 if callout else 5.22
                bb = slide.shapes.add_textbox(Inches(0.60 * sx), Inches(1.40 * sy), Inches(12.13 * sx), Inches(bh * sy))
                bb.text_frame.word_wrap = True
                b_pt = choose_body_font_pt(bullets, 12.13 * sx, bh * sy, 18.0, 14.0)
                for bi, btxt in enumerate(bullets):
                    bp = bb.text_frame.paragraphs[0] if bi == 0 else bb.text_frame.add_paragraph()
                    bp.text = f"• {btxt}"
                    bp.font.name = ff
                    bp.font.size = Pt(b_pt)
                    bp.font.color.rgb = rgb(theme["text_hex"])

            if callout and layout not in ("figure_and_bullets", "chart_and_bullets"):
                cb = add_box(0.60, 5.68, 12.13, 0.98, fill="EBF5FB", border=theme["accent_hex"])
                cp = cb.text_frame.paragraphs[0]
                cp.text = callout
                cp.font.name = ff
                cp.font.size = Pt(15)
                cp.font.bold = True
                cp.font.color.rgb = rgb(theme["primary_hex"])

        # Footer & slide number
        fb = slide.shapes.add_textbox(Inches(0.60 * sx), Inches(6.92 * sy), Inches(10.60 * sx), Inches(0.38 * sy))
        fp = fb.text_frame.paragraphs[0]
        fp.text = footer_text[:115]
        fp.font.name = ff
        fp.font.size = Pt(10.5)
        fp.font.color.rgb = rgb(theme["muted_hex"])
        nb = slide.shapes.add_textbox(Inches(11.45 * sx), Inches(6.92 * sy), Inches(1.28 * sx), Inches(0.38 * sy))
        np_ = nb.text_frame.paragraphs[0]
        np_.text = f"{idx} / {total}"
        np_.alignment = PP_ALIGN.RIGHT
        np_.font.name = ff
        np_.font.size = Pt(10.5)
        np_.font.color.rgb = rgb(theme["muted_hex"])

        notes_txt = str(sl.get("speaker_notes", "")).strip() or f"Present key claim: {title}."
        slide.notes_slide.notes_text_frame.text = notes_txt

    os.makedirs(os.path.dirname(os.path.abspath(out_pptx)), exist_ok=True)
    prs.save(out_pptx)
    return {
        "backend_used": "python-pptx",
        "template_inherited": template_used,
        "slide_count": total,
        "canvas_inches": {"width": round(canvas_w, 4), "height": round(canvas_h, 4)},
        "output_pptx": out_pptx,
        "output_sha256": inspector.sha256_file(out_pptx),
    }


# ---------------------------------------------------------------------------
# Mode B: Surgical OOXML Existing-Deck Patch Engine (Bit-Exact Preservation!)
# ---------------------------------------------------------------------------

def _get_max_shape_id(s_root: ET.Element) -> int:
    mx = 1
    for el in s_root.findall(".//p:cNvPr", NS):
        try:
            mx = max(mx, int(el.attrib.get("id", "0")))
        except ValueError:
            pass
    return mx


def _replace_txbody_paragraphs_preserve_style(
    txbody: ET.Element,
    new_lines: List[str],
    as_bullets: bool = False,
    min_font_pt: Optional[float] = None,
) -> Tuple[str, str]:
    """Replace paragraphs in a:txBody/p:txBody while cloning formatting from the first existing paragraph/run."""
    old_txt = inspector.extract_text_and_fonts_from_txbody(txbody)["text"]
    existing_ps = txbody.findall("a:p", NS)
    proto_ppr = None
    proto_rpr = None
    for p_el in existing_ps:
        if proto_ppr is None:
            ppr = p_el.find("a:pPr", NS)
            if ppr is not None:
                proto_ppr = copy.deepcopy(ppr)
        for r_el in p_el.findall("a:r", NS):
            rpr = r_el.find("a:rPr", NS)
            if rpr is not None:
                proto_rpr = copy.deepcopy(rpr)
                break
        if proto_rpr is not None:
            break

    if proto_rpr is None:
        proto_rpr = ET.Element(f"{{{NS['a']}}}rPr", {"lang": "en-US", "sz": "1600"})
    if min_font_pt is not None:
        cur_sz = int(proto_rpr.attrib.get("sz", "0")) if proto_rpr.attrib.get("sz", "").isdigit() else 0
        if cur_sz < int(round(min_font_pt * 100)):
            proto_rpr.attrib["sz"] = pt_to_sz(min_font_pt)

    for p_el in existing_ps:
        txbody.remove(p_el)

    for line in (new_lines if new_lines else [""]):
        p_el = ET.SubElement(txbody, f"{{{NS['a']}}}p")
        if proto_ppr is not None:
            ppr_c = copy.deepcopy(proto_ppr)
            if as_bullets:
                bu_none = ppr_c.find("a:buNone", NS)
                if bu_none is not None:
                    ppr_c.remove(bu_none)
                if ppr_c.find("a:buChar", NS) is None and ppr_c.find("a:buAutoNum", NS) is None:
                    ET.SubElement(ppr_c, f"{{{NS['a']}}}buChar", {"char": "•"})
            p_el.append(ppr_c)
        elif as_bullets:
            ppr_c = ET.SubElement(p_el, f"{{{NS['a']}}}pPr", {"marL": "240000", "indent": "-180000"})
            ET.SubElement(ppr_c, f"{{{NS['a']}}}buChar", {"char": "•"})
        r_el = ET.SubElement(p_el, f"{{{NS['a']}}}r")
        r_el.append(copy.deepcopy(proto_rpr))
        t_el = ET.SubElement(r_el, f"{{{NS['a']}}}t")
        t_el.text = line

    new_txt = inspector.extract_text_and_fonts_from_txbody(txbody)["text"]
    return old_txt, new_txt


def _find_target_text_shape(
    s_root: ET.Element,
    shape_id: Optional[str] = None,
    shape_name: Optional[str] = None,
    match_text: Optional[str] = None,
    prefer_title: bool = False,
) -> Optional[ET.Element]:
    sps = s_root.findall(".//p:cSld/p:spTree/p:sp", NS)
    if shape_id is not None and str(shape_id).strip():
        sid_s = str(shape_id).strip()
        for sp in sps:
            cnv = sp.find("p:nvSpPr/p:cNvPr", NS)
            if cnv is not None and cnv.attrib.get("id") == sid_s:
                return sp
    if shape_name:
        low = shape_name.strip().lower()
        for sp in sps:
            cnv = sp.find("p:nvSpPr/p:cNvPr", NS)
            if cnv is not None and cnv.attrib.get("name", "").strip().lower() == low:
                return sp
    if match_text:
        for sp in sps:
            tx = inspector.extract_text_and_fonts_from_txbody(sp.find("p:txBody", NS))["text"]
            if match_text in tx:
                return sp
    if prefer_title:
        for sp in sps:
            ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
            if ph is not None and ph.attrib.get("type") in ("title", "ctrTitle"):
                return sp
        for sp in sps:
            cnv = sp.find("p:nvSpPr/p:cNvPr", NS)
            nm = (cnv.attrib.get("name", "") if cnv is not None else "").lower()
            if "title" in nm and "sub" not in nm:
                return sp
        # Fallback: topmost non-empty text shape
        best_sp, best_y = None, 999.0
        for sp in sps:
            tx = inspector.extract_text_and_fonts_from_txbody(sp.find("p:txBody", NS))["text"].strip()
            box = inspector.parse_xfrm(sp.find("p:spPr/a:xfrm", NS))
            if tx and box and box["top_in"] < best_y:
                best_y = box["top_in"]
                best_sp = sp
        return best_sp
    # Fallback body shape: largest non-title non-footer text shape
    candidates = []
    for sp in sps:
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        ph_t = ph.attrib.get("type", "") if ph is not None else ""
        cnv = sp.find("p:nvSpPr/p:cNvPr", NS)
        nm = (cnv.attrib.get("name", "") if cnv is not None else "").lower()
        if ph_t in ("title", "ctrTitle", "ftr", "sldNum", "dt") or "title" in nm or "footer" in nm or "slide number" in nm:
            continue
        tx = inspector.extract_text_and_fonts_from_txbody(sp.find("p:txBody", NS))["text"].strip()
        if tx:
            candidates.append((len(tx), sp))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None


def _next_rid(rels_root: ET.Element) -> str:
    mx = 0
    for rel in rels_root.findall("pr:Relationship", NS):
        m = re.match(r"rId(\d+)$", rel.attrib.get("Id", ""))
        if m:
            mx = max(mx, int(m.group(1)))
    return f"rId{mx + 1}"


def _ensure_ct_override(ct_root: ET.Element, part_name: str, content_type: str) -> None:
    pn = part_name if part_name.startswith("/") else "/" + part_name
    for ov in ct_root.findall("ct:Override", NS):
        if ov.attrib.get("PartName") == pn:
            return
    ET.SubElement(ct_root, f"{{{NS['ct']}}}Override", {"PartName": pn, "ContentType": content_type})


def _ensure_ct_default(ct_root: ET.Element, ext: str, content_type: str) -> None:
    e = ext.lower().lstrip(".")
    for df in ct_root.findall("ct:Default", NS):
        if df.attrib.get("Extension", "").lower() == e:
            return
    ET.SubElement(ct_root, f"{{{NS['ct']}}}Default", {"Extension": e, "ContentType": content_type})


def surgical_edit_pptx(
    base_pptx: str,
    patch: Dict[str, Any],
    out_pptx: str,
    work_dir: str,
    output_dir: str,
) -> Dict[str, Any]:
    """Apply declarative surgical edits to base_pptx while preserving untouched slides bit-for-bit."""
    before_info = inspector.inspect_pptx_file(base_pptx, inspector.DEFAULT_THRESHOLDS, [])
    if not before_info.get("valid_ooxml"):
        raise RuntimeError(f"Base PPTX is invalid OOXML: {before_info.get('errors')}")

    protected_slides: Set[int] = {int(x) for x in patch.get("protected_slides", [])}
    operations: List[Dict[str, Any]] = patch.get("operations", [])

    # Guardrail: refuse any op targeting a protected slide
    for op_i, op in enumerate(operations):
        op_name = op.get("op", "")
        if "slide_index" in op and op["slide_index"] is not None:
            si = int(op["slide_index"])
            if si in protected_slides and op_name in (
                "update_title",
                "update_text",
                "replace_table_cell",
                "update_notes",
                "fix_font_or_overflow",
                "insert_figure",
                "delete_slide",
            ):
                raise ValueError(
                    f"PROTECTED_SLIDE_VIOLATION: operation #{op_i} ({op_name}) targets protected slide_index={si}."
                )

    with zipfile.ZipFile(base_pptx, "r") as zf:
        entries: Dict[str, bytes] = {name: zf.read(name) for name in zf.namelist()}

    pres_root = ET.fromstring(entries["ppt/presentation.xml"])
    pres_rels_root = ET.fromstring(entries["ppt/_rels/presentation.xml.rels"])
    ct_root = ET.fromstring(entries["[Content_Types].xml"])

    pres_rels_map: Dict[str, str] = {}
    for rel in pres_rels_root.findall("pr:Relationship", NS):
        rid = rel.attrib.get("Id", "")
        tgt = rel.attrib.get("Target", "")
        pres_rels_map[rid] = inspector.resolve_ooxml_target("ppt/presentation.xml", tgt)

    sld_id_lst = pres_root.find("p:sldIdLst", NS)
    if sld_id_lst is None:
        sld_id_lst = ET.SubElement(pres_root, f"{{{NS['p']}}}sldIdLst")

    # Map original 1-based base slide_index -> (sldId_elem, rid, part_path)
    base_slide_slots: List[Dict[str, Any]] = []
    for idx, el in enumerate(sld_id_lst.findall("p:sldId", NS), start=1):
        rid = el.attrib.get(f"{{{NS['r']}}}id", "")
        part = pres_rels_map.get(rid, "")
        base_slide_slots.append(
            {
                "orig_index": idx,
                "sld_id": el.attrib.get("id", ""),
                "rid": rid,
                "part_path": part,
                "elem": el,
                "deleted": False,
            }
        )

    # Active XML cache ONLY for touched parts! Untouched slides NEVER enter parsed_slides -> 100% bit-exact!
    parsed_slides: Dict[str, ET.Element] = {}
    parsed_slide_rels: Dict[str, ET.Element] = {}
    parsed_notes: Dict[str, ET.Element] = {}
    pres_modified = False
    ct_modified = False
    pres_rels_modified = False

    def get_slide_slot(slide_index_1based: int) -> Dict[str, Any]:
        if slide_index_1based < 1 or slide_index_1based > len(base_slide_slots):
            raise IndexError(f"slide_index {slide_index_1based} out of range 1..{len(base_slide_slots)}")
        slot = base_slide_slots[slide_index_1based - 1]
        if slot["deleted"]:
            raise ValueError(f"slide_index {slide_index_1based} was already deleted")
        return slot

    def load_slide_xml(part_path: str) -> ET.Element:
        if part_path not in parsed_slides:
            parsed_slides[part_path] = ET.fromstring(entries[part_path])
        return parsed_slides[part_path]

    def load_slide_rels(part_path: str) -> Tuple[str, ET.Element]:
        rp = posixpath.join(posixpath.dirname(part_path), "_rels", posixpath.basename(part_path) + ".rels")
        if rp not in parsed_slide_rels:
            if rp in entries:
                parsed_slide_rels[rp] = ET.fromstring(entries[rp])
            else:
                parsed_slide_rels[rp] = ET.Element(f"{{{NS['pr']}}}Relationships")
        return rp, parsed_slide_rels[rp]

    def next_part_num(prefix: str) -> int:
        mx = 0
        pat = re.compile(re.escape(prefix) + r"(\d+)\.xml$")
        for k in list(entries.keys()) + list(parsed_slides.keys()) + list(parsed_notes.keys()):
            m = pat.search(k)
            if m:
                mx = max(mx, int(m.group(1)))
        return mx + 1

    def next_sld_id_num() -> int:
        mx = 255
        for el in sld_id_lst.findall("p:sldId", NS):
            try:
                mx = max(mx, int(el.attrib.get("id", "255")))
            except ValueError:
                pass
        return mx + 1

    theme = dict(DEFAULT_THEME)
    b_theme = before_info.get("theme", {})
    if b_theme.get("colors", {}).get("dk2"):
        theme["primary_hex"] = b_theme["colors"]["dk2"]
    if b_theme.get("colors", {}).get("accent1"):
        theme["accent_hex"] = b_theme["colors"]["accent1"]
    if b_theme.get("minor_font"):
        theme["font_family"] = b_theme["minor_font"]

    canvas_w = float(before_info["canvas_inches"]["width"])
    canvas_h = float(before_info["canvas_inches"]["height"])

    change_records: List[Dict[str, Any]] = []
    added_slide_parts: List[Dict[str, Any]] = []
    deleted_slide_indices: List[int] = []
    reordered_info: Optional[List[int]] = None

    for op_i, op in enumerate(operations):
        op_type = str(op.get("op", "")).strip()
        reason = str(op.get("reason", ""))
        ev_ref = str(op.get("evidence_ref", ""))
        rec: Dict[str, Any] = {
            "op_index": op_i,
            "op": op_type,
            "slide_index": op.get("slide_index"),
            "reason": reason,
            "evidence_ref": ev_ref,
            "status": "applied",
        }

        if op_type == "update_title":
            slot = get_slide_slot(int(op["slide_index"]))
            s_root = load_slide_xml(slot["part_path"])
            sp = _find_target_text_shape(
                s_root, shape_id=op.get("shape_id"), shape_name=op.get("shape_name"), prefer_title=True
            )
            if sp is None:
                raise ValueError(f"update_title: no title shape found on slide {op['slide_index']}")
            txb = sp.find("p:txBody", NS)
            old_t, new_t = _replace_txbody_paragraphs_preserve_style(txb, [str(op["new_title"])], as_bullets=False, min_font_pt=20.0)
            rec.update({"part_path": slot["part_path"], "before": old_t, "after": new_t})

        elif op_type == "update_text":
            slot = get_slide_slot(int(op["slide_index"]))
            s_root = load_slide_xml(slot["part_path"])
            sp = _find_target_text_shape(
                s_root,
                shape_id=op.get("shape_id"),
                shape_name=op.get("shape_name"),
                match_text=op.get("match_text") or op.get("replace_from"),
                prefer_title=False,
            )
            if sp is None:
                raise ValueError(f"update_text: no matching text shape found on slide {op['slide_index']}")
            txb = sp.find("p:txBody", NS)
            if op.get("replace_from") is not None and op.get("replace_to") is not None:
                old_full = inspector.extract_text_and_fonts_from_txbody(txb)["text"]
                src_s, dst_s = str(op["replace_from"]), str(op["replace_to"])
                replaced_any = False
                for p_el in txb.findall("a:p", NS):
                    runs = p_el.findall("a:r", NS)
                    joined = "".join((r.find("a:t", NS).text or "") for r in runs if r.find("a:t", NS) is not None)
                    if src_s in joined:
                        new_joined = joined.replace(src_s, dst_s)
                        if runs:
                            t0 = runs[0].find("a:t", NS)
                            if t0 is not None:
                                t0.text = new_joined
                            for extra_r in runs[1:]:
                                p_el.remove(extra_r)
                        replaced_any = True
                if not replaced_any:
                    raise ValueError(f"update_text: replace_from '{src_s}' not found on slide {op['slide_index']}")
                new_full = inspector.extract_text_and_fonts_from_txbody(txb)["text"]
                rec.update({"part_path": slot["part_path"], "before": old_full, "after": new_full})
            elif op.get("bullets") is not None:
                buls = [str(b) for b in op["bullets"]]
                old_t, new_t = _replace_txbody_paragraphs_preserve_style(txb, buls, as_bullets=True, min_font_pt=14.0)
                rec.update({"part_path": slot["part_path"], "before": old_t, "after": new_t})
            else:
                lines = str(op.get("new_text", "")).splitlines()
                old_t, new_t = _replace_txbody_paragraphs_preserve_style(txb, lines, as_bullets=False, min_font_pt=14.0)
                rec.update({"part_path": slot["part_path"], "before": old_t, "after": new_t})

        elif op_type == "replace_table_cell":
            slot = get_slide_slot(int(op["slide_index"]))
            s_root = load_slide_xml(slot["part_path"])
            gframes = [
                gf for gf in s_root.findall(".//p:cSld/p:spTree/p:graphicFrame", NS) if gf.find(".//a:tbl", NS) is not None
            ]
            target_gf = None
            if op.get("shape_id") is not None:
                sid_s = str(op["shape_id"])
                for gf in gframes:
                    cnv = gf.find("p:nvGraphicFramePr/p:cNvPr", NS)
                    if cnv is not None and cnv.attrib.get("id") == sid_s:
                        target_gf = gf
                        break
            if target_gf is None:
                t_idx = int(op.get("table_index", 0))
                if t_idx < 0 or t_idx >= len(gframes):
                    raise IndexError(f"replace_table_cell: table_index {t_idx} not found on slide {op['slide_index']}")
                target_gf = gframes[t_idx]
            tbl = target_gf.find(".//a:tbl", NS)
            trs = tbl.findall("a:tr", NS)
            r_i, c_i = int(op["row"]), int(op["col"])
            if r_i < 0 or r_i >= len(trs):
                raise IndexError(f"replace_table_cell: row {r_i} out of range (0..{len(trs)-1})")
            tcs = trs[r_i].findall("a:tc", NS)
            if c_i < 0 or c_i >= len(tcs):
                raise IndexError(f"replace_table_cell: col {c_i} out of range (0..{len(tcs)-1})")
            tc = tcs[c_i]
            txb = tc.find("a:txBody", NS)
            old_val = inspector.extract_text_and_fonts_from_txbody(txb)["text"].strip()
            exp_old = op.get("expected_old_value")
            if exp_old is not None and str(exp_old).strip() != old_val:
                rec["expected_old_mismatch"] = f"expected '{exp_old}', actual '{old_val}'"
            _, new_val = _replace_txbody_paragraphs_preserve_style(txb, [str(op["new_value"])], as_bullets=False, min_font_pt=12.0)
            rec.update(
                {
                    "part_path": slot["part_path"],
                    "row": r_i,
                    "col": c_i,
                    "before": old_val,
                    "after": new_val.strip(),
                }
            )

        elif op_type == "update_notes":
            slot = get_slide_slot(int(op["slide_index"]))
            rp, s_rels = load_slide_rels(slot["part_path"])
            notes_part = None
            for rel in s_rels.findall("pr:Relationship", NS):
                if rel.attrib.get("Type", "").endswith("/notesSlide"):
                    notes_part = inspector.resolve_ooxml_target(slot["part_path"], rel.attrib.get("Target", ""))
                    break
            if notes_part and notes_part in entries:
                if notes_part not in parsed_notes:
                    parsed_notes[notes_part] = ET.fromstring(entries[notes_part])
                n_root = parsed_notes[notes_part]
                body_sp = None
                for sp in n_root.findall(".//p:sp", NS):
                    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                    if ph is not None and ph.attrib.get("type") == "body":
                        body_sp = sp
                        break
                if body_sp is None:
                    sps = n_root.findall(".//p:sp", NS)
                    body_sp = sps[-1] if sps else None
                txb = body_sp.find("p:txBody", NS) if body_sp is not None else None
                old_notes = inspector.extract_text_and_fonts_from_txbody(txb)["text"] if txb is not None else ""
                if op.get("append_notes") and not op.get("new_notes"):
                    final_notes = (old_notes + "\n" + str(op["append_notes"])).strip()
                else:
                    final_notes = str(op.get("new_notes", "")).strip()
                parsed_notes[notes_part] = ET.fromstring(build_notes_slide_xml(final_notes))
                rec.update({"part_path": notes_part, "before": old_notes, "after": final_notes})
            else:
                # Create a new notesSlide part cleanly
                n_num = next_part_num("ppt/notesSlides/notesSlide")
                notes_part = f"ppt/notesSlides/notesSlide{n_num}.xml"
                final_notes = str(op.get("new_notes") or op.get("append_notes") or "").strip()
                parsed_notes[notes_part] = ET.fromstring(build_notes_slide_xml(final_notes))
                # Ensure notesMaster exists
                if "ppt/notesMasters/notesMaster1.xml" not in entries:
                    sc = _static_ooxml_scaffold_parts(theme, "Deck", len(base_slide_slots))
                    entries["ppt/notesMasters/notesMaster1.xml"] = sc["ppt/notesMasters/notesMaster1.xml"].encode("utf-8")
                    entries["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = sc["ppt/notesMasters/_rels/notesMaster1.xml.rels"].encode("utf-8")
                    _ensure_ct_override(
                        ct_root,
                        "/ppt/notesMasters/notesMaster1.xml",
                        "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
                    )
                n_rels_path = f"ppt/notesSlides/_rels/notesSlide{n_num}.xml.rels"
                entries[n_rels_path] = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<Relationships xmlns="{NS["pr"]}">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
                    f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/{posixpath.basename(slot["part_path"])}"/>'
                    "</Relationships>"
                ).encode("utf-8")
                ET.SubElement(
                    s_rels,
                    f"{{{NS['pr']}}}Relationship",
                    {
                        "Id": _next_rid(s_rels),
                        "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide",
                        "Target": f"../notesSlides/notesSlide{n_num}.xml",
                    },
                )
                _ensure_ct_override(
                    ct_root,
                    "/" + notes_part,
                    "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
                )
                ct_modified = True
                rec.update({"part_path": notes_part, "before": "", "after": final_notes})

        elif op_type == "fix_font_or_overflow":
            slot = get_slide_slot(int(op["slide_index"]))
            s_root = load_slide_xml(slot["part_path"])
            min_pt = float(op.get("min_font_pt", 14.0))
            max_pt = float(op["max_font_pt"]) if op.get("max_font_pt") is not None else None
            new_ff = op.get("font_family")
            shrink = bool(op.get("shrink_to_fit", True))
            target_sid = str(op["shape_id"]) if op.get("shape_id") is not None else None

            fixed_runs = 0
            for sp in s_root.findall(".//p:cSld/p:spTree/p:sp", NS):
                cnv = sp.find("p:nvSpPr/p:cNvPr", NS)
                sid = cnv.attrib.get("id", "") if cnv is not None else ""
                if target_sid and sid != target_sid:
                    continue
                ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                ph_t = ph.attrib.get("type", "") if ph is not None else ""
                box = inspector.parse_xfrm(sp.find("p:spPr/a:xfrm", NS))
                is_footer = ph_t in ("ftr", "sldNum", "dt") or (box is not None and box["top_in"] >= canvas_h * 0.86)
                if is_footer and not target_sid:
                    continue
                txb = sp.find("p:txBody", NS)
                if txb is None:
                    continue
                for r_el in txb.findall(".//a:r", NS):
                    rpr = r_el.find("a:rPr", NS)
                    if rpr is None:
                        rpr = ET.Element(f"{{{NS['a']}}}rPr", {"lang": "en-US", "sz": pt_to_sz(min_pt)})
                        r_el.insert(0, rpr)
                        fixed_runs += 1
                    else:
                        sz_str = rpr.attrib.get("sz", "")
                        cur_pt = (int(sz_str) / 100.0) if sz_str.isdigit() else None
                        if cur_pt is None or cur_pt < min_pt:
                            rpr.attrib["sz"] = pt_to_sz(min_pt)
                            fixed_runs += 1
                        elif max_pt is not None and cur_pt > max_pt:
                            rpr.attrib["sz"] = pt_to_sz(max_pt)
                            fixed_runs += 1
                    if new_ff:
                        for ftag in ("a:latin", "a:ea"):
                            fel = rpr.find(ftag, NS)
                            if fel is None:
                                fel = ET.SubElement(rpr, f"{{{NS['a']}}}{ftag.split(':')[1]}")
                            fel.attrib["typeface"] = str(new_ff)
                if shrink:
                    bpr = txb.find("a:bodyPr", NS)
                    if bpr is not None and bpr.find("a:normAutofit", NS) is None:
                        for tag_rm in ("a:noAutofit", "a:spAutoFit"):
                            rm = bpr.find(tag_rm, NS)
                            if rm is not None:
                                bpr.remove(rm)
                        ET.SubElement(bpr, f"{{{NS['a']}}}normAutofit")
            rec.update({"part_path": slot["part_path"], "fixed_runs": fixed_runs, "min_font_pt": min_pt})

        elif op_type == "insert_figure":
            slot = get_slide_slot(int(op["slide_index"]))
            s_root = load_slide_xml(slot["part_path"])
            rp, s_rels = load_slide_rels(slot["part_path"])
            img_path = str(op["image_path"])
            if not os.path.isfile(img_path):
                raise FileNotFoundError(f"insert_figure: image not found: {img_path}")
            with open(img_path, "rb") as f:
                raw_img = f.read()
            nw, nh, fmt = inspector.read_image_dimensions_bytes(raw_img)
            ext = os.path.splitext(img_path)[1].lower().lstrip(".") or ("png" if fmt == "png" else "jpeg")
            media_name = f"image_edit_{op_i + 1}.{ext}"
            entries[f"ppt/media/{media_name}"] = raw_img
            ext_mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif"}
            _ensure_ct_default(ct_root, ext, ext_mime.get(ext, "image/png"))
            ct_modified = True
            rid = _next_rid(s_rels)
            ET.SubElement(
                s_rels,
                f"{{{NS['pr']}}}Relationship",
                {
                    "Id": rid,
                    "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
                    "Target": f"../media/{media_name}",
                },
            )
            lx = float(op.get("left_in", 7.2))
            ty = float(op.get("top_in", 1.5))
            bw = float(op.get("width_in", 5.2))
            bh = float(op.get("height_in", 4.2))
            if op.get("preserve_aspect", True):
                lx, ty, bw, bh = aspect_fit_box(nw, nh, lx, ty, bw, bh)
            sp_tree = s_root.find(".//p:cSld/p:spTree", NS)
            nid = _get_max_shape_id(s_root) + 1
            pic_xml = _ooxml_pic_shape(nid, f"Inserted Figure {op_i + 1}", rid, lx, ty, bw, bh)
            sp_tree.append(ET.fromstring(f'<wrap xmlns:p="{NS["p"]}" xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}">{pic_xml}</wrap>')[0])
            if op.get("caption"):
                cap_xml = _ooxml_rect_shape(
                    nid + 1,
                    f"Figure Caption {op_i + 1}",
                    lx,
                    min(ty + bh + 0.08, canvas_h - 1.1),
                    bw,
                    0.50,
                    paragraphs_xml=_ooxml_paragraph(str(op["caption"]), 14.0, theme["muted_hex"], theme["font_family"], italic=True, align="ctr"),
                )
                sp_tree.append(ET.fromstring(f'<wrap xmlns:p="{NS["p"]}" xmlns:a="{NS["a"]}" xmlns:r="{NS["r"]}">{cap_xml}</wrap>')[0])
            rec.update({"part_path": slot["part_path"], "media_part": f"ppt/media/{media_name}", "box": [lx, ty, bw, bh]})

        elif op_type == "add_slide":
            slide_spec = dict(op.get("slide_spec", {}))
            s_num = next_part_num("ppt/slides/slide")
            n_num = next_part_num("ppt/notesSlides/notesSlide")
            new_slide_part = f"ppt/slides/slide{s_num}.xml"
            new_notes_part = f"ppt/notesSlides/notesSlide{n_num}.xml"

            # Inherit slideLayout relationship from clone_layout_from_slide (preserves base master/theme!)
            clone_from = op.get("clone_layout_from_slide")
            inherited_layout_target = "../slideLayouts/slideLayout2.xml"
            if clone_from is not None and 1 <= int(clone_from) <= len(base_slide_slots):
                src_slot = base_slide_slots[int(clone_from) - 1]
                _, src_rels = load_slide_rels(src_slot["part_path"])
                for rel in src_rels.findall("pr:Relationship", NS):
                    if rel.attrib.get("Type", "").endswith("/slideLayout"):
                        inherited_layout_target = rel.attrib.get("Target", inherited_layout_target)
                        break
            else:
                avail_layouts = [l["part_path"] for l in before_info.get("slide_layouts", [])]
                if avail_layouts:
                    chosen = avail_layouts[1] if len(avail_layouts) > 1 else avail_layouts[0]
                    inherited_layout_target = "../" + chosen.replace("ppt/", "", 1)

            media_col: List[Tuple[str, bytes, str]] = []
            new_total_est = len(sld_id_lst.findall("p:sldId", NS)) + 1
            ins_after = int(op.get("insert_after_slide", -1))
            if ins_after < 0:
                pos_idx = len(sld_id_lst.findall("p:sldId", NS))
            else:
                pos_idx = min(ins_after, len(sld_id_lst.findall("p:sldId", NS)))

            sld_xml_s, extra_rels, notes_txt = build_slide_ooxml_xml(
                slide_spec,
                pos_idx + 1,
                new_total_est,
                canvas_w,
                canvas_h,
                theme,
                footer_text="",
                work_dir=work_dir,
                media_collector=media_col,
                next_rel_id_start=3,
            )
            parsed_slides[new_slide_part] = ET.fromstring(sld_xml_s)
            parsed_notes[new_notes_part] = ET.fromstring(build_notes_slide_xml(notes_txt))

            s_rels_items = [
                f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="{inherited_layout_target}"/>',
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{n_num}.xml"/>',
            ]
            for rid, rtype, tgt in extra_rels:
                s_rels_items.append(f'<Relationship Id="{rid}" Type="{rtype}" Target="{tgt}"/>')
            entries[f"ppt/slides/_rels/slide{s_num}.xml.rels"] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS["pr"]}">{"".join(s_rels_items)}</Relationships>'
            ).encode("utf-8")

            if "ppt/notesMasters/notesMaster1.xml" not in entries:
                sc = _static_ooxml_scaffold_parts(theme, "Deck", new_total_est)
                entries["ppt/notesMasters/notesMaster1.xml"] = sc["ppt/notesMasters/notesMaster1.xml"].encode("utf-8")
                entries["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = sc["ppt/notesMasters/_rels/notesMaster1.xml.rels"].encode("utf-8")
                _ensure_ct_override(
                    ct_root,
                    "/ppt/notesMasters/notesMaster1.xml",
                    "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
                )
            entries[f"ppt/notesSlides/_rels/notesSlide{n_num}.xml.rels"] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS["pr"]}">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{s_num}.xml"/>'
                "</Relationships>"
            ).encode("utf-8")

            ext_mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif"}
            for mpart, mbytes, mext in media_col:
                entries[mpart] = mbytes
                _ensure_ct_default(ct_root, mext, ext_mime.get(mext, "image/png"))

            p_rid = _next_rid(pres_rels_root)
            ET.SubElement(
                pres_rels_root,
                f"{{{NS['pr']}}}Relationship",
                {
                    "Id": p_rid,
                    "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
                    "Target": f"slides/slide{s_num}.xml",
                },
            )
            new_el = ET.Element(f"{{{NS['p']}}}sldId", {"id": str(next_sld_id_num()), f"{{{NS['r']}}}id": p_rid})
            sld_id_lst.insert(pos_idx, new_el)
            _ensure_ct_override(ct_root, "/" + new_slide_part, "application/vnd.openxmlformats-officedocument.presentationml.slide+xml")
            _ensure_ct_override(ct_root, "/" + new_notes_part, "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml")
            pres_modified = True
            pres_rels_modified = True
            ct_modified = True

            added_slide_parts.append({"part_path": new_slide_part, "title": slide_spec.get("title", ""), "inserted_at_1based": pos_idx + 1})
            rec.update({"part_path": new_slide_part, "inserted_at_1based": pos_idx + 1, "after": slide_spec.get("title", "")})

        elif op_type == "delete_slide":
            slot = get_slide_slot(int(op["slide_index"]))
            sld_id_lst.remove(slot["elem"])
            slot["deleted"] = True
            pres_modified = True
            deleted_slide_indices.append(int(op["slide_index"]))
            rec.update({"part_path": slot["part_path"], "deleted_orig_slide_index": int(op["slide_index"])})

        elif op_type == "reorder_slides":
            new_order = [int(x) for x in op.get("new_order", [])]
            current_elems = list(sld_id_lst.findall("p:sldId", NS))
            if sorted(new_order) != list(range(1, len(current_elems) + 1)):
                raise ValueError(f"reorder_slides: new_order {new_order} must be a permutation of 1..{len(current_elems)}")
            for el in current_elems:
                sld_id_lst.remove(el)
            for idx_1 in new_order:
                sld_id_lst.append(current_elems[idx_1 - 1])
            pres_modified = True
            reordered_info = new_order
            rec.update({"new_order": new_order})

        else:
            raise ValueError(f"Unsupported patch operation: {op_type}")

        change_records.append(rec)

    # Serialize ONLY modified XML parts back into entries; untouched parts keep original raw bytes!
    for spath, sroot in parsed_slides.items():
        entries[spath] = ET.tostring(sroot, encoding="utf-8", xml_declaration=True)
    for rpath, rroot in parsed_slide_rels.items():
        entries[rpath] = ET.tostring(rroot, encoding="utf-8", xml_declaration=True)
    for npath, nroot in parsed_notes.items():
        entries[npath] = ET.tostring(nroot, encoding="utf-8", xml_declaration=True)
    if pres_modified:
        entries["ppt/presentation.xml"] = ET.tostring(pres_root, encoding="utf-8", xml_declaration=True)
    if pres_rels_modified:
        entries["ppt/_rels/presentation.xml.rels"] = ET.tostring(pres_rels_root, encoding="utf-8", xml_declaration=True)
    if ct_modified:
        entries["[Content_Types].xml"] = ET.tostring(ct_root, encoding="utf-8", xml_declaration=True)

    os.makedirs(os.path.dirname(os.path.abspath(out_pptx)), exist_ok=True)
    with zipfile.ZipFile(out_pptx, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for k in sorted(entries.keys()):
            zout.writestr(k, entries[k])

    after_info = inspector.inspect_pptx_file(out_pptx, inspector.DEFAULT_THRESHOLDS, [])

    # Build slide-by-slide diff ledger proving bit-exact preservation of untouched slides + masters/themes
    before_by_part = {s["part_path"]: s for s in before_info["slides"]}
    after_by_part = {s["part_path"]: s for s in after_info["slides"]}

    with zipfile.ZipFile(base_pptx, "r") as zb, zipfile.ZipFile(out_pptx, "r") as za:
        master_theme_parts = [
            n for n in zb.namelist() if n.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/"))
        ]
        masters_preserved = all((n in za.namelist() and zb.read(n) == za.read(n)) for n in master_theme_parts)

    untouched_preserved: List[Dict[str, Any]] = []
    modified_slides_diff: List[Dict[str, Any]] = []
    added_slides_diff: List[Dict[str, Any]] = []
    deleted_slides_diff: List[Dict[str, Any]] = []

    for part, s_after in after_by_part.items():
        if part not in before_by_part:
            added_slides_diff.append(
                {
                    "output_slide_index": s_after["slide_index"],
                    "part_path": part,
                    "title": s_after["title"],
                    "layout_part": s_after["layout_part"],
                }
            )
        else:
            s_before = before_by_part[part]
            if s_before["xml_sha256"] == s_after["xml_sha256"] and s_before.get("notes_sha256") == s_after.get("notes_sha256"):
                untouched_preserved.append(
                    {
                        "base_slide_index": s_before["slide_index"],
                        "output_slide_index": s_after["slide_index"],
                        "part_path": part,
                        "title": s_after["title"],
                        "xml_sha256": s_after["xml_sha256"],
                        "bit_exact_preserved": True,
                    }
                )
            else:
                table_diffs = []
                for ti in range(min(len(s_before["tables"]), len(s_after["tables"]))):
                    rb, ra = s_before["tables"][ti]["rows"], s_after["tables"][ti]["rows"]
                    for ri in range(min(len(rb), len(ra))):
                        for ci in range(min(len(rb[ri]), len(ra[ri]))):
                            if rb[ri][ci] != ra[ri][ci]:
                                table_diffs.append(
                                    {"table_index": ti, "row": ri, "col": ci, "before": rb[ri][ci], "after": ra[ri][ci]}
                                )
                modified_slides_diff.append(
                    {
                        "base_slide_index": s_before["slide_index"],
                        "output_slide_index": s_after["slide_index"],
                        "part_path": part,
                        "title_before": s_before["title"],
                        "title_after": s_after["title"],
                        "notes_changed": s_before["speaker_notes"] != s_after["speaker_notes"],
                        "table_cell_diffs": table_diffs,
                        "xml_sha256_before": s_before["xml_sha256"],
                        "xml_sha256_after": s_after["xml_sha256"],
                    }
                )

    for part, s_before in before_by_part.items():
        if part not in after_by_part:
            deleted_slides_diff.append(
                {"base_slide_index": s_before["slide_index"], "part_path": part, "title": s_before["title"]}
            )

    deck_diff = {
        "schema_version": "1.0.0",
        "mode": "edit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "edit_summary": patch.get("edit_summary", ""),
        "base_pptx": base_pptx,
        "base_pptx_sha256": before_info["file_sha256"],
        "output_pptx": out_pptx,
        "output_pptx_sha256": after_info["file_sha256"],
        "rollback_reference": f"Restore original base deck at {base_pptx} (sha256={before_info['file_sha256'][:16]}...)",
        "base_slide_count": before_info["slide_count"],
        "output_slide_count": after_info["slide_count"],
        "protected_slides": sorted(protected_slides),
        "masters_and_themes_preserved": masters_preserved,
        "untouched_preserved_slides": untouched_preserved,
        "modified_slides": modified_slides_diff,
        "added_slides": added_slides_diff,
        "deleted_slides": deleted_slides_diff,
        "reordered": reordered_info,
        "change_records": change_records,
    }

    os.makedirs(output_dir, exist_ok=True)
    diff_json_path = os.path.join(output_dir, "deck_diff.json")
    diff_md_path = os.path.join(output_dir, "deck_diff.md")
    with open(diff_json_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(deck_diff, f, ensure_ascii=False, indent=2)
        f.write("\n")

    md_lines = [
        "# Surgical Deck Revision Diff",
        "",
        f"- **Base PPTX**: `{base_pptx}` (`sha256: {before_info['file_sha256'][:16]}...`)",
        f"- **Output PPTX**: `{out_pptx}` (`sha256: {after_info['file_sha256'][:16]}...`)",
        f"- **Slide Count**: {before_info['slide_count']} -> {after_info['slide_count']}",
        f"- **Masters / Layouts / Themes Preserved Bit-Exact**: `{masters_preserved}`",
        f"- **Untouched Slides Preserved Bit-Exact**: {len(untouched_preserved)}",
        f"- **Modified Slides**: {len(modified_slides_diff)} | **Added**: {len(added_slides_diff)} | **Deleted**: {len(deleted_slides_diff)}",
        f"- **Rollback**: {deck_diff['rollback_reference']}",
        "",
        "## Untouched Preserved Slides",
        "",
    ]
    for u in untouched_preserved:
        md_lines.append(
            f"- Base Slide {u['base_slide_index']} -> Output Slide {u['output_slide_index']}: "
            f"`{u['title']}` (XML SHA-256 unchanged: `{u['xml_sha256'][:12]}...`)"
        )
    md_lines += ["", "## Applied Surgical Change Records", ""]
    for cr in change_records:
        md_lines.append(
            f"- **Op #{cr['op_index']} `{cr['op']}`** (slide={cr.get('slide_index')}): "
            f"before=`{str(cr.get('before', ''))[:80]}` -> after=`{str(cr.get('after', ''))[:80]}` "
            f"| reason: {cr.get('reason', '')} | ref: `{cr.get('evidence_ref', '')}`"
        )
    with open(diff_md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(md_lines) + "\n")

    return {
        "backend_used": "stdlib-ooxml-surgical-editor",
        "base_pptx": base_pptx,
        "output_pptx": out_pptx,
        "output_sha256": after_info["file_sha256"],
        "slide_count": after_info["slide_count"],
        "masters_and_themes_preserved": masters_preserved,
        "untouched_preserved_count": len(untouched_preserved),
        "change_records_count": len(change_records),
        "deck_diff_json": diff_json_path,
        "deck_diff_md": diff_md_path,
        "deck_diff": deck_diff,
    }


# ---------------------------------------------------------------------------
# Real Preview Renderer: soffice+pdftoppm/pymupdf -> matplotlib OOXML -> stdlib PNG
# ---------------------------------------------------------------------------

def _write_minimal_png(path: str, width: int, height: int, boxes: List[Tuple[float, float, float, float]], cw: float, ch: float) -> None:
    """Zero-dependency pure-Python PNG wireframe renderer (RGB 8-bit) as ultimate fallback."""
    # Draw white canvas with navy top bar and blue outlines for each shape box
    img = bytearray(width * height * 3)
    for i in range(0, len(img), 3):
        img[i] = 255
        img[i + 1] = 255
        img[i + 2] = 255

    def set_px(x: int, y: int, r: int, g: int, b: int) -> None:
        if 0 <= x < width and 0 <= y < height:
            idx = (y * width + x) * 3
            img[idx] = r
            img[idx + 1] = g
            img[idx + 2] = b

    for y in range(min(8, height)):
        for x in range(width):
            set_px(x, y, 27, 54, 93)
    for bx, by, bw, bh in boxes:
        x0 = max(0, min(width - 1, int(bx / max(cw, 1e-3) * width)))
        y0 = max(0, min(height - 1, int(by / max(ch, 1e-3) * height)))
        x1 = max(0, min(width - 1, int((bx + bw) / max(cw, 1e-3) * width)))
        y1 = max(0, min(height - 1, int((by + bh) / max(ch, 1e-3) * height)))
        for x in range(x0, x1 + 1):
            set_px(x, y0, 0, 119, 182)
            set_px(x, y1, 0, 119, 182)
        for y in range(y0, y1 + 1):
            set_px(x0, y, 0, 119, 182)
            set_px(x1, y, 0, 119, 182)

    raw_rows = b"".join(b"\x00" + bytes(img[y * width * 3 : (y + 1) * width * 3]) for y in range(height))

    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_rows, 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def _render_ooxml_with_matplotlib(pptx_path: str, pdf_path: str, previews_dir: str) -> Dict[str, Any]:
    """Directly read actual OOXML slides + embedded media from pptx_path and render crisp PNGs + multi-page PDF."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.image as mpimg
    import matplotlib.patches as patches
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    # Prefer a font supporting both Latin and CJK if installed
    try:
        from matplotlib import font_manager

        avail = {f.name for f in font_manager.fontManager.ttflist}
        for cand in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans"):
            if cand in avail:
                plt.rcParams["font.sans-serif"] = [cand, "DejaVu Sans"]
                break
        plt.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass

    info = inspector.inspect_pptx_file(pptx_path, inspector.DEFAULT_THRESHOLDS, [])
    cw = float(info["canvas_inches"]["width"])
    ch = float(info["canvas_inches"]["height"])
    theme_colors = info.get("theme", {}).get("colors", {})
    primary = theme_colors.get("dk2", "#1B365D")
    accent = theme_colors.get("accent1", "#0077B6")

    os.makedirs(previews_dir, exist_ok=True)
    png_paths: List[str] = []

    with zipfile.ZipFile(pptx_path, "r") as zf, PdfPages(pdf_path) as pdf:
        for sl in info["slides"]:
            s_idx = sl["slide_index"]
            s_root = ET.fromstring(zf.read(sl["part_path"]))
            s_rels = inspector.parse_rels_xml(zf, sl["part_path"])

            fig = plt.figure(figsize=(cw, ch), dpi=120)
            ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
            ax.set_xlim(0.0, cw)
            ax.set_ylim(ch, 0.0)  # y=0 at top, matching PPTX coordinates
            ax.axis("off")

            # Slide background
            bg_srgb = s_root.find(".//p:cSld/p:bg//a:srgbClr", NS)
            bg_col = ("#" + bg_srgb.attrib["val"]) if (bg_srgb is not None and "val" in bg_srgb.attrib) else "#FFFFFF"
            ax.add_patch(patches.Rectangle((0, 0), cw, ch, facecolor=bg_col, edgecolor="none"))

            sp_tree = s_root.find(".//p:cSld/p:spTree", NS)
            if sp_tree is not None:
                for child in list(sp_tree):
                    tag = child.tag.split("}")[-1]
                    if tag == "sp":
                        box = inspector.parse_xfrm(child.find("p:spPr/a:xfrm", NS))
                        if not box:
                            continue
                        x, y, w, h = box["left_in"], box["top_in"], box["width_in"], box["height_in"]
                        fill_el = child.find("p:spPr/a:solidFill/a:srgbClr", NS)
                        ln_el = child.find("p:spPr/a:ln/a:solidFill/a:srgbClr", NS)
                        fc = ("#" + fill_el.attrib["val"]) if (fill_el is not None and "val" in fill_el.attrib) else "none"
                        ec = ("#" + ln_el.attrib["val"]) if (ln_el is not None and "val" in ln_el.attrib) else "none"
                        if fc != "none" or ec != "none":
                            ax.add_patch(patches.Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linewidth=1.0))

                        txb = child.find("p:txBody", NS)
                        if txb is not None:
                            cur_y = y + 0.08
                            for p_el in txb.findall("a:p", NS):
                                ppr = p_el.find("a:pPr", NS)
                                algn = ppr.attrib.get("algn", "l") if ppr is not None else "l"
                                has_bu = ppr is not None and (ppr.find("a:buChar", NS) is not None or ppr.find("a:buAutoNum", NS) is not None)
                                texts = []
                                f_pt = 15.0
                                f_col = "#1F2933"
                                is_bold = False
                                is_ital = False
                                for r_el in p_el.findall("a:r", NS):
                                    t_el = r_el.find("a:t", NS)
                                    if t_el is not None and t_el.text:
                                        texts.append(t_el.text)
                                    rpr = r_el.find("a:rPr", NS)
                                    if rpr is not None:
                                        if "sz" in rpr.attrib and rpr.attrib["sz"].isdigit():
                                            f_pt = int(rpr.attrib["sz"]) / 100.0
                                        if rpr.attrib.get("b") == "1":
                                            is_bold = True
                                        if rpr.attrib.get("i") == "1":
                                            is_ital = True
                                        c_el = rpr.find("a:solidFill/a:srgbClr", NS)
                                        if c_el is not None and "val" in c_el.attrib:
                                            f_col = "#" + c_el.attrib["val"]
                                line_txt = "".join(texts).strip()
                                if not line_txt:
                                    continue
                                if has_bu and not line_txt.startswith(("•", "-", "*")):
                                    line_txt = "• " + line_txt
                                chars_per_line = max(12, int((w - 0.16) / max(f_pt * 0.54 / 72.0, 0.05)))
                                wrapped = textwrap.wrap(line_txt, width=chars_per_line) or [line_txt]
                                ha = "center" if algn == "ctr" else ("right" if algn == "r" else "left")
                                tx_x = x + w / 2.0 if ha == "center" else (x + w - 0.08 if ha == "right" else x + 0.10)
                                line_step = max(f_pt * 1.32 / 72.0, 0.16)
                                for wl in wrapped:
                                    if cur_y > y + h + 0.15:
                                        break
                                    ax.text(
                                        tx_x,
                                        cur_y,
                                        wl,
                                        fontsize=f_pt * 0.88,
                                        color=f_col,
                                        fontweight="bold" if is_bold else "normal",
                                        fontstyle="italic" if is_ital else "normal",
                                        ha=ha,
                                        va="top",
                                        clip_on=True,
                                    )
                                    cur_y += line_step
                                cur_y += 0.06

                    elif tag == "graphicFrame":
                        box = inspector.parse_xfrm(child.find("p:xfrm", NS))
                        tbl = child.find(".//a:tbl", NS)
                        if box and tbl is not None:
                            x, y, w, h = box["left_in"], box["top_in"], box["width_in"], box["height_in"]
                            trs = tbl.findall("a:tr", NS)
                            nrows = max(len(trs), 1)
                            rh = h / nrows
                            for ri, tr in enumerate(trs):
                                tcs = tr.findall("a:tc", NS)
                                ncols = max(len(tcs), 1)
                                cw_cell = w / ncols
                                for ci, tc in enumerate(tcs):
                                    cx0 = x + ci * cw_cell
                                    cy0 = y + ri * rh
                                    tc_bg = tc.find("a:tcPr/a:solidFill/a:srgbClr", NS)
                                    bg_c = ("#" + tc_bg.attrib["val"]) if (tc_bg is not None and "val" in tc_bg.attrib) else ("#FFFFFF" if ri > 0 else primary)
                                    ax.add_patch(patches.Rectangle((cx0, cy0), cw_cell, rh, facecolor=bg_c, edgecolor="#CBD5E1", linewidth=0.8))
                                    cell_tx = inspector.extract_text_and_fonts_from_txbody(tc.find("a:txBody", NS))
                                    c_el = tc.find(".//a:rPr/a:solidFill/a:srgbClr", NS)
                                    fg_c = ("#" + c_el.attrib["val"]) if (c_el is not None and "val" in c_el.attrib) else ("#FFFFFF" if ri == 0 else "#1F2933")
                                    f_pt = cell_tx["min_font_pt"] or 13.0
                                    ax.text(
                                        cx0 + (0.08 if ci == 0 else cw_cell / 2.0),
                                        cy0 + rh / 2.0,
                                        cell_tx["text"].replace("\n", " "),
                                        fontsize=f_pt * 0.85,
                                        color=fg_c,
                                        fontweight="bold" if ri == 0 else "normal",
                                        ha="left" if ci == 0 else "center",
                                        va="center",
                                    )

                    elif tag == "pic":
                        box = inspector.parse_xfrm(child.find("p:spPr/a:xfrm", NS))
                        blip = child.find(".//a:blip", NS)
                        if box and blip is not None:
                            rid = blip.attrib.get(f"{{{NS['r']}}}embed", "")
                            mpart = s_rels.get(rid, {}).get("resolved", "")
                            if mpart and mpart in zf.namelist():
                                try:
                                    img_arr = mpimg.imread(io.BytesIO(zf.read(mpart)))
                                    x, y, w, h = box["left_in"], box["top_in"], box["width_in"], box["height_in"]
                                    ax.imshow(img_arr, extent=[x, x + w, y + h, y], aspect="auto", zorder=3)
                                except Exception:
                                    pass

            png_path = os.path.join(previews_dir, f"slide_{s_idx:02d}.png")
            fig.savefig(png_path, dpi=120)
            pdf.savefig(fig, dpi=120)
            plt.close(fig)
            png_paths.append(png_path)

    return {
        "render_backend": "matplotlib_ooxml_fallback",
        "honesty_tag": "[RENDER_FALLBACK]",
        "note": "LibreOffice (soffice) unavailable; rendered PDF and PNG previews directly from output .pptx OOXML XML and embedded media via matplotlib.",
        "pdf_path": pdf_path,
        "png_paths": png_paths,
        "rendered_slide_count": len(png_paths),
    }


def render_deck_previews(pptx_path: str, output_dir: str) -> Dict[str, Any]:
    """Render presentation.pdf and slide_previews/slide_NN.png via best available backend."""
    pdf_path = os.path.join(output_dir, "presentation.pdf")
    previews_dir = os.path.join(output_dir, "slide_previews")
    os.makedirs(previews_dir, exist_ok=True)
    # Clean stale slide_NN.png from earlier runs
    for fn in os.listdir(previews_dir):
        if re.match(r"^slide_\d+\.png$", fn):
            try:
                os.remove(os.path.join(previews_dir, fn))
            except OSError:
                pass

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", "--outdir", output_dir, pptx_path],
                capture_output=True,
                text=True,
                timeout=120,
            )
            gen_pdf = os.path.join(output_dir, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
            if proc.returncode == 0 and os.path.isfile(gen_pdf):
                if os.path.abspath(gen_pdf) != os.path.abspath(pdf_path):
                    shutil.move(gen_pdf, pdf_path)
                png_paths: List[str] = []
                pdftoppm = shutil.which("pdftoppm")
                if pdftoppm:
                    prefix = os.path.join(previews_dir, "raw_slide")
                    p2 = subprocess.run([pdftoppm, "-png", "-r", "150", pdf_path, prefix], capture_output=True, text=True, timeout=120)
                    if p2.returncode == 0:
                        raw_pngs = sorted(
                            [fn for fn in os.listdir(previews_dir) if fn.startswith("raw_slide-") and fn.endswith(".png")],
                            key=lambda s: int(re.search(r"(\d+)\.png$", s).group(1)),
                        )
                        for idx, fn in enumerate(raw_pngs, start=1):
                            dst = os.path.join(previews_dir, f"slide_{idx:02d}.png")
                            shutil.move(os.path.join(previews_dir, fn), dst)
                            png_paths.append(dst)
                if not png_paths:
                    try:
                        try:
                            import pymupdf as fitz  # type: ignore
                        except ImportError:
                            import fitz  # type: ignore
                        doc = fitz.open(pdf_path)
                        for idx, page in enumerate(doc, start=1):
                            pix = page.get_pixmap(dpi=150)
                            dst = os.path.join(previews_dir, f"slide_{idx:02d}.png")
                            pix.save(dst)
                            png_paths.append(dst)
                        doc.close()
                    except Exception:
                        pass
                if png_paths:
                    return {
                        "render_backend": "soffice+pdf_raster",
                        "honesty_tag": None,
                        "note": "Rendered via LibreOffice headless PDF export and rasterized to PNG.",
                        "pdf_path": pdf_path,
                        "png_paths": png_paths,
                        "rendered_slide_count": len(png_paths),
                    }
        except Exception:
            pass

    # Secondary: matplotlib OOXML direct XML renderer
    try:
        return _render_ooxml_with_matplotlib(pptx_path, pdf_path, previews_dir)
    except Exception as exc:
        mpl_err = str(exc)

    # Tertiary: pure-stdlib PNG wireframe fallback
    info = inspector.inspect_pptx_file(pptx_path, inspector.DEFAULT_THRESHOLDS, [])
    cw, ch = float(info["canvas_inches"]["width"]), float(info["canvas_inches"]["height"])
    png_paths = []
    for sl in info["slides"]:
        boxes = [
            (sh["box"]["left_in"], sh["box"]["top_in"], sh["box"]["width_in"], sh["box"]["height_in"])
            for sh in sl["shapes"]
            if sh.get("box")
        ]
        dst = os.path.join(previews_dir, f"slide_{sl['slide_index']:02d}.png")
        _write_minimal_png(dst, 960, 540, boxes, cw, ch)
        png_paths.append(dst)
    return {
        "render_backend": "stdlib_wireframe_fallback",
        "honesty_tag": "[RENDER_FALLBACK]",
        "note": f"Both soffice and matplotlib unavailable ({mpl_err}); emitted stdlib wireframe PNG previews (no PDF).",
        "pdf_path": None,
        "png_paths": png_paths,
        "rendered_slide_count": len(png_paths),
    }


# ---------------------------------------------------------------------------
# Scaffolding, Evidence Map & Early Stage-2 Checkpoint Writer
# ---------------------------------------------------------------------------

def scaffold_deck_spec(inventory: Dict[str, Any], out_spec_path: str) -> Dict[str, Any]:
    """Create a grounded starter deck_spec.json from deck_inventory.json (zero fabricated numbers)."""
    case_id = inventory.get("constraints", {}).get("case_id", "[NOT_REPORTED]")
    docs = inventory.get("documents", [])
    tabs = inventory.get("tabular_files", [])
    figs = inventory.get("figures", [])
    tpls = inventory.get("templates", [])

    title = "Academic Presentation Draft"
    if docs:
        hds = docs[0].get("headings", [])
        if hds:
            title = re.sub(r"^#+\s*", "", hds[0]["text"]).strip()
        else:
            title = os.path.splitext(os.path.basename(docs[0]["relative_path"]))[0].replace("_", " ").title()

    slides: List[Dict[str, Any]] = [
        {
            "slide_id": "S01_TITLE",
            "role": "title",
            "layout": "title",
            "title": title,
            "subtitle": f"Case {case_id} — Grounded Academic Briefing",
            "speaker_notes": f"Introduce the talk topic grounded in {docs[0]['relative_path'] if docs else 'input materials'}.",
            "evidence_refs": [{"source_file": docs[0]["relative_path"] if docs else "task.md", "locator": "title", "claim_or_value": title}],
        },
        {
            "slide_id": "S02_PROBLEM",
            "role": "motivation_problem",
            "layout": "bullets",
            "title": "Research Problem and Core Motivation",
            "bullets": [
                "Synthesize problem statement directly from /input/ primary document.",
                "Replace scaffold bullets with verified paper claims and exact source locators.",
            ],
            "speaker_notes": "Motivate the research gap using exact paper references.",
            "evidence_refs": [{"source_file": docs[0]["relative_path"] if docs else "task.md", "locator": "Section 1", "claim_or_value": "motivation"}],
        },
    ]
    if tabs:
        t0 = tabs[0]
        slides.append(
            {
                "slide_id": "S03_RESULTS_TABLE",
                "role": "main_results_table",
                "layout": "table",
                "title": f"Quantitative Results from {os.path.basename(t0['relative_path'])}",
                "table": {
                    "caption": f"Direct values from {t0['relative_path']}",
                    "headers": t0["headers"][:6],
                    "rows": [r[:6] for r in t0["rows"][:6]],
                    "highlight_row": None,
                    "source_ref": t0["relative_path"],
                },
                "speaker_notes": f"Walk through exact metrics sourced verbatim from {t0['relative_path']}.",
                "evidence_refs": [{"source_file": t0["relative_path"], "locator": "rows 1..6", "claim_or_value": "table metrics"}],
            }
        )
    if figs:
        f0 = figs[0]
        slides.append(
            {
                "slide_id": "S04_FIGURE",
                "role": "main_results_figure",
                "layout": "figure_and_bullets",
                "title": f"Key Figure: {os.path.basename(f0['relative_path'])}",
                "figure": {
                    "image_path": f0["file_path"],
                    "caption": f"Original figure from {f0['relative_path']} [BITMAP_SOURCE_ONLY]",
                    "source_ref": f0["relative_path"],
                    "handling_mode": "original_embed",
                },
                "bullets": [
                    f"Embedded original figure from {f0['relative_path']} without redrawing raw curves.",
                    "Annotate key observations grounded in paper text.",
                ],
                "speaker_notes": f"Explain visual evidence shown in original figure {f0['relative_path']}.",
                "evidence_refs": [{"source_file": f0["relative_path"], "locator": "original_image", "claim_or_value": "figure"}],
            }
        )
    slides.append(
        {
            "slide_id": "S05_LIMITATIONS",
            "role": "limitations_risks",
            "layout": "conclusion",
            "title": "Limitations, Open Questions, and Takeaways",
            "bullets": [
                "State scope boundaries and any [NOT_REPORTED] experimental dimensions explicitly.",
                "Summarize main verifiable takeaway for the target audience.",
            ],
            "speaker_notes": "Close with candid limitations and concrete next steps.",
            "evidence_refs": [{"source_file": docs[0]["relative_path"] if docs else "task.md", "locator": "Limitations", "claim_or_value": "scope"}],
        }
    )

    spec = {
        "case_id": case_id,
        "deck_title": title,
        "subtitle": f"Academic Presentation ({case_id})",
        "authors": "",
        "venue_or_date": "",
        "audience": inventory.get("constraints", {}).get("audience") or "general_academic",
        "template_pptx": tpls[0]["file_path"] if tpls else None,
        "footer_text": title[:60],
        "theme": dict(DEFAULT_THEME),
        "slides": slides,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_spec_path)), exist_ok=True)
    with open(out_spec_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return spec


def emit_slide_evidence_map(
    mode: str,
    pptx_path: str,
    output_dir: str,
    spec: Optional[Dict[str, Any]] = None,
    patch: Optional[Dict[str, Any]] = None,
    deck_diff: Optional[Dict[str, Any]] = None,
) -> str:
    info = inspector.inspect_pptx_file(pptx_path, inspector.DEFAULT_THRESHOLDS, [])
    entries: List[Dict[str, Any]] = []

    if mode == "generate" and spec:
        spec_slides = spec.get("slides", [])
        for idx, sl in enumerate(info["slides"], start=1):
            sp = spec_slides[idx - 1] if idx - 1 < len(spec_slides) else {}
            entries.append(
                {
                    "slide_index": idx,
                    "slide_id": sp.get("slide_id", f"S{idx:02d}"),
                    "role": sp.get("role", "content"),
                    "title": sl["title"],
                    "evidence_refs": sp.get("evidence_refs", []),
                    "uncertainties": sp.get("uncertainties", []),
                    "has_speaker_notes": bool(sl["speaker_notes"]),
                }
            )
    else:
        # Edit mode: map preserved slides to base_pptx + edited/added slides to patch evidence_refs
        base_pptx_name = os.path.basename(patch.get("base_pptx", "base.pptx")) if patch else "base.pptx"
        overrides = {int(o["slide_index"]): o for o in (patch.get("slide_evidence_overrides", []) if patch else []) if "slide_index" in o}
        cr_by_part: Dict[str, List[Dict[str, Any]]] = {}
        if deck_diff:
            for cr in deck_diff.get("change_records", []):
                p = cr.get("part_path")
                if p:
                    cr_by_part.setdefault(p, []).append(cr)
        added_specs = {
            op.get("slide_spec", {}).get("title", ""): op.get("slide_spec", {})
            for op in (patch.get("operations", []) if patch else [])
            if op.get("op") == "add_slide"
        }

        for sl in info["slides"]:
            idx = sl["slide_index"]
            part = sl["part_path"]
            ev_refs: List[Dict[str, Any]] = []
            role = "preserved_slide"
            if part in cr_by_part:
                role = "edited_slide"
                for cr in cr_by_part[part]:
                    if cr.get("evidence_ref"):
                        ev_refs.append({"source_file": cr["evidence_ref"], "locator": cr["op"], "claim_or_value": str(cr.get("after", ""))[:100]})
            if sl["title"] in added_specs:
                asp = added_specs[sl["title"]]
                role = asp.get("role", "added_slide")
                ev_refs.extend(asp.get("evidence_refs", []))
            if idx in overrides:
                role = overrides[idx].get("role", role)
                ev_refs.extend(overrides[idx].get("evidence_refs", []))
            if not ev_refs:
                ev_refs.append({"source_file": base_pptx_name, "locator": f"slide_{idx}", "claim_or_value": "preserved from base deck"})
            entries.append(
                {
                    "slide_index": idx,
                    "slide_id": f"S{idx:02d}",
                    "role": role,
                    "title": sl["title"],
                    "evidence_refs": ev_refs,
                    "uncertainties": [],
                    "has_speaker_notes": bool(sl["speaker_notes"]),
                }
            )

    ev_path = os.path.join(output_dir, "slide_evidence_map.json")
    with open(ev_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"schema_version": "1.0.0", "mode": mode, "slide_count": len(entries), "slides": entries}, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return ev_path


def write_checkpoint_result_json(
    checkpoint_path: str,
    mode: str,
    build_report: Dict[str, Any],
    render_report: Dict[str, Any],
    evidence_map_path: str,
    inventory: Optional[Dict[str, Any]] = None,
    spec: Optional[Dict[str, Any]] = None,
    patch: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Emit a contract-compliant honest /app/output/result.json checkpoint."""
    case_data = inventory.get("case", {}) if inventory else {}
    case_id = (
        case_data.get("case_id")
        or case_data.get("id")
        or (spec.get("case_id") if spec else None)
        or (patch.get("case_id") if patch else None)
        or "[NOT_REPORTED]"
    )
    out_contract = case_data.get("output_contract", {}) if isinstance(case_data.get("output_contract"), dict) else {}

    sources: List[str] = []
    if inventory:
        for grp in ("existing_decks", "templates", "documents", "tabular_files", "figures"):
            for item in inventory.get(grp, []):
                if item.get("relative_path"):
                    sources.append(item["relative_path"])

    uncertainties: List[str] = []
    if render_report.get("honesty_tag"):
        uncertainties.append(f"{render_report['honesty_tag']} {render_report.get('note', '')}")
    if spec:
        for sl in spec.get("slides", []):
            for u in sl.get("uncertainties", []):
                if u not in uncertainties:
                    uncertainties.append(u)

    change_records = []
    if mode == "edit" and build_report.get("deck_diff"):
        change_records = build_report["deck_diff"].get("change_records", [])
    else:
        change_records = [
            {
                "op": "generate_deck",
                "backend": build_report.get("backend_used"),
                "slide_count": build_report.get("slide_count"),
                "template_inherited": build_report.get("template_inherited"),
            }
        ]

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": "completed",
        "mode": mode,
        "editable_presentation_path": build_report.get("output_pptx"),
        "rendered_pdf_path": render_report.get("pdf_path"),
        "slide_preview_pngs": render_report.get("png_paths", []),
        "slide_evidence_map_path": evidence_map_path,
        "deck_diff_path": build_report.get("deck_diff_json"),
        "slide_count": build_report.get("slide_count"),
        "build_report": {k: v for k, v in build_report.items() if k != "deck_diff"},
        "render_report": render_report,
        "sources": sources,
        "uncertainty": uncertainties,
        "change_records": change_records,
    }

    # Populate any custom output_contract required fields without overwriting already populated canonical fields
    req_fields: List[str] = []
    if isinstance(out_contract.get("required_fields"), list):
        req_fields = [str(k) for k in out_contract["required_fields"]]
    elif isinstance(out_contract.get("fields"), dict):
        req_fields = list(out_contract["fields"].keys())
    elif isinstance(out_contract, dict):
        for k in out_contract.keys():
            if k not in ("required_fields", "fields", "schema", "description", "format"):
                req_fields.append(str(k))

    artifact_defaults = {
        "presentation_pptx": build_report.get("output_pptx"),
        "pptx_path": build_report.get("output_pptx"),
        "deck_path": build_report.get("output_pptx"),
        "output_pptx": build_report.get("output_pptx"),
        "presentation_pdf": render_report.get("pdf_path"),
        "pdf_path": render_report.get("pdf_path"),
        "slide_previews": render_report.get("png_paths", []),
        "preview_pngs": render_report.get("png_paths", []),
        "evidence_map": evidence_map_path,
        "slide_evidence_map": evidence_map_path,
        "diff_report": build_report.get("deck_diff_json"),
        "deck_diff": build_report.get("deck_diff_json"),
        "summary": (
            patch.get("edit_summary", "Surgical deck revision completed.")
            if mode == "edit" and patch
            else (spec.get("deck_title", "Academic presentation generated.") if spec else "Deck build completed.")
        ),
    }
    for k in req_fields:
        if k not in payload:
            payload[k] = artifact_defaults.get(k, build_report.get("output_pptx") if "pptx" in k.lower() else "[POPULATE_IF_SPECIFIC_SCHEMA_REQUIRED]")

    os.makedirs(os.path.dirname(os.path.abspath(checkpoint_path)), exist_ok=True)
    with open(checkpoint_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="Dual-mode academic PPTX generator, surgical editor, and preview renderer.")
    ap.add_argument("--mode", choices=["generate", "edit"], required=True, help="generate from spec or surgically edit base-pptx.")
    ap.add_argument("--scaffold", action="store_true", help="Generate starter deck_spec.json from --inventory before exit/build.")
    ap.add_argument("--inventory", default=None, help="Path to deck_inventory.json produced by Script 1.")
    ap.add_argument("--spec", default=None, help="Path to deck_spec.json (Mode A).")
    ap.add_argument("--base-pptx", default=None, help="Path to existing .pptx to edit surgically (Mode B).")
    ap.add_argument("--patch", default=None, help="Path to edit_patch.json (Mode B).")
    ap.add_argument("--template", default=None, help="Optional template .pptx/.potx for master/theme inheritance (Mode A).")
    ap.add_argument("--output-dir", default="/app/output", help="Output directory for presentation.pptx, PDF, PNG previews, diff, evidence map.")
    ap.add_argument("--work-dir", default="/app/work", help="Scratch directory for intermediate charts and specs.")
    ap.add_argument("--backend", choices=["auto", "python-pptx", "stdlib-ooxml"], default="auto", help="Generation backend for Mode A.")
    ap.add_argument("--stdlib-ooxml", action="store_true", help="Shorthand for --backend stdlib-ooxml.")
    ap.add_argument("--no-render-previews", action="store_true", help="Skip PDF/PNG preview rendering (not recommended for final output).")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path (e.g. /app/output/result.json) to write an honest checkpoint JSON.")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.work_dir, exist_ok=True)

    inventory = None
    if args.inventory and os.path.isfile(args.inventory):
        with open(args.inventory, "r", encoding="utf-8") as f:
            inventory = json.load(f)

    out_pptx = os.path.join(args.output_dir, "presentation.pptx")
    backend = "stdlib-ooxml" if args.stdlib_ooxml else args.backend
    spec = None
    patch = None

    if args.mode == "generate":
        spec_path = args.spec or os.path.join(args.work_dir, "deck_spec.json")
        if args.scaffold:
            if not inventory:
                print("ERROR: --scaffold requires --inventory /app/work/deck_inventory.json", file=sys.stderr)
                return 2
            spec = scaffold_deck_spec(inventory, spec_path)
            if not os.path.isfile(spec_path):
                return 2
            print(json.dumps({"status": "scaffolded", "spec_path": spec_path, "slide_count": len(spec["slides"])}, ensure_ascii=False))
            return 0
        if not os.path.isfile(spec_path):
            print(f"ERROR: deck_spec.json not found: {spec_path}", file=sys.stderr)
            return 2
        with open(spec_path, "r", encoding="utf-8") as f:
            spec = json.load(f)

        use_python_pptx = False
        if backend in ("auto", "python-pptx"):
            try:
                import pptx  # type: ignore  # noqa: F401

                use_python_pptx = True
            except ImportError:
                if backend == "python-pptx":
                    print("WARNING: python-pptx not installed; falling back deterministically to stdlib-ooxml.", file=sys.stderr)
                use_python_pptx = False

        if use_python_pptx:
            build_report = generate_pptx_python_pptx(spec, out_pptx, args.work_dir, template_pptx=args.template)
        else:
            build_report = generate_pptx_stdlib(spec, out_pptx, args.work_dir, template_pptx=args.template)

    else:
        if not args.patch or not os.path.isfile(args.patch):
            print(f"ERROR: edit_patch.json not found: {args.patch}", file=sys.stderr)
            return 2
        with open(args.patch, "r", encoding="utf-8") as f:
            patch = json.load(f)
        base_pptx = args.base_pptx or patch.get("base_pptx")
        if not base_pptx or not os.path.isfile(base_pptx):
            print(f"ERROR: --base-pptx not found: {base_pptx}", file=sys.stderr)
            return 2
        patch["base_pptx"] = base_pptx
        build_report = surgical_edit_pptx(base_pptx, patch, out_pptx, args.work_dir, args.output_dir)

    ev_path = emit_slide_evidence_map(
        args.mode,
        out_pptx,
        args.output_dir,
        spec=spec,
        patch=patch,
        deck_diff=build_report.get("deck_diff"),
    )

    if args.no_render_previews:
        render_report = {"render_backend": "skipped", "pdf_path": None, "png_paths": [], "rendered_slide_count": 0}
    else:
        render_report = render_deck_previews(out_pptx, args.output_dir)

    checkpoint_written = None
    if args.init_checkpoint:
        write_checkpoint_result_json(
            args.init_checkpoint,
            args.mode,
            build_report,
            render_report,
            ev_path,
            inventory=inventory,
            spec=spec,
            patch=patch,
        )
        checkpoint_written = args.init_checkpoint

    summary = {
        "status": "ok",
        "mode": args.mode,
        "backend_used": build_report.get("backend_used"),
        "output_pptx": out_pptx,
        "slide_count": build_report.get("slide_count"),
        "evidence_map": ev_path,
        "deck_diff_json": build_report.get("deck_diff_json"),
        "render_backend": render_report.get("render_backend"),
        "rendered_pdf": render_report.get("pdf_path"),
        "rendered_png_count": render_report.get("rendered_slide_count", 0),
        "checkpoint_written": checkpoint_written,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
