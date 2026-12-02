#!/usr/bin/env python3
"""Stage 2: Deterministic cross-document comparison matrix, comparability audit, and conflict engine.

Consumes <work_dir>/corpus_index.json and <work_dir>/case_brief.json produced by multi_doc_intake.py.
Outputs:
  - <out_json>: Structured comparison_matrix.json with cell-level (source_document_id, paragraph_id, quote)
                provenance, pairwise comparability & unit-normalization audit, comparable subsets,
                and consensus / complementarity / contradiction classification.
  - <out_md>:   Human- and reviewer-readable Markdown comparison matrix & conflict ledger.
  - Optional --init-checkpoint <result.json>: Early Harbor-compliant checkpoint populated with exact
                case_id, all output_contract keys, honest partial status, sources, uncertainty, and change_records.
  - Optional --append-index <new_corpus_index.json>: Incremental update mode to merge newly added papers
                without re-indexing earlier papers.

Zero third-party dependencies (Python 3.8+ stdlib only).
"""

import argparse
import datetime
import json
import os
import re
import sys
from collections import defaultdict


UNIT_FAMILIES = {
    "%": ("percentage", 1.0),
    "mg/g": ("adsorption_capacity", 1.0),
    "g/g": ("adsorption_capacity", 1000.0),
    "ug/g": ("adsorption_capacity", 0.001),
    "mmol/g": ("molar_adsorption_capacity", 1.0),
    "mg/L": ("concentration", 1.0),
    "g/L": ("concentration", 1000.0),
    "ug/L": ("concentration", 0.001),
    "ppm": ("concentration", 1.0),
    "min-1": ("first_order_rate", 1.0),
    "h-1": ("first_order_rate", 1.0 / 60.0),
    "s-1": ("first_order_rate", 60.0),
    "s": ("time", 1.0),
    "ms": ("time", 0.001),
    "us": ("time", 1e-6),
    "min": ("time", 60.0),
    "h": ("time", 3600.0),
    "V": ("voltage", 1.0),
    "mV": ("voltage", 0.001),
    "eV": ("energy", 1.0),
    "meV": ("energy", 0.001),
    "m2/g": ("surface_area", 1.0),
    "mW/cm2": ("irradiance", 1.0),
    "": ("unitless_score", 1.0),
    "points": ("unitless_score", 1.0),
    "pts": ("unitless_score", 1.0),
    "pp": ("percentage_points", 1.0),
}

BLOCKING_FLAGS = {
    "INCOMPARABLE_TASK",
    "INCOMPARABLE_DATASET",
    "INCOMPARABLE_POLLUTANT_OR_DYE",
    "INCOMPARABLE_METRIC",
}

