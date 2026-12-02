#!/usr/bin/env python3
"""Script 2: Deterministic argumentation, cross-section consistency, and inferential-chain auditor.

Reads <work_dir>/argument_index.json and <work_dir>/case_brief.json produced by Script 1,
executes deterministic logic-chain audits across all 6 review dimensions and 5 core directions,
applies false-positive guardrails (protecting cited third-party views, intentional controls,
and declared hypotheticals), calibrates 3-axis explainable severity, generates sentence-level
actionable revisions, verifies intact sound chains (zero-planted-defect discipline), and
optionally writes an early schema-compliant checkpoint to /app/output/result.json.
"""

import argparse
import datetime
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Set, Tuple


SCHEMA_VERSION = "1.0.0"

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "as", "is", "are", "was", "were", "be", "been", "being", "that", "this", "these", "those", "it",
    "its", "we", "our", "us", "they", "their", "them", "he", "she", "his", "her", "which", "who",
    "whom", "whose", "what", "where", "when", "why", "how", "whether", "if", "then", "than", "into",
    "onto", "upon", "about", "above", "below", "between", "through", "during", "before", "after",
    "under", "over", "can", "could", "may", "might", "must", "shall", "should", "will", "would",
    "do", "does", "did", "done", "has", "have", "had", "not", "no", "nor", "only", "also", "very",
    "more", "most", "less", "least", "such", "each", "both", "all", "any", "some", "many", "much",
    "paper", "study", "work", "method", "approach", "model", "system", "framework", "results",
    "result", "show", "shows", "shown", "demonstrate", "demonstrates", "propose", "proposed",
    "present", "presents", "evaluate", "evaluated", "using", "used", "based", "data", "experiments",
    "experiment", "section", "table", "figure", "first", "second", "third", "finally", "main",
    "key", "new", "novel", "different", "various", "across", "within", "among", "however", "thus",
    "therefore", "furthermore", "moreover", "well", "while", "although", "because", "since",
    "investigate", "examine", "explore", "answer", "address", "research", "question", "contribution",
    "contributions", "finding", "findings", "conclusion", "conclusions", "analysis",
}

LOWER_IS_BETTER_RE = re.compile(
    r"\b(?:runtime|latency|time|inference\s+time|training\s+time|delay|cost|overhead|memory|ram|vram|"
    r"flops|gflops|mflops|params|parameters|error|err|loss|mae|mse|rmse|mape|perplexity|ppl|wer|cer|"
    r"energy|power|watts|joules)\b|(?:耗时|延迟|时间|开销|内存|显存|误差|损失|能耗)",
    re.I,
)

HIGHER_IS_BETTER_RE = re.compile(
    r"\b(?:accuracy|acc|precision|recall|f1|auc|auroc|auprc|map|mAP|iou|miou|bleu|rouge|meteor|"
    r"psnr|ssim|throughput|fps|qps|speedup|efficiency|score|r2|r\^2|spearman|pearson)\b|"
    r"(?:准确率|精确率|召回率|精度|吞吐量|效率|得分)",
    re.I,
)

EFFICIENCY_CLAIM_RE = re.compile(
    r"\b(?:superior\s+efficiency|more\s+efficient|higher\s+efficiency|faster|quicker|speedup|"
    r"reduces?\s+(?:runtime|latency|inference\s+time|computational\s+cost|overhead|memory)|"
    r"lower\s+(?:runtime|latency|cost|overhead|memory)|computationally\s+(?:cheaper|lighter|faster)|"
    r"lightweight\s+and\s+fast)\b|"
    r"(?:更高效|效率更优|显著更快|降低(?:耗时|延迟|计算开销|内存)|推理更快)",
    re.I,
)

ZERO_DEGRADATION_CLAIM_RE = re.compile(
    r"\b(?:zero\s+(?:accuracy\s+)?(?:degradation|loss|drop)|no\s+(?:accuracy\s+|performance\s+)?(?:degradation|loss|drop)|"
    r"without\s+(?:any\s+)?(?:accuracy\s+|performance\s+)?(?:degradation|loss|drop)|"
    r"preserves?\s+full\s+accuracy|lossless\s+compression|no\s+drop\s+in\s+(?:accuracy|f1|performance))\b|"
    r"(?:零(?:精度)?(?:退化|损失|下降)|无任何(?:性能|精度)(?:下降|损失)|不损失精度)",
    re.I,
)

OUTPERFORMS_ALL_CLAIM_RE = re.compile(
    r"\b(?:outperforms?\s+all\s+(?:baselines?|competitors?|methods?|prior\s+methods?)|"
    r"superior\s+to\s+all\s+(?:baselines?|methods?)\s+(?:across|on)\s+(?:all|every)|"
    r"strictly\s+(?:outperforms?|dominates?|beats?)\s+(?:all|every)|"
    r"best\s+performance\s+across\s+all\s+(?:metrics|benchmarks|datasets|tasks))\b|"
    r"(?:全面优于所有基线|在所有(?:指标|数据集|基准)上均优于|所有指标全面领先)",
    re.I,
)

CONFOUNDER_DISCUSSION_RE = re.compile(
    r"\b(?:confound(?:er|ers|ing|ed)?|alternative\s+explanations?|competing\s+(?:hypotheses|explanations?|mechanisms?)|"
    r"reverse\s+caus(?:ality|ation)|selection\s+bias|unmeasured\s+(?:variables?|factors?|confounders?)|"
    r"omitted\s+variable|spurious\s+correlation|residual\s+confounding|cannot\s+rule\s+out)\b|"
    r"(?:混杂因素|混杂变量|替代解释|竞争假设|反向因果|选择偏倚|未测量变量|伪相关|无法排除)",
    re.I,
)

EXCLUSIVITY_CLAIM_RE = re.compile(
    r"\b(?:solely\s+(?:due\s+to|caused\s+by|driven\s+by|explained\s+by)|"
    r"the\s+only\s+(?:explanation|cause|reason|driver)|"
    r"exclusively\s+(?:driven|caused|explained)\s+by|"
    r"rules?\s+out\s+all\s+other\s+explanations?)\b|"
    r"(?:唯一(?:原因|解释|驱动因素)|完全由.*导致|排除了所有其他解释)",
    re.I,
)

UNCONDITIONAL_CLAIM_RE = re.compile(
    r"\b(?:unconditionally|without\s+(?:any\s+)?assumptions?|for\s+any\s+(?:distribution|noise|objective|function|setting)|"
    r"regardless\s+of\s+(?:the\s+)?(?:noise|distribution|convexity|linearity|stationarity)|"
    r"always\s+(?:converges?|holds?|guarantees?|optimal)|universally\s+(?:valid|holds?|optimal|guarantees?)|"
    r"in\s+all\s+(?:regimes|settings|conditions|scenarios))\b|"
    r"(?:无条件(?:成立|收敛|最优)|无需任何假设|对任意(?:分布|噪声|目标)均成立|普遍成立)",
    re.I,
)

PROOF_DELIVERABLE_RE = re.compile(r"\b(?:proof|prove|theorem|lemma|convergence\s+bound|theoretical\s+guarantee|formal\s+guarantee)\b|(?:理论证明|收敛性证明|定理证明|理论界)", re.I)
ABLATION_DELIVERABLE_RE = re.compile(r"\b(?:ablation\s+study|ablation\s+experiments?|ablation\s+analysis)\b|(?:消融实验|消融分析)", re.I)
BENCHMARK_DELIVERABLE_RE = re.compile(r"\b(?:release\s+(?:a|an|our)\s+(?:dataset|benchmark|corpus)|new\s+benchmark|open-source\s+(?:dataset|benchmark))\b|(?:发布.*数据集|构建.*基准)", re.I)

DEFERRED_FUTURE_RE = re.compile(
    r"\b(?:deferred\s+to\s+future\s+work|left\s+(?:for|to)\s+future\s+work|beyond\s+the\s+scope|"
    r"we\s+do\s+not\s+evaluate|not\s+investigated\s+here|remains?\s+open\s+for\s+future)\b|"
    r"(?:留待未来工作|将在后续工作中|超出本文范围|暂未验证)",
    re.I,
)


def content_tokens(text: str) -> Set[str]:
    en = re.findall(r"[a-zA-Z][a-zA-Z0-9_\-]{2,}", text.lower())
    zh = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    toks: Set[str] = set()
    for w in en:
        if w not in STOPWORDS and not w.isdigit():
            # Simple stemming for plurals / -ing / -ed
            base = re.sub(r"(?:ies)$", "y", w)
            base = re.sub(r"(?:ing|ed|es|s)$", "", base) if len(base) > 5 else base
            toks.add(base)
            toks.add(w)
    for seg in zh:
        toks.add(seg)
        # Add bigrams for Chinese phrases
        if len(seg) > 2:
            for i in range(len(seg) - 1):
                toks.add(seg[i:i + 2])
    return toks


def token_overlap(a: str, b: str) -> Tuple[int, float, List[str]]:
    ta = content_tokens(a)
    tb = content_tokens(b)
    if not ta or not tb:
        return 0, 0.0, []
    inter = sorted(ta & tb)
    # Use coverage of shorter side so concise RQ matches longer result sentence
    denom = max(min(len(ta), len(tb)), 1)
    return len(inter), len(inter) / denom, inter[:12]


