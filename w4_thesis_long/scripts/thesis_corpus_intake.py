#!/usr/bin/env python3
"""Script 1: Deterministic multi-format thesis & long-document corpus intake.

Reads /input/case.json, /input/task.md, optional organizer-edit-workorder.json,
and all chapter drafts, notes, papers, configs, CSVs, and BibTeX/RIS files
under --input-dir. Emits:
  - <work-dir>/case_brief.json
  - <work-dir>/thesis_index.json
  - <work-dir>/global_registry.json

Zero external dependencies required (Python 3.8+ stdlib baseline, including
stdlib ZIP+XML .docx parsing). Automatically uses optional PDF/DOCX backends
(pymupdf -> pdfplumber -> pypdf -> pdftotext; python-docx) when installed.
"""

import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

TEXT_EXTENSIONS = {
    ".md", ".markdown", ".tex", ".latex", ".txt", ".rst",
    ".bib", ".ris", ".csv", ".tsv", ".json", ".yaml", ".yml",
}
DOCX_EXTENSIONS = {".docx"}
PDF_EXTENSIONS = {".pdf"}

COMMON_NON_ACRONYMS = {
    "THE", "AND", "FOR", "WITH", "FROM", "THAT", "THIS", "INTO", "OVER",
    "NOTE", "FIG", "TAB", "EQ", "SEC", "CH", "CHAPTER", "SECTION", "TABLE",
    "FIGURE", "EQUATION", "APPENDIX", "ABSTRACT", "TODO", "TBD", "URL",
    "DOI", "PDF", "CSV", "JSON", "YAML", "UTF", "API", "CLI", "STD", "AVG",
    "MIN", "MAX", "SUM", "ALL", "ANY", "NOT", "YES", "USE", "OUR", "ITS",
    "CAN", "MAY", "ARE", "WAS", "HAS", "HAD", "BUT", "ONE", "TWO", "III",
    "II", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "USA", "IEEE",
    "ACM", "SPRINGER", "ELSEVIER", "PHD", "MSC", "BSC", "ETH", "MIT",
}

CHINESE_NUM_MAP = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

# Reusable symbol/definition extraction helpers
LATEX_GREEK_RE = r"\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega)"
SYMBOL_TOKEN_RE = rf"(?:{LATEX_GREEK_RE}|[A-Za-z](?:_[A-Za-z0-9{{}}]+|\^[A-Za-z0-9{{}}]+)?)"


def chinese_num_to_int(raw: str) -> Optional[int]:
    """Convert simple Chinese chapter numerals (一..九十九) or ASCII digits to int."""
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    if not raw:
        return None
    if raw in CHINESE_NUM_MAP:
        return CHINESE_NUM_MAP[raw]
    if "十" in raw:
        parts = raw.split("十")
        if len(parts) == 2:
            tens = 1 if parts[0] == "" else CHINESE_NUM_MAP.get(parts[0])
            ones = 0 if parts[1] == "" else CHINESE_NUM_MAP.get(parts[1])
            if tens is not None and ones is not None:
                return tens * 10 + ones
    return None


def natural_sort_key(text: str) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def detect_capabilities() -> Dict[str, Any]:
    """Probe available Python libraries and CLI renderers without failing."""
    caps: Dict[str, Any] = {"python_version": sys.version.split()[0], "docx_stdlib_zip": True}
    for mod_name, cap_key in [
        ("pymupdf", "pymupdf"),
        ("pdfplumber", "pdfplumber"),
        ("pypdf", "pypdf"),
        ("PyPDF2", "pypdf2"),
        ("docx", "python_docx"),
        ("yaml", "pyyaml"),
    ]:
        try:
            __import__(mod_name)
            caps[cap_key] = True
        except Exception:
            if cap_key == "pymupdf":
                try:
                    __import__("fitz")
                    caps[cap_key] = True
                except Exception:
                    caps[cap_key] = False
            else:
                caps[cap_key] = False
    for bin_name in ["pdftotext", "pdftoppm", "soffice", "libreoffice", "xelatex", "pdflatex", "bibtex", "tesseract"]:
        caps[bin_name] = shutil.which(bin_name) is not None
    return caps


def read_text_file(path: Path) -> Tuple[str, str, List[str]]:
    """Read text file with UTF-8 -> UTF-8-SIG -> GB18030 -> Latin-1 fallback."""
    warnings: List[str] = []
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc not in ("utf-8", "utf-8-sig"):
                warnings.append(f"Decoded {path.name} with fallback encoding {enc}")
            return text.replace("\r\n", "\n").replace("\r", "\n"), enc, warnings
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace", [f"Lossy UTF-8 decode on {path.name}"]


def extract_docx_text(path: Path) -> Tuple[str, str, List[str]]:
    """Extract text from .docx using python-docx or stdlib zipfile+XML fallback."""
    warnings: List[str] = []
    try:
        import docx  # type: ignore
        doc = docx.Document(str(path))
        lines: List[str] = []
        for para in doc.paragraphs:
            txt = para.text.strip()
            if not txt:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if "heading 1" in style_name or "title" in style_name:
                lines.append(f"# {txt}")
            elif "heading 2" in style_name:
                lines.append(f"## {txt}")
            elif "heading 3" in style_name:
                lines.append(f"### {txt}")
            else:
                lines.append(txt)
        for t_idx, tbl in enumerate(doc.tables, start=1):
            lines.append(f"<!-- DOCX_TABLE_{t_idx} -->")
            for row in tbl.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines), "python-docx", warnings
    except Exception:
        pass

    # Zero-dependency stdlib zipfile + XML fallback
    try:
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with zipfile.ZipFile(str(path), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        lines = []
        body = root.find("w:body", ns)
        if body is None:
            body = root
        for child in body:
            tag = child.tag.split("}")[-1]
            if tag == "p":
                pstyle = ""
                ppr = child.find("w:pPr", ns)
                if ppr is not None:
                    ps = ppr.find("w:pStyle", ns)
                    if ps is not None:
                        pstyle = ps.attrib.get(f"{{{ns['w']}}}val", "").lower()
                txt = "".join(t.text or "" for t in child.findall(".//w:t", ns)).strip()
                if not txt:
                    continue
                if "heading1" in pstyle or pstyle in ("1", "title"):
                    lines.append(f"# {txt}")
                elif "heading2" in pstyle or pstyle == "2":
                    lines.append(f"## {txt}")
                elif "heading3" in pstyle or pstyle == "3":
                    lines.append(f"### {txt}")
                else:
                    lines.append(txt)
            elif tag == "tbl":
                for tr in child.findall("w:tr", ns):
                    cells = []
                    for tc in tr.findall("w:tc", ns):
                        ctext = "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                        cells.append(ctext.replace("\n", " "))
                    if any(cells):
                        lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines), "docx-stdlib-zip", warnings
    except Exception as exc:
        return "", "docx-failed", [f"[UNREADABLE_SOURCE:{path.name}] DOCX extraction failed: {exc}"]


