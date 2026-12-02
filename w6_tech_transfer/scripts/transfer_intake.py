#!/usr/bin/env python3
"""Stage 1: Source Ingestion, Fact-Ledger Extraction & Anomaly Preflight.

Reads actual Harbor inputs (/input/case.json, /input/task.md, and all source
documents under /input/), assigns deterministic locators to every source block,
extracts quantitative metrics, units, baselines, sample sizes, qualifiers,
figure/table refs, citations, acronyms, formulas, and epistemic ceilings, and
detects source anomalies (missing citations, internal contradictions,
confidential/unpublished markers, length-vs-genre conflicts, garbled text).

Stdlib-first with graceful multi-backend fallbacks for PDF and DOCX files.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RESOURCES_DIR = SCRIPT_DIR.parent / "resources"

IGNORED_FILENAMES = {
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
}

TEXT_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".tex", ".rst", ".csv", ".tsv",
    ".json", ".jsonl", ".html", ".htm", ".xml", ".bib", ".ris", ".yaml", ".yml",
}

COMMON_UPPER_STOPWORDS = {
    "A", "I", "IN", "ON", "TO", "OF", "IS", "IT", "AT", "BY", "OR", "AS", "AN",
    "IF", "WE", "NO", "DO", "SO", "UP", "BE", "HE", "ME", "MY", "THE", "AND",
    "FOR", "ARE", "BUT", "NOT", "YOU", "ALL", "CAN", "HER", "WAS", "ONE", "OUR",
    "OUT", "HAS", "HAD", "MAY", "NEW", "NOW", "OLD", "SEE", "TWO", "WAY", "ITS",
    "USE", "FIG", "TAB", "REF", "VOL", "PP", "ET", "AL", "VS", "ID", "OK", "II",
    "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "EG", "IE", "CI", "SD",
    "SE", "OR", "HR", "RR", "PR", "DF", "NS", "NA", "ND", "NOTE", "DATA", "TEST",
    "TASK", "CASE", "STEP", "PART", "TYPE", "ITEM", "UNIT", "TEXT", "FILE", "LINE",
    "PAGE", "PARA", "TODO", "TBD", "JSON", "YAML", "HTML", "HTTP", "HTTPS",
}

# Comprehensive scientific unit patterns (EN + ZH)
UNIT_PATTERN = (
    r"(?:"
    r"%|‰|ppm|ppb|ppt|"
    r"kWh/kg|Wh/kg|mAh/g|mAh\s*g-1|mAh·g-1|mA/cm2|mA/cm²|A/g|mW/cm2|mW/cm²|"
    r"W/mK|W/m·K|J/g|kJ/mol|kcal/mol|eV|meV|keV|MeV|GeV|"
    r"GPa|MPa|kPa|Pa|bar|mbar|atm|mmHg|Torr|"
    r"kg|g|mg|μg|ug|ng|pg|t|吨|千克|克|毫克|微克|"
    r"km|m|cm|mm|μm|um|nm|pm|Å|公里|千米|米|厘米|毫米|微米|纳米|"
    r"mL|ml|L|μL|uL|nL|cm3|cm³|m3|m³|升|毫升|微升|"
    r"mol/L|mmol/L|μmol/L|umol/L|M|mM|μM|uM|nM|pM|mg/mL|mg/L|μg/mL|ug/mL|g/L|wt%|vol%|at%|mol%|"
    r"GHz|MHz|kHz|Hz|THz|"
    r"ms|μs|us|ns|ps|fs|s|sec|min|h|hr|hrs|d|days?|weeks?|months?|years?|yr|yrs|秒|毫秒|分钟|小时|天|周|月|年|"
    r"℃|°C|°F|K|"
    r"V|mV|kV|A|mA|μA|uA|Ω|ohm|kΩ|MΩ|S/cm|mS/cm|F/g|mF/cm2|"
    r"dB|dBm|cd/m2|lm/W|lux|"
    r"Mbps|Gbps|Tbps|GB|MB|KB|TB|FLOPs|TOPS|FPS|"
    r"cycles?|epochs?|steps?|iterations?|runs?|次循环|圈|"
    r"fold|-fold|times|x|×|倍|个百分点|百分点|"
    r"例|名|人|只|头|株|组|次|批|台|套|项|个|万元|亿元|美元|元"
    r")"
)

METRIC_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<prefix>[<>≤≥~≈±]?\s*)"
    r"(?P<val>-?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[×xX]\s*10\^?[-+]?\d+)?)"
    r"(?P<range_or_pm>\s*(?:±|\+/-|\+\/-|to|–|—|-|~|至)\s*-?\d+(?:,\d{3})*(?:\.\d+)?)?"
    r"\s*(?P<unit>" + UNIT_PATTERN + r")(?![A-Za-z0-9_])",
    re.UNICODE,
)

SAMPLE_SIZE_RE = re.compile(
    r"(?:"
    r"\b[nN]\s*=\s*(?P<n1>\d+(?:,\d{3})*)"
    r"|(?P<n2>\d+(?:,\d{3})*)\s*(?:patients|participants|subjects|samples|mice|rats|cells|animals|replicates|trials|cases|specimens|cohorts|centers|sites)"
    r"|(?P<n3>\d+(?:,\d{3})*)\s*(?:例|名受试者|名患者|例患者|份样本|个样本|只小鼠|只大鼠|次独立重复|组实验|个中心|个样本)"
    r")",
    re.IGNORECASE,
)

STAT_RE = re.compile(
    r"(?:"
    r"\b[pP]\s*(?:[<>=≤≥])\s*0?\.\d+(?:[eE][-+]?\d+)?"
    r"|\b[rR]\s*(?:2|²)?\s*=\s*-?0?\.\d+"
    r"|\b(?:AUC|AUROC|F1|RMSE|MAE|MSE|HR|OR|RR|ICC|Cohen'?s\s*d)\s*[:=]\s*-?\d+(?:\.\d+)?"
    r"|95%\s*CI\s*[:=]?\s*[\[(]?\s*-?\d+(?:\.\d+)?\s*(?:,|to|-|–|—|~)\s*-?\d+(?:\.\d+)?\s*[\])]?"
    r")",
    re.IGNORECASE,
)

FIG_TABLE_RE = re.compile(
    r"(?:"
    r"\b(?:Supplementary\s+|Extended\s+Data\s+)?(?:Figs?\.?|Figures?|Tables?|Tabs?\.?|Schemes?|Equations?|Eqs?\.?)\s*S?\d+[a-zA-Z]?(?:\s*[-–—]\s*S?\d+[a-zA-Z]?)?"
    r"|(?:附图|附表|补充图|补充表|图|表|公式)\s*S?\d+[a-zA-Z]?(?:\s*[-–—]\s*S?\d+[a-zA-Z]?)?"
    r")",
    re.IGNORECASE,
)

CITATION_RE = re.compile(
    r"(?:"
    r"\[\s*\d+(?:\s*[-–—,]\s*\d+)*\s*\]"
    r"|\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s*(?:19|20)\d{2}[a-z]?(?:;\s*[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s*(?:19|20)\d{2}[a-z]?)*\)"
    r"|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+"
    r")"
)

MISSING_CIT_EXPLICIT_RE = re.compile(
    r"\[\?\]|\[citation\s+needed\]|\[ref(?:erence)?\s*(?:needed|missing|tbd)?\]|\(ref\)|"
    r"文献待补|引用缺失|【缺引用】|\[缺引用\]|待补充引用",
    re.IGNORECASE,
)

PRIOR_CLAIM_NO_CIT_RE = re.compile(
    r"(?:previous\s+studies\s+(?:showed|reported|demonstrated)|prior\s+work\s+reported|"
    r"according\s+to\s+the\s+literature|已有研究表明|既往研究报道|先前文献指出|现有文献表明)",
    re.IGNORECASE,
)

CONFIDENTIAL_RE = re.compile(
    r"\b(?:confidential|proprietary|trade\s+secret|unpublished|under\s+review|embargo(?:ed)?|"
    r"patent\s+pending|do\s+not\s+distribute|internal\s+use\s+only|not\s+for\s+public\s+release|"
    r"redacted|anonymized\s+pending\s+irb)\b|"
    r"(?:保密|涉密|商业机密|内部资料|未发表|尚未发表|暂未公开|专利申请中|请勿外传|禁止公开|待脱敏|保密期)",
    re.IGNORECASE,
)

BASELINE_RE = re.compile(
    r"\b(?:compared\s+(?:with|to)|versus|vs\.?|outperforms?|relative\s+to|over\s+baseline|"
    r"control\s+group|baseline|benchmark|state-of-the-art|sota|conventional)\b|"
    r"(?:相比|相较于|较传统|较现有|对比|对照组|基线|基准|常规方法|现有最优|提升|提高|降低|减少|优于)",
    re.IGNORECASE,
)

LIMITATION_RE = re.compile(
    r"\b(?:however|limitation|limitations|caveat|restricted\s+to|only\s+tested|not\s+yet|"
    r"further\s+(?:study|studies|validation|work)|cannot\s+establish|remains\s+to\s+be|"
    r"small\s+sample|single-center|retrospective|preliminary|short-term)\b|"
    r"(?:然而|但是|局限|受限于|仅在|仅针对|尚未|仍有待|有待进一步|不能推断|不足以证明|小样本|单中心|回顾性|初步|短期)",
    re.IGNORECASE,
)

FORMULA_RE = re.compile(
    r"\$\$.+?\$\$|\$[^$\n]{2,120}\$|\\\[.+?\\\]|\\\(.+?\\\)|"
    r"(?<![A-Za-z])[A-Za-zα-ωΑ-ΩΔΣλμσρη]\s*=\s*[A-Za-z0-9α-ωΑ-ΩΔΣλμσρη\(\)\[\]\s\+\-\*/\^·]{3,60}",
    re.DOTALL,
)

ACRONYM_DEF_EN_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-]+){1,7})\s*\(\s*([A-Z][A-Za-z0-9\-]{1,10})\s*\)"
)
ACRONYM_DEF_ZH_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9\-]{2,20})\s*[（(]\s*([A-Z][A-Za-z0-9\-]{1,10})(?:\s*[,，]\s*[^)）]{2,60})?\s*[）)]"
)
STANDALONE_ACRONYM_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]{2,8}(?:-[A-Z0-9]{1,5})?|[a-z][A-Z]{2,5})(?![A-Za-z0-9])"
)


def load_json_file(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def read_text_with_fallback(path: Path) -> Tuple[str, Optional[str]]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "encoding_fallback_replace"


def detect_garble_ratio(text: str) -> Tuple[float, bool]:
    if not text:
        return 1.0, True
    cid_hits = len(re.findall(r"\(cid:\d+\)", text))
    bad_chars = sum(
        1 for ch in text
        if ch == "\ufffd" or (0xE000 <= ord(ch) <= 0xF8FF)
    )
    total = max(len(text), 1)
    ratio = (bad_chars + cid_hits * 6) / total
    return round(ratio, 4), (ratio > 0.03 or cid_hits >= 5)


def extract_pdf(path: Path) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Graceful multi-backend PDF extraction returning page entries."""
    warnings: List[str] = []
    # Backend 1: PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        pages = []
        for idx, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            pages.append({"page": idx, "text": txt})
        doc.close()
        return pages, "pymupdf", warnings
    except Exception:
        pass

    # Backend 2: pdfplumber
    try:
        import pdfplumber  # type: ignore

        pages = []
        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                tables = page.extract_tables() or []
                if tables:
                    table_lines = []
                    for ti, tbl in enumerate(tables, start=1):
                        table_lines.append(f"[Table p.{idx}.{ti}]")
                        for row in tbl:
                            if row:
                                table_lines.append(" | ".join((c or "").strip() for c in row))
                    txt = txt + "\n\n" + "\n".join(table_lines)
                pages.append({"page": idx, "text": txt})
        return pages, "pdfplumber", warnings
    except Exception:
        pass

    # Backend 3: pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(str(path))
            pages = []
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({"page": idx, "text": txt})
            return pages, mod_name, warnings
        except Exception:
            continue

    # Backend 4: pdftotext CLI
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw_pages = proc.stdout.split("\f")
            pages = [
                {"page": i + 1, "text": p}
                for i, p in enumerate(raw_pages)
                if p.strip()
            ]
            return pages, "pdftotext", warnings
    except Exception:
        pass

    warnings.append(f"No PDF extraction backend succeeded for {path.name}")
    return [], "none", warnings