CORE_DIMENSIONS = [
    "research_question",
    "method_paradigm",
    "dataset_or_cohort",
    "material_and_pollutant",
    "evaluation_protocol",
    "metric_and_unit",
    "main_findings",
    "assumptions_conditions",
    "limitations",
]

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are",
    "have", "has", "not", "but", "our", "their", "they", "been", "into", "than",
    "also", "such", "can", "may", "will", "more", "most", "only", "over", "under",
    "using", "used", "use", "based", "study", "paper", "results", "show", "method",
    "methods", "approach", "data", "analysis", "we", "in", "on", "of", "to", "a", "an",
}


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_text_lf(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_json_lf(path, data):
    write_text_lf(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def tokenize(text):
    toks = re.findall(r"[a-z0-9\u4e00-\u9fff][a-z0-9_+.-]{1,}", (text or "").lower())
    return {t for t in toks if t not in STOPWORDS and not t.isdigit()}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def make_not_reported_cell(doc_id, locator_scheme, marker="[NOT_REPORTED]", status="not_reported"):
    return {
        "value": marker,
        "status": status,
        "source_document_id": doc_id,
        "paragraph_id": None,
        "locator_scheme": locator_scheme,
        "pdf_page": None,
        "quote": None,
        "evidence": [],
        "structured_items": [],
    }


def make_reported_cell(value, items, doc_id, locator_scheme, structured=None):
    ev = []
    seen = set()
    for it in items:
        pid = it.get("paragraph_id")
        quote = it.get("quote") or it.get("text")
        page = it.get("pdf_page") if locator_scheme == "pdf_page" else None
        key = (pid, quote)
        if key not in seen:
            seen.add(key)
            ev.append({
                "source_document_id": doc_id,
                "paragraph_id": pid,
                "pdf_page": page,
                "quote": quote,
            })
    first = ev[0] if ev else {}
    return {
        "value": value,
        "status": "reported",
        "source_document_id": doc_id,
        "paragraph_id": first.get("paragraph_id"),
        "locator_scheme": locator_scheme,
        "pdf_page": first.get("pdf_page") if locator_scheme == "pdf_page" else None,
        "quote": first.get("quote"),
        "evidence": ev[:6],
        "structured_items": structured if structured is not None else [],
    }


def build_paper_row(canon_paper, doc, extra_dimensions):
    """Build one strictly attributed matrix row for a single canonical paper."""
    doc_id = doc["source_document_id"]
    scheme = doc["locator_scheme"]
    readability = doc["readability_status"]
    signals = doc.get("signals", {})

    if readability == "unreadable" or not doc.get("paragraphs"):
        cells = {
            dim: make_not_reported_cell(doc_id, scheme, marker="[UNREADABLE]", status="unreadable")
            for dim in CORE_DIMENSIONS + list(extra_dimensions)
        }
        return {
            "canonical_paper_id": canon_paper["canonical_paper_id"],
            "source_document_id": doc_id,
            "member_document_ids": canon_paper["member_document_ids"],
            "is_deduplicated_group": canon_paper["is_deduplicated_group"],
            "title": canon_paper["title"],
            "year": canon_paper["year"],
            "doi": canon_paper["doi"],
            "locator_scheme": scheme,
            "readability_status": readability,
            "out_of_scope_candidate": canon_paper.get("out_of_scope_candidate", False),
            "cells": cells,
            "comparability_profile": {
                "task_terms": [],
                "datasets": [],
                "materials": [],
                "pollutants": [],
                "metrics": [],
                "units": [],
                "unit_families": [],
                "protocol_conditions": {},
                "budgets": {},
                "finding_direction": "unreadable",
            },
        }

    cells = {}

    # 1. research_question
    tqs = signals.get("tasks_and_questions", [])
    if tqs:
        val = " ".join(x["text"] for x in tqs[:2])
        cells["research_question"] = make_reported_cell(val, tqs[:2], doc_id, scheme)
    elif doc["paragraphs"]:
        # Fallback to first substantive abstract/intro paragraph if readable
        p0 = doc["paragraphs"][0]
        cells["research_question"] = make_reported_cell(
            p0["text"][:320],
            [{"paragraph_id": p0["paragraph_id"], "pdf_page": p0.get("pdf_page"), "quote": p0["text"][:320]}],
            doc_id,
            scheme,
        )
    else:
        cells["research_question"] = make_not_reported_cell(doc_id, scheme)

    # 2. method_paradigm
    meths = signals.get("methods", [])
    if meths:
        val = " ".join(x["text"] for x in meths[:2])
        cells["method_paradigm"] = make_reported_cell(val, meths[:2], doc_id, scheme)
    else:
        cells["method_paradigm"] = make_not_reported_cell(doc_id, scheme)

    # 3. dataset_or_cohort
    dsets = signals.get("datasets_or_cohorts", [])
    if dsets:
        uniq_ds = list(dict.fromkeys(x["name"] for x in dsets))
        cells["dataset_or_cohort"] = make_reported_cell(
            "; ".join(uniq_ds), dsets[:4], doc_id, scheme, structured=uniq_ds
        )
    else:
        cells["dataset_or_cohort"] = make_not_reported_cell(doc_id, scheme)

    # 4. material_and_pollutant
    mats = signals.get("materials", [])
    pols = signals.get("pollutants_or_dyes", [])
    if mats or pols:
        uniq_m = list(dict.fromkeys(x["name"] for x in mats))
        uniq_p = list(dict.fromkeys(x["name"] for x in pols))
        parts = []
        parts.append("Material: " + (", ".join(uniq_m) if uniq_m else "[NOT_REPORTED]"))
        parts.append("Pollutant/Dye: " + (", ".join(uniq_p) if uniq_p else "[NOT_REPORTED]"))
        cells["material_and_pollutant"] = make_reported_cell(
            " | ".join(parts),
            (mats[:3] + pols[:3]),
            doc_id,
            scheme,
            structured={"materials": uniq_m, "pollutants": uniq_p},
        )
    else:
        cells["material_and_pollutant"] = make_not_reported_cell(doc_id, scheme)

    # 5. evaluation_protocol (conditions + budgets + splits + sample size)
    conds = signals.get("budgets_and_conditions", [])
    if conds:
        by_kind = defaultdict(list)
        for c in conds:
            if c["value"] not in by_kind[c["kind"]]:
                by_kind[c["kind"]].append(c["value"])
        summary_parts = [f"{k}={', '.join(vs[:3])}" for k, vs in by_kind.items()]
        cells["evaluation_protocol"] = make_reported_cell(
            "; ".join(summary_parts),
            conds[:6],
            doc_id,
            scheme,
            structured=dict(by_kind),
        )
    else:
        cells["evaluation_protocol"] = make_not_reported_cell(doc_id, scheme)

    # 6. metric_and_unit
    metrics = signals.get("metrics", [])
    if metrics:
        formatted = []
        struct_metrics = []
        for m in metrics[:8]:
            u_str = f" {m['canonical_unit']}" if m["canonical_unit"] else ""
            formatted.append(f"{m['metric']}={m['raw_value']}{u_str}")
            struct_metrics.append({
                "metric": m["metric"],
                "raw_value": m["raw_value"],
                "numeric_value": m["numeric_value"],
                "raw_unit": m["raw_unit"],
                "canonical_unit": m["canonical_unit"],
                "source_document_id": doc_id,
                "paragraph_id": m["paragraph_id"],
                "pdf_page": m["pdf_page"] if scheme == "pdf_page" else None,
                "quote": m["quote"],
            })
        cells["metric_and_unit"] = make_reported_cell(
            "; ".join(formatted),
            metrics[:6],
            doc_id,
            scheme,
            structured=struct_metrics,
        )
    else:
        cells["metric_and_unit"] = make_not_reported_cell(doc_id, scheme)

    # 7. main_findings
    findings = signals.get("findings", [])
    if findings:
        # Determine dominant finding direction (prioritizing explicit negative/tradeoff claims if present)
        dirs = [f["direction"] for f in findings]
        if "negative_or_no_effect" in dirs and "positive_improvement" not in dirs:
            dom_dir = "negative_or_no_effect"
        elif "negative_or_no_effect" in dirs and "positive_improvement" in dirs:
            # Check if conclusion/last finding is negative or tradeoff
            last_dir = findings[-1]["direction"]
            dom_dir = last_dir if last_dir in ("negative_or_no_effect", "tradeoff_or_conditional") else "tradeoff_or_conditional"
        elif "positive_improvement" in dirs:
            dom_dir = "positive_improvement"
        elif "tradeoff_or_conditional" in dirs:
            dom_dir = "tradeoff_or_conditional"
        else:
            dom_dir = "neutral_descriptive"
        val = " ".join(x["text"] for x in findings[:2])
        cells["main_findings"] = make_reported_cell(
            val,
            findings[:3],
            doc_id,
            scheme,
            structured={"direction": dom_dir, "all_directions": dirs},
        )
    else:
        dom_dir = "not_reported"
        cells["main_findings"] = make_not_reported_cell(doc_id, scheme)

    # 8. assumptions_conditions
    assumps = signals.get("assumptions", [])
    if assumps:
        val = " ".join(x["text"] for x in assumps[:2])
        cells["assumptions_conditions"] = make_reported_cell(val, assumps[:2], doc_id, scheme)
    else:
        cells["assumptions_conditions"] = make_not_reported_cell(doc_id, scheme)

    # 9. limitations
    lims = signals.get("limitations", [])
    if lims:
        val = " ".join(x["text"] for x in lims[:2])
        cells["limitations"] = make_reported_cell(val, lims[:2], doc_id, scheme)
    else:
        cells["limitations"] = make_not_reported_cell(doc_id, scheme)

    # Optional custom workorder dimensions
    for dim in extra_dimensions:
        if dim in cells:
            continue
        dim_tokens = tokenize(dim.replace("_", " ").replace("-", " "))
        hits = []
        for p in doc["paragraphs"]:
            p_toks = tokenize(p["text"])
            if dim_tokens and (dim_tokens & p_toks):
                hits.append({
                    "paragraph_id": p["paragraph_id"],
                    "pdf_page": p.get("pdf_page"),
                    "quote": p["text"][:280],
                })
                if len(hits) >= 2:
                    break
        if hits:
            cells[dim] = make_reported_cell(hits[0]["quote"], hits, doc_id, scheme)
        else:
            cells[dim] = make_not_reported_cell(doc_id, scheme)

    # Build normalized comparability profile
    protocol_conds = {}
    budgets = {}
    for c in conds:
        k = c["kind"]
        if k in ("compute_or_cost_budget", "catalyst_dosage", "reaction_time"):
            budgets.setdefault(k, [])
            if c["value"] not in budgets[k]:
                budgets[k].append(c["value"])
        else:
            protocol_conds.setdefault(k, [])
            if c["value"] not in protocol_conds[k]:
                protocol_conds[k].append(c["value"])

    primary_metrics = [m for m in metrics if m["metric"] != "generic_measurement"] or metrics
    canon_metrics = sorted({m["metric"] for m in primary_metrics})
    canon_units = sorted({m["canonical_unit"] for m in primary_metrics if m["canonical_unit"] is not None})
    unit_fams = sorted({
        UNIT_FAMILIES.get(u, (f"custom:{u}", 1.0))[0]
        for u in canon_units
    })

    task_text = canon_paper.get("title", "") + " " + cells["research_question"]["value"]
    profile = {
        "task_terms": sorted(tokenize(task_text)),
        "datasets": sorted({x["canonical"] for x in dsets}),
        "materials": sorted({x["canonical"] for x in mats}),
        "pollutants": sorted({x["canonical"] for x in pols}),
        "metrics": canon_metrics,
        "units": canon_units,
        "unit_families": unit_fams,
        "protocol_conditions": protocol_conds,
        "budgets": budgets,
        "finding_direction": dom_dir,
    }

    return {
        "canonical_paper_id": canon_paper["canonical_paper_id"],
        "source_document_id": doc_id,
        "member_document_ids": canon_paper["member_document_ids"],
        "is_deduplicated_group": canon_paper["is_deduplicated_group"],
        "title": canon_paper["title"],
        "year": canon_paper["year"],
        "doi": canon_paper["doi"],
        "locator_scheme": scheme,
        "readability_status": readability,
        "out_of_scope_candidate": canon_paper.get("out_of_scope_candidate", False),
        "cells": cells,
        "comparability_profile": profile,
    }


def analyze_unit_compatibility(units_a, units_b):
    """Compare unit sets; distinguish convertible same-family units from incommensurable units."""
    set_a = {u for u in units_a if u != ""}
    set_b = {u for u in units_b if u != ""}
    if not set_a or not set_b:
        return {"compatible": True, "flag": None, "blocks_pooling": False, "detail": None}

    if set_a & set_b:
        return {"compatible": True, "flag": None, "blocks_pooling": False, "detail": f"Shared unit(s): {sorted(set_a & set_b)}"}

    fams_a = {UNIT_FAMILIES.get(u, (f"custom:{u}", 1.0))[0] for u in set_a}
    fams_b = {UNIT_FAMILIES.get(u, (f"custom:{u}", 1.0))[0] for u in set_b}
    shared_fams = fams_a & fams_b

    if shared_fams:
        return {
            "compatible": False,
            "convertible": True,
            "flag": "UNIT_MISMATCH",
            "blocks_pooling": False,
            "detail": (
                f"Different but convertible units in family {sorted(shared_fams)}: "
                f"{sorted(set_a)} vs {sorted(set_b)} (must normalize units before comparison)."
            ),
        }

    return {
        "compatible": False,
        "convertible": False,
        "flag": "UNIT_MISMATCH",
        "blocks_pooling": True,
        "detail": (
            f"Incommensurable physical units: {sorted(set_a)} ({sorted(fams_a)}) vs "
            f"{sorted(set_b)} ({sorted(fams_b)}); direct pooling/averaging is forbidden."
        ),
    }


def compare_pair(row_a, row_b):
    """Run two-level comparability audit and synthesis relation classification for two canonical papers."""
    pa = row_a["comparability_profile"]
    pb = row_b["comparability_profile"]
    id_a = row_a["source_document_id"]
    id_b = row_b["source_document_id"]

    flags = []
    blocking = False
    differences = []
    missing_conditions = []

    # Unreadable guard
    if row_a["readability_status"] == "unreadable" or row_b["readability_status"] == "unreadable":
        return {
            "pair": [id_a, id_b],
            "canonical_pair": [row_a["canonical_paper_id"], row_b["canonical_paper_id"]],
            "verdict": "non_comparable",
            "pooling_allowed": False,
            "flags": ["UNREADABLE_SOURCE"],
            "differences": ["At least one document failed text extraction ([UNREADABLE])."],
            "missing_conditions": [],
            "relation_type": "unattributable_contradiction",
            "relation_explanation": "Cannot compare because one or both documents are unreadable.",
        }

    # 1. Task comparability
    task_sim = jaccard(set(pa["task_terms"]), set(pb["task_terms"]))
    shared_anchors = bool(
        (set(pa["datasets"]) & set(pb["datasets"]))
        or (set(pa["pollutants"]) & set(pb["pollutants"]))
        or (set(pa["materials"]) & set(pb["materials"]))
        or (set(pa["metrics"]) & set(pb["metrics"]))
    )
    if task_sim < 0.04 and not shared_anchors:
        flags.append("INCOMPARABLE_TASK")
        blocking = True
        differences.append(
            f"Task/domain mismatch: negligible task lexical overlap (Jaccard={task_sim:.3f}) and no shared dataset/pollutant/metric."
        )

    # 2. Dataset / cohort comparability
    ds_a, ds_b = set(pa["datasets"]), set(pb["datasets"])
    if ds_a and ds_b:
        if not (ds_a & ds_b):
            flags.append("INCOMPARABLE_DATASET")
            blocking = True
            differences.append(f"Different datasets/cohorts: {id_a}={sorted(ds_a)} vs {id_b}={sorted(ds_b)}.")
    elif bool(ds_a) != bool(ds_b):
        missing_conditions.append(
            f"dataset_or_cohort reported in {id_a if ds_a else id_b} but [NOT_REPORTED] in {id_b if ds_a else id_a}."
        )

    # 3. Pollutant / dye comparability (explicitly required by organizer v2)
    pol_a, pol_b = set(pa["pollutants"]), set(pb["pollutants"])
    if pol_a and pol_b:
        if not (pol_a & pol_b):
            flags.append("INCOMPARABLE_POLLUTANT_OR_DYE")
            blocking = True
            differences.append(f"Different target pollutants/dyes: {id_a}={sorted(pol_a)} vs {id_b}={sorted(pol_b)}.")
    elif bool(pol_a) != bool(pol_b):
        missing_conditions.append(
            f"pollutant/dye reported in {id_a if pol_a else id_b} but [NOT_REPORTED] in {id_b if pol_a else id_a}."
        )

    # 4. Material comparability
    mat_a, mat_b = set(pa["materials"]), set(pb["materials"])
    if mat_a and mat_b and not (mat_a & mat_b):
        flags.append("INCOMPARABLE_MATERIAL")
        differences.append(f"Different materials/catalysts: {id_a}={sorted(mat_a)} vs {id_b}={sorted(mat_b)}.")

    # 5. Metric comparability
    met_a = {m for m in pa["metrics"] if m != "generic_measurement"}
    met_b = {m for m in pb["metrics"] if m != "generic_measurement"}
    if met_a and met_b:
        if not (met_a & met_b):
            flags.append("INCOMPARABLE_METRIC")
            blocking = True
            differences.append(f"Different evaluation metrics: {id_a}={sorted(met_a)} vs {id_b}={sorted(met_b)}.")
    elif bool(met_a) != bool(met_b):
        missing_conditions.append(
            f"Primary metric reported in {id_a if met_a else id_b} but [NOT_REPORTED] in {id_b if met_a else id_a}."
        )

    # 6. Unit compatibility & normalization
    unit_res = analyze_unit_compatibility(pa["units"], pb["units"])
    if unit_res["flag"]:
        flags.append(unit_res["flag"])
        if unit_res["blocks_pooling"]:
            blocking = True
        differences.append(unit_res["detail"])

    # 7. Evaluation protocol / physical conditions
    prot_a, prot_b = pa["protocol_conditions"], pb["protocol_conditions"]
    for ck in sorted(set(prot_a.keys()) | set(prot_b.keys())):
        va = set(v.lower() for v in prot_a.get(ck, []))
        vb = set(v.lower() for v in prot_b.get(ck, []))
        if va and vb:
            if not (va & vb):
                if "PROTOCOL_DIVERGENCE" not in flags:
                    flags.append("PROTOCOL_DIVERGENCE")
                differences.append(
                    f"Protocol/condition '{ck}' differs: {id_a}={prot_a[ck]} vs {id_b}={prot_b[ck]}."
                )
        elif bool(va) != bool(vb):
            missing_conditions.append(
                f"Condition '{ck}' reported in {id_a if va else id_b} but [NOT_REPORTED] in {id_b if va else id_a}."
            )

    # 8. Budget comparability (compute, cost, catalyst dosage, reaction time)
    bud_a, bud_b = pa["budgets"], pb["budgets"]
    for bk in sorted(set(bud_a.keys()) | set(bud_b.keys())):
        va = set(v.lower() for v in bud_a.get(bk, []))
        vb = set(v.lower() for v in bud_b.get(bk, []))
        if va and vb:
            if not (va & vb):
                if "INCOMPARABLE_BUDGET" not in flags:
                    flags.append("INCOMPARABLE_BUDGET")
                differences.append(
                    f"Budget/resource '{bk}' differs: {id_a}={bud_a[bk]} vs {id_b}={bud_b[bk]}."
                )
        elif bool(va) != bool(vb):
            missing_conditions.append(
                f"Budget '{bk}' reported in {id_a if va else id_b} but [NOT_REPORTED] in {id_b if va else id_a}."
            )

    # Overall comparability verdict
    if blocking:
        verdict = "non_comparable"
        pooling_allowed = False
    elif flags or missing_conditions:
        verdict = "subset_or_conditional_comparable"
        pooling_allowed = False
    else:
        verdict = "directly_comparable"
        pooling_allowed = True

    # Cross-document consensus / complementarity / contradiction classification
    dir_a = pa["finding_direction"]
    dir_b = pb["finding_direction"]
    opposing = {dir_a, dir_b} == {"positive_improvement", "negative_or_no_effect"}
    aligned = (dir_a == dir_b) and dir_a in ("positive_improvement", "negative_or_no_effect")

    if "INCOMPARABLE_TASK" in flags:
        rel_type = "complementary"
        rel_exp = "Papers address distinct tasks/domains; treat separately without pooling."
    elif opposing:
        if verdict == "directly_comparable":
            rel_type = "direct_contradiction_same_setting"
            rel_exp = (
                f"Direct contradiction under comparable settings: {id_a} reports '{dir_a}' while "
                f"{id_b} reports '{dir_b}' with no blocking setting differences detected."
            )
        elif differences:
            rel_type = "conditional_divergence_different_setting"
            rel_exp = (
                f"Conditional divergence (NOT a pure same-setting contradiction): {id_a} reports '{dir_a}' "
                f"while {id_b} reports '{dir_b}', attributable to setting differences: "
                + " ".join(differences)
            )
        else:
            rel_type = "unattributable_contradiction"
            rel_exp = (
                f"[UNATTRIBUTABLE_CONFLICT] {id_a} reports '{dir_a}' while {id_b} reports '{dir_b}', "
                f"but key setting details are unreported: " + " ".join(missing_conditions)
            )
    elif aligned and verdict == "directly_comparable":
        rel_type = "consensus"
        rel_exp = f"Consensus ({dir_a}) across two distinct canonical papers under directly comparable settings."
    elif aligned and not blocking:
        rel_type = "conditional_consensus_or_complement"
        rel_exp = (
            f"Directionally aligned ({dir_a}), but operating under non-identical or partially unreported conditions: "
            + " ".join(differences + missing_conditions)
        )
    else:
        rel_type = "complementary"
        rel_exp = (
            "Complementary or distinct-regime findings; retain separately without cross-setting pooling."
            + ((" Key differences: " + " ".join(differences)) if differences else "")
        )

    return {
        "pair": [id_a, id_b],
        "canonical_pair": [row_a["canonical_paper_id"], row_b["canonical_paper_id"]],
        "verdict": verdict,
        "pooling_allowed": pooling_allowed,
        "flags": flags,
        "differences": differences,
        "missing_conditions": missing_conditions,
        "directions": {id_a: dir_a, id_b: dir_b},
        "relation_type": rel_type,
        "relation_explanation": rel_exp,
    }


def compute_comparable_clusters(rows, pairwise):
    """Find connected subsets of directly_comparable canonical papers."""
    adj = defaultdict(set)
    for p in pairwise:
        if p["verdict"] == "directly_comparable":
            a, b = p["pair"]
            adj[a].add(b)
            adj[b].add(a)

    visited = set()
    clusters = []
    c_idx = 0
    for r in rows:
        did = r["source_document_id"]
        if did in visited:
            continue
        comp = []
        stack = [did]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            comp.append(cur)
            for nb in sorted(adj[cur]):
                if nb not in visited:
                    stack.append(nb)
        comp.sort()
        c_idx += 1
        clusters.append({
            "cluster_id": f"SUBSET_{c_idx:02d}",
            "source_document_ids": comp,
            "pooling_allowed": len(comp) >= 2,
            "note": (
                "Directly comparable subset; quantitative synthesis permitted within this subset only."
                if len(comp) >= 2
                else "Singleton paper (not directly comparable to other papers); retain standalone without pooling."
            ),
        })
    return clusters


def render_markdown_matrix(matrix_data):
    """Render readable Markdown comparison matrix, comparability table, and conflict ledger."""
    lines = []
    lines.append("# Multi-Document Comparison Matrix & Synthesis Audit")
    lines.append("")
    lines.append(f"- **Case ID**: `{matrix_data['case_id']}`")
    lines.append(f"- **Total Ingested Files**: {matrix_data['corpus_summary']['total_ingested_documents']}")
    lines.append(f"- **Distinct Canonical Papers**: {matrix_data['corpus_summary']['distinct_canonical_papers']}")
    lines.append(f"- **Deduplicated Multi-Format Groups**: {len(matrix_data['deduplication_ledger'])}")
    lines.append("")

    if matrix_data["deduplication_ledger"]:
        lines.append("## 1. Same-Paper Deduplication Guard (`SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION`)")
        lines.append("")
        for dg in matrix_data["deduplication_ledger"]:
            lines.append(
                f"- `{dg['canonical_paper_id']}`: primary=`{dg['primary_document_id']}`, "
                f"merged_members={dg['member_document_ids']}, reasons={dg['dedup_reasons']} "
                f"— **counted as ONE study, never cross-paper corroboration.**"
            )
        lines.append("")

    lines.append("## 2. Common-Field Comparison Matrix")
    lines.append("")
    dims = matrix_data["dimensions"]
    header = ["Paper (`source_document_id`)"] + dims
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in matrix_data["rows"]:
        did = row["source_document_id"]
        row_cells = [f"`{did}` ({row['locator_scheme']})"]
        for d in dims:
            cell = row["cells"].get(d, {})
            val = str(cell.get("value", "[NOT_REPORTED]")).replace("|", "/").replace("\n", " ")
            if len(val) > 140:
                val = val[:137] + "..."
            pid = cell.get("paragraph_id")
            if pid and cell.get("status") == "reported":
                page_suffix = f" p.{cell['pdf_page']}" if cell.get("pdf_page") else ""
                val = f"{val} `[{did} | {pid}{page_suffix}]`"
            row_cells.append(val)
        lines.append("| " + " | ".join(row_cells) + " |")
    lines.append("")

    lines.append("## 3. Pairwise Comparability Gate & Pooling Rules")
    lines.append("")
    if matrix_data["pairwise_comparability"]:
        lines.append("| Paper Pair | Verdict | Pooling Allowed | Flags | Key Differences |")
        lines.append("| --- | --- | --- | --- | --- |")
        for p in matrix_data["pairwise_comparability"]:
            pair_s = f"`{p['pair'][0]}` vs `{p['pair'][1]}`"
            flags_s = ", ".join(p["flags"]) if p["flags"] else "NONE"
            diffs_s = " ".join(p["differences"] + p["missing_conditions"]).replace("|", "/") or "None detected"
            if len(diffs_s) > 200:
                diffs_s = diffs_s[:197] + "..."
            lines.append(
                f"| {pair_s} | `{p['verdict']}` | {'YES' if p['pooling_allowed'] else 'NO'} | {flags_s} | {diffs_s} |"
            )
    else:
        lines.append("_No paper pairs available (`[SINGLE_PAPER_ONLY]`)._")
    lines.append("")

    lines.append("## 4. Cross-Document Consensus, Complementarity & Contradiction Ledger")
    lines.append("")
    if matrix_data["synthesis_ledger"]:
        lines.append("| Relation ID | Type | Papers | Explanation |")
        lines.append("| --- | --- | --- | --- |")
        for item in matrix_data["synthesis_ledger"]:
            papers_s = ", ".join(f"`{x}`" for x in item["papers"])
            exp = item["explanation"].replace("|", "/")
            lines.append(f"| `{item['relation_id']}` | `{item['relation_type']}` | {papers_s} | {exp} |")
    else:
        lines.append("_No cross-document relations possible with fewer than 2 canonical papers._")
    lines.append("")

    if matrix_data["unreported_register"] or matrix_data["warnings"]:
        lines.append("## 5. Unreported Conditions & Warnings")
        lines.append("")
        for u in matrix_data["unreported_register"]:
            lines.append(f"- `{u['source_document_id']}` -> `{u['field']}`: `{u['marker']}`")
        for w in matrix_data["warnings"]:
            lines.append(f"- WARNING: {w}")
        lines.append("")

    return "\n".join(lines) + "\n"


def build_early_checkpoint(matrix_data, case_brief):
    """Build an honest Harbor-compliant early checkpoint result.json satisfying output_contract."""
    case_id = case_brief.get("case_id", matrix_data.get("case_id", "UNKNOWN_CASE_ID"))
    required_keys = case_brief.get("required_contract_keys", [])

    sources = []
    for row in matrix_data["rows"]:
        sources.append({
            "canonical_paper_id": row["canonical_paper_id"],
            "source_document_id": row["source_document_id"],
            "member_document_ids": row["member_document_ids"],
            "title": row["title"],
            "year": row["year"],
            "doi": row["doi"],
            "locator_scheme": row["locator_scheme"],
            "readability_status": row["readability_status"],
        })

    uncertainty = [
        "Stage-2 deterministic extraction checkpoint; awaiting Stage-3 deep analytical synthesis and Stage-4 strict grounding verification."
    ]
    for w in matrix_data.get("warnings", []):
        uncertainty.append(w)
    if matrix_data.get("unreported_register"):
        uncertainty.append(
            f"{len(matrix_data['unreported_register'])} cell(s) explicitly marked [NOT_REPORTED] or [UNREADABLE]."
        )

    non_comp_count = sum(
        1 for p in matrix_data["pairwise_comparability"] if p["verdict"] == "non_comparable"
    )
    if non_comp_count:
        uncertainty.append(
            f"{non_comp_count} paper pair(s) flagged non_comparable; quantitative pooling is forbidden across incompatible settings."
        )

    is_single = matrix_data["corpus_summary"]["distinct_canonical_papers"] < 2
    status = "partial"

    checkpoint = {
        "case_id": case_id,
        "status": status,
        "status_reason": (
            "[SINGLE_PAPER_ONLY] Fewer than 2 distinct canonical papers available."
            if is_single
            else "Early deterministic Stage-2 checkpoint saved to protect execution budget; ready for Stage-3 refinement."
        ),
        "independent_paper_count": matrix_data["corpus_summary"]["distinct_canonical_papers"],
        "deduplication_ledger": matrix_data["deduplication_ledger"],
        "comparison_matrix": matrix_data["rows"],
        "comparability_audit": {
            "comparable_clusters": matrix_data["comparable_clusters"],
            "pairwise_comparability": matrix_data["pairwise_comparability"],
        },
        "synthesis_findings": matrix_data["synthesis_ledger"],
        "unreported_and_noncomparable_conditions": {
            "unreported_fields": matrix_data["unreported_register"],
            "non_comparable_pairs": [
                p for p in matrix_data["pairwise_comparability"] if not p["pooling_allowed"]
            ],
        },
        "sources": sources,
        "uncertainty": uncertainty,
        "change_records": [
            {
                "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "stage": "stage2_checkpoint",
                "action": "Generated deterministic multi-document comparison matrix, comparability gate, and conflict ledger.",
            }
        ],
    }

    # Ensure EVERY key declared in output_contract is present at top level!
    summary_text = (
        f"Indexed {matrix_data['corpus_summary']['distinct_canonical_papers']} distinct canonical paper(s) "
        f"(from {matrix_data['corpus_summary']['total_ingested_documents']} file(s)). "
        f"Detected {len(matrix_data['synthesis_ledger'])} pairwise synthesis relation(s) and "
        f"{non_comp_count} non-comparable pair(s) where quantitative pooling is blocked."
    )
    key_defaults = {
        "summary": summary_text,
        "answer": summary_text,
        "synthesis_report": summary_text,
        "executive_summary": summary_text,
        "matrix": matrix_data["rows"],
        "comparison_table": matrix_data["rows"],
        "common_field_matrix": matrix_data["rows"],
        "comparability": checkpoint["comparability_audit"],
        "comparability_matrix": matrix_data["pairwise_comparability"],
        "comparable_subsets": matrix_data["comparable_clusters"],
        "conflicts": [
            x for x in matrix_data["synthesis_ledger"]
            if "contradiction" in x["relation_type"] or "divergence" in x["relation_type"]
        ],
        "consensus": [
            x for x in matrix_data["synthesis_ledger"]
            if "consensus" in x["relation_type"]
        ],
        "evidence": [
            {
                "source_document_id": r["source_document_id"],
                "paragraph_id": c["paragraph_id"],
                "field": fname,
                "quote": c["quote"],
            }
            for r in matrix_data["rows"]
            for fname, c in r["cells"].items()
            if c.get("status") == "reported" and c.get("paragraph_id")
        ],
        "limitations": [
            {
                "source_document_id": r["source_document_id"],
                "paragraph_id": r["cells"]["limitations"]["paragraph_id"],
                "value": r["cells"]["limitations"]["value"],
            }
            for r in matrix_data["rows"]
        ],
        "gaps": matrix_data["unreported_register"],
        "evidence_gaps": matrix_data["unreported_register"],
    }

    for req_key in required_keys:
        if req_key not in checkpoint:
            low = req_key.lower()
            if req_key in key_defaults:
                checkpoint[req_key] = key_defaults[req_key]
            elif low in key_defaults:
                checkpoint[req_key] = key_defaults[low]
            elif "matrix" in low or "table" in low:
                checkpoint[req_key] = matrix_data["rows"]
            elif "comparab" in low:
                checkpoint[req_key] = checkpoint["comparability_audit"]
            elif "conflict" in low or "contradict" in low or "diverg" in low:
                checkpoint[req_key] = key_defaults["conflicts"]
            elif "consens" in low or "synth" in low or "finding" in low:
                checkpoint[req_key] = matrix_data["synthesis_ledger"]
            elif "evid" in low or "source" in low or "provenance" in low:
                checkpoint[req_key] = key_defaults["evidence"]
            else:
                checkpoint[req_key] = {
                    "status": "checkpoint_pending_refinement",
                    "summary": summary_text,
                }

    return checkpoint


def merge_incremental_index(base_index, append_index):
    """Merge a newly indexed corpus_index into an existing corpus_index without duplicating existing doc IDs."""
    existing_ids = {d["source_document_id"] for d in base_index.get("documents", [])}
    merged_docs = list(base_index.get("documents", []))
    merged_canon = list(base_index.get("canonical_papers", []))
    next_num = len(merged_canon) + 1

    new_docs_by_id = {d["source_document_id"]: d for d in append_index.get("documents", [])}
    for cp in append_index.get("canonical_papers", []):
        prim_id = cp["primary_document_id"]
        if prim_id in existing_ids:
            continue
        new_cp = dict(cp)
        new_cp["canonical_paper_id"] = f"PAPER_{next_num:02d}"
        next_num += 1
        merged_canon.append(new_cp)
        for mid in cp.get("member_document_ids", [prim_id]):
            if mid not in existing_ids and mid in new_docs_by_id:
                d_copy = dict(new_docs_by_id[mid])
                d_copy["canonical_paper_id"] = new_cp["canonical_paper_id"]
                merged_docs.append(d_copy)
                existing_ids.add(mid)

    merged = dict(base_index)
    merged["documents"] = merged_docs
    merged["canonical_papers"] = merged_canon
    merged["duplicate_groups"] = list(base_index.get("duplicate_groups", [])) + list(
        append_index.get("duplicate_groups", [])
    )
    stats = dict(base_index.get("corpus_stats", {}))
    stats["total_ingested_documents"] = len(merged_docs)
    stats["distinct_canonical_papers"] = len(merged_canon)
    stats["duplicate_groups_count"] = len(merged["duplicate_groups"])
    merged["corpus_stats"] = stats
    return merged


def main():
    ap = argparse.ArgumentParser(
        description="Stage 2: Cross-document common-field matrix, comparability gate, and conflict analyzer."
    )
    ap.add_argument("--corpus-index", default="/app/work/corpus_index.json", help="Path to Stage-1 corpus_index.json")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="Path to Stage-1 case_brief.json")
    ap.add_argument("--out-json", default="/app/work/comparison_matrix.json", help="Output path for comparison_matrix.json")
    ap.add_argument("--out-md", default="/app/work/comparison_matrix.md", help="Output path for comparison_matrix.md")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write early Harbor-compliant result.json checkpoint")
    ap.add_argument("--dimensions-file", default=None, help="Optional path to comparison_rubric.json")
    ap.add_argument("--append-index", default=None, help="Optional path to incremental new_corpus_index.json to append")
    ap.add_argument("--include-duplicates", action="store_true", help="Include deduplicated duplicate files as extra rows (off by default)")
    args = ap.parse_args()

    corpus_index = read_json(args.corpus_index)
    case_brief = read_json(args.case_brief) if args.case_brief and os.path.isfile(args.case_brief) else {}

    if args.append_index and os.path.isfile(args.append_index):
        append_idx = read_json(args.append_index)
        corpus_index = merge_incremental_index(corpus_index, append_idx)

    docs_by_id = {d["source_document_id"]: d for d in corpus_index.get("documents", [])}
    canonical_papers = corpus_index.get("canonical_papers", [])

    # Combine standard dimensions with any rubric/workorder dimensions
    extra_dims = []
    if args.dimensions_file and os.path.isfile(args.dimensions_file):
        rubric = read_json(args.dimensions_file)
        for cf in rubric.get("common_fields", []):
            fid = cf.get("id")
            if fid and fid not in CORE_DIMENSIONS and fid not in extra_dims:
                extra_dims.append(fid)
    for wd in case_brief.get("workorder_dimensions", []):
        norm_wd = re.sub(r"[^a-zA-Z0-9_]+", "_", wd.strip().lower()).strip("_")
        if norm_wd and norm_wd not in CORE_DIMENSIONS and norm_wd not in extra_dims:
            extra_dims.append(norm_wd)

    all_dimensions = CORE_DIMENSIONS + extra_dims

    rows = []
    if args.include_duplicates:
        for d in corpus_index.get("documents", []):
            pseudo_cp = {
                "canonical_paper_id": d.get("canonical_paper_id", "PAPER_XX"),
                "primary_document_id": d["source_document_id"],
                "member_document_ids": [d["source_document_id"]],
                "is_deduplicated_group": False,
                "title": d["metadata"]["title"],
                "year": d["metadata"]["year"],
                "doi": d["metadata"]["doi"],
                "out_of_scope_candidate": False,
            }
            rows.append(build_paper_row(pseudo_cp, d, extra_dims))
    else:
        for cp in canonical_papers:
            prim_doc = docs_by_id[cp["primary_document_id"]]
            rows.append(build_paper_row(cp, prim_doc, extra_dims))

    # Pairwise comparability & synthesis classification
    pairwise = []
    synthesis_ledger = []
    rel_counter = 0
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            res = compare_pair(rows[i], rows[j])
            pairwise.append(res)
            rel_counter += 1
            ev_refs = []
            for r in (rows[i], rows[j]):
                fc = r["cells"]["main_findings"]
                ev_refs.append({
                    "source_document_id": r["source_document_id"],
                    "paragraph_id": fc.get("paragraph_id"),
                    "pdf_page": fc.get("pdf_page"),
                    "quote": fc.get("quote"),
                    "direction": r["comparability_profile"]["finding_direction"],
                })
            synthesis_ledger.append({
                "relation_id": f"SYN_{rel_counter:02d}",
                "relation_type": res["relation_type"],
                "papers": res["pair"],
                "canonical_papers": res["canonical_pair"],
                "comparability_verdict": res["verdict"],
                "pooling_allowed": res["pooling_allowed"],
                "comparability_flags": res["flags"],
                "attributed_differences": res["differences"],
                "missing_conditions": res["missing_conditions"],
                "explanation": res["relation_explanation"],
                "evidence": ev_refs,
            })

    comparable_clusters = compute_comparable_clusters(rows, pairwise)

    # Register every unreported or unreadable cell
    unreported_register = []
    for r in rows:
        for dim, cell in r["cells"].items():
            if cell["status"] in ("not_reported", "unreadable"):
                unreported_register.append({
                    "source_document_id": r["source_document_id"],
                    "canonical_paper_id": r["canonical_paper_id"],
                    "field": dim,
                    "marker": cell["value"],
                    "status": cell["status"],
                })

    warnings = list(corpus_index.get("warnings", []))
    if len(rows) < 2:
        msg = "[SINGLE_PAPER_ONLY] Comparison matrix has fewer than 2 distinct canonical papers; multi-document synthesis is incomplete."
        if msg not in warnings:
            warnings.append(msg)

    matrix_data = {
        "schema_version": "1.0.0",
        "case_id": case_brief.get("case_id", corpus_index.get("case_id", "UNKNOWN_CASE_ID")),
        "corpus_summary": corpus_index.get("corpus_stats", {}),
        "dimensions": all_dimensions,
        "deduplication_ledger": corpus_index.get("duplicate_groups", []),
        "out_of_scope_candidates": corpus_index.get("out_of_scope_candidates", []),
        "label_mismatches": corpus_index.get("label_mismatches", []),
        "rows": rows,
        "comparable_clusters": comparable_clusters,
        "pairwise_comparability": pairwise,
        "synthesis_ledger": synthesis_ledger,
        "unreported_register": unreported_register,
        "warnings": warnings,
    }

    write_json_lf(args.out_json, matrix_data)
    md_text = render_markdown_matrix(matrix_data)
    write_text_lf(args.out_md, md_text)

    ckpt_msg = ""
    if args.init_checkpoint:
        ckpt = build_early_checkpoint(matrix_data, case_brief)
        write_json_lf(args.init_checkpoint, ckpt)
        ckpt_msg = f" | checkpoint={args.init_checkpoint}"

    print(
        f"[cross_doc_matrix_engine] OK | rows={len(rows)} | pairs={len(pairwise)} | "
        f"clusters={len(comparable_clusters)} | unreported_cells={len(unreported_register)} | "
        f"out_json={args.out_json} | out_md={args.out_md}{ckpt_msg}"
    )


if __name__ == "__main__":
    main()
