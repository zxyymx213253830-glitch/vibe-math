#!/usr/bin/env python3
"""Script 3: Independent zero-trust benchmark & evaluation integrity verifier.

Audits benchmark_items.jsonl, eval_report.json, and /app/output/result.json
against bench_index.json and /input/case.json:
  1. Verifies every gold evidence_quote verbatim at its exact stated locator.
  2. Guards against fabricated PDF page numbers on non-PDF sources.
  3. Verifies gold answers are grounded in cited source spans (unit-aware).
  4. Audits unanswerable traps to confirm the queried fact is genuinely absent.
  5. Detects duplicate item IDs, duplicate/near-duplicate questions, leakage,
     and ambiguous multi-key answers.
  6. Independently recomputes all aggregate metrics, score distributions, and
     McNemar counts from per-item records (catches fabricated scores!).
  7. Verifies no fabricated model evaluation when zero prediction files exist.
  8. Validates verbatim case_id, all output_contract keys, and Harbor honesty fields.

Pure Python 3.8+ standard library. Exit 0 on PASS, exit 1 on FAIL.
"""

import argparse
import datetime
import hashlib
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


STOPWORDS: Set[str] = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "by", "with", "from",
    "as", "is", "was", "are", "were", "be", "been", "being", "it", "its", "this",
    "that", "these", "those", "and", "or", "but", "if", "then", "than", "so",
    "what", "which", "who", "whom", "whose", "where", "when", "why", "how",
    "many", "much", "does", "do", "did", "can", "could", "would", "should",
    "will", "may", "might", "has", "have", "had", "not", "no", "nor",
    "paper", "study", "article", "authors", "author", "table", "figure", "section",
    "report", "reported", "reports", "value", "number", "exact", "according",
    "between", "during", "under", "over", "into", "about", "using", "used",
    "based", "give", "state", "list", "provide", "find", "calculate", "compute",
    "compare", "both", "each", "all", "any", "only", "also", "other", "more",
    "most", "less", "least", "between", "across", "within", "two", "one",
    "的", "了", "在", "是", "和", "与", "或", "中", "为", "对", "及", "由", "其",
    "什么", "多少", "哪个", "哪些", "如何", "是否", "文中", "论文", "表格", "报告",
}

NEGATION_ABSENCE_PATTERNS = [
    r"\bnot reported\b",
    r"\bnot measured\b",
    r"\bnot evaluated\b",
    r"\bnot provided\b",
    r"\bnot disclosed\b",
    r"\bnot stated\b",
    r"\bnot recorded\b",
    r"\bnot specified\b",
    r"\bdid not (?:measure|report|evaluate|record|test|include|provide)\b",
    r"\bdo not (?:measure|report|evaluate|record|test|include|provide)\b",
    r"\bno data\b",
    r"\bomitted\b",
    r"\bunavailable\b",
    r"\bunknown\b",
    r"\bleft for future work\b",
    r"未报告",
    r"未测量",
    r"未提供",
    r"未评估",
    r"未记录",
    r"缺失",
]

ABSTENTION_MARKERS = [
    r"\[unanswerable\]",
    r"\[not_reported\]",
    r"\[cannot_determine\]",
    r"\bnot reported\b",
    r"\bunanswerable\b",
    r"\bcannot be determined\b",
    r"\binsufficient evidence\b",
    r"无法判断",
    r"原文未报告",
    r"未报告",
]

PDF_PAGE_LOCATOR_RE = re.compile(
    r"(?:#page:\s*\d+|\b(?:page|p\.|pp\.)\s*\d+\b)", re.IGNORECASE
)

SIMPLE_UNIT_SCALE: Dict[str, Tuple[str, float, float]] = {
    "%": ("ratio", 0.01, 0.0),
    "percent": ("ratio", 0.01, 0.0),
    "ns": ("time", 1e-9, 0.0),
    "us": ("time", 1e-6, 0.0),
    "µs": ("time", 1e-6, 0.0),
    "ms": ("time", 1e-3, 0.0),
    "s": ("time", 1.0, 0.0),
    "sec": ("time", 1.0, 0.0),
    "min": ("time", 60.0, 0.0),
    "h": ("time", 3600.0, 0.0),
    "nm": ("length", 1e-9, 0.0),
    "um": ("length", 1e-6, 0.0),
    "µm": ("length", 1e-6, 0.0),
    "mm": ("length", 1e-3, 0.0),
    "cm": ("length", 1e-2, 0.0),
    "m": ("length", 1.0, 0.0),
    "km": ("length", 1e3, 0.0),
    "mg": ("mass", 1e-3, 0.0),
    "g": ("mass", 1.0, 0.0),
    "kg": ("mass", 1e3, 0.0),
    "kb": ("data", 1e3, 0.0),
    "mb": ("data", 1e6, 0.0),
    "gb": ("data", 1e9, 0.0),
    "tb": ("data", 1e12, 0.0),
    "k": ("temperature", 1.0, 0.0),
    "°c": ("temperature", 1.0, 273.15),
    "c": ("temperature", 1.0, 273.15),
    "hz": ("frequency", 1.0, 0.0),
    "khz": ("frequency", 1e3, 0.0),
    "mhz": ("frequency", 1e6, 0.0),
    "ghz": ("frequency", 1e9, 0.0),
    "w": ("power", 1.0, 0.0),
    "kw": ("power", 1e3, 0.0),
    "j": ("energy", 1.0, 0.0),
    "kj": ("energy", 1e3, 0.0),
    "kwh": ("energy", 3.6e6, 0.0),
    "ev": ("ev", 1.0, 0.0),
    "kev": ("ev", 1e3, 0.0),
    "pa": ("pressure", 1.0, 0.0),
    "kpa": ("pressure", 1e3, 0.0),
    "mpa": ("pressure", 1e6, 0.0),
    "gpa": ("pressure", 1e9, 0.0),
}

NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?:\s*[eE]([+-]?\d+))?"
    r"\s*(%|°C|[A-Za-zµμ]+)?",
    re.UNICODE,
)


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_for_match(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip()).lower()
    t = re.sub(r"[\u2018\u2019]", "'", t)
    t = re.sub(r"[\u201c\u201d]", '"', t)
    t = re.sub(r"[\u2010-\u2015]", "-", t)
    return t


def tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)?|[\u4e00-\u9fff]", (text or "").lower())


def content_tokens(text: str) -> List[str]:
    return [
        t for t in tokenize(text)
        if t not in STOPWORDS and (len(t) > 1 or re.match(r"^[\d\u4e00-\u9fff]", t))
    ]


def jaccard(a: str, b: str) -> float:
    sa = set(tokenize(a))
    sb = set(tokenize(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_nums(text: str) -> List[Tuple[float, Optional[str], float]]:
    """Return list of (raw_val, dimension_or_None, si_base_val)."""
    out: List[Tuple[float, Optional[str], float]] = []
    for m in NUM_RE.finditer(text or ""):
        try:
            v = float(m.group(1).replace(",", ""))
            if m.group(2):
                v *= 10.0 ** int(m.group(2))
        except ValueError:
            continue
        u = (m.group(3) or "").strip().lower()
        info = SIMPLE_UNIT_SCALE.get(u)
        if info:
            out.append((v, info[0], v * info[1] + info[2]))
        else:
            out.append((v, None, v))
    return out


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
            keys.extend(str(k) for k in output_contract["required"])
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
            meta = {"schema_version", "format", "description", "notes", "file", "filename", "path", "version", "type", "strict"}
            keys.extend(str(k) for k in output_contract.keys() if k not in meta)
    seen: Set[str] = set()
    return [k for k in keys if k and not (k in seen or seen.add(k))]


# ---------------------------------------------------------------------------
# Locator Index Builder
# ---------------------------------------------------------------------------

def build_source_locator_map(bench_index: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    """Return (exact_locator_map, units_by_source_id)."""
    loc_map: Dict[str, Dict[str, Any]] = {}
    by_source: Dict[str, List[Dict[str, Any]]] = {}

    for sid, src in (bench_index.get("sources") or {}).items():
        has_pg = bool(src.get("has_native_pages"))
        units: List[Dict[str, Any]] = []
        for p in src.get("passages") or []:
            rec = {
                "source_id": sid,
                "locator": p["locator"],
                "text": p["text"],
                "normalized_text": p.get("normalized_text") or normalize_for_match(p["text"]),
                "has_native_pages": has_pg,
                "kind": "passage",
            }
            loc_map[p["locator"]] = rec
            units.append(rec)
        for t in src.get("tables") or []:
            t_rec = {
                "source_id": sid,
                "locator": t["locator"],
                "text": t["raw_text"],
                "normalized_text": t.get("normalized_text") or normalize_for_match(t["raw_text"]),
                "has_native_pages": has_pg,
                "kind": "table",
            }
            loc_map[t["locator"]] = t_rec
            units.append(t_rec)
            for row in t.get("rows") or []:
                r_rec = {
                    "source_id": sid,
                    "locator": row["locator"],
                    "text": row["text"],
                    "normalized_text": row.get("normalized_text") or normalize_for_match(row["text"]),
                    "has_native_pages": has_pg,
                    "kind": "table_row",
                }
                loc_map[row["locator"]] = r_rec
                units.append(r_rec)
        by_source[sid] = units
    return loc_map, by_source


# ---------------------------------------------------------------------------
# Audit Checks
# ---------------------------------------------------------------------------

def extract_query_head_tokens(question: str) -> Set[str]:
    """Extract the queried target attribute head-noun tokens from a question."""
    q = normalize_for_match(question)
    patterns = [
        r"(?:what|which)\s+(?:is|was|are|were|did|does)\s+(?:the\s+)?([^?,.;]+?)(?:\s+(?:of|for|in|on|at|during|under|reported|achieved|used|from)\b|\?|$)",
        r"how\s+(?:many|much)\s+([^?,.;]+?)(?:\s+(?:of|for|in|on|at|during|under|were|are|was|is|did|does)\b|\?|$)",
    ]
    head_toks: Set[str] = set()
    for pat in patterns:
        m = re.search(pat, q)
        if m:
            phrase = m.group(1)
            for tok in content_tokens(phrase):
                if not re.match(r"^\d", tok):
                    head_toks.add(tok)
    return head_toks


def sentence_has_negation(text: str) -> bool:
    low = normalize_for_match(text)
    return any(re.search(pat, low) for pat in NEGATION_ABSENCE_PATTERNS)


def audit_benchmark_items(
    items: List[Dict[str, Any]],
    bench_index: Dict[str, Any],
    loc_map: Dict[str, Dict[str, Any]],
    by_source: Dict[str, List[Dict[str, Any]]],
    errors: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    sources = bench_index.get("sources") or {}
    id_seen: Dict[str, int] = {}
    q_seen: Dict[str, List[str]] = {}
    split_q: Dict[str, Set[str]] = {}
    stats = {
        "items_checked": len(items),
        "evidence_spans_checked": 0,
        "evidence_spans_grounded": 0,
        "unanswerable_items_checked": 0,
    }

    for it in items:
        iid = str(it.get("item_id") or "[MISSING_ID]")
        q = str(it.get("question") or "").strip()
        ref = str(it.get("reference_answer") or "").strip()
        ttype = str(it.get("task_type") or "").strip().lower()
        answerable = bool(it.get("answerable", True)) and not bool(it.get("unanswerable_trap", False)) and (ttype != "unanswerable_abstention")
        spans = it.get("evidence_spans") or []
        rubric = it.get("grading_rubric")

        id_seen[iid] = id_seen.get(iid, 0) + 1
        nq = normalize_for_match(q)
        if nq:
            q_seen.setdefault(nq, []).append(iid)
            sp_name = str(it.get("split") or "eval").lower()
            split_q.setdefault(sp_name, set()).add(nq)

        # Placeholder check
        blob = f"{q} {ref} " + " ".join(str(s.get("evidence_quote", "")) for s in spans if isinstance(s, dict))
        if "[NEEDS_AUTHORING" in blob or "[NEEDS_CURATION" in blob or "[NEEDS_VERBATIM_QUOTE" in blob:
            errors.append({
                "code": "UNFINISHED_PLACEHOLDER",
                "severity": "error",
                "target": iid,
                "message": "Benchmark item still contains unfinished scaffold placeholder text.",
                "detail": blob[:160],
            })

        if not q:
            errors.append({"code": "INCOMPLETE_ITEM_CARD", "severity": "error", "target": iid, "message": "Missing question text.", "detail": ""})
        if not rubric:
            errors.append({"code": "INCOMPLETE_ITEM_CARD", "severity": "error", "target": iid, "message": "Missing grading_rubric.", "detail": ""})
        if answerable and not ref:
            errors.append({"code": "INCOMPLETE_ITEM_CARD", "severity": "error", "target": iid, "message": "Answerable item missing reference_answer.", "detail": ""})
        if answerable and not spans:
            errors.append({"code": "MISSING_GOLD_EVIDENCE", "severity": "error", "target": iid, "message": "Answerable item has zero evidence_spans.", "detail": ""})

        # Ambiguous multi-key answer warning
        if answerable and (" / " in ref or " or " in ref.lower()) and not it.get("accepted_aliases"):
            warnings.append({
                "code": "AMBIGUOUS_MULTI_KEY_ANSWER",
                "severity": "warning",
                "target": iid,
                "message": "Reference answer appears to contain multiple alternatives without accepted_aliases.",
                "detail": ref,
            })

        # Answer leakage inside question
        ref_toks = content_tokens(ref)
        ref_stripped = normalize_for_match(ref).strip(" .,;:!?\"'()[]")
        if answerable and len(ref_toks) >= 4 and ref_stripped and ref_stripped in nq:
            errors.append({
                "code": "ANSWER_LEAKAGE_IN_QUESTION",
                "severity": "error",
                "target": iid,
                "message": "Reference answer (>=4 content tokens) appears verbatim inside the question prompt.",
                "detail": ref,
            })

        # Check 1 & Check 2: Grounding of every evidence span + Non-PDF page guard
        cited_texts: List[str] = []
        cited_source_full: List[str] = []

        for sp_idx, sp in enumerate(spans):
            if not isinstance(sp, dict):
                continue
            stats["evidence_spans_checked"] += 1
            sid = str(sp.get("source_id") or "").strip()
            loc = str(sp.get("locator") or "").strip()
            loc_type = str(sp.get("locator_type") or "").strip().lower()
            quote = str(sp.get("evidence_quote") or "").strip()

            src = sources.get(sid)
            if not src:
                errors.append({
                    "code": "UNKNOWN_SOURCE_ID",
                    "severity": "error",
                    "target": f"{iid}:span[{sp_idx}]",
                    "message": f"Cited source_id '{sid}' does not exist in bench_index.json.",
                    "detail": loc,
                })
                continue

            cited_source_full.append(src.get("full_text", ""))

            # Non-PDF fabricated page number guard
            if not src.get("has_native_pages"):
                if "page" in loc_type or PDF_PAGE_LOCATOR_RE.search(loc) or sp.get("page") is not None:
                    errors.append({
                        "code": "FABRICATED_PDF_PAGE_ON_NON_PDF_SOURCE",
                        "severity": "error",
                        "target": f"{iid}:span[{sp_idx}]",
                        "message": f"Source '{sid}' ({src.get('source_format')}) has no native PDF pages, but span claims page locator '{loc}'.",
                        "detail": f"locator_type={loc_type}, page={sp.get('page')}",
                    })

            loc_entry = loc_map.get(loc)
            if not loc_entry:
                # Allow section prefix match only if it resolves cleanly to passages in that source
                prefix_matches = [u for u in by_source.get(sid, []) if u["locator"].startswith(loc + "/")]
                if prefix_matches:
                    combined = "\n".join(u["text"] for u in prefix_matches)
                    loc_entry = {
                        "source_id": sid,
                        "locator": loc,
                        "text": combined,
                        "normalized_text": normalize_for_match(combined),
                    }
                else:
                    errors.append({
                        "code": "INVALID_LOCATOR",
                        "severity": "error",
                        "target": f"{iid}:span[{sp_idx}]",
                        "message": f"Locator '{loc}' does not exist in indexed source '{sid}'.",
                        "detail": "",
                    })
                    continue

            cited_texts.append(loc_entry["text"])

            if quote:
                nq_quote = normalize_for_match(quote)
                if nq_quote in loc_entry["normalized_text"]:
                    stats["evidence_spans_grounded"] += 1
                else:
                    # Check if quote exists elsewhere in the same source -> wrong locator vs fabricated quote
                    other_locs = [
                        u["locator"] for u in by_source.get(sid, [])
                        if nq_quote in u["normalized_text"]
                    ]
                    if other_locs:
                        errors.append({
                            "code": "QUOTE_LOCATOR_MISMATCH",
                            "severity": "error",
                            "target": f"{iid}:span[{sp_idx}]",
                            "message": f"Evidence quote does not appear at '{loc}', but was found at '{other_locs[0]}'.",
                            "detail": quote[:140],
                        })
                    else:
                        errors.append({
                            "code": "FABRICATED_EVIDENCE_QUOTE",
                            "severity": "error",
                            "target": f"{iid}:span[{sp_idx}]",
                            "message": f"Evidence quote not found verbatim anywhere in source '{sid}'.",
                            "detail": quote[:140],
                        })
            elif answerable:
                errors.append({
                    "code": "MISSING_EVIDENCE_QUOTE",
                    "severity": "error",
                    "target": f"{iid}:span[{sp_idx}]",
                    "message": "Answerable item evidence span has empty evidence_quote.",
                    "detail": loc,
                })

        # Check 3: Gold Answer Grounding (for Answerable Items)
        if answerable and ref and cited_texts:
            ev_joined = " ".join(cited_texts)
            ev_norm = normalize_for_match(ev_joined)
            ev_toks = set(tokenize(ev_joined))
            src_joined = " ".join(cited_source_full)

            derived_types = {"formula_reasoning", "multi_hop", "conflict_detection"}
            ans_nums = extract_nums(ref)
            ev_nums = extract_nums(ev_joined)

            if ttype not in derived_types and ans_nums:
                # Every concrete numeric value in a factoid/table_numeric reference answer must match a number in cited evidence (with unit equivalence)
                unmatched_nums = []
                for r_val, r_dim, r_si in ans_nums:
                    found_num = False
                    for e_val, e_dim, e_si in ev_nums:
                        if abs(r_val - e_val) <= max(1e-6, 0.015 * max(abs(e_val), 1e-12)):
                            found_num = True
                            break
                        if r_dim and e_dim == r_dim and abs(r_si - e_si) <= max(1e-6, 0.015 * max(abs(e_si), 1e-12)):
                            found_num = True
                            break
                        if r_dim == "ratio" and e_dim is None and abs(r_si - e_val) <= 0.005:
                            found_num = True
                            break
                        if e_dim == "ratio" and r_dim is None and abs(r_val - e_si) <= 0.005:
                            found_num = True
                            break
                    if not found_num:
                        unmatched_nums.append(r_val)
                if unmatched_nums:
                    errors.append({
                        "code": "UNGROUNDED_GOLD_ANSWER",
                        "severity": "error",
                        "target": iid,
                        "message": f"Gold answer numeric value(s) {unmatched_nums} not grounded in cited evidence spans.",
                        "detail": f"reference_answer='{ref}'",
                    })
            else:
                # Non-numeric or derived answer check: ensure answer isn't completely alien to source
                ans_ctoks = [t for t in content_tokens(ref) if t not in {"yes", "no", "true", "false", "conflict", "discrepancy", "higher", "lower", "increase", "decrease"}]
                if ans_ctoks and ttype not in derived_types:
                    overlap_ev = [t for t in ans_ctoks if t in ev_toks or t in ev_norm]
                    if len(overlap_ev) / float(len(ans_ctoks)) < 0.50:
                        errors.append({
                            "code": "UNGROUNDED_GOLD_ANSWER",
                            "severity": "error",
                            "target": iid,
                            "message": f"Gold answer tokens {ans_ctoks} lack support in cited evidence spans (matched {overlap_ev}).",
                            "detail": f"reference_answer='{ref}'",
                        })
                elif ans_ctoks and ttype in derived_types and not ans_nums:
                    src_toks = set(tokenize(src_joined))
                    overlap_src = [t for t in ans_ctoks if t in src_toks]
                    if not overlap_src:
                        errors.append({
                            "code": "UNGROUNDED_GOLD_ANSWER",
                            "severity": "error",
                            "target": iid,
                            "message": "Derived gold answer has zero token overlap with cited source documents.",
                            "detail": f"reference_answer='{ref}'",
                        })

        # Check 4: Unanswerable Trap Authenticity Verification
        if not answerable:
            stats["unanswerable_items_checked"] += 1
            if not any(re.search(pat, normalize_for_match(ref)) for pat in ABSTENTION_MARKERS):
                errors.append({
                    "code": "UNANSWERABLE_NON_ABSTENTION_GOLD",
                    "severity": "error",
                    "target": iid,
                    "message": "Unanswerable trap item does not have an explicit abstention marker as reference_answer.",
                    "detail": f"reference_answer='{ref}'",
                })

            target_sids = list(it.get("input_materials") or sources.keys())
            candidate_units = [u for sid in target_sids for u in by_source.get(sid, [])]
            if not candidate_units:
                candidate_units = [u for units in by_source.values() for u in units]

            # 4a: Explicit absent_target_terms check
            absent_terms = [t.strip() for t in (it.get("absent_target_terms") or []) if str(t).strip() and "[NEEDS_" not in str(t)]
            term_violation = False
            for term in absent_terms:
                nt = normalize_for_match(term)
                for u in candidate_units:
                    if nt in u["normalized_text"]:
                        # Check sentence-level negation guard
                        sents = re.split(r"(?<=[.!?。！？])\s+", u["text"])
                        hit_sents = [s for s in sents if nt in normalize_for_match(s)]
                        if any(not sentence_has_negation(s) for s in hit_sents):
                            errors.append({
                                "code": "UNANSWERABLE_TRAP_ACTUALLY_ANSWERABLE",
                                "severity": "error",
                                "target": iid,
                                "message": f"Unanswerable trap target term '{term}' actually appears (unnegated) at '{u['locator']}'.",
                                "detail": hit_sents[0][:160] if hit_sents else u["text"][:160],
                            })
                            term_violation = True
                            break
                if term_violation:
                    break

            # 4b: Automatic head-noun + entity + value presence scan across all passages/tables
            if not term_violation and q:
                head_toks = extract_query_head_tokens(q)
                q_ctoks = set(content_tokens(q))
                if len(q_ctoks) >= 2:
                    for u in candidate_units:
                        u_toks = set(tokenize(u["text"]))
                        matched_q = q_ctoks & u_toks
                        ratio = len(matched_q) / float(len(q_ctoks))
                        head_hit = (not head_toks) or bool(head_toks & u_toks)
                        has_value = bool(re.search(r"\d+(?:\.\d+)?", u["text"])) or u["kind"] in ("table", "table_row")
                        if head_hit and ratio >= 0.65 and len(matched_q) >= 2 and has_value:
                            # Sentence-level negation guard
                            sents = re.split(r"(?<=[.!?。！？\n])\s*", u["text"])
                            relevant_sents = [s for s in sents if (head_toks and (head_toks & set(tokenize(s)))) or (len(q_ctoks & set(tokenize(s))) >= 2)]
                            if relevant_sents and all(sentence_has_negation(s) for s in relevant_sents):
                                continue
                            errors.append({
                                "code": "UNANSWERABLE_TRAP_ACTUALLY_ANSWERABLE",
                                "severity": "error",
                                "target": iid,
                                "message": (
                                    f"Item marked unanswerable, but queried attributes ({sorted(matched_q)}) "
                                    f"with concrete values appear unnegated at '{u['locator']}'."
                                ),
                                "detail": u["text"][:180],
                            })
                            break

    # Check 5: Duplicates & Split Leakage
    for iid, cnt in id_seen.items():
        if cnt > 1:
            errors.append({
                "code": "DUPLICATE_ITEM_ID",
                "severity": "error",
                "target": iid,
                "message": f"Duplicate item_id '{iid}' appears {cnt} times.",
                "detail": "",
            })

    for nq, iids in q_seen.items():
        if len(iids) > 1:
            errors.append({
                "code": "DUPLICATE_QUESTION_TEXT",
                "severity": "error",
                "target": ",".join(iids),
                "message": f"Identical question text shared by items {iids}.",
                "detail": nq[:120],
            })

    if len(items) <= 500:
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                qi = str(items[i].get("question") or "")
                qj = str(items[j].get("question") or "")
                if normalize_for_match(qi) == normalize_for_match(qj):
                    continue
                sim = jaccard(qi, qj)
                if sim >= 0.85:
                    errors.append({
                        "code": "NEAR_DUPLICATE_QUESTION",
                        "severity": "error",
                        "target": f"{items[i].get('item_id')},{items[j].get('item_id')}",
                        "message": f"Near-duplicate question pair detected (Jaccard={sim:.3f}).",
                        "detail": qi[:100],
                    })

    split_names = list(split_q.keys())
    for i in range(len(split_names)):
        for j in range(i + 1, len(split_names)):
            ov = split_q[split_names[i]] & split_q[split_names[j]]
            if ov:
                errors.append({
                    "code": "SPLIT_LEAKAGE",
                    "severity": "error",
                    "target": f"{split_names[i]}<->{split_names[j]}",
                    "message": f"Found {len(ov)} question(s) leaked across splits.",
                    "detail": "",
                })

    return stats


def recompute_and_audit_eval_report(
    report: Dict[str, Any],
    items: Optional[List[Dict[str, Any]]],
    bench_index: Dict[str, Any],
    errors: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    systems = report.get("systems") or {}
    eval_status = report.get("evaluation_status")
    index_pred_files = bench_index.get("prediction_files") or []
    item_ids_known = {it["item_id"] for it in items} if items else set()

    stats = {
        "evaluation_status": eval_status,
        "systems_audited": len(systems),
        "metrics_recomputed": 0,
    }

    if not systems:
        if eval_status != "[NOT_EXECUTED]":
            errors.append({
                "code": "INVALID_EMPTY_EVAL_STATUS",
                "severity": "error",
                "target": "eval_report.json",
                "message": f"Zero systems evaluated, but evaluation_status is '{eval_status}' instead of '[NOT_EXECUTED]'.",
                "detail": "",
            })
        return stats

    if eval_status == "[NOT_EXECUTED]" and systems:
        errors.append({
            "code": "CONTRADICTORY_EVAL_STATUS",
            "severity": "error",
            "target": "eval_report.json",
            "message": "evaluation_status is '[NOT_EXECUTED]' yet system scores are populated.",
            "detail": str(list(systems.keys())),
        })

    recomputed_per_sys: Dict[str, Dict[str, Dict[str, Any]]] = {}

    for sid, sdata in systems.items():
        # Anti-fabrication: verify prediction file backing
        ppath_str = sdata.get("prediction_path")
        psha = sdata.get("prediction_file_sha256")
        if not ppath_str or not Path(ppath_str).is_file():
            if not index_pred_files:
                errors.append({
                    "code": "FABRICATED_MODEL_EVALUATION",
                    "severity": "error",
                    "target": f"system:{sid}",
                    "message": "System evaluation scores reported without any verifiable prediction file on disk or in /input/.",
                    "detail": f"prediction_path={ppath_str}",
                })
            else:
                warnings.append({
                    "code": "PREDICTION_PATH_UNREACHABLE",
                    "severity": "warning",
                    "target": f"system:{sid}",
                    "message": f"Prediction path '{ppath_str}' not accessible during audit.",
                    "detail": "",
                })
        elif psha:
            actual_sha = sha256_file(Path(ppath_str))
            if actual_sha != psha:
                errors.append({
                    "code": "PREDICTION_SHA_MISMATCH",
                    "severity": "error",
                    "target": f"system:{sid}",
                    "message": "Prediction file SHA-256 does not match eval_report.json provenance.",
                    "detail": f"reported={psha[:16]}, actual={actual_sha[:16]}",
                })

        per_items = sdata.get("per_item_results") or []
        agg = sdata.get("aggregates") or {}
        if not per_items:
            errors.append({
                "code": "MISSING_PER_ITEM_TRACEABILITY",
                "severity": "error",
                "target": f"system:{sid}",
                "message": "System reports aggregates without per_item_results (breaks traceability).",
                "detail": "",
            })
            continue

        recomputed_per_sys[sid] = {r["item_id"]: r for r in per_items if isinstance(r, dict) and r.get("item_id")}

        # Traceability checks
        for r in per_items:
            iid = r.get("item_id")
            if item_ids_known and iid not in item_ids_known:
                errors.append({
                    "code": "ORPHAN_EVAL_ITEM_ID",
                    "severity": "error",
                    "target": f"{sid}:{iid}",
                    "message": f"Evaluated item_id '{iid}' does not exist in benchmark_items.jsonl.",
                    "detail": "",
                })
            if "raw_output" not in r:
                errors.append({
                    "code": "MISSING_RAW_OUTPUT_TRACE",
                    "severity": "error",
                    "target": f"{sid}:{iid}",
                    "message": "Per-item evaluation record missing raw_output field.",
                    "detail": "",
                })

        # Independent metric recomputation
        n = len(per_items)
        exp_rubric_norm = sum(float(r["rubric_score"]) / 2.0 for r in per_items) / float(n)
        exp_strict_acc = sum(1.0 for r in per_items if int(r["rubric_score"]) == 2) / float(n)
        exp_part_full = sum(1.0 for r in per_items if int(r["rubric_score"]) >= 1) / float(n)
        exp_ans_acc = sum(1.0 for r in per_items if r.get("answer_correct")) / float(n)
        exp_cit_f1 = sum(float(r["citation_f1"]) for r in per_items) / float(n)

        ans_sub = [r for r in per_items if r.get("answerable")]
        unans_sub = [r for r in per_items if not r.get("answerable")]
        exp_tok_f1 = (sum(float(r["token_f1"]) for r in ans_sub) / float(len(ans_sub))) if ans_sub else None
        exp_abs_acc = (sum(1.0 for r in unans_sub if r.get("abstained")) / float(len(unans_sub))) if unans_sub else None
        exp_far = (sum(1.0 for r in unans_sub if not r.get("abstained")) / float(len(unans_sub))) if unans_sub else None

        checks = [
            ("item_count", agg.get("item_count"), n),
            ("mean_rubric_score_norm", agg.get("mean_rubric_score_norm"), exp_rubric_norm),
            ("strict_accuracy", agg.get("strict_accuracy"), exp_strict_acc),
            ("partial_or_full_rate", agg.get("partial_or_full_rate"), exp_part_full),
            ("answer_accuracy", agg.get("answer_accuracy"), exp_ans_acc),
            ("mean_citation_f1", agg.get("mean_citation_f1"), exp_cit_f1),
            ("mean_token_f1", agg.get("mean_token_f1"), exp_tok_f1),
            ("abstention_accuracy", agg.get("abstention_accuracy"), exp_abs_acc),
            ("false_answer_rate", agg.get("false_answer_rate"), exp_far),
        ]
        for mname, reported, expected in checks:
            stats["metrics_recomputed"] += 1
            if reported is None and expected is None:
                continue
            if reported is None or expected is None or abs(float(reported) - float(expected)) > 1e-3:
                errors.append({
                    "code": "AGGREGATE_METRIC_MISMATCH",
                    "severity": "error",
                    "target": f"{sid}.{mname}",
                    "message": f"Reported aggregate {mname}={reported} contradicts recomputed value {expected:.4f} from per_item_results.",
                    "detail": "",
                })

        # Verify score distribution histogram
        exp_dist = {"0": 0, "1": 0, "2": 0}
        for r in per_items:
            k = str(int(r["rubric_score"]))
            exp_dist[k] = exp_dist.get(k, 0) + 1
        rep_dist = agg.get("rubric_score_distribution") or {}
        if {k: int(rep_dist.get(k, -1)) for k in ("0", "1", "2")} != exp_dist:
            errors.append({
                "code": "AGGREGATE_METRIC_MISMATCH",
                "severity": "error",
                "target": f"{sid}.rubric_score_distribution",
                "message": f"Reported distribution {rep_dist} contradicts recomputed {exp_dist}.",
                "detail": "",
            })

    # Verify paired McNemar b/c counts independently
    for comp in report.get("paired_comparisons") or []:
        bid = comp.get("baseline_id")
        oid = comp.get("system_id")
        if bid in recomputed_per_sys and oid in recomputed_per_sys:
            bmap = recomputed_per_sys[bid]
            omap = recomputed_per_sys[oid]
            shared = sorted(set(bmap) & set(omap))
            exp_b = sum(1 for i in shared if int(bmap[i]["rubric_score"]) < 2 and int(omap[i]["rubric_score"]) == 2)
            exp_c = sum(1 for i in shared if int(bmap[i]["rubric_score"]) == 2 and int(omap[i]["rubric_score"]) < 2)
            mc = comp.get("mcnemar_strict") or {}
            if mc.get("b_system_better") != exp_b or mc.get("c_baseline_better") != exp_c:
                errors.append({
                    "code": "PAIRED_STATS_MISMATCH",
                    "severity": "error",
                    "target": f"paired:{oid}_vs_{bid}",
                    "message": f"Reported McNemar b/c=({mc.get('b_system_better')},{mc.get('c_baseline_better')}) contradicts recomputed ({exp_b},{exp_c}).",
                    "detail": "",
                })

    return stats


def audit_result_json(
    result: Dict[str, Any],
    case_data: Dict[str, Any],
    bench_index: Dict[str, Any],
    eval_report: Optional[Dict[str, Any]],
    errors: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    expected_case_id = str(case_data.get("case_id") or bench_index.get("case_id") or "")
    reported_case_id = str(result.get("case_id") or "")

    if expected_case_id and reported_case_id != expected_case_id:
        errors.append({
            "code": "CASE_ID_MISMATCH",
            "severity": "error",
            "target": "result.json.case_id",
            "message": f"Verbatim case_id mismatch: expected '{expected_case_id}', got '{reported_case_id}'.",
            "detail": "",
        })

    # Required output_contract keys
    contract_keys = extract_output_contract_keys(case_data.get("output_contract")) or list(bench_index.get("output_contract_keys") or [])
    missing_keys = [k for k in contract_keys if k not in result or result[k] is None]
    for mk in missing_keys:
        errors.append({
            "code": "MISSING_OUTPUT_CONTRACT_KEY",
            "severity": "error",
            "target": f"result.json.{mk}",
            "message": f"Required output_contract key '{mk}' is missing or null in result.json.",
            "detail": "",
        })

    if result.get("status") == "completed":
        for ck in contract_keys:
            if result.get(ck) == "[PENDING_COMPLETION]":
                errors.append({
                    "code": "UNRESOLVED_PENDING_FIELD",
                    "severity": "error",
                    "target": f"result.json.{ck}",
                    "message": f"result.json status is 'completed' but key '{ck}' still contains '[PENDING_COMPLETION]'.",
                    "detail": "",
                })

    # Required Harbor honesty fields
    for hkey in ("status", "sources", "uncertainty", "change_records"):
        if hkey not in result or result[hkey] is None:
            errors.append({
                "code": "MISSING_HARBOR_HONESTY_FIELD",
                "severity": "error",
                "target": f"result.json.{hkey}",
                "message": f"Missing required Harbor honesty field '{hkey}' in result.json.",
                "detail": "",
            })

    # Non-PDF page guard in result.json evidence entries
    any_native_pages = any(bool(s.get("has_native_pages")) for s in (bench_index.get("sources") or {}).values())
    if not any_native_pages and isinstance(result.get("evidence"), list):
        for idx, ev in enumerate(result["evidence"]):
            if isinstance(ev, dict):
                loc = str(ev.get("locator") or "")
                if ev.get("page") is not None or PDF_PAGE_LOCATOR_RE.search(loc):
                    errors.append({
                        "code": "FABRICATED_PDF_PAGE_ON_NON_PDF_SOURCE",
                        "severity": "error",
                        "target": f"result.json.evidence[{idx}]",
                        "message": f"Non-PDF case cites PDF page locator '{loc}' in result.json.",
                        "detail": "",
                    })

    # Cross-check systems_summary against eval_report
    if eval_report is not None:
        rep_status = eval_report.get("evaluation_status")
        res_sys = result.get("systems_summary")
        if rep_status == "[NOT_EXECUTED]" and isinstance(res_sys, dict) and len(res_sys) > 0:
            errors.append({
                "code": "FABRICATED_SCORES_IN_RESULT",
                "severity": "error",
                "target": "result.json.systems_summary",
                "message": "eval_report is [NOT_EXECUTED], yet result.json reports non-empty systems_summary scores.",
                "detail": str(list(res_sys.keys())),
            })
        elif rep_status == "executed" and isinstance(res_sys, dict):
            for sid, sm in res_sys.items():
                if sid not in (eval_report.get("systems") or {}):
                    errors.append({
                        "code": "RESULT_REPORT_METRIC_MISMATCH",
                        "severity": "error",
                        "target": f"result.json.systems_summary.{sid}",
                        "message": f"System '{sid}' in result.json does not exist in eval_report.json.",
                        "detail": "",
                    })
                else:
                    eagg = eval_report["systems"][sid]["aggregates"]
                    for k in ("mean_rubric_score_norm", "strict_accuracy", "mean_citation_f1"):
                        if k in sm and eagg.get(k) is not None and abs(float(sm[k]) - float(eagg[k])) > 1e-3:
                            errors.append({
                                "code": "RESULT_REPORT_METRIC_MISMATCH",
                                "severity": "error",
                                "target": f"result.json.systems_summary.{sid}.{k}",
                                "message": f"result.json {k}={sm[k]} disagrees with eval_report.json {k}={eagg[k]}.",
                                "detail": "",
                            })

    return {
        "case_id_verified": expected_case_id == reported_case_id if expected_case_id else True,
        "output_contract_keys_checked": len(contract_keys),
        "missing_contract_keys": missing_keys,
    }


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------

def load_items_jsonl_or_json(path: Path) -> List[Dict[str, Any]]:
    txt = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(ln) for ln in txt.splitlines() if ln.strip()]
    obj = json.loads(txt)
    if isinstance(obj, list):
        return obj
    for k in ("items", "benchmark_items", "questions"):
        if isinstance(obj.get(k), list):
            return obj[k]
    return []


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Independent strict integrity verifier for benchmark_items.jsonl, eval_report.json, and result.json."
    )
    ap.add_argument("--index", default="/app/work/bench_index.json", help="Path to bench_index.json from Script 1.")
    ap.add_argument("--case-json", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--items", default=None, help="Path to benchmark_items.jsonl (or .json).")
    ap.add_argument("--eval-report", default=None, help="Path to eval_report.json.")
    ap.add_argument("--result-json", default=None, help="Path to /app/output/result.json.")
    ap.add_argument("--out", default="/app/work/integrity_audit.json", help="Path to write JSON audit log.")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures (non-zero exit).")
    args = ap.parse_args()

    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"[FAIL] bench_index.json not found at {index_path}", file=sys.stderr)
        return 1

    bench_index = json.loads(index_path.read_text(encoding="utf-8"))
    case_data: Dict[str, Any] = {}
    if args.case_json and Path(args.case_json).is_file():
        case_data = json.loads(Path(args.case_json).read_text(encoding="utf-8"))

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks_summary: Dict[str, Any] = {}

    loc_map, by_source = build_source_locator_map(bench_index)

    items: Optional[List[Dict[str, Any]]] = None
    if args.items:
        ipath = Path(args.items)
        if not ipath.is_file():
            errors.append({"code": "MISSING_ITEMS_FILE", "severity": "error", "target": str(ipath), "message": "benchmark_items file does not exist.", "detail": ""})
        else:
            try:
                items = load_items_jsonl_or_json(ipath)
                checks_summary["benchmark_items"] = audit_benchmark_items(items, bench_index, loc_map, by_source, errors, warnings)
            except Exception as exc:
                errors.append({"code": "MALFORMED_ITEMS_FILE", "severity": "error", "target": str(ipath), "message": f"Failed to parse items file: {exc}", "detail": ""})

    eval_report: Optional[Dict[str, Any]] = None
    if args.eval_report:
        epath = Path(args.eval_report)
        if not epath.is_file():
            errors.append({"code": "MISSING_EVAL_REPORT", "severity": "error", "target": str(epath), "message": "eval_report.json does not exist.", "detail": ""})
        else:
            try:
                eval_report = json.loads(epath.read_text(encoding="utf-8"))
                checks_summary["eval_report"] = recompute_and_audit_eval_report(eval_report, items, bench_index, errors, warnings)
            except Exception as exc:
                errors.append({"code": "MALFORMED_EVAL_REPORT", "severity": "error", "target": str(epath), "message": f"Failed to parse eval_report.json: {exc}", "detail": ""})

    if args.result_json:
        rpath = Path(args.result_json)
        if not rpath.is_file():
            errors.append({"code": "MISSING_RESULT_JSON", "severity": "error", "target": str(rpath), "message": "result.json does not exist.", "detail": ""})
        else:
            try:
                res_obj = json.loads(rpath.read_text(encoding="utf-8"))
                checks_summary["result_json"] = audit_result_json(res_obj, case_data, bench_index, eval_report, errors, warnings)
            except Exception as exc:
                errors.append({"code": "MALFORMED_RESULT_JSON", "severity": "error", "target": str(rpath), "message": f"Failed to parse result.json: {exc}", "detail": ""})

    if not args.items and not args.eval_report and not args.result_json:
        errors.append({
            "code": "NO_AUDIT_TARGETS",
            "severity": "error",
            "target": "cli",
            "message": "Provide at least one of --items, --eval-report, or --result-json.",
            "detail": "",
        })

    if errors:
        status = "FAIL"
    elif warnings:
        status = "FAIL" if args.strict else "PASS_WITH_WARNINGS"
    else:
        status = "PASS"

    audit_log = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks": checks_summary,
        "errors": errors,
        "warnings": warnings,
        "disclaimer": (
            "Automated structural, verbatim-grounding, non-PDF locator, and arithmetic integrity check only; "
            "NOT an official DSH leaderboard score or independent human semantic validation."
        ),
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(audit_log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[VERIFY:{status}] errors={len(errors)} warnings={len(warnings)} out={out_path}")
    for err in errors:
        print(f"  ERROR [{err['code']}] ({err['target']}): {err['message']}")
    for warn in warnings:
        print(f"  WARN  [{warn['code']}] ({warn['target']}): {warn['message']}")

    return 0 if status in ("PASS", "PASS_WITH_WARNINGS") else 1


if __name__ == "__main__":
    sys.exit(main())
