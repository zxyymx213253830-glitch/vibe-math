#!/usr/bin/env python3
"""Independent Strict Grounding, Structural, Visual & Harbor Contract Verifier for Academic Mindmaps.

Audits:
1. Tree & Graph Integrity (mindmap.json): acyclic connected tree, unique node IDs, valid cross-links,
   balanced depth & fanout, concise scannable node labels (flags prose walls >25 EN words / >45 ZH chars).
2. Multi-Format Editable Validity: Markmap Markdown (.md), Mermaid (.mmd mindmap/flowchart),
   OPML 2.0 XML (.opml), Layered SVG (.svg).
3. Visual Geometry & Accessibility (parsed directly from mindmap.svg + preview binaries):
   zero node-box overlaps, zero canvas clipping, WCAG 2.1 contrast >= 4.5:1,
   real verified PNG (\x89PNG + IHDR dimensions) and PDF (%PDF- + %%EOF) previews.
4. Scientific Grounding & Anti-Fabrication (against mindmap_source_index.json):
   every substantive node & cross-link has valid epistemic_type and verifiable locators
   (source_id, section_id, paragraph_id, page, verbatim quote), quantitative values exist in source
   (zero fabricated metrics), major substantive paper sections covered or transparently explained,
   and [NOT_REPORTED]/[UNREADABLE]/[CONFLICT] honesty verified.
5. Harbor Output Contract (result.json vs case.json): verbatim case_id, all required output_contract
   fields present, honest status/sources/uncertainty/change_records/artifacts.
"""

import argparse
import datetime
import json
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Set, Tuple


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
CRITICAL_SECTION_ROLES = {
    "methods",
    "experiments",
    "results",
    "limitations",
    "conclusion",
    "tasks_milestones",
    "decisions",
}

QUANT_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_.\-])(\d+(?:\.\d+)?)\s*(%|percent|x|×|ms|s|sec|min|h|hr|hours?|days?|weeks?|months?|Hz|kHz|MHz|GHz|KB|MB|GB|TB|nm|um|mm|cm|m|km|mg|g|kg|K|°C|dB|W|mW|V|mV|A|mA|tokens?|params?|M|B|patients?|subjects?|samples?|trials?|studies|papers?|datasets?|models?|baselines?|tasks?|epochs?|layers?|gpus?|cases?|experiments?|milestones?|万|亿|倍|毫秒|秒|小时|天|周|月|篇|项|例|次|组|层|轮)(?![A-Za-z0-9_]))"
    r"|(?:(?:[pPnN]|F1|AUC|ROC|BLEU|ROUGE|ACC|MAE|RMSE|MSE|R2|R\^2|SNR|PSNR|SSIM)\s*[<=>≤≥≈:]\s*(\d+(?:\.\d+)?))"
    r"|(?:[±≈]\s*(\d+(?:\.\d+)?))"
    r"|(?:\$(\d+(?:\.\d+)?)\s*[KMBkmb]?)"
    r"|(?:(?<![A-Za-z0-9_.\-])(\d+\.\d+)(?![A-Za-z0-9_.]))",
    re.IGNORECASE,
)

