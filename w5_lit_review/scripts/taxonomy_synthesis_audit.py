#!/usr/bin/env python3
"""Script 2: Literature-review taxonomy scaffolder, early checkpointer, and anti-concatenation auditor.

Zero-dependency Python 3.8+ stdlib script.

Capabilities:
  1. --scaffold <review_plan.json>: Generate a structured prospective screening + taxonomic
     review plan starter from review_corpus_index.json and case_brief.json.
  2. --init-checkpoint <result.json>: Write or update an honest early-stage Harbor
     /app/output/result.json checkpoint preserving verbatim case_id and all output_contract fields.
  3. Full Audit Mode (--plan + --draft [+ --tex] [+ --matrix] --out <taxonomy_audit.json>):
     - Audits prospective screening protocol & per-paper inclusion/exclusion decisions
     - Audits >= 2 domain-grounded taxonomic themes (rejects generic boilerplate-only skeletons)
     - Detects paper-by-paper abstract concatenation (sequential single-paper lead-ins,
       low cross-paper synthesis density, verbatim abstract copy-paste)
     - Audits explicit Markdown comparison table & shared comparison dimensions
     - Audits Consensus vs Conflict/Controversy vs Evidence-Grounded Gap triad + Scope Boundaries
     - Audits corpus coverage rate & unexplained omissions
"""

import argparse
import datetime
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict

GENERIC_HEADING_TOKENS = {
    "background", "introduction", "related work", "method", "methods", "methodology",
    "challenges", "discussion", "conclusion", "conclusions", "future work", "references",
    "abstract", "overview", "summary", "limitations",
    "背景", "引言", "相关工作", "方法", "挑战", "讨论", "结论", "展望", "未来工作", "参考文献", "摘要", "概述", "总结", "局限性",
}

COMPARATIVE_DISCOURSE_RE = re.compile(
    r"(whereas|in contrast|compared with|compared to|unlike|outperforms?|while both|"
    r"similarly|conversely|on the other hand|diverges? from|contradicts?|trade-off|"
    r"across studies|consistent with|differs? from|"
    r"相比|与之相反|不同于|相比之下|共同之处|另一方面|均表明|分歧在于|权衡|优于|劣于)",
    re.IGNORECASE,
)

SINGLE_PAPER_LEADIN_RE = re.compile(
    r"^(?:"
    r"[A-Z][A-Za-z\-']+(?:\s+(?:and|&)\s+[A-Z][A-Za-z\-']+|\s+et\s+al\.?)?\s*"
    r"(?:\(\d{4}[a-z]?\)(?:\s*\[[^\]]{1,24}\])?|\[\d+\]|\[P\d+\]|\\cite[pt]?\{[^}]+\})\s*"
    r"(?:propos(?:e|es|ed)|introduc(?:e|es|ed)|present(?:s|ed)?|develop(?:s|ed)?|"
    r"stud(?:y|ies|ied)|investigat(?:e|es|ed)|explor(?:e|es|ed)|design(?:s|ed)?|"
    r"evaluat(?:e|es|ed)|appl(?:y|ies|ied)|us(?:e|es|ed)|demonstrat(?:e|es|ed)|"
    r"show(?:s|ed|n)?|f(?:ind|inds|ound)|report(?:s|ed)?|buil(?:d|ds|t)|creat(?:e|es|ed)|"
    r"examin(?:e|es|ed)|analyz(?:e|es|ed)|focus(?:es|ed)?|conduct(?:s|ed)?|compar(?:e|es|ed)|"
    r"achiev(?:e|es|ed)|address(?:es|ed)?)|"
    r"(?:In\s+)?(?:\[(?:P?\d+|[A-Za-z0-9_\-]+)\]|\\cite[pt]?\{[^}]+\})\s*,?\s*"
    r"(?:the authors?|this paper|this study|they|it)\s+(?:propos|introduc|present|stud|evaluat|show|found|us|design|report|explor)|"
    r"(?:Paper|Study|Work)\s+(?:P?\d+|\[\d+\])\s+(?:propos|introduc|present|stud|evaluat|focus|us|report)|"
    r"[\u4e00-\u9fff]{2,4}等?\s*[（(]?\d{4}[）)]?\s*(?:\[[^\]]+\])?\s*(?:提出|设计|研究|构建|采用|开发|探讨|表明|发现|评估|分析)|"
    r"(?:文献|论文|研究)\s*\[?P?\d+\]?\s*(?:提出|设计|研究|构建|采用|开发|探讨|表明|发现)"
    r")",
    re.IGNORECASE,
)

CONSENSUS_RE = re.compile(
    r"(consensus|convergen|consistent(?:ly)?\s+(?:show|find|demonstrat|report|support)|"
    r"established\s+within|broad\s+agreement|shared\s+finding|converging\s+evidence|"
    r"共识|一致发现|一致结论|趋同|普遍表明|共同支持)",
    re.IGNORECASE,
)

CONFLICT_RE = re.compile(
    r"(conflict|contradict|controvers|disagree|diverg|tension|inconsisten|oppos(?:ing|ite)|"
    r"mixed\s+evidence|mixed\s+findings|trade-off|counter-?evidence|competing\s+findings|"
    r"分歧|冲突|争议|矛盾|相反结论|对立|不一致|反面证据|互斥)",
    re.IGNORECASE,
)

