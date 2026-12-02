#!/usr/bin/env python3
"""Script 1: Deterministic Academic PPT Intake, OOXML Inspector & Source Indexer.

Inspects /input/case.json, /input/task.md, any existing .pptx/.potx decks or templates,
papers (PDF/MD/TXT/TeX), tabular datasets (CSV/TSV/JSON), and figures (PNG/JPG/SVG).
Uses Python 3.8+ standard library for complete OOXML inspection (shapes, coordinates,
font sizes, tables, speaker notes, themes, masters, layout defects, SHA-256 hashes)
with graceful optional backends for PDF text extraction.

Emits:
  - <work-dir>/deck_inventory.json
  - <work-dir>/case_brief.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

EMU_PER_INCH = 914400.0

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}

DEFAULT_THRESHOLDS = {
    "min_title_font_pt": 20.0,
    "min_body_font_pt": 14.0,
    "min_table_font_pt": 12.0,
    "min_footer_font_pt": 9.0,
    "footer_band_top_ratio": 0.86,
    "max_shape_overlap_ratio": 0.05,
    "max_canvas_overflow_inches": 0.12,
    "max_body_words_per_slide": 120,
    "max_cjk_chars_per_slide": 200,
    "max_total_chars_per_slide": 780,
    "max_bullets_per_slide": 6,
    "max_chars_per_bullet": 160,
    "max_estimated_box_fill_ratio": 1.35,
    "max_image_aspect_distortion": 0.10,
}

DEFAULT_PLACEHOLDERS = [
    "lorem ipsum",
    "insert figure here",
    "placeholder",
    "tbd",
    "todo:",
    "sample text",
    "click to add",
    "dummy chart",
    "xxx%",
]

NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?)(?![A-Za-z0-9_])"
)
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
FIG_TABLE_RE = re.compile(
    r"\b(?:Fig(?:ure)?\.?\s*\d+[A-Za-z]?|Table\s*\d+[A-Za-z]?|Eq(?:uation)?\.?\s*\(?\d+\)?|Sec(?:tion)?\.?\s*\d+(?:\.\d+)*)\b"
    r"|(?:图\s*\d+[A-Za-z]?|表\s*\d+[A-Za-z]?|公式\s*\(?\d+\)?|第\s*\d+\s*[章节])",
    re.IGNORECASE,
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_rubric(rubric_path: Optional[str]) -> Dict[str, Any]:
    candidates = []
    if rubric_path:
        candidates.append(rubric_path)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.normpath(os.path.join(script_dir, "..", "resources", "pptx_edit_rubric.json")))
    for p in candidates:
        if p and os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
    return {
        "layout_and_typography_thresholds": dict(DEFAULT_THRESHOLDS),
        "grounding_and_honesty_rules": {"forbid_placeholder_strings": list(DEFAULT_PLACEHOLDERS)},
    }


def read_image_dimensions_bytes(data: bytes) -> Tuple[Optional[int], Optional[int], str]:
    """Pure-stdlib PNG/JPEG/GIF/BMP header dimension reader."""
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h), "png"
    if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", data[6:10])
        return int(w), int(h), "gif"
    if len(data) >= 26 and data[:2] == b"BM":
        w, h = struct.unpack("<ii", data[18:26])
        return abs(int(w)), abs(int(h)), "bmp"
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        idx = 2
        n = len(data)
        while idx < n - 1:
            if data[idx] != 0xFF:
                idx += 1
                continue
            while idx < n and data[idx] == 0xFF:
                idx += 1
            if idx >= n:
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
            if seg_len < 2 or idx + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                    return int(w), int(h), "jpeg"
            idx += seg_len
        return None, None, "jpeg"
    return None, None, "unknown"


def read_image_dimensions_file(path: str) -> Tuple[Optional[int], Optional[int], str]:
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
        w, h, fmt = read_image_dimensions_bytes(head)
        if w is not None:
            return w, h, fmt
        with open(path, "rb") as f:
            data = f.read()
        return read_image_dimensions_bytes(data)
    except Exception:
        return None, None, "error"


def resolve_ooxml_target(base_part: str, target: str) -> str:
    """Resolve a relative OOXML relationship target against a base part path."""
    if not target:
        return ""
    if target.startswith("/"):
        return target.lstrip("/")
    base_dir = posixpath.dirname(base_part)
    return posixpath.normpath(posixpath.join(base_dir, target))


def parse_rels_xml(zf: zipfile.ZipFile, part_path: str) -> Dict[str, Dict[str, str]]:
    """Parse the .rels file associated with an OOXML part."""
    part_dir = posixpath.dirname(part_path)
    part_name = posixpath.basename(part_path)
    rels_path = posixpath.join(part_dir, "_rels", f"{part_name}.rels") if part_dir else f"_rels/{part_name}.rels"
    rels: Dict[str, Dict[str, str]] = {}
    if rels_path not in zf.namelist():
        return rels
    try:
        root = ET.fromstring(zf.read(rels_path))
        for rel in root.findall("pr:Relationship", NS):
            rid = rel.attrib.get("Id", "")
            rtype = rel.attrib.get("Type", "")
            target = rel.attrib.get("Target", "")
            mode = rel.attrib.get("TargetMode", "")
            resolved = target if mode == "External" else resolve_ooxml_target(part_path, target)
            rels[rid] = {"type": rtype, "target": target, "resolved": resolved, "mode": mode}
    except Exception:
        pass
    return rels


def parse_xfrm(elem: Optional[ET.Element]) -> Optional[Dict[str, float]]:
    if elem is None:
        return None
    off = elem.find("a:off", NS)
    ext = elem.find("a:ext", NS)
    if off is None or ext is None:
        return None
    try:
        x = int(off.attrib.get("x", "0")) / EMU_PER_INCH
        y = int(off.attrib.get("y", "0")) / EMU_PER_INCH
        cx = int(ext.attrib.get("cx", "0")) / EMU_PER_INCH
        cy = int(ext.attrib.get("cy", "0")) / EMU_PER_INCH
        return {
            "left_in": round(x, 4),
            "top_in": round(y, 4),
            "width_in": round(cx, 4),
            "height_in": round(cy, 4),
        }
    except Exception:
        return None


def extract_text_and_fonts_from_txbody(
    txbody: Optional[ET.Element],
    default_font_pt: Optional[float] = None,
    default_font_family: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract structured paragraphs, full text, bullet count, font sizes, and families from a:txBody/p:txBody."""
    if txbody is None:
        return {
            "text": "",
            "paragraphs": [],
            "bullet_count": 0,
            "font_sizes_pt": [],
            "min_font_pt": None,
            "max_font_pt": None,
            "font_families": [],
            "explicit_font_sizes": False,
        }

    paragraphs: List[Dict[str, Any]] = []
    all_sizes: List[float] = []
    explicit_sizes: List[float] = []
    families: List[str] = []
    bullet_count = 0

    for p_el in txbody.findall("a:p", NS):
        ppr = p_el.find("a:pPr", NS)
        lvl = int(ppr.attrib.get("lvl", "0")) if ppr is not None and "lvl" in ppr.attrib else 0
        has_bu_none = ppr is not None and ppr.find("a:buNone", NS) is not None
        has_bu_explicit = ppr is not None and (
            ppr.find("a:buChar", NS) is not None or ppr.find("a:buAutoNum", NS) is not None
        )
        p_def_sz = None
        if ppr is not None:
            def_rpr = ppr.find("a:defRPr", NS)
            if def_rpr is not None and "sz" in def_rpr.attrib:
                try:
                    p_def_sz = int(def_rpr.attrib["sz"]) / 100.0
                except ValueError:
                    pass

        runs_text: List[str] = []
        p_sizes: List[float] = []
        for child in list(p_el):
            tag = child.tag.split("}")[-1]
            if tag == "r":
                t_el = child.find("a:t", NS)
                txt = t_el.text if (t_el is not None and t_el.text is not None) else ""
                runs_text.append(txt)
                if txt.strip():
                    rpr = child.find("a:rPr", NS)
                    sz_val = None
                    if rpr is not None and "sz" in rpr.attrib:
                        try:
                            sz_val = int(rpr.attrib["sz"]) / 100.0
                            explicit_sizes.append(sz_val)
                        except ValueError:
                            pass
                    elif p_def_sz is not None:
                        sz_val = p_def_sz
                        explicit_sizes.append(sz_val)
                    elif default_font_pt is not None:
                        sz_val = default_font_pt
                    if sz_val is not None:
                        p_sizes.append(sz_val)
                        all_sizes.append(sz_val)
                    if rpr is not None:
                        for ftag in ("a:latin", "a:ea", "a:cs"):
                            fel = rpr.find(ftag, NS)
                            if fel is not None and fel.attrib.get("typeface"):
                                tf = fel.attrib["typeface"]
                                if tf not in families:
                                    families.append(tf)
            elif tag == "fld":
                t_el = child.find("a:t", NS)
                if t_el is not None and t_el.text:
                    runs_text.append(t_el.text)
            elif tag == "br":
                runs_text.append("\n")

        p_text = "".join(runs_text).strip()
        if p_text:
            is_bullet = has_bu_explicit or (not has_bu_none and p_text.startswith(("-", "*", "•", "▪", "–")))
            if is_bullet:
                bullet_count += 1
            paragraphs.append(
                {
                    "text": p_text,
                    "level": lvl,
                    "is_bullet": is_bullet,
                    "font_sizes_pt": sorted(set(round(s, 2) for s in p_sizes)),
                }
            )

    if not families and default_font_family:
        families.append(default_font_family)

    full_text = "\n".join(p["text"] for p in paragraphs)
    return {
        "text": full_text,
        "paragraphs": paragraphs,
        "bullet_count": bullet_count,
        "font_sizes_pt": sorted(set(round(s, 2) for s in all_sizes)),
        "min_font_pt": round(min(all_sizes), 2) if all_sizes else None,
        "max_font_pt": round(max(all_sizes), 2) if all_sizes else None,
        "font_families": families,
        "explicit_font_sizes": bool(explicit_sizes),
    }


