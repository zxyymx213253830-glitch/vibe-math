#!/usr/bin/env python3
"""Deterministic multi-format source intake and locator indexer for Academic Mindmaps.

Reads /input/case.json, /input/task.md, and all actual source files under /input/
(PDF, Markdown, TXT, LaTeX, XML/JATS, HTML, DOCX, JSON/JSONL, CSV/TSV) with graceful
multi-backend fallbacks. Assigns stable locators (source_id, section_id, paragraph_id,
page, line_start, line_end), extracts structural outlines, quantitative metrics,
citations, relation cues, limitation/risk signals, and readability/conflict warnings.

Python 3.8+ standard library baseline; uses optional accelerators if installed.
"""

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple


SUPPORTED_EXTS = {
    ".pdf",
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".tex",
    ".xml",
    ".nxml",
    ".jats",
    ".html",
    ".htm",
    ".docx",
    ".json",
    ".jsonl",
    ".csv",
    ".tsv",
}

ROLE_PATTERNS: List[Tuple[str, List[str]]] = [
    ("references", [r"\breferences?\b", r"\bbibliography\b", r"\backnowledg", r"\bappendix\b", r"参考文献", r"致谢", r"附录"]),
    ("abstract", [r"\babstract\b", r"\bexecutive summary\b", r"\boverview\b", r"摘要", r"概要", r"概述"]),
    ("limitations", [r"\blimitation", r"\bthreats? to validity\b", r"\bcaveat", r"\bfuture work\b", r"\bresearch gap", r"\brisks?\b", r"局限", r"不足", r"研究空白", r"风险", r"未来工作", r"挑战"]),
    ("conclusion", [r"\bconclusion", r"\bsummary\b", r"\btakeaway", r"\bclosing\b", r"结论", r"总结", r"小结"]),
    ("results", [r"\bresults?\b", r"\bfindings?\b", r"\bperformance\b", r"\bablation", r"\bempirical\b", r"实验结果", r"结果", r"发现", r"性能", r"消融", r"对比分析"]),
    ("experiments", [r"\bexperiment", r"\bevaluation\b", r"\bsetup\b", r"\bdataset", r"\bbenchmark", r"\bprotocol\b", r"实验设置", r"实验设计", r"实验", r"评测", r"数据集", r"基准"]),
    ("methods", [r"\bmethod", r"\bapproach\b", r"\bframework\b", r"\barchitecture\b", r"\balgorithm", r"\bmodel\b", r"\bdesign\b", r"\bsystem\b", r"方法", r"架构", r"模型", r"算法", r"技术路线", r"研究方案"]),
    ("related_work", [r"\brelated work", r"\bliterature", r"\bprior work", r"\bsurvey\b", r"\btaxonomy\b", r"相关工作", r"文献综述", r"综述", r"研究现状", r"分类"]),
    ("discussion", [r"\bdiscussion\b", r"\bimplication", r"\banalysis\b", r"讨论", r"启示", r"深入分析"]),
    ("tasks_milestones", [r"\bmilestone", r"\bschedule\b", r"\btimeline\b", r"\bdeliverable", r"\btask", r"\baction item", r"\broadmap\b", r"里程碑", r"排期", r"进度", r"任务", r"待办", r"交付物", r"路线图"]),
    ("decisions", [r"\bdecision", r"\bconsensus\b", r"\bdisagreement", r"\bagenda\b", r"\bminutes\b", r"决策", r"决议", r"分歧", r"议题", r"会议纪要"]),
    ("introduction", [r"\bintroduction\b", r"\bbackground\b", r"\bmotivation\b", r"\bproblem\b", r"\bobjective", r"引言", r"背景", r"动机", r"研究问题", r"问题定义", r"目标"]),
]

NON_SUBSTANTIVE_ROLES = {"references"}

RELATION_CUE_PATTERNS: List[Tuple[str, str]] = [
    ("conflicts_with", r"\b(contradicts?|conflicts? with|inconsistent with|disagrees? with|contrary to|incompatible with)\b|(矛盾|冲突|不一致|分歧|相悖)"),
    ("contrasts_with", r"\b(outperforms?|whereas|in contrast|compared (to|with)|versus|\bvs\.?\b|unlike|superior to|inferior to)\b|(相比|对比|优于|劣于|然而|相反|区别于)"),
    ("causes", r"\b(causes?|leads? to|results? in|triggers?|induces?|drives?|reduces? .* by|improves? .* by|increases? .* by)\b|(导致|引起|促使|带来|使得|降低.*%|提升.*%)"),
    ("depends_on", r"\b(depends? on|requires?|relies? on|prerequisite|conditioned on|blocked by|assumes?)\b|(依赖|需要|前提|受限于|基于)"),
    ("supports", r"\b(supports?|confirms?|validates?|corroborates?|consistent with|demonstrates? that|evidence for)\b|(支持|证实|验证|一致|表明)"),
    ("precedes", r"\b(prior to|followed by|before|afterward|then|next stage|phase \d|step \d)\b|(首先|其次|随后|然后|之后|阶段|前置)"),
    ("mitigates", r"\b(mitigates?|alleviates?|resolves?|addresses?|prevents?|counteracts?)\b|(缓解|解决|应对|规避|克服)"),
]

LIMITATION_CUE_RE = re.compile(
    r"\b(limitation|caveat|shortcoming|drawback|risk|bottleneck|future work|open question|gap|fails? to|cannot|does not|not reported|unknown|uncertain|deadline|blocker)\b"
    r"|(局限|不足|缺点|风险|瓶颈|未来工作|空白|未能|无法|未报告|未知|不确定|截止|阻塞)",
    re.IGNORECASE,
)

