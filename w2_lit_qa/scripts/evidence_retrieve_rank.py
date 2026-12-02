#!/usr/bin/env python3
"""Script 2: Hybrid BM25 + exact-anchor + bilingual multi-hop evidence retriever,
cross-passage conflict detector, abstention trigger, and Stage-2 checkpointer.

Zero external dependencies (Python 3.8+ stdlib only).
"""

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Tokenization, light stemming, exact-anchor extraction, and bilingual expansion
# ---------------------------------------------------------------------------

EN_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can", "could",
    "did", "do", "does", "for", "from", "had", "has", "have", "how", "in", "into",
    "is", "it", "its", "may", "might", "more", "most", "no", "not", "of", "on", "or",
    "other", "our", "out", "over", "should", "so", "some", "such", "than", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those", "to",
    "under", "up", "was", "we", "were", "what", "when", "where", "which", "while",
    "who", "why", "will", "with", "within", "without", "would", "paper", "study",
    "authors", "author", "report", "reported", "show", "shown", "shows", "used",
    "using", "also", "between", "both", "each", "all", "any", "only", "very",
}

ZH_EXISTENCE_CUES = [
    "是否", "有没有", "有无", "能否", "可否", "是否报告", "是否给出", "是否提供",
    "是否讨论", "是否验证", "是否测试", "是否进行", "有没有报告", "有无说明",
]
EN_EXISTENCE_CUES = [
    "whether", "does the paper report", "did the authors", "is there any",
    "was any", "were any", "do the authors report", "is it reported",
]

RE_EN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_\-/\.]{1,}")
RE_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")
RE_NUM_UNIT = re.compile(
    r"(?<!\w)(\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[±+-]\s*\d+(?:\.\d+)?)?)"
    r"\s*(wt%|at%|vol%|mol%|%|ppm|ppb|MPa|GPa|kPa|Pa|bar|atm|nm|um|μm|mm|cm|"
    r"mg/L|g/L|ug/L|μg/L|mmol/L|mol/L|mM|μM|m2/g|m\^2/g|m²/g|eV|keV|MeV|"
    r"min\^-1|min⁻¹|s\^-1|h\^-1|/min|/s|/h|"
    r"°C|℃|K|mW|kW|W|kJ|J|kHz|MHz|GHz|Hz|ms|sec|secs|seconds|min|minutes|hrs|hr|hours|days|"
    r"GB|MB|KB|TB|TFLOPs|GFLOPs|FLOPs|tokens/s|fps|HV|HRC|cycles?|runs?|epochs?)(?![A-Za-z0-9_^\u207b\u00b9\u00b2\u00b3/])",
    re.IGNORECASE,
)
RE_TABLE_REF = re.compile(r"(?:Table|Tab\.?|表)\s*(\d+[A-Za-z]?)", re.IGNORECASE)
RE_FIG_REF = re.compile(r"(?:Figure|Fig\.?|图)\s*(\d+[A-Za-z]?)", re.IGNORECASE)
RE_EQ_REF = re.compile(r"(?:Equation|Eq\.?|公式)\s*\(?(\d+[A-Za-z]?)\)?", re.IGNORECASE)
RE_PVAL = re.compile(r"\bp\s*[<=>≤≥]\s*0?\.\d+(?:e-?\d+)?", re.IGNORECASE)
RE_CHEM_OR_CODE = re.compile(r"\b(?:[A-Z][a-z]?\d+[A-Za-z0-9\-]*|[A-Z]{2,}[0-9\-]+[A-Za-z0-9\-]*|[A-Z][a-z]+-[A-Z0-9][A-Za-z0-9\-]*)\b")
RE_ACRONYM = re.compile(r"\b[A-Z]{2,8}\b")
RE_QUOTED = re.compile(r"[\"“'‘`]([^\"”'’`]{2,60})[\"”'’`]")


def light_stem(word: str) -> str:
    w = word.lower().strip(".,;:()[]{}")
    if len(w) <= 3:
        return w
    for suf, rep in (
        ("izations", "iz"), ("ization", "iz"), ("ations", "at"), ("ation", "at"),
        ("ments", "ment"), ("ities", "ity"), ("ingly", ""), ("edly", ""),
        ("ings", ""), ("ing", ""), ("ied", "y"), ("ies", "y"), ("ed", ""), ("es", ""), ("s", ""),
    ):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)] + rep
    return w


def tokenize_text(text: str) -> List[str]:
    tokens: List[str] = []
    # English / alphanumeric terms
    for m in RE_EN_WORD.finditer(text):
        raw = m.group(0).strip(".,;:()[]{}/-")
        if not raw:
            continue
        low = raw.lower()
        if low in EN_STOPWORDS:
            continue
        tokens.append(low)
        st = light_stem(low)
        if st != low and len(st) >= 3:
            tokens.append(st)
        if "-" in low or "/" in low:
            for part in re.split(r"[-/]", low):
                if len(part) >= 2 and part not in EN_STOPWORDS:
                    tokens.append(part)
    # Numeric anchors (keep numbers)
    for m in re.finditer(r"\b\d+(?:\.\d+)?%?\b", text):
        tokens.append(m.group(0))
    # CJK bigrams + unigrams
    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", text)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
            for ch in run:
                tokens.append(ch)
    return tokens


def load_lexicon(lexicon_path: Optional[str]) -> Dict[str, Any]:
    candidates: List[Path] = []
    if lexicon_path:
        candidates.append(Path(lexicon_path))
    script_dir = Path(__file__).resolve().parent
    candidates.append(script_dir.parent / "resources" / "bilingual_sci_terms.json")
    for p in candidates:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {"terms": {}, "section_intent_priors": {}}


