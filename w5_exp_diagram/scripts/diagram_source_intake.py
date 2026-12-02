#!/usr/bin/env python3
"""Script 1: Multi-format scientific source intake & provenance indexer for experimental apparatus & technical roadmap diagrams.

Reads /input/case.json, /input/task.md, and all actual source files under /input/
(.pdf, .md, .txt, .tex, .xml/JATS, .html, .docx, .json, .yaml, .csv/.tsv, .xlsx, .svg).
Extracts provenance-anchored components, operating parameters & units, process steps,
directed flow/connection hints, decision/feedback branches, tabular data summaries,
existing SVG DOM inventories, and host font/renderer capabilities.

Zero mandatory third-party dependencies (Python 3.8+ stdlib baseline); gracefully
leverages pymupdf/pdfplumber/pypdf/pdftotext/tesseract/python-docx/pyyaml/matplotlib
when installed.
"""
import argparse
import csv
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from datetime import datetime, timezone


SCRIPT_VERSION = "1.0.0"

TEXT_EXTS = {".md", ".markdown", ".txt", ".rst", ".tex", ".bib", ".mmd", ".dot", ".gv", ".log"}
STRUCTURED_EXTS = {".json", ".yaml", ".yml"}
TABLE_EXTS = {".csv", ".tsv"}
XML_EXTS = {".xml", ".nxml", ".jats", ".html", ".htm"}

# Equipment / scientific entity keyword catalog (English + Chinese) -> glyph hint
COMPONENT_KEYWORDS = [
    ("laser", [r"\blaser\b", r"\bdiode laser\b", r"\bNd:YAG\b", r"\bLED\b", r"\blight source\b", r"\bmonochromator\b", r"\bexcitation source\b", r"激光器", r"光源", r"单色仪"]),
    ("mirror", [r"\bdichroic\b", r"\bbeam\s*splitter\b", r"\bmirror\b", r"反射镜", r"二向色镜", r"分光镜", r"分束镜"]),
    ("lens", [r"\bobjective\b", r"\bcollimat\w*\b", r"\bfocusing lens\b", r"\blens\b", r"\boptical fiber\b", r"\bfiber optic\b", r"透镜", r"物镜", r"准直", r"光纤"]),
    ("bioreactor", [r"\bbioreactor\b", r"\bfermenter\b", r"\bculture vessel\b", r"\bcell culture\b", r"\borganoid\b", r"生物反应器", r"发酵罐", r"培养瓶", r"培养室"]),
    ("reactor", [r"\bmicroreactor\b", r"\bfixed[- ]bed reactor\b", r"\bphotoreactor\b", r"\bautoclave\b", r"\breactor\b", r"\bcatalytic bed\b", r"\breaction chamber\b", r"\bquartz tube\b", r"反应器", r"反应釜", r"催化床", r"石英管", r"反应室"]),
    ("pump", [r"\bsyringe pump\b", r"\bperistaltic pump\b", r"\bHPLC pump\b", r"\bvacuum pump\b", r"\bmass flow controller\b", r"\bMFC\b", r"\bpump\b", r"注射泵", r"蠕动泵", r"真空泵", r"高压泵", r"质量流量控制器", r"流量计", r"泵"]),
    ("valve", [r"\bneedle valve\b", r"\bcheck valve\b", r"\bback[- ]pressure regulator\b", r"\bBPR\b", r"\b3-way valve\b", r"\bsolenoid valve\b", r"\bvalve\b", r"\bregulator\b", r"阀门", r"三通阀", r"背压阀", r"电磁阀", r"减压阀", r"止回阀"]),
    ("tank", [r"\bgas cylinder\b", r"\bfeed tank\b", r"\breservoir\b", r"\bsolvent bottle\b", r"\bwaste bottle\b", r"\bwaste trap\b", r"\bexhaust\b", r"\bcollector\b", r"气瓶", r"储罐", r"试剂瓶", r"原料罐", r"废液瓶", r"尾气"]),
    ("filter", [r"\bfilter\b", r"\bmembrane\b", r"\bcold trap\b", r"\bcondenser\b", r"\bscrubber\b", r"\bdrying tube\b", r"\bdesiccant\b", r"过滤器", r"滤膜", r"冷阱", r"冷凝器", r"吸收瓶", r"干燥管"]),
    ("separator", [r"\bseparator\b", r"\bcentrifuge\b", r"\bfraction collector\b", r"\bextraction column\b", r"\bSPE column\b", r"分离器", r"离心机", r"萃取柱", r"纯化柱"]),
    ("chromatograph", [r"\bGC-MS\b", r"\bLC-MS\b", r"\bHPLC\b", r"\bUHPLC\b", r"\bGC\b", r"\bchromatograph\b", r"气相色谱", r"液相色谱", r"质谱"]),
    ("microscope", [r"\bconfocal\b", r"\bmicroscope\b", r"\bSEM\b", r"\bTEM\b", r"\bAFM\b", r"\bflow cytometer\b", r"\bFACS\b", r"显微镜", r"共聚焦", r"电镜", r"流式细胞仪"]),
    ("detector", [r"\bspectrometer\b", r"\bPMT\b", r"\bphotomultiplier\b", r"\bCCD\b", r"\bCMOS\b", r"\bphotodiode\b", r"\bdetector\b", r"\bsequencer\b", r"\bplate reader\b", r"\bfluorometer\b", r"光谱仪", r"光电倍增管", r"探测器", r"检测器", r"测序仪", r"酶标仪"]),
    ("sensor", [r"\bthermocouple\b", r"\bpressure transducer\b", r"\bpressure gauge\b", r"\bpH meter\b", r"\bpH probe\b", r"\bflow meter\b", r"\bsensor\b", r"\bprobe\b", r"热电偶", r"压力传感器", r"压力表", r"传感器", r"探头"]),
    ("thermal_bath", [r"\btube furnace\b", r"\bfurnace\b", r"\boven\b", r"\bchiller\b", r"\bwater bath\b", r"\boil bath\b", r"\bcryostat\b", r"\bheater\b", r"\bincubator\b", r"\bthermocycler\b", r"\bPCR\b", r"管式炉", r"加热炉", r"烘箱", r"恒温槽", r"水浴", r"冷却器", r"培养箱", r"温控炉"]),
    ("sample_stage", [r"\bmicrofluidic chip\b", r"\boptical cell\b", r"\bcuvette\b", r"\bsample stage\b", r"\bsample holder\b", r"\b96-well plate\b", r"\bwell plate\b", r"\bslide\b", r"\bflow cell\b", r"微流控芯片", r"样品台", r"比色皿", r"流动池", r"孔板"]),
    ("daq", [r"\bDAQ\b", r"\bdata acquisition\b", r"\block-in amplifier\b", r"\boscilloscope\b", r"\bworkstation\b", r"\bcomputer\b", r"\bPC\b", r"\bserver\b", r"数据采集", r"采集卡", r"锁相放大器", r"示波器", r"工作站", r"上位机"]),
    ("controller", [r"\bPID controller\b", r"\bPLC\b", r"\bmicrocontroller\b", r"\bFPGA\b", r"\bcontroller\b", r"\bpower supply\b", r"PID控制器", r"控制器", r"电源", r"温控仪"]),
]