METRIC_RE = re.compile(
    r"(?:"
    r"(?:[pP]\s*[<=>≤≥]\s*0?\.\d+(?:e-?\d+)?)"
    r"|(?:(?:F1|AUC|ROC|BLEU|ROUGE|ACC|accuracy|precision|recall|MAE|RMSE|MSE|R2|R\^2|SNR|PSNR|SSIM|n|N)\s*[=≈:]\s*\d+(?:\.\d+)?%?)"
    r"|(?:\b\d+(?:\.\d+)?\s*(?:%|percent|x|×|ms|s|sec|min|h|hr|hours?|days?|weeks?|months?|Hz|kHz|MHz|GHz|KB|MB|GB|TB|nm|um|mm|cm|m|km|mg|g|kg|K|°C|dB|W|mW|V|mV|A|mA|tokens?|params?|k|M|B|万|亿|倍|毫秒|秒|小时|天|周|月)(?![A-Za-z0-9_]))"
    r"|(?:[±]\s*\d+(?:\.\d+)?%?)"
    r"|(?:\$\d+(?:\.\d+)?\s*[KMBkmb]?(?![A-Za-z0-9_]))"
    r")",
    re.IGNORECASE,
)

CITATION_RE = re.compile(
    r"(?:\[\d+(?:\s*[-–,]\s*\d+)*\])"
    r"|(?:\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?,?\s*(?:19|20)\d{2}[a-z]?(?:;\s*[A-Z][A-Za-z\-]+(?:\s+et\s+al\.)?,?\s*(?:19|20)\d{2}[a-z]?)*\))"
    r"|(?:\\cite[a-z]*\{[^}]+\})"
)

GARBLE_RE = re.compile(r"\(cid:\d+\)|\ufffd|[\ue000-\uf8ff]")

CONFLICT_METRIC_ANCHOR_RE = re.compile(
    r"\b(accuracy|f1|precision|recall|auc|latency|throughput|error rate|sample size|budget|deadline|准确率|精确率|召回率|延迟|吞吐量|样本量|预算)\b"
    r"[^.;。\n]{0,40}?(\d+(?:\.\d+)?\s*(?:%|ms|s|x|×|GB|MB|万|亿)?)",
    re.IGNORECASE,
)


