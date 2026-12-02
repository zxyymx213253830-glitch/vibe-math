#!/usr/bin/env python3
"""Script 2: Academic presentation blueprint scaffolder, pacing/cognitive-load linter,
editable deck compiler (.pptx + Markdown storyboard + Slide-to-Paper Evidence Map),
and real rendered PDF/PNG preview generator.

Python 3.8+ stdlib baseline (includes pure-Python OOXML .pptx writer fallback).
Automatically leverages python-pptx, libreoffice/soffice, pdftoppm, pymupdf,
Pillow, and matplotlib when installed.
"""

import argparse
import copy
import html
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

EMU_PER_INCH = 914400


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)


def load_preset_config(path=""):
    if path and os.path.isfile(path):
        return load_json(path)
    default_path = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resources", "talk_presets_rubric.json")
    )
    if os.path.isfile(default_path):
        return load_json(default_path)
    return {}


def text_metrics(text):
    """Return bilingual word/char counts and effective cognitive token count."""
    if not text:
        return {"en_words": 0, "zh_chars": 0, "effective_tokens": 0.0, "total_chars": 0}
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    # Remove CJK chars before counting Latin/numeric words
    non_cjk = re.sub(r"[\u4e00-\u9fff]+", " ", text)
    en_words = len(re.findall(r"[A-Za-z0-9]+(?:[\-\.'%/][A-Za-z0-9]+)*", non_cjk))
    effective = en_words + zh_chars / 2.0
    return {
        "en_words": en_words,
        "zh_chars": zh_chars,
        "effective_tokens": round(effective, 1),
        "total_chars": len(text.strip()),
    }


def estimate_speaking_seconds(text, cfg):
    """Estimate natural oral speaking time in seconds for EN/ZH/mixed scripts."""
    rates = cfg.get("speaking_rates", {})
    wpm_en = float(rates.get("en_words_per_min", {}).get("target", 135))
    cpm_zh = float(rates.get("zh_chars_per_min", {}).get("target", 220))
    m = text_metrics(text)
    mins = (m["en_words"] / max(wpm_en, 1.0)) + (m["zh_chars"] / max(cpm_zh, 1.0))
    return round(mins * 60.0, 1)


def lexical_tokens(text):
    if not text:
        return set()
    low = text.lower()
    en = set(re.findall(r"[a-z0-9]{2,}", low))
    zh = set(re.findall(r"[\u4e00-\u9fff]", low))
    return en | zh


def jaccard_overlap(text_a, text_b):
    ta = lexical_tokens(text_a)
    tb = lexical_tokens(text_b)
    if not ta or not tb:
        return 0.0
    return round(len(ta & tb) / float(len(ta | tb)), 3)


def is_generic_topic_title(title, cfg):
    """Detect lazy topic-only slide headers like 'Results', 'Method', '实验结果'."""
    if not title:
        return True
    cleaned = re.sub(r"^[\d\.\)\-\s:：]+", "", title.strip())
    cleaned = re.sub(r"[\s:：\-–—\.]+$", "", cleaned).lower()
    blocklist = set(t.lower() for t in cfg.get("generic_topic_titles", []))
    if cleaned in blocklist:
        return True
    # Also flag ultra-short 1-2 word titles with no verb/assertion content
    m = text_metrics(cleaned)
    if m["en_words"] <= 2 and m["zh_chars"] <= 4 and cleaned in (
        "intro", "bg", "eval", "exp", "demo", "q&a", "qa", "refs", "appendix"
    ):
        return True
    return False


def distribute_seconds(stages, total_sec, ratios):
    """Allocate integer seconds across main slides summing strictly to total_sec."""
    if not stages:
        return []
    raw_weights = []
    stage_counts = {}
    for st in stages:
        stage_counts[st] = stage_counts.get(st, 0) + 1
    for st in stages:
        base_r = float(ratios.get(st, 0.15))
        raw_weights.append(base_r / max(stage_counts[st], 1))
    w_sum = sum(raw_weights) or 1.0
    exact = [total_sec * (w / w_sum) for w in raw_weights]
    alloc = [max(15, int(round(x / 5.0) * 5)) for x in exact]
    # Adjust rounding drift to match total_sec exactly
    diff = int(total_sec) - sum(alloc)
    idx = len(alloc) - 1
    while diff != 0 and alloc:
        step = 1 if diff > 0 else -1
        if alloc[idx] + step >= 15:
            alloc[idx] += step
            diff -= step
        idx = (idx - 1) % len(alloc)
    return alloc


def pick_layout(layouts, role_hint):
    """Select the best matching master layout name/index from an inspected template."""
    if not layouts:
        default_map = {
            "title": (0, "Title Slide"),
            "two_content": (3, "Two Content"),
            "section": (2, "Section Header"),
            "content": (1, "Title and Content"),
        }
        return default_map.get(role_hint, (1, "Title and Content"))

    keywords = {
        "title": ("title slide", "cover", "封面", "首页", "title"),
        "two_content": ("two content", "comparison", "picture", "双栏", "图文"),
        "section": ("section", "divider", "过渡", "章节"),
        "content": ("title and content", "content", "正文", "内容", "body"),
    }.get(role_hint, ("content",))

    for kw in keywords:
        for lay in layouts:
            lname = (lay.get("layout_name") or "").lower()
            if kw in lname:
                if role_hint == "title" and "content" in lname:
                    continue
                return lay["layout_index"], lay["layout_name"]

    if role_hint == "title":
        return layouts[0]["layout_index"], layouts[0]["layout_name"]
    if len(layouts) > 1:
        return layouts[1]["layout_index"], layouts[1]["layout_name"]
    return layouts[0]["layout_index"], layouts[0]["layout_name"]