def format_locator_short(loc: Dict[str, Any]) -> str:
    if not loc:
        return "[NOT_REPORTED]"
    parts = [loc.get("source_id", "?")]
    if loc.get("section_id"):
        parts.append(loc["section_id"])
    if loc.get("page") is not None:
        parts.append(f"p.{loc['page']}")
    if loc.get("sentence_id"):
        parts.append(loc["sentence_id"])
    elif loc.get("table_id"):
        parts.append(loc["table_id"])
    elif loc.get("figure_id"):
        parts.append(loc["figure_id"])
    if loc.get("line_start") is not None:
        ls = loc["line_start"]
        le = loc.get("line_end", ls)
        parts.append(f"L{ls}" if ls == le else f"L{ls}-{le}")
    return ":".join(parts)


def make_severity_rationale(affects_main: bool, main_why: str, remediability: str, rem_why: str,
                            affects_validity: bool, val_why: str) -> Dict[str, Any]:
    return {
        "affects_main_conclusion": {"value": affects_main, "explanation": main_why},
        "remediability": {"category": remediability, "explanation": rem_why},
        "affects_reproducibility_or_validity": {"value": affects_validity, "explanation": val_why},
    }


def parse_sample_n(text: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    for m in re.finditer(r"(?:total\s+of\s+)?\b[Nn]\s*=\s*(\d[\d,]*)\b|(\d[\d,]*)\s+(?:participants|patients|subjects|samples|records|hospitals|cases)\b", text):
        raw = m.group(1) or m.group(2)
        if not raw:
            continue
        val = int(raw.replace(",", ""))
        # Ignore small numbers that are likely folds/epochs unless N=
        if m.group(2) and val < 10:
            continue
        ctx = text[max(0, m.start() - 35):min(len(text), m.end() + 35)].lower()
        # Skip explicitly labeled subgroups / train-test splits / controls
        if re.search(r"\b(?:train|training|val|validation|test|testing|fold|subgroup|subset|control|placebo|treated|arm|group\s+[ab12]|per\s+class|each)\b", ctx):
            continue
        out.append((val, m.group(0)))
    return out


def extract_percent_values(text: str) -> List[Tuple[float, str]]:
    vals: List[Tuple[float, str]] = []
    for m in re.finditer(r"([\-\+]?\d+(?:\.\d+)?)\s*%", text):
        try:
            vals.append((float(m.group(1)), m.group(0)))
        except ValueError:
            pass
    return vals


def audit_logic_chains(arg_index: Dict[str, Any], case_brief: Dict[str, Any]) -> Dict[str, Any]:
    sentences: List[Dict[str, Any]] = arg_index.get("sentences", [])
    tables: List[Dict[str, Any]] = arg_index.get("tables", [])
    figures: List[Dict[str, Any]] = arg_index.get("figures", [])
    sections: List[Dict[str, Any]] = arg_index.get("sections", [])
    coverage: Dict[str, Any] = arg_index.get("coverage", {})
    spine: Dict[str, List[Dict[str, Any]]] = arg_index.get("argument_spine", {})

    rqs = spine.get("research_questions", [])
    hyps = spine.get("hypotheses", [])
    method_assumptions = spine.get("method_assumptions", [])
    evidence_items = spine.get("evidence_items", [])
    findings = spine.get("findings", [])
    conclusions = spine.get("conclusions", [])
    contributions = spine.get("contributions", [])
    limitations = spine.get("limitations", [])
    discourse_markers = spine.get("discourse_markers", [])

    issues: List[Dict[str, Any]] = []
    verified_chains: List[Dict[str, Any]] = []
    suppressed_fp: List[Dict[str, Any]] = []
    needs_review_items: List[Dict[str, Any]] = []
    unchecked_items: List[Dict[str, Any]] = []
    argument_map: List[Dict[str, Any]] = []

    issue_counter = 0

    def add_issue(
        issue_type: str,
        review_dimension: str,
        issue_category: str,
        severity: str,
        premise_text: str,
        premise_loc: Dict[str, Any],
        claim_text: str,
        claim_loc: Dict[str, Any],
        gap_mechanism: str,
        severity_rationale: Dict[str, Any],
        revision_suggestion: str,
        action_type: str,
        verification_status: str = "confirmed_from_text",
        extra: Optional[Dict[str, Any]] = None,
        dedup_tag: str = "",
    ) -> None:
        nonlocal issue_counter
        # Deduplicate identical (issue_type, dedup_tag, claim sentence_id)
        claim_sid = (claim_loc or {}).get("sentence_id") or (claim_loc or {}).get("table_id") or ""
        for ex in issues:
            ex_sid = (ex.get("conclusion_or_claim", {}).get("locator") or {}).get("sentence_id") or ""
            if ex["issue_type"] == issue_type and ex.get("_dedup_tag", "") == dedup_tag and claim_sid and ex_sid == claim_sid:
                return
        issue_counter += 1
        rec: Dict[str, Any] = {
            "issue_id": f"ISS-{issue_counter:03d}",
            "issue_type": issue_type,
            "review_dimension": review_dimension,
            "issue_category": issue_category,
            "severity": severity,
            "verification_status": verification_status,
            "premise": {"text": premise_text, "locator": premise_loc, "locator_short": format_locator_short(premise_loc)},
            "conclusion_or_claim": {"text": claim_text, "locator": claim_loc, "locator_short": format_locator_short(claim_loc)},
            "gap_mechanism": gap_mechanism,
            "severity_rationale": severity_rationale,
            "action_type": action_type,
            "revision_suggestion": revision_suggestion,
            "_dedup_tag": dedup_tag,
        }
        if extra:
            rec.update(extra)
        issues.append(rec)

    # Record protected non-author contexts (anti-false-positive transparency log)
    for s in sentences:
        attr = s["attribution"]
        if attr in ("hypothetical_assumption", "intentional_control") or (
            attr == "cited_other" and (s["has_causal_strong"] or s["has_universal_strong"] or s["has_comparative_directional"] or s["numeric_mentions"] or s["citations"])
        ):
            suppressed_fp.append({
                "sentence_id": s["sentence_id"],
                "locator": s["locator"],
                "locator_short": format_locator_short(s["locator"]),
                "attribution": attr,
                "excerpt": s["text"][:180],
                "reason": f"Protected as '{attr}'; excluded from author self-contradiction and overclaiming checks.",
            })
    for tbl in tables:
        for row in tbl.get("rows", []):
            if row.get("row_role") == "intentional_control":
                suppressed_fp.append({
                    "table_id": tbl["table_id"],
                    "locator": tbl["locator"],
                    "locator_short": format_locator_short(tbl["locator"]),
                    "attribution": "intentional_control",
                    "excerpt": f"{tbl['label']} row '{row['row_label']}': {row['cells']}",
                    "reason": "Protected intentional control/ablation table row; excluded from main-method performance contradiction checks.",
                })

    # Helper pools
    body_results_sents = [s for s in sentences if s["locator"]["canonical_section"] in ("results", "experiments")]
    body_methods_sents = [s for s in sentences if s["locator"]["canonical_section"] in ("methods", "experiments")]
    body_non_intro_sents = [s for s in sentences if s["locator"]["canonical_section"] in ("methods", "experiments", "results", "discussion", "appendix")]
    all_body_text = "\n".join(s["text"] for s in body_non_intro_sents)
    all_tables_text = "\n".join(
        f"{t['label']} {t['caption']} {' '.join(t['headers'])} " +
        " ".join(r["row_label"] for r in t["rows"])
        for t in tables
    )
    results_and_tables_corpus = body_results_sents + [
        {"text": f"{t['label']}: {t['caption']} {' '.join(t['headers'])} " + " ".join(r['row_label'] for r in t['rows']),
         "locator": t["locator"], "sentence_id": t["table_id"], "attribution": "author_claim"}
        for t in tables
    ]
    limitations_text = "\n".join(l["text"] for l in limitations)

    # =========================================================================
    # MODULE A: RQ & Contribution -> Method -> Evidence -> Conclusion Alignment
    # =========================================================================
    # Build default fallback locator for Results section (if Results section exists)
    results_sec_loc: Dict[str, Any] = {}
    for sc in sections:
        if sc["canonical_section"] in ("results", "experiments"):
            results_sec_loc = {
                "source_id": sc["source_id"],
                "section_id": sc["section_id"],
                "section_title": sc["title"],
                "canonical_section": sc["canonical_section"],
                "page": sc["page_start"],
                "line_start": sc["line_start"],
                "line_end": sc["line_end"],
            }
            if body_results_sents:
                results_sec_loc["sentence_id"] = body_results_sents[0]["sentence_id"]
            break

    # A1. Check Research Questions
    for rq in rqs:
        rq_lbl = rq.get("explicit_label", "")
        rq_txt = rq["text"]
        rq_toks = content_tokens(rq_txt)
        # Strip explicit RQ label itself from overlap tokens
        rq_core_text = re.sub(r"\b(?:RQ|Q)\s*\d+\b", "", rq_txt, flags=re.I)

        # Match in Methods
        best_meth = None
        best_meth_score = 0.0
        for ms in body_methods_sents:
            if rq_lbl and re.search(rf"\b{re.escape(rq_lbl)}\b", ms["text"], re.I):
                best_meth, best_meth_score = ms, 1.0
                break
            cnt, ratio, _ = token_overlap(rq_core_text, ms["text"])
            if cnt >= 2 and ratio > best_meth_score:
                best_meth, best_meth_score = ms, ratio

        # Match in Results / Tables
        best_ev = None
        best_ev_score = 0.0
        explicit_lbl_hit = False
        for ev in results_and_tables_corpus:
            if rq_lbl and re.search(rf"\b{re.escape(rq_lbl)}\b", ev["text"], re.I):
                best_ev, best_ev_score, explicit_lbl_hit = ev, 1.0, True
                break
            cnt, ratio, _ = token_overlap(rq_core_text, ev["text"])
            if cnt >= 2 and ratio >= 0.30 and ratio > best_ev_score:
                best_ev, best_ev_score = ev, ratio

        # Also check if combined across all results sentences, key distinguishing tokens appear
        if not explicit_lbl_hit and best_ev_score < 0.45:
            # Find RQ-specific tokens not shared by OTHER RQs (disambiguates RQ1 vs RQ2!)
            other_rq_toks: Set[str] = set()
            for orq in rqs:
                if orq["node_id"] != rq["node_id"]:
                    other_rq_toks |= content_tokens(re.sub(r"\b(?:RQ|Q)\s*\d+\b", "", orq["text"], flags=re.I))
            unique_rq_toks = content_tokens(rq_core_text) - other_rq_toks
            res_corpus_toks = content_tokens(" ".join(x["text"] for x in results_and_tables_corpus))
            if unique_rq_toks:
                unique_hit_ratio = len(unique_rq_toks & res_corpus_toks) / len(unique_rq_toks)
                if unique_hit_ratio < 0.25:
                    best_ev = None
                    best_ev_score = 0.0

        # Match in Conclusions
        best_clm = None
        best_clm_score = 0.0
        for clm in conclusions:
            if rq_lbl and re.search(rf"\b{re.escape(rq_lbl)}\b", clm["text"], re.I):
                best_clm, best_clm_score = clm, 1.0
                break
            cnt, ratio, _ = token_overlap(rq_core_text, clm["text"])
            if cnt >= 2 and ratio >= 0.28 and ratio > best_clm_score:
                best_clm, best_clm_score = clm, ratio

        # Check if explicitly deferred in Limitations
        is_deferred = False
        for lim in limitations:
            cnt, ratio, _ = token_overlap(rq_core_text, lim["text"])
            if (rq_lbl and re.search(rf"\b{re.escape(rq_lbl)}\b", lim["text"], re.I)) or (cnt >= 2 and DEFERRED_FUTURE_RE.search(lim["text"])):
                is_deferred = True
                break

        if best_ev is None and not is_deferred and body_results_sents:
            status_align = "gap"
            anchor_loc = results_sec_loc or rq["locator"]
            anchor_txt = body_results_sents[0]["text"] if body_results_sents else rq_txt
            add_issue(
                issue_type="unanswered_research_question",
                review_dimension="academic_norms",
                issue_category="normative_issue",
                severity="major",
                premise_text=rq_txt,
                premise_loc=rq["locator"],
                claim_text=anchor_txt,
                claim_loc=anchor_loc,
                gap_mechanism=(
                    f"Research question {rq_lbl} ({format_locator_short(rq['locator'])}) is explicitly posed in the "
                    f"{rq['locator']['canonical_section']}, but no corresponding empirical evaluation, table, or finding "
                    f"addressing its core terms appears in Results/Experiments, nor is it transparently deferred in Limitations."
                ),
                severity_rationale=make_severity_rationale(
                    True, f"Leaves promised research objective {rq_lbl} undelivered, breaking the Introduction-to-Results contract.",
                    "add_evidence_or_analysis", "Requires either adding the missing experiment/analysis in Results or explicitly removing/narrowing the promised RQ in Introduction.",
                    True, "Incomplete evaluation of stated research questions undermines claim completeness and reproducibility of the stated scope."
                ),
                revision_suggestion=(
                    f"Either (a) add a dedicated subsection/table in Results addressing {rq_lbl} (and cite it explicitly), "
                    f"or (b) revise {format_locator_short(rq['locator'])} to remove/narrow {rq_lbl} and move it to Limitations as future work."
                ),
                action_type="deliver_promised_analysis",
            )
        else:
            status_align = "deferred_transparently" if is_deferred and best_ev is None else "intact"
            if status_align == "intact":
                verified_chains.append({
                    "chain_type": "rq_to_evidence_alignment",
                    "node_id": rq["node_id"],
                    "label": rq_lbl,
                    "rq_locator": format_locator_short(rq["locator"]),
                    "method_locator": format_locator_short(best_meth["locator"]) if best_meth else "[IMPLICIT_IN_BODY]",
                    "evidence_locator": format_locator_short(best_ev["locator"]) if best_ev else "[NOT_REPORTED]",
                    "conclusion_locator": format_locator_short(best_clm["locator"]) if best_clm else "[NOT_REPORTED]",
                    "summary": f"{rq_lbl} posed at {format_locator_short(rq['locator'])} is supported by evidence at {format_locator_short(best_ev['locator'])}.",
                })

        argument_map.append({
            "node_id": rq["node_id"],
            "node_type": "RQ",
            "label": rq_lbl,
            "locator": rq["locator"],
            "locator_short": format_locator_short(rq["locator"]),
            "verbatim": rq_txt,
            "linked_method": format_locator_short(best_meth["locator"]) if best_meth else "[NOT_REPORTED]",
            "linked_evidence": format_locator_short(best_ev["locator"]) if best_ev else "[NOT_REPORTED]",
            "linked_conclusion": format_locator_short(best_clm["locator"]) if best_clm else "[NOT_REPORTED]",
            "alignment_status": status_align,
        })

    # A2. Check Orphaned Contributions
    body_plus_tables = all_body_text + "\n" + all_tables_text
    for ctb in contributions:
        ctb_txt = ctb["text"]
        # Skip meta lead-in sentence like "Our main contributions are as follows:" if it has no substantive claim
        if re.search(r"(?:as\s+follows|summarized\s+as\s+follows|如下)\s*[:：]?\s*$", ctb_txt, re.I) and len(ctb_txt.split()) <= 14:
            continue

        orphan_reasons: List[str] = []
        # Deliverable-specific structural checks
        if PROOF_DELIVERABLE_RE.search(ctb_txt):
            if not re.search(r"\b(?:theorem|lemma|proposition|corollary|proof|bound|q\.e\.d\.|converg(?:es|ence)\s+(?:at\s+rate|rate|bound))\b|(?:定理|引理|证明如下|收敛界)", body_plus_tables, re.I):
                orphan_reasons.append("claims a formal proof / theoretical guarantee, but no Theorem, Lemma, Proof, or theoretical bound appears in the body or appendix")
        if ABLATION_DELIVERABLE_RE.search(ctb_txt):
            if not re.search(r"\b(?:ablation|w/o|without\s+(?:the\s+)?[a-zA-Z]+)\b|(?:消融)", body_plus_tables, re.I):
                orphan_reasons.append("claims an ablation study, but no ablation experiment or component-removal comparison appears in Results/Tables")
        if BENCHMARK_DELIVERABLE_RE.search(ctb_txt):
            if not re.search(r"\b(?:dataset\s+statistics|annotation|released\s+at|github|huggingface|benchmark\s+consists|splits?)\b|(?:数据集统计|标注流程|开源发布)", body_plus_tables, re.I):
                orphan_reasons.append("claims a new benchmark/dataset release, but no dataset construction, statistics, or release details appear in the body")

        # General content overlap against body (excluding generic intro tokens)
        other_ctb_toks: Set[str] = set()
        for octb in contributions:
            if octb["node_id"] != ctb["node_id"]:
                other_ctb_toks |= content_tokens(octb["text"])
        ctb_toks = content_tokens(ctb_txt)
        unique_ctb_toks = ctb_toks - other_ctb_toks
        target_toks = unique_ctb_toks if len(unique_ctb_toks) >= 2 else ctb_toks
        body_toks = content_tokens(body_plus_tables)
        hit_ratio = (len(target_toks & body_toks) / max(len(target_toks), 1)) if target_toks else 1.0

        if not orphan_reasons and target_toks and hit_ratio < 0.25 and body_non_intro_sents:
            missing_terms = sorted(target_toks - body_toks)[:6]
            orphan_reasons.append(f"key contribution terms ({', '.join(missing_terms)}) are not backed by any Methods, Experiments, Results, or Table content")

        if orphan_reasons and body_non_intro_sents:
            anchor_loc = results_sec_loc or body_non_intro_sents[0]["locator"]
            anchor_txt = body_results_sents[0]["text"] if body_results_sents else body_non_intro_sents[0]["text"]
            add_issue(
                issue_type="orphaned_contribution",
                review_dimension="academic_norms",
                issue_category="normative_issue",
                severity="major",
                premise_text=ctb_txt,
                premise_loc=ctb["locator"],
                claim_text=anchor_txt,
                claim_loc=anchor_loc,
                gap_mechanism=(
                    f"Contribution {ctb['node_id']} claimed at {format_locator_short(ctb['locator'])} is orphaned: "
                    + "; ".join(orphan_reasons) + "."
                ),
                severity_rationale=make_severity_rationale(
                    True, "Overstates the manuscript's delivered contributions in Abstract/Introduction.",
                    "add_evidence_or_analysis", "Either add the promised proof/module/experiment to the body or delete the undelivered contribution item.",
                    True, "Unbacked headline contributions misrepresent what is actually verified in the paper."
                ),
                revision_suggestion=(
                    f"At {format_locator_short(ctb['locator'])}, either remove the unsupported contribution claim or add the corresponding "
                    f"body section/table/proof that substantiates it and cross-reference that section explicitly."
                ),
                action_type="deliver_promised_analysis",
            )
            align_st = "gap"
        else:
            align_st = "intact"
            verified_chains.append({
                "chain_type": "contribution_to_body_alignment",
                "node_id": ctb["node_id"],
                "locator": format_locator_short(ctb["locator"]),
                "summary": f"Contribution {ctb['node_id']} at {format_locator_short(ctb['locator'])} has backing content in body/tables.",
            })

        argument_map.append({
            "node_id": ctb["node_id"],
            "node_type": "Contribution",
            "label": ctb["node_id"],
            "locator": ctb["locator"],
            "locator_short": format_locator_short(ctb["locator"]),
            "verbatim": ctb_txt,
            "linked_method": "body_verified" if align_st == "intact" else "[NOT_REPORTED]",
            "linked_evidence": "body_verified" if align_st == "intact" else "[NOT_REPORTED]",
            "linked_conclusion": format_locator_short(ctb["locator"]),
            "alignment_status": align_st,
        })

    # =========================================================================
    # MODULE B: Inferential Leaps & Modality Inflation
    # =========================================================================
    # Detect study design characteristics from Methods & Results
    observational_evidence: List[Dict[str, Any]] = []
    interventional_evidence: List[Dict[str, Any]] = []
    for s in sentences:
        sec = s["locator"]["canonical_section"]
        if sec in ("methods", "experiments", "results"):
            qtypes = {q["type"] for q in s.get("scope_qualifiers", [])}
            if "interventional_design" in qtypes:
                interventional_evidence.append(s)
            if "observational_design" in qtypes or (sec == "results" and s["has_correlational_hedged"] and not s["has_causal_strong"]):
                observational_evidence.append(s)

    is_observational_study = bool(observational_evidence) and not bool(interventional_evidence)

    # B1. Correlation-to-Causation Escalation
    if is_observational_study:
        for clm in conclusions:
            if clm["attribution"] != "author_claim":
                continue
            if clm["has_causal_strong"] and not clm["has_causal_negation"]:
                # Find best matching observational/correlational premise sentence
                best_prem = observational_evidence[0]
                best_sc = -1.0
                for obs in observational_evidence:
                    cnt, ratio, _ = token_overlap(clm["text"], obs["text"])
                    score = ratio + (0.2 if obs["locator"]["canonical_section"] == "results" else 0.0)
                    if cnt >= 1 and score > best_sc:
                        best_sc = score
                        best_prem = obs
                is_headline = clm["locator"]["canonical_section"] in ("abstract", "conclusion")
                add_issue(
                    issue_type="correlation_to_causation_leap",
                    review_dimension="argument_chain",
                    issue_category="insufficient_evidence",
                    severity="critical" if is_headline else "major",
                    premise_text=best_prem["text"],
                    premise_loc=best_prem["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Methods/Results ({format_locator_short(best_prem['locator'])}) establish an observational or correlational "
                        f"relationship without randomized intervention or causal identification, yet {clm['locator']['canonical_section']} "
                        f"({format_locator_short(clm['locator'])}) escalates the claim into unhedged causal language."
                    ),
                    severity_rationale=make_severity_rationale(
                        is_headline, f"Directly affects the {'headline' if is_headline else 'discussion'} causal interpretation of the paper.",
                        "text_downgrade", "Can be fixed immediately by downgrading causal verbs ('causes'/'proves') to associational phrasing ('is associated with'/'correlates with'), or by adding a valid causal identification/interventional design.",
                        True, "Inferring causation from observational correlation is a core internal-validity error."
                    ),
                    revision_suggestion=(
                        f"Rewrite {format_locator_short(clm['locator'])} to replace causal verbs (e.g., 'causes'/'proves'/'directly drives') "
                        f"with associational phrasing matching {format_locator_short(best_prem['locator'])} (e.g., 'is associated with' / 'correlates with'), "
                        f"and explicitly note that causal inference requires randomized or quasi-experimental validation."
                    ),
                    action_type="downgrade_claim",
                )
    else:
        # Check if study is genuinely calibrated (correlational results AND hedged conclusions)
        if observational_evidence:
            verified_chains.append({
                "chain_type": "modality_calibration_verified",
                "summary": "Observational/correlational evidence is consistently described with hedged associational wording without causal overclaiming.",
            })

    # B2. Narrow-Scope-to-Universal Overgeneralization
    narrow_scope_sents: List[Dict[str, Any]] = []
    narrow_types = {"single_dataset", "single_species_or_cohort", "small_sample", "synthetic_or_simulated"}
    for s in sentences:
        if s["locator"]["canonical_section"] in ("methods", "experiments", "results", "limitations"):
            qs = [q for q in s.get("scope_qualifiers", []) if q["type"] in narrow_types]
            if qs:
                narrow_scope_sents.append({"sentence": s, "qualifiers": qs})

    if narrow_scope_sents:
        for clm in conclusions:
            if clm["attribution"] != "author_claim":
                continue
            if clm["has_universal_strong"]:
                # Ensure claim doesn't already carry the same narrow restriction or zero-degradation (handled in Module C)
                if ZERO_DEGRADATION_CLAIM_RE.search(clm["text"]) and not re.search(r"\b(?:universally|all\s+(?:domains|settings|populations|datasets|scenarios|cases)|generalizes?\s+to\s+(?:all|any))\b|(?:普适|所有(?:场景|领域|人群))", clm["text"], re.I):
                    continue
                clm_qtypes = {q["type"] for q in clm.get("scope_qualifiers", [])}
                if clm_qtypes & narrow_types:
                    continue
                prem_item = narrow_scope_sents[0]
                prem_s = prem_item["sentence"]
                q_labels = ", ".join(f"{q['type']} ('{q['match']}')" for q in prem_item["qualifiers"])
                add_issue(
                    issue_type="scope_overgeneralization",
                    review_dimension="argument_chain",
                    issue_category="insufficient_evidence",
                    severity="major",
                    premise_text=prem_s["text"],
                    premise_loc=prem_s["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Empirical evaluation at {format_locator_short(prem_s['locator'])} is restricted to a narrow scope "
                        f"({q_labels}), but {format_locator_short(clm['locator'])} generalizes unconditionally to universal or cross-domain validity."
                    ),
                    severity_rationale=make_severity_rationale(
                        clm["locator"]["canonical_section"] in ("abstract", "conclusion"),
                        "Overstates external validity of the study's main claim beyond tested regimes.",
                        "text_downgrade", "Can be remediated by inserting the exact dataset/cohort/regime qualifier into the claim sentence, or by adding multi-domain validation.",
                        True, "Unqualified universal generalization misleads readers about external validity and generalizability."
                    ),
                    revision_suggestion=(
                        f"Revise {format_locator_short(clm['locator'])} to replace universal quantifiers ('universally'/'across all domains'/'for any setting') "
                        f"with the exact empirical boundary documented at {format_locator_short(prem_s['locator'])} ({q_labels})."
                    ),
                    action_type="downgrade_claim",
                )

    # B3. Circular Reasoning Cues
    for dm in discourse_markers:
        if "circular_cue" in dm["markers"] and dm["attribution"] == "author_claim":
            add_issue(
                issue_type="circular_reasoning",
                review_dimension="argument_chain",
                issue_category="insufficient_evidence",
                severity="major",
                premise_text=dm["text"],
                premise_loc=dm["locator"],
                claim_text=dm["text"],
                claim_loc=dm["locator"],
                gap_mechanism=(
                    f"Sentence at {format_locator_short(dm['locator'])} exhibits a circular reasoning cue, treating an assumed property "
                    f"or definitional premise as independent proof of the conclusion."
                ),
                severity_rationale=make_severity_rationale(
                    dm["locator"]["canonical_section"] in ("abstract", "conclusion", "discussion"),
                    "A tautological inference provides zero independent evidential support for the claimed conclusion.",
                    "add_evidence_or_analysis", "Requires replacing the circular justification with an independent empirical test or non-circular derivation.",
                    True, "Directly compromises deductive/inductive validity of the argument step."
                ),
                revision_suggestion=(
                    f"Revise {format_locator_short(dm['locator'])} to separate the assumption/definition from the empirical claim, "
                    f"and cite an independent evaluation metric or non-circular derivation."
                ),
                action_type="add_evidence_or_analysis",
            )

    # B4. Missing Alternative Explanation / Confounder Consideration
    has_confounder_discussion = any(
        CONFOUNDER_DISCUSSION_RE.search(s["text"])
        for s in sentences
        if s["locator"]["canonical_section"] in ("discussion", "limitations", "conclusion", "methods")
    )
    if not has_confounder_discussion:
        for clm in conclusions:
            if clm["attribution"] != "author_claim":
                continue
            if EXCLUSIVITY_CLAIM_RE.search(clm["text"]) or (is_observational_study and clm["has_causal_strong"] and clm["locator"]["canonical_section"] == "discussion"):
                prem_s = observational_evidence[0] if observational_evidence else clm
                add_issue(
                    issue_type="missing_alternative_explanation",
                    review_dimension="method_design",
                    issue_category="insufficient_evidence",
                    severity="minor",
                    premise_text=prem_s["text"],
                    premise_loc=prem_s["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Sentence at {format_locator_short(clm['locator'])} advances a strong/exclusive mechanistic explanation, "
                        f"while Discussion and Limitations contain no consideration of plausible confounders, selection bias, or alternative explanations."
                    ),
                    severity_rationale=make_severity_rationale(
                        False, "Weakens interpretive rigor in Discussion without necessarily falsifying raw empirical measurements.",
                        "add_evidence_or_analysis", "Can be fixed by adding a dedicated confounder/alternative-explanation paragraph or sensitivity analysis.",
                        True, "Unexamined confounders threaten internal validity of the proposed explanation."
                    ),
                    revision_suggestion=(
                        f"Soften the exclusivity phrasing at {format_locator_short(clm['locator'])} and add a Discussion/Limitations paragraph "
                        f"evaluating plausible confounding factors and competing explanations."
                    ),
                    action_type="add_evidence_or_analysis",
                )
                break

    # =========================================================================
    # MODULE C: Cross-Section & Table-Text Self-Contradictions
    # =========================================================================
    # Collect quantitative facts from Tables (excluding intentional_control rows!)
    table_efficiency_worse: List[Dict[str, Any]] = []
    table_accuracy_drops: List[Dict[str, Any]] = []
    table_baseline_wins: List[Dict[str, Any]] = []

    for tbl in tables:
        entries = tbl.get("numeric_entries", [])
        if not entries:
            continue
        by_col: Dict[str, List[Dict[str, Any]]] = {}
        for e in entries:
            by_col.setdefault(e["column"], []).append(e)

        for col_name, col_entries in by_col.items():
            # Identify proposed vs non-control baseline entries
            proposed = [e for e in col_entries if e["row_role"] == "proposed_method"]
            baselines = [e for e in col_entries if e["row_role"] == "baseline_or_entry"]
            if not proposed or not baselines:
                continue
            prop_e = proposed[0]
            if LOWER_IS_BETTER_RE.search(col_name):
                # Proposed is WORSE if value > baseline value
                faster_baselines = [b for b in baselines if prop_e["value"] > b["value"] * 1.05]
                if faster_baselines:
                    best_b = min(faster_baselines, key=lambda x: x["value"])
                    table_efficiency_worse.append({
                        "table": tbl,
                        "column": col_name,
                        "proposed": prop_e,
                        "baseline": best_b,
                    })
                    table_baseline_wins.append({
                        "table": tbl,
                        "column": col_name,
                        "proposed": prop_e,
                        "baseline": best_b,
                        "direction": "lower_is_better",
                    })
            elif HIGHER_IS_BETTER_RE.search(col_name):
                better_baselines = [b for b in baselines if b["value"] > prop_e["value"] + 0.5]
                if better_baselines:
                    best_b = max(better_baselines, key=lambda x: x["value"])
                    drop = best_b["value"] - prop_e["value"]
                    table_accuracy_drops.append({
                        "table": tbl,
                        "column": col_name,
                        "proposed": prop_e,
                        "baseline": best_b,
                        "drop": drop,
                    })
                    table_baseline_wins.append({
                        "table": tbl,
                        "column": col_name,
                        "proposed": prop_e,
                        "baseline": best_b,
                        "direction": "higher_is_better",
                    })

    # Also inspect Results prose for explicit runtime increase or accuracy drop
    prose_runtime_worse: List[Dict[str, Any]] = []
    prose_accuracy_drop: List[Dict[str, Any]] = []
    for s in body_results_sents:
        if s["attribution"] != "author_claim":
            continue
        if re.search(r"\b(?:higher\s+(?:runtime|latency|inference\s+time|overhead|cost)|increases?\s+(?:runtime|latency|inference\s+time|overhead)|slower\s+than|more\s+computationally\s+expensive)\b|(?:耗时更(?:高|长)|延迟增加|速度更慢)", s["text"], re.I):
            prose_runtime_worse.append(s)
        if re.search(r"\b(?:drop(?:s|ped)?\s+(?:by|from)|degrad(?:es|ed|ation)\s+(?:by|of)|decreas(?:es|ed)\s+(?:accuracy|f1|auc)\s+by|lower\s+accuracy\s+by|\-\d+(?:\.\d+)?\s*(?:%|pp))\b|(?:准确率下降|精度降低|性能下降)", s["text"], re.I):
            prose_accuracy_drop.append(s)

    # Check author claims in Abstract/Introduction/Discussion/Conclusion against table/results facts
    headline_author_claims = [
        s for s in sentences
        if s["attribution"] == "author_claim"
        and s["locator"]["canonical_section"] in ("abstract", "introduction", "discussion", "conclusion")
    ]

    # C1. Efficiency / Speed contradiction
    for clm in headline_author_claims:
        if EFFICIENCY_CLAIM_RE.search(clm["text"]):
            if table_efficiency_worse:
                ev = table_efficiency_worse[0]
                tbl = ev["table"]
                p_row = ev["proposed"]
                b_row = ev["baseline"]
                tbl_excerpt = (
                    f"{tbl['label']} ({tbl['caption']}): {p_row['row_label']} {ev['column']}={p_row['raw_cell']} "
                    f"vs {b_row['row_label']} {ev['column']}={b_row['raw_cell']}"
                )
                add_issue(
                    issue_type="quantitative_or_directional_contradiction",
                    review_dimension="factual_grounding",
                    issue_category="factual_error",
                    severity="critical",
                    premise_text=tbl_excerpt,
                    premise_loc=tbl["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Prose at {format_locator_short(clm['locator'])} claims superior efficiency/lower cost, "
                        f"which directly contradicts {tbl['label']} ({format_locator_short(tbl['locator'])}), where "
                        f"{p_row['row_label']} incurs higher {ev['column']} ({p_row['raw_cell']}) than {b_row['row_label']} ({b_row['raw_cell']})."
                    ),
                    severity_rationale=make_severity_rationale(
                        True, "Directly contradicts a headline efficiency/performance claim with the paper's own table.",
                        "text_downgrade", "Must reconcile the prose claim at the cited sentence with the actual table numbers (e.g., acknowledge the accuracy-latency tradeoff).",
                        True, "Directional contradiction between prose and quantitative tables invalidates factual reliability."
                    ),
                    revision_suggestion=(
                        f"Revise {format_locator_short(clm['locator'])} to remove the 'superior efficiency/faster' claim and accurately "
                        f"report the tradeoff shown in {tbl['label']} ({p_row['row_label']} {ev['column']}={p_row['raw_cell']} vs "
                        f"{b_row['row_label']} {b_row['raw_cell']})."
                    ),
                    action_type="reconcile_numbers",
                    dedup_tag="efficiency_table",
                )
            elif prose_runtime_worse:
                ev_s = prose_runtime_worse[0]
                add_issue(
                    issue_type="quantitative_or_directional_contradiction",
                    review_dimension="factual_grounding",
                    issue_category="factual_error",
                    severity="critical",
                    premise_text=ev_s["text"],
                    premise_loc=ev_s["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Prose at {format_locator_short(clm['locator'])} claims superior efficiency/speed, directly contradicting "
                        f"Results at {format_locator_short(ev_s['locator'])}, which report higher runtime/latency/overhead."
                    ),
                    severity_rationale=make_severity_rationale(
                        True, "Direct internal contradiction on a headline claim.",
                        "text_downgrade", "Reconcile the claim sentence with the Results runtime report.",
                        True, "Factual inconsistency undermines credibility of reported findings."
                    ),
                    revision_suggestion=(
                        f"Revise {format_locator_short(clm['locator'])} so it aligns with {format_locator_short(ev_s['locator'])} "
                        f"and accurately characterizes the computational overhead instead of claiming superior efficiency."
                    ),
                    action_type="reconcile_numbers",
                )

    # C2. Zero-degradation contradiction
    for clm in headline_author_claims:
        if ZERO_DEGRADATION_CLAIM_RE.search(clm["text"]):
            if table_accuracy_drops:
                ev = table_accuracy_drops[0]
                tbl = ev["table"]
                p_row = ev["proposed"]
                b_row = ev["baseline"]
                tbl_excerpt = (
                    f"{tbl['label']} ({tbl['caption']}): {p_row['row_label']} {ev['column']}={p_row['raw_cell']} "
                    f"vs {b_row['row_label']} {ev['column']}={b_row['raw_cell']} (drop={ev['drop']:.2f})"
                )
                add_issue(
                    issue_type="quantitative_or_directional_contradiction",
                    review_dimension="factual_grounding",
                    issue_category="factual_error",
                    severity="critical",
                    premise_text=tbl_excerpt,
                    premise_loc=tbl["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Prose at {format_locator_short(clm['locator'])} asserts zero/no accuracy degradation, "
                        f"directly contradicting {tbl['label']} ({format_locator_short(tbl['locator'])}), which shows a "
                        f"{ev['drop']:.2f}-point drop in {ev['column']} ({b_row['raw_cell']} to {p_row['raw_cell']})."
                    ),
                    severity_rationale=make_severity_rationale(
                        True, "Directly falsifies a headline 'zero degradation' claim using the paper's own table.",
                        "text_downgrade", "Replace 'zero degradation' with the exact quantitative drop reported in the table.",
                        True, "Misreporting a measurable performance drop as zero degradation compromises factual accuracy."
                    ),
                    revision_suggestion=(
                        f"Replace the 'zero/no degradation' wording at {format_locator_short(clm['locator'])} with the exact delta "
                        f"from {tbl['label']} ({ev['column']} changes from {b_row['raw_cell']} to {p_row['raw_cell']}, a drop of {ev['drop']:.2f})."
                    ),
                    action_type="reconcile_numbers",
                    dedup_tag="zero_degradation_table",
                )
            elif prose_accuracy_drop:
                ev_s = prose_accuracy_drop[0]
                add_issue(
                    issue_type="quantitative_or_directional_contradiction",
                    review_dimension="factual_grounding",
                    issue_category="factual_error",
                    severity="critical",
                    premise_text=ev_s["text"],
                    premise_loc=ev_s["locator"],
                    claim_text=clm["text"],
                    claim_loc=clm["locator"],
                    gap_mechanism=(
                        f"Prose at {format_locator_short(clm['locator'])} claims zero degradation, contradicting "
                        f"Results at {format_locator_short(ev_s['locator'])}."
                    ),
                    severity_rationale=make_severity_rationale(
                        True, "Directly contradicts Results performance measurements.",
                        "text_downgrade", "Replace 'zero degradation' with the exact Results figure.",
                        True, "Contradictory reporting impairs scientific validity."
                    ),
                    revision_suggestion=(
                        f"Rewrite {format_locator_short(clm['locator'])} to report the actual drop documented at {format_locator_short(ev_s['locator'])}."
                    ),
                    action_type="reconcile_numbers",
                )

    # C3. "Outperforms all baselines across all metrics" contradiction
    for clm in headline_author_claims:
        if OUTPERFORMS_ALL_CLAIM_RE.search(clm["text"]) and table_baseline_wins:
            ev = table_baseline_wins[0]
            tbl = ev["table"]
            p_row = ev["proposed"]
            b_row = ev["baseline"]
            tbl_excerpt = (
                f"{tbl['label']} ({tbl['caption']}): {b_row['row_label']} {ev['column']}={b_row['raw_cell']} "
                f"beats {p_row['row_label']} {ev['column']}={p_row['raw_cell']}"
            )
            add_issue(
                issue_type="quantitative_or_directional_contradiction",
                review_dimension="factual_grounding",
                issue_category="factual_error",
                severity="critical",
                premise_text=tbl_excerpt,
                premise_loc=tbl["locator"],
                claim_text=clm["text"],
                claim_loc=clm["locator"],
                gap_mechanism=(
                    f"Prose at {format_locator_short(clm['locator'])} claims superiority across all baselines/metrics, "
                    f"contradicting {tbl['label']} ({format_locator_short(tbl['locator'])}), where {b_row['row_label']} "
                    f"outperforms {p_row['row_label']} on {ev['column']} ({b_row['raw_cell']} vs {p_row['raw_cell']})."
                ),
                severity_rationale=make_severity_rationale(
                    True, "Directly contradicts an absolute superiority claim in the headline.",
                    "text_downgrade", "Qualify the claim to specify on which exact metrics/benchmarks the proposed method wins and where baselines win.",
                    True, "Overstating uniform dominance violates factual fidelity to reported tables."
                ),
                revision_suggestion=(
                    f"Revise {format_locator_short(clm['locator'])} to qualify the comparison—state that {p_row['row_label']} "
                    f"wins on specific metrics while acknowledging that {b_row['row_label']} achieves better {ev['column']} "
                    f"({b_row['raw_cell']} vs {p_row['raw_cell']}) in {tbl['label']}."
                ),
                action_type="reconcile_numbers",
                dedup_tag="outperforms_all_table",
            )

    # C4. Sample Size N mismatch between Abstract/Conclusion and Methods/Results
    abstract_ns: List[Tuple[int, str, Dict[str, Any]]] = []
    body_ns: List[Tuple[int, str, Dict[str, Any]]] = []
    for s in sentences:
        if s["attribution"] != "author_claim":
            continue
        sec = s["locator"]["canonical_section"]
        if sec in ("abstract", "conclusion"):
            for val, raw in parse_sample_n(s["text"]):
                abstract_ns.append((val, raw, s))
        elif sec in ("methods", "results"):
            for val, raw in parse_sample_n(s["text"]):
                body_ns.append((val, raw, s))
    if abstract_ns and body_ns:
        body_vals = {x[0] for x in body_ns}
        for aval, araw, asent in abstract_ns:
            if aval >= 20 and aval not in body_vals:
                # Check if any body N is a large different total cohort
                big_body = [b for b in body_ns if b[0] >= 20]
                if big_body and all(abs(b[0] - aval) / max(aval, 1) >= 0.05 for b in big_body):
                    bval, braw, bsent = big_body[0]
                    add_issue(
                        issue_type="statistical_direction_or_count_mismatch",
                        review_dimension="statistical_reporting",
                        issue_category="factual_error",
                        severity="critical",
                        premise_text=bsent["text"],
                        premise_loc=bsent["locator"],
                        claim_text=asent["text"],
                        claim_loc=asent["locator"],
                        gap_mechanism=(
                            f"Sample size reported at {format_locator_short(asent['locator'])} ({araw}) conflicts with "
                            f"Methods/Results at {format_locator_short(bsent['locator'])} ({braw}) with no subset/exclusion reconciliation."
                        ),
                        severity_rationale=make_severity_rationale(
                            True, "Inconsistent total sample size across Abstract/Conclusion and Methods/Results undermines quantitative reliability.",
                            "text_downgrade", "Reconcile the exact analyzed sample size N across Abstract, Methods, and Results (and explicitly explain any exclusions).",
                            True, "Directly affects reproducibility and statistical reporting integrity."
                        ),
                        revision_suggestion=(
                            f"Reconcile {araw} at {format_locator_short(asent['locator'])} with {braw} at {format_locator_short(bsent['locator'])}, "
                            f"explicitly stating initial enrolled count versus final analyzed sample count if exclusions occurred."
                        ),
                        action_type="reconcile_numbers",
                    )
                    break

    # =========================================================================
    # MODULE D: Conditional & Method-Assumption Fidelity
    # =========================================================================
    math_assumptions: List[Tuple[Dict[str, Any], List[str]]] = []
    for ma in method_assumptions:
        mqs = [q["match"] for q in ma.get("scope_qualifiers", []) if q["type"] == "mathematical_assumption"]
        if mqs:
            math_assumptions.append((ma, mqs))

    if math_assumptions:
        for clm in conclusions:
            if clm["attribution"] != "author_claim":
                continue
            if UNCONDITIONAL_CLAIM_RE.search(clm["text"]):
                clm_low = clm["text"].lower()
                ma_node, mqs = math_assumptions[0]
                if not any(q.lower() in clm_low for q in mqs):
                    add_issue(
                        issue_type="dropped_method_assumption",
                        review_dimension="method_design",
                        issue_category="normative_issue",
                        severity="major",
                        premise_text=ma_node["text"],
                        premise_loc=ma_node["locator"],
                        claim_text=clm["text"],
                        claim_loc=clm["locator"],
                        gap_mechanism=(
                            f"Methods ({format_locator_short(ma_node['locator'])}) explicitly rely on preconditions ({', '.join(mqs)}), "
                            f"but {format_locator_short(clm['locator'])} states an unconditional/universal guarantee without retaining those assumptions."
                        ),
                        severity_rationale=make_severity_rationale(
                            clm["locator"]["canonical_section"] in ("abstract", "conclusion"),
                            "Omits essential validity conditions from the paper's stated takeaway.",
                            "text_downgrade", "Restore the explicit methodological preconditions directly in the Abstract/Conclusion sentence.",
                            True, "Hiding necessary assumptions invalidates downstream reuse outside the assumed regime."
                        ),
                        revision_suggestion=(
                            f"Restore the methodological precondition ({', '.join(mqs)}) from {format_locator_short(ma_node['locator'])} "
                            f"into {format_locator_short(clm['locator'])} and remove unconditional phrasing."
                        ),
                        action_type="restore_assumption",
                    )
    else:
        # Check if Limitations caveat is directly contradicted in Abstract
        pass

    # Check if explicit non-causal limitation in Discussion/Limitations is contradicted in Abstract
    if limitations:
        lim_non_causal = [l for l in limitations if re.search(r"cannot\s+(?:establish|prove|infer)\s+caus|observational|not\s+prove\s+caus|无法确立因果|不能推断因果", l["text"], re.I)]
        if lim_non_causal:
            for clm in conclusions:
                if clm["locator"]["canonical_section"] == "abstract" and clm["has_causal_strong"] and not clm["has_causal_negation"]:
                    # Only add if not already caught as correlation_to_causation_leap on same sentence
                    already = any(
                        iss["conclusion_or_claim"]["locator"].get("sentence_id") == clm["locator"]["sentence_id"]
                        for iss in issues
                    )
                    if not already:
                        lim0 = lim_non_causal[0]
                        add_issue(
                            issue_type="limitation_contradicted_in_headline",
                            review_dimension="academic_norms",
                            issue_category="normative_issue",
                            severity="major",
                            premise_text=lim0["text"],
                            premise_loc=lim0["locator"],
                            claim_text=clm["text"],
                            claim_loc=clm["locator"],
                            gap_mechanism=(
                                f"Limitations ({format_locator_short(lim0['locator'])}) acknowledge that causality cannot be established, "
                                f"directly contradicting the unqualified causal claim in Abstract ({format_locator_short(clm['locator'])})."
                            ),
                            severity_rationale=make_severity_rationale(
                                True, "Abstract headline contradicts the paper's own Limitations caveat.",
                                "text_downgrade", "Align the Abstract wording with the Limitations caveat.",
                                True, "Cross-section self-inconsistency misleads readers who read the Abstract."
                            ),
                            revision_suggestion=(
                                f"Revise {format_locator_short(clm['locator'])} to match the non-causal caveat acknowledged at {format_locator_short(lim0['locator'])}."
                            ),
                            action_type="downgrade_claim",
                        )

    # =========================================================================
    # MODULE E: Ungrounded Numeric Headline Claims & Citation Boundary Audit
    # =========================================================================
    # Collect all numbers appearing in Results/Tables/Methods
    body_num_set: Set[str] = set()
    for s in sentences:
        if s["locator"]["canonical_section"] in ("methods", "experiments", "results"):
            for n in s.get("numeric_mentions", []):
                body_num_set.add(re.sub(r"\s+", "", n))
    for t in tables:
        for e in t.get("numeric_entries", []):
            body_num_set.add(re.sub(r"\s+", "", e["raw_cell"]))
            body_num_set.add(f"{e['value']:g}")

    # Check if Abstract/Conclusion claims a specific percentage gain not found anywhere in Results/Tables
    if body_results_sents or tables:
        for clm in conclusions:
            if clm["attribution"] != "author_claim":
                continue
            if clm["locator"]["canonical_section"] not in ("abstract", "conclusion"):
                continue
            pcts = extract_percent_values(clm["text"])
            for pval, praw in pcts:
                norm_p = re.sub(r"\s+", "", praw)
                num_only = norm_p.rstrip("%")
                if norm_p not in body_num_set and num_only not in body_num_set:
                    # Also allow exact difference of two table values on same column
                    is_exact_delta = False
                    for t in tables:
                        vals = [e["value"] for e in t.get("numeric_entries", [])]
                        for a in vals:
                            for b in vals:
                                if abs(abs(a - b) - abs(pval)) < 0.15:
                                    is_exact_delta = True
                                    break
                            if is_exact_delta:
                                break
                    if not is_exact_delta and re.search(r"\b(?:improv|gain|achiev|reduc|increas|outperform|accurac|f1|auc|error|latency|speedup)\b|(?:提升|提高|降低|达到|准确率)", clm["text"], re.I):
                        needs_review_items.append({
                            "item_id": f"NR-{len(needs_review_items) + 1:03d}",
                            "review_dimension": "statistical_reporting",
                            "status": "needs_review",
                            "tag": "[NEEDS_VERIFICATION]",
                            "locator": clm["locator"],
                            "locator_short": format_locator_short(clm["locator"]),
                            "excerpt": clm["text"],
                            "reason": f"Quantitative figure '{praw}' stated in {clm['locator']['canonical_section']} was not matched verbatim in Results prose or parsed Tables; verify whether it comes from a figure or derived ratio.",
                        })

    # Citation resolution & [UNVERIFIED_EXTERNAL_REF]
    unresolved_cites: List[Dict[str, Any]] = []
    external_only_claims: List[Dict[str, Any]] = []
    for s in sentences:
        if s["locator"]["canonical_section"] == "references":
            continue
        for c in s.get("citations", []):
            if c.get("resolved_in_references") is False:
                unresolved_cites.append({"sentence": s, "citation": c})
        # Check if a strong author claim in Discussion/Conclusion depends on an external citation without internal evidence
        if s["attribution"] == "author_claim" and s["locator"]["canonical_section"] in ("discussion", "conclusion") and s.get("citations"):
            if not s["numeric_mentions"] and not re.search(r"\b(?:Table|Tab\.|Figure|Fig\.|our\s+results?|Section)\b", s["text"], re.I):
                external_only_claims.append(s)

    if unresolved_cites:
        first_uc = unresolved_cites[0]
        uc_s = first_uc["sentence"]
        keys_str = ", ".join(sorted({x["citation"]["key"] for x in unresolved_cites})[:8])
        add_issue(
            issue_type="citation_support_gap",
            review_dimension="citation_support",
            issue_category="normative_issue",
            severity="minor",
            premise_text=uc_s["text"],
            premise_loc=uc_s["locator"],
            claim_text=uc_s["text"],
            claim_loc=uc_s["locator"],
            gap_mechanism=(
                f"Inline citation key(s) [{keys_str}] referenced at {format_locator_short(uc_s['locator'])} "
                f"could not be matched to any entry in the manuscript's References section."
            ),
            severity_rationale=make_severity_rationale(
                False, "Does not directly overturn internal empirical results unless the missing citation carries a core premise.",
                "text_downgrade", "Add the missing bibliographic entry or correct the citation key.",
                True, "Unresolved references prevent independent verification of cited supporting claims."
            ),
            revision_suggestion=(
                f"Verify citation key(s) [{keys_str}] at {format_locator_short(uc_s['locator'])} and add matching complete entries to References."
            ),
            action_type="verify_external_ref",
        )

    for ext_s in external_only_claims[:5]:
        cite_keys = ", ".join(c["key"] for c in ext_s["citations"][:4])
        needs_review_items.append({
            "item_id": f"NR-{len(needs_review_items) + 1:03d}",
            "review_dimension": "citation_support",
            "status": "needs_review",
            "tag": "[UNVERIFIED_EXTERNAL_REF]",
            "locator": ext_s["locator"],
            "locator_short": format_locator_short(ext_s["locator"]),
            "excerpt": ext_s["text"],
            "reason": f"Claim relies on external citation(s) [{cite_keys}] whose full texts are not provided in /input/; external claim-to-citation fidelity cannot be confirmed from manuscript text alone.",
        })

    # =========================================================================
    # MODULE F: Coverage & Document-Integrity Propagation
    # =========================================================================
    for err in arg_index.get("ingest_errors", []):
        unchecked_items.append({
            "item_id": f"UNC-{len(unchecked_items) + 1:03d}",
            "category": "ingest_error",
            "tag": "[UNREADABLE]",
            "source_id": err["source_id"],
            "reason": f"Source file could not be parsed: {err['error']}.",
        })
    for ep in coverage.get("empty_or_scanned_pages", []):
        unchecked_items.append({
            "item_id": f"UNC-{len(unchecked_items) + 1:03d}",
            "category": "scanned_or_empty_page",
            "tag": "[UNREADABLE]",
            "source_id": ep["source_id"],
            "page": ep["page"],
            "reason": f"Page {ep['page']} of {ep['source_id']} yielded <40 characters and could not be OCR-recovered; content on this page was NOT checked.",
        })
    for gp in coverage.get("garbled_pages", []):
        unchecked_items.append({
            "item_id": f"UNC-{len(unchecked_items) + 1:03d}",
            "category": "garbled_glyphs",
            "tag": "[UNREADABLE]",
            "source_id": gp["source_id"],
            "page": gp["page"],
            "reason": f"Page {gp['page']} of {gp['source_id']} contains garbled/CID/PUA glyphs (cid={gp['cid_hits']}, pua={gp['pua_hits']}, repl={gp['replacement_chars']}).",
        })
    for th in coverage.get("truncation_hits", []):
        unchecked_items.append({
            "item_id": f"UNC-{len(unchecked_items) + 1:03d}",
            "category": "truncated_input",
            "tag": "[NOT_REPORTED]",
            "source_id": th["source_id"],
            "page": th["page"],
            "reason": f"Truncation marker '{th['cue']}' detected on page {th['page']} of {th['source_id']}; cross-section completeness cannot be guaranteed.",
        })
    for mc in coverage.get("missing_core_sections", []):
        unchecked_items.append({
            "item_id": f"UNC-{len(unchecked_items) + 1:03d}",
            "category": "missing_core_section",
            "tag": "[NOT_REPORTED]",
            "reason": f"Expected core section '{mc}' was not detected in the provided manuscript; checks depending on '{mc}' are bounded accordingly.",
        })

    # Always explicitly declare out-of-scope boundaries per task specification
    out_of_scope_boundaries = [
        "Prose polishing and stylistic language editing (explicitly out of scope)",
        "Plagiarism detection and academic misconduct adjudication (explicitly out of scope)",
        "Reference formatting style punctuation compliance (explicitly out of scope)",
        "Raw data re-analysis and statistical recomputation from raw datasets (explicitly out of scope)",
        "Journal/venue selection and submission strategy (explicitly out of scope)",
    ]

    # Verified strengths when tables/assumptions/limitations are coherent
    if tables and not table_efficiency_worse and not table_accuracy_drops and not table_baseline_wins:
        verified_chains.append({
            "chain_type": "table_to_prose_consistency",
            "summary": f"Checked {len(tables)} extracted table(s) against headline prose claims; zero directional or zero-degradation contradictions detected.",
        })
    if limitations and not any(i["issue_type"] in ("correlation_to_causation_leap", "scope_overgeneralization", "limitation_contradicted_in_headline") for i in issues):
        verified_chains.append({
            "chain_type": "limitation_fidelity",
            "summary": f"Manuscript explicitly discloses {len(limitations)} limitation/caveat statement(s) consistent with Abstract and Conclusion claim strength.",
        })

    # Compute 6-dimension summary
    six_dims = [
        ("factual_grounding", "事实核验"),
        ("citation_support", "引用支持"),
        ("method_design", "方法设计"),
        ("statistical_reporting", "统计报告"),
        ("argument_chain", "论证链"),
        ("academic_norms", "学术规范"),
    ]
    six_dimension_coverage: Dict[str, Any] = {}
    for dim_id, zh_lbl in six_dims:
        dim_issues = [i["issue_id"] for i in issues if i["review_dimension"] == dim_id]
        dim_nr = [n["item_id"] for n in needs_review_items if n["review_dimension"] == dim_id]
        if coverage.get("total_sentences", 0) == 0:
            st = "not_checked"
        elif dim_issues:
            st = "issue"
        elif dim_nr:
            st = "needs_review"
        else:
            st = "passed"
        six_dimension_coverage[dim_id] = {
            "zh_label": zh_lbl,
            "status": st,
            "issue_ids": dim_issues,
            "needs_review_ids": dim_nr,
        }

    sev_counts = {"critical": 0, "major": 0, "minor": 0, "advisory": 0}
    cat_counts = {"factual_error": 0, "insufficient_evidence": 0, "normative_issue": 0, "advisory_suggestion": 0}
    for iss in issues:
        sev_counts[iss["severity"]] = sev_counts.get(iss["severity"], 0) + 1
        cat_counts[iss["issue_category"]] = cat_counts.get(iss["issue_category"], 0) + 1

    # Overall assessment calibrated honestly (ZERO planted defects!)
    if coverage.get("total_sentences", 0) == 0:
        overall_assessment = "unreviewable_no_extracted_text"
    elif not coverage.get("is_complete_text", False) and not issues:
        overall_assessment = "partial_coverage_no_verified_flaws_in_readable_text"
    elif sev_counts["critical"] > 0:
        overall_assessment = "critical_logical_or_factual_contradictions_detected"
    elif sev_counts["major"] > 0:
        overall_assessment = "major_argumentation_gaps_detected"
    elif sev_counts["minor"] > 0:
        overall_assessment = "minor_argumentation_issues_detected"
    else:
        overall_assessment = "logically_coherent_no_verified_flaws"

    uncertainty_list: List[str] = []
    if not coverage.get("is_complete_text", False):
        uncertainty_list.append("Source text extraction was incomplete (failed files, unreadable/scanned pages, garbled glyphs, or truncation markers detected); unchecked regions cannot be attested.")
    if any(n.get("tag") == "[UNVERIFIED_EXTERNAL_REF]" for n in needs_review_items):
        uncertainty_list.append("External cited papers are not bundled in /input/; fidelity between in-text assertions and cited external literature is marked [UNVERIFIED_EXTERNAL_REF].")
    if coverage.get("ocr_pages"):
        uncertainty_list.append(f"OCR fallback was used on {len(coverage['ocr_pages'])} page(s); fine numerical digits on OCR pages should be double-checked.")
    if not uncertainty_list:
        uncertainty_list.append("Deterministic audit covered all readable text and tables in /input/; deeper domain-specific semantic subtleties and unprovided external references remain outside pure lexical verification.")

    # Strip internal dedup tag before returning clean JSON
    for iss in issues:
        iss.pop("_dedup_tag", None)

    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_brief.get("case_id", arg_index.get("case_id", "[NOT_REPORTED]")),
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall_assessment": overall_assessment,
        "coverage": coverage,
        "severity_summary": sev_counts,
        "category_summary": cat_counts,
        "six_dimension_coverage": six_dimension_coverage,
        "argument_map": argument_map,
        "issues": issues,
        "verified_chains": verified_chains,
        "suppressed_false_positives": suppressed_fp,
        "needs_review_items": needs_review_items,
        "unchecked_items": unchecked_items,
        "out_of_scope_boundaries": out_of_scope_boundaries,
        "uncertainty": uncertainty_list,
    }


