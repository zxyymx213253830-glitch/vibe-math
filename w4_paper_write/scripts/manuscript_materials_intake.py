#!/usr/bin/env python3
"""Script 1: Deterministic multi-format academic manuscript materials intake.

Reads /input/case.json, /input/task.md, and all source materials under /input/
(.csv, .tsv, .json, .yaml/.yml, .log, .bib, .ris, .md, .txt, .tex, .pdf, .docx,
.py, and figure image assets) to produce:
  - <work_dir>/case_brief.json
  - <work_dir>/materials_index.json

Python 3.8+ standard library baseline with graceful optional PDF/YAML backends.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_VERSION = "1.0.0"

SKIP_DIRS = {".git", "__pycache__", ".ipynb_checkpoints", "node_modules", ".venv"}
TEXT_EXTS = {".md", ".txt", ".tex", ".rst", ".log", ".out", ".py", ".r", ".sh"}
TABLE_EXTS = {".csv", ".tsv"}
CONFIG_EXTS = {".json", ".yaml", ".yml"}
BIB_EXTS = {".bib", ".ris"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff", ".webp", ".eps", ".bmp"}

SECTION_HINTS = [
    ("abstract", ["abstract", "摘要"]),
    ("introduction", ["introduction", "引言", "绪论"]),
    ("related_work", ["related work", "literature review", "相关工作", "文献综述"]),
    ("methods", ["methods", "methodology", "materials and methods", "experimental setup", "方法", "研究方法", "实验设计"]),
    ("results", ["results", "experiments", "findings", "结果", "实验结果"]),
    ("discussion", ["discussion", "讨论"]),
    ("limitations", ["limitations", "局限性", "研究局限"]),
    ("conclusion", ["conclusion", "conclusions", "结论", "总结"]),
    ("declarations", ["data availability", "code availability", "ethics", "competing interests", "数据可得性", "伦理声明", "声明"]),
    ("references", ["references", "bibliography", "参考文献"]),
]


def norm_relpath(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_read_text(path: Path, max_chars: int) -> Tuple[str, bool, str]:
    raw = path.read_bytes()
    encoding = "utf-8"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            encoding = enc
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
        encoding = "utf-8-replace"
    truncated = len(text) > max_chars
    if truncated:
        head = int(max_chars * 0.8)
        tail = max_chars - head
        text = text[:head] + "\n... [TRUNCATED_BY_INTAKE_LIMIT] ...\n" + text[-tail:]
    return text, truncated, encoding


def detect_runtime_capabilities() -> Dict[str, Any]:
    py_mods = {}
    for mod in ("fitz", "pdfplumber", "pypdf", "PyPDF2", "yaml", "docx", "openpyxl"):
        try:
            __import__(mod)
            py_mods[mod] = True
        except Exception:
            py_mods[mod] = False
    cli_tools = {}
    for cmd in ("pdftotext", "pdftoppm", "tesseract", "pdflatex", "xelatex", "soffice", "libreoffice", "pandoc"):
        cli_tools[cmd] = shutil.which(cmd) is not None
    return {"python_version": sys.version.split()[0], "python_modules": py_mods, "cli_tools": cli_tools}


def parse_float_token(tok: str) -> Optional[float]:
    s = tok.strip().replace(",", "")
    if not s:
        return None
    if s.endswith("%"):
        s = s[:-1].strip()
    try:
        val = float(s)
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    except ValueError:
        return None


def parse_number_cell(cell: str) -> List[Tuple[float, str, str]]:
    """Extract (numeric_value, raw_token, kind) from a table cell like '91.2 ± 0.4%' or '1.2e-4'."""
    results: List[Tuple[float, str, str]] = []
    text = cell.strip()
    if not text:
        return results
    # Pattern: mean ± err or mean +/- err
    pm = re.match(
        r"^\s*([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?:±|\+/-|\+-)\s*"
        r"(\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(%|[a-zA-Z/°µμ]+)?\s*$",
        text,
    )
    if pm:
        v1 = parse_float_token(pm.group(1))
        v2 = parse_float_token(pm.group(2))
        unit = pm.group(3) or ""
        if v1 is not None:
            results.append((v1, pm.group(1) + unit, "value"))
        if v2 is not None:
            results.append((v2, pm.group(2) + unit, "uncertainty"))
        return results

    # Pattern: value (ci_low, ci_high) or [ci_low, ci_high]
    ci = re.match(
        r"^\s*([+-]?\d+(?:\.\d+)?)\s*[\(\[]\s*([+-]?\d+(?:\.\d+)?)\s*[-–,]\s*([+-]?\d+(?:\.\d+)?)\s*[\)\]]\s*(%)?\s*$",
        text,
    )
    if ci:
        for idx, kind in ((1, "value"), (2, "ci_low"), (3, "ci_high")):
            v = parse_float_token(ci.group(idx))
            if v is not None:
                results.append((v, ci.group(idx) + (ci.group(4) or ""), kind))
        return results

    # Single number with optional unit or significance stars
    single = re.match(
        r"^\s*([<>≤≥]?\s*[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(%|[a-zA-Z/°µμ²³]+)?\s*\*?\*?\*?\s*$",
        text,
    )
    if single:
        raw_num = re.sub(r"^[<>≤≥]\s*", "", single.group(1))
        v = parse_float_token(raw_num)
        if v is not None:
            results.append((v, raw_num + (single.group(2) or ""), "value"))
    return results


def extract_unit_from_header(header: str) -> str:
    m = re.search(r"[\(\[（]([^()\[\]（）]{1,20})[\)\]）]", header)
    if m:
        return m.group(1).strip()
    if "%" in header:
        return "%"
    return ""


def parse_simple_yaml(text: str) -> Tuple[Any, Dict[str, int]]:
    """Stdlib line-aware YAML subset parser (nested mappings, lists, scalars)."""
    line_map: Dict[str, int] = {}
    lines = text.splitlines()

    def parse_scalar(val: str) -> Any:
        s = val.strip()
        if not s:
            return ""
        # Strip unquoted inline comment
        if s[0] not in ("'", '"') and " #" in s:
            s = s.split(" #", 1)[0].strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            return s[1:-1]
        if s.startswith("[") and s.endswith("]"):
            inner = s[1:-1].strip()
            if not inner:
                return []
            return [parse_scalar(x) for x in inner.split(",")]
        low = s.lower()
        if low in ("true", "yes"):
            return True
        if low in ("false", "no"):
            return False
        if low in ("null", "none", "~"):
            return None
        try:
            if re.match(r"^[+-]?\d+$", s):
                return int(s)
            if re.match(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+|\d+\.\d+[eE][+-]?\d+)$", s):
                return float(s)
        except ValueError:
            pass
        return s

    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any, str]] = [(-1, root, "")]
    for lineno, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or stripped in ("---", "..."):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        prefix = stack[-1][2]

        if stripped.startswith("- "):
            item_str = stripped[2:].strip()
            if isinstance(parent, dict):
                # Convert last empty key or attach to _list
                lst = parent.setdefault("_items", [])
                parent = lst
            if isinstance(parent, list):
                if ":" in item_str and not item_str.startswith(("'", '"', "http")):
                    k, v = item_str.split(":", 1)
                    obj: Dict[str, Any] = {k.strip(): parse_scalar(v)}
                    parent.append(obj)
                    path = f"{prefix}[{len(parent)-1}].{k.strip()}"
                    line_map[path] = lineno
                    stack.append((indent, obj, f"{prefix}[{len(parent)-1}]"))
                else:
                    parent.append(parse_scalar(item_str))
                    line_map[f"{prefix}[{len(parent)-1}]"] = lineno
            continue

        if ":" in stripped:
            key, val = stripped.split(":", 1)
            key = key.strip().strip("'\"")
            val = val.strip()
            full_key = f"{prefix}.{key}" if prefix else key
            if val == "":
                # Peek next non-empty line to see if list or dict
                container: Any = {}
                for nxt in lines[lineno:]:
                    ns = nxt.strip()
                    if not ns or ns.startswith("#"):
                        continue
                    if ns.startswith("- "):
                        container = []
                    break
                if isinstance(parent, dict):
                    parent[key] = container
                    line_map[full_key] = lineno
                    stack.append((indent, container, full_key))
            else:
                parsed = parse_scalar(val)
                if isinstance(parent, dict):
                    parent[key] = parsed
                    line_map[full_key] = lineno
    return root, line_map


def flatten_structured(
    obj: Any,
    relpath: str,
    prefix: str = "",
    line_map: Optional[Dict[str, int]] = None,
    raw_lines: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{prefix}.{k}" if prefix else str(k)
            items.extend(flatten_structured(v, relpath, sub, line_map, raw_lines))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            sub = f"{prefix}[{idx}]"
            items.extend(flatten_structured(v, relpath, sub, line_map, raw_lines))
    else:
        lineno = None
        if line_map and prefix in line_map:
            lineno = line_map[prefix]
        elif raw_lines and prefix:
            leaf = prefix.split(".")[-1].split("[")[0]
            pat = re.compile(rf'["\']?{re.escape(leaf)}["\']?\s*:')
            for i, ln in enumerate(raw_lines, start=1):
                if pat.search(ln):
                    lineno = i
                    break
        loc = f"{relpath}:L{lineno}" if lineno else f"{relpath}:{prefix}"
        items.append({"key": prefix, "value": obj, "locator": loc, "file": relpath})
    return items


def compute_table_deltas(
    table_id: str,
    relpath: str,
    headers: List[str],
    rows: List[Tuple[int, List[str]]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract numeric index entries, column stats, and baseline/pairwise deltas from a parsed table."""
    num_entries: List[Dict[str, Any]] = []
    deltas: List[Dict[str, Any]] = []
    col_stats: List[Dict[str, Any]] = []

    if not headers or not rows:
        return num_entries, deltas, col_stats

    units = [extract_unit_from_header(h) for h in headers]
    # Matrix of primary float per (row_idx, col_idx)
    grid: Dict[Tuple[int, int], float] = {}
    row_labels: List[str] = []

    for r_idx, (lineno, rvals) in enumerate(rows):
        label = rvals[0].strip() if rvals else f"row_{r_idx + 1}"
        row_labels.append(label)
        for c_idx, cell in enumerate(rvals):
            if c_idx >= len(headers):
                continue
            hdr = headers[c_idx].strip()
            unit = units[c_idx]
            parsed = parse_number_cell(cell)
            for val, raw_tok, kind in parsed:
                if kind == "value" and (r_idx, c_idx) not in grid:
                    grid[(r_idx, c_idx)] = val
                num_entries.append({
                    "value": val,
                    "raw": raw_tok,
                    "unit": unit or ("%" if raw_tok.endswith("%") else ""),
                    "kind": kind,
                    "entity": label,
                    "metric": hdr,
                    "file": relpath,
                    "locator": f"{relpath}:row{lineno}",
                    "snippet": f"{label} | {hdr} = {cell.strip()}",
                })

    # Identify baseline rows
    baseline_indices = []
    for r_idx, lbl in enumerate(row_labels):
        low = lbl.lower()
        if any(k in low for k in ("baseline", "base", "control", "vanilla", "ref", "standard", "基线", "对照")):
            baseline_indices.append(r_idx)
    if not baseline_indices and len(rows) >= 2:
        baseline_indices = [0]

    # Column stats + deltas
    for c_idx, hdr in enumerate(headers):
        vals = [grid[(r_idx, c_idx)] for r_idx in range(len(rows)) if (r_idx, c_idx) in grid]
        if not vals:
            continue
        mean_v = sum(vals) / len(vals)
        std_v = math.sqrt(sum((x - mean_v) ** 2 for x in vals) / len(vals)) if len(vals) > 1 else 0.0
        col_stats.append({
            "column": hdr,
            "unit": units[c_idx],
            "count": len(vals),
            "min": round(min(vals), 6),
            "max": round(max(vals), 6),
            "mean": round(mean_v, 6),
            "std": round(std_v, 6),
        })

        # Compute baseline deltas (and pairwise deltas if small table <= 15 rows)
        ref_indices = list(range(len(rows))) if len(rows) <= 15 else baseline_indices
        for b_idx in ref_indices:
            if (b_idx, c_idx) not in grid:
                continue
            b_val = grid[(b_idx, c_idx)]
            b_lbl = row_labels[b_idx]
            b_line = rows[b_idx][0]
            for t_idx in range(len(rows)):
                if t_idx == b_idx or (t_idx, c_idx) not in grid:
                    continue
                t_val = grid[(t_idx, c_idx)]
                t_lbl = row_labels[t_idx]
                t_line = rows[t_idx][0]
                diff = t_val - b_val
                pct = ((diff / abs(b_val)) * 100.0) if abs(b_val) > 1e-12 else None
                entry = {
                    "table_id": table_id,
                    "file": relpath,
                    "metric": hdr,
                    "unit": units[c_idx],
                    "target_row": t_lbl,
                    "baseline_row": b_lbl,
                    "is_named_baseline": b_idx in baseline_indices,
                    "target_value": t_val,
                    "baseline_value": b_val,
                    "delta_abs": round(diff, 6),
                    "delta_pct": round(pct, 6) if pct is not None else None,
                    "locator": f"{relpath}:row{t_line}-vs-row{b_line}",
                }
                deltas.append(entry)

    return num_entries, deltas, col_stats


