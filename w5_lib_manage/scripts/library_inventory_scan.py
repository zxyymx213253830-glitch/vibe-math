#!/usr/bin/env python3
"""Script 1: Deterministic Research Library Inventory, Hygiene & Metadata Scanner.

Scans an input research library directory recursively without modifying any input
files. Computes streamed SHA-256 hashes, audits permissions/symlinks/corruption/
extension-magic mismatches, inspects archive manifests safely without extraction,
extracts embedded bibliographic & governance metadata with per-field provenance,
parses companion metadata tables, alias maps, BibTeX/RIS files, and administrative
version notes, and writes:
  - /app/work/library_inventory.json
  - /app/work/case_brief.json

Python 3.8+ standard library baseline; optional PDF accelerators (PyMuPDF/fitz,
pdfplumber, pypdf/PyPDF2, pdftotext) are used automatically if available with a
pure-stdlib PDF header/metadata/stream fallback.
"""

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import mimetypes
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "resources" / "library_taxonomy_rules.json"

CHUNK_SIZE = 65536
MAX_ARCHIVE_ENTRIES = 500
MAX_COMPANION_ROWS = 5000
MAX_DOCX_XML_BYTES = 8 * 1024 * 1024
MAX_PDF_FALLBACK_BYTES = 4 * 1024 * 1024

TEXT_EXTENSIONS = {
    ".md", ".txt", ".tex", ".bib", ".ris", ".enw", ".csv", ".tsv", ".json",
    ".yaml", ".yml", ".py", ".r", ".m", ".jl", ".sh", ".sql", ".rst", ".org",
    ".xml", ".html", ".htm", ".log", ".ini", ".cfg", ".toml", ".csl", ".ipynb",
}

ZIP_CONTAINER_EXTENSIONS = {".zip", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".epub"}
TAR_EXTENSIONS = {".tar", ".tgz", ".gz", ".bz2", ".xz"}
IMAGE_MAGIC_EXTENSIONS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif", ".tif": "tiff", ".tiff": "tiff"}

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
ARXIV_RE = re.compile(r"\b(?:arXiv\s*[:：]\s*|arxiv[_\-.]?)(\d{4}\.\d{4,5})(?:v(\d+))?\b", re.IGNORECASE)
ARXIV_OLD_RE = re.compile(r"\barXiv\s*[:：]\s*([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v(\d+))?\b", re.IGNORECASE)
YEAR_STRICT_RE = re.compile(r"(?<!\d)(19[5-9]\d|20[0-3]\d)(?!\d)")
DATE_ISO_RE = re.compile(r"(?<!\d)((?:19[5-9]\d|20[0-3]\d)[-/.](?:0[1-9]|1[0-2])[-/.](?:0[1-9]|[12]\d|3[01]))(?!\d)")
DATE_COMPACT_RE = re.compile(r"(?<!\d)((?:19[5-9]\d|20[0-3]\d)(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d)")

SEMVER_RE = re.compile(r"(?:^|[_\-\s.(])(?:v|ver|version|rev|r)[_\-\s.]?(\d+(?:\.\d+){0,2})(?=$|[_\-\s.)])", re.IGNORECASE)
COPY_CUE_RE = re.compile(r"(?:\(\d+\)|[_\-\s](?:copy|bak|backup|dup|duplicate)\d*|副本|备份)$", re.IGNORECASE)

