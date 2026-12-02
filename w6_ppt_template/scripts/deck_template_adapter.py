#!/usr/bin/env python3
"""
Script 2: Academic PPT Template Migration, Safe-Zone Aspect-Ratio Reflow & Render Compiler.

Adapts a source .pptx deck OR structured slide plan / paper extract into a target
.pptx/.potx template (or brand preset) with:
  - True slideMaster -> slideLayout -> theme1.xml inheritance (.potx converted safely to .pptx)
  - 4:3 <-> 16:9 safe-zone coordinate reflow (avoiding master logos, footers, and margins)
  - CJK + Latin typography ladder & auto-split overflow protection (never shrinks body < 14pt)
  - Aspect-ratio-locked figure placement and theme-styled native editable tables
  - Dual OOXML compiler (python-pptx when available + pure-stdlib OOXML fallback)
  - Real rendered PDF + per-slide PNG previews (LibreOffice soffice -> OOXML matplotlib fallback)
  - Full adaptation_diff.json, adaptation_report.md, and optional Stage-2 checkpoint result.json
"""

import argparse
import copy
import hashlib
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
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

EMU_PER_INCH = 914400
NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = SKILL_ROOT / "resources"


def in_to_emu(val: float) -> int:
    return int(round(val * EMU_PER_INCH))


def emu_to_in(val: int) -> float:
    return round(float(val) / EMU_PER_INCH, 4)


def hex_no_hash(color: str, default: str = "1B2A4A") -> str:
    s = (color or "").strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{6}", s):
        return s
    return default


def hex_to_rgb01(color: str) -> Tuple[float, float, float]:
    h = hex_no_hash(color)
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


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


def pick_contrast_color(bg_hex: str, preferred_hex: str, fallback_dark: str = "#111827", fallback_light: str = "#FFFFFF", min_ratio: float = 4.5) -> Tuple[str, float, bool]:
    r_pref = wcag_contrast(bg_hex, preferred_hex)
    if r_pref >= min_ratio:
        return f"#{hex_no_hash(preferred_hex)}", r_pref, False
    r_dark = wcag_contrast(bg_hex, fallback_dark)
    r_light = wcag_contrast(bg_hex, fallback_light)
    if r_dark >= r_light:
        return f"#{hex_no_hash(fallback_dark)}", r_dark, True
    return f"#{hex_no_hash(fallback_light)}", r_light, True


def rect_intersection_area(a: Dict[str, float], b: Dict[str, float]) -> float:
    ax1, ay1 = a["left_in"], a["top_in"]
    ax2, ay2 = ax1 + a["width_in"], ay1 + a["height_in"]
    bx1, by1 = b["left_in"], b["top_in"]
    bx2, by2 = bx1 + b["width_in"], by1 + b["height_in"]
    iw = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    ih = max(0.0, min(ay2, by2) - max(ay1, by1))
    return iw * ih


def parse_image_size(path: Path) -> Tuple[Optional[int], Optional[int], str]:
    try:
        data = path.read_bytes()
    except Exception:
        return None, None, "missing"
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h), "png"
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h), "gif"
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
                    return int(w), int(h), "jpeg"
                break
            if seg_len < 2:
                break
            i += seg_len
    try:
        from PIL import Image

        with Image.open(path) as im:
            return int(im.width), int(im.height), (im.format or "png").lower()
    except Exception:
        return None, None, "unknown"


# ---------- CJK-Aware Text Wrapping & Height Estimation ----------

def char_width_em(ch: str) -> float:
    code = ord(ch)
    if (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFF00 <= code <= 0xFFEF
        or 0x3000 <= code <= 0x303F
    ):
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


def wrap_text_lines(text: str, box_w_in: float, font_pt: float, pad_x_in: float = 0.22) -> List[str]:
    avail_in = max(0.4, box_w_in - pad_x_in)
    max_em = (avail_in * 72.0) / max(font_pt, 6.0)
    lines: List[str] = []
    for raw_para in (text or "").splitlines() or [""]:
        if not raw_para.strip():
            lines.append("")
            continue
        cur = ""
        cur_w = 0.0
        # Split keeping spaces and CJK chars individually wrappable
        tokens = re.findall(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]|\S+\s*|\s+", raw_para)
        for tok in tokens:
            tw = sum(char_width_em(c) for c in tok)
            if cur and cur_w + tw > max_em:
                lines.append(cur.rstrip())
                cur = tok.lstrip()
                cur_w = sum(char_width_em(c) for c in cur)
                # Force-split ultra-long single word
                while cur_w > max_em and len(cur) > 1:
                    cut = 1
                    acc = 0.0
                    for idx, ch in enumerate(cur):
                        w = char_width_em(ch)
                        if acc + w > max_em and idx > 0:
                            cut = idx
                            break
                        acc += w
                        cut = idx + 1
                    lines.append(cur[:cut])
                    cur = cur[cut:]
                    cur_w = sum(char_width_em(c) for c in cur)
            else:
                cur += tok
                cur_w += tw
        if cur:
            lines.append(cur.rstrip())
    return lines or [""]


def estimate_bullets_height_in(
    bullets: List[Dict[str, Any]],
    box_w_in: float,
    font_pt: float,
    line_spacing: float = 1.30,
    para_gap_in: float = 0.10,
) -> float:
    total = 0.18
    for b in bullets:
        txt = b.get("text", "") if isinstance(b, dict) else str(b)
        lvl = int(b.get("level", 0)) if isinstance(b, dict) else 0
        indent_in = 0.25 + 0.24 * min(lvl, 3)
        lines = wrap_text_lines(txt, max(1.0, box_w_in - indent_in), font_pt, pad_x_in=0.22)
        total += len(lines) * (font_pt * line_spacing / 72.0) + para_gap_in
    return round(total, 4)


def estimate_table_height_in(rows: List[List[str]], box_w_in: float, font_pt: float) -> Tuple[float, List[float]]:
    if not rows:
        return 0.0, []
    ncols = max(len(r) for r in rows)
    col_w = max(0.6, box_w_in / max(ncols, 1))
    row_heights: List[float] = []
    for r_i, row in enumerate(rows):
        max_lines = 1
        for cell in row:
            lines = wrap_text_lines(str(cell), col_w, font_pt, pad_x_in=0.14)
            max_lines = max(max_lines, len(lines))
        pad_v = 0.16 if r_i == 0 else 0.12
        rh = max(0.32, max_lines * (font_pt * 1.28 / 72.0) + pad_v)
        row_heights.append(round(rh, 4))
    return round(sum(row_heights), 4), row_heights


# ---------- Slide Plan Construction (from Source Deck or Source Paper) ----------

def build_plan_from_index(index: Dict[str, Any], footer_override: Optional[str] = None) -> Dict[str, Any]:
    """Builds a deterministic editable slide_plan.json from source_deck or source_documents."""
    src_deck = index.get("source_deck")
    src_docs = index.get("source_documents", [])
    ext_imgs = index.get("external_images", [])
    ext_tbls = index.get("external_tables", [])
    tmpl = index.get("target_template", {})
    case_c = index.get("case_constraints", {})

    footer_text = footer_override or tmpl.get("footer_default") or "Academic Research Presentation"
    slides: List[Dict[str, Any]] = []

    if src_deck and src_deck.get("slides"):
        for s in src_deck["slides"]:
            s_idx = s["slide_index"]
            title = s.get("title") or f"Slide {s_idx}"
            subtitle = s.get("subtitle") or ""
            bullets = [{"text": b["text"], "level": int(b.get("level", 0))} for b in s.get("bullets", []) if b.get("text")]
            tables = [t["rows"] for t in s.get("tables", []) if t.get("rows")]
            images = []
            for im in s.get("images", []):
                p = im.get("extracted_path")
                if p:
                    images.append(
                        {
                            "path": p,
                            "caption": im.get("alt_text") or im.get("name") or f"Figure from Slide {s_idx}",
                            "source_media_part": im.get("media_part"),
                        }
                    )
            if s_idx == 1 and not tables and not images and (subtitle or len(bullets) <= 3):
                kind = "title"
                if not subtitle and bullets:
                    subtitle = "\n".join(b["text"] for b in bullets)
                    bullets = []
            elif images and bullets:
                kind = "figure_text"
            elif images:
                kind = "figure_only"
            elif tables:
                kind = "table"
            elif len(bullets) == 0 and not tables and not images:
                kind = "section"
            else:
                kind = "content"

            slides.append(
                {
                    "id": f"src_slide_{s_idx:02d}",
                    "source_slide_index": s_idx,
                    "source_locator": s.get("source_locator") or f"{src_deck['filename']}:slide_{s_idx}",
                    "kind": kind,
                    "title": title,
                    "subtitle": subtitle,
                    "bullets": bullets,
                    "tables": tables,
                    "images": images,
                    "notes": s.get("notes") or f"Adapted verbatim from {src_deck['filename']} slide {s_idx}.",
                    "evidence_refs": list(dict.fromkeys((s.get("fig_table_refs") or []) + (s.get("citations") or []))),
                }
            )
    elif src_docs:
        doc = src_docs[0]
        secs = doc.get("sections", [])
        doc_title = secs[0]["heading"] if secs else doc["filename"]
        slides.append(
            {
                "id": "paper_slide_01",
                "source_slide_index": None,
                "source_locator": secs[0]["locator"] if secs else f"{doc['filename']}:p1",
                "kind": "title",
                "title": doc_title,
                "subtitle": f"Source: {doc['filename']} | Audience: {case_c.get('audience', 'Academic')}",
                "bullets": [],
                "tables": [],
                "images": [],
                "notes": f"Opening slide grounded in {doc['filename']}.",
                "evidence_refs": [],
            }
        )
        img_queue = list(ext_imgs)
        tbl_queue = list(doc.get("tables", [])) + list(ext_tbls)
        for i, sec in enumerate(secs, start=1):
            raw_lines = [ln.strip(" -*\t") for ln in (sec.get("text") or "").splitlines() if ln.strip() and not ln.strip().startswith("|")]
            bullets = [{"text": ln, "level": 0} for ln in raw_lines[:6]]
            if sec.get("unreadable"):
                bullets = [{"text": f"[UNREADABLE] Source region {sec['locator']} could not be parsed cleanly.", "level": 0}]
            if not bullets:
                continue
            slide_imgs = []
            if img_queue and (i >= 2):
                im = img_queue.pop(0)
                slide_imgs.append({"path": im["path"], "caption": im["stem"]})
            slide_tbls = []
            if tbl_queue and ("result" in sec["heading"].lower() or "exp" in sec["heading"].lower() or "表" in sec["heading"] or i == len(secs)):
                tb = tbl_queue.pop(0)
                slide_tbls.append(tb["rows"])
            kind = "table" if slide_tbls else ("figure_text" if slide_imgs else "content")
            slides.append(
                {
                    "id": f"paper_slide_{len(slides)+1:02d}",
                    "source_slide_index": None,
                    "source_locator": sec["locator"],
                    "kind": kind,
                    "title": sec["heading"] or f"Section {i}",
                    "subtitle": "",
                    "bullets": bullets,
                    "tables": slide_tbls,
                    "images": slide_imgs,
                    "notes": f"Key points grounded in {sec['locator']}.",
                    "evidence_refs": list(dict.fromkeys((sec.get("fig_table_refs") or []) + (sec.get("citations") or []))),
                }
            )
        # Ensure remaining tables/images are represented
        for tb in tbl_queue:
            slides.append(
                {
                    "id": f"paper_slide_{len(slides)+1:02d}",
                    "source_slide_index": None,
                    "source_locator": tb.get("locator", doc["filename"]),
                    "kind": "table",
                    "title": "Quantitative Summary Table",
                    "subtitle": "",
                    "bullets": [],
                    "tables": [tb["rows"]],
                    "images": [],
                    "notes": f"Data table preserved verbatim from {tb.get('locator', doc['filename'])}.",
                    "evidence_refs": [],
                }
            )
    else:
        slides.append(
            {
                "id": "empty_slide_01",
                "source_slide_index": None,
                "source_locator": "[NOT_REPORTED]",
                "kind": "title",
                "title": "Presentation Outline [NOT_REPORTED]",
                "subtitle": "No source deck or paper text was discovered under input directory.",
                "bullets": [],
                "tables": [],
                "images": [],
                "notes": "No source material found.",
                "evidence_refs": [],
            }
        )

    return {
        "schema_version": "1.0.0",
        "case_id": case_c.get("case_id", "[NOT_REPORTED]"),
        "footer_text": footer_text,
        "slides": slides,
    }


# ---------- Layout Selection & Safe-Zone Reflow Engine ----------

