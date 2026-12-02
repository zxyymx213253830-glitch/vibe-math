#!/usr/bin/env python3
"""Deterministic multi-format scientific paper indexer for claim & data extraction.

Reads /input/case.json, /input/task.md, /input/target-fields.json (when present),
and all scientific source files under /input/ (.pdf, .tex, .md, .txt, .xml/.nxml,
.html, .docx, .csv, .tsv, .json, .jsonl). Produces:
  1. /app/work/source_index.json — full structural index with exact locators
  2. /app/work/case_brief.json   — compact navigation brief, target-field candidate
     hits, cross-source conflict hints, figure-only candidates, and runtime warnings.

Zero hard third-party dependencies (Python 3.8+ stdlib baseline).
Optional PDF/OCR accelerators used gracefully when available:
  pymupdf (fitz) -> pdfplumber -> pypdf/pypdf2 -> pdftotext -> pdftoppm+tesseract.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.0.0"

# Control/meta files that describe the task contract rather than scientific papers
META_FILENAMES = {
    "case.json",
    "task.md",
    "target-fields.json",
    "target_fields.json",
    "output_contract.json",
}

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".tex",
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".xml",
    ".nxml",
    ".jats",
    ".html",
    ".htm",
    ".docx",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
}

# Section role taxonomy for attribution & conflict analysis
SECTION_ROLE_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("abstract", re.compile(r"\b(abstract|summary|摘要)\b", re.I)),
    ("references", re.compile(r"\b(references|bibliography|works cited|参考文献)\b", re.I)),
    ("supplement", re.compile(r"\b(supplement|supplementary|appendix|supporting information|补充材料|附录)\b", re.I)),
    ("introduction", re.compile(r"\b(introduction|background|related work|prior work|literature review|引言|背景|相关工作)\b", re.I)),
    ("methods", re.compile(r"\b(method|methods|methodology|materials and methods|experimental|setup|dataset|implementation|protocol|实验设置|方法|材料与方法)\b", re.I)),
    ("results", re.compile(r"\b(result|results|findings|evaluation|experiments|performance|ablation|main results|结果|实验结果)\b", re.I)),
    ("discussion", re.compile(r"\b(discussion|limitation|limitations|threats to validity|讨论|局限)\b", re.I)),
    ("conclusion", re.compile(r"\b(conclusion|conclusions|concluding remarks|结论|总结)\b", re.I)),
]

# Quantitative extraction patterns
UNIT_CORE = (
    r"%|percentage\s+points?|pp\b|ppm\b|ppb\b|bps\b|"
    r"mg/kg(?:/day|/d)?|mg/L|mg/dL|mg/mL|ug/mL|μg/mL|ng/mL|g/L|g/mol|kg/m3|kg/m\^3|"
    r"mM|uM|μM|nM|pM|mol/L|mmol/L|M\b|"
    r"°C|℃|degC|K\b|°F|"
    r"GPa|MPa|kPa|Pa\b|bar\b|atm\b|mmHg|Torr|"
    r"mAh/g|mAh\s*g-1|Wh/kg|mA/cm2|mA/cm\^2|mW/cm2|W/m2|W/mK|S/m|S/cm|"
    r"kW|MW|GW|mW|uW|μW|W\b|kJ/mol|kcal/mol|J/g|J\b|kWh|"
    r"GeV|MeV|keV|meV|eV\b|"
    r"nm|um|μm|mm|cm|km|m\b|Å|angstrom|"
    r"ns|us|μs|ms|sec|s\b|min|hr|hrs|h\b|days?|weeks?|months?|years?|yr|yrs|"
    r"GHz|MHz|kHz|Hz\b|dBm|dBi|dB\b|"
    r"TFLOPs|GFLOPs|MFLOPs|FLOPs|MACs|GMACs|"
    r"TB|GB|MB|KB|GiB|MiB|KiB|bits?/s|Gbps|Mbps|kbps|bps|"
    r"tokens?/s|tok/s|samples?/s|fps|iter/s|epochs?|"
    r"mV|kV|V\b|mA|uA|μA|nA|A\b|MΩ|kΩ|Ω|ohm|"
    r"m2/g|m\^2/g|cm2|mm2|m2|mL|uL|μL|L\b|kg|mg|ug|μg|ng|g\b|"
    r"fold|-fold|x\b|×"
)

NUM_RE = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+|\s*[×x]\s*10\^?[+-]?\d+)?"

RE_PLUS_MINUS = re.compile(
    rf"(?P<val>{NUM_RE})\s*(?:±|\+/-|\+\s*/\s*-)\s*(?P<err>{NUM_RE})\s*(?P<unit>{UNIT_CORE})?(?:\s*\((?P<err_type>SD|SEM|SE|IQR|std|s\.d\.|s\.e\.m\.|95%\s*CI|CI)\))?",
    re.UNICODE,
)
RE_CI = re.compile(
    r"(?P<level>\d{2}%\s*CI|CI\s*95%?|confidence\s+interval)\s*[:=]?\s*[\[\(]?\s*"
    rf"(?P<lo>{NUM_RE})\s*(?:to|,|–|—|-|~)\s*(?P<hi>{NUM_RE})\s*[\]\)]?\s*(?P<unit>{UNIT_CORE})?",
    re.I | re.UNICODE,
)
RE_PVAL = re.compile(
    r"\b[pP](?:\s*-?\s*value)?\s*(?P<op><=|>=|<|>|=)\s*(?P<val>(?:0?\.\d+|\d+(?:\.\d+)?(?:[eE][+-]?\d+|\s*[×x]\s*10\^?[+-]?\d+)))",
    re.UNICODE,
)
RE_SAMPLE_N = re.compile(
    r"\b[nN]\s*=\s*(?P<val>\d{1,3}(?:,\d{3})+|\d+)(?:\s*(?P<qual>per\s+group|patients?|samples?|subjects?|trials?|runs?|seeds?|pairs?|cells?|mice|animals?|instances?))?",
    re.I,
)
RE_RANGE = re.compile(
    rf"(?P<lo>{NUM_RE})\s*(?:–|—|\bto\b)\s*(?P<hi>{NUM_RE})\s*(?P<unit>{UNIT_CORE})",
    re.UNICODE,
)
RE_METRIC_VAL = re.compile(
    r"\b(?P<metric>accuracy|acc|F1(?:-score)?|AUROC|AUC|AUPRC|RMSE|MAE|MSE|R2|R\^2|R²|BLEU(?:-\d)?|ROUGE(?:-[12L])?|mAP|IoU|Dice|sensitivity|specificity|precision|recall|HR|OR|RR|IRR|PCE|Voc|Jsc|FF|perplexity|PPL|latency|throughput|top-1|top-5)\s*(?:of|=|:|was|reached|achieved)?\s*"
    rf"(?P<val>{NUM_RE})\s*(?P<unit>{UNIT_CORE})?",
    re.I | re.UNICODE,
)
RE_NUM_UNIT = re.compile(
    rf"(?P<val>{NUM_RE})\s*(?P<unit>{UNIT_CORE})",
    re.UNICODE,
)

# Attribution & epistemic lexical cues
RE_CITED_PRIOR = re.compile(
    r"(\b[A-Z][A-Za-z\-]+(?:\s+and\s+[A-Z][A-Za-z\-]+|\s+et\s+al\.?)\s*(?:\(\d{4}[a-z]?\)|\[\d+(?:[,\-–\s]+\d+)*\])|"
    r"\(\s*[A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s*\d{4}[a-z]?\s*\)|"
    r"\b(?:prior|previous|earlier|existing|literature|published)\s+(?:work|works|study|studies|report|reports|methods?|models?|baselines?|findings?)\b|"
    r"\b(?:reported|shown|found|demonstrated|achieved|observed)\s+(?:by|in)\s+(?:[A-Z][A-Za-z\-]+|\[\d+\])|"
    r"(?:前人研究|已有研究|先前研究|文献\s*\[\d+\]|据报道))",
    re.UNICODE,
)
RE_AUTHOR_OWN = re.compile(
    r"(\b(?:we|our|this\s+study|this\s+work|this\s+paper|the\s+present\s+study|here\s+we|our\s+(?:method|model|approach|framework|results|experiments|findings|system|proposed))\b|"
    r"(?:本文|本研究|我们提出|我们发现|我们的实验|本工作))",
    re.I | re.UNICODE,
)
RE_NUMERIC_CITE = re.compile(r"\[\s*\d+(?:\s*[-–,]\s*\d+)*\s*\]")

RE_HEDGING_SPECULATIVE = re.compile(
    r"\b(may|might|could|possibly|potentially|speculate|speculative|hypothesize|hypothesis|plausible|presumably|unlikely|unclear)\b|"
    r"(可能|或许|推测|假设|尚不清楚|有待验证)",
    re.I | re.UNICODE,
)
RE_HEDGING_SUGGESTIVE = re.compile(
    r"\b(suggests?|suggesting|indicates?|indicating|appears?\s+to|tends?\s+to|consistent\s+with|points?\s+to|implies?|implying|preliminary)\b|"
    r"(提示|倾向于|初步表明|似乎|与.*一致)",
    re.I | re.UNICODE,
)
RE_LIMITATION_CUES = re.compile(
    r"\b(limitation|limitations|caveat|caveats|limited\s+to|limited\s+by|only\s+tested|only\s+evaluated|does\s+not\s+generalize|did\s+not\s+reach\s+significance|small\s+sample|not\s+statistically\s+significant)\b|"
    r"(局限|局限性|仅适用于|仅在.*验证|样本量较小|未达到统计学显著)",
    re.I | re.UNICODE,
)
RE_FIG_REF = re.compile(
    r"\b(?:Supplementary\s+)?(?:Fig(?:ure)?s?\.?|Extended\s+Data\s+Fig\.?)\s*(S?\d+[a-zA-Z]?)\b|图\s*(S?\d+[a-zA-Z]?)",
    re.I | re.UNICODE,
)
RE_TABLE_REF = re.compile(
    r"\b(?:Supplementary\s+)?(?:Table|Tab\.?)\s*(S?\d+[a-zA-Z]?)\b|表\s*(S?\d+[a-zA-Z]?)",
    re.I | re.UNICODE,
)
RE_TABLE_CAPTION = re.compile(
    r"^\s*((?:Supplementary\s+)?(?:Table|Tab\.?)\s*(S?\d+[a-zA-Z]?)|(?:续)?表\s*(S?\d+[a-zA-Z]?))\s*([:.–—\-\s].*)?$",
    re.I | re.UNICODE,
)
RE_TABLE_CONT = re.compile(
    r"(\(\s*cont(?:inued|\.)?\s*\)|continued\s+from|续表)",
    re.I | re.UNICODE,
)
RE_FIG_CAPTION = re.compile(
    r"^\s*((?:Supplementary\s+)?(?:Fig(?:ure)?\.?|Extended\s+Data\s+Fig\.?)\s*(S?\d+[a-zA-Z]?)|图\s*(S?\d+[a-zA-Z]?))\s*[:.–—\-]\s*(.+)$",
    re.I | re.UNICODE,
)
RE_CID_GARBLE = re.compile(r"\(cid:\d+\)")

# Stopwords for lightweight keyword matching against target-fields.json
STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "into", "under", "over", "between", "value", "field", "data", "paper",
    "study", "result", "results", "metric", "report", "reported", "extract",
    "using", "used", "based", "per", "all", "its", "their", "our", "than",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def classify_section_role(title: str) -> str:
    t = normalize_ws(title)
    if not t:
        return "other"
    for role, pat in SECTION_ROLE_PATTERNS:
        if pat.search(t):
            return role
    return "other"


def detect_garble(text: str) -> List[Dict[str, Any]]:
    flags: List[Dict[str, Any]] = []
    if not text:
        return flags
    cids = RE_CID_GARBLE.findall(text)
    if cids:
        flags.append({"type": "cid_token", "count": len(cids), "sample": cids[:5]})
    pua = [ch for ch in text if 0xE000 <= ord(ch) <= 0xF8FF]
    if pua:
        flags.append({
            "type": "pua_glyph",
            "count": len(pua),
            "sample": [f"U+{ord(c):04X}" for c in pua[:5]],
        })
    repl = text.count("\ufffd")
    if repl:
        flags.append({"type": "replacement_char", "count": repl})
    ctrl = [ch for ch in text if unicodedata.category(ch) == "Cc" and ch not in ("\n", "\r", "\t")]
    if len(ctrl) >= 3:
        flags.append({"type": "control_chars", "count": len(ctrl)})
    return flags


def extract_quant_spans(text: str) -> List[Dict[str, Any]]:
    """Deterministically extract structured numeric/statistical spans from text."""
    spans: List[Dict[str, Any]] = []
    seen: set = set()

    def add_span(kind: str, raw: str, value: Optional[str], extra: Dict[str, Any]) -> None:
        key = (kind, normalize_ws(raw))
        if key in seen:
            return
        seen.add(key)
        item = {"kind": kind, "raw": normalize_ws(raw), "value": value}
        item.update(extra)
        spans.append(item)

    for m in RE_PLUS_MINUS.finditer(text):
        add_span(
            "value_with_error",
            m.group(0),
            m.group("val"),
            {
                "error": m.group("err"),
                "unit": (m.group("unit") or "").strip() or None,
                "error_type": (m.group("err_type") or "").strip() or None,
            },
        )
    for m in RE_CI.finditer(text):
        add_span(
            "confidence_interval",
            m.group(0),
            f"{m.group('lo')} to {m.group('hi')}",
            {
                "ci_level": normalize_ws(m.group("level")),
                "low": m.group("lo"),
                "high": m.group("hi"),
                "unit": (m.group("unit") or "").strip() or None,
            },
        )
    for m in RE_PVAL.finditer(text):
        add_span(
            "p_value",
            m.group(0),
            m.group("val"),
            {"operator": m.group("op")},
        )
    for m in RE_SAMPLE_N.finditer(text):
        add_span(
            "sample_size",
            m.group(0),
            m.group("val").replace(",", ""),
            {"qualifier": normalize_ws(m.group("qual") or "") or None},
        )
    for m in RE_RANGE.finditer(text):
        add_span(
            "range_with_unit",
            m.group(0),
            f"{m.group('lo')} to {m.group('hi')}",
            {"low": m.group("lo"), "high": m.group("hi"), "unit": m.group("unit").strip()},
        )
    for m in RE_METRIC_VAL.finditer(text):
        add_span(
            "metric_value",
            m.group(0),
            m.group("val"),
            {"metric": m.group("metric"), "unit": (m.group("unit") or "").strip() or None},
        )
    for m in RE_NUM_UNIT.finditer(text):
        raw = normalize_ws(m.group(0))
        # Skip if already captured inside value_with_error or range_with_unit
        if any(raw in s["raw"] for s in spans if s["kind"] in ("value_with_error", "range_with_unit", "confidence_interval")):
            continue
        add_span(
            "number_with_unit",
            raw,
            m.group("val"),
            {"unit": m.group("unit").strip()},
        )
    return spans[:40]


def analyze_attribution_and_hedging(text: str, section_role: str) -> Tuple[Dict[str, Any], Dict[str, List[str]]]:
    prior_hits = [normalize_ws(m.group(0)) for m in RE_CITED_PRIOR.finditer(text)]
    author_hits = [normalize_ws(m.group(0)) for m in RE_AUTHOR_OWN.finditer(text)]
    num_cites = RE_NUMERIC_CITE.findall(text)

    if section_role == "references":
        likely = "references"
    elif prior_hits and not author_hits:
        likely = "cited_prior_work"
    elif prior_hits and author_hits:
        likely = "mixed_comparison"
    elif num_cites and not author_hits and section_role in ("introduction", "discussion"):
        likely = "cited_prior_work"
    elif author_hits or section_role in ("abstract", "results", "methods", "conclusion"):
        likely = "author_own"
    else:
        likely = "unclassified"

    hedging = {
        "speculative": sorted({m.group(0).lower() for m in RE_HEDGING_SPECULATIVE.finditer(text)}),
        "suggestive": sorted({m.group(0).lower() for m in RE_HEDGING_SUGGESTIVE.finditer(text)}),
        "limitation": sorted({m.group(0).lower() for m in RE_LIMITATION_CUES.finditer(text)}),
    }
    attribution = {
        "likely_source": likely,
        "prior_work_cues": prior_hits[:6],
        "author_own_cues": author_hits[:6],
        "numeric_citations": num_cites[:10],
    }
    return attribution, hedging


def extract_refs(text: str) -> Tuple[List[str], List[str]]:
    figs = sorted({(m.group(1) or m.group(2) or "").strip() for m in RE_FIG_REF.finditer(text) if (m.group(1) or m.group(2))})
    tabs = sorted({(m.group(1) or m.group(2) or "").strip() for m in RE_TABLE_REF.finditer(text) if (m.group(1) or m.group(2))})
    return figs, tabs


def tokenize_keywords(text: str) -> List[str]:
    tokens = re.findall(r"[A-Za-z0-9_%\-\+\.]{2,}|[\u4e00-\u9fff]{2,}", text or "")
    out: List[str] = []
    for tok in tokens:
        low = tok.lower().strip(".-_")
        if len(low) >= 2 and low not in STOPWORDS:
            out.append(low)
    return out


# ---------------------------------------------------------------------------
# Case / target-fields normalization
# ---------------------------------------------------------------------------

def load_target_fields(path: Optional[Path]) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    if path is None or not path.is_file():
        return [], None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [], f"Failed to parse target-fields JSON ({path}): {exc}"

    entries: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        raw_items = raw
    elif isinstance(raw, dict):
        raw_items = None
        for key in ("fields", "target_fields", "targets", "items", "schema", "extraction_fields"):
            if isinstance(raw.get(key), list):
                raw_items = raw[key]
                break
        if raw_items is None:
            # Dict mapping field_id -> spec
            raw_items = []
            for k, v in raw.items():
                if k in ("version", "schema_version", "case_id", "description", "notes", "metadata"):
                    continue
                if isinstance(v, dict):
                    item = dict(v)
                    item.setdefault("field_id", k)
                    raw_items.append(item)
                elif isinstance(v, str):
                    raw_items.append({"field_id": k, "description": v})
    else:
        return [], f"Unsupported target-fields.json top-level type: {type(raw).__name__}"

    for idx, item in enumerate(raw_items):
        if isinstance(item, str):
            fid = item.strip()
            spec: Dict[str, Any] = {"field_id": fid}
        elif isinstance(item, dict):
            fid = str(
                item.get("field_id")
                or item.get("id")
                or item.get("key")
                or item.get("name")
                or f"field_{idx + 1}"
            ).strip()
            spec = dict(item)
            spec["field_id"] = fid
        else:
            continue

        label = str(spec.get("name") or spec.get("label") or spec.get("title") or fid)
        desc = str(spec.get("description") or spec.get("question") or spec.get("definition") or "")
        unit_hint = spec.get("units") or spec.get("unit") or spec.get("expected_unit")
        stat_hint = spec.get("statistic") or spec.get("metric") or spec.get("expected_statistic")
        cond_hint = spec.get("experimental_condition") or spec.get("condition") or spec.get("conditions")
        comp_hint = spec.get("comparator") or spec.get("baseline")
        kw_blob = " ".join(
            str(x) for x in (fid.replace("_", " "), label, desc, unit_hint or "", stat_hint or "", cond_hint or "", comp_hint or "")
        )
        entries.append({
            "field_id": fid,
            "label": label,
            "description": desc,
            "expected_unit": unit_hint,
            "expected_statistic": stat_hint,
            "condition_hint": cond_hint,
            "comparator_hint": comp_hint,
            "keywords": sorted(set(tokenize_keywords(kw_blob))),
            "raw_spec": spec,
        })
    return entries, None


# ---------------------------------------------------------------------------
# PDF Parsing (multi-backend + column-aware + cross-page table stitching + OCR)
# ---------------------------------------------------------------------------

def _column_sort_blocks(blocks: List[Tuple[float, float, float, float, str]], page_width: float) -> List[Tuple[float, float, float, float, str]]:
    """Sort PDF text blocks in natural reading order for 1- or 2-column papers."""
    if not blocks or page_width <= 0:
        return blocks
    mid = page_width * 0.5
    # Heuristic: check if there are substantial narrow blocks cleanly on both sides of mid
    left_narrow = [b for b in blocks if b[2] <= mid + page_width * 0.04 and (b[2] - b[0]) < page_width * 0.55]
    right_narrow = [b for b in blocks if b[0] >= mid - page_width * 0.04 and (b[2] - b[0]) < page_width * 0.55]
    is_two_col = len(left_narrow) >= 2 and len(right_narrow) >= 2
    if not is_two_col:
        return sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))

    # Partition vertical bands separated by full-width blocks (title, abstract, wide tables)
    full_width = sorted(
        [b for b in blocks if (b[2] - b[0]) >= page_width * 0.58 and b[0] < mid and b[2] > mid],
        key=lambda b: b[1],
    )
    narrow = [b for b in blocks if b not in full_width]

    ordered: List[Tuple[float, float, float, float, str]] = []
    prev_y = -1e9
    for fw in full_width:
        band = [b for b in narrow if prev_y <= b[1] < fw[1]]
        band_left = sorted([b for b in band if (b[0] + b[2]) * 0.5 < mid], key=lambda b: (b[1], b[0]))
        band_right = sorted([b for b in band if (b[0] + b[2]) * 0.5 >= mid], key=lambda b: (b[1], b[0]))
        ordered.extend(band_left)
        ordered.extend(band_right)
        ordered.append(fw)
        prev_y = fw[1]
    tail = [b for b in narrow if b[1] >= prev_y]
    tail_left = sorted([b for b in tail if (b[0] + b[2]) * 0.5 < mid], key=lambda b: (b[1], b[0]))
    tail_right = sorted([b for b in tail if (b[0] + b[2]) * 0.5 >= mid], key=lambda b: (b[1], b[0]))
    ordered.extend(tail_left)
    ordered.extend(tail_right)
    return ordered


def _run_ocr_on_pdf_page(pdf_path: Path, page_num: int) -> Tuple[str, Optional[str]]:
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not pdftoppm or not tesseract:
        return "", "OCR skipped (pdftoppm or tesseract not available)"
    try:
        with tempfile.TemporaryDirectory(prefix="claim_ocr_") as tmp:
            prefix = os.path.join(tmp, "page")
            subprocess.run(
                [pdftoppm, "-png", "-r", "250", "-f", str(page_num), "-l", str(page_num), str(pdf_path), prefix],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=45,
            )
            pngs = sorted(Path(tmp).glob("page*.png"))
            if not pngs:
                return "", "pdftoppm produced no image"
            proc = subprocess.run(
                [tesseract, str(pngs[0]), "stdout", "--psm", "6"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=45,
            )
            return proc.stdout.decode("utf-8", errors="replace").strip(), None
    except Exception as exc:
        return "", f"OCR failed on page {page_num}: {exc}"


def _heuristic_tables_from_lines(
    lines: List[str],
    source_file: str,
    page: Optional[int],
    doc_prefix: str,
    start_idx: int,
) -> List[Dict[str, Any]]:
    """Fallback heuristic table parser for booktabs / whitespace-aligned academic tables."""
    tables: List[Dict[str, Any]] = []
    i = 0
    t_counter = start_idx
    while i < len(lines):
        m = RE_TABLE_CAPTION.match(lines[i])
        if not m:
            i += 1
            continue
        label = normalize_ws(m.group(1))
        caption = normalize_ws(lines[i])
        # Collect multi-line caption
        j = i + 1
        while j < len(lines) and lines[j].strip() and len(re.split(r"\s{2,}|\t", lines[j].strip())) == 1 and not RE_TABLE_CAPTION.match(lines[j]):
            if len(caption) > 350 or lines[j].strip().startswith(("Figure ", "Fig.", "Table ")):
                break
            caption += " " + lines[j].strip()
            j += 1
        # Collect multi-column rows immediately following caption
        raw_rows: List[List[str]] = []
        raw_lines: List[str] = [lines[i]]
        k = j
        blank_streak = 0
        while k < len(lines):
            ln = lines[k]
            if not ln.strip():
                blank_streak += 1
                if blank_streak >= 2 and raw_rows:
                    break
                k += 1
                continue
            blank_streak = 0
            if RE_TABLE_CAPTION.match(ln) or RE_FIG_CAPTION.match(ln):
                break
            cols = [c.strip() for c in re.split(r"\s{2,}|\t|\|", ln.strip()) if c.strip()]
            if len(cols) >= 2:
                raw_rows.append(cols)
                raw_lines.append(ln)
            elif raw_rows:
                # End of table block
                break
            k += 1
        if len(raw_rows) >= 2:
            t_counter += 1
            headers = raw_rows[0]
            rows_struct: List[Dict[str, Any]] = []
            for r_idx, r_cells in enumerate(raw_rows[1:], start=1):
                cells = []
                for c_idx, cell_text in enumerate(r_cells):
                    hdr = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx}"
                    cells.append({
                        "col_index": c_idx,
                        "header": hdr,
                        "text": cell_text,
                        "quant_spans": extract_quant_spans(cell_text),
                    })
                rows_struct.append({
                    "row_index": r_idx,
                    "page": page,
                    "cells": cells,
                })
            tables.append({
                "table_id": f"{doc_prefix}_T{t_counter}",
                "source_file": source_file,
                "label": label,
                "caption": caption,
                "pages": [page] if page is not None else [],
                "line_start": None,
                "line_end": None,
                "is_cross_page": False,
                "has_merged_cells": False,
                "is_continuation_hint": bool(RE_TABLE_CONT.search(caption)),
                "headers": headers,
                "rows": rows_struct,
                "raw_text": "\n".join(raw_lines),
            })
        i = max(i + 1, k)
    return tables


def _stitch_cross_page_tables(tables: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge continuation tables across consecutive PDF pages while keeping per-row page."""
    if len(tables) < 2:
        return tables
    stitched: List[Dict[str, Any]] = []
    for tbl in tables:
        if stitched:
            prev = stitched[-1]
            prev_pages = prev.get("pages") or []
            cur_pages = tbl.get("pages") or []
            consecutive = (
                bool(prev_pages)
                and bool(cur_pages)
                and cur_pages[0] in (prev_pages[-1], prev_pages[-1] + 1)
            )
            same_label = (
                bool(prev.get("label"))
                and bool(tbl.get("label"))
                and re.sub(r"\s+", "", prev["label"].lower()) == re.sub(r"\s+", "", tbl["label"].lower())
            )
            cont_hint = bool(tbl.get("is_continuation_hint")) or bool(RE_TABLE_CONT.search(tbl.get("caption", "")))
            prev_hdr = [normalize_ws(h).lower() for h in prev.get("headers") or []]
            cur_hdr = [normalize_ws(h).lower() for h in tbl.get("headers") or []]
            same_headers = bool(prev_hdr) and prev_hdr == cur_hdr
            same_col_count = (
                len(prev_hdr) >= 2
                and len(prev_hdr) == len(cur_hdr)
                and not tbl.get("label")
            )
            if consecutive and (same_label or cont_hint or same_headers or same_col_count):
                # Append rows, skipping duplicated header row if it repeats
                base_idx = len(prev["rows"])
                for r in tbl["rows"]:
                    row_copy = dict(r)
                    row_copy["row_index"] = base_idx + 1
                    base_idx += 1
                    # Remap headers to parent table headers if col count matches
                    if len(row_copy["cells"]) == len(prev["headers"]):
                        for c_i, cell in enumerate(row_copy["cells"]):
                            cell["header"] = prev["headers"][c_i]
                    prev["rows"].append(row_copy)
                # If continuation had no repeated header (its "headers" was actually a data row!)
                if not same_headers and not cont_hint and same_col_count and tbl.get("headers"):
                    # Keep cur headers as data row before cur rows if numeric values exist
                    if any(extract_quant_spans(h) for h in tbl["headers"]):
                        extra_cells = [
                            {
                                "col_index": c_i,
                                "header": prev["headers"][c_i] if c_i < len(prev["headers"]) else f"col_{c_i}",
                                "text": h,
                                "quant_spans": extract_quant_spans(h),
                            }
                            for c_i, h in enumerate(tbl["headers"])
                        ]
                        prev["rows"].insert(
                            len(prev["rows"]) - len(tbl["rows"]),
                            {"row_index": 0, "page": cur_pages[0], "cells": extra_cells},
                        )
                        for idx_fix, rr in enumerate(prev["rows"], start=1):
                            rr["row_index"] = idx_fix
                for p in cur_pages:
                    if p not in prev["pages"]:
                        prev["pages"].append(p)
                prev["is_cross_page"] = len(set(prev["pages"])) > 1
                prev["raw_text"] = (prev.get("raw_text", "") + "\n--- [CONTINUED PAGE] ---\n" + tbl.get("raw_text", "")).strip()
                continue
        stitched.append(tbl)
    return stitched