def parse_csv_tsv(path: Path, relpath: str, max_chars: int) -> Dict[str, Any]:
    text, truncated, enc = safe_read_text(path, max_chars)
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    if path.suffix.lower() == ".csv":
        sample = "\n".join(text.splitlines()[:10])
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delim = dialect.delimiter
        except Exception:
            delim = ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    all_rows = list(reader)
    if not all_rows:
        return {"table": None, "numbers": [], "deltas": [], "truncated": truncated, "encoding": enc}

    headers = [h.strip() for h in all_rows[0]]
    data_rows: List[Tuple[int, List[str]]] = []
    for idx, r in enumerate(all_rows[1:], start=2):
        if any(c.strip() for c in r):
            data_rows.append((idx, r))

    table_id = f"table_{re.sub(r'[^a-zA-Z0-9]+', '_', relpath).strip('_')}"
    numbers, deltas, col_stats = compute_table_deltas(table_id, relpath, headers, data_rows)
    table_obj = {
        "table_id": table_id,
        "file": relpath,
        "locator": f"{relpath}:row1-row{len(all_rows)}",
        "headers": headers,
        "n_rows": len(data_rows),
        "sample_rows": [r for _, r in data_rows[:10]],
        "column_stats": col_stats,
    }
    return {"table": table_obj, "numbers": numbers, "deltas": deltas, "truncated": truncated, "encoding": enc}


def split_author_surnames(author_str: str) -> List[str]:
    if not author_str:
        return []
    parts = re.split(r"\s+and\s+|;\s*|、", author_str)
    surnames: List[str] = []
    for p in parts:
        p = p.strip().strip("{}")
        if not p:
            continue
        if "," in p:
            sn = p.split(",", 1)[0].strip()
        else:
            toks = p.split()
            sn = toks[-1] if toks else p
        sn = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff-]", "", sn)
        if sn:
            surnames.append(sn)
    return surnames