def scaffold_deck_plan(talk_index, case_brief, cfg, overrides):
    """Generate a calibrated starter deck_plan.json from talk_index & case_brief."""
    constraints = copy.deepcopy(case_brief.get("constraints", {}))
    preset = overrides.get("preset") or constraints.get("preset") or "12min_conference"
    audience = overrides.get("audience") or constraints.get("audience") or "conference_peers"
    preset_info = cfg.get("talk_presets", {}).get(preset, cfg.get("talk_presets", {}).get("12min_conference", {}))
    aud_info = cfg.get("audience_profiles", {}).get(audience, cfg.get("audience_profiles", {}).get("conference_peers", {}))

    duration_sec = int(overrides.get("duration_sec") or constraints.get("duration_sec") or preset_info.get("default_duration_sec", 720))
    qa_budget_sec = int(constraints.get("qa_budget_sec") or preset_info.get("qa_budget_sec", 180))

    sc = constraints.get("slide_count", {})
    rec_min, rec_max = preset_info.get("recommended_main_slides", [8, 12])
    min_slides = int(overrides.get("min_slides") or sc.get("min") or rec_min)
    max_slides = int(overrides.get("max_slides") or sc.get("max") or rec_max)
    exact_slides = sc.get("exact")
    if exact_slides:
        target_main = int(exact_slides)
    else:
        target_main = max(min_slides, min(max_slides, int(round((min_slides + max_slides) / 2.0))))
    target_main = max(5, target_main)

    # Determine layouts from template or starting deck
    decks = talk_index.get("templates_and_decks", [])
    tpl_deck = next((d for d in decks if d.get("role") == "template"), None)
    start_deck = next((d for d in decks if d.get("role") == "starting_deck"), None)
    active_deck = start_deck or tpl_deck
    layouts = active_deck.get("layouts", []) if active_deck else []

    skel = talk_index.get("narrative_skeleton", {})
    figs = talk_index.get("figures", [])
    tables = talk_index.get("tables", [])
    limits = talk_index.get("limitations_caveats", [])
    nums = talk_index.get("numbers_metrics", [])

    def first_snippet(bucket_name, fallback_text, fallback_loc="source:L1"):
        items = skel.get(bucket_name) or []
        if items:
            return items[0]["text"], items[0]["locator"]
        return fallback_text, fallback_loc

    title_txt, title_loc = first_snippet("title_authors", f"Academic Presentation ({case_brief.get('case_id', 'case')})")
    if len(title_txt) > 110:
        title_txt = title_txt[:107] + "..."

    # Build arc stage sequence matching target_main
    # Always includes: title, problem_context, method_design, evidence_results, limitations_takeaway
    core_stages = ["title", "problem_context", "method_design", "evidence_results", "limitations_takeaway"]
    extra_pool = ["evidence_results", "method_design", "problem_context", "evidence_results", "method_design", "limitations_takeaway"]
    stages = list(core_stages)
    ei = 0
    while len(stages) < target_main:
        st = extra_pool[ei % len(extra_pool)]
        # Insert before final limitations_takeaway
        insert_pos = len(stages) - 1
        stages.insert(insert_pos, st)
        ei += 1

    # Keep stage ordering clean: title -> problem -> method -> results -> limitations
    order_rank = {
        "title": 0,
        "problem_context": 1,
        "method_design": 2,
        "evidence_results": 3,
        "limitations_takeaway": 4,
    }
    stages.sort(key=lambda s: order_rank[s])
    alloc_secs = distribute_seconds(stages, duration_sec, preset_info.get("section_time_ratios", {}))

    # Helper to pull grounded visual elements
    visual_queue = []
    for f in figs:
        visual_queue.append({
            "type": "figure",
            "ref_id": f["fig_id"],
            "asset_path": f.get("matched_asset") or "",
            "caption": f.get("caption") or f.get("mention_context") or f["fig_id"],
            "source_locator": f["locator"],
            "status": f.get("image_status", "missing_image_asset"),
        })
    for t in tables:
        visual_queue.append({
            "type": "table",
            "ref_id": t["table_id"],
            "asset_path": "",
            "caption": t.get("caption") or t["table_id"],
            "headers": t.get("headers", [])[:6],
            "rows": t.get("rows", [])[:5],
            "source_locator": t["locator"],
            "status": "verified_table" if t.get("headers") else "table_summary_only",
        })
    vis_cursor = 0

    slides = []
    stage_seen = {}
    for idx, (st, sec) in enumerate(zip(stages, alloc_secs), start=1):
        stage_seen[st] = stage_seen.get(st, 0) + 1
        occ = stage_seen[st]
        sid = f"S{idx:02d}"

        if st == "title":
            lay_i, lay_n = pick_layout(layouts, "title")
            slides.append({
                "slide_id": sid,
                "slide_number": idx,
                "role": "main",
                "arc_stage": st,
                "layout_index": lay_i,
                "layout_name": lay_n,
                "edit_action": "modify" if start_deck else "create",
                "source_slide_index": 1 if start_deck else None,
                "assertion_title": title_txt,
                "subtitle_or_kicker": f"{preset_info.get('label', preset)} | Target: {aud_info.get('label', audience)}",
                "key_points": [
                    f"Talk goal: {constraints.get('talk_goal') or 'Deliver evidence-grounded key findings within time budget'}",
                    f"Format: {duration_sec // 60} min talk + {qa_budget_sec // 60} min Q&A",
                ],
                "visual_element": {"type": "none", "ref_id": "", "asset_path": "", "caption": "", "source_locator": title_loc, "status": "none"},
                "evidence_strength": "CONTEXT_FRAMING",
                "evidence_refs": [{"claim_fragment": title_txt[:100], "source_locator": title_loc, "source_quote_or_value": title_txt[:120], "ref_type": "text"}],
                "allocated_seconds": sec,
                "speaker_notes": f"Welcome everyone. Today I will present our study on {title_txt[:80]}, focusing on the core problem, mechanism, empirical findings, and explicit scope boundaries.",
                "transition_cue": "Let us begin with the specific gap motivating this study.",
                "qa_links": [],
            })
            continue

        # Map stage to skeleton bucket
        bucket_candidates = {
            "problem_context": ["problem_motivation", "research_question", "abstract"],
            "method_design": ["method", "experimental_setup"],
            "evidence_results": ["key_results", "ablation_comparison", "abstract"],
            "limitations_takeaway": ["limitations_threats", "conclusions_future"],
        }[st]

        chosen_items = []
        for b in bucket_candidates:
            chosen_items.extend(skel.get(b) or [])
        if st == "limitations_takeaway" and limits:
            chosen_items = [{"text": x["text"], "locator": x["locator"]} for x in limits] + chosen_items

        offset = (occ - 1) * 2
        slice_items = chosen_items[offset:offset + 3] if chosen_items else [{"text": "[NOT_REPORTED] Refine from source material", "locator": title_loc}]

        # Assign visual element for method/results slides if available
        vis_el = {"type": "none", "ref_id": "", "asset_path": "", "caption": "", "source_locator": slice_items[0]["locator"], "status": "none"}
        if st in ("method_design", "evidence_results") and vis_cursor < len(visual_queue):
            vis_el = copy.deepcopy(visual_queue[vis_cursor])
            vis_cursor += 1
        elif st == "evidence_results" and nums:
            top_n = nums[min(occ - 1, len(nums) - 1)]
            vis_el = {
                "type": "metric_callout",
                "ref_id": top_n["raw"],
                "asset_path": "",
                "caption": top_n["context"][:120],
                "source_locator": top_n["locator"],
                "status": "verified_metric",
            }

        lay_hint = "two_content" if vis_el["type"] != "none" else "content"
        lay_i, lay_n = pick_layout(layouts, lay_hint)

        default_assertions = {
            "problem_context": f"Current approaches face an unresolved bottleneck motivating our formulation (Part {occ})",
            "method_design": f"Our method resolves the bottleneck through structured design choices (Part {occ})",
            "evidence_results": f"Empirical evaluation demonstrates measurable gains across core benchmarks (Part {occ})",
            "limitations_takeaway": "Key takeaways remain bounded by explicit assumptions and observed failure modes",
        }
        strength_map = {
            "problem_context": "EXTERNAL_CITED",
            "method_design": "MODERATE_CONDITIONAL",
            "evidence_results": "STRONG_DIRECT",
            "limitations_takeaway": "MODERATE_CONDITIONAL",
        }

        kp = []
        ev_refs = []
        for it in slice_items[:3]:
            short_txt = it["text"][:110].strip()
            kp.append(short_txt)
            ev_refs.append({
                "claim_fragment": short_txt[:90],
                "source_locator": it["locator"],
                "source_quote_or_value": it["text"][:140],
                "ref_type": "text",
            })

        slides.append({
            "slide_id": sid,
            "slide_number": idx,
            "role": "main",
            "arc_stage": st,
            "layout_index": lay_i,
            "layout_name": lay_n,
            "edit_action": "modify" if (start_deck and idx <= len(start_deck.get("slides", []))) else "create",
            "source_slide_index": idx if (start_deck and idx <= len(start_deck.get("slides", []))) else None,
            "assertion_title": default_assertions[st],
            "subtitle_or_kicker": st.replace("_", " ").title(),
            "key_points": kp,
            "visual_element": vis_el,
            "evidence_strength": strength_map[st],
            "evidence_refs": ev_refs,
            "allocated_seconds": sec,
            "speaker_notes": (
                f"On this slide we explain the core takeaway for {st.replace('_', ' ')} "
                f"using source evidence anchored at {slice_items[0]['locator']}. "
                f"Highlight why this matters for {aud_info.get('label', audience)} without reading bullets verbatim."
            ),
            "transition_cue": "Next, let us connect this insight to the following stage of the evidence chain.",
            "qa_links": ["Q04"] if st == "limitations_takeaway" else (["Q02"] if st == "evidence_results" else ["Q01"]),
        })

    # Add 2-3 Backup Slides for Q&A
    backup_defs = [
        ("B01", "Extended methodological assumptions and sensitivity details support mechanism Q&A", "Q01"),
        ("B02", "Additional baseline comparisons and statistical breakdowns address evaluation scrutiny", "Q02"),
        ("B03", "Explicit boundary conditions and failure modes define scope for future deployment", "Q04"),
    ]
    lay_bi, lay_bn = pick_layout(layouts, "content")
    for b_idx, (bid, b_title, qlink) in enumerate(backup_defs, start=1):
        b_loc = limits[0]["locator"] if (b_idx == 3 and limits) else title_loc
        b_vis = copy.deepcopy(visual_queue[vis_cursor]) if vis_cursor < len(visual_queue) else {
            "type": "none", "ref_id": "", "asset_path": "", "caption": "", "source_locator": b_loc, "status": "none"
        }
        if vis_cursor < len(visual_queue):
            vis_cursor += 1
        slides.append({
            "slide_id": bid,
            "slide_number": len(slides) + 1,
            "role": "backup",
            "arc_stage": "qa_backup",
            "layout_index": lay_bi,
            "layout_name": lay_bn,
            "edit_action": "create",
            "source_slide_index": None,
            "assertion_title": b_title,
            "subtitle_or_kicker": "Backup / Q&A Support",
            "key_points": [
                f"Prepared for audience follow-up questions ({qlink}); refine with exact source values.",
                f"Primary anchor locator: {b_loc}",
            ],
            "visual_element": b_vis,
            "evidence_strength": "MODERATE_CONDITIONAL",
            "evidence_refs": [{"claim_fragment": b_title[:90], "source_locator": b_loc, "source_quote_or_value": "", "ref_type": "text"}],
            "allocated_seconds": 0,
            "speaker_notes": "Show only if asked during Q&A. Keep answer concise and consistent with main deck claim strength.",
            "transition_cue": "Return to main summary slide if needed.",
            "qa_links": [qlink],
        })

    # Build 4-category Q&A bank
    qa_bank = [
        {
            "qa_id": "Q01",
            "category": "mechanism",
            "anticipated_question": "Why does the proposed mechanism work compared to simpler alternatives?",
            "concise_answer": "Refine with exact causal mechanism and ablation proof from the method section.",
            "evidence_strength": "MODERATE_CONDITIONAL",
            "linked_slides": ["S03", "B01"],
            "source_locators": [first_snippet("method", "", title_loc)[1]],
            "boundary_note": "State theoretical or empirical assumptions explicitly; mark missing proofs as [NOT_REPORTED].",
        },
        {
            "qa_id": "Q02",
            "category": "data_statistics",
            "anticipated_question": "Are the reported improvements statistically robust across runs or subgroups?",
            "concise_answer": "Refine with exact sample sizes, error bars, confidence intervals, or p-values from source.",
            "evidence_strength": "STRONG_DIRECT",
            "linked_slides": ["S04", "B02"],
            "source_locators": [first_snippet("key_results", "", title_loc)[1]],
            "boundary_note": "If variance or significance tests are omitted in source, explicitly state [NOT_REPORTED].",
        },
        {
            "qa_id": "Q03",
            "category": "baselines_controls",
            "anticipated_question": "Were baselines evaluated under matched compute, data, and hyperparameter budgets?",
            "concise_answer": "Refine with exact experimental control protocol from the evaluation setup section.",
            "evidence_strength": "MODERATE_CONDITIONAL",
            "linked_slides": ["S04", "B02"],
            "source_locators": [first_snippet("experimental_setup", "", title_loc)[1]],
            "boundary_note": "Disclose any baseline numbers copied from prior papers vs re-run under identical settings.",
        },
        {
            "qa_id": "Q04",
            "category": "limitations_scope",
            "anticipated_question": "Under what conditions does this approach fail or lose its advantage?",
            "concise_answer": limits[0]["text"][:180] if limits else "[NOT_REPORTED] Explicitly check paper limitations section.",
            "evidence_strength": "MODERATE_CONDITIONAL",
            "linked_slides": [f"S{target_main:02d}", "B03"],
            "source_locators": [limits[0]["locator"] if limits else title_loc],
            "boundary_note": "Do not overclaim generalization outside tested benchmarks.",
        },
    ]

    tradeoffs = [
        {
            "item": "Primary problem gap, core method mechanism, headline quantitative results, and limitations",
            "decision": "kept_main",
            "rationale": f"Directly supports talk goal within {duration_sec}s for {aud_info.get('label', audience)}.",
            "source_locator": title_loc,
        },
        {
            "item": "Secondary ablations, extended sensitivity tables, and extra baseline details",
            "decision": "deferred_backup",
            "rationale": "Preserves cognitive clarity in main deck while remaining ready for tough Q&A.",
            "source_locator": first_snippet("ablation_comparison", "", title_loc)[1],
        },
        {
            "item": "Exhaustive literature survey and routine implementation boilerplate",
            "decision": "omitted",
            "rationale": f"Audience prior knowledge ({aud_info.get('prior_knowledge', 'domain peers')}) makes extended background redundant.",
            "source_locator": first_snippet("problem_motivation", "", title_loc)[1],
        },
    ]

    env = case_brief.get("environment", {})
    rec_font = env.get("recommended_cjk_font") if constraints.get("language") in ("zh", "bilingual") else env.get("recommended_latin_font")
    rec_font = rec_font or env.get("recommended_latin_font") or "DejaVu Sans"

    return {
        "schema_version": "1.0.0",
        "meta": {
            "case_id": case_brief.get("case_id", "unknown_case"),
            "talk_title": title_txt,
            "subtitle": f"{preset_info.get('label', preset)}",
            "presenter": "Research Presenter",
            "language": constraints.get("language", "en"),
            "preset": preset,
            "talk_goal": constraints.get("talk_goal") or f"Communicate verifiable scientific contribution clearly to {aud_info.get('label', audience)} within {duration_sec // 60} minutes.",
            "audience_profile": {
                "type": audience,
                "label": aud_info.get("label", audience),
                "prior_knowledge": aud_info.get("prior_knowledge", "Academic audience"),
                "jargon_policy": aud_info.get("jargon_policy", "Define domain-specific symbols on first use."),
                "primary_scrutiny": aud_info.get("primary_scrutiny", ["evidence rigor", "limitations"]),
            },
            "time_budget_sec": duration_sec,
            "qa_budget_sec": qa_budget_sec,
            "target_slide_count": {"min": min_slides, "max": max_slides, "exact": exact_slides},
            "template_source": case_brief.get("primary_template_path") or "",
            "starting_deck_source": case_brief.get("primary_starting_deck_path") or "",
            "font_policy": {
                "preferred_font": rec_font,
                "fallback_latin": env.get("recommended_latin_font", "DejaVu Sans"),
                "fallback_cjk": env.get("recommended_cjk_font") or "",
            },
        },
        "narrative_arc": {
            "strategy_rationale": preset_info.get("guidance", "Structured Problem -> Method -> Evidence -> Limitations arc tailored to audience."),
            "section_time_ratios": preset_info.get("section_time_ratios", {}),
        },
        "content_tradeoffs": tradeoffs,
        "slides": slides,
        "qa_bank": qa_bank,
    }