def extract_theme_info(zf: zipfile.ZipFile) -> Dict[str, Any]:
    theme_files = sorted(n for n in zf.namelist() if n.startswith("ppt/theme/") and n.endswith(".xml"))
    info: Dict[str, Any] = {"theme_files": theme_files, "colors": {}, "major_font": None, "minor_font": None}
    if not theme_files:
        return info
    try:
        root = ET.fromstring(zf.read(theme_files[0]))
        clr_scheme = root.find(".//a:clrScheme", NS)
        if clr_scheme is not None:
            for child in list(clr_scheme):
                cname = child.tag.split("}")[-1]
                srgb = child.find("a:srgbClr", NS)
                sys_clr = child.find("a:sysClr", NS)
                if srgb is not None and "val" in srgb.attrib:
                    info["colors"][cname] = "#" + srgb.attrib["val"].upper()
                elif sys_clr is not None and "lastClr" in sys_clr.attrib:
                    info["colors"][cname] = "#" + sys_clr.attrib["lastClr"].upper()
        font_scheme = root.find(".//a:fontScheme", NS)
        if font_scheme is not None:
            maj = font_scheme.find("a:majorFont/a:latin", NS)
            mn = font_scheme.find("a:minorFont/a:latin", NS)
            if maj is not None and maj.attrib.get("typeface"):
                info["major_font"] = maj.attrib["typeface"]
            if mn is not None and mn.attrib.get("typeface"):
                info["minor_font"] = mn.attrib["typeface"]
    except Exception:
        pass
    return info


def extract_layout_placeholders(zf: zipfile.ZipFile, layout_path: str) -> Dict[str, Any]:
    """Read placeholder bounding boxes and names from a slideLayout XML part."""
    res: Dict[str, Any] = {"layout_path": layout_path, "layout_name": "", "placeholders": {}}
    if not layout_path or layout_path not in zf.namelist():
        return res
    try:
        root = ET.fromstring(zf.read(layout_path))
        csld = root.find("p:cSld", NS)
        if csld is not None:
            res["layout_name"] = csld.attrib.get("name", "")
        for sp in root.findall(".//p:sp", NS):
            ph = sp.find(".//p:nvSpPr/p:nvPr/p:ph", NS)
            if ph is None:
                continue
            ph_type = ph.attrib.get("type", "body")
            ph_idx = ph.attrib.get("idx", "")
            box = parse_xfrm(sp.find("p:spPr/a:xfrm", NS))
            key = f"{ph_type}:{ph_idx}" if ph_idx else ph_type
            res["placeholders"][key] = {"type": ph_type, "idx": ph_idx, "box": box}
            if ph_type not in res["placeholders"]:
                res["placeholders"][ph_type] = {"type": ph_type, "idx": ph_idx, "box": box}
    except Exception:
        pass
    return res


def compute_overlap_ratio(b1: Dict[str, float], b2: Dict[str, float]) -> float:
    x_left = max(b1["left_in"], b2["left_in"])
    y_top = max(b1["top_in"], b2["top_in"])
    x_right = min(b1["left_in"] + b1["width_in"], b2["left_in"] + b2["width_in"])
    y_bottom = min(b1["top_in"] + b1["height_in"], b2["top_in"] + b2["height_in"])
    if x_right <= x_left or y_bottom <= y_top:
        return 0.0
    inter = (x_right - x_left) * (y_bottom - y_top)
    a1 = max(b1["width_in"] * b1["height_in"], 1e-6)
    a2 = max(b2["width_in"] * b2["height_in"], 1e-6)
    return inter / min(a1, a2)


