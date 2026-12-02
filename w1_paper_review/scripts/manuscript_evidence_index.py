#!/usr/bin/env python3
"""Deterministic multi-format manuscript ingestor and evidence indexer.

Reads /input/case.json, /input/task.md, and all actual source files under --input-dir
(PDF, TeX, Markdown, TXT, XML/JATS/TEI, BibTeX, CSV/TSV, JSON) using a stdlib-first
architecture with graceful multi-backend PDF/OCR fallbacks. Produces stable locators
(source_id, page, section_id, paragraph_id, line range) and structured evidence tables
for downstream auditing and verification.
"""

import argparse
import csv
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


INDEX_VERSION = "1.0.0"

SUPPORTED_EXTS = {
    ".pdf", ".tex", ".md", ".markdown", ".txt", ".rst",
    ".xml", ".jats", ".tei", ".html", ".htm",
    ".bib", ".json", ".csv", ".tsv",
}

CANONICAL_FACETS = [
    "factual_verification",
    "citation_support",
    "methodology_design",
    "statistical_reporting",
    "argumentation_logic",
    "academic_norms",
]

FACET_KEYWORDS = {
    "factual_verification": [
        "事实核验", "事实一致", "数值一致", "数据一致", "factual", "consistency",
        "numeric", "table", "figure", "quantitative",
    ],
    "citation_support": [
        "引用支持", "文献引用", "参考文献", "citation", "reference", "bibliography",
    ],
    "methodology_design": [
        "方法设计", "实验设计", "对照", "消融", "method", "methodology",
        "experiment", "ablation", "baseline", "control", "sampling",
    ],
    "statistical_reporting": [
        "统计报告", "显著性", "置信区间", "误差", "样本量", "statistic",
        "significance", "p-value", "confidence interval", "variance", "error bar",
    ],
    "argumentation_logic": [
        "论证链", "逻辑一致", "因果", "外推", "论断", "argument", "logic",
        "causal", "overclaim", "claim", "conclusion", "reasoning",
    ],
    "academic_norms": [
        "学术规范", "可发表性", "伦理", "利益冲突", "数据可用性", "结构完整",
        "norm", "ethic", "irb", "reproducib", "availability", "conflict of interest",
        "structure", "completeness",
    ],
}

SECTION_ROLE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("abstract", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:abstract|摘要|summary)\b", re.I)),
    ("introduction", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:introduction|引言|背景|background\s+and\s+introduction|overview)\b", re.I)),
    ("related_work", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:related\s+work|literature\s+review|prior\s+work|background|相关工作|文献综述)\b", re.I)),
    ("limitations", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:limitations?|threats\s+to\s+validity|局限性?|不足)\b", re.I)),
    ("ethics_coi", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:ethics?|ethical\s+considerations?|broader\s+impact|conflict\s+of\s+interest|competing\s+interests?|funding|伦理|利益冲突)\b", re.I)),
    ("data_availability", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:data\s+availability|code\s+availability|data\s+and\s+code|reproducibility|数据可用性|代码可用性)\b", re.I)),
    ("methods", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:methods?|methodology|materials?\s+and\s+methods?|approach|model|framework|proposed\s+method|algorithm|problem\s+formulation|study\s+design|方法|研究方法|模型)\b", re.I)),
    ("experiments_results", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:experiments?|results?|evaluation|empirical\s+results?|experimental\s+setup|experimental\s+results?|findings|analysis|ablation|实验|结果|评估)\b", re.I)),
    ("discussion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:discussion|讨论)\b", re.I)),
    ("conclusion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:conclusions?|concluding\s+remarks?|summary\s+and\s+conclusion|结论|总结)\b", re.I)),
    ("references", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:references?|bibliography|works\s+cited|参考文献)\b", re.I)),
    ("acknowledgments", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:acknowledg?ments?|致谢)\b", re.I)),
    ("appendix", re.compile(r"^(?:appendix|supplementary|supplement|附录|补充材料)\b", re.I)),
]

METRIC_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("accuracy", re.compile(r"\b(?:top-[15]\s+)?(?:accuracy|acc\.?)\b", re.I)),
    ("f1", re.compile(r"\b(?:macro[-\s]?|micro[-\s]?|weighted[-\s]?)?f1(?:[-\s]?score)?\b", re.I)),
    ("auc", re.compile(r"\b(?:roc[-\s]?|pr[-\s]?)?au[rc](?:roc|pr)?\b", re.I)),
    ("precision", re.compile(r"\bprecision\b", re.I)),
    ("recall", re.compile(r"\brecall\b", re.I)),
    ("sensitivity", re.compile(r"\bsensitivity\b", re.I)),
    ("specificity", re.compile(r"\bspecificity\b", re.I)),
    ("rmse", re.compile(r"\brmse\b", re.I)),
    ("mae", re.compile(r"\bmae\b", re.I)),
    ("mse", re.compile(r"\bmse\b", re.I)),
    ("r2", re.compile(r"\b(?:r\^?2|r-squared|adjusted\s+r2)\b", re.I)),
    ("bleu", re.compile(r"\bbleu(?:-\d+)?\b", re.I)),
    ("rouge", re.compile(r"\brouge(?:-[l12])?\b", re.I)),
    ("map", re.compile(r"\bmAP(?:@\d+)?\b")),
    ("iou", re.compile(r"\b(?:m?IoU)\b", re.I)),
    ("perplexity", re.compile(r"\b(?:perplexity|ppl)\b", re.I)),
    ("error_rate", re.compile(r"\b(?:error\s+rate|wer|cer)\b", re.I)),
    ("latency", re.compile(r"\b(?:latency|inference\s+time|runtime)\b", re.I)),
    ("speedup", re.compile(r"\b(?:speedup|speed-up|faster)\b", re.I)),
    ("loss", re.compile(r"\b(?:loss|cross-entropy)\b", re.I)),
    ("psnr", re.compile(r"\bpsnr\b", re.I)),
    ("ssim", re.compile(r"\bssim\b", re.I)),
    ("sample_size", re.compile(r"\b(?:sample\s+size|participants?|patients?|subjects?|samples?|instances?|examples?|records?)\b", re.I)),
    ("p_value", re.compile(r"\bp\s*[<=>]\s*0?\.\d+", re.I)),
]

STRONG_CAUSAL_RE = re.compile(
    r"\b(?:proves?\s+(?:that|causality|conclusively)|conclusively\s+(?:proves?|demonstrates?|establishes?)|"
    r"definitively\s+(?:proves?|shows?|demonstrates?)|establishes?\s+causality|"
    r"causal\s+effect\s+is\s+proven|guarantees?\s+(?:that|optimal)|directly\s+causes?)\b|"
    r"(?:确证了因果|证明了因果|彻底证明|完全证明|必然导致)",
    re.I,
)

SUPERLATIVE_RE = re.compile(
    r"\b(?:universally\s+(?:outperforms?|superior|optimal)|optimal\s+in\s+all\s+(?:cases|settings|scenarios)|"
    r"solves?\s+completely|always\s+(?:outperforms?|superior|beats?)|"
    r"unprecedented\s+and\s+definitive|eliminates?\s+all\s+errors?)\b|"
    r"(?:在所有情况下均最优|彻底解决|完全消除误差|全面超越所有)",
    re.I,
)

HEDGED_RE = re.compile(
    r"\b(?:suggests?|indicates?|appears?\s+to|may\b|might\b|could\b|consistent\s+with|"
    r"under\s+the\s+tested|within\s+our\s+evaluation|associated\s+with|correlates?\s+with|"
    r"on\s+the\s+evaluated\s+benchmarks?)\b|(?:表明|提示|在实验条件下|相关而非因果)",
    re.I,
)

PLACEHOLDER_RE = re.compile(
    r"(?:\b(?:TODO|TBD|FIXME|XXX)\b|\[(?:insert|citation\s+needed|ref\s+needed|add\s+table|add\s+figure)[^\]]*\]|"
    r"\\ref\{\?+\}|\\cite\{\?+\}|\bLorem\s+ipsum\b|\[\?\?\])",
    re.I,
)

PROPOSED_SUBJECT_RE = re.compile(
    r"\b(?:our\s+(?:method|model|approach|framework|system|algorithm)|we\s+(?:achieve|obtain|reach|observe|report)|"
    r"proposed\s+(?:method|model|approach|framework|system)|this\s+(?:method|model|work|study))\b|"
    r"(?:本文方法|所提方法|我们的模型)",
    re.I,
)

BASELINE_SUBJECT_RE = re.compile(
    r"\b(?:baseline|prior\s+(?:work|method|state-of-the-art)|existing\s+(?:method|model)|"
    r"previous\s+(?:sota|method|work)|control\s+group|standard\s+\w+|compared\s+(?:to|with)|"
    r"versus|vs\.?)\b|(?:基线方法|对照组|现有方法|相比)",
    re.I,
)