class _SimpleHTMLTextParser(HTMLParser):
    """Lightweight stdlib HTML-to-blocks parser."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: List[Tuple[str, str]] = []
        self._tag_stack: List[str] = []
        self._buf: List[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        self._tag_stack.append(t)
        if t in ("script", "style", "noscript"):
            self._skip = True
        if t in ("h1", "h2", "h3", "h4", "p", "li", "tr", "div", "section", "title"):
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("h1", "h2", "h3", "h4", "p", "li", "tr", "title"):
            self._flush(tag_hint=t)
        if self._tag_stack and self._tag_stack[-1] == t:
            self._tag_stack.pop()
        if t in ("script", "style", "noscript"):
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)

    def _flush(self, tag_hint: str = "p") -> None:
        txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if txt:
            self.blocks.append((tag_hint, txt))


def _sha256_prefix(path: str, n: int = 12) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:n]


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _detect_environment() -> Dict[str, Any]:
    caps: Dict[str, Any] = {
        "python_version": sys.version.split()[0],
        "python_modules": {
            "pymupdf": _has_module("pymupdf") or _has_module("fitz"),
            "pdfplumber": _has_module("pdfplumber"),
            "pypdf": _has_module("pypdf") or _has_module("PyPDF2"),
            "python_docx": _has_module("docx"),
            "matplotlib": _has_module("matplotlib"),
            "PIL": _has_module("PIL"),
            "cairosvg": _has_module("cairosvg"),
        },
        "cli_tools": {
            "pdftotext": shutil.which("pdftotext") is not None,
            "pdftoppm": shutil.which("pdftoppm") is not None,
            "tesseract": shutil.which("tesseract") is not None,
            "rsvg-convert": shutil.which("rsvg-convert") is not None,
            "inkscape": shutil.which("inkscape") is not None,
            "fc-list": shutil.which("fc-list") is not None,
        },
        "cjk_fonts_detected": [],
    }
    if caps["cli_tools"]["fc-list"]:
        try:
            proc = subprocess.run(
                ["fc-list", ":lang=zh", "family"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0:
                fams = sorted({line.split(",")[0].strip() for line in proc.stdout.splitlines() if line.strip()})
                caps["cjk_fonts_detected"] = fams[:15]
        except Exception:
            pass
    return caps


def _classify_section_role(heading: str) -> str:
    h = heading.strip()
    for role, pats in ROLE_PATTERNS:
        for pat in pats:
            if re.search(pat, h, re.IGNORECASE):
                return role
    return "general"


def _detect_language(text: str) -> str:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    total = cjk + latin
    if total == 0:
        return "en"
    cjk_ratio = cjk / float(total)
    if cjk_ratio >= 0.35 and latin >= 60 and cjk_ratio <= 0.80:
        return "bilingual"
    if cjk_ratio >= 0.20:
        return "zh"
    return "en"


def _infer_archetype(task_text: str, case_data: Dict[str, Any], source_count: int, roles_seen: List[str]) -> str:
    explicit = str(case_data.get("archetype") or case_data.get("mindmap_type") or "").strip().lower()
    valid = {
        "single_paper",
        "literature_survey",
        "experiment_plan",
        "project_plan",
        "meeting_decisions",
        "concept_taxonomy",
    }
    if explicit in valid:
        return explicit
    combined = (task_text + " " + json.dumps(case_data, ensure_ascii=False)).lower()
    if re.search(r"meeting|minutes|decision|action item|会议|纪要|决议|议题|分歧", combined):
        return "meeting_decisions"
    if re.search(r"project plan|milestone|roadmap|deliverable|gantt|项目计划|里程碑|排期|负责人|推进图", combined):
        return "project_plan"
    if re.search(r"experiment(al)? (plan|design|protocol)|ablation plan|实验方案|实验设计|对照|判定标准", combined):
        return "experiment_plan"
    if re.search(r"survey|review|taxonomy|multi-paper|综述|多篇文献|知识体系|概念关系|概念分层", combined) or source_count >= 2:
        if re.search(r"concept|knowledge|taxonomy|概念|知识体系", combined) and source_count == 1:
            return "concept_taxonomy"
        return "literature_survey"
    if "tasks_milestones" in roles_seen and "decisions" in roles_seen:
        return "meeting_decisions"
    return "single_paper"


def _extract_contract_fields(case_data: Dict[str, Any]) -> Tuple[List[str], Any]:
    raw_oc = case_data.get("output_contract")
    fields: List[str] = []
    if isinstance(raw_oc, dict):
        if isinstance(raw_oc.get("required_fields"), list):
            fields = [str(x) for x in raw_oc["required_fields"] if x]
        elif isinstance(raw_oc.get("required"), list):
            fields = [str(x) for x in raw_oc["required"] if x]
        elif isinstance(raw_oc.get("fields"), list):
            for item in raw_oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    fields.append(str(item["name"]))
        elif isinstance(raw_oc.get("properties"), dict):
            fields = [str(k) for k in raw_oc["properties"].keys()]
        else:
            # Flat key->spec mapping
            meta_keys = {"format", "description", "version", "notes", "schema"}
            fields = [str(k) for k in raw_oc.keys() if k not in meta_keys]
    elif isinstance(raw_oc, list):
        for item in raw_oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
    # Deduplicate preserving order
    seen = set()
    uniq = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            uniq.append(f)
    return uniq, raw_oc


def _extract_signals(text: str) -> Dict[str, Any]:
    metrics = []
    for m in METRIC_RE.finditer(text):
        tok = re.sub(r"\s+", " ", m.group(0)).strip()
        if tok and tok not in metrics:
            metrics.append(tok)
    citations = []
    for m in CITATION_RE.finditer(text):
        tok = m.group(0).strip()
        if tok and tok not in citations:
            citations.append(tok)
    rel_cues = []
    for rel_type, pat in RELATION_CUE_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            rel_cues.append(rel_type)
    lim_cues = bool(LIMITATION_CUE_RE.search(text))
    garble_hits = GARBLE_RE.findall(text)
    return {
        "metrics": metrics[:25],
        "citations": citations[:25],
        "relation_cues": rel_cues,
        "has_limitation_or_risk_cue": lim_cues,
        "garble_count": len(garble_hits),
    }


def _looks_like_heading(line: str) -> Tuple[bool, int]:
    s = line.strip()
    if not s or len(s) > 120:
        return False, 0
    # Markdown headings
    m = re.match(r"^(#{1,6})\s+(.+)$", s)
    if m:
        return True, len(m.group(1))
    # Numbered academic headings: 1. Intro / 2.1 Methods / 3.1.2 Setup
    m = re.match(r"^(\d+(?:\.\d+){0,2})[\.\s]\s*([A-Za-z\u4e00-\u9fff][^\n]{1,90})$", s)
    if m and not s.endswith(".") and len(s) <= 85:
        depth = m.group(1).count(".") + 1
        return True, depth
    # Chinese major headings: 一、 / （一） / 第X章
    if re.match(r"^(第[一二三四五六七八九十\d]+[章节部分]|[一二三四五六七八九十]+[、.])\s*\S+", s) and len(s) <= 60:
        return True, 1
    if re.match(r"^[（(][一二三四五六七八九十\d]+[)）]\s*\S+", s) and len(s) <= 60:
        return True, 2
    # Short all-caps headings in PDFs (ABSTRACT, INTRODUCTION, METHODS, LIMITATIONS)
    if re.match(r"^[A-Z][A-Z0-9\s\-:&/]{3,50}$", s) and not re.search(r"\d{3,}", s):
        if _classify_section_role(s) != "general" or len(s.split()) <= 5:
            return True, 1
    return False, 0


def _ocr_pdf_page(pdf_path: str, page_index_0: int, has_pymupdf: bool, has_pdftoppm: bool, has_tesseract: bool) -> Optional[str]:
    if not has_tesseract:
        return None
    with tempfile.TemporaryDirectory() as td:
        img_path = os.path.join(td, "page.png")
        rendered = False
        if has_pymupdf:
            try:
                try:
                    import pymupdf as fitz_mod
                except ImportError:
                    import fitz as fitz_mod
                doc = fitz_mod.open(pdf_path)
                pix = doc[page_index_0].get_pixmap(dpi=200)
                pix.save(img_path)
                doc.close()
                rendered = os.path.isfile(img_path)
            except Exception:
                rendered = False
        if not rendered and has_pdftoppm:
            try:
                out_prefix = os.path.join(td, "pg")
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "200", "-f", str(page_index_0 + 1), "-l", str(page_index_0 + 1), pdf_path, out_prefix],
                    capture_output=True,
                    timeout=30,
                )
                for fn in os.listdir(td):
                    if fn.startswith("pg") and fn.endswith(".png"):
                        img_path = os.path.join(td, fn)
                        rendered = True
                        break
            except Exception:
                rendered = False
        if not rendered:
            return None
        try:
            proc = subprocess.run(
                ["tesseract", img_path, "stdout", "-l", "eng+chi_sim"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                proc = subprocess.run(
                    ["tesseract", img_path, "stdout"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            return None
    return None


def _parse_pdf(path: str, env: Dict[str, Any], allow_ocr: bool, max_chars: int) -> Dict[str, Any]:
    pages: List[Dict[str, Any]] = []
    backend = "none"
    warnings: List[Dict[str, Any]] = []

    # 1) PyMuPDF
    if env["python_modules"]["pymupdf"]:
        try:
            try:
                import pymupdf as fitz_mod
            except ImportError:
                import fitz as fitz_mod
            doc = fitz_mod.open(path)
            if doc.is_encrypted:
                doc.close()
                return {
                    "backend": "pymupdf",
                    "page_count": 0,
                    "pages": [],
                    "warnings": [{"tag": "[UNREADABLE]", "reason": "encrypted_pdf", "detail": "PDF is encrypted and cannot be read without password"}],
                    "unreadable": True,
                }
            backend = "pymupdf"
            for i, pg in enumerate(doc):
                txt = pg.get_text("text") or ""
                pages.append({"page": i + 1, "text": txt, "method": "pymupdf"})
            doc.close()
        except Exception as e:
            warnings.append({"tag": "[UNREADABLE]", "reason": "pymupdf_error", "detail": str(e)})

    # 2) pdfplumber
    if not pages and env["python_modules"]["pdfplumber"]:
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                backend = "pdfplumber"
                for i, pg in enumerate(pdf.pages):
                    txt = pg.extract_text() or ""
                    pages.append({"page": i + 1, "text": txt, "method": "pdfplumber"})
        except Exception as e:
            warnings.append({"tag": "[UNREADABLE]", "reason": "pdfplumber_error", "detail": str(e)})

    # 3) pypdf / PyPDF2
    if not pages and env["python_modules"]["pypdf"]:
        try:
            try:
                import pypdf as pypdf_mod
            except ImportError:
                import PyPDF2 as pypdf_mod
            reader = pypdf_mod.PdfReader(path)
            if getattr(reader, "is_encrypted", False):
                return {
                    "backend": "pypdf",
                    "page_count": 0,
                    "pages": [],
                    "warnings": [{"tag": "[UNREADABLE]", "reason": "encrypted_pdf", "detail": "PDF is encrypted"}],
                    "unreadable": True,
                }
            backend = "pypdf"
            for i, pg in enumerate(reader.pages):
                txt = pg.extract_text() or ""
                pages.append({"page": i + 1, "text": txt, "method": "pypdf"})
        except Exception as e:
            warnings.append({"tag": "[UNREADABLE]", "reason": "pypdf_error", "detail": str(e)})

    # 4) pdftotext CLI
    if not pages and env["cli_tools"]["pdftotext"]:
        try:
            proc = subprocess.run(["pdftotext", path, "-"], capture_output=True, text=True, timeout=60)
            if proc.returncode == 0:
                backend = "pdftotext"
                raw_pages = proc.stdout.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                for i, ptxt in enumerate(raw_pages):
                    pages.append({"page": i + 1, "text": ptxt, "method": "pdftotext"})
        except Exception as e:
            warnings.append({"tag": "[UNREADABLE]", "reason": "pdftotext_error", "detail": str(e)})

    if not pages:
        return {
            "backend": backend,
            "page_count": 0,
            "pages": [],
            "warnings": warnings + [{"tag": "[UNREADABLE]", "reason": "no_pdf_backend_or_empty", "detail": "Failed to extract text from PDF"}],
            "unreadable": True,
        }

    # Sparse / scanned page detection & optional OCR fallback
    total_chars = 0
    for pg in pages:
        cleaned = re.sub(r"\s+", "", pg["text"])
        if len(cleaned) < 30:
            ocr_txt = None
            if allow_ocr:
                ocr_txt = _ocr_pdf_page(
                    path,
                    pg["page"] - 1,
                    env["python_modules"]["pymupdf"],
                    env["cli_tools"]["pdftoppm"],
                    env["cli_tools"]["tesseract"],
                )
            if ocr_txt and len(re.sub(r"\s+", "", ocr_txt)) >= 20:
                pg["text"] = ocr_txt
                pg["method"] = "ocr"
                warnings.append({"tag": "[OCR_EXTRACTED]", "page": pg["page"], "detail": "Page had sparse text; extracted via OCR"})
            else:
                warnings.append({"tag": "[UNREADABLE]", "page": pg["page"], "reason": "sparse_or_scanned_page", "detail": f"Page {pg['page']} has <30 non-whitespace chars and OCR unavailable/empty"})
        if GARBLE_RE.search(pg["text"]):
            warnings.append({"tag": "[UNREADABLE]", "page": pg["page"], "reason": "garbled_glyphs", "detail": f"Page {pg['page']} contains CID/PUA/replacement garbled glyphs"})
        if total_chars + len(pg["text"]) > max_chars:
            pg["text"] = pg["text"][: max(0, max_chars - total_chars)]
            warnings.append({"tag": "[TRUNCATED]", "page": pg["page"], "detail": f"Reached max_chars_per_file={max_chars}"})
        total_chars += len(pg["text"])

    return {
        "backend": backend,
        "page_count": len(pages),
        "pages": pages,
        "warnings": warnings,
        "unreadable": False,
    }


def _parse_text_blocks(raw_text: str, page: Optional[int], base_line: int = 1) -> List[Dict[str, Any]]:
    """Split text into heading and paragraph records preserving line ranges."""
    lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    records: List[Dict[str, Any]] = []
    buf: List[str] = []
    buf_start = base_line

    def flush(end_line: int) -> None:
        nonlocal buf
        if not buf:
            return
        joined = re.sub(r"\s+", " ", " ".join(x.strip() for x in buf if x.strip())).strip()
        if joined:
            records.append({
                "kind": "paragraph",
                "text": joined,
                "page": page,
                "line_start": buf_start,
                "line_end": end_line,
            })
        buf = []

    for idx, line in enumerate(lines):
        lineno = base_line + idx
        s = line.strip()
        if not s:
            flush(lineno - 1)
            continue
        is_h, level = _looks_like_heading(s)
        if is_h:
            flush(lineno - 1)
            clean_h = re.sub(r"^#{1,6}\s+", "", s).strip()
            records.append({
                "kind": "heading",
                "level": level,
                "text": clean_h,
                "page": page,
                "line_start": lineno,
                "line_end": lineno,
            })
        else:
            if not buf:
                buf_start = lineno
            buf.append(s)
    flush(base_line + len(lines) - 1)
    return records


def _parse_latex(raw_text: str) -> List[Dict[str, Any]]:
    lines = raw_text.replace("\r\n", "\n").split("\n")
    records: List[Dict[str, Any]] = []
    buf: List[str] = []
    buf_start = 1
    sec_re = re.compile(r"\\(title|section|subsection|subsubsection|paragraph)\*?\{([^}]+)\}")
    level_map = {"title": 1, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4}

    def flush(end_line: int) -> None:
        nonlocal buf
        if not buf:
            return
        txt = " ".join(buf)
        # Light cleanup of LaTeX formatting commands while keeping citations & math values
        txt = re.sub(r"\\(textbf|textit|emph|texttt|underline)\{([^}]*)\}", r"\2", txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        if txt:
            records.append({"kind": "paragraph", "text": txt, "page": None, "line_start": buf_start, "line_end": end_line})
        buf = []

    for idx, line in enumerate(lines, start=1):
        # Remove unescaped % comments
        no_comment = re.sub(r"(?<!\\)%.*$", "", line).strip()
        if not no_comment:
            flush(idx - 1)
            continue
        m = sec_re.search(no_comment)
        if m:
            flush(idx - 1)
            records.append({
                "kind": "heading",
                "level": level_map[m.group(1)],
                "text": m.group(2).strip(),
                "page": None,
                "line_start": idx,
                "line_end": idx,
            })
            rest = sec_re.sub("", no_comment).strip()
            if rest:
                buf_start = idx
                buf.append(rest)
            continue
        if re.match(r"^\\(documentclass|usepackage|begin\{document\}|end\{document\}|maketitle|bibliographystyle|bibliography)\b", no_comment):
            continue
        if not buf:
            buf_start = idx
        buf.append(no_comment)
    flush(len(lines))
    return records


def _parse_xml_or_jats(raw_text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(raw_text)
        idx = 0

        def local_tag(t: str) -> str:
            return t.split("}", 1)[-1].lower()

        def walk(elem: ET.Element, depth: int) -> None:
            nonlocal idx
            tg = local_tag(elem.tag)
            if tg in ("article-title", "title", "h1", "h2", "h3", "h4"):
                txt = re.sub(r"\s+", " ", "".join(elem.itertext())).strip()
                if txt:
                    idx += 1
                    records.append({"kind": "heading", "level": min(4, max(1, depth)), "text": txt, "page": None, "line_start": idx, "line_end": idx})
                return
            if tg in ("p", "abstract", "li"):
                txt = re.sub(r"\s+", " ", "".join(elem.itertext())).strip()
                if txt:
                    idx += 1
                    records.append({"kind": "paragraph", "text": txt, "page": None, "line_start": idx, "line_end": idx})
                return
            for child in elem:
                next_d = depth + 1 if tg in ("sec", "section", "body") else depth
                walk(child, next_d)

        walk(root, 1)
        if records:
            return records
    except ET.ParseError:
        pass
    # Fallback HTML/tag strip
    parser = _SimpleHTMLTextParser()
    parser.feed(raw_text)
    for i, (tag, txt) in enumerate(parser.blocks, start=1):
        if tag in ("h1", "h2", "h3", "h4", "title"):
            lvl = int(tag[1]) if len(tag) == 2 and tag[1].isdigit() else 1
            records.append({"kind": "heading", "level": lvl, "text": txt, "page": None, "line_start": i, "line_end": i})
        else:
            records.append({"kind": "paragraph", "text": txt, "page": None, "line_start": i, "line_end": i})
    return records


def _parse_docx(path: str, has_python_docx: bool) -> Tuple[List[Dict[str, Any]], str]:
    records: List[Dict[str, Any]] = []
    if has_python_docx:
        try:
            import docx
            doc = docx.Document(path)
            idx = 0
            for p in doc.paragraphs:
                txt = re.sub(r"\s+", " ", p.text or "").strip()
                if not txt:
                    continue
                idx += 1
                style_name = (p.style.name if p.style else "") or ""
                m = re.match(r"Heading\s*(\d)", style_name, re.IGNORECASE)
                is_h_text, h_lvl = _looks_like_heading(txt)
                if m or style_name.lower() == "title":
                    lvl = int(m.group(1)) if m else 1
                    records.append({"kind": "heading", "level": lvl, "text": txt, "page": None, "line_start": idx, "line_end": idx})
                elif is_h_text:
                    records.append({"kind": "heading", "level": h_lvl, "text": txt, "page": None, "line_start": idx, "line_end": idx})
                else:
                    records.append({"kind": "paragraph", "text": txt, "page": None, "line_start": idx, "line_end": idx})
            for t_i, tbl in enumerate(doc.tables, start=1):
                rows_txt = []
                for row in tbl.rows:
                    cells = [re.sub(r"\s+", " ", c.text or "").strip() for c in row.cells]
                    if any(cells):
                        rows_txt.append(" | ".join(cells))
                if rows_txt:
                    idx += 1
                    records.append({"kind": "paragraph", "text": f"[Table {t_i}] " + " ; ".join(rows_txt), "page": None, "line_start": idx, "line_end": idx})
            return records, "python-docx"
        except Exception:
            records = []

    # Stdlib zipfile + XML fallback for DOCX
    with zipfile.ZipFile(path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    idx = 0
    for p in root.findall(".//w:p", ns):
        texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
        txt = re.sub(r"\s+", " ", "".join(texts)).strip()
        if not txt:
            continue
        idx += 1
        pstyle = p.find("./w:pPr/w:pStyle", ns)
        sval = pstyle.attrib.get(f"{{{ns['w']}}}val", "") if pstyle is not None else ""
        m = re.match(r"Heading(\d)|Title", sval, re.IGNORECASE)
        is_h_text, h_lvl = _looks_like_heading(txt)
        if m:
            lvl = int(m.group(1)) if m.group(1) else 1
            records.append({"kind": "heading", "level": lvl, "text": txt, "page": None, "line_start": idx, "line_end": idx})
        elif is_h_text:
            records.append({"kind": "heading", "level": h_lvl, "text": txt, "page": None, "line_start": idx, "line_end": idx})
        else:
            records.append({"kind": "paragraph", "text": txt, "page": None, "line_start": idx, "line_end": idx})
    return records, "stdlib-zipxml"


def _parse_csv_tsv(raw_text: str, delimiter: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    reader = csv.reader(raw_text.splitlines(), delimiter=delimiter)
    rows = list(reader)
    if not rows:
        return records
    headers = [h.strip() for h in rows[0]]
    records.append({"kind": "heading", "level": 1, "text": "Tabular Data (" + ", ".join(h for h in headers if h)[:80] + ")", "page": None, "line_start": 1, "line_end": 1})
    for i, row in enumerate(rows[1:], start=2):
        pairs = []
        for j, val in enumerate(row):
            v = val.strip()
            if not v:
                continue
            k = headers[j] if j < len(headers) and headers[j] else f"col_{j+1}"
            pairs.append(f"{k}={v}")
        if pairs:
            records.append({"kind": "paragraph", "text": f"Row {i-1}: " + "; ".join(pairs), "page": None, "line_start": i, "line_end": i})
    return records


def _parse_json_doc(raw_text: str, is_jsonl: bool) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    idx = 0

    def emit_obj(obj: Any, prefix: str = "") -> None:
        nonlocal idx
        if isinstance(obj, dict):
            title_keys = ("title", "heading", "section", "topic", "name")
            for tk in title_keys:
                if isinstance(obj.get(tk), str) and obj[tk].strip():
                    idx += 1
                    records.append({"kind": "heading", "level": 2 if prefix else 1, "text": obj[tk].strip()[:120], "page": None, "line_start": idx, "line_end": idx})
                    break
            scalars = []
            for k, v in obj.items():
                if isinstance(v, (str, int, float, bool)) and v is not None:
                    sv = str(v).strip()
                    if sv:
                        scalars.append(f"{k}: {sv}")
                elif isinstance(v, (dict, list)):
                    emit_obj(v, prefix=f"{prefix}.{k}" if prefix else str(k))
            if scalars:
                idx += 1
                records.append({"kind": "paragraph", "text": (f"[{prefix}] " if prefix else "") + " ; ".join(scalars), "page": None, "line_start": idx, "line_end": idx})
        elif isinstance(obj, list):
            if all(isinstance(x, (str, int, float, bool)) for x in obj):
                txt = "; ".join(str(x).strip() for x in obj if str(x).strip())
                if txt:
                    idx += 1
                    records.append({"kind": "paragraph", "text": (f"[{prefix}] " if prefix else "") + txt, "page": None, "line_start": idx, "line_end": idx})
            else:
                for i, item in enumerate(obj):
                    emit_obj(item, prefix=f"{prefix}[{i}]")

    if is_jsonl:
        for i, line in enumerate(raw_text.splitlines(), start=1):
            s = line.strip()
            if not s:
                continue
            try:
                emit_obj(json.loads(s), prefix=f"line_{i}")
            except Exception:
                idx += 1
                records.append({"kind": "paragraph", "text": s, "page": None, "line_start": i, "line_end": i})
    else:
        data = json.loads(raw_text)
        emit_obj(data)
    return records


def _detect_potential_conflicts(paragraphs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    conflicts: List[Dict[str, Any]] = []
    # 1) Explicit textual contradiction cues
    for p in paragraphs:
        if "conflicts_with" in p["signals"]["relation_cues"]:
            conflicts.append({
                "type": "explicit_contradiction_cue",
                "paragraph_ids": [p["paragraph_id"]],
                "source_ids": [p["source_id"]],
                "snippet": p["text"][:220],
                "tag": "[CONFLICT]",
            })
    # 2) Same-metric numeric mismatch across paragraphs/sources
    metric_obs: Dict[str, List[Tuple[str, str, str, str]]] = {}
    for p in paragraphs:
        for m in CONFLICT_METRIC_ANCHOR_RE.finditer(p["text"]):
            key = m.group(1).lower().strip()
            val = re.sub(r"\s+", "", m.group(2))
            metric_obs.setdefault(key, []).append((val, p["paragraph_id"], p["source_id"], m.group(0)[:120]))
    for key, obs in metric_obs.items():
        distinct_vals = sorted({o[0] for o in obs})
        distinct_sources = {o[2] for o in obs}
        if len(distinct_vals) >= 2 and len(distinct_sources) >= 2:
            conflicts.append({
                "type": "cross_source_numeric_divergence",
                "metric": key,
                "values": distinct_vals[:6],
                "paragraph_ids": [o[1] for o in obs[:4]],
                "source_ids": sorted(distinct_sources),
                "snippet": " vs ".join(o[3] for o in obs[:3]),
                "tag": "[NEEDS_HUMAN_REVIEW]",
            })
    return conflicts[:30]


def run_intake(
    input_dir: str,
    case_json_path: Optional[str],
    task_md_path: Optional[str],
    out_index: str,
    out_brief: str,
    max_chars_per_file: int = 500000,
    allow_ocr: bool = True,
) -> Dict[str, Any]:
    env = _detect_environment()

    # Load case.json
    case_data: Dict[str, Any] = {}
    case_warnings: List[str] = []
    if case_json_path and os.path.isfile(case_json_path):
        try:
            with open(case_json_path, "r", encoding="utf-8") as f:
                case_data = json.load(f)
        except Exception as e:
            case_warnings.append(f"Failed to parse case.json: {e}")
    else:
        case_warnings.append(f"case.json not found at {case_json_path}")

    # Load task.md
    task_text = ""
    if task_md_path and os.path.isfile(task_md_path):
        try:
            with open(task_md_path, "r", encoding="utf-8", errors="replace") as f:
                task_text = f.read()
        except Exception as e:
            case_warnings.append(f"Failed to read task.md: {e}")

    case_id = str(case_data.get("case_id", ""))
    required_contract_fields, raw_output_contract = _extract_contract_fields(case_data)

    # Discover candidate source files recursively under input_dir
    case_abs = os.path.abspath(case_json_path) if case_json_path else ""
    task_abs = os.path.abspath(task_md_path) if task_md_path else ""
    discovered: List[str] = []
    if os.path.isdir(input_dir):
        for dp, dnames, fnames in os.walk(input_dir):
            dnames[:] = sorted(d for d in dnames if not d.startswith(".") and d != "__pycache__")
            for fn in sorted(fnames):
                if fn.startswith("."):
                    continue
                fp = os.path.abspath(os.path.join(dp, fn))
                if fp == case_abs or fp == task_abs:
                    continue
                discovered.append(fp)

    # Fallback: if no separate source files exist, index task.md if non-trivial
    fallback_task_as_source = False
    if not discovered and task_abs and os.path.isfile(task_abs) and len(task_text.strip()) > 100:
        discovered.append(task_abs)
        fallback_task_as_source = True
        case_warnings.append("No separate source files found under input_dir; indexing task.md as fallback source S1.")

    sources: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    readability_warnings: List[Dict[str, Any]] = []
    unreadable_or_unsupported: List[Dict[str, Any]] = []
    all_text_for_lang: List[str] = []

    src_counter = 0
    for fp in discovered:
        rel_path = os.path.relpath(fp, input_dir).replace("\\", "/") if os.path.isdir(input_dir) else os.path.basename(fp)
        ext = os.path.splitext(fp)[1].lower()
        try:
            fsize = os.path.getsize(fp)
        except OSError as e:
            unreadable_or_unsupported.append({"rel_path": rel_path, "reason": "permission_or_stat_error", "detail": str(e), "tag": "[UNREADABLE]"})
            continue
        if fsize == 0:
            unreadable_or_unsupported.append({"rel_path": rel_path, "reason": "empty_file", "detail": "File is 0 bytes", "tag": "[UNREADABLE]"})
            continue
        if ext not in SUPPORTED_EXTS:
            unreadable_or_unsupported.append({"rel_path": rel_path, "reason": "unsupported_format", "detail": f"Unsupported extension '{ext}'", "tag": "[UNREADABLE]"})
            continue

        src_counter += 1
        sid = f"S{src_counter}"
        sha = _sha256_prefix(fp)
        records: List[Dict[str, Any]] = []
        page_count: Optional[int] = None
        backend = "stdlib"
        file_warnings: List[Dict[str, Any]] = []

        try:
            if ext == ".pdf":
                pdf_res = _parse_pdf(fp, env, allow_ocr=allow_ocr, max_chars=max_chars_per_file)
                backend = pdf_res["backend"]
                page_count = pdf_res["page_count"]
                for w in pdf_res["warnings"]:
                    w_copy = dict(w)
                    w_copy["source_id"] = sid
                    w_copy["rel_path"] = rel_path
                    file_warnings.append(w_copy)
                if pdf_res["unreadable"]:
                    unreadable_or_unsupported.append({"source_id": sid, "rel_path": rel_path, "reason": "unreadable_pdf", "detail": "; ".join(w.get("detail", "") for w in pdf_res["warnings"]), "tag": "[UNREADABLE]"})
                    readability_warnings.extend(file_warnings)
                    continue
                for pg in pdf_res["pages"]:
                    records.extend(_parse_text_blocks(pg["text"], page=pg["page"], base_line=1))
            elif ext == ".docx":
                records, backend = _parse_docx(fp, env["python_modules"]["python_docx"])
            else:
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    raw = f.read(max_chars_per_file + 1)
                if len(raw) > max_chars_per_file:
                    raw = raw[:max_chars_per_file]
                    file_warnings.append({"source_id": sid, "rel_path": rel_path, "tag": "[TRUNCATED]", "detail": f"Truncated at {max_chars_per_file} chars"})
                if ext == ".tex":
                    backend = "stdlib-tex"
                    records = _parse_latex(raw)
                elif ext in (".xml", ".nxml", ".jats", ".html", ".htm"):
                    backend = "stdlib-xml-html"
                    records = _parse_xml_or_jats(raw)
                elif ext in (".csv", ".tsv"):
                    backend = "stdlib-csv"
                    records = _parse_csv_tsv(raw, delimiter="\t" if ext == ".tsv" else ",")
                elif ext in (".json", ".jsonl"):
                    backend = "stdlib-json"
                    records = _parse_json_doc(raw, is_jsonl=(ext == ".jsonl"))
                else:
                    backend = "stdlib-text"
                    records = _parse_text_blocks(raw, page=None, base_line=1)
        except PermissionError as e:
            unreadable_or_unsupported.append({"source_id": sid, "rel_path": rel_path, "reason": "permission_denied", "detail": str(e), "tag": "[UNREADABLE]"})
            continue
        except Exception as e:
            unreadable_or_unsupported.append({"source_id": sid, "rel_path": rel_path, "reason": "parse_error", "detail": str(e), "tag": "[UNREADABLE]"})
            continue

        readability_warnings.extend(file_warnings)

        # Build sections & paragraphs for this source
        sec_idx = 0
        p_idx = 0
        cur_sec: Optional[Dict[str, Any]] = None

        def ensure_section(heading_text: str, level: int, page_num: Optional[int]) -> Dict[str, Any]:
            nonlocal sec_idx
            sec_idx += 1
            role = _classify_section_role(heading_text)
            sec_obj = {
                "section_id": f"{sid}:sec_{sec_idx:02d}",
                "source_id": sid,
                "heading": heading_text,
                "level": level,
                "canonical_role": role,
                "is_major_substantive": role not in NON_SUBSTANTIVE_ROLES,
                "page_start": page_num,
                "page_end": page_num,
                "paragraph_count": 0,
                "char_count": 0,
            }
            sections.append(sec_obj)
            return sec_obj

        for rec in records:
            if rec["kind"] == "heading":
                cur_sec = ensure_section(rec["text"], rec["level"], rec["page"])
            else:
                if cur_sec is None:
                    cur_sec = ensure_section(os.path.splitext(os.path.basename(rel_path))[0], 1, rec["page"])
                p_idx += 1
                pid = f"{sid}:p_{p_idx:03d}"
                txt = rec["text"]
                sigs = _extract_signals(txt)
                if sigs["garble_count"] > 0:
                    readability_warnings.append({
                        "source_id": sid,
                        "paragraph_id": pid,
                        "page": rec["page"],
                        "tag": "[UNREADABLE]",
                        "reason": "garbled_glyphs",
                        "detail": f"Detected {sigs['garble_count']} garbled CID/PUA chars in {pid}",
                    })
                p_obj = {
                    "paragraph_id": pid,
                    "source_id": sid,
                    "section_id": cur_sec["section_id"],
                    "section_heading": cur_sec["heading"],
                    "page": rec["page"],
                    "line_start": rec["line_start"],
                    "line_end": rec["line_end"],
                    "text": txt,
                    "signals": sigs,
                }
                paragraphs.append(p_obj)
                cur_sec["paragraph_count"] += 1
                cur_sec["char_count"] += len(txt)
                if rec["page"] is not None:
                    if cur_sec["page_start"] is None:
                        cur_sec["page_start"] = rec["page"]
                    cur_sec["page_end"] = rec["page"]
                all_text_for_lang.append(txt[:400])

        sources.append({
            "source_id": sid,
            "rel_path": rel_path,
            "format": ext.lstrip("."),
            "bytes": fsize,
            "sha256_prefix": sha,
            "page_count": page_count,
            "extraction_backend": backend,
            "section_count": sec_idx,
            "paragraph_count": p_idx,
            "fallback_from_task_md": fallback_task_as_source,
            "warning_count": len(file_warnings),
        })

    # Recompute major sections summary (non-empty substantive sections)
    major_sections_summary = [
        {
            "section_id": s["section_id"],
            "source_id": s["source_id"],
            "heading": s["heading"],
            "canonical_role": s["canonical_role"],
            "page_start": s["page_start"],
            "page_end": s["page_end"],
            "paragraph_count": s["paragraph_count"],
        }
        for s in sections
        if s["is_major_substantive"] and s["paragraph_count"] > 0
    ]

    extracted_metrics: List[Dict[str, Any]] = []
    relation_candidates: List[Dict[str, Any]] = []
    limitation_candidates: List[Dict[str, Any]] = []
    for p in paragraphs:
        if p["signals"]["metrics"]:
            extracted_metrics.append({
                "paragraph_id": p["paragraph_id"],
                "source_id": p["source_id"],
                "section_id": p["section_id"],
                "page": p["page"],
                "metrics": p["signals"]["metrics"],
                "snippet": p["text"][:180],
            })
        if p["signals"]["relation_cues"]:
            relation_candidates.append({
                "paragraph_id": p["paragraph_id"],
                "source_id": p["source_id"],
                "section_id": p["section_id"],
                "page": p["page"],
                "relation_cues": p["signals"]["relation_cues"],
                "snippet": p["text"][:180],
            })
        if p["signals"]["has_limitation_or_risk_cue"]:
            limitation_candidates.append({
                "paragraph_id": p["paragraph_id"],
                "source_id": p["source_id"],
                "section_id": p["section_id"],
                "page": p["page"],
                "snippet": p["text"][:180],
            })

    potential_conflicts = _detect_potential_conflicts(paragraphs)
    detected_lang = str(case_data.get("language") or "").strip().lower() or _detect_language(" ".join(all_text_for_lang) + " " + task_text[:1000])
    roles_seen = sorted({s["canonical_role"] for s in major_sections_summary})
    archetype = _infer_archetype(task_text, case_data, len(sources), roles_seen)
    recommended_layout = str(case_data.get("layout") or "").strip().lower()
    if recommended_layout not in ("radial", "lr"):
        recommended_layout = "lr" if (len(sources) >= 2 or archetype in ("literature_survey", "experiment_plan", "project_plan")) else "radial"

    constraints = {
        "max_depth": int(case_data.get("max_depth", 4)),
        "max_nodes": int(case_data.get("max_nodes", 65)),
        "audience": case_data.get("audience", "academic researchers"),
        "focus_topics": case_data.get("focus_topics", []),
        "required_branches": case_data.get("required_branches", []),
        "required_formats": case_data.get("required_formats", ["json", "md", "mmd", "opml", "svg", "png", "pdf"]),
    }

    index_obj = {
        "schema_version": "1.0",
        "case_id": case_id,
        "input_dir": os.path.abspath(input_dir),
        "environment_capabilities": env,
        "case_warnings": case_warnings,
        "sources": sources,
        "sections": sections,
        "major_sections_summary": major_sections_summary,
        "paragraphs": paragraphs,
        "extracted_metrics": extracted_metrics,
        "relation_candidates": relation_candidates,
        "limitation_candidates": limitation_candidates,
        "potential_conflicts": potential_conflicts,
        "readability_warnings": readability_warnings,
        "unreadable_or_unsupported": unreadable_or_unsupported,
    }

    brief_obj = {
        "schema_version": "1.0",
        "case_id": case_id,
        "title": case_data.get("title") or (sections[0]["heading"] if sections else "Academic Mindmap"),
        "detected_language": detected_lang,
        "recommended_archetype": archetype,
        "recommended_layout": recommended_layout,
        "constraints": constraints,
        "required_contract_fields": required_contract_fields,
        "raw_output_contract": raw_output_contract,
        "task_excerpt": task_text[:1500],
        "source_overview": sources,
        "section_outline": [
            {
                "section_id": s["section_id"],
                "source_id": s["source_id"],
                "heading": s["heading"],
                "level": s["level"],
                "canonical_role": s["canonical_role"],
                "page_start": s["page_start"],
                "paragraph_count": s["paragraph_count"],
            }
            for s in sections
        ],
        "key_metrics_preview": extracted_metrics[:20],
        "relation_cues_preview": relation_candidates[:15],
        "limitation_cues_preview": limitation_candidates[:12],
        "potential_conflicts": potential_conflicts,
        "readability_warnings": readability_warnings,
        "unreadable_or_unsupported": unreadable_or_unsupported,
        "case_warnings": case_warnings,
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_index)), exist_ok=True)
    with open(out_index, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index_obj, f, ensure_ascii=False, indent=2)
    os.makedirs(os.path.dirname(os.path.abspath(out_brief)), exist_ok=True)
    with open(out_brief, "w", encoding="utf-8", newline="\n") as f:
        json.dump(brief_obj, f, ensure_ascii=False, indent=2)

    return brief_obj


def main() -> None:
    ap = argparse.ArgumentParser(description="Multi-format source intake and locator indexer for Academic Mindmaps.")
    ap.add_argument("--input-dir", default="/input", help="Directory containing case inputs and source files")
    ap.add_argument("--case-json", default=None, help="Path to case.json (default: <input-dir>/case.json)")
    ap.add_argument("--task-md", default=None, help="Path to task.md (default: <input-dir>/task.md)")
    ap.add_argument("--out-index", default="/app/work/mindmap_source_index.json", help="Output source index JSON")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output compact case brief JSON")
    ap.add_argument("--max-chars-per-file", type=int, default=500000, help="Max characters parsed per file")
    ap.add_argument("--no-ocr", action="store_true", help="Disable OCR fallback on sparse PDF pages")
    args = ap.parse_args()

    case_json = args.case_json or os.path.join(args.input_dir, "case.json")
    task_md = args.task_md or os.path.join(args.input_dir, "task.md")
    brief = run_intake(
        input_dir=args.input_dir,
        case_json_path=case_json,
        task_md_path=task_md,
        out_index=args.out_index,
        out_brief=args.out_brief,
        max_chars_per_file=args.max_chars_per_file,
        allow_ocr=not args.no_ocr,
    )
    print(
        json.dumps(
            {
                "status": "ok",
                "case_id": brief["case_id"],
                "sources_indexed": len(brief["source_overview"]),
                "sections_indexed": len(brief["section_outline"]),
                "detected_language": brief["detected_language"],
                "recommended_archetype": brief["recommended_archetype"],
                "recommended_layout": brief["recommended_layout"],
                "warnings": len(brief["readability_warnings"]) + len(brief["unreadable_or_unsupported"]),
                "out_index": args.out_index,
                "out_brief": args.out_brief,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
