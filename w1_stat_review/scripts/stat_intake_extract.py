#!/usr/bin/env python3
"""Deterministic multi-format manuscript intake, extraction, and statistical indexer.

Zero-dependency Python 3.8+ baseline with graceful optional acceleration for PDF/OCR
(pymupdf -> pdfplumber -> pypdf -> pdftotext -> OCR fallback). Never crashes when
optional packages are absent; explicitly records [UNREADABLE] warnings instead.

Outputs:
  - <work_dir>/case_brief.json
  - <work_dir>/stat_index.json
"""

import argparse
import csv
import hashlib
import html
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import defaultdict
from xml.etree import ElementTree as ET

SCHEMA_VERSION = "1.0.0"

SUPPORTED_TEXT_EXTS = {
    ".md", ".txt", ".tex", ".rst", ".csv", ".tsv", ".json", ".xml",
    ".html", ".htm", ".py", ".r", ".rmd", ".qmd", ".yaml", ".yml", ".bib",
}
SUPPORTED_RICH_EXTS = {".pdf", ".docx"}
IGNORED_BASENAMES = {".ds_store", "thumbs.db"}

# Unicode normalization helpers for mathematical typography
MINUS_TRANS = str.maketrans({
    "\u2212": "-",  # minus sign
    "\u2013": "-",  # en dash (handled carefully in ranges)
    "\u2014": "-",  # em dash
    "\u00a0": " ",  # nbsp
    "\u2009": " ",  # thin space
    "\u202f": " ",  # narrow nbsp
})


def normalize_num_str(s):
    if s is None:
        return ""
    s = s.strip().replace("\u2212", "-").replace("−", "-").replace(",", "")
    if s.startswith("."):
        s = "0" + s
    elif s.startswith("-."):
        s = "-0" + s[1:]
    elif s.startswith("+."):
        s = "+0" + s[1:]
    return s


def parse_float(s):
    try:
        ns = normalize_num_str(s)
        # Support 1.2 x 10^-4 or 1.2*10^-4
        m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*[x×\*]\s*10\^?\{?([+-]?\d+)\}?$", ns, re.I)
        if m:
            return float(m.group(1)) * (10.0 ** int(m.group(2)))
        return float(ns)
    except (ValueError, TypeError):
        return None


def count_decimal_places(s):
    ns = normalize_num_str(s)
    if not ns:
        return 2
    if "e" in ns.lower():
        return 6
    if "." in ns:
        frac = ns.split(".", 1)[1]
        frac = re.sub(r"[^0-9]", "", frac)
        return len(frac)
    return 0


