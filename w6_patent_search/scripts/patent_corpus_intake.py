#!/usr/bin/env python3
"""
patent_corpus_intake.py — Deterministic Patent & Technical-Literature Corpus Intake,
PDF/Facsimile/OCR-Aware Parser, Number/Kind-Code Normalizer, and Observed Family Grouper.

Part of the w6_patent_search Harbor Agent Skill (Python 3.8+ stdlib baseline; optional
pymupdf / pdfplumber / pypdf / pdftotext / pdftoppm + tesseract graceful fallbacks).
"""

import argparse
import csv
import datetime
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Constants: Patent number patterns, kind-code semantics, IPC/CPC, dates
# ---------------------------------------------------------------------------

KIND_CODE_MAP: Dict[str, Dict[str, Tuple[str, str]]] = {
    "US": {
        "A1": ("APPLICATION_PUBLICATION", "US published patent application"),
        "A2": ("APPLICATION_PUBLICATION", "US republished patent application"),
        "A9": ("APPLICATION_PUBLICATION", "US corrected published application"),
        "A": ("GRANT_LEGACY", "US granted patent (pre-2001 A kind code)"),
        "B1": ("GRANT", "US granted patent (without prior published application)"),
        "B2": ("GRANT", "US granted patent (with prior published application)"),
        "E": ("REISSUE_GRANT", "US reissue patent"),
        "E1": ("REISSUE_GRANT", "US reissue patent"),
        "S": ("DESIGN_GRANT", "US design patent"),
        "S1": ("DESIGN_GRANT", "US design patent"),
        "P1": ("PLANT_APPLICATION", "US plant patent application"),
        "P2": ("PLANT_GRANT", "US plant patent grant"),
        "P3": ("PLANT_GRANT", "US plant patent grant"),
        "H": ("STATUTORY_INVENTION_REG", "US statutory invention registration"),
    },
    "CN": {
        "A": ("APPLICATION_PUBLICATION", "CN invention patent application publication"),
        "B": ("GRANT", "CN granted invention patent"),
        "C": ("GRANT_LEGACY", "CN granted invention patent (legacy C kind)"),
        "U": ("UTILITY_MODEL_GRANT", "CN utility model patent grant"),
        "Y": ("UTILITY_MODEL_LEGACY", "CN utility model patent (legacy Y kind)"),
        "S": ("DESIGN_GRANT", "CN design patent grant"),
    },
    "EP": {
        "A1": ("APPLICATION_PUBLICATION", "EP application published with search report"),
        "A2": ("APPLICATION_PUBLICATION", "EP application published without search report"),
        "A3": ("SEARCH_REPORT_PUB", "EP separate search report publication"),
        "A4": ("SEARCH_REPORT_PUB", "EP supplementary European search report"),
        "B1": ("GRANT", "EP granted European patent"),
        "B2": ("GRANT_AMENDED", "EP granted patent amended after opposition"),
        "B3": ("GRANT_LIMITED", "EP granted patent after limitation"),
    },
    "WO": {
        "A1": ("PCT_PUBLICATION", "PCT international application with ISR"),
        "A2": ("PCT_PUBLICATION", "PCT international application without ISR"),
        "A3": ("PCT_ISR_PUBLICATION", "Later publication of ISR with revised front page"),
        "A4": ("PCT_AMENDED_CLAIMS", "Later publication of amended claims under Art. 19"),
        "A8": ("PCT_CORRECTION", "Corrected front page of PCT publication"),
        "A9": ("PCT_CORRECTION", "Corrected complete PCT publication"),
    },
    "JP": {
        "A": ("APPLICATION_PUBLICATION", "JP unexamined patent application publication"),
        "A1": ("APPLICATION_PUBLICATION", "JP PCT national-phase publication"),
        "B1": ("GRANT", "JP granted patent (prior to unexamined publication)"),
        "B2": ("GRANT", "JP granted patent"),
        "U": ("UTILITY_MODEL_GRANT", "JP registered utility model"),
    },
    "KR": {
        "A": ("APPLICATION_PUBLICATION", "KR published patent application"),
        "B1": ("GRANT", "KR granted patent"),
        "U": ("UTILITY_MODEL_APP", "KR utility model publication"),
        "Y1": ("UTILITY_MODEL_GRANT", "KR registered utility model"),
    },
    "DE": {
        "A1": ("APPLICATION_PUBLICATION", "DE published patent application"),
        "B3": ("GRANT", "DE granted patent (without prior A1)"),
        "B4": ("GRANT", "DE granted patent (after A1)"),
        "C1": ("GRANT", "DE granted patent (legacy)"),
        "C2": ("GRANT", "DE granted patent (legacy)"),
        "U1": ("UTILITY_MODEL_GRANT", "DE utility model"),
    },
}

DEFAULT_KIND_STAGE = {
    "A": "APPLICATION_PUBLICATION",
    "A1": "APPLICATION_PUBLICATION",
    "A2": "APPLICATION_PUBLICATION",
    "A3": "SEARCH_REPORT_PUB",
    "B": "GRANT",
    "B1": "GRANT",
    "B2": "GRANT",
    "B3": "GRANT",
    "B4": "GRANT",
    "C": "GRANT",
    "U": "UTILITY_MODEL_GRANT",
    "U1": "UTILITY_MODEL_GRANT",
    "S": "DESIGN_GRANT",
    "S1": "DESIGN_GRANT",
    "E": "REISSUE_GRANT",
}

COUNTRY_CODES = (
    "US", "CN", "EP", "WO", "JP", "KR", "DE", "GB", "FR", "CA", "AU", "TW", "CH", "NL", "SE", "IN", "BR", "RU"
)

PATENT_NUMBER_RE = re.compile(
    r"\b("
    r"(?:WO)[\s/\-]*(?:19|20)\d{2}[\s/\-]*\d{5,7}(?:[\s\-]*[A-Z]\d?)?"
    r"|(?:US)[\s\-]*(?:(?:19|20)\d{2}[\s/\-]*\d{6,7}|(?:RE|PP|D|H|T)?\d{1,3}(?:[,\s]\d{3}){1,2}|\d{6,11})(?:[\s\-]*(?:A\d|B\d|E\d?|S\d?|P\d|H\d?|A))?"
    r"|(?:CN|EP|JP|KR|DE|GB|FR|CA|AU|TW|CH|IN|BR|RU)[\s\-]*\d{5,13}(?:[\s\-]*[A-Z]\d?)?"
    r")\b",
    re.IGNORECASE,
)

