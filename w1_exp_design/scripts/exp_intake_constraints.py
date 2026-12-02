#!/usr/bin/env python3
"""Script 1: Deterministic Intake & Source/Constraint Indexer for Experimental Design.

Reads /input/case.json, /input/task.md, and all actual source files under /input/
(.json, .md, .txt, .tex, .csv, .tsv, .yaml, .yml, .pdf, .docx, .xlsx) to build:
  - /app/work/constraint_index.json : full source-grounded constraint & numeric ledger
  - /app/work/case_brief.json       : compact structured brief for rapid planning

Python 3.8+ stdlib baseline; optional pymupdf/pdfplumber/pypdf/pdftotext/pyyaml
accelerations with graceful fallbacks. Never fabricates missing source content.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Constants & Regex Patterns
# ---------------------------------------------------------------------------

TEXT_EXTS = {".md", ".markdown", ".txt", ".tex", ".rst"}
CSV_EXTS = {".csv", ".tsv"}
YAML_EXTS = {".yaml", ".yml"}
JSON_EXTS = {".json"}
PDF_EXTS = {".pdf"}
OFFICE_EXTS = {".docx", ".xlsx"}

UNITS_PATTERN = (
    r"(?:"
    r"°C|degC|deg\s*C|K|°F|"
    r"mM|uM|µM|nM|pM|M|mol/L|mmol/L|mg/mL|ug/mL|µg/mL|ng/mL|g/L|mg/L|ppm|ppb|wt%|vol%|v/v|w/v|%|"
    r"mL|uL|µL|nL|L|kg|g|mg|ug|µg|ng|"
    r"ms|s|sec|min|h|hr|hrs|hour|hours|day|days|week|weeks|"
    r"Hz|kHz|MHz|GHz|V|mV|kV|A|mA|uA|W|mW|kW|Ohm|kOhm|Pa|kPa|MPa|bar|mbar|atm|psi|Torr|"
    r"nm|um|µm|mm|cm|m|rpm|rcf|xg|g-force|Gy|Sv|dB|dBm|lux|pH|"
    r"USD|CNY|RMB|EUR|GBP|\$|¥|€|runs|samples|replicates|plates|wells|slots|batches|packs|vials|kits|tubes|hours/day"
    r")"
)

NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<prefix>[$¥€])?"
    r"(?P<num>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"(?:\s*(?P<unit>" + UNITS_PATTERN + r"))?"
    r"(?![A-Za-z0-9_])"
)

RANGE_RE = re.compile(
    r"(?P<lo>[+-]?\d+(?:\.\d+)?)\s*(?:to|~|-|–|—|\.\.)\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>"
    + UNITS_PATTERN
    + r")?",
    re.IGNORECASE,
)

DISCRETE_LIST_RE = re.compile(
    r"(?P<label>[A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\s/\-\u4e00-\u9fff]{1,40}?)\s*"
    r"(?:in|=|:|levels?\s*[:=]?|values?\s*[:=]?|取值\s*[:：]?|水平\s*[:：]?)\s*"
    r"[\[\(\{]\s*(?P<items>[^\]\)\}]{3,160})\s*[\]\)\}]"
    r"(?:\s*(?P<unit>" + UNITS_PATTERN + r"))?",
    re.IGNORECASE,
)

OBJECTIVE_KW_RE = re.compile(
    r"\b(?:objective|goal|aim|hypothesis|hypotheses|h0|h1|primary endpoint|research question|target metric|"
    r"optimize|maximis?e|minimis?e|compare|evaluate|test whether)\b|"
    r"(?:研究目标|实验目标|核心目标|可检验假设|原假设|备择假设|主要终点|优化目标|假设)",
    re.IGNORECASE,
)

VARIABLE_KW_RE = re.compile(
    r"\b(?:independent variable|dependent variable|controlled variable|confound(?:er|ing)|nuisance|"
    r"factor|covariate|readout|response variable|metric|iv|dv|cv)\b|"
    r"(?:自变量|因变量|控制变量|混杂因素|干扰因素|变量|因子|响应指标|测量方式|操作定义)",
    re.IGNORECASE,
)

RESOURCE_KW_RE = re.compile(
    r"\b(?:budget|cost|price|pricing|quote|fee|rate|hourly|pack size|reagent|consumable|equipment|"
    r"instrument|booking|slot|schedule|window|lead time|capacity|stock|inventory|deadline|duration|"
    r"time limit|max_cost|max_hours|currency|usd|cny|rmb)\b|"
    r"(?:预算|费用|价格|单价|成本|耗材|试剂|设备|仪器|型号|量程|预约|排期|时间窗|工期|库存|交期|规格|替代)",
    re.IGNORECASE,
)

SAFETY_KW_RE = re.compile(
    r"\b(?:safety|biosafety|bsl-?\d|ehs|irb|iacuc|ethics|ethical|hazard|toxic|corrosive|flammable|"
    r"carcinogen|radiation|laser|high voltage|fume hood|ppe|autoclave|waste disposal|msds|sds|"
    r"human subject|animal|informed consent|approval|compliance|prohibited|forbidden)\b|"
    r"(?:安全|生物安全|伦理|审批|防护|通风橱|有毒|腐蚀|易燃|危化|废弃物|高危|高压|辐射|合规|禁止|上限)",
    re.IGNORECASE,
)

BASELINE_KW_RE = re.compile(
    r"\b(?:baseline|prior|pilot|literature|reported|benchmark|reference|control mean|historical|"
    r"standard deviation|sd|cv%|lod|loq|recovery|sensitivity|specificity|yield|accuracy|ic50|ec50|r2)\b|"
    r"(?:基线|预实验|文献|历史数据|参考值|对照组|标准差|变异系数|检出限|定量限|回收率|产率|灵敏度)",
    re.IGNORECASE,
)

CONTROL_KW_RE = re.compile(
    r"\b(?:positive control|negative control|blank|vehicle|sham|internal standard|standard curve|"
    r"calibration curve|replicate|biological replicate|technical replicate|randomize|randomisation|blocking)\b|"
    r"(?:阳性对照|阴性对照|空白对照|溶剂对照|假手术对照|内标|标准曲线|重复|生物学重复|技术重复|随机化|区组)",
    re.IGNORECASE,
)

CID_OR_PUA_RE = re.compile(r"\(cid:\d+\)|\ufffd|[\ue000-\uf8ff]")


# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------

def sha256_prefix(path: Path, length: int = 12) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:length]


def clean_snippet(text: str, max_len: int = 240) -> str:
    s = re.sub(r"\s+", " ", text).strip()
    if len(s) > max_len:
        return s[: max_len - 3] + "..."
    return s


def parse_number_str(raw: str) -> Optional[float]:
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def extract_numbers(text: str) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for m in NUM_UNIT_RE.finditer(text):
        raw = m.group("num")
        val = parse_number_str(raw)
        if val is None:
            continue
        unit = (m.group("unit") or m.group("prefix") or "").strip()
        start = max(0, m.start() - 35)
        end = min(len(text), m.end() + 35)
        results.append(
            {
                "raw": (m.group("prefix") or "") + raw,
                "value": val,
                "unit": unit,
                "context": clean_snippet(text[start:end], 100),
            }
        )
    return results


def garble_ratio(text: str) -> float:
    if not text:
        return 0.0
    non_ws = re.sub(r"\s+", "", text)
    if not non_ws:
        return 0.0
    bad = len(CID_OR_PUA_RE.findall(non_ws))
    return bad / max(len(non_ws), 1)


# ---------------------------------------------------------------------------
# Lightweight Pure-Python YAML Fallback Parser
# ---------------------------------------------------------------------------

def _parse_yaml_scalar(token: str) -> Any:
    s = token.strip()
    if not s or s.lower() in ("null", "~", "none"):
        return None
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(p) for p in inner.split(",")]
    if s.startswith("{") and s.endswith("}"):
        try:
            return json.loads(s)
        except Exception:
            return s
    try:
        if "." in s or "e" in s.lower():
            return float(s)
        return int(s)
    except ValueError:
        return s


def simple_yaml_load(text: str) -> Any:
    """Fallback indentation-based YAML parser for common flat/nested configs."""
    lines: List[Tuple[int, str]] = []
    for raw_line in text.splitlines():
        stripped = raw_line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        if stripped.strip() in ("---", "..."):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        lines.append((indent, stripped.strip()))

    if not lines:
        return {}

    def parse_block(idx: int, min_indent: int) -> Tuple[Any, int]:
        if idx >= len(lines):
            return {}, idx
        is_list = lines[idx][1].startswith("- ") or lines[idx][1] == "-"
        if is_list:
            arr: List[Any] = []
            while idx < len(lines) and lines[idx][0] >= min_indent:
                cur_indent, content = lines[idx]
                if cur_indent > min_indent:
                    break
                if not (content.startswith("- ") or content == "-"):
                    break
                item_str = content[2:].strip() if content.startswith("- ") else ""
                idx += 1
                if not item_str:
                    if idx < len(lines) and lines[idx][0] > cur_indent:
                        val, idx = parse_block(idx, lines[idx][0])
                        arr.append(val)
                    else:
                        arr.append(None)
                elif ":" in item_str and not item_str.startswith(("{", "[", '"', "'")):
                    k, v = item_str.split(":", 1)
                    obj: Dict[str, Any] = {}
                    v = v.strip()
                    if v:
                        obj[k.strip()] = _parse_yaml_scalar(v)
                    else:
                        if idx < len(lines) and lines[idx][0] > cur_indent:
                            sub, idx = parse_block(idx, lines[idx][0])
                            obj[k.strip()] = sub
                        else:
                            obj[k.strip()] = None
                    while idx < len(lines) and lines[idx][0] > cur_indent:
                        sub_indent, sub_content = lines[idx]
                        if ":" in sub_content and not sub_content.startswith("- "):
                            sk, sv = sub_content.split(":", 1)
                            idx += 1
                            sv = sv.strip()
                            if sv:
                                obj[sk.strip()] = _parse_yaml_scalar(sv)
                            elif idx < len(lines) and lines[idx][0] > sub_indent:
                                sub_val, idx = parse_block(idx, lines[idx][0])
                                obj[sk.strip()] = sub_val
                            else:
                                obj[sk.strip()] = None
                        else:
                            break
                    arr.append(obj)
                else:
                    arr.append(_parse_yaml_scalar(item_str))
            return arr, idx

        mapping: Dict[str, Any] = {}
        while idx < len(lines) and lines[idx][0] >= min_indent:
            cur_indent, content = lines[idx]
            if cur_indent < min_indent:
                break
            if content.startswith("- "):
                break
            if ":" not in content:
                idx += 1
                continue
            k, v = content.split(":", 1)
            key = k.strip().strip('"').strip("'")
            val_str = v.strip()
            idx += 1
            if val_str in ("|", ">", "|-", ">-"):
                block_lines: List[str] = []
                while idx < len(lines) and lines[idx][0] > cur_indent:
                    block_lines.append(lines[idx][1])
                    idx += 1
                mapping[key] = "\n".join(block_lines)
            elif val_str:
                mapping[key] = _parse_yaml_scalar(val_str)
            else:
                if idx < len(lines) and lines[idx][0] > cur_indent:
                    sub, idx = parse_block(idx, lines[idx][0])
                    mapping[key] = sub
                else:
                    mapping[key] = None
        return mapping, idx

    parsed, _ = parse_block(0, lines[0][0])
    return parsed


def load_yaml_file(path: Path, stdlib_only: bool = False) -> Tuple[Any, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not stdlib_only:
        try:
            import yaml  # type: ignore

            return yaml.safe_load(text), "pyyaml"
        except Exception:
            pass
    return simple_yaml_load(text), "stdlib_yaml_fallback"


# ---------------------------------------------------------------------------
# Multi-Format File Parsers
# ---------------------------------------------------------------------------

def parse_pdf_file(
    path: Path, source_id: str, rel_path: str, stdlib_only: bool = False
) -> Tuple[List[Dict[str, Any]], str, str, List[str]]:
    """Parse PDF with cascading backends; never crash on missing libs."""
    chunks: List[Dict[str, Any]] = []
    warnings: List[str] = []
    pages_text: List[Tuple[int, str]] = []
    backend = "none"

    if not stdlib_only:
        # 1. PyMuPDF (fitz)
        try:
            import fitz  # type: ignore

            doc = fitz.open(str(path))
            for i, page in enumerate(doc, start=1):
                pages_text.append((i, page.get_text("text") or ""))
            doc.close()
            backend = "pymupdf"
        except Exception:
            pass

        # 2. pdfplumber
        if backend == "none":
            try:
                import pdfplumber  # type: ignore

                with pdfplumber.open(str(path)) as pdf:
                    for i, page in enumerate(pdf.pages, start=1):
                        txt = page.extract_text() or ""
                        tables = page.extract_tables() or []
                        if tables:
                            tbl_lines = []
                            for t_idx, tbl in enumerate(tables, start=1):
                                tbl_lines.append(f"[Table {t_idx}]")
                                for row in tbl:
                                    tbl_lines.append(" | ".join(str(c or "").strip() for c in row))
                            txt = txt + "\n" + "\n".join(tbl_lines)
                        pages_text.append((i, txt))
                backend = "pdfplumber"
            except Exception:
                pass

        # 3. pypdf
        if backend == "none":
            try:
                import pypdf  # type: ignore

                reader = pypdf.PdfReader(str(path))
                for i, page in enumerate(reader.pages, start=1):
                    pages_text.append((i, page.extract_text() or ""))
                backend = "pypdf"
            except Exception:
                pass

    # 4. pdftotext CLI
    if backend == "none" and not stdlib_only:
        pdftotext_bin = shutil.which("pdftotext")
        if pdftotext_bin:
            try:
                proc = subprocess.run(
                    [pdftotext_bin, "-layout", str(path), "-"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout:
                    for i, page_txt in enumerate(proc.stdout.split("\f"), start=1):
                        if page_txt.strip() or i == 1:
                            pages_text.append((i, page_txt))
                    backend = "pdftotext"
            except Exception:
                pass

    if backend == "none":
        warnings.append(
            f"[UNREADABLE_PDF] {rel_path}: no PDF extraction backend succeeded "
            "(tried pymupdf, pdfplumber, pypdf, pdftotext); do not fabricate PDF contents."
        )
        return chunks, backend, "unreadable", warnings

    non_empty_pages = 0
    for page_no, raw_text in pages_text:
        gr = garble_ratio(raw_text)
        if len(raw_text.strip()) < 20 or gr > 0.15:
            warnings.append(
                f"[UNREADABLE_OR_SCANNED_PAGE] {rel_path} page_{page_no}: "
                f"chars={len(raw_text.strip())}, garble_ratio={gr:.2f}; inspect via OCR/render before citing."
            )
            if not raw_text.strip():
                continue
        non_empty_pages += 1
        paras = [p.strip() for p in re.split(r"\n\s*\n", raw_text) if p.strip()]
        for p_idx, para in enumerate(paras, start=1):
            chunks.append(
                {
                    "source_id": source_id,
                    "rel_path": rel_path,
                    "locator": f"{rel_path}#page_{page_no}:p{p_idx}",
                    "page": page_no,
                    "section": f"page_{page_no}",
                    "text": para,
                }
            )

    status = "parsed" if non_empty_pages == len(pages_text) and non_empty_pages > 0 else "partial"
    if non_empty_pages == 0:
        status = "unreadable"
    return chunks, backend, status, warnings


def parse_text_file(
    path: Path, source_id: str, rel_path: str
) -> Tuple[List[Dict[str, Any]], str, str, List[str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    chunks: List[Dict[str, Any]] = []
    cur_section = "root"
    buf: List[str] = []
    start_line = 1

    def flush(end_line: int) -> None:
        nonlocal buf
        joined = "\n".join(buf).strip()
        if joined:
            chunks.append(
                {
                    "source_id": source_id,
                    "rel_path": rel_path,
                    "locator": f"{rel_path}:L{start_line}-L{end_line}",
                    "section": cur_section,
                    "text": joined,
                }
            )
        buf = []

    for idx, line in enumerate(lines, start=1):
        heading_m = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        tex_sec_m = re.match(r"^\\(?:sub)*section\*?\{(.+?)\}", line.strip())
        if heading_m or tex_sec_m:
            flush(idx - 1)
            cur_section = (heading_m.group(2) if heading_m else tex_sec_m.group(1)).strip()
            start_line = idx
            buf.append(line)
        elif not line.strip():
            flush(idx - 1)
            start_line = idx + 1
        else:
            if not buf:
                start_line = idx
            buf.append(line)
    flush(len(lines))
    return chunks, "stdlib_text", "parsed", []


def parse_csv_file(
    path: Path, source_id: str, rel_path: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str, str, List[str]]:
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    chunks: List[Dict[str, Any]] = []
    rows_out: List[Dict[str, Any]] = []
    raw = path.read_text(encoding="utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(raw), delimiter=delimiter)
    headers = reader.fieldnames or []
    for row_idx, row in enumerate(reader, start=2):
        cleaned = {str(k).strip(): (str(v).strip() if v is not None else "") for k, v in row.items() if k is not None}
        loc = f"{rel_path}:row_{row_idx}"
        rows_out.append({"locator": loc, "source_id": source_id, "row": cleaned})
        row_text = "; ".join(f"{k}={v}" for k, v in cleaned.items() if v != "")
        chunks.append(
            {
                "source_id": source_id,
                "rel_path": rel_path,
                "locator": loc,
                "section": f"table({','.join(headers[:5])})",
                "text": row_text,
            }
        )
    return chunks, rows_out, "stdlib_csv", "parsed", []


def parse_office_file(
    path: Path, source_id: str, rel_path: str
) -> Tuple[List[Dict[str, Any]], str, str, List[str]]:
    """Pure-stdlib XML extraction for .docx and .xlsx when present."""
    chunks: List[Dict[str, Any]] = []
    warnings: List[str] = []
    ext = path.suffix.lower()
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if ext == ".docx" and "word/document.xml" in zf.namelist():
                root = ET.fromstring(zf.read("word/document.xml"))
                p_idx = 0
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
                        joined = "".join(texts).strip()
                        if joined:
                            p_idx += 1
                            chunks.append(
                                {
                                    "source_id": source_id,
                                    "rel_path": rel_path,
                                    "locator": f"{rel_path}#p{p_idx}",
                                    "section": "docx_body",
                                    "text": joined,
                                }
                            )
                return chunks, "stdlib_docx_xml", "parsed", warnings
            if ext == ".xlsx":
                shared: List[str] = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in ss_root.iter():
                        if si.tag.endswith("}si"):
                            shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
                sheet_names = sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
                for s_name in sheet_names:
                    s_root = ET.fromstring(zf.read(s_name))
                    sheet_label = Path(s_name).stem
                    for row in s_root.iter():
                        if row.tag.endswith("}row"):
                            r_num = row.attrib.get("r", "?")
                            vals = []
                            for c in row:
                                if not c.tag.endswith("}c"):
                                    continue
                                c_type = c.attrib.get("t", "")
                                v_el = next((ch for ch in c if ch.tag.endswith("}v")), None)
                                if v_el is None or v_el.text is None:
                                    continue
                                val = v_el.text
                                if c_type == "s" and val.isdigit() and int(val) < len(shared):
                                    val = shared[int(val)]
                                vals.append(f"{c.attrib.get('r', '')}={val}")
                            if vals:
                                chunks.append(
                                    {
                                        "source_id": source_id,
                                        "rel_path": rel_path,
                                        "locator": f"{rel_path}#{sheet_label}:row_{r_num}",
                                        "section": sheet_label,
                                        "text": "; ".join(vals),
                                    }
                                )
                return chunks, "stdlib_xlsx_xml", "parsed", warnings
    except Exception as exc:
        warnings.append(f"[UNREADABLE_OFFICE] {rel_path}: {exc}")
        return chunks, "stdlib_xml_failed", "unreadable", warnings
    return chunks, "unsupported", "unreadable", [f"[UNREADABLE_OFFICE] {rel_path}: missing expected XML entry"]


def flatten_structured_data(
    obj: Any, source_id: str, rel_path: str, prefix: str = ""
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Flatten JSON/YAML into chunks and structured key-value leaves with exact JSON-path locators."""
    chunks: List[Dict[str, Any]] = []
    leaves: List[Dict[str, Any]] = []

    def walk(node: Any, path_str: str) -> None:
        if isinstance(node, dict):
            # If dict looks like a compact item record (e.g. reagent/equipment/parameter/slot), emit as chunk too
            scalar_items = {
                k: v for k, v in node.items() if isinstance(v, (str, int, float, bool)) or (
                    isinstance(v, list) and len(v) <= 12 and all(isinstance(x, (str, int, float, bool)) for x in v)
                )
            }
            if scalar_items and path_str:
                summary = "; ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in scalar_items.items())
                chunks.append(
                    {
                        "source_id": source_id,
                        "rel_path": rel_path,
                        "locator": f"{rel_path}#{path_str}",
                        "section": path_str,
                        "text": summary,
                    }
                )
            for k, v in node.items():
                next_path = f"{path_str}.{k}" if path_str else str(k)
                walk(v, next_path)
        elif isinstance(node, list):
            if node and all(isinstance(x, (str, int, float, bool)) for x in node):
                val_str = json.dumps(node, ensure_ascii=False)
                loc = f"{rel_path}#{path_str}"
                leaves.append({"locator": loc, "source_id": source_id, "key_path": path_str, "value": node})
                chunks.append(
                    {
                        "source_id": source_id,
                        "rel_path": rel_path,
                        "locator": loc,
                        "section": path_str,
                        "text": f"{path_str}: {val_str}",
                    }
                )
            else:
                for idx, item in enumerate(node):
                    walk(item, f"{path_str}[{idx}]")
        else:
            loc = f"{rel_path}#{path_str}"
            leaves.append({"locator": loc, "source_id": source_id, "key_path": path_str, "value": node})
            if not path_str or "." not in path_str:
                chunks.append(
                    {
                        "source_id": source_id,
                        "rel_path": rel_path,
                        "locator": loc,
                        "section": path_str or "root",
                        "text": f"{path_str}: {node}",
                    }
                )

    walk(obj, prefix)
    return chunks, leaves