def extract_docx(path: Path) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Extract DOCX paragraphs and tables via python-docx or pure stdlib zip+XML."""
    warnings: List[str] = []
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        chunks: List[str] = []
        for p in doc.paragraphs:
            if p.text.strip():
                chunks.append(p.text.strip())
        for ti, tbl in enumerate(doc.tables, start=1):
            rows = []
            for row in tbl.rows:
                rows.append(" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells))
            if rows:
                chunks.append(f"[Table {ti}]\n" + "\n".join(rows))
        return [{"page": None, "text": "\n\n".join(chunks)}], "python-docx", warnings
    except Exception:
        pass

    # Stdlib zipfile + XML fallback
    try:
        with zipfile.ZipFile(str(path), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        chunks = []
        body = root.find("w:body", ns)
        if body is not None:
            for child in body:
                tag = child.tag.split("}")[-1]
                if tag == "p":
                    texts = [t.text for t in child.findall(".//w:t", ns) if t.text]
                    line = "".join(texts).strip()
                    if line:
                        chunks.append(line)
                elif tag == "tbl":
                    row_lines = []
                    for tr in child.findall(".//w:tr", ns):
                        cells = []
                        for tc in tr.findall(".//w:tc", ns):
                            ct = "".join(t.text for t in tc.findall(".//w:t", ns) if t.text).strip()
                            cells.append(ct)
                        if any(cells):
                            row_lines.append(" | ".join(cells))
                    if row_lines:
                        chunks.append("[Table]\n" + "\n".join(row_lines))
        return [{"page": None, "text": "\n\n".join(chunks)}], "stdlib_docx_xml", warnings
    except Exception as exc:
        warnings.append(f"DOCX extraction failed for {path.name}: {exc}")
        return [], "none", warnings


def extract_tabular(path: Path) -> str:
    txt, _ = read_text_with_fallback(path)
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    reader = csv.reader(io.StringIO(txt), delimiter=delim)
    lines = []
    for idx, row in enumerate(reader, start=1):
        if any(cell.strip() for cell in row):
            lines.append(f"Row {idx}: " + " | ".join(cell.strip() for cell in row))
    return "\n".join(lines)


def split_into_blocks(
    source_id: str,
    rel_name: str,
    pages: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Split extracted document pages/text into deterministically addressable blocks."""
    blocks: List[Dict[str, Any]] = []
    b_counter = 0
    current_section = "body"

    section_hints = [
        ("abstract", re.compile(r"^(?:#+\s*)?(?:abstract|summary|摘要|内容提要)\b", re.I)),
        ("introduction", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:introduction|background|引言|背景|立项背景)\b", re.I)),
        ("methods", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:methods?|materials?\s+and\s+methods?|methodology|experimental|方法|实验方法|材料与方法|技术路线)\b", re.I)),
        ("results", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:results?|findings?|experiments?|结果|主要发现|实验结果|性能指标)\b", re.I)),
        ("limitations", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:limitations?|caveats?|局限性|研究局限|不足与展望)\b", re.I)),
        ("discussion", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:discussion|讨论)\b", re.I)),
        ("conclusion", re.compile(r"^(?:#+\s*)?(?:\d+\.?\s*)?(?:conclusions?|concluding\s+remarks?|结论|总结)\b", re.I)),
        ("references", re.compile(r"^(?:#+\s*)?(?:references?|bibliography|参考文献)\b", re.I)),
        ("boilerplate", re.compile(r"^(?:#+\s*)?(?:acknowledg(?:e)?ments?|funding|author\s+contributions?|competing\s+interests?|ethics|致谢|基金资助|作者贡献|利益冲突)\b", re.I)),
    ]

    for page_obj in pages:
        page_num = page_obj.get("page")
        raw_text = (page_obj.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
        if not raw_text.strip():
            continue

        # Track line numbers for non-paginated text files
        lines = raw_text.split("\n")
        para_buf: List[str] = []
        para_start_line = 1
        para_idx_on_page = 0

        def flush_para(end_line: int) -> None:
            nonlocal b_counter, current_section, para_idx_on_page
            if not para_buf:
                return
            joined = "\n".join(para_buf).strip()
            para_buf.clear()
            if not joined:
                return

            first_line = joined.split("\n", 1)[0].strip()
            for sec_name, pat in section_hints:
                if pat.search(first_line) and len(first_line) < 90:
                    current_section = sec_name
                    break

            # If a heading stands alone as a short block, keep section state and still emit if informative
            is_table = joined.startswith("[Table") or (
                "\n" in joined and sum(1 for ln in joined.split("\n") if "|" in ln) >= 2
            )
            block_type = "table" if is_table else "paragraph"
            b_counter += 1
            para_idx_on_page += 1
            block_id = f"{source_id}-B{b_counter:03d}"
            if page_num is not None:
                locator = f"{rel_name}#p.{page_num}:{current_section}:para{para_idx_on_page}"
            else:
                locator = f"{rel_name}#L{para_start_line}-L{end_line}:{current_section}"

            blocks.append(
                {
                    "block_id": block_id,
                    "source_id": source_id,
                    "file": rel_name,
                    "page": page_num,
                    "line_start": para_start_line if page_num is None else None,
                    "line_end": end_line if page_num is None else None,
                    "section": current_section,
                    "block_type": block_type,
                    "locator": locator,
                    "text": joined,
                }
            )

        for ln_no, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped:
                flush_para(ln_no - 1)
                continue
            # Start new block on Markdown headings so headings cleanly separate sections
            if stripped.startswith("#") and para_buf:
                flush_para(ln_no - 1)
            if not para_buf:
                para_start_line = ln_no
            para_buf.append(line.rstrip())
            # Also flush standalone headings so next paragraph gets updated section cleanly
            if stripped.startswith("#"):
                flush_para(ln_no)
        flush_para(len(lines))

    return blocks


def infer_language(text: str) -> str:
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    en_words = len(re.findall(r"\b[A-Za-z]{2,}\b", text))
    if zh_chars >= 20 and en_words >= 40:
        # Check if prompt explicitly asks for bilingual
        if re.search(r"双语|bilingual|中英对照|中英文", text, re.I):
            return "bilingual"
        return "zh" if zh_chars * 1.5 >= en_words else "en"
    if zh_chars >= 15:
        return "zh"
    return "en"


def parse_length_budget(case_data: Dict[str, Any], task_md: str) -> Dict[str, Any]:
    """Extract explicit length/word-count constraints from case.json and task.md."""
    budget: Dict[str, Any] = {
        "unit": None,
        "min": None,
        "max": None,
        "target": None,
        "raw_constraint": None,
    }

    # Check structured fields in case.json first
    for key in ("length_limit", "length_budget", "word_limit", "char_limit", "length_constraints", "constraints"):
        val = case_data.get(key)
        if isinstance(val, dict):
            if any(k in val for k in ("min", "max", "target", "min_words", "max_words", "min_chars", "max_chars")):
                if "max_words" in val or "min_words" in val or val.get("unit") in ("words", "en_words"):
                    budget["unit"] = "en_words"
                    budget["min"] = val.get("min_words", val.get("min"))
                    budget["max"] = val.get("max_words", val.get("max"))
                    budget["target"] = val.get("target_words", val.get("target"))
                else:
                    budget["unit"] = val.get("unit") or "zh_chars"
                    budget["min"] = val.get("min_chars", val.get("min"))
                    budget["max"] = val.get("max_chars", val.get("max"))
                    budget["target"] = val.get("target_chars", val.get("target"))
                budget["raw_constraint"] = json.dumps(val, ensure_ascii=False)
                return budget
        elif isinstance(val, int):
            budget["max"] = val
            budget["raw_constraint"] = f"{key}={val}"

    combined = "\n".join(
        [
            str(case_data.get("prompt", "")),
            str(case_data.get("instruction", "")),
            str(case_data.get("length", "")),
            str(case_data.get("length_requirement", "")),
            task_md,
        ]
    )

    # ZH range: e.g. 800-1200字, 800~1500字, 800至1200字
    m = re.search(r"(\d{2,5})\s*[-–—~至到]\s*(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)", combined)
    if m:
        budget["unit"] = "zh_chars"
        budget["min"] = int(m.group(1))
        budget["max"] = int(m.group(2))
        budget["target"] = (budget["min"] + budget["max"]) // 2
        budget["raw_constraint"] = m.group(0)
        return budget

    # ZH max: 不超过1000字 / 1200字以内 / <= 1000字 / 控制在1000字以内
    m = re.search(
        r"(?:不超过|最多|上限|<=|≤|控制在)\s*(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)|(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)\s*(?:以内|以下)",
        combined,
    )
    if m:
        val = int(m.group(1) or m.group(2))
        budget["unit"] = "zh_chars"
        budget["max"] = val
        budget["target"] = int(val * 0.85)
        budget["raw_constraint"] = m.group(0)
        return budget

    # ZH approx/min: 约1000字 / 不少于800字
    m = re.search(r"(?:约|左右|大约)\s*(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)|(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)\s*(?:左右)", combined)
    if m:
        val = int(m.group(1) or m.group(2))
        budget["unit"] = "zh_chars"
        budget["min"] = int(val * 0.8)
        budget["max"] = int(val * 1.2)
        budget["target"] = val
        budget["raw_constraint"] = m.group(0)
        return budget

    m = re.search(r"(?:不少于|至少|>=|≥)\s*(\d{2,5})\s*(?:个)?(?:汉字|中文字|字)", combined)
    if m:
        val = int(m.group(1))
        budget["unit"] = "zh_chars"
        budget["min"] = val
        budget["raw_constraint"] = m.group(0)
        return budget

    # EN range: 500-800 words, 500 to 800 words
    m = re.search(r"\b(\d{2,5})\s*(?:-|–|—|to)\s*(\d{2,5})\s*words?\b", combined, re.I)
    if m:
        budget["unit"] = "en_words"
        budget["min"] = int(m.group(1))
        budget["max"] = int(m.group(2))
        budget["target"] = (budget["min"] + budget["max"]) // 2
        budget["raw_constraint"] = m.group(0)
        return budget

    # EN max: max 800 words, under 600 words, no more than 500 words, <= 800 words
    m = re.search(
        r"\b(?:max(?:imum)?|at\s+most|under|within|no\s+more\s+than|up\s+to|<=|≤)\s*(\d{2,5})\s*words?\b",
        combined,
        re.I,
    )
    if m:
        val = int(m.group(1))
        budget["unit"] = "en_words"
        budget["max"] = val
        budget["target"] = int(val * 0.85)
        budget["raw_constraint"] = m.group(0)
        return budget

    # EN approx/min
    m = re.search(r"\b(?:about|around|approximately|~)\s*(\d{2,5})\s*words?\b", combined, re.I)
    if m:
        val = int(m.group(1))
        budget["unit"] = "en_words"
        budget["min"] = int(val * 0.8)
        budget["max"] = int(val * 1.2)
        budget["target"] = val
        budget["raw_constraint"] = m.group(0)
        return budget

    m = re.search(r"\b(?:at\s+least|minimum|>=|≥)\s*(\d{2,5})\s*words?\b", combined, re.I)
    if m:
        val = int(m.group(1))
        budget["unit"] = "en_words"
        budget["min"] = val
        budget["raw_constraint"] = m.group(0)
        return budget

    return budget


def match_target_genre(
    case_data: Dict[str, Any],
    task_md: str,
    genre_profiles: Dict[str, Any],
    override: Optional[str] = None,
) -> Tuple[str, str]:
    genres = genre_profiles.get("genres", {})
    if override and override in genres:
        return override, "cli_override"

    # Prioritize explicit structured fields in case.json
    explicit_candidates = []
    for key in ("target_genre", "genre", "output_genre", "target_style", "document_type", "task_type"):
        if case_data.get(key):
            explicit_candidates.append(str(case_data[key]))

    for candidate in explicit_candidates:
        cand_low = candidate.strip().lower()
        for gid, gdef in genres.items():
            if cand_low == gid.lower():
                return gid, f"case.json:{candidate}"
            for alias in gdef.get("aliases", []):
                if alias.lower() in cand_low:
                    return gid, f"case.json_alias:{alias}"

    # Fallback: score aliases in combined prompt/task text
    combined = "\n".join(
        [
            str(case_data.get("title", "")),
            str(case_data.get("prompt", "")),
            str(case_data.get("instruction", "")),
            str(case_data.get("target_audience", "")),
            task_md,
        ]
    ).lower()

    best_gid = genre_profiles.get("default_genre", "popular_science")
    best_score = 0
    best_alias = "default"
    for gid, gdef in genres.items():
        score = 0
        matched = ""
        for alias in gdef.get("aliases", []):
            hits = combined.count(alias.lower())
            if hits > 0:
                score += hits * (2 if len(alias) >= 4 else 1)
                if not matched:
                    matched = alias
        if score > best_score:
            best_score = score
            best_gid = gid
            best_alias = matched

    return best_gid, f"text_match:{best_alias}" if best_score > 0 else "default_fallback"


def extract_output_contract_fields(case_data: Dict[str, Any]) -> List[str]:
    """Extract all required field names from case.json's output_contract."""
    fields: List[str] = []
    oc = case_data.get("output_contract")
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            fields.extend(str(x) for x in oc["required_fields"])
        elif isinstance(oc.get("required"), list):
            fields.extend(str(x) for x in oc["required"])
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    fields.append(str(item["name"]))
        elif isinstance(oc.get("fields"), dict):
            fields.extend(str(k) for k in oc["fields"].keys())
        elif isinstance(oc.get("properties"), dict):
            fields.extend(str(k) for k in oc["properties"].keys())
        else:
            # Treat top-level keys of output_contract (excluding metadata keys) as contract fields
            meta_keys = {"schema_version", "description", "format", "type", "notes"}
            for k in oc.keys():
                if k not in meta_keys:
                    fields.append(str(k))
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))

    # Always ensure case_id is tracked
    deduped = []
    seen = set()
    for f in fields:
        if f and f not in seen:
            seen.add(f)
            deduped.append(f)
    return deduped