def parse_pdf_document(
    path: Path,
    rel_path: str,
    doc_prefix: str,
    ocr_pages_limit: int,
) -> Dict[str, Any]:
    warnings: List[str] = []
    backend = "none"
    page_texts: List[Dict[str, Any]] = []
    extracted_tables: List[Dict[str, Any]] = []
    ocr_used = 0

    # 1. Try PyMuPDF (pymupdf / fitz)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore

        backend = "pymupdf"
        doc = fitz.open(str(path))
        page_count = len(doc)
        t_seq = 0
        for p_idx in range(page_count):
            page_num = p_idx + 1
            page = doc[p_idx]
            blocks_raw = page.get_text("blocks")
            text_blocks = [
                (b[0], b[1], b[2], b[3], b[4])
                for b in blocks_raw
                if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()
            ]
            ordered = _column_sort_blocks(text_blocks, float(page.rect.width))
            block_strings = [b[4].strip() for b in ordered]
            full_text = "\n\n".join(block_strings)
            alnum_count = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", full_text))
            has_images = len(page.get_images()) > 0
            page_status = "ok"
            method = "pymupdf_blocks"

            if alnum_count < 30:
                if ocr_used < ocr_pages_limit:
                    ocr_txt, ocr_err = _run_ocr_on_pdf_page(path, page_num)
                    if ocr_txt and len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", ocr_txt)) >= 20:
                        full_text = ocr_txt
                        block_strings = [p.strip() for p in re.split(r"\n\s*\n", ocr_txt) if p.strip()]
                        page_status = "ocr_recovered"
                        method = "ocr_tesseract"
                        ocr_used += 1
                    else:
                        page_status = "unreadable_scan" if has_images or alnum_count == 0 else "sparse_text"
                        if ocr_err:
                            warnings.append(f"{rel_path} p.{page_num}: {ocr_err}")
                else:
                    page_status = "unreadable_scan" if has_images or alnum_count == 0 else "sparse_text"
                    warnings.append(f"{rel_path} p.{page_num}: near-zero text layer (status={page_status})")

            page_texts.append({
                "page": page_num,
                "status": page_status,
                "method": method,
                "blocks": block_strings,
                "text": full_text,
            })

            # Native PyMuPDF table detection (available in PyMuPDF >= 1.23)
            found_native = False
            if hasattr(page, "find_tables"):
                try:
                    tf = page.find_tables()
                    for tab in getattr(tf, "tables", []):
                        raw_grid = tab.extract()
                        cleaned = [
                            [normalize_ws(c or "") for c in row]
                            for row in raw_grid
                            if row and any(normalize_ws(c or "") for c in row)
                        ]
                        if len(cleaned) < 2:
                            continue
                        found_native = True
                        t_seq += 1
                        headers = cleaned[0]
                        # Look for nearest preceding Table caption in page text
                        cap_matches = [
                            normalize_ws(ln)
                            for ln in full_text.splitlines()
                            if RE_TABLE_CAPTION.match(ln)
                        ]
                        cap = cap_matches[0] if cap_matches else ""
                        lbl_m = RE_TABLE_CAPTION.match(cap) if cap else None
                        lbl = normalize_ws(lbl_m.group(1)) if lbl_m else ""
                        rows_struct = []
                        for r_i, r_vals in enumerate(cleaned[1:], start=1):
                            cells = []
                            for c_i, val in enumerate(r_vals):
                                hdr = headers[c_i] if c_i < len(headers) else f"col_{c_i}"
                                cells.append({
                                    "col_index": c_i,
                                    "header": hdr,
                                    "text": val,
                                    "quant_spans": extract_quant_spans(val),
                                })
                            rows_struct.append({"row_index": r_i, "page": page_num, "cells": cells})
                        extracted_tables.append({
                            "table_id": f"{doc_prefix}_T{t_seq}",
                            "source_file": rel_path,
                            "label": lbl,
                            "caption": cap,
                            "pages": [page_num],
                            "line_start": None,
                            "line_end": None,
                            "is_cross_page": False,
                            "has_merged_cells": any(c == "" for row in cleaned for c in row),
                            "is_continuation_hint": bool(RE_TABLE_CONT.search(cap)),
                            "headers": headers,
                            "rows": rows_struct,
                            "raw_text": "\n".join(" | ".join(r) for r in cleaned),
                        })
                except Exception:
                    pass
            if not found_native:
                heur = _heuristic_tables_from_lines(full_text.splitlines(), rel_path, page_num, doc_prefix, t_seq)
                t_seq += len(heur)
                extracted_tables.extend(heur)
        doc.close()
    except ImportError:
        backend = "none"
    except Exception as exc:
        warnings.append(f"pymupdf failed on {rel_path}: {exc}")
        backend = "none"

    # 2. Fallback: pdfplumber
    if backend == "none":
        try:
            import pdfplumber  # type: ignore

            backend = "pdfplumber"
            t_seq = 0
            with pdfplumber.open(str(path)) as pdf:
                for p_idx, page in enumerate(pdf.pages):
                    page_num = p_idx + 1
                    txt = page.extract_text() or ""
                    blocks = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
                    alnum = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", txt))
                    status = "ok" if alnum >= 30 else "unreadable_scan"
                    page_texts.append({"page": page_num, "status": status, "method": "pdfplumber", "blocks": blocks, "text": txt})
                    for raw_grid in (page.extract_tables() or []):
                        cleaned = [[normalize_ws(c or "") for c in row] for row in raw_grid if row and any(normalize_ws(c or "") for c in row)]
                        if len(cleaned) < 2:
                            continue
                        t_seq += 1
                        headers = cleaned[0]
                        rows_struct = [
                            {
                                "row_index": r_i,
                                "page": page_num,
                                "cells": [
                                    {"col_index": c_i, "header": headers[c_i] if c_i < len(headers) else f"col_{c_i}", "text": val, "quant_spans": extract_quant_spans(val)}
                                    for c_i, val in enumerate(r_vals)
                                ],
                            }
                            for r_i, r_vals in enumerate(cleaned[1:], start=1)
                        ]
                        extracted_tables.append({
                            "table_id": f"{doc_prefix}_T{t_seq}",
                            "source_file": rel_path,
                            "label": "",
                            "caption": "",
                            "pages": [page_num],
                            "line_start": None,
                            "line_end": None,
                            "is_cross_page": False,
                            "has_merged_cells": False,
                            "is_continuation_hint": False,
                            "headers": headers,
                            "rows": rows_struct,
                            "raw_text": "\n".join(" | ".join(r) for r in cleaned),
                        })
        except ImportError:
            backend = "none"
        except Exception as exc:
            warnings.append(f"pdfplumber failed on {rel_path}: {exc}")
            backend = "none"

    # 3. Fallback: pypdf / pypdf2
    if backend == "none":
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                backend = mod_name.lower()
                reader = mod.PdfReader(str(path))
                t_seq = 0
                for p_idx, page in enumerate(reader.pages):
                    page_num = p_idx + 1
                    txt = page.extract_text() or ""
                    blocks = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
                    alnum = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", txt))
                    status = "ok" if alnum >= 30 else "unreadable_scan"
                    page_texts.append({"page": page_num, "status": status, "method": backend, "blocks": blocks, "text": txt})
                    heur = _heuristic_tables_from_lines(txt.splitlines(), rel_path, page_num, doc_prefix, t_seq)
                    t_seq += len(heur)
                    extracted_tables.extend(heur)
                break
            except ImportError:
                continue
            except Exception as exc:
                warnings.append(f"{mod_name} failed on {rel_path}: {exc}")
                backend = "none"

    # 4. Fallback: pdftotext CLI
    if backend == "none":
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            try:
                proc = subprocess.run(
                    [pdftotext, "-layout", str(path), "-"],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=60,
                )
                backend = "pdftotext"
                raw_out = proc.stdout.decode("utf-8", errors="replace")
                pages = raw_out.split("\f")
                if pages and not pages[-1].strip():
                    pages = pages[:-1]
                t_seq = 0
                for p_idx, txt in enumerate(pages):
                    page_num = p_idx + 1
                    blocks = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
                    alnum = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", txt))
                    status = "ok" if alnum >= 30 else "unreadable_scan"
                    page_texts.append({"page": page_num, "status": status, "method": "pdftotext", "blocks": blocks, "text": txt})
                    heur = _heuristic_tables_from_lines(txt.splitlines(), rel_path, page_num, doc_prefix, t_seq)
                    t_seq += len(heur)
                    extracted_tables.extend(heur)
            except Exception as exc:
                warnings.append(f"pdftotext failed on {rel_path}: {exc}")
                backend = "none"

    if backend == "none":
        warnings.append(f"No working PDF parser available for {rel_path}; marked extraction_failed")
        return {
            "source_file": rel_path,
            "format": "pdf",
            "is_pdf": True,
            "backend": "none",
            "status": "extraction_failed",
            "page_count": 0,
            "unreadable_pages": [],
            "sections": [],
            "paragraphs": [],
            "tables": [],
            "figures": [],
            "warnings": warnings,
        }

    # Build sections, paragraphs, figures from page_texts
    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    unreadable_pages: List[int] = []

    sec_seq = 0
    para_seq = 0
    fig_seq = 0
    cur_sec_id = f"{doc_prefix}_S0"
    cur_sec_role = "other"
    sections.append({
        "section_id": cur_sec_id,
        "source_file": rel_path,
        "title": "Document Header / Front Matter",
        "level": 1,
        "role": "other",
        "page_start": 1,
        "page_end": 1,
        "line_start": None,
        "line_end": None,
    })

    heading_re = re.compile(
        r"^(?:(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+)?(Abstract|Introduction|Background|Related Work|Methods?|Materials and Methods|Experimental(?:\s+Setup|\s+Section)?|Results?|Results and Discussion|Discussion|Limitations?|Conclusions?|Supplementary(?:\s+Information|\s+Materials)?|References|摘要|引言|方法|材料与方法|实验设置|结果|实验结果|讨论|结论|补充材料|参考文献)\s*$",
        re.I | re.UNICODE,
    )

    for p_obj in page_texts:
        pno = p_obj["page"]
        if p_obj["status"] == "unreadable_scan":
            unreadable_pages.append(pno)
            continue
        sections[-1]["page_end"] = pno
        for blk in p_obj["blocks"]:
            cleaned = normalize_ws(blk)
            if not cleaned:
                continue
            # Check if block starts with a clean heading line
            first_line = blk.splitlines()[0].strip() if blk.splitlines() else ""
            if heading_re.match(first_line) and len(first_line) <= 80:
                sec_seq += 1
                cur_sec_id = f"{doc_prefix}_S{sec_seq}"
                cur_sec_role = classify_section_role(first_line)
                sections.append({
                    "section_id": cur_sec_id,
                    "source_file": rel_path,
                    "title": first_line,
                    "level": 1,
                    "role": cur_sec_role,
                    "page_start": pno,
                    "page_end": pno,
                    "line_start": None,
                    "line_end": None,
                })
                rest = "\n".join(blk.splitlines()[1:]).strip()
                if not rest:
                    continue
                cleaned = normalize_ws(rest)

            # Check figure caption
            fm = RE_FIG_CAPTION.match(cleaned)
            if fm:
                fig_seq += 1
                fig_lbl = normalize_ws(fm.group(1))
                q_in_cap = extract_quant_spans(cleaned)
                figures.append({
                    "figure_id": f"{doc_prefix}_F{fig_seq}",
                    "source_file": rel_path,
                    "label": fig_lbl,
                    "caption": cleaned,
                    "page": pno,
                    "line_start": None,
                    "line_end": None,
                    "has_numeric_values_in_caption": bool(q_in_cap),
                    "quant_spans": q_in_cap,
                    "referencing_paragraphs": [],
                })

            para_seq += 1
            garble = detect_garble(cleaned)
            if garble:
                warnings.append(f"{rel_path} p.{pno} {doc_prefix}_P{para_seq}: garbled glyphs detected ({garble[0]['type']})")
            attr, hedge = analyze_attribution_and_hedging(cleaned, cur_sec_role)
            frefs, trefs = extract_refs(cleaned)
            paragraphs.append({
                "paragraph_id": f"{doc_prefix}_P{para_seq}",
                "source_file": rel_path,
                "section_id": cur_sec_id,
                "section_role": cur_sec_role,
                "page": pno,
                "line_start": None,
                "line_end": None,
                "text": cleaned,
                "extraction_method": p_obj["method"],
                "garble_flags": garble,
                "attribution_profile": attr,
                "hedging_cues": hedge,
                "figure_refs": frefs,
                "table_refs": trefs,
                "quant_spans": extract_quant_spans(cleaned),
            })

    stitched_tables = _stitch_cross_page_tables(extracted_tables)
    # Link referencing paragraphs to figures
    for fig in figures:
        num_m = re.search(r"(S?\d+[a-zA-Z]?)", fig["label"])
        fig_num = num_m.group(1).lower() if num_m else ""
        if fig_num:
            for p in paragraphs:
                if any(r.lower().startswith(fig_num) or fig_num.startswith(r.lower()) for r in p["figure_refs"]):
                    fig["referencing_paragraphs"].append(p["paragraph_id"])

    overall_status = "ok"
    if unreadable_pages and len(unreadable_pages) == len(page_texts):
        overall_status = "unreadable_scan"
    elif unreadable_pages:
        overall_status = "partial_ocr_needed"

    return {
        "source_file": rel_path,
        "format": "pdf",
        "is_pdf": True,
        "backend": backend,
        "status": overall_status,
        "page_count": len(page_texts),
        "unreadable_pages": unreadable_pages,
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": stitched_tables,
        "figures": figures,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Non-PDF Parsers (Markdown/Text, LaTeX, JATS XML/HTML, DOCX, CSV/TSV, JSON)
# CRITICAL: is_pdf = False and page = None on ALL non-PDF sources!
# ---------------------------------------------------------------------------

def _parse_markdown_or_text(text: str, rel_path: str, doc_prefix: str, fmt: str) -> Dict[str, Any]:
    lines = text.splitlines()
    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    warnings: List[str] = []

    sec_seq = 0
    para_seq = 0
    tab_seq = 0
    fig_seq = 0
    cur_sec_id = f"{doc_prefix}_S0"
    cur_sec_role = "other"
    sections.append({
        "section_id": cur_sec_id,
        "source_file": rel_path,
        "title": "Document Header",
        "level": 1,
        "role": "other",
        "page_start": None,
        "page_end": None,
        "line_start": 1,
        "line_end": len(lines),
    })

    md_heading = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
    plain_heading = re.compile(
        r"^(?:(?:\d+(?:\.\d+)*\.?)\s+)?(Abstract|Introduction|Background|Related Work|Methods?|Materials and Methods|Experimental(?:\s+Setup)?|Results?|Discussion|Limitations?|Conclusions?|Supplementary(?:\s+Materials)?|References|摘要|引言|方法|结果|讨论|结论|补充材料|参考文献)\s*$",
        re.I | re.UNICODE,
    )
    sep_row = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")

    i = 0
    pending_caption = ""
    pending_caption_line = None

    while i < len(lines):
        ln = lines[i]
        stripped = ln.strip()
        if not stripped:
            i += 1
            continue

        # 1. Headings
        hm = md_heading.match(stripped)
        if hm or (plain_heading.match(stripped) and len(stripped) <= 80):
            sec_seq += 1
            level = len(hm.group(1)) if hm else 1
            title = hm.group(2).strip() if hm else stripped
            cur_sec_id = f"{doc_prefix}_S{sec_seq}"
            cur_sec_role = classify_section_role(title)
            sections.append({
                "section_id": cur_sec_id,
                "source_file": rel_path,
                "title": title,
                "level": level,
                "role": cur_sec_role,
                "page_start": None,
                "page_end": None,
                "line_start": i + 1,
                "line_end": i + 1,
            })
            i += 1
            continue

        # 2. Markdown pipe table
        if "|" in stripped and i + 1 < len(lines) and sep_row.match(lines[i + 1]):
            t_start = i + 1
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            j = i + 2
            rows_struct = []
            raw_lines = [ln, lines[i + 1]]
            r_idx = 0
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                raw_lines.append(lines[j])
                vals = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                r_idx += 1
                cells = []
                for c_i, val in enumerate(vals):
                    hdr = headers[c_i] if c_i < len(headers) else f"col_{c_i}"
                    cells.append({
                        "col_index": c_i,
                        "header": hdr,
                        "text": val,
                        "quant_spans": extract_quant_spans(val),
                    })
                rows_struct.append({"row_index": r_idx, "page": None, "cells": cells})
                j += 1
            tab_seq += 1
            lbl_m = RE_TABLE_CAPTION.match(pending_caption) if pending_caption else None
            lbl = normalize_ws(lbl_m.group(1)) if lbl_m else f"Table {tab_seq}"
            tables.append({
                "table_id": f"{doc_prefix}_T{tab_seq}",
                "source_file": rel_path,
                "label": lbl,
                "caption": pending_caption if (pending_caption_line is not None and t_start - pending_caption_line <= 4) else "",
                "pages": [],
                "line_start": t_start,
                "line_end": j,
                "is_cross_page": False,
                "has_merged_cells": False,
                "headers": headers,
                "rows": rows_struct,
                "raw_text": "\n".join(raw_lines),
            })
            pending_caption = ""
            pending_caption_line = None
            i = j
            continue

        # 3. Paragraph block (accumulate contiguous non-blank, non-heading, non-table lines)
        p_start = i + 1
        buf = [stripped]
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if not nxt:
                break
            if md_heading.match(nxt):
                break
            if "|" in nxt and j + 1 < len(lines) and sep_row.match(lines[j + 1]):
                break
            buf.append(nxt)
            j += 1
        p_text = normalize_ws(" ".join(buf))
        p_end = j

        if RE_TABLE_CAPTION.match(p_text):
            pending_caption = p_text
            pending_caption_line = p_end

        fm = RE_FIG_CAPTION.match(p_text)
        if fm:
            fig_seq += 1
            q_cap = extract_quant_spans(p_text)
            figures.append({
                "figure_id": f"{doc_prefix}_F{fig_seq}",
                "source_file": rel_path,
                "label": normalize_ws(fm.group(1)),
                "caption": p_text,
                "page": None,
                "line_start": p_start,
                "line_end": p_end,
                "has_numeric_values_in_caption": bool(q_cap),
                "quant_spans": q_cap,
                "referencing_paragraphs": [],
            })

        para_seq += 1
        garble = detect_garble(p_text)
        if garble:
            warnings.append(f"{rel_path}:{p_start}-{p_end}: garbled glyphs detected")
        attr, hedge = analyze_attribution_and_hedging(p_text, cur_sec_role)
        frefs, trefs = extract_refs(p_text)
        paragraphs.append({
            "paragraph_id": f"{doc_prefix}_P{para_seq}",
            "source_file": rel_path,
            "section_id": cur_sec_id,
            "section_role": cur_sec_role,
            "page": None,
            "line_start": p_start,
            "line_end": p_end,
            "text": p_text,
            "extraction_method": f"text_{fmt}",
            "garble_flags": garble,
            "attribution_profile": attr,
            "hedging_cues": hedge,
            "figure_refs": frefs,
            "table_refs": trefs,
            "quant_spans": extract_quant_spans(p_text),
        })
        sections[-1]["line_end"] = p_end
        i = j

    for fig in figures:
        num_m = re.search(r"(S?\d+[a-zA-Z]?)", fig["label"])
        fnum = num_m.group(1).lower() if num_m else ""
        if fnum:
            for p in paragraphs:
                if any(r.lower().startswith(fnum) for r in p["figure_refs"]):
                    fig["referencing_paragraphs"].append(p["paragraph_id"])

    return {
        "source_file": rel_path,
        "format": fmt,
        "is_pdf": False,
        "backend": "stdlib_text",
        "status": "ok",
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": tables,
        "figures": figures,
        "warnings": warnings,
    }


def _strip_latex(s: str) -> str:
    s = re.sub(r"(?<!\\)%.*", "", s)
    s = re.sub(r"\\(?:textbf|textit|emph|mathrm|text|texttt)\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\cite[a-z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", r"[cite:\1]", s)
    s = re.sub(r"\\ref\{([^}]*)\}", r"[\1]", s)
    s = s.replace(r"\%", "%").replace(r"\pm", "±").replace(r"\_", "_").replace(r"\times", "×")
    s = re.sub(r"\$([^$]+)\$", r"\1", s)
    return normalize_ws(s)


def _parse_latex(text: str, rel_path: str, doc_prefix: str) -> Dict[str, Any]:
    tables: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    tab_seq = 0
    fig_seq = 0

    def line_of(offset: int) -> int:
        return text.count("\n", 0, offset) + 1

    # Extract tables
    for m in re.finditer(r"\\begin\{table\*?\}(.*?)\\end\{table\*?\}", text, re.S):
        blk = m.group(1)
        l_start, l_end = line_of(m.start()), line_of(m.end())
        cap_m = re.search(r"\\caption\{(.*?)\}", blk, re.S)
        cap = _strip_latex(cap_m.group(1)) if cap_m else ""
        tab_m = re.search(r"\\begin\{tabular\}\{[^}]*\}(.*?)\\end\{tabular\}", blk, re.S)
        if not tab_m:
            continue
        body = re.sub(r"\\(?:toprule|midrule|bottomrule|hline|cline\{[^}]*\})", "", tab_m.group(1))
        raw_rows = [r.strip() for r in body.split(r"\\") if r.strip()]
        has_merged = "\\multicolumn" in body or "\\multirow" in body
        parsed_rows: List[List[str]] = []
        for rr in raw_rows:
            cells_raw = rr.split("&")
            expanded: List[str] = []
            for c in cells_raw:
                mc = re.match(r"\s*\\multicolumn\{(\d+)\}\{[^}]*\}\{(.*)\}\s*$", c, re.S)
                if mc:
                    span = max(1, int(mc.group(1)))
                    val = _strip_latex(mc.group(2))
                    expanded.extend([val] * span)
                else:
                    expanded.append(_strip_latex(c))
            if any(expanded):
                parsed_rows.append(expanded)
        if len(parsed_rows) >= 2:
            tab_seq += 1
            headers = parsed_rows[0]
            rows_struct = [
                {
                    "row_index": r_i,
                    "page": None,
                    "cells": [
                        {
                            "col_index": c_i,
                            "header": headers[c_i] if c_i < len(headers) else f"col_{c_i}",
                            "text": val,
                            "quant_spans": extract_quant_spans(val),
                        }
                        for c_i, val in enumerate(r_vals)
                    ],
                }
                for r_i, r_vals in enumerate(parsed_rows[1:], start=1)
            ]
            tables.append({
                "table_id": f"{doc_prefix}_T{tab_seq}",
                "source_file": rel_path,
                "label": f"Table {tab_seq}",
                "caption": cap,
                "pages": [],
                "line_start": l_start,
                "line_end": l_end,
                "is_cross_page": False,
                "has_merged_cells": has_merged,
                "headers": headers,
                "rows": rows_struct,
                "raw_text": normalize_ws(blk[:1500]),
            })

    # Extract figure captions
    for m in re.finditer(r"\\begin\{figure\*?\}(.*?)\\end\{figure\*?\}", text, re.S):
        blk = m.group(1)
        cap_m = re.search(r"\\caption\{(.*?)\}", blk, re.S)
        cap = _strip_latex(cap_m.group(1)) if cap_m else ""
        if cap:
            fig_seq += 1
            q_cap = extract_quant_spans(cap)
            figures.append({
                "figure_id": f"{doc_prefix}_F{fig_seq}",
                "source_file": rel_path,
                "label": f"Figure {fig_seq}",
                "caption": cap,
                "page": None,
                "line_start": line_of(m.start()),
                "line_end": line_of(m.end()),
                "has_numeric_values_in_caption": bool(q_cap),
                "quant_spans": q_cap,
                "referencing_paragraphs": [],
            })

    # Strip table/figure environments and convert section commands into Markdown headings
    cleaned = re.sub(r"\\begin\{(?:table|figure)\*?\}.*?\\end\{(?:table|figure)\*?\}", "\n", text, flags=re.S)
    cleaned = re.sub(r"\\begin\{abstract\}", "\n# Abstract\n", cleaned)
    cleaned = re.sub(r"\\end\{abstract\}", "\n", cleaned)
    cleaned = re.sub(r"\\section\*?\{([^}]*)\}", r"\n# \1\n", cleaned)
    cleaned = re.sub(r"\\subsection\*?\{([^}]*)\}", r"\n## \1\n", cleaned)
    cleaned = re.sub(r"\\subsubsection\*?\{([^}]*)\}", r"\n### \1\n", cleaned)
    # Remove preamble before \begin{document}
    if r"\begin{document}" in cleaned:
        cleaned = cleaned.split(r"\begin{document}", 1)[1]
    cleaned = cleaned.replace(r"\end{document}", "")
    cleaned_lines = [_strip_latex(ln) if not ln.startswith("#") else ln for ln in cleaned.splitlines()]
    base = _parse_markdown_or_text("\n".join(cleaned_lines), rel_path, doc_prefix, "tex")
    base["tables"] = tables + base["tables"]
    base["figures"] = figures + base["figures"]
    base["backend"] = "stdlib_latex"
    return base


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _itertext_clean(elem: ET.Element) -> str:
    return normalize_ws("".join(elem.itertext()))


def _parse_jats_or_xml(text: str, rel_path: str, doc_prefix: str, fmt: str) -> Dict[str, Any]:
    warnings: List[str] = []
    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        warnings.append(f"XML parse error ({exc}); falling back to stripped text parser")
        plain = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
        out = _parse_markdown_or_text(plain, rel_path, doc_prefix, fmt)
        out["warnings"].extend(warnings)
        return out

    sec_seq = 0
    para_seq = 0
    tab_seq = 0
    fig_seq = 0

    def add_section(title: str, level: int = 1, role_override: Optional[str] = None) -> Tuple[str, str]:
        nonlocal sec_seq
        sec_seq += 1
        sid = f"{doc_prefix}_S{sec_seq}"
        role = role_override or classify_section_role(title)
        sections.append({
            "section_id": sid,
            "source_file": rel_path,
            "title": title or f"Section {sec_seq}",
            "level": level,
            "role": role,
            "page_start": None,
            "page_end": None,
            "line_start": None,
            "line_end": None,
        })
        return sid, role

    def add_para(p_text: str, sid: str, role: str, orig_id: Optional[str] = None) -> None:
        nonlocal para_seq
        p_text = normalize_ws(p_text)
        if not p_text:
            return
        para_seq += 1
        pid = orig_id or f"{doc_prefix}_P{para_seq}"
        garble = detect_garble(p_text)
        attr, hedge = analyze_attribution_and_hedging(p_text, role)
        frefs, trefs = extract_refs(p_text)
        paragraphs.append({
            "paragraph_id": pid,
            "source_file": rel_path,
            "section_id": sid,
            "section_role": role,
            "page": None,
            "line_start": None,
            "line_end": None,
            "text": p_text,
            "extraction_method": f"xml_{fmt}",
            "garble_flags": garble,
            "attribution_profile": attr,
            "hedging_cues": hedge,
            "figure_refs": frefs,
            "table_refs": trefs,
            "quant_spans": extract_quant_spans(p_text),
        })

    def parse_html_table(tbl_el: ET.Element, label: str, caption: str, orig_id: Optional[str]) -> None:
        nonlocal tab_seq
        grid: List[List[str]] = []
        has_merged = False
        rowspan_carry: Dict[int, Tuple[int, str]] = {}
        for tr in tbl_el.iter():
            if _local_tag(tr.tag) != "tr":
                continue
            row_vals: List[str] = []
            col_cursor = 0
            # Fill any pending rowspans before consuming cells
            def flush_carry() -> None:
                nonlocal col_cursor
                while col_cursor in rowspan_carry:
                    rem, val = rowspan_carry[col_cursor]
                    row_vals.append(val)
                    if rem <= 1:
                        del rowspan_carry[col_cursor]
                    else:
                        rowspan_carry[col_cursor] = (rem - 1, val)
                    col_cursor += 1

            for cell in list(tr):
                if _local_tag(cell.tag) not in ("td", "th"):
                    continue
                flush_carry()
                c_txt = _itertext_clean(cell)
                cspan = int(cell.attrib.get("colspan", "1") or "1")
                rspan = int(cell.attrib.get("rowspan", "1") or "1")
                if cspan > 1 or rspan > 1:
                    has_merged = True
                for _ in range(max(1, cspan)):
                    row_vals.append(c_txt)
                    if rspan > 1:
                        rowspan_carry[col_cursor] = (rspan - 1, c_txt)
                    col_cursor += 1
            flush_carry()
            if any(row_vals):
                grid.append(row_vals)

        if len(grid) >= 2:
            tab_seq += 1
            headers = grid[0]
            rows_struct = [
                {
                    "row_index": r_i,
                    "page": None,
                    "cells": [
                        {
                            "col_index": c_i,
                            "header": headers[c_i] if c_i < len(headers) else f"col_{c_i}",
                            "text": val,
                            "quant_spans": extract_quant_spans(val),
                        }
                        for c_i, val in enumerate(r_vals)
                    ],
                }
                for r_i, r_vals in enumerate(grid[1:], start=1)
            ]
            tables.append({
                "table_id": orig_id or f"{doc_prefix}_T{tab_seq}",
                "source_file": rel_path,
                "label": label or f"Table {tab_seq}",
                "caption": caption,
                "pages": [],
                "line_start": None,
                "line_end": None,
                "is_cross_page": False,
                "has_merged_cells": has_merged,
                "headers": headers,
                "rows": rows_struct,
                "raw_text": "\n".join(" | ".join(r) for r in grid),
            })

    # Walk JATS/XML tree cleanly
    default_sid, default_role = add_section("Document", 1, "other")

    def walk(el: ET.Element, sid: str, role: str, level: int) -> None:
        nonlocal fig_seq
        tag = _local_tag(el.tag)
        if tag == "abstract":
            nsid, nrole = add_section("Abstract", 1, "abstract")
            for ch in list(el):
                walk(ch, nsid, nrole, 2)
            return
        if tag == "sec":
            title_el = next((c for c in list(el) if _local_tag(c.tag) == "title"), None)
            title = _itertext_clean(title_el) if title_el is not None else "Section"
            nsid, nrole = add_section(title, level)
            for ch in list(el):
                if ch is title_el:
                    continue
                walk(ch, nsid, nrole, level + 1)
            return
        if tag == "table-wrap":
            lbl_el = next((c for c in list(el) if _local_tag(c.tag) == "label"), None)
            cap_el = next((c for c in list(el) if _local_tag(c.tag) == "caption"), None)
            tbl_el = next((c for c in el.iter() if _local_tag(c.tag) == "table"), None)
            lbl = _itertext_clean(lbl_el) if lbl_el is not None else ""
            cap = _itertext_clean(cap_el) if cap_el is not None else ""
            if tbl_el is not None:
                parse_html_table(tbl_el, lbl, cap, el.attrib.get("id"))
            return
        if tag == "table":
            parse_html_table(el, "", "", el.attrib.get("id"))
            return
        if tag == "fig":
            lbl_el = next((c for c in list(el) if _local_tag(c.tag) == "label"), None)
            cap_el = next((c for c in list(el) if _local_tag(c.tag) == "caption"), None)
            lbl = _itertext_clean(lbl_el) if lbl_el is not None else f"Figure {fig_seq + 1}"
            cap = _itertext_clean(cap_el) if cap_el is not None else _itertext_clean(el)
            fig_seq += 1
            q_cap = extract_quant_spans(cap)
            figures.append({
                "figure_id": el.attrib.get("id") or f"{doc_prefix}_F{fig_seq}",
                "source_file": rel_path,
                "label": lbl,
                "caption": cap,
                "page": None,
                "line_start": None,
                "line_end": None,
                "has_numeric_values_in_caption": bool(q_cap),
                "quant_spans": q_cap,
                "referencing_paragraphs": [],
            })
            return
        if tag == "p":
            add_para(_itertext_clean(el), sid, role, el.attrib.get("id"))
            return
        for ch in list(el):
            walk(ch, sid, role, level)

    walk(root, default_sid, default_role, 1)

    for fig in figures:
        num_m = re.search(r"(S?\d+[a-zA-Z]?)", fig["label"])
        fnum = num_m.group(1).lower() if num_m else ""
        if fnum:
            for p in paragraphs:
                if any(r.lower().startswith(fnum) for r in p["figure_refs"]):
                    fig["referencing_paragraphs"].append(p["paragraph_id"])

    return {
        "source_file": rel_path,
        "format": fmt,
        "is_pdf": False,
        "backend": "stdlib_xml",
        "status": "ok",
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": tables,
        "figures": figures,
        "warnings": warnings,
    }


def _parse_docx(path: Path, rel_path: str, doc_prefix: str) -> Dict[str, Any]:
    """Pure stdlib DOCX parser via word/document.xml (supports merged cells)."""
    warnings: List[str] = []
    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []

    try:
        with zipfile.ZipFile(str(path), "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
    except Exception as exc:
        return {
            "source_file": rel_path,
            "format": "docx",
            "is_pdf": False,
            "backend": "stdlib_docx",
            "status": "extraction_failed",
            "page_count": None,
            "unreadable_pages": [],
            "sections": [],
            "paragraphs": [],
            "tables": [],
            "figures": [],
            "warnings": [f"Failed to read DOCX {rel_path}: {exc}"],
        }

    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    body = root.find(f"{ns_w}body")
    if body is None:
        body = root

    sec_seq = 0
    para_seq = 0
    tab_seq = 0
    fig_seq = 0
    cur_sec_id = f"{doc_prefix}_S0"
    cur_sec_role = "other"
    sections.append({
        "section_id": cur_sec_id,
        "source_file": rel_path,
        "title": "Document Header",
        "level": 1,
        "role": "other",
        "page_start": None,
        "page_end": None,
        "line_start": None,
        "line_end": None,
    })

    pending_caption = ""
    for child in list(body):
        tag = _local_tag(child.tag)
        if tag == "p":
            p_text = normalize_ws("".join(t.text or "" for t in child.iter(f"{ns_w}t")))
            if not p_text:
                continue
            pstyle_el = child.find(f"{ns_w}pPr/{ns_w}pStyle")
            style_val = pstyle_el.attrib.get(f"{ns_w}val", "") if pstyle_el is not None else ""
            if style_val.lower().startswith("heading"):
                sec_seq += 1
                cur_sec_id = f"{doc_prefix}_S{sec_seq}"
                cur_sec_role = classify_section_role(p_text)
                sections.append({
                    "section_id": cur_sec_id,
                    "source_file": rel_path,
                    "title": p_text,
                    "level": 1,
                    "role": cur_sec_role,
                    "page_start": None,
                    "page_end": None,
                    "line_start": None,
                    "line_end": None,
                })
                continue
            if RE_TABLE_CAPTION.match(p_text):
                pending_caption = p_text
            fm = RE_FIG_CAPTION.match(p_text)
            if fm:
                fig_seq += 1
                q_cap = extract_quant_spans(p_text)
                figures.append({
                    "figure_id": f"{doc_prefix}_F{fig_seq}",
                    "source_file": rel_path,
                    "label": normalize_ws(fm.group(1)),
                    "caption": p_text,
                    "page": None,
                    "line_start": None,
                    "line_end": None,
                    "has_numeric_values_in_caption": bool(q_cap),
                    "quant_spans": q_cap,
                    "referencing_paragraphs": [],
                })
            para_seq += 1
            garble = detect_garble(p_text)
            attr, hedge = analyze_attribution_and_hedging(p_text, cur_sec_role)
            frefs, trefs = extract_refs(p_text)
            paragraphs.append({
                "paragraph_id": f"{doc_prefix}_P{para_seq}",
                "source_file": rel_path,
                "section_id": cur_sec_id,
                "section_role": cur_sec_role,
                "page": None,
                "line_start": None,
                "line_end": None,
                "text": p_text,
                "extraction_method": "stdlib_docx",
                "garble_flags": garble,
                "attribution_profile": attr,
                "hedging_cues": hedge,
                "figure_refs": frefs,
                "table_refs": trefs,
                "quant_spans": extract_quant_spans(p_text),
            })
        elif tag == "tbl":
            grid: List[List[str]] = []
            has_merged = False
            for tr in child.findall(f"{ns_w}tr"):
                row_vals: List[str] = []
                for tc in tr.findall(f"{ns_w}tc"):
                    c_txt = normalize_ws("".join(t.text or "" for t in tc.iter(f"{ns_w}t")))
                    gspan_el = tc.find(f"{ns_w}tcPr/{ns_w}gridSpan")
                    span = int(gspan_el.attrib.get(f"{ns_w}val", "1")) if gspan_el is not None else 1
                    if span > 1 or tc.find(f"{ns_w}tcPr/{ns_w}vMerge") is not None:
                        has_merged = True
                    row_vals.extend([c_txt] * max(1, span))
                if any(row_vals):
                    grid.append(row_vals)
            if len(grid) >= 2:
                tab_seq += 1
                headers = grid[0]
                rows_struct = [
                    {
                        "row_index": r_i,
                        "page": None,
                        "cells": [
                            {
                                "col_index": c_i,
                                "header": headers[c_i] if c_i < len(headers) else f"col_{c_i}",
                                "text": val,
                                "quant_spans": extract_quant_spans(val),
                            }
                            for c_i, val in enumerate(r_vals)
                        ],
                    }
                    for r_i, r_vals in enumerate(grid[1:], start=1)
                ]
                tables.append({
                    "table_id": f"{doc_prefix}_T{tab_seq}",
                    "source_file": rel_path,
                    "label": f"Table {tab_seq}",
                    "caption": pending_caption,
                    "pages": [],
                    "line_start": None,
                    "line_end": None,
                    "is_cross_page": False,
                    "has_merged_cells": has_merged,
                    "headers": headers,
                    "rows": rows_struct,
                    "raw_text": "\n".join(" | ".join(r) for r in grid),
                })
                pending_caption = ""

    return {
        "source_file": rel_path,
        "format": "docx",
        "is_pdf": False,
        "backend": "stdlib_docx",
        "status": "ok",
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": tables,
        "figures": figures,
        "warnings": warnings,
    }


def _parse_csv_or_tsv(text: str, rel_path: str, doc_prefix: str, delimiter: str) -> Dict[str, Any]:
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    rows = [r for r in rows if any(c.strip() for c in r)]
    tables: List[Dict[str, Any]] = []
    if len(rows) >= 2:
        headers = [normalize_ws(h) for h in rows[0]]
        rows_struct = []
        for r_i, r_vals in enumerate(rows[1:], start=1):
            cells = []
            for c_i, val in enumerate(r_vals):
                v = normalize_ws(val)
                hdr = headers[c_i] if c_i < len(headers) else f"col_{c_i}"
                cells.append({
                    "col_index": c_i,
                    "header": hdr,
                    "text": v,
                    "quant_spans": extract_quant_spans(v),
                })
            rows_struct.append({"row_index": r_i, "page": None, "cells": cells})
        tables.append({
            "table_id": f"{doc_prefix}_T1",
            "source_file": rel_path,
            "label": Path(rel_path).stem,
            "caption": f"Tabular data source: {rel_path}",
            "pages": [],
            "line_start": 1,
            "line_end": len(rows),
            "is_cross_page": False,
            "has_merged_cells": False,
            "headers": headers,
            "rows": rows_struct,
            "raw_text": "\n".join(" | ".join(r) for r in rows[:200]),
        })
    return {
        "source_file": rel_path,
        "format": "tsv" if delimiter == "\t" else "csv",
        "is_pdf": False,
        "backend": "stdlib_csv",
        "status": "ok",
        "page_count": None,
        "unreadable_pages": [],
        "sections": [],
        "paragraphs": [],
        "tables": tables,
        "figures": [],
        "warnings": [],
    }


def _parse_json_source(text: str, rel_path: str, doc_prefix: str, is_jsonl: bool) -> Dict[str, Any]:
    warnings: List[str] = []
    paragraphs: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = [{
        "section_id": f"{doc_prefix}_S1",
        "source_file": rel_path,
        "title": Path(rel_path).stem,
        "level": 1,
        "role": "other",
        "page_start": None,
        "page_end": None,
        "line_start": None,
        "line_end": None,
    }]
    try:
        items = [json.loads(ln) for ln in text.splitlines() if ln.strip()] if is_jsonl else [json.loads(text)]
    except Exception as exc:
        warnings.append(f"JSON parse failed for {rel_path}: {exc}")
        return _parse_markdown_or_text(text, rel_path, doc_prefix, "json")

    p_seq = 0

    def flatten(obj: Any, path_key: str) -> None:
        nonlocal p_seq
        if isinstance(obj, dict):
            # Support pre-structured paragraph objects (e.g. {"paragraph_id": ..., "text": ...})
            if isinstance(obj.get("text"), str) and obj["text"].strip():
                p_seq += 1
                pid = str(obj.get("paragraph_id") or obj.get("id") or f"{doc_prefix}_P{p_seq}")
                sec_title = str(obj.get("section") or obj.get("section_title") or path_key)
                role = classify_section_role(sec_title)
                p_text = normalize_ws(obj["text"])
                attr, hedge = analyze_attribution_and_hedging(p_text, role)
                frefs, trefs = extract_refs(p_text)
                paragraphs.append({
                    "paragraph_id": pid,
                    "source_file": rel_path,
                    "section_id": str(obj.get("section_id") or f"{doc_prefix}_S1"),
                    "section_role": role,
                    "page": None,
                    "line_start": None,
                    "line_end": None,
                    "text": p_text,
                    "extraction_method": "stdlib_json",
                    "garble_flags": detect_garble(p_text),
                    "attribution_profile": attr,
                    "hedging_cues": hedge,
                    "figure_refs": frefs,
                    "table_refs": trefs,
                    "quant_spans": extract_quant_spans(p_text),
                })
                return
            for k, v in obj.items():
                flatten(v, f"{path_key}.{k}" if path_key else str(k))
        elif isinstance(obj, list):
            for idx, v in enumerate(obj):
                flatten(v, f"{path_key}[{idx}]")
        elif isinstance(obj, str) and len(obj.strip()) >= 15:
            p_seq += 1
            p_text = normalize_ws(obj)
            role = classify_section_role(path_key)
            attr, hedge = analyze_attribution_and_hedging(p_text, role)
            frefs, trefs = extract_refs(p_text)
            paragraphs.append({
                "paragraph_id": f"{doc_prefix}_P{p_seq}",
                "source_file": rel_path,
                "section_id": f"{doc_prefix}_S1",
                "section_role": role,
                "page": None,
                "line_start": None,
                "line_end": None,
                "text": p_text,
                "extraction_method": "stdlib_json",
                "garble_flags": detect_garble(p_text),
                "attribution_profile": attr,
                "hedging_cues": hedge,
                "figure_refs": frefs,
                "table_refs": trefs,
                "quant_spans": extract_quant_spans(p_text),
            })

    for idx, it in enumerate(items):
        flatten(it, f"item[{idx}]" if len(items) > 1 else "")

    return {
        "source_file": rel_path,
        "format": "jsonl" if is_jsonl else "json",
        "is_pdf": False,
        "backend": "stdlib_json",
        "status": "ok",
        "page_count": None,
        "unreadable_pages": [],
        "sections": sections,
        "paragraphs": paragraphs,
        "tables": [],
        "figures": [],
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Cross-analysis: Figure-Only Candidates, Text-vs-Table Conflict Hints,
# Target-Field Candidate Matching
# ---------------------------------------------------------------------------

def detect_figure_only_candidates(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    for doc in docs:
        fig_by_num: Dict[str, Dict[str, Any]] = {}
        for f in doc["figures"]:
            m = re.search(r"(S?\d+[a-zA-Z]?)", f["label"])
            if m:
                fig_by_num[m.group(1).lower()] = f
        for p in doc["paragraphs"]:
            if not p["figure_refs"]:
                continue
            # If paragraph cites a figure, talks about trend/data, but has NO numeric values
            if not p["quant_spans"]:
                for fref in p["figure_refs"]:
                    base_num = re.sub(r"[a-zA-Z]$", "", fref.lower())
                    fig_obj = fig_by_num.get(fref.lower()) or fig_by_num.get(base_num)
                    cap_has_nums = bool(fig_obj and fig_obj.get("has_numeric_values_in_caption"))
                    if not cap_has_nums:
                        candidates.append({
                            "source_file": doc["source_file"],
                            "figure_ref": f"Fig. {fref}",
                            "figure_id": fig_obj["figure_id"] if fig_obj else None,
                            "paragraph_id": p["paragraph_id"],
                            "page": p["page"],
                            "paragraph_excerpt": p["text"][:260],
                            "tag": "[FIGURE_ONLY_UNREADABLE]",
                            "reason": "Paragraph references figure without numeric values in text or figure caption; do NOT visually estimate unprinted numbers.",
                        })
    return candidates


def detect_cross_source_conflict_hints(docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flag potential numeric mismatches between Abstract/Body text and Tables on the same metric."""
    hints: List[Dict[str, Any]] = []
    # Collect metric -> list of (val, unit, locator) from text vs tables
    text_metrics: Dict[str, List[Dict[str, Any]]] = {}
    table_metrics: Dict[str, List[Dict[str, Any]]] = {}

    for doc in docs:
        for p in doc["paragraphs"]:
            if p["section_role"] in ("references", "introduction"):
                continue
            if p["attribution_profile"]["likely_source"] == "cited_prior_work":
                continue
            for sp in p["quant_spans"]:
                if sp["kind"] == "metric_value" and sp.get("metric"):
                    mk = sp["metric"].lower()
                    text_metrics.setdefault(mk, []).append({
                        "value": sp["value"],
                        "unit": sp.get("unit"),
                        "raw": sp["raw"],
                        "source_file": doc["source_file"],
                        "paragraph_id": p["paragraph_id"],
                        "section_role": p["section_role"],
                        "page": p["page"],
                    })
        for t in doc["tables"]:
            for r in t["rows"]:
                for c in r["cells"]:
                    hdr = (c.get("header") or "").lower()
                    for mk_pat in ("accuracy", "f1", "auroc", "auc", "rmse", "mae", "bleu", "rouge", "map", "pce", "perplexity", "sensitivity", "specificity"):
                        if mk_pat in hdr:
                            nums = re.findall(NUM_RE, c["text"])
                            if nums:
                                table_metrics.setdefault(mk_pat, []).append({
                                    "value": nums[0],
                                    "raw": c["text"],
                                    "header": c["header"],
                                    "row_label": r["cells"][0]["text"] if r["cells"] else "",
                                    "source_file": doc["source_file"],
                                    "table_id": t["table_id"],
                                    "row_index": r["row_index"],
                                    "col_index": c["col_index"],
                                    "page": r["page"],
                                })

    for mk, t_entries in text_metrics.items():
        tab_entries = table_metrics.get(mk, [])
        if not tab_entries:
            continue
        tab_vals = {e["value"].replace(",", "") for e in tab_entries}
        for te in t_entries:
            tv = te["value"].replace(",", "")
            if tv not in tab_vals:
                try:
                    fv = float(tv)
                    close = []
                    for tbe in tab_entries:
                        try:
                            ft = float(tbe["value"].replace(",", ""))
                            diff = abs(fv - ft)
                            if 0 < diff <= max(0.05 * max(abs(fv), abs(ft), 1.0), 1.0):
                                close.append((diff, tbe))
                        except ValueError:
                            continue
                    if close:
                        close.sort(key=lambda x: x[0])
                        nearest = close[0][1]
                        hints.append({
                            "metric": mk,
                            "text_occurrence": te,
                            "table_occurrence": nearest,
                            "delta": round(close[0][0], 6),
                            "tag": "[CONFLICT_IN_SOURCE]",
                            "note": "Text and table report close but non-identical values for the same metric; inspect whether this is rounding or a source conflict.",
                        })
                except ValueError:
                    continue
    return hints[:30]


def match_target_field_candidates(
    target_fields: List[Dict[str, Any]],
    docs: List[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Rank top candidate paragraphs and table rows for each target field_id."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    if not target_fields:
        return out

    for tf in target_fields:
        fid = tf["field_id"]
        kws = set(tf["keywords"])
        unit_hint = (str(tf.get("expected_unit") or "")).lower().strip()
        scored: List[Tuple[float, Dict[str, Any]]] = []

        for doc in docs:
            for p in doc["paragraphs"]:
                if p["section_role"] == "references":
                    continue
                low = p["text"].lower()
                hits = [k for k in kws if k in low]
                if not hits:
                    continue
                score = float(len(hits))
                if unit_hint and unit_hint in low:
                    score += 1.5
                if p["quant_spans"]:
                    score += 1.0
                if p["section_role"] in ("results", "abstract", "methods"):
                    score += 0.5
                if p["attribution_profile"]["likely_source"] == "cited_prior_work":
                    score -= 0.4
                scored.append((
                    score,
                    {
                        "kind": "paragraph",
                        "score": round(score, 2),
                        "matched_keywords": hits[:8],
                        "source_file": doc["source_file"],
                        "page": p["page"],
                        "section_id": p["section_id"],
                        "section_role": p["section_role"],
                        "paragraph_id": p["paragraph_id"],
                        "likely_attribution": p["attribution_profile"]["likely_source"],
                        "quant_spans_count": len(p["quant_spans"]),
                        "excerpt": p["text"][:320],
                    },
                ))
            for t in doc["tables"]:
                cap_low = (t.get("caption", "") + " " + " ".join(t.get("headers") or [])).lower()
                cap_hits = [k for k in kws if k in cap_low]
                for r in t["rows"]:
                    row_blob = " ".join(c["text"] for c in r["cells"]).lower()
                    row_hits = [k for k in kws if k in row_blob]
                    all_hits = sorted(set(cap_hits + row_hits))
                    if not all_hits:
                        continue
                    score = float(len(all_hits)) + (1.2 if row_hits else 0.3)
                    if unit_hint and (unit_hint in cap_low or unit_hint in row_blob):
                        score += 1.5
                    scored.append((
                        score,
                        {
                            "kind": "table_row",
                            "score": round(score, 2),
                            "matched_keywords": all_hits[:8],
                            "source_file": doc["source_file"],
                            "page": r["page"],
                            "table_id": t["table_id"],
                            "table_label": t["label"],
                            "row_index": r["row_index"],
                            "cells": [{"col_index": c["col_index"], "header": c["header"], "text": c["text"]} for c in r["cells"]],
                        },
                    ))

        scored.sort(key=lambda x: x[0], reverse=True)
        out[fid] = [item for _, item in scored[:6]]
    return out


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def discover_source_files(input_dir: Path, exclude_paths: set) -> List[Path]:
    found: List[Path] = []
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            fp = Path(root) / fn
            if fp.resolve() in exclude_paths:
                continue
            if fn.lower() in META_FILENAMES and fp.parent.resolve() == input_dir.resolve():
                continue
            if fn.startswith("."):
                continue
            found.append(fp)
    return found


def index_single_file(
    fp: Path,
    input_dir: Path,
    doc_idx: int,
    ocr_pages_limit: int,
    max_chars: int,
) -> Dict[str, Any]:
    rel_path = fp.relative_to(input_dir).as_posix()
    ext = fp.suffix.lower()
    doc_prefix = f"D{doc_idx}"
    size_bytes = fp.stat().st_size
    file_hash = sha256_file(fp)

    try:
        if ext == ".pdf":
            parsed = parse_pdf_document(fp, rel_path, doc_prefix, ocr_pages_limit)
        elif ext == ".docx":
            parsed = _parse_docx(fp, rel_path, doc_prefix)
        elif ext in (".tex",):
            raw_text = fp.read_text(encoding="utf-8", errors="replace")[:max_chars]
            parsed = _parse_latex(raw_text, rel_path, doc_prefix)
        elif ext in (".xml", ".nxml", ".jats", ".html", ".htm"):
            raw_text = fp.read_text(encoding="utf-8", errors="replace")[:max_chars]
            parsed = _parse_jats_or_xml(raw_text, rel_path, doc_prefix, ext.lstrip("."))
        elif ext in (".csv", ".tsv"):
            raw_text = fp.read_text(encoding="utf-8", errors="replace")[:max_chars]
            parsed = _parse_csv_or_tsv(raw_text, rel_path, doc_prefix, "\t" if ext == ".tsv" else ",")
        elif ext in (".json", ".jsonl"):
            raw_text = fp.read_text(encoding="utf-8", errors="replace")[:max_chars]
            parsed = _parse_json_source(raw_text, rel_path, doc_prefix, ext == ".jsonl")
        elif ext in (".md", ".markdown", ".txt", ".rst"):
            raw_text = fp.read_text(encoding="utf-8", errors="replace")[:max_chars]
            parsed = _parse_markdown_or_text(raw_text, rel_path, doc_prefix, ext.lstrip("."))
        else:
            parsed = {
                "source_file": rel_path,
                "format": ext.lstrip(".") or "unknown",
                "is_pdf": False,
                "backend": "unsupported",
                "status": "unsupported_format",
                "page_count": None,
                "unreadable_pages": [],
                "sections": [],
                "paragraphs": [],
                "tables": [],
                "figures": [],
                "warnings": [f"Unsupported file format '{ext}' for {rel_path}; left unparsed honestly."],
            }
    except PermissionError as exc:
        parsed = {
            "source_file": rel_path,
            "format": ext.lstrip(".") or "unknown",
            "is_pdf": ext == ".pdf",
            "backend": "none",
            "status": "permission_denied",
            "page_count": None,
            "unreadable_pages": [],
            "sections": [],
            "paragraphs": [],
            "tables": [],
            "figures": [],
            "warnings": [f"Permission denied reading {rel_path}: {exc}"],
        }
    except Exception as exc:
        parsed = {
            "source_file": rel_path,
            "format": ext.lstrip(".") or "unknown",
            "is_pdf": ext == ".pdf",
            "backend": "none",
            "status": "extraction_failed",
            "page_count": None,
            "unreadable_pages": [],
            "sections": [],
            "paragraphs": [],
            "tables": [],
            "figures": [],
            "warnings": [f"Unexpected error parsing {rel_path}: {exc}"],
        }

    parsed["doc_id"] = doc_prefix
    parsed["size_bytes"] = size_bytes
    parsed["sha256"] = file_hash
    return parsed


def main() -> None:
    ap = argparse.ArgumentParser(description="Deterministic multi-format scientific paper indexer.")
    ap.add_argument("--input-dir", required=True, help="Input directory containing case.json, task.md, target-fields.json, and source files.")
    ap.add_argument("--out-index", required=True, help="Output path for source_index.json.")
    ap.add_argument("--out-brief", required=True, help="Output path for case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Override path to case.json.")
    ap.add_argument("--task-md", default=None, help="Override path to task.md.")
    ap.add_argument("--target-fields", default=None, help="Override path to target-fields.json.")
    ap.add_argument("--ocr-pages", type=int, default=15, help="Max scanned PDF pages to OCR via pdftoppm+tesseract (0 disables).")
    ap.add_argument("--max-chars-per-file", type=int, default=2000000, help="Max text characters per non-PDF source file.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        print(f"ERROR: input directory not found: {input_dir}", file=sys.stderr)
        sys.exit(2)

    runtime_warnings: List[str] = []

    case_path = Path(args.case_json) if args.case_json else input_dir / "case.json"
    task_path = Path(args.task_md) if args.task_md else input_dir / "task.md"
    tf_path: Optional[Path] = Path(args.target_fields) if args.target_fields else None
    if tf_path is None:
        for cand in ("target-fields.json", "target_fields.json"):
            if (input_dir / cand).is_file():
                tf_path = input_dir / cand
                break

    case_meta: Dict[str, Any] = {}
    if case_path.is_file():
        try:
            case_meta = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception as exc:
            runtime_warnings.append(f"Failed to parse {case_path}: {exc}")
    else:
        runtime_warnings.append(f"case.json not found at {case_path}")

    task_text = ""
    if task_path.is_file():
        task_text = task_path.read_text(encoding="utf-8", errors="replace")
    else:
        runtime_warnings.append(f"task.md not found at {task_path}")

    target_fields, tf_err = load_target_fields(tf_path)
    if tf_err:
        runtime_warnings.append(tf_err)

    exclude = set()
    for p in (case_path, task_path, tf_path):
        if p is not None and p.exists():
            exclude.add(p.resolve())

    source_paths = discover_source_files(input_dir, exclude)
    if not source_paths:
        runtime_warnings.append("No scientific source files discovered under input directory.")

    documents: List[Dict[str, Any]] = []
    for idx, fp in enumerate(source_paths, start=1):
        doc_obj = index_single_file(fp, input_dir, idx, args.ocr_pages, args.max_chars_per_file)
        documents.append(doc_obj)
        runtime_warnings.extend(doc_obj.get("warnings", []))

    fig_only = detect_figure_only_candidates(documents)
    conflict_hints = detect_cross_source_conflict_hints(documents)
    tf_candidates = match_target_field_candidates(target_fields, documents)

    citation_risk_paragraphs = []
    garbled_paragraphs = []
    for doc in documents:
        for p in doc["paragraphs"]:
            if p["garble_flags"]:
                garbled_paragraphs.append({
                    "source_file": doc["source_file"],
                    "paragraph_id": p["paragraph_id"],
                    "page": p["page"],
                    "garble_flags": p["garble_flags"],
                })
            if p["quant_spans"] and p["attribution_profile"]["likely_source"] in ("cited_prior_work", "mixed_comparison"):
                citation_risk_paragraphs.append({
                    "source_file": doc["source_file"],
                    "paragraph_id": p["paragraph_id"],
                    "page": p["page"],
                    "section_role": p["section_role"],
                    "likely_source": p["attribution_profile"]["likely_source"],
                    "prior_work_cues": p["attribution_profile"]["prior_work_cues"],
                    "excerpt": p["text"][:220],
                })

    generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    source_index = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "input_dir": str(input_dir),
        "case_id": case_meta.get("case_id"),
        "output_contract": case_meta.get("output_contract"),
        "target_fields_path": str(tf_path) if tf_path and tf_path.is_file() else None,
        "target_fields": target_fields,
        "documents": documents,
        "figure_only_candidates": fig_only,
        "cross_source_conflict_hints": conflict_hints,
        "runtime_warnings": runtime_warnings,
    }

    doc_stats = {
        "document_count": len(documents),
        "pdf_count": sum(1 for d in documents if d["is_pdf"]),
        "section_count": sum(len(d["sections"]) for d in documents),
        "paragraph_count": sum(len(d["paragraphs"]) for d in documents),
        "table_count": sum(len(d["tables"]) for d in documents),
        "cross_page_table_count": sum(1 for d in documents for t in d["tables"] if t.get("is_cross_page")),
        "figure_count": sum(len(d["figures"]) for d in documents),
        "quant_span_count": sum(len(p["quant_spans"]) for d in documents for p in d["paragraphs"])
        + sum(len(c["quant_spans"]) for d in documents for t in d["tables"] for r in t["rows"] for c in r["cells"]),
        "garbled_paragraph_count": len(garbled_paragraphs),
        "unreadable_pdf_pages": sum(len(d.get("unreadable_pages") or []) for d in documents),
        "target_field_count": len(target_fields),
    }

    case_brief = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "case_id": case_meta.get("case_id"),
        "output_contract": case_meta.get("output_contract"),
        "task_excerpt": task_text[:2000],
        "input_inventory": [
            {
                "doc_id": d["doc_id"],
                "source_file": d["source_file"],
                "format": d["format"],
                "is_pdf": d["is_pdf"],
                "backend": d["backend"],
                "status": d["status"],
                "size_bytes": d["size_bytes"],
                "page_count": d["page_count"],
                "unreadable_pages": d["unreadable_pages"],
                "sections": len(d["sections"]),
                "paragraphs": len(d["paragraphs"]),
                "tables": len(d["tables"]),
                "figures": len(d["figures"]),
            }
            for d in documents
        ],
        "document_stats": doc_stats,
        "target_fields": [
            {
                "field_id": tf["field_id"],
                "label": tf["label"],
                "description": tf["description"],
                "expected_unit": tf["expected_unit"],
                "expected_statistic": tf["expected_statistic"],
                "condition_hint": tf["condition_hint"],
                "comparator_hint": tf["comparator_hint"],
                "candidate_count": len(tf_candidates.get(tf["field_id"], [])),
            }
            for tf in target_fields
        ],
        "target_field_candidates": tf_candidates,
        "cross_source_conflict_hints": conflict_hints,
        "figure_only_candidates": fig_only,
        "citation_risk_paragraphs": citation_risk_paragraphs[:25],
        "garbled_paragraphs": garbled_paragraphs[:25],
        "runtime_warnings": runtime_warnings,
    }

    out_index = Path(args.out_index)
    out_brief = Path(args.out_brief)
    out_index.parent.mkdir(parents=True, exist_ok=True)
    out_brief.parent.mkdir(parents=True, exist_ok=True)
    out_index.write_text(json.dumps(source_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    out_brief.write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(
        f"[claim_data_index] OK | docs={doc_stats['document_count']} "
        f"paras={doc_stats['paragraph_count']} tables={doc_stats['table_count']} "
        f"(cross_page={doc_stats['cross_page_table_count']}) figs={doc_stats['figure_count']} "
        f"target_fields={doc_stats['target_field_count']} warnings={len(runtime_warnings)}"
    )


if __name__ == "__main__":
    main()
