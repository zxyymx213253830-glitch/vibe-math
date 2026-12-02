#!/usr/bin/env python3
"""Script 2: Deterministic Retrieval Coverage, Boolean AST & Omission Root-Cause Auditor.

Consumes /app/work/search_index.json (produced by search_corpus_intake.py) and:
1. Parses and executes Boolean search queries (AND, OR, NOT, parentheses, quotes,
   proximity ~N, wildcards */?, prefix field qualifiers TI:/AB:/KW:/PY:/LA:/PT:/DB:,
   and PubMed suffix tags [ti]/[tiab]/[mh]/[dp]/[la]/[pt]) with syntax diagnostics.
2. Evaluates multi-tier reference-to-retrieval matching (Tier 1 Exact ID, Tier 2
   Normalized Title+Author+Year fuzzy match, Tier 3 Adjudication flag) against the
   frozen reference set — NEVER defining the denominator from retrieved results.
3. Computes exact coverage/recall, omission rate, precision/NNR, per-database unique
   contribution & overlap Venn matrix, and year/venue/language/type distribution gaps.
4. Mechanically diagnoses EVERY missed reference paper via counterfactual AST
   relaxation & source/import-state checks into actionable root causes tied to exact
   query_id, field scope, date window, and source.
5. Evaluates supplementary queries (from input, CLI args, or auto-proposed) AND local
   retained reference-graph snowballing to produce an exact before-vs-after delta table
   with empty-spin detection and quantitative stopping decisions.
6. Generates a stratified closed-loop audit sample and optionally writes an honest
   Stage-2 early checkpoint to --init-checkpoint /app/output/result.json.

Python 3.8+ standard library only.
"""

import argparse
import collections
import datetime
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SCHEMA_VERSION = "1.0.0"

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "between", "both", "by",
    "can", "compared", "during", "each", "for", "from", "has", "have", "in",
    "into", "is", "it", "its", "may", "more", "most", "new", "no", "not", "of",
    "on", "or", "our", "over", "paper", "results", "review", "show", "study",
    "such", "than", "that", "the", "their", "these", "this", "through", "to",
    "towards", "toward", "under", "use", "used", "using", "via", "was", "we",
    "were", "which", "while", "with", "within", "without", "based", "analysis",
    "method", "methods", "approach", "approaches", "system", "systems", "model",
    "models", "data", "effect", "effects", "evaluation", "performance",
}

FIELD_ALIASES = {
    "ti": "TI",
    "title": "TI",
    "ab": "AB",
    "abstract": "AB",
    "tiab": "TIAB",
    "title/abstract": "TIAB",
    "kw": "KW",
    "key": "KW",
    "keyword": "KW",
    "keywords": "KW",
    "mh": "KW",
    "mesh": "KW",
    "mesh terms": "KW",
    "de": "KW",
    "au": "AU",
    "author": "AU",
    "authors": "AU",
    "jo": "JO",
    "so": "JO",
    "ta": "JO",
    "venue": "JO",
    "journal": "JO",
    "py": "PY",
    "year": "PY",
    "dp": "PY",
    "date": "PY",
    "pdat": "PY",
    "la": "LA",
    "lang": "LA",
    "language": "LA",
    "pt": "PT",
    "dt": "PT",
    "type": "PT",
    "pubtype": "PT",
    "db": "DB",
    "src": "DB",
    "source": "DB",
    "all": "ALL",
    "ft": "ALL",
    "tx": "ALL",
    "text": "ALL",
    "tw": "TIAB",
}


