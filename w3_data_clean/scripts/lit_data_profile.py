#!/usr/bin/env python3
"""Script 1: Deterministic Multi-Format Literature Data Profiler & Source Indexer.

Reads /input/case.json, /input/task.md, and all tabular/structured/document files under
--input-dir (.csv, .tsv, .json, .jsonl, .xlsx, .md, .tex, .xml, .pdf, .txt).
Outputs:
  - <work-dir>/case_brief.json
  - <work-dir>/extracted_records.json
  - <work-dir>/data_profile.json
  - <work-dir>/source_docs_index.json (when PDF/text source documents exist)

Zero-dependency Python 3.8+ stdlib baseline with graceful optional acceleration
(openpyxl, pymupdf/fitz, pdfplumber, pypdf, pdftotext).
"""

import argparse
import csv
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

DEFAULT_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "resources",
    "unit_schema_rules.json",
)

MOJIBAKE_PATTERNS = [
    "Â±", "Â°", "Âµ", "Â·", "Â²", "Â³", "Â¹", "Î¼", "Î±", "Î²", "Î³",
    "Ã—", "Ã©", "Ã¨", "Ã¼", "Ã¶", "Ã¤", "â€“", "â€”", "â€œ", "â€\u009d", "âˆ\u2019",
    "â‰¤", "â‰¥", "â‰ˆ", "ï»¿",
]

DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.I)
BARE_DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$")
CAS_RE = re.compile(r"^\d{2,7}-\d{2}-\d$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SLASH_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$")
DOT_DATE_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{2,4}$")
MONTH_DATE_RE = re.compile(
    r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}$",
    re.I,
)