IPC_CPC_RE = re.compile(
    r"\b([A-HY]\d{2}[A-Z])\s*(\d{1,4})\s*/\s*(\d{2,6})\b"
)

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
ARXIV_RE = re.compile(r"\barXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

DEPENDENT_CLAIM_PATTERNS = [
    re.compile(r"\b(?:of|according to|as claimed in|as recited in|as defined in|as set forth in|in accordance with)\s+(?:any\s+(?:one\s+)?of\s+)?claims?\s+(\d+(?:\s*(?:to|-|,|or|and)\s*\d+)*)", re.IGNORECASE),
    re.compile(r"\b(?:the\s+[a-z\s]{1,35})\s+of\s+claim\s+(\d+)", re.IGNORECASE),
    re.compile(r"(?:根据权利要求|如权利要求|按权利要求)\s*(\d+(?:\s*(?:至|-|到|、|,|或|和)\s*\d+)*)"),
]

RESTRICTED_LICENSE_HINTS = [
    "confidential", "proprietary", "trade secret", "do not redistribute",
    "internal use only", "paywall", "commercial license restricted",
    "保密", "商业机密", "禁止外传", "受限库", "内部资料"
]
SECONDARY_AGGREGATOR_HINTS = [
    "google patents", "patentscope mirror", "lens.org", "patsnap", "incopat",
    "derwent", "aggregator", "secondary", "third-party", "转载", "聚合站", "二手"
]
OFFICIAL_SOURCE_HINTS = [
    "uspto", "epo", "espacenet", "cnipa", "wipo", "patentscope", "jpo", "kipo",
    "facsimile", "official", "patent office", "官方"
]


# ---------------------------------------------------------------------------
# Normalization Helpers
# ---------------------------------------------------------------------------

def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def parse_patent_number(raw: str) -> Optional[Dict[str, str]]:
    """Normalize a patent publication/grant number into structured components."""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().upper()
    s = re.sub(r"^(?:PATENT\s*(?:NO\.?|NUMBER)?|PUB\.?\s*(?:NO\.?|NUMBER)?|DOC\.?\s*(?:NO\.?)?)\s*[:#]?\s*", "", s)
    # Strip trailing punctuation
    s = s.strip(" ,;.)](")
    if len(s) < 6:
        return None
    # Match country prefix
    m = re.match(r"^([A-Z]{2})[\s/\-]*(.+)$", s)
    if not m:
        return None
    cc = m.group(1)
    if cc not in COUNTRY_CODES:
        return None
    rest = m.group(2)
    # Reject PCT application numbers like PCT/US2021/... (starts with PC not in COUNTRY_CODES anyway)
    # Separate optional trailing kind code
    kind = ""
    # Clean separators inside serial number
    rest_clean = re.sub(r"[\s,/\-]+", "", rest)
    # Extract trailing kind code (letter + optional single digit)
    km = re.match(r"^((?:RE|PP|D|H|T)?\d{5,13})([A-Z]\d?)?$", rest_clean)
    if not km:
        return None
    serial = km.group(1)
    kind = km.group(2) or ""

    # Normalize WO year+serial: WO2022/123456 -> WO2022123456
    canonical_base = f"{cc}{serial}"
    canonical_id = f"{canonical_base}{kind}"

    # Determine doc stage and description
    stage = "UNKNOWN_STAGE"
    stage_desc = f"{cc} patent document (kind code not specified)"
    if kind:
        if cc in KIND_CODE_MAP and kind in KIND_CODE_MAP[cc]:
            stage, stage_desc = KIND_CODE_MAP[cc][kind]
        elif kind in DEFAULT_KIND_STAGE:
            stage = DEFAULT_KIND_STAGE[kind]
            stage_desc = f"{cc} document with kind code {kind}"
    else:
        if cc == "US" and re.match(r"^\d{7,8}$", serial):
            stage = "GRANT_KIND_OMITTED"
            stage_desc = "US patent number without explicit kind code (verify B1/B2/A)"
        elif cc == "WO":
            stage = "PCT_PUBLICATION_KIND_OMITTED"
            stage_desc = "WO PCT publication without explicit kind code"

    return {
        "raw": raw.strip(),
        "country": cc,
        "serial": serial,
        "kind_code": kind,
        "base_doc_number": canonical_base,
        "canonical_id": canonical_id,
        "doc_stage": stage,
        "stage_description": stage_desc,
    }


def normalize_priority_or_app_number(raw: str) -> str:
    """Normalize application/priority/PCT numbers for reliable family linking."""
    if not raw:
        return ""
    s = raw.strip().upper()
    # Remove leading labels
    s = re.sub(r"^(?:APPL\.?\s*NO\.?|APP\.?\s*NO\.?|PRIORITY|PCT)\s*[:#]?\s*", lambda m: "PCT" if "PCT" in m.group(0) else "", s)
    # Remove check digits after dot for CN/EP app numbers if present (e.g., CN202010123456.7 -> CN202010123456)
    s = re.sub(r"\.\d$", "", s)
    s = re.sub(r"[^A-Z0-9]", "", s)
    return s


def normalize_ipc_code(raw: str) -> Optional[Dict[str, str]]:
    """Normalize IPC/CPC classification code into canonical spaced + compact + prefixes."""
    if not raw or not isinstance(raw, str):
        return None
    m = IPC_CPC_RE.search(raw.upper())
    if not m:
        # Also allow subclass-only like H01M or G06N
        m2 = re.match(r"^\s*([A-HY]\d{2}[A-Z])\s*$", raw.upper())
        if m2:
            sub = m2.group(1)
            return {
                "canonical": sub,
                "compact": sub,
                "section": sub[0],
                "class": sub[:3],
                "subclass": sub,
                "main_group": "",
            }
        return None
    subclass, main_grp, sub_grp = m.group(1), str(int(m.group(2))), m.group(3)
    canonical = f"{subclass} {main_grp}/{sub_grp}"
    compact = f"{subclass}{main_grp}/{sub_grp}"
    return {
        "canonical": canonical,
        "compact": compact,
        "section": subclass[0],
        "class": subclass[:3],
        "subclass": subclass,
        "main_group": f"{subclass} {main_grp}/00",
    }


def extract_all_ipc_codes(text: str) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for m in IPC_CPC_RE.finditer((text or "").upper()):
        norm = normalize_ipc_code(m.group(0))
        if norm and norm["canonical"] not in seen:
            seen.add(norm["canonical"])
            out.append(norm["canonical"])
    return out


def parse_date_string(raw: Any) -> Tuple[Optional[str], str]:
    """
    Parse date into ISO YYYY-MM-DD and precision ('day' | 'month' | 'year' | 'missing').
    Never invents month/day when only a year is given (returns YYYY and precision='year').
    """
    if raw is None:
        return None, "missing"
    s = str(raw).strip()
    if not s or s.lower() in ("none", "null", "n/a", "unknown", "nan", "-"):
        return None, "missing"

    # YYYY-MM-DD or YYYY/MM/DD or YYYY.MM.DD
    m = re.search(r"\b((?:18|19|20)\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?\b", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", "day"

    # Compact YYYYMMDD
    m = re.fullmatch(r"((?:18|19|20)\d{2})(\d{2})(\d{2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", "day"

    # Month DD, YYYY (e.g., Jun. 15, 2021 or June 15, 2021)
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+((?:18|19|20)\d{2})\b", s)
    if m:
        mo = MONTH_MAP.get(m.group(1).lower())
        d, y = int(m.group(2)), int(m.group(3))
        if mo and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", "day"

    # DD Month YYYY (e.g., 15 June 2021)
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+((?:18|19|20)\d{2})\b", s)
    if m:
        mo = MONTH_MAP.get(m.group(2).lower())
        d, y = int(m.group(1)), int(m.group(3))
        if mo and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", "day"

    # YYYY-MM
    m = re.search(r"\b((?:18|19|20)\d{2})[-/.年](\d{1,2})月?\b", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return f"{y:04d}-{mo:02d}", "month"

    # Year only YYYY
    m = re.search(r"\b((?:18|19|20)\d{2})\b", s)
    if m:
        return m.group(1), "year"

    return None, "missing"


def normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (title or "").lower())


def normalize_org_key(org: str) -> str:
    s = (org or "").lower()
    s = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|gmbh|ag|sa|sas|kk|limited|plc|holdings?)\b\.?", "", s)
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", s)


# ---------------------------------------------------------------------------
# Claims Parser & OCR Quality / WO Merged-Boundary Detector
# ---------------------------------------------------------------------------

def parse_claims_list(raw_claims: Any, claim_version_tag: str, source_locator: str) -> List[Dict[str, Any]]:
    """Parse claims from list or free text into numbered independent/dependent claim objects."""
    items: List[Tuple[int, str, str]] = []

    if isinstance(raw_claims, list):
        for idx, c in enumerate(raw_claims, 1):
            if isinstance(c, dict):
                num = int(c.get("number") or c.get("claim_number") or idx)
                txt = str(c.get("text") or c.get("content") or "").strip()
                loc = str(c.get("locator") or f"{source_locator}#claim{num}")
                if txt:
                    items.append((num, txt, loc))
            else:
                txt = str(c).strip()
                if not txt:
                    continue
                m = re.match(r"^(?:claim\s*)?(\d+)\s*[.):\-]\s*(.+)$", txt, re.IGNORECASE | re.DOTALL)
                if m:
                    items.append((int(m.group(1)), m.group(2).strip(), f"{source_locator}#claim{m.group(1)}"))
                else:
                    items.append((idx, txt, f"{source_locator}#claim{idx}"))
    elif isinstance(raw_claims, str) and raw_claims.strip():
        text = raw_claims.strip()
        # Split on numbered claim starts at line start or after blank line
        parts = re.split(r"(?:^|\n)\s*(?:Claim\s+)?(\d{1,3})\s*[.):]\s+", text, flags=re.IGNORECASE)
        if len(parts) >= 3:
            for i in range(1, len(parts) - 1, 2):
                num = int(parts[i])
                body = normalize_whitespace(parts[i + 1])
                if len(body) >= 10:
                    items.append((num, body, f"{source_locator}#claim{num}"))
        else:
            items.append((1, normalize_whitespace(text), f"{source_locator}#claim1"))

    parsed: List[Dict[str, Any]] = []
    seen_nums: Set[int] = set()
    for num, text, loc in items:
        if num in seen_nums and len(text) < 20:
            continue
        seen_nums.add(num)
        depends_on: List[int] = []
        for pat in DEPENDENT_CLAIM_PATTERNS:
            for m in pat.finditer(text):
                for d in re.findall(r"\d+", m.group(1)):
                    val = int(d)
                    if val != num and val not in depends_on:
                        depends_on.append(val)
        claim_type = "dependent" if depends_on else "independent"
        parsed.append({
            "claim_number": num,
            "claim_type": claim_type,
            "depends_on": sorted(depends_on),
            "claim_version_tag": claim_version_tag,
            "source_locator": loc,
            "text": text,
        })
    parsed.sort(key=lambda x: x["claim_number"])
    return parsed


def detect_ocr_and_boundary_flags(pages_text: List[Dict[str, Any]], filename: str) -> List[Dict[str, Any]]:
    """
    Detect PDF facsimile image-only pages, CID/garbled glyphs, merged-token OCR streams,
    and WO merged OCR boundaries (e.g. merged columns or concatenated header tokens).
    """
    flags: List[Dict[str, Any]] = []
    total_chars = 0
    low_density_pages: List[int] = []

    for p in pages_text:
        pno = p["page"]
        txt = p.get("text", "") or ""
        non_ws = re.sub(r"\s+", "", txt)
        total_chars += len(non_ws)
        if len(non_ws) < 40:
            low_density_pages.append(pno)

        # CID / replacement character garbling
        cid_hits = re.findall(r"\(cid:\d+\)|\ufffd", txt)
        if len(cid_hits) >= 3:
            flags.append({
                "flag": "CID_OR_GARBLED_GLYPHS",
                "locator": f"{filename}#p{pno}",
                "detail": f"Detected {len(cid_hits)} CID/replacement glyph artifacts on page {pno}.",
            })

        # Merged-word / missing-space runs (exclude URLs and known chemical/DNA long tokens)
        merged_candidates = []
        for tok in re.findall(r"[A-Za-z]{26,}", txt):
            tl = tok.lower()
            if tl.startswith(("http", "www")) or any(x in tl for x in ("methyl", "phenyl", "chloro", "fluoro", "hydroxy", "amino", "phosph", "carbox", "sulfon", "poly")):
                continue
            merged_candidates.append(tok[:40])
        if len(merged_candidates) >= 2:
            flags.append({
                "flag": "OCR_MERGED_TOKENS_DETECTED",
                "locator": f"{filename}#p{pno}",
                "detail": f"Detected {len(merged_candidates)} unusually long merged alphabetic tokens (e.g., {merged_candidates[:3]}), suggesting missing spaces or merged columns in OCR.",
            })

        # WO merged OCR boundary pattern: WO pub number / INID fields fused without spacing or dual-column collision
        if re.search(r"WO\s*20\d{2}/\d{5,7}[A-Z]\d?[A-Za-z(]", txt) or (
            re.search(r"\bWO\s*20\d{2}", txt) and (
                len(merged_candidates) >= 1
                or re.search(r"\(57\)\s*Abstract.{0,120}\(\d{2}\)", txt, re.DOTALL)
                or re.search(r"PCT/[A-Z]{2}\d{4}/\d{5,6}[A-Za-z]{3,}", txt)
            )
        ):
            flags.append({
                "flag": "WO_MERGED_OCR_BOUNDARY",
                "locator": f"{filename}#p{pno}",
                "detail": f"WO/PCT document text on page {pno} exhibits merged OCR/column boundary artifacts; retain [OCR_BOUNDARY_UNCERTAIN] and verify against original page image.",
            })

    if pages_text and len(low_density_pages) == len(pages_text) and total_chars < 80:
        flags.append({
            "flag": "FACSIMILE_IMAGE_PDF",
            "locator": f"{filename}#p1-p{len(pages_text)}",
            "detail": f"All {len(pages_text)} pages have near-zero embedded text ({total_chars} chars); likely scanned facsimile.",
        })
    elif low_density_pages:
        flags.append({
            "flag": "PARTIAL_IMAGE_OR_LOW_TEXT_PAGES",
            "locator": f"{filename}#p{','.join(str(x) for x in low_density_pages[:10])}",
            "detail": f"{len(low_density_pages)}/{len(pages_text)} pages have <40 non-whitespace chars (figures or scanned sheets).",
        })

    return flags


# ---------------------------------------------------------------------------
# PDF Multi-Backend Extractor (with graceful OCR fallback)
# ---------------------------------------------------------------------------

def detect_available_tools() -> Dict[str, bool]:
    tools = {}
    try:
        import pymupdf  # type: ignore  # noqa: F401
        tools["pymupdf"] = True
    except Exception:
        try:
            import fitz  # type: ignore  # noqa: F401
            tools["pymupdf"] = True
        except Exception:
            tools["pymupdf"] = False
    for mod in ("pdfplumber", "pypdf", "PyPDF2"):
        try:
            __import__(mod)
            tools[mod] = True
        except Exception:
            tools[mod] = False
    for bin_name in ("pdftotext", "pdftoppm", "tesseract"):
        tools[bin_name] = shutil.which(bin_name) is not None
    return tools


def extract_pdf_pages(
    pdf_path: Path,
    enable_ocr: bool = True,
    max_ocr_pages: int = 8,
) -> Dict[str, Any]:
    """Extract per-page text from PDF via pymupdf -> pdfplumber -> pypdf -> pdftotext -> OCR fallback."""
    pages: List[Dict[str, Any]] = []
    backend = "none"
    errors: List[str] = []

    # 1. PyMuPDF (prefer modern `pymupdf` module, fallback to legacy `fitz`)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(str(pdf_path))
        for i, page in enumerate(doc, 1):
            pages.append({"page": i, "text": page.get_text("text") or ""})
        doc.close()
        backend = "pymupdf"
    except Exception as e:
        errors.append(f"pymupdf: {e}")

    # 2. pdfplumber
    if not pages:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(pdf_path)) as pdf:
                for i, page in enumerate(pdf.pages, 1):
                    pages.append({"page": i, "text": page.extract_text() or ""})
            backend = "pdfplumber"
        except Exception as e:
            errors.append(f"pdfplumber: {e}")

    # 3. pypdf / PyPDF2
    if not pages:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(str(pdf_path))
                for i, page in enumerate(reader.pages, 1):
                    pages.append({"page": i, "text": page.extract_text() or ""})
                backend = mod_name
                break
            except Exception as e:
                errors.append(f"{mod_name}: {e}")

    # 4. pdftotext CLI
    if not pages and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(pdf_path), "-"],
                capture_output=True, text=True, timeout=45, check=False
            )
            if proc.returncode == 0 and proc.stdout is not None:
                raw_pages = proc.stdout.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                for i, txt in enumerate(raw_pages, 1):
                    pages.append({"page": i, "text": txt})
                backend = "pdftotext"
        except Exception as e:
            errors.append(f"pdftotext: {e}")

    # Check if text extraction was empty/sparse -> optional OCR fallback via pdftoppm + tesseract
    total_non_ws = sum(len(re.sub(r"\s+", "", p["text"])) for p in pages)
    ocr_used = False
    ocr_note = ""
    if enable_ocr and (not pages or total_non_ws < max(60, len(pages) * 25)):
        if shutil.which("pdftoppm") and shutil.which("tesseract"):
            try:
                with tempfile.TemporaryDirectory() as tmpd:
                    prefix = os.path.join(tmpd, "page")
                    subprocess.run(
                        ["pdftoppm", "-png", "-r", "200", "-f", "1", "-l", str(max_ocr_pages), str(pdf_path), prefix],
                        capture_output=True, timeout=90, check=False
                    )
                    imgs = sorted(Path(tmpd).glob("page-*.png"))
                    if imgs:
                        ocr_pages: List[Dict[str, Any]] = []
                        for idx, img in enumerate(imgs, 1):
                            pr = subprocess.run(
                                ["tesseract", str(img), "stdout", "--psm", "6"],
                                capture_output=True, text=True, timeout=45, check=False
                            )
                            ocr_pages.append({"page": idx, "text": pr.stdout or ""})
                        ocr_non_ws = sum(len(re.sub(r"\s+", "", p["text"])) for p in ocr_pages)
                        if ocr_non_ws > total_non_ws:
                            pages = ocr_pages
                            backend = f"{backend}+tesseract_ocr"
                            ocr_used = True
                            ocr_note = f"OCR applied to first {len(imgs)} pages (max_ocr_pages={max_ocr_pages})."
            except Exception as e:
                ocr_note = f"OCR attempt failed: {e}"
        else:
            ocr_note = "Sparse/no text layer; pdftoppm or tesseract unavailable for OCR fallback."

    return {
        "pages": pages,
        "page_count": len(pages),
        "backend": backend,
        "ocr_used": ocr_used,
        "ocr_note": ocr_note,
        "errors": errors if backend == "none" else [],
    }


