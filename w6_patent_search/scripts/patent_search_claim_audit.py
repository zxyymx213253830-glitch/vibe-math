#!/usr/bin/env python3
"""
patent_search_claim_audit.py — Deterministic Patent & NPL Boolean/IPC-CPC Query Engine,
Prior-Art Date Cutoff Enforcer, Family-Deduplicated Landscape Auditor, Element-by-Element
Claim-Feature Matrix (X/Y/E/A) Builder, and Early Harbor Checkpoint Initializer.

Part of the w6_patent_search Harbor Agent Skill (Python 3.8+ stdlib only).
"""

import argparse
import datetime
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Normalization Helpers (self-contained, stdlib-only)
# ---------------------------------------------------------------------------

def normalize_ipc_compact(code: str) -> str:
    return re.sub(r"\s+", "", (code or "").upper().strip())


def normalize_id_compact(s: str) -> str:
    return re.sub(r"[\s,/\-]+", "", (s or "").upper().strip())


def compare_iso_dates(doc_date: Optional[str], precision: str, cutoff: str) -> str:
    """
    Compare doc_date against ISO cutoff YYYY-MM-DD respecting date precision.
    Returns: 'BEFORE' | 'EQUAL' | 'AFTER' | 'AMBIGUOUS_PRECISION' | 'MISSING'
    """
    if not doc_date or precision == "missing":
        return "MISSING"
    if precision == "day" and len(doc_date) >= 10:
        d10 = doc_date[:10]
        if d10 < cutoff:
            return "BEFORE"
        if d10 == cutoff:
            return "EQUAL"
        return "AFTER"
    if precision == "month" and len(doc_date) >= 7:
        d7 = doc_date[:7]
        c7 = cutoff[:7]
        if d7 < c7:
            return "BEFORE"
        if d7 > c7:
            return "AFTER"
        return "AMBIGUOUS_PRECISION"
    if precision == "year" and len(doc_date) >= 4:
        d4 = doc_date[:4]
        c4 = cutoff[:4]
        if d4 < c4:
            return "BEFORE"
        if d4 > c4:
            return "AFTER"
        return "AMBIGUOUS_PRECISION"
    return "MISSING"


def wildcard_to_regex(pattern: str) -> re.Pattern:
    """Convert wildcard term (supporting * and ?) into case-insensitive word-boundary regex."""
    p = pattern.strip()
    escaped = re.escape(p).replace(r"\*", r"[A-Za-z0-9_\u4e00-\u9fff-]*").replace(r"\?", r".")
    # Use word boundary only for ASCII alphanumeric edges
    prefix = r"\b" if p and re.match(r"[A-Za-z0-9]", p[0]) else ""
    suffix = r"\b" if p and re.match(r"[A-Za-z0-9]", p[-1]) else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.IGNORECASE)


def find_verbatim_snippet(text: str, pattern: re.Pattern, window: int = 110) -> Optional[str]:
    if not text:
        return None
    m = pattern.search(text)
    if not m:
        return None
    start = max(0, m.start() - window // 2)
    end = min(len(text), m.end() + window)
    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    return snippet


# ---------------------------------------------------------------------------
# Recursive-Descent Boolean / IPC-CPC / Date Patent Query Engine
# ---------------------------------------------------------------------------

TOKEN_SPEC = re.compile(
    r"""
    (?P<LPAREN>\()
    | (?P<RPAREN>\))
    | (?P<DATE_OP>(?:PD|FD|PRD|GD|PY)\s*(?:<=|>=|<|>|=)\s*\d{4}(?:-\d{2}(?:-\d{2})?)?)
    | (?P<CLS_FIELD>(?:IPC|CPC|CLS)\s*:\s*(?:"[^"]+"|[A-HY]\d{2}[A-Z](?:\s+\d{1,4}/\d{1,6}\*?|\d{1,4}/\d{1,6}\*?|\*?)))
    | (?P<FIELD_QUOTED>(?:PN|DOC|TI|AB|CLM|DESC|PA|AS|IN|AU|PR|FAM|TYPE|KIND|CC)\s*:\s*"[^"]+")
    | (?P<FIELD_VAL>(?:PN|DOC|TI|AB|CLM|DESC|PA|AS|IN|AU|PR|FAM|TYPE|KIND|CC)\s*:\s*[^\s()]+)
    | (?P<QUOTED>"[^"]+")
    | (?P<WORD>[^\s()]+)
    """,
    re.VERBOSE | re.IGNORECASE,
)


def tokenize_query(query: str) -> List[Tuple[str, str]]:
    tokens: List[Tuple[str, str]] = []
    for m in TOKEN_SPEC.finditer(query or ""):
        kind = m.lastgroup or "WORD"
        val = m.group(0).strip()
        if kind == "WORD":
            up = val.upper()
            if up in ("AND", "OR", "NOT"):
                tokens.append((up, up))
            else:
                tokens.append(("TERM", val))
        else:
            tokens.append((kind, val))
    # Insert implicit AND where two primary expressions are adjacent
    expanded: List[Tuple[str, str]] = []
    primary_end = {"RPAREN", "DATE_OP", "CLS_FIELD", "FIELD_QUOTED", "FIELD_VAL", "QUOTED", "TERM"}
    primary_start = {"LPAREN", "NOT", "DATE_OP", "CLS_FIELD", "FIELD_QUOTED", "FIELD_VAL", "QUOTED", "TERM"}
    for tok in tokens:
        if expanded and expanded[-1][0] in primary_end and tok[0] in primary_start:
            expanded.append(("AND", "AND"))
        expanded.append(tok)
    return expanded


class QueryParser:
    def __init__(self, tokens: List[Tuple[str, str]]):
        self.tokens = tokens
        self.pos = 0

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self) -> Tuple[str, str]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> Any:
        if not self.tokens:
            return ("ALL", "")
        node = self.parse_or()
        return node

    def parse_or(self) -> Any:
        node = self.parse_and()
        while self.peek() and self.peek()[0] == "OR":
            self.consume()
            right = self.parse_and()
            node = ("OR", node, right)
        return node

    def parse_and(self) -> Any:
        node = self.parse_not()
        while self.peek() and self.peek()[0] == "AND":
            self.consume()
            right = self.parse_not()
            node = ("AND", node, right)
        return node

    def parse_not(self) -> Any:
        if self.peek() and self.peek()[0] == "NOT":
            self.consume()
            return ("NOT", self.parse_not())
        return self.parse_primary()

    def parse_primary(self) -> Any:
        tok = self.peek()
        if not tok:
            return ("ALL", "")
        if tok[0] == "LPAREN":
            self.consume()
            node = self.parse_or()
            if self.peek() and self.peek()[0] == "RPAREN":
                self.consume()
            return node
        return self.consume()


