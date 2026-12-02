#!/usr/bin/env python3
"""Deterministic intake extractor and bibliography/constraint indexer for thesis proposals
and research plans (开题报告与研究计划书).

Reads /input/case.json, /input/task.md, and all actual source files under --input-dir
(PDF, Markdown, TXT, TeX, BibTeX, RIS, JSON, YAML, CSV/TSV, DOCX) with zero-dependency
Python 3.8+ stdlib baselines and graceful optional-library accelerations.

Outputs:
  - <work-dir>/proposal_index.json  (full grounded source index, citations, constraints, facts)
  - <work-dir>/case_brief.json      (compact executive brief + missingness/conflict checklist)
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
from collections import Counter, defaultdict
from datetime import datetime, timezone


TEXT_EXTS = {".md", ".markdown", ".txt", ".tex", ".rst", ".log", ".org"}
DATA_EXTS = {".json", ".yaml", ".yml", ".csv", ".tsv"}
BIB_EXTS = {".bib", ".ris"}
DOC_EXTS = {".pdf", ".docx"}
IGNORED_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}

CID_PATTERN = re.compile(r"\(cid:\d+\)")
PUA_PATTERN = re.compile(r"[\uE000-\uF8FF]")


def read_text_with_fallback(path):
    """Read text file cleanly, returning (text, encoding_used, warnings)."""
    warnings = []
    raw = open(path, "rb").read()
    if b"\x00" in raw:
        return None, "binary", ["File contains NUL bytes; treated as binary."]
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc not in ("utf-8", "utf-8-sig"):
                warnings.append(f"Decoded using fallback encoding '{enc}'.")
            return text.replace("\r\n", "\n").replace("\r", "\n"), enc, warnings
        except UnicodeDecodeError:
            continue
    return None, "undecodable", ["Unable to decode text with standard encodings."]


def parse_simple_yaml(text):
    """Minimal stdlib YAML subset parser fallback (flat/nested key: value and lists)."""
    root = {}
    stack = [(-1, root)]
    lines = text.splitlines()
    for line_idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if stripped.startswith("- "):
            val = stripped[2:].strip().strip("'\"")
            if isinstance(parent, list):
                parent.append(val)
            elif isinstance(parent, dict):
                parent.setdefault("_items", []).append(val)
        elif ":" in stripped:
            key, _, val = stripped.partition(":")
            key = key.strip().strip("'\"")
            val = val.strip()
            if val == "":
                new_container = {}
                for nxt in lines[line_idx + 1:]:
                    ns = nxt.strip()
                    if not ns or ns.startswith("#"):
                        continue
                    if ns.startswith("- "):
                        new_container = []
                    break
                if isinstance(parent, dict):
                    parent[key] = new_container
                    stack.append((indent, new_container))
            else:
                val_clean = val.strip("'\"")
                if val_clean.lower() in ("true", "false"):
                    val_parsed = val_clean.lower() == "true"
                elif re.fullmatch(r"-?\d+", val_clean):
                    val_parsed = int(val_clean)
                elif re.fullmatch(r"-?\d+\.\d+", val_clean):
                    val_parsed = float(val_clean)
                else:
                    val_parsed = val_clean
                if isinstance(parent, dict):
                    parent[key] = val_parsed
    return root


def extract_docx(path, rel_path):
    """Extract paragraphs and tables from DOCX using python-docx or stdlib zipfile+XML."""
    blocks = []
    warnings = []
    backend = "stdlib_zipxml"
    try:
        import docx  # type: ignore

        doc = docx.Document(path)
        backend = "python-docx"
        for i, para in enumerate(doc.paragraphs, 1):
            t = para.text.strip()
            if t:
                blocks.append({
                    "locator": f"{rel_path}:para{i}",
                    "kind": "paragraph",
                    "text": t,
                })
        for ti, table in enumerate(doc.tables, 1):
            for ri, row in enumerate(table.rows, 1):
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    blocks.append({
                        "locator": f"{rel_path}:table{ti}-row{ri}",
                        "kind": "table_row",
                        "text": " | ".join(cells),
                    })
        return blocks, backend, warnings
    except Exception:
        pass

    # Stdlib fallback via word/document.xml
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return [], "stdlib_zipxml_failed", ["DOCX archive missing word/document.xml."]
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        p_idx = 0
        for p in root.findall(".//w:body/w:p", ns):
            p_idx += 1
            texts = [el.text for el in p.findall(".//w:t", ns) if el.text]
            joined = "".join(texts).strip()
            if joined:
                blocks.append({
                    "locator": f"{rel_path}:para{p_idx}",
                    "kind": "paragraph",
                    "text": joined,
                })
        t_idx = 0
        for tbl in root.findall(".//w:body/w:tbl", ns):
            t_idx += 1
            for r_idx, tr in enumerate(tbl.findall(".//w:tr", ns), 1):
                row_cells = []
                for tc in tr.findall(".//w:tc", ns):
                    c_texts = [el.text for el in tc.findall(".//w:t", ns) if el.text]
                    row_cells.append("".join(c_texts).strip())
                if any(row_cells):
                    blocks.append({
                        "locator": f"{rel_path}:table{t_idx}-row{r_idx}",
                        "kind": "table_row",
                        "text": " | ".join(row_cells),
                    })
        return blocks, backend, warnings
    except Exception as exc:
        return [], "docx_failed", [f"Failed to read DOCX ({exc})."]


def extract_pdf(path, rel_path):
    """Multi-backend PDF text extraction: pymupdf -> fitz -> pdfplumber -> pypdf -> pdftotext."""
    pages_text = []
    warnings = []
    backend = None

    # 1. pymupdf / fitz
    for mod_name in ("pymupdf", "fitz"):
        try:
            mod = __import__(mod_name)
            doc = mod.open(path)
            for idx, page in enumerate(doc, 1):
                pages_text.append((idx, page.get_text("text") or ""))
            doc.close()
            backend = mod_name
            break
        except Exception:
            continue

    # 2. pdfplumber
    if backend is None:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(path) as pdf:
                for idx, page in enumerate(pdf.pages, 1):
                    pages_text.append((idx, page.extract_text() or ""))
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf / PyPDF2
    if backend is None:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(path)
                for idx, page in enumerate(reader.pages, 1):
                    pages_text.append((idx, page.extract_text() or ""))
                backend = mod_name
                break
            except Exception:
                continue

    # 4. pdftotext CLI
    if backend is None and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", path, "-"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout is not None:
                raw_pages = proc.stdout.split("\f")
                if raw_pages and raw_pages[-1].strip() == "":
                    raw_pages = raw_pages[:-1]
                for idx, pg in enumerate(raw_pages, 1):
                    pages_text.append((idx, pg))
                backend = "pdftotext"
        except Exception as exc:
            warnings.append(f"pdftotext failed: {exc}")

    if backend is None:
        return (
            [{
                "locator": f"{rel_path}:p1",
                "kind": "unreadable",
                "text": f"[UNREADABLE:{rel_path}] No PDF backend available.",
            }],
            "none",
            [f"[UNREADABLE:{rel_path}] No PDF backend (pymupdf/pdfplumber/pypdf/pdftotext) succeeded."],
        )

    blocks = []
    for pno, ptext in pages_text:
        cleaned = ptext.replace("\r\n", "\n").strip()
        if not cleaned:
            warnings.append(
                f"[UNREADABLE:{rel_path}:p{pno}] Page {pno} yielded empty text (possible scanned image; OCR needed)."
            )
            blocks.append({
                "locator": f"{rel_path}:p{pno}",
                "kind": "unreadable_page",
                "page": pno,
                "text": f"[UNREADABLE:{rel_path}:p{pno}]",
            })
            continue
        cid_hits = len(CID_PATTERN.findall(cleaned))
        pua_hits = len(PUA_PATTERN.findall(cleaned))
        if cid_hits > 0 or pua_hits > 3:
            warnings.append(
                f"[GARBLED_GLYPHS:{rel_path}:p{pno}] Detected cid={cid_hits}, pua={pua_hits} glyphs."
            )
        blocks.append({
            "locator": f"{rel_path}:p{pno}",
            "kind": "pdf_page",
            "text": cleaned,
            "page": pno,
            "garbled_glyphs": cid_hits + pua_hits,
        })
    return blocks, backend, warnings


def chunk_lines(text, rel_path, max_chunk_lines=40):
    """Split text into stable line-numbered chunks."""
    lines = text.split("\n")
    blocks = []
    n = len(lines)
    i = 0
    while i < n:
        end = min(i + max_chunk_lines, n)
        chunk_text = "\n".join(lines[i:end]).strip()
        if chunk_text:
            blocks.append({
                "locator": f"{rel_path}:L{i + 1}-L{end}",
                "kind": "text_chunk",
                "start_line": i + 1,
                "end_line": end,
                "text": chunk_text,
            })
        i = end
    return blocks


def parse_bibtex(text, rel_path):
    """Deterministic BibTeX parser preserving source line locators."""
    entries = []
    lines = text.split("\n")
    # Build char offset -> line number index
    line_starts = []
    pos = 0
    for ln in lines:
        line_starts.append(pos)
        pos += len(ln) + 1

    def offset_to_line(off):
        lo, hi = 0, len(line_starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if line_starts[mid] <= off:
                lo = mid + 1
            else:
                hi = mid - 1
        return max(1, hi + 1)

    entry_header = re.compile(r"@([a-zA-Z]+)\s*\{\s*([^,\s]+)\s*,", re.S)
    idx = 0
    while True:
        m = entry_header.search(text, idx)
        if not m:
            break
        etype = m.group(1).lower()
        cite_key = m.group(2).strip()
        start_off = m.start()
        if etype in ("comment", "preamble", "string"):
            idx = m.end()
            continue
        # Match balanced braces
        depth = 0
        j = text.find("{", m.start())
        end_off = len(text)
        while j < len(text):
            ch = text[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end_off = j + 1
                    break
            j += 1
        body = text[m.end():end_off - 1]
        fields = {}
        # Parse field = {val} or "val" or bare digits
        fpat = re.compile(r"([a-zA-Z0-9_-]+)\s*=\s*", re.S)
        fpos = 0
        while True:
            fm = fpat.search(body, fpos)
            if not fm:
                break
            fname = fm.group(1).lower()
            vstart = fm.end()
            while vstart < len(body) and body[vstart].isspace():
                vstart += 1
            if vstart >= len(body):
                break
            if body[vstart] == "{":
                d = 0
                k = vstart
                while k < len(body):
                    if body[k] == "{":
                        d += 1
                    elif body[k] == "}":
                        d -= 1
                        if d == 0:
                            break
                    k += 1
                val = body[vstart + 1:k]
                fpos = k + 1
            elif body[vstart] == '"':
                k = vstart + 1
                while k < len(body):
                    if body[k] == '"' and body[k - 1] != "\\":
                        break
                    k += 1
                val = body[vstart + 1:k]
                fpos = k + 1
            else:
                k = vstart
                while k < len(body) and body[k] not in ",\n}":
                    k += 1
                val = body[vstart:k]
                fpos = k + 1
            fields[fname] = re.sub(r"\s+", " ", val.replace("{", "").replace("}", "")).strip()

        sl = offset_to_line(start_off)
        el = offset_to_line(end_off - 1)
        year_m = re.search(r"(19|20)\d{2}", fields.get("year", ""))
        year_val = int(year_m.group(0)) if year_m else None
        entries.append({
            "cite_key": cite_key,
            "entry_type": etype,
            "title": fields.get("title", ""),
            "authors": fields.get("author", ""),
            "year": year_val,
            "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher", ""),
            "doi": fields.get("doi", ""),
            "url": fields.get("url", ""),
            "source_locator": f"{rel_path}:L{sl}-L{el}",
            "origin": "bibtex",
        })
        idx = end_off
    return entries


def parse_ris(text, rel_path):
    """Deterministic RIS bibliography parser preserving source line locators."""
    entries = []
    cur = None
    start_line = 1
    for lno, line in enumerate(text.split("\n"), 1):
        m = re.match(r"^([A-Z0-9]{2})\s*-\s*(.*)$", line.strip())
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"authors": [], "title": "", "year": None, "venue": "", "doi": "", "id": "", "type": val}
            start_line = lno
        elif tag == "ER" and cur is not None:
            cite_key = cur["id"] or _synth_author_year_key(cur["authors"], cur["year"], len(entries) + 1)
            entries.append({
                "cite_key": cite_key,
                "entry_type": cur["type"].lower(),
                "title": cur["title"],
                "authors": "; ".join(cur["authors"]),
                "year": cur["year"],
                "venue": cur["venue"],
                "doi": cur["doi"],
                "url": "",
                "source_locator": f"{rel_path}:L{start_line}-L{lno}",
                "origin": "ris",
            })
            cur = None
        elif cur is not None:
            if tag in ("AU", "A1"):
                cur["authors"].append(val)
            elif tag in ("TI", "T1") and not cur["title"]:
                cur["title"] = val
            elif tag in ("PY", "Y1") and cur["year"] is None:
                ym = re.search(r"(19|20)\d{2}", val)
                if ym:
                    cur["year"] = int(ym.group(0))
            elif tag in ("JO", "JF", "T2") and not cur["venue"]:
                cur["venue"] = val
            elif tag == "DO" and not cur["doi"]:
                cur["doi"] = val
            elif tag == "ID" and not cur["id"]:
                cur["id"] = val
    return entries


def _synth_author_year_key(authors, year, seq):
    if isinstance(authors, list):
        first = authors[0] if authors else ""
    else:
        first = re.split(r"\s+and\s+|[,;，、]", str(authors))[0] if authors else ""
    surname = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]", "", first.strip().split()[-1] if first.strip() else "")
    if not surname:
        surname = f"ref{seq}"
    return f"{surname.lower()}{year or 'nd'}"


def extract_text_references(text, rel_path, base_locator=None):
    """Extract reference list entries from Markdown/TXT/PDF/DOCX text."""
    entries = []
    lines = text.split("\n")
    in_ref_section = False
    for idx, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^(#{1,4}\s*)?(参考文献|References|Bibliography|文献列表|主要参考文献|核心文献)\s*[:：]?\s*$", line, re.I):
            in_ref_section = True
            continue
        if in_ref_section and re.match(r"^#{1,3}\s+[^#]", line):
            in_ref_section = False
            continue
        # Match numbered reference lines: [1] Author (2023). Title... or 1. Author...
        m = re.match(r"^(?:\[(\d+)\]|(\d+)\.)\s+(.{15,})$", line)
        # Also match bulleted reference lines inside a reference section
        mb = re.match(r"^[-*]\s+(?:\[([A-Za-z0-9_:-]+)\]\s+)?(.{15,})$", line) if in_ref_section else None
        if not m and not mb:
            continue
        ref_num = None
        explicit_key = None
        body = ""
        if m:
            ref_num = m.group(1) or m.group(2)
            body = m.group(3).strip()
            # Only treat numbered lines outside reference section as references if they contain a year (19xx/20xx)
            if not in_ref_section and not re.search(r"\b(19|20)\d{2}\b", body):
                continue
            # Avoid picking up schedule/requirement lines like "1. 2026年完成..."
            if not in_ref_section and re.search(r"(阶段|月份|目标|任务|要求|里程碑|问题|第[一二三四]章)", body[:30]):
                continue
        elif mb:
            explicit_key = mb.group(1)
            body = mb.group(2).strip()
            if not re.search(r"\b(19|20)\d{2}\b", body):
                continue

        ym = re.search(r"\b((?:19|20)\d{2})\b", body)
        year = int(ym.group(1)) if ym else None
        doi_m = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", body)
        doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""

        # Heuristic split for authors & title supporting GB/T 7714, IEEE, and APA
        authors = ""
        title = body
        venue = ""
        gbt_m = re.match(r"^([^.。]{2,80})[.。]\s*([^.。]{4,200}?)(?:\[[A-Z/]+\])?[.。]\s*(.*)$", body)
        if gbt_m and not re.search(r"\b(19|20)\d{2}\b", gbt_m.group(1)):
            authors = gbt_m.group(1).strip()
            title = gbt_m.group(2).strip()
            venue = gbt_m.group(3).strip()[:120]
        elif ym:
            before_y = body[:ym.start()].strip(" (（.,;:-")
            after_y = body[ym.end():].strip(" )）.,;:-")
            if before_y and len(before_y) <= 120 and "." not in before_y and "。" not in before_y:
                authors = before_y
                parts_after = re.split(r"[.。]", after_y, maxsplit=1)
                title = parts_after[0].strip() if parts_after else after_y[:140]
                venue = parts_after[1].strip()[:120] if len(parts_after) > 1 else ""
            else:
                parts = re.split(r"[.。]", body)
                if len(parts) >= 2:
                    authors = parts[0].strip()
                    title = parts[1].strip()
                    venue = parts[2].strip()[:120] if len(parts) >= 3 else ""
        loc = base_locator if base_locator else f"{rel_path}:L{idx}"
        ckey = explicit_key or (f"ref_{ref_num}" if ref_num else _synth_author_year_key(authors, year, len(entries) + 1))
        entries.append({
            "cite_key": ckey,
            "ref_number": int(ref_num) if ref_num and ref_num.isdigit() else None,
            "entry_type": "text_ref",
            "title": title,
            "authors": authors,
            "year": year,
            "venue": venue,
            "doi": doi,
            "url": "",
            "raw_text": body,
            "source_locator": loc,
            "origin": "text_ref_list",
        })
    return entries


def extract_author_surnames(authors_str):
    """Extract normalized first-author surname tokens (English and Chinese) for citation matching."""
    if not authors_str:
        return []
    tokens = []
    # Split multiple authors (supporting BibTeX 'and', ',', ';', Chinese punctuation)
    parts = re.split(r"\s+and\s+|\s*&\s*|;|；|、", authors_str)
    first = parts[0].strip()
    # If Chinese comma-separated authors like "张三, 李四"
    if "," in first and re.search(r"[\u4e00-\u9fff]", first):
        cparts = [p.strip() for p in re.split(r"[,，]", first) if p.strip()]
        first = cparts[0]
        if len(cparts) >= 2:
            parts = cparts
    if "," in first:
        surname = first.split(",")[0].strip()
    else:
        clean_first = re.sub(r"(et\s+al\.?|等)$", "", first, flags=re.I).strip()
        words = clean_first.split()
        if words and re.search(r"[\u4e00-\u9fff]", clean_first):
            surname = clean_first
        elif len(words) >= 2 and all(len(w.rstrip(".")) == 1 for w in words[1:]):
            # GB/T 7714 style: "Severson K A" -> surname is first token
            surname = words[0]
        elif words:
            surname = words[-1]
        else:
            surname = clean_first
    if surname:
        # Strip trailing single-letter initials if comma split yielded "Severson K A"
        sw = surname.split()
        if len(sw) >= 2 and all(len(w.rstrip(".")) == 1 for w in sw[1:]):
            surname = sw[0]
        tokens.append(surname.strip("., "))
    if len(parts) >= 2:
        sec = parts[1].strip()
        if re.search(r"[\u4e00-\u9fff]", sec):
            s2 = re.sub(r"(等)$", "", sec).strip()
        else:
            s2 = sec.split(",")[0].strip() if "," in sec else (sec.split()[-1] if sec.split() else "")
        if s2:
            tokens.append(s2.strip("., "))
    return [t for t in tokens if len(t) >= 2]


def normalize_title(title):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (title or "").lower())


def audit_literature_pool(raw_entries, all_text_blocks):
    """Deduplicate, assign canonical ref_ids & accepted cite keys, and audit literature quality."""
    # Prioritize structured bibliography formats over heuristic text reference lists
    origin_rank = {"bibtex": 0, "ris": 1, "json_ref_list": 2, "csv_ref_table": 3, "text_ref_list": 4}
    ordered_entries = sorted(raw_entries, key=lambda e: origin_rank.get(e.get("origin", ""), 5))

    pool = []
    seen_title = {}
    seen_doi = {}
    seen_key = {}
    duplicates = []

    for e in ordered_entries:
        nt = normalize_title(e.get("title", ""))
        ndoi = (e.get("doi") or "").lower().strip()
        ck = (e.get("cite_key") or "").strip()

        dup_of = None
        if ndoi and ndoi in seen_doi:
            dup_of = seen_doi[ndoi]
        elif nt and len(nt) >= 12 and nt in seen_title:
            dup_of = seen_title[nt]
        elif ck and ck in seen_key and not ck.startswith("ref_"):
            dup_of = seen_key[ck]

        if dup_of is not None:
            duplicates.append({
                "duplicate_locator": e["source_locator"],
                "original_ref_id": dup_of["ref_id"],
                "original_locator": dup_of["source_locator"],
                "title": e.get("title", ""),
                "cite_key": ck,
            })
            # Merge extra keys/metadata into original
            if ck and ck not in dup_of["accepted_keys"]:
                dup_of["accepted_keys"].append(ck)
            if e.get("ref_number") is not None and f"[{e['ref_number']}]" not in dup_of["accepted_keys"]:
                dup_of["accepted_keys"].append(f"[{e['ref_number']}]")
            continue

        ref_id = f"LIT-{len(pool) + 1:03d}"
        surnames = extract_author_surnames(e.get("authors", ""))
        accepted_keys = []
        if ck:
            accepted_keys.append(ck)
        if e.get("ref_number") is not None:
            accepted_keys.append(f"[{e['ref_number']}]")
        if surnames and e.get("year"):
            y = e["year"]
            accepted_keys.append(f"{surnames[0]} ({y})")
            accepted_keys.append(f"{surnames[0]} et al., {y}")
            accepted_keys.append(f"{surnames[0]}, {y}")
            if re.search(r"[\u4e00-\u9fff]", surnames[0]):
                accepted_keys.append(f"{surnames[0]}等, {y}")
                accepted_keys.append(f"{surnames[0]}等 ({y})")
            if len(surnames) >= 2:
                accepted_keys.append(f"{surnames[0]} & {surnames[1]}, {y}")

        rec = {
            "ref_id": ref_id,
            "cite_key": ck,
            "ref_number": e.get("ref_number"),
            "title": e.get("title", ""),
            "authors": e.get("authors", ""),
            "first_author_surnames": surnames,
            "year": e.get("year"),
            "venue": e.get("venue", ""),
            "doi": e.get("doi", ""),
            "url": e.get("url", ""),
            "origin": e.get("origin", ""),
            "source_locator": e["source_locator"],
            "accepted_keys": list(dict.fromkeys(accepted_keys)),
        }
        pool.append(rec)
        if ndoi:
            seen_doi[ndoi] = rec
        if nt and len(nt) >= 12:
            seen_title[nt] = rec
        if ck:
            seen_key[ck] = rec

    years = [r["year"] for r in pool if isinstance(r.get("year"), int)]
    year_hist = dict(sorted(Counter(years).items()))
    incomplete = []
    for r in pool:
        missing_meta = [k for k in ("title", "authors", "year") if not r.get(k)]
        if missing_meta:
            incomplete.append({
                "ref_id": r["ref_id"],
                "cite_key": r["cite_key"],
                "missing_metadata": missing_meta,
                "source_locator": r["source_locator"],
            })

    # Detect dangling \cite{key} in input source notes/tex
    known_keys_lower = {k.lower() for r in pool for k in r["accepted_keys"]}
    dangling_in_input = []
    for blk in all_text_blocks:
        for m in re.finditer(r"\\cite[a-z]*\{([^}]+)\}", blk["text"]):
            for k in m.group(1).split(","):
                kc = k.strip()
                if kc and kc.lower() not in known_keys_lower:
                    dangling_in_input.append({"key": kc, "locator": blk["locator"]})

    ref_year = max(years) if years else datetime.now(timezone.utc).year
    recent_cnt = sum(1 for y in years if y >= ref_year - 4)
    audit = {
        "total_unique_entries": len(pool),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "year_min": min(years) if years else None,
        "year_max": max(years) if years else None,
        "year_histogram": year_hist,
        "recent_5yr_count": recent_cnt,
        "recent_5yr_ratio": round(recent_cnt / len(years), 3) if years else 0.0,
        "incomplete_metadata_count": len(incomplete),
        "incomplete_metadata": incomplete,
        "dangling_cite_keys_in_input": dangling_in_input,
    }
    return pool, audit


def extract_constraints_and_facts(all_blocks):
    """Extract proposal constraints, resources, preliminary progress, conflicts, and numeric facts."""
    constraints = {
        "degree_or_program": [],
        "timeline_horizon": [],
        "budget_funding": [],
        "datasets_and_samples": [],
        "equipment_and_compute": [],
        "personnel_and_roles": [],
        "preliminary_progress": [],
        "ethics_compliance": [],
        "institutional_requirements": [],
        "candidate_topic_and_scope": [],
    }
    grounded_facts = []

    # Regex patterns (bilingual Chinese + English)
    p_degree = re.compile(
        r"(博士学位论文|硕士学位论文|本科毕业论文|博士开题|硕士开题|开题报告|研究计划书|"
        r"国家自然科学基金|面上项目|青年科学基金|重点研发计划|博士后基金|"
        r"Ph\.?D\.?\s+(?:thesis|dissertation|proposal)|Master'?s\s+thesis|NSF|NIH|ERC|research\s+proposal)",
        re.I,
    )
    p_horizon_months = re.compile(
        r"(?:研究周期|项目周期|执行期|学制|完成周期|周期|期限|工期|duration|horizon|timeline|period|window)"
        r"[^。\n;；]{0,25}?(\d+(?:\.\d+)?)\s*(个月|月|年|季度|months?|years?|quarters?)",
        re.I,
    )
    p_horizon_range = re.compile(
        r"(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*月?\s*(?:至|到|~|—|–|-|to)\s*(20\d{2})\s*[年\-/.]\s*(\d{1,2})\s*月?",
        re.I,
    )
    p_budget = re.compile(
        r"(?:经费|预算|资助金额|资金|总额|budget|funding|grant\s+cap|total\s+cost)"
        r"[^。\n;；]{0,25}?([¥￥$€]?\s*\d[\d,]*(?:\.\d+)?\s*(?:万元|万|元|k|K|M|million|CNY|RMB|USD|EUR)?)",
        re.I,
    )
    p_dataset = re.compile(
        r"(?:数据集|样本量|队列|语料|观测数据|实测数据|dataset|corpus|cohort|sample\s+size|n\s*=\s*\d+)",
        re.I,
    )
    p_equip = re.compile(
        r"(?:GPU|A100|H100|V100|RTX\s*\d+|算力|集群|服务器|工作站|实验平台|仪器|设备|测序仪|质谱|"
        r"cluster|compute|workstation|instrument|laboratory\s+equipment|equipment)",
        re.I,
    )
    p_person = re.compile(
        r"(?:团队|人员|课题组|导师|研究生|博士生|硕士生|实验员|负责人|PI|co-PI|advisor|supervisor|personnel|team\s+size|researcher)",
        re.I,
    )
    p_prelim = re.compile(
        r"(?:前期基础|前期实验|预实验|初步结果|已有基础|原型系统|已完成|pilot\s+(?:study|experiment|data|results?)|"
        r"preliminary\s+(?:results?|experiments?|findings?|data|work)|existing\s+prototype)",
        re.I,
    )
    p_ethics = re.compile(
        r"(?:伦理审查|伦理委员会|知情同意|隐私保护|数据脱敏|生物安全|合规|IRB|ethics\s+(?:approval|review|committee)|"
        r"GDPR|HIPAA|informed\s+consent|biosafety|compliance)",
        re.I,
    )
    p_inst = re.compile(
        r"(?:字数|页数|章节|格式要求|参考文献格式|答辩|查重|盲审|GB/T\s*7714|APA|IEEE|"
        r"word\s+count|page\s+limit|formatting|defense|committee|template)",
        re.I,
    )
    p_topic = re.compile(
        r"(?:题目|拟定题目|研究方向|选题|课题名称|title|proposed\s+title|research\s+topic|scope)\s*[:：]\s*(.+)",
        re.I,
    )

    # Numeric fact extractor for Script 3 grounding
    p_num = re.compile(
        r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|％|万元|万|元|个月|月|年|天|小时|样本|例|篇|项|GB|TB|MB|ms|s|Hz|kHz|MHz|GHz|nm|mm|cm|kg|mg|USD|CNY|RMB|EUR)?(?![A-Za-z0-9_])"
    )

    seen_fact = set()
    for blk in all_blocks:
        loc = blk["locator"]
        text = blk["text"]
        for line in text.split("\n"):
            s = line.strip()
            if not s or s.startswith("[UNREADABLE:"):
                continue

            if p_degree.search(s):
                constraints["degree_or_program"].append({"text": s[:240], "locator": loc})

            for m in p_horizon_months.finditer(s):
                val = float(m.group(1))
                unit = m.group(2).lower()
                months = val
                if unit in ("年", "year", "years"):
                    months = val * 12.0
                elif unit in ("季度", "quarter", "quarters"):
                    months = val * 3.0
                constraints["timeline_horizon"].append({
                    "months": round(months, 2),
                    "raw": m.group(0),
                    "text": s[:240],
                    "locator": loc,
                })

            for m in p_horizon_range.finditer(s):
                y1, m1, y2, m2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                if 1 <= m1 <= 12 and 1 <= m2 <= 12 and (y2 > y1 or (y2 == y1 and m2 >= m1)):
                    span = (y2 - y1) * 12 + (m2 - m1) + 1
                    constraints["timeline_horizon"].append({
                        "months": float(span),
                        "start": f"{y1:04d}-{m1:02d}",
                        "end": f"{y2:04d}-{m2:02d}",
                        "raw": m.group(0),
                        "text": s[:240],
                        "locator": loc,
                    })

            for m in p_budget.finditer(s):
                raw_amt = m.group(1).strip()
                norm_val = normalize_currency_value(raw_amt)
                constraints["budget_funding"].append({
                    "raw_amount": raw_amt,
                    "normalized_cny_or_unit": norm_val,
                    "text": s[:240],
                    "locator": loc,
                })

            if p_dataset.search(s):
                constraints["datasets_and_samples"].append({"text": s[:240], "locator": loc})
            if p_equip.search(s):
                constraints["equipment_and_compute"].append({"text": s[:240], "locator": loc})
            if p_person.search(s):
                constraints["personnel_and_roles"].append({"text": s[:240], "locator": loc})
            if p_prelim.search(s):
                # Exclude explicit statements saying NO preliminary results exist or prohibiting fabrication
                if not re.search(
                    r"(暂无前期|无前期|尚无预实验|未开展预实验|严禁编造|不得编造|禁止编造|切勿编造|不可编造|"
                    r"no\s+preliminary|no\s+pilot|not\s+yet\s+conducted|do\s+not\s+fabricate|never\s+fabricate|must\s+not\s+fabricate)",
                    s,
                    re.I,
                ):
                    constraints["preliminary_progress"].append({"text": s[:240], "locator": loc})
            if p_ethics.search(s):
                constraints["ethics_compliance"].append({"text": s[:240], "locator": loc})
            if p_inst.search(s):
                constraints["institutional_requirements"].append({"text": s[:240], "locator": loc})
            tm = p_topic.search(s)
            if tm:
                constraints["candidate_topic_and_scope"].append({"topic": tm.group(1).strip()[:240], "locator": loc})

            # Record grounded numeric facts
            for nm in p_num.finditer(s):
                num_str = nm.group(1).replace(",", "")
                unit = (nm.group(2) or "").strip()
                key = (num_str, unit, loc)
                if key not in seen_fact:
                    seen_fact.add(key)
                    grounded_facts.append({
                        "value": num_str,
                        "unit": unit,
                        "context": s[:220],
                        "locator": loc,
                    })

    # Detect conflicts in timeline_horizon and budget_funding
    conflicts = []
    horizons = sorted({round(h["months"], 1) for h in constraints["timeline_horizon"] if h.get("months")})
    if len(horizons) > 1:
        conflicts.append({
            "field": "timeline_horizon",
            "tag": "[SOURCE_CONFLICT:timeline_horizon]",
            "distinct_values_months": horizons,
            "evidence": constraints["timeline_horizon"][:6],
        })

    budgets = sorted({
        round(b["normalized_cny_or_unit"], 2)
        for b in constraints["budget_funding"]
        if isinstance(b.get("normalized_cny_or_unit"), (int, float))
    })
    if len(budgets) > 1:
        conflicts.append({
            "field": "budget_funding",
            "tag": "[SOURCE_CONFLICT:budget_funding]",
            "distinct_values": budgets,
            "evidence": constraints["budget_funding"][:6],
        })

    return constraints, grounded_facts, conflicts


def normalize_currency_value(raw_amt):
    """Best-effort numeric normalization for budget comparison (returns float or None)."""
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)", raw_amt)
    if not m:
        return None
    val = float(m.group(1).replace(",", ""))
    low = raw_amt.lower()
    if "万元" in raw_amt or "万" in raw_amt:
        return val * 10000.0
    if "million" in low or re.search(r"\d\s*m\b", low):
        return val * 1000000.0
    if re.search(r"\d\s*k\b", low):
        return val * 1000.0
    return val


def detect_language(all_blocks):
    zh_chars = 0
    en_words = 0
    for blk in all_blocks[:60]:
        txt = blk["text"]
        zh_chars += len(re.findall(r"[\u4e00-\u9fff]", txt))
        en_words += len(re.findall(r"\b[A-Za-z]{3,}\b", txt))
    if zh_chars > 80 and en_words > 80:
        return "zh_primary_bilingual" if zh_chars >= en_words else "en_primary_bilingual"
    if zh_chars > 30:
        return "zh"
    return "en"


def extract_output_contract_keys(case_data):
    """Extract required output_contract field names cleanly across Harbor schema variants."""
    if not isinstance(case_data, dict):
        return [], {}
    oc = case_data.get("output_contract")
    if oc is None:
        return [], {}
    keys = []
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            keys.extend([str(k) for k in oc["required_fields"]])
        if isinstance(oc.get("required"), list):
            keys.extend([str(k) for k in oc["required"]])
        if isinstance(oc.get("fields"), dict):
            keys.extend([str(k) for k in oc["fields"].keys()])
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    keys.append(str(item["name"]))
        if isinstance(oc.get("properties"), dict):
            keys.extend([str(k) for k in oc["properties"].keys()])
        # Fallback: top-level keys of output_contract if none of the schema wrappers matched
        if not keys:
            meta_skip = {"version", "format", "description", "notes", "file", "output_file"}
            keys = [str(k) for k in oc.keys() if k not in meta_skip]
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    return list(dict.fromkeys(keys)), oc if isinstance(oc, dict) else {"raw": oc}


def process_input_directory(input_dir, case_json_path=None, task_md_path=None, max_chunk_lines=40):
    """Walk --input-dir, parse all actual source files, and construct proposal_index & case_brief."""
    if not os.path.isdir(input_dir):
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")

    case_path = case_json_path or os.path.join(input_dir, "case.json")
    task_path = task_md_path or os.path.join(input_dir, "task.md")

    case_data = {}
    case_warnings = []
    if os.path.isfile(case_path):
        txt, _, ws = read_text_with_fallback(case_path)
        case_warnings.extend(ws)
        if txt is not None:
            try:
                case_data = json.loads(txt)
            except json.JSONDecodeError as exc:
                case_warnings.append(f"Invalid JSON in {case_path}: {exc}")
    else:
        case_warnings.append(f"[MISSING_IN_SOURCE:case_json] Not found at {case_path}")

    case_id = case_data.get("case_id") if isinstance(case_data, dict) else None
    contract_keys, contract_raw = extract_output_contract_keys(case_data)

    sources = []
    all_blocks = []
    raw_bib_entries = []
    extraction_warnings = list(case_warnings)
    degraded_files = []

    # Discover all files deterministically
    discovered = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__")
        for fn in sorted(files):
            if fn.lower() in IGNORED_NAMES or fn.startswith("."):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, input_dir).replace("\\", "/")
            discovered.append((rel, full))

    # Also include explicit task_md_path if located outside input_dir
    if task_md_path and os.path.isfile(task_md_path):
        norm_in = os.path.abspath(input_dir)
        norm_tk = os.path.abspath(task_md_path)
        if not norm_tk.startswith(norm_in):
            discovered.insert(0, (os.path.basename(norm_tk), norm_tk))

    for idx, (rel, full) in enumerate(discovered, 1):
        source_id = f"SRC-{idx:03d}"
        ext = os.path.splitext(rel)[1].lower()
        size_bytes = os.path.getsize(full)
        blocks = []
        backend = "stdlib_text"
        file_warnings = []
        status = "ok"

        if ext in TEXT_EXTS:
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            backend = f"stdlib_text({enc})"
            if txt is None:
                status = "unreadable"
                degraded_files.append({"file": rel, "reason": "; ".join(ws)})
            else:
                blocks = chunk_lines(txt, rel, max_chunk_lines=max_chunk_lines)
                raw_bib_entries.extend(extract_text_references(txt, rel))

        elif ext == ".bib":
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            backend = f"stdlib_bibtex({enc})"
            if txt is not None:
                blocks = chunk_lines(txt, rel, max_chunk_lines=max_chunk_lines)
                raw_bib_entries.extend(parse_bibtex(txt, rel))
            else:
                status = "unreadable"

        elif ext == ".ris":
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            backend = f"stdlib_ris({enc})"
            if txt is not None:
                blocks = chunk_lines(txt, rel, max_chunk_lines=max_chunk_lines)
                raw_bib_entries.extend(parse_ris(txt, rel))
            else:
                status = "unreadable"

        elif ext == ".json":
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            backend = f"stdlib_json({enc})"
            if txt is not None:
                blocks = chunk_lines(txt, rel, max_chunk_lines=max_chunk_lines)
                try:
                    obj = json.loads(txt)
                    # Check if JSON contains structured references list
                    if isinstance(obj, dict):
                        for rkey in ("references", "literature", "bibliography", "papers"):
                            if isinstance(obj.get(rkey), list):
                                for ri, ritem in enumerate(obj[rkey], 1):
                                    if isinstance(ritem, dict):
                                        y = ritem.get("year")
                                        try:
                                            y = int(str(y)[:4]) if y is not None else None
                                        except ValueError:
                                            y = None
                                        raw_bib_entries.append({
                                            "cite_key": str(ritem.get("cite_key") or ritem.get("key") or ritem.get("id") or f"json_ref_{ri}"),
                                            "ref_number": ritem.get("number"),
                                            "entry_type": "json_ref",
                                            "title": str(ritem.get("title") or ""),
                                            "authors": ", ".join(ritem["authors"]) if isinstance(ritem.get("authors"), list) else str(ritem.get("authors") or ritem.get("author") or ""),
                                            "year": y,
                                            "venue": str(ritem.get("venue") or ritem.get("journal") or ""),
                                            "doi": str(ritem.get("doi") or ""),
                                            "url": str(ritem.get("url") or ""),
                                            "source_locator": f"{rel}:$.{rkey}[{ri - 1}]",
                                            "origin": "json_ref_list",
                                        })
                except json.JSONDecodeError as exc:
                    file_warnings.append(f"JSON parse error in {rel}: {exc}")
                    status = "degraded"
            else:
                status = "unreadable"

        elif ext in (".yaml", ".yml"):
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            if txt is not None:
                blocks = chunk_lines(txt, rel, max_chunk_lines=max_chunk_lines)
                try:
                    import yaml  # type: ignore

                    yaml.safe_load(txt)
                    backend = "pyyaml"
                except Exception:
                    parse_simple_yaml(txt)
                    backend = "stdlib_yaml_fallback"
            else:
                status = "unreadable"

        elif ext in (".csv", ".tsv"):
            txt, enc, ws = read_text_with_fallback(full)
            file_warnings.extend(ws)
            delim = "\t" if ext == ".tsv" else ","
            backend = f"stdlib_csv({enc})"
            if txt is not None:
                reader = csv.reader(io.StringIO(txt), delimiter=delim)
                rows = list(reader)
                header = rows[0] if rows else []
                for r_i, row in enumerate(rows[:500], 1):
                    blocks.append({
                        "locator": f"{rel}:row{r_i}",
                        "kind": "csv_row",
                        "text": " | ".join(row),
                    })
                # If CSV looks like a literature table, parse rows into raw_bib_entries
                low_hdr = [h.strip().lower() for h in header]
                if "title" in low_hdr and ("author" in low_hdr or "authors" in low_hdr):
                    for r_i, row in enumerate(rows[1:], 2):
                        rmap = {low_hdr[c]: row[c].strip() for c in range(min(len(low_hdr), len(row)))}
                        ym = re.search(r"(19|20)\d{2}", rmap.get("year", ""))
                        raw_bib_entries.append({
                            "cite_key": rmap.get("cite_key") or rmap.get("key") or rmap.get("id") or f"csv_ref_{r_i - 1}",
                            "entry_type": "csv_ref",
                            "title": rmap.get("title", ""),
                            "authors": rmap.get("authors") or rmap.get("author", ""),
                            "year": int(ym.group(0)) if ym else None,
                            "venue": rmap.get("venue") or rmap.get("journal", ""),
                            "doi": rmap.get("doi", ""),
                            "url": rmap.get("url", ""),
                            "source_locator": f"{rel}:row{r_i}",
                            "origin": "csv_ref_table",
                        })
            else:
                status = "unreadable"

        elif ext == ".docx":
            blocks, backend, ws = extract_docx(full, rel)
            file_warnings.extend(ws)
            if not blocks:
                status = "unreadable"
                degraded_files.append({"file": rel, "reason": "; ".join(ws) or "No text extracted"})
            else:
                joined = "\n".join(b["text"] for b in blocks)
                raw_bib_entries.extend(extract_text_references(joined, rel, base_locator=f"{rel}:refs"))

        elif ext == ".pdf":
            blocks, backend, ws = extract_pdf(full, rel)
            file_warnings.extend(ws)
            if backend == "none" or all(b["kind"].startswith("unreadable") for b in blocks):
                status = "unreadable"
                degraded_files.append({"file": rel, "reason": "; ".join(ws)})
            elif any("UNREADABLE" in w or "GARBLED_GLYPHS" in w for w in ws):
                status = "degraded"
                degraded_files.append({"file": rel, "reason": "; ".join(ws)})
            for b in blocks:
                if b["kind"] == "pdf_page":
                    raw_bib_entries.extend(extract_text_references(b["text"], rel, base_locator=b["locator"]))

        else:
            status = "unsupported_or_binary"
            backend = "skipped"
            file_warnings.append(f"Unsupported or binary extension '{ext}'; metadata recorded only.")

        for b in blocks:
            b["source_id"] = source_id
            b["file"] = rel
        all_blocks.extend(blocks)
        extraction_warnings.extend(file_warnings)

        # Compute line/page bounds for Script 3 locator verification
        max_line = max((b.get("end_line", 0) for b in blocks), default=0)
        max_page = max((b.get("page", 0) for b in blocks), default=0)
        sources.append({
            "source_id": source_id,
            "file": rel,
            "ext": ext,
            "size_bytes": size_bytes,
            "backend": backend,
            "status": status,
            "block_count": len(blocks),
            "max_line": max_line,
            "max_page": max_page,
            "warnings": file_warnings,
        })

    literature_pool, bib_audit = audit_literature_pool(raw_bib_entries, all_blocks)
    constraints, grounded_facts, conflicts = extract_constraints_and_facts(all_blocks)
    language = detect_language(all_blocks)

    # Identify missing critical fields
    missing_fields = []
    check_dims = [
        ("degree_or_program", "Degree level, program, or funding scheme not found in /input/."),
        ("timeline_horizon", "Project/thesis duration or start-end timeline not found in /input/."),
        ("budget_funding", "Funding cap or budget breakdown not found in /input/."),
        ("datasets_and_samples", "Datasets, cohorts, or sample specifications not found in /input/."),
        ("equipment_and_compute", "Available compute, instruments, or lab equipment not found in /input/."),
        ("personnel_and_roles", "Personnel, advisor, or team allocation not found in /input/."),
        ("preliminary_progress", "No completed preliminary experiments or pilot results found in /input/; DO NOT fabricate pilot data."),
        ("ethics_compliance", "Ethics/IRB/compliance requirements not explicitly stated in /input/."),
        ("institutional_requirements", "Institutional formatting/word-count/defense norms not stated in /input/."),
    ]
    for field_name, msg in check_dims:
        if not constraints[field_name]:
            missing_fields.append({
                "field": field_name,
                "tag": f"[MISSING_IN_SOURCE:{field_name}]",
                "guidance": msg,
            })
    if not literature_pool:
        missing_fields.append({
            "field": "literature_pool",
            "tag": "[MISSING_IN_SOURCE:literature_pool]",
            "guidance": "No structured or numbered references parsed from /input/; DO NOT invent citations.",
        })

    # Canonical inferred horizon & budget (if unambiguous)
    distinct_horizons = sorted({round(h["months"], 1) for h in constraints["timeline_horizon"] if h.get("months")})
    canonical_horizon_months = distinct_horizons[0] if len(distinct_horizons) == 1 else (max(distinct_horizons) if distinct_horizons else None)

    distinct_budgets = sorted({
        round(b["normalized_cny_or_unit"], 2)
        for b in constraints["budget_funding"]
        if isinstance(b.get("normalized_cny_or_unit"), (int, float))
    })
    canonical_budget = distinct_budgets[0] if len(distinct_budgets) == 1 else None

    index_obj = {
        "schema_version": "proposal_index.v1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "input_dir": os.path.abspath(input_dir),
        "case_id": case_id,
        "output_contract_required_fields": contract_keys,
        "output_contract_raw": contract_raw,
        "detected_language": language,
        "sources": sources,
        "blocks": all_blocks,
        "literature_pool": literature_pool,
        "bibliography_audit": bib_audit,
        "constraints": constraints,
        "canonical_constraints": {
            "horizon_months": canonical_horizon_months,
            "horizon_conflict": len(distinct_horizons) > 1,
            "budget_cap_normalized": canonical_budget,
            "budget_conflict": len(distinct_budgets) > 1,
            "has_preliminary_progress": len(constraints["preliminary_progress"]) > 0,
        },
        "grounded_facts": grounded_facts,
        "missing_in_source": missing_fields,
        "source_conflicts": conflicts,
        "degraded_or_unreadable_files": degraded_files,
        "warnings": extraction_warnings,
    }

    brief_obj = {
        "schema_version": "case_brief.v1",
        "case_id": case_id,
        "detected_language": language,
        "output_contract_required_fields": contract_keys,
        "source_file_count": len(sources),
        "source_files": [
            {"source_id": s["source_id"], "file": s["file"], "status": s["status"], "backend": s["backend"]}
            for s in sources
        ],
        "canonical_constraints": index_obj["canonical_constraints"],
        "candidate_topics": constraints["candidate_topic_and_scope"][:5],
        "literature_summary": {
            "total_unique": bib_audit["total_unique_entries"],
            "year_range": [bib_audit["year_min"], bib_audit["year_max"]],
            "duplicates": bib_audit["duplicate_count"],
            "incomplete_metadata": bib_audit["incomplete_metadata_count"],
            "dangling_cite_keys_in_input": len(bib_audit["dangling_cite_keys_in_input"]),
        },
        "missing_in_source_tags": [m["tag"] for m in missing_fields],
        "source_conflict_tags": [c["tag"] for c in conflicts],
        "degraded_or_unreadable_files": degraded_files,
        "action_checklist": [
            "Read /app/work/proposal_index.json blocks for full scientific context before drafting.",
            "NEVER fabricate citations outside literature_pool or pilot data when preliminary_progress is missing.",
            "Explicitly preserve all missing_in_source_tags and source_conflict_tags in the draft and result.json.",
            "Author /app/work/proposal_plan.json covering all 7 proposal elements and run proposal_structure_audit.py --init-checkpoint /app/output/result.json.",
        ],
    }
    return index_obj, brief_obj


def main():
    ap = argparse.ArgumentParser(description="Extract and index thesis proposal / research plan inputs.")
    ap.add_argument("--input-dir", default="/input", help="Directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for proposal_index.json and case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json.")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md.")
    ap.add_argument("--max-chunk-lines", type=int, default=40, help="Lines per text chunk locator.")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    index_obj, brief_obj = process_input_directory(
        args.input_dir,
        case_json_path=args.case_json,
        task_md_path=args.task_md,
        max_chunk_lines=args.max_chunk_lines,
    )

    index_path = os.path.join(args.work_dir, "proposal_index.json")
    brief_path = os.path.join(args.work_dir, "case_brief.json")
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index_obj, f, ensure_ascii=False, indent=2)
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(brief_obj, f, ensure_ascii=False, indent=2)

    print(
        f"[OK] proposal_intake_extract | case_id={index_obj['case_id']} "
        f"| files={len(index_obj['sources'])} | refs={len(index_obj['literature_pool'])} "
        f"| missing={len(index_obj['missing_in_source'])} | conflicts={len(index_obj['source_conflicts'])}"
    )
    print(f"  index -> {index_path}")
    print(f"  brief -> {brief_path}")


if __name__ == "__main__":
    main()