def choose_template_layout(layouts: List[Dict[str, Any]], desired_kind: str) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Returns (layout_dict_or_none, placeholder_fallback_used)."""
    if not layouts:
        return None, True
    preference = {
        "title": ["title", "section", "title_content", "blank"],
        "section": ["section", "title", "title_only", "title_content"],
        "two_column": ["two_column", "title_content", "title_only", "blank"],
        "figure_text": ["two_column", "figure_text", "title_content", "title_only", "blank"],
        "figure_only": ["title_content", "figure_text", "title_only", "blank"],
        "table": ["title_content", "title_only", "blank"],
        "content": ["title_content", "two_column", "title_only", "blank"],
    }
    prefs = preference.get(desired_kind, ["title_content", "blank"])
    for idx_pref, role in enumerate(prefs):
        for l in layouts:
            if l.get("role") == role:
                return l, (idx_pref > 0 and desired_kind in ("title", "section"))
    return layouts[0], True


def compute_title_box_avoiding_logos(
    slide_w_in: float,
    slide_h_in: float,
    layout: Optional[Dict[str, Any]],
    protected_zones: List[Dict[str, Any]],
    default_safe: Dict[str, float],
) -> Dict[str, float]:
    """Returns a uniform title box guaranteed not to collide with logos or top bars."""
    left = default_safe["left_in"]
    right = default_safe["right_in"]
    top = 0.38
    height = 0.78

    # Prefer template title placeholder if valid & in upper band
    if layout:
        for ph in layout.get("placeholders", []):
            if ph.get("type") == "title" and ph.get("bbox"):
                b = ph["bbox"]
                if 0.15 <= b["top_in"] <= slide_h_in * 0.16 and 0.45 <= b["height_in"] <= 1.15:
                    left = max(0.35, b["left_in"])
                    top = max(0.20, b["top_in"])
                    right = min(slide_w_in - 0.35, b["left_in"] + b["width_in"])
                    height = b["height_in"]
                    break

    # Clip horizontally against any logo/badge overlapping the title vertical band
    for z in protected_zones:
        b = z.get("bbox")
        if not b:
            continue
        zt, zb = b["top_in"], b["top_in"] + b["height_in"]
        zl, zr = b["left_in"], b["left_in"] + b["width_in"]
        if zb <= top or zt >= top + height:
            continue
        # If it's a full-width thin accent strip at very top (height < 0.25 in), push title below it
        if b["width_in"] >= slide_w_in * 0.65 and b["height_in"] <= 0.30 and zb <= 0.60:
            top = max(top, round(zb + 0.10, 4))
            continue
        # Otherwise it's a left or right logo
        if zl >= slide_w_in * 0.5:
            right = min(right, round(zl - 0.18, 4))
        elif zr <= slide_w_in * 0.5:
            left = max(left, round(zr + 0.18, 4))

    width = max(3.5, round(right - left, 4))
    return {
        "left_in": round(left, 4),
        "top_in": round(top, 4),
        "width_in": width,
        "height_in": round(height, 4),
    }


def compute_footer_band(
    slide_w_in: float,
    slide_h_in: float,
    protected_zones: List[Dict[str, Any]],
    default_safe: Dict[str, float],
) -> Tuple[Dict[str, float], Dict[str, float], float]:
    """
    Returns (footer_text_box, slide_num_box, content_bottom_limit_in).
    Keeps footer & slide number neatly aligned and strictly separate from body content.
    """
    footer_top = round(slide_h_in - 0.44, 4)
    footer_h = 0.28
    # If template has a bottom footer bar, sit cleanly inside or just above bottom edge
    bottom_bars = [
        z["bbox"]
        for z in protected_zones
        if z.get("bbox") and z["bbox"]["top_in"] >= slide_h_in * 0.80 and z.get("role") in ("footer_bar", "placeholder_ftr", "placeholder_sldNum")
    ]
    if bottom_bars:
        min_bar_top = min(b["top_in"] for b in bottom_bars)
        content_bottom_limit = round(min(default_safe["bottom_in"], min_bar_top - 0.14), 4)
        # Place footer text cleanly inside the footer bar band if wide enough
        bar_h = slide_h_in - min_bar_top
        if bar_h >= 0.32:
            footer_top = round(min_bar_top + max(0.05, (bar_h - footer_h) / 2.0), 4)
    else:
        content_bottom_limit = round(min(default_safe["bottom_in"], footer_top - 0.14), 4)

    left = default_safe["left_in"]
    right = default_safe["right_in"]
    # Avoid bottom-corner logos/badges in the footer vertical band
    for z in protected_zones:
        if z.get("role") not in ("logo", "badge"):
            continue
        b = z.get("bbox")
        if not b:
            continue
        if b["top_in"] + b["height_in"] <= footer_top or b["top_in"] >= footer_top + footer_h:
            continue
        if b["left_in"] + b["width_in"] <= slide_w_in * 0.5:
            left = max(left, round(b["left_in"] + b["width_in"] + 0.15, 4))
        elif b["left_in"] >= slide_w_in * 0.5:
            right = min(right, round(b["left_in"] - 0.15, 4))

    num_w = 1.05
    footer_box = {
        "left_in": round(left, 4),
        "top_in": footer_top,
        "width_in": round(max(2.5, right - left - num_w - 0.15), 4),
        "height_in": footer_h,
    }
    num_box = {
        "left_in": round(right - num_w, 4),
        "top_in": footer_top,
        "width_in": num_w,
        "height_in": footer_h,
    }
    return footer_box, num_box, content_bottom_limit


def choose_title_font_pt(title: str, title_box: Dict[str, float], ladder: List[float]) -> float:
    for pt in ladder:
        lines = wrap_text_lines(title, title_box["width_in"], pt, pad_x_in=0.16)
        h = len(lines) * (pt * 1.22 / 72.0) + 0.08
        if h <= title_box["height_in"] * 1.05:
            return float(pt)
    return float(ladder[-1])


def split_bullets_to_fit(
    bullets: List[Dict[str, Any]],
    box_w_in: float,
    box_h_in: float,
    min_pt: float = 14.0,
) -> List[List[Dict[str, Any]]]:
    """Splits bullet list into minimum number of pages that each fit cleanly at >= min_pt."""
    if not bullets:
        return [[]]
    pages: List[List[Dict[str, Any]]] = []
    cur: List[Dict[str, Any]] = []
    for b in bullets:
        trial = cur + [b]
        if cur and estimate_bullets_height_in(trial, box_w_in, min_pt) > box_h_in:
            pages.append(cur)
            cur = [b]
        else:
            cur = trial
    if cur:
        pages.append(cur)
    return pages


def plan_slide_layouts(
    plan: Dict[str, Any],
    tmpl: Dict[str, Any],
    rubric: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Runs safe-zone coordinate reflow, WCAG contrast check, aspect-ratio image locking,
    and overflow auto-splitting to produce exact render-ready slide specs + diff records.
    """
    slide_w = float(tmpl.get("width_in", 13.3333))
    slide_h = float(tmpl.get("height_in", 7.5))
    colors = tmpl.get("colors", {})
    bg_hex = tmpl.get("master_bg_color") or colors.get("lt1") or "#FFFFFF"
    accent1 = colors.get("accent1") or "#1B365D"
    accent2 = colors.get("accent2") or "#C8102E"
    dk1 = colors.get("dk1") or "#1B2A4A"
    lt2 = colors.get("lt2") or "#F4F6FA"
    muted = colors.get("accent6") or colors.get("dk2") or "#475569"

    title_color, title_contrast, title_adjusted = pick_contrast_color(bg_hex, accent1, "#111827", "#FFFFFF", min_ratio=3.0)
    body_color, body_contrast, body_adjusted = pick_contrast_color(bg_hex, dk1, "#111827", "#F8FAFC", min_ratio=4.5)
    muted_color, muted_contrast, _ = pick_contrast_color(bg_hex, muted, "#334155", "#E2E8F0", min_ratio=4.5)
    tbl_hdr_text, tbl_hdr_contrast, _ = pick_contrast_color(accent1, "#FFFFFF", "#111827", "#FFFFFF", min_ratio=4.5)

    # Check if footer sits on a dark footer bar vs light slide bg
    master_prot = list(tmpl.get("master_protected_zones", []))
    footer_bar_bg = bg_hex
    for z in master_prot:
        if z.get("role") == "footer_bar" and z.get("fill_color") and z.get("bbox", {}).get("height_in", 0) >= 0.25:
            footer_bar_bg = z["fill_color"]
            break
    footer_color, _, _ = pick_contrast_color(footer_bar_bg, muted, "#334155", "#FFFFFF", min_ratio=4.5)

    font_audit = tmpl.get("font_audit", {})
    major_latin = (font_audit.get("major_latin") or {}).get("resolved") or (tmpl.get("fonts_raw") or {}).get("major_latin") or "DejaVu Sans"
    minor_latin = (font_audit.get("minor_latin") or {}).get("resolved") or (tmpl.get("fonts_raw") or {}).get("minor_latin") or "DejaVu Sans"
    major_ea = (font_audit.get("major_ea") or {}).get("resolved") or (tmpl.get("fonts_raw") or {}).get("major_ea") or "Noto Sans CJK SC"
    minor_ea = (font_audit.get("minor_ea") or {}).get("resolved") or (tmpl.get("fonts_raw") or {}).get("minor_ea") or "Noto Sans CJK SC"

    layouts = tmpl.get("layouts", [])
    default_safe = tmpl.get("default_safe_rect_in") or {
        "left_in": 0.65,
        "top_in": 1.45,
        "width_in": round(slide_w - 1.3, 4),
        "height_in": round(slide_h - 2.1, 4),
        "right_in": round(slide_w - 0.65, 4),
        "bottom_in": round(slide_h - 0.65, 4),
    }

    ladder = rubric.get("geometry_and_layout_thresholds", {}).get("typography_ladder_pt", {})
    title_ladder = ladder.get("slide_title", [26, 24, 22])
    cover_ladder = ladder.get("cover_title", [34, 30, 26])
    body_ladder = ladder.get("body", [18, 16, 15, 14])
    table_ladder = ladder.get("table_cell", [13, 12, 11])

    # Compute ONE canonical title box and ONE canonical footer band for batch consistency across ALL content slides!
    ref_content_layout, _ = choose_template_layout(layouts, "content")
    ref_prot = master_prot + (ref_content_layout.get("layout_protected_zones", []) if ref_content_layout else [])
    canonical_title_box = compute_title_box_avoiding_logos(slide_w, slide_h, ref_content_layout, ref_prot, default_safe)
    footer_box, num_box, content_bottom = compute_footer_band(slide_w, slide_h, ref_prot, default_safe)
    canonical_content_top = round(max(default_safe["top_in"], canonical_title_box["top_in"] + canonical_title_box["height_in"] + 0.16), 4)
    canonical_content_h = round(max(2.6, content_bottom - canonical_content_top), 4)
    canonical_content_box = {
        "left_in": default_safe["left_in"],
        "top_in": canonical_content_top,
        "width_in": default_safe["width_in"],
        "height_in": canonical_content_h,
    }

    # Check if any protected zone intrudes into canonical_content_box and clip if needed
    for z in ref_prot:
        b = z.get("bbox")
        if not b:
            continue
        if rect_intersection_area(canonical_content_box, b) > 0.01:
            if b["top_in"] >= slide_h * 0.65:
                new_bot = round(b["top_in"] - 0.12, 4)
                canonical_content_box["height_in"] = round(max(2.2, new_bot - canonical_content_box["top_in"]), 4)
            elif b["top_in"] + b["height_in"] <= slide_h * 0.35:
                new_top = round(b["top_in"] + b["height_in"] + 0.12, 4)
                delta = new_top - canonical_content_box["top_in"]
                canonical_content_box["top_in"] = new_top
                canonical_content_box["height_in"] = round(max(2.2, canonical_content_box["height_in"] - delta), 4)

    rendered_slides: List[Dict[str, Any]] = []
    slide_diffs: List[Dict[str, Any]] = []
    uncertainty_events: List[Dict[str, Any]] = []
    footer_text_global = plan.get("footer_text") or tmpl.get("footer_default") or "Academic Research Presentation"

    # Helper to construct one finalized slide dict
    def emit_slide(
        base_spec: Dict[str, Any],
        kind: str,
        title_str: str,
        subtitle_str: str,
        shapes: List[Dict[str, Any]],
        tables: List[Dict[str, Any]],
        pictures: List[Dict[str, Any]],
        chosen_layout: Optional[Dict[str, Any]],
        ph_fallback: bool,
        reflow_notes: List[str],
        body_pt_used: Optional[float],
    ) -> None:
        out_idx = len(rendered_slides) + 1
        rec = {
            "slide_number": out_idx,
            "plan_id": base_spec.get("id", f"slide_{out_idx:02d}"),
            "source_slide_index": base_spec.get("source_slide_index"),
            "source_locator": base_spec.get("source_locator", "[NOT_REPORTED]"),
            "kind": kind,
            "title": title_str,
            "layout_index": chosen_layout["index"] if chosen_layout else 0,
            "layout_part": chosen_layout["part"] if chosen_layout else None,
            "layout_name": chosen_layout["name"] if chosen_layout else "Synthetic Layout",
            "placeholder_fallback": ph_fallback,
            "shapes": shapes,
            "tables": tables,
            "pictures": pictures,
            "notes": base_spec.get("notes") or "",
            "evidence_refs": base_spec.get("evidence_refs", []),
        }
        rendered_slides.append(rec)
        slide_diffs.append(
            {
                "output_slide": out_idx,
                "plan_id": rec["plan_id"],
                "source_slide_index": rec["source_slide_index"],
                "source_locator": rec["source_locator"],
                "kind": kind,
                "title": title_str,
                "template_layout_used": rec["layout_name"],
                "template_layout_part": rec["layout_part"],
                "placeholder_fallback": ph_fallback,
                "body_font_pt": body_pt_used,
                "table_count": len(tables),
                "image_count": len(pictures),
                "has_notes": bool(rec["notes"].strip()),
                "reflow_actions": reflow_notes,
            }
        )

    for spec in plan.get("slides", []):
        kind = spec.get("kind", "content")
        title_str = (spec.get("title") or "").strip()
        subtitle_str = (spec.get("subtitle") or "").strip()
        bullets = [
            {"text": b["text"].strip(), "level": int(b.get("level", 0))}
            if isinstance(b, dict)
            else {"text": str(b).strip(), "level": 0}
            for b in (spec.get("bullets") or [])
            if (b.get("text", "").strip() if isinstance(b, dict) else str(b).strip())
        ]
        spec_tables = spec.get("tables") or []
        spec_images = spec.get("images") or []
        locator = spec.get("source_locator", "[NOT_REPORTED]")

        if kind == "title":
            chosen_layout, ph_fb = choose_template_layout(layouts, "title")
            if ph_fb and layouts:
                uncertainty_events.append(
                    {"tag": "[PLACEHOLDER_FALLBACK]", "slide": spec.get("id"), "detail": "No dedicated Title Slide layout; used safe-zone cover layout."}
                )
            cover_left = default_safe["left_in"] + 0.25
            cover_w = round(default_safe["width_in"] - 0.5, 4)
            cover_title_box = {
                "left_in": cover_left,
                "top_in": round(slide_h * 0.25, 4),
                "width_in": cover_w,
                "height_in": 1.65,
            }
            c_pt = choose_title_font_pt(title_str, cover_title_box, cover_ladder)
            sub_box = {
                "left_in": cover_left,
                "top_in": round(cover_title_box["top_in"] + cover_title_box["height_in"] + 0.25, 4),
                "width_in": cover_w,
                "height_in": 1.60,
            }
            shapes = [
                {
                    "role": "title",
                    "ph_type": "ctrTitle",
                    "bbox": cover_title_box,
                    "paragraphs": [{"text": title_str, "level": 0, "bullet": False}],
                    "font_latin": major_latin,
                    "font_ea": major_ea,
                    "font_pt": c_pt,
                    "bold": True,
                    "color": title_color,
                    "align": "l",
                }
            ]
            if subtitle_str:
                sub_paras = [{"text": ln.strip(), "level": 0, "bullet": False} for ln in subtitle_str.splitlines() if ln.strip()]
                shapes.append(
                    {
                        "role": "subtitle",
                        "ph_type": "subTitle",
                        "bbox": sub_box,
                        "paragraphs": sub_paras,
                        "font_latin": minor_latin,
                        "font_ea": minor_ea,
                        "font_pt": 18.0,
                        "bold": False,
                        "color": body_color,
                        "align": "l",
                    }
                )
            emit_slide(spec, "title", title_str, subtitle_str, shapes, [], [], chosen_layout, ph_fb, ["cover_safe_zone_aligned"], 18.0)
            continue

        if kind == "section":
            chosen_layout, ph_fb = choose_template_layout(layouts, "section")
            sec_box = {
                "left_in": default_safe["left_in"] + 0.2,
                "top_in": round(slide_h * 0.34, 4),
                "width_in": round(default_safe["width_in"] - 0.4, 4),
                "height_in": 1.35,
            }
            s_pt = choose_title_font_pt(title_str, sec_box, [32, 28, 24])
            shapes = [
                {
                    "role": "title",
                    "ph_type": "title",
                    "bbox": sec_box,
                    "paragraphs": [{"text": title_str, "level": 0, "bullet": False}],
                    "font_latin": major_latin,
                    "font_ea": major_ea,
                    "font_pt": s_pt,
                    "bold": True,
                    "color": title_color,
                    "align": "l",
                }
            ]
            if subtitle_str:
                shapes.append(
                    {
                        "role": "subtitle",
                        "ph_type": None,
                        "bbox": {
                            "left_in": sec_box["left_in"],
                            "top_in": round(sec_box["top_in"] + sec_box["height_in"] + 0.18, 4),
                            "width_in": sec_box["width_in"],
                            "height_in": 0.9,
                        },
                        "paragraphs": [{"text": subtitle_str, "level": 0, "bullet": False}],
                        "font_latin": minor_latin,
                        "font_ea": minor_ea,
                        "font_pt": 16.0,
                        "bold": False,
                        "color": muted_color,
                        "align": "l",
                    }
                )
            emit_slide(spec, "section", title_str, subtitle_str, shapes, [], [], chosen_layout, ph_fb, ["section_divider_aligned"], 16.0)
            continue

        # Standard content / table / figure_text / figure_only slide
        t_pt = choose_title_font_pt(title_str, canonical_title_box, title_ladder)
        base_title_shape = {
            "role": "title",
            "ph_type": "title",
            "bbox": copy.deepcopy(canonical_title_box),
            "paragraphs": [{"text": title_str, "level": 0, "bullet": False}],
            "font_latin": major_latin,
            "font_ea": major_ea,
            "font_pt": t_pt,
            "bold": True,
            "color": title_color,
            "align": "l",
        }

        # Case A: Slide with Figure(s)
        if spec_images:
            chosen_layout, ph_fb = choose_template_layout(layouts, "figure_text" if bullets else "figure_only")
            reflow_notes = []
            shapes = [copy.deepcopy(base_title_shape)]
            pictures: List[Dict[str, Any]] = []
            tables_out: List[Dict[str, Any]] = []
            body_pt = 16.0

            im_spec = spec_images[0]
            im_path = Path(im_spec["path"]) if im_spec.get("path") else None
            caption = (im_spec.get("caption") or "").strip()

            if bullets:
                gap = 0.35
                left_w = round(canonical_content_box["width_in"] * 0.46, 4)
                right_w = round(canonical_content_box["width_in"] - left_w - gap, 4)
                text_box = {
                    "left_in": canonical_content_box["left_in"],
                    "top_in": canonical_content_box["top_in"],
                    "width_in": left_w,
                    "height_in": canonical_content_box["height_in"],
                }
                fig_zone = {
                    "left_in": round(canonical_content_box["left_in"] + left_w + gap, 4),
                    "top_in": canonical_content_box["top_in"],
                    "width_in": right_w,
                    "height_in": canonical_content_box["height_in"],
                }
                # Pick readable body pt
                chosen_pt = float(body_ladder[-1])
                for cand in body_ladder:
                    if estimate_bullets_height_in(bullets, text_box["width_in"], float(cand)) <= text_box["height_in"]:
                        chosen_pt = float(cand)
                        break
                body_pt = chosen_pt
                shapes.append(
                    {
                        "role": "body",
                        "ph_type": "body",
                        "bbox": text_box,
                        "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in bullets],
                        "font_latin": minor_latin,
                        "font_ea": minor_ea,
                        "font_pt": body_pt,
                        "bold": False,
                        "color": body_color,
                        "align": "l",
                    }
                )
                reflow_notes.append(f"two_column_figure_text_split(46/50)_at_{body_pt}pt")
            else:
                fig_zone = copy.deepcopy(canonical_content_box)
                reflow_notes.append("full_safe_zone_figure")

            cap_h = 0.44 if caption else 0.0
            avail_fig_h = max(1.2, round(fig_zone["height_in"] - cap_h - (0.10 if caption else 0.0), 4))
            avail_fig_w = fig_zone["width_in"]

            if im_path and im_path.is_file():
                w_px, h_px, fmt = parse_image_size(im_path)
                if w_px and h_px:
                    scale = min(avail_fig_w / float(w_px), avail_fig_h / float(h_px))
                    disp_w = round(w_px * scale, 4)
                    disp_h = round(h_px * scale, 4)
                    disp_left = round(fig_zone["left_in"] + (avail_fig_w - disp_w) / 2.0, 4)
                    disp_top = round(fig_zone["top_in"] + (avail_fig_h - disp_h) / 2.0, 4)
                    pictures.append(
                        {
                            "path": str(im_path),
                            "format": fmt,
                            "natural_px": [w_px, h_px],
                            "bbox": {
                                "left_in": disp_left,
                                "top_in": disp_top,
                                "width_in": disp_w,
                                "height_in": disp_h,
                            },
                            "aspect_ratio_natural": round(w_px / h_px, 4),
                            "aspect_ratio_displayed": round(disp_w / disp_h, 4),
                            "caption": caption,
                        }
                    )
                    reflow_notes.append(f"aspect_locked_image({w_px}x{h_px}->{disp_w:.2f}x{disp_h:.2f}in)")
                    if caption:
                        shapes.append(
                            {
                                "role": "caption",
                                "ph_type": None,
                                "bbox": {
                                    "left_in": fig_zone["left_in"],
                                    "top_in": round(disp_top + disp_h + 0.08, 4),
                                    "width_in": fig_zone["width_in"],
                                    "height_in": cap_h,
                                },
                                "paragraphs": [{"text": caption, "level": 0, "bullet": False}],
                                "font_latin": minor_latin,
                                "font_ea": minor_ea,
                                "font_pt": 11.5,
                                "bold": False,
                                "color": muted_color,
                                "align": "ctr",
                            }
                        )
                else:
                    im_path = None
            if not im_path or not im_path.is_file():
                uncertainty_events.append(
                    {"tag": "[IMAGE_MISSING]", "slide": spec.get("id"), "detail": f"Referenced image missing or unreadable: {im_spec.get('path')}"}
                )
                shapes.append(
                    {
                        "role": "placeholder_card",
                        "ph_type": None,
                        "bbox": fig_zone,
                        "fill_color": lt2,
                        "border_color": accent2,
                        "paragraphs": [
                            {"text": f"[IMAGE_MISSING] {Path(str(im_spec.get('path', 'unknown'))).name}", "level": 0, "bullet": False},
                            {"text": caption or "Source figure asset not found in /input.", "level": 0, "bullet": False},
                        ],
                        "font_latin": minor_latin,
                        "font_ea": minor_ea,
                        "font_pt": 14.0,
                        "bold": False,
                        "color": body_color,
                        "align": "ctr",
                    }
                )
                reflow_notes.append("image_missing_honest_card")

            emit_slide(spec, kind, title_str, subtitle_str, shapes, tables_out, pictures, chosen_layout, ph_fb, reflow_notes, body_pt)
            continue

        # Case B: Slide with Native Table(s)
        if spec_tables:
            chosen_layout, ph_fb = choose_template_layout(layouts, "table")
            reflow_notes = []
            shapes = [copy.deepcopy(base_title_shape)]
            rows = spec_tables[0]
            body_pt = 15.0

            # Decide stacked vs side-by-side layout
            tbl_box = copy.deepcopy(canonical_content_box)
            if bullets:
                # Estimate compact bullets on top
                chosen_b_pt = 15.0
                for cand in [16.0, 15.0, 14.0]:
                    bh = estimate_bullets_height_in(bullets, canonical_content_box["width_in"], cand, para_gap_in=0.06)
                    if bh <= canonical_content_box["height_in"] * 0.42:
                        chosen_b_pt = cand
                        break
                bh = min(
                    round(canonical_content_box["height_in"] * 0.42, 4),
                    round(estimate_bullets_height_in(bullets, canonical_content_box["width_in"], chosen_b_pt, para_gap_in=0.06) + 0.08, 4),
                )
                body_pt = chosen_b_pt
                shapes.append(
                    {
                        "role": "body",
                        "ph_type": "body",
                        "bbox": {
                            "left_in": canonical_content_box["left_in"],
                            "top_in": canonical_content_box["top_in"],
                            "width_in": canonical_content_box["width_in"],
                            "height_in": bh,
                        },
                        "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in bullets],
                        "font_latin": minor_latin,
                        "font_ea": minor_ea,
                        "font_pt": body_pt,
                        "bold": False,
                        "color": body_color,
                        "align": "l",
                    }
                )
                tbl_top = round(canonical_content_box["top_in"] + bh + 0.16, 4)
                tbl_box = {
                    "left_in": canonical_content_box["left_in"],
                    "top_in": tbl_top,
                    "width_in": canonical_content_box["width_in"],
                    "height_in": round(max(1.5, canonical_content_box["top_in"] + canonical_content_box["height_in"] - tbl_top), 4),
                }
                reflow_notes.append(f"bullets_above_table_stack(bullets={bh:.2f}in)")

            chosen_tbl_pt = float(table_ladder[-1])
            chosen_row_hs: List[float] = []
            for tcand in table_ladder:
                th, rhs = estimate_table_height_in(rows, tbl_box["width_in"], float(tcand))
                if th <= tbl_box["height_in"]:
                    chosen_tbl_pt = float(tcand)
                    chosen_row_hs = rhs
                    break
            if not chosen_row_hs:
                th, rhs = estimate_table_height_in(rows, tbl_box["width_in"], chosen_tbl_pt)
                scale_r = min(1.0, tbl_box["height_in"] / max(th, 0.1))
                chosen_row_hs = [round(max(0.28, r * scale_r), 4) for r in rhs]
            actual_tbl_h = round(min(tbl_box["height_in"], sum(chosen_row_hs)), 4)
            tbl_box["height_in"] = actual_tbl_h
            reflow_notes.append(f"native_table_styled_{len(rows)}x{max(len(r) for r in rows)}_at_{chosen_tbl_pt}pt")

            tables_out = [
                {
                    "bbox": tbl_box,
                    "rows": rows,
                    "row_heights_in": chosen_row_hs,
                    "font_latin": minor_latin,
                    "font_ea": minor_ea,
                    "header_font_pt": min(14.0, chosen_tbl_pt + 1.0),
                    "cell_font_pt": chosen_tbl_pt,
                    "header_fill": f"#{hex_no_hash(accent1)}",
                    "header_text_color": tbl_hdr_text,
                    "row_fill_even": f"#{hex_no_hash(bg_hex)}",
                    "row_fill_odd": f"#{hex_no_hash(lt2)}",
                    "cell_text_color": body_color,
                    "border_color": "#CBD5E1",
                }
            ]
            emit_slide(spec, "table", title_str, subtitle_str, shapes, tables_out, [], chosen_layout, ph_fb, reflow_notes, body_pt)
            continue

        # Case C: Standard Text/Bullets Slide with 1-col -> 2-col -> Auto-Split Reflow!
        chosen_pt: Optional[float] = None
        for cand in body_ladder:
            if estimate_bullets_height_in(bullets, canonical_content_box["width_in"], float(cand)) <= canonical_content_box["height_in"]:
                chosen_pt = float(cand)
                break

        if chosen_pt is not None:
            chosen_layout, ph_fb = choose_template_layout(layouts, "content")
            shapes = [
                copy.deepcopy(base_title_shape),
                {
                    "role": "body",
                    "ph_type": "body",
                    "bbox": copy.deepcopy(canonical_content_box),
                    "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in bullets],
                    "font_latin": minor_latin,
                    "font_ea": minor_ea,
                    "font_pt": chosen_pt,
                    "bold": False,
                    "color": body_color,
                    "align": "l",
                },
            ]
            emit_slide(spec, "content", title_str, subtitle_str, shapes, [], [], chosen_layout, ph_fb, [f"single_column_reflow_{chosen_pt}pt"], chosen_pt)
            continue

        # Try 2-column widescreen reflow before splitting
        two_col_ok = False
        if slide_w >= 11.2 and len(bullets) >= 4:
            gap = 0.36
            col_w = round((canonical_content_box["width_in"] - gap) / 2.0, 4)
            mid = (len(bullets) + 1) // 2
            left_b, right_b = bullets[:mid], bullets[mid:]
            for cand in [16.0, 15.0, 14.0]:
                lh = estimate_bullets_height_in(left_b, col_w, cand)
                rh = estimate_bullets_height_in(right_b, col_w, cand)
                if lh <= canonical_content_box["height_in"] and rh <= canonical_content_box["height_in"]:
                    chosen_layout, ph_fb = choose_template_layout(layouts, "two_column")
                    shapes = [
                        copy.deepcopy(base_title_shape),
                        {
                            "role": "body_left",
                            "ph_type": "body",
                            "bbox": {
                                "left_in": canonical_content_box["left_in"],
                                "top_in": canonical_content_box["top_in"],
                                "width_in": col_w,
                                "height_in": canonical_content_box["height_in"],
                            },
                            "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in left_b],
                            "font_latin": minor_latin,
                            "font_ea": minor_ea,
                            "font_pt": cand,
                            "bold": False,
                            "color": body_color,
                            "align": "l",
                        },
                        {
                            "role": "body_right",
                            "ph_type": None,
                            "bbox": {
                                "left_in": round(canonical_content_box["left_in"] + col_w + gap, 4),
                                "top_in": canonical_content_box["top_in"],
                                "width_in": col_w,
                                "height_in": canonical_content_box["height_in"],
                            },
                            "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in right_b],
                            "font_latin": minor_latin,
                            "font_ea": minor_ea,
                            "font_pt": cand,
                            "bold": False,
                            "color": body_color,
                            "align": "l",
                        },
                    ]
                    emit_slide(spec, "two_column", title_str, subtitle_str, shapes, [], [], chosen_layout, ph_fb, [f"widescreen_two_column_reflow_{cand}pt"], cand)
                    two_col_ok = True
                    break

        if two_col_ok:
            continue

        # Overflow Auto-Split at >= 14pt (NEVER shrink below 14pt!)
        pages = split_bullets_to_fit(bullets, canonical_content_box["width_in"], canonical_content_box["height_in"], min_pt=14.0)
        chosen_layout, ph_fb = choose_template_layout(layouts, "content")
        uncertainty_events.append(
            {
                "tag": "[SLIDE_SPLIT_OVERFLOW]",
                "slide": spec.get("id"),
                "detail": f"Slide '{title_str}' exceeded safe-zone capacity at 14pt; auto-split into {len(pages)} slides with 100% content conservation.",
            }
        )
        for p_idx, p_bullets in enumerate(pages, start=1):
            p_title = f"{title_str} ({p_idx}/{len(pages)})" if len(pages) > 1 else title_str
            pt_t = choose_title_font_pt(p_title, canonical_title_box, title_ladder)
            p_title_shape = copy.deepcopy(base_title_shape)
            p_title_shape["paragraphs"] = [{"text": p_title, "level": 0, "bullet": False}]
            p_title_shape["font_pt"] = pt_t
            shapes = [
                p_title_shape,
                {
                    "role": "body",
                    "ph_type": "body",
                    "bbox": copy.deepcopy(canonical_content_box),
                    "paragraphs": [{"text": b["text"], "level": b["level"], "bullet": True} for b in p_bullets],
                    "font_latin": minor_latin,
                    "font_ea": minor_ea,
                    "font_pt": 14.0,
                    "bold": False,
                    "color": body_color,
                    "align": "l",
                },
            ]
            emit_slide(spec, "content", p_title, subtitle_str, shapes, [], [], chosen_layout, ph_fb, [f"auto_split_part_{p_idx}_of_{len(pages)}_at_14pt"], 14.0)

    # Inject uniform footer + source evidence tag + slide number on ALL non-cover slides
    total_slides = len(rendered_slides)
    for sl in rendered_slides:
        if sl["kind"] == "title":
            continue
        loc_short = sl["source_locator"]
        f_str = f"{footer_text_global}  |  Source: {loc_short}"
        sl["shapes"].append(
            {
                "role": "footer",
                "ph_type": None,
                "bbox": copy.deepcopy(footer_box),
                "paragraphs": [{"text": f_str, "level": 0, "bullet": False}],
                "font_latin": minor_latin,
                "font_ea": minor_ea,
                "font_pt": 9.5,
                "bold": False,
                "color": footer_color,
                "align": "l",
            }
        )
        sl["shapes"].append(
            {
                "role": "slide_number",
                "ph_type": None,
                "bbox": copy.deepcopy(num_box),
                "paragraphs": [{"text": f"{sl['slide_number']} / {total_slides}", "level": 0, "bullet": False}],
                "font_latin": minor_latin,
                "font_ea": minor_ea,
                "font_pt": 9.5,
                "bold": True,
                "color": footer_color,
                "align": "r",
            }
        )

    meta = {
        "slide_w_in": slide_w,
        "slide_h_in": slide_h,
        "width_emu": int(tmpl.get("width_emu", in_to_emu(slide_w))),
        "height_emu": int(tmpl.get("height_emu", in_to_emu(slide_h))),
        "aspect_ratio_label": tmpl.get("aspect_ratio_label", "16:9"),
        "bg_hex": f"#{hex_no_hash(bg_hex)}",
        "colors": colors,
        "resolved_colors": {
            "title": title_color,
            "body": body_color,
            "muted": muted_color,
            "footer": footer_color,
            "accent1": f"#{hex_no_hash(accent1)}",
            "accent2": f"#{hex_no_hash(accent2)}",
            "lt2": f"#{hex_no_hash(lt2)}",
        },
        "wcag_checks": {
            "title_vs_bg_contrast": title_contrast,
            "title_adjusted_for_wcag": title_adjusted,
            "body_vs_bg_contrast": body_contrast,
            "body_adjusted_for_wcag": body_adjusted,
            "muted_vs_bg_contrast": muted_contrast,
            "table_header_contrast": tbl_hdr_contrast,
        },
        "resolved_fonts": {
            "major_latin": major_latin,
            "minor_latin": minor_latin,
            "major_ea": major_ea,
            "minor_ea": minor_ea,
        },
        "canonical_title_box": canonical_title_box,
        "canonical_content_box": canonical_content_box,
        "footer_box": footer_box,
        "slide_diffs": slide_diffs,
        "uncertainty_events": uncertainty_events,
    }
    return rendered_slides, meta