def normalize_ws(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def sha256_prefix(path, length=12):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()[:length]
    except OSError:
        return "unreadable"


def detect_backends():
    backends = {}
    for mod in ("fitz", "pdfplumber", "pypdf", "PyPDF2", "pytesseract", "pdf2image", "scipy", "numpy"):
        backends[mod] = importlib.util.find_spec(mod) is not None
    for cli in ("pdftotext", "pdftoppm", "tesseract"):
        backends[cli] = shutil.which(cli) is not None
    return backends


def detect_garble_warnings(text):
    warnings = []
    if not text:
        return warnings
    cid_hits = re.findall(r"\(cid:\d+\)", text)
    if cid_hits:
        warnings.append(f"[UNREADABLE] Detected {len(cid_hits)} PDF CID glyph tokens (e.g. {cid_hits[0]}).")
    pua_count = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    if pua_count >= 5:
        warnings.append(f"[UNREADABLE] Detected {pua_count} Private Use Area (PUA) characters indicating possible formula/font garbling.")
    repl_count = text.count("\ufffd")
    if repl_count >= 3:
        warnings.append(f"[UNREADABLE] Detected {repl_count} Unicode replacement characters (U+FFFD).")
    return warnings


def extract_pdf_pages(path, backends):
    """Extract PDF page-by-page using graceful multi-backend cascade."""
    warnings = []
    pages = []
    used_backend = "none"

    # 1. PyMuPDF (fitz)
    if backends.get("fitz"):
        try:
            import fitz  # type: ignore
            doc = fitz.open(path)
            for idx, page in enumerate(doc, start=1):
                txt = page.get_text("text") or ""
                pages.append({"page": idx, "text": txt, "tables": []})
            doc.close()
            used_backend = "pymupdf"
        except Exception as exc:
            warnings.append(f"pymupdf failed: {exc}")
            pages = []

    # 2. pdfplumber (also extracts tables if selected or supplemental)
    if not pages and backends.get("pdfplumber"):
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    tbls = []
                    try:
                        for raw_t in (page.extract_tables() or []):
                            cleaned = [[normalize_ws(c or "") for c in row] for row in raw_t if row]
                            if len(cleaned) >= 2:
                                tbls.append(cleaned)
                    except Exception:
                        pass
                    pages.append({"page": idx, "text": txt, "tables": tbls})
            used_backend = "pdfplumber"
        except Exception as exc:
            warnings.append(f"pdfplumber failed: {exc}")
            pages = []

    # 3. pypdf / PyPDF2
    if not pages and (backends.get("pypdf") or backends.get("PyPDF2")):
        try:
            if backends.get("pypdf"):
                from pypdf import PdfReader  # type: ignore
                used_backend = "pypdf"
            else:
                from PyPDF2 import PdfReader  # type: ignore
                used_backend = "PyPDF2"
            reader = PdfReader(path)
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({"page": idx, "text": txt, "tables": []})
        except Exception as exc:
            warnings.append(f"pypdf failed: {exc}")
            pages = []
            used_backend = "none"

    # 4. pdftotext CLI
    if not pages and backends.get("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0:
                raw_txt = proc.stdout.decode("utf-8", errors="replace")
                chunks = raw_txt.split("\x0c")
                if chunks and not chunks[-1].strip():
                    chunks = chunks[:-1]
                for idx, chunk in enumerate(chunks, start=1):
                    pages.append({"page": idx, "text": chunk, "tables": []})
                used_backend = "pdftotext"
            else:
                warnings.append(f"pdftotext exited {proc.returncode}")
        except Exception as exc:
            warnings.append(f"pdftotext failed: {exc}")

    # Optional table supplement via pdfplumber if pymupdf was primary
    if used_backend == "pymupdf" and backends.get("pdfplumber") and pages:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                for idx, page in enumerate(pdf.pages):
                    if idx < len(pages):
                        try:
                            for raw_t in (page.extract_tables() or []):
                                cleaned = [[normalize_ws(c or "") for c in row] for row in raw_t if row]
                                if len(cleaned) >= 2:
                                    pages[idx]["tables"].append(cleaned)
                        except Exception:
                            pass
        except Exception:
            pass

    if not pages:
        warnings.append(
            "[UNREADABLE] No PDF extraction backend succeeded (checked pymupdf, pdfplumber, pypdf, pdftotext)."
        )
        return [], used_backend, "unreadable", warnings

    # Check scanned / near-empty pages and attempt OCR fallback if available
    low_text_pages = [p["page"] for p in pages if len(normalize_ws(p["text"])) < 30]
    if low_text_pages:
        ocr_done = False
        if backends.get("pytesseract") and backends.get("fitz"):
            try:
                import fitz  # type: ignore
                import pytesseract  # type: ignore
                from PIL import Image  # type: ignore
                import io
                doc = fitz.open(path)
                for pno in low_text_pages:
                    pix = doc[pno - 1].get_pixmap(dpi=200)
                    img = Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_txt = pytesseract.image_to_string(img) or ""
                    if len(normalize_ws(ocr_txt)) > len(normalize_ws(pages[pno - 1]["text"])):
                        pages[pno - 1]["text"] = ocr_txt
                        warnings.append(f"Page {pno} recovered via pytesseract OCR; verify numeric precision [NEEDS_VERIFICATION].")
                doc.close()
                ocr_done = True
                used_backend = f"{used_backend}+ocr"
            except Exception as exc:
                warnings.append(f"OCR fallback attempted and failed: {exc}")
        if not ocr_done:
            warnings.append(
                f"[UNREADABLE] Pages {low_text_pages} contain <30 extractable characters (possible scanned images or figures) and OCR did not recover text."
            )

    all_text = "\n".join(p["text"] for p in pages)
    warnings.extend(detect_garble_warnings(all_text))
    total_chars = sum(len(normalize_ws(p["text"])) for p in pages)
    if total_chars == 0:
        status = "unreadable"
    elif any("[UNREADABLE]" in w for w in warnings):
        status = "partial"
    else:
        status = "ok"
    return pages, used_backend, status, warnings


def extract_docx(path):
    """Zero-dependency DOCX text and table extractor via zipfile + ElementTree."""
    warnings = []
    paragraphs = []
    tables = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        body = root.find("w:body", ns)
        if body is None:
            return [], [], "unreadable", ["[UNREADABLE] DOCX missing w:body element."]
        for child in body:
            tag = child.tag.split("}")[-1]
            if tag == "p":
                texts = [t.text for t in child.findall(".//w:t", ns) if t.text]
                line = "".join(texts).strip()
                if line:
                    paragraphs.append(line)
            elif tag == "tbl":
                rows = []
                for tr in child.findall(".//w:tr", ns):
                    row = []
                    for tc in tr.findall(".//w:tc", ns):
                        ctexts = [t.text for t in tc.findall(".//w:t", ns) if t.text]
                        row.append(normalize_ws("".join(ctexts)))
                    if any(row):
                        rows.append(row)
                if rows:
                    tables.append(rows)
        return paragraphs, tables, "ok" if (paragraphs or tables) else "unreadable", warnings
    except Exception as exc:
        return [], [], "unreadable", [f"[UNREADABLE] DOCX extraction failed: {exc}"]


def strip_latex_light(text):
    """Lightweight readability cleanup while preserving numbers and headings."""
    out = re.sub(r"(?<!\\)%.*", "", text)
    out = re.sub(r"\\(textbf|textit|emph|underline|mathrm|text)\{([^{}]*)\}", r"\2", out)
    out = out.replace("\\pm", " ± ").replace("\\times", " × ").replace("\\chi^2", "chi2").replace("\\chi^{2}", "chi2")
    out = out.replace("\\le", "<=").replace("\\leq", "<=").replace("\\ge", ">=").replace("\\geq", ">=")
    return out


def strip_html_light(text):
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<(br|p|div|tr|li|h[1-6])[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text)


def parse_markdown_tables(lines, source_id, page=None):
    """Detect GitHub-flavored Markdown tables with line numbers."""
    tables = []
    i = 0
    n = len(lines)
    t_idx = 0
    while i < n - 1:
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in line and re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", nxt):
            start_line = i + 1
            caption = ""
            if i > 0 and re.search(r"\btable\s*\d+|表\s*\d+", lines[i - 1], re.I):
                caption = lines[i - 1].strip()
            headers = [c.strip() for c in line.strip("|").split("|")]
            rows = []
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                row = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                rows.append(row)
                j += 1
            t_idx += 1
            raw_text = "\n".join(lines[i:j])
            tables.append({
                "table_id": f"{source_id}:T{t_idx}",
                "source_id": source_id,
                "caption": caption,
                "page": page,
                "line_start": start_line,
                "line_end": j,
                "headers": headers,
                "rows": rows,
                "raw_text": raw_text,
            })
            i = j
        else:
            i += 1
    return tables


def parse_latex_tables(lines, source_id):
    tables = []
    in_tab = False
    buf = []
    start_line = 0
    caption = ""
    t_idx = 0
    for idx, line in enumerate(lines, start=1):
        m_cap = re.search(r"\\caption\{([^{}]+)\}", line)
        if m_cap:
            caption = m_cap.group(1).strip()
        if "\\begin{tabular}" in line:
            in_tab = True
            buf = []
            start_line = idx
            continue
        if in_tab:
            if "\\end{tabular}" in line:
                in_tab = False
                rows = []
                for bl in buf:
                    bl_clean = re.sub(r"\\(hline|toprule|midrule|bottomrule|cline\{[^}]*\})", "", bl).strip()
                    bl_clean = bl_clean.rstrip("\\").strip()
                    if "&" in bl_clean:
                        rows.append([normalize_ws(strip_latex_light(c)) for c in bl_clean.split("&")])
                if rows:
                    t_idx += 1
                    tables.append({
                        "table_id": f"{source_id}:T{t_idx}",
                        "source_id": source_id,
                        "caption": caption,
                        "page": None,
                        "line_start": start_line,
                        "line_end": idx,
                        "headers": rows[0],
                        "rows": rows[1:],
                        "raw_text": "\n".join(buf),
                    })
                caption = ""
            else:
                buf.append(line)
    return tables


def parse_csv_summary(path, source_id, delimiter=","):
    """Compute exact deterministic summary statistics for raw CSV/TSV datasets."""
    summary = {
        "source_id": source_id,
        "row_count": 0,
        "columns": [],
        "warnings": [],
    }
    try:
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            headers = next(reader, None)
            if not headers:
                summary["warnings"].append("[UNREADABLE] Empty CSV/TSV file.")
                return summary, []
            col_vals = [[] for _ in headers]
            col_missing = [0 for _ in headers]
            rows_preview = []
            n_rows = 0
            for row in reader:
                if not any(c.strip() for c in row):
                    continue
                n_rows += 1
                if len(rows_preview) < 20:
                    rows_preview.append(row)
                for i in range(len(headers)):
                    v = row[i].strip() if i < len(row) else ""
                    if v == "" or v.lower() in {"na", "nan", "null", "none", "."}:
                        col_missing[i] += 1
                    else:
                        col_vals[i].append(v)
            summary["row_count"] = n_rows
            for i, h in enumerate(headers):
                nums = []
                for v in col_vals[i]:
                    fv = parse_float(v)
                    if fv is not None and math.isfinite(fv):
                        nums.append(fv)
                col_info = {
                    "name": h.strip(),
                    "non_missing": len(col_vals[i]),
                    "missing": col_missing[i],
                    "missing_rate": round(col_missing[i] / n_rows, 4) if n_rows else 0.0,
                }
                if len(nums) == len(col_vals[i]) and nums:
                    mean_v = sum(nums) / len(nums)
                    sd_v = (
                        math.sqrt(sum((x - mean_v) ** 2 for x in nums) / (len(nums) - 1))
                        if len(nums) > 1 else 0.0
                    )
                    col_info["type"] = "numeric"
                    col_info["mean"] = round(mean_v, 6)
                    col_info["sd"] = round(sd_v, 6)
                    col_info["min"] = min(nums)
                    col_info["max"] = max(nums)
                else:
                    uniq = {}
                    for v in col_vals[i]:
                        uniq[v] = uniq.get(v, 0) + 1
                    col_info["type"] = "categorical"
                    col_info["unique_count"] = len(uniq)
                    col_info["top_values"] = sorted(uniq.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
                summary["columns"].append(col_info)
            table_obj = {
                "table_id": f"{source_id}:T1",
                "source_id": source_id,
                "caption": f"Tabular dataset {os.path.basename(path)} ({n_rows} rows)",
                "page": None,
                "line_start": 1,
                "line_end": n_rows + 1,
                "headers": [h.strip() for h in headers],
                "rows": rows_preview,
                "raw_text": "",
            }
            return summary, [table_obj]
    except Exception as exc:
        summary["warnings"].append(f"[UNREADABLE] CSV parse failed: {exc}")
        return summary, []


HEADING_PATTERNS = [
    re.compile(r"^(#{1,6})\s+(.+?)\s*$"),
    re.compile(r"^\\(?:sub)*section\*?\{([^{}]+)\}"),
    re.compile(r"^(\d+(?:\.\d+)*)\s+([A-Z\u4e00-\u9fff][^\n]{2,90})$"),
    re.compile(
        r"^(Abstract|Introduction|Background|Methods?|Materials?\s+and\s+Methods?|"
        r"Statistical\s+Analysis|Study\s+Design|Participants?|Subjects?|Variables?|"
        r"Results?|Findings?|Discussion|Limitations?|Conclusions?|References?|Bibliography|"
        r"Funding|Ethics|Data\s+Availability|Supplementary|Appendix|"
        r"摘要|引言|背景|方法|研究方法|研究设计|对象与方法|统计分析|统计学方法|结果|讨论|局限性|结论|参考文献)\s*[:：]?\s*$",
        re.I,
    ),
]


def detect_heading(line):
    s = line.strip()
    if not s or len(s) > 120:
        return None
    m0 = HEADING_PATTERNS[0].match(s)
    if m0:
        return len(m0.group(1)), m0.group(2).strip()
    m1 = HEADING_PATTERNS[1].match(s)
    if m1:
        lvl = 2 if "subsection" in s else 1
        return lvl, m1.group(1).strip()
    m3 = HEADING_PATTERNS[3].match(s)
    if m3:
        return 1, m3.group(1).strip()
    m2 = HEADING_PATTERNS[2].match(s)
    if m2 and not re.search(r"[=<>±]|p\s*[=<]", s):
        title = m2.group(2).strip()
        if len(title.split()) <= 12 and not title.endswith("."):
            lvl = m2.group(1).count(".") + 1
            return lvl, f"{m2.group(1)} {title}"
    return None


def segment_text_blocks(text, source_id, page=None, base_sec_idx=0, base_para_idx=0, skip_line_ranges=None):
    """Split text into sections and paragraphs with stable IDs and line numbers."""
    lines = text.splitlines()
    skip_ranges = skip_line_ranges or []
    sections = []
    paragraphs = []
    sec_idx = base_sec_idx
    para_idx = base_para_idx

    def is_skipped(line_no):
        return any(lo <= line_no <= hi for lo, hi in skip_ranges)

    current_sec_id = f"{source_id}:S0"
    if base_sec_idx == 0:
        sections.append({
            "section_id": current_sec_id,
            "source_id": source_id,
            "title": "Document Header / Preamble",
            "level": 0,
            "page_start": page,
            "line_start": 1,
            "line_end": len(lines) if lines else 1,
        })

    buf = []
    buf_start = 1

    def flush_para(end_line):
        nonlocal para_idx, buf
        joined = normalize_ws(" ".join(buf))
        if joined:
            para_idx += 1
            paragraphs.append({
                "paragraph_id": f"{source_id}:P{para_idx}",
                "source_id": source_id,
                "section_id": current_sec_id,
                "page": page,
                "line_start": buf_start,
                "line_end": end_line,
                "text": joined,
            })
        buf = []

    for idx, raw_line in enumerate(lines, start=1):
        if is_skipped(idx):
            flush_para(idx - 1)
            continue
        stripped = raw_line.strip()
        hd = detect_heading(stripped)
        if hd:
            flush_para(idx - 1)
            sec_idx += 1
            current_sec_id = f"{source_id}:S{sec_idx}"
            if sections:
                sections[-1]["line_end"] = max(sections[-1]["line_start"], idx - 1)
            sections.append({
                "section_id": current_sec_id,
                "source_id": source_id,
                "title": hd[1],
                "level": hd[0],
                "page_start": page,
                "line_start": idx,
                "line_end": len(lines),
            })
            continue
        if not stripped:
            flush_para(idx - 1)
        else:
            if not buf:
                buf_start = idx
            buf.append(stripped)
    flush_para(len(lines))
    return sections, paragraphs, sec_idx, para_idx


# --- Statistical Pattern Extractors ---

PVAL_TAIL_RE = re.compile(
    r"(?:[,;\s]+(?:two[- ]?tailed|one[- ]?tailed|two[- ]?sided|one[- ]?sided))?"
    r"[,;\s]+(?:adj(?:usted)?\.?\s*|exact\s+)?[pP](?:\s*[- ]?value)?\s*"
    r"(<=|>=|<|>|=|≤|≥)\s*([0-9]*\.?[0-9]+(?:[eE][+-]?\d+|\s*[x×\*]\s*10\^?\{?[+-]?\d+\}?)?)"
    r"|[,;\s]+(n\.s\.|ns\b|not\s+significant\b)",
    re.I,
)

# t(df) = val or t_df = val or t = val, df = df
T_STAT_RE = re.compile(
    r"(?<![A-Za-z])t\s*(?:\(\s*([0-9]+(?:\.[0-9]+)?)\s*\)|_\{\s*([0-9]+(?:\.[0-9]+)?)\s*\}|_([0-9]+(?:\.[0-9]+)?))?\s*=\s*([+-−]?\d+(?:\.\d+)?)"
    r"(?:\s*,\s*df\s*=\s*([0-9]+(?:\.[0-9]+)?))?",
)

# F(df1, df2) = val
F_STAT_RE = re.compile(
    r"(?<![A-Za-z])F\s*\(\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*\)\s*=\s*([+-−]?\d+(?:\.\d+)?)",
)

# chi2(df) = val / χ²(df) = val / χ²(df, N = 120) = val
CHI2_STAT_RE = re.compile(
    r"(?:χ²|χ2|chi[- ]?square(?:d)?|chi2|\\chi\^2)\s*(?:\(\s*(?:df\s*=\s*)?([0-9]+(?:\.[0-9]+)?)(?:\s*,\s*[nN]\s*=\s*(\d+))?\s*\))?\s*=\s*([+-−]?\d+(?:\.\d+)?)"
    r"(?:\s*,\s*df\s*=\s*([0-9]+(?:\.[0-9]+)?))?",
    re.I,
)

# z = val
Z_STAT_RE = re.compile(
    r"(?<![A-Za-z])[zZ](?:[- ]?score|[- ]?stat(?:istic)?)?\s*=\s*([+-−]?\d+(?:\.\d+)?)",
)

# r(df) = val or r = val
R_STAT_RE = re.compile(
    r"(?<![A-Za-z])(Pearson'?s?\s+)?r(?:\s*\(\s*([0-9]+)\s*\))?\s*=\s*([+-−]?\d*\.?\d+)"
    r"(?:\s*,\s*[nN]\s*=\s*(\d+))?",
    re.I,
)

STANDALONE_P_RE = re.compile(
    r"(?<![A-Za-z0-9_])[pP](?:\s*[- ]?value)?\s*(<=|>=|<|>|=|≤|≥)\s*([+-−]?[0-9]*\.?[0-9]+(?:[eE][+-]?\d+)?)",
)

# Confidence intervals: e.g. OR = 1.85 (95% CI: 1.12–3.05, p = 0.016) or mean difference = 3.2, 95% CI [1.1, 5.3]
NUM_TOK = r"[+-−]?(?:\d+(?:\.\d+)?|\.\d+)"
CI_SEP = r"(?:\s*(?:,|;|to|–|—|~)\s*|\s+-\s+|(?<=\d)-(?=[+-−]?\d))"

CI_PATTERN = re.compile(
    r"(?P<label>\b(?:a?OR|odds\s+ratio|a?HR|hazard\s+ratio|a?RR|risk\s+ratio|relative\s+risk|IRR|PR|"
    r"mean\s+diff(?:erence)?|MD|SMD|Cohen'?s?\s*d|Hedges'?\s*g|beta|β|slope|diff(?:erence)?|effect(?:\s+size)?|estimate|mean|r|Δ)\b)?"
    r"\s*(?:=|of|:)?\s*(?P<est>" + NUM_TOK + r")?\s*"
    r"[\(\[,;\s]*(?P<level>90|95|99)%\s*(?:CI|confidence\s+interval|CrI|credible\s+interval)s?\s*[:=,\s]*"
    r"[\[\(]?\s*(?P<low>" + NUM_TOK + r")" + CI_SEP + r"(?P<high>" + NUM_TOK + r")\s*[\]\)]?",
    re.I,
)

# Count / percentage: 12/50 (24.0%) or 12 of 50 (24%)
COUNT_PCT_RE = re.compile(
    r"(?<![\d.])(\d{1,6})\s*(?:/|of)\s*(\d{1,6})\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)",
    re.I,
)

# Mean +/- SD or Mean (SD = ...)
MEAN_SD_RE = re.compile(
    r"(?P<mean>[+-−]?\d+(?:\.\d+)?)\s*(?:±|\+/-)\s*(?P<sd>[+-−]?\d+(?:\.\d+)?)"
    r"|\bmean\s*(?:=|of|:)?\s*(?P<mean2>[+-−]?\d+(?:\.\d+)?)\s*\(\s*(?P<spread_type>SD|SE|SEM)\s*(?:=|:)?\s*(?P<sd2>[+-−]?\d+(?:\.\d+)?)\s*\)",
    re.I,
)

# Sample size N and subgroup n
TOTAL_N_RE = re.compile(
    r"\b(?:total\s+(?:of\s+|sample\s+(?:size\s+)?(?:of\s+|was\s+|=?\s*))?N?\s*=?\s*(\d{1,7})\s*"
    r"(?:participants?|patients?|subjects?|individuals?|samples?|cases?|mice|animals?|observations?|records?|students?|trials?|studies)?"
    r"|(?<![A-Za-z])N\s*=\s*(\d{1,7}))\b",
    re.I,
)

SUBGROUP_N_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9 _/-]{1,35}?)\s*(?:group|arm|cohort|condition|set|split|class)?\s*\(\s*n\s*=\s*(\d{1,7})\s*\)"
    r"|\bn_?(\d+)\s*=\s*(\d{1,7})\b",
    re.I,
)