def parse_bibtex(text: str, relpath: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    lines = text.splitlines()
    # Map character offset -> 1-based line number
    offsets = []
    pos = 0
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1

    def char_to_line(idx: int) -> int:
        lo, hi = 0, len(offsets) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if offsets[mid] <= idx:
                lo = mid + 1
            else:
                hi = mid - 1
        return max(1, hi + 1)

    i = 0
    n = len(text)
    while i < n:
        m = re.search(r"@([A-Za-z]+)\s*([\{\(])", text[i:])
        if not m:
            break
        start = i + m.start()
        entry_type = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        j = i + m.end()
        depth = 1
        while j < n and depth > 0:
            if text[j] == open_ch:
                depth += 1
            elif text[j] == close_ch:
                depth -= 1
            j += 1
        block = text[i + m.end() : j - 1]
        i = j
        if entry_type in ("comment", "preamble", "string"):
            continue
        comma = block.find(",")
        if comma == -1:
            continue
        citekey = block[:comma].strip()
        body = block[comma + 1 :]
        fields: Dict[str, str] = {}
        k = 0
        bn = len(body)
        while k < bn:
            fm = re.search(r"([A-Za-z0-9_-]+)\s*=\s*", body[k:])
            if not fm:
                break
            fname = fm.group(1).lower()
            vstart = k + fm.end()
            while vstart < bn and body[vstart].isspace():
                vstart += 1
            if vstart >= bn:
                break
            if body[vstart] == "{":
                d = 1
                vend = vstart + 1
                while vend < bn and d > 0:
                    if body[vend] == "{":
                        d += 1
                    elif body[vend] == "}":
                        d -= 1
                    vend += 1
                fval = body[vstart + 1 : vend - 1]
                k = vend
            elif body[vstart] == '"':
                vend = vstart + 1
                while vend < bn:
                    if body[vend] == '"' and body[vend - 1] != "\\":
                        break
                    vend += 1
                fval = body[vstart + 1 : vend]
                k = vend + 1
            else:
                vend = vstart
                while vend < bn and body[vend] not in ",\n\r":
                    vend += 1
                fval = body[vstart:vend]
                k = vend + 1
            fields[fname] = re.sub(r"\s+", " ", fval.replace("{", "").replace("}", "")).strip()

        start_ln = char_to_line(start)
        end_ln = char_to_line(max(start, j - 1))
        author = fields.get("author", "")
        year_m = re.search(r"(19|20)\d{2}", fields.get("year", ""))
        year = year_m.group(0) if year_m else ""
        venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or ""
        doi = fields.get("doi", "").strip()
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.I)
        entries.append({
            "citekey": citekey,
            "entry_type": entry_type,
            "author": author,
            "surnames": split_author_surnames(author),
            "year": year,
            "title": fields.get("title", ""),
            "venue": venue,
            "volume": fields.get("volume", ""),
            "number": fields.get("number", ""),
            "pages": fields.get("pages", ""),
            "doi": doi,
            "url": fields.get("url", ""),
            "source_format": "bibtex",
            "file": relpath,
            "locator": f"{relpath}:L{start_ln}-L{end_ln}",
        })
    return entries


def parse_ris(text: str, relpath: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    start_ln = 1
    for lineno, line in enumerate(text.splitlines(), start=1):
        m = re.match(r"^([A-Z0-9]{2})\s{2}-\s*(.*)$", line.rstrip())
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"entry_type": val.lower(), "authors": [], "fields": {}, "start_ln": lineno}
            start_ln = lineno
        elif tag == "ER" and cur is not None:
            f = cur["fields"]
            author = " and ".join(cur["authors"])
            year_m = re.search(r"(19|20)\d{2}", f.get("PY", "") or f.get("Y1", ""))
            year = year_m.group(0) if year_m else ""
            surnames = split_author_surnames(author)
            citekey = f"{(surnames[0].lower() if surnames else 'ref')}{year or 'nd'}_{len(entries)+1}"
            doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", f.get("DO", ""), flags=re.I)
            pages = "-".join([x for x in (f.get("SP", ""), f.get("EP", "")) if x])
            entries.append({
                "citekey": citekey,
                "entry_type": cur["entry_type"],
                "author": author,
                "surnames": surnames,
                "year": year,
                "title": f.get("TI", "") or f.get("T1", ""),
                "venue": f.get("JO", "") or f.get("JF", "") or f.get("T2", ""),
                "volume": f.get("VL", ""),
                "number": f.get("IS", ""),
                "pages": pages,
                "doi": doi,
                "url": f.get("UR", ""),
                "source_format": "ris",
                "file": relpath,
                "locator": f"{relpath}:L{start_ln}-L{lineno}",
            })
            cur = None
        elif cur is not None:
            if tag in ("AU", "A1"):
                cur["authors"].append(val)
            else:
                cur["fields"].setdefault(tag, val)
    return entries