# ---------- Pure-Stdlib OOXML Package Builder (Inherits Real Template Masters & Layouts!) ----------

def build_shape_xml(shape: Dict[str, Any], sp_id: int) -> str:
    b = shape["bbox"]
    x, y, cx, cy = in_to_emu(b["left_in"]), in_to_emu(b["top_in"]), in_to_emu(b["width_in"]), in_to_emu(b["height_in"])
    name = xml_escape(f"{shape['role']}_{sp_id}")
    ph_xml = ""
    if shape.get("ph_type"):
        ph_xml = f'<p:ph type="{xml_escape(shape["ph_type"])}"/>'

    fill_xml = "<a:noFill/>"
    if shape.get("fill_color"):
        fill_xml = f'<a:solidFill><a:srgbClr val="{hex_no_hash(shape["fill_color"])}"/></a:solidFill>'
    ln_xml = ""
    if shape.get("border_color"):
        ln_xml = f'<a:ln w="12700"><a:solidFill><a:srgbClr val="{hex_no_hash(shape["border_color"])}"/></a:solidFill></a:ln>'

    sz = int(round(float(shape["font_pt"]) * 100))
    bold_attr = ' b="1"' if shape.get("bold") else ' b="0"'
    color_val = hex_no_hash(shape["color"])
    f_lat = xml_escape(shape["font_latin"])
    f_ea = xml_escape(shape["font_ea"])
    algn = shape.get("align", "l")

    p_xml_parts: List[str] = []
    for p in shape.get("paragraphs", []):
        lvl = int(p.get("level", 0))
        is_bullet = bool(p.get("bullet"))
        txt = p.get("text", "")
        if is_bullet:
            marL = 228600 + lvl * 228600
            indent = -171450
            bu_char = "•" if lvl == 0 else "▪"
            ppr = (
                f'<a:pPr lvl="{lvl}" marL="{marL}" indent="{indent}" algn="{algn}">'
                f'<a:lnSpc><a:spcPct val="120000"/></a:lnSpc>'
                f'<a:spcAft><a:spcPts val="600"/></a:spcAft>'
                f'<a:buClr><a:srgbClr val="{color_val}"/></a:buClr>'
                f'<a:buChar char="{bu_char}"/>'
                f"</a:pPr>"
            )
        else:
            ppr = (
                f'<a:pPr lvl="{lvl}" algn="{algn}">'
                f'<a:lnSpc><a:spcPct val="115000"/></a:lnSpc>'
                f'<a:buNone/>'
                f"</a:pPr>"
            )
        p_xml_parts.append(
            f"<a:p>{ppr}"
            f'<a:r><a:rPr lang="en-US" sz="{sz}"{bold_attr} dirty="0">'
            f'<a:solidFill><a:srgbClr val="{color_val}"/></a:solidFill>'
            f'<a:latin typeface="{f_lat}"/><a:ea typeface="{f_ea}"/><a:cs typeface="{f_lat}"/>'
            f"</a:rPr><a:t>{xml_escape(txt)}</a:t></a:r>"
            f"</a:p>"
        )

    cnv_sp_pr = '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>' if ph_xml else '<p:cNvSpPr txBox="1"/>'
    return (
        f"<p:sp>"
        f'<p:nvSpPr><p:cNvPr id="{sp_id}" name="{name}"/>{cnv_sp_pr}<p:nvPr>{ph_xml}</p:nvPr></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill_xml}{ln_xml}</p:spPr>'
        f'<p:txBody><a:bodyPr wrap="square" lIns="72000" tIns="45000" rIns="72000" bIns="45000" anchor="t"/>'
        f"<a:lstStyle/>{''.join(p_xml_parts)}</p:txBody>"
        f"</p:sp>"
    )