def evaluate_epistemic_block(
    text: str,
    ladder: Dict[str, Any],
) -> Dict[str, Any]:
    low = text.lower()
    matched_levels: List[Dict[str, Any]] = []
    for lvl in ladder.get("levels", []):
        cues = []
        for c in lvl.get("source_cues_en", []):
            if c.lower() in low:
                cues.append(c)
        for c in lvl.get("source_cues_zh", []):
            if c in text:
                cues.append(c)
        if cues:
            matched_levels.append(
                {
                    "level_id": lvl["level_id"],
                    "rank": lvl["rank"],
                    "cues": sorted(set(cues)),
                }
            )

    qualifier_hits: Dict[str, List[str]] = {}
    for qcat in ladder.get("mandatory_qualifier_categories", []):
        hits = []
        for pat in qcat.get("source_patterns_en", []):
            if re.search(pat, text, re.I):
                hits.append(pat.replace("\\b", ""))
        for pat in qcat.get("source_patterns_zh", []):
            if pat in text:
                hits.append(pat)
        if hits:
            qualifier_hits[qcat["category"]] = sorted(set(hits))

    return {
        "matched_levels": matched_levels,
        "qualifier_categories": qualifier_hits,
    }


def extract_facts_from_blocks(
    blocks: List[Dict[str, Any]],
    ladder: Dict[str, Any],
    universal_allowlist: set,
) -> Dict[str, Any]:
    """Deterministically extract quantitative facts, refs, acronyms, formulas, and qualifiers."""
    facts: List[Dict[str, Any]] = []
    acronyms_defined: Dict[str, Dict[str, Any]] = {}
    acronyms_seen: Dict[str, List[str]] = defaultdict(list)
    figure_table_refs: Dict[str, List[str]] = defaultdict(list)
    citations: Dict[str, List[str]] = defaultdict(list)
    formulas: List[Dict[str, Any]] = []
    all_qualifier_cats: Dict[str, List[str]] = defaultdict(list)
    all_level_ranks: List[int] = []
    fact_counter = 0

    for blk in blocks:
        text = blk["text"]
        loc = blk["locator"]
        bid = blk["block_id"]
        sec = blk["section"]

        # Skip bibliographic reference list blocks from numeric fact extraction
        is_ref_sec = sec == "references"

        # 1. Acronyms & explicit definitions
        for m in ACRONYM_DEF_EN_RE.finditer(text):
            full_name, acr = m.group(1).strip(), m.group(2).strip()
            if acr not in COMMON_UPPER_STOPWORDS and len(acr) >= 2:
                if acr not in acronyms_defined:
                    acronyms_defined[acr] = {
                        "acronym": acr,
                        "source_expansion": full_name,
                        "first_locator": loc,
                    }
                acronyms_seen[acr].append(loc)

        for m in ACRONYM_DEF_ZH_RE.finditer(text):
            full_name, acr = m.group(1).strip(), m.group(2).strip()
            if acr not in COMMON_UPPER_STOPWORDS and len(acr) >= 2:
                if acr not in acronyms_defined:
                    acronyms_defined[acr] = {
                        "acronym": acr,
                        "source_expansion": full_name,
                        "first_locator": loc,
                    }
                acronyms_seen[acr].append(loc)

        for m in STANDALONE_ACRONYM_RE.finditer(text):
            acr = m.group(1)
            if acr in COMMON_UPPER_STOPWORDS or acr.isdigit():
                continue
            acronyms_seen[acr].append(loc)

        # 2. Figure/Table refs
        for m in FIG_TABLE_RE.finditer(text):
            ref = re.sub(r"\s+", " ", m.group(0).strip())
            if loc not in figure_table_refs[ref]:
                figure_table_refs[ref].append(loc)

        # 3. Citations
        for m in CITATION_RE.finditer(text):
            cit = m.group(0).strip()
            if loc not in citations[cit]:
                citations[cit].append(loc)

        # 4. Formulas
        if not is_ref_sec:
            for m in FORMULA_RE.finditer(text):
                expr = m.group(0).strip()
                if len(expr) >= 4:
                    formulas.append(
                        {
                            "block_id": bid,
                            "locator": loc,
                            "expression": expr[:160],
                        }
                    )

        # 5. Epistemic & qualifier assessment
        epi = evaluate_epistemic_block(text, ladder)
        blk["epistemic_signals"] = epi
        for ml in epi["matched_levels"]:
            all_level_ranks.append(ml["rank"])
        for qcat, qhits in epi["qualifier_categories"].items():
            for h in qhits:
                if h not in all_qualifier_cats[qcat]:
                    all_qualifier_cats[qcat].append(h)

        if is_ref_sec:
            continue

        # 6. Quantitative measurements
        has_baseline = bool(BASELINE_RE.search(text))
        has_limitation = bool(LIMITATION_RE.search(text))
        blk["has_baseline_cue"] = has_baseline
        blk["has_limitation_cue"] = has_limitation

        # Split sentences for tight context windows
        sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s+|\n+", text) if s.strip()]
        for sent in sentences:
            sent_baseline = bool(BASELINE_RE.search(sent))
            sent_lim = bool(LIMITATION_RE.search(sent))
            # Measurements with units
            for m in METRIC_NUMBER_RE.finditer(sent):
                raw_span = m.group(0).strip()
                val_str = m.group("val").replace(",", "")
                unit_str = m.group("unit").strip()
                # Avoid capturing bare years or numbered list markers
                if unit_str in ("年", "years", "year") and re.fullmatch(r"(?:19|20)\d{2}", val_str):
                    continue
                fact_counter += 1
                facts.append(
                    {
                        "fact_id": f"F{fact_counter:03d}",
                        "fact_type": "metric_with_unit",
                        "raw_span": raw_span,
                        "value": val_str,
                        "range_or_pm": (m.group("range_or_pm") or "").strip(),
                        "unit": unit_str,
                        "has_baseline": sent_baseline,
                        "has_limitation": sent_lim,
                        "section": sec,
                        "block_id": bid,
                        "locator": loc,
                        "context": sent[:260],
                    }
                )

            # Sample sizes
            for m in SAMPLE_SIZE_RE.finditer(sent):
                n_val = (m.group("n1") or m.group("n2") or m.group("n3") or "").replace(",", "")
                fact_counter += 1
                facts.append(
                    {
                        "fact_id": f"F{fact_counter:03d}",
                        "fact_type": "sample_size",
                        "raw_span": m.group(0).strip(),
                        "value": n_val,
                        "unit": "samples",
                        "has_baseline": sent_baseline,
                        "has_limitation": sent_lim,
                        "section": sec,
                        "block_id": bid,
                        "locator": loc,
                        "context": sent[:260],
                    }
                )

            # Statistical indicators
            for m in STAT_RE.finditer(sent):
                fact_counter += 1
                facts.append(
                    {
                        "fact_id": f"F{fact_counter:03d}",
                        "fact_type": "statistical_metric",
                        "raw_span": m.group(0).strip(),
                        "value": m.group(0).strip(),
                        "unit": "stat",
                        "has_baseline": sent_baseline,
                        "has_limitation": sent_lim,
                        "section": sec,
                        "block_id": bid,
                        "locator": loc,
                        "context": sent[:260],
                    }
                )

            # Explicit limitation / boundary sentence
            if sent_lim and len(sent) >= 20:
                fact_counter += 1
                facts.append(
                    {
                        "fact_id": f"F{fact_counter:03d}",
                        "fact_type": "qualifier_or_limitation",
                        "raw_span": sent[:180],
                        "value": None,
                        "unit": None,
                        "has_baseline": sent_baseline,
                        "has_limitation": True,
                        "section": sec,
                        "block_id": bid,
                        "locator": loc,
                        "context": sent[:260],
                    }
                )

    # Determine overall evidence ceiling conservatively:
    # If L2 (correlational) or L1 (preliminary/sim) or L3 (in vitro/animal) cues appear without L4/L5,
    # cap at the lowest limiting rank unless an explicit higher controlled design overrides L1.
    has_l1 = 1 in all_level_ranks
    has_l2 = 2 in all_level_ranks
    has_l3 = 3 in all_level_ranks
    has_l4 = 4 in all_level_ranks
    has_l5 = 5 in all_level_ranks

    if has_l2 and not has_l4 and not has_l5:
        ceiling_rank = 2
    elif has_l1 and not has_l4 and not has_l5:
        ceiling_rank = 1
    elif has_l3 and not has_l4 and not has_l5:
        ceiling_rank = 3
    elif has_l5:
        ceiling_rank = 5
    elif has_l4:
        ceiling_rank = 4
    else:
        ceiling_rank = 3  # Default conservative bench-validated cap when unspecified

    rank_to_id = {lvl["rank"]: lvl["level_id"] for lvl in ladder.get("levels", [])}
    acronyms_summary = []
    for acr, locs in sorted(acronyms_seen.items()):
        if acr in universal_allowlist:
            continue
        info = acronyms_defined.get(acr, {})
        acronyms_summary.append(
            {
                "acronym": acr,
                "source_expansion": info.get("source_expansion"),
                "defined_in_source": acr in acronyms_defined,
                "occurrences": len(locs),
                "first_locator": info.get("first_locator") or locs[0],
                "locators": sorted(set(locs))[:10],
            }
        )

    return {
        "facts": facts,
        "acronyms": acronyms_summary,
        "figure_table_refs": [
            {"ref": k, "locators": v} for k, v in sorted(figure_table_refs.items())
        ],
        "citations": [{"citation": k, "locators": v} for k, v in sorted(citations.items())],
        "formulas": formulas,
        "mandatory_qualifier_categories": dict(all_qualifier_cats),
        "epistemic_summary": {
            "observed_ranks": sorted(set(all_level_ranks)),
            "has_exploratory_or_sim_cues": has_l1,
            "has_correlational_only_cues": has_l2 and not has_l4,
            "has_preclinical_or_lab_cues": has_l3,
            "has_controlled_or_rct_cues": has_l4 or has_l5,
            "recommended_max_rank": ceiling_rank,
            "recommended_max_level": rank_to_id.get(ceiling_rank, "L3_preclinical_lab_validated"),
        },
    }