# Scientific numeric parameter + unit regex (captures single values, ± tolerances, and ranges)
UNIT_PATTERN = (
    r"(?:°C|℃|K|MPa|kPa|hPa|Pa|mbar|bar|atm|Torr|psi|"
    r"nm|μm|um|mm|cm|m(?![a-zA-Z])|"
    r"mL/min|μL/min|uL/min|L/min|mL/h|L/h|sccm|SLM|cm3/min|"
    r"kW|mW|μW|uW|W(?![a-zA-Z])|"
    r"kV|mV|μV|V(?![a-zA-Z])|"
    r"mA|μA|uA|nA|A(?![a-zA-Z])|"
    r"GHz|MHz|kHz|Hz|"
    r"mg/mL|μg/mL|ug/mL|ng/mL|g/L|mg/L|mol/L|mmol/L|mM|μM|uM|nM|pM|M(?![a-zA-Z])|"
    r"wt%|vol%|mol%|%|ppm|ppb|"
    r"kg|mg|μg|ug|ng|g(?![a-zA-Z])|"
    r"mL|μL|uL|nL|L(?![a-zA-Z])|"
    r"hours|hour|hrs|hr|min|ms|μs|us|ns|ps|fs|days|day|weeks|week|months|month|h(?![a-zA-Z])|s(?![a-zA-Z])|"
    r"rpm|×g|xg|kDa|Da|bp|kb|Mb|dpi|mmHg|Ω|kΩ|MΩ|ohm)"
)

PARAM_RE = re.compile(
    r"(?<!\w)(?:pH\s*(?:=|:|~)?\s*\d+(?:\.\d+)?(?:\s*(?:[-–~]|to)\s*\d+(?:\.\d+)?)?|"
    r"[+-]?\d+(?:\.\d+)?(?:\s*(?:±|\+/-|[-–~]|to)\s*\d+(?:\.\d+)?)?\s*(?:×\s*10\^?[+-]?\d+\s*)?"
    + UNIT_PATTERN
    + r")(?!\w)"
)

STEP_RE = re.compile(
    r"^\s*(?:(?:#{1,4}\s*)?(?:(?:Step|Stage|Phase|WP|Task|Milestone)\s*([0-9IVX]+(?:\.[0-9]+)?)|"
    r"((?:第[一二三四五六七八九十\d]+(?:阶段|步)|阶段\s*[0-9一二三四五六]+|步骤\s*[0-9一二三四五六]+|S\d+))|"
    r"(\d{1,2})[\.、\)]))\s*[:：\-–—]?\s*(.{3,180})$",
    re.IGNORECASE,
)

FLOW_KEYWORDS = [
    ("optical", [r"\blaser\b", r"\bbeam\b", r"\boptical\b", r"\bfluorescence\b", r"\bexcitation\b", r"\bemission\b", r"\bphoton", r"\blight\b", r"激光", r"光路", r"荧光", r"激发", r"透射", r"反射"]),
    ("gas", [r"\bgas\b", r"\bN2\b", r"\bAr\b", r"\bHe\b", r"\bCO2\b", r"\bO2\b", r"\bH2\b", r"\bcarrier\b", r"\bair\b", r"\bvapor\b", r"载气", r"气体", r"氮气", r"氩气", r"氢气", r"氧气", r"空气"]),
    ("fluid", [r"\bsolvent\b", r"\bliquid\b", r"\bsolution\b", r"\bflow\b", r"\bstream\b", r"\binject", r"\bfeed\b", r"\beluent\b", r"\bbuffer\b", r"液体", r"溶液", r"物料", r"进料", r"流经", r"泵入"]),
    ("biological", [r"\bsample\b", r"\bcell\b", r"\bDNA\b", r"\bRNA\b", r"\bprotein\b", r"\bantibody\b", r"\blysate\b", r"\breagent\b", r"\bassay\b", r"\btissue\b", r"样本", r"细胞", r"蛋白", r"核酸", r"试剂", r"培养基"]),
    ("thermal", [r"\bheat", r"\bcool", r"\bthermal\b", r"\btemperature\b", r"\bfurnace\b", r"\bchiller\b", r"加热", r"冷却", r"热交换", r"温控"]),
    ("electrical", [r"\bpower\b", r"\bvoltage\b", r"\bcurrent\b", r"\belectric", r"\bDC\b", r"\bAC\b", r"\bHV\b", r"电源", r"供电", r"电压", r"电流"]),
    ("data", [r"\bsignal\b", r"\bDAQ\b", r"\bdata\b", r"\bcontrol\b", r"\bUSB\b", r"\bEthernet\b", r"\bTTL\b", r"\btrigger\b", r"\btelemetry\b", r"信号", r"数据", r"采集", r"控制指令"]),
    ("feedback", [r"\bfeedback\b", r"\brecycle\b", r"\breflux\b", r"\bloop\b", r"\biterate\b", r"\breturn\b", r"\bclosed[- ]loop\b", r"反馈", r"回流", r"循环", r"迭代"]),
    ("waste", [r"\bwaste\b", r"\bexhaust\b", r"\bvent\b", r"\bdrain\b", r"\beffluent\b", r"\bdiscard\b", r"废液", r"废气", r"排放", r"尾气"]),
]

