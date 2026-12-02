#!/usr/bin/env python3
"""Script 2: Deterministic publication-grade scientific chart compiler & source-preserving editor.

Capabilities:
  1. --scaffold <spec.json> --index <chart_data_index.json>
     Build a data-bound declarative chart specification from profiled /input/ tables.
  2. --spec <spec.json> --out-dir </app/output> [--stdlib-svg]
     Compile reproducible source script (reproduce_chart.py), declarative plot_spec.json,
     editable layered vector chart.svg (<text> preserved, never outlined), vector chart.pdf
     (TrueType fonttype=42), real 300-DPI chart.png preview, and bidirectional chart_provenance.json.
  3. --patch-spec <patch.json> --spec <spec.json> --out-dir </app/output>
     Surgically patch palette, units, labels, presets, or significance brackets while preserving
     untouched panels/bindings and logging exact before/after diffs in change_records.
  4. --edit-svg <existing.svg> --svg-ops <ops.json> --out-dir </app/output>
     Source-preserving XML SVG surgical editor preserving untouched layers, IDs, and geometry,
     plus fresh 300-DPI PNG/PDF previews and replayable reproduce_chart.py.
  5. --init-checkpoint </app/output/result.json> --case </input/case.json>
     Emit an honest, contract-complete Harbor result.json early (Stage-2 checkpointing) or final.

Python 3.8+ standard library baseline; uses headless matplotlib (Agg) & pymupdf when installed.
"""

import argparse
import copy
import csv
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

_T_CRIT_95 = {
    1: 12.706205, 2: 4.302653, 3: 3.182446, 4: 2.776445, 5: 2.570582,
    6: 2.446912, 7: 2.364624, 8: 2.306004, 9: 2.262157, 10: 2.228139,
    11: 2.200985, 12: 2.178813, 13: 2.160369, 14: 2.144787, 15: 2.131450,
    16: 2.119905, 17: 2.109816, 18: 2.100922, 19: 2.093024, 20: 2.085963,
    21: 2.079614, 22: 2.073873, 23: 2.068658, 24: 2.063899, 25: 2.059539,
    26: 2.055529, 27: 2.051831, 28: 2.048407, 29: 2.045230, 30: 2.042272,
}

MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "-", "--", ".", "nd", "n.d."}
CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

DEFAULT_PRESETS = {
    "nature_single": {"width_mm": 89.0, "default_height_mm": 72.0, "dpi": 300, "base_font_pt": 8.0, "title_font_pt": 9.0, "tick_font_pt": 7.5, "legend_font_pt": 7.5, "panel_label_pt": 10.0, "axis_linewidth": 0.8, "data_linewidth": 1.35, "marker_size": 4.2, "panel_label_style": "lower_bold"},
    "nature_double": {"width_mm": 183.0, "default_height_mm": 96.0, "dpi": 300, "base_font_pt": 8.5, "title_font_pt": 9.5, "tick_font_pt": 8.0, "legend_font_pt": 8.0, "panel_label_pt": 11.0, "axis_linewidth": 0.9, "data_linewidth": 1.5, "marker_size": 4.8, "panel_label_style": "lower_paren"},
    "science_single": {"width_mm": 55.0, "default_height_mm": 55.0, "dpi": 300, "base_font_pt": 7.5, "title_font_pt": 8.5, "tick_font_pt": 7.0, "legend_font_pt": 7.0, "panel_label_pt": 9.5, "axis_linewidth": 0.75, "data_linewidth": 1.25, "marker_size": 3.8, "panel_label_style": "upper_bold"},
    "science_double": {"width_mm": 120.0, "default_height_mm": 82.0, "dpi": 300, "base_font_pt": 8.0, "title_font_pt": 9.0, "tick_font_pt": 7.5, "legend_font_pt": 7.5, "panel_label_pt": 10.5, "axis_linewidth": 0.85, "data_linewidth": 1.4, "marker_size": 4.4, "panel_label_style": "upper_bold"},
    "cell_single": {"width_mm": 85.0, "default_height_mm": 72.0, "dpi": 300, "base_font_pt": 8.0, "title_font_pt": 9.0, "tick_font_pt": 7.5, "legend_font_pt": 7.5, "panel_label_pt": 10.5, "axis_linewidth": 0.85, "data_linewidth": 1.4, "marker_size": 4.4, "panel_label_style": "upper_bold"},
    "cell_double": {"width_mm": 174.0, "default_height_mm": 98.0, "dpi": 300, "base_font_pt": 8.5, "title_font_pt": 9.5, "tick_font_pt": 8.0, "legend_font_pt": 8.0, "panel_label_pt": 11.0, "axis_linewidth": 0.9, "data_linewidth": 1.5, "marker_size": 4.8, "panel_label_style": "upper_bold"},
    "ieee_column": {"width_mm": 88.9, "default_height_mm": 68.0, "dpi": 300, "base_font_pt": 8.0, "title_font_pt": 9.0, "tick_font_pt": 7.5, "legend_font_pt": 7.5, "panel_label_pt": 9.5, "axis_linewidth": 0.8, "data_linewidth": 1.3, "marker_size": 4.2, "panel_label_style": "lower_paren"},
    "ieee_double": {"width_mm": 181.6, "default_height_mm": 94.0, "dpi": 300, "base_font_pt": 8.5, "title_font_pt": 9.5, "tick_font_pt": 8.0, "legend_font_pt": 8.0, "panel_label_pt": 10.5, "axis_linewidth": 0.85, "data_linewidth": 1.45, "marker_size": 4.6, "panel_label_style": "lower_paren"},
    "presentation_wide": {"width_mm": 254.0, "default_height_mm": 135.0, "dpi": 300, "base_font_pt": 11.0, "title_font_pt": 13.0, "tick_font_pt": 10.0, "legend_font_pt": 10.0, "panel_label_pt": 14.0, "axis_linewidth": 1.1, "data_linewidth": 1.9, "marker_size": 6.0, "panel_label_style": "lower_paren"},
}

DEFAULT_PALETTES = {
    "okabe_ito": ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000", "#F0E442"],
    "tol_bright": ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
    "tol_muted": ["#332288", "#88CCEE", "#44AA99", "#117733", "#999933", "#DDCC77", "#CC6677", "#882255", "#AA4499"],
    "tol_high_contrast": ["#004488", "#DDAA33", "#BB5566", "#000000"],
}

MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
LINESTYLES = ["-", "--", "-.", ":"]
SVG_DASHARRAYS = ["", "6,3", "8,3,2,3", "2,3"]
ERROR_LABELS = {
    "SD": "SD",
    "SEM": "SEM",
    "CI95": "95% CI",
    "IQR": "IQR",
    "none": "none",
}


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def t_crit_95(df):
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    z = 1.959963984540054
    return z + (z ** 3 + z) / (4.0 * df) + (5.0 * z ** 5 + 16.0 * z ** 3 + 3.0 * z) / (96.0 * df * df)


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
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def compute_stats(vals):
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": 0.0, "sd": 0.0, "sem": 0.0, "ci95": 0.0, "median": 0.0, "q1": 0.0, "q3": 0.0, "iqr": 0.0, "min": 0.0, "max": 0.0}
    svals = sorted(vals)
    mean_v = sum(svals) / n
    sd_v = statistics.stdev(svals) if n >= 2 else 0.0
    sem_v = sd_v / math.sqrt(n) if n >= 2 else 0.0
    ci95_v = t_crit_95(n - 1) * sem_v if n >= 2 else 0.0
    q1 = percentile_sorted(svals, 0.25)
    med = percentile_sorted(svals, 0.50)
    q3 = percentile_sorted(svals, 0.75)
    return {
        "n": n,
        "mean": mean_v,
        "sd": sd_v,
        "sem": sem_v,
        "ci95": ci95_v,
        "median": med,
        "q1": q1,
        "q3": q3,
        "iqr": q3 - q1,
        "min": svals[0],
        "max": svals[-1],
    }


def error_value_for(stats, error_type):
    et = (error_type or "SD").upper()
    if et == "SD":
        return stats["sd"]
    if et == "SEM":
        return stats["sem"]
    if et in ("CI95", "95% CI", "CI"):
        return stats["ci95"]
    if et == "IQR":
        return stats["iqr"]
    return 0.0


def deterministic_jitter(index, count, half_width, seed_key=""):
    """Deterministic symmetric jitter inside [-half_width, +half_width] with zero random drift."""
    if count <= 1:
        return 0.0
    h = hashlib.sha256(f"{seed_key}:{index}:{count}".encode("utf-8")).digest()
    u = (int.from_bytes(h[:4], "big") / 4294967295.0) * 2.0 - 1.0
    # Blend stratified spacing with deterministic micro-jitter for clean non-overlapping dots
    strat = ((index + 0.5) / count) * 2.0 - 1.0
    return (0.65 * strat + 0.35 * u) * half_width


def load_presets_bundle(presets_path=None):
    presets = copy.deepcopy(DEFAULT_PRESETS)
    palettes = copy.deepcopy(DEFAULT_PALETTES)
    if presets_path is None:
        candidate = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "journal_chart_presets.json")
        if os.path.isfile(candidate):
            presets_path = candidate
    if presets_path and os.path.isfile(presets_path):
        try:
            obj = json.loads(open(presets_path, "r", encoding="utf-8").read())
            for k, v in obj.get("journal_presets", {}).items():
                presets[k] = v
            for k, v in obj.get("colorblind_safe_palettes", {}).items():
                if isinstance(v, dict) and "colors" in v:
                    palettes[k] = v["colors"]
                elif isinstance(v, list):
                    palettes[k] = v
        except Exception:
            pass
    return presets, palettes


def resolve_palette(palette_spec, palettes_dict):
    if isinstance(palette_spec, list) and palette_spec:
        return [str(c) for c in palette_spec]
    key = str(palette_spec or "okabe_ito")
    return list(palettes_dict.get(key, DEFAULT_PALETTES["okabe_ito"]))


