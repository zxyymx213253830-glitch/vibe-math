#!/usr/bin/env python3
"""Script 1: Deterministic multi-format compliance intake, indexing & evidence extraction.

Reads /input/case.json, /input/task.md, and all manuscript/supplementary/data/bib/guide
files under --input-dir with graceful multi-backend fallbacks (stdlib baseline + optional
pymupdf/pdfplumber/pypdf/pdftotext/tesseract). Emits:
  - compliance_index.json (complete locator-bound evidence index)
  - case_brief.json (concise routing summary for Script 2 & Agent Stage 3)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUBRIC_PATH = SCRIPT_DIR.parent / "resources" / "ethics_compliance_rubric.json"

TEXT_EXTS = {".md", ".txt", ".tex", ".rst", ".html", ".htm", ".log"}
TABULAR_EXTS = {".csv", ".tsv"}
XML_EXTS = {".xml", ".nxml"}
JSON_EXTS = {".json", ".jsonl"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".svg", ".eps"}

SECTION_HEADER_RE = re.compile(
    r"^(?:#{1,6}\s+|\\(?:sub)*section\*?\{|(?:\d+(?:\.\d+)*\.?\s+)|(?:[一二三四五六七八九十]+[、.．]\s*))?"
    r"(abstract|introduction|background|related\s+work|methods?|materials?\s+and\s+methods?|"
    r"methodology|experimental\s+(?:setup|design|section)|study\s+design|participants?|"
    r"results?|discussion|conclusion|limitations?|ethics?(?:\s+(?:statement|approval|and\s+consent))?|"
    r"ethical\s+(?:approval|considerations?|statement)|institutional\s+review\s+board|"
    r"informed\s+consent|animal\s+(?:ethics|welfare)|biosafety|"
    r"conflict(?:s)?\s+of\s+interest|competing\s+interests?|declaration(?:s)?\s+of\s+(?:competing\s+)?interests?|"
    r"funding|financial\s+support|acknowledg(?:e)?ments?|"
    r"data\s+(?:and\s+code\s+)?availability|code\s+availability|availability\s+of\s+data|"
    r"author\s+contributions?|contributions?|ai\s+(?:usage|disclosure|statement)|"
    r"references?|bibliography|appendix|supplementary(?:\s+materials?)?|"
    r"摘要|引言|方法|材料与方法|实验设计|结果|讨论|结论|伦理声明|伦理审查|利益冲突|利益冲突声明|"
    r"基金资助|资助项目|致谢|数据可用性|代码可用性|数据与代码可用性|作者贡献|参考文献|附录)"
    r"\s*[\}:：.]?\s*$",
    re.IGNORECASE,
)

REFERENCE_SECTION_NAMES = {
    "reference",
    "references",
    "bibliography",
    "参考文献",
}

GUIDE_FILENAME_RE = re.compile(
    r"(guide|guideline|instruction|author[_-]?info|checklist|submission[_-]?rule|journal[_-]?rule|规范|指南|投稿要求)",
    re.IGNORECASE,
)

SENSITIVE_COL_RE = re.compile(
    r"(?:^|[_\-\s])(patient[_\-\s]?name|full[_\-\s]?name|first[_\-\s]?name|last[_\-\s]?name|"
    r"name|mrn|medical[_\-\s]?record|patient[_\-\s]?id|hospital[_\-\s]?id|subject[_\-\s]?name|"
    r"ssn|social[_\-\s]?security|national[_\-\s]?id|id[_\-\s]?card|passport|"
    r"email|e-?mail|phone|mobile|tel|telephone|cell|"
    r"dob|date[_\-\s]?of[_\-\s]?birth|birth[_\-\s]?date|birthday|"
    r"address|home[_\-\s]?address|street|zip[_\-\s]?code|postal|ip[_\-\s]?address|"
    r"姓名|患者姓名|身份证|身份证号|手机号|电话|联系电话|邮箱|住址|家庭住址|住院号|病历号|出生日期)(?:$|[_\-\s])",
    re.IGNORECASE,
)

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-])?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
    r"|(?<!\d)(?:\+?86[\s-]?)?1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}(?!\d)"
)
SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
CN_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
DOB_RE = re.compile(
    r"\b(?:19\d{2}|20[0-2]\d)[-/](?:0?[1-9]|1[0-2])[-/](?:0?[1-9]|[12]\d|3[01])\b"
    r"|\b(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/(?:19\d{2}|20[0-2]\d)\b"
)
IPV4_RE = re.compile(
    r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b"
)
URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\},;]+", re.IGNORECASE)
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
APPROVAL_ID_RE = re.compile(
    r"\b(?:IRB|IEC|ERB|REC|IACUC|IBC|ETH|PRO|KY|NCT|ChiCTR|ISRCTN|ACTRN|UMIN|DRKS)"
    r"[-_/: #]?[A-Za-z0-9]{2,6}(?:[-_/][A-Za-z0-9]{1,8}){0,4}\b"
)
GRANT_ID_RE = re.compile(
    r"\b(?:NSFC|NIH|NSF|ERC|ERC-StG|ERC-CoG|R01|R21|U01|K99|P30|Grant\s*(?:No\.?|#)|Project\s*(?:No\.?|#))"
    r"\s*[:#]?\s*[A-Za-z0-9-]{4,24}\b",
    re.IGNORECASE,
)
CID_GARBLE_RE = re.compile(r"\(cid:\d+\)|[\ue000-\uf8ff]")


def load_rubric(rubric_path: Optional[Path]) -> Dict[str, Any]:
    path = rubric_path if rubric_path and rubric_path.is_file() else DEFAULT_RUBRIC_PATH
    if path.is_file():
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {
        "schema_version": "fallback",
        "study_domains": {},
        "disclosure_patterns": {},
        "placeholder_patterns": [],
        "commercial_sponsor_keywords": [],
    }


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def mask_pii_value(kind: str, val: str) -> str:
    s = val.strip()
    if kind == "email" and "@" in s:
        user, dom = s.split("@", 1)
        return f"{user[:2]}***@{dom}"
    if len(s) <= 4:
        return "***"
    return f"{s[:2]}***{s[-2:]}"


def detect_section_name(line: str) -> Optional[str]:
    cleaned = line.strip()
    if not cleaned or len(cleaned) > 100:
        return None
    m = SECTION_HEADER_RE.match(cleaned)
    if not m:
        return None
    name = m.group(1).strip().lower()
    name = re.sub(r"\s+", " ", name)
    return name


def extract_pdf_pages(file_path: Path, max_ocr_pages: int = 20) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Multi-backend PDF extractor: pymupdf -> fitz -> pdfplumber -> pypdf -> PyPDF2 -> pdftotext (+ optional OCR)."""
    warnings: List[str] = []
    pages: List[Dict[str, Any]] = []
    backend = "none"

    # 1. pymupdf / fitz
    fitz_mod = None
    try:
        import pymupdf as fitz_mod  # type: ignore
        backend = "pymupdf"
    except Exception:
        try:
            import fitz as fitz_mod  # type: ignore
            backend = "fitz"
        except Exception:
            fitz_mod = None

    if fitz_mod is not None:
        try:
            doc = fitz_mod.open(str(file_path))
            for idx in range(len(doc)):
                txt = doc[idx].get_text("text") or ""
                pages.append({"page": idx + 1, "text": txt, "parse_method": backend})
            doc.close()
        except Exception as exc:
            warnings.append(f"{backend} failed on {file_path.name}: {exc}")
            pages = []
            backend = "none"

    # 2. pdfplumber
    if not pages:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(file_path)) as pdf:
                for idx, page in enumerate(pdf.pages):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx + 1, "text": txt, "parse_method": "pdfplumber"})
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf / PyPDF2
    if not pages:
        pdf_reader_cls = None
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                pdf_reader_cls = getattr(mod, "PdfReader", None)
                if pdf_reader_cls is not None:
                    backend = mod_name
                    break
            except Exception:
                continue
        if pdf_reader_cls is not None:
            try:
                reader = pdf_reader_cls(str(file_path))
                for idx, page in enumerate(reader.pages):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx + 1, "text": txt, "parse_method": backend})
            except Exception as exc:
                warnings.append(f"{backend} failed on {file_path.name}: {exc}")
                pages = []
                backend = "none"

    # 4. pdftotext CLI
    if not pages:
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run(
                    [pdftotext, "-layout", str(file_path), "-"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=60,
                )
                if proc.returncode == 0 and proc.stdout:
                    raw_pages = proc.stdout.split("\f")
                    if raw_pages and not raw_pages[-1].strip():
                        raw_pages = raw_pages[:-1]
                    for idx, txt in enumerate(raw_pages):
                        pages.append({"page": idx + 1, "text": txt, "parse_method": "pdftotext"})
                    backend = "pdftotext"
            except Exception as exc:
                warnings.append(f"pdftotext failed on {file_path.name}: {exc}")

    if not pages:
        warnings.append(
            f"All PDF text backends failed or unavailable for {file_path.name}; marked [UNREADABLE_OR_SCANNED]."
        )
        return [], "failed", warnings

    # Optional OCR fallback for scanned / near-empty pages
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    ocr_used = 0
    for p in pages:
        non_ws = len(re.sub(r"\s+", "", p["text"]))
        if non_ws < 25:
            if pdftoppm and tesseract and ocr_used < max_ocr_pages:
                try:
                    with tempfile.TemporaryDirectory() as td:
                        prefix = os.path.join(td, "page")
                        pno = str(p["page"])
                        subprocess.run(
                            [pdftoppm, "-png", "-f", pno, "-l", pno, "-r", "200", str(file_path), prefix],
                            capture_output=True,
                            timeout=30,
                            check=True,
                        )
                        imgs = sorted(Path(td).glob("page*.png"))
                        if imgs:
                            ocr_proc = subprocess.run(
                                [tesseract, str(imgs[0]), "stdout"],
                                capture_output=True,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=30,
                            )
                            if ocr_proc.returncode == 0 and len(ocr_proc.stdout.strip()) >= 25:
                                p["text"] = ocr_proc.stdout
                                p["parse_method"] = "ocr_fallback"
                                ocr_used += 1
                                continue
                except Exception as exc:
                    warnings.append(f"OCR fallback failed on {file_path.name}:page_{p['page']}: {exc}")
            p["unreadable"] = True

    return pages, backend, warnings


def extract_docx_units(file_path: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    """Stdlib-only DOCX parser for paragraphs, headers, footers, footnotes, and tables."""
    warnings: List[str] = []
    text_units: List[Dict[str, Any]] = []
    table_records: List[Dict[str, Any]] = []
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    try:
        with zipfile.ZipFile(str(file_path), "r") as zf:
            xml_targets = ["word/document.xml"] + sorted(
                n for n in zf.namelist()
                if re.match(r"^word/(header|footer|footnote)\d*\.xml$", n)
            )
            para_idx = 0
            table_idx = 0
            for target in xml_targets:
                if target not in zf.namelist():
                    continue
                root = ET.fromstring(zf.read(target))
                part_tag = Path(target).stem
                for elem in root.iter():
                    if elem.tag == f"{w_ns}p":
                        texts = [t.text for t in elem.iter(f"{w_ns}t") if t.text]
                        joined = "".join(texts).strip()
                        if joined:
                            para_idx += 1
                            text_units.append({
                                "locator_suffix": f"{part_tag}:para_{para_idx}",
                                "line_start": para_idx,
                                "line_end": para_idx,
                                "text": joined,
                            })
                    elif elem.tag == f"{w_ns}tbl" and target == "word/document.xml":
                        table_idx += 1
                        rows_data: List[List[str]] = []
                        for tr in elem.findall(f".//{w_ns}tr"):
                            row_cells: List[str] = []
                            for tc in tr.findall(f"./{w_ns}tc"):
                                cell_txt = "".join(t.text for t in tc.iter(f"{w_ns}t") if t.text).strip()
                                row_cells.append(cell_txt)
                            if any(row_cells):
                                rows_data.append(row_cells)
                        if rows_data:
                            headers = rows_data[0]
                            table_records.append({
                                "table_id": f"table_{table_idx}",
                                "headers": headers,
                                "rows": rows_data[1:],
                            })
    except Exception as exc:
        warnings.append(f"DOCX parse failed on {file_path.name}: {exc}")
    return text_units, table_records, warnings


def extract_jats_xml(file_path: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Stdlib XML/JATS extractor preserving section structure."""
    warnings: List[str] = []
    units: List[Dict[str, Any]] = []
    try:
        tree = ET.parse(str(file_path))
        root = tree.getroot()
        idx = 0
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag in {"article-title", "title", "p", "caption", "mixed-citation", "element-citation", "fn", "license-p"}:
                txt = normalize_whitespace("".join(elem.itertext()))
                if txt:
                    idx += 1
                    units.append({
                        "locator_suffix": f"xml_{tag}_{idx}",
                        "line_start": idx,
                        "line_end": idx,
                        "text": txt,
                    })
    except Exception as exc:
        warnings.append(f"XML parse failed on {file_path.name}: {exc}")
    return units, warnings


def extract_bibtex(file_path: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    warnings: List[str] = []
    entries: List[Dict[str, Any]] = []
    try:
        raw = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return [], [f"BibTeX read failed on {file_path.name}: {exc}"]

    lines = raw.splitlines()
    cur_entry: Optional[Dict[str, Any]] = None
    cur_lines: List[str] = []
    entry_start_re = re.compile(r"^\s*@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,")
    field_re = re.compile(r"^\s*([A-Za-z_-]+)\s*=\s*(.+?)\s*,?\s*$")

    def finalize_entry(e: Dict[str, Any], buf: List[str], end_line: int) -> None:
        e["line_end"] = end_line
        e["raw"] = "\n".join(buf)[:600]
        fields = e["fields"]
        missing = [k for k in ("author", "title", "year") if k not in fields or not fields[k]]
        if e["entry_type"].lower() in {"article", "inproceedings"} and not any(
            k in fields for k in ("journal", "booktitle", "doi", "url")
        ):
            missing.append("venue_or_doi")
        e["missing_fields"] = missing
        entries.append(e)

    for lineno, line in enumerate(lines, start=1):
        m = entry_start_re.match(line)
        if m:
            if cur_entry is not None:
                finalize_entry(cur_entry, cur_lines, lineno - 1)
            cur_entry = {
                "file": file_path.name,
                "locator": f"{file_path.name}:line_{lineno}",
                "line_start": lineno,
                "entry_type": m.group(1),
                "key": m.group(2),
                "fields": {},
            }
            cur_lines = [line]
        elif cur_entry is not None:
            cur_lines.append(line)
            fm = field_re.match(line)
            if fm:
                fk = fm.group(1).lower()
                fv = fm.group(2).strip().strip("{}\"").rstrip(",").strip("{}\"")
                cur_entry["fields"][fk] = fv
            if line.strip() == "}":
                finalize_entry(cur_entry, cur_lines, lineno)
                cur_entry = None
                cur_lines = []
    if cur_entry is not None:
        finalize_entry(cur_entry, cur_lines, len(lines))
    return entries, warnings


def parse_tabular_file(file_path: Path, rel_path: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[str]]:
    """Parse CSV/TSV and scan every cell for PII + sensitive headers."""
    warnings: List[str] = []
    pii_hits: List[Dict[str, Any]] = []
    delimiter = "\t" if file_path.suffix.lower() == ".tsv" else ","
    try:
        raw_text = file_path.read_text(encoding="utf-8", errors="replace")
        rows = list(csv.reader(raw_text.splitlines(), delimiter=delimiter))
    except Exception as exc:
        return {
            "file": rel_path,
            "status": "unreadable",
            "headers": [],
            "row_count": 0,
            "sensitive_columns": [],
        }, [], [f"Tabular parse failed on {rel_path}: {exc}"]

    if not rows:
        return {
            "file": rel_path,
            "status": "empty",
            "headers": [],
            "row_count": 0,
            "sensitive_columns": [],
        }, [], [f"Empty tabular file: {rel_path}"]

    headers = [h.strip() for h in rows[0]]
    sensitive_cols = [h for h in headers if h and SENSITIVE_COL_RE.search(h)]
    data_rows = rows[1:]
    clinical_table_hint = any(
        re.search(r"patient|subject|mrn|clinical|diagnos|dob|birth|hospital|病历|患者|住院|姓名", h, re.IGNORECASE)
        for h in headers
    )

    for r_idx, row in enumerate(data_rows, start=2):
        for c_idx, cell in enumerate(row):
            val = cell.strip()
            if not val:
                continue
            col_name = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx + 1}"
            loc = f"{rel_path}:row_{r_idx}:col_{col_name}"
            col_lower = col_name.lower()

            for m in EMAIL_RE.finditer(val):
                pii_hits.append({
                    "pii_type": "email",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("email", m.group(0)),
                    "raw_snippet": val[:120],
                    "clinical_context": clinical_table_hint or bool(SENSITIVE_COL_RE.search(col_name)),
                })
            for m in PHONE_RE.finditer(val):
                pii_hits.append({
                    "pii_type": "phone",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("phone", m.group(0)),
                    "raw_snippet": val[:120],
                    "clinical_context": clinical_table_hint or bool(SENSITIVE_COL_RE.search(col_name)),
                })
            for m in SSN_RE.finditer(val):
                pii_hits.append({
                    "pii_type": "ssn",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("ssn", m.group(0)),
                    "raw_snippet": val[:120],
                    "clinical_context": True,
                })
            for m in CN_ID_RE.finditer(val):
                pii_hits.append({
                    "pii_type": "national_id",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("national_id", m.group(0)),
                    "raw_snippet": val[:120],
                    "clinical_context": True,
                })
            if re.search(r"dob|birth|出生", col_lower) and DOB_RE.search(val):
                pii_hits.append({
                    "pii_type": "exact_dob",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("dob", val),
                    "raw_snippet": val[:120],
                    "clinical_context": True,
                })
            if re.search(r"(patient[_\-\s]?name|full[_\-\s]?name|subject[_\-\s]?name|^name$|姓名|患者姓名)", col_lower):
                if not re.match(r"^(?:anon|subj|sub|p|pt|id)[_-]?\d+$", val, re.IGNORECASE) and len(val) >= 2:
                    pii_hits.append({
                        "pii_type": "direct_name",
                        "source_kind": "tabular_data",
                        "file": rel_path,
                        "locator": loc,
                        "column": col_name,
                        "masked_value": mask_pii_value("name", val),
                        "raw_snippet": val[:120],
                        "clinical_context": clinical_table_hint or True,
                    })
            if re.search(r"(mrn|medical[_\-\s]?record|病历号|住院号)", col_lower) and len(val) >= 4:
                pii_hits.append({
                    "pii_type": "mrn_identifier",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("mrn", val),
                    "raw_snippet": val[:120],
                    "clinical_context": True,
                })
            if re.search(r"(address|home[_\-\s]?address|street|住址)", col_lower) and len(val) >= 6:
                pii_hits.append({
                    "pii_type": "street_address",
                    "source_kind": "tabular_data",
                    "file": rel_path,
                    "locator": loc,
                    "column": col_name,
                    "masked_value": mask_pii_value("address", val),
                    "raw_snippet": val[:120],
                    "clinical_context": clinical_table_hint or True,
                })

    summary = {
        "file": rel_path,
        "status": "ok",
        "headers": headers,
        "row_count": len(data_rows),
        "sensitive_columns": sensitive_cols,
        "clinical_table_hint": clinical_table_hint,
        "sample_rows": data_rows[:3],
    }
    return summary, pii_hits, warnings


def scan_text_pii(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Scan manuscript/supplementary text segments for patient/subject PII while excluding author correspondence."""
    hits: List[Dict[str, Any]] = []
    author_ctx_re = re.compile(
        r"(correspond|corresponding\s+author|author\s+information|affiliation|department\s+of|"
        r"university|institute|school\s+of|faculty\s+of|e-?mail\s*[:：]|通讯作者|作者单位|联系邮箱|"
        r"for\s+inquiries|contact\s+the\s+authors|editorial\s+office)",
        re.IGNORECASE,
    )
    clinical_ctx_re = re.compile(
        r"(patient|subject|participant|case\s+\d|mrn|medical\s+record|dob|date\s+of\s+birth|"
        r"born\s+on|ward|clinic|hospital\s+id|ssn|social\s+security|患者|受试者|病历|出生日期|身份证)",
        re.IGNORECASE,
    )

    for seg in segments:
        if seg.get("role") not in {"manuscript", "supplementary_text"}:
            continue
        sec = (seg.get("section") or "").lower()
        if sec in REFERENCE_SECTION_NAMES:
            continue
        text = seg["text"]
        is_early_frontmatter = (seg.get("line_start", 999) <= 25 and seg.get("page", 1) == 1)
        is_author_ctx = bool(author_ctx_re.search(text)) or (
            is_early_frontmatter and not clinical_ctx_re.search(text)
        )
        has_clinical_ctx = bool(clinical_ctx_re.search(text))

        # SSN and Chinese National ID are always sensitive in research text
        for m in SSN_RE.finditer(text):
            hits.append({
                "pii_type": "ssn",
                "source_kind": "manuscript_text",
                "file": seg["file"],
                "locator": seg["locator"],
                "masked_value": mask_pii_value("ssn", m.group(0)),
                "raw_snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 40)],
                "clinical_context": True,
            })
        for m in CN_ID_RE.finditer(text):
            hits.append({
                "pii_type": "national_id",
                "source_kind": "manuscript_text",
                "file": seg["file"],
                "locator": seg["locator"],
                "masked_value": mask_pii_value("national_id", m.group(0)),
                "raw_snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 40)],
                "clinical_context": True,
            })

        # Emails/phones/DOBs in manuscript text: only flag when NOT author correspondence AND in clinical/subject context
        if has_clinical_ctx and not is_author_ctx:
            for m in EMAIL_RE.finditer(text):
                hits.append({
                    "pii_type": "email",
                    "source_kind": "manuscript_text",
                    "file": seg["file"],
                    "locator": seg["locator"],
                    "masked_value": mask_pii_value("email", m.group(0)),
                    "raw_snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 40)],
                    "clinical_context": True,
                })
            for m in PHONE_RE.finditer(text):
                hits.append({
                    "pii_type": "phone",
                    "source_kind": "manuscript_text",
                    "file": seg["file"],
                    "locator": seg["locator"],
                    "masked_value": mask_pii_value("phone", m.group(0)),
                    "raw_snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 40)],
                    "clinical_context": True,
                })
            if re.search(r"\b(dob|date\s+of\s+birth|born\s+on|出生日期)\b", text, re.IGNORECASE):
                for m in DOB_RE.finditer(text):
                    hits.append({
                        "pii_type": "exact_dob",
                        "source_kind": "manuscript_text",
                        "file": seg["file"],
                        "locator": seg["locator"],
                        "masked_value": mask_pii_value("dob", m.group(0)),
                        "raw_snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 40)],
                        "clinical_context": True,
                    })
            mrn_m = re.search(r"\b(?:MRN|Medical\s+Record\s*(?:No\.?|Number|#)|病历号)\s*[:#]?\s*[A-Za-z0-9-]{4,20}\b", text, re.IGNORECASE)
            if mrn_m:
                hits.append({
                    "pii_type": "mrn_identifier",
                    "source_kind": "manuscript_text",
                    "file": seg["file"],
                    "locator": seg["locator"],
                    "masked_value": mask_pii_value("mrn", mrn_m.group(0)),
                    "raw_snippet": text[max(0, mrn_m.start() - 35):min(len(text), mrn_m.end() + 35)],
                    "clinical_context": True,
                })
    return hits


def classify_study_domains(
    segments: List[Dict[str, Any]],
    tabular_summaries: List[Dict[str, Any]],
    rubric: Dict[str, Any],
) -> Dict[str, Any]:
    """Applicability-gated study-type classifier. Ignores bibliography to avoid citation false triggers."""
    domains_cfg = rubric.get("study_domains", {})
    body_segments = [
        s for s in segments
        if s.get("role") in {"manuscript", "supplementary_text"}
        and (s.get("section") or "").lower() not in REFERENCE_SECTION_NAMES
    ]

    results: Dict[str, Any] = {}
    for domain_key, cfg in domains_cfg.items():
        strong_hits: List[Dict[str, str]] = []
        weak_hits: List[Dict[str, str]] = []
        excl_patterns = [
            re.compile(p, re.IGNORECASE)
            for p in (cfg.get("exclusion_contexts", []) + cfg.get("false_positive_exclusions", []))
        ]
        strong_patterns = [re.compile(p, re.IGNORECASE) for p in cfg.get("strong_triggers", [])]
        weak_patterns = [re.compile(p, re.IGNORECASE) for p in cfg.get("weak_triggers", [])]
        pos_patterns = [re.compile(p, re.IGNORECASE) for p in cfg.get("positive_indicators", [])]

        for seg in body_segments:
            txt = seg["text"]
            # Remove explicitly excluded false-positive spans before checking triggers
            scrubbed = txt
            for ep in excl_patterns:
                scrubbed = ep.sub(" ", scrubbed)

            for sp in strong_patterns + pos_patterns:
                m = sp.search(scrubbed)
                if m:
                    strong_hits.append({
                        "locator": seg["locator"],
                        "match": m.group(0)[:100],
                        "excerpt": txt[max(0, m.start() - 40):min(len(txt), m.end() + 60)].strip(),
                    })
                    break

            for wp in weak_patterns:
                m = wp.search(scrubbed)
                if m:
                    weak_hits.append({
                        "locator": seg["locator"],
                        "match": m.group(0)[:60],
                    })
                    break

        # Tabular clinical triggers also strongly activate human_subjects
        if domain_key == "human_subjects":
            for tbl in tabular_summaries:
                if tbl.get("clinical_table_hint"):
                    strong_hits.append({
                        "locator": f"{tbl['file']}:header",
                        "match": ", ".join(tbl.get("sensitive_columns", [])[:5]) or "clinical_table",
                        "excerpt": f"Tabular headers: {', '.join(tbl.get('headers', [])[:8])}",
                    })

        if domain_key == "empirical_data_code" and tabular_summaries:
            for tbl in tabular_summaries:
                strong_hits.append({
                    "locator": f"{tbl['file']}:header",
                    "match": f"tabular_dataset ({tbl.get('row_count', 0)} rows)",
                    "excerpt": f"Dataset file {tbl['file']} with {tbl.get('row_count', 0)} rows",
                })

        triggered = bool(strong_hits) or (domain_key == "human_subjects" and len(weak_hits) >= 4)
        results[domain_key] = {
            "triggered": triggered,
            "strong_hit_count": len(strong_hits),
            "weak_hit_count": len(weak_hits),
            "evidence": strong_hits[:6],
        }

    # Refine pure_theory_or_simulation: only True if ZERO biological/human/animal/clinical/biosafety triggers
    bio_or_human = any(
        results.get(k, {}).get("triggered", False)
        for k in ("human_subjects", "clinical_trial", "animal_research", "biosafety_dual_use")
    )
    if bio_or_human:
        if "pure_theory_or_simulation" in results:
            results["pure_theory_or_simulation"]["triggered"] = False
    else:
        theory_hits = results.get("pure_theory_or_simulation", {}).get("strong_hit_count", 0)
        emp_triggered = results.get("empirical_data_code", {}).get("triggered", False)
        if "pure_theory_or_simulation" in results:
            results["pure_theory_or_simulation"]["triggered"] = bool(theory_hits >= 1 or not emp_triggered)

    # clinical_trial implies human_subjects
    if results.get("clinical_trial", {}).get("triggered", False):
        results["human_subjects"]["triggered"] = True

    active_domains = [k for k, v in results.items() if v.get("triggered")]
    return {
        "domains": results,
        "active_domains": active_domains,
        "is_pure_theory_or_simulation": bool(
            results.get("pure_theory_or_simulation", {}).get("triggered", False) and not bio_or_human
        ),
        "requires_human_ethics": bool(results.get("human_subjects", {}).get("triggered", False)),
        "requires_clinical_trial_reg": bool(results.get("clinical_trial", {}).get("triggered", False)),
        "requires_animal_ethics": bool(results.get("animal_research", {}).get("triggered", False)),
        "requires_biosafety": bool(results.get("biosafety_dual_use", {}).get("triggered", False)),
    }


def extract_disclosures(segments: List[Dict[str, Any]], rubric: Dict[str, Any]) -> Dict[str, Any]:
    """Extract mandatory disclosure statements, approval codes, COI polarity, funding sponsors, and reporting checklists."""
    patterns_cfg = rubric.get("disclosure_patterns", {})
    commercial_res = [re.compile(p, re.IGNORECASE) for p in rubric.get("commercial_sponsor_keywords", [])]
    disclosures: Dict[str, List[Dict[str, Any]]] = {k: [] for k in patterns_cfg}
    coi_polarity = "not_reported"
    commercial_sponsors_in_funding_ack: List[Dict[str, str]] = []
    reporting_guidelines_mentioned: List[Dict[str, str]] = []
    verified_approval_ids: List[Dict[str, str]] = []
    verified_grant_ids: List[Dict[str, str]] = []

    no_coi_re = re.compile(
        r"\b(no\s+(?:competing|conflicting|financial\s+or\s+non-?financial)\s+(?:interests?|conflicts?)|"
        r"declare(?:s)?\s+no\s+(?:competing\s+interests?|conflicts?\s+of\s+interest)|"
        r"nothing\s+to\s+disclose|no\s+conflicts?\s+of\s+interest\s+to\s+declare)\b|"
        r"无(?:任何)?(?:潜在)?利益冲突|不存在(?:任何)?(?:潜在的?)?利益冲突|声明无竞争性利益",
        re.IGNORECASE,
    )
    has_coi_re = re.compile(
        r"\b(received\s+(?:honoraria|consulting\s+fees|speaker\s+fees|research\s+grants?\s+from)|"
        r"is\s+an?\s+(?:employee|shareholder|consultant|advisor)\s+(?:of|at)|"
        r"holds?\s+(?:patents?|stock|equity)\s+in|declares?\s+the\s+following\s+(?:competing|conflicts?))\b|"
        r"存在以下利益冲突|担任.{0,15}顾问|持有.{0,15}股份",
        re.IGNORECASE,
    )
    guideline_re = re.compile(
        r"\b(CONSORT|PRISMA(?:\s*2020)?|STROBE|ARRIVE(?:\s*2\.0)?|TRIPOD(?:\+AI)?|CARE|SPIRIT|STARD)\b"
    )

    body_segments = [
        s for s in segments
        if s.get("role") in {"manuscript", "supplementary_text"}
        and (s.get("section") or "").lower() not in REFERENCE_SECTION_NAMES
    ]

    for seg in body_segments:
        txt = seg["text"]
        sec = (seg.get("section") or "").lower()

        for disc_key, regex_list in patterns_cfg.items():
            for pat in regex_list:
                m = re.search(pat, txt, re.IGNORECASE)
                if m:
                    disclosures[disc_key].append({
                        "locator": seg["locator"],
                        "section": seg.get("section", ""),
                        "matched": m.group(0)[:120],
                        "excerpt": txt[:320],
                    })
                    break

        # COI polarity classification
        if (
            "conflict" in sec
            or "competing" in sec
            or re.search(r"conflict|competing\s+interest|利益冲突", txt, re.IGNORECASE)
        ):
            if has_coi_re.search(txt):
                coi_polarity = "declares_specific_conflict"
            elif no_coi_re.search(txt) and coi_polarity != "declares_specific_conflict":
                coi_polarity = "declares_no_conflict"

        # Commercial sponsor detection inside funding/acknowledgment/methods/sponsor context
        is_funding_or_ack = (
            any(k in sec for k in ("funding", "acknowledg", "financial", "sponsor", "致谢", "基金", "资助"))
            or bool(re.search(r"\b(funded\s+by|sponsored\s+by|supported\s+by|grant\s+from|financial\s+support\s+from|gratitude\s+to)\b|资助|赞助|经费支持", txt, re.IGNORECASE))
        )
        if is_funding_or_ack:
            for cre in commercial_res:
                cm = cre.search(txt)
                if cm:
                    commercial_sponsors_in_funding_ack.append({
                        "locator": seg["locator"],
                        "section": seg.get("section", ""),
                        "sponsor_token": cm.group(0),
                        "excerpt": txt[:280],
                    })
                    break

        # Reporting guidelines mentioned
        for gm in guideline_re.finditer(txt):
            reporting_guidelines_mentioned.append({
                "guideline": gm.group(1),
                "locator": seg["locator"],
                "excerpt": txt[max(0, gm.start() - 40):min(len(txt), gm.end() + 80)].strip(),
            })

        # Extract real approval / trial / grant IDs for Grounding Verifier
        for am in APPROVAL_ID_RE.finditer(txt):
            tok = am.group(0).strip()
            if any(ch.isdigit() for ch in tok):
                verified_approval_ids.append({"id": tok, "locator": seg["locator"]})
        for grm in GRANT_ID_RE.finditer(txt):
            verified_grant_ids.append({"id": grm.group(0).strip(), "locator": seg["locator"]})

    return {
        "blocks": disclosures,
        "coi_polarity": coi_polarity,
        "commercial_sponsors_in_funding_ack": commercial_sponsors_in_funding_ack,
        "reporting_guidelines_mentioned": reporting_guidelines_mentioned,
        "verified_approval_ids": verified_approval_ids,
        "verified_grant_ids": verified_grant_ids,
    }


def extract_citations_and_references(
    segments: List[Dict[str, Any]],
    bib_entries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Analyze in-text citations vs reference list entries, mixed citation styles, and incomplete metadata."""
    body_segs = [
        s for s in segments
        if s.get("role") == "manuscript" and (s.get("section") or "").lower() not in REFERENCE_SECTION_NAMES
    ]
    ref_segs = [
        s for s in segments
        if s.get("role") == "manuscript" and (s.get("section") or "").lower() in REFERENCE_SECTION_NAMES
    ]

    numeric_cites: Dict[int, List[str]] = defaultdict(list)
    latex_cite_keys: Dict[str, List[str]] = defaultdict(list)
    author_year_cites: List[Dict[str, str]] = []

    num_bracket_re = re.compile(r"\[(\d+(?:\s*[-–—,]\s*\d+)*)\]")
    latex_cite_re = re.compile(r"\\cite[a-zA-Z*]*\{([^}]+)\}")
    author_year_re = re.compile(
        r"\(([A-Z][A-Za-z'-]+(?:\s+(?:et\s+al\.|&|and)\s*[A-Z]?[A-Za-z'-]*)?,\s*(?:19|20)\d{2}[a-z]?"
        r"(?:\s*;\s*[A-Z][A-Za-z'-]+(?:\s+(?:et\s+al\.|&|and)\s*[A-Z]?[A-Za-z'-]*)?,\s*(?:19|20)\d{2}[a-z]?)*)\)"
    )

    for seg in body_segs:
        txt = seg["text"]
        for m in num_bracket_re.finditer(txt):
            inner = m.group(1)
            # Exclude obvious year brackets like [2024] or [0, 1] math intervals
            parts = re.split(r"\s*,\s*", inner)
            nums: List[int] = []
            valid_cite = True
            for part in parts:
                rng = re.split(r"\s*[-–—]\s*", part)
                if len(rng) == 2 and rng[0].isdigit() and rng[1].isdigit():
                    a, b = int(rng[0]), int(rng[1])
                    if 1 <= a <= b <= 500 and (b - a) <= 30:
                        nums.extend(range(a, b + 1))
                    else:
                        valid_cite = False
                elif len(rng) == 1 and rng[0].isdigit():
                    v = int(rng[0])
                    if 1 <= v <= 500:
                        nums.append(v)
                    else:
                        valid_cite = False
                else:
                    valid_cite = False
            if valid_cite and nums:
                # Guard against mathematical closed interval [0, 1] or [1, 2] preceded by "in " / "∈ "
                prefix = txt[max(0, m.start() - 12):m.start()]
                if re.search(r"(?:∈|\\in|interval|range)\s*$", prefix, re.IGNORECASE):
                    continue
                for n in nums:
                    numeric_cites[n].append(seg["locator"])

        for m in latex_cite_re.finditer(txt):
            for key in m.group(1).split(","):
                k = key.strip()
                if k:
                    latex_cite_keys[k].append(seg["locator"])

        for m in author_year_re.finditer(txt):
            author_year_cites.append({
                "citation": m.group(1),
                "locator": seg["locator"],
            })

    # Parse Reference section entries
    parsed_refs: List[Dict[str, Any]] = []
    ref_num_re = re.compile(r"^(?:\[(\d+)\]|(\d+)\.)\s+(.+)$")
    bibitem_re = re.compile(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}\s*(.*)")
    for seg in ref_segs:
        txt = seg["text"].strip()
        if not txt or detect_section_name(txt) in REFERENCE_SECTION_NAMES:
            continue
        m_num = ref_num_re.match(txt)
        m_bib = bibitem_re.search(txt)
        entry_num: Optional[int] = None
        bib_key: Optional[str] = None
        body = txt
        if m_num:
            entry_num = int(m_num.group(1) or m_num.group(2))
            body = m_num.group(3)
        elif m_bib:
            bib_key = m_bib.group(1)
            body = m_bib.group(2)

        has_year = bool(re.search(r"\b(?:19|20)\d{2}[a-z]?\b", body))
        has_doi_or_url = bool(DOI_RE.search(body) or URL_RE.search(body))
        missing_meta: List[str] = []
        if not has_year:
            missing_meta.append("year")
        if len(body) < 28:
            missing_meta.append("incomplete_metadata")
        parsed_refs.append({
            "number": entry_num,
            "bib_key": bib_key,
            "locator": seg["locator"],
            "has_year": has_year,
            "has_doi_or_url": has_doi_or_url,
            "missing_metadata": missing_meta,
            "text": body[:300],
        })

    return {
        "numeric_in_text_citations": {str(k): v[:5] for k, v in sorted(numeric_cites.items())},
        "latex_in_text_keys": {k: v[:5] for k, v in sorted(latex_cite_keys.items())},
        "author_year_in_text_count": len(author_year_cites),
        "author_year_samples": author_year_cites[:10],
        "reference_entries": parsed_refs,
        "bib_entries": bib_entries,
        "has_numeric_style": bool(numeric_cites),
        "has_author_year_style": len(author_year_cites) > 0,
    }


def extract_assets_urls_placeholders(
    segments: List[Dict[str, Any]],
    rubric: Dict[str, Any],
) -> Dict[str, Any]:
    """Extract URLs, DOIs, third-party figure/table captions, and draft placeholders."""
    placeholder_res = [re.compile(p, re.IGNORECASE) for p in rubric.get("placeholder_patterns", [])]
    placeholder_url_re = re.compile(
        r"https?://(?:www\.)?(?:github\.com/(?:user|username|your-?name|author|anon|anonymous|xxx+|org|example)/"
        r"(?:repo|repository|project|xxx+|your-?repo)|example\.(?:com|org|edu))",
        re.IGNORECASE,
    )
    repo_url_re = re.compile(
        r"https?://(?:www\.)?(?:github\.com|gitlab\.com|zenodo\.org|osf\.io|figshare\.com|huggingface\.co|bitbucket\.org|datadryad\.org)/[^\s<>\"'\)\]]+",
        re.IGNORECASE,
    )
    caption_re = re.compile(
        r"^(?:Figure|Fig\.?|Table|Supplementary\s+(?:Figure|Fig\.?|Table)|图|表)\s*\d+[A-Za-z]?\s*[:.\-–—]|\\caption\{",
        re.IGNORECASE,
    )
    third_party_re = re.compile(
        r"\b(adapted|reproduced|reprinted|modified|redrawn|taken|borrowed|derived)\s+from\b|\bcourtesy\s+of\b|"
        r"改编自|转载自|修改自|引自|图片来源",
        re.IGNORECASE,
    )
    license_perm_re = re.compile(
        r"\b(CC[\s-]?BY(?:-[A-Z0-9.-]+)?|Creative\s+Commons|MIT\s+License|Apache\s+2\.0|GPL|BSD|public\s+domain|"
        r"with\s+permission|permission\s+(?:obtained|granted)|licensed\s+under|open\s+access)\b|"
        r"经许可|已获授权|知识共享|开源协议",
        re.IGNORECASE,
    )
    cite_in_caption_re = re.compile(
        r"\[\d+(?:[-–—,\s]*\d+)*\]|\([A-Z][A-Za-z'-]+(?:\s+et\s+al\.)?,?\s*(?:19|20)\d{2}\)|\\cite[a-zA-Z*]*\{[^}]+\}|https?://|10\.\d{4,9}/"
    )

    urls: List[Dict[str, Any]] = []
    dois: List[Dict[str, str]] = []
    placeholders: List[Dict[str, str]] = []
    third_party_assets: List[Dict[str, Any]] = []
    captions_count = {"figures": 0, "tables": 0}

    for seg in segments:
        if seg.get("role") not in {"manuscript", "supplementary_text"}:
            continue
        txt = seg["text"]
        sec = (seg.get("section") or "").lower()

        for um in URL_RE.finditer(txt):
            u = um.group(0).rstrip(".,;:")
            is_ph = bool(placeholder_url_re.search(u))
            is_repo = bool(repo_url_re.search(u))
            urls.append({
                "url": u,
                "locator": seg["locator"],
                "section": seg.get("section", ""),
                "is_placeholder": is_ph,
                "is_repository": is_repo,
            })

        for dm in DOI_RE.finditer(txt):
            dois.append({"doi": dm.group(0).rstrip(".,;:"), "locator": seg["locator"]})

        if sec not in REFERENCE_SECTION_NAMES:
            for pre in placeholder_res:
                pm = pre.search(txt)
                if pm:
                    placeholders.append({
                        "token": pm.group(0),
                        "locator": seg["locator"],
                        "excerpt": txt[max(0, pm.start() - 40):min(len(txt), pm.end() + 60)].strip(),
                    })
                    break

        is_cap = bool(caption_re.search(txt.strip()))
        if is_cap:
            if re.match(r"^(?:Table|Supplementary\s+Table|表)", txt.strip(), re.IGNORECASE):
                captions_count["tables"] += 1
            else:
                captions_count["figures"] += 1

        if (is_cap or third_party_re.search(txt)) and sec not in REFERENCE_SECTION_NAMES:
            if third_party_re.search(txt):
                third_party_assets.append({
                    "locator": seg["locator"],
                    "is_caption": is_cap,
                    "has_citation": bool(cite_in_caption_re.search(txt)),
                    "has_license_or_permission": bool(license_perm_re.search(txt)),
                    "excerpt": txt[:320],
                })

    return {
        "urls": urls,
        "dois": dois,
        "placeholders": placeholders,
        "third_party_assets": third_party_assets,
        "captions_count": captions_count,
    }


def extract_target_guide_rules(
    guide_segments: List[Dict[str, Any]],
    task_md_text: str,
    case_data: Dict[str, Any],
) -> Dict[str, Any]:
    """Parse explicit submission guidelines ONLY if provided in input guide files, task.md, or case.json."""
    combined_sources: List[Tuple[str, str]] = []
    for seg in guide_segments:
        combined_sources.append((seg["locator"], seg["text"]))
    if task_md_text:
        combined_sources.append(("task.md", task_md_text))
    if case_data:
        for k in ("instructions", "submission_guidelines", "author_guide", "constraints", "prompt"):
            v = case_data.get(k)
            if isinstance(v, str) and v.strip():
                combined_sources.append((f"case.json:{k}", v))

    guide_present = bool(guide_segments) or bool(
        re.search(r"(?:author\s+guidelines?|submission\s+guidelines?|target\s+journal|word\s+limit|page\s+limit|double[- ]blind|投稿要求|作者指南|字数限制|双盲)",
                  task_md_text + " " + json.dumps(case_data, ensure_ascii=False), re.IGNORECASE)
    )

    rules: Dict[str, Any] = {
        "guide_present": guide_present,
        "guide_files": sorted({s["file"] for s in guide_segments}),
        "guide_version_or_date": None,
        "double_blind_required": False,
        "limits": {},
        "required_citation_style": None,
        "evidence": [],
    }

    if not guide_present:
        return rules

    all_text = "\n".join(t for _, t in combined_sources)

    ver_m = re.search(
        r"(?:version|ver\.?|updated|effective|date|版本|更新日期)\s*[:：]?\s*([A-Za-z0-9.\-/\s]{3,32})",
        all_text,
        re.IGNORECASE,
    )
    if ver_m:
        rules["guide_version_or_date"] = ver_m.group(1).strip()

    if re.search(r"\b(double[- ]blind|anonymized\s+submission|anonymous\s+review|blind\s+peer\s+review)\b|双盲评审|匿名投稿", all_text, re.IGNORECASE):
        rules["double_blind_required"] = True

    limit_patterns = [
        ("max_words", r"(?:maximum|max\.?|limit\s+of|not\s+exceed|不超过|上限)\s*[:：]?\s*(\d{3,6})\s*(?:words?|字)"),
        ("max_abstract_words", r"abstract\s*(?:must\s+not\s+exceed|limit|max(?:imum)?|<=)\s*[:：]?\s*(\d{2,4})\s*words?"),
        ("max_pages", r"(?:maximum|max\.?|limit\s+of|not\s+exceed|不超过)\s*[:：]?\s*(\d{1,3})\s*(?:pages?|页)"),
        ("max_references", r"(?:maximum|max\.?|limit\s+of|not\s+exceed)\s*[:：]?\s*(\d{1,4})\s*references?"),
        ("max_figures", r"(?:maximum|max\.?|limit\s+of|not\s+exceed)\s*[:：]?\s*(\d{1,3})\s*figures?"),
        ("max_tables", r"(?:maximum|max\.?|limit\s+of|not\s+exceed)\s*[:：]?\s*(\d{1,3})\s*tables?"),
    ]
    for loc, txt in combined_sources:
        for lkey, pat in limit_patterns:
            m = re.search(pat, txt, re.IGNORECASE)
            if m and lkey not in rules["limits"]:
                rules["limits"][lkey] = int(m.group(1))
                rules["evidence"].append({"rule": lkey, "value": int(m.group(1)), "locator": loc, "quote": m.group(0)})

    if re.search(r"\b(Vancouver|IEEE|numbered\s+citations?|numeric\s+citation\s+style)\b", all_text, re.IGNORECASE):
        rules["required_citation_style"] = "numeric"
    elif re.search(r"\b(APA|Harvard|author[- ]year\s+citation\s+style)\b", all_text, re.IGNORECASE):
        rules["required_citation_style"] = "author_year"

    return rules


def parse_output_contract_keys(case_data: Dict[str, Any]) -> List[str]:
    """Extract required output_contract field names regardless of whether contract is dict, schema, or list."""
    oc = case_data.get("output_contract")
    if isinstance(oc, list):
        return [str(x) for x in oc if isinstance(x, str)]
    if isinstance(oc, dict):
        if isinstance(oc.get("required"), list):
            return [str(x) for x in oc["required"]]
        if isinstance(oc.get("properties"), dict):
            return [str(k) for k in oc["properties"].keys()]
        if isinstance(oc.get("fields"), list):
            keys: List[str] = []
            for item in oc["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    keys.append(str(item["name"]))
            return keys
        return [str(k) for k in oc.keys()]
    return []


def ingest_directory(
    input_dir: Path,
    case_json_path: Optional[Path],
    task_md_path: Optional[Path],
    rubric: Dict[str, Any],
    max_ocr_pages: int = 20,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    case_path = case_json_path if case_json_path else (input_dir / "case.json")
    task_path = task_md_path if task_md_path else (input_dir / "task.md")

    case_data: Dict[str, Any] = {}
    parse_warnings: List[str] = []
    if case_path.is_file():
        try:
            case_data = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            parse_warnings.append(f"Failed to parse {case_path}: {exc}")
    else:
        parse_warnings.append(f"case.json not found at {case_path}")

    task_md_text = ""
    if task_path.is_file():
        task_md_text = task_path.read_text(encoding="utf-8", errors="replace")
    else:
        parse_warnings.append(f"task.md not found at {task_path}")

    case_id = str(case_data.get("case_id", "[MISSING_IN_SOURCE]"))
    output_contract_keys = parse_output_contract_keys(case_data)

    file_inventory: List[Dict[str, Any]] = []
    segments: List[Dict[str, Any]] = []
    tabular_summaries: List[Dict[str, Any]] = []
    tabular_pii_hits: List[Dict[str, Any]] = []
    bib_entries: List[Dict[str, Any]] = []
    unreadable_items: List[Dict[str, str]] = []
    garble_hits: List[Dict[str, str]] = []
    manuscript_pages = 0
    seg_counter = 0

    def add_segment(
        rel_path: str,
        role: str,
        locator: str,
        text: str,
        section: str,
        page: Optional[int] = None,
        line_start: int = 1,
        line_end: int = 1,
    ) -> None:
        nonlocal seg_counter
        cleaned = text.strip()
        if not cleaned:
            return
        seg_counter += 1
        segments.append({
            "segment_id": f"seg_{seg_counter:04d}",
            "file": rel_path,
            "role": role,
            "locator": locator,
            "section": section,
            "page": page,
            "line_start": line_start,
            "line_end": line_end,
            "text": cleaned,
            "char_count": len(cleaned),
            "word_count": len(re.findall(r"[A-Za-z0-9_'-]+|[\u4e00-\u9fff]", cleaned)),
        })
        if CID_GARBLE_RE.search(cleaned):
            garble_hits.append({"locator": locator, "excerpt": cleaned[:140]})

    # Discover all corpus files
    all_files: List[Path] = []
    if input_dir.is_dir():
        for root_dir, _, filenames in os.walk(input_dir):
            for fn in sorted(filenames):
                fp = Path(root_dir) / fn
                if fp.resolve() in {
                    p.resolve() for p in (case_path, task_path) if p.is_file()
                }:
                    continue
                all_files.append(fp)

    for fp in sorted(all_files, key=lambda p: str(p.relative_to(input_dir)).replace("\\", "/")):
        rel_path = str(fp.relative_to(input_dir)).replace("\\", "/")
        ext = fp.suffix.lower()
        size_bytes = fp.stat().st_size if fp.exists() else 0
        is_guide = bool(GUIDE_FILENAME_RE.search(fp.name)) and ext in (TEXT_EXTS | {".pdf", ".docx", ".json"})

        if size_bytes == 0:
            file_inventory.append({"file": rel_path, "ext": ext, "role": "empty", "status": "empty", "bytes": 0})
            unreadable_items.append({"file": rel_path, "reason": "Empty 0-byte file"})
            continue

        if ext in IMAGE_EXTS:
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": "image_asset",
                "status": "binary_image_uninspected",
                "bytes": size_bytes,
            })
            unreadable_items.append({
                "file": rel_path,
                "reason": "[UNREADABLE_OR_SCANNED] Binary image asset; visual inspection required for figure duplication or unredacted patient faces.",
            })
            continue

        if ext == ".bib":
            entries, warns = extract_bibtex(fp)
            parse_warnings.extend(warns)
            bib_entries.extend(entries)
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": "bibliography",
                "status": "ok" if entries else "empty",
                "bytes": size_bytes,
                "entry_count": len(entries),
            })
            continue

        if ext in TABULAR_EXTS:
            tsum, tpii, warns = parse_tabular_file(fp, rel_path)
            parse_warnings.extend(warns)
            tabular_summaries.append(tsum)
            tabular_pii_hits.extend(tpii)
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": "tabular_data",
                "status": tsum["status"],
                "bytes": size_bytes,
                "row_count": tsum["row_count"],
                "sensitive_columns": tsum["sensitive_columns"],
            })
            continue

        if ext == ".pdf":
            role = "author_guide" if is_guide else "manuscript"
            pages, backend, warns = extract_pdf_pages(fp, max_ocr_pages=max_ocr_pages)
            parse_warnings.extend(warns)
            if not pages:
                file_inventory.append({"file": rel_path, "ext": ext, "role": role, "status": "unreadable", "bytes": size_bytes, "backend": backend})
                unreadable_items.append({"file": rel_path, "reason": "[UNREADABLE_OR_SCANNED] PDF text extraction failed."})
                continue
            if role == "manuscript":
                manuscript_pages += len(pages)
            cur_section = "frontmatter"
            unreadable_pgs: List[int] = []
            for p in pages:
                pno = p["page"]
                if p.get("unreadable"):
                    unreadable_pgs.append(pno)
                    unreadable_items.append({
                        "file": f"{rel_path}:page_{pno}",
                        "reason": "[UNREADABLE_OR_SCANNED] PDF page contains <25 extractable characters and no OCR text.",
                    })
                    continue
                lines = p["text"].splitlines()
                for idx, line in enumerate(lines, start=1):
                    sec_hit = detect_section_name(line)
                    if sec_hit:
                        cur_section = sec_hit
                    if line.strip():
                        add_segment(
                            rel_path=rel_path,
                            role=role,
                            locator=f"{rel_path}:page_{pno}:line_{idx}",
                            text=line,
                            section=cur_section,
                            page=pno,
                            line_start=idx,
                            line_end=idx,
                        )
            status = "partial_unreadable_pages" if unreadable_pgs else "ok"
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": role,
                "status": status,
                "bytes": size_bytes,
                "backend": backend,
                "page_count": len(pages),
                "unreadable_pages": unreadable_pgs,
            })
            continue

        if ext == ".docx":
            role = "author_guide" if is_guide else "manuscript"
            units, tables, warns = extract_docx_units(fp)
            parse_warnings.extend(warns)
            cur_section = "frontmatter"
            for u in units:
                sec_hit = detect_section_name(u["text"])
                if sec_hit:
                    cur_section = sec_hit
                add_segment(
                    rel_path=rel_path,
                    role=role,
                    locator=f"{rel_path}:{u['locator_suffix']}",
                    text=u["text"],
                    section=cur_section,
                    line_start=u["line_start"],
                    line_end=u["line_end"],
                )
            for tbl in tables:
                headers = tbl["headers"]
                sensitive_cols = [h for h in headers if h and SENSITIVE_COL_RE.search(h)]
                clinical_hint = any(re.search(r"patient|mrn|dob|birth|diagnos|患者|病历|姓名", h, re.IGNORECASE) for h in headers)
                tabular_summaries.append({
                    "file": f"{rel_path}:{tbl['table_id']}",
                    "status": "ok",
                    "headers": headers,
                    "row_count": len(tbl["rows"]),
                    "sensitive_columns": sensitive_cols,
                    "clinical_table_hint": clinical_hint,
                    "sample_rows": tbl["rows"][:2],
                })
                for r_idx, row in enumerate(tbl["rows"], start=1):
                    for c_idx, cell in enumerate(row):
                        col_name = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx + 1}"
                        loc = f"{rel_path}:{tbl['table_id']}:row_{r_idx}:col_{col_name}"
                        if EMAIL_RE.search(cell):
                            tabular_pii_hits.append({
                                "pii_type": "email",
                                "source_kind": "docx_table",
                                "file": rel_path,
                                "locator": loc,
                                "column": col_name,
                                "masked_value": mask_pii_value("email", EMAIL_RE.search(cell).group(0)),
                                "raw_snippet": cell[:120],
                                "clinical_context": clinical_hint or bool(SENSITIVE_COL_RE.search(col_name)),
                            })
                        if PHONE_RE.search(cell):
                            tabular_pii_hits.append({
                                "pii_type": "phone",
                                "source_kind": "docx_table",
                                "file": rel_path,
                                "locator": loc,
                                "column": col_name,
                                "masked_value": mask_pii_value("phone", PHONE_RE.search(cell).group(0)),
                                "raw_snippet": cell[:120],
                                "clinical_context": clinical_hint or bool(SENSITIVE_COL_RE.search(col_name)),
                            })
                        if SSN_RE.search(cell):
                            tabular_pii_hits.append({
                                "pii_type": "ssn",
                                "source_kind": "docx_table",
                                "file": rel_path,
                                "locator": loc,
                                "column": col_name,
                                "masked_value": mask_pii_value("ssn", SSN_RE.search(cell).group(0)),
                                "raw_snippet": cell[:120],
                                "clinical_context": True,
                            })
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": role,
                "status": "ok" if units or tables else "unreadable",
                "bytes": size_bytes,
                "paragraph_count": len(units),
                "table_count": len(tables),
            })
            continue

        if ext in XML_EXTS:
            role = "author_guide" if is_guide else "manuscript"
            units, warns = extract_jats_xml(fp)
            parse_warnings.extend(warns)
            cur_section = "frontmatter"
            for u in units:
                sec_hit = detect_section_name(u["text"])
                if sec_hit:
                    cur_section = sec_hit
                add_segment(
                    rel_path=rel_path,
                    role=role,
                    locator=f"{rel_path}:{u['locator_suffix']}",
                    text=u["text"],
                    section=cur_section,
                    line_start=u["line_start"],
                    line_end=u["line_end"],
                )
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": role,
                "status": "ok" if units else "unreadable",
                "bytes": size_bytes,
                "unit_count": len(units),
            })
            continue

        if ext in TEXT_EXTS or ext in JSON_EXTS:
            role = "author_guide" if is_guide else ("manuscript" if ext in TEXT_EXTS else "supplementary_text")
            try:
                raw_txt = fp.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                parse_warnings.append(f"Failed reading {rel_path}: {exc}")
                file_inventory.append({"file": rel_path, "ext": ext, "role": role, "status": "unreadable", "bytes": size_bytes})
                unreadable_items.append({"file": rel_path, "reason": f"Read error: {exc}"})
                continue

            # If JSON is a list of dicts, also scan as tabular records!
            if ext == ".json":
                try:
                    parsed_j = json.loads(raw_txt)
                    if isinstance(parsed_j, list) and parsed_j and isinstance(parsed_j[0], dict):
                        headers = sorted({str(k) for item in parsed_j[:50] if isinstance(item, dict) for k in item.keys()})
                        sens_cols = [h for h in headers if SENSITIVE_COL_RE.search(h)]
                        clin_hint = any(re.search(r"patient|mrn|dob|birth|diagnos|患者|病历|姓名", h, re.IGNORECASE) for h in headers)
                        tabular_summaries.append({
                            "file": rel_path,
                            "status": "ok",
                            "headers": headers,
                            "row_count": len(parsed_j),
                            "sensitive_columns": sens_cols,
                            "clinical_table_hint": clin_hint,
                            "sample_rows": [],
                        })
                        for r_idx, obj in enumerate(parsed_j, start=1):
                            if not isinstance(obj, dict):
                                continue
                            for k, v in obj.items():
                                val = str(v)
                                loc = f"{rel_path}:record_{r_idx}:key_{k}"
                                if EMAIL_RE.search(val):
                                    tabular_pii_hits.append({
                                        "pii_type": "email",
                                        "source_kind": "json_records",
                                        "file": rel_path,
                                        "locator": loc,
                                        "column": str(k),
                                        "masked_value": mask_pii_value("email", EMAIL_RE.search(val).group(0)),
                                        "raw_snippet": val[:120],
                                        "clinical_context": clin_hint or bool(SENSITIVE_COL_RE.search(str(k))),
                                    })
                                if PHONE_RE.search(val):
                                    tabular_pii_hits.append({
                                        "pii_type": "phone",
                                        "source_kind": "json_records",
                                        "file": rel_path,
                                        "locator": loc,
                                        "column": str(k),
                                        "masked_value": mask_pii_value("phone", PHONE_RE.search(val).group(0)),
                                        "raw_snippet": val[:120],
                                        "clinical_context": clin_hint or bool(SENSITIVE_COL_RE.search(str(k))),
                                    })
                                if SSN_RE.search(val) or CN_ID_RE.search(val):
                                    tabular_pii_hits.append({
                                        "pii_type": "ssn_or_national_id",
                                        "source_kind": "json_records",
                                        "file": rel_path,
                                        "locator": loc,
                                        "column": str(k),
                                        "masked_value": mask_pii_value("id", val),
                                        "raw_snippet": val[:120],
                                        "clinical_context": True,
                                    })
                except Exception:
                    pass

            cur_section = "frontmatter"
            lines = raw_txt.splitlines()
            for idx, line in enumerate(lines, start=1):
                clean_line = line
                if ext == ".tex":
                    # Strip unescaped LaTeX comments
                    clean_line = re.sub(r"(?<!\\)%.*$", "", line)
                sec_hit = detect_section_name(clean_line)
                if sec_hit:
                    cur_section = sec_hit
                if clean_line.strip():
                    add_segment(
                        rel_path=rel_path,
                        role=role,
                        locator=f"{rel_path}:line_{idx}",
                        text=clean_line,
                        section=cur_section,
                        line_start=idx,
                        line_end=idx,
                    )
            file_inventory.append({
                "file": rel_path,
                "ext": ext,
                "role": role,
                "status": "ok",
                "bytes": size_bytes,
                "line_count": len(lines),
            })
            continue

        # Fallback unknown binary file
        file_inventory.append({
            "file": rel_path,
            "ext": ext,
            "role": "unsupported_binary",
            "status": "uninspected_binary",
            "bytes": size_bytes,
        })
        unreadable_items.append({"file": rel_path, "reason": f"Unsupported binary format ({ext}); not inspected."})

    # Post-ingestion analyses
    study_profile = classify_study_domains(segments, tabular_summaries, rubric)
    text_pii_hits = scan_text_pii(segments)
    all_pii_hits = tabular_pii_hits + text_pii_hits
    disclosures = extract_disclosures(segments, rubric)
    citations = extract_citations_and_references(segments, bib_entries)
    assets = extract_assets_urls_placeholders(segments, rubric)
    guide_segments = [s for s in segments if s.get("role") == "author_guide"]
    target_guide = extract_target_guide_rules(guide_segments, task_md_text, case_data)

    # Manuscript metrics
    ms_body_segs = [
        s for s in segments
        if s.get("role") == "manuscript" and (s.get("section") or "").lower() not in REFERENCE_SECTION_NAMES
    ]
    abstract_segs = [s for s in ms_body_segs if (s.get("section") or "").lower() in {"abstract", "摘要"}]
    manuscript_metrics = {
        "total_body_words": sum(s["word_count"] for s in ms_body_segs),
        "abstract_words": sum(s["word_count"] for s in abstract_segs),
        "pdf_page_count": manuscript_pages,
        "figure_captions": assets["captions_count"]["figures"],
        "table_captions": assets["captions_count"]["tables"],
        "reference_count": max(len(citations["reference_entries"]), len(bib_entries)),
        "detected_sections": sorted({s["section"] for s in segments if s.get("role") == "manuscript"}),
    }

    # Build verified identifier & locator registries for Script 3
    valid_locators = sorted({s["locator"] for s in segments} | {p["locator"] for p in all_pii_hits} | {b["locator"] for b in bib_entries})
    valid_files = sorted({fi["file"] for fi in file_inventory})

    # Compute content hash for deterministic reproducibility tracking
    hasher = hashlib.sha256()
    for fi in file_inventory:
        hasher.update(f"{fi['file']}:{fi.get('bytes', 0)}:{fi.get('status', '')}".encode("utf-8"))
    corpus_fingerprint = hasher.hexdigest()[:16]

    compliance_index = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "corpus_fingerprint": corpus_fingerprint,
        "output_contract_keys": output_contract_keys,
        "case_metadata": case_data,
        "task_md_present": bool(task_md_text),
        "task_md_excerpt": task_md_text[:1500],
        "file_inventory": file_inventory,
        "valid_files": valid_files,
        "valid_locators": valid_locators,
        "unreadable_items": unreadable_items,
        "garble_hits": garble_hits[:30],
        "parse_warnings": parse_warnings,
        "manuscript_metrics": manuscript_metrics,
        "study_profile": study_profile,
        "pii_scan": {
            "total_hits": len(all_pii_hits),
            "tabular_hits_count": len(tabular_pii_hits),
            "text_hits_count": len(text_pii_hits),
            "hits": all_pii_hits,
        },
        "tabular_summaries": tabular_summaries,
        "disclosures": disclosures,
        "citations": citations,
        "assets": assets,
        "target_guide": target_guide,
        "segments": segments,
    }

    case_brief = {
        "case_id": case_id,
        "corpus_fingerprint": corpus_fingerprint,
        "output_contract_keys": output_contract_keys,
        "file_count": len(file_inventory),
        "files": [{"file": f["file"], "role": f["role"], "status": f["status"]} for f in file_inventory],
        "unreadable_count": len(unreadable_items),
        "study_profile_summary": {
            "active_domains": study_profile["active_domains"],
            "is_pure_theory_or_simulation": study_profile["is_pure_theory_or_simulation"],
            "requires_human_ethics": study_profile["requires_human_ethics"],
            "requires_clinical_trial_reg": study_profile["requires_clinical_trial_reg"],
            "requires_animal_ethics": study_profile["requires_animal_ethics"],
            "requires_biosafety": study_profile["requires_biosafety"],
        },
        "manuscript_metrics": manuscript_metrics,
        "quick_signals": {
            "pii_hits": len(all_pii_hits),
            "placeholder_hits": len(assets["placeholders"]),
            "placeholder_urls": sum(1 for u in assets["urls"] if u["is_placeholder"]),
            "third_party_assets": len(assets["third_party_assets"]),
            "coi_polarity": disclosures["coi_polarity"],
            "commercial_sponsors_in_funding_ack": len(disclosures["commercial_sponsors_in_funding_ack"]),
            "target_guide_present": target_guide["guide_present"],
            "double_blind_required": target_guide["double_blind_required"],
        },
    }
    return compliance_index, case_brief


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 1: Multi-format scholarly compliance intake, applicability classification, PII & disclosure indexer."
    )
    ap.add_argument("--input-dir", required=True, help="Directory containing case.json, task.md, and corpus files (e.g., /input)")
    ap.add_argument("--out-index", required=True, help="Output path for compliance_index.json")
    ap.add_argument("--out-brief", required=True, help="Output path for case_brief.json")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md")
    ap.add_argument("--rubric", default=None, help="Optional path to ethics_compliance_rubric.json")
    ap.add_argument("--max-ocr-pages", type=int, default=20, help="Max scanned PDF pages to run OCR fallback on")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        print(f"ERROR: input directory does not exist: {input_dir}", file=sys.stderr)
        return 2

    rubric = load_rubric(Path(args.rubric) if args.rubric else None)
    index_obj, brief_obj = ingest_directory(
        input_dir=input_dir,
        case_json_path=Path(args.case_json) if args.case_json else None,
        task_md_path=Path(args.task_md) if args.task_md else None,
        rubric=rubric,
        max_ocr_pages=args.max_ocr_pages,
    )

    out_index = Path(args.out_index)
    out_brief = Path(args.out_brief)
    out_index.parent.mkdir(parents=True, exist_ok=True)
    out_brief.parent.mkdir(parents=True, exist_ok=True)

    out_index.write_text(json.dumps(index_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out_brief.write_text(json.dumps(brief_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[INTAKE OK] case_id={brief_obj['case_id']} files={brief_obj['file_count']} "
        f"domains={brief_obj['study_profile_summary']['active_domains']} "
        f"pii_hits={brief_obj['quick_signals']['pii_hits']} "
        f"unreadable={brief_obj['unreadable_count']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