GAP_RE = re.compile(
    r"(evidence\s+gap|research\s+gap|open\s+question|future\s+direction|under-?explored|"
    r"missing\s+evidence|unanswered|untested|remaining\s+gap|not\s+yet\s+evaluated|"
    r"研究空白|证据缺口|未来方向|尚未解决|未验证|缺失证据|开放问题)",
    re.IGNORECASE,
)

BOUNDARY_RE = re.compile(
    r"(scope\s+(?:and\s+)?boundar|corpus\s+boundar|corpus\s+scope|bounded\s+to|"
    r"does\s+not\s+claim\s+global|not\s+claim\s+global|global\s+completeness|"
    r"\[ABSTRACT_ONLY_LIMITATION\]|\[METADATA_ONLY_LIMITATION\]|\[NOT_REPORTED\]|"
    r"inclusion\s+(?:and\s+)?exclusion|screening\s+protocol|temporal\s+(?:scope|window|coverage)|"
    r"语料范围|证据边界|范围与边界|纳排标准|纳入与排除|不声称全局|仅摘要|仅题录)",
    re.IGNORECASE,
)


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


def build_citation_matcher(papers):
    """Build lookup maps to recognize which canonical paper_ids are cited in a text span."""
    id_set = set()
    cite_key_to_pid = {}
    num_to_pid = {}
    surname_year_to_pids = defaultdict(set)

    for p in papers:
        pid = p["paper_id"]
        id_set.add(pid)
        num_to_pid[str(p["numeric_index"])] = pid
        for ck in p.get("cite_keys") or [p.get("cite_key", "")]:
            if ck:
                cite_key_to_pid[ck.lower()] = pid
        surname = (p.get("first_author_surname") or "").lower()
        year = p.get("year")
        if surname and year:
            surname_year_to_pids[(surname, str(year))].add(pid)
            # Handle hyphenated or multi-word surnames
            if "-" in surname:
                surname_year_to_pids[(surname.split("-")[0], str(year))].add(pid)

    return {
        "id_set": id_set,
        "cite_key_to_pid": cite_key_to_pid,
        "num_to_pid": num_to_pid,
        "surname_year_to_pids": surname_year_to_pids,
        "papers_by_id": {p["paper_id"]: p for p in papers},
    }


def extract_cited_paper_ids(text, matcher, ref_num_map=None):
    """Return set of canonical paper_ids cited inside a text block."""
    found = set()
    if not text:
        return found

    num_map = ref_num_map if ref_num_map else matcher["num_to_pid"]

    # 1. Explicit [P01], [P01, P02], (P01)
    for m in re.finditer(r"\b(P\d{2,3})\b", text):
        if m.group(1) in matcher["id_set"]:
            found.add(m.group(1))

    # 2. Bracketed citations: [1], [1, 2], [1-3], [smith2023], [smith2023; lee2024]
    for m in re.finditer(r"\[([^\[\]\n]{1,120})\]", text):
        inner = m.group(1).strip()
        # Ignore honesty tags like [NOT_REPORTED]
        if re.fullmatch(r"[A-Z0-9_]+", inner) and "_" in inner:
            continue
        # Numeric ranges or comma-separated lists
        if re.fullmatch(r"[\d,\s\-–]+", inner):
            for part in re.split(r"[,;]", inner):
                part = part.strip()
                rm = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)", part)
                if rm:
                    a, b = int(rm.group(1)), int(rm.group(2))
                    if 0 < a <= b <= a + 30:
                        for k in range(a, b + 1):
                            if str(k) in num_map:
                                found.add(num_map[str(k)])
                elif part in num_map:
                    found.add(num_map[part])
        else:
            for part in re.split(r"[,;]", inner):
                tok = part.strip().lower()
                if tok in matcher["cite_key_to_pid"]:
                    found.add(matcher["cite_key_to_pid"][tok])

    # 3. LaTeX \cite{key1, key2}
    for m in re.finditer(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}", text):
        for part in m.group(1).split(","):
            tok = part.strip().lower()
            if tok in matcher["cite_key_to_pid"]:
                found.add(matcher["cite_key_to_pid"][tok])

    # 4. Author-year citations (English & Chinese)
    # Match narrative "Smith et al. (2023)" or parenthetical "(Smith et al., 2023; Lee & Park, 2022)"
    for (surname, yr), pids in matcher["surname_year_to_pids"].items():
        if not surname:
            continue
        is_cjk = bool(re.search(r"[\u4e00-\u9fff]", surname))
        if is_cjk:
            pat = re.compile(rf"{re.escape(surname)}[^。！？\n]{{0,12}}{re.escape(yr)}")
        else:
            pat = re.compile(
                rf"\b{re.escape(surname)}(?:\s+(?:and|&)\s+[A-Za-z\-']+|\s+et\s+al\.?)?\s*[,(\[]?\s*{re.escape(yr)}\b",
                re.IGNORECASE,
            )
        if pat.search(text):
            found.update(pids)

    return found


