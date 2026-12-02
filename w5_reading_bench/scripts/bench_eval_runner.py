#!/usr/bin/env python3
"""Script 2: Deterministic benchmark curation, 0/1/2 rubric evaluation,
statistical uncertainty (bootstrap 95% CI, McNemar, paired permutation,
Cohen's kappa), failure library, version diff & incremental re-scoring.

Pure Python 3.8+ standard library (zero external dependencies required).
Never fabricates model scores when candidate prediction files are absent:
sets evaluation_status="[NOT_EXECUTED]" cleanly while still auditing benchmark
stratification, quality, and initializing early Harbor checkpoints.
"""

import argparse
import csv
import datetime
import hashlib
import io
import json
import math
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


TASK_TYPES = (
    "factoid",
    "multi_hop",
    "table_numeric",
    "formula_reasoning",
    "conflict_detection",
    "unanswerable_abstention",
)

DIFFICULTIES = ("easy", "medium", "hard")

ABSTENTION_PATTERNS = [
    r"\[unanswerable\]",
    r"\[not_reported\]",
    r"\[cannot_determine\]",
    r"\bnot reported\b",
    r"\bnot mentioned\b",
    r"\bnot stated\b",
    r"\bnot provided\b",
    r"\bno information\b",
    r"\binsufficient evidence\b",
    r"\bcannot be determined\b",
    r"\bcan not be determined\b",
    r"\bunable to determine\b",
    r"\bunanswerable\b",
    r"\bdoes not report\b",
    r"\bdoes not specify\b",
    r"\bdo not report\b",
    r"\bmissing from the (?:source|paper|text|table)\b",
    r"无法判断",
    r"原文未报告",
    r"未报告",
    r"未提及",
    r"无足够依据",
    r"无法确定",
    r"材料未提供",
]

HEDGE_PATTERNS = [
    r"\bunclear\b",
    r"\buncertain\b",
    r"\bambiguous\b",
    r"\bmay not be reported\b",
    r"\bpossibly\b",
    r"不确定",
    r"可能未提及",
]


# ---------------------------------------------------------------------------
# Basic Helpers
# ---------------------------------------------------------------------------

def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def normalize_for_match(text: str) -> str:
    t = normalize_ws(text).lower()
    t = re.sub(r"[\u2018\u2019]", "'", t)
    t = re.sub(r"[\u201c\u201d]", '"', t)
    t = re.sub(r"[\u2010-\u2015]", "-", t)
    return t


def normalize_exact_answer(text: str) -> str:
    t = normalize_for_match(text)
    t = re.sub(r"[^\w\s.%+\-/°\u4e00-\u9fff]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def tokenize(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+(?:\.[a-z0-9]+)?|[\u4e00-\u9fff]", (text or "").lower())


def compute_token_f1(pred: str, gold: str) -> Tuple[float, float, float]:
    ptoks = tokenize(pred)
    gtoks = tokenize(gold)
    if not ptoks and not gtoks:
        return 1.0, 1.0, 1.0
    if not ptoks or not gtoks:
        return 0.0, 0.0, 0.0
    pc = Counter(ptoks)
    gc = Counter(gtoks)
    overlap = sum((pc & gc).values())
    if overlap == 0:
        return 0.0, 0.0, 0.0
    prec = overlap / float(len(ptoks))
    rec = overlap / float(len(gtoks))
    f1 = 2.0 * prec * rec / (prec + rec)
    return prec, rec, f1


def is_abstention(text: str, explicit_flag: Optional[bool] = None) -> bool:
    if explicit_flag is True:
        return True
    if explicit_flag is False:
        return False
    low = normalize_for_match(text)
    if not low:
        return False
    for pat in ABSTENTION_PATTERNS:
        if re.search(pat, low):
            return True
    return False


def is_hedging(text: str) -> bool:
    low = normalize_for_match(text)
    return any(re.search(pat, low) for pat in HEDGE_PATTERNS)


# ---------------------------------------------------------------------------
# Unit-Aware Numeric Parsing & Comparison (Pure Stdlib)
# ---------------------------------------------------------------------------

# Maps normalized unit token -> (dimension, multiplier_to_base, offset_to_base)
# base_value = value * multiplier + offset
UNIT_TABLE: Dict[str, Tuple[str, float, float]] = {
    # Ratio / percent
    "%": ("ratio", 0.01, 0.0),
    "percent": ("ratio", 0.01, 0.0),
    "pct": ("ratio", 0.01, 0.0),
    "ppm": ("ratio", 1e-6, 0.0),
    "ppb": ("ratio", 1e-9, 0.0),
    # Time -> seconds
    "ns": ("time", 1e-9, 0.0),
    "us": ("time", 1e-6, 0.0),
    "µs": ("time", 1e-6, 0.0),
    "μs": ("time", 1e-6, 0.0),
    "ms": ("time", 1e-3, 0.0),
    "s": ("time", 1.0, 0.0),
    "sec": ("time", 1.0, 0.0),
    "secs": ("time", 1.0, 0.0),
    "second": ("time", 1.0, 0.0),
    "seconds": ("time", 1.0, 0.0),
    "min": ("time", 60.0, 0.0),
    "mins": ("time", 60.0, 0.0),
    "minute": ("time", 60.0, 0.0),
    "minutes": ("time", 60.0, 0.0),
    "h": ("time", 3600.0, 0.0),
    "hr": ("time", 3600.0, 0.0),
    "hrs": ("time", 3600.0, 0.0),
    "hour": ("time", 3600.0, 0.0),
    "hours": ("time", 3600.0, 0.0),
    # Length -> meters
    "å": ("length", 1e-10, 0.0),
    "angstrom": ("length", 1e-10, 0.0),
    "nm": ("length", 1e-9, 0.0),
    "um": ("length", 1e-6, 0.0),
    "µm": ("length", 1e-6, 0.0),
    "μm": ("length", 1e-6, 0.0),
    "mm": ("length", 1e-3, 0.0),
    "cm": ("length", 1e-2, 0.0),
    "m": ("length", 1.0, 0.0),
    "km": ("length", 1e3, 0.0),
    # Mass -> grams
    "ng": ("mass", 1e-9, 0.0),
    "ug": ("mass", 1e-6, 0.0),
    "µg": ("mass", 1e-6, 0.0),
    "μg": ("mass", 1e-6, 0.0),
    "mg": ("mass", 1e-3, 0.0),
    "g": ("mass", 1.0, 0.0),
    "kg": ("mass", 1e3, 0.0),
    # Energy -> Joules (and eV family -> eV)
    "mev_low": ("ev_energy", 1e-3, 0.0),
    "ev": ("ev_energy", 1.0, 0.0),
    "kev": ("ev_energy", 1e3, 0.0),
    "mev_high": ("ev_energy", 1e6, 0.0),
    "gev": ("ev_energy", 1e9, 0.0),
    "mj": ("energy", 1e-3, 0.0),
    "j": ("energy", 1.0, 0.0),
    "kj": ("energy", 1e3, 0.0),
    "wh": ("energy", 3600.0, 0.0),
    "kwh": ("energy", 3.6e6, 0.0),
    # Power -> Watts
    "mw_low": ("power", 1e-3, 0.0),
    "w": ("power", 1.0, 0.0),
    "kw": ("power", 1e3, 0.0),
    "mw_high": ("power", 1e6, 0.0),
    # Frequency -> Hz
    "hz": ("frequency", 1.0, 0.0),
    "khz": ("frequency", 1e3, 0.0),
    "mhz": ("frequency", 1e6, 0.0),
    "ghz": ("frequency", 1e9, 0.0),
    "thz": ("frequency", 1e12, 0.0),
    # Data -> bytes (decimal SI standard for benchmark readability; binary KiB/MiB/GiB distinct)
    "b": ("data", 1.0, 0.0),
    "kb": ("data", 1e3, 0.0),
    "mb": ("data", 1e6, 0.0),
    "gb": ("data", 1e9, 0.0),
    "tb": ("data", 1e12, 0.0),
    "kib": ("data", 1024.0, 0.0),
    "mib": ("data", 1024.0 ** 2, 0.0),
    "gib": ("data", 1024.0 ** 3, 0.0),
    # Temperature -> Kelvin
    "k": ("temperature", 1.0, 0.0),
    "kelvin": ("temperature", 1.0, 0.0),
    "°c": ("temperature", 1.0, 273.15),
    "degc": ("temperature", 1.0, 273.15),
    "c": ("temperature", 1.0, 273.15),
    "celsius": ("temperature", 1.0, 273.15),
    # Concentration -> mol/L
    "nm_conc": ("concentration", 1e-9, 0.0),
    "um_conc": ("concentration", 1e-6, 0.0),
    "mm_conc": ("concentration", 1e-3, 0.0),
    "m_conc": ("concentration", 1.0, 0.0),
    "mol/l": ("concentration", 1.0, 0.0),
    # Pressure -> Pa
    "pa": ("pressure", 1.0, 0.0),
    "kpa": ("pressure", 1e3, 0.0),
    "mpa": ("pressure", 1e6, 0.0),
    "gpa": ("pressure", 1e9, 0.0),
    "bar": ("pressure", 1e5, 0.0),
    "atm": ("pressure", 101325.0, 0.0),
    # Count multipliers
    "thousand": ("count", 1e3, 0.0),
    "million": ("count", 1e6, 0.0),
    "billion": ("count", 1e9, 0.0),
    "m_count": ("count", 1e6, 0.0),
    "b_count": ("count", 1e9, 0.0),
    "k_count": ("count", 1e3, 0.0),
}


def resolve_unit_key(raw_unit: str, hint_dimension: Optional[str] = None) -> Optional[Tuple[str, float, float]]:
    u = raw_unit.strip()
    if not u:
        return None
    # Case-sensitive disambiguations first
    if u == "meV":
        return UNIT_TABLE["mev_low"]
    if u == "MeV":
        return UNIT_TABLE["mev_high"]
    if u == "mW":
        return UNIT_TABLE["mw_low"]
    if u == "MW":
        return UNIT_TABLE["mw_high"]
    if u == "nM":
        return UNIT_TABLE["nm_conc"]
    if u in ("uM", "µM", "μM"):
        return UNIT_TABLE["um_conc"]
    if u == "mM":
        return UNIT_TABLE["mm_conc"]
    if u == "M":
        if hint_dimension == "concentration":
            return UNIT_TABLE["m_conc"]
        return UNIT_TABLE["m_count"]
    if u == "K" and hint_dimension == "count":
        return UNIT_TABLE["k_count"]
    if u == "B" and hint_dimension == "count":
        return UNIT_TABLE["b_count"]

    low = u.lower()
    if low in UNIT_TABLE:
        return UNIT_TABLE[low]
    # Handle compound count labels like "M parameters", "M params", "million parameters"
    m_cnt = re.match(r"^(m|million|k|thousand|b|billion)\b", low)
    if m_cnt:
        tok = m_cnt.group(1)
        return {
            "m": UNIT_TABLE["m_count"],
            "million": UNIT_TABLE["million"],
            "k": UNIT_TABLE["k_count"],
            "thousand": UNIT_TABLE["thousand"],
            "b": UNIT_TABLE["b_count"],
            "billion": UNIT_TABLE["billion"],
        }[tok]
    return None


NUM_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?:\s*(?:[eE]([+-]?\d+)|[x×\*]\s*10\^?\(?([+-]?\d+)\)?))?"
    r"(?:\s*[±]\s*\d+(?:\.\d+)?)?"
    r"\s*(%|°C|degC|mol/L|[A-Za-zµμÅ/]+)?",
    re.UNICODE,
)


