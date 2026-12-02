#!/usr/bin/env python3
"""Script 3: Independent dual visual-integrity, data-grounding & Harbor contract verifier.

Audits chart.svg, chart.png, chart.pdf, plot_spec.json, chart_provenance.json,
reproduce_chart.py, and /app/output/result.json directly against /input/ raw source data,
chart_data_index.json, and /input/case.json across 7 independent gates:
  1. Export Format & Editable Vector Source Integrity (SVG XML, <text> non-outlined, 300-DPI PNG, PDF, script AST)
  2. Independent Data-to-Chart Grounding (recomputes means/SDs/SEMs/CI95/medians/raw values from raw files)
  3. Bar-Chart Zero-Baseline & Statistical Honesty (zero-baseline check, explicit SD/SEM/CI/IQR, sample size n)
  4. Axis Labels, Exact Units & Scientific Entity Fidelity (units, spelling, zero tofu/garble)
  5. SVG Spatial Layout, Overlap & Canvas Clipping Audit (full 2D affine transform bbox intersection)
  6. Colorblind Safety (Viénot CVD simulation) & WCAG 2.1 Text Contrast
  7. Harbor Output Contract & Provenance Completeness (exact case_id + output_contract fields)

Python 3.8+ standard library baseline (optional Pillow pixel-variance check if available).
"""

import argparse
import ast
import csv
import hashlib
import json
import math
import os
import re
import statistics
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timezone