DECISION_RE = re.compile(
    r"(?:\bif\b|\bwhen\b|\bthreshold\b|\bQC\b|\bquality control\b|\bpass/fail\b|\bconverge\b|"
    r"\bfeedback\b|\brecycle\b|\breflux\b|\biterate\b|\brepeat\b|\bterminate\b|\bstop if\b|"
    r"如果|若满足|判定|阈值|质控|合格|不合格|循环|回流|反馈|迭代|终止)",
    re.IGNORECASE,
)

ARROW_CONN_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\s\-_/()°℃%]{1,50}?)\s*"
    r"(?:-->|->|=>|→|⟶|——>)\s*"
    r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\s\-_/()°℃%]{1,50})"
)

VERB_CONN_RE = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\s\-_/]{1,42}?)\s+"
    r"(?:feeds?\s+into|flows?\s+(?:in)?to|passes?\s+through|is\s+directed\s+to|is\s+pumped\s+to|"
    r"connects?\s+to|is\s+connected\s+to|is\s+sent\s+to|is\s+collected\s+by|is\s+focused\s+onto|"
    r"is\s+recycled\s+(?:back\s+)?to|is\s+vented\s+to|outputs?\s+to|triggers?|drives?)\s+"
    r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff\s\-_/]{1,45})",
    re.IGNORECASE,
)

ZH_CONN_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9\-_/]{2,24})(?:经由|通过|流入|通入|泵入|输入|输运至|送入|进入|连接至|传输至|回流至|排入|聚焦至)([\u4e00-\u9fffA-Za-z0-9\-_/]{2,24})"
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_read_text(path):
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except UnicodeDecodeError:
            continue
    with open(path, "rb") as f:
        return f.read().decode("utf-8", errors="replace"), "utf-8-replace"


def extract_pdf(path, rel_path, max_ocr_pages=15):
    """Multi-backend PDF extractor: pymupdf -> pdfplumber -> pypdf -> pdftotext -> tesseract OCR."""
    segments = []
    warnings = []
    backend = "none"
    page_texts = []

    # Backend 1: PyMuPDF
    try:
        import pymupdf as fitz  # type: ignore
    except Exception:
        try:
            import fitz  # type: ignore
        except Exception:
            fitz = None

    if fitz is not None:
        try:
            doc = fitz.open(path)
            for idx, page in enumerate(doc, 1):
                txt = page.get_text("text") or ""
                page_texts.append((idx, txt))
            doc.close()
            backend = "pymupdf"
        except Exception as e:
            warnings.append(f"pymupdf failed on {rel_path}: {e}")

    # Backend 2: pdfplumber
    if not page_texts:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                for idx, page in enumerate(pdf.pages, 1):
                    txt = page.extract_text() or ""
                    page_texts.append((idx, txt))
            backend = "pdfplumber"
        except Exception as e:
            if backend == "none":
                warnings.append(f"pdfplumber unavailable/failed: {e}")

    # Backend 3: pypdf / PyPDF2
    if not page_texts:
        pypdf_mod = None
        for mname in ("pypdf", "PyPDF2"):
            try:
                pypdf_mod = __import__(mname)
                break
            except Exception:
                continue
        if pypdf_mod is not None:
            try:
                reader = pypdf_mod.PdfReader(path)
                for idx, page in enumerate(reader.pages, 1):
                    txt = page.extract_text() or ""
                    page_texts.append((idx, txt))
                backend = pypdf_mod.__name__
            except Exception as e:
                warnings.append(f"pypdf failed on {rel_path}: {e}")

    # Backend 4: pdftotext CLI
    if not page_texts and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace"
            )
            if proc.returncode == 0 and proc.stdout.strip():
                pages = proc.stdout.split("\x0c")
                for idx, ptxt in enumerate(pages, 1):
                    if ptxt.strip():
                        page_texts.append((idx, ptxt))
                backend = "pdftotext"
        except Exception as e:
            warnings.append(f"pdftotext failed on {rel_path}: {e}")

    # OCR fallback if pages are nearly empty (scanned PDF)
    total_chars = sum(len(t.strip()) for _, t in page_texts)
    if (not page_texts or total_chars < 40) and shutil.which("tesseract") and fitz is not None:
        try:
            doc = fitz.open(path)
            ocr_pages = []
            for idx, page in enumerate(doc, 1):
                if idx > max_ocr_pages:
                    warnings.append(f"OCR truncated at {max_ocr_pages} pages for budget safety")
                    break
                pix = page.get_pixmap(dpi=200)
                img_bytes = pix.tobytes("png")
                proc = subprocess.run(
                    ["tesseract", "stdin", "stdout", "-l", "eng+chi_sim"],
                    input=img_bytes, capture_output=True, timeout=45
                )
                if proc.returncode != 0:
                    proc = subprocess.run(
                        ["tesseract", "stdin", "stdout", "-l", "eng"],
                        input=img_bytes, capture_output=True, timeout=45
                    )
                if proc.returncode == 0:
                    ocr_pages.append((idx, proc.stdout.decode("utf-8", errors="replace")))
            doc.close()
            if ocr_pages:
                page_texts = ocr_pages
                backend = "pymupdf+tesseract_ocr"
                warnings.append(f"PDF had low text layer ({total_chars} chars); used OCR fallback.")
        except Exception as e:
            warnings.append(f"OCR fallback failed on {rel_path}: {e}")

    if not page_texts:
        warnings.append(f"[UNREADABLE] Could not extract text from PDF {rel_path} with any available backend.")
        return segments, backend, warnings

    for pno, ptxt in page_texts:
        blocks = [b.strip() for b in re.split(r"\n\s*\n", ptxt) if b.strip()]
        if not blocks and ptxt.strip():
            blocks = [ptxt.strip()]
        for bidx, blk in enumerate(blocks, 1):
            segments.append({
                "locator": f"{rel_path}:p.{pno}:b{bidx}",
                "file": rel_path,
                "page": pno,
                "block": bidx,
                "text": blk,
            })
    return segments, backend, warnings


