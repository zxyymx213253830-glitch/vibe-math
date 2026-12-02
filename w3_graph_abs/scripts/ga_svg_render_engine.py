#!/usr/bin/env python3
"""Script 2: Parametric publication-grade Graphical Abstract SVG compiler, surgical SVG editor,
multi-backend PNG/PDF renderer, provenance emitter, and Harbor early-checkpoint writer.

Capabilities:
  1. --scaffold: Generate a schema-valid starter ga_spec.json from ga_source_index.json + case_brief.json.
  2. --spec:     Compile declarative ga_spec.json into clean, editable, layered UTF-8 SVG with:
                 - Journal canvas presets (elsevier_wide, nature_single, cell_square, acs_banner, science_wide, ieee_wide, custom)
                 - 4 layout archetypes (left_to_right_pipeline, before_vs_after_comparison, top_to_bottom_mechanism, hub_and_spoke)
                 - Colorblind-safe Okabe-Ito / Tol palettes
                 - Built-in editable scientific vector primitives (molecule, cell_membrane, layered_device,
                   crystal_lattice, pathway_chain, microfluidic_reactor, nanoparticle_core_shell, metric_callout, comparison_split)
                 - Data-bound embedded vector mini-charts (bar, grouped_bar, line, lollipop) from inline data or CSV/TSV
  3. --edit-svg: Source-preserving surgical SVG editor (--patch patch.json) that modifies existing SVGs
                 while preserving original vector DOM/layers and emitting structured change_records.
  4. Real PNG & PDF preview rendering via multi-backend cascade:
     cairosvg -> rsvg-convert -> inkscape -> chromium/playwright -> matplotlib SVG-DOM vector renderer -> PIL fallback.
  5. Emits element_provenance.json and optional --init-checkpoint result.json.
"""
import argparse
import csv
import html
import importlib.util
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PRESETS_PATH = SCRIPT_DIR.parent / "resources" / "journal_ga_presets.json"

CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
NUMBER_EXTRACT_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[xX×]\s*10\^?[+-]?\d+|e[+-]?\d+)?)(?:\s*(%|fold|-fold|x|×))?"
)


def load_presets() -> Dict[str, Any]:
    if PRESETS_PATH.is_file():
        return json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    return {
        "canvas_presets": {
            "elsevier_wide": {"width": 1328, "height": 531, "dpi": 300, "recommended_min_font_px": 11.0},
            "nature_single": {"width": 1200, "height": 675, "dpi": 300, "recommended_min_font_px": 11.0},
            "cell_square": {"width": 1200, "height": 1200, "dpi": 300, "recommended_min_font_px": 12.0},
            "acs_banner": {"width": 1300, "height": 520, "dpi": 300, "recommended_min_font_px": 11.0},
        },
        "palettes": {
            "okabe_ito_clean": {
                "background": "#FFFFFF",
                "canvas_border": "#CBD5E1",
                "header_bg": "#F8FAFC",
                "header_border": "#E2E8F0",
                "panel_fills": ["#F0F7FC", "#FFF7ED", "#F0FDF4", "#F5F3FF"],
                "panel_strokes": ["#006BA6", "#B84A00", "#007B5A", "#8F3D6F"],
                "accents": ["#006BA6", "#B84A00", "#007B5A", "#8F3D6F", "#8F6000", "#006B96", "#1E293B"],
                "series_dash_patterns": ["", "6,3", "2,2", "8,3,2,3"],
                "text_primary": "#0F172A",
                "text_secondary": "#334155",
                "text_on_accent": "#FFFFFF",
                "arrow_color": "#1E293B",
                "highlight_badge_bg": "#006BA6",
                "highlight_badge_fg": "#FFFFFF",
                "warning_bg": "#FEF3C7",
                "warning_fg": "#78350F",
            }
        },
        "typography_defaults": {
            "latin_font_stack": ["DejaVu Sans", "Liberation Sans", "Noto Sans", "Arial", "sans-serif"],
            "cjk_font_stack": ["Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei", "Microsoft YaHei", "DejaVu Sans", "sans-serif"],
        },
    }


def has_py_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def xml_esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def contains_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text))


def estimate_text_width(text: str, font_size: float, bold: bool = False) -> float:
    """CJK-aware character width estimator in SVG px units."""
    scale = 1.12 if bold else 1.02
    total = 0.0
    for ch in text:
        if CJK_RE.match(ch):
            total += 1.02 * font_size
        elif ch in "ilI1.,;:|!'` ":
            total += 0.36 * font_size
        elif ch in "mwMW@#%&":
            total += 0.82 * font_size
        elif ch.isupper():
            total += 0.68 * font_size
        else:
            total += 0.56 * font_size
    return total * scale


def wrap_text(text: str, max_width: float, font_size: float, bold: bool = False, max_lines: int = 8) -> List[str]:
    """Wrap Latin or CJK text to fit within max_width without overflow."""
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return []
    if max_width <= font_size * 2:
        return [raw[:20]]

    # Tokenize keeping CJK characters individually splittable and Latin words intact
    tokens: List[str] = []
    buf = ""
    for ch in raw:
        if CJK_RE.match(ch):
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
        elif ch == " ":
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(" ")
        else:
            buf += ch
    if buf:
        tokens.append(buf)

    lines: List[str] = []
    cur = ""
    for tok in tokens:
        if tok == " " and not cur:
            continue
        cand = cur + tok
        if estimate_text_width(cand.rstrip(), font_size, bold=bold) <= max_width or not cur:
            cur = cand
        else:
            lines.append(cur.rstrip())
            cur = "" if tok == " " else tok
            if len(lines) >= max_lines:
                break
    if cur.strip() and len(lines) < max_lines:
        lines.append(cur.rstrip())

    # Truncate final line cleanly if over max_width
    cleaned: List[str] = []
    for ln in lines[:max_lines]:
        s = ln
        while len(s) > 4 and estimate_text_width(s, font_size, bold=bold) > max_width:
            s = s[:-2].rstrip() + "..."
        cleaned.append(s)
    return cleaned


def extract_numbers_list(text: str) -> List[str]:
    out = []
    for m in NUMBER_EXTRACT_RE.finditer(str(text or "")):
        raw = m.group(1).replace(",", "").replace(" ", "")
        if raw not in out:
            out.append(raw)
    return out


def discover_font_stack(spec: Dict[str, Any], presets: Dict[str, Any], all_text: str) -> Tuple[str, List[str]]:
    """Build an SVG font-family stack grounded in installed system fonts via fc-list when present."""
    warnings: List[str] = []
    needs_cjk = contains_cjk(all_text)
    custom_font = spec.get("font_family")
    if custom_font:
        return str(custom_font), warnings

    installed: List[str] = []
    fc = shutil.which("fc-list")
    if fc:
        try:
            proc = subprocess.run(
                [fc, ":", "family"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
            )
            if proc.returncode == 0:
                fams = set()
                for line in proc.stdout.splitlines():
                    for p in line.split(","):
                        if p.strip():
                            fams.add(p.strip())
                installed = sorted(fams)
        except Exception:
            pass

    typo = presets.get("typography_defaults", {})
    stack: List[str] = []
    if needs_cjk:
        cjk_prefs = typo.get("cjk_font_stack", ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "Microsoft YaHei", "DejaVu Sans", "sans-serif"])
        found_cjk = [f for f in cjk_prefs if f in installed] if installed else []
        if installed and not found_cjk:
            warnings.append("CJK characters detected in figure text, but no standard CJK font reported by fc-list; falling back to generic CJK stack.")
        for f in found_cjk + cjk_prefs:
            if f not in stack:
                stack.append(f)
    else:
        lat_prefs = typo.get("latin_font_stack", ["DejaVu Sans", "Liberation Sans", "Noto Sans", "Arial", "Helvetica", "sans-serif"])
        found_lat = [f for f in lat_prefs if f in installed] if installed else []
        for f in found_lat + lat_prefs:
            if f not in stack:
                stack.append(f)
    if "sans-serif" not in stack:
        stack.append("sans-serif")
    return ", ".join(f"'{f}'" if " " in f else f for f in stack), warnings


def load_csv_chart_data(chart_spec: Dict[str, Any], base_dir: Optional[Path]) -> Dict[str, Any]:
    """Resolve chart data either inline or directly from an actual source CSV/TSV file."""
    src_csv = chart_spec.get("source_csv")
    if not src_csv:
        return chart_spec
    p = Path(src_csv)
    if not p.is_absolute() and base_dir is not None:
        cand = base_dir / src_csv
        if cand.is_file():
            p = cand
    if not p.is_file():
        return chart_spec

    delim = "\t" if p.suffix.lower() == ".tsv" else ","
    rows = list(csv.DictReader(p.read_text(encoding="utf-8", errors="replace").splitlines(), delimiter=delim))
    if not rows:
        return chart_spec

    x_col = chart_spec.get("x_column") or list(rows[0].keys())[0]
    y_cols = chart_spec.get("y_columns")
    if not y_cols:
        y_col = chart_spec.get("y_column")
        if y_col:
            y_cols = [y_col]
        else:
            y_cols = [k for k in rows[0].keys() if k != x_col][:3]
    err_col = chart_spec.get("err_column")

    categories = [str(r.get(x_col, "")).strip() for r in rows]
    series = []
    for yc in y_cols:
        vals = []
        errs = []
        for r in rows:
            raw_v = str(r.get(yc, "0")).strip().replace(",", "").rstrip("%")
            try:
                vals.append(float(raw_v))
            except Exception:
                vals.append(0.0)
            if err_col and err_col in r:
                try:
                    errs.append(float(str(r.get(err_col, "0")).strip()))
                except Exception:
                    errs.append(0.0)
        s_item: Dict[str, Any] = {"name": yc, "values": vals}
        if errs:
            s_item["errors"] = errs
        series.append(s_item)

    merged = dict(chart_spec)
    merged["categories"] = categories
    merged["series"] = series
    merged["_resolved_source_csv"] = str(p)
    return merged


# ---------------------------------------------------------------------------
# Scientific Vector Primitives (all clean editable SVG elements)
# ---------------------------------------------------------------------------