def norm_text(text: str) -> str:
    if not text:
        return ""
    out = []
    for ch in unicodedata.normalize("NFKD", str(text)):
        if unicodedata.category(ch) == "Mn":
            continue
        out.append(ch)
    s = "".join(out).lower()
    s = re.sub(r"[^\w\u4e00-\u9fff\-\*]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_title(title: str) -> str:
    s = norm_text(title).replace("*", " ").replace("-", " ")
    return re.sub(r"\s+", " ", s).strip()


def title_similarity(t1: str, t2: str) -> float:
    n1 = norm_title(t1)
    n2 = norm_title(t2)
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0
    seq = SequenceMatcher(None, n1, n2).ratio()
    s1 = set(n1.split())
    s2 = set(n2.split())
    jacc = len(s1 & s2) / max(len(s1 | s2), 1)
    return round(0.65 * seq + 0.35 * jacc, 4)


# ---------------------------------------------------------------------------
# Deterministic Boolean Query Lexer, Recursive-Descent AST & Trace Evaluator
# ---------------------------------------------------------------------------


def tokenize_boolean_query(query: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Tokenize Boolean query into (kind, value) tokens plus syntax errors."""
    errors: List[str] = []
    tokens: List[Tuple[str, str]] = []
    i = 0
    n = len(query)
    if not query or not query.strip():
        return [], ["EMPTY_QUERY"]

    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            tokens.append(("LPAREN", "("))
            i += 1
            continue
        if ch == ")":
            tokens.append(("RPAREN", ")"))
            i += 1
            continue
        # Quoted phrase optionally followed by ~N proximity and/or [tag]
        if ch == '"':
            j = i + 1
            while j < n and query[j] != '"':
                if query[j] == "\\" and j + 1 < n:
                    j += 2
                else:
                    j += 1
            if j >= n:
                errors.append("UNCLOSED_QUOTE")
                phrase = query[i + 1 :]
                tokens.append(("PHRASE", phrase))
                break
            phrase = query[i + 1 : j]
            j += 1
            prox = ""
            m_prox = re.match(r"~(\d+)", query[j:])
            if m_prox:
                prox = m_prox.group(0)
                j += len(prox)
            tag = ""
            m_tag = re.match(r"\[([^\]]+)\]", query[j:])
            if m_tag:
                tag = m_tag.group(1).strip()
                j += m_tag.end()
            val = f"{phrase}{prox}"
            if tag:
                tokens.append(("FIELD_PHRASE", f"{tag}::{val}"))
            else:
                tokens.append(("PHRASE", val))
            i = j
            continue

        # Field range syntax like PY:[2018 TO 2023] or PY>=2020 or PY:2018-2023
        m_py_range = re.match(
            r"([A-Za-z]+)\s*:\s*\[\s*(\d{4})\s+(?:TO|to|-)\s+(\d{4})\s*\]", query[i:]
        )
        if m_py_range:
            fld = FIELD_ALIASES.get(m_py_range.group(1).lower(), m_py_range.group(1).upper())
            tokens.append(("TERM", f"{fld}:{m_py_range.group(2)}-{m_py_range.group(3)}"))
            i += m_py_range.end()
            continue

        m_py_cmp = re.match(r"([A-Za-z]+)\s*(>=|<=|>|<|=)\s*(\d{4})", query[i:])
        if m_py_cmp and FIELD_ALIASES.get(m_py_cmp.group(1).lower()) == "PY":
            tokens.append(("TERM", f"PY:{m_py_cmp.group(2)}{m_py_cmp.group(3)}"))
            i += m_py_cmp.end()
            continue

        # Field prefix before parenthesized group: TI:(foo OR bar)
        m_fgrp = re.match(r"([A-Za-z/]+)\s*:\s*\(", query[i:])
        if m_fgrp and m_fgrp.group(1).lower() in FIELD_ALIASES:
            fld = FIELD_ALIASES[m_fgrp.group(1).lower()]
            tokens.append(("FIELD_PREFIX", fld))
            tokens.append(("LPAREN", "("))
            i += m_fgrp.end()
            continue

        # Field prefix before quoted phrase: TI:"graph neural network"
        m_fphr = re.match(r'([A-Za-z/]+)\s*:\s*"', query[i:])
        if m_fphr and m_fphr.group(1).lower() in FIELD_ALIASES:
            fld = FIELD_ALIASES[m_fphr.group(1).lower()]
            tokens.append(("FIELD_PREFIX", fld))
            i += m_fphr.end() - 1  # position at opening quote
            continue

        # General bare token (may include field:value or value[tag])
        j = i
        in_brackets = False
        while j < n:
            c = query[j]
            if c == "[":
                in_brackets = True
            elif c == "]":
                in_brackets = False
                j += 1
                break
            elif not in_brackets and (c.isspace() or c in '()"'):
                break
            j += 1
        if in_brackets:
            errors.append("UNCLOSED_BRACKET_TAG")
        tok = query[i:j]
        i = j
        up = tok.upper()
        if up in {"AND", "OR", "NOT"}:
            tokens.append((up, up))
        elif tok in {"&&"}:
            tokens.append(("AND", "AND"))
        elif tok in {"||"}:
            tokens.append(("OR", "OR"))
        else:
            tokens.append(("TERM", tok))

    # Balance check for parentheses
    depth = 0
    for kind, _ in tokens:
        if kind == "LPAREN":
            depth += 1
        elif kind == "RPAREN":
            depth -= 1
            if depth < 0:
                errors.append("UNBALANCED_PARENTHESES_EXTRA_CLOSE")
                break
    if depth > 0:
        errors.append("UNBALANCED_PARENTHESES_UNCLOSED")

    return tokens, sorted(set(errors))


class _Parser:
    def __init__(self, tokens: List[Tuple[str, str]]):
        self.tokens = tokens
        self.pos = 0
        self.errors: List[str] = []

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def consume(self) -> Tuple[str, str]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> Optional[Dict[str, Any]]:
        if not self.tokens:
            self.errors.append("EMPTY_QUERY")
            return None
        node = self.parse_or()
        if self.peek() is not None:
            self.errors.append(f"UNEXPECTED_TOKEN:{self.peek()[1]}")
        return node

    def parse_or(self) -> Optional[Dict[str, Any]]:
        left = self.parse_and()
        children = [left] if left is not None else []
        while self.peek() and self.peek()[0] == "OR":
            self.consume()
            right = self.parse_and()
            if right is None:
                self.errors.append("DANGLING_OR_OPERATOR")
                break
            children.append(right)
        if not children:
            return None
        if len(children) == 1:
            return children[0]
        return {"op": "OR", "children": children}

    def parse_and(self) -> Optional[Dict[str, Any]]:
        left = self.parse_not()
        children = [left] if left is not None else []
        while self.peek() is not None:
            nxt = self.peek()
            if nxt[0] == "AND":
                self.consume()
                right = self.parse_not()
                if right is None:
                    self.errors.append("DANGLING_AND_OPERATOR")
                    break
                children.append(right)
            elif nxt[0] == "NOT":
                # Implicit AND NOT: "A NOT B" == "A AND (NOT B)"
                right = self.parse_not()
                if right is not None:
                    children.append(right)
            elif nxt[0] in {"LPAREN", "TERM", "PHRASE", "FIELD_PHRASE", "FIELD_PREFIX"}:
                # Implicit AND between adjacent terms
                right = self.parse_not()
                if right is not None:
                    children.append(right)
            else:
                break
        if not children:
            return None
        if len(children) == 1:
            return children[0]
        return {"op": "AND", "children": children}

    def parse_not(self) -> Optional[Dict[str, Any]]:
        if self.peek() and self.peek()[0] == "NOT":
            self.consume()
            child = self.parse_not()
            if child is None:
                self.errors.append("DANGLING_NOT_OPERATOR")
                return None
            return {"op": "NOT", "child": child}
        return self.parse_primary()

    def parse_primary(self, inherited_field: Optional[str] = None) -> Optional[Dict[str, Any]]:
        tok = self.peek()
        if tok is None:
            return None
        kind, val = tok
        if kind == "FIELD_PREFIX":
            self.consume()
            inner = self.parse_primary(inherited_field=val)
            if inner is None:
                self.errors.append(f"EMPTY_FIELD_PREFIX:{val}")
                return None
            return apply_field_to_ast(inner, val)
        if kind == "LPAREN":
            self.consume()
            if self.peek() and self.peek()[0] == "RPAREN":
                self.consume()
                self.errors.append("EMPTY_PARENTHESES")
                return None
            node = self.parse_or()
            if self.peek() and self.peek()[0] == "RPAREN":
                self.consume()
            else:
                self.errors.append("UNBALANCED_PARENTHESES_UNCLOSED")
            if inherited_field and node:
                return apply_field_to_ast(node, inherited_field)
            return node
        if kind == "PHRASE":
            self.consume()
            return {"op": "TERM", "field": inherited_field, "value": val, "is_phrase": True}
        if kind == "FIELD_PHRASE":
            self.consume()
            raw_tag, phrase_val = val.split("::", 1)
            fld = FIELD_ALIASES.get(raw_tag.lower(), raw_tag.upper())
            return {"op": "TERM", "field": fld, "value": phrase_val, "is_phrase": True}
        if kind == "TERM":
            self.consume()
            fld = inherited_field
            term_val = val
            # PubMed suffix tag: term[tiab]
            m_suf = re.match(r"^(.+)\[([^\]]+)\]$", term_val)
            if m_suf:
                term_val = m_suf.group(1)
                raw_tag = m_suf.group(2).strip().lower()
                fld = FIELD_ALIASES.get(raw_tag, raw_tag.upper())
            # Prefix field: TI:term or PY:2020-2024
            elif ":" in term_val:
                left, right = term_val.split(":", 1)
                if left.lower() in FIELD_ALIASES and right:
                    fld = FIELD_ALIASES[left.lower()]
                    term_val = right
            return {"op": "TERM", "field": fld, "value": term_val, "is_phrase": False}
        self.errors.append(f"UNEXPECTED_TOKEN:{val}")
        self.consume()
        return None


def apply_field_to_ast(node: Dict[str, Any], field_code: str) -> Dict[str, Any]:
    op = node.get("op")
    if op == "TERM":
        if not node.get("field"):
            return dict(node, field=field_code)
        return node
    if op == "NOT":
        return {"op": "NOT", "child": apply_field_to_ast(node["child"], field_code)}
    if op in {"AND", "OR"}:
        return {"op": op, "children": [apply_field_to_ast(c, field_code) for c in node["children"]]}
    return node


def parse_boolean_query(query: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    tokens, lex_errors = tokenize_boolean_query(query)
    if not tokens:
        return None, lex_errors or ["EMPTY_QUERY"]
    parser = _Parser(tokens)
    ast = parser.parse()
    all_errors = sorted(set(lex_errors + parser.errors))
    return ast, all_errors


def ast_to_string(node: Optional[Dict[str, Any]]) -> str:
    if not node:
        return ""
    op = node["op"]
    if op == "TERM":
        v = f'"{node["value"]}"' if node.get("is_phrase") else node["value"]
        return f'{node["field"]}:{v}' if node.get("field") else v
    if op == "NOT":
        return f"NOT ({ast_to_string(node['child'])})"
    if op in {"AND", "OR"}:
        parts = [ast_to_string(c) for c in node["children"]]
        return "(" + f" {op} ".join(parts) + ")"
    return ""


def flatten_and_blocks(node: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not node:
        return []
    if node["op"] == "AND":
        blocks: List[Dict[str, Any]] = []
        for c in node["children"]:
            if c["op"] == "AND":
                blocks.extend(flatten_and_blocks(c))
            else:
                blocks.append(c)
        return blocks
    return [node]


def collect_ast_terms(node: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not node:
        return []
    if node["op"] == "TERM":
        return [node]
    if node["op"] == "NOT":
        return collect_ast_terms(node["child"])
    out: List[Dict[str, Any]] = []
    for c in node.get("children", []):
        out.extend(collect_ast_terms(c))
    return out


def match_pattern_in_text(pattern: str, text: str, is_phrase: bool) -> bool:
    if not text or not pattern:
        return False
    # Handle proximity phrase: "term1 term2"~3
    prox_m = re.match(r"^(.+)~(\d+)$", pattern)
    if prox_m and is_phrase:
        words = norm_text(prox_m.group(1)).split()
        max_dist = int(prox_m.group(2))
        toks = norm_text(text).split()
        if len(words) < 2:
            return words[0] in toks if words else False
        positions = [i for i, t in enumerate(toks) if t == words[0]]
        for p in positions:
            window = toks[max(0, p - max_dist) : min(len(toks), p + len(words) + max_dist)]
            if all(w in window for w in words):
                return True
        return False

    ntext = norm_text(text)
    npat = norm_text(pattern)
    if not npat:
        return False

    # Build wildcard regex token-by-token
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", npat))
    parts = npat.split()
    regex_parts = []
    for p in parts:
        esc = re.escape(p).replace(r"\*", r"[\w\u4e00-\u9fff]*").replace(r"\?", r"[\w\u4e00-\u9fff]")
        regex_parts.append(esc)
    joined = r"[\s\-]+".join(regex_parts)
    if has_cjk:
        rx = joined
    else:
        rx = r"(?:^|\b)" + joined + r"(?:\b|$)"
    return re.search(rx, ntext) is not None


def match_year_expr(expr: str, year: Optional[int]) -> bool:
    if year is None:
        return False
    s = expr.strip()
    m_rng = re.match(r"^(\d{4})\s*[-:]\s*(\d{4})$", s)
    if m_rng:
        return int(m_rng.group(1)) <= year <= int(m_rng.group(2))
    m_cmp = re.match(r"^(>=|<=|>|<|=)\s*(\d{4})$", s)
    if m_cmp:
        op, y0 = m_cmp.group(1), int(m_cmp.group(2))
        if op == ">=":
            return year >= y0
        if op == "<=":
            return year <= y0
        if op == ">":
            return year > y0
        if op == "<":
            return year < y0
        return year == y0
    if s.isdigit():
        return year == int(s)
    return False


def get_record_fields_map(rec: Dict[str, Any]) -> Dict[str, str]:
    return {
        "title": rec.get("title") or "",
        "abstract": rec.get("abstract") or "",
        "keywords": " ; ".join(rec.get("keywords") or []),
        "full_text": rec.get("full_text") or "",
        "authors": " ; ".join(rec.get("authors") or []),
        "venue": rec.get("venue") or "",
        "language": rec.get("language") or "",
        "doc_type": rec.get("doc_type") or "",
        "sources": " ; ".join(rec.get("sources") or []),
    }


def scope_to_field_names(scope_code: str) -> List[str]:
    sc = (scope_code or "ALL").upper()
    if sc == "TI":
        return ["title"]
    if sc == "AB":
        return ["abstract"]
    if sc in {"TIAB", "TI+AB"}:
        return ["title", "abstract"]
    if sc == "KW":
        return ["keywords"]
    if sc in {"TI+AB+KW", "TIAB+KW"}:
        return ["title", "abstract", "keywords"]
    if sc == "AU":
        return ["authors"]
    if sc == "JO":
        return ["venue"]
    if sc == "LA":
        return ["language"]
    if sc == "PT":
        return ["doc_type"]
    if sc == "DB":
        return ["sources"]
    # Default ALL / TI+AB+KW+FT
    return ["title", "abstract", "keywords", "full_text"]


def eval_ast(
    node: Optional[Dict[str, Any]],
    rec: Dict[str, Any],
    default_scope: str = "TI+AB+KW+FT",
    ignore_field_scope: bool = False,
    ignore_date: bool = False,
    ignore_not: bool = False,
    ignore_lang_type: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    if node is None:
        return False, {"op": "EMPTY", "matched": False}
    op = node["op"]
    fmap = get_record_fields_map(rec)

    if op == "TERM":
        fld = node.get("field")
        val = node["value"]
        is_phrase = bool(node.get("is_phrase"))

        if fld == "PY":
            if ignore_date:
                return True, {"op": "TERM", "expr": ast_to_string(node), "matched": True, "bypassed": "date"}
            ok = match_year_expr(val, rec.get("year"))
            return ok, {"op": "TERM", "expr": ast_to_string(node), "field": "PY", "matched": ok, "record_year": rec.get("year")}

        if fld in {"LA", "PT"}:
            if ignore_lang_type:
                return True, {"op": "TERM", "expr": ast_to_string(node), "matched": True, "bypassed": fld}
            target_field = "language" if fld == "LA" else "doc_type"
            ok = match_pattern_in_text(val, fmap[target_field], is_phrase)
            return ok, {"op": "TERM", "expr": ast_to_string(node), "field": fld, "matched": ok}

        if fld == "DB":
            ok = match_pattern_in_text(val, fmap["sources"], is_phrase)
            return ok, {"op": "TERM", "expr": ast_to_string(node), "field": "DB", "matched": ok}

        if ignore_field_scope:
            fields_to_search = ["title", "abstract", "keywords", "full_text"]
        elif fld:
            fields_to_search = scope_to_field_names(fld)
        else:
            fields_to_search = scope_to_field_names(default_scope)

        matched_in = [fn for fn in fields_to_search if match_pattern_in_text(val, fmap[fn], is_phrase)]
        ok = len(matched_in) > 0
        return ok, {
            "op": "TERM",
            "expr": ast_to_string(node),
            "field": fld or default_scope,
            "matched": ok,
            "matched_fields": matched_in,
        }

    if op == "NOT":
        if ignore_not:
            return True, {"op": "NOT", "expr": ast_to_string(node), "matched": True, "bypassed": "NOT"}
        child_ok, child_trace = eval_ast(
            node["child"],
            rec,
            default_scope=default_scope,
            ignore_field_scope=ignore_field_scope,
            ignore_date=ignore_date,
            ignore_not=ignore_not,
            ignore_lang_type=ignore_lang_type,
        )
        ok = not child_ok
        triggered = extract_matched_terms_from_trace(child_trace) if child_ok else []
        return ok, {
            "op": "NOT",
            "expr": ast_to_string(node),
            "matched": ok,
            "excluded_by_terms": triggered,
            "child": child_trace,
        }

    if op == "AND":
        child_traces = []
        passed = []
        failed = []
        all_ok = True
        for c in node["children"]:
            c_ok, c_tr = eval_ast(
                c,
                rec,
                default_scope=default_scope,
                ignore_field_scope=ignore_field_scope,
                ignore_date=ignore_date,
                ignore_not=ignore_not,
                ignore_lang_type=ignore_lang_type,
            )
            child_traces.append(c_tr)
            if c_ok:
                passed.append(ast_to_string(c))
            else:
                failed.append(ast_to_string(c))
                all_ok = False
        return all_ok, {
            "op": "AND",
            "matched": all_ok,
            "passed_branches": passed,
            "failed_branches": failed,
            "children": child_traces,
        }

    if op == "OR":
        child_traces = []
        matched_terms = []
        any_ok = False
        for c in node["children"]:
            c_ok, c_tr = eval_ast(
                c,
                rec,
                default_scope=default_scope,
                ignore_field_scope=ignore_field_scope,
                ignore_date=ignore_date,
                ignore_not=ignore_not,
                ignore_lang_type=ignore_lang_type,
            )
            child_traces.append(c_tr)
            if c_ok:
                any_ok = True
                matched_terms.append(ast_to_string(c))
        return any_ok, {
            "op": "OR",
            "matched": any_ok,
            "matched_branches": matched_terms,
            "children": child_traces,
        }

    return False, {"op": str(op), "matched": False}


def extract_matched_terms_from_trace(trace: Dict[str, Any]) -> List[str]:
    op = trace.get("op")
    if op == "TERM" and trace.get("matched"):
        return [trace.get("expr", "")]
    if op == "NOT" and trace.get("child"):
        return extract_matched_terms_from_trace(trace["child"])
    out: List[str] = []
    for c in trace.get("children", []):
        out.extend(extract_matched_terms_from_trace(c))
    return [x for x in out if x]


def eval_query_on_record(
    query: Dict[str, Any],
    ast: Optional[Dict[str, Any]],
    rec: Dict[str, Any],
    ignore_date: bool = False,
    ignore_field_scope: bool = False,
    ignore_not: bool = False,
    ignore_lang_type: bool = False,
    ignore_database: bool = False,
) -> Tuple[bool, Dict[str, Any]]:
    """Evaluate full query (metadata filters + Boolean AST) on a record."""
    if ast is None:
        return False, {"error": "INVALID_QUERY_AST"}

    # 1. Database check (only enforced if query specifies concrete DBs AND record has concrete non-Unknown sources)
    q_dbs = [d for d in (query.get("databases") or []) if d and d.lower() != "all"]
    rec_srcs = [s for s in (rec.get("sources") or []) if s and s not in {"Unknown", "case.json", "LocalPDF"}]
    if not ignore_database and q_dbs and rec_srcs:
        if not (set(q_dbs) & set(rec_srcs)):
            return False, {
                "blocked_by": "DATABASE_INDEX_GAP",
                "query_databases": q_dbs,
                "record_sources": rec_srcs,
            }

    # 2. Metadata date filter check
    if not ignore_date:
        yr = rec.get("year")
        d_from = query.get("date_from")
        d_to = query.get("date_to")
        if yr is not None:
            if d_from is not None and yr < d_from:
                return False, {"blocked_by": "DATE_FILTER_CUTOFF", "record_year": yr, "date_from": d_from, "date_to": d_to}
            if d_to is not None and yr > d_to:
                return False, {"blocked_by": "DATE_FILTER_CUTOFF", "record_year": yr, "date_from": d_from, "date_to": d_to}

    # 3. Language / doc_type / OA filters
    filters = query.get("filters") or {}
    if not ignore_lang_type and filters:
        lang_req = filters.get("language") or filters.get("languages")
        if lang_req and rec.get("language"):
            allowed_langs = (
                {str(x).lower() for x in lang_req}
                if isinstance(lang_req, list)
                else {x.strip().lower() for x in re.split(r"[;,|]", str(lang_req)) if x.strip()}
            )
            norm_allowed = set()
            for al in allowed_langs:
                norm_allowed.add("en" if al in {"english", "eng"} else ("zh" if al in {"chinese", "chi", "zho"} else al))
            if rec["language"].lower() not in norm_allowed:
                return False, {
                    "blocked_by": "LANGUAGE_OR_PREPRINT_GAP",
                    "record_language": rec["language"],
                    "allowed_languages": sorted(norm_allowed),
                }
        dt_req = filters.get("doc_type") or filters.get("doc_types") or filters.get("pub_type")
        if dt_req and rec.get("doc_type"):
            allowed_dt = (
                [str(x).lower() for x in dt_req]
                if isinstance(dt_req, list)
                else [x.strip().lower() for x in re.split(r"[;,|]", str(dt_req)) if x.strip()]
            )
            rec_dt = rec["doc_type"].lower()
            if not any(ad in rec_dt or rec_dt in ad for ad in allowed_dt):
                is_preprint = any(k in rec_dt for k in ("preprint", "arxiv", "biorxiv", "medrxiv", "conference", "proceeding"))
                return False, {
                    "blocked_by": "LANGUAGE_OR_PREPRINT_GAP" if is_preprint else "DOCUMENT_TYPE_OR_ACCESS_FILTER",
                    "record_doc_type": rec["doc_type"],
                    "allowed_doc_types": allowed_dt,
                }
        if filters.get("open_access_only") and rec.get("is_open_access") is False:
            return False, {"blocked_by": "DOCUMENT_TYPE_OR_ACCESS_FILTER", "record_is_open_access": False}

    # 4. Evaluate Boolean AST
    return eval_ast(
        ast,
        rec,
        default_scope=query.get("field_scope") or "TI+AB+KW+FT",
        ignore_field_scope=ignore_field_scope,
        ignore_date=ignore_date,
        ignore_not=ignore_not,
        ignore_lang_type=ignore_lang_type,
    )


# ---------------------------------------------------------------------------
# Multi-Tier Reference Matching & Root-Cause Attribution
# ---------------------------------------------------------------------------


def match_reference_against_pool(
    ref: Dict[str, Any],
    pool: List[Dict[str, Any]],
    fuzzy_threshold: float = 0.88,
) -> Dict[str, Any]:
    """Match a single frozen reference record against a candidate pool."""
    # Tier 1: Exact canonical persistent identifier match
    for id_field, label in (("doi", "DOI"), ("pmid", "PMID"), ("pmcid", "PMCID"), ("arxiv", "arXiv")):
        rv = ref.get(id_field)
        if not rv:
            continue
        for cand in pool:
            if cand.get(id_field) == rv:
                sim = title_similarity(ref.get("title", ""), cand.get("title", "")) if (ref.get("title") and cand.get("title")) else 1.0
                if sim < 0.65:
                    return {
                        "matched": False,
                        "status": "CONFLICT_ID",
                        "tier": 1,
                        "match_basis": f"conflict_{label.lower()}_title_sim_{sim}",
                        "matched_record_id": cand.get("canonical_id"),
                        "matched_sources": cand.get("sources") or [],
                        "matched_query_ids": cand.get("query_ids") or [],
                        "title_similarity": sim,
                    }
                return {
                    "matched": True,
                    "status": "HIT_EXACT_ID",
                    "tier": 1,
                    "match_basis": f"exact_{label.lower()}:{rv}",
                    "matched_record_id": cand.get("canonical_id"),
                    "matched_sources": cand.get("sources") or [],
                    "matched_query_ids": cand.get("query_ids") or [],
                    "title_similarity": sim,
                }

    # Also check exact explicit input_id match if shared
    if ref.get("input_id"):
        for cand in pool:
            if cand.get("input_id") and cand["input_id"] == ref["input_id"]:
                return {
                    "matched": True,
                    "status": "HIT_EXACT_ID",
                    "tier": 1,
                    "match_basis": f"exact_input_id:{ref['input_id']}",
                    "matched_record_id": cand.get("canonical_id"),
                    "matched_sources": cand.get("sources") or [],
                    "matched_query_ids": cand.get("query_ids") or [],
                    "title_similarity": title_similarity(ref.get("title", ""), cand.get("title", "")),
                }

    # Tier 2: Normalized Title + First Author + Year approximate match
    best_cand = None
    best_sim = 0.0
    best_year_ok = False
    best_author_ok = False

    if ref.get("norm_title"):
        for cand in pool:
            if not cand.get("norm_title"):
                continue
            sim = title_similarity(ref.get("title", ""), cand.get("title", ""))
            if sim > best_sim:
                y1, y2 = ref.get("year"), cand.get("year")
                year_ok = (y1 is None or y2 is None or abs(int(y1) - int(y2)) <= 1)
                a1, a2 = ref.get("first_author_surname") or "", cand.get("first_author_surname") or ""
                author_ok = (not a1 or not a2 or a1 == a2 or a1.startswith(a2) or a2.startswith(a1))
                best_sim = sim
                best_cand = cand
                best_year_ok = year_ok
                best_author_ok = author_ok

    if best_cand is not None:
        if best_sim >= fuzzy_threshold and best_year_ok and best_author_ok:
            # Check conflicting DOI on same title+year
            if ref.get("doi") and best_cand.get("doi") and ref["doi"] != best_cand["doi"]:
                return {
                    "matched": False,
                    "status": "CONFLICT_ID",
                    "tier": 2,
                    "match_basis": f"same_title_sim_{best_sim}_conflicting_doi:{ref['doi']}_vs_{best_cand['doi']}",
                    "matched_record_id": best_cand.get("canonical_id"),
                    "matched_sources": best_cand.get("sources") or [],
                    "matched_query_ids": best_cand.get("query_ids") or [],
                    "title_similarity": best_sim,
                }
            return {
                "matched": True,
                "status": "HIT_FUZZY_TITLE_AUTHOR_YEAR",
                "tier": 2,
                "match_basis": f"fuzzy_title_sim={best_sim:.3f},year_ok={best_year_ok},author_ok={best_author_ok}",
                "matched_record_id": best_cand.get("canonical_id"),
                "matched_sources": best_cand.get("sources") or [],
                "matched_query_ids": best_cand.get("query_ids") or [],
                "title_similarity": best_sim,
            }
        if best_sim >= 0.75 and best_year_ok and best_author_ok:
            # Two papers with distinct valid DOIs and sim < 0.88 are distinct papers on similar topics,
            # not an identifier anomaly; only flag borderline adjudication when at least one lacks DOI
            # or title similarity is very close (>= 0.85).
            both_distinct_dois = bool(ref.get("doi") and best_cand.get("doi") and ref["doi"] != best_cand["doi"])
            if not both_distinct_dois or best_sim >= 0.85:
                return {
                    "matched": False,
                    "status": "NEEDS_ADJUDICATION",
                    "tier": 3,
                    "match_basis": f"borderline_title_sim={best_sim:.3f},year_ok={best_year_ok},author_ok={best_author_ok}",
                    "matched_record_id": best_cand.get("canonical_id"),
                    "matched_sources": best_cand.get("sources") or [],
                    "matched_query_ids": best_cand.get("query_ids") or [],
                    "title_similarity": best_sim,
                }

    return {
        "matched": False,
        "status": "MISSED",
        "tier": 0,
        "match_basis": "no_match_in_retrieved_pool",
        "matched_record_id": None,
        "matched_sources": [],
        "matched_query_ids": [],
        "title_similarity": best_sim,
    }


def extract_candidate_synonyms(ref: Dict[str, Any], query_text: str) -> List[str]:
    """Extract informative domain keywords/phrases from missed paper absent in query."""
    q_norm = norm_text(query_text)
    candidates: List[str] = []
    # 1. Explicit author keywords / MeSH first
    for kw in ref.get("keywords") or []:
        nkw = norm_text(kw)
        if nkw and len(nkw) >= 3 and nkw not in q_norm:
            candidates.append(kw.strip())
    # 2. Distinctive title n-grams (bigrams & unigrams)
    t_toks = [w for w in norm_title(ref.get("title") or "").split() if len(w) >= 3 and w not in STOPWORDS]
    for i in range(len(t_toks) - 1):
        bg = f"{t_toks[i]} {t_toks[i + 1]}"
        if bg not in q_norm and bg not in [c.lower() for c in candidates]:
            candidates.append(bg)
    for w in t_toks:
        if w not in q_norm and w not in [c.lower() for c in candidates]:
            candidates.append(w)
    # Deduplicate while preserving order
    seen: Set[str] = set()
    uniq = []
    for c in candidates:
        cl = c.lower()
        if cl not in seen:
            seen.add(cl)
            uniq.append(c)
    return uniq[:8]


def diagnose_missed_paper(
    ref: Dict[str, Any],
    match_info: Dict[str, Any],
    baseline_queries: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]],
    covered_sources: Set[str],
    import_states: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Mechanically determine primary & secondary omission root causes with proof."""
    causes: List[str] = []
    evidence: List[str] = []
    responsible_qids: List[str] = []
    responsible_fields: Set[str] = set()
    responsible_sources: Set[str] = set()
    date_windows_tested: List[str] = []
    suggested_synonyms: List[str] = []

    rec_sources = [s for s in (ref.get("sources") or []) if s and s not in {"Unknown", "case.json", "LocalPDF"}]

    # Check 0: Identifier / Metadata anomaly
    if match_info.get("status") in {"CONFLICT_ID", "NEEDS_ADJUDICATION"} or any(
        a in (ref.get("anomalies") or []) for a in ("CONFLICT_ID", "MALFORMED_DOI", "MISSING_TITLE")
    ):
        causes.append("IDENTIFIER_OR_METADATA_ANOMALY")
        evidence.append(
            f"Record flagged with status={match_info.get('status')} anomalies={ref.get('anomalies')} basis={match_info.get('match_basis')}"
        )

    # Check 1: Incomplete organizer-local import state / source timeout
    for st in import_states:
        if re.search(r"timeout|fail|partial|truncat|pending|incomplete|error|not_imported", st["state"], re.IGNORECASE):
            src_match = (st["source"] in rec_sources) or (not rec_sources)
            cutoff_yr = None
            m_y = re.search(r"((?:19|20)\d{2})", st.get("cutoff_date") or "")
            if m_y:
                cutoff_yr = int(m_y.group(1))
            yr_affected = (cutoff_yr is not None and ref.get("year") is not None and ref["year"] > cutoff_yr)
            if src_match or yr_affected:
                causes.append("SOURCE_TIMEOUT_OR_IMPORT_STATE")
                responsible_sources.add(st["source"])
                evidence.append(
                    f"Source '{st['source']}' import state='{st['state']}' (batch={st.get('batch_id')}, cutoff={st.get('cutoff_date')}, note={st.get('error')}) covers record source={rec_sources} year={ref.get('year')}."
                )

    # Check 2: Database index gap relative to covered retrieved sources
    if covered_sources and rec_sources and not (set(rec_sources) & covered_sources):
        causes.append("DATABASE_INDEX_GAP")
        responsible_sources.update(rec_sources)
        evidence.append(
            f"Paper provenance source(s) {rec_sources} are absent from retrieved/queried databases {sorted(covered_sources)}."
        )

    # Check 3: Counterfactual Boolean AST diagnostics on every baseline query
    for q, ast, syn_errs in baseline_queries:
        qid = q["query_id"]
        responsible_qids.append(qid)
        responsible_fields.add(q.get("field_scope") or "TI+AB+KW+FT")
        responsible_sources.update(q.get("databases") or [])
        if q.get("date_from") or q.get("date_to"):
            date_windows_tested.append(f"{qid}:{q.get('date_from') or '*'}..{q.get('date_to') or '*'}")

        if ast is None:
            evidence.append(f"{qid}: query has syntax error(s) {syn_errs}, preventing deterministic execution.")
            continue

        base_ok, base_tr = eval_query_on_record(q, ast, ref)
        if base_ok:
            # Query AST actually matches this paper locally, yet paper wasn't in snapshot!
            if "DATABASE_INDEX_GAP" not in causes and "SOURCE_TIMEOUT_OR_IMPORT_STATE" not in causes and "IDENTIFIER_OR_METADATA_ANOMALY" not in causes:
                causes.append("DATABASE_INDEX_GAP")
                evidence.append(
                    f"{qid}: Paper text matches query AST locally, yet was absent from retrieved snapshot -> indicates database/index gap or upstream indexing omission."
                )
            continue

        # Direct metadata blocker checks (with counterfactual verification ignoring database gap so we see ALL causes!)
        if base_tr.get("blocked_by") == "DATABASE_INDEX_GAP":
            causes.append("DATABASE_INDEX_GAP")
            evidence.append(
                f"{qid}: targets {base_tr['query_databases']} but paper is indexed only in {base_tr['record_sources']}."
            )
            # Also evaluate ignoring database so we see if query text itself would have matched
            ok_ign_db, _ = eval_query_on_record(q, ast, ref, ignore_database=True)
            if ok_ign_db:
                evidence.append(f"{qid}: counterfactual ignoring database filter -> HIT (pure DATABASE_INDEX_GAP).")
                continue

        # Counterfactual A: Date filter cutoff (metadata date window OR PY: AST clause)
        ok_no_date, _ = eval_query_on_record(q, ast, ref, ignore_date=True, ignore_database=True)
        has_date_violation = base_tr.get("blocked_by") == "DATE_FILTER_CUTOFF"
        if not has_date_violation and ref.get("year") is not None:
            for t in collect_ast_terms(ast):
                if t.get("field") == "PY" and not match_year_expr(t["value"], ref.get("year")):
                    has_date_violation = True
                    break
        if has_date_violation:
            causes.append("DATE_FILTER_CUTOFF")
            if ok_no_date:
                evidence.append(
                    f"{qid}: record year={ref.get('year')} falls outside query date window ({q.get('date_from')}..{q.get('date_to')} / PY clause); counterfactual lifting date filter -> HIT."
                )
            else:
                evidence.append(
                    f"{qid}: record year={ref.get('year')} falls outside query date window ({q.get('date_from')}..{q.get('date_to')} / PY clause)."
                )

        # Counterfactual B: NOT exclusion collateral
        ok_no_not, _ = eval_query_on_record(q, ast, ref, ignore_not=True, ignore_date=True, ignore_database=True)
        # Check if any NOT subtree fired in trace
        not_triggered: List[str] = []

        def _find_nots(tr: Dict[str, Any]) -> None:
            if tr.get("op") == "NOT" and tr.get("excluded_by_terms"):
                not_triggered.extend(tr["excluded_by_terms"])
            if tr.get("child"):
                _find_nots(tr["child"])
            for ch in tr.get("children", []):
                _find_nots(ch)

        _, tr_ign_db_date = eval_query_on_record(q, ast, ref, ignore_date=True, ignore_database=True)
        _find_nots(tr_ign_db_date)
        if not_triggered and ok_no_not:
            causes.append("NOT_EXCLUSION_COLLATERAL")
            evidence.append(
                f"{qid}: Boolean NOT clause collaterally excluded paper on matched term(s) {sorted(set(not_triggered))}; counterfactual removing NOT -> HIT."
            )

        # Counterfactual C: Field scope too narrow (e.g., TI: -> TI+AB+KW+FT)
        ok_wide, tr_wide = eval_query_on_record(
            q, ast, ref, ignore_field_scope=True, ignore_date=True, ignore_database=True
        )
        ok_strict_field, _ = eval_query_on_record(
            q, ast, ref, ignore_field_scope=False, ignore_date=True, ignore_database=True
        )
        if not ok_strict_field and ok_wide:
            # Find which fields outside the strict scope matched
            matched_fields_set: Set[str] = set()

            def _collect_mfields(tr: Dict[str, Any]) -> None:
                for mf in tr.get("matched_fields", []):
                    matched_fields_set.add(mf)
                if tr.get("child"):
                    _collect_mfields(tr["child"])
                for ch in tr.get("children", []):
                    _collect_mfields(ch)

            _collect_mfields(tr_wide)
            causes.append("FIELD_SCOPE_TOO_NARROW")
            evidence.append(
                f"{qid}: field scope '{q.get('field_scope')}' (or field-qualified term) missed paper; counterfactual widening to TI+AB+KW+FT -> HIT (terms found in {sorted(matched_fields_set)})."
            )

        # Counterfactual D: Language / preprint / doc_type / OA filter
        if base_tr.get("blocked_by") in {"LANGUAGE_OR_PREPRINT_GAP", "DOCUMENT_TYPE_OR_ACCESS_FILTER"}:
            causes.append(base_tr["blocked_by"])
            evidence.append(f"{qid}: metadata filter blocked record: {base_tr}.")
        else:
            ok_no_lt, _ = eval_query_on_record(
                q, ast, ref, ignore_lang_type=True, ignore_date=True, ignore_database=True
            )
            if not ok_strict_field and ok_no_lt and not ok_wide:
                # Determine whether LA or PT term caused it
                has_la = any(t.get("field") == "LA" for t in collect_ast_terms(ast))
                c_code = "LANGUAGE_OR_PREPRINT_GAP" if has_la else "DOCUMENT_TYPE_OR_ACCESS_FILTER"
                causes.append(c_code)
                evidence.append(
                    f"{qid}: query LA:/PT: qualifier blocked record (lang={ref.get('language')}, type={ref.get('doc_type')}); counterfactual lifting qualifier -> HIT."
                )

        # Counterfactual E: Over-restrictive AND vs Missing Synonym
        if not ok_wide and not ok_no_not:
            blocks = flatten_and_blocks(ast)
            non_filter_blocks = [
                b
                for b in blocks
                if not (b["op"] == "TERM" and b.get("field") in {"PY", "LA", "PT", "DB"}) and b["op"] != "NOT"
            ]
            passed_b = []
            failed_b = []
            failed_meta = []
            for b_idx, b in enumerate(non_filter_blocks):
                bok, _ = eval_ast(b, ref, default_scope="TI+AB+KW+FT", ignore_field_scope=True)
                if bok:
                    passed_b.append(ast_to_string(b))
                else:
                    failed_b.append(ast_to_string(b))
                    failed_meta.append((b_idx, b))
            syns = extract_candidate_synonyms(ref, q["query_string"])
            suggested_synonyms.extend(syns)

            if len(non_filter_blocks) >= 2 and passed_b and failed_b:
                # Principled IR distinction:
                # - Failing an OR synonym group or the primary (idx==0) concept block => MISSING_SYNONYM
                # - Passing core/earlier blocks (>=2 passed out of >=3) and failing only narrow trailing TERM facet(s) => OVER_RESTRICTIVE_AND
                failed_core_or_synonym_group = any(
                    (b_idx == 0 or b["op"] == "OR") for b_idx, b in failed_meta
                )
                if len(non_filter_blocks) >= 3 and len(passed_b) >= 2 and not failed_core_or_synonym_group:
                    causes.append("OVER_RESTRICTIVE_AND")
                    causes.append("MISSING_SYNONYM")
                else:
                    causes.append("MISSING_SYNONYM")
                    causes.append("OVER_RESTRICTIVE_AND")
                evidence.append(
                    f"{qid}: passed AND block(s) {passed_b} but failed block(s) {failed_b} across TI+AB+KW+FT. Absent paper terms/keywords: {syns[:5]}."
                )
            elif failed_b:
                causes.append("MISSING_SYNONYM")
                evidence.append(
                    f"{qid}: failed query term block(s) {failed_b} across TI+AB+KW+FT. Candidate missing synonyms from paper: {syns[:5]}."
                )

    # Deduplicate causes preserving priority order
    ordered_causes: List[str] = []
    for c in causes:
        if c not in ordered_causes:
            ordered_causes.append(c)
    if not ordered_causes:
        ordered_causes = ["MISSING_SYNONYM"]
        evidence.append("No baseline query metadata/AST matched; default classification MISSING_SYNONYM (requires query inspection).")

    primary = ordered_causes[0]
    secondary = ordered_causes[1:]
    locally_actionable = primary not in {"DATABASE_INDEX_GAP", "SOURCE_TIMEOUT_OR_IMPORT_STATE"}

    rec_action_map = {
        "MISSING_SYNONYM": f"Add OR synonyms from paper ({suggested_synonyms[:4]}) to failing query block.",
        "OVER_RESTRICTIVE_AND": "Relax non-essential AND concept block or broaden its synonym list.",
        "NOT_EXCLUSION_COLLATERAL": "Remove or narrow the collateral Boolean NOT term.",
        "FIELD_SCOPE_TOO_NARROW": "Widen field scope from Title-only (TI:) to Title+Abstract+Keywords (TIAB:/KW:).",
        "DATE_FILTER_CUTOFF": f"Extend query date window to include year {ref.get('year')}.",
        "DATABASE_INDEX_GAP": f"Expand search to missing source(s) {rec_sources or ['external DB']} [NOT_EXECUTED_OFFLINE] or run local citation snowballing.",
        "SOURCE_TIMEOUT_OR_IMPORT_STATE": "Re-run failed/truncated import batch when source access is restored [NOT_EXECUTED_OFFLINE].",
        "IDENTIFIER_OR_METADATA_ANOMALY": "Resolve conflicting/malformed identifier via manual adjudication and normalized title+author+year verification.",
        "LANGUAGE_OR_PREPRINT_GAP": "Lift language/preprint exclusion filter and add cross-lingual / preprint sources.",
        "DOCUMENT_TYPE_OR_ACCESS_FILTER": "Broaden document-type or open-access filter so eligible non-OA/variant formats are retained.",
    }

    return {
        "ref_id": ref["canonical_id"],
        "doi": ref.get("doi") or "",
        "pmid": ref.get("pmid") or "",
        "title": ref.get("title") or "",
        "year": ref.get("year"),
        "eligibility": ref.get("eligibility") or "ELIGIBLE",
        "primary_cause": primary,
        "secondary_causes": secondary,
        "responsible_query_ids": sorted(set(responsible_qids)),
        "responsible_field_scope": sorted(responsible_fields),
        "responsible_sources": sorted(responsible_sources),
        "date_windows_tested": date_windows_tested,
        "suggested_missing_terms": list(dict.fromkeys(suggested_synonyms))[:6],
        "locally_actionable": locally_actionable,
        "counterfactual_evidence": evidence,
        "recommended_action": rec_action_map.get(primary, "Inspect query and source scope."),
    }


def run_press_2015_audit(
    queries: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]],
    covered_sources: Set[str],
    import_states: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Deterministic structural PRESS 2015 search quality audit."""
    findings: List[Dict[str, Any]] = []
    for q, ast, errs in queries:
        qid = q["query_id"]
        qstr = q["query_string"]
        q_issues: List[Dict[str, str]] = []

        if errs:
            q_issues.append({"press_id": "PRESS-5", "severity": "HIGH", "detail": f"Boolean syntax errors: {errs}"})

        if ast is not None:
            terms = collect_ast_terms(ast)
            blocks = flatten_and_blocks(ast)
            if len(blocks) >= 4:
                q_issues.append(
                    {"press_id": "PRESS-1", "severity": "MEDIUM", "detail": f"Query has {len(blocks)} top-level AND blocks; high risk of over-restriction."}
                )
            has_not = "NOT" in qstr.upper()
            if has_not:
                q_issues.append(
                    {"press_id": "PRESS-2", "severity": "MEDIUM", "detail": "Query uses Boolean NOT; verify against collateral exclusion of relevant studies."}
                )
            has_mesh_kw = any((t.get("field") in {"KW"}) for t in terms)
            if not has_mesh_kw:
                q_issues.append(
                    {"press_id": "PRESS-3", "severity": "LOW", "detail": "No explicit controlled-vocabulary / keyword tag (MH:/KW:/[mh]) detected."}
                )
            only_title = (q.get("field_scope", "").upper() == "TI") or (
                terms and all((t.get("field") == "TI") for t in terms if t.get("field") not in {"PY", "LA", "PT", "DB"})
            )
            if only_title:
                q_issues.append(
                    {"press_id": "PRESS-4", "severity": "HIGH", "detail": "Search is restricted to Title-only (TI:); high omission risk when concepts appear in Abstract/Keywords."}
                )
            has_or = "OR" in qstr.upper()
            has_wild = "*" in qstr or "?" in qstr
            if not has_or and not has_wild:
                q_issues.append(
                    {"press_id": "PRESS-4", "severity": "MEDIUM", "detail": "No OR synonym groups or wildcards (*) found; low lexical sensitivity."}
                )
            if q.get("date_from") or q.get("date_to") or q.get("filters"):
                q_issues.append(
                    {
                        "press_id": "PRESS-6",
                        "severity": "INFO",
                        "detail": f"Active limits/filters detected (date={q.get('date_from')}..{q.get('date_to')}, filters={q.get('filters')}); verify justification.",
                    }
                )
        findings.append({"query_id": qid, "syntax_valid": len(errs) == 0, "syntax_errors": errs, "issues": q_issues})

    corpus_level_risks: List[str] = []
    if len(covered_sources) <= 1:
        corpus_level_risks.append(
            f"Single-source coverage risk: only {len(covered_sources)} database/source ({sorted(covered_sources)}) observed in retrieved snapshots."
        )
    inc_states = [
        st for st in import_states if re.search(r"timeout|fail|partial|truncat|pending|incomplete|error", st["state"], re.IGNORECASE)
    ]
    if inc_states:
        inc_labels = [f"{s['source']}:{s['state']}" for s in inc_states]
        corpus_level_risks.append(
            f"Incomplete local import state(s) detected: {inc_labels}."
        )
    return {"per_query": findings, "corpus_level_risks": corpus_level_risks}


def build_auto_revised_query(
    baseline_queries: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]],
    omission_diagnoses: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Deterministically propose a remediated Boolean query targeting diagnosed local causes."""
    if not baseline_queries or not omission_diagnoses:
        return None
    actionable = [d for d in omission_diagnoses if d.get("locally_actionable")]
    if not actionable:
        return None

    base_q, base_ast, _ = baseline_queries[0]
    if base_ast is None:
        return None

    causes_present = {d["primary_cause"] for d in actionable}
    for d in actionable:
        causes_present.update(d.get("secondary_causes") or [])

    # Start from non-NOT, non-PY blocks if lifting NOT / date / field scope
    blocks = flatten_and_blocks(base_ast)
    kept_blocks: List[str] = []
    for b in blocks:
        if b["op"] == "NOT" and "NOT_EXCLUSION_COLLATERAL" in causes_present:
            continue
        if b["op"] == "TERM" and b.get("field") == "PY" and "DATE_FILTER_CUTOFF" in causes_present:
            continue
        if b["op"] == "TERM" and b.get("field") in {"LA", "PT"} and (
            {"LANGUAGE_OR_PREPRINT_GAP", "DOCUMENT_TYPE_OR_ACCESS_FILTER"} & causes_present
        ):
            continue
        b_str = ast_to_string(b)
        if "FIELD_SCOPE_TOO_NARROW" in causes_present:
            b_str = re.sub(r"\b(?:TI|TITLE):", "", b_str, flags=re.IGNORECASE)
        kept_blocks.append(b_str)

    # Collect missing synonyms from missed papers for synonym/AND causes
    extra_syns: List[str] = []
    for d in actionable:
        if d["primary_cause"] in {"MISSING_SYNONYM", "OVER_RESTRICTIVE_AND"}:
            for syn in d.get("suggested_missing_terms") or []:
                if syn not in extra_syns:
                    extra_syns.append(syn)
                if len(extra_syns) >= 6:
                    break

    if not kept_blocks:
        kept_blocks = [re.sub(r"\b(?:TI|TITLE):", "", base_q["query_string"], flags=re.IGNORECASE)]

    if extra_syns:
        syn_clause = " OR ".join(f'"{s}"' if " " in s else s for s in extra_syns)
        if len(kept_blocks) >= 2:
            # Broaden the last (most restrictive) concept block with OR synonyms
            kept_blocks[-1] = f"({kept_blocks[-1]} OR {syn_clause})"
        else:
            kept_blocks[0] = f"({kept_blocks[0]} OR {syn_clause})"

    revised_str = " AND ".join(kept_blocks)
    # Expand date window to encompass missed papers if DATE_FILTER_CUTOFF
    d_from = base_q.get("date_from")
    d_to = base_q.get("date_to")
    if "DATE_FILTER_CUTOFF" in causes_present:
        missed_years = [d["year"] for d in actionable if d.get("year") is not None]
        if missed_years:
            if d_from is not None:
                d_from = min(d_from, min(missed_years))
            if d_to is not None:
                d_to = max(d_to, max(missed_years))

    new_filters = dict(base_q.get("filters") or {})
    if "LANGUAGE_OR_PREPRINT_GAP" in causes_present:
        new_filters.pop("language", None)
        new_filters.pop("languages", None)
    if "DOCUMENT_TYPE_OR_ACCESS_FILTER" in causes_present or "LANGUAGE_OR_PREPRINT_GAP" in causes_present:
        new_filters.pop("doc_type", None)
        new_filters.pop("doc_types", None)
        new_filters.pop("pub_type", None)
        new_filters.pop("open_access_only", None)

    return {
        "query_id": "S_AUTO_1",
        "query_string": revised_str,
        "databases": base_q.get("databases") or ["All"],
        "field_scope": "TI+AB+KW+FT",
        "date_from": d_from,
        "date_to": d_to,
        "filters": new_filters,
        "stage": "supplementary",
        "iteration": 2,
        "target_causes": sorted(causes_present),
        "execution_status": "AUTO_PROPOSED_LOCAL_SIMULATION",
        "locator": "auto_proposed_from_omission_diagnosis",
    }


def run_reference_graph_snowball(
    baseline_hit_refs: List[Dict[str, Any]],
    all_refs: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    hops: int = 1,
) -> Dict[str, Any]:
    """Run local backward+forward citation snowballing over retained reference graph."""
    if not edges or not baseline_hit_refs:
        return {"executed": False, "hops": hops, "recovered_ref_ids": [], "paths": []}

    # Build bidirectional adjacency over normalized DOI / IDs
    adj: Dict[str, Set[Tuple[str, str, str]]] = collections.defaultdict(set)
    for e in edges:
        u = (e.get("citing_doi") or e.get("citing_id") or "").lower()
        v = (e.get("cited_doi") or e.get("cited_id") or "").lower()
        if u and v:
            adj[u].add((v, "backward_ref", e.get("locator", "")))
            adj[v].add((u, "forward_cit", e.get("locator", "")))

    def keys_for(rec: Dict[str, Any]) -> Set[str]:
        ks = set()
        for f in ("doi", "pmid", "pmcid", "arxiv", "canonical_id", "input_id"):
            val = rec.get(f)
            if val:
                ks.add(str(val).lower())
        if rec.get("norm_title"):
            ks.add(rec["norm_title"][:60])
        return ks

    frontier: Set[str] = set()
    seed_map: Dict[str, str] = {}
    for r in baseline_hit_refs:
        for k in keys_for(r):
            frontier.add(k)
            seed_map[k] = r["canonical_id"]

    visited: Set[str] = set(frontier)
    discovered_via: Dict[str, Dict[str, Any]] = {}

    for hop in range(1, hops + 1):
        next_frontier: Set[str] = set()
        for node in list(frontier):
            for nbr, direction, loc in adj.get(node, set()):
                if nbr not in visited:
                    visited.add(nbr)
                    next_frontier.add(nbr)
                    discovered_via[nbr] = {
                        "from_key": node,
                        "from_ref_id": seed_map.get(node, node),
                        "direction": direction,
                        "hop": hop,
                        "edge_locator": loc,
                    }
        frontier = next_frontier

    hit_ids = {r["canonical_id"] for r in baseline_hit_refs}
    recovered: List[str] = []
    paths: List[Dict[str, Any]] = []
    for ref in all_refs:
        if ref["canonical_id"] in hit_ids:
            continue
        rkeys = keys_for(ref)
        matched_k = next((k for k in rkeys if k in discovered_via), None)
        if matched_k:
            recovered.append(ref["canonical_id"])
            paths.append(
                {
                    "recovered_ref_id": ref["canonical_id"],
                    "recovered_doi": ref.get("doi") or "",
                    "via": discovered_via[matched_k],
                }
            )
    return {
        "executed": True,
        "hops": hops,
        "graph_edges_used": len(edges),
        "recovered_ref_ids": sorted(set(recovered)),
        "paths": paths,
    }


def build_distribution_gaps(
    ref_records: List[Dict[str, Any]],
    ret_records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    def hist(recs: List[Dict[str, Any]], key: str) -> Dict[str, int]:
        c: collections.Counter = collections.Counter()
        for r in recs:
            v = r.get(key)
            label = str(v) if v not in (None, "") else "UNKNOWN"
            c[label] += 1
        return dict(sorted(c.items()))

    ref_years = hist(ref_records, "year")
    ret_years = hist(ret_records, "year")
    missing_years = sorted(y for y in ref_years if y != "UNKNOWN" and y not in ret_years)

    ref_langs = hist(ref_records, "language")
    ret_langs = hist(ret_records, "language")
    missing_langs = sorted(l for l in ref_langs if l != "UNKNOWN" and l not in ret_langs)

    ref_types = hist(ref_records, "doc_type")
    ret_types = hist(ret_records, "doc_type")

    ref_venues = hist(ref_records, "venue")
    ret_venues = hist(ret_records, "venue")
    missing_venues = sorted(v for v in ref_venues if v != "UNKNOWN" and v not in ret_venues)

    return {
        "year_distribution": {"reference": ref_years, "retrieved": ret_years, "reference_years_absent_in_retrieved": missing_years},
        "language_distribution": {"reference": ref_langs, "retrieved": ret_langs, "reference_languages_absent_in_retrieved": missing_langs},
        "doc_type_distribution": {"reference": ref_types, "retrieved": ret_types},
        "venue_distribution": {"reference_venues_absent_in_retrieved": missing_venues[:20]},
    }


def extract_contract_keys(output_contract: Any) -> List[str]:
    if not output_contract:
        return []
    if isinstance(output_contract, list):
        return [str(x) for x in output_contract if isinstance(x, str)]
    if isinstance(output_contract, dict):
        if isinstance(output_contract.get("required"), list):
            return [str(x) for x in output_contract["required"]]
        if isinstance(output_contract.get("required_fields"), list):
            return [str(x) for x in output_contract["required_fields"]]
        if isinstance(output_contract.get("fields"), dict):
            return list(output_contract["fields"].keys())
        if isinstance(output_contract.get("fields"), list):
            return [str(x) for x in output_contract["fields"]]
        if isinstance(output_contract.get("properties"), dict):
            return list(output_contract["properties"].keys())
        return [k for k in output_contract.keys() if k not in {"type", "description", "title", "schema"}]
    return []


def write_stage2_checkpoint(
    checkpoint_path: Path,
    case_id: str,
    output_contract: Any,
    audit_report: Dict[str, Any],
    search_index: Dict[str, Any],
) -> None:
    """Write an honest, schema-valid Stage-2 early checkpoint to /app/output/result.json."""
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    cov = audit_report["baseline_coverage"]
    delta_final = audit_report["supplementary_delta"][-1] if audit_report["supplementary_delta"] else None

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": "partial_checkpoint",
        "reference_set_version": audit_report["reference_set_version"],
        "execution_mode": audit_report["execution_mode"],
        "coverage_summary": {
            "reference_set_total": cov["reference_set_total"],
            "reference_set_eligible": cov["reference_set_eligible"],
            "baseline_hits_eligible": cov["hits_eligible"],
            "baseline_misses_eligible": cov["misses_eligible"],
            "baseline_coverage_rate_pct": cov["coverage_rate_eligible_pct"],
            "baseline_omission_rate_pct": cov["omission_rate_eligible_pct"],
            "post_supplementary_hits_eligible": delta_final["cumulative_hits_eligible"] if delta_final else cov["hits_eligible"],
            "post_supplementary_coverage_rate_pct": delta_final["recall_after_pct"] if delta_final else cov["coverage_rate_eligible_pct"],
            "recall_gain_pp": (
                round(delta_final["recall_after_pct"] - cov["coverage_rate_eligible_pct"], 2)
                if (delta_final and isinstance(cov["coverage_rate_eligible_pct"], (int, float)) and isinstance(delta_final["recall_after_pct"], (int, float)))
                else "[NOT_REPORTED: no_gold_seed_set]"
            ),
            "stopping_decision": audit_report["stopping_decision"],
        },
        "hit_miss_ledger": audit_report["per_item_ledger"],
        "omission_analysis": {
            "cause_distribution": audit_report["omission_cause_distribution"],
            "missed_paper_diagnoses": audit_report["omission_diagnoses"],
        },
        "supplementary_retrieval": {
            "iterations": audit_report["supplementary_delta"],
            "reference_graph_snowball": audit_report["reference_graph_snowball"],
            "residual_omissions": audit_report["residual_omissions"],
        },
        "database_overlap": audit_report["database_overlap"],
        "press_audit": audit_report["press_2015_audit"],
        "audit_sample": audit_report["closed_loop_audit_sample"],
        "sources": [
            {
                "source": src,
                "retrieved_records": info["retrieved_record_count"],
                "provenance": "local_input_snapshot",
            }
            for src, info in sorted((search_index.get("source_summary") or {}).items())
        ],
        "uncertainty": audit_report["uncertainty_and_limits"],
        "change_records": [
            {
                "stage": "stage_2_checkpoint",
                "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "summary": "Deterministic coverage measurement, counterfactual omission attribution, and local supplementary simulation checkpointed before narrative synthesis and Stage-4 grounding verification.",
            }
        ],
    }

    # Guarantee every required output_contract key exists with grounded values
    req_keys = extract_contract_keys(output_contract)
    alias_lookup = {
        "coverage_rate": cov["coverage_rate_eligible_pct"],
        "recall": cov["coverage_rate_eligible_pct"],
        "omission_rate": cov["omission_rate_eligible_pct"],
        "reference_set": [
            {
                "ref_id": r["canonical_id"],
                "doi": r.get("doi", ""),
                "title": r.get("title", ""),
                "year": r.get("year"),
                "eligibility": r.get("eligibility", "ELIGIBLE"),
            }
            for r in search_index.get("reference_set", [])
        ],
        "missed_papers": audit_report["omission_diagnoses"],
        "omission_causes": audit_report["omission_cause_distribution"],
        "before_after_delta": audit_report["supplementary_delta"],
        "supplementary_queries": audit_report["supplementary_queries_evaluated"],
        "queries": audit_report["baseline_queries_evaluated"],
        "residual_omissions": audit_report["residual_omissions"],
        "stopping_decision": audit_report["stopping_decision"],
        "retrieved_results": [
            {
                "record_id": r["canonical_id"],
                "doi": r.get("doi", ""),
                "title": r.get("title", ""),
                "year": r.get("year"),
                "sources": r.get("sources", []),
                "locators": r.get("locators", []),
            }
            for r in search_index.get("retrieved_records", [])[:200]
        ],
        "evidence": audit_report["omission_diagnoses"],
    }
    for k in req_keys:
        if k not in result:
            if k in alias_lookup:
                result[k] = alias_lookup[k]
            else:
                result[k] = {
                    "status": "PENDING_FINAL_SYNTHESIS",
                    "source_audit_ref": "/app/work/coverage_audit.json",
                }

    checkpoint_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 2: Deterministic coverage measurement, Boolean AST diagnosis & supplementary delta simulator."
    )
    ap.add_argument("--index", required=True, help="Path to /app/work/search_index.json.")
    ap.add_argument("--work-dir", required=True, help="Working directory to write coverage_audit.json.")
    ap.add_argument("--case-json", default=None, help="Optional /input/case.json for output_contract checkpointing.")
    ap.add_argument("--queries-json", default=None, help="Optional JSON file with additional baseline/supplementary queries.")
    ap.add_argument("--revised-queries-json", default=None, help="Optional JSON file with revised/supplementary queries.")
    ap.add_argument("--baseline-query", action="append", default=[], help="Optional inline baseline Boolean query string.")
    ap.add_argument("--revised-query", action="append", default=[], help="Optional inline revised Boolean query string.")
    ap.add_argument("--fuzzy-threshold", type=float, default=0.88, help="Title similarity threshold for Tier-2 fuzzy match.")
    ap.add_argument("--snowball-hops", type=int, default=1, help="Citation snowballing hops over local retained reference graph.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2 early checkpoint (e.g. /app/output/result.json).")
    args = ap.parse_args()

    index_path = Path(args.index).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    search_index = json.loads(index_path.read_text(encoding="utf-8", errors="replace"))
    case_id = search_index.get("case_id", "UNKNOWN_CASE_ID")
    output_contract = None
    if args.case_json and Path(args.case_json).is_file():
        cdata = json.loads(Path(args.case_json).read_text(encoding="utf-8", errors="replace"))
        case_id = str(cdata.get("case_id") or case_id)
        output_contract = cdata.get("output_contract")
    elif (work_dir / "case_brief.json").is_file():
        cbrief = json.loads((work_dir / "case_brief.json").read_text(encoding="utf-8", errors="replace"))
        output_contract = cbrief.get("output_contract")

    ref_set: List[Dict[str, Any]] = search_index.get("reference_set") or []
    ret_records: List[Dict[str, Any]] = search_index.get("retrieved_records") or []
    corpus_docs: List[Dict[str, Any]] = search_index.get("corpus_documents") or []
    all_queries: List[Dict[str, Any]] = list(search_index.get("queries") or [])
    edges: List[Dict[str, Any]] = search_index.get("reference_graph") or []
    import_states: List[Dict[str, Any]] = search_index.get("import_states") or []

    # Load optional CLI queries
    for qfile, forced_stage in ((args.queries_json, None), (args.revised_queries_json, "supplementary")):
        if qfile and Path(qfile).is_file():
            qraw = json.loads(Path(qfile).read_text(encoding="utf-8", errors="replace"))
            qlist = qraw if isinstance(qraw, list) else (qraw.get("queries") or qraw.get("supplementary_queries") or [qraw])
            for idx, item in enumerate(qlist, start=1):
                if isinstance(item, dict) and (item.get("query_string") or item.get("query")):
                    q_entry = dict(item)
                    q_entry.setdefault("query_id", f"S_CLI_{idx}" if forced_stage == "supplementary" else f"Q_CLI_{idx}")
                    q_entry["query_string"] = q_entry.get("query_string") or q_entry.get("query")
                    q_entry.setdefault("databases", ["All"])
                    q_entry.setdefault("field_scope", "TI+AB+KW+FT")
                    q_entry["stage"] = forced_stage or q_entry.get("stage", "baseline")
                    q_entry.setdefault("iteration", 2 if q_entry["stage"] == "supplementary" else 1)
                    q_entry.setdefault("filters", {})
                    q_entry.setdefault("locator", str(qfile))
                    all_queries.append(q_entry)

    for idx, qstr in enumerate(args.baseline_query, start=1):
        all_queries.append(
            {
                "query_id": f"Q_ARG_{idx}",
                "query_string": qstr,
                "databases": ["All"],
                "field_scope": "TI+AB+KW+FT",
                "date_from": None,
                "date_to": None,
                "filters": {},
                "stage": "baseline",
                "iteration": 1,
                "locator": "cli:--baseline-query",
            }
        )
    for idx, qstr in enumerate(args.revised_query, start=1):
        all_queries.append(
            {
                "query_id": f"S_ARG_{idx}",
                "query_string": qstr,
                "databases": ["All"],
                "field_scope": "TI+AB+KW+FT",
                "date_from": None,
                "date_to": None,
                "filters": {},
                "stage": "supplementary",
                "iteration": 2,
                "locator": "cli:--revised-query",
            }
        )

    baseline_q_raw = [q for q in all_queries if q.get("stage", "baseline") == "baseline"]
    supp_q_raw = [q for q in all_queries if q.get("stage") == "supplementary"]

    baseline_parsed = [(q, *parse_boolean_query(q["query_string"])) for q in baseline_q_raw]
    supp_parsed = [(q, *parse_boolean_query(q["query_string"])) for q in supp_q_raw]

    # Separate baseline vs supplementary retrieved snapshot records if tagged by query_id/iteration
    supp_qids = {q["query_id"] for q in supp_q_raw}
    baseline_ret_pool: List[Dict[str, Any]] = []
    supp_ret_by_qid: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    for rec in ret_records:
        rqids = set(rec.get("query_ids") or [])
        riters = set(rec.get("iterations") or [])
        is_supp_only = (bool(rqids) and rqids.issubset(supp_qids)) or (
            bool(riters) and all(x.isdigit() and int(x) > 1 for x in riters)
        )
        if is_supp_only:
            for qid in rqids or {"S_SNAPSHOT"}:
                supp_ret_by_qid[qid].append(rec)
        else:
            baseline_ret_pool.append(rec)

    # Build unified local simulation universe (deduplicated by DOI/norm_title) for AST evaluation
    sim_universe: List[Dict[str, Any]] = []
    seen_sim_keys: Set[str] = set()
    for pool_list in (ret_records, corpus_docs, ref_set):
        for r in pool_list:
            k = r.get("doi") or r.get("pmid") or r.get("arxiv") or r.get("norm_title") or r.get("canonical_id")
            if k and k not in seen_sim_keys:
                seen_sim_keys.add(k)
                sim_universe.append(r)

    # Determine execution mode: Snapshot Verified vs Local Corpus Simulation
    if baseline_ret_pool:
        execution_mode = "LOCAL_SNAPSHOT_VERIFIED"
        effective_baseline_pool = baseline_ret_pool
    elif baseline_parsed and sim_universe:
        execution_mode = "LOCAL_CORPUS_SIMULATION"
        effective_baseline_pool = []
        for rec in sim_universe:
            matched_qids = []
            for q, ast, _ in baseline_parsed:
                if ast is None:
                    continue
                ok, _ = eval_query_on_record(q, ast, rec)
                if ok:
                    matched_qids.append(q["query_id"])
            if matched_qids:
                r_copy = dict(rec)
                r_copy["query_ids"] = sorted(set((rec.get("query_ids") or []) + matched_qids))
                effective_baseline_pool.append(r_copy)
    else:
        execution_mode = "LOCAL_SNAPSHOT_VERIFIED" if ret_records else "LOCAL_CORPUS_SIMULATION"
        effective_baseline_pool = baseline_ret_pool

    covered_sources: Set[str] = set()
    for r in effective_baseline_pool:
        for s in r.get("sources") or []:
            if s and s not in {"Unknown", "case.json"}:
                covered_sources.add(s)
    for q, _, _ in baseline_parsed:
        for db in q.get("databases") or []:
            if db and db.lower() != "all":
                covered_sources.add(db)

    # ------------------------------------------------------------------
    # Baseline Coverage Measurement against Frozen Reference Set
    # ------------------------------------------------------------------
    per_item_ledger: List[Dict[str, Any]] = []
    omission_diagnoses: List[Dict[str, Any]] = []
    baseline_hit_ref_ids: Set[str] = set()
    baseline_hit_refs_objs: List[Dict[str, Any]] = []
    per_source_ref_hits: Dict[str, Set[str]] = collections.defaultdict(set)

    for ref in ref_set:
        m = match_reference_against_pool(ref, effective_baseline_pool, fuzzy_threshold=args.fuzzy_threshold)
        entry = {
            "ref_id": ref["canonical_id"],
            "doi": ref.get("doi") or "",
            "pmid": ref.get("pmid") or "",
            "arxiv": ref.get("arxiv") or "",
            "title": ref.get("title") or "",
            "year": ref.get("year"),
            "eligibility": ref.get("eligibility") or "ELIGIBLE",
            "anomalies": ref.get("anomalies") or [],
            "inclusion_reason": ref.get("inclusion_reason") or "",
            "locator": (ref.get("locators") or [""])[0],
            "baseline_status": m["status"],
            "match_tier": m["tier"],
            "match_basis": m["match_basis"],
            "matched_record_id": m["matched_record_id"],
            "matched_sources": m["matched_sources"],
            "matched_query_ids": m["matched_query_ids"],
            "title_similarity": m["title_similarity"],
        }
        per_item_ledger.append(entry)
        if m["matched"]:
            baseline_hit_ref_ids.add(ref["canonical_id"])
            baseline_hit_refs_objs.append(ref)
            for s in m["matched_sources"]:
                if s and s != "Unknown":
                    per_source_ref_hits[s].add(ref["canonical_id"])
        else:
            diag = diagnose_missed_paper(ref, m, baseline_parsed, covered_sources, import_states)
            omission_diagnoses.append(diag)
            entry["primary_omission_cause"] = diag["primary_cause"]
            entry["secondary_omission_causes"] = diag["secondary_causes"]

    # Compute exact denominator & recall metrics (NEVER from retrieved hits!)
    total_ref = len(ref_set)
    eligible_refs = [r for r in ref_set if r.get("eligibility") != "FLAGGED_RETRACTED"]
    eligible_ids = {r["canonical_id"] for r in eligible_refs}
    total_eligible = len(eligible_refs)

    hits_all = len(baseline_hit_ref_ids)
    misses_all = total_ref - hits_all
    hits_eligible = len(baseline_hit_ref_ids & eligible_ids)
    misses_eligible = total_eligible - hits_eligible

    if total_ref == 0:
        cov_rate_el: Any = "[NOT_REPORTED: no_gold_seed_set]"
        omit_rate_el: Any = "[NOT_REPORTED: no_gold_seed_set]"
        cov_rate_all: Any = "[NOT_REPORTED: no_gold_seed_set]"
        seed_prec: Any = "[NOT_REPORTED: no_gold_seed_set]"
        nnr_val: Any = "[NOT_REPORTED: no_gold_seed_set]"
    else:
        cov_rate_el = round(100.0 * hits_eligible / total_eligible, 2) if total_eligible > 0 else 0.0
        omit_rate_el = round(100.0 - cov_rate_el, 2) if total_eligible > 0 else 0.0
        cov_rate_all = round(100.0 * hits_all / total_ref, 2)
        n_cand = len(effective_baseline_pool)
        seed_prec = round(100.0 * hits_all / n_cand, 2) if n_cand > 0 else 0.0
        nnr_val = round(n_cand / hits_all, 2) if hits_all > 0 else None

    tier_counts = collections.Counter(e["baseline_status"] for e in per_item_ledger)

    # Database overlap & unique contribution matrix
    all_db_names = sorted(
        {
            s
            for r in effective_baseline_pool
            for s in (r.get("sources") or [])
            if s and s != "Unknown"
        }
        | set(per_source_ref_hits.keys())
    )
    per_source_candidates: Dict[str, Set[str]] = collections.defaultdict(set)
    for r in effective_baseline_pool:
        ck = r.get("canonical_id") or r.get("doi") or r.get("norm_title")
        for s in r.get("sources") or []:
            if s and s != "Unknown":
                per_source_candidates[s].add(ck)

    db_table = []
    pairwise_overlap: Dict[str, Dict[str, int]] = {}
    for db in all_db_names:
        hits_db = per_source_ref_hits.get(db, set())
        other_hits = set().union(*(v for k, v in per_source_ref_hits.items() if k != db)) if len(all_db_names) > 1 else set()
        unique_ref = sorted(hits_db - other_hits)
        cands_db = per_source_candidates.get(db, set())
        other_cands = set().union(*(v for k, v in per_source_candidates.items() if k != db)) if len(all_db_names) > 1 else set()
        db_table.append(
            {
                "source": db,
                "total_candidates": len(cands_db),
                "unique_candidates": len(cands_db - other_cands),
                "reference_hits": len(hits_db),
                "unique_reference_hits": len(unique_ref),
                "unique_reference_ids": unique_ref,
                "source_recall_eligible_pct": round(100.0 * len(hits_db & eligible_ids) / total_eligible, 2)
                if total_eligible > 0
                else "[NOT_REPORTED: no_gold_seed_set]",
            }
        )
        pairwise_overlap[db] = {
            db2: len(per_source_candidates.get(db, set()) & per_source_candidates.get(db2, set()))
            for db2 in all_db_names
        }

    # Omission cause distribution
    cause_counter = collections.Counter(d["primary_cause"] for d in omission_diagnoses)
    omission_cause_dist = [
        {
            "cause": cause,
            "count": cnt,
            "share_of_misses_pct": round(100.0 * cnt / max(len(omission_diagnoses), 1), 2),
            "ref_ids": [d["ref_id"] for d in omission_diagnoses if d["primary_cause"] == cause],
            "locally_actionable": cause not in {"DATABASE_INDEX_GAP", "SOURCE_TIMEOUT_OR_IMPORT_STATE"},
        }
        for cause, cnt in cause_counter.most_common()
    ]

    # ------------------------------------------------------------------
    # Supplementary Retrieval Simulation & Reference-Graph Snowballing
    # ------------------------------------------------------------------
    auto_proposed = None
    if not supp_parsed and not supp_ret_by_qid and omission_diagnoses:
        auto_proposed = build_auto_revised_query(baseline_parsed, omission_diagnoses)
        if auto_proposed:
            supp_parsed.append((auto_proposed, *parse_boolean_query(auto_proposed["query_string"])))

    cumulative_hits: Set[str] = set(baseline_hit_ref_ids)
    cumulative_cand_keys: Set[str] = {
        r.get("doi") or r.get("pmid") or r.get("norm_title") or r.get("canonical_id")
        for r in effective_baseline_pool
    }
    supplementary_delta: List[Dict[str, Any]] = []
    consecutive_empty_spins = 0

    for q, ast, syn_errs in supp_parsed:
        qid = q["query_id"]
        recall_before = (
            round(100.0 * len(cumulative_hits & eligible_ids) / total_eligible, 2)
            if total_eligible > 0
            else "[NOT_REPORTED: no_gold_seed_set]"
        )

        # If explicit snapshot hits exist for this supplementary query_id, use them; otherwise simulate deterministically on sim_universe
        if qid in supp_ret_by_qid and supp_ret_by_qid[qid]:
            iter_pool = supp_ret_by_qid[qid]
            iter_mode = "LOCAL_SNAPSHOT_VERIFIED"
        else:
            iter_mode = q.get("execution_status") if q.get("execution_status") == "AUTO_PROPOSED_LOCAL_SIMULATION" else "LOCAL_CORPUS_SIMULATION"
            iter_pool = []
            if ast is not None:
                for rec in sim_universe:
                    ok, _ = eval_query_on_record(q, ast, rec)
                    if ok:
                        iter_pool.append(rec)

        iter_matched_refs: Set[str] = set()
        for ref in ref_set:
            m = match_reference_against_pool(ref, iter_pool, fuzzy_threshold=args.fuzzy_threshold)
            if m["matched"]:
                iter_matched_refs.add(ref["canonical_id"])

        new_ref_hits = sorted(iter_matched_refs - cumulative_hits)
        new_eligible_hits = sorted((iter_matched_refs & eligible_ids) - cumulative_hits)
        cumulative_hits |= iter_matched_refs

        iter_cand_keys = {
            r.get("doi") or r.get("pmid") or r.get("norm_title") or r.get("canonical_id")
            for r in iter_pool
        }
        new_cand_keys = iter_cand_keys - cumulative_cand_keys
        cumulative_cand_keys |= iter_cand_keys

        recall_after = (
            round(100.0 * len(cumulative_hits & eligible_ids) / total_eligible, 2)
            if total_eligible > 0
            else "[NOT_REPORTED: no_gold_seed_set]"
        )
        gain_pp = (
            round(recall_after - recall_before, 2)
            if isinstance(recall_before, (int, float)) and isinstance(recall_after, (int, float))
            else "[NOT_REPORTED: no_gold_seed_set]"
        )
        marg_prec = round(100.0 * len(new_eligible_hits) / len(new_cand_keys), 2) if new_cand_keys else 0.0
        empty_spin = (len(new_eligible_hits) == 0) if total_eligible > 0 else (len(new_ref_hits) == 0)
        if empty_spin:
            consecutive_empty_spins += 1
        else:
            consecutive_empty_spins = 0

        supplementary_delta.append(
            {
                "iteration_id": qid,
                "strategy_type": "supplementary_boolean_query",
                "execution_mode": iter_mode,
                "query_string": q["query_string"],
                "syntax_valid": len(syn_errs) == 0,
                "syntax_errors": syn_errs,
                "target_causes": q.get("target_causes") or [],
                "recall_before_pct": recall_before,
                "recall_after_pct": recall_after,
                "recall_gain_pp": gain_pp,
                "cumulative_hits_all": len(cumulative_hits),
                "cumulative_hits_eligible": len(cumulative_hits & eligible_ids),
                "new_ref_hits_count": len(new_eligible_hits) if total_eligible > 0 else len(new_ref_hits),
                "new_all_ref_hits_count": len(new_ref_hits),
                "new_ref_ids": new_ref_hits,
                "new_eligible_ref_ids": new_eligible_hits,
                "iter_candidates_total": len(iter_pool),
                "new_candidates_added": len(new_cand_keys),
                "marginal_precision_pct": marg_prec,
                "empty_spin_warning": empty_spin,
            }
        )

    # Local Retained Reference-Graph Snowballing
    snowball_res = run_reference_graph_snowball(baseline_hit_refs_objs, ref_set, edges, hops=args.snowball_hops)
    if snowball_res["executed"]:
        sb_before = (
            round(100.0 * len(cumulative_hits & eligible_ids) / total_eligible, 2)
            if total_eligible > 0
            else "[NOT_REPORTED: no_gold_seed_set]"
        )
        sb_new = sorted(set(snowball_res["recovered_ref_ids"]) - cumulative_hits)
        cumulative_hits |= set(snowball_res["recovered_ref_ids"])
        sb_after = (
            round(100.0 * len(cumulative_hits & eligible_ids) / total_eligible, 2)
            if total_eligible > 0
            else "[NOT_REPORTED: no_gold_seed_set]"
        )
        sb_gain = (
            round(sb_after - sb_before, 2)
            if isinstance(sb_before, (int, float)) and isinstance(sb_after, (int, float))
            else "[NOT_REPORTED: no_gold_seed_set]"
        )
        sb_new_eligible = sorted(set(sb_new) & eligible_ids)
        sb_empty = (len(sb_new_eligible) == 0) if total_eligible > 0 else (len(sb_new) == 0)
        supplementary_delta.append(
            {
                "iteration_id": f"S_SNOWBALL_{args.snowball_hops}HOP",
                "strategy_type": "local_reference_graph_snowball",
                "execution_mode": "LOCAL_REFERENCE_GRAPH_SNOWBALL",
                "query_string": f"backward_forward_citation_snowball(hops={args.snowball_hops}, edges={len(edges)})",
                "syntax_valid": True,
                "syntax_errors": [],
                "target_causes": ["DATABASE_INDEX_GAP", "MISSING_SYNONYM"],
                "recall_before_pct": sb_before,
                "recall_after_pct": sb_after,
                "recall_gain_pp": sb_gain,
                "cumulative_hits_all": len(cumulative_hits),
                "cumulative_hits_eligible": len(cumulative_hits & eligible_ids),
                "new_ref_hits_count": len(sb_new_eligible) if total_eligible > 0 else len(sb_new),
                "new_all_ref_hits_count": len(sb_new),
                "new_ref_ids": sb_new,
                "new_eligible_ref_ids": sb_new_eligible,
                "iter_candidates_total": len(snowball_res["recovered_ref_ids"]),
                "new_candidates_added": len(sb_new),
                "marginal_precision_pct": 100.0 if sb_new_eligible else 0.0,
                "empty_spin_warning": sb_empty,
            }
        )

    # Residual omissions & Stopping Decision
    diag_by_id = {d["ref_id"]: d for d in omission_diagnoses}
    residual_omissions = []
    for ref in ref_set:
        rid = ref["canonical_id"]
        if rid not in cumulative_hits:
            d = diag_by_id.get(rid, {})
            is_ext = d.get("primary_cause") in {"DATABASE_INDEX_GAP", "SOURCE_TIMEOUT_OR_IMPORT_STATE"}
            residual_omissions.append(
                {
                    "ref_id": rid,
                    "doi": ref.get("doi") or "",
                    "title": ref.get("title") or "",
                    "year": ref.get("year"),
                    "eligibility": ref.get("eligibility") or "ELIGIBLE",
                    "primary_cause": d.get("primary_cause", "UNRESOLVED"),
                    "requires_external_live_search": is_ext,
                    "honesty_tag": "[NOT_EXECUTED_OFFLINE]" if is_ext else ("[FLAGGED_RETRACTED]" if ref.get("is_retracted") else "[RESIDUAL_LOCAL_GAP]"),
                    "explanation": d.get("recommended_action", "Still missed after local supplementary iterations."),
                }
            )

    eligible_residual = [r for r in residual_omissions if r["eligibility"] != "FLAGGED_RETRACTED"]
    if total_ref == 0:
        stopping_decision = {
            "code": "STOP_NO_GOLD_SEED_SET",
            "rationale": "No gold reference set provided; structural PRESS audit and source overlap completed without fabricating recall.",
        }
    elif len(eligible_residual) == 0:
        stopping_decision = {
            "code": "STOP_SATURATED_LOCAL",
            "rationale": f"100% ({total_eligible}/{total_eligible}) of eligible frozen reference papers captured after supplementary retrieval.",
        }
    elif all(r["requires_external_live_search"] for r in eligible_residual):
        stopping_decision = {
            "code": "STOP_EXTERNAL_GAP_ONLY",
            "rationale": f"All {len(eligible_residual)} residual eligible misses stem from external database/import gaps requiring live remote execution [NOT_EXECUTED_OFFLINE].",
        }
    elif consecutive_empty_spins >= 2:
        stopping_decision = {
            "code": "STOP_DIMINISHING_RETURNS",
            "rationale": f"{consecutive_empty_spins} consecutive supplementary iterations yielded 0 new reference hits (EMPTY_SPIN).",
        }
    else:
        stopping_decision = {
            "code": "CONTINUE_ACTIONABLE_LOCAL_GAPS",
            "rationale": f"{len(eligible_residual)} eligible residual misses remain, including locally actionable query/synonym gaps.",
        }

    # Closed-loop stratified audit sample (fuzzy + conflicts + flagged + up to 5 exact hits & 5 misses)
    audit_sample_items: List[Dict[str, Any]] = []
    exact_hits_seen = 0
    plain_misses_seen = 0
    for item in per_item_ledger:
        st = item["baseline_status"]
        if st in {"HIT_FUZZY_TITLE_AUTHOR_YEAR", "CONFLICT_ID", "NEEDS_ADJUDICATION"} or item["eligibility"] != "ELIGIBLE":
            audit_sample_items.append(dict(item, sample_stratum="mandatory_edge_or_fuzzy"))
        elif st == "HIT_EXACT_ID" and exact_hits_seen < 5:
            audit_sample_items.append(dict(item, sample_stratum="stratified_exact_hit"))
            exact_hits_seen += 1
        elif st == "MISSED" and plain_misses_seen < 5:
            audit_sample_items.append(dict(item, sample_stratum="stratified_miss"))
            plain_misses_seen += 1

    # Agreement check: compare Tier 1 exact ID vs Tier 2 fuzzy title matching on all exact hits with titles
    both_tested = 0
    both_agree = 0
    for item in per_item_ledger:
        if item["baseline_status"] == "HIT_EXACT_ID" and item.get("title"):
            both_tested += 1
            if item.get("title_similarity", 0.0) >= args.fuzzy_threshold:
                both_agree += 1
    tier_agreement_pct = round(100.0 * both_agree / both_tested, 2) if both_tested > 0 else None

    # Honesty & uncertainty disclosure list
    uncertainty_list: List[str] = [
        "[NOT_EXECUTED_OFFLINE] No live remote database API calls (PubMed/EuropePMC/Crossref/WoS/Scopus) or global latest-publication checks were executed; all counts reflect strictly local /input/ snapshots and deterministic AST simulation."
    ]
    if total_ref == 0:
        uncertainty_list.append("[NOT_REPORTED: no_gold_seed_set] No gold-standard reference/seed set was supplied in /input/; recall and omission rates are intentionally unreported rather than inferred circularly from retrieved hits.")
    anoms = search_index.get("anomalies_and_conflicts") or {}
    if anoms.get("id_conflicts"):
        uncertainty_list.append(f"Identifier conflict(s) detected: {len(anoms['id_conflicts'])} conflict(s) logged for manual adjudication.")
    if anoms.get("retracted_reference_ids"):
        uncertainty_list.append(f"[FLAGGED_RETRACTED] Retracted reference record(s): {anoms['retracted_reference_ids']} (retained in ledger; excluded from eligible denominator).")
    if anoms.get("fulltext_unavailable_reference_ids"):
        uncertainty_list.append(f"[FULLTEXT_UNAVAILABLE] Reference record(s) without accessible full text: {anoms['fulltext_unavailable_reference_ids']}.")
    if anoms.get("unreadable_pdfs"):
        uncertainty_list.append(f"[UNREADABLE_PDF] Unreadable local PDF file(s): {anoms['unreadable_pdfs']}.")
    if anoms.get("incomplete_import_states"):
        uncertainty_list.append(f"[SOURCE_IMPORT_INCOMPLETE] Incomplete/timed-out local import state(s): {anoms['incomplete_import_states']}.")
    if tier_counts.get("HIT_FUZZY_TITLE_AUTHOR_YEAR", 0) > 0:
        uncertainty_list.append(f"Tier-2 fuzzy title+author+year matches ({tier_counts['HIT_FUZZY_TITLE_AUTHOR_YEAR']}) included in mandatory closed-loop audit sample.")

    press_audit = run_press_2015_audit(baseline_parsed + supp_parsed, covered_sources, import_states)
    dist_gaps = build_distribution_gaps(ref_set, effective_baseline_pool)

    audit_report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": case_id,
        "reference_set_version": search_index.get("reference_set_version", "unknown"),
        "execution_mode": execution_mode,
        "fuzzy_threshold": args.fuzzy_threshold,
        "baseline_queries_evaluated": [
            {
                "query_id": q["query_id"],
                "query_string": q["query_string"],
                "databases": q.get("databases") or ["All"],
                "field_scope": q.get("field_scope") or "TI+AB+KW+FT",
                "date_from": q.get("date_from"),
                "date_to": q.get("date_to"),
                "filters": q.get("filters") or {},
                "syntax_valid": len(errs) == 0,
                "syntax_errors": errs,
                "locator": q.get("locator", ""),
            }
            for q, _, errs in baseline_parsed
        ],
        "supplementary_queries_evaluated": [
            {
                "query_id": q["query_id"],
                "query_string": q["query_string"],
                "databases": q.get("databases") or ["All"],
                "field_scope": q.get("field_scope") or "TI+AB+KW+FT",
                "date_from": q.get("date_from"),
                "date_to": q.get("date_to"),
                "filters": q.get("filters") or {},
                "target_causes": q.get("target_causes") or [],
                "syntax_valid": len(errs) == 0,
                "syntax_errors": errs,
                "locator": q.get("locator", ""),
            }
            for q, _, errs in supp_parsed
        ],
        "baseline_coverage": {
            "reference_set_total": total_ref,
            "reference_set_eligible": total_eligible,
            "reference_set_flagged_retracted": total_ref - total_eligible,
            "hits_all": hits_all,
            "misses_all": misses_all,
            "hits_eligible": hits_eligible,
            "misses_eligible": misses_eligible,
            "coverage_rate_eligible_pct": cov_rate_el,
            "omission_rate_eligible_pct": omit_rate_el,
            "coverage_rate_all_pct": cov_rate_all,
            "match_tier_breakdown": dict(tier_counts),
            "total_retrieved_candidates": len(effective_baseline_pool),
            "seed_enrichment_precision_pct": seed_prec,
            "nnr": nnr_val,
        },
        "database_overlap": {
            "per_source": db_table,
            "pairwise_candidate_overlap": pairwise_overlap,
        },
        "distribution_gaps": dist_gaps,
        "per_item_ledger": per_item_ledger,
        "omission_cause_distribution": omission_cause_dist,
        "omission_diagnoses": omission_diagnoses,
        "press_2015_audit": press_audit,
        "supplementary_delta": supplementary_delta,
        "reference_graph_snowball": snowball_res,
        "residual_omissions": residual_omissions,
        "stopping_decision": stopping_decision,
        "closed_loop_audit_sample": {
            "sample_size": len(audit_sample_items),
            "tier1_vs_tier2_agreement_tested": both_tested,
            "tier1_vs_tier2_agreement_pct": tier_agreement_pct,
            "items": audit_sample_items,
        },
        "uncertainty_and_limits": uncertainty_list,
    }

    audit_out = work_dir / "coverage_audit.json"
    audit_out.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.init_checkpoint:
        write_stage2_checkpoint(Path(args.init_checkpoint).resolve(), case_id, output_contract, audit_report, search_index)

    print(
        json.dumps(
            {
                "status": "ok",
                "case_id": case_id,
                "execution_mode": execution_mode,
                "reference_set_version": audit_report["reference_set_version"],
                "baseline_coverage": audit_report["baseline_coverage"],
                "omission_causes": omission_cause_dist,
                "supplementary_iterations": len(supplementary_delta),
                "final_residual_eligible_count": len(eligible_residual),
                "stopping_decision": stopping_decision["code"],
                "audit_output": str(audit_out),
                "checkpoint_written": args.init_checkpoint,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