DELTA_CUE_RE = re.compile(
    r"(?:\+\s*\d|\b(?:gain|improvement|increase|decrease|reduction|higher\s+by|lower\s+by|outperforms?.*by|improves?.*by)\b|"
    r"\bpercentage\s+points?\b|\bpp\b|(?:提升|提高|降低|增加))",
    re.I,
)


def detect_backends() -> Dict[str, bool]:
    """Check optional PDF and OCR backends without importing heavy modules unnecessarily."""
    import importlib.util

    def has_mod(name: str) -> bool:
        return importlib.util.find_spec(name) is not None

    return {
        "pymupdf": has_mod("pymupdf") or has_mod("fitz"),
        "pdfplumber": has_mod("pdfplumber"),
        "pypdf": has_mod("pypdf") or has_mod("PyPDF2"),
        "pdftotext": shutil.which("pdftotext") is not None,
        "pdftoppm": shutil.which("pdftoppm") is not None,
        "tesseract": shutil.which("tesseract") is not None,
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_garbled_text(text: str) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    cid_hits = len(re.findall(r"\(cid:\d+\)", text))
    fffd_hits = text.count("\ufffd")
    pua_hits = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    total = max(len(text), 1)
    if cid_hits >= 3 or fffd_hits >= 3 or (pua_hits >= 5 and pua_hits / total > 0.01):
        return {
            "cid_hits": cid_hits,
            "replacement_char_hits": fffd_hits,
            "pua_hits": pua_hits,
            "ratio": round((cid_hits * 6 + fffd_hits + pua_hits) / total, 4),
        }
    return None


def ocr_pdf_pages(pdf_path: Path, page_numbers: List[int], max_pages: int) -> Tuple[Dict[int, str], List[Dict[str, Any]]]:
    """Run pdftoppm + tesseract OCR on selected 1-based page numbers if tools exist."""
    results: Dict[int, str] = {}
    warnings: List[Dict[str, Any]] = []
    if not page_numbers:
        return results, warnings
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        warnings.append({
            "code": "OCR_UNAVAILABLE",
            "page": page_numbers[0],
            "message": f"Low-text/scanned pages {page_numbers} detected but pdftoppm/tesseract unavailable.",
        })
        return results, warnings

    selected = page_numbers[:max_pages]
    if len(page_numbers) > max_pages:
        warnings.append({
            "code": "OCR_PAGE_CAP",
            "page": page_numbers[max_pages],
            "message": f"OCR capped at {max_pages} pages out of {len(page_numbers)} scanned pages.",
        })

    with tempfile.TemporaryDirectory() as tmpdir:
        for pno in selected:
            prefix = os.path.join(tmpdir, f"page_{pno}")
            try:
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "200", "-f", str(pno), "-l", str(pno), str(pdf_path), prefix],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=30,
                )
                imgs = sorted(Path(tmpdir).glob(f"page_{pno}*.png"))
                if not imgs:
                    continue
                proc = subprocess.run(
                    ["tesseract", str(imgs[0]), "stdout", "--psm", "6"],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=30,
                )
                txt = proc.stdout.decode("utf-8", errors="replace").strip()
                if txt:
                    results[pno] = txt
            except Exception as exc:
                warnings.append({
                    "code": "OCR_FAILED",
                    "page": pno,
                    "message": f"OCR failed on page {pno}: {exc}",
                })
    return results, warnings


def extract_pdf(pdf_path: Path, backends: Dict[str, bool], max_ocr_pages: int) -> Dict[str, Any]:
    """Extract PDF text page-by-page using graceful multi-backend fallback."""
    pages: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    backend_used = "none"
    low_text_pages: List[int] = []

    if backends.get("pymupdf"):
        try:
            try:
                import pymupdf as fitz  # type: ignore
            except ImportError:
                import fitz  # type: ignore

            doc = fitz.open(str(pdf_path))
            backend_used = "pymupdf"
            for i, page in enumerate(doc, start=1):
                txt = page.get_text("text") or ""
                img_count = len(page.get_images(full=False))
                if len(txt.strip()) < 40 and img_count > 0:
                    low_text_pages.append(i)
                    warnings.append({
                        "code": "LOW_TEXT_PAGE",
                        "page": i,
                        "message": f"Page {i} has only {len(txt.strip())} chars and {img_count} embedded image(s); may be scanned or figure-only.",
                    })
                garble = check_garbled_text(txt)
                if garble:
                    warnings.append({
                        "code": "GARBLED_GLYPHS",
                        "page": i,
                        "message": f"Page {i} contains garbled glyphs/CID/PUA markers: {garble}",
                    })
                pages.append({"page": i, "text": txt, "ocr_used": False})
            doc.close()
        except Exception as exc:
            warnings.append({"code": "BACKEND_ERROR", "page": None, "message": f"pymupdf failed: {exc}"})
            pages = []

    if not pages and backends.get("pdfplumber"):
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(pdf_path)) as pdf:
                backend_used = "pdfplumber"
                for i, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    if len(txt.strip()) < 40:
                        low_text_pages.append(i)
                        warnings.append({
                            "code": "LOW_TEXT_PAGE",
                            "page": i,
                            "message": f"Page {i} extracted <40 chars via pdfplumber.",
                        })
                    garble = check_garbled_text(txt)
                    if garble:
                        warnings.append({
                            "code": "GARBLED_GLYPHS",
                            "page": i,
                            "message": f"Page {i} garbled glyphs detected: {garble}",
                        })
                    pages.append({"page": i, "text": txt, "ocr_used": False})
        except Exception as exc:
            warnings.append({"code": "BACKEND_ERROR", "page": None, "message": f"pdfplumber failed: {exc}"})
            pages = []

    if not pages and backends.get("pypdf"):
        try:
            try:
                from pypdf import PdfReader  # type: ignore
            except ImportError:
                from PyPDF2 import PdfReader  # type: ignore

            reader = PdfReader(str(pdf_path))
            backend_used = "pypdf"
            for i, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                if len(txt.strip()) < 40:
                    low_text_pages.append(i)
                    warnings.append({
                        "code": "LOW_TEXT_PAGE",
                        "page": i,
                        "message": f"Page {i} extracted <40 chars via pypdf.",
                    })
                garble = check_garbled_text(txt)
                if garble:
                    warnings.append({
                        "code": "GARBLED_GLYPHS",
                        "page": i,
                        "message": f"Page {i} garbled glyphs detected: {garble}",
                    })
                pages.append({"page": i, "text": txt, "ocr_used": False})
        except Exception as exc:
            warnings.append({"code": "BACKEND_ERROR", "page": None, "message": f"pypdf failed: {exc}"})
            pages = []

    if not pages and backends.get("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", str(pdf_path), "-"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
            )
            raw_text = proc.stdout.decode("utf-8", errors="replace")
            raw_pages = raw_text.split("\f")
            if raw_pages and not raw_pages[-1].strip():
                raw_pages = raw_pages[:-1]
            backend_used = "pdftotext"
            for i, txt in enumerate(raw_pages, start=1):
                if len(txt.strip()) < 40:
                    low_text_pages.append(i)
                pages.append({"page": i, "text": txt, "ocr_used": False})
        except Exception as exc:
            warnings.append({"code": "BACKEND_ERROR", "page": None, "message": f"pdftotext failed: {exc}"})
            pages = []

    if low_text_pages and max_ocr_pages > 0:
        ocr_texts, ocr_warns = ocr_pdf_pages(pdf_path, low_text_pages, max_ocr_pages)
        warnings.extend(ocr_warns)
        for p in pages:
            if p["page"] in ocr_texts and len(ocr_texts[p["page"]]) > len(p["text"].strip()):
                p["text"] = ocr_texts[p["page"]]
                p["ocr_used"] = True

    if not pages:
        warnings.append({
            "code": "PDF_UNREADABLE",
            "page": None,
            "message": "No available PDF extraction backend succeeded on this file.",
        })
        return {
            "read_status": "failed",
            "backend_used": backend_used,
            "pages": [],
            "warnings": warnings,
        }

    non_empty_pages = sum(1 for p in pages if len(p["text"].strip()) >= 20)
    read_status = "ok" if non_empty_pages == len(pages) else ("partial" if non_empty_pages > 0 else "unreadable")
    return {
        "read_status": read_status,
        "backend_used": backend_used,
        "pages": pages,
        "warnings": warnings,
    }


