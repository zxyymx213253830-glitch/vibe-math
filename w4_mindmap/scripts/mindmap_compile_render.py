#!/usr/bin/env python3
"""Deterministic Academic Mindmap Compiler, Zero-Overlap Layout Engine & Multi-Format Renderer.

Capabilities:
1. --scaffold: Generates a provenance-anchored starter mindmap_spec.json from mindmap_source_index.json.
2. Compile & Layout: Runs deterministic CJK-aware text wrapping and mathematically guaranteed
   zero-overlap tree layout (radial balanced left/right OR left-to-right orthogonal tree)
   with colorblind-safe WCAG-AA/AAA palettes (Okabe-Ito / Paul Tol).
3. Multi-Format Editable Exports:
   - mindmap.json  (canonical provenance-rich tree + cross-links + layout coordinates)
   - mindmap.md    (clean Markmap-compatible hierarchical Markdown + provenance appendix)
   - mindmap.mmd   (valid Mermaid mindmap or flowchart LR syntax)
   - mindmap.opml  (valid OPML 2.0 XML importable into XMind/MindNode/FreeMind)
   - mindmap.svg   (editable layered vector SVG with semantic <g> branch/node groups)
4. Real Rendered Previews:
   - mindmap.png & mindmap.pdf via cairosvg -> rsvg-convert -> inkscape -> matplotlib -> pure-Python fallback.
5. --init-checkpoint: Writes/updates an honest Harbor /app/output/result.json checkpoint early.
"""

import argparse
import datetime
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zlib
from typing import Any, Dict, List, Optional, Tuple


PALETTES: Dict[str, Dict[str, Any]] = {
    "okabe_ito": {
        "name": "Okabe-Ito Colorblind-Safe",
        "root": {"fill": "#1B2A4A", "stroke": "#0F1A30", "text": "#FFFFFF", "badge": "#DCE8FA"},
        "branches": [
            {"name": "Blue", "stroke": "#0072B2", "fill": "#EBF5FB", "text": "#0B2545", "badge": "#1E4E79"},
            {"name": "Vermilion", "stroke": "#C84B11", "fill": "#FDF0EA", "text": "#3B1506", "badge": "#7C2D12"},
            {"name": "BluishGreen", "stroke": "#007F5F", "fill": "#E8F7F2", "text": "#072E24", "badge": "#065F46"},
            {"name": "ReddishPurple", "stroke": "#A83E79", "fill": "#FAEEF5", "text": "#3A1128", "badge": "#701A4B"},
            {"name": "Ochre", "stroke": "#9A6700", "fill": "#FDF6E7", "text": "#382400", "badge": "#6B4700"},
            {"name": "SkyTeal", "stroke": "#1B78A6", "fill": "#ECF6FB", "text": "#0A2A3B", "badge": "#155E75"},
        ],
        "special": {
            "not_reported": {"stroke": "#B45309", "fill": "#FEF3C7", "text": "#451A03", "badge": "#78350F"},
            "conflict": {"stroke": "#B91C1C", "fill": "#FEE2E2", "text": "#450A0A", "badge": "#7F1D1D"},
        },
        "cross_link": "#475569",
    },
    "tol_muted": {
        "name": "Paul Tol Muted Colorblind-Safe",
        "root": {"fill": "#222255", "stroke": "#111133", "text": "#FFFFFF", "badge": "#E0E7FF"},
        "branches": [
            {"name": "Indigo", "stroke": "#332288", "fill": "#EFEFF9", "text": "#1A1247", "badge": "#332288"},
            {"name": "Teal", "stroke": "#117733", "fill": "#EAF6EE", "text": "#093B19", "badge": "#11662B"},
            {"name": "Wine", "stroke": "#882255", "fill": "#F8ECF2", "text": "#44112A", "badge": "#771D4A"},
            {"name": "Cyan", "stroke": "#2E7D9A", "fill": "#EAF5F9", "text": "#123847", "badge": "#1F5D73"},
            {"name": "Olive", "stroke": "#777722", "fill": "#F7F7E8", "text": "#3A3A0E", "badge": "#595916"},
            {"name": "Purple", "stroke": "#7E4A96", "fill": "#F4EEF8", "text": "#371D44", "badge": "#5E3570"},
        ],
        "special": {
            "not_reported": {"stroke": "#B45309", "fill": "#FEF3C7", "text": "#451A03", "badge": "#78350F"},
            "conflict": {"stroke": "#B91C1C", "fill": "#FEE2E2", "text": "#450A0A", "badge": "#7F1D1D"},
        },
        "cross_link": "#475569",
    },
}

VALID_EPISTEMIC = {"fact", "summary", "inference", "not_reported", "conflict"}
VALID_RELATIONS = {
    "supports",
    "causes",
    "depends_on",
    "contrasts_with",
    "precedes",
    "cites",
    "conflicts_with",
    "mitigates",
    "refines",
    "extends",
    "part_of",
}

DEPTH_STYLE = {
    0: {"font_size": 15.0, "line_h": 21.0, "max_text_w": 230.0, "pad_x": 18.0, "pad_y": 12.0, "rx": 14.0, "font_weight": "bold"},
    1: {"font_size": 13.0, "line_h": 18.5, "max_text_w": 210.0, "pad_x": 14.0, "pad_y": 9.0, "rx": 10.0, "font_weight": "bold"},
    2: {"font_size": 11.8, "line_h": 16.5, "max_text_w": 225.0, "pad_x": 11.0, "pad_y": 7.0, "rx": 8.0, "font_weight": "600"},
    3: {"font_size": 11.0, "line_h": 15.5, "max_text_w": 240.0, "pad_x": 10.0, "pad_y": 6.0, "rx": 6.0, "font_weight": "normal"},
}


def _style_for_depth(depth: int) -> Dict[str, Any]:
    return DEPTH_STYLE[min(depth, 3)]


def _char_width_px(ch: str, font_size: float) -> float:
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return font_size * 1.04
    if eaw == "A":
        return font_size * 0.78
    if ch in "MW@#%&":
        return font_size * 0.75
    if ch in "ilI1.,;:!|'\"`":
        return font_size * 0.36
    if ch == " ":
        return font_size * 0.32
    return font_size * 0.58


def _measure_text_px(text: str, font_size: float) -> float:
    return sum(_char_width_px(c, font_size) for c in text)


def _wrap_text(text: str, max_px: float, font_size: float) -> List[str]:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return [""]
    # Tokenize keeping CJK characters breakable and Latin words intact
    tokens: List[str] = []
    buf = ""
    for ch in text:
        eaw = unicodedata.east_asian_width(ch)
        if eaw in ("W", "F"):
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
    cur_w = 0.0
    for tok in tokens:
        if tok == " " and not cur:
            continue
        tw = _measure_text_px(tok, font_size)
        if cur and cur_w + tw > max_px:
            lines.append(cur.rstrip())
            cur = "" if tok == " " else tok
            cur_w = 0.0 if tok == " " else tw
        else:
            cur += tok
            cur_w += tw
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [text]


def _format_source_badge(node: Dict[str, Any]) -> str:
    ep = str(node.get("epistemic_type", "summary")).strip().lower()
    refs = node.get("source_refs") or []
    parts: List[str] = []
    seen = set()
    for r in refs[:2]:
        sid = str(r.get("source_id", "")).strip()
        pg = r.get("page")
        pid = str(r.get("paragraph_id", "")).strip()
        if sid:
            tag = f"{sid} p.{pg}" if pg is not None else (pid if pid else sid)
            if tag not in seen:
                seen.add(tag)
                parts.append(tag)
    if len(refs) > 2:
        parts.append(f"+{len(refs) - 2}")
    if ep == "not_reported":
        return "[NOT_REPORTED]"
    if ep == "conflict":
        ref_s = ", ".join(parts)
        return f"[CONFLICT] {ref_s}".strip()
    ref_s = ", ".join(parts)
    if ref_s:
        return f"{ep} · {ref_s}"
    return ep