ATTRITION_RE = re.compile(
    r"(\d{1,6})\s+(?:participants?|patients?|subjects?|samples?|cases?|individuals?)?\s*"
    r"(?:were\s+)?(?:excluded|dropped\s+out|lost\s+to\s+follow[- ]?up|withdrew|missing|removed|ineligible)",
    re.I,
)

RATIO_LABELS = {
    "or", "aor", "odds ratio", "adjusted odds ratio",
    "hr", "ahr", "hazard ratio", "adjusted hazard ratio",
    "rr", "arr", "risk ratio", "relative risk", "irr", "pr",
}


def normalize_op(op):
    if op == "≤":
        return "<="
    if op == "≥":
        return ">="
    return op


def find_trailing_p(text, start_pos, window=90):
    sub = text[start_pos:start_pos + window]
    m = PVAL_TAIL_RE.search(sub)
    if not m:
        return None, None, None, None
    if m.group(3):
        return ">", 0.05, m.group(3).strip(), sub[:m.end()]
    op = normalize_op(m.group(1))
    p_str = m.group(2).strip()
    p_val = parse_float(p_str)
    return op, p_val, p_str, sub[:m.end()]


def detect_sidedness_hint(text):
    low = text.lower()
    if re.search(r"\bone[- ]?(?:tailed|sided)\b", low):
        return "one_tailed"
    if re.search(r"\btwo[- ]?(?:tailed|sided)\b", low):
        return "two_tailed"
    return "unspecified"