# ---------------------------------------------------------------------------
# Classification & Metadata Parsing from Text / Facsimile / Structured Records
# ---------------------------------------------------------------------------

def classify_authorization_tier(source_name: str, text_blob: str, license_field: str = "") -> Dict[str, str]:
    blob = f"{source_name} {license_field} {text_blob[:1200]}".lower()
    if any(h in blob for h in RESTRICTED_LICENSE_HINTS):
        return {
            "tier": "RED",
            "rationale": "Restricted/confidential/paywall indicator found; do not redistribute full text or upload externally.",
            "display_policy": "metadata_and_redacted_summary_only",
        }
    if any(h in blob for h in SECONDARY_AGGREGATOR_HINTS):
        return {
            "tier": "YELLOW",
            "rationale": "Secondary aggregator or mirror metadata; treat legal status and family links as unverified until checked against official register.",
            "display_policy": "metadata_and_short_verified_quotes",
        }
    if any(h in blob for h in OFFICIAL_SOURCE_HINTS) or "arxiv" in blob or "doi" in blob:
        return {
            "tier": "GREEN",
            "rationale": "Provided local official facsimile, public patent record, or open scientific literature input.",
            "display_policy": "full_verifiable_citation_with_source_locator",
        }
    return {
        "tier": "YELLOW",
        "rationale": "Local corpus file without explicit official-register license header; verify provenance before external redistribution.",
        "display_policy": "metadata_and_short_verified_quotes",
    }


def detect_record_kind_from_text(filename: str, text: str) -> str:
    """Distinguish 'patent' vs 'npl' (scientific paper / technical standard)."""
    head = (text or "")[:3500]
    fn_low = filename.lower()
    patent_signals = 0
    npl_signals = 0

    if re.search(r"\b(?:United States Patent|Patent No\.|Int\.\s*Cl\.|U\.S\.\s*Cl\.|What is claimed is|PCT/[A-Z]{2}\d{4}|WIPO|EP\s*\d{6,8}\s*[AB]\d?|CN\s*\d{7,12}\s*[ABU]|权利要求书|公开号|申请号|发明专利)\b", head, re.IGNORECASE):
        patent_signals += 3
    if re.search(r"\(11\)|\(21\)|\(22\)|\(45\)|\(51\)|\(57\)", head):
        patent_signals += 2
    if PATENT_NUMBER_RE.search(filename):
        patent_signals += 2
    if re.search(r"\b(?:patent|uspto|facsimile|pct|wo20\d{2})\b", fn_low):
        patent_signals += 1

    if DOI_RE.search(head) or ARXIV_RE.search(head):
        npl_signals += 3
    if re.search(r"\b(?:References|Acknowledgements|Introduction|Experimental|Methods|Journal of|Nature|Science|IEEE|ACS|Proceedings of|et al\.)\b", head):
        npl_signals += 2
    if re.search(r"\b(?:paper|article|preprint|journal|npl|literature)\b", fn_low):
        npl_signals += 1

    if patent_signals >= npl_signals and patent_signals > 0:
        return "patent"
    return "npl"


