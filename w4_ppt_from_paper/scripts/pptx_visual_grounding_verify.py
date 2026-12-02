#!/usr/bin/env python3
"""Script 3: Dual PPTX Visual-Layout & Scientific-Grounding Verifier (Zero External Deps).

Directly inspects the compiled /app/output/presentation.pptx (stdlib zipfile + XML),
rendered PDF & PNG previews, /app/output/slide_evidence_map.json, and /app/output/result.json
against /app/work/paper_deck_index.json and /input/case.json.

Gates:
  1. OOXML Structure, Editability & Template Fidelity
  2. Visual Geometry (Bounding-Box Overlaps, Canvas Clipping, Min Font Size, Text Density, PDF/PNG Previews)
  3. Speaker Notes Presence & Non-Duplication (catches missing or copy-pasted notes)
  4. Scientific Grounding & Attribution (verifies metrics, Fig/Table IDs, schematic vs empirical badges,
     locator validity, verbatim quotes, and mandatory limitations/spine coverage directly from PPTX XML)
  5. Harbor Runtime Contract (verbatim case_id, all output_contract keys, status/sources/uncertainty/change_records)
"""

import argparse
import json
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "resources"))

EMU_PER_INCH = 914400.0

XML_NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

FIG_CITE_RE = re.compile(r"\b(?:Figure|Fig\.?)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)|图\s*([S]?\d+[a-zA-Z]?)", re.IGNORECASE)
TAB_CITE_RE = re.compile(r"\b(?:Table|Tab\.?)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)|表\s*([S]?\d+[a-zA-Z]?)", re.IGNORECASE)

METRIC_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"(\s*(?:%|pp|pct|ms|us|ns|sec|min|hr|Hz|kHz|MHz|GHz|KB|MB|GB|TB|"
    r"B|M|K|params|FLOPs|GFLOPs|TFLOPs|dB|mW|W|kW|V|mV|A|mA|nm|um|mm|cm|km|"
    r"fps|FPS|tok/s|tokens/s|x|X|×|倍))?"
    r"(?![A-Za-z0-9_])"
)

ALL_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![0-9.])")


def load_json(path):
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return json.load(f)


def load_rubric():
    return load_json(os.path.join(RESOURCES_DIR, "pptx_quality_rubric.json")) or {}


def norm_ws(text):
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def tokenize_words(text):
    return re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", (text or "").lower())


def count_en_words_and_cjk(text):
    en = len(re.findall(r"[A-Za-z0-9]+(?:['\-][A-Za-z0-9]+)*", text or ""))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    return en, cjk


def normalize_num_forms(num_str):
    """Return canonical string forms for a numeric literal without loose rounding."""
    s = (num_str or "").replace(",", "").lstrip("+").strip()
    forms = {s}
    if s.startswith("-"):
        forms.add(s[1:])
    try:
        f = float(s)
        forms.add(f"{f:g}")
        if f.is_integer():
            forms.add(str(int(f)))
    except ValueError:
        pass
    return forms


def build_paper_ground_truth(paper_index):
    """Build exact searchable ground-truth sets from paper_deck_index.json."""
    gt = {
        "section_ids": {"sec_00_preamble"},
        "paragraph_ids": set(),
        "page_count": max(1, int(((paper_index or {}).get("paper_meta") or {}).get("page_count", 1))),
        "figure_nums": set(),
        "figure_types": {},
        "table_nums": set(),
        "numbers": set(),
        "full_text_chunks": [],
        "section_text_map": {},
        "has_limitations": False,
    }
    if not paper_index:
        return gt

    meta = paper_index.get("paper_meta") or {}
    for k in ("title", "authors"):
        if meta.get(k):
            gt["full_text_chunks"].append(str(meta[k]))

    for sec in paper_index.get("sections") or []:
        sid = sec.get("section_id")
        if sid:
            gt["section_ids"].add(sid)
        sec_buf = [sec.get("heading", "")]
        for p in sec.get("paragraphs") or []:
            if p.get("paragraph_id"):
                gt["paragraph_ids"].add(p["paragraph_id"])
            txt = p.get("text", "")
            sec_buf.append(txt)
            gt["full_text_chunks"].append(txt)
        gt["section_text_map"][sid] = " ".join(sec_buf)

    for fig in paper_index.get("figures") or []:
        fid = str(fig.get("figure_id", ""))
        m = FIG_CITE_RE.search(fid)
        num = (m.group(1) or m.group(2)) if m else fid
        if num:
            gt["figure_nums"].add(num.lower())
            gt["figure_types"][num.lower()] = fig.get("visual_type", "unclassified_visual")
        gt["figure_types"][fid.lower()] = fig.get("visual_type", "unclassified_visual")
        gt["full_text_chunks"].append(fig.get("caption", ""))

    for tab in paper_index.get("tables") or []:
        tid = str(tab.get("table_id", ""))
        m = TAB_CITE_RE.search(tid)
        num = (m.group(1) or m.group(2)) if m else tid
        if num:
            gt["table_nums"].add(num.lower())
        gt["full_text_chunks"].append(tab.get("caption", ""))
        gt["full_text_chunks"].append(tab.get("raw_text", ""))
        for row in [tab.get("headers") or []] + (tab.get("rows") or []):
            gt["full_text_chunks"].append(" ".join(str(c) for c in row))

    for eq in paper_index.get("equations") or []:
        gt["full_text_chunks"].append(eq.get("text", ""))

    lims = paper_index.get("limitations") or []
    gt["has_limitations"] = len(lims) > 0
    for lim in lims:
        gt["full_text_chunks"].append(lim.get("quote", ""))

    joined = "\n".join(gt["full_text_chunks"])
    gt["full_text_norm"] = norm_ws(joined)
    gt["full_tokens"] = set(tokenize_words(joined))
    for m in ALL_NUMBER_RE.finditer(joined):
        gt["numbers"].update(normalize_num_forms(m.group(1)))
    return gt