def extract_text_references(text: str, relpath: str, loc_prefix: str = "L") -> List[Dict[str, Any]]:
    """Extract reference list items embedded in Markdown/TXT/TEX/DOCX/PDF text."""
    entries: List[Dict[str, Any]] = []
    lines = text.splitlines()
    in_refs = False
    for idx, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^(?:#{1,3}\s*|\\section\*?\{)?(?:references|bibliography|参考文献)\}?$", line, re.I):
            in_refs = True
            continue
        if in_refs and re.match(r"^(?:#{1,2}\s+|\\section\*?\{)", line):
            in_refs = False
            continue
        if not in_refs:
            continue
        # Match numbered or bulleted reference lines
        ref_m = re.match(r"^(?:\[(\d+)\]|(\d+)\.|\-\s*)\s*(.+)$", line)
        ref_text = ref_m.group(3).strip() if ref_m else line
        if len(ref_text) < 20:
            continue
        ref_num = (ref_m.group(1) or ref_m.group(2)) if ref_m else None
        year_m = re.search(r"\b((?:19|20)\d{2}[a-z]?)\b", ref_text)
        year = year_m.group(1) if year_m else ""
        doi_m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", ref_text)
        doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""
        # Heuristic first author segment before year or period
        first_seg = re.split(r"\(\d{4}\)|\.\s+(?:19|20)\d{2}|\.\s+", ref_text, maxsplit=1)[0]
        surnames = split_author_surnames(first_seg.replace(" et al.", "").replace("等", ""))
        key_base = f"{surnames[0].lower() if surnames else 'ref'}{year}"
        citekey = f"ref_{ref_num}" if ref_num else (key_base or f"ref_{idx}")
        entries.append({
            "citekey": citekey,
            "ref_number": int(ref_num) if ref_num and ref_num.isdigit() else None,
            "entry_type": "extracted_text_ref",
            "author": first_seg[:120],
            "surnames": surnames[:5],
            "year": year[:4] if year else "",
            "title": ref_text[:220],
            "venue": "",
            "volume": "",
            "number": "",
            "pages": "",
            "doi": doi,
            "url": "",
            "raw_reference": ref_text,
            "source_format": "text_reference_list",
            "file": relpath,
            "locator": f"{relpath}:{loc_prefix}{idx}",
        })
    return entries


def extract_markdown_tables(text: str, relpath: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    tables: List[Dict[str, Any]] = []
    numbers: List[Dict[str, Any]] = []
    deltas: List[Dict[str, Any]] = []
    lines = text.splitlines()
    i = 0
    t_count = 0
    while i < len(lines) - 1:
        if "|" in lines[i] and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]+\s*$", lines[i + 1]):
            headers = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            start_ln = i + 1
            j = i + 2
            rows: List[Tuple[int, List[str]]] = []
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rvals = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                rows.append((j + 1, rvals))
                j += 1
            if rows:
                t_count += 1
                tid = f"mdtable_{re.sub(r'[^a-zA-Z0-9]+', '_', relpath)}_{t_count}"
                nums, dlts, stats = compute_table_deltas(tid, relpath, headers, rows)
                numbers.extend(nums)
                deltas.extend(dlts)
                tables.append({
                    "table_id": tid,
                    "file": relpath,
                    "locator": f"{relpath}:L{start_ln}-L{j}",
                    "headers": headers,
                    "n_rows": len(rows),
                    "sample_rows": [r for _, r in rows[:10]],
                    "column_stats": stats,
                })
            i = j
        else:
            i += 1
    return tables, numbers, deltas


def extract_text_signals(text: str, relpath: str, loc_prefix: str = "L") -> Dict[str, Any]:
    """Extract headings, captions, equations, acronyms, parameters, and numeric claims from line-based text."""
    headings: List[Dict[str, Any]] = []
    captions: List[Dict[str, Any]] = []
    equations: List[Dict[str, Any]] = []
    acronyms: List[Dict[str, Any]] = []
    parameters: List[Dict[str, Any]] = []
    numbers: List[Dict[str, Any]] = []

    lines = text.splitlines()
    in_refs = False
    for idx, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        loc = f"{relpath}:{loc_prefix}{idx}"

        # Headings (Markdown or LaTeX)
        hm = re.match(r"^(#{1,4})\s+(.+)$", s)
        if hm:
            title = hm.group(2).strip()
            headings.append({"level": len(hm.group(1)), "title": title, "file": relpath, "locator": loc})
            if re.match(r"^(?:references|bibliography|参考文献)$", title, re.I):
                in_refs = True
            elif len(hm.group(1)) <= 2:
                in_refs = False
        else:
            lm = re.match(r"^\\(sub)*section\*?\{([^}]+)\}", s)
            if lm:
                lvl = 2 + (len(lm.group(1)) // 3 if lm.group(1) else 0)
                headings.append({"level": lvl, "title": lm.group(2).strip(), "file": relpath, "locator": loc})

        # Captions & figure/table labels
        cap_m = re.match(
            r"^(?:\*\*)?((?:Figure|Fig\.?|Table|Tab\.?|图|表)\s*[S]?\d+[A-Za-z]?)(?:\*\*)?[\.:：]?\s*(.*)$",
            s,
            re.I,
        )
        if cap_m and len(cap_m.group(2).strip()) >= 4:
            captions.append({
                "label": re.sub(r"\s+", " ", cap_m.group(1)).strip(),
                "caption": cap_m.group(2).strip()[:300],
                "file": relpath,
                "locator": loc,
            })
        elif "\\caption{" in s:
            cm = re.search(r"\\caption\{([^}]+)\}", s)
            if cm:
                captions.append({"label": "latex_caption", "caption": cm.group(1).strip()[:300], "file": relpath, "locator": loc})

        # Equations
        if "$$" in s or "\\begin{equation" in s or re.search(r"\$[^$]{4,}\$", s):
            equations.append({"snippet": s[:240], "file": relpath, "locator": loc})

        # Acronym definitions: Full Phrase (ACR)
        for am in re.finditer(r"([A-Za-z][A-Za-z0-9 -]{4,60})\s*\(([A-Z][A-Z0-9-]{1,10})\)", s):
            acronyms.append({
                "acronym": am.group(2),
                "expansion": am.group(1).strip(),
                "file": relpath,
                "locator": loc,
            })

        if in_refs:
            continue

        # Key=Value or Key: Value parameters/metrics (code, logs, notes)
        kv_pat = re.finditer(
            r"(?:--)?([A-Za-z][A-Za-z0-9_.-]{1,35})\s*(?:=|:)\s*"
            r"([<>≤≥]?\s*[+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?:±|\+/-|\+-)?\s*"
            r"(\d+(?:\.\d+)?)?\s*(%|[a-zA-Z/°µμ]+)?",
            s,
        )
        for km in kv_pat:
            kname = km.group(1)
            raw_v = re.sub(r"^[<>≤≥]\s*", "", km.group(2))
            v = parse_float_token(raw_v)
            unit = km.group(4) or ""
            if v is not None:
                parameters.append({
                    "key": kname,
                    "value": v,
                    "unit": unit,
                    "file": relpath,
                    "locator": loc,
                    "snippet": s[:180],
                })
                numbers.append({
                    "value": v,
                    "raw": raw_v + unit,
                    "unit": unit,
                    "kind": "param_or_metric",
                    "entity": relpath,
                    "metric": kname,
                    "file": relpath,
                    "locator": loc,
                    "snippet": s[:180],
                })
                if km.group(3):
                    ev = parse_float_token(km.group(3))
                    if ev is not None:
                        numbers.append({
                            "value": ev,
                            "raw": km.group(3) + unit,
                            "unit": unit,
                            "kind": "uncertainty",
                            "entity": relpath,
                            "metric": kname,
                            "file": relpath,
                            "locator": loc,
                            "snippet": s[:180],
                        })

        # General quantitative tokens in prose/notes (percentages, decimals, p-values, n=, ±, units)
        for nm in re.finditer(
            r"(?<![A-Za-z0-9_./-])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
            r"(%|pp|ms|s|Hz|kHz|MHz|GHz|KB|MB|GB|TB|mm|cm|m|km|mg|g|kg|mL|L|dB|°C|K|mol|mM|μM|uM)?\b",
            s,
        ):
            raw_num = nm.group(1)
            unit = nm.group(2) or ""
            val = parse_float_token(raw_num)
            if val is None:
                continue
            # Filter obvious years in prose (1900..2099 without decimals or units) only if standalone integer
            if not unit and "." not in raw_num and "e" not in raw_num.lower() and 1900 <= val <= 2099:
                continue
            numbers.append({
                "value": val,
                "raw": raw_num + unit,
                "unit": unit,
                "kind": "text_number",
                "entity": relpath,
                "metric": "",
                "file": relpath,
                "locator": loc,
                "snippet": s[:180],
            })

    return {
        "headings": headings,
        "captions": captions,
        "equations": equations,
        "acronyms": acronyms,
        "parameters": parameters,
        "numbers": numbers,
    }


def parse_docx_stdlib(path: Path, relpath: str) -> Dict[str, Any]:
    """Zero-dependency DOCX parser using zipfile + ElementTree."""
    paragraphs: List[str] = []
    headings: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    numbers: List[Dict[str, Any]] = []
    deltas: List[Dict[str, Any]] = []
    media_files: List[str] = []
    warnings: List[str] = []

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            media_files = [n for n in names if n.startswith("word/media/")]
            if "word/document.xml" not in names:
                return {"error": "Missing word/document.xml", "warnings": ["Malformed DOCX archive"]}
            root = ET.fromstring(zf.read("word/document.xml"))
            body = root.find("w:body", ns)
            if body is None:
                return {"error": "Missing w:body", "warnings": ["Empty DOCX body"]}

            p_idx = 0
            t_idx = 0
            for child in list(body):
                tag = child.tag.split("}")[-1]
                if tag == "p":
                    p_idx += 1
                    style_el = child.find("w:pPr/w:pStyle", ns)
                    style_val = style_el.attrib.get(f"{{{ns['w']}}}val", "") if style_el is not None else ""
                    texts = [t.text for t in child.findall(".//w:t", ns) if t.text]
                    ptext = "".join(texts).strip()
                    if ptext:
                        paragraphs.append(ptext)
                        if re.match(r"^(?:Heading|标题|Title)", style_val, re.I):
                            lvl_m = re.search(r"(\d+)", style_val)
                            lvl = int(lvl_m.group(1)) if lvl_m else 1
                            headings.append({
                                "level": lvl,
                                "title": ptext,
                                "file": relpath,
                                "locator": f"{relpath}:para{p_idx}",
                            })
                elif tag == "tbl":
                    t_idx += 1
                    rows_raw: List[List[str]] = []
                    for tr in child.findall("w:tr", ns):
                        cells = []
                        for tc in tr.findall("w:tc", ns):
                            ctext = " ".join(
                                "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
                                for p in tc.findall("w:p", ns)
                            ).strip()
                            cells.append(ctext)
                        if any(cells):
                            rows_raw.append(cells)
                    if len(rows_raw) >= 2:
                        headers = rows_raw[0]
                        data_rows = [(r_i + 2, r) for r_i, r in enumerate(rows_raw[1:])]
                        tid = f"docxtable_{re.sub(r'[^a-zA-Z0-9]+', '_', relpath)}_{t_idx}"
                        nums, dlts, stats = compute_table_deltas(tid, f"{relpath}:table{t_idx}", headers, data_rows)
                        numbers.extend(nums)
                        deltas.extend(dlts)
                        tables.append({
                            "table_id": tid,
                            "file": relpath,
                            "locator": f"{relpath}:table{t_idx}",
                            "headers": headers,
                            "n_rows": len(data_rows),
                            "sample_rows": [r for _, r in data_rows[:10]],
                            "column_stats": stats,
                        })

            # Footnotes & comments
            for extra_xml in ("word/footnotes.xml", "word/comments.xml"):
                if extra_xml in names:
                    eroot = ET.fromstring(zf.read(extra_xml))
                    for p in eroot.findall(".//w:p", ns):
                        et = "".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip()
                        if et:
                            paragraphs.append(et)
    except Exception as exc:
        warnings.append(f"DOCX parse error in {relpath}: {exc}")

    full_text = "\n".join(paragraphs)
    sigs = extract_text_signals(full_text, relpath, loc_prefix="para")
    refs = extract_text_references(full_text, relpath, loc_prefix="para")
    sigs["headings"] = headings + sigs["headings"]
    sigs["numbers"].extend(numbers)
    return {
        "text_preview": full_text[:1500],
        "paragraph_count": len(paragraphs),
        "tables": tables,
        "deltas": deltas,
        "media_files": media_files,
        "references": refs,
        "signals": sigs,
        "warnings": warnings,
    }


def parse_pdf_multibackend(path: Path, relpath: str, max_chars: int) -> Dict[str, Any]:
    """Multi-backend graceful PDF extraction: pymupdf -> pdfplumber -> pypdf/PyPDF2 -> pdftotext."""
    pages: List[Tuple[int, str]] = []
    backend = "none"
    warnings: List[str] = []

    # 1. PyMuPDF (fitz)
    if not pages:
        try:
            import fitz  # type: ignore

            doc = fitz.open(str(path))
            for i, page in enumerate(doc, start=1):
                pages.append((i, page.get_text("text") or ""))
            doc.close()
            backend = "pymupdf"
        except Exception:
            pass

    # 2. pdfplumber
    if not pages:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                for i, page in enumerate(pdf.pages, start=1):
                    pages.append((i, page.extract_text() or ""))
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf / PyPDF2
    if not pages:
        for modname in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(modname)
                reader = mod.PdfReader(str(path))
                for i, page in enumerate(reader.pages, start=1):
                    pages.append((i, page.extract_text() or ""))
                backend = modname
                break
            except Exception:
                pass

    # 4. pdftotext CLI
    if not pages and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                raw_pages = proc.stdout.split("\x0c")
                for i, pg in enumerate(raw_pages, start=1):
                    if pg.strip() or i < len(raw_pages):
                        pages.append((i, pg))
                backend = "pdftotext"
        except Exception as exc:
            warnings.append(f"pdftotext failed on {relpath}: {exc}")

    if not pages:
        warnings.append(f"[UNREADABLE:pdf_no_extractor_available] Could not extract text from {relpath}")
        return {
            "backend": backend,
            "page_count": 0,
            "low_text_pages": [],
            "garbled_pages": [],
            "signals": {"headings": [], "captions": [], "equations": [], "acronyms": [], "parameters": [], "numbers": []},
            "references": [],
            "warnings": warnings,
        }

    low_text_pages: List[int] = []
    garbled_pages: List[int] = []
    agg_signals: Dict[str, List[Any]] = {
        "headings": [],
        "captions": [],
        "equations": [],
        "acronyms": [],
        "parameters": [],
        "numbers": [],
    }
    all_refs: List[Dict[str, Any]] = []
    total_chars = 0

    for pnum, ptext in pages:
        non_ws = len(re.sub(r"\s+", "", ptext))
        if non_ws < 30:
            low_text_pages.append(pnum)
        if re.search(r"\(cid:\d+\)|[\ue000-\uf8ff]|\ufffd", ptext):
            garbled_pages.append(pnum)
        if total_chars >= max_chars:
            warnings.append(f"PDF text truncated after page {pnum - 1} in {relpath} due to max_file_chars")
            break
        total_chars += len(ptext)
        psig = extract_text_signals(ptext, f"{relpath}:p.{pnum}", loc_prefix="L")
        for k in agg_signals:
            agg_signals[k].extend(psig[k])
        all_refs.extend(extract_text_references(ptext, f"{relpath}:p.{pnum}", loc_prefix="L"))

    if low_text_pages:
        warnings.append(f"[UNREADABLE:scanned_or_low_text_pdf] {relpath} pages {low_text_pages} have <30 chars (OCR needed).")
    if garbled_pages:
        warnings.append(f"[UNREADABLE:cid_or_pua_glyphs] {relpath} pages {garbled_pages} contain CID/PUA/replacement glyphs.")

    return {
        "backend": backend,
        "page_count": len(pages),
        "low_text_pages": low_text_pages,
        "garbled_pages": garbled_pages,
        "signals": agg_signals,
        "references": all_refs,
        "warnings": warnings,
    }


def inspect_image_header(path: Path) -> Dict[str, Any]:
    """Stdlib pixel-dimension inspector for PNG/JPEG/SVG without PIL."""
    ext = path.suffix.lower()
    info: Dict[str, Any] = {"width": None, "height": None, "format": ext.lstrip(".")}
    try:
        data = path.read_bytes()
        if ext == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            info["width"], info["height"] = w, h
        elif ext in (".jpg", ".jpeg") and data[:2] == b"\xff\xd8":
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    break
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    info["width"], info["height"] = w, h
                    break
                length = struct.unpack(">H", data[i + 2 : i + 4])[0]
                i += 2 + length
        elif ext == ".svg":
            txt = data[:4096].decode("utf-8", errors="ignore")
            vb = re.search(r'viewBox\s*=\s*["\'][\d.\s-]+?\s+[\d.\s-]+?\s+([\d.]+)\s+([\d.]+)["\']', txt)
            if vb:
                info["width"], info["height"] = float(vb.group(1)), float(vb.group(2))
    except Exception:
        pass
    return info


def audit_bibliography(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Audit bibliography completeness and detect duplicates."""
    seen_doi: Dict[str, str] = {}
    seen_sig: Dict[str, str] = {}
    duplicates: List[Dict[str, Any]] = []
    missing_fields: List[Dict[str, Any]] = []

    for e in entries:
        ck = e.get("citekey", "")
        loc = e.get("locator", "")
        doi = (e.get("doi") or "").lower().strip()
        if doi:
            if doi in seen_doi:
                duplicates.append({"reason": "duplicate_doi", "doi": doi, "first": seen_doi[doi], "duplicate": loc, "citekey": ck})
            else:
                seen_doi[doi] = loc
        surnames = e.get("surnames") or []
        first_sn = surnames[0].lower() if surnames else ""
        title_norm = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (e.get("title") or "").lower())[:40]
        year = e.get("year") or ""
        if first_sn and year and title_norm:
            sig = f"{first_sn}|{year}|{title_norm}"
            if sig in seen_sig and not doi:
                duplicates.append({"reason": "duplicate_author_year_title", "first": seen_sig[sig], "duplicate": loc, "citekey": ck})
            else:
                seen_sig[sig] = loc

        missing = []
        if not e.get("author"):
            missing.append("author")
        if not year:
            missing.append("year")
        if not e.get("title"):
            missing.append("title")
        if e.get("source_format") in ("bibtex", "ris", "csl_json"):
            if not e.get("venue"):
                missing.append("venue")
            if not doi and not e.get("url"):
                missing.append("doi_or_url")
        if missing:
            missing_fields.append({"citekey": ck, "locator": loc, "missing": missing})

    return {
        "total_entries": len(entries),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "incomplete_entry_count": len(missing_fields),
        "incomplete_entries": missing_fields,
    }


def detect_cross_file_conflicts(
    parameters: List[Dict[str, Any]],
    numbers_index: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect conflicting values for the same named parameter or (entity, metric) across distinct files."""
    buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for p in parameters:
        val = p.get("value")
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            continue
        k = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(p.get("key", "")).lower()).strip("_")
        # Ignore overly generic single-letter keys like x, y, i, a
        if len(k) < 3 or k in ("row", "col", "line", "page", "index", "version"):
            continue
        buckets[f"param:{k}"].append({
            "value": float(val),
            "unit": p.get("unit", ""),
            "file": p.get("file", ""),
            "locator": p.get("locator", ""),
            "snippet": p.get("snippet", ""),
        })

    for n in numbers_index:
        if n.get("kind") not in ("value",):
            continue
        ent = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(n.get("entity", "")).lower()).strip("_")
        met = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(n.get("metric", "")).lower()).strip("_")
        if not ent or not met:
            continue
        buckets[f"metric:{ent}::{met}"].append({
            "value": float(n["value"]),
            "unit": n.get("unit", ""),
            "file": n.get("file", ""),
            "locator": n.get("locator", ""),
            "snippet": n.get("snippet", ""),
        })

    conflicts: List[Dict[str, Any]] = []
    for key, obs in buckets.items():
        by_file: Dict[str, Dict[str, Any]] = {}
        for o in obs:
            by_file.setdefault(o["file"], o)
        if len(by_file) < 2:
            continue
        items = list(by_file.values())
        base = items[0]
        for other in items[1:]:
            v1, v2 = base["value"], other["value"]
            if v1 == v2:
                continue
            # Check if merely rounding difference (e.g., 91.23 vs 91.2)
            diff = abs(v1 - v2)
            scale = max(1.0, abs(v1), abs(v2))
            if diff <= 0.055 and (round(v1, 1) == round(v2, 1) or round(v1, 2) == round(v2, 2)):
                continue
            if diff / scale <= 1e-3 and diff <= 1e-4:
                continue
            conflicts.append({
                "key": key,
                "recommended_marker": "[CONFLICT_IN_SOURCE]",
                "source_a": {"file": base["file"], "locator": base["locator"], "value": v1, "unit": base["unit"], "snippet": base["snippet"]},
                "source_b": {"file": other["file"], "locator": other["locator"], "value": v2, "unit": other["unit"], "snippet": other["snippet"]},
            })
    return conflicts