def build_table_xml(tbl: Dict[str, Any], sp_id: int) -> str:
    b = tbl["bbox"]
    x, y, cx, cy = in_to_emu(b["left_in"]), in_to_emu(b["top_in"]), in_to_emu(b["width_in"]), in_to_emu(b["height_in"])
    rows = tbl["rows"]
    ncols = max(len(r) for r in rows) if rows else 1
    col_w_emu = cx // max(ncols, 1)
    grid_cols = "".join(f'<a:gridCol w="{col_w_emu}"/>' for _ in range(ncols))

    f_lat = xml_escape(tbl["font_latin"])
    f_ea = xml_escape(tbl["font_ea"])
    border_hex = hex_no_hash(tbl["border_color"], "CBD5E1")
    ln_spec = (
        f'<a:ln w="9525"><a:solidFill><a:srgbClr val="{border_hex}"/></a:solidFill></a:ln>'
    )
    borders_xml = f"<a:lnL w=\"9525\"><a:solidFill><a:srgbClr val=\"{border_hex}\"/></a:solidFill></a:lnL>" \
                  f"<a:lnR w=\"9525\"><a:solidFill><a:srgbClr val=\"{border_hex}\"/></a:solidFill></a:lnR>" \
                  f"<a:lnT w=\"9525\"><a:solidFill><a:srgbClr val=\"{border_hex}\"/></a:solidFill></a:lnT>" \
                  f"<a:lnB w=\"9525\"><a:solidFill><a:srgbClr val=\"{border_hex}\"/></a:solidFill></a:lnB>"

    tr_parts: List[str] = []
    row_hs = tbl.get("row_heights_in") or [b["height_in"] / max(len(rows), 1)] * len(rows)
    for r_i, row in enumerate(rows):
        rh_emu = in_to_emu(row_hs[r_i] if r_i < len(row_hs) else 0.4)
        is_hdr = r_i == 0
        bg_hex = hex_no_hash(tbl["header_fill"] if is_hdr else (tbl["row_fill_odd"] if r_i % 2 == 1 else tbl["row_fill_even"]))
        fg_hex = hex_no_hash(tbl["header_text_color"] if is_hdr else tbl["cell_text_color"])
        sz = int(round(float(tbl["header_font_pt"] if is_hdr else tbl["cell_font_pt"]) * 100))
        b_attr = ' b="1"' if is_hdr else ' b="0"'
        tc_parts: List[str] = []
        for c_i in range(ncols):
            val = str(row[c_i]) if c_i < len(row) else ""
            tc_parts.append(
                f"<a:tc>"
                f"<a:txBody><a:bodyPr/><a:lstStyle/>"
                f'<a:p><a:pPr algn="l"/><a:r><a:rPr lang="en-US" sz="{sz}"{b_attr} dirty="0">'
                f'<a:solidFill><a:srgbClr val="{fg_hex}"/></a:solidFill>'
                f'<a:latin typeface="{f_lat}"/><a:ea typeface="{f_ea}"/><a:cs typeface="{f_lat}"/>'
                f"</a:rPr><a:t>{xml_escape(val)}</a:t></a:r></a:p>"
                f"</a:txBody>"
                f'<a:tcPr marL="68580" marR="68580" marT="45720" marB="45720" anchor="ctr">'
                f"{borders_xml}"
                f'<a:solidFill><a:srgbClr val="{bg_hex}"/></a:solidFill>'
                f"</a:tcPr>"
                f"</a:tc>"
            )
        tr_parts.append(f'<a:tr h="{rh_emu}">{"".join(tc_parts)}</a:tr>')

    return (
        f"<p:graphicFrame>"
        f'<p:nvGraphicFramePr><p:cNvPr id="{sp_id}" name="Table_{sp_id}"/>'
        f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
        f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></p:xfrm>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid_cols}</a:tblGrid>{"".join(tr_parts)}</a:tbl>'
        f"</a:graphicData></a:graphic>"
        f"</p:graphicFrame>"
    )