def expand_query_with_lexicon(
    query: str,
    lexicon: Dict[str, Any],
    extra_terms: Optional[List[str]] = None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Expand Chinese/English query via longest-first STEM bilingual lexicon."""
    terms_map: Dict[str, List[str]] = lexicon.get("terms") or {}
    expanded_tokens: List[str] = []
    matched_concepts: List[Dict[str, Any]] = []

    # Sort ZH terms longest-first to prefer specific phrases (e.g., 抗拉强度 over 强度)
    sorted_keys = sorted(terms_map.keys(), key=len, reverse=True)
    matched_spans: List[Tuple[int, int]] = []

    for zh_term in sorted_keys:
        pos = query.find(zh_term)
        if pos < 0:
            continue
        end = pos + len(zh_term)
        # Skip if completely covered by a longer already-matched term
        if any(a <= pos and end <= b for a, b in matched_spans):
            continue
        matched_spans.append((pos, end))
        en_list = terms_map[zh_term]
        matched_concepts.append({"source_term": zh_term, "english_equivalents": en_list})
        for en in en_list:
            expanded_tokens.extend(tokenize_text(en))

    if extra_terms:
        for et in extra_terms:
            expanded_tokens.extend(tokenize_text(str(et)))
            matched_concepts.append({"source_term": str(et), "english_equivalents": [str(et)]})

    return expanded_tokens, matched_concepts


def extract_query_anchors(query: str) -> Dict[str, List[str]]:
    nums = sorted(
        {m.group(1) + (m.group(2) or "") for m in RE_NUM_UNIT.finditer(query) if m.group(1)}
        | {m.group(0) for m in re.finditer(r"(?<![A-Za-z0-9_])\d+(?:\.\d+)?%?(?![A-Za-z0-9_])", query)}
    )
    tables = sorted({f"Table {m}" for m in RE_TABLE_REF.findall(query)})
    figs = sorted({f"Fig. {m}" for m in RE_FIG_REF.findall(query)})
    eqs = sorted({f"Eq. ({m})" for m in RE_EQ_REF.findall(query)})
    chems = sorted(set(RE_CHEM_OR_CODE.findall(query)))
    acronyms = sorted(set(RE_ACRONYM.findall(query)))
    quoted = sorted({q.strip() for q in RE_QUOTED.findall(query) if q.strip()})
    pvals = sorted(set(RE_PVAL.findall(query)))
    return {
        "numbers": nums,
        "tables": tables,
        "figures": figs,
        "equations": eqs,
        "codes_formulas": chems,
        "acronyms": acronyms,
        "quoted": quoted,
        "p_values": pvals,
    }


def decompose_question(qid: str, text: str, pre_subqs: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Decompose a compound Chinese or English question into atomic sub-questions."""
    if pre_subqs:
        raw_parts = [str(x).strip() for x in pre_subqs if str(x).strip()]
    else:
        t = text.strip()
        # First split on explicit numbered items like (1) / （1） / ① / 1)
        numbered = re.split(r"(?=(?:[(（]\d+[)）]|[①②③④⑤⑥⑦⑧⑨⑩]))", t)
        stage1: List[str] = []
        for seg in numbered:
            seg = seg.strip()
            if not seg:
                continue
            # Split on question marks and semicolons
            for piece in re.split(r"(?<=[?？;；])\s*", seg):
                piece = piece.strip(" ;；")
                if piece:
                    stage1.append(piece)

        # Second pass: split long compound clauses on strong Chinese/English multi-ask connectors
        raw_parts = []
        for piece in stage1:
            if len(piece) < 18:
                raw_parts.append(piece)
                continue
            sub_pieces = re.split(
                r"[，,]\s*(?=(?:此外|同时|另外|以及是否|并且|并说明|并解释|并指出|并比较|并分析|并给出|是否|有没有|有无|"
                r"and whether|and how|and what|also explain|also state|as well as whether))",
                piece,
                flags=re.IGNORECASE,
            )
            cleaned_subs = [sp.strip(" ,，") for sp in sub_pieces if len(sp.strip(" ,，")) >= 5]
            raw_parts.extend(cleaned_subs if cleaned_subs else [piece])

    if not raw_parts:
        raw_parts = [text.strip()]

    out: List[Dict[str, Any]] = []
    for idx, part in enumerate(raw_parts, start=1):
        low = part.lower()
        is_exist = any(c in part for c in ZH_EXISTENCE_CUES) or any(c in low for c in EN_EXISTENCE_CUES)
        out.append(
            {
                "sub_question_id": f"{qid}.{idx}",
                "text": part,
                "is_existence_check": is_exist,
                "anchors": extract_query_anchors(part),
            }
        )
    return out


# ---------------------------------------------------------------------------
# BM25 + Hybrid Ranker
# ---------------------------------------------------------------------------

class HybridRetriever:
    def __init__(self, passages: List[Dict[str, Any]], lexicon: Dict[str, Any]):
        self.passages = passages
        self.lexicon = lexicon
        self.N = max(len(passages), 1)
        self.doc_tokens: List[Counter] = []
        self.doc_lens: List[int] = []
        self.df: Counter = Counter()
        self.pid_to_idx: Dict[str, int] = {}
        self.table_to_idxs: Dict[str, List[int]] = defaultdict(list)
        self.fig_to_idxs: Dict[str, List[int]] = defaultdict(list)
        self.eq_to_idxs: Dict[str, List[int]] = defaultdict(list)
        self.sec_to_idxs: Dict[str, List[int]] = defaultdict(list)

        for idx, p in enumerate(passages):
            self.pid_to_idx[p["paragraph_id"]] = idx
            if p.get("table_id"):
                self.table_to_idxs[p["table_id"].lower()].append(idx)
            if p.get("figure_id"):
                self.fig_to_idxs[p["figure_id"].lower()].append(idx)
            for eq in p.get("equation_ids") or []:
                self.eq_to_idxs[eq.lower()].append(idx)
            self.sec_to_idxs[p.get("section_id", "").lower()].append(idx)
            self.sec_to_idxs[p.get("section_title", "").lower()].append(idx)

            combined = " ".join(
                [
                    p.get("section_title", ""),
                    p.get("table_id", ""),
                    p.get("figure_id", ""),
                    p.get("text", ""),
                ]
            )
            toks = tokenize_text(combined)
            tf = Counter(toks)
            self.doc_tokens.append(tf)
            self.doc_lens.append(max(len(toks), 1))
            for tok in tf.keys():
                self.df[tok] += 1

        self.avgdl = sum(self.doc_lens) / float(self.N) if self.doc_lens else 1.0

    def _idf(self, tok: str) -> float:
        n_q = self.df.get(tok, 0)
        return math.log(1.0 + (self.N - n_q + 0.5) / (n_q + 0.5))

    def _section_prior_boost(self, query: str, passage: Dict[str, Any]) -> float:
        priors = self.lexicon.get("section_intent_priors") or {}
        q_low = query.lower()
        sec_str = f"{passage.get('section_title', '')} {passage.get('kind', '')}".lower()
        boost = 1.0
        for cfg in priors.values():
            cues = cfg.get("query_cues") or []
            prefs = cfg.get("preferred_sections") or []
            if any(c.lower() in q_low for c in cues):
                if any(pr.lower() in sec_str for pr in prefs):
                    boost = max(boost, 1.18)
        return boost

    def score_query(
        self,
        query: str,
        extra_terms: Optional[List[str]] = None,
        top_k: int = 8,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        q_toks = tokenize_text(query)
        exp_toks, matched_concepts = expand_query_with_lexicon(query, self.lexicon, extra_terms)
        anchors = extract_query_anchors(query)

        # Weight direct query tokens 1.0 and bilingual expanded tokens 0.72
        weighted_q: Dict[str, float] = {}
        for t in q_toks:
            weighted_q[t] = max(weighted_q.get(t, 0.0), 1.0)
        for t in exp_toks:
            weighted_q[t] = max(weighted_q.get(t, 0.0), 0.72)

        k1 = 1.5
        b = 0.75
        scored: List[Tuple[float, int, List[str]]] = []

        for idx, p in enumerate(self.passages):
            tf = self.doc_tokens[idx]
            dl = self.doc_lens[idx]
            bm25 = 0.0
            matched_terms: List[str] = []

            for tok, qw in weighted_q.items():
                f = tf.get(tok, 0)
                if f <= 0:
                    continue
                idf = self._idf(tok)
                denom = f + k1 * (1.0 - b + b * dl / self.avgdl)
                bm25 += qw * idf * (f * (k1 + 1.0)) / denom
                if len(tok) >= 2:
                    matched_terms.append(tok)

            # Exact-anchor bonus
            p_text = p.get("text", "")
            p_low = p_text.lower()
            anchor_bonus = 0.0
            for tbl in anchors["tables"]:
                if (p.get("table_id") or "").lower() == tbl.lower():
                    anchor_bonus += 6.0
                    matched_terms.append(tbl)
                elif tbl.lower() in p_low:
                    anchor_bonus += 2.5
                    matched_terms.append(tbl)
            for fig in anchors["figures"]:
                if (p.get("figure_id") or "").lower() == fig.lower():
                    anchor_bonus += 6.0
                    matched_terms.append(fig)
                elif fig.lower() in p_low:
                    anchor_bonus += 2.5
                    matched_terms.append(fig)
            for eq in anchors["equations"]:
                if eq.lower() in [e.lower() for e in (p.get("equation_ids") or [])]:
                    anchor_bonus += 4.0
                    matched_terms.append(eq)
            for code in anchors["codes_formulas"] + anchors["acronyms"] + anchors["quoted"]:
                if code.lower() in p_low:
                    anchor_bonus += 3.0
                    matched_terms.append(code)
            for num in anchors["numbers"]:
                if num.lower() in p_low:
                    anchor_bonus += 2.2
                    matched_terms.append(num)

            total = (bm25 + anchor_bonus) * self._section_prior_boost(query, p)
            if total > 0.0 or not p.get("readable", True):
                # Keep unreadable passages at tiny floor score if relevant section matches so unreadability is surfaced
                if total == 0.0 and not p.get("readable", True):
                    continue
                scored.append((round(total, 4), idx, sorted(set(matched_terms))[:15]))

        scored.sort(key=lambda x: (-x[0], x[1]))

        # Build Hop-1 results
        selected_idxs: Dict[int, Dict[str, Any]] = {}
        ordered_hits: List[Dict[str, Any]] = []

        for score, idx, mterms in scored[:top_k]:
            p = self.passages[idx]
            hit = self._format_hit(p, score, hop=1, matched_terms=mterms, linked_from=None)
            selected_idxs[idx] = hit
            ordered_hits.append(hit)

        # Hop-2 multi-hop cross-reference expansion from top-4 Hop-1 hits
        hop2_budget = max(3, top_k // 2)
        hop2_added = 0
        for hit in list(ordered_hits[:4]):
            if hop2_added >= hop2_budget:
                break
            src_idx = self.pid_to_idx.get(hit["paragraph_id"])
            if src_idx is None:
                continue
            src_p = self.passages[src_idx]
            for cref in src_p.get("cross_refs") or []:
                clow = cref.lower()
                targets = (
                    self.table_to_idxs.get(clow, [])
                    + self.fig_to_idxs.get(clow, [])
                    + self.eq_to_idxs.get(clow, [])
                    + self.sec_to_idxs.get(clow, [])
                )
                for tidx in targets:
                    if tidx in selected_idxs:
                        continue
                    tp = self.passages[tidx]
                    h2 = self._format_hit(
                        tp,
                        score=round(hit["score"] * 0.65, 4),
                        hop=2,
                        matched_terms=[f"xref:{cref}"],
                        linked_from=hit["paragraph_id"],
                    )
                    selected_idxs[tidx] = h2
                    ordered_hits.append(h2)
                    hop2_added += 1
                    if hop2_added >= hop2_budget:
                        break

        return ordered_hits, matched_concepts

    @staticmethod
    def _format_hit(
        p: Dict[str, Any],
        score: float,
        hop: int,
        matched_terms: List[str],
        linked_from: Optional[str],
    ) -> Dict[str, Any]:
        snippet = p["text"][:320] + ("..." if len(p["text"]) > 320 else "")
        out: Dict[str, Any] = {
            "source_id": p["source_id"],
            "source_file": p["source_file"],
            "source_is_pdf": p["source_is_pdf"],
            "section_id": p["section_id"],
            "section_title": p["section_title"],
            "paragraph_id": p["paragraph_id"],
            "kind": p["kind"],
            "readable": p["readable"],
            "quality_flags": p["quality_flags"],
            "score": score,
            "retrieval_hop": hop,
            "matched_terms": matched_terms,
            "snippet": snippet,
            "full_text": p["text"],
        }
        if "page" in p:
            out["page"] = p["page"]
        if p.get("table_id"):
            out["table_id"] = p["table_id"]
        if p.get("figure_id"):
            out["figure_id"] = p["figure_id"]
        if linked_from:
            out["linked_from"] = linked_from
        return out


# ---------------------------------------------------------------------------
# Cross-passage conflict detection
# ---------------------------------------------------------------------------

UNIT_CANON = {
    "%": "%", "wt%": "wt%", "at%": "at%", "vol%": "vol%",
    "mpa": "MPa", "gpa": "GPa", "kpa": "kPa", "pa": "Pa",
    "nm": "nm", "um": "um", "μm": "um", "mm": "mm", "cm": "cm",
    "mg/l": "mg/L", "g/l": "g/L", "ug/l": "ug/L", "μg/l": "ug/L",
    "mmol/l": "mmol/L", "mol/l": "mol/L", "ppm": "ppm",
    "°c": "°C", "℃": "°C", "k": "K", "ev": "eV",
    "ms": "ms", "s": "s", "min": "min", "h": "h", "hr": "h", "hrs": "h", "hours": "h",
    "minutes": "min", "gb": "GB", "mb": "MB", "hv": "HV",
    "min^-1": "min^-1", "min⁻¹": "min^-1", "/min": "min^-1",
    "s^-1": "s^-1", "/s": "s^-1", "h^-1": "h^-1", "/h": "h^-1",
    "m2/g": "m2/g", "m^2/g": "m2/g", "m²/g": "m2/g",
    "cycle": "cycles", "cycles": "cycles", "run": "cycles", "runs": "cycles",
    "w": "W", "mw": "mW", "kw": "kW",
}

METRIC_CONTEXT_WORDS = {
    "accuracy", "precision", "recall", "f1", "auc", "bleu", "rouge", "rmse", "mae", "loss",
    "degradation", "removal", "conversion", "efficiency", "yield", "retention", "mineralization",
    "strength", "tensile", "yield", "elongation", "hardness", "modulus", "toughness", "porosity",
    "density", "latency", "throughput", "memory", "speedup", "runtime", "power", "energy",
    "temperature", "pressure", "loading", "dosage", "concentration", "wavelength", "bandgap",
    "surface", "area", "rate", "constant", "selectivity", "stability", "cycles", "maximum",
    "highest", "optimal", "best", "average", "mean", "peak", "achieved", "reached", "attained",
}

POS_POLARITY = {"significantly increased", "significantly improved", "enhanced", "outperformed", "higher than", "improved"}
NEG_POLARITY = {"no significant", "not significant", "decreased", "degraded", "lower than", "failed to", "worse than"}


def _extract_measurements(passage: Dict[str, Any]) -> List[Dict[str, Any]]:
    text = passage.get("full_text") or passage.get("text") or ""
    out: List[Dict[str, Any]] = []
    # For table passages, inherit caption + header row tokens into each data row's metric context
    table_header_toks: Set[str] = set()
    if passage.get("kind") == "table" or "|" in text:
        non_empty_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        header_blob = " ".join(non_empty_lines[:2])
        table_header_toks = {
            t for t in tokenize_text(header_blob)
            if len(t) >= 3 and not t[0].isdigit() and t not in EN_STOPWORDS
        }
    # Scan line/sentence level to keep local context tight
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        sent = sent.strip()
        if not sent:
            continue
        for m in RE_NUM_UNIT.finditer(sent):
            raw_num = m.group(1)
            raw_unit = (m.group(2) or "").strip()
            if not raw_unit:
                continue
            unit = UNIT_CANON.get(raw_unit.lower(), raw_unit)
            base_num_str = re.split(r"[±+-]", raw_num)[0].replace(",", "").strip()
            try:
                val = float(base_num_str)
            except ValueError:
                continue
            # Local window around the match (±70 chars)
            lo = max(0, m.start() - 70)
            hi = min(len(sent), m.end() + 70)
            window = sent[lo:hi]
            ctx_toks = {
                t for t in tokenize_text(window)
                if len(t) >= 3 and not t[0].isdigit() and t not in EN_STOPWORDS
            }
            if table_header_toks:
                ctx_toks |= table_header_toks
            out.append(
                {
                    "paragraph_id": passage["paragraph_id"],
                    "section_title": passage["section_title"],
                    "kind": passage["kind"],
                    "raw": m.group(0).strip(),
                    "value": val,
                    "unit": unit,
                    "context_tokens": ctx_toks,
                    "sentence": sent[:220],
                    "full_text_numbers": set(),
                }
            )
    # Record all numbers appearing anywhere in this passage for same-unit baseline-pair filtering
    all_vals_by_unit: Dict[str, Set[float]] = defaultdict(set)
    for item in out:
        all_vals_by_unit[item["unit"]].add(item["value"])
    for item in out:
        item["passage_unit_vals"] = all_vals_by_unit[item["unit"]]
    return out


def detect_conflicts(candidate_passages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect cross-passage numeric discrepancies and claim polarity conflicts."""
    readable_cands = [p for p in candidate_passages if p.get("readable", True)]
    if len(readable_cands) < 2:
        return []

    meas_list: List[Dict[str, Any]] = []
    for p in readable_cands:
        meas_list.extend(_extract_measurements(p))

    alerts: List[Dict[str, Any]] = []
    seen_pairs = set()

    # 1) Cross-passage numeric discrepancy with matching unit + shared metric/entity context
    for i in range(len(meas_list)):
        a = meas_list[i]
        for j in range(i + 1, len(meas_list)):
            b = meas_list[j]
            if a["paragraph_id"] == b["paragraph_id"]:
                continue
            if a["unit"] != b["unit"]:
                continue
            if abs(a["value"] - b["value"]) <= 1e-9:
                continue
            denom = max(abs(a["value"]), abs(b["value"]), 1e-9)
            rel_diff = abs(a["value"] - b["value"]) / denom
            if rel_diff < 0.005:
                continue
            # If passage A already mentions b's value or vice-versa, likely a range/comparison pair rather than hidden conflict
            if b["value"] in a["passage_unit_vals"] or a["value"] in b["passage_unit_vals"]:
                continue

            shared = a["context_tokens"] & b["context_tokens"]
            shared_metric = shared & METRIC_CONTEXT_WORDS
            if len(shared) < 2 or not shared_metric:
                continue

            # Extra confidence when comparing headline sections (Abstract/Conclusion) vs Table/Results,
            # or when 3+ domain tokens overlap (same entity + same metric)
            sec_a = a["section_title"].lower()
            sec_b = b["section_title"].lower()
            is_headline_vs_detail = (
                ("abstract" in sec_a or "conclusion" in sec_a) != ("abstract" in sec_b or "conclusion" in sec_b)
                or a["kind"] == "table" or b["kind"] == "table"
            )
            if not is_headline_vs_detail and len(shared) < 3:
                continue

            pair_key = tuple(sorted([f"{a['paragraph_id']}:{a['raw']}", f"{b['paragraph_id']}:{b['raw']}"]))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            alerts.append(
                {
                    "conflict_type": "numeric_discrepancy",
                    "unit": a["unit"],
                    "passage_a": a["paragraph_id"],
                    "section_a": a["section_title"],
                    "value_a": a["raw"],
                    "snippet_a": a["sentence"],
                    "passage_b": b["paragraph_id"],
                    "section_b": b["section_title"],
                    "value_b": b["raw"],
                    "snippet_b": b["sentence"],
                    "shared_context": sorted(shared)[:8],
                    "relative_diff": round(rel_diff, 4),
                    "guidance": (
                        "Verify whether both passages refer to the exact same condition/sample. "
                        "If genuinely contradictory, disclose both values, locators, and quotes with [CONFLICT_IN_SOURCE]."
                    ),
                }
            )

    # 2) Polarity conflict check across passages sharing strong entity overlap
    for i in range(len(readable_cands)):
        pa = readable_cands[i]
        ta = (pa.get("full_text") or "").lower()
        pa_pos = any(c in ta for c in POS_POLARITY)
        pa_neg = any(c in ta for c in NEG_POLARITY)
        if not (pa_pos or pa_neg):
            continue
        toks_a = {t for t in tokenize_text(ta) if len(t) >= 4}
        for j in range(i + 1, len(readable_cands)):
            pb = readable_cands[j]
            if pa["paragraph_id"] == pb["paragraph_id"]:
                continue
            tb = (pb.get("full_text") or "").lower()
            pb_pos = any(c in tb for c in POS_POLARITY)
            pb_neg = any(c in tb for c in NEG_POLARITY)
            if not ((pa_pos and pb_neg and not pb_pos) or (pa_neg and pb_pos and not pa_pos)):
                continue
            toks_b = {t for t in tokenize_text(tb) if len(t) >= 4}
            overlap = (toks_a & toks_b) - EN_STOPWORDS
            if len(overlap) >= 4:
                pair_key = ("polarity", *sorted([pa["paragraph_id"], pb["paragraph_id"]]))
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    alerts.append(
                        {
                            "conflict_type": "claim_polarity_conflict",
                            "passage_a": pa["paragraph_id"],
                            "section_a": pa["section_title"],
                            "snippet_a": pa["snippet"][:200],
                            "passage_b": pb["paragraph_id"],
                            "section_b": pb["section_title"],
                            "snippet_b": pb["snippet"][:200],
                            "shared_context": sorted(overlap)[:8],
                            "guidance": (
                                "Potential opposing directional claims detected; verify whether conditions differ "
                                "or report [CONFLICT_IN_SOURCE] with both locators."
                            ),
                        }
                    )

    alerts.sort(key=lambda x: (0 if x["conflict_type"] == "numeric_discrepancy" else 1, -x.get("relative_diff", 0.0)))
    return alerts[:8]


# ---------------------------------------------------------------------------
# Full-document negative search & abstention assessment
# ---------------------------------------------------------------------------

def assess_subquestion_support(
    subq: Dict[str, Any],
    sub_hits: List[Dict[str, Any]],
    matched_concepts: List[Dict[str, Any]],
    all_passages: List[Dict[str, Any]],
    input_errors: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Perform full-document negative-search probe to trigger honest abstention when unsupported."""
    readable_passages = [p for p in all_passages if p.get("readable", True)]
    unreadable_passages = [p for p in all_passages if not p.get("readable", True)]

    if not all_passages and input_errors:
        return {
            "support_level": "unreadable_source",
            "abstention_trigger": True,
            "recommended_marker": "[UNREADABLE]",
            "reason": "No readable passages indexed due to input parsing errors.",
            "negative_search_receipt": {"total_readable_passages_scanned": 0, "missing_concepts": []},
        }

    # Check if top hits are unreadable or entire corpus has unreadable pages matching query section/table
    top_readable = [h for h in sub_hits if h.get("readable", True)]
    if sub_hits and not top_readable:
        return {
            "support_level": "unreadable_source",
            "abstention_trigger": True,
            "recommended_marker": "[UNREADABLE]",
            "reason": "All retrieved candidate passages for this sub-question are marked unreadable/garbled.",
            "negative_search_receipt": {
                "total_readable_passages_scanned": len(readable_passages),
                "unreadable_hit_ids": [h["paragraph_id"] for h in sub_hits],
            },
        }

    # Probe specific concepts + explicit English anchors across ALL readable passages
    missing_concepts: List[Dict[str, Any]] = []
    found_concepts: List[Dict[str, Any]] = []

    corpus_lower = [
        " ".join(
            [
                str(p.get("section_title") or ""),
                str(p.get("table_id") or ""),
                str(p.get("figure_id") or ""),
                str(p.get("text") or ""),
            ]
        ).lower()
        for p in readable_passages
    ]

    # 1) Bilingual concept probes (skip generic structural/discourse terms so only concrete domain concepts trigger 0-hit abstention)
    generic_skip = {
        "摘要", "引言", "方法", "实验", "实验条件", "条件", "参数", "结果", "讨论", "结论",
        "比较", "对比", "提升", "降低", "表格", "图表", "图注", "公式", "参考文献",
        "机理", "机制", "假设", "范围", "冲突", "比例", "时间", "效率", "模型", "算法", "架构",
    }
    for mc in matched_concepts:
        sterm = mc["source_term"]
        if sterm in generic_skip:
            continue
        en_list = [e.lower() for e in mc["english_equivalents"] if len(e) >= 2]
        hit_cnt = 0
        for txt in corpus_lower:
            if any(re.search(r"\b" + re.escape(e) + r"\b", txt) if e.isascii() and e.isalnum() else (e in txt) for e in en_list):
                hit_cnt += 1
        rec = {"concept": sterm, "searched_terms": en_list[:6], "document_hits": hit_cnt}
        if hit_cnt == 0:
            missing_concepts.append(rec)
        else:
            found_concepts.append(rec)

    # 2) Specific English codes/formulas/acronyms/numbers in the sub-question
    anchors = subq.get("anchors") or {}
    for code in anchors.get("codes_formulas", []) + anchors.get("acronyms", []) + anchors.get("quoted", []):
        cl = code.lower()
        hit_cnt = sum(1 for txt in corpus_lower if cl in txt)
        rec = {"concept": code, "searched_terms": [code], "document_hits": hit_cnt}
        if hit_cnt == 0:
            missing_concepts.append(rec)
        else:
            found_concepts.append(rec)

    top_score = top_readable[0]["score"] if top_readable else 0.0

    # Trigger abstention if:
    # - Existence check with specific missing concept(s) that have 0 hits across the entire document, OR
    # - Zero readable hits / ultra-low score (< 1.2) with missing concepts or unreadable pages present
    if missing_concepts and (subq.get("is_existence_check") or not found_concepts or top_score < 2.0):
        # Check if unreadable passages exist in corpus (might hide the info)
        if unreadable_passages and top_score < 1.5:
            return {
                "support_level": "unreadable_source",
                "abstention_trigger": True,
                "recommended_marker": "[UNREADABLE]",
                "reason": (
                    "Requested concept(s) had 0 hits in readable passages, and corpus contains unreadable/scanned "
                    "passages that could not be verified."
                ),
                "negative_search_receipt": {
                    "total_readable_passages_scanned": len(readable_passages),
                    "unreadable_passage_count": len(unreadable_passages),
                    "missing_concepts": missing_concepts,
                    "closest_boundary_passages": [h["paragraph_id"] for h in top_readable[:2]],
                },
            }
        return {
            "support_level": "unanswerable_not_reported",
            "abstention_trigger": True,
            "recommended_marker": "[NOT_REPORTED]",
            "reason": (
                f"Full-document scan ({len(readable_passages)} readable passages) found 0 hits for requested "
                f"concept(s): {', '.join(m['concept'] for m in missing_concepts[:4])}."
            ),
            "negative_search_receipt": {
                "total_readable_passages_scanned": len(readable_passages),
                "missing_concepts": missing_concepts,
                "found_concepts": found_concepts,
                "closest_boundary_passages": [h["paragraph_id"] for h in top_readable[:2]],
            },
        }

    if not top_readable or top_score < 1.0:
        marker = "[UNREADABLE]" if unreadable_passages else "[NOT_REPORTED]"
        lvl = "unreadable_source" if unreadable_passages else "unanswerable_not_reported"
        return {
            "support_level": lvl,
            "abstention_trigger": True,
            "recommended_marker": marker,
            "reason": f"No sufficiently grounded passage found (top score={top_score}). Verify manually before answering.",
            "negative_search_receipt": {
                "total_readable_passages_scanned": len(readable_passages),
                "missing_concepts": missing_concepts,
                "closest_boundary_passages": [h["paragraph_id"] for h in top_readable[:2]],
            },
        }

    # Check single vs multi-span support
    high_hits = [h for h in top_readable if h["score"] >= top_score * 0.45]
    distinct_secs = {h["section_id"] for h in high_hits[:4]}
    lvl = "synthesized_multi_span" if (len(distinct_secs) >= 2 or len(high_hits) >= 2) else "directly_answered"
    return {
        "support_level": lvl,
        "abstention_trigger": False,
        "recommended_marker": None,
        "reason": f"Found {len(high_hits)} grounded candidate span(s) across {len(distinct_secs)} section(s) (top_score={top_score}).",
        "negative_search_receipt": {
            "total_readable_passages_scanned": len(readable_passages),
            "missing_concepts": missing_concepts,
            "found_concepts": found_concepts,
        },
    }


# ---------------------------------------------------------------------------
# Question loading & Stage-2 checkpoint initialization
# ---------------------------------------------------------------------------

def load_questions(
    index_data: Dict[str, Any],
    questions_path: Optional[str],
) -> List[Dict[str, Any]]:
    if questions_path:
        qp = Path(questions_path)
        raw = qp.read_text(encoding="utf-8", errors="replace")
        if qp.suffix.lower() == ".json":
            obj = json.loads(raw)
            q_raw = obj.get("questions") if isinstance(obj, dict) else obj
            out = []
            if isinstance(q_raw, list):
                for idx, it in enumerate(q_raw, start=1):
                    if isinstance(it, str):
                        out.append({"question_id": f"Q{idx}", "text": it.strip(), "source": qp.name})
                    elif isinstance(it, dict):
                        qid = str(it.get("question_id") or it.get("id") or f"Q{idx}")
                        txt = str(it.get("question") or it.get("text") or it.get("prompt") or "").strip()
                        if txt:
                            rec = {"question_id": qid, "text": txt, "source": qp.name}
                            if isinstance(it.get("sub_questions"), list):
                                rec["sub_questions"] = it["sub_questions"]
                            out.append(rec)
            return out
        # Markdown / text questions file
        out = []
        idx = 0
        for ln in raw.splitlines():
            m = re.match(r"^\s*(?:[-*]\s*)?(?:\*\*)?(Q\d+|问题\s*\d+|\d+[.)、])(?:\*\*)?[:：.\s]*(.+?)\s*$", ln)
            if m and len(m.group(2).strip()) >= 5:
                idx += 1
                raw_id = m.group(1).strip().rstrip(".)、")
                qid = raw_id if raw_id.upper().startswith("Q") else f"Q{idx}"
                out.append({"question_id": qid, "text": m.group(2).strip(), "source": qp.name})
        return out

    return list((index_data.get("case_meta") or {}).get("questions") or [])


def write_stage2_checkpoint(
    checkpoint_path: Path,
    index_data: Dict[str, Any],
    question_bundles: List[Dict[str, Any]],
) -> None:
    """Write an honest, schema-valid Stage-2 early checkpoint to /app/output/result.json."""
    cmeta = index_data.get("case_meta") or {}
    sources = [s.get("source_file") or s.get("source_id") for s in (index_data.get("sources") or [])]
    sections_toc = index_data.get("sections_toc") or []
    passages = index_data.get("passages") or []
    input_errors = index_data.get("input_errors") or []

    read_sections = [s["section_title"] for s in sections_toc if s.get("unreadable_count", 0) < s.get("count", 0)]
    unread_sections = [
        {"section": s["section_title"], "reason": "All passages unreadable/garbled or scanned without OCR"}
        for s in sections_toc
        if s.get("count", 0) > 0 and s.get("unreadable_count", 0) == s.get("count", 0)
    ]

    answers_stub = []
    for qb in question_bundles:
        is_err = qb["suggested_harbor_status"] == "input_error"
        answers_stub.append(
            {
                "question_id": qb["question_id"],
                "question": qb["question"],
                "status": "input_error" if is_err else "insufficient_evidence",
                "answerability": qb["suggested_answerability"],
                "answer": (
                    "[UNREADABLE] Stage-2 checkpoint: input/source readability error detected before synthesis."
                    if is_err
                    else "[UNVERIFIABLE] Stage-2 early checkpoint initialized after evidence retrieval; final grounded synthesis pending."
                ),
                "conditions": [],
                "claims": [],
                "unanswered_parts": [
                    {
                        "part": sq["text"],
                        "reason": "Stage-2 retrieval checkpoint prior to full answer synthesis.",
                        "marker": sq["support"]["recommended_marker"] or "[UNVERIFIABLE]",
                    }
                    for sq in qb["sub_questions"]
                ],
                "conflicts": [],
            }
        )

    payload: Dict[str, Any] = {
        "case_id": cmeta.get("case_id", ""),
        "paper_id": cmeta.get("paper_id", ""),
        "material_version": cmeta.get("material_version", ""),
        "status": "checkpoint_stage2_retrieval",
        "answers": answers_stub,
        "coverage": {
            "read_sections": read_sections,
            "unread_sections": unread_sections,
            "total_paragraphs": len(passages),
            "indexed_paragraphs": len(passages),
            "notes": (
                f"Stage-2 checkpoint: indexed {len(passages)} passages across {len(sources)} source(s); "
                f"unreadable_spans={len(index_data.get('unreadable_spans') or [])}, input_errors={len(input_errors)}."
            ),
        },
        "sources": sources,
        "uncertainty": [
            "Stage-2 early checkpoint written immediately after evidence retrieval to protect against runtime budget exhaustion; replace with verified Stage-3/Stage-4 final output."
        ],
        "change_records": [
            {
                "stage": "stage2_checkpoint",
                "action": "Initialized schema-valid checkpoint from deterministic retrieval bundle.",
            }
        ],
    }

    # Ensure any extra output_contract required top-level keys exist as non-null placeholders
    oc = cmeta.get("output_contract")
    req_fields: List[str] = []
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            req_fields = [str(k) for k in oc["required_fields"]]
        elif isinstance(oc.get("fields"), list):
            req_fields = [str(k) for k in oc["fields"]]
    elif isinstance(oc, list):
        req_fields = [str(k) for k in oc]
    for rk in req_fields:
        if rk not in payload:
            payload[rk] = ""

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="Hybrid evidence retrieval, conflict detection, and abstention analysis.")
    ap.add_argument("--index", default="/app/work/qa_index.json", help="Path to qa_index.json from Script 1")
    ap.add_argument("--questions", default=None, help="Optional JSON or Markdown file overriding questions from index")
    ap.add_argument("--lexicon", default=None, help="Optional path to bilingual_sci_terms.json")
    ap.add_argument("--query-expansions", default=None, help="Optional JSON mapping question_id -> list of extra query terms")
    ap.add_argument("--top-k", type=int, default=8, help="Max Hop-1 candidate passages per question")
    ap.add_argument("--out", default="/app/work/evidence_bundle.json", help="Output path for evidence bundle JSON")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path (e.g. /app/output/result.json) to write Stage-2 checkpoint")
    args = ap.parse_args()

    idx_path = Path(args.index)
    if not idx_path.is_file():
        print(f"[ERROR] Index file not found: {idx_path}", file=sys.stderr)
        return 2

    index_data = json.loads(idx_path.read_text(encoding="utf-8"))
    passages = index_data.get("passages") or []
    input_errors = index_data.get("input_errors") or []
    lexicon = load_lexicon(args.lexicon)
    questions = load_questions(index_data, args.questions)

    extra_map: Dict[str, List[str]] = {}
    if args.query_expansions and Path(args.query_expansions).is_file():
        raw_exp = json.loads(Path(args.query_expansions).read_text(encoding="utf-8"))
        if isinstance(raw_exp, dict):
            extra_map = {str(k): (v if isinstance(v, list) else [str(v)]) for k, v in raw_exp.items()}

    retriever = HybridRetriever(passages, lexicon)
    question_bundles: List[Dict[str, Any]] = []

    for q in questions:
        qid = q["question_id"]
        qtext = q["text"]
        q_extra = extra_map.get(qid) or []

        subqs = decompose_question(qid, qtext, q.get("sub_questions"))
        full_hits, full_concepts = retriever.score_query(qtext, extra_terms=q_extra, top_k=args.top_k)

        sub_results = []
        merged_by_pid: Dict[str, Dict[str, Any]] = {h["paragraph_id"]: h for h in full_hits}

        for sq in subqs:
            shits, scon = retriever.score_query(sq["text"], extra_terms=q_extra, top_k=max(5, args.top_k // 2 + 1))
            support = assess_subquestion_support(sq, shits, scon, passages, input_errors)
            for h in shits[:4]:
                if h["paragraph_id"] not in merged_by_pid or h["score"] > merged_by_pid[h["paragraph_id"]]["score"]:
                    merged_by_pid[h["paragraph_id"]] = h
            sub_results.append(
                {
                    "sub_question_id": sq["sub_question_id"],
                    "text": sq["text"],
                    "is_existence_check": sq["is_existence_check"],
                    "anchors": sq["anchors"],
                    "matched_concepts": scon,
                    "support": support,
                    "top_passages": shits[:5],
                }
            )

        merged_hits = sorted(merged_by_pid.values(), key=lambda x: (x["retrieval_hop"], -x["score"]))[: args.top_k + 4]
        conflicts = detect_conflicts(merged_hits)

        # Aggregate suggested answerability & Harbor status
        sub_levels = [sr["support"]["support_level"] for sr in sub_results]
        abstain_cnt = sum(1 for sr in sub_results if sr["support"]["abstention_trigger"])
        unreadable_cnt = sum(1 for lv in sub_levels if lv == "unreadable_source")

        if unreadable_cnt == len(sub_results):
            sug_ans = "unreadable_source"
            sug_status = "input_error"
        elif abstain_cnt == len(sub_results):
            sug_ans = "unanswerable_not_reported"
            sug_status = "insufficient_evidence"
        elif abstain_cnt > 0:
            sug_ans = "conflicting_evidence" if conflicts else "synthesized_multi_span"
            sug_status = "partial"
        elif conflicts:
            sug_ans = "conflicting_evidence"
            sug_status = "answered"
        elif "synthesized_multi_span" in sub_levels or len({h["section_id"] for h in merged_hits[:4]}) >= 2:
            sug_ans = "synthesized_multi_span"
            sug_status = "answered"
        else:
            sug_ans = "directly_answered"
            sug_status = "answered"

        question_bundles.append(
            {
                "question_id": qid,
                "question": qtext,
                "matched_concepts": full_concepts,
                "suggested_answerability": sug_ans,
                "suggested_harbor_status": sug_status,
                "sub_questions": sub_results,
                "conflict_alerts": conflicts,
                "candidate_passages": merged_hits,
            }
        )

    cmeta = index_data.get("case_meta") or {}
    bundle_payload = {
        "schema_version": "1.0.0",
        "case_id": cmeta.get("case_id", ""),
        "paper_id": cmeta.get("paper_id", ""),
        "material_version": cmeta.get("material_version", ""),
        "total_questions": len(question_bundles),
        "total_passages_indexed": len(passages),
        "unreadable_span_count": len(index_data.get("unreadable_spans") or []),
        "questions": question_bundles,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(bundle_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    if args.init_checkpoint:
        write_stage2_checkpoint(Path(args.init_checkpoint), index_data, question_bundles)

    total_conflicts = sum(len(q["conflict_alerts"]) for q in question_bundles)
    total_abstains = sum(
        sum(1 for sq in q["sub_questions"] if sq["support"]["abstention_trigger"])
        for q in question_bundles
    )
    print(
        f"[RETRIEVE_OK] questions={len(question_bundles)} conflicts_flagged={total_conflicts} "
        f"subq_abstention_triggers={total_abstains} out={out_path}"
        + (f" checkpoint={args.init_checkpoint}" if args.init_checkpoint else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