def extract_docx(path, rel_path):
    """Extract paragraphs & tables from DOCX via python-docx or stdlib zipfile XML fallback."""
    segments = []
    warnings = []
    try:
        import docx  # type: ignore
        doc = docx.Document(path)
        for i, p in enumerate(doc.paragraphs, 1):
            if p.text.strip():
                segments.append({
                    "locator": f"{rel_path}:para{i}",
                    "file": rel_path,
                    "text": p.text.strip(),
                })
        for ti, tbl in enumerate(doc.tables, 1):
            for ri, row in enumerate(tbl.rows, 1):
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    segments.append({
                        "locator": f"{rel_path}:table{ti}:r{ri}",
                        "file": rel_path,
                        "text": " | ".join(cells),
                    })
        return segments, "python-docx", warnings
    except Exception:
        pass

    # Pure stdlib zip + XML fallback
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        p_idx = 0
        for p in root.findall(".//w:p", ns):
            texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
            joined = "".join(texts).strip()
            if joined:
                p_idx += 1
                segments.append({
                    "locator": f"{rel_path}:para{p_idx}",
                    "file": rel_path,
                    "text": joined,
                })
        return segments, "stdlib-docx-xml", warnings
    except Exception as e:
        warnings.append(f"[UNREADABLE] Failed to extract DOCX {rel_path}: {e}")
        return segments, "failed", warnings


def extract_xml_or_html(path, rel_path):
    """Extract section-anchored text from JATS/XML/HTML."""
    segments = []
    warnings = []
    raw, _ = safe_read_text(path)
    try:
        root = ET.fromstring(raw)
        sec_idx = 0
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag in ("sec", "section", "abstract", "fig", "caption", "table-wrap", "p", "title"):
                txt = " ".join("".join(elem.itertext()).split())
                if len(txt) >= 3 and tag in ("title", "p", "caption"):
                    sec_idx += 1
                    eid = elem.attrib.get("id") or f"{tag}{sec_idx}"
                    segments.append({
                        "locator": f"{rel_path}:{eid}",
                        "file": rel_path,
                        "tag": tag,
                        "text": txt,
                    })
        if segments:
            return segments, "stdlib-xml", warnings
    except Exception:
        pass

    # Fallback tag stripper for HTML / malformed XML
    stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    stripped = re.sub(r"<[^>]+>", "\n", stripped)
    stripped = html.unescape(stripped)
    for ln_no, line in enumerate(stripped.splitlines(), 1):
        line = " ".join(line.split())
        if line:
            segments.append({
                "locator": f"{rel_path}:L{ln_no}",
                "file": rel_path,
                "line": ln_no,
                "text": line,
            })
    return segments, "html-strip-fallback", warnings


def extract_table_file(path, rel_path):
    """Parse CSV/TSV into row segments and structured tabular summary."""
    segments = []
    warnings = []
    raw, _ = safe_read_text(path)
    delim = "\t" if rel_path.lower().endswith(".tsv") else ","
    reader = csv.reader(io.StringIO(raw), delimiter=delim)
    rows = list(reader)
    if not rows:
        return segments, None, "csv-empty", warnings
    headers = [h.strip() for h in rows[0]]
    data_rows = rows[1:]
    segments.append({
        "locator": f"{rel_path}:row1",
        "file": rel_path,
        "line": 1,
        "text": "Headers: " + " | ".join(headers),
    })
    numeric_cols = {}
    for r_idx, row in enumerate(data_rows, 2):
        line_txt = " | ".join(f"{headers[i] if i < len(headers) else f'col{i}'}={v.strip()}" for i, v in enumerate(row))
        segments.append({
            "locator": f"{rel_path}:row{r_idx}",
            "file": rel_path,
            "line": r_idx,
            "text": line_txt,
        })
        for i, v in enumerate(row):
            col = headers[i] if i < len(headers) else f"col{i}"
            try:
                num = float(v.strip())
                numeric_cols.setdefault(col, []).append(num)
            except Exception:
                pass
    col_stats = {}
    for col, vals in numeric_cols.items():
        if vals:
            col_stats[col] = {
                "count": len(vals),
                "min": min(vals),
                "max": max(vals),
                "mean": round(sum(vals) / len(vals), 6),
            }
    summary = {
        "file": rel_path,
        "headers": headers,
        "row_count": len(data_rows),
        "numeric_summary": col_stats,
        "sample_rows": data_rows[:5],
    }
    return segments, summary, "stdlib-csv", warnings