STAGE_PATTERNS = [
    ("vor", re.compile(r"(?:^|[_\-\s.])(?:vor|version[_\-\s]?of[_\-\s]?record)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("corrected", re.compile(r"(?:^|[_\-\s.])(?:corrected|corrigendum|erratum)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("published", re.compile(r"(?:^|[_\-\s.])(?:published|pub|journal[_\-\s]?version|正式版|已发表)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("camera_ready", re.compile(r"(?:^|[_\-\s.])(?:camera[_\-\s]?ready|crc)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("final", re.compile(r"(?:^|[_\-\s.])(?:final|定稿|终稿)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("proof", re.compile(r"(?:^|[_\-\s.])(?:proof|galley)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("accepted", re.compile(r"(?:^|[_\-\s.])(?:accepted|accept|录用版)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("r3", re.compile(r"(?:^|[_\-\s.])(?:r3|rev3)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("r2", re.compile(r"(?:^|[_\-\s.])(?:r2|rev2)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("r1", re.compile(r"(?:^|[_\-\s.])(?:r1|rev1)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("revised", re.compile(r"(?:^|[_\-\s.])(?:revised|revision|rev|修订版|修改稿)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("under_review", re.compile(r"(?:^|[_\-\s.])(?:under[_\-\s]?review|review)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("submitted", re.compile(r"(?:^|[_\-\s.])(?:submitted|submission|投稿版)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("preprint", re.compile(r"(?:^|[_\-\s.])(?:preprint|arxiv|biorxiv|medrxiv|ssrn|预印本)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("draft", re.compile(r"(?:^|[_\-\s.])(?:draft|wip|初稿|草稿)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("old", re.compile(r"(?:^|[_\-\s.])(?:old|legacy|archive_old|旧版)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("backup", re.compile(r"(?:^|[_\-\s.])(?:backup|bak|copy|副本|备份)(?=$|[_\-\s.])", re.IGNORECASE)),
    ("deprecated", re.compile(r"(?:^|[_\-\s.])(?:deprecated|obsolete|superseded|废弃|作废)(?=$|[_\-\s.])", re.IGNORECASE)),
]

HEADER_FIELD_PATTERNS = {
    "title": re.compile(r"^\s*(?:title|标题)\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    "authors": re.compile(r"^\s*(?:authors?|first[_\s-]?author|作者)\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    "year": re.compile(r"^\s*(?:year|date|published|publication[_\s-]?year|年份|日期)\s*[:：]\s*(.+)$", re.IGNORECASE | re.MULTILINE),
    "project_id": re.compile(r"(?:project(?:[_\s-]?id|[_\s-]?code|[_\s-]?no\.?)?|grant(?:[_\s-]?id)?|项目号|课题编号|项目编号)\s*[:：#]\s*([A-Za-z0-9._/\-]{3,48})", re.IGNORECASE),
    "instrument_model": re.compile(r"(?:instrument(?:[_\s-]?model)?|device(?:[_\s-]?model)?|equipment|仪器型号|设备型号)\s*[:：]\s*([^\n\r;]{2,64})", re.IGNORECASE),
    "sample_id": re.compile(r"(?:sample[_\s-]?id|specimen[_\s-]?id|样品编号|样本号)\s*[:：]\s*([A-Za-z0-9._/\-]{2,48})", re.IGNORECASE),
    "retention_policy": re.compile(r"(?:retention(?:[_\s-]?period|[_\s-]?policy)?|保存期限|归档期限)\s*[:：]\s*([^\n\r;]{2,64})", re.IGNORECASE),
    "access_scope": re.compile(r"(?:access(?:[_\s-]?scope|[_\s-]?level)?|permissions?|confidentiality|权限范围|访问权限|密级)\s*[:：]\s*([^\n\r;]{2,64})", re.IGNORECASE),
    "origin": re.compile(r"(?:origin|source[_\s-]?lab|provenance|来源|提供方)\s*[:：]\s*([^\n\r;]{2,80})", re.IGNORECASE),
}

ADMIN_RELATION_PATTERNS = [
    ("supersedes", re.compile(r"\b(supersedes?|replaces?|updates?|newer\s+version\s+of|revises?)\b|替代|取代|更新自", re.IGNORECASE)),
    ("superseded_by", re.compile(r"\b(superseded\s+by|replaced\s+by|obsoleted\s+by)\b|被.+替代|已被.+取代", re.IGNORECASE)),
    ("alias_of", re.compile(r"\b(alias\s+of|renamed\s+from|formerly|also\s+known\s+as|same\s+as|aka)\b|别名|原名|重命名自", re.IGNORECASE)),
    ("canonical", re.compile(r"\b(canonical|authoritative|official\s+version|use\s+this|latest\s+verified)\b|正式版|主版本|权威版本|以.+为准", re.IGNORECASE)),
    ("deprecated", re.compile(r"\b(deprecated|obsolete|do\s+not\s+use|withdrawn|retracted|archived\s+old)\b|废弃|作废|勿用|已过期", re.IGNORECASE)),
    ("supplement_of", re.compile(r"\b(supplement(?:ary)?\s+(?:of|for|to)|appendix\s+(?:of|for|to)|supporting\s+info(?:rmation)?\s+for|data\s+for|code\s+for)\b|补充材料|配套数据|配套代码", re.IGNORECASE)),
]

FILE_REF_RE = re.compile(r"([A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\-./\u4e00-\u9fff]{1,120}\.(?:pdf|md|txt|tex|bib|ris|docx|doc|csv|tsv|xlsx|xls|json|yaml|yml|py|r|ipynb|png|jpg|jpeg|tif|tiff|svg|zip|tar|gz|tgz|h5|mat|raw))", re.IGNORECASE)


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_rules(rules_path: Path) -> Dict[str, Any]:
    if rules_path.is_file():
        return json.loads(rules_path.read_text(encoding="utf-8"))
    return {
        "schema_version": "fallback",
        "control_files_excluded_by_default": ["case.json", "task.md"],
        "artifact_role_rules": {
            "admin_note_filename_tokens": ["changelog", "version_note", "version_notes", "readme", "handover"],
            "alias_map_filename_tokens": ["alias", "aliases", "rename_map", "mapping"],
            "companion_metadata_filename_tokens": ["metadata", "manifest", "catalog", "inventory", "index"],
            "supplement_filename_tokens": ["supplement", "supplementary", "appendix", "rebuttal", "si"],
            "extension_default_roles": {},
        },
    }


def probe_runtime_tools() -> Dict[str, Any]:
    tools: Dict[str, Any] = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "pdf_backends": [],
        "cli_tools": {},
    }
    for mod_candidates, label in [
        (("pymupdf", "fitz"), "pymupdf"),
        (("pdfplumber",), "pdfplumber"),
        (("pypdf",), "pypdf"),
        (("PyPDF2",), "PyPDF2"),
    ]:
        for mod_name in mod_candidates:
            try:
                __import__(mod_name)
                tools["pdf_backends"].append(label)
                break
            except Exception:
                continue
    for cli in ["pdftotext", "pdfinfo", "pdftoppm", "tesseract", "soffice", "libreoffice", "pdflatex"]:
        found = shutil.which(cli)
        tools["cli_tools"][cli] = found if found else None
        if cli == "pdftotext" and found:
            tools["pdf_backends"].append("pdftotext")
    tools["pdf_backends"].append("stdlib_pdf_fallback")
    return tools


def clean_doi(raw: str) -> str:
    return raw.rstrip(".,;)]}>\"'")


def detect_magic_format(head: bytes) -> str:
    if not head:
        return "empty"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip_container"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if head.startswith(b"\x89HDF\r\n\x1a\n"):
        return "hdf5"
    if head.startswith(b"%!PS"):
        return "eps"
    if len(head) > 262 and head[257:262] == b"ustar":
        return "tar"
    if b"\x00" not in head:
        try:
            head.decode("utf-8")
            return "text_utf8"
        except UnicodeDecodeError:
            # Check printable ratio for legacy encodings (GB18030/Latin-1)
            printable = sum(1 for b in head if b in (9, 10, 13) or 32 <= b <= 126 or b >= 128)
            if printable / max(len(head), 1) >= 0.85:
                return "text_non_utf8"
    return "binary_unknown"


def stream_hash_and_head(path: Path) -> Tuple[Optional[str], bytes, Optional[str]]:
    hasher = hashlib.sha256()
    head = b""
    try:
        with path.open("rb") as fh:
            first = fh.read(CHUNK_SIZE)
            head = first[:4096]
            if first:
                hasher.update(first)
            while True:
                chunk = fh.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest(), head, None
    except Exception as exc:
        return None, b"", f"{type(exc).__name__}: {exc}"


def decode_text_bytes(raw: bytes) -> Tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def parse_pdf_date_year(val: str) -> Optional[str]:
    if not val:
        return None
    m = re.search(r"(?:D:)?(19[5-9]\d|20[0-3]\d)", val)
    return m.group(1) if m else None


def extract_pdf_stdlib(path: Path, max_chars: int) -> Tuple[Dict[str, str], str, Optional[str]]:
    meta: Dict[str, str] = {}
    text_parts: List[str] = []
    try:
        raw = path.read_bytes()[:MAX_PDF_FALLBACK_BYTES]
    except Exception as exc:
        return meta, "", f"stdlib_read_error: {exc}"

    # Check basic PDF sanity
    if not raw.startswith(b"%PDF-"):
        return meta, "", "missing_pdf_header"

    decoded = raw.decode("latin-1", errors="ignore")
    for pdf_key, out_key in [
        ("Title", "title"),
        ("Author", "authors"),
        ("Subject", "subject"),
        ("Keywords", "keywords"),
        ("CreationDate", "creation_date"),
        ("ModDate", "mod_date"),
    ]:
        m = re.search(r"/" + pdf_key + r"\s*\(([^()]{1,300})\)", decoded)
        if m:
            val = m.group(1).replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\").strip()
            if val:
                meta[out_key] = val

    # Extract uncompressed parenthesized text operators ( ... ) Tj / TJ
    for m in re.finditer(r"\(([^()\\]{2,300})\)\s*(?:Tj|'|\"|TJ)", decoded):
        chunk = m.group(1).strip()
        if chunk and any(ch.isalnum() for ch in chunk):
            text_parts.append(chunk)
            if sum(len(p) for p in text_parts) >= max_chars:
                break

    # Attempt safe bounded FlateDecode decompression for text streams if little text found
    if sum(len(p) for p in text_parts) < 300:
        for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.DOTALL):
            stream_bytes = sm.group(1)
            if len(stream_bytes) > 512 * 1024:
                continue
            try:
                unpacked = zlib.decompress(stream_bytes).decode("latin-1", errors="ignore")
                for tm in re.finditer(r"\(([^()\\]{2,300})\)\s*(?:Tj|'|\"|TJ)", unpacked):
                    chunk = tm.group(1).strip()
                    if chunk and any(ch.isalnum() for ch in chunk):
                        text_parts.append(chunk)
                        if sum(len(p) for p in text_parts) >= max_chars:
                            break
            except Exception:
                continue
            if sum(len(p) for p in text_parts) >= max_chars:
                break

    # Also scan raw ASCII text for DOI / arXiv / Title lines in minimalist text-stream PDFs
    joined = "\n".join(text_parts)
    if len(joined) < 120:
        # Fallback: extract printable ASCII lines outside xref/trailer
        ascii_lines = []
        for line in decoded.splitlines():
            s = line.strip()
            if s.startswith(("%", "xref", "trailer", "startxref", "endobj", "endstream")) or re.match(r"^\d+\s+\d+\s+obj$", s):
                continue
            if any(tok in s for tok in ("DOI:", "doi:", "arXiv:", "Title:", "Author:", "10.")):
                ascii_lines.append(s)
        if ascii_lines:
            joined = (joined + "\n" + "\n".join(ascii_lines)).strip()

    warn = None
    if len(raw) < 24 or (b"%%EOF" not in raw and b"obj" not in raw):
        warn = "truncated_or_malformed_pdf"
    return meta, joined[:max_chars], warn


def extract_pdf_info(path: Path, max_chars: int) -> Tuple[Dict[str, str], str, str, Optional[str]]:
    # 1. PyMuPDF (prefer modern `pymupdf`, fallback to legacy `fitz`)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore

        doc = fitz.open(str(path))
        raw_meta = doc.metadata or {}
        meta = {
            "title": (raw_meta.get("title") or "").strip(),
            "authors": (raw_meta.get("author") or "").strip(),
            "subject": (raw_meta.get("subject") or "").strip(),
            "keywords": (raw_meta.get("keywords") or "").strip(),
            "creation_date": (raw_meta.get("creationDate") or "").strip(),
            "page_count": str(doc.page_count),
        }
        meta = {k: v for k, v in meta.items() if v}
        chunks: List[str] = []
        for i in range(min(doc.page_count, 10)):
            chunks.append(doc.load_page(i).get_text("text"))
            if sum(len(c) for c in chunks) >= max_chars:
                break
        doc.close()
        return meta, "\n".join(chunks)[:max_chars], "pymupdf", None
    except ImportError:
        pass
    except Exception as exc:
        # Try next backend but note parse error if all fail
        last_err = f"pymupdf_error: {exc}"
    else:
        last_err = None

    # 2. pdfplumber
    try:
        import pdfplumber  # type: ignore

        with pdfplumber.open(str(path)) as pdf:
            raw_meta = pdf.metadata or {}
            meta = {
                "title": str(raw_meta.get("Title") or "").strip(),
                "authors": str(raw_meta.get("Author") or "").strip(),
                "creation_date": str(raw_meta.get("CreationDate") or "").strip(),
                "page_count": str(len(pdf.pages)),
            }
            meta = {k: v for k, v in meta.items() if v}
            chunks = []
            for page in pdf.pages[:10]:
                chunks.append(page.extract_text() or "")
                if sum(len(c) for c in chunks) >= max_chars:
                    break
            return meta, "\n".join(chunks)[:max_chars], "pdfplumber", None
    except ImportError:
        pass
    except Exception as exc:
        last_err = f"pdfplumber_error: {exc}"

    # 3. pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(str(path))
            raw_meta = reader.metadata or {}
            meta = {
                "title": str(raw_meta.get("/Title") or "").strip(),
                "authors": str(raw_meta.get("/Author") or "").strip(),
                "creation_date": str(raw_meta.get("/CreationDate") or "").strip(),
                "page_count": str(len(reader.pages)),
            }
            meta = {k: v for k, v in meta.items() if v}
            chunks = []
            for page in reader.pages[:10]:
                chunks.append(page.extract_text() or "")
                if sum(len(c) for c in chunks) >= max_chars:
                    break
            return meta, "\n".join(chunks)[:max_chars], mod_name, None
        except ImportError:
            continue
        except Exception as exc:
            last_err = f"{mod_name}_error: {exc}"

    # 4. pdftotext CLI
    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run(
                [pdftotext_bin, "-l", "10", str(path), "-"],
                capture_output=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                txt, _ = decode_text_bytes(proc.stdout)
                meta_fb, _, _ = extract_pdf_stdlib(path, 512)
                return meta_fb, txt[:max_chars], "pdftotext", None
        except Exception as exc:
            last_err = f"pdftotext_error: {exc}"

    # 5. Pure stdlib fallback
    meta_fb, txt_fb, warn = extract_pdf_stdlib(path, max_chars)
    return meta_fb, txt_fb, "stdlib_pdf_fallback", warn or last_err


def extract_docx_info(path: Path, max_chars: int) -> Tuple[Dict[str, str], str, Optional[str]]:
    meta: Dict[str, str] = {}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "docProps/core.xml" in names:
                core_bytes = zf.read("docProps/core.xml")[:MAX_DOCX_XML_BYTES]
                root = ET.fromstring(core_bytes)
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1].lower()
                    val = (elem.text or "").strip()
                    if not val:
                        continue
                    if tag == "title":
                        meta["title"] = val
                    elif tag == "creator":
                        meta["authors"] = val
                    elif tag == "created":
                        meta["creation_date"] = val
                    elif tag == "subject":
                        meta["subject"] = val
            text_parts: List[str] = []
            if "word/document.xml" in names:
                doc_bytes = zf.read("word/document.xml")[:MAX_DOCX_XML_BYTES]
                root = ET.fromstring(doc_bytes)
                for p in root.iter():
                    if p.tag.endswith("}p"):
                        line = "".join((t.text or "") for t in p.iter() if t.tag.endswith("}t")).strip()
                        if line:
                            text_parts.append(line)
                            if sum(len(x) for x in text_parts) >= max_chars:
                                break
            return meta, "\n".join(text_parts)[:max_chars], None
    except Exception as exc:
        return meta, "", f"docx_parse_error: {type(exc).__name__}: {exc}"


def extract_xlsx_info(path: Path, max_chars: int) -> Tuple[Dict[str, str], str, Optional[str]]:
    meta: Dict[str, str] = {}
    snippets: List[str] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "docProps/core.xml" in names:
                root = ET.fromstring(zf.read("docProps/core.xml")[:MAX_DOCX_XML_BYTES])
                for elem in root.iter():
                    tag = elem.tag.split("}")[-1].lower()
                    val = (elem.text or "").strip()
                    if not val:
                        continue
                    if tag == "title":
                        meta["title"] = val
                    elif tag == "creator":
                        meta["authors"] = val
                    elif tag == "created":
                        meta["creation_date"] = val
            if "xl/workbook.xml" in names:
                wb = ET.fromstring(zf.read("xl/workbook.xml")[:MAX_DOCX_XML_BYTES])
                sheets = [e.attrib.get("name", "") for e in wb.iter() if e.tag.endswith("}sheet")]
                sheets = [s for s in sheets if s]
                if sheets:
                    meta["sheets"] = ", ".join(sheets[:30])
                    snippets.append("Sheets: " + ", ".join(sheets[:30]))
            if "xl/sharedStrings.xml" in names:
                ss = ET.fromstring(zf.read("xl/sharedStrings.xml")[:MAX_DOCX_XML_BYTES])
                vals = []
                for si in ss.iter():
                    if si.tag.endswith("}si"):
                        t = "".join((n.text or "") for n in si.iter() if n.tag.endswith("}t")).strip()
                        if t:
                            vals.append(t)
                        if len(vals) >= 120 or sum(len(v) for v in vals) >= max_chars:
                            break
                if vals:
                    snippets.append(" | ".join(vals))
            return meta, "\n".join(snippets)[:max_chars], None
    except Exception as exc:
        return meta, "", f"xlsx_parse_error: {type(exc).__name__}: {exc}"


def is_unsafe_archive_member(member_name: str) -> bool:
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return True
    parts = [p for p in norm.split("/") if p]
    return ".." in parts


def inspect_archive_manifest(path: Path, ext: str) -> Tuple[Dict[str, Any], List[str], Optional[str]]:
    manifest: Dict[str, Any] = {
        "archive_type": ext.lstrip("."),
        "entry_count": 0,
        "entries_preview": [],
        "truncated": False,
        "unsafe_paths": [],
        "encrypted_entries": 0,
    }
    tags = ["[ARCHIVE_NOT_EXTRACTED]"]
    if ext == ".zip":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                infos = zf.infolist()
                manifest["entry_count"] = len(infos)
                for idx, info in enumerate(infos):
                    if is_unsafe_archive_member(info.filename):
                        manifest["unsafe_paths"].append(info.filename)
                    if info.flag_bits & 0x1:
                        manifest["encrypted_entries"] += 1
                    if idx < MAX_ARCHIVE_ENTRIES:
                        manifest["entries_preview"].append({
                            "name": info.filename,
                            "file_size": info.file_size,
                            "is_dir": info.is_dir(),
                        })
                    else:
                        manifest["truncated"] = True
            if manifest["unsafe_paths"]:
                tags.append("[CORRUPTED_FILE]")
            return manifest, tags, None
        except Exception as exc:
            tags.append("[CORRUPTED_FILE]")
            return manifest, tags, f"zip_error: {type(exc).__name__}: {exc}"

    if ext in (".tar", ".tgz", ".gz", ".bz2", ".xz"):
        # Only inspect tar-compatible archives; plain .gz non-tar files remain archived without error
        try:
            with tarfile.open(path, "r:*") as tf:
                members = tf.getmembers()
                manifest["entry_count"] = len(members)
                for idx, m in enumerate(members):
                    if is_unsafe_archive_member(m.name) or m.issym() or m.islnk():
                        if is_unsafe_archive_member(m.name):
                            manifest["unsafe_paths"].append(m.name)
                    if idx < MAX_ARCHIVE_ENTRIES:
                        manifest["entries_preview"].append({
                            "name": m.name,
                            "file_size": m.size,
                            "is_dir": m.isdir(),
                        })
                    else:
                        manifest["truncated"] = True
            if manifest["unsafe_paths"]:
                tags.append("[CORRUPTED_FILE]")
            return manifest, tags, None
        except tarfile.ReadError:
            if ext == ".gz":
                manifest["archive_type"] = "gzip_stream"
                return manifest, tags, None
            tags.append("[CORRUPTED_FILE]")
            return manifest, tags, "tar_read_error"
        except Exception as exc:
            tags.append("[CORRUPTED_FILE]")
            return manifest, tags, f"tar_error: {type(exc).__name__}: {exc}"

    return manifest, tags, None


def extract_first_author_surname(authors_str: str) -> Optional[str]:
    if not authors_str:
        return None
    s = authors_str.strip()
    if not s:
        return None
    # Split on ' and ', ';', '、', or first author in 'Last, First, ...'
    first = re.split(r"\s+and\s+|[;；、]", s, maxsplit=1)[0].strip()
    if "," in first:
        parts = [p.strip() for p in first.split(",") if p.strip()]
        if parts:
            cand = parts[0]
            # Handle "Smith, J." vs "Alice Smith, Bob Lee"
            if len(cand.split()) <= 2 and (len(parts) > 1 and len(parts[1].split()) <= 2):
                cand = cand.split()[-1]
            else:
                cand = cand.split()[-1]
            return re.sub(r"[^\w\u4e00-\u9fff\-]", "", cand) or None
    tokens = [t for t in re.split(r"\s+", first) if t]
    if not tokens:
        return None
    # If CJK name (e.g. 张三), keep full CJK string (2-4 chars)
    if re.fullmatch(r"[\u4e00-\u9fff]{2,4}", tokens[0]):
        return tokens[0]
    surname = re.sub(r"[^\w\u4e00-\u9fff\-]", "", tokens[-1])
    return surname or None


def parse_bib_entries(text: str, rel_path: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n\}", text, re.DOTALL):
        etype, key, body = m.group(1).lower(), m.group(2).strip(), m.group(3)
        fields: Dict[str, str] = {}
        for fm in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d{4}))", body, re.DOTALL):
            k = fm.group(1).lower()
            v = (fm.group(2) or fm.group(3) or fm.group(4) or "").strip()
            v = re.sub(r"\s+", " ", v).strip("{}")
            fields[k] = v
        entries.append({
            "source_file": rel_path,
            "format": "bibtex",
            "entry_type": etype,
            "entry_key": key,
            "title": fields.get("title"),
            "authors": fields.get("author"),
            "first_author": extract_first_author_surname(fields.get("author", "")),
            "year": fields.get("year"),
            "doi": clean_doi(fields["doi"]) if fields.get("doi") else None,
            "arxiv_id": fields.get("eprint") if "arxiv" in (fields.get("archiveprefix", "").lower() + fields.get("eprint", "").lower()) else None,
            "file_ref": fields.get("file"),
        })
    return entries


def parse_ris_entries(text: str, rel_path: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}
    authors: List[str] = []
    for line in text.splitlines():
        m = re.match(r"^([A-Z0-9]{2})\s*-\s*(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            current = {"source_file": rel_path, "format": "ris", "entry_type": val}
            authors = []
        elif tag == "ER":
            if current:
                if authors:
                    current["authors"] = "; ".join(authors)
                    current["first_author"] = extract_first_author_surname(authors[0])
                entries.append(current)
            current = {}
            authors = []
        elif tag in ("TI", "T1"):
            current["title"] = val
        elif tag in ("AU", "A1"):
            authors.append(val)
        elif tag in ("PY", "Y1"):
            ym = YEAR_STRICT_RE.search(val)
            if ym:
                current["year"] = ym.group(1)
        elif tag == "DO":
            current["doi"] = clean_doi(val)
        elif tag in ("ID", "AN"):
            current["entry_key"] = val
    return entries


def parse_companion_table(path: Path, rel_path: str, ext: str, text: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        try:
            reader = csv.DictReader(io.StringIO(text), delimiter=delim)
            headers = [h.strip().lower() for h in (reader.fieldnames or []) if h]
            target_key_cols = {
                "file", "filename", "file_name", "path", "rel_path", "old_path", "source_path",
                "alias", "aliases", "original_name", "canonical_name", "canonical_file", "doc_id",
            }
            meta_attr_cols = {
                "title", "author", "authors", "first_author", "year", "doi", "arxiv", "arxiv_id",
                "version", "supersedes", "parent", "parent_file", "project", "project_id",
                "instrument", "instrument_model", "retention", "retention_policy", "access_scope",
            }
            header_set = set(headers)
            if not (header_set & target_key_cols) and len(header_set & meta_attr_cols) < 2:
                return []
            for row_idx, row in enumerate(reader, start=2):
                if row_idx > MAX_COMPANION_ROWS + 1:
                    break
                cleaned = {str(k).strip().lower(): str(v).strip() for k, v in row.items() if k is not None and v is not None and str(v).strip() != ""}
                if cleaned:
                    records.append({
                        "source_file": rel_path,
                        "locator": f"{rel_path}:row{row_idx}",
                        "fields": cleaned,
                    })
        except Exception:
            return []
    elif ext == ".json":
        try:
            obj = json.loads(text)
        except Exception:
            return []
        items: List[Any] = []
        if isinstance(obj, list):
            items = obj
        elif isinstance(obj, dict):
            for key in ("files", "records", "items", "aliases", "documents", "entries", "catalog", "manifest"):
                if isinstance(obj.get(key), list):
                    items = obj[key]
                    break
            if not items and all(isinstance(v, str) for v in obj.values()) and len(obj) <= 2000:
                # Could be an alias mapping dict {"old_alias.pdf": "canonical.pdf"}
                for k, v in obj.items():
                    if FILE_REF_RE.search(k) or FILE_REF_RE.search(v):
                        records.append({
                            "source_file": rel_path,
                            "locator": f"{rel_path}:key:{k}",
                            "fields": {"alias": k, "canonical_file": v},
                        })
                return records
        for idx, item in enumerate(items[:MAX_COMPANION_ROWS]):
            if isinstance(item, dict):
                cleaned = {str(k).strip().lower(): (v if isinstance(v, (str, int, float, bool)) else json.dumps(v, ensure_ascii=False)) for k, v in item.items() if v is not None and str(v).strip() != ""}
                if cleaned:
                    records.append({
                        "source_file": rel_path,
                        "locator": f"{rel_path}:item[{idx}]",
                        "fields": {k: str(v) for k, v in cleaned.items()},
                    })
    return records


def parse_admin_notes(text: str, rel_path: str) -> List[Dict[str, Any]]:
    notes: List[Dict[str, Any]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or len(line) < 6:
            continue
        file_refs = FILE_REF_RE.findall(line)
        relations: List[str] = []
        for rel_name, pat in ADMIN_RELATION_PATTERNS:
            if pat.search(line):
                relations.append(rel_name)
        if relations and (file_refs or re.search(r"\b(?:v\d+(?:\.\d+)?|version|doi|10\.\d{4,9}/)\b", line, re.IGNORECASE)):
            notes.append({
                "source_file": rel_path,
                "locator": f"{rel_path}:L{line_no}",
                "relations": relations,
                "file_refs": list(dict.fromkeys(file_refs)),
                "text": line[:400],
            })
    return notes


def extract_version_cues(filename: str, text_excerpt: str) -> Dict[str, Any]:
    stem = Path(filename).stem
    semver_matches = SEMVER_RE.findall(stem)
    semver = semver_matches[-1] if semver_matches else None
    semver_tuple = [int(p) for p in semver.split(".")] if semver else []

    stages_from_name: List[str] = []
    for stage_name, pat in STAGE_PATTERNS:
        if pat.search(stem):
            stages_from_name.append(stage_name)

    stages_from_content: List[str] = []
    header_slice = text_excerpt[:1200] if text_excerpt else ""
    for stage_name, pat in STAGE_PATTERNS:
        if stage_name in ("old", "backup", "final", "r1", "r2", "r3"):
            continue
        if pat.search(header_slice):
            stages_from_content.append(stage_name)

    date_cue = None
    dm = DATE_ISO_RE.search(stem)
    if dm:
        date_cue = dm.group(1).replace("/", "-").replace(".", "-")
    else:
        dm2 = DATE_COMPACT_RE.search(stem)
        if dm2:
            raw_d = dm2.group(1)
            date_cue = f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}"

    is_copy_name = bool(COPY_CUE_RE.search(stem)) or ("backup" in stages_from_name)
    arxiv_ver = None
    am = ARXIV_RE.search(filename + "\n" + header_slice)
    if am and am.group(2):
        arxiv_ver = int(am.group(2))
        if not semver_tuple:
            semver = am.group(2)
            semver_tuple = [arxiv_ver]

    return {
        "semver": semver,
        "semver_tuple": semver_tuple,
        "arxiv_version": arxiv_ver,
        "stages_filename": stages_from_name,
        "stages_content": stages_from_content,
        "date_cue": date_cue,
        "is_copy_name": is_copy_name,
    }


def compute_normalized_work_stem(filename: str, rules: Dict[str, Any]) -> str:
    stem = unicodedata.normalize("NFKC", Path(filename).stem)
    s = stem.lower()
    # Remove copy cues like (1), _copy, - copy, _bak
    s = re.sub(r"\s*\(\d+\)\s*$", "", s)
    s = re.sub(r"(?:[_\-\s]+(?:copy|bak|backup|dup|duplicate)\d*|副本|备份)+$", "", s, flags=re.IGNORECASE)
    # Remove explicit dates
    s = DATE_ISO_RE.sub(" ", s)
    s = DATE_COMPACT_RE.sub(" ", s)
    # Remove arXiv version suffix while keeping base arXiv ID
    s = re.sub(r"(\d{4}\.\d{4,5})v\d+", r"\1", s)
    # Remove semver tokens
    s = re.sub(r"(?:^|[_\-\s.])(?:v|ver|version|rev|r)[_\-\s.]?\d+(?:\.\d+){0,2}(?=$|[_\-\s.])", " ", s, flags=re.IGNORECASE)
    # Remove stage words
    stage_words = [
        "vor", "corrected", "corrigendum", "erratum", "published", "pub", "camera_ready",
        "cameraready", "crc", "final", "proof", "accepted", "revised", "revision", "rev",
        "under_review", "submitted", "submission", "preprint", "arxiv", "draft", "wip",
        "old", "legacy", "backup", "bak", "copy", "deprecated", "obsolete", "superseded",
        "初稿", "草稿", "修订版", "修改稿", "定稿", "终稿", "正式版", "预印本", "旧版", "废弃",
    ]
    for w in stage_words:
        s = re.sub(r"(?:^|[_\-\s.])" + re.escape(w) + r"(?=$|[_\-\s.])", " ", s, flags=re.IGNORECASE)
    # Remove role suffixes for parent-child matching key (keep separate full stem too)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", s).strip("_")
    return s or re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", stem.lower()).strip("_")


def strip_role_tokens(work_stem: str, rules: Dict[str, Any]) -> str:
    role_tokens = (
        rules.get("artifact_role_rules", {}).get("supplement_filename_tokens", [])
        + ["data", "dataset", "raw", "code", "script", "analysis", "fig", "figure", "notes", "note", "bib", "table", "tables"]
    )
    s = work_stem
    for tok in sorted(set(role_tokens), key=len, reverse=True):
        s = re.sub(r"(?:^|_)" + re.escape(tok.lower()) + r"(?=$|_)", "", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s or work_stem


def classify_artifact_role(rel_path: str, ext: str, text_excerpt: str, companion_records: List[Any], admin_notes: List[Any], rules: Dict[str, Any]) -> str:
    role_rules = rules.get("artifact_role_rules", {})
    lower_name = Path(rel_path).name.lower()
    lower_stem = Path(rel_path).stem.lower()
    tokens = set(t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", lower_stem) if t)

    def has_any(cues: List[str]) -> bool:
        for c in cues:
            cl = c.lower()
            if re.search(r"[\u4e00-\u9fff]", cl):
                if cl in lower_stem:
                    return True
            elif len(cl) <= 4:
                if cl in tokens:
                    return True
            else:
                if cl in tokens or re.search(r"(?:^|[_\-\s.])" + re.escape(cl) + r"(?=$|[_\-\s.])", lower_stem):
                    return True
        return False

    if has_any(role_rules.get("alias_map_filename_tokens", [])):
        return "alias_map"
    if has_any(role_rules.get("admin_note_filename_tokens", [])):
        return "admin_note"
    if companion_records and has_any(role_rules.get("companion_metadata_filename_tokens", [])):
        return "companion_metadata"
    if ext in (".py", ".r", ".m", ".jl", ".sh", ".ipynb", ".sql"):
        return "code"
    if has_any(role_rules.get("supplement_filename_tokens", [])):
        return "supplement"
    if admin_notes and ext in (".md", ".txt") and len(admin_notes) >= 1 and ("note" in lower_name or "version" in lower_name or "change" in lower_name or "readme" in lower_name):
        return "admin_note"

    ext_map = role_rules.get("extension_default_roles", {})
    if ext in ext_map:
        role = ext_map[ext]
        # Markdown/txt manuscripts with Abstract/Introduction or DOI may be paper drafts rather than plain notes
        if role == "notes" and text_excerpt:
            head_l = text_excerpt[:1500].lower()
            if ("abstract" in head_l and ("introduction" in head_l or "doi:" in head_l or "method" in head_l)):
                return "main_paper"
        return role
    return "other"


def parse_filename_metadata(filename: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    meta: Dict[str, str] = {}
    sources: Dict[str, str] = {}
    stem = Path(filename).stem

    # Pattern: YYYY_Author_Title... or Author_YYYY_Title...
    m1 = re.match(r"^(19[5-9]\d|20[0-3]\d)[_\-\s]+([A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff\-]{1,24})[_\-\s]+(.+)$", stem)
    m2 = re.match(r"^([A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff\-]{1,24})[_\-\s]+(19[5-9]\d|20[0-3]\d)[_\-\s]*(.*)$", stem)
    m3 = re.match(r"^([A-Za-z]{2,20})(19[5-9]\d|20[0-3]\d)(?:[_\-\s]+(.*))?$", stem)
    non_author_words = {
        "paper", "draft", "final", "report", "notes", "note", "data", "dataset", "code", "script",
        "supplement", "appendix", "figure", "fig", "table", "readme", "changelog", "manifest",
        "metadata", "catalog", "archive", "backup", "copy", "version", "file", "doc", "document",
        "arxiv", "preprint", "manuscript", "experiment", "exp", "run", "lab", "project", "sample",
    }

    if m1:
        meta["year"] = m1.group(1)
        sources["year"] = "filename_cue"
        cand_author = m1.group(2)
        if cand_author.lower() not in non_author_words:
            meta["first_author"] = cand_author
            sources["first_author"] = "filename_cue"
    elif m2:
        cand_author = m2.group(1)
        meta["year"] = m2.group(2)
        sources["year"] = "filename_cue"
        if cand_author.lower() not in non_author_words:
            meta["first_author"] = cand_author
            sources["first_author"] = "filename_cue"
    elif m3:
        cand_author = m3.group(1)
        meta["year"] = m3.group(2)
        sources["year"] = "filename_cue"
        if cand_author.lower() not in non_author_words:
            meta["first_author"] = cand_author
            sources["first_author"] = "filename_cue"
    else:
        ym = YEAR_STRICT_RE.search(stem)
        if ym:
            meta["year"] = ym.group(1)
            sources["year"] = "filename_cue"

    am = ARXIV_RE.search(filename)
    if am:
        meta["arxiv_id"] = am.group(1)
        sources["arxiv_id"] = "filename_cue"

    return meta, sources


def extract_metadata_from_text_and_props(
    rel_path: str,
    filename: str,
    embedded_meta: Dict[str, str],
    text: str,
    ext: str,
) -> Tuple[Dict[str, Optional[str]], Dict[str, str]]:
    meta: Dict[str, Optional[str]] = {
        "title": None,
        "authors": None,
        "first_author": None,
        "year": None,
        "doi": None,
        "arxiv_id": None,
        "project_id": None,
        "instrument_model": None,
        "sample_id": None,
        "retention_policy": None,
        "access_scope": None,
        "origin": None,
    }
    field_sources: Dict[str, str] = {}

    def set_if_empty(key: str, value: Optional[str], source: str) -> None:
        if value and not meta.get(key):
            cleaned = re.sub(r"\s+", " ", str(value)).strip()
            if cleaned:
                meta[key] = cleaned
                field_sources[key] = source

    # 1. Embedded document properties (PDF / DOCX / XLSX)
    if embedded_meta:
        set_if_empty("title", embedded_meta.get("title"), f"embedded_document_properties:{rel_path}")
        if embedded_meta.get("authors"):
            set_if_empty("authors", embedded_meta.get("authors"), f"embedded_document_properties:{rel_path}")
            set_if_empty("first_author", extract_first_author_surname(embedded_meta["authors"]), f"embedded_document_properties:{rel_path}")
        yr = parse_pdf_date_year(embedded_meta.get("creation_date", ""))
        if yr:
            set_if_empty("year", yr, f"embedded_document_properties:{rel_path}")

    # 2. Structured text content (LaTeX / Markdown / headers / DOI / arXiv)
    if text:
        head_text = text[:4000]
        # LaTeX \title / \author
        if ext == ".tex":
            tm = re.search(r"\\title(?:\[[^\]]*\])?\{([^{}]{3,300})\}", head_text)
            if tm:
                set_if_empty("title", tm.group(1), f"document_content_text:{rel_path}")
            am = re.search(r"\\author\{([^{}]{2,300})\}", head_text)
            if am:
                set_if_empty("authors", am.group(1), f"document_content_text:{rel_path}")
                set_if_empty("first_author", extract_first_author_surname(am.group(1)), f"document_content_text:{rel_path}")

        # Explicit Key: Value headers (Markdown frontmatter, plain text headers, etc.)
        for field_key, pat in HEADER_FIELD_PATTERNS.items():
            m = pat.search(head_text)
            if not m:
                continue
            val = m.group(1).strip().strip("\"'")
            if field_key == "year":
                ym = YEAR_STRICT_RE.search(val)
                if ym:
                    set_if_empty("year", ym.group(1), f"document_content_text:{rel_path}")
            elif field_key == "authors":
                set_if_empty("authors", val, f"document_content_text:{rel_path}")
                set_if_empty("first_author", extract_first_author_surname(val), f"document_content_text:{rel_path}")
            else:
                set_if_empty(field_key, val, f"document_content_text:{rel_path}")

        # Markdown H1 title if still missing
        if not meta["title"] and ext in (".md", ".rst"):
            h1 = re.search(r"^#\s+(.{3,200})$", head_text, re.MULTILINE)
            if h1:
                set_if_empty("title", h1.group(1).strip("# ").strip(), f"document_content_text:{rel_path}")

        # DOI and arXiv ID anywhere in extracted text
        dm = DOI_RE.search(text)
        if dm:
            set_if_empty("doi", clean_doi(dm.group(1)), f"document_content_text:{rel_path}")

        axm = ARXIV_RE.search(text) or ARXIV_OLD_RE.search(text)
        if axm:
            set_if_empty("arxiv_id", axm.group(1), f"document_content_text:{rel_path}")

    # 3. Filename cues (lowest precedence, explicitly labeled filename_cue)
    fn_meta, fn_src = parse_filename_metadata(filename)
    for k, v in fn_meta.items():
        set_if_empty(k, v, f"{fn_src[k]}:{rel_path}")

    return meta, field_sources


def build_case_brief(
    input_dir: Path,
    case_json_path: Optional[Path],
    task_md_path: Optional[Path],
    out_brief_path: Path,
    runtime_tools: Dict[str, Any],
) -> Dict[str, Any]:
    brief: Dict[str, Any] = {
        "generated_at_utc": utc_now_iso(),
        "input_dir": str(input_dir),
        "case_id": None,
        "case_json_found": False,
        "task_md_found": False,
        "output_contract": None,
        "required_result_fields": [],
        "detected_queries_or_questions": [],
        "case_json_keys": [],
        "task_md_headings": [],
        "task_md_excerpt": "",
        "runtime_tools": runtime_tools,
        "disk_free_bytes": None,
    }

    try:
        usage_target = out_brief_path.parent if out_brief_path.parent.exists() else Path.cwd()
        brief["disk_free_bytes"] = shutil.disk_usage(usage_target).free
    except Exception:
        pass

    if case_json_path and case_json_path.is_file():
        brief["case_json_found"] = True
        try:
            case_obj = json.loads(case_json_path.read_text(encoding="utf-8-sig"))
            if isinstance(case_obj, dict):
                brief["case_json_keys"] = sorted(case_obj.keys())
                brief["case_id"] = case_obj.get("case_id")
                brief["output_contract"] = case_obj.get("output_contract")
                oc = case_obj.get("output_contract")
                req_fields: List[str] = []
                if isinstance(oc, list):
                    req_fields = [str(x) for x in oc]
                elif isinstance(oc, dict):
                    if isinstance(oc.get("required_fields"), list):
                        req_fields = [str(x) for x in oc["required_fields"]]
                    elif isinstance(oc.get("required"), list):
                        req_fields = [str(x) for x in oc["required"]]
                    elif isinstance(oc.get("fields"), dict):
                        req_fields = list(oc["fields"].keys())
                    elif isinstance(oc.get("fields"), list):
                        req_fields = [str(x) for x in oc["fields"]]
                    else:
                        req_fields = [k for k in oc.keys() if k not in ("description", "notes", "format", "version")]
                brief["required_result_fields"] = req_fields
                for qkey in ("questions", "queries", "searches", "tasks", "workorders"):
                    val = case_obj.get(qkey)
                    if isinstance(val, list):
                        brief["detected_queries_or_questions"].extend(val)
        except Exception as exc:
            brief["case_json_parse_error"] = f"{type(exc).__name__}: {exc}"

    if task_md_path and task_md_path.is_file():
        brief["task_md_found"] = True
        try:
            ttext = task_md_path.read_text(encoding="utf-8-sig")
            brief["task_md_headings"] = re.findall(r"^#{1,4}\s+(.+)$", ttext, re.MULTILINE)[:40]
            brief["task_md_excerpt"] = ttext[:4000]
            # Extract lines that look like explicit questions or search requests
            for line in ttext.splitlines():
                s = line.strip()
                if s.endswith("?") or s.endswith("？") or re.match(r"^(?:Q\d+|Question\s*\d+|Search\s*\d+|查询\s*\d+)[:：.]", s, re.IGNORECASE):
                    brief["detected_queries_or_questions"].append(s)
        except Exception as exc:
            brief["task_md_parse_error"] = f"{type(exc).__name__}: {exc}"

    return brief


def scan_library(
    input_dir: Path,
    rules: Dict[str, Any],
    include_input_meta: bool,
    max_text_chars: int,
) -> Dict[str, Any]:
    control_names = set(rules.get("control_files_excluded_by_default", ["case.json", "task.md"]))
    files_out: List[Dict[str, Any]] = []
    control_files: List[Dict[str, Any]] = []
    directory_errors: List[Dict[str, Any]] = []
    empty_directories: List[str] = []
    companion_records: List[Dict[str, Any]] = []
    bib_records: List[Dict[str, Any]] = []
    admin_notes: List[Dict[str, Any]] = []

    def on_walk_error(err: OSError) -> None:
        bad_path = getattr(err, "filename", None) or str(err)
        try:
            rel = Path(bad_path).resolve().relative_to(input_dir.resolve()).as_posix()
        except Exception:
            rel = str(bad_path)
        directory_errors.append({
            "rel_path": rel,
            "error": f"{type(err).__name__}: {err}",
            "uncertainty_tag": "[PERMISSION_DENIED]",
        })

    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")

    all_entries: List[Tuple[str, Path, bool]] = []
    for dirpath, dirnames, filenames in os.walk(str(input_dir), topdown=True, onerror=on_walk_error, followlinks=False):
        dp = Path(dirpath)
        rel_dir = "." if dp == input_dir else dp.relative_to(input_dir).as_posix()

        # Detect symlinked directories (do not descend; record explicitly)
        kept_dirnames: List[str] = []
        for dn in sorted(dirnames):
            full_d = dp / dn
            if full_d.is_symlink():
                rel_s = full_d.relative_to(input_dir).as_posix()
                all_entries.append((rel_s, full_d, True))
            else:
                kept_dirnames.append(dn)
        dirnames[:] = kept_dirnames

        if rel_dir != "." and not kept_dirnames and not filenames:
            empty_directories.append(rel_dir)

        for fn in sorted(filenames):
            full_f = dp / fn
            rel_f = full_f.relative_to(input_dir).as_posix()
            all_entries.append((rel_f, full_f, full_f.is_symlink()))

    # Sort deterministically by POSIX rel_path
    all_entries.sort(key=lambda item: item[0])

    for rel_path, full_path, is_sym in all_entries:
        # Handle top-level harness control files cleanly
        if not include_input_meta and "/" not in rel_path and rel_path in control_names and not is_sym:
            sha, _, err = stream_hash_and_head(full_path)
            st_size = full_path.stat().st_size if full_path.exists() else 0
            control_files.append({
                "rel_path": rel_path,
                "byte_size": st_size,
                "sha256": sha,
                "read_error": err,
                "excluded_reason": "harbor_input_control_file",
            })
            continue

        filename = full_path.name
        ext = full_path.suffix.lower()
        depth = rel_path.count("/")
        uncertainty_tags: List[str] = []
        parse_warnings: List[str] = []

        if is_sym:
            try:
                sym_target = os.readlink(str(full_path))
            except Exception as exc:
                sym_target = f"<unreadable_symlink: {exc}>"
            files_out.append({
                "rel_path": rel_path,
                "filename": filename,
                "extension": ext,
                "depth": depth,
                "is_symlink": True,
                "symlink_target": sym_target,
                "readable": False,
                "byte_size": 0,
                "mtime_utc": None,
                "mode_octal": None,
                "sha256": None,
                "detected_magic": "symlink",
                "hygiene_status": "symlink_not_followed",
                "artifact_role": "other",
                "normalized_work_stem": compute_normalized_work_stem(filename, rules),
                "parent_match_stem": strip_role_tokens(compute_normalized_work_stem(filename, rules), rules),
                "metadata": {},
                "field_sources": {},
                "version_cues": extract_version_cues(filename, ""),
                "uncertainty_tags": ["[SYMLINK_NOT_FOLLOWED]"],
                "parse_warnings": [],
                "searchable_excerpt": "",
                "extraction_backend": "none",
            })
            continue

        try:
            st = full_path.lstat()
            byte_size = st.st_size
            mtime_utc = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            mode_octal = oct(stat.S_IMODE(st.st_mode))
        except Exception as exc:
            byte_size = 0
            mtime_utc = None
            mode_octal = None
            parse_warnings.append(f"lstat_error: {exc}")

        sha256_hex, head_bytes, read_err = stream_hash_and_head(full_path)
        readable = read_err is None
        detected_magic = detect_magic_format(head_bytes) if readable else "unreadable"
        hygiene_status = "ok"

        if not readable:
            hygiene_status = "permission_denied"
            uncertainty_tags.append("[PERMISSION_DENIED]")
        elif byte_size == 0:
            hygiene_status = "zero_byte"
            uncertainty_tags.append("[CORRUPTED_FILE]")

        # Extension vs magic hygiene validation
        if readable and byte_size > 0:
            if ext == ".pdf" and detected_magic != "pdf":
                hygiene_status = "extension_mismatch"
                uncertainty_tags.extend(["[EXTENSION_MISMATCH]", "[CORRUPTED_FILE]"])
            elif ext in ZIP_CONTAINER_EXTENSIONS and detected_magic != "zip_container":
                hygiene_status = "extension_mismatch"
                uncertainty_tags.extend(["[EXTENSION_MISMATCH]", "[CORRUPTED_FILE]"])
            elif ext in IMAGE_MAGIC_EXTENSIONS and detected_magic != IMAGE_MAGIC_EXTENSIONS[ext]:
                hygiene_status = "extension_mismatch"
                uncertainty_tags.append("[EXTENSION_MISMATCH]")
            elif ext in TEXT_EXTENSIONS and detected_magic in ("pdf", "zip_container", "png", "jpeg", "gif", "gzip", "binary_unknown"):
                hygiene_status = "extension_mismatch"
                uncertainty_tags.append("[EXTENSION_MISMATCH]")

        embedded_meta: Dict[str, str] = {}
        text_excerpt = ""
        extraction_backend = "none"
        archive_manifest: Optional[Dict[str, Any]] = None
        local_companion: List[Dict[str, Any]] = []
        local_admin: List[Dict[str, Any]] = []

        if readable and byte_size > 0 and "[EXTENSION_MISMATCH]" not in uncertainty_tags:
            if ext == ".pdf" and detected_magic == "pdf":
                embedded_meta, text_excerpt, extraction_backend, pdf_warn = extract_pdf_info(full_path, max_text_chars)
                if pdf_warn:
                    parse_warnings.append(pdf_warn)
                    if pdf_warn in ("missing_pdf_header", "truncated_or_malformed_pdf"):
                        hygiene_status = "corrupted_pdf"
                        uncertainty_tags.append("[CORRUPTED_FILE]")
            elif ext == ".docx" and detected_magic == "zip_container":
                embedded_meta, text_excerpt, docx_warn = extract_docx_info(full_path, max_text_chars)
                extraction_backend = "stdlib_docx_xml"
                if docx_warn:
                    parse_warnings.append(docx_warn)
                    hygiene_status = "corrupted_docx"
                    uncertainty_tags.append("[CORRUPTED_FILE]")
            elif ext == ".xlsx" and detected_magic == "zip_container":
                embedded_meta, text_excerpt, xlsx_warn = extract_xlsx_info(full_path, max_text_chars)
                extraction_backend = "stdlib_xlsx_xml"
                if xlsx_warn:
                    parse_warnings.append(xlsx_warn)
                    hygiene_status = "corrupted_xlsx"
                    uncertainty_tags.append("[CORRUPTED_FILE]")
            elif ext in (".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz"):
                archive_manifest, arch_tags, arch_warn = inspect_archive_manifest(full_path, ext)
                extraction_backend = "stdlib_archive_manifest"
                uncertainty_tags.extend(arch_tags)
                if arch_warn:
                    parse_warnings.append(arch_warn)
                    hygiene_status = "corrupted_archive"
                elif archive_manifest and archive_manifest.get("unsafe_paths"):
                    hygiene_status = "unsafe_archive_path_traversal"
            elif ext in TEXT_EXTENSIONS or detected_magic in ("text_utf8", "text_non_utf8"):
                try:
                    raw_full = full_path.read_bytes()[: max(max_text_chars * 4, 256 * 1024)]
                    decoded_text, enc = decode_text_bytes(raw_full)
                    text_excerpt = decoded_text[:max_text_chars]
                    extraction_backend = f"stdlib_text:{enc}"
                    if ext == ".json":
                        try:
                            json.loads(decoded_text)
                        except Exception as jexc:
                            parse_warnings.append(f"json_parse_error: {jexc}")
                    if ext == ".bib":
                        bib_records.extend(parse_bib_entries(decoded_text, rel_path))
                    elif ext == ".ris":
                        bib_records.extend(parse_ris_entries(decoded_text, rel_path))
                    if ext in (".csv", ".tsv", ".json"):
                        local_companion = parse_companion_table(full_path, rel_path, ext, decoded_text)
                        companion_records.extend(local_companion)
                    if ext in (".md", ".txt", ".rst", ".org", ".log", ".yaml", ".yml"):
                        local_admin = parse_admin_notes(decoded_text, rel_path)
                        admin_notes.extend(local_admin)
                except Exception as exc:
                    parse_warnings.append(f"text_read_error: {exc}")

        meta, field_sources = extract_metadata_from_text_and_props(
            rel_path=rel_path,
            filename=filename,
            embedded_meta=embedded_meta,
            text=text_excerpt,
            ext=ext,
        )
        version_cues = extract_version_cues(filename, text_excerpt)
        work_stem = compute_normalized_work_stem(filename, rules)
        parent_stem = strip_role_tokens(work_stem, rules)
        role = classify_artifact_role(rel_path, ext, text_excerpt, local_companion, local_admin, rules)

        # Deduplicate tags preserving order
        uncertainty_tags = list(dict.fromkeys(uncertainty_tags))

        rec: Dict[str, Any] = {
            "rel_path": rel_path,
            "filename": filename,
            "extension": ext,
            "depth": depth,
            "is_symlink": False,
            "readable": readable,
            "read_error": read_err,
            "byte_size": byte_size,
            "mtime_utc": mtime_utc,
            "mode_octal": mode_octal,
            "sha256": sha256_hex,
            "detected_magic": detected_magic,
            "mime_guess": mimetypes.guess_type(filename)[0] or "application/octet-stream",
            "hygiene_status": hygiene_status,
            "artifact_role": role,
            "normalized_work_stem": work_stem,
            "parent_match_stem": parent_stem,
            "metadata": meta,
            "field_sources": field_sources,
            "version_cues": version_cues,
            "uncertainty_tags": uncertainty_tags,
            "parse_warnings": parse_warnings,
            "searchable_excerpt": text_excerpt[:2500],
            "extraction_backend": extraction_backend,
        }
        if archive_manifest is not None:
            rec["archive_manifest"] = archive_manifest
        files_out.append(rec)

    summary = {
        "total_managed_files": len(files_out),
        "total_control_files_excluded": len(control_files),
        "total_bytes": sum(f["byte_size"] for f in files_out if f.get("readable")),
        "unreadable_file_count": sum(1 for f in files_out if not f.get("readable")),
        "corrupted_or_mismatched_count": sum(
            1 for f in files_out
            if "[CORRUPTED_FILE]" in f.get("uncertainty_tags", [])
            or "[EXTENSION_MISMATCH]" in f.get("uncertainty_tags", [])
        ),
        "symlink_count": sum(1 for f in files_out if f.get("is_symlink")),
        "directory_error_count": len(directory_errors),
        "empty_directory_count": len(empty_directories),
        "max_directory_depth": max((f["depth"] for f in files_out), default=0),
        "companion_record_count": len(companion_records),
        "bib_record_count": len(bib_records),
        "admin_note_directive_count": len(admin_notes),
    }

    return {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "input_dir": str(input_dir),
        "summary": summary,
        "control_files": control_files,
        "directory_errors": directory_errors,
        "empty_directories": empty_directories,
        "companion_records": companion_records,
        "bib_records": bib_records,
        "admin_notes": admin_notes,
        "files": files_out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Scan a research library directory for inventory, SHA-256, hygiene, and metadata provenance.")
    ap.add_argument("--input-dir", default="/input", help="Root input directory to scan (never modified).")
    ap.add_argument("--case-json", default=None, help="Path to case.json (defaults to <input-dir>/case.json if present).")
    ap.add_argument("--task-md", default=None, help="Path to task.md (defaults to <input-dir>/task.md if present).")
    ap.add_argument("--rules", default=str(DEFAULT_RULES_PATH), help="Path to library_taxonomy_rules.json.")
    ap.add_argument("--out-inventory", default="/app/work/library_inventory.json", help="Output path for inventory JSON.")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output path for case brief JSON.")
    ap.add_argument("--include-input-meta", action="store_true", help="Include case.json and task.md as managed library files.")
    ap.add_argument("--max-text-chars", type=int, default=8000, help="Maximum characters to extract per file for metadata and excerpting.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    rules = load_rules(Path(args.rules))
    case_json_path = Path(args.case_json) if args.case_json else (input_dir / "case.json")
    task_md_path = Path(args.task_md) if args.task_md else (input_dir / "task.md")
    out_inventory = Path(args.out_inventory)
    out_brief = Path(args.out_brief)

    out_inventory.parent.mkdir(parents=True, exist_ok=True)
    out_brief.parent.mkdir(parents=True, exist_ok=True)

    runtime_tools = probe_runtime_tools()
    brief = build_case_brief(input_dir, case_json_path, task_md_path, out_brief, runtime_tools)
    inventory = scan_library(input_dir, rules, args.include_input_meta, args.max_text_chars)

    out_brief.write_text(json.dumps(brief, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_inventory.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    s = inventory["summary"]
    print(
        f"[INVENTORY_OK] files={s['total_managed_files']} control_excluded={s['total_control_files_excluded']} "
        f"unreadable={s['unreadable_file_count']} corrupted_or_mismatch={s['corrupted_or_mismatched_count']} "
        f"dir_errors={s['directory_error_count']} companion_rows={s['companion_record_count']} "
        f"admin_notes={s['admin_note_directive_count']} -> {out_inventory}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
