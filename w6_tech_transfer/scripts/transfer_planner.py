#!/usr/bin/env python3
"""Stage 2: Audience Profiling, Content Retention Triage, Locked Glossary,
Multi-Genre Structural Blueprint & Early Checkpoint Scaffolding.

Consumes case_brief.json + source_ledger.json + genre_profiles.json +
claim_calibration_ladder.json and produces:
  1. transfer_plan.json (audience profile, P0/P1/P2 triage, epistemic guardrails,
     section-by-section blueprint)
  2. locked_glossary.json (pre-seeded terminology & first-use acronym table)
  3. paragraph_traceability.json scaffold
  4. change_log.json scaffold (pre-populated with P2 drops & anomaly flags)
  5. Honest Stage-2 early checkpoint result.json preserving exact case_id and
     every required output_contract field.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RESOURCES_DIR = SCRIPT_DIR.parent / "resources"


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def classify_block_priority(
    block: Dict[str, Any],
    block_facts: List[Dict[str, Any]],
    retention_weights: Dict[str, str],
    confidential_locators: set,
) -> Dict[str, Any]:
    sec = block.get("section", "body")
    loc = block["locator"]
    is_conf = loc in confidential_locators
    fact_types = {f["fact_type"] for f in block_facts}

    if is_conf:
        tier = "P0_MUST_KEEP"
        reason = "Contains confidential/unpublished marker; requires redaction gate and author sign-off."
    elif sec in ("boilerplate", "references"):
        tier = retention_weights.get("funding_author_boilerplate", "P2_DROPPABLE")
        reason = f"Section '{sec}' is auxiliary metadata/boilerplate for target translational genre."
    elif sec in ("limitations", "conclusion", "abstract", "results"):
        tier = "P0_MUST_KEEP"
        reason = f"Core '{sec}' block containing primary findings, numbers, or boundaries."
    elif "qualifier_or_limitation" in fact_types or "sample_size" in fact_types or "statistical_metric" in fact_types:
        tier = "P0_MUST_KEEP"
        reason = "Contains mandatory qualifier, sample size, or statistical validity anchor."
    elif "metric_with_unit" in fact_types and block.get("has_baseline_cue"):
        tier = "P0_MUST_KEEP"
        reason = "Contains quantitative measurement paired with comparison baseline."
    elif sec == "methods":
        tier = retention_weights.get("step_by_step_protocol_parameters", "P1_COMPRESSIBLE")
        reason = "Method block: preserve core idea & sample/operating scope, compress procedural minutiae."
    elif sec in ("introduction", "discussion"):
        tier = "P1_COMPRESSIBLE"
        reason = f"Context/discussion block ('{sec}'): compress redundancy while keeping core bottleneck/caveats."
    else:
        tier = "P0_MUST_KEEP" if block_facts else "P1_COMPRESSIBLE"
        reason = "Contains structured facts." if block_facts else "General prose block; adapt or compress cleanly."

    return {
        "block_id": block["block_id"],
        "locator": loc,
        "section": sec,
        "priority_tier": tier,
        "confidential_flag": is_conf,
        "fact_ids": [f["fact_id"] for f in block_facts],
        "triage_reason": reason,
        "excerpt": block["text"][:180],
    }


def classify_fact_priority(
    fact: Dict[str, Any],
    retention_weights: Dict[str, str],
) -> str:
    ft = fact["fact_type"]
    sec = fact.get("section", "body")
    if ft in ("sample_size", "qualifier_or_limitation", "statistical_metric"):
        return "P0_MUST_KEEP"
    if ft == "metric_with_unit":
        if sec in ("abstract", "results", "conclusion", "limitations") or fact.get("has_baseline") or fact.get("has_limitation"):
            return retention_weights.get("headline_metrics_units_baselines", "P0_MUST_KEEP")
        if sec == "methods":
            return retention_weights.get("step_by_step_protocol_parameters", "P1_COMPRESSIBLE")
        return "P0_MUST_KEEP"
    return "P1_COMPRESSIBLE"


def map_sections_to_blueprint(
    genre_def: Dict[str, Any],
    target_lang: str,
    block_triage: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Map source blocks into the target genre's required structural sections."""
    sections = genre_def.get("required_sections", [])
    blueprint: List[Dict[str, Any]] = []

    # Heuristic affinity between target section IDs and source sections
    affinity: Dict[str, List[str]] = {
        "hook_and_takeaway": ["abstract", "conclusion", "body"],
        "headline_and_lead": ["abstract", "conclusion", "body"],
        "executive_summary": ["abstract", "conclusion", "body"],
        "value_proposition": ["abstract", "introduction", "body"],
        "objective_and_background": ["abstract", "introduction", "body"],
        "background_and_pain_point": ["introduction", "abstract", "body"],
        "why_it_matters": ["introduction", "abstract", "discussion"],
        "context_and_method": ["introduction", "methods", "body"],
        "innovation_and_breakthrough": ["abstract", "results", "conclusion"],
        "how_it_works": ["methods", "body"],
        "methods_and_scope": ["methods", "body"],
        "technical_route_and_foundation": ["methods", "results"],
        "technical_advantage": ["methods", "results"],
        "key_evidence": ["results", "table", "abstract"],
        "key_results": ["results", "table", "abstract"],
        "evidence_and_metrics": ["results", "table", "abstract"],
        "metrics_and_benchmarks": ["results", "table"],
        "validation_and_trl": ["results", "methods", "limitations"],
        "boundaries_and_outlook": ["limitations", "discussion", "conclusion"],
        "risks_boundaries_and_plan": ["limitations", "discussion", "conclusion"],
        "applicability_and_limits": ["limitations", "discussion", "methods"],
        "implications_and_actions": ["discussion", "conclusion", "limitations"],
        "caveats_and_source": ["limitations", "conclusion", "discussion"],
        "conclusions_and_limitations": ["conclusion", "limitations", "discussion"],
        "ip_and_collaboration": ["limitations", "boilerplate", "discussion"],
    }

    non_drop = [b for b in block_triage if b["priority_tier"] != "P2_DROPPABLE"]

    for idx, sec_def in enumerate(sections, start=1):
        sec_id = sec_def["id"]
        pref_secs = affinity.get(sec_id, ["body", "abstract", "results"])
        matched_blocks = [
            b for b in non_drop
            if b["section"] in pref_secs or (b["confidential_flag"] and "ip" in sec_id)
        ]
        if not matched_blocks and non_drop:
            # Fallback: distribute proportionally so no section is empty of source pointers
            matched_blocks = non_drop[: min(3, len(non_drop))]

        title = sec_def["title_zh"] if target_lang == "zh" else (
            f"{sec_def['title_zh']} / {sec_def['title_en']}" if target_lang == "bilingual" else sec_def["title_en"]
        )
        p0_fact_ids = []
        for b in matched_blocks:
            for fid in b["fact_ids"]:
                if fid not in p0_fact_ids:
                    p0_fact_ids.append(fid)

        blueprint.append(
            {
                "section_index": idx,
                "section_id": sec_id,
                "suggested_paragraph_id": f"T-P{idx:02d}",
                "heading": title,
                "goal": sec_def["goal"],
                "mapped_source_blocks": [b["block_id"] for b in matched_blocks[:8]],
                "mapped_source_locators": [b["locator"] for b in matched_blocks[:8]],
                "candidate_fact_ids": p0_fact_ids[:15],
            }
        )
    return blueprint