def lint_deck_plan(plan, talk_index, case_brief, cfg):
    """Run deterministic pacing, cognitive-load, assertion-evidence, and structural checks."""
    errors = []
    warnings = []
    per_slide = []

    meta = plan.get("meta", {})
    slides = plan.get("slides", [])
    main_slides = [s for s in slides if s.get("role", "main") == "main"]
    backup_slides = [s for s in slides if s.get("role") == "backup"]

    time_budget = float(meta.get("time_budget_sec") or case_brief.get("constraints", {}).get("duration_sec") or 720)
    tol = cfg.get("time_budget_tolerances", {})
    over_err = float(tol.get("overrun_error_ratio", 1.05))
    over_warn = float(tol.get("overrun_warn_ratio", 1.01))
    under_warn = float(tol.get("underrun_warn_ratio", 0.75))

    cl = cfg.get("cognitive_load_limits", {})
    max_en_warn = int(cl.get("max_on_slide_words_en_warn", 65))
    max_en_err = int(cl.get("max_on_slide_words_en_error", 95))
    max_zh_warn = int(cl.get("max_on_slide_chars_zh_warn", 120))
    max_zh_err = int(cl.get("max_on_slide_chars_zh_error", 170))
    max_bullets = int(cl.get("max_bullets_per_slide", 5))
    max_b_en = int(cl.get("max_bullet_words_en", 24))
    max_b_zh = int(cl.get("max_bullet_chars_zh", 48))
    max_jacc = float(cl.get("max_notes_slide_overlap_jaccard", 0.78))
    min_notes_chars = int(cl.get("min_speaker_notes_chars_main", 25))

    sr_cfg = cfg.get("speaking_rates", {}).get("script_vs_slot_ratio", {})
    min_pace_r = float(sr_cfg.get("min_ratio", 0.40))
    max_pace_r = float(sr_cfg.get("max_ratio", 1.35))
    exempt_stages = set(sr_cfg.get("exempt_stages", ["title", "qa_backup"]))

    # Slide count checks
    sc = meta.get("target_slide_count") or case_brief.get("constraints", {}).get("slide_count") or {}
    min_sc = sc.get("min")
    max_sc = sc.get("max")
    exact_sc = sc.get("exact")
    if exact_sc and len(main_slides) != int(exact_sc):
        errors.append({"code": "SLIDE_COUNT_VIOLATION", "slide_id": "DECK", "message": f"Main slide count {len(main_slides)} != required exact {exact_sc}"})
    else:
        if min_sc and len(main_slides) < int(min_sc):
            warnings.append({"code": "SLIDE_COUNT_LOW", "slide_id": "DECK", "message": f"Main slide count {len(main_slides)} < recommended min {min_sc}"})
        if max_sc and len(main_slides) > int(max_sc):
            errors.append({"code": "SLIDE_COUNT_VIOLATION", "slide_id": "DECK", "message": f"Main slide count {len(main_slides)} > max allowed {max_sc}"})

    total_alloc = 0.0
    total_script_est = 0.0
    stage_alloc = {}
    slide_ids = set()
    has_source_visuals = bool(talk_index.get("figures") or talk_index.get("tables"))

    for s in slides:
        sid = s.get("slide_id", f"S{len(per_slide)+1:02d}")
        slide_ids.add(sid)
        role = s.get("role", "main")
        stage = s.get("arc_stage", "evidence_results")
        title = (s.get("assertion_title") or "").strip()
        bullets = s.get("key_points") or []
        notes = (s.get("speaker_notes") or "").strip()
        alloc_s = float(s.get("allocated_seconds") or 0)

        on_slide_text = title + "\n" + "\n".join(bullets)
        tm = text_metrics(on_slide_text)
        est_s = estimate_speaking_seconds(notes, cfg)
        jacc = jaccard_overlap("\n".join(bullets), notes)

        if role == "main":
            total_alloc += alloc_s
            total_script_est += est_s
            stage_alloc[stage] = stage_alloc.get(stage, 0.0) + alloc_s

        # Cognitive load checks
        if tm["en_words"] > max_en_err or tm["zh_chars"] > max_zh_err:
            errors.append({
                "code": "WALL_OF_TEXT",
                "slide_id": sid,
                "message": f"On-slide text exceeds hard cognitive-load limit ({tm['en_words']} EN words, {tm['zh_chars']} ZH chars; hard max {max_en_err} EN / {max_zh_err} ZH).",
            })
        elif tm["en_words"] > max_en_warn or tm["zh_chars"] > max_zh_warn:
            warnings.append({
                "code": "DENSE_SLIDE_WARNING",
                "slide_id": sid,
                "message": f"On-slide text dense ({tm['en_words']} EN words, {tm['zh_chars']} ZH chars; recommended <= {max_en_warn} EN / {max_zh_warn} ZH).",
            })

        if len(bullets) > max_bullets:
            errors.append({
                "code": "TOO_MANY_BULLETS",
                "slide_id": sid,
                "message": f"Slide has {len(bullets)} bullets (max allowed {max_bullets}).",
            })

        for bi, btxt in enumerate(bullets, start=1):
            bm = text_metrics(btxt)
            if bm["en_words"] > max_b_en or bm["zh_chars"] > max_b_zh:
                warnings.append({
                    "code": "BULLET_TOO_LONG",
                    "slide_id": sid,
                    "message": f"Bullet #{bi} is long ({bm['en_words']} EN words / {bm['zh_chars']} ZH chars).",
                })

        # Assertion-Evidence title check (non-title, non-backup content slides)
        if role == "main" and stage != "title" and is_generic_topic_title(title, cfg):
            errors.append({
                "code": "GENERIC_TOPIC_TITLE",
                "slide_id": sid,
                "message": f"Slide title '{title}' is a generic topic header instead of an Assertion-Evidence takeaway sentence.",
            })

        # Speaker notes presence, pacing & anti-duplication
        if role == "main":
            if len(notes) < min_notes_chars:
                errors.append({
                    "code": "MISSING_SPEAKER_NOTES",
                    "slide_id": sid,
                    "message": f"Main slide missing substantive speaker notes (len={len(notes)} < {min_notes_chars}).",
                })
            elif bullets and jacc >= max_jacc:
                warnings.append({
                    "code": "NOTES_DUPLICATE_SLIDE",
                    "slide_id": sid,
                    "message": f"Speaker notes heavily duplicate on-slide bullets (Jaccard={jacc} >= {max_jacc}).",
                })
            if stage not in exempt_stages and alloc_s > 0:
                ratio = est_s / alloc_s
                if ratio > max_pace_r:
                    warnings.append({
                        "code": "SCRIPT_TOO_LONG_FOR_SLOT",
                        "slide_id": sid,
                        "message": f"Speaker notes (~{est_s}s) exceed allocated slot ({alloc_s}s, ratio={ratio:.2f}).",
                    })
                elif ratio < min_pace_r:
                    warnings.append({
                        "code": "SCRIPT_TOO_SHORT_FOR_SLOT",
                        "slide_id": sid,
                        "message": f"Speaker notes (~{est_s}s) under-fill allocated slot ({alloc_s}s, ratio={ratio:.2f}).",
                    })

        vis = s.get("visual_element") or {}
        if role == "main" and stage == "evidence_results" and has_source_visuals and vis.get("type", "none") == "none":
            warnings.append({
                "code": "MISSING_VISUAL_ANCHOR",
                "slide_id": sid,
                "message": "Quantitative results slide lacks a figure/table/metric_callout visual anchor.",
            })

        per_slide.append({
            "slide_id": sid,
            "role": role,
            "arc_stage": stage,
            "en_words": tm["en_words"],
            "zh_chars": tm["zh_chars"],
            "effective_tokens": tm["effective_tokens"],
            "bullet_count": len(bullets),
            "allocated_seconds": alloc_s,
            "estimated_script_seconds": est_s,
            "notes_slide_jaccard": jacc,
            "visual_type": vis.get("type", "none"),
            "evidence_strength": s.get("evidence_strength", "UNSPECIFIED"),
        })

    # Overall time budget algebra
    if time_budget > 0:
        budget_ratio = total_alloc / time_budget
        if budget_ratio > over_err:
            errors.append({
                "code": "TIME_BUDGET_OVERRUN",
                "slide_id": "DECK",
                "message": f"Main slides allocate {total_alloc:.0f}s vs budget {time_budget:.0f}s ({budget_ratio:.2f}x > {over_err}x).",
            })
        elif budget_ratio > over_warn:
            warnings.append({
                "code": "TIME_BUDGET_SLIGHT_OVERRUN",
                "slide_id": "DECK",
                "message": f"Main slides allocate {total_alloc:.0f}s vs budget {time_budget:.0f}s.",
            })
        elif budget_ratio < under_warn:
            warnings.append({
                "code": "TIME_BUDGET_UNDERRUN",
                "slide_id": "DECK",
                "message": f"Main slides allocate only {total_alloc:.0f}s vs budget {time_budget:.0f}s ({budget_ratio:.2f}x).",
            })

    # Core arc coverage
    present_stages = set(s.get("arc_stage") for s in main_slides)
    for req_st in ("problem_context", "method_design", "evidence_results", "limitations_takeaway"):
        if req_st not in present_stages:
            errors.append({
                "code": "MISSING_ARC_STAGE",
                "slide_id": "DECK",
                "message": f"Main deck is missing required academic narrative stage '{req_st}'.",
            })

    # Q&A linked slides existence
    for qa in plan.get("qa_bank", []):
        for lsid in qa.get("linked_slides", []):
            if lsid not in slide_ids:
                warnings.append({
                    "code": "BROKEN_QA_SLIDE_LINK",
                    "slide_id": qa.get("qa_id", "QA"),
                    "message": f"Q&A item links to non-existent slide_id '{lsid}'.",
                })

    return {
        "status": "PASS" if not errors else "FAIL",
        "main_slide_count": len(main_slides),
        "backup_slide_count": len(backup_slides),
        "time_budget_sec": time_budget,
        "allocated_main_sec": total_alloc,
        "estimated_script_main_sec": round(total_script_est, 1),
        "stage_seconds": stage_alloc,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "per_slide_metrics": per_slide,
    }