def is_decorative_or_backdrop(shape: Dict[str, Any], slide_w: float, slide_h: float) -> bool:
    """Ignore pure background panels, thin accent rules, or empty decorative shapes when checking overlaps."""
    box = shape.get("box")
    if not box:
        return True
    area = box["width_in"] * box["height_in"]
    canvas = max(slide_w * slide_h, 1.0)
    if shape["shape_type"] == "text" and not shape.get("text", "").strip():
        return True
    if box["width_in"] < 0.08 or box["height_in"] < 0.08:
        return True
    if area / canvas > 0.78 and shape["shape_type"] in ("text", "other") and not shape.get("text", "").strip():
        return True
    return False


def estimate_text_fill_ratio(text: str, box: Dict[str, float], font_pt: float) -> float:
    if not text.strip() or not box or box["width_in"] <= 0.1 or box["height_in"] <= 0.1:
        return 0.0
    # Conservative char width estimation in inches
    avg_char_in = max(font_pt, 10.0) * 0.56 / 72.0
    cjk_count = len(CJK_RE.findall(text))
    non_cjk_count = max(len(text) - cjk_count, 0)
    # Approximate width per paragraph
    total_lines = 0
    usable_w = max(box["width_in"] - 0.16, 0.3)
    for line in text.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        l_cjk = len(CJK_RE.findall(line_s))
        l_ascii = len(line_s) - l_cjk
        est_w = l_cjk * (max(font_pt, 10.0) * 1.02 / 72.0) + l_ascii * avg_char_in
        total_lines += max(1, int((est_w / usable_w) + 0.999))
    line_h_in = max(font_pt, 10.0) * 1.32 / 72.0
    needed_h = total_lines * line_h_in + 0.12
    return round(needed_h / max(box["height_in"], 0.1), 3)


def count_words_and_cjk(text: str) -> Tuple[int, int, int]:
    cjk = len(CJK_RE.findall(text))
    latin_words = len(re.findall(r"[A-Za-z0-9]+(?:[./_-][A-Za-z0-9]+)*", text))
    # Equivalent word count counts each ~2 CJK chars as 1 word
    equiv_words = latin_words + int(round(cjk * 0.55))
    return equiv_words, cjk, len(text.strip())