def extract_pdf_pages(path: Path, max_pages: int = 200) -> Tuple[List[Dict[str, Any]], str, bool, List[str]]:
    """Extract PDF text page-by-page using graceful fallback chain."""
    warnings: List[str] = []
    pages: List[Dict[str, Any]] = []
    truncated = False

    # Backend 1: PyMuPDF
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(str(path))
        total = len(doc)
        limit = min(total, max_pages)
        truncated = total > max_pages
        for idx in range(limit):
            txt = (doc[idx].get_text("text") or "").replace("\r\n", "\n")
            garbled = bool(re.search(r"\(cid:\d+\)|[\ue000-\uf8ff]", txt))
            pages.append({
                "page": idx + 1,
                "text": txt,
                "char_count": len(txt.strip()),
                "garbled_glyphs": garbled,
                "ocr_recommended": len(txt.strip()) < 30 or garbled,
            })
        doc.close()
        if truncated:
            warnings.append(f"PDF {path.name} truncated at {max_pages}/{total} pages to protect runtime budget.")
        return pages, "pymupdf", truncated, warnings
    except Exception:
        pass

    # Backend 2: pdfplumber
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(path)) as pdf:
            total = len(pdf.pages)
            limit = min(total, max_pages)
            truncated = total > max_pages
            for idx in range(limit):
                txt = (pdf.pages[idx].extract_text() or "").replace("\r\n", "\n")
                garbled = bool(re.search(r"\(cid:\d+\)|[\ue000-\uf8ff]", txt))
                pages.append({
                    "page": idx + 1,
                    "text": txt,
                    "char_count": len(txt.strip()),
                    "garbled_glyphs": garbled,
                    "ocr_recommended": len(txt.strip()) < 30 or garbled,
                })
        if truncated:
            warnings.append(f"PDF {path.name} truncated at {max_pages}/{total} pages.")
        return pages, "pdfplumber", truncated, warnings
    except Exception:
        pass

    # Backend 3: pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(str(path))
            total = len(reader.pages)
            limit = min(total, max_pages)
            truncated = total > max_pages
            for idx in range(limit):
                txt = (reader.pages[idx].extract_text() or "").replace("\r\n", "\n")
                garbled = bool(re.search(r"\(cid:\d+\)|[\ue000-\uf8ff]", txt))
                pages.append({
                    "page": idx + 1,
                    "text": txt,
                    "char_count": len(txt.strip()),
                    "garbled_glyphs": garbled,
                    "ocr_recommended": len(txt.strip()) < 30 or garbled,
                })
            if truncated:
                warnings.append(f"PDF {path.name} truncated at {max_pages}/{total} pages.")
            return pages, mod_name.lower(), truncated, warnings
        except Exception:
            continue

    # Backend 4: pdftotext CLI
    if shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-l", str(max_pages), str(path), "-"],
                capture_output=True, text=True, timeout=60, check=False
            )
            if proc.returncode == 0:
                raw_pages = proc.stdout.split("\x0c")
                if raw_pages and raw_pages[-1] == "":
                    raw_pages = raw_pages[:-1]
                for idx, txt in enumerate(raw_pages, start=1):
                    txt_clean = txt.replace("\r\n", "\n")
                    garbled = bool(re.search(r"\(cid:\d+\)|[\ue000-\uf8ff]", txt_clean))
                    pages.append({
                        "page": idx,
                        "text": txt_clean,
                        "char_count": len(txt_clean.strip()),
                        "garbled_glyphs": garbled,
                        "ocr_recommended": len(txt_clean.strip()) < 30 or garbled,
                    })
                return pages, "pdftotext", False, warnings
        except Exception as exc:
            warnings.append(f"pdftotext failed on {path.name}: {exc}")

    warnings.append(f"[UNREADABLE_SOURCE:{path.name}] No PDF extractor backend available.")
    return [], "pdf-unavailable", False, warnings


def parse_bibtex(text: str, relpath: str) -> List[Dict[str, Any]]:
    """Lightweight deterministic BibTeX entry parser (stdlib only)."""
    entries: List[Dict[str, Any]] = []
    pattern = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.M)
    matches = list(pattern.finditer(text))
    for i, m in enumerate(matches):
        entry_type = m.group(1).lower()
        if entry_type in ("comment", "preamble", "string"):
            continue
        key = m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end]
        line_no = text[:m.start()].count("\n") + 1
        fields: Dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))", body, re.S):
            fname = fm.group(1).lower()
            fval = (fm.group(2) or fm.group(3) or fm.group(4) or "").strip()
            fields[fname] = re.sub(r"\s+", " ", fval)
        entries.append({
            "key": key,
            "entry_type": entry_type,
            "author": fields.get("author", ""),
            "title": fields.get("title", ""),
            "year": fields.get("year", ""),
            "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "",
            "doi": fields.get("doi", ""),
            "locator": f"{relpath}:L{line_no}",
        })
    return entries