def eval_leaf(tok_kind: str, tok_val: str, rec: Dict[str, Any], matched_clauses: List[str], snippets: List[Dict[str, str]]) -> bool:
    if tok_kind == "ALL":
        return True

    if tok_kind == "DATE_OP":
        m = re.match(r"^(PD|FD|PRD|GD|PY)\s*(<=|>=|<|>|=)\s*(\d{4}(?:-\d{2}(?:-\d{2})?)?)$", tok_val.strip(), re.IGNORECASE)
        if not m:
            return False
        field, op, target = m.group(1).upper(), m.group(2), m.group(3)
        if field == "PY":
            pub = rec.get("publication_date") or ""
            if len(pub) < 4:
                return False
            val_i, tgt_i = int(pub[:4]), int(target[:4])
            ok = (
                (op == "<=" and val_i <= tgt_i) or (op == "<" and val_i < tgt_i)
                or (op == ">=" and val_i >= tgt_i) or (op == ">" and val_i > tgt_i)
                or (op == "=" and val_i == tgt_i)
            )
            if ok:
                matched_clauses.append(tok_val)
            return ok

        fmap = {
            "PD": ("publication_date", "publication_date_precision"),
            "FD": ("filing_date", "filing_date_precision"),
            "PRD": ("earliest_priority_date", "day"),
            "GD": ("grant_date", "grant_date_precision"),
        }
        dk, pk = fmap[field]
        dval = rec.get(dk)
        prec = rec.get(pk, "day") if pk != "day" else ("day" if dval and len(dval) >= 10 else ("year" if dval else "missing"))
        if not dval:
            return False
        # Pad short target for comparison
        t_cmp = target if len(target) == 10 else (f"{target}-12-31" if op in ("<=", ">") else f"{target}-01-01")
        cmp_res = compare_iso_dates(dval, prec, t_cmp)
        if cmp_res in ("MISSING", "AMBIGUOUS_PRECISION"):
            return False
        ok = (
            (op == "<=" and cmp_res in ("BEFORE", "EQUAL"))
            or (op == "<" and cmp_res == "BEFORE")
            or (op == ">=" and cmp_res in ("AFTER", "EQUAL"))
            or (op == ">" and cmp_res == "AFTER")
            or (op == "=" and cmp_res == "EQUAL")
        )
        if ok:
            matched_clauses.append(f"{tok_val} [actual={dval}]")
        return ok

    if tok_kind == "CLS_FIELD":
        field, val = tok_val.split(":", 1)
        field = field.strip().upper()
        val_clean = normalize_ipc_compact(val.strip().strip('"').rstrip("*"))
        if field == "IPC":
            pool = rec.get("ipc_codes", [])
        elif field == "CPC":
            pool = rec.get("cpc_codes", []) or rec.get("ipc_codes", [])
        else:
            pool = rec.get("ipc_codes", []) + rec.get("cpc_codes", [])
        for code in pool:
            if normalize_ipc_compact(code).startswith(val_clean):
                matched_clauses.append(f"{field}:{val_clean} [matched={code}]")
                return True
        return False

    if tok_kind in ("FIELD_QUOTED", "FIELD_VAL"):
        field, val = tok_val.split(":", 1)
        field = field.strip().upper()
        val_clean = val.strip().strip('"')
        pat = wildcard_to_regex(val_clean)

        if field in ("PN", "DOC"):
            norm_q = normalize_id_compact(val_clean)
            candidates = [
                normalize_id_compact(rec.get("canonical_id", "")),
                normalize_id_compact(rec.get("raw_number", "")),
                normalize_id_compact(rec.get("base_doc_number", "")),
                normalize_id_compact(rec.get("application_number", "")),
                normalize_id_compact(rec.get("doi", "")),
                normalize_id_compact(rec.get("arxiv_id", "")),
            ]
            if any(c and (c == norm_q or (norm_q.endswith("*") and c.startswith(norm_q[:-1]))) for c in candidates):
                matched_clauses.append(f"{field}:{val_clean}")
                return True
            return False

        if field == "TYPE":
            ok = rec.get("record_type", "").lower() == val_clean.lower()
            if ok:
                matched_clauses.append(f"TYPE:{val_clean}")
            return ok

        if field == "KIND":
            ok = rec.get("kind_code", "").upper() == val_clean.upper()
            if ok:
                matched_clauses.append(f"KIND:{val_clean}")
            return ok

        if field == "CC":
            ok = rec.get("country", "").upper() == val_clean.upper()
            if ok:
                matched_clauses.append(f"CC:{val_clean}")
            return ok

        if field == "FAM":
            ok = val_clean.upper() in (
                (rec.get("observed_family_id") or "").upper(),
                (rec.get("source_family_id") or "").upper(),
            )
            if ok:
                matched_clauses.append(f"FAM:{val_clean}")
            return ok

        if field == "PR":
            nq = normalize_id_compact(val_clean)
            for pr in rec.get("priorities", []):
                if nq and nq in normalize_id_compact(pr.get("priority_number", "") + pr.get("raw", "")):
                    matched_clauses.append(f"PR:{val_clean}")
                    return True
            return False

        if field == "TI":
            snip = find_verbatim_snippet(rec.get("title", ""), pat)
            if snip:
                matched_clauses.append(f"TI:{val_clean}")
                snippets.append({"field": "title", "locator": rec["source_locators"][0], "snippet": snip})
                return True
            return False

        if field == "AB":
            snip = find_verbatim_snippet(rec.get("abstract", ""), pat)
            if snip:
                matched_clauses.append(f"AB:{val_clean}")
                snippets.append({"field": "abstract", "locator": rec["source_locators"][0], "snippet": snip})
                return True
            return False

        if field == "CLM":
            for c in rec.get("claims", []):
                snip = find_verbatim_snippet(c.get("text", ""), pat)
                if snip:
                    matched_clauses.append(f"CLM:{val_clean} [claim {c['claim_number']}]")
                    snippets.append({"field": f"claim_{c['claim_number']}", "locator": c["source_locator"], "snippet": snip})
                    return True
            return False

        if field == "DESC":
            snip = find_verbatim_snippet(rec.get("fulltext", ""), pat)
            if snip:
                matched_clauses.append(f"DESC:{val_clean}")
                snippets.append({"field": "fulltext", "locator": rec["source_locators"][0], "snippet": snip})
                return True
            return False

        if field in ("PA", "AS"):
            joined = " ; ".join(rec.get("assignees", []))
            if pat.search(joined):
                matched_clauses.append(f"PA:{val_clean}")
                return True
            return False

        if field in ("IN", "AU"):
            joined = " ; ".join(rec.get("inventors", []))
            if pat.search(joined):
                matched_clauses.append(f"IN:{val_clean}")
                return True
            return False

    # Unqualified TERM or QUOTED
    val_clean = tok_val.strip().strip('"')
    pat = wildcard_to_regex(val_clean)
    # Search structured fields in priority order
    for fname, txt in [
        ("title", rec.get("title", "")),
        ("abstract", rec.get("abstract", "")),
    ]:
        snip = find_verbatim_snippet(txt, pat)
        if snip:
            matched_clauses.append(f"TERM:{val_clean} [{fname}]")
            snippets.append({"field": fname, "locator": rec["source_locators"][0], "snippet": snip})
            return True
    for c in rec.get("claims", []):
        snip = find_verbatim_snippet(c.get("text", ""), pat)
        if snip:
            matched_clauses.append(f"TERM:{val_clean} [claim_{c['claim_number']}]")
            snippets.append({"field": f"claim_{c['claim_number']}", "locator": c["source_locator"], "snippet": snip})
            return True
    snip = find_verbatim_snippet(rec.get("fulltext", ""), pat)
    if snip:
        matched_clauses.append(f"TERM:{val_clean} [fulltext]")
        snippets.append({"field": "fulltext", "locator": rec["source_locators"][0], "snippet": snip})
        return True
    meta_blob = " ".join(rec.get("assignees", []) + rec.get("inventors", []) + rec.get("ipc_codes", []) + rec.get("cpc_codes", []))
    if pat.search(meta_blob):
        matched_clauses.append(f"TERM:{val_clean} [metadata]")
        return True
    return False


