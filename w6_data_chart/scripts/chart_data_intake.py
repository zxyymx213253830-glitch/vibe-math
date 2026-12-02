#!/usr/bin/env python3
"""Script 1: Deterministic multi-format scientific chart data intake & environment profiler.

Reads /input/case.json, /input/task.md, and all tabular/JSON/XLSX/Markdown/PDF/SVG/Python
sources under --input-dir, then emits:
  - <out-dir>/chart_data_index.json (complete profiled source index + SHA-256 + row locators)
  - <out-dir>/case_brief.json       (concise agent brief + normalized output_contract + alerts)

Python 3.8+ standard library baseline; lazily uses pymupdf/pypdf/matplotlib if installed.
"""

import argparse
import ast
import csv
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

# Two-tailed Student-t critical values for 95% CI (alpha = 0.05) indexed by df = 1..30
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
HEX_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")

LATIN_FONT_CANDIDATES = [
    "Arial", "Helvetica", "Liberation Sans", "DejaVu Sans", "Nimbus Sans", "Calibri",
]
CJK_FONT_CANDIDATES = [
    "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
    "WenQuanYi Zen Hei", "WenQuanYi Micro Hei",
    "Microsoft YaHei", "PingFang SC", "SimHei", "SimSun", "Droid Sans Fallback",
]


def t_crit_95(df):
    if df <= 0:
        return 0.0
    if df in _T_CRIT_95:
        return _T_CRIT_95[df]
    # Cornish-Fisher approximation for df > 30 (accurate to < 1e-4)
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
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def parse_float(val):
    if val is None:
        return None, "missing"
    if isinstance(val, bool):
        return None, "text"
    if isinstance(val, (int, float)):
        f = float(val)
        if math.isnan(f):
            return None, "nan"
        if math.isinf(f):
            return None, "inf"
        return f, "ok"
    s = str(val).strip()
    if s.lower() in MISSING_TOKENS:
        return None, "missing"
    s_clean = s.replace(",", "")
    if s_clean.endswith("%"):
        try:
            return float(s_clean[:-1]), "percent"
        except ValueError:
            return None, "text"
    try:
        f = float(s_clean)
        if math.isnan(f):
            return None, "nan"
        if math.isinf(f):
            return None, "inf"
        return f, "ok"
    except ValueError:
        return None, "text"


def extract_unit_from_header(header):
    """Extract physical/scientific unit from column headers such as 'Conc (uM)' or 'Temp [C]'."""
    h = str(header).strip()
    for pat in (
        r"^(.*?)\s*\(([^()]{1,24})\)\s*$",
        r"^(.*?)\s*\[([^\[\]]{1,24})\]\s*$",
        r"^(.*?)\s*（([^（）]{1,24})）\s*$",
        r"^(.*?)\s*,\s*([A-Za-z%°℃μµ/0-9^._-]{1,16})\s*$",
    ):
        m = re.match(pat, h)
        if m:
            base = m.group(1).strip()
            unit = m.group(2).strip()
            if base and unit and not unit.lower().startswith(("n=", "id", "group")):
                return base, unit
    return h, ""


def percentile_sorted(sorted_vals, p):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def compute_numeric_stats(vals):
    n = len(vals)
    if n == 0:
        return {
            "n": 0, "mean": None, "sd": None, "sem": None, "ci95_half": None,
            "median": None, "q1": None, "q3": None, "iqr": None, "min": None, "max": None,
        }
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
        "mean": round(mean_v, 6),
        "sd": round(sd_v, 6),
        "sem": round(sem_v, 6),
        "ci95_half": round(ci95_v, 6),
        "median": round(med, 6),
        "q1": round(q1, 6),
        "q3": round(q3, 6),
        "iqr": round(q3 - q1, 6),
        "min": round(svals[0], 6),
        "max": round(svals[-1], 6),
    }


