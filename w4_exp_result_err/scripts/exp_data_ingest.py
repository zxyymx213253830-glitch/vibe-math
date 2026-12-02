#!/usr/bin/env python3
"""Script 1: Deterministic multi-format experimental data & protocol ingestor.

Reads /input/case.json, /input/task.md, and all experimental files under --input-dir
(CSV/TSV/DAT, multi-sheet XLSX via stdlib XML, JSON/JSONL, raw curve/trace collections,
MATLAB/Python/R/YAML scripts, instrument/QC logs, and PDF papers via graceful fallbacks)
to produce:
  - <out-dir>/exp_data_index.json  (complete locator-grounded index)
  - <out-dir>/case_brief.json      (compact agent summary for low-token execution)

Zero mandatory third-party dependencies (Python 3.8+ stdlib baseline).
Optional accelerators: fitz (PyMuPDF), pdfplumber, pypdf, pdftotext.
"""

import argparse
import csv
import hashlib
import io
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
from collections import defaultdict
from datetime import datetime, timezone

MISSING_TOKENS = {
    "", "na", "n/a", "nan", "null", "none", "-", "--", ".", "missing",
    "nd", "n.d.", "bdl", "lod", "loq", "blq", "inf", "-inf", "#n/a",
    "#na", "#value!", "#div/0!", "#ref!", "#name?", "#num!", "#null!",
}

EXCEL_ERROR_TOKENS = {"#n/a", "#value!", "#div/0!", "#ref!", "#name?", "#num!", "#null!"}

CONTROL_NEG_PATTERNS = re.compile(
    r"(?:^|[\s_\-/(\[])(?:blank|neg(?:ative)?|vehicle|dmso|pbs|water|buffer|sham|"
    r"untreated|no[_\s-]?drug|media[_\s-]?only|empty|baseline|ctrl[_\s-]?neg|"
    r"control[_\s-]?neg|空白|阴性|阴性对照|空白对照|溶剂对照|基线)(?:$|[\s_\-/)\]\d])",
    re.I,
)
CONTROL_POS_PATTERNS = re.compile(
    r"(?:^|[\s_\-/(\[])(?:pos(?:itive)?|std|standard|cal(?:ib(?:ration)?)?|qc|"
    r"ref(?:erence)?|ctrl[_\s-]?pos|control[_\s-]?pos|spike|verified|"
    r"阳性|阳性对照|标品|标准品|质控|参考对照)(?:$|[\s_\-/)\]\d])",
    re.I,
)
CONTROL_GENERIC_PATTERNS = re.compile(
    r"(?:^|[\s_\-/(\[])(?:ctrl|control|对照|对照组)(?:$|[\s_\-/)\]\d])",
    re.I,
)

COL_ROLE_PATTERNS = [
    ("control_flag", re.compile(r"(?:^|_)(?:control|ctrl|is_control|qc_type|sample_type|role|对照)(?:$|_)", re.I)),
    ("sample_id", re.compile(r"(?:^|_)(?:sample|specimen|subject|patient|well_id|run_id|trace_id|file|id|name|编号|样本|样品)(?:$|_)", re.I)),
    ("batch_lot", re.compile(r"(?:^|_)(?:batch|lot|plate|day|session|cohort|block|run_group|lab|site|批次|批号|板号)(?:$|_)", re.I)),
    ("operator", re.compile(r"(?:^|_)(?:operator|analyst|technician|user|experimenter|instrument|machine|device|操作员|仪器|设备)(?:$|_)", re.I)),
    ("channel_well", re.compile(r"(?:^|_)(?:channel|ch|well|row_col|lane|sensor|probe|port|position|slot|通道|孔位)(?:$|_)", re.I)),
    ("run_order_time", re.compile(r"(?:^|_)(?:order|seq|sequence|run_order|injection|timestamp|time|datetime|date|elapsed|cycle|step|hour|min|minute|sec|second|时间|序号|顺序)(?:$|_)", re.I)),
    ("split_fold", re.compile(r"(?:^|_)(?:split|fold|cv|seed|repeat|rep|replicate|trial|iteration|epoch|折|划分|重复)(?:$|_)", re.I)),
    ("estimator_model", re.compile(r"(?:^|_)(?:estimator|model|method|algorithm|classifier|regressor|pipeline|variant|模型|方法|算法)(?:$|_)", re.I)),
    ("group_condition", re.compile(r"(?:^|_)(?:group|condition|treatment|arm|dose|conc_level|class|label|category|species|strain|formulation|temp|temperature|ph|组别|条件|处理|分组|剂量)(?:$|_)", re.I)),
    ("unit_col", re.compile(r"(?:^|_)(?:unit|units|单位)(?:$|_)", re.I)),
    ("status_note", re.compile(r"(?:^|_)(?:note|notes|comment|comments|remark|flag|status|warning|error|qc_status|备注|状态)(?:$|_)", re.I)),
]

UNIT_IN_HEADER_RE = re.compile(r"[\(\[]([^()\[\]]{1,24})[\)\]]\s*$")
UNIT_SUFFIX_RE = re.compile(
    r"(?:_|/|\s)(%|pct|percent|mg/l|mg/ml|ug/ml|ng/ml|umol/l|mmol/l|mol/l|mm|cm|m|um|nm|"
    r"ms|s|sec|min|h|hr|hz|khz|n|kn|mn|pa|kpa|mpa|gpa|mv|v|ma|a|w|mw|j|kj|c|k|degc|g|mg|ug|kg|"
    r"au|od|rfu|rlu|cfu|ppm|ppb)$",
    re.I,
)

LOG_EVENT_RE = re.compile(
    r"\b(?:warn(?:ing)?|error|fail(?:ed|ure)?|fault|alarm|abort|calibrat\w*|drift|"
    r"saturat\w*|clip(?:ped|ping)?|overflow|overrange|underflow|contaminat\w*|carryover|"
    r"batch|lot|operator|reagent|blank|control|qc|threshold|cutoff|unit|outlier|exclude|"
    r"discard|repeat|rerun|sensor|zero(?:ing)?|drift|temp(?:erature)?|humidity)\b|"
    r"(?:警告|错误|失败|故障|校准|漂移|饱和|超量程|污染|批次|批号|对照|空白|质控|阈值|单位|异常|剔除)",
    re.I,
)

CODE_PARAM_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;\n#]{1,120})"
)

PDF_SIGNAL_RE = re.compile(
    r"\b(?:method|protocol|control|blank|standard|calibrat|replicate|batch|threshold|cutoff|"
    r"criterion|criteria|limit|unit|mg/ml|ug/ml|%|p\s*[<>=]|anova|t-test|mann-whitney|"
    r"kruskal|iqr|mad|outlier|deviation|cv|rsd|recovery|dissolution|bending|force|strain|"
    r"stress|accuracy|f1|split|estimator|cross-validation|significance)\b|"
    r"(?:方法|对照|空白|标准品|校准|重复|批次|阈值|判定|单位|异常|回收率|溶出|弯曲|精度)",
    re.I,
)


