#!/usr/bin/env python3
"""Script 1: Deterministic multi-format source, data, SVG, and font extractor for Graphical Abstracts.

Reads /input/case.json, /input/task.md, and all paper/data/SVG materials under --input-dir.
Emits:
  - <out_dir>/ga_source_index.json  (grounded segments, narrative pillars, numeric index, tables, SVGs)
  - <out_dir>/case_brief.json       (case_id, output_contract, mode, presets, installed tools/fonts)

Python 3.8+ stdlib baseline; accelerates PDF/XLSX/image handling with optional libraries when present.
"""
import argparse
import csv
import importlib.util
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
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PRESETS_PATH = SCRIPT_DIR.parent / "resources" / "journal_ga_presets.json"

TEXT_EXTS = {".md", ".markdown", ".txt", ".tex", ".rst", ".csv", ".tsv", ".xml", ".jats", ".html", ".htm", ".json"}
DATA_EXTS = {".csv", ".tsv", ".xlsx"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp"}

NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[xX×]\s*10\^?[+-]?\d+|e[+-]?\d+)?)"
    r"(\s*(?:%|fold|-fold|x|×|°C|K|nm|µm|um|mm|cm|m|ms|s|min|h|hr|hrs|days?|weeks?|months?|years?|"
    r"nM|µM|uM|mM|M|ng|µg|ug|mg|g|kg|pg|fg|mL|µL|uL|L|kDa|Da|bp|kb|Mb|Gy|eV|keV|MeV|V|mV|A|mA|µA|"
    r"W|mW|kW|Hz|kHz|MHz|GHz|Pa|kPa|MPa|GPa|bar|atm|rpm|mol|mmol|µmol|ppm|ppb|dB|AU|a\.u\.|"
    r"mAh\s*g-?1|mW\s*cm-?2|cm-?2|m-?2|g-?1|L-?1|s-?1)?)?"
)

CID_GARBLE_RE = re.compile(r"\(cid:\d+\)|[\uE000-\uF8FF]|\uFFFD")