def build_picture_xml(pic: Dict[str, Any], sp_id: int, rel_id: str) -> str:
    b = pic["bbox"]
    x, y, cx, cy = in_to_emu(b["left_in"]), in_to_emu(b["top_in"]), in_to_emu(b["width_in"]), in_to_emu(b["height_in"])
    descr = xml_escape(pic.get("caption") or f"Figure_{sp_id}")
    return (
        f"<p:pic>"
        f'<p:nvPicPr><p:cNvPr id="{sp_id}" name="Picture_{sp_id}" descr="{descr}"/>'
        f'<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f"</p:pic>"
    )


def build_notes_xml(notes_text: str, slide_num: int) -> str:
    paras = []
    for ln in (notes_text or "").splitlines() or [""]:
        paras.append(f'<a:p><a:r><a:rPr lang="en-US" sz="1200"/><a:t>{xml_escape(ln)}</a:t></a:r></a:p>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
        f"<p:txBody><a:bodyPr/><a:lstStyle/>{''.join(paras)}</p:txBody></p:sp>"
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Slide Number"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="sldNum" idx="10"/></p:nvPr></p:nvSpPr><p:spPr/>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{slide_num}</a:t></a:r></a:p></p:txBody></p:sp>'
        "</p:spTree></p:cSld></p:notes>"
    )


def build_synthetic_template_parts(meta: Dict[str, Any]) -> Dict[str, bytes]:
    """Creates a clean, standards-compliant OOXML master + 3 layouts + theme1.xml when no template file was supplied."""
    w_emu, h_emu = meta["width_emu"], meta["height_emu"]
    c = meta["colors"]
    f = meta["resolved_fonts"]

    def clr(k: str, default: str) -> str:
        return hex_no_hash(c.get(k, default), default)

    theme_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="AcademicPresetTheme">'
        "<a:themeElements>"
        '<a:clrScheme name="AcademicPalette">'
        f'<a:dk1><a:srgbClr val="{clr("dk1", "1B2A4A")}"/></a:dk1>'
        f'<a:lt1><a:srgbClr val="{clr("lt1", "FFFFFF")}"/></a:lt1>'
        f'<a:dk2><a:srgbClr val="{clr("dk2", "334155")}"/></a:dk2>'
        f'<a:lt2><a:srgbClr val="{clr("lt2", "F4F6FA")}"/></a:lt2>'
        f'<a:accent1><a:srgbClr val="{clr("accent1", "1B365D")}"/></a:accent1>'
        f'<a:accent2><a:srgbClr val="{clr("accent2", "C8102E")}"/></a:accent2>'
        f'<a:accent3><a:srgbClr val="{clr("accent3", "2E6F95")}"/></a:accent3>'
        f'<a:accent4><a:srgbClr val="{clr("accent4", "4A7C59")}"/></a:accent4>'
        f'<a:accent5><a:srgbClr val="{clr("accent5", "B45309")}"/></a:accent5>'
        f'<a:accent6><a:srgbClr val="{clr("accent6", "64748B")}"/></a:accent6>'
        f'<a:hlink><a:srgbClr val="{clr("hlink", "1D4ED8")}"/></a:hlink>'
        f'<a:folHlink><a:srgbClr val="{clr("folHlink", "6D28D9")}"/></a:folHlink>'
        "</a:clrScheme>"
        '<a:fontScheme name="AcademicFonts">'
        f'<a:majorFont><a:latin typeface="{xml_escape(f["major_latin"])}"/><a:ea typeface="{xml_escape(f["major_ea"])}"/><a:cs typeface="{xml_escape(f["major_latin"])}"/></a:majorFont>'
        f'<a:minorFont><a:latin typeface="{xml_escape(f["minor_latin"])}"/><a:ea typeface="{xml_escape(f["minor_ea"])}"/><a:cs typeface="{xml_escape(f["minor_latin"])}"/></a:minorFont>'
        "</a:fontScheme>"
        '<a:fmtScheme name="AcademicFmt"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
        "</a:themeElements></a:theme>"
    )

    bg_hex = hex_no_hash(meta["bg_hex"], "FFFFFF")
    acc1 = clr("accent1", "1B365D")
    acc2 = clr("accent2", "C8102E")
    top_bar_h = in_to_emu(0.10)
    footer_rule_y = h_emu - in_to_emu(0.52)

    master_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        "<p:cSld>"
        f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg_hex}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        "<p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Top Accent Bar"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{w_emu}" cy="{top_bar_h}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="{acc1}"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="Footer Divider"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{in_to_emu(0.65)}" y="{footer_rule_y}"/><a:ext cx="{w_emu - in_to_emu(1.30)}" cy="18000"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="{acc2}"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>'
        "</p:spTree></p:cSld>"
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst>'
        '<p:sldLayoutId id="2147483649" r:id="rId1"/>'
        '<p:sldLayoutId id="2147483650" r:id="rId2"/>'
        '<p:sldLayoutId id="2147483651" r:id="rId3"/>'
        "</p:sldLayoutIdLst></p:sldMaster>"
    )

    master_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        "</Relationships>"
    )

    def make_layout(ltype: str, lname: str, ph_xml: str) -> str:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            f'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="{ltype}" preserve="1">'
            f'<p:cSld name="{lname}"><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            f"{ph_xml}</p:spTree></p:cSld></p:sldLayout>"
        )

    l_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        "</Relationships>"
    )

    l1 = make_layout("title", "Title Slide", "")
    l2 = make_layout("obj", "Title and Content", "")
    l3 = make_layout("twoObj", "Two Content", "")

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        "</Relationships>"
    )

    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        "<p:sldIdLst/>"
        f'<p:sldSz cx="{w_emu}" cy="{h_emu}"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )

    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>'
        "</Relationships>"
    )

    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="jpg" ContentType="image/jpeg"/>'
        '<Default Extension="jpeg" ContentType="image/jpeg"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout3.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        "</Types>"
    )

    return {
        "_rels/.rels": root_rels.encode("utf-8"),
        "[Content_Types].xml": ct_xml.encode("utf-8"),
        "ppt/presentation.xml": pres_xml.encode("utf-8"),
        "ppt/_rels/presentation.xml.rels": pres_rels.encode("utf-8"),
        "ppt/theme/theme1.xml": theme_xml.encode("utf-8"),
        "ppt/slideMasters/slideMaster1.xml": master_xml.encode("utf-8"),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": master_rels.encode("utf-8"),
        "ppt/slideLayouts/slideLayout1.xml": l1.encode("utf-8"),
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": l_rels.encode("utf-8"),
        "ppt/slideLayouts/slideLayout2.xml": l2.encode("utf-8"),
        "ppt/slideLayouts/_rels/slideLayout2.xml.rels": l_rels.encode("utf-8"),
        "ppt/slideLayouts/slideLayout3.xml": l3.encode("utf-8"),
        "ppt/slideLayouts/_rels/slideLayout3.xml.rels": l_rels.encode("utf-8"),
    }


def compile_pptx_stdlib_ooxml(
    rendered_slides: List[Dict[str, Any]],
    meta: Dict[str, Any],
    template_path: Optional[Path],
    out_pptx: Path,
) -> Dict[str, Any]:
    """
    Compiles a genuine editable OOXML .pptx inheriting ALL masters, layouts, themes,
    and media from template_path (if supplied), or from synthetic academic master/layouts.
    """
    ET.register_namespace("p", NS["p"])
    ET.register_namespace("a", NS["a"])
    ET.register_namespace("r", NS["r"])

    base_parts: Dict[str, bytes] = {}
    if template_path and template_path.is_file() and zipfile.is_zipfile(template_path):
        with zipfile.ZipFile(template_path, "r") as zf:
            for name in zf.namelist():
                # Strip sample slides and sample notes from template cleanly
                if re.match(r"^ppt/slides/.*", name) or re.match(r"^ppt/notesSlides/.*", name):
                    continue
                base_parts[name] = zf.read(name)
    else:
        base_parts = build_synthetic_template_parts(meta)

    available_layouts = sorted(
        n for n in base_parts if re.match(r"^ppt/slideLayouts/slideLayout\d+\.xml$", n)
    )
    default_layout_part = available_layouts[0] if available_layouts else "ppt/slideLayouts/slideLayout1.xml"

    # Parse presentation.xml and presentation.xml.rels
    pres_root = ET.fromstring(base_parts["ppt/presentation.xml"])
    pres_rels_root = ET.fromstring(base_parts["ppt/_rels/presentation.xml.rels"])

    # Remove old slide relationships from presentation.xml.rels
    existing_rids = set()
    for rel in list(pres_rels_root):
        rtype = rel.attrib.get("Type", "")
        if rtype.endswith("/slide") or rtype.endswith("/notesSlide"):
            pres_rels_root.remove(rel)
        else:
            existing_rids.add(rel.attrib.get("Id", ""))

    # Clear or create p:sldIdLst
    sld_id_lst = pres_root.find("p:sldIdLst", NS)
    if sld_id_lst is None:
        sld_id_lst = ET.SubElement(pres_root, f"{{{NS['p']}}}sldIdLst")
    else:
        for child in list(sld_id_lst):
            sld_id_lst.remove(child)

    # Ensure sldSz matches target dimensions
    sld_sz = pres_root.find("p:sldSz", NS)
    if sld_sz is None:
        sld_sz = ET.SubElement(pres_root, f"{{{NS['p']}}}sldSz")
    sld_sz.attrib["cx"] = str(meta["width_emu"])
    sld_sz.attrib["cy"] = str(meta["height_emu"])

    # Update [Content_Types].xml (convert .potx MIME -> .pptx MIME, drop old slide overrides)
    ct_root = ET.fromstring(base_parts["[Content_Types].xml"])
    ct_ns = NS["ct"]
    ET.register_namespace("", ct_ns)
    default_exts = set()
    for node in list(ct_root):
        tag_local = node.tag.split("}")[-1]
        if tag_local == "Default":
            default_exts.add(node.attrib.get("Extension", "").lower())
        elif tag_local == "Override":
            pname = node.attrib.get("PartName", "")
            ctype = node.attrib.get("ContentType", "")
            if "presentationml.template.main+xml" in ctype:
                node.attrib["ContentType"] = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
            if re.match(r"^/ppt/slides/slide\d+\.xml$", pname) or re.match(r"^/ppt/notesSlides/notesSlide\d+\.xml$", pname):
                ct_root.remove(node)

    def ensure_default_ext(ext: str, mime: str) -> None:
        ext_low = ext.lstrip(".").lower()
        if ext_low and ext_low not in default_exts:
            el = ET.SubElement(ct_root, f"{{{ct_ns}}}Default")
            el.attrib["Extension"] = ext_low
            el.attrib["ContentType"] = mime
            default_exts.add(ext_low)

    ensure_default_ext("png", "image/png")
    ensure_default_ext("jpg", "image/jpeg")
    ensure_default_ext("jpeg", "image/jpeg")
    ensure_default_ext("gif", "image/gif")
    ensure_default_ext("bmp", "image/bmp")

    new_parts: Dict[str, bytes] = {}
    rid_counter = 200
    slide_id_counter = 256
    img_counter = 0

    for sl in rendered_slides:
        s_num = sl["slide_number"]
        slide_part = f"ppt/slides/slide{s_num}.xml"
        slide_rels_part = f"ppt/slides/_rels/slide{s_num}.xml.rels"
        notes_part = f"ppt/notesSlides/notesSlide{s_num}.xml"
        notes_rels_part = f"ppt/notesSlides/_rels/notesSlide{s_num}.xml.rels"

        layout_part = sl.get("layout_part")
        if not layout_part or layout_part not in base_parts:
            if sl["kind"] == "title" and "ppt/slideLayouts/slideLayout1.xml" in base_parts:
                layout_part = "ppt/slideLayouts/slideLayout1.xml"
            elif sl["kind"] == "two_column" and "ppt/slideLayouts/slideLayout3.xml" in base_parts:
                layout_part = "ppt/slideLayouts/slideLayout3.xml"
            elif "ppt/slideLayouts/slideLayout2.xml" in base_parts:
                layout_part = "ppt/slideLayouts/slideLayout2.xml"
            else:
                layout_part = default_layout_part
        sl["layout_part"] = layout_part
        layout_rel_target = posixpath.relpath(layout_part, "ppt/slides")

        # Build slide XML shapes, tables, pictures
        sp_id = 10
        body_xml_fragments: List[str] = []
        slide_rels_entries = [
            f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="{xml_escape(layout_rel_target)}"/>',
            f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{s_num}.xml"/>',
        ]

        for sh in sl["shapes"]:
            body_xml_fragments.append(build_shape_xml(sh, sp_id))
            sp_id += 1
        for tb in sl["tables"]:
            body_xml_fragments.append(build_table_xml(tb, sp_id))
            sp_id += 1
        pic_rid_idx = 10
        for pic in sl["pictures"]:
            p_path = Path(pic["path"])
            if not p_path.is_file():
                continue
            img_counter += 1
            ext = p_path.suffix.lower() or f".{pic.get('format', 'png')}"
            media_name = f"adapted_img_{img_counter:03d}{ext}"
            media_part = f"ppt/media/{media_name}"
            new_parts[media_part] = p_path.read_bytes()
            rel_id = f"rId{pic_rid_idx}"
            pic_rid_idx += 1
            slide_rels_entries.append(
                f'<Relationship Id="{rel_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{media_name}"/>'
            )
            body_xml_fragments.append(build_picture_xml(pic, sp_id, rel_id))
            sp_id += 1

        slide_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree>"
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            f"{''.join(body_xml_fragments)}"
            "</p:spTree></p:cSld>"
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
            "</p:sld>"
        )
        slide_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(slide_rels_entries)}"
            "</Relationships>"
        )
        notes_xml = build_notes_xml(sl.get("notes", ""), s_num)
        notes_rels_entries = [
            f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{s_num}.xml"/>'
        ]
        if "ppt/notesMasters/notesMaster1.xml" in base_parts:
            notes_rels_entries.append(
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
            )
        notes_rels_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(notes_rels_entries)}"
            "</Relationships>"
        )

        new_parts[slide_part] = slide_xml.encode("utf-8")
        new_parts[slide_rels_part] = slide_rels_xml.encode("utf-8")
        new_parts[notes_part] = notes_xml.encode("utf-8")
        new_parts[notes_rels_part] = notes_rels_xml.encode("utf-8")

        # Register slide in presentation.xml + presentation.xml.rels + [Content_Types].xml
        while f"rId{rid_counter}" in existing_rids:
            rid_counter += 1
        s_rid = f"rId{rid_counter}"
        existing_rids.add(s_rid)
        rid_counter += 1

        rel_el = ET.SubElement(pres_rels_root, f"{{{NS['rel']}}}Relationship")
        rel_el.attrib["Id"] = s_rid
        rel_el.attrib["Type"] = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
        rel_el.attrib["Target"] = f"slides/slide{s_num}.xml"

        sid_el = ET.SubElement(sld_id_lst, f"{{{NS['p']}}}sldId")
        sid_el.attrib["id"] = str(slide_id_counter)
        sid_el.attrib[f"{{{NS['r']}}}id"] = s_rid
        slide_id_counter += 1

        ov_s = ET.SubElement(ct_root, f"{{{ct_ns}}}Override")
        ov_s.attrib["PartName"] = f"/{slide_part}"
        ov_s.attrib["ContentType"] = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"

        ov_n = ET.SubElement(ct_root, f"{{{ct_ns}}}Override")
        ov_n.attrib["PartName"] = f"/{notes_part}"
        ov_n.attrib["ContentType"] = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"

    ET.register_namespace("", NS["rel"])
    base_parts["ppt/presentation.xml"] = ET.tostring(pres_root, encoding="utf-8", xml_declaration=True)
    base_parts["ppt/_rels/presentation.xml.rels"] = ET.tostring(pres_rels_root, encoding="utf-8", xml_declaration=True)
    base_parts["[Content_Types].xml"] = ET.tostring(ct_root, encoding="utf-8", xml_declaration=True)
    base_parts.update(new_parts)

    out_pptx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_pptx, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for k in sorted(base_parts.keys()):
            zout.writestr(k, base_parts[k])

    return {"engine": "stdlib-ooxml", "slides_written": len(rendered_slides), "images_embedded": img_counter}