def inspect_pptx_file(path: str, thresholds: Dict[str, Any], placeholders_banned: List[str]) -> Dict[str, Any]:
    """Complete pure-stdlib OOXML inspection of a .pptx/.potx file."""
    result: Dict[str, Any] = {
        "file_path": path,
        "file_name": os.path.basename(path),
        "file_size_bytes": os.path.getsize(path),
        "file_sha256": sha256_file(path),
        "valid_ooxml": False,
        "errors": [],
        "canvas_inches": {"width": 13.333, "height": 7.5},
        "theme": {},
        "slide_masters": [],
        "slide_layouts": [],
        "media_files": [],
        "slide_count": 0,
        "slides": [],
        "defects": [],
        "is_likely_template": False,
    }

    try:
        zf = zipfile.ZipFile(path, "r")
    except Exception as exc:
        result["errors"].append(f"Cannot open ZIP/PPTX: {exc}")
        return result

    with zf:
        names = set(zf.namelist())
        if "ppt/presentation.xml" not in names:
            result["errors"].append("Missing ppt/presentation.xml")
            return result

        result["valid_ooxml"] = True
        result["theme"] = extract_theme_info(zf)
        result["slide_masters"] = sorted(
            n for n in names if n.startswith("ppt/slideMasters/") and n.endswith(".xml")
        )
        layout_paths = sorted(
            n for n in names if n.startswith("ppt/slideLayouts/") and n.endswith(".xml")
        )
        layout_cache: Dict[str, Dict[str, Any]] = {}
        for lp in layout_paths:
            linfo = extract_layout_placeholders(zf, lp)
            layout_cache[lp] = linfo
            result["slide_layouts"].append(
                {
                    "part_path": lp,
                    "name": linfo["layout_name"],
                    "placeholder_types": sorted({v["type"] for v in linfo["placeholders"].values()}),
                }
            )

        media_paths = sorted(n for n in names if n.startswith("ppt/media/"))
        media_dims: Dict[str, Dict[str, Any]] = {}
        for mp in media_paths:
            raw_m = zf.read(mp)
            w, h, fmt = read_image_dimensions_bytes(raw_m)
            minfo = {
                "part_path": mp,
                "size_bytes": len(raw_m),
                "sha256": sha256_bytes(raw_m),
                "width_px": w,
                "height_px": h,
                "format": fmt,
            }
            media_dims[mp] = minfo
            result["media_files"].append(minfo)

        pres_xml_bytes = zf.read("ppt/presentation.xml")
        pres_root = ET.fromstring(pres_xml_bytes)
        sld_sz = pres_root.find("p:sldSz", NS)
        if sld_sz is not None:
            try:
                cw = int(sld_sz.attrib.get("cx", "12192000")) / EMU_PER_INCH
                ch = int(sld_sz.attrib.get("cy", "6858000")) / EMU_PER_INCH
                result["canvas_inches"] = {"width": round(cw, 4), "height": round(ch, 4)}
            except ValueError:
                pass
        slide_w = result["canvas_inches"]["width"]
        slide_h = result["canvas_inches"]["height"]

        pres_rels = parse_rels_xml(zf, "ppt/presentation.xml")
        sld_id_lst = pres_root.find("p:sldIdLst", NS)
        ordered_slides: List[Tuple[str, str]] = []
        if sld_id_lst is not None:
            for sld_id in sld_id_lst.findall("p:sldId", NS):
                rid = sld_id.attrib.get(f"{{{NS['r']}}}id", "")
                sid = sld_id.attrib.get("id", "")
                rel = pres_rels.get(rid)
                if rel and rel["resolved"] in names:
                    ordered_slides.append((sid, rel["resolved"]))

        result["slide_count"] = len(ordered_slides)
        default_font_family = result["theme"].get("minor_font") or result["theme"].get("major_font")

        placeholder_like_slides = 0

        for idx, (sld_id_num, spath) in enumerate(ordered_slides, start=1):
            raw_slide = zf.read(spath)
            s_root = ET.fromstring(raw_slide)
            s_rels = parse_rels_xml(zf, spath)

            layout_target = ""
            notes_target = ""
            for rel in s_rels.values():
                if rel["type"].endswith("/slideLayout"):
                    layout_target = rel["resolved"]
                elif rel["type"].endswith("/notesSlide"):
                    notes_target = rel["resolved"]

            linfo = layout_cache.get(layout_target, {"layout_name": "", "placeholders": {}})

            # Extract speaker notes
            notes_text = ""
            notes_sha = None
            if notes_target and notes_target in names:
                raw_notes = zf.read(notes_target)
                notes_sha = sha256_bytes(raw_notes)
                try:
                    n_root = ET.fromstring(raw_notes)
                    n_parts: List[str] = []
                    for sp in n_root.findall(".//p:sp", NS):
                        ph = sp.find(".//p:nvSpPr/p:nvPr/p:ph", NS)
                        ph_t = ph.attrib.get("type", "") if ph is not None else ""
                        if ph_t in ("sldImg", "sldNum", "hdr", "ftr", "dt"):
                            continue
                        tx = extract_text_and_fonts_from_txbody(sp.find("p:txBody", NS))
                        if tx["text"].strip():
                            n_parts.append(tx["text"].strip())
                    notes_text = "\n".join(n_parts).strip()
                except Exception:
                    pass

            shapes: List[Dict[str, Any]] = []
            tables_summary: List[Dict[str, Any]] = []
            images_summary: List[Dict[str, Any]] = []
            slide_title = ""
            slide_body_texts: List[str] = []
            slide_all_texts: List[str] = []
            total_bullets = 0
            slide_defects: List[Dict[str, Any]] = []

            sp_tree = s_root.find(".//p:cSld/p:spTree", NS)
            if sp_tree is not None:
                for child in list(sp_tree):
                    tag = child.tag.split("}")[-1]
                    if tag == "sp":
                        cnv = child.find("p:nvSpPr/p:cNvPr", NS)
                        sid = cnv.attrib.get("id", "") if cnv is not None else ""
                        sname = cnv.attrib.get("name", "") if cnv is not None else ""
                        ph = child.find("p:nvSpPr/p:nvPr/p:ph", NS)
                        ph_type = ph.attrib.get("type", "") if ph is not None else ""
                        ph_idx = ph.attrib.get("idx", "") if ph is not None else ""
                        box = parse_xfrm(child.find("p:spPr/a:xfrm", NS))
                        if box is None and ph is not None:
                            key = f"{ph_type}:{ph_idx}" if ph_idx else (ph_type or "body")
                            pinfo = linfo["placeholders"].get(key) or linfo["placeholders"].get(ph_type)
                            if pinfo and pinfo.get("box"):
                                box = dict(pinfo["box"])
                        tx = extract_text_and_fonts_from_txbody(
                            child.find("p:txBody", NS),
                            default_font_family=default_font_family,
                        )
                        is_footer_band = bool(
                            ph_type in ("ftr", "sldNum", "dt")
                            or (box and box["top_in"] >= slide_h * thresholds["footer_band_top_ratio"])
                        )
                        is_title = bool(
                            ph_type in ("title", "ctrTitle")
                            or ("title" in sname.lower() and "sub" not in sname.lower())
                            or (
                                not slide_title
                                and box
                                and box["top_in"] < slide_h * 0.22
                                and (tx["max_font_pt"] or 0) >= 20.0
                                and tx["text"].strip()
                            )
                        )
                        if is_title and tx["text"].strip() and not slide_title:
                            slide_title = tx["text"].strip().splitlines()[0]
                        elif tx["text"].strip() and not is_footer_band:
                            slide_body_texts.append(tx["text"].strip())
                        if tx["text"].strip():
                            slide_all_texts.append(tx["text"].strip())
                        total_bullets += tx["bullet_count"]

                        fill_ratio = 0.0
                        if box and tx["text"].strip() and tx["min_font_pt"]:
                            fill_ratio = estimate_text_fill_ratio(tx["text"], box, tx["min_font_pt"])

                        sh_entry = {
                            "shape_id": sid,
                            "shape_name": sname,
                            "shape_type": "text",
                            "placeholder_type": ph_type,
                            "is_title": is_title,
                            "is_footer": is_footer_band,
                            "box": box,
                            "text": tx["text"],
                            "paragraphs": tx["paragraphs"],
                            "bullet_count": tx["bullet_count"],
                            "font_sizes_pt": tx["font_sizes_pt"],
                            "min_font_pt": tx["min_font_pt"],
                            "max_font_pt": tx["max_font_pt"],
                            "font_families": tx["font_families"],
                            "estimated_fill_ratio": fill_ratio,
                        }
                        shapes.append(sh_entry)

                        # Check typography & text overflow defects
                        if tx["text"].strip():
                            if not is_footer_band and not is_title and tx["min_font_pt"] is not None:
                                if tx["min_font_pt"] < thresholds["min_body_font_pt"]:
                                    slide_defects.append(
                                        {
                                            "slide_index": idx,
                                            "type": "tiny_body_font",
                                            "severity": "error",
                                            "shape_id": sid,
                                            "shape_name": sname,
                                            "detail": f"Body font {tx['min_font_pt']}pt < {thresholds['min_body_font_pt']}pt",
                                        }
                                    )
                            if is_title and tx["min_font_pt"] is not None:
                                if tx["min_font_pt"] < thresholds["min_title_font_pt"]:
                                    slide_defects.append(
                                        {
                                            "slide_index": idx,
                                            "type": "tiny_title_font",
                                            "severity": "warning",
                                            "shape_id": sid,
                                            "shape_name": sname,
                                            "detail": f"Title font {tx['min_font_pt']}pt < {thresholds['min_title_font_pt']}pt",
                                        }
                                    )
                            if fill_ratio > thresholds["max_estimated_box_fill_ratio"] and not is_footer_band:
                                slide_defects.append(
                                    {
                                        "slide_index": idx,
                                        "type": "estimated_text_overflow",
                                        "severity": "warning",
                                        "shape_id": sid,
                                        "shape_name": sname,
                                        "detail": f"Estimated text fill ratio {fill_ratio} > {thresholds['max_estimated_box_fill_ratio']}",
                                    }
                                )
                            low_txt = tx["text"].lower()
                            for banned in placeholders_banned:
                                if banned in low_txt:
                                    slide_defects.append(
                                        {
                                            "slide_index": idx,
                                            "type": "placeholder_text",
                                            "severity": "error",
                                            "shape_id": sid,
                                            "shape_name": sname,
                                            "detail": f"Contains placeholder phrase '{banned}'",
                                        }
                                    )

                    elif tag == "graphicFrame":
                        cnv = child.find("p:nvGraphicFramePr/p:cNvPr", NS)
                        sid = cnv.attrib.get("id", "") if cnv is not None else ""
                        sname = cnv.attrib.get("name", "") if cnv is not None else ""
                        box = parse_xfrm(child.find("p:xfrm", NS))
                        tbl = child.find(".//a:tbl", NS)
                        chart_el = child.find(".//c:chart", NS)
                        if tbl is not None:
                            rows_data: List[List[str]] = []
                            tbl_fonts: List[float] = []
                            for tr in tbl.findall("a:tr", NS):
                                row_vals: List[str] = []
                                for tc in tr.findall("a:tc", NS):
                                    cell_tx = extract_text_and_fonts_from_txbody(tc.find("a:txBody", NS))
                                    row_vals.append(cell_tx["text"].strip())
                                    tbl_fonts.extend(cell_tx["font_sizes_pt"])
                                rows_data.append(row_vals)
                            min_tf = round(min(tbl_fonts), 2) if tbl_fonts else None
                            tbl_idx = len(tables_summary)
                            tbl_text = "\n".join(" | ".join(r) for r in rows_data)
                            slide_all_texts.append(tbl_text)
                            t_entry = {
                                "table_index": tbl_idx,
                                "shape_id": sid,
                                "shape_name": sname,
                                "box": box,
                                "row_count": len(rows_data),
                                "col_count": len(rows_data[0]) if rows_data else 0,
                                "rows": rows_data,
                                "min_font_pt": min_tf,
                            }
                            tables_summary.append(t_entry)
                            shapes.append(
                                {
                                    "shape_id": sid,
                                    "shape_name": sname,
                                    "shape_type": "table",
                                    "box": box,
                                    "table_index": tbl_idx,
                                    "row_count": t_entry["row_count"],
                                    "col_count": t_entry["col_count"],
                                    "min_font_pt": min_tf,
                                    "text": tbl_text,
                                }
                            )
                            if min_tf is not None and min_tf < thresholds["min_table_font_pt"]:
                                slide_defects.append(
                                    {
                                        "slide_index": idx,
                                        "type": "tiny_table_font",
                                        "severity": "error",
                                        "shape_id": sid,
                                        "shape_name": sname,
                                        "detail": f"Table font {min_tf}pt < {thresholds['min_table_font_pt']}pt",
                                    }
                                )
                        elif chart_el is not None:
                            rid = chart_el.attrib.get(f"{{{NS['r']}}}id", "")
                            chart_part = s_rels.get(rid, {}).get("resolved", "")
                            shapes.append(
                                {
                                    "shape_id": sid,
                                    "shape_name": sname,
                                    "shape_type": "chart",
                                    "box": box,
                                    "chart_part": chart_part,
                                    "text": "",
                                }
                            )

                    elif tag == "pic":
                        cnv = child.find("p:nvPicPr/p:cNvPr", NS)
                        sid = cnv.attrib.get("id", "") if cnv is not None else ""
                        sname = cnv.attrib.get("name", "") if cnv is not None else ""
                        box = parse_xfrm(child.find("p:spPr/a:xfrm", NS))
                        blip = child.find(".//a:blip", NS)
                        rid = blip.attrib.get(f"{{{NS['r']}}}embed", "") if blip is not None else ""
                        media_part = s_rels.get(rid, {}).get("resolved", "")
                        md = media_dims.get(media_part, {})
                        aspect_dist = None
                        if box and md.get("width_px") and md.get("height_px") and box["height_in"] > 0.01:
                            nat_ar = md["width_px"] / md["height_px"]
                            disp_ar = box["width_in"] / box["height_in"]
                            aspect_dist = round(abs(disp_ar - nat_ar) / max(nat_ar, 1e-6), 4)
                            if aspect_dist > thresholds["max_image_aspect_distortion"]:
                                slide_defects.append(
                                    {
                                        "slide_index": idx,
                                        "type": "image_aspect_distortion",
                                        "severity": "warning",
                                        "shape_id": sid,
                                        "shape_name": sname,
                                        "detail": f"Aspect ratio distortion {aspect_dist:.3f} > {thresholds['max_image_aspect_distortion']}",
                                    }
                                )
                        im_entry = {
                            "shape_id": sid,
                            "shape_name": sname,
                            "media_part": media_part,
                            "box": box,
                            "natural_width_px": md.get("width_px"),
                            "natural_height_px": md.get("height_px"),
                            "aspect_distortion": aspect_dist,
                        }
                        images_summary.append(im_entry)
                        shapes.append(
                            {
                                "shape_id": sid,
                                "shape_name": sname,
                                "shape_type": "picture",
                                "box": box,
                                "media_part": media_part,
                                "text": "",
                            }
                        )

            # Canvas clipping checks
            tol = thresholds["max_canvas_overflow_inches"]
            for sh in shapes:
                box = sh.get("box")
                if not box or is_decorative_or_backdrop(sh, slide_w, slide_h):
                    continue
                if (
                    box["left_in"] < -tol
                    or box["top_in"] < -tol
                    or (box["left_in"] + box["width_in"]) > (slide_w + tol)
                    or (box["top_in"] + box["height_in"]) > (slide_h + tol)
                ):
                    slide_defects.append(
                        {
                            "slide_index": idx,
                            "type": "canvas_clipping",
                            "severity": "error",
                            "shape_id": sh["shape_id"],
                            "shape_name": sh["shape_name"],
                            "detail": (
                                f"Box ({box['left_in']:.2f}, {box['top_in']:.2f}, "
                                f"w={box['width_in']:.2f}, h={box['height_in']:.2f}) exceeds canvas "
                                f"{slide_w:.2f}x{slide_h:.2f} in"
                            ),
                        }
                    )

            # Pairwise shape overlap checks
            content_shapes = [sh for sh in shapes if not is_decorative_or_backdrop(sh, slide_w, slide_h)]
            for i in range(len(content_shapes)):
                for j in range(i + 1, len(content_shapes)):
                    s1, s2 = content_shapes[i], content_shapes[j]
                    ov = compute_overlap_ratio(s1["box"], s2["box"])
                    if ov > thresholds["max_shape_overlap_ratio"]:
                        slide_defects.append(
                            {
                                "slide_index": idx,
                                "type": "shape_overlap",
                                "severity": "error",
                                "shape_ids": [s1["shape_id"], s2["shape_id"]],
                                "shape_names": [s1["shape_name"], s2["shape_name"]],
                                "detail": f"Shapes '{s1['shape_name']}' and '{s2['shape_name']}' overlap ratio {ov:.3f} > {thresholds['max_shape_overlap_ratio']}",
                            }
                        )

            body_joined = "\n".join(slide_body_texts)
            equiv_words, cjk_chars, total_chars = count_words_and_cjk(body_joined)
            if (
                equiv_words > thresholds["max_body_words_per_slide"]
                or cjk_chars > thresholds["max_cjk_chars_per_slide"]
                or total_chars > thresholds["max_total_chars_per_slide"]
            ):
                slide_defects.append(
                    {
                        "slide_index": idx,
                        "type": "wall_of_text",
                        "severity": "error",
                        "detail": f"Slide body density high: equiv_words={equiv_words}, cjk_chars={cjk_chars}, total_chars={total_chars}",
                    }
                )
            if not notes_text:
                slide_defects.append(
                    {
                        "slide_index": idx,
                        "type": "missing_speaker_notes",
                        "severity": "warning",
                        "detail": "Slide has no speaker notes.",
                    }
                )

            all_text_joined = "\n".join(slide_all_texts).strip()
            if not all_text_joined or any(b in all_text_joined.lower() for b in ("click to add", "lorem ipsum", "sample text")):
                placeholder_like_slides += 1

            result["defects"].extend(slide_defects)
            result["slides"].append(
                {
                    "slide_index": idx,
                    "slide_id_num": sld_id_num,
                    "part_path": spath,
                    "xml_sha256": sha256_bytes(raw_slide),
                    "layout_part": layout_target,
                    "layout_name": linfo.get("layout_name", ""),
                    "notes_part": notes_target,
                    "notes_sha256": notes_sha,
                    "title": slide_title,
                    "body_word_equiv": equiv_words,
                    "body_cjk_chars": cjk_chars,
                    "body_total_chars": total_chars,
                    "bullet_count": total_bullets,
                    "shapes": shapes,
                    "tables": tables_summary,
                    "images": images_summary,
                    "speaker_notes": notes_text,
                    "defect_count": len(slide_defects),
                }
            )

        fname_low = os.path.basename(path).lower()
        result["is_likely_template"] = bool(
            fname_low.endswith(".potx")
            or "template" in fname_low
            or "模板" in fname_low
            or result["slide_count"] == 0
            or (result["slide_count"] <= 2 and placeholder_like_slides == result["slide_count"])
        )

    return result


