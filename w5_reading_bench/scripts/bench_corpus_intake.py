#!/usr/bin/env python3
"""Script 1: Deterministic benchmark corpus, draft item & prediction intake engine.

Reads /input/case.json, /input/task.md, scientific source documents (PDF, Markdown,
plain text, LaTeX, JATS XML, CSV/TSV tables, structured passage/table JSON/JSONL),
existing/draft benchmark item sets, prior dataset version snapshots, candidate model
prediction files, and optional dual human annotations.

Produces:
  - <work-dir>/bench_index.json : full source index with stable locators & SHA-256
  - <work-dir>/case_brief.json  : concise intake brief & risk flags for the agent

Zero external dependencies required (Python 3.8+ stdlib). Optional PDF accelerators
(pymupdf -> pdfplumber -> pypdf -> pdftotext) are probed with graceful fallback.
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
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def normalize_for_match(text: str) -> str:
    t = normalize_ws(text).lower()
    t = re.sub(r"[\u2018\u2019]", "'", t)
    t = re.sub(r"[\u201c\u201d]", '"', t)
    t = re.sub(r"[\u2010-\u2015]", "-", t)
    return t


def tokenize_content(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)?|[\u4e00-\u9fff]", (text or "").lower())


def jaccard_similarity(a: str, b: str) -> float:
    sa = set(tokenize_content(a))
    sb = set(tokenize_content(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def sanitize_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw.strip())
    return cleaned.strip("_.") or "source"


def detect_garble(text: str) -> List[str]:
    warnings: List[str] = []
    cid_hits = re.findall(r"\(cid:\d+\)", text)
    if cid_hits:
        warnings.append(f"CID_GLYPH_GARBLE: {len(cid_hits)} occurrences (e.g. {cid_hits[0]})")
    pua_hits = re.findall(r"[\uE000-\uF8FF]", text)
    if pua_hits:
        warnings.append(f"PUA_UNICODE_GARBLE: {len(pua_hits)} private-use characters")
    repl_hits = text.count("\ufffd")
    if repl_hits:
        warnings.append(f"REPLACEMENT_CHAR: {repl_hits} U+FFFD characters")
    return warnings


def probe_backends() -> Dict[str, Any]:
    backends: Dict[str, Any] = {
        "python_version": sys.version.split()[0],
        "pymupdf": False,
        "pdfplumber": False,
        "pypdf": False,
        "pdftotext": bool(shutil.which("pdftotext")),
        "tesseract": bool(shutil.which("tesseract")),
    }
    for mod, key in [("fitz", "pymupdf"), ("pdfplumber", "pdfplumber"), ("pypdf", "pypdf")]:
        try:
            __import__(mod)
            backends[key] = True
        except Exception:
            backends[key] = False
    if not backends["pypdf"]:
        try:
            __import__("PyPDF2")
            backends["pypdf"] = True
        except Exception:
            pass
    return backends


# ---------------------------------------------------------------------------
# Case JSON & output_contract extraction
# ---------------------------------------------------------------------------

def extract_output_contract_keys(output_contract: Any) -> List[str]:
    if not output_contract:
        return []
    keys: List[str] = []
    if isinstance(output_contract, list):
        for elem in output_contract:
            if isinstance(elem, str):
                keys.append(elem)
            elif isinstance(elem, dict) and "name" in elem:
                keys.append(str(elem["name"]))
    elif isinstance(output_contract, dict):
        if isinstance(output_contract.get("required_fields"), list):
            for k in output_contract["required_fields"]:
                keys.append(str(k if not isinstance(k, dict) else k.get("name", "")))
        elif isinstance(output_contract.get("required"), list):
            for k in output_contract["required"]:
                keys.append(str(k))
        elif isinstance(output_contract.get("fields"), dict):
            keys.extend(str(k) for k in output_contract["fields"].keys())
        elif isinstance(output_contract.get("fields"), list):
            for item in output_contract["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and "name" in item:
                    keys.append(str(item["name"]))
        elif isinstance(output_contract.get("properties"), dict):
            keys.extend(str(k) for k in output_contract["properties"].keys())
        else:
            meta_keys = {
                "schema_version", "format", "description", "notes", "file",
                "filename", "path", "version", "type", "strict"
            }
            for k in output_contract.keys():
                if k not in meta_keys:
                    keys.append(str(k))
    seen = set()
    ordered = []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


# ---------------------------------------------------------------------------
# Multi-format Source Document Parsers
# ---------------------------------------------------------------------------

def extract_pdf_pages(pdf_path: Path, backends: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Extract per-page text from an actual PDF via fallback cascade."""
    warnings: List[str] = []
    pages: List[Dict[str, Any]] = []

    if backends.get("pymupdf"):
        try:
            import fitz  # type: ignore
            doc = fitz.open(str(pdf_path))
            for idx, page in enumerate(doc, start=1):
                txt = page.get_text("text") or ""
                pages.append({"page": idx, "text": txt})
            doc.close()
            return pages, "pymupdf", warnings
        except Exception as exc:
            warnings.append(f"pymupdf failed on {pdf_path.name}: {exc}")

    if backends.get("pdfplumber"):
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(pdf_path)) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx, "text": txt})
            return pages, "pdfplumber", warnings
        except Exception as exc:
            warnings.append(f"pdfplumber failed on {pdf_path.name}: {exc}")

    if backends.get("pypdf"):
        try:
            try:
                from pypdf import PdfReader  # type: ignore
            except Exception:
                from PyPDF2 import PdfReader  # type: ignore
            reader = PdfReader(str(pdf_path))
            for idx, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({"page": idx, "text": txt})
            return pages, "pypdf", warnings
        except Exception as exc:
            warnings.append(f"pypdf failed on {pdf_path.name}: {exc}")

    if backends.get("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0:
                raw_pages = proc.stdout.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                for idx, txt in enumerate(raw_pages, start=1):
                    pages.append({"page": idx, "text": txt})
                return pages, "pdftotext", warnings
            warnings.append(f"pdftotext exited {proc.returncode}: {proc.stderr.strip()[:200]}")
        except Exception as exc:
            warnings.append(f"pdftotext failed on {pdf_path.name}: {exc}")

    warnings.append("[UNREADABLE_PDF_NO_BACKEND] No PDF extraction backend succeeded.")
    return [], "none", warnings


def parse_pdf_source(source_id: str, path: Path, rel_path: str, raw_bytes: bytes, backends: Dict[str, Any]) -> Dict[str, Any]:
    pages, backend_used, warnings = extract_pdf_pages(path, backends)
    passages: List[Dict[str, Any]] = []
    full_parts: List[str] = []
    p_counter = 0
    total_chars = 0

    for pg in pages:
        pno = pg["page"]
        txt = pg["text"]
        total_chars += len(txt.strip())
        full_parts.append(txt)
        blocks = [b.strip() for b in re.split(r"\n\s*\n", txt) if b.strip()]
        if not blocks and txt.strip():
            blocks = [txt.strip()]
        for blk in blocks:
            p_counter += 1
            pid = f"P{p_counter}"
            loc = f"{source_id}#page:{pno}/p:{pid}"
            passages.append({
                "locator": loc,
                "locator_type": "page_paragraph",
                "passage_id": pid,
                "section_id": None,
                "page": pno,
                "line_start": None,
                "line_end": None,
                "text": blk,
                "normalized_text": normalize_for_match(blk),
                "sha256": sha256_text(blk),
            })

    full_text = "\n\n".join(full_parts)
    if pages and total_chars < 30:
        warnings.append("[SCANNED_PDF_NEEDS_OCR] PDF yielded near-zero text; OCR or visual inspection needed.")
    garble = detect_garble(full_text)
    status = "ok" if pages and total_chars >= 30 else ("needs_ocr" if pages else "unreadable_no_pdf_backend")
    return {
        "source_id": source_id,
        "rel_path": rel_path,
        "source_format": "pdf",
        "has_native_pages": True,
        "pdf_backend": backend_used,
        "page_count": len(pages),
        "sha256": sha256_bytes(raw_bytes),
        "title": path.stem,
        "sections": [],
        "passages": passages,
        "tables": [],
        "full_text": full_text,
        "garble_warnings": garble,
        "warnings": warnings,
        "status": status,
    }


def _parse_markdown_table(lines: List[str], start_idx: int) -> Tuple[Optional[Dict[str, Any]], int]:
    """Parse a GitHub-flavored Markdown pipe table starting at start_idx."""
    n = len(lines)
    if start_idx + 1 >= n:
        return None, start_idx
    hdr_line = lines[start_idx].strip()
    sep_line = lines[start_idx + 1].strip()
    if "|" not in hdr_line or not re.match(r"^\|?[\s:\-|]+\|?$", sep_line) or "-" not in sep_line:
        return None, start_idx

    def split_row(ln: str) -> List[str]:
        s = ln.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]

    headers = split_row(hdr_line)
    rows: List[List[str]] = []
    idx = start_idx + 2
    while idx < n:
        ln = lines[idx].strip()
        if not ln or "|" not in ln:
            break
        rows.append(split_row(ln))
        idx += 1
    raw_text = "\n".join(lines[start_idx:idx])
    return {
        "headers": headers,
        "rows": rows,
        "raw_text": raw_text,
        "line_start": start_idx + 1,
        "line_end": idx,
    }, idx