def extract_xlsx(path, rel_path):
    """Pure stdlib XLSX reader (sharedStrings + sheet1..N XML)."""
    segments = []
    warnings = []
    summaries = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            shared = []
            if "xl/sharedStrings.xml" in zf.namelist():
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        shared.append("".join(si.itertext()))
            sheet_names = sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
            for sname in sheet_names:
                sroot = ET.fromstring(zf.read(sname))
                rows = []
                for row in sroot.iter():
                    if row.tag.endswith("}row") or row.tag == "row":
                        rvals = []
                        for c in row:
                            if c.tag.endswith("}c") or c.tag == "c":
                                ctype = c.attrib.get("t", "")
                                v_el = None
                                for ch in c:
                                    if ch.tag.endswith("}v") or ch.tag == "v":
                                        v_el = ch
                                        break
                                if v_el is not None and v_el.text is not None:
                                    if ctype == "s" and v_el.text.isdigit() and int(v_el.text) < len(shared):
                                        rvals.append(shared[int(v_el.text)])
                                    else:
                                        rvals.append(v_el.text)
                                else:
                                    rvals.append("".join(c.itertext()).strip())
                        if any(rvals):
                            rows.append(rvals)
                if rows:
                    short_s = os.path.basename(sname).replace(".xml", "")
                    headers = rows[0]
                    for r_idx, rv in enumerate(rows, 1):
                        segments.append({
                            "locator": f"{rel_path}:{short_s}:row{r_idx}",
                            "file": rel_path,
                            "text": " | ".join(rv),
                        })
                    summaries.append({
                        "file": f"{rel_path}#{short_s}",
                        "headers": headers,
                        "row_count": max(0, len(rows) - 1),
                        "sample_rows": rows[1:6],
                    })
        return segments, summaries, "stdlib-xlsx-xml", warnings
    except Exception as e:
        warnings.append(f"[UNREADABLE] Failed to parse XLSX {rel_path}: {e}")
        return segments, summaries, "failed", warnings


def extract_text_lines(path, rel_path):
    """Extract line-anchored segments from Markdown, TXT, LaTeX, JSON, YAML."""
    raw, enc = safe_read_text(path)
    segments = []
    lines = raw.splitlines()
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped:
            segments.append({
                "locator": f"{rel_path}:L{i}",
                "file": rel_path,
                "line": i,
                "text": stripped,
            })
    return segments, f"text({enc})", []


def inspect_svg_dom(path, rel_path):
    """Inspect an existing SVG file for source-preserving editing and text/element provenance."""
    raw, enc = safe_read_text(path)
    segments = []
    warnings = []
    inventory = {
        "file": rel_path,
        "encoding": enc,
        "valid_xml": False,
        "width": None,
        "height": None,
        "viewBox": None,
        "layers": [],
        "text_elements": [],
        "shape_counts": {},
        "fonts_declared": [],
        "colors_used": [],
        "has_embedded_raster": False,
    }
    try:
        root = ET.fromstring(raw)
        inventory["valid_xml"] = True
    except ET.ParseError as e:
        warnings.append(f"Invalid SVG XML in {rel_path}: {e}")
        return segments, inventory, warnings

    inventory["width"] = root.attrib.get("width")
    inventory["height"] = root.attrib.get("height")
    inventory["viewBox"] = root.attrib.get("viewBox")

    fonts = set()
    colors = set()
    shape_counts = {}

    def strip_ns(tag):
        return tag.split("}")[-1] if "}" in tag else tag

    # Parse <style> font-family declarations
    for elem in root.iter():
        t = strip_ns(elem.tag)
        if t == "style" and elem.text:
            for fm in re.findall(r"font-family\s*:\s*([^;}\n]+)", elem.text):
                fonts.add(fm.strip())
        if t == "image":
            inventory["has_embedded_raster"] = True
        if t in ("rect", "circle", "ellipse", "polygon", "polyline", "line", "path", "text", "g"):
            shape_counts[t] = shape_counts.get(t, 0) + 1
        if t == "g":
            gid = elem.attrib.get("id")
            if gid:
                inventory["layers"].append({
                    "id": gid,
                    "child_count": len(list(elem)),
                    "transform": elem.attrib.get("transform", ""),
                })
        for attr in ("fill", "stroke"):
            val = elem.attrib.get(attr, "")
            if val and val not in ("none", "transparent") and not val.startswith("url("):
                colors.add(val)
        style_str = elem.attrib.get("style", "")
        if style_str:
            for fm in re.findall(r"font-family\s*:\s*([^;]+)", style_str):
                fonts.add(fm.strip())
            for cm in re.findall(r"(?:fill|stroke)\s*:\s*(#[0-9a-fA-F]{3,8}|rgb\([^)]+\))", style_str):
                colors.add(cm.strip())
        if elem.attrib.get("font-family"):
            fonts.add(elem.attrib["font-family"].strip())

        if t == "text":
            txt = " ".join("".join(elem.itertext()).split())
            tid = elem.attrib.get("id") or f"text_{len(inventory['text_elements']) + 1}"
            rec = {
                "id": tid,
                "x": elem.attrib.get("x"),
                "y": elem.attrib.get("y"),
                "font_size": elem.attrib.get("font-size"),
                "fill": elem.attrib.get("fill"),
                "text": txt,
            }
            inventory["text_elements"].append(rec)
            if txt:
                segments.append({
                    "locator": f"{rel_path}:svg#{tid}",
                    "file": rel_path,
                    "svg_id": tid,
                    "text": txt,
                })

    inventory["shape_counts"] = shape_counts
    inventory["fonts_declared"] = sorted(fonts)
    inventory["colors_used"] = sorted(colors)[:40]
    return segments, inventory, warnings