# ---------------------------------------------------------------------------
# Semantic Constraint & Contract Extraction
# ---------------------------------------------------------------------------

def extract_output_contract(case_data: Dict[str, Any]) -> Dict[str, Any]:
    """Extract verbatim output_contract and normalize required top-level keys."""
    raw_contract = case_data.get("output_contract")
    required_keys: List[str] = []

    if isinstance(raw_contract, list):
        for item in raw_contract:
            if isinstance(item, str):
                required_keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                required_keys.append(str(item["name"]))
    elif isinstance(raw_contract, dict):
        if isinstance(raw_contract.get("required_fields"), list):
            required_keys.extend(str(x) for x in raw_contract["required_fields"])
        elif isinstance(raw_contract.get("required"), list):
            required_keys.extend(str(x) for x in raw_contract["required"])
        elif isinstance(raw_contract.get("fields"), dict):
            required_keys.extend(str(k) for k in raw_contract["fields"].keys())
        elif isinstance(raw_contract.get("fields"), list):
            for item in raw_contract["fields"]:
                if isinstance(item, str):
                    required_keys.append(item)
                elif isinstance(item, dict) and "name" in item:
                    required_keys.append(str(item["name"]))
        elif isinstance(raw_contract.get("properties"), dict):
            required_keys.extend(str(k) for k in raw_contract["properties"].keys())
        else:
            # Treat top-level keys of output_contract dict as the required schema keys
            ignore = {"format", "file", "filename", "path", "description", "notes", "version"}
            for k in raw_contract.keys():
                if str(k) not in ignore:
                    required_keys.append(str(k))

    # Deduplicate preserving order
    seen = set()
    dedup_keys: List[str] = []
    for k in required_keys:
        if k not in seen:
            seen.add(k)
            dedup_keys.append(k)

    return {
        "raw": raw_contract,
        "required_top_level_keys": dedup_keys,
    }


