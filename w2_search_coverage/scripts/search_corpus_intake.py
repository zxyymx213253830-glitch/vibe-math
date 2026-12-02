#!/usr/bin/env python3
"""Script 1: Deterministic Search Corpus, Reference-Set & Provenance Intake.

Reads /input/case.json, /input/task.md, and all literature/search artifacts under
--input-dir (Crossref JSON, EuropePMC JSON/XML, PubMed/JATS XML, BibTeX, RIS,
CSV/TSV, generic JSON/JSONL, Markdown/TXT, and actual PDFs via graceful backend
fallback). Normalizes persistent identifiers, deduplicates records, detects
retracted/unavailable/conflicting entries, freezes a deterministic reference-set
version hash, extracts retained reference-graph edges and organizer-local import
states, and writes /app/work/case_brief.json + /app/work/search_index.json.

Python 3.8+ standard library baseline. Optional PDF backends (pymupdf/fitz,
pdfplumber, pypdf, PyPDF2, pdftotext) are auto-detected with graceful fallback.
"""

import argparse
import csv
import datetime
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SCHEMA_VERSION = "1.0.0"

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)]+)", re.IGNORECASE)
ARXIV_RE = re.compile(
    r"\b(?:arXiv:\s*)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z\-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)\b",
    re.IGNORECASE,
)
PMID_RE = re.compile(r"\bPMID[:\s#]*(\d{5,9})\b", re.IGNORECASE)
PMCID_RE = re.compile(r"\b(PMC\d{5,9})\b", re.IGNORECASE)
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")

KNOWN_DB_MAP = {
    "pubmed": "PubMed",
    "medline": "PubMed",
    "europepmc": "EuropePMC",
    "epmc": "EuropePMC",
    "pmc": "EuropePMC",
    "crossref": "Crossref",
    "wos": "Web of Science",
    "web of science": "Web of Science",
    "webofscience": "Web of Science",
    "scopus": "Scopus",
    "ieee": "IEEE Xplore",
    "ieee xplore": "IEEE Xplore",
    "ieeexplore": "IEEE Xplore",
    "arxiv": "arXiv",
    "biorxiv": "bioRxiv",
    "medrxiv": "medRxiv",
    "cnki": "CNKI",
    "wanfang": "Wanfang",
    "embase": "Embase",
    "cochrane": "Cochrane",
    "openalex": "OpenAlex",
    "semantic scholar": "Semantic Scholar",
    "semanticscholar": "Semantic Scholar",
    "acm": "ACM DL",
    "springer": "Springer",
    "elsevier": "Elsevier",
    "nature": "Nature",
    "wiley": "Wiley",
    "publisher": "Publisher",
    "google scholar": "Google Scholar",
}


def strip_xml_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", str(text))
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_doi(raw: Any) -> Tuple[str, Optional[str]]:
    """Return (canonical_doi, anomaly_or_none)."""
    if raw is None:
        return "", None
    s = str(raw).strip()
    if not s or s.lower() in {"na", "n/a", "none", "null", "-", "unknown"}:
        return "", None
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^doi:\s*", "", s, flags=re.IGNORECASE).strip()
    s = s.rstrip(".,;)]}>\"'")
    if not s:
        return "", None
    m = re.match(r"^(10\.\d{4,9}/\S+)$", s)
    if not m:
        return "", "MALFORMED_DOI"
    return m.group(1).lower(), None


def normalize_pmid(raw: Any) -> str:
    if raw is None:
        return ""
    s = re.sub(r"^pmid[:\s#]*", "", str(raw).strip(), flags=re.IGNORECASE)
    m = re.match(r"^(\d{5,9})$", s)
    return m.group(1) if m else ""