def build_locked_glossary(
    ledger: Dict[str, Any],
    target_lang: str,
) -> Dict[str, Any]:
    entries: List[Dict[str, Any]] = []
    for idx, acr_obj in enumerate(ledger.get("acronyms", []), start=1):
        acr = acr_obj["acronym"]
        src_exp = acr_obj.get("source_expansion")
        defined = bool(acr_obj.get("defined_in_source"))
        if src_exp:
            if target_lang == "en":
                first_use = f"{src_exp} ({acr})"
                locked_term = f"{src_exp} ({acr})"
            else:
                first_use = f"{src_exp}（{acr}）"
                locked_term = acr
            gloss = f"Translate/explain '{src_exp}' clearly for target audience at first mention."
            needs_confirm = False
        else:
            first_use = f"[NEEDS_EXPANSION:{acr}] ({acr})"
            locked_term = acr
            gloss = f"Acronym '{acr}' was NOT expanded in source; verify canonical full name or flag [HUMAN_CONFIRM]."
            needs_confirm = True

        entries.append(
            {
                "term_id": f"TERM-{idx:03d}",
                "acronym": acr,
                "source_term": src_exp or acr,
                "defined_in_source": defined,
                "first_use_expansion": first_use,
                "locked_target_term": locked_term,
                "forbidden_synonyms": [],
                "audience_gloss": gloss,
                "source_locators": acr_obj.get("locators", []),
                "needs_author_confirm": needs_confirm,
            }
        )

    return {
        "schema_version": "1.0.0",
        "case_id": ledger.get("case_id"),
        "target_language": target_lang,
        "policy": "One canonical target expression per concept; expand every technical acronym on first use.",
        "entries": entries,
    }