def build_case_brief(case_json_path: Optional[Path], task_md_path: Optional[Path], discovered_files: List[str]) -> Dict[str, Any]:
    case_data: Dict[str, Any] = {}
    warnings: List[str] = []
    if case_json_path and case_json_path.is_file():
        try:
            case_data = json.loads(case_json_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            warnings.append(f"Failed to parse case.json: {exc}")
    else:
        warnings.append("No case.json found under input directory.")

    task_text = ""
    if task_md_path and task_md_path.is_file():
        task_text, _, _ = safe_read_text(task_md_path, 100000)

    case_id = (
        case_data.get("case_id")
        or case_data.get("id")
        or case_data.get("task_id")
        or case_data.get("sample_id")
        or "UNKNOWN_CASE_ID"
    )
    if case_id == "UNKNOWN_CASE_ID":
        warnings.append("[MISSING_IN_SOURCE:case_id] case_id not present in case.json")

    raw_contract = case_data.get("output_contract")
    req_fields: List[str] = []
    if isinstance(raw_contract, list):
        req_fields = [str(x) for x in raw_contract]
    elif isinstance(raw_contract, dict):
        if isinstance(raw_contract.get("required_fields"), list):
            req_fields = [str(x) for x in raw_contract["required_fields"]]
        elif isinstance(raw_contract.get("required"), list):
            req_fields = [str(x) for x in raw_contract["required"]]
        elif isinstance(raw_contract.get("fields"), list):
            req_fields = [str(x) for x in raw_contract["fields"]]
        elif isinstance(raw_contract.get("schema"), dict) and isinstance(raw_contract["schema"].get("required"), list):
            req_fields = [str(x) for x in raw_contract["schema"]["required"]]
        elif isinstance(raw_contract.get("properties"), dict):
            req_fields = list(raw_contract["properties"].keys())
        else:
            # Direct mapping {field_name: description/type}
            req_fields = [k for k in raw_contract.keys() if k not in ("description", "format", "notes", "version")]

    combined_text = json.dumps(case_data, ensure_ascii=False) + "\n" + task_text

    # Language detection
    language = str(case_data.get("language") or case_data.get("lang") or "").lower().strip()
    if not language:
        has_zh_req = bool(re.search(r"中文|汉语|chinese|双语|bilingual", combined_text, re.I))
        has_en_req = bool(re.search(r"english|英文|英语|双语|bilingual", combined_text, re.I))
        if re.search(r"双语|bilingual", combined_text, re.I):
            language = "bilingual"
        elif has_zh_req and not has_en_req:
            language = "zh"
        elif has_en_req and not has_zh_req:
            language = "en"
        else:
            zh_chars = len(re.findall(r"[\u4e00-\u9fff]", task_text))
            language = "zh" if zh_chars > 80 else "en"

    # Citation style detection
    citation_style = str(case_data.get("citation_style") or case_data.get("reference_style") or "").strip()
    if not citation_style:
        for style, pat in (
            ("GBT7714", r"GB/T\s*7714|GBT\s*7714"),
            ("IEEE", r"\bIEEE\b"),
            ("APA", r"\bAPA\b"),
            ("Nature", r"\bNature\b|\bVancouver\b"),
            ("Chicago", r"\bChicago\b"),
            ("BibTeX", r"\bBibTeX\b|\\cite\{"),
        ):
            if re.search(pat, combined_text, re.I):
                citation_style = style
                break
        if not citation_style:
            citation_style = "GBT7714" if language == "zh" else "APA"

    # Word limit detection
    word_limit = case_data.get("word_limit") or case_data.get("max_words") or None
    if word_limit is None:
        wm = re.search(r"(?:word limit|max(?:imum)?\s+words?|不超过|字数上限|控制在)[^\d]{0,12}(\d{3,5})", combined_text, re.I)
        if wm:
            word_limit = int(wm.group(1))

    # Required sections
    req_sections = case_data.get("required_sections")
    if not isinstance(req_sections, list) or not req_sections:
        detected = []
        low_comb = combined_text.lower()
        for sec_id, aliases in SECTION_HINTS:
            if any(a in low_comb for a in aliases):
                detected.append(sec_id)
        req_sections = detected if len(detected) >= 3 else [
            "title", "abstract", "introduction", "methods", "results", "discussion", "limitations", "conclusion", "references"
        ]

    # Target format
    target_format = str(case_data.get("target_format") or case_data.get("output_format") or "").lower().strip()
    if not target_format:
        if re.search(r"\b(?:latex|\.tex)\b", combined_text, re.I):
            target_format = "tex"
        elif re.search(r"\b(?:docx|word)\b", combined_text, re.I):
            target_format = "md+docx"
        else:
            target_format = "md"

    return {
        "schema_version": SCRIPT_VERSION,
        "case_id": case_id,
        "venue": case_data.get("venue") or case_data.get("journal") or case_data.get("discipline") or "[UNSPECIFIED_IN_CASE_JSON]",
        "audience": case_data.get("audience") or "academic_reviewers_and_researchers",
        "language": language,
        "citation_style": citation_style,
        "word_limit": word_limit,
        "target_format": target_format,
        "required_sections": req_sections,
        "output_contract_raw": raw_contract,
        "required_output_fields": req_fields,
        "task_md_present": bool(task_md_path and task_md_path.is_file()),
        "task_md_excerpt": task_text[:1200],
        "discovered_file_count": len(discovered_files),
        "warnings": warnings,
    }


def run_intake(
    input_dir: Path,
    work_dir: Path,
    case_json_path: Optional[Path] = None,
    task_md_path: Optional[Path] = None,
    max_file_chars: int = 200000,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    if case_json_path is None:
        cand = input_dir / "case.json"
        if cand.is_file():
            case_json_path = cand
    if task_md_path is None:
        cand = input_dir / "task.md"
        if cand.is_file():
            task_md_path = cand

    all_files: List[Path] = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            all_files.append(Path(root) / fn)

    rel_paths = [norm_relpath(p, input_dir) for p in all_files]
    case_brief = build_case_brief(case_json_path, task_md_path, rel_paths)

    file_records: List[Dict[str, Any]] = []
    hash_map: Dict[str, str] = {}
    duplicate_files: List[Dict[str, str]] = []

    tables: List[Dict[str, Any]] = []
    computed_deltas: List[Dict[str, Any]] = []
    parameters: List[Dict[str, Any]] = []
    numbers_index: List[Dict[str, Any]] = []
    bibliography: List[Dict[str, Any]] = []
    figures_inventory: List[Dict[str, Any]] = []
    captions_inventory: List[Dict[str, Any]] = []
    sections_and_notes: List[Dict[str, Any]] = []
    equations: List[Dict[str, Any]] = []
    acronyms: List[Dict[str, Any]] = []
    intake_warnings: List[str] = list(case_brief.get("warnings", []))
    missing_signals: List[Dict[str, str]] = []
    all_text_corpus_lower: List[str] = []

    for fpath in all_files:
        rel = norm_relpath(fpath, input_dir)
        ext = fpath.suffix.lower()
        size = fpath.stat().st_size
        fhash = sha256_file(fpath)
        if fhash in hash_map:
            duplicate_files.append({"original": hash_map[fhash], "duplicate": rel, "sha256": fhash})
        else:
            hash_map[fhash] = rel

        is_meta_file = (case_json_path and fpath.resolve() == case_json_path.resolve()) or (
            task_md_path and fpath.resolve() == task_md_path.resolve()
        )
        rec: Dict[str, Any] = {
            "path": rel,
            "ext": ext,
            "size_bytes": size,
            "sha256": fhash,
            "role": "contract_or_task" if is_meta_file else "source_material",
            "status": "indexed",
        }

        if is_meta_file:
            file_records.append(rec)
            continue

        try:
            if ext in TABLE_EXTS:
                res = parse_csv_tsv(fpath, rel, max_file_chars)
                if res["table"]:
                    tables.append(res["table"])
                numbers_index.extend(res["numbers"])
                computed_deltas.extend(res["deltas"])
                if res["truncated"]:
                    intake_warnings.append(f"Table file truncated at {max_file_chars} chars: {rel}")
                rec["category"] = "tabular_data"

            elif ext in CONFIG_EXTS:
                text, truncated, _ = safe_read_text(fpath, max_file_chars)
                all_text_corpus_lower.append(text.lower())
                raw_lines = text.splitlines()
                line_map: Optional[Dict[str, int]] = None
                if ext == ".json":
                    data = json.loads(text)
                else:
                    try:
                        import yaml  # type: ignore

                        data = yaml.safe_load(text)
                        _, line_map = parse_simple_yaml(text)
                    except Exception:
                        data, line_map = parse_simple_yaml(text)

                # Detect CSL-JSON bibliography array
                if isinstance(data, list) and data and isinstance(data[0], dict) and ("title" in data[0] or "DOI" in data[0] or "doi" in data[0]):
                    for idx_r, item in enumerate(data, start=1):
                        auth = item.get("author", "")
                        if isinstance(auth, list):
                            auth = " and ".join(
                                f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")
                                if isinstance(a, dict) else str(a)
                                for a in auth
                            )
                        yr = str(item.get("year") or "")
                        if not yr and isinstance(item.get("issued"), dict):
                            dp = item["issued"].get("date-parts", [[""]])
                            if dp and dp[0]:
                                yr = str(dp[0][0])
                        doi = str(item.get("DOI") or item.get("doi") or "")
                        bibliography.append({
                            "citekey": str(item.get("id") or item.get("citekey") or f"csl_{idx_r}"),
                            "entry_type": str(item.get("type") or "article"),
                            "author": str(auth),
                            "surnames": split_author_surnames(str(auth)),
                            "year": yr[:4],
                            "title": str(item.get("title") or ""),
                            "venue": str(item.get("container-title") or item.get("journal") or item.get("venue") or ""),
                            "volume": str(item.get("volume") or ""),
                            "number": str(item.get("issue") or ""),
                            "pages": str(item.get("page") or item.get("pages") or ""),
                            "doi": re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.I),
                            "url": str(item.get("URL") or item.get("url") or ""),
                            "source_format": "csl_json",
                            "file": rel,
                            "locator": f"{rel}:item{idx_r}",
                        })
                    rec["category"] = "bibliography"
                else:
                    flat = flatten_structured(data, rel, line_map=line_map, raw_lines=raw_lines)
                    for item in flat:
                        val = item["value"]
                        parameters.append({
                            "key": item["key"],
                            "value": val,
                            "unit": "",
                            "file": rel,
                            "locator": item["locator"],
                            "snippet": f"{item['key']} = {val}",
                        })
                        if isinstance(val, (int, float)) and not isinstance(val, bool):
                            numbers_index.append({
                                "value": float(val),
                                "raw": str(val),
                                "unit": "",
                                "kind": "config_or_json_value",
                                "entity": rel,
                                "metric": item["key"],
                                "file": rel,
                                "locator": item["locator"],
                                "snippet": f"{item['key']} = {val}",
                            })
                    rec["category"] = "config_or_structured_metrics"
                if truncated:
                    intake_warnings.append(f"Config/JSON file truncated at {max_file_chars} chars: {rel}")

            elif ext in BIB_EXTS:
                text, truncated, _ = safe_read_text(fpath, max_file_chars)
                entries = parse_bibtex(text, rel) if ext == ".bib" else parse_ris(text, rel)
                bibliography.extend(entries)
                rec["category"] = "bibliography"
                rec["entry_count"] = len(entries)
                if truncated:
                    intake_warnings.append(f"Bibliography file truncated: {rel}")

            elif ext in TEXT_EXTS:
                text, truncated, _ = safe_read_text(fpath, max_file_chars)
                all_text_corpus_lower.append(text.lower())
                sigs = extract_text_signals(text, rel, loc_prefix="L")
                md_tables, md_nums, md_dlts = extract_markdown_tables(text, rel)
                tables.extend(md_tables)
                computed_deltas.extend(md_dlts)
                numbers_index.extend(md_nums)
                numbers_index.extend(sigs["numbers"])
                parameters.extend(sigs["parameters"])
                captions_inventory.extend(sigs["captions"])
                equations.extend(sigs["equations"])
                acronyms.extend(sigs["acronyms"])
                bibliography.extend(extract_text_references(text, rel, loc_prefix="L"))
                sections_and_notes.append({
                    "file": rel,
                    "line_count": len(text.splitlines()),
                    "headings": sigs["headings"],
                    "excerpt": text[:600],
                })
                rec["category"] = "code_or_log" if ext in (".py", ".r", ".sh", ".log", ".out") else "manuscript_or_notes"
                if truncated:
                    intake_warnings.append(f"Text file truncated at {max_file_chars} chars: {rel}")

            elif ext == ".docx":
                dres = parse_docx_stdlib(fpath, rel)
                all_text_corpus_lower.append(dres.get("text_preview", "").lower())
                tables.extend(dres.get("tables", []))
                computed_deltas.extend(dres.get("deltas", []))
                bibliography.extend(dres.get("references", []))
                sigs = dres.get("signals", {})
                numbers_index.extend(sigs.get("numbers", []))
                parameters.extend(sigs.get("parameters", []))
                captions_inventory.extend(sigs.get("captions", []))
                equations.extend(sigs.get("equations", []))
                acronyms.extend(sigs.get("acronyms", []))
                sections_and_notes.append({
                    "file": rel,
                    "paragraph_count": dres.get("paragraph_count", 0),
                    "headings": sigs.get("headings", []),
                    "excerpt": dres.get("text_preview", "")[:600],
                })
                for mf in dres.get("media_files", []):
                    figures_inventory.append({
                        "file": f"{rel}::{mf}",
                        "filename": Path(mf).name,
                        "source_type": "docx_embedded_media",
                        "has_caption_in_source": False,
                    })
                intake_warnings.extend(dres.get("warnings", []))
                rec["category"] = "docx_document"

            elif ext == ".pdf":
                pres = parse_pdf_multibackend(fpath, rel, max_file_chars)
                sigs = pres.get("signals", {})
                numbers_index.extend(sigs.get("numbers", []))
                parameters.extend(sigs.get("parameters", []))
                captions_inventory.extend(sigs.get("captions", []))
                equations.extend(sigs.get("equations", []))
                acronyms.extend(sigs.get("acronyms", []))
                bibliography.extend(pres.get("references", []))
                intake_warnings.extend(pres.get("warnings", []))
                rec["category"] = "pdf_document"
                rec["pdf_backend"] = pres.get("backend")
                rec["page_count"] = pres.get("page_count", 0)

            elif ext in IMAGE_EXTS:
                img_info = inspect_image_header(fpath)
                figures_inventory.append({
                    "file": rel,
                    "filename": fpath.name,
                    "stem": fpath.stem,
                    "source_type": "image_file",
                    "width": img_info["width"],
                    "height": img_info["height"],
                    "format": img_info["format"],
                    "has_caption_in_source": False,
                })
                rec["category"] = "figure_image"
            else:
                rec["category"] = "other"
                rec["status"] = "recorded_metadata_only"
        except Exception as exc:
            rec["status"] = "error"
            rec["error"] = str(exc)
            intake_warnings.append(f"Error parsing {rel}: {exc}")

        file_records.append(rec)

    # Check whether image files have corresponding captions/mentions in text
    joined_corpus = "\n".join(all_text_corpus_lower)
    cap_blob = " ".join((c.get("label", "") + " " + c.get("caption", "")).lower() for c in captions_inventory)
    for fig in figures_inventory:
        fname = fig["filename"].lower()
        stem = Path(fname).stem.lower()
        fig_num_m = re.search(r"(?:fig|figure|图)[_\-\s]*(\d+)", stem, re.I)
        has_cap = (fname in joined_corpus) or (stem in joined_corpus)
        if not has_cap and fig_num_m:
            num = fig_num_m.group(1)
            if re.search(rf"(?:fig\.?|figure|图)\s*{num}\b", cap_blob, re.I):
                has_cap = True
        fig["has_caption_in_source"] = has_cap
        if not has_cap:
            missing_signals.append({
                "field": f"figure_caption_{re.sub(r'[^a-zA-Z0-9]+', '_', stem)}",
                "recommended_marker": f"[MISSING_IN_SOURCE:figure_caption_{re.sub(r'[^a-zA-Z0-9]+', '_', stem)}]",
                "detail": f"Image asset '{fig['file']}' has no caption or textual description in /input/.",
            })

    bib_audit = audit_bibliography(bibliography)
    for inc in bib_audit["incomplete_entries"]:
        if "doi_or_url" in inc["missing"]:
            missing_signals.append({
                "field": f"doi_{inc['citekey']}",
                "recommended_marker": f"[MISSING_IN_SOURCE:doi_{inc['citekey']}]",
                "detail": f"Bibliography entry '{inc['citekey']}' ({inc['locator']}) lacks DOI/URL.",
            })

    conflicts = detect_cross_file_conflicts(parameters, numbers_index)

    materials_index = {
        "schema_version": SCRIPT_VERSION,
        "input_dir": str(input_dir),
        "runtime_capabilities": detect_runtime_capabilities(),
        "files": file_records,
        "duplicate_files": duplicate_files,
        "tables": tables,
        "computed_deltas": computed_deltas,
        "parameters": parameters,
        "numbers_index": numbers_index,
        "bibliography": bibliography,
        "bib_audit": bib_audit,
        "figures_and_tables": {
            "figure_assets": figures_inventory,
            "captions": captions_inventory,
        },
        "sections_and_notes": sections_and_notes,
        "equations": equations,
        "acronyms": acronyms,
        "conflicts": conflicts,
        "missing_signals": missing_signals,
        "intake_warnings": intake_warnings,
        "summary": {
            "total_files": len(file_records),
            "tables_count": len(tables),
            "computed_deltas_count": len(computed_deltas),
            "parameters_count": len(parameters),
            "numbers_indexed": len(numbers_index),
            "bibliography_count": len(bibliography),
            "figures_count": len(figures_inventory),
            "captions_count": len(captions_inventory),
            "conflicts_count": len(conflicts),
            "missing_signals_count": len(missing_signals),
        },
    }

    (work_dir / "case_brief.json").write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (work_dir / "materials_index.json").write_text(json.dumps(materials_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return case_brief, materials_index


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic academic manuscript materials intake.")
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Work directory for case_brief.json and materials_index.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json.")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md.")
    ap.add_argument("--max-file-chars", type=int, default=200000, help="Character limit per text file before head/tail truncation.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        print(f"ERROR: input directory does not exist: {input_dir}", file=sys.stderr)
        return 2

    case_brief, index = run_intake(
        input_dir=input_dir,
        work_dir=Path(args.work_dir),
        case_json_path=Path(args.case_json) if args.case_json else None,
        task_md_path=Path(args.task_md) if args.task_md else None,
        max_file_chars=args.max_file_chars,
    )
    s = index["summary"]
    print(
        f"[INTAKE OK] case_id={case_brief['case_id']} lang={case_brief['language']} style={case_brief['citation_style']} "
        f"files={s['total_files']} tables={s['tables_count']} deltas={s['computed_deltas_count']} "
        f"bib={s['bibliography_count']} conflicts={s['conflicts_count']} missing={s['missing_signals_count']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
