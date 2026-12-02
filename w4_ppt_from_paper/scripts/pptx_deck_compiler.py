#!/usr/bin/env python3
"""Script 2: Deterministic Academic Paper-to-PPTX Compiler & Preview Renderer.

Capabilities:
  1. --scaffold <deck_spec.json>: Generates a grounded, duration-calibrated starter
     declarative slide deck spec directly from paper_deck_index.json + case_brief.json.
  2. Compiles deck_spec.json into a REAL, fully editable PowerPoint .pptx file:
       - Uses python-pptx (preserving organizer .pptx templates/masters) when installed,
       - Automatically falls back (or via --stdlib-ooxml) to a pure-Python stdlib OOXML
         (ZIP + XML) builder supporting 8 structured academic layouts, native editable
         <a:tbl> tables, embedded figures/charts, and per-slide speaker notes.
  3. Renders real visual inspection previews:
       - /app/output/presentation.pdf and /app/output/slide_previews/slide_NN.png
       - Uses libreoffice/soffice + pdftoppm/pymupdf when available, else falls back to
         a high-fidelity matplotlib OOXML-XML renderer reading the actual compiled .pptx.
  4. Emits /app/output/slide_evidence_map.json, /app/output/speaker_notes.md,
     /app/output/render_manifest.json, and optional Stage-2 checkpoint / final result.json.
"""

import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "resources"))

EMU_PER_INCH = 914400

XML_NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

VISUAL_TYPE_BADGES = {
    "empirical_data": ("EMPIRICAL DATA", "#009E73"),
    "schematic_architecture": ("SCHEMATIC / ARCHITECTURE", "#0072B2"),
    "qualitative_example": ("QUALITATIVE EXAMPLE", "#CC79A7"),
    "unclassified_visual": ("PAPER VISUAL", "#4A5568"),
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return json.load(f)


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def hex_no_hash(color, default="1B365D"):
    c = (color or default).strip().lstrip("#").upper()
    if len(c) == 6 and re.match(r"^[0-9A-F]{6}$", c):
        return c
    return default


def inch_to_emu(val):
    return int(round(float(val) * EMU_PER_INCH))


def truncate_clean(text, max_chars):
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars - 3].rsplit(" ", 1)[0]
    if len(cut) < max_chars * 0.55:
        cut = s[: max_chars - 3]
    return cut.rstrip(" ,;:") + "..."


def has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def pick_font_family(theme, font_audit, prefer_cjk=False):
    raw_font = theme.get("font_cjk" if prefer_cjk else "font_latin", "DejaVu Sans")
    subs = (font_audit or {}).get("substitutions", {})
    if raw_font in subs and subs[raw_font]:
        return subs[raw_font]
    return raw_font


def load_themes_resource():
    return load_json(os.path.join(RESOURCES_DIR, "academic_deck_themes.json")) or {}


def get_image_dimensions(path):
    """Return (width_px, height_px, ext) for PNG or JPEG image."""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return int(im.width), int(im.height), ext or "png"
    except Exception:
        pass
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h), "png"
    except Exception:
        pass
    return 1000, 620, ext or "png"


def fit_box_aspect(box_x, box_y, box_w, box_h, img_w, img_h):
    """Fit an image inside (box_x, box_y, box_w, box_h) preserving aspect ratio."""
    if not img_w or not img_h:
        return box_x, box_y, box_w, box_h
    img_ratio = float(img_w) / float(img_h)
    box_ratio = float(box_w) / float(box_h)
    if img_ratio > box_ratio:
        new_w = box_w
        new_h = box_w / img_ratio
        new_x = box_x
        new_y = box_y + (box_h - new_h) / 2.0
    else:
        new_h = box_h
        new_w = box_h * img_ratio
        new_x = box_x + (box_w - new_w) / 2.0
        new_y = box_y
    return round(new_x, 4), round(new_y, 4), round(new_w, 4), round(new_h, 4)