def render_glossary_md(glossary: Dict[str, Any]) -> str:
    lines = [
        "# Locked Terminology & Acronym Glossary",
        "",
        f"- **Case ID**: `{glossary.get('case_id', '')}`",
        f"- **Policy**: {glossary.get('policy', '')}",
        "",
        "| Term ID | Acronym | Source Term | First-Use Expansion | Locked Target Term | Forbidden Synonyms | Audience Gloss | Author Confirm |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in glossary.get("entries", []):
        forb = "; ".join(e.get("forbidden_synonyms") or []) or "—"
        lines.append(
            f"| `{e.get('term_id', '')}` | `{e.get('acronym', '') or '—'}` | "
            f"{str(e.get('source_term', '')).replace('|', '/')} | "
            f"{str(e.get('first_use_expansion', '')).replace('|', '/')} | "
            f"{str(e.get('locked_target_term', '')).replace('|', '/')} | "
            f"{forb.replace('|', '/')} | "
            f"{str(e.get('audience_gloss', '')).replace('|', '/')} | "
            f"`{bool(e.get('needs_author_confirm'))}` |"
        )
    if not glossary.get("entries"):
        lines.append("| — | — | No domain-specific acronyms detected | — | — | — | — | `false` |")
    lines.append("")
    return "\n".join(lines)


def build_early_checkpoint(
    brief: Dict[str, Any],
    ledger: Dict[str, Any],
    plan: Dict[str, Any],
    output_dir: Path,
    manuscript_filename: str,
    glossary_path: Path,
    trace_path: Path,
    changelog_path: Path,
) -> Dict[str, Any]:
    """Build a schema-valid honest Stage-2 partial checkpoint for /app/output/result.json."""
    uncertainty_items: List[str] = [
        "Stage-2 early checkpoint: translational manuscript drafting and Stage-4 strict verification are still in progress."
    ]
    human_confirm: List[Dict[str, Any]] = []
    for anom in ledger.get("anomalies", []):
        uncertainty_items.append(f"[{anom['code']}] ({anom['locator']}): {anom['detail']}")
        human_confirm.append(
            {
                "item_id": anom["anomaly_id"],
                "category": anom["code"],
                "locator": anom["locator"],
                "question": anom["detail"],
                "recommended_action": anom["recommended_action"],
                "status": "pending_author_confirmation",
            }
        )

    sources_list = [
        {
            "source_id": s["source_id"],
            "file": s["file"],
            "backend": s["backend"],
            "block_count": s["block_count"],
        }
        for s in ledger.get("sources", [])
    ]

    artifacts = {
        "target_manuscript": str(output_dir / manuscript_filename),
        "locked_glossary_json": str(glossary_path),
        "paragraph_traceability_json": str(trace_path),
        "change_log_json": str(changelog_path),
    }

    result: Dict[str, Any] = {
        "case_id": brief["case_id"],
        "status": "partial",
        "target_genre": brief["target_genre"],
        "target_audience": brief["target_audience"],
        "target_language": brief["target_language"],
        "epistemic_ceiling": brief["epistemic_summary"]["recommended_max_level"],
        "deliverable_path": str(output_dir / manuscript_filename),
        "deliverable_summary": "Stage-2 planning completed; final translational manuscript pending Stage-3 drafting.",
        "sources": sources_list,
        "uncertainty": uncertainty_items,
        "human_confirm_items": human_confirm,
        "change_records": [],
        "artifacts": artifacts,
    }

    # Ensure EVERY required output_contract key from /input/case.json exists right away
    for req_field in brief.get("required_output_fields", []):
        if req_field not in result:
            low = req_field.lower()
            if any(k in low for k in ("list", "items", "records", "map", "glossary", "sources", "issues", "flags", "changes", "warnings")):
                result[req_field] = []
            elif any(k in low for k in ("meta", "profile", "plan", "summary_obj", "metrics", "stats", "audit")):
                result[req_field] = {"checkpoint": "partial_stage2"}
            else:
                result[req_field] = f"[PENDING_STAGE3_DRAFT:{req_field}]"

    return result


def run_planner(
    brief_path: Path,
    ledger_path: Path,
    resources_dir: Path,
    output_plan: Path,
    output_glossary: Path,
    scaffold_trace: Optional[Path],
    scaffold_changelog: Optional[Path],
    init_checkpoint: Optional[Path],
    manuscript_filename: str,
) -> Dict[str, Any]:
    brief = load_json(brief_path)
    ledger = load_json(ledger_path)
    genre_profiles = load_json(resources_dir / "genre_profiles.json")
    ladder = load_json(resources_dir / "claim_calibration_ladder.json")

    genre_id = brief["target_genre"]
    genre_def = genre_profiles["genres"].get(
        genre_id, genre_profiles["genres"][genre_profiles["default_genre"]]
    )
    target_lang = brief.get("target_language", "zh")
    retention_weights = genre_def.get("retention_weights", {})

    # Resolve length budget (explicit case constraint overrides genre default)
    lb = dict(brief.get("length_budget", {}))
    unit = lb.get("unit") or ("zh_chars" if target_lang == "zh" else "en_words")
    default_lb = genre_def.get("length_defaults", {}).get(unit, {"min": 400, "target": 1000, "max": 2500})
    resolved_budget = {
        "unit": unit,
        "min": lb.get("min") if lb.get("min") is not None else default_lb.get("min"),
        "max": lb.get("max") if lb.get("max") is not None else default_lb.get("max"),
        "target": lb.get("target") if lb.get("target") is not None else default_lb.get("target"),
        "source": "explicit_task_constraint" if lb.get("raw_constraint") else "genre_default",
        "raw_constraint": lb.get("raw_constraint"),
    }

    # Index facts by block_id
    facts_by_block: Dict[str, List[Dict[str, Any]]] = {}
    fact_triage: List[Dict[str, Any]] = []
    for fact in ledger.get("facts", []):
        tier = classify_fact_priority(fact, retention_weights)
        f_entry = dict(fact)
        f_entry["priority_tier"] = tier
        fact_triage.append(f_entry)
        facts_by_block.setdefault(fact["block_id"], []).append(f_entry)

    confidential_locators = {
        a["locator"] for a in ledger.get("anomalies", [])
        if a["code"] == "CONFIDENTIAL_OR_UNPUBLISHED"
    }

    block_triage = [
        classify_block_priority(
            blk,
            facts_by_block.get(blk["block_id"], []),
            retention_weights,
            confidential_locators,
        )
        for blk in ledger.get("blocks", [])
    ]

    blueprint = map_sections_to_blueprint(genre_def, target_lang, block_triage)

    # Match epistemic ceiling definition from ladder
    max_rank = ledger.get("epistemic_summary", {}).get("recommended_max_rank", 3)
    level_def = next(
        (lvl for lvl in ladder.get("levels", []) if lvl["rank"] == max_rank),
        ladder["levels"][2],
    )

    p0_facts = [f for f in fact_triage if f["priority_tier"] == "P0_MUST_KEEP"]
    p1_facts = [f for f in fact_triage if f["priority_tier"] == "P1_COMPRESSIBLE"]
    p2_blocks = [b for b in block_triage if b["priority_tier"] == "P2_DROPPABLE"]

    plan: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "case_id": brief["case_id"],
        "target_genre": genre_id,
        "genre_label_zh": genre_def.get("label_zh"),
        "genre_label_en": genre_def.get("label_en"),
        "target_audience": brief["target_audience"],
        "target_language": target_lang,
        "audience_profile": genre_def.get("audience_profile", {}),
        "allow_raw_latex_formulas": genre_def.get("allow_raw_latex_formulas", False),
        "length_budget": resolved_budget,
        "epistemic_guardrails": {
            "recommended_max_rank": max_rank,
            "recommended_max_level": level_def["level_id"],
            "max_claim_boundary": level_def["max_claim_boundary"],
            "allowed_hedging": (
                level_def["allowed_hedging_zh"]
                if target_lang == "zh"
                else level_def["allowed_hedging_en"]
            ),
            "mandatory_qualifier_categories": ledger.get("mandatory_qualifier_categories", {}),
            "forbid_causal_verbs": bool(
                ledger.get("epistemic_summary", {}).get("has_correlational_only_cues")
            ),
            "forbid_definitive_hype": max_rank <= 3,
        },
        "retention_summary": {
            "p0_must_keep_facts": len(p0_facts),
            "p1_compressible_facts": len(p1_facts),
            "p2_droppable_blocks": len(p2_blocks),
            "mandatory_figure_table_refs": [
                r["ref"] for r in ledger.get("figure_table_refs", [])
            ],
        },
        "p0_must_keep_checklist": [
            {
                "fact_id": f["fact_id"],
                "fact_type": f["fact_type"],
                "raw_span": f["raw_span"],
                "value": f.get("value"),
                "unit": f.get("unit"),
                "locator": f["locator"],
            }
            for f in p0_facts
        ],
        "block_triage": block_triage,
        "section_blueprint": blueprint,
        "anomalies_requiring_action": ledger.get("anomalies", []),
    }

    write_json(output_plan, plan)

    glossary = build_locked_glossary(ledger, target_lang)
    write_json(output_glossary, glossary)
    glossary_md_path = output_glossary.with_suffix(".md")
    glossary_md_path.write_text(render_glossary_md(glossary), encoding="utf-8")

    # Scaffold paragraph traceability map
    if scaffold_trace is not None:
        trace_obj = {
            "schema_version": "1.0.0",
            "case_id": brief["case_id"],
            "paragraphs": [
                {
                    "paragraph_id": sec["suggested_paragraph_id"],
                    "section_id": sec["section_id"],
                    "heading": sec["heading"],
                    "source_locators": sec["mapped_source_locators"],
                    "retained_fact_ids": sec["candidate_fact_ids"],
                    "epistemic_level_source": level_def["level_id"],
                    "epistemic_level_target": level_def["level_id"],
                    "transformation_action": "adapted_for_audience",
                    "author_notes": "Verify fidelity and update retained_fact_ids after drafting.",
                    "needs_author_confirm": False,
                }
                for sec in blueprint
            ],
        }
        write_json(scaffold_trace, trace_obj)

    # Scaffold change log with automatic P2 drops and anomaly gates
    if scaffold_changelog is not None:
        changes: List[Dict[str, Any]] = []
        chg_idx = 0
        for blk in p2_blocks:
            chg_idx += 1
            changes.append(
                {
                    "change_id": f"CHG-{chg_idx:03d}",
                    "source_locator": blk["locator"],
                    "target_paragraph": "OMITTED",
                    "priority_tier": "P2_DROPPABLE",
                    "action": "dropped_boilerplate",
                    "what_changed": f"Dropped {blk['section']} block ({blk['block_id']}): {blk['excerpt'][:90]}",
                    "rationale": blk["triage_reason"],
                    "needs_author_confirm": False,
                }
            )
        for anom in ledger.get("anomalies", []):
            chg_idx += 1
            action_map = {
                "CONFIDENTIAL_OR_UNPUBLISHED": "redacted_confidential_pending_confirm",
                "SOURCE_CONTRADICTION": "flagged_source_contradiction",
                "MISSING_CITATION": "flagged_missing_citation",
                "LENGTH_GENRE_CONFLICT": "flagged_length_genre_conflict",
                "UNREADABLE_OR_GARBLED": "flagged_unreadable_passage",
            }
            changes.append(
                {
                    "change_id": f"CHG-{chg_idx:03d}",
                    "source_locator": anom["locator"],
                    "target_paragraph": "TBD",
                    "priority_tier": "P0_MUST_KEEP",
                    "action": action_map.get(anom["code"], "flagged_anomaly"),
                    "what_changed": anom["detail"],
                    "rationale": anom["recommended_action"],
                    "needs_author_confirm": True,
                }
            )
        changelog_obj = {
            "schema_version": "1.0.0",
            "case_id": brief["case_id"],
            "changes": changes,
        }
        write_json(scaffold_changelog, changelog_obj)

    # Write honest early checkpoint result.json
    if init_checkpoint is not None:
        ckpt = build_early_checkpoint(
            brief=brief,
            ledger=ledger,
            plan=plan,
            output_dir=init_checkpoint.parent,
            manuscript_filename=manuscript_filename,
            glossary_path=output_glossary,
            trace_path=scaffold_trace or (init_checkpoint.parent / "paragraph_traceability.json"),
            changelog_path=scaffold_changelog or (init_checkpoint.parent / "change_log.json"),
        )
        write_json(init_checkpoint, ckpt)

    return plan


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 2: Build audience/genre transfer plan, locked glossary, scaffolds, and early checkpoint."
    )
    parser.add_argument("--brief", default="/app/work/case_brief.json", help="Path to case_brief.json.")
    parser.add_argument("--ledger", default="/app/work/source_ledger.json", help="Path to source_ledger.json.")
    parser.add_argument("--resources-dir", default=str(DEFAULT_RESOURCES_DIR), help="Resources directory.")
    parser.add_argument("--output-plan", default="/app/work/transfer_plan.json", help="Output path for transfer_plan.json.")
    parser.add_argument("--output-glossary", default="/app/output/locked_glossary.json", help="Output path for locked_glossary.json.")
    parser.add_argument("--scaffold-trace", default="/app/output/paragraph_traceability.json", help="Scaffold output for paragraph_traceability.json.")
    parser.add_argument("--scaffold-changelog", default="/app/output/change_log.json", help="Scaffold output for change_log.json.")
    parser.add_argument("--init-checkpoint", default="/app/output/result.json", help="Early partial checkpoint path for result.json.")
    parser.add_argument("--manuscript-filename", default="translational_draft.md", help="Planned filename for the editable target manuscript inside output dir.")
    args = parser.parse_args()

    plan = run_planner(
        brief_path=Path(args.brief),
        ledger_path=Path(args.ledger),
        resources_dir=Path(args.resources_dir),
        output_plan=Path(args.output_plan),
        output_glossary=Path(args.output_glossary),
        scaffold_trace=Path(args.scaffold_trace) if args.scaffold_trace else None,
        scaffold_changelog=Path(args.scaffold_changelog) if args.scaffold_changelog else None,
        init_checkpoint=Path(args.init_checkpoint) if args.init_checkpoint else None,
        manuscript_filename=args.manuscript_filename,
    )

    rs = plan["retention_summary"]
    lb = plan["length_budget"]
    print(
        f"[PLAN OK] case_id={plan['case_id']} genre={plan['target_genre']} "
        f"sections={len(plan['section_blueprint'])} P0_facts={rs['p0_must_keep_facts']} "
        f"P1_facts={rs['p1_compressible_facts']} P2_blocks={rs['p2_droppable_blocks']} "
        f"budget={lb['min']}..{lb['max']} {lb['unit']} "
        f"ceiling={plan['epistemic_guardrails']['recommended_max_level']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