def render_markdown_outline(plan, lint_report, render_audit):
    """Compile editable Markdown storyboard, speaker notes, pacing table, trade-offs, and Q&A bank."""
    meta = plan.get("meta", {})
    aud = meta.get("audience_profile", {})
    slides = plan.get("slides", [])
    main_slides = [s for s in slides if s.get("role", "main") == "main"]
    backup_slides = [s for s in slides if s.get("role") == "backup"]

    lines = [
        f"# {meta.get('talk_title', 'Academic Presentation Outline')}",
        "",
        "## 1. Talk Brief & Audience Calibration",
        f"- **Case ID**: `{meta.get('case_id', 'unknown')}`",
        f"- **Preset / Format**: `{meta.get('preset', '12min_conference')}` | Main Budget: `{int(meta.get('time_budget_sec', 720))}s` (`{int(meta.get('time_budget_sec', 720))//60}m {int(meta.get('time_budget_sec', 720))%60:02d}s`) | Q&A Buffer: `{int(meta.get('qa_budget_sec', 180))}s`",
        f"- **Slide Allocation**: `{len(main_slides)}` main slides + `{len(backup_slides)}` backup slides",
        f"- **Verifiable Talk Goal**: {meta.get('talk_goal', '')}",
        f"- **Target Audience**: {aud.get('label', aud.get('type', 'conference_peers'))} — {aud.get('prior_knowledge', '')}",
        f"- **Jargon & Depth Policy**: {aud.get('jargon_policy', '')}",
        f"- **Template / Starting Deck**: `{meta.get('starting_deck_source') or meta.get('template_source') or 'Clean 16:9 Academic Default'}`",
        "",
        "## 2. Narrative Arc & Content Trade-off Ledger (Kept vs Cut)",
        "",
        f"**Narrative Strategy**: {plan.get('narrative_arc', {}).get('strategy_rationale', '')}",
        "",
        "| Source Content Item | Decision | Rationale | Source Locator |",
        "|---|---|---|---|",
    ]
    for td in plan.get("content_tradeoffs", []):
        lines.append(
            f"| {td.get('item', '').replace('|', '/')} | `{td.get('decision', '')}` | "
            f"{td.get('rationale', '').replace('|', '/')} | `{td.get('source_locator', '')}` |"
        )

    lines.extend([
        "",
        "## 3. Time-Budget & Pacing Table",
        "",
        "| Slide | Role | Arc Stage | Assertion Title | Slot (s) | Est. Script (s) | Visual | Evidence Strength |",
        "|---|---|---|---|---:|---:|---|---|",
    ])
    metric_by_id = {m["slide_id"]: m for m in lint_report.get("per_slide_metrics", [])}
    for s in slides:
        sid = s.get("slide_id", "")
        pm = metric_by_id.get(sid, {})
        vis = s.get("visual_element") or {}
        v_lbl = f"{vis.get('type', 'none')}:{vis.get('ref_id', '')}".strip(":") if vis.get("type", "none") != "none" else "—"
        lines.append(
            f"| `{sid}` | `{s.get('role', 'main')}` | `{s.get('arc_stage', '')}` | "
            f"{s.get('assertion_title', '').replace('|', '/')} | {int(s.get('allocated_seconds', 0))} | "
            f"{pm.get('estimated_script_seconds', 0)} | `{v_lbl}` | `{s.get('evidence_strength', '')}` |"
        )
    lines.append(
        f"| **TOTAL (Main)** | — | — | `{len(main_slides)} main slides` | "
        f"**{int(lint_report.get('allocated_main_sec', 0))} / {int(lint_report.get('time_budget_sec', 0))}** | "
        f"**{lint_report.get('estimated_script_main_sec', 0)}** | — | — |"
    )

    lines.extend(["", "## 4. Slide-by-Slide Storyboard & Speaker Notes", ""])
    for s in slides:
        sid = s.get("slide_id", "")
        vis = s.get("visual_element") or {}
        lines.extend([
            f"### {sid} ({s.get('role', 'main').upper()}) — {s.get('assertion_title', '')}",
            f"- **Arc Stage**: `{s.get('arc_stage', '')}` | **Layout**: `{s.get('layout_name', 'Title and Content')}` | **Allocated Time**: `{int(s.get('allocated_seconds', 0))}s` | **Evidence Strength**: `[{s.get('evidence_strength', '')}]`",
            "- **On-Slide Key Points**:",
        ])
        for kp in s.get("key_points", []):
            lines.append(f"  - {kp}")
        if vis.get("type", "none") != "none":
            asset_note = vis.get("asset_path") or ("[FIGURE_UNAVAILABLE_PLACEHOLDER]" if vis.get("type") == "figure" else "inline/structured")
            lines.append(
                f"- **Visual Anchor**: `{vis.get('type')}` `{vis.get('ref_id', '')}` "
                f"(status: `{vis.get('status', '')}`, locator: `{vis.get('source_locator', '')}`, asset: `{asset_note}`)"
            )
            if vis.get("caption"):
                lines.append(f"  - Caption/Summary: {vis['caption']}")
            if vis.get("type") == "table" and vis.get("headers"):
                lines.append("  - Table Preview: " + " | ".join(str(x) for x in vis["headers"]))
        lines.extend([
            "- **Speaker Notes**:",
            f"  > {s.get('speaker_notes', '')}",
            f"- **Transition Cue**: {s.get('transition_cue', '')}",
            "- **Evidence Mapping**:",
        ])
        for er in s.get("evidence_refs", []):
            lines.append(
                f"  - `{er.get('source_locator', '')}` ({er.get('ref_type', 'text')}): "
                f"{er.get('claim_fragment', '')} -> `{er.get('source_quote_or_value', '')}`"
            )
        if s.get("qa_links"):
            lines.append(f"- **Linked Q&A**: {', '.join(s['qa_links'])}")
        lines.append("")

    lines.extend([
        "## 5. Anticipated Q&A & Backup Response Bank",
        "",
        "| Q&A ID | Category | Anticipated Question | Grounded Concise Answer | Strength | Linked Slides | Locators | Boundary / Caveat |",
        "|---|---|---|---|---|---|---|---|",
    ])
    for qa in plan.get("qa_bank", []):
        lines.append(
            f"| `{qa.get('qa_id', '')}` | `{qa.get('category', '')}` | "
            f"{qa.get('anticipated_question', '').replace('|', '/')} | "
            f"{qa.get('concise_answer', '').replace('|', '/')} | "
            f"`{qa.get('evidence_strength', '')}` | "
            f"`{', '.join(qa.get('linked_slides', []))}` | "
            f"`{', '.join(qa.get('source_locators', []))}` | "
            f"{qa.get('boundary_note', '').replace('|', '/')} |"
        )

    lines.extend([
        "",
        "## 6. Build, Template, Font & Render Audit Summary",
        f"- **Plan Lint Status**: `{lint_report.get('status')}` (errors={lint_report.get('error_count')}, warnings={lint_report.get('warning_count')})",
        f"- **PPTX Backend**: `{render_audit.get('pptx_backend', 'none')}` | Output: `{render_audit.get('pptx_path', '')}`",
        f"- **Preview Backend**: `{render_audit.get('preview_backend', 'none')}` | PDF: `{render_audit.get('preview_pdf', '')}` | Contact Sheet: `{render_audit.get('preview_contact_sheet', '')}`",
        f"- **Fonts Applied / Substituted**: `{json.dumps(render_audit.get('font_audit', {}), ensure_ascii=False)}`",
        "",
    ])
    return "\n".join(lines)


def build_evidence_map(plan, talk_index, lint_report):
    """Build machine-auditable Slide-to-Paper Evidence Map JSON."""
    slides_map = []
    for s in plan.get("slides", []):
        slides_map.append({
            "slide_id": s.get("slide_id"),
            "slide_number": s.get("slide_number"),
            "role": s.get("role", "main"),
            "arc_stage": s.get("arc_stage"),
            "assertion_title": s.get("assertion_title"),
            "key_points": s.get("key_points", []),
            "evidence_strength": s.get("evidence_strength"),
            "visual_element": s.get("visual_element", {}),
            "evidence_refs": s.get("evidence_refs", []),
            "allocated_seconds": s.get("allocated_seconds", 0),
            "speaker_notes": s.get("speaker_notes", ""),
            "qa_links": s.get("qa_links", []),
        })
    return {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": plan.get("meta", {}).get("case_id"),
        "source_checksums": talk_index.get("file_checksums", []),
        "content_tradeoffs": plan.get("content_tradeoffs", []),
        "slides": slides_map,
        "qa_bank": plan.get("qa_bank", []),
        "pacing_summary": {
            "time_budget_sec": lint_report.get("time_budget_sec"),
            "allocated_main_sec": lint_report.get("allocated_main_sec"),
            "main_slide_count": lint_report.get("main_slide_count"),
            "backup_slide_count": lint_report.get("backup_slide_count"),
        },
    }


def _convert_potx_to_pptx(potx_path, work_dir):
    """Patch .potx Content_Types XML so python-pptx opens master/layouts cleanly."""
    out_path = os.path.join(work_dir, "_converted_template.pptx")
    with zipfile.ZipFile(potx_path, "r") as zin, zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                txt = data.decode("utf-8", errors="replace")
                txt = txt.replace(
                    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
                )
                data = txt.encode("utf-8")
            zout.writestr(item, data)
    return out_path


