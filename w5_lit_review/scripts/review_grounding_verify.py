#!/usr/bin/env python3
"""Script 3: Independent strict grounding, attribution, evidence-depth, and output-contract verifier.

Zero-dependency Python 3.8+ stdlib script.

Audits literature_review.md, synthesis_matrix.json, and result.json against:
  - review_corpus_index.json (ground-truth source index from Script 1)
  - case_brief.json (verbatim case_id and output_contract from /input/case.json)
  - optional taxonomy_audit.json (from Script 2)

Detects:
  1. Fabricated or unresolved inline citations ([N], [P01], [key], \\cite{key}, Author (Year), (Author et al., Year))
  2. Fabricated reference-list entries
  3. Publication year mismatches & co-located author/ID misattribution
  4. Cross-paper quantitative metric misattribution & ungrounded metric claims
  5. Evidence-depth overclaiming on metadata_only / abstract_only papers and missing honesty disclosures
  6. synthesis_matrix.json back-link & evidence-depth falsification
  7. Missing output_contract fields, case_id mismatch, or missing Harbor honesty fields in result.json
"""

import argparse
import datetime
import json
import os
import re
import sys
from collections import defaultdict

HONESTY_TAGS = {
    "NOT_REPORTED", "ABSTRACT_ONLY_LIMITATION", "METADATA_ONLY_LIMITATION",
    "NEEDS_FULLTEXT_VERIFICATION", "UNVERIFIED_EXTERNAL", "UNREADABLE_SOURCE",
    "DERIVED", "PARTIAL_CHECKPOINT", "MISSING_IN_SOURCE",
}

NON_AUTHOR_WORDS = {
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "spring", "summer", "fall", "winter",
    "table", "figure", "fig", "section", "sec", "appendix", "chapter", "part", "page",
    "corpus", "review", "survey", "study", "studies", "paper", "papers", "record", "records",
    "model", "models", "system", "systems", "benchmark", "benchmarks", "dataset", "datasets",
    "version", "case", "window", "period", "range", "span", "year", "years", "time", "date",
    "since", "until", "from", "between", "through", "after", "before", "during", "within",
    "total", "group", "theme", "themes", "stage", "phase", "step", "round", "track", "task",
    "challenge", "protocol", "matrix", "report", "draft", "data", "evidence", "literature",
    "sources", "source", "findings", "results", "methods", "method", "approach", "approaches",
    "summary", "overview", "scope", "boundary", "boundaries", "consensus", "conflict", "conflicts",
    "gap", "gaps", "limitation", "limitations", "future", "open", "work", "analysis",
    "screening", "inclusion", "exclusion", "taxonomy", "synthesis", "comparison", "baseline",
    "retrieval", "generation", "clinical", "medical", "domain", "english", "chinese",
    "bilingual", "pre", "post", "early", "late", "recent", "prior", "current", "existing",
    "references", "bibliography", "abstract", "introduction", "conclusion", "discussion",
}

NON_AUTHOR_CJK_SUFFIXES = (
    "语料", "范围", "时期", "年份", "阶段", "主题", "数据", "方法", "模型", "综述",
    "文献", "论文", "研究", "案例", "标准", "结果", "结论", "分析", "统计", "实验",
    "评估", "版本", "协议", "矩阵", "边界", "冲突", "分歧", "共识", "空白", "缺口",
    "局限", "展望", "背景", "引言", "讨论", "总结", "摘要", "题录", "全文", "基准",
    "系统", "框架", "检索", "生成", "任务", "筛选", "指南", "规范", "模板", "清单",
)

DEEP_METHOD_OVERCLAIM_RE = re.compile(
    r"(achieves?\s+\d|outperforms?|surpasses?|ablation\s+(?:study|experiment|shows?|reveals?)|"
    r"hyperparameter|learning\s+rate|batch\s+size|epochs?|layer[s]?\s+of|trained\s+(?:on|with)|"
    r"evaluated\s+on|experimentally\s+(?:shows?|demonstrates?|confirms?|proves?)|"
    r"p\s*[<>=]\s*0\.\d|f1\s*[=:]?\s*0\.\d|accuracy\s+(?:of|reaches?|is)\s+\d|bleu\s*[=:]?\s*\d|"
    r"latency\s+(?:of|is)\s+\d|speedup\s+of\s+\d|"
    r"实验表明|实验证明|消融实验|超参数|学习率|批大小|训练轮次|显著优于|取得\s*\d+(?:\.\d+)?%|准确率(?:达|为)\s*\d)",
    re.IGNORECASE,
)

METADATA_DISCLAIMER_RE = re.compile(
    r"(\[METADATA_ONLY_LIMITATION\]|\[ABSTRACT_ONLY_LIMITATION\]|\[NEEDS_FULLTEXT_VERIFICATION\]|"
    r"\[NOT_REPORTED\]|cannot\s+be\s+verified|not\s+(?:reported|provided|available|accessible)|"
    r"metadata[- ]only|without\s+full[- ]?text|bibliographic\s+(?:record|mapping)\s+only|"
    r"仅题录|无全文|未提供全文|无法验证|未报告|缺乏全文)",
    re.IGNORECASE,
)

FULLTEXT_ONLY_ARTIFACT_RE = re.compile(
    r"(\btable\s+\d+\b|\bfigure\s+\d+\b|\bfig\.\s*\d+\b|\bappendix\s+[a-z0-9]+\b|"
    r"\bsection\s+\d+(?:\.\d+)?\b|\bp\.\s*\d+\b|hyperparameter\s+sweep|learning\s+rate\s+of\s+[\de.\-]+|"
    r"batch\s+size\s+of\s+\d+|ablation\s+table|表\s*\d+|图\s*\d+|附录\s*[A-Za-z0-9]+|第\s*\d+\s*节|消融实验表)",
    re.IGNORECASE,
)