def _col_letters_to_idx(letters):
    idx = 0
    for ch in letters:
        if "A" <= ch.upper() <= "Z":
            idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def parse_xlsx_stdlib(path):
    """Parse .xlsx workbooks using Python stdlib zipfile + ElementTree (no openpyxl needed)."""
    tables = []
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        shared_strings = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = []
                    for t in si.iter():
                        if t.tag.endswith("}t") or t.tag == "t":
                            if t.text:
                                parts.append(t.text)
                    shared_strings.append("".join(parts))

        sheet_targets = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid_to_target = {}
            for rel in rels_root.iter():
                if rel.tag.endswith("}Relationship") or rel.tag == "Relationship":
                    rid = rel.attrib.get("Id")
                    tgt = rel.attrib.get("Target", "").lstrip("/")
                    if tgt and not tgt.startswith("xl/"):
                        tgt = "xl/" + tgt
                    if rid:
                        rid_to_target[rid] = tgt
            for sh in wb_root.iter():
                if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                    sname = sh.attrib.get("name", "Sheet")
                    rid = None
                    for k, v in sh.attrib.items():
                        if k.endswith("}id") or k == "r:id":
                            rid = v
                    if rid and rid in rid_to_target:
                        sheet_targets.append((sname, rid_to_target[rid]))
        if not sheet_targets:
            for nm in sorted(names):
                if re.match(r"xl/worksheets/sheet\d+\.xml$", nm):
                    sheet_targets.append((os.path.basename(nm), nm))

        for sname, spath in sheet_targets:
            if spath not in names:
                continue
            sroot = ET.fromstring(zf.read(spath))
            rows_raw = []
            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                rnum = int(row_el.attrib.get("r", len(rows_raw) + 1))
                row_map = {}
                max_c = -1
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    m_col = re.match(r"([A-Za-z]+)", ref)
                    c_idx = _col_letters_to_idx(m_col.group(1)) if m_col else (max_c + 1)
                    max_c = max(max_c, c_idx)
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        parts = [t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t"]
                        val = "".join(parts)
                    else:
                        v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                try:
                                    val = shared_strings[int(v_el.text)]
                                except (ValueError, IndexError):
                                    val = v_el.text
                            else:
                                val = v_el.text
                    row_map[c_idx] = val
                if max_c >= 0:
                    row_list = [row_map.get(i, "") for i in range(max_c + 1)]
                    if any(str(x).strip() != "" for x in row_list):
                        rows_raw.append((rnum, row_list))
            if len(rows_raw) >= 2:
                header_row_num, headers = rows_raw[0]
                headers = [str(h).strip() or f"col_{i+1}" for i, h in enumerate(headers)]
                records = []
                for rnum, rvals in rows_raw[1:]:
                    padded = rvals + [""] * max(0, len(headers) - len(rvals))
                    records.append((rnum, dict(zip(headers, padded[: len(headers)]))))
                tables.append({
                    "sheet": sname,
                    "header_row": header_row_num,
                    "headers": headers,
                    "records": records,
                })
    return tables


def parse_delimited_table(path, default_delim=None):
    text, enc = read_text_safely(path)
    lines = text.splitlines()
    if not lines:
        return None, enc
    if default_delim is None:
        sample = "\n".join(lines[:10])
        counts = {d: sample.count(d) for d in ("\t", ",", ";")}
        delim = max(counts, key=counts.get)
        if counts[delim] == 0:
            delim = ","
    else:
        delim = default_delim
    reader = csv.reader(lines, delimiter=delim)
    rows = list(reader)
    if not rows:
        return None, enc
    headers = [h.strip() or f"col_{i+1}" for i, h in enumerate(rows[0])]
    records = []
    for idx, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        padded = row + [""] * max(0, len(headers) - len(row))
        records.append((idx, dict(zip(headers, padded[: len(headers)]))))
    return {"sheet": None, "header_row": 1, "headers": headers, "records": records, "delimiter": delim}, enc


def parse_json_tables(path):
    text, enc = read_text_safely(path)
    ext = os.path.splitext(path)[1].lower()
    tables = []
    raw_obj = None
    if ext == ".jsonl":
        recs = []
        headers = []
        seen = set()
        for idx, line in enumerate(text.splitlines(), start=1):
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if isinstance(obj, dict):
                for k in obj.keys():
                    if k not in seen:
                        seen.add(k)
                        headers.append(str(k))
                recs.append((idx, {str(k): v for k, v in obj.items()}))
        if recs:
            tables.append({"sheet": "jsonl", "header_row": 0, "headers": headers, "records": recs})
        return tables, None, enc

    raw_obj = json.loads(text)

    def _extract_list_of_dicts(lst, key_name):
        if not (isinstance(lst, list) and lst and all(isinstance(x, dict) for x in lst[:20])):
            return
        headers = []
        seen = set()
        recs = []
        for idx, item in enumerate(lst, start=1):
            if not isinstance(item, dict):
                continue
            flat = {}
            for k, v in item.items():
                if isinstance(v, (dict, list)):
                    continue
                sk = str(k)
                flat[sk] = v
                if sk not in seen:
                    seen.add(sk)
                    headers.append(sk)
            if flat:
                recs.append((idx, flat))
        if headers and recs:
            tables.append({"sheet": key_name, "header_row": 0, "headers": headers, "records": recs})

    if isinstance(raw_obj, list):
        _extract_list_of_dicts(raw_obj, "root")
    elif isinstance(raw_obj, dict):
        for k, v in raw_obj.items():
            if isinstance(v, list):
                _extract_list_of_dicts(v, str(k))
            elif isinstance(v, dict):
                for k2, v2 in v.items():
                    if isinstance(v2, list):
                        _extract_list_of_dicts(v2, f"{k}.{k2}")
    return tables, raw_obj, enc


def parse_markdown_tables(path):
    text, enc = read_text_safely(path)
    lines = text.splitlines()
    tables = []
    i = 0
    t_idx = 0
    while i < len(lines) - 1:
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in line and re.match(r"^\|?[\s:-]+\|[\s|:-]+$", nxt):
            headers = [c.strip() for c in line.strip("|").split("|")]
            header_line = i + 1
            recs = []
            j = i + 2
            while j < len(lines) and "|" in lines[j].strip():
                cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                padded = cells + [""] * max(0, len(headers) - len(cells))
                recs.append((j + 1, dict(zip(headers, padded[: len(headers)]))))
                j += 1
            if headers and recs:
                t_idx += 1
                tables.append({
                    "sheet": f"md_table_{t_idx}",
                    "header_row": header_line,
                    "headers": headers,
                    "records": recs,
                })
            i = j
        else:
            i += 1
    return tables, text, enc


def profile_table(rel_path, table_dict):
    headers = table_dict["headers"]
    records = table_dict["records"]
    sheet = table_dict.get("sheet")
    col_profiles = []
    numeric_cols = []
    categorical_cols = []
    warnings = []
    has_cjk = any(CJK_RE.search(h) for h in headers)

    for c_idx, h in enumerate(headers, start=1):
        base_name, unit = extract_unit_from_header(h)
        num_vals = []
        raw_texts = []
        missing_rows = []
        nan_rows = []
        inf_rows = []
        percent_count = 0
        for rnum, rec in records:
            v = rec.get(h, "")
            if isinstance(v, str) and CJK_RE.search(v):
                has_cjk = True
            fval, status = parse_float(v)
            if status == "ok":
                num_vals.append(fval)
            elif status == "percent":
                num_vals.append(fval)
                percent_count += 1
            elif status == "missing":
                missing_rows.append(rnum)
            elif status == "nan":
                nan_rows.append(rnum)
            elif status == "inf":
                inf_rows.append(rnum)
            else:
                raw_texts.append(str(v).strip())

        non_missing = len(num_vals) + len(raw_texts)
        is_numeric = non_missing > 0 and (len(num_vals) / non_missing >= 0.85)
        if is_numeric:
            if percent_count > 0 and not unit:
                unit = "%"
            stats = compute_numeric_stats(num_vals)
            pos_vals = [x for x in num_vals if x > 0]
            mag_orders = 0.0
            if len(pos_vals) >= 2:
                mn_p, mx_p = min(pos_vals), max(pos_vals)
                if mn_p > 0:
                    mag_orders = round(math.log10(mx_p / mn_p), 3)
            neg_count = sum(1 for x in num_vals if x < 0)
            zero_count = sum(1 for x in num_vals if x == 0)
            col_kind = "numeric"
            if h.lower() in ("id", "row_id", "sample_id", "replicate", "rep"):
                col_kind = "identifier"
            else:
                numeric_cols.append(h)
            if missing_rows or nan_rows or inf_rows:
                warnings.append(
                    f"{rel_path} column '{h}' has {len(missing_rows)} missing, {len(nan_rows)} NaN, {len(inf_rows)} Inf values."
                )
            if mag_orders >= 3.0:
                warnings.append(
                    f"{rel_path} column '{h}' spans {mag_orders} orders of magnitude; evaluate log scale."
                )
            col_profiles.append({
                "column": h,
                "col_index": c_idx,
                "base_name": base_name,
                "unit": unit,
                "kind": col_kind,
                "n_valid": len(num_vals),
                "missing_count": len(missing_rows),
                "missing_rows": missing_rows[:25],
                "nan_count": len(nan_rows),
                "nan_rows": nan_rows[:25],
                "inf_count": len(inf_rows),
                "negative_count": neg_count,
                "zero_count": zero_count,
                "magnitude_orders": mag_orders,
                "stats": stats,
            })
        else:
            unique_vals = []
            seen_u = set()
            for rnum, rec in records:
                sv = str(rec.get(h, "")).strip()
                if sv.lower() in MISSING_TOKENS:
                    continue
                if sv not in seen_u:
                    seen_u.add(sv)
                    unique_vals.append(sv)
            max_len = max((len(u) for u in unique_vals), default=0)
            col_kind = "categorical" if 1 <= len(unique_vals) <= max(20, int(0.6 * max(len(records), 1))) else "identifier"
            if col_kind == "categorical":
                categorical_cols.append(h)
            if max_len > 24:
                warnings.append(
                    f"{rel_path} column '{h}' has long category label ({max_len} chars); rotate ticks or wrap labels."
                )
            col_profiles.append({
                "column": h,
                "col_index": c_idx,
                "base_name": base_name,
                "unit": unit,
                "kind": col_kind,
                "n_valid": non_missing,
                "missing_count": len(missing_rows),
                "unique_count": len(unique_vals),
                "unique_values": unique_vals[:50],
                "max_label_len": max_len,
            })

    # Per-group statistics with exact source row locators
    group_summaries = []
    cat_for_group = categorical_cols[:3]
    num_for_group = numeric_cols[:6]

    # Single-factor groups
    for ccol in cat_for_group:
        for ncol in num_for_group:
            buckets = {}
            order = []
            for rnum, rec in records:
                g = str(rec.get(ccol, "")).strip()
                if g.lower() in MISSING_TOKENS:
                    continue
                fv, st = parse_float(rec.get(ncol, ""))
                if st not in ("ok", "percent"):
                    continue
                if g not in buckets:
                    buckets[g] = {"vals": [], "rows": []}
                    order.append(g)
                buckets[g]["vals"].append(fv)
                buckets[g]["rows"].append(rnum)
            if buckets:
                groups_out = []
                for g in order:
                    st_dict = compute_numeric_stats(buckets[g]["vals"])
                    st_dict["group"] = g
                    st_dict["source_rows"] = buckets[g]["rows"]
                    groups_out.append(st_dict)
                group_summaries.append({
                    "group_cols": [ccol],
                    "value_col": ncol,
                    "groups": groups_out,
                })

    # Two-factor groups (e.g., Condition x Group or Time x Treatment)
    if len(cat_for_group) >= 2:
        c1, c2 = cat_for_group[0], cat_for_group[1]
        for ncol in num_for_group[:4]:
            buckets = {}
            order = []
            for rnum, rec in records:
                g1 = str(rec.get(c1, "")).strip()
                g2 = str(rec.get(c2, "")).strip()
                if g1.lower() in MISSING_TOKENS or g2.lower() in MISSING_TOKENS:
                    continue
                fv, st = parse_float(rec.get(ncol, ""))
                if st not in ("ok", "percent"):
                    continue
                key = (g1, g2)
                if key not in buckets:
                    buckets[key] = {"vals": [], "rows": []}
                    order.append(key)
                buckets[key]["vals"].append(fv)
                buckets[key]["rows"].append(rnum)
            if buckets and len(order) <= 60:
                groups_out = []
                for g1, g2 in order:
                    st_dict = compute_numeric_stats(buckets[(g1, g2)]["vals"])
                    st_dict["group"] = {c1: g1, c2: g2}
                    st_dict["source_rows"] = buckets[(g1, g2)]["rows"]
                    groups_out.append(st_dict)
                group_summaries.append({
                    "group_cols": [c1, c2],
                    "value_col": ncol,
                    "groups": groups_out,
                })

    # Also detect numeric x-axis (e.g. Time_h, Dose) x categorical hue x numeric y
    time_like = [c for c in numeric_cols if re.search(r"(time|hour|day|min|sec|dose|conc|temp|wavelength|freq|step|epoch)", c, re.I)]
    if time_like and cat_for_group:
        tcol = time_like[0]
        hcol = cat_for_group[0]
        for ncol in [c for c in num_for_group if c != tcol][:3]:
            buckets = {}
            order = []
            for rnum, rec in records:
                tv, tst = parse_float(rec.get(tcol, ""))
                hv = str(rec.get(hcol, "")).strip()
                yv, yst = parse_float(rec.get(ncol, ""))
                if tst not in ("ok", "percent") or yst not in ("ok", "percent") or hv.lower() in MISSING_TOKENS:
                    continue
                key = (hv, tv)
                if key not in buckets:
                    buckets[key] = {"vals": [], "rows": []}
                    order.append(key)
                buckets[key]["vals"].append(yv)
                buckets[key]["rows"].append(rnum)
            if buckets and len(order) <= 120:
                groups_out = []
                for hv, tv in sorted(order, key=lambda x: (x[0], x[1])):
                    st_dict = compute_numeric_stats(buckets[(hv, tv)]["vals"])
                    st_dict["group"] = {hcol: hv, tcol: tv}
                    st_dict["source_rows"] = buckets[(hv, tv)]["rows"]
                    groups_out.append(st_dict)
                group_summaries.append({
                    "group_cols": [hcol, tcol],
                    "value_col": ncol,
                    "groups": groups_out,
                })

    row_nums = [r for r, _ in records]
    return {
        "source_file": rel_path,
        "sheet": sheet,
        "header_row": table_dict.get("header_row", 1),
        "n_rows": len(records),
        "row_range": [min(row_nums), max(row_nums)] if row_nums else [],
        "columns": headers,
        "numeric_columns": numeric_cols,
        "categorical_columns": categorical_cols,
        "has_cjk": has_cjk,
        "column_profiles": col_profiles,
        "group_summaries": group_summaries,
        "warnings": warnings,
    }


def extract_pdf_summary(path, rel_path):
    """Extract PDF text via pymupdf -> pypdf -> pdftotext fallback chain."""
    pages = []
    backend = "none"
    error = None

    try:
        import pymupdf
        doc = pymupdf.open(path)
        for idx, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            pages.append({"page": idx, "chars": len(txt), "preview": txt[:600]})
        doc.close()
        backend = "pymupdf"
    except Exception:
        try:
            from pypdf import PdfReader
            reader = PdfReader(path)
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({"page": idx, "chars": len(txt), "preview": txt[:600]})
            backend = "pypdf"
        except Exception:
            if shutil.which("pdftotext"):
                try:
                    out = subprocess.check_output(
                        ["pdftotext", "-layout", path, "-"],
                        stderr=subprocess.DEVNULL,
                        timeout=30,
                    ).decode("utf-8", errors="replace")
                    for idx, chunk in enumerate(out.split("\f"), start=1):
                        if chunk.strip() or idx == 1:
                            pages.append({"page": idx, "chars": len(chunk), "preview": chunk[:600]})
                    backend = "pdftotext"
                except Exception as exc:
                    error = str(exc)
            else:
                error = "No PDF text extraction backend installed (pymupdf/pypdf/pdftotext)"

    total_chars = sum(p["chars"] for p in pages)
    full_preview = "\n".join(p["preview"] for p in pages)
    fig_mentions = sorted(set(re.findall(r"(?:Figure|Fig\.|图)\s*\d+[A-Za-z]?", full_preview)))
    status = "ok" if total_chars > 0 else "[UNREADABLE]"
    return {
        "source_file": rel_path,
        "backend": backend,
        "status": status,
        "page_count": len(pages),
        "total_chars": total_chars,
        "figure_mentions": fig_mentions[:30],
        "has_cjk": bool(CJK_RE.search(full_preview)),
        "pages": pages[:25],
        "error": error,
    }


def profile_svg_file(path, rel_path):
    """Inventory an existing SVG file for source-preserving surgical editing."""
    text, _ = read_text_safely(path)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return {"source_file": rel_path, "valid_xml": False, "error": str(exc)}

    layers = []
    texts = []
    counts = {"rect": 0, "circle": 0, "ellipse": 0, "line": 0, "path": 0, "polygon": 0, "polyline": 0, "text": 0}
    colors = set()

    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in counts:
            counts[tag] += 1
        if tag == "g":
            gid = el.attrib.get("id")
            if gid:
                layers.append(gid)
        if tag == "text":
            tcontent = "".join(el.itertext()).strip()
            texts.append({
                "id": el.attrib.get("id", ""),
                "text": tcontent,
                "x": el.attrib.get("x", ""),
                "y": el.attrib.get("y", ""),
                "font_size": el.attrib.get("font-size", ""),
                "fill": el.attrib.get("fill", ""),
            })
        for attr in ("fill", "stroke", "style"):
            val = el.attrib.get(attr, "")
            for m in HEX_COLOR_RE.findall(val):
                colors.add(m.upper())

    outlined_warning = counts["text"] == 0 and counts["path"] > 20
    return {
        "source_file": rel_path,
        "valid_xml": True,
        "width": root.attrib.get("width", ""),
        "height": root.attrib.get("height", ""),
        "viewBox": root.attrib.get("viewBox", ""),
        "layers": layers[:80],
        "primitive_counts": counts,
        "editable_text_count": counts["text"],
        "outlined_text_suspected": outlined_warning,
        "has_cjk": bool(CJK_RE.search(text)),
        "colors": sorted(colors)[:40],
        "text_samples": texts[:60],
    }


def profile_python_script(path, rel_path):
    text, _ = read_text_safely(path)
    imports = []
    file_refs = []
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value
                if re.search(r"\.(csv|tsv|xlsx|json|jsonl|svg|png|pdf)$", s, re.I):
                    file_refs.append(s)
    except SyntaxError:
        pass
    return {
        "source_file": rel_path,
        "imports": sorted(set(imports)),
        "file_references": sorted(set(file_refs))[:40],
        "colors": sorted(set(m.upper() for m in HEX_COLOR_RE.findall(text)))[:20],
        "line_count": len(text.splitlines()),
    }


def extract_scientific_entities(text):
    """Extract candidate scientific symbols (genes, units, species, compounds) conservatively."""
    if not text:
        return []
    entities = []
    seen = set()
    # Binomial species (e.g., Escherichia coli, Arabidopsis thaliana, Homo sapiens)
    for m in re.findall(r"\b([A-Z][a-z]{2,18}\s+[a-z]{3,18})\b", text):
        first = m.split()[0]
        if first in {"The", "This", "That", "For", "With", "From", "Figure", "Table", "Panel", "Data", "Error", "Mean", "Standard", "Control", "Group", "Sample", "Source", "Output", "Input"}:
            continue
        if m not in seen:
            seen.add(m)
            entities.append({"entity": m, "category": "candidate_species_or_phrase"})
    # Gene/protein symbols (e.g., TP53, BRCA1, IL-6, TNF-alpha, HIF-1a, mTOR)
    for m in re.findall(r"\b([A-Z]{2,5}[-]?\d+[A-Za-z]?|IL-\d+|TNF-[a-zA-Z]+|HIF-\d+[a-z]?|p53|mTOR|CRISPR)\b", text):
        if m not in seen and m not in {"UTF-8", "RGB", "CMYK", "DPI", "PNG", "SVG", "PDF", "CSV", "JSON", "CLI", "API", "SD", "SEM", "IQR", "CI95"}:
            seen.add(m)
            entities.append({"entity": m, "category": "candidate_bio_entity"})
    return entities[:50]


def normalize_output_contract(case_obj):
    """Extract required output_contract field names regardless of contract JSON schema shape."""
    if not isinstance(case_obj, dict):
        return [], {}
    raw_c = case_obj.get("output_contract")
    req = []
    if isinstance(raw_c, list):
        req = [str(x) for x in raw_c if isinstance(x, str)]
    elif isinstance(raw_c, dict):
        if isinstance(raw_c.get("required_fields"), list):
            req = [str(x) for x in raw_c["required_fields"]]
        elif isinstance(raw_c.get("required"), list):
            req = [str(x) for x in raw_c["required"]]
        elif isinstance(raw_c.get("fields"), dict):
            req = list(raw_c["fields"].keys())
        elif isinstance(raw_c.get("fields"), list):
            req = [str(x) for x in raw_c["fields"]]
        elif isinstance(raw_c.get("properties"), dict):
            req = list(raw_c["properties"].keys())
        else:
            req = [k for k in raw_c.keys() if k not in ("description", "version", "notes", "format")]
    return req, raw_c if isinstance(raw_c, (dict, list)) else {}


def probe_environment_and_fonts():
    py_mods = {}
    for mod in ("matplotlib", "numpy", "scipy", "pandas", "PIL", "pymupdf", "pypdf", "cairosvg"):
        try:
            m = __import__(mod)
            py_mods[mod] = getattr(m, "__version__", "installed")
        except Exception:
            py_mods[mod] = None

    cli_tools = {}
    for cmd in ("fc-list", "pdftotext", "pdftoppm", "rsvg-convert", "inkscape", "libreoffice", "tesseract"):
        cli_tools[cmd] = shutil.which(cmd) is not None

    installed_families = set()
    if cli_tools.get("fc-list"):
        try:
            out = subprocess.check_output(
                ["fc-list", ":", "family"], stderr=subprocess.DEVNULL, timeout=10
            ).decode("utf-8", errors="replace")
            for line in out.splitlines():
                for fam in line.split(","):
                    f = fam.strip()
                    if f:
                        installed_families.add(f)
        except Exception:
            pass

    if not installed_families and py_mods.get("matplotlib"):
        try:
            import matplotlib
            matplotlib.use("Agg")
            from matplotlib import font_manager
            for f in font_manager.fontManager.ttflist:
                if f.name:
                    installed_families.add(f.name)
        except Exception:
            pass

    fam_lower = {f.lower(): f for f in installed_families}
    rec_latin = next((fam_lower[c.lower()] for c in LATIN_FONT_CANDIDATES if c.lower() in fam_lower), "DejaVu Sans")
    rec_cjk = next((fam_lower[c.lower()] for c in CJK_FONT_CANDIDATES if c.lower() in fam_lower), None)

    return {
        "python_version": sys.version.split()[0],
        "python_packages": py_mods,
        "cli_tools": cli_tools,
        "recommended_latin_font": rec_latin,
        "recommended_cjk_font": rec_cjk,
        "cjk_ready": rec_cjk is not None,
        "font_count_discovered": len(installed_families),
    }


def recommend_charts(tables, svg_files, task_text):
    recs = []
    tlow = (task_text or "").lower()

    if svg_files and any(k in tlow for k in ("edit", "revise", "modify", "update", "编辑", "修改", "修正", "返修")):
        for s in svg_files:
            recs.append({
                "mode": "svg_source_edit",
                "source_file": s["source_file"],
                "chart_type": "svg_surgical_edit",
                "reason": "Existing SVG figure + revision cues detected; preserve untouched layers via --edit-svg.",
            })

    for tbl in tables:
        nums = tbl["numeric_columns"]
        cats = tbl["categorical_columns"]
        src = tbl["source_file"]
        sheet = tbl.get("sheet")
        time_cols = [c for c in nums if re.search(r"(time|hour|day|min|sec|dose|conc|temp|wavelength|step|epoch)", c, re.I)]
        non_time_nums = [c for c in nums if c not in time_cols]

        if time_cols and non_time_nums:
            recs.append({
                "mode": "generate",
                "source_file": src,
                "sheet": sheet,
                "chart_type": "line_with_error_band",
                "suggested_mapping": {
                    "x_col": time_cols[0],
                    "y_col": non_time_nums[0],
                    "hue_col": cats[0] if cats else None,
                    "error_type": "CI95",
                },
                "reason": f"Numeric progression axis '{time_cols[0]}' with quantitative response '{non_time_nums[0]}'.",
            })
        elif cats and nums:
            # Check replicate count to decide bar+points vs box+strip
            max_group_n = 0
            for gs in tbl.get("group_summaries", []):
                for g in gs.get("groups", []):
                    max_group_n = max(max_group_n, g.get("n", 0))
            ctype = "box_strip" if max_group_n >= 15 else "grouped_bar_with_points"
            recs.append({
                "mode": "generate",
                "source_file": src,
                "sheet": sheet,
                "chart_type": ctype,
                "suggested_mapping": {
                    "x_col": cats[0],
                    "y_col": nums[0],
                    "hue_col": cats[1] if len(cats) >= 2 else None,
                    "error_type": "IQR" if ctype == "box_strip" else "SD",
                },
                "reason": f"Categorical grouping '{cats[0]}' with quantitative measure '{nums[0]}' (max group n={max_group_n}).",
            })
        elif len(nums) >= 3 and any(k in tlow for k in ("heatmap", "matrix", "correlation", "热图")):
            recs.append({
                "mode": "generate",
                "source_file": src,
                "sheet": sheet,
                "chart_type": "heatmap",
                "suggested_mapping": {"y_cols": nums[:10]},
                "reason": "Multi-column numeric matrix with heatmap cue.",
            })
        elif len(nums) >= 2:
            recs.append({
                "mode": "generate",
                "source_file": src,
                "sheet": sheet,
                "chart_type": "scatter_regression",
                "suggested_mapping": {"x_col": nums[0], "y_col": nums[1], "hue_col": cats[0] if cats else None},
                "reason": f"Two quantitative variables '{nums[0]}' and '{nums[1]}' suited for scatter + OLS regression.",
            })

    if len([r for r in recs if r["mode"] == "generate"]) >= 2:
        recs.insert(0, {
            "mode": "generate_composite",
            "chart_type": "multi_panel",
            "panel_count": min(len([r for r in recs if r["mode"] == "generate"]), 4),
            "reason": "Multiple data tables/series detected; recommend aligned multi-panel (a)/(b) publication layout.",
        })
    return recs


def detect_journal_preset_hint(task_text):
    t = (task_text or "").lower()
    if "nature" in t:
        return "nature_single" if "single" in t or "单栏" in t else "nature_double"
    if "science" in t:
        return "science_single" if "single" in t or "单栏" in t else "science_double"
    if "cell" in t:
        return "cell_single" if "single" in t or "单栏" in t else "cell_double"
    if "ieee" in t:
        return "ieee_column" if "single" in t or "单栏" in t else "ieee_double"
    if "slide" in t or "ppt" in t or "汇报" in t or "presentation" in t:
        return "presentation_wide"
    return "nature_double"


def main():
    ap = argparse.ArgumentParser(description="Profile /input scientific data, scripts, SVGs, PDFs, and fonts.")
    ap.add_argument("--input-dir", required=True, help="Directory containing /input/case.json, task.md, and source files")
    ap.add_argument("--out-dir", required=True, help="Scratch working directory (e.g., /app/work)")
    ap.add_argument("--case", default=None, help="Optional explicit path to case.json")
    ap.add_argument("--task", default=None, help="Optional explicit path to task.md")
    args = ap.parse_args()

    in_dir = os.path.abspath(args.input_dir)
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)

    case_path = args.case or os.path.join(in_dir, "case.json")
    task_path = args.task or os.path.join(in_dir, "task.md")

    case_obj = {}
    if os.path.isfile(case_path):
        txt, _ = read_text_safely(case_path)
        try:
            case_obj = json.loads(txt)
        except json.JSONDecodeError as exc:
            case_obj = {"_parse_error": str(exc)}

    task_text = ""
    if os.path.isfile(task_path):
        task_text, _ = read_text_safely(task_path)

    req_fields, raw_contract = normalize_output_contract(case_obj)
    case_id = case_obj.get("case_id", "[MISSING_CASE_ID]")

    file_inventory = []
    tables = []
    pdf_sources = []
    svg_files = []
    plot_scripts = []
    json_workorders = []
    warnings = []
    all_text_for_entities = [task_text]

    for dirpath, dirnames, filenames in os.walk(in_dir):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, in_dir).replace("\\", "/")
            ext = os.path.splitext(fn)[1].lower()
            size = os.path.getsize(full)
            digest = sha256_file(full)

            kind = "other"
            if os.path.abspath(full) == os.path.abspath(case_path):
                kind = "case_manifest"
            elif os.path.abspath(full) == os.path.abspath(task_path):
                kind = "task_spec"
            elif ext in (".csv", ".tsv", ".xlsx"):
                kind = "table"
            elif ext in (".json", ".jsonl"):
                kind = "json_data"
            elif ext == ".pdf":
                kind = "pdf_source"
            elif ext == ".svg":
                kind = "svg_figure"
            elif ext == ".py":
                kind = "plot_script"
            elif ext in (".md", ".txt"):
                kind = "text_doc"
            elif ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff"):
                kind = "image_ref"

            file_inventory.append({
                "rel_path": rel,
                "abs_path": full,
                "ext": ext,
                "kind": kind,
                "size_bytes": size,
                "sha256": digest,
            })

            try:
                if ext in (".csv", ".tsv"):
                    td, _ = parse_delimited_table(full, default_delim="\t" if ext == ".tsv" else None)
                    if td and td["records"]:
                        prof = profile_table(rel, td)
                        tables.append(prof)
                        warnings.extend(prof["warnings"])
                elif ext == ".xlsx":
                    for td in parse_xlsx_stdlib(full):
                        prof = profile_table(rel, td)
                        tables.append(prof)
                        warnings.extend(prof["warnings"])
                elif ext in (".json", ".jsonl") and kind != "case_manifest":
                    jtables, raw_obj, _ = parse_json_tables(full)
                    for td in jtables:
                        prof = profile_table(rel, td)
                        tables.append(prof)
                        warnings.extend(prof["warnings"])
                    if isinstance(raw_obj, dict) and not jtables:
                        json_workorders.append({"source_file": rel, "keys": list(raw_obj.keys())[:40], "content": raw_obj})
                elif ext in (".md", ".txt") and kind != "task_spec":
                    mtables, mtxt, _ = parse_markdown_tables(full)
                    all_text_for_entities.append(mtxt[:20000])
                    for td in mtables:
                        prof = profile_table(rel, td)
                        tables.append(prof)
                        warnings.extend(prof["warnings"])
                elif ext == ".pdf":
                    ps = extract_pdf_summary(full, rel)
                    pdf_sources.append(ps)
                    for p in ps.get("pages", [])[:5]:
                        all_text_for_entities.append(p.get("preview", ""))
                    if ps["status"] == "[UNREADABLE]":
                        warnings.append(f"PDF '{rel}' yielded 0 extractable characters ([UNREADABLE]); OCR/visual check needed.")
                elif ext == ".svg":
                    sp = profile_svg_file(full, rel)
                    svg_files.append(sp)
                    if sp.get("outlined_text_suspected"):
                        warnings.append(f"Existing SVG '{rel}' has 0 <text> nodes and {sp['primitive_counts']['path']} paths (outlined text).")
                elif ext == ".py":
                    plot_scripts.append(profile_python_script(full, rel))
            except Exception as exc:
                warnings.append(f"Failed to parse '{rel}': {exc}")

    # Also inspect task.md for embedded markdown tables!
    if os.path.isfile(task_path):
        mtables, _, _ = parse_markdown_tables(task_path)
        for td in mtables:
            prof = profile_table(os.path.relpath(task_path, in_dir).replace("\\", "/"), td)
            tables.append(prof)
            warnings.extend(prof["warnings"])

    env = probe_environment_and_fonts()
    has_cjk = bool(CJK_RE.search(task_text)) or any(t.get("has_cjk") for t in tables) or any(s.get("has_cjk") for s in svg_files)
    if has_cjk and not env["cjk_ready"]:
        warnings.append("CJK text detected in inputs but no standard CJK sans-serif font found; watch for missing glyphs.")

    entities = extract_scientific_entities("\n".join(all_text_for_entities))
    recs = recommend_charts(tables, svg_files, task_text)
    preset_hint = detect_journal_preset_hint(task_text)

    index_payload = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_dir": in_dir,
        "case_id": case_id,
        "output_contract_required_fields": req_fields,
        "output_contract_raw": raw_contract,
        "journal_preset_hint": preset_hint,
        "has_cjk_content": has_cjk,
        "environment": env,
        "files": file_inventory,
        "tables": tables,
        "pdf_sources": pdf_sources,
        "svg_files": svg_files,
        "plot_scripts": plot_scripts,
        "json_workorders": json_workorders,
        "candidate_scientific_entities": entities,
        "chart_recommendations": recs,
        "warnings": sorted(set(warnings)),
    }

    brief_payload = {
        "case_id": case_id,
        "output_contract_required_fields": req_fields,
        "journal_preset_hint": preset_hint,
        "has_cjk_content": has_cjk,
        "recommended_latin_font": env["recommended_latin_font"],
        "recommended_cjk_font": env["recommended_cjk_font"],
        "matplotlib_available": env["python_packages"].get("matplotlib") is not None,
        "file_counts": {
            "total": len(file_inventory),
            "tables": len(tables),
            "pdfs": len(pdf_sources),
            "svgs": len(svg_files),
            "plot_scripts": len(plot_scripts),
        },
        "table_summaries": [
            {
                "source_file": t["source_file"],
                "sheet": t["sheet"],
                "n_rows": t["n_rows"],
                "categorical_columns": t["categorical_columns"],
                "numeric_columns": t["numeric_columns"],
            }
            for t in tables
        ],
        "chart_recommendations": recs,
        "warnings": sorted(set(warnings)),
    }

    index_path = os.path.join(out_dir, "chart_data_index.json")
    brief_path = os.path.join(out_dir, "case_brief.json")
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index_payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(brief_payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(json.dumps({
        "status": "OK",
        "case_id": case_id,
        "index_path": index_path,
        "brief_path": brief_path,
        "tables": len(tables),
        "svgs": len(svg_files),
        "pdfs": len(pdf_sources),
        "recommendations": len(recs),
        "warnings": len(brief_payload["warnings"]),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