def _xml_escape(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _mermaid_clean_label(text: str, max_len: int = 72) -> str:
    s = re.sub(r"[\r\n\t]+", " ", str(text or "")).strip()
    s = s.replace('"', "'").replace("`", "'").replace(";", ",")
    s = re.sub(r"[\(\)\[\]\{\}]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 3].rstrip() + "..."
    return s or "Node"


def _mermaid_id(node_id: str) -> str:
    cid = re.sub(r"[^A-Za-z0-9_]", "_", str(node_id))
    if not cid or not cid[0].isalpha():
        cid = "N_" + cid
    return cid


def _pick_node_colors(node: Dict[str, Any], palette: Dict[str, Any]) -> Dict[str, str]:
    ep = str(node.get("epistemic_type", "summary")).lower()
    lbl = str(node.get("label", ""))
    if node["depth"] == 0:
        return dict(palette["root"])
    if ep == "not_reported" or "[NOT_REPORTED]" in lbl or "[UNREADABLE]" in lbl:
        return dict(palette["special"]["not_reported"])
    if ep == "conflict" or "[CONFLICT]" in lbl:
        return dict(palette["special"]["conflict"])
    b_idx = int(node.get("branch_index", 0))
    branches = palette["branches"]
    return dict(branches[b_idx % len(branches)])


def generate_scaffold(source_index_path: str, case_brief_path: Optional[str], out_spec_path: str) -> Dict[str, Any]:
    with open(source_index_path, "r", encoding="utf-8") as f:
        sidx = json.load(f)
    brief: Dict[str, Any] = {}
    if case_brief_path and os.path.isfile(case_brief_path):
        with open(case_brief_path, "r", encoding="utf-8") as f:
            brief = json.load(f)

    paras_by_sec: Dict[str, List[Dict[str, Any]]] = {}
    for p in sidx.get("paragraphs", []):
        paras_by_sec.setdefault(p["section_id"], []).append(p)

    title = str(brief.get("title") or (sidx["sections"][0]["heading"] if sidx.get("sections") else "Academic Mindmap")).strip()
    lang = str(brief.get("detected_language") or "en")
    archetype = str(brief.get("recommended_archetype") or "single_paper")
    layout = str(brief.get("recommended_layout") or "radial")

    first_para = sidx["paragraphs"][0] if sidx.get("paragraphs") else None
    root_refs = []
    if first_para:
        root_refs.append({
            "source_id": first_para["source_id"],
            "section_id": first_para["section_id"],
            "paragraph_id": first_para["paragraph_id"],
            "page": first_para["page"],
            "quote": first_para["text"][:100],
        })

    branches: List[Dict[str, Any]] = []
    covered_secs: List[str] = []
    major_secs = sidx.get("major_sections_summary") or []
    for b_i, sec in enumerate(major_secs[:8], start=1):
        sid = sec["section_id"]
        covered_secs.append(sid)
        sec_paras = paras_by_sec.get(sid, [])
        sec_refs = []
        if sec_paras:
            p0 = sec_paras[0]
            sec_refs.append({
                "source_id": p0["source_id"],
                "section_id": sid,
                "paragraph_id": p0["paragraph_id"],
                "page": p0["page"],
                "quote": p0["text"][:100],
            })
        children = []
        for c_i, p in enumerate(sec_paras[:3], start=1):
            # Concise preview label from first clause
            snippet = re.split(r"[.。;；\n]", p["text"])[0].strip()
            if len(snippet) > 60:
                snippet = snippet[:57].rstrip() + "..."
            children.append({
                "node_id": f"N{b_i}_{c_i}",
                "label": snippet or f"Key point {c_i}",
                "note": "Refine this scaffold label into a concise scientific point.",
                "category": sec.get("canonical_role", "general"),
                "epistemic_type": "fact",
                "source_refs": [
                    {
                        "source_id": p["source_id"],
                        "section_id": sid,
                        "paragraph_id": p["paragraph_id"],
                        "page": p["page"],
                        "quote": p["text"][:120],
                    }
                ],
                "children": [],
            })
        branches.append({
            "node_id": f"N{b_i}",
            "label": sec["heading"][:55],
            "note": f"Section role: {sec.get('canonical_role', 'general')}",
            "category": sec.get("canonical_role", "branch"),
            "epistemic_type": "summary",
            "source_refs": sec_refs,
            "children": children,
        })

    uncertainties = []
    for w in sidx.get("readability_warnings", []):
        uncertainties.append({
            "item": w.get("detail", "Readability warning"),
            "tag": w.get("tag", "[UNREADABLE]"),
            "source_ref": {"source_id": w.get("source_id", ""), "page": w.get("page")},
        })
    for u in sidx.get("unreadable_or_unsupported", []):
        uncertainties.append({
            "item": f"{u.get('rel_path', '')}: {u.get('detail', '')}",
            "tag": u.get("tag", "[UNREADABLE]"),
            "source_ref": {"source_id": u.get("source_id", "")},
        })
    for c in sidx.get("potential_conflicts", []):
        uncertainties.append({
            "item": c.get("snippet", "Potential conflict detected"),
            "tag": c.get("tag", "[CONFLICT]"),
            "source_ref": {"source_id": (c.get("source_ids") or [""])[0], "paragraph_id": (c.get("paragraph_ids") or [""])[0]},
        })

    spec = {
        "schema_version": "1.0",
        "title": title[:80],
        "subtitle": f"Archetype: {archetype} | Sources: {len(sidx.get('sources', []))}",
        "archetype": archetype,
        "language": lang,
        "layout": layout,
        "palette": "okabe_ito",
        "root": {
            "node_id": "N0",
            "label": title[:55],
            "note": "Scaffold generated from source index; refine labels & add cross-links.",
            "category": "root",
            "epistemic_type": "summary",
            "source_refs": root_refs,
            "children": branches,
        },
        "cross_links": [],
        "covered_sections": covered_secs,
        "omitted_sections": [],
        "uncertainties": uncertainties,
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_spec_path)), exist_ok=True)
    with open(out_spec_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return spec


def _normalize_tree(spec: Dict[str, Any], palette: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    root_raw = spec.get("root")
    if not isinstance(root_raw, dict):
        raise ValueError("mindmap_spec.json missing object 'root'")

    seen_ids = set()
    auto_seq = [0]
    flat: List[Dict[str, Any]] = []

    def walk(raw: Dict[str, Any], depth: int, parent_id: Optional[str], branch_idx: int) -> Dict[str, Any]:
        nid = str(raw.get("node_id") or "").strip()
        if not nid:
            nid = f"N{auto_seq[0]}"
            auto_seq[0] += 1
        if nid in seen_ids:
            raise ValueError(f"Duplicate node_id detected: '{nid}'")
        seen_ids.add(nid)

        ep = str(raw.get("epistemic_type") or "summary").strip().lower()
        node: Dict[str, Any] = {
            "node_id": nid,
            "parent_id": parent_id,
            "depth": depth,
            "branch_index": branch_idx,
            "label": str(raw.get("label") or "").strip(),
            "note": str(raw.get("note") or "").strip(),
            "category": str(raw.get("category") or ("root" if depth == 0 else "branch")).strip(),
            "epistemic_type": ep,
            "source_refs": list(raw.get("source_refs") or []),
            "children": [],
        }
        node["badge"] = _format_source_badge(node)
        node["colors"] = _pick_node_colors(node, palette)

        st = _style_for_depth(depth)
        lines = _wrap_text(node["label"], st["max_text_w"], st["font_size"])
        node["wrapped_lines"] = lines
        badge_font = 9.2
        max_line_w = max((_measure_text_px(ln, st["font_size"]) for ln in lines), default=40.0)
        badge_w = _measure_text_px(node["badge"], badge_font) if node["badge"] else 0.0
        content_w = max(max_line_w, badge_w) * 1.12
        node["w"] = round(max(92.0, content_w + 2.0 * st["pad_x"]), 1)
        badge_row_h = 15.0 if node["badge"] else 0.0
        node["h"] = round(len(lines) * st["line_h"] + badge_row_h + 2.0 * st["pad_y"], 1)
        node["style"] = dict(st)

        flat.append(node)
        raw_children = raw.get("children") or []
        for idx, ch in enumerate(raw_children):
            c_bidx = idx if depth == 0 else branch_idx
            node["children"].append(walk(ch, depth + 1, nid, c_bidx))
        return node

    root = walk(root_raw, 0, None, 0)
    return root, flat


def _compute_subtree_height(node: Dict[str, Any], v_gap: float) -> float:
    if not node["children"]:
        node["_span_h"] = node["h"]
        return node["_span_h"]
    ch_sum = sum(_compute_subtree_height(c, v_gap) for c in node["children"]) + v_gap * (len(node["children"]) - 1)
    node["_span_h"] = max(node["h"], ch_sum)
    return node["_span_h"]


def _place_side_tree(
    branches: List[Dict[str, Any]],
    side: str,
    root_node: Dict[str, Any],
    h_gap_root: float,
    h_gap: float,
    v_gap: float,
) -> None:
    """Places a forest of top-level branches strictly to 'right' or 'left' of root_node
    using disjoint depth columns and disjoint subtree vertical spans (0-overlap guarantee)."""
    if not branches:
        return

    # 1) Measure max width per depth >= 1 within this side
    col_max_w: Dict[int, float] = {}

    def measure_cols(u: Dict[str, Any]) -> None:
        d = u["depth"]
        col_max_w[d] = max(col_max_w.get(d, 0.0), u["w"])
        for c in u["children"]:
            measure_cols(c)

    for b in branches:
        measure_cols(b)

    max_d = max(col_max_w.keys())
    col_edge: Dict[int, float] = {}
    if side == "right":
        cur_x = root_node["x"] + root_node["w"] + h_gap_root
        for d in range(1, max_d + 1):
            col_edge[d] = cur_x
            cur_x += col_max_w[d] + h_gap
    else:
        cur_right = root_node["x"] - h_gap_root
        for d in range(1, max_d + 1):
            col_edge[d] = cur_right  # right edge of column d
            cur_right -= col_max_w[d] + h_gap

    # 2) Compute total vertical span for this side and center around root center Y
    total_h = sum(b["_span_h"] for b in branches) + v_gap * (len(branches) - 1)
    root_cy = root_node["y"] + root_node["h"] / 2.0
    cursor_y = root_cy - total_h / 2.0

    def place_node(u: Dict[str, Any], span_top: float) -> None:
        d = u["depth"]
        u["side"] = side
        if side == "right":
            u["x"] = round(col_edge[d], 1)
        else:
            u["x"] = round(col_edge[d] - u["w"], 1)

        if not u["children"]:
            u["y"] = round(span_top + (u["_span_h"] - u["h"]) / 2.0, 1)
            return

        ch_total = sum(c["_span_h"] for c in u["children"]) + v_gap * (len(u["children"]) - 1)
        c_top = span_top + (u["_span_h"] - ch_total) / 2.0
        for c in u["children"]:
            place_node(c, c_top)
            c_top += c["_span_h"] + v_gap

        first_cy = u["children"][0]["y"] + u["children"][0]["h"] / 2.0
        last_cy = u["children"][-1]["y"] + u["children"][-1]["h"] / 2.0
        target_cy = (first_cy + last_cy) / 2.0
        # Clamp strictly within [span_top, span_top + _span_h - u.h] to guarantee zero sibling overlap
        y_min = span_top
        y_max = span_top + u["_span_h"] - u["h"]
        u["y"] = round(max(y_min, min(y_max, target_cy - u["h"] / 2.0)), 1)

    for b in branches:
        place_node(b, cursor_y)
        cursor_y += b["_span_h"] + v_gap


def _layout_tree(
    root: Dict[str, Any],
    flat: List[Dict[str, Any]],
    layout_mode: str,
    title: str,
    subtitle: str,
    cross_links: List[Dict[str, Any]],
    uncertainties: List[Dict[str, Any]],
) -> Dict[str, Any]:
    v_gap = 18.0
    h_gap = 56.0
    h_gap_root = 66.0

    _compute_subtree_height(root, v_gap)
    root["x"] = 0.0
    root["y"] = 0.0
    root["side"] = "center"

    children = root["children"]
    if layout_mode == "radial" and len(children) >= 2:
        # Balanced LPT partition into right and left groups (preserving original order within each side)
        indexed = list(enumerate(children))
        right_idxs: List[int] = []
        left_idxs: List[int] = []
        right_h = 0.0
        left_h = 0.0
        for idx, ch in sorted(indexed, key=lambda pair: -pair[1]["_span_h"]):
            if right_h <= left_h:
                right_idxs.append(idx)
                right_h += ch["_span_h"] + v_gap
            else:
                left_idxs.append(idx)
                left_h += ch["_span_h"] + v_gap
        right_branches = [children[i] for i in sorted(right_idxs)]
        left_branches = [children[i] for i in sorted(left_idxs)]
        _place_side_tree(right_branches, "right", root, h_gap_root, h_gap, v_gap)
        _place_side_tree(left_branches, "left", root, h_gap_root, h_gap, v_gap)
    else:
        layout_mode = "lr"
        _place_side_tree(children, "right", root, h_gap_root, h_gap, v_gap)

    # Compute tree bounding box
    min_x = min(n["x"] for n in flat)
    min_y = min(n["y"] for n in flat)
    max_x = max(n["x"] + n["w"] for n in flat)
    max_y = max(n["y"] + n["h"] for n in flat)

    margin_x = 76.0 if cross_links else 44.0
    header_h = 92.0
    tree_pad_top = 56.0 if cross_links else 24.0
    tree_pad_bottom = 56.0 if cross_links else 32.0

    # Reserve footer height for cross-links panel, uncertainties strip, and provenance line
    footer_lines: List[Dict[str, Any]] = []
    if cross_links:
        footer_lines.append({"kind": "section", "text": "Cross-Branch Relations (dashed curves):"})
        node_map = {n["node_id"]: n for n in flat}
        for i, cl in enumerate(cross_links, start=1):
            cid = cl.get("link_id") or f"CL{i}"
            fn = node_map.get(cl.get("from_id", ""), {})
            tn = node_map.get(cl.get("to_id", ""), {})
            flbl = (fn.get("label") or cl.get("from_id", ""))[:28]
            tlbl = (tn.get("label") or cl.get("to_id", ""))[:28]
            rel = cl.get("relation", "relates_to")
            lbl = cl.get("label", "")
            ep = cl.get("epistemic_type", "summary")
            refs = cl.get("source_refs") or []
            ref_s = ", ".join(
                f"{r.get('source_id', '')}" + (f" p.{r['page']}" if r.get("page") is not None else "")
                for r in refs[:2]
                if r.get("source_id")
            )
            txt = f"[{cid}] {cl.get('from_id')} ({flbl}) --[{rel}{': ' + lbl if lbl else ''}]--> {cl.get('to_id')} ({tlbl})  ({ep}{', ' + ref_s if ref_s else ''})"
            footer_lines.append({"kind": "link", "text": txt})
    if uncertainties:
        footer_lines.append({"kind": "section", "text": "Uncertainties & Scope Boundaries:"})
        for u in uncertainties[:6]:
            tag = u.get("tag", "[NOT_REPORTED]")
            item = str(u.get("item", ""))[:110]
            footer_lines.append({"kind": "uncertainty", "text": f"{tag} {item}"})
        if len(uncertainties) > 6:
            footer_lines.append({"kind": "uncertainty", "text": f"... +{len(uncertainties) - 6} more entries in mindmap.json"})

    footer_content_h = 34.0 + len(footer_lines) * 18.0 + (16.0 if footer_lines else 0.0)

    # Shift all nodes strictly into positive canvas coordinates
    min_canvas_w = max(920.0, _measure_text_px(title, 18.0) * 1.15 + 2.0 * margin_x)
    tree_w = max_x - min_x
    canvas_w = round(max(min_canvas_w, tree_w + 2.0 * margin_x), 1)
    extra_x = (canvas_w - (tree_w + 2.0 * margin_x)) / 2.0
    dx = round(margin_x + extra_x - min_x, 1)
    dy = round(header_h + tree_pad_top - min_y, 1)

    for n in flat:
        n["x"] = round(n["x"] + dx, 1)
        n["y"] = round(n["y"] + dy, 1)
        n["bbox"] = [n["x"], n["y"], n["w"], n["h"]]

    tree_bottom = round(max_y + dy, 1)
    footer_y = round(tree_bottom + tree_pad_bottom, 1)
    canvas_h = round(footer_y + footer_content_h + 24.0, 1)

    # Self-check pairwise bounding-box overlap
    overlap_pairs = []
    for i in range(len(flat)):
        a = flat[i]
        ax1, ay1, ax2, ay2 = a["x"], a["y"], a["x"] + a["w"], a["y"] + a["h"]
        for j in range(i + 1, len(flat)):
            b = flat[j]
            bx1, by1, bx2, by2 = b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"]
            if ax1 < bx2 and ax2 > bx1 and ay1 < by2 and ay2 > by1:
                overlap_pairs.append((a["node_id"], b["node_id"]))
    if overlap_pairs:
        raise RuntimeError(f"Layout invariant violated: overlapping nodes {overlap_pairs[:5]}")

    return {
        "layout": layout_mode,
        "width": canvas_w,
        "height": canvas_h,
        "header_h": header_h,
        "footer_y": footer_y,
        "footer_lines": footer_lines,
        "margin_x": margin_x,
        "overlap_count": 0,
    }


def _edge_bezier(parent: Dict[str, Any], child: Dict[str, Any]) -> Tuple[float, float, float, float, float, float, float, float]:
    side = child.get("side", "right")
    py = parent["y"] + parent["h"] / 2.0
    cy = child["y"] + child["h"] / 2.0
    if side == "left":
        x1 = parent["x"]
        x2 = child["x"] + child["w"]
    else:
        x1 = parent["x"] + parent["w"]
        x2 = child["x"]
    mx = (x1 + x2) / 2.0
    return (x1, py, mx, py, mx, cy, x2, cy)


def _cross_link_bezier(
    fn: Dict[str, Any],
    tn: Dict[str, Any],
    idx: int,
    y_min_bound: float = 0.0,
    y_max_bound: float = 1e9,
    x_min_bound: float = 8.0,
    x_max_bound: float = 1e9,
) -> Tuple[float, float, float, float, float, float, float, float]:
    fcx = fn["x"] + fn["w"] / 2.0
    tcx = tn["x"] + tn["w"] / 2.0
    fcy = fn["y"] + fn["h"] / 2.0
    tcy = tn["y"] + tn["h"] / 2.0

    # Same-column or nearly aligned vertically: route cleanly around the outer margin
    if abs(fcx - tcx) < max(fn["w"], tn["w"]) * 0.65:
        side = fn.get("side", "right")
        offset = 34.0 + (idx % 3) * 14.0
        if side == "left":
            x1 = fn["x"]
            x2 = tn["x"]
            bow_x = max(x_min_bound, min(x1, x2) - offset)
        else:
            x1 = fn["x"] + fn["w"]
            x2 = tn["x"] + tn["w"]
            bow_x = min(x_max_bound, max(x1, x2) + offset)
        return (x1, fcy, bow_x, fcy, bow_x, tcy, x2, tcy)

    # Different columns: smooth top/bottom arch
    fy = fn["y"] + (0.0 if idx % 2 == 0 else fn["h"])
    ty = tn["y"] + (0.0 if idx % 2 == 0 else tn["h"])
    arch = -38.0 - (idx % 3) * 14.0 if idx % 2 == 0 else 38.0 + (idx % 3) * 14.0
    c1x = fcx + (tcx - fcx) * 0.25
    c2x = fcx + (tcx - fcx) * 0.75
    raw_cy = min(fy, ty) + arch if arch < 0 else max(fy, ty) + arch
    clamped_cy = max(y_min_bound, min(y_max_bound, raw_cy))
    return (fcx, fy, c1x, clamped_cy, c2x, clamped_cy, tcx, ty)


def _export_markdown(spec: Dict[str, Any], root: Dict[str, Any], cross_links: List[Dict[str, Any]], uncertainties: List[Dict[str, Any]]) -> str:
    lines: List[str] = [
        "---",
        "markmap:",
        "  colorFreezeLevel: 2",
        "  maxWidth: 280",
        "---",
        "",
    ]

    def emit(node: Dict[str, Any]) -> None:
        d = node["depth"]
        badge = f" `[{node['badge']}]`" if node.get("badge") else ""
        note_s = f" — {node['note']}" if node.get("note") and d > 0 else ""
        if d == 0:
            lines.append(f"# {node['label']}{badge}")
            if node.get("note"):
                lines.append(f"\n> {node['note']}\n")
        elif d == 1:
            lines.append(f"\n## {node['label']}{badge}")
            if node.get("note"):
                lines.append(f"- *{node['note']}*")
        elif d == 2:
            lines.append(f"### {node['label']}{badge}")
            if node.get("note"):
                lines.append(f"- *{node['note']}*")
        else:
            indent = "  " * (d - 3)
            lines.append(f"{indent}- **{node['label']}**{badge}{note_s}")
        for ch in node["children"]:
            emit(ch)

    emit(root)

    if cross_links:
        lines.append("\n---\n\n## Cross-Branch Relations\n")
        for i, cl in enumerate(cross_links, start=1):
            cid = cl.get("link_id") or f"CL{i}"
            refs = ", ".join(
                f"{r.get('source_id', '')}" + (f" p.{r['page']}" if r.get("page") is not None else "")
                for r in (cl.get("source_refs") or [])
                if r.get("source_id")
            )
            lbl = f": {cl['label']}" if cl.get("label") else ""
            lines.append(
                f"- **{cid}**: `{cl.get('from_id')}` --(`{cl.get('relation', 'relates_to')}`{lbl})--> `{cl.get('to_id')}` "
                f"`[{cl.get('epistemic_type', 'summary')}{' · ' + refs if refs else ''}]`"
            )

    if uncertainties or spec.get("omitted_sections"):
        lines.append("\n## Uncertainties & Coverage Notes\n")
        for u in uncertainties:
            lines.append(f"- `{u.get('tag', '[NOT_REPORTED]')}` {u.get('item', '')}")
        for om in spec.get("omitted_sections") or []:
            lines.append(f"- Omitted section `{om.get('section_id', '')}`: {om.get('reason', '')}")

    return "\n".join(lines) + "\n"


def _export_mermaid(root: Dict[str, Any], flat: List[Dict[str, Any]], cross_links: List[Dict[str, Any]], palette: Dict[str, Any], style: str) -> str:
    chosen = style
    if chosen == "auto":
        chosen = "flowchart" if cross_links else "mindmap"

    if chosen == "mindmap":
        lines = ["mindmap"]

        def emit_mm(node: Dict[str, Any]) -> None:
            indent = "  " * (node["depth"] + 1)
            lbl = _mermaid_clean_label(node["label"], max_len=64)
            if node["depth"] == 0:
                lines.append(f'{indent}root(("{lbl}"))')
            else:
                lines.append(f"{indent}{lbl}")
            for ch in node["children"]:
                emit_mm(ch)

        emit_mm(root)
        for i, cl in enumerate(cross_links, start=1):
            cid = cl.get("link_id") or f"CL{i}"
            lines.append(
                f"%% cross_link {cid}: {cl.get('from_id')} --{cl.get('relation', 'relates_to')}--> {cl.get('to_id')} | {_mermaid_clean_label(cl.get('label', ''), 50)}"
            )
        return "\n".join(lines) + "\n"

    # flowchart LR mode (preserves both hierarchy AND labeled dashed cross-links natively!)
    lines = ["flowchart LR"]
    lines.append(f"  classDef rootNode fill:{palette['root']['fill']},stroke:{palette['root']['stroke']},color:{palette['root']['text']},stroke-width:2px;")
    for b_i, bc in enumerate(palette["branches"]):
        lines.append(f"  classDef branch{b_i} fill:{bc['fill']},stroke:{bc['stroke']},color:{bc['text']},stroke-width:1.5px;")
    lines.append(f"  classDef specialWarn fill:{palette['special']['not_reported']['fill']},stroke:{palette['special']['not_reported']['stroke']},color:{palette['special']['not_reported']['text']},stroke-dasharray: 4 3;")

    for n in flat:
        mid = _mermaid_id(n["node_id"])
        lbl = _mermaid_clean_label(n["label"], max_len=64)
        if n["depth"] == 0:
            lines.append(f'  {mid}(["{lbl}"])')
            lines.append(f"  class {mid} rootNode")
        else:
            lines.append(f'  {mid}["{lbl}"]')
            if n["epistemic_type"] in ("not_reported", "conflict"):
                lines.append(f"  class {mid} specialWarn")
            else:
                lines.append(f"  class {mid} branch{n['branch_index'] % len(palette['branches'])}")

    for n in flat:
        if n["parent_id"]:
            lines.append(f"  {_mermaid_id(n['parent_id'])} --> {_mermaid_id(n['node_id'])}")

    for cl in cross_links:
        fid = _mermaid_id(cl["from_id"])
        tid = _mermaid_id(cl["to_id"])
        rel = _mermaid_clean_label(cl.get("relation", "relates_to"), 24)
        extra = _mermaid_clean_label(cl.get("label", ""), 36)
        edge_lbl = f"{rel}: {extra}" if extra else rel
        lines.append(f'  {fid} -. "{edge_lbl}" .-> {tid}')

    return "\n".join(lines) + "\n"


def _export_opml(spec: Dict[str, Any], root: Dict[str, Any], cross_links: List[Dict[str, Any]]) -> str:
    opml = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = str(spec.get("title") or root["label"])
    ET.SubElement(head, "dateCreated").text = datetime.datetime.now(datetime.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    body = ET.SubElement(opml, "body")

    def build_outline(node: Dict[str, Any], parent_el: ET.Element) -> None:
        refs = node.get("source_refs") or []
        ref_txt = "; ".join(
            f"{r.get('source_id', '')}:{r.get('paragraph_id', '')}" + (f" (p.{r['page']})" if r.get("page") is not None else "")
            for r in refs
        )
        note_parts = []
        if node.get("note"):
            note_parts.append(node["note"])
        note_parts.append(f"epistemic={node['epistemic_type']}")
        if ref_txt:
            note_parts.append(f"refs={ref_txt}")
        attrs = {
            "text": node["label"],
            "_note": " | ".join(note_parts),
            "node_id": node["node_id"],
            "category": node["category"],
            "epistemic": node["epistemic_type"],
        }
        if ref_txt:
            attrs["source_ref"] = ref_txt
        el = ET.SubElement(parent_el, "outline", attrs)
        for ch in node["children"]:
            build_outline(ch, el)

    build_outline(root, body)

    if cross_links:
        cl_group = ET.SubElement(body, "outline", {"text": "Cross-Branch Relations", "category": "cross_links"})
        for i, cl in enumerate(cross_links, start=1):
            cid = cl.get("link_id") or f"CL{i}"
            ET.SubElement(
                cl_group,
                "outline",
                {
                    "text": f"{cid}: {cl.get('from_id')} --[{cl.get('relation')}]--> {cl.get('to_id')}",
                    "_note": f"{cl.get('label', '')} | epistemic={cl.get('epistemic_type', 'summary')}",
                    "relation": str(cl.get("relation", "")),
                },
            )

    try:
        ET.indent(opml, space="  ")
    except AttributeError:
        pass
    xml_body = ET.tostring(opml, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_body + "\n"


def _export_svg(
    spec: Dict[str, Any],
    root: Dict[str, Any],
    flat: List[Dict[str, Any]],
    cross_links: List[Dict[str, Any]],
    canvas: Dict[str, Any],
    palette: Dict[str, Any],
) -> str:
    w = canvas["width"]
    h = canvas["height"]
    font_stack = '"Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", "WenQuanYi Micro Hei", "DejaVu Sans", "Liberation Sans", Arial, sans-serif'
    node_map = {n["node_id"]: n for n in flat}

    parts: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family=\'{font_stack}\'>',
        "  <defs>",
        f'    <marker id="arrow_cross" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">',
        f'      <path d="M 0 1 L 10 5 L 0 9 z" fill="{palette["cross_link"]}"/>',
        "    </marker>",
        "  </defs>",
        '  <g id="layer_background">',
        f'    <rect x="0" y="0" width="{w}" height="{h}" fill="#FFFFFF"/>',
        "  </g>",
    ]

    # Header layer
    title = str(spec.get("title") or root["label"])
    subtitle = str(spec.get("subtitle") or f"Archetype: {spec.get('archetype', 'academic')} | Layout: {canvas['layout']} | Palette: {palette['name']}")
    mx = canvas["margin_x"]
    parts.append('  <g id="layer_header">')
    parts.append(f'    <rect x="0" y="0" width="{w}" height="{canvas["header_h"]}" fill="#F8FAFC"/>')
    parts.append(f'    <line x1="0" y1="{canvas["header_h"]}" x2="{w}" y2="{canvas["header_h"]}" stroke="#E2E8F0" stroke-width="1.2"/>')
    parts.append(f'    <text x="{mx}" y="34" font-size="18" font-weight="bold" fill="#0F172A">{_xml_escape(title)}</text>')
    parts.append(f'    <text x="{mx}" y="55" font-size="11.5" fill="#475569">{_xml_escape(subtitle)}</text>')
    # Epistemic legend pills
    legend_items = [
        ("fact = direct source fact", "#EBF5FB", "#0072B2", "#0B2545"),
        ("summary = synthesis", "#E8F7F2", "#007F5F", "#072E24"),
        ("inference = reasoned link", "#FAEEF5", "#A83E79", "#3A1128"),
        ("[NOT_REPORTED] / gap", "#FEF3C7", "#B45309", "#451A03"),
        ("[CONFLICT]", "#FEE2E2", "#B91C1C", "#450A0A"),
    ]
    lx = mx
    ly = 65.0
    for lbl, fill, stroke, tcol in legend_items:
        pw = round(_measure_text_px(lbl, 9.8) * 1.12 + 16.0, 1)
        if lx + pw > w - mx:
            break
        parts.append(f'    <rect x="{lx}" y="{ly}" width="{pw}" height="19" rx="5" fill="{fill}" stroke="{stroke}" stroke-width="1"/>')
        parts.append(f'    <text x="{round(lx + 8.0, 1)}" y="{round(ly + 13.0, 1)}" font-size="9.8" fill="{tcol}">{_xml_escape(lbl)}</text>')
        lx = round(lx + pw + 8.0, 1)
    parts.append("  </g>")

    # Hierarchical edges layer
    parts.append('  <g id="layer_edges" fill="none">')
    for n in flat:
        if not n["parent_id"]:
            continue
        p = node_map[n["parent_id"]]
        x1, y1, c1x, c1y, c2x, c2y, x2, y2 = _edge_bezier(p, n)
        sw = 2.4 if n["depth"] == 1 else (1.8 if n["depth"] == 2 else 1.3)
        parts.append(
            f'    <path id="edge_{_xml_escape(p["node_id"])}_{_xml_escape(n["node_id"])}" '
            f'd="M {x1:.1f} {y1:.1f} C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {x2:.1f} {y2:.1f}" '
            f'stroke="{n["colors"]["stroke"]}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    parts.append("  </g>")

    # Cross-links layer (dashed curves with hover titles; full text in footer panel -> 0 text overlap!)
    parts.append('  <g id="layer_cross_links" fill="none">')
    for idx, cl in enumerate(cross_links):
        fn = node_map.get(cl.get("from_id", ""))
        tn = node_map.get(cl.get("to_id", ""))
        if not fn or not tn:
            continue
        x1, y1, c1x, c1y, c2x, c2y, x2, y2 = _cross_link_bezier(
            fn, tn, idx, canvas["header_h"] + 6.0, canvas["footer_y"] - 6.0, 8.0, canvas["width"] - 8.0
        )
        cid = cl.get("link_id") or f"CL{idx + 1}"
        title_txt = f"{cid}: {cl.get('from_id')} --[{cl.get('relation', '')}]--> {cl.get('to_id')} ({cl.get('label', '')})"
        parts.append(
            f'    <path id="cross_{_xml_escape(cid)}" '
            f'd="M {x1:.1f} {y1:.1f} C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {x2:.1f} {y2:.1f}" '
            f'stroke="{palette["cross_link"]}" stroke-width="1.5" stroke-dasharray="6,4" marker-end="url(#arrow_cross)">'
            f"<title>{_xml_escape(title_txt)}</title></path>"
        )
    parts.append("  </g>")

    # Nodes layer grouped semantically by branch
    parts.append('  <g id="layer_nodes">')
    branch_groups: Dict[str, List[Dict[str, Any]]] = {"branch_root": []}
    for n in flat:
        gk = "branch_root" if n["depth"] == 0 else f"branch_{n['branch_index']}"
        branch_groups.setdefault(gk, []).append(n)

    for gk, group_nodes in branch_groups.items():
        parts.append(f'    <g id="{gk}">')
        for n in group_nodes:
            x, y, nw, nh = n["x"], n["y"], n["w"], n["h"]
            col = n["colors"]
            st = n["style"]
            dash_attr = ' stroke-dasharray="5,3"' if n["epistemic_type"] in ("not_reported", "conflict") else ""
            sw = 2.2 if n["depth"] <= 1 else 1.5
            bbox_s = f"{x:.1f},{y:.1f},{nw:.1f},{nh:.1f}"
            ref_ids = ",".join(str(r.get("paragraph_id") or r.get("source_id") or "") for r in n["source_refs"])
            parts.append(
                f'      <g id="node_{_xml_escape(n["node_id"])}" class="mindmap-node" '
                f'data-node-id="{_xml_escape(n["node_id"])}" data-depth="{n["depth"]}" '
                f'data-epistemic="{_xml_escape(n["epistemic_type"])}" data-bbox="{bbox_s}" '
                f'data-fill="{col["fill"]}" data-text-color="{col["text"]}" '
                f'data-source-refs="{_xml_escape(ref_ids)}">'
            )
            parts.append(
                f'        <rect x="{x:.1f}" y="{y:.1f}" width="{nw:.1f}" height="{nh:.1f}" rx="{st["rx"]}" '
                f'fill="{col["fill"]}" stroke="{col["stroke"]}" stroke-width="{sw}"{dash_attr}/>'
            )
            tx = round(x + st["pad_x"], 1)
            ty = round(y + st["pad_y"] + st["font_size"] * 0.88, 1)
            parts.append(
                f'        <text x="{tx}" y="{ty}" font-size="{st["font_size"]}" '
                f'font-weight="{st["font_weight"]}" fill="{col["text"]}">'
            )
            for li, ln in enumerate(n["wrapped_lines"]):
                if li == 0:
                    parts.append(f"          <tspan x=\"{tx}\" dy=\"0\">{_xml_escape(ln)}</tspan>")
                else:
                    parts.append(f"          <tspan x=\"{tx}\" dy=\"{st['line_h']:.1f}\">{_xml_escape(ln)}</tspan>")
            parts.append("        </text>")
            if n.get("badge"):
                by = round(y + nh - st["pad_y"] - 2.0, 1)
                parts.append(
                    f'        <text x="{tx}" y="{by}" font-size="9.2" fill="{col["badge"]}">{_xml_escape(n["badge"])}</text>'
                )
            parts.append("      </g>")
        parts.append("    </g>")
    parts.append("  </g>")

    # Footer layer
    fy = canvas["footer_y"]
    parts.append('  <g id="layer_footer">')
    parts.append(f'    <line x1="{mx}" y1="{fy}" x2="{w - mx}" y2="{fy}" stroke="#CBD5E1" stroke-width="1"/>')
    cy = fy + 20.0
    for fl in canvas["footer_lines"]:
        fw = "bold" if fl["kind"] == "section" else "normal"
        fc = "#0F172A" if fl["kind"] == "section" else ("#92400E" if fl["kind"] == "uncertainty" else "#334155")
        parts.append(f'    <text x="{mx}" y="{cy:.1f}" font-size="10.5" font-weight="{fw}" fill="{fc}">{_xml_escape(fl["text"])}</text>')
        cy += 18.0
    max_d = max((n["depth"] for n in flat), default=0)
    meta_s = f"Deterministic Academic Mindmap | Nodes: {len(flat)} | Cross-links: {len(cross_links)} | Max depth: {max_d} | Layout: {canvas['layout']} | Palette: {palette['name']}"
    parts.append(f'    <text x="{mx}" y="{h - 14.0:.1f}" font-size="9.5" fill="#64748B">{_xml_escape(meta_s)}</text>')
    parts.append("  </g>")
    parts.append("</svg>\n")
    return "\n".join(parts)


def _render_matplotlib_previews(
    spec: Dict[str, Any],
    root: Dict[str, Any],
    flat: List[Dict[str, Any]],
    cross_links: List[Dict[str, Any]],
    canvas: Dict[str, Any],
    palette: Dict[str, Any],
    png_path: str,
    pdf_path: str,
) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, PathPatch
        from matplotlib.path import Path as MplPath
    except Exception:
        return False

    # Pick CJK-safe font if available on system
    cjk_prefs = [
        "Noto Sans CJK SC",
        "Noto Sans SC",
        "Microsoft YaHei",
        "SimHei",
        "PingFang SC",
        "WenQuanYi Micro Hei",
        "WenQuanYi Zen Hei",
        "Source Han Sans SC",
        "Arial Unicode MS",
        "DejaVu Sans",
    ]
    installed_names = {f.name for f in font_manager.fontManager.ttflist}
    chosen_font = "DejaVu Sans"
    for cand in cjk_prefs:
        if cand in installed_names:
            chosen_font = cand
            break
    plt.rcParams["font.family"] = [chosen_font, "DejaVu Sans", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False

    w, h = canvas["width"], canvas["height"]
    fig_w = max(6.0, w / 96.0)
    fig_h = max(4.0, h / 96.0)
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=150)
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)  # SVG coordinate system (top-down)
    ax.axis("off")
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    # Header bar
    ax.add_patch(FancyBboxPatch((0, 0), w, canvas["header_h"], boxstyle="square,pad=0", facecolor="#F8FAFC", edgecolor="none", zorder=1))
    ax.plot([0, w], [canvas["header_h"], canvas["header_h"]], color="#E2E8F0", linewidth=1.0, zorder=2)
    mx = canvas["margin_x"]
    title = str(spec.get("title") or root["label"])
    subtitle = str(spec.get("subtitle") or f"Archetype: {spec.get('archetype', 'academic')} | Layout: {canvas['layout']}")
    ax.text(mx, 28, title, fontsize=13.5, fontweight="bold", color="#0F172A", va="center", zorder=3)
    ax.text(mx, 50, subtitle, fontsize=8.8, color="#475569", va="center", zorder=3)

    # Legend pills
    legend_items = [
        ("fact", "#EBF5FB", "#0072B2", "#0B2545"),
        ("summary", "#E8F7F2", "#007F5F", "#072E24"),
        ("inference", "#FAEEF5", "#A83E79", "#3A1128"),
        ("[NOT_REPORTED]", "#FEF3C7", "#B45309", "#451A03"),
        ("[CONFLICT]", "#FEE2E2", "#B91C1C", "#450A0A"),
    ]
    lx = mx
    for lbl, fill, stroke, tcol in legend_items:
        pw = _measure_text_px(lbl, 9.8) * 1.15 + 16.0
        ax.add_patch(FancyBboxPatch((lx, 64), pw, 18, boxstyle="round,pad=0,rounding_size=4", facecolor=fill, edgecolor=stroke, linewidth=0.9, zorder=3))
        ax.text(lx + 7, 73, lbl, fontsize=7.2, color=tcol, va="center", zorder=4)
        lx += pw + 8.0

    # Edges
    node_map = {n["node_id"]: n for n in flat}
    for n in flat:
        if not n["parent_id"]:
            continue
        p = node_map[n["parent_id"]]
        x1, y1, c1x, c1y, c2x, c2y, x2, y2 = _edge_bezier(p, n)
        verts = [(x1, y1), (c1x, c1y), (c2x, c2y), (x2, y2)]
        codes = [MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4]
        sw = 2.0 if n["depth"] == 1 else (1.5 if n["depth"] == 2 else 1.1)
        ax.add_patch(PathPatch(MplPath(verts, codes), facecolor="none", edgecolor=n["colors"]["stroke"], linewidth=sw, zorder=2))

    # Cross-links
    for idx, cl in enumerate(cross_links):
        fn = node_map.get(cl.get("from_id", ""))
        tn = node_map.get(cl.get("to_id", ""))
        if not fn or not tn:
            continue
        x1, y1, c1x, c1y, c2x, c2y, x2, y2 = _cross_link_bezier(
            fn, tn, idx, canvas["header_h"] + 6.0, canvas["footer_y"] - 6.0, 8.0, canvas["width"] - 8.0
        )
        verts = [(x1, y1), (c1x, c1y), (c2x, c2y), (x2, y2)]
        codes = [MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4]
        ax.add_patch(
            FancyArrowPatch(
                path=MplPath(verts, codes),
                arrowstyle="-|>,head_length=5,head_width=3",
                linestyle="--",
                linewidth=1.2,
                color=palette["cross_link"],
                zorder=2.5,
            )
        )

    # Nodes
    for n in flat:
        x, y, nw, nh = n["x"], n["y"], n["w"], n["h"]
        col = n["colors"]
        st = n["style"]
        ls = "--" if n["epistemic_type"] in ("not_reported", "conflict") else "-"
        lw = 1.8 if n["depth"] <= 1 else 1.2
        ax.add_patch(
            FancyBboxPatch(
                (x, y),
                nw,
                nh,
                boxstyle=f"round,pad=0,rounding_size={min(st['rx'], nh / 3.0)}",
                facecolor=col["fill"],
                edgecolor=col["stroke"],
                linewidth=lw,
                linestyle=ls,
                zorder=4,
            )
        )
        tx = x + st["pad_x"]
        ty = y + st["pad_y"] + st["font_size"] * 0.55
        fw = "bold" if st["font_weight"] in ("bold", "600") else "normal"
        pt_size = st["font_size"] * 0.72
        for li, ln in enumerate(n["wrapped_lines"]):
            ax.text(tx, ty + li * st["line_h"], ln, fontsize=pt_size, fontweight=fw, color=col["text"], va="center", zorder=5)
        if n.get("badge"):
            ax.text(tx, y + nh - st["pad_y"] - 4.0, n["badge"], fontsize=6.6, color=col["badge"], va="center", zorder=5)

    # Footer
    fy = canvas["footer_y"]
    ax.plot([mx, w - mx], [fy, fy], color="#CBD5E1", linewidth=0.9, zorder=2)
    cy = fy + 16.0
    for fl in canvas["footer_lines"]:
        fw = "bold" if fl["kind"] == "section" else "normal"
        fc = "#0F172A" if fl["kind"] == "section" else ("#92400E" if fl["kind"] == "uncertainty" else "#334155")
        ax.text(mx, cy, fl["text"], fontsize=7.4, fontweight=fw, color=fc, va="center", zorder=3)
        cy += 18.0
    max_d = max((n["depth"] for n in flat), default=0)
    meta_s = f"Deterministic Academic Mindmap | Nodes: {len(flat)} | Cross-links: {len(cross_links)} | Max depth: {max_d} | Layout: {canvas['layout']}"
    ax.text(mx, h - 14.0, meta_s, fontsize=6.8, color="#64748B", va="center", zorder=3)

    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    fig.savefig(png_path, dpi=150, facecolor="#FFFFFF")
    fig.savefig(pdf_path, facecolor="#FFFFFF")
    plt.close(fig)
    return os.path.isfile(png_path) and os.path.isfile(pdf_path)


def _hex_to_rgb(hx: str) -> Tuple[int, int, int]:
    hx = hx.lstrip("#")
    if len(hx) == 3:
        hx = "".join(c * 2 for c in hx)
    return int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)


def _render_pure_python_fallback(
    spec: Dict[str, Any],
    root: Dict[str, Any],
    flat: List[Dict[str, Any]],
    canvas: Dict[str, Any],
    png_path: str,
    pdf_path: str,
) -> bool:
    """Zero-dependency pure-Python valid PNG + valid PDF fallback."""
    # 1) Pure-Python PNG raster (scaled to <= 1200px wide for speed)
    cw, ch = canvas["width"], canvas["height"]
    scale = min(1.0, 1000.0 / max(1.0, cw))
    iw = max(320, int(round(cw * scale)))
    ih = max(200, int(round(ch * scale)))
    buf = bytearray([255] * (iw * ih * 3))

    def set_px(px: int, py: int, rgb: Tuple[int, int, int]) -> None:
        if 0 <= px < iw and 0 <= py < ih:
            off = (py * iw + px) * 3
            buf[off] = rgb[0]
            buf[off + 1] = rgb[1]
            buf[off + 2] = rgb[2]

    def fill_rect(x0: int, y0: int, rw: int, rh: int, fill: Tuple[int, int, int], stroke: Tuple[int, int, int]) -> None:
        x1, y1 = min(iw - 1, max(0, x0 + rw)), min(ih - 1, max(0, y0 + rh))
        xs, ys = max(0, x0), max(0, y0)
        for py in range(ys, y1):
            row_off = py * iw * 3
            for px in range(xs, x1):
                is_border = px <= xs + 1 or px >= x1 - 2 or py <= ys + 1 or py >= y1 - 2
                c = stroke if is_border else fill
                off = row_off + px * 3
                buf[off], buf[off + 1], buf[off + 2] = c

    def draw_line(x0: int, y0: int, x1: int, y1: int, rgb: Tuple[int, int, int]) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for s in range(steps + 1):
            px = int(round(x0 + (x1 - x0) * s / steps))
            py = int(round(y0 + (y1 - y0) * s / steps))
            set_px(px, py, rgb)
            set_px(px, py + 1, rgb)

    # Header band
    fill_rect(0, 0, iw, int(canvas["header_h"] * scale), (248, 250, 252), (226, 232, 240))
    node_map = {n["node_id"]: n for n in flat}
    for n in flat:
        if n["parent_id"]:
            p = node_map[n["parent_id"]]
            x1, y1, _, _, _, _, x2, y2 = _edge_bezier(p, n)
            draw_line(int(x1 * scale), int(y1 * scale), int(x2 * scale), int(y2 * scale), _hex_to_rgb(n["colors"]["stroke"]))
    for n in flat:
        fill_rect(
            int(n["x"] * scale),
            int(n["y"] * scale),
            max(8, int(n["w"] * scale)),
            max(6, int(n["h"] * scale)),
            _hex_to_rgb(n["colors"]["fill"]),
            _hex_to_rgb(n["colors"]["stroke"]),
        )

    def png_chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw_rows = bytearray()
    stride = iw * 3
    for y in range(ih):
        raw_rows.append(0)
        raw_rows.extend(buf[y * stride : (y + 1) * stride])
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", iw, ih, 8, 2, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(bytes(raw_rows), 6))
        + png_chunk(b"IEND", b"")
    )
    with open(png_path, "wb") as f:
        f.write(png_bytes)

    # 2) Pure-Python minimal valid vector PDF (%PDF-1.4)
    def pdf_esc(s: str) -> str:
        ascii_s = "".join(c if 32 <= ord(c) < 127 else "?" for c in s)
        return ascii_s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream_cmds: List[str] = ["1 1 1 rg", f"0 0 {cw:.1f} {ch:.1f} re f"]
    for n in flat:
        if n["parent_id"]:
            p = node_map[n["parent_id"]]
            x1, y1, c1x, c1y, c2x, c2y, x2, y2 = _edge_bezier(p, n)
            r, g, b = _hex_to_rgb(n["colors"]["stroke"])
            stream_cmds.append(f"{r/255:.3f} {g/255:.3f} {b/255:.3f} RG 1.5 w")
            stream_cmds.append(
                f"{x1:.1f} {ch - y1:.1f} m {c1x:.1f} {ch - c1y:.1f} {c2x:.1f} {ch - c2y:.1f} {x2:.1f} {ch - y2:.1f} c S"
            )
    for n in flat:
        fr, fg, fb = _hex_to_rgb(n["colors"]["fill"])
        sr, sg, sb = _hex_to_rgb(n["colors"]["stroke"])
        tr, tg, tb = _hex_to_rgb(n["colors"]["text"])
        ry = ch - (n["y"] + n["h"])
        stream_cmds.append(f"{fr/255:.3f} {fg/255:.3f} {fb/255:.3f} rg {sr/255:.3f} {sg/255:.3f} {sb/255:.3f} RG 1.2 w")
        stream_cmds.append(f"{n['x']:.1f} {ry:.1f} {n['w']:.1f} {n['h']:.1f} re B")
        stream_cmds.append(f"BT /F1 10 Tf {tr/255:.3f} {tg/255:.3f} {tb/255:.3f} rg {n['x'] + 8:.1f} {ch - n['y'] - 16:.1f} Td ({pdf_esc(n['node_id'] + ': ' + n['label'][:40])}) Tj ET")
    stream_bytes = ("\n".join(stream_cmds) + "\n").encode("latin-1", errors="replace")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {cw:.1f} {ch:.1f}] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n".encode("ascii"),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"endstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for ob in objs:
        offsets.append(len(out))
        out.extend(ob)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    with open(pdf_path, "wb") as f:
        f.write(bytes(out))
    return True