def extract_structured_contracts_from_obj(
    obj: Any, source_id: str, rel_path: str, out_contracts: Dict[str, Any]
) -> None:
    """Heuristically harvest explicit prospective budget, booking, equipment, reagent, and parameter domains."""
    budget_keys = {"budget", "max_budget", "cost_limit", "max_cost", "budget_limit", "budget_usd", "budget_cny"}
    time_keys = {
        "max_hours", "time_limit_hours", "time_budget_hours", "deadline_hours",
        "max_days", "time_limit_days", "total_hours", "max_wall_hours",
    }

    def _as_float(val: Any) -> Optional[float]:
        if isinstance(val, bool):
            return None
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str):
            return parse_number_str(val.strip().lstrip("$¥€"))
        return None

    def _fmt_loc(p: str, leaf: Optional[str] = None) -> str:
        full_p = f"{p}.{leaf}" if (p and leaf) else (leaf or p)
        if not full_p:
            return rel_path
        sep = ":" if "#" in rel_path else "#"
        return f"{rel_path}{sep}{full_p}"

    def walk(node: Any, path_str: str) -> None:
        if isinstance(node, dict):
            lower_map = {str(k).lower(): (k, v) for k, v in node.items()}

            # Detect budget ceilings
            for bk in budget_keys:
                if bk in lower_map:
                    num = _as_float(lower_map[bk][1])
                    if num is not None:
                        currency = (
                            lower_map.get("currency", (None, ""))[1]
                            or ("USD" if "usd" in bk else "CNY" if "cny" in bk else "")
                        )
                        out_contracts["budget_ceilings"].append(
                            {
                                "field": f"{path_str}.{lower_map[bk][0]}" if path_str else str(lower_map[bk][0]),
                                "value": num,
                                "currency": str(currency),
                                "locator": _fmt_loc(path_str, str(lower_map[bk][0])),
                                "source_id": source_id,
                                "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]",
                            }
                        )

            # Detect time ceilings
            for tk in time_keys:
                if tk in lower_map:
                    num = _as_float(lower_map[tk][1])
                    if num is not None:
                        unit = "days" if "day" in tk else "hours"
                        out_contracts["time_ceilings"].append(
                            {
                                "field": f"{path_str}.{lower_map[tk][0]}" if path_str else str(lower_map[tk][0]),
                                "value": num,
                                "unit": unit,
                                "locator": _fmt_loc(path_str, str(lower_map[tk][0])),
                                "source_id": source_id,
                                "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]",
                            }
                        )

            # Detect finite parameter domain dict (has min/max or levels/allowed_values/domain)
            has_domain = any(
                k in lower_map for k in ("levels", "allowed_values", "discrete_values", "domain", "values")
            ) or ("min" in lower_map and "max" in lower_map)
            if has_domain and (path_str or "name" in lower_map or "parameter" in lower_map):
                default_name = path_str.split(".")[-1] if path_str else str(lower_map.get("parameter", (None, "param"))[1])
                rec: Dict[str, Any] = {
                    "name": str(lower_map.get("name", (None, default_name))[1]),
                    "locator": _fmt_loc(path_str),
                    "source_id": source_id,
                }
                for fld in ("min", "max", "step", "unit", "levels", "allowed_values", "discrete_values", "domain", "values"):
                    if fld in lower_map and lower_map[fld][1] not in ("", None):
                        raw_v = lower_map[fld][1]
                        if fld in ("min", "max", "step"):
                            f_v = _as_float(raw_v)
                            rec[fld] = f_v if f_v is not None else raw_v
                        else:
                            rec[fld] = raw_v
                out_contracts["parameter_domains"].append(rec)

            # Detect reagent/equipment/booking contract records
            if any(k in lower_map for k in ("unit_price", "pack_price", "price", "hourly_rate", "slot_price", "rate_per_hour")):
                default_name = path_str.split(".")[-1] if path_str else "item"
                rec = {
                    "name": str(
                        lower_map.get("name", lower_map.get("item", lower_map.get("model", (None, default_name))))[1]
                    ),
                    "locator": _fmt_loc(path_str),
                    "source_id": source_id,
                    "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]",
                    "details": {
                        str(k): v
                        for k, v in node.items()
                        if isinstance(v, (str, int, float, bool)) or (
                            isinstance(v, list) and len(v) <= 12 and all(isinstance(x, (str, int, float, bool)) for x in v)
                        )
                    },
                }
                out_contracts["price_and_booking_items"].append(rec)

            for k, v in node.items():
                next_p = f"{path_str}.{k}" if path_str else str(k)
                walk(v, next_p)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, f"{path_str}[{idx}]")

    walk(obj, "")