def parse_text_or_markdown_source(
    source_id: str,
    rel_path: str,
    text: str,
    raw_bytes: bytes,
    source_format: str,
) -> Dict[str, Any]:
    lines = text.splitlines()
    sections: List[Dict[str, Any]] = []
    passages: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []

    current_sec_id = "S0"
    current_sec_title = "Header/Preamble"
    sec_counter = 0
    p_counter = 0
    t_counter = 0
    title = Path(rel_path).stem

    buf: List[str] = []
    buf_start_line: Optional[int] = None

    def flush_buf(end_line: int) -> None:
        nonlocal p_counter, buf, buf_start_line
        if not buf:
            return
        body = "\n".join(buf).strip()
        if body:
            p_counter += 1
            pid = f"P{p_counter}"
            loc = f"{source_id}#sec:{current_sec_id}/p:{pid}"
            passages.append({
                "locator": loc,
                "locator_type": "paragraph",
                "passage_id": pid,
                "section_id": current_sec_id,
                "page": None,
                "line_start": buf_start_line,
                "line_end": end_line,
                "text": body,
                "normalized_text": normalize_for_match(body),
                "sha256": sha256_text(body),
            })
        buf = []
        buf_start_line = None

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()

        # Check Markdown/LaTeX heading
        md_heading = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        tex_heading = re.match(r"^\\(?:sub)*section\*?\{(.+)\}", stripped) if source_format == "latex" else None
        plain_heading = re.match(r"^(?:Section\s+\d+[:.\s]+.+|\d+(?:\.\d+)*\.\s+[A-Z].{2,80})$", stripped)

        if md_heading or tex_heading or (source_format == "text" and plain_heading):
            flush_buf(i)
            sec_counter += 1
            current_sec_id = f"S{sec_counter}"
            if md_heading:
                current_sec_title = md_heading.group(2).strip()
                if len(md_heading.group(1)) == 1 and sec_counter == 1:
                    title = current_sec_title
            elif tex_heading:
                current_sec_title = tex_heading.group(1).strip()
            else:
                current_sec_title = stripped
            sections.append({
                "section_id": current_sec_id,
                "title": current_sec_title,
                "line_start": i + 1,
            })
            i += 1
            continue

        # Check Markdown table
        tbl, next_i = _parse_markdown_table(lines, i)
        if tbl is not None:
            flush_buf(i)
            t_counter += 1
            tid = f"T{t_counter}"
            t_loc = f"{source_id}#table:{tid}"
            row_records = []
            for r_idx, row in enumerate(tbl["rows"], start=1):
                r_text = " | ".join(
                    f"{tbl['headers'][c] if c < len(tbl['headers']) else f'col{c+1}'}: {val}"
                    for c, val in enumerate(row)
                )
                row_records.append({
                    "row_id": f"R{r_idx}",
                    "locator": f"{t_loc}/row:R{r_idx}",
                    "cells": row,
                    "text": r_text,
                    "normalized_text": normalize_for_match(r_text),
                })
            tables.append({
                "table_id": tid,
                "locator": t_loc,
                "locator_type": "table",
                "section_id": current_sec_id,
                "page": None,
                "caption": f"Table {tid} ({current_sec_title})",
                "headers": tbl["headers"],
                "rows": row_records,
                "raw_text": tbl["raw_text"],
                "normalized_text": normalize_for_match(tbl["raw_text"]),
                "line_start": tbl["line_start"],
                "line_end": tbl["line_end"],
                "sha256": sha256_text(tbl["raw_text"]),
            })
            i = next_i
            continue

        if not stripped:
            flush_buf(i)
            i += 1
            continue

        if buf_start_line is None:
            buf_start_line = i + 1
        buf.append(line)
        i += 1

    flush_buf(n)
    return {
        "source_id": source_id,
        "rel_path": rel_path,
        "source_format": source_format,
        "has_native_pages": False,
        "pdf_backend": None,
        "page_count": None,
        "sha256": sha256_bytes(raw_bytes),
        "title": title,
        "sections": sections,
        "passages": passages,
        "tables": tables,
        "full_text": text,
        "garble_warnings": detect_garble(text),
        "warnings": [],
        "status": "ok" if (passages or tables) else "empty",
    }