def _compile_pptx_with_python_pptx(plan, pptx_out, template_path, starting_deck_path, work_dir, env_info):
    """Compile editable .pptx using python-pptx, preserving master/layouts or starting deck."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    change_records = []
    font_policy = plan.get("meta", {}).get("font_policy", {})
    chosen_font = font_policy.get("preferred_font") or env_info.get("recommended_latin_font") or "DejaVu Sans"
    mode = "scratch"

    if starting_deck_path and os.path.isfile(starting_deck_path):
        prs = Presentation(starting_deck_path)
        mode = "starting_deck_adapt"
        change_records.append({"action": "load_starting_deck", "source": starting_deck_path, "initial_slide_count": len(prs.slides)})
    elif template_path and os.path.isfile(template_path):
        load_path = _convert_potx_to_pptx(template_path, work_dir) if template_path.lower().endswith(".potx") else template_path
        prs = Presentation(load_path)
        mode = "template_preserve"
        # Remove sample/dummy slides in template while keeping all slide masters & layouts intact
        removed = len(prs.slides)
        while len(prs.slides) > 0:
            r_id = prs.slides._sldIdLst[0].rId
            prs.part.drop_rel(r_id)
            del prs.slides._sldIdLst[0]
        change_records.append({"action": "load_template", "source": template_path, "cleared_sample_slides": removed, "layouts_preserved": len(prs.slide_layouts)})
    else:
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        mode = "clean_16_9_default"
        change_records.append({"action": "create_clean_deck", "aspect_ratio": "16:9"})

    slide_w = prs.slide_width
    slide_h = prs.slide_height
    slides_spec = plan.get("slides", [])

    def apply_font(tf, size_pt=16, bold=False, color_rgb=(30, 41, 59)):
        for p in tf.paragraphs:
            for r in p.runs:
                r.font.name = chosen_font
                r.font.size = Pt(size_pt)
                r.font.bold = bold
                r.font.color.rgb = RGBColor(*color_rgb)

    def select_layout_obj(s_spec):
        idx = s_spec.get("layout_index")
        lname = (s_spec.get("layout_name") or "").lower()
        for lay in prs.slide_layouts:
            if lname and lay.name.lower() == lname:
                return lay
        if isinstance(idx, int) and 0 <= idx < len(prs.slide_layouts):
            return prs.slide_layouts[idx]
        if s_spec.get("arc_stage") == "title":
            return prs.slide_layouts[0]
        return prs.slide_layouts[min(1, len(prs.slide_layouts) - 1)]

    def populate_slide(slide, s_spec, is_existing=False):
        title_txt = s_spec.get("assertion_title", "")
        bullets = s_spec.get("key_points", [])
        vis = s_spec.get("visual_element") or {}
        has_vis = vis.get("type", "none") != "none"

        # Fill title placeholder if available
        if slide.shapes.title is not None:
            slide.shapes.title.text = title_txt
            apply_font(slide.shapes.title.text_frame, size_pt=22 if s_spec.get("arc_stage") != "title" else 30, bold=True, color_rgb=(27, 54, 93))
        else:
            tb = slide.shapes.add_textbox(Inches(0.6), Inches(0.35), slide_w - Inches(1.2), Inches(1.0))
            tf = tb.text_frame
            tf.word_wrap = True
            tf.text = title_txt
            apply_font(tf, size_pt=22, bold=True, color_rgb=(27, 54, 93))

        # Find first non-title body placeholder
        body_ph = None
        for ph in slide.placeholders:
            if slide.shapes.title is not None and ph == slide.shapes.title:
                continue
            if ph.has_text_frame:
                body_ph = ph
                break

        if body_ph is not None and not has_vis:
            tf = body_ph.text_frame
            tf.clear()
            tf.word_wrap = True
            for bi, b in enumerate(bullets):
                p = tf.paragraphs[0] if bi == 0 else tf.add_paragraph()
                p.text = f"- {b}" if s_spec.get("arc_stage") != "title" else b
                p.space_after = Pt(8)
            apply_font(tf, size_pt=16, bold=False, color_rgb=(30, 41, 59))
        else:
            # Left column for bullets, right column for visual (or full width if no body placeholder)
            left_w = (slide_w * 0.48) if has_vis else (slide_w - Inches(1.2))
            if body_ph is not None and not is_existing:
                body_ph.left = Inches(0.6)
                body_ph.top = Inches(1.55)
                body_ph.width = int(left_w)
                body_ph.height = slide_h - Inches(2.35)
                tf = body_ph.text_frame
                tf.clear()
            else:
                tb = slide.shapes.add_textbox(Inches(0.6), Inches(1.55), int(left_w), slide_h - Inches(2.35))
                tf = tb.text_frame
            tf.word_wrap = True
            for bi, b in enumerate(bullets):
                p = tf.paragraphs[0] if bi == 0 else tf.add_paragraph()
                p.text = f"- {b}"
                p.space_after = Pt(8)
            apply_font(tf, size_pt=15, bold=False, color_rgb=(30, 41, 59))

        # Visual zone on right half
        if has_vis:
            vx = int(slide_w * 0.54)
            vy = Inches(1.55)
            vw = int(slide_w * 0.41)
            vh = slide_h - Inches(2.55)
            vtype = vis.get("type")
            asset = vis.get("asset_path") or ""
            if vtype == "figure" and asset and os.path.isfile(asset) and not asset.lower().endswith(".svg"):
                try:
                    pic = slide.shapes.add_picture(asset, vx, vy, width=vw)
                    if pic.height > vh:
                        scale = float(vh) / float(pic.height)
                        pic.height = int(vh)
                        pic.width = int(pic.width * scale)
                except Exception:
                    asset = ""
            if vtype == "table" and vis.get("headers"):
                headers = vis["headers"][:5]
                rows = vis.get("rows", [])[:5]
                t_shape = slide.shapes.add_table(len(rows) + 1, len(headers), vx, vy, vw, min(vh, Inches(3.6)))
                tbl = t_shape.table
                for ci, htxt in enumerate(headers):
                    tbl.cell(0, ci).text = str(htxt)[:30]
                for ri, rvals in enumerate(rows, start=1):
                    for ci in range(len(headers)):
                        val = str(rvals[ci])[:30] if ci < len(rvals) else ""
                        tbl.cell(ri, ci).text = val
            elif not (vtype == "figure" and asset and os.path.isfile(asset) and not asset.lower().endswith(".svg")):
                box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, vx, vy, vw, vh)
                box.fill.solid()
                box.fill.fore_color.rgb = RGBColor(241, 245, 249)
                box.line.color.rgb = RGBColor(148, 163, 184)
                tfv = box.text_frame
                tfv.word_wrap = True
                tag = "[FIGURE_UNAVAILABLE_PLACEHOLDER]" if vtype == "figure" else f"[{vtype.upper()}]"
                tfv.text = f"{tag} {vis.get('ref_id', '')}\n\n{vis.get('caption', '')[:220]}\n\nSource: {vis.get('source_locator', '')}"
                apply_font(tfv, size_pt=12, bold=False, color_rgb=(51, 65, 85))

        # Evidence strength + source locator footer
        locs = sorted(set(er.get("source_locator", "") for er in s_spec.get("evidence_refs", []) if er.get("source_locator")))
        footer_txt = (
            f"{s_spec.get('slide_id', '')} | [{s_spec.get('evidence_strength', '')}] | "
            f"Time: {int(s_spec.get('allocated_seconds', 0))}s | Source: {', '.join(locs[:3]) or 'N/A'}"
        )
        ftb = slide.shapes.add_textbox(Inches(0.6), slide_h - Inches(0.55), slide_w - Inches(1.2), Inches(0.38))
        ftf = ftb.text_frame
        ftf.word_wrap = True
        ftf.text = footer_txt
        apply_font(ftf, size_pt=10, bold=False, color_rgb=(100, 116, 139))

        # Native Speaker Notes
        notes_slide = slide.notes_slide
        ntf = notes_slide.notes_text_frame
        ntf.text = (
            f"{s_spec.get('speaker_notes', '')}\n\n"
            f"[Transition] {s_spec.get('transition_cue', '')}\n"
            f"[Evidence] {'; '.join(locs)} | Strength: {s_spec.get('evidence_strength', '')}"
        ).strip()

    if mode == "starting_deck_adapt":
        existing_count = len(prs.slides)
        for i, s_spec in enumerate(slides_spec):
            if i < existing_count:
                slide = prs.slides[i]
                populate_slide(slide, s_spec, is_existing=True)
                change_records.append({"slide_id": s_spec["slide_id"], "action": "modified_existing_slide", "slide_index": i + 1})
            else:
                slide = prs.slides.add_slide(select_layout_obj(s_spec))
                populate_slide(slide, s_spec, is_existing=False)
                change_records.append({"slide_id": s_spec["slide_id"], "action": "appended_slide", "slide_index": i + 1})
        # Remove extra trailing slides if starting deck was longer than target plan
        while len(prs.slides) > len(slides_spec):
            drop_idx = len(prs.slides) - 1
            r_id = prs.slides._sldIdLst[drop_idx].rId
            prs.part.drop_rel(r_id)
            del prs.slides._sldIdLst[drop_idx]
            change_records.append({"action": "removed_excess_starting_slide", "removed_index": drop_idx + 1})
    else:
        for i, s_spec in enumerate(slides_spec, start=1):
            slide = prs.slides.add_slide(select_layout_obj(s_spec))
            populate_slide(slide, s_spec, is_existing=False)
            change_records.append({"slide_id": s_spec["slide_id"], "action": "created_slide", "slide_index": i, "layout": slide.slide_layout.name})

    os.makedirs(os.path.dirname(os.path.abspath(pptx_out)), exist_ok=True)
    prs.save(pptx_out)
    return {
        "backend": "python-pptx",
        "mode": mode,
        "slide_count": len(prs.slides),
        "font_used": chosen_font,
        "change_records": change_records,
    }


def _compile_pptx_ooxml_stdlib(plan, pptx_out, template_path, starting_deck_path, env_info):
    """Pure-Python stdlib OOXML .pptx compiler fallback (zero external dependencies).
    Produces a valid, openable 16:9 PowerPoint presentation with slide XML + native speaker notes XML.
    """
    slides_spec = plan.get("slides", [])
    font_policy = plan.get("meta", {}).get("font_policy", {})
    chosen_font = font_policy.get("preferred_font") or env_info.get("recommended_latin_font") or "DejaVu Sans"
    change_records = []
    if template_path or starting_deck_path:
        change_records.append({
            "action": "fallback_notice",
            "note": "[PYTHON_PPTX_UNAVAILABLE] Built standards-compliant OOXML .pptx via stdlib writer; master template XML was inspected in intake.",
            "template_or_deck": starting_deck_path or template_path,
        })

    # 16:9 widescreen dimensions in EMU: 12192000 x 6858000 (13.333in x 7.5in)
    cx, cy = 12192000, 6858000

    def _p_xml(text, sz_hundredths=1600, bold=False, color="1E293B"):
        b_attr = ' b="1"' if bold else ""
        safe = xml_escape(text or "")
        return (
            f'<a:p><a:r><a:rPr lang="en-US" sz="{sz_hundredths}"{b_attr} dirty="0">'
            f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:latin typeface="{xml_escape(chosen_font)}"/>'
            f'<a:ea typeface="{xml_escape(chosen_font)}"/>'
            f'</a:rPr><a:t>{safe}</a:t></a:r></a:p>'
        )

    def _textbox_xml(sp_id, name, x, y, w, h, paras_xml, fill_hex=None, line_hex=None):
        fill_el = f'<a:solidFill><a:srgbClr val="{fill_hex}"/></a:solidFill>' if fill_hex else "<a:noFill/>"
        line_el = f'<a:ln w="12700"><a:solidFill><a:srgbClr val="{line_hex}"/></a:solidFill></a:ln>' if line_hex else ""
        return (
            f'<p:sp><p:nvSpPr><p:cNvPr id="{sp_id}" name="{xml_escape(name)}"/>'
            f'<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill_el}{line_el}</p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" lIns="91440" tIns="45720" rIns="91440" bIns="45720"/>'
            f'<a:lstStyle/>{paras_xml}</p:txBody></p:sp>'
        )

    os.makedirs(os.path.dirname(os.path.abspath(pptx_out)), exist_ok=True)
    with zipfile.ZipFile(pptx_out, "w", zipfile.ZIP_DEFLATED) as zf:
        # [Content_Types].xml
        ct_overrides = [
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
            '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
            '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
            '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>',
            '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
        ]
        for idx in range(1, len(slides_spec) + 1):
            ct_overrides.append(
                f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
            ct_overrides.append(
                f'<Override PartName="/ppt/notesSlides/notesSlide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
            )
        ct_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="png" ContentType="image/png"/>'
            '<Default Extension="jpg" ContentType="image/jpeg"/>'
            '<Default Extension="jpeg" ContentType="image/jpeg"/>'
            + "".join(ct_overrides)
            + "</Types>"
        )
        zf.writestr("[Content_Types].xml", ct_xml.encode("utf-8"))

        # _rels/.rels
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
            "</Relationships>"
        )
        zf.writestr("_rels/.rels", root_rels.encode("utf-8"))

        # ppt/theme/theme1.xml
        theme_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="AcademicTheme">'
            '<a:themeElements>'
            '<a:clrScheme name="Academic">'
            '<a:dk1><a:srgbClr val="1E293B"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
            '<a:dk2><a:srgbClr val="1B365D"/></a:dk2><a:lt2><a:srgbClr val="F1F5F9"/></a:lt2>'
            '<a:accent1><a:srgbClr val="1B365D"/></a:accent1><a:accent2><a:srgbClr val="0F766E"/></a:accent2>'
            '<a:accent3><a:srgbClr val="2563EB"/></a:accent3><a:accent4><a:srgbClr val="D97706"/></a:accent4>'
            '<a:accent5><a:srgbClr val="64748B"/></a:accent5><a:accent6><a:srgbClr val="334155"/></a:accent6>'
            '<a:hlink><a:srgbClr val="2563EB"/></a:hlink><a:folHlink><a:srgbClr val="6D28D9"/></a:folHlink>'
            '</a:clrScheme>'
            f'<a:fontScheme name="AcademicFonts">'
            f'<a:majorFont><a:latin typeface="{xml_escape(chosen_font)}"/><a:ea typeface="{xml_escape(chosen_font)}"/><a:cs typeface=""/></a:majorFont>'
            f'<a:minorFont><a:latin typeface="{xml_escape(chosen_font)}"/><a:ea typeface="{xml_escape(chosen_font)}"/><a:cs typeface=""/></a:minorFont>'
            '</a:fontScheme>'
            '<a:fmtScheme name="AcademicFmt"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
            '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
            '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
            '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst></a:fmtScheme>'
            '</a:themeElements></a:theme>'
        )
        zf.writestr("ppt/theme/theme1.xml", theme_xml.encode("utf-8"))

        # slideMaster1 & rels
        sm_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
            '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
            'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>'
        )
        zf.writestr("ppt/slideMasters/slideMaster1.xml", sm_xml.encode("utf-8"))
        sm_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
            "</Relationships>"
        )
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", sm_rels.encode("utf-8"))

        # slideLayout1 & rels
        sl_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">'
            '<p:cSld name="Academic Content"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/></p:spTree></p:cSld></p:sldLayout>'
        )
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", sl_xml.encode("utf-8"))
        sl_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
            "</Relationships>"
        )
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", sl_rels.encode("utf-8"))

        # notesMaster1 & rels
        nm_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:notesMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr/></p:spTree></p:cSld>'
            '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
            'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
            '</p:notesMaster>'
        )
        zf.writestr("ppt/notesMasters/notesMaster1.xml", nm_xml.encode("utf-8"))
        nm_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
            "</Relationships>"
        )
        zf.writestr("ppt/notesMasters/_rels/notesMaster1.xml.rels", nm_rels.encode("utf-8"))

        # presentation.xml & rels
        sld_id_xml = []
        pres_rel_xml = [
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="notesMasters/notesMaster1.xml"/>',
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>',
        ]
        media_idx = 0
        for idx, s_spec in enumerate(slides_spec, start=1):
            rid = f"rId{idx + 3}"
            sld_id_xml.append(f'<p:sldId id="{255 + idx}" r:id="{rid}"/>')
            pres_rel_xml.append(
                f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>'
            )

            title_txt = s_spec.get("assertion_title", "")
            bullets = s_spec.get("key_points", [])
            vis = s_spec.get("visual_element") or {}
            has_vis = vis.get("type", "none") != "none"
            locs = sorted(set(er.get("source_locator", "") for er in s_spec.get("evidence_refs", []) if er.get("source_locator")))

            shapes = []
            # Title banner textbox
            t_sz = 2800 if s_spec.get("arc_stage") == "title" else 2200
            shapes.append(_textbox_xml(2, "Title", 550000, 320000, cx - 1100000, 950000, _p_xml(title_txt, t_sz, True, "1B365D"), fill_hex="F8FAFC", line_hex="CBD5E1"))

            # Bullets textbox
            bw = int(cx * 0.46) if has_vis else (cx - 1100000)
            b_paras = "".join(_p_xml(f"- {b}", 1550, False, "1E293B") for b in bullets) or _p_xml("", 1550)
            shapes.append(_textbox_xml(3, "Body", 550000, 1450000, bw, cy - 2200000, b_paras))

            # Optional visual box or embedded image
            s_rels = [
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>',
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{idx}.xml"/>',
            ]
            if has_vis:
                vx = int(cx * 0.53)
                vy = 1450000
                vw = int(cx * 0.42)
                vh = cy - 2350000
                asset = vis.get("asset_path") or ""
                vtype = vis.get("type", "")
                if vtype == "figure" and asset and os.path.isfile(asset) and os.path.splitext(asset)[1].lower() in (".png", ".jpg", ".jpeg"):
                    media_idx += 1
                    m_ext = os.path.splitext(asset)[1].lower()
                    m_name = f"image{media_idx}{m_ext}"
                    zf.write(asset, f"ppt/media/{m_name}")
                    s_rels.append(
                        f'<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{m_name}"/>'
                    )
                    shapes.append(
                        f'<p:pic><p:nvPicPr><p:cNvPr id="4" name="Figure"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
                        f'<p:blipFill><a:blip r:embed="rId3"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
                        f'<p:spPr><a:xfrm><a:off x="{vx}" y="{vy}"/><a:ext cx="{vw}" cy="{vh}"/></a:xfrm>'
                        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
                    )
                else:
                    tag = "[FIGURE_UNAVAILABLE_PLACEHOLDER]" if vtype == "figure" else f"[{vtype.upper()}]"
                    v_lines = [f"{tag} {vis.get('ref_id', '')}", vis.get("caption", "")[:200], f"Locator: {vis.get('source_locator', '')}"]
                    if vtype == "table" and vis.get("headers"):
                        v_lines.append(" | ".join(str(x) for x in vis["headers"][:5]))
                        for r in vis.get("rows", [])[:4]:
                            v_lines.append(" | ".join(str(x) for x in r[:5]))
                    v_paras = "".join(_p_xml(vl, 1200, (vi == 0), "334155") for vi, vl in enumerate(v_lines) if vl)
                    shapes.append(_textbox_xml(4, "VisualBox", vx, vy, vw, vh, v_paras, fill_hex="F1F5F9", line_hex="94A3B8"))

            # Footer textbox
            ftxt = f"{s_spec.get('slide_id', '')} | [{s_spec.get('evidence_strength', '')}] | {int(s_spec.get('allocated_seconds', 0))}s | Source: {', '.join(locs[:3]) or 'N/A'}"
            shapes.append(_textbox_xml(5, "Footer", 550000, cy - 520000, cx - 1100000, 360000, _p_xml(ftxt, 1000, False, "64748B")))

            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr/>' + "".join(shapes) + "</p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", slide_xml.encode("utf-8"))
            zf.writestr(
                f"ppt/slides/_rels/slide{idx}.xml.rels",
                ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(s_rels) + "</Relationships>").encode("utf-8"),
            )

            # Notes slide XML
            note_body = (
                f"{s_spec.get('speaker_notes', '')}\n"
                f"[Transition] {s_spec.get('transition_cue', '')}\n"
                f"[Evidence] {'; '.join(locs)}"
            ).strip()
            n_paras = "".join(_p_xml(nl, 1200, False, "1E293B") for nl in note_body.splitlines() if nl.strip())
            notes_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr/>'
                '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr/><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
                f'<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{n_paras}</p:txBody></p:sp>'
                '</p:spTree></p:cSld></p:notes>'
            )
            zf.writestr(f"ppt/notesSlides/notesSlide{idx}.xml", notes_xml.encode("utf-8"))
            n_rels = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{idx}.xml"/>'
                "</Relationships>"
            )
            zf.writestr(f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels", n_rels.encode("utf-8"))
            change_records.append({"slide_id": s_spec["slide_id"], "action": "created_slide_ooxml", "slide_index": idx})

        pres_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
            '<p:sldIdLst>' + "".join(sld_id_xml) + "</p:sldIdLst>"
            f'<p:sldSz cx="{cx}" cy="{cy}"/>'
            '<p:notesSz cx="6858000" cy="9144000"/>'
            "</p:presentation>"
        )
        zf.writestr("ppt/presentation.xml", pres_xml.encode("utf-8"))
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(pres_rel_xml) + "</Relationships>").encode("utf-8"),
        )

    return {
        "backend": "ooxml-stdlib-fallback",
        "mode": "clean_16_9_ooxml",
        "slide_count": len(slides_spec),
        "font_used": chosen_font,
        "change_records": change_records,
    }


def _check_blank_pngs(png_paths, threshold=2.0):
    blank = []
    try:
        from PIL import Image, ImageStat
        for p in png_paths:
            with Image.open(p) as im:
                stat = ImageStat.Stat(im.convert("L"))
                if stat.stddev[0] < threshold:
                    blank.append(os.path.basename(p))
    except Exception:
        pass
    return blank


def _build_contact_sheet(png_paths, out_png):
    if not png_paths:
        return False
    try:
        from PIL import Image
        imgs = [Image.open(p).convert("RGB") for p in png_paths]
        thumb_w = 480
        thumb_h = int(thumb_w * imgs[0].height / max(imgs[0].width, 1))
        cols = min(3, len(imgs))
        rows = int(math.ceil(len(imgs) / float(cols)))
        pad = 16
        canvas = Image.new("RGB", (cols * thumb_w + (cols + 1) * pad, rows * thumb_h + (rows + 1) * pad), (226, 232, 240))
        for i, im in enumerate(imgs):
            r, c = divmod(i, cols)
            resized = im.resize((thumb_w, thumb_h))
            canvas.paste(resized, (pad + c * (thumb_w + pad), pad + r * (thumb_h + pad)))
            im.close()
        canvas.save(out_png)
        return True
    except Exception:
        return False


def _render_previews_matplotlib(plan, out_dir, env_info):
    """Render real visual 16:9 slide preview PDF + per-slide PNGs + contact sheet using matplotlib."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.patches import FancyBboxPatch

    # Configure safe font list (including CJK if available)
    cands = []
    for f in (
        plan.get("meta", {}).get("font_policy", {}).get("preferred_font"),
        env_info.get("recommended_cjk_font"),
        "Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "DejaVu Sans",
    ):
        if f and f not in cands:
            cands.append(f)
    plt.rcParams["font.sans-serif"] = cands
    plt.rcParams["axes.unicode_minus"] = False

    previews_dir = os.path.join(out_dir, "previews")
    os.makedirs(previews_dir, exist_ok=True)
    pdf_path = os.path.join(out_dir, "slide_previews.pdf")
    contact_path = os.path.join(out_dir, "slide_previews.png")
    png_paths = []

    slides = plan.get("slides", [])
    with PdfPages(pdf_path) as pdf:
        for idx, s in enumerate(slides, start=1):
            fig = plt.figure(figsize=(10.66, 6.0), dpi=120)
            ax = fig.add_axes([0, 0, 1, 1])
            ax.set_xlim(0, 100)
            ax.set_ylim(0, 100)
            ax.axis("off")

            # Background & header bar
            is_backup = s.get("role") == "backup"
            hdr_color = "#334155" if is_backup else "#1B365D"
            ax.add_patch(FancyBboxPatch((0, 0), 100, 100, boxstyle="square,pad=0", facecolor="#FFFFFF", edgecolor="none"))
            ax.add_patch(FancyBboxPatch((0, 82), 100, 18, boxstyle="square,pad=0", facecolor=hdr_color, edgecolor="none"))

            title_wrapped = "\n".join(textwrap.wrap(s.get("assertion_title", ""), width=64)[:2])
            ax.text(3.2, 91, title_wrapped, color="#FFFFFF", fontsize=13.5, fontweight="bold", va="center", ha="left")
            ax.text(97, 94.5, f"{s.get('slide_id', '')} | {int(s.get('allocated_seconds', 0))}s", color="#CBD5E1", fontsize=9, va="center", ha="right")

            # Bullets on left (or full width)
            vis = s.get("visual_element") or {}
            has_vis = vis.get("type", "none") != "none"
            wrap_w = 42 if has_vis else 82
            y_cur = 75
            for b in s.get("key_points", [])[:5]:
                bw = textwrap.wrap(f"- {b}", width=wrap_w)[:3]
                for ln in bw:
                    ax.text(3.5, y_cur, ln, color="#1E293B", fontsize=10.5, va="top", ha="left")
                    y_cur -= 4.6
                y_cur -= 2.2

            # Visual area on right
            if has_vis:
                ax.add_patch(FancyBboxPatch((53, 14), 43.5, 62, boxstyle="round,pad=0.6", facecolor="#F1F5F9", edgecolor="#94A3B8", linewidth=1.2))
                asset = vis.get("asset_path") or ""
                placed_img = False
                if vis.get("type") == "figure" and asset and os.path.isfile(asset) and not asset.lower().endswith(".svg"):
                    try:
                        img_arr = plt.imread(asset)
                        ax_img = fig.add_axes([0.545, 0.21, 0.405, 0.50])
                        ax_img.imshow(img_arr)
                        ax_img.axis("off")
                        placed_img = True
                    except Exception:
                        placed_img = False
                if not placed_img:
                    tag = "[FIGURE_UNAVAILABLE_PLACEHOLDER]" if vis.get("type") == "figure" else f"[{vis.get('type', '').upper()}]"
                    vtxt = f"{tag}\n{vis.get('ref_id', '')}\n\n" + "\n".join(textwrap.wrap(vis.get("caption", "")[:200], width=36))
                    ax.text(74.7, 46, vtxt, color="#334155", fontsize=9.5, va="center", ha="center")
                ax.text(74.7, 16.5, f"Locator: {vis.get('source_locator', '')}", color="#475569", fontsize=8, va="center", ha="center")

            # Footer bar
            ax.add_patch(FancyBboxPatch((0, 0), 100, 8.5, boxstyle="square,pad=0", facecolor="#F8FAFC", edgecolor="#E2E8F0", linewidth=0.8))
            locs = sorted(set(er.get("source_locator", "") for er in s.get("evidence_refs", []) if er.get("source_locator")))
            ftxt = f"[{s.get('evidence_strength', '')}]  |  Stage: {s.get('arc_stage', '')}  |  Evidence: {', '.join(locs[:3]) or 'N/A'}"
            ax.text(3.2, 4.2, ftxt[:115], color="#475569", fontsize=8.5, va="center", ha="left")

            png_p = os.path.join(previews_dir, f"slide_preview-{idx:02d}.png")
            fig.savefig(png_p, dpi=120)
            pdf.savefig(fig, dpi=120)
            plt.close(fig)
            png_paths.append(png_p)

    has_cs = _build_contact_sheet(png_paths, contact_path)
    return {
        "backend": "matplotlib_visual_fallback",
        "pdf_path": pdf_path,
        "png_paths": png_paths,
        "contact_sheet": contact_path if has_cs else "",
        "rendered_page_count": len(png_paths),
        "blank_pages": _check_blank_pngs(png_paths),
    }


