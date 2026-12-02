#!/usr/bin/env python3
"""Deterministic holistic manuscript quality and cross-section consistency auditor.

Consumes paper_index.json and case_brief.json (plus optional peer_review_rubric.json)
and evaluates all six review facets:
  1. factual_verification (Abstract/Body/Table/Conclusion numeric consistency & bounds)
  2. citation_support (dangling refs, uncited entries, external citation boundaries)
  3. methodology_design (baselines/controls, sample size, split protocol; flaw vs reporting)
  4. statistical_reporting (significance claim backing, uncertainty bars, replication/seeds)
  5. argumentation_logic (causal/superlative overclaims, limitations, claim-evidence alignment)
  6. academic_norms (structure, placeholders, Fig/Table/Eq cross-refs, ethics/data/code)

Calibration rule: NO forced or planted defects. Clean manuscripts yield rich
verified_strengths, zero fabricated defects, and honest verification_gaps.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


AUDIT_VERSION = "1.0.0"

CANONICAL_FACETS = [
    "factual_verification",
    "citation_support",
    "methodology_design",
    "statistical_reporting",
    "argumentation_logic",
    "academic_norms",
]

METRIC_HEADER_MAP: List[Tuple[str, re.Pattern]] = [
    ("accuracy", re.compile(r"\b(?:top-[15]\s+)?(?:accuracy|acc\.?)\b", re.I)),
    ("f1", re.compile(r"\b(?:macro[-\s]?|micro[-\s]?|weighted[-\s]?)?f1(?:[-\s]?score)?\b", re.I)),
    ("auc", re.compile(r"\b(?:roc[-\s]?|pr[-\s]?)?au[rc](?:roc|pr)?\b", re.I)),
    ("precision", re.compile(r"\bprecision\b", re.I)),
    ("recall", re.compile(r"\brecall\b", re.I)),
    ("sensitivity", re.compile(r"\bsensitivity\b", re.I)),
    ("specificity", re.compile(r"\bspecificity\b", re.I)),
    ("rmse", re.compile(r"\brmse\b", re.I)),
    ("mae", re.compile(r"\bmae\b", re.I)),
    ("mse", re.compile(r"\bmse\b", re.I)),
    ("r2", re.compile(r"\b(?:r\^?2|r-squared)\b", re.I)),
    ("bleu", re.compile(r"\bbleu(?:-\d+)?\b", re.I)),
    ("rouge", re.compile(r"\brouge(?:-[l12])?\b", re.I)),
    ("map", re.compile(r"\bmAP(?:@\d+)?\b")),
    ("iou", re.compile(r"\bm?IoU\b", re.I)),
    ("perplexity", re.compile(r"\b(?:perplexity|ppl)\b", re.I)),
    ("error_rate", re.compile(r"\b(?:error\s+rate|wer|cer)\b", re.I)),
    ("latency", re.compile(r"\b(?:latency|runtime|time)\b", re.I)),
    ("speedup", re.compile(r"\bspeedup\b", re.I)),
    ("psnr", re.compile(r"\bpsnr\b", re.I)),
    ("ssim", re.compile(r"\bssim\b", re.I)),
]

CAUSAL_DESIGN_RE = re.compile(
    r"\b(?:randomized\s+controlled|rct\b|randomization|instrumental\s+variable|"
    r"difference-in-differences|do-calculus|structural\s+causal|interventional\s+study|"
    r"propensity\s+score|mendelian\s+randomization|double-blind\s+placebo|controlled\s+intervention)\b|"
    r"(?:随机对照|工具变量|双重差分|干预实验)",
    re.I,
)

MATH_PROOF_RE = re.compile(
    r"\b(?:theorem\s+\d+|lemma\s+\d+|proposition\s+\d+|corollary\s+\d+|proof\.\s|q\.e\.d\.|\\begin\{proof\})\b",
    re.I,
)

HUMAN_ANIMAL_RE = re.compile(
    r"\b(?:patients?|clinical\s+trial|human\s+subjects?|participants?\s+recruited|"
    r"survey\s+respondents?|hospital\s+cohort|biopsy|blood\s+samples?|mice\b|rats\b|animal\s+model|in\s+vivo)\b|"
    r"(?:受试者|临床患者|问卷调查对象|动物实验)",
    re.I,
)

ATTRITION_RE = re.compile(
    r"\b(?:exclud(?:ed|ing)|filter(?:ed|ing)|remov(?:ed|ing)|retain(?:ed|ing)|"
    r"after\s+(?:quality\s+control|cleaning|deduplication|filtering)|missing\s+data|dropped\s+out|attrition)\b|"
    r"(?:剔除|过滤|清洗后保留)",
    re.I,
)

SIGNIFICANCE_CLAIM_RE = re.compile(
    r"\b(?:statistically\s+significant(?:ly)?|significantly\s+(?:outperforms?|improves?|exceeds?|beats?|reduces?|increases?|higher|lower|better))\b|"
    r"(?:统计显著|显著优于|显著提升)",
    re.I,
)

ML_PREDICTIVE_RE = re.compile(
    r"\b(?:classifier|classification|neural\s+network|transformer|deep\s+learning|"
    r"fine-tun(?:ed|ing)|supervised\s+learning|training\s+set|hyperparameter|epoch(?:s)?|gradient\s+descent)\b",
    re.I,
)

PROPOSED_ROW_RE = re.compile(r"\b(?:ours?|proposed|this\s+work|full\s+model)\b", re.I)
BASELINE_ROW_RE = re.compile(r"\b(?:baseline|control|vanilla|standard|w/o\b|without\b|ablat|random|zero-shot)\b", re.I)


def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_lf(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def write_text_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace("\r\n", "\n"))


def detect_manuscript_type(index: Dict[str, Any]) -> Tuple[str, bool]:
    """Classify manuscript type and human/animal subject involvement to prevent false positives."""
    primary_ids = {s["source_id"] for s in index.get("sources", []) if s.get("role") == "primary_manuscript"}
    paras = [p for p in index.get("paragraphs", []) if (not primary_ids or p["source_id"] in primary_ids) and p["section_role"] != "references"]
    full_text = "\n".join(p["text"] for p in paras)

    has_human_animal = bool(HUMAN_ANIMAL_RE.search(full_text))
    proof_hits = len(MATH_PROOF_RE.findall(full_text))
    survey_hits = len(re.findall(r"\b(?:systematic\s+review|literature\s+survey|scoping\s+review|prisma|taxonomy\s+of\s+existing)\b", full_text, re.I))
    metric_count = len([m for m in index.get("metrics", []) if not primary_ids or m["source_id"] in primary_ids])
    table_count = len(index.get("visuals_and_tables", {}).get("defined_tables", []))
    has_exp_sec = any(s.get("canonical_role") == "experiments_results" for s in index.get("sections", []))

    if proof_hits >= 3 and metric_count < 3 and not has_exp_sec:
        return "theoretical_analytical", has_human_animal
    if survey_hits >= 2 and metric_count < 3 and not has_exp_sec:
        return "survey_review", has_human_animal
    if metric_count >= 2 or table_count >= 1 or has_exp_sec:
        return "empirical_experimental", has_human_animal
    return "mixed_unknown", has_human_animal


def detect_proposed_method_names(index: Dict[str, Any]) -> Set[str]:
    """Extract likely names/acronyms of the manuscript's proposed method from Abstract/Intro."""
    names: Set[str] = set()
    for p in index.get("paragraphs", []):
        if p["section_role"] not in ("title_frontmatter", "abstract", "introduction"):
            continue
        txt = p["text"]
        for m in re.finditer(
            r"\b(?:we\s+(?:propose|introduce|present|develop)|our\s+(?:method|model|framework|system|algorithm|approach)\s*(?:,?\s*(?:named|called))?)\s+([A-Z][A-Za-z0-9\-]{2,24})\b",
            txt,
        ):
            cand = m.group(1).strip()
            if cand.lower() not in {"the", "this", "that", "here", "our", "novel", "new", "method", "model", "framework", "approach", "system", "algorithm"}:
                names.add(cand.lower())
    return names