def extract_stats_from_paragraph(para, stat_counter):
    text = para["text"]
    loc = {
        "source_id": para["source_id"],
        "section_id": para["section_id"],
        "paragraph_id": para["paragraph_id"],
        "page": para["page"],
        "line_start": para["line_start"],
        "line_end": para["line_end"],
    }
    test_stats = []
    cis = []
    sample_sizes = []
    count_pcts = []
    means_sds = []
    standalone_ps = []
    sidedness_para = detect_sidedness_hint(text)

    # Extract nearby N context
    n_matches = []
    for nm in TOTAL_N_RE.finditer(text):
        v = nm.group(1) or nm.group(2)
        if v:
            iv = int(v)
            if 2 <= iv <= 10_000_000:
                n_matches.append((nm.start(), iv, nm.group(0).strip()))

    # 1. t-statistics
    for m in T_STAT_RE.finditer(text):
        df_s = m.group(1) or m.group(2) or m.group(3) or m.group(5)
        val_s = m.group(4)
        val = parse_float(val_s)
        df1 = parse_float(df_s) if df_s else None
        if val is None:
            continue
        op, pv, ps, tail = find_trailing_p(text, m.end())
        # Avoid matching non-statistical variables like "t = 5 min" if neither df nor p is present
        if df1 is None and pv is None:
            continue
        stat_counter["test"] += 1
        quote = text[max(0, m.start() - 25):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        test_stats.append({
            "stat_id": f"TS-{stat_counter['test']:04d}",
            "type": "t",
            "value": val,
            "value_str": normalize_num_str(val_s),
            "value_decimals": count_decimal_places(val_s),
            "df1": df1,
            "df2": None,
            "n_context": n_matches[0][1] if n_matches else None,
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "p_decimals": count_decimal_places(ps) if ps else None,
            "sidedness_hint": detect_sidedness_hint(quote) if detect_sidedness_hint(quote) != "unspecified" else sidedness_para,
            "locator": loc,
            "quote": quote,
        })

    # 2. F-statistics
    for m in F_STAT_RE.finditer(text):
        df1 = parse_float(m.group(1))
        df2 = parse_float(m.group(2))
        val_s = m.group(3)
        val = parse_float(val_s)
        if val is None or df1 is None or df2 is None:
            continue
        op, pv, ps, tail = find_trailing_p(text, m.end())
        stat_counter["test"] += 1
        quote = text[max(0, m.start() - 25):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        test_stats.append({
            "stat_id": f"TS-{stat_counter['test']:04d}",
            "type": "F",
            "value": val,
            "value_str": normalize_num_str(val_s),
            "value_decimals": count_decimal_places(val_s),
            "df1": df1,
            "df2": df2,
            "n_context": n_matches[0][1] if n_matches else None,
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "p_decimals": count_decimal_places(ps) if ps else None,
            "sidedness_hint": "upper_tail",
            "locator": loc,
            "quote": quote,
        })

    # 3. chi2-statistics
    for m in CHI2_STAT_RE.finditer(text):
        df_s = m.group(1) or m.group(4)
        n_in = int(m.group(2)) if m.group(2) else None
        val_s = m.group(3)
        val = parse_float(val_s)
        df1 = parse_float(df_s) if df_s else None
        if val is None:
            continue
        op, pv, ps, tail = find_trailing_p(text, m.end())
        stat_counter["test"] += 1
        quote = text[max(0, m.start() - 25):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        test_stats.append({
            "stat_id": f"TS-{stat_counter['test']:04d}",
            "type": "chi2",
            "value": val,
            "value_str": normalize_num_str(val_s),
            "value_decimals": count_decimal_places(val_s),
            "df1": df1,
            "df2": None,
            "n_context": n_in or (n_matches[0][1] if n_matches else None),
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "p_decimals": count_decimal_places(ps) if ps else None,
            "sidedness_hint": "upper_tail",
            "locator": loc,
            "quote": quote,
        })

    # 4. z-statistics
    for m in Z_STAT_RE.finditer(text):
        val_s = m.group(1)
        val = parse_float(val_s)
        if val is None:
            continue
        op, pv, ps, tail = find_trailing_p(text, m.end())
        if pv is None:
            continue
        stat_counter["test"] += 1
        quote = text[max(0, m.start() - 25):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        test_stats.append({
            "stat_id": f"TS-{stat_counter['test']:04d}",
            "type": "z",
            "value": val,
            "value_str": normalize_num_str(val_s),
            "value_decimals": count_decimal_places(val_s),
            "df1": None,
            "df2": None,
            "n_context": n_matches[0][1] if n_matches else None,
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "p_decimals": count_decimal_places(ps) if ps else None,
            "sidedness_hint": detect_sidedness_hint(quote) if detect_sidedness_hint(quote) != "unspecified" else sidedness_para,
            "locator": loc,
            "quote": quote,
        })

    # 5. Pearson r
    for m in R_STAT_RE.finditer(text):
        prefix_ctx = text[max(0, m.start() - 25):m.start()].lower()
        if "spearman" in prefix_ctx or "kendall" in prefix_ctx or "r^2" in prefix_ctx or "r2" in prefix_ctx:
            continue
        df_s = m.group(2)
        val_s = m.group(3)
        n_s = m.group(4)
        val = parse_float(val_s)
        if val is None:
            continue
        op, pv, ps, tail = find_trailing_p(text, m.end())
        if df_s is None and n_s is None and pv is None:
            continue
        df1 = parse_float(df_s) if df_s else (float(int(n_s) - 2) if n_s and int(n_s) > 2 else None)
        n_ctx = int(n_s) if n_s else (int(df1 + 2) if df1 is not None else (n_matches[0][1] if n_matches else None))
        stat_counter["test"] += 1
        quote = text[max(0, m.start() - 25):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        test_stats.append({
            "stat_id": f"TS-{stat_counter['test']:04d}",
            "type": "r",
            "value": val,
            "value_str": normalize_num_str(val_s),
            "value_decimals": count_decimal_places(val_s),
            "df1": df1,
            "df2": None,
            "n_context": n_ctx,
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "p_decimals": count_decimal_places(ps) if ps else None,
            "sidedness_hint": detect_sidedness_hint(quote) if detect_sidedness_hint(quote) != "unspecified" else sidedness_para,
            "locator": loc,
            "quote": quote,
        })

    # 6. Standalone p-values (for formatting checks like p = 0.000, impossible p, multiplicity count)
    for m in STANDALONE_P_RE.finditer(text):
        op = normalize_op(m.group(1))
        ps = m.group(2).strip()
        pv = parse_float(ps)
        if pv is None:
            continue
        quote = text[max(0, m.start() - 30):min(len(text), m.end() + 30)].strip()
        standalone_ps.append({
            "operator": op,
            "p_value": pv,
            "p_str": normalize_num_str(ps),
            "locator": loc,
            "quote": quote,
        })

    # 7. Confidence intervals
    for m in CI_PATTERN.finditer(text):
        label = normalize_ws(m.group("label") or "").lower()
        est_s = m.group("est")
        low_s = m.group("low")
        high_s = m.group("high")
        level = int(m.group("level"))
        low = parse_float(low_s)
        high = parse_float(high_s)
        est = parse_float(est_s) if est_s else None
        if low is None or high is None:
            continue
        # If est wasn't captured directly, inspect preceding prose (allowing verbs like 'was' and short units like 'mmHg' or 'points')
        if est is None or not label:
            pre = text[max(0, m.start() - 75):m.start()]
            ml = re.search(
                r"\b(a?OR|adjusted\s+odds\s+ratio|odds\s+ratio|a?HR|adjusted\s+hazard\s+ratio|hazard\s+ratio|"
                r"a?RR|risk\s+ratio|relative\s+risk|IRR|PR|"
                r"mean\s+diff(?:erence)?|MD|SMD|Cohen'?s?\s*d|Hedges'?\s*g|beta|β|slope|diff(?:erence)?|effect(?:\s+size)?|estimate|mean)\b"
                r"\s*(?:was|is|=|of|:)?\s*(" + NUM_TOK + r")?(?:\s+[A-Za-z/%μ]+){0,2}\s*[\(\[,;\s]*$",
                pre,
                re.I,
            )
            if ml:
                if not label:
                    label = normalize_ws(ml.group(1)).lower()
                if est is None and ml.group(2):
                    est = parse_float(ml.group(2))
        scale = "ratio" if label in RATIO_LABELS else "linear"
        op, pv, ps, tail = find_trailing_p(text, m.end(), window=65)
        stat_counter["ci"] += 1
        quote = text[max(0, m.start() - 30):min(len(text), m.end() + (len(tail) if tail else 25))].strip()
        cis.append({
            "ci_id": f"CI-{stat_counter['ci']:04d}",
            "label": label or "generic",
            "scale": scale,
            "estimate": est,
            "ci_level": level,
            "ci_low": low,
            "ci_high": high,
            "low_decimals": count_decimal_places(low_s),
            "high_decimals": count_decimal_places(high_s),
            "p_operator": op,
            "p_value": pv,
            "p_str": ps,
            "bootstrap_hint": bool(re.search(r"bootstrap|percentile|bca|profile|exact|bayesian|credible|cri", text[max(0, m.start() - 80):min(len(text), m.end() + 80)], re.I)),
            "locator": loc,
            "quote": quote,
        })

    # 8. Count / percentage pairs
    for m in COUNT_PCT_RE.finditer(text):
        k = int(m.group(1))
        n_denom = int(m.group(2))
        pct_s = m.group(3)
        pct = parse_float(pct_s)
        if n_denom > 0 and pct is not None:
            stat_counter["cnt"] += 1
            count_pcts.append({
                "cnt_id": f"CP-{stat_counter['cnt']:04d}",
                "k": k,
                "n": n_denom,
                "reported_pct": pct,
                "pct_decimals": count_decimal_places(pct_s),
                "locator": loc,
                "quote": text[max(0, m.start() - 20):min(len(text), m.end() + 20)].strip(),
            })

    # 9. Mean +/- SD
    is_int_scale = bool(re.search(r"\b(likert|\d+[- ]point\s+scale|integer\s+score|item\s+score|count\s+of)\b", text, re.I))
    for m in MEAN_SD_RE.finditer(text):
        mean_s = m.group("mean") or m.group("mean2")
        sd_s = m.group("sd") or m.group("sd2")
        spread_type = (m.group("spread_type") or "SD_or_SE").upper()
        mv = parse_float(mean_s)
        sdv = parse_float(sd_s)
        if mv is not None and sdv is not None:
            means_sds.append({
                "mean": mv,
                "mean_str": normalize_num_str(mean_s),
                "mean_decimals": count_decimal_places(mean_s),
                "spread": sdv,
                "spread_type": spread_type,
                "n_context": n_matches[0][1] if n_matches else None,
                "integer_scale_hint": is_int_scale,
                "locator": loc,
                "quote": text[max(0, m.start() - 25):min(len(text), m.end() + 25)].strip(),
            })

    # 10. Sample size & subgroup breakdown per paragraph
    subgroups = []
    for sm in SUBGROUP_N_RE.finditer(text):
        if sm.group(1) and sm.group(2):
            lbl = normalize_ws(sm.group(1))
            # Skip generic phrases like "total (n=100)" or "overall (n=100)"
            if re.search(r"\b(total|overall|all|combined|entire|full)\b", lbl, re.I):
                continue
            subgroups.append({"label": lbl, "n": int(sm.group(2))})
        elif sm.group(3) and sm.group(4):
            subgroups.append({"label": f"group_{sm.group(3)}", "n": int(sm.group(4))})

    attritions = [int(am.group(1)) for am in ATTRITION_RE.finditer(text)]
    if n_matches or subgroups or attritions:
        sample_sizes.append({
            "total_n_candidates": [{"value": v, "raw": raw} for _, v, raw in n_matches],
            "subgroups": subgroups,
            "attrition_counts": attritions,
            "mentions_exclusion_or_dropout": bool(re.search(r"exclud|drop[- ]?out|lost\s+to\s+follow|withdr|attrition|missing|incomplete", text, re.I)),
            "locator": loc,
            "quote": text[:280],
        })

    return test_stats, cis, sample_sizes, count_pcts, means_sds, standalone_ps


DESIGN_REGEXES = {
    "rct": [
        r"\brandomi[sz]ed\s+controlled\s+trial\b", r"\bRCT\b", r"\brandomly\s+assigned\b",
        r"\brandomi[sz]ed\s+to\s+receive\b", r"\bdouble[- ]blind(?:ed)?\b", r"\b随机对照试验\b",
    ],
    "observational_cohort": [
        r"\b(?:prospective|retrospective)\s+cohort\b", r"\bcohort\s+study\b",
        r"\blongitudinal\s+(?:cohort|observational)\b", r"\b队列研究\b",
    ],
    "case_control": [
        r"\bcase[- ]control\s+study\b", r"\bmatched\s+cases?\s+and\s+controls?\b", r"\b病例对照\b",
    ],
    "cross_sectional": [
        r"\bcross[- ]sectional\s+(?:study|survey|analysis|design)\b", r"\b横断面研究\b",
    ],
    "meta_analysis": [
        r"\bmeta[- ]analysis\b", r"\bsystematic\s+review\b", r"\bPRISMA\b", r"\bI\^?2\s*=", r"\b荟萃分析\b",
    ],
    "experimental_lab": [
        r"\b(?:mice|rats|zebrafish|in\s+vitro|in\s+vivo|cell\s+lines?|biological\s+replicates?)\b",
        r"\bARRIVE\b", r"\b动物实验\b",
    ],
    "ml_benchmark": [
        r"\b(?:train(?:ing)?[- /]+(?:val(?:idation)?[- /]+)?test\s+split|cross[- ]validation|k[- ]fold|AUROC|F1[- ]score|benchmark\s+dataset|neural\s+network|random\s+forest|XGBoost|transformer)\b",
        r"\b训练集\b", r"\b测试集\b",
    ],
    "quasi_experimental": [
        r"\bdifference[- ]in[- ]differences\b", r"\bregression\s+discontinuity\b",
        r"\binstrumental\s+variable\b", r"\bpropensity\s+score\b", r"\bquasi[- ]experimental\b",
    ],
}

METHOD_SIGNAL_REGEXES = {
    "randomization": [r"\brandomi[sz](?:ed|ation|ing)\b", r"\brandom\s+(?:sequence|allocation|number)\b", r"\b随机分组\b"],
    "allocation_concealment": [r"\ballocation\s+concealment\b", r"\bsealed\s+opaque\s+envelopes?\b", r"\bcentral\s+randomi[sz]ation\b", r"\b分配隐藏\b"],
    "blinding": [r"\b(?:double|single|triple)[- ]blind(?:ed|ing)?\b", r"\bmasked\s+assess", r"\bopen[- ]label\b", r"\b盲法\b"],
    "control_group": [r"\bcontrol\s+(?:group|arm|condition)\b", r"\bplacebo\b", r"\bbaseline\s+model\b", r"\bcomparator\b", r"\b对照组\b"],
    "primary_outcome": [r"\bprimary\s+(?:outcome|endpoint)\b", r"\bprespecified\b", r"\bpre[- ]registered\b", r"\b主要终点\b", r"\b主要结局\b"],
    "registration_ethics": [r"\bNCT\d{6,}\b", r"\bPROSPERO\b", r"\bISRCTN\b", r"\bIRB\b", r"\bethics?\s+(?:committee|approval)\b", r"\binformed\s+consent\b", r"\b伦理审查\b"],
    "variable_definitions": [r"\bdefined\s+as\b", r"\bmeasured\s+(?:by|using|with)\b", r"\bcovariates?\b", r"\boperationali[sz]ed\b", r"\bcutoff|threshold\b", r"\b变量定义\b"],
    "missing_data_handling": [r"\bmissing\s+(?:data|values?)\b", r"\bmultiple\s+imputation\b", r"\bMICE\b", r"\bcomplete[- ]case\b", r"\bintention[- ]to[- ]treat\b", r"\bITT\b", r"\bper[- ]protocol\b", r"\b缺失值\b"],
    "power_sample_size": [r"\b(?:sample\s+size\s+(?:calculation|estimation|justification)|power\s+(?:calculation|analysis)|G\*Power|(?:80|85|90|95)%\s+power|power\s+of\s+(?:0\.\d+|\d+%))\b", r"\b样本量估算\b", r"\b检验效能\b"],
    "normality_assumptions": [r"\b(?:Shapiro[- ]Wilk|Kolmogorov[- ]Smirnov|Q-Q\s+plot|Levene'?s?|Bartlett'?s?|homoscedastic|proportional\s+hazards|Schoenfeld|non[- ]?parametric|Mann[- ]Whitney|Wilcoxon|Kruskal[- ]Wallis|Welch'?s?)\b", r"\b正态性检验\b", r"\b方差齐性\b"],
    "independence_clustering": [r"\b(?:mixed[- ]effects?|linear\s+mixed|GLMM|LMM|GEE|generalized\s+estimating|cluster[- ]robust|repeated[- ]measures?|paired\s+t[- ]test|Greenhouse[- ]Geisser|hierarchical\s+model|random\s+intercept)\b", r"\b重复测量\b", r"\b混合效应\b"],
    "multiplicity_correction": [r"\b(?:Bonferroni|Holm|Benjamini[- ]Hochberg|FDR|false\s+discovery\s+rate|Tukey|Sidak|Šidák|Hochberg|Dunnett|multiple[- ]?(?:testing|comparison)s?\s+(?:correction|adjustment))\b", r"\b多重比较\b"],
    "sensitivity_analysis": [r"\bsensitivity\s+analys(?:is|es)\b", r"\brobustness\s+check\b", r"\bE[- ]value\b", r"\b敏感性分析\b"],
    "effect_size_reporting": [r"\b(?:Cohen'?s?\s*d|Hedges'?\s*g|eta[- ]?squared|η²|odds\s+ratio|hazard\s+ratio|risk\s+ratio|95%\s*CI|confidence\s+interval|effect\s+size|R\^?2|R²)\b", r"\b效应量\b", r"\b置信区间\b"],
    "statistical_software": [r"\b(?:R\s+(?:version\s+)?\d+\.\d+|Python\s+\d+\.\d+|SPSS|Stata|SAS|GraphPad\s+Prism|JASP|jamovi|scipy|statsmodels|lme4|scikit[- ]learn)\b"],
    "reporting_guideline": [r"\b(?:CONSORT|STROBE|PRISMA|ARRIVE|TRIPOD|STARD|SPIRIT|CHEERS|CARE)\b"],
    "data_code_availability": [r"\b(?:data\s+availability|code\s+availability|github\.com|zenodo|osf\.io|openly\s+available|upon\s+reasonable\s+request)\b", r"\b数据可用性\b"],
    "ml_split_hygiene": [r"\b(?:strictly\s+within\s+(?:each\s+)?training\s+fold|fit\s+only\s+on\s+(?:the\s+)?training|held[- ]out\s+test\s+set|nested\s+cross[- ]validation|patient[- ]level\s+split|group[- ]level\s+split|prevent(?:ing)?\s+data\s+leakage)\b"],
    "ml_leakage_red_flags": [
        r"\b(?:normali[sz]ed|standardi[sz]ed|imputed|SMOTE|oversampl(?:ed|ing)|feature\s+selection|PCA)\b[^.\n]{0,80}\b(?:entire|whole|full|complete)\s+dataset\b[^.\n]{0,60}\b(?:before|prior\s+to)\s+(?:the\s+)?(?:train|split|cross[- ]validation)",
        r"\b(?:before|prior\s+to)\s+(?:splitting|train[- /]test\s+split)[^.\n]{0,80}\b(?:normali[sz]ed|standardi[sz]ed|imputed|SMOTE|feature\s+selection)\b",
        r"\b(?:evaluated|tested)\s+on\s+the\s+(?:same\s+)?training\s+(?:set|data)\b",
    ],
    "causal_claim_signals": [
        r"\b(?:proves?\s+that|proved\s+that|demonstrates?\s+a\s+causal\s+effect|causes?\s+(?:a\s+|an\s+)?(?:significant\s+)?(?:increase|decrease|reduction|improvement)|causally\s+leads?\s+to)\b",
        r"\b证明了.{0,15}因果\b",
    ],
    "equivalence_overclaim_signals": [
        r"\b(?:no\s+difference\s+exists?|proves?\s+(?:equivalence|no\s+effect|equality)|confirms?\s+the\s+null|identical\s+between\s+groups)\b[^.\n]{0,60}\bp\s*(?:>|>=|=)\s*0\.[0-9]+",
        r"\bp\s*(?:>|>=|=)\s*0\.[0-9]+[^.\n]{0,60}\b(?:proves?\s+(?:no\s+effect|equivalence|equality)|confirms?\s+the\s+null)\b",
    ],
    "repeated_measures_context": [
        r"\b(?:longitudinal|repeated\s+measurements?|timepoints?|follow[- ]?up\s+visits?|baseline\s+and\s+\d+[- ]?(?:week|month)|clustered\s+within|nested\s+within|multiple\s+cells\s+per\s+animal|technical\s+replicates?)\b",
    ],
    "confounding_control": [
        r"\b(?:multivariable|multivariate|adjusted\s+for|confound(?:er|ing)|propensity\s+score|DAG|directed\s+acyclic\s+graph|stratified\s+by|matching)\b",
    ],
}

IN_TEXT_CITE_RE = re.compile(
    r"\[(\d{1,3}(?:\s*[-–,]\s*\d{1,3})*)\]|\(([A-Z][A-Za-z-]+(?:\s+et\s+al\.?)?,\s*(?:19|20)\d{2}[a-z]?)\)"
)


def scan_signals(paragraphs, sections):
    design_hits = defaultdict(list)
    method_hits = defaultdict(list)
    citations = []

    for p in paragraphs:
        txt = p["text"]
        loc = {
            "source_id": p["source_id"],
            "section_id": p["section_id"],
            "paragraph_id": p["paragraph_id"],
            "page": p["page"],
            "line_start": p["line_start"],
        }
        for dkey, pats in DESIGN_REGEXES.items():
            for pat in pats:
                m = re.search(pat, txt, re.I)
                if m:
                    snippet = txt[max(0, m.start() - 40):min(len(txt), m.end() + 60)].strip()
                    design_hits[dkey].append({"match": m.group(0), "locator": loc, "quote": snippet})
                    break
        for mkey, pats in METHOD_SIGNAL_REGEXES.items():
            for pat in pats:
                m = re.search(pat, txt, re.I)
                if m:
                    snippet = txt[max(0, m.start() - 40):min(len(txt), m.end() + 80)].strip()
                    method_hits[mkey].append({"match": m.group(0), "locator": loc, "quote": snippet})
                    break
        for cm in IN_TEXT_CITE_RE.finditer(txt):
            token = cm.group(0)
            citations.append({
                "token": token,
                "locator": loc,
                "quote": txt[max(0, cm.start() - 25):min(len(txt), cm.end() + 25)].strip(),
            })

    has_references_section = any(
        re.search(r"\b(references?|bibliography|参考文献)\b", s["title"], re.I)
        for s in sections
    )

    # Determine primary study design strictly from textual hits
    priority = [
        "meta_analysis", "rct", "ml_benchmark", "quasi_experimental",
        "observational_cohort", "case_control", "cross_sectional", "experimental_lab",
    ]
    ranked = sorted(
        [(k, len(v)) for k, v in design_hits.items() if v],
        key=lambda kv: (-kv[1], priority.index(kv[0]) if kv[0] in priority else 99),
    )
    primary_design = ranked[0][0] if ranked else "general_empirical"
    secondary_designs = [k for k, _ in ranked[1:]]

    return {
        "primary_design": primary_design,
        "secondary_designs": secondary_designs,
        "design_evidence": dict(design_hits),
        "method_signals": dict(method_hits),
        "citation_count": len(citations),
        "citations_sample": citations[:60],
        "has_references_section": has_references_section,
    }


def parse_output_contract(case_data):
    """Parse flexible Harbor output_contract structures into normalized key requirements."""
    raw = case_data.get("output_contract")
    required_keys = []
    key_specs = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                required_keys.append(item)
                key_specs[item] = {"type": "any", "description": ""}
            elif isinstance(item, dict) and item.get("name"):
                k = str(item["name"])
                required_keys.append(k)
                key_specs[k] = item
    elif isinstance(raw, dict):
        if isinstance(raw.get("required_fields"), list):
            for k in raw["required_fields"]:
                if isinstance(k, str):
                    required_keys.append(k)
                    key_specs[k] = {"type": "any", "description": ""}
        if isinstance(raw.get("required"), list):
            for k in raw["required"]:
                if isinstance(k, str) and k not in required_keys:
                    required_keys.append(k)
                    key_specs[k] = {"type": "any", "description": ""}
        props = raw.get("properties") or raw.get("fields") or raw.get("schema")
        if isinstance(props, dict):
            for k, v in props.items():
                if k not in required_keys and (not raw.get("required") or k in raw.get("required", [])):
                    required_keys.append(k)
                key_specs[k] = v if isinstance(v, dict) else {"description": str(v)}
        if not required_keys:
            # Treat top-level keys of dict (excluding meta keys) as contract fields
            meta = {"version", "format", "path", "description", "notes"}
            for k, v in raw.items():
                if k not in meta:
                    required_keys.append(k)
                    key_specs[k] = v if isinstance(v, dict) else {"description": str(v)}
    return {
        "raw": raw,
        "required_keys": required_keys,
        "key_specs": key_specs,
    }


def extract_task_facets(task_text, case_data):
    facets = []
    if task_text:
        for line in task_text.splitlines():
            s = line.strip()
            if re.match(r"^([-*]|\d+\.)\s+", s) and len(s) >= 8:
                facets.append(s)
    if isinstance(case_data.get("review_facets"), list):
        facets.extend([str(x) for x in case_data["review_facets"]])
    if isinstance(case_data.get("facets"), list):
        facets.extend([str(x) for x in case_data["facets"]])
    return facets[:40]


def ingest_file(abs_path, rel_path, source_id, backends, max_bytes):
    ext = os.path.splitext(abs_path)[1].lower()
    size = os.path.getsize(abs_path)
    src_meta = {
        "source_id": source_id,
        "rel_path": rel_path.replace("\\", "/"),
        "ext": ext,
        "size_bytes": size,
        "sha256_prefix": sha256_prefix(abs_path),
        "backend": "stdlib",
        "page_count": None,
        "line_count": 0,
        "char_count": 0,
        "status": "ok",
        "warnings": [],
    }
    sections = []
    paragraphs = []
    tables = []
    tabular_summary = None

    if size == 0:
        src_meta["status"] = "unreadable"
        src_meta["warnings"].append("[UNREADABLE] File is empty (0 bytes).")
        return src_meta, sections, paragraphs, tables, tabular_summary

    if size > max_bytes:
        src_meta["status"] = "partial"
        src_meta["warnings"].append(f"[UNREADABLE] File exceeds {max_bytes} byte safety limit; truncated read.")

    if ext == ".pdf":
        pages, backend, status, warns = extract_pdf_pages(abs_path, backends)
        src_meta["backend"] = backend
        src_meta["page_count"] = len(pages)
        src_meta["status"] = status
        src_meta["warnings"].extend(warns)
        sec_idx = 0
        para_idx = 0
        t_idx = 0
        total_lines = 0
        total_chars = 0
        for pg in pages:
            pno = pg["page"]
            ptxt = pg["text"] or ""
            total_lines += len(ptxt.splitlines())
            total_chars += len(ptxt)
            secs, paras, sec_idx, para_idx = segment_text_blocks(
                ptxt, source_id, page=pno, base_sec_idx=sec_idx, base_para_idx=para_idx
            )
            sections.extend(secs)
            paragraphs.extend(paras)
            for raw_t in pg.get("tables", []):
                t_idx += 1
                tables.append({
                    "table_id": f"{source_id}:T{t_idx}",
                    "source_id": source_id,
                    "caption": f"PDF Table on page {pno}",
                    "page": pno,
                    "line_start": 1,
                    "line_end": len(raw_t),
                    "headers": raw_t[0],
                    "rows": raw_t[1:],
                    "raw_text": "\n".join(" | ".join(r) for r in raw_t),
                })
        src_meta["line_count"] = total_lines
        src_meta["char_count"] = total_chars
        return src_meta, sections, paragraphs, tables, tabular_summary

    if ext == ".docx":
        paras_raw, tbls_raw, status, warns = extract_docx(abs_path)
        src_meta["backend"] = "stdlib_zipfile_xml"
        src_meta["status"] = status
        src_meta["warnings"].extend(warns)
        joined = "\n\n".join(paras_raw)
        secs, paras, _, _ = segment_text_blocks(joined, source_id, page=None)
        sections.extend(secs)
        paragraphs.extend(paras)
        for idx, rows in enumerate(tbls_raw, start=1):
            tables.append({
                "table_id": f"{source_id}:T{idx}",
                "source_id": source_id,
                "caption": f"DOCX Table {idx}",
                "page": None,
                "line_start": 1,
                "line_end": len(rows),
                "headers": rows[0],
                "rows": rows[1:],
                "raw_text": "\n".join(" | ".join(r) for r in rows),
            })
        src_meta["line_count"] = len(paras_raw)
        src_meta["char_count"] = len(joined)
        return src_meta, sections, paragraphs, tables, tabular_summary

    if ext in {".csv", ".tsv"}:
        delim = "\t" if ext == ".tsv" else ","
        tabular_summary, csv_tables = parse_csv_summary(abs_path, source_id, delimiter=delim)
        src_meta["backend"] = "stdlib_csv"
        src_meta["line_count"] = tabular_summary["row_count"] + 1
        src_meta["char_count"] = size
        src_meta["warnings"].extend(tabular_summary["warnings"])
        if tabular_summary["warnings"]:
            src_meta["status"] = "partial"
        tables.extend(csv_tables)
        return src_meta, sections, paragraphs, tables, tabular_summary

    # Plain / structured text formats
    try:
        with open(abs_path, "rb") as f:
            raw_bytes = f.read(max_bytes)
        if b"\x00" in raw_bytes[:4096]:
            src_meta["status"] = "unreadable"
            src_meta["warnings"].append("[UNREADABLE] Binary content detected in non-PDF/DOCX file.")
            return src_meta, sections, paragraphs, tables, tabular_summary
        text = raw_bytes.decode("utf-8", errors="replace")
    except OSError as exc:
        src_meta["status"] = "unreadable"
        src_meta["warnings"].append(f"[UNREADABLE] Failed to read file: {exc}")
        return src_meta, sections, paragraphs, tables, tabular_summary

    src_meta["warnings"].extend(detect_garble_warnings(text))
    if ext == ".tex":
        src_meta["backend"] = "stdlib_latex"
        lines = text.splitlines()
        tables.extend(parse_latex_tables(lines, source_id))
        cleaned = strip_latex_light(text)
    elif ext in {".html", ".htm"}:
        src_meta["backend"] = "stdlib_html"
        cleaned = strip_html_light(text)
    elif ext == ".json":
        src_meta["backend"] = "stdlib_json"
        try:
            obj = json.loads(text)
            cleaned = json.dumps(obj, ensure_ascii=False, indent=2)
        except Exception:
            cleaned = text
            src_meta["warnings"].append("Malformed JSON file; indexed as raw text.")
    else:
        src_meta["backend"] = "stdlib_text"
        lines = text.splitlines()
        tables.extend(parse_markdown_tables(lines, source_id))
        cleaned = text

    skip_ranges = [(t["line_start"], t["line_end"]) for t in tables if t.get("line_start") and t.get("line_end")]
    secs, paras, _, _ = segment_text_blocks(cleaned, source_id, page=None, skip_line_ranges=skip_ranges)
    sections.extend(secs)
    paragraphs.extend(paras)
    src_meta["line_count"] = len(text.splitlines())
    src_meta["char_count"] = len(text)
    if any("[UNREADABLE]" in w for w in src_meta["warnings"]):
        src_meta["status"] = "partial"
    return src_meta, sections, paragraphs, tables, tabular_summary


def main():
    ap = argparse.ArgumentParser(
        description="Extract structured manuscript index and statistical primitives from /input."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for stat_index.json and case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--max-file-mb", type=float, default=25.0, help="Max per-file read limit in MB for text files.")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    backends = detect_backends()

    case_json_path = args.case_json or os.path.join(args.input_dir, "case.json")
    task_md_path = args.task_md or os.path.join(args.input_dir, "task.md")

    case_data = {}
    case_warnings = []
    if os.path.isfile(case_json_path):
        try:
            with open(case_json_path, "r", encoding="utf-8") as f:
                case_data = json.load(f)
        except Exception as exc:
            case_warnings.append(f"[UNREADABLE] Failed to parse case.json: {exc}")
    else:
        case_warnings.append("case.json not found at expected path; running in standalone manuscript mode.")

    task_text = ""
    if os.path.isfile(task_md_path):
        try:
            with open(task_md_path, "r", encoding="utf-8", errors="replace") as f:
                task_text = f.read()
        except Exception as exc:
            case_warnings.append(f"[UNREADABLE] Failed to read task.md: {exc}")

    case_id = str(case_data.get("case_id", "")) if case_data.get("case_id") is not None else ""
    if not case_id:
        case_id = "[MISSING_CASE_ID]"
        case_warnings.append("case_id missing in case.json.")

    output_contract = parse_output_contract(case_data)
    task_facets = extract_task_facets(task_text, case_data)

    # Discover all source materials under input-dir
    discovered = []
    if os.path.isdir(args.input_dir):
        for root, dirs, files in os.walk(args.input_dir):
            dirs.sort()
            for fn in sorted(files):
                if fn.lower() in IGNORED_BASENAMES:
                    continue
                abs_p = os.path.join(root, fn)
                rel_p = os.path.relpath(abs_p, args.input_dir).replace("\\", "/")
                if os.path.abspath(abs_p) in {os.path.abspath(case_json_path), os.path.abspath(task_md_path)}:
                    continue
                ext = os.path.splitext(fn)[1].lower()
                discovered.append((abs_p, rel_p, ext))
    else:
        case_warnings.append(f"[UNREADABLE] Input directory does not exist: {args.input_dir}")

    sources = []
    all_sections = []
    all_paragraphs = []
    all_tables = []
    tabular_datasets = []
    max_bytes = int(args.max_file_mb * 1024 * 1024)

    for idx, (abs_p, rel_p, ext) in enumerate(discovered, start=1):
        source_id = f"SRC{idx}"
        if ext in SUPPORTED_TEXT_EXTS or ext in SUPPORTED_RICH_EXTS or ext == "":
            src_meta, secs, paras, tbls, tab_sum = ingest_file(abs_p, rel_p, source_id, backends, max_bytes)
            sources.append(src_meta)
            all_sections.extend(secs)
            all_paragraphs.extend(paras)
            all_tables.extend(tbls)
            if tab_sum is not None:
                tabular_datasets.append(tab_sum)
        else:
            sources.append({
                "source_id": source_id,
                "rel_path": rel_p,
                "ext": ext,
                "size_bytes": os.path.getsize(abs_p),
                "sha256_prefix": sha256_prefix(abs_p),
                "backend": "unsupported",
                "page_count": None,
                "line_count": 0,
                "char_count": 0,
                "status": "unreadable",
                "warnings": [f"[UNREADABLE] Unsupported binary/asset extension '{ext}' skipped by text extractor."],
            })

    # Fallback: if case.json embeds inline manuscript text (e.g., manuscript_text / source_text) and no files were found
    if not all_paragraphs and isinstance(case_data, dict):
        for inline_key in ("manuscript_text", "paper_text", "source_text", "document_text", "text", "content"):
            val = case_data.get(inline_key)
            if isinstance(val, str) and len(val.strip()) > 40:
                src_id = "SRC_INLINE"
                secs, paras, _, _ = segment_text_blocks(val, src_id, page=None)
                sources.append({
                    "source_id": src_id,
                    "rel_path": f"case.json#{inline_key}",
                    "ext": ".json",
                    "size_bytes": len(val.encode("utf-8")),
                    "sha256_prefix": hashlib.sha256(val.encode("utf-8")).hexdigest()[:12],
                    "backend": "case_json_inline",
                    "page_count": None,
                    "line_count": len(val.splitlines()),
                    "char_count": len(val),
                    "status": "ok",
                    "warnings": [],
                })
                all_sections.extend(secs)
                all_paragraphs.extend(paras)
                break

    # Extract statistical primitives from every paragraph and table raw text
    stat_counter = {"test": 0, "ci": 0, "cnt": 0}
    all_test_stats = []
    all_cis = []
    all_sample_sizes = []
    all_count_pcts = []
    all_means_sds = []
    all_standalone_ps = []

    for para in all_paragraphs:
        ts, ci, ss, cp, ms, sp = extract_stats_from_paragraph(para, stat_counter)
        all_test_stats.extend(ts)
        all_cis.extend(ci)
        all_sample_sizes.extend(ss)
        all_count_pcts.extend(cp)
        all_means_sds.extend(ms)
        all_standalone_ps.extend(sp)

    # Also extract count/percentages and test stats row-by-row from tables (prevents cross-row p-value bleed)
    for tbl in all_tables:
        rows = tbl.get("rows") or []
        base_line = tbl.get("line_start", 1)
        if not rows and tbl.get("raw_text"):
            rows = [[tbl["raw_text"]]]
        for r_idx, row in enumerate(rows):
            row_txt = normalize_ws(" | ".join(str(c) for c in row))
            if not row_txt:
                continue
            pseudo_para = {
                "source_id": tbl["source_id"],
                "section_id": tbl["table_id"],
                "paragraph_id": tbl["table_id"],
                "page": tbl.get("page"),
                "line_start": base_line + r_idx + 1,
                "line_end": base_line + r_idx + 1,
                "text": row_txt,
            }
            ts, ci, ss, cp, ms, sp = extract_stats_from_paragraph(pseudo_para, stat_counter)
            for item in ts + ci + ss + cp + ms + sp:
                item["locator"]["table_id"] = tbl["table_id"]
            all_test_stats.extend(ts)
            all_cis.extend(ci)
            all_sample_sizes.extend(ss)
            all_count_pcts.extend(cp)
            all_means_sds.extend(ms)
            all_standalone_ps.extend(sp)

    signals = scan_signals(all_paragraphs, all_sections)

    readable_count = sum(1 for s in sources if s["status"] in {"ok", "partial"})
    unreadable_count = sum(1 for s in sources if s["status"] == "unreadable")
    all_warnings = list(case_warnings)
    for s in sources:
        for w in s["warnings"]:
            all_warnings.append(f"{s['source_id']} ({s['rel_path']}): {w}")

    if not sources or (readable_count == 0 and not all_paragraphs):
        extraction_health = "empty_or_unreadable"
    elif unreadable_count > 0 or any("[UNREADABLE]" in w for w in all_warnings):
        extraction_health = "partial"
    else:
        extraction_health = "ok"

    stat_index = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "extraction_health": extraction_health,
        "available_backends": backends,
        "warnings": all_warnings,
        "sources": sources,
        "sections": all_sections,
        "paragraphs": all_paragraphs,
        "tables": all_tables,
        "tabular_datasets": tabular_datasets,
        "extracted_statistics": {
            "test_statistics": all_test_stats,
            "confidence_intervals": all_cis,
            "sample_sizes": all_sample_sizes,
            "count_percentages": all_count_pcts,
            "means_sds": all_means_sds,
            "standalone_p_values": all_standalone_ps,
        },
        "design_and_method_signals": signals,
        "counts": {
            "sources": len(sources),
            "sections": len(all_sections),
            "paragraphs": len(all_paragraphs),
            "tables": len(all_tables),
            "test_statistics": len(all_test_stats),
            "confidence_intervals": len(all_cis),
            "sample_size_blocks": len(all_sample_sizes),
            "count_percentages": len(all_count_pcts),
            "means_sds": len(all_means_sds),
            "standalone_p_values": len(all_standalone_ps),
        },
    }

    case_brief = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "case_json_present": os.path.isfile(case_json_path),
        "task_md_present": os.path.isfile(task_md_path),
        "output_contract": output_contract,
        "task_facets": task_facets,
        "task_excerpt": task_text[:2000],
        "detected_study_design": signals["primary_design"],
        "secondary_designs": signals["secondary_designs"],
        "extraction_health": extraction_health,
        "sources_summary": [
            {
                "source_id": s["source_id"],
                "rel_path": s["rel_path"],
                "status": s["status"],
                "backend": s["backend"],
                "page_count": s["page_count"],
                "line_count": s["line_count"],
                "warnings": s["warnings"],
            }
            for s in sources
        ],
        "counts": stat_index["counts"],
        "warnings": all_warnings,
    }

    index_path = os.path.join(args.work_dir, "stat_index.json")
    brief_path = os.path.join(args.work_dir, "case_brief.json")
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(stat_index, f, ensure_ascii=False, indent=2)
        f.write("\n")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(case_brief, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(
        f"[stat_intake_extract] case_id={case_id} health={extraction_health} "
        f"design={signals['primary_design']} sources={len(sources)} "
        f"paragraphs={len(all_paragraphs)} tables={len(all_tables)} "
        f"test_stats={len(all_test_stats)} cis={len(all_cis)} count_pcts={len(all_count_pcts)}"
    )
    if all_warnings:
        print(f"[stat_intake_extract] warnings={len(all_warnings)}")


if __name__ == "__main__":
    main()