def _render_html_preview(plan, out_dir):
    """Zero-dependency HTML slide preview card deck."""
    out_html = os.path.join(out_dir, "slide_preview.html")
    cards = []
    for s in plan.get("slides", []):
        bullets_html = "".join(f"<li>{html.escape(b)}</li>" for b in s.get("key_points", []))
        vis = s.get("visual_element") or {}
        vis_html = ""
        if vis.get("type", "none") != "none":
            vis_html = (
                f'<div class="vis"><strong>{html.escape(vis.get("type", "").upper())} {html.escape(vis.get("ref_id", ""))}</strong>'
                f'<p>{html.escape(vis.get("caption", ""))}</p>'
                f'<code>{html.escape(vis.get("source_locator", ""))}</code></div>'
            )
        cards.append(
            f'<section class="slide {"backup" if s.get("role")=="backup" else ""}">'
            f'<header><span>{html.escape(s.get("slide_id", ""))} ({int(s.get("allocated_seconds", 0))}s)</span>'
            f'<h2>{html.escape(s.get("assertion_title", ""))}</h2></header>'
            f'<div class="body"><ul>{bullets_html}</ul>{vis_html}</div>'
            f'<footer>[{html.escape(s.get("evidence_strength", ""))}] | Notes: {html.escape(s.get("speaker_notes", "")[:180])}</footer>'
            f"</section>"
        )
    doc = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Slide Previews</title>"
        "<style>body{font-family:sans-serif;background:#e2e8f0;padding:24px;} .slide{background:#fff;border-radius:8px;max-width:960px;margin:18px auto;box-shadow:0 2px 8px rgba(0,0,0,.1);overflow:hidden;}"
        ".slide header{background:#1b365d;color:#fff;padding:14px 20px;} .slide.backup header{background:#334155;} .slide h2{margin:6px 0 0;font-size:20px;}"
        ".body{display:flex;gap:18px;padding:18px 20px;} .body ul{flex:1;margin:0;padding-left:20px;line-height:1.5;} .vis{flex:0 0 38%;background:#f1f5f9;border:1px solid #cbd5e1;border-radius:6px;padding:12px;font-size:13px;}"
        "footer{background:#f8fafc;border-top:1px solid #e2e8f0;padding:10px 20px;font-size:12px;color:#475569;}</style></head><body>"
        + "".join(cards)
        + "</body></html>"
    )
    with open(out_html, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    return out_html


def render_deck_previews(plan, pptx_path, out_dir, env_info):
    """Render real PDF/PNG visual previews via LibreOffice+pdftoppm, falling back to matplotlib + HTML."""
    previews_dir = os.path.join(out_dir, "previews")
    os.makedirs(previews_dir, exist_ok=True)
    html_preview = _render_html_preview(plan, out_dir)
    soffice = shutil.which("soffice") or shutil.which("libreoffice")

    if soffice and pptx_path and os.path.isfile(pptx_path):
        profile_dir = tempfile.mkdtemp(prefix="lo_profile_")
        try:
            profile_uri = "file:///" + profile_dir.replace("\\", "/").lstrip("/")
            cmd = [
                soffice, "--headless", "--norestore",
                f"-env:UserInstallation={profile_uri}",
                "--convert-to", "pdf",
                "--outdir", out_dir,
                pptx_path,
            ]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, check=False)
            gen_pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
            target_pdf = os.path.join(out_dir, "slide_previews.pdf")
            if proc.returncode == 0 and os.path.isfile(gen_pdf):
                if os.path.abspath(gen_pdf) != os.path.abspath(target_pdf):
                    shutil.copyfile(gen_pdf, target_pdf)
                png_paths = []
                pdftoppm = shutil.which("pdftoppm")
                if pdftoppm:
                    p_prefix = os.path.join(previews_dir, "slide_preview")
                    subprocess.run([pdftoppm, "-png", "-r", "150", target_pdf, p_prefix], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90, check=False)
                    png_paths = sorted(
                        os.path.join(previews_dir, fn) for fn in os.listdir(previews_dir) if fn.startswith("slide_preview") and fn.endswith(".png")
                    )
                if not png_paths:
                    # Fallback to PyMuPDF PDF->PNG
                    try:
                        import pymupdf
                        doc = pymupdf.open(target_pdf)
                        for pi, page in enumerate(doc, start=1):
                            pp = os.path.join(previews_dir, f"slide_preview-{pi:02d}.png")
                            page.get_pixmap(dpi=150).save(pp)
                            png_paths.append(pp)
                        doc.close()
                    except Exception:
                        pass
                contact_path = os.path.join(out_dir, "slide_previews.png")
                has_cs = _build_contact_sheet(png_paths, contact_path)
                return {
                    "backend": "libreoffice_headless",
                    "pdf_path": target_pdf,
                    "png_paths": png_paths,
                    "contact_sheet": contact_path if has_cs else "",
                    "html_preview": html_preview,
                    "rendered_page_count": len(png_paths),
                    "blank_pages": _check_blank_pngs(png_paths),
                }
        except Exception as exc:
            lo_err = str(exc)
        finally:
            shutil.rmtree(profile_dir, ignore_errors=True)
    else:
        lo_err = "soffice/libreoffice not installed in runtime environment"

    # Fallback to matplotlib visual renderer
    try:
        res = _render_previews_matplotlib(plan, out_dir, env_info)
        res["html_preview"] = html_preview
        res["libreoffice_fallback_reason"] = lo_err
        return res
    except Exception as exc_m:
        return {
            "backend": "html_only_fallback",
            "pdf_path": "",
            "png_paths": [],
            "contact_sheet": "",
            "html_preview": html_preview,
            "rendered_page_count": 0,
            "blank_pages": [],
            "libreoffice_fallback_reason": lo_err,
            "matplotlib_error": str(exc_m),
        }