def extract_table_metrics(index: Dict[str, Any], proposed_names: Set[str]) -> List[Dict[str, Any]]:
    """Convert structured Markdown table numeric cells into comparable metric records."""
    out: List[Dict[str, Any]] = []
    for tbl in index.get("visuals_and_tables", {}).get("defined_tables", []):
        t_label = tbl.get("label_num") or tbl.get("table_id")
        caption = tbl.get("caption") or ""
        locator = tbl.get("locator") or ""
        section_role = tbl.get("section_role") or "experiments_results"
        for cell in tbl.get("numeric_cells", []):
            col_hdr = cell.get("col", "")
            row_lbl = cell.get("row", "")
            # Identify metric name from column header or table caption
            metric_name = None
            for mname, pat in METRIC_HEADER_MAP:
                if pat.search(col_hdr):
                    metric_name = mname
                    break
            if not metric_name:
                for mname, pat in METRIC_HEADER_MAP:
                    if pat.search(caption):
                        metric_name = mname
                        break
            if not metric_name:
                continue
            # Ignore uncertainty cells after ± inside the same cell string
            cell_str = str(cell.get("cell", ""))
            raw = str(cell.get("raw", ""))
            pos = cell_str.find(raw)
            if pos > 0 and re.search(r"(?:±|\+/-|\+-)\s*$", cell_str[:pos]):
                continue
            val = float(cell["value"])
            unit = cell.get("unit", "")
            if not unit:
                if "%" in col_hdr or (metric_name in ("accuracy", "precision", "recall", "sensitivity", "specificity", "error_rate") and 1.0 < val <= 100.0):
                    unit = "%"
                elif metric_name in ("f1", "auc", "iou", "r2", "ssim") and 0.0 <= val <= 1.0:
                    unit = "ratio"
                else:
                    unit = "number"
            rl_low = row_lbl.lower()
            if PROPOSED_ROW_RE.search(row_lbl) or any(pn in rl_low for pn in proposed_names):
                subj = "proposed_subject"
            elif BASELINE_ROW_RE.search(row_lbl):
                subj = "baseline_subject"
            else:
                subj = "ambiguous_subject"
            out.append({
                "source_id": tbl.get("source_id", "S01"),
                "section_id": tbl.get("section_id", ""),
                "section_role": section_role,
                "paragraph_id": tbl.get("table_id", ""),
                "locator": f"{locator}|Table {t_label}|row:{row_lbl}|col:{col_hdr}",
                "metric_name": metric_name,
                "raw_value": raw,
                "numeric_value": val,
                "unit": unit,
                "subject_role": subj,
                "context_tokens": [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{2,}", f"{caption} {row_lbl} {col_hdr}")][:10],
                "snippet": f"Table {t_label} ({row_lbl} / {col_hdr}): {cell_str}",
                "from_table": True,
                "table_label": str(t_label),
            })
    return out


def values_compatible(a: float, unit_a: str, b: float, unit_b: str) -> Tuple[bool, float]:
    """Compare two numeric values with rounding tolerance and % vs ratio alignment."""
    va, vb = a, b
    if unit_a == "%" and unit_b == "ratio" and 0.0 <= vb <= 1.0:
        vb = vb * 100.0
    elif unit_b == "%" and unit_a == "ratio" and 0.0 <= va <= 1.0:
        va = va * 100.0
    diff = abs(va - vb)
    if unit_a == "%" or unit_b == "%":
        return diff <= 0.15, round(diff, 4)
    tol = max(0.015, 0.01 * max(abs(va), abs(vb)))
    return diff <= tol, round(diff, 4)


def run_audit(
    index: Dict[str, Any],
    brief: Dict[str, Any],
    rubric: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute all deterministic quality and cross-section consistency checks."""
    case_id = brief.get("case_id") or index.get("case_id") or "[MISSING_CASE_ID]"
    manuscript_type, has_human_animal = detect_manuscript_type(index)
    proposed_names = detect_proposed_method_names(index)

    strengths: List[Dict[str, Any]] = []
    defects: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    reconciliation: List[Dict[str, Any]] = []

    def add_strength(facet: str, summary: str, locator: str, quote: str = "") -> None:
        strengths.append({
            "id": f"STR-{len(strengths) + 1:02d}",
            "facet": facet,
            "summary": summary,
            "evidence_locator": locator,
            "verbatim_quote": quote[:240],
        })

    def add_defect(
        facet: str,
        issue_type: str,
        severity: str,
        check_code: str,
        title: str,
        description: str,
        locator: str,
        quote: str,
        actionable_fix: str,
        secondary_locator: str = "",
        secondary_quote: str = "",
        fp_note: str = "",
    ) -> None:
        defects.append({
            "id": f"DEF-{len(defects) + 1:02d}",
            "facet": facet,
            "issue_type": issue_type,
            "severity": severity,
            "check_code": check_code,
            "title": title,
            "description": description,
            "evidence_locator": locator,
            "verbatim_quote": quote[:280],
            "secondary_locator": secondary_locator,
            "secondary_quote": secondary_quote[:280],
            "actionable_fix": actionable_fix,
            "false_positive_check": fp_note,
        })

    def add_gap(facet: str, tag: str, reason: str, scope: str, manual_check: str) -> None:
        gaps.append({
            "id": f"GAP-{len(gaps) + 1:02d}",
            "facet": facet,
            "status_tag": tag,
            "reason": reason,
            "affected_scope": scope,
            "recommended_manual_check": manual_check,
        })

    sources = index.get("sources", [])
    sections = index.get("sections", [])
    paragraphs = index.get("paragraphs", [])
    metrics = list(index.get("metrics", []))
    table_metrics = extract_table_metrics(index, proposed_names)
    all_body_metrics = metrics + table_metrics
    vt = index.get("visuals_and_tables", {})
    citations = index.get("citations", {})
    inv = index.get("statements_inventory", {})
    claims = index.get("claims", [])

    primary_sources = [s for s in sources if s.get("role") == "primary_manuscript"] or sources
    primary_ids = {s["source_id"] for s in primary_sources}
    primary_paras = [p for p in paragraphs if p["source_id"] in primary_ids]
    primary_sections = [s for s in sections if s["source_id"] in primary_ids]
    total_words = sum(s.get("word_count", 0) for s in primary_sources)
    full_primary_text = "\n".join(p["text"] for p in primary_paras if p["section_role"] != "references")

    # Parse health propagation
    parse_warnings: List[Dict[str, Any]] = []
    for s in sources:
        if s.get("read_status") in ("failed", "unreadable", "partial"):
            add_gap(
                "academic_norms",
                "[UNREADABLE]",
                f"Source {s['source_id']} ({s['rel_path']}) has read_status={s['read_status']} via {s.get('backend_used')}.",
                s["source_id"],
                "Inspect original file/pages visually or render with pdftoppm + OCR before finalizing verdict.",
            )
        for w in s.get("parse_warnings", []):
            parse_warnings.append({"source_id": s["source_id"], **w})
            if w.get("code") in ("LOW_TEXT_PAGE", "GARBLED_GLYPHS", "PDF_UNREADABLE", "OCR_UNAVAILABLE"):
                add_gap(
                    "factual_verification",
                    "[UNREADABLE]",
                    f"{s['source_id']} p.{w.get('page')}: {w.get('message')}",
                    f"{s['source_id']}|p.{w.get('page')}",
                    "Verify figure/table/formula content directly on rendered page image.",
                )

    # =========================================================================
    # FACET 1: FACTUAL VERIFICATION & CROSS-SECTION NUMERIC CONSISTENCY
    # =========================================================================
    facet_checks: Dict[str, List[str]] = {f: [] for f in CANONICAL_FACETS}

    # 1A. Impossible numeric bounds
    facet_checks["factual_verification"].append("impossible_metric_bounds")
    for m in all_body_metrics:
        if m["source_id"] not in primary_ids:
            continue
        mn = m["metric_name"]
        v = m["numeric_value"]
        u = m["unit"]
        if mn == "p_value" and (v < 0.0 or v > 1.0):
            add_defect(
                "factual_verification", "factual_error", "major", "IMPOSSIBLE_METRIC_VALUE",
                f"Impossible p-value reported ({m['raw_value']})",
                f"Reported p-value {m['raw_value']} falls outside valid [0, 1] probability range.",
                m["locator"], m["snippet"],
                "Recalculate and correct the reported p-value from the underlying statistical test.",
                fp_note="Verified mathematical impossibility (p must lie in [0, 1]).",
            )
        elif mn in ("accuracy", "precision", "recall", "sensitivity", "specificity") and u == "%" and (v < 0.0 or v > 100.0):
            add_defect(
                "factual_verification", "factual_error", "major", "IMPOSSIBLE_METRIC_VALUE",
                f"Out-of-range percentage metric ({mn}: {m['raw_value']})",
                f"Metric '{mn}' reported as {m['raw_value']} exceeds valid [0%, 100%] bounds.",
                m["locator"], m["snippet"],
                "Verify calculation and units for the reported metric.",
                fp_note="Verified mathematical range violation for bounded percentage metric.",
            )
        elif mn in ("auc", "f1", "ssim") and u == "ratio" and (v < 0.0 or v > 1.0):
            add_defect(
                "factual_verification", "factual_error", "major", "IMPOSSIBLE_METRIC_VALUE",
                f"Out-of-range ratio metric ({mn}: {m['raw_value']})",
                f"Metric '{mn}' reported as {m['raw_value']} exceeds [0, 1] bounds.",
                m["locator"], m["snippet"],
                "Check whether a percentage scale was intended or correct the metric calculation.",
                fp_note="Verified bounded ratio metric out of [0, 1].",
            )

    # 1B. Abstract & Conclusion vs Body/Table numeric reconciliation
    facet_checks["factual_verification"].append("cross_section_numeric_reconciliation")
    body_table_metrics = [
        m for m in all_body_metrics
        if m["source_id"] in primary_ids and (m.get("from_table") or m["section_role"] in ("methods", "experiments_results", "discussion", "body_other"))
    ]
    summary_metrics = [
        m for m in metrics
        if m["source_id"] in primary_ids and m["section_role"] in ("abstract", "conclusion")
    ]
    matched_count = 0
    reported_mismatch_keys: Set[Tuple[str, str, float]] = set()
    has_attrition_note = bool(ATTRITION_RE.search(full_primary_text))

    for sm in summary_metrics:
        if sm["metric_name"] == "p_value":
            continue
        if sm["subject_role"] in ("baseline_subject", "delta_improvement"):
            continue
        same_metric_body = [
            bm for bm in body_table_metrics
            if bm["metric_name"] == sm["metric_name"]
            and bm["subject_role"] != "delta_improvement"
            and (bm["unit"] == sm["unit"] or {bm["unit"], sm["unit"]} == {"%", "ratio"})
        ]
        if not same_metric_body:
            continue

        # Check whether an exact/rounding-compatible value appears ANYWHERE in body/tables for this metric
        close_matches = []
        for bm in same_metric_body:
            ok, diff = values_compatible(sm["numeric_value"], sm["unit"], bm["numeric_value"], bm["unit"])
            if ok:
                close_matches.append((diff, bm))

        if close_matches:
            close_matches.sort(key=lambda x: x[0])
            best_bm = close_matches[0][1]
            matched_count += 1
            reconciliation.append({
                "status": "consistent",
                "metric_name": sm["metric_name"],
                "summary_section": sm["section_role"],
                "summary_value": sm["raw_value"],
                "summary_locator": sm["locator"],
                "body_value": best_bm["raw_value"],
                "body_locator": best_bm["locator"],
                "diff": close_matches[0][0],
            })
            continue

        # No close match found anywhere in body/tables!
        # Find best comparable body/table entry (preferring proposed_subject, then table rows, then context overlap)
        comparable = [bm for bm in same_metric_body if bm["subject_role"] != "baseline_subject"]
        if not comparable:
            continue

        sm_ctx = set(sm.get("context_tokens", []))

        def score_candidate(bm: Dict[str, Any]) -> Tuple[int, int, int, float]:
            overlap = len(sm_ctx.intersection(set(bm.get("context_tokens", []))))
            is_prop = 1 if bm["subject_role"] == "proposed_subject" else 0
            is_tbl = 1 if bm.get("from_table") else 0
            _, d = values_compatible(sm["numeric_value"], sm["unit"], bm["numeric_value"], bm["unit"])
            return (is_prop, is_tbl, overlap, -d)

        comparable.sort(key=score_candidate, reverse=True)
        best_bm = comparable[0]
        _, diff = values_compatible(sm["numeric_value"], sm["unit"], best_bm["numeric_value"], best_bm["unit"])

        # Handle sample_size with explicit attrition explanation carefully (avoid false positive)
        if sm["metric_name"] == "sample_size" and has_attrition_note:
            reconciliation.append({
                "status": "needs_review_attrition",
                "metric_name": "sample_size",
                "summary_section": sm["section_role"],
                "summary_value": sm["raw_value"],
                "summary_locator": sm["locator"],
                "body_value": best_bm["raw_value"],
                "body_locator": best_bm["locator"],
                "diff": diff,
            })
            add_gap(
                "factual_verification",
                "[NEEDS_REVIEW]",
                f"Sample size differs between {sm['section_role']} ({sm['raw_value']}) and body ({best_bm['raw_value']}), but exclusion/filtering language appears in the text.",
                f"{sm['locator']} vs {best_bm['locator']}",
                "Verify whether the discrepancy is fully explained by documented sample exclusion/attrition.",
            )
            continue

        # High-precision guard: require either proposed_subject confirmation on one side, or single-valued metric in body/table
        distinct_body_vals = {round(b["numeric_value"], 3) for b in comparable}
        is_high_conf = (
            sm["subject_role"] == "proposed_subject"
            or best_bm["subject_role"] == "proposed_subject"
            or len(distinct_body_vals) == 1
            or sm["metric_name"] == "sample_size"
        )
        dedup_key = (sm["section_role"], sm["metric_name"], round(sm["numeric_value"], 3))
        if is_high_conf and dedup_key not in reported_mismatch_keys:
            reported_mismatch_keys.add(dedup_key)
            reconciliation.append({
                "status": "mismatch",
                "metric_name": sm["metric_name"],
                "summary_section": sm["section_role"],
                "summary_value": sm["raw_value"],
                "summary_locator": sm["locator"],
                "body_value": best_bm["raw_value"],
                "body_locator": best_bm["locator"],
                "diff": diff,
            })
            code = "ABSTRACT_BODY_METRIC_MISMATCH" if sm["section_role"] == "abstract" else "CONCLUSION_BODY_METRIC_MISMATCH"
            add_defect(
                "factual_verification",
                "factual_error",
                "major",
                code,
                f"Cross-section numeric mismatch for {sm['metric_name']} ({sm['section_role']}: {sm['raw_value']} vs body/table: {best_bm['raw_value']})",
                f"The {sm['section_role']} reports {sm['metric_name']} = {sm['raw_value']}, which does not appear in the results/tables; the corresponding body/table entry reports {best_bm['raw_value']} (difference = {diff}).",
                sm["locator"],
                sm["snippet"],
                f"Reconcile {sm['metric_name']} across {sm['section_role']}, main text, and result tables so all sections report the exact same verified figure.",
                secondary_locator=best_bm["locator"],
                secondary_quote=best_bm["snippet"],
                fp_note="Confirmed summary value absent from all body/table entries for this metric and exceeds rounding tolerance.",
            )

    if matched_count > 0 and not any(r["status"] == "mismatch" for r in reconciliation):
        first_ok = next(r for r in reconciliation if r["status"] == "consistent")
        add_strength(
            "factual_verification",
            f"Cross-section numeric consistency verified across {matched_count} summary-to-body/table metric pair(s) with zero contradictions.",
            first_ok["summary_locator"],
            f"{first_ok['metric_name']}: {first_ok['summary_value']} matches {first_ok['body_value']} ({first_ok['body_locator']})",
        )

    # 1C. Table Mean/Total arithmetic sanity
    facet_checks["factual_verification"].append("table_arithmetic_check")
    for tbl in vt.get("defined_tables", []):
        rows = tbl.get("rows_sample", [])
        headers = tbl.get("headers", [])
        if len(rows) < 3:
            continue
        last_row = rows[-1]
        if not last_row:
            continue
        lbl = last_row[0].strip().lower()
        if lbl in ("mean", "average", "avg", "avg.", "total", "sum"):
            is_sum = lbl in ("total", "sum")
            for c_idx in range(1, min(len(headers), len(last_row))):
                m_target = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*%?\s*$", last_row[c_idx])
                if not m_target:
                    continue
                target_val = float(m_target.group(1))
                col_vals = []
                valid_col = True
                for r in rows[:-1]:
                    if c_idx >= len(r):
                        valid_col = False
                        break
                    # take leading number before ±
                    m_cell = re.match(r"^\s*(-?\d+(?:\.\d+)?)", r[c_idx])
                    if not m_cell:
                        valid_col = False
                        break
                    col_vals.append(float(m_cell.group(1)))
                if valid_col and len(col_vals) >= 2:
                    expected = sum(col_vals) if is_sum else (sum(col_vals) / len(col_vals))
                    if abs(expected - target_val) > max(0.25, 0.02 * abs(expected)):
                        add_defect(
                            "factual_verification",
                            "factual_error",
                            "major",
                            "TABLE_ARITHMETIC_MISMATCH",
                            f"Table {tbl.get('label_num') or tbl['table_id']} {lbl} row arithmetic mismatch in column '{headers[c_idx]}'",
                            f"Row '{last_row[0]}' reports {target_val}, whereas the {'sum' if is_sum else 'mean'} of preceding rows ({col_vals}) is {expected:.3f}.",
                            tbl["locator"],
                            f"{last_row[0]} | {headers[c_idx]} = {last_row[c_idx]}",
                            "Recalculate and correct the summary row in the table or clarify if weighted/subset aggregation was used.",
                            fp_note="Verified direct numeric aggregation across all preceding rows in column.",
                        )

    # =========================================================================
    # FACET 2: CITATION SUPPORT & REFERENCE INTEGRITY
    # =========================================================================
    facet_checks["citation_support"].extend(["dangling_citations", "uncited_references", "citation_source_availability"])
    in_text_cites = citations.get("in_text_citations", [])
    ref_entries = citations.get("reference_entries", [])
    bib_entries = citations.get("bib_entries", [])
    ref_materials = citations.get("reference_materials_available", [])

    ref_nums = {str(r["ref_num"]) for r in ref_entries if r.get("ref_num")}
    ref_keys = {str(r["key"]) for r in ref_entries if r.get("key")} | {str(b["key"]) for b in bib_entries if b.get("key")}
    ref_ay_pairs = {
        (str(r.get("authors_hint", "")).lower(), str(r.get("year", "")))
        for r in ref_entries
        if r.get("authors_hint") and r.get("year")
    }
    ref_raw_lower = [str(r.get("raw_text", "")).lower() for r in ref_entries]

    if in_text_cites and not ref_entries and not bib_entries:
        add_defect(
            "citation_support",
            "insufficient_evidence",
            "major",
            "MISSING_REFERENCES_SECTION",
            "In-text citations present but References/Bibliography section is missing or empty",
            f"Found {len(in_text_cites)} in-text citation(s) (e.g., {in_text_cites[0]['raw']}) with zero parsed bibliography entries.",
            in_text_cites[0]["locator"],
            in_text_cites[0]["sentence"],
            "Include a complete References section matching every in-text citation.",
            fp_note="Confirmed zero parsed entries in references section and no .bib file.",
        )
    else:
        dangling_numeric: List[Tuple[str, Dict[str, Any]]] = []
        dangling_latex: List[Tuple[str, Dict[str, Any]]] = []
        dangling_ay: List[Tuple[str, Dict[str, Any]]] = []
        cited_nums: Set[str] = set()
        cited_keys: Set[str] = set()
        cited_ay: Set[Tuple[str, str]] = set()

        for c in in_text_cites:
            st = c["style"]
            for k in c["keys"]:
                if st == "numeric_bracket":
                    cited_nums.add(k)
                    if ref_nums and k not in ref_nums:
                        dangling_numeric.append((k, c))
                elif st == "latex_cite":
                    cited_keys.add(k)
                    if ref_keys and k not in ref_keys:
                        dangling_latex.append((k, c))
                elif st == "author_year":
                    if ":" in k:
                        sn, yr = k.split(":", 1)
                        cited_ay.add((sn, yr))
                        if len(ref_entries) >= 3:
                            matched = (sn, yr) in ref_ay_pairs or any(sn in rr and yr[:4] in rr for rr in ref_raw_lower)
                            if not matched:
                                dangling_ay.append((k, c))

        if dangling_numeric:
            keys_str = ", ".join(sorted({k for k, _ in dangling_numeric}, key=lambda x: int(x) if x.isdigit() else 0))
            first_c = dangling_numeric[0][1]
            add_defect(
                "citation_support", "factual_error", "major", "DANGLING_NUMERIC_CITATION",
                f"Dangling numeric citation(s) not found in References: [{keys_str}]",
                f"In-text citation(s) [{keys_str}] do not match any numbered entry in References (parsed {len(ref_nums)} entries).",
                first_c["locator"], first_c["sentence"],
                "Add the missing bibliographic entries or correct the citation numbering.",
                fp_note="Checked against all parsed numbered reference entries.",
            )
        if dangling_latex:
            keys_str = ", ".join(sorted({k for k, _ in dangling_latex}))
            first_c = dangling_latex[0][1]
            add_defect(
                "citation_support", "factual_error", "major", "DANGLING_LATEX_CITATION",
                f"Unresolved LaTeX citation key(s): {keys_str}",
                f"LaTeX citation key(s) {keys_str} are missing from .bib / \\bibitem entries.",
                first_c["locator"], first_c["sentence"],
                "Define the missing citation keys in the bibliography file or fix typoed keys.",
                fp_note="Checked against parsed .bib and \\bibitem keys.",
            )
        if dangling_ay:
            keys_str = ", ".join(sorted({k for k, _ in dangling_ay}))
            first_c = dangling_ay[0][1]
            add_defect(
                "citation_support", "factual_error", "major", "DANGLING_AUTHOR_YEAR_CITATION",
                f"Unmatched author-year citation(s): {keys_str}",
                f"In-text author-year citation(s) ({keys_str}) were not matched in the References list.",
                first_c["locator"], first_c["sentence"],
                "Ensure every in-text author-year citation has a matching entry in References with matching surname and year.",
                fp_note="Checked both first-author surname+year and substring presence across all reference entries.",
            )

        # Uncited numeric references
        if ref_nums and cited_nums:
            uncited = sorted(ref_nums - cited_nums, key=lambda x: int(x) if x.isdigit() else 0)
            if uncited:
                first_ref = next((r for r in ref_entries if str(r.get("ref_num")) == uncited[0]), ref_entries[0])
                add_defect(
                    "citation_support", "norm_compliance", "minor", "UNCITED_REFERENCE",
                    f"Uncited reference entry/entries in bibliography: [{', '.join(uncited)}]",
                    f"Reference(s) [{', '.join(uncited)}] appear in the References list but are never cited in the body text.",
                    first_ref["locator"], first_ref["raw_text"],
                    "Cite each bibliography entry in the text where relevant or remove unused references.",
                    fp_note="Checked against all parsed numeric citations including ranges.",
                )

        if in_text_cites and not dangling_numeric and not dangling_latex and not dangling_ay and (ref_entries or bib_entries):
            add_strength(
                "citation_support",
                f"All {len(in_text_cites)} in-text citation instance(s) resolve cleanly against {len(ref_entries) or len(bib_entries)} bibliography entries.",
                in_text_cites[0]["locator"],
                in_text_cites[0]["sentence"],
            )

    if not ref_materials and in_text_cites:
        add_gap(
            "citation_support",
            "[CITATION_SOURCE_UNAVAILABLE]",
            "Full texts of cited external papers are not bundled in /input/; structural citation resolution was checked, but whether each external paper's findings match the manuscript's characterization cannot be verified from the manuscript alone.",
            "References / in-text citations",
            "Cross-check key cited claims against the original cited publications (marked [NEEDS_REVIEW] rather than guessed).",
        )

    # =========================================================================
    # FACET 3: METHODOLOGY DESIGN
    # =========================================================================
    if manuscript_type == "empirical_experimental":
        facet_checks["methodology_design"].extend(["baseline_or_control_check", "sample_size_check", "split_protocol_check", "ablation_check"])
        has_base = bool(inv.get("baseline_mentions") or inv.get("control_group_mentions"))
        has_n = bool(inv.get("sample_size_mentions"))
        has_split = bool(inv.get("train_test_split_mentions"))
        has_ablation = bool(inv.get("ablation_mentions"))
        is_ml = bool(ML_PREDICTIVE_RE.search(full_primary_text))

        if has_base:
            hit = (inv.get("baseline_mentions") or inv.get("control_group_mentions"))[0]
            add_strength(
                "methodology_design",
                "Comparative baselines or control groups are explicitly reported.",
                hit["locator"], hit["snippet"],
            )
        else:
            exp_loc = next((p["locator"] for p in primary_paras if p["section_role"] in ("methods", "experiments_results")), "S01|sec:methods")
            add_defect(
                "methodology_design", "incomplete_reporting", "major", "MISSING_BASELINES_OR_CONTROLS",
                "No comparative baselines or control group identified [NOT_REPORTED]",
                "The empirical manuscript reports experimental metrics without clearly documenting baseline methods or control groups (distinguish method design omission vs incomplete reporting).",
                exp_loc, "[NOT_REPORTED] No baseline or control group mentions detected in Methods/Experiments.",
                "Report appropriate baseline/control comparisons under identical evaluation conditions, or explicitly explain why none apply.",
                fp_note="Checked only because manuscript was classified as empirical_experimental.",
            )

        if has_n:
            hit = inv["sample_size_mentions"][0]
            add_strength(
                "methodology_design",
                "Sample/dataset size is explicitly documented.",
                hit["locator"], hit["snippet"],
            )
        else:
            m_loc = next((p["locator"] for p in primary_paras if p["section_role"] in ("methods", "experiments_results")), "S01|sec:methods")
            add_defect(
                "methodology_design", "incomplete_reporting", "minor", "MISSING_SAMPLE_SIZE",
                "Dataset or sample size (n) not explicitly reported [NOT_REPORTED]",
                "Quantitative results are presented without an explicit sample or dataset size statement.",
                m_loc, "[NOT_REPORTED] No explicit sample size (n/N or count of samples/participants) found.",
                "State exact sample/dataset sizes (total and per-group/split) in the Methods section.",
                fp_note="Classified as incomplete_reporting rather than method_flaw.",
            )

        if is_ml and not has_split:
            m_loc = next((p["locator"] for p in primary_paras if p["section_role"] in ("methods", "experiments_results")), "S01|sec:methods")
            add_defect(
                "methodology_design", "incomplete_reporting", "minor", "MISSING_SPLIT_PROTOCOL",
                "Train/validation/test split or cross-validation protocol not documented [NOT_REPORTED]",
                "Predictive modeling keywords appear without describing the data splitting or leakage-prevention protocol.",
                m_loc, "[NOT_REPORTED] No train/val/test split or cross-validation specification found.",
                "Specify exact train/validation/test split ratios, stratification/grouping unit, and leakage safeguards.",
                fp_note="Triggered only when predictive ML training keywords are detected.",
            )
        elif has_split:
            hit = inv["train_test_split_mentions"][0]
            add_strength(
                "methodology_design",
                "Data splitting / cross-validation protocol is documented.",
                hit["locator"], hit["snippet"],
            )

        if has_ablation:
            hit = inv["ablation_mentions"][0]
            add_strength(
                "methodology_design",
                "Ablation or sensitivity analysis is included to validate component contributions.",
                hit["locator"], hit["snippet"],
            )
    else:
        facet_checks["methodology_design"].append("non_empirical_scope_check")
        add_gap(
            "methodology_design",
            "[NEEDS_REVIEW]",
            f"Manuscript classified as '{manuscript_type}'; empirical ML/experimental checklist items (splits/seeds/ablations) were not mechanically enforced to avoid false positives.",
            "Methods / Formal Analysis",
            "Perform domain-specific verification of assumptions, proof steps, or literature selection criteria.",
        )

    # =========================================================================
    # FACET 4: STATISTICAL REPORTING
    # =========================================================================
    if manuscript_type == "empirical_experimental":
        facet_checks["statistical_reporting"].extend(["significance_backing_check", "uncertainty_and_replication_check"])
        has_stat_test = bool(inv.get("statistical_tests"))
        has_unc = bool(inv.get("uncertainty_bars"))
        has_seeds = bool(inv.get("random_seeds_repeats"))

        sig_claim_hit = None
        for p in primary_paras:
            if p["section_role"] == "references":
                continue
            for sent in p.get("sentences", []):
                if SIGNIFICANCE_CLAIM_RE.search(sent):
                    sig_claim_hit = (p["locator"], sent)
                    break
            if sig_claim_hit:
                break

        if sig_claim_hit and not has_stat_test and not has_unc:
            add_defect(
                "statistical_reporting", "insufficient_evidence", "major", "SIGNIFICANCE_CLAIM_UNSUPPORTED",
                "Statistical significance claimed without supporting test statistics, p-values, or confidence intervals",
                "The manuscript asserts statistically significant improvements but reports no statistical hypothesis test, p-value, confidence interval, or variance measure.",
                sig_claim_hit[0], sig_claim_hit[1],
                "Report the statistical test used, exact p-values (with multiple-comparison correction if applicable), effect sizes, and confidence intervals/standard deviations; otherwise replace 'significantly' with descriptive wording.",
                fp_note="Triggered only when explicit significance claim coincides with total absence of tests and uncertainty bars.",
            )

        if has_unc and has_seeds and has_stat_test:
            add_strength(
                "statistical_reporting",
                "Quantitative results include uncertainty dispersion, multi-run/replication details, and statistical testing.",
                inv["uncertainty_bars"][0]["locator"],
                inv["uncertainty_bars"][0]["snippet"],
            )
        elif has_unc or has_seeds:
            if has_unc:
                add_strength(
                    "statistical_reporting",
                    "Uncertainty/dispersion metrics (SD/SE/CI/±) are reported alongside point estimates.",
                    inv["uncertainty_bars"][0]["locator"],
                    inv["uncertainty_bars"][0]["snippet"],
                )
            if has_seeds:
                add_strength(
                    "statistical_reporting",
                    "Replication details (multiple runs/seeds/folds) are documented.",
                    inv["random_seeds_repeats"][0]["locator"],
                    inv["random_seeds_repeats"][0]["snippet"],
                )
            if not has_seeds and ML_PREDICTIVE_RE.search(full_primary_text):
                r_loc = next((p["locator"] for p in primary_paras if p["section_role"] == "experiments_results"), "S01|sec:experiments_results")
                add_defect(
                    "statistical_reporting", "incomplete_reporting", "minor", "MISSING_RANDOM_SEEDS_REPEATS",
                    "Random seeds or repeated-run protocol not specified [NOT_REPORTED]",
                    "Training/evaluation experiments are reported without specifying the number of random seeds or independent runs.",
                    r_loc, "[NOT_REPORTED] No random seed or multi-run replication protocol detected.",
                    "Report the number of independent runs/seeds (e.g., mean ± SD over 5 seeds) to document variance.",
                    fp_note="Classified as minor incomplete_reporting.",
                )
        else:
            r_loc = next((p["locator"] for p in primary_paras if p["section_role"] == "experiments_results"), "S01|sec:experiments_results")
            add_defect(
                "statistical_reporting", "incomplete_reporting", "minor", "MISSING_UNCERTAINTY_AND_REPLICATION",
                "Point estimates reported without variance/CI or multi-run replication details [NOT_REPORTED]",
                "Experimental metrics are reported solely as point estimates with neither uncertainty bounds (SD/SE/CI) nor repeated-trial/seed documentation.",
                r_loc, "[NOT_REPORTED] No SD/SE/CI/± dispersion or repeated-run counts found.",
                "Add variance/confidence intervals across repeated trials or cross-validation folds.",
                fp_note="Classified as incomplete_reporting rather than methodological error.",
            )
    else:
        facet_checks["statistical_reporting"].append("non_empirical_scope_check")

    # =========================================================================
    # FACET 5: ARGUMENTATION LOGIC & CLAIM-SCOPE ALIGNMENT
    # =========================================================================
    facet_checks["argumentation_logic"].extend(["causal_overclaim_check", "superlative_overclaim_check", "limitations_check"])
    has_causal_design = bool(CAUSAL_DESIGN_RE.search(full_primary_text))
    is_formal_proof_paper = len(MATH_PROOF_RE.findall(full_primary_text)) >= 2

    roles_present = {s["canonical_role"] for s in primary_sections}
    causal_hits = [
        c for c in claims
        if c["section_role"] in ("abstract", "conclusion")
        and ("strong_causal" in c.get("modality_flags", [c["modality"]]))
    ]
    if causal_hits and not has_causal_design and not is_formal_proof_paper:
        c0 = causal_hits[0]
        add_defect(
            "argumentation_logic", "logic_gap", "major", "UNSUPPORTED_CAUSAL_OVERCLAIM",
            f"Unsupported strong causal claim in {c0['section_role']}",
            f"The {c0['section_role']} uses definitive causal language without an identified causal study design (e.g., RCT, IV, DiD, interventional protocol) or formal mathematical proof.",
            c0["locator"], c0["sentence"],
            "Soften causal wording to reflect associative/empirical evidence within the evaluated setting, or provide formal causal identification evidence.",
            fp_note="Verified absence of RCT/interventional/causal-inference design and formal proof blocks.",
        )

    super_hits = [
        c for c in claims
        if c["section_role"] in ("abstract", "conclusion")
        and ("superlative_sota" in c.get("modality_flags", [c["modality"]]))
    ]
    if super_hits:
        c0 = super_hits[0]
        add_defect(
            "argumentation_logic", "insufficient_evidence", "minor", "UNSUPPORTED_SUPERLATIVE_OVERCLAIM",
            f"Unbounded universal/superlative claim in {c0['section_role']}",
            f"The {c0['section_role']} makes an absolute universal claim ('{c0['sentence'][:120]}...') that extends beyond finite benchmark evaluation.",
            c0["locator"], c0["sentence"],
            "Qualify the claim to the specific datasets, conditions, and baselines actually tested.",
            fp_note="Checked specifically on unbounded absolute phrases in summary sections.",
        )

    if inv.get("limitations"):
        hit = inv["limitations"][0]
        add_strength(
            "argumentation_logic",
            "Limitations or threats to validity are explicitly discussed.",
            hit["locator"], hit["snippet"],
        )
    elif (total_words >= 120 or "conclusion" in roles_present) and manuscript_type != "theoretical_analytical":
        conc_loc = next((p["locator"] for p in primary_paras if p["section_role"] in ("discussion", "conclusion")), "S01|sec:conclusion")
        add_defect(
            "argumentation_logic", "insufficient_evidence", "minor", "MISSING_LIMITATIONS",
            "No explicit Limitations or Threats to Validity discussion [NOT_REPORTED]",
            "The manuscript lacks an explicit discussion of methodological boundaries, failure modes, or threats to validity.",
            conc_loc, "[NOT_REPORTED] No Limitations / Threats to Validity section or statement detected.",
            "Add a dedicated Limitations subsection detailing scope boundaries, dataset biases, and failure conditions.",
            fp_note="Standard scientific rigor check for empirical manuscripts >= 250 words.",
        )

    if not causal_hits and not super_hits and claims:
        hedged = [c for c in claims if c["section_role"] in ("abstract", "conclusion")]
        if hedged:
            add_strength(
                "argumentation_logic",
                "Summary claims in Abstract/Conclusion avoid unsupported absolute causal or universal overclaims.",
                hedged[0]["locator"], hedged[0]["sentence"],
            )

    # =========================================================================
    # FACET 6: ACADEMIC NORMS, STRUCTURE & CROSS-REFERENCE INTEGRITY
    # =========================================================================
    facet_checks["academic_norms"].extend([
        "placeholder_check", "visual_crossref_integrity", "section_completeness", "reproducibility_and_ethics",
    ])

    # 6A. Placeholders
    placeholders = inv.get("placeholder_markers", [])
    if placeholders:
        h0 = placeholders[0]
        add_defect(
            "academic_norms", "norm_compliance", "major", "DRAFT_PLACEHOLDER_REMNANT",
            f"Unresolved draft placeholder detected ({len(placeholders)} occurrence(s), e.g., '{h0['match']}')",
            "The manuscript still contains unfinished draft markers or unresolved placeholder tags.",
            h0["locator"], h0["snippet"],
            "Replace all draft placeholders (TODO/TBD/XXX/??/[insert...]) with verified final content before submission.",
            fp_note="Exact match on unfinished manuscript placeholder tokens.",
        )

    # 6B. Table / Figure / Equation cross-reference integrity
    def_tables = {str(t["label_num"]) for t in vt.get("defined_tables", []) if t.get("label_num")}
    def_figs = {str(f["label_num"]) for f in vt.get("defined_figures", []) if f.get("label_num")}
    def_eqs = {str(e["label_num"]) for e in vt.get("defined_equations", []) if e.get("label_num")}
    ref_tables = vt.get("referenced_tables", [])
    ref_figs = vt.get("referenced_figures", [])
    ref_eqs = vt.get("referenced_equations", [])

    dangling_tables = [r for r in ref_tables if str(r["label_num"]) not in def_tables]
    if dangling_tables:
        missing_nums = sorted({str(r["label_num"]) for r in dangling_tables})
        r0 = dangling_tables[0]
        add_defect(
            "academic_norms", "factual_error", "major", "DANGLING_TABLE_REF",
            f"Dangling table reference(s): Table {', '.join(missing_nums)} not defined in manuscript",
            f"Body text references Table {', '.join(missing_nums)}, but only Table(s) {sorted(def_tables) or 'none'} were found in the manuscript.",
            r0["locator"], f"Referenced '{r0['raw_ref']}' at {r0['locator']}",
            "Insert the missing table(s) or fix misnumbered Table cross-references.",
            fp_note="Checked against both Markdown tables and captioned Table definitions.",
        )

    dangling_figs = [r for r in ref_figs if str(r["label_num"]) not in def_figs]
    if dangling_figs:
        missing_nums = sorted({str(r["label_num"]) for r in dangling_figs})
        r0 = dangling_figs[0]
        add_defect(
            "academic_norms", "factual_error", "major", "DANGLING_FIGURE_REF",
            f"Dangling figure reference(s): Figure {', '.join(missing_nums)} not defined in manuscript",
            f"Body text references Figure {', '.join(missing_nums)}, but only Figure(s) {sorted(def_figs) or 'none'} have captions in the manuscript.",
            r0["locator"], f"Referenced '{r0['raw_ref']}' at {r0['locator']}",
            "Include the missing figure(s) and captions or correct the Figure cross-references.",
            fp_note="Checked against all parsed Figure/Fig. captions.",
        )

    if def_eqs:
        dangling_eqs = [r for r in ref_eqs if str(r["label_num"]) not in def_eqs]
        if dangling_eqs:
            missing_nums = sorted({str(r["label_num"]) for r in dangling_eqs})
            r0 = dangling_eqs[0]
            add_defect(
                "academic_norms", "norm_compliance", "minor", "DANGLING_EQ_REF",
                f"Potentially unresolved equation reference(s): Eq. {', '.join(missing_nums)}",
                f"Text references Equation {', '.join(missing_nums)}, which was not detected among numbered equations ({sorted(def_eqs)}).",
                r0["locator"], f"Referenced '{r0['raw_ref']}' at {r0['locator']}",
                "Verify equation numbering and ensure referenced equations are explicitly numbered.",
                fp_note="Marked minor because display equations in PDFs can occasionally lose right-aligned numbers.",
            )

    ref_t_nums = {str(r["label_num"]) for r in ref_tables}
    unref_tables = sorted(def_tables - ref_t_nums)
    if unref_tables:
        t0 = next(t for t in vt["defined_tables"] if str(t.get("label_num")) == unref_tables[0])
        add_defect(
            "academic_norms", "norm_compliance", "minor", "UNREFERENCED_TABLE",
            f"Defined table(s) never referenced in text: Table {', '.join(unref_tables)}",
            f"Table {', '.join(unref_tables)} appears in the manuscript without an in-text reference.",
            t0["locator"], t0.get("caption", f"Table {unref_tables[0]}"),
            "Cite every table explicitly in the main text and explain its key takeaway.",
            fp_note="Checked across all non-caption body paragraphs.",
        )

    ref_f_nums = {str(r["label_num"]) for r in ref_figs}
    unref_figs = sorted(def_figs - ref_f_nums)
    if unref_figs:
        f0 = next(f for f in vt["defined_figures"] if str(f.get("label_num")) == unref_figs[0])
        add_defect(
            "academic_norms", "norm_compliance", "minor", "UNREFERENCED_FIGURE",
            f"Defined figure(s) never referenced in text: Figure {', '.join(unref_figs)}",
            f"Figure {', '.join(unref_figs)} has a caption but is never referenced in the body text.",
            f0["locator"], f0.get("caption", f"Figure {unref_figs[0]}"),
            "Reference every figure explicitly in the prose or remove unused visuals.",
            fp_note="Checked across all non-caption body paragraphs.",
        )

    if (def_tables or def_figs) and not dangling_tables and not dangling_figs and not unref_tables and not unref_figs:
        sample_loc = (vt.get("defined_tables") or vt.get("defined_figures"))[0]["locator"]
        add_strength(
            "academic_norms",
            f"All {len(def_tables)} table(s) and {len(def_figs)} figure(s) have consistent bi-directional in-text references and captions.",
            sample_loc,
            f"Tables={sorted(def_tables)}, Figures={sorted(def_figs)}",
        )

    # 6C. Empty/stub sections & essential sections
    roles_present = {s["canonical_role"] for s in primary_sections}
    for s_idx, sec in enumerate(primary_sections):
        if sec["canonical_role"] in ("title_frontmatter", "acknowledgments", "references"):
            continue
        has_child = (s_idx + 1 < len(primary_sections) and primary_sections[s_idx + 1]["level"] > sec["level"])
        if sec["word_count"] < 10 and not has_child:
            add_defect(
                "academic_norms", "norm_compliance", "minor", "EMPTY_OR_STUB_SECTION",
                f"Empty or stub section detected: '{sec['heading']}' ({sec['word_count']} words)",
                f"Section '{sec['heading']}' contains fewer than 10 words and no subsections.",
                f"{sec['source_id']}|p.{sec['page_start']}|sec:{sec['section_id']}|L{sec['line_start']}",
                sec["heading"],
                "Complete the section content or remove the empty heading.",
                fp_note="Ignored parent container headings that immediately introduce subsections.",
            )

    if total_words >= 350:
        missing_core = [r for r in ("abstract", "introduction", "conclusion") if r not in roles_present]
        if missing_core:
            add_defect(
                "academic_norms", "norm_compliance", "minor", "MISSING_CORE_SECTIONS",
                f"Standard manuscript section(s) missing: {', '.join(missing_core)}",
                f"Full-length manuscript ({total_words} words) lacks standard structural section(s): {', '.join(missing_core)}.",
                f"{primary_sources[0]['source_id']}|p.1",
                f"[NOT_REPORTED] Sections present: {sorted(roles_present)}",
                "Verify target venue template; add missing structural sections if required.",
                fp_note="Only triggered for manuscripts >= 350 words.",
            )

    # 6D. Reproducibility & ethics statements (strictly false-positive-guarded)
    has_data_code = bool(inv.get("data_availability") or inv.get("code_availability"))
    if has_data_code:
        hit = (inv.get("data_availability") or inv.get("code_availability"))[0]
        add_strength(
            "academic_norms",
            "Data and/or code availability statement is explicitly provided for reproducibility.",
            hit["locator"], hit["snippet"],
        )
    elif manuscript_type == "empirical_experimental":
        end_loc = primary_paras[-1]["locator"] if primary_paras else "S01|p.1"
        add_defect(
            "academic_norms", "norm_compliance", "minor", "MISSING_DATA_CODE_AVAILABILITY",
            "Data and code availability statement not found [NOT_REPORTED]",
            "Empirical manuscript does not state whether data or analysis code are available or explain access restrictions.",
            end_loc, "[NOT_REPORTED] No Data Availability or Code Availability statement detected.",
            "Add a Data and Code Availability statement specifying repository URLs or explaining controlled-access constraints.",
            fp_note="Triggered only for empirical_experimental manuscripts.",
        )

    if has_human_animal:
        if inv.get("ethics_irb"):
            hit = inv["ethics_irb"][0]
            add_strength(
                "academic_norms",
                "Ethics approval / informed consent statement is provided for human/animal study.",
                hit["locator"], hit["snippet"],
            )
        else:
            m_loc = next((p["locator"] for p in primary_paras if p["section_role"] == "methods"), primary_paras[0]["locator"] if primary_paras else "S01|p.1")
            add_defect(
                "academic_norms", "norm_compliance", "major", "MISSING_ETHICS_STATEMENT",
                "Human/animal study indicators present without Ethics/IRB statement [NOT_REPORTED]",
                "The manuscript references human/clinical/animal subjects without reporting ethics committee approval, IRB protocol, or informed consent.",
                m_loc, "[NOT_REPORTED] Human/animal subject terminology detected but no ethics/IRB disclosure found.",
                "Add ethics committee/IRB approval identifier and informed consent details (or explain exemption).",
                fp_note="Triggered strictly because human/clinical/animal subject keywords were detected.",
            )
    elif inv.get("ethics_irb"):
        hit = inv["ethics_irb"][0]
        add_strength("academic_norms", "Ethics/broader-impact statement is included.", hit["locator"], hit["snippet"])

    # =========================================================================
    # FACET SUMMARY & CALIBRATED PRELIMINARY ASSESSMENT
    # =========================================================================
    facet_summary: Dict[str, Dict[str, Any]] = {}
    for f in CANONICAL_FACETS:
        f_defects = [d for d in defects if d["facet"] == f]
        f_strengths = [s for s in strengths if s["facet"] == f]
        f_gaps = [g for g in gaps if g["facet"] == f]
        maj = sum(1 for d in f_defects if d["severity"] in ("critical", "major"))
        mnr = sum(1 for d in f_defects if d["severity"] == "minor")
        adv = sum(1 for d in f_defects if d["severity"] == "advisory")
        if maj > 0 or mnr > 0:
            st = "issues_found"
        elif f_gaps and not f_strengths:
            st = "needs_review"
        elif f in ("methodology_design", "statistical_reporting") and manuscript_type != "empirical_experimental" and not f_strengths:
            st = "needs_review"
        else:
            st = "passed"
        facet_summary[f] = {
            "status": st,
            "checks_executed": facet_checks[f],
            "strengths_count": len(f_strengths),
            "major_count": maj,
            "minor_count": mnr,
            "advisory_count": adv,
            "gaps_count": len(f_gaps),
        }

    total_major = sum(1 for d in defects if d["severity"] in ("critical", "major"))
    total_minor = sum(1 for d in defects if d["severity"] == "minor")
    total_adv = sum(1 for d in defects if d["severity"] == "advisory")

    if any(s.get("read_status") in ("failed", "unreadable") for s in primary_sources):
        overall_band = "blocked_unreadable_source"
        rationale = "Primary source could not be reliably extracted; manual visual/OCR inspection required before assessment."
    elif total_major >= 3:
        overall_band = "major_revision_or_reject_pending_semantic_review"
        rationale = f"Detected {total_major} major and {total_minor} minor verified deterministic defect(s) requiring substantive correction."
    elif total_major >= 1:
        overall_band = "major_revision_recommended"
        rationale = f"Detected {total_major} major and {total_minor} minor verified deterministic defect(s) alongside {len(strengths)} verified strength(s)."
    elif total_minor >= 3:
        overall_band = "minor_revision_recommended"
        rationale = f"Zero major deterministic defects found; {total_minor} minor reporting/norm issue(s) and {len(strengths)} verified strength(s) identified."
    elif total_minor >= 1:
        overall_band = "minor_revision_or_accept_with_minor_edits"
        rationale = f"Zero major deterministic defects found; only {total_minor} minor issue(s) alongside {len(strengths)} verified strength(s)."
    else:
        overall_band = "sound_no_deterministic_defects_detected"
        rationale = f"Zero deterministic defects detected across all checked facets ({len(strengths)} verified strength(s), {len(gaps)} honest verification gap(s)). Complete semantic review before final decision."

    return {
        "audit_version": AUDIT_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": case_id,
        "manuscript_type": manuscript_type,
        "human_or_animal_subjects_detected": has_human_animal,
        "proposed_method_names_detected": sorted(proposed_names),
        "rubric_loaded": rubric.get("rubric_version") if isinstance(rubric, dict) else None,
        "facet_summary": facet_summary,
        "verified_strengths": strengths,
        "verified_defects": defects,
        "verification_gaps": gaps,
        "numeric_reconciliation": reconciliation,
        "reference_integrity": {
            "defined_tables": sorted(def_tables),
            "referenced_tables": sorted(ref_t_nums),
            "defined_figures": sorted(def_figs),
            "referenced_figures": sorted(ref_f_nums),
            "defined_equations": sorted(def_eqs),
            "in_text_citation_count": len(in_text_cites),
            "reference_entry_count": len(ref_entries),
            "bib_entry_count": len(bib_entries),
        },
        "parse_health": {
            "source_statuses": {s["source_id"]: s["read_status"] for s in sources},
            "warning_count": len(parse_warnings),
            "warnings": parse_warnings,
        },
        "calibrated_preliminary_assessment": {
            "overall_band": overall_band,
            "major_defect_count": total_major,
            "minor_defect_count": total_minor,
            "advisory_count": total_adv,
            "verified_strength_count": len(strengths),
            "verification_gap_count": len(gaps),
            "rationale": rationale,
        },
    }


def render_audit_markdown(audit: Dict[str, Any]) -> str:
    """Render concise Markdown summary of deterministic audit findings."""
    lines = [
        f"# Deterministic Consistency & Quality Audit — `{audit['case_id']}`",
        "",
        f"- **Manuscript type**: `{audit['manuscript_type']}` | **Human/animal subjects**: `{audit['human_or_animal_subjects_detected']}`",
        f"- **Preliminary assessment**: `{audit['calibrated_preliminary_assessment']['overall_band']}`",
        f"- **Summary**: {audit['calibrated_preliminary_assessment']['rationale']}",
        "",
        "## Facet Coverage Summary",
        "",
        "| Facet | Status | Strengths | Major | Minor | Gaps |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for f, info in audit["facet_summary"].items():
        lines.append(
            f"| `{f}` | `{info['status']}` | {info['strengths_count']} | {info['major_count']} | {info['minor_count']} | {info['gaps_count']} |"
        )

    lines.extend(["", "## Verified Strengths", ""])
    if audit["verified_strengths"]:
        for s in audit["verified_strengths"]:
            lines.append(f"- **{s['id']}** (`{s['facet']}`) [{s['evidence_locator']}]: {s['summary']}")
    else:
        lines.append("- None recorded deterministically yet.")

    lines.extend(["", "## Verified Deterministic Defects", ""])
    if audit["verified_defects"]:
        for d in audit["verified_defects"]:
            lines.append(
                f"- **{d['id']}** [{d['severity'].upper()} | `{d['issue_type']}` | `{d['facet']}`] **{d['title']}**\n"
                f"  - Locator: `{d['evidence_locator']}`\n"
                f"  - Quote: `\"{d['verbatim_quote']}\"`\n"
                f"  - Fix: {d['actionable_fix']}"
            )
    else:
        lines.append("- None detected deterministically (zero fabricated defects).")

    lines.extend(["", "## Honest Verification Gaps / Needs Review", ""])
    if audit["verification_gaps"]:
        for g in audit["verification_gaps"]:
            lines.append(f"- **{g['id']}** {g['status_tag']} (`{g['facet']}`): {g['reason']} -> *{g['recommended_manual_check']}*")
    else:
        lines.append("- None.")

    return "\n".join(lines) + "\n"


def build_early_checkpoint(audit: Dict[str, Any], index: Dict[str, Any], brief: Dict[str, Any]) -> Dict[str, Any]:
    """Emit an honest status='partial' result.json checkpoint honoring case.json output_contract."""
    payload: Dict[str, Any] = {
        "case_id": audit["case_id"],
        "status": "partial",
        "overall_assessment": audit["calibrated_preliminary_assessment"],
        "facet_coverage": audit["facet_summary"],
        "verified_strengths": audit["verified_strengths"],
        "findings": audit["verified_defects"],
        "verification_gaps": audit["verification_gaps"],
        "sources": [
            {
                "source_id": s["source_id"],
                "rel_path": s["rel_path"],
                "sha256": s["sha256"],
                "read_status": s["read_status"],
                "page_count": s["page_count"],
            }
            for s in index.get("sources", [])
        ],
        "uncertainty": [
            "Early deterministic checkpoint generated prior to full semantic peer review; subjective methodological depth, novelty positioning, and deep logic trace still in progress."
        ] + [f"{g['status_tag']} {g['reason']}" for g in audit["verification_gaps"]],
        "change_records": [
            {
                "stage": "automated_consistency_audit",
                "timestamp_utc": audit["generated_at_utc"],
                "note": "Initial contract-valid partial checkpoint written from deterministic audit.",
            }
        ],
    }

    # Ensure every key required by case.json output_contract is populated honestly
    for field in brief.get("required_output_fields", []):
        if field in payload:
            continue
        low = field.lower()
        if any(k in low for k in ("issue", "finding", "defect", "comment", "problem")):
            payload[field] = audit["verified_defects"]
        elif any(k in low for k in ("strength", "merit")):
            payload[field] = audit["verified_strengths"]
        elif any(k in low for k in ("gap", "uncheck", "review", "uncertaint", "limit")):
            payload[field] = audit["verification_gaps"]
        elif any(k in low for k in ("facet", "checklist", "coverage")):
            payload[field] = audit["facet_summary"]
        elif any(k in low for k in ("summary", "verdict", "decision", "assessment", "report")):
            payload[field] = audit["calibrated_preliminary_assessment"]
        else:
            payload[field] = "[PENDING_SEMANTIC_REVIEW]"
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="Run deterministic manuscript consistency and quality audit.")
    ap.add_argument("--index", default="/app/work/paper_index.json", help="Path to paper_index.json.")
    ap.add_argument("--brief", default="/app/work/case_brief.json", help="Path to case_brief.json.")
    ap.add_argument("--rubric", default=None, help="Optional path to resources/peer_review_rubric.json.")
    ap.add_argument("--out-json", default="/app/work/consistency_audit.json", help="Output audit JSON path.")
    ap.add_argument("--out-md", default="/app/work/consistency_audit.md", help="Output audit Markdown path.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to emit honest partial /app/output/result.json checkpoint.")
    args = ap.parse_args()

    index_path = Path(args.index)
    brief_path = Path(args.brief)
    if not index_path.is_file() or not brief_path.is_file():
        print("ERROR: --index and --brief files must exist.", file=sys.stderr)
        return 1

    index = load_json(index_path)
    brief = load_json(brief_path)
    rubric = load_json(Path(args.rubric)) if args.rubric and Path(args.rubric).is_file() else None

    audit = run_audit(index, brief, rubric=rubric)
    write_json_lf(Path(args.out_json), audit)
    if args.out_md:
        write_text_lf(Path(args.out_md), render_audit_markdown(audit))
    if args.init_checkpoint:
        ckpt = build_early_checkpoint(audit, index, brief)
        write_json_lf(Path(args.init_checkpoint), ckpt)

    cpa = audit["calibrated_preliminary_assessment"]
    print(
        f"[OK] Audit complete for {audit['case_id']} | type={audit['manuscript_type']} | "
        f"strengths={cpa['verified_strength_count']} | major={cpa['major_defect_count']} | "
        f"minor={cpa['minor_defect_count']} | gaps={cpa['verification_gap_count']} | "
        f"band={cpa['overall_band']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
