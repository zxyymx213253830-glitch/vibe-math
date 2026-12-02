#!/usr/bin/env python3
"""Script 2: Deterministic Layered SVG Compiler, Surgical SVG Editor & Multi-Backend PNG/PDF Renderer.

Supports three deterministic modes:
1. --scaffold: Generates a provenance-linked declarative diagram_spec.json starter from Script 1's source index.
2. --spec: Compiles an experimental apparatus schematic, multi-phase technical roadmap, or numbered process
   flowchart into layered editable diagram.svg + diagram.mmd + 300-DPI diagram.png + vector diagram.pdf
   + diagram_provenance.json (with optional Harbor result.json early checkpointing).
3. --edit-svg + --patch: Performs source-preserving surgical DOM editing on an existing input SVG without
   redrawing untouched layers, logs element-level change_records, and renders updated PNG/PDF previews.

Python 3.8+ stdlib baseline for SVG compilation, orthogonal routing, collision-free label placement,
and surgical XML editing; multi-backend real PNG/PDF rendering via rsvg-convert -> cairosvg -> inkscape
-> built-in matplotlib SVG-DOM vector renderer -> stdlib fallback.
"""
import argparse
import copy
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape


SCRIPT_VERSION = "1.0.0"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"


def load_palette_resources():
    """Load reusable symbol/palette definitions from sibling ../resources/diagram_symbols_palettes.json."""
    here = os.path.dirname(os.path.abspath(__file__))
    res_path = os.path.normpath(os.path.join(here, "..", "resources", "diagram_symbols_palettes.json"))
    if os.path.isfile(res_path):
        with open(res_path, "r", encoding="utf-8") as f:
            return json.load(f)
    # Minimal inline fallback if run standalone outside package tree
    return {
        "font_stacks": {"sans_cjk_safe": ["Noto Sans CJK SC", "Microsoft YaHei", "DejaVu Sans", "sans-serif"]},
        "wcag_surface_pairs": {
            "canvas_bg": "#FFFFFF", "text_primary": "#111827", "text_secondary": "#374151",
            "text_muted": "#4B5563", "border_neutral": "#475569",
            "zone_fill_blue": "#F0F6FC", "zone_stroke_blue": "#3B72A6",
            "not_reported_fill": "#FEF2F2", "not_reported_stroke": "#B91C1C", "not_reported_text": "#991B1B",
            "inset_fill": "#FFFDF5", "inset_stroke": "#9A5B00",
        },
        "flow_styles": {
            "fluid": {"label": "Fluid Stream", "stroke": "#0072B2", "label_color": "#005587", "stroke_width": 2.6, "dasharray": "", "marker": "arrow-fluid"},
            "optical": {"label": "Optical Path", "stroke": "#D55E00", "label_color": "#A34500", "stroke_width": 2.5, "dasharray": "10,3,2,3", "marker": "arrow-optical"},
            "data": {"label": "Signal / DAQ", "stroke": "#008764", "label_color": "#006349", "stroke_width": 2.2, "dasharray": "5,4", "marker": "arrow-data"},
            "feedback": {"label": "Feedback / Loop", "stroke": "#A84A80", "label_color": "#7E2F5D", "stroke_width": 2.3, "dasharray": "6,3", "marker": "arrow-feedback"},
            "dependency": {"label": "Progression", "stroke": "#1F4E79", "label_color": "#163A5A", "stroke_width": 2.5, "dasharray": "", "marker": "arrow-dependency"},
        },
        "equipment_glyphs": {
            "generic": {"category": "general", "fill": "#F8FAFC", "stroke": "#334155", "accent": "#1E293B", "glyph_kind": "box_module"},
        },
        "phase_header_palettes": [
            {"fill": "#1E3A5F", "text": "#FFFFFF", "lane_fill": "#F3F7FB", "lane_stroke": "#93B4D8"},
            {"fill": "#14532D", "text": "#FFFFFF", "lane_fill": "#F2FAF5", "lane_stroke": "#86C5A2"},
            {"fill": "#7C2D12", "text": "#FFFFFF", "lane_fill": "#FDF6F2", "lane_stroke": "#D8A48F"},
            {"fill": "#4C1D95", "text": "#FFFFFF", "lane_fill": "#F7F4FC", "lane_stroke": "#B59AD9"},
        ],
    }


def detect_best_cjk_font():
    """Find a static (non-VF, regular/bold) installed CJK-capable sans-serif font on Linux/Windows/macOS."""
    preferred = [
        "Noto Sans CJK SC", "Source Han Sans SC",
        "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Droid Sans Fallback",
        "Microsoft YaHei", "SimHei", "PingFang SC", "Hiragino Sans GB", "Noto Sans SC",
    ]
    found = set()
    if shutil.which("fc-list"):
        try:
            proc = subprocess.run(
                ["fc-list", ":lang=zh", "family"],
                capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace"
            )
            if proc.returncode == 0:
                for ln in proc.stdout.splitlines():
                    for fam in ln.split(","):
                        if fam.strip():
                            found.add(fam.strip())
        except Exception:
            pass
    try:
        from matplotlib import font_manager  # type: ignore
        for f in font_manager.fontManager.ttflist:
            fname = os.path.basename(getattr(f, "fname", "") or "").lower()
            weight = getattr(f, "weight", 400)
            if "-vf." in fname or "variable" in fname:
                continue
            if isinstance(weight, (int, float)) and weight < 350:
                continue
            found.add(f.name)
    except Exception:
        pass
    for p in preferred:
        if p in found:
            return p
    return None


def contains_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", text or ""))


def estimate_text_width(text, font_size):
    """Conservative text width estimator accounting for CJK full-width vs Latin characters."""
    if not text:
        return 0.0
    total = 0.0
    for ch in text:
        o = ord(ch)
        if 0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF:
            total += 1.02 * font_size
        elif ch in "MW@#%&":
            total += 0.78 * font_size
        elif ch in "ilI1.,:;|!'\" ":
            total += 0.34 * font_size
        elif ch.isupper():
            total += 0.68 * font_size
        else:
            total += 0.56 * font_size
    return total


def wrap_text(text, max_px, font_size, max_lines=4):
    """Wrap English/Chinese text to fit within max_px width cleanly."""
    if not text:
        return []
    text = " ".join(str(text).split())
    if estimate_text_width(text, font_size) <= max_px:
        return [text]

    lines = []
    # Tokenize keeping CJK characters individually splittable and Latin words intact
    tokens = re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]|[A-Za-z0-9_.\-+/:%°℃μΩ()\[\]]+|\s+|.", text)
    cur = ""
    for tok in tokens:
        if tok.isspace() and not cur:
            continue
        cand = cur + tok
        if estimate_text_width(cand.strip(), font_size) <= max_px or not cur.strip():
            cur = cand
        else:
            lines.append(cur.strip())
            cur = "" if tok.isspace() else tok
            if len(lines) >= max_lines - 1:
                break
    if cur.strip():
        rem_idx = text.find(cur.strip())
        if len(lines) == max_lines - 1 and rem_idx >= 0:
            # Put remaining text on last line, trimming only if hugely overflowing
            tail = cur.strip()
            while len(tail) > 4 and estimate_text_width(tail, font_size) > max_px:
                tail = tail[:-1]
            lines.append(tail)
        else:
            lines.append(cur.strip())
    return lines[:max_lines]


def slugify_id(raw, prefix="n"):
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(raw or "")).strip("_")
    if not s or not s[0].isalpha():
        s = f"{prefix}_{s}" if s else f"{prefix}_1"
    return s[:48]


def box_intersects(a, b, pad=2.0):
    """Check whether two AABB boxes (x1, y1, x2, y2) overlap with margin pad."""
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def segment_intersects_box(p1, p2, box, pad=6.0):
    """Check if an axis-aligned segment p1->p2 intersects expanded AABB box."""
    x1, y1 = p1
    x2, y2 = p2
    bx1, by1, bx2, by2 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    if abs(x1 - x2) < 1e-6:  # vertical
        if bx1 < x1 < bx2:
            lo, hi = min(y1, y2), max(y1, y2)
            return hi > by1 and lo < by2
    elif abs(y1 - y2) < 1e-6:  # horizontal
        if by1 < y1 < by2:
            lo, hi = min(x1, x2), max(x1, x2)
            return hi > bx1 and lo < bx2
    return False


# =============================================================================
# MODE A: SCAFFOLD GENERATOR
# =============================================================================