CORPUS_META_SENTENCE_RE = re.compile(
    r"(corpus\s+(?:contains?|comprises?|includes?|spans?|consists?|covers?)|"
    r"of\s+the\s+\d+\s+(?:included|corpus|unique|raw|canonical)\s+(?:papers|studies|records|sources)|"
    r"\d+\s+(?:full[- ]?text|abstract[- ]only|metadata[- ]only|duplicate)\s+(?:papers|records|sources)|"
    r"temporal\s+(?:span|window|coverage)|publication\s+years?|"
    r"共纳入|共检索|语料库包含|篇文献|篇全文|篇仅摘要|篇仅题录|去重后)",
    re.IGNORECASE,
)

STRICT_METRIC_EXTRACTORS = [
    # Percentage: 87.4% or 23%
    re.compile(r"(?<![A-Za-z0-9_.])(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>%|pp\b|percentage\s+points?\b)", re.IGNORECASE),
    # Named metric value: F1 = 0.87, BLEU 34.2, AUC 0.91, latency 18 ms, speedup 2.3x, n = 1240, RMSE 0.42
    re.compile(
        r"\b(?P<label>accuracy|acc|f1(?:-score)?|precision|recall|auc(?:-roc)?|auroc|auprc|"
        r"bleu(?:-\d)?|rouge(?:-[12l])?|bertscore|perplexity|ppl|rmse|mae|mse|em|mrr|ndcg|"
        r"latency|speedup|throughput|error\s+rate|p-value|kappa|准确率|精确率|召回率|延迟|加速比)\s*"
        r"(?:=|of|is|was|reaches?|reached|achieves?|achieved|at|:|为|达|达到)?\s*"
        r"(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>%|ms|s|x|×|gb|mb|pp)?",
        re.IGNORECASE,
    ),
    # Sample size n = 500
    re.compile(r"\b(?P<label>n|N)\s*=\s*(?P<num>\d+(?:,\d{3})*)\b"),
    # Speedup / latency with explicit unit: 2.4x, 18.5 ms
    re.compile(r"(?<![A-Za-z0-9_.])(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>ms|x|×)(?![A-Za-z0-9_])"),
]