def parse_references_number_map(draft_text, papers):
    """If draft has a numbered References section, map reference [N] to canonical paper_id."""
    ref_map = {}
    m_ref = re.search(
        r"(?:^|\n)#{1,3}\s*(?:(?:\d+(?:\.\d+)*\.?|[一二三四五六七八九十]+[、.．])\s*)?(?:references|bibliography|参考文献)\b.*$",
        draft_text, re.IGNORECASE | re.MULTILINE,
    )
    if not m_ref:
        return ref_map
    ref_block = draft_text[m_ref.start():]
    for line in ref_block.splitlines():
        m = re.match(r"^\s*(?:\[(\d+)\]|(\d+)\.)\s+(.+)$", line)
        if not m:
            continue
        num = m.group(1) or m.group(2)
        body = m.group(3)
        body_low = body.lower()
        # Match by paper_id, cite_key, DOI, or title substring
        matched_pid = None
        for p in papers:
            if p["paper_id"] in body:
                matched_pid = p["paper_id"]
                break
            if p.get("doi") and p["doi"].lower() in body_low:
                matched_pid = p["paper_id"]
                break
            nt = p.get("normalized_title", "")
            if nt and len(nt) >= 15 and nt[:35] in re.sub(r"[^\w\u4e00-\u9fff]+", " ", body_low):
                matched_pid = p["paper_id"]
                break
            sn = (p.get("first_author_surname") or "").lower()
            yr = str(p.get("year") or "")
            if sn and yr and sn in body_low and yr in body_low:
                matched_pid = p["paper_id"]
                break
        if matched_pid:
            ref_map[num] = matched_pid
    return ref_map


def split_markdown_sections_and_paragraphs(md_text):
    """Split markdown into headings, tables, and analytical body paragraphs (excluding references)."""
    # Cut off references section for body analysis
    m_ref = re.search(
        r"(?:^|\n)#{1,3}\s*(?:(?:\d+(?:\.\d+)*\.?|[一二三四五六七八九十]+[、.．])\s*)?(?:references|bibliography|参考文献)\b",
        md_text, re.IGNORECASE,
    )
    body_text = md_text[:m_ref.start()] if m_ref else md_text

    headings = []
    tables = []
    paragraphs = []

    lines = body_text.splitlines()
    in_code = False
    i = 0
    n = len(lines)
    cur_heading = "root"
    cur_para = []
    cur_para_start = 1

    def flush_para():
        nonlocal cur_para
        if cur_para:
            joined = clean_ws(" ".join(cur_para))
            if len(joined) >= 40:
                paragraphs.append({
                    "section": cur_heading,
                    "start_line": cur_para_start,
                    "text": joined,
                })
            cur_para = []

    while i < n:
        ln = lines[i]
        stripped = ln.strip()
        if stripped.startswith("```"):
            flush_para()
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue

        # Heading
        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            flush_para()
            cur_heading = clean_ws(hm.group(2))
            headings.append({"level": len(hm.group(1)), "title": cur_heading, "line": i + 1})
            i += 1
            continue

        # Markdown table detection
        if "|" in stripped and i + 1 < n and re.match(r"^\s*\|?[\s:\-]+\|[\s:\-|]+\|?\s*$", lines[i + 1]):
            flush_para()
            header_cells = [c.strip() for c in stripped.strip("|").split("|")]
            t_rows = []
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                row_cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                t_rows.append(row_cells)
                j += 1
            tables.append({
                "section": cur_heading,
                "start_line": i + 1,
                "headers": header_cells,
                "col_count": len(header_cells),
                "row_count": len(t_rows),
                "rows": t_rows,
            })
            i = j
            continue

        # Blank line or horizontal rule or bullet list item
        if not stripped or re.fullmatch(r"[-*_]{3,}", stripped):
            flush_para()
            i += 1
            continue

        if re.match(r"^[-*+]\s+", stripped) or re.match(r"^\d+\.\s+", stripped):
            # Treat bullets as separate mini-blocks if substantial, or skip short list lines from lead-in streak
            flush_para()
            cleaned_bullet = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped)
            if len(cleaned_bullet) >= 60:
                paragraphs.append({
                    "section": cur_heading,
                    "start_line": i + 1,
                    "text": clean_ws(cleaned_bullet),
                    "is_bullet": True,
                })
            i += 1
            continue

        if not cur_para:
            cur_para_start = i + 1
        cur_para.append(stripped)
        i += 1

    flush_para()
    return headings, tables, paragraphs, body_text


def ngram_containment(para_text, abstract_text, n=5):
    """Compute fraction of paragraph n-grams contained in a single paper's abstract."""
    if not para_text or not abstract_text or len(abstract_text) < 80:
        return 0.0
    p_toks = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", para_text.lower())
    a_toks = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", abstract_text.lower())
    if len(p_toks) < n + 4 or len(a_toks) < n + 4:
        return 0.0
    p_ng = {tuple(p_toks[i:i + n]) for i in range(len(p_toks) - n + 1)}
    a_ng = {tuple(a_toks[i:i + n]) for i in range(len(a_toks) - n + 1)}
    if not p_ng:
        return 0.0
    return len(p_ng & a_ng) / len(p_ng)


# -------------------- Scaffold & Early Checkpoint Generators --------------------