def generate_scaffold(source_index_path, out_path, mode="auto"):
    """Generate a starter declarative diagram_spec.json from Script 1's diagram_source_index.json."""
    with open(source_index_path, "r", encoding="utf-8") as f:
        idx = json.load(f)

    case_meta = idx.get("case_meta", {})
    entities = idx.get("extracted_entities", {})
    rec_mode = case_meta.get("recommended_mode", "apparatus_schematic")
    if mode == "auto":
        mode = "apparatus_schematic" if rec_mode == "svg_edit" else rec_mode

    title = case_meta.get("title") or case_meta.get("case_id") or "Scientific Diagram (Draft)"
    nodes = []
    edges = []
    zones = []
    phases = []

    if mode == "technical_roadmap":
        steps = entities.get("process_steps", [])
        if not steps:
            steps = [
                {"step_token": "1", "description": "Phase 1: Input & Preparation [VERIFY]", "source_locator": "task.md:L1"},
                {"step_token": "2", "description": "Phase 2: Core Experimental Execution [VERIFY]", "source_locator": "task.md:L1"},
                {"step_token": "3", "description": "Phase 3: Characterization & Validation [VERIFY]", "source_locator": "task.md:L1"},
            ]
        # Group into up to 4 phases
        n_phases = min(4, max(2, min(len(steps), 4)))
        for pi in range(n_phases):
            phases.append({
                "id": f"phase_{pi + 1}",
                "title": f"Phase {pi + 1}",
                "subtitle": "[Refine from source]",
                "milestone": f"M{pi + 1}: [NOT_REPORTED]",
                "source_locator": steps[min(pi, len(steps) - 1)].get("source_locator", ""),
            })
        for si, st in enumerate(steps[:12]):
            pid = f"phase_{(si % n_phases) + 1}"
            nid = f"step_{si + 1}"
            nodes.append({
                "id": nid,
                "label": st["description"][:64],
                "subtitle": "",
                "phase": pid,
                "row": si // n_phases,
                "step_num": str(st.get("step_token", si + 1)),
                "glyph": "generic",
                "params": [],
                "source_locator": st.get("source_locator", ""),
            })
            if si > 0:
                edges.append({
                    "id": f"e_{si}",
                    "from": f"step_{si}",
                    "to": nid,
                    "flow_type": "dependency",
                    "label": "",
                    "source_locator": st.get("source_locator", ""),
                })
    else:
        comps = entities.get("components", [])[:10]
        if not comps:
            comps = [{"name": "Primary Module [VERIFY]", "glyph_hint": "generic", "source_locators": ["task.md:L1"]}]
        for ci, comp in enumerate(comps):
            nid = slugify_id(comp["name"], prefix=f"m{ci + 1}")
            # Ensure unique ID
            existing_ids = {n["id"] for n in nodes}
            if nid in existing_ids:
                nid = f"{nid}_{ci + 1}"
            nodes.append({
                "id": nid,
                "label": comp["name"],
                "subtitle": "",
                "glyph": comp.get("glyph_hint", "generic"),
                "row": ci // 4,
                "col": ci % 4,
                "params": [],
                "source_locator": (comp.get("source_locators") or [""])[0],
            })
        # Map candidate connections if both endpoints match extracted nodes
        for ei, conn in enumerate(entities.get("connections", [])[:16], 1):
            src_id = None
            dst_id = None
            cf = conn["from"].lower()
            ct = conn["to"].lower()
            for n in nodes:
                nl = n["label"].lower()
                if nl in cf or cf in nl:
                    src_id = n["id"]
                if nl in ct or ct in nl:
                    dst_id = n["id"]
            if src_id and dst_id and src_id != dst_id:
                edges.append({
                    "id": f"e_{ei}",
                    "from": src_id,
                    "to": dst_id,
                    "flow_type": conn.get("flow_type_hint", "fluid"),
                    "label": "",
                    "source_locator": conn.get("source_locator", ""),
                })

    spec = {
        "schema_version": "1.0.0",
        "mode": mode,
        "case_id": case_meta.get("case_id", ""),
        "title": title,
        "subtitle": "Source-grounded draft scaffold — verify all entities, connections, and parameters against diagram_source_index.json",
        "canvas_preset": "roadmap_wide" if mode == "technical_roadmap" else "publication_double_col",
        "legend_title": "Flow & Connection Legend",
        "show_legend": "auto",
        "phases": phases,
        "tracks": [],
        "zones": zones,
        "nodes": nodes,
        "edges": edges,
        "insets": [],
        "annotations": [],
        "uncertainty": [
            "Scaffold auto-extracted from source index; refine labels, parameter badges, zones/phases, and exact connection directions before final compilation."
        ],
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return spec


# =============================================================================
# VECTOR EQUIPMENT GLYPH BUILDER (clean SVG primitives inside node icon slot)
# =============================================================================

def render_equipment_glyph_svg(glyph_kind, cx, cy, size, stroke_color, accent_color):
    """Return list of SVG primitive strings centered at (cx, cy) within size x size box."""
    r = size * 0.44
    els = []
    sw = "1.7"
    if glyph_kind == "vessel_coil":  # reactor
        els.append(f'<rect x="{cx - r*0.72:.1f}" y="{cy - r*0.85:.1f}" width="{r*1.44:.1f}" height="{r*1.7:.1f}" rx="{r*0.35:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        pts = f"{cx - r*0.42:.1f},{cy - r*0.35:.1f} {cx + r*0.42:.1f},{cy - r*0.12:.1f} {cx - r*0.42:.1f},{cy + r*0.12:.1f} {cx + r*0.42:.1f},{cy + r*0.35:.1f}"
        els.append(f'<polyline points="{pts}" fill="none" stroke="{accent_color}" stroke-width="1.6"/>')
    elif glyph_kind == "vessel_stirrer":  # bioreactor
        els.append(f'<rect x="{cx - r*0.72:.1f}" y="{cy - r*0.8:.1f}" width="{r*1.44:.1f}" height="{r*1.65:.1f}" rx="{r*0.4:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx:.1f}" y1="{cy - r*0.95:.1f}" x2="{cx:.1f}" y2="{cy + r*0.45:.1f}" stroke="{accent_color}" stroke-width="1.6"/>')
        els.append(f'<line x1="{cx - r*0.45:.1f}" y1="{cy + r*0.45:.1f}" x2="{cx + r*0.45:.1f}" y2="{cy + r*0.45:.1f}" stroke="{accent_color}" stroke-width="2.0"/>')
    elif glyph_kind == "pump_circle":  # pump
        els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r*0.85:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        pts = f"{cx - r*0.35:.1f},{cy - r*0.45:.1f} {cx + r*0.55:.1f},{cy:.1f} {cx - r*0.35:.1f},{cy + r*0.45:.1f}"
        els.append(f'<polygon points="{pts}" fill="{accent_color}" stroke="{accent_color}" stroke-width="1"/>')
    elif glyph_kind == "bowtie_valve":  # valve
        pts1 = f"{cx - r*0.82:.1f},{cy - r*0.55:.1f} {cx:.1f},{cy:.1f} {cx - r*0.82:.1f},{cy + r*0.55:.1f}"
        pts2 = f"{cx + r*0.82:.1f},{cy - r*0.55:.1f} {cx:.1f},{cy:.1f} {cx + r*0.82:.1f},{cy + r*0.55:.1f}"
        els.append(f'<polygon points="{pts1}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<polygon points="{pts2}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{cx:.1f}" y2="{cy - r*0.85:.1f}" stroke="{accent_color}" stroke-width="1.6"/>')
        els.append(f'<line x1="{cx - r*0.42:.1f}" y1="{cy - r*0.85:.1f}" x2="{cx + r*0.42:.1f}" y2="{cy - r*0.85:.1f}" stroke="{accent_color}" stroke-width="1.8"/>')
    elif glyph_kind == "cylinder_tank":  # tank
        els.append(f'<rect x="{cx - r*0.62:.1f}" y="{cy - r*0.6:.1f}" width="{r*1.24:.1f}" height="{r*1.3:.1f}" rx="{r*0.25:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<ellipse cx="{cx:.1f}" cy="{cy - r*0.55:.1f}" rx="{r*0.62:.1f}" ry="{r*0.24:.1f}" fill="#E2E8F0" stroke="{stroke_color}" stroke-width="1.3"/>')
    elif glyph_kind == "mesh_filter":  # filter
        els.append(f'<rect x="{cx - r*0.75:.1f}" y="{cy - r*0.75:.1f}" width="{r*1.5:.1f}" height="{r*1.5:.1f}" rx="3" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx - r*0.75:.1f}" y1="{cy + r*0.75:.1f}" x2="{cx + r*0.75:.1f}" y2="{cy - r*0.75:.1f}" stroke="{accent_color}" stroke-width="1.5" stroke-dasharray="3,2"/>')
        els.append(f'<line x1="{cx - r*0.45:.1f}" y1="{cy - r*0.75:.1f}" x2="{cx + r*0.75:.1f}" y2="{cy + r*0.45:.1f}" stroke="{accent_color}" stroke-width="1.2" stroke-dasharray="3,2"/>')
    elif glyph_kind == "column_sep":  # separator
        els.append(f'<rect x="{cx - r*0.42:.1f}" y="{cy - r*0.88:.1f}" width="{r*0.84:.1f}" height="{r*1.76:.1f}" rx="{r*0.25:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        for dy in (-0.35, 0.0, 0.35):
            els.append(f'<line x1="{cx - r*0.35:.1f}" y1="{cy + r*dy:.1f}" x2="{cx + r*0.35:.1f}" y2="{cy + r*dy:.1f}" stroke="{accent_color}" stroke-width="1.3"/>')
    elif glyph_kind == "laser_emitter":  # laser
        els.append(f'<rect x="{cx - r*0.88:.1f}" y="{cy - r*0.48:.1f}" width="{r*1.15:.1f}" height="{r*0.96:.1f}" rx="2.5" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx + r*0.28:.1f}" y1="{cy:.1f}" x2="{cx + r*0.92:.1f}" y2="{cy:.1f}" stroke="{accent_color}" stroke-width="2.1"/>')
        els.append(f'<line x1="{cx + r*0.55:.1f}" y1="{cy - r*0.38:.1f}" x2="{cx + r*0.85:.1f}" y2="{cy - r*0.58:.1f}" stroke="{accent_color}" stroke-width="1.3"/>')
        els.append(f'<line x1="{cx + r*0.55:.1f}" y1="{cy + r*0.38:.1f}" x2="{cx + r*0.85:.1f}" y2="{cy + r*0.58:.1f}" stroke="{accent_color}" stroke-width="1.3"/>')
    elif glyph_kind == "angled_mirror":  # mirror
        els.append(f'<line x1="{cx - r*0.72:.1f}" y1="{cy + r*0.72:.1f}" x2="{cx + r*0.72:.1f}" y2="{cy - r*0.72:.1f}" stroke="{stroke_color}" stroke-width="2.8"/>')
        for k in (-0.4, 0.0, 0.4):
            px, py = cx + r * k, cy - r * k
            els.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{px + r*0.32:.1f}" y2="{py + r*0.32:.1f}" stroke="{accent_color}" stroke-width="1.3"/>')
    elif glyph_kind == "biconvex_lens":  # lens
        els.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{r*0.36:.1f}" ry="{r*0.88:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx - r*0.75:.1f}" y1="{cy:.1f}" x2="{cx + r*0.75:.1f}" y2="{cy:.1f}" stroke="{accent_color}" stroke-width="1.2" stroke-dasharray="2,2"/>')
    elif glyph_kind == "gauge_dial":  # sensor
        els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r*0.82:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{cx + r*0.48:.1f}" y2="{cy - r*0.42:.1f}" stroke="{accent_color}" stroke-width="1.8"/>')
        els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="2.0" fill="{accent_color}"/>')
    elif glyph_kind == "detector_wave":  # detector
        els.append(f'<rect x="{cx - r*0.84:.1f}" y="{cy - r*0.66:.1f}" width="{r*1.68:.1f}" height="{r*1.32:.1f}" rx="3" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        pts = f"{cx - r*0.62:.1f},{cy + r*0.28:.1f} {cx - r*0.25:.1f},{cy + r*0.28:.1f} {cx:.1f},{cy - r*0.42:.1f} {cx + r*0.25:.1f},{cy + r*0.28:.1f} {cx + r*0.62:.1f},{cy + r*0.28:.1f}"
        els.append(f'<polyline points="{pts}" fill="none" stroke="{accent_color}" stroke-width="1.7"/>')
    elif glyph_kind in ("chip_cpu", "signal_daq"):  # controller / daq
        els.append(f'<rect x="{cx - r*0.6:.1f}" y="{cy - r*0.6:.1f}" width="{r*1.2:.1f}" height="{r*1.2:.1f}" rx="2.5" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        for d in (-0.3, 0.3):
            els.append(f'<line x1="{cx - r*0.9:.1f}" y1="{cy + r*d:.1f}" x2="{cx - r*0.6:.1f}" y2="{cy + r*d:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
            els.append(f'<line x1="{cx + r*0.6:.1f}" y1="{cy + r*d:.1f}" x2="{cx + r*0.9:.1f}" y2="{cy + r*d:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
            els.append(f'<line x1="{cx + r*d:.1f}" y1="{cy - r*0.9:.1f}" x2="{cx + r*d:.1f}" y2="{cy - r*0.6:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
            els.append(f'<line x1="{cx + r*d:.1f}" y1="{cy + r*0.6:.1f}" x2="{cx + r*d:.1f}" y2="{cy + r*0.9:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
    elif glyph_kind == "heater_wave":  # thermal_bath
        els.append(f'<rect x="{cx - r*0.82:.1f}" y="{cy - r*0.68:.1f}" width="{r*1.64:.1f}" height="{r*1.36:.1f}" rx="3" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        pts = f"{cx - r*0.58:.1f},{cy + r*0.18:.1f} {cx - r*0.28:.1f},{cy - r*0.26:.1f} {cx:.1f},{cy + r*0.18:.1f} {cx + r*0.28:.1f},{cy - r*0.26:.1f} {cx + r*0.58:.1f},{cy + r*0.18:.1f}"
        els.append(f'<polyline points="{pts}" fill="none" stroke="{accent_color}" stroke-width="1.8"/>')
    elif glyph_kind == "stage_plate":  # sample_stage
        els.append(f'<rect x="{cx - r*0.86:.1f}" y="{cy - r*0.35:.1f}" width="{r*1.72:.1f}" height="{r*0.7:.1f}" rx="2" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r*0.22:.1f}" fill="{accent_color}"/>')
    elif glyph_kind == "lens_microscope":  # microscope
        els.append(f'<circle cx="{cx:.1f}" cy="{cy - r*0.2:.1f}" r="{r*0.52:.1f}" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx - r*0.7:.1f}" y1="{cy + r*0.68:.1f}" x2="{cx + r*0.7:.1f}" y2="{cy + r*0.68:.1f}" stroke="{accent_color}" stroke-width="2.0"/>')
        els.append(f'<line x1="{cx:.1f}" y1="{cy + r*0.32:.1f}" x2="{cx:.1f}" y2="{cy + r*0.68:.1f}" stroke="{accent_color}" stroke-width="1.6"/>')
    elif glyph_kind == "peak_chrom":  # chromatograph
        els.append(f'<rect x="{cx - r*0.82:.1f}" y="{cy - r*0.7:.1f}" width="{r*1.64:.1f}" height="{r*1.4:.1f}" rx="2.5" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        pts = f"{cx - r*0.65:.1f},{cy + r*0.42:.1f} {cx - r*0.32:.1f},{cy - r*0.22:.1f} {cx - r*0.05:.1f},{cy + r*0.42:.1f} {cx + r*0.28:.1f},{cy - r*0.46:.1f} {cx + r*0.62:.1f},{cy + r*0.42:.1f}"
        els.append(f'<polyline points="{pts}" fill="none" stroke="{accent_color}" stroke-width="1.6"/>')
    elif glyph_kind == "flag_badge":  # milestone
        els.append(f'<line x1="{cx - r*0.45:.1f}" y1="{cy - r*0.78:.1f}" x2="{cx - r*0.45:.1f}" y2="{cy + r*0.82:.1f}" stroke="{accent_color}" stroke-width="2.0"/>')
        pts = f"{cx - r*0.45:.1f},{cy - r*0.75:.1f} {cx + r*0.72:.1f},{cy - r*0.35:.1f} {cx - r*0.45:.1f},{cy + r*0.05:.1f}"
        els.append(f'<polygon points="{pts}" fill="{stroke_color}" stroke="{accent_color}" stroke-width="1.2"/>')
    else:  # box_module / generic
        els.append(f'<rect x="{cx - r*0.75:.1f}" y="{cy - r*0.65:.1f}" width="{r*1.5:.1f}" height="{r*1.3:.1f}" rx="3" fill="#FFFFFF" stroke="{stroke_color}" stroke-width="{sw}"/>')
        els.append(f'<line x1="{cx - r*0.45:.1f}" y1="{cy - r*0.18:.1f}" x2="{cx + r*0.45:.1f}" y2="{cy - r*0.18:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
        els.append(f'<line x1="{cx - r*0.45:.1f}" y1="{cy + r*0.2:.1f}" x2="{cx + r*0.25:.1f}" y2="{cy + r*0.2:.1f}" stroke="{accent_color}" stroke-width="1.5"/>')
    return els


# =============================================================================
# MODE B: LAYOUT ENGINE & LAYERED SVG COMPILER
# =============================================================================

def auto_assign_grid(nodes, edges):
    """Assign deterministic topological (col, row) coordinates for nodes lacking explicit positions."""
    if all("col" in n and "row" in n for n in nodes):
        return
    ids = [n["id"] for n in nodes]
    id_set = set(ids)
    indeg = {nid: 0 for nid in ids}
    adj = {nid: [] for nid in ids}
    for e in edges:
        u, v = e.get("from"), e.get("to")
        if u in id_set and v in id_set and u != v and e.get("flow_type") != "feedback":
            adj[u].append(v)
            indeg[v] += 1

    # Kahn BFS layering
    layer = {}
    queue = [nid for nid in ids if indeg[nid] == 0]
    if not queue:
        queue = [ids[0]] if ids else []
    visited = set()
    for q in queue:
        layer[q] = 0
        visited.add(q)
    idx_q = 0
    while idx_q < len(queue):
        u = queue[idx_q]
        idx_q += 1
        for v in adj[u]:
            layer[v] = max(layer.get(v, 0), layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] <= 0 and v not in visited:
                visited.add(v)
                queue.append(v)
    for nid in ids:
        if nid not in layer:
            layer[nid] = 0

    col_rows = {}
    for n in nodes:
        c = int(n.get("col", layer[n["id"]]))
        r = n.get("row")
        if r is None:
            r = col_rows.get(c, 0)
            col_rows[c] = r + 1
        else:
            r = int(r)
            col_rows[c] = max(col_rows.get(c, 0), r + 1)
        n["col"] = c
        n["row"] = r


def compute_node_dimensions(node, mode, min_w=206, max_w=248):
    """Compute tight yet generous node dimensions so wrapped text never overflows or collides."""
    glyph = node.get("glyph", "generic")
    if glyph == "decision":
        label_lines = wrap_text(node.get("label", ""), 138, 12.5, max_lines=3)
        sub_lines = wrap_text(node.get("subtitle", ""), 126, 11.0, max_lines=2) if node.get("subtitle") else []
        w = max(188, min(230, int(max([estimate_text_width(l, 12.5) for l in label_lines] + [120]) * 1.48)))
        h = max(104, 52 + len(label_lines) * 18 + len(sub_lines) * 15)
        return w, h, label_lines, sub_lines, []

    w = int(node.get("width", 232 if mode == "technical_roadmap" else 218))
    w = max(min_w, min(max_w, w))
    icon_pad = 40 if mode == "apparatus_schematic" else 14
    badge_pad = 34 if node.get("step_num") else 10
    text_max_w = w - icon_pad - badge_pad - 10

    label_lines = wrap_text(node.get("label", node["id"]), text_max_w, 13.0, max_lines=3)
    sub_lines = wrap_text(node.get("subtitle", ""), w - icon_pad - 18, 11.2, max_lines=2) if node.get("subtitle") else []

    params = node.get("params") or []
    param_lines = []
    for p in params:
        if isinstance(p, dict):
            val = p.get("value", "[NOT_REPORTED]")
            k = p.get("name", "")
            ptxt = f"{k}: {val}" if k else str(val)
        else:
            ptxt = str(p)
        param_lines.extend(wrap_text(ptxt, w - 28, 11.0, max_lines=2))

    h = 22 + len(label_lines) * 18
    if sub_lines:
        h += 4 + len(sub_lines) * 15
    if param_lines:
        h += 10 + len(param_lines) * 19
    if node.get("io_tags"):
        h += 24
    h = max(78 if mode == "apparatus_schematic" else 88, h + 10)
    return w, h, label_lines, sub_lines, param_lines


def route_orthogonal_edge(src_box, dst_box, all_node_boxes, src_id, dst_id, flow_type,
                          edge_idx, port_slots, corridor_xs, corridor_ys, bottom_gutter_y, top_gutter_y,
                          feedback_lane_ctr=None):
    """Route a clean orthogonal Manhattan path with distributed ports & obstacle detouring."""
    sx1, sy1, sx2, sy2 = src_box
    dx1, dy1, dx2, dy2 = dst_box
    scx, scy = (sx1 + sx2) / 2.0, (sy1 + sy2) / 2.0
    dcx, dcy = (dx1 + dx2) / 2.0, (dy1 + dy2) / 2.0

    is_feedback = (flow_type == "feedback") or (dx2 <= sx1 - 10)

    def pick_slot(node_id, side, box):
        key = (node_id, side)
        idx = port_slots.get(key, 0)
        port_slots[key] = idx + 1
        # Alternate offsets: 0, +16, -16, +32, -32...
        if idx == 0:
            off = 0.0
        else:
            mag = ((idx + 1) // 2) * 18.0
            off = mag if idx % 2 == 1 else -mag
        bx1, by1, bx2, by2 = box
        if side == "E":
            y = max(by1 + 14, min(by2 - 14, (by1 + by2) / 2.0 + off))
            return (bx2, y)
        if side == "W":
            y = max(by1 + 14, min(by2 - 14, (by1 + by2) / 2.0 + off))
            return (bx1, y)
        if side == "S":
            x = max(bx1 + 18, min(bx2 - 18, (bx1 + bx2) / 2.0 + off))
            return (x, by2)
        x = max(bx1 + 18, min(bx2 - 18, (bx1 + bx2) / 2.0 + off))
        return (x, by1)

    obstacles = [b for nid, b in all_node_boxes.items() if nid not in (src_id, dst_id)]

    # Case 1: Feedback / backward loop -> route cleanly via obstacle-free vertical corridors to bottom gutter
    if is_feedback:
        flane = 0
        if feedback_lane_ctr is not None:
            flane = feedback_lane_ctr[0]
            feedback_lane_ctr[0] += 1
        lane_y = bottom_gutter_y + flane * 28.0
        # Include ALL other nodes as obstacles to guarantee zero pass-throughs
        s_bot = (scx, sy2)
        d_bot = (dcx, dy2)
        s_clear = not any(segment_intersects_box(s_bot, (s_bot[0], lane_y), ob, pad=6.0) for ob in obstacles)
        d_clear = not any(segment_intersects_box((d_bot[0], lane_y), d_bot, ob, pad=6.0) for ob in obstacles)

        def pick_clear_corridor(ref_x, box, prefer_right=True):
            cands = []
            if prefer_right:
                cands.extend([cx for cx in corridor_xs if cx > box[2] + 4])
                cands.append(box[2] + 24.0)
                cands.extend([cx for cx in reversed(corridor_xs) if cx < box[0] - 4])
                cands.append(box[0] - 24.0)
            else:
                cands.extend([cx for cx in reversed(corridor_xs) if cx < box[0] - 4])
                cands.append(box[0] - 24.0)
                cands.extend([cx for cx in corridor_xs if cx > box[2] + 4])
                cands.append(box[2] + 24.0)
            for cx in cands:
                if not any(segment_intersects_box((cx, (box[1] + box[3]) / 2.0), (cx, lane_y), ob, pad=5.0) for ob in obstacles):
                    return cx
            return cands[0]

        pts = []
        if s_clear:
            p_start = pick_slot(src_id, "S", src_box)
            pts.append(p_start)
            pts.append((p_start[0], lane_y))
        else:
            cx_s = pick_clear_corridor(sx2, src_box, prefer_right=True)
            side_s = "E" if cx_s > scx else "W"
            p_start = pick_slot(src_id, side_s, src_box)
            pts.append(p_start)
            pts.append((cx_s, p_start[1]))
            pts.append((cx_s, lane_y))

        if d_clear:
            p_end = pick_slot(dst_id, "S", dst_box)
            pts.append((p_end[0], lane_y))
            pts.append(p_end)
        else:
            cx_d = pick_clear_corridor(dx1, dst_box, prefer_right=False)
            side_d = "W" if cx_d < dcx else "E"
            p_end = pick_slot(dst_id, side_d, dst_box)
            pts.append((cx_d, lane_y))
            pts.append((cx_d, p_end[1]))
            pts.append(p_end)
        return pts, "bottom_gutter"

    # Case 2: Same column vertical move
    if abs(scx - dcx) < 40:
        if dcy > scy:
            p_start = pick_slot(src_id, "S", src_box)
            p_end = pick_slot(dst_id, "N", dst_box)
        else:
            p_start = pick_slot(src_id, "N", src_box)
            p_end = pick_slot(dst_id, "S", dst_box)
        # Check obstacle along direct vertical
        direct_clear = not any(segment_intersects_box(p_start, p_end, ob) for ob in obstacles)
        if direct_clear:
            mid_y = (p_start[1] + p_end[1]) / 2.0
            if abs(p_start[0] - p_end[0]) < 1.0:
                return [p_start, p_end], "vertical"
            return [p_start, (p_start[0], mid_y), (p_end[0], mid_y), p_end], "vertical"
        # Detour via nearest clear vertical corridor
        side_x = max(sx2, dx2) + 26.0 + (edge_idx % 3) * 14.0
        for cx in corridor_xs:
            if cx > max(sx2, dx2) - 4:
                side_x = cx + (edge_idx % 3 - 1) * 8.0
                break
        return [
            p_start,
            (p_start[0], p_start[1] + (16 if dcy > scy else -16)),
            (side_x, p_start[1] + (16 if dcy > scy else -16)),
            (side_x, p_end[1] + (-16 if dcy > scy else 16)),
            (p_end[0], p_end[1] + (-16 if dcy > scy else 16)),
            p_end,
        ], "vertical_detour"

    # Case 3: Forward left-to-right (sx2 < dx1)
    p_start = pick_slot(src_id, "E", src_box)
    p_end = pick_slot(dst_id, "W", dst_box)

    # Candidate mid_x inside corridor between src and dst
    mid_x = (p_start[0] + p_end[0]) / 2.0 + ((edge_idx % 3) - 1) * 10.0
    # Clamp mid_x strictly between sx2+14 and dx1-14 if possible
    if dx1 - sx2 >= 36:
        mid_x = max(sx2 + 16, min(dx1 - 16, mid_x))

    # Try 3-segment Z-route (or straight if same Y)
    if abs(p_start[1] - p_end[1]) < 2.0:
        cand_pts = [p_start, p_end]
    else:
        cand_pts = [p_start, (mid_x, p_start[1]), (mid_x, p_end[1]), p_end]

    def path_clear(pts):
        for i in range(len(pts) - 1):
            for ob in obstacles:
                if segment_intersects_box(pts[i], pts[i + 1], ob, pad=5.0):
                    return False
        return True

    if path_clear(cand_pts):
        return cand_pts, "forward"

    # Try routing via inter-row horizontal corridor above or below
    cand_ys = sorted(corridor_ys, key=lambda y: abs(y - (p_start[1] + p_end[1]) / 2.0))
    cand_ys.extend([top_gutter_y - (edge_idx % 3) * 18.0, bottom_gutter_y + (edge_idx % 3) * 20.0])
    stub_x1 = sx2 + 18.0 + (edge_idx % 3) * 7.0
    stub_x2 = dx1 - 18.0 - (edge_idx % 3) * 7.0
    for cy in cand_ys:
        detour = [p_start, (stub_x1, p_start[1]), (stub_x1, cy), (stub_x2, cy), (stub_x2, p_end[1]), p_end]
        if path_clear(detour):
            return detour, "corridor_detour"

    # Guaranteed obstacle-free fallback via top gutter
    safe_y = top_gutter_y - 16.0 - (edge_idx % 4) * 16.0
    return [p_start, (stub_x1, p_start[1]), (stub_x1, safe_y), (stub_x2, safe_y), (stub_x2, p_end[1]), p_end], "top_gutter"


def place_edge_label_collision_free(pts, label_text, font_size, occupied_boxes, canvas_w, canvas_h):
    """Find a collision-free (cx, cy, w, h) placement for an edge label pill."""
    if not label_text:
        return None
    tw = estimate_text_width(label_text, font_size)
    pw = tw + 14.0
    ph = font_size + 10.0

    # Gather segments sorted by length descending (prefer longest clear span)
    segs = []
    for i in range(len(pts) - 1):
        x1, y1 = pts[i]
        x2, y2 = pts[i + 1]
        length = math.hypot(x2 - x1, y2 - y1)
        if length >= 18.0:
            segs.append((length, x1, y1, x2, y2))
    segs.sort(key=lambda s: -s[0])

    candidates = []
    for _, x1, y1, x2, y2 in segs:
        is_horiz = abs(y2 - y1) < 1e-6
        for t in (0.5, 0.35, 0.65, 0.25, 0.75):
            mx = x1 + (x2 - x1) * t
            my = y1 + (y2 - y1) * t
            if is_horiz:
                for dy in (-14.0, 14.0, 0.0, -26.0, 26.0, -38.0, 38.0):
                    candidates.append((mx, my + dy))
            else:
                for dx in (0.0, pw / 2.0 + 10.0, -(pw / 2.0 + 10.0), pw / 2.0 + 22.0, -(pw / 2.0 + 22.0)):
                    candidates.append((mx + dx, my))

    for cx, cy in candidates:
        box = (cx - pw / 2.0, cy - ph / 2.0, cx + pw / 2.0, cy + ph / 2.0)
        if box[0] < 16 or box[1] < 16 or box[2] > canvas_w - 16 or box[3] > canvas_h - 16:
            continue
        if not any(box_intersects(box, ob, pad=4.0) for ob in occupied_boxes):
            occupied_boxes.append(box)
            return (cx, cy, pw, ph)

    # Final fallback: spiral search around midpoint of longest segment
    if segs:
        _, x1, y1, x2, y2 = segs[0]
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    else:
        mx, my = pts[0][0], pts[0][1]
    for rad in range(16, 160, 14):
        for ang_deg in range(0, 360, 30):
            rad_a = math.radians(ang_deg)
            cx = mx + rad * math.cos(rad_a)
            cy = my + rad * math.sin(rad_a)
            box = (cx - pw / 2.0, cy - ph / 2.0, cx + pw / 2.0, cy + ph / 2.0)
            if box[0] < 16 or box[1] < 16 or box[2] > canvas_w - 16 or box[3] > canvas_h - 16:
                continue
            if not any(box_intersects(box, ob, pad=3.0) for ob in occupied_boxes):
                occupied_boxes.append(box)
                return (cx, cy, pw, ph)

    box = (mx - pw / 2.0, my - ph / 2.0, mx + pw / 2.0, my + ph / 2.0)
    occupied_boxes.append(box)
    return (mx, my, pw, ph)


def compile_diagram_spec(spec, out_dir, dpi=300, renderer="auto", source_index_path=None):
    """Compile declarative diagram_spec.json into diagram.svg, diagram.mmd, PNG, PDF, and provenance JSON."""
    res = load_palette_resources()
    flow_styles = res["flow_styles"]
    glyph_lib = res["equipment_glyphs"]
    wcag = res["wcag_surface_pairs"]
    phase_palettes = res["phase_header_palettes"]

    mode = spec.get("mode", "apparatus_schematic")
    nodes = copy.deepcopy(spec.get("nodes", []))
    edges = copy.deepcopy(spec.get("edges", []))
    zones = copy.deepcopy(spec.get("zones", []))
    phases = copy.deepcopy(spec.get("phases", []))
    tracks = copy.deepcopy(spec.get("tracks", []))
    insets = copy.deepcopy(spec.get("insets", []))
    annotations = copy.deepcopy(spec.get("annotations", []))
    title = spec.get("title", "Scientific Schematic")
    subtitle = spec.get("subtitle", "")

    # Auto-detect CJK font for SVG style stack
    detected_cjk = detect_best_cjk_font()
    font_stack = list(res.get("font_stacks", {}).get("sans_cjk_safe", ["DejaVu Sans", "sans-serif"]))
    if detected_cjk and detected_cjk in font_stack:
        font_stack.remove(detected_cjk)
        font_stack.insert(0, detected_cjk)
    elif detected_cjk:
        font_stack.insert(0, detected_cjk)
    font_family_css = ", ".join(f"'{f}'" if " " in f else f for f in font_stack)

    # Phase lookup for technical_roadmap
    phase_index = {}
    if mode == "technical_roadmap":
        if not phases:
            # Infer phases from node "phase" fields
            seen_p = []
            for n in nodes:
                p = n.get("phase")
                if p and p not in seen_p:
                    seen_p.append(p)
            for pi, pid in enumerate(seen_p or ["phase_1"]):
                phases.append({"id": pid, "title": pid.replace("_", " ").title(), "subtitle": "", "milestone": ""})
        for pi, ph in enumerate(phases):
            phase_index[ph["id"]] = pi
        track_index = {tr["id"]: ti for ti, tr in enumerate(tracks)}
        phase_row_ctr = {}
        for n in nodes:
            p = n.get("phase")
            col = phase_index.get(p, int(n.get("col", 0)))
            n["col"] = col
            if "row" not in n:
                if n.get("track") in track_index:
                    n["row"] = track_index[n["track"]]
                else:
                    r = phase_row_ctr.get(col, 0)
                    phase_row_ctr[col] = r + 1
                    n["row"] = r
    else:
        auto_assign_grid(nodes, edges)

    # Measure every node's dimensions
    node_meta = {}
    for n in nodes:
        w, h, llines, slines, plines = compute_node_dimensions(n, mode)
        node_meta[n["id"]] = {
            "node": n, "w": w, "h": h,
            "label_lines": llines, "sub_lines": slines, "param_lines": plines,
        }

    # Determine grid column widths & row heights
    cols = sorted({int(n["col"]) for n in nodes}) if nodes else [0]
    rows = sorted({int(n["row"]) for n in nodes}) if nodes else [0]
    col_map = {c: i for i, c in enumerate(cols)}
    row_map = {r: i for i, r in enumerate(rows)}

    col_widths = [226 for _ in cols]
    row_heights = [96 for _ in rows]
    for n in nodes:
        ci = col_map[int(n["col"])]
        ri = row_map[int(n["row"])]
        m = node_meta[n["id"]]
        col_widths[ci] = max(col_widths[ci], m["w"])
        row_heights[ri] = max(row_heights[ri], m["h"])
    if mode == "technical_roadmap" and phases:
        for pi, ph in enumerate(phases):
            if pi < len(col_widths):
                need_w = max(
                    estimate_text_width(ph.get("title", ""), 13.5),
                    estimate_text_width(ph.get("subtitle", ""), 11.2),
                    estimate_text_width(ph.get("milestone", ""), 11.2) + 16,
                )
                col_widths[pi] = max(col_widths[pi], int(need_w) + 16)

    # Layout spacing parameters
    margin_x = 46
    header_h = 84 if subtitle else 62
    phase_banner_h = 66 if mode == "technical_roadmap" else 0
    zone_pad_top = 34 if zones else 0
    track_rail_w = 162 if (mode == "technical_roadmap" and tracks) else 0
    col_gap = 92 if mode == "apparatus_schematic" else 84
    row_gap = 78 if mode == "apparatus_schematic" else 68

    # Count feedback edges to reserve clean bottom gutter space
    node_col_lookup = {n["id"]: int(n["col"]) for n in nodes}
    feedback_count = sum(
        1 for e in edges
        if e.get("flow_type") == "feedback"
        or (e.get("from") in node_col_lookup and e.get("to") in node_col_lookup and node_col_lookup[e["to"]] < node_col_lookup[e["from"]])
    )
    milestone_footer_h = 46 if (mode == "technical_roadmap" and any(p.get("milestone") for p in phases)) else 0
    gutter_h = max(44, feedback_count * 28 + 38)
    inset_band_h = 156 if insets else 0
    annot_band_h = (len(annotations) * 26 + 24) if annotations else 0

    # Determine used flow types for legend
    used_flows = []
    for e in edges:
        ft = e.get("flow_type", "dependency" if mode == "technical_roadmap" else "fluid")
        if ft not in flow_styles:
            ft = "fluid"
        if ft not in used_flows:
            used_flows.append(ft)
    show_legend_opt = spec.get("show_legend", "auto")
    include_legend = (show_legend_opt is True) or (show_legend_opt == "auto" and len(used_flows) >= 1)
    legend_h = 74 if include_legend else 0

    # Compute column X origins and row Y origins
    start_x = margin_x + track_rail_w + (18 if zones else 0)
    start_y = header_h + phase_banner_h + zone_pad_top + 28
    col_xs = []
    cur_x = start_x
    for cw in col_widths:
        col_xs.append(cur_x)
        cur_x += cw + col_gap
    grid_right = cur_x - col_gap + (18 if zones else 0)

    row_ys = []
    cur_y = start_y
    for rh in row_heights:
        row_ys.append(cur_y)
        cur_y += rh + row_gap
    grid_bottom = cur_y - row_gap + (18 if zones else 0)

    corridor_xs = [col_xs[i] + col_widths[i] + col_gap / 2.0 for i in range(len(cols) - 1)]
    corridor_ys = [row_ys[i] + row_heights[i] + row_gap / 2.0 for i in range(len(rows) - 1)]

    top_gutter_y = start_y - 16
    bottom_gutter_y = grid_bottom + milestone_footer_h + 24

    # Compute exact canvas dimensions (guaranteeing zero clipping for title, legend, insets, annotations)
    min_legend_w = 180 + len(used_flows) * 165 if include_legend else 600
    title_w = max(estimate_text_width(title, 20) + 96, estimate_text_width(subtitle, 12.5) + 96)
    canvas_w = int(max(grid_right + margin_x, min_legend_w, title_w, 1020))
    # Re-center grid horizontally if canvas expanded for title or legend
    actual_grid_span = (grid_right - start_x) + track_rail_w
    if canvas_w - 2 * margin_x > actual_grid_span + 60:
        shift_x = int(((canvas_w - 2 * margin_x) - actual_grid_span) / 2.0)
        col_xs = [x + shift_x for x in col_xs]
        corridor_xs = [x + shift_x for x in corridor_xs]
        track_start_x = margin_x + shift_x
    else:
        track_start_x = margin_x

    y_cursor = bottom_gutter_y + gutter_h
    inset_y = y_cursor
    y_cursor += inset_band_h
    annot_y = y_cursor
    y_cursor += annot_band_h
    legend_y = y_cursor + (10 if include_legend else 0)
    canvas_h = int(legend_y + legend_h + 30)

    # Position each node centered in its cell
    node_boxes = {}
    for n in nodes:
        ci = col_map[int(n["col"])]
        ri = row_map[int(n["row"])]
        m = node_meta[n["id"]]
        nx = col_xs[ci] + (col_widths[ci] - m["w"]) / 2.0
        ny = row_ys[ri] + (row_heights[ri] - m["h"]) / 2.0
        m["x"] = nx
        m["y"] = ny
        node_boxes[n["id"]] = (nx, ny, nx + m["w"], ny + m["h"])

    # Build SVG sections
    svg_defs = []
    for ft, st in flow_styles.items():
        mid = st["marker"]
        col = st["stroke"]
        svg_defs.append(
            f'    <marker id="{mid}" viewBox="0 0 10 10" refX="8.8" refY="5" '
            f'markerWidth="7.5" markerHeight="7.5" orient="auto-start-reverse">'
            f'<path d="M 0.5 1.2 L 9.2 5 L 0.5 8.8 L 2.5 5 z" fill="{col}"/></marker>'
        )

    layer_bg = [
        f'    <rect x="0" y="0" width="{canvas_w}" height="{canvas_h}" fill="{wcag["canvas_bg"]}"/>',
        f'    <rect x="10" y="10" width="{canvas_w - 20}" height="{canvas_h - 20}" rx="10" fill="none" stroke="#CBD5E1" stroke-width="1.2"/>',
    ]

    # Header layer
    layer_header = [
        f'    <text id="diagram-title" x="{canvas_w / 2.0:.1f}" y="38" text-anchor="middle" '
        f'font-size="20" font-weight="700" fill="{wcag["text_primary"]}">{xml_escape(title)}</text>'
    ]
    if subtitle:
        layer_header.append(
            f'    <text id="diagram-subtitle" x="{canvas_w / 2.0:.1f}" y="61" text-anchor="middle" '
            f'font-size="12.5" font-weight="400" fill="{wcag["text_secondary"]}">{xml_escape(subtitle)}</text>'
        )
    layer_header.append(
        f'    <line x1="36" y1="{header_h - 8}" x2="{canvas_w - 36}" y2="{header_h - 8}" stroke="#E2E8F0" stroke-width="1.2"/>'
    )

    # Zones / Phase Swimlanes layer
    layer_zones = []
    occupied_text_boxes = [
        (canvas_w / 2.0 - estimate_text_width(title, 20) / 2.0, 18, canvas_w / 2.0 + estimate_text_width(title, 20) / 2.0, 44),
    ]
    if subtitle:
        occupied_text_boxes.append(
            (canvas_w / 2.0 - estimate_text_width(subtitle, 12.5) / 2.0, 48, canvas_w / 2.0 + estimate_text_width(subtitle, 12.5) / 2.0, 68)
        )

    zone_palette_cycle = [
        (wcag.get("zone_fill_blue", "#F0F6FC"), wcag.get("zone_stroke_blue", "#3B72A6")),
        (wcag.get("zone_fill_green", "#F0F9F4"), wcag.get("zone_stroke_green", "#2E7D5B")),
        (wcag.get("zone_fill_amber", "#FFF9EB"), wcag.get("zone_stroke_amber", "#B4690E")),
        (wcag.get("zone_fill_purple", "#F7F2FA"), wcag.get("zone_stroke_purple", "#7B4B94")),
        (wcag.get("zone_fill_gray", "#F4F6F8"), wcag.get("zone_stroke_gray", "#5A6776")),
    ]

    if mode == "technical_roadmap" and phases:
        lane_top = header_h + 10
        lane_bottom = grid_bottom + milestone_footer_h + 10
        for pi, ph in enumerate(phases):
            if pi >= len(cols):
                continue
            pal = phase_palettes[pi % len(phase_palettes)]
            px1 = col_xs[pi] - 18
            pw = col_widths[pi] + 36
            ph_h = lane_bottom - lane_top
            pid = slugify_id(ph["id"], "phase")
            layer_zones.append(f'    <g id="phase-{pid}" data-phase-id="{xml_escape(ph["id"])}" data-source-locator="{xml_escape(ph.get("source_locator", ""))}">')
            layer_zones.append(f'      <rect x="{px1:.1f}" y="{lane_top:.1f}" width="{pw:.1f}" height="{ph_h:.1f}" rx="10" fill="{pal["lane_fill"]}" stroke="{pal["lane_stroke"]}" stroke-width="1.4"/>')
            # Phase header banner
            bh = 52
            layer_zones.append(f'      <rect x="{px1:.1f}" y="{lane_top:.1f}" width="{pw:.1f}" height="{bh:.1f}" rx="10" fill="{pal["fill"]}" stroke="{pal["fill"]}" stroke-width="1"/>')
            layer_zones.append(f'      <rect x="{px1:.1f}" y="{lane_top + bh - 10:.1f}" width="{pw:.1f}" height="10" fill="{pal["fill"]}"/>')
            layer_zones.append(f'      <text x="{px1 + pw / 2.0:.1f}" y="{lane_top + 23:.1f}" text-anchor="middle" font-size="13.5" font-weight="700" fill="{pal["text"]}">{xml_escape(ph.get("title", ph["id"]))}</text>')
            if ph.get("subtitle"):
                layer_zones.append(f'      <text x="{px1 + pw / 2.0:.1f}" y="{lane_top + 42:.1f}" text-anchor="middle" font-size="11.2" fill="#E2E8F0">{xml_escape(ph["subtitle"])}</text>')
            occupied_text_boxes.append((px1, lane_top, px1 + pw, lane_top + bh + 4))
            # Milestone pill at bottom of phase lane
            if ph.get("milestone"):
                my = lane_bottom - 36
                layer_zones.append(f'      <rect x="{px1 + 10:.1f}" y="{my:.1f}" width="{pw - 20:.1f}" height="28" rx="6" fill="#FFFFFF" stroke="{pal["fill"]}" stroke-width="1.4"/>')
                layer_zones.append(f'      <text x="{px1 + pw / 2.0:.1f}" y="{my + 18:.1f}" text-anchor="middle" font-size="11.2" font-weight="700" fill="{pal["fill"]}">{xml_escape(ph["milestone"])}</text>')
                occupied_text_boxes.append((px1 + 10, my, px1 + pw - 10, my + 28))
            layer_zones.append('    </g>')
        # Optional horizontal swimlane track rails
        if tracks:
            for ti, tr in enumerate(tracks):
                if ti >= len(rows):
                    continue
                ry = row_ys[ti]
                rh = row_heights[ti]
                tid = slugify_id(tr["id"], "track")
                layer_zones.append(f'    <g id="track-{tid}">')
                layer_zones.append(f'      <rect x="{track_start_x:.1f}" y="{ry:.1f}" width="{track_rail_w - 14:.1f}" height="{rh:.1f}" rx="8" fill="#F1F5F9" stroke="#64748B" stroke-width="1.3"/>')
                raw_tr_lbl = tr.get("label", tr["id"])
                if ":" in raw_tr_lbl and len(raw_tr_lbl) > 10:
                    p_left, p_right = raw_tr_lbl.split(":", 1)
                    tlines = [p_left.strip() + ":"] + wrap_text(p_right.strip(), track_rail_w - 28, 12.0, max_lines=2)
                else:
                    tlines = wrap_text(raw_tr_lbl, track_rail_w - 28, 12.0, max_lines=3)
                ty0 = ry + rh / 2.0 - (len(tlines) - 1) * 9.0 + 4.0
                for li, tl in enumerate(tlines):
                    layer_zones.append(f'      <text x="{track_start_x + (track_rail_w - 14) / 2.0:.1f}" y="{ty0 + li * 18:.1f}" text-anchor="middle" font-size="12" font-weight="700" fill="#1E293B">{xml_escape(tl)}</text>')
                layer_zones.append('    </g>')
                occupied_text_boxes.append((track_start_x, ry, track_start_x + track_rail_w - 14, ry + rh))
    else:
        for zi, z in enumerate(zones):
            z_nodes = [nid for nid in z.get("node_ids", []) if nid in node_boxes]
            if not z_nodes:
                continue
            zx1 = min(node_boxes[nid][0] for nid in z_nodes) - 20
            zy1 = min(node_boxes[nid][1] for nid in z_nodes) - 34
            zx2 = max(node_boxes[nid][2] for nid in z_nodes) + 20
            zy2 = max(node_boxes[nid][3] for nid in z_nodes) + 18
            z_fill, z_stroke = zone_palette_cycle[zi % len(zone_palette_cycle)]
            z_fill = z.get("fill", z_fill)
            z_stroke = z.get("stroke", z_stroke)
            zid = slugify_id(z.get("id", f"zone_{zi + 1}"), "zone")
            zlabel = z.get("label", z.get("id", f"Subsystem {zi + 1}"))
            layer_zones.append(f'    <g id="zone-{zid}" data-zone-id="{xml_escape(zid)}" data-source-locator="{xml_escape(z.get("source_locator", ""))}">')
            layer_zones.append(f'      <rect x="{zx1:.1f}" y="{zy1:.1f}" width="{zx2 - zx1:.1f}" height="{zy2 - zy1:.1f}" rx="10" fill="{z_fill}" stroke="{z_stroke}" stroke-width="1.6" stroke-dasharray="7,4"/>')
            lw = estimate_text_width(zlabel, 12.0) + 16
            layer_zones.append(f'      <rect x="{zx1 + 10:.1f}" y="{zy1 + 6:.1f}" width="{lw:.1f}" height="20" rx="4" fill="#FFFFFF" stroke="{z_stroke}" stroke-width="1.0"/>')
            layer_zones.append(f'      <text x="{zx1 + 18:.1f}" y="{zy1 + 20:.1f}" font-size="12" font-weight="700" fill="{z_stroke}">{xml_escape(zlabel)}</text>')
            layer_zones.append('    </g>')
            occupied_text_boxes.append((zx1 + 10, zy1 + 6, zx1 + 10 + lw, zy1 + 26))

    # Add all node boxes, inset band, annotation band, and legend band to occupied obstacles before routing labels
    for nid, nb in node_boxes.items():
        occupied_text_boxes.append(nb)
    if insets:
        occupied_text_boxes.append((margin_x, inset_y, canvas_w - margin_x, inset_y + inset_band_h))
    if annotations:
        occupied_text_boxes.append((margin_x, annot_y, canvas_w - margin_x, annot_y + annot_band_h))
    if include_legend and used_flows:
        occupied_text_boxes.append((margin_x, legend_y, canvas_w - margin_x, legend_y + legend_h))

    # Render Nodes Layer
    layer_nodes = []
    node_provenance = []
    for n in nodes:
        nid = n["id"]
        m = node_meta[nid]
        nx, ny, nw, nh = m["x"], m["y"], m["w"], m["h"]
        gkey = n.get("glyph", "generic")
        gdef = glyph_lib.get(gkey, glyph_lib.get("generic"))
        fill_c = n.get("fill", gdef["fill"])
        stroke_c = n.get("stroke", gdef["stroke"])
        accent_c = gdef["accent"]
        src_loc = n.get("source_locator", "")
        step_num = str(n.get("step_num", "")).strip()

        layer_nodes.append(
            f'    <g id="node-{slugify_id(nid, "n")}" data-node-id="{xml_escape(nid)}" '
            f'data-glyph="{xml_escape(gkey)}" data-step-num="{xml_escape(step_num)}" '
            f'data-source-locator="{xml_escape(src_loc)}">'
        )

        if gkey == "decision":
            cx, cy = nx + nw / 2.0, ny + nh / 2.0
            dpts = f"{cx:.1f},{ny:.1f} {nx + nw:.1f},{cy:.1f} {cx:.1f},{ny + nh:.1f} {nx:.1f},{cy:.1f}"
            layer_nodes.append(f'      <polygon points="{dpts}" fill="{fill_c}" stroke="{stroke_c}" stroke-width="2.0"/>')
            all_lines = m["label_lines"] + m["sub_lines"]
            ty0 = cy - (len(all_lines) - 1) * 8.5 + 4.0
            for li, ln in enumerate(m["label_lines"]):
                layer_nodes.append(f'      <text x="{cx:.1f}" y="{ty0 + li * 17:.1f}" text-anchor="middle" font-size="12.5" font-weight="700" fill="{wcag["text_primary"]}">{xml_escape(ln)}</text>')
            for si, sln in enumerate(m["sub_lines"]):
                layer_nodes.append(f'      <text x="{cx:.1f}" y="{ty0 + (len(m["label_lines"]) + si) * 16:.1f}" text-anchor="middle" font-size="11.0" fill="{wcag["text_secondary"]}">{xml_escape(sln)}</text>')
        else:
            rx = "20" if gkey == "terminal" else "8"
            layer_nodes.append(f'      <rect x="{nx:.1f}" y="{ny:.1f}" width="{nw:.1f}" height="{nh:.1f}" rx="{rx}" fill="{fill_c}" stroke="{stroke_c}" stroke-width="1.9"/>')
            # Left accent strip for roadmap cards, or crisp vector icon for apparatus nodes
            if mode == "apparatus_schematic":
                icon_cx = nx + 22.0
                icon_cy = ny + 26.0
                for gel in render_equipment_glyph_svg(gdef["glyph_kind"], icon_cx, icon_cy, 26.0, stroke_c, accent_c):
                    layer_nodes.append(f'      {gel}')
                text_x = nx + 42.0
            else:
                layer_nodes.append(f'      <rect x="{nx:.1f}" y="{ny:.1f}" width="6" height="{nh:.1f}" rx="3" fill="{stroke_c}"/>')
                text_x = nx + 16.0

            # Optional step number badge pill in top-right
            if step_num:
                bw = max(24.0, estimate_text_width(step_num, 11.0) + 12.0)
                bx = nx + nw - bw - 6.0
                by = ny + 6.0
                layer_nodes.append(f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="19" rx="9.5" fill="{accent_c}"/>')
                layer_nodes.append(f'      <text x="{bx + bw / 2.0:.1f}" y="{by + 13.5:.1f}" text-anchor="middle" font-size="11.0" font-weight="700" fill="#FFFFFF">{xml_escape(step_num)}</text>')

            # Node title
            ty = ny + 23.0
            for ln in m["label_lines"]:
                layer_nodes.append(f'      <text x="{text_x:.1f}" y="{ty:.1f}" font-size="13.0" font-weight="700" fill="{wcag["text_primary"]}">{xml_escape(ln)}</text>')
                ty += 17.5

            # Optional subtitle
            if m["sub_lines"]:
                ty += 2.0
                for sln in m["sub_lines"]:
                    layer_nodes.append(f'      <text x="{text_x:.1f}" y="{ty:.1f}" font-size="11.2" fill="{wcag["text_secondary"]}">{xml_escape(sln)}</text>')
                    ty += 15.0

            # Parameter spec pills
            if m["param_lines"]:
                ty += 4.0
                for pln in m["param_lines"]:
                    is_nr = "[NOT_REPORTED]" in pln or "[UNVERIFIED]" in pln
                    pfill = wcag["not_reported_fill"] if is_nr else "#FFFFFF"
                    pstroke = wcag["not_reported_stroke"] if is_nr else "#CBD5E1"
                    ptext = wcag["not_reported_text"] if is_nr else "#1E293B"
                    pw_pill = min(nw - 20.0, estimate_text_width(pln, 11.0) + 12.0)
                    layer_nodes.append(f'      <rect x="{nx + 10.0:.1f}" y="{ty - 12.5:.1f}" width="{pw_pill:.1f}" height="17" rx="4" fill="{pfill}" stroke="{pstroke}" stroke-width="0.9"/>')
                    layer_nodes.append(f'      <text x="{nx + 16.0:.1f}" y="{ty:.1f}" font-size="11.0" font-weight="600" fill="{ptext}">{xml_escape(pln)}</text>')
                    ty += 19.5

            # Optional I/O tags for technical roadmaps
            if n.get("io_tags"):
                iotxt = " | ".join(str(x) for x in n["io_tags"])
                layer_nodes.append(f'      <text x="{nx + 12.0:.1f}" y="{ny + nh - 9.0:.1f}" font-size="11.0" font-weight="600" fill="{accent_c}">{xml_escape(iotxt)}</text>')

        layer_nodes.append('    </g>')
        node_provenance.append({
            "id": nid,
            "label": n.get("label", nid),
            "glyph": gkey,
            "step_num": step_num,
            "params": n.get("params", []),
            "source_locator": src_loc,
            "bbox": [round(v, 1) for v in node_boxes[nid]],
        })

    # Route and Render Edges + Collision-Free Edge Labels
    layer_edges = []
    layer_edge_labels = []
    edge_provenance = []
    port_slots = {}
    feedback_lane_ctr = [0]

    # Include milestone footer boxes as routing obstacles so feedback loops never cut across milestones
    routing_boxes = dict(node_boxes)
    if mode == "technical_roadmap" and phases:
        lane_bottom = grid_bottom + milestone_footer_h + 10
        for pi, ph in enumerate(phases):
            if pi < len(cols) and ph.get("milestone"):
                px1 = col_xs[pi] - 8
                pw = col_widths[pi] + 16
                my = lane_bottom - 36
                routing_boxes[f"__milestone_{pi}"] = (px1, my, px1 + pw, my + 28)

    for ei, e in enumerate(edges):
        eid = e.get("id") or f"edge_{ei + 1}"
        u, v = e.get("from"), e.get("to")
        if u not in node_boxes or v not in node_boxes:
            continue
        ft = e.get("flow_type", "dependency" if mode == "technical_roadmap" else "fluid")
        st = flow_styles.get(ft, flow_styles["fluid"])
        pts, route_kind = route_orthogonal_edge(
            node_boxes[u], node_boxes[v], routing_boxes, u, v, ft,
            ei, port_slots, corridor_xs, corridor_ys, bottom_gutter_y, top_gutter_y,
            feedback_lane_ctr=feedback_lane_ctr
        )
        # Build SVG path d
        d_parts = [f"M {pts[0][0]:.1f} {pts[0][1]:.1f}"] + [f"L {px:.1f} {py:.1f}" for px, py in pts[1:]]
        d_str = " ".join(d_parts)
        dash_attr = f' stroke-dasharray="{st["dasharray"]}"' if st.get("dasharray") else ""
        src_loc = e.get("source_locator", "")

        layer_edges.append(
            f'    <g id="edge-{slugify_id(eid, "e")}" data-edge-id="{xml_escape(eid)}" '
            f'data-from="{xml_escape(u)}" data-to="{xml_escape(v)}" data-flow-type="{xml_escape(ft)}" '
            f'data-source-locator="{xml_escape(src_loc)}">'
        )
        layer_edges.append(
            f'      <path d="{d_str}" fill="none" stroke="{st["stroke"]}" stroke-width="{st["stroke_width"]}"'
            f'{dash_attr} stroke-linejoin="round" marker-end="url(#{st["marker"]})"/>'
        )
        layer_edges.append('    </g>')

        elabel = str(e.get("label", "")).strip()
        lbl_geom = None
        if elabel:
            placed = place_edge_label_collision_free(pts, elabel, 11.2, occupied_text_boxes, canvas_w, canvas_h)
            if placed:
                cx, cy, pw, ph = placed
                lbl_geom = [round(cx - pw / 2.0, 1), round(cy - ph / 2.0, 1), round(cx + pw / 2.0, 1), round(cy + ph / 2.0, 1)]
                layer_edge_labels.append(f'    <g id="elabel-{slugify_id(eid, "el")}" data-edge-id="{xml_escape(eid)}">')
                layer_edge_labels.append(f'      <rect x="{cx - pw / 2.0:.1f}" y="{cy - ph / 2.0:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="4" fill="#FFFFFF" fill-opacity="0.96" stroke="{st["stroke"]}" stroke-width="1.0"/>')
                layer_edge_labels.append(f'      <text x="{cx:.1f}" y="{cy + 4.0:.1f}" text-anchor="middle" font-size="11.2" font-weight="600" fill="{st["label_color"]}">{xml_escape(elabel)}</text>')
                layer_edge_labels.append('    </g>')

        edge_provenance.append({
            "id": eid,
            "from": u,
            "to": v,
            "flow_type": ft,
            "label": elabel,
            "route_kind": route_kind,
            "source_locator": src_loc,
            "label_bbox": lbl_geom,
        })

    # Optional Insets (Local Zoom / Detail Panels)
    layer_insets = []
    if insets:
        n_ins = len(insets)
        ins_w = min(460.0, (canvas_w - 2 * margin_x - (n_ins - 1) * 24.0) / max(1, n_ins))
        ins_h = 132.0
        for ii, ins in enumerate(insets):
            ix = margin_x + ii * (ins_w + 24.0)
            iy = inset_y + 8.0
            iid = slugify_id(ins.get("id", f"inset_{ii + 1}"), "inset")
            layer_insets.append(f'    <g id="inset-{iid}" data-source-locator="{xml_escape(ins.get("source_locator", ""))}">')
            layer_insets.append(f'      <rect x="{ix:.1f}" y="{iy:.1f}" width="{ins_w:.1f}" height="{ins_h:.1f}" rx="8" fill="{wcag["inset_fill"]}" stroke="{wcag["inset_stroke"]}" stroke-width="1.6"/>')
            layer_insets.append(f'      <text x="{ix + 14:.1f}" y="{iy + 23:.1f}" font-size="12.5" font-weight="700" fill="{wcag["inset_stroke"]}">{xml_escape(ins.get("title", "Detail Inset"))}</text>')
            items = ins.get("details") or []
            for di, det in enumerate(items[:4]):
                layer_insets.append(f'      <text x="{ix + 16:.1f}" y="{iy + 46 + di * 20:.1f}" font-size="11.2" fill="{wcag["text_primary"]}">- {xml_escape(str(det))}</text>')
            # Clean publication-style callout badge on target node (avoids messy diagonal crossings)
            tnode = ins.get("target_node")
            if tnode and tnode in node_boxes:
                tb = node_boxes[tnode]
                tag_lbl = f"Inset {chr(65 + (ii % 26))}"
                bw = estimate_text_width(tag_lbl, 11.0) + 12.0
                bx = tb[2] - bw - 6.0
                by = tb[3] - 11.0
                layer_insets.append(f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="19" rx="4" fill="{wcag["inset_fill"]}" stroke="{wcag["inset_stroke"]}" stroke-width="1.2"/>')
                layer_insets.append(f'      <text x="{bx + bw / 2.0:.1f}" y="{by + 13.5:.1f}" text-anchor="middle" font-size="11.0" font-weight="700" fill="{wcag["inset_stroke"]}">{xml_escape(tag_lbl)}</text>')
            layer_insets.append('    </g>')

    # Optional Annotations
    layer_annotations = []
    if annotations:
        ay = annot_y + 18.0
        for ai, an in enumerate(annotations):
            atxt = an.get("text", str(an)) if isinstance(an, dict) else str(an)
            aloc = an.get("source_locator", "") if isinstance(an, dict) else ""
            layer_annotations.append(
                f'    <text id="annot-{ai + 1}" x="{margin_x:.1f}" y="{ay + ai * 22:.1f}" '
                f'font-size="11.2" fill="{wcag["text_secondary"]}" data-source-locator="{xml_escape(aloc)}">{xml_escape(atxt)}</text>'
            )

    # Legend Layer (exact sync with used_flows!)
    layer_legend = []
    if include_legend and used_flows:
        lx = margin_x
        ly = legend_y
        lw = canvas_w - 2 * margin_x
        lh = 58
        leg_title = spec.get("legend_title", "Legend")
        layer_legend.append(f'    <rect x="{lx:.1f}" y="{ly:.1f}" width="{lw:.1f}" height="{lh:.1f}" rx="8" fill="#F8FAFC" stroke="#CBD5E1" stroke-width="1.2"/>')
        layer_legend.append(f'    <text x="{lx + 16:.1f}" y="{ly + 21:.1f}" font-size="11.5" font-weight="700" fill="{wcag["text_primary"]}">{xml_escape(leg_title)}</text>')
        item_x = lx + 16.0
        item_y = ly + 42.0
        step_x = max(145.0, (lw - 32.0) / max(1, len(used_flows)))
        for fi, ft in enumerate(used_flows):
            st = flow_styles.get(ft, flow_styles["fluid"])
            ix = item_x + fi * step_x
            dash_attr = f' stroke-dasharray="{st["dasharray"]}"' if st.get("dasharray") else ""
            layer_legend.append(f'    <g id="legend-item-{slugify_id(ft, "ft")}" data-flow-type="{xml_escape(ft)}">')
            layer_legend.append(
                f'      <line x1="{ix:.1f}" y1="{item_y - 4:.1f}" x2="{ix + 34:.1f}" y2="{item_y - 4:.1f}" '
                f'stroke="{st["stroke"]}" stroke-width="{st["stroke_width"]}"{dash_attr} marker-end="url(#{st["marker"]})"/>'
            )
            layer_legend.append(
                f'      <text x="{ix + 44:.1f}" y="{item_y:.1f}" font-size="11.2" font-weight="600" fill="{st["label_color"]}">{xml_escape(st["label"])}</text>'
            )
            layer_legend.append('    </g>')

    # Assemble clean layered SVG
    meta_summary = json.dumps({
        "generator": f"schematic_roadmap_compiler.py v{SCRIPT_VERSION}",
        "mode": mode,
        "case_id": spec.get("case_id", ""),
        "node_count": len(node_provenance),
        "edge_count": len(edge_provenance),
        "flow_types": used_flows,
        "detected_cjk_font": detected_cjk,
    }, ensure_ascii=False)

    svg_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="{SVG_NS}" width="{canvas_w}" height="{canvas_h}" viewBox="0 0 {canvas_w} {canvas_h}">',
        f'  <title>{xml_escape(title)}</title>',
        f'  <desc>{xml_escape(subtitle or title)}</desc>',
        f'  <metadata id="diagram-provenance-meta">{xml_escape(meta_summary)}</metadata>',
        '  <defs>',
        f'    <style type="text/css">text {{ font-family: {font_family_css}; }}</style>',
        *svg_defs,
        '  </defs>',
        '  <g id="layer-background">',
        *layer_bg,
        '  </g>',
        '  <g id="layer-zones">',
        *layer_zones,
        '  </g>',
        '  <g id="layer-edges">',
        *layer_edges,
        '  </g>',
        '  <g id="layer-nodes">',
        *layer_nodes,
        '  </g>',
        '  <g id="layer-edge-labels">',
        *layer_edge_labels,
        '  </g>',
        '  <g id="layer-insets">',
        *layer_insets,
        '  </g>',
        '  <g id="layer-annotations">',
        *layer_annotations,
        '  </g>',
        '  <g id="layer-legend">',
        *layer_legend,
        '  </g>',
        '  <g id="layer-header">',
        *layer_header,
        '  </g>',
        '</svg>',
    ]
    svg_text = "\n".join(svg_lines) + "\n"

    os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.join(out_dir, "diagram.svg")
    with open(svg_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg_text)

    # Emit Mermaid editable mirror (diagram.mmd)
    mmd_path = os.path.join(out_dir, "diagram.mmd")
    mmd_text = build_mermaid_mirror(spec, nodes, edges, phases, zones, mode)
    with open(mmd_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(mmd_text)

    # Render PNG and PDF previews from diagram.svg
    png_path = os.path.join(out_dir, "diagram.png")
    pdf_path = os.path.join(out_dir, "diagram.pdf")
    render_info = render_svg_to_png_and_pdf(svg_path, png_path, pdf_path, dpi=dpi, preferred=renderer, cjk_font=detected_cjk)

    # Emit diagram_provenance.json
    prov_path = os.path.join(out_dir, "diagram_provenance.json")
    provenance = {
        "schema_version": "1.0.0",
        "tool": "schematic_roadmap_compiler.py",
        "tool_version": SCRIPT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "operation": "compile_from_spec",
        "case_id": spec.get("case_id", ""),
        "mode": mode,
        "canvas": {"width": canvas_w, "height": canvas_h, "viewBox": f"0 0 {canvas_w} {canvas_h}", "dpi": dpi},
        "font_stack": font_stack,
        "detected_cjk_font": detected_cjk,
        "used_flow_types": used_flows,
        "legend_included": include_legend,
        "nodes": node_provenance,
        "edges": edge_provenance,
        "insets": insets,
        "annotations": annotations,
        "artifacts": {
            "editable_svg": svg_path,
            "editable_mermaid": mmd_path,
            "rendered_png": png_path,
            "rendered_pdf": pdf_path,
        },
        "render_report": render_info,
        "uncertainty": spec.get("uncertainty", []),
        "change_records": [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "compile_diagram",
                "summary": f"Compiled {mode} with {len(node_provenance)} nodes, {len(edge_provenance)} edges, {len(used_flows)} flow types.",
            }
        ],
    }
    with open(prov_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(provenance, f, ensure_ascii=False, indent=2)

    return provenance


def build_mermaid_mirror(spec, nodes, edges, phases, zones, mode):
    """Build a clean editable Mermaid mirror of the diagram."""
    lines = [
        f"%% Editable Mermaid mirror generated by schematic_roadmap_compiler.py v{SCRIPT_VERSION}",
        f"%% Title: {spec.get('title', '')}",
        "flowchart LR",
    ]
    def m_esc(s):
        return str(s or "").replace('"', "'").replace("\n", " ")

    if mode == "technical_roadmap" and phases:
        for ph in phases:
            pid = slugify_id(ph["id"], "ph")
            lines.append(f'  subgraph {pid}["{m_esc(ph.get("title", ph["id"]))}"]')
            for n in nodes:
                if n.get("phase") == ph["id"]:
                    nid = slugify_id(n["id"], "n")
                    lbl = m_esc(n.get("label", n["id"]))
                    if n.get("glyph") == "decision":
                        lines.append(f'    {nid}{{"{lbl}"}}')
                    else:
                        lines.append(f'    {nid}["{lbl}"]')
            lines.append("  end")
    elif zones:
        assigned = set()
        for z in zones:
            zid = slugify_id(z.get("id", "z"), "z")
            lines.append(f'  subgraph {zid}["{m_esc(z.get("label", zid))}"]')
            for nid_raw in z.get("node_ids", []):
                for n in nodes:
                    if n["id"] == nid_raw:
                        assigned.add(nid_raw)
                        nid = slugify_id(n["id"], "n")
                        lines.append(f'    {nid}["{m_esc(n.get("label", n["id"]))}"]')
            lines.append("  end")
        for n in nodes:
            if n["id"] not in assigned:
                nid = slugify_id(n["id"], "n")
                lines.append(f'  {nid}["{m_esc(n.get("label", n["id"]))}"]')
    else:
        for n in nodes:
            nid = slugify_id(n["id"], "n")
            lbl = m_esc(n.get("label", n["id"]))
            if n.get("glyph") == "decision":
                lines.append(f'  {nid}{{"{lbl}"}}')
            else:
                lines.append(f'  {nid}["{lbl}"]')

    for e in edges:
        u = slugify_id(e.get("from", ""), "n")
        v = slugify_id(e.get("to", ""), "n")
        ft = e.get("flow_type", "")
        el = m_esc(e.get("label", ""))
        arrow = "-.->" if ft in ("data", "feedback", "gas", "waste") else "-->"
        tag = f"{el} ({ft})" if el and ft else (el or ft)
        if tag:
            lines.append(f'  {u} {arrow}|"{tag}"| {v}')
        else:
            lines.append(f"  {u} {arrow} {v}")
    return "\n".join(lines) + "\n"


# =============================================================================
# MODE C: SOURCE-PRESERVING SURGICAL SVG EDITING
# =============================================================================

def parse_style_dict(style_str):
    out = {}
    for part in (style_str or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def dump_style_dict(d):
    return "; ".join(f"{k}: {v}" for k, v in d.items())


def reverse_path_d(d_str):
    """Reverse simple M/L polyline SVG path commands."""
    pts = re.findall(r"[ML]\s*([+-]?\d+(?:\.\d+)?)[,\s]+([+-]?\d+(?:\.\d+)?)", d_str or "")
    if len(pts) >= 2:
        rev = list(reversed(pts))
        return f"M {rev[0][0]} {rev[0][1]} " + " ".join(f"L {x} {y}" for x, y in rev[1:])
    return d_str


def surgical_edit_svg(input_svg_path, patch_json_path, out_dir, dpi=300, renderer="auto"):
    """Apply surgical DOM edits to an existing SVG preserving untouched layers, IDs, and styling."""
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    tree = ET.parse(input_svg_path)
    root = tree.getroot()

    with open(patch_json_path, "r", encoding="utf-8") as f:
        patch_obj = json.load(f)

    ops = patch_obj.get("operations", patch_obj if isinstance(patch_obj, list) else [])
    change_records = []
    detected_cjk = detect_best_cjk_font()

    def local_tag(el):
        return el.tag.split("}")[-1] if "}" in el.tag else el.tag

    def find_by_id(tid):
        for el in root.iter():
            if el.attrib.get("id") == tid:
                return el
        return None

    def find_parent(target):
        for el in root.iter():
            for ch in el:
                if ch is target:
                    return el
        return None

    def ensure_patch_layer():
        existing = find_by_id("layer-patch-additions")
        if existing is not None:
            return existing
        g = ET.SubElement(root, f"{{{SVG_NS}}}g", {"id": "layer-patch-additions"})
        return g

    for op_idx, op in enumerate(ops, 1):
        action = op.get("op") or op.get("action")
        rec = {
            "op_index": op_idx,
            "op": action,
            "target_id": op.get("target_id", ""),
            "source_locator": op.get("source_locator", ""),
            "rationale": op.get("rationale", ""),
            "status": "applied",
        }

        if action == "replace_text":
            tid = op.get("target_id")
            match_txt = op.get("match_text")
            new_txt = str(op.get("new_text", ""))
            el = find_by_id(tid) if tid else None
            if el is None and match_txt:
                for cand in root.iter():
                    if local_tag(cand) == "text":
                        cur = " ".join("".join(cand.itertext()).split())
                        if cur == match_txt or match_txt in cur:
                            el = cand
                            break
            if el is None:
                rec["status"] = "not_found"
            else:
                old_txt = " ".join("".join(el.itertext()).split())
                rec["before"] = old_txt
                rec["after"] = new_txt
                # Preserve element attributes; update first tspan or direct text cleanly
                tspans = [ch for ch in el if local_tag(ch) == "tspan"]
                if tspans:
                    tspans[0].text = new_txt
                    for extra in tspans[1:]:
                        extra.text = ""
                else:
                    el.text = new_txt
                if op.get("source_locator"):
                    el.attrib["data-source-locator"] = op["source_locator"]

        elif action == "set_attr":
            el = find_by_id(op.get("target_id"))
            if el is None:
                rec["status"] = "not_found"
            else:
                attrs = op.get("attrs", {})
                before = {k: el.attrib.get(k) for k in attrs}
                for k, v in attrs.items():
                    el.attrib[str(k)] = str(v)
                rec["before"] = before
                rec["after"] = attrs

        elif action == "update_style":
            el = find_by_id(op.get("target_id"))
            if el is None:
                rec["status"] = "not_found"
            else:
                sd = parse_style_dict(el.attrib.get("style", ""))
                rec["before"] = dict(sd)
                for k, v in op.get("style", {}).items():
                    sd[str(k)] = str(v)
                el.attrib["style"] = dump_style_dict(sd)
                rec["after"] = sd

        elif action == "reverse_arrow":
            el = find_by_id(op.get("target_id"))
            if el is None:
                rec["status"] = "not_found"
            else:
                # If group, reverse child path/line and swap data-from/data-to
                if "data-from" in el.attrib and "data-to" in el.attrib:
                    old_f, old_t = el.attrib["data-from"], el.attrib["data-to"]
                    el.attrib["data-from"], el.attrib["data-to"] = old_t, old_f
                    rec["before"] = f"{old_f} -> {old_t}"
                    rec["after"] = f"{old_t} -> {old_f}"
                targets = [el] if local_tag(el) in ("path", "line", "polyline") else [c for c in el.iter() if local_tag(c) in ("path", "line", "polyline")]
                for t in targets:
                    tg = local_tag(t)
                    if tg == "line":
                        x1, y1, x2, y2 = t.attrib.get("x1"), t.attrib.get("y1"), t.attrib.get("x2"), t.attrib.get("y2")
                        t.attrib["x1"], t.attrib["y1"], t.attrib["x2"], t.attrib["y2"] = str(x2), str(y2), str(x1), str(y1)
                    elif tg == "polyline" and "points" in t.attrib:
                        pts = t.attrib["points"].strip().split()
                        t.attrib["points"] = " ".join(reversed(pts))
                    elif tg == "path" and "d" in t.attrib:
                        t.attrib["d"] = reverse_path_d(t.attrib["d"])

        elif action == "relabel_legend":
            el = find_by_id(op.get("target_id"))
            if el is None and op.get("flow_type"):
                el = find_by_id(f"legend-item-{slugify_id(op['flow_type'], 'ft')}")
            if el is None:
                rec["status"] = "not_found"
            else:
                for ch in el.iter():
                    if local_tag(ch) == "text" and op.get("new_label"):
                        rec["before_label"] = "".join(ch.itertext())
                        ch.text = str(op["new_label"])
                        if op.get("new_label_color"):
                            ch.attrib["fill"] = str(op["new_label_color"])
                    elif local_tag(ch) in ("line", "path") and op.get("new_stroke"):
                        rec["before_stroke"] = ch.attrib.get("stroke")
                        ch.attrib["stroke"] = str(op["new_stroke"])
                rec["after"] = {k: op.get(k) for k in ("new_label", "new_stroke", "new_label_color") if op.get(k)}

        elif action == "add_annotation":
            pl = ensure_patch_layer()
            x = float(op.get("x", 48))
            y = float(op.get("y", 48))
            txt = str(op.get("text", ""))
            aid = op.get("id") or f"patch-annot-{op_idx}"
            fill = op.get("fill", "#FFFBEB")
            stroke = op.get("stroke", "#B45309")
            tcol = op.get("text_color", "#78350F")
            pw = estimate_text_width(txt, 11.5) + 18.0
            g = ET.SubElement(pl, f"{{{SVG_NS}}}g", {"id": aid, "data-source-locator": op.get("source_locator", "")})
            ET.SubElement(g, f"{{{SVG_NS}}}rect", {"x": f"{x:.1f}", "y": f"{y - 16:.1f}", "width": f"{pw:.1f}", "height": "24", "rx": "5", "fill": fill, "stroke": stroke, "stroke-width": "1.2"})
            tel = ET.SubElement(g, f"{{{SVG_NS}}}text", {"x": f"{x + 9:.1f}", "y": f"{y:.1f}", "font-size": "11.5", "font-weight": "600", "fill": tcol})
            tel.text = txt
            rec["after"] = {"id": aid, "x": x, "y": y, "text": txt}

        elif action == "remove_element":
            el = find_by_id(op.get("target_id"))
            if el is None:
                rec["status"] = "not_found"
            else:
                par = find_parent(el)
                if par is not None:
                    par.remove(el)
                    rec["removed_tag"] = local_tag(el)
                else:
                    rec["status"] = "cannot_remove_root"

        elif action == "expand_viewbox":
            vb = root.attrib.get("viewBox", "")
            parts = [float(p) for p in re.split(r"[\s,]+", vb.strip()) if p]
            if len(parts) == 4:
                vx, vy, vw, vh = parts
                pad_r = float(op.get("pad_right", 0))
                pad_b = float(op.get("pad_bottom", 0))
                nw, nh = vw + pad_r, vh + pad_b
                root.attrib["viewBox"] = f"{vx:g} {vy:g} {nw:g} {nh:g}"
                root.attrib["width"] = f"{nw:g}"
                root.attrib["height"] = f"{nh:g}"
                rec["before"] = vb
                rec["after"] = root.attrib["viewBox"]
            else:
                rec["status"] = "invalid_viewbox"
        else:
            rec["status"] = "unsupported_op"

        change_records.append(rec)

    os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.join(out_dir, "diagram.svg")
    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    svg_str = xml_bytes.decode("utf-8").replace("\r\n", "\n")
    with open(svg_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg_str)
        if not svg_str.endswith("\n"):
            f.write("\n")

    png_path = os.path.join(out_dir, "diagram.png")
    pdf_path = os.path.join(out_dir, "diagram.pdf")
    render_info = render_svg_to_png_and_pdf(svg_path, png_path, pdf_path, dpi=dpi, preferred=renderer, cjk_font=detected_cjk)

    # Extract post-edit nodes/edges inventory for provenance & verification
    nodes_after = []
    edges_after = []
    for el in root.iter():
        if el.attrib.get("data-node-id"):
            nodes_after.append({
                "id": el.attrib["data-node-id"],
                "label": " ".join("".join(el.itertext()).split()),
                "source_locator": el.attrib.get("data-source-locator", ""),
            })
        elif el.attrib.get("data-edge-id") and el.attrib.get("data-from"):
            edges_after.append({
                "id": el.attrib["data-edge-id"],
                "from": el.attrib.get("data-from", ""),
                "to": el.attrib.get("data-to", ""),
                "flow_type": el.attrib.get("data-flow-type", ""),
                "source_locator": el.attrib.get("data-source-locator", ""),
            })

    prov_path = os.path.join(out_dir, "diagram_provenance.json")
    provenance = {
        "schema_version": "1.0.0",
        "tool": "schematic_roadmap_compiler.py",
        "tool_version": SCRIPT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "operation": "surgical_svg_edit",
        "source_svg": input_svg_path,
        "patch_file": patch_json_path,
        "case_id": patch_obj.get("case_id", ""),
        "detected_cjk_font": detected_cjk,
        "nodes": nodes_after,
        "edges": edges_after,
        "artifacts": {
            "editable_svg": svg_path,
            "rendered_png": png_path,
            "rendered_pdf": pdf_path,
        },
        "render_report": render_info,
        "change_records": change_records,
        "uncertainty": patch_obj.get("uncertainty", []),
    }
    with open(prov_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(provenance, f, ensure_ascii=False, indent=2)
    return provenance


# =============================================================================
# MULTI-BACKEND REAL PNG & PDF RENDERER (with built-in Matplotlib SVG-DOM Renderer)
# =============================================================================

def parse_svg_viewbox(root):
    vb = root.attrib.get("viewBox", "")
    nums = [float(x) for x in re.findall(r"[+-]?\d+(?:\.\d+)?", vb)]
    if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
        return nums[0], nums[1], nums[2], nums[3]
    w_m = re.search(r"([+-]?\d+(?:\.\d+)?)", root.attrib.get("width", "1200"))
    h_m = re.search(r"([+-]?\d+(?:\.\d+)?)", root.attrib.get("height", "760"))
    return 0.0, 0.0, float(w_m.group(1)) if w_m else 1200.0, float(h_m.group(1)) if h_m else 760.0


def mat_mul(a, b):
    return [
        [a[r][0]*b[0][c] + a[r][1]*b[1][c] + a[r][2]*b[2][c] for c in range(3)]
        for r in range(3)
    ]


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


def parse_svg_path_polylines(d_str):
    """Parse SVG path d attribute into list of (points, closed) subpaths."""
    tokens = re.findall(r"[MmLlHhVvCcQqZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?", d_str or "")
    subpaths = []
    cur = []
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    cmd = None
    i = 0

    def num():
        nonlocal i
        v = float(tokens[i])
        i += 1
        return v

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                if cur:
                    subpaths.append((cur, True))
                    cur = []
                cx, cy = sx, sy
                continue
        if cmd in ("M", "m"):
            x, y = num(), num()
            if cmd == "m":
                x, y = cx + x, cy + y
            if cur:
                subpaths.append((cur, False))
            cur = [(x, y)]
            cx, cy = x, y
            sx, sy = x, y
            cmd = "L" if cmd == "M" else "l"
        elif cmd in ("L", "l"):
            x, y = num(), num()
            if cmd == "l":
                x, y = cx + x, cy + y
            cur.append((x, y))
            cx, cy = x, y
        elif cmd in ("H", "h"):
            x = num()
            if cmd == "h":
                x = cx + x
            cur.append((x, cy))
            cx = x
        elif cmd in ("V", "v"):
            y = num()
            if cmd == "v":
                y = cy + y
            cur.append((cx, y))
            cy = y
        elif cmd in ("C", "c"):
            x1, y1, x2, y2, x3, y3 = num(), num(), num(), num(), num(), num()
            if cmd == "c":
                x1, y1, x2, y2, x3, y3 = cx+x1, cy+y1, cx+x2, cy+y2, cx+x3, cy+y3
            for step in range(1, 13):
                t = step / 12.0
                mt = 1.0 - t
                px = mt**3*cx + 3*mt**2*t*x1 + 3*mt*t**2*x2 + t**3*x3
                py = mt**3*cy + 3*mt**2*t*y1 + 3*mt*t**2*y2 + t**3*y3
                cur.append((px, py))
            cx, cy = x3, y3
        elif cmd in ("Q", "q"):
            x1, y1, x2, y2 = num(), num(), num(), num()
            if cmd == "q":
                x1, y1, x2, y2 = cx+x1, cy+y1, cx+x2, cy+y2
            for step in range(1, 11):
                t = step / 10.0
                mt = 1.0 - t
                px = mt**2*cx + 2*mt*t*x1 + t**2*x2
                py = mt**2*cy + 2*mt*t*y1 + t**2*y2
                cur.append((px, py))
            cx, cy = x2, y2
        else:
            i += 1
    if cur:
        subpaths.append((cur, False))
    return subpaths


def render_with_matplotlib(svg_path, png_path, pdf_path, dpi=300, cjk_font=None):
    """High-fidelity pure-Python Matplotlib SVG-DOM Vector Renderer (PNG + embedded-font PDF)."""
    import matplotlib  # type: ignore
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore
    from matplotlib.patches import Circle, Ellipse, FancyBboxPatch, Polygon, Rectangle  # type: ignore
    from matplotlib.lines import Line2D  # type: ignore

    # Embed TrueType fonts cleanly in PDF (Type 42) and select CJK-capable sans-serif font
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    sans_list = ["DejaVu Sans", "Liberation Sans", "Arial"]
    if cjk_font:
        sans_list = [cjk_font] + [x for x in sans_list if x != cjk_font]
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = sans_list
    plt.rcParams["axes.unicode_minus"] = False

    tree = ET.parse(svg_path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_svg_viewbox(root)

    # 96 SVG px == 1 inch -> exact 1:1 point scaling (1 SVG px = 0.75 pt)
    fig_w = max(4.0, vw / 96.0)
    fig_h = max(3.0, vh / 96.0)
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=dpi)
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(vx, vx + vw)
    ax.set_ylim(vy + vh, vy)  # Invert Y to match SVG coordinate system
    ax.set_aspect("equal")
    ax.axis("off")

    # Index marker colors from <defs>
    marker_colors = {}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "marker" and el.attrib.get("id"):
            mc = "#111827"
            for ch in el.iter():
                if ch.attrib.get("fill") and ch.attrib["fill"] not in ("none", "transparent"):
                    mc = ch.attrib["fill"]
                    break
            marker_colors[el.attrib["id"]] = mc

    def normalize_color(col):
        if not col or col in ("none", "transparent") or col.startswith("url("):
            return "none"
        m = re.match(r"rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", col.strip(), re.I)
        if m:
            return "#{:02x}{:02x}{:02x}".format(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return col.strip()

    def get_prop(el, key, default=None):
        if key in el.attrib:
            return el.attrib[key]
        sd = parse_style_dict(el.attrib.get("style", ""))
        return sd.get(key, default)

    def parse_dash(dash_str):
        if not dash_str or dash_str == "none":
            return None
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", dash_str)]
        return (0, [max(1.0, n * 0.75) for n in nums]) if nums else None

    def draw_arrowhead(tip, prev, color, sw):
        dx, dy = tip[0] - prev[0], tip[1] - prev[1]
        length = math.hypot(dx, dy)
        if length < 1e-4:
            return
        ux, uy = dx / length, dy / length
        px, py = -uy, ux
        alen = max(9.5, sw * 4.2)
        awid = max(4.2, sw * 1.9)
        bx, by = tip[0] - ux * alen, tip[1] - uy * alen
        nx, ny = tip[0] - ux * (alen * 0.72), tip[1] - uy * (alen * 0.72)
        poly = Polygon(
            [tip, (bx + px * awid, by + py * awid), (nx, ny), (bx - px * awid, by - py * awid)],
            closed=True, facecolor=color, edgecolor=color, linewidth=0.5, zorder=20
        )
        ax.add_patch(poly)

    z_counter = [1.0]

    def walk(el, parent_mat, inherited_alpha=1.0):
        tag = el.tag.split("}")[-1]
        if tag in ("defs", "metadata", "title", "desc", "style"):
            return
        cur_mat = mat_mul(parent_mat, parse_transform(el.attrib.get("transform", "")))
        op = float(get_prop(el, "opacity", 1.0)) * inherited_alpha
        if tag == "g" or tag == "svg":
            for ch in el:
                walk(ch, cur_mat, op)
            return

        z = z_counter[0]
        z_counter[0] += 0.01
        fill = get_prop(el, "fill", "none")
        stroke = get_prop(el, "stroke", "none")
        sw = float(re.sub(r"[^0-9.]", "", str(get_prop(el, "stroke-width", "1.0"))) or 1.0)
        f_alpha = float(get_prop(el, "fill-opacity", 1.0)) * op
        s_alpha = float(get_prop(el, "stroke-opacity", 1.0)) * op
        dash = parse_dash(get_prop(el, "stroke-dasharray", ""))
        fc = normalize_color(fill)
        ec = normalize_color(stroke)
        lw_pt = sw * 0.75

        if tag == "rect":
            x = float(el.attrib.get("x", 0))
            y = float(el.attrib.get("y", 0))
            w = float(el.attrib.get("width", 0))
            h = float(el.attrib.get("height", 0))
            rx = float(el.attrib.get("rx", el.attrib.get("ry", 0)) or 0)
            tx, ty = apply_mat(cur_mat, x, y)
            tx2, ty2 = apply_mat(cur_mat, x + w, y + h)
            rw, rh = abs(tx2 - tx), abs(ty2 - ty)
            ox, oy = min(tx, tx2), min(ty, ty2)
            if rx > 0.5 and rw > 2 * rx and rh > 2 * rx:
                patch = FancyBboxPatch(
                    (ox, oy), rw, rh,
                    boxstyle=f"round,pad=0,rounding_size={rx}",
                    facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0,
                    linestyle=dash if dash else "-", alpha=f_alpha if fc != "none" else s_alpha, zorder=z
                )
            else:
                patch = Rectangle(
                    (ox, oy), rw, rh,
                    facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0,
                    linestyle=dash if dash else "-", alpha=f_alpha if fc != "none" else s_alpha, zorder=z
                )
            ax.add_patch(patch)

        elif tag == "circle":
            cx, cy = apply_mat(cur_mat, float(el.attrib.get("cx", 0)), float(el.attrib.get("cy", 0)))
            r = float(el.attrib.get("r", 0))
            ax.add_patch(Circle((cx, cy), r, facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0, alpha=f_alpha, zorder=z))

        elif tag == "ellipse":
            cx, cy = apply_mat(cur_mat, float(el.attrib.get("cx", 0)), float(el.attrib.get("cy", 0)))
            rx = float(el.attrib.get("rx", 0))
            ry = float(el.attrib.get("ry", 0))
            ax.add_patch(Ellipse((cx, cy), 2 * rx, 2 * ry, facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0, alpha=f_alpha, zorder=z))

        elif tag in ("polygon", "polyline"):
            nums = [float(v) for v in re.findall(r"[+-]?\d+(?:\.\d+)?", el.attrib.get("points", ""))]
            pts = [apply_mat(cur_mat, nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                if tag == "polygon":
                    ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0, alpha=f_alpha, zorder=z))
                else:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    ax.add_line(Line2D(xs, ys, color=ec if ec != "none" else "#111827", linewidth=lw_pt, linestyle=dash if dash else "-", alpha=s_alpha, zorder=z))

        elif tag == "line":
            p1 = apply_mat(cur_mat, float(el.attrib.get("x1", 0)), float(el.attrib.get("y1", 0)))
            p2 = apply_mat(cur_mat, float(el.attrib.get("x2", 0)), float(el.attrib.get("y2", 0)))
            col = ec if ec != "none" else "#111827"
            ax.add_line(Line2D([p1[0], p2[0]], [p1[1], p2[1]], color=col, linewidth=lw_pt, linestyle=dash if dash else "-", alpha=s_alpha, zorder=z))
            me = get_prop(el, "marker-end", "")
            if me and "url(#" in me:
                mid = re.search(r"url\(#([^)]+)\)", me).group(1)
                draw_arrowhead(p2, p1, marker_colors.get(mid, col), sw)

        elif tag == "path":
            subpaths = parse_svg_path_polylines(el.attrib.get("d", ""))
            me = get_prop(el, "marker-end", "")
            ms = get_prop(el, "marker-start", "")
            for pts_raw, closed in subpaths:
                pts = [apply_mat(cur_mat, px, py) for px, py in pts_raw]
                if len(pts) < 2:
                    continue
                if fc != "none" and (closed or len(pts) >= 3):
                    ax.add_patch(Polygon(pts, closed=closed, facecolor=fc, edgecolor=ec, linewidth=lw_pt if ec != "none" else 0.0, linestyle=dash if dash else "-", alpha=f_alpha, zorder=z))
                elif ec != "none":
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    ax.add_line(Line2D(xs, ys, color=ec, linewidth=lw_pt, linestyle=dash if dash else "-", solid_joinstyle="round", alpha=s_alpha, zorder=z))
                if me and "url(#" in me and len(pts) >= 2:
                    mid = re.search(r"url\(#([^)]+)\)", me).group(1)
                    draw_arrowhead(pts[-1], pts[-2], marker_colors.get(mid, ec if ec != "none" else "#111827"), sw)
                if ms and "url(#" in ms and len(pts) >= 2:
                    mid = re.search(r"url\(#([^)]+)\)", ms).group(1)
                    draw_arrowhead(pts[0], pts[1], marker_colors.get(mid, ec if ec != "none" else "#111827"), sw)

        elif tag == "text":
            base_x = float(el.attrib.get("x", 0))
            base_y = float(el.attrib.get("y", 0))
            fs_raw = str(get_prop(el, "font-size", "12"))
            fs_px = float(re.sub(r"[^0-9.]", "", fs_raw) or 12.0)
            fs_pt = fs_px * 0.75
            fw = get_prop(el, "font-weight", "normal")
            weight = "bold" if str(fw).lower() in ("bold", "600", "700", "800", "900") else "normal"
            anchor = get_prop(el, "text-anchor", "start")
            ha = {"start": "left", "middle": "center", "end": "right"}.get(anchor, "left")
            tcol = fc if fc != "none" else "#111827"
            tspans = [ch for ch in el if ch.tag.split("}")[-1] == "tspan"]
            if tspans:
                cur_y = base_y
                for ts in tspans:
                    txt = (ts.text or "").strip()
                    tx_raw = float(ts.attrib.get("x", base_x))
                    if "y" in ts.attrib:
                        cur_y = float(ts.attrib["y"])
                    elif "dy" in ts.attrib:
                        dy_s = ts.attrib["dy"]
                        dy_v = float(re.sub(r"[^0-9.\-+]", "", dy_s) or 0)
                        if "em" in dy_s:
                            dy_v *= fs_px
                        cur_y += dy_v
                    if txt:
                        tx, ty = apply_mat(cur_mat, tx_raw, cur_y)
                        ax.text(tx, ty, txt, fontsize=fs_pt, fontweight=weight, color=tcol, ha=ha, va="baseline", alpha=f_alpha, zorder=z + 50)
            else:
                txt = "".join(el.itertext()).strip()
                if txt:
                    tx, ty = apply_mat(cur_mat, base_x, base_y)
                    ax.text(tx, ty, txt, fontsize=fs_pt, fontweight=weight, color=tcol, ha=ha, va="baseline", alpha=f_alpha, zorder=z + 50)

    ident = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    walk(root, ident, 1.0)

    fig.savefig(png_path, dpi=dpi, facecolor="white", edgecolor="none")
    fig.savefig(pdf_path, facecolor="white", edgecolor="none")
    plt.close(fig)
    return {"backend": "matplotlib_svg_dom", "dpi": dpi, "cjk_font": cjk_font, "png_bytes": os.path.getsize(png_path), "pdf_bytes": os.path.getsize(pdf_path)}


def write_stdlib_emergency_png_pdf(svg_path, png_path, pdf_path):
    """Pure-stdlib emergency fallback producing a valid PNG + valid vector PDF if zero graphic libraries exist."""
    tree = ET.parse(svg_path)
    root = tree.getroot()
    _, _, vw, vh = parse_svg_viewbox(root)
    w, h = max(400, min(1600, int(vw))), max(300, min(1200, int(vh)))

    # Minimal valid RGB PNG (white background with border)
    raw_rows = bytearray()
    for y in range(h):
        raw_rows.append(0)  # filter byte
        if y < 4 or y >= h - 4:
            raw_rows.extend(b"\x33\x41\x55" * w)
        else:
            raw_rows.extend(b"\x33\x41\x55" * 4 + b"\xff\xff\xff" * (w - 8) + b"\x33\x41\x55" * 4)

    def png_chunk(ctype, data):
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", idat) + png_chunk(b"IEND", b"")
    with open(png_path, "wb") as f:
        f.write(png_bytes)

    # Minimal valid PDF 1.4 referencing SVG rectangles
    stream = f"0.2 0.25 0.33 RG 1.5 w 10 10 {vw - 20:.1f} {vh - 20:.1f} re S\n".encode("ascii")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        f"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 {vw:.1f} {vh:.1f}] /Contents 4 0 R >> endobj\n".encode("ascii"),
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"endstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for o in objs:
        offs.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offs:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    with open(pdf_path, "wb") as f:
        f.write(bytes(out))
    return {"backend": "stdlib_emergency_fallback", "warning": "Install matplotlib, cairosvg, or rsvg-convert for full text rendering."}


def render_svg_to_png_and_pdf(svg_path, png_path, pdf_path, dpi=300, preferred="auto", cjk_font=None):
    """Render SVG to real PNG + PDF with graceful multi-backend fallback."""
    errors = []
    order = (
        ["rsvg", "cairosvg", "inkscape", "matplotlib", "stdlib"]
        if preferred == "auto"
        else [preferred, "matplotlib", "stdlib"]
    )
    for bk in order:
        if bk == "rsvg" and shutil.which("rsvg-convert"):
            try:
                p1 = subprocess.run(["rsvg-convert", "-d", str(dpi), "-p", str(dpi), "-f", "png", "-o", png_path, svg_path], capture_output=True, timeout=60)
                p2 = subprocess.run(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path], capture_output=True, timeout=60)
                if p1.returncode == 0 and p2.returncode == 0 and os.path.getsize(png_path) > 200 and os.path.getsize(pdf_path) > 200:
                    return {"backend": "rsvg-convert", "dpi": dpi, "png_bytes": os.path.getsize(png_path), "pdf_bytes": os.path.getsize(pdf_path)}
                errors.append(f"rsvg-convert returned {p1.returncode}/{p2.returncode}")
            except Exception as e:
                errors.append(f"rsvg-convert: {e}")

        elif bk == "cairosvg":
            try:
                import cairosvg  # type: ignore
                scale = float(dpi) / 96.0
                cairosvg.svg2png(url=svg_path, write_to=png_path, scale=scale)
                cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
                if os.path.getsize(png_path) > 200 and os.path.getsize(pdf_path) > 200:
                    return {"backend": "cairosvg", "dpi": dpi, "png_bytes": os.path.getsize(png_path), "pdf_bytes": os.path.getsize(pdf_path)}
            except Exception as e:
                errors.append(f"cairosvg: {e}")

        elif bk == "inkscape" and shutil.which("inkscape"):
            try:
                p1 = subprocess.run(["inkscape", svg_path, f"--export-dpi={dpi}", f"--export-filename={png_path}"], capture_output=True, timeout=90)
                p2 = subprocess.run(["inkscape", svg_path, f"--export-filename={pdf_path}"], capture_output=True, timeout=90)
                if p1.returncode == 0 and p2.returncode == 0 and os.path.getsize(png_path) > 200 and os.path.getsize(pdf_path) > 200:
                    return {"backend": "inkscape", "dpi": dpi, "png_bytes": os.path.getsize(png_path), "pdf_bytes": os.path.getsize(pdf_path)}
                errors.append(f"inkscape returned {p1.returncode}/{p2.returncode}")
            except Exception as e:
                errors.append(f"inkscape: {e}")

        elif bk == "matplotlib":
            try:
                return render_with_matplotlib(svg_path, png_path, pdf_path, dpi=dpi, cjk_font=cjk_font)
            except Exception as e:
                errors.append(f"matplotlib: {e}")

        elif bk == "stdlib":
            res = write_stdlib_emergency_png_pdf(svg_path, png_path, pdf_path)
            res["prior_backend_errors"] = errors
            return res

    res = write_stdlib_emergency_png_pdf(svg_path, png_path, pdf_path)
    res["prior_backend_errors"] = errors
    return res


# =============================================================================
# HARBOR RESULT.JSON EARLY CHECKPOINT WRITER
# =============================================================================

def write_result_checkpoint(checkpoint_path, provenance, case_json_path=None, status="partial", summary_note=""):
    """Write or update Harbor /app/output/result.json honoring case_id and all output_contract fields."""
    case_obj = {}
    if case_json_path and os.path.isfile(case_json_path):
        with open(case_json_path, "r", encoding="utf-8") as f:
            case_obj = json.load(f)

    case_id = case_obj.get("case_id") or provenance.get("case_id", "")
    artifacts = provenance.get("artifacts", {})
    sources = []
    for n in provenance.get("nodes", []):
        if n.get("source_locator") and n["source_locator"] not in sources:
            sources.append(n["source_locator"])
    for e in provenance.get("edges", []):
        if e.get("source_locator") and e["source_locator"] not in sources:
            sources.append(e["source_locator"])

    result = {
        "case_id": case_id,
        "status": status,
        "mode": provenance.get("mode", provenance.get("operation", "")),
        "summary": summary_note or f"Generated editable vector diagram ({provenance.get('operation')}) with rendered PNG/PDF previews and element provenance.",
        "editable_source": artifacts.get("editable_svg", ""),
        "editable_mermaid": artifacts.get("editable_mermaid", ""),
        "rendered_png": artifacts.get("rendered_png", ""),
        "rendered_pdf": artifacts.get("rendered_pdf", ""),
        "provenance_report": os.path.join(os.path.dirname(artifacts.get("editable_svg", "")), "diagram_provenance.json") if artifacts.get("editable_svg") else "",
        "export_check": {
            "renderer": provenance.get("render_report", {}).get("backend", ""),
            "dpi": provenance.get("canvas", {}).get("dpi", 300),
            "cjk_font": provenance.get("detected_cjk_font"),
            "png_bytes": provenance.get("render_report", {}).get("png_bytes", 0),
            "pdf_bytes": provenance.get("render_report", {}).get("pdf_bytes", 0),
        },
        "sources": sources,
        "uncertainty": provenance.get("uncertainty", []),
        "change_records": provenance.get("change_records", []),
    }

    # Ensure every key required by case.json output_contract is populated (no fabricated data)
    oc = case_obj.get("output_contract")
    req_keys = []
    if isinstance(oc, list):
        req_keys = [str(k) for k in oc]
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            req_keys = [str(k) for k in oc["required_fields"]]
        elif isinstance(oc.get("required"), list):
            req_keys = [str(k) for k in oc["required"]]
        elif isinstance(oc.get("fields"), dict):
            req_keys = list(oc["fields"].keys())
        elif isinstance(oc.get("fields"), list):
            req_keys = [str(k) for k in oc["fields"]]
        else:
            req_keys = [k for k in oc.keys() if k not in ("description", "format", "version", "notes", "schema_version")]

    for k in req_keys:
        if k not in result:
            kl = k.lower()
            if "svg" in kl or "editable" in kl or "source_file" in kl:
                result[k] = artifacts.get("editable_svg", "")
            elif "png" in kl or "preview" in kl or "image" in kl:
                result[k] = artifacts.get("rendered_png", "")
            elif "pdf" in kl or "export" in kl:
                result[k] = artifacts.get("rendered_pdf", "")
            elif "provenance" in kl or "mapping" in kl:
                result[k] = result["provenance_report"]
            elif "entity" in kl or "component" in kl or "node" in kl:
                result[k] = provenance.get("nodes", [])
            elif "edge" in kl or "relation" in kl or "flow" in kl:
                result[k] = provenance.get("edges", [])
            elif "change" in kl or "edit" in kl or "diff" in kl:
                result[k] = provenance.get("change_records", [])
            else:
                result[k] = "[PENDING_VERIFICATION]" if status == "partial" else "[NOT_REPORTED]"

    os.makedirs(os.path.dirname(os.path.abspath(checkpoint_path)), exist_ok=True)
    with open(checkpoint_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


def main():
    ap = argparse.ArgumentParser(
        description="Compile layered editable scientific schematics/roadmaps or perform surgical SVG edits, with real PNG/PDF rendering."
    )
    ap.add_argument("--scaffold", action="store_true", help="Generate starter diagram_spec.json from source index.")
    ap.add_argument("--source-index", default="/app/work/diagram_source_index.json", help="Source index JSON from Script 1.")
    ap.add_argument("--mode", default="auto", choices=["auto", "apparatus_schematic", "technical_roadmap", "process_flowchart"], help="Diagram mode for --scaffold.")
    ap.add_argument("--out", default="/app/work/diagram_spec.json", help="Output path for --scaffold spec JSON.")

    ap.add_argument("--spec", default=None, help="Path to declarative diagram_spec.json to compile.")
    ap.add_argument("--edit-svg", default=None, help="Path to existing SVG for source-preserving surgical editing.")
    ap.add_argument("--patch", default=None, help="Path to JSON patch file for --edit-svg.")
    ap.add_argument("--out-dir", default="/app/output", help="Output directory for diagram.svg, .png, .pdf, .mmd, and provenance JSON.")
    ap.add_argument("--dpi", type=int, default=300, help="Target PNG rendering DPI (default 300).")
    ap.add_argument("--renderer", default="auto", choices=["auto", "rsvg", "cairosvg", "inkscape", "matplotlib", "stdlib"], help="PNG/PDF rendering backend.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json for result.json checkpointing.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write/update Harbor result.json (e.g. /app/output/result.json).")
    ap.add_argument("--checkpoint-status", default="partial", choices=["partial", "completed", "failed"], help="Status value written to checkpoint result.json.")
    args = ap.parse_args()

    if args.scaffold:
        spec = generate_scaffold(args.source_index, args.out, mode=args.mode)
        print(json.dumps({"status": "ok", "action": "scaffold", "mode": spec["mode"], "nodes": len(spec["nodes"]), "edges": len(spec["edges"]), "out": args.out}, ensure_ascii=False, indent=2))
        return

    if args.edit_svg:
        if not args.patch:
            ap.error("--edit-svg requires --patch <svg_patch.json>")
        prov = surgical_edit_svg(args.edit_svg, args.patch, args.out_dir, dpi=args.dpi, renderer=args.renderer)
        if args.init_checkpoint:
            write_result_checkpoint(args.init_checkpoint, prov, case_json_path=args.case_json, status=args.checkpoint_status)
        print(json.dumps({"status": "ok", "action": "surgical_svg_edit", "changes": len(prov["change_records"]), "render": prov["render_report"], "out_dir": args.out_dir}, ensure_ascii=False, indent=2))
        return

    if args.spec:
        with open(args.spec, "r", encoding="utf-8") as f:
            spec = json.load(f)
        prov = compile_diagram_spec(spec, args.out_dir, dpi=args.dpi, renderer=args.renderer, source_index_path=args.source_index)
        if args.init_checkpoint:
            write_result_checkpoint(args.init_checkpoint, prov, case_json_path=args.case_json, status=args.checkpoint_status)
        print(json.dumps({
            "status": "ok",
            "action": "compile_spec",
            "mode": prov["mode"],
            "nodes": len(prov["nodes"]),
            "edges": len(prov["edges"]),
            "render": prov["render_report"],
            "out_dir": args.out_dir,
        }, ensure_ascii=False, indent=2))
        return

    ap.error("Specify one of --scaffold, --spec <file>, or --edit-svg <svg> --patch <json>.")


if __name__ == "__main__":
    main()