def _strip_xml_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_jats_xml_source(source_id: str, rel_path: str, text: str, raw_bytes: bytes) -> Dict[str, Any]:
    warnings: List[str] = []
    sections: List[Dict[str, Any]] = []
    passages: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    title = Path(rel_path).stem

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        warnings.append(f"XML parse error ({exc}); falling back to plain text extraction.")
        stripped_text = re.sub(r"<[^>]+>", " ", text)
        res = parse_text_or_markdown_source(source_id, rel_path, stripped_text, raw_bytes, "xml_fallback")
        res["warnings"].extend(warnings)
        return res

    p_counter = 0
    t_counter = 0
    s_counter = 0

    for elem in root.iter():
        tname = _strip_xml_ns(elem.tag).lower()
        if tname == "article-title":
            t_txt = normalize_ws("".join(elem.itertext()))
            if t_txt:
                title = t_txt
                break

    def walk_section(node: ET.Element, sec_id: str) -> None:
        nonlocal p_counter, t_counter, s_counter
        for child in node:
            cname = _strip_xml_ns(child.tag).lower()
            if cname in ("sec", "abstract", "body"):
                if cname == "sec":
                    s_counter += 1
                    native_sid = child.attrib.get("id") or f"S{s_counter}"
                    stitle = ""
                    for sub in child:
                        if _strip_xml_ns(sub.tag).lower() == "title":
                            stitle = normalize_ws("".join(sub.itertext()))
                            break
                    sections.append({"section_id": native_sid, "title": stitle or native_sid, "line_start": None})
                    walk_section(child, native_sid)
                elif cname == "abstract":
                    sections.append({"section_id": "abstract", "title": "Abstract", "line_start": None})
                    walk_section(child, "abstract")
                else:
                    walk_section(child, sec_id)
            elif cname == "p":
                p_txt = normalize_ws("".join(child.itertext()))
                if p_txt:
                    p_counter += 1
                    pid = child.attrib.get("id") or f"P{p_counter}"
                    loc = f"{source_id}#sec:{sec_id}/p:{pid}"
                    passages.append({
                        "locator": loc,
                        "locator_type": "paragraph",
                        "passage_id": pid,
                        "section_id": sec_id,
                        "page": None,
                        "line_start": None,
                        "line_end": None,
                        "text": p_txt,
                        "normalized_text": normalize_for_match(p_txt),
                        "sha256": sha256_text(p_txt),
                    })
            elif cname in ("table-wrap", "table"):
                t_counter += 1
                tid = child.attrib.get("id") or f"T{t_counter}"
                t_loc = f"{source_id}#table:{tid}"
                caption = ""
                headers: List[str] = []
                rows: List[Dict[str, Any]] = []
                for sub in child.iter():
                    sname = _strip_xml_ns(sub.tag).lower()
                    if sname == "caption":
                        caption = normalize_ws("".join(sub.itertext()))
                    elif sname == "tr":
                        ths = [normalize_ws("".join(c.itertext())) for c in sub if _strip_xml_ns(c.tag).lower() == "th"]
                        tds = [normalize_ws("".join(c.itertext())) for c in sub if _strip_xml_ns(c.tag).lower() == "td"]
                        if ths and not headers and not tds:
                            headers = ths
                        elif tds or ths:
                            cells = ths + tds
                            r_idx = len(rows) + 1
                            r_text = " | ".join(
                                f"{headers[c] if c < len(headers) else f'col{c+1}'}: {val}"
                                for c, val in enumerate(cells)
                            )
                            rows.append({
                                "row_id": f"R{r_idx}",
                                "locator": f"{t_loc}/row:R{r_idx}",
                                "cells": cells,
                                "text": r_text,
                                "normalized_text": normalize_for_match(r_text),
                            })
                raw_tbl = normalize_ws("".join(child.itertext()))
                tables.append({
                    "table_id": tid,
                    "locator": t_loc,
                    "locator_type": "table",
                    "section_id": sec_id,
                    "page": None,
                    "caption": caption or f"Table {tid}",
                    "headers": headers,
                    "rows": rows,
                    "raw_text": raw_tbl,
                    "normalized_text": normalize_for_match(raw_tbl),
                    "line_start": None,
                    "line_end": None,
                    "sha256": sha256_text(raw_tbl),
                })
            else:
                walk_section(child, sec_id)

    walk_section(root, "S0")
    full_text = "\n\n".join(
        [p["text"] for p in passages] + [t["raw_text"] for t in tables]
    )
    return {
        "source_id": source_id,
        "rel_path": rel_path,
        "source_format": "jats_xml",
        "has_native_pages": False,
        "pdf_backend": None,
        "page_count": None,
        "sha256": sha256_bytes(raw_bytes),
        "title": title,
        "sections": sections,
        "passages": passages,
        "tables": tables,
        "full_text": full_text,
        "garble_warnings": detect_garble(full_text),
        "warnings": warnings,
        "status": "ok" if (passages or tables) else "empty",
    }


def parse_csv_table_source(source_id: str, rel_path: str, text: str, raw_bytes: bytes, delimiter: str) -> Dict[str, Any]:
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = [r for r in reader if any(c.strip() for c in r)]
    headers = [c.strip() for c in all_rows[0]] if all_rows else []
    data_rows = all_rows[1:] if len(all_rows) > 1 else []
    t_loc = f"{source_id}#table:T1"
    row_records: List[Dict[str, Any]] = []
    for idx, row in enumerate(data_rows, start=1):
        r_text = " | ".join(
            f"{headers[c] if c < len(headers) else f'col{c+1}'}: {val.strip()}"
            for c, val in enumerate(row)
        )
        row_records.append({
            "row_id": f"R{idx}",
            "locator": f"{t_loc}/row:R{idx}",
            "cells": [c.strip() for c in row],
            "text": r_text,
            "normalized_text": normalize_for_match(r_text),
        })
    tables = [{
        "table_id": "T1",
        "locator": t_loc,
        "locator_type": "table",
        "section_id": "S0",
        "page": None,
        "caption": Path(rel_path).name,
        "headers": headers,
        "rows": row_records,
        "raw_text": text,
        "normalized_text": normalize_for_match(text),
        "line_start": 1,
        "line_end": len(all_rows),
        "sha256": sha256_bytes(raw_bytes),
    }]
    return {
        "source_id": source_id,
        "rel_path": rel_path,
        "source_format": "csv_table",
        "has_native_pages": False,
        "pdf_backend": None,
        "page_count": None,
        "sha256": sha256_bytes(raw_bytes),
        "title": Path(rel_path).stem,
        "sections": [],
        "passages": [],
        "tables": tables,
        "full_text": text,
        "garble_warnings": detect_garble(text),
        "warnings": [],
        "status": "ok" if all_rows else "empty",
    }