SECTION_PATTERNS = [
    ("abstract", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(abstract|summary|摘要)\b", re.I)),
    ("introduction", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(introduction|background|引言|背景)\b", re.I)),
    ("methods", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(materials?\s+and\s+methods?|methods?|methodology|experimental|方法|实验)\b", re.I)),
    ("results", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(results?|findings?|结果)\b", re.I)),
    ("discussion", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(discussion|limitations?|讨论|局限)\b", re.I)),
    ("conclusion", re.compile(r"^\s*(?:#+\s*)?(?:\d+[\.\)]\s*)?(conclusions?|outlook|summary|结论|展望)\b", re.I)),
]

PILLAR_KEYWORDS = {
    "problem_or_context": [
        "challenge", "limitation", "bottleneck", "remains unclear", "poorly understood",
        "currently", "conventional", "hinder", "suffer from", "problem", "deficit",
        "disease", "toxicity", "resistance", "low efficiency", "trade-off", "gap",
        "瓶颈", "局限", "挑战", "问题", "缺乏", "尚未明确", "传统方法",
    ],
    "key_mechanism_or_method": [
        "we developed", "we designed", "we engineered", "we propose", "mechanism",
        "pathway", "activates", "inhibits", "binds", "catalyzes", "mediates", "regulates",
        "assembled", "fabricated", "synthesized", "workflow", "pipeline", "architecture",
        "via", "through", "mediated by", "driven by", "protocol", "assay",
        "机制", "通路", "设计", "构建", "合成", "激活", "抑制", "调控", "催化", "方法",
    ],
    "core_quantitative_outcomes": [
        "increased", "decreased", "reduced", "enhanced", "improved", "achieved",
        "reached", "yielded", "fold", "%", "p <", "p=", "r2", "r^2", "auc",
        "efficiency", "selectivity", "survival", "accuracy", "sensitivity", "specificity",
        "ic50", "ec50", "kd", "capacity", "retention", "stability",
        "提高", "降低", "提升", "达到", "效率", "选择性", "准确率", "倍", "显著",
    ],
    "takeaway_impact": [
        "demonstrate", "establish", "enables", "paves the way", "provides a",
        "platform", "strategy", "framework", "promise", "therapeutic", "scalable",
        "generalizable", "conclude", "together, these", "in summary",
        "表明", "证实", "提供", "策略", "平台", "应用前景", "总之", "结论",
    ],
    "caveats_conditions": [
        "limitation", "caveat", "in vitro", "in vivo", "murine", "mouse", "mice",
        "human", "cohort", "sample size", "n =", "n=", "at ", "ph ", "°c", "hours",
        "requires further", "only tested", "under ", "ambient", "anaerobic",
        "局限", "条件", "体内", "体外", "样本量", "需进一步", "仅在",
    ],
}

FIG_CAPTION_RE = re.compile(r"^\s*(?:Fig(?:ure|\.)?|Extended Data Fig\.?|Supplementary Fig\.?|图)\s*([S]?\d+[A-Za-z]?)\s*[:\.\-—]?\s*(.+)", re.I)
TABLE_CAPTION_RE = re.compile(r"^\s*(?:Table|Supplementary Table|表)\s*([S]?\d+)\s*[:\.\-—]?\s*(.+)", re.I)
ENTITY_RE = re.compile(r"\b(?:[A-Z]{2,}[0-9A-Za-z\-]*|[A-Z][a-z]?\d+(?:[A-Z][a-z]?\d*)*|[A-Za-z]+-[A-Za-z0-9]+)\b")
STOP_ACRONYMS = {
    "THE", "AND", "FOR", "WITH", "FROM", "THAT", "THIS", "WERE", "HAVE", "HAS",
    "NOT", "ARE", "WAS", "BUT", "ALL", "CAN", "OUR", "ITS", "MAY", "USE", "PDF",
    "SVG", "PNG", "JSON", "CSV", "TSV", "FIG", "TABLE", "URL", "DOI", "HTTP", "HTTPS",
}


def has_py_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def discover_fonts() -> Dict[str, Any]:
    """Probe installed fonts using fc-list when available."""
    fc = shutil.which("fc-list")
    result: Dict[str, Any] = {
        "fc_list_available": bool(fc),
        "latin_recommended": "DejaVu Sans",
        "cjk_recommended": None,
        "sample_families": [],
    }
    if not fc:
        return result
    try:
        proc = subprocess.run(
            [fc, ":", "family"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode != 0:
            return result
        families = set()
        for line in proc.stdout.splitlines():
            for part in line.split(","):
                name = part.strip()
                if name:
                    families.add(name)
        sorted_fams = sorted(families)
        result["sample_families"] = sorted_fams[:40]
        latin_prefs = ["DejaVu Sans", "Liberation Sans", "Noto Sans", "Arial", "Helvetica", "FreeSans"]
        for cand in latin_prefs:
            if cand in families:
                result["latin_recommended"] = cand
                break
        cjk_prefs = [
            "Noto Sans CJK SC", "Noto Sans CJK TC", "Source Han Sans SC",
            "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Droid Sans Fallback",
            "Microsoft YaHei", "SimHei", "AR PL UMing CN",
        ]
        for cand in cjk_prefs:
            if cand in families:
                result["cjk_recommended"] = cand
                break
        if result["cjk_recommended"] is None:
            for fam in sorted_fams:
                low = fam.lower()
                if any(k in low for k in ("cjk", "han sans", "wenquanyi", "yahei", "simhei", "pingfang", "noto serif cjk")):
                    result["cjk_recommended"] = fam
                    break
    except Exception as exc:
        result["probe_error"] = str(exc)
    return result


def probe_environment() -> Dict[str, Any]:
    """Detect available Python modules, CLI tools, and font families."""
    return {
        "python_version": sys.version.split()[0],
        "python_modules": {
            "pymupdf": has_py_module("pymupdf") or has_py_module("fitz"),
            "pdfplumber": has_py_module("pdfplumber"),
            "pypdf": has_py_module("pypdf") or has_py_module("PyPDF2"),
            "cairosvg": has_py_module("cairosvg"),
            "matplotlib": has_py_module("matplotlib"),
            "PIL": has_py_module("PIL"),
            "lxml": has_py_module("lxml"),
            "openpyxl": has_py_module("openpyxl"),
            "playwright": has_py_module("playwright"),
        },
        "cli_tools": {
            "pdftotext": shutil.which("pdftotext"),
            "pdftoppm": shutil.which("pdftoppm"),
            "tesseract": shutil.which("tesseract"),
            "rsvg_convert": shutil.which("rsvg-convert"),
            "inkscape": shutil.which("inkscape"),
            "chromium": shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome") or shutil.which("chrome"),
            "libreoffice": shutil.which("libreoffice") or shutil.which("soffice"),
            "fc_list": shutil.which("fc-list"),
        },
        "fonts": discover_fonts(),
    }


def extract_numbers_from_text(text: str) -> List[Dict[str, str]]:
    found = []
    for m in NUMBER_TOKEN_RE.finditer(text):
        raw_num = m.group(1).strip()
        unit = (m.group(2) or "").strip()
        raw_full = (raw_num + (" " + unit if unit and not unit.startswith(("%", "-")) else unit)).strip()
        norm = raw_num.replace(",", "").replace(" ", "")
        start = max(0, m.start() - 35)
        end = min(len(text), m.end() + 35)
        snippet = re.sub(r"\s+", " ", text[start:end]).strip()
        found.append({
            "raw": raw_full,
            "value_str": norm,
            "unit": unit,
            "context": snippet,
        })
    return found


def strip_xml_tags(xml_text: str) -> str:
    try:
        root = ET.fromstring(xml_text)
        parts = [t.strip() for t in root.itertext() if t and t.strip()]
        return "\n".join(parts)
    except Exception:
        return re.sub(r"<[^>]+>", " ", xml_text)


def strip_latex_commands(tex: str) -> str:
    # Remove comments
    tex = re.sub(r"(?<!\\)%.*", "", tex)
    # Keep section titles readable
    tex = re.sub(r"\\(?:sub)*section\*?\{([^}]*)\}", r"\n\n## \1\n", tex)
    tex = re.sub(r"\\caption\{([^}]*)\}", r"\nFigure/Table Caption: \1\n", tex)
    tex = re.sub(r"\\(?:textbf|textit|emph|mathrm|text)\{([^}]*)\}", r"\1", tex)
    tex = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?", " ", tex)
    tex = tex.replace("{", "").replace("}", "")
    return tex


def extract_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs = []
    for p in root.iter():
        if p.tag.endswith("}p") or p.tag == "p":
            texts = [el.text for el in p.iter() if (el.tag.endswith("}t") or el.tag == "t") and el.text]
            if texts:
                paragraphs.append("".join(texts))
    return "\n\n".join(paragraphs)


def extract_pdf_pages(path: Path) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Multi-backend PDF extraction cascade: pymupdf -> pdfplumber -> pypdf -> pdftotext -> OCR."""
    pages: List[Dict[str, Any]] = []
    warnings: List[str] = []
    backend = "none"

    # 1. PyMuPDF
    try:
        try:
            import pymupdf as fitz_mod  # type: ignore
        except ImportError:
            import fitz as fitz_mod  # type: ignore
        doc = fitz_mod.open(str(path))
        for idx, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            pages.append({"page": idx, "text": txt})
        doc.close()
        backend = "pymupdf"
    except Exception:
        pass

    # 2. pdfplumber
    if not pages:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(path)) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx, "text": txt})
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf
    if not pages:
        try:
            try:
                from pypdf import PdfReader  # type: ignore
            except ImportError:
                from PyPDF2 import PdfReader  # type: ignore
            reader = PdfReader(str(path))
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({"page": idx, "text": txt})
            backend = "pypdf"
        except Exception:
            pass

    # 4. pdftotext CLI
    if not pages:
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run(
                    [pdftotext, "-layout", str(path), "-"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    raw_pages = proc.stdout.split("\f")
                    for idx, raw_p in enumerate(raw_pages, start=1):
                        if idx == len(raw_pages) and not raw_p.strip():
                            continue
                        pages.append({"page": idx, "text": raw_p})
                    backend = "pdftotext"
            except Exception as exc:
                warnings.append(f"pdftotext failed on {path.name}: {exc}")

    if not pages:
        warnings.append(f"[UNREADABLE] No PDF extraction backend could read {path.name}.")
        return [{"page": 1, "text": "", "status": "UNREADABLE"}], "failed", warnings

    # Check for low-text / scanned pages and attempt OCR fallback if available
    tesseract = shutil.which("tesseract")
    pdftoppm = shutil.which("pdftoppm")
    for pinfo in pages:
        txt = pinfo["text"]
        if CID_GARBLE_RE.search(txt):
            pinfo["garbled"] = True
            warnings.append(f"CID/PUA/replacement garbled glyphs detected in {path.name} page {pinfo['page']}.")
        if len(txt.strip()) < 40:
            pinfo["low_text"] = True
            ocr_done = False
            if tesseract and pdftoppm:
                try:
                    import tempfile
                    with tempfile.TemporaryDirectory() as td:
                        prefix = os.path.join(td, "page")
                        subprocess.run(
                            [pdftoppm, "-png", "-r", "200", "-f", str(pinfo["page"]), "-l", str(pinfo["page"]), str(path), prefix],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=25,
                            check=True,
                        )
                        imgs = sorted(Path(td).glob("page*.png"))
                        if imgs:
                            ocr_proc = subprocess.run(
                                [tesseract, str(imgs[0]), "stdout"],
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=30,
                            )
                            if ocr_proc.returncode == 0 and len(ocr_proc.stdout.strip()) > len(txt.strip()):
                                pinfo["text"] = ocr_proc.stdout
                                pinfo["ocr_used"] = True
                                ocr_done = True
                except Exception as exc:
                    warnings.append(f"OCR fallback failed for {path.name} page {pinfo['page']}: {exc}")
            if not ocr_done and len(pinfo["text"].strip()) < 40:
                pinfo["status"] = "UNREADABLE_OR_IMAGE_ONLY"
                warnings.append(f"[UNREADABLE] Low/no extractable text on {path.name} page {pinfo['page']}; inspect visually or via OCR.")

    return pages, backend, warnings


def parse_delimited_table(path: Path, rel_path: str) -> Dict[str, Any]:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    raw = path.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(raw.splitlines(), delimiter=delim))
    if not rows:
        return {"source_file": rel_path, "headers": [], "row_count": 0, "rows": [], "numeric_summary": {}}
    headers = [h.strip() for h in rows[0]]
    data_rows = []
    col_nums: Dict[str, List[float]] = defaultdict(list)
    for r_idx, row in enumerate(rows[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        rec: Dict[str, Any] = {"_row_locator": f"{rel_path}:row{r_idx}"}
        for c_idx, h in enumerate(headers):
            val = row[c_idx].strip() if c_idx < len(row) else ""
            rec[h or f"col_{c_idx+1}"] = val
            try:
                num = float(val.replace(",", "").rstrip("%"))
                if math.isfinite(num):
                    col_nums[h or f"col_{c_idx+1}"].append(num)
            except Exception:
                pass
        data_rows.append(rec)
    summary = {}
    for col, vals in col_nums.items():
        if vals:
            summary[col] = {
                "count": len(vals),
                "min": min(vals),
                "max": max(vals),
                "mean": round(sum(vals) / len(vals), 6),
            }
    return {
        "source_file": rel_path,
        "format": path.suffix.lower().lstrip("."),
        "headers": headers,
        "row_count": len(data_rows),
        "rows": data_rows[:200],
        "truncated": len(data_rows) > 200,
        "numeric_summary": summary,
    }


def parse_xlsx_table(path: Path, rel_path: str) -> List[Dict[str, Any]]:
    """Parse XLSX sheets using openpyxl if installed, else pure-stdlib XML fallback."""
    tables: List[Dict[str, Any]] = []
    if has_py_module("openpyxl"):
        try:
            import openpyxl  # type: ignore
            wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
            for sname in wb.sheetnames:
                ws = wb[sname]
                raw_rows = []
                for row in ws.iter_rows(values_only=True):
                    vals = ["" if v is None else str(v).strip() for v in row]
                    if any(vals):
                        raw_rows.append(vals)
                if not raw_rows:
                    continue
                headers = raw_rows[0]
                data_rows = []
                col_nums: Dict[str, List[float]] = defaultdict(list)
                for r_idx, row in enumerate(raw_rows[1:], start=2):
                    rec: Dict[str, Any] = {"_row_locator": f"{rel_path}!{sname}:row{r_idx}"}
                    for c_idx, h in enumerate(headers):
                        col = h or f"col_{c_idx+1}"
                        val = row[c_idx] if c_idx < len(row) else ""
                        rec[col] = val
                        try:
                            num = float(val.replace(",", "").rstrip("%"))
                            if math.isfinite(num):
                                col_nums[col].append(num)
                        except Exception:
                            pass
                    data_rows.append(rec)
                summary = {
                    col: {"count": len(vs), "min": min(vs), "max": max(vs), "mean": round(sum(vs) / len(vs), 6)}
                    for col, vs in col_nums.items() if vs
                }
                tables.append({
                    "source_file": f"{rel_path}!{sname}",
                    "format": "xlsx",
                    "headers": headers,
                    "row_count": len(data_rows),
                    "rows": data_rows[:200],
                    "truncated": len(data_rows) > 200,
                    "numeric_summary": summary,
                })
            wb.close()
            return tables
        except Exception:
            pass

    # Stdlib XML fallback for .xlsx
    try:
        with zipfile.ZipFile(path, "r") as zf:
            shared_strings: List[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        txt = "".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t")
                        shared_strings.append(txt)
            sheet_names = sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
            for sfile in sheet_names:
                sroot = ET.fromstring(zf.read(sfile))
                raw_rows = []
                for row_el in sroot.iter():
                    if row_el.tag.endswith("}row") or row_el.tag == "row":
                        row_vals = []
                        for c_el in row_el:
                            if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                                continue
                            ctype = c_el.attrib.get("t", "")
                            val = ""
                            for child in c_el:
                                if child.tag.endswith("}v") or child.tag == "v":
                                    val = child.text or ""
                                elif child.tag.endswith("}is") or child.tag == "is":
                                    val = "".join(t.text or "" for t in child.iter() if t.tag.endswith("}t") or t.tag == "t")
                            if ctype == "s" and val.isdigit() and int(val) < len(shared_strings):
                                val = shared_strings[int(val)]
                            row_vals.append(val.strip())
                        if any(row_vals):
                            raw_rows.append(row_vals)
                if not raw_rows:
                    continue
                headers = raw_rows[0]
                sname = Path(sfile).stem
                data_rows = []
                col_nums: Dict[str, List[float]] = defaultdict(list)
                for r_idx, row in enumerate(raw_rows[1:], start=2):
                    rec: Dict[str, Any] = {"_row_locator": f"{rel_path}!{sname}:row{r_idx}"}
                    for c_idx, h in enumerate(headers):
                        col = h or f"col_{c_idx+1}"
                        val = row[c_idx] if c_idx < len(row) else ""
                        rec[col] = val
                        try:
                            num = float(val.replace(",", "").rstrip("%"))
                            if math.isfinite(num):
                                col_nums[col].append(num)
                        except Exception:
                            pass
                    data_rows.append(rec)
                summary = {
                    col: {"count": len(vs), "min": min(vs), "max": max(vs), "mean": round(sum(vs) / len(vs), 6)}
                    for col, vs in col_nums.items() if vs
                }
                tables.append({
                    "source_file": f"{rel_path}!{sname}",
                    "format": "xlsx_stdlib",
                    "headers": headers,
                    "row_count": len(data_rows),
                    "rows": data_rows[:200],
                    "truncated": len(data_rows) > 200,
                    "numeric_summary": summary,
                })
    except Exception as exc:
        tables.append({"source_file": rel_path, "format": "xlsx_error", "error": str(exc), "headers": [], "rows": []})
    return tables


def inspect_svg_file(path: Path, rel_path: str) -> Dict[str, Any]:
    """Inventory an input SVG for source-preserving editing."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    info: Dict[str, Any] = {
        "source_file": rel_path,
        "valid_xml": False,
        "width": None,
        "height": None,
        "viewBox": None,
        "layers": [],
        "text_nodes": [],
        "element_count": 0,
    }
    try:
        root = ET.fromstring(raw)
        info["valid_xml"] = True
        info["width"] = root.attrib.get("width")
        info["height"] = root.attrib.get("height")
        info["viewBox"] = root.attrib.get("viewBox")
        layers = []
        text_nodes = []
        count = 0
        for el in root.iter():
            count += 1
            tag = el.tag.split("}")[-1]
            if tag == "g" and el.attrib.get("id"):
                layers.append(el.attrib["id"])
            if tag == "text":
                txt = "".join(el.itertext()).strip()
                if txt:
                    text_nodes.append({
                        "id": el.attrib.get("id"),
                        "x": el.attrib.get("x"),
                        "y": el.attrib.get("y"),
                        "font_size": el.attrib.get("font-size"),
                        "text": txt,
                    })
        info["layers"] = layers
        info["text_nodes"] = text_nodes
        info["element_count"] = count
    except Exception as exc:
        info["parse_error"] = str(exc)
    return info


def inspect_image_file(path: Path, rel_path: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {"source_file": rel_path, "size_bytes": path.stat().st_size}
    raw_head = path.read_bytes()[:32]
    if raw_head.startswith(b"\x89PNG\r\n\x1a\n") and len(raw_head) >= 24:
        w, h = struct.unpack(">II", raw_head[16:24])
        info["format"] = "PNG"
        info["width_px"] = w
        info["height_px"] = h
    elif has_py_module("PIL"):
        try:
            from PIL import Image  # type: ignore
            with Image.open(path) as im:
                info["format"] = im.format
                info["width_px"], info["height_px"] = im.size
        except Exception as exc:
            info["error"] = str(exc)
    return info


def split_into_segments(
    rel_path: str,
    text: str,
    page: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Segment a text block into section-tagged paragraphs and detect figure/table captions."""
    segments: List[Dict[str, Any]] = []
    captions: List[Dict[str, Any]] = []
    current_section = "body"

    lines = text.splitlines()
    buf: List[str] = []
    buf_start_line = 1

    def flush(end_line: int) -> None:
        nonlocal buf
        chunk = "\n".join(buf).strip()
        buf = []
        if not chunk:
            return
        clean_chunk = re.sub(r"[ \t]+", " ", chunk)
        sec = current_section
        fig_m = FIG_CAPTION_RE.match(clean_chunk)
        tab_m = TABLE_CAPTION_RE.match(clean_chunk)
        if fig_m:
            sec = "figure_caption"
            captions.append({
                "kind": "figure",
                "label": f"Figure {fig_m.group(1)}",
                "locator": f"{rel_path}:p{page}:L{buf_start_line}-L{end_line}" if page else f"{rel_path}:L{buf_start_line}-L{end_line}",
                "text": clean_chunk[:600],
            })
        elif tab_m:
            sec = "table_caption"
            captions.append({
                "kind": "table",
                "label": f"Table {tab_m.group(1)}",
                "locator": f"{rel_path}:p{page}:L{buf_start_line}-L{end_line}" if page else f"{rel_path}:L{buf_start_line}-L{end_line}",
                "text": clean_chunk[:600],
            })
        loc = f"{rel_path}:p{page}:s{len(segments)+1:02d}" if page else f"{rel_path}:L{buf_start_line}-L{end_line}"
        nums = extract_numbers_from_text(clean_chunk)
        segments.append({
            "locator": loc,
            "source_file": rel_path,
            "page": page,
            "line_range": [buf_start_line, end_line],
            "section": sec,
            "text": clean_chunk,
            "numbers": nums,
        })

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        matched_sec = None
        if len(stripped) < 90:
            for sec_name, pat in SECTION_PATTERNS:
                if pat.match(stripped):
                    matched_sec = sec_name
                    break
        if matched_sec:
            flush(idx - 1)
            current_section = matched_sec
            buf_start_line = idx
            buf.append(stripped)
            flush(idx)
            buf_start_line = idx + 1
            continue
        if not stripped:
            flush(idx - 1)
            buf_start_line = idx + 1
            continue
        if not buf:
            buf_start_line = idx
        buf.append(line)
        if len("\n".join(buf)) > 900:
            flush(idx)
            buf_start_line = idx + 1
    flush(len(lines))
    return segments, captions


def score_narrative_pillars(segments: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Rank candidate sentences/segments for each of the 4 GA pillars + caveats."""
    buckets: Dict[str, List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
    for seg in segments:
        text = seg["text"]
        # Split into sentences cleanly
        sents = re.split(r"(?<=[\.\!\?。！？])\s+", text)
        for sent in sents:
            s = sent.strip()
            if len(s) < 18 or len(s) > 420:
                continue
            low = s.lower()
            for pillar, kws in PILLAR_KEYWORDS.items():
                score = 0
                for kw in kws:
                    if kw in low:
                        score += 2
                if pillar == "problem_or_context" and seg["section"] in ("abstract", "introduction"):
                    score += 2
                elif pillar == "key_mechanism_or_method" and seg["section"] in ("abstract", "methods", "figure_caption"):
                    score += 2
                elif pillar == "core_quantitative_outcomes":
                    if seg["section"] in ("abstract", "results", "table_caption", "figure_caption"):
                        score += 2
                    if NUMBER_TOKEN_RE.search(s):
                        score += 3
                elif pillar == "takeaway_impact" and seg["section"] in ("abstract", "conclusion", "discussion"):
                    score += 2
                elif pillar == "caveats_conditions" and seg["section"] in ("methods", "discussion", "results"):
                    score += 1
                if score >= 3:
                    buckets[pillar].append((score, {
                        "locator": seg["locator"],
                        "section": seg["section"],
                        "score": score,
                        "text": s,
                    }))
    out: Dict[str, List[Dict[str, Any]]] = {}
    for pillar in PILLAR_KEYWORDS:
        seen = set()
        ranked = sorted(buckets[pillar], key=lambda x: (-x[0], x[1]["locator"]))
        chosen = []
        for _, item in ranked:
            key = item["text"][:100].lower()
            if key in seen:
                continue
            seen.add(key)
            chosen.append(item)
            if len(chosen) >= 8:
                break
        out[pillar] = chosen
    return out


def infer_journal_preset(case_data: Dict[str, Any], task_md_text: str) -> Dict[str, Any]:
    """Infer target canvas preset/dimensions/palette from case.json and task.md without fabricating."""
    blob = json.dumps(case_data, ensure_ascii=False).lower() + "\n" + task_md_text.lower()
    preset_key = "elsevier_wide"
    reason = "Default wide Graphical Abstract preset (Elsevier 1328x531, 2.5:1) when no specific journal size is mandated."
    if "cell" in blob and ("1200x1200" in blob or "square" in blob or "1:1" in blob):
        preset_key = "cell_square"
        reason = "Detected Cell / square 1:1 graphical abstract cue in task/case inputs."
    elif "nature" in blob or "16:9" in blob or "1200x675" in blob:
        preset_key = "nature_single"
        reason = "Detected Nature / 16:9 graphical abstract cue in task/case inputs."
    elif "acs" in blob or "1300x520" in blob:
        preset_key = "acs_banner"
        reason = "Detected ACS wide banner cue in task/case inputs."
    elif "science" in blob and "1280x720" in blob:
        preset_key = "science_wide"
        reason = "Detected Science 1280x720 cue in task/case inputs."
    elif "ieee" in blob:
        preset_key = "ieee_wide"
        reason = "Detected IEEE graphical abstract cue in task/case inputs."
    elif "elsevier" in blob or "1328" in blob or "531" in blob:
        preset_key = "elsevier_wide"
        reason = "Detected Elsevier 1328x531 cue in task/case inputs."

    custom_dim = None
    dim_m = re.search(r"(\d{3,4})\s*[xX×]\s*(\d{3,4})\s*(?:px)?", blob)
    if dim_m:
        w, h = int(dim_m.group(1)), int(dim_m.group(2))
        if 300 <= w <= 6000 and 200 <= h <= 6000:
            custom_dim = {"width": w, "height": h}

    return {
        "recommended_preset": preset_key,
        "preset_reason": reason,
        "explicit_dimensions_detected": custom_dim,
        "recommended_palette": "okabe_ito_clean",
    }


def extract_workspace(
    input_dir: Path,
    case_json_path: Optional[Path],
    task_md_path: Optional[Path],
    out_dir: Path,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    env_caps = probe_environment()

    # Load case.json
    if case_json_path is None:
        cand = input_dir / "case.json"
        if cand.is_file():
            case_json_path = cand
    case_data: Dict[str, Any] = {}
    warnings: List[str] = []
    if case_json_path and case_json_path.is_file():
        try:
            case_data = json.loads(case_json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            warnings.append(f"Failed to parse case.json ({case_json_path}): {exc}")
    else:
        warnings.append("No case.json found; proceeding with synthetic/directory-only mode.")

    # Load task.md
    if task_md_path is None:
        cand = input_dir / "task.md"
        if cand.is_file():
            task_md_path = cand
    task_md_text = ""
    if task_md_path and task_md_path.is_file():
        task_md_text = task_md_path.read_text(encoding="utf-8", errors="replace")

    segments: List[Dict[str, Any]] = []
    captions: List[Dict[str, Any]] = []
    data_tables: List[Dict[str, Any]] = []
    svg_inventory: List[Dict[str, Any]] = []
    image_inventory: List[Dict[str, Any]] = []
    file_manifest: List[Dict[str, Any]] = []

    skip_resolved = set()
    if case_json_path and case_json_path.is_file():
        skip_resolved.add(case_json_path.resolve())
    if task_md_path and task_md_path.is_file():
        skip_resolved.add(task_md_path.resolve())

    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    for fp in all_files:
        rel = fp.relative_to(input_dir).as_posix()
        ext = fp.suffix.lower()
        is_meta = fp.resolve() in skip_resolved
        entry: Dict[str, Any] = {
            "path": rel,
            "ext": ext,
            "size_bytes": fp.stat().st_size,
            "role": "contract_meta" if is_meta else "source",
        }
        file_manifest.append(entry)
        if is_meta:
            continue

        if ext == ".pdf":
            pages, backend, pdf_warns = extract_pdf_pages(fp)
            entry["extractor"] = backend
            entry["page_count"] = len(pages)
            warnings.extend(pdf_warns)
            for pinfo in pages:
                if pinfo["text"].strip():
                    segs, caps = split_into_segments(rel, pinfo["text"], page=pinfo["page"])
                    segments.extend(segs)
                    captions.extend(caps)
        elif ext == ".svg":
            svg_info = inspect_svg_file(fp, rel)
            svg_inventory.append(svg_info)
            entry["extractor"] = "xml_svg"
            # Index SVG text nodes as source segments too!
            for idx, tn in enumerate(svg_info.get("text_nodes", []), start=1):
                loc = f"{rel}:text{idx}"
                segments.append({
                    "locator": loc,
                    "source_file": rel,
                    "page": None,
                    "line_range": [idx, idx],
                    "section": "svg_source",
                    "text": tn["text"],
                    "numbers": extract_numbers_from_text(tn["text"]),
                })
        elif ext in (".csv", ".tsv"):
            tbl = parse_delimited_table(fp, rel)
            data_tables.append(tbl)
            entry["extractor"] = "csv_stdlib"
            entry["row_count"] = tbl["row_count"]
            for row in tbl["rows"]:
                loc = row.get("_row_locator", rel)
                row_txt = ", ".join(f"{k}={v}" for k, v in row.items() if k != "_row_locator")
                segments.append({
                    "locator": loc,
                    "source_file": rel,
                    "page": None,
                    "line_range": None,
                    "section": "data_table",
                    "text": row_txt,
                    "numbers": extract_numbers_from_text(row_txt),
                })
        elif ext == ".xlsx":
            tbls = parse_xlsx_table(fp, rel)
            data_tables.extend(tbls)
            entry["extractor"] = tbls[0].get("format", "xlsx") if tbls else "xlsx_empty"
            for tbl in tbls:
                for row in tbl.get("rows", []):
                    loc = row.get("_row_locator", rel)
                    row_txt = ", ".join(f"{k}={v}" for k, v in row.items() if k != "_row_locator")
                    segments.append({
                        "locator": loc,
                        "source_file": rel,
                        "page": None,
                        "line_range": None,
                        "section": "data_table",
                        "text": row_txt,
                        "numbers": extract_numbers_from_text(row_txt),
                    })
        elif ext == ".docx":
            try:
                txt = extract_docx_text(fp)
                segs, caps = split_into_segments(rel, txt)
                segments.extend(segs)
                captions.extend(caps)
                entry["extractor"] = "docx_stdlib"
            except Exception as exc:
                warnings.append(f"Failed to read docx {rel}: {exc}")
        elif ext in (".md", ".markdown", ".txt", ".rst"):
            txt = fp.read_text(encoding="utf-8", errors="replace")
            segs, caps = split_into_segments(rel, txt)
            segments.extend(segs)
            captions.extend(caps)
            entry["extractor"] = "utf8_text"
        elif ext == ".tex":
            txt = strip_latex_commands(fp.read_text(encoding="utf-8", errors="replace"))
            segs, caps = split_into_segments(rel, txt)
            segments.extend(segs)
            captions.extend(caps)
            entry["extractor"] = "latex_text"
        elif ext in (".xml", ".jats", ".html", ".htm"):
            txt = strip_xml_tags(fp.read_text(encoding="utf-8", errors="replace"))
            segs, caps = split_into_segments(rel, txt)
            segments.extend(segs)
            captions.extend(caps)
            entry["extractor"] = "xml_text"
        elif ext == ".json":
            raw = fp.read_text(encoding="utf-8", errors="replace")
            try:
                jobj = json.loads(raw)
                # If it's a list of dicts, register as a data table as well
                if isinstance(jobj, list) and jobj and isinstance(jobj[0], dict):
                    headers = list(jobj[0].keys())
                    rows = []
                    for i, item in enumerate(jobj[:200], start=1):
                        rec = {"_row_locator": f"{rel}:item{i}"}
                        for h in headers:
                            rec[h] = str(item.get(h, ""))
                        rows.append(rec)
                    data_tables.append({
                        "source_file": rel,
                        "format": "json_records",
                        "headers": headers,
                        "row_count": len(jobj),
                        "rows": rows,
                        "truncated": len(jobj) > 200,
                        "numeric_summary": {},
                    })
                pretty = json.dumps(jobj, ensure_ascii=False, indent=2)
                segs, caps = split_into_segments(rel, pretty)
                segments.extend(segs)
                captions.extend(caps)
                entry["extractor"] = "json_text"
            except Exception as exc:
                warnings.append(f"Invalid JSON source {rel}: {exc}")
        elif ext in IMAGE_EXTS:
            image_inventory.append(inspect_image_file(fp, rel))
            entry["extractor"] = "image_meta"
        else:
            entry["extractor"] = "unhandled_binary_or_other"

    # Also index task.md text if no other source files exist, or store separately for requirements
    if task_md_text.strip() and not segments:
        segs, caps = split_into_segments("task.md", task_md_text)
        segments.extend(segs)
        captions.extend(caps)

    # Build numeric index & entity candidates
    numeric_index: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    entity_counter: Counter = Counter()
    entity_locators: Dict[str, List[str]] = defaultdict(list)

    for seg in segments:
        loc = seg["locator"]
        for num in seg["numbers"]:
            v = num["value_str"]
            if len(numeric_index[v]) < 20:
                numeric_index[v].append({
                    "locator": loc,
                    "raw": num["raw"],
                    "unit": num["unit"],
                    "context": num["context"],
                })
        for ent in ENTITY_RE.findall(seg["text"]):
            if ent.upper() in STOP_ACRONYMS or ent.isdigit() or len(ent) < 2:
                continue
            entity_counter[ent] += 1
            if len(entity_locators[ent]) < 6 and loc not in entity_locators[ent]:
                entity_locators[ent].append(loc)

    top_entities = [
        {"entity": ent, "mentions": cnt, "locators": entity_locators[ent]}
        for ent, cnt in entity_counter.most_common(60)
    ]

    narrative = score_narrative_pillars(segments)

    # Determine workflow mode
    lower_task = (task_md_text + "\n" + json.dumps(case_data, ensure_ascii=False)).lower()
    if svg_inventory and any(k in lower_task for k in ("edit", "modify", "revise", "update", "preserve", "编辑", "修改", "保留")):
        workflow_mode = "source_preserving_svg_edit"
    elif svg_inventory:
        workflow_mode = "hybrid_svg_edit_or_rebuild"
    elif data_tables:
        workflow_mode = "data_bound_graphical_abstract"
    else:
        workflow_mode = "graphical_abstract_from_paper"

    source_index = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "file_manifest": file_manifest,
        "summary_counts": {
            "total_source_files": sum(1 for f in file_manifest if f["role"] == "source"),
            "segments": len(segments),
            "captions": len(captions),
            "data_tables": len(data_tables),
            "existing_svgs": len(svg_inventory),
            "images": len(image_inventory),
            "unique_numeric_values": len(numeric_index),
            "warnings": len(warnings),
        },
        "warnings": warnings,
        "narrative_candidates": narrative,
        "figures_and_tables": captions,
        "data_tables": data_tables,
        "existing_svg_inventory": svg_inventory,
        "image_inventory": image_inventory,
        "entity_candidates": top_entities,
        "numeric_index": dict(numeric_index),
        "segments": segments,
    }

    output_contract = case_data.get("output_contract")
    if output_contract is None:
        output_contract = {}

    case_brief = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_id": case_data.get("case_id", "UNKNOWN_CASE_ID"),
        "title": case_data.get("title") or case_data.get("name") or "",
        "workflow_mode": workflow_mode,
        "has_editable_svg_input": bool(svg_inventory),
        "has_tabular_source_data": bool(data_tables),
        "output_contract": output_contract,
        "raw_case_keys": sorted(case_data.keys()),
        "task_md_excerpt": task_md_text[:2000],
        "canvas_recommendation": infer_journal_preset(case_data, task_md_text),
        "environment_capabilities": env_caps,
        "warnings": warnings,
    }

    (out_dir / "ga_source_index.json").write_text(
        json.dumps(source_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "case_brief.json").write_text(
        json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return source_index, case_brief


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Extract structured paper narrative, quantitative anchors, CSV/XLSX data tables, existing SVGs, and environment capabilities."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source materials.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--out-dir", default="/app/work", help="Output working directory for ga_source_index.json and case_brief.json.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.exists():
        print(f"[ERROR] Input directory does not exist: {input_dir}", file=sys.stderr)
        return 2

    case_json_path = Path(args.case_json) if args.case_json else None
    task_md_path = Path(args.task_md) if args.task_md else None
    out_dir = Path(args.out_dir)

    src_idx, brief = extract_workspace(input_dir, case_json_path, task_md_path, out_dir)
    counts = src_idx["summary_counts"]
    print(
        f"[OK] Extracted case_id={brief['case_id']} mode={brief['workflow_mode']} | "
        f"files={counts['total_source_files']} segments={counts['segments']} "
        f"tables={counts['data_tables']} svgs={counts['existing_svgs']} "
        f"unique_numbers={counts['unique_numeric_values']} warnings={counts['warnings']}"
    )
    print(f"     -> {out_dir / 'ga_source_index.json'}")
    print(f"     -> {out_dir / 'case_brief.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
