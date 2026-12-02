#!/usr/bin/env python3
"""Script 1: Deterministic Grant Intake, Source Indexing, Attribution & Constraint Extractor.

Reads /input/case.json, /input/task.md, optional /input/organizer-workorder.json, and all
supported source files (.pdf, .md, .txt, .tex, .bib, .json, .yaml, .yml, .csv, .tsv, .docx)
under --input-dir. Builds /app/work/grant_index.json and /app/work/case_brief.json with
stable source locators, External-Author vs Applicant attribution separation, domain-label
consistency checking, funding-call constraint extraction, and missing-field diagnostics.

Baseline: Python 3.8+ standard library (zero mandatory external dependencies).
Optional PDF/DOCX/YAML accelerators are used gracefully when installed.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SUPPORTED_EXTS = {
    ".pdf",
    ".md",
    ".txt",
    ".tex",
    ".bib",
    ".json",
    ".yaml",
    ".yml",
    ".csv",
    ".tsv",
    ".docx",
}

SKIP_DIRS = {"__pycache__", ".git", ".svn", ".hg", "node_modules", ".venv", "venv"}

CID_RE = re.compile(r"\(cid:\d+\)")
PUA_RE = re.compile(r"[\uE000-\uF8FF]")
REPLACEMENT_CHAR_RE = re.compile(r"\uFFFD")

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s,;)\]>\"']+)\b", re.IGNORECASE)
ARXIV_RE = re.compile(r"\b(arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)
AUTHOR_YEAR_EN_RE = re.compile(
    r"(?:\b([A-Z][A-Za-z'\-]+(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?)"
    r"\s*\(\s*((?:19|20)\d{2}[a-z]?)\s*\))"
    r"|(?:\(\s*([A-Z][A-Za-z'\-]+(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?)"
    r"\s*,\s*((?:19|20)\d{2}[a-z]?)\s*\))"
)
CITE_TEX_RE = re.compile(r"\\cite[a-zA-Z*]*\{([^}]+)\}")
NUMBER_UNIT_RE = re.compile(
    r"(?P<val>(?:[<>~=~≤≥±]\s*)?-?\d+(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(?P<unit>%|percent|pct|万元|万|亿元|元|RMB|CNY|USD|EUR|k|M|ms|s|min|hr|h|months?|years?|个月|年|"
    r"nm|um|μm|mm|cm|m|km|Hz|kHz|MHz|GHz|THz|eV|keV|MeV|GeV|K|°C|℃|Pa|kPa|MPa|GPa|mW|W|kW|V|mV|A|mA|"
    r"mg/L|μg/mL|ug/mL|mM|μM|uM|mol|mmol|kg|g|mg|fold|x|×|dB|bps|Mbps|Gbps|人月|person[- ]?months?)\b",
    re.IGNORECASE,
)
METRIC_KV_RE = re.compile(
    r"\b(AUC|AUROC|AUPRC|F1(?:-score)?|accuracy|acc|precision|recall|sensitivity|specificity|"
    r"RMSE|MAE|MSE|R\^?2|R2|p-?value|p\s*[<≤=]|n\s*=|N\s*=|H-?index|IF|impact\s+factor|"
    r"PSNR|SSIM|BLEU|ROUGE|mAP|IoU|loss|perplexity|throughput|latency|SNR|BER)\s*"
    r"[:=<>≤≥]?\s*(-?\d+(?:\.\d+)?(?:\s*±\s*\d+(?:\.\d+)?)?\s*%?)",
    re.IGNORECASE,
)

DOMAIN_KEYWORDS = {
    "biomedical_clinical": [
        "patient", "clinical", "tumor", "cancer", "gene", "protein", "cell", "rna", "dna",
        "mouse", "mice", "irb", "iacuc", "cohort", "biomarker", "therapy", "drug", "pathology",
        "临床", "患者", "肿瘤", "基因", "蛋白", "细胞", "小鼠", "伦理", "队列", "病理", "药物",
    ],
    "ai_computer_science": [
        "neural", "transformer", "algorithm", "dataset", "benchmark", "inference", "training",
        "llm", "graph", "optimization", "latency", "gpu", "classification", "segmentation",
        "神经网络", "算法", "数据集", "模型", "推理", "训练", "分类", "分割", "机器学习", "人工智能",
    ],
    "materials_chemistry": [
        "catalyst", "catalysis", "alloy", "polymer", "battery", "electrolyte", "synthesis",
        "crystal", "xrd", "sem", "tem", "dft", "bandgap", "adsorption", "electrode",
        "催化", "合金", "高分子", "电池", "电解液", "合成", "晶体", "电极", "材料", "吸附",
    ],
    "physics_optics_ee": [
        "quantum", "photon", "laser", "waveguide", "antenna", "spectrum", "qubit", "magnetic",
        "superconductor", "plasma", "circuit", "rf", "semiconductor", "transistor",
        "量子", "光子", "激光", "波导", "天线", "光谱", "超导", "半导体", "电路", "磁场",
    ],
    "earth_environment_energy": [
        "climate", "carbon", "atmosphere", "ocean", "soil", "watershed", "emission", "solar",
        "wind", "ecosystem", "pollution", "aerosol", "glacier", "hydrology",
        "气候", "碳排放", "大气", "海洋", "土壤", "流域", "生态", "污染", "气溶胶", "水文",
    ],
    "math_statistics_mechanics": [
        "theorem", "lemma", "manifold", "pde", "stochastic", "convergence", "asymptotic",
        "estimator", "bayesian", "eigenvalue", "finite element", "turbulence",
        "定理", "引理", "流形", "偏微分方程", "随机", "收敛", "渐近", "有限元", "湍流",
    ],
}


def read_text_with_fallback(path: Path) -> Tuple[str, List[str]]:
    """Read a text file as UTF-8 with graceful fallback and warning reporting."""
    warnings: List[str] = []
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        warnings.append("UTF-8 BOM stripped on read")
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc not in ("utf-8-sig", "utf-8"):
                warnings.append(f"Decoded using fallback encoding '{enc}'")
            return text.replace("\r\n", "\n").replace("\r", "\n"), warnings
        except UnicodeDecodeError:
            continue
    warnings.append("Binary or undecodable bytes replaced during read")
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n"), warnings


def check_garble(text: str, locator: str) -> List[str]:
    """Detect CID tokens, Unicode replacement chars, and Private Use Area glyphs."""
    warns: List[str] = []
    cids = CID_RE.findall(text)
    if cids:
        warns.append(f"GARBLED_TEXT_DETECTED: {len(cids)} CID glyph tokens at {locator}")
    puas = PUA_RE.findall(text)
    if puas:
        warns.append(f"GARBLED_TEXT_DETECTED: {len(puas)} Private-Use-Area chars at {locator}")
    repls = REPLACEMENT_CHAR_RE.findall(text)
    if repls:
        warns.append(f"GARBLED_TEXT_DETECTED: {len(repls)} Unicode replacement chars at {locator}")
    return warns


def extract_docx(path: Path) -> Tuple[List[Tuple[str, str]], str, List[str]]:
    """Extract paragraphs and tables from .docx using python-docx or pure stdlib zipfile+xml."""
    warnings: List[str] = []
    units: List[Tuple[str, str]] = []
    try:
        import docx  # type: ignore

        doc = docx.Document(str(path))
        for idx, para in enumerate(doc.paragraphs, 1):
            t = para.text.strip()
            if t:
                units.append((f"p{idx}", t))
        for t_idx, tbl in enumerate(doc.tables, 1):
            for r_idx, row in enumerate(tbl.rows, 1):
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    units.append((f"table{t_idx}_row{r_idx}", " | ".join(cells)))
        return units, "python-docx", warnings
    except Exception:
        pass

    # Pure stdlib fallback via zipfile + XML
    try:
        with zipfile.ZipFile(str(path), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        body = root.find("w:body", ns)
        if body is None:
            return [], "stdlib-docx-xml", ["DOCX missing w:body element"]
        p_idx = 0
        t_idx = 0
        for child in list(body):
            tag = child.tag.split("}")[-1]
            if tag == "p":
                p_idx += 1
                texts = [el.text for el in child.findall(".//w:t", ns) if el.text]
                line = "".join(texts).strip()
                if line:
                    units.append((f"p{p_idx}", line))
            elif tag == "tbl":
                t_idx += 1
                for r_idx, tr in enumerate(child.findall("./w:tr", ns), 1):
                    row_cells: List[str] = []
                    for tc in tr.findall("./w:tc", ns):
                        ctexts = [el.text for el in tc.findall(".//w:t", ns) if el.text]
                        row_cells.append("".join(ctexts).strip())
                    if any(row_cells):
                        units.append((f"table{t_idx}_row{r_idx}", " | ".join(row_cells)))
        return units, "stdlib-docx-xml", warnings
    except Exception as exc:
        return [], "docx-failed", [f"DOCX_PARSE_ERROR: {exc}"]


def _ocr_pdf_fallback(path: Path, max_pages: int = 8) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Optional bounded OCR fallback if pdftoppm and tesseract are both installed."""
    warnings: List[str] = []
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not pdftoppm or not tesseract:
        return [], ["SCANNED_OR_EMPTY_PDF: No text layer extracted and pdftoppm/tesseract unavailable"]
    units: List[Tuple[str, str]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="grant_ocr_") as tmpdir:
            prefix = os.path.join(tmpdir, "page")
            subprocess.run(
                [pdftoppm, "-png", "-r", "150", "-f", "1", "-l", str(max_pages), str(path), prefix],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=45,
            )
            imgs = sorted(Path(tmpdir).glob("page-*.png"))
            for idx, img in enumerate(imgs, 1):
                proc = subprocess.run(
                    [tesseract, str(img), "stdout", "-l", "chi_sim+eng"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=20,
                )
                if proc.returncode != 0:
                    proc = subprocess.run(
                        [tesseract, str(img), "stdout"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=20,
                    )
                txt = proc.stdout.decode("utf-8", errors="replace").strip()
                if txt:
                    units.append((f"p{idx}_ocr", txt))
        if units:
            warnings.append(f"OCR_FALLBACK_USED: Extracted {len(units)} page(s) via pdftoppm+tesseract")
        else:
            warnings.append("SCANNED_OR_EMPTY_PDF: OCR yielded empty text")
    except Exception as exc:
        warnings.append(f"OCR_FALLBACK_ERROR: {exc}")
    return units, warnings


def extract_pdf(path: Path, enable_ocr: bool = True) -> Tuple[List[Tuple[str, str]], str, List[str]]:
    """Extract page-indexed text from PDF with graceful multi-backend fallback."""
    warnings: List[str] = []
    units: List[Tuple[str, str]] = []
    backend = "none"

    # 1. PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(path))
        for i in range(len(doc)):
            txt = doc[i].get_text("text") or ""
            units.append((f"p{i + 1}", txt.strip()))
        doc.close()
        backend = "pymupdf"
    except Exception:
        pass

    # 2. pdfplumber
    if backend == "none":
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                for i, page in enumerate(pdf.pages, 1):
                    txt = page.extract_text() or ""
                    units.append((f"p{i}", txt.strip()))
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf / PyPDF2
    if backend == "none":
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(str(path))
                for i, page in enumerate(reader.pages, 1):
                    txt = page.extract_text() or ""
                    units.append((f"p{i}", txt.strip()))
                backend = mod_name
                break
            except Exception:
                continue

    # 4. pdftotext CLI
    if backend == "none":
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run(
                    [pdftotext, "-enc", "UTF-8", str(path), "-"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=30,
                )
                if proc.returncode == 0:
                    raw_txt = proc.stdout.decode("utf-8", errors="replace")
                    pages = raw_txt.split("\x0c")
                    if pages and not pages[-1].strip():
                        pages = pages[:-1]
                    for i, ptxt in enumerate(pages, 1):
                        units.append((f"p{i}", ptxt.strip()))
                    backend = "pdftotext"
            except Exception as exc:
                warnings.append(f"pdftotext failed: {exc}")

    # 5. Minimal stdlib heuristic fallback (scans uncompressed PDF literal text strings)
    if backend == "none":
        try:
            raw = path.read_bytes()
            chunks = re.findall(rb"\(([^()]{4,300})\)\s*Tj", raw)
            decoded = [c.decode("latin-1", errors="ignore").strip() for c in chunks]
            decoded = [d for d in decoded if d]
            if decoded:
                units.append(("p1_rawstream", "\n".join(decoded)))
                backend = "stdlib-pdf-literal-fallback"
                warnings.append("PDF extracted via minimal stdlib literal fallback; verify fidelity")
            else:
                backend = "pdf-no-backend"
                warnings.append("PDF_NO_EXTRACTOR: Neither fitz/pdfplumber/pypdf/pdftotext available")
        except Exception as exc:
            backend = "pdf-failed"
            warnings.append(f"PDF_READ_ERROR: {exc}")

    total_chars = sum(len(u[1]) for u in units)
    if total_chars < 40:
        if enable_ocr:
            ocr_units, ocr_warns = _ocr_pdf_fallback(path)
            warnings.extend(ocr_warns)
            if ocr_units:
                units = ocr_units
                backend = f"{backend}+tesseract_ocr"
        else:
            warnings.append("SCANNED_OR_EMPTY_PDF: Extracted text < 40 chars (OCR disabled)")

    for loc, txt in units:
        warnings.extend(check_garble(txt, f"{path.name}:{loc}"))

    non_empty = [(loc, txt) for loc, txt in units if txt.strip()]
    return non_empty, backend, warnings


def parse_bibtex_entries(text: str, rel_path: str) -> List[Dict[str, Any]]:
    """Parse BibTeX entries with exact start/end line numbers using stdlib."""
    entries: List[Dict[str, Any]] = []
    lines = text.splitlines()
    cur_start: Optional[int] = None
    cur_lines: List[str] = []
    brace_depth = 0

    def flush(end_line: int) -> None:
        if cur_start is None or not cur_lines:
            return
        blob = "\n".join(cur_lines)
        head = re.match(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", blob)
        if not head:
            return
        etype, ckey = head.group(1).lower(), head.group(2).strip()
        fields: Dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))", blob, re.S):
            k = fm.group(1).lower()
            v = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else fm.group(4))
            fields[k] = re.sub(r"\s+", " ", (v or "").strip())
        entries.append(
            {
                "cite_key": ckey,
                "entry_type": etype,
                "author": fields.get("author", ""),
                "title": fields.get("title", ""),
                "year": fields.get("year", ""),
                "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "",
                "doi": fields.get("doi", ""),
                "locator": f"{rel_path}:L{cur_start}-L{end_line}",
            }
        )

    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if cur_start is None:
            if stripped.startswith("@") and not stripped.lower().startswith("@comment"):
                cur_start = idx
                cur_lines = [line]
                brace_depth = line.count("{") - line.count("}")
                if brace_depth <= 0 and "{" in line:
                    flush(idx)
                    cur_start = None
                    cur_lines = []
        else:
            cur_lines.append(line)
            brace_depth += line.count("{") - line.count("}")
            if brace_depth <= 0:
                flush(idx)
                cur_start = None
                cur_lines = []
    if cur_start is not None:
        flush(len(lines))
    return entries


def chunk_markdown_or_text(text: str, is_tex: bool = False) -> List[Tuple[str, str, str]]:
    """Split text/markdown/LaTeX into logical blocks with (locator, section_hint, text)."""
    lines = text.splitlines()
    blocks: List[Tuple[str, str, str]] = []
    section_hint = "preamble"
    buf: List[str] = []
    start_line = 1

    heading_re = re.compile(r"^(#{1,6})\s+(.+)$")
    tex_sec_re = re.compile(r"^\\(?:sub)*section\*?\{([^}]+)\}")

    def flush(end_line: int) -> None:
        nonlocal buf
        joined = "\n".join(buf).strip()
        if joined:
            loc = f"L{start_line}" if start_line == end_line else f"L{start_line}-L{end_line}"
            blocks.append((loc, section_hint, joined))
        buf = []

    for idx, line in enumerate(lines, 1):
        s = line.strip()
        if is_tex and s.startswith("%"):
            continue
        hm = heading_re.match(s)
        tm = tex_sec_re.match(s) if is_tex else None
        if hm or tm:
            if buf:
                flush(idx - 1)
            section_hint = (hm.group(2) if hm else tm.group(1)).strip()  # type: ignore[union-attr]
            start_line = idx
            buf = [line]
        elif not s:
            if buf:
                flush(idx - 1)
            start_line = idx + 1
        else:
            if not buf:
                start_line = idx
            buf.append(line)
            if len(buf) >= 25:
                flush(idx)
                start_line = idx + 1
    if buf:
        flush(len(lines))
    return blocks


def extract_output_contract_keys(output_contract: Any) -> Tuple[List[str], List[str]]:
    """Normalize required field names and artifact path hints from case.json output_contract."""
    req_keys: List[str] = []
    artifact_hints: List[str] = []

    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                req_keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                req_keys.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if isinstance(output_contract.get("required_fields"), list):
            req_keys.extend(str(x) for x in output_contract["required_fields"])
        if isinstance(output_contract.get("required"), list):
            req_keys.extend(str(x) for x in output_contract["required"])
        if isinstance(output_contract.get("fields"), dict):
            req_keys.extend(str(k) for k in output_contract["fields"].keys())
        elif isinstance(output_contract.get("fields"), list):
            for x in output_contract["fields"]:
                if isinstance(x, str):
                    req_keys.append(x)
                elif isinstance(x, dict) and "name" in x:
                    req_keys.append(str(x["name"]))
        if isinstance(output_contract.get("properties"), dict) and not req_keys:
            req_keys.extend(str(k) for k in output_contract["properties"].keys())
        if isinstance(output_contract.get("schema"), dict):
            sub_k, sub_a = extract_output_contract_keys(output_contract["schema"])
            req_keys.extend(sub_k)
            artifact_hints.extend(sub_a)
        if isinstance(output_contract.get("result_json"), dict):
            sub_k, sub_a = extract_output_contract_keys(output_contract["result_json"])
            req_keys.extend(sub_k)
            artifact_hints.extend(sub_a)
        # Direct map of field -> type/description when no meta-wrapper keys are present
        meta_keys = {
            "required_fields", "required", "fields", "properties", "schema", "type",
            "artifacts", "files", "output_files", "deliverables", "result_json", "description",
            "format", "version", "notes", "additionalProperties",
        }
        if not req_keys:
            for k, v in output_contract.items():
                if k not in meta_keys and not k.startswith("$"):
                    req_keys.append(str(k))
        for ak in ("artifacts", "files", "output_files", "deliverables"):
            val = output_contract.get(ak)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        artifact_hints.append(item)
                    elif isinstance(item, dict):
                        for pk in ("path", "filename", "file", "name"):
                            if item.get(pk):
                                artifact_hints.append(str(item[pk]))
                                break
            elif isinstance(val, dict):
                for k, v in val.items():
                    if isinstance(v, str) and ("/" in v or "." in v):
                        artifact_hints.append(v)
                    else:
                        artifact_hints.append(str(k))

    # Deduplicate preserving order
    seen_k: set = set()
    norm_keys: List[str] = []
    for k in req_keys:
        if k and k not in seen_k:
            seen_k.add(k)
            norm_keys.append(k)
    seen_a: set = set()
    norm_arts: List[str] = []
    for a in artifact_hints:
        if a and a not in seen_a:
            seen_a.add(a)
            norm_arts.append(a)
    return norm_keys, norm_arts


def classify_document(rel_path: str, text_sample: str, workorder_external_only: bool) -> Tuple[str, str]:
    """Classify document role and default attribution conservatively."""
    low = rel_path.lower().replace("\\", "/")
    name = Path(low).name
    sample_low = text_sample[:4000].lower()

    if name == "case.json":
        return "case_metadata", "call_requirement"
    if name == "task.md" or "task_spec" in name or "prompt" in name:
        return "task_spec", "call_requirement"
    if "workorder" in name or "organizer" in name:
        return "organizer_workorder", "call_requirement"
    if any(k in low for k in ("guideline", "call_for", "rfp", "foa", "solicitation", "指南", "申报通知")):
        return "funding_call", "call_requirement"
    if name.endswith(".bib") or any(k in low for k in ("reference", "biblio", "文献列表")):
        return "bibliography", "external_author"
    if any(k in low for k in ("budget", "经费", "预算", "cost_plan")):
        return "budget_sheet", "applicant_verified" if not workorder_external_only else "call_requirement"
    if any(k in low for k in ("ethics", "irb", "iacuc", "biosafety", "伦理", "生物安全")):
        return "ethics_doc", "applicant_verified"
    if any(
        k in low
        for k in (
            "applicant", "pi_cv", "pi_bio", "team_bio", "team_profile", "cv.", "resume",
            "preliminary", "pilot_data", "our_lab", "申请人", "团队简介", "个人简历", "前期工作", "预实验",
        )
    ):
        return "applicant_profile", "applicant_verified"

    # Content heuristic for applicant profile (ONLY if workorder hasn't declared applicant evidence absent)
    if not workorder_external_only:
        if re.search(
            r"(?:^|\n)#*\s*(?:PI\s+Bio|Applicant\s+Profile|Principal\s+Investigator|Team\s+Track\s+Record|"
            r"申请人简介|申请人简历|课题组前期基础|本团队前期实验)",
            text_sample[:3000],
            re.IGNORECASE,
        ):
            return "applicant_profile", "applicant_verified"

    # Research papers / literature / PDFs default conservatively to external_author!
    if name.endswith(".pdf") or any(
        k in low for k in ("paper", "article", "manuscript", "literature", "ref", "arxiv", "doi", "论文", "文献")
    ):
        return "external_paper", "external_author"
    if any(k in sample_low for k in ("abstract", "introduction", "references", "doi:", "arxiv:", "摘要", "参考文献")):
        return "external_paper", "external_author"

    if workorder_external_only:
        return "general_source", "external_author"
    return "general_source", "unattributed"


def detect_temporal_status(text: str, default_attr: str) -> str:
    """Distinguish completed vs proposed vs call requirement."""
    if default_attr == "call_requirement":
        return "requirement"
    proposed_hits = len(
        re.findall(
            r"(?:拟开展|拟研究|拟采用|预期目标|计划在|本项目将|拟构建|we\s+will|we\s+propose|"
            r"aim\s+\d|specific\s+aim|planned|proposed|milestone|target\s+to\s+achieve)",
            text,
            re.IGNORECASE,
        )
    )
    completed_hits = len(
        re.findall(
            r"(?:已完成|已证明|前期结果|实验表明|表\s*\d|图\s*\d|we\s+found|we\s+demonstrated|"
            r"results\s+showed|achieved|measured|observed|published|reported\s+that|et\s+al\.)",
            text,
            re.IGNORECASE,
        )
    )
    if proposed_hits > completed_hits and proposed_hits >= 1:
        return "proposed"
    if completed_hits >= 1 or default_attr == "external_author":
        return "completed"
    return "unknown"


def parse_amount_string(val_str: str, unit_str: str) -> Tuple[Optional[float], str]:
    """Normalize currency amount string to float + canonical unit label."""
    try:
        num = float(val_str.replace(",", "").strip())
    except ValueError:
        return None, unit_str
    u = unit_str.strip()
    ul = u.lower()
    if u in ("万元", "万"):
        return num, "万元"
    if u == "亿元":
        return num * 10000.0, "万元"
    if ul in ("k", "k usd", "k$"):
        return num * 1000.0, "USD"
    if ul in ("m", "million"):
        return num * 1_000_000.0, "USD"
    return num, (u or "unit")


def extract_funding_constraints(
    sources: List[Dict[str, Any]],
    case_data: Dict[str, Any],
    workorder_data: Dict[str, Any],
) -> Dict[str, Any]:
    """Extract agency, funding cap, duration, indirect rate, limits, sections, and language."""
    constraints: Dict[str, Any] = {
        "agency": "[MISSING_IN_SOURCE:agency]",
        "is_simulated_workorder": False,
        "is_real_agency_policy": None,
        "workorder_notice": None,
        "funding_cap": {"amount": None, "currency": None, "unit": None, "source_id": None, "locator": None},
        "duration_months": {"value": None, "source_id": None, "locator": None},
        "indirect_rate_max": {"value": None, "source_id": None, "locator": None},
        "page_or_word_limits": [],
        "mandatory_sections": [],
        "target_language": "unknown",
        "deliverable_format": "markdown",
    }

    # Combine requirement-oriented sources first
    req_sources = [s for s in sources if s["attribution"] == "call_requirement"]
    all_req_text = "\n".join(s["text"] for s in req_sources)

    # Check simulated organizer workorder flag
    sim_patterns = [
        r"不是现实资助机构政策",
        r"非现实资助机构政策",
        r"not\s+a\s+real\s+funding\s+agency\s+policy",
        r"organizer[- ]workorder",
        r"组织方输入修订",
    ]
    if workorder_data or any(re.search(p, all_req_text, re.IGNORECASE) for p in sim_patterns):
        constraints["is_simulated_workorder"] = True
        constraints["is_real_agency_policy"] = False
        constraints["agency"] = "Organizer-Workorder (Non-Agency Simulated Policy)"
        constraints["workorder_notice"] = (
            "Input includes organizer workorder constraints (NOT a real statutory funding agency policy). "
            "Follow workorder/case rules verbatim without inventing agency regulations."
        )

    # Detect explicit agency only if not overridden by explicit non-agency statement
    agency_patterns = [
        ("NSFC", r"\bNSFC\b|国家自然科学基金|面上项目|青年科学基金|重点项目"),
        ("NIH", r"\bNIH\b|National\s+Institutes\s+of\s+Health|\bR01\b|\bR21\b|\bK99\b"),
        ("NSF", r"\bNSF\b|National\s+Science\s+Foundation|CAREER\s+award"),
        ("Horizon Europe", r"Horizon\s+Europe|\bERC\b|European\s+Research\s+Council"),
        ("MOST / National Key R&D", r"国家重点研发计划|科技部"),
    ]
    for ag_name, pat in agency_patterns:
        if re.search(pat, all_req_text, re.IGNORECASE):
            if constraints["is_simulated_workorder"]:
                constraints["agency"] = f"Organizer-Workorder (referencing {ag_name} style; non-statutory)"
            else:
                constraints["agency"] = ag_name
                constraints["is_real_agency_policy"] = True
            break

    # Structured fields from case.json / workorder
    for blob in (workorder_data, case_data):
        if not isinstance(blob, dict):
            continue
        for k in ("funding_cap", "budget_cap", "max_budget", "direct_cost_cap"):
            if k in blob and blob[k] is not None and constraints["funding_cap"]["amount"] is None:
                v = blob[k]
                if isinstance(v, (int, float)):
                    constraints["funding_cap"] = {
                        "amount": float(v),
                        "currency": str(blob.get("currency", "unspecified")),
                        "unit": str(blob.get("budget_unit", blob.get("currency", "unit"))),
                        "source_id": "META",
                        "locator": f"structured:{k}",
                    }
                elif isinstance(v, dict) and v.get("amount") is not None:
                    constraints["funding_cap"] = {
                        "amount": float(v["amount"]),
                        "currency": str(v.get("currency", "unspecified")),
                        "unit": str(v.get("unit", v.get("currency", "unit"))),
                        "source_id": "META",
                        "locator": f"structured:{k}",
                    }
        for k in ("duration_months", "project_duration_months"):
            if k in blob and isinstance(blob[k], (int, float)) and constraints["duration_months"]["value"] is None:
                constraints["duration_months"] = {
                    "value": int(blob[k]),
                    "source_id": "META",
                    "locator": f"structured:{k}",
                }
        for k in ("duration_years", "project_duration_years"):
            if k in blob and isinstance(blob[k], (int, float)) and constraints["duration_months"]["value"] is None:
                constraints["duration_months"] = {
                    "value": int(round(float(blob[k]) * 12)),
                    "source_id": "META",
                    "locator": f"structured:{k}",
                }
        for k in ("indirect_rate_max", "overhead_rate_max", "fa_rate_max"):
            if k in blob and isinstance(blob[k], (int, float)) and constraints["indirect_rate_max"]["value"] is None:
                val = float(blob[k])
                constraints["indirect_rate_max"] = {
                    "value": val / 100.0 if val > 1.0 else val,
                    "source_id": "META",
                    "locator": f"structured:{k}",
                }
        for k in ("mandatory_sections", "required_sections", "required_elements", "seven_elements"):
            if isinstance(blob.get(k), list):
                for sec in blob[k]:
                    s_txt = str(sec).strip()
                    if s_txt and s_txt not in [x["section"] for x in constraints["mandatory_sections"]]:
                        constraints["mandatory_sections"].append(
                            {"section": s_txt, "source_id": "META", "locator": f"structured:{k}"}
                        )

    # Regex extraction across requirement sources
    cap_re_zh = re.compile(
        r"(?:经费上限|资助上限|资助额度|直接经费不超过|总经费不超过|预算不超过|预算上限|总额不超过)"
        r"[:：是为\s]*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*(万元|万|亿元|元|RMB|CNY|USD|EUR)?",
        re.IGNORECASE,
    )
    cap_re_en = re.compile(
        r"(?:funding\s+cap|budget\s+cap|maximum\s+(?:total\s+|direct\s+)?(?:budget|funding|award)|"
        r"total\s+(?:direct\s+)?cost[s]?\s+(?:must\s+)?not\s+exceed|up\s+to)\s*[:=]?\s*"
        r"([$€¥]|USD|EUR|CNY|RMB)?\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*(k|M|million|USD|EUR|CNY|RMB|万元)?",
        re.IGNORECASE,
    )
    dur_re = re.compile(
        r"(?:执行期|资助期限|研究期限|项目周期|project\s+duration|award\s+period|period\s+of\s+performance|duration)"
        r"[:：为\s]*(?:up\s+to\s+|不超过\s*)?(\d+(?:\.\d+)?)\s*(个月|月|年|months?|years?)",
        re.IGNORECASE,
    )
    ind_re = re.compile(
        r"(?:间接经费比例|间接费用比例|管理费比例|indirect\s+(?:cost\s+)?rate|overhead\s+rate|F&A\s+rate)"
        r"[^0-9\n]{0,20}(\d+(?:\.\d+)?)\s*%",
        re.IGNORECASE,
    )
    lim_re = re.compile(
        r"(?:不超过|不少于|限|限制|字数|页数|page\s+limit|word\s+limit|max(?:imum)?\s+length)"
        r"[^。\n;]{0,35}?\d+(?:,\d{3})*\s*(?:字|词|页|words?|pages?|chars?)",
        re.IGNORECASE,
    )

    for src in req_sources:
        txt = src["text"]
        if constraints["funding_cap"]["amount"] is None:
            m = cap_re_zh.search(txt)
            if m:
                amt, unit = parse_amount_string(m.group(1), m.group(2) or "万元")
                if amt is not None:
                    curr = "CNY" if unit in ("万元", "元", "CNY", "RMB") else unit
                    constraints["funding_cap"] = {
                        "amount": amt,
                        "currency": curr,
                        "unit": unit,
                        "source_id": src["source_id"],
                        "locator": src["locator"],
                    }
            else:
                m2 = cap_re_en.search(txt)
                if m2:
                    sym = (m2.group(1) or "").strip()
                    amt, unit = parse_amount_string(m2.group(2), m2.group(3) or sym or "USD")
                    if amt is not None:
                        curr = "USD" if sym == "$" else ("EUR" if sym == "€" else ("CNY" if sym == "¥" else unit))
                        constraints["funding_cap"] = {
                            "amount": amt,
                            "currency": curr,
                            "unit": unit if unit not in ("$", "€", "¥") else curr,
                            "source_id": src["source_id"],
                            "locator": src["locator"],
                        }

        if constraints["duration_months"]["value"] is None:
            dm = dur_re.search(txt)
            if dm:
                val = float(dm.group(1))
                u = dm.group(2).lower()
                months = int(round(val * 12)) if ("年" in u or "year" in u) else int(round(val))
                constraints["duration_months"] = {
                    "value": months,
                    "source_id": src["source_id"],
                    "locator": src["locator"],
                }

        if constraints["indirect_rate_max"]["value"] is None:
            im = ind_re.search(txt)
            if im:
                constraints["indirect_rate_max"] = {
                    "value": round(float(im.group(1)) / 100.0, 4),
                    "source_id": src["source_id"],
                    "locator": src["locator"],
                }

        for lm in lim_re.finditer(txt):
            frag = lm.group(0).strip()
            if frag not in [x["constraint"] for x in constraints["page_or_word_limits"]]:
                constraints["page_or_word_limits"].append(
                    {"constraint": frag, "source_id": src["source_id"], "locator": src["locator"]}
                )

    # Detect mandatory 7-element / section keywords
    sec_candidates = [
        ("立项依据", r"立项依据|Significance|Background\s+and\s+Significance"),
        ("科学问题", r"科学问题|Core\s+Scientific\s+Question|Central\s+Hypothesis"),
        ("研究目标", r"研究目标|Specific\s+Aims|Research\s+Objectives"),
        ("研究内容", r"研究内容|Research\s+Contents|Work\s+Packages"),
        ("特色与创新点", r"创新点|特色与创新|Innovation"),
        ("技术路线与研究方案", r"技术路线|研究方案|Methodology|Research\s+Strategy|Approach"),
        ("研究基础与可行性", r"研究基础|可行性|Research\s+Foundation|Feasibility|Investigators|Environment"),
        ("经费预算", r"经费预算|资金预算|Budget\s+Justification|Budget"),
    ]
    existing_secs = {x["section"] for x in constraints["mandatory_sections"]}
    for label, pat in sec_candidates:
        if label in existing_secs:
            continue
        for src in req_sources:
            if re.search(pat, src["text"], re.IGNORECASE):
                constraints["mandatory_sections"].append(
                    {"section": label, "source_id": src["source_id"], "locator": src["locator"]}
                )
                existing_secs.add(label)
                break

    # Detect language & deliverable format
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", all_req_text))
    en_words = len(re.findall(r"\b[A-Za-z]{3,}\b", all_req_text))
    if re.search(r"双语|bilingual|中英", all_req_text, re.IGNORECASE):
        constraints["target_language"] = "bilingual"
    elif zh_chars > 80 and en_words > 120:
        # Check explicit language instruction
        if re.search(r"用英文|write\s+in\s+english|english\s+proposal", all_req_text, re.IGNORECASE):
            constraints["target_language"] = "en"
        elif re.search(r"用中文|中文撰写|中文基金", all_req_text, re.IGNORECASE):
            constraints["target_language"] = "zh"
        else:
            constraints["target_language"] = "zh" if zh_chars * 2 >= en_words else "en"
    elif zh_chars > 30:
        constraints["target_language"] = "zh"
    elif en_words > 20:
        constraints["target_language"] = "en"

    if re.search(r"\.tex\b|LaTeX", all_req_text, re.IGNORECASE):
        constraints["deliverable_format"] = "latex"
    elif re.search(r"\.docx\b|Word\s+document", all_req_text, re.IGNORECASE):
        constraints["deliverable_format"] = "docx+markdown"
    else:
        constraints["deliverable_format"] = "markdown"

    return constraints


def audit_domain_labels(
    case_data: Dict[str, Any],
    primary_source_texts: str,
) -> Dict[str, Any]:
    """Compare declared metadata domain labels against actual source paper content."""
    declared_raw: List[str] = []
    for k in ("domain", "discipline", "field", "subject", "category", "topic", "tags"):
        v = case_data.get(k)
        if isinstance(v, str) and v.strip():
            declared_raw.append(v.strip())
        elif isinstance(v, list):
            declared_raw.extend(str(x).strip() for x in v if str(x).strip())

    low_text = primary_source_texts.lower()
    scores: Dict[str, int] = {}
    for dom, kws in DOMAIN_KEYWORDS.items():
        scores[dom] = sum(low_text.count(kw.lower()) for kw in kws)

    sorted_doms = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    inferred_domain = sorted_doms[0][0] if sorted_doms and sorted_doms[0][1] > 0 else "unspecified"

    declared_joined = " ".join(declared_raw).lower()
    declared_matched_doms = [
        dom for dom, kws in DOMAIN_KEYWORDS.items() if any(kw.lower() in declared_joined for kw in kws)
    ]

    mismatch = False
    warning_msg = None
    if declared_matched_doms and inferred_domain != "unspecified":
        if inferred_domain not in declared_matched_doms:
            top_score = scores[inferred_domain]
            dec_score = max(scores.get(d, 0) for d in declared_matched_doms)
            if top_score >= 4 and dec_score <= max(1, top_score // 4):
                mismatch = True
                warning_msg = (
                    f"DOMAIN_LABEL_MISMATCH: Metadata labels {declared_raw} suggest {declared_matched_doms} "
                    f"(hits={dec_score}), but actual source documents strongly match '{inferred_domain}' "
                    f"(hits={top_score}). Ground all science strictly in actual input files, NEVER fabricate "
                    f"data to match misleading metadata labels."
                )

    return {
        "declared_labels": declared_raw,
        "inferred_domain_from_content": inferred_domain,
        "domain_keyword_scores": scores,
        "label_mismatch_warning": mismatch,
        "warning_message": warning_msg,
    }


def extract_budget_from_table_rows(
    rows: List[Tuple[str, List[str]]],
    doc_rel: str,
    default_attr: str,
    next_src_fn,
) -> List[Dict[str, Any]]:
    """Parse structured budget items from CSV/TSV or Markdown table rows."""
    if len(rows) < 2:
        return []
    header = [c.strip().lower() for c in rows[0][1]]
    budget_header_hits = sum(
        1
        for h in header
        if any(k in h for k in ("category", "item", "amount", "cost", "budget", "subtotal", "total", "科目", "预算", "金额", "费用", "经费", "人月", "person"))
    )
    if budget_header_hits < 2:
        return []

    def col_idx(candidates: Tuple[str, ...]) -> Optional[int]:
        for i, h in enumerate(header):
            if any(c in h for c in candidates):
                return i
        return None

    c_cat = col_idx(("category", "type", "科目", "类别", "大类"))
    c_desc = col_idx(("item", "description", "detail", "line", "明细", "名称", "说明", "内容"))
    c_amt = col_idx(("amount", "cost", "budget", "total", "subtotal", "金额", "费用", "预算", "经费"))
    c_unit = col_idx(("unit", "currency", "单位", "币种"))
    c_pm = col_idx(("person_month", "person-month", "pm", "人月", "月数"))
    c_wp = col_idx(("wp", "aim", "task", "work_package", "研究内容", "任务"))

    items: List[Dict[str, Any]] = []
    for loc_suffix, cells in rows[1:]:
        if not any(c.strip() for c in cells):
            continue
        if all(re.match(r"^[:\-\s]+$", c) for c in cells if c.strip()):
            continue
        raw_amt = cells[c_amt].strip() if c_amt is not None and c_amt < len(cells) else ""
        amt_m = re.search(r"-?\d+(?:,\d{3})*(?:\.\d+)?", raw_amt)
        if not amt_m:
            continue
        amount_val = float(amt_m.group(0).replace(",", ""))
        cat = cells[c_cat].strip() if c_cat is not None and c_cat < len(cells) else "Uncategorized"
        desc = cells[c_desc].strip() if c_desc is not None and c_desc < len(cells) else cat
        unit = cells[c_unit].strip() if c_unit is not None and c_unit < len(cells) else ""
        if not unit:
            um = re.search(r"(万元|元|USD|EUR|CNY|RMB|\$|€|¥)", raw_amt, re.IGNORECASE)
            unit = um.group(1) if um else "unspecified"
        pm_val: Optional[float] = None
        if c_pm is not None and c_pm < len(cells):
            pm_m = re.search(r"\d+(?:\.\d+)?", cells[c_pm])
            if pm_m:
                pm_val = float(pm_m.group(0))
        wp_ref = cells[c_wp].strip() if c_wp is not None and c_wp < len(cells) else ""
        is_total_row = bool(re.search(r"^(?:total|grand\s+total|subtotal|合计|总计|小计)", (cat + " " + desc).strip(), re.IGNORECASE))
        src_id = next_src_fn(f"{doc_rel}:{loc_suffix}", "budget_table", default_attr, "budget", " | ".join(cells))
        items.append(
            {
                "category": cat,
                "description": desc,
                "amount": amount_val,
                "unit": unit,
                "person_months": pm_val,
                "linked_wp": wp_ref,
                "is_summary_row": is_total_row,
                "source_id": src_id,
                "locator": f"{doc_rel}:{loc_suffix}",
            }
        )
    return items


def extract_md_tables(text: str) -> List[List[Tuple[str, List[str]]]]:
    """Extract Markdown pipe tables with exact line locators."""
    tables: List[List[Tuple[str, List[str]]]] = []
    cur: List[Tuple[str, List[str]]] = []
    for idx, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 3:
            cells = [c.strip() for c in s.strip("|").split("|")]
            cur.append((f"L{idx}", cells))
        else:
            if len(cur) >= 2:
                tables.append(cur)
            cur = []
    if len(cur) >= 2:
        tables.append(cur)
    return tables


def run_intake(
    input_dir: Path,
    work_dir: Path,
    out_index: Path,
    out_brief: Path,
    max_snippet_chars: int = 1200,
    max_files: int = 200,
    enable_ocr: bool = True,
) -> Dict[str, Any]:
    """Execute full intake pipeline and persist grant_index.json + case_brief.json."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_index.parent.mkdir(parents=True, exist_ok=True)
    out_brief.parent.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    workorder_data: Dict[str, Any] = {}
    workorder_text_blobs: List[str] = []

    # Discover files deterministically
    discovered: List[Path] = []
    if input_dir.exists():
        for root, dirs, files in os.walk(input_dir):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            for fn in sorted(files):
                if fn.startswith("."):
                    continue
                fp = Path(root) / fn
                if fp.suffix.lower() in SUPPORTED_EXTS:
                    discovered.append(fp)
                    if len(discovered) >= max_files:
                        break
            if len(discovered) >= max_files:
                break

    # Pre-read case.json and organizer-workorder.* so attribution guards activate early
    for fp in discovered:
        name_low = fp.name.lower()
        if name_low == "case.json":
            txt, _ = read_text_with_fallback(fp)
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    case_data = parsed
            except json.JSONDecodeError:
                pass
        elif "workorder" in name_low or "organizer" in name_low:
            txt, _ = read_text_with_fallback(fp)
            workorder_text_blobs.append(txt)
            if fp.suffix.lower() == ".json":
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict):
                        workorder_data = parsed
                except json.JSONDecodeError:
                    pass
        elif name_low == "task.md":
            txt, _ = read_text_with_fallback(fp)
            workorder_text_blobs.append(txt)

    combined_meta_text = "\n".join(workorder_text_blobs) + "\n" + json.dumps(case_data, ensure_ascii=False)
    workorder_external_only = bool(
        re.search(
            r"(?:原论文和既有成果归外部作者|归外部作者|真实申请人证据.*缺失|"
            r"external\s+authors?.*applicant\s+evidence.*missing|applicant_evidence_missing)",
            combined_meta_text,
            re.IGNORECASE,
        )
    )
    if isinstance(workorder_data.get("applicant_evidence_present"), bool) and not workorder_data["applicant_evidence_present"]:
        workorder_external_only = True

    sources: List[Dict[str, Any]] = []
    documents: List[Dict[str, Any]] = []
    citations: List[Dict[str, Any]] = []
    team_records: List[Dict[str, Any]] = []
    prelim_metrics: List[Dict[str, Any]] = []
    rqs_and_hypotheses: List[Dict[str, Any]] = []
    budget_items: List[Dict[str, Any]] = []
    ethics_items: List[Dict[str, Any]] = []

    src_counter = 0
    seen_cite_keys: set = set()
    primary_paper_texts: List[str] = []

    def add_source(
        doc_id: str,
        rel_path: str,
        locator: str,
        section_hint: str,
        attribution: str,
        temporal_status: str,
        text: str,
    ) -> str:
        nonlocal src_counter
        src_counter += 1
        sid = f"SRC-{src_counter:04d}"
        nums = [
            {"value": m.group("val").strip(), "unit": m.group("unit").strip()}
            for m in NUMBER_UNIT_RE.finditer(text)
        ][:30]
        sources.append(
            {
                "source_id": sid,
                "doc_id": doc_id,
                "rel_path": rel_path,
                "locator": locator,
                "section_hint": section_hint,
                "attribution": attribution,
                "temporal_status": temporal_status,
                "char_count": len(text),
                "text": text[:max_snippet_chars],
                "numbers": nums,
            }
        )
        return sid

    def scan_entities(sid: str, locator: str, text: str, role: str, attr: str, tstat: str) -> None:
        # 1. DOIs, arXiv, Author-Year, \cite{}
        for dm in DOI_RE.finditer(text):
            doi = dm.group(1).rstrip(".,;)")
            key = f"doi:{doi.lower()}"
            if key not in seen_cite_keys:
                seen_cite_keys.add(key)
                citations.append(
                    {"cite_key": doi, "kind": "doi", "raw": doi, "attribution": attr, "source_id": sid, "locator": locator}
                )
        for am in ARXIV_RE.finditer(text):
            ax = re.sub(r"\s+", "", am.group(1))
            key = f"arxiv:{ax.lower()}"
            if key not in seen_cite_keys:
                seen_cite_keys.add(key)
                citations.append(
                    {"cite_key": ax, "kind": "arxiv", "raw": ax, "attribution": attr, "source_id": sid, "locator": locator}
                )
        for cm in AUTHOR_YEAR_EN_RE.finditer(text):
            auth = (cm.group(1) or cm.group(3) or "").strip()
            yr = (cm.group(2) or cm.group(4) or "").strip()
            if auth and yr:
                label = f"{auth} ({yr})"
                key = f"ay:{auth.lower()}:{yr}"
                if key not in seen_cite_keys:
                    seen_cite_keys.add(key)
                    citations.append(
                        {"cite_key": label, "kind": "author_year", "author": auth, "year": yr, "attribution": attr, "source_id": sid, "locator": locator}
                    )
        for tm in CITE_TEX_RE.finditer(text):
            for ck in tm.group(1).split(","):
                ck = ck.strip()
                if ck and f"tex:{ck}" not in seen_cite_keys:
                    seen_cite_keys.add(f"tex:{ck}")
                    citations.append(
                        {"cite_key": ck, "kind": "latex_cite", "raw": ck, "attribution": attr, "source_id": sid, "locator": locator}
                    )
        # Numbered references block lines like "[1] Author ... (2023)"
        for line in text.splitlines():
            rm = re.match(r"^\s*\[(\d{1,3})\]\s+(.{15,240})$", line.strip())
            if rm:
                rnum, rbody = rm.group(1), rm.group(2).strip()
                key = f"ref:{rnum}:{rbody[:40].lower()}"
                if key not in seen_cite_keys:
                    seen_cite_keys.add(key)
                    citations.append(
                        {"cite_key": f"[{rnum}]", "kind": "numbered_ref", "raw": rbody, "attribution": attr, "source_id": sid, "locator": locator}
                    )

        # 2. Quantitative metrics (preliminary or external experimental findings)
        for mm in METRIC_KV_RE.finditer(text):
            metric_name = mm.group(1).strip()
            metric_val = mm.group(2).strip()
            start = max(0, mm.start() - 60)
            end = min(len(text), mm.end() + 80)
            ctx = re.sub(r"\s+", " ", text[start:end].strip())
            prelim_metrics.append(
                {
                    "metric": metric_name,
                    "value": metric_val,
                    "context": ctx,
                    "attribution": attr,
                    "temporal_status": tstat,
                    "source_id": sid,
                    "locator": locator,
                }
            )
        # Also capture percentage / fold / sample-size metrics in prose
        for nm in NUMBER_UNIT_RE.finditer(text):
            u = nm.group("unit").strip()
            if u in ("%", "percent", "pct", "fold", "x", "×", "ms", "Hz", "nm", "MPa", "K", "eV", "mg/L"):
                start = max(0, nm.start() - 50)
                end = min(len(text), nm.end() + 60)
                ctx = re.sub(r"\s+", " ", text[start:end].strip())
                prelim_metrics.append(
                    {
                        "metric": f"numeric_{u}",
                        "value": f"{nm.group('val').strip()}{u}",
                        "context": ctx,
                        "attribution": attr,
                        "temporal_status": tstat,
                        "source_id": sid,
                        "locator": locator,
                    }
                )

        # 3. Research questions, hypotheses, bottlenecks
        for line in text.splitlines():
            ls = line.strip()
            if len(ls) < 12:
                continue
            if re.search(
                r"(?:科学问题|核心假设|关键瓶颈|主要局限|研究目标|research\s+question|central\s+hypothesis|"
                r"hypothesis\s*\d*|specific\s+aim|critical\s+barrier|key\s+bottleneck|limitation)",
                ls,
                re.IGNORECASE,
            ):
                rqs_and_hypotheses.append(
                    {
                        "statement": ls[:300],
                        "attribution": attr,
                        "temporal_status": tstat,
                        "source_id": sid,
                        "locator": locator,
                    }
                )

        # 4. Team & track record — STRICTLY from applicant_verified sources ONLY!
        if attr == "applicant_verified" or role == "applicant_profile":
            for line in text.splitlines():
                ls = line.strip()
                if len(ls) < 6:
                    continue
                if re.search(
                    r"(?:PI\b|Principal\s+Investigator|Co-?PI|H-?index|publication|prior\s+grant|"
                    r"申请人|项目负责人|骨干成员|教授|副教授|研究员|主持|代表性论文|前期成果|国家自然科学基金)",
                    ls,
                    re.IGNORECASE,
                ):
                    team_records.append(
                        {"entry": ls[:300], "attribution": "applicant_verified", "source_id": sid, "locator": locator}
                    )

        # 5. Ethics, biosafety, IRB/IACUC, data governance
        for line in text.splitlines():
            ls = line.strip()
            if len(ls) < 8:
                continue
            if re.search(
                r"(?:\bIRB\b|\bIACUC\b|ethics\s+committee|ethical\s+approval|biosafety|BSL-[1-4]|"
                r"human\s+subjects?|animal\s+protocol|informed\s+consent|GDPR|HIPAA|dual[- ]use|"
                r"伦理审查|伦理批件|伦理编号|动物实验|受试者|知情同意|生物安全|数据隐私|人类遗传资源)",
                ls,
                re.IGNORECASE,
            ):
                m_code = re.search(
                    r"(?:(?:IRB|IACUC|IEC|ERC)\s*(?:No\.?|ID|#|Protocol|Approval)?|批件号|伦理编号|伦理审查编号)"
                    r"\s*[:：\-#\s]+\s*([A-Za-z0-9\-/]{4,28})",
                    ls,
                    re.IGNORECASE,
                )
                has_code = bool(m_code and re.search(r"\d", m_code.group(1)))
                ethics_items.append(
                    {
                        "statement": ls[:300],
                        "has_approval_code": has_code,
                        "attribution": attr,
                        "source_id": sid,
                        "locator": locator,
                    }
                )

    # Process every discovered document
    for d_idx, fp in enumerate(discovered, 1):
        doc_id = f"DOC-{d_idx:02d}"
        rel_path = fp.relative_to(input_dir).as_posix()
        ext = fp.suffix.lower()
        doc_warnings: List[str] = []
        units: List[Tuple[str, str, str]] = []  # (locator_suffix, section_hint, text)
        backend = "utf8-text"
        full_text_parts: List[str] = []

        if ext == ".pdf":
            pdf_units, backend, pdf_warns = extract_pdf(fp, enable_ocr=enable_ocr)
            doc_warnings.extend(pdf_warns)
            for loc_suf, txt in pdf_units:
                units.append((loc_suf, "pdf_page", txt))
                full_text_parts.append(txt)
        elif ext == ".docx":
            dx_units, backend, dx_warns = extract_docx(fp)
            doc_warnings.extend(dx_warns)
            for loc_suf, txt in dx_units:
                units.append((loc_suf, "docx_block", txt))
                full_text_parts.append(txt)
        elif ext in (".csv", ".tsv"):
            raw_txt, rwarns = read_text_with_fallback(fp)
            doc_warnings.extend(rwarns)
            backend = "stdlib-csv"
            delim = "\t" if ext == ".tsv" else ","
            rows_parsed: List[Tuple[str, List[str]]] = []
            for r_idx, row in enumerate(csv.reader(raw_txt.splitlines(), delimiter=delim), 1):
                rows_parsed.append((f"row{r_idx}", row))
                full_text_parts.append(" | ".join(row))
            role_tmp, attr_tmp = classify_document(rel_path, "\n".join(full_text_parts[:20]), workorder_external_only)
            b_items = extract_budget_from_table_rows(
                rows_parsed,
                rel_path,
                attr_tmp,
                lambda loc, sh, at, ts, tx: add_source(doc_id, rel_path, loc, sh, at, ts, tx),
            )
            budget_items.extend(b_items)
            if not b_items:
                for loc_suf, row in rows_parsed[:200]:
                    units.append((loc_suf, "csv_row", " | ".join(row)))
        elif ext == ".bib":
            raw_txt, rwarns = read_text_with_fallback(fp)
            doc_warnings.extend(rwarns)
            backend = "stdlib-bibtex"
            full_text_parts.append(raw_txt)
            bib_entries = parse_bibtex_entries(raw_txt, rel_path)
            for be in bib_entries:
                sid = add_source(
                    doc_id,
                    rel_path,
                    be["locator"],
                    f"bibtex:{be['cite_key']}",
                    "external_author",
                    "completed",
                    f"{be['cite_key']}: {be['author']} ({be['year']}). {be['title']}. {be['venue']} {be['doi']}".strip(),
                )
                citations.append(
                    {
                        "cite_key": be["cite_key"],
                        "kind": "bibtex",
                        "author": be["author"],
                        "title": be["title"],
                        "year": be["year"],
                        "venue": be["venue"],
                        "doi": be["doi"],
                        "attribution": "external_author",
                        "source_id": sid,
                        "locator": be["locator"],
                    }
                )
                seen_cite_keys.add(f"bib:{be['cite_key'].lower()}")
        elif ext == ".json":
            raw_txt, rwarns = read_text_with_fallback(fp)
            doc_warnings.extend(rwarns)
            backend = "stdlib-json"
            full_text_parts.append(raw_txt)
            try:
                parsed = json.loads(raw_txt)
                pretty = json.dumps(parsed, ensure_ascii=False, indent=2)
                units = chunk_markdown_or_text(pretty, is_tex=False)
                # Extract structured budget items if JSON has budget list
                if isinstance(parsed, dict):
                    b_list = parsed.get("budget_items") or (parsed.get("budget", {}).get("items") if isinstance(parsed.get("budget"), dict) else None)
                    if isinstance(b_list, list):
                        for bi_idx, bi in enumerate(b_list, 1):
                            if isinstance(bi, dict) and "amount" in bi:
                                sid = add_source(
                                    doc_id,
                                    rel_path,
                                    f"{rel_path}:budget_item_{bi_idx}",
                                    "budget_json",
                                    "call_requirement" if workorder_external_only else "applicant_verified",
                                    "budget",
                                    json.dumps(bi, ensure_ascii=False),
                                )
                                budget_items.append(
                                    {
                                        "category": str(bi.get("category", "Uncategorized")),
                                        "description": str(bi.get("description") or bi.get("item") or ""),
                                        "amount": float(bi["amount"]),
                                        "unit": str(bi.get("unit") or bi.get("currency") or "unspecified"),
                                        "person_months": float(bi["person_months"]) if bi.get("person_months") is not None else None,
                                        "linked_wp": str(bi.get("linked_wp") or bi.get("wp") or ""),
                                        "is_summary_row": False,
                                        "source_id": sid,
                                        "locator": f"{rel_path}:budget_item_{bi_idx}",
                                    }
                                )
            except json.JSONDecodeError as exc:
                doc_warnings.append(f"JSON_PARSE_ERROR: {exc}")
                units = chunk_markdown_or_text(raw_txt, is_tex=False)
        else:
            raw_txt, rwarns = read_text_with_fallback(fp)
            doc_warnings.extend(rwarns)
            backend = "stdlib-yaml-text" if ext in (".yaml", ".yml") else ("stdlib-tex" if ext == ".tex" else "stdlib-markdown-text")
            full_text_parts.append(raw_txt)
            units = chunk_markdown_or_text(raw_txt, is_tex=(ext == ".tex"))

        joined_doc = "\n".join(full_text_parts)
        role, attr_default = classify_document(rel_path, joined_doc, workorder_external_only)

        if role in ("external_paper", "general_source", "applicant_profile"):
            primary_paper_texts.append(joined_doc[:20000])

        # Extract any Markdown budget tables inside .md/.txt
        if ext in (".md", ".txt") and joined_doc:
            for tbl in extract_md_tables(joined_doc):
                b_items = extract_budget_from_table_rows(
                    tbl,
                    rel_path,
                    attr_default,
                    lambda loc, sh, at, ts, tx: add_source(doc_id, rel_path, loc, sh, at, ts, tx),
                )
                budget_items.extend(b_items)

        # Register indexed source units & scan entities
        for loc_suf, sec_hint, txt in units:
            loc = f"{rel_path}:{loc_suf}"
            tstat = detect_temporal_status(txt, attr_default)
            sid = add_source(doc_id, rel_path, loc, sec_hint, attr_default, tstat, txt)
            scan_entities(sid, loc, txt, role, attr_default, tstat)

        # If this is an external paper, also register the document itself as a citable source record
        if role == "external_paper":
            first_lines = [ln.strip() for ln in joined_doc.splitlines() if ln.strip()][:8]
            title_guess = first_lines[0][:180] if first_lines else rel_path
            citations.append(
                {
                    "cite_key": fp.stem,
                    "kind": "source_document",
                    "title": title_guess,
                    "attribution": "external_author",
                    "source_id": f"{doc_id}",
                    "locator": f"{rel_path}:header",
                }
            )

        documents.append(
            {
                "doc_id": doc_id,
                "rel_path": rel_path,
                "extension": ext,
                "inferred_role": role,
                "attribution_default": attr_default,
                "extraction_backend": backend,
                "char_count": len(joined_doc),
                "unit_count": len(units),
                "warnings": doc_warnings,
            }
        )

    # Extract funding call & workorder constraints
    funding_constraints = extract_funding_constraints(sources, case_data, workorder_data)
    domain_audit = audit_domain_labels(case_data, "\n".join(primary_paper_texts))

    # Case metadata & output contract normalization
    raw_case_id = case_data.get("case_id")
    case_id = str(raw_case_id) if raw_case_id is not None and str(raw_case_id).strip() else "[MISSING_IN_SOURCE:case_id]"
    output_contract = case_data.get("output_contract", {})
    req_keys, artifact_hints = extract_output_contract_keys(output_contract)

    # Missing fields inventory
    has_applicant_doc = any(d["inferred_role"] == "applicant_profile" for d in documents)
    missing_applicant_evidence = workorder_external_only or (not has_applicant_doc and len(team_records) == 0)

    missing_fields: List[Dict[str, str]] = []
    if missing_applicant_evidence:
        missing_fields.extend(
            [
                {
                    "field": "applicant_prior_publications",
                    "tag": "[MISSING_IN_SOURCE:applicant_prior_publications]",
                    "reason": "No applicant-owned CV/publication record found in /input/ (or workorder declares source papers belong to external authors).",
                    "action": "Attribute source papers strictly to external authors; mark PI publications [TO_BE_CONFIRMED_BY_PI].",
                },
                {
                    "field": "applicant_preliminary_data",
                    "tag": "[MISSING_IN_SOURCE:applicant_preliminary_data]",
                    "reason": "No verified applicant-owned preliminary experimental data in /input/.",
                    "action": "Do NOT fabricate pilot metrics or claim external paper findings as PI preliminary results.",
                },
                {
                    "field": "team_bios_and_roles",
                    "tag": "[MISSING_IN_SOURCE:team_bios_and_roles]",
                    "reason": "No applicant team roster, H-index, or institutional platform documentation in /input/.",
                    "action": "Use [MISSING_IN_SOURCE:team_bios_and_roles] and [TO_BE_CONFIRMED_BY_PI].",
                },
            ]
        )
    if funding_constraints["funding_cap"]["amount"] is None:
        missing_fields.append(
            {
                "field": "funding_cap",
                "tag": "[MISSING_IN_SOURCE:funding_cap]",
                "reason": "No explicit funding ceiling found in /input/ call/workorder documents.",
                "action": "Do not invent an agency cap; mark budget ceiling [TO_BE_CONFIRMED_BY_PI] if budget is drafted.",
            }
        )
    if funding_constraints["duration_months"]["value"] is None:
        missing_fields.append(
            {
                "field": "project_duration",
                "tag": "[MISSING_IN_SOURCE:project_duration]",
                "reason": "No explicit project duration (months/years) found in /input/.",
                "action": "Use relative phases or explicitly flag assumed duration [TO_BE_CONFIRMED_BY_PI].",
            }
        )
    if not budget_items:
        missing_fields.append(
            {
                "field": "budget_table",
                "tag": "[MISSING_IN_SOURCE:budget_table]",
                "reason": "No itemized budget table supplied in /input/.",
                "action": "Do not fabricate arbitrary line-item costs unless task explicitly asks for an illustrative placeholder clearly tagged [TO_BE_CONFIRMED_BY_PI].",
            }
        )
    needs_ethics = (
        domain_audit["inferred_domain_from_content"] == "biomedical_clinical"
        or bool(ethics_items)
    )
    has_ethics_code = any(e.get("has_approval_code") for e in ethics_items)
    if needs_ethics and not has_ethics_code:
        missing_fields.append(
            {
                "field": "ethics_approval_number",
                "tag": "[MISSING_IN_SOURCE:ethics_approval_number]",
                "reason": "Biomedical/human/animal/biosafety context detected without a verified IRB/IACUC/ethics approval number in /input/.",
                "action": "Never invent an IRB/IACUC approval code; explicitly tag [MISSING_IN_SOURCE:ethics_approval_number].",
            }
        )

    grant_index: Dict[str, Any] = {
        "schema_version": "1.0",
        "input_dir": str(input_dir),
        "case_id": case_id,
        "output_contract_raw": output_contract,
        "output_contract_required_keys": req_keys,
        "output_contract_artifact_hints": artifact_hints,
        "case_metadata": case_data,
        "workorder": workorder_data,
        "workorder_external_authors_only": workorder_external_only,
        "funding_call_constraints": funding_constraints,
        "domain_label_audit": domain_audit,
        "documents": documents,
        "sources": sources,
        "entities": {
            "citations": citations,
            "team_and_track_record": {
                "missing_applicant_evidence": missing_applicant_evidence,
                "verified_records": team_records,
            },
            "preliminary_metrics": prelim_metrics[:250],
            "research_questions_and_hypotheses": rqs_and_hypotheses[:150],
            "budget_items": budget_items,
            "ethics_and_biosafety": ethics_items,
        },
        "missing_fields": missing_fields,
        "stats": {
            "document_count": len(documents),
            "source_unit_count": len(sources),
            "citation_count": len(citations),
            "metric_count": len(prelim_metrics),
            "budget_item_count": len(budget_items),
            "missing_field_count": len(missing_fields),
            "warning_count": sum(len(d["warnings"]) for d in documents) + (1 if domain_audit["label_mismatch_warning"] else 0),
        },
    }

    # Concise, token-efficient operational brief for the Agent
    case_brief: Dict[str, Any] = {
        "schema_version": "1.0",
        "case_id": case_id,
        "output_contract_required_keys": req_keys,
        "output_contract_artifact_hints": artifact_hints,
        "funding_call_constraints": funding_constraints,
        "attribution_guard": {
            "workorder_external_authors_only": workorder_external_only,
            "missing_applicant_evidence": missing_applicant_evidence,
            "mandatory_rule": (
                "CRITICAL: Source papers belong to EXTERNAL AUTHORS and verified applicant evidence is ABSENT. "
                "NEVER claim external paper results or publications belong to the applicant/PI; explicitly mark "
                "[MISSING_IN_SOURCE:applicant_prior_publications] / [TO_BE_CONFIRMED_BY_PI]."
                if missing_applicant_evidence
                else "Applicant-attributed records detected; still verify every PI/team claim against source_id locators."
            ),
        },
        "domain_label_audit": domain_audit,
        "document_inventory": [
            {
                "doc_id": d["doc_id"],
                "rel_path": d["rel_path"],
                "role": d["inferred_role"],
                "attribution": d["attribution_default"],
                "backend": d["extraction_backend"],
                "units": d["unit_count"],
                "warnings": d["warnings"],
            }
            for d in documents
        ],
        "missing_fields": missing_fields,
        "top_citations": [c["cite_key"] for c in citations[:40]],
        "budget_items_detected": len(budget_items),
        "stats": grant_index["stats"],
    }

    with open(out_index, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(grant_index, ensure_ascii=False, indent=2) + "\n")
    with open(out_brief, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n")
    return grant_index


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 1 Grant Intake Extractor: index /input/ sources, call constraints, attribution, and missing fields."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Scratch working directory.")
    ap.add_argument("--out-index", default="", help="Output path for grant_index.json (default: <work-dir>/grant_index.json).")
    ap.add_argument("--out-brief", default="", help="Output path for case_brief.json (default: <work-dir>/case_brief.json).")
    ap.add_argument("--max-snippet-chars", type=int, default=1200, help="Max text chars stored per source unit.")
    ap.add_argument("--max-files", type=int, default=200, help="Maximum source files to scan.")
    ap.add_argument("--disable-ocr", action="store_true", help="Disable optional pdftoppm+tesseract OCR fallback for scanned PDFs.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    out_index = Path(args.out_index) if args.out_index else work_dir / "grant_index.json"
    out_brief = Path(args.out_brief) if args.out_brief else work_dir / "case_brief.json"

    if not input_dir.exists():
        print(f"[ERROR] Input directory does not exist: {input_dir}", file=sys.stderr)
        return 2

    idx = run_intake(
        input_dir=input_dir,
        work_dir=work_dir,
        out_index=out_index,
        out_brief=out_brief,
        max_snippet_chars=args.max_snippet_chars,
        max_files=args.max_files,
        enable_ocr=not args.disable_ocr,
    )
    st = idx["stats"]
    print(
        f"[OK] Grant intake complete | case_id={idx['case_id']} | docs={st['document_count']} "
        f"| units={st['source_unit_count']} | citations={st['citation_count']} "
        f"| metrics={st['metric_count']} | budget_items={st['budget_item_count']} "
        f"| missing_fields={st['missing_field_count']} | warnings={st['warning_count']}"
    )
    if idx["entities"]["team_and_track_record"]["missing_applicant_evidence"]:
        print("[GUARD] missing_applicant_evidence=True: Source papers belong to external authors; DO NOT misattribute to PI.")
    if idx["domain_label_audit"]["label_mismatch_warning"]:
        print(f"[WARN] {idx['domain_label_audit']['warning_message']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