def parse_patent_from_fulltext(filename: str, pages: List[Dict[str, Any]], backend: str, ocr_used: bool) -> Dict[str, Any]:
    """Parse USPTO/WO/EP/CN patent facsimile or structured text into canonical record."""
    fulltext = "\n\n".join(f"[PAGE {p['page']}]\n{p['text']}" for p in pages)
    page1 = pages[0]["text"] if pages else ""
    head = "\n".join(p["text"] for p in pages[:2])

    # 1. Patent number (prefer filename or INID (10)/(11) or Patent No.)
    pn_info = None
    fn_match = PATENT_NUMBER_RE.search(filename)
    inid11 = re.search(r"(?:\(10\)|\(11\)|Patent\s*No\.?|Pub\.?\s*No\.?|Publication\s*Number|公开号|授权公告号)\s*[:.]?\s*([^\n]{5,40})", head, re.IGNORECASE)
    if inid11:
        pm = PATENT_NUMBER_RE.search(inid11.group(1))
        if pm:
            pn_info = parse_patent_number(pm.group(1))
    if not pn_info and fn_match:
        pn_info = parse_patent_number(fn_match.group(1))
    if not pn_info:
        for pm in PATENT_NUMBER_RE.finditer(head):
            cand = parse_patent_number(pm.group(1))
            if cand:
                pn_info = cand
                break

    canonical_id = pn_info["canonical_id"] if pn_info else re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).stem)

    # 2. Application number (strictly separate from publication/grant number)
    app_num = ""
    m_app = re.search(r"(?:(?:\(21\)\s*)?(?:Appl\.?\s*No\.?|Application\s*(?:No\.?|Number)|申请号)|\(21\))\s*[:.]?\s*([A-Z0-9/.,\-]{5,30})", head, re.IGNORECASE)
    if m_app:
        app_num = m_app.group(1).strip(" .;,")

    # 3. PCT / WO reference (INID 86 / 87)
    pct_refs: List[str] = []
    for m_pct in re.finditer(r"(?:(?:\(8[67]\)\s*)?(?:PCT\s*(?:Pub\.?\s*)?No\.?)|\(8[67]\))\s*[:.]?\s*([A-Z0-9/\-\s]{6,35})", head, re.IGNORECASE):
        val = m_pct.group(1).strip()
        norm = normalize_priority_or_app_number(val)
        if norm and norm not in pct_refs:
            pct_refs.append(norm)
    for m_pct2 in re.finditer(r"\b(PCT/[A-Z]{2}\d{4}/\d{5,6})\b", head):
        norm = normalize_priority_or_app_number(m_pct2.group(1))
        if norm and norm not in pct_refs:
            pct_refs.append(norm)

    # 4. Priority numbers & dates (INID 30 / Related U.S. Application Data / Foreign Application Priority Data)
    priorities: List[Dict[str, str]] = []
    for m_pr in re.finditer(
        r"(?:\(30\)|Priority(?:\s*Data|\s*No\.?|\s*Claim)?|优先权(?:号|日)?)\s*[:.]?\s*([^\n]{5,120})",
        head, re.IGNORECASE
    ):
        line = m_pr.group(1).strip()
        pdate, pprec = parse_date_string(line)
        pnum_m = re.search(r"\b((?:PCT/[A-Z]{2}\d{4}/\d{5,6})|(?:[A-Z]{2}\s*[\d/,\-.]{5,20})|(?:\d{2}/\d{3},\d{3}))\b", line)
        priorities.append({
            "raw": line,
            "priority_number": normalize_priority_or_app_number(pnum_m.group(1)) if pnum_m else "",
            "date": pdate or "",
            "date_precision": pprec,
        })
    # Also check provisional / continuation references on USPTO front pages (INID 60 / 63)
    for m_rel in re.finditer(r"(?:Provisional\s+application\s+No\.|Continuation\s+of\s+application\s+No\.|Division\s+of\s+application\s+No\.)\s*([0-9/,]+)(?:,\s*filed\s+on\s+([A-Za-z0-9.,\s]{6,25}))?", head, re.IGNORECASE):
        pdate, pprec = parse_date_string(m_rel.group(2) or "")
        priorities.append({
            "raw": m_rel.group(0).strip(),
            "priority_number": normalize_priority_or_app_number("US" + m_rel.group(1)),
            "date": pdate or "",
            "date_precision": pprec,
        })

    # 5. Dates: filing (22), publication (43), grant (45)
    filing_date, filing_prec = None, "missing"
    pub_date, pub_prec = None, "missing"
    grant_date, grant_prec = None, "missing"

    m_f = re.search(r"(?:\(22\)|Filed|Filing\s*Date|申请日)\s*[:.]?\s*([^\n]{4,35})", head, re.IGNORECASE)
    if m_f:
        filing_date, filing_prec = parse_date_string(m_f.group(1))

    m_p = re.search(r"(?:\(43\)|Pub\.?\s*Date|Publication\s*Date|公开日|公布日)\s*[:.]?\s*([^\n]{4,35})", head, re.IGNORECASE)
    if m_p:
        pub_date, pub_prec = parse_date_string(m_p.group(1))

    m_g = re.search(r"(?:\(45\)|Date\s+of\s+Patent|Grant\s*Date|Issue\s*Date|授权公告日|授权日)\s*[:.]?\s*([^\n]{4,35})", head, re.IGNORECASE)
    if m_g:
        grant_date, grant_prec = parse_date_string(m_g.group(1))

    if not pub_date and grant_date:
        pub_date, pub_prec = grant_date, grant_prec

    # 6. Title (INID 54)
    title = ""
    m_ti = re.search(r"(?:(?:\(54\)\s*)?(?:Title(?:\s+of\s+Invention)?|发明名称|标题)|\(54\))\s*[:.]?\s*([^\n]+(?:\n(?![\(\[]|\s*(?:Abstract|Assignee|Inventor|Applicant|Filed|Int\.|摘要|申请人))[^\n]+){0,2})", head, re.IGNORECASE)
    if m_ti:
        title = normalize_whitespace(m_ti.group(1))
    if not title:
        # Fallback: first non-empty meaningful line
        for ln in page1.splitlines():
            ln_s = ln.strip()
            if len(ln_s) > 12 and not re.match(r"^(?:United States|US\s*\d|Patent|Page|\(\d+\))", ln_s, re.IGNORECASE):
                title = ln_s[:220]
                break

    # 7. Assignees & Inventors
    assignees: List[str] = []
    for m_as in re.finditer(r"(?:(?:\(7[13]\)\s*)?(?:Assignees?|Applicants?|申请人|专利权人)|\(7[13]\))\s*[:.]?\s*([^\n]{2,140})", head, re.IGNORECASE):
        val = normalize_whitespace(m_as.group(1))
        if val and val not in assignees:
            assignees.append(val)

    inventors: List[str] = []
    for m_in in re.finditer(r"(?:(?:\(72\)\s*)?(?:Inventors?|发明人)|\(72\))\s*[:.]?\s*([^\n]{2,160})", head, re.IGNORECASE):
        val = normalize_whitespace(m_in.group(1))
        if val and val not in inventors:
            inventors.append(val)

    # 8. Classifications (IPC & CPC)
    ipc_codes: List[str] = []
    cpc_codes: List[str] = []
    for m_ipc in re.finditer(r"(?:\(51\)|Int\.?\s*Cl\.?|IPC)\s*[:.]?\s*([^\n]{4,140})", head, re.IGNORECASE):
        for c in extract_all_ipc_codes(m_ipc.group(1)):
            if c not in ipc_codes:
                ipc_codes.append(c)
    for m_cpc in re.finditer(r"(?:\(52\)|CPC)\s*[:.]?\s*([^\n]{4,140})", head, re.IGNORECASE):
        for c in extract_all_ipc_codes(m_cpc.group(1)):
            if c not in cpc_codes:
                cpc_codes.append(c)
    if not ipc_codes and not cpc_codes:
        ipc_codes = extract_all_ipc_codes(head)

    # 9. Abstract (INID 57)
    abstract = ""
    m_ab = re.search(r"(?:\(57\)|ABSTRACT|摘要)\s*[:.]?\s*(.+?)(?=\n\s*(?:\(\d{2}\)|CLAIMS|What is claimed|BACKGROUND|FIELD|DESCRIPTION|权利要求|技术领域|\d+\s+Claims)|\Z)", head + "\n" + (pages[2]["text"] if len(pages) > 2 else ""), re.IGNORECASE | re.DOTALL)
    if m_ab:
        abstract = normalize_whitespace(m_ab.group(1))[:2000]

    # 10. Claims section with exact page locator
    claims_text = ""
    claims_page = 1
    for p in pages:
        mc = re.search(r"(?:What\s+is\s+claimed\s+is\s*:?|We\s+claim\s*:?|The\s+invention\s+claimed\s+is\s*:?|(?:^|\n)\s*CLAIMS\s*(?:\n|$)|(?:^|\n)\s*权利要求书?\s*(?:\n|$))(.+)", p["text"], re.IGNORECASE | re.DOTALL)
        if mc:
            claims_page = p["page"]
            # Collect from this page to the end of document (stopping at Drawings if any)
            tail = [mc.group(1)] + [q["text"] for q in pages if q["page"] > p["page"]]
            claims_text = "\n".join(tail)
            break

    doc_stage = pn_info["doc_stage"] if pn_info else "UNKNOWN_STAGE"
    claim_version_tag = f"{canonical_id}:{doc_stage}_CLAIMS"
    claims = parse_claims_list(claims_text, claim_version_tag, f"{filename}#p{claims_page}") if claims_text else []

    # 11. Cited patent numbers in document (excluding self)
    cited_patents: List[str] = []
    for pm in PATENT_NUMBER_RE.finditer(fulltext):
        c_info = parse_patent_number(pm.group(1))
        if c_info and c_info["canonical_id"] != canonical_id and c_info["canonical_id"] not in cited_patents:
            cited_patents.append(c_info["canonical_id"])

    # 12. Earliest priority date
    valid_pdates = sorted(p["date"] for p in priorities if p.get("date"))
    earliest_priority_date = valid_pdates[0] if valid_pdates else None

    # 13. Legal status snapshot (NEVER extrapolate current live status!)
    recorded_status = "Not explicitly stated in local document"
    if doc_stage == "GRANT" and grant_date:
        recorded_status = f"Granted on {grant_date} (per local facsimile/document front page; current official maintenance/validity status unknown)"
    elif doc_stage == "GRANT":
        recorded_status = "Grant document kind code observed (current official legal status unknown)"
    elif doc_stage in ("APPLICATION_PUBLICATION", "PCT_PUBLICATION"):
        recorded_status = f"Published application ({pn_info['kind_code'] if pn_info else 'app'}); grant/prosecution outcome unverified offline"

    ocr_flags = detect_ocr_and_boundary_flags(pages, filename)
    auth = classify_authorization_tier(filename, head)

    return {
        "record_type": "patent",
        "doc_id": canonical_id,
        "canonical_id": canonical_id,
        "base_doc_number": pn_info["base_doc_number"] if pn_info else canonical_id,
        "raw_number": pn_info["raw"] if pn_info else canonical_id,
        "country": pn_info["country"] if pn_info else "",
        "kind_code": pn_info["kind_code"] if pn_info else "",
        "doc_stage": doc_stage,
        "stage_description": pn_info["stage_description"] if pn_info else "",
        "application_number": app_num,
        "application_number_norm": normalize_priority_or_app_number(app_num),
        "pct_references": pct_refs,
        "priorities": priorities,
        "earliest_priority_date": earliest_priority_date,
        "filing_date": filing_date,
        "filing_date_precision": filing_prec,
        "publication_date": pub_date,
        "publication_date_precision": pub_prec,
        "grant_date": grant_date,
        "grant_date_precision": grant_prec,
        "title": title,
        "assignees": assignees,
        "inventors": inventors,
        "ipc_codes": ipc_codes,
        "cpc_codes": cpc_codes,
        "abstract": abstract,
        "claims": claims,
        "claim_version_tag": claim_version_tag,
        "cited_patents": cited_patents[:50],
        "source_family_id": "",
        "recorded_status_snapshot": recorded_status,
        "current_official_legal_status": "UNKNOWN_UNVERIFIED_OFFLINE",
        "status_source": f"local_file:{filename}",
        "status_query_date": None,
        "authorization": auth,
        "extraction_backend": backend,
        "ocr_used": ocr_used,
        "ocr_flags": ocr_flags,
        "source_files": [filename],
        "source_locators": [f"{filename}#p1-p{len(pages)}"],
        "page_count": len(pages),
        "fulltext": fulltext,
        "field_conflicts": [],
    }


def parse_npl_from_fulltext(filename: str, pages: List[Dict[str, Any]], backend: str, ocr_used: bool) -> Dict[str, Any]:
    """Parse a scientific comparison paper / non-patent technical literature document."""
    fulltext = "\n\n".join(f"[PAGE {p['page']}]\n{p['text']}" for p in pages)
    head = "\n".join(p["text"] for p in pages[:2])

    doi_m = DOI_RE.search(head) or DOI_RE.search(fulltext[:6000])
    arxiv_m = ARXIV_RE.search(head)
    doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""
    arxiv_id = arxiv_m.group(1) if arxiv_m else ""

    # Title heuristic: look for explicit Title: or first prominent lines on page 1
    title = ""
    m_ti = re.search(r"^(?:Title|#)\s*[:]*\s*(.+)$", head, re.MULTILINE | re.IGNORECASE)
    if m_ti:
        title = normalize_whitespace(m_ti.group(1))
    else:
        for ln in (pages[0]["text"] if pages else "").splitlines():
            ln_s = ln.strip()
            if 15 <= len(ln_s) <= 220 and not re.match(r"^(?:doi:|arxiv:|http|vol\.|pp\.|received|accepted|published|copyright)", ln_s, re.IGNORECASE):
                title = ln_s
                break

    # Publication date / year
    pub_date, pub_prec = None, "missing"
    for pat in [
        r"(?:Published(?:\s+online)?|Date|Publication\s+Date)\s*[:.]?\s*([^\n]{4,35})",
        r"\b((?:19|20)\d{2})\b",
    ]:
        m_d = re.search(pat, head, re.IGNORECASE)
        if m_d:
            pub_date, pub_prec = parse_date_string(m_d.group(1))
            if pub_date:
                break

    # Abstract
    abstract = ""
    m_ab = re.search(r"(?:^|\n)\s*ABSTRACT\s*[:.\n]\s*(.+?)(?=\n\s*(?:1\.?\s*Introduction|Keywords|Index\s+Terms|INTRODUCTION)|\Z)", head, re.IGNORECASE | re.DOTALL)
    if m_ab:
        abstract = normalize_whitespace(m_ab.group(1))[:2000]

    # Authors
    authors: List[str] = []
    m_au = re.search(r"(?:Authors?|By)\s*[:]\s*([^\n]{3,200})", head, re.IGNORECASE)
    if m_au:
        authors = [a.strip() for a in re.split(r"[;,]| and ", m_au.group(1)) if a.strip()]

    # Venue
    venue = ""
    m_v = re.search(r"(?:Journal|Venue|Published\s+in|Proceedings\s+of)\s*[:]\s*([^\n]{3,140})", head, re.IGNORECASE)
    if m_v:
        venue = normalize_whitespace(m_v.group(1))

    doc_id = f"NPL:{doi}" if doi else (f"NPL:arXiv:{arxiv_id}" if arxiv_id else f"NPL:{Path(filename).stem}")
    ocr_flags = detect_ocr_and_boundary_flags(pages, filename)
    auth = classify_authorization_tier(filename, head)

    return {
        "record_type": "npl",
        "doc_id": doc_id,
        "canonical_id": doc_id,
        "base_doc_number": doc_id,
        "raw_number": doi or arxiv_id or Path(filename).stem,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "venue": venue,
        "country": "",
        "kind_code": "NPL",
        "doc_stage": "SCIENTIFIC_LITERATURE",
        "stage_description": "Non-patent scientific/technical literature",
        "application_number": "",
        "application_number_norm": "",
        "pct_references": [],
        "priorities": [],
        "earliest_priority_date": None,
        "filing_date": None,
        "filing_date_precision": "missing",
        "publication_date": pub_date,
        "publication_date_precision": pub_prec,
        "grant_date": None,
        "grant_date_precision": "missing",
        "title": title or Path(filename).stem,
        "assignees": [venue] if venue else [],
        "inventors": authors,
        "ipc_codes": extract_all_ipc_codes(head),
        "cpc_codes": [],
        "abstract": abstract,
        "claims": [],
        "claim_version_tag": "N/A_NPL_NO_PATENT_CLAIMS",
        "cited_patents": [
            p["canonical_id"] for p in (parse_patent_number(m.group(1)) for m in PATENT_NUMBER_RE.finditer(fulltext)) if p
        ][:30],
        "source_family_id": "",
        "recorded_status_snapshot": "Published scientific/technical literature (not a patent right)",
        "current_official_legal_status": "NOT_APPLICABLE_NPL",
        "status_source": f"local_file:{filename}",
        "status_query_date": None,
        "authorization": auth,
        "extraction_backend": backend,
        "ocr_used": ocr_used,
        "ocr_flags": ocr_flags,
        "source_files": [filename],
        "source_locators": [f"{filename}#p1-p{len(pages)}"],
        "page_count": len(pages),
        "fulltext": fulltext,
        "field_conflicts": [],
    }