def compile_pptx_python_pptx(
    rendered_slides: List[Dict[str, Any]],
    meta: Dict[str, Any],
    template_path: Optional[Path],
    out_pptx: Path,
) -> Dict[str, Any]:
    """python-pptx accelerated compiler with safe .potx conversion and sample-slide cleanup."""
    from pptx import Presentation  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.text import PP_ALIGN  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore
    from pptx.oxml import parse_xml  # type: ignore

    tmp_clean = None
    try:
        if template_path and template_path.is_file() and zipfile.is_zipfile(template_path):
            # Convert .potx content type if needed before loading with python-pptx
            with zipfile.ZipFile(template_path, "r") as zin:
                ct_raw = zin.read("[Content_Types].xml").decode("utf-8", errors="replace")
                if "presentationml.template.main+xml" in ct_raw or template_path.suffix.lower() == ".potx":
                    fd, tmp_name = tempfile.mkstemp(suffix=".pptx")
                    os.close(fd)
                    tmp_clean = Path(tmp_name)
                    with zipfile.ZipFile(tmp_clean, "w", compression=zipfile.ZIP_DEFLATED) as zout:
                        for item in zin.infolist():
                            data = zin.read(item.filename)
                            if item.filename == "[Content_Types].xml":
                                data = ct_raw.replace(
                                    "presentationml.template.main+xml",
                                    "presentationml.presentation.main+xml",
                                ).encode("utf-8")
                            zout.writestr(item, data)
                    prs = Presentation(str(tmp_clean))
                else:
                    prs = Presentation(str(template_path))
            # Remove sample slides safely
            sld_id_lst = prs.slides._sldIdLst
            for sld_id in list(sld_id_lst):
                rId = sld_id.rId
                prs.part.drop_rel(rId)
                sld_id_lst.remove(sld_id)
        else:
            prs = Presentation()
            prs.slide_width = meta["width_emu"]
            prs.slide_height = meta["height_emu"]

        align_map = {"l": PP_ALIGN.LEFT, "ctr": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}

        def rgb(hx: str) -> Any:
            h = hex_no_hash(hx)
            return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

        img_count = 0
        for sl in rendered_slides:
            l_idx = sl.get("layout_index", 0)
            if l_idx >= len(prs.slide_layouts):
                l_idx = len(prs.slide_layouts) - 1
            slide = prs.slides.add_slide(prs.slide_layouts[l_idx])
            # Clear empty default placeholders so our calibrated safe-zone shapes never overlap template hints
            for ph in list(slide.placeholders):
                sp = ph._element
                sp.getparent().remove(sp)

            for sh in sl["shapes"]:
                b = sh["bbox"]
                tb = slide.shapes.add_textbox(Inches(b["left_in"]), Inches(b["top_in"]), Inches(b["width_in"]), Inches(b["height_in"]))
                tf = tb.text_frame
                tf.word_wrap = True
                for i, pdata in enumerate(sh["paragraphs"]):
                    p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    p.level = int(pdata.get("level", 0))
                    p.alignment = align_map.get(sh.get("align", "l"), PP_ALIGN.LEFT)
                    prefix = ("• " if p.level == 0 else "▪ ") if pdata.get("bullet") else ""
                    run = p.add_run()
                    run.text = prefix + pdata.get("text", "")
                    run.font.name = sh["font_latin"]
                    run.font.size = Pt(float(sh["font_pt"]))
                    run.font.bold = bool(sh.get("bold"))
                    run.font.color.rgb = rgb(sh["color"])
                    # Set East Asian font explicitly in rPr XML
                    rPr = run._r.get_or_add_rPr()
                    ea_el = parse_xml(f'<a:ea xmlns:a="{NS["a"]}" typeface="{xml_escape(sh["font_ea"])}"/>')
                    rPr.append(ea_el)

            for tbl_spec in sl["tables"]:
                b = tbl_spec["bbox"]
                rows = tbl_spec["rows"]
                nrows = len(rows)
                ncols = max(len(r) for r in rows) if rows else 1
                gshape = slide.shapes.add_table(nrows, ncols, Inches(b["left_in"]), Inches(b["top_in"]), Inches(b["width_in"]), Inches(b["height_in"]))
                tbl = gshape.table
                for r_i, row in enumerate(rows):
                    is_hdr = r_i == 0
                    for c_i in range(ncols):
                        cell = tbl.cell(r_i, c_i)
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = rgb(tbl_spec["header_fill"] if is_hdr else (tbl_spec["row_fill_odd"] if r_i % 2 == 1 else tbl_spec["row_fill_even"]))
                        p = cell.text_frame.paragraphs[0]
                        run = p.add_run()
                        run.text = str(row[c_i]) if c_i < len(row) else ""
                        run.font.name = tbl_spec["font_latin"]
                        run.font.size = Pt(float(tbl_spec["header_font_pt"] if is_hdr else tbl_spec["cell_font_pt"]))
                        run.font.bold = is_hdr
                        run.font.color.rgb = rgb(tbl_spec["header_text_color"] if is_hdr else tbl_spec["cell_text_color"])

            for pic in sl["pictures"]:
                p_path = Path(pic["path"])
                if p_path.is_file():
                    b = pic["bbox"]
                    slide.shapes.add_picture(str(p_path), Inches(b["left_in"]), Inches(b["top_in"]), width=Inches(b["width_in"]), height=Inches(b["height_in"]))
                    img_count += 1

            if sl.get("notes"):
                slide.notes_slide.notes_text_frame.text = sl["notes"]

        out_pptx.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(out_pptx))
        return {"engine": "python-pptx", "slides_written": len(rendered_slides), "images_embedded": img_count}
    finally:
        if tmp_clean and tmp_clean.exists():
            try:
                tmp_clean.unlink()
            except Exception:
                pass


# ---------- Dual-Tier PDF + Per-Slide PNG Renderer ----------

