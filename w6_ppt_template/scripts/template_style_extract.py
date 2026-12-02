#!/usr/bin/env python3
"""
Script 1: Template, Style Guide, Source Deck & Paper Extractor (Pure-Stdlib OOXML + Multi-Backend PDF).

Inspects /input/case.json, /input/task.md, target .pptx/.potx templates, brand guides,
source .pptx decks, source papers (.pdf/.md/.txt/.tex), and figure/table assets.
Outputs:
  - /app/work/template_source_index.json  (full deterministic template + source evidence index)
  - /app/work/case_brief.json             (concise runtime brief, constraints, font audit, migration plan)
"""

import argparse
import csv
import hashlib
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
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

EMU_PER_INCH = 914400.0

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
}

SKILL_ROOT = Path(__file__).resolve().parent.parent
RESOURCES_DIR = SKILL_ROOT / "resources"


def load_json_safe(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_presets_resource() -> Dict[str, Any]:
    return load_json_safe(RESOURCES_DIR / "academic_template_presets.json")


def emu_to_in(val: Optional[int]) -> float:
    if val is None:
        return 0.0
    return round(float(val) / EMU_PER_INCH, 4)


def aspect_ratio_label(w_in: float, h_in: float) -> str:
    if h_in <= 0:
        return "unknown"
    ratio = w_in / h_in
    if abs(ratio - 16.0 / 9.0) <= 0.04:
        return "16:9"
    if abs(ratio - 4.0 / 3.0) <= 0.04:
        return "4:3"
    if abs(ratio - 16.0 / 10.0) <= 0.04:
        return "16:10"
    return f"{ratio:.2f}:1"


def normalize_hex(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    s = val.strip().lstrip("#").upper()
    if re.fullmatch(r"[0-9A-F]{6}", s):
        return f"#{s}"
    return None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_image_dimensions_bytes(data: bytes) -> Tuple[Optional[int], Optional[int], str]:
    """Pure-stdlib PNG/JPEG/GIF/BMP image dimension reader with PIL fallback."""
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
        i = 2
        n = len(data)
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
        import io

        with Image.open(io.BytesIO(data)) as im:
            return int(im.width), int(im.height), (im.format or "unknown").lower()
    except Exception:
        return None, None, "unknown"


# ---------- Scientific content extraction helpers ----------

NUM_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?%?)"
    r"(?![A-Za-z0-9_])"
)
FIG_TABLE_REF_PATTERN = re.compile(
    r"\b(?:Fig(?:ure|\.)?|Table|Tab\.|Eq(?:uation|\.)?)\s*S?\d+[A-Za-z]?\b"
    r"|(?:图|表|公式)\s*S?\d+[A-Za-z]?",
    re.IGNORECASE,
)
CITATION_PATTERN = re.compile(
    r"\[\d+(?:\s*[-–,]\s*\d+)*\]"
    r"|\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?(?:\s*&\s*[A-Z][A-Za-z\-]+)?,\s*(?:19|20)\d{2}[a-z]?\)"
)


def extract_numbers_from_text(text: str) -> List[str]:
    if not text:
        return []
    out: List[str] = []
    for m in NUM_PATTERN.finditer(text):
        tok = m.group(0)
        # Skip bare single-digit list markers at start of line if trivial, keep all real numbers
        out.append(tok)
    return out


def extract_fig_table_refs(text: str) -> List[str]:
    if not text:
        return []
    seen: List[str] = []
    for m in FIG_TABLE_REF_PATTERN.finditer(text):
        s = re.sub(r"\s+", " ", m.group(0).strip())
        if s not in seen:
            seen.append(s)
    return seen


def extract_citations(text: str) -> List[str]:
    if not text:
        return []
    seen: List[str] = []
    for m in CITATION_PATTERN.finditer(text):
        s = m.group(0).strip()
        if s not in seen:
            seen.append(s)
    return seen


def detect_garbled_text(text: str) -> Tuple[bool, Dict[str, Any]]:
    """Detect CID/PUA/replacement glyphs indicating unreadable PDF layers."""
    if not text or not text.strip():
        return True, {"reason": "empty_text", "cid_count": 0, "pua_count": 0, "replacement_count": 0}
    cid_count = len(re.findall(r"\(cid:\d+\)", text))
    pua_count = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    repl_count = text.count("\ufffd")
    total = max(len(text), 1)
    garbled = (cid_count >= 5) or (pua_count / total > 0.03) or (repl_count / total > 0.02)
    return garbled, {
        "cid_count": cid_count,
        "pua_count": pua_count,
        "replacement_count": repl_count,
    }


# ---------- Font Discovery & Deterministic Fallback ----------