ALL_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?)(?![0-9.])")
HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _normalize_text(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\u2018\u2019\u201c\u201d\"'`]", "", s)
    s = re.sub(r"[\u2010-\u2015\-–—]", "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _normalize_alnum(s: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def _extract_contract_fields(case_data: Dict[str, Any]) -> List[str]:
    raw_oc = case_data.get("output_contract")
    fields: List[str] = []
    if isinstance(raw_oc, dict):
        if isinstance(raw_oc.get("required_fields"), list):
            fields = [str(x) for x in raw_oc["required_fields"] if x]
        elif isinstance(raw_oc.get("required"), list):
            fields = [str(x) for x in raw_oc["required"] if x]
        elif isinstance(raw_oc.get("fields"), list):
            for item in raw_oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    fields.append(str(item["name"]))
        elif isinstance(raw_oc.get("properties"), dict):
            fields = [str(k) for k in raw_oc["properties"].keys()]
        else:
            meta_keys = {"format", "description", "version", "notes", "schema"}
            fields = [str(k) for k in raw_oc.keys() if k not in meta_keys]
    elif isinstance(raw_oc, list):
        for item in raw_oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
    seen = set()
    uniq = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            uniq.append(f)
    return uniq


def _hex_to_rgb(hx: str) -> Optional[Tuple[int, int, int]]:
    m = HEX_COLOR_RE.match((hx or "").strip())
    if not m:
        return None
    body = m.group(1)
    if len(body) == 3:
        body = "".join(c * 2 for c in body)
    return int(body[0:2], 16), int(body[2:4], 16), int(body[4:6], 16)


def _wcag_contrast(hex1: str, hex2: str) -> Optional[float]:
    rgb1 = _hex_to_rgb(hex1)
    rgb2 = _hex_to_rgb(hex2)
    if not rgb1 or not rgb2:
        return None

    def rel_lum(rgb: Tuple[int, int, int]) -> float:
        vals = []
        for ch in rgb:
            c = ch / 255.0
            vals.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
        return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]

    l1, l2 = rel_lum(rgb1), rel_lum(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _count_label_density(label: str) -> Dict[str, Any]:
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", label))
    non_cjk = re.sub(r"[\u4e00-\u9fff]+", " ", label)
    en_words = len(re.findall(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*", non_cjk))
    weighted = en_words + cjk_chars / 1.8
    return {"en_words": en_words, "cjk_chars": cjk_chars, "weighted": round(weighted, 2)}


def _extract_quant_numbers(text: str) -> List[str]:
    # Strip structural references like p.2, S1, N2_1, CL1, v1.0 before extracting metrics
    cleaned = re.sub(r"\b(?:S\d+|N\d+(?:_\d+)*|CL\d+|p\.\s*\d+|v\d+\.\d+|sec_\d+|p_\d+)\b", " ", text or "", flags=re.IGNORECASE)
    found: List[str] = []
    for m in QUANT_RE.finditer(cleaned):
        for g in m.groups():
            if g and re.match(r"^\d+(?:\.\d+)?$", g):
                if g not in found:
                    found.append(g)
                break
    return found


def _extract_all_number_floats(text: str) -> Tuple[Set[str], Set[float]]:
    strs: Set[str] = set()
    flts: Set[float] = set()
    for m in ALL_NUM_RE.finditer(text or ""):
        tok = m.group(1)
        strs.add(tok)
        try:
            flts.add(float(tok))
        except ValueError:
            pass
    return strs, flts


def _number_in_corpus(num_str: str, corpus_strs: Set[str], corpus_flts: Set[float]) -> bool:
    if num_str in corpus_strs:
        return True
    try:
        val = float(num_str)
    except ValueError:
        return False
    for cf in corpus_flts:
        if abs(cf - val) <= 1e-6:
            return True
    return False


def _quote_matches(quote: str, target_text: str) -> bool:
    qn = _normalize_text(quote)
    tn = _normalize_text(target_text)
    if not qn:
        return True
    if qn in tn:
        return True
    qa = _normalize_alnum(quote)
    ta = _normalize_alnum(target_text)
    if qa and len(qa) >= 6 and qa in ta:
        return True
    return False


def _add_issue(bucket: List[Dict[str, Any]], severity: str, gate: str, code: str, message: str, item_id: Optional[str] = None) -> None:
    rec: Dict[str, Any] = {"severity": severity, "gate": gate, "code": code, "message": message}
    if item_id:
        rec["item_id"] = item_id
    bucket.append(rec)


def verify_all(
    mindmap_dir: str,
    source_index_path: str,
    case_json_path: Optional[str],
    result_json_path: Optional[str],
    out_report_path: Optional[str],
    update_result: bool = False,
) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    metrics: Dict[str, Any] = {}

    p_json = os.path.join(mindmap_dir, "mindmap.json")
    p_md = os.path.join(mindmap_dir, "mindmap.md")
    p_mmd = os.path.join(mindmap_dir, "mindmap.mmd")
    p_opml = os.path.join(mindmap_dir, "mindmap.opml")
    p_svg = os.path.join(mindmap_dir, "mindmap.svg")
    p_png = os.path.join(mindmap_dir, "mindmap.png")
    p_pdf = os.path.join(mindmap_dir, "mindmap.pdf")

    # Load source index
    if not os.path.isfile(source_index_path):
        _add_issue(issues, "ERROR", "grounding", "missing_source_index", f"Source index not found: {source_index_path}")
        sidx: Dict[str, Any] = {}
    else:
        with open(source_index_path, "r", encoding="utf-8") as f:
            sidx = json.load(f)

    # Load case.json
    case_data: Dict[str, Any] = {}
    if case_json_path and os.path.isfile(case_json_path):
        with open(case_json_path, "r", encoding="utf-8") as f:
            case_data = json.load(f)

    max_depth_limit = int(case_data.get("max_depth", 5))
    max_nodes_limit = int(case_data.get("max_nodes", 80))

    # Build lookup maps from source index
    sources_by_id = {s["source_id"]: s for s in sidx.get("sources", [])}
    sections_by_id = {s["section_id"]: s for s in sidx.get("sections", [])}
    paras_by_id = {p["paragraph_id"]: p for p in sidx.get("paragraphs", [])}
    source_full_text: Dict[str, str] = {}
    for p in sidx.get("paragraphs", []):
        source_full_text[p["source_id"]] = source_full_text.get(p["source_id"], "") + "\n" + p["text"]
    source_nums: Dict[str, Tuple[Set[str], Set[float]]] = {
        sid: _extract_all_number_floats(txt) for sid, txt in source_full_text.items()
    }
    para_nums: Dict[str, Tuple[Set[str], Set[float]]] = {
        pid: _extract_all_number_floats(p["text"]) for pid, p in paras_by_id.items()
    }
    all_corpus_strs: Set[str] = set()
    all_corpus_flts: Set[float] = set()
    for ss, ff in source_nums.values():
        all_corpus_strs |= ss
        all_corpus_flts |= ff

    # =========================================================================
    # GATE 1: Structural & Tree Integrity (mindmap.json)
    # =========================================================================
    mm: Dict[str, Any] = {}
    flat_nodes: List[Dict[str, Any]] = []
    node_by_id: Dict[str, Dict[str, Any]] = {}
    parent_edges: Set[Tuple[str, str]] = set()

    if not os.path.isfile(p_json):
        _add_issue(issues, "ERROR", "structure", "missing_mindmap_json", f"Missing {p_json}")
    else:
        try:
            with open(p_json, "r", encoding="utf-8") as f:
                mm = json.load(f)
        except Exception as e:
            _add_issue(issues, "ERROR", "structure", "invalid_mindmap_json", f"JSON parse error: {e}")

    root = mm.get("root") if isinstance(mm, dict) else None
    if not isinstance(root, dict):
        _add_issue(issues, "ERROR", "structure", "missing_root", "mindmap.json missing 'root' object")
    else:
        seen_ids: Set[str] = set()
        max_depth = 0
        bloated_nodes: List[str] = []

        def walk_tree(node: Dict[str, Any], depth: int, parent_id: Optional[str], path_ancestors: Set[str]) -> None:
            nonlocal max_depth
            nid = str(node.get("node_id") or "").strip()
            if not nid:
                _add_issue(issues, "ERROR", "structure", "missing_node_id", f"Node at depth {depth} missing node_id")
                return
            if nid in path_ancestors:
                _add_issue(issues, "ERROR", "structure", "cycle_detected", f"Cycle detected involving node '{nid}'", nid)
                return
            if nid in seen_ids:
                _add_issue(issues, "ERROR", "structure", "duplicate_node_id", f"Duplicate node_id '{nid}'", nid)
                return
            seen_ids.add(nid)
            max_depth = max(max_depth, depth)

            lbl = str(node.get("label") or "").strip()
            if not lbl:
                _add_issue(issues, "ERROR", "structure", "empty_node_label", f"Node '{nid}' has empty label", nid)
            else:
                dens = _count_label_density(lbl)
                if dens["en_words"] > 25 or dens["cjk_chars"] > 45 or dens["weighted"] > 26.0:
                    bloated_nodes.append(nid)
                    _add_issue(
                        issues,
                        "ERROR",
                        "structure",
                        "bloated_node_label",
                        f"Node '{nid}' label is too long/prose-like (en_words={dens['en_words']}, cjk_chars={dens['cjk_chars']}; limit <=25 EN words / <=45 ZH chars)",
                        nid,
                    )
                elif dens["en_words"] > 16 or dens["cjk_chars"] > 28:
                    _add_issue(
                        issues,
                        "WARNING",
                        "structure",
                        "verbose_node_label",
                        f"Node '{nid}' label is slightly verbose (en_words={dens['en_words']}, cjk_chars={dens['cjk_chars']})",
                        nid,
                    )

            entry = dict(node)
            entry["_computed_depth"] = depth
            entry["_computed_parent_id"] = parent_id
            flat_nodes.append(entry)
            node_by_id[nid] = entry
            if parent_id:
                parent_edges.add((parent_id, nid))

            new_anc = set(path_ancestors)
            new_anc.add(nid)
            for ch in node.get("children") or []:
                if isinstance(ch, dict):
                    walk_tree(ch, depth + 1, nid, new_anc)
                else:
                    _add_issue(issues, "ERROR", "structure", "invalid_child", f"Non-object child under '{nid}'", nid)

        walk_tree(root, 0, None, set())

        root_fanout = len(root.get("children") or [])
        metrics["node_count"] = len(flat_nodes)
        metrics["max_depth"] = max_depth
        metrics["root_branch_count"] = root_fanout
        metrics["bloated_node_count"] = len(bloated_nodes)

        if max_depth > max_depth_limit:
            _add_issue(issues, "ERROR", "structure", "depth_exceeded", f"Tree depth {max_depth} exceeds limit {max_depth_limit}")
        if len(flat_nodes) > max_nodes_limit:
            _add_issue(issues, "ERROR", "structure", "node_explosion", f"Node count {len(flat_nodes)} exceeds max_nodes limit {max_nodes_limit}")
        if root_fanout > 10:
            _add_issue(issues, "WARNING", "structure", "high_root_fanout", f"Root has {root_fanout} top-level branches (recommended 3-8)")
        if len(flat_nodes) < 3 and len(sidx.get("paragraphs", [])) >= 3:
            _add_issue(issues, "ERROR", "structure", "trivial_tree", f"Tree has only {len(flat_nodes)} nodes despite rich source material")

    # Cross-link structural validation
    cross_links = mm.get("cross_links") or []
    metrics["cross_link_count"] = len(cross_links)
    for i, cl in enumerate(cross_links, start=1):
        cid = str(cl.get("link_id") or f"CL{i}")
        fid = str(cl.get("from_id") or "")
        tid = str(cl.get("to_id") or "")
        rel = str(cl.get("relation") or "").strip().lower()
        if fid not in node_by_id:
            _add_issue(issues, "ERROR", "structure", "orphan_cross_link", f"Cross-link '{cid}' from_id '{fid}' not in tree", cid)
        if tid not in node_by_id:
            _add_issue(issues, "ERROR", "structure", "orphan_cross_link", f"Cross-link '{cid}' to_id '{tid}' not in tree", cid)
        if fid and fid == tid:
            _add_issue(issues, "ERROR", "structure", "self_loop_cross_link", f"Cross-link '{cid}' connects node '{fid}' to itself", cid)
        if rel not in VALID_RELATIONS:
            _add_issue(issues, "ERROR", "structure", "invalid_cross_link_relation", f"Cross-link '{cid}' has unsupported relation '{rel}'", cid)
        if (fid, tid) in parent_edges or (tid, fid) in parent_edges:
            _add_issue(issues, "WARNING", "structure", "redundant_cross_link", f"Cross-link '{cid}' duplicates direct parent-child edge ({fid}, {tid})", cid)

    # =========================================================================
    # GATE 2: Multi-Format Syntax & Consistency (.md, .mmd, .opml, .svg)
    # =========================================================================
    # 2a. Markdown
    if not os.path.isfile(p_md) or os.path.getsize(p_md) < 20:
        _add_issue(issues, "ERROR", "formats", "missing_or_empty_md", f"Missing or empty {p_md}")
    else:
        md_txt = open(p_md, "r", encoding="utf-8", errors="replace").read()
        if not re.search(r"^#\s+\S+", md_txt, re.M):
            _add_issue(issues, "ERROR", "formats", "invalid_md_outline", "mindmap.md missing top-level '# ' root heading")

    # 2b. Mermaid (.mmd)
    if not os.path.isfile(p_mmd) or os.path.getsize(p_mmd) < 15:
        _add_issue(issues, "ERROR", "formats", "missing_or_empty_mmd", f"Missing or empty {p_mmd}")
    else:
        mmd_txt = open(p_mmd, "r", encoding="utf-8", errors="replace").read()
        mmd_lines = [ln for ln in mmd_txt.splitlines() if ln.strip() and not ln.strip().startswith("%%")]
        if not mmd_lines:
            _add_issue(issues, "ERROR", "formats", "empty_mermaid", "mindmap.mmd has no diagram lines")
        else:
            hdr = mmd_lines[0].strip()
            is_mm = hdr == "mindmap"
            is_fc = bool(re.match(r"^(flowchart|graph)\s+(LR|RL|TD|TB|BT)\b", hdr))
            if not (is_mm or is_fc):
                _add_issue(issues, "ERROR", "formats", "invalid_mermaid_header", f"Invalid Mermaid header: '{hdr}' (expected 'mindmap' or 'flowchart LR')")
            elif is_mm:
                if not any("root(" in ln for ln in mmd_lines[1:4]):
                    _add_issue(issues, "ERROR", "formats", "invalid_mermaid_mindmap_root", "Mermaid mindmap missing root((...)) declaration")
            elif is_fc:
                has_edge = any("-->" in ln or ".->" in ln for ln in mmd_lines[1:])
                if len(flat_nodes) >= 2 and not has_edge:
                    _add_issue(issues, "ERROR", "formats", "mermaid_no_edges", "Mermaid flowchart contains no edges")
            # Check balanced quotes & brackets per line
            for li, ln in enumerate(mmd_lines[1:], start=2):
                if ln.count('"') % 2 != 0:
                    _add_issue(issues, "ERROR", "formats", "mermaid_unbalanced_quotes", f"Unbalanced quotes in mindmap.mmd line {li}: {ln[:60]}")
                if is_fc and (ln.count("[") != ln.count("]") or ln.count("(") != ln.count(")")):
                    _add_issue(issues, "ERROR", "formats", "mermaid_unbalanced_brackets", f"Unbalanced brackets in mindmap.mmd line {li}: {ln[:60]}")
                if re.search(r"-->\s*$", ln) or re.search(r"\.->\s*$", ln):
                    _add_issue(issues, "ERROR", "formats", "mermaid_dangling_arrow", f"Dangling arrow in mindmap.mmd line {li}: {ln[:60]}")

    # 2c. OPML 2.0 XML (.opml)
    if not os.path.isfile(p_opml) or os.path.getsize(p_opml) < 40:
        _add_issue(issues, "ERROR", "formats", "missing_or_empty_opml", f"Missing or empty {p_opml}")
    else:
        try:
            opml_root = ET.parse(p_opml).getroot()
            if opml_root.tag.lower() != "opml" or opml_root.attrib.get("version") != "2.0":
                _add_issue(issues, "ERROR", "formats", "invalid_opml_root", "mindmap.opml must have <opml version=\"2.0\"> root")
            body = opml_root.find("body")
            if body is None:
                _add_issue(issues, "ERROR", "formats", "invalid_opml_body", "mindmap.opml missing <body>")
            else:
                outlines_with_nid = [el for el in body.iter("outline") if el.attrib.get("node_id")]
                if flat_nodes and len(outlines_with_nid) < len(flat_nodes):
                    _add_issue(
                        issues,
                        "ERROR",
                        "formats",
                        "opml_node_count_mismatch",
                        f"OPML contains {len(outlines_with_nid)} node outlines vs {len(flat_nodes)} in mindmap.json",
                    )
        except ET.ParseError as e:
            _add_issue(issues, "ERROR", "formats", "invalid_opml_xml", f"OPML XML parse error: {e}")

    # =========================================================================
    # GATE 3: Visual Geometry, WCAG Contrast & Real PNG/PDF Preview Audit
    # =========================================================================
    svg_overlaps = 0
    svg_clips = 0
    wcag_fails = 0
    svg_node_count = 0

    if not os.path.isfile(p_svg) or os.path.getsize(p_svg) < 100:
        _add_issue(issues, "ERROR", "visual", "missing_or_empty_svg", f"Missing or empty {p_svg}")
    else:
        try:
            svg_root = ET.parse(p_svg).getroot()
            vb = svg_root.attrib.get("viewBox", "")
            vb_parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
            if len(vb_parts) != 4 or vb_parts[2] <= 0 or vb_parts[3] <= 0:
                _add_issue(issues, "ERROR", "visual", "invalid_svg_viewbox", f"Invalid SVG viewBox: '{vb}'")
                vb_x, vb_y, vb_w, vb_h = 0.0, 0.0, 1e9, 1e9
            else:
                vb_x, vb_y, vb_w, vb_h = vb_parts

            def local_tag(tag: str) -> str:
                return tag.split("}", 1)[-1].lower()

            boxes: List[Tuple[str, float, float, float, float]] = []
            for elem in svg_root.iter():
                if local_tag(elem.tag) == "g" and ("data-node-id" in elem.attrib or "mindmap-node" in elem.attrib.get("class", "")):
                    nid = elem.attrib.get("data-node-id") or elem.attrib.get("id", "unknown")
                    svg_node_count += 1
                    rect_el = None
                    text_el = None
                    for child in elem:
                        lt = local_tag(child.tag)
                        if lt == "rect" and rect_el is None:
                            rect_el = child
                        elif lt == "text" and text_el is None:
                            text_el = child
                    if rect_el is not None:
                        try:
                            rx = float(rect_el.attrib["x"])
                            ry = float(rect_el.attrib["y"])
                            rw = float(rect_el.attrib["width"])
                            rh = float(rect_el.attrib["height"])
                            boxes.append((nid, rx, ry, rw, rh))
                            if rx < vb_x - 0.5 or ry < vb_y - 0.5 or (rx + rw) > (vb_x + vb_w + 0.5) or (ry + rh) > (vb_y + vb_h + 0.5):
                                svg_clips += 1
                                _add_issue(issues, "ERROR", "visual", "svg_canvas_clipping", f"SVG node '{nid}' box ({rx},{ry},{rw},{rh}) clips outside viewBox ({vb_x},{vb_y},{vb_w},{vb_h})", nid)
                        except (KeyError, ValueError) as e:
                            _add_issue(issues, "ERROR", "visual", "invalid_svg_rect", f"Malformed <rect> in node '{nid}': {e}", nid)

                        fill_c = rect_el.attrib.get("fill", "")
                        text_c = text_el.attrib.get("fill", "") if text_el is not None else elem.attrib.get("data-text-color", "")
                        cr = _wcag_contrast(fill_c, text_c)
                        if cr is not None and cr < 4.5:
                            wcag_fails += 1
                            _add_issue(
                                issues,
                                "ERROR",
                                "visual",
                                "wcag_contrast_fail",
                                f"SVG node '{nid}' contrast ratio {cr:.2f}:1 ({text_c} on {fill_c}) is below WCAG AA 4.5:1",
                                nid,
                            )

            # Pairwise bounding-box overlap check directly from parsed SVG <rect> geometry
            for i in range(len(boxes)):
                id1, x1, y1, w1, h1 = boxes[i]
                for j in range(i + 1, len(boxes)):
                    id2, x2, y2, w2, h2 = boxes[j]
                    ox = min(x1 + w1, x2 + w2) - max(x1, x2)
                    oy = min(y1 + h1, y2 + h2) - max(y1, y2)
                    if ox > 0.5 and oy > 0.5:
                        svg_overlaps += 1
                        _add_issue(
                            issues,
                            "ERROR",
                            "visual",
                            "svg_box_overlap",
                            f"SVG node boxes '{id1}' and '{id2}' overlap by {ox:.1f}x{oy:.1f} px",
                            f"{id1}<->{id2}",
                        )

            if flat_nodes and svg_node_count < len(flat_nodes):
                _add_issue(issues, "ERROR", "visual", "svg_missing_nodes", f"SVG has {svg_node_count} node groups vs {len(flat_nodes)} in mindmap.json")
        except ET.ParseError as e:
            _add_issue(issues, "ERROR", "visual", "invalid_svg_xml", f"SVG XML parse error: {e}")

    metrics["svg_node_count"] = svg_node_count
    metrics["svg_overlap_count"] = svg_overlaps
    metrics["svg_clipping_count"] = svg_clips
    metrics["wcag_contrast_fail_count"] = wcag_fails

    # Real PNG preview check
    png_ok = False
    if not os.path.isfile(p_png):
        _add_issue(issues, "ERROR", "visual", "missing_png_preview", f"Missing rendered PNG preview: {p_png}")
    else:
        raw_png = open(p_png, "rb").read()
        if len(raw_png) < 512 or not raw_png.startswith(b"\x89PNG\r\n\x1a\n") or raw_png[12:16] != b"IHDR":
            _add_issue(issues, "ERROR", "visual", "invalid_png_preview", f"Corrupt or tiny PNG preview ({len(raw_png)} bytes)")
        else:
            pw, ph = struct.unpack(">II", raw_png[16:24])
            metrics["png_dimensions"] = [pw, ph]
            if pw < 200 or ph < 120:
                _add_issue(issues, "ERROR", "visual", "tiny_png_preview", f"PNG preview dimensions {pw}x{ph} too small for visual inspection")
            else:
                png_ok = True

    # Real PDF preview check
    pdf_ok = False
    if not os.path.isfile(p_pdf):
        _add_issue(issues, "ERROR", "visual", "missing_pdf_preview", f"Missing rendered PDF preview: {p_pdf}")
    else:
        raw_pdf = open(p_pdf, "rb").read()
        if len(raw_pdf) < 512 or not raw_pdf.startswith(b"%PDF-") or b"%%EOF" not in raw_pdf[-1024:]:
            _add_issue(issues, "ERROR", "visual", "invalid_pdf_preview", f"Corrupt or tiny PDF preview ({len(raw_pdf)} bytes)")
        else:
            metrics["pdf_bytes"] = len(raw_pdf)
            pdf_ok = True

    metrics["png_preview_valid"] = png_ok
    metrics["pdf_preview_valid"] = pdf_ok

    # =========================================================================
    # GATE 4: Scientific Grounding, Anti-Fabrication & Coverage Audit
    # =========================================================================
    cited_sections: Set[str] = set()
    grounded_nodes = 0
    quant_checked = 0
    quant_fabricated = 0

    def verify_source_refs(owner_id: str, owner_label: str, owner_note: str, epistemic: str, refs: List[Dict[str, Any]]) -> bool:
        nonlocal quant_checked, quant_fabricated
        if epistemic not in VALID_EPISTEMIC:
            _add_issue(issues, "ERROR", "grounding", "invalid_epistemic_type", f"Item '{owner_id}' has invalid epistemic_type '{epistemic}'", owner_id)

        is_not_reported = epistemic == "not_reported"
        if is_not_reported:
            comb = f"{owner_label} {owner_note}"
            if "[NOT_REPORTED]" not in comb and "[UNREADABLE]" not in comb:
                _add_issue(issues, "WARNING", "grounding", "missing_not_reported_tag", f"Item '{owner_id}' has epistemic_type='not_reported' but lacks explicit [NOT_REPORTED]/[UNREADABLE] marker", owner_id)
            return True

        if not refs:
            _add_issue(issues, "ERROR", "grounding", "missing_source_ref", f"Substantive item '{owner_id}' ('{owner_label[:40]}') has zero source_refs", owner_id)
            return False

        item_ok = True
        ref_para_ids: List[str] = []
        ref_source_ids: List[str] = []

        for r_i, ref in enumerate(refs):
            sid = str(ref.get("source_id") or "").strip()
            sec_id = str(ref.get("section_id") or "").strip()
            pid = str(ref.get("paragraph_id") or "").strip()
            pg = ref.get("page")
            quote = str(ref.get("quote") or "").strip()

            if not sid or sid not in sources_by_id:
                _add_issue(issues, "ERROR", "grounding", "invalid_source_id", f"Item '{owner_id}' ref[{r_i}] cites unknown source_id '{sid}'", owner_id)
                item_ok = False
                continue
            ref_source_ids.append(sid)

            if sec_id:
                if sec_id not in sections_by_id:
                    _add_issue(issues, "ERROR", "grounding", "invalid_section_id", f"Item '{owner_id}' ref[{r_i}] cites unknown section_id '{sec_id}'", owner_id)
                    item_ok = False
                elif sections_by_id[sec_id]["source_id"] != sid:
                    _add_issue(issues, "ERROR", "grounding", "section_source_mismatch", f"Item '{owner_id}' ref[{r_i}] section '{sec_id}' does not belong to '{sid}'", owner_id)
                    item_ok = False
                else:
                    cited_sections.add(sec_id)

            para_obj = None
            if pid:
                if pid not in paras_by_id:
                    _add_issue(issues, "ERROR", "grounding", "invalid_paragraph_id", f"Item '{owner_id}' ref[{r_i}] cites unknown paragraph_id '{pid}'", owner_id)
                    item_ok = False
                else:
                    para_obj = paras_by_id[pid]
                    if para_obj["source_id"] != sid:
                        _add_issue(issues, "ERROR", "grounding", "paragraph_source_mismatch", f"Item '{owner_id}' ref[{r_i}] paragraph '{pid}' does not belong to '{sid}'", owner_id)
                        item_ok = False
                    elif sec_id and para_obj["section_id"] != sec_id:
                        _add_issue(issues, "ERROR", "grounding", "paragraph_section_mismatch", f"Item '{owner_id}' ref[{r_i}] paragraph '{pid}' belongs to '{para_obj['section_id']}', not '{sec_id}'", owner_id)
                        item_ok = False
                    else:
                        cited_sections.add(para_obj["section_id"])
                        ref_para_ids.append(pid)

            if pg is not None:
                src_pc = sources_by_id[sid].get("page_count")
                if src_pc is not None and (not isinstance(pg, int) or pg < 1 or pg > src_pc):
                    _add_issue(issues, "ERROR", "grounding", "invalid_page_locator", f"Item '{owner_id}' ref[{r_i}] page {pg} out of range [1..{src_pc}] for {sid}", owner_id)
                    item_ok = False
                if para_obj is not None and para_obj.get("page") is not None and pg != para_obj["page"]:
                    _add_issue(issues, "ERROR", "grounding", "page_paragraph_mismatch", f"Item '{owner_id}' ref[{r_i}] claims page {pg} but paragraph '{pid}' is on page {para_obj['page']}", owner_id)
                    item_ok = False

            if quote:
                target_txt = para_obj["text"] if para_obj is not None else source_full_text.get(sid, "")
                if not _quote_matches(quote, target_txt):
                    _add_issue(
                        issues,
                        "ERROR",
                        "grounding",
                        "quote_mismatch",
                        f"Item '{owner_id}' ref[{r_i}] verbatim quote not found in cited {pid or sid}: '{quote[:65]}'",
                        owner_id,
                    )
                    item_ok = False

        # Quantitative Anti-Fabrication Check
        qnums = _extract_quant_numbers(f"{owner_label} {owner_note}")
        if qnums:
            local_strs: Set[str] = set()
            local_flts: Set[float] = set()
            for pid in ref_para_ids:
                ps, pf = para_nums.get(pid, (set(), set()))
                local_strs |= ps
                local_flts |= pf
            src_strs: Set[str] = set()
            src_flts: Set[float] = set()
            for sid in ref_source_ids:
                ss, sf = source_nums.get(sid, (set(), set()))
                src_strs |= ss
                src_flts |= sf
            for qn in qnums:
                quant_checked += 1
                if ref_para_ids and _number_in_corpus(qn, local_strs, local_flts):
                    continue
                if _number_in_corpus(qn, src_strs, src_flts):
                    if ref_para_ids:
                        _add_issue(issues, "WARNING", "grounding", "metric_in_other_paragraph", f"Item '{owner_id}' metric '{qn}' appears in cited source {ref_source_ids} but not in cited paragraph {ref_para_ids}", owner_id)
                    continue
                if _number_in_corpus(qn, all_corpus_strs, all_corpus_flts):
                    _add_issue(issues, "WARNING", "grounding", "metric_in_uncited_source", f"Item '{owner_id}' metric '{qn}' appears in another source document, not in its own cited source_refs", owner_id)
                else:
                    quant_fabricated += 1
                    _add_issue(
                        issues,
                        "ERROR",
                        "grounding",
                        "fabricated_or_ungrounded_metric",
                        f"Item '{owner_id}' reports quantitative value '{qn}' that does NOT appear in any indexed source document",
                        owner_id,
                    )
                    item_ok = False

        return item_ok

    for n in flat_nodes:
        ok = verify_source_refs(
            owner_id=n["node_id"],
            owner_label=str(n.get("label", "")),
            owner_note=str(n.get("note", "")),
            epistemic=str(n.get("epistemic_type", "")).strip().lower(),
            refs=list(n.get("source_refs") or []),
        )
        if ok:
            grounded_nodes += 1

    for i, cl in enumerate(cross_links, start=1):
        cid = str(cl.get("link_id") or f"CL{i}")
        verify_source_refs(
            owner_id=cid,
            owner_label=str(cl.get("label", "")),
            owner_note="",
            epistemic=str(cl.get("epistemic_type", "summary")).strip().lower(),
            refs=list(cl.get("source_refs") or []),
        )

    metrics["grounded_node_ratio"] = round(grounded_nodes / float(len(flat_nodes)), 4) if flat_nodes else 0.0
    metrics["quant_values_checked"] = quant_checked
    metrics["quant_fabricated_count"] = quant_fabricated

    # Major Section Coverage Gate
    omitted_map = {
        str(o.get("section_id")): str(o.get("reason", "")).strip()
        for o in (mm.get("omitted_sections") or [])
        if isinstance(o, dict) and o.get("section_id")
    }
    major_secs = sidx.get("major_sections_summary") or []
    covered_count = 0
    dropped_critical: List[str] = []
    for sec in major_secs:
        sec_id = sec["section_id"]
        role = sec.get("canonical_role", "general")
        if sec_id in cited_sections or (sec_id in omitted_map and omitted_map[sec_id]):
            covered_count += 1
        else:
            if role in CRITICAL_SECTION_ROLES:
                dropped_critical.append(sec_id)
                _add_issue(
                    issues,
                    "ERROR",
                    "coverage",
                    "dropped_major_section",
                    f"Major substantive section '{sec_id}' ('{sec['heading']}', role={role}) has 0 citing nodes and no explanation in omitted_sections",
                    sec_id,
                )
            else:
                _add_issue(
                    issues,
                    "WARNING",
                    "coverage",
                    "uncovered_section",
                    f"Section '{sec_id}' ('{sec['heading']}') has 0 citing nodes and is not listed in omitted_sections",
                    sec_id,
                )

    cov_ratio = round(covered_count / float(len(major_secs)), 4) if major_secs else 1.0
    metrics["major_section_coverage_ratio"] = cov_ratio
    metrics["dropped_critical_sections"] = dropped_critical
    if major_secs and cov_ratio < 0.60:
        _add_issue(issues, "ERROR", "coverage", "low_section_coverage", f"Only {covered_count}/{len(major_secs)} ({cov_ratio*100:.1f}%) major source sections are covered or accounted for")

    # Honesty check on source-level unreadable/conflict warnings
    mm_uncertainties = mm.get("uncertainties") or []
    src_unreadable = sidx.get("unreadable_or_unsupported") or []
    if src_unreadable and not mm_uncertainties:
        _add_issue(issues, "WARNING", "grounding", "unreported_source_warnings", f"Source intake flagged {len(src_unreadable)} unreadable/unsupported file(s), but mindmap uncertainties list is empty")

    # =========================================================================
    # GATE 5: Harbor result.json Output Contract Gate
    # =========================================================================
    result_obj: Optional[Dict[str, Any]] = None
    if result_json_path:
        if not os.path.isfile(result_json_path):
            _add_issue(issues, "ERROR", "contract", "missing_result_json", f"Missing Harbor result.json at {result_json_path}")
        else:
            try:
                with open(result_json_path, "r", encoding="utf-8") as f:
                    result_obj = json.load(f)
            except Exception as e:
                _add_issue(issues, "ERROR", "contract", "invalid_result_json", f"Failed to parse result.json: {e}")

        if isinstance(result_obj, dict):
            expected_cid = str(case_data.get("case_id", ""))
            actual_cid = str(result_obj.get("case_id", ""))
            if expected_cid and actual_cid != expected_cid:
                _add_issue(issues, "ERROR", "contract", "case_id_mismatch", f"result.json case_id='{actual_cid}' does not match case.json case_id='{expected_cid}'")

            for req_key in ("status", "sources", "uncertainty", "change_records", "artifacts"):
                if req_key not in result_obj or result_obj[req_key] is None:
                    _add_issue(issues, "ERROR", "contract", "missing_harbor_field", f"result.json missing required Harbor field '{req_key}'")

            for cf in _extract_contract_fields(case_data):
                if cf not in result_obj or result_obj[cf] is None or result_obj[cf] == "":
                    _add_issue(issues, "ERROR", "contract", "missing_output_contract_field", f"result.json missing required output_contract field '{cf}'")

            arts = result_obj.get("artifacts")
            if isinstance(arts, dict):
                for ak, apath in arts.items():
                    if isinstance(apath, str) and not os.path.isfile(apath):
                        _add_issue(issues, "ERROR", "contract", "missing_artifact_file", f"Artifact '{ak}' listed in result.json does not exist: {apath}")

    errors = [x for x in issues if x["severity"] == "ERROR"]
    warnings = [x for x in issues if x["severity"] == "WARNING"]
    passed = len(errors) == 0

    report = {
        "schema_version": "1.0",
        "passed": passed,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "metrics": metrics,
        "errors": errors,
        "warnings": warnings,
    }

    if out_report_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_report_path)), exist_ok=True)
        with open(out_report_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    if update_result and result_json_path and isinstance(result_obj, dict):
        now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        result_obj["status"] = "complete" if passed else "failed_verification"
        result_obj["verification"] = {
            "passed": passed,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "metrics": metrics,
            "report_path": out_report_path,
        }
        crs = result_obj.get("change_records")
        if not isinstance(crs, list):
            crs = []
        crs.append({
            "timestamp": now_iso,
            "stage": "strict_grounding_and_visual_verification",
            "action": f"Verification {'PASSED' if passed else 'FAILED'} (errors={len(errors)}, warnings={len(warnings)}, overlaps={svg_overlaps}, grounded_ratio={metrics.get('grounded_node_ratio')}).",
        })
        result_obj["change_records"] = crs
        with open(result_json_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result_obj, f, ensure_ascii=False, indent=2)

    return report


def main() -> None:
    ap = argparse.ArgumentParser(description="Independent strict grounding, visual & Harbor contract verifier for Academic Mindmaps.")
    ap.add_argument("--mindmap-dir", default="/app/output", help="Directory containing mindmap.{json,md,mmd,opml,svg,png,pdf}")
    ap.add_argument("--source-index", default="/app/work/mindmap_source_index.json", help="Path to mindmap_source_index.json")
    ap.add_argument("--case-json", default="/input/case.json", help="Path to /input/case.json")
    ap.add_argument("--result-json", default="/app/output/result.json", help="Path to /app/output/result.json")
    ap.add_argument("--out-report", default="/app/work/verify_report.json", help="Output verification report JSON")
    ap.add_argument("--update-result", action="store_true", help="Write verification summary & final status back into result.json")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any ERROR gate fails")
    args = ap.parse_args()

    report = verify_all(
        mindmap_dir=args.mindmap_dir,
        source_index_path=args.source_index,
        case_json_path=args.case_json,
        result_json_path=args.result_json,
        out_report_path=args.out_report,
        update_result=args.update_result,
    )
    print(
        json.dumps(
            {
                "passed": report["passed"],
                "error_count": report["error_count"],
                "warning_count": report["warning_count"],
                "metrics": report["metrics"],
                "out_report": args.out_report,
            },
            ensure_ascii=False,
        )
    )
    if args.strict and not report["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