def strip_structural_chrome_numbers(text):
    """Remove benign structural slide/notes chrome before metric grounding checks."""
    s = text or ""
    # Remove pacing budgets, slide numbers, stage/kicker labels, locators, and IDs
    s = re.sub(r"\[Pacing Budget\]\s*~?\d+\s*s\b", " ", s, flags=re.I)
    s = re.sub(r"~?\b\d+\s*s\b(?=\s*$)", " ", s)
    s = re.sub(r"\b\d+\s*/\s*\d+\b", " ", s)
    s = re.sub(r"\b(?:Stage|Step|Slide|Part|Phase|Sec\.?|Section|Eq\.?|Equation|S)\s*0?\d+\b", " ", s, flags=re.I)
    s = re.sub(r"\b(?:Figure|Fig\.?|Table|Tab\.?)\s*[S]?\d+[a-zA-Z]?(?:\.\d+)?\b", " ", s, flags=re.I)
    s = re.sub(r"(?:图|表|第)\s*\d+\s*[页节步项]?", " ", s)
    s = re.sub(r"\bp\.\s*\d+(?:\s*[-–]\s*\d+)?\b", " ", s, flags=re.I)
    s = re.sub(r"\bsec_\d+[a-z0-9_]*\b", " ", s, flags=re.I)
    s = re.sub(r"\bp\d+_b\d+\b", " ", s, flags=re.I)
    s = re.sub(r"\b\d+\s*-\s*part\b", " ", s, flags=re.I)
    s = re.sub(r"\b\d+\s*(?:-|\s)?(?:minute|minutes|min)\s+(?:oral|talk|presentation|lightning|seminar|defense)\b", " ", s, flags=re.I)
    s = re.sub(r"\b(?:16:9|4:3)\b", " ", s)
    s = re.sub(r"\b0?\d+\s*/\s*[A-Z]", " ", s)
    return s


def extract_candidate_metrics(text, allowed_structural_nums):
    """Extract empirical metric tokens from text (skipping small bare prose ordinals and structural numbers)."""
    cleaned = strip_structural_chrome_numbers(text)
    found = []
    for m in METRIC_TOKEN_RE.finditer(cleaned):
        val = m.group(1)
        unit = (m.group(2) or "").strip()
        raw = (val + (" " + unit if unit else "")).strip()
        # Keep if it has an explicit unit, a decimal point, scientific notation, or >= 2 digits
        digits_only = val.replace(",", "").lstrip("+-")
        has_decimal_or_sci = ("." in digits_only) or ("e" in digits_only.lower())
        if not unit and not has_decimal_or_sci:
            # Bare integer: check only >= 10 (avoiding "2-column", "3 takeaways", "1 sentence")
            try:
                if abs(int(digits_only)) < 10:
                    continue
            except ValueError:
                continue
        forms = normalize_num_forms(val)
        if forms & allowed_structural_nums:
            continue
        found.append((val, unit, raw))
    return found