NUM_TOKEN = r"[+-−–]?(?:\d+(?:[.,\s\u00a0\u2009]\d+)*|\.\d+)(?:(?:[eE][+-]?\d+)|(?:\s*[×xX*]\s*10\^?[+-−]?\d+))?"
PM_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*(?:±|\+/-|\+-)\s*({NUM_TOKEN})(?:\s*(.+))?$")
CI_IQR_RE = re.compile(
    rf"^\s*({NUM_TOKEN})\s*[\(\[]\s*(?:(?:95%\s*)?CI\s*[:=]?\s*|IQR\s*[:=]?\s*|SD\s*[:=]?\s*|SE\s*[:=]?\s*)?"
    rf"({NUM_TOKEN})(?:\s*(?:[-–—,~]|to)\s*({NUM_TOKEN}))?\s*[\)\]]\s*(.*)$",
    re.I,
)
INEQ_RE = re.compile(rf"^\s*(<=|>=|≤|≥|<|>|~|≈|ca\.|approx\.?)\s*({NUM_TOKEN})(?:\s*(.+))?$", re.I)
RANGE_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*(?:–|—|\s+to\s+|\s*-\s*)({NUM_TOKEN})(?:\s*(.+))?$", re.I)
PCT_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*%$")
PLAIN_NUM_UNIT_RE = re.compile(rf"^\s*({NUM_TOKEN})(?:\s*([A-Za-z°℃℉μµΩ%‰ÅÅ].*))?$")
SCI_RE = re.compile(r"(?:[eE][+-]?\d+|[×xX*]\s*10\^?[+-−]?\d+)")
US_THOUSANDS_RE = re.compile(r"^[+-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
EU_DECIMAL_RE = re.compile(r"^[+-−]?(?:\d{1,3}(?:\.\d{3})+,\d+|\d+,\d{1,2}|\d+,\d{4,}|0,\d+)$")
AMBIG_COMMA_3_RE = re.compile(r"^[+-−]?[1-9]\d{0,2},\d{3}$")


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def load_rules(rules_path):
    if rules_path and os.path.isfile(rules_path):
        with open(rules_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"missing_sentinels": {}, "canonical_field_aliases": {}, "entity_normalization": {}}


def detect_and_decode_bytes(raw_bytes):
    info = {
        "has_bom": raw_bytes.startswith(b"\xef\xbb\xbf"),
        "has_crlf": b"\r\n" in raw_bytes,
        "encoding": "utf-8",
        "decode_warning": None,
    }
    data = raw_bytes[3:] if info["has_bom"] else raw_bytes
    for enc in ("utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            info["encoding"] = enc
            if enc != "utf-8":
                info["decode_warning"] = f"Non-UTF-8 file decoded with fallback '{enc}'"
            return text, info
        except UnicodeDecodeError:
            continue
    text = data.decode("utf-8", errors="replace")
    info["encoding"] = "utf-8-replace"
    info["decode_warning"] = "Unrecoverable byte sequences replaced with U+FFFD"
    return text, info


def has_mojibake(s):
    if not isinstance(s, str) or not s:
        return False
    for pat in MOJIBAKE_PATTERNS:
        if pat in s:
            return True
    return False


def normalize_key(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(s).strip().lower()).strip("_")


def extract_output_contract_fields(contract):
    """Extract required field names from flexible output_contract shapes."""
    fields = []
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
    elif isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            fields.extend(str(x) for x in contract["required"])
        if isinstance(contract.get("required_fields"), list):
            fields.extend(str(x) for x in contract["required_fields"])
        if isinstance(contract.get("fields"), list):
            for x in contract["fields"]:
                fields.append(str(x["name"]) if isinstance(x, dict) and "name" in x else str(x))
        elif isinstance(contract.get("fields"), dict):
            fields.extend(str(k) for k in contract["fields"].keys())
        if isinstance(contract.get("properties"), dict):
            fields.extend(str(k) for k in contract["properties"].keys())
        if not fields:
            meta_keys = {
                "format", "schema_version", "description", "notes", "files",
                "output_files", "required", "required_fields", "properties", "type",
            }
            for k in contract.keys():
                if k not in meta_keys:
                    fields.append(str(k))
    seen = set()
    deduped = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            deduped.append(f)
    return deduped


def parse_case_inputs(input_dir):
    brief = {
        "case_id": "UNKNOWN_CASE",
        "case_json_present": False,
        "task_md_present": False,
        "output_contract_raw": None,
        "output_contract_required_fields": [],
        "locale_rule": "auto",
        "target_units": {},
        "field_mapping_overrides": {},
        "dedup_keys_override": [],
        "context_keys_override": [],
        "synonym_overrides": {},
        "task_md_summary": "",
        "inline_tables": [],
        "notes": [],
    }
    case_path = os.path.join(input_dir, "case.json")
    if os.path.isfile(case_path):
        brief["case_json_present"] = True
        raw = open(case_path, "rb").read()
        text, dec = detect_and_decode_bytes(raw)
        try:
            cj = json.loads(text)
            if isinstance(cj, dict):
                brief["case_id"] = str(cj.get("case_id") or cj.get("id") or "UNKNOWN_CASE")
                oc = cj.get("output_contract")
                brief["output_contract_raw"] = oc
                brief["output_contract_required_fields"] = extract_output_contract_fields(oc)

                for lk in ("locale", "decimal_locale", "numeric_locale", "number_locale"):
                    if isinstance(cj.get(lk), str) and cj[lk].strip():
                        val = cj[lk].strip().lower()
                        if val in ("eu", "europe", "european", "comma", "de", "fr"):
                            brief["locale_rule"] = "eu"
                        elif val in ("us", "en", "dot", "point"):
                            brief["locale_rule"] = "us"
                        else:
                            brief["locale_rule"] = val
                region = cj.get("region_rules") or cj.get("number_format") or cj.get("locale_rules")
                if isinstance(region, dict):
                    dec_sep = str(region.get("decimal_separator", "")).strip()
                    if dec_sep == ",":
                        brief["locale_rule"] = "eu"
                    elif dec_sep == ".":
                        brief["locale_rule"] = "us"

                for uk in ("target_units", "unit_targets", "unit_rules", "standard_units"):
                    if isinstance(cj.get(uk), dict):
                        brief["target_units"].update({str(k): str(v) for k, v in cj[uk].items() if isinstance(v, str)})
                for fk in ("field_mapping", "column_mapping", "schema_mapping"):
                    if isinstance(cj.get(fk), dict):
                        brief["field_mapping_overrides"].update({str(k): str(v) for k, v in cj[fk].items() if isinstance(v, str)})
                if isinstance(cj.get("dedup_keys"), list):
                    brief["dedup_keys_override"] = [str(x) for x in cj["dedup_keys"]]
                if isinstance(cj.get("context_keys"), list):
                    brief["context_keys_override"] = [str(x) for x in cj["context_keys"]]
                if isinstance(cj.get("synonyms"), dict):
                    brief["synonym_overrides"] = cj["synonyms"]

                for rk in ("records", "rows", "data", "extracted_records", "items"):
                    if isinstance(cj.get(rk), list) and cj[rk] and all(isinstance(x, dict) for x in cj[rk]):
                        brief["inline_tables"].append((f"case.json#{rk}", cj[rk]))
        except Exception as e:
            brief["notes"].append(f"Failed to parse case.json: {e}")

    task_path = os.path.join(input_dir, "task.md")
    if os.path.isfile(task_path):
        brief["task_md_present"] = True
        raw = open(task_path, "rb").read()
        text, _ = detect_and_decode_bytes(raw)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        brief["task_md_summary"] = "\n".join(lines[:40])
        if brief["locale_rule"] == "auto":
            low = text.lower()
            if "decimal comma" in low or "european decimal" in low or "逗号作为小数点" in text:
                brief["locale_rule"] = "eu"
            elif "us decimal" in low or "dot as decimal" in low:
                brief["locale_rule"] = "us"
    return brief


def sniff_csv_delimiter(sample_lines, is_tsv=False):
    if is_tsv:
        return "\t"
    non_empty = [ln for ln in sample_lines if ln.strip() and not ln.strip().startswith("#")][:10]
    if not non_empty:
        return ","
    best_delim = ","
    best_score = -1
    for delim in (",", "\t", ";", "|"):
        counts = [ln.count(delim) for ln in non_empty]
        if counts[0] == 0:
            continue
        consistent = sum(1 for c in counts if c == counts[0])
        score = consistent * 100 + counts[0]
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


def parse_csv_tsv(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    is_tsv = rel_path.lower().endswith(".tsv")
    lines = text.splitlines()
    delim = sniff_csv_delimiter(lines, is_tsv=is_tsv)
    dec_info["delimiter"] = delim

    # Skip leading pure-comment lines (#...) while tracking exact 1-based line numbers
    first_data_idx = 0
    while first_data_idx < len(lines):
        stripped = lines[first_data_idx].strip()
        if stripped and not stripped.startswith("#"):
            break
        first_data_idx += 1

    if first_data_idx >= len(lines):
        return [{
            "table_id": rel_path,
            "source_file": rel_path,
            "format": "tsv" if is_tsv else "csv",
            "encoding_info": dec_info,
            "headers": [],
            "rows": [],
            "warnings": ["Empty file or comment-only table"],
        }]

    sliced = "\n".join(lines[first_data_idx:])
    reader = csv.reader(io.StringIO(sliced), delimiter=delim)
    raw_rows = list(reader)
    if not raw_rows:
        return [{
            "table_id": rel_path,
            "source_file": rel_path,
            "format": "tsv" if is_tsv else "csv",
            "encoding_info": dec_info,
            "headers": [],
            "rows": [],
            "warnings": ["Empty CSV table"],
        }]

    raw_headers = [h.strip() for h in raw_rows[0]]
    # Ensure unique header names
    seen = Counter()
    headers = []
    for idx, h in enumerate(raw_headers):
        base = h if h else f"col_{idx + 1}"
        seen[base] += 1
        headers.append(base if seen[base] == 1 else f"{base}__{seen[base]}")

    records = []
    warnings = []
    for r_idx, row in enumerate(raw_rows[1:], start=1):
        line_no = first_data_idx + 1 + r_idx
        if not any(cell.strip() for cell in row):
            records.append({
                "input_uid": f"{rel_path}#t0#r{r_idx}",
                "source_file": rel_path,
                "table_id": rel_path,
                "source_line": line_no,
                "source_locator": f"{rel_path}:L{line_no}",
                "raw_fields": {h: "" for h in headers},
                "parse_error": "empty_row",
            })
            continue
        parse_err = None
        row_dict = {}
        if len(row) != len(headers):
            parse_err = f"ragged_row: expected {len(headers)} cols, got {len(row)}"
            warnings.append(f"Line {line_no}: {parse_err}")
        for c_idx, h in enumerate(headers):
            row_dict[h] = row[c_idx] if c_idx < len(row) else ""
        if len(row) > len(headers):
            row_dict["__extra_cols__"] = " | ".join(row[len(headers):])
        records.append({
            "input_uid": f"{rel_path}#t0#r{r_idx}",
            "source_file": rel_path,
            "table_id": rel_path,
            "source_line": line_no,
            "source_locator": f"{rel_path}:L{line_no}",
            "raw_fields": row_dict,
            "parse_error": parse_err,
        })

    return [{
        "table_id": rel_path,
        "source_file": rel_path,
        "format": "tsv" if is_tsv else "csv",
        "encoding_info": dec_info,
        "headers": headers,
        "rows": records,
        "warnings": warnings,
    }]


def parse_json_file(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    try:
        obj = json.loads(text)
    except Exception as e:
        return [{
            "table_id": rel_path,
            "source_file": rel_path,
            "format": "json",
            "encoding_info": dec_info,
            "headers": [],
            "rows": [{
                "input_uid": f"{rel_path}#t0#r1",
                "source_file": rel_path,
                "table_id": rel_path,
                "source_line": 1,
                "source_locator": f"{rel_path}:L1",
                "raw_fields": {"__raw_text__": text[:500]},
                "parse_error": f"malformed_json: {e}",
            }],
            "warnings": [f"Malformed JSON: {e}"],
        }]

    tables_raw = []
    if isinstance(obj, list):
        tables_raw.append((rel_path, obj))
    elif isinstance(obj, dict):
        found = False
        for k in ("records", "rows", "data", "items", "entries", "extracted_records", "table"):
            if isinstance(obj.get(k), list):
                tables_raw.append((f"{rel_path}#{k}", obj[k]))
                found = True
        if not found and isinstance(obj.get("tables"), dict):
            for tk, tv in obj["tables"].items():
                if isinstance(tv, list):
                    tables_raw.append((f"{rel_path}#{tk}", tv))
                    found = True
        if not found:
            for tk, tv in obj.items():
                if isinstance(tv, list) and tv and isinstance(tv[0], dict):
                    tables_raw.append((f"{rel_path}#{tk}", tv))
                    found = True
        if not found:
            tables_raw.append((rel_path, [obj]))

    out_tables = []
    for t_idx, (tid, items) in enumerate(tables_raw):
        headers = []
        seen_h = set()
        records = []
        warnings = []
        for r_idx, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                records.append({
                    "input_uid": f"{rel_path}#t{t_idx}#r{r_idx}",
                    "source_file": rel_path,
                    "table_id": tid,
                    "source_line": r_idx,
                    "source_locator": f"{tid}[{r_idx - 1}]",
                    "raw_fields": {"__raw_item__": str(item)},
                    "parse_error": "non_object_json_record",
                })
                warnings.append(f"Record {r_idx}: non-dict JSON element")
                continue
            row_dict = {}
            for k, v in item.items():
                ks = str(k)
                if ks not in seen_h:
                    seen_h.add(ks)
                    headers.append(ks)
                if v is None:
                    row_dict[ks] = ""
                elif isinstance(v, (dict, list)):
                    row_dict[ks] = json.dumps(v, ensure_ascii=False)
                else:
                    row_dict[ks] = str(v)
            records.append({
                "input_uid": f"{rel_path}#t{t_idx}#r{r_idx}",
                "source_file": rel_path,
                "table_id": tid,
                "source_line": r_idx,
                "source_locator": f"{tid}[{r_idx - 1}]",
                "raw_fields": row_dict,
                "parse_error": None,
            })
        out_tables.append({
            "table_id": tid,
            "source_file": rel_path,
            "format": "json",
            "encoding_info": dec_info,
            "headers": headers,
            "rows": records,
            "warnings": warnings,
        })
    return out_tables


def parse_jsonl_file(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    headers = []
    seen_h = set()
    records = []
    warnings = []
    r_idx = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        r_idx += 1
        try:
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError("JSONL line is not an object")
            row_dict = {}
            for k, v in item.items():
                ks = str(k)
                if ks not in seen_h:
                    seen_h.add(ks)
                    headers.append(ks)
                row_dict[ks] = "" if v is None else (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
            records.append({
                "input_uid": f"{rel_path}#t0#r{r_idx}",
                "source_file": rel_path,
                "table_id": rel_path,
                "source_line": line_no,
                "source_locator": f"{rel_path}:L{line_no}",
                "raw_fields": row_dict,
                "parse_error": None,
            })
        except Exception as e:
            warnings.append(f"Line {line_no}: malformed JSONL ({e})")
            records.append({
                "input_uid": f"{rel_path}#t0#r{r_idx}",
                "source_file": rel_path,
                "table_id": rel_path,
                "source_line": line_no,
                "source_locator": f"{rel_path}:L{line_no}",
                "raw_fields": {"__raw_line__": line},
                "parse_error": f"malformed_jsonl: {e}",
            })
    return [{
        "table_id": rel_path,
        "source_file": rel_path,
        "format": "jsonl",
        "encoding_info": dec_info,
        "headers": headers,
        "rows": records,
        "warnings": warnings,
    }]


def _xlsx_col_to_index(col_ref):
    letters = re.match(r"([A-Za-z]+)", col_ref)
    if not letters:
        return 0
    idx = 0
    for ch in letters.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def parse_xlsx_stdlib(filepath, rel_path):
    """Pure stdlib XLSX parser via zipfile + ElementTree."""
    tables = []
    with zipfile.ZipFile(filepath, "r") as zf:
        names = set(zf.namelist())
        shared_strings = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = []
                    for t in si.iter():
                        if t.tag.endswith("}t") or t.tag == "t":
                            if t.text:
                                parts.append(t.text)
                    shared_strings.append("".join(parts))

        sheet_entries = []
        if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
            rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            rid_to_target = {}
            for rel in rels_root:
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target", "")
                if rid:
                    if not target.startswith("xl/"):
                        target = "xl/" + target.lstrip("/")
                    rid_to_target[rid] = target
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            for sh in wb_root.iter():
                if sh.tag.endswith("}sheet") or sh.tag == "sheet":
                    sname = sh.attrib.get("name", "Sheet")
                    rid = None
                    for ak, av in sh.attrib.items():
                        if ak.endswith("}id") or ak == "r:id":
                            rid = av
                            break
                    target = rid_to_target.get(rid)
                    if target and target in names:
                        sheet_entries.append((sname, target))
        if not sheet_entries:
            for nm in sorted(names):
                if nm.startswith("xl/worksheets/sheet") and nm.endswith(".xml"):
                    sheet_entries.append((os.path.basename(nm), nm))

        for s_idx, (sname, spath) in enumerate(sheet_entries):
            root = ET.fromstring(zf.read(spath))
            grid = []
            for row_el in root.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                row_num = int(row_el.attrib.get("r", len(grid) + 1))
                row_cells = {}
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    col_i = _xlsx_col_to_index(ref) if ref else len(row_cells)
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        parts = [t.text for t in c_el.iter() if (t.tag.endswith("}t") or t.tag == "t") and t.text]
                        val = "".join(parts)
                    else:
                        v_el = None
                        for ch in c_el:
                            if ch.tag.endswith("}v") or ch.tag == "v":
                                v_el = ch
                                break
                        if v_el is not None and v_el.text is not None:
                            if ctype == "s":
                                si_i = int(v_el.text)
                                val = shared_strings[si_i] if 0 <= si_i < len(shared_strings) else v_el.text
                            elif ctype == "b":
                                val = "TRUE" if v_el.text == "1" else "FALSE"
                            else:
                                val = v_el.text
                    row_cells[col_i] = val
                if row_cells:
                    max_c = max(row_cells.keys()) + 1
                    grid.append((row_num, [row_cells.get(i, "") for i in range(max_c)]))

            tid = f"{rel_path}!{sname}"
            if not grid:
                tables.append({
                    "table_id": tid,
                    "source_file": rel_path,
                    "format": "xlsx(stdlib)",
                    "encoding_info": {"encoding": "xlsx-xml", "has_bom": False, "has_crlf": False},
                    "headers": [],
                    "rows": [],
                    "warnings": ["Empty worksheet"],
                })
                continue

            header_row_num, raw_headers = grid[0]
            headers = [h.strip() or f"col_{i+1}" for i, h in enumerate(raw_headers)]
            records = []
            for r_i, (excel_row, vals) in enumerate(grid[1:], start=1):
                row_dict = {h: (vals[i] if i < len(vals) else "") for i, h in enumerate(headers)}
                if len(vals) > len(headers):
                    row_dict["__extra_cols__"] = " | ".join(vals[len(headers):])
                records.append({
                    "input_uid": f"{rel_path}#t{s_idx}#r{r_i}",
                    "source_file": rel_path,
                    "table_id": tid,
                    "source_line": excel_row,
                    "source_locator": f"{tid}:R{excel_row}",
                    "raw_fields": row_dict,
                    "parse_error": None if any(str(v).strip() for v in row_dict.values()) else "empty_row",
                })
            tables.append({
                "table_id": tid,
                "source_file": rel_path,
                "format": "xlsx(stdlib)",
                "encoding_info": {"encoding": "xlsx-xml", "has_bom": False, "has_crlf": False},
                "headers": headers,
                "rows": records,
                "warnings": [],
            })
    return tables


def parse_xlsx_file(filepath, rel_path):
    try:
        import openpyxl  # type: ignore
        wb = openpyxl.load_workbook(filepath, data_only=True, read_only=True)
        tables = []
        for s_idx, sname in enumerate(wb.sheetnames):
            ws = wb[sname]
            tid = f"{rel_path}!{sname}"
            all_rows = []
            for r_num, row in enumerate(ws.iter_rows(values_only=True), start=1):
                vals = ["" if v is None else str(v) for v in row]
                if any(v.strip() for v in vals):
                    all_rows.append((r_num, vals))
            if not all_rows:
                tables.append({
                    "table_id": tid, "source_file": rel_path, "format": "xlsx(openpyxl)",
                    "encoding_info": {"encoding": "xlsx", "has_bom": False, "has_crlf": False},
                    "headers": [], "rows": [], "warnings": ["Empty worksheet"],
                })
                continue
            headers = [h.strip() or f"col_{i+1}" for i, h in enumerate(all_rows[0][1])]
            records = []
            for r_i, (r_num, vals) in enumerate(all_rows[1:], start=1):
                row_dict = {h: (vals[i] if i < len(vals) else "") for i, h in enumerate(headers)}
                records.append({
                    "input_uid": f"{rel_path}#t{s_idx}#r{r_i}",
                    "source_file": rel_path,
                    "table_id": tid,
                    "source_line": r_num,
                    "source_locator": f"{tid}:R{r_num}",
                    "raw_fields": row_dict,
                    "parse_error": None,
                })
            tables.append({
                "table_id": tid, "source_file": rel_path, "format": "xlsx(openpyxl)",
                "encoding_info": {"encoding": "xlsx", "has_bom": False, "has_crlf": False},
                "headers": headers, "rows": records, "warnings": [],
            })
        wb.close()
        return tables
    except Exception:
        return parse_xlsx_stdlib(filepath, rel_path)


def _split_md_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_markdown_tables(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    lines = text.splitlines()
    sep_re = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")
    tables = []
    i = 0
    t_idx = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and sep_re.match(lines[i + 1]):
            headers = _split_md_row(lines[i])
            j = i + 2
            records = []
            r_i = 0
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                vals = _split_md_row(lines[j])
                r_i += 1
                row_dict = {h: (vals[k] if k < len(vals) else "") for k, h in enumerate(headers)}
                parse_err = None if len(vals) == len(headers) else f"ragged_md_row: expected {len(headers)}, got {len(vals)}"
                records.append({
                    "input_uid": f"{rel_path}#t{t_idx}#r{r_i}",
                    "source_file": rel_path,
                    "table_id": f"{rel_path}#table_{t_idx + 1}",
                    "source_line": j + 1,
                    "source_locator": f"{rel_path}:L{j + 1}",
                    "raw_fields": row_dict,
                    "parse_error": parse_err,
                })
                j += 1
            tables.append({
                "table_id": f"{rel_path}#table_{t_idx + 1}",
                "source_file": rel_path,
                "format": "markdown_table",
                "encoding_info": dec_info,
                "headers": headers,
                "rows": records,
                "warnings": [],
            })
            t_idx += 1
            i = j
        else:
            i += 1
    return tables


def _clean_latex_cell(cell):
    s = cell.strip()
    s = re.sub(r"\\multicolumn\{\d+\}\{[^}]*\}\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\textbf\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\textit\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\mathrm\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = s.replace(r"\pm", "±").replace(r"\times", "×").replace(r"\mu", "μ").replace(r"\deg", "°")
    s = s.replace(r"\%", "%").replace(r"\_", "_").replace(r"\&", "&")
    s = re.sub(r"\$([^$]*)\$", r"\1", s)
    return s.strip()


def parse_latex_tables(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    tab_re = re.compile(
        r"\\begin\{(tabular|tabularx|longtable)\}(?:\{[^}]*\})?\{[^}]*\}(.*?)\\end\{\1\}",
        re.S,
    )
    tables = []
    for t_idx, m in enumerate(tab_re.finditer(text)):
        start_line = text[:m.start()].count("\n") + 1
        body = m.group(2)
        # Strip LaTeX comments
        body_no_comments = "\n".join(re.sub(r"(?<!\\)%.*$", "", ln) for ln in body.splitlines())
        # Remove horizontal rules
        body_clean = re.sub(r"\\(?:toprule|midrule|bottomrule|hline|cline\{[^}]*\}|cmidrule(?:\([^)]*\))?\{[^}]*\})", "", body_no_comments)
        raw_rows = re.split(r"\\\\(?:\s*\[[^\]]*\])?", body_clean)
        parsed_rows = []
        for rr in raw_rows:
            if "&" not in rr:
                continue
            cells = [_clean_latex_cell(c) for c in re.split(r"(?<!\\)&", rr)]
            if any(c for c in cells):
                parsed_rows.append(cells)
        if not parsed_rows:
            continue
        headers = [h or f"col_{i+1}" for i, h in enumerate(parsed_rows[0])]
        records = []
        for r_i, vals in enumerate(parsed_rows[1:], start=1):
            row_dict = {h: (vals[k] if k < len(vals) else "") for k, h in enumerate(headers)}
            parse_err = None if len(vals) == len(headers) else f"ragged_tex_row: expected {len(headers)}, got {len(vals)}"
            records.append({
                "input_uid": f"{rel_path}#t{t_idx}#r{r_i}",
                "source_file": rel_path,
                "table_id": f"{rel_path}#tabular_{t_idx + 1}",
                "source_line": start_line + r_i,
                "source_locator": f"{rel_path}:L{start_line}+row{r_i}",
                "raw_fields": row_dict,
                "parse_error": parse_err,
            })
        tables.append({
            "table_id": f"{rel_path}#tabular_{t_idx + 1}",
            "source_file": rel_path,
            "format": "latex_tabular",
            "encoding_info": dec_info,
            "headers": headers,
            "rows": records,
            "warnings": [],
        })
    return tables


def parse_xml_file(filepath, rel_path):
    raw = open(filepath, "rb").read()
    text, dec_info = detect_and_decode_bytes(raw)
    try:
        root = ET.fromstring(text)
    except Exception as e:
        return [{
            "table_id": rel_path, "source_file": rel_path, "format": "xml",
            "encoding_info": dec_info, "headers": [], "rows": [],
            "warnings": [f"Malformed XML: {e}"],
        }]

    # Find repeating record elements (only descend into wrapper if its children are themselves structured records)
    candidates = list(root)
    if len(candidates) == 1 and list(candidates[0]) and any(len(list(gc)) > 0 or bool(gc.attrib) for gc in candidates[0]):
        candidates = list(candidates[0])
    headers = []
    seen_h = set()
    records = []
    for r_i, elem in enumerate(candidates, start=1):
        row_dict = {}
        for ak, av in elem.attrib.items():
            key = f"@{ak}"
            if key not in seen_h:
                seen_h.add(key)
                headers.append(key)
            row_dict[key] = av
        for ch in elem:
            tag = ch.tag.split("}")[-1]
            if tag not in seen_h:
                seen_h.add(tag)
                headers.append(tag)
            row_dict[tag] = (ch.text or "").strip()
        if not row_dict and (elem.text or "").strip():
            tag = elem.tag.split("}")[-1]
            if tag not in seen_h:
                seen_h.add(tag)
                headers.append(tag)
            row_dict[tag] = elem.text.strip()
        records.append({
            "input_uid": f"{rel_path}#t0#r{r_i}",
            "source_file": rel_path,
            "table_id": rel_path,
            "source_line": r_i,
            "source_locator": f"{rel_path}#elem[{r_i - 1}]",
            "raw_fields": row_dict,
            "parse_error": None,
        })
    return [{
        "table_id": rel_path, "source_file": rel_path, "format": "xml",
        "encoding_info": dec_info, "headers": headers, "rows": records, "warnings": [],
    }]


def parse_pdf_document(filepath, rel_path):
    """Extract per-page text and tables from PDF with graceful multi-backend fallback."""
    doc_entry = {
        "source_file": rel_path,
        "format": "pdf",
        "backend": "none",
        "page_count": 0,
        "pages": [],
        "warnings": [],
    }
    # Backend 1: PyMuPDF (pymupdf / legacy fitz)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(filepath)
        doc_entry["backend"] = "pymupdf"
        doc_entry["page_count"] = len(doc)
        for pno, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            doc_entry["pages"].append({
                "page": pno,
                "locator": f"{rel_path}:p.{pno}",
                "char_count": len(txt),
                "text": txt,
            })
        doc.close()
        return doc_entry
    except Exception:
        pass

    # Backend 2: pdfplumber
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(filepath) as pdf:
            doc_entry["backend"] = "pdfplumber"
            doc_entry["page_count"] = len(pdf.pages)
            for pno, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                doc_entry["pages"].append({
                    "page": pno,
                    "locator": f"{rel_path}:p.{pno}",
                    "char_count": len(txt),
                    "text": txt,
                })
        return doc_entry
    except Exception:
        pass

    # Backend 3: pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(filepath)
            doc_entry["backend"] = mod_name
            doc_entry["page_count"] = len(reader.pages)
            for pno, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                doc_entry["pages"].append({
                    "page": pno,
                    "locator": f"{rel_path}:p.{pno}",
                    "char_count": len(txt),
                    "text": txt,
                })
            return doc_entry
        except Exception:
            continue

    # Backend 4: pdftotext CLI
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            res = subprocess.run(
                [pdftotext, "-layout", filepath, "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if res.returncode == 0:
                doc_entry["backend"] = "pdftotext"
                raw_pages = res.stdout.split("\x0c")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                doc_entry["page_count"] = len(raw_pages)
                for pno, txt in enumerate(raw_pages, start=1):
                    doc_entry["pages"].append({
                        "page": pno,
                        "locator": f"{rel_path}:p.{pno}",
                        "char_count": len(txt),
                        "text": txt,
                    })
                return doc_entry
        except Exception as e:
            doc_entry["warnings"].append(f"pdftotext failed: {e}")

    doc_entry["warnings"].append(
        "No PDF extraction backend available (tried pymupdf, pdfplumber, pypdf, PyPDF2, pdftotext); "
        "PDF text could not be extracted automatically."
    )
    return doc_entry


def build_sentinel_lookup(rules):
    lookup = {}
    for reason, items in rules.get("missing_sentinels", {}).items():
        for it in items:
            lookup[str(it).strip().lower()] = reason
    return lookup


def classify_cell_format(val, sentinel_lookup):
    s = str(val).strip()
    if s.lower() in sentinel_lookup:
        return ("missing", sentinel_lookup[s.lower()], None)
    if PM_RE.match(s):
        m = PM_RE.match(s)
        return ("mean_pm_error", None, (m.group(3) or "").strip() or None)
    if CI_IQR_RE.match(s):
        m = CI_IQR_RE.match(s)
        return ("ci_or_iqr", None, (m.group(4) or "").strip() or None)
    if INEQ_RE.match(s):
        m = INEQ_RE.match(s)
        return ("censored_inequality", None, (m.group(3) or "").strip() or None)
    if PCT_RE.match(s):
        return ("percentage", None, "%")
    # Check plain number before range so negative numbers aren't misread as ranges
    if PLAIN_NUM_UNIT_RE.match(s):
        m = PLAIN_NUM_UNIT_RE.match(s)
        num_part, unit_part = m.group(1), (m.group(2) or "").strip()
        if not unit_part:
            if SCI_RE.search(num_part):
                return ("scientific_notation", None, None)
            if US_THOUSANDS_RE.match(num_part):
                return ("us_thousands", None, None)
            if EU_DECIMAL_RE.match(num_part):
                return ("eu_decimal_comma", None, None)
            if AMBIG_COMMA_3_RE.match(num_part):
                return ("ambiguous_comma_3digit", None, None)
            return ("plain_number", None, None)
        # Check if it's actually a range like "10 to 20 mg/L" or "10 - 20 mg/L"
        rm = RANGE_RE.match(s)
        if rm:
            return ("numeric_range", None, (rm.group(3) or "").strip() or None)
        return ("number_with_embedded_unit", None, unit_part)
    if RANGE_RE.match(s):
        m = RANGE_RE.match(s)
        return ("numeric_range", None, (m.group(3) or "").strip() or None)
    return ("text", None, None)


def profile_table(table, sentinel_lookup, rules):
    headers = table["headers"]
    rows = table["rows"]
    col_profiles = {}
    mojibake_hits = []
    replacement_hits = []
    row_hashes = defaultdict(list)

    # Identify likely alias/entity/doi/unit columns
    alias_rev = {}
    for canon, aliases in rules.get("canonical_field_aliases", {}).items():
        for a in aliases:
            alias_rev[normalize_key(a)] = canon

    entity_norm_map = defaultdict(set)

    for h in headers:
        fmt_counts = Counter()
        missing_variants = Counter()
        embedded_units = Counter()
        date_formats = Counter()
        doi_formats = Counter()
        cas_count = 0
        non_empty = 0
        distinct_vals = Counter()
        col_canon = alias_rev.get(normalize_key(h))

        for rec in rows:
            raw_val = rec["raw_fields"].get(h, "")
            loc = rec["source_locator"]
            if has_mojibake(raw_val):
                mojibake_hits.append({"locator": loc, "column": h, "raw_value": raw_val})
            if "\ufffd" in raw_val:
                replacement_hits.append({"locator": loc, "column": h, "raw_value": raw_val})

            s = raw_val.strip()
            if s:
                non_empty += 1
                distinct_vals[s] += 1
            fmt, miss_reason, emb_unit = classify_cell_format(raw_val, sentinel_lookup)
            fmt_counts[fmt] += 1
            if fmt == "missing":
                missing_variants[f"{miss_reason}:'{raw_val}'"] += 1
            if emb_unit:
                embedded_units[emb_unit] += 1

            if s:
                if DOI_RE.search(s):
                    doi_formats["url_or_prefix_doi"] += 1
                elif BARE_DOI_RE.match(s):
                    doi_formats["bare_doi"] += 1
                if CAS_RE.match(s):
                    cas_count += 1
                if ISO_DATE_RE.match(s):
                    date_formats["YYYY-MM-DD"] += 1
                elif SLASH_DATE_RE.match(s):
                    date_formats["MM/DD/YYYY_or_DD/MM/YYYY"] += 1
                elif DOT_DATE_RE.match(s):
                    date_formats["DD.MM.YYYY"] += 1
                elif MONTH_DATE_RE.match(s):
                    date_formats["Month_DD_YYYY"] += 1

                if col_canon in ("entity", "metric"):
                    simplified = re.sub(r"[\s_\-()]+", "", s.lower())
                    entity_norm_map[(h, simplified)].add(s)

        # Infer column numeric locale
        eu_cnt = fmt_counts["eu_decimal_comma"]
        us_cnt = fmt_counts["us_thousands"]
        if eu_cnt > 0 and us_cnt > 0:
            inferred_locale = "mixed"
        elif eu_cnt > 0:
            inferred_locale = "eu"
        elif us_cnt > 0:
            inferred_locale = "us"
        else:
            inferred_locale = "neutral"

        col_profiles[h] = {
            "inferred_canonical_role": col_canon,
            "non_empty_count": non_empty,
            "distinct_count": len(distinct_vals),
            "format_distribution": dict(fmt_counts),
            "inferred_numeric_locale": inferred_locale,
            "missing_sentinel_variants": dict(missing_variants),
            "embedded_units_detected": dict(embedded_units),
            "unit_values_if_unit_col": dict(distinct_vals) if col_canon == "unit" else {},
            "doi_format_variants": dict(doi_formats),
            "date_format_variants": dict(date_formats),
            "cas_matches": cas_count,
            "sample_values": [k for k, _ in distinct_vals.most_common(5)],
        }

    # Exact duplicate row detection
    for rec in rows:
        sig = json.dumps(rec["raw_fields"], sort_keys=True, ensure_ascii=False)
        row_hashes[sig].append(rec["input_uid"])
    exact_dup_groups = [uids for uids in row_hashes.values() if len(uids) > 1]

    # Alias drift clusters (same simplified string, multiple raw variants)
    alias_drift = []
    for (col, simp), variants in sorted(entity_norm_map.items()):
        if len(variants) > 1:
            alias_drift.append({"column": col, "normalized_key": simp, "raw_variants": sorted(variants)})

    return {
        "table_id": table["table_id"],
        "source_file": table["source_file"],
        "format": table["format"],
        "encoding_info": table["encoding_info"],
        "row_count": len(rows),
        "column_count": len(headers),
        "headers": headers,
        "warnings": table["warnings"],
        "parse_error_rows": [r["input_uid"] for r in rows if r.get("parse_error")],
        "mojibake_cells": mojibake_hits,
        "replacement_char_cells": replacement_hits,
        "exact_duplicate_groups": exact_dup_groups,
        "exact_duplicate_extra_rows": sum(len(g) - 1 for g in exact_dup_groups),
        "alias_drift_clusters": alias_drift,
        "columns": col_profiles,
    }


def main():
    ap = argparse.ArgumentParser(
        description="Profile all tabular, structured, and document inputs under --input-dir."
    )
    ap.add_argument("--input-dir", required=True, help="Directory containing case.json, task.md, and source files")
    ap.add_argument("--work-dir", required=True, help="Scratch work directory for profile & intermediate outputs")
    ap.add_argument("--rules", default=DEFAULT_RULES_PATH, help="Path to unit_schema_rules.json")
    ap.add_argument("--include-task-tables", action="store_true", help="Also parse Markdown tables inside task.md")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    rules = load_rules(args.rules)
    sentinel_lookup = build_sentinel_lookup(rules)
    case_brief = parse_case_inputs(args.input_dir)

    all_tables = []
    source_docs = []
    skipped_files = []

    # Inline tables from case.json if any
    for t_idx, (tid, items) in enumerate(case_brief["inline_tables"]):
        headers = []
        seen = set()
        recs = []
        for r_i, item in enumerate(items, start=1):
            row_dict = {}
            for k, v in item.items():
                ks = str(k)
                if ks not in seen:
                    seen.add(ks)
                    headers.append(ks)
                row_dict[ks] = "" if v is None else str(v)
            recs.append({
                "input_uid": f"{tid}#r{r_i}",
                "source_file": "case.json",
                "table_id": tid,
                "source_line": r_i,
                "source_locator": f"{tid}[{r_i - 1}]",
                "raw_fields": row_dict,
                "parse_error": None,
            })
        all_tables.append({
            "table_id": tid, "source_file": "case.json", "format": "case_json_inline",
            "encoding_info": {"encoding": "utf-8", "has_bom": False, "has_crlf": False},
            "headers": headers, "rows": recs, "warnings": [],
        })

    # Walk --input-dir deterministically
    discovered_files = []
    for root, dirs, files in os.walk(args.input_dir):
        dirs.sort()
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, args.input_dir).replace("\\", "/")
            discovered_files.append((rel, fp))

    for rel, fp in discovered_files:
        low = rel.lower()
        base_low = os.path.basename(low)
        if base_low == "case.json":
            continue
        if base_low == "task.md" and not args.include_task_tables:
            continue

        if low.endswith((".csv", ".tsv")):
            all_tables.extend(parse_csv_tsv(fp, rel))
        elif low.endswith(".json"):
            all_tables.extend(parse_json_file(fp, rel))
        elif low.endswith((".jsonl", ".ndjson")):
            all_tables.extend(parse_jsonl_file(fp, rel))
        elif low.endswith(".xlsx"):
            all_tables.extend(parse_xlsx_file(fp, rel))
        elif low.endswith(".md"):
            md_tabs = parse_markdown_tables(fp, rel)
            if md_tabs:
                all_tables.extend(md_tabs)
            else:
                raw = open(fp, "rb").read()
                txt, _ = detect_and_decode_bytes(raw)
                source_docs.append({
                    "source_file": rel, "format": "markdown_text", "backend": "stdlib",
                    "page_count": 1,
                    "pages": [{"page": 1, "locator": f"{rel}:L1", "char_count": len(txt), "text": txt}],
                    "warnings": [],
                })
        elif low.endswith(".tex"):
            tex_tabs = parse_latex_tables(fp, rel)
            if tex_tabs:
                all_tables.extend(tex_tabs)
            else:
                raw = open(fp, "rb").read()
                txt, _ = detect_and_decode_bytes(raw)
                source_docs.append({
                    "source_file": rel, "format": "latex_text", "backend": "stdlib",
                    "page_count": 1,
                    "pages": [{"page": 1, "locator": f"{rel}:L1", "char_count": len(txt), "text": txt}],
                    "warnings": [],
                })
        elif low.endswith(".xml"):
            all_tables.extend(parse_xml_file(fp, rel))
        elif low.endswith(".pdf"):
            source_docs.append(parse_pdf_document(fp, rel))
        elif low.endswith(".txt"):
            raw = open(fp, "rb").read()
            txt, _ = detect_and_decode_bytes(raw)
            lines = [ln for ln in txt.splitlines() if ln.strip()]
            if len(lines) >= 2 and lines[0].count("\t") >= 2 and lines[1].count("\t") == lines[0].count("\t"):
                all_tables.extend(parse_csv_tsv(fp, rel))
            else:
                source_docs.append({
                    "source_file": rel, "format": "plain_text", "backend": "stdlib",
                    "page_count": 1,
                    "pages": [{"page": 1, "locator": f"{rel}:L1", "char_count": len(txt), "text": txt}],
                    "warnings": [],
                })
        else:
            skipped_files.append({"source_file": rel, "reason": "unsupported_extension"})

    # Profile tables and collect all extracted records
    table_profiles = []
    all_records = []
    for tbl in all_tables:
        table_profiles.append(profile_table(tbl, sentinel_lookup, rules))
        all_records.extend(tbl["rows"])

    # Write outputs
    case_brief_out = {k: v for k, v in case_brief.items() if k != "inline_tables"}
    case_brief_out["inline_table_count"] = len(case_brief["inline_tables"])
    case_brief_out["discovered_files"] = [rel for rel, _ in discovered_files]
    case_brief_out["generated_at"] = utc_now_iso()

    with open(os.path.join(args.work_dir, "case_brief.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(case_brief_out, f, indent=2, ensure_ascii=False)

    extracted_payload = {
        "case_id": case_brief["case_id"],
        "generated_at": utc_now_iso(),
        "total_input_rows": len(all_records),
        "tables_summary": [
            {
                "table_id": t["table_id"],
                "source_file": t["source_file"],
                "format": t["format"],
                "headers": t["headers"],
                "row_count": len(t["rows"]),
            }
            for t in all_tables
        ],
        "records": all_records,
    }
    with open(os.path.join(args.work_dir, "extracted_records.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(extracted_payload, f, indent=2, ensure_ascii=False)

    profile_payload = {
        "case_id": case_brief["case_id"],
        "generated_at": utc_now_iso(),
        "input_dir": os.path.abspath(args.input_dir),
        "total_tables": len(table_profiles),
        "total_input_rows": len(all_records),
        "total_source_docs": len(source_docs),
        "skipped_files": skipped_files,
        "summary": {
            "total_mojibake_cells": sum(len(tp["mojibake_cells"]) for tp in table_profiles),
            "total_replacement_char_cells": sum(len(tp["replacement_char_cells"]) for tp in table_profiles),
            "total_parse_error_rows": sum(len(tp["parse_error_rows"]) for tp in table_profiles),
            "total_exact_duplicate_extra_rows": sum(tp["exact_duplicate_extra_rows"] for tp in table_profiles),
            "total_alias_drift_clusters": sum(len(tp["alias_drift_clusters"]) for tp in table_profiles),
        },
        "tables": table_profiles,
    }
    with open(os.path.join(args.work_dir, "data_profile.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(profile_payload, f, indent=2, ensure_ascii=False)

    if source_docs:
        with open(os.path.join(args.work_dir, "source_docs_index.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(
                {"case_id": case_brief["case_id"], "generated_at": utc_now_iso(), "documents": source_docs},
                f,
                indent=2,
                ensure_ascii=False,
            )

    print(
        f"[PROFILE OK] case_id={case_brief['case_id']} tables={len(table_profiles)} "
        f"input_rows={len(all_records)} source_docs={len(source_docs)} "
        f"mojibake={profile_payload['summary']['total_mojibake_cells']} "
        f"exact_dup_extra={profile_payload['summary']['total_exact_duplicate_extra_rows']}"
    )


if __name__ == "__main__":
    main()
