#!/usr/bin/env python3
"""Script 2: Deterministic SBGN-aligned biological pathway SVG compiler, source-preserving
surgical SVG editor (--edit-svg --patch), multi-backend 300-DPI PNG & vector PDF preview
renderer (with built-in high-fidelity matplotlib SVG-DOM vector renderer), provenance
ledger builder, and Harbor early-checkpoint initializer.
"""
from __future__ import annotations

import argparse
import html
import importlib.util
import json
import math
import os
import re

# Guard against OpenBLAS/OMP thread-pool memory spikes in constrained containers
for _env_k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_env_k, "1")
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_grammar(grammar_path: Optional[Path] = None) -> Dict[str, Any]:
    candidates = []
    if grammar_path:
        candidates.append(grammar_path)
    candidates.append(Path(__file__).resolve().parent.parent / "resources" / "sbgn_visual_grammar.json")
    for p in candidates:
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    raise FileNotFoundError("Could not locate resources/sbgn_visual_grammar.json")


# ---------------------------------------------------------------------------
# Color & WCAG 2.1 contrast helpers
# ---------------------------------------------------------------------------

def hex_to_rgb(hx: str) -> Tuple[int, int, int]:
    h = hx.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (240, 240, 240)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, int(round(rgb[0])))),
        max(0, min(255, int(round(rgb[1])))),
        max(0, min(255, int(round(rgb[2])))),
    )


def relative_luminance(hx: str) -> float:
    r, g, b = hex_to_rgb(hx)

    def lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def pick_wcag_text_color(bg_hex: str, dark: str = "#14202B", light: str = "#FFFFFF") -> str:
    c_dark = contrast_ratio(dark, bg_hex)
    c_light = contrast_ratio(light, bg_hex)
    if max(c_dark, c_light) >= 4.55:
        return dark if c_dark >= c_light else light
    # Mathematical guarantee: max(contrast(#000000, bg), contrast(#FFFFFF, bg)) >= 4.58 > 4.5
    c_black = contrast_ratio("#000000", bg_hex)
    return "#000000" if c_black >= c_light else light


def interpolate_ramp(value: float, vmin: float, vmax: float, stops: List[Dict[str, Any]]) -> str:
    if vmax <= vmin:
        t = 0.5
    else:
        t = max(0.0, min(1.0, (value - vmin) / (vmax - vmin)))
    stops_sorted = sorted(stops, key=lambda s: float(s["t"]))
    if t <= float(stops_sorted[0]["t"]):
        return str(stops_sorted[0]["hex"])
    if t >= float(stops_sorted[-1]["t"]):
        return str(stops_sorted[-1]["hex"])
    for a, b in zip(stops_sorted[:-1], stops_sorted[1:]):
        ta, tb = float(a["t"]), float(b["t"])
        if ta <= t <= tb:
            frac = (t - ta) / max(1e-9, (tb - ta))
            ra, ga, ba = hex_to_rgb(a["hex"])
            rb, gb, bb = hex_to_rgb(b["hex"])
            return rgb_to_hex((ra + (rb - ra) * frac, ga + (gb - ga) * frac, ba + (bb - ba) * frac))
    return str(stops_sorted[0]["hex"])


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def estimate_text_width(text: str, font_px: float) -> float:
    w = 0.0
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff" or "\u3000" <= ch <= "\u303f":
            w += font_px * 1.02
        elif ch in "ijlI1!|.,:; ":
            w += font_px * 0.34
        elif ch.isupper() or ch in "MW@#%":
            w += font_px * 0.68
        else:
            w += font_px * 0.56
    return w


# ---------------------------------------------------------------------------
# Mode A: Scaffold starter pathway_spec.json from Script 1 source index
# ---------------------------------------------------------------------------

def scaffold_spec_from_index(index_path: Path, out_spec: Path) -> Dict[str, Any]:
    idx = json.loads(index_path.read_text(encoding="utf-8"))
    entities_raw = idx.get("entities", [])
    cues_raw = idx.get("interaction_cues", [])

    # Select top grounded entities that participate in interactions or quantitative data
    mentioned_in_cues: Set[str] = set()
    for c in cues_raw:
        mentioned_in_cues.add(c["source"].lower())
        mentioned_in_cues.add(c["target"].lower())

    selected = []
    seen_ids: Set[str] = set()
    sym_to_id: Dict[str, str] = {}

    for ent in entities_raw:
        sym = ent["symbol"]
        if len(selected) >= 24:
            break
        if sym.lower() not in mentioned_in_cues and not ent.get("quantitative_data") and ent.get("mention_count", 0) < 2:
            continue
        eid = re.sub(r"[^a-z0-9]+", "_", sym.lower()).strip("_") or f"ent_{len(selected)+1}"
        if eid in seen_ids:
            eid = f"{eid}_{len(selected)+1}"
        seen_ids.add(eid)
        sym_to_id[sym.lower()] = eid

        kind = ent.get("inferred_kind", "protein")
        comps = ent.get("compartments_seen", [])
        if kind in ("receptor", "ion_channel"):
            comp = "plasma_membrane"
        elif kind == "ligand":
            comp = "extracellular"
        elif kind in ("gene", "mrna"):
            comp = "nucleus"
        elif kind == "phenotype":
            comp = "phenotype"
        elif comps:
            comp = comps[0]
        elif kind == "transcription_factor":
            comp = "nucleus"
        else:
            comp = "cytoplasm"

        qdata: Dict[str, Any] = {}
        refs = list(ent.get("locators", [])[:4])
        for q in ent.get("quantitative_data", [])[:1]:
            qdata.update(q.get("numeric", {}))
            if q.get("locator") and q["locator"] not in refs:
                refs.append(q["locator"])

        selected.append({
            "id": eid,
            "label": sym,
            "sublabel": "",
            "kind": kind,
            "compartment": comp,
            "ptms": ent.get("ptms_seen", [])[:2],
            "residue_sites": ent.get("residue_sites", [])[:2],
            "data": qdata,
            "source_refs": refs,
        })

    interactions = []
    seen_edges: Set[Tuple[str, str, str]] = set()
    for i, c in enumerate(cues_raw, start=1):
        sid = sym_to_id.get(c["source"].lower())
        tid = sym_to_id.get(c["target"].lower())
        if not sid or not tid or sid == tid:
            continue
        key = (sid, tid, c["inferred_polarity"])
        if key in seen_edges:
            continue
        seen_edges.add(key)
        interactions.append({
            "id": f"e{len(interactions)+1}",
            "source": sid,
            "target": tid,
            "type": c["inferred_type"],
            "polarity": c["inferred_polarity"],
            "evidence": c["evidence_strength"],
            "label": ("+" + c["ptms"][0]) if c.get("ptms") else "",
            "feedback": False,
            "source_refs": [c["locator"]],
        })

    # Detect quantitative color encoding if available
    data_encoding: Dict[str, Any] = {}
    for tbl in idx.get("quantitative_tables", []):
        qcols = tbl.get("quantitative_columns", [])
        fc_col = next((c for c in qcols if re.search(r"log2?fc|fold|zscore", c, re.I)), None)
        if fc_col:
            vals = [r["numeric"][fc_col] for r in tbl.get("rows", []) if fc_col in r.get("numeric", {})]
            if vals:
                bound = max(abs(min(vals)), abs(max(vals)), 1.0)
                data_encoding = {
                    "node_color_field": fc_col,
                    "node_color_label": fc_col,
                    "node_color_scale": "diverging_log2fc",
                    "node_color_domain": [round(-bound, 2), round(bound, 2)],
                    "node_color_source_ref": tbl["rel_path"],
                }
                break

    spec = {
        "schema_version": "1.0.0",
        "case_id": idx.get("case_id", "[NOT_REPORTED]"),
        "title": f"Biological Mechanism Pathway ({idx.get('case_id', 'draft')})",
        "subtitle": "Auto-scaffolded from /input/ sources — review entities, compartments, and polarities before finalizing",
        "layout": {"direction": "TB", "show_legend": True, "legend_position": "right"},
        "data_encoding": data_encoding,
        "entities": selected,
        "interactions": interactions,
        "uncertainty": [
            f"Polarity conflict in source: {pc['source']} -> {pc['target']} ({pc['polarities']})"
            for pc in idx.get("polarity_conflicts", [])
        ],
        "source_index_path": str(index_path),
    }

    out_spec.parent.mkdir(parents=True, exist_ok=True)
    out_spec.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return spec


# ---------------------------------------------------------------------------
# SVG Marker Definitions (<defs>)
# ---------------------------------------------------------------------------

def build_sbgn_defs_xml() -> str:
    return """  <defs>
    <marker id="arrow-activate" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#006650" stroke="none"/>
    </marker>
    <marker id="arrow-catalysis" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#005A8D" stroke="none"/>
    </marker>
    <marker id="arrow-transcribe" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#B44B00" stroke="none"/>
    </marker>
    <marker id="arrow-translocate" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#564385" stroke="none"/>
    </marker>
    <marker id="arrow-bind" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#395675" stroke="none"/>
    </marker>
    <marker id="arrow-hypo-activate" viewBox="0 0 12 10" refX="10" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <path d="M 1 1 L 11 5 L 1 9 z" fill="#FFFFFF" stroke="#247364" stroke-width="1.6"/>
    </marker>
    <marker id="tbar-inhibit" viewBox="0 0 10 16" refX="8" refY="8" markerWidth="10" markerHeight="14" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <line x1="8" y1="1" x2="8" y2="15" stroke="#B42329" stroke-width="2.8" stroke-linecap="square"/>
    </marker>
    <marker id="tbar-hypo-inhibit" viewBox="0 0 10 16" refX="8" refY="8" markerWidth="10" markerHeight="14" orient="auto-start-reverse" markerUnits="userSpaceOnUse">
      <line x1="8" y1="1" x2="8" y2="15" stroke="#B83B40" stroke-width="2.6" stroke-linecap="square"/>
    </marker>
    <marker id="dot-bind" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="7" markerHeight="7" orient="auto" markerUnits="userSpaceOnUse">
      <circle cx="5" cy="5" r="3.6" fill="#395675" stroke="#FFFFFF" stroke-width="1"/>
    </marker>
    <marker id="diamond-uncertain" viewBox="0 0 12 12" refX="6" refY="6" markerWidth="9" markerHeight="9" orient="auto" markerUnits="userSpaceOnUse">
      <polygon points="6,1 11,6 6,11 1,6" fill="#FFFFFF" stroke="#5B6570" stroke-width="1.6"/>
    </marker>
  </defs>"""


# ---------------------------------------------------------------------------
# Mode B: Deterministic Compartment-Constrained Layout & SVG Compiler
# ---------------------------------------------------------------------------

def resolve_interaction_style(edge: Dict[str, Any], grammar: Dict[str, Any]) -> Dict[str, Any]:
    """Enforce strict SBGN visual semantics: inhibition -> T-bar; hypothesized/indirect -> dashed."""
    styles = grammar["interactions"]
    etype = str(edge.get("type", "activation")).strip().lower()
    base = dict(styles.get(etype, styles["activation"]))

    polarity = str(edge.get("polarity", base.get("polarity", "positive"))).strip().lower()
    evidence = str(edge.get("evidence", base.get("evidence_default", "direct"))).strip().lower()

    is_negative = polarity in ("negative", "inhibit", "inhibition", "repression") or etype in (
        "inhibition", "repression", "degradation", "hypothesized_inhibition", "indirect_inhibition"
    )
    is_speculative = evidence in ("hypothesized", "speculative", "indirect", "putative") or etype.startswith(
        ("hypothesized_", "indirect_")
    )
    is_uncertain = polarity == "uncertain" or etype == "uncertain" or evidence == "uncertain"

    if is_uncertain:
        base = dict(styles["uncertain"])
        polarity = "uncertain"
        evidence = "uncertain"
    elif is_negative:
        polarity = "negative"
        if is_speculative:
            base["marker_end"] = "url(#tbar-hypo-inhibit)"
            base["stroke"] = "#B83B40"
            base["stroke_dasharray"] = "6,4"
            base["marker_family"] = "tbar"
        else:
            base["marker_end"] = "url(#tbar-inhibit)"
            base["stroke"] = "#B42329" if etype != "degradation" else "#8A1F4B"
            base["stroke_dasharray"] = "none"
            base["marker_family"] = "tbar"
    else:
        if is_speculative:
            base["stroke_dasharray"] = "6,4"
            if polarity == "positive":
                base["marker_end"] = "url(#arrow-hypo-activate)"
                base["stroke"] = "#247364"
                base["marker_family"] = "arrow"

    base["resolved_type"] = etype
    base["resolved_polarity"] = polarity
    base["resolved_evidence"] = evidence
    return base


def compute_node_dimensions(ent: Dict[str, Any], grammar: Dict[str, Any], has_quant_sub: bool) -> Tuple[float, float]:
    glyph = grammar["entity_glyphs"].get(ent.get("kind", "protein"), grammar["entity_glyphs"]["protein"])
    label = str(ent.get("label", ent["id"]))
    sublabel = str(ent.get("sublabel", "")).strip()
    if has_quant_sub and not sublabel:
        sublabel = "log2FC +0.00"
    w_label = estimate_text_width(label, 12.5) + 34.0
    w_sub = (estimate_text_width(sublabel, 11.0) + 28.0) if sublabel else 0.0
    extra_pad = 16.0 if ent.get("kind") in ("ligand", "drug", "phenotype", "protein_complex") else 0.0
    w = max(float(glyph["default_w"]), w_label + extra_pad, w_sub + extra_pad)
    w = min(w, 240.0)
    h = float(glyph["default_h"])
    if sublabel:
        h = max(h, 54.0)
    if ent.get("kind") in ("receptor", "ion_channel"):
        h = max(h, 66.0)
    if ent.get("kind") == "gene":
        h = max(h, 50.0)
    return round(w, 1), round(h, 1)