def parse_structured_json_source(
    source_id: str,
    rel_path: str,
    obj: Any,
    raw_bytes: bytes,
) -> Dict[str, Any]:
    """Parse structured paragraph/table JSON (e.g., organizer revision2 paragraph/table text)."""
    passages: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    title = source_id
    has_native_pages = False

    def add_passage(item: Dict[str, Any], idx: int) -> None:
        nonlocal has_native_pages
        txt = str(item.get("text") or item.get("content") or item.get("body") or "").strip()
        if not txt:
            return
        pid = str(item.get("paragraph_id") or item.get("passage_id") or item.get("id") or f"P{idx}")
        sid = str(item.get("section_id") or item.get("section") or "S0")
        page = item.get("page")
        if page is not None:
            has_native_pages = True
            loc = f"{source_id}#page:{page}/p:{pid}"
            loc_type = "page_paragraph"
        else:
            loc = f"{source_id}#sec:{sid}/p:{pid}"
            loc_type = "paragraph"
        passages.append({
            "locator": loc,
            "locator_type": loc_type,
            "passage_id": pid,
            "section_id": sid,
            "page": page,
            "line_start": item.get("line_start"),
            "line_end": item.get("line_end"),
            "text": txt,
            "normalized_text": normalize_for_match(txt),
            "sha256": sha256_text(txt),
        })

    def add_table(tbl: Dict[str, Any], idx: int) -> None:
        nonlocal has_native_pages
        tid = str(tbl.get("table_id") or tbl.get("id") or f"T{idx}")
        t_loc = f"{source_id}#table:{tid}"
        headers = [str(h) for h in (tbl.get("headers") or tbl.get("columns") or [])]
        raw_rows = tbl.get("rows") or tbl.get("data") or []
        row_records: List[Dict[str, Any]] = []
        raw_parts: List[str] = []
        if tbl.get("caption"):
            raw_parts.append(str(tbl["caption"]))
        if headers:
            raw_parts.append(" | ".join(headers))
        for r_idx, r in enumerate(raw_rows, start=1):
            if isinstance(r, dict):
                if not headers:
                    headers = list(r.keys())
                cells = [str(r.get(h, "")) for h in headers]
                r_text = " | ".join(f"{h}: {r.get(h, '')}" for h in headers)
            elif isinstance(r, list):
                cells = [str(c) for c in r]
                r_text = " | ".join(
                    f"{headers[c] if c < len(headers) else f'col{c+1}'}: {val}"
                    for c, val in enumerate(cells)
                )
            else:
                cells = [str(r)]
                r_text = str(r)
            raw_parts.append(r_text)
            row_records.append({
                "row_id": f"R{r_idx}",
                "locator": f"{t_loc}/row:R{r_idx}",
                "cells": cells,
                "text": r_text,
                "normalized_text": normalize_for_match(r_text),
            })
        raw_text = str(tbl.get("raw_text") or tbl.get("text") or "\n".join(raw_parts))
        page = tbl.get("page")
        if page is not None:
            has_native_pages = True
        tables.append({
            "table_id": tid,
            "locator": t_loc,
            "locator_type": "table",
            "section_id": str(tbl.get("section_id") or "S0"),
            "page": page,
            "caption": str(tbl.get("caption") or f"Table {tid}"),
            "headers": headers,
            "rows": row_records,
            "raw_text": raw_text,
            "normalized_text": normalize_for_match(raw_text),
            "line_start": None,
            "line_end": None,
            "sha256": sha256_text(raw_text),
        })

    if isinstance(obj, dict):
        title = str(obj.get("title") or source_id)
        for idx, p in enumerate(obj.get("paragraphs") or obj.get("passages") or [], start=1):
            if isinstance(p, dict):
                add_passage(p, idx)
            elif isinstance(p, str):
                add_passage({"text": p}, idx)
        for idx, sec in enumerate(obj.get("sections") or [], start=1):
            if isinstance(sec, dict):
                sid = str(sec.get("section_id") or sec.get("id") or f"S{idx}")
                sections.append({"section_id": sid, "title": str(sec.get("title") or sid), "line_start": None})
                if sec.get("text"):
                    add_passage({"section_id": sid, "paragraph_id": f"{sid}_P1", "text": sec["text"]}, len(passages) + 1)
                for p_i, sp in enumerate(sec.get("paragraphs") or [], start=1):
                    if isinstance(sp, dict):
                        sp_copy = dict(sp)
                        sp_copy.setdefault("section_id", sid)
                        add_passage(sp_copy, len(passages) + 1)
                    elif isinstance(sp, str):
                        add_passage({"section_id": sid, "paragraph_id": f"{sid}_P{p_i}", "text": sp}, len(passages) + 1)
        for idx, tbl in enumerate(obj.get("tables") or [], start=1):
            if isinstance(tbl, dict):
                add_table(tbl, idx)
        if not passages and not tables and isinstance(obj.get("text") or obj.get("body"), str):
            txt_body = str(obj.get("text") or obj.get("body"))
            return parse_text_or_markdown_source(source_id, rel_path, txt_body, raw_bytes, "structured_json")
    elif isinstance(obj, list):
        for idx, rec in enumerate(obj, start=1):
            if isinstance(rec, dict):
                if "rows" in rec or "headers" in rec or rec.get("type") == "table":
                    add_table(rec, len(tables) + 1)
                else:
                    add_passage(rec, len(passages) + 1)

    full_text = "\n\n".join([p["text"] for p in passages] + [t["raw_text"] for t in tables])
    return {
        "source_id": source_id,
        "rel_path": rel_path,
        "source_format": "structured_json",
        "has_native_pages": has_native_pages,
        "pdf_backend": None,
        "page_count": None,
        "sha256": sha256_bytes(raw_bytes),
        "title": title,
        "sections": sections,
        "passages": passages,
        "tables": tables,
        "full_text": full_text,
        "garble_warnings": detect_garble(full_text),
        "warnings": [],
        "status": "ok" if (passages or tables) else "empty",
    }


# ---------------------------------------------------------------------------
# Record Loading & Role Classification for JSON/JSONL/CSV/TSV
# ---------------------------------------------------------------------------

def load_tabular_or_json(path: Path, raw_text: str) -> Tuple[Optional[Any], List[str]]:
    errors: List[str] = []
    ext = path.suffix.lower()
    if ext == ".json":
        try:
            return json.loads(raw_text), errors
        except Exception as exc:
            errors.append(f"Malformed JSON in {path.name}: {exc}")
            return None, errors
    if ext == ".jsonl":
        records: List[Any] = []
        for lineno, line in enumerate(raw_text.splitlines(), start=1):
            s = line.strip()
            if not s:
                continue
            try:
                records.append(json.loads(s))
            except Exception as exc:
                errors.append(f"Malformed JSONL at {path.name}:{lineno}: {exc}")
        return records, errors
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        try:
            reader = csv.DictReader(io.StringIO(raw_text), delimiter=delim)
            rows = [dict(r) for r in reader if any((v or "").strip() for v in r.values())]
            return rows, errors
        except Exception as exc:
            errors.append(f"Malformed delimited file {path.name}: {exc}")
            return None, errors
    return None, errors