_T_CRIT_95 = {
    1: 12.706205, 2: 4.302653, 3: 3.182446, 4: 2.776445, 5: 2.570582,
    6: 2.446912, 7: 2.364624, 8: 2.306004, 9: 2.262157, 10: 2.228139,
    11: 2.200985, 12: 2.178813, 13: 2.160369, 14: 2.144787, 15: 2.131450,
    16: 2.119905, 17: 2.109816, 18: 2.100922, 19: 2.093024, 20: 2.085963,
    21: 2.079614, 22: 2.073873, 23: 2.068658, 24: 2.063899, 25: 2.059539,
    26: 2.055529, 27: 2.051831, 28: 2.048407, 29: 2.045230, 30: 2.042272,
}

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "-", "--", ".", "nd", "n.d."}
GARBLE_CHARS = {"\ufffd", "\u25a1", "\u25af"}
ERROR_DISCLOSURE_RE = re.compile(r"\b(SD|SEM|S\.D\.|S\.E\.M\.|95%\s*CI|CI95|CI|IQR)\b|标准差|标准误|置信区间|四分位", re.I)
SAMPLE_SIZE_RE = re.compile(r"\bn\s*=\s*\d+|样本量\s*[=:：]?\s*\d+", re.I)
KNOWN_SAFE_PALETTES = {"okabe_ito", "tol_bright", "tol_muted", "tol_high_contrast", "viridis", "cividis"}
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def t_crit_95(df):
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    z = 1.959963984540054
    return z + (z ** 3 + z) / (4.0 * df) + (5.0 * z ** 5 + 16.0 * z ** 3 + 3.0 * z) / (96.0 * df * df)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text_safely(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_float(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    s = str(val).strip()
    if s.lower() in MISSING_TOKENS:
        return None
    s = s.replace(",", "")
    if s.endswith("%"):
        s = s[:-1]
    try:
        f = float(s)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except ValueError:
        return None


def percentile_sorted(sorted_vals, p):
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def compute_stats(vals):
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": 0.0, "sd": 0.0, "sem": 0.0, "ci95": 0.0, "median": 0.0, "iqr": 0.0}
    sv = sorted(vals)
    m = sum(sv) / n
    sd = statistics.stdev(sv) if n >= 2 else 0.0
    sem = sd / math.sqrt(n) if n >= 2 else 0.0
    ci95 = t_crit_95(n - 1) * sem if n >= 2 else 0.0
    q1 = percentile_sorted(sv, 0.25)
    med = percentile_sorted(sv, 0.50)
    q3 = percentile_sorted(sv, 0.75)
    return {"n": n, "mean": m, "sd": sd, "sem": sem, "ci95": ci95, "median": med, "iqr": q3 - q1}


def _col_letters_to_idx(letters):
    idx = 0
    for ch in letters:
        if "A" <= ch.upper() <= "Z":
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def load_table_by_row(file_path, sheet=None):
    """Independently read raw table into dict mapping 1-based row_num -> dict(col -> val)."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".csv", ".tsv"):
        lines = read_text_safely(file_path).splitlines()
        if not lines:
            return {}
        delim = "\t" if ext == ".tsv" else max(("\t", ",", ";"), key=lambda d: "\n".join(lines[:10]).count(d))
        if "\n".join(lines[:10]).count(delim) == 0:
            delim = ","
        rows = list(csv.reader(lines, delimiter=delim))
        headers = [h.strip() or f"col_{i+1}" for i, h in enumerate(rows[0])]
        out = {}
        for idx, row in enumerate(rows[1:], start=2):
            if any(c.strip() for c in row):
                padded = row + [""] * max(0, len(headers) - len(row))
                out[idx] = dict(zip(headers, padded[: len(headers)]))
        return out
    if ext == ".jsonl":
        out = {}
        for idx, line in enumerate(read_text_safely(file_path).splitlines(), start=1):
            if line.strip():
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out[idx] = {str(k): v for k, v in obj.items()}
        return out
    if ext == ".json":
        obj = json.loads(read_text_safely(file_path))
        lst = obj if isinstance(obj, list) else None
        if isinstance(obj, dict):
            if sheet and isinstance(obj.get(sheet), list):
                lst = obj[sheet]
            else:
                lst = next((v for v in obj.values() if isinstance(v, list) and v and isinstance(v[0], dict)), None)
        if not lst:
            return {}
        return {idx: {str(k): v for k, v in item.items()} for idx, item in enumerate(lst, start=1) if isinstance(item, dict)}
    if ext == ".xlsx":
        with zipfile.ZipFile(file_path, "r") as zf:
            names = set(zf.namelist())
            shared = []
            if "xl/sharedStrings.xml" in names:
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"))
            targets = []
            if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
                wb = ET.fromstring(zf.read("xl/workbook.xml"))
                rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                rmap = {}
                for r in rels.iter():
                    if r.tag.endswith("}Relationship") or r.tag == "Relationship":
                        tgt = r.attrib.get("Target", "").lstrip("/")
                        if tgt and not tgt.startswith("xl/"):
                            tgt = "xl/" + tgt
                        rmap[r.attrib.get("Id", "")] = tgt
                for sh in wb.iter():
                    if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                        rid = next((v for k, v in sh.attrib.items() if k.endswith("}id") or k == "r:id"), None)
                        if rid in rmap:
                            targets.append((sh.attrib.get("name", "Sheet"), rmap[rid]))
            if not targets:
                targets = [(os.path.basename(n), n) for n in sorted(names) if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
            chosen = next((t for t in targets if sheet and t[0] == sheet), targets[0] if targets else None)
            if not chosen:
                return {}
            sroot = ET.fromstring(zf.read(chosen[1]))
            rows_raw = []
            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                rnum = int(row_el.attrib.get("r", len(rows_raw) + 1))
                rmap = {}
                max_c = -1
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    m_col = re.match(r"([A-Za-z]+)", c_el.attrib.get("r", ""))
                    c_idx = _col_letters_to_idx(m_col.group(1)) if m_col else (max_c + 1)
                    max_c = max(max_c, c_idx)
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                    else:
                        v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            val = shared[int(v_el.text)] if (ctype == "s" and v_el.text.isdigit() and int(v_el.text) < len(shared)) else v_el.text
                    rmap[c_idx] = val
                if max_c >= 0:
                    rlist = [rmap.get(i, "") for i in range(max_c + 1)]
                    if any(str(x).strip() for x in rlist):
                        rows_raw.append((rnum, rlist))
            if len(rows_raw) < 2:
                return {}
            headers = [str(h).strip() or f"col_{i+1}" for i, h in enumerate(rows_raw[0][1])]
            return {rnum: dict(zip(headers, (rv + [""] * max(0, len(headers) - len(rv)))[: len(headers)])) for rnum, rv in rows_raw[1:]}
    if ext in (".md", ".txt"):
        lines = read_text_safely(file_path).splitlines()
        t_idx = 0
        i = 0
        while i < len(lines) - 1:
            if "|" in lines[i] and re.match(r"^\|?[\s:-]+\|[\s|:-]+$", lines[i + 1].strip()):
                t_idx += 1
                headers = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out = {}
                j = i + 2
                while j < len(lines) and "|" in lines[j].strip():
                    cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                    padded = cells + [""] * max(0, len(headers) - len(cells))
                    out[j + 1] = dict(zip(headers, padded[: len(headers)]))
                    j += 1
                if not sheet or sheet == f"md_table_{t_idx}":
                    return out
                i = j
            else:
                i += 1
    return {}


# --- 2D Affine matrix helpers for accurate SVG text bounding-box geometry ---

def mat_mul(a, b):
    return (
        a[0] * b[0] + a[2] * b[1],
        a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3],
        a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4],
        a[1] * b[4] + a[3] * b[5] + a[5],
    )


def apply_mat(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def parse_svg_transform(tstr):
    m = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not tstr:
        return m
    for fn, args_s in re.findall(r"(translate|scale|rotate|matrix)\s*\(([^)]*)\)", tstr):
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", args_s)]
        cur = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        if fn == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            cur = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif fn == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            cur = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif fn == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            ca, sa = math.cos(rad), math.sin(rad)
            rot = (ca, sa, -sa, ca, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                cur = mat_mul(mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                cur = rot
        elif fn == "matrix" and len(nums) >= 6:
            cur = tuple(nums[:6])
        m = mat_mul(m, cur)
    return m


def parse_style_dict(style_str):
    d = {}
    if not style_str:
        return d
    for part in style_str.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            d[k.strip().lower()] = v.strip()
    return d


def parse_font_size(el, style_d):
    raw = style_d.get("font-size") or el.attrib.get("font-size") or ""
    if not raw and "font" in style_d:
        m = re.search(r"(\d+(?:\.\d+)?)\s*(px|pt)?", style_d["font"])
        if m:
            raw = m.group(0)
    m = re.search(r"(\d+(?:\.\d+)?)\s*(px|pt)?", str(raw))
    if not m:
        return 10.0
    val = float(m.group(1))
    unit = (m.group(2) or "px").lower()
    return val * 1.333 if unit == "pt" else val


def estimate_text_width(text, font_px):
    w = 0.0
    for ch in text:
        if CJK_RE.match(ch):
            w += font_px * 0.96
        elif ch in " ilI1.,;:|!'":
            w += font_px * 0.30
        elif ch in "MW@#%&":
            w += font_px * 0.78
        else:
            w += font_px * 0.54
    return max(w, font_px * 0.4)


def extract_svg_text_boxes(svg_root):
    """Traverse SVG XML collecting every visible <text> node with accurate transformed bbox."""
    vb_raw = svg_root.attrib.get("viewBox", "")
    if vb_raw:
        nums = [float(x) for x in re.split(r"[\s,]+", vb_raw.strip()) if x]
        vb = (nums[0], nums[1], nums[2], nums[3]) if len(nums) >= 4 else (0.0, 0.0, 640.0, 360.0)
    else:
        w = float(re.sub(r"[^0-9.]", "", svg_root.attrib.get("width", "640")) or 640)
        h = float(re.sub(r"[^0-9.]", "", svg_root.attrib.get("height", "360")) or 360)
        vb = (0.0, 0.0, w, h)

    boxes = []
    ident = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    def _walk(el, parent_m):
        tag = el.tag.split("}")[-1]
        if tag in ("defs", "clipPath", "metadata", "style", "desc", "title"):
            return
        style_d = parse_style_dict(el.attrib.get("style", ""))
        if style_d.get("display") == "none" or style_d.get("visibility") == "hidden" or el.attrib.get("visibility") == "hidden":
            return
        cur_m = mat_mul(parent_m, parse_svg_transform(el.attrib.get("transform", "")))
        if tag == "text":
            txt = "".join(el.itertext()).strip()
            if txt:
                x = float(re.findall(r"[-+]?\d*\.?\d+", el.attrib.get("x", "0"))[0]) if re.findall(r"[-+]?\d*\.?\d+", el.attrib.get("x", "0")) else 0.0
                y = float(re.findall(r"[-+]?\d*\.?\d+", el.attrib.get("y", "0"))[0]) if re.findall(r"[-+]?\d*\.?\d+", el.attrib.get("y", "0")) else 0.0
                fsize = parse_font_size(el, style_d)
                anchor = (style_d.get("text-anchor") or el.attrib.get("text-anchor") or "start").lower()
                fill = style_d.get("fill") or el.attrib.get("fill") or "#1F2933"
                lines = [ln for ln in txt.splitlines() if ln.strip()] or [txt]
                tw = max(estimate_text_width(ln, fsize) for ln in lines)
                th = fsize * 0.92 * len(lines)
                if anchor == "middle":
                    lx0, lx1 = x - tw / 2.0, x + tw / 2.0
                elif anchor == "end":
                    lx0, lx1 = x - tw, x
                else:
                    lx0, lx1 = x, x + tw
                # Baseline sits near bottom of glyph box (~0.82 ascent, ~0.18 descent)
                ly0, ly1 = y - th * 0.80, y + fsize * 0.16
                corners = [apply_mat(cur_m, cx, cy) for cx in (lx0, lx1) for cy in (ly0, ly1)]
                xs = [p[0] for p in corners]
                ys = [p[1] for p in corners]
                boxes.append({
                    "id": el.attrib.get("id", ""),
                    "text": txt,
                    "font_px": round(fsize, 2),
                    "fill": fill,
                    "bbox": (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)),
                })
        else:
            for ch in el:
                _walk(ch, cur_m)

    _walk(svg_root, ident)
    return vb, boxes


# --- Colorblind (Viénot 1999) & WCAG 2.1 contrast math ---

def parse_hex_color(c):
    if not isinstance(c, str):
        return None
    m = re.match(r"^#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})$", c.strip())
    if not m:
        return None
    h = m.group(1)
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0


def srgb_to_lin(c):
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def wcag_contrast(hex1, hex2="#FFFFFF"):
    rgb1 = parse_hex_color(hex1)
    rgb2 = parse_hex_color(hex2)
    if not rgb1 or not rgb2:
        return None
    l1 = 0.2126 * srgb_to_lin(rgb1[0]) + 0.7152 * srgb_to_lin(rgb1[1]) + 0.0722 * srgb_to_lin(rgb1[2])
    l2 = 0.2126 * srgb_to_lin(rgb2[0]) + 0.7152 * srgb_to_lin(rgb2[1]) + 0.0722 * srgb_to_lin(rgb2[2])
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def simulate_deuteranopia(rgb):
    r, g, b = srgb_to_lin(rgb[0]), srgb_to_lin(rgb[1]), srgb_to_lin(rgb[2])
    dr = 0.29275 * r + 0.70725 * g
    dg = 0.29275 * r + 0.70725 * g
    db = -0.02234 * r + 0.02234 * g + 1.0 * b
    return (dr, dg, db)


def cvd_min_distance(hex_list):
    rgbs = [parse_hex_color(c) for c in hex_list]
    rgbs = [r for r in rgbs if r is not None]
    if len(rgbs) < 2:
        return 1.0, None
    min_d = 1e9
    worst_pair = None
    sim = [simulate_deuteranopia(r) for r in rgbs]
    for i in range(len(sim)):
        for j in range(i + 1, len(sim)):
            d = math.sqrt(sum((sim[i][k] - sim[j][k]) ** 2 for k in range(3)))
            if d < min_d:
                min_d = d
                worst_pair = (hex_list[i], hex_list[j])
    return round(min_d, 4), worst_pair


def inspect_png_file(png_path):
    if not png_path or not os.path.isfile(png_path):
        return {"exists": False, "valid": False, "error": "PNG file missing"}
    raw = open(png_path, "rb").read()
    if len(raw) < 33 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"exists": True, "valid": False, "error": "Invalid PNG signature"}
    w, h, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    dpi = None
    pos = 8
    while pos + 8 <= len(raw):
        clen = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        if ctype == b"pHYs" and clen == 9:
            px, py, unit = struct.unpack(">IIB", raw[pos + 8 : pos + 17])
            if unit == 1:
                dpi = round(px * 0.0254, 1)
            break
        pos += 12 + clen
    non_blank = True
    try:
        from PIL import Image
        im = Image.open(png_path).convert("RGB")
        extrema = im.getextrema()
        non_blank = any(lo != hi for lo, hi in extrema)
    except Exception:
        # Pure-stdlib heuristic: compressed IDAT size vs solid canvas
        non_blank = len(raw) > 2500
    return {
        "exists": True,
        "valid": True,
        "width_px": w,
        "height_px": h,
        "dpi": dpi,
        "non_blank": non_blank,
        "size_bytes": len(raw),
    }


def normalize_output_contract(case_obj):
    if not isinstance(case_obj, dict):
        return []
    raw_c = case_obj.get("output_contract")
    if isinstance(raw_c, list):
        return [str(x) for x in raw_c if isinstance(x, str)]
    if isinstance(raw_c, dict):
        for k in ("required_fields", "required", "fields", "properties"):
            v = raw_c.get(k)
            if isinstance(v, list):
                return [str(x) for x in v]
            if isinstance(v, dict):
                return list(v.keys())
        return [k for k in raw_c.keys() if k not in ("description", "version", "notes", "format")]
    return []


def run_verification(args):
    findings = []

    def add(severity, gate, code, message, details=None):
        findings.append({
            "severity": severity,
            "gate": gate,
            "code": code,
            "message": message,
            "details": details or {},
        })

    out_dir = os.path.abspath(args.out_dir) if args.out_dir else os.getcwd()
    svg_path = args.svg or os.path.join(out_dir, "chart.svg")
    png_path = args.png or os.path.join(out_dir, "chart.png")
    pdf_path = args.pdf or os.path.join(out_dir, "chart.pdf")
    prov_path = args.provenance or os.path.join(out_dir, "chart_provenance.json")
    spec_path = args.spec or os.path.join(out_dir, "plot_spec.json")
    repro_path = args.reproduce or os.path.join(out_dir, "reproduce_chart.py")
    result_path = args.result or os.path.join(out_dir, "result.json")

    idx_obj = json.loads(read_text_safely(args.index)) if (args.index and os.path.isfile(args.index)) else {}
    case_obj = json.loads(read_text_safely(args.case)) if (args.case and os.path.isfile(args.case)) else {}
    prov = json.loads(read_text_safely(prov_path)) if os.path.isfile(prov_path) else {}
    spec = json.loads(read_text_safely(spec_path)) if os.path.isfile(spec_path) else {}
    input_dir = args.input_dir or idx_obj.get("input_dir") or spec.get("input_dir") or (os.path.dirname(os.path.abspath(args.case)) if args.case else "")

    # --- GATE 1: Export Format & Editable Source Integrity ---
    svg_root = None
    svg_text_boxes = []
    svg_vb = (0.0, 0.0, 0.0, 0.0)
    all_svg_text = ""

    if not os.path.isfile(svg_path) or os.path.getsize(svg_path) == 0:
        add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_SVG", f"Missing or empty editable SVG: {svg_path}")
    else:
        try:
            svg_raw = read_text_safely(svg_path)
            svg_root = ET.fromstring(svg_raw)
            if not svg_root.tag.endswith("svg"):
                add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_SVG", "Root element of chart.svg is not <svg>")
            svg_vb, svg_text_boxes = extract_svg_text_boxes(svg_root)
            all_svg_text = "\n".join(b["text"] for b in svg_text_boxes)
            path_count = sum(1 for el in svg_root.iter() if el.tag.endswith("path"))
            if len(svg_text_boxes) == 0:
                if path_count > 15:
                    add("ERROR", "G1_EXPORTS", "OUTLINED_NON_EDITABLE_TEXT", "chart.svg contains 0 editable <text> nodes and many <path> nodes (text converted to curves).")
                else:
                    add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_SVG", "chart.svg contains 0 visible <text> elements.")
        except ET.ParseError as exc:
            add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_SVG", f"chart.svg XML parse error: {exc}")

    png_info = inspect_png_file(png_path)
    if not png_info.get("valid"):
        add("ERROR", "G1_EXPORTS", "INVALID_OR_LOW_DPI_PNG", f"Invalid or missing PNG preview ({png_path}): {png_info.get('error')}")
    else:
        if not png_info.get("non_blank"):
            add("ERROR", "G1_EXPORTS", "INVALID_OR_LOW_DPI_PNG", "chart.png appears blank (single uniform color).")
        dpi_val = png_info.get("dpi")
        if (dpi_val is not None and dpi_val < 290.0) or (dpi_val is None and png_info.get("width_px", 0) < 750):
            add("ERROR", "G1_EXPORTS", "INVALID_OR_LOW_DPI_PNG", f"chart.png resolution below 300 DPI requirement (dpi={dpi_val}, width={png_info.get('width_px')}px).")

    if not os.path.isfile(pdf_path) or os.path.getsize(pdf_path) < 100:
        add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_PDF", f"Missing or empty vector PDF: {pdf_path}")
    else:
        pdf_raw = open(pdf_path, "rb").read()
        if not pdf_raw.startswith(b"%PDF-") or b"%%EOF" not in pdf_raw[-1024:]:
            add("ERROR", "G1_EXPORTS", "INVALID_OR_MISSING_PDF", "chart.pdf missing valid %PDF- header or %%EOF trailer.")

    if not os.path.isfile(repro_path):
        add("ERROR", "G1_EXPORTS", "MISSING_REPRODUCIBLE_SCRIPT", f"Missing reproducible plotting script: {repro_path}")
    else:
        try:
            ast.parse(read_text_safely(repro_path), filename=repro_path)
        except SyntaxError as exc:
            add("ERROR", "G1_EXPORTS", "MISSING_REPRODUCIBLE_SCRIPT", f"Syntax error in reproduce_chart.py: {exc}")

    if not prov:
        add("ERROR", "G1_EXPORTS", "MISSING_PROVENANCE", f"Missing or unreadable chart_provenance.json: {prov_path}")

    # --- GATE 2: Independent Data-to-Chart Grounding ---
    idx_hashes = {f["rel_path"]: f["sha256"] for f in idx_obj.get("files", [])}
    table_cache = {}
    checked_primitives = 0
    mismatched_primitives = 0

    for sf in prov.get("source_files", []):
        rel = sf.get("source_file", "")
        absp = sf.get("abs_path") or (os.path.join(input_dir, rel) if input_dir else rel)
        if not os.path.isfile(absp):
            add("ERROR", "G2_GROUNDING", "SOURCE_NOT_FOUND", f"Referenced source file does not exist: {rel} ({absp})")
        else:
            actual_sha = sha256_file(absp)
            if sf.get("sha256") and actual_sha != sf["sha256"]:
                add("ERROR", "G2_GROUNDING", "SOURCE_HASH_MISMATCH", f"Source file SHA-256 changed since compile: {rel}")
            if rel in idx_hashes and actual_sha != idx_hashes[rel]:
                add("ERROR", "G2_GROUNDING", "SOURCE_HASH_MISMATCH", f"Source file SHA-256 differs from intake index: {rel}")

    for prim in prov.get("primitives_to_source", []):
        src_rel = prim.get("source_file", "")
        src_abs = prim.get("source_abs") or (os.path.join(input_dir, src_rel) if input_dir else src_rel)
        sheet = prim.get("sheet")
        if not os.path.isfile(src_abs):
            add("ERROR", "G2_GROUNDING", "SOURCE_NOT_FOUND", f"Primitive '{prim.get('primitive_id')}' points to missing file '{src_rel}'.")
            continue
        cache_key = (src_abs, sheet)
        if cache_key not in table_cache:
            table_cache[cache_key] = load_table_by_row(src_abs, sheet=sheet)
        row_map = table_cache[cache_key]
        cols = prim.get("columns", [])
        val_col = cols[-1] if cols else None
        if prim.get("kind") == "scatter_point" and len(cols) >= 2:
            val_col = cols[1]
        source_rows = prim.get("source_rows", [])
        raw_vals = []
        for rn in source_rows:
            rec = row_map.get(rn)
            if rec is None:
                add("ERROR", "G2_GROUNDING", "DATA_MISMATCH", f"Primitive '{prim.get('primitive_id')}' references nonexistent row {rn} in '{src_rel}'.")
                mismatched_primitives += 1
                break
            fv = parse_float(rec.get(val_col))
            if fv is not None:
                raw_vals.append(fv)

        if not raw_vals:
            add("ERROR", "G2_GROUNDING", "DATA_MISMATCH", f"Primitive '{prim.get('primitive_id')}' has 0 valid numeric values in raw rows {source_rows}.")
            mismatched_primitives += 1
            continue

        checked_primitives += 1
        st = compute_stats(raw_vals)
        metric = prim.get("stat_metric", "mean")
        expected_val = st["mean"] if metric == "mean" else (st["median"] if metric == "median" else raw_vals[0])
        claimed_val = prim.get("plotted_value")
        if claimed_val is None or not math.isclose(float(claimed_val), expected_val, rel_tol=1e-3, abs_tol=1e-4):
            add(
                "ERROR", "G2_GROUNDING", "DATA_MISMATCH",
                f"Primitive '{prim.get('primitive_id')}' plotted_value={claimed_val} contradicts raw recomputed {metric}={expected_val:.6f} ({src_rel} rows {source_rows}).",
                {"primitive_id": prim.get("primitive_id"), "claimed": claimed_val, "recomputed": round(expected_val, 6)},
            )
            mismatched_primitives += 1

        if prim.get("n") != st["n"]:
            add("ERROR", "G2_GROUNDING", "DATA_MISMATCH", f"Primitive '{prim.get('primitive_id')}' n={prim.get('n')} contradicts raw count n={st['n']}.")
            mismatched_primitives += 1

        etype = (prim.get("error_type") or "none").upper()
        if etype in ("SD", "SEM", "CI95", "IQR"):
            ekey = "ci95" if etype == "CI95" else etype.lower()
            expected_err = st[ekey]
            claimed_err = prim.get("error_value")
            if claimed_err is None or not math.isclose(float(claimed_err), expected_err, rel_tol=1e-3, abs_tol=1e-4):
                add(
                    "ERROR", "G2_GROUNDING", "DATA_MISMATCH",
                    f"Primitive '{prim.get('primitive_id')}' error_value ({etype})={claimed_err} contradicts raw recomputed {expected_err:.6f}.",
                    {"primitive_id": prim.get("primitive_id"), "claimed_err": claimed_err, "recomputed_err": round(expected_err, 6)},
                )
                mismatched_primitives += 1

    # Also cross-check SVG data-value attributes if present (stdlib SVG / annotated SVG)
    if svg_root is not None and prov.get("primitives_to_source"):
        prim_by_id = {p["primitive_id"]: p for p in prov["primitives_to_source"]}
        for el in svg_root.iter():
            eid = el.attrib.get("id", "")
            dval = el.attrib.get("data-value")
            if eid in prim_by_id and dval is not None:
                try:
                    if not math.isclose(float(dval), float(prim_by_id[eid]["plotted_value"]), rel_tol=1e-3, abs_tol=1e-4):
                        add("ERROR", "G2_GROUNDING", "DATA_MISMATCH", f"SVG element '{eid}' data-value={dval} disagrees with provenance {prim_by_id[eid]['plotted_value']}.")
                except ValueError:
                    pass

    # --- GATE 3: Zero-Baseline & Statistical Honesty ---
    spec_panels = spec.get("panels", [])
    prov_panels = {p["panel_id"]: p for p in prov.get("panels", [])}
    any_error_bars = False
    any_summary_plot = False

    for sp in spec_panels:
        pid = sp.get("panel_id", "panel")
        ctype = sp.get("chart_type", "")
        pp = prov_panels.get(pid, {})
        ylim = pp.get("y_lim") or sp.get("y_lim")
        etype = (sp.get("error_type") or pp.get("error_type") or "none").upper()

        if ctype in ("grouped_bar_with_points", "bar"):
            any_summary_plot = True
            just = (sp.get("zero_baseline_justification") or "").strip()
            if ylim and len(ylim) == 2:
                y0, y1 = float(ylim[0]), float(ylim[1])
                if y0 > 0.0 and y1 > 0.0 and not just:
                    add(
                        "ERROR", "G3_STAT_HONESTY", "BAR_TRUNCATED_Y_AXIS",
                        f"Bar chart panel '{pid}' truncates y-axis at y_min={y0} (> 0) without explicit zero_baseline_justification.",
                        {"panel_id": pid, "y_lim": ylim},
                    )
            elif sp.get("zero_baseline") is False and not just:
                add("ERROR", "G3_STAT_HONESTY", "BAR_TRUNCATED_Y_AXIS", f"Bar chart panel '{pid}' sets zero_baseline=false without justification.")

        if ctype in ("grouped_bar_with_points", "line_with_error_band", "box_strip", "scatter_regression"):
            any_summary_plot = True
        if etype not in ("NONE", ""):
            any_error_bars = True

    if any_error_bars and all_svg_text and not ERROR_DISCLOSURE_RE.search(all_svg_text):
        add("ERROR", "G3_STAT_HONESTY", "UNLABELED_ERROR_BAR", "Figure plots error bars/bands without explicitly disclosing error definition (SD / SEM / 95% CI / IQR) in rendered SVG text.")

    if any_summary_plot and all_svg_text and not SAMPLE_SIZE_RE.search(all_svg_text):
        add("ERROR", "G3_STAT_HONESTY", "MISSING_SAMPLE_SIZE", "Summary plot omits explicit sample size disclosure (e.g., n = ...) in rendered SVG text.")

    # --- GATE 4: Axis Labels, Exact Units & Scientific Entity Fidelity ---
    idx_col_units = {}
    for tbl in idx_obj.get("tables", []):
        for cp in tbl.get("column_profiles", []):
            if cp.get("unit"):
                idx_col_units[(tbl["source_file"], cp["column"])] = cp["unit"]

    for sp in spec_panels:
        pid = sp.get("panel_id", "panel")
        xlbl = (sp.get("x_label") or "").strip()
        ylbl = (sp.get("y_label") or "").strip()
        if not xlbl or not ylbl:
            add("ERROR", "G4_LABELS_ENTITIES", "MISSING_AXIS_LABEL", f"Panel '{pid}' missing x_label or y_label.")
        elif all_svg_text:
            if xlbl not in all_svg_text:
                add("ERROR", "G4_LABELS_ENTITIES", "MISSING_AXIS_LABEL", f"Panel '{pid}' x_label '{xlbl}' not found in rendered SVG text.")
            if ylbl not in all_svg_text:
                add("ERROR", "G4_LABELS_ENTITIES", "MISSING_AXIS_LABEL", f"Panel '{pid}' y_label '{ylbl}' not found in rendered SVG text.")

        # Check units (both declared and inferred from source column header)
        src = sp.get("source_file", "")
        for axis_name, col_key, unit_key, lbl_val in (
            ("x", "x_col", "x_unit", xlbl),
            ("y", "y_col", "y_unit", ylbl),
        ):
            expected_unit = (sp.get(unit_key) or "").strip() or idx_col_units.get((src, sp.get(col_key, "")), "")
            if expected_unit and all_svg_text and expected_unit not in all_svg_text:
                add(
                    "ERROR", "G4_LABELS_ENTITIES", "MISSING_AXIS_UNIT",
                    f"Panel '{pid}' {axis_name}-axis requires unit '{expected_unit}' (from spec/source header) which is missing from rendered SVG text.",
                    {"panel_id": pid, "axis": axis_name, "expected_unit": expected_unit},
                )

        # Check scientific entities verbatim
        for ent in sp.get("scientific_entities", []):
            if ent and all_svg_text and ent not in all_svg_text and ent not in json.dumps(prov, ensure_ascii=False):
                add("WARNING", "G4_LABELS_ENTITIES", "ENTITY_NOT_IN_FIGURE", f"Declared scientific entity '{ent}' not found in rendered SVG text or provenance.")

    # Garbled / tofu glyph check
    for tb in svg_text_boxes:
        if any(ch in tb["text"] for ch in GARBLE_CHARS):
            add("ERROR", "G4_LABELS_ENTITIES", "GARBLED_TEXT", f"Garbled/tofu glyph detected in SVG text: '{tb['text']}'")

    # --- GATE 5: SVG Spatial Layout, Overlap & Clipping Audit ---
    if svg_text_boxes:
        vx0, vy0, vw, vh = svg_vb
        vx1, vy1 = vx0 + vw, vy0 + vh
        margin = 5.0

        for tb in svg_text_boxes:
            x0, y0, x1, y1 = tb["bbox"]
            if x0 < vx0 - margin or y0 < vy0 - margin or x1 > vx1 + margin or y1 > vy1 + margin:
                add(
                    "ERROR", "G5_LAYOUT", "TEXT_CLIPPED",
                    f"SVG text '{tb['text']}' clipped outside viewBox ({svg_vb}); bbox={tb['bbox']}.",
                    {"text": tb["text"], "bbox": tb["bbox"], "viewBox": svg_vb},
                )
            if tb["font_px"] < 5.5:
                add("WARNING", "G5_LAYOUT", "TINY_FONT", f"SVG text '{tb['text']}' font size {tb['font_px']}px is below legible print threshold.")

        overlap_pairs = 0
        for i in range(len(svg_text_boxes)):
            ax0, ay0, ax1, ay1 = svg_text_boxes[i]["bbox"]
            a_area = max((ax1 - ax0) * (ay1 - ay0), 1e-6)
            for j in range(i + 1, len(svg_text_boxes)):
                bx0, by0, bx1, by1 = svg_text_boxes[j]["bbox"]
                iw = min(ax1, bx1) - max(ax0, bx0)
                ih = min(ay1, by1) - max(ay0, by0)
                if iw > 2.0 and ih > 2.0:
                    b_area = max((bx1 - bx0) * (by1 - by0), 1e-6)
                    ratio = (iw * ih) / min(a_area, b_area)
                    if ratio > 0.18:
                        overlap_pairs += 1
                        if overlap_pairs <= 10:
                            add(
                                "ERROR", "G5_LAYOUT", "TEXT_OVERLAP",
                                f"Overlapping SVG text labels: '{svg_text_boxes[i]['text']}' and '{svg_text_boxes[j]['text']}' (overlap_ratio={ratio:.2f}).",
                                {"a": svg_text_boxes[i], "b": svg_text_boxes[j], "overlap_ratio": round(ratio, 3)},
                            )

        if len(spec_panels) >= 2:
            for sp in spec_panels:
                plbl = sp.get("panel_label", "")
                if plbl and plbl not in all_svg_text:
                    add("ERROR", "G5_LAYOUT", "MISSING_PANEL_LABELS", f"Multi-panel figure missing panel badge '{plbl}' in rendered SVG.")

    # --- GATE 6: Colorblind Safety & WCAG 2.1 Contrast ---
    pal_name = str(spec.get("palette", prov.get("palette", "")))
    pal_colors = prov.get("palette_colors_used", [])
    if pal_colors and pal_name not in KNOWN_SAFE_PALETTES:
        min_d, worst = cvd_min_distance(pal_colors[:6])
        if min_d < 0.08:
            add("WARNING", "G6_COLOR_ACCESSIBILITY", "CVD_PALETTE_RISK", f"Series colors {worst} have low deuteranopia separation (d={min_d}); verify Okabe-Ito/Tol palette or dual encoding.")

    has_heatmap = any(sp.get("chart_type") == "heatmap" for sp in spec_panels)
    for tb in svg_text_boxes[:60]:
        if has_heatmap and tb["fill"].strip().lower() in ("#fff", "#ffffff") and re.match(r"^-?\d+(?:\.\d+)?(?:e[-+]?\d+)?$", tb["text"].strip(), re.I):
            continue
        cr = wcag_contrast(tb["fill"], "#FFFFFF")
        if cr is not None and cr < 2.5:
            add("ERROR", "G6_COLOR_ACCESSIBILITY", "LOW_WCAG_CONTRAST", f"SVG text '{tb['text']}' fill {tb['fill']} has failing contrast ratio {cr}:1 against white.")
        elif cr is not None and cr < 4.5 and tb["font_px"] < 14.0:
            add("WARNING", "G6_COLOR_ACCESSIBILITY", "LOW_WCAG_CONTRAST", f"SVG text '{tb['text']}' fill {tb['fill']} contrast ratio {cr}:1 is below WCAG AA 4.5:1.")

    # --- GATE 7: Harbor Output Contract & Result JSON ---
    if not os.path.isfile(result_path):
        add("ERROR", "G7_CONTRACT", "MISSING_RESULT_JSON", f"Missing Harbor result.json: {result_path}")
    else:
        try:
            res_obj = json.loads(read_text_safely(result_path))
            expected_cid = case_obj.get("case_id") or idx_obj.get("case_id")
            if expected_cid and res_obj.get("case_id") != expected_cid:
                add("ERROR", "G7_CONTRACT", "CASE_ID_MISMATCH", f"result.json case_id='{res_obj.get('case_id')}' does not match case.json '{expected_cid}'.")
            req_fields = normalize_output_contract(case_obj)
            if not req_fields:
                req_fields = idx_obj.get("output_contract_required_fields", [])
            for rf in req_fields:
                if rf not in res_obj or res_obj[rf] is None or res_obj[rf] == "":
                    add("ERROR", "G7_CONTRACT", "CONTRACT_MISSING_FIELD", f"result.json missing required output_contract field '{rf}'.")
                elif res_obj[rf] == [] and rf not in ("uncertainty", "change_records"):
                    add("ERROR", "G7_CONTRACT", "CONTRACT_MISSING_FIELD", f"result.json required output_contract field '{rf}' is empty.")
            for core_f in ("case_id", "status", "editable_sources", "exports", "sources", "uncertainty", "change_records"):
                if core_f not in res_obj:
                    add("ERROR", "G7_CONTRACT", "CONTRACT_MISSING_FIELD", f"result.json missing required Harbor field '{core_f}'.")
        except json.JSONDecodeError as exc:
            add("ERROR", "G7_CONTRACT", "INVALID_RESULT_JSON", f"result.json is not valid JSON: {exc}")

    err_count = sum(1 for f in findings if f["severity"] == "ERROR")
    warn_count = sum(1 for f in findings if f["severity"] == "WARNING")
    report = {
        "schema_version": "1.0.0",
        "verified_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "PASS" if err_count == 0 else "FAIL",
        "error_count": err_count,
        "warning_count": warn_count,
        "metrics": {
            "checked_primitives": checked_primitives,
            "mismatched_primitives": mismatched_primitives,
            "svg_text_nodes": len(svg_text_boxes),
            "png_info": png_info,
        },
        "findings": findings,
    }
    return report


def main():
    ap = argparse.ArgumentParser(description="Verify scientific chart visual integrity, data grounding, and Harbor contract.")
    ap.add_argument("--out-dir", required=True, help="Output directory containing chart.svg, chart.png, chart.pdf, result.json")
    ap.add_argument("--index", default=None, help="Path to /app/work/chart_data_index.json")
    ap.add_argument("--case", default=None, help="Path to /input/case.json")
    ap.add_argument("--input-dir", default=None, help="Override /input directory for resolving source files")
    ap.add_argument("--svg", default=None, help="Override path to chart.svg")
    ap.add_argument("--png", default=None, help="Override path to chart.png")
    ap.add_argument("--pdf", default=None, help="Override path to chart.pdf")
    ap.add_argument("--provenance", default=None, help="Override path to chart_provenance.json")
    ap.add_argument("--spec", default=None, help="Override path to plot_spec.json")
    ap.add_argument("--reproduce", default=None, help="Override path to reproduce_chart.py")
    ap.add_argument("--result", default=None, help="Override path to result.json")
    ap.add_argument("--report", default=None, help="Optional JSON file path to save full verification report")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any ERROR finding exists")
    args = ap.parse_args()

    report = run_verification(args)
    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
            f.write("\n")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.strict and report["error_count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