def render_with_libreoffice(out_pptx: Path, out_pdf: Path, preview_dir: Path) -> Tuple[bool, Dict[str, Any]]:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return False, {"reason": "soffice_not_found"}
    preview_dir.mkdir(parents=True, exist_ok=True)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        proc = subprocess.run(
            [soffice, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", td, str(out_pptx)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        gen_pdf = Path(td) / (out_pptx.stem + ".pdf")
        if proc.returncode != 0 or not gen_pdf.is_file() or gen_pdf.stat().st_size < 512:
            return False, {"reason": "soffice_convert_failed", "stderr": proc.stderr[:500]}
        shutil.copyfile(gen_pdf, out_pdf)

    # Convert PDF -> per-slide PNGs
    png_paths: List[str] = []
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        with tempfile.TemporaryDirectory() as ptd:
            prefix = str(Path(ptd) / "page")
            p2 = subprocess.run([pdftoppm, "-png", "-r", "150", str(out_pdf), prefix], capture_output=True, text=True, timeout=120)
            if p2.returncode == 0:
                generated = sorted(Path(ptd).glob("page-*.png"), key=lambda p: int(re.search(r"(\d+)\.png$", p.name).group(1)))
                for idx, gp in enumerate(generated, start=1):
                    dst = preview_dir / f"slide_{idx:02d}.png"
                    shutil.copyfile(gp, dst)
                    png_paths.append(str(dst))
    if not png_paths:
        try:
            import pymupdf  # type: ignore

            doc = pymupdf.open(str(out_pdf))
            for idx, page in enumerate(doc, start=1):
                pix = page.get_pixmap(dpi=150)
                dst = preview_dir / f"slide_{idx:02d}.png"
                pix.save(str(dst))
                png_paths.append(str(dst))
            doc.close()
        except Exception as e:
            return False, {"reason": f"pdf_to_png_failed: {e}"}

    return bool(png_paths), {
        "backend": "libreoffice_soffice",
        "pdf_path": str(out_pdf),
        "png_paths": png_paths,
        "warnings": proc.stderr.strip()[:400],
    }


def render_from_ooxml_matplotlib(out_pptx: Path, out_pdf: Path, preview_dir: Path) -> Tuple[bool, Dict[str, Any]]:
    """
    Independent OOXML-to-PDF/PNG vector renderer fallback.
    Parses the ACTUAL serialized .pptx ZIP XML (master, layouts, theme, slides, media)
    and renders per-slide PNGs + multi-page PDF via matplotlib.
    """
    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore
    from matplotlib.backends.backend_pdf import PdfPages  # type: ignore
    from matplotlib.patches import Rectangle  # type: ignore
    import matplotlib.font_manager as fm  # type: ignore

    # Pick CJK-safe sans-serif font stack available to matplotlib
    avail_names = {f.name for f in fm.fontManager.ttflist}
    preferred_stack = [
        "Microsoft YaHei",
        "SimHei",
        "Noto Sans CJK SC",
        "WenQuanYi Micro Hei",
        "PingFang SC",
        "DejaVu Sans",
        "Arial",
        "Liberation Sans",
    ]
    mpl_fonts = [f for f in preferred_stack if f in avail_names] or ["DejaVu Sans"]
    plt.rcParams["font.sans-serif"] = mpl_fonts
    plt.rcParams["axes.unicode_minus"] = False

    def read_rels_map(zf: zipfile.ZipFile, part_path: str) -> Dict[str, Dict[str, str]]:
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
            out[rid] = {
                "type": rel.attrib.get("Type", ""),
                "resolved": tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join(d, tgt)),
            }
        return out

    def get_clr(el: Optional[ET.Element], scheme: Dict[str, str], default: str = "#111827") -> str:
        if el is None:
            return default
        sr = el.find("a:srgbClr", NS)
        if sr is not None and sr.attrib.get("val"):
            return f"#{hex_no_hash(sr.attrib['val'])}"
        sc = el.find("a:schemeClr", NS)
        if sc is not None:
            v = sc.attrib.get("val", "")
            alias = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}.get(v, v)
            if alias in scheme:
                return scheme[alias]
        return default

    def draw_xml_tree(
        ax: Any,
        zf: zipfile.ZipFile,
        sp_tree: Optional[ET.Element],
        rels: Dict[str, Dict[str, str]],
        scheme: Dict[str, str],
        slide_h: float,
        is_master: bool = False,
    ) -> None:
        if sp_tree is None:
            return
        names_set = set(zf.namelist())
        for sp in sp_tree.findall("p:sp", NS):
            # On master/layout, skip empty placeholder templates when rendering slides
            ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
            if is_master and ph is not None:
                continue
            xfrm = sp.find("p:spPr/a:xfrm", NS)
            if xfrm is None:
                continue
            off = xfrm.find("a:off", NS)
            ext = xfrm.find("a:ext", NS)
            if off is None or ext is None:
                continue
            x = int(off.attrib.get("x", "0")) / EMU_PER_INCH
            y = int(off.attrib.get("y", "0")) / EMU_PER_INCH
            w = int(ext.attrib.get("cx", "0")) / EMU_PER_INCH
            h = int(ext.attrib.get("cy", "0")) / EMU_PER_INCH
            spPr = sp.find("p:spPr", NS)
            sf = spPr.find("a:solidFill", NS) if spPr is not None else None
            ln = spPr.find("a:ln", NS) if spPr is not None else None
            fc = get_clr(sf, scheme, "none") if sf is not None else "none"
            ec = "none"
            if ln is not None and ln.find("a:solidFill", NS) is not None:
                ec = get_clr(ln.find("a:solidFill", NS), scheme, "#94A3B8")
            if fc != "none" or ec != "none":
                ax.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linewidth=0.9, zorder=2 if is_master else 4))

            tx = sp.find("p:txBody", NS)
            if tx is None:
                continue
            cur_y = y + 0.06
            for p in tx.findall("a:p", NS):
                pPr = p.find("a:pPr", NS)
                lvl = int(pPr.attrib.get("lvl", "0")) if pPr is not None else 0
                algn = pPr.attrib.get("algn", "l") if pPr is not None else "l"
                bu = pPr.find("a:buChar", NS) if pPr is not None else None
                bu_str = (bu.attrib.get("char", "•") + " ") if bu is not None else ""
                runs = p.findall("a:r", NS)
                txt = "".join((r.find("a:t", NS).text or "") for r in runs if r.find("a:t", NS) is not None).strip()
                if not txt:
                    continue
                rPr = runs[0].find("a:rPr", NS) if runs else None
                pt = int(rPr.attrib.get("sz", "1400")) / 100.0 if (rPr is not None and "sz" in rPr.attrib) else 14.0
                bold = (rPr.attrib.get("b") == "1") if rPr is not None else False
                fg = get_clr(rPr.find("a:solidFill", NS) if rPr is not None else None, scheme, "#111827")
                indent = (0.16 + 0.22 * lvl) if bu_str else 0.06
                wrapped = wrap_text_lines(bu_str + txt, max(0.6, w - indent), pt, pad_x_in=0.14)
                ha = "center" if algn == "ctr" else ("right" if algn == "r" else "left")
                tx_x = x + w / 2.0 if ha == "center" else (x + w - 0.08 if ha == "right" else x + indent)
                line_h = pt * 1.24 / 72.0
                for wl in wrapped:
                    if cur_y > y + h + 0.15:
                        break
                    ax.text(
                        tx_x,
                        cur_y,
                        wl,
                        fontsize=max(7.5, pt * 0.92),
                        fontweight="bold" if bold else "normal",
                        color=fg,
                        ha=ha,
                        va="top",
                        zorder=6,
                    )
                    cur_y += line_h
                cur_y += 0.06

        # Native tables
        for gf in sp_tree.findall("p:graphicFrame", NS):
            tbl = gf.find(".//a:tbl", NS)
            xfrm = gf.find("p:xfrm", NS)
            if tbl is None or xfrm is None:
                continue
            off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
            if off is None or ext is None:
                continue
            tx_x = int(off.attrib.get("x", "0")) / EMU_PER_INCH
            tx_y = int(off.attrib.get("y", "0")) / EMU_PER_INCH
            tw = int(ext.attrib.get("cx", "0")) / EMU_PER_INCH
            cols = [int(gc.attrib.get("w", "0")) / EMU_PER_INCH for gc in tbl.findall("a:tblGrid/a:gridCol", NS)]
            trs = tbl.findall("a:tr", NS)
            if not cols and trs:
                ncols = max(len(tr.findall("a:tc", NS)) for tr in trs)
                cols = [tw / max(ncols, 1)] * ncols
            cy_cur = tx_y
            for tr in trs:
                rh = int(tr.attrib.get("h", str(in_to_emu(0.38)))) / EMU_PER_INCH
                cx_cur = tx_x
                for ci, tc in enumerate(tr.findall("a:tc", NS)):
                    cw = cols[ci] if ci < len(cols) else (tw / max(len(cols), 1))
                    tcPr = tc.find("a:tcPr", NS)
                    bg = get_clr(tcPr.find("a:solidFill", NS) if tcPr is not None else None, scheme, "#FFFFFF")
                    ax.add_patch(Rectangle((cx_cur, cy_cur), cw, rh, facecolor=bg, edgecolor="#CBD5E1", linewidth=0.8, zorder=5))
                    t_runs = tc.findall(".//a:r", NS)
                    ctext = "".join((r.find("a:t", NS).text or "") for r in t_runs if r.find("a:t", NS) is not None).strip()
                    rPr = t_runs[0].find("a:rPr", NS) if t_runs else None
                    pt = int(rPr.attrib.get("sz", "1200")) / 100.0 if (rPr is not None and "sz" in rPr.attrib) else 12.0
                    bold = (rPr.attrib.get("b") == "1") if rPr is not None else False
                    fg = get_clr(rPr.find("a:solidFill", NS) if rPr is not None else None, scheme, "#111827")
                    lines = wrap_text_lines(ctext, max(0.4, cw - 0.08), pt, pad_x_in=0.08)
                    ax.text(
                        cx_cur + 0.06,
                        cy_cur + rh / 2.0,
                        "\n".join(lines[:3]),
                        fontsize=max(7.5, pt * 0.88),
                        fontweight="bold" if bold else "normal",
                        color=fg,
                        ha="left",
                        va="center",
                        zorder=6,
                    )
                    cx_cur += cw
                cy_cur += rh

        # Pictures (both master logos and slide figures)
        for pic in sp_tree.findall("p:pic", NS):
            xfrm = pic.find("p:spPr/a:xfrm", NS)
            blip = pic.find(".//a:blip", NS)
            if xfrm is None or blip is None:
                continue
            off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
            if off is None or ext is None:
                continue
            px = int(off.attrib.get("x", "0")) / EMU_PER_INCH
            py = int(off.attrib.get("y", "0")) / EMU_PER_INCH
            pw = int(ext.attrib.get("cx", "0")) / EMU_PER_INCH
            ph = int(ext.attrib.get("cy", "0")) / EMU_PER_INCH
            rid = blip.attrib.get(f"{{{NS['r']}}}embed", "")
            mpart = rels.get(rid, {}).get("resolved")
            if mpart and mpart in names_set:
                try:
                    from PIL import Image
                    import numpy as np

                    im = Image.open(io.BytesIO(zf.read(mpart))).convert("RGBA")
                    ax.imshow(np.asarray(im), extent=[px, px + pw, py + ph, py], aspect="auto", zorder=3 if is_master else 5)
                except Exception:
                    ax.add_patch(Rectangle((px, py), pw, ph, facecolor="#E2E8F0", edgecolor="#64748B", linewidth=1.0, zorder=5))

    preview_dir.mkdir(parents=True, exist_ok=True)
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    png_paths: List[str] = []

    with zipfile.ZipFile(out_pptx, "r") as zf:
        names = set(zf.namelist())
        pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
        pres_rels = read_rels_map(zf, "ppt/presentation.xml")
        sld_sz = pres_root.find("p:sldSz", NS)
        w_in = int(sld_sz.attrib.get("cx", "12192000")) / EMU_PER_INCH if sld_sz is not None else 13.3333
        h_in = int(sld_sz.attrib.get("cy", "6858000")) / EMU_PER_INCH if sld_sz is not None else 7.5

        # Read theme colors
        scheme: Dict[str, str] = {}
        tparts = sorted(n for n in names if re.match(r"ppt/theme/theme\d+\.xml$", n))
        if tparts:
            troot = ET.fromstring(zf.read(tparts[0]))
            cs = troot.find(".//a:clrScheme", NS)
            if cs is not None:
                for slot in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"):
                    node = cs.find(f"a:{slot}", NS)
                    if node is not None:
                        sr = node.find("a:srgbClr", NS)
                        sy = node.find("a:sysClr", NS)
                        val = (sr.attrib.get("val") if sr is not None else None) or (sy.attrib.get("lastClr") if sy is not None else None)
                        if val:
                            scheme[slot] = f"#{hex_no_hash(val)}"

        # Read master
        master_part = None
        for rinfo in pres_rels.values():
            if rinfo["type"].endswith("/slideMaster"):
                master_part = rinfo["resolved"]
                break
        master_root = ET.fromstring(zf.read(master_part)) if (master_part and master_part in names) else None
        master_rels = read_rels_map(zf, master_part) if master_part else {}
        bg_hex = scheme.get("lt1", "#FFFFFF")
        if master_root is not None:
            sf = master_root.find("p:cSld/p:bg/p:bgPr/a:solidFill", NS)
            if sf is not None:
                bg_hex = get_clr(sf, scheme, bg_hex)

        slide_parts: List[str] = []
        sld_id_lst = pres_root.find("p:sldIdLst", NS)
        if sld_id_lst is not None:
            for sid in sld_id_lst.findall("p:sldId", NS):
                rid = sid.attrib.get(f"{{{NS['r']}}}id", "")
                if rid in pres_rels:
                    slide_parts.append(pres_rels[rid]["resolved"])

        with PdfPages(str(out_pdf)) as pdf:
            for idx, spart in enumerate(slide_parts, start=1):
                if spart not in names:
                    continue
                s_root = ET.fromstring(zf.read(spart))
                s_rels = read_rels_map(zf, spart)

                fig = plt.figure(figsize=(w_in, h_in), dpi=150)
                ax = fig.add_axes([0, 0, 1, 1])
                ax.set_xlim(0, w_in)
                ax.set_ylim(h_in, 0)
                ax.axis("off")
                ax.add_patch(Rectangle((0, 0), w_in, h_in, facecolor=bg_hex, edgecolor="none", zorder=0))

                if master_root is not None:
                    draw_xml_tree(ax, zf, master_root.find("p:cSld/p:spTree", NS), master_rels, scheme, h_in, is_master=True)
                # Layout decorations
                for rinfo in s_rels.values():
                    if rinfo["type"].endswith("/slideLayout") and rinfo["resolved"] in names:
                        l_root = ET.fromstring(zf.read(rinfo["resolved"]))
                        l_rels = read_rels_map(zf, rinfo["resolved"])
                        draw_xml_tree(ax, zf, l_root.find("p:cSld/p:spTree", NS), l_rels, scheme, h_in, is_master=True)
                        break

                draw_xml_tree(ax, zf, s_root.find("p:cSld/p:spTree", NS), s_rels, scheme, h_in, is_master=False)

                png_path = preview_dir / f"slide_{idx:02d}.png"
                fig.savefig(str(png_path), dpi=150)
                pdf.savefig(fig, dpi=150)
                plt.close(fig)
                png_paths.append(str(png_path))

    return True, {
        "backend": "ooxml_matplotlib_fallback",
        "pdf_path": str(out_pdf),
        "png_paths": png_paths,
        "mpl_fonts_used": mpl_fonts,
        "tag": "[RENDER_FALLBACK]",
        "note": "LibreOffice soffice not found; previews rendered directly from serialized .pptx OOXML via matplotlib.",
    }


def render_previews(out_pptx: Path, out_pdf: Path, preview_dir: Path) -> Dict[str, Any]:
    ok, info = render_with_libreoffice(out_pptx, out_pdf, preview_dir)
    if ok:
        return info
    ok2, info2 = render_from_ooxml_matplotlib(out_pptx, out_pdf, preview_dir)
    if ok2:
        info2["soffice_attempt"] = info
        return info2
    return {"backend": "failed", "soffice_attempt": info, "fallback_error": info2}


# ---------- Report, Diff & Stage-2 Checkpoint Writers ----------

