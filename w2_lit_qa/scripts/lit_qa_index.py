#!/usr/bin/env python3
"""Script 1: Multi-format scientific literature parser & passage indexer for w2_lit_qa.

Reads /input/case.json, /input/task.md, and all supplied source files under /input/
(.pdf, .tex, .md, .txt, .xml/JATS, .json, .csv, .tsv, .docx). Produces:
  1) /app/work/qa_index.json  - searchable passage/table/caption/equation index with stable locators
  2) /app/work/case_brief.json - compact case & corpus overview for low-turn agent planning

Zero required third-party dependencies (Python 3.8+ stdlib baseline).
Optional accelerators (auto-detected with graceful fallback):
  - PyMuPDF (fitz), pdfplumber, pypdf / PyPDF2, pdftotext (CLI), pdftoppm + tesseract (OCR fallback)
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
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Quality / garble detection & text utilities
# ---------------------------------------------------------------------------

RE_CID = re.compile(r"\(cid:\d+\)|cid:\d+", re.IGNORECASE)
RE_TABLE_ID = re.compile(r"\b(?:Table|Tab\.?)\s*(\d+[A-Za-z]?)\b", re.IGNORECASE)
RE_FIG_ID = re.compile(r"\b(?:Figure|Fig\.?)\s*(\d+[A-Za-z]?)\b", re.IGNORECASE)
RE_EQ_ID = re.compile(r"\b(?:Equation|Eq\.?)\s*\(?(\d+[A-Za-z]?)\)?", re.IGNORECASE)
RE_SEC_REF = re.compile(r"\b(?:Section|Sec\.?)\s*(\d+(?:\.\d+)*)\b", re.IGNORECASE)
RE_ZH_TABLE = re.compile(r"表\s*(\d+[A-Za-z]?)")
RE_ZH_FIG = re.compile(r"图\s*(\d+[A-Za-z]?)")
RE_SENT_SPLIT = re.compile(
    r"(?<=[.!?。！？])\s+(?=[A-Z0-9\"'(\[\u4e00-\u9fff])|(?<=[。！？])(?=\S)"
)
RE_INLINE_PID = re.compile(r"^\[([A-Za-z][A-Za-z0-9_.\-]{0,20})\]\s+(.*)$")
RE_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
RE_NUM_HEADING = re.compile(
    r"^(?:(\d+(?:\.\d+)*)\.?\s+)?(Abstract|Introduction|Background|Related Work|"
    r"Materials?\s+and\s+Methods?|Experimental(?:\s+Section|\s+Methods?)?|Methods?|"
    r"Methodology|Results?(?:\s+and\s+Discussion)?|Discussion|Conclusions?|"
    r"Limitations?|Acknowledgments?|Acknowledgements?|References|Appendix|"
    r"Supplementary(?:\s+Information)?)\s*$",
    re.IGNORECASE,
)


def normalize_ws(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def assess_text_quality(text: str, garble_threshold: float = 0.08) -> Tuple[bool, float, List[str]]:
    """Detect CID tokens, U+FFFD replacement chars, Private Use Area glyphs, and control noise."""
    flags: List[str] = []
    if not text or not text.strip():
        return False, 1.0, ["empty_text"]

    cid_matches = RE_CID.findall(text)
    cid_chars = sum(len(m) for m in cid_matches)
    if cid_matches:
        flags.append("cid_tokens")

    non_ws = [ch for ch in text if not ch.isspace()]
    total = max(len(non_ws), 1)
    bad_count = 0
    has_fffd = False
    has_pua = False
    has_ctrl = False
    for ch in non_ws:
        cp = ord(ch)
        if cp == 0xFFFD:
            bad_count += 1
            has_fffd = True
        elif 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD:
            bad_count += 1
            has_pua = True
        elif cp < 0x20 or (0x7F <= cp <= 0x9F):
            bad_count += 1
            has_ctrl = True

    if has_fffd:
        flags.append("unicode_replacement_fffd")
    if has_pua:
        flags.append("private_use_area_glyphs")
    if has_ctrl:
        flags.append("control_characters")

    ratio = round(min(1.0, (bad_count + cid_chars) / float(total)), 4)
    readable = ratio < garble_threshold
    if not readable:
        flags.append("garble_above_threshold")
    return readable, ratio, flags


def split_sentences(text: str, paragraph_id: str, base_offset: int = 0) -> List[Dict[str, Any]]:
    """Split a passage into stable sentence locators with character spans."""
    if not text:
        return []
    parts = [p.strip() for p in RE_SENT_SPLIT.split(text) if p and p.strip()]
    if not parts:
        parts = [text.strip()]
    out: List[Dict[str, Any]] = []
    cursor = 0
    for idx, sent in enumerate(parts, start=1):
        pos = text.find(sent, cursor)
        if pos < 0:
            pos = cursor
        end = pos + len(sent)
        cursor = end
        out.append(
            {
                "sentence_id": f"{paragraph_id}.S{idx}",
                "text": sent,
                "char_span": [base_offset + pos, base_offset + end],
            }
        )
    return out


def extract_anchors_and_refs(text: str) -> Dict[str, Any]:
    """Detect table/figure/equation labels and outgoing cross-references."""
    table_ids = sorted({f"Table {m}" for m in RE_TABLE_ID.findall(text)} | {f"Table {m}" for m in RE_ZH_TABLE.findall(text)})
    fig_ids = sorted({f"Fig. {m}" for m in RE_FIG_ID.findall(text)} | {f"Fig. {m}" for m in RE_ZH_FIG.findall(text)})
    eq_ids = sorted({f"Eq. ({m})" for m in RE_EQ_ID.findall(text)})
    sec_refs = sorted({f"Section {m}" for m in RE_SEC_REF.findall(text)})

    primary_table: Optional[str] = None
    primary_fig: Optional[str] = None
    head = text[:120]
    m_t = re.match(r"^(?:Table|Tab\.?)\s*(\d+[A-Za-z]?)\b", head, re.IGNORECASE)
    if m_t:
        primary_table = f"Table {m_t.group(1)}"
    m_f = re.match(r"^(?:Figure|Fig\.?)\s*(\d+[A-Za-z]?)\b", head, re.IGNORECASE)
    if m_f:
        primary_fig = f"Fig. {m_f.group(1)}"

    cross_refs = sorted(set(table_ids + fig_ids + eq_ids + sec_refs))
    return {
        "primary_table": primary_table,
        "primary_fig": primary_fig,
        "table_mentions": table_ids,
        "figure_mentions": fig_ids,
        "equation_ids": eq_ids,
        "cross_refs": cross_refs,
    }


def make_passage(
    *,
    uid: str,
    source_id: str,
    source_file: str,
    source_type: str,
    source_is_pdf: bool,
    section_id: str,
    section_title: str,
    paragraph_id: str,
    kind: str,
    text: str,
    char_span: List[int],
    garble_threshold: float,
    page: Optional[int] = None,
    table_id: Optional[str] = None,
    figure_id: Optional[str] = None,
    extra_flags: Optional[List[str]] = None,
    extraction_method: str = "direct",
) -> Dict[str, Any]:
    cleaned = normalize_ws(text)
    readable, garble_ratio, qflags = assess_text_quality(cleaned, garble_threshold)
    if extra_flags:
        for fl in extra_flags:
            if fl not in qflags:
                qflags.append(fl)
    if "scanned_no_ocr" in qflags or "unreadable_scanned" in qflags:
        readable = False

    anchors = extract_anchors_and_refs(cleaned)
    final_table_id = table_id or anchors["primary_table"]
    final_fig_id = figure_id or anchors["primary_fig"]

    final_kind = kind
    if final_kind == "body":
        if final_table_id and (cleaned.lower().startswith("table") or "|" in cleaned):
            final_kind = "table"
        elif final_fig_id and cleaned.lower().startswith(("fig", "figure")):
            final_kind = "caption"

    rec: Dict[str, Any] = {
        "uid": uid,
        "source_id": source_id,
        "source_file": source_file,
        "source_type": source_type,
        "source_is_pdf": bool(source_is_pdf),
        "section_id": section_id or "S0",
        "section_title": section_title or "General",
        "paragraph_id": str(paragraph_id),
        "kind": final_kind,
        "text": cleaned,
        "char_span": char_span,
        "sentences": split_sentences(cleaned, str(paragraph_id), char_span[0]),
        "readable": readable,
        "garble_ratio": garble_ratio,
        "quality_flags": qflags,
        "extraction_method": extraction_method,
        "cross_refs": anchors["cross_refs"],
    }
    # IMPORTANT: Only attach `page` for genuine PDF sources or explicit source page metadata.
    if page is not None and (source_is_pdf or isinstance(page, int)):
        rec["page"] = int(page)
    if final_table_id:
        rec["table_id"] = final_table_id
    if final_fig_id:
        rec["figure_id"] = final_fig_id
    if anchors["equation_ids"]:
        rec["equation_ids"] = anchors["equation_ids"]
    return rec


# ---------------------------------------------------------------------------
# PDF extraction with column-aware ordering & OCR fallback
# ---------------------------------------------------------------------------

def _sort_blocks_column_aware(
    blocks: List[Tuple[float, float, float, float, str]],
    page_width: float,
) -> List[str]:
    """Order PDF text blocks respecting two-column academic paper layouts.

    Full-width blocks (headers, titles, abstract spanning center) separate bands;
    within a two-column band, left column is read top-to-bottom before right column.
    """
    if not blocks:
        return []
    mid = page_width * 0.5
    margin = page_width * 0.06

    # Classify blocks as full-width, left, or right.
    tagged = []
    left_cnt = 0
    right_cnt = 0
    for x0, y0, x1, y1, txt in blocks:
        t = normalize_ws(txt)
        if not t:
            continue
        width = x1 - x0
        if width > page_width * 0.58 or (x0 < mid - margin and x1 > mid + margin):
            col = "full"
        elif (x0 + x1) * 0.5 < mid:
            col = "left"
            left_cnt += 1
        else:
            col = "right"
            right_cnt += 1
        tagged.append((y0, x0, y1, x1, col, t))

    # If single-column page, simple top-to-bottom sort.
    if left_cnt < 2 or right_cnt < 2:
        tagged.sort(key=lambda b: (round(b[0], 1), round(b[1], 1)))
        return [b[5] for b in tagged]

    # Segment vertically by full-width separator blocks.
    fulls = sorted([b for b in tagged if b[4] == "full"], key=lambda b: b[0])
    cols = [b for b in tagged if b[4] != "full"]

    ordered: List[str] = []
    prev_y = -1e9
    for fb in fulls:
        band_left = sorted(
            [b for b in cols if prev_y <= b[0] < fb[0] and b[4] == "left"],
            key=lambda b: (round(b[0], 1), round(b[1], 1)),
        )
        band_right = sorted(
            [b for b in cols if prev_y <= b[0] < fb[0] and b[4] == "right"],
            key=lambda b: (round(b[0], 1), round(b[1], 1)),
        )
        ordered.extend([b[5] for b in band_left])
        ordered.extend([b[5] for b in band_right])
        ordered.append(fb[5])
        prev_y = fb[0]

    tail_left = sorted(
        [b for b in cols if b[0] >= prev_y and b[4] == "left"],
        key=lambda b: (round(b[0], 1), round(b[1], 1)),
    )
    tail_right = sorted(
        [b for b in cols if b[0] >= prev_y and b[4] == "right"],
        key=lambda b: (round(b[0], 1), round(b[1], 1)),
    )
    ordered.extend([b[5] for b in tail_left])
    ordered.extend([b[5] for b in tail_right])
    return ordered


def _ocr_pdf_page(pdf_path: str, page_num: int) -> Optional[str]:
    """Optional pdftoppm + tesseract OCR fallback for a single scanned PDF page."""
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not pdftoppm or not tesseract:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="lit_qa_ocr_") as td:
            out_prefix = os.path.join(td, "page")
            r1 = subprocess.run(
                [pdftoppm, "-png", "-r", "200", "-f", str(page_num), "-l", str(page_num), pdf_path, out_prefix],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=45,
                check=False,
            )
            if r1.returncode != 0:
                return None
            imgs = sorted(Path(td).glob("page*.png"))
            if not imgs:
                return None
            r2 = subprocess.run(
                [tesseract, str(imgs[0]), "stdout"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
            if r2.returncode != 0:
                return None
            txt = r2.stdout.decode("utf-8", errors="replace")
            return normalize_ws(txt) if txt.strip() else None
    except Exception:
        return None


def _stdlib_raw_pdf_pages(pdf_path: str) -> List[List[str]]:
    """Minimal pure-stdlib PDF text fallback for uncompressed or FlateDecode text streams."""
    raw = Path(pdf_path).read_bytes()
    streams: List[bytes] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
        blob = m.group(1)
        try:
            streams.append(zlib.decompress(blob))
        except Exception:
            streams.append(blob)

    pages: List[List[str]] = []
    for st in streams:
        if b"BT" not in st or b"ET" not in st:
            continue
        chunks: List[str] = []
        for bt in re.findall(rb"BT(.*?)ET", st, re.S):
            # Literal strings inside (...) Tj or [...] TJ
            lits = re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", bt)
            if lits:
                decoded = []
                for lit in lits:
                    s = lit.decode("latin-1", errors="replace")
                    s = s.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
                    decoded.append(s)
                line = "".join(decoded).strip()
                if line:
                    chunks.append(line)
        if chunks:
            pages.append(["\n".join(chunks)])
    if not pages:
        # At least detect page count from /Type /Page tokens so scanned PDFs are recorded accurately.
        pg_cnt = len(re.findall(rb"/Type\s*/Page\b(?!s)", raw))
        pages = [[] for _ in range(max(pg_cnt, 1))]
    return pages


def parse_pdf_file(
    pdf_path: str,
    source_id: str,
    rel_file: str,
    garble_threshold: float,
    enable_ocr: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract column-aware passages from a PDF with garble detection and optional OCR fallback."""
    backend = "none"
    pages_blocks: List[List[str]] = []

    # 1) PyMuPDF (pymupdf / fitz)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore

        doc = fitz.open(pdf_path)
        for pg in doc:
            pw = float(pg.rect.width) if pg.rect else 612.0
            raw_blocks = pg.get_text("blocks") or []
            text_blocks = [
                (float(b[0]), float(b[1]), float(b[2]), float(b[3]), str(b[4]))
                for b in raw_blocks
                if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()
            ]
            pages_blocks.append(_sort_blocks_column_aware(text_blocks, pw))
        doc.close()
        backend = "pymupdf"
    except Exception:
        pass

    # 2) pdfplumber
    if backend == "none":
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(pdf_path) as pdf:
                for pg in pdf.pages:
                    txt = pg.extract_text() or ""
                    blocks = [b.strip() for b in re.split(r"\n\s*\n", txt) if b.strip()]
                    for tbl in pg.extract_tables() or []:
                        rows = [" | ".join((c or "").strip() for c in r) for r in tbl if any(r)]
                        if rows:
                            blocks.append("\n".join(rows))
                    pages_blocks.append(blocks)
            backend = "pdfplumber"
        except Exception:
            pass

    # 3) pypdf / PyPDF2
    if backend == "none":
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(pdf_path)
                for pg in reader.pages:
                    txt = pg.extract_text() or ""
                    blocks = [b.strip() for b in re.split(r"\n\s*\n", txt) if b.strip()]
                    pages_blocks.append(blocks)
                backend = mod_name
                break
            except Exception:
                continue

    # 4) pdftotext CLI
    if backend == "none" and shutil.which("pdftotext"):
        try:
            res = subprocess.run(
                ["pdftotext", pdf_path, "-"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
            if res.returncode == 0:
                raw_txt = res.stdout.decode("utf-8", errors="replace")
                raw_pages = raw_txt.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                for pt in raw_pages:
                    blocks = [b.strip() for b in re.split(r"\n\s*\n", pt) if b.strip()]
                    pages_blocks.append(blocks)
                backend = "pdftotext"
        except Exception:
            pass

    # 5) Pure stdlib fallback
    if backend == "none":
        pages_blocks = _stdlib_raw_pdf_pages(pdf_path)
        backend = "stdlib_pdf_fallback"

    passages: List[Dict[str, Any]] = []
    cur_sec_id = "S0"
    cur_sec_title = "Preamble"
    sec_counter = 0
    char_cursor = 0
    ocr_pages: List[int] = []

    for pg_idx, blocks in enumerate(pages_blocks, start=1):
        joined_page = "\n".join(blocks).strip()
        pg_readable, pg_garble, _ = assess_text_quality(joined_page, garble_threshold)
        needs_ocr = (len(joined_page) < 25) or (not pg_readable)
        extraction_method = backend
        extra_flags: List[str] = []

        if needs_ocr and enable_ocr:
            ocr_txt = _ocr_pdf_page(pdf_path, pg_idx)
            if ocr_txt and len(ocr_txt) >= 25:
                ocr_ok, _, _ = assess_text_quality(ocr_txt, garble_threshold)
                if ocr_ok:
                    blocks = [b.strip() for b in re.split(r"\n\s*\n", ocr_txt) if b.strip()]
                    extraction_method = "ocr_tesseract"
                    extra_flags.append("ocr_tesseract")
                    ocr_pages.append(pg_idx)
                    needs_ocr = False

        if not blocks or (len(joined_page) < 25 and needs_ocr):
            placeholder = joined_page or f"[UNREADABLE] Page {pg_idx} contains no extractable text layer (scanned image or unsupported encoding)."
            pid = f"p{pg_idx}_b01"
            rec = make_passage(
                uid=f"{source_id}::{pid}",
                source_id=source_id,
                source_file=rel_file,
                source_type="pdf",
                source_is_pdf=True,
                page=pg_idx,
                section_id=cur_sec_id,
                section_title=cur_sec_title,
                paragraph_id=pid,
                kind="body",
                text=placeholder,
                char_span=[char_cursor, char_cursor + len(placeholder)],
                garble_threshold=garble_threshold,
                extra_flags=["scanned_no_ocr", "unreadable_scanned"],
                extraction_method=extraction_method,
            )
            char_cursor += len(placeholder) + 2
            passages.append(rec)
            continue

        b_num = 0
        for blk in blocks:
            b_clean = normalize_ws(blk)
            if not b_clean:
                continue
            # Check if block is a standalone section heading.
            first_line = b_clean.splitlines()[0].strip()
            m_h = RE_NUM_HEADING.match(first_line)
            if m_h and len(b_clean) < 120:
                sec_counter += 1
                cur_sec_id = f"S{m_h.group(1)}" if m_h.group(1) else f"S{sec_counter}"
                cur_sec_title = first_line
                if len(b_clean.splitlines()) == 1:
                    continue

            b_num += 1
            pid = f"p{pg_idx}_b{b_num:02d}"
            kind = "abstract" if "abstract" in cur_sec_title.lower() else (
                "reference" if "reference" in cur_sec_title.lower() else "body"
            )
            rec = make_passage(
                uid=f"{source_id}::{pid}",
                source_id=source_id,
                source_file=rel_file,
                source_type="pdf",
                source_is_pdf=True,
                page=pg_idx,
                section_id=cur_sec_id,
                section_title=cur_sec_title,
                paragraph_id=pid,
                kind=kind,
                text=b_clean,
                char_span=[char_cursor, char_cursor + len(b_clean)],
                garble_threshold=garble_threshold,
                extra_flags=extra_flags,
                extraction_method=extraction_method,
            )
            char_cursor += len(b_clean) + 2
            passages.append(rec)

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": "pdf",
        "source_is_pdf": True,
        "extraction_backend": backend,
        "page_count": len(pages_blocks),
        "ocr_pages": ocr_pages,
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


# ---------------------------------------------------------------------------
# Non-PDF parsers (JATS XML, LaTeX, Markdown, TXT, CSV/TSV, DOCX, JSON)
# ---------------------------------------------------------------------------

def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _elem_text(elem: ET.Element) -> str:
    return normalize_ws(" ".join(t.strip() for t in elem.itertext() if t and t.strip()))


def parse_jats_xml_file(
    xml_path: str, source_id: str, rel_file: str, garble_threshold: float
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Parse JATS / generic scientific XML preserving section, paragraph, table, and figure IDs."""
    tree = ET.parse(xml_path)
    root = tree.getroot()
    passages: List[Dict[str, Any]] = []
    char_cursor = 0
    p_seq = 0
    sec_seq = 0

    def add_p(sec_id: str, sec_title: str, pid: str, kind: str, txt: str, table_id: Optional[str] = None, figure_id: Optional[str] = None) -> None:
        nonlocal char_cursor
        if not txt:
            return
        rec = make_passage(
            uid=f"{source_id}::{pid}",
            source_id=source_id,
            source_file=rel_file,
            source_type="jats_xml",
            source_is_pdf=False,
            section_id=sec_id,
            section_title=sec_title,
            paragraph_id=pid,
            kind=kind,
            text=txt,
            char_span=[char_cursor, char_cursor + len(txt)],
            garble_threshold=garble_threshold,
            table_id=table_id,
            figure_id=figure_id,
            extraction_method="xml_etree",
        )
        char_cursor += len(txt) + 2
        passages.append(rec)

    # Abstract
    for abs_el in root.iter():
        if _strip_ns(abs_el.tag) == "abstract":
            ps = [c for c in abs_el if _strip_ns(c.tag) == "p"]
            if ps:
                for p in ps:
                    p_seq += 1
                    pid = p.attrib.get("id") or f"ABS-P{p_seq:02d}"
                    add_p("S0", "Abstract", pid, "abstract", _elem_text(p))
            else:
                p_seq += 1
                add_p("S0", "Abstract", f"ABS-P{p_seq:02d}", "abstract", _elem_text(abs_el))

    def walk_sec(el: ET.Element, cur_sid: str, cur_stitle: str) -> None:
        nonlocal p_seq, sec_seq
        tag = _strip_ns(el.tag)
        if tag == "sec":
            sec_seq += 1
            sid = el.attrib.get("id") or f"S{sec_seq}"
            stitle = cur_stitle
            for ch in el:
                if _strip_ns(ch.tag) == "title":
                    stitle = _elem_text(ch) or sid
                    break
            for ch in el:
                walk_sec(ch, sid, stitle)
            return

        if tag == "p":
            p_seq += 1
            pid = el.attrib.get("id") or f"P{p_seq:03d}"
            add_p(cur_sid, cur_stitle, pid, "body", _elem_text(el))
        elif tag == "table-wrap":
            p_seq += 1
            tid = el.attrib.get("id") or f"Table {p_seq}"
            label = ""
            caption = ""
            rows_txt: List[str] = []
            for ch in el.iter():
                ct = _strip_ns(ch.tag)
                if ct == "label" and not label:
                    label = _elem_text(ch)
                elif ct == "caption" and not caption:
                    caption = _elem_text(ch)
                elif ct == "tr":
                    cells = [_elem_text(td) for td in ch if _strip_ns(td.tag) in ("th", "td")]
                    if any(cells):
                        rows_txt.append(" | ".join(cells))
            t_label = label or tid
            full_txt = "\n".join([x for x in [f"{t_label}: {caption}".strip(": "), *rows_txt] if x])
            pid = el.attrib.get("id") or f"T{p_seq:03d}"
            add_p(cur_sid, cur_stitle, pid, "table", full_txt, table_id=t_label)
        elif tag == "fig":
            p_seq += 1
            fid = el.attrib.get("id") or f"Fig. {p_seq}"
            label = ""
            caption = ""
            for ch in el.iter():
                ct = _strip_ns(ch.tag)
                if ct == "label" and not label:
                    label = _elem_text(ch)
                elif ct == "caption" and not caption:
                    caption = _elem_text(ch)
            f_label = label or fid
            full_txt = f"{f_label}: {caption}".strip(": ")
            pid = el.attrib.get("id") or f"F{p_seq:03d}"
            add_p(cur_sid, cur_stitle, pid, "caption", full_txt, figure_id=f_label)
        elif tag == "ref":
            p_seq += 1
            pid = el.attrib.get("id") or f"REF{p_seq:03d}"
            add_p("S_REF", "References", pid, "reference", _elem_text(el))
        else:
            for ch in el:
                if _strip_ns(ch.tag) != "abstract":
                    walk_sec(ch, cur_sid, cur_stitle)

    body_found = False
    for el in root.iter():
        if _strip_ns(el.tag) in ("body", "ref-list"):
            body_found = True
            walk_sec(el, "S1", "Body" if _strip_ns(el.tag) == "body" else "References")
    if not body_found:
        walk_sec(root, "S1", "Document")

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": "jats_xml",
        "source_is_pdf": False,
        "extraction_backend": "xml_etree",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


def parse_latex_file(
    tex_path: str, source_id: str, rel_file: str, garble_threshold: float
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    raw = Path(tex_path).read_text(encoding="utf-8", errors="replace")
    # Remove LaTeX comments (unescaped %)
    lines = [re.sub(r"(?<!\\)%.*$", "", ln) for ln in raw.splitlines()]
    text = "\n".join(lines)
    m_doc = re.search(r"\\begin\{document\}(.*)\\end\{document\}", text, re.S)
    if m_doc:
        text = m_doc.group(1)

    passages: List[Dict[str, Any]] = []
    cur_sid = "S0"
    cur_stitle = "Preamble"
    sec_num = 0
    p_seq = 0
    char_cursor = 0

    # Split into structural chunks by sections or blank lines
    tokens = re.split(
        r"(\\(?:sub)*section\*?\{[^}]+\}|\\begin\{(?:abstract|table\*?|figure\*?|equation\*?|align\*?)\}.*?\\end\{(?:abstract|table\*?|figure\*?|equation\*?|align\*?)\})",
        text,
        flags=re.S,
    )
    for tok in tokens:
        t = tok.strip()
        if not t:
            continue
        m_sec = re.match(r"^\\((?:sub)*section)\*?\{([^}]+)\}$", t)
        if m_sec:
            sec_num += 1
            cur_sid = f"S{sec_num}"
            cur_stitle = normalize_ws(m_sec.group(2))
            continue

        m_env = re.match(r"^\\begin\{(abstract|table\*?|figure\*?|equation\*?|align\*?)\}(.*)\\end\{\1\}$", t, re.S)
        if m_env:
            env_name = m_env.group(1).rstrip("*")
            body = normalize_ws(m_env.group(2))
            p_seq += 1
            kind = {"abstract": "abstract", "table": "table", "figure": "caption", "equation": "equation", "align": "equation"}[env_name]
            pid = f"TEX-{env_name[:3].upper()}{p_seq:03d}"
            sid = "S0" if env_name == "abstract" else cur_sid
            stitle = "Abstract" if env_name == "abstract" else cur_stitle
            passages.append(
                make_passage(
                    uid=f"{source_id}::{pid}",
                    source_id=source_id,
                    source_file=rel_file,
                    source_type="latex",
                    source_is_pdf=False,
                    section_id=sid,
                    section_title=stitle,
                    paragraph_id=pid,
                    kind=kind,
                    text=body,
                    char_span=[char_cursor, char_cursor + len(body)],
                    garble_threshold=garble_threshold,
                    extraction_method="stdlib_latex",
                )
            )
            char_cursor += len(body) + 2
            continue

        for para in re.split(r"\n\s*\n", t):
            p_clean = normalize_ws(para)
            if not p_clean or p_clean.startswith("\\maketitle"):
                continue
            p_seq += 1
            pid = f"P{p_seq:03d}"
            passages.append(
                make_passage(
                    uid=f"{source_id}::{pid}",
                    source_id=source_id,
                    source_file=rel_file,
                    source_type="latex",
                    source_is_pdf=False,
                    section_id=cur_sid,
                    section_title=cur_stitle,
                    paragraph_id=pid,
                    kind="body",
                    text=p_clean,
                    char_span=[char_cursor, char_cursor + len(p_clean)],
                    garble_threshold=garble_threshold,
                    extraction_method="stdlib_latex",
                )
            )
            char_cursor += len(p_clean) + 2

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": "latex",
        "source_is_pdf": False,
        "extraction_backend": "stdlib_latex",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


def parse_markdown_or_text_file(
    file_path: str, source_id: str, rel_file: str, source_type: str, garble_threshold: float
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    raw = Path(file_path).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    passages: List[Dict[str, Any]] = []
    cur_sid = "S0"
    cur_stitle = "Document"
    sec_num = 0
    p_seq = 0
    char_cursor = 0

    blocks: List[str] = []
    buf: List[str] = []
    for ln in raw.splitlines():
        m_md = RE_MD_HEADING.match(ln)
        m_nh = RE_NUM_HEADING.match(ln.strip()) if not m_md else None
        if m_md or m_nh:
            if buf:
                blocks.append("\n".join(buf))
                buf = []
            blocks.append(f"@@HEADING@@{ln.strip()}")
        elif not ln.strip():
            if buf:
                blocks.append("\n".join(buf))
                buf = []
        else:
            buf.append(ln)
    if buf:
        blocks.append("\n".join(buf))

    for blk in blocks:
        if blk.startswith("@@HEADING@@"):
            hd = blk[len("@@HEADING@@"):].lstrip("#").strip()
            sec_num += 1
            cur_sid = f"S{sec_num}"
            cur_stitle = hd
            continue

        txt = normalize_ws(blk)
        if not txt:
            continue
        p_seq += 1
        pid = f"P{p_seq:03d}"
        m_pid = RE_INLINE_PID.match(txt)
        if m_pid:
            pid = m_pid.group(1)
            txt = m_pid.group(2).strip()

        is_md_table = "|" in txt and bool(re.search(r"\n\|?[\s:\-]+\|", txt))
        kind = (
            "table"
            if is_md_table
            else ("abstract" if "abstract" in cur_stitle.lower() else ("reference" if "reference" in cur_stitle.lower() else "body"))
        )
        passages.append(
            make_passage(
                uid=f"{source_id}::{pid}",
                source_id=source_id,
                source_file=rel_file,
                source_type=source_type,
                source_is_pdf=False,
                section_id=cur_sid,
                section_title=cur_stitle,
                paragraph_id=pid,
                kind=kind,
                text=txt,
                char_span=[char_cursor, char_cursor + len(txt)],
                garble_threshold=garble_threshold,
                extraction_method=f"stdlib_{source_type}",
            )
        )
        char_cursor += len(txt) + 2

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": source_type,
        "source_is_pdf": False,
        "extraction_backend": f"stdlib_{source_type}",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


def parse_csv_tsv_file(
    file_path: str, source_id: str, rel_file: str, delimiter: str, garble_threshold: float
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    raw = Path(file_path).read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
    passages: List[Dict[str, Any]] = []
    table_id = Path(file_path).stem
    char_cursor = 0
    if not rows:
        return passages, {
            "source_id": source_id,
            "source_file": rel_file,
            "source_type": "tsv" if delimiter == "\t" else "csv",
            "source_is_pdf": False,
            "extraction_backend": "stdlib_csv",
            "passage_count": 0,
            "unreadable_count": 0,
        }

    header = rows[0]
    header_line = " | ".join(h.strip() for h in header)
    chunk_size = 12
    data_rows = rows[1:] if len(rows) > 1 else rows
    for c_idx in range(0, max(len(data_rows), 1), chunk_size):
        chunk = data_rows[c_idx : c_idx + chunk_size]
        lines = [header_line] + [" | ".join(col.strip() for col in r) for r in chunk if any(r)]
        txt = "\n".join(lines)
        pid = f"{table_id}_R{c_idx + 1:03d}"
        passages.append(
            make_passage(
                uid=f"{source_id}::{pid}",
                source_id=source_id,
                source_file=rel_file,
                source_type="tsv" if delimiter == "\t" else "csv",
                source_is_pdf=False,
                section_id="S_TABLE",
                section_title=f"Table {table_id}",
                paragraph_id=pid,
                kind="table",
                text=txt,
                char_span=[char_cursor, char_cursor + len(txt)],
                garble_threshold=garble_threshold,
                table_id=table_id,
                extraction_method="stdlib_csv",
            )
        )
        char_cursor += len(txt) + 2

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": "tsv" if delimiter == "\t" else "csv",
        "source_is_pdf": False,
        "extraction_backend": "stdlib_csv",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


def parse_docx_file(
    docx_path: str, source_id: str, rel_file: str, garble_threshold: float
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Zero-dependency DOCX extractor via stdlib zipfile + XML parsing."""
    passages: List[Dict[str, Any]] = []
    cur_sid = "S0"
    cur_stitle = "Document"
    sec_num = 0
    p_seq = 0
    char_cursor = 0

    with zipfile.ZipFile(docx_path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = None
    for ch in root:
        if _strip_ns(ch.tag) == "body":
            body = ch
            break
    if body is None:
        body = root

    for el in body:
        tag = _strip_ns(el.tag)
        if tag == "p":
            txt = normalize_ws("".join(t.text or "" for t in el.iter() if _strip_ns(t.tag) == "t"))
            if not txt:
                continue
            is_heading = False
            for ps in el.iter():
                if _strip_ns(ps.tag) == "pStyle":
                    val = next((v for k, v in ps.attrib.items() if k.endswith("val")), "")
                    if "heading" in val.lower() or "title" in val.lower():
                        is_heading = True
                        break
            if is_heading:
                sec_num += 1
                cur_sid = f"S{sec_num}"
                cur_stitle = txt
                continue
            p_seq += 1
            pid = f"P{p_seq:03d}"
            passages.append(
                make_passage(
                    uid=f"{source_id}::{pid}",
                    source_id=source_id,
                    source_file=rel_file,
                    source_type="docx",
                    source_is_pdf=False,
                    section_id=cur_sid,
                    section_title=cur_stitle,
                    paragraph_id=pid,
                    kind="abstract" if "abstract" in cur_stitle.lower() else "body",
                    text=txt,
                    char_span=[char_cursor, char_cursor + len(txt)],
                    garble_threshold=garble_threshold,
                    extraction_method="stdlib_docx_xml",
                )
            )
            char_cursor += len(txt) + 2
        elif tag == "tbl":
            rows_txt = []
            for tr in el:
                if _strip_ns(tr.tag) != "tr":
                    continue
                cells = []
                for tc in tr:
                    if _strip_ns(tc.tag) != "tc":
                        continue
                    ctext = normalize_ws("".join(t.text or "" for t in tc.iter() if _strip_ns(t.tag) == "t"))
                    cells.append(ctext)
                if any(cells):
                    rows_txt.append(" | ".join(cells))
            if rows_txt:
                p_seq += 1
                pid = f"T{p_seq:03d}"
                txt = "\n".join(rows_txt)
                passages.append(
                    make_passage(
                        uid=f"{source_id}::{pid}",
                        source_id=source_id,
                        source_file=rel_file,
                        source_type="docx",
                        source_is_pdf=False,
                        section_id=cur_sid,
                        section_title=cur_stitle,
                        paragraph_id=pid,
                        kind="table",
                        text=txt,
                        char_span=[char_cursor, char_cursor + len(txt)],
                        garble_threshold=garble_threshold,
                        table_id=f"Table {p_seq}",
                        extraction_method="stdlib_docx_xml",
                    )
                )
                char_cursor += len(txt) + 2

    meta = {
        "source_id": source_id,
        "source_file": rel_file,
        "source_type": "docx",
        "source_is_pdf": False,
        "extraction_backend": "stdlib_docx_xml",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta


# ---------------------------------------------------------------------------
# Structured case.json and task.md parsing
# ---------------------------------------------------------------------------

def _normalize_questions(raw_questions: Any, source_label: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not raw_questions:
        return out
    if isinstance(raw_questions, dict):
        for k, v in raw_questions.items():
            if isinstance(v, str):
                out.append({"question_id": str(k), "text": v.strip(), "source": source_label})
            elif isinstance(v, dict):
                qtxt = v.get("question") or v.get("text") or v.get("prompt") or v.get("content") or ""
                out.append(
                    {
                        "question_id": str(v.get("question_id") or v.get("id") or k),
                        "text": str(qtxt).strip(),
                        "source": source_label,
                    }
                )
        return out
    if isinstance(raw_questions, list):
        for idx, item in enumerate(raw_questions, start=1):
            if isinstance(item, str) and item.strip():
                out.append({"question_id": f"Q{idx}", "text": item.strip(), "source": source_label})
            elif isinstance(item, dict):
                qid = str(item.get("question_id") or item.get("id") or item.get("qid") or f"Q{idx}")
                qtxt = str(item.get("question") or item.get("text") or item.get("prompt") or item.get("content") or "").strip()
                if qtxt:
                    rec = {"question_id": qid, "text": qtxt, "source": source_label}
                    if isinstance(item.get("sub_questions"), list):
                        rec["sub_questions"] = item["sub_questions"]
                    out.append(rec)
    return out


def extract_questions_from_markdown(md_text: str, source_label: str) -> List[Dict[str, Any]]:
    """Fallback question parser from task.md when case.json lacks a questions array."""
    qs: List[Dict[str, Any]] = []
    # Match explicit Q1:/Q2: or numbered question lines under a Questions heading
    for m in re.finditer(r"(?m)^\s*(?:[-*]\s*)?(?:\*\*)?(Q\d+|问题\s*\d+)(?:\*\*)?[:：.\s]+(.+?)\s*$", md_text):
        qid = m.group(1).replace("问题", "Q").replace(" ", "")
        qtxt = m.group(2).strip()
        if len(qtxt) >= 6:
            qs.append({"question_id": qid, "text": qtxt, "source": source_label})
    if qs:
        return qs

    in_q_sec = False
    idx = 0
    for ln in md_text.splitlines():
        if re.match(r"^#{1,4}\s*.*(question|问题)", ln, re.IGNORECASE):
            in_q_sec = True
            continue
        if in_q_sec and re.match(r"^#{1,4}\s+", ln):
            in_q_sec = False
        if in_q_sec:
            m_num = re.match(r"^\s*(?:\d+[.)、]|[-*])\s+(.+?)\s*$", ln)
            if m_num and len(m_num.group(1)) >= 6:
                idx += 1
                qs.append({"question_id": f"Q{idx}", "text": m_num.group(1).strip(), "source": source_label})
    return qs


def parse_case_json_content(
    case_data: Dict[str, Any],
    rel_file: str,
    garble_threshold: float,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    """Extract embedded paper paragraphs, tables, figures, references, and metadata from case.json."""
    paper_obj = case_data.get("paper") if isinstance(case_data.get("paper"), dict) else {}

    case_id = str(case_data.get("case_id") or case_data.get("id") or "")
    paper_id = str(
        case_data.get("paper_id")
        or paper_obj.get("paper_id")
        or paper_obj.get("id")
        or case_data.get("document_id")
        or case_id
        or "PAPER_UNKNOWN"
    )
    material_version = str(
        case_data.get("material_version")
        or paper_obj.get("material_version")
        or case_data.get("version")
        or ""
    )
    title = str(case_data.get("paper_title") or case_data.get("title") or paper_obj.get("title") or "")

    passages: List[Dict[str, Any]] = []
    seen_pids = set()
    char_cursor = 0
    sec_index_map: Dict[str, str] = {}

    def resolve_sec_id(sec_id_val: Any, sec_title_val: str) -> str:
        if sec_id_val:
            return str(sec_id_val)
        key = sec_title_val.lower().strip() or "general"
        if key not in sec_index_map:
            if "abstract" in key:
                sec_index_map[key] = "S0"
            elif "reference" in key:
                sec_index_map[key] = "S_REF"
            else:
                sec_index_map[key] = f"S{len(sec_index_map) + 1}"
        return sec_index_map[key]

    def add_item(
        pid: str,
        sec_id: str,
        sec_title: str,
        kind: str,
        txt: str,
        page: Optional[int] = None,
        table_id: Optional[str] = None,
        figure_id: Optional[str] = None,
    ) -> None:
        nonlocal char_cursor
        if not txt or not str(txt).strip():
            return
        pid_str = str(pid)
        if pid_str in seen_pids:
            # Ensure uniqueness while preserving original prefix
            suffix = 2
            while f"{pid_str}_{suffix}" in seen_pids:
                suffix += 1
            pid_str = f"{pid_str}_{suffix}"
        seen_pids.add(pid_str)
        rec = make_passage(
            uid=f"{paper_id}::{pid_str}",
            source_id=paper_id,
            source_file=rel_file,
            source_type="case_json",
            source_is_pdf=False,
            page=page if isinstance(page, int) else None,
            section_id=sec_id,
            section_title=sec_title,
            paragraph_id=pid_str,
            kind=kind,
            text=str(txt),
            char_span=[char_cursor, char_cursor + len(str(txt))],
            garble_threshold=garble_threshold,
            table_id=table_id,
            figure_id=figure_id,
            extraction_method="case_json_direct",
        )
        char_cursor += len(str(txt)) + 2
        passages.append(rec)

    # 1) Direct paragraphs list (primary v3 Harbor case pack format)
    raw_paras = case_data.get("paragraphs") or paper_obj.get("paragraphs") or []
    if isinstance(raw_paras, list):
        for idx, item in enumerate(raw_paras, start=1):
            if isinstance(item, str):
                add_item(f"P{idx:03d}", "S1", "Body", "body", item)
            elif isinstance(item, dict):
                pid = str(item.get("paragraph_id") or item.get("id") or item.get("pid") or f"P{idx:03d}")
                stitle = str(item.get("section") or item.get("section_title") or item.get("heading") or "Body")
                sid = resolve_sec_id(item.get("section_id"), stitle)
                kind = str(item.get("kind") or item.get("type") or item.get("role") or "body").lower()
                if kind not in ("abstract", "body", "table", "caption", "equation", "reference", "metadata"):
                    kind = "abstract" if "abstract" in stitle.lower() else ("table" if "table" in kind else ("caption" if "fig" in kind or "caption" in kind else "body"))
                txt = str(item.get("text") or item.get("content") or item.get("body") or "")
                pg = item.get("page") if isinstance(item.get("page"), int) else None
                tid = item.get("table_id")
                fid = item.get("figure_id")
                add_item(pid, sid, stitle, kind, txt, page=pg, table_id=tid, figure_id=fid)

    # 2) Optional top-level abstract (if not already covered by paragraphs)
    abs_val = case_data.get("abstract") or paper_obj.get("abstract")
    if isinstance(abs_val, str) and abs_val.strip() and not any(p["kind"] == "abstract" for p in passages):
        add_item("ABS-01", "S0", "Abstract", "abstract", abs_val)

    # 3) Optional sections list
    raw_secs = case_data.get("sections") or paper_obj.get("sections") or []
    if isinstance(raw_secs, list):
        for s_idx, sec in enumerate(raw_secs, start=1):
            if not isinstance(sec, dict):
                continue
            stitle = str(sec.get("title") or sec.get("heading") or sec.get("name") or f"Section {s_idx}")
            sid = resolve_sec_id(sec.get("section_id") or sec.get("id"), stitle)
            sparas = sec.get("paragraphs")
            if isinstance(sparas, list):
                for p_idx, p in enumerate(sparas, start=1):
                    if isinstance(p, str):
                        add_item(f"{sid}-P{p_idx:02d}", sid, stitle, "body", p)
                    elif isinstance(p, dict):
                        pid = str(p.get("paragraph_id") or p.get("id") or f"{sid}-P{p_idx:02d}")
                        txt = str(p.get("text") or p.get("content") or "")
                        add_item(pid, sid, stitle, str(p.get("kind") or "body"), txt, page=p.get("page") if isinstance(p.get("page"), int) else None)
            elif isinstance(sec.get("text"), str) and sec["text"].strip():
                add_item(f"{sid}-P01", sid, stitle, "body", sec["text"])

    # 4) Optional tables list
    raw_tables = case_data.get("tables") or paper_obj.get("tables") or []
    if isinstance(raw_tables, list):
        for t_idx, tbl in enumerate(raw_tables, start=1):
            if isinstance(tbl, str):
                add_item(f"T{t_idx:02d}", "S_TABLES", "Tables", "table", tbl, table_id=f"Table {t_idx}")
            elif isinstance(tbl, dict):
                tid = str(tbl.get("table_id") or tbl.get("id") or f"Table {t_idx}")
                pid = str(tbl.get("paragraph_id") or tid)
                cap = str(tbl.get("caption") or tbl.get("title") or "")
                txt = str(tbl.get("text") or tbl.get("content") or "")
                if not txt and isinstance(tbl.get("rows"), list):
                    lines = []
                    if isinstance(tbl.get("headers"), list):
                        lines.append(" | ".join(str(x) for x in tbl["headers"]))
                    for r in tbl["rows"]:
                        if isinstance(r, list):
                            lines.append(" | ".join(str(x) for x in r))
                        elif isinstance(r, dict):
                            lines.append(" | ".join(f"{k}: {v}" for k, v in r.items()))
                    txt = "\n".join(lines)
                full_t = f"{tid}: {cap}\n{txt}".strip() if cap and cap not in txt else (f"{tid}\n{txt}".strip() if tid not in txt else txt)
                stitle = str(tbl.get("section") or "Tables")
                sid = resolve_sec_id(tbl.get("section_id"), stitle)
                add_item(pid, sid, stitle, "table", full_t, page=tbl.get("page") if isinstance(tbl.get("page"), int) else None, table_id=tid)

    # 5) Optional figures list
    raw_figs = case_data.get("figures") or paper_obj.get("figures") or []
    if isinstance(raw_figs, list):
        for f_idx, fig in enumerate(raw_figs, start=1):
            if isinstance(fig, str):
                add_item(f"F{f_idx:02d}", "S_FIGURES", "Figures", "caption", fig, figure_id=f"Fig. {f_idx}")
            elif isinstance(fig, dict):
                fid = str(fig.get("figure_id") or fig.get("id") or f"Fig. {f_idx}")
                pid = str(fig.get("paragraph_id") or fid)
                cap = str(fig.get("caption") or fig.get("text") or fig.get("description") or "")
                full_f = f"{fid}: {cap}".strip() if fid not in cap else cap
                stitle = str(fig.get("section") or "Figures")
                sid = resolve_sec_id(fig.get("section_id"), stitle)
                add_item(pid, sid, stitle, "caption", full_f, page=fig.get("page") if isinstance(fig.get("page"), int) else None, figure_id=fid)

    # 6) Optional references list
    raw_refs = case_data.get("references") or paper_obj.get("references") or []
    if isinstance(raw_refs, list):
        for r_idx, ref in enumerate(raw_refs, start=1):
            if isinstance(ref, str):
                add_item(f"REF{r_idx:03d}", "S_REF", "References", "reference", ref)
            elif isinstance(ref, dict):
                pid = str(ref.get("paragraph_id") or ref.get("ref_id") or ref.get("id") or f"REF{r_idx:03d}")
                txt = str(ref.get("text") or ref.get("citation") or json.dumps(ref, ensure_ascii=False))
                add_item(pid, "S_REF", "References", "reference", txt)

    # 7) Fallback full_text string
    full_text = case_data.get("full_text") or paper_obj.get("full_text") or paper_obj.get("text")
    if isinstance(full_text, str) and full_text.strip() and not passages:
        for idx, para in enumerate(re.split(r"\n\s*\n", full_text), start=1):
            if para.strip():
                add_item(f"P{idx:03d}", "S1", "Body", "body", para.strip())

    questions = _normalize_questions(case_data.get("questions"), rel_file)
    meta = {
        "case_id": case_id,
        "paper_id": paper_id,
        "material_version": material_version,
        "title": title,
        "task_description": str(case_data.get("task_description") or case_data.get("instructions") or case_data.get("task") or ""),
        "output_contract": case_data.get("output_contract") or {},
        "questions": questions,
    }
    source_meta = {
        "source_id": paper_id,
        "source_file": rel_file,
        "source_type": "case_json",
        "source_is_pdf": False,
        "extraction_backend": "case_json_direct",
        "passage_count": len(passages),
        "unreadable_count": sum(1 for p in passages if not p["readable"]),
    }
    return passages, meta, source_meta


# ---------------------------------------------------------------------------
# Main indexing pipeline
# ---------------------------------------------------------------------------

SUPPORTED_EXTS = {".pdf", ".tex", ".md", ".txt", ".xml", ".nxml", ".json", ".csv", ".tsv", ".docx"}


def index_source_file(
    path: Path,
    base_dir: Path,
    garble_threshold: float,
    enable_ocr: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    try:
        rel_file = path.relative_to(base_dir).as_posix()
    except ValueError:
        rel_file = path.name
    source_id = path.stem
    ext = path.suffix.lower()

    if ext == ".pdf":
        return parse_pdf_file(str(path), source_id, rel_file, garble_threshold, enable_ocr)
    if ext in (".xml", ".nxml"):
        return parse_jats_xml_file(str(path), source_id, rel_file, garble_threshold)
    if ext == ".tex":
        return parse_latex_file(str(path), source_id, rel_file, garble_threshold)
    if ext == ".md":
        return parse_markdown_or_text_file(str(path), source_id, rel_file, "markdown", garble_threshold)
    if ext == ".txt":
        return parse_markdown_or_text_file(str(path), source_id, rel_file, "text", garble_threshold)
    if ext == ".csv":
        return parse_csv_tsv_file(str(path), source_id, rel_file, ",", garble_threshold)
    if ext == ".tsv":
        return parse_csv_tsv_file(str(path), source_id, rel_file, "\t", garble_threshold)
    if ext == ".docx":
        return parse_docx_file(str(path), source_id, rel_file, garble_threshold)
    if ext == ".json":
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            passages, _, smeta = parse_case_json_content(data, rel_file, garble_threshold)
            smeta["source_type"] = "json"
            if not passages:
                txt = json.dumps(data, ensure_ascii=False, indent=2)
                passages = [
                    make_passage(
                        uid=f"{source_id}::JSON001",
                        source_id=source_id,
                        source_file=rel_file,
                        source_type="json",
                        source_is_pdf=False,
                        section_id="S1",
                        section_title="JSON Data",
                        paragraph_id="JSON001",
                        kind="body",
                        text=txt,
                        char_span=[0, len(txt)],
                        garble_threshold=garble_threshold,
                        extraction_method="stdlib_json",
                    )
                ]
                smeta["passage_count"] = 1
            return passages, smeta
        txt = json.dumps(data, ensure_ascii=False, indent=2)
        p = make_passage(
            uid=f"{source_id}::JSON001",
            source_id=source_id,
            source_file=rel_file,
            source_type="json",
            source_is_pdf=False,
            section_id="S1",
            section_title="JSON Data",
            paragraph_id="JSON001",
            kind="body",
            text=txt,
            char_span=[0, len(txt)],
            garble_threshold=garble_threshold,
            extraction_method="stdlib_json",
        )
        return [p], {
            "source_id": source_id,
            "source_file": rel_file,
            "source_type": "json",
            "source_is_pdf": False,
            "extraction_backend": "stdlib_json",
            "passage_count": 1,
            "unreadable_count": 0 if p["readable"] else 1,
        }
    raise ValueError(f"Unsupported extension: {ext}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build passage/table/caption index for scientific literature QA.")
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files")
    ap.add_argument("--case-json", default=None, help="Explicit path to case.json (overrides <input-dir>/case.json)")
    ap.add_argument("--task-md", default=None, help="Explicit path to task.md (overrides <input-dir>/task.md)")
    ap.add_argument("--source", action="append", default=[], help="Additional explicit source file(s) to index")
    ap.add_argument("--out-index", default="/app/work/qa_index.json", help="Output path for full searchable index JSON")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output path for compact case brief JSON")
    ap.add_argument("--no-ocr", action="store_true", help="Disable pdftoppm+tesseract OCR fallback for scanned PDF pages")
    ap.add_argument("--garble-threshold", type=float, default=0.08, help="Garble ratio threshold above which text is marked unreadable")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    case_path = Path(args.case_json) if args.case_json else (input_dir / "case.json")
    task_path = Path(args.task_md) if args.task_md else (input_dir / "task.md")

    all_passages: List[Dict[str, Any]] = []
    sources_summary: List[Dict[str, Any]] = []
    input_errors: List[Dict[str, Any]] = []

    case_meta: Dict[str, Any] = {
        "case_id": "",
        "paper_id": "",
        "material_version": "",
        "title": "",
        "task_description": "",
        "output_contract": {},
        "questions": [],
    }
    indexed_files = set()

    # 1) Read case.json if present
    if case_path.is_file():
        indexed_files.add(case_path.resolve())
        try:
            raw_case = case_path.read_text(encoding="utf-8")
            case_data = json.loads(raw_case)
            if not isinstance(case_data, dict):
                raise ValueError("case.json root must be a JSON object")
            rel_case = case_path.name
            try:
                rel_case = case_path.relative_to(input_dir).as_posix()
            except ValueError:
                pass
            c_passages, case_meta, c_smeta = parse_case_json_content(case_data, rel_case, args.garble_threshold)
            if c_passages:
                all_passages.extend(c_passages)
                sources_summary.append(c_smeta)
        except Exception as e:
            input_errors.append({"file": str(case_path), "stage": "parse_case_json", "error": str(e)})
    elif args.case_json:
        input_errors.append({"file": str(case_path), "stage": "locate_case_json", "error": "File not found"})

    # 2) Read task.md if present (for instructions & fallback questions)
    task_md_text = ""
    if task_path.is_file():
        indexed_files.add(task_path.resolve())
        try:
            task_md_text = task_path.read_text(encoding="utf-8", errors="replace")
            if not case_meta["task_description"]:
                case_meta["task_description"] = task_md_text[:1500].strip()
            if not case_meta["questions"]:
                case_meta["questions"] = extract_questions_from_markdown(task_md_text, task_path.name)
        except Exception as e:
            input_errors.append({"file": str(task_path), "stage": "read_task_md", "error": str(e)})

    # 3) Discover & index source files under input_dir and explicit --source args
    candidate_files: List[Path] = []
    for sp in args.source:
        p = Path(sp)
        if p.is_file():
            candidate_files.append(p)
        else:
            input_errors.append({"file": sp, "stage": "locate_source", "error": "Explicit --source file not found"})

    if input_dir.is_dir():
        for fp in sorted(input_dir.rglob("*")):
            if not fp.is_file():
                continue
            if fp.name.startswith("."):
                continue
            if fp.resolve() in indexed_files:
                continue
            if fp.suffix.lower() in SUPPORTED_EXTS:
                candidate_files.append(fp)

    seen_resolved = set()
    for fp in candidate_files:
        res_p = fp.resolve()
        if res_p in seen_resolved or res_p in indexed_files:
            continue
        seen_resolved.add(res_p)
        try:
            f_passages, f_meta = index_source_file(fp, input_dir, args.garble_threshold, enable_ocr=not args.no_ocr)
            all_passages.extend(f_passages)
            sources_summary.append(f_meta)
        except Exception as e:
            input_errors.append({"file": str(fp), "stage": "index_source", "error": str(e)})

    # Fallback paper_id if case.json did not specify one
    if not case_meta["paper_id"] and sources_summary:
        case_meta["paper_id"] = sources_summary[0]["source_id"]

    # Build section TOC, tables/figures list, unreadable spans, coverage baseline
    sections_order: List[str] = []
    sections_map: Dict[str, Dict[str, Any]] = {}
    tables_and_figures: List[Dict[str, Any]] = []
    unreadable_spans: List[Dict[str, Any]] = []

    for p in all_passages:
        skey = f"{p['section_id']}::{p['section_title']}"
        if skey not in sections_map:
            sections_order.append(skey)
            sections_map[skey] = {
                "section_id": p["section_id"],
                "section_title": p["section_title"],
                "paragraph_ids": [],
                "count": 0,
                "unreadable_count": 0,
            }
        sections_map[skey]["paragraph_ids"].append(p["paragraph_id"])
        sections_map[skey]["count"] += 1
        if not p["readable"]:
            sections_map[skey]["unreadable_count"] += 1
            unreadable_spans.append(
                {
                    "source_id": p["source_id"],
                    "paragraph_id": p["paragraph_id"],
                    "section_id": p["section_id"],
                    **({"page": p["page"]} if "page" in p else {}),
                    "garble_ratio": p["garble_ratio"],
                    "quality_flags": p["quality_flags"],
                }
            )
        if p.get("table_id") or p.get("figure_id") or p["kind"] in ("table", "caption"):
            tables_and_figures.append(
                {
                    "source_id": p["source_id"],
                    "paragraph_id": p["paragraph_id"],
                    "section_id": p["section_id"],
                    **({"page": p["page"]} if "page" in p else {}),
                    **({"table_id": p["table_id"]} if p.get("table_id") else {}),
                    **({"figure_id": p["figure_id"]} if p.get("figure_id") else {}),
                    "kind": p["kind"],
                    "preview": p["text"][:160],
                }
            )

    sections_toc = [sections_map[k] for k in sections_order]
    read_sections = [s["section_title"] for s in sections_toc if s["unreadable_count"] < s["count"]]
    unread_sections = [
        {"section": s["section_title"], "reason": "All passages in section marked unreadable/garbled or scanned without OCR"}
        for s in sections_toc
        if s["count"] > 0 and s["unreadable_count"] == s["count"]
    ]

    index_payload = {
        "schema_version": "1.0.0",
        "case_meta": case_meta,
        "sources": sources_summary,
        "sections_toc": sections_toc,
        "tables_and_figures": tables_and_figures,
        "unreadable_spans": unreadable_spans,
        "input_errors": input_errors,
        "passages": all_passages,
    }

    brief_payload = {
        "schema_version": "1.0.0",
        "case_id": case_meta["case_id"],
        "paper_id": case_meta["paper_id"],
        "material_version": case_meta["material_version"],
        "title": case_meta["title"],
        "output_contract": case_meta["output_contract"],
        "questions": case_meta["questions"],
        "sources_summary": sources_summary,
        "total_passages": len(all_passages),
        "readable_passages": sum(1 for p in all_passages if p["readable"]),
        "unreadable_spans": unreadable_spans,
        "input_errors": input_errors,
        "sections_toc": sections_toc,
        "tables_and_figures": tables_and_figures,
        "coverage_baseline": {
            "read_sections": read_sections,
            "unread_sections": unread_sections,
            "total_paragraphs": len(all_passages),
            "indexed_paragraphs": len(all_passages),
        },
    }

    out_index = Path(args.out_index)
    out_brief = Path(args.out_brief)
    out_index.parent.mkdir(parents=True, exist_ok=True)
    out_brief.parent.mkdir(parents=True, exist_ok=True)
    out_index.write_text(json.dumps(index_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    out_brief.write_text(json.dumps(brief_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    print(
        f"[INDEX_OK] case_id={case_meta['case_id'] or 'N/A'} paper_id={case_meta['paper_id'] or 'N/A'} "
        f"sources={len(sources_summary)} passages={len(all_passages)} "
        f"unreadable={len(unreadable_spans)} questions={len(case_meta['questions'])} "
        f"errors={len(input_errors)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