def render_grounded_chart(chart_spec, theme, out_png_path):
    """Render a crisp 200-DPI colorblind-safe chart strictly from grounded numbers in chart_spec."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        return None

    categories = [str(c) for c in chart_spec.get("categories", [])]
    series = chart_spec.get("series", [])
    if not categories or not series:
        return None

    ctype = (chart_spec.get("type") or "bar").lower()
    palette = theme.get("chart_series", ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00"])
    primary = theme.get("primary", "#1B365D")
    text_color = theme.get("text_primary", "#1A202C")
    muted = theme.get("text_muted", "#718096")

    fig, ax = plt.subplots(figsize=(6.8, 4.15), dpi=200)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    x = np.arange(len(categories))
    if ctype == "line":
        for idx, ser in enumerate(series):
            vals = [float(v) for v in ser.get("values", [])[: len(categories)]]
            if len(vals) != len(categories):
                continue
            col = palette[idx % len(palette)]
            ax.plot(x, vals, marker="o", linewidth=2.4, markersize=6, color=col, label=str(ser.get("name", f"S{idx+1}")))
            for xi, yi in zip(x, vals):
                ax.annotate(f"{yi:g}", (xi, yi), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8.5, color=text_color, fontweight="bold")
    else:
        n_ser = max(1, len(series))
        width = min(0.72 / n_ser, 0.34)
        for idx, ser in enumerate(series):
            vals = [float(v) for v in ser.get("values", [])[: len(categories)]]
            if len(vals) != len(categories):
                continue
            col = palette[idx % len(palette)]
            offset = (idx - (n_ser - 1) / 2.0) * width
            bars = ax.bar(x + offset, vals, width=width * 0.92, color=col, edgecolor="#FFFFFF", linewidth=0.8, label=str(ser.get("name", f"S{idx+1}")))
            for bar, yi in zip(bars, vals):
                ax.text(
                    bar.get_x() + bar.get_width() / 2.0,
                    bar.get_height(),
                    f"{yi:g}",
                    ha="center",
                    va="bottom",
                    fontsize=8.5,
                    color=text_color,
                    fontweight="bold",
                )

    ax.set_xticks(x)
    ax.set_xticklabels([truncate_clean(c, 18) for c in categories], fontsize=9.5, color=text_color)
    ylabel = chart_spec.get("ylabel", "")
    unit = chart_spec.get("unit", "")
    if ylabel and unit and unit not in ylabel:
        ylabel = f"{ylabel} ({unit})"
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=10, color=text_color, fontweight="bold")
    if chart_spec.get("title"):
        ax.set_title(truncate_clean(chart_spec["title"], 64), fontsize=11.5, fontweight="bold", color=primary, pad=10)
    ax.grid(axis="y", linestyle="--", alpha=0.35, color="#94A3B8")
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD5E0")
    ax.spines["bottom"].set_color("#CBD5E0")
    ax.tick_params(axis="y", labelsize=9, colors=text_color)

    # Give headroom for value labels
    ymin, ymax = ax.get_ylim()
    if ymax > ymin:
        ax.set_ylim(ymin, ymax + (ymax - ymin) * 0.14)

    if len(series) > 1 or series[0].get("name"):
        ax.legend(frameon=False, fontsize=8.8, loc="upper right")

    src_cap = chart_spec.get("source_caption", "")
    if src_cap:
        fig.text(0.02, 0.015, truncate_clean(src_cap, 85), fontsize=7.8, color=muted)

    plt.tight_layout(rect=[0.0, 0.04 if src_cap else 0.0, 1.0, 1.0])
    os.makedirs(os.path.dirname(os.path.abspath(out_png_path)), exist_ok=True)
    fig.savefig(out_png_path, dpi=200)
    plt.close(fig)
    return out_png_path


# ---------------------------------------------------------------------------
# Scaffold Generator (Paper Index + Case Brief -> Grounded Starter deck_spec)
# ---------------------------------------------------------------------------

def build_scaffold_deck_spec(paper_index, case_brief, preset_override=None, theme_override=None):
    """Deterministically scaffold a grounded, duration-calibrated deck_spec.json from indexed paper evidence."""
    themes_res = load_themes_resource()
    constraints = (case_brief or {}).get("constraints", {})
    preset_key = preset_override or constraints.get("talk_preset", "12min")
    preset = themes_res.get("talk_duration_presets", {}).get(preset_key, {"target_slides": 8, "duration_sec": 720, "sec_per_slide": 72})

    meta = (paper_index or {}).get("paper_meta", {})
    title = meta.get("title") or "[NOT_REPORTED]"
    authors = meta.get("authors") or "[NOT_REPORTED]"
    lang = constraints.get("language") or meta.get("language_detected") or "en"
    theme_name = theme_override or "academic_navy"

    sections = (paper_index or {}).get("sections", [])
    tables = (paper_index or {}).get("tables", [])
    figures = (paper_index or {}).get("figures", [])
    equations = (paper_index or {}).get("equations", [])
    limitations = (paper_index or {}).get("limitations", [])
    spine = (paper_index or {}).get("narrative_spine_candidates", {})

    def sec_ref(entry, ev_type="method_definition"):
        return {
            "section_id": entry.get("section_id", "sec_00_preamble"),
            "paragraph_id": entry.get("paragraph_id"),
            "page": entry.get("page", 1),
            "figure_id": None,
            "table_id": None,
            "evidence_type": ev_type,
            "verbatim_quote": truncate_clean(entry.get("quote", ""), 200),
        }

    def first_valid_ref(candidates, fallback_role=None):
        if candidates:
            return sec_ref(candidates[0])
        for sec in sections:
            if (fallback_role is None or sec.get("role") == fallback_role) and sec.get("paragraphs"):
                p = sec["paragraphs"][0]
                return {
                    "section_id": sec["section_id"],
                    "paragraph_id": p["paragraph_id"],
                    "page": p["page"],
                    "figure_id": None,
                    "table_id": None,
                    "evidence_type": "method_definition",
                    "verbatim_quote": truncate_clean(p["text"], 180),
                }
        return {
            "section_id": "sec_00_preamble",
            "paragraph_id": None,
            "page": 1,
            "figure_id": None,
            "table_id": None,
            "evidence_type": "method_definition",
            "verbatim_quote": truncate_clean(title, 140),
        }

    prob_cands = spine.get("abstract_and_problem", [])
    meth_cands = spine.get("method_highlights", [])
    exp_cands = spine.get("experiment_highlights", [])
    lim_cands = limitations or spine.get("limitations_and_conclusions", [])
    b_max = 30 if lang == "zh" else 90
    s_max = 36 if lang == "zh" else 110

    slides = []

    # Slide 1: Title Slide
    s1_ref = first_valid_ref(prob_cands, "abstract")
    s1_takeaway = truncate_clean(prob_cands[0]["quote"], s_max) if prob_cands else truncate_clean(title, s_max)
    slides.append({
        "slide_id": "S01",
        "narrative_stage": "title",
        "layout": "title_slide",
        "kicker": "ACADEMIC PAPER PRESENTATION",
        "title": truncate_clean(title, 40 if lang == "zh" else 95),
        "subtitle": f"Audience: {constraints.get('audience', 'Academic peers')} | Target: {preset.get('label', preset_key)}",
        "meta_lines": [
            f"Authors: {truncate_clean(authors, 45 if lang == 'zh' else 90)}",
            f"Source: {', '.join(sf['rel_path'] for sf in meta.get('source_files', [])[:2]) or '[NOT_REPORTED]'}",
        ],
        "takeaway": s1_takeaway,
        "pacing_sec": 45,
        "speaker_notes": {
            "transition": "Welcome everyone; today I will walk through the core research question, method design, quantitative findings, and explicit scope boundaries of this paper.",
            "oral_script": f"Set the stage by introducing the study '{truncate_clean(title, 60)}' and explaining why the problem matters for this audience before diving into the baseline bottleneck on the next slide.",
            "emphasis": "State the central thesis in one crisp sentence and preview the 4-part roadmap: problem gap, method mechanism, empirical evidence, and limitations.",
            "qa_backup": "Confirm source document version and authors from page 1 front matter if asked.",
        },
        "source_refs": [s1_ref],
    })

    # Slide 2: Motivation & Gap
    left_prob = [truncate_clean(c["quote"], b_max) for c in prob_cands[:2]] or ["[NOT_REPORTED] Problem background extracted from introduction."]
    right_gap = [truncate_clean(c["quote"], b_max) for c in prob_cands[2:4]] or [truncate_clean(c["quote"], b_max) for c in meth_cands[:2]] or ["[NOT_REPORTED] Core research question and technical gap."]
    s2_refs = [sec_ref(c, "prior_work" if idx == 0 else "method_definition") for idx, c in enumerate(prob_cands[:3])] or [s1_ref]
    slides.append({
        "slide_id": "S02",
        "narrative_stage": "problem_or_motivation",
        "layout": "motivation_gap",
        "kicker": "01 / PROBLEM & GAP",
        "title": "Why Existing Approaches Fall Short and What This Paper Targets",
        "left_title": "Research Context & Challenge",
        "left_bullets": left_prob[:2],
        "right_title": "Core Gap & Paper Objective",
        "right_bullets": right_gap[:2],
        "bottom_callout": "Narrative link: Separate prior baseline constraints from this paper's concrete contribution.",
        "pacing_sec": 65,
        "speaker_notes": {
            "transition": "Now that we have the headline contribution, let us clarify what breaks in existing pipelines and why a structural redesign is necessary.",
            "oral_script": "Walk the audience through the left context points first, then contrast them against the concrete gap on the right without reading the bullets verbatim.",
            "emphasis": "Explicitly separate prior-work limitations from the hypothesis tested by this study.",
            "qa_backup": "Refer to the Introduction / Related Work citations if asked which specific baseline motivated this design.",
        },
        "source_refs": s2_refs,
    })

    # Slide 3: Method Pipeline
    stages = []
    for idx, mc in enumerate(meth_cands[:3], start=1):
        stages.append({
            "step": f"Stage {idx}",
            "heading": truncate_clean(mc.get("heading", f"Module {idx}"), 16 if lang == "zh" else 34),
            "detail": truncate_clean(mc.get("quote", ""), b_max),
        })
    while len(stages) < 3:
        n = len(stages) + 1
        stages.append({"step": f"Stage {n}", "heading": f"Component {n}", "detail": "[NOT_REPORTED] Refine from paper method section."})
    eq_strip = ""
    if equations:
        eq0 = equations[0]
        eq_strip = f"{eq0['eq_id']} (p.{eq0['page']}): " + ("[IMAGE_FORMULA] Verify visual equation from PDF." if eq0.get("garbled") else truncate_clean(eq0["text"], 80))
    s3_refs = [sec_ref(c, "method_definition") for c in meth_cands[:3]] or [s1_ref]
    slides.append({
        "slide_id": "S03",
        "narrative_stage": "method",
        "layout": "method_pipeline",
        "kicker": "02 / METHODOLOGY",
        "title": "Core Method Architecture and End-to-End Mechanism",
        "stages": stages,
        "equation_strip": eq_strip or "Key mechanism: End-to-end grounded formulation (see Method section).",
        "pacing_sec": 80,
        "speaker_notes": {
            "transition": "To close the gap we just saw, the authors introduce a structured pipeline shown left-to-right.",
            "oral_script": "Explain the dataflow across each stage sequentially, clarifying inputs, intermediate representations, and why each design choice directly targets the bottleneck.",
            "emphasis": "Highlight the key formulation or design invariant at the bottom strip rather than reciting algebra line by line.",
            "qa_backup": "Keep hyperparameter and implementation setup details ready from the Method section.",
        },
        "source_refs": s3_refs,
    })

    # Slide 4: Figure Spotlight (if figures exist)
    if figures:
        fig0 = figures[0]
        vtype = fig0.get("visual_type", "unclassified_visual")
        s4_ref = {
            "section_id": fig0.get("section_id", "sec_00_preamble"),
            "paragraph_id": None,
            "page": fig0.get("page", 1),
            "figure_id": fig0["figure_id"],
            "table_id": None,
            "evidence_type": "schematic" if vtype == "schematic_architecture" else ("empirical_data" if vtype == "empirical_data" else "method_definition"),
            "verbatim_quote": truncate_clean(fig0.get("caption", ""), 200),
        }
        right_pts = [
            f"Visual role: {vtype.replace('_', ' ').title()} ({fig0['figure_id']}, p.{fig0.get('page', 1)}).",
            truncate_clean(fig0.get("caption", ""), 115),
        ]
        if vtype == "schematic_architecture":
            right_pts.append("[SCHEMATIC_ONLY] Conceptual architecture view — quantitative evidence is presented separately.")
        slides.append({
            "slide_id": f"S{len(slides)+1:02d}",
            "narrative_stage": "method" if vtype == "schematic_architecture" else "results_or_evidence",
            "layout": "figure_spotlight",
            "kicker": "03 / VISUAL EVIDENCE",
            "title": f"{fig0['figure_id']}: {truncate_clean(fig0.get('caption', 'Paper Figure'), 68)}",
            "figure_id": fig0["figure_id"],
            "visual_type": vtype,
            "image_path": fig0.get("extracted_image_path"),
            "visual_caption": f"{fig0['figure_id']} (p.{fig0.get('page', 1)}): {truncate_clean(fig0.get('caption', ''), 120)}",
            "bullets": right_pts[:4],
            "pacing_sec": 75,
            "speaker_notes": {
                "transition": f"Let us examine {fig0['figure_id']} from page {fig0.get('page', 1)} to make the mechanism and behavior concrete.",
                "oral_script": "Guide the audience's eyes from the main visual panel on the left toward the interpretive takeaways on the right, explicitly noting axes, modules, and units.",
                "emphasis": "Remind listeners whether this visual is an architectural schematic or measured experimental data so conclusions stay rigorously calibrated.",
                "qa_backup": f"Exact caption source: {fig0['figure_id']} on page {fig0.get('page', 1)}.",
            },
            "source_refs": [s4_ref],
        })

    # Slide 5: Quantitative Results Table (if tables exist, else two_column_evidence)
    if tables:
        tab0 = tables[0]
        headers = (tab0.get("headers") or ["Metric", "Value"])[:6]
        rows = [r[: len(headers)] for r in (tab0.get("rows") or [])[:6]]
        # Pad short rows safely
        rows = [r + [""] * (len(headers) - len(r)) for r in rows]
        if not rows:
            rows = [["[NOT_REPORTED]"] + [""] * (len(headers) - 1)]
        tab_ref = {
            "section_id": tab0.get("section_id", "sec_00_preamble"),
            "paragraph_id": None,
            "page": tab0.get("page", 1),
            "figure_id": None,
            "table_id": tab0["table_id"],
            "evidence_type": "empirical_data",
            "verbatim_quote": truncate_clean(tab0.get("caption", ""), 200),
        }
        units_str = ", ".join(tab0.get("units_detected", [])[:5]) or "as reported in table"
        slides.append({
            "slide_id": f"S{len(slides)+1:02d}",
            "narrative_stage": "results_or_evidence",
            "layout": "results_table",
            "kicker": "04 / QUANTITATIVE RESULTS",
            "title": f"{tab0['table_id']}: {truncate_clean(tab0.get('caption', 'Main Quantitative Comparison'), 66)}",
            "table_id": tab0["table_id"],
            "headers": headers,
            "rows": rows,
            "takeaway": f"Source: {tab0['table_id']} (p.{tab0.get('page', 1)}); units preserved ({units_str}). Compare proposed method against baselines.",
            "pacing_sec": 85,
            "speaker_notes": {
                "transition": f"Moving from design to empirical validation, {tab0['table_id']} summarizes the primary quantitative comparison.",
                "oral_script": "Orient listeners to the table columns and units first, then spotlight the largest performance delta over the strongest baseline rather than reading every cell aloud.",
                "emphasis": "All numeric values and units are copied verbatim from the paper table without re-rounding or extrapolation.",
                "qa_backup": f"If questioned on experimental protocol or variance, cite {tab0['table_id']} and its surrounding section on page {tab0.get('page', 1)}.",
            },
            "source_refs": [tab_ref],
        })
    else:
        exp_left = [truncate_clean(c["quote"], 115) for c in exp_cands[:3]] or ["[NOT_REPORTED] Experimental findings from paper."]
        exp_right = [truncate_clean(c["quote"], 115) for c in exp_cands[3:6]] or ["[NOT_REPORTED] Ablation or secondary evaluation analysis."]
        e_refs = [sec_ref(c, "empirical_data") for c in exp_cands[:3]] or [s1_ref]
        slides.append({
            "slide_id": f"S{len(slides)+1:02d}",
            "narrative_stage": "results_or_evidence",
            "layout": "two_column_evidence",
            "kicker": "04 / EMPIRICAL EVIDENCE",
            "title": "Primary Experimental Findings and Supporting Analysis",
            "left_title": "Main Quantitative Findings",
            "left_bullets": exp_left[:3],
            "right_title": "Ablation & Diagnostic Checks",
            "right_bullets": exp_right[:3],
            "pacing_sec": 80,
            "speaker_notes": {
                "transition": "Let us review the core empirical findings reported in the evaluation section.",
                "oral_script": "Highlight the main quantitative gains on the left and verify whether each component contributes as expected using the diagnostic evidence on the right.",
                "emphasis": "Keep baseline metrics clearly separated from the authors' proposed method.",
                "qa_backup": "Point to the Experiments section locators listed in the footer.",
            },
            "source_refs": e_refs,
        })

    # Slide 6: Limitations & Key Takeaways (MANDATORY narrative stage)
    lim_bullets = [truncate_clean(c["quote"], b_max) for c in lim_cands[:2]] or ["[NOT_REPORTED] No explicit limitations section detected; scope boundaries remain open."]
    takeaway_bullets = [truncate_clean(c["quote"], b_max) for c in (exp_cands[:2] + prob_cands[:1])] or [truncate_clean(title, b_max)]
    lim_refs = [sec_ref(c, "limitation") for c in lim_cands[:3]] or [s1_ref]
    slides.append({
        "slide_id": f"S{len(slides)+1:02d}",
        "narrative_stage": "limitations_or_takeaway",
        "layout": "limitations_takeaway",
        "kicker": "05 / LIMITATIONS & TAKEAWAYS",
        "title": "Scope Boundaries, Limitations, and Core Takeaways",
        "left_title": "Limitations & Threats to Validity",
        "left_bullets": lim_bullets[:2],
        "right_title": "Key Contributions & Takeaways",
        "right_bullets": takeaway_bullets[:2],
        "pacing_sec": 70,
        "speaker_notes": {
            "transition": "To close responsibly, it is essential to put the paper's limitations side by side with its main contributions.",
            "oral_script": "Acknowledge the exact boundary conditions and assumptions noted by the authors on the left, then leave the audience with the two or three durable takeaways on the right.",
            "emphasis": "Transparently communicating limitations builds credibility during academic Q&A and prevents over-claiming.",
            "qa_backup": "Be ready to discuss how each limitation bounds generalization to new domains or larger scales.",
        },
        "source_refs": lim_refs,
    })

    # Enforce max_slides if explicitly constrained
    max_s = constraints.get("max_slides")
    if isinstance(max_s, int) and max_s >= 4 and len(slides) > max_s:
        slides = slides[: max_s - 1] + [slides[-1]]
        for i, sl in enumerate(slides, start=1):
            sl["slide_id"] = f"S{i:02d}"

    tpl_path = None
    if case_brief and case_brief.get("template_profile") and case_brief["template_profile"].get("valid_pptx"):
        tpl_path = case_brief["template_profile"]["path"]
    elif case_brief and case_brief.get("starting_deck_profile") and case_brief["starting_deck_profile"].get("valid_pptx"):
        tpl_path = case_brief["starting_deck_profile"]["path"]

    footer_default = truncate_clean(title, 55)
    if case_brief and case_brief.get("template_profile") and case_brief["template_profile"].get("footer_texts"):
        footer_default = case_brief["template_profile"]["footer_texts"][0]

    return {
        "schema_version": "1.0.0",
        "case_id": (case_brief or {}).get("case_id") or (paper_index or {}).get("case_id", "unknown_case"),
        "deck_title": title,
        "subtitle": f"Academic Presentation ({preset_key})",
        "authors": authors,
        "language": lang,
        "theme": theme_name,
        "talk_duration_min": constraints.get("duration_minutes") or round(preset.get("duration_sec", 720) / 60.0, 1),
        "footer_text": footer_default,
        "template_pptx": tpl_path,
        "slides": slides,
    }


# ---------------------------------------------------------------------------
# Slide Element Layout Planner (Normalized Geometric Primitives)
# ---------------------------------------------------------------------------

def build_slide_primitives(slide_spec, slide_idx, total_slides, theme, canvas_w_in, canvas_h_in, font_name, footer_text, work_dir):
    """Compile one slide spec into non-overlapping geometric primitives (boxes, tables, pictures, lines).

    All coordinates are in inches and scaled proportionally to canvas_w_in x canvas_h_in.
    Returns (elements, notes_text, evidence_entry, warnings).
    """
    sx = canvas_w_in / 13.333
    sy = canvas_h_in / 7.5
    warnings = []

    def X(v):
        return round(v * sx, 4)

    def Y(v):
        return round(v * sy, 4)

    def W(v):
        return round(v * sx, 4)

    def H(v):
        return round(v * sy, 4)

    layout = (slide_spec.get("layout") or "two_column_evidence").strip()
    title = (slide_spec.get("title") or f"Slide {slide_idx}").strip()
    kicker = (slide_spec.get("kicker") or "").strip()
    refs = slide_spec.get("source_refs") or []

    # Build compact footer locator string
    loc_parts = []
    for r in refs[:3]:
        bits = []
        if r.get("figure_id"):
            bits.append(str(r["figure_id"]))
        if r.get("table_id"):
            bits.append(str(r["table_id"]))
        if r.get("section_id") and not bits:
            bits.append(str(r["section_id"]))
        if r.get("page"):
            bits.append(f"p.{r['page']}")
        if bits:
            loc_parts.append(" ".join(bits))
    loc_str = "; ".join(dict.fromkeys(loc_parts)) if loc_parts else "Source: [NOT_REPORTED]"
    footer_line = f"{truncate_clean(footer_text, 52)}  |  {loc_str}"

    bg_color = theme["background"]
    elements = []

    # Title font sizing with safe guard >= 22pt
    title_len = len(title)
    title_pt = 22 if (title_len > 54 or (has_cjk(title) and title_len > 24)) else 24

    if layout == "title_slide":
        bg_color = theme["surface"]
        # Decorative left accent bar (strictly outside text box x range)
        elements.append({
            "kind": "rect",
            "name": "decor_cover_bar",
            "x": X(0.0), "y": Y(0.0), "w": W(0.38), "h": H(7.5),
            "fill": theme["primary"], "border": None, "paragraphs": [],
        })
        if kicker:
            elements.append({
                "kind": "textbox",
                "name": "cover_kicker",
                "x": X(0.85), "y": Y(0.62), "w": W(11.6), "h": H(0.40),
                "fill": None, "border": None,
                "paragraphs": [{"text": kicker.upper(), "size_pt": 13, "bold": True, "color": theme["secondary"], "font": font_name}],
            })
        cover_title_pt = 30 if len(title) > 72 else 34
        elements.append({
            "kind": "textbox",
            "name": "slide_title",
            "x": X(0.85), "y": Y(1.15), "w": W(11.6), "h": H(1.75),
            "fill": None, "border": None,
            "paragraphs": [{"text": title, "size_pt": cover_title_pt, "bold": True, "color": theme["primary"], "font": font_name}],
        })
        sub = (slide_spec.get("subtitle") or "").strip()
        if sub:
            elements.append({
                "kind": "textbox",
                "name": "cover_subtitle",
                "x": X(0.85), "y": Y(3.02), "w": W(11.6), "h": H(0.68),
                "fill": None, "border": None,
                "paragraphs": [{"text": sub, "size_pt": 17, "bold": False, "color": theme["text_secondary"], "font": font_name}],
            })
        meta_lines = slide_spec.get("meta_lines") or []
        if meta_lines:
            elements.append({
                "kind": "textbox",
                "name": "cover_meta",
                "x": X(0.85), "y": Y(3.85), "w": W(11.6), "h": H(1.05),
                "fill": None, "border": None,
                "paragraphs": [{"text": str(m), "size_pt": 14, "bold": False, "color": theme["text_primary"], "font": font_name} for m in meta_lines[:3]],
            })
        takeaway = (slide_spec.get("takeaway") or "").strip()
        if takeaway:
            elements.append({
                "kind": "card",
                "name": "cover_takeaway_card",
                "x": X(0.85), "y": Y(5.12), "w": W(11.6), "h": H(1.42),
                "fill": "#FFFFFF", "border": theme["primary"],
                "paragraphs": [
                    {"text": "CORE THESIS", "size_pt": 14, "bold": True, "color": theme["accent"], "font": font_name},
                    {"text": takeaway, "size_pt": 15, "bold": False, "color": theme["text_primary"], "font": font_name},
                ],
            })
    else:
        # Standard academic content slide header (non-overlapping bands with clean 2-line title clearance)
        if kicker:
            elements.append({
                "kind": "textbox",
                "name": "slide_kicker",
                "x": X(0.65), "y": Y(0.16), "w": W(10.5), "h": H(0.24),
                "fill": None, "border": None,
                "paragraphs": [{"text": kicker.upper(), "size_pt": 11, "bold": True, "color": theme["secondary"], "font": font_name}],
            })
        elements.append({
            "kind": "textbox",
            "name": "slide_title",
            "x": X(0.65), "y": Y(0.41), "w": W(12.03), "h": H(0.90),
            "fill": None, "border": None,
            "paragraphs": [{"text": title, "size_pt": title_pt, "bold": True, "color": theme["primary"], "font": font_name}],
        })
        elements.append({
            "kind": "rect",
            "name": "decor_header_rule",
            "x": X(0.65), "y": Y(1.36), "w": W(12.03), "h": H(0.035),
            "fill": theme["secondary"], "border": None, "paragraphs": [],
        })

        # Body content zone: y in [1.50, 6.66], x in [0.65, 12.68]
        if layout in ("motivation_gap", "two_column_evidence", "limitations_takeaway", "backup_qa"):
            left_title = slide_spec.get("left_title") or ("Limitations & Scope" if layout == "limitations_takeaway" else "Context & Evidence")
            right_title = slide_spec.get("right_title") or ("Key Contributions & Takeaways" if layout == "limitations_takeaway" else "Gap & Analysis")
            left_bullets = [str(b) for b in (slide_spec.get("left_bullets") or [])[:5]]
            right_bullets = [str(b) for b in (slide_spec.get("right_bullets") or [])[:5]]
            bottom_callout = (slide_spec.get("bottom_callout") or slide_spec.get("takeaway") or "").strip()

            card_h = 4.20 if bottom_callout else 5.14
            left_border = theme["accent_warning"] if layout == "limitations_takeaway" else theme["primary"]
            right_border = theme["accent_positive"] if layout == "limitations_takeaway" else theme["secondary"]
            left_hdr_color = theme["accent"] if layout == "limitations_takeaway" else theme["primary"]
            right_hdr_color = theme["accent_positive"] if layout == "limitations_takeaway" else theme["secondary"]

            l_paras = [{"text": left_title, "size_pt": 17, "bold": True, "color": left_hdr_color, "font": font_name}]
            for b in left_bullets:
                l_paras.append({"text": f"- {b}", "size_pt": 15, "bold": False, "color": theme["text_primary"], "font": font_name, "bullet": True})
            r_paras = [{"text": right_title, "size_pt": 17, "bold": True, "color": right_hdr_color, "font": font_name}]
            for b in right_bullets:
                r_paras.append({"text": f"- {b}", "size_pt": 15, "bold": False, "color": theme["text_primary"], "font": font_name, "bullet": True})

            elements.append({
                "kind": "card",
                "name": "content_left_card",
                "x": X(0.65), "y": Y(1.50), "w": W(5.85), "h": H(card_h),
                "fill": theme["surface"], "border": left_border,
                "paragraphs": l_paras,
            })
            elements.append({
                "kind": "card",
                "name": "content_right_card",
                "x": X(6.83), "y": Y(1.50), "w": W(5.85), "h": H(card_h),
                "fill": theme["surface_alt"], "border": right_border,
                "paragraphs": r_paras,
            })
            if bottom_callout:
                elements.append({
                    "kind": "card",
                    "name": "content_bottom_callout",
                    "x": X(0.65), "y": Y(5.88), "w": W(12.03), "h": H(0.76),
                    "fill": "#FFFFFF", "border": theme["accent"],
                    "paragraphs": [{"text": bottom_callout, "size_pt": 14, "bold": True, "color": theme["primary"], "font": font_name}],
                })

        elif layout == "method_pipeline":
            stages = slide_spec.get("stages") or []
            if not stages:
                stages = [{"step": "Stage 1", "heading": "Method Overview", "detail": "[NOT_REPORTED]"}]
            stages = stages[:4]
            n = len(stages)
            gap = 0.28
            total_w = 12.03
            card_w = (total_w - gap * (n - 1)) / float(n)
            eq_strip = (slide_spec.get("equation_strip") or slide_spec.get("takeaway") or "").strip()
            card_h = 3.98 if eq_strip else 5.06

            for idx, st in enumerate(stages):
                cx = 0.65 + idx * (card_w + gap)
                step_lbl = str(st.get("step") or f"Stage {idx + 1}")
                hdg = str(st.get("heading") or f"Step {idx + 1}")
                det = str(st.get("detail") or "")
                paras = [
                    {"text": step_lbl.upper(), "size_pt": 14, "bold": True, "color": theme["accent"], "font": font_name},
                    {"text": hdg, "size_pt": 16, "bold": True, "color": theme["primary"], "font": font_name},
                    {"text": det, "size_pt": 14, "bold": False, "color": theme["text_primary"], "font": font_name},
                ]
                for extra_b in (st.get("bullets") or [])[:2]:
                    paras.append({"text": f"- {extra_b}", "size_pt": 14, "bold": False, "color": theme["text_secondary"], "font": font_name, "bullet": True})
                elements.append({
                    "kind": "card",
                    "name": f"pipeline_stage_{idx + 1}",
                    "x": X(cx), "y": Y(1.52), "w": W(card_w), "h": H(card_h),
                    "fill": theme["surface"] if idx % 2 == 0 else theme["surface_alt"],
                    "border": theme["primary"] if idx == 0 else theme["secondary"],
                    "paragraphs": paras,
                })
            if eq_strip:
                elements.append({
                    "kind": "card",
                    "name": "pipeline_equation_strip",
                    "x": X(0.65), "y": Y(5.68), "w": W(12.03), "h": H(0.96),
                    "fill": "#FFFFFF", "border": theme["primary"],
                    "paragraphs": [{"text": eq_strip, "size_pt": 14, "bold": True, "color": theme["primary"], "font": font_name}],
                })

        elif layout == "results_table":
            headers = [str(h) for h in (slide_spec.get("headers") or ["Metric", "Value"])[:6]]
            rows = [[str(c) for c in r[: len(headers)]] for r in (slide_spec.get("rows") or [])[:7]]
            rows = [r + [""] * (len(headers) - len(r)) for r in rows]
            if not rows:
                rows = [["[NOT_REPORTED]"] + [""] * (len(headers) - 1)]
            takeaway = (slide_spec.get("takeaway") or "").strip()
            tbl_h = min(4.15, max(1.60, 0.56 * (len(rows) + 1)))
            elements.append({
                "kind": "table",
                "name": "results_data_table",
                "x": X(0.65), "y": Y(1.52), "w": W(12.03), "h": H(tbl_h),
                "headers": headers,
                "rows": rows,
                "font": font_name,
                "header_bg": theme["table_header_bg"],
                "header_fg": theme["table_header_fg"],
                "row_alt_bg": theme["table_row_alt"],
                "border": theme["border"],
                "text_color": theme["text_primary"],
            })
            if takeaway:
                ty = max(1.52 + tbl_h + 0.18, 5.76)
                th = min(0.88, 6.66 - ty)
                if th >= 0.55:
                    elements.append({
                        "kind": "card",
                        "name": "results_takeaway_bar",
                        "x": X(0.65), "y": Y(ty), "w": W(12.03), "h": H(th),
                        "fill": theme["surface"], "border": theme["accent_positive"],
                        "paragraphs": [{"text": takeaway, "size_pt": 14, "bold": True, "color": theme["primary"], "font": font_name}],
                    })

        elif layout == "figure_spotlight":
            vtype = slide_spec.get("visual_type") or "unclassified_visual"
            badge_lbl, badge_col = VISUAL_TYPE_BADGES.get(vtype, VISUAL_TYPE_BADGES["unclassified_visual"])
            # Explicit badge pill at top of left visual column
            elements.append({
                "kind": "card",
                "name": "visual_type_badge",
                "x": X(0.65), "y": Y(1.50), "w": W(6.85), "h": H(0.42),
                "fill": badge_col, "border": badge_col,
                "paragraphs": [{"text": f"VISUAL TYPE: {badge_lbl}", "size_pt": 12, "bold": True, "color": "#FFFFFF", "font": font_name}],
            })

            # Resolve visual image (either grounded chart generated via matplotlib, or extracted paper figure image)
            img_path = slide_spec.get("image_path")
            if slide_spec.get("chart") and not (img_path and os.path.isfile(img_path)):
                charts_dir = os.path.join(work_dir, "generated_charts")
                chart_png = os.path.join(charts_dir, f"chart_s{slide_idx:02d}.png")
                rendered_chart = render_grounded_chart(slide_spec["chart"], theme, chart_png)
                if rendered_chart and os.path.isfile(rendered_chart):
                    img_path = rendered_chart

            if img_path and os.path.isfile(img_path):
                iw, ih, _ = get_image_dimensions(img_path)
                px, py, pw, ph = fit_box_aspect(0.65, 2.02, 6.85, 4.14, iw, ih)
                elements.append({
                    "kind": "picture",
                    "name": f"slide_visual_s{slide_idx:02d}",
                    "x": X(px), "y": Y(py), "w": W(pw), "h": H(ph),
                    "image_path": os.path.abspath(img_path),
                })
            else:
                cap_fallback = slide_spec.get("visual_caption") or "[FIGURE_EXTRACTION_UNAVAILABLE]"
                elements.append({
                    "kind": "card",
                    "name": "visual_placeholder_card",
                    "x": X(0.65), "y": Y(2.02), "w": W(6.85), "h": H(4.14),
                    "fill": theme["surface"], "border": theme["border"],
                    "paragraphs": [
                        {"text": "[FIGURE_EXTRACTION_UNAVAILABLE]", "size_pt": 15, "bold": True, "color": theme["accent"], "font": font_name},
                        {"text": cap_fallback, "size_pt": 14, "bold": False, "color": theme["text_primary"], "font": font_name},
                    ],
                })

            vis_cap = (slide_spec.get("visual_caption") or "").strip()
            if vis_cap:
                elements.append({
                    "kind": "textbox",
                    "name": "visual_caption_box",
                    "x": X(0.65), "y": Y(6.24), "w": W(6.85), "h": H(0.44),
                    "fill": None, "border": None,
                    "paragraphs": [{"text": truncate_clean(vis_cap, 120), "size_pt": 11, "bold": False, "color": theme["text_secondary"], "font": font_name}],
                })

            right_bullets = [str(b) for b in (slide_spec.get("bullets") or [])[:5]]
            r_paras = [{"text": "Key Interpretation", "size_pt": 17, "bold": True, "color": theme["primary"], "font": font_name}]
            for b in right_bullets:
                r_paras.append({"text": f"- {b}", "size_pt": 15, "bold": False, "color": theme["text_primary"], "font": font_name, "bullet": True})
            elements.append({
                "kind": "card",
                "name": "visual_interpretation_card",
                "x": X(7.76), "y": Y(1.50), "w": W(4.92), "h": H(5.14),
                "fill": theme["surface"], "border": theme["secondary"],
                "paragraphs": r_paras,
            })

    # Footer citation bar + Slide number (strictly inside y in [6.88, 7.26], zero overlap with content <= 6.68)
    elements.append({
        "kind": "textbox",
        "name": "footer_citation",
        "x": X(0.65), "y": Y(6.88), "w": W(10.65), "h": H(0.36),
        "fill": None, "border": None,
        "paragraphs": [{"text": footer_line, "size_pt": 10, "bold": False, "color": theme["text_muted"], "font": font_name}],
    })
    elements.append({
        "kind": "textbox",
        "name": "footer_slide_num",
        "x": X(11.45), "y": Y(6.88), "w": W(1.23), "h": H(0.36),
        "fill": None, "border": None,
        "align": "r",
        "paragraphs": [{"text": f"{slide_idx} / {total_slides}", "size_pt": 11, "bold": True, "color": theme["primary"], "font": font_name}],
    })

    # Structured Speaker Notes (explicitly separated from slide bullets)
    sn = slide_spec.get("speaker_notes")
    if isinstance(sn, dict):
        notes_parts = []
        if sn.get("transition"):
            notes_parts.append(f"[Transition] {sn['transition']}")
        if sn.get("oral_script"):
            notes_parts.append(f"[Oral Script] {sn['oral_script']}")
        if sn.get("emphasis"):
            notes_parts.append(f"[Emphasis] {sn['emphasis']}")
        if sn.get("qa_backup"):
            notes_parts.append(f"[Q&A Backup] {sn['qa_backup']}")
        pacing = slide_spec.get("pacing_sec")
        if pacing:
            notes_parts.append(f"[Pacing Budget] ~{pacing}s")
        notes_text = "\n".join(notes_parts).strip()
    else:
        notes_text = str(sn or "").strip()
    if not notes_text:
        notes_text = f"[Oral Script] Present the core assertion for slide {slide_idx} ({title}) and connect directly to the cited paper evidence."
        warnings.append(f"Slide {slide_idx}: missing speaker_notes in spec; inserted minimal fallback note.")

    evidence_entry = {
        "slide_num": slide_idx,
        "slide_id": slide_spec.get("slide_id", f"S{slide_idx:02d}"),
        "narrative_stage": slide_spec.get("narrative_stage", "body"),
        "layout": layout,
        "assertion_title": title,
        "visual_type": slide_spec.get("visual_type"),
        "figure_id": slide_spec.get("figure_id"),
        "table_id": slide_spec.get("table_id"),
        "pacing_sec": slide_spec.get("pacing_sec", 60),
        "source_refs": refs,
    }
    return bg_color, elements, notes_text, evidence_entry, warnings


# ---------------------------------------------------------------------------
# Backend 1: Pure-Python Stdlib OOXML (.pptx ZIP+XML) Compiler
# ---------------------------------------------------------------------------

def _para_xml(p_spec, align="l"):
    text = str(p_spec.get("text", ""))
    sz = int(round(float(p_spec.get("size_pt", 14)) * 100))
    bold = "1" if p_spec.get("bold") else "0"
    color = hex_no_hash(p_spec.get("color"), "1A202C")
    font = xml_escape(str(p_spec.get("font", "DejaVu Sans")))
    spc_after = "8000" if sz >= 1600 else "5000"
    algn = align or "l"
    # Break multi-line strings cleanly into separate <a:p> blocks
    lines = text.splitlines() or [""]
    out = []
    for ln in lines:
        out.append(
            f'<a:p>'
            f'<a:pPr algn="{algn}"><a:spcAft><a:spcPts val="{spc_after}"/></a:spcAft><a:buNone/></a:pPr>'
            f'<a:r><a:rPr lang="en-US" sz="{sz}" b="{bold}" dirty="0">'
            f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:latin typeface="{font}"/><a:ea typeface="{font}"/><a:cs typeface="{font}"/>'
            f'</a:rPr><a:t>{xml_escape(ln)}</a:t></a:r>'
            f'<a:endParaRPr lang="en-US" sz="{sz}"/>'
            f'</a:p>'
        )
    return "".join(out)


def _shape_xml(sp_id, el):
    name = xml_escape(el.get("name", f"Shape_{sp_id}"))
    x = inch_to_emu(el["x"])
    y = inch_to_emu(el["y"])
    w = inch_to_emu(el["w"])
    h = inch_to_emu(el["h"])
    fill = el.get("fill")
    border = el.get("border")
    geom = "roundRect" if el["kind"] == "card" else "rect"
    fill_xml = f'<a:solidFill><a:srgbClr val="{hex_no_hash(fill)}"/></a:solidFill>' if fill else "<a:noFill/>"
    ln_xml = (
        f'<a:ln w="19050"><a:solidFill><a:srgbClr val="{hex_no_hash(border)}"/></a:solidFill></a:ln>'
        if border else "<a:ln><a:noFill/></a:ln>"
    )
    paras = el.get("paragraphs") or []
    align = el.get("align", "l")
    if paras:
        p_xml = "".join(_para_xml(p, align=align) for p in paras)
        pad = "110000" if el["kind"] == "card" else "36000"
        tx_xml = (
            f'<p:txBody>'
            f'<a:bodyPr wrap="square" lIns="{pad}" tIns="{pad}" rIns="{pad}" bIns="{pad}" anchor="t"/>'
            f'<a:lstStyle/>'
            f'{p_xml}'
            f'</p:txBody>'
        )
    else:
        tx_xml = '<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p><a:endParaRPr lang="en-US" sz="1200"/></a:p></p:txBody>'

    return (
        f'<p:sp>'
        f'<p:nvSpPr><p:cNvPr id="{sp_id}" name="{name}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr>'
        f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
        f'<a:prstGeom prst="{geom}"><a:avLst/></a:prstGeom>'
        f'{fill_xml}{ln_xml}'
        f'</p:spPr>'
        f'{tx_xml}'
        f'</p:sp>'
    )


def _table_xml(sp_id, el):
    name = xml_escape(el.get("name", f"Table_{sp_id}"))
    x = inch_to_emu(el["x"])
    y = inch_to_emu(el["y"])
    w = inch_to_emu(el["w"])
    h = inch_to_emu(el["h"])
    headers = el["headers"]
    rows = el["rows"]
    ncols = max(1, len(headers))
    nrows = len(rows) + 1
    col_w = w // ncols
    row_h = h // nrows
    font = xml_escape(el.get("font", "DejaVu Sans"))
    hdr_bg = hex_no_hash(el.get("header_bg"), "1B365D")
    hdr_fg = hex_no_hash(el.get("header_fg"), "FFFFFF")
    alt_bg = hex_no_hash(el.get("row_alt_bg"), "F7FAFC")
    brd = hex_no_hash(el.get("border"), "CBD5E0")
    txt_col = hex_no_hash(el.get("text_color"), "1A202C")

    grid_xml = "".join(f'<a:gridCol w="{col_w}"/>' for _ in range(ncols))

    def cell_xml(val, bg, fg, bold=False, sz=1400):
        b_attr = "1" if bold else "0"
        border_parts = "".join(
            f'<a:{side} w="12700" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:srgbClr val="{brd}"/></a:solidFill></a:{side}>'
            for side in ("lnL", "lnR", "lnT", "lnB")
        )
        return (
            f'<a:tc>'
            f'<a:txBody><a:bodyPr wrap="square" anchor="ctr"/><a:lstStyle/>'
            f'<a:p><a:pPr algn="l"/>'
            f'<a:r><a:rPr lang="en-US" sz="{sz}" b="{b_attr}" dirty="0">'
            f'<a:solidFill><a:srgbClr val="{fg}"/></a:solidFill>'
            f'<a:latin typeface="{font}"/><a:ea typeface="{font}"/>'
            f'</a:rPr><a:t>{xml_escape(str(val))}</a:t></a:r>'
            f'<a:endParaRPr lang="en-US" sz="{sz}"/></a:p></a:txBody>'
            f'<a:tcPr marL="72000" marR="72000" marT="45000" marB="45000" anchor="ctr">'
            f'{border_parts}'
            f'<a:solidFill><a:srgbClr val="{bg}"/></a:solidFill>'
            f'</a:tcPr>'
            f'</a:tc>'
        )

    tr_list = [f'<a:tr h="{row_h}">' + "".join(cell_xml(hv, hdr_bg, hdr_fg, bold=True, sz=1400) for hv in headers) + "</a:tr>"]
    for r_idx, row in enumerate(rows):
        bg = alt_bg if r_idx % 2 == 1 else "FFFFFF"
        tr_list.append(f'<a:tr h="{row_h}">' + "".join(cell_xml(cv, bg, txt_col, bold=(r_idx == len(rows) - 1 and "ours" in str(row[0]).lower()), sz=1400) for cv in row) + "</a:tr>")

    return (
        f'<p:graphicFrame>'
        f'<p:nvGraphicFramePr><p:cNvPr id="{sp_id}" name="{name}"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
        f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></p:xfrm>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid_xml}</a:tblGrid>{"".join(tr_list)}</a:tbl>'
        f'</a:graphicData></a:graphic>'
        f'</p:graphicFrame>'
    )


def _pic_xml(sp_id, el, rel_id):
    name = xml_escape(el.get("name", f"Picture_{sp_id}"))
    x = inch_to_emu(el["x"])
    y = inch_to_emu(el["y"])
    w = inch_to_emu(el["w"])
    h = inch_to_emu(el["h"])
    return (
        f'<p:pic>'
        f'<p:nvPicPr><p:cNvPr id="{sp_id}" name="{name}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rel_id}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        f'</p:pic>'
    )


def _notes_slide_xml(notes_text, slide_num):
    paras = []
    for ln in (notes_text or "").splitlines():
        paras.append(
            f'<a:p><a:r><a:rPr lang="en-US" sz="1200" dirty="0"/><a:t>{xml_escape(ln)}</a:t></a:r>'
            f'<a:endParaRPr lang="en-US" sz="1200"/></a:p>'
        )
    if not paras:
        paras = ['<a:p><a:endParaRPr lang="en-US" sz="1200"/></a:p>']
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree>'
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/>{"".join(paras)}</p:txBody></p:sp>'
        f'<p:sp><p:nvSpPr><p:cNvPr id="4" name="Slide Number Placeholder 3"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        f'<p:nvPr><p:ph type="sldNum" sz="quarter" idx="10"/></p:nvPr></p:nvSpPr><p:spPr/>'
        f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:fld id="{{11111111-1111-1111-1111-111111111111}}" type="slidenum"><a:t>{slide_num}</a:t></a:fld></a:p></p:txBody></p:sp>'
        '</p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
        '</p:notes>'
    )


def _theme_xml(theme, font_name):
    p = hex_no_hash(theme.get("primary"), "1B365D")
    s = hex_no_hash(theme.get("secondary"), "0072B2")
    a = hex_no_hash(theme.get("accent"), "D55E00")
    pos = hex_no_hash(theme.get("accent_positive"), "009E73")
    wrn = hex_no_hash(theme.get("accent_warning"), "E69F00")
    tx = hex_no_hash(theme.get("text_primary"), "1A202C")
    fn = xml_escape(font_name)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="AcademicTheme">'
        '<a:themeElements>'
        f'<a:clrScheme name="AcademicPalette">'
        f'<a:dk1><a:srgbClr val="{tx}"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        f'<a:dk2><a:srgbClr val="{p}"/></a:dk2><a:lt2><a:srgbClr val="F4F7FA"/></a:lt2>'
        f'<a:accent1><a:srgbClr val="{p}"/></a:accent1><a:accent2><a:srgbClr val="{s}"/></a:accent2>'
        f'<a:accent3><a:srgbClr val="{a}"/></a:accent3><a:accent4><a:srgbClr val="{pos}"/></a:accent4>'
        f'<a:accent5><a:srgbClr val="{wrn}"/></a:accent5><a:accent6><a:srgbClr val="56B4E9"/></a:accent6>'
        f'<a:hlink><a:srgbClr val="{s}"/></a:hlink><a:folHlink><a:srgbClr val="{p}"/></a:folHlink>'
        f'</a:clrScheme>'
        f'<a:fontScheme name="AcademicFonts">'
        f'<a:majorFont><a:latin typeface="{fn}"/><a:ea typeface="{fn}"/><a:cs typeface="{fn}"/></a:majorFont>'
        f'<a:minorFont><a:latin typeface="{fn}"/><a:ea typeface="{fn}"/><a:cs typeface="{fn}"/></a:minorFont>'
        f'</a:fontScheme>'
        '<a:fmtScheme name="AcademicFmt">'
        '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
        '</a:fmtScheme>'
        '</a:themeElements></a:theme>'
    )


def compile_pptx_stdlib(out_pptx, slides_compiled, canvas_w_in, canvas_h_in, theme, font_name, deck_title, authors, template_theme_xml=None):
    """Build a valid, PowerPoint/LibreOffice-openable editable .pptx using Python stdlib zipfile + XML."""
    cx = inch_to_emu(canvas_w_in)
    cy = inch_to_emu(canvas_h_in)
    n_slides = len(slides_compiled)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    media_entries = []  # (zip_name, abs_path)
    ext_used = set()
    media_counter = 0

    os.makedirs(os.path.dirname(os.path.abspath(out_pptx)), exist_ok=True)
    with zipfile.ZipFile(out_pptx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # Slides & Notes
        slide_id_tags = []
        pres_rels = [
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="notesMasters/notesMaster1.xml"/>',
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>',
            '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/presProps" Target="presProps.xml"/>',
            '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/viewProps" Target="viewProps.xml"/>',
            '<Relationship Id="rId6" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/tableStyles" Target="tableStyles.xml"/>',
        ]
        ct_overrides = [
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
            '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
            '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
            '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>',
            '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
            '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
            '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
            '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
            '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>',
        ]

        for idx, sc in enumerate(slides_compiled, start=1):
            rel_id = f"rId{idx + 10}"
            slide_id_tags.append(f'<p:sldId id="{255 + idx}" r:id="{rel_id}"/>')
            pres_rels.append(
                f'<Relationship Id="{rel_id}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>'
            )
            ct_overrides.append(
                f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
            ct_overrides.append(
                f'<Override PartName="/ppt/notesSlides/notesSlide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
            )

            s_rels = [
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>',
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{idx}.xml"/>',
            ]
            sp_xmls = []
            sp_id = 2
            img_r_idx = 3
            for el in sc["elements"]:
                sp_id += 1
                if el["kind"] in ("textbox", "card", "rect"):
                    sp_xmls.append(_shape_xml(sp_id, el))
                elif el["kind"] == "table":
                    sp_xmls.append(_table_xml(sp_id, el))
                elif el["kind"] == "picture":
                    media_counter += 1
                    _, _, ext = get_image_dimensions(el["image_path"])
                    ext_clean = "jpeg" if ext in ("jpg", "jpeg") else "png"
                    ext_used.add(ext_clean)
                    m_name = f"image{media_counter}.{ext_clean}"
                    media_entries.append((f"ppt/media/{m_name}", el["image_path"]))
                    r_img = f"rId{img_r_idx}"
                    img_r_idx += 1
                    s_rels.append(
                        f'<Relationship Id="{r_img}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{m_name}"/>'
                    )
                    sp_xmls.append(_pic_xml(sp_id, el, r_img))

            bg_hex = hex_no_hash(sc["bg_color"], "FFFFFF")
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                f'<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="{bg_hex}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
                '<p:spTree>'
                '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
                f'{"".join(sp_xmls)}'
                '</p:spTree></p:cSld>'
                '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
                '</p:sld>'
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml.encode("utf-8"))
            zf.writestr(
                f"ppt/slides/_rels/slide{idx}.xml.rels",
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    f'{"".join(s_rels)}</Relationships>'
                ).encode("utf-8"),
            )
            zf.writestr(f"ppt/notesSlides/notesSlide{idx}.xml", _notes_slide_xml(sc["notes_text"], idx).encode("utf-8"))
            zf.writestr(
                f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels",
                (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
                    f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{idx}.xml"/>'
                    '</Relationships>'
                ).encode("utf-8"),
            )

        for zip_name, abs_p in media_entries:
            zf.write(abs_p, zip_name)

        # Content Types
        default_types = [
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
        ]
        if "png" in ext_used:
            default_types.append('<Default Extension="png" ContentType="image/png"/>')
        if "jpeg" in ext_used:
            default_types.append('<Default Extension="jpeg" ContentType="image/jpeg"/>')
        zf.writestr(
            "[Content_Types].xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                f'{"".join(default_types)}{"".join(ct_overrides)}</Types>'
            ).encode("utf-8"),
        )

        # Root rels
        zf.writestr(
            "_rels/.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
        )

        # presentation.xml & rels
        zf.writestr(
            "ppt/presentation.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
                f'<p:sldIdLst>{"".join(slide_id_tags)}</p:sldIdLst>'
                f'<p:sldSz cx="{cx}" cy="{cy}"/>'
                '<p:notesSz cx="6858000" cy="9144000"/>'
                '</p:presentation>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                f'{"".join(pres_rels)}</Relationships>'
            ).encode("utf-8"),
        )

        # slideMaster1, slideLayout1, notesMaster1, theme1, props
        zf.writestr(
            "ppt/slideMasters/slideMaster1.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                '<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>'
                '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
                '</p:spTree></p:cSld>'
                '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
                '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
                '</p:sldMaster>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/slideLayouts/slideLayout1.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">'
                '<p:cSld name="Academic Blank"><p:spTree>'
                '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
                '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/notesMasters/notesMaster1.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:notesMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
                '</p:spTree></p:cSld>'
                '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
                '</p:notesMaster>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "ppt/notesMasters/_rels/notesMaster1.xml.rels",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
        )
        zf.writestr("ppt/theme/theme1.xml", template_theme_xml if template_theme_xml else _theme_xml(theme, font_name).encode("utf-8"))
        zf.writestr(
            "ppt/presProps.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:presentationPr xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'.encode("utf-8"),
        )
        zf.writestr(
            "ppt/viewProps.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:viewPr xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:normalViewPr/><p:slideViewPr/></p:viewPr>'.encode("utf-8"),
        )
        zf.writestr(
            "ppt/tableStyles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a:tblStyleLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" def="{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"/>'.encode("utf-8"),
        )
        zf.writestr(
            "docProps/core.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                f'<dc:title>{xml_escape(deck_title)}</dc:title>'
                f'<dc:creator>{xml_escape(authors)}</dc:creator>'
                f'<dcterms:created xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:created>'
                f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now_iso}</dcterms:modified>'
                '</cp:coreProperties>'
            ).encode("utf-8"),
        )
        zf.writestr(
            "docProps/app.xml",
            (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                '<Application>w4_ppt_from_paper Stdlib OOXML Compiler</Application>'
                f'<Slides>{n_slides}</Slides>'
                '</Properties>'
            ).encode("utf-8"),
        )


# ---------------------------------------------------------------------------
# Backend 2: python-pptx Compiler (Preserves Organizer Master / Layouts)
# ---------------------------------------------------------------------------

def compile_pptx_python_pptx(out_pptx, slides_compiled, canvas_w_in, canvas_h_in, template_pptx=None):
    """Build editable .pptx using python-pptx, preserving any organizer template slide master/layouts."""
    from pptx import Presentation  # type: ignore
    from pptx.dml.color import RGBColor  # type: ignore
    from pptx.enum.shapes import MSO_SHAPE  # type: ignore
    from pptx.enum.text import PP_ALIGN  # type: ignore
    from pptx.util import Inches, Pt  # type: ignore

    def rgb(hex_c, default="1A202C"):
        h = hex_no_hash(hex_c, default)
        return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    if template_pptx and os.path.isfile(template_pptx):
        prs = Presentation(template_pptx)
        # Clear any starter slides from template copy while preserving masters & layouts
        sldIdLst = prs.slides._sldIdLst
        for sldId in list(sldIdLst):
            rId = sldId.rId
            prs.part.drop_rel(rId)
            sldIdLst.remove(sldId)
    else:
        prs = Presentation()
        prs.slide_width = Inches(canvas_w_in)
        prs.slide_height = Inches(canvas_h_in)

    # Pick cleanest blank layout in master (avoids unused empty placeholder boxes!)
    blank_layout = None
    for ly in prs.slide_layouts:
        if "blank" in (ly.name or "").lower() or len(ly.placeholders) == 0:
            blank_layout = ly
            break
    if blank_layout is None:
        blank_layout = prs.slide_layouts[-1]

    for sc in slides_compiled:
        slide = prs.slides.add_slide(blank_layout)
        # Apply background only when not inheriting a textured/branded template slide master
        if not (template_pptx and os.path.isfile(template_pptx)):
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = rgb(sc["bg_color"], "FFFFFF")

        # Remove stray placeholder shapes on non-blank template fallback layouts
        for ph in list(slide.placeholders):
            sp = ph._element
            sp.getparent().remove(sp)

        for el in sc["elements"]:
            x, y, w, h = Inches(el["x"]), Inches(el["y"]), Inches(el["w"]), Inches(el["h"])
            if el["kind"] in ("textbox", "card", "rect"):
                if el["kind"] == "textbox" and not el.get("fill") and not el.get("border"):
                    shp = slide.shapes.add_textbox(x, y, w, h)
                else:
                    mso = MSO_SHAPE.ROUNDED_RECTANGLE if el["kind"] == "card" else MSO_SHAPE.RECTANGLE
                    shp = slide.shapes.add_shape(mso, x, y, w, h)
                    if el.get("fill"):
                        shp.fill.solid()
                        shp.fill.fore_color.rgb = rgb(el["fill"])
                    else:
                        shp.fill.background()
                    if el.get("border"):
                        shp.line.color.rgb = rgb(el["border"])
                        shp.line.width = Pt(1.5)
                    else:
                        shp.line.fill.background()
                shp.name = el.get("name", shp.name)
                tf = shp.text_frame
                tf.word_wrap = True
                pad = Inches(0.12 if el["kind"] == "card" else 0.04)
                tf.margin_left = pad
                tf.margin_right = pad
                tf.margin_top = pad
                tf.margin_bottom = pad
                paras = el.get("paragraphs") or []
                for p_idx, p_spec in enumerate(paras):
                    p = tf.paragraphs[0] if p_idx == 0 else tf.add_paragraph()
                    p.text = str(p_spec.get("text", ""))
                    if el.get("align") == "r":
                        p.alignment = PP_ALIGN.RIGHT
                    p.space_after = Pt(6 if p_spec.get("size_pt", 14) >= 16 else 4)
                    for run in p.runs:
                        run.font.size = Pt(float(p_spec.get("size_pt", 14)))
                        run.font.bold = bool(p_spec.get("bold", False))
                        run.font.name = str(p_spec.get("font", "DejaVu Sans"))
                        run.font.color.rgb = rgb(p_spec.get("color"), "1A202C")
            elif el["kind"] == "table":
                headers = el["headers"]
                rows = el["rows"]
                tbl_shape = slide.shapes.add_table(len(rows) + 1, len(headers), x, y, w, h)
                tbl_shape.name = el.get("name", "results_data_table")
                tbl = tbl_shape.table
                for c_idx, hv in enumerate(headers):
                    cell = tbl.cell(0, c_idx)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = rgb(el.get("header_bg"), "1B365D")
                    p = cell.text_frame.paragraphs[0]
                    p.text = str(hv)
                    for run in p.runs:
                        run.font.size = Pt(14)
                        run.font.bold = True
                        run.font.name = str(el.get("font", "DejaVu Sans"))
                        run.font.color.rgb = rgb(el.get("header_fg"), "FFFFFF")
                for r_idx, row in enumerate(rows):
                    bg = el.get("row_alt_bg", "#F7FAFC") if r_idx % 2 == 1 else "#FFFFFF"
                    for c_idx, cv in enumerate(row):
                        cell = tbl.cell(r_idx + 1, c_idx)
                        cell.fill.solid()
                        cell.fill.fore_color.rgb = rgb(bg, "FFFFFF")
                        p = cell.text_frame.paragraphs[0]
                        p.text = str(cv)
                        for run in p.runs:
                            run.font.size = Pt(14)
                            run.font.name = str(el.get("font", "DejaVu Sans"))
                            run.font.color.rgb = rgb(el.get("text_color"), "1A202C")
            elif el["kind"] == "picture":
                pic = slide.shapes.add_picture(el["image_path"], x, y, width=w, height=h)
                pic.name = el.get("name", pic.name)

        # Speaker notes
        notes_slide = slide.notes_slide
        notes_slide.notes_text_frame.text = sc["notes_text"]

    os.makedirs(os.path.dirname(os.path.abspath(out_pptx)), exist_ok=True)
    prs.save(out_pptx)


# ---------------------------------------------------------------------------
# Visual Preview Renderer (LibreOffice+pdftoppm/pymupdf -> Matplotlib OOXML Fallback)
# ---------------------------------------------------------------------------

def render_previews_libreoffice(pptx_path, out_pdf, preview_dir):
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None
    os.makedirs(os.path.dirname(os.path.abspath(out_pdf)), exist_ok=True)
    os.makedirs(preview_dir, exist_ok=True)
    tmp_out_dir = os.path.dirname(os.path.abspath(out_pdf))
    try:
        proc = subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp_out_dir, pptx_path],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode != 0:
            return None
        gen_pdf = os.path.join(tmp_out_dir, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
        if os.path.isfile(gen_pdf) and os.path.abspath(gen_pdf) != os.path.abspath(out_pdf):
            shutil.move(gen_pdf, out_pdf)
        if not os.path.isfile(out_pdf):
            return None

        png_paths = []
        pdftoppm = shutil.which("pdftoppm")
        if pdftoppm:
            prefix = os.path.join(preview_dir, "_page")
            p2 = subprocess.run([pdftoppm, "-png", "-r", "150", out_pdf, prefix], capture_output=True, timeout=60)
            if p2.returncode == 0:
                raw_pngs = sorted(
                    f for f in os.listdir(preview_dir) if f.startswith("_page-") and f.endswith(".png")
                )
                for idx, fn in enumerate(raw_pngs, start=1):
                    dst = os.path.join(preview_dir, f"slide_{idx:02d}.png")
                    shutil.move(os.path.join(preview_dir, fn), dst)
                    png_paths.append(os.path.abspath(dst))
                if png_paths:
                    return {"backend": "libreoffice_pdftoppm", "pdf_path": os.path.abspath(out_pdf), "png_paths": png_paths}

        # Fallback PDF->PNG via pymupdf
        try:
            import pymupdf as fitz_mod  # type: ignore
        except ImportError:
            try:
                import fitz as fitz_mod  # type: ignore
            except ImportError:
                fitz_mod = None
        if fitz_mod is not None:
            doc = fitz_mod.open(out_pdf)
            for idx, page in enumerate(doc, start=1):
                pix = page.get_pixmap(dpi=150)
                dst = os.path.join(preview_dir, f"slide_{idx:02d}.png")
                pix.save(dst)
                png_paths.append(os.path.abspath(dst))
            doc.close()
            if png_paths:
                return {"backend": "libreoffice_pymupdf", "pdf_path": os.path.abspath(out_pdf), "png_paths": png_paths}
    except Exception:
        return None
    return None


def render_previews_from_ooxml_matplotlib(pptx_path, out_pdf, preview_dir):
    """Render real vector PDF and 1280x720 PNG slide previews directly by parsing the compiled .pptx OOXML."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patches as patches
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    os.makedirs(os.path.dirname(os.path.abspath(out_pdf)), exist_ok=True)
    os.makedirs(preview_dir, exist_ok=True)
    png_paths = []

    with zipfile.ZipFile(pptx_path, "r") as zf:
        names = set(zf.namelist())
        pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
        sld_sz = pres_root.find("p:sldSz", XML_NS)
        cx_emu = int(sld_sz.attrib.get("cx", "12192000")) if sld_sz is not None else 12192000
        cy_emu = int(sld_sz.attrib.get("cy", "6858000")) if sld_sz is not None else 6858000
        w_in = cx_emu / float(EMU_PER_INCH)
        h_in = cy_emu / float(EMU_PER_INCH)

        slide_files = sorted(
            (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
            key=lambda s: int(re.search(r"(\d+)", os.path.basename(s)).group(1)),
        )

        with PdfPages(out_pdf) as pdf_pages:
            for s_idx, sf in enumerate(slide_files, start=1):
                s_root = ET.fromstring(zf.read(sf))
                # Read slide relationships for embedded images
                rel_map = {}
                rels_part = f"ppt/slides/_rels/{os.path.basename(sf)}.rels"
                if rels_part in names:
                    r_root = ET.fromstring(zf.read(rels_part))
                    for rel in r_root:
                        rid = rel.attrib.get("Id")
                        tgt = rel.attrib.get("Target", "")
                        if rid and tgt:
                            rel_map[rid] = os.path.normpath(os.path.join("ppt/slides", tgt)).replace("\\", "/")

                bg_hex = "#FFFFFF"
                bg_clr = s_root.find(".//p:bg//a:srgbClr", XML_NS)
                if bg_clr is not None and bg_clr.attrib.get("val"):
                    bg_hex = "#" + bg_clr.attrib["val"]

                fig = plt.figure(figsize=(w_in, h_in), dpi=96)
                ax = fig.add_axes([0, 0, 1, 1])
                ax.set_xlim(0, w_in)
                ax.set_ylim(h_in, 0)  # Top-down slide coordinate system
                ax.axis("off")
                fig.patch.set_facecolor(bg_hex)
                ax.set_facecolor(bg_hex)

                sp_tree = s_root.find(".//p:spTree", XML_NS)
                if sp_tree is not None:
                    for node in list(sp_tree):
                        tag = node.tag.split("}")[-1]
                        if tag == "sp":
                            xfrm = node.find(".//p:spPr/a:xfrm", XML_NS)
                            if xfrm is None:
                                continue
                            off = xfrm.find("a:off", XML_NS)
                            ext = xfrm.find("a:ext", XML_NS)
                            if off is None or ext is None:
                                continue
                            x = int(off.attrib.get("x", "0")) / float(EMU_PER_INCH)
                            y = int(off.attrib.get("y", "0")) / float(EMU_PER_INCH)
                            w = int(ext.attrib.get("cx", "0")) / float(EMU_PER_INCH)
                            h = int(ext.attrib.get("cy", "0")) / float(EMU_PER_INCH)

                            sp_pr = node.find("p:spPr", XML_NS)
                            fill_el = sp_pr.find("a:solidFill/a:srgbClr", XML_NS) if sp_pr is not None else None
                            ln_el = sp_pr.find("a:ln/a:solidFill/a:srgbClr", XML_NS) if sp_pr is not None else None
                            fc = ("#" + fill_el.attrib["val"]) if fill_el is not None else "none"
                            ec = ("#" + ln_el.attrib["val"]) if ln_el is not None else "none"
                            if fc != "none" or ec != "none":
                                prst = sp_pr.find("a:prstGeom", XML_NS)
                                is_round = prst is not None and prst.attrib.get("prst") == "roundRect"
                                if is_round:
                                    patch = patches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08", facecolor=fc, edgecolor=ec, linewidth=1.2)
                                else:
                                    patch = patches.Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec, linewidth=1.0)
                                ax.add_patch(patch)

                            # Render text paragraphs
                            tx = node.find("p:txBody", XML_NS)
                            if tx is not None:
                                cur_y = y + (0.12 if fc != "none" else 0.03)
                                pad_x = 0.14 if fc != "none" else 0.04
                                for p_el in tx.findall("a:p", XML_NS):
                                    txt = "".join(t.text or "" for t in p_el.findall(".//a:t", XML_NS)).strip()
                                    if not txt:
                                        continue
                                    rpr = p_el.find(".//a:rPr", XML_NS)
                                    sz_pt = (int(rpr.attrib.get("sz", "1400")) / 100.0) if (rpr is not None and "sz" in rpr.attrib) else 14.0
                                    bold = (rpr is not None and rpr.attrib.get("b") == "1")
                                    clr_el = rpr.find("a:solidFill/a:srgbClr", XML_NS) if rpr is not None else None
                                    fg = ("#" + clr_el.attrib["val"]) if clr_el is not None else "#1A202C"
                                    ppr = p_el.find("a:pPr", XML_NS)
                                    algn = ppr.attrib.get("algn", "l") if ppr is not None else "l"

                                    # Approximate char wrap width based on box width, font size, and bold weight
                                    char_factor = 0.61 if bold else 0.53
                                    chars_per_line = max(14, int((w - 2 * pad_x) * 72.0 / max(8.0, sz_pt * char_factor)))
                                    wrapped = textwrap.wrap(txt, width=chars_per_line) or [txt]
                                    line_h = (sz_pt / 72.0) * 1.32
                                    for wl in wrapped:
                                        if cur_y > y + h - 0.04:
                                            break
                                        tx_x = (x + w - pad_x) if algn == "r" else (x + pad_x)
                                        ha = "right" if algn == "r" else "left"
                                        ax.text(tx_x, cur_y, wl, fontsize=sz_pt * 0.88, fontweight=("bold" if bold else "normal"), color=fg, va="top", ha=ha, family="DejaVu Sans")
                                        cur_y += line_h
                                    cur_y += 0.08

                        elif tag == "graphicFrame":
                            xfrm = node.find("p:xfrm", XML_NS)
                            tbl = node.find(".//a:tbl", XML_NS)
                            if xfrm is None or tbl is None:
                                continue
                            off = xfrm.find("a:off", XML_NS)
                            ext = xfrm.find("a:ext", XML_NS)
                            x = int(off.attrib.get("x", "0")) / float(EMU_PER_INCH)
                            y = int(off.attrib.get("y", "0")) / float(EMU_PER_INCH)
                            w = int(ext.attrib.get("cx", "0")) / float(EMU_PER_INCH)
                            h = int(ext.attrib.get("cy", "0")) / float(EMU_PER_INCH)
                            trs = tbl.findall("a:tr", XML_NS)
                            nrows = max(1, len(trs))
                            rh = h / float(nrows)
                            for r_i, tr in enumerate(trs):
                                tcs = tr.findall("a:tc", XML_NS)
                                ncols = max(1, len(tcs))
                                cw = w / float(ncols)
                                for c_i, tc in enumerate(tcs):
                                    cx0 = x + c_i * cw
                                    cy0 = y + r_i * rh
                                    bg_c = tc.find("a:tcPr/a:solidFill/a:srgbClr", XML_NS)
                                    fc = ("#" + bg_c.attrib["val"]) if bg_c is not None else "#FFFFFF"
                                    ax.add_patch(patches.Rectangle((cx0, cy0), cw, rh, facecolor=fc, edgecolor="#CBD5E0", linewidth=0.8))
                                    val = "".join(t.text or "" for t in tc.findall(".//a:t", XML_NS)).strip()
                                    rpr = tc.find(".//a:rPr", XML_NS)
                                    fg_el = rpr.find("a:solidFill/a:srgbClr", XML_NS) if rpr is not None else None
                                    fg = ("#" + fg_el.attrib["val"]) if fg_el is not None else "#1A202C"
                                    bold = (rpr is not None and rpr.attrib.get("b") == "1")
                                    ax.text(cx0 + 0.08, cy0 + rh / 2.0, truncate_clean(val, 28), fontsize=10.5, fontweight=("bold" if bold else "normal"), color=fg, va="center", ha="left", family="DejaVu Sans")

                        elif tag == "pic":
                            xfrm = node.find(".//p:spPr/a:xfrm", XML_NS)
                            blip = node.find(".//a:blip", XML_NS)
                            if xfrm is None or blip is None:
                                continue
                            rid = blip.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                            media_part = rel_map.get(rid)
                            if not media_part or media_part not in names:
                                continue
                            off = xfrm.find("a:off", XML_NS)
                            ext = xfrm.find("a:ext", XML_NS)
                            x = int(off.attrib.get("x", "0")) / float(EMU_PER_INCH)
                            y = int(off.attrib.get("y", "0")) / float(EMU_PER_INCH)
                            w = int(ext.attrib.get("cx", "0")) / float(EMU_PER_INCH)
                            h = int(ext.attrib.get("cy", "0")) / float(EMU_PER_INCH)
                            try:
                                img_bytes = zf.read(media_part)
                                import matplotlib.image as mpimg
                                arr = mpimg.imread(io.BytesIO(img_bytes))
                                # Note y-axis is inverted (h_in -> 0), so extent=[left, right, bottom, top]
                                ax.imshow(arr, extent=[x, x + w, y + h, y], aspect="auto", zorder=3)
                            except Exception:
                                ax.add_patch(patches.Rectangle((x, y), w, h, facecolor="#EDF2F7", edgecolor="#A0AEC0"))

                png_dst = os.path.join(preview_dir, f"slide_{s_idx:02d}.png")
                fig.savefig(png_dst, dpi=96)
                pdf_pages.savefig(fig)
                plt.close(fig)
                png_paths.append(os.path.abspath(png_dst))

    return {
        "backend": "matplotlib_ooxml_fallback",
        "pdf_path": os.path.abspath(out_pdf),
        "png_paths": png_paths,
    }