def extract_records_from_obj(obj: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Extract list of dict records plus top-level metadata from JSON/JSONL object."""
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)], {}
    if isinstance(obj, dict):
        for key in ("items", "benchmark_items", "questions", "predictions", "results", "annotations", "grades", "records"):
            if isinstance(obj.get(key), list):
                meta = {k: v for k, v in obj.items() if k != key}
                return [r for r in obj[key] if isinstance(r, dict)], meta
        return [obj], {}
    return [], {}


def classify_structured_file(rel_path: str, obj: Any) -> str:
    """Classify structured JSON/JSONL/CSV/TSV by actual schema keys, not just filename."""
    records, meta = extract_records_from_obj(obj)
    if not records:
        return "unknown_structured"

    sample_keys = set()
    for r in records[:10]:
        sample_keys.update(str(k).lower() for k in r.keys())
    meta_keys = set(str(k).lower() for k in meta.keys())
    all_keys = sample_keys | meta_keys

    # Dual / human annotation files
    annot_signals = {"rater_a", "rater_b", "annotator_a", "annotator_b", "human_score", "annotator_score", "rater_1", "rater_2"}
    if sample_keys & annot_signals:
        return "dual_annotation_file"

    # Prediction files
    pred_signals = {"predicted_answer", "prediction", "model_output", "raw_output", "agent_output", "response", "pred_answer"}
    if (sample_keys & pred_signals) or ("predictions" in meta_keys) or ("system_id" in all_keys and ("answer" in sample_keys or "output" in sample_keys)):
        return "prediction_file"

    # Benchmark / draft item datasets
    bench_q = {"question", "query", "prompt"}
    bench_meta = {"reference_answer", "gold_answer", "grading_rubric", "evidence_spans", "task_type", "answerable", "unanswerable_trap"}
    if (sample_keys & bench_q) and ((sample_keys & bench_meta) or ("item_id" in sample_keys) or ("qid" in sample_keys)):
        lower_rel = rel_path.lower()
        if any(tok in lower_rel for tok in ("prev", "prior", "old", "v0", "v1_old", "baseline_bench")):
            return "prior_benchmark_snapshot"
        return "benchmark_dataset"

    # Source passages/tables structured JSON
    src_signals = {"paragraphs", "passages", "sections", "tables", "paragraph_id", "passage_id", "table_id", "paper_id", "doc_id"}
    if all_keys & src_signals:
        return "source_document"

    return "source_table_or_misc"


# ---------------------------------------------------------------------------
# Benchmark Draft Completeness, Duplicate & Leakage Checks
# ---------------------------------------------------------------------------

def audit_benchmark_items_intake(items: List[Dict[str, Any]], rel_path: str) -> Dict[str, Any]:
    id_counts: Dict[str, int] = {}
    norm_q_map: Dict[str, List[str]] = {}
    split_q_map: Dict[str, set] = {}
    duplicates: List[Dict[str, Any]] = []
    leakage_alerts: List[Dict[str, Any]] = []
    completeness_issues: List[Dict[str, Any]] = []

    parsed_items: List[Dict[str, Any]] = []
    for idx, raw in enumerate(items, start=1):
        iid = str(raw.get("item_id") or raw.get("qid") or raw.get("id") or f"DRAFT-{idx:03d}")
        q = str(raw.get("question") or raw.get("query") or raw.get("prompt") or "").strip()
        ref = raw.get("reference_answer")
        if ref is None:
            ref = raw.get("gold_answer")
        if ref is None:
            ref = raw.get("answer")
        ref_str = "" if ref is None else str(ref).strip()
        answerable = raw.get("answerable")
        if answerable is None:
            answerable = not bool(raw.get("unanswerable_trap", False))
            if str(raw.get("task_type", "")).lower() == "unanswerable_abstention":
                answerable = False
        evidence = raw.get("evidence_spans") or raw.get("evidence") or []
        rubric = raw.get("grading_rubric") or raw.get("rubric")
        task_type = str(raw.get("task_type") or "unspecified")
        split = str(raw.get("split") or "eval").lower()

        id_counts[iid] = id_counts.get(iid, 0) + 1
        nq = normalize_for_match(q)
        if nq:
            norm_q_map.setdefault(nq, []).append(iid)
            split_q_map.setdefault(split, set()).add(nq)

        # Completeness checks
        missing_fields = []
        if not q:
            missing_fields.append("question")
        if answerable and not ref_str:
            missing_fields.append("reference_answer")
        if answerable and not evidence:
            missing_fields.append("evidence_spans")
        if not rubric:
            missing_fields.append("grading_rubric")
        if task_type == "unspecified":
            missing_fields.append("task_type")
        if missing_fields:
            completeness_issues.append({
                "item_id": iid,
                "source_file": rel_path,
                "missing_fields": missing_fields,
            })

        # Prompt-to-answer leakage check (for multi-token non-trivial answers)
        ref_tokens = tokenize_content(ref_str)
        ref_stripped = normalize_for_match(ref_str).strip(" .,;:!?\"'()[]")
        if answerable and len(ref_tokens) >= 4 and ref_stripped and ref_stripped in nq:
            leakage_alerts.append({
                "type": "ANSWER_LEAKAGE_IN_QUESTION",
                "item_id": iid,
                "source_file": rel_path,
                "detail": "Reference answer (>=4 tokens) appears verbatim inside the question text.",
            })

        parsed_items.append({
            "item_id": iid,
            "task_type": task_type,
            "difficulty": str(raw.get("difficulty") or "unspecified"),
            "answerable": bool(answerable),
            "question": q,
            "reference_answer": ref_str,
            "has_evidence_spans": bool(evidence),
            "has_rubric": bool(rubric),
            "split": split,
            "raw_item": raw,
        })

    for iid, cnt in id_counts.items():
        if cnt > 1:
            duplicates.append({"type": "DUPLICATE_ITEM_ID", "item_id": iid, "count": cnt, "source_file": rel_path})

    for nq, iids in norm_q_map.items():
        if len(iids) > 1:
            duplicates.append({"type": "DUPLICATE_QUESTION_EXACT", "item_ids": iids, "source_file": rel_path})

    # Near-duplicate pairwise check (bounded for speed)
    if len(parsed_items) <= 500:
        for i in range(len(parsed_items)):
            for j in range(i + 1, len(parsed_items)):
                qi = parsed_items[i]["question"]
                qj = parsed_items[j]["question"]
                if not qi or not qj or normalize_for_match(qi) == normalize_for_match(qj):
                    continue
                sim = jaccard_similarity(qi, qj)
                if sim >= 0.85:
                    duplicates.append({
                        "type": "NEAR_DUPLICATE_QUESTION",
                        "item_ids": [parsed_items[i]["item_id"], parsed_items[j]["item_id"]],
                        "jaccard": round(sim, 4),
                        "source_file": rel_path,
                    })

    # Split overlap leakage (e.g. train vs test)
    splits = list(split_q_map.keys())
    for i in range(len(splits)):
        for j in range(i + 1, len(splits)):
            overlap = split_q_map[splits[i]] & split_q_map[splits[j]]
            if overlap:
                leakage_alerts.append({
                    "type": "TRAIN_TEST_SPLIT_LEAKAGE",
                    "splits": [splits[i], splits[j]],
                    "overlap_count": len(overlap),
                    "source_file": rel_path,
                })

    return {
        "rel_path": rel_path,
        "item_count": len(parsed_items),
        "duplicates": duplicates,
        "leakage_alerts": leakage_alerts,
        "completeness_issues": completeness_issues,
        "items": parsed_items,
    }


def summarize_prediction_file(rel_path: str, records: List[Dict[str, Any]], meta: Dict[str, Any], parse_errors: List[str]) -> Dict[str, Any]:
    system_id = str(
        meta.get("system_id")
        or meta.get("model_id")
        or (records[0].get("system_id") if records else None)
        or Path(rel_path).stem
    )
    empty_count = 0
    overlong_count = 0
    for r in records:
        ans = str(
            r.get("predicted_answer")
            or r.get("prediction")
            or r.get("raw_output")
            or r.get("model_output")
            or r.get("response")
            or r.get("output")
            or ""
        )
        if not ans.strip():
            empty_count += 1
        elif len(ans) > 16000:
            overlong_count += 1
    return {
        "system_id": sanitize_id(system_id),
        "rel_path": rel_path,
        "item_count": len(records),
        "malformed_count": len(parse_errors),
        "empty_count": empty_count,
        "overlong_count": overlong_count,
        "has_run_config": bool(meta.get("run_config") or (records and records[0].get("run_config"))),
    }


# ---------------------------------------------------------------------------
# Main Intake Pipeline
# ---------------------------------------------------------------------------

def run_intake(input_dir: Path, work_dir: Path, case_json_path: Optional[Path], task_md_path: Optional[Path], max_file_mb: float) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    work_dir.mkdir(parents=True, exist_ok=True)
    backends = probe_backends()

    intake_warnings: List[str] = []
    intake_errors: List[str] = []
    file_inventory: List[Dict[str, Any]] = []
    sources: Dict[str, Dict[str, Any]] = {}
    existing_benchmarks: List[Dict[str, Any]] = []
    prior_benchmarks: List[Dict[str, Any]] = []
    prediction_files: List[Dict[str, Any]] = []
    dual_annotation_files: List[Dict[str, Any]] = []
    all_leakage_alerts: List[Dict[str, Any]] = []

    case_data: Dict[str, Any] = {}
    case_id = "[NOT_REPORTED]"
    output_contract_raw: Any = None
    output_contract_keys: List[str] = []
    task_md_text = ""

    # 1. Read case.json
    cpath = case_json_path or (input_dir / "case.json")
    if cpath.is_file():
        try:
            raw_c = cpath.read_bytes()
            case_data = json.loads(raw_c.decode("utf-8"))
            if isinstance(case_data, dict):
                case_id = str(case_data.get("case_id") or "[NOT_REPORTED]")
                output_contract_raw = case_data.get("output_contract")
                output_contract_keys = extract_output_contract_keys(output_contract_raw)
            file_inventory.append({
                "rel_path": os.path.relpath(str(cpath), str(input_dir)) if str(cpath).startswith(str(input_dir)) else cpath.name,
                "role": "case_metadata",
                "sha256": sha256_bytes(raw_c),
                "byte_size": len(raw_c),
                "source_format": "json",
                "has_native_pages": False,
                "status": "ok",
            })
        except Exception as exc:
            intake_errors.append(f"Failed to read/parse case.json ({cpath}): {exc}")
    else:
        intake_warnings.append(f"case.json not found at {cpath}")

    # 2. Read task.md
    tpath = task_md_path or (input_dir / "task.md")
    if tpath.is_file():
        try:
            raw_t = tpath.read_bytes()
            task_md_text = raw_t.decode("utf-8", errors="replace")
            file_inventory.append({
                "rel_path": os.path.relpath(str(tpath), str(input_dir)) if str(tpath).startswith(str(input_dir)) else tpath.name,
                "role": "case_metadata",
                "sha256": sha256_bytes(raw_t),
                "byte_size": len(raw_t),
                "source_format": "markdown",
                "has_native_pages": False,
                "status": "ok",
            })
        except Exception as exc:
            intake_warnings.append(f"Failed to read task.md ({tpath}): {exc}")

    # 3. Extract inline sources/draft items from case.json if present
    if isinstance(case_data, dict):
        inline_docs = case_data.get("sources") or case_data.get("documents") or case_data.get("materials")
        if isinstance(inline_docs, list):
            for idx, doc in enumerate(inline_docs, start=1):
                if isinstance(doc, dict) and (doc.get("paragraphs") or doc.get("passages") or doc.get("tables") or doc.get("text") or doc.get("sections")):
                    sid = sanitize_id(str(doc.get("source_id") or doc.get("doc_id") or doc.get("id") or f"inline_src_{idx}"))
                    raw_b = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
                    sources[sid] = parse_structured_json_source(sid, f"case.json::sources[{idx-1}]", doc, raw_b)
        elif isinstance(inline_docs, dict):
            for k, doc in inline_docs.items():
                if isinstance(doc, dict):
                    sid = sanitize_id(str(k))
                    raw_b = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
                    sources[sid] = parse_structured_json_source(sid, f"case.json::sources.{k}", doc, raw_b)
        if (case_data.get("passages") or case_data.get("paragraphs") or case_data.get("tables")) and not sources:
            raw_b = json.dumps(case_data, ensure_ascii=False, sort_keys=True).encode("utf-8")
            sources["case_inline_source"] = parse_structured_json_source("case_inline_source", "case.json", case_data, raw_b)

        inline_items = (
            case_data.get("draft_items")
            or case_data.get("benchmark_items")
            or case_data.get("workorder_items")
            or (case_data.get("workorder", {}).get("items") if isinstance(case_data.get("workorder"), dict) else None)
        )
        if isinstance(inline_items, list) and inline_items:
            audit_res = audit_benchmark_items_intake(
                [x for x in inline_items if isinstance(x, dict)],
                "case.json::inline_items",
            )
            existing_benchmarks.append(audit_res)
            all_leakage_alerts.extend(audit_res["leakage_alerts"])

    # 4. Walk input_dir files
    max_bytes = int(max_file_mb * 1024 * 1024)
    if input_dir.is_dir():
        all_paths = sorted(p for p in input_dir.rglob("*") if p.is_file())
    else:
        intake_errors.append(f"Input directory does not exist: {input_dir}")
        all_paths = []

    cpath_res = cpath.resolve() if cpath.exists() else None
    tpath_res = tpath.resolve() if tpath.exists() else None

    for fpath in all_paths:
        if cpath_res and fpath.resolve() == cpath_res:
            continue
        if tpath_res and fpath.resolve() == tpath_res:
            continue
        rel_path = fpath.relative_to(input_dir).as_posix()
        ext = fpath.suffix.lower()

        try:
            fsize = fpath.stat().st_size
        except OSError as exc:
            intake_errors.append(f"Cannot stat {rel_path}: {exc}")
            file_inventory.append({"rel_path": rel_path, "role": "unreadable_or_corrupt", "status": "permission_or_stat_error"})
            continue

        if fsize == 0:
            intake_warnings.append(f"Empty file skipped: {rel_path}")
            file_inventory.append({
                "rel_path": rel_path,
                "role": "unreadable_or_corrupt",
                "sha256": sha256_bytes(b""),
                "byte_size": 0,
                "source_format": ext.lstrip(".") or "unknown",
                "has_native_pages": False,
                "status": "empty_file",
            })
            continue

        if fsize > max_bytes:
            intake_warnings.append(f"File exceeds --max-file-mb ({fsize} bytes): {rel_path}")
            file_inventory.append({
                "rel_path": rel_path,
                "role": "skipped_oversized",
                "sha256": None,
                "byte_size": fsize,
                "source_format": ext.lstrip(".") or "unknown",
                "has_native_pages": ext == ".pdf",
                "status": "oversized",
            })
            continue

        try:
            raw_bytes = fpath.read_bytes()
        except PermissionError as exc:
            intake_errors.append(f"Permission denied reading {rel_path}: {exc}")
            file_inventory.append({"rel_path": rel_path, "role": "unreadable_or_corrupt", "status": "permission_denied"})
            continue
        except OSError as exc:
            intake_errors.append(f"OS error reading {rel_path}: {exc}")
            file_inventory.append({"rel_path": rel_path, "role": "unreadable_or_corrupt", "status": "read_error"})
            continue

        file_hash = sha256_bytes(raw_bytes)
        base_sid = sanitize_id(fpath.stem)
        if base_sid in sources:
            base_sid = sanitize_id(rel_path.replace("/", "_").rsplit(".", 1)[0])

        # PDF
        if ext == ".pdf":
            src = parse_pdf_source(base_sid, fpath, rel_path, raw_bytes, backends)
            sources[base_sid] = src
            intake_warnings.extend(src["warnings"])
            file_inventory.append({
                "rel_path": rel_path,
                "role": "source_document",
                "source_id": base_sid,
                "sha256": file_hash,
                "byte_size": fsize,
                "source_format": "pdf",
                "has_native_pages": True,
                "status": src["status"],
            })
            continue

        # Text / Markdown / LaTeX / XML
        if ext in (".md", ".txt", ".tex", ".xml", ".jats"):
            text = raw_bytes.decode("utf-8", errors="replace")
            if ext in (".xml", ".jats"):
                src = parse_jats_xml_source(base_sid, rel_path, text, raw_bytes)
            else:
                fmt = {".md": "markdown", ".txt": "text", ".tex": "latex"}[ext]
                src = parse_text_or_markdown_source(base_sid, rel_path, text, raw_bytes, fmt)
            sources[base_sid] = src
            intake_warnings.extend(src["warnings"])
            file_inventory.append({
                "rel_path": rel_path,
                "role": "source_document",
                "source_id": base_sid,
                "sha256": file_hash,
                "byte_size": fsize,
                "source_format": src["source_format"],
                "has_native_pages": False,
                "status": src["status"],
            })
            continue

        # Structured JSON / JSONL / CSV / TSV
        if ext in (".json", ".jsonl", ".csv", ".tsv"):
            text = raw_bytes.decode("utf-8", errors="replace")
            obj, parse_errs = load_tabular_or_json(fpath, text)
            if obj is None:
                intake_errors.extend(parse_errs)
                file_inventory.append({
                    "rel_path": rel_path,
                    "role": "unreadable_or_corrupt",
                    "sha256": file_hash,
                    "byte_size": fsize,
                    "source_format": ext.lstrip("."),
                    "has_native_pages": False,
                    "status": "corrupt_format",
                })
                continue
            if parse_errs:
                intake_warnings.extend(parse_errs)

            role = classify_structured_file(rel_path, obj)
            records, meta = extract_records_from_obj(obj)

            if role in ("benchmark_dataset", "prior_benchmark_snapshot"):
                audit_res = audit_benchmark_items_intake(records, rel_path)
                audit_res["sha256"] = file_hash
                audit_res["dataset_version"] = str(
                    meta.get("dataset_version")
                    or (records[0].get("dataset_version") if records else None)
                    or "unspecified"
                )
                if role == "prior_benchmark_snapshot":
                    prior_benchmarks.append(audit_res)
                else:
                    existing_benchmarks.append(audit_res)
                all_leakage_alerts.extend(audit_res["leakage_alerts"])
                file_inventory.append({
                    "rel_path": rel_path,
                    "role": role,
                    "sha256": file_hash,
                    "byte_size": fsize,
                    "source_format": ext.lstrip("."),
                    "has_native_pages": False,
                    "status": "ok",
                })
            elif role == "prediction_file":
                pinfo = summarize_prediction_file(rel_path, records, meta, parse_errs)
                pinfo["sha256"] = file_hash
                prediction_files.append(pinfo)
                file_inventory.append({
                    "rel_path": rel_path,
                    "role": "prediction_file",
                    "system_id": pinfo["system_id"],
                    "sha256": file_hash,
                    "byte_size": fsize,
                    "source_format": ext.lstrip("."),
                    "has_native_pages": False,
                    "status": "ok" if not parse_errs else "partial_malformed",
                })
            elif role == "dual_annotation_file":
                dual_annotation_files.append({
                    "rel_path": rel_path,
                    "sha256": file_hash,
                    "record_count": len(records),
                })
                file_inventory.append({
                    "rel_path": rel_path,
                    "role": "dual_annotation_file",
                    "sha256": file_hash,
                    "byte_size": fsize,
                    "source_format": ext.lstrip("."),
                    "has_native_pages": False,
                    "status": "ok",
                })
            else:
                # Treat as source document or source CSV table
                if ext in (".csv", ".tsv"):
                    src = parse_csv_table_source(base_sid, rel_path, text, raw_bytes, "\t" if ext == ".tsv" else ",")
                else:
                    src = parse_structured_json_source(base_sid, rel_path, obj, raw_bytes)
                sources[base_sid] = src
                file_inventory.append({
                    "rel_path": rel_path,
                    "role": "source_document",
                    "source_id": base_sid,
                    "sha256": file_hash,
                    "byte_size": fsize,
                    "source_format": src["source_format"],
                    "has_native_pages": src["has_native_pages"],
                    "status": src["status"],
                })
            continue

        # Fallback: inspect if UTF-8 text or binary
        if b"\x00" in raw_bytes[:4096]:
            intake_warnings.append(f"Non-text binary artifact cataloged (not indexed as text): {rel_path}")
            file_inventory.append({
                "rel_path": rel_path,
                "role": "binary_other",
                "sha256": file_hash,
                "byte_size": fsize,
                "source_format": ext.lstrip(".") or "binary",
                "has_native_pages": False,
                "status": "unindexed_binary",
            })
        else:
            text = raw_bytes.decode("utf-8", errors="replace")
            src = parse_text_or_markdown_source(base_sid, rel_path, text, raw_bytes, "text")
            sources[base_sid] = src
            file_inventory.append({
                "rel_path": rel_path,
                "role": "source_document",
                "source_id": base_sid,
                "sha256": file_hash,
                "byte_size": fsize,
                "source_format": "text",
                "has_native_pages": False,
                "status": src["status"],
            })

    # Determine operational mode & critical alerts
    has_sources = len(sources) > 0
    has_predictions = len(prediction_files) > 0
    any_native_pages = any(s.get("has_native_pages") for s in sources.values())
    total_existing_items = sum(b["item_count"] for b in existing_benchmarks)

    if not has_sources:
        detected_mode = "no_sources"
    elif has_predictions:
        detected_mode = "full_evaluation"
    else:
        detected_mode = "benchmark_draft_or_audit"

    critical_alerts: List[str] = []
    if has_sources and not any_native_pages:
        critical_alerts.append(
            "NON_PDF_SOURCES_ONLY: Provided sources are paragraph/table text without native PDF pages. "
            "Use exact paragraph/section/table/row locators; DO NOT emit fabricated PDF page numbers."
        )
    if not has_predictions:
        critical_alerts.append(
            "NO_PREDICTION_FILES: Zero candidate system prediction files found in /input/. "
            "Do NOT fabricate model scores or leaderboard numbers; mark automated system evaluation as [NOT_EXECUTED]."
        )
    if all_leakage_alerts:
        critical_alerts.append(f"LEAKAGE_DETECTED: {len(all_leakage_alerts)} potential leakage alert(s) found.")
    if case_data.get("domain") or case_data.get("domain_label") or case_data.get("topic"):
        critical_alerts.append(
            "ADVISORY_LABEL_ONLY: Verify domain facts exclusively from actual source bytes, never from metadata labels."
        )

    intake_status = "ok"
    if intake_errors:
        intake_status = "degraded"
    elif not has_sources and not existing_benchmarks:
        intake_status = "empty_input"

    bench_index = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "input_dir": str(input_dir),
        "intake_status": intake_status,
        "case_id": case_id,
        "output_contract_keys": output_contract_keys,
        "output_contract_raw": output_contract_raw,
        "available_backends": backends,
        "detected_mode": detected_mode,
        "file_inventory": file_inventory,
        "sources": sources,
        "existing_benchmarks": existing_benchmarks,
        "prior_benchmarks": prior_benchmarks,
        "prediction_files": prediction_files,
        "dual_annotation_files": dual_annotation_files,
        "leakage_alerts": all_leakage_alerts,
        "intake_warnings": intake_warnings,
        "intake_errors": intake_errors,
        "critical_alerts": critical_alerts,
    }

    case_brief = {
        "schema_version": "1.0",
        "generated_at_utc": bench_index["generated_at_utc"],
        "intake_status": intake_status,
        "case_id": case_id,
        "detected_mode": detected_mode,
        "has_predictions": has_predictions,
        "any_native_pages": any_native_pages,
        "output_contract_keys": output_contract_keys,
        "source_summary": [
            {
                "source_id": sid,
                "rel_path": s["rel_path"],
                "source_format": s["source_format"],
                "has_native_pages": s["has_native_pages"],
                "passage_count": len(s["passages"]),
                "table_count": len(s["tables"]),
                "sha256": s["sha256"],
                "status": s["status"],
                "garble_warnings": s["garble_warnings"],
            }
            for sid, s in sources.items()
        ],
        "existing_benchmark_summary": [
            {
                "rel_path": b["rel_path"],
                "item_count": b["item_count"],
                "duplicate_count": len(b["duplicates"]),
                "leakage_count": len(b["leakage_alerts"]),
                "incomplete_item_count": len(b["completeness_issues"]),
            }
            for b in existing_benchmarks
        ],
        "total_existing_items": total_existing_items,
        "prior_benchmark_files": [b["rel_path"] for b in prior_benchmarks],
        "prediction_systems": prediction_files,
        "dual_annotation_files": dual_annotation_files,
        "task_md_excerpt": task_md_text[:1500] if task_md_text else "[NOT_PROVIDED]",
        "critical_alerts": critical_alerts,
        "intake_warnings": intake_warnings,
        "intake_errors": intake_errors,
    }

    (work_dir / "bench_index.json").write_text(
        json.dumps(bench_index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (work_dir / "case_brief.json").write_text(
        json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return bench_index, case_brief


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic intake, multi-format source locator indexing, and leakage preflight for scientific reading benchmarks."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, sources, drafts, predictions.")
    ap.add_argument("--work-dir", default="/app/work", help="Scratch work directory for bench_index.json and case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--max-file-mb", type=float, default=50.0, help="Maximum single input file size in MB (default: 50).")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    work_dir = Path(args.work_dir)
    case_json = Path(args.case_json) if args.case_json else None
    task_md = Path(args.task_md) if args.task_md else None

    _, brief = run_intake(input_dir, work_dir, case_json, task_md, args.max_file_mb)
    print(
        f"[INTAKE:{brief['intake_status'].upper()}] case_id={brief['case_id']} mode={brief['detected_mode']} "
        f"sources={len(brief['source_summary'])} existing_items={brief['total_existing_items']} "
        f"predictions={len(brief['prediction_systems'])} warnings={len(brief['intake_warnings'])} "
        f"errors={len(brief['intake_errors'])}"
    )
    for alert in brief["critical_alerts"]:
        print(f"  ALERT: {alert}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