def build_result_checkpoint(plan, case_brief, talk_index, lint_report, out_paths, render_audit, status="partial"):
    """Assemble Harbor-compliant result.json preserving case_id and all output_contract keys."""
    case_id = case_brief.get("case_id") or plan.get("meta", {}).get("case_id") or "unknown_case"
    sources = [c["file"] for c in talk_index.get("file_checksums", []) if c["file"] not in ("case.json", "task.md")]

    uncertainties = []
    for w in talk_index.get("warnings_and_uncertainties", []):
        uncertainties.append(f"{w.get('source', '')}: {w.get('warning', '')}")
    for w in lint_report.get("warnings", []):
        uncertainties.append(f"[{w.get('code')}] {w.get('slide_id')}: {w.get('message')}")
    if render_audit.get("preview_backend") != "libreoffice_headless":
        uncertainties.append(
            f"[PREVIEW_FALLBACK] Rendered via {render_audit.get('preview_backend')} ({render_audit.get('libreoffice_fallback_reason', 'libreoffice unavailable')})."
        )

    result = {
        "case_id": case_id,
        "status": status,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "talk_brief": {
            "title": plan.get("meta", {}).get("talk_title"),
            "goal": plan.get("meta", {}).get("talk_goal"),
            "audience": plan.get("meta", {}).get("audience_profile"),
            "preset": plan.get("meta", {}).get("preset"),
            "time_budget_sec": lint_report.get("time_budget_sec"),
            "allocated_main_sec": lint_report.get("allocated_main_sec"),
            "main_slide_count": lint_report.get("main_slide_count"),
            "backup_slide_count": lint_report.get("backup_slide_count"),
        },
        "deliverables": out_paths,
        "presentation_deck": out_paths.get("pptx", ""),
        "slide_outline": out_paths.get("outline_md", ""),
        "slide_evidence_map": out_paths.get("evidence_map_json", ""),
        "rendered_previews": {
            "pdf": out_paths.get("preview_pdf", ""),
            "contact_sheet": out_paths.get("preview_contact_sheet", ""),
            "slide_pngs": out_paths.get("preview_pngs", []),
            "html": out_paths.get("preview_html", ""),
        },
        "content_tradeoffs": plan.get("content_tradeoffs", []),
        "qa_preparation": plan.get("qa_bank", []),
        "pacing_and_lint": {
            "status": lint_report.get("status"),
            "error_count": lint_report.get("error_count"),
            "warning_count": lint_report.get("warning_count"),
        },
        "render_and_version_record": render_audit,
        "sources": sources,
        "uncertainty": uncertainties,
        "change_records": render_audit.get("change_records", []),
    }

    # Guarantee EVERY required key in case_brief.required_output_keys is present
    req_keys = case_brief.get("required_output_keys", [])
    key_fallbacks = {
        "slides": plan.get("slides", []),
        "slide_plan": plan.get("slides", []),
        "deck_path": out_paths.get("pptx", ""),
        "pptx_path": out_paths.get("pptx", ""),
        "editable_deck": out_paths.get("pptx", ""),
        "outline_path": out_paths.get("outline_md", ""),
        "speaker_notes": [{"slide_id": s["slide_id"], "notes": s.get("speaker_notes", "")} for s in plan.get("slides", [])],
        "evidence_map": out_paths.get("evidence_map_json", ""),
        "evidence_mapping": out_paths.get("evidence_map_json", ""),
        "qa_bank": plan.get("qa_bank", []),
        "preview_paths": [p for p in [out_paths.get("preview_pdf"), out_paths.get("preview_contact_sheet")] if p],
        "render_record": render_audit,
        "summary": f"Organized {lint_report.get('main_slide_count')} main + {lint_report.get('backup_slide_count')} backup slides ({int(lint_report.get('allocated_main_sec', 0))}s / {int(lint_report.get('time_budget_sec', 0))}s budget).",
        "tradeoffs": plan.get("content_tradeoffs", []),
        "limitations": [x.get("text", "") for x in talk_index.get("limitations_caveats", [])[:5]],
    }
    for rk in req_keys:
        if rk not in result:
            result[rk] = key_fallbacks.get(rk, f"[POPULATED_FROM_DELIVERABLES] See deliverables & slide_evidence_map.json for '{rk}'")

    return result