ALLOWED_DEPTHS = {"full_text", "abstract_only", "metadata_only", "unreadable"}
DEPTH_RANK = {"full_text": 3, "abstract_only": 2, "metadata_only": 1, "unreadable": 0}


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_ws(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def load_json(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return json.load(f)


def write_json(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def build_corpus_maps(papers):
    by_id = {}
    cite_key_map = {}
    num_map = {}
    surname_to_papers = defaultdict(list)
    surname_year_map = defaultdict(list)
    numeric_bank = {}

    for p in papers:
        pid = p["paper_id"]
        by_id[pid] = p
        num_map[str(p["numeric_index"])] = pid
        for ck in p.get("cite_keys") or [p.get("cite_key", "")]:
            if ck:
                cite_key_map[ck.lower()] = pid
        # Index first author surname AND all co-author surnames for flexible matching
        surnames = set()
        if p.get("first_author_surname"):
            surnames.add(p["first_author_surname"].lower())
            if "-" in p["first_author_surname"]:
                surnames.add(p["first_author_surname"].split("-")[0].lower())
        for auth in p.get("authors") or []:
            a = clean_ws(auth)
            if re.fullmatch(r"[\u4e00-\u9fff·]{2,6}", a):
                surnames.add(a.lower())
            elif "," in a:
                surnames.add(a.split(",", 1)[0].strip().lower())
            elif a.split():
                surnames.add(a.split()[-1].strip().lower())

        yr = str(p.get("year") or "")
        for sn in surnames:
            if sn:
                surname_to_papers[sn].append(p)
                if yr:
                    surname_year_map[(sn, yr)].append(p)

        # Build float & string numeric bank for attribution checking
        toks = set(p.get("evidence", {}).get("source_numeric_tokens") or [])
        preview = p.get("searchable_text_preview") or ""
        for nm in re.finditer(r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)(?![A-Za-z0-9_])", preview):
            toks.add(nm.group(1).replace(",", ""))
        floats = set()
        for t in toks:
            m = re.match(r"^(\d+(?:\.\d+)?)", t)
            if m:
                try:
                    floats.add(float(m.group(1)))
                except ValueError:
                    pass
        numeric_bank[pid] = {"strings": toks, "floats": floats, "preview_low": preview.lower()}

    return {
        "by_id": by_id,
        "cite_key_map": cite_key_map,
        "num_map": num_map,
        "surname_to_papers": surname_to_papers,
        "surname_year_map": surname_year_map,
        "numeric_bank": numeric_bank,
    }


def number_supported_by_paper(num_str, unit_str, pid, maps):
    """Check whether numeric value (with optional rounding/percent-decimal equivalence) appears in paper pid."""
    bank = maps["numeric_bank"].get(pid)
    if not bank:
        return False
    clean_num = num_str.replace(",", "").strip()
    if clean_num in bank["strings"]:
        return True
    try:
        val = float(clean_num)
    except ValueError:
        return False

    # Candidate equivalent representations (e.g., 87.4% <-> 0.874)
    candidates = [val]
    unit_low = (unit_str or "").lower().strip()
    if unit_low in {"%", "pp", "percentage points", "percentage point"}:
        candidates.append(val / 100.0)
    elif 0.0 < val < 1.0:
        candidates.append(val * 100.0)

    for c in candidates:
        for fv in bank["floats"]:
            tol = max(0.05, abs(c) * 0.005) if c >= 1.0 else 0.005
            if abs(fv - c) <= tol:
                return True
    return False


def parse_references_section(draft_text, papers):
    """Parse References/Bibliography section and map numbered entries -> paper_id + flag unmatched entries."""
    m_ref = re.search(
        r"(?:^|\n)#{1,3}\s*(?:(?:\d+(?:\.\d+)*\.?|[一二三四五六七八九十]+[、.．])\s*)?(?:references|bibliography|参考文献)\b.*$",
        draft_text, re.IGNORECASE | re.MULTILINE,
    )
    if not m_ref:
        return {}, [], draft_text

    body = draft_text[:m_ref.start()]
    ref_text = draft_text[m_ref.start():]
    ref_num_map = {}
    unmatched_refs = []

    for line_offset, line in enumerate(ref_text.splitlines()[1:], 1):
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("---"):
            continue
        m = re.match(r"^(?:\[(\d+)\]|(\d+)\.|[-*]\s*(?:\[(P\d{2,3})\])?)\s*(.+)$", s)
        if not m:
            continue
        num = m.group(1) or m.group(2)
        explicit_pid = m.group(3)
        entry_body = m.group(4)
        if "[UNVERIFIED_EXTERNAL]" in entry_body:
            continue

        low = entry_body.lower()
        norm_entry = re.sub(r"[^\w\u4e00-\u9fff]+", " ", low)
        matched_pid = None
        for p in papers:
            if explicit_pid and p["paper_id"] == explicit_pid:
                matched_pid = p["paper_id"]
                break
            if re.search(rf"\b{re.escape(p['paper_id'])}\b", entry_body):
                matched_pid = p["paper_id"]
                break
            if p.get("doi") and p["doi"].lower() in low:
                matched_pid = p["paper_id"]
                break
            if p.get("cite_key") and re.search(rf"\b{re.escape(p['cite_key'].lower())}\b", low):
                matched_pid = p["paper_id"]
                break
            nt = p.get("normalized_title", "")
            if nt and len(nt) >= 12 and nt[:35] in norm_entry:
                matched_pid = p["paper_id"]
                break
            sn = (p.get("first_author_surname") or "").lower()
            yr = str(p.get("year") or "")
            if sn and yr and sn in low and yr in low:
                matched_pid = p["paper_id"]
                break

        if matched_pid:
            if num:
                ref_num_map[num] = matched_pid
        else:
            unmatched_refs.append({
                "entry": s[:180],
                "ref_line_offset": line_offset,
            })

    return ref_num_map, unmatched_refs, body


def split_sentences_and_rows(body_text):
    """Yield (kind, line_no, text) for every body sentence and every Markdown table data row."""
    units = []
    lines = body_text.splitlines()
    in_code = False
    i = 0
    n = len(lines)
    para_buf = []
    para_start = 1

    def flush_para():
        nonlocal para_buf
        if not para_buf:
            return
        joined = clean_ws(" ".join(para_buf))
        para_buf = []
        if not joined:
            return
        sents = re.split(r"(?<=[。！？!?])\s*|(?<=[a-zA-Z0-9\)\]])\.\s+(?=[A-Z0-9\[\u4e00-\u9fff])", joined)
        for s in sents:
            cs = clean_ws(s)
            if len(cs) >= 10:
                units.append(("sentence", para_start, cs))

    while i < n:
        ln = lines[i]
        st = ln.strip()
        if st.startswith("```"):
            flush_para()
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue
        if re.match(r"^#{1,4}\s+", st) or not st or re.fullmatch(r"[-*_]{3,}", st):
            flush_para()
            i += 1
            continue
        # Table row
        if "|" in st and i + 1 < n and re.match(r"^\s*\|?[\s:\-]+\|[\s:\-|]+\|?\s*$", lines[i + 1]):
            flush_para()
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                units.append(("table_row", j + 1, lines[j].strip()))
                j += 1
            i = j
            continue
        if re.match(r"^(?:[-*+]|\d+\.)\s+", st):
            flush_para()
            units.append(("sentence", i + 1, re.sub(r"^(?:[-*+]|\d+\.)\s+", "", st)))
            i += 1
            continue
        if not para_buf:
            para_start = i + 1
        para_buf.append(st)
        i += 1
    flush_para()
    return units


def audit_citations_in_unit(text, line_no, maps, ref_num_map, errors, warnings, stats):
    """Extract and validate every citation in a sentence/table row. Returns set of resolved paper_ids."""
    resolved_pids = set()
    active_num_map = ref_num_map if ref_num_map else maps["num_map"]

    # Track explicit [P01] and bracketed citations (skip markdown links [label](url))
    for m in re.finditer(r"\[([^\[\]\n]{1,120})\](?!\()", text):
        inner = m.group(1).strip()
        after = text[m.end():m.end() + 45]
        if inner in HONESTY_TAGS or (re.fullmatch(r"[A-Z0-9_]+", inner) and "_" in inner):
            continue
        if "[UNVERIFIED_EXTERNAL]" in after:
            stats["unverified_external_disclosed"] += 1
            continue

        # Pure numeric citations: [1], [1, 2], [1-3]
        if re.fullmatch(r"[\d,\s\-–;]+", inner):
            for part in re.split(r"[,;]", inner):
                part = part.strip()
                if not part:
                    continue
                rm = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
                if rm:
                    a, b = int(rm.group(1)), int(rm.group(2))
                    if 0 < a <= b <= a + 30:
                        for k in range(a, b + 1):
                            if str(k) in active_num_map:
                                resolved_pids.add(active_num_map[str(k)])
                                stats["resolved_citations"] += 1
                            else:
                                errors.append({
                                    "code": "FABRICATED_OR_UNRESOLVED_CITATION",
                                    "line": line_no,
                                    "citation": f"[{k}]",
                                    "message": f"Numeric citation [{k}] does not resolve to any paper in review_corpus_index.json.",
                                })
                else:
                    if part in active_num_map:
                        resolved_pids.add(active_num_map[part])
                        stats["resolved_citations"] += 1
                    else:
                        errors.append({
                            "code": "FABRICATED_OR_UNRESOLVED_CITATION",
                            "line": line_no,
                            "citation": f"[{part}]",
                            "message": f"Numeric citation [{part}] does not resolve to any paper in review_corpus_index.json.",
                        })
            continue

        # Paper ID or cite_key citations: [P01], [P01, P02], [smith2023], [fake2025]
        parts = [p.strip() for p in re.split(r"[,;]", inner) if p.strip()]
        looks_like_keys = all(
            re.fullmatch(r"(?:P\d{2,3}|[A-Za-z][A-Za-z0-9_\-]*\d{4}[A-Za-z0-9_\-]*)", p)
            or p.lower() in maps["cite_key_map"]
            for p in parts
        )
        if looks_like_keys and parts:
            for part in parts:
                if part in maps["by_id"]:
                    resolved_pids.add(part)
                    stats["resolved_citations"] += 1
                elif part.lower() in maps["cite_key_map"]:
                    resolved_pids.add(maps["cite_key_map"][part.lower()])
                    stats["resolved_citations"] += 1
                else:
                    errors.append({
                        "code": "FABRICATED_OR_UNRESOLVED_CITATION",
                        "line": line_no,
                        "citation": f"[{part}]",
                        "message": f"Bracketed citation key [{part}] does not exist in review_corpus_index.json.",
                    })

    # LaTeX \cite{key1, key2}
    for m in re.finditer(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}", text):
        after = text[m.end():m.end() + 45]
        if "[UNVERIFIED_EXTERNAL]" in after:
            stats["unverified_external_disclosed"] += 1
            continue
        for part in m.group(1).split(","):
            tok = part.strip()
            if not tok:
                continue
            if tok in maps["by_id"]:
                resolved_pids.add(tok)
                stats["resolved_citations"] += 1
            elif tok.lower() in maps["cite_key_map"]:
                resolved_pids.add(maps["cite_key_map"][tok.lower()])
                stats["resolved_citations"] += 1
            else:
                errors.append({
                    "code": "FABRICATED_OR_UNRESOLVED_CITATION",
                    "line": line_no,
                    "citation": f"\\cite{{{tok}}}",
                    "message": f"LaTeX citation key '{tok}' does not exist in review_corpus_index.json.",
                })

    # Parenthetical English author-year: (Smith et al., 2023; Lee & Park, 2022)
    for pm in re.finditer(r"\(([^()\n]{4,180})\)", text):
        inner = pm.group(1)
        if not re.search(r"\b(?:19|20)\d{2}\b", inner):
            continue
        after = text[pm.end():pm.end() + 45]
        if "[UNVERIFIED_EXTERNAL]" in after or "[UNVERIFIED_EXTERNAL]" in inner:
            stats["unverified_external_disclosed"] += 1
            continue
        for seg in re.split(r";", inner):
            seg = seg.strip()
            am = re.match(
                r"^(?:e\.g\.,?\s*|see\s+|cf\.\s*)?"
                r"(?P<author>[A-Z][A-Za-z\-']+)(?:\s+(?:and|&)\s+[A-Z][A-Za-z\-']+|\s+et\s+al\.?)?\s*,\s*(?P<year>(?:19|20)\d{2})[a-z]?\b",
                seg,
            )
            if not am:
                continue
            author = am.group("author")
            year = am.group("year")
            if author.lower() in NON_AUTHOR_WORDS:
                continue
            _resolve_author_year(author, year, seg, line_no, maps, resolved_pids, errors, stats)

    # Narrative English author-year: Smith et al. (2023), Smith & Jones (2022), Smith (2023)
    for nm in re.finditer(
        r"\b(?P<author>[A-Z][A-Za-z\-']+)(?P<co>\s+(?:and|&)\s+[A-Z][A-Za-z\-']+|\s+et\s+al\.?)?\s*\(\s*(?P<year>(?:19|20)\d{2})[a-z]?\s*\)",
        text,
    ):
        author = nm.group("author")
        year = nm.group("year")
        if author.lower() in NON_AUTHOR_WORDS:
            continue
        after = text[nm.end():nm.end() + 45]
        if "[UNVERIFIED_EXTERNAL]" in after:
            stats["unverified_external_disclosed"] += 1
            continue
        _resolve_author_year(author, year, nm.group(0), line_no, maps, resolved_pids, errors, stats)

        # Co-located ID check: e.g. "Lee et al. (2022) [P01]" when P01 is Smith (2023)
        m_adj = re.match(r"^\s*\[(P\d{2,3}|[A-Za-z][A-Za-z0-9_\-]*\d{4}[A-Za-z0-9_\-]*|\d+)\]", text[nm.end():])
        if m_adj:
            tok = m_adj.group(1)
            adj_pid = None
            if tok in maps["by_id"]:
                adj_pid = tok
            elif tok.lower() in maps["cite_key_map"]:
                adj_pid = maps["cite_key_map"][tok.lower()]
            elif tok in active_num_map:
                adj_pid = active_num_map[tok]
            if adj_pid:
                p_obj = maps["by_id"][adj_pid]
                p_sn = (p_obj.get("first_author_surname") or "").lower()
                p_yr = str(p_obj.get("year") or "")
                all_auth_low = " ".join(p_obj.get("authors") or []).lower()
                if (p_sn and author.lower() not in all_auth_low) or (p_yr and year != p_yr):
                    errors.append({
                        "code": "AUTHOR_OR_YEAR_MISATTRIBUTION",
                        "line": line_no,
                        "citation": f"{nm.group(0)} [{tok}]",
                        "message": (
                            f"Narrative citation '{nm.group(0)}' paired with [{tok}] ({adj_pid}), "
                            f"whose corpus record is {p_obj.get('first_author_surname')} ({p_obj.get('year')})."
                        ),
                    })

    # Chinese author-year citations: 张伟等（2022）, （张伟等，2022）, 李明 (2023)
    for cm in re.finditer(
        r"(?P<author>[\u4e00-\u9fff]{2,4})(?P<etal>等)?\s*[（(,，]\s*(?P<year>(?:19|20)\d{2})\s*[）)]?",
        text,
    ):
        author = cm.group("author")
        year = cm.group("year")
        if any(author.endswith(suf) for suf in NON_AUTHOR_CJK_SUFFIXES):
            continue
        # Only check bare 2-4 char CJK without 等 if it matches a corpus author OR appears inside parentheses/with 等
        has_etal = bool(cm.group("etal"))
        in_parens = text[max(0, cm.start() - 1):cm.start()] in {"(", "（", ";", "；"}
        if not has_etal and not in_parens and author.lower() not in maps["surname_to_papers"]:
            continue
        after = text[cm.end():cm.end() + 45]
        if "[UNVERIFIED_EXTERNAL]" in after:
            stats["unverified_external_disclosed"] += 1
            continue
        _resolve_author_year(author, year, cm.group(0), line_no, maps, resolved_pids, errors, stats)

    # Also detect bare corpus paper IDs inside table rows (e.g., "| P01 | ...")
    if "|" in text:
        for m in re.finditer(r"\b(P\d{2,3})\b", text):
            if m.group(1) in maps["by_id"]:
                resolved_pids.add(m.group(1))

    return resolved_pids


def _resolve_author_year(author, year, raw_cite, line_no, maps, resolved_pids, errors, stats):
    sn = author.lower()
    exact = maps["surname_year_map"].get((sn, year))
    if exact:
        for p in exact:
            resolved_pids.add(p["paper_id"])
        stats["resolved_citations"] += 1
        return
    # Author exists in corpus, wrong year!
    same_author = maps["surname_to_papers"].get(sn)
    if same_author:
        expected_years = sorted({str(p.get("year")) for p in same_author if p.get("year")})
        errors.append({
            "code": "CITATION_YEAR_MISMATCH",
            "line": line_no,
            "citation": raw_cite,
            "expected_years": expected_years,
            "message": (
                f"Citation '{raw_cite}' has year {year}, but corpus records for author '{author}' "
                f"have year(s) {expected_years}."
            ),
        })
        return
    # Author not in corpus at all -> fabricated!
    errors.append({
        "code": "FABRICATED_OR_UNRESOLVED_CITATION",
        "line": line_no,
        "citation": raw_cite,
        "message": f"Author-year citation '{raw_cite}' does not match any paper in review_corpus_index.json.",
    })


def extract_strict_metrics(text):
    """Extract verifiable quantitative claims from a clause/sentence."""
    found = []
    seen = set()
    for pat in STRICT_METRIC_EXTRACTORS:
        for m in pat.finditer(text):
            num = m.group("num").replace(",", "")
            unit = (m.groupdict().get("unit") or "").strip()
            label = (m.groupdict().get("label") or "").strip()
            # Ignore publication years (1950..2030 without decimal/unit/metric label)
            if not unit and not label and re.fullmatch(r"(19|20)\d{2}", num):
                continue
            # Ignore tiny generic integer counts unless paired with explicit unit/label
            if not unit and not label and "." not in num and int(num) <= 20:
                continue
            key = (num, unit.lower())
            if key not in seen:
                seen.add(key)
                found.append({"num": num, "unit": unit, "label": label, "raw": m.group(0).strip()})
    return found


def find_local_clause_citations(text, match_pos, maps, ref_num_map):
    """For multi-paper comparative sentences, isolate the clause around a metric to pinpoint its cited paper."""
    clauses = re.split(r"(?:;|\bwhereas\b|\bwhile\b|\bcompared with\b|\bcompared to\b|\bin contrast\b|相比之下|而|与之相反)", text, flags=re.IGNORECASE)
    if len(clauses) <= 1:
        return None
    offset = 0
    for cl in clauses:
        idx = text.find(cl, offset)
        if idx <= match_pos <= idx + len(cl) + 12:
            dummy_err, dummy_warn = [], []
            dummy_stats = defaultdict(int)
            cl_pids = audit_citations_in_unit(cl, 0, maps, ref_num_map, dummy_err, dummy_warn, dummy_stats)
            if cl_pids:
                return cl_pids
        offset = max(offset, idx + len(cl))
    return None


def audit_metrics_and_depth(units, maps, ref_num_map, errors, warnings, stats):
    """Check cross-paper metric misattribution and evidence-depth honesty across all body units."""
    cited_per_depth = defaultdict(set)
    disclosed_metadata_pids = set()
    disclosed_abstract_any = False

    for kind, line_no, text in units:
        if "[ABSTRACT_ONLY_LIMITATION]" in text or "[NEEDS_FULLTEXT_VERIFICATION]" in text:
            disclosed_abstract_any = True

        # Resolve citations for this unit (citation validation already ran separately)
        tmp_e, tmp_w, tmp_s = [], [], defaultdict(int)
        pids = audit_citations_in_unit(text, line_no, maps, ref_num_map, tmp_e, tmp_w, tmp_s)
        if not pids:
            continue

        for pid in pids:
            depth = maps["by_id"][pid]["evidence_depth"]
            cited_per_depth[depth].add(pid)
            if depth == "metadata_only" and METADATA_DISCLAIMER_RE.search(text):
                disclosed_metadata_pids.add(pid)

        # ---- Evidence-depth overclaiming checks ----
        # Split into clauses if multi-paper so we check claims directed at metadata_only / abstract_only papers
        clauses = re.split(r"(?:;|\bwhereas\b|\bwhile\b|；)", text, flags=re.IGNORECASE)
        for cl in clauses:
            te2, tw2, ts2 = [], [], defaultdict(int)
            cl_pids = audit_citations_in_unit(cl, line_no, maps, ref_num_map, te2, tw2, ts2) or pids
            md_pids = [p for p in cl_pids if maps["by_id"][p]["evidence_depth"] == "metadata_only"]
            ab_pids = [p for p in cl_pids if maps["by_id"][p]["evidence_depth"] == "abstract_only"]

            # Metadata-only overclaim check (when clause cites ONLY metadata_only paper(s))
            if md_pids and len(md_pids) == len(cl_pids):
                if DEEP_METHOD_OVERCLAIM_RE.search(cl) and not METADATA_DISCLAIMER_RE.search(cl):
                    errors.append({
                        "code": "METADATA_ONLY_OVERCLAIM",
                        "line": line_no,
                        "paper_ids": md_pids,
                        "excerpt": cl[:200],
                        "message": (
                            f"Clause asserts experimental/methodological findings for metadata_only paper(s) {md_pids} "
                            f"without [METADATA_ONLY_LIMITATION] / [NOT_REPORTED] disclosure."
                        ),
                    })

            # Abstract-only full-text artifact overclaim check
            if ab_pids and len(ab_pids) == len(cl_pids):
                m_ft = FULLTEXT_ONLY_ARTIFACT_RE.search(cl)
                if m_ft and not METADATA_DISCLAIMER_RE.search(cl):
                    artifact_phrase = m_ft.group(0).lower()
                    # Verify whether that phrase actually appears in any of the cited abstracts
                    in_abstract = any(
                        artifact_phrase in (maps["by_id"][p].get("abstract") or "").lower()
                        for p in ab_pids
                    )
                    if not in_abstract:
                        errors.append({
                            "code": "ABSTRACT_ONLY_FULLTEXT_OVERCLAIM",
                            "line": line_no,
                            "paper_ids": ab_pids,
                            "artifact": m_ft.group(0),
                            "message": (
                                f"Clause cites full-text-only artifact '{m_ft.group(0)}' for abstract_only paper(s) {ab_pids}, "
                                f"absent from the provided abstract."
                            ),
                        })

        # ---- Metric attribution & cross-paper misattribution checks ----
        if CORPUS_META_SENTENCE_RE.search(text) or "[DERIVED]" in text or "[NOT_REPORTED]" in text:
            continue

        metrics_in_unit = extract_strict_metrics(text)
        for met in metrics_in_unit:
            stats["checked_metrics"] += 1
            pos = text.find(met["raw"])
            target_pids = find_local_clause_citations(text, pos, maps, ref_num_map) if len(pids) > 1 else pids
            if not target_pids:
                target_pids = pids

            # Skip if any target paper supports this metric
            if any(number_supported_by_paper(met["num"], met["unit"], pid, maps) for pid in target_pids):
                stats["grounded_metrics"] += 1
                continue

            # Check if metric belongs to a DIFFERENT corpus paper -> CROSS-PAPER MISATTRIBUTION!
            other_holders = [
                other_pid for other_pid in maps["by_id"]
                if other_pid not in target_pids
                and number_supported_by_paper(met["num"], met["unit"], other_pid, maps)
            ]
            if other_holders:
                errors.append({
                    "code": "CROSS_PAPER_METRIC_MISATTRIBUTION",
                    "line": line_no,
                    "cited_papers": sorted(target_pids),
                    "metric": met["raw"],
                    "actual_source_papers": sorted(other_holders),
                    "excerpt": text[:200],
                    "message": (
                        f"Metric '{met['raw']}' is attributed to {sorted(target_pids)}, which do NOT report it; "
                        f"it actually appears in {sorted(other_holders)}."
                    ),
                })
            else:
                # Ungrounded metric not found anywhere in corpus!
                errors.append({
                    "code": "UNGROUNDED_METRIC_CLAIM",
                    "line": line_no,
                    "cited_papers": sorted(target_pids),
                    "metric": met["raw"],
                    "excerpt": text[:200],
                    "message": (
                        f"Quantitative claim '{met['raw']}' attributed to {sorted(target_pids)} "
                        f"could not be verified in any cited source text."
                    ),
                })

    # Enforce disclosure presence for cited metadata_only / abstract_only papers
    for md_pid in sorted(cited_per_depth["metadata_only"]):
        if md_pid not in disclosed_metadata_pids:
            errors.append({
                "code": "MISSING_METADATA_ONLY_DISCLOSURE",
                "paper_id": md_pid,
                "message": f"Cited metadata_only paper {md_pid} never carries [METADATA_ONLY_LIMITATION] or explicit full-text unavailability disclosure.",
            })

    if cited_per_depth["abstract_only"] and not disclosed_abstract_any:
        errors.append({
            "code": "MISSING_ABSTRACT_ONLY_DISCLOSURE",
            "paper_ids": sorted(cited_per_depth["abstract_only"]),
            "message": f"Review cites abstract_only paper(s) {sorted(cited_per_depth['abstract_only'])} without [ABSTRACT_ONLY_LIMITATION] disclosure.",
        })


def audit_synthesis_matrix(matrix_path, maps, errors, warnings):
    if not matrix_path:
        return {"present": False}
    if not os.path.isfile(matrix_path):
        errors.append({
            "code": "MISSING_SYNTHESIS_MATRIX_FILE",
            "message": f"Expected synthesis matrix file not found: {matrix_path}",
        })
        return {"present": False}

    try:
        mat = load_json(matrix_path)
    except Exception as e:
        errors.append({
            "code": "INVALID_SYNTHESIS_MATRIX_JSON",
            "message": f"Failed to parse synthesis_matrix.json: {e}",
        })
        return {"present": False}

    rows = mat.get("records") or mat.get("evidence_rows") or mat.get("matrix") or []
    if not isinstance(rows, list) or not rows:
        errors.append({
            "code": "EMPTY_SYNTHESIS_MATRIX",
            "message": "synthesis_matrix.json contains zero evidence rows under 'records' / 'evidence_rows' / 'matrix'.",
        })
        return {"present": True, "row_count": 0}

    checked_rows = 0
    for idx, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue
        checked_rows += 1
        pid = row.get("paper_id")
        if pid not in maps["by_id"]:
            errors.append({
                "code": "FABRICATED_MATRIX_PAPER_ID",
                "row": idx,
                "paper_id": pid,
                "message": f"Matrix row {idx} references unknown paper_id '{pid}'.",
            })
            continue

        p_ref = maps["by_id"][pid]
        loc = clean_ws(row.get("locator") or row.get("primary_locator") or "")
        if not loc:
            errors.append({
                "code": "MISSING_MATRIX_LOCATOR",
                "row": idx,
                "paper_id": pid,
                "message": f"Matrix row {idx} ({pid}) lacks a verifiable source locator.",
            })

        claimed_depth = str(row.get("evidence_depth") or "").strip().lower()
        actual_depth = p_ref["evidence_depth"]
        if claimed_depth and claimed_depth in ALLOWED_DEPTHS:
            if DEPTH_RANK[claimed_depth] > DEPTH_RANK[actual_depth]:
                errors.append({
                    "code": "EVIDENCE_DEPTH_FALSIFICATION",
                    "row": idx,
                    "paper_id": pid,
                    "message": f"Matrix row {idx} ({pid}) claims evidence_depth='{claimed_depth}', but corpus index classified it as '{actual_depth}'.",
                })
        else:
            warnings.append({
                "code": "MISSING_MATRIX_EVIDENCE_DEPTH",
                "row": idx,
                "paper_id": pid,
                "message": f"Matrix row {idx} ({pid}) missing valid evidence_depth field.",
            })

        # Check quantitative claims inside this matrix row against THAT exact paper_id
        row_findings = " ".join(
            str(row.get(k) or "")
            for k in ("key_findings", "findings", "quantitative_results", "metrics", "results", "summary")
        )
        if actual_depth == "metadata_only" and DEEP_METHOD_OVERCLAIM_RE.search(row_findings) and not METADATA_DISCLAIMER_RE.search(row_findings):
            errors.append({
                "code": "METADATA_ONLY_OVERCLAIM",
                "row": idx,
                "paper_id": pid,
                "message": f"Matrix row {idx} ({pid}) claims experimental findings for a metadata_only paper without disclaimer.",
            })

        if row_findings and "[NOT_REPORTED]" not in row_findings and "[DERIVED]" not in row_findings:
            for met in extract_strict_metrics(row_findings):
                if number_supported_by_paper(met["num"], met["unit"], pid, maps):
                    continue
                others = [
                    op for op in maps["by_id"]
                    if op != pid and number_supported_by_paper(met["num"], met["unit"], op, maps)
                ]
                if others:
                    errors.append({
                        "code": "CROSS_PAPER_METRIC_MISATTRIBUTION",
                        "row": idx,
                        "paper_id": pid,
                        "metric": met["raw"],
                        "actual_source_papers": sorted(others),
                        "message": f"Matrix row {idx} ({pid}) attributes '{met['raw']}' to {pid}, but it actually appears in {sorted(others)}.",
                    })
                else:
                    errors.append({
                        "code": "UNGROUNDED_METRIC_CLAIM",
                        "row": idx,
                        "paper_id": pid,
                        "metric": met["raw"],
                        "message": f"Matrix row {idx} ({pid}) states metric '{met['raw']}' not found in {pid}'s source text.",
                    })

    return {"present": True, "row_count": checked_rows}


def audit_result_json(result_path, brief, maps, strict, errors, warnings):
    if not os.path.isfile(result_path):
        errors.append({
            "code": "MISSING_RESULT_JSON",
            "message": f"Final Harbor deliverable result.json not found: {result_path}",
        })
        return {"present": False}

    try:
        res = load_json(result_path)
    except Exception as e:
        errors.append({
            "code": "INVALID_RESULT_JSON",
            "message": f"Failed to parse result.json: {e}",
        })
        return {"present": False}

    # 1. Verbatim case_id check
    expected_cid = brief.get("case_id", "")
    actual_cid = res.get("case_id", "")
    if expected_cid and actual_cid != expected_cid:
        errors.append({
            "code": "CASE_ID_MISMATCH",
            "expected": expected_cid,
            "actual": actual_cid,
            "message": f"result.json case_id '{actual_cid}' does not match /input/case.json case_id '{expected_cid}' verbatim.",
        })

    # 2. All output_contract required fields check
    req_fields = brief.get("required_output_fields", [])
    missing_fields = []
    placeholder_fields = []
    for f in req_fields:
        if f not in res or res[f] is None or res[f] == "" or res[f] == [] or res[f] == {}:
            missing_fields.append(f)
        elif isinstance(res[f], str) and "[PARTIAL_CHECKPOINT" in res[f]:
            placeholder_fields.append(f)

    if missing_fields:
        errors.append({
            "code": "MISSING_OUTPUT_CONTRACT_FIELD",
            "fields": missing_fields,
            "message": f"result.json is missing required output_contract field(s): {missing_fields}.",
        })
    if placeholder_fields and (strict or str(res.get("status", "")).lower() == "completed"):
        errors.append({
            "code": "UNFINISHED_CHECKPOINT_PLACEHOLDER",
            "fields": placeholder_fields,
            "message": f"result.json still contains unfinished [PARTIAL_CHECKPOINT] placeholders in: {placeholder_fields}.",
        })

    # 3. Harbor mandatory honesty fields
    for hf in ("status", "sources", "uncertainty", "change_records"):
        if hf not in res or res[hf] in (None, "", [], {}):
            errors.append({
                "code": "MISSING_HARBOR_HONESTY_FIELD",
                "field": hf,
                "message": f"result.json must include non-empty Harbor runtime field '{hf}'.",
            })

    # 4. Sources integrity in result.json
    res_sources = res.get("sources")
    if isinstance(res_sources, list):
        for s in res_sources:
            if isinstance(s, dict) and s.get("paper_id") and s["paper_id"] not in maps["by_id"]:
                errors.append({
                    "code": "FABRICATED_RESULT_SOURCE",
                    "paper_id": s["paper_id"],
                    "message": f"result.json sources contains fabricated paper_id '{s['paper_id']}'.",
                })

    # 5. Forbid invented benchmark/platform scores
    forbidden_score_keys = {"benchmark_score", "whiteboard_score", "platform_score", "grader_score", "eval_score"}
    found_forbidden = sorted(forbidden_score_keys & set(res.keys()))
    if found_forbidden:
        errors.append({
            "code": "FABRICATED_BENCHMARK_SCORE",
            "fields": found_forbidden,
            "message": f"result.json must not invent platform benchmark score fields: {found_forbidden}.",
        })

    return {
        "present": True,
        "case_id_matched": (not expected_cid) or (actual_cid == expected_cid),
        "required_fields_checked": len(req_fields),
        "status_value": res.get("status"),
    }


def main():
    ap = argparse.ArgumentParser(
        description="Independent strict grounding, citation, attribution, evidence-depth, and output-contract verifier."
    )
    ap.add_argument("--index", required=True, help="Path to review_corpus_index.json.")
    ap.add_argument("--brief", required=True, help="Path to case_brief.json.")
    ap.add_argument("--draft", required=True, help="Path to literature_review.md.")
    ap.add_argument("--matrix", default="", help="Path to synthesis_matrix.json.")
    ap.add_argument("--result", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--taxonomy-audit", default="", help="Optional path to taxonomy_audit.json from Script 2.")
    ap.add_argument("--strict", action="store_true", help="Fail on any error OR strict warning.")
    ap.add_argument("--out", required=True, help="Output path for verification_report.json.")
    args = ap.parse_args()

    index_obj = load_json(args.index)
    brief = load_json(args.brief)
    papers = index_obj.get("papers", [])
    maps = build_corpus_maps(papers)

    errors = []
    warnings = []
    stats = defaultdict(int)

    if not os.path.isfile(args.draft):
        errors.append({"code": "MISSING_DRAFT_FILE", "message": f"Draft file not found: {args.draft}"})
        draft_text = ""
    else:
        with open(args.draft, "r", encoding="utf-8", errors="replace") as f:
            draft_text = f.read()

    # 1. References section + inline citations audit
    ref_num_map, unmatched_refs, body_text = parse_references_section(draft_text, papers)
    for ur in unmatched_refs:
        errors.append({
            "code": "FABRICATED_REFERENCE_ENTRY",
            "entry": ur["entry"],
            "message": f"References entry does not match any canonical paper in review_corpus_index.json: '{ur['entry']}'.",
        })

    units = split_sentences_and_rows(body_text)
    all_resolved_pids = set()
    for kind, line_no, txt in units:
        pids = audit_citations_in_unit(txt, line_no, maps, ref_num_map, errors, warnings, stats)
        all_resolved_pids.update(pids)

    # 2. Cross-paper metric attribution & evidence-depth honesty audit
    audit_metrics_and_depth(units, maps, ref_num_map, errors, warnings, stats)

    # 3. Synthesis matrix audit
    matrix_summary = audit_synthesis_matrix(args.matrix, maps, errors, warnings)

    # 4. Result JSON & output_contract audit
    result_summary = audit_result_json(args.result, brief, maps, args.strict, errors, warnings)

    # 5. Integrate taxonomy_audit.json if provided
    taxonomy_integrated = False
    if args.taxonomy_audit and os.path.isfile(args.taxonomy_audit):
        tax = load_json(args.taxonomy_audit)
        taxonomy_integrated = True
        for te in tax.get("errors") or []:
            errors.append({
                "code": f"TAXONOMY::{te.get('code', 'ERROR')}",
                "message": te.get("message", ""),
            })
        for tw in tax.get("warnings") or []:
            warnings.append({
                "code": f"TAXONOMY::{tw.get('code', 'WARNING')}",
                "message": tw.get("message", ""),
            })

    verdict = "PASS" if (not errors and (not args.strict or not warnings)) else "FAIL"
    report = {
        "schema_version": "1.0",
        "generated_at": utc_now_iso(),
        "case_id": brief.get("case_id", ""),
        "strict_mode": bool(args.strict),
        "verdict": verdict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "corpus_papers": len(papers),
            "unique_cited_papers": len(all_resolved_pids),
            "resolved_inline_citations": stats["resolved_citations"],
            "unverified_external_disclosed": stats["unverified_external_disclosed"],
            "checked_metrics": stats["checked_metrics"],
            "grounded_metrics": stats["grounded_metrics"],
            "taxonomy_audit_integrated": taxonomy_integrated,
            "matrix": matrix_summary,
            "result_json": result_summary,
        },
    }

    write_json(args.out, report)
    print(json.dumps({
        "verdict": verdict,
        "case_id": brief.get("case_id", ""),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "summary": report["summary"],
    }, ensure_ascii=False, indent=2))
    sys.exit(0 if verdict == "PASS" else 1)


if __name__ == "__main__":
    main()