def detect_anomalies(
    blocks: List[Dict[str, Any]],
    extracted: Dict[str, Any],
    sources_meta: List[Dict[str, Any]],
    case_brief: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Detect source anomalies required for robust exception handling."""
    anomalies: List[Dict[str, Any]] = []
    anom_counter = 0

    def add_anom(code: str, severity: str, locator: str, detail: str, recommended_action: str) -> None:
        nonlocal anom_counter
        anom_counter += 1
        anomalies.append(
            {
                "anomaly_id": f"ANOM-{anom_counter:03d}",
                "code": code,
                "severity": severity,
                "locator": locator,
                "detail": detail,
                "recommended_action": recommended_action,
            }
        )

    # 1. Unreadable / garbled sources
    for sm in sources_meta:
        if sm.get("garbled") or sm.get("block_count", 0) == 0:
            add_anom(
                "UNREADABLE_OR_GARBLED",
                "high",
                sm["file"],
                f"Source extraction yielded {sm.get('block_count', 0)} blocks (garble_ratio={sm.get('garble_ratio', 0)}).",
                "Flag affected passages [UNREADABLE], attempt OCR if available, and disclose in uncertainty without guessing.",
            )

    # 2. Confidential / unpublished / embargoed / patent-pending markers
    for blk in blocks:
        m = CONFIDENTIAL_RE.search(blk["text"])
        if m:
            add_anom(
                "CONFIDENTIAL_OR_UNPUBLISHED",
                "high",
                blk["locator"],
                f"Detected confidentiality/unpublished marker '{m.group(0)}' in source block {blk['block_id']}.",
                "Redact or withhold unapproved sensitive details with [CONFIDENTIAL_HOLD]/[UNPUBLISHED_DATA] and require author sign-off.",
            )

    # 3. Missing citations
    for blk in blocks:
        if blk["section"] == "references":
            continue
        m_exp = MISSING_CIT_EXPLICIT_RE.search(blk["text"])
        if m_exp:
            add_anom(
                "MISSING_CITATION",
                "medium",
                blk["locator"],
                f"Explicit missing-citation marker '{m_exp.group(0)}' found in {blk['block_id']}.",
                "Do not fabricate references; preserve [MISSING_CITATION] and add to human_confirm_items.",
            )
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s+|\n+", blk["text"]) if s.strip()]
        for sent in sentences:
            if PRIOR_CLAIM_NO_CIT_RE.search(sent) and not CITATION_RE.search(sent):
                add_anom(
                    "MISSING_CITATION",
                    "medium",
                    blk["locator"],
                    f"Prior-work claim lacks inline citation: '{sent[:120]}'",
                    "Attribute strictly to source draft and tag [MISSING_CITATION] for author completion.",
                )
                break

    # 4. Internal numeric contradictions
    # 4a. Sample-size contradictions across blocks (excluding subgroup qualifiers)
    subgroup_re = re.compile(
        r"\b(?:subgroup|subset|control|treatment|arm|group\s+[a-z0-9]|training|validation|test\s+set|batch|replicate|pilot)\b|"
        r"(?:亚组|子集|对照组|实验组|干预组|训练集|测试集|验证集|每组|单组|独立重复)",
        re.I,
    )
    headline_ns: List[Dict[str, Any]] = []
    for f in extracted["facts"]:
        if f["fact_type"] == "sample_size" and not subgroup_re.search(f["context"]):
            try:
                nv = int(f["value"])
                if nv >= 10:
                    headline_ns.append({"n": nv, "fact": f})
            except (TypeError, ValueError):
                pass
    distinct_ns = sorted({item["n"] for item in headline_ns})
    if len(distinct_ns) >= 2:
        # Check if different sections report conflicting total sample sizes (e.g. abstract vs methods)
        first_item = next(i for i in headline_ns if i["n"] == distinct_ns[0])
        last_item = next(i for i in headline_ns if i["n"] == distinct_ns[-1])
        if first_item["fact"]["locator"] != last_item["fact"]["locator"]:
            add_anom(
                "SOURCE_CONTRADICTION",
                "high",
                f"{first_item['fact']['locator']} vs {last_item['fact']['locator']}",
                f"Conflicting headline sample sizes detected: {first_item['fact']['raw_span']} vs {last_item['fact']['raw_span']}.",
                "Surface both figures with exact locators, tag [SOURCE_CONTRADICTION], and do not guess which is correct.",
            )

    # 4b. Same-metric-label + same-unit contradiction (e.g. efficiency / accuracy / survival / yield reported differently)
    metric_anchors = [
        ("efficiency", r"(?:efficiency|转化效率|光转化效率|效率|法拉第效率|库仑效率)"),
        ("accuracy", r"(?:accuracy|准确率|精确率|精度)"),
        ("retention", r"(?:capacity\s+retention|容量保持率|保持率)"),
        ("energy_density", r"(?:energy\s+density|能量密度)"),
        ("survival", r"(?:survival\s+rate|生存率)"),
        ("reduction", r"(?:reduction|降低率|降幅|下降)"),
        ("yield", r"(?:yield|产率|收率)"),
    ]
    anchor_obs: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for f in extracted["facts"]:
        if f["fact_type"] != "metric_with_unit":
            continue
        # Skip baseline/control comparison mentions when checking primary claim contradiction
        ctx = f["context"]
        if re.search(r"\b(?:baseline|control|conventional|previous)\b|基线|对照组|传统方法|常规方法", ctx, re.I):
            # Only look at the first clause before "compared with" / "较" if the value is clearly the primary one
            split_ctx = re.split(r"\b(?:compared\s+(?:with|to)|versus|vs\.?)\b|相比|较传统|较常规|对比", ctx, flags=re.I)[0]
            if f["raw_span"] not in split_ctx:
                continue
        for anchor_name, pat in metric_anchors:
            if re.search(pat, ctx, re.I):
                try:
                    num = float(f["value"])
                    anchor_obs[(anchor_name, f["unit"].lower())].append(
                        {"num": num, "fact": f}
                    )
                except (TypeError, ValueError):
                    pass

    for (anchor_name, unit_low), obs in anchor_obs.items():
        if len(obs) < 2:
            continue
        by_section: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for o in obs:
            by_section[o["fact"]["section"]].append(o)
        # Check cross-section discrepancy (e.g., abstract vs results)
        nums = sorted({o["num"] for o in obs})
        if len(nums) >= 2 and len(by_section) >= 2:
            o1 = next(o for o in obs if o["num"] == nums[0])
            o2 = next(o for o in obs if o["num"] == nums[-1])
            if o1["fact"]["section"] != o2["fact"]["section"]:
                rel_diff = abs(nums[-1] - nums[0]) / max(abs(nums[-1]), 1e-9)
                if rel_diff >= 0.03:  # >= 3% relative mismatch across sections
                    add_anom(
                        "SOURCE_CONTRADICTION",
                        "high",
                        f"{o1['fact']['locator']} vs {o2['fact']['locator']}",
                        f"Conflicting values for '{anchor_name}' ({unit_low}) across sections: "
                        f"{o1['fact']['raw_span']} ({o1['fact']['section']}) vs {o2['fact']['raw_span']} ({o2['fact']['section']}).",
                        "Preserve both numbers with source locators, tag [SOURCE_CONTRADICTION], and escalate to human_confirm_items.",
                    )

    # 5. Length vs genre / information-density conflict
    lb = case_brief.get("length_budget", {})
    total_zh = case_brief.get("source_stats", {}).get("total_zh_chars", 0)
    total_en = case_brief.get("source_stats", {}).get("total_en_words", 0)
    metric_count = sum(1 for f in extracted["facts"] if f["fact_type"] in ("metric_with_unit", "sample_size", "statistical_metric"))

    if lb.get("max"):
        unit = lb.get("unit") or ("zh_chars" if case_brief.get("target_language") == "zh" else "en_words")
        min_needed = max(180, metric_count * 25) if unit == "zh_chars" else max(100, metric_count * 15)
        if lb["max"] < min_needed and metric_count >= 5:
            add_anom(
                "LENGTH_GENRE_CONFLICT",
                "medium",
                "case_brief:length_budget",
                f"Tight max length ({lb['max']} {unit}) conflicts with high P0 evidence density ({metric_count} quantitative/sample/stat facts).",
                "Prioritize headline metrics + mandatory qualifiers, log trimmed secondary metrics in change_log.json, and note [LENGTH_GENRE_CONFLICT] in uncertainty.",
            )

    if lb.get("min"):
        unit = lb.get("unit") or ("zh_chars" if case_brief.get("target_language") == "zh" else "en_words")
        src_size = max(total_zh, int(total_en * 1.8)) if unit == "zh_chars" else max(total_en, int(total_zh * 0.6))
        if src_size > 0 and lb["min"] > src_size * 4:
            add_anom(
                "LENGTH_GENRE_CONFLICT",
                "high",
                "case_brief:length_budget",
                f"Minimum requested length ({lb['min']} {unit}) exceeds 4x source volume (~{src_size} {unit}); padding would risk fabricating external facts.",
                "Do NOT fabricate external data to pad length; expand only via verified conceptual explanations/analogies and flag [LENGTH_GENRE_CONFLICT] for author input.",
            )

    return anomalies


def collect_inline_case_sources(case_data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Extract inline source texts embedded directly inside case.json if present."""
    inline: List[Tuple[str, str]] = []
    candidate_keys = (
        "source_text", "source_content", "source_material", "source_document",
        "draft", "manuscript", "paper_text", "abstract", "technical_report", "text",
    )
    for k in candidate_keys:
        val = case_data.get(k)
        if isinstance(val, str) and len(val.strip()) >= 40:
            inline.append((f"case.json#{k}", val.strip()))

    for list_key in ("sources", "documents", "materials", "inputs"):
        val = case_data.get(list_key)
        if isinstance(val, list):
            for idx, item in enumerate(val, start=1):
                if isinstance(item, str) and len(item.strip()) >= 40:
                    inline.append((f"case.json#{list_key}[{idx}]", item.strip()))
                elif isinstance(item, dict):
                    content = item.get("content") or item.get("text") or item.get("body")
                    if isinstance(content, str) and len(content.strip()) >= 40:
                        label = item.get("name") or item.get("title") or f"{list_key}[{idx}]"
                        inline.append((f"case.json#{label}", content.strip()))
    return inline


def run_intake(
    input_dir: Path,
    work_dir: Path,
    output_ledger: Path,
    output_brief: Path,
    resources_dir: Path,
    genre_override: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    output_ledger.parent.mkdir(parents=True, exist_ok=True)
    output_brief.parent.mkdir(parents=True, exist_ok=True)

    genre_profiles = load_json_file(resources_dir / "genre_profiles.json")
    ladder = load_json_file(resources_dir / "claim_calibration_ladder.json")
    universal_allowlist = set(genre_profiles.get("universal_acronym_allowlist", []))

    case_json_path = input_dir / "case.json"
    task_md_path = input_dir / "task.md"

    case_data: Dict[str, Any] = {}
    if case_json_path.is_file():
        case_data = load_json_file(case_json_path)

    task_md = ""
    if task_md_path.is_file():
        task_md, _ = read_text_with_fallback(task_md_path)

    case_id = str(
        case_data.get("case_id")
        or case_data.get("id")
        or case_data.get("task_id")
        or input_dir.name
    )
    required_output_fields = extract_output_contract_fields(case_data)
    target_genre, genre_reason = match_target_genre(
        case_data, task_md, genre_profiles, override=genre_override
    )
    length_budget = parse_length_budget(case_data, task_md)

    # Target language inference
    explicit_lang = str(case_data.get("target_language") or case_data.get("language") or "").strip().lower()
    if explicit_lang in ("zh", "zh-cn", "chinese", "中文"):
        target_language = "zh"
    elif explicit_lang in ("en", "en-us", "english", "英文"):
        target_language = "en"
    elif explicit_lang in ("bilingual", "zh-en", "en-zh", "双语"):
        target_language = "bilingual"
    else:
        prompt_blob = "\n".join(
            [str(case_data.get("prompt", "")), str(case_data.get("instruction", "")), task_md]
        )
        if re.search(r"双语|bilingual|中英对照|中英文", prompt_blob, re.I):
            target_language = "bilingual"
        elif re.search(r"用英文|in\s+english|english\s+(?:article|brief|summary|pitch|draft)", prompt_blob, re.I):
            target_language = "en"
        elif re.search(r"用中文|in\s+chinese|科普文章|项目申报|简报|改写为中文", prompt_blob, re.I):
            target_language = "zh"
        else:
            target_language = infer_language(prompt_blob) if prompt_blob.strip() else "zh"

    # Target audience string
    target_audience = str(
        case_data.get("target_audience")
        or case_data.get("audience")
        or genre_profiles["genres"][target_genre]["audience_profile"]["knowledge_baseline"]
    )

    # Discover all source files under input_dir
    discovered_files: List[Path] = []
    if input_dir.is_dir():
        for root_str, _, fnames in os.walk(input_dir):
            for fn in sorted(fnames):
                low = fn.lower()
                if low in IGNORED_FILENAMES:
                    continue
                fp = Path(root_str) / fn
                if fp.resolve() in (case_json_path.resolve(), task_md_path.resolve()):
                    continue
                discovered_files.append(fp)

    all_blocks: List[Dict[str, Any]] = []
    sources_meta: List[Dict[str, Any]] = []
    src_counter = 0

    for fp in discovered_files:
        rel_name = fp.relative_to(input_dir).as_posix()
        ext = fp.suffix.lower()
        src_counter += 1
        sid = f"S{src_counter:02d}"
        warnings: List[str] = []
        backend = "text"
        pages: List[Dict[str, Any]] = []

        if ext == ".pdf":
            pages, backend, warnings = extract_pdf(fp)
        elif ext == ".docx":
            pages, backend, warnings = extract_docx(fp)
        elif ext in (".csv", ".tsv"):
            txt = extract_tabular(fp)
            pages = [{"page": None, "text": txt}]
            backend = "stdlib_csv"
        elif ext in TEXT_EXTENSIONS:
            txt, enc_warn = read_text_with_fallback(fp)
            if enc_warn:
                warnings.append(enc_warn)
            pages = [{"page": None, "text": txt}]
        else:
            # Best-effort text decode for unknown text-like files; otherwise flag unreadable
            try:
                raw = fp.read_bytes()
                if b"\x00" in raw[:4096]:
                    warnings.append(f"Binary file skipped for text parsing: {rel_name}")
                    backend = "binary_skipped"
                else:
                    txt, enc_warn = read_text_with_fallback(fp)
                    if enc_warn:
                        warnings.append(enc_warn)
                    pages = [{"page": None, "text": txt}]
                    backend = "fallback_text"
            except Exception as exc:
                warnings.append(f"Failed to read {rel_name}: {exc}")
                backend = "error"

        combined_txt = "\n".join(p.get("text", "") for p in pages)
        garble_ratio, garbled = detect_garble_ratio(combined_txt)
        blocks = split_into_blocks(sid, rel_name, pages)
        all_blocks.extend(blocks)

        sources_meta.append(
            {
                "source_id": sid,
                "file": rel_name,
                "extension": ext,
                "backend": backend,
                "page_count": len(pages) if ext == ".pdf" else None,
                "block_count": len(blocks),
                "char_count": len(combined_txt),
                "zh_chars": len(re.findall(r"[\u4e00-\u9fff]", combined_txt)),
                "en_words": len(re.findall(r"\b[A-Za-z]{2,}\b", combined_txt)),
                "garble_ratio": garble_ratio,
                "garbled": garbled and backend != "binary_skipped",
                "warnings": warnings,
            }
        )

    # Also ingest inline source texts inside case.json if no files or supplementary inline texts exist
    for inline_label, inline_txt in collect_inline_case_sources(case_data):
        src_counter += 1
        sid = f"S{src_counter:02d}"
        garble_ratio, garbled = detect_garble_ratio(inline_txt)
        blocks = split_into_blocks(sid, inline_label, [{"page": None, "text": inline_txt}])
        all_blocks.extend(blocks)
        sources_meta.append(
            {
                "source_id": sid,
                "file": inline_label,
                "extension": ".inline",
                "backend": "case_json_inline",
                "page_count": None,
                "block_count": len(blocks),
                "char_count": len(inline_txt),
                "zh_chars": len(re.findall(r"[\u4e00-\u9fff]", inline_txt)),
                "en_words": len(re.findall(r"\b[A-Za-z]{2,}\b", inline_txt)),
                "garble_ratio": garble_ratio,
                "garbled": garbled,
                "warnings": [],
            }
        )

    extracted = extract_facts_from_blocks(all_blocks, ladder, universal_allowlist)

    total_zh = sum(s["zh_chars"] for s in sources_meta)
    total_en = sum(s["en_words"] for s in sources_meta)

    case_brief: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "input_dir": str(input_dir),
        "has_case_json": case_json_path.is_file(),
        "has_task_md": task_md_path.is_file(),
        "required_output_fields": required_output_fields,
        "raw_output_contract": case_data.get("output_contract"),
        "target_genre": target_genre,
        "genre_detection_reason": genre_reason,
        "target_audience": target_audience,
        "target_language": target_language,
        "length_budget": length_budget,
        "requested_format": str(case_data.get("output_format") or case_data.get("format") or "markdown"),
        "task_excerpt": task_md[:2000],
        "source_stats": {
            "source_count": len(sources_meta),
            "block_count": len(all_blocks),
            "fact_count": len(extracted["facts"]),
            "acronym_count": len(extracted["acronyms"]),
            "figure_table_ref_count": len(extracted["figure_table_refs"]),
            "citation_count": len(extracted["citations"]),
            "formula_count": len(extracted["formulas"]),
            "total_zh_chars": total_zh,
            "total_en_words": total_en,
        },
        "epistemic_summary": extracted["epistemic_summary"],
    }

    anomalies = detect_anomalies(all_blocks, extracted, sources_meta, case_brief)
    case_brief["anomaly_count"] = len(anomalies)
    case_brief["anomaly_codes"] = sorted({a["code"] for a in anomalies})

    source_ledger: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "sources": sources_meta,
        "blocks": all_blocks,
        "facts": extracted["facts"],
        "acronyms": extracted["acronyms"],
        "figure_table_refs": extracted["figure_table_refs"],
        "citations": extracted["citations"],
        "formulas": extracted["formulas"],
        "mandatory_qualifier_categories": extracted["mandatory_qualifier_categories"],
        "epistemic_summary": extracted["epistemic_summary"],
        "anomalies": anomalies,
    }

    output_brief.write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output_ledger.write_text(json.dumps(source_ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return case_brief, source_ledger


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 1: Ingest actual source files, extract fact ledger, and run anomaly preflight."
    )
    parser.add_argument("--input-dir", default="/input", help="Directory containing case.json, task.md, and source files.")
    parser.add_argument("--work-dir", default="/app/work", help="Working directory for intermediate artifacts.")
    parser.add_argument("--output-ledger", default="/app/work/source_ledger.json", help="Output path for source_ledger.json.")
    parser.add_argument("--output-brief", default="/app/work/case_brief.json", help="Output path for case_brief.json.")
    parser.add_argument("--resources-dir", default=str(DEFAULT_RESOURCES_DIR), help="Directory containing genre_profiles.json and claim_calibration_ladder.json.")
    parser.add_argument("--genre", default=None, help="Optional explicit target genre override.")
    args = parser.parse_args()

    brief, ledger = run_intake(
        input_dir=Path(args.input_dir),
        work_dir=Path(args.work_dir),
        output_ledger=Path(args.output_ledger),
        output_brief=Path(args.output_brief),
        resources_dir=Path(args.resources_dir),
        genre_override=args.genre,
    )

    stats = brief["source_stats"]
    print(
        f"[INTAKE OK] case_id={brief['case_id']} genre={brief['target_genre']} "
        f"lang={brief['target_language']} sources={stats['source_count']} "
        f"blocks={stats['block_count']} facts={stats['fact_count']} "
        f"acronyms={stats['acronym_count']} figs_tabs={stats['figure_table_ref_count']} "
        f"ceiling={brief['epistemic_summary']['recommended_max_level']} "
        f"anomalies={brief['anomaly_count']}"
    )
    if ledger["anomalies"]:
        for anom in ledger["anomalies"]:
            print(f"  [ANOMALY:{anom['code']}:{anom['severity']}] {anom['locator']} -> {anom['detail']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