def write_adaptation_report(
    out_report: Path,
    diff_data: Dict[str, Any],
    rendered_slides: List[Dict[str, Any]],
) -> None:
    tmpl = diff_data["template"]
    lines = [
        "# Academic PPT Template Adaptation & Format Audit Report",
        "",
        f"- **Case ID**: `{diff_data['case_id']}`",
        f"- **Generated (UTC)**: `{diff_data['generated_utc']}`",
        f"- **Migration Mode**: `{diff_data['migration_mode']}`",
        f"- **OOXML Compiler Engine**: `{diff_data['compiler']['engine']}`",
        f"- **Preview Render Backend**: `{diff_data['render']['backend']}`",
        "",
        "## 1. Template Fidelity & Theme Inheritance",
        f"- **Target Template**: `{tmpl.get('filename') or tmpl.get('source_type')}` (`{tmpl['aspect_ratio_label']}`, `{tmpl['width_in']} x {tmpl['height_in']} in`)",
        f"- **POTX Converted to Standard PPTX**: `{tmpl.get('is_potx', False)}`",
        f"- **Master Background**: `{tmpl['bg_hex']}` | **Title Color**: `{tmpl['resolved_colors']['title']}` (WCAG {tmpl['wcag_checks']['title_vs_bg_contrast']}:1) | **Body Color**: `{tmpl['resolved_colors']['body']}` (WCAG {tmpl['wcag_checks']['body_vs_bg_contrast']}:1)",
        f"- **Resolved Fonts**: Major Latin=`{tmpl['resolved_fonts']['major_latin']}`, Minor Latin=`{tmpl['resolved_fonts']['minor_latin']}`, Major EA=`{tmpl['resolved_fonts']['major_ea']}`, Minor EA=`{tmpl['resolved_fonts']['minor_ea']}`",
        "",
        "### Font Substitution Disclosures",
    ]
    subs = diff_data.get("font_substitutions", [])
    if subs:
        for s in subs:
            lines.append(f"- `{s['tag']}` `{s['slot']}`: requested `{s['requested_font']}` -> substituted `{s['substitute_font']}` ({s['reason']})")
    else:
        lines.append("- None (all template fonts available in runtime environment).")

    lines.extend(
        [
            "",
            "## 2. Per-Slide Layout Mapping, Reflow & Evidence Traceability",
            "",
            "| Slide | Source Locator | Kind | Template Layout | Body Pt | Tables | Figures | Notes | Reflow Actions |",
            "|---:|---|---|---|---:|---:|---:|---|---|",
        ]
    )
    for sd in diff_data["slide_diffs"]:
        lines.append(
            f"| {sd['output_slide']} | `{sd['source_locator']}` | {sd['kind']} | {sd['template_layout_used']} "
            f"| {sd['body_font_pt'] or '-'} | {sd['table_count']} | {sd['image_count']} | {'Yes' if sd['has_notes'] else 'No'} "
            f"| {', '.join(sd['reflow_actions'])} |"
        )

    lines.extend(["", "## 3. Uncertainty, Fallbacks & Limitations"])
    unc = diff_data.get("uncertainty", [])
    if unc:
        for u in unc:
            lines.append(f"- `{u.get('tag', '[INFO]')}`: {u.get('detail', '')}")
    else:
        lines.append("- No fallback or overflow uncertainties encountered.")

    lines.extend(
        [
            "",
            "## 4. Exported Artifacts",
            f"- Editable PPTX: `{diff_data['artifacts']['pptx']}`",
            f"- Rendered PDF: `{diff_data['artifacts']['pdf']}`",
            f"- Slide Previews ({len(diff_data['render'].get('png_paths', []))} PNGs): `{diff_data['artifacts']['preview_dir']}`",
            f"- Machine-Readable Diff: `{diff_data['artifacts']['diff_json']}`",
        ]
    )
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_result_checkpoint(
    checkpoint_path: Path,
    index: Dict[str, Any],
    diff_data: Dict[str, Any],
    rendered_slides: List[Dict[str, Any]],
) -> None:
    """Writes a schema-compliant, honest Harbor /app/output/result.json including all output_contract keys."""
    cc = index.get("case_constraints", {})
    case_id = cc.get("case_id", "[NOT_REPORTED]")
    req_keys = cc.get("required_result_keys", [])

    sources: List[Dict[str, Any]] = []
    df = index.get("discovered_files", {})
    for role, key in [
        ("target_template", "template_path"),
        ("source_deck", "source_deck_path"),
        ("brand_guide", "brand_guide_path"),
    ]:
        if df.get(key):
            sources.append({"role": role, "path": df[key]})
    for p in df.get("paper_paths", []):
        sources.append({"role": "source_paper", "path": p})
    for p in df.get("image_paths", []):
        sources.append({"role": "figure_asset", "path": p})

    slide_evidence_map = [
        {
            "slide_number": sl["slide_number"],
            "title": sl["title"],
            "source_locator": sl["source_locator"],
            "source_slide_index": sl["source_slide_index"],
            "template_layout": sl["layout_name"],
            "template_layout_part": sl["layout_part"],
            "evidence_refs": sl["evidence_refs"],
            "has_speaker_notes": bool(sl["notes"].strip()),
        }
        for sl in rendered_slides
    ]

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": "completed" if diff_data["render"].get("png_paths") else "partial",
        "deliverable_pptx": diff_data["artifacts"]["pptx"],
        "rendered_pdf": diff_data["artifacts"]["pdf"],
        "slide_previews": diff_data["render"].get("png_paths", []),
        "adaptation_report": diff_data["artifacts"]["report_md"],
        "adaptation_diff": diff_data["artifacts"]["diff_json"],
        "slide_count": len(rendered_slides),
        "template_fidelity": {
            "target_template": diff_data["template"].get("filename") or diff_data["template"].get("source_type"),
            "aspect_ratio": diff_data["template"]["aspect_ratio_label"],
            "dimensions_in": [diff_data["template"]["width_in"], diff_data["template"]["height_in"]],
            "resolved_fonts": diff_data["template"]["resolved_fonts"],
            "font_substitutions": diff_data["font_substitutions"],
            "wcag_checks": diff_data["template"]["wcag_checks"],
        },
        "sources": sources,
        "slide_evidence_map": slide_evidence_map,
        "render_records": {
            "compiler_engine": diff_data["compiler"]["engine"],
            "render_backend": diff_data["render"]["backend"],
            "pdf_path": diff_data["artifacts"]["pdf"],
            "preview_count": len(diff_data["render"].get("png_paths", [])),
            "warnings": diff_data["render"].get("warnings", ""),
        },
        "change_records": diff_data["slide_diffs"],
        "uncertainty": diff_data["uncertainty"],
    }

    # Populate any additional custom keys required by case.json output_contract
    fallback_mapping = {
        "pptx_path": result["deliverable_pptx"],
        "output_pptx": result["deliverable_pptx"],
        "presentation_path": result["deliverable_pptx"],
        "pdf_path": result["rendered_pdf"],
        "preview_pngs": result["slide_previews"],
        "previews": result["slide_previews"],
        "evidence_map": result["slide_evidence_map"],
        "evidence_mapping": result["slide_evidence_map"],
        "report_path": result["adaptation_report"],
        "diff_path": result["adaptation_diff"],
        "summary": f"Adapted {len(rendered_slides)} slides into {diff_data['template']['aspect_ratio_label']} template ({diff_data['migration_mode']}).",
        "notes_included": all(sl["has_speaker_notes"] for sl in slide_evidence_map),
    }
    for rk in req_keys:
        if rk not in result:
            result[rk] = fallback_mapping.get(rk, result.get("summary"))

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Adapt academic deck/plan into target .pptx/.potx template with safe-zone reflow and real PDF/PNG previews."
    )
    ap.add_argument("--index", required=True, help="Path to template_source_index.json from Script 1")
    ap.add_argument("--plan", default=None, help="Optional editable slide_plan.json (overrides auto-generated plan)")
    ap.add_argument("--emit-draft-plan", default=None, help="Write editable draft slide_plan.json to this path")
    ap.add_argument("--template", default=None, help="Optional override path to target .pptx/.potx template")
    ap.add_argument("--style-preset", default=None, help="Optional style preset name when no template file is used")
    ap.add_argument("--footer", default=None, help="Optional unified footer text override")
    ap.add_argument("--engine", choices=["auto", "python-pptx", "stdlib-ooxml"], default="auto", help="OOXML compiler backend")
    ap.add_argument("--stdlib-ooxml", action="store_true", help="Force pure-stdlib OOXML master-inheriting compiler")
    ap.add_argument("--out-pptx", default="/app/output/adapted_presentation.pptx", help="Output editable .pptx path")
    ap.add_argument("--out-pdf", default="/app/output/adapted_presentation.pdf", help="Output rendered .pdf path")
    ap.add_argument("--preview-dir", default="/app/output/slide_previews", help="Output directory for slide_NN.png previews")
    ap.add_argument("--out-diff", default="/app/output/adaptation_diff.json", help="Output adaptation diff JSON path")
    ap.add_argument("--out-report", default="/app/output/adaptation_report.md", help="Output adaptation report Markdown path")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2/final /app/output/result.json")
    args = ap.parse_args()

    index = json.loads(Path(args.index).read_text(encoding="utf-8"))
    rubric = json.loads((RESOURCES_DIR / "template_adaptation_rubric.json").read_text(encoding="utf-8"))

    tmpl = copy.deepcopy(index.get("target_template", {}))
    if args.style_preset:
        presets = json.loads((RESOURCES_DIR / "academic_template_presets.json").read_text(encoding="utf-8"))
        pcfg = presets.get("presets", {}).get(args.style_preset)
        if pcfg:
            tmpl.update(
                {
                    "source_type": "preset_override",
                    "preset_name": args.style_preset,
                    "width_emu": pcfg["width_emu"],
                    "height_emu": pcfg["height_emu"],
                    "width_in": pcfg["width_in"],
                    "height_in": pcfg["height_in"],
                    "aspect_ratio_label": pcfg["aspect_ratio_label"],
                    "colors": pcfg["colors"],
                    "master_bg_color": pcfg["colors"].get("lt1", "#FFFFFF"),
                    "footer_default": pcfg.get("footer_default", ""),
                }
            )

    if args.template:
        template_path = Path(args.template)
    elif tmpl.get("source_type") == "ooxml_template" and tmpl.get("path"):
        template_path = Path(tmpl["path"])
    else:
        template_path = None

    if args.plan and Path(args.plan).is_file():
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        if args.footer:
            plan["footer_text"] = args.footer
    else:
        plan = build_plan_from_index(index, footer_override=args.footer)

    if args.emit_draft_plan:
        dp = Path(args.emit_draft_plan)
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[DRAFT PLAN WRITTEN] {dp} ({len(plan.get('slides', []))} slides)")

    rendered_slides, meta = plan_slide_layouts(plan, tmpl, rubric)

    engine = "stdlib-ooxml" if args.stdlib_ooxml else args.engine
    out_pptx = Path(args.out_pptx)
    compiler_info: Dict[str, Any]
    if engine in ("auto", "python-pptx"):
        try:
            import pptx  # type: ignore  # noqa: F401

            compiler_info = compile_pptx_python_pptx(rendered_slides, meta, template_path, out_pptx)
        except Exception as e:
            if engine == "python-pptx":
                raise
            compiler_info = compile_pptx_stdlib_ooxml(rendered_slides, meta, template_path, out_pptx)
            compiler_info["python_pptx_fallback_reason"] = str(e)
    else:
        compiler_info = compile_pptx_stdlib_ooxml(rendered_slides, meta, template_path, out_pptx)

    out_pdf = Path(args.out_pdf)
    preview_dir = Path(args.preview_dir)
    render_info = render_previews(out_pptx, out_pdf, preview_dir)

    uncertainty: List[Dict[str, Any]] = []
    for fs in tmpl.get("font_substitutions", []):
        uncertainty.append(
            {
                "tag": "[FONT_SUBSTITUTED]",
                "slot": fs["slot"],
                "requested_font": fs["requested_font"],
                "substitute_font": fs["substitute_font"],
                "detail": fs.get("reason", ""),
            }
        )
    uncertainty.extend(meta.get("uncertainty_events", []))
    if render_info.get("tag") == "[RENDER_FALLBACK]":
        uncertainty.append({"tag": "[RENDER_FALLBACK]", "detail": render_info.get("note", "")})

    diff_data = {
        "schema_version": "1.0.0",
        "case_id": index.get("case_constraints", {}).get("case_id", "[NOT_REPORTED]"),
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "migration_mode": index.get("migration_mode", "unknown"),
        "template": {
            "source_type": tmpl.get("source_type"),
            "filename": tmpl.get("filename"),
            "path": str(template_path) if template_path else None,
            "is_potx": tmpl.get("is_potx", False),
            "width_emu": meta["width_emu"],
            "height_emu": meta["height_emu"],
            "width_in": meta["slide_w_in"],
            "height_in": meta["slide_h_in"],
            "aspect_ratio_label": meta["aspect_ratio_label"],
            "bg_hex": meta["bg_hex"],
            "resolved_colors": meta["resolved_colors"],
            "resolved_fonts": meta["resolved_fonts"],
            "wcag_checks": meta["wcag_checks"],
        },
        "font_substitutions": tmpl.get("font_substitutions", []),
        "compiler": compiler_info,
        "render": render_info,
        "slide_count": len(rendered_slides),
        "slide_diffs": meta["slide_diffs"],
        "uncertainty": uncertainty,
        "artifacts": {
            "pptx": str(out_pptx),
            "pdf": str(out_pdf),
            "preview_dir": str(preview_dir),
            "diff_json": str(args.out_diff),
            "report_md": str(args.out_report),
        },
    }

    out_diff = Path(args.out_diff)
    out_diff.parent.mkdir(parents=True, exist_ok=True)
    out_diff.write_text(json.dumps(diff_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    write_adaptation_report(Path(args.out_report), diff_data, rendered_slides)

    if args.init_checkpoint:
        write_result_checkpoint(Path(args.init_checkpoint), index, diff_data, rendered_slides)

    print(
        f"[ADAPT OK] engine={compiler_info['engine']} slides={len(rendered_slides)} "
        f"render={render_info.get('backend')} pngs={len(render_info.get('png_paths', []))} "
        f"font_subs={len(tmpl.get('font_substitutions', []))} pptx={out_pptx}"
    )


if __name__ == "__main__":
    main()