def extract_constraints_from_chunks(
    chunks: List[Dict[str, Any]],
    structured_contracts: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Scan all indexed text/table/json chunks for domain constraints and numeric ledger."""
    objectives: List[Dict[str, Any]] = []
    variables: List[Dict[str, Any]] = []
    controls_mentioned: List[Dict[str, Any]] = []
    resources: List[Dict[str, Any]] = []
    safety: List[Dict[str, Any]] = []
    baselines: List[Dict[str, Any]] = []
    text_domains: List[Dict[str, Any]] = []
    numeric_ledger: List[Dict[str, Any]] = []
    seen_num_keys = set()

    for ch in chunks:
        text = ch.get("text", "")
        loc = ch.get("locator", "")
        sid = ch.get("source_id", "")
        snip = clean_snippet(text, 240)
        nums = extract_numbers(text)

        for n in nums:
            key = (sid, loc, n["raw"], n["unit"])
            if key not in seen_num_keys:
                seen_num_keys.add(key)
                numeric_ledger.append(
                    {
                        "raw": n["raw"],
                        "value": n["value"],
                        "unit": n["unit"],
                        "source_id": sid,
                        "locator": loc,
                        "context": n["context"],
                    }
                )

        if OBJECTIVE_KW_RE.search(text):
            objectives.append({"source_id": sid, "locator": loc, "snippet": snip})
        if VARIABLE_KW_RE.search(text):
            variables.append(
                {
                    "source_id": sid,
                    "locator": loc,
                    "snippet": snip,
                    "detected_units": sorted({n["unit"] for n in nums if n["unit"]}),
                }
            )
        if CONTROL_KW_RE.search(text):
            controls_mentioned.append({"source_id": sid, "locator": loc, "snippet": snip})
        if RESOURCE_KW_RE.search(text):
            resources.append(
                {
                    "source_id": sid,
                    "locator": loc,
                    "snippet": snip,
                    "numbers": [f"{n['raw']} {n['unit']}".strip() for n in nums[:8]],
                }
            )
        if SAFETY_KW_RE.search(text):
            safety.append({"source_id": sid, "locator": loc, "snippet": snip})
        if BASELINE_KW_RE.search(text) and nums:
            baselines.append(
                {
                    "source_id": sid,
                    "locator": loc,
                    "snippet": snip,
                    "metrics": [{"raw": n["raw"], "value": n["value"], "unit": n["unit"]} for n in nums[:8]],
                }
            )

        # Text-based ranges and discrete lists
        for rm in RANGE_RE.finditer(text):
            lo = parse_number_str(rm.group("lo"))
            hi = parse_number_str(rm.group("hi"))
            if lo is not None and hi is not None and lo <= hi:
                unit = (rm.group("unit") or "").strip()
                ctx_start = max(0, rm.start() - 40)
                ctx_end = min(len(text), rm.end() + 30)
                text_domains.append(
                    {
                        "type": "range",
                        "min": lo,
                        "max": hi,
                        "unit": unit,
                        "source_id": sid,
                        "locator": loc,
                        "context": clean_snippet(text[ctx_start:ctx_end], 110),
                    }
                )

        # Skip regex discrete-list extraction on JSON/YAML chunks (already extracted structurally)
        is_struct_chunk = Path(ch.get("rel_path", "")).suffix.lower() in (JSON_EXTS | YAML_EXTS)
        meta_skip = {
            "output_contract", "required_fields", "required", "notes", "sources", "tags",
            "warnings", "steps", "depends_on", "authors", "keywords", "references", "fields",
        }
        if not is_struct_chunk:
            for dm in DISCRETE_LIST_RE.finditer(text):
                label_clean = clean_snippet(dm.group("label"), 50)
                if label_clean.lower().split(".")[-1] in meta_skip:
                    continue
                items_raw = [x.strip().strip("'\"") for x in dm.group("items").split(",") if x.strip()]
                if 2 <= len(items_raw) <= 20:
                    parsed_items: List[Any] = []
                    num_count = 0
                    for it in items_raw:
                        num_v = parse_number_str(it)
                        if num_v is not None:
                            num_count += 1
                            parsed_items.append(num_v)
                        else:
                            parsed_items.append(it)
                    unit_s = (dm.group("unit") or "").strip()
                    looks_like_param = (
                        num_count > 0
                        or bool(unit_s)
                        or bool(re.search(r"(?:level|factor|param|dose|conc|temp|ph|solvent|catalyst|mode|水平|取值|因子)", label_clean, re.I))
                    )
                    if looks_like_param:
                        text_domains.append(
                            {
                                "type": "discrete",
                                "name": label_clean,
                                "levels": parsed_items,
                                "unit": unit_s,
                                "source_id": sid,
                                "locator": loc,
                            }
                        )

    all_domains = list(structured_contracts["parameter_domains"]) + text_domains[:60]

    extracted = {
        "objectives_and_hypotheses": objectives[:40],
        "variables": variables[:50],
        "controls_mentioned": controls_mentioned[:40],
        "parameter_domains": all_domains,
        "resource_price_booking_contracts": {
            "budget_ceilings": structured_contracts["budget_ceilings"],
            "time_ceilings": structured_contracts["time_ceilings"],
            "price_and_booking_items": structured_contracts["price_and_booking_items"],
            "text_mentions": resources[:50],
        },
        "safety_ethics_constraints": safety[:40],
        "baseline_metrics": baselines[:50],
    }
    return extracted, numeric_ledger


def detect_plan_version_requirement(case_data: Dict[str, Any], task_text: str) -> Dict[str, Any]:
    """Detect whether the task/case expects multiple versioned candidate plans (e.g., 3 versions)."""
    combined = json.dumps(case_data, ensure_ascii=False) + "\n" + task_text
    multi_match = re.search(
        r"(\d+)\s*(?:versioned\s+)?(?:candidate\s+)?plans?|(\d+)\s*个(?:候选|版本).*?方案|generate_and_revise_plan",
        combined,
        re.IGNORECASE,
    )
    requested_versions = 1
    mode = "single_or_unspecified"
    if multi_match:
        mode = "multi_version_generate_and_revise"
        for g in multi_match.groups():
            if g and g.isdigit():
                requested_versions = max(requested_versions, int(g))
        if requested_versions == 1 and "generate_and_revise_plan" in combined.lower():
            requested_versions = 3
    return {
        "mode": mode,
        "requested_candidate_versions": requested_versions,
        "evidence": multi_match.group(0) if multi_match else None,
    }


def detect_missing_inputs(extracted: Dict[str, Any]) -> List[Dict[str, str]]:
    """Explicitly flag critical missing inputs so downstream planning never invents them."""
    missing: List[Dict[str, str]] = []
    contracts = extracted["resource_price_booking_contracts"]
    if not contracts["budget_ceilings"] and not contracts["price_and_booking_items"] and not contracts["text_mentions"]:
        missing.append(
            {
                "category": "budget_and_pricing",
                "tag": "[MISSING_IN_SOURCE]",
                "guidance": "No budget ceiling or prospective pricing found in /input/; do not invent vendor quotes—report relative cost drivers and mark budget confirmation required.",
            }
        )
    if not contracts["time_ceilings"]:
        missing.append(
            {
                "category": "time_window_or_booking_limit",
                "tag": "[MISSING_IN_SOURCE]",
                "guidance": "No structured time ceiling extracted; check text_mentions or mark step-duration totals as planning estimates requiring lab scheduling confirmation.",
            }
        )
    if not extracted["parameter_domains"]:
        missing.append(
            {
                "category": "parameter_domains",
                "tag": "[MISSING_IN_SOURCE]",
                "guidance": "No explicit finite parameter domains or hardware ranges parsed; verify source text or tag chosen ranges as [ASSUMED_FOR_PLANNING].",
            }
        )
    if not extracted["baseline_metrics"]:
        missing.append(
            {
                "category": "baseline_or_pilot_variance",
                "tag": "[MISSING_IN_SOURCE]",
                "guidance": "No baseline mean/SD/pilot data found in /input/; all power-calculation effect sizes and SDs must be explicitly tagged [ASSUMED_FOR_PLANNING] with sensitivity table.",
            }
        )
    if not extracted["safety_ethics_constraints"]:
        missing.append(
            {
                "category": "safety_and_ethics",
                "tag": "[MISSING_IN_SOURCE]",
                "guidance": "No explicit safety/IRB/IACUC/EHS clauses found in /input/; include mandatory [REQUIRES_EXPERT_CONFIRMATION] safety/ethics sign-off gates without claiming approval.",
            }
        )
    return missing


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------

def run_intake(
    input_dir: Path,
    work_dir: Path,
    case_json_path: Optional[Path] = None,
    task_md_path: Optional[Path] = None,
    out_index_path: Optional[Path] = None,
    out_brief_path: Optional[Path] = None,
    stdlib_only: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    case_path = case_json_path or (input_dir / "case.json")
    task_path = task_md_path or (input_dir / "task.md")
    idx_out = out_index_path or (work_dir / "constraint_index.json")
    brief_out = out_brief_path or (work_dir / "case_brief.json")

    warnings: List[str] = []
    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        try:
            loaded = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(loaded, dict):
                case_data = loaded
            else:
                warnings.append(f"[CASE_JSON_NON_OBJECT] {case_path} is not a JSON object.")
        except Exception as exc:
            warnings.append(f"[CASE_JSON_PARSE_ERROR] {case_path}: {exc}")
    else:
        warnings.append(f"[MISSING_CASE_JSON] {case_path} not found.")

    task_text = ""
    if task_path.is_file():
        task_text = task_path.read_text(encoding="utf-8", errors="replace")
    else:
        warnings.append(f"[MISSING_TASK_MD] {task_path} not found.")

    case_id = str(
        case_data.get("case_id")
        or case_data.get("id")
        or case_data.get("caseId")
        or "[MISSING_IN_SOURCE:case_id]"
    )
    output_contract = extract_output_contract(case_data)
    plan_version_req = detect_plan_version_requirement(case_data, task_text)

    # Discover all files under input_dir (plus explicit case_path/task_path if outside input_dir)
    discovered: List[Path] = []
    if input_dir.is_dir():
        for root, dirs, files in os.walk(input_dir):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
            for fn in sorted(files):
                if fn.startswith("."):
                    continue
                discovered.append(Path(root) / fn)
    for extra in (case_path, task_path):
        if extra.is_file() and extra.resolve() not in {p.resolve() for p in discovered}:
            discovered.insert(0, extra)

    sources_manifest: List[Dict[str, Any]] = []
    all_chunks: List[Dict[str, Any]] = []
    structured_contracts: Dict[str, Any] = {
        "budget_ceilings": [],
        "time_ceilings": [],
        "price_and_booking_items": [],
        "parameter_domains": [],
    }
    csv_tables_summary: List[Dict[str, Any]] = []

    for idx, fpath in enumerate(discovered, start=1):
        source_id = f"SRC-{idx:02d}"
        try:
            rel_path = fpath.resolve().relative_to(input_dir.resolve()).as_posix()
        except Exception:
            rel_path = fpath.name
        ext = fpath.suffix.lower()
        file_chunks: List[Dict[str, Any]] = []
        file_warnings: List[str] = []
        backend = "unknown"
        status = "parsed"

        if ext in JSON_EXTS:
            try:
                obj = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
                file_chunks, _ = flatten_structured_data(obj, source_id, rel_path)
                extract_structured_contracts_from_obj(obj, source_id, rel_path, structured_contracts)
                backend = "stdlib_json"
            except Exception as exc:
                status = "unreadable"
                backend = "stdlib_json_failed"
                file_warnings.append(f"[JSON_PARSE_ERROR] {rel_path}: {exc}")
        elif ext in YAML_EXTS:
            try:
                obj, backend = load_yaml_file(fpath, stdlib_only=stdlib_only)
                file_chunks, _ = flatten_structured_data(obj, source_id, rel_path)
                extract_structured_contracts_from_obj(obj, source_id, rel_path, structured_contracts)
            except Exception as exc:
                status = "unreadable"
                backend = "yaml_failed"
                file_warnings.append(f"[YAML_PARSE_ERROR] {rel_path}: {exc}")
        elif ext in CSV_EXTS:
            try:
                file_chunks, rows_out, backend, status, file_warnings = parse_csv_file(fpath, source_id, rel_path)
                csv_tables_summary.append(
                    {"source_id": source_id, "rel_path": rel_path, "row_count": len(rows_out)}
                )
                for row_rec in rows_out:
                    extract_structured_contracts_from_obj(
                        row_rec["row"], source_id, row_rec["locator"], structured_contracts
                    )
            except Exception as exc:
                status = "unreadable"
                backend = "stdlib_csv_failed"
                file_warnings.append(f"[CSV_PARSE_ERROR] {rel_path}: {exc}")
        elif ext in TEXT_EXTS:
            file_chunks, backend, status, file_warnings = parse_text_file(fpath, source_id, rel_path)
        elif ext in PDF_EXTS:
            file_chunks, backend, status, file_warnings = parse_pdf_file(
                fpath, source_id, rel_path, stdlib_only=stdlib_only
            )
        elif ext in OFFICE_EXTS:
            file_chunks, backend, status, file_warnings = parse_office_file(fpath, source_id, rel_path)
        else:
            status = "unsupported_format"
            backend = "none"
            file_warnings.append(
                f"[UNSUPPORTED_FILE] {rel_path}: format '{ext or 'none'}' not text-indexed; inspect with dedicated tool if needed."
            )

        warnings.extend(file_warnings)
        char_count = sum(len(c.get("text", "")) for c in file_chunks)
        sources_manifest.append(
            {
                "source_id": source_id,
                "rel_path": rel_path,
                "format": ext.lstrip(".") or "unknown",
                "bytes": fpath.stat().st_size,
                "sha256_prefix": sha256_prefix(fpath),
                "backend_used": backend,
                "status": status,
                "chunk_count": len(file_chunks),
                "char_count": char_count,
            }
        )
        all_chunks.extend(file_chunks)

    extracted_constraints, numeric_ledger = extract_constraints_from_chunks(
        all_chunks, structured_contracts
    )
    missing_inputs = detect_missing_inputs(extracted_constraints)

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    constraint_index = {
        "schema_version": "1.0.0",
        "generated_at_utc": timestamp,
        "case_id": case_id,
        "output_contract": output_contract,
        "plan_version_requirement": plan_version_req,
        "sources": sources_manifest,
        "warnings": warnings,
        "missing_critical_inputs": missing_inputs,
        "extracted_constraints": extracted_constraints,
        "numeric_ledger": numeric_ledger,
        "evidence_chunks": all_chunks,
    }

    case_brief = {
        "schema_version": "1.0.0",
        "generated_at_utc": timestamp,
        "case_id": case_id,
        "required_output_keys": output_contract["required_top_level_keys"],
        "plan_version_requirement": plan_version_req,
        "source_count": len(sources_manifest),
        "sources_summary": [
            {
                "source_id": s["source_id"],
                "rel_path": s["rel_path"],
                "status": s["status"],
                "backend": s["backend_used"],
                "chunks": s["chunk_count"],
            }
            for s in sources_manifest
        ],
        "budget_ceilings": extracted_constraints["resource_price_booking_contracts"]["budget_ceilings"],
        "time_ceilings": extracted_constraints["resource_price_booking_contracts"]["time_ceilings"],
        "price_and_booking_item_count": len(
            extracted_constraints["resource_price_booking_contracts"]["price_and_booking_items"]
        ),
        "parameter_domain_count": len(extracted_constraints["parameter_domains"]),
        "safety_constraint_count": len(extracted_constraints["safety_ethics_constraints"]),
        "baseline_metric_count": len(extracted_constraints["baseline_metrics"]),
        "missing_critical_inputs": missing_inputs,
        "warnings": warnings,
        "top_objectives": extracted_constraints["objectives_and_hypotheses"][:8],
    }

    idx_out.parent.mkdir(parents=True, exist_ok=True)
    brief_out.parent.mkdir(parents=True, exist_ok=True)
    idx_out.write_text(json.dumps(constraint_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    brief_out.write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return constraint_index, case_brief


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Extract source-grounded research objectives, variables, parameter domains, resource/price/booking contracts, and safety constraints."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for constraint_index.json and case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json.")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md.")
    ap.add_argument("--out-index", default=None, help="Optional explicit output path for constraint_index.json.")
    ap.add_argument("--out-brief", default=None, help="Optional explicit output path for case_brief.json.")
    ap.add_argument("--stdlib-only", action="store_true", help="Disable optional third-party libraries (pymupdf/pdfplumber/pypdf/pyyaml) for testing fallback mode.")
    args = ap.parse_args(argv)

    idx, brief = run_intake(
        input_dir=Path(args.input_dir),
        work_dir=Path(args.work_dir),
        case_json_path=Path(args.case_json) if args.case_json else None,
        task_md_path=Path(args.task_md) if args.task_md else None,
        out_index_path=Path(args.out_index) if args.out_index else None,
        out_brief_path=Path(args.out_brief) if args.out_brief else None,
        stdlib_only=args.stdlib_only,
    )

    print(
        f"[INTAKE_OK] case_id={brief['case_id']} | sources={brief['source_count']} | "
        f"chunks={len(idx['evidence_chunks'])} | nums={len(idx['numeric_ledger'])} | "
        f"domains={brief['parameter_domain_count']} | contracts={brief['price_and_booking_item_count']} | "
        f"missing={len(brief['missing_critical_inputs'])} | warnings={len(brief['warnings'])}"
    )
    for w in brief["warnings"][:10]:
        print(f"  WARN: {w}")
    for m in brief["missing_critical_inputs"]:
        print(f"  MISSING: {m['category']} {m['tag']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