def parse_ris(text: str, relpath: str) -> List[Dict[str, Any]]:
    """Lightweight deterministic RIS reference parser."""
    entries: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {}
    start_line = 1
    for lineno, line in enumerate(text.splitlines(), start=1):
        m = re.match(r"^([A-Z0-9]{2})\s*-\s*(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"entry_type": val, "authors": [], "locator": f"{relpath}:L{lineno}"}
            start_line = lineno
        elif tag == "ER":
            if cur:
                authors = "; ".join(cur.get("authors", []))
                year = cur.get("year", "")
                first_last = cur["authors"][0].split(",")[0].strip() if cur.get("authors") else f"ris_{start_line}"
                key = re.sub(r"\W+", "", first_last).lower() + year
                entries.append({
                    "key": cur.get("id") or key or f"ris_{start_line}",
                    "entry_type": cur.get("entry_type", "misc"),
                    "author": authors,
                    "title": cur.get("title", ""),
                    "year": year,
                    "venue": cur.get("venue", ""),
                    "doi": cur.get("doi", ""),
                    "locator": cur.get("locator", f"{relpath}:L{start_line}"),
                })
            cur = {}
        elif cur:
            if tag in ("AU", "A1"):
                cur["authors"].append(val)
            elif tag in ("TI", "T1"):
                cur["title"] = val
            elif tag in ("PY", "Y1"):
                ym = re.search(r"(19|20)\d{2}", val)
                if ym:
                    cur["year"] = ym.group(0)
            elif tag in ("JO", "JF", "T2"):
                cur["venue"] = val
            elif tag == "DO":
                cur["doi"] = val
            elif tag == "ID":
                cur["id"] = val
    return entries


def classify_file_role(relpath: str, ext: str, text_preview: str) -> str:
    """Classify input file role without blindly trusting directory labels."""
    low = relpath.lower().replace("\\", "/")
    name = os.path.basename(low)
    if name == "case.json":
        return "case_spec"
    if name == "task.md":
        return "task_spec"
    if "workorder" in name or "edit-order" in name or "edit_order" in name:
        return "workorder"
    if ext in (".bib", ".ris"):
        return "bibliography"
    if ext in (".csv", ".tsv"):
        return "data_table"
    if ext in (".yaml", ".yml", ".json"):
        if any(k in name for k in ("rubric", "outline", "config", "meta", "manifest", "spec", "comment", "review")):
            return "metadata"
        return "data_json"
    if ext == ".pdf":
        if any(k in low for k in ("chapter", "thesis", "draft", "manuscript")):
            return "working_chapter_pdf"
        return "reference_pdf"
    # Text/MD/TeX/DOCX: inspect actual content + filename
    has_ch_heading = bool(re.search(
        r"(?m)^(?:#{1,2}\s+|\\chapter\{|第[一二三四五六七八九十\d]+章|Chapter\s+\d+)",
        text_preview
    ))
    if any(k in low for k in ("chapter", "ch0", "ch1", "ch2", "ch3", "ch4", "ch5", "ch_", "chapters/", "sections/", "draft", "thesis", "manuscript")):
        return "working_chapter"
    if any(k in low for k in ("review", "comment", "advisor", "feedback", "revision")):
        return "review_comments"
    if any(k in low for k in ("note", "outline", "plan", "memo", "glossary", "symbol", "term")):
        return "notes"
    if has_ch_heading:
        return "working_chapter"
    return "source_text"


def count_text_metrics(text: str) -> Dict[str, int]:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin_words = len(re.findall(r"[A-Za-z][A-Za-z0-9_-]*", text))
    lines = text.count("\n") + (1 if text else 0)
    return {
        "cjk_chars": cjk,
        "latin_words": latin_words,
        "effective_words": cjk + latin_words,
        "line_count": lines,
    }


def extract_chapter_number_from_heading(heading: str, fallback_filename: str = "") -> Optional[int]:
    """Extract chapter number from heading text or filename."""
    m = re.search(r"(?:^|\s)(?:Chapter|CHAPTER|Ch\.?)\s*(\d+)\b", heading)
    if m:
        return int(m.group(1))
    m = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*章", heading)
    if m:
        return chinese_num_to_int(m.group(1))
    m = re.match(r"^\s*(\d+)(?:\s+[A-Za-z\u4e00-\u9fff]|\.\s+[A-Za-z\u4e00-\u9fff])", heading)
    if m:
        return int(m.group(1))
    if fallback_filename:
        m = re.search(r"(?:ch|chapter|chap)[_\-\s]*0?(\d+)\b", fallback_filename, re.I)
        if m:
            return int(m.group(1))
        m = re.match(r"^0?(\d+)[_\-]", os.path.basename(fallback_filename))
        if m:
            return int(m.group(1))
    return None


def parse_structure_and_elements(text: str, relpath: str, default_chapter: Optional[int] = None) -> Dict[str, Any]:
    """Parse chapters, sections, figures, tables, equations, citations, symbols, acronyms, terms, numbers."""
    lines = text.splitlines()
    chapters: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    equations: List[Dict[str, Any]] = []
    cross_refs: List[Dict[str, Any]] = []
    citations_inline: List[Dict[str, Any]] = []
    references_listed: List[Dict[str, Any]] = []
    symbols: List[Dict[str, Any]] = []
    acronyms: List[Dict[str, Any]] = []
    bilingual_terms: List[Dict[str, Any]] = []
    numbers: List[Dict[str, Any]] = []
    thesis_elements: Set[str] = set()

    current_chapter = default_chapter
    in_references_section = False
    in_notation_table = False

    def tag_elements(title_str: str) -> None:
        tl = title_str.lower()
        if any(k in tl for k in ("abstract", "摘要")):
            thesis_elements.add("abstract")
        if any(k in tl for k in ("introduction", "绪论", "引言")):
            thesis_elements.add("introduction")
        if any(k in tl for k in ("related work", "literature", "文献综述", "相关工作")):
            thesis_elements.add("related_work")
        if any(k in tl for k in ("method", "methodology", "approach", "model", "framework", "方法", "模型", "理论")):
            thesis_elements.add("methodology")
        if any(k in tl for k in ("experiment", "evaluation", "result", "实验", "结果", "仿真", "实证")):
            thesis_elements.add("experiments_results")
        if any(k in tl for k in ("discussion", "analysis", "讨论", "分析")):
            thesis_elements.add("discussion")
        if any(k in tl for k in ("limitation", "threat", "局限", "不足")):
            thesis_elements.add("limitations")
        if any(k in tl for k in ("conclusion", "future work", "结论", "总结与展望", "结语")):
            thesis_elements.add("conclusion")
        if any(k in tl for k in ("reference", "bibliography", "参考文献")):
            thesis_elements.add("references")
        if any(k in tl for k in ("appendix", "附录")):
            thesis_elements.add("appendix")

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        loc = f"{relpath}:L{idx}"

        # Detect Markdown or LaTeX headings
        heading_level = 0
        heading_title = ""
        m_md = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", stripped)
        m_tex = re.match(r"^\\(chapter|section|subsection|subsubsection)\*?\{(.+?)\}", stripped)
        if m_md:
            heading_level = len(m_md.group(1))
            heading_title = m_md.group(2).strip()
        elif m_tex:
            cmd = m_tex.group(1)
            heading_level = {"chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4}[cmd]
            heading_title = m_tex.group(2).strip()
        elif re.match(r"^(?:Chapter\s+\d+|第\s*[一二三四五六七八九十\d]+\s*章)\b", stripped):
            heading_level = 1
            heading_title = stripped

        if heading_level > 0:
            tag_elements(heading_title)
            tl = heading_title.lower()
            in_references_section = any(k in tl for k in ("reference", "bibliography", "参考文献"))
            in_notation_table = any(k in tl for k in ("notation", "symbol", "符号表", "符号说明", "术语与符号"))

            # Section number pattern (e.g. 2.1, 3.2.1)
            sec_m = re.match(r"^(?:Section\s+|第\s*)?(\d+\.\d+(?:\.\d+)?)\s*(?:节)?[\s:：.\-]+(.*)$", heading_title, re.I)
            if heading_level == 1 or re.search(r"(?:Chapter\s+\d+|第\s*[一二三四五六七八九十\d]+\s*章)", heading_title, re.I):
                ch_no = extract_chapter_number_from_heading(heading_title)
                if ch_no is not None:
                    current_chapter = ch_no
                    chapters.append({
                        "chapter_num": ch_no,
                        "title": heading_title,
                        "locator": loc,
                        "line": idx,
                    })
                elif sec_m:
                    sec_id = sec_m.group(1)
                    current_chapter = int(sec_id.split(".")[0])
                    sections.append({
                        "section_id": sec_id,
                        "chapter_num": current_chapter,
                        "level": heading_level,
                        "title": heading_title,
                        "locator": loc,
                        "line": idx,
                    })
                else:
                    sections.append({
                        "section_id": None,
                        "chapter_num": current_chapter,
                        "level": heading_level,
                        "title": heading_title,
                        "locator": loc,
                        "line": idx,
                    })
            else:
                sec_id = sec_m.group(1) if sec_m else None
                if sec_id and current_chapter is None:
                    current_chapter = int(sec_id.split(".")[0])
                sections.append({
                    "section_id": sec_id,
                    "chapter_num": current_chapter,
                    "level": heading_level,
                    "title": heading_title,
                    "locator": loc,
                    "line": idx,
                })

        # Reference entries inside References section
        if in_references_section and stripped:
            rm = re.match(r"^\[(\d+)\]\s*(.+)$", stripped)
            if rm:
                ref_body = rm.group(2).strip()
                ym = re.search(r"\b((?:19|20)\d{2})\b", ref_body)
                references_listed.append({
                    "ref_id": rm.group(1),
                    "raw": ref_body,
                    "year": ym.group(1) if ym else "",
                    "locator": loc,
                })
            elif re.match(r"^[-*]\s+(.+\b(?:19|20)\d{2}\b.*)$", stripped):
                ref_body = re.sub(r"^[-*]\s+", "", stripped)
                ym = re.search(r"\b((?:19|20)\d{2})\b", ref_body)
                references_listed.append({
                    "ref_id": None,
                    "raw": ref_body,
                    "year": ym.group(1) if ym else "",
                    "locator": loc,
                })

        # Notation Markdown table rows (| $\lambda$ | Regularization weight | ...)
        if stripped.startswith("|") and stripped.endswith("|") and not re.match(r"^\|[\s:\-|]+\|$", stripped):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 2:
                c0, c1 = cells[0], cells[1]
                sym_cell = re.match(rf"^\$?({SYMBOL_TOKEN_RE})\$?$", c0)
                if sym_cell and (in_notation_table or "$" in c0 or c0.startswith("\\")) and len(c1) >= 2:
                    if c1.lower() not in ("definition", "meaning", "description", "含义", "说明", "定义"):
                        symbols.append({
                            "symbol": sym_cell.group(1),
                            "definition": c1,
                            "chapter": current_chapter,
                            "locator": loc,
                            "source_kind": "notation_table",
                        })

        # Inline symbol definitions: "$sym$ denotes/represents/is defined as ..." or "$sym$ 表示/定义为/记为 ..."
        for sm in re.finditer(
            rf"(?:\$({SYMBOL_TOKEN_RE})\$|\\\(({SYMBOL_TOKEN_RE})\\\))\s*"
            rf"(?:denotes?|represents?|stands\s+for|is\s+defined\s+as|is\s+the|refers\s+to|表示|代表|定义为|记为|是指|为)\s*"
            rf"([^。.;；,\n]{{2,90}})",
            line
        ):
            sym = sm.group(1) or sm.group(2)
            defn = sm.group(3).strip(" ,.;:：，。")
            if sym and defn:
                symbols.append({
                    "symbol": sym,
                    "definition": defn,
                    "chapter": current_chapter,
                    "locator": loc,
                    "source_kind": "inline_def",
                })

        # Also catch "where $sym$ is ..." / "其中 $sym$ 为 ..."
        for sm in re.finditer(
            rf"(?:where|with|let|其中|设)\s+(?:\$({SYMBOL_TOKEN_RE})\$|\\\(({SYMBOL_TOKEN_RE})\\\))\s*"
            rf"(?:=|is\s+(?:the|a|an)?|denotes?|represents?|表示|为|是|定义为)\s*([^。.;；,\n]{{2,90}})",
            line,
            re.I,
        ):
            sym = sm.group(1) or sm.group(2)
            defn = sm.group(3).strip(" ,.;:：，。")
            if sym and defn:
                symbols.append({
                    "symbol": sym,
                    "definition": defn,
                    "chapter": current_chapter,
                    "locator": loc,
                    "source_kind": "where_clause",
                })

        # Acronym definitions: "Full Name (ACR)" / "中文全称（ACR）" / "ACR (Full Name)"
        for am in re.finditer(r"([A-Za-z][A-Za-z0-9\-/ ]{3,65})\s*[\(（]\s*([A-Z][A-Z0-9\-]{1,9})\s*[\)）]", line):
            full_form = am.group(1).strip()
            acr = am.group(2).strip()
            if acr not in COMMON_NON_ACRONYMS and not acr.isdigit():
                words = full_form.split()
                if len(words) > 1:
                    target_init = acr[0].lower()
                    for wi in range(len(words) - 1, -1, -1):
                        if words[wi][0].lower() == target_init and (len(words) - wi) >= min(len(acr), 2):
                            words = words[wi:]
                            break
                if len(words) > 7:
                    words = words[-6:]
                full_form = " ".join(words)
                acronyms.append({
                    "acronym": acr,
                    "expansion": full_form,
                    "chapter": current_chapter,
                    "locator": loc,
                    "kind": "definition",
                })
        for am in re.finditer(r"([\u4e00-\u9fff]{2,20})\s*[\(（]\s*([A-Za-z][A-Za-z0-9\-/ ]{2,50}?)(?:[,，]\s*([A-Z][A-Z0-9\-]{1,9}))?\s*[\)）]", line):
            zh_term = am.group(1).strip()
            en_part = am.group(2).strip()
            acr_opt = (am.group(3) or "").strip()
            if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", en_part) and en_part not in COMMON_NON_ACRONYMS:
                acronyms.append({
                    "acronym": en_part,
                    "expansion": zh_term,
                    "chapter": current_chapter,
                    "locator": loc,
                    "kind": "definition",
                })
            else:
                bilingual_terms.append({
                    "zh": zh_term,
                    "en": en_part,
                    "acronym": acr_opt,
                    "chapter": current_chapter,
                    "locator": loc,
                })
                if acr_opt and acr_opt not in COMMON_NON_ACRONYMS:
                    acronyms.append({
                        "acronym": acr_opt,
                        "expansion": f"{zh_term} ({en_part})",
                        "chapter": current_chapter,
                        "locator": loc,
                        "kind": "definition",
                    })

        # Figure/Table/Equation definitions (captions or explicit equation tags)
        prose_verb_re = re.compile(
            r"^(?:compares?|shows?|illustrates?|presents?|summarizes?|visualizes?|reports?|lists?|"
            r"indicates?|demonstrates?|depicts?|gives?|displays?|provides?|is|are|was|were|can|also|"
            r"所示|显示|对比了|比较了|给出了|展示了|表明|说明|汇总了|列出了)\b",
            re.I,
        )
        fig_cap = re.match(
            r"^(?:\*\*|!\[.*?\]\(.*?\)\s*)?(?:Figure|Fig\.?|图)\s*(\d+(?:[.\-]\d+)?)(?:\*\*)?\s*(?:[:：—–]|(?:\.\s+|\s+)(?=[^\s]))(.+)$",
            stripped, re.I
        )
        if fig_cap:
            cap_body = fig_cap.group(2).strip("* ")
            has_colon_delim = bool(re.match(r"^(?:\*\*|!\[.*?\]\(.*?\)\s*)?(?:Figure|Fig\.?|图)\s*\d+(?:[.\-]\d+)?(?:\*\*)?\s*[:：—–]", stripped, re.I))
            if has_colon_delim or (not prose_verb_re.match(cap_body) and len(cap_body) <= 120 and not cap_body.endswith(("]", ")"))):
                fid = fig_cap.group(1).replace("-", ".")
                figures.append({"id": fid, "caption": cap_body, "chapter": current_chapter, "locator": loc})
            else:
                fig_cap = None

        tab_cap = re.match(
            r"^(?:\*\*)?(?:Table|Tab\.?|表)\s*(\d+(?:[.\-]\d+)?)(?:\*\*)?\s*(?:[:：—–]|(?:\.\s+|\s+)(?=[^\s]))(.+)$",
            stripped, re.I
        )
        if tab_cap:
            cap_body = tab_cap.group(2).strip("* ")
            has_colon_delim = bool(re.match(r"^(?:\*\*)?(?:Table|Tab\.?|表)\s*\d+(?:[.\-]\d+)?(?:\*\*)?\s*[:：—–]", stripped, re.I))
            if has_colon_delim or (not prose_verb_re.match(cap_body) and len(cap_body) <= 120 and not cap_body.endswith(("]", ")"))):
                tid = tab_cap.group(1).replace("-", ".")
                tables.append({"id": tid, "caption": cap_body, "chapter": current_chapter, "locator": loc})
            else:
                tab_cap = None

        # Equation tags: \tag{2.5}, Eq. (2.5) at line end, (2.5) at end of math line, \label{eq:...}
        for eq_m in re.finditer(r"\\tag\{(\d+(?:[.\-]\d+)?)\}", line):
            equations.append({"id": eq_m.group(1).replace("-", "."), "chapter": current_chapter, "locator": loc, "raw": stripped[:120]})
        if ("=" in line or "$$" in line or "\\[" in line or "\\begin{equation}" in line) and not re.match(r"^[\|\-\s]+$", stripped):
            eq_end = re.search(r"(?:Eq\.?|Equation|式|公式)?\s*[\(（](\d+[.\-]\d+)[\)）]\s*$", stripped)
            if eq_end:
                equations.append({"id": eq_end.group(1).replace("-", "."), "chapter": current_chapter, "locator": loc, "raw": stripped[:120]})
        for lbl_m in re.finditer(r"\\label\{(fig|tab|eq|sec|ch):([^}]+)\}", line):
            kind = lbl_m.group(1)
            label_id = f"{kind}:{lbl_m.group(2)}"
            target_list = {"fig": figures, "tab": tables, "eq": equations, "sec": sections, "ch": chapters}[kind]
            target_list.append({"id": label_id, "label": label_id, "chapter": current_chapter, "locator": loc})

        # Cross-references inside prose (excluding caption lines themselves)
        if not fig_cap:
            for xm in re.finditer(r"(?:Figure|Fig\.?|图)\s*(\d+(?:[.\-]\d+)?)", line, re.I):
                cross_refs.append({"kind": "figure", "target": xm.group(1).replace("-", "."), "chapter": current_chapter, "locator": loc})
        if not tab_cap:
            for xm in re.finditer(r"(?:Table|Tab\.?|表)\s*(\d+(?:[.\-]\d+)?)", line, re.I):
                cross_refs.append({"kind": "table", "target": xm.group(1).replace("-", "."), "chapter": current_chapter, "locator": loc})
        for xm in re.finditer(r"(?:Section|Sec\.?|第)\s*(\d+\.\d+(?:\.\d+)?)\s*(?:节)?", line, re.I):
            if heading_level == 0:
                cross_refs.append({"kind": "section", "target": xm.group(1), "chapter": current_chapter, "locator": loc})
        for xm in re.finditer(r"(?:Equation|Eq\.?|式|公式)\s*[\(（](\d+(?:[.\-]\d+)?)[\)）]", line, re.I):
            if not re.search(r"\(\d+[.\-]\d+\)\s*$", stripped):
                cross_refs.append({"kind": "equation", "target": xm.group(1).replace("-", "."), "chapter": current_chapter, "locator": loc})
        for xm in re.finditer(r"\\(?:eq)?ref\{([^}]+)\}", line):
            cross_refs.append({"kind": "latex_ref", "target": xm.group(1).strip(), "chapter": current_chapter, "locator": loc})

        # Inline citations (skip reference list lines)
        if not in_references_section:
            for cm in re.finditer(r"\\cite[pt]?\{([^}]+)\}", line):
                for ck in [k.strip() for k in cm.group(1).split(",") if k.strip()]:
                    citations_inline.append({"style": "bibtex", "key": ck, "chapter": current_chapter, "locator": loc})
            for cm in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", line):
                citations_inline.append({"style": "numeric", "key": cm.group(1).strip(), "chapter": current_chapter, "locator": loc})
            for cm in re.finditer(r"[\(（]([A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z\-]+|and\s+[A-Z][A-Za-z\-]+))?,\s*(?:19|20)\d{2}[a-z]?)[\)）]", line):
                citations_inline.append({"style": "author_year", "key": cm.group(1).strip(), "chapter": current_chapter, "locator": loc})
            for cm in re.finditer(r"\b([A-Z][A-Za-z\-]+(?:\s+et\s+al\.|\s+and\s+[A-Z][A-Za-z\-]+))\s*[\(（]((?:19|20)\d{2}[a-z]?)[\)）]", line):
                citations_inline.append({"style": "author_year", "key": f"{cm.group(1)}, {cm.group(2)}", "chapter": current_chapter, "locator": loc})

        # Numbers & quantitative data points with context
        if not in_references_section and heading_level == 0:
            for nm in re.finditer(r"(?<![A-Za-z0-9_.])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|ms|s|Hz|kHz|MHz|GHz|dB|GB|MB|KB|TB|nm|um|mm|cm|m|km|kg|g|W|mW|V|A|K|°C|x|×|倍|万|亿|个|篇|例|人|组|epoch|epochs|params|M|B)?(?![A-Za-z0-9_])", line):
                raw_num = nm.group(1).replace(",", "")
                unit = (nm.group(2) or "").strip()
                try:
                    val = float(raw_num)
                except ValueError:
                    continue
                ctx_start = max(0, nm.start() - 32)
                ctx_end = min(len(line), nm.end() + 32)
                ctx = line[ctx_start:ctx_end].strip()
                numbers.append({
                    "raw": nm.group(1) + (unit if unit == "%" else (f" {unit}" if unit else "")),
                    "value": val,
                    "unit": unit,
                    "chapter": current_chapter,
                    "locator": loc,
                    "context": ctx,
                })

    return {
        "chapters": chapters,
        "sections": sections,
        "figures": figures,
        "tables": tables,
        "equations": equations,
        "cross_refs": cross_refs,
        "citations_inline": citations_inline,
        "references_listed": references_listed,
        "symbols": symbols,
        "acronyms": acronyms,
        "bilingual_terms": bilingual_terms,
        "numbers": numbers,
        "thesis_elements": sorted(thesis_elements),
    }


def normalize_definition(defn: str) -> Set[str]:
    low = defn.lower()
    latin = set(re.findall(r"[a-z]{3,}", low)) - {
        "the", "and", "for", "with", "that", "this", "from", "into", "parameter",
        "value", "number", "term", "factor", "scalar", "vector", "matrix", "set",
    }
    cjk_bigrams = set()
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", defn)
    for run in cjk_runs:
        for i in range(len(run) - 1):
            cjk_bigrams.add(run[i:i + 2])
    return latin | cjk_bigrams


def definitions_conflict(d1: str, d2: str) -> bool:
    """Heuristic check for incompatible definitions of the same symbol/acronym."""
    s1 = re.sub(r"\s+", " ", d1.strip().lower())
    s2 = re.sub(r"\s+", " ", d2.strip().lower())
    if not s1 or not s2 or s1 == s2 or s1 in s2 or s2 in s1:
        return False
    t1 = normalize_definition(d1)
    t2 = normalize_definition(d2)
    if not t1 or not t2:
        return s1 != s2
    overlap = len(t1 & t2)
    union = len(t1 | t2)
    jaccard = overlap / max(union, 1)
    return jaccard < 0.25


def extract_output_contract_fields(case_data: Dict[str, Any]) -> List[str]:
    """Extract required output_contract field names regardless of JSON layout."""
    oc = case_data.get("output_contract")
    fields: List[str] = []
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            fields.extend(str(x) for x in oc["required_fields"])
        if isinstance(oc.get("required"), list):
            fields.extend(str(x) for x in oc["required"])
        if isinstance(oc.get("fields"), dict):
            fields.extend(str(k) for k in oc["fields"].keys())
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    fields.append(str(item["name"]))
        if not fields and isinstance(oc.get("properties"), dict):
            fields.extend(str(k) for k in oc["properties"].keys())
        if not fields:
            meta_keys = {"type", "description", "format", "version", "notes", "schema"}
            fields.extend(str(k) for k in oc.keys() if k not in meta_keys)
    # Deduplicate preserving order
    seen: Set[str] = set()
    ordered: List[str] = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


def build_global_registry(files_records: List[Dict[str, Any]], bib_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate symbols, acronyms, bilingual terms, IDs, and detect pre-existing conflicts."""
    sym_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    acr_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    en_to_zh: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    zh_to_en: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for rec in files_records:
        parsed = rec.get("parsed", {})
        for s in parsed.get("symbols", []):
            sym_map[s["symbol"]].append(s)
        for a in parsed.get("acronyms", []):
            acr_map[a["acronym"]].append(a)
        for bt in parsed.get("bilingual_terms", []):
            en_key = re.sub(r"\s+", " ", bt["en"].strip().lower())
            en_to_zh[en_key].append(bt)
            zh_to_en[bt["zh"]].append(bt)

    symbol_registry: List[Dict[str, Any]] = []
    symbol_conflicts: List[Dict[str, Any]] = []
    for sym, defs in sorted(sym_map.items()):
        # Sort by chapter then locator
        defs_sorted = sorted(defs, key=lambda d: (d["chapter"] if d["chapter"] is not None else 999, d["locator"]))
        canonical = defs_sorted[0]
        conflict_entries = []
        for other in defs_sorted[1:]:
            if definitions_conflict(canonical["definition"], other["definition"]):
                conflict_entries.append(other)
        entry = {
            "symbol": sym,
            "canonical_definition": canonical["definition"],
            "first_chapter": canonical["chapter"],
            "first_locator": canonical["locator"],
            "all_definitions": defs_sorted,
            "has_conflict": bool(conflict_entries),
        }
        symbol_registry.append(entry)
        if conflict_entries:
            symbol_conflicts.append({
                "symbol": sym,
                "canonical": {"definition": canonical["definition"], "chapter": canonical["chapter"], "locator": canonical["locator"]},
                "conflicting": [{"definition": c["definition"], "chapter": c["chapter"], "locator": c["locator"]} for c in conflict_entries],
            })

    acronym_registry: List[Dict[str, Any]] = []
    acronym_conflicts: List[Dict[str, Any]] = []
    for acr, defs in sorted(acr_map.items()):
        defs_sorted = sorted(defs, key=lambda d: (d["chapter"] if d["chapter"] is not None else 999, d["locator"]))
        canonical = defs_sorted[0]
        conflicts = [o for o in defs_sorted[1:] if definitions_conflict(canonical["expansion"], o["expansion"])]
        acronym_registry.append({
            "acronym": acr,
            "canonical_expansion": canonical["expansion"],
            "first_chapter": canonical["chapter"],
            "first_locator": canonical["locator"],
            "all_definitions": defs_sorted,
            "has_conflict": bool(conflicts),
        })
        if conflicts:
            acronym_conflicts.append({
                "acronym": acr,
                "canonical": {"expansion": canonical["expansion"], "chapter": canonical["chapter"], "locator": canonical["locator"]},
                "conflicting": [{"expansion": c["expansion"], "chapter": c["chapter"], "locator": c["locator"]} for c in conflicts],
            })

    term_registry: List[Dict[str, Any]] = []
    term_conflicts: List[Dict[str, Any]] = []
    for en_key, occs in sorted(en_to_zh.items()):
        distinct_zh = []
        seen_zh: Set[str] = set()
        for o in occs:
            if o["zh"] not in seen_zh:
                seen_zh.add(o["zh"])
                distinct_zh.append(o)
        term_registry.append({
            "en_canonical": occs[0]["en"],
            "zh_variants": [d["zh"] for d in distinct_zh],
            "occurrences": occs,
            "has_drift": len(distinct_zh) > 1,
        })
        if len(distinct_zh) > 1:
            term_conflicts.append({
                "en_term": occs[0]["en"],
                "zh_variants": [{"zh": d["zh"], "chapter": d["chapter"], "locator": d["locator"]} for d in distinct_zh],
            })

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "symbols": symbol_registry,
        "symbol_conflicts": symbol_conflicts,
        "acronyms": acronym_registry,
        "acronym_conflicts": acronym_conflicts,
        "bilingual_terms": term_registry,
        "term_conflicts": term_conflicts,
        "bibliography_count": len(bib_entries),
        "bibliography_keys": [b["key"] for b in bib_entries],
    }


def parse_csv_summary(text: str, relpath: str) -> Dict[str, Any]:
    """Summarize CSV/TSV columns, row count, and numeric values with line locators."""
    delimiter = "\t" if relpath.lower().endswith(".tsv") else ","
    reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    headers = reader[0] if reader else []
    rows = reader[1:] if len(reader) > 1 else []
    numbers: List[Dict[str, Any]] = []
    for r_idx, row in enumerate(rows, start=2):
        for c_idx, cell in enumerate(row):
            cell_s = cell.strip()
            nm = re.fullmatch(r"([+-]?\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|ms|s|dB|GB|MB)?", cell_s)
            if nm:
                col_name = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx}"
                row_label = row[0].strip() if row else f"row_{r_idx}"
                numbers.append({
                    "raw": cell_s,
                    "value": float(nm.group(1).replace(",", "")),
                    "unit": nm.group(2) or "",
                    "chapter": None,
                    "locator": f"{relpath}:L{r_idx}",
                    "context": f"{row_label} | {col_name}={cell_s}",
                })
    return {"headers": headers, "row_count": len(rows), "numbers": numbers}


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 1: Deterministic thesis & long-document corpus intake.")
    ap.add_argument("--input-dir", required=True, help="Input directory (e.g. /input)")
    ap.add_argument("--work-dir", required=True, help="Working output directory (e.g. /app/work)")
    ap.add_argument("--case-json", default=None, help="Explicit path to case.json (default: <input-dir>/case.json)")
    ap.add_argument("--task-md", default=None, help="Explicit path to task.md (default: <input-dir>/task.md)")
    ap.add_argument("--workorder-json", default=None, help="Explicit path to organizer-edit-workorder.json")
    ap.add_argument("--max-pdf-pages", type=int, default=200, help="Max pages parsed per PDF (default: 200)")
    ap.add_argument("--quiet", action="store_true", help="Suppress verbose stdout summary")
    args = ap.parse_args()

    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    if not input_dir.is_dir():
        print(f"[ERROR] Input directory does not exist: {input_dir}", file=sys.stderr)
        return 2

    capabilities = detect_capabilities()
    warnings: List[str] = []

    # 1. Load case.json
    case_path = Path(args.case_json) if args.case_json else (input_dir / "case.json")
    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        txt, _, w = read_text_file(case_path)
        warnings.extend(w)
        try:
            case_data = json.loads(txt)
        except json.JSONDecodeError as exc:
            warnings.append(f"[MALFORMED_JSON:{case_path.name}] {exc}")
    else:
        warnings.append(f"[MISSING_IN_SOURCE:case.json] Not found at {case_path}")

    # 2. Load task.md
    task_path = Path(args.task_md) if args.task_md else (input_dir / "task.md")
    task_text = ""
    if task_path.is_file():
        task_text, _, w = read_text_file(task_path)
        warnings.extend(w)
    else:
        warnings.append(f"[MISSING_IN_SOURCE:task.md] Not found at {task_path}")

    # 3. Auto-detect organizer-edit-workorder.json (Organizer input repair v1)
    workorder_path: Optional[Path] = Path(args.workorder_json) if args.workorder_json else None
    if workorder_path is None:
        for cand in sorted(input_dir.rglob("*.json")):
            cname = cand.name.lower()
            if "workorder" in cname or "edit-order" in cname or "edit_order" in cname:
                workorder_path = cand
                break
    workorder_data: Dict[str, Any] = {}
    if workorder_path and workorder_path.is_file():
        txt, _, w = read_text_file(workorder_path)
        warnings.extend(w)
        try:
            workorder_data = json.loads(txt)
        except json.JSONDecodeError as exc:
            warnings.append(f"[MALFORMED_JSON:{workorder_path.name}] {exc}")

    # 4. Walk all files under input_dir
    all_files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__")
        for fn in sorted(filenames, key=natural_sort_key):
            if fn.startswith("."):
                continue
            all_files.append(Path(dirpath) / fn)

    files_records: List[Dict[str, Any]] = []
    bibliography_entries: List[Dict[str, Any]] = []
    chapter_coverage: Dict[str, Dict[str, Any]] = {}
    all_elements_found: Set[str] = set()

    for fpath in all_files:
        relpath = fpath.relative_to(input_dir).as_posix()
        ext = fpath.suffix.lower()
        size_bytes = fpath.stat().st_size

        rec: Dict[str, Any] = {
            "relpath": relpath,
            "ext": ext,
            "size_bytes": size_bytes,
            "role": "other",
            "extractor": "skipped",
            "warnings": [],
            "metrics": {},
            "parsed": {},
        }

        if ext in TEXT_EXTENSIONS:
            txt, enc, w = read_text_file(fpath)
            rec["extractor"] = f"text:{enc}"
            rec["warnings"].extend(w)
            rec["role"] = classify_file_role(relpath, ext, txt[:4000])
            rec["metrics"] = count_text_metrics(txt)
            if ext == ".bib":
                bibs = parse_bibtex(txt, relpath)
                bibliography_entries.extend(bibs)
                rec["parsed"] = {"bibtex_entries": bibs}
            elif ext == ".ris":
                ris_entries = parse_ris(txt, relpath)
                bibliography_entries.extend(ris_entries)
                rec["parsed"] = {"ris_entries": ris_entries}
            elif ext in (".csv", ".tsv"):
                csv_info = parse_csv_summary(txt, relpath)
                rec["parsed"] = csv_info
            elif ext == ".json":
                # Keep raw numeric tokens from JSON data files (e.g. experiment_metrics.json)
                rec["parsed"] = parse_structure_and_elements(txt, relpath)
            else:
                default_ch = extract_chapter_number_from_heading("", relpath)
                parsed = parse_structure_and_elements(txt, relpath, default_chapter=default_ch)
                rec["parsed"] = parsed
                all_elements_found.update(parsed.get("thesis_elements", []))
                # Accumulate inline listed references into bibliography pool too
                for ref in parsed.get("references_listed", []):
                    bibliography_entries.append({
                        "key": ref["ref_id"] or f"ref_{len(bibliography_entries) + 1}",
                        "entry_type": "listed_ref",
                        "author": "",
                        "title": ref["raw"],
                        "year": ref.get("year", ""),
                        "venue": "",
                        "doi": "",
                        "locator": ref["locator"],
                    })
                if rec["role"] == "working_chapter":
                    ch_key = f"chapter_{default_ch}" if default_ch is not None else relpath
                    chapter_coverage[ch_key] = {
                        "relpath": relpath,
                        "chapter_num": default_ch,
                        "effective_words": rec["metrics"]["effective_words"],
                        "cjk_chars": rec["metrics"]["cjk_chars"],
                        "latin_words": rec["metrics"]["latin_words"],
                        "sections": len(parsed["sections"]),
                        "figures": len(parsed["figures"]),
                        "tables": len(parsed["tables"]),
                        "equations": len(parsed["equations"]),
                        "citations": len(parsed["citations_inline"]),
                    }
        elif ext in DOCX_EXTENSIONS:
            txt, backend, w = extract_docx_text(fpath)
            rec["extractor"] = backend
            rec["warnings"].extend(w)
            rec["role"] = classify_file_role(relpath, ext, txt[:4000])
            rec["metrics"] = count_text_metrics(txt)
            default_ch = extract_chapter_number_from_heading("", relpath)
            parsed = parse_structure_and_elements(txt, relpath, default_chapter=default_ch)
            rec["parsed"] = parsed
            all_elements_found.update(parsed.get("thesis_elements", []))
        elif ext in PDF_EXTENSIONS:
            pages, backend, truncated, w = extract_pdf_pages(fpath, max_pages=args.max_pdf_pages)
            rec["extractor"] = backend
            rec["truncated"] = truncated
            rec["page_count_extracted"] = len(pages)
            rec["warnings"].extend(w)
            full_pdf_text = "\n\n".join(f"--- PAGE {p['page']} ---\n{p['text']}" for p in pages)
            rec["role"] = classify_file_role(relpath, ext, full_pdf_text[:4000])
            rec["metrics"] = count_text_metrics(full_pdf_text)
            rec["ocr_recommended_pages"] = [p["page"] for p in pages if p.get("ocr_recommended")]
            parsed = parse_structure_and_elements(full_pdf_text, relpath)
            rec["parsed"] = parsed
            all_elements_found.update(parsed.get("thesis_elements", []))
            # Save extracted PDF text cache under work_dir/extracted_pdfs/ for downstream inspection
            if pages:
                cache_dir = work_dir / "extracted_pdfs"
                cache_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", relpath) + ".txt"
                (cache_dir / safe_name).write_text(full_pdf_text, encoding="utf-8")
                rec["extracted_text_cache"] = str((cache_dir / safe_name).as_posix())
        else:
            rec["role"] = "unsupported_or_binary"
            rec["warnings"].append(f"[UNSUPPORTED_FORMAT:{relpath}] Extension '{ext}' is not directly parsed.")

        warnings.extend(rec["warnings"])
        files_records.append(rec)

    # 5. Build Global Registry
    global_registry = build_global_registry(files_records, bibliography_entries)

    # 6. Build Case Brief
    required_contract_fields = extract_output_contract_fields(case_data)
    working_chapters = [r["relpath"] for r in files_records if r["role"] in ("working_chapter", "working_chapter_pdf")]
    review_files = [r["relpath"] for r in files_records if r["role"] == "review_comments"]
    bib_files = [r["relpath"] for r in files_records if r["role"] == "bibliography"]

    case_brief = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir.as_posix()),
        "case_id": case_data.get("case_id", "[MISSING_IN_SOURCE:case_id]"),
        "title": case_data.get("title") or case_data.get("task_title") or "",
        "language": case_data.get("language") or case_data.get("locale") or "auto",
        "degree_or_genre": case_data.get("degree") or case_data.get("genre") or case_data.get("document_type") or "",
        "formatting_rules": case_data.get("formatting_rules") or case_data.get("format_constraints") or case_data.get("constraints") or {},
        "chapter_scope": case_data.get("chapter_scope") or case_data.get("chapters") or [],
        "output_contract_raw": case_data.get("output_contract", {}),
        "required_output_contract_fields": required_contract_fields,
        "has_workorder": bool(workorder_data),
        "workorder_path": workorder_path.relative_to(input_dir).as_posix() if (workorder_path and workorder_path.is_file()) else None,
        "workorder": workorder_data,
        "working_chapter_files": working_chapters,
        "is_sectioned_working_chapters": len(working_chapters) >= 2,
        "review_comment_files": review_files,
        "bibliography_files": bib_files,
        "task_md_excerpt": task_text[:2500],
        "capabilities": capabilities,
        "intake_warnings": warnings,
    }

    # 7. Build Thesis Index
    total_effective_words = sum(r.get("metrics", {}).get("effective_words", 0) for r in files_records if r["role"] in ("working_chapter", "source_text", "working_chapter_pdf"))
    thesis_index = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_id": case_brief["case_id"],
        "file_count": len(files_records),
        "working_chapter_count": len(working_chapters),
        "total_working_effective_words": total_effective_words,
        "detected_thesis_elements": sorted(all_elements_found),
        "chapter_coverage": chapter_coverage,
        "bibliography": bibliography_entries,
        "files": files_records,
        "warnings": warnings,
    }

    # Write outputs with strict UTF-8 LF JSON
    (work_dir / "case_brief.json").write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (work_dir / "thesis_index.json").write_text(json.dumps(thesis_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (work_dir / "global_registry.json").write_text(json.dumps(global_registry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.quiet:
        print(f"[INTAKE OK] case_id={case_brief['case_id']} | files={len(files_records)} | working_chapters={len(working_chapters)}")
        print(f"  workorder={case_brief['workorder_path']} | contract_fields={required_contract_fields}")
        print(f"  symbols={len(global_registry['symbols'])} (conflicts={len(global_registry['symbol_conflicts'])}) | "
              f"acronyms={len(global_registry['acronyms'])} (conflicts={len(global_registry['acronym_conflicts'])}) | "
              f"bilingual_terms={len(global_registry['bilingual_terms'])} (drift={len(global_registry['term_conflicts'])})")
        print(f"  bibliography_entries={len(bibliography_entries)} | warnings={len(warnings)}")
        print(f"  wrote: {work_dir / 'case_brief.json'}, {work_dir / 'thesis_index.json'}, {work_dir / 'global_registry.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