def extract_xml(xml_path: Path) -> Dict[str, Any]:
    """Extract JATS/TEI/generic XML article text cleanly with section structure."""
    warnings: List[Dict[str, Any]] = []
    try:
        raw = xml_path.read_text(encoding="utf-8", errors="replace")
        root = ET.fromstring(raw)
    except Exception as exc:
        return {
            "read_status": "failed",
            "backend_used": "xml.etree",
            "pages": [],
            "warnings": [{"code": "XML_PARSE_ERROR", "page": None, "message": str(exc)}],
        }

    lines: List[str] = []

    def local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1].lower()

    def iter_text(el: ET.Element) -> str:
        return " ".join(" ".join(el.itertext()).split())

    for elem in root.iter():
        lt = local_tag(elem.tag)
        if lt in ("article-title", "title"):
            txt = iter_text(elem)
            if txt and len(txt) < 250:
                lines.append(f"# {txt}")
                lines.append("")
        elif lt == "abstract":
            lines.append("## Abstract")
            txt = iter_text(elem)
            if txt:
                lines.append(txt)
                lines.append("")
        elif lt == "p":
            txt = iter_text(elem)
            if txt:
                lines.append(txt)
                lines.append("")
        elif lt in ("table-wrap", "fig"):
            label = ""
            caption = ""
            for child in elem:
                clt = local_tag(child.tag)
                if clt == "label":
                    label = iter_text(child)
                elif clt == "caption":
                    caption = iter_text(child)
            if label or caption:
                lines.append(f"{label}: {caption}".strip(": "))
                lines.append("")

    full = "\n".join(lines).strip()
    if not full:
        full = " ".join(" ".join(root.itertext()).split())
    return {
        "read_status": "ok" if full else "unreadable",
        "backend_used": "xml.etree",
        "pages": [{"page": 1, "text": full, "ocr_used": False}],
        "warnings": warnings,
    }


def extract_plain_or_tex(path: Path) -> Dict[str, Any]:
    """Read Markdown, TXT, TeX, RST, HTML, CSV/TSV, or JSON text source."""
    warnings: List[Dict[str, Any]] = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return {
            "read_status": "failed",
            "backend_used": "utf8_text",
            "pages": [],
            "warnings": [{"code": "READ_ERROR", "page": None, "message": str(exc)}],
        }

    ext = path.suffix.lower()
    if ext == ".tex":
        # Strip unescaped LaTeX comments while keeping line alignment.
        cleaned_lines = []
        for line in raw.splitlines():
            m = re.search(r"(?<!\\)%", line)
            cleaned_lines.append(line[: m.start()] if m else line)
        raw = "\n".join(cleaned_lines)
    elif ext == ".json":
        try:
            obj = json.loads(raw)
            lines = flatten_json_manuscript(obj)
            if lines:
                raw = "\n\n".join(lines)
        except Exception as exc:
            warnings.append({"code": "JSON_PARSE_WARN", "page": None, "message": str(exc)})
    elif ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        try:
            rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
            if rows:
                md_lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * len(rows[0])) + " |"]
                for r in rows[1:]:
                    md_lines.append("| " + " | ".join(r) + " |")
                raw = "\n".join(md_lines)
        except Exception as exc:
            warnings.append({"code": "CSV_PARSE_WARN", "page": None, "message": str(exc)})
    elif ext in (".html", ".htm"):
        raw = re.sub(r"<script[^>]*>.*?</script>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<style[^>]*>.*?</style>", " ", raw, flags=re.S | re.I)
        raw = re.sub(r"<h([1-4])[^>]*>(.*?)</h\1>", lambda m: "\n" + "#" * int(m.group(1)) + " " + re.sub(r"<[^>]+>", "", m.group(2)) + "\n", raw, flags=re.S | re.I)
        raw = re.sub(r"</p>|<br\s*/?>|</div>", "\n\n", raw, flags=re.I)
        raw = re.sub(r"<[^>]+>", " ", raw)

    garble = check_garbled_text(raw)
    if garble:
        warnings.append({"code": "GARBLED_GLYPHS", "page": 1, "message": f"Garbled glyphs in text source: {garble}"})

    # Support explicit page breaks (\f or <!-- page N -->)
    if "\f" in raw:
        chunks = raw.split("\f")
        pages = [{"page": i + 1, "text": c, "ocr_used": False} for i, c in enumerate(chunks) if c.strip() or i == 0]
    else:
        page_marker_re = re.compile(r"^\s*(?:<!--\s*page\s+(\d+)\s*-->|---\s*page\s+(\d+)\s*---)\s*$", re.I | re.M)
        matches = list(page_marker_re.finditer(raw))
        if matches:
            pages = []
            for idx, m in enumerate(matches):
                pno = int(m.group(1) or m.group(2))
                start = m.end()
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
                pages.append({"page": pno, "text": raw[start:end], "ocr_used": False})
        else:
            pages = [{"page": 1, "text": raw, "ocr_used": False}]

    if not raw.strip():
        warnings.append({"code": "EMPTY_FILE", "page": 1, "message": "Source file is empty."})
        return {"read_status": "unreadable", "backend_used": "utf8_text", "pages": pages, "warnings": warnings}

    return {"read_status": "ok", "backend_used": "utf8_text", "pages": pages, "warnings": warnings}


def flatten_json_manuscript(obj: Any, prefix: str = "") -> List[str]:
    """Flatten a JSON document representing a paper or reference pack into readable sections."""
    out: List[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and v.strip():
                if k.lower() in ("title", "abstract", "introduction", "methods", "results", "discussion", "conclusion", "references", "limitations", "text", "content", "body"):
                    out.append(f"## {k}\n{v.strip()}")
                else:
                    out.append(f"{prefix}{k}: {v.strip()}")
            elif isinstance(v, list):
                if all(isinstance(x, str) for x in v):
                    out.append(f"## {k}\n" + "\n".join(x.strip() for x in v if x.strip()))
                else:
                    for idx, item in enumerate(v):
                        out.extend(flatten_json_manuscript(item, prefix=f"{k}[{idx}]."))
            elif isinstance(v, dict):
                out.extend(flatten_json_manuscript(v, prefix=f"{k}."))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            out.extend(flatten_json_manuscript(item, prefix=f"[{idx}]."))
    elif isinstance(obj, str) and obj.strip():
        out.append(obj.strip())
    return out


def classify_section_role(heading: str) -> str:
    clean = re.sub(r"^[#*\s]+", "", heading).strip()
    clean = re.sub(r"^\\(?:sub)*section\*?\{(.*)\}$", r"\1", clean).strip()
    for role, pat in SECTION_ROLE_PATTERNS:
        if pat.search(clean):
            return role
    return "body_other"


def detect_heading(line: str, ext: str) -> Optional[Tuple[int, str]]:
    s = line.strip()
    if not s or len(s) > 160:
        return None
    # Markdown heading
    m_md = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", s)
    if m_md:
        return len(m_md.group(1)), m_md.group(2).strip()
    # LaTeX heading
    if ext == ".tex":
        m_tex = re.match(r"^\\(section|subsection|subsubsection)\*?\{(.+?)\}", s)
        if m_tex:
            lvl = {"section": 1, "subsection": 2, "subsubsection": 3}[m_tex.group(1)]
            return lvl, m_tex.group(2).strip()
        if re.match(r"^\\begin\{abstract\}", s):
            return 2, "Abstract"
    # Standalone canonical academic heading (numbered or unnumbered)
    if not s.endswith(".") and not s.endswith(","):
        m_num = re.match(r"^(\d+(?:\.\d+){0,2})\.?\s+([A-Z\u4e00-\u9fff][^\n]{1,90})$", s)
        if m_num:
            cand = m_num.group(2).strip()
            # Avoid matching table/figure captions or sentences with many words
            if not re.match(r"^(?:Table|Figure|Fig\.|Equation|Eq\.)\b", cand, re.I) and len(cand.split()) <= 12:
                lvl = m_num.group(1).count(".") + 1
                return lvl, f"{m_num.group(1)} {cand}"
        for role, pat in SECTION_ROLE_PATTERNS:
            if pat.match(s) and len(s.split()) <= 8:
                return 2, s
    return None


def split_sentences(text: str) -> List[str]:
    """Split a paragraph into sentences while protecting abbreviations and decimals."""
    if not text.strip():
        return []
    protected = re.sub(r"\b(Fig|Eq|Sec|Ref|al|vs|Dr|Prof|No|St|e\.g|i\.e)\.", r"\1<DOT>", text)
    protected = re.sub(r"(\d)\.(\d)", r"\1<DEC>\2", protected)
    parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff\"(\[])", protected)
    out = []
    for p in parts:
        restored = p.replace("<DOT>", ".").replace("<DEC>", ".").strip()
        if restored:
            out.append(restored)
    return out if out else [text.strip()]