def build_early_checkpoint(audit_data: Dict[str, Any], case_brief: Dict[str, Any], arg_index: Dict[str, Any]) -> Dict[str, Any]:
    """Build a schema-compliant early partial result.json honoring case_id & output_contract."""
    case_id = case_brief.get("case_id", audit_data["case_id"])
    cov = audit_data["coverage"]
    has_text = cov.get("total_sentences", 0) > 0
    status = "failed" if not has_text else "partial"

    checkpoint: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "overall_assessment": audit_data["overall_assessment"],
        "summary": (
            f"Deterministic Stage 1-2 logic audit checkpoint: {len(audit_data['issues'])} verified issue(s) "
            f"(critical={audit_data['severity_summary']['critical']}, major={audit_data['severity_summary']['major']}, "
            f"minor={audit_data['severity_summary']['minor']}), {len(audit_data['verified_chains'])} verified sound chain(s), "
            f"{len(audit_data['needs_review_items'])} needs-review item(s), {len(audit_data['unchecked_items'])} unchecked boundary item(s)."
        ),
        "issues": audit_data["issues"],
        "verified_chains": audit_data["verified_chains"],
        "suppressed_false_positives": audit_data["suppressed_false_positives"],
        "argument_map": audit_data["argument_map"],
        "six_dimension_coverage": audit_data["six_dimension_coverage"],
        "severity_summary": audit_data["severity_summary"],
        "category_summary": audit_data["category_summary"],
        "needs_review_items": audit_data["needs_review_items"],
        "unchecked_items": audit_data["unchecked_items"],
        "coverage": cov,
        "sources": arg_index.get("sources", []),
        "uncertainty": audit_data["uncertainty"] + [
            "Checkpoint generated after Stage 2 deterministic audit; Stage 3 deep semantic synthesis and Stage 4 verification not yet finalized."
        ],
        "change_records": [
            {
                "stage": "stage_2_early_checkpoint",
                "timestamp_utc": audit_data["generated_at_utc"],
                "description": "Initialized honest partial result.json from deterministic argument_graph_extract.py and logic_chain_audit.py outputs.",
            }
        ],
    }

    # Ensure every required field from case.json's output_contract is explicitly present
    contract_fields = case_brief.get("required_contract_fields", [])
    output_contract = case_brief.get("output_contract", {})
    props = output_contract.get("properties", {}) if isinstance(output_contract, dict) else {}

    alias_map = {
        "findings": audit_data["issues"],
        "review_findings": audit_data["issues"],
        "logic_issues": audit_data["issues"],
        "defects": audit_data["issues"],
        "report": checkpoint["summary"],
        "review_report": checkpoint["summary"],
        "verdict": audit_data["overall_assessment"],
        "decision": audit_data["overall_assessment"],
        "recommendation": audit_data["overall_assessment"],
        "evidence": audit_data["argument_map"],
        "evidence_anchors": audit_data["argument_map"],
        "uncertainties": checkpoint["uncertainty"],
        "limitations": audit_data["unchecked_items"],
        "unchecked": audit_data["unchecked_items"],
        "needs_review": audit_data["needs_review_items"],
        "check_results": audit_data["six_dimension_coverage"],
        "revision_plan": [
            {"issue_id": i["issue_id"], "locator": i["conclusion_or_claim"]["locator_short"], "action": i["revision_suggestion"]}
            for i in audit_data["issues"]
        ],
        "revisions": [
            {"issue_id": i["issue_id"], "locator": i["conclusion_or_claim"]["locator_short"], "action": i["revision_suggestion"]}
            for i in audit_data["issues"]
        ],
    }

    for field in contract_fields:
        if field in checkpoint:
            continue
        if field in alias_map:
            checkpoint[field] = alias_map[field]
        else:
            spec = props.get(field, output_contract.get(field) if isinstance(output_contract, dict) else None)
            ftype = spec.get("type") if isinstance(spec, dict) else (spec if isinstance(spec, str) else None)
            if ftype == "array":
                checkpoint[field] = []
            elif ftype == "object":
                checkpoint[field] = {}
            elif ftype == "boolean":
                checkpoint[field] = False
            elif ftype in ("integer", "number"):
                checkpoint[field] = 0
            else:
                checkpoint[field] = "[NOT_REPORTED]"

    return checkpoint


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic logic-chain and cross-section argumentation auditor.")
    ap.add_argument("--argument-index", required=True, help="Path to argument_index.json from Script 1")
    ap.add_argument("--case-brief", required=True, help="Path to case_brief.json from Script 1")
    ap.add_argument("--out", required=True, help="Output path for logic_audit.json")
    ap.add_argument("--rubric", default=None, help="Optional path to argument_audit_rubric.json")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write early partial /app/output/result.json checkpoint")
    args = ap.parse_args()

    with open(args.argument_index, "r", encoding="utf-8") as f:
        arg_index = json.load(f)
    with open(args.case_brief, "r", encoding="utf-8") as f:
        case_brief = json.load(f)

    # Validate optional rubric file loads cleanly if supplied
    if args.rubric and os.path.isfile(args.rubric):
        with open(args.rubric, "r", encoding="utf-8") as f:
            json.load(f)

    audit_data = audit_logic_chains(arg_index, case_brief)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(audit_data, f, ensure_ascii=False, indent=2)

    if args.init_checkpoint:
        ckpt_dir = os.path.dirname(os.path.abspath(args.init_checkpoint))
        if ckpt_dir:
            os.makedirs(ckpt_dir, exist_ok=True)
        ckpt = build_early_checkpoint(audit_data, case_brief, arg_index)
        with open(args.init_checkpoint, "w", encoding="utf-8", newline="\n") as f:
            json.dump(ckpt, f, ensure_ascii=False, indent=2)

    print(
        f"[logic_chain_audit] case_id={audit_data['case_id']} | assessment={audit_data['overall_assessment']} "
        f"| issues={len(audit_data['issues'])} (C={audit_data['severity_summary']['critical']}, "
        f"M={audit_data['severity_summary']['major']}, m={audit_data['severity_summary']['minor']}) "
        f"| verified_chains={len(audit_data['verified_chains'])} "
        f"| suppressed_fp={len(audit_data['suppressed_false_positives'])} "
        f"| needs_review={len(audit_data['needs_review_items'])} "
        f"| unchecked={len(audit_data['unchecked_items'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
