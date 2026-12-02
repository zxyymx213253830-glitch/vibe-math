#!/usr/bin/env python3
"""Script 1: Multi-format literature corpus intake, deduplication, and locator indexing.

Zero-dependency Python 3.8+ stdlib baseline with graceful optional accelerators
(pymupdf/fitz, pdfplumber, pypdf, pdftotext, python-docx).

Reads /input/case.json, /input/task.md, and all source literature files under --input-dir;
deduplicates records via DOI, arXiv ID, and normalized title+year; classifies evidence depth
(full_text, abstract_only, metadata_only, unreadable); extracts quantitative claims, datasets,
limitations, and polarity signals with exact source locators; and writes:
  - review_corpus_index.json
  - case_brief.json
  - optional screening_scaffold.json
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
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter, defaultdict

SUPPORTED_EXTENSIONS = {
    ".bib", ".ris", ".json", ".jsonl", ".ndjson", ".csv", ".tsv",
    ".xml", ".md", ".txt", ".tex", ".docx", ".pdf",
}

METADATA_FILENAMES = {"case.json", "task.md", "resources.yaml", "resources.yml"}

DEPTH_RANK = {
    "full_text": 3,
    "abstract_only": 2,
    "metadata_only": 1,
    "unreadable": 0,
}

DEPTH_LIMITATION_TAG = {
    "full_text": None,
    "abstract_only": "[ABSTRACT_ONLY_LIMITATION]",
    "metadata_only": "[METADATA_ONLY_LIMITATION]",
    "unreadable": "[UNREADABLE_SOURCE]",
}

KNOWN_BENCHMARKS = [
    "ImageNet", "CIFAR-10", "CIFAR-100", "MNIST", "COCO", "MS-COCO", "VOC",
    "GLUE", "SuperGLUE", "SQuAD", "SQuAD2.0", "MMLU", "GSM8K", "MATH",
    "HumanEval", "MBPP", "TruthfulQA", "HellaSwag", "ARC", "WMT",
    "PubMedQA", "BioASQ", "MedQA", "MIMIC-III", "MIMIC-IV", "CheXpert",
    "HotpotQA", "Natural Questions", "TriviaQA", "MS MARCO", "BEIR", "FEVER",
    "SciFact", "QASPER", "PeerRead", "arXiv", "PubMed", "CORD-19", "Cora",
    "CiteSeer", "OGB", "WikiText", "Penn Treebank", "LibriSpeech", "KITTI",
    "nuScenes", "Waymo", "Cityscapes", "ADE20K", "UCI", "CMEDQA", "C-Eval",
    "CMMLU", "CLUE", "MultiWOZ", "CNN/DailyMail", "XSum", "BookSum",
]

LIMITATION_RE = re.compile(
    r"(limitation|caveat|threat[s]? to validity|weakness|drawback|shortcoming|"
    r"does not generalize|fail[s]? to|degrade[s]?|underperform|small sample|"
    r"high latency|high cost|memory overhead|out-of-domain|hallucinat|"
    r"not evaluated|lack of|unable to|sensitivity to|however,\s+.*(?:drop|worse|lower|limited)|"
    r"局限|不足|缺点|未能|退化|下降|泛化.*差|开销较大|样本量.*小|未验证|存在偏差|幻觉)",
    re.IGNORECASE,
)

POSITIVE_SIGNAL_RE = re.compile(
    r"(outperform|improv(?:e|es|ed|ing)|surpass|superior|significant(?:ly)?\s+(?:gain|better|higher|reduc)|"
    r"state-of-the-art|sota|consistently\s+better|effective(?:ly)?\s+reduc|显著提升|优于|超越|有效降低)",
    re.IGNORECASE,
)

NEGATIVE_SIGNAL_RE = re.compile(
    r"(no significant|fail[s]? to outperform|worse than|underperform|degrade[s]?|does not improve|"
    r"marginal|negligible|contradict|inconsistent|trade-off|overhead outweighs|no better than|"
    r"并未优于|无显著|不如|性能下降|矛盾|不一致|权衡|代价抵消)",
    re.IGNORECASE,
)

METRIC_PATTERNS = [
    re.compile(
        r"(?:(?P<label>accuracy|acc|f1(?:-score)?|precision|recall|auc(?:-roc)?|auroc|auprc|"
        r"bleu(?:-\d)?|rouge(?:-[12l])?|meteor|bertscore|perplexity|ppl|rmse|mae|mse|mape|"
        r"r\^?2|em|exact\s+match|mrr|ndcg(?:@\d+)?|map(?:@\d+)?|hit@\d+|top-\d+|"
        r"latency|throughput|speedup|memory|vram|flops|params|parameters|cost|error\s+rate|"
        r"p-value|p|r|kappa|cohen's\s+d|ci|样本量|准确率|精确率|召回率|延迟|加速比)"
        r"\s*(?:=|of|is|was|reached|achieved|at|by|to|<|>|<=|>=|:|为|达|达到|约)?\s*"
        r"(?P<val>[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|ms|s|sec|gb|mb|kb|x|×|m|b|k|pp|points?))?))",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<val>\d+(?:\.\d+)?\s*(?:%|percentage\s+points?|pp|ms|x|×))"
        r"(?:\s+(?P<label>accuracy|f1|gain|improvement|reduction|drop|increase|decrease|"
        r"speedup|overhead|hallucination|error|precision|recall|auc|提升|下降|降低|准确率|召回率))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?P<label>n|N)\s*=\s*(?P<val>\d+(?:,\d{3})*)\b"
    ),
]


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_ws(text):
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def normalize_doi(raw):
    if not raw:
        return ""
    s = clean_ws(raw).lower()
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s)
    s = re.sub(r"^doi:\s*", "", s)
    s = s.strip(" .;,)")
    return s if "/" in s else ""


def normalize_arxiv(raw):
    if not raw:
        return ""
    s = clean_ws(raw).lower()
    m = re.search(r"(\d{4}\.\d{4,5})(?:v\d+)?", s)
    if m:
        return m.group(1)
    m2 = re.search(r"([a-z\-]+/\d{7})(?:v\d+)?", s)
    return m2.group(1) if m2 else ""


def normalize_title(title):
    if not title:
        return ""
    s = clean_ws(title).lower()
    s = re.sub(r"[{}]", "", s)
    s = re.sub(r"[^\w\u4e00-\u9fff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def title_tokens(norm_title):
    if not norm_title:
        return set()
    toks = set(norm_title.split())
    # Also add CJK bigrams for Chinese titles without spaces
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", norm_title))
    if len(cjk) >= 2:
        for i in range(len(cjk) - 1):
            toks.add(cjk[i:i + 2])
    return toks


def jaccard(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def parse_year(raw):
    if raw is None:
        return None
    m = re.search(r"\b(19\d{2}|20\d{2})\b", str(raw))
    return int(m.group(1)) if m else None


def normalize_authors(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        out = []
        for item in raw:
            if isinstance(item, dict):
                name = item.get("name") or " ".join(
                    x for x in [item.get("given") or item.get("first"), item.get("family") or item.get("last")] if x
                )
                if clean_ws(name):
                    out.append(clean_ws(name))
            elif clean_ws(item):
                out.append(clean_ws(item))
        return out
    s = clean_ws(raw)
    if not s:
        return []
    # Split on BibTeX ' and ', semicolons, Chinese pause mark, or newlines
    if " and " in s or " AND " in s:
        parts = re.split(r"\s+and\s+", s, flags=re.IGNORECASE)
    elif ";" in s:
        parts = s.split(";")
    elif "、" in s:
        parts = s.split("、")
    elif "，" in s:
        parts = s.split("，")
    else:
        # Handle "Last, First, Last2, First2" carefully vs "Alice Smith, Bob Jones"
        comma_parts = [p.strip() for p in s.split(",") if p.strip()]
        if len(comma_parts) == 2 and " " not in comma_parts[0] and len(comma_parts[1].split()) <= 2:
            # Likely single author "Smith, John"
            parts = [s]
        else:
            parts = comma_parts
    cleaned = []
    for p in parts:
        p = re.sub(r"[{}]", "", p).strip()
        if p and p.lower() not in {"et al", "et al.", "others"}:
            cleaned.append(p)
    return cleaned


def extract_first_author_surname(authors):
    if not authors:
        return ""
    first = clean_ws(authors[0])
    if not first:
        return ""
    # Pure CJK name: keep full name (2-4 chars) as citation stem
    if re.fullmatch(r"[\u4e00-\u9fff·]{2,6}", first):
        return first
    if "," in first:
        return clean_ws(first.split(",", 1)[0])
    parts = first.split()
    return parts[-1] if parts else first


def detect_language(text):
    if not text:
        return "unknown"
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin_count = len(re.findall(r"[A-Za-z]", text))
    if cjk_count >= 20 and latin_count >= 40:
        return "bilingual"
    if cjk_count >= 15 and cjk_count > latin_count * 0.25:
        return "zh"
    if latin_count >= 20:
        return "en"
    return "unknown"


def strip_latex(s):
    if not s:
        return ""
    s = re.sub(r"\\(?:emph|textbf|textit|textrm|texttt|cite[pt]?|ref)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\['\"`^~=.]{?([A-Za-z])}?", r"\1", s)
    s = s.replace("{", "").replace("}", "")
    return clean_ws(s)


def extract_output_contract_fields(raw_contract):
    """Extract required output field names from diverse output_contract structures."""
    fields = []
    if not raw_contract:
        return fields
    if isinstance(raw_contract, list):
        for item in raw_contract:
            if isinstance(item, str) and item.strip():
                fields.append(item.strip())
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]).strip())
    elif isinstance(raw_contract, dict):
        if isinstance(raw_contract.get("required"), list):
            for x in raw_contract["required"]:
                if isinstance(x, str):
                    fields.append(x)
        if isinstance(raw_contract.get("required_fields"), list):
            for x in raw_contract["required_fields"]:
                if isinstance(x, str):
                    fields.append(x)
        if isinstance(raw_contract.get("fields"), dict):
            fields.extend(str(k) for k in raw_contract["fields"].keys())
        elif isinstance(raw_contract.get("fields"), list):
            for x in raw_contract["fields"]:
                if isinstance(x, str):
                    fields.append(x)
                elif isinstance(x, dict) and x.get("name"):
                    fields.append(str(x["name"]))
        if isinstance(raw_contract.get("properties"), dict):
            fields.extend(str(k) for k in raw_contract["properties"].keys())
        if not fields:
            # Flat mapping like {"literature_review": "markdown string", "synthesis_matrix": "..."}
            meta_keys = {
                "type", "description", "format", "version", "notes",
                "output_file", "result_file", "schema_version",
            }
            for k in raw_contract.keys():
                if k not in meta_keys:
                    fields.append(str(k))
    # Deduplicate preserving order
    seen = set()
    uniq = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            uniq.append(f)
    return uniq


def load_case_brief(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings = []
    case_data = {}
    if os.path.isfile(case_path):
        try:
            with open(case_path, "r", encoding="utf-8", errors="replace") as f:
                case_data = json.load(f)
        except Exception as e:
            warnings.append(f"Failed to parse case.json: {e}")
    else:
        warnings.append("No case.json found under input directory.")

    task_md = ""
    if os.path.isfile(task_path):
        try:
            with open(task_path, "r", encoding="utf-8", errors="replace") as f:
                task_md = f.read()
        except Exception as e:
            warnings.append(f"Failed to read task.md: {e}")
    else:
        warnings.append("No task.md found under input directory.")

    case_id = case_data.get("case_id") or case_data.get("id") or ""
    output_contract_raw = case_data.get("output_contract") or case_data.get("output_schema") or {}
    required_fields = extract_output_contract_fields(output_contract_raw)

    research_question = (
        case_data.get("research_question")
        or case_data.get("topic")
        or case_data.get("query")
        or case_data.get("question")
        or case_data.get("title")
        or ""
    )
    if not research_question and task_md:
        for line in task_md.splitlines():
            s = line.strip().lstrip("#").strip()
            if s:
                research_question = s
                break

    constraints = {}
    for key in [
        "language", "citation_style", "scope", "time_window", "year_range",
        "inclusion_criteria", "exclusion_criteria", "deliverables",
        "constraints", "requirements", "target_audience", "max_words",
    ]:
        if key in case_data and case_data[key] not in (None, "", [], {}):
            constraints[key] = case_data[key]

    combined_prompt = f"{research_question}\n{json.dumps(constraints, ensure_ascii=False)}\n{task_md[:2000]}"
    detected_lang = constraints.get("language") or detect_language(combined_prompt)

    brief = {
        "generated_at": utc_now_iso(),
        "input_dir": os.path.abspath(input_dir),
        "case_id": case_id,
        "has_case_json": os.path.isfile(case_path),
        "has_task_md": os.path.isfile(task_path),
        "research_question": clean_ws(research_question),
        "detected_language": detected_lang,
        "constraints": constraints,
        "output_contract_raw": output_contract_raw,
        "required_output_fields": required_fields,
        "task_md_excerpt": task_md[:3000],
        "warnings": warnings,
    }
    return brief, case_data


# -------------------- Format Parsers --------------------

def make_raw_record(
    source_file,
    locator,
    title="",
    authors=None,
    year=None,
    venue="",
    doi="",
    arxiv_id="",
    cite_key="",
    abstract="",
    full_text="",
    keywords=None,
    url="",
    sections=None,
    extraction_backend="stdlib",
    extra_notes=None,
):
    return {
        "source_file": source_file,
        "locator": locator,
        "title": clean_ws(title),
        "authors": normalize_authors(authors),
        "year": parse_year(year),
        "venue": clean_ws(venue),
        "doi": normalize_doi(doi),
        "arxiv_id": normalize_arxiv(arxiv_id) or normalize_arxiv(url) or normalize_arxiv(doi),
        "cite_key": clean_ws(cite_key),
        "abstract": clean_ws(abstract),
        "full_text": full_text.strip() if isinstance(full_text, str) else "",
        "keywords": [clean_ws(k) for k in (keywords or []) if clean_ws(k)],
        "url": clean_ws(url),
        "sections": sections or [],
        "extraction_backend": extraction_backend,
        "notes": extra_notes or [],
    }


def parse_bib_file(path, rel_path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()

    records = []
    # Locate each @type{key, ...} entry with balanced braces
    idx = 0
    n = len(text)
    while idx < n:
        m = re.search(r"@([A-Za-z]+)\s*([{(])", text[idx:])
        if not m:
            break
        entry_type = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        start_pos = idx + m.start()
        body_start = idx + m.end()
        depth = 1
        pos = body_start
        while pos < n and depth > 0:
            ch = text[pos]
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
            pos += 1
        entry_body = text[body_start:pos - 1]
        start_line = text.count("\n", 0, start_pos) + 1
        end_line = text.count("\n", 0, pos) + 1
        idx = pos

        if entry_type in {"comment", "preamble", "string"}:
            continue

        comma_idx = entry_body.find(",")
        if comma_idx == -1:
            continue
        cite_key = entry_body[:comma_idx].strip()
        rest = entry_body[comma_idx + 1:]

        fields = {}
        p = 0
        rn = len(rest)
        while p < rn:
            fm = re.search(r"([A-Za-z0-9_\-]+)\s*=\s*", rest[p:])
            if not fm:
                break
            fname = fm.group(1).lower()
            vp = p + fm.end()
            while vp < rn and rest[vp].isspace():
                vp += 1
            if vp >= rn:
                break
            if rest[vp] == "{":
                d = 1
                vstart = vp + 1
                vp += 1
                while vp < rn and d > 0:
                    if rest[vp] == "{":
                        d += 1
                    elif rest[vp] == "}":
                        d -= 1
                    vp += 1
                val = rest[vstart:vp - 1]
            elif rest[vp] == '"':
                vstart = vp + 1
                vp += 1
                while vp < rn and not (rest[vp] == '"' and rest[vp - 1] != "\\"):
                    vp += 1
                val = rest[vstart:vp]
                vp += 1
            else:
                vstart = vp
                while vp < rn and rest[vp] not in ",\n\r":
                    vp += 1
                val = rest[vstart:vp]
            fields[fname] = strip_latex(val)
            p = vp

        kw = re.split(r"[,;]", fields.get("keywords", "")) if fields.get("keywords") else []
        venue = fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or fields.get("howpublished") or ""
        locator = f"{rel_path}:L{start_line}-L{end_line}"
        sections = []
        if fields.get("abstract"):
            sections.append({"section": "abstract", "locator": locator, "text": fields["abstract"]})
        records.append(make_raw_record(
            source_file=rel_path,
            locator=locator,
            title=fields.get("title", ""),
            authors=fields.get("author", ""),
            year=fields.get("year") or fields.get("date"),
            venue=venue,
            doi=fields.get("doi", ""),
            arxiv_id=fields.get("eprint", "") or fields.get("arxiv", ""),
            cite_key=cite_key,
            abstract=fields.get("abstract", ""),
            keywords=kw,
            url=fields.get("url", ""),
            sections=sections,
            extraction_backend="stdlib_bib",
        ))
    return records


def parse_ris_file(path, rel_path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    records = []
    cur = defaultdict(list)
    start_line = 1
    in_rec = False
    for i, raw_line in enumerate(lines, 1):
        line = raw_line.rstrip("\r\n")
        m = re.match(r"^([A-Z0-9]{2})\s{1,2}-\s?(.*)$", line)
        if not m:
            if in_rec and cur.get("_last_tag") in {"AB", "N2", "TI", "T1"} and line.strip():
                cur[cur["_last_tag"][-1]][-1] += " " + line.strip()
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = defaultdict(list)
            start_line = i
            in_rec = True
            cur[tag].append(val)
            cur["_last_tag"] = [tag]
        elif tag == "ER":
            if in_rec:
                locator = f"{rel_path}:L{start_line}-L{i}"
                title = " ".join(cur.get("TI") or cur.get("T1") or [])
                abstract = " ".join(cur.get("AB") or cur.get("N2") or [])
                venue = " ".join(cur.get("JO") or cur.get("JF") or cur.get("T2") or [])
                year = " ".join(cur.get("PY") or cur.get("Y1") or cur.get("DA") or [])
                doi = " ".join(cur.get("DO") or [])
                authors = cur.get("AU") or cur.get("A1") or []
                kw = cur.get("KW") or []
                url = " ".join(cur.get("UR") or [])
                cite_key = " ".join(cur.get("ID") or [])
                sections = [{"section": "abstract", "locator": locator, "text": abstract}] if abstract else []
                records.append(make_raw_record(
                    source_file=rel_path,
                    locator=locator,
                    title=title,
                    authors=authors,
                    year=year,
                    venue=venue,
                    doi=doi,
                    cite_key=cite_key,
                    abstract=abstract,
                    keywords=kw,
                    url=url,
                    sections=sections,
                    extraction_backend="stdlib_ris",
                ))
            in_rec = False
            cur = defaultdict(list)
        else:
            if not in_rec:
                start_line = i
                in_rec = True
            cur[tag].append(val)
            cur["_last_tag"] = [tag]
    return records


def record_from_dict(obj, rel_path, locator, backend="stdlib_json"):
    if not isinstance(obj, dict):
        return None
    # Case-insensitive key lookup helper
    lower_map = {str(k).lower().strip(): v for k, v in obj.items()}

    def get_any(*keys):
        for k in keys:
            if k in lower_map and lower_map[k] not in (None, ""):
                return lower_map[k]
        return ""

    title = get_any("title", "paper_title", "article_title", "name", "标题", "题目", "论文标题")
    abstract = get_any("abstract", "summary", "ab", "摘要")
    full_text = get_any("full_text", "fulltext", "body", "content", "text", "全文", "正文")
    if isinstance(full_text, list):
        full_text = "\n\n".join(str(x) for x in full_text if x)
    elif isinstance(full_text, dict):
        full_text = "\n\n".join(f"{k}: {v}" for k, v in full_text.items() if v)

    sections = []
    raw_sections = lower_map.get("sections") or lower_map.get("pages")
    if isinstance(raw_sections, list):
        sec_texts = []
        for idx_s, sec in enumerate(raw_sections, 1):
            if isinstance(sec, dict):
                stitle = clean_ws(sec.get("heading") or sec.get("title") or sec.get("section") or f"section_{idx_s}")
                stext = clean_ws(sec.get("text") or sec.get("content") or sec.get("body") or "")
                sloc = sec.get("locator") or (f"{locator}:p.{sec['page']}" if sec.get("page") else f"{locator}:sec_{idx_s}")
                if stext:
                    sections.append({"section": stitle, "locator": sloc, "text": stext})
                    sec_texts.append(f"## {stitle}\n{stext}")
            elif isinstance(sec, str) and sec.strip():
                sections.append({"section": f"section_{idx_s}", "locator": f"{locator}:sec_{idx_s}", "text": sec.strip()})
                sec_texts.append(sec.strip())
        if not full_text and sec_texts:
            full_text = "\n\n".join(sec_texts)

    if not title and not abstract and not full_text:
        return None

    authors = get_any("authors", "author", "creators", "作者")
    year = get_any("year", "pub_year", "publication_year", "date", "published", "年份", "发表年份")
    venue = get_any("venue", "journal", "booktitle", "conference", "source", "publisher", "期刊", "会议", "来源")
    doi = get_any("doi", "digital_object_identifier")
    arxiv_id = get_any("arxiv", "arxiv_id", "eprint")
    cite_key = get_any("cite_key", "bibtex_key", "key", "record_id", "paper_id", "id")
    url = get_any("url", "link", "pdf_url")
    raw_kw = get_any("keywords", "tags", "topics", "关键词")
    if isinstance(raw_kw, str):
        keywords = [x.strip() for x in re.split(r"[,;，；]", raw_kw) if x.strip()]
    elif isinstance(raw_kw, list):
        keywords = [clean_ws(x) for x in raw_kw if clean_ws(x)]
    else:
        keywords = []

    if abstract and not any(s["section"].lower() == "abstract" for s in sections):
        sections.insert(0, {"section": "abstract", "locator": f"{locator}:abstract", "text": clean_ws(abstract)})
    if full_text and not any(s["section"].lower() != "abstract" for s in sections):
        sections.append({"section": "body", "locator": f"{locator}:body", "text": str(full_text)})

    return make_raw_record(
        source_file=rel_path,
        locator=locator,
        title=title,
        authors=authors,
        year=year,
        venue=venue,
        doi=doi,
        arxiv_id=arxiv_id,
        cite_key=cite_key,
        abstract=abstract,
        full_text=full_text,
        keywords=keywords,
        url=url,
        sections=sections,
        extraction_backend=backend,
    )


def extract_records_from_json_data(data, rel_path, backend="stdlib_json", allow_single_dict=True, require_bib_fields=False):
    records = []
    if isinstance(data, list):
        for i, item in enumerate(data, 1):
            rec = record_from_dict(item, rel_path, f"{rel_path}:item_{i}", backend=backend)
            if rec and (not require_bib_fields or rec["authors"] or rec["year"] or rec["doi"] or rec["abstract"] or rec["full_text"]):
                records.append(rec)
    elif isinstance(data, dict):
        list_keys = [
            "papers", "records", "articles", "documents", "literature",
            "references", "corpus", "entries", "items", "studies", "sources",
        ]
        found_list = False
        for k in list_keys:
            if isinstance(data.get(k), list) and data[k]:
                # Check if entries look like literature dicts
                for i, item in enumerate(data[k], 1):
                    rec = record_from_dict(item, rel_path, f"{rel_path}:{k}[{i}]", backend=backend)
                    if rec and (not require_bib_fields or rec["authors"] or rec["year"] or rec["doi"] or rec["abstract"] or rec["full_text"]):
                        records.append(rec)
                        found_list = True
        if not found_list and allow_single_dict:
            rec = record_from_dict(data, rel_path, rel_path, backend=backend)
            if rec:
                records.append(rec)
    return records


def parse_json_file(path, rel_path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
    except Exception:
        return []
    return extract_records_from_json_data(data, rel_path, backend="stdlib_json")


def parse_jsonl_file(path, rel_path):
    records = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f, 1):
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except Exception:
                continue
            rec = record_from_dict(obj, rel_path, f"{rel_path}:L{i}", backend="stdlib_jsonl")
            if rec:
                records.append(rec)
    return records


def parse_csv_file(path, rel_path, delimiter=","):
    records = []
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for i, row in enumerate(reader, 2):
            rec = record_from_dict(row, rel_path, f"{rel_path}:row_{i}", backend="stdlib_csv")
            if rec:
                records.append(rec)
    return records


def parse_xml_file(path, rel_path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception:
        return []

    def local_tag(el):
        return el.tag.split("}")[-1].lower()

    def el_text(el):
        return clean_ws("".join(el.itertext()))

    articles = [el for el in root.iter() if local_tag(el) in {"article", "pubmedarticle", "record", "document"}]
    if not articles:
        articles = [root]

    records = []
    for idx_a, art in enumerate(articles, 1):
        title = ""
        authors = []
        year = None
        venue = ""
        doi = ""
        abstract_parts = []
        body_sections = []

        for el in art.iter():
            t = local_tag(el)
            if t in {"article-title", "articletitle", "title"} and not title:
                title = el_text(el)
            elif t in {"journal-title", "title"} and not venue and t != "title":
                venue = el_text(el)
            elif t == "journal":
                for sub in el:
                    if local_tag(sub) in {"title", "isoabbreviation"} and not venue:
                        venue = el_text(sub)
            elif t in {"contrib", "author"}:
                name_str = ""
                sn, gn = "", ""
                for sub in el.iter():
                    st = local_tag(sub)
                    if st in {"surname", "lastname"}:
                        sn = el_text(sub)
                    elif st in {"given-names", "forename", "initials"}:
                        gn = el_text(sub)
                if sn or gn:
                    name_str = f"{gn} {sn}".strip()
                else:
                    name_str = el_text(el)
                if name_str and len(name_str) < 80:
                    authors.append(name_str)
            elif t in {"year", "pubdate"} and not year:
                year = parse_year(el_text(el))
            elif t == "article-id" and (el.attrib.get("pub-id-type") == "doi" or el.attrib.get("IdType") == "doi"):
                doi = el_text(el)
            elif t == "articleid" and el.attrib.get("IdType") == "doi":
                doi = el_text(el)
            elif t == "abstract":
                txt = el_text(el)
                if txt:
                    abstract_parts.append(txt)
            elif t == "sec":
                sec_title = ""
                sec_paras = []
                for child in el:
                    ct = local_tag(child)
                    if ct == "title":
                        sec_title = el_text(child)
                    elif ct == "p":
                        sec_paras.append(el_text(child))
                if sec_paras:
                    body_sections.append({
                        "section": sec_title or f"sec_{len(body_sections) + 1}",
                        "locator": f"{rel_path}:art_{idx_a}:sec_{len(body_sections) + 1}",
                        "text": " ".join(sec_paras),
                    })

        abstract = " ".join(abstract_parts)
        full_text = "\n\n".join(f"{s['section']}: {s['text']}" for s in body_sections)
        if not title and not abstract and not full_text:
            continue
        sections = []
        if abstract:
            sections.append({"section": "abstract", "locator": f"{rel_path}:art_{idx_a}:abstract", "text": abstract})
        sections.extend(body_sections)
        records.append(make_raw_record(
            source_file=rel_path,
            locator=f"{rel_path}:art_{idx_a}",
            title=title,
            authors=authors,
            year=year,
            venue=venue,
            doi=doi,
            abstract=abstract,
            full_text=full_text,
            sections=sections,
            extraction_backend="stdlib_xml",
        ))
    return records


def extract_metadata_from_free_text(text, filename_stem):
    """Heuristic metadata extraction from paper text (PDF, DOCX, MD, TXT, TEX)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = ""
    authors = []
    year = None
    venue = ""
    doi = ""
    arxiv_id = ""
    abstract = ""
    keywords = []
    cite_key = ""

    # Explicit metadata labels in first 40 lines
    head = "\n".join(lines[:45])
    m_doi = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b", head)
    if m_doi:
        doi = m_doi.group(1).rstrip(".,;)")
    m_arx = re.search(r"arXiv[:\s]+(\d{4}\.\d{4,5}(?:v\d+)?)", head, re.IGNORECASE)
    if m_arx:
        arxiv_id = m_arx.group(1)

    for ln in lines[:35]:
        low = ln.lower()
        if re.match(r"^(?:title|标题|题目)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            title = re.sub(r"^(?:title|标题|题目)\s*[:：]\s*", "", ln, flags=re.IGNORECASE).strip()
        elif re.match(r"^\\title\{(.+)\}", ln):
            title = strip_latex(re.match(r"^\\title\{(.+)\}", ln).group(1))
        elif re.match(r"^(?:authors?|作者)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            authors = normalize_authors(re.sub(r"^(?:authors?|作者)\s*[:：]\s*", "", ln, flags=re.IGNORECASE))
        elif re.match(r"^\\author\{(.+)\}", ln):
            authors = normalize_authors(strip_latex(re.match(r"^\\author\{(.+)\}", ln).group(1)))
        elif re.match(r"^(?:year|date|年份|发表年份)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            year = parse_year(ln)
        elif re.match(r"^(?:venue|journal|conference|published in|期刊|会议)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            venue = re.sub(r"^(?:venue|journal|conference|published in|期刊|会议)\s*[:：]\s*", "", ln, flags=re.IGNORECASE).strip()
        elif re.match(r"^(?:cite_key|key|id)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            cite_key = re.sub(r"^(?:cite_key|key|id)\s*[:：]\s*", "", ln, flags=re.IGNORECASE).strip()
        elif re.match(r"^(?:keywords?|关键词)\s*[:：]\s*(.+)", ln, re.IGNORECASE):
            kw_s = re.sub(r"^(?:keywords?|关键词)\s*[:：]\s*", "", ln, flags=re.IGNORECASE)
            keywords = [k.strip() for k in re.split(r"[,;，；]", kw_s) if k.strip()]
        elif not title and ln.startswith("# ") and len(ln) > 3:
            title = ln.lstrip("# ").strip()
        elif not year and ("20" in low or "19" in low):
            y = parse_year(ln)
            if y and 1950 <= y <= 2030:
                year = y

    if not title and lines:
        # First non-label reasonably sized line
        for ln in lines[:8]:
            if len(ln) >= 8 and not re.match(r"^(?:abstract|introduction|doi|arxiv|http|page\s+\d+)", ln, re.IGNORECASE):
                title = ln.lstrip("# ").strip()
                break
    if not title:
        title = filename_stem.replace("_", " ").replace("-", " ")

    # Abstract block detection: stop at any next Markdown/LaTeX/numbered heading
    m_abs = re.search(
        r"(?:^|\n)(?:#+\s*)?(?:abstract|摘要)\s*[:：]?\s*\n?(.*?)"
        r"(?=\n#{1,3}\s+|\n\d+\.?\s+[A-Z\u4e00-\u9fff]|\n\\(?:sub)?section\*?\{|\n\s*\n\s*(?:\d+\.|I\.|Introduction|引言)|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if m_abs:
        cand = clean_ws(m_abs.group(1))
        if 40 <= len(cand) <= 4500:
            abstract = cand

    return {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "abstract": abstract,
        "keywords": keywords,
        "cite_key": cite_key,
    }


def _stdlib_pdf_extract_pages(path):
    """Minimal pure-stdlib PDF text extractor for uncompressed or FlateDecode streams."""
    with open(path, "rb") as f:
        raw = f.read()

    # Decode literal PDF strings (...) inside Tj and TJ operators
    def unescape_pdf_str(b):
        out = bytearray()
        i = 0
        ln = len(b)
        while i < ln:
            if b[i] == 92 and i + 1 < ln:  # backslash
                nxt = b[i + 1]
                esc = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
                       ord("("): 40, ord(")"): 41, ord("\\"): 92}
                if nxt in esc:
                    out.append(esc[nxt])
                    i += 2
                    continue
            out.append(b[i])
            i += 1
        try:
            return out.decode("utf-8")
        except UnicodeDecodeError:
            return out.decode("latin-1", errors="replace")

    def extract_text_from_stream(stream_bytes):
        chunks = []
        # Match (text) Tj or [(text) -20 (text2)] TJ
        for m in re.finditer(rb"(\[(?:[^\[\]]|\([^\)]*\))*\]\s*TJ|\((?:\\.|[^\\)])*\)\s*Tj)", stream_bytes):
            token = m.group(1)
            parts = []
            for sm in re.finditer(rb"\(((?:\\.|[^\\)])*)\)", token):
                parts.append(unescape_pdf_str(sm.group(1)))
            if parts:
                chunks.append("".join(parts))
        return "\n".join(c for c in chunks if c.strip())

    pages = []
    for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.DOTALL):
        sdata = sm.group(1)
        decoded = None
        # Try FlateDecode decompression first
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoded = zlib.decompress(sdata, wbits)
                break
            except Exception:
                pass
        if decoded is None:
            decoded = sdata
        txt = extract_text_from_stream(decoded)
        if txt.strip():
            pages.append(txt.strip())
    return pages


def parse_pdf_file(path, rel_path, backend_log):
    pages = []
    backend = "unreadable"
    notes = []

    # 1. PyMuPDF (pymupdf / fitz)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(path)
        pages = [page.get_text("text") or "" for page in doc]
        doc.close()
        backend = "pymupdf"
    except Exception:
        pass

    # 2. pdfplumber
    if not any(p.strip() for p in pages):
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                pages = [(p.extract_text() or "") for p in pdf.pages]
            backend = "pdfplumber"
        except Exception:
            pass

    # 3. pypdf / PyPDF2
    if not any(p.strip() for p in pages):
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(path)
                pages = [(p.extract_text() or "") for p in reader.pages]
                backend = mod_name
                break
            except Exception:
                pass

    # 4. pdftotext CLI
    if not any(p.strip() for p in pages) and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", path, "-"],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                pages = [p for p in proc.stdout.split("\x0c") if p.strip()]
                backend = "pdftotext"
        except Exception:
            pass

    # 5. Pure stdlib PDF stream fallback
    if not any(p.strip() for p in pages):
        try:
            pages = _stdlib_pdf_extract_pages(path)
            if any(p.strip() for p in pages):
                backend = "stdlib_pdf_fallback"
                notes.append("Extracted via pure-stdlib PDF stream parser (no fitz/pdfplumber/pypdf/pdftotext installed).")
        except Exception as e:
            notes.append(f"Stdlib PDF extraction failed: {e}")

    backend_log[backend] += 1
    non_empty_pages = [(i + 1, p.strip()) for i, p in enumerate(pages) if p.strip()]
    full_text = "\n\n".join(txt for _, txt in non_empty_pages)

    # Garble / CID / scanned check
    garble_hits = len(re.findall(r"(?:\(cid:\d+\)|[\ufffd\ue000-\uf8ff])", full_text))
    if not non_empty_pages or len(full_text) < 30:
        notes.append("[UNREADABLE_SOURCE] PDF yielded no extractable text; may be scanned/image-only and require OCR.")
    elif garble_hits > 10 and garble_hits / max(len(full_text), 1) > 0.05:
        notes.append(f"[GARBLED_TEXT_WARNING] Detected {garble_hits} CID/PUA/replacement glyphs in PDF text.")

    meta = extract_metadata_from_free_text(full_text, os.path.splitext(os.path.basename(path))[0])
    sections = [
        {"section": f"page_{pno}", "locator": f"{rel_path}:p.{pno}", "text": ptxt}
        for pno, ptxt in non_empty_pages
    ]

    return [make_raw_record(
        source_file=rel_path,
        locator=f"{rel_path}:p.1-p.{len(pages) if pages else 1}",
        title=meta["title"],
        authors=meta["authors"],
        year=meta["year"],
        venue=meta["venue"],
        doi=meta["doi"],
        arxiv_id=meta["arxiv_id"],
        cite_key=meta["cite_key"],
        abstract=meta["abstract"],
        full_text=full_text,
        keywords=meta["keywords"],
        sections=sections,
        extraction_backend=backend,
        extra_notes=notes,
    )]


def parse_docx_file(path, rel_path, backend_log):
    paragraphs = []
    backend = "stdlib_docx_zip"
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        for p in root.findall(".//w:p", ns):
            texts = [t.text for t in p.findall(".//w:t", ns) if t.text]
            joined = "".join(texts).strip()
            if joined:
                paragraphs.append(joined)
    except Exception:
        try:
            import docx  # type: ignore
            doc = docx.Document(path)
            paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            backend = "python_docx"
        except Exception:
            backend = "unreadable"

    backend_log[backend] += 1
    full_text = "\n\n".join(paragraphs)
    meta = extract_metadata_from_free_text(full_text, os.path.splitext(os.path.basename(path))[0])
    sections = [
        {"section": f"para_{i}", "locator": f"{rel_path}:para_{i}", "text": p}
        for i, p in enumerate(paragraphs, 1)
    ]
    return [make_raw_record(
        source_file=rel_path,
        locator=f"{rel_path}:para_1-{len(paragraphs)}",
        title=meta["title"],
        authors=meta["authors"],
        year=meta["year"],
        venue=meta["venue"],
        doi=meta["doi"],
        arxiv_id=meta["arxiv_id"],
        cite_key=meta["cite_key"],
        abstract=meta["abstract"],
        full_text=full_text,
        keywords=meta["keywords"],
        sections=sections,
        extraction_backend=backend,
    )]


def parse_text_md_tex_file(path, rel_path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()

    lines = text.splitlines()
    ext = os.path.splitext(path)[1].lower()

    # Check if file is a multi-paper digest (e.g., multiple "## Paper" or "---" blocks with Title:)
    title_headers = [i for i, ln in enumerate(lines) if re.match(r"^(?:#{1,3}\s*)?(?:Title|标题)\s*[:：]", ln.strip(), re.IGNORECASE)]
    if len(title_headers) >= 2:
        records = []
        for idx_h, start_idx in enumerate(title_headers):
            end_idx = title_headers[idx_h + 1] if idx_h + 1 < len(title_headers) else len(lines)
            chunk = "\n".join(lines[start_idx:end_idx]).strip()
            meta = extract_metadata_from_free_text(chunk, f"{os.path.basename(path)}_{idx_h + 1}")
            loc = f"{rel_path}:L{start_idx + 1}-L{end_idx}"
            # Decide whether chunk has full text beyond abstract/header
            body_after_meta = re.sub(
                r"^(?:#{1,3}\s*)?(?:Title|Authors?|Year|Venue|Journal|DOI|Keywords?|Cite_key|Abstract|标题|作者|年份|期刊|关键词|摘要)\s*[:：].*$",
                "", chunk, flags=re.IGNORECASE | re.MULTILINE,
            ).strip()
            full_text_val = chunk if len(body_after_meta) >= 600 else ""
            secs = [{"section": "entry", "locator": loc, "text": chunk}]
            records.append(make_raw_record(
                source_file=rel_path,
                locator=loc,
                title=meta["title"],
                authors=meta["authors"],
                year=meta["year"],
                venue=meta["venue"],
                doi=meta["doi"],
                arxiv_id=meta["arxiv_id"],
                cite_key=meta["cite_key"],
                abstract=meta["abstract"],
                full_text=full_text_val,
                keywords=meta["keywords"],
                sections=secs,
                extraction_backend=f"stdlib_{ext.lstrip('.')}_multi",
            ))
        return records

    # Single-paper Markdown/Text/LaTeX file
    meta = extract_metadata_from_free_text(text, os.path.splitext(os.path.basename(path))[0])
    sections = []
    cur_sec = "header"
    cur_start = 1
    cur_buf = []
    for i, ln in enumerate(lines, 1):
        m_md = re.match(r"^(#{1,3})\s+(.+)", ln.strip())
        m_tex = re.match(r"^\\(?:sub)?section\*?\{(.+?)\}", ln.strip())
        if m_md or m_tex:
            if cur_buf:
                sec_txt = "\n".join(cur_buf).strip()
                if sec_txt:
                    sections.append({
                        "section": cur_sec,
                        "locator": f"{rel_path}:L{cur_start}-L{i - 1}",
                        "text": sec_txt,
                    })
            cur_sec = clean_ws(m_md.group(2) if m_md else strip_latex(m_tex.group(1)))
            cur_start = i
            cur_buf = [ln]
        else:
            cur_buf.append(ln)
    if cur_buf:
        sec_txt = "\n".join(cur_buf).strip()
        if sec_txt:
            sections.append({
                "section": cur_sec,
                "locator": f"{rel_path}:L{cur_start}-L{len(lines)}",
                "text": sec_txt,
            })

    # Determine if file only contains metadata/abstract vs full text (CJK-weighted effective units)
    non_meta_sections = [
        s for s in sections
        if s["section"].lower() not in {"header", "abstract", "metadata", "摘要", "题录"}
        and clean_ws(s["text"]) != clean_ws(meta["title"])
    ]
    body_eff = sum(effective_text_units(s["text"]) for s in non_meta_sections)
    full_text_val = text if (body_eff >= 450 or len(non_meta_sections) >= 2 and body_eff >= 280 or (not meta["abstract"] and effective_text_units(text) >= 900)) else ""

    return [make_raw_record(
        source_file=rel_path,
        locator=f"{rel_path}:L1-L{len(lines)}",
        title=meta["title"],
        authors=meta["authors"],
        year=meta["year"],
        venue=meta["venue"],
        doi=meta["doi"],
        arxiv_id=meta["arxiv_id"],
        cite_key=meta["cite_key"],
        abstract=meta["abstract"],
        full_text=full_text_val,
        keywords=meta["keywords"],
        sections=sections,
        extraction_backend=f"stdlib_{ext.lstrip('.')}",
    )]


# -------------------- Classification & Evidence Extraction --------------------

def effective_text_units(text):
    """Information-density weighted text length (CJK chars carry ~3x Latin char density)."""
    if not text:
        return 0
    s = clean_ws(text)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", s))
    return len(s) + 2 * cjk


def classify_evidence_depth(rec):
    notes_joined = " ".join(rec.get("notes", []))
    if "[UNREADABLE_SOURCE]" in notes_joined and not rec.get("abstract") and len(rec.get("full_text", "")) < 40:
        return "unreadable"

    ft = clean_ws(rec.get("full_text", ""))
    ab = clean_ws(rec.get("abstract", ""))
    eff_ft = effective_text_units(ft)
    eff_ab = effective_text_units(ab)

    # Count substantial non-abstract sections
    body_secs = [
        s for s in rec.get("sections", [])
        if s.get("section", "").lower() not in {"header", "abstract", "metadata", "摘要", "题录"}
        and effective_text_units(s.get("text", "")) >= 120
    ]

    # Full text criteria: body text meaningfully exceeds abstract (or >= 2 substantial body sections/pages)
    if eff_ft >= 800 and (eff_ft > eff_ab + 300 or len(body_secs) >= 2):
        return "full_text"
    if eff_ab >= 60 or eff_ft >= 120:
        return "abstract_only"
    return "metadata_only"


def split_sentences(text):
    if not text:
        return []
    # Split on English/Chinese sentence boundaries while preserving decimals like 92.3%
    parts = re.split(r"(?<=[。！？!?])\s*|(?<=[a-zA-Z0-9\)\]])\.\s+(?=[A-Z0-9\u4e00-\u9fff])", text)
    return [clean_ws(p) for p in parts if len(clean_ws(p)) >= 12]


def extract_evidence_signals(rec, max_excerpt_chars=400):
    blocks = []
    if rec.get("sections"):
        for s in rec["sections"]:
            txt = clean_ws(s.get("text", ""))
            if txt:
                blocks.append((s.get("locator") or rec["locator"], s.get("section") or "body", txt))
    else:
        if rec.get("abstract"):
            blocks.append((f"{rec['locator']}:abstract", "abstract", rec["abstract"]))
        if rec.get("full_text"):
            blocks.append((rec["locator"], "body", rec["full_text"]))

    quant_claims = []
    seen_q = set()
    datasets = []
    seen_ds = set()
    limitations = []
    seen_lim = set()
    polarity = {"positive": [], "negative_or_mixed": []}
    all_numbers = set()

    for loc, sec, txt in blocks:
        # Collect every numeric token for grounding verification
        for nm in re.finditer(r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)(?:\s*(%|ms|s|x|×|gb|mb|pp))?(?![A-Za-z0-9_])", txt, re.IGNORECASE):
            raw_num = nm.group(1).replace(",", "")
            unit = (nm.group(2) or "").lower()
            all_numbers.add(raw_num)
            if unit:
                all_numbers.add(f"{raw_num}{unit}")

        for sent in split_sentences(txt):
            # Quantitative claims
            for pat in METRIC_PATTERNS:
                for m in pat.finditer(sent):
                    val = clean_ws(m.group("val"))
                    label = clean_ws(m.groupdict().get("label") or "")
                    # Skip bare years
                    if re.fullmatch(r"(19|20)\d{2}", val) and not label:
                        continue
                    sig = (label.lower(), val.lower(), loc)
                    if sig not in seen_q:
                        seen_q.add(sig)
                        quant_claims.append({
                            "label": label or "metric",
                            "value": val,
                            "locator": loc,
                            "section": sec,
                            "excerpt": sent[:max_excerpt_chars],
                        })

            # Limitations
            if LIMITATION_RE.search(sent):
                key_l = sent[:80].lower()
                if key_l not in seen_lim and len(limitations) < 12:
                    seen_lim.add(key_l)
                    limitations.append({
                        "locator": loc,
                        "section": sec,
                        "excerpt": sent[:max_excerpt_chars],
                    })

            # Polarity signals
            if NEGATIVE_SIGNAL_RE.search(sent) and len(polarity["negative_or_mixed"]) < 8:
                polarity["negative_or_mixed"].append({
                    "locator": loc, "section": sec, "excerpt": sent[:max_excerpt_chars],
                })
            elif POSITIVE_SIGNAL_RE.search(sent) and len(polarity["positive"]) < 8:
                polarity["positive"].append({
                    "locator": loc, "section": sec, "excerpt": sent[:max_excerpt_chars],
                })

        # Known datasets / benchmarks
        for bm in KNOWN_BENCHMARKS:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(bm)}(?![A-Za-z0-9])", txt, re.IGNORECASE):
                if bm.lower() not in seen_ds:
                    seen_ds.add(bm.lower())
                    datasets.append({"name": bm, "locator": loc})
        # Contextual dataset patterns
        for dm in re.finditer(r"(?:on|using|evaluated on|across)\s+(?:the\s+)?([A-Z][A-Za-z0-9\-_]{2,25}(?:\s+[A-Z][A-Za-z0-9\-_]{1,20})?)\s+(?:dataset|benchmark|corpus|suite)", txt):
            cand = clean_ws(dm.group(1))
            if cand.lower() not in seen_ds and cand.lower() not in {"the", "our", "this", "their", "a"}:
                seen_ds.add(cand.lower())
                datasets.append({"name": cand, "locator": loc})
        for dm_zh in re.finditer(r"在\s*([A-Za-z0-9\-_\u4e00-\u9fff]{2,20})\s*(?:数据集|基准|语料库)", txt):
            cand = clean_ws(dm_zh.group(1))
            if cand.lower() not in seen_ds:
                seen_ds.add(cand.lower())
                datasets.append({"name": cand, "locator": loc})

    locators_summary = [
        {
            "locator": loc,
            "section": sec,
            "char_count": len(txt),
            "snippet": txt[:180],
        }
        for loc, sec, txt in blocks[:40]
    ]

    return {
        "locators": locators_summary,
        "quantitative_claims": quant_claims[:40],
        "source_numeric_tokens": sorted(all_numbers)[:300],
        "datasets_and_benchmarks": datasets[:25],
        "limitation_mentions": limitations,
        "polarity_signals": polarity,
    }


def deduplicate_records(raw_records):
    """Deduplicate raw records by DOI -> arXiv -> normalized title+year -> fuzzy title Jaccard."""
    clusters = []
    dedup_log = []

    for idx, rec in enumerate(raw_records, 1):
        rec["raw_id"] = f"RAW{idx:03d}"
        rec["evidence_depth"] = classify_evidence_depth(rec)
        ntitle = normalize_title(rec["title"])
        ttoks = title_tokens(ntitle)

        matched_cluster = None
        match_reason = ""
        for cl in clusters:
            # 1. Exact DOI
            if rec["doi"] and cl["doi"] and rec["doi"] == cl["doi"]:
                matched_cluster = cl
                match_reason = f"exact_doi:{rec['doi']}"
                break
            # 2. Exact arXiv ID
            if rec["arxiv_id"] and cl["arxiv_id"] and rec["arxiv_id"] == cl["arxiv_id"]:
                matched_cluster = cl
                match_reason = f"exact_arxiv:{rec['arxiv_id']}"
                break
            # 3. Exact normalized title + compatible year
            if ntitle and cl["norm_title"] and ntitle == cl["norm_title"]:
                if not rec["year"] or not cl["year"] or abs(rec["year"] - cl["year"]) <= 1:
                    matched_cluster = cl
                    match_reason = "exact_normalized_title"
                    break
            # 4. High Jaccard title (>= 0.88) + compatible year
            if len(ttoks) >= 4 and len(cl["title_tokens"]) >= 4:
                sim = jaccard(ttoks, cl["title_tokens"])
                if sim >= 0.88 and (not rec["year"] or not cl["year"] or abs(rec["year"] - cl["year"]) <= 1):
                    matched_cluster = cl
                    match_reason = f"fuzzy_title_jaccard:{sim:.2f}"
                    break

        if matched_cluster is None:
            clusters.append({
                "doi": rec["doi"],
                "arxiv_id": rec["arxiv_id"],
                "norm_title": ntitle,
                "title_tokens": ttoks,
                "year": rec["year"],
                "members": [rec],
            })
        else:
            matched_cluster["members"].append(rec)
            if rec["doi"] and not matched_cluster["doi"]:
                matched_cluster["doi"] = rec["doi"]
            if rec["arxiv_id"] and not matched_cluster["arxiv_id"]:
                matched_cluster["arxiv_id"] = rec["arxiv_id"]
            if rec["year"] and not matched_cluster["year"]:
                matched_cluster["year"] = rec["year"]
            dedup_log.append({
                "merged_raw_id": rec["raw_id"],
                "merged_source": rec["source_file"],
                "into_raw_id": matched_cluster["members"][0]["raw_id"],
                "into_source": matched_cluster["members"][0]["source_file"],
                "reason": match_reason,
            })

    canonical_papers = []
    for p_idx, cl in enumerate(clusters, 1):
        # Sort members by richest evidence depth first
        members = sorted(
            cl["members"],
            key=lambda r: (DEPTH_RANK.get(r["evidence_depth"], 0), len(r.get("full_text", "")), len(r.get("abstract", ""))),
            reverse=True,
        )
        primary = dict(members[0])
        merged_sources = []
        merged_sections = list(primary.get("sections", []))
        merged_notes = list(primary.get("notes", []))
        merged_kw = list(primary.get("keywords", []))
        cite_keys = []
        if primary.get("cite_key"):
            cite_keys.append(primary["cite_key"])

        for other in members[1:]:
            if other["title"] and len(other["title"]) > len(primary["title"]) and primary["title"].lower() == os.path.splitext(os.path.basename(primary["source_file"]))[0].lower():
                primary["title"] = other["title"]
            if not primary["authors"] and other["authors"]:
                primary["authors"] = other["authors"]
            if not primary["year"] and other["year"]:
                primary["year"] = other["year"]
            if not primary["venue"] and other["venue"]:
                primary["venue"] = other["venue"]
            if not primary["doi"] and other["doi"]:
                primary["doi"] = other["doi"]
            if not primary["arxiv_id"] and other["arxiv_id"]:
                primary["arxiv_id"] = other["arxiv_id"]
            if not primary["url"] and other["url"]:
                primary["url"] = other["url"]
            if len(other.get("abstract", "")) > len(primary.get("abstract", "")):
                primary["abstract"] = other["abstract"]
            if other.get("cite_key") and other["cite_key"] not in cite_keys:
                cite_keys.append(other["cite_key"])
            for k in other.get("keywords", []):
                if k not in merged_kw:
                    merged_kw.append(k)
            for s in other.get("sections", []):
                if s not in merged_sections:
                    merged_sections.append(s)
            for n in other.get("notes", []):
                if n not in merged_notes:
                    merged_notes.append(n)

        for m in members:
            merged_sources.append({
                "raw_id": m["raw_id"],
                "source_file": m["source_file"],
                "locator": m["locator"],
                "evidence_depth": m["evidence_depth"],
                "extraction_backend": m["extraction_backend"],
            })

        primary["sections"] = merged_sections
        primary["keywords"] = merged_kw
        primary["notes"] = merged_notes
        final_depth = classify_evidence_depth(primary)

        paper_id = f"P{p_idx:02d}"
        surname = extract_first_author_surname(primary["authors"])
        yr = primary["year"]
        default_ck = (
            cite_keys[0]
            if cite_keys
            else re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "", f"{surname.lower()}{yr or ''}") or paper_id.lower()
        )
        if default_ck not in cite_keys:
            cite_keys.append(default_ck)

        aliases = [paper_id, str(p_idx)] + cite_keys
        if surname and yr:
            aliases.append(f"{surname} ({yr})")
            aliases.append(f"{surname} et al. ({yr})")
            aliases.append(f"{surname}, {yr}")
            aliases.append(f"{surname} et al., {yr}")
        # Deduplicate aliases
        aliases = list(dict.fromkeys(a for a in aliases if a))

        canonical_papers.append({
            "paper_id": paper_id,
            "numeric_index": p_idx,
            "cite_key": default_ck,
            "cite_keys": cite_keys,
            "citation_aliases": aliases,
            "title": primary["title"],
            "normalized_title": normalize_title(primary["title"]),
            "authors": primary["authors"],
            "first_author_surname": surname,
            "year": yr,
            "venue": primary["venue"],
            "doi": primary["doi"],
            "arxiv_id": primary["arxiv_id"],
            "url": primary["url"],
            "keywords": primary["keywords"],
            "language": detect_language(f"{primary['title']} {primary['abstract']} {primary['full_text'][:1500]}"),
            "evidence_depth": final_depth,
            "evidence_limitation_tag": DEPTH_LIMITATION_TAG[final_depth],
            "abstract": primary["abstract"],
            "full_text_char_count": len(primary["full_text"]),
            "primary_source_file": primary["source_file"],
            "primary_locator": primary["locator"],
            "merged_from": merged_sources,
            "notes": primary["notes"],
            "_sections": primary["sections"],
            "_full_text": primary["full_text"],
        })

    return canonical_papers, dedup_log


def build_corpus_profile(papers, raw_count, dedup_log, backend_log):
    depth_counts = Counter(p["evidence_depth"] for p in papers)
    years = [p["year"] for p in papers if p["year"]]
    year_hist = dict(sorted(Counter(years).items()))
    venues = dict(Counter(p["venue"] for p in papers if p["venue"]).most_common(15))
    langs = dict(Counter(p["language"] for p in papers))

    boundaries = []
    if not papers:
        boundaries.append("EMPTY_CORPUS: Zero literature records were discovered under --input-dir; no empirical synthesis claims may be made.")
    else:
        if years:
            boundaries.append(
                f"Temporal scope is strictly bounded to {min(years)}-{max(years)} ({len(years)}/{len(papers)} papers have explicit publication years); claims outside this window are out of corpus scope."
            )
        else:
            boundaries.append("No publication years could be extracted; temporal trend claims must be marked [NOT_REPORTED].")
        if depth_counts["abstract_only"] > 0:
            ab_ids = [p["paper_id"] for p in papers if p["evidence_depth"] == "abstract_only"]
            boundaries.append(
                f"{depth_counts['abstract_only']}/{len(papers)} papers are abstract_only ({', '.join(ab_ids)}): methodological internals, ablations, and unreported metrics MUST carry [ABSTRACT_ONLY_LIMITATION]."
            )
        if depth_counts["metadata_only"] > 0:
            md_ids = [p["paper_id"] for p in papers if p["evidence_depth"] == "metadata_only"]
            boundaries.append(
                f"{depth_counts['metadata_only']}/{len(papers)} papers are metadata_only ({', '.join(md_ids)}): no empirical findings or experimental methods may be inferred beyond title/metadata without [METADATA_ONLY_LIMITATION]."
            )
        if depth_counts["unreadable"] > 0:
            ur_ids = [p["paper_id"] for p in papers if p["evidence_depth"] == "unreadable"]
            boundaries.append(
                f"{depth_counts['unreadable']}/{len(papers)} sources are unreadable ({', '.join(ur_ids)}): must be excluded or flagged [UNREADABLE_SOURCE]."
            )
        if dedup_log:
            boundaries.append(
                f"Corpus deduplication merged {len(dedup_log)} duplicate record(s) from {raw_count} raw records into {len(papers)} canonical sources."
            )
        boundaries.append(
            "All conclusions are bounded to the provided corpus; global literature completeness or novelty is NOT claimed."
        )

    # Detect potential conflict candidates (papers sharing datasets or keywords with opposing polarity)
    conflict_candidates = []
    for i in range(len(papers)):
        for j in range(i + 1, len(papers)):
            pi, pj = papers[i], papers[j]
            pi_pos = bool(pi["evidence"]["polarity_signals"]["positive"])
            pi_neg = bool(pi["evidence"]["polarity_signals"]["negative_or_mixed"])
            pj_pos = bool(pj["evidence"]["polarity_signals"]["positive"])
            pj_neg = bool(pj["evidence"]["polarity_signals"]["negative_or_mixed"])
            if (pi_pos and pj_neg) or (pi_neg and pj_pos):
                ds_i = {d["name"].lower() for d in pi["evidence"]["datasets_and_benchmarks"]}
                ds_j = {d["name"].lower() for d in pj["evidence"]["datasets_and_benchmarks"]}
                kw_i = {k.lower() for k in pi["keywords"]} | title_tokens(pi["normalized_title"])
                kw_j = {k.lower() for k in pj["keywords"]} | title_tokens(pj["normalized_title"])
                shared_ds = sorted(ds_i & ds_j)
                shared_kw = sorted(k for k in (kw_i & kw_j) if len(k) >= 4)[:5]
                if shared_ds or shared_kw:
                    conflict_candidates.append({
                        "pair": [pi["paper_id"], pj["paper_id"]],
                        "shared_datasets": shared_ds,
                        "shared_terms": shared_kw,
                        "signal": "opposing_polarity_on_shared_topic_or_benchmark",
                    })

    return {
        "raw_record_count": raw_count,
        "unique_paper_count": len(papers),
        "duplicate_merge_count": len(dedup_log),
        "evidence_depth_counts": {
            "full_text": depth_counts["full_text"],
            "abstract_only": depth_counts["abstract_only"],
            "metadata_only": depth_counts["metadata_only"],
            "unreadable": depth_counts["unreadable"],
        },
        "temporal_span": {
            "min_year": min(years) if years else None,
            "max_year": max(years) if years else None,
            "missing_year_count": len(papers) - len(years),
            "year_histogram": year_hist,
        },
        "venue_distribution": venues,
        "language_distribution": langs,
        "extraction_backends_used": dict(backend_log),
        "scope_boundaries": boundaries,
        "potential_conflict_candidates": conflict_candidates[:20],
    }


def ingest_corpus(input_dir, max_excerpt_chars=400):
    brief, case_data = load_case_brief(input_dir)
    raw_records = []
    scanned_files = []
    skipped_files = []
    backend_log = Counter()

    # Check for inline literature records inside case.json itself (arrays only; never treat top-level case.json as a paper)
    if isinstance(case_data, dict):
        inline_recs = extract_records_from_json_data(
            case_data, "case.json", backend="case_json_inline",
            allow_single_dict=False, require_bib_fields=True,
        )
        if inline_recs:
            raw_records.extend(inline_recs)
            backend_log["case_json_inline"] += len(inline_recs)

    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames.sort()
        for fn in sorted(filenames):
            full_path = os.path.join(dirpath, fn)
            rel_path = os.path.relpath(full_path, input_dir).replace("\\", "/")
            if rel_path.lower() in METADATA_FILENAMES or fn.startswith("."):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                skipped_files.append({"file": rel_path, "reason": f"unsupported_extension:{ext}"})
                continue

            scanned_files.append(rel_path)
            recs = []
            try:
                if ext == ".bib":
                    recs = parse_bib_file(full_path, rel_path)
                    backend_log["stdlib_bib"] += len(recs)
                elif ext == ".ris":
                    recs = parse_ris_file(full_path, rel_path)
                    backend_log["stdlib_ris"] += len(recs)
                elif ext == ".json":
                    recs = parse_json_file(full_path, rel_path)
                    backend_log["stdlib_json"] += len(recs)
                elif ext in {".jsonl", ".ndjson"}:
                    recs = parse_jsonl_file(full_path, rel_path)
                    backend_log["stdlib_jsonl"] += len(recs)
                elif ext == ".csv":
                    recs = parse_csv_file(full_path, rel_path, delimiter=",")
                    backend_log["stdlib_csv"] += len(recs)
                elif ext == ".tsv":
                    recs = parse_csv_file(full_path, rel_path, delimiter="\t")
                    backend_log["stdlib_tsv"] += len(recs)
                elif ext == ".xml":
                    recs = parse_xml_file(full_path, rel_path)
                    backend_log["stdlib_xml"] += len(recs)
                elif ext == ".docx":
                    recs = parse_docx_file(full_path, rel_path, backend_log)
                elif ext == ".pdf":
                    recs = parse_pdf_file(full_path, rel_path, backend_log)
                elif ext in {".md", ".txt", ".tex"}:
                    recs = parse_text_md_tex_file(full_path, rel_path)
                    backend_log[f"stdlib_{ext.lstrip('.')}"] += len(recs)
            except Exception as e:
                skipped_files.append({"file": rel_path, "reason": f"parse_error:{e}"})
                continue

            if not recs:
                skipped_files.append({"file": rel_path, "reason": "no_literature_records_extracted"})
            else:
                raw_records.extend(recs)

    canonical_papers, dedup_log = deduplicate_records(raw_records)

    # Extract per-paper evidence signals and drop internal temporary text copies
    for p in canonical_papers:
        temp_rec = {
            "locator": p["primary_locator"],
            "abstract": p["abstract"],
            "full_text": p.pop("_full_text", ""),
            "sections": p.pop("_sections", []),
        }
        p["evidence"] = extract_evidence_signals(temp_rec, max_excerpt_chars=max_excerpt_chars)
        # Keep bounded searchable excerpt for Script 3 attribution checks
        searchable_parts = [p["title"], p["abstract"]]
        if temp_rec["full_text"]:
            searchable_parts.append(temp_rec["full_text"][:12000])
        p["searchable_text_preview"] = clean_ws(" ".join(searchable_parts))[:15000]

    profile = build_corpus_profile(canonical_papers, len(raw_records), dedup_log, backend_log)

    status = "ok"
    if not canonical_papers:
        status = "empty_corpus"
    elif profile["evidence_depth_counts"]["unreadable"] > 0:
        status = "partial_extraction"

    index_obj = {
        "schema_version": "1.0",
        "generated_at": utc_now_iso(),
        "case_id": brief["case_id"],
        "status": status,
        "scanned_files": scanned_files,
        "skipped_files": skipped_files,
        "corpus_profile": profile,
        "deduplication_log": dedup_log,
        "papers": canonical_papers,
    }
    return index_obj, brief


def build_screening_scaffold(index_obj, brief):
    decisions = []
    for p in index_obj["papers"]:
        if p["evidence_depth"] == "unreadable":
            rec_decision = "excluded"
            reason = "Unreadable source text ([UNREADABLE_SOURCE]); requires OCR or clean text before inclusion."
        elif p["evidence_depth"] == "metadata_only":
            rec_decision = "included_with_caveat"
            reason = "Metadata-only record ([METADATA_ONLY_LIMITATION]); cite strictly for bibliographic/scope mapping, never for unverified experimental claims."
        elif p["evidence_depth"] == "abstract_only":
            rec_decision = "included_with_caveat"
            reason = "Abstract-only record ([ABSTRACT_ONLY_LIMITATION]); cite only claims supported by title/abstract."
        else:
            rec_decision = "included"
            reason = "Full-text source available; verify topic relevance against prospective inclusion criteria."
        decisions.append({
            "paper_id": p["paper_id"],
            "cite_key": p["cite_key"],
            "title": p["title"],
            "year": p["year"],
            "evidence_depth": p["evidence_depth"],
            "decision": rec_decision,
            "reason": reason,
            "primary_locator": p["primary_locator"],
        })
    return {
        "case_id": brief["case_id"],
        "research_question": brief["research_question"],
        "prospective_protocol": {
            "inclusion_criteria": brief["constraints"].get("inclusion_criteria") or [
                "Directly addresses the stated research question or domain scope.",
                "Provides verifiable bibliographic identity within /input/.",
            ],
            "exclusion_criteria": brief["constraints"].get("exclusion_criteria") or [
                "Exact or near-exact duplicate already merged in deduplication_log.",
                "Unreadable/corrupted file with zero extractable text.",
                "Out of domain scope relative to the research question.",
            ],
            "evidence_depth_policy": "full_text supports detailed synthesis; abstract_only requires [ABSTRACT_ONLY_LIMITATION]; metadata_only restricts claims to bibliographic mapping with [METADATA_ONLY_LIMITATION].",
        },
        "screening_decisions": decisions,
    }


def write_json(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser(
        description="Ingest multi-format literature corpus, deduplicate, classify evidence depth, and index locators."
    )
    ap.add_argument("--input-dir", required=True, help="Directory containing case.json, task.md, and source files.")
    ap.add_argument("--out-index", required=True, help="Output path for review_corpus_index.json.")
    ap.add_argument("--out-brief", required=True, help="Output path for case_brief.json.")
    ap.add_argument("--out-screening", default="", help="Optional output path for screening_scaffold.json.")
    ap.add_argument("--max-excerpt-chars", type=int, default=400, help="Max characters per extracted evidence excerpt.")
    args = ap.parse_args()

    if not os.path.isdir(args.input_dir):
        print(json.dumps({"status": "error", "error": f"Input directory not found: {args.input_dir}"}))
        sys.exit(2)

    index_obj, brief = ingest_corpus(args.input_dir, max_excerpt_chars=args.max_excerpt_chars)
    write_json(args.out_index, index_obj)
    write_json(args.out_brief, brief)
    if args.out_screening:
        write_json(args.out_screening, build_screening_scaffold(index_obj, brief))

    prof = index_obj["corpus_profile"]
    summary = {
        "status": index_obj["status"],
        "case_id": brief["case_id"],
        "scanned_files": len(index_obj["scanned_files"]),
        "raw_records": prof["raw_record_count"],
        "unique_papers": prof["unique_paper_count"],
        "duplicates_merged": prof["duplicate_merge_count"],
        "evidence_depth_counts": prof["evidence_depth_counts"],
        "potential_conflict_candidates": len(prof["potential_conflict_candidates"]),
        "required_output_fields": brief["required_output_fields"],
        "out_index": os.path.abspath(args.out_index),
        "out_brief": os.path.abspath(args.out_brief),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(0)


if __name__ == "__main__":
    main()