def detect_flow_type(text):
    for ftype, patterns in FLOW_KEYWORDS:
        for pat in patterns:
            if re.search(pat, text, re.IGNORECASE):
                return ftype
    return "dependency"


def extract_domain_entities(segments):
    """Extract apparatus components, parameters/units, process steps, connections, and decisions."""
    components = OrderedDict()
    parameters = []
    seen_params = set()
    process_steps = []
    connections = []
    decisions_and_loops = []

    for seg in segments:
        txt = seg["text"]
        loc = seg["locator"]

        # 1. Components
        for glyph_hint, patterns in COMPONENT_KEYWORDS:
            for pat in patterns:
                for m in re.finditer(pat, txt, re.IGNORECASE):
                    matched = m.group(0).strip()
                    key = (glyph_hint, matched.lower())
                    if key not in components:
                        components[key] = {
                            "name": matched,
                            "glyph_hint": glyph_hint,
                            "mentions": 0,
                            "source_locators": [],
                            "sample_context": txt[:200],
                        }
                    components[key]["mentions"] += 1
                    if loc not in components[key]["source_locators"] and len(components[key]["source_locators"]) < 10:
                        components[key]["source_locators"].append(loc)

        # 2. Parameters & units
        for m in PARAM_RE.finditer(txt):
            raw_p = " ".join(m.group(0).split())
            nums = re.findall(r"[+-]?\d+(?:\.\d+)?", raw_p)
            dedup_key = (raw_p.lower(), loc)
            if dedup_key not in seen_params:
                seen_params.add(dedup_key)
                start = max(0, m.start() - 40)
                end = min(len(txt), m.end() + 40)
                parameters.append({
                    "raw": raw_p,
                    "values": [float(x) for x in nums],
                    "context": txt[start:end].strip(),
                    "source_locator": loc,
                })

        # 3. Process steps / roadmap phases
        for subline in txt.splitlines():
            sm = STEP_RE.match(subline)
            if sm:
                num_tok = sm.group(1) or sm.group(2) or sm.group(3)
                desc = sm.group(4).strip()
                process_steps.append({
                    "step_token": num_tok,
                    "description": desc[:180],
                    "source_locator": loc,
                })

        # 4. Directed connections
        for cm in ARROW_CONN_RE.finditer(txt):
            src = cm.group(1).strip(" ,.;:()[]{}")
            dst = cm.group(2).strip(" ,.;:()[]{}")
            if len(src) >= 2 and len(dst) >= 2:
                connections.append({
                    "from": src,
                    "to": dst,
                    "flow_type_hint": detect_flow_type(txt),
                    "evidence": cm.group(0).strip()[:160],
                    "source_locator": loc,
                })
        for cm in VERB_CONN_RE.finditer(txt):
            src = cm.group(1).strip(" ,.;:()[]{}")
            dst = cm.group(2).strip(" ,.;:()[]{}")
            if len(src) >= 2 and len(dst) >= 2:
                connections.append({
                    "from": src,
                    "to": dst,
                    "flow_type_hint": detect_flow_type(txt),
                    "evidence": cm.group(0).strip()[:160],
                    "source_locator": loc,
                })
        for cm in ZH_CONN_RE.finditer(txt):
            src = cm.group(1).strip()
            dst = cm.group(2).strip()
            if len(src) >= 2 and len(dst) >= 2:
                connections.append({
                    "from": src,
                    "to": dst,
                    "flow_type_hint": detect_flow_type(txt),
                    "evidence": cm.group(0).strip()[:160],
                    "source_locator": loc,
                })

        # 5. Decisions & loops
        if DECISION_RE.search(txt):
            decisions_and_loops.append({
                "snippet": txt[:200],
                "source_locator": loc,
            })

    # Deduplicate connections preserving order
    dedup_conns = []
    seen_c = set()
    for c in connections:
        ck = (c["from"].lower(), c["to"].lower())
        if ck not in seen_c:
            seen_c.add(ck)
            dedup_conns.append(c)

    comp_list = sorted(components.values(), key=lambda x: (-x["mentions"], x["name"].lower()))
    return {
        "components": comp_list,
        "parameters": parameters,
        "process_steps": process_steps[:120],
        "connections": dedup_conns[:150],
        "decisions_and_loops": decisions_and_loops[:80],
    }