def parse_pptx_for_audit(pptx_path):
    """Parse actual compiled .pptx ZIP/XML into slide geometry, fonts, text, tables, pictures, and notes."""
    parsed = {
        "valid_zip": False,
        "xml_errors": [],
        "canvas_emu": (12192000, 6858000),
        "slides": [],
    }
    if not os.path.isfile(pptx_path):
        parsed["xml_errors"].append(f"PPTX file does not exist: {pptx_path}")
        return parsed
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            parsed["valid_zip"] = True
            names = set(zf.namelist())
            for req in ("[Content_Types].xml", "ppt/presentation.xml"):
                if req not in names:
                    parsed["xml_errors"].append(f"Missing required OOXML part: {req}")
            if parsed["xml_errors"]:
                return parsed

            pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
            ssz = pres_root.find("p:sldSz", XML_NS)
            if ssz is not None:
                parsed["canvas_emu"] = (int(ssz.attrib.get("cx", "12192000")), int(ssz.attrib.get("cy", "6858000")))

            slide_files = sorted(
                (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)", os.path.basename(s)).group(1)),
            )

            for s_idx, sf in enumerate(slide_files, start=1):
                try:
                    s_root = ET.fromstring(zf.read(sf))
                except Exception as exc:
                    parsed["xml_errors"].append(f"Malformed slide XML {sf}: {exc}")
                    continue

                shapes = []
                title_texts = []
                body_texts = []
                footer_texts = []
                table_texts = []
                all_texts = []
                font_records = []
                bullet_count = 0
                has_table = False
                pic_coverages = []
                canvas_area = float(parsed["canvas_emu"][0] * parsed["canvas_emu"][1]) or 1.0

                sp_tree = s_root.find(".//p:spTree", XML_NS)
                if sp_tree is not None:
                    for node in list(sp_tree):
                        tag = node.tag.split("}")[-1]
                        if tag not in ("sp", "pic", "graphicFrame"):
                            continue

                        c_nv = node.find(".//p:cNvPr", XML_NS)
                        sp_name = c_nv.attrib.get("name", f"{tag}_{len(shapes)+1}") if c_nv is not None else f"{tag}_{len(shapes)+1}"
                        ph = node.find(".//p:nvPr/p:ph", XML_NS)
                        ph_type = ph.attrib.get("type", "") if ph is not None else ""

                        xfrm = node.find("p:xfrm", XML_NS) if tag == "graphicFrame" else node.find(".//p:spPr/a:xfrm", XML_NS)
                        bbox = None
                        if xfrm is not None:
                            off = xfrm.find("a:off", XML_NS)
                            ext = xfrm.find("a:ext", XML_NS)
                            if off is not None and ext is not None:
                                x = int(off.attrib.get("x", "0"))
                                y = int(off.attrib.get("y", "0"))
                                cx = int(ext.attrib.get("cx", "0"))
                                cy = int(ext.attrib.get("cy", "0"))
                                bbox = (x, y, cx, cy)

                        is_decor = sp_name.lower().startswith("decor_") or (
                            bbox is not None and (bbox[2] < int(0.08 * EMU_PER_INCH) or bbox[3] < int(0.08 * EMU_PER_INCH))
                        )
                        is_title = sp_name.lower() == "slide_title" or ph_type in ("title", "ctrTitle")
                        is_chrome = any(k in sp_name.lower() for k in ("footer", "kicker", "caption", "badge")) or ph_type in ("ftr", "sldNum", "dt")

                        if tag == "pic" and bbox is not None:
                            pic_coverages.append((bbox[2] * bbox[3]) / canvas_area)

                        if tag == "graphicFrame" and node.find(".//a:tbl", XML_NS) is not None:
                            has_table = True

                        # Extract text runs & font sizes
                        shape_paras = []
                        for p_el in node.findall(".//a:p", XML_NS):
                            p_txt = "".join(t.text or "" for t in p_el.findall(".//a:t", XML_NS)).strip()
                            if p_txt:
                                shape_paras.append(p_txt)
                                if p_txt.startswith(("-", "•", "* ", "·")) or p_el.find("a:pPr/a:buChar", XML_NS) is not None:
                                    bullet_count += 1
                            for r_el in p_el.findall("a:r", XML_NS):
                                r_txt = "".join(t.text or "" for t in r_el.findall("a:t", XML_NS)).strip()
                                if not r_txt:
                                    continue
                                rpr = r_el.find("a:rPr", XML_NS)
                                if rpr is not None and "sz" in rpr.attrib:
                                    sz_pt = int(rpr.attrib["sz"]) / 100.0
                                    role = "title" if is_title else ("chrome" if is_chrome else ("table" if tag == "graphicFrame" else "body"))
                                    font_records.append({"shape": sp_name, "role": role, "size_pt": sz_pt, "sample": r_txt[:40]})

                        joined_sp = "\n".join(shape_paras)
                        if joined_sp:
                            all_texts.append(joined_sp)
                            if is_title:
                                title_texts.append(joined_sp)
                            elif is_chrome:
                                footer_texts.append(joined_sp)
                            elif tag == "graphicFrame":
                                table_texts.append(joined_sp)
                            else:
                                body_texts.append(joined_sp)

                        shapes.append({
                            "tag": tag,
                            "name": sp_name,
                            "bbox": bbox,
                            "is_decor": is_decor,
                            "text_len": len(joined_sp),
                        })

                # Notes slide
                notes_part = f"ppt/notesSlides/notesSlide{s_idx}.xml"
                notes_text = ""
                if notes_part in names:
                    try:
                        n_root = ET.fromstring(zf.read(notes_part))
                        # Only extract body placeholder text (skip slide number field)
                        n_paras = []
                        for sp in n_root.findall(".//p:sp", XML_NS):
                            ph = sp.find(".//p:nvPr/p:ph", XML_NS)
                            if ph is not None and ph.attrib.get("type") == "sldNum":
                                continue
                            for p_el in sp.findall(".//a:p", XML_NS):
                                t = "".join(x.text or "" for x in p_el.findall(".//a:t", XML_NS)).strip()
                                if t:
                                    n_paras.append(t)
                        notes_text = "\n".join(n_paras).strip()
                    except Exception as exc:
                        parsed["xml_errors"].append(f"Malformed notes XML {notes_part}: {exc}")

                parsed["slides"].append({
                    "slide_num": s_idx,
                    "part": sf,
                    "shapes": shapes,
                    "title_text": "\n".join(title_texts),
                    "body_text": "\n".join(body_texts),
                    "table_text": "\n".join(table_texts),
                    "footer_text": "\n".join(footer_texts),
                    "all_text": "\n".join(all_texts),
                    "notes_text": notes_text,
                    "font_records": font_records,
                    "bullet_count": bullet_count,
                    "has_table": has_table,
                    "max_pic_coverage": max(pic_coverages) if pic_coverages else 0.0,
                })
    except zipfile.BadZipFile:
        parsed["xml_errors"].append(f"Invalid ZIP / corrupt PPTX file: {pptx_path}")
    except Exception as exc:
        parsed["xml_errors"].append(f"Failed reading PPTX: {exc}")
    return parsed