def _render_previews(
    svg_path: str,
    png_path: str,
    pdf_path: str,
    spec: Dict[str, Any],
    root: Dict[str, Any],
    flat: List[Dict[str, Any]],
    cross_links: List[Dict[str, Any]],
    canvas: Dict[str, Any],
    palette: Dict[str, Any],
    preferred_backend: str = "auto",
) -> str:
    backends = (
        ["cairosvg", "rsvg", "inkscape", "matplotlib", "pure_python"]
        if preferred_backend == "auto"
        else [preferred_backend, "matplotlib", "pure_python"]
    )
    for bk in backends:
        if bk == "cairosvg":
            try:
                import cairosvg
                cairosvg.svg2png(url=svg_path, write_to=png_path, scale=1.5)
                cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
                if os.path.isfile(png_path) and os.path.isfile(pdf_path):
                    return "cairosvg"
            except Exception:
                continue
        elif bk == "rsvg":
            if shutil.which("rsvg-convert"):
                try:
                    p1 = subprocess.run(["rsvg-convert", "-f", "png", "-d", "150", "-p", "150", svg_path, "-o", png_path], capture_output=True, timeout=45)
                    p2 = subprocess.run(["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path], capture_output=True, timeout=45)
                    if p1.returncode == 0 and p2.returncode == 0 and os.path.isfile(png_path) and os.path.isfile(pdf_path):
                        return "rsvg-convert"
                except Exception:
                    continue
        elif bk == "inkscape":
            if shutil.which("inkscape"):
                try:
                    p1 = subprocess.run(["inkscape", svg_path, "--export-type=png", f"--export-filename={png_path}", "--export-dpi=150"], capture_output=True, timeout=60)
                    p2 = subprocess.run(["inkscape", svg_path, "--export-type=pdf", f"--export-filename={pdf_path}"], capture_output=True, timeout=60)
                    if p1.returncode == 0 and p2.returncode == 0 and os.path.isfile(png_path) and os.path.isfile(pdf_path):
                        return "inkscape"
                except Exception:
                    continue
        elif bk == "matplotlib":
            if _render_matplotlib_previews(spec, root, flat, cross_links, canvas, palette, png_path, pdf_path):
                return "matplotlib"
        elif bk == "pure_python":
            if _render_pure_python_fallback(spec, root, flat, canvas, png_path, pdf_path):
                return "pure_python"
    return "none"


def _write_checkpoint(
    checkpoint_path: str,
    case_brief: Dict[str, Any],
    source_index: Dict[str, Any],
    compiled_json: Dict[str, Any],
    artifacts: Dict[str, str],
    render_backend: str,
) -> None:
    case_id = str(case_brief.get("case_id") or source_index.get("case_id") or "")
    req_fields = case_brief.get("required_contract_fields") or []
    sources_list = source_index.get("sources") or []
    uncertainties = list(compiled_json.get("uncertainties") or [])

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    prior_changes: List[Dict[str, Any]] = []
    if os.path.isfile(checkpoint_path):
        try:
            with open(checkpoint_path, "r", encoding="utf-8") as f:
                prev = json.load(f)
            if isinstance(prev.get("change_records"), list):
                prior_changes = prev["change_records"]
        except Exception:
            pass
    new_change = {
        "timestamp": now_iso,
        "stage": "compile_and_render_checkpoint",
        "action": f"Compiled multi-format mindmap ({compiled_json['stats']['node_count']} nodes, {compiled_json['stats']['cross_link_count']} cross-links) and rendered PNG/PDF previews via {render_backend}. Pending strict grounding verification.",
    }
    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": "partial_checkpoint",
        "title": compiled_json.get("title", ""),
        "archetype": compiled_json.get("archetype", ""),
        "layout": compiled_json.get("layout", ""),
        "preview_render_backend": render_backend,
        "artifacts": artifacts,
        "summary": {
            "node_count": compiled_json["stats"]["node_count"],
            "cross_link_count": compiled_json["stats"]["cross_link_count"],
            "max_depth": compiled_json["stats"]["max_depth"],
            "epistemic_breakdown": compiled_json["stats"]["epistemic_breakdown"],
            "overlap_count": compiled_json["canvas"]["overlap_count"],
        },
        "sources": [
            {
                "source_id": s.get("source_id"),
                "rel_path": s.get("rel_path"),
                "format": s.get("format"),
                "page_count": s.get("page_count"),
                "extraction_backend": s.get("extraction_backend"),
            }
            for s in sources_list
        ],
        "uncertainty": uncertainties,
        "change_records": prior_changes + [new_change],
    }

    # Populate any case-specific required output_contract fields honestly without fabricating data
    contract_defaults: Dict[str, Any] = {
        "mindmap_json": artifacts["mindmap_json"],
        "mindmap_md": artifacts["mindmap_md"],
        "mindmap_markdown": artifacts["mindmap_md"],
        "mindmap_mmd": artifacts["mindmap_mmd"],
        "mindmap_mermaid": artifacts["mindmap_mmd"],
        "mindmap_opml": artifacts["mindmap_opml"],
        "mindmap_svg": artifacts["mindmap_svg"],
        "mindmap_png": artifacts["mindmap_png"],
        "mindmap_pdf": artifacts["mindmap_pdf"],
        "mindmap": artifacts["mindmap_md"],
        "deliverable": artifacts["mindmap_md"],
        "outline": artifacts["mindmap_md"],
        "editable_files": [
            artifacts["mindmap_json"],
            artifacts["mindmap_md"],
            artifacts["mindmap_mmd"],
            artifacts["mindmap_opml"],
            artifacts["mindmap_svg"],
        ],
        "preview_files": [artifacts["mindmap_png"], artifacts["mindmap_pdf"]],
        "provenance": compiled_json.get("provenance_map", []),
        "source_mapping": compiled_json.get("provenance_map", []),
        "uncertainties": uncertainties,
        "limitations": [u for u in uncertainties],
    }
    for fld in req_fields:
        if fld not in result:
            if fld in contract_defaults:
                result[fld] = contract_defaults[fld]
            else:
                result[fld] = {
                    "mindmap_files": artifacts,
                    "node_count": compiled_json["stats"]["node_count"],
                    "note": "Populated by compile checkpoint; refine if task requires custom narrative text.",
                }

    os.makedirs(os.path.dirname(os.path.abspath(checkpoint_path)), exist_ok=True)
    with open(checkpoint_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


def compile_and_render(
    spec_path: str,
    out_dir: str,
    source_index_path: Optional[str] = None,
    case_brief_path: Optional[str] = None,
    layout_opt: str = "auto",
    mermaid_style: str = "auto",
    palette_name: str = "okabe_ito",
    preview_backend: str = "auto",
    init_checkpoint: Optional[str] = None,
) -> Dict[str, Any]:
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = json.load(f)

    source_index: Dict[str, Any] = {}
    if source_index_path and os.path.isfile(source_index_path):
        with open(source_index_path, "r", encoding="utf-8") as f:
            source_index = json.load(f)

    case_brief: Dict[str, Any] = {}
    if case_brief_path and os.path.isfile(case_brief_path):
        with open(case_brief_path, "r", encoding="utf-8") as f:
            case_brief = json.load(f)

    pal_key = palette_name if palette_name in PALETTES else str(spec.get("palette") or "okabe_ito")
    if pal_key not in PALETTES:
        pal_key = "okabe_ito"
    palette = PALETTES[pal_key]

    root, flat = _normalize_tree(spec, palette)

    # Determine layout mode
    if layout_opt in ("radial", "lr"):
        chosen_layout = layout_opt
    elif str(spec.get("layout", "")).lower() in ("radial", "lr"):
        chosen_layout = str(spec["layout"]).lower()
    else:
        chosen_layout = "radial" if len(root["children"]) >= 4 else "lr"

    cross_links = list(spec.get("cross_links") or [])
    uncertainties = list(spec.get("uncertainties") or [])
    title = str(spec.get("title") or root["label"])
    subtitle = str(spec.get("subtitle") or "")

    canvas = _layout_tree(root, flat, chosen_layout, title, subtitle, cross_links, uncertainties)

    os.makedirs(out_dir, exist_ok=True)
    p_json = os.path.join(out_dir, "mindmap.json")
    p_md = os.path.join(out_dir, "mindmap.md")
    p_mmd = os.path.join(out_dir, "mindmap.mmd")
    p_opml = os.path.join(out_dir, "mindmap.opml")
    p_svg = os.path.join(out_dir, "mindmap.svg")
    p_png = os.path.join(out_dir, "mindmap.png")
    p_pdf = os.path.join(out_dir, "mindmap.pdf")

    # Build clean serializable tree copy (removing internal scratch keys like _span_h)
    def clean_node(n: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "node_id": n["node_id"],
            "parent_id": n["parent_id"],
            "depth": n["depth"],
            "branch_index": n["branch_index"],
            "label": n["label"],
            "note": n["note"],
            "category": n["category"],
            "epistemic_type": n["epistemic_type"],
            "source_refs": n["source_refs"],
            "badge": n["badge"],
            "bbox": n["bbox"],
            "colors": n["colors"],
            "children": [clean_node(c) for c in n["children"]],
        }

    ep_counts: Dict[str, int] = {}
    for n in flat:
        ep_counts[n["epistemic_type"]] = ep_counts.get(n["epistemic_type"], 0) + 1

    provenance_map = [
        {
            "node_id": n["node_id"],
            "label": n["label"],
            "epistemic_type": n["epistemic_type"],
            "source_refs": n["source_refs"],
        }
        for n in flat
    ]

    compiled_json = {
        "schema_version": "1.0",
        "title": title,
        "subtitle": subtitle,
        "archetype": spec.get("archetype", "single_paper"),
        "language": spec.get("language", "en"),
        "layout": canvas["layout"],
        "palette": pal_key,
        "canvas": {
            "width": canvas["width"],
            "height": canvas["height"],
            "overlap_count": canvas["overlap_count"],
        },
        "stats": {
            "node_count": len(flat),
            "cross_link_count": len(cross_links),
            "max_depth": max((n["depth"] for n in flat), default=0),
            "root_branch_count": len(root["children"]),
            "epistemic_breakdown": ep_counts,
        },
        "root": clean_node(root),
        "cross_links": cross_links,
        "covered_sections": list(spec.get("covered_sections") or []),
        "omitted_sections": list(spec.get("omitted_sections") or []),
        "uncertainties": uncertainties,
        "provenance_map": provenance_map,
    }

    with open(p_json, "w", encoding="utf-8", newline="\n") as f:
        json.dump(compiled_json, f, ensure_ascii=False, indent=2)

    md_text = _export_markdown(spec, root, cross_links, uncertainties)
    with open(p_md, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_text)

    mmd_text = _export_mermaid(root, flat, cross_links, palette, style=mermaid_style)
    with open(p_mmd, "w", encoding="utf-8", newline="\n") as f:
        f.write(mmd_text)

    opml_text = _export_opml(spec, root, cross_links)
    with open(p_opml, "w", encoding="utf-8", newline="\n") as f:
        f.write(opml_text)

    svg_text = _export_svg(spec, root, flat, cross_links, canvas, palette)
    with open(p_svg, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg_text)

    render_backend = _render_previews(
        svg_path=p_svg,
        png_path=p_png,
        pdf_path=p_pdf,
        spec=spec,
        root=root,
        flat=flat,
        cross_links=cross_links,
        canvas=canvas,
        palette=palette,
        preferred_backend=preview_backend,
    )

    artifacts = {
        "mindmap_json": p_json,
        "mindmap_md": p_md,
        "mindmap_mmd": p_mmd,
        "mindmap_opml": p_opml,
        "mindmap_svg": p_svg,
        "mindmap_png": p_png,
        "mindmap_pdf": p_pdf,
    }

    if init_checkpoint:
        _write_checkpoint(
            checkpoint_path=init_checkpoint,
            case_brief=case_brief,
            source_index=source_index,
            compiled_json=compiled_json,
            artifacts=artifacts,
            render_backend=render_backend,
        )

    return {
        "status": "ok",
        "layout": canvas["layout"],
        "palette": pal_key,
        "canvas": {"width": canvas["width"], "height": canvas["height"], "overlap_count": canvas["overlap_count"]},
        "stats": compiled_json["stats"],
        "preview_render_backend": render_backend,
        "artifacts": artifacts,
        "checkpoint_written": init_checkpoint or None,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Deterministic Academic Mindmap Compiler, Layout Engine & Multi-Format Renderer.")
    ap.add_argument("--scaffold", action="store_true", help="Generate a provenance-anchored starter mindmap_spec.json")
    ap.add_argument("--source-index", default="/app/work/mindmap_source_index.json", help="Path to mindmap_source_index.json")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="Path to case_brief.json")
    ap.add_argument("--out-spec", default="/app/work/mindmap_spec.json", help="Output path for --scaffold mode")
    ap.add_argument("--spec", default="/app/work/mindmap_spec.json", help="Input mindmap_spec.json for compile mode")
    ap.add_argument("--out-dir", default="/app/output", help="Output directory for mindmap files & previews")
    ap.add_argument("--layout", choices=["auto", "radial", "lr"], default="auto", help="Tree layout geometry")
    ap.add_argument("--mermaid-style", choices=["auto", "mindmap", "flowchart"], default="auto", help="Mermaid export dialect")
    ap.add_argument("--palette", choices=["okabe_ito", "tol_muted"], default="okabe_ito", help="Colorblind-safe palette")
    ap.add_argument("--preview-backend", choices=["auto", "cairosvg", "rsvg", "inkscape", "matplotlib", "pure_python"], default="auto")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2 early /app/output/result.json checkpoint")
    args = ap.parse_args()

    if args.scaffold:
        spec = generate_scaffold(args.source_index, args.case_brief, args.out_spec)
        print(
            json.dumps(
                {
                    "status": "scaffold_created",
                    "out_spec": args.out_spec,
                    "branches": len(spec["root"]["children"]),
                    "layout": spec["layout"],
                    "archetype": spec["archetype"],
                },
                ensure_ascii=False,
            )
        )
        return

    res = compile_and_render(
        spec_path=args.spec,
        out_dir=args.out_dir,
        source_index_path=args.source_index,
        case_brief_path=args.case_brief,
        layout_opt=args.layout,
        mermaid_style=args.mermaid_style,
        palette_name=args.palette,
        preview_backend=args.preview_backend,
        init_checkpoint=args.init_checkpoint,
    )
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