def main():
    ap = argparse.ArgumentParser(description="Academic slide deck scaffolder, pacing/load auditor, .pptx compiler, and visual preview renderer.")
    ap.add_argument("--talk-index", required=True, help="Path to /app/work/talk_index.json from Script 1.")
    ap.add_argument("--case-brief", required=True, help="Path to /app/work/case_brief.json from Script 1.")
    ap.add_argument("--preset-config", default="", help="Optional path to talk_presets_rubric.json.")
    ap.add_argument("--scaffold", default="", help="Write a calibrated starter deck_plan.json to this path.")
    ap.add_argument("--preset", default="", help="Override talk preset (e.g., 5min_lightning, 12min_conference, 25min_defense, group_meeting).")
    ap.add_argument("--audience", default="", help="Override audience profile.")
    ap.add_argument("--duration-sec", type=int, default=0, help="Override main talk duration in seconds.")
    ap.add_argument("--min-slides", type=int, default=0, help="Override minimum main slides.")
    ap.add_argument("--max-slides", type=int, default=0, help="Override maximum main slides.")
    ap.add_argument("--plan", default="", help="Path to finalized deck_plan.json to lint & compile.")
    ap.add_argument("--output-dir", default="/app/output", help="Output directory for editable deliverables and previews.")
    ap.add_argument("--work-dir", default="", help="Scratch dir (defaults to dirname of talk-index).")
    ap.add_argument("--template", default="", help="Optional path to .pptx/.potx master template.")
    ap.add_argument("--starting-deck", default="", help="Optional path to existing .pptx starting deck to adapt.")
    ap.add_argument("--pptx-out", default="", help="Explicit output path for .pptx (defaults to <output-dir>/presentation.pptx).")
    ap.add_argument("--no-pptx", action="store_true", default=False, help="Skip .pptx compilation (emit Markdown + Evidence Map only).")
    ap.add_argument("--render-previews", action="store_true", default=True, help="Render real PDF/PNG visual previews.")
    ap.add_argument("--no-render-previews", dest="render_previews", action="store_false", help="Skip PDF/PNG visual preview rendering.")
    ap.add_argument("--init-checkpoint", default="", help="Optional path to write early Harbor-compliant result.json checkpoint.")
    args = ap.parse_args()

    talk_index = load_json(args.talk_index)
    case_brief = load_json(args.case_brief)
    cfg = load_preset_config(args.preset_config)
    work_dir = args.work_dir or os.path.dirname(os.path.abspath(args.talk_index))
    os.makedirs(work_dir, exist_ok=True)

    # Mode A: Scaffold starter blueprint
    if args.scaffold:
        overrides = {
            "preset": args.preset or None,
            "audience": args.audience or None,
            "duration_sec": args.duration_sec or None,
            "min_slides": args.min_slides or None,
            "max_slides": args.max_slides or None,
        }
        starter = scaffold_deck_plan(talk_index, case_brief, cfg, overrides)
        save_json(args.scaffold, starter)
        print(
            f"[OK] Scaffolded starter deck plan -> {args.scaffold} | "
            f"preset={starter['meta']['preset']} duration={starter['meta']['time_budget_sec']}s "
            f"slides={len(starter['slides'])}"
        )
        if not args.plan:
            return

    if not args.plan:
        ap.error("Provide --scaffold <path> and/or --plan <path>.")

    plan = load_json(args.plan)
    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)

    # 1. Run pacing & cognitive-load linter
    lint_report = lint_deck_plan(plan, talk_index, case_brief, cfg)
    lint_path = os.path.join(work_dir, "plan_lint_report.json")
    save_json(lint_path, lint_report)

    # 2. Compile editable .pptx
    env_info = case_brief.get("environment", {})
    tpl_path = args.template or plan.get("meta", {}).get("template_source") or case_brief.get("primary_template_path") or ""
    start_path = args.starting_deck or plan.get("meta", {}).get("starting_deck_source") or case_brief.get("primary_starting_deck_path") or ""
    pptx_out = args.pptx_out or os.path.join(out_dir, "presentation.pptx")

    pptx_meta = {"backend": "skipped", "mode": "none", "slide_count": 0, "font_used": "", "change_records": []}
    if not args.no_pptx:
        try:
            import pptx  # noqa: F401
            pptx_meta = _compile_pptx_with_python_pptx(plan, pptx_out, tpl_path, start_path, work_dir, env_info)
        except ImportError:
            pptx_meta = _compile_pptx_ooxml_stdlib(plan, pptx_out, tpl_path, start_path, env_info)
        except Exception as exc:
            pptx_meta = _compile_pptx_ooxml_stdlib(plan, pptx_out, tpl_path, start_path, env_info)
            pptx_meta["python_pptx_error"] = str(exc)
    else:
        pptx_out = ""

    # 3. Render visual previews
    prev_meta = {"backend": "skipped", "pdf_path": "", "png_paths": [], "contact_sheet": "", "html_preview": "", "rendered_page_count": 0, "blank_pages": []}
    if args.render_previews:
        prev_meta = render_deck_previews(plan, pptx_out, out_dir, env_info)

    # Font compliance record
    inspected_decks = talk_index.get("templates_and_decks", [])
    missing_tpl_fonts = []
    for d in inspected_decks:
        missing_tpl_fonts.extend(d.get("missing_fonts_in_env", []))
    render_audit = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "pptx_backend": pptx_meta["backend"],
        "pptx_mode": pptx_meta["mode"],
        "pptx_path": pptx_out,
        "pptx_slide_count": pptx_meta["slide_count"],
        "template_source": tpl_path,
        "starting_deck_source": start_path,
        "preview_backend": prev_meta["backend"],
        "preview_pdf": prev_meta.get("pdf_path", ""),
        "preview_contact_sheet": prev_meta.get("contact_sheet", ""),
        "preview_pngs": prev_meta.get("png_paths", []),
        "preview_html": prev_meta.get("html_preview", ""),
        "rendered_page_count": prev_meta.get("rendered_page_count", 0),
        "blank_pages": prev_meta.get("blank_pages", []),
        "libreoffice_fallback_reason": prev_meta.get("libreoffice_fallback_reason", ""),
        "font_audit": {
            "applied_font": pptx_meta.get("font_used", ""),
            "missing_template_fonts_in_env": sorted(set(missing_tpl_fonts)),
            "has_cjk_font_in_env": env_info.get("has_cjk_font", False),
        },
        "change_records": pptx_meta.get("change_records", []),
    }
    render_audit_path = os.path.join(work_dir, "render_audit.json")
    save_json(render_audit_path, render_audit)

    # 4. Write editable Markdown outline & Slide-to-Paper Evidence Map
    outline_path = os.path.join(out_dir, "slide_outline.md")
    md_text = render_markdown_outline(plan, lint_report, render_audit)
    with open(outline_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_text)

    ev_map_path = os.path.join(out_dir, "slide_evidence_map.json")
    ev_map = build_evidence_map(plan, talk_index, lint_report)
    save_json(ev_map_path, ev_map)

    out_paths = {
        "outline_md": outline_path,
        "evidence_map_json": ev_map_path,
        "pptx": pptx_out,
        "preview_pdf": prev_meta.get("pdf_path", ""),
        "preview_contact_sheet": prev_meta.get("contact_sheet", ""),
        "preview_pngs": prev_meta.get("png_paths", []),
        "preview_html": prev_meta.get("html_preview", ""),
    }

    # 5. Optional Stage-2 early checkpoint / result.json
    if args.init_checkpoint:
        ckpt = build_result_checkpoint(plan, case_brief, talk_index, lint_report, out_paths, render_audit, status="partial")
        save_json(args.init_checkpoint, ckpt)
        print(f"[OK] Wrote checkpoint result.json -> {args.init_checkpoint}")

    print(
        f"[OK] slide_plan_builder completed | lint={lint_report['status']} "
        f"(err={lint_report['error_count']}, warn={lint_report['warning_count']}) | "
        f"main={lint_report['main_slide_count']} backup={lint_report['backup_slide_count']} | "
        f"time={int(lint_report['allocated_main_sec'])}s/{int(lint_report['time_budget_sec'])}s | "
        f"pptx={pptx_meta['backend']} preview={prev_meta['backend']}"
    )
    print(f"     -> {outline_path}")
    print(f"     -> {ev_map_path}")
    if pptx_out:
        print(f"     -> {pptx_out}")
    print(f"     -> {render_audit_path}")


if __name__ == "__main__":
    main()