def eval_ast(node: Any, rec: Dict[str, Any], matched_clauses: List[str], snippets: List[Dict[str, str]]) -> bool:
    op = node[0]
    if op == "AND":
        c1: List[str] = []
        s1: List[Dict[str, str]] = []
        if not eval_ast(node[1], rec, c1, s1):
            return False
        c2: List[str] = []
        s2: List[Dict[str, str]] = []
        if not eval_ast(node[2], rec, c2, s2):
            return False
        matched_clauses.extend(c1 + c2)
        snippets.extend(s1 + s2)
        return True
    if op == "OR":
        c1, s1 = [], []
        r1 = eval_ast(node[1], rec, c1, s1)
        c2, s2 = [], []
        r2 = eval_ast(node[2], rec, c2, s2)
        if r1:
            matched_clauses.extend(c1)
            snippets.extend(s1)
        if r2:
            matched_clauses.extend(c2)
            snippets.extend(s2)
        return r1 or r2
    if op == "NOT":
        c_tmp, s_tmp = [], []
        return not eval_ast(node[1], rec, c_tmp, s_tmp)
    return eval_leaf(node[0], node[1], rec, matched_clauses, snippets)


def execute_topic_query(query_id: str, query_str: str, records: List[Dict[str, Any]]) -> Dict[str, Any]:
    tokens = tokenize_query(query_str)
    ast = QueryParser(tokens).parse()

    hits: List[Dict[str, Any]] = []
    for rec in records:
        clauses: List[str] = []
        snippets: List[Dict[str, str]] = []
        if eval_ast(ast, rec, clauses, snippets):
            # Explainable relevance score
            uniq_clauses = list(dict.fromkeys(clauses))
            score = round(
                len(uniq_clauses) * 1.0
                + sum(0.5 for c in uniq_clauses if c.startswith(("IPC:", "CPC:", "CLS:", "CLM:")))
                + (0.3 if rec["record_type"] == "patent" and rec.get("claims") else 0.0),
                3,
            )
            hits.append({
                "doc_id": rec["canonical_id"],
                "record_type": rec["record_type"],
                "observed_family_id": rec.get("observed_family_id", ""),
                "doc_stage": rec["doc_stage"],
                "publication_date": rec["publication_date"],
                "title": rec["title"],
                "score": score,
                "matched_clauses": uniq_clauses,
                "evidence_snippets": snippets[:4],
                "source_locators": rec["source_locators"],
            })

    hits.sort(key=lambda h: (-h["score"], h["publication_date"] or "9999-99-99", h["doc_id"]))
    patent_hits = [h for h in hits if h["record_type"] == "patent"]
    npl_hits = [h for h in hits if h["record_type"] == "npl"]
    unique_fams = sorted({h["observed_family_id"] for h in patent_hits if h["observed_family_id"]})

    return {
        "query_id": query_id,
        "query": query_str,
        "execution_scope": "LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]",
        "total_document_hits": len(hits),
        "patent_document_hits": len(patent_hits),
        "unique_observed_family_hits": len(unique_fams),
        "npl_document_hits": len(npl_hits),
        "zero_hit_status": "ZERO_HITS_IN_LOCAL_CORPUS" if not hits else "HITS_FOUND",
        "hits": hits,
    }


# ---------------------------------------------------------------------------
# Distinct Number-Lookup Auditor
# ---------------------------------------------------------------------------