def write_speaker_notes_md(out_notes_path, deck_spec, slides_compiled):
    lines = [
        f"# Speaker Notes & Talk Script — {deck_spec.get('deck_title', 'Academic Presentation')}",
        "",
        f"- **Case ID**: `{deck_spec.get('case_id', 'unknown_case')}`",
        f"- **Target Duration**: {deck_spec.get('talk_duration_min', 12)} minutes ({len(slides_compiled)} slides)",
        f"- **Authors**: {deck_spec.get('authors', '[NOT_REPORTED]')}",
        "",
        "---",
        "",
    ]
    total_sec = 0
    for idx, sc in enumerate(slides_compiled, start=1):
        ev = sc["evidence_entry"]
        psec = int(ev.get("pacing_sec") or 60)
        total_sec += psec
        lines.append(f"## Slide {idx:02d} ({ev['slide_id']}) — {ev['assertion_title']}")
        lines.append(f"- **Stage**: `{ev['narrative_stage']}` | **Layout**: `{ev['layout']}` | **Pacing**: ~{psec}s")
        refs_fmt = []
        for r in ev.get("source_refs") or []:
            loc = ", ".join(str(v) for v in (r.get("section_id"), r.get("figure_id"), r.get("table_id"), f"p.{r['page']}" if r.get("page") else None) if v)
            refs_fmt.append(loc)
        lines.append(f"- **Evidence Anchors**: {'; '.join(refs_fmt) if refs_fmt else '[NOT_REPORTED]'}")
        lines.append("")
        for nln in sc["notes_text"].splitlines():
            lines.append(f"> {nln}")
        lines.append("")
    lines.append(f"**Total Estimated Speaking Time**: {total_sec}s (~{round(total_sec / 60.0, 1)} min)")
    os.makedirs(os.path.dirname(os.path.abspath(out_notes_path)), exist_ok=True)
    with open(out_notes_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def write_harbor_result_json(result_path, status_label, case_brief, paper_index, deck_spec, deliverables, evidence_map, render_manifest, verify_report=None):
    """Write or upgrade /app/output/result.json honoring verbatim case_id and all output_contract keys."""
    case_id = (case_brief or {}).get("case_id") or deck_spec.get("case_id", "unknown_case")
    contract_keys = ((case_brief or {}).get("constraints") or {}).get("output_contract_keys") or []
    sources = []
    for sf in ((paper_index or {}).get("paper_meta") or {}).get("source_files", []):
        sources.append({"path": sf.get("rel_path"), "sha256": sf.get("sha256"), "type": sf.get("type"), "page_count": sf.get("page_count")})
    if (case_brief or {}).get("template_profile"):
        tp = case_brief["template_profile"]
        sources.append({"path": tp.get("filename"), "sha256": tp.get("sha256"), "type": f"pptx_{tp.get('role', 'template')}"})

    uncertainty = []
    for ec in (case_brief or {}).get("edge_cases", []):
        uncertainty.append({"code": ec.get("code"), "detail": ec.get("detail")})
    if render_manifest.get("render_backend") != "libreoffice_pdftoppm" and render_manifest.get("render_backend") != "libreoffice_pymupdf":
        uncertainty.append({
            "code": "PREVIEW_RENDER_FALLBACK",
            "detail": f"LibreOffice/soffice unavailable; rendered PDF/PNG previews via {render_manifest.get('render_backend')}.",
        })
    if verify_report:
        for w in verify_report.get("warnings", []):
            uncertainty.append({"code": w.get("code", "VERIFY_WARNING"), "detail": w.get("message", str(w))})

    change_records = [
        {"stage": "intake", "action": "Extracted paper sections, tables, figures, metrics, limitations, and template/font profile."},
        {"stage": "compile", "action": f"Compiled {len(evidence_map['slides'])} editable slides via {render_manifest['pptx_backend']} and rendered previews via {render_manifest['render_backend']}."},
    ]
    if verify_report:
        change_records.append({
            "stage": "verify",
            "action": f"Executed dual visual+grounding verification: passed={verify_report.get('passed')}, errors={len(verify_report.get('errors', []))}, warnings={len(verify_report.get('warnings', []))}.",
        })

    payload = {
        "case_id": case_id,
        "status": status_label,
        "presentation_pptx": deliverables["pptx_path"],
        "presentation_pdf": deliverables["pdf_path"],
        "slide_previews": deliverables["png_paths"],
        "slide_evidence_map_path": deliverables["evidence_map_path"],
        "speaker_notes_path": deliverables["notes_path"],
        "render_manifest_path": deliverables["manifest_path"],
        "deck_summary": {
            "title": deck_spec.get("deck_title"),
            "slide_count": len(evidence_map["slides"]),
            "language": deck_spec.get("language"),
            "talk_duration_min": deck_spec.get("talk_duration_min"),
            "theme": deck_spec.get("theme"),
            "template_used": render_manifest.get("template_used"),
            "slides": [
                {
                    "slide_num": s["slide_num"],
                    "slide_id": s["slide_id"],
                    "narrative_stage": s["narrative_stage"],
                    "layout": s["layout"],
                    "assertion_title": s["assertion_title"],
                    "source_ref_count": len(s.get("source_refs") or []),
                }
                for s in evidence_map["slides"]
            ],
        },
        "slide_evidence_map": evidence_map["slides"],
        "render_record": render_manifest,
        "verification_summary": (verify_report.get("summary") if verify_report else {"status": "pending_stage3_verification"}),
        "sources": sources,
        "uncertainty": uncertainty,
        "change_records": change_records,
    }

    # Ensure EVERY dynamic output_contract key from /input/case.json is present cleanly
    alias_map = {
        "pptx_path": deliverables["pptx_path"],
        "presentation_path": deliverables["pptx_path"],
        "slides_pptx": deliverables["pptx_path"],
        "editable_pptx": deliverables["pptx_path"],
        "pdf_path": deliverables["pdf_path"],
        "preview_images": deliverables["png_paths"],
        "rendered_previews": deliverables["png_paths"],
        "evidence_map": evidence_map["slides"],
        "provenance_map": evidence_map["slides"],
        "speaker_notes": deliverables["notes_path"],
        "slide_outline": payload["deck_summary"]["slides"],
        "deck_outline": payload["deck_summary"]["slides"],
        "render_report": render_manifest,
        "template_record": render_manifest.get("template_record"),
        "font_record": render_manifest.get("font_audit"),
    }
    for k in contract_keys:
        if k not in payload:
            payload[k] = alias_map.get(k, payload["deck_summary"])

    save_json(result_path, payload)
    return payload


def main():
    ap = argparse.ArgumentParser(description="Script 2: Academic Paper-to-PPTX Compiler & Preview Renderer.")
    ap.add_argument("--index", required=True, help="Path to paper_deck_index.json from Script 1.")
    ap.add_argument("--case-brief", default=None, help="Path to case_brief.json from Script 1.")
    ap.add_argument("--scaffold", default=None, help="Generate a starter deck_spec.json at this path and exit.")
    ap.add_argument("--preset", default=None, choices=["5min", "12min", "20min"], help="Override talk duration preset for --scaffold.")
    ap.add_argument("--theme", default=None, help="Theme name from academic_deck_themes.json.")
    ap.add_argument("--spec", default=None, help="Path to declarative deck_spec.json to compile.")
    ap.add_argument("--template", default=None, help="Optional .pptx template path (auto-detected from case_brief if omitted).")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for generated charts.")
    ap.add_argument("--out-pptx", default="/app/output/presentation.pptx", help="Output editable .pptx path.")
    ap.add_argument("--out-pdf", default="/app/output/presentation.pdf", help="Output rendered .pdf path.")
    ap.add_argument("--preview-dir", default="/app/output/slide_previews", help="Output directory for slide_NN.png previews.")
    ap.add_argument("--out-evidence-map", default="/app/output/slide_evidence_map.json", help="Output slide-to-paper provenance map JSON.")
    ap.add_argument("--out-notes", default="/app/output/speaker_notes.md", help="Output speaker notes Markdown.")
    ap.add_argument("--out-manifest", default="/app/output/render_manifest.json", help="Output render & version manifest JSON.")
    ap.add_argument("--stdlib-ooxml", action="store_true", help="Force pure-Python stdlib OOXML builder even if python-pptx is installed.")
    ap.add_argument("--init-checkpoint", default=None, help="Write early Stage-2 partial_checkpoint result.json at this path.")
    ap.add_argument("--finalize-result", default=None, help="Write finalized result.json at this path.")
    ap.add_argument("--verify-report", default=None, help="Optional verify_report.json to embed in finalized result.json.")
    args = ap.parse_args()

    paper_index = load_json(args.index)
    if not paper_index:
        print(f"[ERROR] Could not read paper index: {args.index}", file=sys.stderr)
        sys.exit(2)
    case_brief = load_json(args.case_brief) if args.case_brief else {}

    # Scaffold mode
    if args.scaffold:
        spec = build_scaffold_deck_spec(paper_index, case_brief, preset_override=args.preset, theme_override=args.theme)
        save_json(args.scaffold, spec)
        print(f"[SCAFFOLD OK] slides={len(spec['slides'])} theme={spec['theme']} -> {args.scaffold}")
        return

    if not args.spec or not os.path.isfile(args.spec):
        print("[ERROR] Must provide --spec <deck_spec.json> (or use --scaffold to create one).", file=sys.stderr)
        sys.exit(2)

    deck_spec = load_json(args.spec)
    themes_res = load_themes_resource()
    theme_key = args.theme or deck_spec.get("theme") or "academic_navy"
    theme = dict(themes_res.get("themes", {}).get(theme_key, themes_res.get("themes", {}).get("academic_navy", {})))

    # Resolve optional template .pptx & canvas dimensions
    template_pptx = args.template or deck_spec.get("template_pptx")
    if not template_pptx and case_brief:
        tp = case_brief.get("template_profile") or case_brief.get("starting_deck_profile")
        if tp and tp.get("valid_pptx") and os.path.isfile(tp.get("path", "")):
            template_pptx = tp["path"]

    canvas_w_in, canvas_h_in = 13.333, 7.5
    template_theme_xml = None
    template_record = {"used": False, "path": None, "canvas_in": [canvas_w_in, canvas_h_in], "theme_inherited": False}

    if template_pptx and os.path.isfile(template_pptx):
        try:
            with zipfile.ZipFile(template_pptx, "r") as zf:
                names = set(zf.namelist())
                if "ppt/presentation.xml" in names:
                    p_root = ET.fromstring(zf.read("ppt/presentation.xml"))
                    ssz = p_root.find("p:sldSz", XML_NS)
                    if ssz is not None:
                        canvas_w_in = round(int(ssz.attrib.get("cx", "12192000")) / float(EMU_PER_INCH), 3)
                        canvas_h_in = round(int(ssz.attrib.get("cy", "6858000")) / float(EMU_PER_INCH), 3)
                t_files = sorted(n for n in names if n.startswith("ppt/theme/theme") and n.endswith(".xml"))
                if t_files:
                    template_theme_xml = zf.read(t_files[0])
                    t_root = ET.fromstring(template_theme_xml)
                    # Inherit primary/secondary accent colors when valid
                    a1 = t_root.find(".//a:clrScheme/a:accent1/a:srgbClr", XML_NS)
                    a2 = t_root.find(".//a:clrScheme/a:accent2/a:srgbClr", XML_NS)
                    if a1 is not None and a1.attrib.get("val"):
                        theme["primary"] = "#" + a1.attrib["val"].upper()
                        theme["table_header_bg"] = theme["primary"]
                    if a2 is not None and a2.attrib.get("val"):
                        theme["secondary"] = "#" + a2.attrib["val"].upper()
                    template_record["theme_inherited"] = True
            template_record["used"] = True
            template_record["path"] = os.path.abspath(template_pptx)
            template_record["canvas_in"] = [canvas_w_in, canvas_h_in]
        except Exception as exc:
            template_record["warning"] = f"Could not inspect template {template_pptx}: {exc}"

    lang = deck_spec.get("language") or ((case_brief or {}).get("constraints") or {}).get("language") or "en"
    font_audit = (case_brief or {}).get("font_audit") or {}
    font_name = pick_font_family(theme, font_audit, prefer_cjk=(lang == "zh"))
    footer_text = deck_spec.get("footer_text") or deck_spec.get("deck_title") or "Academic Presentation"

    slides_list = deck_spec.get("slides") or []
    if not slides_list:
        print("[ERROR] deck_spec.json contains 0 slides.", file=sys.stderr)
        sys.exit(2)

    os.makedirs(args.work_dir, exist_ok=True)
    slides_compiled = []
    compiler_warnings = []
    for idx, sl in enumerate(slides_list, start=1):
        bg_c, els, notes_txt, ev_entry, w_list = build_slide_primitives(
            sl, idx, len(slides_list), theme, canvas_w_in, canvas_h_in, font_name, footer_text, args.work_dir
        )
        slides_compiled.append({"bg_color": bg_c, "elements": els, "notes_text": notes_txt, "evidence_entry": ev_entry})
        compiler_warnings.extend(w_list)

    # Choose PPTX compilation backend
    pptx_backend = "stdlib_ooxml"
    use_python_pptx = False
    if not args.stdlib_ooxml:
        try:
            import pptx  # noqa: F401
            use_python_pptx = True
        except ImportError:
            use_python_pptx = False

    if use_python_pptx:
        compile_pptx_python_pptx(args.out_pptx, slides_compiled, canvas_w_in, canvas_h_in, template_pptx=template_pptx)
        pptx_backend = "python-pptx"
    else:
        compile_pptx_stdlib(
            args.out_pptx,
            slides_compiled,
            canvas_w_in,
            canvas_h_in,
            theme,
            font_name,
            deck_spec.get("deck_title", "Academic Presentation"),
            deck_spec.get("authors", "[NOT_REPORTED]"),
            template_theme_xml=template_theme_xml,
        )
        pptx_backend = "stdlib_ooxml"

    # Render PDF & PNG slide previews
    render_res = render_previews_libreoffice(args.out_pptx, args.out_pdf, args.preview_dir)
    if not render_res:
        render_res = render_previews_from_ooxml_matplotlib(args.out_pptx, args.out_pdf, args.preview_dir)

    # Write slide_evidence_map.json
    evidence_map = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_id": deck_spec.get("case_id", (case_brief or {}).get("case_id", "unknown_case")),
        "deck_title": deck_spec.get("deck_title"),
        "pptx_path": os.path.abspath(args.out_pptx),
        "slides": [sc["evidence_entry"] for sc in slides_compiled],
    }
    save_json(args.out_evidence_map, evidence_map)

    # Write speaker_notes.md
    write_speaker_notes_md(args.out_notes, deck_spec, slides_compiled)

    # Write render_manifest.json
    render_manifest = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "pptx_backend": pptx_backend,
        "render_backend": render_res["backend"],
        "template_used": template_record["path"],
        "template_record": template_record,
        "theme_key": theme_key,
        "font_used": font_name,
        "font_audit": font_audit,
        "canvas_in": [canvas_w_in, canvas_h_in],
        "slide_count": len(slides_compiled),
        "outputs": {
            "pptx": {"path": os.path.abspath(args.out_pptx), "bytes": os.path.getsize(args.out_pptx), "sha256": sha256_file(args.out_pptx)},
            "pdf": {"path": render_res["pdf_path"], "bytes": os.path.getsize(render_res["pdf_path"]), "sha256": sha256_file(render_res["pdf_path"])},
            "png_previews": [{"path": p, "bytes": os.path.getsize(p)} for p in render_res["png_paths"]],
            "evidence_map": os.path.abspath(args.out_evidence_map),
            "speaker_notes": os.path.abspath(args.out_notes),
        },
        "warnings": compiler_warnings,
    }
    save_json(args.out_manifest, render_manifest)

    deliverables = {
        "pptx_path": os.path.abspath(args.out_pptx),
        "pdf_path": render_res["pdf_path"],
        "png_paths": render_res["png_paths"],
        "evidence_map_path": os.path.abspath(args.out_evidence_map),
        "notes_path": os.path.abspath(args.out_notes),
        "manifest_path": os.path.abspath(args.out_manifest),
    }

    if args.init_checkpoint:
        write_harbor_result_json(
            args.init_checkpoint,
            "partial_checkpoint",
            case_brief,
            paper_index,
            deck_spec,
            deliverables,
            evidence_map,
            render_manifest,
            verify_report=None,
        )
    if args.finalize_result:
        vrep = load_json(args.verify_report) if args.verify_report else None
        status_final = "completed" if (not vrep or vrep.get("passed")) else "partial_with_verify_issues"
        write_harbor_result_json(
            args.finalize_result,
            status_final,
            case_brief,
            paper_index,
            deck_spec,
            deliverables,
            evidence_map,
            render_manifest,
            verify_report=vrep,
        )

    print(
        f"[COMPILE OK] backend={pptx_backend} render={render_res['backend']} "
        f"slides={len(slides_compiled)} pngs={len(render_res['png_paths'])} "
        f"pptx={args.out_pptx}"
    )


if __name__ == "__main__":
    main()