def sha256_short(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def read_text_with_fallback(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def try_float(val):
    if val is None:
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    low = s.lower()
    if low in MISSING_TOKENS:
        return None
    # Strip trailing percent sign only if caller tracks percent separately; keep raw check strict
    s_clean = s.replace(",", "")
    if s_clean.endswith("%"):
        try:
            v = float(s_clean[:-1].strip())
            return None if (math.isnan(v) or math.isinf(v)) else v
        except ValueError:
            return None
    try:
        v = float(s_clean)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def col_letters_to_index(letters):
    idx = 0
    for ch in letters.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def index_to_col_letters(idx):
    out = []
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def extract_unit_from_header(header):
    h = str(header or "").strip()
    if not h:
        return None
    m = UNIT_IN_HEADER_RE.search(h)
    if m:
        cand = m.group(1).strip()
        if cand and len(cand) <= 20:
            return cand
    m2 = UNIT_SUFFIX_RE.search(h)
    if m2:
        return m2.group(1).strip()
    if "%" in h:
        return "%"
    return None


def classify_column(col_name, values):
    name_norm = re.sub(r"[\s\-/\.]+", "_", str(col_name or "").strip().lower()).strip("_")
    non_empty = [v for v in values if v is not None and str(v).strip().lower() not in MISSING_TOKENS]
    nums = [try_float(v) for v in non_empty]
    num_count = sum(1 for x in nums if x is not None)
    num_ratio = (num_count / len(non_empty)) if non_empty else 0.0
    unique_vals = set(str(v).strip() for v in non_empty)

    # Check explicit name patterns first
    for role, pat in COL_ROLE_PATTERNS:
        if pat.search(name_norm):
            # Distinguish numeric run_order/time or numeric dose from pure metric
            if role == "group_condition" and num_ratio > 0.9 and len(unique_vals) > 12:
                return "numeric_metric"
            if role == "split_fold" and num_ratio > 0.9 and len(unique_vals) > 25:
                return "run_order_time"
            return role

    if num_ratio >= 0.75 and non_empty:
        return "numeric_metric"
    if non_empty and len(unique_vals) <= max(12, int(0.4 * len(non_empty))):
        # Could be group/condition or categorical metadata
        if any(CONTROL_NEG_PATTERNS.search(u) or CONTROL_POS_PATTERNS.search(u) or CONTROL_GENERIC_PATTERNS.search(u) for u in unique_vals):
            return "group_condition"
        return "group_condition" if len(unique_vals) <= 15 else "sample_id"
    return "sample_id" if non_empty else "status_note"


def detect_control_label(text):
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    if CONTROL_NEG_PATTERNS.search(s):
        return "negative_or_blank"
    if CONTROL_POS_PATTERNS.search(s):
        return "positive_or_reference"
    if CONTROL_GENERIC_PATTERNS.search(s):
        return "control_unspecified"
    return None


def parse_case_json(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        return {
            "present": False,
            "path": None,
            "case_id": None,
            "output_contract": None,
            "required_output_keys": [],
            "raw": None,
        }
    text, enc = read_text_with_fallback(case_path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return {
            "present": True,
            "path": "case.json",
            "case_id": None,
            "output_contract": None,
            "required_output_keys": [],
            "parse_error": str(exc),
            "raw": None,
        }

    case_id = data.get("case_id") or data.get("id") or data.get("caseId")
    oc = data.get("output_contract")
    req_keys = extract_required_keys_from_contract(oc)
    return {
        "present": True,
        "path": "case.json",
        "encoding": enc,
        "case_id": case_id,
        "title": data.get("title") or data.get("name"),
        "output_contract": oc,
        "required_output_keys": req_keys,
        "declared_files": data.get("files") or data.get("materials") or data.get("inputs") or [],
        "raw": data,
    }


def extract_required_keys_from_contract(oc):
    keys = []
    if not oc:
        return keys
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            keys.extend(str(k) for k in oc["required_fields"])
        if isinstance(oc.get("required"), list):
            keys.extend(str(k) for k in oc["required"])
        if isinstance(oc.get("schema"), dict) and isinstance(oc["schema"].get("required"), list):
            keys.extend(str(k) for k in oc["schema"]["required"])
        if isinstance(oc.get("fields"), dict):
            for k, v in oc["fields"].items():
                if not isinstance(v, dict) or v.get("required", True):
                    keys.append(str(k))
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    if item.get("required", True):
                        keys.append(str(item["name"]))
        if not keys:
            # Treat top-level non-meta keys as required contract keys
            meta = {"version", "format", "description", "notes", "optional_fields", "schema", "type", "title"}
            for k in oc.keys():
                if k not in meta:
                    keys.append(str(k))
    # Deduplicate preserving order
    seen = set()
    out = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def parse_task_md(input_dir):
    for cand in ("task.md", "TASK.md", "prompt.md"):
        p = os.path.join(input_dir, cand)
        if os.path.isfile(p):
            text, enc = read_text_with_fallback(p)
            lines = text.splitlines()
            headings = []
            key_lines = []
            for i, line in enumerate(lines, start=1):
                s = line.strip()
                if s.startswith("#"):
                    headings.append({"locator": f"{cand}:L{i}", "text": s})
                if LOG_EVENT_RE.search(s) or re.search(r"(?:threshold|unit|control|outlier|anomal|replicate|batch|split|estimator|criterion|criteria|阈值|单位|对照|异常)", s, re.I):
                    key_lines.append({"locator": f"{cand}:L{i}", "text": s[:240]})
            return {
                "present": True,
                "path": cand,
                "encoding": enc,
                "line_count": len(lines),
                "headings": headings[:40],
                "key_lines": key_lines[:60],
                "excerpt": "\n".join(lines[:40]),
            }
    return {"present": False, "path": None, "line_count": 0, "headings": [], "key_lines": [], "excerpt": ""}


def detect_delimiter(sample_lines):
    cleaned = [ln for ln in sample_lines if ln.strip() and not ln.strip().startswith(("#", "%", "//"))]
    if not cleaned:
        return ","
    candidates = [",", "\t", ";", "|"]
    best_delim = None
    best_score = -1.0
    for d in candidates:
        counts = [ln.count(d) for ln in cleaned[:20]]
        nonzero = [c for c in counts if c > 0]
        if not nonzero:
            continue
        med = statistics.median(counts)
        if med < 1:
            continue
        consistency = sum(1 for c in counts if abs(c - med) <= 1) / len(counts)
        score = med * consistency
        if score > best_score:
            best_score = score
            best_delim = d
    if best_delim is not None:
        return best_delim
    # Whitespace-separated numeric table check
    ws_counts = [len(ln.split()) for ln in cleaned[:20]]
    if ws_counts and statistics.median(ws_counts) >= 2:
        return "WHITESPACE"
    return ","


def is_likely_header_row(cells):
    non_empty = [c.strip() for c in cells if c is not None and str(c).strip() != ""]
    if len(non_empty) < 2:
        return False
    num_count = sum(1 for c in non_empty if try_float(c) is not None)
    return num_count <= 0.3 * len(non_empty)


def read_delimited_file(path, relpath):
    text, enc = read_text_with_fallback(path)
    lines = text.splitlines()
    delim = detect_delimiter(lines[:40])

    preamble = []
    parsed_rows = []  # list of (1-based line_no, [cells])
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("#", "%", "//")):
            preamble.append({"locator": f"{relpath}:L{idx}", "text": stripped[:240]})
            continue
        if delim == "WHITESPACE":
            row = stripped.split()
        else:
            row = next(csv.reader([line], delimiter=delim))
        parsed_rows.append((idx, [c.strip() for c in row]))

    if not parsed_rows:
        return None, preamble, enc, delim

    # Detect header row within first 10 non-empty rows (handles instrument metadata headers!)
    max_cols = max(len(r) for _, r in parsed_rows[:25])
    header_idx = None
    for i in range(min(10, len(parsed_rows))):
        lno, cells = parsed_rows[i]
        if len(cells) >= max(2, int(0.6 * max_cols)) and is_likely_header_row(cells):
            # Verify following row has compatible column count
            if i + 1 < len(parsed_rows) and len(parsed_rows[i + 1][1]) >= max(2, int(0.5 * len(cells))):
                header_idx = i
                break

    if header_idx is not None:
        for j in range(header_idx):
            lno, cells = parsed_rows[j]
            preamble.append({"locator": f"{relpath}:L{lno}", "text": " | ".join(cells)[:240]})
        header_line, headers = parsed_rows[header_idx]
        data_rows = parsed_rows[header_idx + 1:]
    else:
        # Pure numeric headerless file (common in raw instrument traces!)
        header_line = None
        headers = [f"col_{c+1}" for c in range(max_cols)]
        data_rows = parsed_rows

    # Deduplicate empty/duplicate header names while recording ambiguity
    norm_headers, dup_headers = normalize_headers(headers)
    return {
        "headers": norm_headers,
        "raw_headers": headers,
        "duplicate_headers": dup_headers,
        "header_line": header_line,
        "rows": data_rows,
        "line_count": len(lines),
    }, preamble, enc, delim


def normalize_headers(headers):
    seen = defaultdict(int)
    norm = []
    dups = []
    for idx, h in enumerate(headers):
        base = str(h or "").strip() or f"col_{idx+1}"
        seen[base] += 1
        if seen[base] > 1:
            dups.append(base)
            norm.append(f"{base}__dup{seen[base]}")
        else:
            norm.append(base)
    return norm, sorted(set(dups))


def parse_xlsx_stdlib(path, relpath):
    """Pure-Python stdlib .xlsx multi-sheet parser using zipfile + ElementTree."""
    sheets_out = []
    parse_warnings = []
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        return [], [f"{relpath}: invalid zip/xlsx archive: {exc}"]

    with zf:
        names = set(zf.namelist())
        # Load shared strings
        shared_strings = []
        if "xl/sharedStrings.xml" in names:
            try:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        parts = []
                        for t in si.iter():
                            if t.tag.endswith("}t") or t.tag == "t":
                                if t.text:
                                    parts.append(t.text)
                        shared_strings.append("".join(parts))
            except ET.ParseError as exc:
                parse_warnings.append(f"{relpath}: sharedStrings parse warning: {exc}")

        # Map workbook sheet names -> relationship targets
        rel_map = {}
        if "xl/_rels/workbook.xml.rels" in names:
            try:
                rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rroot.iter():
                    if rel.tag.endswith("}Relationship") or rel.tag == "Relationship":
                        rid = rel.attrib.get("Id")
                        target = rel.attrib.get("Target", "")
                        if rid:
                            if target.startswith("/"):
                                target = target.lstrip("/")
                            elif not target.startswith("xl/"):
                                target = "xl/" + target.lstrip("./")
                            rel_map[rid] = target
            except ET.ParseError as exc:
                parse_warnings.append(f"{relpath}: workbook.xml.rels parse warning: {exc}")

        sheet_entries = []
        if "xl/workbook.xml" in names:
            try:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for elem in wb_root.iter():
                    if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                        sname = elem.attrib.get("name", f"Sheet{len(sheet_entries)+1}")
                        rid = None
                        for k, v in elem.attrib.items():
                            if k.endswith("}id") or k == "r:id" or k == "id":
                                rid = v
                                break
                        target = rel_map.get(rid)
                        if not target:
                            cand = f"xl/worksheets/sheet{len(sheet_entries)+1}.xml"
                            if cand in names:
                                target = cand
                        if target and target in names:
                            sheet_entries.append((sname, target))
            except ET.ParseError as exc:
                parse_warnings.append(f"{relpath}: workbook.xml parse warning: {exc}")

        if not sheet_entries:
            # Fallback: scan xl/worksheets/sheet*.xml in sorted order
            for nm in sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
                sheet_entries.append((os.path.splitext(os.path.basename(nm))[0], nm))

        for sname, target in sheet_entries:
            try:
                sroot = ET.fromstring(zf.read(target))
            except ET.ParseError as exc:
                parse_warnings.append(f"{relpath}#{sname}: XML parse error: {exc}")
                continue

            row_map = {}
            formula_count = 0
            formula_missing_cache = 0
            formula_errors = []
            max_col_idx = -1

            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                r_attr = row_el.attrib.get("r")
                r_num = int(r_attr) if (r_attr and r_attr.isdigit()) else (len(row_map) + 1)
                cells_dict = {}
                next_col = 0
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    mref = re.match(r"^([A-Za-z]+)(\d+)$", ref)
                    if mref:
                        c_idx = col_letters_to_index(mref.group(1))
                        next_col = c_idx + 1
                    else:
                        c_idx = next_col
                        next_col += 1
                    if c_idx > max_col_idx:
                        max_col_idx = c_idx

                    ctype = c_el.attrib.get("t", "")
                    has_formula = False
                    val_text = None
                    for child in c_el:
                        tag = child.tag.split("}")[-1]
                        if tag == "f":
                            has_formula = True
                            formula_count += 1
                        elif tag == "v":
                            val_text = child.text
                        elif tag == "is":
                            parts = [t.text for t in child.iter() if (t.tag.endswith("}t") or t.tag == "t") and t.text]
                            val_text = "".join(parts)

                    if ctype == "s" and val_text is not None and val_text.isdigit():
                        si = int(val_text)
                        val = shared_strings[si] if 0 <= si < len(shared_strings) else val_text
                    elif ctype == "b":
                        val = "TRUE" if val_text == "1" else "FALSE"
                    elif ctype == "e":
                        val = val_text or "#ERROR"
                        formula_errors.append({
                            "locator": f"{relpath}#{sname}!{index_to_col_letters(c_idx)}{r_num}",
                            "value": val,
                        })
                    else:
                        val = val_text if val_text is not None else ""

                    if has_formula and (val_text is None or val_text == ""):
                        formula_missing_cache += 1

                    if val != "":
                        cells_dict[c_idx] = str(val).strip()

                if cells_dict:
                    row_map[r_num] = cells_dict

            if not row_map:
                sheets_out.append({
                    "sheet_name": sname,
                    "empty": True,
                    "formula_count": formula_count,
                    "formula_missing_cache": formula_missing_cache,
                    "formula_errors": formula_errors,
                })
                continue

            ordered_rows = []
            width = max_col_idx + 1
            for r_num in sorted(row_map.keys()):
                cd = row_map[r_num]
                arr = [cd.get(c, "") for c in range(width)]
                ordered_rows.append((r_num, arr))

            # Detect header row in first 12 populated rows
            preamble = []
            best_hdr = None
            non_empty_counts = [sum(1 for x in r if x != "") for _, r in ordered_rows[:15]]
            target_width = max(non_empty_counts) if non_empty_counts else 0
            for i in range(min(12, len(ordered_rows))):
                r_num, arr = ordered_rows[i]
                ne = sum(1 for x in arr if x != "")
                if ne >= max(2, int(0.6 * target_width)) and is_likely_header_row(arr):
                    if i + 1 < len(ordered_rows) and sum(1 for x in ordered_rows[i + 1][1] if x != "") >= max(2, int(0.4 * ne)):
                        best_hdr = i
                        break

            if best_hdr is not None:
                for j in range(best_hdr):
                    rn, arr = ordered_rows[j]
                    txt = " | ".join(x for x in arr if x != "")
                    if txt:
                        preamble.append({"locator": f"{relpath}#{sname}!R{rn}", "text": txt[:240]})
                hdr_row_num, raw_hdrs = ordered_rows[best_hdr]
                data_rows = ordered_rows[best_hdr + 1:]
            else:
                hdr_row_num = None
                raw_hdrs = [f"col_{c+1}" for c in range(width)]
                data_rows = ordered_rows

            # Trim trailing completely empty columns
            active_cols = [c for c in range(width) if (c < len(raw_hdrs) and raw_hdrs[c] != "") or any(c < len(r) and r[c] != "" for _, r in data_rows)]
            trimmed_raw_hdrs = [raw_hdrs[c] if c < len(raw_hdrs) else f"col_{c+1}" for c in active_cols]
            norm_hdrs, dup_hdrs = normalize_headers(trimmed_raw_hdrs)
            trimmed_rows = [(rn, [r[c] if c < len(r) else "" for c in active_cols]) for rn, r in data_rows]

            sheets_out.append({
                "sheet_name": sname,
                "empty": False,
                "headers": norm_hdrs,
                "raw_headers": trimmed_raw_hdrs,
                "duplicate_headers": dup_hdrs,
                "header_row": hdr_row_num,
                "col_indices": active_cols,
                "rows": trimmed_rows,
                "preamble": preamble,
                "formula_count": formula_count,
                "formula_missing_cache": formula_missing_cache,
                "formula_errors": formula_errors,
            })

    return sheets_out, parse_warnings


def extract_curve_features(headers, data_rows, relpath):
    """Compute exact deterministic curve features for a raw x-y trace file."""
    n_cols = len(headers)
    if n_cols < 2 or len(data_rows) < 5:
        return None

    col_nums = [[] for _ in range(n_cols)]
    nan_count = 0
    for _, cells in data_rows:
        for ci in range(n_cols):
            val = cells[ci] if ci < len(cells) else ""
            fv = try_float(val)
            if fv is None:
                nan_count += 1
            col_nums[ci].append(fv)

    # Pick first two predominantly numeric columns as x and primary y
    num_cols = [ci for ci in range(n_cols) if sum(1 for v in col_nums[ci] if v is not None) >= 0.7 * len(data_rows)]
    if len(num_cols) < 2:
        return None
    xi, yi = num_cols[0], num_cols[1]
    pairs = [(col_nums[xi][i], col_nums[yi][i]) for i in range(len(data_rows)) if col_nums[xi][i] is not None and col_nums[yi][i] is not None]
    if len(pairs) < 5:
        return None

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    n_pts = len(pairs)
    y_min = min(ys)
    y_max = max(ys)
    peak_idx = ys.index(y_max)
    x_at_peak = xs[peak_idx]

    # Initial slope over first 10% (at least 3 points)
    k_init = max(3, min(n_pts, int(0.1 * n_pts)))
    dx_init = xs[k_init - 1] - xs[0]
    initial_slope = ((ys[k_init - 1] - ys[0]) / dx_init) if abs(dx_init) > 1e-12 else 0.0

    # Trapezoidal AUC
    auc = 0.0
    for i in range(1, n_pts):
        auc += 0.5 * (ys[i - 1] + ys[i]) * (xs[i] - xs[i - 1])

    # Discrete inflection point (max absolute change in local slope)
    slopes = []
    for i in range(1, n_pts):
        dx = xs[i] - xs[i - 1]
        slopes.append(((ys[i] - ys[i - 1]) / dx) if abs(dx) > 1e-12 else 0.0)
    inflection_x = None
    if len(slopes) >= 3:
        d2 = [abs(slopes[i] - slopes[i - 1]) for i in range(1, len(slopes))]
        max_d2_idx = d2.index(max(d2))
        inflection_x = xs[max_d2_idx + 1]

    # Sensor saturation / flatline ceiling detection
    max_tol = max(1e-9, abs(y_max) * 1e-6)
    min_tol = max(1e-9, abs(y_min) * 1e-6)
    ceiling_pts = sum(1 for y in ys if abs(y - y_max) <= max_tol)
    floor_pts = sum(1 for y in ys if abs(y - y_min) <= min_tol)
    y_span = y_max - y_min

    # Plateau detection: last 20% of points within 2% of total span
    tail_k = max(3, int(0.2 * n_pts))
    tail_ys = ys[-tail_k:]
    plateau_detected = (y_span > 1e-12) and ((max(tail_ys) - min(tail_ys)) <= 0.02 * y_span)

    # Monotonicity of y
    inc = sum(1 for i in range(1, n_pts) if ys[i] >= ys[i - 1])
    dec = sum(1 for i in range(1, n_pts) if ys[i] <= ys[i - 1])
    if inc == n_pts - 1:
        mono = "monotonic_increasing"
    elif dec == n_pts - 1:
        mono = "monotonic_decreasing"
    elif peak_idx not in (0, n_pts - 1):
        mono = "rise_and_fall_or_peaked"
    else:
        mono = "non_monotonic"

    first_lno = data_rows[0][0]
    last_lno = data_rows[-1][0]
    return {
        "trace_file": relpath,
        "locator": f"{relpath}:L{first_lno}-L{last_lno}",
        "x_col": headers[xi],
        "y_col": headers[yi],
        "n_points": n_pts,
        "nan_or_missing_count": nan_count,
        "x_min": round(min(xs), 6),
        "x_max": round(max(xs), 6),
        "y_min": round(y_min, 6),
        "y_max": round(y_max, 6),
        "y_peak": round(y_max, 6),
        "x_at_peak": round(x_at_peak, 6),
        "y_final": round(ys[-1], 6),
        "initial_slope": round(initial_slope, 6),
        "auc_trapezoid": round(auc, 6),
        "inflection_x": round(inflection_x, 6) if inflection_x is not None else None,
        "plateau_detected": plateau_detected,
        "ceiling_rail_points": ceiling_pts if (y_span > 1e-12 and ceiling_pts >= 3) else 0,
        "floor_rail_points": floor_pts if (y_span > 1e-12 and floor_pts >= 3) else 0,
        "flatline_flag": y_span <= 1e-12,
        "monotonicity": mono,
    }


def build_table_record(table_id, relpath, sheet_name, headers, raw_headers, dup_headers, rows, preamble, col_indices=None, max_stored_rows=5000, extra_meta=None):
    """Build a normalized locator-indexed table record for Script 2 and Script 3."""
    n_rows = len(rows)
    col_vals = {h: [] for h in headers}
    unparsed_cells = []
    missing_cells = []

    for r_num, cells in rows:
        for ci, h in enumerate(headers):
            val = cells[ci] if ci < len(cells) else ""
            col_vals[h].append(val)

    col_roles = {}
    col_units = {}
    metric_cols = []
    controls_found = []

    for ci, h in enumerate(headers):
        vals = col_vals[h]
        role = classify_column(h, vals)
        col_roles[h] = role
        unit = extract_unit_from_header(h)
        if unit:
            col_units[h] = unit
        if role == "numeric_metric":
            metric_cols.append(h)

    # Scan cells for missingness, unparsed numeric tokens, and controls
    stored_rows = []
    for idx_r, (r_num, cells) in enumerate(rows):
        row_obj = {}
        row_controls = []
        for ci, h in enumerate(headers):
            raw_v = cells[ci] if ci < len(cells) else ""
            s_v = str(raw_v).strip()
            if sheet_name:
                excel_col = index_to_col_letters(col_indices[ci] if col_indices and ci < len(col_indices) else ci)
                loc = f"{relpath}#{sheet_name}!{excel_col}{r_num}"
            else:
                loc = f"{relpath}:row{r_num}:col{ci+1}"

            if col_roles[h] == "numeric_metric":
                low = s_v.lower()
                if low in MISSING_TOKENS:
                    missing_cells.append({"locator": loc, "column": h, "raw": s_v})
                    row_obj[h] = None
                else:
                    fv = try_float(s_v)
                    if fv is None:
                        unparsed_cells.append({"locator": loc, "column": h, "raw": s_v})
                        row_obj[h] = None
                    else:
                        row_obj[h] = fv
            else:
                row_obj[h] = s_v
                if col_roles[h] in ("group_condition", "control_flag", "sample_id"):
                    cl = detect_control_label(s_v)
                    if cl:
                        row_controls.append((cl, h, s_v, loc))

        if row_controls:
            cl, h, s_v, loc = row_controls[0]
            controls_found.append({"control_type": cl, "column": h, "label": s_v, "row_num": r_num, "locator": loc})

        if idx_r < max_stored_rows:
            row_locator = f"{relpath}#{sheet_name}!R{r_num}" if sheet_name else f"{relpath}:row{r_num}"
            stored_rows.append({
                "row_num": r_num,
                "row_locator": row_locator,
                "values": row_obj,
                "control_type": row_controls[0][0] if row_controls else None,
            })

    # Also detect unit column values if present
    for h, r in col_roles.items():
        if r == "unit_col":
            distinct_units = sorted(set(str(v).strip() for v in col_vals[h] if str(v).strip()))
            if distinct_units:
                col_units[h] = distinct_units

    rec = {
        "table_id": table_id,
        "source_file": relpath,
        "sheet_name": sheet_name,
        "n_rows": n_rows,
        "n_stored_rows": len(stored_rows),
        "truncated_row_storage": n_rows > max_stored_rows,
        "headers": headers,
        "raw_headers": raw_headers,
        "duplicate_headers": dup_headers,
        "column_roles": col_roles,
        "column_units": col_units,
        "metric_columns": metric_cols,
        "controls_detected": controls_found[:200],
        "missing_cell_count": len(missing_cells),
        "missing_cells_sample": missing_cells[:50],
        "unparsed_numeric_cells": unparsed_cells[:100],
        "preamble": preamble[:25],
        "rows": stored_rows,
    }
    if extra_meta:
        rec.update(extra_meta)
    return rec


def parse_json_or_jsonl_tables(path, relpath):
    """Extract tabular experimental records from JSON or JSONL files."""
    text, enc = read_text_with_fallback(path)
    tables = []
    warnings = []
    if relpath.lower().endswith(".jsonl"):
        objs = []
        for idx, line in enumerate(text.splitlines(), start=1):
            s = line.strip()
            if not s:
                continue
            try:
                objs.append((idx, json.loads(s)))
            except json.JSONDecodeError as exc:
                warnings.append(f"{relpath}:L{idx}: JSONL parse error: {exc}")
        if objs and all(isinstance(o, dict) for _, o in objs):
            headers = []
            seen = set()
            for _, o in objs:
                for k in o.keys():
                    if k not in seen:
                        seen.add(k)
                        headers.append(str(k))
            rows = [(lno, [o.get(h, "") for h in headers]) for lno, o in objs]
            tables.append(build_table_record(f"{relpath}#jsonl", relpath, None, headers, headers, [], rows, []))
        return tables, warnings

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return [], [f"{relpath}: JSON parse error: {exc}"]

    def walk_json(obj, jpath):
        if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj):
            # Flatten one level of nested dicts inside record rows
            flat_records = []
            headers = []
            seen = set()
            for item in obj:
                flat = {}
                for k, v in item.items():
                    if isinstance(v, dict):
                        for sk, sv in v.items():
                            fk = f"{k}.{sk}"
                            flat[fk] = sv
                            if fk not in seen:
                                seen.add(fk)
                                headers.append(fk)
                    elif not isinstance(v, list):
                        flat[k] = v
                        if k not in seen:
                            seen.add(k)
                            headers.append(k)
                flat_records.append(flat)
            if len(headers) >= 2:
                rows = [(i + 1, [rec.get(h, "") for h in headers]) for i, rec in enumerate(flat_records)]
                tables.append(build_table_record(
                    f"{relpath}#{jpath or 'root'}", relpath, jpath or "root",
                    headers, headers, [], rows, []
                ))
        elif isinstance(obj, dict):
            # Check if dict maps group/split/estimator -> dict of metrics
            vals = list(obj.values())
            if len(vals) >= 2 and all(isinstance(v, dict) for v in vals):
                scalar_sub = all(all(not isinstance(sv, (dict, list)) for sv in v.values()) for v in vals)
                if scalar_sub:
                    keys = []
                    seen = set()
                    for v in vals:
                        for sk in v.keys():
                            if sk not in seen:
                                seen.add(sk)
                                keys.append(str(sk))
                    if keys:
                        headers = ["entry_key"] + keys
                        rows = [(i + 1, [k] + [v.get(sk, "") for sk in keys]) for i, (k, v) in enumerate(obj.items())]
                        tables.append(build_table_record(
                            f"{relpath}#{jpath or 'root'}", relpath, jpath or "root",
                            headers, headers, [], rows, []
                        ))
                        return
            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    walk_json(v, f"{jpath}.{k}" if jpath else str(k))

    walk_json(data, "")
    return tables, warnings


def parse_script_or_config(path, relpath):
    """Extract parameters, thresholds, units, and exclusion logic from .m/.py/.R/.yaml/.ini."""
    text, enc = read_text_with_fallback(path)
    lines = text.splitlines()
    params = []
    interesting_lines = []
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        m = CODE_PARAM_RE.match(s)
        if m:
            var, expr = m.group(1), m.group(2).strip()
            if re.search(r"(?:thresh|cut|limit|tol|unit|scale|factor|freq|rate|fs|min|max|window|filter|exclude|bad|drop|alpha|seed|split|fold|n_|num_|k_)", var, re.I) or try_float(expr) is not None:
                params.append({"locator": f"{relpath}:L{i}", "name": var, "expression": expr[:120]})
        if LOG_EVENT_RE.search(s):
            interesting_lines.append({"locator": f"{relpath}:L{i}", "text": s[:240]})
    return {
        "file": relpath,
        "encoding": enc,
        "line_count": len(lines),
        "parameters": params[:100],
        "signal_lines": interesting_lines[:80],
    }


def parse_log_or_text(path, relpath):
    """Parse instrument/QC logs or prose notes for event lines with exact locators."""
    text, enc = read_text_with_fallback(path)
    lines = text.splitlines()
    events = []
    for i, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        if LOG_EVENT_RE.search(s):
            sev = "ERROR" if re.search(r"\b(?:error|fail(?:ed|ure)?|fault|abort|contaminat|overrange|saturat)\b|错误|失败|故障|污染|饱和", s, re.I) else "INFO_OR_WARN"
            events.append({"locator": f"{relpath}:L{i}", "severity": sev, "text": s[:260]})
    return {
        "file": relpath,
        "encoding": enc,
        "line_count": len(lines),
        "event_count": len(events),
        "events": events[:150],
    }


def parse_pdf_graceful(path, relpath, max_pages=80):
    """Graceful PDF text extraction cascade: fitz -> pdfplumber -> pypdf -> pdftotext."""
    backend_used = None
    pages = []
    warnings = []

    # 1. PyMuPDF (pymupdf preferred, fitz fallback)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(path)
        backend_used = "pymupdf"
        total_pages = len(doc)
        for pno in range(min(total_pages, max_pages)):
            txt = doc[pno].get_text("text") or ""
            pages.append((pno + 1, txt))
        doc.close()
    except Exception:
        pass

    # 2. pdfplumber
    if backend_used is None:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                backend_used = "pdfplumber"
                total_pages = len(pdf.pages)
                for pno in range(min(total_pages, max_pages)):
                    txt = pdf.pages[pno].extract_text() or ""
                    pages.append((pno + 1, txt))
        except Exception:
            pass

    # 3. pypdf
    if backend_used is None:
        try:
            from pypdf import PdfReader  # type: ignore
            reader = PdfReader(path)
            backend_used = "pypdf"
            total_pages = len(reader.pages)
            for pno in range(min(total_pages, max_pages)):
                txt = reader.pages[pno].extract_text() or ""
                pages.append((pno + 1, txt))
        except Exception:
            pass

    # 4. pdftotext CLI fallback
    if backend_used is None and shutil.which("pdftotext"):
        try:
            res = subprocess.run(
                ["pdftotext", "-f", "1", "-l", str(max_pages), path, "-"],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if res.returncode == 0 and res.stdout:
                backend_used = "pdftotext"
                for idx, chunk in enumerate(res.stdout.split("\x0c"), start=1):
                    if chunk.strip() or idx == 1:
                        pages.append((idx, chunk))
        except Exception as exc:
            warnings.append(f"{relpath}: pdftotext error: {exc}")

    if backend_used is None:
        return {
            "file": relpath,
            "backend": "none_available",
            "page_count": 0,
            "unreadable_pages": [],
            "signal_excerpts": [],
            "warning": f"{relpath}: [UNREADABLE_OR_NO_PDF_BACKEND] Install pymupdf/pdfplumber/pypdf or pdftotext.",
        }

    unreadable = []
    excerpts = []
    for pno, txt in pages:
        stripped = txt.strip()
        if len(stripped) < 20:
            unreadable.append(f"{relpath}:p{pno}")
            continue
        for ln in stripped.splitlines():
            s = ln.strip()
            if len(s) >= 8 and PDF_SIGNAL_RE.search(s):
                excerpts.append({"locator": f"{relpath}:p{pno}", "text": s[:260]})
                if len(excerpts) >= 120:
                    break
        if len(excerpts) >= 120:
            break

    return {
        "file": relpath,
        "backend": backend_used,
        "page_count": len(pages),
        "unreadable_pages": unreadable,
        "signal_excerpts": excerpts,
        "warnings": warnings,
    }


def detect_ambiguities(tables, case_info, task_info, pdf_records, trace_summaries):
    """Explicitly surface unit, method, threshold, control, and formula ambiguities."""
    ambiguities = []
    metric_units_by_stem = defaultdict(set)

    for tbl in tables:
        tid = tbl["table_id"]
        if tbl.get("duplicate_headers"):
            ambiguities.append({
                "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                "type": "duplicate_column_headers",
                "locator": tid,
                "detail": f"Duplicate column headers found: {tbl['duplicate_headers']}",
            })
        if tbl.get("formula_errors"):
            ambiguities.append({
                "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                "type": "excel_formula_errors",
                "locator": tbl["formula_errors"][0]["locator"],
                "detail": f"{len(tbl['formula_errors'])} Excel formula error cells (e.g., {tbl['formula_errors'][:3]}).",
            })
        if tbl.get("formula_missing_cache", 0) > 0:
            ambiguities.append({
                "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                "type": "excel_uncached_formulas",
                "locator": tid,
                "detail": f"{tbl['formula_missing_cache']} formula cells lacked cached values in XML.",
            })
        if tbl.get("unparsed_numeric_cells"):
            ambiguities.append({
                "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                "type": "unparsed_numeric_tokens",
                "locator": tbl["unparsed_numeric_cells"][0]["locator"],
                "detail": f"{len(tbl['unparsed_numeric_cells'])} non-numeric tokens inside numeric columns.",
            })

        unit_col_present = any(r == "unit_col" for r in tbl["column_roles"].values())
        for mc in tbl["metric_columns"]:
            u = tbl["column_units"].get(mc)
            stem = re.sub(r"[\(\[].*?[\)\]]", "", mc).strip().lower()
            stem = re.sub(r"[\s_\-]+", "_", stem).strip("_")
            if u:
                metric_units_by_stem[stem].add((str(u).lower(), tid))
            elif not unit_col_present:
                ambiguities.append({
                    "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                    "type": "missing_metric_unit",
                    "locator": f"{tid}::{mc}",
                    "detail": f"Numeric metric '{mc}' has no explicit unit in header or dedicated unit column; retain source scale without assuming units.",
                })

        if tbl["n_rows"] >= 4 and tbl["metric_columns"] and not tbl["controls_detected"]:
            ambiguities.append({
                "tag": "[NOT_REPORTED]",
                "type": "no_explicit_control_labeled",
                "locator": tid,
                "detail": "No blank/negative/positive/reference control row auto-detected in this table; verify whether controls live in another sheet/file or are absent.",
            })

    # Detect cross-table/sheet conflicting units for same metric stem
    for stem, unit_pairs in metric_units_by_stem.items():
        distinct_u = sorted(set(u for u, _ in unit_pairs))
        if len(distinct_u) > 1:
            locs = sorted(set(loc for _, loc in unit_pairs))[:5]
            ambiguities.append({
                "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
                "type": "conflicting_units_across_sources",
                "locator": ", ".join(locs),
                "detail": f"Metric stem '{stem}' appears with multiple units {distinct_u}; do not silently convert without verifying source method.",
            })

    for pdf in pdf_records:
        if pdf.get("unreadable_pages"):
            ambiguities.append({
                "tag": "[UNREADABLE_OR_SCANNED_PDF]",
                "type": "pdf_low_text_pages",
                "locator": pdf["unreadable_pages"][0],
                "detail": f"{len(pdf['unreadable_pages'])} PDF page(s) yielded <20 chars (possibly scanned figures/tables).",
            })
        if pdf.get("warning"):
            ambiguities.append({
                "tag": "[UNREADABLE_OR_SCANNED_PDF]",
                "type": "pdf_backend_missing",
                "locator": pdf["file"],
                "detail": pdf["warning"],
            })

    if not case_info.get("present"):
        ambiguities.append({
            "tag": "[NOT_REPORTED]",
            "type": "missing_case_json",
            "locator": "case.json",
            "detail": "No case.json found in input directory (standalone invocation).",
        })

    if trace_summaries and any(t.get("flatline_flag") or t.get("ceiling_rail_points", 0) > 0 for t in trace_summaries):
        ambiguities.append({
            "tag": "[AMBIGUOUS_UNIT_OR_METHOD]",
            "type": "raw_trace_saturation_or_flatline",
            "locator": trace_summaries[0]["locator"],
            "detail": "One or more raw trace files show ceiling/floor rail clipping or flatlines; verify sensor full-scale limit.",
        })

    return ambiguities


def ingest_directory(input_dir, max_trace_files=500, max_pdf_pages=80):
    case_info = parse_case_json(input_dir)
    task_info = parse_task_md(input_dir)

    file_inventory = []
    tables = []
    trace_summaries = []
    script_records = []
    log_records = []
    pdf_records = []
    parse_warnings = []

    # First pass: collect all files deterministically
    all_files = []
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__", ".ipynb_checkpoints"))
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            all_files.append((full, rel, os.path.dirname(rel)))

    # Group candidate numeric text/csv files by parent directory to detect homogeneous trace folders (e.g. 197 bending traces)
    dir_tabular_candidates = defaultdict(list)
    for full, rel, parent in all_files:
        ext = os.path.splitext(rel)[1].lower()
        if rel in ("case.json", "task.md", "TASK.md"):
            continue
        if ext in (".csv", ".tsv", ".tab", ".dat", ".txt"):
            dir_tabular_candidates[parent].append((full, rel))

    trace_dirs = set()
    for parent, items in dir_tabular_candidates.items():
        if len(items) >= 5:
            # Sample first 5 files to see if they are predominantly numeric x-y traces
            numeric_like = 0
            for full, rel in items[:5]:
                parsed, _, _, _ = read_delimited_file(full, rel)
                if parsed and len(parsed["rows"]) >= 10 and len(parsed["headers"]) >= 2:
                    # Check numeric density of columns
                    sample_rows = parsed["rows"][:25]
                    total_cells = 0
                    num_cells = 0
                    for _, cells in sample_rows:
                        for c in cells:
                            if str(c).strip():
                                total_cells += 1
                                if try_float(c) is not None:
                                    num_cells += 1
                    if total_cells > 0 and (num_cells / total_cells) >= 0.85:
                        numeric_like += 1
            if numeric_like >= 4:
                trace_dirs.add(parent)

    trace_count = 0
    for full, rel, parent in all_files:
        ext = os.path.splitext(rel)[1].lower()
        sz = os.path.getsize(full)
        fhash = sha256_short(full)
        role = "other"

        if rel == "case.json":
            role = "case_contract"
        elif rel.lower() == "task.md":
            role = "task_prompt"
        elif ext in (".csv", ".tsv", ".tab", ".dat") or (ext == ".txt" and parent in trace_dirs):
            if parent in trace_dirs:
                role = "raw_trace_curve"
                if trace_count < max_trace_files:
                    parsed, preamble, enc, delim = read_delimited_file(full, rel)
                    if parsed:
                        feat = extract_curve_features(parsed["headers"], parsed["rows"], rel)
                        if feat:
                            # Infer group/specimen token from filename stem
                            stem = os.path.splitext(os.path.basename(rel))[0]
                            feat["sample_id"] = stem
                            m_grp = re.match(r"^([A-Za-z][A-Za-z0-9\-]*?)[_\-]\d+", stem)
                            feat["inferred_group"] = m_grp.group(1) if m_grp else (parent or "trace_collection")
                            feat["source_dir"] = parent or "."
                            trace_summaries.append(feat)
                            trace_count += 1
                        else:
                            parse_warnings.append(f"{rel}: trace file could not yield valid numeric x-y pairs")
                    else:
                        parse_warnings.append(f"{rel}: empty or unreadable trace file")
            else:
                role = "tabular_data"
                parsed, preamble, enc, delim = read_delimited_file(full, rel)
                if parsed:
                    tbl = build_table_record(
                        rel, rel, None,
                        parsed["headers"], parsed["raw_headers"], parsed["duplicate_headers"],
                        parsed["rows"], preamble,
                        extra_meta={"delimiter": delim, "encoding": enc, "line_count": parsed["line_count"]},
                    )
                    tables.append(tbl)
                    # Also extract curve features if single purely numeric series >= 20 rows
                    if len(parsed["rows"]) >= 20 and len(tbl["metric_columns"]) >= 2 and len(tbl["metric_columns"]) == len(parsed["headers"]):
                        feat = extract_curve_features(parsed["headers"], parsed["rows"], rel)
                        if feat:
                            feat["sample_id"] = os.path.splitext(os.path.basename(rel))[0]
                            feat["inferred_group"] = parent or "single_curve"
                            feat["source_dir"] = parent or "."
                            trace_summaries.append(feat)
                else:
                    parse_warnings.append(f"{rel}: empty or unparseable delimited file")
        elif ext == ".xlsx":
            role = "excel_workbook"
            sheets, warns = parse_xlsx_stdlib(full, rel)
            parse_warnings.extend(warns)
            for sh in sheets:
                if sh.get("empty"):
                    continue
                tbl = build_table_record(
                    f"{rel}#{sh['sheet_name']}", rel, sh["sheet_name"],
                    sh["headers"], sh["raw_headers"], sh["duplicate_headers"],
                    sh["rows"], sh["preamble"],
                    col_indices=sh.get("col_indices"),
                    extra_meta={
                        "header_row": sh.get("header_row"),
                        "formula_count": sh.get("formula_count", 0),
                        "formula_missing_cache": sh.get("formula_missing_cache", 0),
                        "formula_errors": sh.get("formula_errors", []),
                    },
                )
                tables.append(tbl)
        elif ext in (".json", ".jsonl"):
            role = "structured_json"
            jtables, warns = parse_json_or_jsonl_tables(full, rel)
            parse_warnings.extend(warns)
            tables.extend(jtables)
        elif ext in (".m", ".py", ".r", ".yaml", ".yml", ".ini", ".cfg"):
            role = "analysis_script_or_config"
            script_records.append(parse_script_or_config(full, rel))
        elif ext in (".log", ".txt", ".md"):
            # Check if a standalone .txt is actually a delimited numeric table
            parsed, preamble, enc, delim = (None, [], "utf-8", ",")
            if ext == ".txt":
                parsed, preamble, enc, delim = read_delimited_file(full, rel)
            if parsed and len(parsed["headers"]) >= 2 and len(parsed["rows"]) >= 3 and any(
                classify_column(h, [r[i] if i < len(r) else "" for _, r in parsed["rows"]]) == "numeric_metric"
                for i, h in enumerate(parsed["headers"])
            ):
                role = "tabular_text"
                tables.append(build_table_record(
                    rel, rel, None,
                    parsed["headers"], parsed["raw_headers"], parsed["duplicate_headers"],
                    parsed["rows"], preamble,
                    extra_meta={"delimiter": delim, "encoding": enc, "line_count": parsed["line_count"]},
                ))
            else:
                role = "log_or_notes"
                log_records.append(parse_log_or_text(full, rel))
        elif ext == ".pdf":
            role = "pdf_document"
            pdf_records.append(parse_pdf_graceful(full, rel, max_pages=max_pdf_pages))
        else:
            role = "unparsed_or_binary"

        file_inventory.append({
            "path": rel,
            "size_bytes": sz,
            "sha256_16": fhash,
            "extension": ext,
            "role": role,
        })

    # If multiple raw trace curves were summarized, also expose a unified trace summary table for Script 2!
    if len(trace_summaries) >= 3:
        t_headers = [
            "sample_id", "inferred_group", "n_points", "x_max", "y_peak",
            "x_at_peak", "y_final", "initial_slope", "auc_trapezoid",
            "ceiling_rail_points", "nan_or_missing_count",
        ]
        t_rows = []
        for idx, tr in enumerate(trace_summaries, start=1):
            t_rows.append((idx, [
                tr["sample_id"], tr["inferred_group"], tr["n_points"], tr["x_max"],
                tr["y_peak"], tr["x_at_peak"], tr["y_final"], tr["initial_slope"],
                tr["auc_trapezoid"], tr["ceiling_rail_points"], tr["nan_or_missing_count"],
            ]))
        trace_tbl = build_table_record(
            "trace_collection_summary", "trace_collection_summary", None,
            t_headers, t_headers, [], t_rows, [],
            extra_meta={"is_synthetic_trace_summary": True, "trace_locators": {tr["sample_id"]: tr["locator"] for tr in trace_summaries}},
        )
        # Override auto-roles cleanly for synthetic trace summary
        trace_tbl["column_roles"]["sample_id"] = "sample_id"
        trace_tbl["column_roles"]["inferred_group"] = "group_condition"
        for mc in t_headers[2:]:
            trace_tbl["column_roles"][mc] = "numeric_metric"
        trace_tbl["metric_columns"] = t_headers[2:]
        tables.append(trace_tbl)

    ambiguities = detect_ambiguities(tables, case_info, task_info, pdf_records, trace_summaries)

    index = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_dir": os.path.abspath(input_dir),
        "case": case_info,
        "task": task_info,
        "file_inventory": file_inventory,
        "counts": {
            "total_files": len(file_inventory),
            "tables_and_sheets": len(tables),
            "raw_traces_summarized": len(trace_summaries),
            "scripts_or_configs": len(script_records),
            "logs_or_notes": len(log_records),
            "pdf_documents": len(pdf_records),
            "ambiguities_flagged": len(ambiguities),
            "parse_warnings": len(parse_warnings),
        },
        "tables": tables,
        "trace_summaries": trace_summaries,
        "scripts": script_records,
        "logs": log_records,
        "pdfs": pdf_records,
        "ambiguities": ambiguities,
        "parse_warnings": parse_warnings,
    }

    brief = {
        "case_id": case_info.get("case_id"),
        "title": case_info.get("title"),
        "required_output_keys": case_info.get("required_output_keys", []),
        "counts": index["counts"],
        "files_by_role": {
            role_k: [f["path"] for f in file_inventory if f["role"] == role_k][:30]
            for role_k in sorted(set(f["role"] for f in file_inventory))
        },
        "tables_overview": [
            {
                "table_id": t["table_id"],
                "n_rows": t["n_rows"],
                "metric_columns": t["metric_columns"],
                "column_roles": t["column_roles"],
                "column_units": t["column_units"],
                "controls_detected_count": len(t["controls_detected"]),
                "missing_cell_count": t["missing_cell_count"],
                "unparsed_numeric_count": len(t["unparsed_numeric_cells"]),
            }
            for t in tables
        ],
        "log_error_highlights": [
            ev for lr in log_records for ev in lr["events"] if ev["severity"] == "ERROR"
        ][:20],
        "script_parameter_highlights": [
            p for sr in script_records for p in sr["parameters"]
        ][:25],
        "ambiguities": ambiguities[:30],
        "parse_warnings": parse_warnings[:20],
    }
    return index, brief


def main():
    ap = argparse.ArgumentParser(description="Ingest experimental data, workbooks, traces, logs, scripts, and PDFs.")
    ap.add_argument("--input-dir", required=True, help="Directory containing /input/case.json, task.md, and experimental files")
    ap.add_argument("--out-dir", required=True, help="Output work directory (e.g., /app/work)")
    ap.add_argument("--max-trace-files", type=int, default=500, help="Maximum homogeneous raw trace files to summarize")
    ap.add_argument("--max-pdf-pages", type=int, default=80, help="Maximum PDF pages to extract per document")
    ap.add_argument("--summary-stdout", action="store_true", help="Print compact case_brief.json to stdout")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    index, brief = ingest_directory(
        args.input_dir,
        max_trace_files=args.max_trace_files,
        max_pdf_pages=args.max_pdf_pages,
    )

    index_path = os.path.join(args.out_dir, "exp_data_index.json")
    brief_path = os.path.join(args.out_dir, "case_brief.json")
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(brief, f, ensure_ascii=False, indent=2)

    if args.summary_stdout:
        print(json.dumps(brief, ensure_ascii=False, indent=2))
    else:
        print(
            f"[exp_data_ingest] OK | case_id={brief['case_id']} | files={brief['counts']['total_files']} | "
            f"tables={brief['counts']['tables_and_sheets']} | traces={brief['counts']['raw_traces_summarized']} | "
            f"ambiguities={brief['counts']['ambiguities_flagged']} -> {index_path}"
        )


if __name__ == "__main__":
    main()