def normalize_pmcid(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip().upper()
    m = re.match(r"^(PMC\d{5,9})$", s)
    return m.group(1) if m else ""


def normalize_arxiv(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    s = re.sub(r"^https?://arxiv\.org/(?:abs|pdf)/", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^arxiv:\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\.pdf$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"v\d+$", "", s, flags=re.IGNORECASE).strip()
    if re.match(r"^(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[a-z]{2})?/\d{7})$", s, re.IGNORECASE):
        return s.lower()
    return ""


def normalize_year(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw if 1800 <= raw <= 2100 else None
    if isinstance(raw, list) and raw:
        return normalize_year(raw[0])
    m = YEAR_RE.search(str(raw))
    if m:
        y = int(m.group(1))
        if 1800 <= y <= 2100:
            return y
    return None


def normalize_title(title: str) -> str:
    if not title:
        return ""
    t = strip_xml_html(title)
    # Strip lightweight LaTeX commands/braces common in BibTeX
    t = re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", r"\1", t)
    t = t.replace("{", "").replace("}", "")
    # Decompose accented Latin letters while preserving CJK characters
    out_chars = []
    for ch in unicodedata.normalize("NFKD", t):
        if unicodedata.category(ch) == "Mn":
            continue
        out_chars.append(ch)
    t = "".join(out_chars).lower()
    t = re.sub(r"[^\w\u4e00-\u9fff]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def normalize_source_name(raw: Any, fallback: str = "Unknown") -> str:
    if raw is None:
        return fallback
    s = str(raw).strip()
    if not s:
        return fallback
    low = re.sub(r"[_\-]+", " ", s.lower()).strip()
    for k, v in KNOWN_DB_MAP.items():
        if low == k or k in low.split():
            return v
    for k, v in KNOWN_DB_MAP.items():
        if len(k) >= 4 and k in low:
            return v
    return s


def extract_first_author_surname(authors: Any) -> str:
    if not authors:
        return ""
    first = ""
    if isinstance(authors, list):
        item = authors[0]
        if isinstance(item, dict):
            fam = item.get("family") or item.get("lastName") or item.get("last") or ""
            if fam:
                return normalize_title(str(fam))
            full = item.get("fullName") or item.get("name") or ""
            first = str(full)
        else:
            first = str(item)
    else:
        s = str(authors).strip()
        for sep in [";", " and ", "|", "\n"]:
            if sep in s:
                first = s.split(sep)[0].strip()
                break
        if not first:
            # Handle "Smith J, Doe A" vs "Smith, John"
            parts = [p.strip() for p in s.split(",") if p.strip()]
            if len(parts) >= 2:
                # If first token looks like "Last Initials" (2 tokens, 2nd short uppercase)
                toks = parts[0].split()
                if len(toks) == 2 and len(toks[1]) <= 3 and toks[1].isupper():
                    return normalize_title(toks[0])
                # Otherwise "Last, First"
                if len(toks) == 1:
                    return normalize_title(parts[0])
                first = parts[0]
            else:
                first = s
    first = first.strip()
    if not first:
        return ""
    if "," in first:
        return normalize_title(first.split(",")[0])
    # Check for CJK name
    if re.search(r"[\u4e00-\u9fff]", first):
        return normalize_title(first)
    toks = [t for t in re.split(r"\s+", first) if t]
    if not toks:
        return ""
    # Handle "Smith AB" pattern
    if len(toks) >= 2 and len(toks[-1]) <= 3 and toks[-1].replace(".", "").isupper():
        return normalize_title(toks[0])
    return normalize_title(toks[-1])


def normalize_authors_list(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        out = []
        for item in raw:
            if isinstance(item, dict):
                fam = str(item.get("family") or item.get("lastName") or "").strip()
                giv = str(item.get("given") or item.get("firstName") or item.get("initials") or "").strip()
                full = str(item.get("fullName") or item.get("name") or "").strip()
                if fam and giv:
                    out.append(f"{fam}, {giv}")
                elif full:
                    out.append(full)
                elif fam:
                    out.append(fam)
            else:
                s = str(item).strip()
                if s:
                    out.append(s)
        return out
    s = str(raw).strip()
    if not s:
        return []
    for sep in [";", " and ", "|", "\n"]:
        if sep in s:
            return [p.strip() for p in s.split(sep) if p.strip()]
    return [s]


def normalize_keywords(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        out = []
        for item in raw:
            if isinstance(item, dict):
                val = item.get("descriptorName") or item.get("term") or item.get("name") or ""
                if val:
                    out.append(str(val).strip())
            else:
                s = str(item).strip()
                if s:
                    out.append(s)
        return out
    s = str(raw).strip()
    if not s:
        return []
    return [p.strip() for p in re.split(r"[;|,]\s*", s) if p.strip()]


def parse_bool_flag(raw: Any) -> Optional[bool]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in {"1", "true", "yes", "y", "retracted", "withdrawn", "oa"}:
        return True
    if s in {"0", "false", "no", "n"}:
        return False
    return None


def title_similarity(t1: str, t2: str) -> float:
    n1 = normalize_title(t1)
    n2 = normalize_title(t2)
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0
    seq = SequenceMatcher(None, n1, n2).ratio()
    s1 = set(n1.split())
    s2 = set(n2.split())
    jacc = len(s1 & s2) / max(len(s1 | s2), 1)
    return round(0.65 * seq + 0.35 * jacc, 4)


def detect_pdf_tools() -> Dict[str, Any]:
    avail = {}
    for mod in ("fitz", "pdfplumber", "pypdf", "PyPDF2"):
        try:
            __import__(mod)
            avail[mod] = True
        except Exception:
            avail[mod] = False
    avail["pdftotext"] = shutil.which("pdftotext") is not None
    return avail


def extract_pdf_text(pdf_path: Path) -> Tuple[str, List[Tuple[int, str]], str]:
    """Return (full_text, [(page_num, page_text), ...], backend_used)."""
    # 1. PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(str(pdf_path))
        pages = []
        for idx, page in enumerate(doc, start=1):
            pages.append((idx, page.get_text("text") or ""))
        doc.close()
        full = "\n\n".join(p[1] for p in pages)
        if full.strip():
            return full, pages, "pymupdf"
    except Exception:
        pass

    # 2. pdfplumber
    try:
        import pdfplumber  # type: ignore

        pages = []
        with pdfplumber.open(str(pdf_path)) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                pages.append((idx, page.extract_text() or ""))
        full = "\n\n".join(p[1] for p in pages)
        if full.strip():
            return full, pages, "pdfplumber"
    except Exception:
        pass

    # 3. pypdf / PyPDF2
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(str(pdf_path))
            pages = []
            for idx, page in enumerate(reader.pages, start=1):
                pages.append((idx, page.extract_text() or ""))
            full = "\n\n".join(p[1] for p in pages)
            if full.strip():
                return full, pages, mod_name
        except Exception:
            pass

    # 4. pdftotext CLI
    if shutil.which("pdftotext"):
        try:
            res = subprocess.run(
                ["pdftotext", "-layout", str(pdf_path), "-"],
                capture_output=True,
                text=True,
                timeout=30,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode == 0 and res.stdout.strip():
                raw_pages = res.stdout.split("\x0c")
                pages = [(i + 1, txt) for i, txt in enumerate(raw_pages) if txt.strip()]
                return res.stdout, pages, "pdftotext"
        except Exception:
            pass

    # 5. Minimal pure-Python PDF literal fallback (works on uncompressed PDFs)
    try:
        raw = pdf_path.read_bytes()
        chunks = []
        for m in re.finditer(rb"\(([^()\\]{3,300})\)\s*Tj", raw):
            try:
                txt = m.group(1).decode("latin-1", errors="ignore")
                if sum(c.isprintable() for c in txt) / max(len(txt), 1) > 0.85:
                    chunks.append(txt)
            except Exception:
                continue
        text = " ".join(chunks).strip()
        if len(text) >= 40:
            return text, [(1, text)], "stdlib_pdf_literal_fallback"
    except Exception:
        pass

    return "", [], "UNREADABLE_PDF"


def make_base_record(
    raw: Dict[str, Any],
    locator: str,
    default_source: str = "Unknown",
    default_role: str = "retrieved_hits",
) -> Dict[str, Any]:
    """Normalize a dictionary into a canonical bibliographic record."""
    # Flexible key getter (case-insensitive)
    low_map = {str(k).strip().lower(): v for k, v in raw.items()}

    def pick(*keys: str) -> Any:
        for k in keys:
            if k in low_map and low_map[k] not in (None, "", []):
                return low_map[k]
        return None

    raw_doi = pick("doi", "do", "canonical_doi")
    doi, doi_anom = normalize_doi(raw_doi)
    pmid = normalize_pmid(pick("pmid", "pubmed_id", "pm"))
    pmcid = normalize_pmcid(pick("pmcid", "pmc_id"))
    arxiv = normalize_arxiv(pick("arxiv", "arxiv_id", "eprint"))

    title_val = pick("title", "ti", "t1", "article_title", "paper_title", "document_title")
    if isinstance(title_val, list):
        title_str = " ".join(strip_xml_html(str(x)) for x in title_val if x)
    else:
        title_str = strip_xml_html(str(title_val or ""))

    abstract_val = pick("abstract", "abstracttext", "ab", "n2", "summary")
    abstract_str = strip_xml_html(str(abstract_val or ""))

    full_text_val = pick("full_text", "fulltext", "body_text", "text")
    full_text_str = str(full_text_val or "")[:40000]

    authors_list = normalize_authors_list(
        pick("authors", "author", "authorstring", "authorlist", "au", "a1", "creators")
    )
    first_surname = extract_first_author_surname(authors_list)

    year = normalize_year(
        pick(
            "year",
            "pubyear",
            "pub_year",
            "publication_year",
            "py",
            "y1",
            "issued",
            "published_year",
            "date",
        )
    )

    venue_val = pick(
        "journal",
        "journaltitle",
        "container-title",
        "venue",
        "source_title",
        "booktitle",
        "jo",
        "jf",
        "t2",
        "publisher",
    )
    if isinstance(venue_val, list):
        venue_str = str(venue_val[0]) if venue_val else ""
    else:
        venue_str = strip_xml_html(str(venue_val or ""))

    keywords = normalize_keywords(
        pick("keywords", "keywordlist", "kw", "mesh", "meshheadinglist", "terms", "subject", "tags")
    )

    doc_type_val = pick("doc_type", "pub_type", "pubtype", "type", "ty", "document_type", "genre")
    if isinstance(doc_type_val, list):
        doc_type = ", ".join(str(x) for x in doc_type_val if x)
    elif isinstance(doc_type_val, dict):
        doc_type = ", ".join(str(x) for x in doc_type_val.get("pubType", []) if x)
    else:
        doc_type = str(doc_type_val or "").strip()

    language = str(pick("language", "lang", "la") or "").strip().lower()
    if language in {"eng", "english"}:
        language = "en"
    elif language in {"chi", "zho", "chinese", "zh-cn"}:
        language = "zh"

    src_raw = pick("database", "source_db", "source_database", "db", "source", "origin_db")
    if isinstance(src_raw, list):
        sources = sorted({normalize_source_name(s, default_source) for s in src_raw if s})
    elif src_raw:
        sources = sorted(
            {
                normalize_source_name(part.strip(), default_source)
                for part in re.split(r"[;,|]", str(src_raw))
                if part.strip()
            }
        )
    else:
        sources = [normalize_source_name(default_source, "Unknown")]

    qids_raw = pick("query_ids", "query_id", "matched_queries", "search_id")
    if isinstance(qids_raw, list):
        query_ids = [str(x).strip() for x in qids_raw if str(x).strip()]
    elif qids_raw:
        query_ids = [x.strip() for x in re.split(r"[;,|]", str(qids_raw)) if x.strip()]
    else:
        query_ids = []

    iter_raw = pick("iteration", "round", "search_round", "batch_id", "import_batch")
    iterations = [str(iter_raw).strip()] if iter_raw not in (None, "") else []

    status_str = str(pick("status", "record_status", "availability", "access_status") or "").strip()
    is_retracted = parse_bool_flag(pick("retracted", "is_retracted", "isretracted")) or False
    if re.search(r"\bretract(?:ed|ion)?\b|\bwithdrawn\b", status_str, re.IGNORECASE):
        is_retracted = True
    if re.match(r"^(?:retracted|withdrawn)\s*[:\[]", title_str, re.IGNORECASE):
        is_retracted = True

    ft_avail_flag = parse_bool_flag(pick("fulltext_available", "full_text_available", "has_fulltext"))
    is_oa = parse_bool_flag(pick("is_open_access", "isopenaccess", "open_access", "oa"))
    fulltext_unavailable = False
    if ft_avail_flag is False:
        fulltext_unavailable = True
    if re.search(
        r"paywall|unavailable|no[\s_-]*full[\s_-]*text|restricted|access[\s_-]*denied",
        status_str,
        re.IGNORECASE,
    ):
        fulltext_unavailable = True

    anomalies: List[str] = []
    if doi_anom:
        anomalies.append(doi_anom)
    if not doi and not pmid and not pmcid and not arxiv:
        anomalies.append("MISSING_PERSISTENT_ID")
    if not title_str:
        anomalies.append("MISSING_TITLE")
    if year is None:
        anomalies.append("MISSING_YEAR")
    if not abstract_str and not full_text_str:
        anomalies.append("MISSING_ABSTRACT")
    if is_retracted:
        anomalies.append("FLAGGED_RETRACTED")
    if fulltext_unavailable:
        anomalies.append("FULLTEXT_UNAVAILABLE")

    explicit_id = str(
        pick("ref_id", "seed_id", "paper_id", "doc_id", "record_id", "id", "citekey") or ""
    ).strip()
    inclusion_reason = str(
        pick("inclusion_reason", "reason", "relevance_note", "note", "notes", "evidence") or ""
    ).strip()
    relevance_label = pick("relevance", "label", "is_relevant", "gold_label", "adjudication")

    return {
        "input_id": explicit_id,
        "doi": doi,
        "raw_doi": str(raw_doi or "").strip(),
        "pmid": pmid,
        "pmcid": pmcid,
        "arxiv": arxiv,
        "title": title_str,
        "norm_title": normalize_title(title_str),
        "authors": authors_list,
        "first_author_surname": first_surname,
        "year": year,
        "venue": venue_str,
        "abstract": abstract_str,
        "keywords": keywords,
        "full_text": full_text_str,
        "doc_type": doc_type,
        "language": language,
        "is_open_access": is_oa,
        "is_retracted": is_retracted,
        "fulltext_unavailable": fulltext_unavailable,
        "status_note": status_str,
        "sources": sources,
        "query_ids": query_ids,
        "iterations": iterations,
        "inclusion_reason": inclusion_reason,
        "relevance_label": relevance_label,
        "anomalies": sorted(set(anomalies)),
        "locators": [locator],
        "role": default_role,
    }


def parse_crossref_work(work: Dict[str, Any], locator: str, default_role: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Parse a single Crossref work item + extract retained reference-graph edges."""
    year = None
    for date_key in ("published-print", "published-online", "issued", "created"):
        val = work.get(date_key)
        if isinstance(val, dict) and val.get("date-parts"):
            dp = val["date-parts"]
            if isinstance(dp, list) and dp and isinstance(dp[0], list) and dp[0]:
                year = normalize_year(dp[0][0])
                if year:
                    break
    is_retracted = False
    for upd in work.get("update-to", []) or []:
        if isinstance(upd, dict) and re.search(
            r"retract|withdraw", str(upd.get("type", "") or upd.get("label", "")), re.IGNORECASE
        ):
            is_retracted = True
    rel = work.get("relation") or {}
    if isinstance(rel, dict) and any("retract" in str(k).lower() for k in rel.keys()):
        is_retracted = True

    normalized_dict = {
        "doi": work.get("DOI") or work.get("doi"),
        "title": work.get("title"),
        "authors": work.get("author"),
        "year": year,
        "journal": work.get("container-title"),
        "abstract": work.get("abstract"),
        "keywords": work.get("subject"),
        "doc_type": work.get("type"),
        "language": work.get("language"),
        "retracted": is_retracted,
        "database": "Crossref",
    }
    rec = make_base_record(normalized_dict, locator, default_source="Crossref", default_role=default_role)
    citing_key = rec["doi"] or rec["input_id"] or rec["norm_title"][:60]

    edges: List[Dict[str, Any]] = []
    for idx, ref in enumerate(work.get("reference", []) or []):
        if not isinstance(ref, dict):
            continue
        cited_doi, _ = normalize_doi(ref.get("DOI") or ref.get("doi"))
        cited_title = strip_xml_html(str(ref.get("article-title") or ref.get("unstructured") or ""))
        cited_year = normalize_year(ref.get("year"))
        cited_key = cited_doi or normalize_title(cited_title)[:60]
        if citing_key and cited_key:
            edges.append(
                {
                    "citing_id": citing_key,
                    "cited_id": cited_key,
                    "citing_doi": rec["doi"],
                    "cited_doi": cited_doi,
                    "cited_title": cited_title,
                    "cited_year": cited_year,
                    "edge_type": "cites",
                    "locator": f"{locator}#reference[{idx}]",
                }
            )
    return rec, edges


def parse_europepmc_item(item: Dict[str, Any], locator: str, default_role: str) -> Dict[str, Any]:
    kw_list: List[str] = []
    if isinstance(item.get("keywordList"), dict):
        kw_list.extend(item["keywordList"].get("keyword", []) or [])
    if isinstance(item.get("meshHeadingList"), dict):
        for mh in item["meshHeadingList"].get("meshHeading", []) or []:
            if isinstance(mh, dict) and mh.get("descriptorName"):
                kw_list.append(str(mh["descriptorName"]))
    authors = item.get("authorString")
    if isinstance(item.get("authorList"), dict) and item["authorList"].get("author"):
        authors = item["authorList"]["author"]
    pub_types = item.get("pubType")
    if isinstance(item.get("pubTypeList"), dict):
        pub_types = item["pubTypeList"].get("pubType", pub_types)
    is_retracted = False
    if isinstance(pub_types, list) and any("retract" in str(x).lower() for x in pub_types):
        is_retracted = True
    elif "retract" in str(pub_types or "").lower():
        is_retracted = True

    d = {
        "id": item.get("id"),
        "pmid": item.get("pmid"),
        "pmcid": item.get("pmcid"),
        "doi": item.get("doi"),
        "title": item.get("title"),
        "authors": authors,
        "year": item.get("pubYear"),
        "journal": item.get("journalTitle"),
        "abstract": item.get("abstractText"),
        "keywords": kw_list,
        "doc_type": pub_types,
        "language": item.get("language"),
        "is_open_access": item.get("isOpenAccess") == "Y" or parse_bool_flag(item.get("isOpenAccess")),
        "retracted": is_retracted,
        "database": "EuropePMC",
    }
    return make_base_record(d, locator, default_source="EuropePMC", default_role=default_role)


def parse_query_obj(obj: Dict[str, Any], locator: str, idx: int) -> Optional[Dict[str, Any]]:
    low = {str(k).strip().lower(): v for k, v in obj.items()}
    qstr = (
        low.get("query_string")
        or low.get("boolean_query")
        or low.get("query")
        or low.get("search_string")
        or low.get("strategy")
        or low.get("expression")
    )
    if not qstr or not isinstance(qstr, str) or not qstr.strip():
        return None
    qid = str(low.get("query_id") or low.get("id") or low.get("name") or f"Q{idx}").strip()
    db_raw = low.get("database") or low.get("databases") or low.get("source") or low.get("sources") or "All"
    if isinstance(db_raw, list):
        dbs = [normalize_source_name(x, "All") for x in db_raw if x]
    else:
        dbs = [normalize_source_name(p.strip(), "All") for p in re.split(r"[;,|]", str(db_raw)) if p.strip()]
    field_scope = str(low.get("field_scope") or low.get("fields") or low.get("scope") or "TI+AB+KW+FT").strip()
    date_from = normalize_year(low.get("date_from") or low.get("year_from") or low.get("start_year"))
    date_to = normalize_year(low.get("date_to") or low.get("year_to") or low.get("end_year"))
    # Also handle "date_window": "2018-2023"
    dw = str(low.get("date_window") or low.get("year_range") or "")
    m_dw = re.search(r"((?:19|20)\d{2})\s*[-–—to]+\s*((?:19|20)\d{2})", dw, re.IGNORECASE)
    if m_dw:
        date_from = date_from or int(m_dw.group(1))
        date_to = date_to or int(m_dw.group(2))

    stage_raw = str(low.get("stage") or low.get("phase") or low.get("kind") or "").lower()
    iter_num = low.get("iteration") or low.get("round")
    is_supp = bool(
        parse_bool_flag(low.get("is_supplementary"))
        or "supp" in stage_raw
        or "revis" in stage_raw
        or "snowball" in stage_raw
        or (isinstance(iter_num, int) and iter_num > 1)
        or (isinstance(iter_num, str) and iter_num.isdigit() and int(iter_num) > 1)
    )

    filters = obj.get("filters") if isinstance(obj.get("filters"), dict) else {}
    for fk in ("language", "languages", "doc_type", "doc_types", "pub_type", "open_access_only"):
        if fk in low and low[fk] not in (None, "", []):
            filters[fk] = low[fk]

    hit_ids = low.get("hit_ids") or low.get("matched_ids") or []
    if isinstance(hit_ids, str):
        hit_ids = [x.strip() for x in re.split(r"[;,|]", hit_ids) if x.strip()]

    return {
        "query_id": qid,
        "query_string": qstr.strip(),
        "databases": dbs,
        "field_scope": field_scope,
        "date_from": date_from,
        "date_to": date_to,
        "filters": filters,
        "stage": "supplementary" if is_supp else "baseline",
        "iteration": int(iter_num) if str(iter_num or "").isdigit() else (2 if is_supp else 1),
        "target_causes": low.get("target_causes") or low.get("targets") or [],
        "reported_hit_count": low.get("reported_hit_count") or low.get("hit_count") or low.get("hits"),
        "execution_status": str(low.get("execution_status") or low.get("status") or "recorded").strip(),
        "hit_ids": [str(x) for x in hit_ids] if isinstance(hit_ids, list) else [],
        "locator": locator,
    }


def parse_import_state_obj(obj: Dict[str, Any], locator: str) -> Optional[Dict[str, Any]]:
    low = {str(k).strip().lower(): v for k, v in obj.items()}
    state = low.get("import_state") or low.get("ingestion_status") or low.get("batch_status") or low.get("state") or low.get("status")
    source = low.get("source") or low.get("database") or low.get("provider") or low.get("batch_id")
    if not state or not source:
        return None
    return {
        "source": normalize_source_name(source, str(source)),
        "batch_id": str(low.get("batch_id") or low.get("id") or "").strip(),
        "state": str(state).strip(),
        "record_count": low.get("record_count") or low.get("count") or low.get("imported_count"),
        "expected_count": low.get("expected_count") or low.get("total_count"),
        "cutoff_date": str(low.get("cutoff_date") or low.get("date_to") or low.get("as_of") or "").strip(),
        "error": str(low.get("error") or low.get("timeout_reason") or low.get("notes") or low.get("reason") or "").strip(),
        "locator": locator,
    }


def parse_edge_obj(obj: Dict[str, Any], locator: str) -> Optional[Dict[str, Any]]:
    low = {str(k).strip().lower(): v for k, v in obj.items()}
    citing = low.get("citing_id") or low.get("citing_doi") or low.get("citing") or low.get("source_id") or low.get("from")
    cited = low.get("cited_id") or low.get("cited_doi") or low.get("cited") or low.get("target_id") or low.get("to")
    if not citing or not cited:
        return None
    c1_doi, _ = normalize_doi(citing)
    c2_doi, _ = normalize_doi(cited)
    return {
        "citing_id": c1_doi or str(citing).strip(),
        "cited_id": c2_doi or str(cited).strip(),
        "citing_doi": c1_doi,
        "cited_doi": c2_doi,
        "cited_title": str(low.get("cited_title") or "").strip(),
        "cited_year": normalize_year(low.get("cited_year")),
        "edge_type": str(low.get("edge_type") or low.get("relation") or "cites").strip(),
        "locator": locator,
    }


def parse_bibtex(text: str, rel_path: str, default_source: str, default_role: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    i = 0
    n = len(text)
    while i < n:
        at = text.find("@", i)
        if at == -1:
            break
        m = re.match(r"@([a-zA-Z]+)\s*[\{\(]\s*([^,\s\{\}\(\)]+)\s*,", text[at:])
        if not m:
            i = at + 1
            continue
        entry_type = m.group(1).lower()
        citekey = m.group(2).strip()
        if entry_type in {"comment", "preamble", "string"}:
            i = at + m.end()
            continue
        line_no = text.count("\n", 0, at) + 1
        pos = at + m.end()
        depth = 1
        start_body = pos
        while pos < n and depth > 0:
            ch = text[pos]
            if ch in "{(":
                depth += 1
            elif ch in "})":
                depth -= 1
            pos += 1
        body = text[start_body : pos - 1]
        fields: Dict[str, Any] = {"id": citekey, "doc_type": entry_type}
        # Parse key = {value} or "value" or bare token
        j = 0
        bn = len(body)
        while j < bn:
            fm = re.search(r"([a-zA-Z0-9_\-]+)\s*=\s*", body[j:])
            if not fm:
                break
            fkey = fm.group(1).lower()
            k = j + fm.end()
            while k < bn and body[k].isspace():
                k += 1
            if k >= bn:
                break
            val = ""
            if body[k] == "{":
                d = 1
                k += 1
                vs = k
                while k < bn and d > 0:
                    if body[k] == "{":
                        d += 1
                    elif body[k] == "}":
                        d -= 1
                    k += 1
                val = body[vs : k - 1]
            elif body[k] == '"':
                k += 1
                vs = k
                while k < bn and not (body[k] == '"' and body[k - 1] != "\\"):
                    k += 1
                val = body[vs:k]
                k += 1
            else:
                vs = k
                while k < bn and body[k] not in ",\n\r":
                    k += 1
                val = body[vs:k]
            fields[fkey] = re.sub(r"\s+", " ", val).strip()
            j = k
        records.append(
            make_base_record(
                fields,
                locator=f"{rel_path}:L{line_no}",
                default_source=default_source,
                default_role=default_role,
            )
        )
        i = pos
    return records


def parse_ris(text: str, rel_path: str, default_source: str, default_role: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {}
    authors: List[str] = []
    kws: List[str] = []
    start_line = 1
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip()
        m = re.match(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            if cur:
                if authors:
                    cur["authors"] = authors
                if kws:
                    cur["keywords"] = kws
                records.append(
                    make_base_record(cur, f"{rel_path}:L{start_line}", default_source, default_role)
                )
            cur = {"doc_type": val}
            authors = []
            kws = []
            start_line = lineno
        elif tag == "ER":
            if cur:
                if authors:
                    cur["authors"] = authors
                if kws:
                    cur["keywords"] = kws
                records.append(
                    make_base_record(cur, f"{rel_path}:L{start_line}", default_source, default_role)
                )
            cur = {}
            authors = []
            kws = []
        elif tag in {"TI", "T1"}:
            cur["title"] = val
        elif tag in {"AB", "N2"}:
            cur["abstract"] = (cur.get("abstract", "") + " " + val).strip()
        elif tag in {"AU", "A1"}:
            authors.append(val)
        elif tag in {"PY", "Y1"}:
            cur["year"] = val
        elif tag == "DO":
            cur["doi"] = val
        elif tag in {"AN", "PM"}:
            if val.isdigit():
                cur["pmid"] = val
            else:
                cur["id"] = val
        elif tag in {"JO", "JF", "T2"}:
            cur["journal"] = cur.get("journal") or val
        elif tag == "KW":
            kws.append(val)
        elif tag == "LA":
            cur["language"] = val
        elif tag == "DB":
            cur["database"] = val
        elif tag == "N1":
            cur["notes"] = (cur.get("notes", "") + " " + val).strip()
    if cur:
        if authors:
            cur["authors"] = authors
        if kws:
            cur["keywords"] = kws
        records.append(make_base_record(cur, f"{rel_path}:L{start_line}", default_source, default_role))
    return records


def parse_xml_file(
    text: str, rel_path: str, default_source: str, default_role: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    records: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return records, edges

    def local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1] if "}" in tag else tag

    def child_text(elem: ET.Element, *names: str) -> str:
        want = {n.lower() for n in names}
        for sub in elem.iter():
            if local_tag(sub.tag).lower() in want:
                txt = "".join(sub.itertext()).strip()
                if txt:
                    return txt
        return ""

    # EuropePMC / generic <result>
    results = [e for e in root.iter() if local_tag(e.tag).lower() in {"result", "record", "item"}]
    pubmed_articles = [e for e in root.iter() if local_tag(e.tag).lower() == "pubmedarticle"]
    jats_articles = [e for e in root.iter() if local_tag(e.tag).lower() == "article"]

    if pubmed_articles:
        for idx, art in enumerate(pubmed_articles):
            doi = ""
            pmcid = ""
            for aid in art.iter():
                if local_tag(aid.tag).lower() == "articleid":
                    idtype = (aid.attrib.get("IdType") or "").lower()
                    if idtype == "doi" and aid.text:
                        doi = aid.text.strip()
                    elif idtype == "pmc" and aid.text:
                        pmcid = aid.text.strip()
            authors = []
            for au in art.iter():
                if local_tag(au.tag).lower() == "author":
                    ln = child_text(au, "lastname")
                    fn = child_text(au, "forename", "initials")
                    if ln:
                        authors.append(f"{ln}, {fn}".strip(", "))
            kws = [
                "".join(k.itertext()).strip()
                for k in art.iter()
                if local_tag(k.tag).lower() in {"keyword", "descriptorname"} and "".join(k.itertext()).strip()
            ]
            rec = make_base_record(
                {
                    "pmid": child_text(art, "pmid"),
                    "pmcid": pmcid,
                    "doi": doi,
                    "title": child_text(art, "articletitle"),
                    "abstract": child_text(art, "abstracttext", "abstract"),
                    "year": child_text(art, "year"),
                    "journal": child_text(art, "title", "medlineta"),
                    "authors": authors,
                    "keywords": kws,
                    "language": child_text(art, "language"),
                    "doc_type": child_text(art, "publicationtype"),
                    "database": "PubMed",
                },
                locator=f"{rel_path}#PubmedArticle[{idx}]",
                default_source="PubMed",
                default_role=default_role,
            )
            records.append(rec)
    elif results:
        for idx, res in enumerate(results):
            title = child_text(res, "title")
            doi = child_text(res, "doi")
            pmid = child_text(res, "pmid")
            if not (title or doi or pmid):
                continue
            kws = [
                "".join(k.itertext()).strip()
                for k in res.iter()
                if local_tag(k.tag).lower() in {"keyword", "descriptorname"} and "".join(k.itertext()).strip()
            ]
            rec = make_base_record(
                {
                    "id": child_text(res, "id"),
                    "pmid": pmid,
                    "pmcid": child_text(res, "pmcid"),
                    "doi": doi,
                    "title": title,
                    "authors": child_text(res, "authorstring"),
                    "year": child_text(res, "pubyear", "year"),
                    "journal": child_text(res, "journaltitle", "journal"),
                    "abstract": child_text(res, "abstracttext", "abstract"),
                    "keywords": kws,
                    "doc_type": child_text(res, "pubtype"),
                    "language": child_text(res, "language"),
                    "is_open_access": child_text(res, "isopenaccess"),
                    "database": default_source if default_source != "Unknown" else "EuropePMC",
                },
                locator=f"{rel_path}#result[{idx}]",
                default_source=default_source if default_source != "Unknown" else "EuropePMC",
                default_role=default_role,
            )
            records.append(rec)
    elif jats_articles:
        for idx, art in enumerate(jats_articles):
            doi = ""
            pmid = ""
            pmcid = ""
            for aid in art.iter():
                if local_tag(aid.tag).lower() == "article-id":
                    idtype = (aid.attrib.get("pub-id-type") or "").lower()
                    if idtype == "doi" and aid.text:
                        doi = aid.text.strip()
                    elif idtype == "pmid" and aid.text:
                        pmid = aid.text.strip()
                    elif idtype == "pmc" and aid.text:
                        pmcid = "PMC" + re.sub(r"^PMC", "", aid.text.strip(), flags=re.IGNORECASE)
            kws = [
                "".join(k.itertext()).strip()
                for k in art.iter()
                if local_tag(k.tag).lower() == "kwd" and "".join(k.itertext()).strip()
            ]
            rec = make_base_record(
                {
                    "doi": doi,
                    "pmid": pmid,
                    "pmcid": pmcid,
                    "title": child_text(art, "article-title"),
                    "abstract": child_text(art, "abstract"),
                    "year": child_text(art, "year"),
                    "journal": child_text(art, "journal-title"),
                    "keywords": kws,
                    "database": default_source if default_source != "Unknown" else "Publisher",
                },
                locator=f"{rel_path}#article[{idx}]",
                default_source=default_source if default_source != "Unknown" else "Publisher",
                default_role=default_role,
            )
            records.append(rec)
            citing_key = rec["doi"] or rec["pmid"] or rec["norm_title"][:60]
            for ridx, ref in enumerate(e for e in art.iter() if local_tag(e.tag).lower() == "ref"):
                cdoi = ""
                for pid in ref.iter():
                    if local_tag(pid.tag).lower() == "pub-id" and (pid.attrib.get("pub-id-type") or "").lower() == "doi":
                        cdoi, _ = normalize_doi(pid.text)
                ctitle = child_text(ref, "article-title")
                cyear = normalize_year(child_text(ref, "year"))
                ckey = cdoi or normalize_title(ctitle)[:60]
                if citing_key and ckey:
                    edges.append(
                        {
                            "citing_id": citing_key,
                            "cited_id": ckey,
                            "citing_doi": rec["doi"],
                            "cited_doi": cdoi,
                            "cited_title": ctitle,
                            "cited_year": cyear,
                            "edge_type": "cites",
                            "locator": f"{rel_path}#article[{idx}]/ref[{ridx}]",
                        }
                    )
    return records, edges


def parse_markdown_tables(text: str, rel_path: str) -> List[Tuple[int, List[Dict[str, str]]]]:
    """Extract Markdown pipe tables as list of (start_line, [row_dict, ...])."""
    lines = text.splitlines()
    tables: List[Tuple[int, List[Dict[str, str]]]] = []
    i = 0
    while i < len(lines) - 2:
        if "|" in lines[i] and re.match(r"^\s*\|?\s*[:\-]+\s*(\|\s*[:\-]+\s*)+\|?\s*$", lines[i + 1]):
            headers = [h.strip() for h in lines[i].strip().strip("|").split("|")]
            start_line = i + 1
            rows: List[Dict[str, str]] = []
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                vals = [v.strip() for v in lines[j].strip().strip("|").split("|")]
                row = {}
                for col_idx, h in enumerate(headers):
                    row[h] = vals[col_idx] if col_idx < len(vals) else ""
                row["_line"] = str(j + 1)
                rows.append(row)
                j += 1
            if rows:
                tables.append((start_line, rows))
            i = j
        else:
            i += 1
    return tables


def infer_file_role(rel_path: str, payload_keys: Optional[Set[str]] = None) -> str:
    """Infer file role prioritizing content/schema keys over filename hints."""
    keys = {k.lower() for k in (payload_keys or set())}
    if keys & {"citing", "cited", "citing_id", "cited_id", "citing_doi", "cited_doi", "edges", "reference_graph"}:
        return "reference_graph"
    if keys & {"import_state", "ingestion_status", "batch_status", "import_states"}:
        return "import_states"
    if keys & {"query_string", "boolean_query", "search_string"} and not (keys & {"title", "doi", "pmid"}):
        return "queries"
    if keys & {"inclusion_reason", "is_seed", "gold_standard", "reference_set", "seed_id", "ref_id"}:
        return "reference_set"

    p_low = rel_path.lower().replace("\\", "/")
    if any(tok in p_low for tok in ("seed", "gold", "benchmark", "reference_set", "known_relevant", "refset", "ref_set", "ground_truth")):
        return "reference_set"
    if any(tok in p_low for tok in ("graph", "citation_edge", "citations", "ref_graph", "snowball")):
        return "reference_graph"
    if any(tok in p_low for tok in ("import_state", "ingestion", "import_log", "batch_state")):
        return "import_states"
    if any(tok in p_low for tok in ("query", "queries", "strategy", "strategies", "search_log")):
        return "queries"
    if any(tok in p_low for tok in ("corpus", "papers", "pdfs", "documents", "fulltext")):
        return "corpus_documents"
    if any(tok in p_low for tok in ("hit", "result", "retrieved", "export", "search", "pubmed", "scopus", "wos", "ieee", "crossref", "europepmc", "arxiv", "cnki", "snapshot")):
        return "retrieved_hits"
    return "retrieved_hits"


def infer_source_from_path(rel_path: str) -> str:
    p_low = rel_path.lower()
    for k, v in KNOWN_DB_MAP.items():
        if re.search(rf"(?:^|[_\-/\\.]){re.escape(k)}(?:$|[_\-/\\.])", p_low):
            return v
    return "Unknown"


def parse_pdf_document(pdf_path: Path, rel_path: str, role: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]], str]:
    full_text, pages, backend = extract_pdf_text(pdf_path)
    if backend == "UNREADABLE_PDF" or not full_text.strip():
        rec = make_base_record(
            {
                "id": pdf_path.stem,
                "title": "",
                "status": "UNREADABLE_PDF",
                "fulltext_available": False,
                "database": "LocalPDF",
            },
            locator=f"{rel_path}:p1",
            default_source="LocalPDF",
            default_role=role,
        )
        rec["anomalies"] = sorted(set(rec["anomalies"] + ["UNREADABLE_PDF"]))
        return rec, [], backend

    p1 = pages[0][1] if pages else full_text[:4000]
    doi_m = DOI_RE.search(p1) or DOI_RE.search(full_text[:6000])
    doi = doi_m.group(1) if doi_m else ""
    pmid_m = PMID_RE.search(p1) or PMID_RE.search(full_text[:6000])
    pmid = pmid_m.group(1) if pmid_m else ""
    pmcid_m = PMCID_RE.search(p1) or PMCID_RE.search(full_text[:6000])
    pmcid = pmcid_m.group(1) if pmcid_m else ""
    arxiv_m = ARXIV_RE.search(p1)
    arxiv = arxiv_m.group(1) if arxiv_m else ""

    # Title heuristic: first meaningful non-metadata line(s) on page 1
    lines = [ln.strip() for ln in p1.splitlines() if ln.strip()]
    title_candidates = []
    for ln in lines[:12]:
        if re.match(r"^(?:doi|http|issn|vol\.|volume|accepted|received|published|journal|arxiv|page|\d+$)", ln, re.IGNORECASE):
            continue
        if len(ln) >= 12:
            title_candidates.append(ln)
            if len(" ".join(title_candidates)) >= 45:
                break
    title = " ".join(title_candidates[:2]) if title_candidates else ""

    # Abstract heuristic
    abstract = ""
    abs_m = re.search(
        r"\bAbstract\b[:.\s]*(.{40,2500}?)(?:\n\s*(?:Keywords?|Index Terms|1\.?\s+Introduction|Introduction)\b|\n\n)",
        full_text[:10000],
        re.IGNORECASE | re.DOTALL,
    )
    if abs_m:
        abstract = re.sub(r"\s+", " ", abs_m.group(1)).strip()

    # Keywords heuristic
    keywords: List[str] = []
    kw_m = re.search(
        r"(?:Keywords?|Index Terms)\s*[:—\-]\s*([^\n]{5,400})",
        full_text[:10000],
        re.IGNORECASE,
    )
    if kw_m:
        keywords = [k.strip(" .;") for k in re.split(r"[;,·•]", kw_m.group(1)) if k.strip(" .;")]

    year = normalize_year(p1[:2000])
    is_retracted = bool(re.search(r"\bRETRACTED\b|\bRETRACTION NOTICE\b|\bWITHDRAWN\b", p1[:2000], re.IGNORECASE))

    rec = make_base_record(
        {
            "id": pdf_path.stem,
            "doi": doi,
            "pmid": pmid,
            "pmcid": pmcid,
            "arxiv": arxiv,
            "title": title,
            "abstract": abstract,
            "keywords": keywords,
            "year": year,
            "full_text": full_text[:40000],
            "retracted": is_retracted,
            "fulltext_available": True,
            "database": "LocalPDF",
        },
        locator=f"{rel_path}:p1-p{len(pages)}",
        default_source="LocalPDF",
        default_role=role,
    )
    rec["pdf_backend"] = backend
    rec["page_count"] = len(pages)

    # Extract cited DOIs from References section into retained reference graph
    edges: List[Dict[str, Any]] = []
    ref_sec = re.search(r"\b(?:References|Bibliography)\b(.+)$", full_text, re.IGNORECASE | re.DOTALL)
    citing_key = rec["doi"] or rec["pmid"] or rec["input_id"]
    if ref_sec and citing_key:
        seen_cited: Set[str] = set()
        for r_idx, dm in enumerate(DOI_RE.finditer(ref_sec.group(1))):
            cdoi, _ = normalize_doi(dm.group(1))
            if cdoi and cdoi != rec["doi"] and cdoi not in seen_cited:
                seen_cited.add(cdoi)
                edges.append(
                    {
                        "citing_id": citing_key,
                        "cited_id": cdoi,
                        "citing_doi": rec["doi"],
                        "cited_doi": cdoi,
                        "cited_title": "",
                        "cited_year": None,
                        "edge_type": "cites",
                        "locator": f"{rel_path}#references[{r_idx}]",
                    }
                )
    return rec, edges, backend


def ingest_json_payload(
    data: Any,
    rel_path: str,
    forced_role: Optional[str],
    default_source: str,
    records_by_role: Dict[str, List[Dict[str, Any]]],
    queries: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    import_states: List[Dict[str, Any]],
) -> int:
    """Ingest arbitrary JSON payload (Crossref, EuropePMC, or structured bundle)."""
    added = 0

    # 1. Crossref envelope
    if isinstance(data, dict) and isinstance(data.get("message"), dict):
        msg = data["message"]
        role = forced_role or infer_file_role(rel_path)
        if isinstance(msg.get("items"), list):
            for idx, work in enumerate(msg["items"]):
                if isinstance(work, dict):
                    rec, w_edges = parse_crossref_work(work, f"{rel_path}#items[{idx}]", role)
                    records_by_role[role].append(rec)
                    edges.extend(w_edges)
                    added += 1
            return added
        elif msg.get("DOI") or msg.get("title"):
            rec, w_edges = parse_crossref_work(msg, f"{rel_path}#message", role)
            records_by_role[role].append(rec)
            edges.extend(w_edges)
            return 1

    # 2. EuropePMC envelope
    if isinstance(data, dict) and isinstance(data.get("resultList"), dict):
        res_list = data["resultList"].get("result", [])
        role = forced_role or infer_file_role(rel_path)
        if isinstance(res_list, list):
            for idx, item in enumerate(res_list):
                if isinstance(item, dict):
                    rec = parse_europepmc_item(item, f"{rel_path}#result[{idx}]", role)
                    records_by_role[role].append(rec)
                    added += 1
            return added

    # 3. Structured multi-section dict
    if isinstance(data, dict):
        # Reference set / seeds
        for key in ("reference_set", "seeds", "seed_papers", "gold_standard", "known_relevant", "benchmark_papers"):
            if isinstance(data.get(key), list):
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        records_by_role["reference_set"].append(
                            make_base_record(item, f"{rel_path}#{key}[{idx}]", default_source, "reference_set")
                        )
                        added += 1

        # Retrieved hits / search results
        for key in ("retrieved_records", "retrieved_hits", "hits", "results", "candidates", "records", "works", "items"):
            if isinstance(data.get(key), list):
                role = forced_role or ("reference_set" if key == "seeds" else "retrieved_hits")
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        if "DOI" in item and isinstance(item.get("title"), list):
                            rec, w_edges = parse_crossref_work(item, f"{rel_path}#{key}[{idx}]", role)
                            records_by_role[role].append(rec)
                            edges.extend(w_edges)
                        elif "pmid" in item and ("authorString" in item or "pubYear" in item):
                            records_by_role[role].append(parse_europepmc_item(item, f"{rel_path}#{key}[{idx}]", role))
                        else:
                            records_by_role[role].append(
                                make_base_record(item, f"{rel_path}#{key}[{idx}]", default_source, role)
                            )
                        added += 1

        # Corpus documents
        for key in ("corpus", "corpus_documents", "documents", "papers", "articles"):
            if isinstance(data.get(key), list):
                role = forced_role or "corpus_documents"
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        records_by_role[role].append(
                            make_base_record(item, f"{rel_path}#{key}[{idx}]", default_source, role)
                        )
                        added += 1

        # Queries / search strategies / iterations
        for key in ("queries", "search_strategies", "baseline_queries", "supplementary_queries", "iterations", "search_runs"):
            if isinstance(data.get(key), list):
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        qobj = parse_query_obj(item, f"{rel_path}#{key}[{idx}]", len(queries) + 1)
                        if qobj:
                            if key == "supplementary_queries":
                                qobj["stage"] = "supplementary"
                            queries.append(qobj)
                            added += 1
                        # If iteration object also embeds inline hit records, ingest them too!
                        for sub_hit_key in ("hits", "results", "records"):
                            if isinstance(item.get(sub_hit_key), list):
                                qid = qobj["query_id"] if qobj else str(item.get("query_id") or f"Q{idx+1}")
                                for hidx, hrec in enumerate(item[sub_hit_key]):
                                    if isinstance(hrec, dict):
                                        r = make_base_record(
                                            hrec,
                                            f"{rel_path}#{key}[{idx}].{sub_hit_key}[{hidx}]",
                                            default_source,
                                            "retrieved_hits",
                                        )
                                        if qid not in r["query_ids"]:
                                            r["query_ids"].append(qid)
                                        records_by_role["retrieved_hits"].append(r)
                                        added += 1

        # Reference graph edges
        for key in ("reference_graph", "edges", "citations", "citation_edges", "links"):
            if isinstance(data.get(key), list):
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        e = parse_edge_obj(item, f"{rel_path}#{key}[{idx}]")
                        if e:
                            edges.append(e)
                            added += 1

        # Incremental import states
        for key in ("import_states", "source_states", "ingestion_states", "batches", "imports"):
            if isinstance(data.get(key), list):
                for idx, item in enumerate(data[key]):
                    if isinstance(item, dict):
                        st = parse_import_state_obj(item, f"{rel_path}#{key}[{idx}]")
                        if st:
                            import_states.append(st)
                            added += 1
            elif isinstance(data.get(key), dict):
                for sk, sv in data[key].items():
                    if isinstance(sv, dict):
                        sv_copy = dict(sv)
                        sv_copy.setdefault("source", sk)
                        st = parse_import_state_obj(sv_copy, f"{rel_path}#{key}.{sk}")
                        if st:
                            import_states.append(st)
                            added += 1

        # Single-item dict fallback
        if added == 0:
            q_single = parse_query_obj(data, f"{rel_path}#root", len(queries) + 1)
            e_single = parse_edge_obj(data, f"{rel_path}#root")
            s_single = parse_import_state_obj(data, f"{rel_path}#root")
            if q_single and not (data.get("title") or data.get("doi")):
                queries.append(q_single)
                added += 1
            elif e_single and not (data.get("title") or data.get("abstract")):
                edges.append(e_single)
                added += 1
            elif s_single and not (data.get("title") or data.get("doi")):
                import_states.append(s_single)
                added += 1
            elif data.get("title") or data.get("doi") or data.get("pmid"):
                role = forced_role or infer_file_role(rel_path, set(data.keys()))
                if role not in records_by_role:
                    role = "retrieved_hits"
                records_by_role[role].append(make_base_record(data, f"{rel_path}#root", default_source, role))
                added += 1
        return added

    # 4. Top-level JSON list
    if isinstance(data, list) and data:
        first_keys = set(data[0].keys()) if isinstance(data[0], dict) else set()
        role = forced_role or infer_file_role(rel_path, first_keys)
        for idx, item in enumerate(data):
            if not isinstance(item, dict):
                continue
            if role == "queries":
                qobj = parse_query_obj(item, f"{rel_path}[{idx}]", len(queries) + 1)
                if qobj:
                    queries.append(qobj)
                    added += 1
            elif role == "reference_graph":
                e = parse_edge_obj(item, f"{rel_path}[{idx}]")
                if e:
                    edges.append(e)
                    added += 1
            elif role == "import_states":
                st = parse_import_state_obj(item, f"{rel_path}[{idx}]")
                if st:
                    import_states.append(st)
                    added += 1
            else:
                target_role = role if role in records_by_role else "retrieved_hits"
                if "DOI" in item and isinstance(item.get("title"), list):
                    rec, w_edges = parse_crossref_work(item, f"{rel_path}[{idx}]", target_role)
                    records_by_role[target_role].append(rec)
                    edges.extend(w_edges)
                elif "pmid" in item and ("authorString" in item or "pubYear" in item):
                    records_by_role[target_role].append(
                        parse_europepmc_item(item, f"{rel_path}[{idx}]", target_role)
                    )
                else:
                    records_by_role[target_role].append(
                        make_base_record(item, f"{rel_path}[{idx}]", default_source, target_role)
                    )
                added += 1
    return added


def deduplicate_and_detect_conflicts(
    records: List[Dict[str, Any]],
    role_prefix: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Deduplicate records cleanly while logging duplicates and ID conflicts."""
    deduped: List[Dict[str, Any]] = []
    dedup_log: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    by_doi: Dict[str, int] = {}
    by_pmid: Dict[str, int] = {}
    by_pmcid: Dict[str, int] = {}
    by_arxiv: Dict[str, int] = {}
    by_title_year: Dict[Tuple[str, Optional[int]], int] = {}

    def merge_into(dst: Dict[str, Any], src: Dict[str, Any], match_reason: str) -> None:
        dedup_log.append(
            {
                "role": role_prefix,
                "kept_locator": dst["locators"][0],
                "merged_locator": src["locators"][0],
                "match_reason": match_reason,
                "doi": dst["doi"] or src["doi"],
                "title": dst["title"] or src["title"],
            }
        )
        for field in ("doi", "pmid", "pmcid", "arxiv", "title", "venue", "abstract", "full_text", "doc_type", "language", "inclusion_reason", "status_note"):
            if not dst.get(field) and src.get(field):
                dst[field] = src[field]
        if not dst["norm_title"] and src["norm_title"]:
            dst["norm_title"] = src["norm_title"]
        if not dst["authors"] and src["authors"]:
            dst["authors"] = src["authors"]
            dst["first_author_surname"] = src["first_author_surname"]
        if dst["year"] is None and src["year"] is not None:
            dst["year"] = src["year"]
        dst["keywords"] = sorted(set(dst["keywords"]) | set(src["keywords"]))
        dst["sources"] = sorted(set(dst["sources"]) | set(src["sources"]))
        if len(dst["sources"]) > 1 and "Unknown" in dst["sources"]:
            dst["sources"] = [s for s in dst["sources"] if s != "Unknown"]
        dst["query_ids"] = sorted(set(dst["query_ids"]) | set(src["query_ids"]))
        dst["iterations"] = sorted(set(dst["iterations"]) | set(src["iterations"]))
        dst["locators"] = sorted(set(dst["locators"]) | set(src["locators"]))
        dst["is_retracted"] = bool(dst["is_retracted"] or src["is_retracted"])
        dst["fulltext_unavailable"] = bool(dst["fulltext_unavailable"] or src["fulltext_unavailable"])
        if dst["is_open_access"] is None and src["is_open_access"] is not None:
            dst["is_open_access"] = src["is_open_access"]
        dst["anomalies"] = sorted(set(dst["anomalies"]) | set(src["anomalies"]))
        if dst["doi"] and "MISSING_PERSISTENT_ID" in dst["anomalies"]:
            dst["anomalies"].remove("MISSING_PERSISTENT_ID")
        if dst["abstract"] and "MISSING_ABSTRACT" in dst["anomalies"]:
            dst["anomalies"].remove("MISSING_ABSTRACT")

    for rec in records:
        existing_idx: Optional[int] = None
        match_reason = ""
        conflict_found = False

        # Check persistent ID matches first
        for id_key, idx_map, label in (
            (rec["doi"], by_doi, "DOI"),
            (rec["pmid"], by_pmid, "PMID"),
            (rec["pmcid"], by_pmcid, "PMCID"),
            (rec["arxiv"], by_arxiv, "arXiv"),
        ):
            if id_key and id_key in idx_map:
                cand_idx = idx_map[id_key]
                cand = deduped[cand_idx]
                if cand["norm_title"] and rec["norm_title"]:
                    sim = title_similarity(cand["title"], rec["title"])
                    if sim < 0.65:
                        conflict_found = True
                        conflicts.append(
                            {
                                "type": "CONFLICT_SAME_ID_DIFFERENT_TITLE",
                                "role": role_prefix,
                                "identifier_type": label,
                                "identifier": id_key,
                                "title_a": cand["title"],
                                "locator_a": cand["locators"][0],
                                "title_b": rec["title"],
                                "locator_b": rec["locators"][0],
                                "title_similarity": sim,
                            }
                        )
                        cand["anomalies"] = sorted(set(cand["anomalies"] + ["CONFLICT_ID"]))
                        rec["anomalies"] = sorted(set(rec["anomalies"] + ["CONFLICT_ID"]))
                        continue
                existing_idx = cand_idx
                match_reason = f"exact_{label.lower()}"
                break

        # Check normalized title + year match (also catches same paper with conflicting DOIs)
        if existing_idx is None and not conflict_found and len(rec["norm_title"]) >= 18:
            ty_key = (rec["norm_title"], rec["year"])
            if ty_key in by_title_year:
                cand_idx = by_title_year[ty_key]
                cand = deduped[cand_idx]
                if cand["doi"] and rec["doi"] and cand["doi"] != rec["doi"]:
                    conflict_found = True
                    conflicts.append(
                        {
                            "type": "CONFLICT_SAME_TITLE_DIFFERENT_DOI",
                            "role": role_prefix,
                            "title": rec["title"],
                            "year": rec["year"],
                            "doi_a": cand["doi"],
                            "locator_a": cand["locators"][0],
                            "doi_b": rec["doi"],
                            "locator_b": rec["locators"][0],
                        }
                    )
                    cand["anomalies"] = sorted(set(cand["anomalies"] + ["CONFLICT_ID"]))
                    rec["anomalies"] = sorted(set(rec["anomalies"] + ["CONFLICT_ID"]))
                else:
                    existing_idx = cand_idx
                    match_reason = "exact_norm_title_year"

        if existing_idx is not None:
            merge_into(deduped[existing_idx], rec, match_reason)
            d = deduped[existing_idx]
            if d["doi"]:
                by_doi.setdefault(d["doi"], existing_idx)
            if d["pmid"]:
                by_pmid.setdefault(d["pmid"], existing_idx)
            if d["pmcid"]:
                by_pmcid.setdefault(d["pmcid"], existing_idx)
            if d["arxiv"]:
                by_arxiv.setdefault(d["arxiv"], existing_idx)
            if len(d["norm_title"]) >= 18:
                by_title_year.setdefault((d["norm_title"], d["year"]), existing_idx)
        else:
            new_idx = len(deduped)
            deduped.append(rec)
            if not conflict_found:
                if rec["doi"]:
                    by_doi.setdefault(rec["doi"], new_idx)
                if rec["pmid"]:
                    by_pmid.setdefault(rec["pmid"], new_idx)
                if rec["pmcid"]:
                    by_pmcid.setdefault(rec["pmcid"], new_idx)
                if rec["arxiv"]:
                    by_arxiv.setdefault(rec["arxiv"], new_idx)
                if len(rec["norm_title"]) >= 18:
                    by_title_year.setdefault((rec["norm_title"], rec["year"]), new_idx)

    # Assign stable canonical record IDs
    for idx, rec in enumerate(deduped, start=1):
        if role_prefix == "REF" and rec.get("input_id"):
            rec["canonical_id"] = rec["input_id"]
        else:
            rec["canonical_id"] = f"{role_prefix}-{idx:03d}"

    return deduped, dedup_log, conflicts


def compute_reference_set_version(ref_records: List[Dict[str, Any]]) -> str:
    if not ref_records:
        return "refset-empty-00000000"
    fingerprints = sorted(
        f"{r.get('canonical_id','')}|{r.get('doi','')}|{r.get('pmid','')}|{r.get('arxiv','')}|{r.get('norm_title','')}|{r.get('year','')}"
        for r in ref_records
    )
    digest = hashlib.sha256("\n".join(fingerprints).encode("utf-8")).hexdigest()[:16]
    return f"refset-{digest}"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 1: Multi-format search corpus, reference-set & provenance intake."
    )
    ap.add_argument("--input-dir", required=True, help="Directory containing /input files (case.json, task.md, data).")
    ap.add_argument("--work-dir", required=True, help="Scratch working directory (e.g. /app/work).")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json.")
    ap.add_argument("--seed-files", nargs="*", default=[], help="Optional explicit reference/seed file paths.")
    ap.add_argument("--hit-files", nargs="*", default=[], help="Optional explicit retrieved hit file paths.")
    ap.add_argument("--query-files", nargs="*", default=[], help="Optional explicit query/strategy file paths.")
    ap.add_argument("--graph-files", nargs="*", default=[], help="Optional explicit citation/reference graph files.")
    ap.add_argument("--import-state-files", nargs="*", default=[], help="Optional explicit import-state files.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    case_json_path = Path(args.case_json).resolve() if args.case_json else (input_dir / "case.json")
    task_md_path = input_dir / "task.md"

    case_data: Dict[str, Any] = {}
    warnings: List[str] = []
    if case_json_path.is_file():
        try:
            case_data = json.loads(case_json_path.read_text(encoding="utf-8", errors="replace"))
        except Exception as e:
            warnings.append(f"Failed to parse case.json: {e}")
    else:
        warnings.append(f"case.json not found at {case_json_path}")

    case_id = str(case_data.get("case_id") or case_data.get("id") or "UNKNOWN_CASE_ID")
    output_contract = case_data.get("output_contract")

    task_text = ""
    if task_md_path.is_file():
        task_text = task_md_path.read_text(encoding="utf-8", errors="replace")

    forced_roles: Dict[str, str] = {}
    for p in args.seed_files:
        forced_roles[str(Path(p).resolve())] = "reference_set"
    for p in args.hit_files:
        forced_roles[str(Path(p).resolve())] = "retrieved_hits"
    for p in args.query_files:
        forced_roles[str(Path(p).resolve())] = "queries"
    for p in args.graph_files:
        forced_roles[str(Path(p).resolve())] = "reference_graph"
    for p in args.import_state_files:
        forced_roles[str(Path(p).resolve())] = "import_states"

    records_by_role: Dict[str, List[Dict[str, Any]]] = {
        "reference_set": [],
        "retrieved_hits": [],
        "corpus_documents": [],
    }
    queries: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    import_states: List[Dict[str, Any]] = []
    discovered_files: List[Dict[str, Any]] = []

    # Ingest any structured inline sections directly inside case.json
    if case_data:
        ingest_json_payload(
            case_data,
            "case.json",
            forced_role=None,
            default_source="case.json",
            records_by_role=records_by_role,
            queries=queries,
            edges=edges,
            import_states=import_states,
        )

    # Walk all files under --input-dir deterministically
    all_files = sorted(
        p for p in input_dir.rglob("*") if p.is_file() and not p.name.startswith(".")
    )
    for fpath in all_files:
        rel_path = fpath.relative_to(input_dir).as_posix()
        resolved_str = str(fpath.resolve())
        ext = fpath.suffix.lower()
        size_bytes = fpath.stat().st_size

        if fpath.resolve() == case_json_path.resolve():
            discovered_files.append(
                {"path": rel_path, "ext": ext, "bytes": size_bytes, "role": "case_metadata", "status": "parsed"}
            )
            continue

        forced_role = forced_roles.get(resolved_str)
        default_source = infer_source_from_path(rel_path)
        file_entry: Dict[str, Any] = {
            "path": rel_path,
            "ext": ext,
            "bytes": size_bytes,
            "role": forced_role or "auto",
            "status": "parsed",
            "items_extracted": 0,
        }

        try:
            if ext == ".json":
                payload = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
                cnt = ingest_json_payload(
                    payload, rel_path, forced_role, default_source, records_by_role, queries, edges, import_states
                )
                file_entry["items_extracted"] = cnt
                if file_entry["role"] == "auto":
                    file_entry["role"] = infer_file_role(rel_path, set(payload.keys()) if isinstance(payload, dict) else None)
            elif ext in {".jsonl", ".ndjson"}:
                cnt = 0
                lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
                for lno, ln in enumerate(lines, start=1):
                    if not ln.strip():
                        continue
                    obj = json.loads(ln)
                    cnt += ingest_json_payload(
                        obj, f"{rel_path}:L{lno}", forced_role, default_source, records_by_role, queries, edges, import_states
                    )
                file_entry["items_extracted"] = cnt
                if file_entry["role"] == "auto":
                    file_entry["role"] = infer_file_role(rel_path)
            elif ext == ".bib":
                role = forced_role or infer_file_role(rel_path)
                if role not in records_by_role:
                    role = "retrieved_hits"
                recs = parse_bibtex(fpath.read_text(encoding="utf-8", errors="replace"), rel_path, default_source, role)
                records_by_role[role].extend(recs)
                file_entry["role"] = role
                file_entry["items_extracted"] = len(recs)
            elif ext == ".ris":
                role = forced_role or infer_file_role(rel_path)
                if role not in records_by_role:
                    role = "retrieved_hits"
                recs = parse_ris(fpath.read_text(encoding="utf-8", errors="replace"), rel_path, default_source, role)
                records_by_role[role].extend(recs)
                file_entry["role"] = role
                file_entry["items_extracted"] = len(recs)
            elif ext == ".xml":
                role = forced_role or infer_file_role(rel_path)
                if role not in records_by_role:
                    role = "retrieved_hits"
                recs, x_edges = parse_xml_file(
                    fpath.read_text(encoding="utf-8", errors="replace"), rel_path, default_source, role
                )
                records_by_role[role].extend(recs)
                edges.extend(x_edges)
                file_entry["role"] = role
                file_entry["items_extracted"] = len(recs) + len(x_edges)
            elif ext in {".csv", ".tsv"}:
                text = fpath.read_text(encoding="utf-8", errors="replace")
                delim = "\t" if ext == ".tsv" else ","
                if ext == ".csv" and text.splitlines():
                    first_line = text.splitlines()[0]
                    if first_line.count("\t") > first_line.count(","):
                        delim = "\t"
                reader = csv.DictReader(text.splitlines(), delimiter=delim)
                headers = set(reader.fieldnames or [])
                role = forced_role or infer_file_role(rel_path, headers)
                cnt = 0
                for rno, row in enumerate(reader, start=2):
                    if role == "queries":
                        q = parse_query_obj(row, f"{rel_path}:L{rno}", len(queries) + 1)
                        if q:
                            queries.append(q)
                            cnt += 1
                    elif role == "reference_graph":
                        e = parse_edge_obj(row, f"{rel_path}:L{rno}")
                        if e:
                            edges.append(e)
                            cnt += 1
                    elif role == "import_states":
                        st = parse_import_state_obj(row, f"{rel_path}:L{rno}")
                        if st:
                            import_states.append(st)
                            cnt += 1
                    else:
                        target_role = role if role in records_by_role else "retrieved_hits"
                        records_by_role[target_role].append(
                            make_base_record(row, f"{rel_path}:L{rno}", default_source, target_role)
                        )
                        cnt += 1
                file_entry["role"] = role
                file_entry["items_extracted"] = cnt
            elif ext in {".md", ".txt"}:
                text = fpath.read_text(encoding="utf-8", errors="replace")
                if fpath.resolve() == task_md_path.resolve():
                    file_entry["role"] = "task_specification"
                    # Still extract explicit query blocks if present inside task.md
                    q_cnt = 0
                    for qm in re.finditer(
                        r"(?:^|\n)\s*(?:Q\d+|Query\s*\d+|Baseline\s+Query)\s*[:：]\s*`?([^`\n]{8,})`?",
                        text,
                        re.IGNORECASE,
                    ):
                        line_no = text.count("\n", 0, qm.start()) + 1
                        qstr = qm.group(1).strip()
                        if re.search(r"\b(?:AND|OR|NOT)\b|:", qstr):
                            queries.append(
                                {
                                    "query_id": f"Q_TASK_{q_cnt + 1}",
                                    "query_string": qstr,
                                    "databases": ["All"],
                                    "field_scope": "TI+AB+KW+FT",
                                    "date_from": None,
                                    "date_to": None,
                                    "filters": {},
                                    "stage": "baseline",
                                    "iteration": 1,
                                    "target_causes": [],
                                    "reported_hit_count": None,
                                    "execution_status": "extracted_from_task_md",
                                    "hit_ids": [],
                                    "locator": f"{rel_path}:L{line_no}",
                                }
                            )
                            q_cnt += 1
                    file_entry["items_extracted"] = q_cnt
                else:
                    cnt = 0
                    # Extract Markdown tables first
                    tables = parse_markdown_tables(text, rel_path)
                    for start_line, rows in tables:
                        hdrs = {k for k in rows[0].keys() if k != "_line"}
                        t_role = forced_role or infer_file_role(rel_path, hdrs)
                        for row in rows:
                            lno = row.pop("_line", str(start_line))
                            if t_role == "queries":
                                q = parse_query_obj(row, f"{rel_path}:L{lno}", len(queries) + 1)
                                if q:
                                    queries.append(q)
                                    cnt += 1
                            elif t_role == "reference_graph":
                                e = parse_edge_obj(row, f"{rel_path}:L{lno}")
                                if e:
                                    edges.append(e)
                                    cnt += 1
                            elif t_role == "import_states":
                                st = parse_import_state_obj(row, f"{rel_path}:L{lno}")
                                if st:
                                    import_states.append(st)
                                    cnt += 1
                            else:
                                target_role = t_role if t_role in records_by_role else "retrieved_hits"
                                records_by_role[target_role].append(
                                    make_base_record(row, f"{rel_path}:L{lno}", default_source, target_role)
                                )
                                cnt += 1
                    # Extract explicit query lines if no tables or query file
                    if cnt == 0 or (forced_role == "queries") or ("query" in rel_path.lower()):
                        for lno, ln in enumerate(text.splitlines(), start=1):
                            qm = re.match(
                                r"^\s*(?:[-*]\s*)?(Q\d+|S\d+|Query\s*\d+)\s*[:：]\s*`?(.+?)`?\s*$",
                                ln,
                                re.IGNORECASE,
                            )
                            if qm:
                                qid = re.sub(r"\s+", "_", qm.group(1).strip())
                                qstr = qm.group(2).strip()
                                is_supp = qid.upper().startswith("S")
                                queries.append(
                                    {
                                        "query_id": qid,
                                        "query_string": qstr,
                                        "databases": ["All"],
                                        "field_scope": "TI+AB+KW+FT",
                                        "date_from": None,
                                        "date_to": None,
                                        "filters": {},
                                        "stage": "supplementary" if is_supp else "baseline",
                                        "iteration": 2 if is_supp else 1,
                                        "target_causes": [],
                                        "reported_hit_count": None,
                                        "execution_status": "recorded",
                                        "hit_ids": [],
                                        "locator": f"{rel_path}:L{lno}",
                                    }
                                )
                                cnt += 1
                    # Extract bulleted DOI/reference lines if still nothing extracted
                    if cnt == 0:
                        role = forced_role or infer_file_role(rel_path)
                        if role not in records_by_role:
                            role = "retrieved_hits"
                        for lno, ln in enumerate(text.splitlines(), start=1):
                            dm = DOI_RE.search(ln)
                            pm = PMID_RE.search(ln)
                            am = ARXIV_RE.search(ln)
                            if dm or pm or am:
                                records_by_role[role].append(
                                    make_base_record(
                                        {
                                            "doi": dm.group(1) if dm else "",
                                            "pmid": pm.group(1) if pm else "",
                                            "arxiv": am.group(1) if am else "",
                                            "title": re.sub(r"https?://\S+", "", ln).strip(" -*•0123456789.)"),
                                            "year": normalize_year(ln),
                                        },
                                        locator=f"{rel_path}:L{lno}",
                                        default_source=default_source,
                                        default_role=role,
                                    )
                                )
                                cnt += 1
                    file_entry["role"] = forced_role or infer_file_role(rel_path)
                    file_entry["items_extracted"] = cnt
            elif ext == ".pdf":
                role = forced_role or "corpus_documents"
                if role not in records_by_role:
                    role = "corpus_documents"
                rec, p_edges, backend = parse_pdf_document(fpath, rel_path, role)
                records_by_role[role].append(rec)
                edges.extend(p_edges)
                file_entry["role"] = role
                file_entry["pdf_backend"] = backend
                file_entry["items_extracted"] = 1
                if backend == "UNREADABLE_PDF":
                    file_entry["status"] = "unreadable_pdf"
                    warnings.append(f"PDF unreadable (no text extracted): {rel_path}")
            else:
                file_entry["status"] = "skipped_unsupported_ext"
        except Exception as exc:
            file_entry["status"] = f"parse_error: {exc}"
            warnings.append(f"Error parsing {rel_path}: {exc}")

        discovered_files.append(file_entry)

    # Deduplicate each role pool cleanly
    ref_dedup, ref_dlog, ref_conflicts = deduplicate_and_detect_conflicts(records_by_role["reference_set"], "REF")
    ret_dedup, ret_dlog, ret_conflicts = deduplicate_and_detect_conflicts(records_by_role["retrieved_hits"], "RET")
    doc_dedup, doc_dlog, doc_conflicts = deduplicate_and_detect_conflicts(records_by_role["corpus_documents"], "DOC")

    # Enrich reference records' missing abstract/keywords/full_text from corpus_documents (strictly read-only enrichment; does NOT mark as retrieved!)
    doc_by_doi = {d["doi"]: d for d in doc_dedup if d["doi"]}
    doc_by_title = {d["norm_title"]: d for d in doc_dedup if len(d["norm_title"]) >= 18}
    for ref in ref_dedup:
        src_doc = None
        if ref["doi"] and ref["doi"] in doc_by_doi:
            src_doc = doc_by_doi[ref["doi"]]
        elif ref["norm_title"] and ref["norm_title"] in doc_by_title:
            src_doc = doc_by_title[ref["norm_title"]]
        if src_doc:
            for field in ("abstract", "full_text", "venue", "language", "doc_type"):
                if not ref.get(field) and src_doc.get(field):
                    ref[field] = src_doc[field]
            if not ref["keywords"] and src_doc["keywords"]:
                ref["keywords"] = list(src_doc["keywords"])
            ref["enriched_from_corpus_locator"] = src_doc["locators"][0]

    # Deduplicate queries by query_id + query_string
    seen_q: Set[Tuple[str, str]] = set()
    unique_queries: List[Dict[str, Any]] = []
    for q in queries:
        qk = (q["query_id"], q["query_string"])
        if qk not in seen_q:
            seen_q.add(qk)
            unique_queries.append(q)

    # Deduplicate reference graph edges
    seen_e: Set[Tuple[str, str]] = set()
    unique_edges: List[Dict[str, Any]] = []
    for e in edges:
        ek = (e["citing_id"], e["cited_id"])
        if ek not in seen_e and e["citing_id"] != e["cited_id"]:
            seen_e.add(ek)
            unique_edges.append(e)

    # Compute per-source summary across retrieved_records
    source_summary: Dict[str, Dict[str, Any]] = {}
    for rec in ret_dedup:
        for src in rec["sources"]:
            ent = source_summary.setdefault(src, {"retrieved_record_count": 0, "with_doi": 0, "retracted": 0})
            ent["retrieved_record_count"] += 1
            if rec["doi"]:
                ent["with_doi"] += 1
            if rec["is_retracted"]:
                ent["retracted"] += 1

    # Flag eligibility on frozen reference set (keep ALL records; never silently drop!)
    for ref in ref_dedup:
        if ref["is_retracted"]:
            ref["eligibility"] = "FLAGGED_RETRACTED"
        elif "CONFLICT_ID" in ref["anomalies"]:
            ref["eligibility"] = "ELIGIBLE_WITH_CONFLICT"
        elif ref["fulltext_unavailable"]:
            ref["eligibility"] = "ELIGIBLE_FULLTEXT_UNAVAILABLE"
        else:
            ref["eligibility"] = "ELIGIBLE"

    ref_version = compute_reference_set_version(ref_dedup)
    all_anomalies = {
        "id_conflicts": ref_conflicts + ret_conflicts + doc_conflicts,
        "retracted_reference_ids": [r["canonical_id"] for r in ref_dedup if r["is_retracted"]],
        "fulltext_unavailable_reference_ids": [r["canonical_id"] for r in ref_dedup if r["fulltext_unavailable"]],
        "missing_id_reference_ids": [r["canonical_id"] for r in ref_dedup if "MISSING_PERSISTENT_ID" in r["anomalies"]],
        "malformed_doi_reference_ids": [r["canonical_id"] for r in ref_dedup if "MALFORMED_DOI" in r["anomalies"]],
        "unreadable_pdfs": [f["path"] for f in discovered_files if f.get("status") == "unreadable_pdf"],
        "incomplete_import_states": [
            st
            for st in import_states
            if re.search(r"timeout|fail|partial|truncat|pending|incomplete|error|not_imported", st["state"], re.IGNORECASE)
        ],
    }

    search_index = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": case_id,
        "reference_set_version": ref_version,
        "counts": {
            "reference_set_total": len(ref_dedup),
            "reference_set_eligible": sum(1 for r in ref_dedup if r["eligibility"] != "FLAGGED_RETRACTED"),
            "reference_set_flagged_retracted": sum(1 for r in ref_dedup if r["eligibility"] == "FLAGGED_RETRACTED"),
            "retrieved_records_total": len(ret_dedup),
            "corpus_documents_total": len(doc_dedup),
            "queries_total": len(unique_queries),
            "reference_graph_edges_total": len(unique_edges),
            "import_states_total": len(import_states),
        },
        "reference_set": ref_dedup,
        "retrieved_records": ret_dedup,
        "corpus_documents": doc_dedup,
        "queries": unique_queries,
        "reference_graph": unique_edges,
        "import_states": import_states,
        "source_summary": source_summary,
        "dedup_log": ref_dlog + ret_dlog + doc_dlog,
        "anomalies_and_conflicts": all_anomalies,
        "warnings": warnings,
    }

    case_brief = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "output_contract": output_contract,
        "reference_set_version": ref_version,
        "task_md_present": task_md_path.is_file(),
        "task_excerpt": task_text[:1500],
        "counts": search_index["counts"],
        "discovered_files": discovered_files,
        "import_states": import_states,
        "anomalies_summary": {k: len(v) for k, v in all_anomalies.items()},
        "tool_availability": detect_pdf_tools(),
        "warnings": warnings,
    }

    index_out = work_dir / "search_index.json"
    brief_out = work_dir / "case_brief.json"
    index_out.write_text(json.dumps(search_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    brief_out.write_text(json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "status": "ok",
                "case_id": case_id,
                "reference_set_version": ref_version,
                "counts": search_index["counts"],
                "anomalies_summary": case_brief["anomalies_summary"],
                "outputs": {
                    "search_index": str(index_out),
                    "case_brief": str(brief_out),
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