def detect_fonts_and_renderers():
    """Probe available CJK/Latin fonts and SVG->PNG/PDF rendering backends."""
    renderers = {
        "rsvg-convert": bool(shutil.which("rsvg-convert")),
        "inkscape": bool(shutil.which("inkscape")),
        "cairosvg": False,
        "matplotlib": False,
        "PIL": False,
        "pymupdf": False,
    }
    try:
        import cairosvg  # type: ignore  # noqa: F401
        renderers["cairosvg"] = True
    except Exception:
        pass
    try:
        import matplotlib  # type: ignore  # noqa: F401
        renderers["matplotlib"] = True
    except Exception:
        pass
    try:
        import PIL  # type: ignore  # noqa: F401
        renderers["PIL"] = True
    except Exception:
        pass
    try:
        import pymupdf  # type: ignore  # noqa: F401
        renderers["pymupdf"] = True
    except Exception:
        try:
            import fitz  # type: ignore  # noqa: F401
            renderers["pymupdf"] = True
        except Exception:
            pass

    preferred_cjk = [
        "Noto Sans CJK SC", "Source Han Sans SC",
        "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Droid Sans Fallback",
        "Microsoft YaHei", "SimHei", "SimSun", "PingFang SC", "Hiragino Sans GB", "Noto Sans SC",
    ]
    found_cjk = []
    found_latin = []

    # Probe via fc-list (Linux/macOS)
    if shutil.which("fc-list"):
        try:
            proc = subprocess.run(
                ["fc-list", ":lang=zh", "family"],
                capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace"
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    for fam in line.split(","):
                        fam = fam.strip()
                        if fam and fam not in found_cjk:
                            found_cjk.append(fam)
        except Exception:
            pass

    # Probe via matplotlib.font_manager (cross-platform Linux/Windows/macOS, skip thin VF fonts)
    if renderers["matplotlib"]:
        try:
            from matplotlib import font_manager  # type: ignore
            all_names = set()
            for f in font_manager.fontManager.ttflist:
                fname = os.path.basename(getattr(f, "fname", "") or "").lower()
                weight = getattr(f, "weight", 400)
                if "-vf." in fname or "variable" in fname:
                    continue
                if isinstance(weight, (int, float)) and weight < 350:
                    continue
                all_names.add(f.name)
            for cname in preferred_cjk:
                if cname in all_names and cname not in found_cjk:
                    found_cjk.append(cname)
            for lname in ("DejaVu Sans", "Liberation Sans", "Arial", "Helvetica", "Calibri"):
                if lname in all_names and lname not in found_latin:
                    found_latin.append(lname)
        except Exception:
            pass

    # Order found_cjk by preferred priority
    ordered_cjk = [c for c in preferred_cjk if c in found_cjk] + [c for c in found_cjk if c not in preferred_cjk]
    return {
        "renderers": renderers,
        "cjk_fonts_detected": ordered_cjk[:12],
        "latin_fonts_detected": found_latin[:8],
        "recommended_cjk_font": ordered_cjk[0] if ordered_cjk else None,
    }


def parse_output_contract(case_obj):
    """Extract required top-level output_contract field names regardless of list or dict format."""
    oc = case_obj.get("output_contract")
    required_fields = []
    if isinstance(oc, list):
        required_fields = [str(x) for x in oc]
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            required_fields = [str(x) for x in oc["required_fields"]]
        elif isinstance(oc.get("required"), list):
            required_fields = [str(x) for x in oc["required"]]
        elif isinstance(oc.get("fields"), dict):
            required_fields = list(oc["fields"].keys())
        elif isinstance(oc.get("fields"), list):
            required_fields = [str(x) for x in oc["fields"]]
        else:
            required_fields = [
                k for k in oc.keys()
                if k not in ("description", "format", "version", "notes", "schema_version")
            ]
    return required_fields, oc


def infer_recommended_mode(case_obj, task_text, entities, existing_svgs):
    """Recommend diagram mode from actual input evidence (never filename alone)."""
    combined = (task_text + "\n" + json.dumps(case_obj, ensure_ascii=False)).lower()
    if existing_svgs and any(w in combined for w in ("edit", "modify", "revise", "patch", "update svg", "修改", "编辑", "修订")):
        return "svg_edit"
    roadmap_hits = sum(
        1 for w in ("roadmap", "milestone", "work package", "phase 1", "phase 2", "stage 1", "swimlane", "技术路线", "里程碑", "研究路线", "分阶段")
        if w in combined
    )
    apparatus_hits = sum(
        1 for w in ("apparatus", "schematic", "reactor", "laser", "pump", "valve", "optical", "setup", "instrument", "装置", "光路", "管路", "实验系统", "仪器")
        if w in combined
    )
    flow_hits = sum(
        1 for w in ("flowchart", "workflow", "protocol", "step 1", "assay", "procedure", "流程图", "工艺流程", "操作步骤")
        if w in combined
    )
    if apparatus_hits >= roadmap_hits and apparatus_hits >= flow_hits and (apparatus_hits > 0 or len(entities["components"]) >= 3):
        return "apparatus_schematic"
    if roadmap_hits > apparatus_hits and roadmap_hits >= flow_hits:
        return "technical_roadmap"
    if flow_hits > 0 or len(entities["process_steps"]) >= 3:
        return "process_flowchart"
    return "apparatus_schematic"


def run_intake(input_dir, case_json_path, task_md_path, out_path, brief_out_path, max_ocr_pages=15):
    input_dir = os.path.abspath(input_dir)
    case_path = case_json_path or os.path.join(input_dir, "case.json")
    task_path = task_md_path or os.path.join(input_dir, "task.md")

    warnings = []
    case_obj = {}
    if os.path.isfile(case_path):
        try:
            raw_c, _ = safe_read_text(case_path)
            case_obj = json.loads(raw_c)
        except Exception as e:
            warnings.append(f"Failed to parse case.json ({case_path}): {e}")
    else:
        warnings.append(f"case.json not found at {case_path}")

    task_text = ""
    if os.path.isfile(task_path):
        task_text, _ = safe_read_text(task_path)
    else:
        warnings.append(f"task.md not found at {task_path}")

    required_fields, raw_contract = parse_output_contract(case_obj)

    files_manifest = []
    all_segments = []
    tabular_data = []
    existing_svgs = []

    if os.path.isdir(input_dir):
        for dirpath, dirnames, filenames in os.walk(input_dir):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                fpath = os.path.join(dirpath, fn)
                rel = os.path.relpath(fpath, input_dir).replace("\\", "/")
                ext = os.path.splitext(fn)[1].lower()
                sz = os.path.getsize(fpath)
                fhash = sha256_file(fpath)

                segs = []
                backend = "skipped"
                fwarns = []

                if ext == ".pdf":
                    segs, backend, fwarns = extract_pdf(fpath, rel, max_ocr_pages=max_ocr_pages)
                elif ext == ".docx":
                    segs, backend, fwarns = extract_docx(fpath, rel)
                elif ext == ".svg":
                    segs, inv, fwarns = inspect_svg_dom(fpath, rel)
                    existing_svgs.append(inv)
                    backend = "stdlib-svg-dom"
                elif ext in XML_EXTS:
                    segs, backend, fwarns = extract_xml_or_html(fpath, rel)
                elif ext in TABLE_EXTS:
                    segs, tsum, backend, fwarns = extract_table_file(fpath, rel)
                    if tsum:
                        tabular_data.append(tsum)
                elif ext == ".xlsx":
                    segs, tsums, backend, fwarns = extract_xlsx(fpath, rel)
                    tabular_data.extend(tsums)
                elif ext in TEXT_EXTS or ext in STRUCTURED_EXTS:
                    segs, backend, fwarns = extract_text_lines(fpath, rel)
                else:
                    # Attempt lightweight UTF-8 sniff for extensionless text files
                    if sz <= 256 * 1024:
                        try:
                            with open(fpath, "rb") as bf:
                                raw_b = bf.read()
                            if b"\x00" not in raw_b:
                                segs, backend, fwarns = extract_text_lines(fpath, rel)
                            else:
                                backend = "binary-unparsed"
                                fwarns.append(f"Binary file not text-parsed: {rel} ({sz} bytes)")
                        except Exception as e:
                            backend = "read-error"
                            fwarns.append(str(e))
                    else:
                        backend = "binary-skipped"
                        fwarns.append(f"Large non-text file skipped: {rel} ({sz} bytes)")

                all_segments.extend(segs)
                warnings.extend(fwarns)
                files_manifest.append({
                    "path": rel,
                    "ext": ext,
                    "bytes": sz,
                    "sha256": fhash,
                    "backend": backend,
                    "segment_count": len(segs),
                    "warnings": fwarns,
                })
    else:
        warnings.append(f"Input directory does not exist: {input_dir}")

    entities = extract_domain_entities(all_segments)
    env_info = detect_fonts_and_renderers()
    recommended_mode = infer_recommended_mode(case_obj, task_text, entities, existing_svgs)

    index_obj = {
        "schema_version": "1.0.0",
        "tool": "diagram_source_intake.py",
        "tool_version": SCRIPT_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": input_dir,
        "case_meta": {
            "case_id": case_obj.get("case_id", ""),
            "title": case_obj.get("title", ""),
            "output_contract_fields": required_fields,
            "output_contract_raw": raw_contract,
            "raw_case_json": case_obj,
            "task_md_present": bool(task_text),
            "task_md_excerpt": task_text[:2500],
            "recommended_mode": recommended_mode,
        },
        "environment": env_info,
        "files_manifest": files_manifest,
        "existing_svgs": existing_svgs,
        "tabular_data": tabular_data,
        "extracted_entities": entities,
        "segments": all_segments,
        "warnings": warnings,
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index_obj, f, ensure_ascii=False, indent=2)

    brief_obj = {
        "case_id": case_obj.get("case_id", ""),
        "recommended_mode": recommended_mode,
        "output_contract_fields": required_fields,
        "files": [{"path": x["path"], "backend": x["backend"], "segments": x["segment_count"]} for x in files_manifest],
        "existing_svgs": [
            {
                "file": s["file"],
                "viewBox": s["viewBox"],
                "layers": [l["id"] for l in s["layers"]],
                "text_count": len(s["text_elements"]),
            }
            for s in existing_svgs
        ],
        "top_components": entities["components"][:25],
        "top_parameters": entities["parameters"][:40],
        "steps_detected": entities["process_steps"][:30],
        "connections_detected": entities["connections"][:30],
        "decisions_detected_count": len(entities["decisions_and_loops"]),
        "tabular_files": [{"file": t["file"], "headers": t["headers"], "rows": t["row_count"]} for t in tabular_data],
        "environment": env_info,
        "warnings": warnings,
        "next_step_hint": (
            "Use schematic_roadmap_compiler.py --edit-svg <input_svg> --patch /app/work/svg_patch.json"
            if recommended_mode == "svg_edit"
            else f"Use schematic_roadmap_compiler.py --scaffold --source-index {out_path} --mode {recommended_mode} --out /app/work/diagram_spec.json"
        ),
    }

    if brief_out_path:
        os.makedirs(os.path.dirname(os.path.abspath(brief_out_path)), exist_ok=True)
        with open(brief_out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(brief_obj, f, ensure_ascii=False, indent=2)

    return index_obj, brief_obj


def main():
    ap = argparse.ArgumentParser(
        description="Extract provenance-anchored apparatus components, parameters, steps, flows, and SVG DOM inventory from /input/."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json.")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md.")
    ap.add_argument("--out", default="/app/work/diagram_source_index.json", help="Output path for full source index JSON.")
    ap.add_argument("--brief-out", default="/app/work/case_brief.json", help="Output path for compact LLM case brief JSON.")
    ap.add_argument("--max-ocr-pages", type=int, default=15, help="Max PDF pages to OCR when falling back on scanned PDFs.")
    args = ap.parse_args()

    idx, brief = run_intake(
        input_dir=args.input_dir,
        case_json_path=args.case_json,
        task_md_path=args.task_md,
        out_path=args.out,
        brief_out_path=args.brief_out,
        max_ocr_pages=args.max_ocr_pages,
    )
    print(json.dumps({
        "status": "ok",
        "case_id": brief["case_id"],
        "recommended_mode": brief["recommended_mode"],
        "files_indexed": len(idx["files_manifest"]),
        "segments_indexed": len(idx["segments"]),
        "components_found": len(idx["extracted_entities"]["components"]),
        "parameters_found": len(idx["extracted_entities"]["parameters"]),
        "steps_found": len(idx["extracted_entities"]["process_steps"]),
        "connections_found": len(idx["extracted_entities"]["connections"]),
        "existing_svgs": len(idx["existing_svgs"]),
        "recommended_cjk_font": brief["environment"]["recommended_cjk_font"],
        "out": args.out,
        "brief_out": args.brief_out,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