def _first_val(d: Dict[str, Any], keys: List[str], default: Any = "") -> Any:
    lower_map = {str(k).strip().lower(): v for k, v in d.items()}
    for k in keys:
        kl = k.lower()
        if kl in lower_map and lower_map[kl] not in (None, "", []):
            return lower_map[kl]
    return default


def _as_list(val: Any) -> List[str]:
    if val is None or val == "":
        return []
    if isinstance(val, list):
        out = []
        for x in val:
            if isinstance(x, dict):
                out.append(json.dumps(x, ensure_ascii=False))
            elif str(x).strip():
                out.append(str(x).strip())
        return out
    if isinstance(val, str):
        return [x.strip() for x in re.split(r"[;|\n]+", val) if x.strip()]
    return [str(val).strip()]


def normalize_structured_record(raw: Dict[str, Any], filename: str, locator: str) -> Optional[Dict[str, Any]]:
    """Normalize a dict record from JSON/JSONL/CSV/TSV/XML/BibTeX/RIS."""
    if not isinstance(raw, dict) or not raw:
        return None

    explicit_type = str(_first_val(raw, ["record_type", "doc_type", "type", "literature_type", "类型"], "")).lower()
    raw_pnum = str(_first_val(raw, [
        "patent_number", "publication_number", "pub_number", "pub_no", "grant_number",
        "doc_number", "patent_id", "公开号", "专利号", "授权号", "授权公告号", "id"
    ], "")).strip()
    raw_kind = str(_first_val(raw, ["kind_code", "kind", "文献种类", "公开类型"], "")).strip().upper()
    if raw_pnum and raw_kind and not raw_pnum.upper().endswith(raw_kind):
        pn_info = parse_patent_number(f"{raw_pnum}{raw_kind}") or parse_patent_number(raw_pnum)
    else:
        pn_info = parse_patent_number(raw_pnum)

    doi = str(_first_val(raw, ["doi", "DOI"], "")).strip()
    arxiv_id = str(_first_val(raw, ["arxiv", "arxiv_id"], "")).strip()
    venue = str(_first_val(raw, ["journal", "venue", "booktitle", "publisher", "期刊"], "")).strip()

    is_npl = (
        explicit_type in ("npl", "paper", "article", "scientific_paper", "literature", "non_patent", "journal", "preprint", "技术文献", "论文")
        or (not pn_info and (bool(doi) or bool(arxiv_id) or bool(venue)))
    )

    title = normalize_whitespace(str(_first_val(raw, ["title", "invention_title", "标题", "发明名称", "篇名"], "")))
    abstract = normalize_whitespace(str(_first_val(raw, ["abstract", "summary", "摘要"], "")))
    description = str(_first_val(raw, ["description", "fulltext", "full_text", "body", "text", "content", "说明书"], "")).strip()

    # Dates
    pub_raw = _first_val(raw, ["publication_date", "pub_date", "published", "date", "year", "公开日", "公布日", "发表日期", "年份"], "")
    pub_date, pub_prec = parse_date_string(pub_raw)
    filing_raw = _first_val(raw, ["filing_date", "application_date", "filed", "申请日"], "")
    filing_date, filing_prec = parse_date_string(filing_raw)
    grant_raw = _first_val(raw, ["grant_date", "issue_date", "granted_date", "授权日", "授权公告日"], "")
    grant_date, grant_prec = parse_date_string(grant_raw)
    if not pub_date and grant_date:
        pub_date, pub_prec = grant_date, grant_prec

    # Priorities
    priorities: List[Dict[str, str]] = []
    pr_field = _first_val(raw, ["priorities", "priority_claims", "priority_data"], None)
    if isinstance(pr_field, list):
        for p in pr_field:
            if isinstance(p, dict):
                pd, pp = parse_date_string(p.get("date") or p.get("priority_date") or "")
                pn = normalize_priority_or_app_number(str(p.get("number") or p.get("priority_number") or ""))
                priorities.append({"raw": json.dumps(p, ensure_ascii=False), "priority_number": pn, "date": pd or "", "date_precision": pp})
            else:
                pd, pp = parse_date_string(str(p))
                pn = normalize_priority_or_app_number(str(p))
                priorities.append({"raw": str(p), "priority_number": pn, "date": pd or "", "date_precision": pp})
    else:
        pr_nums = _as_list(_first_val(raw, ["priority_number", "priority_numbers", "优先权号"], ""))
        pr_date, pr_prec = parse_date_string(_first_val(raw, ["priority_date", "earliest_priority_date", "优先权日"], ""))
        if pr_nums:
            for pn in pr_nums:
                priorities.append({
                    "raw": pn,
                    "priority_number": normalize_priority_or_app_number(pn),
                    "date": pr_date or "",
                    "date_precision": pr_prec,
                })
        elif pr_date:
            priorities.append({
                "raw": pr_date,
                "priority_number": "",
                "date": pr_date,
                "date_precision": pr_prec,
            })

    valid_pdates = sorted(p["date"] for p in priorities if p.get("date"))
    earliest_priority_date = valid_pdates[0] if valid_pdates else None

    # Classifications
    ipc_raw = _first_val(raw, ["ipc_codes", "ipc", "ipc_classification", "分类号", "IPC分类号"], "")
    cpc_raw = _first_val(raw, ["cpc_codes", "cpc", "cpc_classification", "CPC分类号"], "")
    cls_raw = _first_val(raw, ["classifications", "classification_codes"], "")
    ipc_codes: List[str] = []
    cpc_codes: List[str] = []
    for item in _as_list(ipc_raw) + _as_list(cls_raw):
        for c in extract_all_ipc_codes(item):
            if c not in ipc_codes:
                ipc_codes.append(c)
        if not extract_all_ipc_codes(item):
            n = normalize_ipc_code(item)
            if n and n["canonical"] not in ipc_codes:
                ipc_codes.append(n["canonical"])
    for item in _as_list(cpc_raw):
        for c in extract_all_ipc_codes(item):
            if c not in cpc_codes:
                cpc_codes.append(c)
        if not extract_all_ipc_codes(item):
            n = normalize_ipc_code(item)
            if n and n["canonical"] not in cpc_codes:
                cpc_codes.append(n["canonical"])

    assignees = _as_list(_first_val(raw, ["assignees", "assignee", "applicants", "applicant", "affiliations", "申请人", "专利权人"], ""))
    inventors = _as_list(_first_val(raw, ["inventors", "inventor", "authors", "author", "发明人", "作者"], ""))

    source_db = str(_first_val(raw, ["source_db", "source", "database", "来源", "数据源"], f"local_file:{filename}")).strip()
    license_info = str(_first_val(raw, ["license", "access_tier", "authorization", "permissions", "授权"], "")).strip()
    status_qdate, _ = parse_date_string(_first_val(raw, ["status_query_date", "query_date", "核验日期"], ""))
    raw_legal = str(_first_val(raw, ["legal_status", "status", "法律状态"], "")).strip()

    ocr_flags: List[Dict[str, Any]] = []
    # Also scan structured text/OCR fields for merged OCR boundary anomalies
    raw_ocr_note = str(_first_val(raw, ["ocr_note", "ocr_warning", "ocr_boundary"], "")).strip()
    if raw_ocr_note:
        ocr_flags.append({
            "flag": "SOURCE_OCR_BOUNDARY_NOTE",
            "locator": locator,
            "detail": raw_ocr_note,
        })
    if description or abstract:
        ocr_flags.extend(detect_ocr_and_boundary_flags([{"page": 1, "text": f"{title}\n{abstract}\n{description}"}], locator))
        # Do not flag short structured abstracts as FACSIMILE_IMAGE_PDF
        ocr_flags = [f for f in ocr_flags if f["flag"] not in ("FACSIMILE_IMAGE_PDF", "PARTIAL_IMAGE_OR_LOW_TEXT_PAGES")]

    auth = classify_authorization_tier(f"{filename} {source_db}", f"{title} {abstract}", license_info)

    if is_npl:
        doc_id = f"NPL:{doi}" if doi else (f"NPL:arXiv:{arxiv_id}" if arxiv_id else (f"NPL:{raw_pnum}" if raw_pnum else f"NPL:{locator}"))
        fulltext = "\n".join(x for x in [title, abstract, description] if x)
        return {
            "record_type": "npl",
            "doc_id": doc_id,
            "canonical_id": doc_id,
            "base_doc_number": doc_id,
            "raw_number": doi or arxiv_id or raw_pnum or locator,
            "doi": doi,
            "arxiv_id": arxiv_id,
            "venue": venue,
            "country": "",
            "kind_code": "NPL",
            "doc_stage": "SCIENTIFIC_LITERATURE",
            "stage_description": "Non-patent scientific/technical literature",
            "application_number": "",
            "application_number_norm": "",
            "pct_references": [],
            "priorities": [],
            "earliest_priority_date": None,
            "filing_date": None,
            "filing_date_precision": "missing",
            "publication_date": pub_date,
            "publication_date_precision": pub_prec,
            "grant_date": None,
            "grant_date_precision": "missing",
            "title": title,
            "assignees": assignees or ([venue] if venue else []),
            "inventors": inventors,
            "ipc_codes": ipc_codes,
            "cpc_codes": cpc_codes,
            "abstract": abstract,
            "claims": [],
            "claim_version_tag": "N/A_NPL_NO_PATENT_CLAIMS",
            "cited_patents": [],
            "source_family_id": "",
            "recorded_status_snapshot": "Published scientific/technical literature (not a patent right)",
            "current_official_legal_status": "NOT_APPLICABLE_NPL",
            "status_source": source_db,
            "status_query_date": status_qdate,
            "authorization": auth,
            "extraction_backend": "structured_parser",
            "ocr_used": False,
            "ocr_flags": ocr_flags,
            "source_files": [filename],
            "source_locators": [locator],
            "page_count": 1,
            "fulltext": fulltext,
            "field_conflicts": [],
        }

    # Patent record
    canonical_id = pn_info["canonical_id"] if pn_info else (raw_pnum or f"PAT:{locator}")
    doc_stage = pn_info["doc_stage"] if pn_info else "UNKNOWN_STAGE"
    app_num = str(_first_val(raw, ["application_number", "app_number", "appl_no", "申请号"], "")).strip()
    pct_refs = [normalize_priority_or_app_number(x) for x in _as_list(_first_val(raw, ["pct_number", "wo_number", "pct_references"], "")) if normalize_priority_or_app_number(x)]
    if pn_info and pn_info["country"] == "WO":
        if pn_info["base_doc_number"] not in pct_refs:
            pct_refs.append(pn_info["base_doc_number"])

    raw_claims = _first_val(raw, ["claims", "independent_claims", "claim_set", "权利要求", "权利要求书"], "")
    claim_version_tag = f"{canonical_id}:{doc_stage}_CLAIMS"
    claims = parse_claims_list(raw_claims, claim_version_tag, locator) if raw_claims else []

    cited_raw = _as_list(_first_val(raw, ["cited_patents", "citations", "references_cited", "引证专利"], ""))
    cited_patents: List[str] = []
    for c in cited_raw:
        cp = parse_patent_number(c)
        if cp and cp["canonical_id"] != canonical_id and cp["canonical_id"] not in cited_patents:
            cited_patents.append(cp["canonical_id"])

    source_fam = str(_first_val(raw, ["family_id", "inpadoc_family_id", "simple_family_id", "同族号", "专利族"], "")).strip()

    # Honest legal status handling: NEVER assume official current status unless explicitly verified from official register with query date
    official_verified = (
        bool(raw_legal)
        and bool(status_qdate)
        and any(h in source_db.lower() for h in ("official_register", "uspto_pair", "uspto_patent_center", "epo_register", "cnipa_register"))
    )
    current_legal = raw_legal if official_verified else "UNKNOWN_UNVERIFIED_OFFLINE"
    recorded_snap = raw_legal if raw_legal else (
        f"Stage {doc_stage} per local record (current official legal status unknown)"
    )

    claims_joined = "\n".join(f"{c['claim_number']}. {c['text']}" for c in claims)
    fulltext = "\n".join(x for x in [title, abstract, claims_joined, description] if x)

    return {
        "record_type": "patent",
        "doc_id": canonical_id,
        "canonical_id": canonical_id,
        "base_doc_number": pn_info["base_doc_number"] if pn_info else canonical_id,
        "raw_number": raw_pnum or canonical_id,
        "country": pn_info["country"] if pn_info else "",
        "kind_code": pn_info["kind_code"] if pn_info else raw_kind,
        "doc_stage": doc_stage,
        "stage_description": pn_info["stage_description"] if pn_info else "",
        "application_number": app_num,
        "application_number_norm": normalize_priority_or_app_number(app_num),
        "pct_references": pct_refs,
        "priorities": priorities,
        "earliest_priority_date": earliest_priority_date,
        "filing_date": filing_date,
        "filing_date_precision": filing_prec,
        "publication_date": pub_date,
        "publication_date_precision": pub_prec,
        "grant_date": grant_date,
        "grant_date_precision": grant_prec,
        "title": title,
        "assignees": assignees,
        "inventors": inventors,
        "ipc_codes": ipc_codes,
        "cpc_codes": cpc_codes,
        "abstract": abstract,
        "claims": claims,
        "claim_version_tag": claim_version_tag,
        "cited_patents": cited_patents,
        "source_family_id": source_fam,
        "recorded_status_snapshot": recorded_snap,
        "current_official_legal_status": current_legal,
        "status_source": source_db,
        "status_query_date": status_qdate,
        "authorization": auth,
        "extraction_backend": "structured_parser",
        "ocr_used": False,
        "ocr_flags": ocr_flags,
        "source_files": [filename],
        "source_locators": [locator],
        "page_count": 1,
        "fulltext": fulltext,
        "field_conflicts": [],
    }