def parse_markdown_tables(lines: List[Tuple[int, int, str]], source_id: str, section_id: str) -> List[Dict[str, Any]]:
    """Parse Markdown pipe tables and associate nearby Table N captions."""
    tables: List[Dict[str, Any]] = []
    i = 0
    n = len(lines)
    while i < n:
        pno, lno, txt = lines[i]
        if "|" in txt and i + 1 < n and re.match(r"^\s*\|?[\s:\-]+\|[\s:\-|]+$", lines[i + 1][2]):
            # Check up to 3 lines above for a Table caption
            caption = ""
            label_num = None
            for back in range(1, 4):
                if i - back >= 0:
                    prev_txt = lines[i - back][2].strip()
                    m_cap = re.match(r"^(?:\*\*)?Table\s+(\d+[A-Za-z]?)\s*[:.\-–—]?\s*(.*)", prev_txt, re.I)
                    if m_cap:
                        label_num = m_cap.group(1)
                        caption = prev_txt.strip("*")
                        break
            headers = [c.strip() for c in txt.strip().strip("|").split("|")]
            j = i + 2
            rows = []
            while j < n and "|" in lines[j][2] and lines[j][2].strip().startswith("|") or (j < n and "|" in lines[j][2] and len(lines[j][2].split("|")) >= 2 and not lines[j][2].strip().startswith("#")):
                row_txt = lines[j][2].strip()
                if not row_txt:
                    break
                cells = [c.strip() for c in row_txt.strip("|").split("|")]
                rows.append(cells)
                j += 1
            num_cells = []
            for r_idx, row in enumerate(rows):
                row_label = row[0] if row else f"row_{r_idx+1}"
                for c_idx, cell in enumerate(row):
                    col_hdr = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx+1}"
                    for m_num in re.finditer(r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?)\s*(%|pp|ms|s|x)?\b", cell):
                        num_cells.append({
                            "row": row_label,
                            "col": col_hdr,
                            "raw": m_num.group(0).strip(),
                            "value": float(m_num.group(1)),
                            "unit": m_num.group(2) or ("%" if "%" in col_hdr else ""),
                            "cell": cell,
                        })
            tables.append({
                "table_id": f"{source_id}:T{label_num or (len(tables) + 1)}",
                "label_num": label_num,
                "caption": caption,
                "source_id": source_id,
                "section_id": section_id,
                "page": pno,
                "line_start": lno,
                "line_end": lines[j - 1][1] if j > i else lno,
                "locator": f"{source_id}|p.{pno}|L{lno}-L{lines[j - 1][1] if j > i else lno}",
                "headers": headers,
                "row_count": len(rows),
                "rows_sample": rows[:20],
                "numeric_cells": num_cells,
            })
            i = j
        else:
            i += 1
    return tables