def check_png_file(png_path, min_w, min_h):
    if not os.path.isfile(png_path):
        return False, "file missing", (0, 0)
    sz = os.path.getsize(png_path)
    if sz < 1024:
        return False, f"file too small ({sz} bytes)", (0, 0)
    with open(png_path, "rb") as f:
        hdr = f.read(32)
    if not hdr.startswith(b"\x89PNG\r\n\x1a\n") or len(hdr) < 24:
        return False, "invalid PNG magic header", (0, 0)
    w, h = struct.unpack(">II", hdr[16:24])
    if w < min_w or h < min_h:
        return False, f"resolution {w}x{h} below minimum {min_w}x{min_h}", (w, h)
    return True, "ok", (w, h)


def main():
    ap = argparse.ArgumentParser(description="Script 3: Dual Visual-Layout & Scientific-Grounding PPTX Verifier.")
    ap.add_argument("--pptx", required=True, help="Compiled presentation.pptx path.")
    ap.add_argument("--pdf", default=None, help="Rendered presentation.pdf path.")
    ap.add_argument("--preview-dir", default=None, help="Directory with slide_01.png .. slide_NN.png.")
    ap.add_argument("--evidence-map", required=True, help="Path to slide_evidence_map.json.")
    ap.add_argument("--index", required=True, help="Path to paper_deck_index.json.")
    ap.add_argument("--case-json", default=None, help="Path to /input/case.json.")
    ap.add_argument("--case-brief", default=None, help="Path to /app/work/case_brief.json.")
    ap.add_argument("--result-json", default=None, help="Path to /app/output/result.json.")
    ap.add_argument("--out-report", default="/app/work/verify_report.json", help="Output verification report JSON.")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any fatal verification errors exist.")
    args = ap.parse_args()

    rubric = load_rubric()
    vg = rubric.get("visual_legibility_gates", {})
    ng = rubric.get("speaker_notes_gates", {})
    sg = rubric.get("scientific_grounding_gates", {})

    paper_index = load_json(args.index)
    evidence_map = load_json(args.evidence_map)
    case_json = load_json(args.case_json) if args.case_json else {}
    case_brief = load_json(args.case_brief) if args.case_brief else {}
    result_json = load_json(args.result_json) if args.result_json else None

    errors = []
    warnings = []
    gate_status = {
        "ooxml_structure_editability": "PASS",
        "visual_layout_legibility_previews": "PASS",
        "speaker_notes_separation": "PASS",
        "scientific_grounding_provenance": "PASS",
        "harbor_runtime_contract": "PASS",
    }

    def add_err(gate, code, message, slide=None):
        gate_status[gate] = "FAIL"
        item = {"gate": gate, "code": code, "message": message}
        if slide is not None:
            item["slide"] = slide
        errors.append(item)

    def add_warn(gate, code, message, slide=None):
        item = {"gate": gate, "code": code, "message": message}
        if slide is not None:
            item["slide"] = slide
        warnings.append(item)

    # ------------------------------------------------------------------
    # GATE 1: OOXML Structure, Editability & Slide Count
    # ------------------------------------------------------------------
    pptx_data = parse_pptx_for_audit(args.pptx)
    if not pptx_data["valid_zip"] or pptx_data["xml_errors"]:
        for xe in pptx_data["xml_errors"]:
            add_err("ooxml_structure_editability", "INVALID_PPTX_OOXML", xe)

    slides = pptx_data["slides"]
    n_slides = len(slides)
    if n_slides == 0:
        add_err("ooxml_structure_editability", "ZERO_SLIDES", "Compiled PPTX contains 0 slides.")

    constraints = (case_brief or {}).get("constraints", {})
    min_s = constraints.get("min_slides")
    max_s = constraints.get("max_slides")
    if isinstance(min_s, int) and n_slides < min_s:
        add_err("ooxml_structure_editability", "SLIDE_COUNT_OUT_OF_RANGE", f"Slide count {n_slides} < min_slides {min_s}.")
    if isinstance(max_s, int) and n_slides > max_s:
        add_err("ooxml_structure_editability", "SLIDE_COUNT_OUT_OF_RANGE", f"Slide count {n_slides} > max_slides {max_s}.")

    # Check template canvas preservation if input template existed
    tp = (case_brief or {}).get("template_profile")
    if tp and tp.get("valid_pptx") and tp.get("canvas"):
        exp_w = tp["canvas"]["width_in"]
        exp_h = tp["canvas"]["height_in"]
        act_w = round(pptx_data["canvas_emu"][0] / EMU_PER_INCH, 3)
        act_h = round(pptx_data["canvas_emu"][1] / EMU_PER_INCH, 3)
        if abs(exp_w - act_w) > 0.08 or abs(exp_h - act_h) > 0.08:
            add_err("ooxml_structure_editability", "TEMPLATE_CANVAS_MISMATCH", f"Canvas {act_w}x{act_h} in differs from template {exp_w}x{exp_h} in.")

    # ------------------------------------------------------------------
    # GATE 2: Visual Geometry (Overlap, Clipping, Font Size, Density, Previews)
    # ------------------------------------------------------------------
    slide_cx, slide_cy = pptx_data["canvas_emu"]
    clip_tol = int(vg.get("canvas_clip_tolerance_emu", 45720))
    max_ov = float(vg.get("max_box_overlap_ratio", 0.06))
    min_title_pt = float(vg.get("min_title_font_pt", 22.0))
    min_body_pt = float(vg.get("min_body_font_pt", 14.0))
    min_cap_pt = float(vg.get("min_caption_footer_font_pt", 9.5))
    max_en_words = int(vg.get("max_english_words_per_slide_body", 75))
    warn_en_words = int(vg.get("warn_english_words_per_slide_body", 60))
    max_cjk_chars = int(vg.get("max_cjk_chars_per_slide_body", 140))
    warn_cjk_chars = int(vg.get("warn_cjk_chars_per_slide_body", 110))
    max_bullets = int(vg.get("max_bullets_per_slide", 6))
    max_img_cov = float(vg.get("max_single_image_coverage_without_text", 0.85))

    for sl in slides:
        snum = sl["slide_num"]
        # Image-only dump check
        if sl["max_pic_coverage"] > max_img_cov and len(sl["body_text"] + sl["table_text"]) < 15:
            add_err("ooxml_structure_editability", "IMAGE_ONLY_SLIDE_DUMP", f"Slide {snum} has a single image covering {sl['max_pic_coverage']:.0%} of canvas with almost no editable text.", slide=snum)

        # Clipping & pairwise overlap checks on non-decorative shapes
        boxes = []
        for sh in sl["shapes"]:
            bb = sh["bbox"]
            if not bb or sh["is_decor"]:
                continue
            x, y, cx, cy = bb
            if cx <= 0 or cy <= 0:
                continue
            if x < -clip_tol or y < -clip_tol or (x + cx) > (slide_cx + clip_tol) or (y + cy) > (slide_cy + clip_tol):
                add_err(
                    "visual_layout_legibility_previews",
                    "SHAPE_CLIPPED_OUT_OF_CANVAS",
                    f"Shape '{sh['name']}' extends outside slide canvas ({x/EMU_PER_INCH:.2f},{y/EMU_PER_INCH:.2f},{cx/EMU_PER_INCH:.2f}x{cy/EMU_PER_INCH:.2f} in).",
                    slide=snum,
                )
            boxes.append((sh["name"], x, y, x + cx, y + cy))

        for i in range(len(boxes)):
            n1, x1a, y1a, x1b, y1b = boxes[i]
            a1 = float(max(1, (x1b - x1a) * (y1b - y1a)))
            for j in range(i + 1, len(boxes)):
                n2, x2a, y2a, x2b, y2b = boxes[j]
                ix = max(0, min(x1b, x2b) - max(x1a, x2a))
                iy = max(0, min(y1b, y2b) - max(y1a, y2a))
                inter = float(ix * iy)
                if inter <= 0:
                    continue
                a2 = float(max(1, (x2b - x2a) * (y2b - y2a)))
                ratio = inter / min(a1, a2)
                if ratio > max_ov:
                    add_err(
                        "visual_layout_legibility_previews",
                        "SHAPE_OVERLAP",
                        f"Shapes '{n1}' and '{n2}' overlap by {ratio:.1%} of smaller box area (threshold {max_ov:.0%}).",
                        slide=snum,
                    )

        # Font legibility checks
        for fr in sl["font_records"]:
            role = fr["role"]
            sz = fr["size_pt"]
            if role == "title" and sz < min_title_pt:
                add_err("visual_layout_legibility_previews", "TITLE_FONT_TOO_SMALL", f"Title font {sz}pt < {min_title_pt}pt in '{fr['shape']}' ('{fr['sample']}').", slide=snum)
            elif role in ("body", "table") and sz < min_body_pt:
                add_err("visual_layout_legibility_previews", "BODY_FONT_TOO_SMALL", f"Body/table font {sz}pt < {min_body_pt}pt in '{fr['shape']}' ('{fr['sample']}').", slide=snum)
            elif role == "chrome" and sz < min_cap_pt:
                add_err("visual_layout_legibility_previews", "CAPTION_FONT_TOO_SMALL", f"Caption/footer font {sz}pt < {min_cap_pt}pt in '{fr['shape']}'.", slide=snum)

        # Text density checks (allow higher ceiling for structured numeric tables)
        body_for_density = (sl["body_text"] + "\n" + sl["table_text"]).strip()
        en_w, cjk_c = count_en_words_and_cjk(body_for_density)
        en_limit = (max_en_words + 45) if sl["has_table"] else max_en_words
        cjk_limit = (max_cjk_chars + 70) if sl["has_table"] else max_cjk_chars
        if en_w > en_limit:
            add_err("visual_layout_legibility_previews", "WALL_OF_TEXT_DENSITY", f"Slide {snum} body has {en_w} EN words (limit {en_limit}); trim bullets to scannable phrases.", slide=snum)
        elif not sl["has_table"] and en_w > warn_en_words:
            add_warn("visual_layout_legibility_previews", "HIGH_TEXT_DENSITY", f"Slide {snum} body has {en_w} EN words (advisory target <= {warn_en_words}).", slide=snum)
        if cjk_c > cjk_limit:
            add_err("visual_layout_legibility_previews", "WALL_OF_TEXT_DENSITY", f"Slide {snum} body has {cjk_c} CJK chars (limit {cjk_limit}); trim to concise points.", slide=snum)
        elif not sl["has_table"] and cjk_c > warn_cjk_chars:
            add_warn("visual_layout_legibility_previews", "HIGH_TEXT_DENSITY", f"Slide {snum} body has {cjk_c} CJK chars (advisory target <= {warn_cjk_chars}).", slide=snum)
        if sl["bullet_count"] > max_bullets:
            add_warn("visual_layout_legibility_previews", "TOO_MANY_BULLETS", f"Slide {snum} has {sl['bullet_count']} bullets (recommended <= {max_bullets}).", slide=snum)

    # Rendered PDF & PNG preview checks
    if args.pdf:
        if not os.path.isfile(args.pdf):
            add_err("visual_layout_legibility_previews", "MISSING_OR_INVALID_PDF", f"Rendered PDF missing: {args.pdf}")
        else:
            with open(args.pdf, "rb") as pf:
                head = pf.read(8)
            if not head.startswith(b"%PDF-"):
                add_err("visual_layout_legibility_previews", "MISSING_OR_INVALID_PDF", f"Rendered PDF lacks %PDF- magic header: {args.pdf}")

    if args.preview_dir:
        min_pw = int(vg.get("min_preview_width_px", 640))
        min_ph = int(vg.get("min_preview_height_px", 360))
        if not os.path.isdir(args.preview_dir):
            add_err("visual_layout_legibility_previews", "MISSING_OR_INVALID_PNG_PREVIEW", f"Preview directory missing: {args.preview_dir}")
        else:
            for s_idx in range(1, n_slides + 1):
                p_png = os.path.join(args.preview_dir, f"slide_{s_idx:02d}.png")
                ok, reason, _ = check_png_file(p_png, min_pw, min_ph)
                if not ok:
                    add_err("visual_layout_legibility_previews", "MISSING_OR_INVALID_PNG_PREVIEW", f"Slide {s_idx} preview PNG invalid ({p_png}): {reason}", slide=s_idx)

    # ------------------------------------------------------------------
    # GATE 3: Speaker Notes Presence & Non-Duplication
    # ------------------------------------------------------------------
    max_jacc = float(ng.get("max_slide_to_notes_jaccard", 0.72))
    min_notes_en = int(ng.get("min_notes_words_en", 15))
    min_notes_cjk = int(ng.get("min_notes_chars_cjk", 25))

    for sl in slides:
        snum = sl["slide_num"]
        nt = sl["notes_text"]
        n_en, n_cjk = count_en_words_and_cjk(nt)
        if not nt or (n_en < min_notes_en and n_cjk < min_notes_cjk):
            add_err("speaker_notes_separation", "MISSING_SPEAKER_NOTES", f"Slide {snum} has missing or overly short speaker notes (en={n_en}, cjk={n_cjk}).", slide=snum)
            continue
        clean_notes = re.sub(r"\[(?:Transition|Oral Script|Emphasis|Q&A Backup|Pacing Budget)\]", " ", nt, flags=re.I)
        slide_toks = set(tokenize_words(sl["body_text"]))
        notes_toks = set(tokenize_words(clean_notes))
        if len(slide_toks) >= 8 and notes_toks:
            jacc = len(slide_toks & notes_toks) / float(len(slide_toks | notes_toks))
            if jacc > max_jacc:
                add_err(
                    "speaker_notes_separation",
                    "NOTES_DUPLICATE_SLIDE_TEXT",
                    f"Slide {snum} speaker notes overlap slide body too closely (Jaccard={jacc:.2f} > {max_jacc:.2f}); notes must elaborate orally rather than copy slide bullets.",
                    slide=snum,
                )

    # ------------------------------------------------------------------
    # GATE 4: Scientific Grounding, Attribution & Provenance Map
    # ------------------------------------------------------------------
    gt = build_paper_ground_truth(paper_index)

    # Collect benign case-constraint numbers (e.g., talk duration minutes, slide count)
    allowed_struct_nums = set()
    for val in (constraints.get("duration_minutes"), constraints.get("target_slides"), constraints.get("max_slides"), n_slides):
        if val is not None:
            allowed_struct_nums.update(normalize_num_forms(str(val)))

    # 4A. Direct PPTX Slide XML + Notes XML check: Fig/Table citations & Quantitative Metrics
    for sl in slides:
        snum = sl["slide_num"]
        for source_label, txt in (("slide_xml", sl["title_text"] + "\n" + sl["body_text"] + "\n" + sl["table_text"]), ("notes_xml", sl["notes_text"])):
            # Figure citations
            for fm in FIG_CITE_RE.finditer(txt):
                fnum = (fm.group(1) or fm.group(2) or "").lower()
                if fnum and gt["figure_nums"] and fnum not in gt["figure_nums"]:
                    add_err("scientific_grounding_provenance", "NONEXISTENT_FIGURE_OR_TABLE_REF", f"Slide {snum} ({source_label}) cites nonexistent Figure {fnum} (indexed figures: {sorted(gt['figure_nums'])}).", slide=snum)
            # Table citations
            for tm in TAB_CITE_RE.finditer(txt):
                tnum = (tm.group(1) or tm.group(2) or "").lower()
                if tnum and gt["table_nums"] and tnum not in gt["table_nums"]:
                    add_err("scientific_grounding_provenance", "NONEXISTENT_FIGURE_OR_TABLE_REF", f"Slide {snum} ({source_label}) cites nonexistent Table {tnum} (indexed tables: {sorted(gt['table_nums'])}).", slide=snum)
            # Quantitative metrics grounding
            cands = extract_candidate_metrics(txt, allowed_struct_nums)
            for val, unit, raw in cands:
                forms = normalize_num_forms(val)
                if not (forms & gt["numbers"]):
                    add_err(
                        "scientific_grounding_provenance",
                        "UNGROUNDED_METRIC",
                        f"Slide {snum} ({source_label}) contains numeric metric '{raw}' not found anywhere in indexed paper text/tables.",
                        slide=snum,
                    )

    # 4B. Evidence Map validation & Schematic vs Empirical check & Narrative Spine
    if not evidence_map or not isinstance(evidence_map.get("slides"), list):
        add_err("scientific_grounding_provenance", "MISSING_EVIDENCE_MAP", f"Missing or invalid slide_evidence_map.json at {args.evidence_map}.")
    else:
        ev_slides = evidence_map["slides"]
        if len(ev_slides) != n_slides:
            add_err("scientific_grounding_provenance", "EVIDENCE_MAP_SLIDE_MISMATCH", f"Evidence map lists {len(ev_slides)} slides but PPTX has {n_slides} slides.")

        stages_seen = set()
        has_limitation_slide = False
        for ev in ev_slides:
            snum = ev.get("slide_num")
            stage = (ev.get("narrative_stage") or "").strip()
            if stage:
                stages_seen.add(stage)
            if stage == "limitations_or_takeaway" or ev.get("layout") == "limitations_takeaway":
                has_limitation_slide = True
            refs = ev.get("source_refs") or []
            if not refs:
                add_err("scientific_grounding_provenance", "SLIDE_MISSING_SOURCE_REFS", f"Slide {snum} has 0 source_refs in slide_evidence_map.json.", slide=snum)
                continue

            # Check schematic mislabeling at slide level
            sfid = (ev.get("figure_id") or "").lower()
            if sfid and sfid in gt["figure_types"]:
                if gt["figure_types"][sfid] == "schematic_architecture" and ev.get("visual_type") == "empirical_data":
                    add_err("scientific_grounding_provenance", "SCHEMATIC_MISLABELED_AS_EMPIRICAL", f"Slide {snum} labels schematic figure '{ev.get('figure_id')}' as empirical_data.", slide=snum)

            for r in refs:
                sid = r.get("section_id")
                pid = r.get("paragraph_id")
                pg = r.get("page")
                fid = r.get("figure_id")
                tid = r.get("table_id")
                ev_t = r.get("evidence_type")
                quote = (r.get("verbatim_quote") or "").strip()

                if sid and sid not in gt["section_ids"]:
                    add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} references unknown section_id '{sid}'.", slide=snum)
                if pid and gt["paragraph_ids"] and pid not in gt["paragraph_ids"]:
                    add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} references unknown paragraph_id '{pid}'.", slide=snum)
                if pg is not None:
                    try:
                        pg_i = int(pg)
                        if pg_i < 1 or pg_i > gt["page_count"]:
                            add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} references out-of-range page {pg_i} (paper has {gt['page_count']} pages).", slide=snum)
                    except (TypeError, ValueError):
                        add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} has non-integer page '{pg}'.", slide=snum)
                if fid:
                    fm = FIG_CITE_RE.search(str(fid))
                    fnum = (fm.group(1) or fm.group(2) or str(fid)).lower() if fm else str(fid).lower()
                    if gt["figure_nums"] and fnum not in gt["figure_nums"]:
                        add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} evidence map cites unknown figure_id '{fid}'.", slide=snum)
                    if gt["figure_types"].get(fnum) == "schematic_architecture" and ev_t == "empirical_data":
                        add_err("scientific_grounding_provenance", "SCHEMATIC_MISLABELED_AS_EMPIRICAL", f"Slide {snum} evidence ref tags schematic '{fid}' as empirical_data.", slide=snum)
                if tid:
                    tm = TAB_CITE_RE.search(str(tid))
                    tnum = (tm.group(1) or tm.group(2) or str(tid)).lower() if tm else str(tid).lower()
                    if gt["table_nums"] and tnum not in gt["table_nums"]:
                        add_err("scientific_grounding_provenance", "INVALID_EVIDENCE_LOCATOR", f"Slide {snum} evidence map cites unknown table_id '{tid}'.", slide=snum)

                # Verbatim quote verification (skip explicit honesty placeholders)
                if quote and not quote.startswith("["):
                    q_clean = norm_ws(quote.rstrip("."))
                    if len(q_clean) >= 12 and q_clean not in gt["full_text_norm"]:
                        # Fallback token overlap check (>= 75% tokens present in indexed source)
                        q_toks = set(tokenize_words(q_clean))
                        overlap = (len(q_toks & gt["full_tokens"]) / float(len(q_toks))) if q_toks else 0.0
                        if overlap < 0.75:
                            add_err(
                                "scientific_grounding_provenance",
                                "UNVERIFIED_VERBATIM_QUOTE",
                                f"Slide {snum} verbatim_quote failed source verification (token match {overlap:.0%}): '{quote[:90]}'",
                                slide=snum,
                            )

        # Also inspect actual slide text for limitation cues
        if not has_limitation_slide:
            all_deck_low = "\n".join(sl["all_text"] for sl in slides).lower()
            if any(k in all_deck_low for k in ("limitation", "limitations", "threat to validity", "scope boundar", "局限", "限制")):
                has_limitation_slide = True
        if sg.get("require_limitations_coverage", True) and not has_limitation_slide:
            add_err("scientific_grounding_provenance", "MISSING_LIMITATIONS_COVERAGE", "Deck omits Limitations / Scope Boundaries coverage required for academic fidelity.")

        # Advisory narrative spine completeness check
        req_stages = set(sg.get("required_narrative_stages", []))
        missing_stages = sorted(req_stages - stages_seen)
        if missing_stages:
            add_warn("scientific_grounding_provenance", "INCOMPLETE_NARRATIVE_STAGES", f"Narrative stages not explicitly tagged in evidence map: {missing_stages}.")

    # ------------------------------------------------------------------
    # GATE 5: Harbor Runtime Contract (/app/output/result.json)
    # ------------------------------------------------------------------
    if args.result_json:
        if not result_json or not isinstance(result_json, dict):
            add_err("harbor_runtime_contract", "MISSING_OR_INVALID_RESULT_JSON", f"Missing or invalid result.json: {args.result_json}")
        else:
            exp_case_id = (case_json or {}).get("case_id") or (case_brief or {}).get("case_id")
            if exp_case_id and result_json.get("case_id") != exp_case_id:
                add_err("harbor_runtime_contract", "CASE_ID_MISMATCH", f"result.json case_id='{result_json.get('case_id')}' != expected '{exp_case_id}'.")

            for req_k in ("case_id", "status", "sources", "uncertainty", "change_records"):
                if req_k not in result_json or result_json[req_k] is None:
                    add_err("harbor_runtime_contract", "MISSING_PROVENANCE_KEY", f"result.json missing required provenance key '{req_k}'.")

            # Verify every required output_contract key from case.json
            oc_keys = list(constraints.get("output_contract_keys") or [])
            if not oc_keys and isinstance((case_json or {}).get("output_contract"), dict):
                oc = case_json["output_contract"]
                rf = oc.get("required_fields") or oc.get("fields")
                if isinstance(rf, list):
                    oc_keys = [str(x) for x in rf]
                elif isinstance(rf, dict):
                    oc_keys = list(rf.keys())
                else:
                    oc_keys = [k for k in oc.keys() if k not in ("format", "description", "notes", "version", "schema")]
            for k in oc_keys:
                if k not in result_json or result_json[k] is None:
                    add_err("harbor_runtime_contract", "MISSING_OUTPUT_CONTRACT_KEY", f"result.json missing required output_contract key '{k}'.")

    passed = len(errors) == 0
    report = {
        "schema_version": "1.0.0",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "pptx_path": os.path.abspath(args.pptx),
        "summary": {
            "passed": passed,
            "slide_count": n_slides,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "gates": gate_status,
        },
        "errors": errors,
        "warnings": warnings,
    }

    os.makedirs(os.path.dirname(os.path.abspath(args.out_report)), exist_ok=True)
    with open(args.out_report, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    status_tag = "PASS" if passed else "FAIL"
    print(f"[VERIFY {status_tag}] slides={n_slides} errors={len(errors)} warnings={len(warnings)} -> {args.out_report}")
    for e in errors[:20]:
        s_pfx = f"S{e['slide']:02d} " if "slide" in e else ""
        print(f"  ERROR [{e['code']}] {s_pfx}{e['message']}")
    for w in warnings[:10]:
        s_pfx = f"S{w['slide']:02d} " if "slide" in w else ""
        print(f"  WARN  [{w['code']}] {s_pfx}{w['message']}")

    if args.strict and not passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