# ---------------------------------------------------------------------------
# Format-Specific File Ingestors
# ---------------------------------------------------------------------------

def parse_bibtex(text: str, filename: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    entries = re.split(r"(?=@\w+\s*\{)", text)
    for idx, entry in enumerate(entries, 1):
        m = re.match(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.+)\}\s*$", entry.strip(), re.DOTALL)
        if not m:
            continue
        etype, citekey, body = m.group(1).lower(), m.group(2), m.group(3)
        fields: Dict[str, Any] = {"id": citekey, "record_type": "patent" if etype == "patent" else "npl"}
        for fm in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))", body, re.DOTALL):
            k = fm.group(1).lower()
            v = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else fm.group(4))
            fields[k] = normalize_whitespace(v or "")
        rec = normalize_structured_record(fields, filename, f"{filename}#bib:{citekey}")
        if rec:
            records.append(rec)
    return records


def parse_ris(text: str, filename: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = defaultdict(list)
    idx = 0
    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "ER":
            if cur:
                idx += 1
                mapped = {
                    "record_type": "patent" if "PAT" in cur.get("TY", []) else "npl",
                    "title": " ".join(cur.get("TI", cur.get("T1", []))),
                    "abstract": " ".join(cur.get("AB", cur.get("N2", []))),
                    "authors": cur.get("AU", cur.get("A1", [])),
                    "publication_date": (cur.get("DA") or cur.get("PY") or [""])[0],
                    "doi": (cur.get("DO") or [""])[0],
                    "journal": (cur.get("JO") or cur.get("JF") or cur.get("T2") or [""])[0],
                    "patent_number": (cur.get("SN") or cur.get("AN") or [""])[0] if "PAT" in cur.get("TY", []) else "",
                }
                rec = normalize_structured_record(mapped, filename, f"{filename}#ris:{idx}")
                if rec:
                    records.append(rec)
            cur = defaultdict(list)
        else:
            cur[tag].append(val)
    return records


def parse_xml_file(path: Path, rel_name: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
    except Exception:
        return records

    def strip_ns(tag: str) -> str:
        return tag.split("}", 1)[-1].lower()

    # Find repeating patent/document nodes or treat root as single patent document
    doc_nodes = [
        el for el in root.iter()
        if strip_ns(el.tag) in ("patent", "document", "record", "us-patent-grant", "us-patent-application", "wo-patent-document", "ep-patent-document", "exchange-document")
    ]
    if not doc_nodes:
        doc_nodes = [root]

    for idx, node in enumerate(doc_nodes, 1):
        # Avoid double-counting nested wrapper nodes if children are already in doc_nodes
        raw: Dict[str, Any] = {}
        ipc_list: List[str] = []
        cpc_list: List[str] = []
        claim_list: List[str] = []
        assignees: List[str] = []
        inventors: List[str] = []
        priorities: List[Dict[str, str]] = []

        for el in node.iter():
            t = strip_ns(el.tag)
            txt = normalize_whitespace("".join(el.itertext()))
            if not txt:
                continue
            if t in ("publication-number", "patent-number", "doc-number", "pub-number") and "patent_number" not in raw:
                cc = node.attrib.get("country", "")
                kd = node.attrib.get("kind", "")
                raw["patent_number"] = f"{cc}{txt}{kd}" if cc and not txt.upper().startswith(cc.upper()) else txt
            elif t in ("application-number", "app-number") and "application_number" not in raw:
                raw["application_number"] = txt
            elif t in ("invention-title", "title") and "title" not in raw:
                raw["title"] = txt
            elif t == "abstract" and "abstract" not in raw:
                raw["abstract"] = txt
            elif t in ("claim", "claim-text"):
                if len(txt) >= 15 and txt not in claim_list:
                    claim_list.append(txt)
            elif t in ("classification-ipcr", "ipc", "main-classification"):
                ipc_list.extend(extract_all_ipc_codes(txt))
            elif t in ("classification-cpc", "cpc"):
                cpc_list.extend(extract_all_ipc_codes(txt))
            elif t in ("assignee", "applicant", "orgname"):
                if txt not in assignees and len(txt) < 120:
                    assignees.append(txt)
            elif t in ("inventor", "author"):
                if txt not in inventors and len(txt) < 120:
                    inventors.append(txt)
            elif t in ("publication-date", "date-publ", "pub-date") and "publication_date" not in raw:
                raw["publication_date"] = txt
            elif t in ("filing-date", "date-filed", "app-date") and "filing_date" not in raw:
                raw["filing_date"] = txt
            elif t in ("grant-date", "date-granted") and "grant_date" not in raw:
                raw["grant_date"] = txt
            elif t in ("priority-claim", "priority"):
                pd, pp = parse_date_string(txt)
                priorities.append({"number": txt, "date": pd or ""})
            elif t in ("family-id", "inpadoc-family-id"):
                raw["family_id"] = txt
            elif t == "doi":
                raw["doi"] = txt

        if ipc_list:
            raw["ipc_codes"] = sorted(set(ipc_list))
        if cpc_list:
            raw["cpc_codes"] = sorted(set(cpc_list))
        if claim_list:
            raw["claims"] = claim_list
        if assignees:
            raw["assignees"] = assignees
        if inventors:
            raw["inventors"] = inventors
        if priorities:
            raw["priorities"] = priorities

        rec = normalize_structured_record(raw, rel_name, f"{rel_name}#xml:{idx}")
        if rec:
            records.append(rec)
    return records


def parse_json_file(path: Path, rel_name: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return records

    def ingest_list(lst: List[Any], prefix: str, forced_type: str = "") -> None:
        for i, item in enumerate(lst):
            if isinstance(item, dict):
                if forced_type and "record_type" not in item and "type" not in item:
                    item = dict(item)
                    item["record_type"] = forced_type
                rec = normalize_structured_record(item, rel_name, f"{rel_name}#{prefix}[{i}]")
                if rec:
                    records.append(rec)

    if isinstance(data, list):
        ingest_list(data, "root")
    elif isinstance(data, dict):
        matched_container = False
        for key, forced in [
            ("patents", "patent"),
            ("patent_records", "patent"),
            ("npl", "npl"),
            ("papers", "npl"),
            ("scientific_papers", "npl"),
            ("literature", ""),
            ("records", ""),
            ("documents", ""),
            ("items", ""),
            ("results", ""),
            ("corpus", ""),
        ]:
            if isinstance(data.get(key), list):
                ingest_list(data[key], key, forced)
                matched_container = True
        if not matched_container:
            rec = normalize_structured_record(data, rel_name, f"{rel_name}#root")
            if rec:
                records.append(rec)
    return records


def parse_csv_tsv_file(path: Path, rel_name: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return records
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
        delim = dialect.delimiter
    except Exception:
        pass
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    for idx, row in enumerate(reader, 2):
        rec = normalize_structured_record(dict(row), rel_name, f"{rel_name}:line{idx}")
        if rec:
            records.append(rec)
    return records


def parse_text_or_md_file(path: Path, rel_name: str) -> List[Dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        return []
    # Check if file contains multiple delimited records (e.g., --- or ## Patent / ## Record blocks)
    blocks = re.split(r"(?:^|\n)---+\s*\n", text)
    if len(blocks) == 1:
        # Check if multiple level-2 headings correspond to distinct patent numbers or DOIs
        h2_blocks = re.split(r"(?m)(?=^##\s+)", text)
        if len(h2_blocks) >= 2 and sum(1 for b in h2_blocks if PATENT_NUMBER_RE.search(b[:200]) or DOI_RE.search(b[:300])) >= 2:
            blocks = [b for b in h2_blocks if b.strip()]

    records: List[Dict[str, Any]] = []
    for idx, blk in enumerate(blocks, 1):
        if len(blk.strip()) < 30:
            continue
        loc = rel_name if len(blocks) == 1 else f"{rel_name}#block{idx}"
        pages = [{"page": 1, "text": blk}]
        kind = detect_record_kind_from_text(rel_name, blk)
        if kind == "patent":
            rec = parse_patent_from_fulltext(loc, pages, "text_parser", False)
        else:
            rec = parse_npl_from_fulltext(loc, pages, "text_parser", False)
        records.append(rec)
    return records


# ---------------------------------------------------------------------------
# Record Merging (Metadata + Original PDF Facsimile Enrichment + Conflict Log)
# ---------------------------------------------------------------------------

def merge_duplicate_records(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Merge records sharing the exact same canonical_id (e.g., a metadata CSV/JSON entry AND
    an original USPTO PDF facsimile for the same patent number). Never loses source locators;
    explicitly logs any date/title/stage conflict as SOURCE_FIELD_CONFLICT.
    """
    by_id: Dict[str, Dict[str, Any]] = {}
    conflicts: List[Dict[str, Any]] = []

    for rec in records:
        cid = rec["canonical_id"]
        if cid not in by_id:
            by_id[cid] = rec
            continue
        base = by_id[cid]
        # Prefer PDF/facsimile fulltext & claims when richer
        for sf in rec["source_files"]:
            if sf not in base["source_files"]:
                base["source_files"].append(sf)
        for sl in rec["source_locators"]:
            if sl not in base["source_locators"]:
                base["source_locators"].append(sl)

        # Check key date conflicts
        for df in ("publication_date", "filing_date", "grant_date", "earliest_priority_date"):
            v1, v2 = base.get(df), rec.get(df)
            if v1 and v2 and v1 != v2:
                cf = {
                    "type": "SOURCE_FIELD_CONFLICT",
                    "doc_id": cid,
                    "field": df,
                    "value_a": v1,
                    "source_a": base["source_files"][0],
                    "value_b": v2,
                    "source_b": rec["source_files"][0],
                }
                base["field_conflicts"].append(cf)
                conflicts.append(cf)
            elif not v1 and v2:
                base[df] = v2

        # Enrich missing fields
        for sf in ("title", "abstract", "application_number", "application_number_norm", "source_family_id", "kind_code"):
            if not base.get(sf) and rec.get(sf):
                base[sf] = rec[sf]
        for lf in ("ipc_codes", "cpc_codes", "assignees", "inventors", "pct_references", "cited_patents"):
            for item in rec.get(lf, []):
                if item not in base[lf]:
                    base[lf].append(item)
        # Priorities merge
        existing_pr = {(p.get("priority_number"), p.get("date")) for p in base["priorities"]}
        for p in rec["priorities"]:
            k = (p.get("priority_number"), p.get("date"))
            if k not in existing_pr:
                base["priorities"].append(p)
                existing_pr.add(k)
        # Claims: keep richer claim list (and note facsimile locator)
        if len(rec.get("claims", [])) > len(base.get("claims", [])):
            base["claims"] = rec["claims"]
            base["claim_version_tag"] = rec["claim_version_tag"]
        # Fulltext: append facsimile text if longer/distinct
        if len(rec.get("fulltext", "")) > len(base.get("fulltext", "")) + 50:
            base["fulltext"] = rec["fulltext"] + "\n\n[METADATA_SUPPLEMENT]\n" + base["fulltext"]
            base["extraction_backend"] = f"{base['extraction_backend']}+{rec['extraction_backend']}"
            base["page_count"] = max(base["page_count"], rec["page_count"])
        base["ocr_used"] = base["ocr_used"] or rec["ocr_used"]
        base["ocr_flags"].extend(rec.get("ocr_flags", []))

    return list(by_id.values()), conflicts


# ---------------------------------------------------------------------------
# Observed Patent Family Grouper (Union-Find with Explicit Provenance)
# ---------------------------------------------------------------------------

def group_observed_patent_families(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """
    Group ONLY patent records into observed patent families with auditable linkage basis.
    Explicitly marks exhaustive_family_verified=False and claim_scope_equal_across_members=False.
    """
    patents = [r for r in records if r["record_type"] == "patent"]
    n = len(patents)
    parent = list(range(n))
    edge_evidence: Dict[Tuple[int, int], List[Dict[str, str]]] = defaultdict(list)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int, basis: str, key: str) -> None:
        ra, rb = find(a), find(b)
        pair = (min(a, b), max(a, b))
        edge_evidence[pair].append({"link_basis": basis, "shared_key": key})
        if ra != rb:
            parent[rb] = ra

    # Index lookup maps
    by_source_fam: Dict[str, List[int]] = defaultdict(list)
    by_priority_num: Dict[str, List[int]] = defaultdict(list)
    by_pct_ref: Dict[str, List[int]] = defaultdict(list)
    by_base_doc: Dict[str, List[int]] = defaultdict(list)
    by_pdate_title_org: Dict[Tuple[str, str, str], List[int]] = defaultdict(list)

    for idx, p in enumerate(patents):
        if p.get("source_family_id"):
            by_source_fam[p["source_family_id"].upper()].append(idx)
        for pr in p.get("priorities", []):
            pnum = pr.get("priority_number")
            if pnum and len(pnum) >= 6:
                by_priority_num[pnum].append(idx)
        # A patent's own application number can be another patent's priority number!
        if p.get("application_number_norm") and len(p["application_number_norm"]) >= 6:
            by_priority_num[p["application_number_norm"]].append(idx)
        for pct in p.get("pct_references", []):
            if pct and len(pct) >= 6:
                by_pct_ref[pct].append(idx)
        if p.get("base_doc_number"):
            by_base_doc[p["base_doc_number"]].append(idx)
        tkey = normalize_title_key(p.get("title", ""))
        okey = normalize_org_key(p["assignees"][0]) if p.get("assignees") else ""
        pdate = p.get("earliest_priority_date") or ""
        if pdate and len(tkey) >= 16 and len(okey) >= 3:
            by_pdate_title_org[(pdate, tkey, okey)].append(idx)

    for mapping, basis in [
        (by_source_fam, "explicit_source_family_id"),
        (by_priority_num, "shared_priority_or_parent_app_number"),
        (by_pct_ref, "shared_pct_wo_reference"),
        (by_base_doc, "same_document_stage_pair"),
        (by_pdate_title_org, "exact_priority_date_title_assignee"),
    ]:
        for key, idxs in mapping.items():
            uniq = sorted(set(idxs))
            if len(uniq) > 1:
                for j in range(1, len(uniq)):
                    union(uniq[0], uniq[j], basis, str(key))

    clusters: Dict[int, List[int]] = defaultdict(list)
    for i in range(n):
        clusters[find(i)].append(i)

    # Stage priority for deterministic representative selection
    stage_rank = {
        "GRANT": 0, "GRANT_AMENDED": 0, "GRANT_LIMITED": 0, "GRANT_LEGACY": 1,
        "UTILITY_MODEL_GRANT": 2, "APPLICATION_PUBLICATION": 3, "PCT_PUBLICATION": 4,
    }

    families: List[Dict[str, Any]] = []
    doc_to_fam: Dict[str, str] = {}

    # Sort clusters deterministically by earliest member canonical_id
    sorted_groups = sorted(clusters.values(), key=lambda grp: min(patents[i]["canonical_id"] for i in grp))
    for fidx, grp in enumerate(sorted_groups, 1):
        fam_id = f"OFAM-{fidx:03d}"
        members = [patents[i] for i in grp]
        members_sorted = sorted(
            members,
            key=lambda m: (
                stage_rank.get(m["doc_stage"], 9),
                m.get("earliest_priority_date") or "9999-99-99",
                m.get("publication_date") or "9999-99-99",
                m["canonical_id"],
            ),
        )
        rep = members_sorted[0]
        # Gather link evidence inside cluster
        links: List[Dict[str, Any]] = []
        for a in grp:
            for b in grp:
                if a < b and (a, b) in edge_evidence:
                    for ev in edge_evidence[(a, b)]:
                        links.append({
                            "doc_a": patents[a]["canonical_id"],
                            "doc_b": patents[b]["canonical_id"],
                            "link_basis": ev["link_basis"],
                            "shared_key": ev["shared_key"],
                        })
        for m in members:
            doc_to_fam[m["canonical_id"]] = fam_id
            m["observed_family_id"] = fam_id

        families.append({
            "observed_family_id": fam_id,
            "representative_doc_id": rep["canonical_id"],
            "member_count_in_corpus": len(members),
            "members": [
                {
                    "canonical_id": m["canonical_id"],
                    "country": m["country"],
                    "kind_code": m["kind_code"],
                    "doc_stage": m["doc_stage"],
                    "publication_date": m["publication_date"],
                    "filing_date": m["filing_date"],
                    "claim_version_tag": m["claim_version_tag"],
                    "claim_count": len(m["claims"]),
                }
                for m in members_sorted
            ],
            "jurisdictions_observed": sorted({m["country"] for m in members if m["country"]}),
            "earliest_priority_date": min((m["earliest_priority_date"] for m in members if m.get("earliest_priority_date")), default=None),
            "link_evidence": links,
            "family_scope_type": "observed_corpus_links_only",
            "exhaustive_family_verified": False,
            "claim_scope_equal_across_members": False,
            "scope_caveat": (
                "Observed links reflect only priority/PCT/stage relationships present in the local corpus; "
                "not an exhaustive INPADOC/simple family, and claim scope differs across jurisdictions and application vs. grant stages."
            ),
        })

    return families, doc_to_fam


# ---------------------------------------------------------------------------
# Case & Output-Contract Parser
# ---------------------------------------------------------------------------

SCHEMA_META_KEYS = {
    "type", "description", "title", "required", "required_fields", "properties",
    "fields", "schema", "$schema", "version", "notes", "format", "additionalProperties"
}


def extract_output_contract_keys(case_obj: Dict[str, Any]) -> List[str]:
    """Extract required top-level output_contract field names robustly from case.json."""
    oc = case_obj.get("output_contract") or case_obj.get("result_schema") or case_obj.get("contract")
    keys: List[str] = []
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str) and item.strip():
                keys.append(item.strip())
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]).strip())
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            keys.extend(str(x).strip() for x in oc["required_fields"] if str(x).strip())
        elif isinstance(oc.get("required"), list):
            keys.extend(str(x).strip() for x in oc["required"] if str(x).strip())
        if isinstance(oc.get("properties"), dict):
            for k in oc["properties"].keys():
                if k not in keys:
                    keys.append(k)
        elif isinstance(oc.get("fields"), dict):
            for k in oc["fields"].keys():
                if k not in keys:
                    keys.append(k)
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                name = item.get("name") if isinstance(item, dict) else str(item)
                if name and name not in keys:
                    keys.append(name)
        else:
            for k in oc.keys():
                if k not in SCHEMA_META_KEYS and k not in keys:
                    keys.append(k)
    return keys


def build_case_brief(input_dir: Path, records: List[Dict[str, Any]], tools: Dict[str, bool]) -> Dict[str, Any]:
    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"
    case_obj: Dict[str, Any] = {}
    task_text = ""

    if case_path.is_file():
        try:
            case_obj = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as e:
            case_obj = {"_parse_error": str(e)}
    if task_path.is_file():
        task_text = task_path.read_text(encoding="utf-8", errors="replace")

    case_id = str(case_obj.get("case_id") or case_obj.get("id") or "UNKNOWN_CASE_ID")
    contract_keys = extract_output_contract_keys(case_obj)

    # Extract cutoff / priority date if provided in case.json or task.md
    cutoff_raw = _first_val(case_obj, [
        "priority_cutoff_date", "cutoff_date", "priority_date", "target_priority_date",
        "filing_date", "as_of_date", "prior_art_cutoff"
    ], "")
    cutoff_date, cutoff_prec = parse_date_string(cutoff_raw)
    if not cutoff_date and task_text:
        mc = re.search(r"(?:priority\s*(?:cutoff\s*)?date|cutoff\s*date|优先权日|检索截止日)\s*[:：]?\s*([^\n]{4,30})", task_text, re.IGNORECASE)
        if mc:
            cutoff_date, cutoff_prec = parse_date_string(mc.group(1))

    # Search type inference
    search_type = str(_first_val(case_obj, ["search_type", "task_type", "mode", "检索类型"], "")).strip()
    if not search_type:
        combined = f"{json.dumps(case_obj, ensure_ascii=False)} {task_text}".lower()
        if any(w in combined for w in ("prior art", "novelty", "invalidity", "查新", "现有技术")):
            search_type = "prior_art"
        elif any(w in combined for w in ("fto", "freedom to operate", "自由实施")):
            search_type = "fto_scoping_non_legal"
        elif any(w in combined for w in ("landscape", "态势", "技术主题")):
            search_type = "landscape_and_topic"
        else:
            search_type = "patent_and_npl_retrieval"

    # Extract target features if present
    features = _first_val(case_obj, ["target_features", "technical_features", "features", "claim_elements", "invention_features"], [])
    if not isinstance(features, list):
        features = []

    # Extract target patent numbers explicitly mentioned in case.json / task.md
    mentioned_numbers: List[str] = []
    search_blob = json.dumps(case_obj, ensure_ascii=False) + "\n" + task_text
    for m in PATENT_NUMBER_RE.finditer(search_blob):
        pn = parse_patent_number(m.group(1))
        if pn and pn["canonical_id"] not in mentioned_numbers:
            mentioned_numbers.append(pn["canonical_id"])

    # Explicit queries if provided
    explicit_queries = _first_val(case_obj, ["queries", "search_queries", "query"], [])
    if isinstance(explicit_queries, str):
        explicit_queries = [explicit_queries]
    elif not isinstance(explicit_queries, list):
        explicit_queries = []

    # Source inventory
    source_inventory = []
    for r in records:
        source_inventory.append({
            "doc_id": r["canonical_id"],
            "record_type": r["record_type"],
            "doc_stage": r["doc_stage"],
            "source_files": r["source_files"],
            "authorization_tier": r["authorization"]["tier"],
            "extraction_backend": r["extraction_backend"],
            "ocr_used": r["ocr_used"],
            "ocr_flag_count": len(r["ocr_flags"]),
            "current_official_legal_status": r["current_official_legal_status"],
        })

    return {
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_dir": str(input_dir),
        "case_id": case_id,
        "has_case_json": case_path.is_file(),
        "has_task_md": task_path.is_file(),
        "output_contract_keys": contract_keys,
        "raw_output_contract": case_obj.get("output_contract"),
        "search_type": search_type,
        "priority_cutoff_date": cutoff_date,
        "priority_cutoff_precision": cutoff_prec,
        "target_invention_summary": str(_first_val(case_obj, ["invention_summary", "research_question", "topic", "query_topic", "summary", "title"], "")),
        "target_features": features,
        "mentioned_patent_numbers": mentioned_numbers,
        "explicit_queries": explicit_queries,
        "available_tools": tools,
        "corpus_summary": {
            "total_records": len(records),
            "patent_records": sum(1 for r in records if r["record_type"] == "patent"),
            "npl_records": sum(1 for r in records if r["record_type"] == "npl"),
            "records_with_ocr_flags": sum(1 for r in records if r["ocr_flags"]),
            "records_with_claims": sum(1 for r in records if r["claims"]),
        },
        "source_inventory": source_inventory,
        "mandatory_disclaimers": [
            "[NOT_LEGAL_ADVICE] This technical retrieval output is for R&D intelligence and verification only, not a legal FTO, validity, or infringement opinion.",
            "[LEGAL_STATUS_UNVERIFIED] Current official patent legal status (maintenance, lapse, opposition, invalidation) cannot be confirmed without live official patent-office register verification.",
            "[NOT_EXECUTED_OFFLINE] Only files present in the authorized local /input corpus were searched; external live patent databases (USPTO/EPO/CNIPA/WIPO) were not queried unless explicitly logged.",
        ],
    }


# ---------------------------------------------------------------------------
# Main Ingestion Orchestrator
# ---------------------------------------------------------------------------

SUPPORTED_EXTS = {".json", ".jsonl", ".csv", ".tsv", ".xml", ".bib", ".ris", ".pdf", ".md", ".txt"}


def ingest_directory(input_dir: Path, enable_ocr: bool = True, max_ocr_pages: int = 8) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    raw_records: List[Dict[str, Any]] = []
    skipped_files: List[Dict[str, str]] = []

    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    for fp in all_files:
        rel = fp.relative_to(input_dir).as_posix()
        low_name = fp.name.lower()
        # Skip case specification files (read separately into case_brief.json)
        if rel in ("case.json", "task.md") or low_name in ("case.json", "task.md", "resources.yaml"):
            continue
        ext = fp.suffix.lower()
        if ext not in SUPPORTED_EXTS:
            skipped_files.append({"file": rel, "reason": f"unsupported_extension:{ext}"})
            continue

        if ext == ".json":
            raw_records.extend(parse_json_file(fp, rel))
        elif ext == ".jsonl":
            for lno, line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    rec = normalize_structured_record(obj, rel, f"{rel}:line{lno}")
                    if rec:
                        raw_records.append(rec)
                except Exception:
                    continue
        elif ext in (".csv", ".tsv"):
            raw_records.extend(parse_csv_tsv_file(fp, rel))
        elif ext == ".xml":
            raw_records.extend(parse_xml_file(fp, rel))
        elif ext == ".bib":
            raw_records.extend(parse_bibtex(fp.read_text(encoding="utf-8", errors="replace"), rel))
        elif ext == ".ris":
            raw_records.extend(parse_ris(fp.read_text(encoding="utf-8", errors="replace"), rel))
        elif ext == ".pdf":
            pdf_res = extract_pdf_pages(fp, enable_ocr=enable_ocr, max_ocr_pages=max_ocr_pages)
            pages = pdf_res["pages"]
            combined_text = "\n".join(p["text"] for p in pages[:2])
            kind = detect_record_kind_from_text(rel, combined_text)
            if kind == "patent":
                rec = parse_patent_from_fulltext(rel, pages, pdf_res["backend"], pdf_res["ocr_used"])
            else:
                rec = parse_npl_from_fulltext(rel, pages, pdf_res["backend"], pdf_res["ocr_used"])
            if pdf_res["ocr_note"]:
                rec["ocr_flags"].append({
                    "flag": "OCR_PIPELINE_NOTE",
                    "locator": f"{rel}#pdf",
                    "detail": pdf_res["ocr_note"],
                })
            if pdf_res["errors"]:
                rec["ocr_flags"].append({
                    "flag": "PDF_EXTRACTION_UNAVAILABLE",
                    "locator": f"{rel}#pdf",
                    "detail": "; ".join(pdf_res["errors"]),
                })
            raw_records.append(rec)
        elif ext in (".md", ".txt"):
            raw_records.extend(parse_text_or_md_file(fp, rel))

    merged_records, conflicts = merge_duplicate_records(raw_records)
    # Deterministic ordering
    merged_records.sort(key=lambda r: (0 if r["record_type"] == "patent" else 1, r["canonical_id"]))
    return merged_records, conflicts, skipped_files


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic patent & technical-literature corpus intake, normalization, and observed family grouping."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and corpus files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for patent_index.json and case_brief.json.")
    ap.add_argument("--no-ocr", action="store_true", help="Disable pdftoppm+tesseract OCR fallback for image-only PDFs.")
    ap.add_argument("--max-ocr-pages", type=int, default=8, help="Max pages to OCR per scanned PDF facsimile.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    if not input_dir.is_dir():
        print(f"[ERROR] Input directory does not exist: {input_dir}", file=sys.stderr)
        return 1

    tools = detect_available_tools()
    records, conflicts, skipped = ingest_directory(
        input_dir,
        enable_ocr=not args.no_ocr,
        max_ocr_pages=args.max_ocr_pages,
    )
    families, doc_to_fam = group_observed_patent_families(records)
    case_brief = build_case_brief(input_dir, records, tools)

    all_ocr_flags = []
    for r in records:
        for fl in r.get("ocr_flags", []):
            all_ocr_flags.append({"doc_id": r["canonical_id"], **fl})

    patent_index = {
        "schema_version": "1.0.0",
        "generated_at_utc": case_brief["generated_at_utc"],
        "case_id": case_brief["case_id"],
        "input_dir": str(input_dir),
        "stats": {
            "total_records": len(records),
            "patent_count": sum(1 for r in records if r["record_type"] == "patent"),
            "npl_count": sum(1 for r in records if r["record_type"] == "npl"),
            "observed_family_count": len(families),
            "total_claims_indexed": sum(len(r["claims"]) for r in records),
            "source_conflict_count": len(conflicts),
            "ocr_flag_count": len(all_ocr_flags),
            "skipped_file_count": len(skipped),
        },
        "doc_to_observed_family": doc_to_fam,
        "observed_families": families,
        "source_field_conflicts": conflicts,
        "ocr_boundary_flags": all_ocr_flags,
        "skipped_files": skipped,
        "records": records,
    }

    index_path = work_dir / "patent_index.json"
    brief_path = work_dir / "case_brief.json"
    with open(index_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(patent_index, indent=2, ensure_ascii=False) + "\n")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(case_brief, indent=2, ensure_ascii=False) + "\n")

    print(
        f"[OK] Intake complete: case_id={case_brief['case_id']} | "
        f"patents={patent_index['stats']['patent_count']} | npl={patent_index['stats']['npl_count']} | "
        f"observed_families={len(families)} | claims={patent_index['stats']['total_claims_indexed']} | "
        f"ocr_flags={len(all_ocr_flags)} | conflicts={len(conflicts)}"
    )
    print(f"[OUT] {index_path}")
    print(f"[OUT] {brief_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