def extract_metrics_from_paragraph(para: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract structured metric mentions with local subject/context hints."""
    metrics: List[Dict[str, Any]] = []
    text = para["text"]
    sentences = para.get("sentences") or [text]
    for sent in sentences:
        # 1. Explicit sample sizes: n = 120, N=500, 120 participants/samples/patients
        for m_n in re.finditer(r"\b([Nn])\s*=\s*(\d{1,3}(?:,\d{3})+|\d+)\b", sent):
            val = float(m_n.group(2).replace(",", ""))
            metrics.append({
                "source_id": para["source_id"],
                "section_id": para["section_id"],
                "section_role": para["section_role"],
                "paragraph_id": para["paragraph_id"],
                "locator": para["locator"],
                "metric_name": "sample_size",
                "raw_value": m_n.group(0),
                "numeric_value": val,
                "unit": "count",
                "subject_role": classify_subject_role(sent, m_n.start(), m_n.end()),
                "context_tokens": extract_context_tokens(sent),
                "snippet": sent[:260],
            })
        # 2. Explicit p-values
        for m_p in re.finditer(r"\bp\s*([<=>≤≥])\s*(-?\d*\.?\d+(?:e-?\d+)?)\b", sent, re.I):
            try:
                val = float(m_p.group(2))
            except ValueError:
                continue
            metrics.append({
                "source_id": para["source_id"],
                "section_id": para["section_id"],
                "section_role": para["section_role"],
                "paragraph_id": para["paragraph_id"],
                "locator": para["locator"],
                "metric_name": "p_value",
                "raw_value": m_p.group(0),
                "numeric_value": val,
                "unit": "p",
                "subject_role": "stat_test",
                "context_tokens": extract_context_tokens(sent),
                "snippet": sent[:260],
            })
        # 3. Named metrics near numbers (within +/- 55 chars in same sentence)
        for metric_name, pat in METRIC_PATTERNS:
            if metric_name in ("sample_size", "p_value"):
                continue
            for m_kw in pat.finditer(sent):
                # Prefer number right after keyword, or shortly before keyword (e.g. "94.2% accuracy")
                win_start = max(0, m_kw.start() - 35)
                win_end = min(len(sent), m_kw.end() + 55)
                window = sent[win_start:win_end]
                # Find closest numeric token in window
                candidates = []
                for m_num in re.finditer(r"(?<![A-Za-z0-9_])(-?\d+(?:\.\d+)?)\s*(%|pp|percentage\s+points?|ms|s|x)?(?![A-Za-z0-9_])", window, re.I):
                    abs_pos = win_start + m_num.start()
                    # Skip years like 2023/2024 unless unit present
                    val_str = m_num.group(1)
                    unit_raw = (m_num.group(2) or "").lower().strip()
                    val = float(val_str)
                    if not unit_raw and 1900 <= val <= 2035 and "." not in val_str:
                        continue
                    # Skip metric name digits like F1, R2, Top-5, BLEU-4, ROUGE-1
                    if m_kw.start() <= abs_pos <= m_kw.end():
                        continue
                    # Skip table/section numbers right before the number
                    pre = sent[max(0, abs_pos - 12):abs_pos]
                    if re.search(r"\b(?:Table|Fig\.?|Figure|Section|Eq\.?|Equation|Step|Layer|Top-)\s*$", pre, re.I):
                        continue
                    dist = min(abs(abs_pos - m_kw.end()), abs((win_start + m_num.end()) - m_kw.start()))
                    # Avoid grabbing uncertainty part of "91.5 ± 0.4%"
                    if re.search(r"(?:±|\+/-|\+-)\s*$", sent[max(0, abs_pos - 5):abs_pos]):
                        continue
                    candidates.append((dist, abs_pos, m_num.group(0).strip(), val, normalize_unit(unit_raw, metric_name, val)))
                if not candidates:
                    continue
                candidates.sort(key=lambda x: x[0])
                _, abs_pos, raw_v, val, unit = candidates[0]
                local_clause = extract_local_clause(sent, abs_pos)
                subj = classify_subject_role(local_clause, 0, len(local_clause))
                if DELTA_CUE_RE.search(local_clause) and unit in ("pp", "%", "x", ""):
                    if re.search(r"(?:\+\s*" + re.escape(raw_v.lstrip("+")) + r"|\b(?:by|gain\s+of|improv\w*\s+of|increas\w*\s+of|reduc\w*\s+of)\s+" + re.escape(raw_v) + r")", local_clause, re.I):
                        subj = "delta_improvement"
                metrics.append({
                    "source_id": para["source_id"],
                    "section_id": para["section_id"],
                    "section_role": para["section_role"],
                    "paragraph_id": para["paragraph_id"],
                    "locator": para["locator"],
                    "metric_name": metric_name,
                    "raw_value": raw_v,
                    "numeric_value": val,
                    "unit": unit,
                    "subject_role": subj,
                    "context_tokens": extract_context_tokens(local_clause),
                    "snippet": sent[:260],
                })
    # Deduplicate identical (paragraph_id, metric_name, raw_value, subject_role)
    seen = set()
    deduped = []
    for m in metrics:
        key = (m["paragraph_id"], m["metric_name"], m["raw_value"], m["subject_role"])
        if key not in seen:
            seen.add(key)
            deduped.append(m)
    return deduped


def normalize_unit(unit_raw: str, metric_name: str, val: float) -> str:
    if unit_raw in ("%",):
        return "%"
    if unit_raw in ("pp", "percentage point", "percentage points"):
        return "pp"
    if unit_raw in ("ms", "s", "x"):
        return unit_raw
    if metric_name in ("accuracy", "precision", "recall", "sensitivity", "specificity", "error_rate") and 1.0 < val <= 100.0:
        return "%"
    if metric_name in ("f1", "auc", "iou", "r2", "ssim") and 0.0 <= val <= 1.0:
        return "ratio"
    return "number"


def extract_local_clause(sent: str, pos: int) -> str:
    """Extract the clause containing pos (bounded by ; , whereas while compared to)."""
    left = max(
        sent.rfind(";", 0, pos),
        sent.rfind(" whereas ", 0, pos),
        sent.rfind(" while ", 0, pos),
        sent.rfind(" compared ", 0, pos),
    )
    right_cands = [idx for idx in (
        sent.find(";", pos),
        sent.find(" whereas ", pos),
        sent.find(" while ", pos),
        sent.find(" compared ", pos),
    ) if idx != -1]
    right = min(right_cands) if right_cands else len(sent)
    return sent[max(0, left):right].strip()


def classify_subject_role(clause: str, start: int, end: int) -> str:
    has_prop = bool(PROPOSED_SUBJECT_RE.search(clause))
    has_base = bool(BASELINE_SUBJECT_RE.search(clause))
    if has_prop and not has_base:
        return "proposed_subject"
    if has_base and not has_prop:
        return "baseline_subject"
    if has_prop and has_base:
        # Whichever appears closer before the number wins
        p_m = list(PROPOSED_SUBJECT_RE.finditer(clause))
        b_m = list(BASELINE_SUBJECT_RE.finditer(clause))
        if p_m and b_m:
            return "proposed_subject" if p_m[-1].end() > b_m[-1].end() else "baseline_subject"
    return "ambiguous_subject"


def extract_context_tokens(text: str) -> List[str]:
    """Extract informative domain/dataset/model tokens for apples-to-apples matching."""
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "our", "method", "model",
        "approach", "results", "table", "figure", "section", "paper", "study", "achieves",
        "achieved", "shows", "show", "using", "across", "over", "than", "under", "test",
        "data", "dataset", "score", "rate", "mean", "average", "accuracy", "precision",
        "recall", "value", "values", "percent", "percentage", "significantly", "improves",
    }
    toks = re.findall(r"\b[A-Za-z][A-Za-z0-9_\-]{2,}\b", text)
    out = []
    for t in toks:
        tl = t.lower()
        if tl not in stop and not tl.isdigit():
            if tl not in out:
                out.append(tl)
    return out[:12]


def parse_bib_file(path: Path) -> List[Dict[str, Any]]:
    """Parse BibTeX entries using stdlib regex."""
    entries: List[Dict[str, Any]] = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return entries
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n\s*\}", raw, re.S):
        entry_type, key, body = m.group(1).lower(), m.group(2).strip(), m.group(3)
        title_m = re.search(r"\btitle\s*=\s*[\{\"](.+?)[\}\"]", body, re.I | re.S)
        year_m = re.search(r"\byear\s*=\s*[\{\"]?(\d{4})[\}\"]?", body, re.I)
        author_m = re.search(r"\bauthor\s*=\s*[\{\"](.+?)[\}\"]", body, re.I | re.S)
        entries.append({
            "entry_type": entry_type,
            "key": key,
            "title": " ".join(title_m.group(1).split()) if title_m else "",
            "year": year_m.group(1) if year_m else "",
            "author": " ".join(author_m.group(1).split()) if author_m else "",
        })
    return entries


def extract_citations_and_refs(
    paragraphs: List[Dict[str, Any]],
    bib_entries: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Index in-text citations (numeric, author-year, LaTeX) and parsed reference entries."""
    in_text: List[Dict[str, Any]] = []
    ref_entries: List[Dict[str, Any]] = []
    styles_seen = set()

    for p in paragraphs:
        role = p["section_role"]
        txt = p["text"]
        if role == "references":
            # Parse individual reference lines/entries
            # Split by lines starting with [N] or N. or \bibitem
            lines = txt.splitlines()
            buf: List[str] = []
            cur_num: Optional[str] = None
            cur_key: Optional[str] = None

            def flush_ref() -> None:
                nonlocal buf, cur_num, cur_key
                joined = " ".join(x.strip() for x in buf if x.strip()).strip()
                if not joined or len(joined) < 12:
                    buf = []
                    cur_num = None
                    cur_key = None
                    return
                yr_m = re.search(r"\b(19\d{2}|20\d{2})[a-z]?\b", joined)
                # First surname guess
                stripped = re.sub(r"^(?:\[\d+\]|\d+\.|\\bibitem(?:\[[^\]]*\])?\{[^}]+\})\s*", "", joined)
                surname_m = re.match(r"([A-Z][A-Za-z'\-]+)", stripped)
                ref_entries.append({
                    "ref_num": cur_num,
                    "key": cur_key,
                    "authors_hint": surname_m.group(1) if surname_m else "",
                    "year": yr_m.group(1) if yr_m else "",
                    "raw_text": joined[:360],
                    "source_id": p["source_id"],
                    "paragraph_id": p["paragraph_id"],
                    "locator": p["locator"],
                })
                buf = []
                cur_num = None
                cur_key = None

            for ln in lines:
                s = ln.strip()
                if not s:
                    continue
                m_br = re.match(r"^\[(\d+)\]\s*(.*)", s)
                m_dot = re.match(r"^(\d+)\.\s+(.*)", s)
                m_bib = re.match(r"^\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}\s*(.*)", s)
                m_ay_ref = re.match(r"^[A-Z][A-Za-z'\-]+,\s+[A-Z]\..*\b(?:19|20)\d{2}[a-z]?\b", s)
                if m_br:
                    flush_ref()
                    cur_num = m_br.group(1)
                    buf = [s]
                elif m_bib:
                    flush_ref()
                    cur_key = m_bib.group(1).strip()
                    buf = [s]
                elif m_dot and (not buf or len(s) > 25):
                    flush_ref()
                    cur_num = m_dot.group(1)
                    buf = [s]
                elif m_ay_ref:
                    flush_ref()
                    buf = [s]
                else:
                    if not buf:
                        # Author-year style single-paragraph ref
                        buf = [s]
                    else:
                        buf.append(s)
            flush_ref()
            continue

        # In-text citations outside References section
        for sent in p.get("sentences", [txt]):
            # LaTeX \cite{a,b}
            for m_lc in re.finditer(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}", sent):
                keys = [k.strip() for k in m_lc.group(1).split(",") if k.strip()]
                if keys:
                    styles_seen.add("latex_cite")
                    in_text.append({
                        "style": "latex_cite",
                        "raw": m_lc.group(0),
                        "keys": keys,
                        "paragraph_id": p["paragraph_id"],
                        "section_role": role,
                        "locator": p["locator"],
                        "sentence": sent[:260],
                    })
            # Numeric brackets [1], [1, 2], [3-5]
            for m_nc in re.finditer(r"\[(\d+(?:\s*[-–—,]\s*\d+)*)\]", sent):
                # Avoid array indices or confidence intervals like [0, 1] or [10, 20]
                pre = sent[max(0, m_nc.start() - 18):m_nc.start()]
                if re.search(r"\b(?:CI|interval|range|in|between|∈)\s*$", pre, re.I):
                    continue
                nums: List[str] = []
                valid = True
                for part in re.split(r"\s*,\s*", m_nc.group(1)):
                    if re.search(r"[-–—]", part):
                        bounds = re.split(r"\s*[-–—]\s*", part)
                        if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
                            a, b = int(bounds[0]), int(bounds[1])
                            if 1 <= a <= b <= 500 and (b - a) <= 30:
                                nums.extend(str(x) for x in range(a, b + 1))
                            else:
                                valid = False
                    elif part.isdigit():
                        v = int(part)
                        if 1 <= v <= 500:
                            nums.append(str(v))
                        else:
                            valid = False
                if valid and nums:
                    styles_seen.add("numeric_bracket")
                    in_text.append({
                        "style": "numeric_bracket",
                        "raw": m_nc.group(0),
                        "keys": nums,
                        "paragraph_id": p["paragraph_id"],
                        "section_role": role,
                        "locator": p["locator"],
                        "sentence": sent[:260],
                    })
            # Author-year citations: (Smith et al., 2022; Jones & Lee, 2021) or Smith et al. (2022)
            for m_ay in re.finditer(
                r"\(([A-Z][A-Za-z'\-]+(?:\s+(?:et\s+al\.?|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?,\s*(?:19|20)\d{2}[a-z]?(?:\s*;\s*[A-Z][A-Za-z'\-]+(?:\s+(?:et\s+al\.?|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?,\s*(?:19|20)\d{2}[a-z]?)*)\)",
                sent,
            ):
                parts = [x.strip() for x in m_ay.group(1).split(";")]
                keys = []
                for part in parts:
                    sm = re.match(r"([A-Z][A-Za-z'\-]+).*?((?:19|20)\d{2}[a-z]?)", part)
                    if sm:
                        keys.append(f"{sm.group(1).lower()}:{sm.group(2)}")
                if keys:
                    styles_seen.add("author_year")
                    in_text.append({
                        "style": "author_year",
                        "raw": m_ay.group(0),
                        "keys": keys,
                        "paragraph_id": p["paragraph_id"],
                        "section_role": role,
                        "locator": p["locator"],
                        "sentence": sent[:260],
                    })
            for m_ay2 in re.finditer(r"\b([A-Z][A-Za-z'\-]+)(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+)?\s*\(((?:19|20)\d{2}[a-z]?)\)", sent):
                # Avoid matching "Table (2020)" or "Figure (2021)"
                if m_ay2.group(1).lower() in ("table", "figure", "section", "equation", "model", "dataset", "version", "release"):
                    continue
                styles_seen.add("author_year")
                in_text.append({
                    "style": "author_year",
                    "raw": m_ay2.group(0),
                    "keys": [f"{m_ay2.group(1).lower()}:{m_ay2.group(2)}"],
                    "paragraph_id": p["paragraph_id"],
                    "section_role": role,
                    "locator": p["locator"],
                    "sentence": sent[:260],
                })

    if not styles_seen:
        style = "none"
    elif len(styles_seen) == 1:
        style = next(iter(styles_seen))
    else:
        style = "mixed"

    return {
        "style": style,
        "in_text_citations": in_text,
        "reference_entries": ref_entries,
        "bib_entries": bib_entries,
    }


def extract_visual_and_eq_refs(paragraphs: List[Dict[str, Any]], parsed_tables: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Index defined Tables/Figures/Equations and all in-text references to them."""
    defined_tables: List[Dict[str, Any]] = list(parsed_tables)
    seen_table_nums = {str(t["label_num"]) for t in defined_tables if t.get("label_num")}
    defined_figures: List[Dict[str, Any]] = []
    seen_fig_nums = set()
    defined_equations: List[Dict[str, Any]] = []
    seen_eq_nums = set()

    ref_tables: List[Dict[str, Any]] = []
    ref_figures: List[Dict[str, Any]] = []
    ref_equations: List[Dict[str, Any]] = []

    for p in paragraphs:
        txt = p["text"]
        if p["section_role"] == "references":
            continue
        lines = txt.splitlines()
        for ln in lines:
            s = ln.strip().strip("*")
            # Caption definitions typically start a line: "Table 1:" / "Table 1." / "Figure 2:" / "\caption{...}"
            m_tcap = re.match(r"^(?:Table|Tab\.?)\s+(\d+[A-Za-z]?)\s*[:.\-–—]\s*(.+)", s, re.I)
            if m_tcap and len(s) >= 12:
                num = m_tcap.group(1)
                if num not in seen_table_nums:
                    seen_table_nums.add(num)
                    defined_tables.append({
                        "table_id": f"{p['source_id']}:T{num}",
                        "label_num": num,
                        "caption": s[:260],
                        "source_id": p["source_id"],
                        "section_id": p["section_id"],
                        "page": p["page"],
                        "paragraph_id": p["paragraph_id"],
                        "locator": p["locator"],
                        "headers": [],
                        "row_count": 0,
                        "rows_sample": [],
                        "numeric_cells": [],
                    })
                continue
            m_fcap = re.match(r"^(?:Figure|Fig\.?)\s+(\d+[A-Za-z]?)\s*[:.\-–—]\s*(.+)", s, re.I)
            if m_fcap and len(s) >= 12:
                num = m_fcap.group(1)
                if num not in seen_fig_nums:
                    seen_fig_nums.add(num)
                    defined_figures.append({
                        "figure_id": f"{p['source_id']}:F{num}",
                        "label_num": num,
                        "caption": s[:260],
                        "source_id": p["source_id"],
                        "section_id": p["section_id"],
                        "page": p["page"],
                        "paragraph_id": p["paragraph_id"],
                        "locator": p["locator"],
                    })
                continue
            # Numbered display equation: "... (1)" at end of a formula-like line
            m_eqdef = re.search(r"(?:=|\+|\\sum|\\int|≤|≥|≈).*\((\d+)\)\s*$", s)
            if m_eqdef:
                num = m_eqdef.group(1)
                if num not in seen_eq_nums:
                    seen_eq_nums.add(num)
                    defined_equations.append({
                        "eq_id": f"{p['source_id']}:Eq{num}",
                        "label_num": num,
                        "source_id": p["source_id"],
                        "page": p["page"],
                        "paragraph_id": p["paragraph_id"],
                        "locator": p["locator"],
                        "snippet": s[:180],
                    })

        # In-text references (skip caption line itself)
        non_caption_lines = []
        for ln in lines:
            st = ln.strip().strip("*")
            if re.match(r"^(?:Table|Tab\.?|Figure|Fig\.?)\s+\d+[A-Za-z]?\s*[:.\-–—]", st, re.I):
                continue
            non_caption_lines.append(ln)
        body_txt = "\n".join(non_caption_lines)

        for m_rt in re.finditer(r"\b(?:Table|Tab\.?)\s+(\d+[A-Za-z]?)\b", body_txt, re.I):
            ref_tables.append({
                "label_num": m_rt.group(1),
                "raw_ref": m_rt.group(0),
                "paragraph_id": p["paragraph_id"],
                "locator": p["locator"],
            })
        for m_rf in re.finditer(r"\b(?:Figure|Fig\.?)\s+(\d+[A-Za-z]?)\b", body_txt, re.I):
            ref_figures.append({
                "label_num": m_rf.group(1),
                "raw_ref": m_rf.group(0),
                "paragraph_id": p["paragraph_id"],
                "locator": p["locator"],
            })
        for m_re in re.finditer(r"\b(?:Equation|Eq\.?)\s*\(?(\d+)\)?\b", body_txt, re.I):
            ref_equations.append({
                "label_num": m_re.group(1),
                "raw_ref": m_re.group(0),
                "paragraph_id": p["paragraph_id"],
                "locator": p["locator"],
            })

    return {
        "defined_tables": defined_tables,
        "defined_figures": defined_figures,
        "defined_equations": defined_equations,
        "referenced_tables": ref_tables,
        "referenced_figures": ref_figures,
        "referenced_equations": ref_equations,
    }


def build_statements_inventory(paragraphs: List[Dict[str, Any]], sections: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Inventory standard methodological, statistical, and academic-norm statements with exact locators."""
    patterns = {
        "limitations": re.compile(r"\b(?:limitation|limitations|threat(?:s)?\s+to\s+validity|caveat|future\s+work|shortcoming)\b|(?:局限性|不足之处)", re.I),
        "ethics_irb": re.compile(r"\b(?:irb|institutional\s+review\s+board|ethics?\s+(?:committee|approval|statement|board)|informed\s+consent|declaration\s+of\s+helsinki|iacuc|ethical\s+considerations?)\b|(?:伦理审查|知情同意|伦理声明)", re.I),
        "conflict_of_interest": re.compile(r"\b(?:conflict(?:s)?\s+of\s+interest|competing\s+interest(?:s)?|no\s+competing\s+financial|declare(?:s)?\s+no\s+conflict)\b|(?:利益冲突)", re.I),
        "funding": re.compile(r"\b(?:funded\s+by|supported\s+by|grant\s+(?:no\.?|number)|funding\s+statement|financial\s+support)\b|(?:基金资助|资助项目)", re.I),
        "data_availability": re.compile(r"\b(?:data\s+availability|dataset(?:s)?\s+(?:are|is)\s+(?:publicly\s+)?available|available\s+at\s+https?://|zenodo|figshare|huggingface|open\s+data)\b|(?:数据可用性|数据公开)", re.I),
        "code_availability": re.compile(r"\b(?:code\s+(?:is|will\s+be)\s+(?:publicly\s+)?available|github\.com|gitlab\.com|reproducibility\s+package|source\s+code\s+available)\b|(?:代码可用性|开源代码)", re.I),
        "statistical_tests": re.compile(r"\b(?:p\s*[<=>]\s*0?\.\d+|t-test|paired\s+t|anova|wilcoxon|mann-whitney|chi-square|kruskal-wallis|bonferroni|holm|fdr|benjamini|bootstrap(?:ped)?\s+test|permutation\s+test|mcnemar)\b|(?:显著性检验|t检验|方差分析)", re.I),
        "uncertainty_bars": re.compile(r"(?:±|\+/-|\b(?:std\.?\s*dev\.?|standard\s+deviation|standard\s+error|95%\s*CI|confidence\s+interval|error\s+bars?|IQR|interquartile\s+range)\b|\(\s*±\s*\d)", re.I),
        "random_seeds_repeats": re.compile(r"\b(?:random\s+seed(?:s)?|\d+\s+(?:independent\s+)?(?:runs?|trials?|seeds?|replicates?|repeats?)|\d+-fold\s+cross[- ]validation|triplicate|averaged\s+over\s+\d+)\b|(?:随机种子|重复实验|交叉验证)", re.I),
        "sample_size_mentions": re.compile(r"\b(?:[Nn]\s*=\s*\d+|\d+\s+(?:participants?|patients?|subjects?|samples?|instances?|examples?|documents?|images?)|sample\s+size)\b|(?:样本量)", re.I),
        "ablation_mentions": re.compile(r"\b(?:ablation\s+(?:study|studies|analysis|experiment)|without\s+component|w/o\s+\w+|sensitivity\s+analysis)\b|(?:消融实验|敏感性分析)", re.I),
        "baseline_mentions": re.compile(r"\b(?:baseline(?:s)?|state-of-the-art|sota|compared\s+(?:against|with|to)\s+\d+|benchmark(?:s|ed)?|competing\s+methods?)\b|(?:基线|对照方法)", re.I),
        "control_group_mentions": re.compile(r"\b(?:control\s+group|placebo|randomized\s+controlled|rct|sham|double-blind|blinded|stratified\s+sampling)\b|(?:对照组|随机对照|盲法)", re.I),
        "train_test_split_mentions": re.compile(r"\b(?:train(?:ing)?[\s/\-]+(?:val(?:idation)?[\s/\-]+)?test\s+split|held-out\s+test|cross[- ]validation|data\s+leakage|patient-level\s+split)\b|(?:训练集|测试集|划分)", re.I),
        "placeholder_markers": PLACEHOLDER_RE,
    }

    inv: Dict[str, List[Dict[str, Any]]] = {k: [] for k in patterns}
    # Section-level hits for limitations/ethics/data_availability
    for sec in sections:
        if sec["canonical_role"] == "limitations":
            inv["limitations"].append({"locator": f"{sec['source_id']}|p.{sec['page_start']}|sec:{sec['section_id']}", "snippet": sec["heading"]})
        elif sec["canonical_role"] == "ethics_coi":
            inv["ethics_irb"].append({"locator": f"{sec['source_id']}|p.{sec['page_start']}|sec:{sec['section_id']}", "snippet": sec["heading"]})
        elif sec["canonical_role"] == "data_availability":
            inv["data_availability"].append({"locator": f"{sec['source_id']}|p.{sec['page_start']}|sec:{sec['section_id']}", "snippet": sec["heading"]})

    for p in paragraphs:
        if p["section_role"] == "references":
            continue
        txt = p["text"]
        for key, pat in patterns.items():
            m = pat.search(txt)
            if m:
                start = max(0, m.start() - 40)
                end = min(len(txt), m.end() + 80)
                inv[key].append({
                    "paragraph_id": p["paragraph_id"],
                    "section_role": p["section_role"],
                    "locator": p["locator"],
                    "match": m.group(0),
                    "snippet": txt[start:end].replace("\n", " "),
                })
    return inv


def extract_claims(paragraphs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract candidate claims from Abstract, Introduction, Results, Discussion, Conclusion."""
    claims: List[Dict[str, Any]] = []
    target_roles = {"abstract", "introduction", "experiments_results", "discussion", "conclusion"}
    idx = 0
    for p in paragraphs:
        if p["section_role"] not in target_roles:
            continue
        for sent in p.get("sentences", []):
            if len(sent) < 25:
                continue
            nums = re.findall(r"(?<![A-Za-z0-9_])-?\d+(?:\.\d+)?(?:\s*(?:%|pp|x|ms|s))?", sent)
            is_causal = bool(STRONG_CAUSAL_RE.search(sent))
            is_super = bool(SUPERLATIVE_RE.search(sent))
            is_hedged = bool(HEDGED_RE.search(sent))
            flags: List[str] = []
            if is_causal:
                flags.append("strong_causal")
            if is_super:
                flags.append("superlative_sota")
            if nums:
                flags.append("quantitative")
            if is_hedged:
                flags.append("hedged_qualified")
            if is_causal:
                modality = "strong_causal"
            elif is_super:
                modality = "superlative_sota"
            elif nums:
                modality = "quantitative"
            elif is_hedged:
                modality = "hedged_qualified"
            elif p["section_role"] in ("abstract", "conclusion"):
                modality = "general"
                flags.append("general")
            else:
                continue
            idx += 1
            claims.append({
                "claim_id": f"C{idx:03d}",
                "section_role": p["section_role"],
                "paragraph_id": p["paragraph_id"],
                "locator": p["locator"],
                "modality": modality,
                "modality_flags": flags,
                "extracted_numbers": nums[:10],
                "sentence": sent[:400],
            })
    return claims


def parse_case_brief(
    input_dir: Path,
    case_path: Optional[Path],
    task_path: Optional[Path],
    sources_meta: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build structured case_brief.json from /input/case.json and /input/task.md."""
    case_obj: Dict[str, Any] = {}
    case_parse_error = None
    if case_path and case_path.is_file():
        try:
            case_obj = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as exc:
            case_parse_error = str(exc)

    task_text = ""
    if task_path and task_path.is_file():
        task_text = task_path.read_text(encoding="utf-8", errors="replace")

    case_id = case_obj.get("case_id") or case_obj.get("id") or "[MISSING_CASE_ID]"
    output_contract = case_obj.get("output_contract")
    required_fields: List[str] = []
    if isinstance(output_contract, dict):
        if isinstance(output_contract.get("required"), list):
            required_fields = [str(x) for x in output_contract["required"]]
        elif isinstance(output_contract.get("required_fields"), list):
            required_fields = [str(x) for x in output_contract["required_fields"]]
        elif isinstance(output_contract.get("properties"), dict):
            required_fields = list(output_contract["properties"].keys())
        elif isinstance(output_contract.get("fields"), dict):
            required_fields = list(output_contract["fields"].keys())
        elif isinstance(output_contract.get("fields"), list):
            required_fields = [str(x.get("name") if isinstance(x, dict) else x) for x in output_contract["fields"]]
        else:
            required_fields = [str(k) for k in output_contract.keys() if k not in ("description", "version", "notes")]
    elif isinstance(output_contract, list):
        required_fields = [str(x.get("name") if isinstance(x, dict) else x) for x in output_contract]

    if "case_id" not in required_fields:
        required_fields.insert(0, "case_id")

    # Detect requested facets from task.md + case.json text
    combined_prompt = json.dumps(case_obj, ensure_ascii=False) + "\n" + task_text
    detected_facets = []
    for facet in CANONICAL_FACETS:
        if any(kw.lower() in combined_prompt.lower() for kw in FACET_KEYWORDS[facet]):
            detected_facets.append(facet)
    if not detected_facets:
        detected_facets = list(CANONICAL_FACETS)

    # Check if case.json mentions explicit filenames not found or mismatches
    label_warnings = []
    declared_files = []
    for key in ("files", "materials", "sources", "documents", "attachments", "paper", "manuscript"):
        val = case_obj.get(key)
        if isinstance(val, str):
            declared_files.append(val)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    declared_files.append(item)
                elif isinstance(item, dict) and item.get("path"):
                    declared_files.append(str(item["path"]))

    indexed_rels = {s["rel_path"].replace("\\", "/") for s in sources_meta}
    indexed_names = {Path(s["rel_path"]).name for s in sources_meta}
    for df in declared_files:
        norm_df = df.replace("\\", "/").lstrip("/")
        if norm_df not in indexed_rels and Path(norm_df).name not in indexed_names:
            label_warnings.append(f"Declared input file '{df}' in case.json was not found under {input_dir}.")

    return {
        "brief_version": INDEX_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": case_id,
        "case_json_present": bool(case_path and case_path.is_file()),
        "case_parse_error": case_parse_error,
        "task_md_present": bool(task_path and task_path.is_file()),
        "task_title": case_obj.get("title") or (task_text.splitlines()[0].lstrip("# ").strip() if task_text.strip() else ""),
        "task_excerpt": task_text[:1200],
        "requested_facets": detected_facets,
        "output_contract_raw": output_contract,
        "required_output_fields": required_fields,
        "source_count": len(sources_meta),
        "primary_sources": [s["source_id"] for s in sources_meta if s["role"] == "primary_manuscript"],
        "reference_sources": [s["source_id"] for s in sources_meta if s["role"] == "reference_material"],
        "label_warnings": label_warnings,
        "runtime_budget": {
            "max_model_requests": 64,
            "max_seconds": 900,
            "max_tokens_per_response": 16384,
            "checkpoint_rule": "Save honest partial /app/output/result.json after automated audit before deep review.",
        },
    }


def infer_source_role(rel_path: str, ext: str, size_bytes: int, is_largest_doc: bool) -> str:
    low = rel_path.lower().replace("\\", "/")
    if ext == ".bib":
        return "bibliography"
    if ext in (".csv", ".tsv"):
        return "tabular_data"
    if any(tok in low for tok in ("supp", "appendix", "si_", "extra")):
        return "supplementary"
    if any(tok in low for tok in ("ref/", "refs/", "references/", "cited/", "literature/")):
        return "reference_material"
    if is_largest_doc and ext in (".pdf", ".tex", ".md", ".markdown", ".txt", ".xml", ".jats", ".tei", ".json"):
        return "primary_manuscript"
    if any(tok in low for tok in ("paper", "manuscript", "draft", "article", "preprint", "submission")):
        return "primary_manuscript"
    return "reference_material"


def index_input_directory(input_dir: Path, max_ocr_pages: int = 15) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Walk --input-dir, parse all sources, and assemble paper_index and case_brief."""
    backends = detect_backends()
    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"

    discovered: List[Path] = []
    if input_dir.is_dir():
        for root, dirnames, filenames in os.walk(input_dir):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__")
            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                fp = Path(root) / fn
                rel = fp.relative_to(input_dir).as_posix()
                if rel in ("case.json", "task.md"):
                    continue
                if fp.suffix.lower() in SUPPORTED_EXTS:
                    discovered.append(fp)

    # Identify largest prose document as primary_manuscript heuristic
    doc_candidates = [p for p in discovered if p.suffix.lower() in (".pdf", ".tex", ".md", ".markdown", ".txt", ".xml", ".jats", ".tei", ".json")]
    largest_doc = max(doc_candidates, key=lambda p: p.stat().st_size, default=None)

    sources_meta: List[Dict[str, Any]] = []
    all_sections: List[Dict[str, Any]] = []
    all_paragraphs: List[Dict[str, Any]] = []
    all_parsed_tables: List[Dict[str, Any]] = []
    bib_entries: List[Dict[str, Any]] = []

    for s_idx, fp in enumerate(discovered, start=1):
        source_id = f"S{s_idx:02d}"
        rel_path = fp.relative_to(input_dir).as_posix()
        ext = fp.suffix.lower()
        sz = fp.stat().st_size
        role = infer_source_role(rel_path, ext, sz, is_largest_doc=(fp == largest_doc))

        if ext == ".bib":
            bibs = parse_bib_file(fp)
            bib_entries.extend(bibs)
            sources_meta.append({
                "source_id": source_id,
                "rel_path": rel_path,
                "ext": ext,
                "size_bytes": sz,
                "sha256": sha256_file(fp),
                "role": role,
                "read_status": "ok" if bibs else "partial",
                "backend_used": "bibtex_regex",
                "page_count": 1,
                "char_count": sz,
                "word_count": len(bibs),
                "line_count": len(fp.read_text(encoding="utf-8", errors="replace").splitlines()),
                "parse_warnings": [],
            })
            continue

        if ext == ".pdf":
            extracted = extract_pdf(fp, backends, max_ocr_pages=max_ocr_pages)
        elif ext in (".xml", ".jats", ".tei"):
            extracted = extract_xml(fp)
        else:
            extracted = extract_plain_or_tex(fp)

        pages = extracted["pages"]
        full_text = "\n".join(p["text"] for p in pages)
        line_tuples: List[Tuple[int, int, str]] = []
        running_line = 0
        for p_obj in pages:
            pno = p_obj["page"]
            for ln in p_obj["text"].splitlines():
                running_line += 1
                line_tuples.append((pno, running_line, ln))

        sources_meta.append({
            "source_id": source_id,
            "rel_path": rel_path,
            "ext": ext,
            "size_bytes": sz,
            "sha256": sha256_file(fp),
            "role": role,
            "read_status": extracted["read_status"],
            "backend_used": extracted["backend_used"],
            "page_count": len(pages),
            "char_count": len(full_text),
            "word_count": len(full_text.split()),
            "line_count": running_line,
            "parse_warnings": extracted["warnings"],
        })

        # Segment into sections and paragraphs
        sec_counter = 1
        cur_sec = {
            "section_id": f"{source_id}:sec_{sec_counter:02d}",
            "source_id": source_id,
            "heading": "Front Matter / Preamble",
            "canonical_role": "title_frontmatter",
            "level": 1,
            "page_start": pages[0]["page"] if pages else 1,
            "page_end": pages[0]["page"] if pages else 1,
            "line_start": 1,
            "line_end": 1,
            "word_count": 0,
            "paragraph_ids": [],
        }
        src_sections = [cur_sec]
        para_buf: List[Tuple[int, int, str]] = []
        para_counter = 0

        def flush_para() -> None:
            nonlocal para_buf, para_counter
            if not para_buf:
                return
            joined = "\n".join(x[2] for x in para_buf).strip()
            if not joined:
                para_buf = []
                return
            para_counter += 1
            pid = f"{source_id}:P{para_counter:03d}"
            p_start = para_buf[0][0]
            l_start = para_buf[0][1]
            l_end = para_buf[-1][1]
            loc = f"{source_id}|p.{p_start}|sec:{cur_sec['canonical_role']}|{pid}|L{l_start}-L{l_end}"
            p_rec = {
                "paragraph_id": pid,
                "source_id": source_id,
                "source_role": role,
                "section_id": cur_sec["section_id"],
                "section_heading": cur_sec["heading"],
                "section_role": cur_sec["canonical_role"],
                "page": p_start,
                "line_start": l_start,
                "line_end": l_end,
                "locator": loc,
                "text": joined,
                "sentences": split_sentences(joined),
            }
            all_paragraphs.append(p_rec)
            cur_sec["paragraph_ids"].append(pid)
            cur_sec["word_count"] += len(joined.split())
            cur_sec["page_end"] = para_buf[-1][0]
            cur_sec["line_end"] = l_end
            para_buf = []

        # Also parse markdown tables across the source lines
        src_md_tables = parse_markdown_tables(line_tuples, source_id, cur_sec["section_id"])
        all_parsed_tables.extend(src_md_tables)

        for pno, lno, raw_ln in line_tuples:
            hd = detect_heading(raw_ln, ext)
            if hd:
                flush_para()
                lvl, title = hd
                sec_counter += 1
                cur_sec = {
                    "section_id": f"{source_id}:sec_{sec_counter:02d}",
                    "source_id": source_id,
                    "heading": title,
                    "canonical_role": classify_section_role(title),
                    "level": lvl,
                    "page_start": pno,
                    "page_end": pno,
                    "line_start": lno,
                    "line_end": lno,
                    "word_count": 0,
                    "paragraph_ids": [],
                }
                src_sections.append(cur_sec)
                continue
            if not raw_ln.strip():
                flush_para()
            else:
                para_buf.append((pno, lno, raw_ln))
        flush_para()

        # Assign accurate section_id to parsed markdown tables
        for tbl in src_md_tables:
            for sc in src_sections:
                if sc["line_start"] <= tbl["line_start"] <= max(sc["line_end"], sc["line_start"]):
                    tbl["section_id"] = sc["section_id"]
                    tbl["section_role"] = sc["canonical_role"]
                    break

        all_sections.extend(src_sections)

    # Extract metrics, claims, visuals/tables, citations, statements across primary manuscripts (and all sources)
    all_metrics: List[Dict[str, Any]] = []
    for p in all_paragraphs:
        if p["section_role"] != "references":
            all_metrics.extend(extract_metrics_from_paragraph(p))

    visuals_and_tables = extract_visual_and_eq_refs(all_paragraphs, all_parsed_tables)
    citations = extract_citations_and_refs(all_paragraphs, bib_entries)
    citations["reference_materials_available"] = [
        s["source_id"] for s in sources_meta if s["role"] == "reference_material"
    ]
    statements_inventory = build_statements_inventory(all_paragraphs, all_sections)
    claims = extract_claims(all_paragraphs)

    case_brief = parse_case_brief(input_dir, case_path, task_path, sources_meta)

    paper_index = {
        "index_version": INDEX_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "case_id": case_brief["case_id"],
        "available_backends": backends,
        "sources": sources_meta,
        "sections": all_sections,
        "paragraphs": all_paragraphs,
        "claims": claims,
        "metrics": all_metrics,
        "visuals_and_tables": visuals_and_tables,
        "citations": citations,
        "statements_inventory": statements_inventory,
    }
    return paper_index, case_brief


def write_json_lf(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main() -> int:
    ap = argparse.ArgumentParser(description="Index manuscript sources and case specification for peer review.")
    ap.add_argument("--input-dir", default="/input", help="Directory containing case.json, task.md, and source files.")
    ap.add_argument("--out-index", default="/app/work/paper_index.json", help="Output path for paper_index.json.")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output path for case_brief.json.")
    ap.add_argument("--max-ocr-pages", type=int, default=15, help="Maximum scanned PDF pages to OCR via tesseract.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        print(f"ERROR: input directory does not exist: {input_dir}", file=sys.stderr)
        return 1

    paper_index, case_brief = index_input_directory(input_dir, max_ocr_pages=args.max_ocr_pages)
    write_json_lf(Path(args.out_index), paper_index)
    write_json_lf(Path(args.out_brief), case_brief)

    print(
        f"[OK] Indexed case_id={case_brief['case_id']} | "
        f"sources={len(paper_index['sources'])} | "
        f"sections={len(paper_index['sections'])} | "
        f"paragraphs={len(paper_index['paragraphs'])} | "
        f"metrics={len(paper_index['metrics'])} | "
        f"claims={len(paper_index['claims'])} | "
        f"tables={len(paper_index['visuals_and_tables']['defined_tables'])} | "
        f"refs={len(paper_index['citations']['reference_entries'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