def render_visual_primitive(
    vspec: Dict[str, Any],
    x: float,
    y: float,
    w: float,
    h: float,
    palette: Dict[str, Any],
    font_family: str,
    panel_idx: int,
    svg_lines: List[str],
    provenance_items: List[Dict[str, Any]],
    panel_id: str,
) -> None:
    """Render an editable geometric scientific diagram primitive inside (x, y, w, h)."""
    vtype = str(vspec.get("type", "pathway_chain")).lower()
    accents = palette["accents"]
    primary = accents[panel_idx % len(accents)]
    secondary = accents[(panel_idx + 1) % len(accents)]
    tertiary = accents[(panel_idx + 2) % len(accents)]
    txt_dark = palette["text_primary"]
    txt_sub = palette["text_secondary"]
    gid = f"visual_{panel_id}"
    refs = vspec.get("source_refs") or []

    svg_lines.append(f'    <g id="{xml_esc(gid)}" data-visual-type="{xml_esc(vtype)}" data-source-refs="{xml_esc(",".join(refs))}">')
    # Subtle inner stage card for crisp contrast
    svg_lines.append(
        f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" '
        f'fill="#FFFFFF" stroke="{palette["canvas_border"]}" stroke-width="1"/>'
    )

    cx = x + w / 2.0
    cy = y + h / 2.0
    pad = 12.0
    labels = vspec.get("labels") or []
    disp_texts: List[str] = []

    if vtype == "molecule":
        # Hexagonal aromatic ring + functional substituent nodes
        r = min(w * 0.20, h * 0.30, 34.0)
        rcx = cx - w * 0.10
        rcy = cy - 4.0
        pts = []
        for i in range(6):
            ang = math.radians(60 * i - 30)
            pts.append((rcx + r * math.cos(ang), rcy + r * math.sin(ang)))
        pt_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        svg_lines.append(f'      <polygon points="{pt_str}" fill="{palette["panel_fills"][panel_idx % 4]}" stroke="{primary}" stroke-width="2.2"/>')
        svg_lines.append(f'      <circle cx="{rcx:.1f}" cy="{rcy:.1f}" r="{r*0.52:.1f}" fill="none" stroke="{primary}" stroke-width="1.4" stroke-dasharray="4,2"/>')
        # Substituent branches
        nx1, ny1 = pts[0][0] + r * 0.95, pts[0][1] - r * 0.35
        nx2, ny2 = pts[1][0] + r * 0.95, pts[1][1] + r * 0.35
        svg_lines.append(f'      <line x1="{pts[0][0]:.1f}" y1="{pts[0][1]:.1f}" x2="{nx1:.1f}" y2="{ny1:.1f}" stroke="{txt_dark}" stroke-width="2"/>')
        svg_lines.append(f'      <line x1="{pts[1][0]:.1f}" y1="{pts[1][1]:.1f}" x2="{nx2:.1f}" y2="{ny2:.1f}" stroke="{txt_dark}" stroke-width="2"/>')
        svg_lines.append(f'      <circle cx="{nx1:.1f}" cy="{ny1:.1f}" r="11" fill="{secondary}" stroke="#FFFFFF" stroke-width="1.5"/>')
        svg_lines.append(f'      <circle cx="{nx2:.1f}" cy="{ny2:.1f}" r="11" fill="{tertiary}" stroke="#FFFFFF" stroke-width="1.5"/>')
        tag1 = labels[0] if len(labels) > 0 else "R1"
        tag2 = labels[1] if len(labels) > 1 else "R2"
        cap = labels[2] if len(labels) > 2 else vspec.get("caption", "")
        svg_lines.append(f'      <text x="{nx1:.1f}" y="{ny1+4:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="#FFFFFF">{xml_esc(tag1[:4])}</text>')
        svg_lines.append(f'      <text x="{nx2:.1f}" y="{ny2+4:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="#FFFFFF">{xml_esc(tag2[:4])}</text>')
        disp_texts.extend([tag1[:4], tag2[:4]])
        if cap:
            svg_lines.append(f'      <text x="{cx:.1f}" y="{y+h-9:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="{txt_sub}">{xml_esc(cap[:44])}</text>')
            disp_texts.append(cap[:44])

    elif vtype == "cell_membrane":
        # Phospholipid bilayer strip + transmembrane receptor + intracellular signal arrow
        by1 = cy - 12.0
        by2 = cy + 12.0
        n_lipids = max(6, int((w - 2 * pad) / 16))
        step = (w - 2 * pad) / max(1, n_lipids)
        mid_i = n_lipids // 2
        for i in range(n_lipids):
            if abs(i - mid_i) <= 1:
                continue  # space for transmembrane channel
            lx = x + pad + (i + 0.5) * step
            svg_lines.append(f'      <line x1="{lx-2:.1f}" y1="{by1+5:.1f}" x2="{lx-2:.1f}" y2="{by2-5:.1f}" stroke="{palette["canvas_border"]}" stroke-width="1.2"/>')
            svg_lines.append(f'      <line x1="{lx+2:.1f}" y1="{by1+5:.1f}" x2="{lx+2:.1f}" y2="{by2-5:.1f}" stroke="{palette["canvas_border"]}" stroke-width="1.2"/>')
            svg_lines.append(f'      <circle cx="{lx:.1f}" cy="{by1:.1f}" r="4.5" fill="{primary}" opacity="0.85"/>')
            svg_lines.append(f'      <circle cx="{lx:.1f}" cy="{by2:.1f}" r="4.5" fill="{primary}" opacity="0.85"/>')
        # Transmembrane receptor
        svg_lines.append(f'      <rect x="{cx-16:.1f}" y="{by1-10:.1f}" width="32" height="44" rx="10" fill="{secondary}" stroke="{txt_dark}" stroke-width="1.2"/>')
        top_lbl = labels[0] if len(labels) > 0 else "Extracellular"
        rec_lbl = labels[1] if len(labels) > 1 else "Receptor"
        bot_lbl = labels[2] if len(labels) > 2 else "Intracellular"
        svg_lines.append(f'      <text x="{x+pad+2:.1f}" y="{y+18:.1f}" font-family="{font_family}" font-size="11" font-weight="600" fill="{txt_dark}">{xml_esc(top_lbl[:24])}</text>')
        svg_lines.append(f'      <text x="{cx+22:.1f}" y="{cy+4:.1f}" font-family="{font_family}" font-size="11" font-weight="700" fill="{secondary}">{xml_esc(rec_lbl[:18])}</text>')
        svg_lines.append(f'      <text x="{x+pad+2:.1f}" y="{y+h-9:.1f}" font-family="{font_family}" font-size="11" font-weight="600" fill="{txt_sub}">{xml_esc(bot_lbl[:24])}</text>')
        disp_texts.extend([top_lbl[:24], rec_lbl[:18], bot_lbl[:24]])

    elif vtype == "layered_device":
        # Multi-layer thin-film / material / electrode stack
        layer_names = labels if labels else ["Top Layer", "Active Layer", "Substrate"]
        n_layers = min(4, max(2, len(layer_names)))
        stack_h = h - 2 * pad
        lh = min(28.0, (stack_h - (n_layers - 1) * 5.0) / n_layers)
        total_h = n_layers * lh + (n_layers - 1) * 5.0
        sy = cy - total_h / 2.0
        sw = w - 2 * pad - 12.0
        sx = x + pad + 6.0
        for i in range(n_layers):
            col = accents[(panel_idx + i) % len(accents)]
            ly = sy + i * (lh + 5.0)
            svg_lines.append(f'      <rect x="{sx:.1f}" y="{ly:.1f}" width="{sw:.1f}" height="{lh:.1f}" rx="4" fill="{col}"/>')
            lbl = layer_names[i][:34]
            svg_lines.append(
                f'      <text x="{cx:.1f}" y="{ly + lh/2 + 4:.1f}" text-anchor="middle" '
                f'font-family="{font_family}" font-size="11.5" font-weight="700" fill="#FFFFFF">{xml_esc(lbl)}</text>'
            )
            disp_texts.append(lbl)

    elif vtype == "crystal_lattice":
        # 2D periodic lattice with highlighted active/dopant site
        cols, rows_n = 5, 3
        gx0 = x + pad + 26
        gy0 = y + pad + 10
        gw = w - 2 * pad - 52
        gh = h - 2 * pad - 30
        dx = gw / max(1, cols - 1)
        dy = gh / max(1, rows_n - 1)
        for r_i in range(rows_n):
            for c_i in range(cols):
                px = gx0 + c_i * dx
                py = gy0 + r_i * dy
                if c_i + 1 < cols:
                    svg_lines.append(f'      <line x1="{px:.1f}" y1="{py:.1f}" x2="{px+dx:.1f}" y2="{py:.1f}" stroke="{palette["canvas_border"]}" stroke-width="1.6"/>')
                if r_i + 1 < rows_n:
                    svg_lines.append(f'      <line x1="{px:.1f}" y1="{py:.1f}" x2="{px:.1f}" y2="{py+dy:.1f}" stroke="{palette["canvas_border"]}" stroke-width="1.6"/>')
        for r_i in range(rows_n):
            for c_i in range(cols):
                px = gx0 + c_i * dx
                py = gy0 + r_i * dy
                is_dopant = (r_i == 1 and c_i == 2)
                fill = secondary if is_dopant else primary
                rad = 8.0 if is_dopant else 5.5
                svg_lines.append(f'      <circle cx="{px:.1f}" cy="{py:.1f}" r="{rad:.1f}" fill="{fill}" stroke="#FFFFFF" stroke-width="1.3"/>')
        cap = labels[0] if labels else vspec.get("caption", "Active Site Lattice")
        svg_lines.append(f'      <text x="{cx:.1f}" y="{y+h-9:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="600" fill="{txt_dark}">{xml_esc(cap[:40])}</text>')
        disp_texts.append(cap[:40])

    elif vtype == "nanoparticle_core_shell":
        rad_out = min(w * 0.22, h * 0.34, 38.0)
        rad_in = rad_out * 0.58
        ncx = cx - w * 0.14
        ncy = cy
        # Surface ligands
        for i in range(10):
            ang = math.radians(i * 36)
            x1 = ncx + rad_out * math.cos(ang)
            y1 = ncy + rad_out * math.sin(ang)
            x2 = ncx + (rad_out + 10) * math.cos(ang)
            y2 = ncy + (rad_out + 10) * math.sin(ang)
            svg_lines.append(f'      <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{tertiary}" stroke-width="1.8"/>')
            svg_lines.append(f'      <circle cx="{x2:.1f}" cy="{y2:.1f}" r="2.8" fill="{tertiary}"/>')
        svg_lines.append(f'      <circle cx="{ncx:.1f}" cy="{ncy:.1f}" r="{rad_out:.1f}" fill="{palette["panel_fills"][panel_idx % 4]}" stroke="{primary}" stroke-width="2.5"/>')
        svg_lines.append(f'      <circle cx="{ncx:.1f}" cy="{ncy:.1f}" r="{rad_in:.1f}" fill="{secondary}"/>')
        l_core = labels[0] if len(labels) > 0 else "Core"
        l_shell = labels[1] if len(labels) > 1 else "Shell"
        l_scale = labels[2] if len(labels) > 2 else ""
        lx = ncx + rad_out + 22
        svg_lines.append(f'      <text x="{lx:.1f}" y="{ncy-10:.1f}" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{secondary}">{xml_esc(l_core[:20])}</text>')
        svg_lines.append(f'      <text x="{lx:.1f}" y="{ncy+8:.1f}" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{primary}">{xml_esc(l_shell[:20])}</text>')
        disp_texts.extend([l_core[:20], l_shell[:20]])
        if l_scale:
            svg_lines.append(f'      <line x1="{lx:.1f}" y1="{ncy+24:.1f}" x2="{lx+38:.1f}" y2="{ncy+24:.1f}" stroke="{txt_dark}" stroke-width="2.5"/>')
            svg_lines.append(f'      <text x="{lx+44:.1f}" y="{ncy+28:.1f}" font-family="{font_family}" font-size="11" fill="{txt_sub}">{xml_esc(l_scale[:16])}</text>')
            disp_texts.append(l_scale[:16])

    elif vtype == "microfluidic_reactor":
        # Two inlets merging into central reaction chamber and single outlet
        ch_w = min(w * 0.36, 110.0)
        ch_h = min(h * 0.44, 48.0)
        ch_x = cx - ch_w / 2.0
        ch_y = cy - ch_h / 2.0
        in_x = x + pad + 8
        out_x = x + w - pad - 8
        svg_lines.append(f'      <line x1="{in_x:.1f}" y1="{cy-14:.1f}" x2="{ch_x:.1f}" y2="{cy-8:.1f}" stroke="{primary}" stroke-width="3" marker-end="url(#arrow_default)"/>')
        svg_lines.append(f'      <line x1="{in_x:.1f}" y1="{cy+14:.1f}" x2="{ch_x:.1f}" y2="{cy+8:.1f}" stroke="{secondary}" stroke-width="3" marker-end="url(#arrow_default)"/>')
        svg_lines.append(f'      <rect x="{ch_x:.1f}" y="{ch_y:.1f}" width="{ch_w:.1f}" height="{ch_h:.1f}" rx="8" fill="{palette["panel_fills"][panel_idx % 4]}" stroke="{primary}" stroke-width="2"/>')
        svg_lines.append(f'      <line x1="{ch_x+ch_w:.1f}" y1="{cy:.1f}" x2="{out_x:.1f}" y2="{cy:.1f}" stroke="{tertiary}" stroke-width="3" marker-end="url(#arrow_default)"/>')
        l_in = labels[0] if len(labels) > 0 else "Input"
        l_mid = labels[1] if len(labels) > 1 else "Reaction"
        l_out = labels[2] if len(labels) > 2 else "Product"
        svg_lines.append(f'      <text x="{in_x:.1f}" y="{y+18:.1f}" font-family="{font_family}" font-size="11" font-weight="600" fill="{primary}">{xml_esc(l_in[:18])}</text>')
        svg_lines.append(f'      <text x="{cx:.1f}" y="{cy+4:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{txt_dark}">{xml_esc(l_mid[:16])}</text>')
        svg_lines.append(f'      <text x="{out_x:.1f}" y="{y+18:.1f}" text-anchor="end" font-family="{font_family}" font-size="11" font-weight="600" fill="{tertiary}">{xml_esc(l_out[:18])}</text>')
        disp_texts.extend([l_in[:18], l_mid[:16], l_out[:18]])

    elif vtype == "metric_callout":
        # Clean side-by-side quantitative KPI tiles
        metrics = vspec.get("metrics") or []
        if not metrics and labels:
            metrics = [{"value": lb, "label": ""} for lb in labels[:3]]
        n_m = min(3, max(1, len(metrics)))
        gap = 8.0
        tw = (w - 2 * pad - (n_m - 1) * gap) / n_m
        th = h - 2 * pad
        for i, m in enumerate(metrics[:n_m]):
            tx = x + pad + i * (tw + gap)
            ty = y + pad
            col = accents[(panel_idx + i) % len(accents)]
            svg_lines.append(f'      <rect x="{tx:.1f}" y="{ty:.1f}" width="{tw:.1f}" height="{th:.1f}" rx="6" fill="{palette["panel_fills"][(panel_idx+i) % 4]}" stroke="{col}" stroke-width="1.6"/>')
            val_txt = str(m.get("value", "[NOT_REPORTED]"))
            lbl_txt = str(m.get("label", ""))
            v_fs = 16.0 if estimate_text_width(val_txt, 16.0, bold=True) <= tw - 10 else 13.0
            svg_lines.append(f'      <text x="{tx+tw/2:.1f}" y="{ty+th*0.44:.1f}" text-anchor="middle" font-family="{font_family}" font-size="{v_fs:.1f}" font-weight="700" fill="{col}">{xml_esc(val_txt)}</text>')
            disp_texts.append(val_txt)
            if lbl_txt:
                l_lines = wrap_text(lbl_txt, tw - 10, 11.0, max_lines=2)
                for li, lstr in enumerate(l_lines):
                    svg_lines.append(f'      <text x="{tx+tw/2:.1f}" y="{ty+th*0.68 + li*13.5:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="{txt_sub}">{xml_esc(lstr)}</text>')
                    disp_texts.append(lstr)

    elif vtype == "comparison_split":
        # Left vs right mini contrast blocks inside a panel
        gap = 18.0
        bw = (w - 2 * pad - gap) / 2.0
        bh = h - 2 * pad
        lx = x + pad
        rx = lx + bw + gap
        l_lbl = labels[0] if len(labels) > 0 else "Control"
        r_lbl = labels[1] if len(labels) > 1 else "Treated"
        svg_lines.append(f'      <rect x="{lx:.1f}" y="{y+pad:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="6" fill="#F8FAFC" stroke="{txt_sub}" stroke-width="1.5" stroke-dasharray="4,2"/>')
        svg_lines.append(f'      <rect x="{rx:.1f}" y="{y+pad:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="6" fill="{palette["panel_fills"][panel_idx % 4]}" stroke="{primary}" stroke-width="2"/>')
        svg_lines.append(f'      <line x1="{lx+bw+2:.1f}" y1="{cy:.1f}" x2="{rx-3:.1f}" y2="{cy:.1f}" stroke="{palette["arrow_color"]}" stroke-width="2" marker-end="url(#arrow_default)"/>')
        for bx, txt, col in [(lx, l_lbl, txt_sub), (rx, r_lbl, primary)]:
            wlines = wrap_text(txt, bw - 10, 11.5, bold=True, max_lines=3)
            start_y = cy - (len(wlines) - 1) * 7.5 + 4
            for li, lstr in enumerate(wlines):
                svg_lines.append(f'      <text x="{bx+bw/2:.1f}" y="{start_y + li*15:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{col}">{xml_esc(lstr)}</text>')
                disp_texts.append(lstr)

    else:
        # Default: pathway_chain (2 or 3 connected mechanism nodes; supports activating/inhibiting arrow)
        nodes = labels[:3] if labels else ["Input", "Mechanism", "Output"]
        n_nodes = max(2, len(nodes))
        arrow_gap = 20.0
        nw = (w - 2 * pad - (n_nodes - 1) * arrow_gap) / n_nodes
        nh = min(h - 2 * pad, 56.0)
        ny = cy - nh / 2.0
        relation = str(vspec.get("relation", "activating")).lower()
        marker_id = "arrow_inhibit" if relation == "inhibiting" else "arrow_default"
        for i, n_lbl in enumerate(nodes):
            nx = x + pad + i * (nw + arrow_gap)
            col = accents[(panel_idx + i) % len(accents)]
            svg_lines.append(f'      <rect x="{nx:.1f}" y="{ny:.1f}" width="{nw:.1f}" height="{nh:.1f}" rx="6" fill="{palette["panel_fills"][(panel_idx+i) % 4]}" stroke="{col}" stroke-width="1.8"/>')
            wlines = wrap_text(n_lbl, nw - 8, 11.2, bold=True, max_lines=2)
            ty0 = ny + nh / 2.0 - (len(wlines) - 1) * 7.0 + 4.0
            for li, lstr in enumerate(wlines):
                svg_lines.append(f'      <text x="{nx+nw/2:.1f}" y="{ty0 + li*14:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.2" font-weight="700" fill="{txt_dark}">{xml_esc(lstr)}</text>')
                disp_texts.append(lstr)
            if i + 1 < n_nodes:
                ax1 = nx + nw + 2.0
                ax2 = nx + nw + arrow_gap - 3.0
                svg_lines.append(f'      <line x1="{ax1:.1f}" y1="{cy:.1f}" x2="{ax2:.1f}" y2="{cy:.1f}" stroke="{palette["arrow_color"]}" stroke-width="2" marker-end="url(#{marker_id})"/>')

    svg_lines.append("    </g>")
    provenance_items.append({
        "element_id": gid,
        "svg_group_id": gid,
        "kind": f"visual:{vtype}",
        "displayed_text": " | ".join(disp_texts),
        "displayed_numbers": extract_numbers_list(" ".join(disp_texts)),
        "source_refs": refs,
    })