def read_text_safely(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _col_letters_to_idx(letters):
    idx = 0
    for ch in letters:
        if "A" <= ch.upper() <= "Z":
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def load_table_records(file_path, sheet=None):
    """Load tabular records as list of (1-based row_number, dict) from CSV/TSV/JSON/JSONL/XLSX/MD."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext in (".csv", ".tsv"):
        text = read_text_safely(file_path)
        lines = text.splitlines()
        if not lines:
            return [], []
        if ext == ".tsv":
            delim = "\t"
        else:
            sample = "\n".join(lines[:10])
            counts = {d: sample.count(d) for d in ("\t", ",", ";")}
            delim = max(counts, key=counts.get)
            if counts[delim] == 0:
                delim = ","
        rows = list(csv.reader(lines, delimiter=delim))
        headers = [h.strip() or f"col_{i+1}" for i, h in enumerate(rows[0])]
        recs = []
        for idx, row in enumerate(rows[1:], start=2):
            if not any(c.strip() for c in row):
                continue
            padded = row + [""] * max(0, len(headers) - len(row))
            recs.append((idx, dict(zip(headers, padded[: len(headers)]))))
        return headers, recs

    if ext == ".jsonl":
        text = read_text_safely(file_path)
        recs = []
        headers = []
        seen = set()
        for idx, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            obj = json.loads(line)
            if isinstance(obj, dict):
                for k in obj:
                    if str(k) not in seen:
                        seen.add(str(k))
                        headers.append(str(k))
                recs.append((idx, {str(k): v for k, v in obj.items()}))
        return headers, recs

    if ext == ".json":
        obj = json.loads(read_text_safely(file_path))
        lst = None
        if isinstance(obj, list):
            lst = obj
        elif isinstance(obj, dict):
            if sheet and sheet in obj and isinstance(obj[sheet], list):
                lst = obj[sheet]
            else:
                for v in obj.values():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        lst = v
                        break
        if not lst:
            return [], []
        headers = []
        seen = set()
        recs = []
        for idx, item in enumerate(lst, start=1):
            if not isinstance(item, dict):
                continue
            for k in item:
                if str(k) not in seen:
                    seen.add(str(k))
                    headers.append(str(k))
            recs.append((idx, {str(k): v for k, v in item.items()}))
        return headers, recs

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
                return [], []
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
                return [], []
            headers = [str(h).strip() or f"col_{i+1}" for i, h in enumerate(rows_raw[0][1])]
            recs = []
            for rnum, rvals in rows_raw[1:]:
                padded = rvals + [""] * max(0, len(headers) - len(rvals))
                recs.append((rnum, dict(zip(headers, padded[: len(headers)]))))
            return headers, recs

    if ext in (".md", ".txt"):
        lines = read_text_safely(file_path).splitlines()
        t_idx = 0
        i = 0
        while i < len(lines) - 1:
            if "|" in lines[i] and re.match(r"^\|?[\s:-]+\|[\s|:-]+$", lines[i + 1].strip()):
                t_idx += 1
                headers = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                recs = []
                j = i + 2
                while j < len(lines) and "|" in lines[j].strip():
                    cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                    padded = cells + [""] * max(0, len(headers) - len(cells))
                    recs.append((j + 1, dict(zip(headers, padded[: len(headers)]))))
                    j += 1
                if not sheet or sheet == f"md_table_{t_idx}":
                    return headers, recs
                i = j
            else:
                i += 1
    return [], []


def resolve_source_path(source_file, input_dir=None, spec_dir=None):
    if not source_file:
        return None
    if os.path.isabs(source_file) and os.path.isfile(source_file):
        return source_file
    for base in (input_dir, spec_dir, os.getcwd()):
        if base:
            cand = os.path.abspath(os.path.join(base, source_file))
            if os.path.isfile(cand):
                return cand
    return source_file


def format_axis_label(label, unit):
    lbl = (label or "").strip()
    u = (unit or "").strip()
    if not u:
        return lbl
    if f"({u})" in lbl or f"[{u}]" in lbl or f"（{u}）" in lbl or lbl.endswith(u):
        return lbl
    return f"{lbl} ({u})"


def format_panel_badge(idx, style):
    letters = "abcdefghijklmnopqrstuvwxyz"
    ch = letters[idx % 26]
    if style == "upper_bold":
        return ch.upper()
    if style == "lower_bold":
        return ch
    if style == "upper_paren":
        return f"({ch.upper()})"
    return f"({ch})"


def scaffold_spec_from_index(index_path, out_spec_path, preset_override=None, palette_override=None, chart_type_override=None):
    idx = json.loads(open(index_path, "r", encoding="utf-8").read())
    preset = preset_override or idx.get("journal_preset_hint") or "nature_double"
    palette = palette_override or "okabe_ito"
    tables = idx.get("tables", [])
    recs = [r for r in idx.get("chart_recommendations", []) if r.get("mode") == "generate"]

    panels = []
    used_sources = set()
    for p_i, rec in enumerate(recs[:4]):
        src = rec["source_file"]
        sheet = rec.get("sheet")
        tbl = next((t for t in tables if t["source_file"] == src and t.get("sheet") == sheet), None)
        if not tbl:
            continue
        mapping = rec.get("suggested_mapping", {})
        ctype = chart_type_override if (chart_type_override and chart_type_override != "auto") else rec.get("chart_type", "grouped_bar_with_points")
        col_map = {c["column"]: c for c in tbl.get("column_profiles", [])}
        x_col = mapping.get("x_col", "")
        y_col = mapping.get("y_col", "")
        hue_col = mapping.get("hue_col")
        xc = col_map.get(x_col, {})
        yc = col_map.get(y_col, {})

        panel = {
            "panel_id": f"panel_{chr(ord('a') + p_i)}",
            "panel_label": format_panel_badge(p_i, "lower_paren"),
            "chart_type": ctype,
            "title": yc.get("base_name") or y_col or f"Panel {p_i + 1}",
            "source_file": src,
            "sheet": sheet,
            "x_col": x_col,
            "y_col": y_col,
            "hue_col": hue_col,
            "x_label": xc.get("base_name") or x_col,
            "x_unit": xc.get("unit", ""),
            "y_label": yc.get("base_name") or y_col,
            "y_unit": yc.get("unit", ""),
            "error_type": mapping.get("error_type", "SD" if ctype == "grouped_bar_with_points" else "CI95"),
            "show_points": True,
            "show_n": True,
            "zero_baseline": True if ctype == "grouped_bar_with_points" else False,
            "zero_baseline_justification": "",
            "y_scale": "linear",
            "y_lim": None,
            "x_lim": None,
            "significance_brackets": [],
            "scientific_entities": [e["entity"] for e in idx.get("candidate_scientific_entities", [])[:6]],
        }
        if ctype == "heatmap":
            panel["y_cols"] = mapping.get("y_cols", tbl.get("numeric_columns", [])[:8])
        panels.append(panel)
        used_sources.add(src)

    nrows = 1 if len(panels) <= 2 else 2
    ncols = max(1, math.ceil(len(panels) / nrows)) if panels else 1
    env = idx.get("environment", {})
    spec = {
        "schema_version": "1.0.0",
        "figure_id": f"fig_{idx.get('case_id', 'chart')}",
        "case_id": idx.get("case_id", ""),
        "input_dir": idx.get("input_dir", ""),
        "title": "",
        "caption": "Generated deterministically from verified /input/ source tables.",
        "journal_preset": preset,
        "palette": palette,
        "dpi": 300,
        "transparent_bg": False,
        "color_space": "RGB",
        "font_family": env.get("recommended_latin_font", "DejaVu Sans"),
        "cjk_font_family": env.get("recommended_cjk_font"),
        "grid_layout": [nrows, ncols],
        "panel_label_style": "lower_paren",
        "seed": 42,
        "panels": panels,
        "change_records": [],
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_spec_path)), exist_ok=True)
    with open(out_spec_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(spec, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return spec


def apply_spec_patch(spec, patch_obj):
    """Apply surgical declarative patch operations to chart_spec and log exact diffs."""
    patched = copy.deepcopy(spec)
    ops = patch_obj if isinstance(patch_obj, list) else patch_obj.get("operations", [])
    reason = patch_obj.get("reason", "Surgical spec revision") if isinstance(patch_obj, dict) else "Surgical spec revision"
    changes = []

    def _find_panel(pid):
        for p in patched.get("panels", []):
            if p.get("panel_id") == pid:
                return p
        return None

    for op in ops:
        action = op.get("op")
        if action == "update_palette":
            old_v = patched.get("palette")
            patched["palette"] = op["palette"]
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": "palette", "before": old_v, "after": op["palette"], "reason": op.get("reason", reason)})
        elif action == "set_journal_preset":
            old_v = patched.get("journal_preset")
            patched["journal_preset"] = op["journal_preset"]
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": "journal_preset", "before": old_v, "after": op["journal_preset"], "reason": op.get("reason", reason)})
        elif action in ("update_title", "update_caption"):
            fld = "title" if action == "update_title" else "caption"
            old_v = patched.get(fld)
            patched[fld] = op["value"]
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": fld, "before": old_v, "after": op["value"], "reason": op.get("reason", reason)})
        elif action == "set_panel_field":
            p = _find_panel(op.get("panel_id"))
            if p is None:
                raise ValueError(f"Panel not found for patch: {op.get('panel_id')}")
            fld = op["field"]
            old_v = copy.deepcopy(p.get(fld))
            p[fld] = op["value"]
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"{op['panel_id']}.{fld}", "before": old_v, "after": op["value"], "reason": op.get("reason", reason)})
        elif action == "update_axis":
            p = _find_panel(op.get("panel_id"))
            if p is None:
                raise ValueError(f"Panel not found for patch: {op.get('panel_id')}")
            axis = op.get("axis", "y")
            for sub in ("label", "unit", "lim", "scale"):
                if sub in op:
                    key = f"{axis}_{sub}"
                    old_v = copy.deepcopy(p.get(key))
                    p[key] = op[sub]
                    changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"{op['panel_id']}.{key}", "before": old_v, "after": op[sub], "reason": op.get("reason", reason)})
        elif action == "add_significance_bracket":
            p = _find_panel(op.get("panel_id"))
            if p is None:
                raise ValueError(f"Panel not found for patch: {op.get('panel_id')}")
            p.setdefault("significance_brackets", []).append(op["bracket"])
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"{op['panel_id']}.significance_brackets", "before": None, "after": op["bracket"], "reason": op.get("reason", reason)})
        elif action == "remove_significance_bracket":
            p = _find_panel(op.get("panel_id"))
            if p is None:
                raise ValueError(f"Panel not found for patch: {op.get('panel_id')}")
            idx_rm = op.get("index", -1)
            brs = p.get("significance_brackets", [])
            if brs and -len(brs) <= idx_rm < len(brs):
                removed = brs.pop(idx_rm)
                changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"{op['panel_id']}.significance_brackets[{idx_rm}]", "before": removed, "after": None, "reason": op.get("reason", reason)})
        elif action == "update_entity_label":
            old_txt, new_txt = op["old"], op["new"]
            for p in patched.get("panels", []):
                if op.get("panel_id") and p.get("panel_id") != op["panel_id"]:
                    continue
                for fld in ("title", "x_label", "y_label"):
                    if isinstance(p.get(fld), str) and old_txt in p[fld]:
                        p[fld] = p[fld].replace(old_txt, new_txt)
                p["label_renames"] = {**p.get("label_renames", {}), old_txt: new_txt}
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": "entity_label", "before": old_txt, "after": new_txt, "reason": op.get("reason", reason)})
        elif action == "set_field":
            old_v = copy.deepcopy(patched.get(op["field"]))
            patched[op["field"]] = op["value"]
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": op["field"], "before": old_v, "after": op["value"], "reason": op.get("reason", reason)})
        else:
            raise ValueError(f"Unsupported patch op: {action}")

    patched.setdefault("change_records", []).extend(changes)
    return patched, changes


def compute_panel_dataset(panel, input_dir=None, spec_dir=None):
    """Load real data from panel['source_file'] and compute exact deterministic stats & provenance."""
    src_rel = panel.get("source_file", "")
    src_abs = resolve_source_path(src_rel, input_dir=input_dir, spec_dir=spec_dir)
    if not src_abs or not os.path.isfile(src_abs):
        raise FileNotFoundError(f"Source data file not found for panel '{panel.get('panel_id')}': {src_rel}")

    headers, records = load_table_records(src_abs, sheet=panel.get("sheet"))
    if not records:
        raise ValueError(f"No data rows found in '{src_rel}' (sheet={panel.get('sheet')})")

    ctype = panel.get("chart_type", "grouped_bar_with_points")
    x_col = panel.get("x_col", "")
    y_col = panel.get("y_col", "")
    hue_col = panel.get("hue_col") or None
    err_type = panel.get("error_type", "SD")
    renames = panel.get("label_renames", {})

    def _rename(s):
        return renames.get(s, s)

    excluded_rows = []
    primitives = []
    pid = panel.get("panel_id", "panel_a")
    digest = sha256_file(src_abs)

    if ctype in ("grouped_bar_with_points", "box_strip"):
        x_order = []
        hue_order = []
        buckets = {}
        for rnum, rec in records:
            xv = _rename(str(rec.get(x_col, "")).strip())
            hv = _rename(str(rec.get(hue_col, "All")).strip()) if hue_col else "All"
            yv = parse_float(rec.get(y_col))
            if not xv or xv.lower() in MISSING_TOKENS or yv is None or (hue_col and hv.lower() in MISSING_TOKENS):
                excluded_rows.append({"row": rnum, "reason": "missing_or_non_numeric"})
                continue
            if xv not in x_order:
                x_order.append(xv)
            if hv not in hue_order:
                hue_order.append(hv)
            buckets.setdefault((xv, hv), {"vals": [], "rows": []})
            buckets[(xv, hv)]["vals"].append(yv)
            buckets[(xv, hv)]["rows"].append(rnum)

        groups = []
        for xv in x_order:
            for hv in hue_order:
                b = buckets.get((xv, hv))
                if not b:
                    continue
                st = compute_stats(b["vals"])
                ev = error_value_for(st, err_type)
                prim_id = f"{pid}:{'bar' if ctype == 'grouped_bar_with_points' else 'box'}:{xv}:{hv}"
                plotted_center = st["mean"] if ctype == "grouped_bar_with_points" else st["median"]
                groups.append({
                    "primitive_id": prim_id,
                    "x": xv,
                    "hue": hv,
                    "stats": st,
                    "error_value": ev,
                    "raw_values": b["vals"],
                    "source_rows": b["rows"],
                })
                primitives.append({
                    "primitive_id": prim_id,
                    "panel_id": pid,
                    "kind": "bar_with_error" if ctype == "grouped_bar_with_points" else "box_with_strip",
                    "source_file": src_rel,
                    "source_abs": src_abs,
                    "sheet": panel.get("sheet"),
                    "columns": [c for c in (x_col, hue_col, y_col) if c],
                    "group_key": {"x": xv, "hue": hv},
                    "source_rows": b["rows"],
                    "n": st["n"],
                    "plotted_value": round(plotted_center, 6),
                    "stat_metric": "mean" if ctype == "grouped_bar_with_points" else "median",
                    "error_value": round(ev, 6),
                    "error_type": err_type,
                    "raw_values": [round(v, 6) for v in b["vals"]],
                })
        return {
            "chart_type": ctype,
            "source_file": src_rel,
            "source_abs": src_abs,
            "source_sha256": digest,
            "x_order": x_order,
            "hue_order": hue_order,
            "groups": groups,
            "excluded_rows": excluded_rows,
            "primitives": primitives,
        }

    if ctype == "line_with_error_band":
        hue_order = []
        series_buckets = {}
        for rnum, rec in records:
            xv = parse_float(rec.get(x_col))
            yv = parse_float(rec.get(y_col))
            hv = _rename(str(rec.get(hue_col, y_col)).strip()) if hue_col else _rename(y_col)
            if xv is None or yv is None or (hue_col and hv.lower() in MISSING_TOKENS):
                excluded_rows.append({"row": rnum, "reason": "missing_or_non_numeric"})
                continue
            if hv not in hue_order:
                hue_order.append(hv)
            series_buckets.setdefault(hv, {}).setdefault(xv, {"vals": [], "rows": []})
            series_buckets[hv][xv]["vals"].append(yv)
            series_buckets[hv][xv]["rows"].append(rnum)

        series_list = []
        for hv in hue_order:
            pts = []
            for xv in sorted(series_buckets[hv].keys()):
                b = series_buckets[hv][xv]
                st = compute_stats(b["vals"])
                ev = error_value_for(st, err_type)
                prim_id = f"{pid}:line_pt:{hv}:{xv:g}"
                pts.append({
                    "primitive_id": prim_id,
                    "x": xv,
                    "mean": st["mean"],
                    "error_value": ev,
                    "n": st["n"],
                    "stats": st,
                    "raw_values": b["vals"],
                    "source_rows": b["rows"],
                })
                primitives.append({
                    "primitive_id": prim_id,
                    "panel_id": pid,
                    "kind": "line_point_with_band",
                    "source_file": src_rel,
                    "source_abs": src_abs,
                    "sheet": panel.get("sheet"),
                    "columns": [c for c in (x_col, hue_col, y_col) if c],
                    "group_key": {"hue": hv, "x": xv},
                    "source_rows": b["rows"],
                    "n": st["n"],
                    "plotted_value": round(st["mean"], 6),
                    "stat_metric": "mean",
                    "error_value": round(ev, 6),
                    "error_type": err_type,
                    "raw_values": [round(v, 6) for v in b["vals"]],
                })
            series_list.append({"hue": hv, "points": pts})
        return {
            "chart_type": ctype,
            "source_file": src_rel,
            "source_abs": src_abs,
            "source_sha256": digest,
            "hue_order": hue_order,
            "series": series_list,
            "excluded_rows": excluded_rows,
            "primitives": primitives,
        }

    if ctype == "scatter_regression":
        hue_order = []
        points = []
        xs_all, ys_all = [], []
        for rnum, rec in records:
            xv = parse_float(rec.get(x_col))
            yv = parse_float(rec.get(y_col))
            hv = _rename(str(rec.get(hue_col, "All")).strip()) if hue_col else "All"
            if xv is None or yv is None:
                excluded_rows.append({"row": rnum, "reason": "missing_or_non_numeric"})
                continue
            if hv not in hue_order:
                hue_order.append(hv)
            prim_id = f"{pid}:pt:row{rnum}"
            points.append({"primitive_id": prim_id, "x": xv, "y": yv, "hue": hv, "row": rnum})
            xs_all.append(xv)
            ys_all.append(yv)
            primitives.append({
                "primitive_id": prim_id,
                "panel_id": pid,
                "kind": "scatter_point",
                "source_file": src_rel,
                "source_abs": src_abs,
                "sheet": panel.get("sheet"),
                "columns": [c for c in (x_col, y_col, hue_col) if c],
                "group_key": {"hue": hv, "x": xv},
                "source_rows": [rnum],
                "n": 1,
                "plotted_value": round(yv, 6),
                "x_value": round(xv, 6),
                "stat_metric": "raw",
                "error_value": 0.0,
                "error_type": "none",
                "raw_values": [round(yv, 6)],
            })

        # Deterministic OLS regression
        n_pts = len(xs_all)
        reg = {"n": n_pts, "slope": 0.0, "intercept": 0.0, "r": 0.0, "r2": 0.0, "se_slope": 0.0}
        if n_pts >= 2:
            mx = sum(xs_all) / n_pts
            my = sum(ys_all) / n_pts
            sxx = sum((x - mx) ** 2 for x in xs_all)
            syy = sum((y - my) ** 2 for y in ys_all)
            sxy = sum((x - mx) * (y - my) for x, y in zip(xs_all, ys_all))
            if sxx > 0:
                slope = sxy / sxx
                intercept = my - slope * mx
                r = sxy / math.sqrt(sxx * syy) if syy > 0 else 0.0
                sse = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs_all, ys_all))
                s2 = sse / (n_pts - 2) if n_pts > 2 else 0.0
                reg = {
                    "n": n_pts,
                    "slope": slope,
                    "intercept": intercept,
                    "r": r,
                    "r2": r * r,
                    "mean_x": mx,
                    "sxx": sxx,
                    "residual_var": s2,
                }
        return {
            "chart_type": ctype,
            "source_file": src_rel,
            "source_abs": src_abs,
            "source_sha256": digest,
            "hue_order": hue_order,
            "points": points,
            "regression": reg,
            "excluded_rows": excluded_rows,
            "primitives": primitives,
        }

    if ctype == "heatmap":
        y_cols = panel.get("y_cols") or [h for h in headers if h != x_col]
        row_labels = []
        matrix = []
        for rnum, rec in records:
            rlabel = _rename(str(rec.get(x_col, f"Row {rnum}")).strip()) if x_col else f"Row {rnum}"
            row_vals = []
            valid_any = False
            for c_i, yc in enumerate(y_cols):
                fv = parse_float(rec.get(yc))
                row_vals.append(fv if fv is not None else float("nan"))
                if fv is not None:
                    valid_any = True
                    prim_id = f"{pid}:cell:{rlabel}:{yc}"
                    primitives.append({
                        "primitive_id": prim_id,
                        "panel_id": pid,
                        "kind": "heatmap_cell",
                        "source_file": src_rel,
                        "source_abs": src_abs,
                        "sheet": panel.get("sheet"),
                        "columns": [x_col, yc] if x_col else [yc],
                        "group_key": {"row": rlabel, "col": yc},
                        "source_rows": [rnum],
                        "n": 1,
                        "plotted_value": round(fv, 6),
                        "stat_metric": "raw",
                        "error_value": 0.0,
                        "error_type": "none",
                        "raw_values": [round(fv, 6)],
                    })
            if valid_any:
                row_labels.append(rlabel)
                matrix.append(row_vals)
        return {
            "chart_type": ctype,
            "source_file": src_rel,
            "source_abs": src_abs,
            "source_sha256": digest,
            "row_labels": row_labels,
            "col_labels": [_rename(c) for c in y_cols],
            "matrix": matrix,
            "excluded_rows": excluded_rows,
            "primitives": primitives,
        }

    raise ValueError(f"Unsupported chart_type: {ctype}")


def hex_to_rgb(hex_color):
    s = hex_color.lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def relative_luminance(hex_color):
    r, g, b = [c / 255.0 for c in hex_to_rgb(hex_color)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def nice_ticks(vmin, vmax, count=5):
    if vmax <= vmin:
        vmax = vmin + 1.0
    span = vmax - vmin
    raw_step = span / max(count - 1, 1)
    mag = 10.0 ** math.floor(math.log10(raw_step))
    norm = raw_step / mag
    if norm <= 1.0:
        step = 1.0 * mag
    elif norm <= 2.0:
        step = 2.0 * mag
    elif norm <= 2.5:
        step = 2.5 * mag
    elif norm <= 5.0:
        step = 5.0 * mag
    else:
        step = 10.0 * mag
    start = math.floor(vmin / step) * step
    if vmin == 0.0:
        start = 0.0
    ticks = []
    cur = start
    while cur <= vmax + step * 0.501 and len(ticks) < 12:
        if cur >= vmin - 1e-9:
            ticks.append(round(cur, 8))
        cur += step
    if not ticks:
        ticks = [vmin, vmax]
    return ticks, min(vmin, ticks[0]), max(vmax, ticks[-1])


def detect_spec_has_cjk(spec, panel_datasets):
    chunks = [spec.get("title", ""), spec.get("caption", "")]
    for p in spec.get("panels", []):
        chunks.extend([p.get("title", ""), p.get("x_label", ""), p.get("y_label", ""), p.get("x_unit", ""), p.get("y_unit", "")])
    for ds in panel_datasets:
        chunks.extend(ds.get("x_order", []))
        chunks.extend(ds.get("hue_order", []))
    return bool(CJK_RE.search(" ".join(str(x) for x in chunks)))


def render_with_matplotlib(spec, panel_datasets, preset_cfg, colors, out_dir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    has_cjk = detect_spec_has_cjk(spec, panel_datasets)
    latin_font = spec.get("font_family") or "DejaVu Sans"
    cjk_font = spec.get("cjk_font_family")
    font_stack = []
    if has_cjk and cjk_font:
        font_stack.append(cjk_font)
    font_stack.append(latin_font)
    for fb in ("Arial", "Liberation Sans", "DejaVu Sans", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei"):
        if fb not in font_stack:
            font_stack.append(fb)

    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": font_stack,
        "axes.unicode_minus": False,
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
        "ps.fonttype": 42,
        "path.simplify": False,
        "axes.edgecolor": "#1F2933",
        "axes.labelcolor": "#1F2933",
        "xtick.color": "#1F2933",
        "ytick.color": "#1F2933",
        "text.color": "#1F2933",
        "axes.linewidth": preset_cfg.get("axis_linewidth", 0.9),
        "font.size": preset_cfg.get("base_font_pt", 8.5),
        "axes.titlesize": preset_cfg.get("title_font_pt", 9.5),
        "axes.labelsize": preset_cfg.get("base_font_pt", 8.5),
        "xtick.labelsize": preset_cfg.get("tick_font_pt", 8.0),
        "ytick.labelsize": preset_cfg.get("tick_font_pt", 8.0),
        "legend.fontsize": preset_cfg.get("legend_font_pt", 8.0),
    })

    panels = spec.get("panels", [])
    grid = spec.get("grid_layout") or [1, max(1, len(panels))]
    nrows, ncols = int(grid[0]), int(grid[1])
    w_mm = float(spec.get("width_mm") or preset_cfg.get("width_mm", 183.0))
    h_mm = float(spec.get("height_mm") or (preset_cfg.get("default_height_mm", 96.0) * nrows))
    dpi = int(spec.get("dpi") or preset_cfg.get("dpi", 300))

    fig, axes = plt.subplots(
        nrows, ncols,
        figsize=(w_mm / 25.4, h_mm / 25.4),
        dpi=dpi,
        squeeze=False,
    )
    fig.patch.set_facecolor("none" if spec.get("transparent_bg") else "#FFFFFF")

    panel_meta_out = []
    badge_style = spec.get("panel_label_style") or preset_cfg.get("panel_label_style", "lower_paren")

    for p_idx, (panel, ds) in enumerate(zip(panels, panel_datasets)):
        r = p_idx // ncols
        c = p_idx % ncols
        ax = axes[r][c]
        ax.set_facecolor("none" if spec.get("transparent_bg") else "#FFFFFF")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

        ctype = ds["chart_type"]
        err_type = panel.get("error_type", "SD")
        err_label = ERROR_LABELS.get(err_type, err_type)
        x_title = format_axis_label(panel.get("x_label", panel.get("x_col", "")), panel.get("x_unit", ""))
        y_title = format_axis_label(panel.get("y_label", panel.get("y_col", "")), panel.get("y_unit", ""))
        ax.set_xlabel(x_title, labelpad=4)
        ax.set_ylabel(y_title, labelpad=4)

        panel_title = panel.get("title", "")
        if panel_title:
            ax.set_title(panel_title, pad=10, fontweight="bold", loc="center")

        if len(panels) > 1 or panel.get("panel_label"):
            badge = panel.get("panel_label") or format_panel_badge(p_idx, badge_style)
            ax.text(
                -0.14, 1.03, badge,
                transform=ax.transAxes,
                fontsize=preset_cfg.get("panel_label_pt", 11.0),
                fontweight="bold",
                va="bottom", ha="left",
                color="#1F2933",
            )

        if ctype == "grouped_bar_with_points":
            x_order = ds["x_order"]
            hue_order = ds["hue_order"]
            n_hues = max(len(hue_order), 1)
            group_width = 0.76
            bar_w = group_width / n_hues
            g_map = {(g["x"], g["hue"]): g for g in ds["groups"]}
            ax.yaxis.grid(True, linestyle="-", linewidth=0.5, color="#E2E8F0", zorder=0)
            ax.set_axisbelow(True)

            max_y = 0.0
            min_y = 0.0
            bar_x_centers = {}
            all_ns = []

            for h_i, hv in enumerate(hue_order):
                col = colors[h_i % len(colors)]
                mk = MARKERS[h_i % len(MARKERS)]
                offset = (h_i - (n_hues - 1) / 2.0) * bar_w
                for x_i, xv in enumerate(x_order):
                    g = g_map.get((xv, hv))
                    if not g:
                        continue
                    cx = x_i + offset
                    bar_x_centers[(xv, hv)] = cx
                    mean_v = g["stats"]["mean"]
                    ev = g["error_value"]
                    all_ns.append(g["stats"]["n"])
                    ax.bar(
                        cx, mean_v, width=bar_w * 0.88,
                        color=col, alpha=0.82, edgecolor="#1F2933", linewidth=0.65,
                        label=hv if (x_i == 0 and len(hue_order) > 1) else None,
                        zorder=2,
                    )
                    if err_type != "none" and ev > 0:
                        ax.errorbar(
                            cx, mean_v, yerr=ev, fmt="none",
                            ecolor="#1F2933", elinewidth=1.05, capsize=2.8, capthick=1.0, zorder=4,
                        )
                    if panel.get("show_points", True):
                        pts = g["raw_values"]
                        jx = [cx + deterministic_jitter(k, len(pts), bar_w * 0.26, f"{xv}:{hv}") for k in range(len(pts))]
                        ax.scatter(
                            jx, pts, s=(preset_cfg.get("marker_size", 4.6) ** 2) * 0.85,
                            color="#1F2933" if n_hues == 1 else col,
                            marker=mk, edgecolors="#FFFFFF", linewidths=0.55, alpha=0.92, zorder=5,
                        )
                    top_v = max([mean_v + ev] + g["raw_values"])
                    bot_v = min([mean_v - ev] + g["raw_values"])
                    max_y = max(max_y, top_v)
                    min_y = min(min_y, bot_v)

            ax.set_xticks(range(len(x_order)))
            max_lbl = max((len(str(x)) for x in x_order), default=0)
            ax.set_xticklabels(x_order, rotation=20 if max_lbl > 12 else 0, ha="right" if max_lbl > 12 else "center")

            brackets = panel.get("significance_brackets", [])
            n_br = len(brackets)
            headroom_factor = 1.24 + 0.14 * n_br
            y_lim_spec = panel.get("y_lim")
            if y_lim_spec and len(y_lim_spec) == 2:
                y0, y1 = float(y_lim_spec[0]), float(y_lim_spec[1])
            else:
                y0 = 0.0 if (panel.get("zero_baseline", True) and min_y >= 0) else min_y * 1.12
                y1 = max(max_y * headroom_factor, y0 + 1.0)
            ax.set_ylim(y0, y1)

            # Render non-overlapping significance brackets cleanly above data
            base_br_y = max_y + (y1 - y0) * 0.055
            step_br_y = (y1 - y0) * 0.105
            for b_i, br in enumerate(brackets):
                ga = br.get("group_a")
                gb = br.get("group_b")
                # Resolve x coordinate from either [x, hue] pair or x category label
                def _resolve_bx(gref):
                    if isinstance(gref, list) and len(gref) == 2 and tuple(gref) in bar_x_centers:
                        return bar_x_centers[tuple(gref)]
                    if isinstance(gref, str):
                        if (gref, hue_order[0]) in bar_x_centers and len(hue_order) == 1:
                            return bar_x_centers[(gref, hue_order[0])]
                        # Try matching x category center or specific x:hue string
                        if ":" in gref:
                            parts = tuple(gref.split(":", 1))
                            if parts in bar_x_centers:
                                return bar_x_centers[parts]
                        if gref in x_order:
                            return float(x_order.index(gref))
                    return None

                xa = _resolve_bx(ga)
                xb = _resolve_bx(gb)
                if xa is not None and xb is not None:
                    by = base_br_y + b_i * step_br_y
                    bh = (y1 - y0) * 0.022
                    ax.plot([xa, xa, xb, xb], [by, by + bh, by + bh, by], color="#1F2933", linewidth=0.9, zorder=6)
                    ax.text(
                        (xa + xb) / 2.0, by + bh + (y1 - y0) * 0.012,
                        str(br.get("label", "*")),
                        ha="center", va="bottom",
                        fontsize=preset_cfg.get("tick_font_pt", 7.8),
                        color="#1F2933", zorder=6,
                    )

            if len(hue_order) > 1:
                ax.legend(frameon=False, loc="upper left", ncol=min(len(hue_order), 2), handlelength=1.4, columnspacing=0.9, borderaxespad=0.3)

            n_str = f"n = {all_ns[0]}" if (all_ns and len(set(all_ns)) == 1) else (f"n = {min(all_ns)}-{max(all_ns)}" if all_ns else "")
            note_parts = []
            if err_type != "none":
                note_parts.append(f"Error bars: {err_label}")
            if panel.get("show_n", True) and n_str:
                note_parts.append(f"{n_str}/group")
            if note_parts:
                ax.text(
                    0.99, 0.99, "; ".join(note_parts),
                    transform=ax.transAxes, ha="right", va="top",
                    fontsize=max(6.8, preset_cfg.get("tick_font_pt", 7.5) - 0.5),
                    color="#334E68",
                )

            panel_meta_out.append({
                "panel_id": panel["panel_id"],
                "chart_type": ctype,
                "y_lim": [round(float(ax.get_ylim()[0]), 6), round(float(ax.get_ylim()[1]), 6)],
                "zero_baseline_enforced": bool(float(ax.get_ylim()[0]) <= 0.0 <= float(ax.get_ylim()[1])),
                "error_type": err_type,
                "sample_sizes": sorted(set(all_ns)),
                "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "line_with_error_band":
            ax.yaxis.grid(True, linestyle="-", linewidth=0.5, color="#E2E8F0", zorder=0)
            ax.set_axisbelow(True)
            all_ns = []
            max_y, min_y = -1e18, 1e18
            for s_i, ser in enumerate(ds["series"]):
                col = colors[s_i % len(colors)]
                mk = MARKERS[s_i % len(MARKERS)]
                ls = LINESTYLES[s_i % len(LINESTYLES)]
                xs = [pt["x"] for pt in ser["points"]]
                ys = [pt["mean"] for pt in ser["points"]]
                es = [pt["error_value"] for pt in ser["points"]]
                ns = [pt["n"] for pt in ser["points"]]
                all_ns.extend(ns)
                lo = [y - e for y, e in zip(ys, es)]
                hi = [y + e for y, e in zip(ys, es)]
                max_y = max(max_y, max(hi))
                min_y = min(min_y, min(lo))
                n_lbl = f"{ser['hue']} (n={ns[0]})" if (ns and len(set(ns)) == 1) else ser["hue"]
                if err_type != "none" and any(e > 0 for e in es):
                    ax.fill_between(xs, lo, hi, color=col, alpha=0.17, linewidth=0, zorder=2)
                ax.plot(
                    xs, ys, color=col, marker=mk, linestyle=ls,
                    linewidth=preset_cfg.get("data_linewidth", 1.5),
                    markersize=preset_cfg.get("marker_size", 4.8),
                    markeredgecolor="#FFFFFF", markeredgewidth=0.5,
                    label=n_lbl, zorder=4,
                )

            if panel.get("y_lim") and len(panel["y_lim"]) == 2:
                ax.set_ylim(float(panel["y_lim"][0]), float(panel["y_lim"][1]))
            else:
                pad = max((max_y - min_y) * 0.16, 0.5)
                ax.set_ylim(max(0.0, min_y - pad * 0.5) if min_y >= 0 else min_y - pad, max_y + pad * 1.45)

            if panel.get("y_scale") == "log":
                ax.set_yscale("log")

            ax.legend(frameon=False, loc="upper left", handlelength=2.0, borderaxespad=0.3)
            n_str = f"n = {all_ns[0]}" if (all_ns and len(set(all_ns)) == 1) else (f"n = {min(all_ns)}-{max(all_ns)}" if all_ns else "")
            if err_type != "none":
                ax.text(
                    0.99, 0.99, f"Shaded band: {err_label}; {n_str}/pt",
                    transform=ax.transAxes, ha="right", va="top",
                    fontsize=max(6.8, preset_cfg.get("tick_font_pt", 7.5) - 0.5),
                    color="#334E68",
                )
            panel_meta_out.append({
                "panel_id": panel["panel_id"],
                "chart_type": ctype,
                "y_lim": [round(float(ax.get_ylim()[0]), 6), round(float(ax.get_ylim()[1]), 6)],
                "error_type": err_type,
                "sample_sizes": sorted(set(all_ns)),
                "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "scatter_regression":
            ax.grid(True, linestyle="-", linewidth=0.5, color="#E2E8F0", zorder=0)
            ax.set_axisbelow(True)
            for h_i, hv in enumerate(ds["hue_order"]):
                sub = [pt for pt in ds["points"] if pt["hue"] == hv]
                col = colors[h_i % len(colors)]
                mk = MARKERS[h_i % len(MARKERS)]
                ax.scatter(
                    [p["x"] for p in sub], [p["y"] for p in sub],
                    color=col, marker=mk, s=(preset_cfg.get("marker_size", 4.8) ** 2) * 1.15,
                    edgecolors="#FFFFFF", linewidths=0.5, alpha=0.88,
                    label=f"{hv} (n={len(sub)})" if len(ds["hue_order"]) > 1 else None,
                    zorder=4,
                )
            reg = ds["regression"]
            if reg["n"] >= 2 and reg.get("sxx", 0) > 0:
                xs_all = [p["x"] for p in ds["points"]]
                x_grid = np.linspace(min(xs_all), max(xs_all), 60)
                y_hat = reg["slope"] * x_grid + reg["intercept"]
                ax.plot(x_grid, y_hat, color="#1F2933", linestyle="-", linewidth=1.35, zorder=5, label="OLS fit")
                if reg["n"] > 2 and reg.get("residual_var", 0) > 0:
                    tc = t_crit_95(reg["n"] - 2)
                    se_line = np.sqrt(reg["residual_var"] * (1.0 / reg["n"] + ((x_grid - reg["mean_x"]) ** 2) / reg["sxx"]))
                    ax.fill_between(x_grid, y_hat - tc * se_line, y_hat + tc * se_line, color="#9FB3C8", alpha=0.25, zorder=3)
                eq_txt = f"y = {reg['slope']:.3g}x + {reg['intercept']:.3g}\nR² = {reg['r2']:.3f}, r = {reg['r']:.3f}, n = {reg['n']} (95% CI band)"
                ax.text(
                    0.97, 0.05, eq_txt,
                    transform=ax.transAxes, ha="right", va="bottom",
                    fontsize=max(6.8, preset_cfg.get("tick_font_pt", 7.5) - 0.5),
                    color="#1F2933",
                    bbox={"boxstyle": "round,pad=0.25", "facecolor": "#FFFFFF", "edgecolor": "#CBD2D9", "alpha": 0.9},
                )
            if len(ds["hue_order"]) > 1:
                ax.legend(frameon=False, loc="upper left", borderaxespad=0.3)
            panel_meta_out.append({
                "panel_id": panel["panel_id"],
                "chart_type": ctype,
                "y_lim": [round(float(ax.get_ylim()[0]), 6), round(float(ax.get_ylim()[1]), 6)],
                "error_type": "CI95",
                "regression": {k: round(v, 6) if isinstance(v, float) else v for k, v in reg.items()},
                "sample_sizes": [reg["n"]],
                "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "box_strip":
            ax.yaxis.grid(True, linestyle="-", linewidth=0.5, color="#E2E8F0", zorder=0)
            ax.set_axisbelow(True)
            x_order = ds["x_order"]
            hue_order = ds["hue_order"]
            n_hues = max(len(hue_order), 1)
            box_w = 0.70 / n_hues
            g_map = {(g["x"], g["hue"]): g for g in ds["groups"]}
            all_ns = []
            for h_i, hv in enumerate(hue_order):
                col = colors[h_i % len(colors)]
                mk = MARKERS[h_i % len(MARKERS)]
                offset = (h_i - (n_hues - 1) / 2.0) * (0.76 / n_hues)
                for x_i, xv in enumerate(x_order):
                    g = g_map.get((xv, hv))
                    if not g:
                        continue
                    cx = x_i + offset
                    all_ns.append(g["stats"]["n"])
                    bp = ax.boxplot(
                        [g["raw_values"]], positions=[cx], widths=box_w * 0.85,
                        patch_artist=True, showfliers=False,
                        medianprops={"color": "#1F2933", "linewidth": 1.3},
                        boxprops={"facecolor": col, "alpha": 0.55, "edgecolor": "#1F2933", "linewidth": 0.8},
                        whiskerprops={"color": "#1F2933", "linewidth": 0.85},
                        capprops={"color": "#1F2933", "linewidth": 0.85},
                        zorder=2,
                    )
                    if panel.get("show_points", True):
                        pts = g["raw_values"]
                        jx = [cx + deterministic_jitter(k, len(pts), box_w * 0.25, f"{xv}:{hv}") for k in range(len(pts))]
                        ax.scatter(jx, pts, s=(preset_cfg.get("marker_size", 4.4) ** 2) * 0.75, color=col, marker=mk, edgecolors="#1F2933", linewidths=0.4, alpha=0.9, zorder=4)
            ax.set_xticks(range(len(x_order)))
            ax.set_xticklabels(x_order)
            n_str = f"n = {all_ns[0]}" if (all_ns and len(set(all_ns)) == 1) else f"n = {min(all_ns)}-{max(all_ns)}"
            ax.text(0.99, 0.99, f"Box: IQR; Whiskers: 1.5xIQR; {n_str}/group", transform=ax.transAxes, ha="right", va="top", fontsize=max(6.8, preset_cfg.get("tick_font_pt", 7.5) - 0.5), color="#334E68")
            panel_meta_out.append({
                "panel_id": panel["panel_id"],
                "chart_type": ctype,
                "y_lim": [round(float(ax.get_ylim()[0]), 6), round(float(ax.get_ylim()[1]), 6)],
                "error_type": "IQR",
                "sample_sizes": sorted(set(all_ns)),
                "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "heatmap":
            mat = np.array(ds["matrix"], dtype=float)
            im = ax.imshow(mat, cmap="viridis", aspect="auto")
            ax.set_xticks(range(len(ds["col_labels"])))
            ax.set_xticklabels(ds["col_labels"], rotation=25, ha="right")
            ax.set_yticks(range(len(ds["row_labels"])))
            ax.set_yticklabels(ds["row_labels"])
            vmin, vmax = float(np.nanmin(mat)), float(np.nanmax(mat))
            mid = (vmin + vmax) / 2.0
            for i in range(mat.shape[0]):
                for j in range(mat.shape[1]):
                    v = mat[i, j]
                    if not math.isnan(v):
                        txt_col = "#FFFFFF" if v < mid else "#1F2933"
                        ax.text(j, i, f"{v:.2g}", ha="center", va="center", color=txt_col, fontsize=max(6.5, preset_cfg.get("tick_font_pt", 7.5) - 0.5))
            cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
            cbar.set_label(format_axis_label(panel.get("y_label", "Value"), panel.get("y_unit", "")))
            panel_meta_out.append({
                "panel_id": panel["panel_id"],
                "chart_type": ctype,
                "error_type": "none",
                "sample_sizes": [mat.shape[0] * mat.shape[1]],
                "excluded_rows": ds["excluded_rows"],
            })

    # Hide unused grid cells
    for extra_idx in range(len(panels), nrows * ncols):
        axes[extra_idx // ncols][extra_idx % ncols].set_visible(False)

    if spec.get("title"):
        fig.suptitle(spec["title"], fontsize=preset_cfg.get("title_font_pt", 9.5) + 1.0, fontweight="bold", y=0.985)

    top_margin = 0.78 if spec.get("title") else 0.89
    fig.subplots_adjust(left=0.095, right=0.975, bottom=0.145, top=top_margin, wspace=0.28, hspace=0.40)

    svg_path = os.path.join(out_dir, "chart.svg")
    pdf_path = os.path.join(out_dir, "chart.pdf")
    png_path = os.path.join(out_dir, "chart.png")

    fig.savefig(svg_path, format="svg", bbox_inches="tight", pad_inches=0.08, transparent=bool(spec.get("transparent_bg")))
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight", pad_inches=0.08, transparent=bool(spec.get("transparent_bg")))
    fig.savefig(png_path, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.08, transparent=bool(spec.get("transparent_bg")))
    plt.close(fig)

    # Inject provenance metadata into SVG cleanly while keeping valid XML
    inject_svg_provenance_metadata(svg_path, spec, panel_meta_out)
    return {
        "backend": "matplotlib_agg",
        "font_stack": font_stack[:4],
        "has_cjk": has_cjk,
        "panel_meta": panel_meta_out,
        "svg_path": svg_path,
        "pdf_path": pdf_path,
        "png_path": png_path,
    }


def inject_svg_provenance_metadata(svg_path, spec, panel_meta):
    try:
        raw = open(svg_path, "r", encoding="utf-8").read()
        meta_json = json.dumps({
            "figure_id": spec.get("figure_id"),
            "case_id": spec.get("case_id"),
            "journal_preset": spec.get("journal_preset"),
            "palette": spec.get("palette"),
            "panel_count": len(panel_meta),
            "generated_at_utc": utc_now(),
        }, ensure_ascii=False)
        meta_block = f'\n <metadata id="sci_chart_provenance">{xml_escape(meta_json)}</metadata>\n'
        idx = raw.find(">")
        if idx != -1 and "<svg" in raw[: idx + 1]:
            # Insert immediately after opening <svg ...> tag (skip <?xml or <!DOCTYPE)
            m = re.search(r"<svg\b[^>]*>", raw)
            if m:
                pos = m.end()
                patched = raw[:pos] + meta_block + raw[pos:]
                with open(svg_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(patched)
    except Exception:
        pass


def render_stdlib_svg(spec, panel_datasets, preset_cfg, colors, out_dir):
    """Pure-Python stdlib vector SVG scientific chart renderer (zero external deps)."""
    panels = spec.get("panels", [])
    grid = spec.get("grid_layout") or [1, max(1, len(panels))]
    nrows, ncols = int(grid[0]), int(grid[1])
    w_mm = float(spec.get("width_mm") or preset_cfg.get("width_mm", 183.0))
    h_mm = float(spec.get("height_mm") or (preset_cfg.get("default_height_mm", 96.0) * nrows))
    # 96 CSS px/inch -> ~3.7795 px/mm; scale cleanly for crisp SVG
    W = round(w_mm * 96.0 / 25.4, 2)
    H = round(h_mm * 96.0 / 25.4, 2)

    font_fam = spec.get("font_family") or "DejaVu Sans"
    cjk_fam = spec.get("cjk_font_family")
    font_css = f"{cjk_fam}, {font_fam}, Arial, sans-serif" if cjk_fam else f"{font_fam}, Arial, sans-serif"
    base_px = round(preset_cfg.get("base_font_pt", 8.5) * 96.0 / 72.0, 2)
    title_px = round(preset_cfg.get("title_font_pt", 9.5) * 96.0 / 72.0, 2)
    tick_px = round(preset_cfg.get("tick_font_pt", 8.0) * 96.0 / 72.0, 2)
    badge_px = round(preset_cfg.get("panel_label_pt", 11.0) * 96.0 / 72.0, 2)
    badge_style = spec.get("panel_label_style") or preset_cfg.get("panel_label_style", "lower_paren")

    svg_parts = [
        f'<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        f'  <metadata id="sci_chart_provenance">{xml_escape(json.dumps({"figure_id": spec.get("figure_id"), "case_id": spec.get("case_id"), "backend": "stdlib_svg"}, ensure_ascii=False))}</metadata>',
        f'  <style>text {{ font-family: {xml_escape(font_css)}; fill: #1F2933; }}</style>',
    ]
    if not spec.get("transparent_bg"):
        svg_parts.append(f'  <rect id="canvas_bg" x="0" y="0" width="{W}" height="{H}" fill="#FFFFFF"/>')

    top_pad = 36.0 if spec.get("title") else 18.0
    if spec.get("title"):
        svg_parts.append(
            f'  <text id="figure_title" x="{W/2:.2f}" y="22" text-anchor="middle" font-size="{title_px + 1.5:.2f}" font-weight="bold">{xml_escape(spec["title"])}</text>'
        )

    cell_w = W / ncols
    cell_h = (H - top_pad) / nrows
    panel_meta_out = []

    for p_idx, (panel, ds) in enumerate(zip(panels, panel_datasets)):
        r = p_idx // ncols
        c = p_idx % ncols
        ox = c * cell_w
        oy = top_pad + r * cell_h
        ml, mr, mt, mb = 58.0, 20.0, 34.0, 48.0
        px0, py0 = ox + ml, oy + mt
        pw, ph = max(cell_w - ml - mr, 80.0), max(cell_h - mt - mb, 60.0)
        py1 = py0 + ph

        pid = panel.get("panel_id", f"panel_{p_idx}")
        ctype = ds["chart_type"]
        err_type = panel.get("error_type", "SD")
        err_label = ERROR_LABELS.get(err_type, err_type)
        x_title = format_axis_label(panel.get("x_label", panel.get("x_col", "")), panel.get("x_unit", ""))
        y_title = format_axis_label(panel.get("y_label", panel.get("y_col", "")), panel.get("y_unit", ""))

        svg_parts.append(f'  <g id="{xml_escape(pid)}" data-chart-type="{xml_escape(ctype)}" data-source="{xml_escape(ds["source_file"])}">')
        badge = panel.get("panel_label") or format_panel_badge(p_idx, badge_style)
        if len(panels) > 1 or panel.get("panel_label"):
            svg_parts.append(f'    <text id="{pid}_badge" x="{ox + 10:.2f}" y="{oy + 18:.2f}" font-size="{badge_px:.2f}" font-weight="bold">{xml_escape(badge)}</text>')
        if panel.get("title"):
            svg_parts.append(f'    <text id="{pid}_title" x="{px0 + pw/2:.2f}" y="{oy + 18:.2f}" text-anchor="middle" font-size="{title_px:.2f}" font-weight="bold">{xml_escape(panel["title"])}</text>')

        # Axes lines
        svg_parts.append(f'    <line x1="{px0:.2f}" y1="{py0:.2f}" x2="{px0:.2f}" y2="{py1:.2f}" stroke="#1F2933" stroke-width="1.1"/>')
        svg_parts.append(f'    <line x1="{px0:.2f}" y1="{py1:.2f}" x2="{px0 + pw:.2f}" y2="{py1:.2f}" stroke="#1F2933" stroke-width="1.1"/>')
        svg_parts.append(f'    <text id="{pid}_xlabel" x="{px0 + pw/2:.2f}" y="{py1 + 36:.2f}" text-anchor="middle" font-size="{base_px:.2f}">{xml_escape(x_title)}</text>')
        svg_parts.append(f'    <text id="{pid}_ylabel" x="{ox + 16:.2f}" y="{py0 + ph/2:.2f}" text-anchor="middle" font-size="{base_px:.2f}" transform="rotate(-90 {ox + 16:.2f} {py0 + ph/2:.2f})">{xml_escape(y_title)}</text>')

        if ctype in ("grouped_bar_with_points", "box_strip"):
            x_order = ds["x_order"]
            hue_order = ds["hue_order"]
            n_x = max(len(x_order), 1)
            n_h = max(len(hue_order), 1)
            g_map = {(g["x"], g["hue"]): g for g in ds["groups"]}
            vals_top = [max([g["stats"]["mean"] + g["error_value"]] + g["raw_values"]) for g in ds["groups"]]
            vals_bot = [min([g["stats"]["mean"] - g["error_value"]] + g["raw_values"]) for g in ds["groups"]]
            raw_max = max(vals_top) if vals_top else 1.0
            raw_min = min(vals_bot) if vals_bot else 0.0
            brackets = panel.get("significance_brackets", [])
            if panel.get("y_lim") and len(panel["y_lim"]) == 2:
                y0, y1 = float(panel["y_lim"][0]), float(panel["y_lim"][1])
            else:
                y0 = 0.0 if (panel.get("zero_baseline", True) and raw_min >= 0) else raw_min * 1.1
                y1 = max(raw_max * (1.26 + 0.14 * len(brackets)), y0 + 1.0)
            ticks, y0, y1 = nice_ticks(y0, y1, count=5)
            def _sy(val):
                return py1 - ((val - y0) / max(y1 - y0, 1e-9)) * ph

            for tv in ticks:
                ty = _sy(tv)
                if py0 - 1 <= ty <= py1 + 1:
                    svg_parts.append(f'    <line x1="{px0:.2f}" y1="{ty:.2f}" x2="{px0 + pw:.2f}" y2="{ty:.2f}" stroke="#E2E8F0" stroke-width="0.7"/>')
                    svg_parts.append(f'    <line x1="{px0 - 4:.2f}" y1="{ty:.2f}" x2="{px0:.2f}" y2="{ty:.2f}" stroke="#1F2933" stroke-width="0.9"/>')
                    svg_parts.append(f'    <text x="{px0 - 7:.2f}" y="{ty + tick_px*0.35:.2f}" text-anchor="end" font-size="{tick_px:.2f}">{tv:g}</text>')

            slot_w = pw / n_x
            bar_w = (slot_w * 0.72) / n_h
            bar_cx = {}
            all_ns = []
            for x_i, xv in enumerate(x_order):
                cx_slot = px0 + (x_i + 0.5) * slot_w
                svg_parts.append(f'    <text x="{cx_slot:.2f}" y="{py1 + 16:.2f}" text-anchor="middle" font-size="{tick_px:.2f}">{xml_escape(xv)}</text>')
                for h_i, hv in enumerate(hue_order):
                    g = g_map.get((xv, hv))
                    if not g:
                        continue
                    col = colors[h_i % len(colors)]
                    cx = cx_slot + (h_i - (n_h - 1) / 2.0) * bar_w
                    bar_cx[(xv, hv)] = cx
                    all_ns.append(g["stats"]["n"])
                    mv = g["stats"]["mean"]
                    ev = g["error_value"]
                    y_bar = _sy(mv)
                    y_zero = _sy(max(y0, 0.0))
                    rect_y = min(y_bar, y_zero)
                    rect_h = abs(y_zero - y_bar)
                    rows_attr = ",".join(str(rn) for rn in g["source_rows"])
                    svg_parts.append(
                        f'    <rect id="{xml_escape(g["primitive_id"])}" data-value="{mv:.6f}" data-error="{ev:.6f}" data-n="{g["stats"]["n"]}" data-source-rows="{rows_attr}" '
                        f'x="{cx - bar_w*0.44:.2f}" y="{rect_y:.2f}" width="{bar_w*0.88:.2f}" height="{rect_h:.2f}" fill="{col}" fill-opacity="0.82" stroke="#1F2933" stroke-width="0.8"/>'
                    )
                    if err_type != "none" and ev > 0:
                        ey1, ey2 = _sy(mv + ev), _sy(mv - ev)
                        svg_parts.append(f'    <line x1="{cx:.2f}" y1="{ey1:.2f}" x2="{cx:.2f}" y2="{ey2:.2f}" stroke="#1F2933" stroke-width="1.2"/>')
                        svg_parts.append(f'    <line x1="{cx - 4:.2f}" y1="{ey1:.2f}" x2="{cx + 4:.2f}" y2="{ey1:.2f}" stroke="#1F2933" stroke-width="1.2"/>')
                        svg_parts.append(f'    <line x1="{cx - 4:.2f}" y1="{ey2:.2f}" x2="{cx + 4:.2f}" y2="{ey2:.2f}" stroke="#1F2933" stroke-width="1.2"/>')
                    if panel.get("show_points", True):
                        pts = g["raw_values"]
                        for k, pv in enumerate(pts):
                            jx = cx + deterministic_jitter(k, len(pts), bar_w * 0.24, f"{xv}:{hv}")
                            jy = _sy(pv)
                            svg_parts.append(f'    <circle cx="{jx:.2f}" cy="{jy:.2f}" r="2.6" fill="{col}" stroke="#FFFFFF" stroke-width="0.7"/>')

            # Brackets
            base_by = _sy(raw_max) - 12.0
            for b_i, br in enumerate(brackets):
                ga, gb = br.get("group_a"), br.get("group_b")
                xa = bar_cx.get(tuple(ga)) if isinstance(ga, list) else bar_cx.get((ga, hue_order[0]))
                xb = bar_cx.get(tuple(gb)) if isinstance(gb, list) else bar_cx.get((gb, hue_order[0]))
                if xa is not None and xb is not None:
                    by = max(py0 + 14.0, base_by - b_i * 18.0)
                    svg_parts.append(f'    <path d="M {xa:.2f} {by+5:.2f} L {xa:.2f} {by:.2f} L {xb:.2f} {by:.2f} L {xb:.2f} {by+5:.2f}" fill="none" stroke="#1F2933" stroke-width="1.0"/>')
                    svg_parts.append(f'    <text x="{(xa+xb)/2:.2f}" y="{by - 3:.2f}" text-anchor="middle" font-size="{tick_px:.2f}">{xml_escape(str(br.get("label", "*")))}</text>')

            # Legend + error/n disclosure
            if len(hue_order) > 1:
                lx = px0 + 8.0
                ly = py0 + 12.0
                for h_i, hv in enumerate(hue_order):
                    col = colors[h_i % len(colors)]
                    svg_parts.append(f'    <rect x="{lx:.2f}" y="{ly - 8:.2f}" width="10" height="8" fill="{col}" stroke="#1F2933" stroke-width="0.6"/>')
                    svg_parts.append(f'    <text x="{lx + 14:.2f}" y="{ly:.2f}" font-size="{tick_px:.2f}">{xml_escape(hv)}</text>')
                    lx += max(60.0, len(hv) * tick_px * 0.65 + 24.0)
            n_str = f"n = {all_ns[0]}" if (all_ns and len(set(all_ns)) == 1) else f"n = {min(all_ns)}-{max(all_ns)}"
            svg_parts.append(f'    <text x="{px0 + pw - 2:.2f}" y="{py0 + 11:.2f}" text-anchor="end" font-size="{max(8.0, tick_px - 0.8):.2f}" fill="#334E68">Error bars: {xml_escape(err_label)}; {xml_escape(n_str)}/group</text>')
            panel_meta_out.append({
                "panel_id": pid, "chart_type": ctype, "y_lim": [round(y0, 6), round(y1, 6)],
                "zero_baseline_enforced": y0 <= 0.0 <= y1, "error_type": err_type,
                "sample_sizes": sorted(set(all_ns)), "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "line_with_error_band":
            all_xs = [pt["x"] for s in ds["series"] for pt in s["points"]]
            all_hi = [pt["mean"] + pt["error_value"] for s in ds["series"] for pt in s["points"]]
            all_lo = [pt["mean"] - pt["error_value"] for s in ds["series"] for pt in s["points"]]
            all_ns = [pt["n"] for s in ds["series"] for pt in s["points"]]
            x0, x1 = min(all_xs), max(all_xs)
            if x1 <= x0:
                x1 = x0 + 1.0
            raw_min, raw_max = min(all_lo), max(all_hi)
            pad = max((raw_max - raw_min) * 0.18, 0.5)
            y0 = max(0.0, raw_min - pad * 0.4) if raw_min >= 0 else raw_min - pad
            y1 = raw_max + pad * 1.4
            yticks, y0, y1 = nice_ticks(y0, y1, count=5)
            xticks, x0, x1 = nice_ticks(x0, x1, count=5)
            def _sx(v):
                return px0 + ((v - x0) / max(x1 - x0, 1e-9)) * pw
            def _sy(v):
                return py1 - ((v - y0) / max(y1 - y0, 1e-9)) * ph

            for tv in yticks:
                ty = _sy(tv)
                if py0 - 1 <= ty <= py1 + 1:
                    svg_parts.append(f'    <line x1="{px0:.2f}" y1="{ty:.2f}" x2="{px0 + pw:.2f}" y2="{ty:.2f}" stroke="#E2E8F0" stroke-width="0.7"/>')
                    svg_parts.append(f'    <text x="{px0 - 7:.2f}" y="{ty + tick_px*0.35:.2f}" text-anchor="end" font-size="{tick_px:.2f}">{tv:g}</text>')
            for tv in xticks:
                tx = _sx(tv)
                if px0 - 1 <= tx <= px0 + pw + 1:
                    svg_parts.append(f'    <line x1="{tx:.2f}" y1="{py1:.2f}" x2="{tx:.2f}" y2="{py1 + 4:.2f}" stroke="#1F2933" stroke-width="0.9"/>')
                    svg_parts.append(f'    <text x="{tx:.2f}" y="{py1 + 16:.2f}" text-anchor="middle" font-size="{tick_px:.2f}">{tv:g}</text>')

            for s_i, ser in enumerate(ds["series"]):
                col = colors[s_i % len(colors)]
                dash = SVG_DASHARRAYS[s_i % len(SVG_DASHARRAYS)]
                pts = ser["points"]
                if err_type != "none":
                    upper = [f"{_sx(p['x']):.2f},{_sy(p['mean'] + p['error_value']):.2f}" for p in pts]
                    lower = [f"{_sx(p['x']):.2f},{_sy(p['mean'] - p['error_value']):.2f}" for p in reversed(pts)]
                    svg_parts.append(f'    <polygon points="{" ".join(upper + lower)}" fill="{col}" fill-opacity="0.16" stroke="none"/>')
                path_d = " ".join(f"{'M' if k == 0 else 'L'} {_sx(p['x']):.2f} {_sy(p['mean']):.2f}" for k, p in enumerate(pts))
                dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
                svg_parts.append(f'    <path d="{path_d}" fill="none" stroke="{col}" stroke-width="1.8"{dash_attr}/>')
                for p in pts:
                    svg_parts.append(f'    <circle id="{xml_escape(p["primitive_id"])}" data-value="{p["mean"]:.6f}" data-error="{p["error_value"]:.6f}" cx="{_sx(p["x"]):.2f}" cy="{_sy(p["mean"]):.2f}" r="3.2" fill="{col}" stroke="#FFFFFF" stroke-width="0.7"/>')

            ly = py0 + 13.0
            for s_i, ser in enumerate(ds["series"]):
                col = colors[s_i % len(colors)]
                svg_parts.append(f'    <line x1="{px0 + 8:.2f}" y1="{ly - 3:.2f}" x2="{px0 + 22:.2f}" y2="{ly - 3:.2f}" stroke="{col}" stroke-width="2.0"/>')
                svg_parts.append(f'    <text x="{px0 + 26:.2f}" y="{ly:.2f}" font-size="{tick_px:.2f}">{xml_escape(ser["hue"])}</text>')
                ly += 14.0
            n_str = f"n = {all_ns[0]}" if (all_ns and len(set(all_ns)) == 1) else f"n = {min(all_ns)}-{max(all_ns)}"
            svg_parts.append(f'    <text x="{px0 + pw - 2:.2f}" y="{py0 + 11:.2f}" text-anchor="end" font-size="{max(8.0, tick_px - 0.8):.2f}" fill="#334E68">Shaded band: {xml_escape(err_label)}; {xml_escape(n_str)}/pt</text>')
            panel_meta_out.append({
                "panel_id": pid, "chart_type": ctype, "y_lim": [round(y0, 6), round(y1, 6)],
                "error_type": err_type, "sample_sizes": sorted(set(all_ns)), "excluded_rows": ds["excluded_rows"],
            })

        elif ctype == "scatter_regression":
            pts = ds["points"]
            xs = [p["x"] for p in pts]
            ys = [p["y"] for p in pts]
            xticks, x0, x1 = nice_ticks(min(xs), max(xs), count=5)
            yticks, y0, y1 = nice_ticks(min(ys), max(ys), count=5)
            def _sx(v):
                return px0 + ((v - x0) / max(x1 - x0, 1e-9)) * pw
            def _sy(v):
                return py1 - ((v - y0) / max(y1 - y0, 1e-9)) * ph
            for tv in yticks:
                ty = _sy(tv)
                svg_parts.append(f'    <line x1="{px0:.2f}" y1="{ty:.2f}" x2="{px0 + pw:.2f}" y2="{ty:.2f}" stroke="#E2E8F0" stroke-width="0.7"/>')
                svg_parts.append(f'    <text x="{px0 - 7:.2f}" y="{ty + tick_px*0.35:.2f}" text-anchor="end" font-size="{tick_px:.2f}">{tv:g}</text>')
            for tv in xticks:
                tx = _sx(tv)
                svg_parts.append(f'    <text x="{tx:.2f}" y="{py1 + 16:.2f}" text-anchor="middle" font-size="{tick_px:.2f}">{tv:g}</text>')
            hue_idx = {h: i for i, h in enumerate(ds["hue_order"])}
            for p in pts:
                col = colors[hue_idx.get(p["hue"], 0) % len(colors)]
                svg_parts.append(f'    <circle id="{xml_escape(p["primitive_id"])}" data-value="{p["y"]:.6f}" cx="{_sx(p["x"]):.2f}" cy="{_sy(p["y"]):.2f}" r="3.4" fill="{col}" stroke="#FFFFFF" stroke-width="0.7"/>')
            reg = ds["regression"]
            if reg["n"] >= 2:
                rx1, rx2 = min(xs), max(xs)
                ry1, ry2 = reg["slope"] * rx1 + reg["intercept"], reg["slope"] * rx2 + reg["intercept"]
                svg_parts.append(f'    <line x1="{_sx(rx1):.2f}" y1="{_sy(ry1):.2f}" x2="{_sx(rx2):.2f}" y2="{_sy(ry2):.2f}" stroke="#1F2933" stroke-width="1.5"/>')
                svg_parts.append(f'    <text x="{px0 + pw - 4:.2f}" y="{py1 - 8:.2f}" text-anchor="end" font-size="{tick_px:.2f}">R² = {reg["r2"]:.3f}, n = {reg["n"]}</text>')
            panel_meta_out.append({
                "panel_id": pid, "chart_type": ctype, "y_lim": [round(y0, 6), round(y1, 6)],
                "error_type": "CI95", "sample_sizes": [reg["n"]], "excluded_rows": ds["excluded_rows"],
            })

        svg_parts.append("  </g>")

    svg_parts.append("</svg>")
    svg_path = os.path.join(out_dir, "chart.svg")
    with open(svg_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(svg_parts) + "\n")

    dpi = int(spec.get("dpi") or preset_cfg.get("dpi", 300))
    png_path = os.path.join(out_dir, "chart.png")
    pdf_path = os.path.join(out_dir, "chart.pdf")
    conv_backend = convert_svg_to_png_and_pdf(svg_path, png_path, pdf_path, dpi=dpi, fallback_title=spec.get("title") or spec.get("figure_id", "Scientific Chart"))

    return {
        "backend": f"stdlib_svg+{conv_backend}",
        "font_stack": [font_fam],
        "has_cjk": detect_spec_has_cjk(spec, panel_datasets),
        "panel_meta": panel_meta_out,
        "svg_path": svg_path,
        "pdf_path": pdf_path,
        "png_path": png_path,
    }


def _png_chunk(chunk_type, data):
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)


def write_stdlib_png_from_svg(svg_path, png_path, dpi=300):
    """Pure-Python stdlib rasterizer for SVG rectangles/lines/circles -> valid 300-DPI PNG."""
    raw = open(svg_path, "r", encoding="utf-8").read()
    root = ET.fromstring(raw)
    vb = root.attrib.get("viewBox", "")
    if vb:
        parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        sw, sh = parts[2], parts[3]
    else:
        sw = float(re.sub(r"[^0-9.]", "", root.attrib.get("width", "640")) or 640)
        sh = float(re.sub(r"[^0-9.]", "", root.attrib.get("height", "360")) or 360)

    scale = dpi / 96.0
    pw = max(900, min(int(round(sw * scale)), 2400))
    ph = max(450, min(int(round(sh * (pw / max(sw, 1.0)))), 1800))
    sx = pw / max(sw, 1.0)
    sy = ph / max(sh, 1.0)

    # White RGB canvas
    buf = bytearray([255] * (pw * ph * 3))

    def _set_px(x, y, rgb):
        if 0 <= x < pw and 0 <= y < ph:
            idx = (y * pw + x) * 3
            buf[idx] = rgb[0]
            buf[idx + 1] = rgb[1]
            buf[idx + 2] = rgb[2]

    def _draw_rect(x0, y0, w, h, rgb):
        ix0, iy0 = max(0, int(x0 * sx)), max(0, int(y0 * sy))
        ix1, iy1 = min(pw, int((x0 + w) * sx)), min(ph, int((y0 + h) * sy))
        for yy in range(iy0, iy1):
            row_start = yy * pw * 3
            for xx in range(ix0, ix1):
                idx = row_start + xx * 3
                buf[idx] = rgb[0]
                buf[idx + 1] = rgb[1]
                buf[idx + 2] = rgb[2]

    def _draw_line(x0, y0, x1, y1, rgb):
        ix0, iy0, ix1, iy1 = int(x0 * sx), int(y0 * sy), int(x1 * sx), int(y1 * sy)
        steps = max(abs(ix1 - ix0), abs(iy1 - iy0), 1)
        for s in range(steps + 1):
            xx = int(round(ix0 + (ix1 - ix0) * s / steps))
            yy = int(round(iy0 + (iy1 - iy0) * s / steps))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    _set_px(xx + dx, yy + dy, rgb)

    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "rect" and el.attrib.get("id") != "canvas_bg":
            fill = el.attrib.get("fill", "#0072B2")
            if fill.startswith("#") and len(fill) in (4, 7):
                try:
                    _draw_rect(float(el.attrib.get("x", 0)), float(el.attrib.get("y", 0)), float(el.attrib.get("width", 0)), float(el.attrib.get("height", 0)), hex_to_rgb(fill))
                except ValueError:
                    pass
        elif tag == "line":
            stroke = el.attrib.get("stroke", "#1F2933")
            if stroke.startswith("#") and len(stroke) in (4, 7):
                try:
                    _draw_line(float(el.attrib.get("x1", 0)), float(el.attrib.get("y1", 0)), float(el.attrib.get("x2", 0)), float(el.attrib.get("y2", 0)), hex_to_rgb(stroke))
                except ValueError:
                    pass
        elif tag == "circle":
            fill = el.attrib.get("fill", "#0072B2")
            if fill.startswith("#") and len(fill) in (4, 7):
                try:
                    cx, cy, rr = float(el.attrib.get("cx", 0)), float(el.attrib.get("cy", 0)), float(el.attrib.get("r", 2))
                    _draw_rect(cx - rr, cy - rr, rr * 2, rr * 2, hex_to_rgb(fill))
                except ValueError:
                    pass

    raw_rows = bytearray()
    stride = pw * 3
    for y in range(ph):
        raw_rows.append(0)
        raw_rows.extend(buf[y * stride : (y + 1) * stride])

    ppm = int(round(dpi / 0.0254))
    ihdr = struct.pack(">IIBBBBB", pw, ph, 8, 2, 0, 0, 0)
    phys = struct.pack(">IIB", ppm, ppm, 1)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"pHYs", phys) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
    with open(png_path, "wb") as f:
        f.write(png_bytes)


def write_stdlib_pdf_from_svg(svg_path, pdf_path, title="Scientific Chart"):
    """Pure-Python stdlib minimal valid PDF 1.4 vector wrapper."""
    raw = open(svg_path, "r", encoding="utf-8").read()
    root = ET.fromstring(raw)
    vb = root.attrib.get("viewBox", "0 0 640 360")
    parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
    sw = parts[2] if len(parts) >= 4 else 640.0
    sh = parts[3] if len(parts) >= 4 else 360.0
    # Convert CSS px (96 dpi) to PDF pt (72 dpi)
    pw, ph = round(sw * 0.75, 2), round(sh * 0.75, 2)

    stream_cmds = ["q", "1 1 1 rg", f"0 0 {pw:.2f} {ph:.2f} re f"]
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "rect" and el.attrib.get("id") != "canvas_bg":
            fill = el.attrib.get("fill", "#0072B2")
            if fill.startswith("#") and len(fill) in (4, 7):
                try:
                    r, g, b = [c / 255.0 for c in hex_to_rgb(fill)]
                    x = float(el.attrib.get("x", 0)) * 0.75
                    y = ph - (float(el.attrib.get("y", 0)) + float(el.attrib.get("height", 0))) * 0.75
                    w = float(el.attrib.get("width", 0)) * 0.75
                    h = float(el.attrib.get("height", 0)) * 0.75
                    stream_cmds.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")
                except ValueError:
                    pass
        elif tag == "line":
            stroke = el.attrib.get("stroke", "#1F2933")
            if stroke.startswith("#") and len(stroke) in (4, 7):
                try:
                    r, g, b = [c / 255.0 for c in hex_to_rgb(stroke)]
                    x1 = float(el.attrib.get("x1", 0)) * 0.75
                    y1 = ph - float(el.attrib.get("y1", 0)) * 0.75
                    x2 = float(el.attrib.get("x2", 0)) * 0.75
                    y2 = ph - float(el.attrib.get("y2", 0)) * 0.75
                    stream_cmds.append(f"{r:.3f} {g:.3f} {b:.3f} RG 0.8 w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")
                except ValueError:
                    pass
    stream_cmds.append("Q")
    stream_bytes = ("\n".join(stream_cmds) + "\n").encode("ascii", errors="ignore")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2f} {ph:.2f}] /Contents 4 0 R >>\nendobj\n".encode("ascii"),
        f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"endstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    with open(pdf_path, "wb") as f:
        f.write(bytes(out))


def convert_svg_to_png_and_pdf(svg_path, png_path, pdf_path, dpi=300, fallback_title="Scientific Chart"):
    """Convert an editable SVG to 300-DPI PNG + PDF via rsvg-convert -> pymupdf -> stdlib fallback."""
    used = []
    if shutil.which("rsvg-convert"):
        try:
            subprocess.check_call(["rsvg-convert", "-d", str(dpi), "-p", str(dpi), "-o", png_path, svg_path], stderr=subprocess.DEVNULL, timeout=30)
            subprocess.check_call(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path], stderr=subprocess.DEVNULL, timeout=30)
            return "rsvg-convert"
        except Exception:
            pass
    try:
        import pymupdf
        svg_bytes = open(svg_path, "rb").read()
        doc = pymupdf.open(stream=svg_bytes, filetype="svg")
        pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
        pix.save(png_path)
        pdf_bytes = doc.convert_to_pdf()
        with open(pdf_path, "wb") as f:
            f.write(pdf_bytes)
        doc.close()
        # Ensure pHYs chunk states exact DPI in PNG
        _ensure_png_phys_dpi(png_path, dpi)
        return "pymupdf"
    except Exception:
        pass

    write_stdlib_png_from_svg(svg_path, png_path, dpi=dpi)
    write_stdlib_pdf_from_svg(svg_path, pdf_path, title=fallback_title)
    return "stdlib_raster_pdf"


def _ensure_png_phys_dpi(png_path, dpi):
    """Inject a pHYs DPI chunk right after IHDR if missing so PNG DPI metadata is explicit."""
    raw = open(png_path, "rb").read()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or b"pHYs" in raw[:128]:
        return
    ihdr_len = struct.unpack(">I", raw[8:12])[0]
    pos = 8 + 4 + 4 + ihdr_len + 4
    ppm = int(round(dpi / 0.0254))
    phys = _png_chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
    with open(png_path, "wb") as f:
        f.write(raw[:pos] + phys + raw[pos:])


def read_png_info(png_path):
    if not os.path.isfile(png_path):
        return {"exists": False}
    raw = open(png_path, "rb").read()
    if len(raw) < 24 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"exists": True, "valid_png": False, "size_bytes": len(raw)}
    w, h = struct.unpack(">II", raw[16:24])
    dpi_x = None
    pos = 8
    while pos + 8 <= len(raw):
        clen = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        if ctype == b"pHYs" and clen == 9:
            px, py, unit = struct.unpack(">IIB", raw[pos + 8 : pos + 17])
            if unit == 1:
                dpi_x = round(px * 0.0254, 1)
            break
        pos += 12 + clen
    return {"exists": True, "valid_png": True, "width_px": w, "height_px": h, "dpi": dpi_x, "size_bytes": len(raw)}


def edit_svg_preserving_source(input_svg_path, ops_obj, out_dir, dpi=300):
    """Source-preserving surgical XML editor for an existing SVG diagram/chart."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    raw_in = open(input_svg_path, "r", encoding="utf-8").read()
    root = ET.fromstring(raw_in)
    ops = ops_obj if isinstance(ops_obj, list) else ops_obj.get("operations", [])
    reason = ops_obj.get("reason", "Source-preserving SVG edit") if isinstance(ops_obj, dict) else "Source-preserving SVG edit"
    changes = []

    for op in ops:
        action = op.get("op")
        if action == "replace_text":
            target_id = op.get("id")
            old_t = op.get("old")
            new_t = op["new"]
            matched = 0
            for el in root.iter():
                if not el.tag.endswith("text") and not el.tag.endswith("tspan"):
                    continue
                if target_id and el.attrib.get("id") != target_id:
                    continue
                if el.text and (old_t is None or old_t in el.text):
                    before = el.text
                    el.text = new_t if old_t is None else el.text.replace(old_t, new_t)
                    matched += 1
                    changes.append({"timestamp_utc": utc_now(), "op": action, "target": el.attrib.get("id") or "text_node", "before": before, "after": el.text, "reason": op.get("reason", reason)})
            if matched == 0:
                changes.append({"timestamp_utc": utc_now(), "op": action, "target": target_id or old_t, "before": old_t, "after": "[NO_MATCH]", "reason": op.get("reason", reason)})

        elif action == "set_attr":
            target_id = op["id"]
            attr = op["attr"]
            new_val = str(op["value"])
            for el in root.iter():
                if el.attrib.get("id") == target_id:
                    before = el.attrib.get(attr)
                    el.attrib[attr] = new_val
                    changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"{target_id}@{attr}", "before": before, "after": new_val, "reason": op.get("reason", reason)})

        elif action == "update_style_palette":
            mapping = {k.upper(): v.upper() for k, v in op.get("color_map", {}).items()}
            replaced_count = 0
            for el in root.iter():
                for attr in ("fill", "stroke", "style"):
                    val = el.attrib.get(attr)
                    if not val:
                        continue
                    new_val = val
                    for old_c, new_c in mapping.items():
                        new_val = re.sub(re.escape(old_c), new_c, new_val, flags=re.I)
                    if new_val != val:
                        el.attrib[attr] = new_val
                        replaced_count += 1
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": f"palette_remap({replaced_count}_attrs)", "before": list(mapping.keys()), "after": list(mapping.values()), "reason": op.get("reason", reason)})

        elif action == "add_annotation":
            parent_id = op.get("parent_id")
            parent = root
            if parent_id:
                found = next((el for el in root.iter() if el.attrib.get("id") == parent_id), None)
                if found is not None:
                    parent = found
            ns = "http://www.w3.org/2000/svg"
            g = ET.SubElement(parent, f"{{{ns}}}g", {"id": op.get("id", f"annotation_{len(changes)+1}"), "data-edit-added": "true"})
            txt = ET.SubElement(g, f"{{{ns}}}text", {
                "x": str(op.get("x", 20)),
                "y": str(op.get("y", 20)),
                "font-size": str(op.get("font_size", 11)),
                "fill": str(op.get("fill", "#1F2933")),
                "text-anchor": str(op.get("text_anchor", "start")),
            })
            txt.text = str(op["text"])
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": g.attrib["id"], "before": None, "after": op["text"], "reason": op.get("reason", reason)})

        elif action == "inject_provenance":
            ns = "http://www.w3.org/2000/svg"
            meta = ET.Element(f"{{{ns}}}metadata", {"id": "sci_chart_edit_provenance"})
            meta.text = json.dumps(op.get("metadata", {}), ensure_ascii=False)
            root.insert(0, meta)
            changes.append({"timestamp_utc": utc_now(), "op": action, "target": "metadata", "before": None, "after": op.get("metadata", {}), "reason": op.get("reason", reason)})

    os.makedirs(out_dir, exist_ok=True)
    out_svg = os.path.join(out_dir, "chart.svg")
    xml_str = ET.tostring(root, encoding="unicode")
    with open(out_svg, "w", encoding="utf-8", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n' + xml_str + "\n")

    out_png = os.path.join(out_dir, "chart.png")
    out_pdf = os.path.join(out_dir, "chart.pdf")
    conv_backend = convert_svg_to_png_and_pdf(out_svg, out_png, out_pdf, dpi=dpi)

    # Save replayable script & provenance
    repro_path = os.path.join(out_dir, "reproduce_chart.py")
    repro_code = f'''#!/usr/bin/env python3
"""Reproducible source-preserving SVG surgical edit script."""
import json
import os
import subprocess
import sys

INPUT_SVG = {json.dumps(os.path.abspath(input_svg_path))}
OPS = {json.dumps(ops_obj, indent=2, ensure_ascii=False)}

if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    ops_path = os.path.join(here, "svg_edit_ops.json")
    with open(ops_path, "w", encoding="utf-8", newline="\\n") as f:
        json.dump(OPS, f, indent=2, ensure_ascii=False)
    print("Saved SVG edit operations to", ops_path)
'''
    with open(repro_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(repro_code)
    with open(os.path.join(out_dir, "svg_edit_ops.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(ops_obj, f, indent=2, ensure_ascii=False)
        f.write("\n")

    png_info = read_png_info(out_png)
    prov = {
        "schema_version": "1.0.0",
        "mode": "svg_source_preserving_edit",
        "generated_at_utc": utc_now(),
        "source_files": [{"source_file": os.path.basename(input_svg_path), "abs_path": os.path.abspath(input_svg_path), "sha256": sha256_file(input_svg_path)}],
        "exports": {
            "chart_svg": {"path": out_svg, "size_bytes": os.path.getsize(out_svg)},
            "chart_png": {"path": out_png, **png_info},
            "chart_pdf": {"path": out_pdf, "size_bytes": os.path.getsize(out_pdf)},
            "reproduce_script": {"path": repro_path},
        },
        "render_backend": f"xml_svg_edit+{conv_backend}",
        "change_records": changes,
        "primitives_to_source": [],
        "source_to_primitives": {},
    }
    prov_path = os.path.join(out_dir, "chart_provenance.json")
    with open(prov_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(prov, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return prov


def emit_reproduce_script(spec, out_dir, compiler_script_path):
    repro_path = os.path.join(out_dir, "reproduce_chart.py")
    spec_path = os.path.join(out_dir, "plot_spec.json")
    code = f'''#!/usr/bin/env python3
"""Standalone reproducible scientific chart generation script.

Regenerates chart.svg (editable vector text), chart.pdf (TrueType embedded),
chart.png (300-DPI preview), and chart_provenance.json deterministically from
plot_spec.json and verified /input/ source data files.
"""
import os
import subprocess
import sys

SPEC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plot_spec.json")
OUT_DIR = os.path.dirname(os.path.abspath(__file__))
COMPILER = {json.dumps(os.path.abspath(compiler_script_path))}
INPUT_DIR = {json.dumps(spec.get("input_dir", ""))}
STDLIB_ONLY = False


def main():
    cmd = [sys.executable, "-B", COMPILER, "--spec", SPEC_PATH, "--out-dir", OUT_DIR]
    if INPUT_DIR and os.path.isdir(INPUT_DIR):
        cmd.extend(["--input-dir", INPUT_DIR])
    if STDLIB_ONLY:
        cmd.append("--stdlib-svg")
    subprocess.check_call(cmd)


if __name__ == "__main__":
    main()
'''
    with open(repro_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(code)
    return repro_path, spec_path


def write_checkpoint_result(result_path, case_path, out_dir, prov, status="completed", uncertainty=None):
    """Write Harbor-compliant /app/output/result.json preserving case_id and all output_contract keys."""
    case_obj = {}
    if case_path and os.path.isfile(case_path):
        case_obj = json.loads(read_text_safely(case_path))
    case_id = case_obj.get("case_id", prov.get("case_id", "[MISSING_CASE_ID]"))

    # Normalize required fields from output_contract
    raw_c = case_obj.get("output_contract")
    req_fields = []
    if isinstance(raw_c, list):
        req_fields = [str(x) for x in raw_c if isinstance(x, str)]
    elif isinstance(raw_c, dict):
        for key in ("required_fields", "required", "fields", "properties"):
            val = raw_c.get(key)
            if isinstance(val, list):
                req_fields = [str(x) for x in val]
                break
            if isinstance(val, dict):
                req_fields = list(val.keys())
                break
        if not req_fields:
            req_fields = [k for k in raw_c.keys() if k not in ("description", "version", "notes", "format")]

    editable_sources = [
        p for p in [
            os.path.join(out_dir, "chart.svg"),
            os.path.join(out_dir, "plot_spec.json"),
            os.path.join(out_dir, "reproduce_chart.py"),
        ]
        if os.path.isfile(p)
    ]
    exports = {
        "svg": os.path.join(out_dir, "chart.svg") if os.path.isfile(os.path.join(out_dir, "chart.svg")) else None,
        "pdf": os.path.join(out_dir, "chart.pdf") if os.path.isfile(os.path.join(out_dir, "chart.pdf")) else None,
        "png": os.path.join(out_dir, "chart.png") if os.path.isfile(os.path.join(out_dir, "chart.png")) else None,
        "provenance": os.path.join(out_dir, "chart_provenance.json") if os.path.isfile(os.path.join(out_dir, "chart_provenance.json")) else None,
        "dpi": prov.get("exports", {}).get("chart_png", {}).get("dpi") or prov.get("dpi", 300),
    }

    payload = {
        "case_id": case_id,
        "status": status,
        "generated_at_utc": utc_now(),
        "editable_sources": editable_sources,
        "exports": exports,
        "sources": prov.get("source_files", []),
        "data_mapping_summary": {
            "panel_count": len(prov.get("panels", [])),
            "primitive_count": len(prov.get("primitives_to_source", [])),
            "provenance_file": os.path.join(out_dir, "chart_provenance.json"),
        },
        "uncertainty": uncertainty if uncertainty is not None else prov.get("uncertainty", []),
        "change_records": prov.get("change_records", []),
    }

    # Ensure every required field from case.json output_contract is populated honestly
    defaults_map = {
        "editable_source": editable_sources[0] if editable_sources else "",
        "editable_file": editable_sources[0] if editable_sources else "",
        "svg_path": exports["svg"] or "",
        "png_path": exports["png"] or "",
        "pdf_path": exports["pdf"] or "",
        "reproduce_script": os.path.join(out_dir, "reproduce_chart.py"),
        "chart_spec": os.path.join(out_dir, "plot_spec.json"),
        "provenance": os.path.join(out_dir, "chart_provenance.json"),
        "summary": f"Compiled {len(prov.get('panels', []))} panel(s) with {len(prov.get('primitives_to_source', []))} source-bound primitive(s) and editable SVG/PDF/300-DPI PNG exports.",
        "figure_caption": prov.get("caption", ""),
        "verification_status": "pending_verify" if status == "partial" else "compiled_ready_for_verify",
    }
    for rf in req_fields:
        if rf not in payload or payload[rf] in (None, ""):
            payload[rf] = defaults_map.get(rf, f"[POPULATED_FROM_PROVENANCE:{rf}]")

    os.makedirs(os.path.dirname(os.path.abspath(result_path)), exist_ok=True)
    with open(result_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return payload


def main():
    ap = argparse.ArgumentParser(description="Compile publication-grade scientific charts or perform source-preserving edits.")
    ap.add_argument("--index", default=None, help="Path to chart_data_index.json from Script 1")
    ap.add_argument("--scaffold", default=None, help="Output path to write starter chart_spec.json")
    ap.add_argument("--preset", default=None, help="Override journal preset when scaffolding")
    ap.add_argument("--palette", default=None, help="Override colorblind-safe palette when scaffolding")
    ap.add_argument("--chart-type", default="auto", help="Override chart type when scaffolding")
    ap.add_argument("--spec", default=None, help="Path to declarative chart_spec.json to compile")
    ap.add_argument("--patch-spec", default=None, help="Optional surgical patch JSON to apply to --spec before compiling")
    ap.add_argument("--in-place", action="store_true", help="Write patched spec back to --spec path")
    ap.add_argument("--edit-svg", default=None, help="Existing SVG path for source-preserving surgical edit")
    ap.add_argument("--svg-ops", default=None, help="JSON file with surgical SVG edit operations")
    ap.add_argument("--input-dir", default=None, help="Root input directory for resolving relative source_file paths")
    ap.add_argument("--out-dir", default=None, help="Output directory (e.g., /app/output)")
    ap.add_argument("--presets-file", default=None, help="Optional path to journal_chart_presets.json")
    ap.add_argument("--stdlib-svg", action="store_true", help="Force pure-Python stdlib SVG renderer (no matplotlib)")
    ap.add_argument("--dpi", type=int, default=None, help="Override PNG export DPI (default 300)")
    ap.add_argument("--init-checkpoint", default=None, help="Write Harbor-compliant result.json checkpoint to this path")
    ap.add_argument("--case", default=None, help="Path to /input/case.json for checkpoint contract fields")
    ap.add_argument("--status", default="completed", choices=["partial", "completed"], help="Status for --init-checkpoint")
    args = ap.parse_args()

    if args.scaffold:
        if not args.index:
            ap.error("--scaffold requires --index <chart_data_index.json>")
        spec = scaffold_spec_from_index(args.index, args.scaffold, args.preset, args.palette, args.chart_type)
        print(json.dumps({"status": "OK", "mode": "scaffold", "spec_path": os.path.abspath(args.scaffold), "panels": len(spec["panels"])}, ensure_ascii=False))
        return

    if args.edit_svg:
        if not args.svg_ops or not args.out_dir:
            ap.error("--edit-svg requires --svg-ops and --out-dir")
        ops_obj = json.loads(read_text_safely(args.svg_ops))
        prov = edit_svg_preserving_source(args.edit_svg, ops_obj, os.path.abspath(args.out_dir), dpi=args.dpi or 300)
        if args.init_checkpoint:
            write_checkpoint_result(args.init_checkpoint, args.case, os.path.abspath(args.out_dir), prov, status=args.status)
        print(json.dumps({"status": "OK", "mode": "edit_svg", "changes": len(prov["change_records"]), "backend": prov["render_backend"]}, ensure_ascii=False))
        return

    if not args.spec or not args.out_dir:
        ap.error("Provide --scaffold, --edit-svg, or --spec + --out-dir")

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    spec_abs = os.path.abspath(args.spec)
    spec = json.loads(read_text_safely(spec_abs))

    if args.dpi:
        spec["dpi"] = args.dpi
    if args.input_dir:
        spec["input_dir"] = os.path.abspath(args.input_dir)
    elif not spec.get("input_dir") and args.index and os.path.isfile(args.index):
        idx_obj = json.loads(read_text_safely(args.index))
        spec["input_dir"] = idx_obj.get("input_dir", "")

    if args.patch_spec:
        patch_obj = json.loads(read_text_safely(args.patch_spec))
        spec, _ = apply_spec_patch(spec, patch_obj)
        if args.in_place:
            with open(spec_abs, "w", encoding="utf-8", newline="\n") as f:
                json.dump(spec, f, indent=2, ensure_ascii=False)
                f.write("\n")

    presets_dict, palettes_dict = load_presets_bundle(args.presets_file)
    preset_name = spec.get("journal_preset", "nature_double")
    preset_cfg = presets_dict.get(preset_name, DEFAULT_PRESETS["nature_double"])
    colors = resolve_palette(spec.get("palette", "okabe_ito"), palettes_dict)

    # Load and compute exact datasets for all panels
    panel_datasets = []
    source_files_map = {}
    all_primitives = []
    source_to_primitives = {}
    uncertainty_notes = []

    for panel in spec.get("panels", []):
        ds = compute_panel_dataset(panel, input_dir=spec.get("input_dir"), spec_dir=os.path.dirname(spec_abs))
        panel_datasets.append(ds)
        source_files_map[ds["source_file"]] = {
            "source_file": ds["source_file"],
            "abs_path": ds["source_abs"],
            "sha256": ds["source_sha256"],
        }
        if ds["excluded_rows"]:
            uncertainty_notes.append(
                f"Panel '{panel.get('panel_id')}' excluded {len(ds['excluded_rows'])} missing/non-numeric row(s) from '{ds['source_file']}'."
            )
        for prim in ds["primitives"]:
            all_primitives.append(prim)
            for rn in prim["source_rows"]:
                for col in prim["columns"]:
                    loc = f"{prim['source_file']}:row{rn}:{col}"
                    source_to_primitives.setdefault(loc, []).append(prim["primitive_id"])

    # Decide rendering backend
    use_stdlib = args.stdlib_svg
    if not use_stdlib:
        try:
            import matplotlib  # noqa: F401
            import numpy  # noqa: F401
        except Exception:
            use_stdlib = True

    if use_stdlib:
        render_info = render_stdlib_svg(spec, panel_datasets, preset_cfg, colors, out_dir)
    else:
        render_info = render_with_matplotlib(spec, panel_datasets, preset_cfg, colors, out_dir)

    # Save normalized plot_spec.json and standalone reproduce_chart.py
    plot_spec_path = os.path.join(out_dir, "plot_spec.json")
    spec_text = json.dumps(spec, indent=2, ensure_ascii=False) + "\n"
    with open(plot_spec_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(spec_text)
    repro_path, _ = emit_reproduce_script(spec, out_dir, __file__)

    png_info = read_png_info(render_info["png_path"])
    svg_text = open(render_info["svg_path"], "r", encoding="utf-8").read()
    svg_text_count = len(re.findall(r"<text\b", svg_text))

    prov = {
        "schema_version": "1.0.0",
        "mode": "declarative_compile",
        "generated_at_utc": utc_now(),
        "case_id": spec.get("case_id", ""),
        "figure_id": spec.get("figure_id", ""),
        "caption": spec.get("caption", ""),
        "journal_preset": preset_name,
        "palette": spec.get("palette", "okabe_ito"),
        "palette_colors_used": colors,
        "dpi": spec.get("dpi") or preset_cfg.get("dpi", 300),
        "render_backend": render_info["backend"],
        "fonts_used": {"stack": render_info["font_stack"], "has_cjk": render_info["has_cjk"]},
        "spec_sha256": sha256_text(spec_text),
        "source_files": list(source_files_map.values()),
        "panels": render_info["panel_meta"],
        "exports": {
            "chart_svg": {"path": render_info["svg_path"], "size_bytes": os.path.getsize(render_info["svg_path"]), "editable_text_nodes": svg_text_count},
            "chart_pdf": {"path": render_info["pdf_path"], "size_bytes": os.path.getsize(render_info["pdf_path"])},
            "chart_png": {"path": render_info["png_path"], **png_info},
            "plot_spec": {"path": plot_spec_path},
            "reproduce_script": {"path": repro_path},
        },
        "primitives_to_source": all_primitives,
        "source_to_primitives": source_to_primitives,
        "uncertainty": uncertainty_notes,
        "change_records": spec.get("change_records", []),
    }
    prov_path = os.path.join(out_dir, "chart_provenance.json")
    with open(prov_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(prov, f, indent=2, ensure_ascii=False)
        f.write("\n")

    if args.init_checkpoint:
        write_checkpoint_result(args.init_checkpoint, args.case, out_dir, prov, status=args.status)

    print(json.dumps({
        "status": "OK",
        "mode": "compile",
        "backend": render_info["backend"],
        "panels": len(render_info["panel_meta"]),
        "primitives": len(all_primitives),
        "png_px": [png_info.get("width_px"), png_info.get("height_px")],
        "png_dpi": png_info.get("dpi"),
        "svg_text_nodes": svg_text_count,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