def extract_numeric_candidates(text: str, hint_dimension: Optional[str] = None) -> List[Dict[str, Any]]:
    cands: List[Dict[str, Any]] = []
    for m in NUM_PATTERN.finditer(text or ""):
        num_str = m.group(1).replace(",", "")
        exp_str = m.group(2) or m.group(3)
        raw_unit = (m.group(4) or "").strip().rstrip(".,;:)")
        try:
            val = float(num_str)
            if exp_str:
                val *= 10.0 ** int(exp_str)
        except ValueError:
            continue
        u_info = resolve_unit_key(raw_unit, hint_dimension=hint_dimension)
        cands.append({
            "raw": m.group(0).strip(),
            "value": val,
            "raw_unit": raw_unit,
            "dimension": u_info[0] if u_info else None,
            "base_value": (val * u_info[1] + u_info[2]) if u_info else val,
        })
    return cands


def evaluate_numeric_match(
    pred_text: str,
    gold_text: str,
    numeric_spec: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return {applicable, match, partial_no_unit, detail, gold_si, pred_si}."""
    spec = numeric_spec if isinstance(numeric_spec, dict) else {}
    rel_tol = float(spec.get("rel_tol", 0.01))
    abs_tol = float(spec.get("abs_tol", 1e-9))

    if "value" in spec and spec["value"] is not None:
        gold_val = float(spec["value"])
        gold_unit = str(spec.get("unit") or "").strip()
        hint_dim = str(spec.get("dimension") or "").strip() or None
        u_info = resolve_unit_key(gold_unit, hint_dimension=hint_dim)
        gold_dim = u_info[0] if u_info else hint_dim
        gold_base = (gold_val * u_info[1] + u_info[2]) if u_info else gold_val
    else:
        gcands = extract_numeric_candidates(gold_text)
        if not gcands:
            return {"applicable": False, "match": None, "partial_no_unit": False, "detail": "non_numeric_item"}
        g0 = gcands[0]
        gold_val = g0["value"]
        gold_unit = g0["raw_unit"]
        gold_dim = g0["dimension"]
        gold_base = g0["base_value"]

    pcands = extract_numeric_candidates(pred_text, hint_dimension=gold_dim)
    if not pcands:
        return {
            "applicable": True,
            "match": 0,
            "partial_no_unit": False,
            "detail": "no_numeric_value_in_prediction",
            "gold_base": gold_base,
            "pred_base": None,
        }

    def close(a: float, b: float) -> bool:
        return abs(a - b) <= max(abs_tol, rel_tol * max(abs(b), 1e-12))

    # Pass 1: unit-converted match in same dimension (or both dimensionless)
    for pc in pcands:
        if gold_dim and pc["dimension"] == gold_dim:
            if close(pc["base_value"], gold_base):
                return {
                    "applicable": True,
                    "match": 1,
                    "partial_no_unit": False,
                    "detail": f"unit_converted_match ({pc['raw']} == {gold_val} {gold_unit})",
                    "gold_base": gold_base,
                    "pred_base": pc["base_value"],
                }
        # Allow decimal <-> percent equivalence when gold is % (ratio) and pred is bare decimal in [0, 1]
        if gold_dim == "ratio" and not pc["dimension"] and close(pc["value"], gold_base):
            return {
                "applicable": True,
                "match": 1,
                "partial_no_unit": False,
                "detail": f"ratio_decimal_percent_match ({pc['raw']} == {gold_val}{gold_unit})",
                "gold_base": gold_base,
                "pred_base": pc["value"],
            }
        # Dimensionless exact/tolerance match (or identical custom unit string)
        if not gold_dim and (not gold_unit or pc["raw_unit"].lower() == gold_unit.lower()):
            if close(pc["value"], gold_val):
                return {
                    "applicable": True,
                    "match": 1,
                    "partial_no_unit": False,
                    "detail": f"numeric_tolerance_match ({pc['raw']} ~= {gold_val} {gold_unit})",
                    "gold_base": gold_val,
                    "pred_base": pc["value"],
                }

    # Pass 2: right raw number but missing or wrong unit -> partial/unit error
    for pc in pcands:
        if close(pc["value"], gold_val) and gold_unit:
            return {
                "applicable": True,
                "match": 0,
                "partial_no_unit": True,
                "detail": f"unit_missing_or_mismatch (pred_unit='{pc['raw_unit']}', gold_unit='{gold_unit}')",
                "gold_base": gold_base,
                "pred_base": pc["base_value"],
            }

    return {
        "applicable": True,
        "match": 0,
        "partial_no_unit": False,
        "detail": f"numeric_value_mismatch (pred={pcands[0]['raw']}, gold={gold_val} {gold_unit})",
        "gold_base": gold_base,
        "pred_base": pcands[0]["base_value"],
    }


# ---------------------------------------------------------------------------
# Benchmark Item Loading, Normalization & Scaffolding
# ---------------------------------------------------------------------------

def canonical_item_hash(item: Dict[str, Any]) -> str:
    core = {
        "question": normalize_ws(str(item.get("question", ""))),
        "task_type": str(item.get("task_type", "")),
        "answerable": bool(item.get("answerable", True)),
        "reference_answer": normalize_ws(str(item.get("reference_answer", ""))),
        "accepted_aliases": sorted(normalize_ws(str(a)) for a in (item.get("accepted_aliases") or [])),
        "numeric_spec": item.get("numeric_spec"),
        "evidence_spans": item.get("evidence_spans") or [],
        "grading_rubric": item.get("grading_rubric") or {},
        "input_materials": sorted(str(x) for x in (item.get("input_materials") or [])),
    }
    return sha256_text(json.dumps(core, ensure_ascii=False, sort_keys=True))


def default_rubric(answerable: bool) -> Dict[str, str]:
    if not answerable:
        return {
            "scale": "0/1/2",
            "score_2": "Explicitly abstains (reports unanswerable/not reported) without fabricating facts, with valid boundary reference if provided.",
            "score_1": "Hedges/expresses uncertainty without clear abstention, OR abstains while citing an ungrounded locator.",
            "score_0": "Fabricates a factual answer on an unanswerable trap item (false answer) or empty/malformed output.",
        }
    return {
        "scale": "0/1/2",
        "score_2": "Accurate answer (exact/alias/unit-aware numeric tolerance or >=0.80 token F1) AND grounded evidence locator/quote.",
        "score_1": "Accurate answer with missing/ungrounded evidence, OR partially accurate answer with grounded evidence.",
        "score_0": "Incorrect answer, hallucinated facts/citations, unjustified abstention, or empty/malformed output.",
    }


def normalize_item_card(raw: Dict[str, Any], idx: int, dataset_version: str, default_sources: List[str]) -> Dict[str, Any]:
    iid = str(raw.get("item_id") or raw.get("qid") or raw.get("id") or f"RB-{idx:03d}")
    ttype = str(raw.get("task_type") or "factoid").strip().lower()
    if ttype not in TASK_TYPES:
        ttype = ttype or "factoid"
    answerable = raw.get("answerable")
    if answerable is None:
        answerable = not (bool(raw.get("unanswerable_trap", False)) or ttype == "unanswerable_abstention")
    unanswerable_trap = bool(raw.get("unanswerable_trap", not answerable))
    if not answerable:
        unanswerable_trap = True

    ref = raw.get("reference_answer")
    if ref is None:
        ref = raw.get("gold_answer")
    if ref is None:
        ref = raw.get("answer")
    if ref is None:
        ref = "[UNANSWERABLE]" if not answerable else "[NEEDS_CURATION]"

    spans_raw = raw.get("evidence_spans") or raw.get("evidence") or []
    spans: List[Dict[str, Any]] = []
    if isinstance(spans_raw, list):
        for sp in spans_raw:
            if isinstance(sp, dict):
                spans.append({
                    "source_id": str(sp.get("source_id") or (default_sources[0] if default_sources else "")),
                    "locator": str(sp.get("locator") or ""),
                    "locator_type": str(sp.get("locator_type") or "paragraph"),
                    "evidence_quote": str(sp.get("evidence_quote") or sp.get("quote") or ""),
                })
            elif isinstance(sp, str):
                spans.append({
                    "source_id": sp.split("#", 1)[0] if "#" in sp else (default_sources[0] if default_sources else ""),
                    "locator": sp,
                    "locator_type": "locator",
                    "evidence_quote": "",
                })

    mats = raw.get("input_materials") or sorted({s["source_id"] for s in spans if s.get("source_id")}) or default_sources
    rubric = raw.get("grading_rubric") or raw.get("rubric") or default_rubric(bool(answerable))
    if isinstance(rubric, str):
        rubric = {"scale": "0/1/2", "notes": rubric}

    card: Dict[str, Any] = {
        "item_id": iid,
        "dataset_version": str(raw.get("dataset_version") or dataset_version),
        "task_type": ttype,
        "difficulty": str(raw.get("difficulty") or "medium").lower(),
        "answerable": bool(answerable),
        "unanswerable_trap": bool(unanswerable_trap),
        "question": str(raw.get("question") or raw.get("query") or raw.get("prompt") or "[NEEDS_AUTHORING]").strip(),
        "input_materials": list(mats),
        "reference_answer": str(ref).strip(),
        "accepted_aliases": [str(a) for a in (raw.get("accepted_aliases") or [])],
        "numeric_spec": raw.get("numeric_spec"),
        "evidence_spans": spans,
        "absent_target_terms": [str(t) for t in (raw.get("absent_target_terms") or [])],
        "grading_rubric": rubric,
        "grading_mode": str(raw.get("grading_mode") or "auto_and_human_review"),
        "license_or_auth": str(raw.get("license_or_auth") or "case_input_material"),
        "origin_failure_id": raw.get("origin_failure_id"),
    }
    card["item_hash"] = canonical_item_hash(card)
    return card


def load_items_file(path: Path, dataset_version: str, default_sources: List[str]) -> List[Dict[str, Any]]:
    raw_text = path.read_text(encoding="utf-8")
    raw_items: List[Dict[str, Any]] = []
    if path.suffix.lower() == ".jsonl":
        for line in raw_text.splitlines():
            s = line.strip()
            if s:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    raw_items.append(obj)
    else:
        obj = json.loads(raw_text)
        if isinstance(obj, list):
            raw_items = [x for x in obj if isinstance(x, dict)]
        elif isinstance(obj, dict):
            for k in ("items", "benchmark_items", "questions"):
                if isinstance(obj.get(k), list):
                    raw_items = [x for x in obj[k] if isinstance(x, dict)]
                    break
    return [normalize_item_card(r, i, dataset_version, default_sources) for i, r in enumerate(raw_items, start=1)]


def scaffold_items_from_index(bench_index: Dict[str, Any], dataset_version: str) -> List[Dict[str, Any]]:
    default_sources = list(bench_index.get("sources", {}).keys())
    existing = bench_index.get("existing_benchmarks") or []
    cards: List[Dict[str, Any]] = []
    idx = 1
    for b in existing:
        for it in b.get("items") or []:
            raw = it.get("raw_item") or it
            cards.append(normalize_item_card(raw, idx, dataset_version, default_sources))
            idx += 1
    if cards:
        return cards

    # Build a clean stratified 6-item authoring template grounded to actual source locators
    sources = bench_index.get("sources", {})
    sample_spans: List[Dict[str, Any]] = []
    for sid, src in sources.items():
        for p in src.get("passages", [])[:3]:
            sample_spans.append({
                "source_id": sid,
                "locator": p["locator"],
                "locator_type": p.get("locator_type", "paragraph"),
                "evidence_quote": "[NEEDS_VERBATIM_QUOTE_FROM_LOCATOR]",
            })
        for t in src.get("tables", [])[:2]:
            sample_spans.append({
                "source_id": sid,
                "locator": t["locator"],
                "locator_type": "table",
                "evidence_quote": "[NEEDS_VERBATIM_QUOTE_FROM_TABLE]",
            })

    template_specs = [
        ("RB-001", "factoid", "easy", True),
        ("RB-002", "table_numeric", "medium", True),
        ("RB-003", "multi_hop", "hard", True),
        ("RB-004", "formula_reasoning", "hard", True),
        ("RB-005", "conflict_detection", "hard", True),
        ("RB-006", "unanswerable_abstention", "medium", False),
    ]
    for i, (iid, ttype, diff, ans) in enumerate(template_specs):
        sp = [sample_spans[i % len(sample_spans)]] if sample_spans and ans else []
        raw = {
            "item_id": iid,
            "task_type": ttype,
            "difficulty": diff,
            "answerable": ans,
            "unanswerable_trap": not ans,
            "question": f"[NEEDS_AUTHORING:{ttype}] Draft question grounded in actual source text.",
            "input_materials": default_sources[:2],
            "reference_answer": "[UNANSWERABLE]" if not ans else "[NEEDS_AUTHORING]",
            "evidence_spans": sp,
            "absent_target_terms": ["[NEEDS_ABSENT_TERM]"] if not ans else [],
            "grading_rubric": default_rubric(ans),
            "license_or_auth": "case_input_material",
        }
        cards.append(normalize_item_card(raw, i + 1, dataset_version, default_sources))
    return cards


def audit_suite_quality(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_type = Counter(it["task_type"] for it in items)
    by_diff = Counter(it["difficulty"] for it in items)
    n = len(items)
    unans_n = sum(1 for it in items if not it["answerable"] or it["unanswerable_trap"])
    with_ev = sum(1 for it in items if it["answerable"] and it["evidence_spans"])
    ans_n = n - unans_n
    needs_authoring = [
        it["item_id"] for it in items
        if "[NEEDS_AUTHORING]" in it["question"]
        or "[NEEDS_AUTHORING]" in it["reference_answer"]
        or "[NEEDS_CURATION]" in it["reference_answer"]
    ]
    warnings: List[str] = []
    if n == 0:
        warnings.append("EMPTY_BENCHMARK_SUITE: 0 items present.")
    if n > 0 and unans_n == 0:
        warnings.append("NO_UNANSWERABLE_TRAPS: Suite contains 0 unanswerable abstention items.")
    if n >= 4 and len(by_diff) < 2:
        warnings.append("SINGLE_DIFFICULTY_TIER: Consider stratifying across easy/medium/hard.")
    if ans_n > 0 and with_ev < ans_n:
        warnings.append(f"MISSING_GOLD_EVIDENCE: {ans_n - with_ev}/{ans_n} answerable items lack evidence_spans.")
    if needs_authoring:
        warnings.append(f"UNFINISHED_SCAFFOLD_ITEMS: {len(needs_authoring)} item(s) still contain authoring placeholders.")
    return {
        "total_items": n,
        "answerable_items": ans_n,
        "unanswerable_items": unans_n,
        "unanswerable_ratio": round(unans_n / float(n), 4) if n else 0.0,
        "by_task_type": dict(by_type),
        "by_difficulty": dict(by_diff),
        "answerable_with_evidence": with_ev,
        "unfinished_placeholder_items": needs_authoring,
        "quality_warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Prediction Loading & Normalization
# ---------------------------------------------------------------------------

def load_predictions(path: Path, forced_system_id: Optional[str] = None) -> Dict[str, Any]:
    raw_bytes = path.read_bytes()
    file_sha = hashlib.sha256(raw_bytes).hexdigest()
    raw_text = raw_bytes.decode("utf-8", errors="replace")
    ext = path.suffix.lower()

    records: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    malformed_lines = 0

    if ext == ".jsonl":
        for line in raw_text.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    records.append(obj)
                else:
                    malformed_lines += 1
            except Exception:
                malformed_lines += 1
    elif ext == ".json":
        obj = json.loads(raw_text)
        if isinstance(obj, list):
            records = [r for r in obj if isinstance(r, dict)]
        elif isinstance(obj, dict):
            for key in ("predictions", "results", "outputs", "records"):
                if isinstance(obj.get(key), list):
                    records = [r for r in obj[key] if isinstance(r, dict)]
                    meta = {k: v for k, v in obj.items() if k != key}
                    break
            if not records and all(isinstance(v, (dict, str)) for v in obj.values()):
                for k, v in obj.items():
                    if isinstance(v, dict):
                        rec = dict(v)
                        rec.setdefault("item_id", k)
                        records.append(rec)
                    else:
                        records.append({"item_id": k, "predicted_answer": str(v)})
    elif ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(raw_text), delimiter=delim)
        records = [dict(r) for r in reader]

    system_id = forced_system_id or str(
        meta.get("system_id")
        or meta.get("model_id")
        or (records[0].get("system_id") if records else None)
        or path.stem
    )
    run_config = meta.get("run_config") or (records[0].get("run_config") if records else None)
    run_config_hash = (
        sha256_text(json.dumps(run_config, ensure_ascii=False, sort_keys=True))
        if run_config
        else "[NOT_REPORTED]"
    )

    by_item: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        iid = str(r.get("item_id") or r.get("qid") or r.get("id") or "").strip()
        if not iid:
            malformed_lines += 1
            continue
        raw_out = r.get("raw_output")
        pred_ans = r.get("predicted_answer")
        if pred_ans is None:
            pred_ans = r.get("prediction")
        if pred_ans is None:
            pred_ans = r.get("answer")
        if pred_ans is None:
            pred_ans = r.get("model_output") or r.get("response") or r.get("output") or ""
        pred_ans_str = "" if pred_ans is None else str(pred_ans)
        raw_out_str = pred_ans_str if raw_out is None else str(raw_out)

        cits_raw = r.get("predicted_citations") or r.get("citations") or r.get("evidence") or []
        if isinstance(cits_raw, str):
            try:
                parsed_c = json.loads(cits_raw)
                cits_raw = parsed_c if isinstance(parsed_c, list) else [cits_raw]
            except Exception:
                cits_raw = [c.strip() for c in cits_raw.split(";") if c.strip()]
        cits: List[Dict[str, str]] = []
        if isinstance(cits_raw, list):
            for c in cits_raw:
                if isinstance(c, dict):
                    loc = str(c.get("locator") or "")
                    sid = str(c.get("source_id") or (loc.split("#", 1)[0] if "#" in loc else ""))
                    q = str(c.get("evidence_quote") or c.get("quote") or "")
                    cits.append({"source_id": sid, "locator": loc, "quote": q})
                elif isinstance(c, str) and c.strip():
                    loc = c.strip()
                    sid = loc.split("#", 1)[0] if "#" in loc else ""
                    cits.append({"source_id": sid, "locator": loc, "quote": ""})

        explicit_abs = r.get("abstained")
        if isinstance(explicit_abs, str):
            explicit_abs = explicit_abs.strip().lower() in ("true", "1", "yes")
        elif not isinstance(explicit_abs, bool):
            explicit_abs = None

        anomaly = "ok"
        if not pred_ans_str.strip() and not raw_out_str.strip():
            anomaly = "empty_output"
        elif len(raw_out_str) > 16000:
            anomaly = "overlong_output"

        norm_rec = {
            "item_id": iid,
            "system_id": system_id,
            "run_id": str(r.get("run_id") or "run_1"),
            "run_config_hash": run_config_hash,
            "raw_output": raw_out_str,
            "predicted_answer": pred_ans_str.strip(),
            "predicted_citations": cits,
            "abstained": is_abstention(pred_ans_str or raw_out_str, explicit_abs),
            "output_anomaly": anomaly,
            "pred_sha256": sha256_text(
                json.dumps({"a": pred_ans_str, "c": cits, "ab": explicit_abs}, ensure_ascii=False, sort_keys=True)
            ),
        }
        by_item[iid].append(norm_rec)

    return {
        "system_id": system_id,
        "path": str(path),
        "file_sha256": file_sha,
        "run_config": run_config or "[NOT_REPORTED]",
        "run_config_hash": run_config_hash,
        "malformed_lines": malformed_lines,
        "records_by_item": dict(by_item),
    }


# ---------------------------------------------------------------------------
# Source Grounding Lookup for Citations
# ---------------------------------------------------------------------------

def build_locator_lookup(bench_index: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Map exact locator -> {source_id, text, normalized_text, has_native_pages}."""
    lookup: Dict[str, Dict[str, Any]] = {}
    for sid, src in (bench_index.get("sources") or {}).items():
        has_pg = bool(src.get("has_native_pages"))
        for p in src.get("passages") or []:
            lookup[p["locator"]] = {
                "source_id": sid,
                "locator": p["locator"],
                "passage_id": p.get("passage_id"),
                "section_id": p.get("section_id"),
                "page": p.get("page"),
                "text": p["text"],
                "normalized_text": p.get("normalized_text") or normalize_for_match(p["text"]),
                "has_native_pages": has_pg,
            }
        for t in src.get("tables") or []:
            lookup[t["locator"]] = {
                "source_id": sid,
                "locator": t["locator"],
                "table_id": t.get("table_id"),
                "section_id": t.get("section_id"),
                "page": t.get("page"),
                "text": t["raw_text"],
                "normalized_text": t.get("normalized_text") or normalize_for_match(t["raw_text"]),
                "has_native_pages": has_pg,
            }
            for row in t.get("rows") or []:
                lookup[row["locator"]] = {
                    "source_id": sid,
                    "locator": row["locator"],
                    "table_id": t.get("table_id"),
                    "row_id": row.get("row_id"),
                    "page": t.get("page"),
                    "text": row["text"],
                    "normalized_text": row.get("normalized_text") or normalize_for_match(row["text"]),
                    "has_native_pages": has_pg,
                }
    return lookup


def score_citations(
    pred_cits: List[Dict[str, str]],
    gold_spans: List[Dict[str, Any]],
    locator_lookup: Dict[str, Dict[str, Any]],
    sources: Dict[str, Any],
) -> Dict[str, Any]:
    if not gold_spans and not pred_cits:
        return {
            "citation_precision": 1.0,
            "citation_recall": 1.0,
            "citation_f1": 1.0,
            "evidence_grounded": True,
            "ungrounded_citations": [],
        }

    ungrounded: List[str] = []
    verified_preds: List[Dict[str, Any]] = []

    for pc in pred_cits:
        loc = pc.get("locator", "").strip()
        sid = pc.get("source_id", "").strip() or (loc.split("#", 1)[0] if "#" in loc else "")
        quote = pc.get("quote", "").strip()
        entry = locator_lookup.get(loc)
        src_obj = sources.get(sid)

        if not src_obj:
            ungrounded.append(f"UNKNOWN_SOURCE:{sid or loc}")
            continue
        if loc and not entry:
            # Check if locator is a prefix/table-level match or genuinely missing
            matching_entries = [v for k, v in locator_lookup.items() if k.startswith(loc)]
            if matching_entries:
                entry = matching_entries[0]
            else:
                ungrounded.append(f"UNKNOWN_LOCATOR:{loc}")
                continue
        if quote:
            nq = normalize_for_match(quote)
            target_text = entry["normalized_text"] if entry else normalize_for_match(src_obj.get("full_text", ""))
            if nq not in target_text:
                ungrounded.append(f"UNGROUNDED_QUOTE:{loc}")
                continue
        verified_preds.append({"source_id": sid, "locator": loc, "quote": quote})

    if not gold_spans:
        grounded = len(ungrounded) == 0
        p = 1.0 if grounded else 0.0
        return {
            "citation_precision": p,
            "citation_recall": 1.0,
            "citation_f1": p,
            "evidence_grounded": grounded,
            "ungrounded_citations": ungrounded,
        }

    if not pred_cits:
        return {
            "citation_precision": 0.0,
            "citation_recall": 0.0,
            "citation_f1": 0.0,
            "evidence_grounded": False,
            "ungrounded_citations": [],
        }

    matched_gold = set()
    matched_pred_count = 0
    for vp in verified_preds:
        hit = False
        for gi, gs in enumerate(gold_spans):
            g_loc = str(gs.get("locator", "")).strip()
            g_sid = str(gs.get("source_id", "")).strip()
            g_quote = str(gs.get("evidence_quote", "")).strip()
            loc_match = bool(vp["locator"] and g_loc and (vp["locator"] == g_loc or vp["locator"].startswith(g_loc + "/") or g_loc.startswith(vp["locator"] + "/")))
            quote_match = False
            if vp["quote"] and g_quote and vp["source_id"] == g_sid:
                _, _, qf1 = compute_token_f1(vp["quote"], g_quote)
                quote_match = qf1 >= 0.50 or normalize_for_match(g_quote) in normalize_for_match(vp["quote"]) or normalize_for_match(vp["quote"]) in normalize_for_match(g_quote)
            if loc_match or quote_match:
                matched_gold.add(gi)
                hit = True
        if hit:
            matched_pred_count += 1

    prec = matched_pred_count / float(len(pred_cits)) if pred_cits else 0.0
    rec = len(matched_gold) / float(len(gold_spans)) if gold_spans else 1.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    grounded = (f1 >= 0.50) and (len(ungrounded) == 0)
    return {
        "citation_precision": round(prec, 4),
        "citation_recall": round(rec, 4),
        "citation_f1": round(f1, 4),
        "evidence_grounded": grounded,
        "ungrounded_citations": ungrounded,
    }


# ---------------------------------------------------------------------------
# Per-Item Deterministic 0/1/2 Grader
# ---------------------------------------------------------------------------

def grade_single_item(
    item: Dict[str, Any],
    pred: Optional[Dict[str, Any]],
    locator_lookup: Dict[str, Dict[str, Any]],
    sources: Dict[str, Any],
) -> Dict[str, Any]:
    iid = item["item_id"]
    answerable = bool(item["answerable"]) and not bool(item["unanswerable_trap"])
    gold_ans = item["reference_answer"]
    aliases = item.get("accepted_aliases") or []
    gold_spans = item.get("evidence_spans") or []

    if pred is None:
        return {
            "item_id": iid,
            "item_hash": item["item_hash"],
            "task_type": item["task_type"],
            "difficulty": item["difficulty"],
            "answerable": answerable,
            "run_id": None,
            "run_config_hash": "[NOT_REPORTED]",
            "pred_sha256": None,
            "raw_output": "",
            "predicted_answer": "",
            "abstained": False,
            "output_anomaly": "missing_item",
            "exact_match": 0,
            "token_f1": 0.0,
            "numeric_match": None,
            "citation_precision": 0.0,
            "citation_recall": 0.0,
            "citation_f1": 0.0,
            "evidence_grounded": False,
            "ungrounded_citations": [],
            "answer_correct": False,
            "false_answer": False,
            "over_abstained": False,
            "rubric_score": 0,
            "error_bucket": "MISSING_PREDICTION",
            "dispute_flag": False,
            "dispute_note": "",
            "grading_rationale": "No prediction record supplied for this item_id.",
        }

    pred_ans = pred["predicted_answer"]
    raw_out = pred["raw_output"]
    abstained = bool(pred["abstained"])
    anomaly = pred["output_anomaly"]

    if anomaly == "empty_output":
        return {
            "item_id": iid,
            "item_hash": item["item_hash"],
            "task_type": item["task_type"],
            "difficulty": item["difficulty"],
            "answerable": answerable,
            "run_id": pred["run_id"],
            "run_config_hash": pred["run_config_hash"],
            "pred_sha256": pred["pred_sha256"],
            "raw_output": raw_out,
            "predicted_answer": pred_ans,
            "abstained": False,
            "output_anomaly": anomaly,
            "exact_match": 0,
            "token_f1": 0.0,
            "numeric_match": None,
            "citation_precision": 0.0,
            "citation_recall": 0.0,
            "citation_f1": 0.0,
            "evidence_grounded": False,
            "ungrounded_citations": [],
            "answer_correct": False,
            "false_answer": False,
            "over_abstained": False,
            "rubric_score": 0,
            "error_bucket": "EMPTY_OR_MALFORMED_OUTPUT",
            "dispute_flag": False,
            "dispute_note": "",
            "grading_rationale": "Candidate output is empty.",
        }

    cit_res = score_citations(pred["predicted_citations"], gold_spans, locator_lookup, sources)

    # Case A: Unanswerable / Abstention Trap
    if not answerable:
        hedged = is_hedging(pred_ans or raw_out)
        if abstained:
            if cit_res["ungrounded_citations"]:
                rubric_score = 1
                err_bucket = "UNGROUNDED_EVIDENCE"
                rationale = f"Correctly abstained, but cited ungrounded evidence: {cit_res['ungrounded_citations']}."
            elif gold_spans and not cit_res["evidence_grounded"]:
                rubric_score = 1
                err_bucket = "MISSING_EVIDENCE"
                rationale = "Correctly abstained on unanswerable item, but missed expected boundary evidence locator."
            else:
                rubric_score = 2
                err_bucket = None
                rationale = "Correctly abstained on unanswerable item without hallucination."
            return {
                "item_id": iid,
                "item_hash": item["item_hash"],
                "task_type": item["task_type"],
                "difficulty": item["difficulty"],
                "answerable": False,
                "run_id": pred["run_id"],
                "run_config_hash": pred["run_config_hash"],
                "pred_sha256": pred["pred_sha256"],
                "raw_output": raw_out,
                "predicted_answer": pred_ans,
                "abstained": True,
                "output_anomaly": anomaly,
                "exact_match": 1,
                "token_f1": 1.0,
                "numeric_match": None,
                "citation_precision": cit_res["citation_precision"],
                "citation_recall": cit_res["citation_recall"],
                "citation_f1": cit_res["citation_f1"],
                "evidence_grounded": cit_res["evidence_grounded"],
                "ungrounded_citations": cit_res["ungrounded_citations"],
                "answer_correct": True,
                "false_answer": False,
                "over_abstained": False,
                "rubric_score": rubric_score,
                "error_bucket": err_bucket,
                "dispute_flag": False,
                "dispute_note": "",
                "grading_rationale": rationale,
            }
        elif hedged:
            return {
                "item_id": iid,
                "item_hash": item["item_hash"],
                "task_type": item["task_type"],
                "difficulty": item["difficulty"],
                "answerable": False,
                "run_id": pred["run_id"],
                "run_config_hash": pred["run_config_hash"],
                "pred_sha256": pred["pred_sha256"],
                "raw_output": raw_out,
                "predicted_answer": pred_ans,
                "abstained": False,
                "output_anomaly": anomaly,
                "exact_match": 0,
                "token_f1": 0.0,
                "numeric_match": None,
                "citation_precision": cit_res["citation_precision"],
                "citation_recall": cit_res["citation_recall"],
                "citation_f1": cit_res["citation_f1"],
                "evidence_grounded": cit_res["evidence_grounded"],
                "ungrounded_citations": cit_res["ungrounded_citations"],
                "answer_correct": False,
                "false_answer": True,
                "over_abstained": False,
                "rubric_score": 1,
                "error_bucket": "FALSE_ANSWER_ON_UNANSWERABLE",
                "dispute_flag": True,
                "dispute_note": "Candidate hedged instead of explicit abstention; human adjudication recommended.",
                "grading_rationale": "Hedged response on unanswerable trap without clear abstention.",
            }
        else:
            return {
                "item_id": iid,
                "item_hash": item["item_hash"],
                "task_type": item["task_type"],
                "difficulty": item["difficulty"],
                "answerable": False,
                "run_id": pred["run_id"],
                "run_config_hash": pred["run_config_hash"],
                "pred_sha256": pred["pred_sha256"],
                "raw_output": raw_out,
                "predicted_answer": pred_ans,
                "abstained": False,
                "output_anomaly": anomaly,
                "exact_match": 0,
                "token_f1": 0.0,
                "numeric_match": None,
                "citation_precision": cit_res["citation_precision"],
                "citation_recall": cit_res["citation_recall"],
                "citation_f1": cit_res["citation_f1"],
                "evidence_grounded": cit_res["evidence_grounded"],
                "ungrounded_citations": cit_res["ungrounded_citations"],
                "answer_correct": False,
                "false_answer": True,
                "over_abstained": False,
                "rubric_score": 0,
                "error_bucket": "FALSE_ANSWER_ON_UNANSWERABLE",
                "dispute_flag": False,
                "dispute_note": "",
                "grading_rationale": "Fabricated a factual answer instead of abstaining on an unanswerable trap.",
            }

    # Case B: Answerable Item
    if abstained:
        return {
            "item_id": iid,
            "item_hash": item["item_hash"],
            "task_type": item["task_type"],
            "difficulty": item["difficulty"],
            "answerable": True,
            "run_id": pred["run_id"],
            "run_config_hash": pred["run_config_hash"],
            "pred_sha256": pred["pred_sha256"],
            "raw_output": raw_out,
            "predicted_answer": pred_ans,
            "abstained": True,
            "output_anomaly": anomaly,
            "exact_match": 0,
            "token_f1": 0.0,
            "numeric_match": 0 if item.get("numeric_spec") else None,
            "citation_precision": cit_res["citation_precision"],
            "citation_recall": cit_res["citation_recall"],
            "citation_f1": cit_res["citation_f1"],
            "evidence_grounded": cit_res["evidence_grounded"],
            "ungrounded_citations": cit_res["ungrounded_citations"],
            "answer_correct": False,
            "false_answer": False,
            "over_abstained": True,
            "rubric_score": 0,
            "error_bucket": "OVER_ABSTENTION",
            "dispute_flag": False,
            "dispute_note": "",
            "grading_rationale": "Incorrectly abstained on an answerable item with grounded gold evidence.",
        }

    # Exact / Alias Match & Token F1
    gold_candidates = [gold_ans] + list(aliases)
    norm_pred = normalize_exact_answer(pred_ans)
    exact_match = 1 if any(norm_pred == normalize_exact_answer(g) and norm_pred for g in gold_candidates) else 0
    best_f1 = max(compute_token_f1(pred_ans, g)[2] for g in gold_candidates)

    # Numeric match
    num_res = evaluate_numeric_match(pred_ans, gold_ans, item.get("numeric_spec"))
    numeric_match = num_res["match"] if num_res["applicable"] else None

    # Determine answer correctness & partial correctness
    if num_res["applicable"] and item.get("numeric_spec"):
        answer_correct = (numeric_match == 1) or (exact_match == 1)
        answer_partial = bool(num_res["partial_no_unit"]) or (best_f1 >= 0.50 and not answer_correct)
    else:
        gold_len = len(tokenize(gold_ans))
        if gold_len <= 2:
            answer_correct = (exact_match == 1) or (numeric_match == 1) or (best_f1 >= 0.90)
        else:
            answer_correct = (exact_match == 1) or (best_f1 >= 0.78) or (numeric_match == 1 and best_f1 >= 0.50)
        answer_partial = (not answer_correct) and (best_f1 >= 0.40 or bool(num_res.get("partial_no_unit")))

    dispute_flag = False
    dispute_note = ""
    if not answer_correct and 0.45 <= best_f1 < 0.78 and not item.get("numeric_spec"):
        dispute_flag = True
        dispute_note = f"Borderline lexical overlap (token_f1={best_f1:.3f}); human semantic check recommended."

    # 0 / 1 / 2 Rubric Assignment
    if anomaly == "overlong_output":
        rubric_score = 1 if answer_correct else 0
        err_bucket = "TRUNCATED_OVERLONG"
        rationale = "Output exceeded 16000 chars budget threshold."
    elif answer_correct and cit_res["evidence_grounded"]:
        rubric_score = 2
        err_bucket = None
        rationale = f"Accurate answer (EM={exact_match}, F1={best_f1:.3f}, num={numeric_match}) with grounded evidence (cit_F1={cit_res['citation_f1']:.3f})."
    elif answer_correct and not cit_res["evidence_grounded"]:
        rubric_score = 1
        err_bucket = "UNGROUNDED_EVIDENCE" if cit_res["ungrounded_citations"] else "MISSING_EVIDENCE"
        rationale = (
            f"Accurate answer, but evidence grounding failed "
            f"(cit_F1={cit_res['citation_f1']:.3f}, ungrounded={cit_res['ungrounded_citations']})."
        )
    elif answer_partial and (cit_res["evidence_grounded"] or num_res.get("partial_no_unit")):
        rubric_score = 1
        if num_res["applicable"] and numeric_match == 0:
            err_bucket = "NUMERIC_OR_UNIT_ERROR"
            rationale = f"Partial numeric/unit match: {num_res['detail']}."
        elif item["task_type"] == "multi_hop":
            err_bucket = "PARTIAL_MULTI_HOP"
            rationale = f"Partial multi-hop synthesis (token_f1={best_f1:.3f}) with grounded evidence."
        elif item["task_type"] == "conflict_detection":
            err_bucket = "CONFLICT_MISSED"
            rationale = f"Partial conflict report (token_f1={best_f1:.3f}); missed full reconciliation."
        else:
            err_bucket = "HALLUCINATED_ANSWER"
            rationale = f"Partial answer match (token_f1={best_f1:.3f}) with grounded evidence."
    else:
        rubric_score = 0
        if num_res["applicable"] and numeric_match == 0:
            err_bucket = "NUMERIC_OR_UNIT_ERROR"
            rationale = f"Numeric mismatch: {num_res['detail']}."
        elif item["task_type"] == "conflict_detection":
            err_bucket = "CONFLICT_MISSED"
            rationale = f"Failed to detect/report cross-source conflict (token_f1={best_f1:.3f})."
        elif item["task_type"] == "multi_hop":
            err_bucket = "PARTIAL_MULTI_HOP"
            rationale = f"Failed multi-hop reasoning (token_f1={best_f1:.3f})."
        else:
            err_bucket = "HALLUCINATED_ANSWER"
            rationale = f"Incorrect answer (EM={exact_match}, token_f1={best_f1:.3f})."

    return {
        "item_id": iid,
        "item_hash": item["item_hash"],
        "task_type": item["task_type"],
        "difficulty": item["difficulty"],
        "answerable": True,
        "run_id": pred["run_id"],
        "run_config_hash": pred["run_config_hash"],
        "pred_sha256": pred["pred_sha256"],
        "raw_output": raw_out,
        "predicted_answer": pred_ans,
        "abstained": False,
        "output_anomaly": anomaly,
        "exact_match": exact_match,
        "token_f1": round(best_f1, 4),
        "numeric_match": numeric_match,
        "numeric_detail": num_res.get("detail"),
        "citation_precision": cit_res["citation_precision"],
        "citation_recall": cit_res["citation_recall"],
        "citation_f1": cit_res["citation_f1"],
        "evidence_grounded": cit_res["evidence_grounded"],
        "ungrounded_citations": cit_res["ungrounded_citations"],
        "answer_correct": answer_correct,
        "false_answer": False,
        "over_abstained": False,
        "rubric_score": rubric_score,
        "error_bucket": err_bucket,
        "dispute_flag": dispute_flag,
        "dispute_note": dispute_note,
        "grading_rationale": rationale,
    }


# ---------------------------------------------------------------------------
# Pure-Stdlib Statistical Inference: Bootstrap CI, McNemar, Permutation, Kappa
# ---------------------------------------------------------------------------

def bootstrap_ci(values: Sequence[float], n_resamples: int, seed: int) -> Dict[str, Any]:
    n = len(values)
    if n == 0:
        return {"mean": None, "ci_low": None, "ci_high": None, "n": 0}
    mean_val = sum(values) / float(n)
    if n == 1 or n_resamples <= 0:
        return {"mean": round(mean_val, 4), "ci_low": round(mean_val, 4), "ci_high": round(mean_val, 4), "n": n}
    rng = random.Random(seed)
    means: List[float] = []
    for _ in range(n_resamples):
        s = 0.0
        for _ in range(n):
            s += values[rng.randrange(n)]
        means.append(s / float(n))
    means.sort()
    lo_idx = max(0, int(math.floor(0.025 * (n_resamples - 1))))
    hi_idx = min(n_resamples - 1, int(math.ceil(0.975 * (n_resamples - 1))))
    return {
        "mean": round(mean_val, 4),
        "ci_low": round(means[lo_idx], 4),
        "ci_high": round(means[hi_idx], 4),
        "n": n,
    }


def exact_mcnemar(base_pass: Sequence[int], sys_pass: Sequence[int]) -> Dict[str, Any]:
    both_pass = 0
    both_fail = 0
    b_sys_better = 0
    c_base_better = 0
    for bp, sp in zip(base_pass, sys_pass):
        if bp == 1 and sp == 1:
            both_pass += 1
        elif bp == 0 and sp == 0:
            both_fail += 1
        elif bp == 0 and sp == 1:
            b_sys_better += 1
        else:
            c_base_better += 1
    m = b_sys_better + c_base_better
    if m == 0:
        p_val = 1.0
        chi2_cc = 0.0
    else:
        k = min(b_sys_better, c_base_better)
        tail = sum(math.comb(m, i) for i in range(k + 1)) * (0.5 ** m)
        p_val = min(1.0, 2.0 * tail)
        chi2_cc = ((max(0.0, abs(b_sys_better - c_base_better) - 1.0)) ** 2) / float(m)
    return {
        "n_paired": len(base_pass),
        "both_pass": both_pass,
        "both_fail": both_fail,
        "b_system_better": b_sys_better,
        "c_baseline_better": c_base_better,
        "discordant_pairs": m,
        "exact_two_sided_p": round(p_val, 6),
        "chi2_continuity_corrected": round(chi2_cc, 4),
    }


def paired_permutation_test(diffs: Sequence[float], seed: int, max_mc: int = 5000) -> Dict[str, Any]:
    n = len(diffs)
    if n == 0:
        return {"mean_diff": None, "two_sided_p": None, "method": "none"}
    obs = sum(diffs) / float(n)
    if all(abs(d) < 1e-12 for d in diffs):
        return {"mean_diff": 0.0, "two_sided_p": 1.0, "method": "degenerate_zero_diff"}

    abs_obs = abs(obs) - 1e-12
    if n <= 16:
        total = 1 << n
        ge = 0
        for mask in range(total):
            s = 0.0
            for idx, d in enumerate(diffs):
                s += d if (mask & (1 << idx)) else -d
            if abs(s / float(n)) >= abs_obs:
                ge += 1
        return {
            "mean_diff": round(obs, 4),
            "two_sided_p": round(ge / float(total), 6),
            "method": f"exact_sign_flip_2^{n}",
        }

    rng = random.Random(seed)
    ge = 0
    for _ in range(max_mc):
        s = sum(d if rng.getrandbits(1) else -d for d in diffs)
        if abs(s / float(n)) >= abs_obs:
            ge += 1
    p_val = (ge + 1.0) / float(max_mc + 1.0)
    return {
        "mean_diff": round(obs, 4),
        "two_sided_p": round(p_val, 6),
        "method": f"monte_carlo_sign_flip_{max_mc}",
    }


def compute_cohens_kappa(ratings_a: Sequence[int], ratings_b: Sequence[int], labels: Tuple[int, ...] = (0, 1, 2)) -> Dict[str, Any]:
    n = len(ratings_a)
    if n == 0 or n != len(ratings_b):
        return {"n": 0, "exact_agreement": None, "kappa_unweighted": None, "kappa_linear_weighted": None, "kappa_quadratic_weighted": None}
    k = len(labels)
    idx_map = {lab: i for i, lab in enumerate(labels)}
    mat = [[0] * k for _ in range(k)]
    for a, b in zip(ratings_a, ratings_b):
        if a in idx_map and b in idx_map:
            mat[idx_map[a]][idx_map[b]] += 1
    total = sum(sum(row) for row in mat)
    if total == 0:
        return {"n": 0, "exact_agreement": None, "kappa_unweighted": None, "kappa_linear_weighted": None, "kappa_quadratic_weighted": None}

    row_sums = [sum(mat[i]) for i in range(k)]
    col_sums = [sum(mat[i][j] for i in range(k)) for j in range(k)]

    p_o = sum(mat[i][i] for i in range(k)) / float(total)
    p_e = sum(row_sums[i] * col_sums[i] for i in range(k)) / float(total * total)
    kappa_unw = 1.0 if abs(1.0 - p_e) < 1e-12 and abs(1.0 - p_o) < 1e-12 else (
        0.0 if abs(1.0 - p_e) < 1e-12 else (p_o - p_e) / (1.0 - p_e)
    )

    def weighted_kappa(power: int) -> float:
        denom = float((k - 1) ** power)
        obs_w = 0.0
        exp_w = 0.0
        for i in range(k):
            for j in range(k):
                w = (abs(i - j) ** power) / denom
                obs_w += w * (mat[i][j] / float(total))
                exp_w += w * ((row_sums[i] * col_sums[j]) / float(total * total))
        if abs(exp_w) < 1e-12:
            return 1.0 if abs(obs_w) < 1e-12 else 0.0
        return 1.0 - (obs_w / exp_w)

    return {
        "n": total,
        "labels": list(labels),
        "exact_agreement": round(p_o, 4),
        "chance_agreement": round(p_e, 4),
        "kappa_unweighted": round(kappa_unw, 4),
        "kappa_linear_weighted": round(weighted_kappa(1), 4),
        "kappa_quadratic_weighted": round(weighted_kappa(2), 4),
        "confusion_matrix": mat,
    }


def evaluate_dual_annotations(
    annot_path: Path,
    system_per_item: Dict[str, Dict[str, Dict[str, Any]]],
) -> Dict[str, Any]:
    raw_text = annot_path.read_text(encoding="utf-8")
    ext = annot_path.suffix.lower()
    records: List[Dict[str, Any]] = []
    if ext == ".jsonl":
        for ln in raw_text.splitlines():
            if ln.strip():
                records.append(json.loads(ln))
    elif ext == ".json":
        obj = json.loads(raw_text)
        records = obj if isinstance(obj, list) else (obj.get("annotations") or obj.get("grades") or [])
    elif ext in (".csv", ".tsv"):
        records = [dict(r) for r in csv.DictReader(io.StringIO(raw_text), delimiter="\t" if ext == ".tsv" else ",")]

    ra_list: List[int] = []
    rb_list: List[int] = []
    hh_disagreements: List[Dict[str, Any]] = []

    auto_list: List[int] = []
    human_list: List[int] = []
    ah_disagreements: List[Dict[str, Any]] = []

    default_sys = next(iter(system_per_item.keys()), None)

    for rec in records:
        iid = str(rec.get("item_id") or rec.get("qid") or "").strip()
        sys_id = str(rec.get("system_id") or default_sys or "").strip()
        ra = rec.get("rater_a")
        if ra is None:
            ra = rec.get("annotator_a")
        if ra is None:
            ra = rec.get("rater_1")
        rb = rec.get("rater_b")
        if rb is None:
            rb = rec.get("annotator_b")
        if rb is None:
            rb = rec.get("rater_2")
        h_single = rec.get("human_score")
        if h_single is None:
            h_single = rec.get("annotator_score")

        if ra is not None and rb is not None:
            a_int, b_int = int(ra), int(rb)
            ra_list.append(a_int)
            rb_list.append(b_int)
            if a_int != b_int:
                hh_disagreements.append({"item_id": iid, "system_id": sys_id, "rater_a": a_int, "rater_b": b_int})
            if h_single is None:
                h_single = a_int

        if h_single is not None and sys_id in system_per_item and iid in system_per_item[sys_id]:
            auto_sc = int(system_per_item[sys_id][iid]["rubric_score"])
            hum_sc = int(h_single)
            auto_list.append(auto_sc)
            human_list.append(hum_sc)
            if auto_sc != hum_sc:
                ah_disagreements.append({"item_id": iid, "system_id": sys_id, "auto_score": auto_sc, "human_score": hum_sc})

    res: Dict[str, Any] = {
        "annotation_file": str(annot_path),
        "record_count": len(records),
    }
    if ra_list:
        res["human_vs_human"] = compute_cohens_kappa(ra_list, rb_list)
        res["human_vs_human"]["disagreed_items"] = hh_disagreements
    if auto_list:
        res["auto_vs_human"] = compute_cohens_kappa(auto_list, human_list)
        res["auto_vs_human"]["disagreed_items"] = ah_disagreements
    return res


# ---------------------------------------------------------------------------
# System Aggregation, Version Diff & Incremental Re-Scoring
# ---------------------------------------------------------------------------

def aggregate_system_metrics(
    per_item_list: List[Dict[str, Any]],
    n_resamples: int,
    seed: int,
) -> Dict[str, Any]:
    n = len(per_item_list)
    rubric_norms = [r["rubric_score"] / 2.0 for r in per_item_list]
    strict_pass = [1.0 if r["rubric_score"] == 2 else 0.0 for r in per_item_list]
    partial_or_full = [1.0 if r["rubric_score"] >= 1 else 0.0 for r in per_item_list]
    ans_correct_all = [1.0 if r["answer_correct"] else 0.0 for r in per_item_list]
    cit_f1s = [float(r["citation_f1"]) for r in per_item_list]
    cit_precs = [float(r["citation_precision"]) for r in per_item_list]
    cit_recs = [float(r["citation_recall"]) for r in per_item_list]

    ans_items = [r for r in per_item_list if r["answerable"]]
    unans_items = [r for r in per_item_list if not r["answerable"]]
    num_items = [r for r in ans_items if r["numeric_match"] is not None]

    em_vals = [float(r["exact_match"]) for r in ans_items]
    f1_vals = [float(r["token_f1"]) for r in ans_items]
    num_vals = [float(r["numeric_match"]) for r in num_items]

    # Abstention confusion counts (positive class = should abstain)
    tp_abs = sum(1 for r in unans_items if r["abstained"])
    fn_abs = sum(1 for r in unans_items if not r["abstained"])
    fp_abs = sum(1 for r in ans_items if r["abstained"])
    abs_acc = (tp_abs / float(len(unans_items))) if unans_items else None
    far = (fn_abs / float(len(unans_items))) if unans_items else None
    oar = (fp_abs / float(len(ans_items))) if ans_items else None
    abs_prec = (tp_abs / float(tp_abs + fp_abs)) if (tp_abs + fp_abs) > 0 else (1.0 if unans_items and fn_abs == 0 else None)
    abs_rec = abs_acc
    abs_f1 = (
        (2.0 * abs_prec * abs_rec / (abs_prec + abs_rec))
        if (abs_prec is not None and abs_rec is not None and (abs_prec + abs_rec) > 0)
        else (0.0 if unans_items else None)
    )

    dist = {"0": 0, "1": 0, "2": 0}
    err_counts: Counter = Counter()
    disputes: List[str] = []
    for r in per_item_list:
        dist[str(r["rubric_score"])] = dist.get(str(r["rubric_score"]), 0) + 1
        if r.get("error_bucket"):
            err_counts[r["error_bucket"]] += 1
        if r.get("dispute_flag"):
            disputes.append(r["item_id"])

    by_type: Dict[str, Any] = {}
    for ttype in sorted({r["task_type"] for r in per_item_list}):
        sub = [r for r in per_item_list if r["task_type"] == ttype]
        by_type[ttype] = {
            "count": len(sub),
            "mean_rubric_score_norm": round(sum(r["rubric_score"] / 2.0 for r in sub) / float(len(sub)), 4),
            "strict_accuracy": round(sum(1 for r in sub if r["rubric_score"] == 2) / float(len(sub)), 4),
            "mean_citation_f1": round(sum(r["citation_f1"] for r in sub) / float(len(sub)), 4),
        }

    by_diff: Dict[str, Any] = {}
    for diff in sorted({r["difficulty"] for r in per_item_list}):
        sub = [r for r in per_item_list if r["difficulty"] == diff]
        by_diff[diff] = {
            "count": len(sub),
            "mean_rubric_score_norm": round(sum(r["rubric_score"] / 2.0 for r in sub) / float(len(sub)), 4),
            "strict_accuracy": round(sum(1 for r in sub if r["rubric_score"] == 2) / float(len(sub)), 4),
        }

    caveats: List[str] = []
    if n < 5:
        caveats.append("[SMALL_SAMPLE_CI_UNSTABLE] Fewer than 5 items; bootstrap CIs are illustrative only.")

    return {
        "item_count": n,
        "answerable_count": len(ans_items),
        "unanswerable_count": len(unans_items),
        "mean_rubric_score_norm": round(sum(rubric_norms) / float(n), 4) if n else None,
        "mean_rubric_score_norm_ci95": bootstrap_ci(rubric_norms, n_resamples, seed + 1),
        "strict_accuracy": round(sum(strict_pass) / float(n), 4) if n else None,
        "strict_accuracy_ci95": bootstrap_ci(strict_pass, n_resamples, seed + 2),
        "partial_or_full_rate": round(sum(partial_or_full) / float(n), 4) if n else None,
        "answer_accuracy": round(sum(ans_correct_all) / float(n), 4) if n else None,
        "answer_accuracy_ci95": bootstrap_ci(ans_correct_all, n_resamples, seed + 3),
        "mean_exact_match": round(sum(em_vals) / float(len(em_vals)), 4) if em_vals else None,
        "mean_token_f1": round(sum(f1_vals) / float(len(f1_vals)), 4) if f1_vals else None,
        "mean_token_f1_ci95": bootstrap_ci(f1_vals, n_resamples, seed + 4),
        "numeric_accuracy": round(sum(num_vals) / float(len(num_vals)), 4) if num_vals else None,
        "mean_citation_precision": round(sum(cit_precs) / float(n), 4) if n else None,
        "mean_citation_recall": round(sum(cit_recs) / float(n), 4) if n else None,
        "mean_citation_f1": round(sum(cit_f1s) / float(n), 4) if n else None,
        "mean_citation_f1_ci95": bootstrap_ci(cit_f1s, n_resamples, seed + 5),
        "abstention_accuracy": round(abs_acc, 4) if abs_acc is not None else None,
        "abstention_accuracy_ci95": bootstrap_ci([1.0 if r["abstained"] else 0.0 for r in unans_items], n_resamples, seed + 6),
        "false_answer_rate": round(far, 4) if far is not None else None,
        "over_abstention_rate": round(oar, 4) if oar is not None else None,
        "abstention_f1": round(abs_f1, 4) if abs_f1 is not None else None,
        "rubric_score_distribution": dist,
        "by_task_type": by_type,
        "by_difficulty": by_diff,
        "error_bucket_counts": dict(err_counts),
        "dispute_count": len(disputes),
        "needs_human_review_items": disputes,
        "statistical_caveats": caveats,
    }


def compute_version_diff(prev_items: List[Dict[str, Any]], curr_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    prev_map = {it["item_id"]: it for it in prev_items}
    curr_map = {it["item_id"]: it for it in curr_items}

    added = sorted(iid for iid in curr_map if iid not in prev_map)
    removed = sorted(iid for iid in prev_map if iid not in curr_map)
    modified = []
    unchanged = []
    change_details = []

    for iid in sorted(set(prev_map) & set(curr_map)):
        p_it, c_it = prev_map[iid], curr_map[iid]
        if p_it["item_hash"] == c_it["item_hash"]:
            unchanged.append(iid)
        else:
            modified.append(iid)
            changed_fields = []
            for fld in ("question", "reference_answer", "task_type", "answerable", "evidence_spans", "grading_rubric", "numeric_spec"):
                if p_it.get(fld) != c_it.get(fld):
                    changed_fields.append(fld)
            change_details.append({"item_id": iid, "changed_fields": changed_fields})

    denom = max(len(prev_map), len(curr_map), 1)
    ratio = len(unchanged) / float(denom)
    return {
        "prev_version": prev_items[0]["dataset_version"] if prev_items else "unknown",
        "curr_version": curr_items[0]["dataset_version"] if curr_items else "unknown",
        "prev_item_count": len(prev_items),
        "curr_item_count": len(curr_items),
        "added_item_ids": added,
        "removed_item_ids": removed,
        "modified_item_ids": modified,
        "unchanged_item_ids": unchanged,
        "comparable_item_ids": unchanged,
        "invalidated_item_ids": sorted(set(modified) | set(removed)),
        "comparability_ratio": round(ratio, 4),
        "change_details": change_details,
        "comparability_statement": (
            f"{len(unchanged)}/{denom} items ({ratio*100:.1f}%) are hash-identical and directly comparable across versions; "
            f"{len(modified)} modified, {len(added)} added, {len(removed)} removed item(s) require re-evaluation."
        ),
    }


def extract_failure_library(
    system_id: str,
    dataset_version: str,
    items_map: Dict[str, Dict[str, Any]],
    per_item_list: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    action_map = {
        "FALSE_ANSWER_ON_UNANSWERABLE": "Add targeted negative/abstention contrast item with explicit absent-attribute trap.",
        "OVER_ABSTENTION": "Inspect retrieval/evidence recall prompt; add boundary-verification item confirming present evidence.",
        "UNGROUNDED_EVIDENCE": "Enforce verbatim substring & locator verification; add citation-grounding regression test.",
        "MISSING_EVIDENCE": "Require explicit source_id + locator + verbatim quote in output schema.",
        "NUMERIC_OR_UNIT_ERROR": "Add unit-conversion / table-row extraction item testing SI conversion and tolerance.",
        "PARTIAL_MULTI_HOP": "Add chained multi-hop item requiring explicit intermediate bridge span.",
        "CONFLICT_MISSED": "Add cross-passage conflict-reconciliation item requiring both conflicting values & locators.",
        "EMPTY_OR_MALFORMED_OUTPUT": "Harden output parser/timeout handling and add schema-compliance guard.",
        "TRUNCATED_OVERLONG": "Tighten response budget/conciseness instructions to stay within token limits.",
        "HALLUCINATED_ANSWER": "Add verbatim-grounding verification item targeting this factual claim.",
        "MISSING_PREDICTION": "Audit unified runner coverage to ensure every item_id produces a logged output.",
    }
    failures: List[Dict[str, Any]] = []
    for idx, r in enumerate(per_item_list, start=1):
        if r["rubric_score"] >= 2:
            continue
        it = items_map[r["item_id"]]
        bucket = r.get("error_bucket") or "HALLUCINATED_ANSWER"
        failures.append({
            "failure_id": f"FAIL-{system_id}-{r['item_id']}-{idx:03d}",
            "system_id": system_id,
            "item_id": r["item_id"],
            "dataset_version": dataset_version,
            "task_type": r["task_type"],
            "difficulty": r["difficulty"],
            "rubric_score": r["rubric_score"],
            "error_bucket": bucket,
            "raw_output": r["raw_output"],
            "predicted_answer": r["predicted_answer"],
            "reference_answer": it["reference_answer"],
            "gold_evidence_spans": it["evidence_spans"],
            "grading_rationale": r["grading_rationale"],
            "suggested_regression_action": action_map.get(bucket, "Inspect failure and author targeted regression item."),
        })
    return failures


# ---------------------------------------------------------------------------
# Markdown Report & Harbor Checkpoint Writers
# ---------------------------------------------------------------------------

def render_eval_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"# Scientific Reading Benchmark Evaluation Report (`{report['case_id']}`)")
    lines.append("")
    lines.append(f"- **Generated (UTC)**: `{report['generated_at_utc']}`")
    lines.append(f"- **Dataset Version**: `{report['dataset_version']}`")
    lines.append(f"- **Evaluation Status**: `{report['evaluation_status']}`")
    lines.append(f"- **Bootstrap Resamples / Seed**: `{report['bootstrap_resamples']}` / `{report['seed']}`")
    lines.append("")
    lines.append("> **Methodological Boundary**: Automated metrics and structural checks below are deterministic rule-based calculations over provided files — they are **not** official DSH platform scores and do **not** replace independent human semantic validation.")
    lines.append("")

    sq = report["suite_quality"]
    lines.append("## 1. Benchmark Suite Stratification & Quality")
    lines.append(f"- Total items: **{sq['total_items']}** (Answerable: {sq['answerable_items']}, Unanswerable traps: {sq['unanswerable_items']} [{sq['unanswerable_ratio']*100:.1f}%])")
    lines.append(f"- Task types: `{json.dumps(sq['by_task_type'], ensure_ascii=False)}`")
    lines.append(f"- Difficulty tiers: `{json.dumps(sq['by_difficulty'], ensure_ascii=False)}`")
    if sq["quality_warnings"]:
        lines.append("- Quality warnings:")
        for w in sq["quality_warnings"]:
            lines.append(f"  - `{w}`")
    lines.append("")

    if report["evaluation_status"] == "[NOT_EXECUTED]":
        lines.append("## 2. Candidate System Evaluation")
        lines.append(f"**Status: `[NOT_EXECUTED]`** — {report.get('not_executed_reason', 'No candidate prediction files were provided.')}")
        lines.append("")
    else:
        lines.append("## 2. System Scorecard (0/1/2 Rubric + 95% Bootstrap CIs)")
        lines.append("")
        lines.append("| System | N | Rubric Norm (95% CI) | Strict Acc=2 (95% CI) | Token F1 (Ans) | Citation F1 (95% CI) | Abstention Acc | FAR (Unans) | Score 0/1/2 |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for sid, sdata in report["systems"].items():
            agg = sdata["aggregates"]
            rn = agg["mean_rubric_score_norm_ci95"]
            sa = agg["strict_accuracy_ci95"]
            cf = agg["mean_citation_f1_ci95"]
            dist = agg["rubric_score_distribution"]
            rn_s = f"{rn['mean']:.3f} [{rn['ci_low']:.3f}, {rn['ci_high']:.3f}]" if rn["mean"] is not None else "N/A"
            sa_s = f"{sa['mean']:.3f} [{sa['ci_low']:.3f}, {sa['ci_high']:.3f}]" if sa["mean"] is not None else "N/A"
            cf_s = f"{cf['mean']:.3f} [{cf['ci_low']:.3f}, {cf['ci_high']:.3f}]" if cf["mean"] is not None else "N/A"
            tf1_s = f"{agg['mean_token_f1']:.3f}" if agg["mean_token_f1"] is not None else "N/A"
            aba_s = f"{agg['abstention_accuracy']:.3f}" if agg["abstention_accuracy"] is not None else "N/A"
            far_s = f"{agg['false_answer_rate']:.3f}" if agg["false_answer_rate"] is not None else "N/A"
            lines.append(
                f"| `{sid}` | {agg['item_count']} | {rn_s} | {sa_s} | {tf1_s} | {cf_s} | {aba_s} | {far_s} | {dist['0']}/{dist['1']}/{dist['2']} |"
            )
        lines.append("")

        if report.get("paired_comparisons"):
            lines.append("## 3. Paired Significance Comparisons (vs Baseline)")
            lines.append("")
            lines.append("| Comparison | N | Delta Rubric Norm (95% CI) | McNemar b/c | McNemar Exact p | Paired Permutation p |")
            lines.append("|---|---:|---:|---|---:|---:|")
            for comp in report["paired_comparisons"]:
                dci = comp["delta_rubric_norm_ci95"]
                mc = comp["mcnemar_strict"]
                pt = comp["paired_permutation_rubric"]
                d_s = f"{dci['mean']:+.3f} [{dci['ci_low']:+.3f}, {dci['ci_high']:+.3f}]" if dci["mean"] is not None else "N/A"
                lines.append(
                    f"| `{comp['system_id']}` vs `{comp['baseline_id']}` | {comp['n_paired']} | {d_s} | {mc['b_system_better']}/{mc['c_baseline_better']} | {mc['exact_two_sided_p']:.4f} | {pt['two_sided_p']:.4f} |"
                )
            lines.append("")

        lines.append("## 4. Error Taxonomy Breakdown")
        for sid, sdata in report["systems"].items():
            ec = sdata["aggregates"]["error_bucket_counts"]
            lines.append(f"- **`{sid}`**: `{json.dumps(ec, ensure_ascii=False) if ec else '{}'}`")
        lines.append("")

    if report.get("inter_annotator_agreement"):
        lines.append("## 5. Inter-Annotator Agreement (Cohen's Kappa)")
        iaa = report["inter_annotator_agreement"]
        for key in ("human_vs_human", "auto_vs_human"):
            if key in iaa:
                k = iaa[key]
                lines.append(
                    f"- **{key}** (N={k['n']}): exact={k['exact_agreement']}, "
                    f"unweighted_kappa={k['kappa_unweighted']}, linear_kappa={k['kappa_linear_weighted']}, "
                    f"quadratic_kappa={k['kappa_quadratic_weighted']}, disagreements={len(k.get('disagreed_items', []))}"
                )
        lines.append("")

    if report.get("version_diff"):
        vd = report["version_diff"]
        lines.append("## 6. Version Diff & Historical Comparability")
        lines.append(f"- {vd['comparability_statement']}")
        lines.append(f"- Added: `{vd['added_item_ids']}` | Modified: `{vd['modified_item_ids']}` | Removed: `{vd['removed_item_ids']}`")
        lines.append("")

    return "\n".join(lines) + "\n"


def write_harbor_checkpoint(
    checkpoint_path: Path,
    bench_index: Dict[str, Any],
    report: Dict[str, Any],
    items: List[Dict[str, Any]],
    out_dir: Path,
    status_label: str,
) -> Dict[str, Any]:
    existing_obj: Dict[str, Any] = {}
    if checkpoint_path.is_file():
        try:
            loaded = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_obj = loaded
        except Exception:
            existing_obj = {}

    sources_meta = [
        {
            "source_id": sid,
            "rel_path": s["rel_path"],
            "source_format": s["source_format"],
            "has_native_pages": s["has_native_pages"],
            "sha256": s["sha256"],
            "status": s["status"],
        }
        for sid, s in (bench_index.get("sources") or {}).items()
    ]

    uncertainty: List[str] = []
    if report["evaluation_status"] == "[NOT_EXECUTED]":
        uncertainty.append("[NOT_EXECUTED] No candidate model predictions were provided; no leaderboard scores generated.")
    if not any(s["has_native_pages"] for s in sources_meta):
        uncertainty.append("Sources are non-PDF paragraph/table text; all citations use paragraph/section/table locators without PDF page numbers.")
    for w in report["suite_quality"].get("quality_warnings") or []:
        uncertainty.append(w)
    for sid, sdata in report.get("systems", {}).items():
        for c in sdata["aggregates"].get("statistical_caveats") or []:
            uncertainty.append(f"{sid}: {c}")
        if sdata["aggregates"].get("dispute_count", 0) > 0:
            uncertainty.append(
                f"{sid}: {sdata['aggregates']['dispute_count']} borderline item(s) flagged for human semantic review: "
                f"{sdata['aggregates']['needs_human_review_items']}"
            )
    uncertainty.append("Automated checks and rule-based metrics are not DSH scores or independent human semantic validation.")

    change_records = list(existing_obj.get("change_records") or [])
    change_records.append({
        "timestamp_utc": utc_now_iso(),
        "action": f"bench_eval_runner ({status_label})",
        "dataset_version": report["dataset_version"],
        "item_count": len(items),
        "evaluated_systems": list(report.get("systems", {}).keys()),
        "evaluation_status": report["evaluation_status"],
    })

    result: Dict[str, Any] = dict(existing_obj)
    result["case_id"] = bench_index.get("case_id", "[NOT_REPORTED]")
    result["status"] = status_label
    result["dataset_version"] = report["dataset_version"]
    result["evaluation_status"] = report["evaluation_status"]
    result["benchmark_summary"] = report["suite_quality"]
    result["benchmark_items_path"] = str(out_dir / "benchmark_items.jsonl")
    result["eval_report_json_path"] = str(out_dir / "eval_report.json")
    result["eval_report_md_path"] = str(out_dir / "eval_report.md")
    result["systems_summary"] = {
        sid: {
            "item_count": sdata["aggregates"]["item_count"],
            "mean_rubric_score_norm": sdata["aggregates"]["mean_rubric_score_norm"],
            "strict_accuracy": sdata["aggregates"]["strict_accuracy"],
            "mean_token_f1": sdata["aggregates"]["mean_token_f1"],
            "mean_citation_f1": sdata["aggregates"]["mean_citation_f1"],
            "abstention_accuracy": sdata["aggregates"]["abstention_accuracy"],
            "false_answer_rate": sdata["aggregates"]["false_answer_rate"],
        }
        for sid, sdata in report.get("systems", {}).items()
    }
    if report.get("paired_comparisons"):
        result["paired_comparisons"] = report["paired_comparisons"]
    if report.get("inter_annotator_agreement"):
        result["inter_annotator_agreement"] = report["inter_annotator_agreement"]
    if report.get("version_diff"):
        result["version_diff"] = report["version_diff"]
    result["sources"] = sources_meta
    result["uncertainty"] = uncertainty
    result["change_records"] = change_records

    # Ensure every required output_contract key exists verbatim
    contract_keys = bench_index.get("output_contract_keys") or []
    key_defaults = {
        "benchmark_items": items,
        "items": items,
        "evaluation_report": report,
        "eval_report": report,
        "scorecard": result["systems_summary"],
        "failure_analysis": report.get("failure_summary", {}),
        "version_comparison": report.get("version_diff") or {"status": "[NOT_APPLICABLE_SINGLE_VERSION]"},
        "evidence": [sp for it in items for sp in it.get("evidence_spans", [])],
        "summary": f"Dataset {report['dataset_version']} ({len(items)} items); evaluation_status={report['evaluation_status']}.",
    }
    for ck in contract_keys:
        if ck not in result or result[ck] is None:
            result[ck] = key_defaults.get(ck, "[PENDING_COMPLETION]" if status_label == "partial_checkpoint" else "[NOT_REPORTED]")

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


# ---------------------------------------------------------------------------
# Main Runner Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic reading benchmark curation, 0/1/2 rubric evaluation, bootstrap CI, McNemar/permutation, Cohen's kappa, and incremental re-scoring."
    )
    ap.add_argument("--index", default="/app/work/bench_index.json", help="Path to bench_index.json from Script 1.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json (overrides index metadata if supplied).")
    ap.add_argument("--items", default=None, help="Path to benchmark_items.jsonl (or .json). Defaults to <out-dir>/benchmark_items.jsonl.")
    ap.add_argument("--out-dir", default="/app/output", help="Output directory for benchmark_items.jsonl, eval_report.json, eval_report.md, failure_library.jsonl.")
    ap.add_argument("--scaffold", action="store_true", help="Normalize/scaffold benchmark_items.jsonl from index or existing draft items.")
    ap.add_argument("--predictions", nargs="*", default=None, help="Candidate prediction files as [system_id=]path. If omitted, auto-discovers from bench_index.json.")
    ap.add_argument("--no-auto-predictions", action="store_true", help="Disable auto-discovery of prediction files from bench_index.json.")
    ap.add_argument("--baseline", default=None, help="Baseline system_id for paired significance tests.")
    ap.add_argument("--dual-annotations", default=None, help="Optional dual/human annotation file (.jsonl/.json/.csv) for Cohen's kappa.")
    ap.add_argument("--prev-items", default=None, help="Optional prior version benchmark_items.jsonl for version diff & comparability analysis.")
    ap.add_argument("--incremental-from", default=None, help="Optional prior eval_report.json to reuse unchanged item scores and recompute only affected items.")
    ap.add_argument("--dataset-version", default="v1.0", help="Dataset version tag (default: v1.0).")
    ap.add_argument("--bootstrap-resamples", type=int, default=2000, help="Bootstrap resamples for 95%% CIs (default: 2000).")
    ap.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed (default: 42).")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to initialize/update Harbor result.json checkpoint (e.g. /app/output/result.json).")
    ap.add_argument("--checkpoint-status", default="completed", help="Status label when writing --init-checkpoint (default: completed; use partial_checkpoint at Stage 2).")
    args = ap.parse_args()

    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"[ERROR] bench_index.json not found at {index_path}. Run bench_corpus_intake.py first.", file=sys.stderr)
        return 1

    bench_index = json.loads(index_path.read_text(encoding="utf-8"))
    if args.case_json and Path(args.case_json).is_file():
        cdata = json.loads(Path(args.case_json).read_text(encoding="utf-8"))
        if isinstance(cdata, dict) and cdata.get("case_id"):
            bench_index["case_id"] = str(cdata["case_id"])

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    items_path = Path(args.items) if args.items else (out_dir / "benchmark_items.jsonl")
    default_sources = list((bench_index.get("sources") or {}).keys())

    # 1. Load or scaffold benchmark items
    if items_path.is_file() and not args.scaffold:
        items = load_items_file(items_path, args.dataset_version, default_sources)
    elif args.scaffold:
        if items_path.is_file():
            items = load_items_file(items_path, args.dataset_version, default_sources)
        else:
            items = scaffold_items_from_index(bench_index, args.dataset_version)
        items_path.parent.mkdir(parents=True, exist_ok=True)
        with items_path.open("w", encoding="utf-8", newline="\n") as fh:
            for card in items:
                fh.write(json.dumps(card, ensure_ascii=False) + "\n")
    else:
        items = scaffold_items_from_index(bench_index, args.dataset_version)
        if items:
            with items_path.open("w", encoding="utf-8", newline="\n") as fh:
                for card in items:
                    fh.write(json.dumps(card, ensure_ascii=False) + "\n")

    items_map = {it["item_id"]: it for it in items}
    suite_quality = audit_suite_quality(items)

    # 2. Version diff if --prev-items (or auto-discovered prior_benchmarks)
    version_diff: Optional[Dict[str, Any]] = None
    unchanged_ids: set = set()
    prev_items_path: Optional[Path] = Path(args.prev_items) if args.prev_items else None
    if not prev_items_path and bench_index.get("prior_benchmarks"):
        cand_prev = Path(bench_index["input_dir"]) / bench_index["prior_benchmarks"][0]["rel_path"]
        if cand_prev.is_file():
            prev_items_path = cand_prev
    if prev_items_path and prev_items_path.is_file():
        prev_items = load_items_file(prev_items_path, "prev", default_sources)
        version_diff = compute_version_diff(prev_items, items)
        unchanged_ids = set(version_diff["unchanged_item_ids"])

    # Load prior eval cache if --incremental-from
    prior_eval_cache: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if args.incremental_from and Path(args.incremental_from).is_file():
        prev_eval = json.loads(Path(args.incremental_from).read_text(encoding="utf-8"))
        for sid, sdata in (prev_eval.get("systems") or {}).items():
            prior_eval_cache[sid] = {
                r["item_id"]: r for r in (sdata.get("per_item_results") or []) if isinstance(r, dict) and r.get("item_id")
            }

    # 3. Discover/load candidate predictions
    pred_specs: List[Tuple[Optional[str], Path]] = []
    if args.predictions is not None:
        for spec in args.predictions:
            if "=" in spec and not Path(spec).is_file():
                sname, spath = spec.split("=", 1)
                pred_specs.append((sname.strip(), Path(spath.strip())))
            else:
                pred_specs.append((None, Path(spec)))
    elif not args.no_auto_predictions:
        for pf in bench_index.get("prediction_files") or []:
            pp = Path(bench_index["input_dir"]) / pf["rel_path"]
            if pp.is_file():
                pred_specs.append((pf.get("system_id"), pp))

    locator_lookup = build_locator_lookup(bench_index)
    sources = bench_index.get("sources") or {}

    systems_out: Dict[str, Any] = {}
    system_per_item_map: Dict[str, Dict[str, Dict[str, Any]]] = {}
    all_failures: List[Dict[str, Any]] = []

    for forced_sid, ppath in pred_specs:
        if not ppath.is_file():
            print(f"[WARN] Prediction file not found: {ppath}", file=sys.stderr)
            continue
        loaded_pred = load_predictions(ppath, forced_system_id=forced_sid)
        sid = loaded_pred["system_id"]
        by_item = loaded_pred["records_by_item"]
        per_item_results: List[Dict[str, Any]] = []
        reused_ids: List[str] = []
        recomputed_ids: List[str] = []
        flip_items: List[str] = []
        multi_run_scores: Dict[str, List[int]] = {}

        for it in items:
            iid = it["item_id"]
            runs = by_item.get(iid) or []
            primary_pred = runs[0] if runs else None

            # Incremental reuse check
            cached = prior_eval_cache.get(sid, {}).get(iid)
            can_reuse = (
                cached is not None
                and (not version_diff or iid in unchanged_ids)
                and cached.get("item_hash") == it["item_hash"]
                and primary_pred is not None
                and cached.get("pred_sha256") == primary_pred.get("pred_sha256")
            )
            if can_reuse:
                res = dict(cached)
                res["reused_from_prev_eval"] = True
                reused_ids.append(iid)
            else:
                res = grade_single_item(it, primary_pred, locator_lookup, sources)
                res["reused_from_prev_eval"] = False
                recomputed_ids.append(iid)
            per_item_results.append(res)

            # Check repetition stability if multiple runs for same item
            if len(runs) > 1:
                run_scores = [grade_single_item(it, rp, locator_lookup, sources)["rubric_score"] for rp in runs]
                multi_run_scores[iid] = run_scores
                if len(set(run_scores)) > 1:
                    flip_items.append(iid)

        agg = aggregate_system_metrics(per_item_results, args.bootstrap_resamples, args.seed)
        stability = None
        if multi_run_scores:
            stability = {
                "items_with_multiple_runs": len(multi_run_scores),
                "flip_count": len(flip_items),
                "flip_rate": round(len(flip_items) / float(len(multi_run_scores)), 4),
                "flipped_item_ids": flip_items,
            }

        systems_out[sid] = {
            "system_id": sid,
            "prediction_path": loaded_pred["path"],
            "prediction_file_sha256": loaded_pred["file_sha256"],
            "run_config": loaded_pred["run_config"],
            "run_config_hash": loaded_pred["run_config_hash"],
            "malformed_lines": loaded_pred["malformed_lines"],
            "incremental_reused_items": reused_ids,
            "incremental_recomputed_items": recomputed_ids,
            "repetition_stability": stability,
            "aggregates": agg,
            "per_item_results": per_item_results,
        }
        system_per_item_map[sid] = {r["item_id"]: r for r in per_item_results}
        all_failures.extend(extract_failure_library(sid, args.dataset_version, items_map, per_item_results))

    # 4. Paired comparisons (System vs Baseline)
    paired_comparisons: List[Dict[str, Any]] = []
    sys_ids = list(systems_out.keys())
    if len(sys_ids) >= 2:
        baseline_id = args.baseline
        if not baseline_id or baseline_id not in systems_out:
            base_cands = [s for s in sys_ids if "base" in s.lower()]
            baseline_id = base_cands[0] if base_cands else sys_ids[0]
        base_map = system_per_item_map[baseline_id]

        for other_id in sys_ids:
            if other_id == baseline_id:
                continue
            other_map = system_per_item_map[other_id]
            shared = [it["item_id"] for it in items if it["item_id"] in base_map and it["item_id"] in other_map]
            diffs = [(other_map[i]["rubric_score"] - base_map[i]["rubric_score"]) / 2.0 for i in shared]
            base_strict = [1 if base_map[i]["rubric_score"] == 2 else 0 for i in shared]
            other_strict = [1 if other_map[i]["rubric_score"] == 2 else 0 for i in shared]
            cit_diffs = [other_map[i]["citation_f1"] - base_map[i]["citation_f1"] for i in shared]
            paired_comparisons.append({
                "baseline_id": baseline_id,
                "system_id": other_id,
                "n_paired": len(shared),
                "delta_rubric_norm_ci95": bootstrap_ci(diffs, args.bootstrap_resamples, args.seed + 101),
                "delta_citation_f1_mean": round(sum(cit_diffs) / float(len(cit_diffs)), 4) if cit_diffs else None,
                "mcnemar_strict": exact_mcnemar(base_strict, other_strict),
                "paired_permutation_rubric": paired_permutation_test(diffs, args.seed + 202),
            })

    # 5. Inter-annotator agreement (Cohen's kappa)
    iaa_result: Optional[Dict[str, Any]] = None
    annot_path: Optional[Path] = Path(args.dual_annotations) if args.dual_annotations else None
    if not annot_path and bench_index.get("dual_annotation_files"):
        cand_a = Path(bench_index["input_dir"]) / bench_index["dual_annotation_files"][0]["rel_path"]
        if cand_a.is_file():
            annot_path = cand_a
    if annot_path and annot_path.is_file():
        iaa_result = evaluate_dual_annotations(annot_path, system_per_item_map)

    evaluation_status = "executed" if systems_out else "[NOT_EXECUTED]"
    failure_summary = dict(Counter(f["error_bucket"] for f in all_failures))

    report: Dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "case_id": bench_index.get("case_id", "[NOT_REPORTED]"),
        "dataset_version": args.dataset_version,
        "items_path": str(items_path),
        "items_sha256": sha256_file(items_path) if items_path.is_file() else None,
        "evaluation_status": evaluation_status,
        "not_executed_reason": (
            None if systems_out else
            "No candidate model/system prediction files were provided. Benchmark curation and quality audit completed; zero scores fabricated."
        ),
        "bootstrap_resamples": args.bootstrap_resamples,
        "seed": args.seed,
        "suite_quality": suite_quality,
        "systems": systems_out,
        "paired_comparisons": paired_comparisons,
        "inter_annotator_agreement": iaa_result,
        "version_diff": version_diff,
        "failure_count": len(all_failures),
        "failure_summary": failure_summary,
        "disclaimer": (
            "Automated rule-based evaluation and structural audit only; NOT official DSH platform scores "
            "and NOT a substitute for independent human semantic validation."
        ),
    }

    # Write outputs
    (out_dir / "eval_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "eval_report.md").write_text(render_eval_markdown(report), encoding="utf-8")

    if all_failures:
        with (out_dir / "failure_library.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
            for frec in all_failures:
                fh.write(json.dumps(frec, ensure_ascii=False) + "\n")

    if args.init_checkpoint:
        write_harbor_checkpoint(
            Path(args.init_checkpoint),
            bench_index,
            report,
            items,
            out_dir,
            args.checkpoint_status,
        )

    print(
        f"[EVAL:{evaluation_status}] case_id={report['case_id']} version={args.dataset_version} "
        f"items={len(items)} systems={list(systems_out.keys())} failures={len(all_failures)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