def extract_pdf_text(path: str) -> Dict[str, Any]:
    """Multi-backend PDF text extraction with page locators and graceful fallbacks."""
    pages: List[Dict[str, Any]] = []
    backend = "none"
    error_notes: List[str] = []

    # Backend 1: PyMuPDF (pymupdf / fitz)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(path)
        backend = "pymupdf"
        for i, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            imgs = page.get_images(full=False)
            pages.append(
                {
                    "page": i,
                    "locator": f"{os.path.basename(path)}:page_{i}",
                    "text": txt,
                    "char_count": len(txt.strip()),
                    "embedded_image_count": len(imgs),
                    "unreadable_hint": len(txt.strip()) < 20 and len(imgs) > 0,
                }
            )
        doc.close()
        return {"backend": backend, "page_count": len(pages), "pages": pages, "errors": error_notes}
    except Exception as exc:
        error_notes.append(f"pymupdf unavailable/failed: {exc}")

    # Backend 2: pdfplumber
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(path) as pdf:
            backend = "pdfplumber"
            for i, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                pages.append(
                    {
                        "page": i,
                        "locator": f"{os.path.basename(path)}:page_{i}",
                        "text": txt,
                        "char_count": len(txt.strip()),
                        "embedded_image_count": len(page.images or []),
                        "unreadable_hint": len(txt.strip()) < 20,
                    }
                )
        return {"backend": backend, "page_count": len(pages), "pages": pages, "errors": error_notes}
    except Exception as exc:
        error_notes.append(f"pdfplumber unavailable/failed: {exc}")

    # Backend 3: pypdf
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(path)
        backend = "pypdf"
        for i, page in enumerate(reader.pages, start=1):
            txt = page.extract_text() or ""
            pages.append(
                {
                    "page": i,
                    "locator": f"{os.path.basename(path)}:page_{i}",
                    "text": txt,
                    "char_count": len(txt.strip()),
                    "embedded_image_count": 0,
                    "unreadable_hint": len(txt.strip()) < 20,
                }
            )
        return {"backend": backend, "page_count": len(pages), "pages": pages, "errors": error_notes}
    except Exception as exc:
        error_notes.append(f"pypdf unavailable/failed: {exc}")

    # Backend 4: pdftotext CLI
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            proc = subprocess.run(
                [pdftotext, "-layout", path, "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if proc.returncode == 0:
                backend = "pdftotext"
                raw_pages = proc.stdout.split("\x0c")
                for i, txt in enumerate(raw_pages, start=1):
                    if i == len(raw_pages) and not txt.strip():
                        continue
                    pages.append(
                        {
                            "page": i,
                            "locator": f"{os.path.basename(path)}:page_{i}",
                            "text": txt,
                            "char_count": len(txt.strip()),
                            "embedded_image_count": 0,
                            "unreadable_hint": len(txt.strip()) < 20,
                        }
                    )
                return {"backend": backend, "page_count": len(pages), "pages": pages, "errors": error_notes}
        except Exception as exc:
            error_notes.append(f"pdftotext failed: {exc}")

    return {
        "backend": "UNAVAILABLE",
        "page_count": 0,
        "pages": [],
        "errors": error_notes + ["[UNREADABLE] No PDF extraction backend available."],
    }


def extract_numbers_from_text(text: str, locator: str, index: Dict[str, List[str]]) -> None:
    for m in NUMBER_RE.finditer(text):
        raw = m.group(1)
        norm = raw.replace(",", "")
        locs = index.setdefault(norm, [])
        if len(locs) < 8 and locator not in locs:
            locs.append(locator)
        if norm.endswith("%"):
            bare = norm[:-1]
            blocs = index.setdefault(bare, [])
            if len(blocs) < 8 and locator not in blocs:
                blocs.append(locator)


def probe_environment() -> Dict[str, Any]:
    mods: Dict[str, bool] = {}
    for mod in ("pptx", "matplotlib", "PIL", "pymupdf", "fitz", "pypdf", "pdfplumber", "lxml", "numpy"):
        try:
            mods[mod] = importlib.util.find_spec(mod) is not None
        except Exception:
            mods[mod] = False
    bins: Dict[str, Optional[str]] = {}
    for b in ("soffice", "libreoffice", "pdftoppm", "pdftotext", "fc-list"):
        bins[b] = shutil.which(b)
    fonts_sample: List[str] = []
    if bins.get("fc-list"):
        try:
            proc = subprocess.run(
                [bins["fc-list"], ":", "family"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            if proc.returncode == 0:
                fams = sorted({ln.strip() for ln in proc.stdout.splitlines() if ln.strip()})
                fonts_sample = fams[:40]
        except Exception:
            pass
    return {
        "python_version": sys.version.split()[0],
        "python_modules": mods,
        "cli_tools": bins,
        "has_office_renderer": bool(bins.get("soffice") or bins.get("libreoffice")),
        "has_pdf_to_png": bool(bins.get("pdftoppm") or mods.get("pymupdf") or mods.get("fitz")),
        "installed_fonts_sample": fonts_sample,
    }


def detect_recommended_mode(
    case_data: Dict[str, Any],
    task_text: str,
    existing_decks: List[Dict[str, Any]],
    templates: List[Dict[str, Any]],
) -> Dict[str, Any]:
    combined = (json.dumps(case_data, ensure_ascii=False) + "\n" + task_text).lower()
    edit_keywords = [
        "edit",
        "revise",
        "revision",
        "update",
        "modify",
        "adapt",
        "patch",
        "existing deck",
        "starting deck",
        "修改",
        "编辑",
        "更新",
        "迭代",
        "改写",
        "局部修改",
        "修订",
    ]
    has_edit_signal = any(k in combined for k in edit_keywords)
    if existing_decks:
        return {
            "mode": "edit",
            "reason": (
                f"Detected {len(existing_decks)} existing content .pptx deck(s)"
                + (" with explicit edit/revision signals." if has_edit_signal else "; preserve intact slides via surgical edit mode.")
            ),
            "primary_base_pptx": existing_decks[0]["file_path"],
            "primary_template_pptx": templates[0]["file_path"] if templates else None,
        }
    if templates:
        return {
            "mode": "generate",
            "reason": f"No pre-populated starting deck found; detected {len(templates)} template .pptx/.potx file(s) for inheritance.",
            "primary_base_pptx": None,
            "primary_template_pptx": templates[0]["file_path"],
        }
    return {
        "mode": "generate",
        "reason": "No existing deck or template found in /input/; generate a fresh 16:9 academic deck grounded in source materials.",
        "primary_base_pptx": None,
        "primary_template_pptx": None,
    }


def parse_case_constraints(case_data: Dict[str, Any], task_text: str) -> Dict[str, Any]:
    constraints: Dict[str, Any] = {
        "case_id": case_data.get("case_id") or case_data.get("id") or "[NOT_REPORTED]",
        "output_contract": case_data.get("output_contract", {}),
        "audience": case_data.get("audience"),
        "duration_minutes": case_data.get("duration_minutes") or case_data.get("time_limit_minutes"),
        "target_slide_count": case_data.get("slide_count") or case_data.get("target_slides"),
        "language": case_data.get("language"),
    }
    if not constraints["target_slide_count"]:
        m = re.search(r"(\d+)\s*(?:-|to|~|–|到)?\s*(\d+)?\s*(?:slides|页)", task_text, re.IGNORECASE)
        if m:
            constraints["target_slide_count_hint"] = m.group(0)
    if not constraints["duration_minutes"]:
        m = re.search(r"(\d+)\s*(?:min(?:utes?)?|分钟)", task_text, re.IGNORECASE)
        if m:
            constraints["duration_minutes_hint"] = m.group(0)
    return constraints


def inspect_input_dir(input_dir: str, work_dir: str, rubric_path: Optional[str] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    rubric = load_rubric(rubric_path)
    thresholds = dict(DEFAULT_THRESHOLDS)
    thresholds.update(rubric.get("layout_and_typography_thresholds", {}))
    placeholders_banned = list(
        rubric.get("grounding_and_honesty_rules", {}).get("forbid_placeholder_strings", DEFAULT_PLACEHOLDERS)
    )

    os.makedirs(work_dir, exist_ok=True)
    env_info = probe_environment()

    case_data: Dict[str, Any] = {}
    case_path = os.path.join(input_dir, "case.json")
    if os.path.isfile(case_path):
        with open(case_path, "r", encoding="utf-8") as f:
            case_data = json.load(f)

    task_text = ""
    task_path = os.path.join(input_dir, "task.md")
    if os.path.isfile(task_path):
        with open(task_path, "r", encoding="utf-8", errors="replace") as f:
            task_text = f.read()

    existing_decks: List[Dict[str, Any]] = []
    templates: List[Dict[str, Any]] = []
    documents: List[Dict[str, Any]] = []
    tabular_files: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    other_files: List[Dict[str, Any]] = []
    numeric_index: Dict[str, List[str]] = {}
    fig_table_refs: Dict[str, List[str]] = {}

    if task_text:
        extract_numbers_from_text(task_text, "task.md", numeric_index)
    if case_data:
        extract_numbers_from_text(json.dumps(case_data, ensure_ascii=False), "case.json", numeric_index)

    all_paths: List[str] = []
    for root, _, filenames in os.walk(input_dir):
        for fn in sorted(filenames):
            all_paths.append(os.path.join(root, fn))
    all_paths.sort()

    for fp in all_paths:
        rel = os.path.relpath(fp, input_dir).replace("\\", "/")
        ext = os.path.splitext(fp)[1].lower()
        if ext in (".pptx", ".potx"):
            deck_info = inspect_pptx_file(fp, thresholds, placeholders_banned)
            deck_info["relative_path"] = rel
            # Index numbers from existing deck slides too (so untouched/preserved base numbers are recognized!)
            for sl in deck_info.get("slides", []):
                sloc = f"{rel}:slide_{sl['slide_index']}"
                for sh in sl.get("shapes", []):
                    if sh.get("text"):
                        extract_numbers_from_text(sh["text"], sloc, numeric_index)
                if sl.get("speaker_notes"):
                    extract_numbers_from_text(sl["speaker_notes"], f"{sloc}:notes", numeric_index)
            if deck_info.get("is_likely_template"):
                templates.append(deck_info)
            else:
                existing_decks.append(deck_info)

        elif ext == ".pdf":
            pdf_info = extract_pdf_text(fp)
            pdf_entry = {
                "file_path": fp,
                "relative_path": rel,
                "type": "pdf",
                "size_bytes": os.path.getsize(fp),
                "sha256": sha256_file(fp),
                "backend": pdf_info["backend"],
                "page_count": pdf_info["page_count"],
                "pages": pdf_info["pages"],
                "errors": pdf_info["errors"],
            }
            for pg in pdf_info["pages"]:
                extract_numbers_from_text(pg["text"], pg["locator"], numeric_index)
                for m in FIG_TABLE_RE.finditer(pg["text"]):
                    tok = re.sub(r"\s+", " ", m.group(0)).strip()
                    refs = fig_table_refs.setdefault(tok, [])
                    if pg["locator"] not in refs and len(refs) < 5:
                        refs.append(pg["locator"])
            documents.append(pdf_entry)

        elif ext in (".md", ".txt", ".tex", ".rst"):
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
            lines = txt.splitlines()
            headings = [
                {"line": i + 1, "text": ln.strip()}
                for i, ln in enumerate(lines)
                if re.match(r"^(#{1,4}\s+|\\(?:sub)*section\{)", ln.strip())
            ]
            extract_numbers_from_text(txt, rel, numeric_index)
            for m in FIG_TABLE_RE.finditer(txt):
                tok = re.sub(r"\s+", " ", m.group(0)).strip()
                refs = fig_table_refs.setdefault(tok, [])
                if rel not in refs and len(refs) < 5:
                    refs.append(rel)
            documents.append(
                {
                    "file_path": fp,
                    "relative_path": rel,
                    "type": ext.lstrip("."),
                    "size_bytes": os.path.getsize(fp),
                    "sha256": sha256_file(fp),
                    "line_count": len(lines),
                    "headings": headings[:40],
                    "preview": txt[:3000],
                }
            )

        elif ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            rows: List[List[str]] = []
            with open(fp, "r", encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.reader(f, delimiter=delim)
                for r in reader:
                    rows.append(r)
            headers = rows[0] if rows else []
            data_rows = rows[1:] if len(rows) > 1 else []
            for r_idx, row in enumerate(data_rows, start=1):
                for c_idx, val in enumerate(row):
                    col_name = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx}"
                    extract_numbers_from_text(val, f"{rel}:row_{r_idx}:{col_name}", numeric_index)
            tabular_files.append(
                {
                    "file_path": fp,
                    "relative_path": rel,
                    "type": ext.lstrip("."),
                    "size_bytes": os.path.getsize(fp),
                    "sha256": sha256_file(fp),
                    "headers": headers,
                    "row_count": len(data_rows),
                    "rows": data_rows[:200],
                }
            )

        elif ext == ".json":
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                raw_txt = f.read()
            extract_numbers_from_text(raw_txt, rel, numeric_index)
            if rel != "case.json":
                try:
                    parsed = json.loads(raw_txt)
                except Exception:
                    parsed = None
                documents.append(
                    {
                        "file_path": fp,
                        "relative_path": rel,
                        "type": "json",
                        "size_bytes": os.path.getsize(fp),
                        "sha256": sha256_file(fp),
                        "top_keys": list(parsed.keys())[:30] if isinstance(parsed, dict) else None,
                        "preview": raw_txt[:2000],
                    }
                )

        elif ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg"):
            w, h, fmt = read_image_dimensions_file(fp) if ext != ".svg" else (None, None, "svg")
            figures.append(
                {
                    "file_path": fp,
                    "relative_path": rel,
                    "format": fmt,
                    "size_bytes": os.path.getsize(fp),
                    "sha256": sha256_file(fp),
                    "width_px": w,
                    "height_px": h,
                    "aspect_ratio": round(w / h, 4) if (w and h) else None,
                    "handling_guidance": "original_embed ([BITMAP_SOURCE_ONLY] unless raw CSV accompanies this figure)",
                }
            )
        else:
            other_files.append(
                {
                    "file_path": fp,
                    "relative_path": rel,
                    "size_bytes": os.path.getsize(fp),
                }
            )

    mode_rec = detect_recommended_mode(case_data, task_text, existing_decks, templates)
    constraints = parse_case_constraints(case_data, task_text)

    inventory: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": os.path.abspath(input_dir),
        "work_dir": os.path.abspath(work_dir),
        "environment": env_info,
        "case": case_data,
        "constraints": constraints,
        "recommended_mode": mode_rec,
        "existing_decks": existing_decks,
        "templates": templates,
        "documents": documents,
        "tabular_files": tabular_files,
        "figures": figures,
        "other_files": other_files,
        "numeric_index": numeric_index,
        "figure_table_mentions": fig_table_refs,
    }

    # Build concise case_brief.json for fast low-token agent planning
    deck_outline = []
    for dk in existing_decks:
        deck_outline.append(
            {
                "file": dk["relative_path"],
                "slide_count": dk["slide_count"],
                "canvas_inches": dk["canvas_inches"],
                "defect_count": len(dk["defects"]),
                "slides_summary": [
                    {
                        "slide_index": s["slide_index"],
                        "title": s["title"],
                        "tables": len(s["tables"]),
                        "images": len(s["images"]),
                        "has_notes": bool(s["speaker_notes"]),
                        "defect_count": s["defect_count"],
                        "shape_ids": [
                            {"id": sh["shape_id"], "name": sh["shape_name"], "type": sh["shape_type"]}
                            for sh in s["shapes"]
                        ],
                    }
                    for s in dk["slides"]
                ],
                "top_defects": dk["defects"][:20],
            }
        )

    brief: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "case_id": constraints["case_id"],
        "recommended_mode": mode_rec,
        "constraints": constraints,
        "environment_summary": {
            "python_pptx": env_info["python_modules"].get("pptx", False),
            "matplotlib": env_info["python_modules"].get("matplotlib", False),
            "has_office_renderer": env_info["has_office_renderer"],
            "has_pdf_to_png": env_info["has_pdf_to_png"],
        },
        "existing_decks_outline": deck_outline,
        "templates_available": [
            {"file": t["relative_path"], "layouts": [l["name"] for l in t["slide_layouts"]]} for t in templates
        ],
        "source_documents": [
            {
                "file": d["relative_path"],
                "type": d["type"],
                "pages_or_lines": d.get("page_count") or d.get("line_count"),
                "backend": d.get("backend", "utf8"),
            }
            for d in documents
        ],
        "tabular_sources": [
            {"file": t["relative_path"], "headers": t["headers"], "row_count": t["row_count"]}
            for t in tabular_files
        ],
        "figure_sources": [
            {"file": f["relative_path"], "width_px": f["width_px"], "height_px": f["height_px"]}
            for f in figures
        ],
        "indexed_numeric_tokens_count": len(numeric_index),
        "next_step_hint": (
            f"Mode B (Surgical Edit): author {os.path.join(work_dir, 'edit_patch.json')} targeting specific slide_index/shape_id/table cells and run pptx_build_and_edit.py --mode edit --base-pptx <deck> --patch <patch>."
            if mode_rec["mode"] == "edit"
            else f"Mode A (Generate): scaffold or author {os.path.join(work_dir, 'deck_spec.json')} and run pptx_build_and_edit.py --mode generate --spec <spec>."
        ),
    }

    inv_path = os.path.join(work_dir, "deck_inventory.json")
    brief_path = os.path.join(work_dir, "case_brief.json")
    with open(inv_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(inventory, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(brief, f, ensure_ascii=False, indent=2)
        f.write("\n")

    return inventory, brief


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Inspect /input/ case, existing PPTX/POTX decks, papers, CSVs, and figures."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for deck_inventory.json and case_brief.json.")
    ap.add_argument("--rubric", default=None, help="Optional path to pptx_edit_rubric.json.")
    args = ap.parse_args()

    if not os.path.isdir(args.input_dir):
        print(f"ERROR: input directory does not exist: {args.input_dir}", file=sys.stderr)
        return 2

    inventory, brief = inspect_input_dir(args.input_dir, args.work_dir, args.rubric)
    print(
        json.dumps(
            {
                "status": "ok",
                "case_id": brief["case_id"],
                "recommended_mode": brief["recommended_mode"]["mode"],
                "existing_decks": len(inventory["existing_decks"]),
                "templates": len(inventory["templates"]),
                "documents": len(inventory["documents"]),
                "tabular_files": len(inventory["tabular_files"]),
                "figures": len(inventory["figures"]),
                "indexed_numbers": len(inventory["numeric_index"]),
                "inventory_path": os.path.join(args.work_dir, "deck_inventory.json"),
                "brief_path": os.path.join(args.work_dir, "case_brief.json"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