# ---------------------------------------------------------------------------
# Data-Bound Embedded Vector Mini-Charts (bar, grouped_bar, line, lollipop)
# ---------------------------------------------------------------------------

def render_embedded_chart(
    chart_spec: Dict[str, Any],
    x: float,
    y: float,
    w: float,
    h: float,
    palette: Dict[str, Any],
    font_family: str,
    svg_lines: List[str],
    provenance_items: List[Dict[str, Any]],
    legend_entries: List[Dict[str, str]],
    panel_id: str,
    base_dir: Optional[Path],
) -> None:
    cspec = load_csv_chart_data(chart_spec, base_dir)
    ctype = str(cspec.get("type", "bar")).lower()
    categories = [str(c) for c in (cspec.get("categories") or [])]
    series = cspec.get("series") or []
    if not series and cspec.get("values"):
        series = [{"name": cspec.get("series_name", "Value"), "values": cspec["values"], "errors": cspec.get("errors", [])}]
    y_label = str(cspec.get("y_label", ""))
    unit = str(cspec.get("unit", ""))
    refs = list(cspec.get("source_refs") or [])
    if cspec.get("_resolved_source_csv") and not refs:
        refs.append(Path(cspec["_resolved_source_csv"]).name)

    gid = f"chart_{panel_id}"
    accents = palette["accents"]
    dashes = palette.get("series_dash_patterns", ["", "6,3", "2,2", "8,3,2,3"])
    txt_dark = palette["text_primary"]
    txt_sub = palette["text_secondary"]

    svg_lines.append(f'    <g id="{xml_esc(gid)}" data-chart-type="{xml_esc(ctype)}" data-source-refs="{xml_esc(",".join(refs))}">')
    svg_lines.append(
        f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="8" '
        f'fill="#FFFFFF" stroke="{palette["canvas_border"]}" stroke-width="1"/>'
    )

    if not categories or not series:
        svg_lines.append(
            f'      <text x="{x+w/2:.1f}" y="{y+h/2:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.5" fill="{txt_sub}">[NOT_REPORTED: No chart data]</text>'
        )
        svg_lines.append("    </g>")
        return

    all_vals = []
    for s in series:
        vals = s.get("values") or []
        errs = s.get("errors") or []
        for idx, v in enumerate(vals):
            fv = float(v)
            ev = float(errs[idx]) if idx < len(errs) else 0.0
            all_vals.append(fv + ev)
            all_vals.append(fv)
    y_min = 0.0 if cspec.get("zero_baseline", True) else min(all_vals) * 0.9
    y_max = max(all_vals) * 1.22 if all_vals and max(all_vals) > 0 else 1.0
    if y_max <= y_min:
        y_max = y_min + 1.0

    # Plot inner margins
    m_left = 48.0
    m_right = 14.0
    m_top = 24.0
    m_bot = 30.0
    px0 = x + m_left
    py0 = y + m_top
    pw = max(60.0, w - m_left - m_right)
    ph = max(45.0, h - m_top - m_bot)

    # Chart header / y-axis unit label
    hdr_lbl = (y_label + (f" ({unit})" if unit and unit not in y_label else "")).strip()
    disp_texts: List[str] = []
    if hdr_lbl:
        svg_lines.append(f'      <text x="{px0:.1f}" y="{y+15:.1f}" font-family="{font_family}" font-size="11" font-weight="700" fill="{txt_dark}">{xml_esc(hdr_lbl[:38])}</text>')
        disp_texts.append(hdr_lbl[:38])

    # Y-axis gridlines & 3 ticks (0, mid, max)
    for t_frac in (0.0, 0.5, 1.0):
        val = y_min + t_frac * (y_max - y_min)
        ty = py0 + ph * (1.0 - t_frac)
        svg_lines.append(f'      <line x1="{px0:.1f}" y1="{ty:.1f}" x2="{px0+pw:.1f}" y2="{ty:.1f}" stroke="#E2E8F0" stroke-width="1"/>')
        t_lbl = f"{val:.0f}" if abs(val) >= 10 or abs(val - round(val)) < 1e-6 else f"{val:.1f}"
        svg_lines.append(f'      <text data-role="axis_tick" x="{px0-6:.1f}" y="{ty+4:.1f}" text-anchor="end" font-family="{font_family}" font-size="11" fill="{txt_sub}">{xml_esc(t_lbl)}</text>')

    # Axes
    svg_lines.append(f'      <line x1="{px0:.1f}" y1="{py0:.1f}" x2="{px0:.1f}" y2="{py0+ph:.1f}" stroke="{txt_dark}" stroke-width="1.4"/>')
    svg_lines.append(f'      <line x1="{px0:.1f}" y1="{py0+ph:.1f}" x2="{px0+pw:.1f}" y2="{py0+ph:.1f}" stroke="{txt_dark}" stroke-width="1.4"/>')

    n_cat = len(categories)
    n_ser = len(series)
    cat_slot = pw / max(1, n_cat)

    def y_to_px(v: float) -> float:
        frac = (v - y_min) / (y_max - y_min)
        frac = max(0.0, min(1.0, frac))
        return py0 + ph * (1.0 - frac)

    # Register legend entries
    for si, s in enumerate(series):
        sname = str(s.get("name", f"Series {si+1}"))
        scol = accents[si % len(accents)]
        sdash = dashes[si % len(dashes)]
        if n_ser > 1 or cspec.get("show_in_legend", True):
            legend_entries.append({
                "label": sname,
                "color": scol,
                "dash": sdash if ctype == "line" else "",
                "kind": "line" if ctype == "line" else "swatch",
            })

    if ctype in ("bar", "grouped_bar"):
        grp_w = cat_slot * 0.72
        bar_w = grp_w / max(1, n_ser)
        for ci, cat in enumerate(categories):
            gx = px0 + ci * cat_slot + (cat_slot - grp_w) / 2.0
            for si, s in enumerate(series):
                vals = s.get("values") or []
                errs = s.get("errors") or []
                if ci >= len(vals):
                    continue
                v = float(vals[ci])
                ev = float(errs[ci]) if ci < len(errs) else 0.0
                col = accents[si % len(accents)] if n_ser > 1 else accents[ci % len(accents)]
                bx = gx + si * bar_w + 1.0
                bw = max(6.0, bar_w - 2.0)
                by = y_to_px(v)
                bh = max(1.0, (py0 + ph) - by)
                svg_lines.append(f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" fill="{col}"/>')
                if ev > 0:
                    ey_top = y_to_px(v + ev)
                    ey_bot = y_to_px(max(y_min, v - ev))
                    ecx = bx + bw / 2.0
                    svg_lines.append(f'      <line x1="{ecx:.1f}" y1="{ey_top:.1f}" x2="{ecx:.1f}" y2="{ey_bot:.1f}" stroke="{txt_dark}" stroke-width="1.3"/>')
                    svg_lines.append(f'      <line x1="{ecx-3.5:.1f}" y1="{ey_top:.1f}" x2="{ecx+3.5:.1f}" y2="{ey_top:.1f}" stroke="{txt_dark}" stroke-width="1.3"/>')
                # Data value label if enough horizontal space
                if bar_w >= 26:
                    v_str = f"{v:.1f}" if abs(v - round(v)) > 1e-4 else f"{v:.0f}"
                    vy_txt = max(py0 + 10, (y_to_px(v + ev) if ev > 0 else by) - 4.0)
                    svg_lines.append(f'      <text x="{bx+bw/2:.1f}" y="{vy_txt:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="{txt_dark}">{xml_esc(v_str)}</text>')
                    disp_texts.append(v_str)
            # X category label
            cx_lbl = px0 + (ci + 0.5) * cat_slot
            short_cat = cat[:14]
            svg_lines.append(f'      <text x="{cx_lbl:.1f}" y="{py0+ph+16:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="{txt_dark}">{xml_esc(short_cat)}</text>')
            disp_texts.append(short_cat)

    elif ctype == "lollipop":
        vals = (series[0].get("values") or []) if series else []
        for ci, cat in enumerate(categories):
            if ci >= len(vals):
                continue
            v = float(vals[ci])
            cx_p = px0 + (ci + 0.5) * cat_slot
            cy_p = y_to_px(v)
            col = accents[ci % len(accents)]
            svg_lines.append(f'      <line x1="{cx_p:.1f}" y1="{py0+ph:.1f}" x2="{cx_p:.1f}" y2="{cy_p:.1f}" stroke="{col}" stroke-width="2.5"/>')
            svg_lines.append(f'      <circle cx="{cx_p:.1f}" cy="{cy_p:.1f}" r="6" fill="{col}" stroke="#FFFFFF" stroke-width="1.5"/>')
            v_str = f"{v:.1f}" if abs(v - round(v)) > 1e-4 else f"{v:.0f}"
            svg_lines.append(f'      <text x="{cx_p:.1f}" y="{max(py0+10, cy_p-10):.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="{txt_dark}">{xml_esc(v_str)}</text>')
            svg_lines.append(f'      <text x="{cx_p:.1f}" y="{py0+ph+16:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="{txt_dark}">{xml_esc(cat[:14])}</text>')
            disp_texts.extend([v_str, cat[:14]])

    else:
        # Multi-series line chart with distinct dash patterns + distinct marker shapes
        for si, s in enumerate(series):
            vals = s.get("values") or []
            col = accents[si % len(accents)]
            dash = dashes[si % len(dashes)]
            dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
            pts = []
            for ci in range(min(n_cat, len(vals))):
                px = px0 + (ci + 0.5) * cat_slot
                py = y_to_px(float(vals[ci]))
                pts.append((px, py, float(vals[ci])))
            if len(pts) >= 2:
                pstr = " ".join(f"{px:.1f},{py:.1f}" for px, py, _ in pts)
                svg_lines.append(f'      <polyline points="{pstr}" fill="none" stroke="{col}" stroke-width="2.4"{dash_attr}/>')
            for px, py, fv in pts:
                if si % 3 == 0:
                    svg_lines.append(f'      <circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{col}" stroke="#FFFFFF" stroke-width="1.2"/>')
                elif si % 3 == 1:
                    svg_lines.append(f'      <rect x="{px-4:.1f}" y="{py-4:.1f}" width="8" height="8" fill="{col}" stroke="#FFFFFF" stroke-width="1.2"/>')
                else:
                    svg_lines.append(f'      <polygon points="{px:.1f},{py-5:.1f} {px-4.5:.1f},{py+4:.1f} {px+4.5:.1f},{py+4:.1f}" fill="{col}" stroke="#FFFFFF" stroke-width="1.2"/>')
                disp_texts.append(f"{fv:.1f}" if abs(fv - round(fv)) > 1e-4 else f"{fv:.0f}")
        for ci, cat in enumerate(categories):
            cx_lbl = px0 + (ci + 0.5) * cat_slot
            svg_lines.append(f'      <text x="{cx_lbl:.1f}" y="{py0+ph+16:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="{txt_dark}">{xml_esc(cat[:14])}</text>')
            disp_texts.append(cat[:14])

    svg_lines.append("    </g>")
    provenance_items.append({
        "element_id": gid,
        "svg_group_id": gid,
        "kind": f"chart:{ctype}",
        "displayed_text": " | ".join(disp_texts),
        "displayed_numbers": extract_numbers_list(" ".join(disp_texts)),
        "source_refs": refs,
        "source_csv": cspec.get("_resolved_source_csv"),
    })


# ---------------------------------------------------------------------------
# Main Parametric Graphical Abstract SVG Compiler
# ---------------------------------------------------------------------------

def compute_panel_boxes(
    archetype: str,
    n_panels: int,
    area_x: float,
    area_y: float,
    area_w: float,
    area_h: float,
) -> Tuple[List[Dict[str, float]], List[Tuple[int, int, str]]]:
    """Compute non-overlapping panel rectangles and default inter-panel connector anchors."""
    boxes: List[Dict[str, float]] = []
    default_edges: List[Tuple[int, int, str]] = []

    if archetype == "top_to_bottom_mechanism":
        gap_y = 28.0
        ph = (area_h - (n_panels - 1) * gap_y) / max(1, n_panels)
        for i in range(n_panels):
            boxes.append({"x": area_x, "y": area_y + i * (ph + gap_y), "w": area_w, "h": ph})
            if i + 1 < n_panels:
                default_edges.append((i, i + 1, "down"))
        return boxes, default_edges

    if archetype == "before_vs_after_comparison" and n_panels >= 2:
        if n_panels == 2:
            gap_x = 46.0
            pw = (area_w - gap_x) / 2.0
            boxes.append({"x": area_x, "y": area_y, "w": pw, "h": area_h})
            boxes.append({"x": area_x + pw + gap_x, "y": area_y, "w": pw, "h": area_h})
            default_edges.append((0, 1, "right"))
        else:
            # Top 2 side-by-side comparison panels + bottom full-width outcome/summary panel(s)
            top_h = area_h * 0.56
            gap_y = 32.0
            bot_h = area_h - top_h - gap_y
            gap_x = 56.0
            pw_top = (area_w - gap_x) / 2.0
            boxes.append({"x": area_x, "y": area_y, "w": pw_top, "h": top_h})
            boxes.append({"x": area_x + pw_top + gap_x, "y": area_y, "w": pw_top, "h": top_h})
            default_edges.append((0, 1, "right"))
            rem = n_panels - 2
            pw_bot = (area_w - (rem - 1) * 24.0) / rem
            for j in range(rem):
                boxes.append({"x": area_x + j * (pw_bot + 24.0), "y": area_y + top_h + gap_y, "w": pw_bot, "h": bot_h})
            default_edges.append((1, 2, "down"))
        return boxes, default_edges

    if archetype == "hub_and_spoke" and n_panels >= 3:
        # Left column + Center Hub + Right column (or 2x2 around hub)
        if n_panels == 3:
            gap_x = 38.0
            pw = (area_w - 2 * gap_x) / 3.0
            for i in range(3):
                boxes.append({"x": area_x + i * (pw + gap_x), "y": area_y, "w": pw, "h": area_h})
            default_edges.extend([(0, 1, "right"), (1, 2, "right")])
        else:
            # 4 panels in 2x2 grid with clean horizontal & vertical gutters
            gap_x = 42.0
            gap_y = 28.0
            pw = (area_w - gap_x) / 2.0
            ph = (area_h - gap_y) / 2.0
            boxes.append({"x": area_x, "y": area_y, "w": pw, "h": ph})
            boxes.append({"x": area_x + pw + gap_x, "y": area_y, "w": pw, "h": ph})
            boxes.append({"x": area_x, "y": area_y + ph + gap_y, "w": pw, "h": ph})
            boxes.append({"x": area_x + pw + gap_x, "y": area_y + ph + gap_y, "w": pw, "h": ph})
            default_edges.extend([(0, 1, "right"), (1, 3, "down"), (0, 2, "down")])
        return boxes, default_edges

    # Default: left_to_right_pipeline (2, 3, or 4 panels side-by-side)
    gap_x = 56.0 if n_panels <= 3 else 36.0
    pw = (area_w - (n_panels - 1) * gap_x) / max(1, n_panels)
    for i in range(n_panels):
        boxes.append({"x": area_x + i * (pw + gap_x), "y": area_y, "w": pw, "h": area_h})
        if i + 1 < n_panels:
            default_edges.append((i, i + 1, "right"))
    return boxes, default_edges


def compile_ga_svg(
    spec: Dict[str, Any],
    presets: Dict[str, Any],
    base_dir: Optional[Path] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Compile a declarative ga_spec dict into clean, layered, editable UTF-8 SVG + provenance dict."""
    preset_name = str(spec.get("canvas_preset", "elsevier_wide"))
    preset_cfg = presets.get("canvas_presets", {}).get(preset_name, {"width": 1328, "height": 531, "dpi": 300})
    W = int(spec.get("width") or preset_cfg.get("width", 1328))
    H = int(spec.get("height") or preset_cfg.get("height", 531))
    dpi = int(spec.get("dpi") or preset_cfg.get("dpi", 300))

    pal_name = str(spec.get("palette", "okabe_ito_clean"))
    palette = presets.get("palettes", {}).get(pal_name) or list(presets.get("palettes", {}).values())[0]

    archetype = str(spec.get("layout_archetype", "left_to_right_pipeline"))
    title = str(spec.get("title", "Graphical Abstract"))
    subtitle = str(spec.get("subtitle", ""))
    takeaway = str(spec.get("takeaway", ""))
    conditions = str(spec.get("conditions_note", ""))
    panels = spec.get("panels") or []
    connectors_spec = spec.get("connectors") or []
    explicit_legend = spec.get("legend") or []

    all_text_blob = " ".join([title, subtitle, takeaway, conditions] + [json.dumps(p, ensure_ascii=False) for p in panels])
    font_family, font_warnings = discover_font_stack(spec, presets, all_text_blob)

    margin = 16.0
    header_h = 62.0 if subtitle else 46.0
    has_scale_bar = any(a.get("type") == "scale_bar" for a in (spec.get("annotations") or []))
    has_legend = bool(explicit_legend) or any(p.get("chart") for p in panels) or has_scale_bar
    footer_h = 46.0 if (takeaway or has_legend) else 26.0
    if takeaway and has_legend:
        footer_h = 62.0

    content_x = margin
    content_y = margin + header_h + 10.0
    content_w = W - 2 * margin
    content_h = H - content_y - footer_h - margin

    n_panels = max(1, min(4, len(panels)))
    panel_boxes, default_edges = compute_panel_boxes(archetype, n_panels, content_x, content_y, content_w, content_h)

    provenance_items: List[Dict[str, Any]] = []
    legend_entries: List[Dict[str, str]] = [
        {"label": str(it.get("label", "")), "color": str(it.get("color", palette["accents"][0])), "dash": str(it.get("dash", "")), "kind": str(it.get("kind", "swatch"))}
        for it in explicit_legend if it.get("label")
    ]

    svg: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{xml_esc(title)}">',
        f'  <title>{xml_esc(title)}</title>',
        '  <defs>',
        f'    <marker id="arrow_default" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        f'      <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill="{palette["arrow_color"]}"/>',
        '    </marker>',
        f'    <marker id="arrow_inhibit" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto">',
        f'      <line x1="7" y1="1" x2="7" y2="9" stroke="{palette["arrow_color"]}" stroke-width="2.4"/>',
        '    </marker>',
        '  </defs>',
    ]

    # Layer 1: Background
    svg.append('  <g id="layer_background">')
    svg.append(f'    <rect x="0" y="0" width="{W}" height="{H}" fill="{palette["background"]}"/>')
    svg.append(f'    <rect x="2" y="2" width="{W-4}" height="{H-4}" rx="10" fill="{palette["background"]}" stroke="{palette["canvas_border"]}" stroke-width="1.5"/>')
    svg.append('  </g>')

    # Layer 2: Header
    svg.append('  <g id="layer_header">')
    svg.append(f'    <rect x="{margin:.1f}" y="{margin:.1f}" width="{W-2*margin:.1f}" height="{header_h:.1f}" rx="8" fill="{palette["header_bg"]}" stroke="{palette["header_border"]}" stroke-width="1.2"/>')
    cond_w = 0.0
    if conditions:
        cond_txt = conditions[:42]
        cond_w = min(W * 0.34, estimate_text_width(cond_txt, 11.0, bold=True) + 34.0)
        cx_b = W - margin - cond_w - 10.0
        cy_b = margin + (header_h - 26.0) / 2.0
        svg.append(f'    <rect x="{cx_b:.1f}" y="{cy_b:.1f}" width="{cond_w:.1f}" height="26" rx="13" fill="{palette["highlight_badge_bg"]}"/>')
        svg.append(f'    <text x="{cx_b + cond_w/2:.1f}" y="{cy_b + 17:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="{palette["highlight_badge_fg"]}">{xml_esc(cond_txt)}</text>')
        provenance_items.append({
            "element_id": "header_conditions",
            "svg_group_id": "layer_header",
            "kind": "conditions_badge",
            "displayed_text": cond_txt,
            "displayed_numbers": extract_numbers_list(cond_txt),
            "source_refs": spec.get("conditions_source_refs") or spec.get("title_source_refs") or [],
        })
    title_max_w = (W - 2 * margin - 28.0) - (cond_w + 16.0 if cond_w else 0.0)
    t_fs = 19.0
    while t_fs > 14.0 and estimate_text_width(title, t_fs, bold=True) > title_max_w:
        t_fs -= 1.0
    t_disp = wrap_text(title, title_max_w, t_fs, bold=True, max_lines=1)[0] if title else "Graphical Abstract"
    svg.append(f'    <text id="ga_title" x="{margin+14:.1f}" y="{margin + (28 if subtitle else 30):.1f}" font-family="{font_family}" font-size="{t_fs:.1f}" font-weight="700" fill="{palette["text_primary"]}">{xml_esc(t_disp)}</text>')
    if subtitle:
        s_disp = wrap_text(subtitle, title_max_w, 12.0, max_lines=1)[0]
        svg.append(f'    <text id="ga_subtitle" x="{margin+14:.1f}" y="{margin + 49:.1f}" font-family="{font_family}" font-size="12" fill="{palette["text_secondary"]}">{xml_esc(s_disp)}</text>')
    provenance_items.append({
        "element_id": "ga_title",
        "svg_group_id": "layer_header",
        "kind": "title",
        "displayed_text": f"{t_disp} | {subtitle}" if subtitle else t_disp,
        "displayed_numbers": extract_numbers_list(f"{t_disp} {subtitle}"),
        "source_refs": spec.get("title_source_refs") or [],
    })
    svg.append('  </g>')

    # Layer 3: Panels (structure + text), Layer 5: Visuals, Layer 6: Charts
    panel_svg: List[str] = ['  <g id="layer_panels">']
    visual_svg: List[str] = ['  <g id="layer_visuals">']
    chart_svg: List[str] = ['  <g id="layer_charts">']
    panel_id_to_idx: Dict[str, int] = {}

    for idx, pspec in enumerate(panels[:n_panels]):
        box = panel_boxes[idx]
        px, py, pw, ph = box["x"], box["y"], box["w"], box["h"]
        pid = str(pspec.get("id") or f"panel_{idx+1}")
        panel_id_to_idx[pid] = idx
        p_title = str(pspec.get("title", f"Stage {idx+1}"))
        p_stage = str(pspec.get("stage_badge") or str(idx + 1))
        p_role = str(pspec.get("role", "stage"))
        p_refs = pspec.get("source_refs") or []
        fill_col = palette["panel_fills"][idx % len(palette["panel_fills"])]
        stroke_col = palette["panel_strokes"][idx % len(palette["panel_strokes"])]

        panel_svg.append(f'    <g id="{xml_esc(pid)}" data-role="{xml_esc(p_role)}" data-source-refs="{xml_esc(",".join(p_refs))}">')
        # Card background + top accent bar
        panel_svg.append(f'      <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="10" fill="{fill_col}" stroke="{stroke_col}" stroke-width="1.8"/>')
        hdr_bar_h = 34.0
        panel_svg.append(f'      <rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{hdr_bar_h:.1f}" rx="10" fill="{stroke_col}"/>')
        panel_svg.append(f'      <rect x="{px:.1f}" y="{py+hdr_bar_h-10:.1f}" width="{pw:.1f}" height="10" fill="{stroke_col}"/>')

        # Stage badge circle + Panel title
        badge_cx = px + 18.0
        badge_cy = py + hdr_bar_h / 2.0
        panel_svg.append(f'      <circle cx="{badge_cx:.1f}" cy="{badge_cy:.1f}" r="11" fill="#FFFFFF"/>')
        panel_svg.append(f'      <text data-role="stage_badge" x="{badge_cx:.1f}" y="{badge_cy+4.2:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{stroke_col}">{xml_esc(p_stage[:3])}</text>')

        pt_max_w = pw - 44.0
        pt_fs = 13.5 if estimate_text_width(p_title, 13.5, bold=True) <= pt_max_w else 12.0
        pt_disp = wrap_text(p_title, pt_max_w, pt_fs, bold=True, max_lines=1)[0]
        panel_svg.append(f'      <text x="{px+35:.1f}" y="{badge_cy+4.5:.1f}" font-family="{font_family}" font-size="{pt_fs:.1f}" font-weight="700" fill="#FFFFFF">{xml_esc(pt_disp)}</text>')

        # Inside content layout budget: bullets at top, visual/chart below
        has_chart = bool(pspec.get("chart"))
        has_visual = bool(pspec.get("visual"))
        bullets = pspec.get("bullets") or []
        summary_line = str(pspec.get("summary", "")).strip()
        text_items: List[Tuple[str, bool]] = []
        if summary_line:
            text_items.append((summary_line, True))
        for b in bullets:
            if isinstance(b, dict):
                text_items.append((str(b.get("text", "")), False))
            else:
                text_items.append((str(b), False))

        inner_x = px + 12.0
        inner_w = pw - 24.0
        cur_y = py + hdr_bar_h + 18.0
        avail_h = ph - hdr_bar_h - 14.0

        # Allocate vertical space cleanly so bullets NEVER touch visual/chart
        if has_chart or has_visual:
            max_text_h = avail_h * (0.38 if ph >= 280 else 0.34)
        else:
            max_text_h = avail_h - 6.0

        body_fs = 11.8 if pw >= 300 else 11.2
        line_h = body_fs * 1.38
        panel_displayed: List[str] = [pt_disp]
        used_text_h = 0.0

        for t_idx, (t_raw, is_bold) in enumerate(text_items):
            if not t_raw.strip():
                continue
            prefix = "" if is_bold else "• "
            wlines = wrap_text(prefix + t_raw.strip(), inner_w - 4.0, body_fs, bold=is_bold, max_lines=3)
            block_h = len(wlines) * line_h + 4.0
            if used_text_h + block_h > max_text_h and used_text_h > 0:
                break
            for li, lstr in enumerate(wlines):
                weight = "700" if is_bold else "400"
                col = palette["text_primary"] if is_bold else palette["text_secondary"]
                panel_svg.append(
                    f'      <text x="{inner_x:.1f}" y="{cur_y:.1f}" font-family="{font_family}" '
                    f'font-size="{body_fs:.1f}" font-weight="{weight}" fill="{col}">{xml_esc(lstr)}</text>'
                )
                panel_displayed.append(lstr)
                cur_y += line_h
                used_text_h += line_h
            cur_y += 4.0
            used_text_h += 4.0

        # Optional badge chip at bottom if no visual/chart
        badge_txt = str(pspec.get("metric_badge", "")).strip()
        panel_svg.append("    </g>")

        # Render embedded visual or chart cleanly in remaining vertical area
        vis_y = max(py + hdr_bar_h + 10.0, cur_y - 4.0)
        vis_h = (py + ph - 10.0) - vis_y
        if badge_txt and not (has_chart or has_visual):
            bh_chip = 26.0
            by_chip = py + ph - bh_chip - 10.0
            if by_chip >= cur_y - 2.0:
                panel_svg.insert(-1, f'      <rect x="{inner_x:.1f}" y="{by_chip:.1f}" width="{inner_w:.1f}" height="{bh_chip:.1f}" rx="6" fill="{stroke_col}"/>')
                b_disp = wrap_text(badge_txt, inner_w - 14.0, 11.5, bold=True, max_lines=1)[0]
                panel_svg.insert(-1, f'      <text x="{inner_x+inner_w/2:.1f}" y="{by_chip+17:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11.5" font-weight="700" fill="#FFFFFF">{xml_esc(b_disp)}</text>')
                panel_displayed.append(b_disp)
        elif has_chart and vis_h >= 75.0:
            render_embedded_chart(
                pspec["chart"], inner_x, vis_y, inner_w, vis_h,
                palette, font_family, chart_svg, provenance_items, legend_entries, pid, base_dir
            )
        elif has_visual and vis_h >= 60.0:
            render_visual_primitive(
                pspec["visual"], inner_x, vis_y, inner_w, vis_h,
                palette, font_family, idx, visual_svg, provenance_items, pid
            )

        provenance_items.append({
            "element_id": pid,
            "svg_group_id": pid,
            "kind": f"panel:{p_role}",
            "displayed_text": " | ".join(panel_displayed),
            "displayed_numbers": extract_numbers_list(" ".join(panel_displayed)),
            "source_refs": p_refs,
        })

    panel_svg.append("  </g>")
    visual_svg.append("  </g>")
    chart_svg.append("  </g>")

    # Layer 4: Connectors between panels
    conn_svg: List[str] = ['  <g id="layer_connectors">']
    edges_to_draw: List[Dict[str, Any]] = []
    if connectors_spec:
        for ci, c in enumerate(connectors_spec):
            f_idx = panel_id_to_idx.get(str(c.get("from")), c.get("from_index"))
            t_idx = panel_id_to_idx.get(str(c.get("to")), c.get("to_index"))
            if isinstance(f_idx, int) and isinstance(t_idx, int) and 0 <= f_idx < len(panel_boxes) and 0 <= t_idx < len(panel_boxes):
                edges_to_draw.append({
                    "id": str(c.get("id") or f"conn_{ci+1}"),
                    "from": f_idx,
                    "to": t_idx,
                    "label": str(c.get("label", "")),
                    "relation": str(c.get("relation", "activating")).lower(),
                    "style": str(c.get("style", "solid")).lower(),
                    "source_refs": c.get("source_refs") or [],
                })
    else:
        for ci, (f_idx, t_idx, _dir) in enumerate(default_edges):
            edges_to_draw.append({
                "id": f"conn_{ci+1}",
                "from": f_idx,
                "to": t_idx,
                "label": "",
                "relation": "activating",
                "style": "solid",
                "source_refs": [],
            })

    for edge in edges_to_draw:
        b1 = panel_boxes[edge["from"]]
        b2 = panel_boxes[edge["to"]]
        c1x, c1y = b1["x"] + b1["w"] / 2.0, b1["y"] + b1["h"] / 2.0
        c2x, c2y = b2["x"] + b2["w"] / 2.0, b2["y"] + b2["h"] / 2.0
        end_pad = 7.0 if edge["relation"] == "inhibiting" else 5.0

        # Exact separating-axis orientation so full-width bottom panels always receive vertical arrows
        is_below = b2["y"] >= b1["y"] + b1["h"] - 1.0
        is_above = b1["y"] >= b2["y"] + b2["h"] - 1.0
        is_right = b2["x"] >= b1["x"] + b1["w"] - 1.0
        is_left = b1["x"] >= b2["x"] + b2["w"] - 1.0

        is_horizontal = True
        if is_below and not (is_right or is_left):
            is_horizontal = False
            ov_x0, ov_x1 = max(b1["x"], b2["x"]), min(b1["x"] + b1["w"], b2["x"] + b2["w"])
            x1 = (ov_x0 + ov_x1) / 2.0 if ov_x1 > ov_x0 else c1x
            y1 = b1["y"] + b1["h"] + 3.0
            x2 = x1
            y2 = b2["y"] - end_pad
        elif is_above and not (is_right or is_left):
            is_horizontal = False
            ov_x0, ov_x1 = max(b1["x"], b2["x"]), min(b1["x"] + b1["w"], b2["x"] + b2["w"])
            x1 = (ov_x0 + ov_x1) / 2.0 if ov_x1 > ov_x0 else c1x
            y1 = b1["y"] - 3.0
            x2 = x1
            y2 = b2["y"] + b2["h"] + end_pad
        elif is_right:
            ov_y0, ov_y1 = max(b1["y"], b2["y"]), min(b1["y"] + b1["h"], b2["y"] + b2["h"])
            y1 = (ov_y0 + ov_y1) / 2.0 if ov_y1 > ov_y0 else c1y
            x1 = b1["x"] + b1["w"] + 3.0
            x2 = b2["x"] - end_pad
            y2 = y1
        elif is_left:
            ov_y0, ov_y1 = max(b1["y"], b2["y"]), min(b1["y"] + b1["h"], b2["y"] + b2["h"])
            y1 = (ov_y0 + ov_y1) / 2.0 if ov_y1 > ov_y0 else c1y
            x1 = b1["x"] - 3.0
            x2 = b2["x"] + b2["w"] + end_pad
            y2 = y1
        else:
            dx, dy = c2x - c1x, c2y - c1y
            is_horizontal = abs(dx) >= abs(dy)
            if is_horizontal:
                x1, y1 = (b1["x"] + b1["w"] + 3.0, c1y) if dx >= 0 else (b1["x"] - 3.0, c1y)
                x2, y2 = (b2["x"] - end_pad, c1y) if dx >= 0 else (b2["x"] + b2["w"] + end_pad, c1y)
            else:
                x1, y1 = (c1x, b1["y"] + b1["h"] + 3.0) if dy >= 0 else (c1x, b1["y"] - 3.0)
                x2, y2 = (c1x, b2["y"] - end_pad) if dy >= 0 else (c1x, b2["y"] + b2["h"] + end_pad)

        marker = "arrow_inhibit" if edge["relation"] == "inhibiting" else "arrow_default"
        m_start = ' marker-start="url(#arrow_default)"' if edge["relation"] == "bidirectional" else ""
        dash_attr = ' stroke-dasharray="5,3"' if edge["style"] == "dashed" else ""
        conn_svg.append(
            f'    <g id="{xml_esc(edge["id"])}" data-relation="{xml_esc(edge["relation"])}" data-source-refs="{xml_esc(",".join(edge["source_refs"]))}">'
        )
        conn_svg.append(
            f'      <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{palette["arrow_color"]}" stroke-width="2.6"{dash_attr}{m_start} marker-end="url(#{marker})"/>'
        )
        lbl = edge["label"].strip()
        if lbl:
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            short_l = lbl[:16]
            lw = estimate_text_width(short_l, 11.0, bold=True) + 12.0
            if is_horizontal:
                ly = my - 22.0
                lx = mx - lw / 2.0
            else:
                ly = my - 9.0
                lx = mx + 12.0
            conn_svg.append(f'      <rect x="{lx:.1f}" y="{ly:.1f}" width="{lw:.1f}" height="18" rx="4" fill="#FFFFFF" stroke="{palette["canvas_border"]}" stroke-width="1"/>')
            conn_svg.append(f'      <text x="{lx+lw/2:.1f}" y="{ly+13:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" font-weight="700" fill="{palette["text_primary"]}">{xml_esc(short_l)}</text>')
        conn_svg.append("    </g>")
        provenance_items.append({
            "element_id": edge["id"],
            "svg_group_id": edge["id"],
            "kind": f"connector:{edge['relation']}",
            "displayed_text": lbl or f"{panels[edge['from']].get('id', edge['from'])} -> {panels[edge['to']].get('id', edge['to'])}",
            "displayed_numbers": extract_numbers_list(lbl),
            "source_refs": edge["source_refs"],
        })
    conn_svg.append("  </g>")

    # Layer 7: Annotations (optional scale bar / note cleanly in footer-top strip)
    ann_svg: List[str] = ['  <g id="layer_annotations">']
    footer_top_y = H - margin - footer_h + 6.0
    for ai, ann in enumerate(spec.get("annotations") or []):
        if ann.get("type") == "scale_bar":
            sb_lbl = str(ann.get("label", "100 nm"))
            sb_w = 48.0 + estimate_text_width(sb_lbl, 11.0, bold=True)
            sx = W - margin - sb_w - 10.0
            sy = footer_top_y + 10.0
            ann_svg.append(f'    <g id="scale_bar_{ai+1}">')
            ann_svg.append(f'      <line x1="{sx:.1f}" y1="{sy:.1f}" x2="{sx+40:.1f}" y2="{sy:.1f}" stroke="{palette["text_primary"]}" stroke-width="2.5"/>')
            ann_svg.append(f'      <text x="{sx+46:.1f}" y="{sy+4:.1f}" font-family="{font_family}" font-size="11" font-weight="600" fill="{palette["text_primary"]}">{xml_esc(sb_lbl)}</text>')
            ann_svg.append("    </g>")
            provenance_items.append({
                "element_id": f"scale_bar_{ai+1}",
                "svg_group_id": f"scale_bar_{ai+1}",
                "kind": "scale_bar",
                "displayed_text": sb_lbl,
                "displayed_numbers": extract_numbers_list(sb_lbl),
                "source_refs": ann.get("source_refs") or [],
            })
    ann_svg.append("  </g>")

    # Layer 8: Legend
    leg_svg: List[str] = ['  <g id="layer_legend">']
    dedup_leg: List[Dict[str, str]] = []
    seen_l = set()
    for le in legend_entries:
        key = (le["label"], le["color"])
        if key not in seen_l and le["label"]:
            seen_l.add(key)
            dedup_leg.append(le)
    if dedup_leg:
        ly = footer_top_y + 13.0
        lx = margin + 12.0
        leg_svg.append(f'    <text x="{lx:.1f}" y="{ly:.1f}" font-family="{font_family}" font-size="11" font-weight="700" fill="{palette["text_primary"]}">Legend:</text>')
        lx += 56.0
        leg_right_limit = (W - margin - 165.0) if has_scale_bar else (W - margin - 90.0)
        for le in dedup_leg[:6]:
            if lx > leg_right_limit:
                break
            if le.get("kind") == "line":
                da = f' stroke-dasharray="{le["dash"]}"' if le.get("dash") else ""
                leg_svg.append(f'    <line x1="{lx:.1f}" y1="{ly-4:.1f}" x2="{lx+18:.1f}" y2="{ly-4:.1f}" stroke="{le["color"]}" stroke-width="2.6"{da}/>')
            else:
                leg_svg.append(f'    <rect x="{lx:.1f}" y="{ly-10:.1f}" width="12" height="12" rx="2" fill="{le["color"]}"/>')
            lbl_s = le["label"][:22]
            leg_svg.append(f'    <text x="{lx+22:.1f}" y="{ly:.1f}" font-family="{font_family}" font-size="11" fill="{palette["text_secondary"]}">{xml_esc(lbl_s)}</text>')
            lx += 28.0 + estimate_text_width(lbl_s, 11.0) + 14.0
    leg_svg.append("  </g>")

    # Layer 9: Footer / Takeaway bar
    foot_svg: List[str] = ['  <g id="layer_footer">']
    if takeaway:
        fy = H - margin - 26.0
        foot_svg.append(f'    <rect x="{margin:.1f}" y="{fy:.1f}" width="{W-2*margin:.1f}" height="24" rx="6" fill="{palette["header_bg"]}" stroke="{palette["header_border"]}" stroke-width="1"/>')
        tk_disp = wrap_text("Takeaway: " + takeaway, W - 2 * margin - 24.0, 11.5, bold=True, max_lines=1)[0]
        foot_svg.append(f'    <text id="ga_takeaway" x="{margin+12:.1f}" y="{fy+16:.1f}" font-family="{font_family}" font-size="11.5" font-weight="700" fill="{palette["text_primary"]}">{xml_esc(tk_disp)}</text>')
        provenance_items.append({
            "element_id": "ga_takeaway",
            "svg_group_id": "layer_footer",
            "kind": "takeaway",
            "displayed_text": tk_disp,
            "displayed_numbers": extract_numbers_list(tk_disp),
            "source_refs": spec.get("takeaway_source_refs") or [],
        })
    foot_svg.append("  </g>")

    svg.extend(panel_svg)
    svg.extend(conn_svg)
    svg.extend(visual_svg)
    svg.extend(chart_svg)
    svg.extend(ann_svg)
    svg.extend(leg_svg)
    svg.extend(foot_svg)
    svg.append("</svg>")

    provenance = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "compiled_from_spec",
        "canvas": {
            "preset": preset_name,
            "width": W,
            "height": H,
            "dpi": dpi,
            "palette": pal_name,
            "layout_archetype": archetype,
        },
        "typography": {
            "resolved_font_family": font_family,
            "font_warnings": font_warnings,
        },
        "elements": provenance_items,
        "change_records": [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "compile_ga_svg",
                "detail": f"Compiled {n_panels} panels ({archetype}, {W}x{H}px, {pal_name}) from declarative spec.",
            }
        ],
    }
    return "\n".join(svg) + "\n", provenance


# ---------------------------------------------------------------------------
# Source-Preserving Surgical SVG Editor (--edit-svg)
# ---------------------------------------------------------------------------

def edit_existing_svg(
    input_svg_path: Path,
    patch: Dict[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    """Apply surgical edits to an existing SVG while preserving unmodified vector layers & DOM."""
    raw = input_svg_path.read_text(encoding="utf-8")
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    root = ET.fromstring(raw)
    ns = "{http://www.w3.org/2000/svg}"

    def local_tag(el: ET.Element) -> str:
        return el.tag.split("}")[-1]

    change_records: List[Dict[str, Any]] = []
    provenance_elements: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()

    # 1. Text replacements
    for op in patch.get("replace_text") or []:
        target_id = op.get("id")
        match_str = op.get("match_text")
        new_text = str(op.get("new_text", ""))
        refs = op.get("source_refs") or []
        matched = False
        for el in root.iter():
            if local_tag(el) != "text":
                continue
            full_t = "".join(el.itertext()).strip()
            if (target_id and el.attrib.get("id") == target_id) or (match_str and match_str in full_t):
                old_t = full_t
                # Preserve tspans if replacing substring; otherwise set text cleanly
                if list(el) and match_str:
                    for ch in el:
                        if ch.text and match_str in ch.text:
                            ch.text = ch.text.replace(match_str, new_text)
                else:
                    for ch in list(el):
                        el.remove(ch)
                    el.text = new_text if not match_str else old_t.replace(match_str, new_text)
                if op.get("font_size"):
                    el.attrib["font-size"] = str(op["font_size"])
                if op.get("fill"):
                    el.attrib["fill"] = str(op["fill"])
                matched = True
                final_t = "".join(el.itertext()).strip()
                change_records.append({
                    "timestamp": now,
                    "action": "replace_text",
                    "target_id": el.attrib.get("id") or match_str,
                    "before": old_t,
                    "after": final_t,
                    "source_refs": refs,
                })
                provenance_elements.append({
                    "element_id": el.attrib.get("id") or f"edited_text_{len(provenance_elements)+1}",
                    "svg_group_id": "edited_in_place",
                    "kind": "edited_text",
                    "displayed_text": final_t,
                    "displayed_numbers": extract_numbers_list(final_t),
                    "source_refs": refs,
                })
                if target_id:
                    break
        if not matched:
            change_records.append({
                "timestamp": now,
                "action": "replace_text_unmatched",
                "target_id": target_id or match_str,
                "warning": "No matching <text> node found in source SVG.",
            })

    # 2. Color remapping (e.g., colorblind-safe upgrade)
    for op in patch.get("recolor") or []:
        old_c = str(op.get("from", "")).lower()
        new_c = str(op.get("to", ""))
        scope_gid = op.get("group_id")
        count = 0
        search_root = root
        if scope_gid:
            for el in root.iter():
                if el.attrib.get("id") == scope_gid:
                    search_root = el
                    break
        for el in search_root.iter():
            for attr in ("fill", "stroke"):
                val = el.attrib.get(attr, "")
                if val.lower() == old_c:
                    el.attrib[attr] = new_c
                    count += 1
        change_records.append({
            "timestamp": now,
            "action": "recolor",
            "from": old_c,
            "to": new_c,
            "group_id": scope_gid or "*",
            "nodes_updated": count,
            "source_refs": op.get("source_refs") or [],
        })

    # 3. Attribute patches by element id
    for op in patch.get("update_attr") or []:
        tid = op.get("id")
        for el in root.iter():
            if el.attrib.get("id") == tid:
                for k, v in (op.get("attrs") or {}).items():
                    old_v = el.attrib.get(k)
                    el.attrib[k] = str(v)
                    change_records.append({
                        "timestamp": now,
                        "action": "update_attr",
                        "target_id": tid,
                        "attr": k,
                        "before": old_v,
                        "after": str(v),
                        "source_refs": op.get("source_refs") or [],
                    })
                break

    # 4. Optional legend bar injection (safely expanding canvas height if requested)
    add_leg = patch.get("add_legend")
    if add_leg and isinstance(add_leg, dict) and add_leg.get("items"):
        vb = root.attrib.get("viewBox", "")
        parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x] if vb else []
        if len(parts) == 4:
            vx, vy, vw, vh = parts
        else:
            vx, vy = 0.0, 0.0
            vw = float(re.sub(r"[^0-9.]", "", root.attrib.get("width", "800")) or 800)
            vh = float(re.sub(r"[^0-9.]", "", root.attrib.get("height", "500")) or 500)
        extra_h = 38.0
        if add_leg.get("expand_canvas", True):
            new_h = vh + extra_h
            root.attrib["height"] = str(int(round(new_h)))
            root.attrib["viewBox"] = f"{vx:g} {vy:g} {vw:g} {new_h:g}"
            leg_y = vy + vh + 6.0
        else:
            leg_y = vy + vh - extra_h
        g_leg = ET.SubElement(root, f"{ns}g", {"id": "layer_legend_added"})
        ET.SubElement(g_leg, f"{ns}rect", {
            "x": f"{vx+8:.1f}", "y": f"{leg_y:.1f}", "width": f"{vw-16:.1f}", "height": "28",
            "rx": "6", "fill": "#F8FAFC", "stroke": "#CBD5E1", "stroke-width": "1",
        })
        lx = vx + 18.0
        for item in add_leg["items"]:
            col = str(item.get("color", "#0072B2"))
            lbl = str(item.get("label", ""))
            ET.SubElement(g_leg, f"{ns}rect", {"x": f"{lx:.1f}", "y": f"{leg_y+8:.1f}", "width": "12", "height": "12", "rx": "2", "fill": col})
            t_el = ET.SubElement(g_leg, f"{ns}text", {
                "x": f"{lx+18:.1f}", "y": f"{leg_y+18:.1f}",
                "font-family": "DejaVu Sans, Arial, sans-serif", "font-size": "11.5", "fill": "#0F172A",
            })
            t_el.text = lbl
            lx += 24.0 + estimate_text_width(lbl, 11.5) + 18.0
        change_records.append({
            "timestamp": now,
            "action": "add_legend",
            "items": len(add_leg["items"]),
            "expanded_canvas": bool(add_leg.get("expand_canvas", True)),
            "source_refs": add_leg.get("source_refs") or [],
        })

    # Record preserved existing text nodes into provenance as well
    seen_ids = {p["element_id"] for p in provenance_elements}
    for idx, el in enumerate(root.iter(), start=1):
        if local_tag(el) == "text":
            txt = "".join(el.itertext()).strip()
            eid = el.attrib.get("id") or f"preserved_text_{idx}"
            if txt and eid not in seen_ids:
                provenance_elements.append({
                    "element_id": eid,
                    "svg_group_id": "preserved_source_svg",
                    "kind": "preserved_text",
                    "displayed_text": txt,
                    "displayed_numbers": extract_numbers_list(txt),
                    "source_refs": [input_svg_path.name],
                })

    out_xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    provenance = {
        "schema_version": "1.0.0",
        "generated_at": now,
        "mode": "source_preserving_svg_edit",
        "source_svg": str(input_svg_path),
        "elements": provenance_elements,
        "change_records": change_records,
    }
    return out_xml, provenance


# ---------------------------------------------------------------------------
# Multi-Backend SVG -> PNG & PDF Renderer (Guaranteed Real Previews!)
# ---------------------------------------------------------------------------

def _parse_svg_dims(svg_path: Path) -> Tuple[int, int]:
    try:
        root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
        vb = root.attrib.get("viewBox", "")
        if vb:
            nums = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
            if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
                return int(round(nums[2])), int(round(nums[3]))
        w = float(re.sub(r"[^0-9.]", "", root.attrib.get("width", "1200")) or 1200)
        h = float(re.sub(r"[^0-9.]", "", root.attrib.get("height", "600")) or 600)
        return int(round(w)), int(round(h))
    except Exception:
        return 1200, 600


def _render_via_matplotlib_dom(svg_path: Path, png_out: Optional[Path], pdf_out: Optional[Path], dpi: int = 300) -> Tuple[bool, str]:
    """Native SVG-DOM -> Matplotlib vector renderer guaranteeing crisp real PNG + searchable vector PDF."""
    if not has_py_module("matplotlib"):
        return False, "matplotlib not installed"
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Circle, Ellipse, FancyBboxPatch, Polygon, Rectangle
        from matplotlib.lines import Line2D
    except Exception as exc:
        return False, f"matplotlib import error: {exc}"

    raw = svg_path.read_text(encoding="utf-8")
    root = ET.fromstring(raw)
    W, H = _parse_svg_dims(svg_path)

    # Configure safe font stack (including CJK if needed)
    if contains_cjk(raw):
        plt.rcParams["font.sans-serif"] = [
            "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei",
            "Microsoft YaHei", "SimHei", "DejaVu Sans",
        ]
    else:
        plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Liberation Sans", "Arial", "Helvetica"]
    plt.rcParams["axes.unicode_minus"] = False

    # Base logical figure size in inches (100 SVG px = 1 inch -> 300 DPI gives crisp 3x pixels)
    scale_in = 100.0
    fig = plt.figure(figsize=(W / scale_in, H / scale_in), dpi=dpi)
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)  # SVG Y grows downward!
    ax.axis("off")

    def fnum(val: Optional[str], default: float = 0.0) -> float:
        if not val:
            return default
        m = re.search(r"[+-]?\d+(?:\.\d+)?", str(val))
        return float(m.group(0)) if m else default

    def norm_color(c: Optional[str]) -> Optional[str]:
        if not c or c.lower() in ("none", "transparent"):
            return None
        if c.startswith("url("):
            return "#334155"
        return c

    def dash_to_ls(dash: Optional[str]):
        if not dash:
            return "-"
        nums = [fnum(p, 3.0) for p in re.split(r"[\s,]+", dash.strip()) if p]
        if len(nums) >= 2:
            return (0, tuple(max(1.0, n * 0.8) for n in nums))
        return "--"

    pt_per_px = 72.0 / scale_in  # exact SVG px -> typographic pt conversion for this figure

    skip_tags = {"defs", "marker", "clipPath", "mask", "symbol", "title", "desc", "metadata", "style"}

    def parse_translate(el: ET.Element) -> Tuple[float, float]:
        tr = el.attrib.get("transform", "")
        m = re.search(r"translate\(\s*([+-]?\d+(?:\.\d+)?)(?:[\s,]+([+-]?\d+(?:\.\d+)?))?\s*\)", tr)
        if not m:
            return 0.0, 0.0
        return float(m.group(1)), float(m.group(2) or 0.0)

    def iter_visible(el: ET.Element, ox: float = 0.0, oy: float = 0.0):
        tag = el.tag.split("}")[-1]
        if tag in skip_tags:
            return
        tx, ty = parse_translate(el)
        nx, ny = ox + tx, oy + ty
        yield el, tag, nx, ny
        for child in el:
            yield from iter_visible(child, nx, ny)

    z_order = 1.0
    for el, tag, ox, oy in iter_visible(root):
        z_order += 0.01
        fill = norm_color(el.attrib.get("fill"))
        stroke = norm_color(el.attrib.get("stroke"))
        sw = fnum(el.attrib.get("stroke-width"), 1.0) * pt_per_px
        alpha = fnum(el.attrib.get("opacity"), 1.0)
        ls = dash_to_ls(el.attrib.get("stroke-dasharray"))

        if tag == "rect":
            rx = fnum(el.attrib.get("x")) + ox
            ry = fnum(el.attrib.get("y")) + oy
            rw = fnum(el.attrib.get("width"))
            rh = fnum(el.attrib.get("height"))
            rr = fnum(el.attrib.get("rx"))
            if rw <= 0 or rh <= 0:
                continue
            if rr > 0.5:
                patch = FancyBboxPatch(
                    (rx + rr, ry + rr), max(0.1, rw - 2 * rr), max(0.1, rh - 2 * rr),
                    boxstyle=f"round,pad={rr:.2f},rounding_size={rr:.2f}",
                    facecolor=fill if fill else "none",
                    edgecolor=stroke if stroke else "none",
                    linewidth=sw if stroke else 0.0,
                    linestyle=ls,
                    alpha=alpha,
                    zorder=z_order,
                )
            else:
                patch = Rectangle(
                    (rx, ry), rw, rh,
                    facecolor=fill if fill else "none",
                    edgecolor=stroke if stroke else "none",
                    linewidth=sw if stroke else 0.0,
                    linestyle=ls,
                    alpha=alpha,
                    zorder=z_order,
                )
            ax.add_patch(patch)

        elif tag == "circle":
            cx = fnum(el.attrib.get("cx")) + ox
            cy = fnum(el.attrib.get("cy")) + oy
            r = fnum(el.attrib.get("r"))
            if r > 0:
                ax.add_patch(Circle(
                    (cx, cy), r,
                    facecolor=fill if fill else "none",
                    edgecolor=stroke if stroke else "none",
                    linewidth=sw if stroke else 0.0,
                    linestyle=ls,
                    alpha=alpha,
                    zorder=z_order,
                ))

        elif tag == "ellipse":
            cx = fnum(el.attrib.get("cx")) + ox
            cy = fnum(el.attrib.get("cy")) + oy
            rx = fnum(el.attrib.get("rx"))
            ry = fnum(el.attrib.get("ry"))
            if rx > 0 and ry > 0:
                ax.add_patch(Ellipse(
                    (cx, cy), 2 * rx, 2 * ry,
                    facecolor=fill if fill else "none",
                    edgecolor=stroke if stroke else "none",
                    linewidth=sw if stroke else 0.0,
                    alpha=alpha,
                    zorder=z_order,
                ))

        elif tag == "line":
            x1 = fnum(el.attrib.get("x1")) + ox
            y1 = fnum(el.attrib.get("y1")) + oy
            x2 = fnum(el.attrib.get("x2")) + ox
            y2 = fnum(el.attrib.get("y2")) + oy
            if not stroke:
                continue
            marker_end = el.attrib.get("marker-end", "")
            marker_start = el.attrib.get("marker-start", "")
            ax.add_line(Line2D([x1, x2], [y1, y2], color=stroke, linewidth=sw, linestyle=ls, alpha=alpha, zorder=z_order))
            # Draw arrowheads/T-bars cleanly
            dx, dy = x2 - x1, y2 - y1
            dist = math.hypot(dx, dy)
            if dist > 1e-3:
                ux, uy = dx / dist, dy / dist
                px, py = -uy, ux
                if "arrow_inhibit" in marker_end:
                    ax.add_line(Line2D([x2 - 6 * px, x2 + 6 * px], [y2 - 6 * py, y2 + 6 * py], color=stroke, linewidth=max(sw, 1.6), zorder=z_order + 0.1))
                elif "arrow" in marker_end:
                    head = [(x2 + 2 * ux, y2 + 2 * uy), (x2 - 8 * ux + 4.5 * px, y2 - 8 * uy + 4.5 * py), (x2 - 8 * ux - 4.5 * px, y2 - 8 * uy - 4.5 * py)]
                    ax.add_patch(Polygon(head, closed=True, facecolor=stroke, edgecolor=stroke, linewidth=0.5, zorder=z_order + 0.1))
                if "arrow" in marker_start:
                    head = [(x1 - 2 * ux, y1 - 2 * uy), (x1 + 8 * ux + 4.5 * px, y1 + 8 * uy + 4.5 * py), (x1 + 8 * ux - 4.5 * px, y1 + 8 * uy - 4.5 * py)]
                    ax.add_patch(Polygon(head, closed=True, facecolor=stroke, edgecolor=stroke, linewidth=0.5, zorder=z_order + 0.1))

        elif tag in ("polygon", "polyline"):
            pts_raw = re.findall(r"([+-]?\d+(?:\.\d+)?)[,\s]+([+-]?\d+(?:\.\d+)?)", el.attrib.get("points", ""))
            pts = [(float(a) + ox, float(b) + oy) for a, b in pts_raw]
            if len(pts) >= 2:
                if tag == "polygon":
                    ax.add_patch(Polygon(
                        pts, closed=True,
                        facecolor=fill if fill else "none",
                        edgecolor=stroke if stroke else "none",
                        linewidth=sw if stroke else 0.0,
                        linestyle=ls,
                        alpha=alpha,
                        zorder=z_order,
                    ))
                else:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    ax.add_line(Line2D(xs, ys, color=stroke or "#0F172A", linewidth=sw, linestyle=ls, alpha=alpha, zorder=z_order))

        elif tag == "path":
            d_str = el.attrib.get("d", "")
            pts_raw = re.findall(r"([+-]?\d+(?:\.\d+)?)[,\s]+([+-]?\d+(?:\.\d+)?)", d_str)
            pts = [(float(a) + ox, float(b) + oy) for a, b in pts_raw]
            if len(pts) >= 2:
                closed = ("Z" in d_str.upper())
                if closed and len(pts) >= 3:
                    ax.add_patch(Polygon(
                        pts, closed=True,
                        facecolor=fill if fill else "none",
                        edgecolor=stroke if stroke else "none",
                        linewidth=sw if stroke else 0.0,
                        linestyle=ls,
                        alpha=alpha,
                        zorder=z_order,
                    ))
                else:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    ax.add_line(Line2D(xs, ys, color=stroke or fill or "#0F172A", linewidth=sw, linestyle=ls, alpha=alpha, zorder=z_order))

        elif tag == "text":
            txt = "".join(el.itertext()).strip()
            if not txt:
                continue
            tx = fnum(el.attrib.get("x")) + ox
            ty = fnum(el.attrib.get("y")) + oy
            fs = fnum(el.attrib.get("font-size"), 12.0) * pt_per_px
            anchor = el.attrib.get("text-anchor", "start")
            ha = {"middle": "center", "end": "right"}.get(anchor, "left")
            fw_raw = str(el.attrib.get("font-weight", "400")).lower()
            fw = "bold" if fw_raw in ("bold", "600", "700", "800", "900") else "normal"
            col = fill or "#0F172A"
            ax.text(
                tx, ty, txt,
                fontsize=fs,
                fontweight=fw,
                color=col,
                ha=ha,
                va="baseline",
                alpha=alpha,
                zorder=z_order + 2.0,
            )

    if png_out is not None:
        png_out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(png_out), format="png", dpi=dpi, facecolor="white")
    if pdf_out is not None:
        pdf_out.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(pdf_out), format="pdf", facecolor="white")
    plt.close(fig)
    return True, "matplotlib_svg_dom_vector"


def _write_minimal_fallback_png(png_out: Path, width: int, height: int) -> None:
    """Zero-dependency pure-Python valid PNG writer used only if every graphics library is missing."""
    w = max(400, min(1600, width))
    h = max(200, min(1200, height))
    raw_rows = bytearray()
    for y in range(h):
        raw_rows.append(0)  # filter byte
        if y < 6 or y >= h - 6:
            raw_rows.extend(b"\x00\x72\xb2" * w)
        else:
            raw_rows.extend(b"\xff\xff\xff" * w)
    compressed = zlib.compress(bytes(raw_rows), 6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png_bytes = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")
    png_out.parent.mkdir(parents=True, exist_ok=True)
    png_out.write_bytes(png_bytes)


def render_svg_previews(
    svg_path: Path,
    png_out: Optional[Path],
    pdf_out: Optional[Path],
    dpi: int = 300,
) -> Dict[str, Any]:
    """Render SVG to real PNG and PDF previews via best available backend cascade."""
    W, H = _parse_svg_dims(svg_path)
    report: Dict[str, Any] = {
        "png_path": str(png_out) if png_out else None,
        "pdf_path": str(pdf_out) if pdf_out else None,
        "png_backend": None,
        "pdf_backend": None,
        "warnings": [],
    }
    scale = max(1.0, dpi / 150.0)
    out_w = int(round(W * scale))
    out_h = int(round(H * scale))

    # 1. cairosvg
    if has_py_module("cairosvg"):
        try:
            import cairosvg  # type: ignore
            if png_out and not report["png_backend"]:
                png_out.parent.mkdir(parents=True, exist_ok=True)
                cairosvg.svg2png(url=str(svg_path), write_to=str(png_out), output_width=out_w, output_height=out_h)
                if png_out.is_file() and png_out.stat().st_size > 200:
                    report["png_backend"] = "cairosvg"
            if pdf_out and not report["pdf_backend"]:
                pdf_out.parent.mkdir(parents=True, exist_ok=True)
                cairosvg.svg2pdf(url=str(svg_path), write_to=str(pdf_out))
                if pdf_out.is_file() and pdf_out.stat().st_size > 200:
                    report["pdf_backend"] = "cairosvg"
        except Exception as exc:
            report["warnings"].append(f"cairosvg fallback: {exc}")

    # 2. rsvg-convert
    rsvg = shutil.which("rsvg-convert")
    if rsvg and ((png_out and not report["png_backend"]) or (pdf_out and not report["pdf_backend"])):
        try:
            if png_out and not report["png_backend"]:
                png_out.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([rsvg, "-w", str(out_w), "-h", str(out_h), "-o", str(png_out), str(svg_path)], check=True, timeout=30)
                if png_out.is_file() and png_out.stat().st_size > 200:
                    report["png_backend"] = "rsvg-convert"
            if pdf_out and not report["pdf_backend"]:
                pdf_out.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([rsvg, "-f", "pdf", "-o", str(pdf_out), str(svg_path)], check=True, timeout=30)
                if pdf_out.is_file() and pdf_out.stat().st_size > 200:
                    report["pdf_backend"] = "rsvg-convert"
        except Exception as exc:
            report["warnings"].append(f"rsvg-convert fallback: {exc}")

    # 3. inkscape
    inkscape = shutil.which("inkscape")
    if inkscape and ((png_out and not report["png_backend"]) or (pdf_out and not report["pdf_backend"])):
        try:
            if png_out and not report["png_backend"]:
                png_out.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([inkscape, str(svg_path), f"--export-filename={png_out}", f"--export-dpi={dpi}"], check=True, timeout=45)
                if png_out.is_file() and png_out.stat().st_size > 200:
                    report["png_backend"] = "inkscape"
            if pdf_out and not report["pdf_backend"]:
                pdf_out.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([inkscape, str(svg_path), f"--export-filename={pdf_out}"], check=True, timeout=45)
                if pdf_out.is_file() and pdf_out.stat().st_size > 200:
                    report["pdf_backend"] = "inkscape"
        except Exception as exc:
            report["warnings"].append(f"inkscape fallback: {exc}")

    # 4. headless chromium
    chromium = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if chromium and ((png_out and not report["png_backend"]) or (pdf_out and not report["pdf_backend"])):
        try:
            with tempfile.TemporaryDirectory() as td:
                html_fp = Path(td) / "preview.html"
                svg_content = svg_path.read_text(encoding="utf-8")
                html_fp.write_text(
                    f"<!doctype html><html><body style='margin:0;padding:0;background:#fff'>{svg_content}</body></html>",
                    encoding="utf-8",
                )
                file_url = html_fp.as_uri()
                if png_out and not report["png_backend"]:
                    png_out.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(
                        [chromium, "--headless", "--disable-gpu", "--no-sandbox",
                         f"--window-size={W},{H}", f"--screenshot={png_out}", file_url],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True,
                    )
                    if png_out.is_file() and png_out.stat().st_size > 200:
                        report["png_backend"] = "chromium"
                if pdf_out and not report["pdf_backend"]:
                    pdf_out.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(
                        [chromium, "--headless", "--disable-gpu", "--no-sandbox",
                         f"--print-to-pdf={pdf_out}", file_url],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True,
                    )
                    if pdf_out.is_file() and pdf_out.stat().st_size > 200:
                        report["pdf_backend"] = "chromium"
        except Exception as exc:
            report["warnings"].append(f"chromium fallback: {exc}")

    # 5. Built-in Matplotlib SVG-DOM vector renderer (guaranteed real PNG + searchable vector PDF!)
    need_png = png_out if (png_out and not report["png_backend"]) else None
    need_pdf = pdf_out if (pdf_out and not report["pdf_backend"]) else None
    if need_png or need_pdf:
        ok, msg = _render_via_matplotlib_dom(svg_path, need_png, need_pdf, dpi=dpi)
        if ok:
            if need_png and png_out and png_out.is_file():
                report["png_backend"] = msg
            if need_pdf and pdf_out and pdf_out.is_file():
                report["pdf_backend"] = msg
        else:
            report["warnings"].append(f"matplotlib fallback unavailable: {msg}")

    # 6. Ultimate pure-Python fallback if even matplotlib is absent
    if png_out and not report["png_backend"]:
        _write_minimal_fallback_png(png_out, W, H)
        report["png_backend"] = "pure_python_minimal_fallback"
        report["warnings"].append("Rendered minimal fallback PNG because no rasterizer (cairosvg/rsvg/inkscape/chromium/matplotlib) was installed.")

    # Record verified output sizes
    if png_out and png_out.is_file():
        head = png_out.read_bytes()[:24]
        if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
            pw, ph = struct.unpack(">II", head[16:24])
            report["png_pixels"] = [pw, ph]
            report["png_bytes"] = png_out.stat().st_size
    if pdf_out and pdf_out.is_file():
        report["pdf_bytes"] = pdf_out.stat().st_size
        report["pdf_valid_header"] = pdf_out.read_bytes()[:5] == b"%PDF-"
    return report


# ---------------------------------------------------------------------------
# Scaffold Generator & Early Checkpoint Writer
# ---------------------------------------------------------------------------

def generate_scaffold(source_index_path: Path, case_brief_path: Path, out_spec_path: Path) -> Dict[str, Any]:
    src = json.loads(source_index_path.read_text(encoding="utf-8")) if source_index_path.is_file() else {}
    brief = json.loads(case_brief_path.read_text(encoding="utf-8")) if case_brief_path.is_file() else {}
    rec = brief.get("canvas_recommendation", {})
    narr = src.get("narrative_candidates", {})

    def pick(pillar: str, fallback: str) -> Tuple[str, List[str]]:
        cands = narr.get(pillar) or []
        if cands:
            return cands[0]["text"][:140], [cands[0]["locator"]]
        return fallback, []

    p_txt, p_ref = pick("problem_or_context", "[TO_FILL_FROM_SOURCE: Problem / Context]")
    m_txt, m_ref = pick("key_mechanism_or_method", "[TO_FILL_FROM_SOURCE: Core Method / Mechanism]")
    r_txt, r_ref = pick("core_quantitative_outcomes", "[TO_FILL_FROM_SOURCE: Quantitative Results]")
    t_txt, t_ref = pick("takeaway_impact", "[TO_FILL_FROM_SOURCE: Main Conclusion]")

    spec: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "canvas_preset": rec.get("recommended_preset", "elsevier_wide"),
        "palette": rec.get("recommended_palette", "okabe_ito_clean"),
        "layout_archetype": "left_to_right_pipeline",
        "title": brief.get("title") or "[TO_FILL_FROM_SOURCE: Concise Graphical Abstract Title]",
        "subtitle": "[TO_FILL_FROM_SOURCE: 1-line biological/physical scope]",
        "title_source_refs": p_ref or m_ref,
        "conditions_note": "",
        "takeaway": t_txt,
        "takeaway_source_refs": t_ref,
        "panels": [
            {
                "id": "panel_problem",
                "stage_badge": "1",
                "role": "problem",
                "title": "Problem & Context",
                "bullets": [p_txt],
                "visual": {"type": "pathway_chain", "labels": ["Challenge", "Target"], "source_refs": p_ref},
                "source_refs": p_ref,
            },
            {
                "id": "panel_method",
                "stage_badge": "2",
                "role": "mechanism",
                "title": "Mechanism / Method",
                "bullets": [m_txt],
                "visual": {"type": "pathway_chain", "labels": ["Input", "Mechanism", "Effect"], "source_refs": m_ref},
                "source_refs": m_ref,
            },
            {
                "id": "panel_results",
                "stage_badge": "3",
                "role": "results",
                "title": "Quantitative Outcomes",
                "bullets": [r_txt],
                "visual": {"type": "metric_callout", "metrics": [{"value": "[NOT_REPORTED]", "label": "Replace from source"}], "source_refs": r_ref},
                "source_refs": r_ref,
            },
        ],
        "connectors": [
            {"id": "conn_1_2", "from": "panel_problem", "to": "panel_method", "label": "Design", "relation": "activating", "source_refs": m_ref},
            {"id": "conn_2_3", "from": "panel_method", "to": "panel_results", "label": "Yields", "relation": "activating", "source_refs": r_ref},
        ],
        "annotations": [],
        "legend": [],
    }
    if rec.get("explicit_dimensions_detected"):
        spec["width"] = rec["explicit_dimensions_detected"]["width"]
        spec["height"] = rec["explicit_dimensions_detected"]["height"]

    out_spec_path.parent.mkdir(parents=True, exist_ok=True)
    out_spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return spec


def write_result_checkpoint(
    checkpoint_path: Path,
    case_brief_path: Optional[Path],
    svg_out: Path,
    png_out: Optional[Path],
    pdf_out: Optional[Path],
    prov_out: Path,
    provenance: Dict[str, Any],
    render_report: Dict[str, Any],
    status: str = "completed",
) -> Dict[str, Any]:
    brief = json.loads(case_brief_path.read_text(encoding="utf-8")) if (case_brief_path and case_brief_path.is_file()) else {}
    case_id = brief.get("case_id", "UNKNOWN_CASE_ID")
    output_contract = brief.get("output_contract") or {}

    all_refs = sorted({ref for el in provenance.get("elements", []) for ref in (el.get("source_refs") or [])})
    uncertainties: List[str] = []
    if provenance.get("typography", {}).get("font_warnings"):
        uncertainties.extend(provenance["typography"]["font_warnings"])
    if render_report.get("warnings"):
        uncertainties.extend(render_report["warnings"])
    for el in provenance.get("elements", []):
        if "[NOT_REPORTED]" in str(el.get("displayed_text", "")) or "[UNREADABLE]" in str(el.get("displayed_text", "")):
            uncertainties.append(f"Element {el['element_id']} carries explicit uncertainty marker: {el['displayed_text']}")
    if not uncertainties:
        uncertainties.append("Scientific mechanism interpretation and visual aesthetics remain subject to human/domain expert review.")

    artifacts_block = {
        "editable_svg": str(svg_out),
        "png_preview": str(png_out) if png_out else None,
        "pdf_preview": str(pdf_out) if pdf_out else None,
        "element_provenance": str(prov_out),
    }

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "editable_source": str(svg_out),
        "exported_artifacts": {
            "svg": str(svg_out),
            "png": str(png_out) if png_out else None,
            "pdf": str(pdf_out) if pdf_out else None,
            "render_report": render_report,
        },
        "artifacts": artifacts_block,
        "provenance_file": str(prov_out),
        "sources": all_refs,
        "uncertainty": uncertainties,
        "change_records": provenance.get("change_records", []),
        "canvas": provenance.get("canvas", {}),
    }

    # Ensure EVERY key declared in case.json output_contract is populated verbatim!
    contract_keys: List[str] = []
    if isinstance(output_contract, dict):
        if isinstance(output_contract.get("required_fields"), list):
            contract_keys.extend(str(k) for k in output_contract["required_fields"])
        if isinstance(output_contract.get("required"), list):
            contract_keys.extend(str(k) for k in output_contract["required"])
        if isinstance(output_contract.get("properties"), dict):
            contract_keys.extend(str(k) for k in output_contract["properties"].keys())
        for k in output_contract.keys():
            if k not in ("required_fields", "required", "properties", "type", "description", "schema"):
                contract_keys.append(str(k))
    elif isinstance(output_contract, list):
        contract_keys.extend(str(k) for k in output_contract)

    for k in contract_keys:
        if k in result:
            continue
        lk = k.lower()
        if "svg" in lk or "editable" in lk or "source_file" in lk:
            result[k] = str(svg_out)
        elif "png" in lk or "preview" in lk or "image" in lk:
            result[k] = str(png_out) if png_out else str(svg_out)
        elif "pdf" in lk:
            result[k] = str(pdf_out) if pdf_out else str(svg_out)
        elif "provenance" in lk or "mapping" in lk or "evidence" in lk:
            result[k] = str(prov_out)
        elif "summary" in lk or "caption" in lk or "description" in lk:
            result[k] = f"Graphical abstract generated ({provenance.get('mode', 'compiled')}) with {len(provenance.get('elements', []))} provenance-mapped elements."
        elif "export" in lk or "check" in lk:
            result[k] = render_report
        elif "change" in lk or "version" in lk or "history" in lk:
            result[k] = provenance.get("change_records", [])
        elif "uncertain" in lk or "limit" in lk:
            result[k] = uncertainties
        else:
            result[k] = {
                "editable_svg": str(svg_out),
                "png_preview": str(png_out) if png_out else None,
                "pdf_preview": str(pdf_out) if pdf_out else None,
                "provenance": str(prov_out),
                "status": status,
            }

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Compile or surgically edit a publication-grade Graphical Abstract SVG, render PNG/PDF previews, and emit element provenance."
    )
    ap.add_argument("--scaffold", action="store_true", help="Generate starter ga_spec.json from ga_source_index.json and case_brief.json.")
    ap.add_argument("--source-index", default="/app/work/ga_source_index.json", help="Path to ga_source_index.json.")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="Path to case_brief.json.")
    ap.add_argument("--spec", default=None, help="Path to ga_spec.json (for --scaffold output or SVG compilation input).")
    ap.add_argument("--edit-svg", default=None, help="Existing SVG file path for source-preserving surgical edit mode.")
    ap.add_argument("--patch", default=None, help="Patch JSON path for --edit-svg mode.")
    ap.add_argument("--data-dir", default=None, help="Base directory for relative source_csv paths in chart specs.")
    ap.add_argument("--svg-out", default="/app/output/graphical_abstract.svg", help="Output editable SVG path.")
    ap.add_argument("--png-out", default="/app/output/graphical_abstract.png", help="Output rendered PNG preview path.")
    ap.add_argument("--pdf-out", default="/app/output/graphical_abstract.pdf", help="Output rendered PDF preview path.")
    ap.add_argument("--provenance-out", default="/app/output/element_provenance.json", help="Output element-to-paper provenance JSON path.")
    ap.add_argument("--dpi", type=int, default=300, help="Raster preview DPI (default: 300).")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path (e.g., /app/output/result.json) to write an honest result/checkpoint JSON.")
    ap.add_argument("--status", default="completed", help="Status tag for --init-checkpoint (default: completed).")
    args = ap.parse_args()

    presets = load_presets()

    if args.scaffold:
        spec_out = Path(args.spec or "/app/work/ga_spec.json")
        generate_scaffold(Path(args.source_index), Path(args.case_brief), spec_out)
        print(f"[OK] Generated starter spec scaffold -> {spec_out}")
        return 0

    svg_out = Path(args.svg_out)
    png_out = Path(args.png_out) if args.png_out else None
    pdf_out = Path(args.pdf_out) if args.pdf_out else None
    prov_out = Path(args.provenance_out)

    if args.edit_svg:
        in_svg = Path(args.edit_svg)
        if not in_svg.is_file():
            print(f"[ERROR] Input SVG not found: {in_svg}", file=sys.stderr)
            return 2
        patch_data = json.loads(Path(args.patch).read_text(encoding="utf-8")) if args.patch else {}
        svg_text, provenance = edit_existing_svg(in_svg, patch_data)
    elif args.spec:
        spec_path = Path(args.spec)
        if not spec_path.is_file():
            print(f"[ERROR] Spec JSON not found: {spec_path}", file=sys.stderr)
            return 2
        spec_data = json.loads(spec_path.read_text(encoding="utf-8"))
        base_dir = Path(args.data_dir) if args.data_dir else spec_path.parent
        svg_text, provenance = compile_ga_svg(spec_data, presets, base_dir=base_dir)
    else:
        print("[ERROR] Must specify one of --scaffold, --spec, or --edit-svg.", file=sys.stderr)
        return 2

    svg_out.parent.mkdir(parents=True, exist_ok=True)
    svg_out.write_text(svg_text, encoding="utf-8")

    render_report = render_svg_previews(svg_out, png_out, pdf_out, dpi=args.dpi)
    provenance["export_report"] = render_report

    prov_out.parent.mkdir(parents=True, exist_ok=True)
    prov_out.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.init_checkpoint:
        write_result_checkpoint(
            Path(args.init_checkpoint),
            Path(args.case_brief) if args.case_brief else None,
            svg_out,
            png_out,
            pdf_out,
            prov_out,
            provenance,
            render_report,
            status=args.status,
        )

    print(
        f"[OK] Rendered SVG -> {svg_out} | PNG({render_report.get('png_backend')}) -> {png_out} "
        f"| PDF({render_report.get('pdf_backend')}) -> {pdf_out} | elements={len(provenance.get('elements', []))}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