def assign_tiers_in_compartment(
    node_ids: List[str],
    edges: List[Dict[str, Any]],
    entity_by_id: Dict[str, Dict[str, Any]],
) -> Dict[str, int]:
    """Topological BFS tier assignment inside a compartment (excluding feedback edges)."""
    id_set = set(node_ids)
    # Respect explicit integer tier if all nodes specify it, else blend hints with DAG depth
    adj: Dict[str, List[str]] = defaultdict(list)
    indeg: Dict[str, int] = {nid: 0 for nid in node_ids}
    for e in edges:
        if e.get("feedback"):
            continue
        u, v = e["source"], e["target"]
        if u in id_set and v in id_set and u != v:
            adj[u].append(v)
            indeg[v] += 1

    # Nodes receiving edges from an upstream compartment start at tier 0
    tiers: Dict[str, int] = {}
    q = deque([nid for nid in node_ids if indeg[nid] == 0])
    for nid in q:
        tiers[nid] = 0

    visited_order: List[str] = []
    while q:
        u = q.popleft()
        visited_order.append(u)
        for v in adj[u]:
            tiers[v] = max(tiers.get(v, 0), tiers[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    # Break any remaining cycle deterministically
    for nid in node_ids:
        if nid not in tiers:
            tiers[nid] = 0

    # Apply explicit user tier overrides if provided
    for nid in node_ids:
        if isinstance(entity_by_id[nid].get("tier"), int):
            tiers[nid] = int(entity_by_id[nid]["tier"])

    # Normalize tiers to consecutive 0..K
    uniq = sorted(set(tiers.values()))
    remap = {old: idx for idx, old in enumerate(uniq)}
    return {nid: remap[t] for nid, t in tiers.items()}


def rects_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float], pad: float = 2.0) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def render_entity_svg(
    ent: Dict[str, Any],
    pos: Dict[str, float],
    grammar: Dict[str, Any],
    font_family: str,
    fill_override: Optional[str] = None,
    quant_badge_text: Optional[str] = None,
) -> Tuple[str, List[Tuple[float, float, float, float]]]:
    """Emit crisp SBGN-aligned entity SVG group + list of occupied text/badge bounding boxes."""
    kind = ent.get("kind", "protein")
    glyph = grammar["entity_glyphs"].get(kind, grammar["entity_glyphs"]["protein"])
    shape = glyph["shape"]
    fill = fill_override or glyph["fill"]
    stroke = glyph["stroke"]
    sw = glyph["stroke_width"]
    text_color = pick_wcag_text_color(fill) if fill_override else glyph["text_color"]
    font_style = "italic" if kind == "gene" else glyph.get("font_style", "normal")

    x, y, w, h = pos["x"], pos["y"], pos["w"], pos["h"]
    cx, cy = x + w / 2.0, y + h / 2.0
    label = str(ent.get("label", ent["id"]))
    sublabel = str(ent.get("sublabel", "")).strip()
    if quant_badge_text:
        sublabel = f"{sublabel} ({quant_badge_text})" if sublabel else quant_badge_text

    refs_attr = html.escape(",".join(ent.get("source_refs", [])))
    sym_attr = html.escape(label)
    parts: List[str] = []
    occupied: List[Tuple[float, float, float, float]] = [(x, y, x + w, y + h)]

    parts.append(
        f'    <g id="node_{html.escape(ent["id"])}" '
        f'data-entity-id="{html.escape(ent["id"])}" '
        f'data-kind="{html.escape(kind)}" '
        f'data-compartment="{html.escape(ent.get("compartment", "cytoplasm"))}" '
        f'data-symbol="{sym_attr}" '
        f'data-refs="{refs_attr}">'
    )

    # Distinct biological shape geometry
    if shape == "transmembrane_receptor":
        # Extracellular ligand pocket (top) + transmembrane neck + intracellular domain (bottom)
        ext_h = h * 0.36
        mid_w = w * 0.56
        mx = cx - mid_w / 2.0
        parts.append(
            f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{ext_h:.1f}" rx="9" ry="9" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'      <rect x="{mx:.1f}" y="{y + ext_h - 4:.1f}" width="{mid_w:.1f}" height="{h * 0.32 + 8:.1f}" rx="4" ry="4" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'      <rect x="{x + 3:.1f}" y="{y + h * 0.62:.1f}" width="{w - 6:.1f}" height="{h * 0.38:.1f}" rx="10" ry="10" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        # Central label pill for crisp readability across transmembrane domains
        pill_h = 28.0 if not sublabel else 38.0
        parts.append(
            f'      <rect x="{x + 4:.1f}" y="{cy - pill_h / 2:.1f}" width="{w - 8:.1f}" height="{pill_h:.1f}" rx="7" ry="7" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
        )
    elif shape == "hexagon":
        dx = min(16.0, w * 0.16)
        pts = f"{x+dx:.1f},{y:.1f} {x+w-dx:.1f},{y:.1f} {x+w:.1f},{cy:.1f} {x+w-dx:.1f},{y+h:.1f} {x+dx:.1f},{y+h:.1f} {x:.1f},{cy:.1f}"
        parts.append(f'      <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    elif shape == "octagon":
        c = 10.0
        pts = (
            f"{x+c:.1f},{y:.1f} {x+w-c:.1f},{y:.1f} {x+w:.1f},{y+c:.1f} {x+w:.1f},{y+h-c:.1f} "
            f"{x+w-c:.1f},{y+h:.1f} {x+c:.1f},{y+h:.1f} {x:.1f},{y+h-c:.1f} {x:.1f},{y+c:.1f}"
        )
        parts.append(f'      <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    elif shape == "complex_box":
        c = 9.0
        pts = (
            f"{x+c:.1f},{y:.1f} {x+w-c:.1f},{y:.1f} {x+w:.1f},{y+c:.1f} {x+w:.1f},{y+h-c:.1f} "
            f"{x+w-c:.1f},{y+h:.1f} {x+c:.1f},{y+h:.1f} {x:.1f},{y+h-c:.1f} {x:.1f},{y+c:.1f}"
        )
        parts.append(f'      <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
        # Inner double frame denoting multimeric protein complex
        ic = 6.0
        ix, iy, iw, ih = x + 4.5, y + 4.5, w - 9.0, h - 9.0
        ipts = (
            f"{ix+ic:.1f},{iy:.1f} {ix+iw-ic:.1f},{iy:.1f} {ix+iw:.1f},{iy+ic:.1f} {ix+iw:.1f},{iy+ih-ic:.1f} "
            f"{ix+iw-ic:.1f},{iy+ih:.1f} {ix+ic:.1f},{iy+ih:.1f} {ix:.1f},{iy+ih-ic:.1f} {ix:.1f},{iy+ic:.1f}"
        )
        parts.append(f'      <polygon points="{ipts}" fill="none" stroke="{stroke}" stroke-width="1.0" stroke-dasharray="3,2"/>')
    elif shape == "stadium":
        r = h / 2.0
        parts.append(
            f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r:.1f}" ry="{r:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
    elif shape == "gene_locus":
        # DNA backbone horizontal strand + bent promoter TSS arrow + exon block
        dna_y = y + h - 10.0
        parts.append(f'      <line x1="{x - 6:.1f}" y1="{dna_y:.1f}" x2="{x + w + 6:.1f}" y2="{dna_y:.1f}" stroke="{stroke}" stroke-width="2.2"/>')
        # Bent promoter arrow on left
        px = x + 8.0
        parts.append(
            f'      <path d="M {px:.1f} {dna_y:.1f} L {px:.1f} {y + 3:.1f} L {px + 18:.1f} {y + 3:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="1.9" marker-end="url(#arrow-transcribe)"/>'
        )
        # Exon coding box
        ex_x = x + 22.0
        ex_w = w - 24.0
        ex_y = y + 9.0
        ex_h = h - 14.0
        parts.append(
            f'      <rect x="{ex_x:.1f}" y="{ex_y:.1f}" width="{ex_w:.1f}" height="{ex_h:.1f}" rx="4" ry="4" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        cx = ex_x + ex_w / 2.0
        cy = ex_y + ex_h / 2.0
    elif shape == "parallelogram":
        sk = 11.0
        pts = f"{x+sk:.1f},{y:.1f} {x+w:.1f},{y:.1f} {x+w-sk:.1f},{y+h:.1f} {x:.1f},{y+h:.1f}"
        parts.append(f'      <polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>')
    elif shape == "ellipse":
        parts.append(
            f'      <ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2:.1f}" ry="{h/2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
    elif shape == "dashed_ellipse":
        parts.append(
            f'      <ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2:.1f}" ry="{h/2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-dasharray="5,3"/>'
        )
    elif shape == "cell_oval":
        parts.append(
            f'      <ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2:.1f}" ry="{h/2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'      <ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w/2 - 4:.1f}" ry="{h/2 - 4:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="0.9"/>'
        )
    elif shape == "phenotype_banner":
        parts.append(
            f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="18" ry="18" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        parts.append(
            f'      <rect x="{x+3.5:.1f}" y="{y+3.5:.1f}" width="{w-7:.1f}" height="{h-7:.1f}" rx="15" ry="15" '
            f'fill="none" stroke="{stroke}" stroke-width="0.9"/>'
        )
    else:
        rx = float(glyph.get("rx", 8))
        parts.append(
            f'      <rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" ry="{rx:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )

    # Primary entity text + optional sublabel
    if sublabel:
        ly1 = cy - 7.0
        ly2 = cy + 10.0
        parts.append(
            f'      <text id="label_{html.escape(ent["id"])}" x="{cx:.1f}" y="{ly1:.1f}" '
            f'text-anchor="middle" dominant-baseline="central" font-family="{font_family}" '
            f'font-size="12" font-weight="bold" font-style="{font_style}" fill="{text_color}">'
            f'{html.escape(label)}</text>'
        )
        parts.append(
            f'      <text id="sublabel_{html.escape(ent["id"])}" x="{cx:.1f}" y="{ly2:.1f}" '
            f'text-anchor="middle" dominant-baseline="central" font-family="{font_family}" '
            f'font-size="11" font-weight="normal" font-style="normal" fill="{text_color}">'
            f'{html.escape(sublabel)}</text>'
        )
    else:
        parts.append(
            f'      <text id="label_{html.escape(ent["id"])}" x="{cx:.1f}" y="{cy:.1f}" '
            f'text-anchor="middle" dominant-baseline="central" font-family="{font_family}" '
            f'font-size="12" font-weight="bold" font-style="{font_style}" fill="{text_color}">'
            f'{html.escape(label)}</text>'
        )

    # PTM badges (+P, +Ub, +Ac, -P, Clv) cleanly placed along top-right shoulder
    ptms = ent.get("ptms", [])
    badge_x = x + w - 4.0
    for idx_b, pcode in enumerate(ptms):
        bdef = grammar["ptm_badges"].get(str(pcode), {"text": f"+{pcode}", "fill": "#B44B00", "text_color": "#FFFFFF"})
        btxt = bdef["text"]
        bw = max(28.0, estimate_text_width(btxt, 11.0) + 10.0)
        bh = 18.0
        bx = badge_x - bw
        by = y - 10.0
        parts.append(
            f'      <g id="badge_{html.escape(ent["id"])}_{idx_b}" data-ptm="{html.escape(str(pcode))}">'
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="9" ry="9" '
            f'fill="{bdef["fill"]}" stroke="#FFFFFF" stroke-width="1.2"/>'
            f'<text x="{bx + bw/2:.1f}" y="{by + bh/2:.1f}" text-anchor="middle" dominant-baseline="central" '
            f'font-family="{font_family}" font-size="11" font-weight="bold" fill="{bdef["text_color"]}">'
            f'{html.escape(btxt)}</text></g>'
        )
        occupied.append((bx, by, bx + bw, by + bh))
        badge_x = bx - 4.0

    parts.append("    </g>")
    return "\n".join(parts), occupied


def eval_cubic(p0: Tuple[float, float], p1: Tuple[float, float], p2: Tuple[float, float], p3: Tuple[float, float], t: float) -> Tuple[float, float]:
    u = 1.0 - t
    x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
    y = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
    return x, y


def compile_pathway(
    spec: Dict[str, Any],
    grammar: Dict[str, Any],
    out_svg: Path,
    out_provenance: Optional[Path] = None,
    out_graph: Optional[Path] = None,
    out_mermaid: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compile declarative pathway_spec.json into a clean layered SBGN SVG + provenance + graph."""
    entities: List[Dict[str, Any]] = list(spec.get("entities", []))
    interactions: List[Dict[str, Any]] = list(spec.get("interactions", []))
    entity_by_id: Dict[str, Dict[str, Any]] = {e["id"]: e for e in entities}

    # Check if CJK labels exist anywhere in spec
    all_text_blob = " ".join(
        [str(spec.get("title", "")), str(spec.get("subtitle", ""))]
        + [str(e.get("label", "")) + " " + str(e.get("sublabel", "")) for e in entities]
        + [str(i.get("label", "")) for i in interactions]
    )
    use_cjk = has_cjk(all_text_blob)
    font_family = grammar["typography"]["cjk_font_stack"] if use_cjk else grammar["typography"]["latin_font_stack"]

    # Normalize entity compartments (enforce transmembrane receptors on plasma_membrane!)
    for e in entities:
        kind = e.get("kind", "protein")
        comp = str(e.get("compartment", "cytoplasm")).strip().lower()
        if kind in ("receptor", "ion_channel") and comp not in ("plasma_membrane", "mitochondrion", "endoplasmic_reticulum", "lysosome"):
            comp = "plasma_membrane"
        if kind == "phenotype":
            comp = "phenotype"
        if comp not in grammar["compartments"]:
            comp = "cytoplasm"
        e["compartment"] = comp

    # Quantitative data encoding prep
    data_enc = spec.get("data_encoding") or {}
    color_field = data_enc.get("node_color_field")
    color_scale_name = data_enc.get("node_color_scale", "diverging_log2fc")
    color_stops = grammar["data_scales"].get(color_scale_name, grammar["data_scales"]["diverging_log2fc"])["stops"]
    color_domain = data_enc.get("node_color_domain")
    color_vals_present: List[float] = []
    if color_field:
        for e in entities:
            val = (e.get("data") or {}).get(color_field)
            if isinstance(val, (int, float)):
                color_vals_present.append(float(val))
        if not color_domain and color_vals_present:
            if color_scale_name == "diverging_log2fc":
                mx = max(abs(min(color_vals_present)), abs(max(color_vals_present)), 1.0)
                color_domain = [-mx, mx]
            else:
                color_domain = [min(color_vals_present), max(color_vals_present) or 1.0]

    edge_w_field = data_enc.get("edge_width_field")
    edge_w_range = grammar["data_scales"]["edge_width_range"]

    # Group entities by band
    organelle_keys = ("mitochondrion", "endoplasmic_reticulum", "golgi", "lysosome", "endosome")
    by_comp: Dict[str, List[str]] = defaultdict(list)
    for e in entities:
        by_comp[e["compartment"]].append(e["id"])

    # Pre-compute node sizes
    node_sizes: Dict[str, Tuple[float, float]] = {}
    node_quant_label: Dict[str, Optional[str]] = {}
    node_fill_override: Dict[str, Optional[str]] = {}
    for e in entities:
        qtxt = None
        fov = None
        if color_field and isinstance((e.get("data") or {}).get(color_field), (int, float)) and color_domain:
            val = float(e["data"][color_field])
            fov = interpolate_ramp(val, float(color_domain[0]), float(color_domain[1]), color_stops)
            sign = "+" if val > 0 and color_scale_name == "diverging_log2fc" else ""
            qtxt = f"{color_field}: {sign}{val:.2f}"
        node_fill_override[e["id"]] = fov
        node_quant_label[e["id"]] = qtxt
        node_sizes[e["id"]] = compute_node_dimensions(e, grammar, has_quant_sub=bool(qtxt))

    # Build tier rows per primary zone
    col_gap = 46.0
    row_gap = 58.0
    side_channel_pad = 72.0  # Left & right clean feedback routing channels

    def build_zone_rows(nids: List[str]) -> List[List[str]]:
        if not nids:
            return []
        tmap = assign_tiers_in_compartment(nids, interactions, entity_by_id)
        rows_dict: Dict[int, List[str]] = defaultdict(list)
        for nid in nids:
            rows_dict[tmap[nid]].append(nid)
        return [rows_dict[k] for k in sorted(rows_dict)]

    ext_rows = build_zone_rows(by_comp.get("extracellular", []))
    mem_nodes = by_comp.get("plasma_membrane", [])
    cyto_rows = build_zone_rows(by_comp.get("cytoplasm", []))
    active_organelles = [ok for ok in organelle_keys if by_comp.get(ok)]
    org_rows_map = {ok: build_zone_rows(by_comp[ok]) for ok in active_organelles}
    nuc_rows = build_zone_rows(by_comp.get("nucleus", []))
    pheno_rows = build_zone_rows(by_comp.get("phenotype", []))

    # Compute required diagram width from widest row
    def row_width(r: List[str]) -> float:
        if not r:
            return 0.0
        return sum(node_sizes[nid][0] for nid in r) + max(0, len(r) - 1) * col_gap

    all_rows_for_w = ext_rows + ([mem_nodes] if mem_nodes else []) + cyto_rows + nuc_rows + pheno_rows
    max_row_w = max([row_width(r) for r in all_rows_for_w] + [540.0])

    # If organelles exist, place them neatly below main cytoplasmic rows inside cytoplasm zone
    for ok in active_organelles:
        for r in org_rows_map[ok]:
            max_row_w = max(max_row_w, row_width(r) + 60.0)

    diagram_x = 26.0
    diagram_w = max(760.0, max_row_w + side_channel_pad * 2.0)
    show_legend = bool((spec.get("layout") or {}).get("show_legend", True))
    legend_w = 276.0 if show_legend else 0.0
    legend_gap = 18.0 if show_legend else 0.0
    canvas_w = round(diagram_x + diagram_w + legend_gap + legend_w + 26.0, 1)

    # Vertical compartment allocation
    header_h = 74.0
    cur_y = header_h + 10.0
    comp_boxes: Dict[str, Dict[str, float]] = {}
    node_pos: Dict[str, Dict[str, float]] = {}

    # Helper to place rows horizontally centered, using parent x-barycenter sorting
    def place_rows(rows: List[List[str]], start_y: float, center_x: float) -> float:
        y = start_y
        for r_idx, row in enumerate(rows):
            # Barycenter sort using already placed parents
            def bary(nid: str) -> float:
                pxs = [
                    node_pos[e["source"]]["cx"]
                    for e in interactions
                    if e["target"] == nid and e["source"] in node_pos and not e.get("feedback")
                ]
                return sum(pxs) / len(pxs) if pxs else 0.0

            if r_idx > 0 or any(bary(nid) > 0 for nid in row):
                row = sorted(row, key=lambda nid: (bary(nid) if bary(nid) > 0 else center_x, nid))
            rw = row_width(row)
            x = center_x - rw / 2.0
            max_h = max(node_sizes[nid][1] for nid in row)
            for nid in row:
                nw, nh = node_sizes[nid]
                ny = y + (max_h - nh) / 2.0
                node_pos[nid] = {
                    "x": round(x, 1),
                    "y": round(ny, 1),
                    "w": nw,
                    "h": nh,
                    "cx": round(x + nw / 2.0, 1),
                    "cy": round(ny + nh / 2.0, 1),
                }
                x += nw + col_gap
            y += max_h + row_gap
        return y

    center_x = diagram_x + diagram_w / 2.0

    # 1. Extracellular zone
    if ext_rows:
        ext_top = cur_y
        y_after = place_rows(ext_rows, ext_top + 38.0, center_x)
        ext_h = (y_after - row_gap) - ext_top + 28.0
        comp_boxes["extracellular"] = {"x": diagram_x, "y": ext_top, "w": diagram_w, "h": ext_h}
        cur_y = ext_top + ext_h

    # 2. Plasma Membrane bilayer (draw whenever membrane nodes exist OR both extracellular & intracellular exist)
    has_intracellular = bool(cyto_rows or active_organelles or nuc_rows)
    draw_membrane = bool(mem_nodes or (ext_rows and has_intracellular))
    membrane_cy = None
    if draw_membrane:
        mem_pad_top = 30.0 if mem_nodes else 10.0
        mem_pad_bot = 34.0 if mem_nodes else 10.0
        bilayer_h = 22.0
        mem_top = cur_y
        membrane_cy = mem_top + mem_pad_top + bilayer_h / 2.0
        comp_boxes["plasma_membrane"] = {
            "x": diagram_x,
            "y": membrane_cy - bilayer_h / 2.0,
            "w": diagram_w,
            "h": bilayer_h,
        }
        if mem_nodes:
            rw = row_width(mem_nodes)
            # Sort receptors by upstream ligand x if present
            def mem_bary(nid: str) -> float:
                pxs = [node_pos[e["source"]]["cx"] for e in interactions if e["target"] == nid and e["source"] in node_pos]
                return sum(pxs) / len(pxs) if pxs else center_x

            ordered_mem = sorted(mem_nodes, key=lambda nid: (mem_bary(nid), nid))
            mx = center_x - rw / 2.0
            for nid in ordered_mem:
                nw, nh = node_sizes[nid]
                ny = membrane_cy - nh / 2.0
                node_pos[nid] = {
                    "x": round(mx, 1),
                    "y": round(ny, 1),
                    "w": nw,
                    "h": nh,
                    "cx": round(mx + nw / 2.0, 1),
                    "cy": round(membrane_cy, 1),
                }
                mx += nw + col_gap
        # Extend extracellular box cleanly down to top of membrane
        if "extracellular" in comp_boxes:
            comp_boxes["extracellular"]["h"] = comp_boxes["plasma_membrane"]["y"] - comp_boxes["extracellular"]["y"]
        cur_y = membrane_cy + bilayer_h / 2.0 + mem_pad_bot

    # 3. Cytoplasm zone (wraps cytoplasmic cascade + optional organelles + optional nucleus)
    cyto_top = (comp_boxes["plasma_membrane"]["y"] + comp_boxes["plasma_membrane"]["h"]) if "plasma_membrane" in comp_boxes else cur_y
    if cyto_rows or active_organelles or nuc_rows:
        y_cursor = max(cur_y + 12.0, cyto_top + 42.0)
        if cyto_rows:
            y_after = place_rows(cyto_rows, y_cursor, center_x)
            y_cursor = y_after - row_gap + 38.0

        # Nested organelle sub-compartments inside cytoplasm
        for ok in active_organelles:
            orows = org_rows_map[ok]
            org_x = diagram_x + side_channel_pad - 24.0
            org_w = diagram_w - (side_channel_pad - 24.0) * 2.0
            org_top = y_cursor
            y_org_after = place_rows(orows, org_top + 38.0, center_x)
            org_h = (y_org_after - row_gap) - org_top + 24.0
            comp_boxes[ok] = {"x": org_x, "y": org_top, "w": org_w, "h": org_h}
            y_cursor = org_top + org_h + 26.0

        # 4. Nucleus zone (nested inside bottom of cytoplasm)
        if nuc_rows:
            nuc_x = diagram_x + side_channel_pad - 20.0
            nuc_w = diagram_w - (side_channel_pad - 20.0) * 2.0
            nuc_top = y_cursor + 6.0
            y_nuc_after = place_rows(nuc_rows, nuc_top + 40.0, center_x)
            nuc_h = (y_nuc_after - row_gap) - nuc_top + 28.0
            comp_boxes["nucleus"] = {"x": nuc_x, "y": nuc_top, "w": nuc_w, "h": nuc_h}
            y_cursor = nuc_top + nuc_h + 24.0

        cyto_h = max(80.0, y_cursor - cyto_top + 10.0)
        comp_boxes["cytoplasm"] = {"x": diagram_x, "y": cyto_top, "w": diagram_w, "h": cyto_h}
        cur_y = cyto_top + cyto_h + 16.0

    # 5. Terminal Cellular Phenotype / Outcome zone
    if pheno_rows:
        ph_top = cur_y
        y_ph_after = place_rows(pheno_rows, ph_top + 36.0, center_x)
        ph_h = (y_ph_after - row_gap) - ph_top + 24.0
        comp_boxes["phenotype"] = {"x": diagram_x, "y": ph_top, "w": diagram_w, "h": ph_h}
        cur_y = ph_top + ph_h + 16.0

    # Build Legend geometry first to determine total required height
    used_entity_kinds: List[str] = []
    seen_entity_legend: Set[str] = set()
    for e in entities:
        k = e.get("kind", "protein")
        g = grammar["entity_glyphs"].get(k, grammar["entity_glyphs"]["protein"])
        lbl_key = g["legend_label"]
        if lbl_key not in seen_entity_legend:
            seen_entity_legend.add(lbl_key)
            used_entity_kinds.append(k)

    used_ptms: List[str] = []
    for e in entities:
        for p in e.get("ptms", []):
            if str(p) not in used_ptms:
                used_ptms.append(str(p))

    resolved_edges: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    used_interaction_keys: List[Tuple[str, Dict[str, Any]]] = []
    seen_int_legend: Set[str] = set()
    for edge in interactions:
        if edge["source"] not in node_pos or edge["target"] not in node_pos:
            continue
        st = resolve_interaction_style(edge, grammar)
        resolved_edges.append((edge, st))
        leg_key = f"{st['marker_end']}|{st['marker_start']}|{st['stroke_dasharray']}|{st['resolved_polarity']}"
        if leg_key not in seen_int_legend:
            seen_int_legend.add(leg_key)
            used_interaction_keys.append((leg_key, st))

    # Build legend SVG block
    legend_x = diagram_x + diagram_w + legend_gap
    legend_y = header_h + 10.0
    legend_parts: List[str] = []
    ly = legend_y + 30.0
    if show_legend:
        legend_parts.append(
            f'    <text x="{legend_x + 14:.1f}" y="{ly:.1f}" font-family="{font_family}" '
            f'font-size="13" font-weight="bold" fill="#14202B">Legend</text>'
        )
        ly += 20.0
        legend_parts.append(
            f'    <line x1="{legend_x + 12:.1f}" y1="{ly - 6:.1f}" x2="{legend_x + legend_w - 12:.1f}" y2="{ly - 6:.1f}" '
            f'stroke="#CBD7E3" stroke-width="1"/>'
        )
        # Interactions section
        legend_parts.append(
            f'    <text x="{legend_x + 14:.1f}" y="{ly + 10:.1f}" font-family="{font_family}" '
            f'font-size="11" font-weight="bold" fill="#2B4257">Interactions &amp; Polarity</text>'
        )
        ly += 24.0
        for idx_i, (_, st) in enumerate(used_interaction_keys):
            x1, x2 = legend_x + 16.0, legend_x + 62.0
            dash_attr = f' stroke-dasharray="{st["stroke_dasharray"]}"' if st["stroke_dasharray"] != "none" else ""
            ms_attr = f' marker-start="{st["marker_start"]}"' if st["marker_start"] != "none" else ""
            me_attr = f' marker-end="{st["marker_end"]}"' if st["marker_end"] != "none" else ""
            legend_parts.append(
                f'    <line id="legend_edge_{idx_i}" x1="{x1:.1f}" y1="{ly:.1f}" x2="{x2:.1f}" y2="{ly:.1f}" '
                f'stroke="{st["stroke"]}" stroke-width="2.1"{dash_attr}{ms_attr}{me_attr}/>'
            )
            # Clear human legend description
            if st["marker_family"] == "tbar":
                lbl = "Hypothesized Inhibition (T-bar)" if st["stroke_dasharray"] != "none" else "Inhibition / Repression (T-bar)"
            elif st["marker_family"] == "bind":
                lbl = "Binding / Complex"
            elif st["marker_family"] == "uncertain":
                lbl = "Direction Unspecified"
            elif st["resolved_type"] == "translocation":
                lbl = "Translocation"
            elif st["resolved_type"] == "transcription":
                lbl = "Transcription"
            elif st["stroke_dasharray"] != "none":
                lbl = "Hypothesized / Indirect Act."
            else:
                lbl = "Activation / Catalysis"
            legend_parts.append(
                f'    <text x="{legend_x + 74:.1f}" y="{ly:.1f}" dominant-baseline="central" '
                f'font-family="{font_family}" font-size="11" fill="#14202B">{html.escape(lbl)}</text>'
            )
            ly += 24.0

        # Entity types section
        ly += 8.0
        legend_parts.append(
            f'    <text x="{legend_x + 14:.1f}" y="{ly:.1f}" font-family="{font_family}" '
            f'font-size="11" font-weight="bold" fill="#2B4257">Biological Entities</text>'
        )
        ly += 18.0
        for kind in used_entity_kinds:
            g = grammar["entity_glyphs"].get(kind, grammar["entity_glyphs"]["protein"])
            sw_x, sw_y, sw_w, sw_h = legend_x + 16.0, ly - 8.0, 34.0, 16.0
            if g["shape"] == "hexagon":
                pts = f"{sw_x+6:.1f},{sw_y:.1f} {sw_x+sw_w-6:.1f},{sw_y:.1f} {sw_x+sw_w:.1f},{ly:.1f} {sw_x+sw_w-6:.1f},{sw_y+sw_h:.1f} {sw_x+6:.1f},{sw_y+sw_h:.1f} {sw_x:.1f},{ly:.1f}"
                legend_parts.append(f'    <polygon points="{pts}" fill="{g["fill"]}" stroke="{g["stroke"]}" stroke-width="1.5"/>')
            elif g["shape"] == "ellipse" or g["shape"] == "dashed_ellipse":
                da = ' stroke-dasharray="3,2"' if g["shape"] == "dashed_ellipse" else ""
                legend_parts.append(f'    <ellipse cx="{sw_x+sw_w/2:.1f}" cy="{ly:.1f}" rx="{sw_w/2:.1f}" ry="{sw_h/2:.1f}" fill="{g["fill"]}" stroke="{g["stroke"]}" stroke-width="1.5"{da}/>')
            elif g["shape"] == "stadium":
                legend_parts.append(f'    <rect x="{sw_x:.1f}" y="{sw_y:.1f}" width="{sw_w:.1f}" height="{sw_h:.1f}" rx="8" ry="8" fill="{g["fill"]}" stroke="{g["stroke"]}" stroke-width="1.5"/>')
            elif g["shape"] == "gene_locus":
                legend_parts.append(f'    <line x1="{sw_x-2:.1f}" y1="{sw_y+sw_h-2:.1f}" x2="{sw_x+sw_w+2:.1f}" y2="{sw_y+sw_h-2:.1f}" stroke="{g["stroke"]}" stroke-width="1.6"/>')
                legend_parts.append(f'    <rect x="{sw_x+6:.1f}" y="{sw_y+1:.1f}" width="{sw_w-8:.1f}" height="{sw_h-4:.1f}" rx="2" fill="{g["fill"]}" stroke="{g["stroke"]}" stroke-width="1.4"/>')
            else:
                rx = 6 if g["shape"] == "rounded_rect" else 3
                legend_parts.append(f'    <rect x="{sw_x:.1f}" y="{sw_y:.1f}" width="{sw_w:.1f}" height="{sw_h:.1f}" rx="{rx}" ry="{rx}" fill="{g["fill"]}" stroke="{g["stroke"]}" stroke-width="1.5"/>')
            fstyle = ' font-style="italic"' if kind == "gene" else ""
            legend_parts.append(
                f'    <text x="{legend_x + 60:.1f}" y="{ly:.1f}" dominant-baseline="central" '
                f'font-family="{font_family}" font-size="11"{fstyle} fill="#14202B">{html.escape(g["legend_label"])}</text>'
            )
            ly += 24.0

        # PTM badges section
        if used_ptms:
            ly += 8.0
            legend_parts.append(
                f'    <text x="{legend_x + 14:.1f}" y="{ly:.1f}" font-family="{font_family}" '
                f'font-size="11" font-weight="bold" fill="#2B4257">Modifications (PTMs)</text>'
            )
            ly += 20.0
            for pcode in used_ptms:
                bdef = grammar["ptm_badges"].get(pcode, {"text": f"+{pcode}", "label": pcode, "fill": "#B44B00", "text_color": "#FFFFFF"})
                legend_parts.append(
                    f'    <rect x="{legend_x + 16:.1f}" y="{ly - 9:.1f}" width="32" height="18" rx="9" ry="9" fill="{bdef["fill"]}"/>'
                    f'<text x="{legend_x + 32:.1f}" y="{ly:.1f}" text-anchor="middle" dominant-baseline="central" '
                    f'font-family="{font_family}" font-size="11" font-weight="bold" fill="{bdef["text_color"]}">{html.escape(bdef["text"])}</text>'
                    f'<text x="{legend_x + 58:.1f}" y="{ly:.1f}" dominant-baseline="central" '
                    f'font-family="{font_family}" font-size="11" fill="#14202B">{html.escape(bdef["label"])}</text>'
                )
                ly += 24.0

        # Quantitative colorbar section (only if real data mapped)
        if color_field and color_vals_present and color_domain:
            ly += 10.0
            clabel = str(data_enc.get("node_color_label", color_field))
            legend_parts.append(
                f'    <text x="{legend_x + 14:.1f}" y="{ly:.1f}" font-family="{font_family}" '
                f'font-size="11" font-weight="bold" fill="#2B4257">Data Scale: {html.escape(clabel)}</text>'
            )
            ly += 14.0
            bar_x = legend_x + 16.0
            bar_w = legend_w - 36.0
            n_steps = 15
            step_w = bar_w / n_steps
            vmin, vmax = float(color_domain[0]), float(color_domain[1])
            for s in range(n_steps):
                v = vmin + (vmax - vmin) * (s + 0.5) / n_steps
                chex = interpolate_ramp(v, vmin, vmax, color_stops)
                legend_parts.append(
                    f'    <rect x="{bar_x + s * step_w:.1f}" y="{ly:.1f}" width="{step_w + 0.6:.1f}" height="14" fill="{chex}" stroke="none"/>'
                )
            legend_parts.append(
                f'    <rect x="{bar_x:.1f}" y="{ly:.1f}" width="{bar_w:.1f}" height="14" fill="none" stroke="#60758A" stroke-width="1"/>'
            )
            ly += 26.0
            mid_v = (vmin + vmax) / 2.0
            legend_parts.append(
                f'    <text x="{bar_x:.1f}" y="{ly:.1f}" text-anchor="start" font-family="{font_family}" font-size="11" fill="#14202B">{vmin:.1f}</text>'
                f'<text x="{bar_x + bar_w/2:.1f}" y="{ly:.1f}" text-anchor="middle" font-family="{font_family}" font-size="11" fill="#14202B">{mid_v:.1f}</text>'
                f'<text x="{bar_x + bar_w:.1f}" y="{ly:.1f}" text-anchor="end" font-family="{font_family}" font-size="11" fill="#14202B">{vmax:.1f}</text>'
            )
            ly += 18.0
            sref = data_enc.get("node_color_source_ref", "")
            if sref:
                legend_parts.append(
                    f'    <text x="{bar_x:.1f}" y="{ly:.1f}" font-family="{font_family}" font-size="11" fill="#3D5266">Source: {html.escape(str(sref)[:28])}</text>'
                )
                ly += 18.0

        # Edge weight width legend if configured
        if edge_w_field:
            ly += 6.0
            wlbl = str(data_enc.get("edge_width_label", edge_w_field))
            legend_parts.append(
                f'    <text x="{legend_x + 14:.1f}" y="{ly:.1f}" font-family="{font_family}" '
                f'font-size="11" font-weight="bold" fill="#2B4257">Line Width: {html.escape(wlbl)}</text>'
            )
            ly += 18.0
            for wval, wtag in [(edge_w_range[0], "Low"), (edge_w_range[1], "High")]:
                legend_parts.append(
                    f'    <line x1="{legend_x + 16:.1f}" y1="{ly:.1f}" x2="{legend_x + 56:.1f}" y2="{ly:.1f}" '
                    f'stroke="#395675" stroke-width="{wval:.1f}"/>'
                    f'<text x="{legend_x + 66:.1f}" y="{ly:.1f}" dominant-baseline="central" font-family="{font_family}" '
                    f'font-size="11" fill="#14202B">{wtag} ({wval:.1f}px)</text>'
                )
                ly += 20.0

    legend_h = max(220.0, (ly - legend_y) + 16.0) if show_legend else 0.0
    footer_h = 34.0
    canvas_h = round(max(cur_y, legend_y + legend_h + 16.0) + footer_h, 1)

    # Assemble SVG layers
    svg_lines: List[str] = []
    svg_lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    svg_lines.append(
        f'<svg xmlns="{SVG_NS}" width="{canvas_w:.0f}" height="{canvas_h:.0f}" '
        f'viewBox="0 0 {canvas_w:.0f} {canvas_h:.0f}">'
    )
    svg_lines.append(build_sbgn_defs_xml())

    # Layer 1: Background
    svg_lines.append('  <g id="layer_background">')
    svg_lines.append(f'    <rect x="0" y="0" width="{canvas_w:.0f}" height="{canvas_h:.0f}" fill="#FFFFFF"/>')
    svg_lines.append("  </g>")

    # Layer 2: Title & Subtitle
    title_txt = str(spec.get("title", "Biological Mechanism & Signaling Pathway"))
    subtitle_txt = str(spec.get("subtitle", "")).strip()
    svg_lines.append('  <g id="layer_title">')
    svg_lines.append(
        f'    <text id="figure_title" x="28" y="34" font-family="{font_family}" '
        f'font-size="18" font-weight="bold" fill="#14202B">{html.escape(title_txt)}</text>'
    )
    if subtitle_txt:
        svg_lines.append(
            f'    <text id="figure_subtitle" x="28" y="56" font-family="{font_family}" '
            f'font-size="12" fill="#3D5266">{html.escape(subtitle_txt)}</text>'
        )
    svg_lines.append("  </g>")

    # Layer 3: Compartments (ordered back-to-front: extracellular, cytoplasm, organelles, nucleus, phenotype, plasma_membrane)
    occupied_rects: List[Tuple[float, float, float, float]] = []
    svg_lines.append('  <g id="layer_compartments">')
    draw_order = [
        "extracellular",
        "cytoplasm",
        "mitochondrion",
        "endoplasmic_reticulum",
        "golgi",
        "lysosome",
        "endosome",
        "nucleus",
        "phenotype",
        "plasma_membrane",
    ]
    for cname in draw_order:
        if cname not in comp_boxes:
            continue
        box = comp_boxes[cname]
        cdef = grammar["compartments"][cname]
        bx, by, bw, bh = box["x"], box["y"], box["w"], box["h"]
        svg_lines.append(f'    <g id="compartment_{cname}" data-compartment="{cname}">')
        if cname == "plasma_membrane":
            # Phospholipid bilayer strip + polar head circles
            svg_lines.append(
                f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                f'fill="{cdef["fill"]}" stroke="none"/>'
            )
            svg_lines.append(
                f'      <line x1="{bx:.1f}" y1="{by:.1f}" x2="{bx + bw:.1f}" y2="{by:.1f}" '
                f'stroke="{cdef["stroke"]}" stroke-width="2.0"/>'
            )
            svg_lines.append(
                f'      <line x1="{bx:.1f}" y1="{by + bh:.1f}" x2="{bx + bw:.1f}" y2="{by + bh:.1f}" '
                f'stroke="{cdef["stroke"]}" stroke-width="2.0"/>'
            )
            # Subtle polar head dots along bilayer (skipped behind receptor boxes)
            step = 18.0
            px = bx + 10.0
            while px < bx + bw - 10.0:
                blocked = any(
                    node_pos[nid]["x"] - 4 <= px <= node_pos[nid]["x"] + node_pos[nid]["w"] + 4
                    for nid in mem_nodes
                )
                if not blocked:
                    svg_lines.append(f'      <circle cx="{px:.1f}" cy="{by + 3.5:.1f}" r="2.6" fill="{cdef["head_fill"]}"/>')
                    svg_lines.append(f'      <circle cx="{px:.1f}" cy="{by + bh - 3.5:.1f}" r="2.6" fill="{cdef["head_fill"]}"/>')
                px += step
            # Compartment label badge on far left edge of membrane
            lbl_w = estimate_text_width(cdef["label"], 11.0) + 14.0
            svg_lines.append(
                f'      <rect x="{bx + 8:.1f}" y="{by + 2:.1f}" width="{lbl_w:.1f}" height="18" rx="4" '
                f'fill="#FFF8E8" stroke="{cdef["stroke"]}" stroke-width="1"/>'
            )
            svg_lines.append(
                f'      <text x="{bx + 15:.1f}" y="{by + 11:.1f}" dominant-baseline="central" '
                f'font-family="{font_family}" font-size="11" font-weight="bold" fill="{cdef["label_color"]}">'
                f'{html.escape(cdef["label"])}</text>'
            )
            occupied_rects.append((bx + 8, by + 2, bx + 8 + lbl_w, by + 20))
        elif cname == "nucleus":
            # Nuclear envelope: outer dashed membrane with pore gaps + subtle inner envelope
            svg_lines.append(
                f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="28" ry="28" '
                f'fill="{cdef["fill"]}" stroke="{cdef["stroke"]}" stroke-width="2.2" stroke-dasharray="{cdef["stroke_dasharray"]}"/>'
            )
            svg_lines.append(
                f'      <rect x="{bx + 5:.1f}" y="{by + 5:.1f}" width="{bw - 10:.1f}" height="{bh - 10:.1f}" rx="24" ry="24" '
                f'fill="none" stroke="{cdef["stroke"]}" stroke-width="1.0" stroke-dasharray="10,5"/>'
            )
            svg_lines.append(
                f'      <text x="{bx + 22:.1f}" y="{by + 22:.1f}" font-family="{font_family}" '
                f'font-size="12" font-weight="bold" fill="{cdef["label_color"]}">{html.escape(cdef["label"])}</text>'
            )
            occupied_rects.append((bx + 20, by + 10, bx + 110, by + 28))
        elif cname == "mitochondrion":
            svg_lines.append(
                f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="34" ry="34" '
                f'fill="{cdef["fill"]}" stroke="{cdef["stroke"]}" stroke-width="2.0"/>'
            )
            svg_lines.append(
                f'      <rect x="{bx + 6:.1f}" y="{by + 6:.1f}" width="{bw - 12:.1f}" height="{bh - 12:.1f}" rx="28" ry="28" '
                f'fill="none" stroke="{cdef["stroke"]}" stroke-width="1.2" stroke-dasharray="14,4"/>'
            )
            svg_lines.append(
                f'      <text x="{bx + 24:.1f}" y="{by + 22:.1f}" font-family="{font_family}" '
                f'font-size="12" font-weight="bold" fill="{cdef["label_color"]}">{html.escape(cdef["label"])}</text>'
            )
            occupied_rects.append((bx + 22, by + 10, bx + 145, by + 28))
        else:
            rx = 12 if cname in ("extracellular", "cytoplasm", "phenotype") else 22
            da = f' stroke-dasharray="{cdef["stroke_dasharray"]}"' if cdef["stroke_dasharray"] != "none" else ""
            svg_lines.append(
                f'      <rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="{rx}" ry="{rx}" '
                f'fill="{cdef["fill"]}" stroke="{cdef["stroke"]}" stroke-width="{cdef["stroke_width"]}"{da}/>'
            )
            svg_lines.append(
                f'      <text x="{bx + 14:.1f}" y="{by + 21:.1f}" font-family="{font_family}" '
                f'font-size="12" font-weight="bold" fill="{cdef["label_color"]}">{html.escape(cdef["label"])}</text>'
            )
            lw = estimate_text_width(cdef["label"], 12.0) + 12.0
            occupied_rects.append((bx + 12, by + 9, bx + 14 + lw, by + 27))
        svg_lines.append("    </g>")
    svg_lines.append("  </g>")

    # Pre-render entity groups first so we know all exact occupied node/badge rects before placing edge labels!
    entity_svg_blocks: List[str] = []
    for e in entities:
        esvg, eocc = render_entity_svg(
            e,
            node_pos[e["id"]],
            grammar,
            font_family,
            fill_override=node_fill_override[e["id"]],
            quant_badge_text=node_quant_label[e["id"]],
        )
        entity_svg_blocks.append(esvg)
        occupied_rects.extend(eocc)

    # Layer 4: Interactions (collision-free port fan-out + outer feedback channels + non-overlapping edge labels)
    # Count outgoing/incoming per side to fan ports out cleanly
    out_counts: Dict[str, List[str]] = defaultdict(list)
    in_counts: Dict[str, List[str]] = defaultdict(list)
    for edge, _ in resolved_edges:
        out_counts[edge["source"]].append(edge["id"])
        in_counts[edge["target"]].append(edge["id"])

    left_fb_lane = 0
    right_fb_lane = 0
    left_skip_lane = 0
    right_skip_lane = 0
    svg_lines.append('  <g id="layer_interactions">')
    for edge, st in resolved_edges:
        eid = edge["id"]
        u = node_pos[edge["source"]]
        v = node_pos[edge["target"]]
        is_feedback = bool(edge.get("feedback")) or (v["cy"] < u["cy"] - 25.0)
        same_row = abs(v["cy"] - u["cy"]) <= 25.0

        # Edge stroke width (quantitative weight mapping if enabled)
        sw = float(st["stroke_width"])
        if edge_w_field and isinstance(edge.get(edge_w_field), (int, float)):
            wval = max(0.0, min(1.0, float(edge[edge_w_field])))
            sw = edge_w_range[0] + (edge_w_range[1] - edge_w_range[0]) * wval

        # Port offset calculation
        oidx = out_counts[edge["source"]].index(eid)
        onum = len(out_counts[edge["source"]])
        iidx = in_counts[edge["target"]].index(eid)
        inum = len(in_counts[edge["target"]])
        ox_off = (oidx - (onum - 1) / 2.0) * min(22.0, u["w"] * 0.25)
        ix_off = (iidx - (inum - 1) / 2.0) * min(22.0, v["w"] * 0.25)

        pad_end = 5.0 if st["marker_family"] == "tbar" else 3.0
        pad_start = 4.0 if st["marker_start"] != "none" else 1.0

        if is_feedback:
            # Route cleanly along outer right (or left) feedback channel so it NEVER cuts across boxes!
            use_right = (u["cx"] + v["cx"]) / 2.0 >= center_x
            if use_right:
                right_fb_lane += 1
                chan_x = diagram_x + diagram_w - 22.0 - (right_fb_lane - 1) * 18.0
                p0 = (u["x"] + u["w"] + pad_start, u["cy"])
                p3 = (v["x"] + v["w"] + pad_end, v["cy"])
                p1 = (chan_x, u["cy"])
                p2 = (chan_x, v["cy"])
            else:
                left_fb_lane += 1
                chan_x = diagram_x + 22.0 + (left_fb_lane - 1) * 18.0
                p0 = (u["x"] - pad_start, u["cy"])
                p3 = (v["x"] - pad_end, v["cy"])
                p1 = (chan_x, u["cy"])
                p2 = (chan_x, v["cy"])
            d_path = f"M {p0[0]:.1f} {p0[1]:.1f} C {p1[0]:.1f} {p1[1]:.1f}, {p2[0]:.1f} {p2[1]:.1f}, {p3[0]:.1f} {p3[1]:.1f}"
        elif same_row:
            if v["cx"] >= u["cx"]:
                p0 = (u["x"] + u["w"] + pad_start, u["cy"])
                p3 = (v["x"] - pad_end, v["cy"])
            else:
                p0 = (u["x"] - pad_start, u["cy"])
                p3 = (v["x"] + v["w"] + pad_end, v["cy"])
            mx = (p0[0] + p3[0]) / 2.0
            p1 = (mx, p0[1])
            p2 = (mx, p3[1])
            d_path = f"M {p0[0]:.1f} {p0[1]:.1f} C {p1[0]:.1f} {p1[1]:.1f}, {p2[0]:.1f} {p2[1]:.1f}, {p3[0]:.1f} {p3[1]:.1f}"
        else:
            # Standard top-to-bottom signaling edge — detect if intervening nodes lie in its vertical path!
            cand_p0 = (u["cx"] + ox_off, u["y"] + u["h"] + pad_start)
            cand_p3 = (v["cx"] + ix_off, v["y"] - pad_end)
            y_lo = cand_p0[1] + 6.0
            y_hi = cand_p3[1] - 6.0
            obstacles: List[Dict[str, float]] = []
            for other_id, op in node_pos.items():
                if other_id in (edge["source"], edge["target"]):
                    continue
                if op["y"] + op["h"] > y_lo and op["y"] < y_hi:
                    # Interpolate x of direct line at obstacle center y
                    frac = (op["cy"] - cand_p0[1]) / max(1.0, (cand_p3[1] - cand_p0[1]))
                    line_x = cand_p0[0] + (cand_p3[0] - cand_p0[0]) * frac
                    if op["x"] - 14.0 <= line_x <= op["x"] + op["w"] + 14.0:
                        obstacles.append(op)

            if obstacles:
                # Route cleanly around the side of the obstacle stack via staggered bypass lane!
                min_ox = min(o["x"] for o in obstacles)
                max_ox = max(o["x"] + o["w"] for o in obstacles)
                go_right = (v["cx"] > u["cx"] + 10.0) or (
                    abs(v["cx"] - u["cx"]) <= 10.0 and right_skip_lane < left_skip_lane
                )
                if go_right:
                    right_skip_lane += 1
                    lane_x = min(diagram_x + diagram_w - 46.0, max_ox + 34.0 + (right_skip_lane - 1) * 20.0)
                    p0 = (u["x"] + u["w"] + pad_start, u["cy"] + 6.0)
                    p3 = (v["x"] + v["w"] + pad_end, v["cy"] - 6.0) if v["cx"] <= max_ox else (v["cx"] + ix_off, v["y"] - pad_end)
                    p1 = (lane_x, p0[1] + 18.0)
                    p2 = (lane_x, p3[1] - 18.0)
                else:
                    left_skip_lane += 1
                    lane_x = max(diagram_x + 46.0, min_ox - 34.0 - (left_skip_lane - 1) * 20.0)
                    p0 = (u["x"] - pad_start, u["cy"] + 6.0)
                    p3 = (v["x"] - pad_end, v["cy"] - 6.0) if v["cx"] >= min_ox else (v["cx"] + ix_off, v["y"] - pad_end)
                    p1 = (lane_x, p0[1] + 18.0)
                    p2 = (lane_x, p3[1] - 18.0)
                d_path = f"M {p0[0]:.1f} {p0[1]:.1f} C {p1[0]:.1f} {p1[1]:.1f}, {p2[0]:.1f} {p2[1]:.1f}, {p3[0]:.1f} {p3[1]:.1f}"
            else:
                p0, p3 = cand_p0, cand_p3
                dy = max(24.0, p3[1] - p0[1])
                p1 = (p0[0], p0[1] + dy * 0.45)
                p2 = (p3[0], p3[1] - dy * 0.45)
                d_path = f"M {p0[0]:.1f} {p0[1]:.1f} C {p1[0]:.1f} {p1[1]:.1f}, {p2[0]:.1f} {p2[1]:.1f}, {p3[0]:.1f} {p3[1]:.1f}"

        dash_attr = f' stroke-dasharray="{st["stroke_dasharray"]}"' if st["stroke_dasharray"] != "none" else ""
        ms_attr = f' marker-start="{st["marker_start"]}"' if st["marker_start"] != "none" else ""
        me_attr = f' marker-end="{st["marker_end"]}"' if st["marker_end"] != "none" else ""
        refs_attr = html.escape(",".join(edge.get("source_refs", [])))

        svg_lines.append(
            f'    <g id="edge_{html.escape(eid)}" data-edge-id="{html.escape(eid)}" '
            f'data-source="{html.escape(edge["source"])}" data-target="{html.escape(edge["target"])}" '
            f'data-type="{html.escape(st["resolved_type"])}" '
            f'data-polarity="{html.escape(st["resolved_polarity"])}" '
            f'data-evidence="{html.escape(st["resolved_evidence"])}" '
            f'data-refs="{refs_attr}">'
        )
        svg_lines.append(
            f'      <path id="path_{html.escape(eid)}" d="{d_path}" fill="none" '
            f'stroke="{st["stroke"]}" stroke-width="{sw:.2f}"{dash_attr}{ms_attr}{me_attr}/>'
        )

        # Collision-free edge label placement
        elabel = str(edge.get("label", "")).strip()
        if elabel:
            lw = estimate_text_width(elabel, 11.0) + 10.0
            lh = 17.0
            placed = None
            candidate_ts = (0.5, 0.38, 0.62, 0.28, 0.72)
            candidate_offs = ((0, 0), (14, 0), (-14, 0), (0, -12), (0, 12), (24, -8), (-24, 8))
            for t in candidate_ts:
                bx, by = eval_cubic(p0, p1, p2, p3, t)
                for dx, dy in candidate_offs:
                    lx, ly = bx + dx, by + dy
                    rect = (lx - lw / 2.0, ly - lh / 2.0, lx + lw / 2.0, ly + lh / 2.0)
                    if rect[0] < diagram_x + 4 or rect[2] > diagram_x + diagram_w - 4:
                        continue
                    if not any(rects_overlap(rect, occ, pad=2.0) for occ in occupied_rects):
                        placed = (lx, ly, rect)
                        break
                if placed:
                    break
            if placed is None:
                bx, by = eval_cubic(p0, p1, p2, p3, 0.5)
                rect = (bx - lw / 2.0, by - lh / 2.0, bx + lw / 2.0, by + lh / 2.0)
                placed = (bx, by, rect)
            lx, ly, rect = placed
            occupied_rects.append(rect)
            svg_lines.append(
                f'      <rect x="{rect[0]:.1f}" y="{rect[1]:.1f}" width="{lw:.1f}" height="{lh:.1f}" rx="4" ry="4" '
                f'fill="#FFFFFF" fill-opacity="0.94" stroke="#CBD7E3" stroke-width="0.9"/>'
            )
            svg_lines.append(
                f'      <text id="edgelabel_{html.escape(eid)}" x="{lx:.1f}" y="{ly:.1f}" '
                f'text-anchor="middle" dominant-baseline="central" font-family="{font_family}" '
                f'font-size="11" fill="#1F3245">{html.escape(elabel)}</text>'
            )

        svg_lines.append("    </g>")
    svg_lines.append("  </g>")

    # Layer 5: Entities (above edges so borders stay crisp)
    svg_lines.append('  <g id="layer_entities">')
    svg_lines.extend(entity_svg_blocks)
    svg_lines.append("  </g>")

    # Layer 6: Legend
    if show_legend:
        svg_lines.append('  <g id="layer_legend">')
        svg_lines.append(
            f'    <rect x="{legend_x:.1f}" y="{legend_y:.1f}" width="{legend_w:.1f}" height="{legend_h:.1f}" '
            f'rx="10" ry="10" fill="#F9FBFD" stroke="#BACAD9" stroke-width="1.4"/>'
        )
        svg_lines.extend(legend_parts)
        svg_lines.append("  </g>")

    # Layer 7: Annotations / Footer Provenance Banner
    svg_lines.append('  <g id="layer_annotations">')
    unc_count = len(spec.get("uncertainty", []))
    footer_txt = (
        f'Case: {spec.get("case_id", "[NOT_REPORTED]")} | '
        f'Entities: {len(entities)} | Interactions: {len(resolved_edges)} | '
        f'SBGN-aligned editable SVG'
        + (f' | Notes/Uncertainties: {unc_count}' if unc_count else "")
    )
    svg_lines.append(
        f'    <text id="figure_footer" x="28" y="{canvas_h - 12:.1f}" font-family="{font_family}" '
        f'font-size="11" fill="#3D5266">{html.escape(footer_txt)}</text>'
    )
    svg_lines.append("  </g>")
    svg_lines.append("</svg>")

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text("\n".join(svg_lines) + "\n", encoding="utf-8")

    # Build Provenance Ledger
    provenance = {
        "schema_version": "1.0.0",
        "generated_at": now_iso(),
        "case_id": spec.get("case_id", "[NOT_REPORTED]"),
        "svg_path": str(out_svg),
        "canvas": {"width": canvas_w, "height": canvas_h, "font_family": font_family},
        "compartments_rendered": list(comp_boxes.keys()),
        "entities": [
            {
                "id": e["id"],
                "label": e["label"],
                "kind": e.get("kind", "protein"),
                "compartment": e["compartment"],
                "ptms": e.get("ptms", []),
                "data": e.get("data", {}),
                "source_refs": e.get("source_refs", []),
                "grounded": bool(e.get("source_refs")),
            }
            for e in entities
        ],
        "interactions": [
            {
                "id": edge["id"],
                "source": edge["source"],
                "target": edge["target"],
                "type": st["resolved_type"],
                "polarity": st["resolved_polarity"],
                "evidence": st["resolved_evidence"],
                "marker_end": st["marker_end"],
                "stroke_dasharray": st["stroke_dasharray"],
                "label": edge.get("label", ""),
                "source_refs": edge.get("source_refs", []),
                "grounded": bool(edge.get("source_refs")),
            }
            for edge, st in resolved_edges
        ],
        "data_encoding": data_enc,
        "uncertainty": spec.get("uncertainty", []),
    }
    if out_provenance:
        out_provenance.parent.mkdir(parents=True, exist_ok=True)
        out_provenance.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if out_graph:
        graph_obj = {
            "schema_version": "1.0.0",
            "case_id": spec.get("case_id", "[NOT_REPORTED]"),
            "compartments": comp_boxes,
            "nodes": [{**e, "bbox": node_pos[e["id"]]} for e in entities],
            "edges": [
                {**edge, "resolved_style": st}
                for edge, st in resolved_edges
            ],
        }
        out_graph.parent.mkdir(parents=True, exist_ok=True)
        out_graph.write_text(json.dumps(graph_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if out_mermaid:
        mmd = ["flowchart TD"]
        for cname in draw_order:
            if cname not in by_comp or not by_comp[cname]:
                continue
            mmd.append(f'  subgraph {cname}["{grammar["compartments"][cname]["label"]}"]')
            for nid in by_comp[cname]:
                lbl = entity_by_id[nid]["label"]
                mmd.append(f'    {nid}["{lbl}"]')
            mmd.append("  end")
        for edge, st in resolved_edges:
            if st["marker_family"] == "tbar":
                arrow = "-.-x" if st["stroke_dasharray"] != "none" else "--x"
            elif st["stroke_dasharray"] != "none":
                arrow = "-.->"
            else:
                arrow = "-->"
            elbl = f'|"{edge["label"]}"|' if edge.get("label") else ""
            mmd.append(f'  {edge["source"]} {arrow}{elbl} {edge["target"]}')
        out_mermaid.parent.mkdir(parents=True, exist_ok=True)
        out_mermaid.write_text("\n".join(mmd) + "\n", encoding="utf-8")

    return provenance


# ---------------------------------------------------------------------------
# Mode C: Source-Preserving Surgical SVG Editor (--edit-svg --patch)
# ---------------------------------------------------------------------------

def ensure_defs_markers_on_root(root: ET.Element) -> List[str]:
    defs = None
    for child in root:
        if child.tag.split("}")[-1] == "defs":
            defs = child
            break
    if defs is None:
        defs = ET.Element(f"{{{SVG_NS}}}defs")
        root.insert(0, defs)

    existing_ids = {el.attrib.get("id") for el in defs.iter() if el.attrib.get("id")}
    template_defs = ET.fromstring(f'<svg xmlns="{SVG_NS}">{build_sbgn_defs_xml()}</svg>')[0]
    added: List[str] = []
    for marker in list(template_defs):
        mid = marker.attrib.get("id")
        if mid and mid not in existing_ids:
            defs.append(marker)
            added.append(mid)
    return added


def apply_surgical_svg_patch(in_svg: Path, patch_path: Path, out_svg: Path) -> Dict[str, Any]:
    """Surgically edit an existing SVG while preserving untouched layers, styling, and structure."""
    tree = ET.parse(str(in_svg))
    root = tree.getroot()
    patch_doc = json.loads(patch_path.read_text(encoding="utf-8"))
    ops = patch_doc.get("operations", patch_doc if isinstance(patch_doc, list) else [])

    change_records: List[Dict[str, Any]] = []

    def find_by_id(tid: str) -> Optional[ET.Element]:
        for el in root.iter():
            if el.attrib.get("id") == tid:
                return el
        return None

    def find_parent(target: ET.Element) -> Optional[ET.Element]:
        for el in root.iter():
            for ch in list(el):
                if ch is target:
                    return el
        return None

    for idx, op in enumerate(ops, start=1):
        action = str(op.get("op", "")).strip().lower()
        ref = op.get("source_ref", "")
        reason = op.get("reason", "")

        if action == "ensure_sbgn_markers":
            added = ensure_defs_markers_on_root(root)
            change_records.append({"seq": idx, "op": action, "added_markers": added, "reason": reason, "source_ref": ref, "applied": True})

        elif action == "rename_text":
            tid = op.get("target_id")
            match_txt = op.get("match_text")
            new_txt = str(op.get("new_text", ""))
            hit = None
            if tid:
                hit = find_by_id(tid)
            elif match_txt is not None:
                for el in root.iter():
                    if el.tag.split("}")[-1] == "text" and "".join(el.itertext()).strip() == match_txt:
                        hit = el
                        break
            if hit is not None:
                old_txt = "".join(hit.itertext()).strip()
                hit.text = new_txt
                for ch in list(hit):
                    hit.remove(ch)
                if op.get("font_style"):
                    hit.attrib["font-style"] = str(op["font_style"])
                change_records.append({
                    "seq": idx, "op": action, "target_id": hit.attrib.get("id", ""),
                    "before": old_txt, "after": new_txt, "reason": reason, "source_ref": ref, "applied": True,
                })
            else:
                change_records.append({"seq": idx, "op": action, "target_id": tid or match_txt, "applied": False, "error": "target_not_found"})

        elif action == "set_attr":
            tid = str(op.get("target_id", ""))
            attrs = op.get("attrs", {})
            hit = find_by_id(tid)
            if hit is not None:
                # Auto-ensure SBGN markers if setting marker-end / marker-start to a standard url(#...)
                if any("tbar" in str(v) or "arrow-" in str(v) or "dot-bind" in str(v) for v in attrs.values()):
                    ensure_defs_markers_on_root(root)
                before = {k: hit.attrib.get(k) for k in attrs}
                for k, v in attrs.items():
                    if v is None:
                        hit.attrib.pop(k, None)
                    else:
                        hit.attrib[k] = str(v)
                change_records.append({
                    "seq": idx, "op": action, "target_id": tid,
                    "before": before, "after": attrs, "reason": reason, "source_ref": ref, "applied": True,
                })
            else:
                change_records.append({"seq": idx, "op": action, "target_id": tid, "applied": False, "error": "target_not_found"})

        elif action == "translate_element":
            tid = str(op.get("target_id", ""))
            dx = float(op.get("dx", 0.0))
            dy = float(op.get("dy", 0.0))
            hit = find_by_id(tid)
            if hit is not None:
                old_tr = hit.attrib.get("transform", "")
                new_tr = f"{old_tr} translate({dx:.1f},{dy:.1f})".strip()
                hit.attrib["transform"] = new_tr
                change_records.append({
                    "seq": idx, "op": action, "target_id": tid,
                    "before": old_tr, "after": new_tr, "reason": reason, "source_ref": ref, "applied": True,
                })
            else:
                change_records.append({"seq": idx, "op": action, "target_id": tid, "applied": False, "error": "target_not_found"})

        elif action == "add_ptm_badge":
            parent_id = op.get("parent_id", "layer_entities")
            parent = find_by_id(parent_id) or root
            bx = float(op.get("x", 100.0))
            by = float(op.get("y", 100.0))
            btxt = str(op.get("text", "+P"))
            bfill = str(op.get("fill", "#B44B00"))
            bid = str(op.get("badge_id", f"badge_patch_{idx}"))
            g = ET.SubElement(parent, f"{{{SVG_NS}}}g", {"id": bid, "data-ptm": btxt, "data-refs": str(ref)})
            ET.SubElement(g, f"{{{SVG_NS}}}rect", {
                "x": f"{bx:.1f}", "y": f"{by:.1f}", "width": "30", "height": "18", "rx": "9", "ry": "9",
                "fill": bfill, "stroke": "#FFFFFF", "stroke-width": "1.2",
            })
            t = ET.SubElement(g, f"{{{SVG_NS}}}text", {
                "x": f"{bx + 15:.1f}", "y": f"{by + 9:.1f}", "text-anchor": "middle",
                "dominant-baseline": "central", "font-family": "Arial, DejaVu Sans, sans-serif",
                "font-size": "11", "font-weight": "bold", "fill": "#FFFFFF",
            })
            t.text = btxt
            change_records.append({
                "seq": idx, "op": action, "badge_id": bid, "parent_id": parent_id,
                "text": btxt, "reason": reason, "source_ref": ref, "applied": True,
            })

        elif action == "remove_element":
            tid = str(op.get("target_id", ""))
            hit = find_by_id(tid)
            parent = find_parent(hit) if hit is not None else None
            if hit is not None and parent is not None:
                parent.remove(hit)
                change_records.append({"seq": idx, "op": action, "target_id": tid, "reason": reason, "source_ref": ref, "applied": True})
            else:
                change_records.append({"seq": idx, "op": action, "target_id": tid, "applied": False, "error": "target_not_found"})
        else:
            change_records.append({"seq": idx, "op": action, "applied": False, "error": f"unsupported_op:{action}"})

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    xml_str = ET.tostring(root, encoding="unicode")
    out_svg.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + xml_str + "\n", encoding="utf-8")
    return {"in_svg": str(in_svg), "out_svg": str(out_svg), "changes_applied": sum(1 for c in change_records if c.get("applied")), "change_records": change_records}


# ---------------------------------------------------------------------------
# Multi-Backend 300-DPI PNG & Vector PDF Renderer (with matplotlib SVG-DOM)
# ---------------------------------------------------------------------------

def _parse_svg_path(d: str) -> Tuple[List[Tuple[float, float]], List[int], Optional[Tuple[float, float, float, float]], Optional[Tuple[float, float, float, float]]]:
    """Parse SVG path d string (M,m,L,l,H,h,V,v,C,c,Q,q,Z,z) into matplotlib Path verts/codes
    plus exact start/end tangent vectors for crisp arrowhead & T-bar rendering."""
    from matplotlib.path import Path as MplPath  # type: ignore

    tokens = re.findall(r"[MmLlHhVvCcQqZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    verts: List[Tuple[float, float]] = []
    codes: List[int] = []
    idx = 0
    cmd = ""
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    first_seg: Optional[Tuple[float, float, float, float]] = None
    last_seg: Optional[Tuple[float, float, float, float]] = None

    def next_f() -> float:
        nonlocal idx
        v = float(tokens[idx])
        idx += 1
        return v

    while idx < len(tokens):
        if re.match(r"^[A-Za-z]$", tokens[idx]):
            cmd = tokens[idx]
            idx += 1
        if cmd in ("M", "m"):
            x, y = next_f(), next_f()
            if cmd == "m":
                x, y = cx + x, cy + y
            cx, cy = x, y
            sx, sy = x, y
            verts.append((cx, cy))
            codes.append(MplPath.MOVETO)
            cmd = "L" if cmd == "M" else "l"
        elif cmd in ("L", "l"):
            x, y = next_f(), next_f()
            if cmd == "l":
                x, y = cx + x, cy + y
            if first_seg is None:
                first_seg = (cx, cy, x, y)
            last_seg = (cx, cy, x, y)
            cx, cy = x, y
            verts.append((cx, cy))
            codes.append(MplPath.LINETO)
        elif cmd in ("H", "h"):
            x = next_f()
            if cmd == "h":
                x = cx + x
            if first_seg is None:
                first_seg = (cx, cy, x, cy)
            last_seg = (cx, cy, x, cy)
            cx = x
            verts.append((cx, cy))
            codes.append(MplPath.LINETO)
        elif cmd in ("V", "v"):
            y = next_f()
            if cmd == "v":
                y = cy + y
            if first_seg is None:
                first_seg = (cx, cy, cx, y)
            last_seg = (cx, cy, cx, y)
            cy = y
            verts.append((cx, cy))
            codes.append(MplPath.LINETO)
        elif cmd in ("C", "c"):
            x1, y1, x2, y2, x3, y3 = next_f(), next_f(), next_f(), next_f(), next_f(), next_f()
            if cmd == "c":
                x1, y1 = cx + x1, cy + y1
                x2, y2 = cx + x2, cy + y2
                x3, y3 = cx + x3, cy + y3
            if first_seg is None:
                first_seg = (cx, cy, x1, y1)
            last_seg = (x2, y2, x3, y3)
            verts.extend([(x1, y1), (x2, y2), (x3, y3)])
            codes.extend([MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4])
            cx, cy = x3, y3
        elif cmd in ("Q", "q"):
            x1, y1, x2, y2 = next_f(), next_f(), next_f(), next_f()
            if cmd == "q":
                x1, y1 = cx + x1, cy + y1
                x2, y2 = cx + x2, cy + y2
            if first_seg is None:
                first_seg = (cx, cy, x1, y1)
            last_seg = (x1, y1, x2, y2)
            verts.extend([(x1, y1), (x2, y2)])
            codes.extend([MplPath.CURVE3, MplPath.CURVE3])
            cx, cy = x2, y2
        elif cmd in ("Z", "z"):
            verts.append((sx, sy))
            codes.append(MplPath.CLOSEPOLY)
            cx, cy = sx, sy
            cmd = ""
        else:
            idx += 1
    return verts, codes, first_seg, last_seg


def _draw_mpl_marker(ax: Any, marker_url: str, x_from: float, y_from: float, x_to: float, y_to: float, stroke: str, is_start: bool = False) -> None:
    """Render crisp SBGN arrowheads, T-bars, binding dots, and uncertain diamonds in matplotlib."""
    from matplotlib.patches import Circle, Polygon  # type: ignore
    from matplotlib.lines import Line2D  # type: ignore

    m = re.search(r"#([A-Za-z0-9_-]+)", marker_url or "")
    if not m:
        return
    mid = m.group(1).lower()
    dx, dy = (x_from - x_to, y_from - y_to) if is_start else (x_to - x_from, y_to - y_from)
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux  # perpendicular unit vector
    tip_x, tip_y = (x_from, y_from) if is_start else (x_to, y_to)

    if "tbar" in mid or "inhibit" in mid or "blunt" in mid:
        half = 7.2
        col = "#B83B40" if "hypo" in mid else "#B42329"
        ax.add_line(Line2D(
            [tip_x - px * half, tip_x + px * half],
            [tip_y - py * half, tip_y + py * half],
            color=col,
            linewidth=2.4,
            solid_capstyle="butt",
            zorder=8,
        ))
    elif "dot" in mid or "bind" in mid and "arrow" not in mid:
        ax.add_patch(Circle((tip_x, tip_y), radius=3.5, facecolor="#395675", edgecolor="#FFFFFF", linewidth=0.9, zorder=8))
    elif "diamond" in mid or "uncertain" in mid:
        r = 5.0
        pts = [
            (tip_x + ux * r, tip_y + uy * r),
            (tip_x + px * r, tip_y + py * r),
            (tip_x - ux * r, tip_y - uy * r),
            (tip_x - px * r, tip_y - py * r),
        ]
        ax.add_patch(Polygon(pts, closed=True, facecolor="#FFFFFF", edgecolor="#5B6570", linewidth=1.4, zorder=8))
    else:
        # Sharp triangle arrowhead
        alen = 9.5
        awid = 4.2
        bx, by = tip_x - ux * alen, tip_y - uy * alen
        pts = [(tip_x, tip_y), (bx + px * awid, by + py * awid), (bx - px * awid, by - py * awid)]
        if "hypo" in mid:
            ax.add_patch(Polygon(pts, closed=True, facecolor="#FFFFFF", edgecolor=stroke or "#247364", linewidth=1.4, zorder=8))
        else:
            ax.add_patch(Polygon(pts, closed=True, facecolor=stroke or "#006650", edgecolor="none", zorder=8))


def render_svg_via_matplotlib(svg_path: Path, out_png: Optional[Path], out_pdf: Optional[Path], dpi: int = 300) -> Dict[str, Any]:
    """Built-in high-fidelity matplotlib SVG-DOM vector renderer (outputs 300-DPI PNG + vector PDF)."""
    import matplotlib  # type: ignore

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore
    from matplotlib.patches import Circle, Ellipse, FancyBboxPatch, PathPatch, Polygon  # type: ignore
    from matplotlib.path import Path as MplPath  # type: ignore
    from matplotlib.lines import Line2D  # type: ignore
    from matplotlib import font_manager  # type: ignore

    tree = ET.parse(str(svg_path))
    root = tree.getroot()
    vb = root.attrib.get("viewBox", "")
    if vb:
        nums = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        vx, vy, vw, vh = nums[0], nums[1], nums[2], nums[3]
    else:
        vx, vy = 0.0, 0.0
        vw = float(re.sub(r"[^0-9.]", "", root.attrib.get("width", "1000")) or 1000)
        vh = float(re.sub(r"[^0-9.]", "", root.attrib.get("height", "700")) or 700)

    # Pick available Latin + CJK font families
    avail_fonts = {f.name for f in font_manager.fontManager.ttflist}
    latin_pick = next((f for f in ("Arial", "DejaVu Sans", "Liberation Sans", "Helvetica", "Calibri") if f in avail_fonts), "DejaVu Sans")
    cjk_pick = next((f for f in ("Microsoft YaHei", "Noto Sans CJK SC", "SimHei", "WenQuanYi Zen Hei", "DengXian") if f in avail_fonts), latin_pick)

    fig = plt.figure(figsize=(vw / 96.0, vh / 96.0), dpi=96)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(vx, vx + vw)
    ax.set_ylim(vy + vh, vy)
    ax.axis("off")

    z_counter = [1.0]

    def parse_translate(tr: str) -> Tuple[float, float]:
        tx, ty = 0.0, 0.0
        for m in re.finditer(r"translate\(\s*([-+]?[0-9.]+)(?:[\s,]+([-+]?[0-9.]+))?\s*\)", tr or ""):
            tx += float(m.group(1))
            ty += float(m.group(2) or 0.0)
        return tx, ty

    def parse_dash(da: str) -> Any:
        if not da or da == "none":
            return "solid"
        nums = [float(x) for x in re.split(r"[\s,]+", da.strip()) if x]
        if len(nums) >= 2:
            return (0, tuple(nums))
        return "dashed"

    def walk(elem: ET.Element, ox: float, oy: float) -> None:
        tag = elem.tag.split("}")[-1]
        if tag == "defs":
            return
        tx, ty = parse_translate(elem.attrib.get("transform", ""))
        nx, ny = ox + tx, oy + ty

        if tag in ("svg", "g"):
            for ch in elem:
                walk(ch, nx, ny)
            return

        z_counter[0] += 0.01
        z = z_counter[0]
        fill = elem.attrib.get("fill", "none")
        stroke = elem.attrib.get("stroke", "none")
        sw = float(elem.attrib.get("stroke-width", "1.0")) * 0.78
        fop = float(elem.attrib.get("fill-opacity", elem.attrib.get("opacity", "1.0")))
        ls = parse_dash(elem.attrib.get("stroke-dasharray", "none"))
        fc = "none" if fill in ("none", "") else fill
        ec = "none" if stroke in ("none", "") else stroke

        if tag == "rect":
            x = float(elem.attrib.get("x", 0)) + nx
            y = float(elem.attrib.get("y", 0)) + ny
            w = float(elem.attrib.get("width", 0))
            h = float(elem.attrib.get("height", 0))
            rx = float(elem.attrib.get("rx", 0))
            if rx > 0.5:
                r = min(rx, w / 2.0, h / 2.0)
                patch = FancyBboxPatch(
                    (x, y), w, h,
                    boxstyle=f"round,pad=0,rounding_size={r}",
                    facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0,
                    linestyle=ls, alpha=fop, zorder=z,
                )
            else:
                from matplotlib.patches import Rectangle  # type: ignore

                patch = Rectangle(
                    (x, y), w, h,
                    facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0,
                    linestyle=ls, alpha=fop, zorder=z,
                )
            ax.add_patch(patch)

        elif tag == "circle":
            cx = float(elem.attrib.get("cx", 0)) + nx
            cy = float(elem.attrib.get("cy", 0)) + ny
            r = float(elem.attrib.get("r", 0))
            ax.add_patch(Circle((cx, cy), r, facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0, alpha=fop, zorder=z))

        elif tag == "ellipse":
            cx = float(elem.attrib.get("cx", 0)) + nx
            cy = float(elem.attrib.get("cy", 0)) + ny
            rx = float(elem.attrib.get("rx", 0))
            ry = float(elem.attrib.get("ry", 0))
            ax.add_patch(Ellipse((cx, cy), rx * 2, ry * 2, facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0, linestyle=ls, alpha=fop, zorder=z))

        elif tag == "polygon":
            pts_raw = [float(v) for v in re.split(r"[\s,]+", elem.attrib.get("points", "").strip()) if v]
            pts = [(pts_raw[i] + nx, pts_raw[i + 1] + ny) for i in range(0, len(pts_raw) - 1, 2)]
            if pts:
                ax.add_patch(Polygon(pts, closed=True, facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0, linestyle=ls, alpha=fop, zorder=z))

        elif tag == "line":
            x1 = float(elem.attrib.get("x1", 0)) + nx
            y1 = float(elem.attrib.get("y1", 0)) + ny
            x2 = float(elem.attrib.get("x2", 0)) + nx
            y2 = float(elem.attrib.get("y2", 0)) + ny
            if ec != "none":
                ax.add_line(Line2D([x1, x2], [y1, y2], color=ec, linewidth=sw, linestyle=ls, zorder=z))
            if elem.attrib.get("marker-start"):
                _draw_mpl_marker(ax, elem.attrib["marker-start"], x1, y1, x2, y2, ec, is_start=True)
            if elem.attrib.get("marker-end"):
                _draw_mpl_marker(ax, elem.attrib["marker-end"], x1, y1, x2, y2, ec, is_start=False)

        elif tag == "path":
            d = elem.attrib.get("d", "")
            verts, codes, fseg, lseg = _parse_svg_path(d)
            if verts:
                verts_t = [(px + nx, py + ny) for px, py in verts]
                mp = MplPath(verts_t, codes)
                ax.add_patch(PathPatch(mp, facecolor=fc, edgecolor=ec, linewidth=sw if ec != "none" else 0, linestyle=ls, zorder=z))
                if fseg and elem.attrib.get("marker-start"):
                    _draw_mpl_marker(ax, elem.attrib["marker-start"], fseg[0] + nx, fseg[1] + ny, fseg[2] + nx, fseg[3] + ny, ec, is_start=True)
                if lseg and elem.attrib.get("marker-end"):
                    _draw_mpl_marker(ax, elem.attrib["marker-end"], lseg[0] + nx, lseg[1] + ny, lseg[2] + nx, lseg[3] + ny, ec, is_start=False)

        elif tag == "text":
            txt = "".join(elem.itertext())
            if not txt.strip():
                return
            x = float(elem.attrib.get("x", 0)) + nx
            y = float(elem.attrib.get("y", 0)) + ny
            fs_px = float(re.sub(r"[^0-9.]", "", elem.attrib.get("font-size", "12")) or 12)
            fs_pt = fs_px * 72.0 / 96.0
            anchor = elem.attrib.get("text-anchor", "start")
            ha = {"middle": "center", "end": "right"}.get(anchor, "left")
            db = elem.attrib.get("dominant-baseline", "auto")
            va = "center" if db in ("central", "middle") else "baseline"
            fw = elem.attrib.get("font-weight", "normal")
            fst = elem.attrib.get("font-style", "normal")
            col = elem.attrib.get("fill", "#14202B")
            fam = cjk_pick if has_cjk(txt) else latin_pick
            ax.text(
                x, y, txt,
                ha=ha, va=va, fontsize=fs_pt, fontweight=fw, fontstyle=fst,
                color=col, family=fam, zorder=z + 5.0,
            )

    walk(root, 0.0, 0.0)

    meta: Dict[str, Any] = {"backend": "matplotlib_svg_dom", "dpi": dpi, "font_latin": latin_pick, "font_cjk": cjk_pick}
    if out_png:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(out_png), format="png", dpi=dpi)
        meta["png"] = verify_png_header(out_png)
    if out_pdf:
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(str(out_pdf), format="pdf")
        meta["pdf"] = verify_pdf_header(out_pdf)
    plt.close(fig)
    return meta


def verify_png_header(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    raw = path.read_bytes()
    ok_sig = raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24
    w, h = (struct.unpack(">II", raw[16:24]) if ok_sig else (0, 0))
    return {"exists": True, "valid_magic": ok_sig, "width_px": w, "height_px": h, "size_bytes": len(raw)}


def verify_pdf_header(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    raw = path.read_bytes()
    return {"exists": True, "valid_magic": raw.startswith(b"%PDF-"), "size_bytes": len(raw)}


def render_previews(svg_path: Path, out_png: Optional[Path], out_pdf: Optional[Path], dpi: int = 300) -> Dict[str, Any]:
    """Multi-backend SVG -> 300-DPI PNG & vector PDF renderer with graceful fallback."""
    errors: List[str] = []

    # Backend 1: rsvg-convert (native librsvg)
    if shutil.which("rsvg-convert"):
        try:
            meta: Dict[str, Any] = {"backend": "rsvg-convert", "dpi": dpi}
            if out_png:
                out_png.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["rsvg-convert", "-d", str(dpi), "-p", str(dpi), "-f", "png", "-o", str(out_png), str(svg_path)], check=True, timeout=60)
                meta["png"] = verify_png_header(out_png)
            if out_pdf:
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["rsvg-convert", "-f", "pdf", "-o", str(out_pdf), str(svg_path)], check=True, timeout=60)
                meta["pdf"] = verify_pdf_header(out_pdf)
            return meta
        except Exception as exc:
            errors.append(f"rsvg-convert: {exc}")

    # Backend 2: inkscape
    if shutil.which("inkscape"):
        try:
            meta = {"backend": "inkscape", "dpi": dpi}
            if out_png:
                out_png.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["inkscape", str(svg_path), "--export-type=png", f"--export-dpi={dpi}", f"--export-filename={out_png}"], check=True, timeout=90)
                meta["png"] = verify_png_header(out_png)
            if out_pdf:
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["inkscape", str(svg_path), "--export-type=pdf", f"--export-filename={out_pdf}"], check=True, timeout=90)
                meta["pdf"] = verify_pdf_header(out_pdf)
            return meta
        except Exception as exc:
            errors.append(f"inkscape: {exc}")

    # Backend 3: cairosvg
    if importlib.util.find_spec("cairosvg"):
        try:
            import cairosvg  # type: ignore

            meta = {"backend": "cairosvg", "dpi": dpi}
            if out_png:
                out_png.parent.mkdir(parents=True, exist_ok=True)
                cairosvg.svg2png(url=str(svg_path), write_to=str(out_png), dpi=dpi)
                meta["png"] = verify_png_header(out_png)
            if out_pdf:
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                cairosvg.svg2pdf(url=str(svg_path), write_to=str(out_pdf))
                meta["pdf"] = verify_pdf_header(out_pdf)
            return meta
        except Exception as exc:
            errors.append(f"cairosvg: {exc}")

    # Backend 4: Built-in high-fidelity matplotlib SVG-DOM vector renderer
    if importlib.util.find_spec("matplotlib"):
        try:
            return render_svg_via_matplotlib(svg_path, out_png, out_pdf, dpi=dpi)
        except Exception as exc:
            errors.append(f"matplotlib_svg_dom: {exc}")

    return {"backend": "unavailable", "errors": errors}


# ---------------------------------------------------------------------------
# Harbor Stage-2 Early Checkpoint & Final result.json Helper
# ---------------------------------------------------------------------------

def write_result_checkpoint(
    result_path: Path,
    case_json_path: Optional[Path],
    svg_path: Path,
    png_path: Optional[Path],
    pdf_path: Optional[Path],
    provenance_path: Optional[Path],
    render_meta: Dict[str, Any],
    change_records: List[Dict[str, Any]],
    uncertainty: List[str],
    status: str = "in_progress_checkpoint",
) -> Dict[str, Any]:
    case_data: Dict[str, Any] = {}
    if case_json_path and case_json_path.is_file():
        case_data = json.loads(case_json_path.read_text(encoding="utf-8"))

    case_id = case_data.get("case_id", "[NOT_REPORTED]")
    contract = case_data.get("output_contract", {})

    prov_sources: List[str] = []
    if provenance_path and provenance_path.is_file():
        prov = json.loads(provenance_path.read_text(encoding="utf-8"))
        refs_set: Set[str] = set()
        for e in prov.get("entities", []):
            refs_set.update(e.get("source_refs", []))
        for i in prov.get("interactions", []):
            refs_set.update(i.get("source_refs", []))
        prov_sources = sorted(refs_set)

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "generated_at": now_iso(),
        "editable_source": {
            "path": str(svg_path),
            "format": "svg",
            "layered_editable": True,
        },
        "exports": {
            "svg": str(svg_path),
            "png": str(png_path) if png_path and png_path.is_file() else None,
            "pdf": str(pdf_path) if pdf_path and pdf_path.is_file() else None,
            "provenance": str(provenance_path) if provenance_path and provenance_path.is_file() else None,
            "render_info": render_meta,
        },
        "sources": prov_sources,
        "uncertainty": uncertainty,
        "change_records": change_records,
    }

    # Ensure EVERY key declared in output_contract is present in result.json
    required_keys: List[str] = []
    if isinstance(contract, dict):
        if isinstance(contract.get("required_fields"), list):
            required_keys.extend(str(k) for k in contract["required_fields"])
        elif isinstance(contract.get("fields"), list):
            required_keys.extend(str(k) for k in contract["fields"])
        else:
            for k in contract.keys():
                if k not in ("description", "notes", "format"):
                    required_keys.append(str(k))
    elif isinstance(contract, list):
        required_keys.extend(str(k) for k in contract)

    defaults_map: Dict[str, Any] = {
        "svg_path": str(svg_path),
        "editable_svg": str(svg_path),
        "png_path": str(png_path) if png_path else None,
        "pdf_path": str(pdf_path) if pdf_path else None,
        "provenance_path": str(provenance_path) if provenance_path else None,
        "figure_files": [str(p) for p in (svg_path, png_path, pdf_path) if p and p.is_file()],
        "summary": f"Compiled editable biological pathway SVG ({svg_path.name}) with real PNG/PDF previews and source provenance.",
    }
    for rk in required_keys:
        if rk not in payload:
            payload[rk] = defaults_map.get(rk, payload["exports"])

    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Script 2: SBGN biological pathway SVG compiler, surgical SVG editor, and 300-DPI PNG/PDF renderer."
    )
    ap.add_argument("--scaffold", default="", help="Path to pathway_source_index.json to scaffold a starter pathway_spec.json")
    ap.add_argument("--out-spec", default="", help="Output path for scaffolded pathway_spec.json")
    ap.add_argument("--spec", default="", help="Input declarative pathway_spec.json to compile")
    ap.add_argument("--edit-svg", default="", help="Existing SVG file for source-preserving surgical editing")
    ap.add_argument("--patch", default="", help="JSON patch specification for --edit-svg mode")
    ap.add_argument("--out-svg", default="", help="Output editable layered SVG path (e.g. /app/output/bio_pathway.svg)")
    ap.add_argument("--out-png", default="", help="Output 300-DPI PNG preview path (e.g. /app/output/bio_pathway.png)")
    ap.add_argument("--out-pdf", default="", help="Output vector PDF preview path (e.g. /app/output/bio_pathway.pdf)")
    ap.add_argument("--out-provenance", default="", help="Output provenance ledger JSON path (e.g. /app/output/pathway_provenance.json)")
    ap.add_argument("--out-graph", default="", help="Optional structured pathway_graph.json output path")
    ap.add_argument("--out-mermaid", default="", help="Optional Mermaid mirror output path")
    ap.add_argument("--dpi", type=int, default=300, help="Raster preview DPI (default: 300)")
    ap.add_argument("--grammar", default="", help="Optional custom sbgn_visual_grammar.json path")
    ap.add_argument("--case-json", default="", help="Optional /input/case.json for --init-checkpoint")
    ap.add_argument("--init-checkpoint", default="", help="Optional /app/output/result.json checkpoint output path")
    ap.add_argument("--status", default="in_progress_checkpoint", help="Status value written when using --init-checkpoint")
    args = ap.parse_args()

    if args.scaffold:
        if not args.out_spec:
            print("ERROR: --out-spec is required with --scaffold", file=sys.stderr)
            sys.exit(2)
        spec = scaffold_spec_from_index(Path(args.scaffold), Path(args.out_spec))
        print(json.dumps({
            "status": "ok",
            "mode": "scaffold",
            "out_spec": args.out_spec,
            "entities": len(spec["entities"]),
            "interactions": len(spec["interactions"]),
        }, ensure_ascii=False))
        return

    if not args.out_svg:
        print("ERROR: --out-svg is required for compile or edit mode", file=sys.stderr)
        sys.exit(2)

    out_svg = Path(args.out_svg)
    out_png = Path(args.out_png) if args.out_png else None
    out_pdf = Path(args.out_pdf) if args.out_pdf else None
    out_prov = Path(args.out_provenance) if args.out_provenance else None
    out_graph = Path(args.out_graph) if args.out_graph else None
    out_mmd = Path(args.out_mermaid) if args.out_mermaid else None

    change_records: List[Dict[str, Any]] = []
    uncertainty: List[str] = []

    if args.edit_svg:
        if not args.patch:
            print("ERROR: --patch is required with --edit-svg", file=sys.stderr)
            sys.exit(2)
        edit_res = apply_surgical_svg_patch(Path(args.edit_svg), Path(args.patch), out_svg)
        change_records = edit_res["change_records"]
        if out_prov:
            out_prov.parent.mkdir(parents=True, exist_ok=True)
            out_prov.write_text(json.dumps({
                "schema_version": "1.0.0",
                "generated_at": now_iso(),
                "mode": "source_preserving_svg_edit",
                "source_svg": args.edit_svg,
                "out_svg": str(out_svg),
                "change_records": change_records,
            }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif args.spec:
        grammar = load_grammar(Path(args.grammar) if args.grammar else None)
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        prov = compile_pathway(spec, grammar, out_svg, out_prov, out_graph, out_mmd)
        uncertainty = list(prov.get("uncertainty", []))
        change_records = [{
            "seq": 1,
            "op": "compile_sbgn_pathway",
            "spec": args.spec,
            "entities": len(prov["entities"]),
            "interactions": len(prov["interactions"]),
            "timestamp": now_iso(),
        }]
    else:
        print("ERROR: supply either --spec, --edit-svg, or --scaffold", file=sys.stderr)
        sys.exit(2)

    render_meta: Dict[str, Any] = {}
    if out_png or out_pdf:
        render_meta = render_previews(out_svg, out_png, out_pdf, dpi=args.dpi)

    if args.init_checkpoint:
        write_result_checkpoint(
            result_path=Path(args.init_checkpoint),
            case_json_path=Path(args.case_json) if args.case_json else None,
            svg_path=out_svg,
            png_path=out_png,
            pdf_path=out_pdf,
            provenance_path=out_prov,
            render_meta=render_meta,
            change_records=change_records,
            uncertainty=uncertainty,
            status=args.status,
        )

    print(json.dumps({
        "status": "ok",
        "out_svg": str(out_svg),
        "out_png": str(out_png) if out_png else None,
        "out_pdf": str(out_pdf) if out_pdf else None,
        "out_provenance": str(out_prov) if out_prov else None,
        "render_meta": render_meta,
        "changes_count": len(change_records),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