def generate_review_plan_scaffold(index_obj, brief):
    papers = index_obj.get("papers", [])
    prof = index_obj.get("corpus_profile", {})

    # Seed candidate themes from corpus keywords / frequent title terms
    term_papers = defaultdict(list)
    stop_words = {
        "using", "based", "toward", "towards", "study", "analysis", "review", "survey",
        "method", "methods", "approach", "model", "models", "learning", "large", "language",
        "system", "systems", "framework", "evaluation", "empirical", "with", "from", "into",
        "over", "under", "through", "between", "paper", "research", "results",
    }
    for p in papers:
        terms = [k.lower() for k in p.get("keywords", []) if len(k) >= 3]
        if not terms:
            terms = [
                t for t in p.get("normalized_title", "").split()
                if len(t) >= 5 and t not in stop_words
            ][:4]
        for t in set(terms):
            term_papers[t].append(p["paper_id"])

    # Pick top 2-3 non-redundant theme seeds
    ranked_terms = sorted(term_papers.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    themes = []
    assigned = set()
    for term, pids in ranked_terms:
        if len(themes) >= 3:
            break
        if len(pids) >= 2 or len(papers) <= 3:
            themes.append({
                "theme_id": f"T{len(themes) + 1}",
                "title": f"Theme {len(themes) + 1}: {term.title()} Approaches (REPLACE WITH DOMAIN TAXONOMY)",
                "organizing_axis": "methodological_or_conceptual_axis",
                "paper_ids": pids,
                "boundary_note": "Specify what belongs inside vs outside this theme.",
            })
            assigned.update(pids)
    unassigned = [p["paper_id"] for p in papers if p["paper_id"] not in assigned]
    if len(themes) < 2 and papers:
        mid = max(1, len(papers) // 2)
        themes = [
            {
                "theme_id": "T1",
                "title": "Theme 1: Primary Methodological Paradigm (REPLACE WITH CORPUS-DERIVED LABEL)",
                "organizing_axis": "method_paradigm",
                "paper_ids": [p["paper_id"] for p in papers[:mid]],
                "boundary_note": "Refine after reading source texts.",
            },
            {
                "theme_id": "T2",
                "title": "Theme 2: Contrasting / Complementary Paradigm (REPLACE WITH CORPUS-DERIVED LABEL)",
                "organizing_axis": "method_paradigm",
                "paper_ids": [p["paper_id"] for p in papers[mid:]],
                "boundary_note": "Refine after reading source texts.",
            },
        ]
    elif unassigned and themes:
        themes.append({
            "theme_id": f"T{len(themes) + 1}",
            "title": "Theme: Additional / Boundary Evidence (REFINE)",
            "organizing_axis": "scope_or_evaluation_axis",
            "paper_ids": unassigned,
            "boundary_note": "Verify placement or exclusion against prospective screening criteria.",
        })

    screening_decisions = []
    for p in papers:
        depth = p["evidence_depth"]
        if depth == "unreadable":
            dec = "excluded"
            reason = "Unreadable source ([UNREADABLE_SOURCE]); cannot verify content."
        elif depth == "metadata_only":
            dec = "included_with_caveat"
            reason = "Metadata-only record ([METADATA_ONLY_LIMITATION]); bibliographic mapping only."
        elif depth == "abstract_only":
            dec = "included_with_caveat"
            reason = "Abstract-only record ([ABSTRACT_ONLY_LIMITATION]); claims restricted to abstract."
        else:
            dec = "included"
            reason = "Full text available; directly relevant to research question."
        screening_decisions.append({
            "paper_id": p["paper_id"],
            "cite_key": p["cite_key"],
            "decision": dec,
            "evidence_depth": depth,
            "reason": reason,
            "primary_locator": p["primary_locator"],
        })

    return {
        "schema_version": "1.0",
        "generated_at": utc_now_iso(),
        "case_id": brief.get("case_id", ""),
        "screening_protocol": {
            "research_question": brief.get("research_question", ""),
            "inclusion_criteria": brief.get("constraints", {}).get("inclusion_criteria") or [
                "Addresses the domain research question defined in task.md / case.json.",
                "Present in /input/ with verifiable source locator.",
            ],
            "exclusion_criteria": brief.get("constraints", {}).get("exclusion_criteria") or [
                "Duplicate record merged during corpus intake.",
                "Unreadable/corrupt source yielding no extractable text.",
                "Out of scope relative to the research question.",
            ],
            "evidence_depth_policy": "full_text supports full synthesis; abstract_only requires [ABSTRACT_ONLY_LIMITATION]; metadata_only requires [METADATA_ONLY_LIMITATION] and prohibits experimental-detail inference.",
        },
        "screening_decisions": screening_decisions,
        "taxonomy_themes": themes,
        "comparison_dimensions": [
            "Study & Citation",
            "Method / Paradigm",
            "Dataset / Setting",
            "Key Quantitative / Qualitative Findings",
            "Evidence Depth & Limitations",
        ],
        "consensus_points": [],
        "conflict_and_tension_points": prof.get("potential_conflict_candidates", []),
        "evidence_gaps_and_future_directions": [],
        "corpus_scope_boundaries": prof.get("scope_boundaries", []),
    }


def write_early_checkpoint(checkpoint_path, index_obj, brief, plan_obj=None, draft_path=""):
    """Write an honest, contract-compliant Stage-2 partial checkpoint to result.json."""
    papers = index_obj.get("papers", [])
    prof = index_obj.get("corpus_profile", {})
    req_fields = brief.get("required_output_fields", [])

    sources = [
        {
            "paper_id": p["paper_id"],
            "cite_key": p["cite_key"],
            "title": p["title"],
            "year": p["year"],
            "evidence_depth": p["evidence_depth"],
            "primary_locator": p["primary_locator"],
            "evidence_limitation_tag": p.get("evidence_limitation_tag"),
        }
        for p in papers
    ]

    uncertainty = {
        "corpus_scope_boundaries": prof.get("scope_boundaries", []),
        "evidence_depth_counts": prof.get("evidence_depth_counts", {}),
        "unresolved_or_partial_items": [
            "Early Stage-2 checkpoint prior to final verified literature review synthesis."
            if not (draft_path and os.path.isfile(draft_path))
            else "Draft present; pending final Stage-4 review_grounding_verify.py PASS."
        ],
        "conflicts_identified": (plan_obj or {}).get("conflict_and_tension_points", prof.get("potential_conflict_candidates", [])),
    }

    result = {
        "case_id": brief.get("case_id", ""),
        "status": "partial_checkpoint",
        "generated_at": utc_now_iso(),
        "research_question": brief.get("research_question", ""),
        "corpus_summary": {
            "raw_record_count": prof.get("raw_record_count", 0),
            "unique_paper_count": prof.get("unique_paper_count", 0),
            "duplicate_merge_count": prof.get("duplicate_merge_count", 0),
            "evidence_depth_counts": prof.get("evidence_depth_counts", {}),
            "temporal_span": prof.get("temporal_span", {}),
        },
        "screening_protocol": (plan_obj or {}).get("screening_protocol", {}),
        "screening_decisions": (plan_obj or {}).get("screening_decisions", []),
        "taxonomy_themes": (plan_obj or {}).get("taxonomy_themes", []),
        "sources": sources,
        "uncertainty": uncertainty,
        "change_records": [
            {
                "stage": "stage_2_checkpoint",
                "timestamp": utc_now_iso(),
                "summary": "Initialized early verifiable Harbor result checkpoint from corpus intake and taxonomic plan.",
            }
        ],
    }

    # Ensure every required output_contract key exists honestly
    draft_excerpt = ""
    if draft_path and os.path.isfile(draft_path):
        with open(draft_path, "r", encoding="utf-8", errors="replace") as f:
            draft_excerpt = f.read()

    for field in req_fields:
        if field in result:
            continue
        low = field.lower()
        if any(k in low for k in ("review", "draft", "report", "synthesis_text", "markdown", "narrative")):
            result[field] = draft_excerpt if draft_excerpt else "[PARTIAL_CHECKPOINT: Literature review synthesis in progress]"
        elif any(k in low for k in ("matrix", "evidence_table", "evidence")):
            result[field] = sources
        elif any(k in low for k in ("screen", "filter", "prisma")):
            result[field] = result["screening_decisions"]
        elif any(k in low for k in ("theme", "taxonom")):
            result[field] = result["taxonomy_themes"]
        elif any(k in low for k in ("gap", "conflict", "limit", "uncertain")):
            result[field] = uncertainty
        else:
            result[field] = "[PARTIAL_CHECKPOINT: Pending final stage completion]"

    write_json(checkpoint_path, result)
    return result


# -------------------- Audit Engine --------------------

def run_audit(index_obj, brief, plan_obj, draft_text, tex_text="", matrix_obj=None):
    errors = []
    warnings = []
    metrics = {}

    papers = index_obj.get("papers", [])
    prof = index_obj.get("corpus_profile", {})
    all_pids = [p["paper_id"] for p in papers]
    matcher = build_citation_matcher(papers)
    ref_num_map = parse_references_number_map(draft_text, papers)

    # 1. Screening Protocol & Decisions Audit
    excluded_pids = set()
    included_pids = set()
    if plan_obj:
        proto = plan_obj.get("screening_protocol") or {}
        if not proto.get("inclusion_criteria") or not proto.get("exclusion_criteria"):
            errors.append({
                "code": "MISSING_SCREENING_PROTOCOL",
                "message": "review_plan.json must specify non-empty inclusion_criteria and exclusion_criteria.",
            })
        decs = plan_obj.get("screening_decisions") or []
        seen_dec_pids = set()
        for d in decs:
            pid = d.get("paper_id")
            if not pid:
                continue
            seen_dec_pids.add(pid)
            status = str(d.get("decision", "")).lower()
            reason = clean_ws(d.get("reason", ""))
            if not reason:
                warnings.append({
                    "code": "EMPTY_SCREENING_REASON",
                    "paper_id": pid,
                    "message": f"Screening decision for {pid} lacks an explicit reason.",
                })
            if status in {"excluded", "duplicate_merged"}:
                excluded_pids.add(pid)
            else:
                included_pids.add(pid)
        missing_screened = [pid for pid in all_pids if pid not in seen_dec_pids]
        if missing_screened:
            warnings.append({
                "code": "UNSCREENED_CORPUS_PAPERS",
                "paper_ids": missing_screened,
                "message": f"{len(missing_screened)} corpus paper(s) lack entries in screening_decisions: {missing_screened}.",
            })
            included_pids.update(missing_screened)
    else:
        included_pids = set(all_pids)
        warnings.append({
            "code": "MISSING_REVIEW_PLAN",
            "message": "No review_plan.json supplied; prospective screening and taxonomy plan checks degraded.",
        })

    # 2. Parse draft structure
    headings, tables, paragraphs, body_text = split_markdown_sections_and_paragraphs(draft_text)
    metrics["heading_count"] = len(headings)
    metrics["table_count"] = len(tables)
    metrics["analytical_paragraph_count"] = len(paragraphs)

    # 3. Taxonomic Organization Audit
    themes = (plan_obj or {}).get("taxonomy_themes") or []
    metrics["planned_theme_count"] = len(themes)
    if len(included_pids) >= 2 and plan_obj and len(themes) < 2:
        errors.append({
            "code": "INSUFFICIENT_TAXONOMIC_THEMES",
            "message": f"Expected >= 2 coherent taxonomic themes for {len(included_pids)} included papers, found {len(themes)}.",
        })
    if len(included_pids) >= 4 and themes:
        singleton_themes = [t for t in themes if len(t.get("paper_ids") or []) <= 1]
        if len(singleton_themes) == len(themes):
            errors.append({
                "code": "SINGLETON_PAPER_PER_THEME_TAXONOMY",
                "message": "All planned themes contain <= 1 paper; organize themes across shared conceptual/methodological axes rather than 1-paper-per-theme.",
            })

    # Check domain-specific vs generic-only headings in draft
    sub_headings = [h["title"] for h in headings if h["level"] >= 2]
    non_generic_headings = []
    for ht in sub_headings:
        cleaned_h = re.sub(r"^[\d.\s]+", "", ht).strip().lower()
        # Check if heading contains domain terms beyond pure generic labels
        if cleaned_h not in GENERIC_HEADING_TOKENS and not any(cleaned_h == g for g in GENERIC_HEADING_TOKENS):
            non_generic_headings.append(ht)
    metrics["non_generic_heading_count"] = len(non_generic_headings)
    if len(included_pids) >= 3 and len(non_generic_headings) < 2:
        warnings.append({
            "code": "GENERIC_BOILERPLATE_HEADINGS",
            "message": "Draft headings appear overly generic (e.g., Background/Methods/Challenges); use corpus-derived thematic headings.",
        })

    # 4. Anti-Concatenation Audit (Sequential Paper-by-Paper Abstract Stitching)
    para_reports = []
    consec_leadins = 0
    max_consec_leadins = 0
    leadin_count = 0
    multi_paper_paras = 0
    single_paper_paras = 0
    abstract_copy_hits = []
    comparative_para_count = 0

    for idx_p, para in enumerate(paragraphs):
        txt = para["text"]
        # Skip scope/screening/protocol/metadata paragraphs from narrative concatenation denominator
        sec_low = para["section"].lower()
        is_meta_sec = any(k in sec_low for k in ("scope", "screen", "protocol", "methodolog", "inclusion", "boundar", "范围", "筛选", "纳排"))

        cited = extract_cited_paper_ids(txt, matcher, ref_num_map=ref_num_map)
        is_leadin = bool(SINGLE_PAPER_LEADIN_RE.match(txt)) and len(cited) <= 1
        has_comp = bool(COMPARATIVE_DISCOURSE_RE.search(txt))
        if has_comp:
            comparative_para_count += 1

        # Check verbatim abstract copy-paste
        max_abs_overlap = 0.0
        max_abs_pid = None
        for p in papers:
            if p.get("abstract"):
                ov = ngram_containment(txt, p["abstract"], n=5)
                if ov > max_abs_overlap:
                    max_abs_overlap = ov
                    max_abs_pid = p["paper_id"]
        if max_abs_overlap >= 0.55 and len(cited) <= 1:
            abstract_copy_hits.append({
                "line": para["start_line"],
                "paper_id": max_abs_pid,
                "five_gram_overlap": round(max_abs_overlap, 3),
            })

        if not is_meta_sec and cited:
            if len(cited) >= 2:
                multi_paper_paras += 1
                consec_leadins = 0
            else:
                single_paper_paras += 1
                if is_leadin:
                    leadin_count += 1
                    consec_leadins += 1
                    max_consec_leadins = max(max_consec_leadins, consec_leadins)
                else:
                    consec_leadins = 0
        else:
            consec_leadins = 0

        para_reports.append({
            "line": para["start_line"],
            "section": para["section"],
            "cited_papers": sorted(cited),
            "single_paper_leadin": is_leadin,
            "has_comparative_discourse": has_comp,
            "max_abstract_5gram_overlap": round(max_abs_overlap, 3),
        })

    cited_para_total = multi_paper_paras + single_paper_paras
    multi_paper_ratio = (multi_paper_paras / cited_para_total) if cited_para_total else 0.0
    metrics["cited_analytical_paragraphs"] = cited_para_total
    metrics["multi_paper_paragraphs"] = multi_paper_paras
    metrics["single_paper_paragraphs"] = single_paper_paras
    metrics["multi_paper_paragraph_ratio"] = round(multi_paper_ratio, 3)
    metrics["single_paper_leadin_count"] = leadin_count
    metrics["max_consecutive_single_paper_leadins"] = max_consec_leadins
    metrics["comparative_discourse_paragraphs"] = comparative_para_count
    metrics["abstract_copy_hits"] = abstract_copy_hits

    if max_consec_leadins >= 3 or (cited_para_total >= 4 and leadin_count >= 3 and multi_paper_ratio < 0.25):
        errors.append({
            "code": "SEQUENTIAL_ABSTRACT_CONCATENATION",
            "message": (
                f"Detected sequential paper-by-paper abstract concatenation "
                f"(max_consecutive_single_paper_leadins={max_consec_leadins}, "
                f"single_paper_leadins={leadin_count}, multi_paper_paragraph_ratio={multi_paper_ratio:.2f}). "
                f"Rewrite paragraphs to synthesize and compare >=2 studies along conceptual/methodological axes."
            ),
        })
    elif len(abstract_copy_hits) >= 2:
        errors.append({
            "code": "ABSTRACT_CONCATENATION_COPY",
            "message": f"Detected {len(abstract_copy_hits)} single-paper paragraph(s) with >=55% 5-gram overlap against raw abstracts.",
            "details": abstract_copy_hits,
        })
    elif len(included_pids) >= 3 and cited_para_total >= 3 and multi_paper_ratio < 0.30:
        warnings.append({
            "code": "LOW_CROSS_PAPER_SYNTHESIS_DENSITY",
            "message": f"Only {multi_paper_paras}/{cited_para_total} ({multi_paper_ratio:.0%}) cited analytical paragraphs synthesize >=2 papers.",
        })

    if len(included_pids) >= 3 and comparative_para_count < 2:
        warnings.append({
            "code": "LOW_COMPARATIVE_DISCOURSE",
            "message": "Few explicit cross-study comparison statements detected; strengthen explicit contrasts across shared dimensions.",
        })

    # 5. Explicit Comparison Matrix Audit
    best_table = None
    for t in tables:
        if t["col_count"] >= 4 and t["row_count"] >= 2:
            if best_table is None or (t["row_count"], t["col_count"]) > (best_table["row_count"], best_table["col_count"]):
                best_table = t

    metrics["has_comparison_table"] = best_table is not None
    if len(included_pids) >= 2:
        if best_table is None:
            errors.append({
                "code": "MISSING_COMPARISON_MATRIX",
                "message": "Draft literature review must include an explicit Markdown comparison matrix with >= 4 columns (Study + >=3 shared dimensions) and >= 2 study rows.",
            })
        else:
            min_rows = max(2, math.ceil(0.6 * len(included_pids)))
            metrics["comparison_table_cols"] = best_table["col_count"]
            metrics["comparison_table_rows"] = best_table["row_count"]
            if best_table["row_count"] < min_rows:
                warnings.append({
                    "code": "INCOMPLETE_COMPARISON_MATRIX",
                    "message": f"Comparison table covers {best_table['row_count']} rows vs {len(included_pids)} included papers (recommended >= {min_rows}).",
                })

    if matrix_obj is not None:
        m_rows = matrix_obj.get("records") or matrix_obj.get("evidence_rows") or matrix_obj.get("matrix") or []
        metrics["json_matrix_rows"] = len(m_rows)
        if len(included_pids) >= 2 and len(m_rows) < len(included_pids):
            warnings.append({
                "code": "JSON_MATRIX_UNDERCOVERAGE",
                "message": f"synthesis_matrix.json has {len(m_rows)} rows for {len(included_pids)} included papers.",
            })

    # 6. Consensus - Conflict - Open Gap Triad & Corpus Scope Boundary Audit
    has_consensus = bool(CONSENSUS_RE.search(body_text))
    has_conflict = bool(CONFLICT_RE.search(body_text))
    has_gap = bool(GAP_RE.search(body_text))
    has_boundary = bool(BOUNDARY_RE.search(body_text))

    metrics["triad_and_boundary"] = {
        "has_consensus": has_consensus,
        "has_conflict_or_tension": has_conflict,
        "has_evidence_gaps": has_gap,
        "has_scope_boundaries": has_boundary,
    }

    if not has_consensus:
        errors.append({
            "code": "MISSING_CONSENSUS_SYNTHESIS",
            "message": "Draft does not clearly distinguish corpus-supported consensus / convergent findings.",
        })
    if not has_conflict:
        errors.append({
            "code": "MISSING_CONFLICT_SYNTHESIS",
            "message": "Draft omits explicit synthesis of genuine conflicts, controversies, methodological tensions, or diverging results.",
        })
    if not has_gap:
        errors.append({
            "code": "MISSING_EVIDENCE_GAPS",
            "message": "Draft omits evidence-grounded open gaps and future research directions tied to corpus deficits.",
        })
    if not has_boundary:
        errors.append({
            "code": "MISSING_SCOPE_BOUNDARY_DISCLOSURE",
            "message": "Draft omits explicit corpus scope/boundary disclosure (time window, screening bounds, evidence-depth limits, non-claim of global completeness).",
        })

    # Verify gaps/limitations actually cite corpus evidence rather than generic clichés
    gap_paras = [p for p in para_reports if any(k in p["section"].lower() for k in ("gap", "future", "limit", "conflict", "空白", "缺口", "未来", "分歧", "局限"))]
    if gap_paras and not any(p["cited_papers"] for p in gap_paras) and len(included_pids) >= 2:
        warnings.append({
            "code": "UNCITED_GAP_OR_CONFLICT_SECTION",
            "message": "Gap/Conflict/Limitation sections contain no inline corpus citations; anchor every conflict and evidence gap to specific corpus studies.",
        })

    # 7. Corpus Coverage Rate Check
    cited_in_body = extract_cited_paper_ids(body_text, matcher, ref_num_map=ref_num_map)
    if tex_text:
        cited_in_body |= extract_cited_paper_ids(tex_text, matcher, ref_num_map=ref_num_map)

    cited_included = sorted(cited_in_body & included_pids)
    omitted_included = sorted(included_pids - cited_in_body)
    cited_excluded = sorted(cited_in_body & excluded_pids)

    coverage_rate = (len(cited_included) / len(included_pids)) if included_pids else 1.0
    omission_rate = (len(omitted_included) / len(all_pids)) if all_pids else 0.0

    metrics["corpus_coverage"] = {
        "total_canonical_papers": len(all_pids),
        "included_papers": len(included_pids),
        "excluded_papers": len(excluded_pids),
        "cited_included_count": len(cited_included),
        "omitted_included_papers": omitted_included,
        "included_coverage_rate": round(coverage_rate, 3),
        "unexplained_omission_rate": round(omission_rate, 3),
    }

    if omitted_included:
        if omission_rate >= 0.40 or len(omitted_included) >= 2:
            errors.append({
                "code": "UNEXPLAINED_CORPUS_OMISSION",
                "paper_ids": omitted_included,
                "message": (
                    f"{len(omitted_included)}/{len(all_pids)} ({omission_rate:.0%}) corpus papers are neither cited in the review "
                    f"nor excluded with rationale in screening_decisions: {omitted_included}."
                ),
            })
        else:
            warnings.append({
                "code": "PARTIAL_CORPUS_OMISSION",
                "paper_ids": omitted_included,
                "message": f"Included paper {omitted_included} is not cited in the review body.",
            })

    if cited_excluded:
        warnings.append({
            "code": "EXCLUDED_PAPER_CITED_IN_BODY",
            "paper_ids": cited_excluded,
            "message": f"Paper(s) marked excluded in screening_decisions appear cited in body text: {cited_excluded}. Clarify screening status.",
        })

    verdict = "PASS" if not errors else "FAIL"
    return {
        "schema_version": "1.0",
        "generated_at": utc_now_iso(),
        "case_id": brief.get("case_id", ""),
        "verdict": verdict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "metrics": metrics,
        "paragraph_synthesis_trace": para_reports[:80],
    }


def main():
    ap = argparse.ArgumentParser(
        description="Scaffold review plan, write early Harbor checkpoint, and audit taxonomic synthesis & anti-concatenation."
    )
    ap.add_argument("--index", required=True, help="Path to review_corpus_index.json.")
    ap.add_argument("--brief", required=True, help="Path to case_brief.json.")
    ap.add_argument("--scaffold", default="", help="Write starter review_plan.json to this path.")
    ap.add_argument("--init-checkpoint", default="", help="Write early Stage-2 Harbor checkpoint to result.json path.")
    ap.add_argument("--plan", default="", help="Path to review_plan.json to audit.")
    ap.add_argument("--draft", default="", help="Path to drafted literature_review.md to audit.")
    ap.add_argument("--tex", default="", help="Optional path to literature_review.tex.")
    ap.add_argument("--matrix", default="", help="Optional path to synthesis_matrix.json.")
    ap.add_argument("--out", default="", help="Output path for taxonomy_audit.json.")
    args = ap.parse_args()

    index_obj = load_json(args.index)
    brief = load_json(args.brief)
    plan_obj = None

    if args.scaffold:
        plan_obj = generate_review_plan_scaffold(index_obj, brief)
        write_json(args.scaffold, plan_obj)

    if args.plan and os.path.isfile(args.plan):
        plan_obj = load_json(args.plan)

    if args.init_checkpoint:
        write_early_checkpoint(args.init_checkpoint, index_obj, brief, plan_obj=plan_obj, draft_path=args.draft)

    if args.draft:
        if not os.path.isfile(args.draft):
            print(json.dumps({"verdict": "FAIL", "error": f"Draft file not found: {args.draft}"}))
            sys.exit(1)
        with open(args.draft, "r", encoding="utf-8", errors="replace") as f:
            draft_text = f.read()
        tex_text = ""
        if args.tex and os.path.isfile(args.tex):
            with open(args.tex, "r", encoding="utf-8", errors="replace") as f:
                tex_text = f.read()
        matrix_obj = load_json(args.matrix) if (args.matrix and os.path.isfile(args.matrix)) else None
        audit = run_audit(index_obj, brief, plan_obj, draft_text, tex_text=tex_text, matrix_obj=matrix_obj)
        if args.out:
            write_json(args.out, audit)
        print(json.dumps({
            "verdict": audit["verdict"],
            "error_count": audit["error_count"],
            "warning_count": audit["warning_count"],
            "errors": audit["errors"],
            "warnings": audit["warnings"],
            "metrics": audit["metrics"],
        }, ensure_ascii=False, indent=2))
        sys.exit(0 if audit["verdict"] == "PASS" else 1)

    # Scaffold/checkpoint-only mode succeeded
    print(json.dumps({
        "status": "ok",
        "case_id": brief.get("case_id", ""),
        "scaffold_written": os.path.abspath(args.scaffold) if args.scaffold else None,
        "checkpoint_written": os.path.abspath(args.init_checkpoint) if args.init_checkpoint else None,
    }, ensure_ascii=False, indent=2))
    sys.exit(0)


if __name__ == "__main__":
    main()