def discover_installed_fonts() -> Tuple[Set[str], Dict[str, str], str]:
    """
    Returns (lower_family_set, lower_to_canonical_map, probe_method).
    Tries fc-list first; falls back to OS font directory scan.
    """
    families: Dict[str, str] = {}
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            proc = subprocess.run(
                [fc_list, ":", "family"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=12,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for line in proc.stdout.splitlines():
                    for part in line.split(","):
                        fam = part.strip()
                        if fam:
                            families.setdefault(fam.lower(), fam)
                if families:
                    return set(families.keys()), families, "fc-list"
        except Exception:
            pass

    # Fallback: scan common font directories
    candidate_dirs = [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path.home() / ".local" / "share" / "fonts",
        Path("C:/Windows/Fonts"),
    ]
    stem_aliases = {
        "arial": "Arial",
        "calibri": "Calibri",
        "times": "Times New Roman",
        "cambria": "Cambria",
        "georgia": "Georgia",
        "consola": "Consolas",
        "cour": "Courier New",
        "segoeui": "Segoe UI",
        "msyh": "Microsoft YaHei",
        "simsun": "SimSun",
        "simhei": "SimHei",
        "simkai": "KaiTi",
        "simfang": "FangSong",
        "dejavusans": "DejaVu Sans",
        "dejavuserif": "DejaVu Serif",
        "liberationsans": "Liberation Sans",
        "liberationserif": "Liberation Serif",
        "notosans": "Noto Sans",
        "notosanscjk": "Noto Sans CJK SC",
    }
    for d in candidate_dirs:
        if not d.is_dir():
            continue
        for root, _, fns in os.walk(d):
            for fn in fns:
                low = fn.lower()
                if not low.endswith((".ttf", ".otf", ".ttc")):
                    continue
                stem = Path(fn).stem
                clean = re.sub(r"[-_ ]?(regular|bold|italic|light|medium|bd|bi|i|b)$", "", stem, flags=re.I)
                compact = re.sub(r"[^a-z0-9]", "", clean.lower())
                for k, canonical in stem_aliases.items():
                    if compact.startswith(k):
                        families[canonical.lower()] = canonical
                families.setdefault(clean.lower(), clean)
    method = "font_dir_scan" if families else "none_detected"
    return set(families.keys()), families, method


def classify_font_category(font_name: str, presets: Dict[str, Any], is_ea: bool = False) -> str:
    low = (font_name or "").lower()
    hints = presets.get("font_style_classification_hints", {})
    cjk_kw = hints.get("cjk_keywords", [])
    serif_kw = hints.get("serif_keywords", [])
    mono_kw = hints.get("mono_keywords", [])

    is_cjk = is_ea or any(k in low for k in cjk_kw) or any("\u4e00" <= ch <= "\u9fff" for ch in (font_name or ""))
    is_mono = any(k in low for k in mono_kw)
    is_serif = any(k in low for k in serif_kw)

    if is_cjk:
        return "cjk_serif" if is_serif else "cjk_sans"
    if is_mono:
        return "latin_mono"
    if is_serif:
        return "latin_serif"
    return "latin_sans"


def resolve_font_with_audit(
    font_name: Optional[str],
    installed_lower: Set[str],
    installed_map: Dict[str, str],
    presets: Dict[str, Any],
    is_ea: bool = False,
) -> Dict[str, Any]:
    raw = (font_name or "").strip()
    if not raw or raw.startswith("+"):
        return {
            "requested": raw or "[NOT_REPORTED]",
            "category": "cjk_sans" if is_ea else "latin_sans",
            "available": False,
            "substituted": False,
            "resolved": raw,
            "tag": None,
        }
    cat = classify_font_category(raw, presets, is_ea=is_ea)
    low = raw.lower()
    if low in installed_lower:
        return {
            "requested": raw,
            "category": cat,
            "available": True,
            "substituted": False,
            "resolved": installed_map[low],
            "tag": None,
        }
    # Partial family match (e.g. "Noto Sans CJK SC" vs "Noto Sans CJK SC Regular")
    for k, canonical in installed_map.items():
        if k == low or (len(low) >= 4 and (k.startswith(low + " ") or low.startswith(k + " "))):
            return {
                "requested": raw,
                "category": cat,
                "available": True,
                "substituted": False,
                "resolved": canonical,
                "tag": None,
            }

    chains = presets.get("font_fallback_chains", {})
    chain = chains.get(cat, chains.get("latin_sans", ["DejaVu Sans"]))
    chosen = None
    for cand in chain:
        if cand.lower() in installed_lower:
            chosen = installed_map[cand.lower()]
            break
    if not chosen:
        chosen = chain[-1] if chain else ("Noto Sans CJK SC" if is_ea else "DejaVu Sans")
    return {
        "requested": raw,
        "category": cat,
        "available": False,
        "substituted": True,
        "resolved": chosen,
        "tag": "[FONT_SUBSTITUTED]",
        "note": f"Requested template font '{raw}' not found on host; mapped to '{chosen}' via {cat} fallback chain.",
    }


# ---------- Pure-Stdlib OOXML Relationship & Geometry Helpers ----------

def resolve_rel_target(base_part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    base_dir = posixpath.dirname(base_part)
    return posixpath.normpath(posixpath.join(base_dir, target))


def read_rels(zf: zipfile.ZipFile, part_path: str) -> Dict[str, Dict[str, str]]:
    """Reads .rels file for a given OPC part ('' for root _rels/.rels)."""
    if not part_path:
        rels_path = "_rels/.rels"
    else:
        d = posixpath.dirname(part_path)
        fn = posixpath.basename(part_path)
        rels_path = posixpath.join(d, "_rels", f"{fn}.rels") if d else f"_rels/{fn}.rels"
    out: Dict[str, Dict[str, str]] = {}
    if rels_path not in zf.namelist():
        return out
    root = ET.fromstring(zf.read(rels_path))
    for rel in root.findall("rel:Relationship", NS):
        rid = rel.attrib.get("Id", "")
        rtype = rel.attrib.get("Type", "")
        target = rel.attrib.get("Target", "")
        mode = rel.attrib.get("TargetMode", "")
        if rid:
            out[rid] = {
                "type": rtype,
                "target": target,
                "resolved": target if mode == "External" else resolve_rel_target(part_path, target),
                "mode": mode,
            }
    return out


def parse_xfrm(el: Optional[ET.Element]) -> Optional[Dict[str, Any]]:
    if el is None:
        return None
    off = el.find("a:off", NS)
    ext = el.find("a:ext", NS)
    if off is None or ext is None:
        return None
    try:
        x = int(off.attrib.get("x", "0"))
        y = int(off.attrib.get("y", "0"))
        cx = int(ext.attrib.get("cx", "0"))
        cy = int(ext.attrib.get("cy", "0"))
    except ValueError:
        return None
    return {
        "x_emu": x,
        "y_emu": y,
        "cx_emu": cx,
        "cy_emu": cy,
        "left_in": emu_to_in(x),
        "top_in": emu_to_in(y),
        "width_in": emu_to_in(cx),
        "height_in": emu_to_in(cy),
    }


def resolve_color_element(el: Optional[ET.Element], clr_scheme: Dict[str, str]) -> Optional[str]:
    if el is None:
        return None
    srgb = el.find("a:srgbClr", NS)
    if srgb is not None:
        return normalize_hex(srgb.attrib.get("val"))
    sysc = el.find("a:sysClr", NS)
    if sysc is not None:
        return normalize_hex(sysc.attrib.get("lastClr") or sysc.attrib.get("val"))
    sch = el.find("a:schemeClr", NS)
    if sch is not None:
        val = sch.attrib.get("val", "")
        alias_map = {
            "tx1": "dk1",
            "tx2": "dk2",
            "bg1": "lt1",
            "bg2": "lt2",
        }
        key = alias_map.get(val, val)
        return clr_scheme.get(key)
    return None


def parse_theme_xml(zf: zipfile.ZipFile, theme_part: str) -> Dict[str, Any]:
    colors: Dict[str, str] = {}
    fonts: Dict[str, Optional[str]] = {
        "major_latin": None,
        "major_ea": None,
        "major_cs": None,
        "minor_latin": None,
        "minor_ea": None,
        "minor_cs": None,
    }
    theme_name = ""
    if theme_part not in zf.namelist():
        return {"part": theme_part, "name": theme_name, "colors": colors, "fonts": fonts}

    root = ET.fromstring(zf.read(theme_part))
    theme_name = root.attrib.get("name", "")
    clr_scheme = root.find(".//a:clrScheme", NS)
    if clr_scheme is not None:
        for slot in [
            "dk1", "lt1", "dk2", "lt2",
            "accent1", "accent2", "accent3", "accent4", "accent5", "accent6",
            "hlink", "folHlink",
        ]:
            node = clr_scheme.find(f"a:{slot}", NS)
            if node is not None:
                c = resolve_color_element(node, {})
                if c:
                    colors[slot] = c

    font_scheme = root.find(".//a:fontScheme", NS)
    if font_scheme is not None:
        for group_tag, prefix in [("a:majorFont", "major"), ("a:minorFont", "minor")]:
            g = font_scheme.find(group_tag, NS)
            if g is None:
                continue
            lat = g.find("a:latin", NS)
            ea = g.find("a:ea", NS)
            cs = g.find("a:cs", NS)
            if lat is not None and lat.attrib.get("typeface"):
                fonts[f"{prefix}_latin"] = lat.attrib["typeface"]
            if ea is not None and ea.attrib.get("typeface"):
                fonts[f"{prefix}_ea"] = ea.attrib["typeface"]
            if cs is not None and cs.attrib.get("typeface"):
                fonts[f"{prefix}_cs"] = cs.attrib["typeface"]
            # Check explicit Hans/Hant East Asian script typeface if ea is blank
            if not fonts[f"{prefix}_ea"]:
                for fnode in g.findall("a:font", NS):
                    if fnode.attrib.get("script") in ("Hans", "Hant") and fnode.attrib.get("typeface"):
                        fonts[f"{prefix}_ea"] = fnode.attrib["typeface"]
                        break

    return {"part": theme_part, "name": theme_name, "colors": colors, "fonts": fonts}


def classify_layout_role(layout_name: str, layout_type: str, placeholders: List[Dict[str, Any]]) -> str:
    low = (layout_name or "").lower()
    lt = (layout_type or "").lower()
    ph_types = [p.get("type", "") for p in placeholders]
    body_count = sum(1 for t in ph_types if t in ("body", "obj", "tbl", "chart", "pic", "dgm", ""))

    if lt == "title" or "ctrTitle" in ph_types or any(k in low for k in ("title slide", "cover", "封面", "标题幻灯片")):
        return "title"
    if lt == "sechead" or any(k in low for k in ("section", "divider", "章节", "过渡")):
        return "section"
    if lt in ("twoobj", "txandtwoobj", "twoobjandtx") or body_count >= 2 or any(k in low for k in ("two content", "two column", "comparison", "两栏", "对比", "双栏")):
        return "two_column"
    if lt == "blank" or (not placeholders and ("blank" in low or "空白" in low)):
        return "blank"
    if any(k in low for k in ("picture", "figure", "caption", "图文")):
        return "figure_text"
    if any(k in low for k in ("title and content", "content", "标题和内容", "正文", "obj")) or ("title" in ph_types and body_count >= 1):
        return "title_content"
    if "title" in ph_types:
        return "title_only"
    return "other"


def extract_shape_tree_geometry(
    sp_tree: Optional[ET.Element],
    slide_w_in: float,
    slide_h_in: float,
    master_ph_lookup: Optional[Dict[Tuple[str, str], Dict[str, Any]]] = None,
    clr_scheme: Optional[Dict[str, str]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Returns (placeholders, protected_zones) from a master or layout spTree.
    Protected zones include logos (p:pic), decorative edge banners, and footer/date/slide-number placeholders.
    """
    placeholders: List[Dict[str, Any]] = []
    protected_zones: List[Dict[str, Any]] = []
    if sp_tree is None:
        return placeholders, protected_zones
    scheme = clr_scheme or {}

    for sp in sp_tree.findall("p:sp", NS):
        nv = sp.find("p:nvSpPr", NS)
        cNvPr = nv.find("p:cNvPr", NS) if nv is not None else None
        nvPr = nv.find("p:nvPr", NS) if nv is not None else None
        name = cNvPr.attrib.get("name", "") if cNvPr is not None else ""
        ph = nvPr.find("p:ph", NS) if nvPr is not None else None
        spPr = sp.find("p:spPr", NS)
        bbox = parse_xfrm(spPr.find("a:xfrm", NS) if spPr is not None else None)
        fill_hex = resolve_color_element(spPr.find("a:solidFill", NS) if spPr is not None else None, scheme)

        if ph is not None:
            ph_type = ph.attrib.get("type", "body")
            ph_idx = ph.attrib.get("idx", "")
            if bbox is None and master_ph_lookup:
                bbox = master_ph_lookup.get((ph_type, ph_idx)) or master_ph_lookup.get((ph_type, ""))
            item = {
                "name": name,
                "type": ph_type,
                "idx": ph_idx,
                "bbox": bbox,
            }
            placeholders.append(item)
            if ph_type in ("ftr", "dt", "sldNum", "hdr") and bbox is not None:
                protected_zones.append(
                    {
                        "role": f"placeholder_{ph_type}",
                        "name": name,
                        "bbox": bbox,
                        "fill_color": fill_hex,
                    }
                )
        else:
            # Non-placeholder fixed shape on master/layout (e.g., header bar, footer bar, logo badge)
            if bbox is None:
                continue
            w, h = bbox["width_in"], bbox["height_in"]
            top, left = bbox["top_in"], bbox["left_in"]
            # Skip full-slide background rectangles
            if w >= slide_w_in * 0.92 and h >= slide_h_in * 0.85:
                continue
            # Check if near top/bottom/corner (header bar, footer bar, badge)
            is_top_band = top + h <= slide_h_in * 0.22
            is_bottom_band = top >= slide_h_in * 0.82
            is_corner_badge = (w <= slide_w_in * 0.30 and h <= slide_h_in * 0.22) and (
                top <= slide_h_in * 0.20 or top + h >= slide_h_in * 0.80
            )
            if is_top_band or is_bottom_band or is_corner_badge:
                role = "footer_bar" if is_bottom_band else ("header_bar" if is_top_band else "badge")
                protected_zones.append({"role": role, "name": name, "bbox": bbox, "fill_color": fill_hex})

    for pic in sp_tree.findall("p:pic", NS):
        nv = pic.find("p:nvPicPr", NS)
        cNvPr = nv.find("p:cNvPr", NS) if nv is not None else None
        name = cNvPr.attrib.get("name", "Logo") if cNvPr is not None else "Logo"
        spPr = pic.find("p:spPr", NS)
        bbox = parse_xfrm(spPr.find("a:xfrm", NS) if spPr is not None else None)
        if bbox is None:
            continue
        # Skip full-bleed background images
        if bbox["width_in"] >= slide_w_in * 0.92 and bbox["height_in"] >= slide_h_in * 0.85:
            continue
        protected_zones.append({"role": "logo", "name": name, "bbox": bbox})

    return placeholders, protected_zones


def compute_safe_content_rect(
    slide_w_in: float,
    slide_h_in: float,
    placeholders: List[Dict[str, Any]],
    protected_zones: List[Dict[str, Any]],
) -> Dict[str, float]:
    """Computes a safe content box avoiding margins, title band, footer band, and master/layout logos."""
    left = max(0.55, round(slide_w_in * 0.05, 3))
    right = slide_w_in - max(0.55, round(slide_w_in * 0.05, 3))
    top = max(1.30, round(slide_h_in * 0.18, 3))
    bottom = slide_h_in - max(0.55, round(slide_h_in * 0.08, 3))

    # Respect explicit title placeholder bottom
    for ph in placeholders:
        if ph.get("type") in ("title", "ctrTitle") and ph.get("bbox"):
            b = ph["bbox"]
            title_bottom = b["top_in"] + b["height_in"] + 0.12
            if title_bottom < slide_h_in * 0.35:
                top = max(top, round(title_bottom, 3))

    # Respect protected zones
    for z in protected_zones:
        b = z.get("bbox")
        if not b:
            continue
        zt, zb = b["top_in"], b["top_in"] + b["height_in"]
        zl, zr = b["left_in"], b["left_in"] + b["width_in"]
        # Footer / bottom zone
        if zt >= slide_h_in * 0.75:
            bottom = min(bottom, round(zt - 0.12, 3))
        # Header / top bar
        elif zb <= slide_h_in * 0.25:
            top = max(top, round(zb + 0.12, 3))
        # Left or right sidebar badge
        elif zr <= slide_w_in * 0.22 and zt >= top and zb <= bottom:
            left = max(left, round(zr + 0.12, 3))
        elif zl >= slide_w_in * 0.78 and zt >= top and zb <= bottom:
            right = min(right, round(zl - 0.12, 3))

    # Safety clamp
    if bottom - top < 2.5:
        top = round(slide_h_in * 0.18, 3)
        bottom = round(slide_h_in * 0.88, 3)
    if right - left < 4.0:
        left = 0.55
        right = round(slide_w_in - 0.55, 3)

    return {
        "left_in": round(left, 4),
        "top_in": round(top, 4),
        "width_in": round(right - left, 4),
        "height_in": round(bottom - top, 4),
        "right_in": round(right, 4),
        "bottom_in": round(bottom, 4),
    }


def inspect_ooxml_template(
    pptx_path: Path,
    installed_lower: Set[str],
    installed_map: Dict[str, str],
    presets: Dict[str, Any],
) -> Dict[str, Any]:
    with zipfile.ZipFile(pptx_path, "r") as zf:
        names = set(zf.namelist())
        ct_xml = zf.read("[Content_Types].xml").decode("utf-8", errors="replace") if "[Content_Types].xml" in names else ""
        is_potx = pptx_path.suffix.lower() == ".potx" or "presentationml.template.main+xml" in ct_xml

        pres_part = "ppt/presentation.xml"
        pres_root = ET.fromstring(zf.read(pres_part))
        pres_rels = read_rels(zf, pres_part)

        sld_sz = pres_root.find("p:sldSz", NS)
        w_emu = int(sld_sz.attrib.get("cx", "12192000")) if sld_sz is not None else 12192000
        h_emu = int(sld_sz.attrib.get("cy", "6858000")) if sld_sz is not None else 6858000
        w_in = emu_to_in(w_emu)
        h_in = emu_to_in(h_emu)

        # Find first slideMaster
        master_part = None
        for rinfo in pres_rels.values():
            if rinfo["type"].endswith("/slideMaster"):
                master_part = rinfo["resolved"]
                break
        if not master_part:
            masters = sorted(n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
            master_part = masters[0] if masters else None

        theme_data = {"part": None, "name": "", "colors": {}, "fonts": {}}
        master_bg_hex = "#FFFFFF"
        master_placeholders: List[Dict[str, Any]] = []
        master_protected: List[Dict[str, Any]] = []
        layouts: List[Dict[str, Any]] = []

        if master_part and master_part in names:
            master_rels = read_rels(zf, master_part)
            theme_part = None
            for rinfo in master_rels.values():
                if rinfo["type"].endswith("/theme"):
                    theme_part = rinfo["resolved"]
                    break
            if theme_part and theme_part in names:
                theme_data = parse_theme_xml(zf, theme_part)

            m_root = ET.fromstring(zf.read(master_part))
            m_csld = m_root.find("p:cSld", NS)
            if m_csld is not None:
                bg = m_csld.find("p:bg", NS)
                if bg is not None:
                    bg_pr = bg.find("p:bgPr", NS)
                    if bg_pr is not None:
                        sf = bg_pr.find("a:solidFill", NS)
                        c = resolve_color_element(sf, theme_data["colors"])
                        if c:
                            master_bg_hex = c
                sp_tree = m_csld.find("p:spTree", NS)
                master_placeholders, master_protected = extract_shape_tree_geometry(sp_tree, w_in, h_in, clr_scheme=theme_data["colors"])
            elif theme_data["colors"].get("lt1"):
                master_bg_hex = theme_data["colors"]["lt1"]

            master_ph_lookup: Dict[Tuple[str, str], Dict[str, Any]] = {}
            for ph in master_placeholders:
                if ph.get("bbox"):
                    master_ph_lookup[(ph["type"], ph["idx"])] = ph["bbox"]
                    master_ph_lookup.setdefault((ph["type"], ""), ph["bbox"])

            # Layout order from slideMaster sldLayoutIdLst if available
            layout_parts: List[str] = []
            sld_layout_id_lst = m_root.find("p:sldLayoutIdLst", NS)
            if sld_layout_id_lst is not None:
                for lid in sld_layout_id_lst.findall("p:sldLayoutId", NS):
                    rid = lid.attrib.get(f"{{{NS['r']}}}id", "")
                    if rid in master_rels:
                        layout_parts.append(master_rels[rid]["resolved"])
            if not layout_parts:
                layout_parts = sorted(
                    rinfo["resolved"]
                    for rinfo in master_rels.values()
                    if rinfo["type"].endswith("/slideLayout")
                )

            for idx, lpart in enumerate(layout_parts):
                if lpart not in names:
                    continue
                l_root = ET.fromstring(zf.read(lpart))
                l_type = l_root.attrib.get("type", "")
                l_csld = l_root.find("p:cSld", NS)
                l_name = l_csld.attrib.get("name", f"Layout {idx + 1}") if l_csld is not None else f"Layout {idx + 1}"
                l_sp_tree = l_csld.find("p:spTree", NS) if l_csld is not None else None
                l_phs, l_prot = extract_shape_tree_geometry(l_sp_tree, w_in, h_in, master_ph_lookup, clr_scheme=theme_data["colors"])
                combined_prot = list(master_protected) + list(l_prot)
                safe_rect = compute_safe_content_rect(w_in, h_in, l_phs, combined_prot)
                role = classify_layout_role(l_name, l_type, l_phs)
                layouts.append(
                    {
                        "index": idx,
                        "part": lpart,
                        "name": l_name,
                        "ooxml_type": l_type,
                        "role": role,
                        "placeholders": l_phs,
                        "layout_protected_zones": l_prot,
                        "safe_rect_in": safe_rect,
                    }
                )

        # Sample slide count inside template
        sld_id_lst = pres_root.find("p:sldIdLst", NS)
        sample_slide_count = len(sld_id_lst.findall("p:sldId", NS)) if sld_id_lst is not None else 0

        # Audit template fonts
        fonts_raw = theme_data.get("fonts", {})
        font_audit = {
            "major_latin": resolve_font_with_audit(fonts_raw.get("major_latin"), installed_lower, installed_map, presets, is_ea=False),
            "minor_latin": resolve_font_with_audit(fonts_raw.get("minor_latin"), installed_lower, installed_map, presets, is_ea=False),
            "major_ea": resolve_font_with_audit(fonts_raw.get("major_ea") or fonts_raw.get("major_latin"), installed_lower, installed_map, presets, is_ea=True),
            "minor_ea": resolve_font_with_audit(fonts_raw.get("minor_ea") or fonts_raw.get("minor_latin"), installed_lower, installed_map, presets, is_ea=True),
        }

        # Collect any substituted font disclosures
        font_substitutions = []
        seen_sub = set()
        for slot, info in font_audit.items():
            if info.get("substituted"):
                key = (info["requested"], info["resolved"])
                if key not in seen_sub:
                    seen_sub.add(key)
                    font_substitutions.append(
                        {
                            "slot": slot,
                            "requested_font": info["requested"],
                            "substitute_font": info["resolved"],
                            "tag": "[FONT_SUBSTITUTED]",
                            "reason": info.get("note", ""),
                        }
                    )

        # Default safe rect across content layouts
        content_layouts = [l for l in layouts if l["role"] in ("title_content", "two_column", "figure_text")]
        default_safe = (
            content_layouts[0]["safe_rect_in"]
            if content_layouts
            else compute_safe_content_rect(w_in, h_in, master_placeholders, master_protected)
        )

        return {
            "source_type": "ooxml_template",
            "path": str(pptx_path),
            "filename": pptx_path.name,
            "sha256": sha256_bytes(pptx_path.read_bytes()),
            "is_potx": is_potx,
            "width_emu": w_emu,
            "height_emu": h_emu,
            "width_in": w_in,
            "height_in": h_in,
            "aspect_ratio": round(w_in / h_in, 4) if h_in else 0.0,
            "aspect_ratio_label": aspect_ratio_label(w_in, h_in),
            "master_part": master_part,
            "master_bg_color": master_bg_hex,
            "theme": theme_data,
            "colors": theme_data.get("colors", {}),
            "fonts_raw": fonts_raw,
            "font_audit": font_audit,
            "font_substitutions": font_substitutions,
            "master_placeholders": master_placeholders,
            "master_protected_zones": master_protected,
            "layouts": layouts,
            "default_safe_rect_in": default_safe,
            "sample_slide_count": sample_slide_count,
        }


def parse_brand_guide(
    guide_path: Path,
    installed_lower: Set[str],
    installed_map: Dict[str, str],
    presets: Dict[str, Any],
) -> Dict[str, Any]:
    """Extracts template styling constraints from a JSON or Markdown brand guide."""
    text = guide_path.read_text(encoding="utf-8", errors="replace")
    colors: Dict[str, str] = {}
    fonts_raw: Dict[str, Optional[str]] = {
        "major_latin": None,
        "minor_latin": None,
        "major_ea": None,
        "minor_ea": None,
    }
    w_in, h_in = 13.3333, 7.5
    footer_text = ""

    if guide_path.suffix.lower() == ".json":
        data = load_json_safe(guide_path)
        for k, v in (data.get("colors") or data.get("palette") or {}).items():
            hx = normalize_hex(str(v))
            if hx:
                colors[k] = hx
        fdict = data.get("fonts") or {}
        for k in ("major_latin", "minor_latin", "major_ea", "minor_ea"):
            if fdict.get(k):
                fonts_raw[k] = str(fdict[k])
        if fdict.get("heading") and not fonts_raw["major_latin"]:
            fonts_raw["major_latin"] = str(fdict["heading"])
        if fdict.get("body") and not fonts_raw["minor_latin"]:
            fonts_raw["minor_latin"] = str(fdict["body"])
        ar = str(data.get("aspect_ratio", "")).strip()
        if ar == "4:3":
            w_in, h_in = 10.0, 7.5
        elif ar == "16:9":
            w_in, h_in = 13.3333, 7.5
        footer_text = str(data.get("footer", data.get("footer_text", "")))
    else:
        hexes = re.findall(r"#[0-9A-Fa-f]{6}\b", text)
        slots = ["accent1", "accent2", "dk1", "lt1", "accent3", "accent4"]
        for i, hx in enumerate(hexes[: len(slots)]):
            colors[slots[i]] = hx.upper()
        if re.search(r"\b4\s*:\s*3\b", text):
            w_in, h_in = 10.0, 7.5
        m_hf = re.search(r"(?:heading|title|标题)[^\n:：]*[:：]\s*([A-Za-z0-9 \-\u4e00-\u9fff]+)", text, re.I)
        if m_hf:
            fonts_raw["major_latin"] = m_hf.group(1).strip()
        m_bf = re.search(r"(?:body|text|正文)[^\n:：]*[:：]\s*([A-Za-z0-9 \-\u4e00-\u9fff]+)", text, re.I)
        if m_bf:
            fonts_raw["minor_latin"] = m_bf.group(1).strip()

    # Fill defaults from preset
    base_preset_key = "symposium_4x3_classic" if abs(w_in - 10.0) < 0.1 else "academic_16x9_navy"
    base_preset = presets.get("presets", {}).get(base_preset_key, {})
    merged_colors = dict(base_preset.get("colors", {}))
    merged_colors.update(colors)
    for k, v in base_preset.get("fonts", {}).items():
        if not fonts_raw.get(k):
            fonts_raw[k] = v

    font_audit = {
        slot: resolve_font_with_audit(fonts_raw.get(slot), installed_lower, installed_map, presets, is_ea=("ea" in slot))
        for slot in ("major_latin", "minor_latin", "major_ea", "minor_ea")
    }
    font_substitutions = [
        {
            "slot": slot,
            "requested_font": info["requested"],
            "substitute_font": info["resolved"],
            "tag": "[FONT_SUBSTITUTED]",
            "reason": info.get("note", ""),
        }
        for slot, info in font_audit.items()
        if info.get("substituted")
    ]
    w_emu = int(round(w_in * EMU_PER_INCH))
    h_emu = int(round(h_in * EMU_PER_INCH))
    return {
        "source_type": "brand_guide",
        "path": str(guide_path),
        "filename": guide_path.name,
        "is_potx": False,
        "width_emu": w_emu,
        "height_emu": h_emu,
        "width_in": round(w_in, 4),
        "height_in": round(h_in, 4),
        "aspect_ratio": round(w_in / h_in, 4),
        "aspect_ratio_label": aspect_ratio_label(w_in, h_in),
        "master_part": None,
        "master_bg_color": merged_colors.get("lt1", "#FFFFFF"),
        "colors": merged_colors,
        "fonts_raw": fonts_raw,
        "font_audit": font_audit,
        "font_substitutions": font_substitutions,
        "master_placeholders": [],
        "master_protected_zones": [],
        "layouts": [],
        "default_safe_rect_in": {
            "left_in": 0.65,
            "top_in": 1.45,
            "width_in": round(w_in - 1.3, 4),
            "height_in": round(h_in - 2.1, 4),
            "right_in": round(w_in - 0.65, 4),
            "bottom_in": round(h_in - 0.65, 4),
        },
        "footer_default": footer_text or base_preset.get("footer_default", ""),
    }


# ---------- Pure-Stdlib OOXML Source Deck Extractor ----------

def extract_omml_text(node: ET.Element) -> str:
    """Extracts readable mathematical text from Office MathML (<m:oMath>)."""
    parts = [t.text for t in node.iter(f"{{{NS['m']}}}t") if t.text]
    return "".join(parts).strip()


def extract_paragraph_info(p_el: ET.Element, clr_scheme: Dict[str, str]) -> Dict[str, Any]:
    pPr = p_el.find("a:pPr", NS)
    level = int(pPr.attrib.get("lvl", "0")) if pPr is not None else 0
    algn = pPr.attrib.get("algn") if pPr is not None else None
    runs_text: List[str] = []
    fonts: Set[str] = set()
    sizes_pt: List[float] = []
    colors: Set[str] = set()
    equations: List[str] = []

    for child in p_el:
        tag = child.tag
        if tag == f"{{{NS['a']}}}r":
            rPr = child.find("a:rPr", NS)
            t = child.find("a:t", NS)
            txt = t.text if (t is not None and t.text) else ""
            if txt:
                runs_text.append(txt)
            if rPr is not None:
                if "sz" in rPr.attrib:
                    try:
                        sizes_pt.append(round(int(rPr.attrib["sz"]) / 100.0, 2))
                    except ValueError:
                        pass
                for ftag in ("a:latin", "a:ea", "a:cs"):
                    fn = rPr.find(ftag, NS)
                    if fn is not None and fn.attrib.get("typeface"):
                        fonts.add(fn.attrib["typeface"])
                sf = rPr.find("a:solidFill", NS)
                c = resolve_color_element(sf, clr_scheme)
                if c:
                    colors.add(c)
        elif tag == f"{{{NS['a']}}}fld":
            t = child.find("a:t", NS)
            if t is not None and t.text:
                runs_text.append(t.text)
        elif tag == f"{{{NS['a']}}}br":
            runs_text.append("\n")
        elif tag.endswith("}oMath") or tag.endswith("}oMathPara"):
            eq = extract_omml_text(child)
            if eq:
                equations.append(eq)
                runs_text.append(eq)
        else:
            # Check nested alternateContent containing OMML
            for omath in child.iter(f"{{{NS['m']}}}oMath"):
                eq = extract_omml_text(omath)
                if eq:
                    equations.append(eq)
                    runs_text.append(eq)

    full_text = "".join(runs_text).strip()
    return {
        "text": full_text,
        "level": level,
        "align": algn,
        "fonts": sorted(fonts),
        "sizes_pt": sorted(set(sizes_pt)),
        "colors": sorted(colors),
        "equations": equations,
    }


def extract_source_deck(
    pptx_path: Path,
    extract_media_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    with zipfile.ZipFile(pptx_path, "r") as zf:
        names = set(zf.namelist())
        pres_part = "ppt/presentation.xml"
        pres_root = ET.fromstring(zf.read(pres_part))
        pres_rels = read_rels(zf, pres_part)

        sld_sz = pres_root.find("p:sldSz", NS)
        w_emu = int(sld_sz.attrib.get("cx", "9144000")) if sld_sz is not None else 9144000
        h_emu = int(sld_sz.attrib.get("cy", "6858000")) if sld_sz is not None else 6858000
        w_in, h_in = emu_to_in(w_emu), emu_to_in(h_emu)

        # Theme colors for color resolution
        clr_scheme: Dict[str, str] = {}
        theme_parts = sorted(n for n in names if re.match(r"ppt/theme/theme\d+\.xml$", n))
        if theme_parts:
            clr_scheme = parse_theme_xml(zf, theme_parts[0]).get("colors", {})

        # Slide order via sldIdLst
        slide_parts: List[str] = []
        sld_id_lst = pres_root.find("p:sldIdLst", NS)
        if sld_id_lst is not None:
            for sid in sld_id_lst.findall("p:sldId", NS):
                rid = sid.attrib.get(f"{{{NS['r']}}}id", "")
                if rid in pres_rels:
                    slide_parts.append(pres_rels[rid]["resolved"])
        if not slide_parts:
            slide_parts = sorted(
                (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
            )

        if extract_media_dir is not None:
            extract_media_dir.mkdir(parents=True, exist_ok=True)

        slides_out: List[Dict[str, Any]] = []
        all_numbers: List[Dict[str, Any]] = []
        all_table_cells: List[Dict[str, Any]] = []
        all_fig_refs: List[str] = []
        all_citations: List[str] = []
        all_fonts: Set[str] = set()

        for s_idx, spart in enumerate(slide_parts, start=1):
            if spart not in names:
                continue
            s_root = ET.fromstring(zf.read(spart))
            s_rels = read_rels(zf, spart)

            layout_name = ""
            notes_part = None
            for rinfo in s_rels.values():
                if rinfo["type"].endswith("/slideLayout") and rinfo["resolved"] in names:
                    lroot = ET.fromstring(zf.read(rinfo["resolved"]))
                    lcsld = lroot.find("p:cSld", NS)
                    if lcsld is not None:
                        layout_name = lcsld.attrib.get("name", "")
                elif rinfo["type"].endswith("/notesSlide"):
                    notes_part = rinfo["resolved"]

            csld = s_root.find("p:cSld", NS)
            sp_tree = csld.find("p:spTree", NS) if csld is not None else None

            title_text = ""
            subtitle_text = ""
            bullets: List[Dict[str, Any]] = []
            text_boxes: List[Dict[str, Any]] = []
            tables: List[Dict[str, Any]] = []
            images: List[Dict[str, Any]] = []
            equations: List[str] = []
            slide_texts: List[str] = []

            if sp_tree is not None:
                for sp in sp_tree.findall("p:sp", NS):
                    nv = sp.find("p:nvSpPr", NS)
                    cNvPr = nv.find("p:cNvPr", NS) if nv is not None else None
                    nvPr = nv.find("p:nvPr", NS) if nv is not None else None
                    sp_name = cNvPr.attrib.get("name", "") if cNvPr is not None else ""
                    ph = nvPr.find("p:ph", NS) if nvPr is not None else None
                    ph_type = ph.attrib.get("type", "") if ph is not None else ""
                    spPr = sp.find("p:spPr", NS)
                    bbox = parse_xfrm(spPr.find("a:xfrm", NS) if spPr is not None else None)
                    txBody = sp.find("p:txBody", NS)
                    if txBody is None:
                        continue
                    paras = [extract_paragraph_info(p, clr_scheme) for p in txBody.findall("a:p", NS)]
                    non_empty = [p for p in paras if p["text"]]
                    if not non_empty:
                        continue

                    for p in non_empty:
                        all_fonts.update(p["fonts"])
                        equations.extend(p["equations"])
                        slide_texts.append(p["text"])

                    combined = "\n".join(p["text"] for p in non_empty)
                    # Determine shape role
                    is_footer_or_num = ph_type in ("ftr", "sldNum", "dt") or (
                        bbox is not None and bbox["top_in"] >= h_in * 0.87 and len(combined) <= 80
                    )
                    is_title = ph_type in ("title", "ctrTitle") or (
                        not title_text
                        and not is_footer_or_num
                        and bbox is not None
                        and bbox["top_in"] <= h_in * 0.22
                        and (any(sz >= 20 for p in non_empty for sz in p["sizes_pt"]) or len(non_empty) <= 2)
                    )
                    is_subtitle = ph_type == "subTitle"

                    if is_footer_or_num:
                        role = ph_type or "footer"
                    elif is_title and not title_text:
                        role = "title"
                        title_text = " ".join(p["text"] for p in non_empty)
                    elif is_subtitle and not subtitle_text:
                        role = "subtitle"
                        subtitle_text = "\n".join(p["text"] for p in non_empty)
                    else:
                        role = "body"
                        for p in non_empty:
                            bullets.append(
                                {
                                    "text": p["text"],
                                    "level": p["level"],
                                    "fonts": p["fonts"],
                                    "sizes_pt": p["sizes_pt"],
                                }
                            )

                    text_boxes.append(
                        {
                            "name": sp_name,
                            "role": role,
                            "ph_type": ph_type,
                            "bbox": bbox,
                            "paragraphs": non_empty,
                        }
                    )

                # Native tables inside graphicFrame
                for gf in sp_tree.findall("p:graphicFrame", NS):
                    tbl = gf.find(".//a:tbl", NS)
                    if tbl is None:
                        continue
                    nv = gf.find("p:nvGraphicFramePr/p:cNvPr", NS)
                    tname = nv.attrib.get("name", f"Table_{len(tables)+1}") if nv is not None else f"Table_{len(tables)+1}"
                    bbox = parse_xfrm(gf.find("p:xfrm", NS))
                    rows: List[List[str]] = []
                    for r_i, tr in enumerate(tbl.findall("a:tr", NS)):
                        row_cells: List[str] = []
                        for c_i, tc in enumerate(tr.findall("a:tc", NS)):
                            t_paras = [
                                extract_paragraph_info(p, clr_scheme)["text"]
                                for p in tc.findall(".//a:p", NS)
                            ]
                            cell_txt = " ".join(x for x in t_paras if x).strip()
                            row_cells.append(cell_txt)
                            if cell_txt:
                                slide_texts.append(cell_txt)
                                all_table_cells.append(
                                    {
                                        "slide": s_idx,
                                        "table_index": len(tables) + 1,
                                        "row": r_i,
                                        "col": c_i,
                                        "text": cell_txt,
                                    }
                                )
                        rows.append(row_cells)
                    tables.append({"name": tname, "bbox": bbox, "rows": rows})

                # Embedded pictures
                for pic in sp_tree.findall("p:pic", NS):
                    nv = pic.find("p:nvPicPr/p:cNvPr", NS)
                    pname = nv.attrib.get("name", f"Picture_{len(images)+1}") if nv is not None else f"Picture_{len(images)+1}"
                    pdescr = nv.attrib.get("descr", "") if nv is not None else ""
                    blip = pic.find(".//a:blip", NS)
                    embed_rid = blip.attrib.get(f"{{{NS['r']}}}embed", "") if blip is not None else ""
                    bbox = parse_xfrm(pic.find("p:spPr/a:xfrm", NS))
                    media_part = s_rels.get(embed_rid, {}).get("resolved") if embed_rid else None
                    extracted_path = None
                    w_px, h_px, fmt, digest = None, None, "unknown", None
                    if media_part and media_part in names:
                        raw = zf.read(media_part)
                        w_px, h_px, fmt = parse_image_dimensions_bytes(raw)
                        digest = sha256_bytes(raw)
                        if extract_media_dir is not None:
                            ext = Path(media_part).suffix or f".{fmt}"
                            out_fn = f"src_s{s_idx:02d}_img{len(images)+1:02d}{ext}"
                            out_fp = extract_media_dir / out_fn
                            out_fp.write_bytes(raw)
                            extracted_path = str(out_fp)
                    images.append(
                        {
                            "name": pname,
                            "alt_text": pdescr,
                            "media_part": media_part,
                            "extracted_path": extracted_path,
                            "width_px": w_px,
                            "height_px": h_px,
                            "format": fmt,
                            "sha256": digest,
                            "aspect_ratio_natural": round(w_px / h_px, 4) if (w_px and h_px) else None,
                            "bbox": bbox,
                        }
                    )

            # Speaker notes
            notes_text = ""
            if notes_part and notes_part in names:
                n_root = ET.fromstring(zf.read(notes_part))
                note_lines: List[str] = []
                for sp in n_root.findall(".//p:sp", NS):
                    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                    if ph is not None and ph.attrib.get("type") == "sldNum":
                        continue
                    tx = sp.find("p:txBody", NS)
                    if tx is None:
                        continue
                    for p in tx.findall("a:p", NS):
                        pi = extract_paragraph_info(p, clr_scheme)
                        if pi["text"]:
                            note_lines.append(pi["text"])
                notes_text = "\n".join(note_lines).strip()

            joined_slide_text = "\n".join(slide_texts)
            slide_nums = extract_numbers_from_text(joined_slide_text)
            for num in slide_nums:
                all_numbers.append({"slide": s_idx, "value": num})
            slide_fig_refs = extract_fig_table_refs(joined_slide_text + "\n" + notes_text)
            slide_cits = extract_citations(joined_slide_text + "\n" + notes_text)
            for fr in slide_fig_refs:
                if fr not in all_fig_refs:
                    all_fig_refs.append(fr)
            for ct in slide_cits:
                if ct not in all_citations:
                    all_citations.append(ct)

            slides_out.append(
                {
                    "slide_index": s_idx,
                    "source_locator": f"{pptx_path.name}:slide_{s_idx}",
                    "part": spart,
                    "source_layout_name": layout_name,
                    "title": title_text,
                    "subtitle": subtitle_text,
                    "bullets": bullets,
                    "text_boxes": text_boxes,
                    "tables": tables,
                    "images": images,
                    "equations": equations,
                    "notes": notes_text,
                    "numbers": slide_nums,
                    "fig_table_refs": slide_fig_refs,
                    "citations": slide_cits,
                }
            )

        return {
            "path": str(pptx_path),
            "filename": pptx_path.name,
            "sha256": sha256_bytes(pptx_path.read_bytes()),
            "width_emu": w_emu,
            "height_emu": h_emu,
            "width_in": w_in,
            "height_in": h_in,
            "aspect_ratio": round(w_in / h_in, 4) if h_in else 0.0,
            "aspect_ratio_label": aspect_ratio_label(w_in, h_in),
            "slide_count": len(slides_out),
            "fonts_used": sorted(all_fonts),
            "slides": slides_out,
            "all_numbers": all_numbers,
            "all_table_cells": all_table_cells,
            "all_fig_table_refs": all_fig_refs,
            "all_citations": all_citations,
        }


# ---------- Source Paper / Text Extractor ----------

def extract_pdf_pages(pdf_path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """Multi-backend PDF page text extractor: pymupdf -> pdfplumber -> pypdf -> pdftotext."""
    pages: List[Dict[str, Any]] = []

    # 1. PyMuPDF
    try:
        import pymupdf  # type: ignore

        doc = pymupdf.open(str(pdf_path))
        for i, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            garbled, ginfo = detect_garbled_text(txt)
            pages.append(
                {
                    "page": i,
                    "locator": f"{pdf_path.name}:p{i}",
                    "text": txt.strip(),
                    "unreadable": garbled,
                    "tag": "[UNREADABLE]" if garbled else None,
                    "diagnostics": ginfo,
                }
            )
        doc.close()
        return pages, "pymupdf"
    except Exception:
        pass

    # 2. pdfplumber
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(pdf_path)) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                garbled, ginfo = detect_garbled_text(txt)
                pages.append(
                    {
                        "page": i,
                        "locator": f"{pdf_path.name}:p{i}",
                        "text": txt.strip(),
                        "unreadable": garbled,
                        "tag": "[UNREADABLE]" if garbled else None,
                        "diagnostics": ginfo,
                    }
                )
        return pages, "pdfplumber"
    except Exception:
        pass

    # 3. pypdf
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(pdf_path))
        for i, page in enumerate(reader.pages, start=1):
            txt = page.extract_text() or ""
            garbled, ginfo = detect_garbled_text(txt)
            pages.append(
                {
                    "page": i,
                    "locator": f"{pdf_path.name}:p{i}",
                    "text": txt.strip(),
                    "unreadable": garbled,
                    "tag": "[UNREADABLE]" if garbled else None,
                    "diagnostics": ginfo,
                }
            )
        return pages, "pypdf"
    except Exception:
        pass

    # 4. pdftotext CLI
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            proc = subprocess.run(
                [pdftotext, "-layout", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if proc.returncode == 0:
                raw_pages = proc.stdout.split("\x0c")
                for i, txt in enumerate(raw_pages, start=1):
                    if i == len(raw_pages) and not txt.strip():
                        continue
                    garbled, ginfo = detect_garbled_text(txt)
                    pages.append(
                        {
                            "page": i,
                            "locator": f"{pdf_path.name}:p{i}",
                            "text": txt.strip(),
                            "unreadable": garbled,
                            "tag": "[UNREADABLE]" if garbled else None,
                            "diagnostics": ginfo,
                        }
                    )
                return pages, "pdftotext"
        except Exception:
            pass

    return [
        {
            "page": 1,
            "locator": f"{pdf_path.name}:p1",
            "text": "",
            "unreadable": True,
            "tag": "[UNREADABLE]",
            "diagnostics": {"reason": "no_pdf_backend_available"},
        }
    ], "none"


def extract_source_document(doc_path: Path) -> Dict[str, Any]:
    suffix = doc_path.suffix.lower()
    sections: List[Dict[str, Any]] = []
    captions: List[Dict[str, Any]] = []
    tables_md: List[Dict[str, Any]] = []
    all_text_parts: List[str] = []
    backend = "utf8_text"

    if suffix == ".pdf":
        pages, backend = extract_pdf_pages(doc_path)
        for p in pages:
            txt = p["text"]
            all_text_parts.append(txt)
            # Extract figure/table captions on page
            for line in txt.splitlines():
                ls = line.strip()
                if re.match(r"^(?:Fig(?:ure|\.)?|Table|Tab\.|图|表)\s*S?\d+", ls, re.I):
                    captions.append({"locator": p["locator"], "caption": ls})
            sections.append(
                {
                    "heading": f"Page {p['page']}",
                    "locator": p["locator"],
                    "text": txt,
                    "unreadable": p["unreadable"],
                    "tag": p["tag"],
                    "numbers": extract_numbers_from_text(txt),
                    "fig_table_refs": extract_fig_table_refs(txt),
                    "citations": extract_citations(txt),
                }
            )
    else:
        raw = doc_path.read_text(encoding="utf-8", errors="replace")
        lines = raw.splitlines()
        cur_heading = doc_path.stem
        cur_start = 1
        cur_buf: List[str] = []

        def flush(end_line: int) -> None:
            txt = "\n".join(cur_buf).strip()
            if not txt:
                return
            all_text_parts.append(txt)
            sections.append(
                {
                    "heading": cur_heading,
                    "locator": f"{doc_path.name}:L{cur_start}-L{end_line}",
                    "text": txt,
                    "unreadable": False,
                    "tag": None,
                    "numbers": extract_numbers_from_text(txt),
                    "fig_table_refs": extract_fig_table_refs(txt),
                    "citations": extract_citations(txt),
                }
            )

        for idx, line in enumerate(lines, start=1):
            m_md = re.match(r"^#{1,4}\s+(.+)$", line.strip())
            m_tex = re.match(r"^\\(?:sub)*section\*?\{(.+?)\}", line.strip())
            if m_md or m_tex:
                flush(idx - 1)
                cur_heading = (m_md.group(1) if m_md else m_tex.group(1)).strip()
                cur_start = idx
                cur_buf = []
            else:
                cur_buf.append(line)
            ls = line.strip()
            if re.match(r"^(?:Fig(?:ure|\.)?|Table|Tab\.|图|表)\s*S?\d+", ls, re.I):
                captions.append({"locator": f"{doc_path.name}:L{idx}", "caption": ls})
        flush(len(lines))

        # Parse simple Markdown pipe tables
        i = 0
        while i < len(lines):
            if "|" in lines[i] and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:\-|\+]+\|?\s*$", lines[i + 1]):
                t_start = i + 1
                rows: List[List[str]] = []
                hdr = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(hdr)
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                    i += 1
                tables_md.append(
                    {
                        "locator": f"{doc_path.name}:L{t_start}-L{i}",
                        "rows": rows,
                    }
                )
            else:
                i += 1

    full = "\n".join(all_text_parts)
    return {
        "path": str(doc_path),
        "filename": doc_path.name,
        "format": suffix.lstrip("."),
        "backend": backend,
        "section_count": len(sections),
        "sections": sections,
        "captions": captions,
        "tables": tables_md,
        "all_numbers": sorted(set(extract_numbers_from_text(full))),
        "all_fig_table_refs": extract_fig_table_refs(full),
        "all_citations": extract_citations(full),
    }


def extract_csv_table(csv_path: Path) -> Dict[str, Any]:
    rows: List[List[str]] = []
    delimiter = "\t" if csv_path.suffix.lower() == ".tsv" else ","
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        for row in reader:
            if any(cell.strip() for cell in row):
                rows.append([c.strip() for c in row])
    return {
        "path": str(csv_path),
        "filename": csv_path.name,
        "locator": f"{csv_path.name}:R1-R{len(rows)}",
        "rows": rows,
    }


# ---------- Auto-Discovery & Role Classification ----------

def quick_pptx_slide_text_score(pptx_path: Path) -> Tuple[int, int, bool]:
    """Returns (slide_count, total_chars, is_potx)."""
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            names = set(zf.namelist())
            ct = zf.read("[Content_Types].xml").decode("utf-8", errors="replace") if "[Content_Types].xml" in names else ""
            is_potx = pptx_path.suffix.lower() == ".potx" or "template.main+xml" in ct
            slides = [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]
            chars = 0
            for sp in slides:
                root = ET.fromstring(zf.read(sp))
                chars += sum(len(t.text or "") for t in root.iter(f"{{{NS['a']}}}t"))
            return len(slides), chars, is_potx
    except Exception:
        return 0, 0, pptx_path.suffix.lower() == ".potx"


def discover_inputs(
    input_dir: Path,
    case_data: Dict[str, Any],
    explicit_template: Optional[str],
    explicit_source_deck: Optional[str],
    explicit_paper: Optional[str],
    explicit_brand_guide: Optional[str],
) -> Dict[str, Any]:
    all_files: List[Path] = []
    if input_dir.is_dir():
        for root, _, fns in os.walk(input_dir):
            for fn in sorted(fns):
                fp = Path(root) / fn
                if fp.is_file():
                    all_files.append(fp)

    def resolve_opt(val: Optional[str]) -> Optional[Path]:
        if not val:
            return None
        p = Path(val)
        if p.is_file():
            return p
        cand = input_dir / val
        if cand.is_file():
            return cand
        return None

    # Check case.json explicit hints
    def hint_path(keys: List[str]) -> Optional[Path]:
        for k in keys:
            v = case_data.get(k)
            if isinstance(v, str):
                p = resolve_opt(v)
                if p:
                    return p
        inputs_obj = case_data.get("inputs") or case_data.get("materials") or {}
        if isinstance(inputs_obj, dict):
            for k in keys:
                v = inputs_obj.get(k)
                if isinstance(v, str):
                    p = resolve_opt(v)
                    if p:
                        return p
        return None

    template_path = resolve_opt(explicit_template) or hint_path(
        ["template", "template_path", "target_template", "template_pptx", "template_file"]
    )
    source_deck_path = resolve_opt(explicit_source_deck) or hint_path(
        ["source_deck", "starting_deck", "input_deck", "draft_pptx", "source_pptx", "deck"]
    )
    paper_path = resolve_opt(explicit_paper) or hint_path(
        ["paper", "source_paper", "paper_pdf", "manuscript", "outline", "source_document"]
    )
    brand_guide_path = resolve_opt(explicit_brand_guide) or hint_path(
        ["brand_guide", "style_guide", "theme_spec", "template_spec"]
    )

    pptx_candidates = [p for p in all_files if p.suffix.lower() in (".pptx", ".potx")]
    doc_candidates = [
        p for p in all_files
        if p.suffix.lower() in (".pdf", ".md", ".txt", ".tex")
        and p.name.lower() not in ("task.md", "readme.md")
    ]
    json_candidates = [
        p for p in all_files
        if p.suffix.lower() == ".json" and p.name.lower() != "case.json"
    ]
    image_candidates = [
        p for p in all_files
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".svg")
    ]
    csv_candidates = [p for p in all_files if p.suffix.lower() in (".csv", ".tsv")]

    # Classify PPTX/POTX files if not explicitly assigned
    unassigned_pptx = [p for p in pptx_candidates if p not in (template_path, source_deck_path)]
    for p in list(unassigned_pptx):
        low = p.name.lower()
        sc, chars, is_potx = quick_pptx_slide_text_score(p)
        if is_potx or any(k in low for k in ("template", "theme", "master", "brand", "模板", "母版")):
            if template_path is None:
                template_path = p
                unassigned_pptx.remove(p)
        elif any(k in low for k in ("source", "draft", "legacy", "old", "input", "starting", "原稿", "初稿")):
            if source_deck_path is None:
                source_deck_path = p
                unassigned_pptx.remove(p)

    # Remaining PPTX heuristic by text density
    if unassigned_pptx:
        scored = sorted(
            [(quick_pptx_slide_text_score(p), p) for p in unassigned_pptx],
            key=lambda x: (x[0][1], x[0][0]),
        )
        if template_path is None and source_deck_path is None:
            if len(scored) >= 2:
                template_path = scored[0][1]
                source_deck_path = scored[-1][1]
            else:
                (sc, chars, is_potx), only_p = scored[0]
                if doc_candidates and (sc <= 2 or chars < 400):
                    template_path = only_p
                elif doc_candidates:
                    template_path = only_p
                else:
                    source_deck_path = only_p
        elif template_path is None:
            template_path = scored[0][1]
        elif source_deck_path is None:
            source_deck_path = scored[-1][1]

    # Classify brand guide vs source paper
    for jp in json_candidates:
        if brand_guide_path is None:
            d = load_json_safe(jp)
            if any(k in d for k in ("colors", "palette", "fonts", "aspect_ratio", "brand")):
                brand_guide_path = jp
                break

    papers: List[Path] = []
    if paper_path:
        papers.append(paper_path)
    for dp in doc_candidates:
        if dp == paper_path or dp == brand_guide_path:
            continue
        low = dp.name.lower()
        if brand_guide_path is None and any(k in low for k in ("brand", "style", "theme", "guide", "规范", "配色")):
            brand_guide_path = dp
        else:
            papers.append(dp)

    return {
        "all_input_files": [str(p) for p in all_files],
        "template_path": template_path,
        "source_deck_path": source_deck_path,
        "brand_guide_path": brand_guide_path,
        "paper_paths": papers,
        "image_paths": image_candidates,
        "csv_paths": csv_candidates,
    }


def extract_constraints_from_case(case_data: Dict[str, Any], task_md_text: str) -> Dict[str, Any]:
    case_id = str(
        case_data.get("case_id")
        or case_data.get("id")
        or case_data.get("task_id")
        or "[NOT_REPORTED]"
    )
    output_contract = case_data.get("output_contract") or case_data.get("required_outputs") or {}
    required_result_keys: List[str] = []
    if isinstance(output_contract, dict):
        if isinstance(output_contract.get("required_fields"), list):
            required_result_keys = [str(k) for k in output_contract["required_fields"]]
        elif isinstance(output_contract.get("result_json_fields"), list):
            required_result_keys = [str(k) for k in output_contract["result_json_fields"]]
        elif isinstance(output_contract.get("fields"), list):
            required_result_keys = [str(k) for k in output_contract["fields"]]
        else:
            required_result_keys = [str(k) for k in output_contract.keys()]
    elif isinstance(output_contract, list):
        required_result_keys = [str(k) for k in output_contract]

    constraints = {
        "case_id": case_id,
        "output_contract_raw": output_contract,
        "required_result_keys": required_result_keys,
        "audience": case_data.get("audience") or "[NOT_REPORTED]",
        "duration_minutes": case_data.get("duration_minutes") or case_data.get("time_limit_minutes") or "[NOT_REPORTED]",
        "target_slide_count": case_data.get("slide_count") or case_data.get("target_slides") or "[NOT_REPORTED]",
        "task_md_present": bool(task_md_text.strip()),
    }
    return constraints


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Extract target template geometry/theme/fonts, source deck verbatim contents, and paper evidence."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, templates, and materials")
    ap.add_argument("--case-json", default=None, help="Explicit path to case.json (defaults to <input-dir>/case.json)")
    ap.add_argument("--task-md", default=None, help="Explicit path to task.md (defaults to <input-dir>/task.md)")
    ap.add_argument("--template", default=None, help="Explicit target .pptx/.potx template path")
    ap.add_argument("--source-deck", default=None, help="Explicit source .pptx deck path to adapt")
    ap.add_argument("--source-paper", default=None, help="Explicit source paper (.pdf/.md/.txt/.tex) path")
    ap.add_argument("--brand-guide", default=None, help="Explicit JSON/MD brand style guide path")
    ap.add_argument("--style-preset", default="academic_16x9_navy", help="Fallback preset name when no template/brand guide is provided")
    ap.add_argument("--extract-media-dir", default="/app/work/source_media", help="Directory to unpack source deck embedded media")
    ap.add_argument("--out-index", default="/app/work/template_source_index.json", help="Output JSON path for full index")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output JSON path for concise brief")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    case_json_path = Path(args.case_json) if args.case_json else (input_dir / "case.json")
    task_md_path = Path(args.task_md) if args.task_md else (input_dir / "task.md")

    case_data = load_json_safe(case_json_path) if case_json_path.is_file() else {}
    task_md_text = task_md_path.read_text(encoding="utf-8", errors="replace") if task_md_path.is_file() else ""

    presets = load_presets_resource()
    installed_lower, installed_map, font_probe_method = discover_installed_fonts()
    discovered = discover_inputs(
        input_dir=input_dir,
        case_data=case_data,
        explicit_template=args.template,
        explicit_source_deck=args.source_deck,
        explicit_paper=args.source_paper,
        explicit_brand_guide=args.brand_guide,
    )

    # 1. Extract target template (or brand guide, or fallback preset)
    target_template: Dict[str, Any]
    if discovered["template_path"] is not None:
        target_template = inspect_ooxml_template(
            discovered["template_path"], installed_lower, installed_map, presets
        )
    elif discovered["brand_guide_path"] is not None:
        target_template = parse_brand_guide(
            discovered["brand_guide_path"], installed_lower, installed_map, presets
        )
    else:
        preset_cfg = presets.get("presets", {}).get(args.style_preset) or next(
            iter(presets.get("presets", {}).values()), {}
        )
        fonts_raw = preset_cfg.get("fonts", {})
        font_audit = {
            slot: resolve_font_with_audit(fonts_raw.get(slot), installed_lower, installed_map, presets, is_ea=("ea" in slot))
            for slot in ("major_latin", "minor_latin", "major_ea", "minor_ea")
        }
        w_in = float(preset_cfg.get("width_in", 13.3333))
        h_in = float(preset_cfg.get("height_in", 7.5))
        target_template = {
            "source_type": "preset_fallback",
            "preset_name": args.style_preset,
            "path": None,
            "filename": None,
            "is_potx": False,
            "width_emu": int(preset_cfg.get("width_emu", 12192000)),
            "height_emu": int(preset_cfg.get("height_emu", 6858000)),
            "width_in": w_in,
            "height_in": h_in,
            "aspect_ratio": round(w_in / h_in, 4),
            "aspect_ratio_label": preset_cfg.get("aspect_ratio_label", "16:9"),
            "master_part": None,
            "master_bg_color": preset_cfg.get("colors", {}).get("lt1", "#FFFFFF"),
            "colors": preset_cfg.get("colors", {}),
            "fonts_raw": fonts_raw,
            "font_audit": font_audit,
            "font_substitutions": [
                {
                    "slot": slot,
                    "requested_font": info["requested"],
                    "substitute_font": info["resolved"],
                    "tag": "[FONT_SUBSTITUTED]",
                    "reason": info.get("note", ""),
                }
                for slot, info in font_audit.items()
                if info.get("substituted")
            ],
            "master_placeholders": [],
            "master_protected_zones": [],
            "layouts": [],
            "default_safe_rect_in": {
                "left_in": 0.65,
                "top_in": 1.45,
                "width_in": round(w_in - 1.3, 4),
                "height_in": round(h_in - 2.1, 4),
                "right_in": round(w_in - 0.65, 4),
                "bottom_in": round(h_in - 0.65, 4),
            },
            "footer_default": preset_cfg.get("footer_default", "Academic Research Presentation"),
        }

    # 2. Extract source deck if present
    source_deck = None
    if discovered["source_deck_path"] is not None:
        media_dir = Path(args.extract_media_dir) if args.extract_media_dir else None
        source_deck = extract_source_deck(discovered["source_deck_path"], extract_media_dir=media_dir)

    # 3. Extract source papers / documents
    source_documents = [extract_source_document(p) for p in discovered["paper_paths"]]

    # 4. Inspect external figure assets
    external_images: List[Dict[str, Any]] = []
    for ip in discovered["image_paths"]:
        raw = ip.read_bytes()
        w_px, h_px, fmt = parse_image_dimensions_bytes(raw)
        external_images.append(
            {
                "path": str(ip),
                "filename": ip.name,
                "stem": ip.stem,
                "width_px": w_px,
                "height_px": h_px,
                "format": fmt,
                "aspect_ratio_natural": round(w_px / h_px, 4) if (w_px and h_px) else None,
                "sha256": sha256_bytes(raw),
            }
        )

    # 5. Extract CSV/TSV tables
    external_tables = [extract_csv_table(cp) for cp in discovered["csv_paths"]]

    constraints = extract_constraints_from_case(case_data, task_md_text)

    # Compute migration mode & aspect ratio delta
    aspect_migration = "new_deck_from_paper"
    if source_deck is not None:
        src_ar = source_deck["aspect_ratio_label"]
        tgt_ar = target_template["aspect_ratio_label"]
        if src_ar != tgt_ar:
            aspect_migration = f"aspect_ratio_migration:{src_ar}->{tgt_ar}"
        else:
            aspect_migration = f"same_aspect_retemplate:{src_ar}"

    full_index = {
        "schema_version": "1.0.0",
        "case_constraints": constraints,
        "runtime_environment": {
            "python_version": sys.version.split()[0],
            "font_probe_method": font_probe_method,
            "installed_font_count": len(installed_lower),
            "installed_fonts_sample": sorted(list(installed_map.values()))[:40],
        },
        "discovered_files": {
            "input_dir": str(input_dir),
            "all_files": discovered["all_input_files"],
            "template_path": str(discovered["template_path"]) if discovered["template_path"] else None,
            "source_deck_path": str(discovered["source_deck_path"]) if discovered["source_deck_path"] else None,
            "brand_guide_path": str(discovered["brand_guide_path"]) if discovered["brand_guide_path"] else None,
            "paper_paths": [str(p) for p in discovered["paper_paths"]],
            "image_paths": [str(p) for p in discovered["image_paths"]],
            "csv_paths": [str(p) for p in discovered["csv_paths"]],
        },
        "migration_mode": aspect_migration,
        "target_template": target_template,
        "source_deck": source_deck,
        "source_documents": source_documents,
        "external_images": external_images,
        "external_tables": external_tables,
    }

    out_index_path = Path(args.out_index)
    out_index_path.parent.mkdir(parents=True, exist_ok=True)
    out_index_path.write_text(json.dumps(full_index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    brief = {
        "case_id": constraints["case_id"],
        "required_result_keys": constraints["required_result_keys"],
        "audience": constraints["audience"],
        "duration_minutes": constraints["duration_minutes"],
        "target_slide_count": constraints["target_slide_count"],
        "migration_mode": aspect_migration,
        "target_template_summary": {
            "source_type": target_template["source_type"],
            "filename": target_template.get("filename"),
            "is_potx": target_template.get("is_potx", False),
            "dimensions_in": [target_template["width_in"], target_template["height_in"]],
            "aspect_ratio_label": target_template["aspect_ratio_label"],
            "colors": target_template.get("colors", {}),
            "layout_roles": [
                {"index": l["index"], "name": l["name"], "role": l["role"]}
                for l in target_template.get("layouts", [])
            ],
            "protected_zone_count": len(target_template.get("master_protected_zones", [])),
            "default_safe_rect_in": target_template.get("default_safe_rect_in"),
            "font_substitutions": target_template.get("font_substitutions", []),
        },
        "source_deck_summary": (
            {
                "filename": source_deck["filename"],
                "slide_count": source_deck["slide_count"],
                "aspect_ratio_label": source_deck["aspect_ratio_label"],
                "total_numbers": len(source_deck["all_numbers"]),
                "total_table_cells": len(source_deck["all_table_cells"]),
                "total_images": sum(len(s["images"]) for s in source_deck["slides"]),
                "slides_with_notes": sum(1 for s in source_deck["slides"] if s["notes"]),
            }
            if source_deck
            else None
        ),
        "source_documents_summary": [
            {
                "filename": d["filename"],
                "backend": d["backend"],
                "section_count": d["section_count"],
                "caption_count": len(d["captions"]),
                "table_count": len(d["tables"]),
                "unreadable_sections": sum(1 for s in d["sections"] if s["unreadable"]),
            }
            for d in source_documents
        ],
        "external_image_count": len(external_images),
        "external_table_count": len(external_tables),
    }

    out_brief_path = Path(args.out_brief)
    out_brief_path.parent.mkdir(parents=True, exist_ok=True)
    out_brief_path.write_text(json.dumps(brief, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"[EXTRACT OK] case_id={brief['case_id']} mode={aspect_migration} "
        f"template={target_template.get('filename') or target_template.get('preset_name')} "
        f"({target_template['aspect_ratio_label']}) "
        f"font_subs={len(target_template.get('font_substitutions', []))} "
        f"src_slides={source_deck['slide_count'] if source_deck else 0} "
        f"docs={len(source_documents)}"
    )


if __name__ == "__main__":
    main()