def run_number_lookups(target_numbers: List[str], records: List[Dict[str, Any]], families: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    fam_by_id = {f["observed_family_id"]: f for f in families}
    results: List[Dict[str, Any]] = []

    for raw_t in target_numbers:
        norm_t = normalize_id_compact(raw_t)
        base_t = re.sub(r"[A-Z]\d?$", "", norm_t) if len(norm_t) > 6 else norm_t

        exact_hits = [r for r in records if normalize_id_compact(r["canonical_id"]) == norm_t or normalize_id_compact(r["raw_number"]) == norm_t]
        stage_pairs = [
            r for r in records
            if normalize_id_compact(r["base_doc_number"]) == base_t and r not in exact_hits
        ]
        app_hits = [
            r for r in records
            if r.get("application_number_norm") and r["application_number_norm"] == norm_t and r not in exact_hits
        ]
        citing_docs = [r["canonical_id"] for r in records if norm_t in [normalize_id_compact(c) for c in r.get("cited_patents", [])]]

        if exact_hits:
            rec = exact_hits[0]
            fam = fam_by_id.get(rec.get("observed_family_id", ""))
            results.append({
                "query_number": raw_t,
                "normalized_query": norm_t,
                "lookup_status": "EXACT_MATCH_IN_CORPUS",
                "matched_doc_id": rec["canonical_id"],
                "doc_stage": rec["doc_stage"],
                "kind_code": rec["kind_code"],
                "observed_family_id": rec.get("observed_family_id", ""),
                "observed_family_members": [m["canonical_id"] for m in fam["members"]] if fam else [rec["canonical_id"]],
                "stage_pairs_in_corpus": [s["canonical_id"] for s in stage_pairs],
                "cited_by_in_corpus": citing_docs,
                "source_locators": rec["source_locators"],
                "current_official_legal_status": rec["current_official_legal_status"],
            })
        elif stage_pairs or app_hits:
            matched = stage_pairs + app_hits
            results.append({
                "query_number": raw_t,
                "normalized_query": norm_t,
                "lookup_status": "STAGE_OR_APP_MATCH_ONLY_EXACT_KIND_ABSENT",
                "note": "Exact requested kind code/number is absent from local corpus; related stage pair or application record found. Do not conflate kind codes or claim versions.",
                "related_docs_in_corpus": [
                    {"doc_id": m["canonical_id"], "doc_stage": m["doc_stage"], "application_number": m["application_number"]}
                    for m in matched
                ],
                "cited_by_in_corpus": citing_docs,
            })
        else:
            results.append({
                "query_number": raw_t,
                "normalized_query": norm_t,
                "lookup_status": "NOT_FOUND_IN_LOCAL_CORPUS",
                "note": "[NOT_EXECUTED_OFFLINE] Requested patent number is not present in local /input corpus; live official register lookup was not executed.",
                "cited_by_in_corpus": citing_docs,
            })
    return results


# ---------------------------------------------------------------------------
# Prior-Art Cutoff Enforcement
# ---------------------------------------------------------------------------

def evaluate_prior_art_cutoff(records: List[Dict[str, Any]], cutoff_date: Optional[str]) -> Dict[str, Any]:
    assessments: Dict[str, Dict[str, Any]] = {}
    counts = Counter()

    for rec in records:
        cid = rec["canonical_id"]
        if not cutoff_date:
            status = "NO_CUTOFF_CONFIGURED"
            reason = "No priority cutoff date supplied; evaluated under open topic/landscape scope."
            eligible = True
        else:
            pub_cmp = compare_iso_dates(rec.get("publication_date"), rec.get("publication_date_precision", "missing"), cutoff_date)
            file_cmp = compare_iso_dates(rec.get("filing_date"), rec.get("filing_date_precision", "missing"), cutoff_date)
            pr_cmp = compare_iso_dates(rec.get("earliest_priority_date"), "day" if rec.get("earliest_priority_date") else "missing", cutoff_date)

            if pub_cmp == "BEFORE":
                status = "QUALIFIES_PRIOR_ART_PUBLISHED"
                reason = f"Published ({rec['publication_date']}) strictly before cutoff ({cutoff_date})."
                eligible = True
            elif pub_cmp == "EQUAL":
                status = "SAME_DAY_CUTOFF_REVIEW_REQUIRED"
                reason = f"Publication date ({rec['publication_date']}) equals cutoff ({cutoff_date}); timezone/filing-hour boundary requires human review."
                eligible = False
            elif pub_cmp == "AFTER":
                if rec["record_type"] == "patent" and (file_cmp == "BEFORE" or pr_cmp == "BEFORE"):
                    status = "POTENTIAL_CONFLICTING_APP_E_CATEGORY"
                    reason = (
                        f"Published ({rec['publication_date']}) after cutoff ({cutoff_date}), "
                        f"but filed/priority ({rec.get('filing_date') or rec.get('earliest_priority_date')}) before cutoff; "
                        "treat as potential E-category / conflicting application (102(a)(2) / EPC 54(3) / CN Art. 22(2)), NOT standard published prior art."
                    )
                    eligible = False
                else:
                    status = "POST_DATED_NOT_PRIOR_ART"
                    reason = f"Published ({rec['publication_date']}) after cutoff ({cutoff_date}) with no earlier pre-cutoff filing/priority date; EXCLUDED from prior art."
                    eligible = False
            elif pub_cmp == "AMBIGUOUS_PRECISION":
                status = "DATE_YEAR_ONLY_BOUNDARY"
                reason = f"Publication date ({rec['publication_date']}, precision={rec.get('publication_date_precision')}) shares cutoff year/month ({cutoff_date}); exact publication day unverified [DATE_PRECISION_YEAR_ONLY]."
                eligible = False
            else:
                status = "DATE_MISSING_UNVERIFIED"
                reason = "Missing publication date in local source [DATE_MISSING_UNVERIFIED]; cannot certify as qualifying prior art."
                eligible = False

        assessments[cid] = {
            "doc_id": cid,
            "record_type": rec["record_type"],
            "publication_date": rec.get("publication_date"),
            "publication_date_precision": rec.get("publication_date_precision"),
            "filing_date": rec.get("filing_date"),
            "earliest_priority_date": rec.get("earliest_priority_date"),
            "cutoff_date": cutoff_date,
            "prior_art_status": status,
            "qualifies_as_published_prior_art": eligible,
            "rationale": reason,
        }
        counts[status] += 1

    return {
        "cutoff_date": cutoff_date,
        "status_counts": dict(counts),
        "post_dated_excluded_ids": sorted(k for k, v in assessments.items() if v["prior_art_status"] == "POST_DATED_NOT_PRIOR_ART"),
        "conflicting_e_category_ids": sorted(k for k, v in assessments.items() if v["prior_art_status"] == "POTENTIAL_CONFLICTING_APP_E_CATEGORY"),
        "date_unverified_ids": sorted(k for k, v in assessments.items() if v["prior_art_status"] in ("DATE_MISSING_UNVERIFIED", "DATE_YEAR_ONLY_BOUNDARY", "SAME_DAY_CUTOFF_REVIEW_REQUIRED")),
        "per_document": assessments,
    }


# ---------------------------------------------------------------------------
# Family-Deduplicated Landscape Metrics
# ---------------------------------------------------------------------------

def build_deduplicated_landscape(records: List[Dict[str, Any]], families: List[Dict[str, Any]]) -> Dict[str, Any]:
    patents = [r for r in records if r["record_type"] == "patent"]
    npls = [r for r in records if r["record_type"] == "npl"]
    rec_by_id = {r["canonical_id"]: r for r in records}

    dedup_collapse_log = []
    assignee_fam_counts = Counter()
    ipc_fam_counts = Counter()
    subclass_fam_counts = Counter()
    year_fam_counts = Counter()
    jurisdiction_doc_counts = Counter()

    for p in patents:
        if p.get("country"):
            jurisdiction_doc_counts[p["country"]] += 1

    for fam in families:
        members = [rec_by_id[m["canonical_id"]] for m in fam["members"] if m["canonical_id"] in rec_by_id]
        if len(members) > 1:
            dedup_collapse_log.append({
                "observed_family_id": fam["observed_family_id"],
                "representative_doc_id": fam["representative_doc_id"],
                "collapsed_member_count": len(members),
                "members": [m["canonical_id"] for m in members],
                "link_evidence": fam["link_evidence"],
            })

        # Count each assignee / IPC / earliest year AT MOST ONCE per observed family
        fam_assignees = {a for m in members for a in m.get("assignees", []) if a}
        for a in fam_assignees:
            assignee_fam_counts[a] += 1

        fam_ipcs = {c for m in members for c in (m.get("ipc_codes", []) + m.get("cpc_codes", [])) if c}
        for c in fam_ipcs:
            ipc_fam_counts[c] += 1
            sub = c.split()[0] if " " in c else c[:4]
            subclass_fam_counts[sub] += 1

        years = sorted(
            int(d[:4]) for m in members
            for d in [m.get("earliest_priority_date"), m.get("filing_date"), m.get("publication_date")]
            if d and len(d) >= 4 and d[:4].isdigit()
        )
        if years:
            year_fam_counts[str(years[0])] += 1

    return {
        "document_level_counts": {
            "total_documents": len(records),
            "patent_documents": len(patents),
            "npl_documents": len(npls),
        },
        "family_deduplicated_counts": {
            "unique_observed_patent_families": len(families),
            "unique_npl_documents": len(npls),
            "deduplicated_total_entities": len(families) + len(npls),
            "duplicate_family_members_collapsed": len(patents) - len(families),
        },
        "dedup_collapse_log": dedup_collapse_log,
        "family_level_assignee_distribution": dict(assignee_fam_counts.most_common(20)),
        "family_level_ipc_cpc_distribution": dict(ipc_fam_counts.most_common(20)),
        "family_level_subclass_distribution": dict(subclass_fam_counts.most_common(20)),
        "family_level_earliest_year_distribution": dict(sorted(year_fam_counts.items())),
        "document_level_jurisdiction_distribution": dict(jurisdiction_doc_counts.most_common()),
        "family_scope_warning": (
            "Family counts reflect observed links within the local corpus only [FAMILY_COVERAGE_OBSERVED_ONLY]; "
            "live INPADOC verification is required for exhaustive global family counts."
        ),
    }


# ---------------------------------------------------------------------------
# Element-by-Element Claim-Feature Matrix (X / Y / E / A / POST_DATED_EXCLUDED)
# ---------------------------------------------------------------------------

def normalize_features(raw_features: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for idx, f in enumerate(raw_features, 1):
        if isinstance(f, str):
            words = [w for w in re.findall(r"[A-Za-z0-9\u4e00-\u9fff-]{3,}", f) if w.lower() not in ("the", "and", "with", "for", "from", "that", "this", "using", "comprising", "having", "wherein")]
            out.append({
                "id": f"F{idx}",
                "name": f[:80],
                "description": f,
                "keywords": words[:8],
                "required_terms": [],
                "ipc_hints": [],
            })
        elif isinstance(f, dict):
            fid = str(f.get("id") or f"F{idx}")
            name = str(f.get("name") or f.get("element") or f.get("description") or fid)
            desc = str(f.get("description") or name)
            kws = f.get("keywords") or f.get("terms") or []
            if isinstance(kws, str):
                kws = [k.strip() for k in re.split(r"[,;]+", kws) if k.strip()]
            req = f.get("required_terms") or []
            if isinstance(req, str):
                req = [k.strip() for k in re.split(r"[,;]+", req) if k.strip()]
            ipcs = f.get("ipc_hints") or []
            if isinstance(ipcs, str):
                ipcs = [k.strip() for k in re.split(r"[,;]+", ipcs) if k.strip()]
            if not kws and not req:
                kws = [w for w in re.findall(r"[A-Za-z0-9\u4e00-\u9fff-]{3,}", desc) if w.lower() not in ("the", "and", "with", "for", "from", "that", "this", "using", "comprising")]
            out.append({
                "id": fid,
                "name": name,
                "description": desc,
                "keywords": list(kws),
                "required_terms": list(req),
                "ipc_hints": list(ipcs),
            })
    return out


def match_feature_in_record(feat: Dict[str, Any], rec: Dict[str, Any]) -> Dict[str, Any]:
    terms = feat["required_terms"] + [k for k in feat["keywords"] if k not in feat["required_terms"]]
    if not terms:
        return {
            "feature_id": feat["id"],
            "coverage_status": "NOT_FOUND_IN_PROVIDED_TEXT",
            "matched_terms": [],
            "evidence_location": "none",
            "source_locator": "",
            "verbatim_snippet": "",
        }

    # Search claims first (distinguishing independent vs dependent), then abstract, then fulltext
    def scan_text(txt: str, loc: str, label: str) -> Tuple[List[str], str, str, str]:
        hits = []
        best_snip = ""
        for t in terms:
            pat = wildcard_to_regex(t)
            snip = find_verbatim_snippet(txt, pat)
            if snip:
                hits.append(t)
                if not best_snip:
                    best_snip = snip
        return hits, best_snip, loc, label

    best_hits: List[str] = []
    best_snip = ""
    best_loc = ""
    best_label = "none"
    claim_meta: Dict[str, Any] = {}

    # 1. Patent claims (prefer independent claims, then dependent claims)
    for c in sorted(rec.get("claims", []), key=lambda x: (0 if x["claim_type"] == "independent" else 1, x["claim_number"])):
        hits, snip, loc, label = scan_text(c["text"], c["source_locator"], f"claim_{c['claim_number']}({c['claim_type']})")
        if len(hits) > len(best_hits):
            best_hits, best_snip, best_loc, best_label = hits, snip, loc, label
            claim_meta = {"claim_number": c["claim_number"], "claim_type": c["claim_type"], "claim_version_tag": c["claim_version_tag"]}

    # 2. Abstract
    ab_hits, ab_snip, ab_loc, ab_label = scan_text(rec.get("abstract", ""), rec["source_locators"][0] + "#abstract", "abstract")
    if len(ab_hits) > len(best_hits):
        best_hits, best_snip, best_loc, best_label = ab_hits, ab_snip, ab_loc, ab_label
        claim_meta = {}

    # 3. Fulltext / NPL text
    ft_label = "npl_text" if rec["record_type"] == "npl" else "description_or_fulltext"
    ft_hits, ft_snip, ft_loc, _ = scan_text(rec.get("fulltext", ""), rec["source_locators"][0], ft_label)
    if len(ft_hits) > len(best_hits):
        best_hits, best_snip, best_loc, best_label = ft_hits, ft_snip, ft_loc, ft_label
        claim_meta = {}

    req_terms = feat["required_terms"]
    req_all_hit = all(r in best_hits for r in req_terms) if req_terms else True
    ipc_hit = False
    if feat["ipc_hints"]:
        rec_cls = [normalize_ipc_compact(c) for c in rec.get("ipc_codes", []) + rec.get("cpc_codes", [])]
        ipc_hit = any(any(rc.startswith(normalize_ipc_compact(h)) for rc in rec_cls) for h in feat["ipc_hints"])

    if best_hits and req_all_hit and (len(best_hits) >= max(1, min(2, len(terms))) or bool(req_terms)):
        cov = "DISCLOSED_EXPLICIT"
    elif best_hits or ipc_hit:
        cov = "DISCLOSED_PARTIAL"
    else:
        cov = "NOT_FOUND_IN_PROVIDED_TEXT"

    out = {
        "feature_id": feat["id"],
        "coverage_status": cov,
        "matched_terms": best_hits,
        "ipc_hint_matched": ipc_hit,
        "evidence_location": best_label,
        "source_locator": best_loc,
        "verbatim_snippet": best_snip,
    }
    if claim_meta:
        out["claim_detail"] = claim_meta
    return out


def build_claim_feature_matrix(
    records: List[Dict[str, Any]],
    features: List[Dict[str, Any]],
    cutoff_audit: Dict[str, Any],
) -> Dict[str, Any]:
    if not features:
        return {
            "configured": False,
            "note": "No target technical features supplied; pass --features-json or define target_features in case.json to compute X/Y/A element-by-element matrix.",
            "features": [],
            "document_matrix": [],
            "suggested_y_combinations": [],
        }

    per_doc_cutoff = cutoff_audit["per_document"]
    rows: List[Dict[str, Any]] = []
    qualifying_explicit_sets: Dict[str, Set[str]] = {}
    all_fids = {f["id"] for f in features}

    for rec in records:
        cid = rec["canonical_id"]
        pa_info = per_doc_cutoff[cid]
        pa_status = pa_info["prior_art_status"]

        cell_map = {}
        explicit_set: Set[str] = set()
        partial_set: Set[str] = set()
        for feat in features:
            cell = match_feature_in_record(feat, rec)
            cell_map[feat["id"]] = cell
            if cell["coverage_status"] == "DISCLOSED_EXPLICIT":
                explicit_set.add(feat["id"])
            elif cell["coverage_status"] == "DISCLOSED_PARTIAL":
                partial_set.add(feat["id"])

        covered_any = explicit_set | partial_set
        # Assign WIPO ST.14-inspired relevance category with strict prior-art date gate
        if pa_status == "POST_DATED_NOT_PRIOR_ART":
            rel_code = "POST_DATED_EXCLUDED"
            rel_note = "Post-dated relative to priority cutoff; MUST NOT be cited as X/Y/A prior art."
        elif pa_status == "POTENTIAL_CONFLICTING_APP_E_CATEGORY":
            rel_code = "E"
            rel_note = "Earlier-filed, later-published patent candidate (novelty/conflicting application review required)."
        elif pa_status in ("DATE_MISSING_UNVERIFIED", "DATE_YEAR_ONLY_BOUNDARY", "SAME_DAY_CUTOFF_REVIEW_REQUIRED"):
            rel_code = "UNVERIFIED_DATE_CANDIDATE" if covered_any else "N/A"
            rel_note = f"Date verification required ({pa_status}) before citing as X/Y prior art."
        else:
            if explicit_set == all_fids:
                rel_code = "X"
                rel_note = "Single qualifying document explicitly discloses all decomposed target technical features."
            elif explicit_set:
                rel_code = "Y"
                rel_note = f"Qualifying document discloses {len(explicit_set)}/{len(all_fids)} features explicitly; evaluate in combination with complementary prior art."
            elif partial_set:
                rel_code = "A"
                rel_note = "Technological background / partial feature overlap."
            else:
                rel_code = "N/A"
                rel_note = "No target feature overlap detected in provided text."
            if rel_code in ("X", "Y"):
                qualifying_explicit_sets[cid] = explicit_set

        rows.append({
            "doc_id": cid,
            "record_type": rec["record_type"],
            "observed_family_id": rec.get("observed_family_id", ""),
            "doc_stage": rec["doc_stage"],
            "claim_version_tag": rec["claim_version_tag"],
            "publication_date": rec["publication_date"],
            "prior_art_status": pa_status,
            "relevance_category": rel_code,
            "relevance_rationale": rel_note,
            "explicit_feature_count": len(explicit_set),
            "partial_feature_count": len(partial_set),
            "total_feature_count": len(all_fids),
            "explicit_features": sorted(explicit_set),
            "feature_cells": cell_map,
            "claim_scope_caveat": (
                "Feature evidence is tied strictly to this specific document version/locator; "
                "do not project claim scope onto other patent-family members."
            ),
        })

    # Find minimal Y+Y pairs (from DIFFERENT observed families!) covering 100% of features
    y_combos = []
    rec_by_id = {r["canonical_id"]: r for r in records}
    y_ids = [r["doc_id"] for r in rows if r["relevance_category"] == "Y"]
    for i in range(len(y_ids)):
        for j in range(i + 1, len(y_ids)):
            d1, d2 = y_ids[i], y_ids[j]
            f1 = rec_by_id[d1].get("observed_family_id", "")
            f2 = rec_by_id[d2].get("observed_family_id", "")
            if f1 and f2 and f1 == f2:
                continue  # Never treat two members of the same family as independent Y+Y combination!
            union_cov = qualifying_explicit_sets[d1] | qualifying_explicit_sets[d2]
            if union_cov == all_fids:
                y_combos.append({
                    "doc_a": d1,
                    "doc_a_family": f1 or "NPL",
                    "doc_a_features": sorted(qualifying_explicit_sets[d1]),
                    "doc_b": d2,
                    "doc_b_family": f2 or "NPL",
                    "doc_b_features": sorted(qualifying_explicit_sets[d2]),
                    "combined_coverage": sorted(union_cov),
                })

    cat_order = {"X": 0, "Y": 1, "E": 2, "UNVERIFIED_DATE_CANDIDATE": 3, "A": 4, "POST_DATED_EXCLUDED": 5, "N/A": 6}
    rows.sort(key=lambda r: (cat_order.get(r["relevance_category"], 9), -r["explicit_feature_count"], r["doc_id"]))

    return {
        "configured": True,
        "feature_count": len(features),
        "features": features,
        "category_counts": dict(Counter(r["relevance_category"] for r in rows)),
        "document_matrix": rows,
        "suggested_y_combinations": y_combos[:10],
    }


# ---------------------------------------------------------------------------
# Early Honest Harbor Checkpoint Writer
# ---------------------------------------------------------------------------

def write_early_checkpoint(
    checkpoint_path: Path,
    case_brief: Dict[str, Any],
    patent_index: Dict[str, Any],
    audit: Dict[str, Any],
) -> None:
    """
    Write an honest, schema-valid /app/output/result.json checkpoint right after Stage 2
    so all output_contract fields and case_id are preserved early within execution budget.
    """
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    landscape = audit["deduplicated_landscape"]
    cutoff = audit["prior_art_cutoff_audit"]
    matrix = audit["claim_feature_matrix"]

    qualifying_docs = [
        r for r in matrix.get("document_matrix", [])
        if r["relevance_category"] in ("X", "Y", "A")
    ]
    if not qualifying_docs and audit["topic_query_results"]:
        # Fall back to union of topic query hits excluding post-dated
        post_set = set(cutoff["post_dated_excluded_ids"])
        seen: Set[str] = set()
        for qr in audit["topic_query_results"]:
            for h in qr["hits"]:
                if h["doc_id"] not in post_set and h["doc_id"] not in seen:
                    seen.add(h["doc_id"])
                    qualifying_docs.append(h)

    sources_list = []
    for r in patent_index["records"]:
        sources_list.append({
            "doc_id": r["canonical_id"],
            "record_type": r["record_type"],
            "doc_stage": r["doc_stage"],
            "source_files": r["source_files"],
            "source_locators": r["source_locators"],
            "authorization_tier": r["authorization"]["tier"],
            "current_official_legal_status": r["current_official_legal_status"],
        })

    uncertainty_items = list(case_brief.get("mandatory_disclaimers", []))
    uncertainty_items.append(
        "[FAMILY_COVERAGE_OBSERVED_ONLY] Patent families reflect observed priority/PCT/stage links within the local corpus; not exhaustive global INPADOC families, and claim scope is NOT equal across family members."
    )
    if patent_index.get("ocr_boundary_flags"):
        uncertainty_items.append(
            f"[OCR_BOUNDARY_UNCERTAIN] {len(patent_index['ocr_boundary_flags'])} PDF/OCR boundary or merged-token flags detected; verify cited passages against original page images."
        )
    if cutoff["post_dated_excluded_ids"]:
        uncertainty_items.append(
            f"Excluded {len(cutoff['post_dated_excluded_ids'])} post-dated document(s) from prior art: {', '.join(cutoff['post_dated_excluded_ids'])}."
        )

    result: Dict[str, Any] = {
        "case_id": case_brief["case_id"],
        "status": "partial_checkpoint",
        "generated_at_utc": audit["generated_at_utc"],
        "search_scope": {
            "search_type": case_brief["search_type"],
            "priority_cutoff_date": cutoff["cutoff_date"],
            "execution_mode": "LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]",
        },
        "deduplicated_summary": {
            "raw_patent_documents": landscape["document_level_counts"]["patent_documents"],
            "unique_observed_patent_families": landscape["family_deduplicated_counts"]["unique_observed_patent_families"],
            "unique_npl_documents": landscape["family_deduplicated_counts"]["unique_npl_documents"],
            "post_dated_excluded_ids": cutoff["post_dated_excluded_ids"],
            "conflicting_e_category_ids": cutoff["conflicting_e_category_ids"],
        },
        "number_lookups": audit["number_lookup_results"],
        "topic_queries": audit["topic_query_results"],
        "observed_families": patent_index["observed_families"],
        "prior_art_candidates": qualifying_docs,
        "claim_feature_matrix": matrix,
        "sources": sources_list,
        "uncertainty": uncertainty_items,
        "change_records": [
            {
                "timestamp_utc": audit["generated_at_utc"],
                "stage": "stage_2_deterministic_checkpoint",
                "summary": "Initialized schema-compliant checkpoint from deterministic intake and claim/query audit; pending Stage 3 narrative synthesis and Stage 4 strict verification.",
            }
        ],
    }

    # Ensure every key required by output_contract is present on top level!
    for key in case_brief.get("output_contract_keys", []):
        if key in result:
            continue
        kl = key.lower()
        if any(w in kl for w in ("query", "queries", "strategy", "search_plan")):
            result[key] = {
                "number_lookups": audit["number_lookup_results"],
                "topic_queries": [{"query_id": q["query_id"], "query": q["query"], "hits": q["total_document_hits"]} for q in audit["topic_query_results"]],
                "execution_scope": "LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]",
            }
        elif any(w in kl for w in ("family", "families", "dedup")):
            result[key] = patent_index["observed_families"]
        elif any(w in kl for w in ("claim", "matrix", "chart", "feature")):
            result[key] = matrix
        elif any(w in kl for w in ("candidate", "result", "literature", "patent", "prior_art", "hit")):
            result[key] = qualifying_docs
        elif any(w in kl for w in ("legal", "status", "risk", "disclaimer", "boundary", "auth")):
            result[key] = {
                "current_official_legal_status": "UNKNOWN_UNVERIFIED_OFFLINE [LEGAL_STATUS_UNVERIFIED]",
                "disclaimers": case_brief.get("mandatory_disclaimers", []),
                "ocr_boundary_flags": patent_index.get("ocr_boundary_flags", []),
            }
        elif any(w in kl for w in ("landscape", "metric", "stat", "summary", "report", "conclusion")):
            result[key] = landscape
        else:
            result[key] = {
                "checkpoint_status": "populated_by_stage_2_pending_stage_3_refinement",
                "summary": result["deduplicated_summary"],
            }

    with open(checkpoint_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic patent/NPL Boolean & IPC/CPC search, prior-art cutoff audit, family dedup, and X/Y/A claim-feature matrix."
    )
    ap.add_argument("--index", default="/app/work/patent_index.json", help="Path to patent_index.json from Script 1.")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="Path to case_brief.json from Script 1.")
    ap.add_argument("--out", default="/app/work/patent_audit.json", help="Output path for deterministic audit JSON.")
    ap.add_argument("--query", action="append", default=[], help="Structured patent/NPL Boolean query (repeatable).")
    ap.add_argument("--query-file", default="", help="Optional JSON file listing queries ([str] or [{id, query}]).")
    ap.add_argument("--target-numbers", default="", help="Comma-separated patent numbers for dedicated number lookup.")
    ap.add_argument("--cutoff-date", default="", help="Prior-art priority cutoff date (YYYY-MM-DD); defaults to case_brief.")
    ap.add_argument("--features-json", default="", help="Optional JSON file with target invention technical features.")
    ap.add_argument("--init-checkpoint", default="", help="Optional path (e.g. /app/output/result.json) to write an early honest checkpoint.")
    args = ap.parse_args()

    index_path = Path(args.index)
    brief_path = Path(args.case_brief)
    if not index_path.is_file():
        print(f"[ERROR] Index not found: {index_path}", file=sys.stderr)
        return 1

    patent_index = json.loads(index_path.read_text(encoding="utf-8"))
    case_brief = json.loads(brief_path.read_text(encoding="utf-8")) if brief_path.is_file() else {
        "case_id": patent_index.get("case_id", "UNKNOWN_CASE_ID"),
        "output_contract_keys": [],
        "search_type": "patent_and_npl_retrieval",
        "priority_cutoff_date": None,
        "target_features": [],
        "mentioned_patent_numbers": [],
        "explicit_queries": [],
        "mandatory_disclaimers": [],
    }

    records = patent_index.get("records", [])
    families = patent_index.get("observed_families", [])

    # 1. Gather queries
    query_specs: List[Tuple[str, str]] = []
    for i, q in enumerate(args.query, 1):
        if q.strip():
            query_specs.append((f"Q{i}", q.strip()))
    if args.query_file:
        qf = Path(args.query_file)
        if qf.is_file():
            qdata = json.loads(qf.read_text(encoding="utf-8"))
            if isinstance(qdata, list):
                for j, item in enumerate(qdata, len(query_specs) + 1):
                    if isinstance(item, str) and item.strip():
                        query_specs.append((f"Q{j}", item.strip()))
                    elif isinstance(item, dict) and item.get("query"):
                        query_specs.append((str(item.get("id") or f"Q{j}"), str(item["query"]).strip()))
    if not query_specs and case_brief.get("explicit_queries"):
        for j, q in enumerate(case_brief["explicit_queries"], 1):
            if str(q).strip():
                query_specs.append((f"CASE_Q{j}", str(q).strip()))

    # 2. Gather target numbers
    target_nums: List[str] = []
    if args.target_numbers.strip():
        target_nums = [x.strip() for x in re.split(r"[,;\n]+", args.target_numbers) if x.strip()]
    elif case_brief.get("mentioned_patent_numbers"):
        target_nums = list(case_brief["mentioned_patent_numbers"])

    # 3. Cutoff date
    cutoff_date = args.cutoff_date.strip() or case_brief.get("priority_cutoff_date") or None

    # 4. Target features
    raw_features: List[Any] = []
    if args.features_json:
        ff = Path(args.features_json)
        if ff.is_file():
            fdata = json.loads(ff.read_text(encoding="utf-8"))
            if isinstance(fdata, list):
                raw_features = fdata
            elif isinstance(fdata, dict):
                raw_features = fdata.get("features") or fdata.get("target_features") or []
    elif case_brief.get("target_features"):
        raw_features = case_brief["target_features"]
    features = normalize_features(raw_features)

    # Execute all deterministic audits
    number_results = run_number_lookups(target_nums, records, families)
    topic_results = [execute_topic_query(qid, qstr, records) for qid, qstr in query_specs]
    cutoff_audit = evaluate_prior_art_cutoff(records, cutoff_date)
    landscape = build_deduplicated_landscape(records, families)
    claim_matrix = build_claim_feature_matrix(records, features, cutoff_audit)

    audit = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "case_id": case_brief["case_id"],
        "execution_scope": "LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]",
        "number_lookup_results": number_results,
        "topic_query_results": topic_results,
        "prior_art_cutoff_audit": cutoff_audit,
        "deduplicated_landscape": landscape,
        "claim_feature_matrix": claim_matrix,
        "ocr_boundary_flags": patent_index.get("ocr_boundary_flags", []),
        "source_field_conflicts": patent_index.get("source_field_conflicts", []),
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(audit, indent=2, ensure_ascii=False) + "\n")

    if args.init_checkpoint:
        write_early_checkpoint(Path(args.init_checkpoint), case_brief, patent_index, audit)
        print(f"[CHECKPOINT] Initialized {args.init_checkpoint}")

    print(
        f"[OK] Audit complete: case_id={case_brief['case_id']} | "
        f"number_lookups={len(number_results)} | topic_queries={len(topic_results)} | "
        f"families={landscape['family_deduplicated_counts']['unique_observed_patent_families']} | "
        f"post_dated_excluded={len(cutoff_audit['post_dated_excluded_ids'])} | "
        f"matrix_cats={claim_matrix.get('category_counts', {})}"
    )
    print(f"[OUT] {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
