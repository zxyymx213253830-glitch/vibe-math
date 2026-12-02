#!/usr/bin/env python3
"""Script 2: Deterministic Bilingual Alignment, Register & Terminology Enforcement Engine.

Aligns source & target paragraphs/sentences (1:1, 1:N, N:1), enforces locked
terminology across title/abstract/body/captions/tables/conclusions, detects
Chinglish (EN) and translationese (ZH) register issues, builds editable bilingual
& standalone target deliverables under /app/output/, writes /app/work/alignment_audit.json,
and supports both Stage-2 early checkpointing (--init-checkpoint) and full Harbor
result.json assembly (--build-result).
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _bilingual_core import (  # noqa: E402
    DEFAULT_HONESTY_MARKERS,
    detect_garble_or_mojibake,
    detect_register_issues,
    extract_epistemic_profile,
    extract_equations_and_latex,
    extract_output_contract_keys,
    load_rubric,
    read_text_with_fallback,
    term_in_text,
    write_json,
    write_text,
)


def _load_json_safe(path: Optional[str]) -> Dict[str, Any]:
    if not path or not os.path.isfile(path):
        return {}
    text, _enc, _warn = read_text_with_fallback(path)
    return json.loads(text)


def _load_translations(path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Load translations from a single JSON file, a directory of chunk JSONs, or marked Markdown."""
    if not path:
        return {}

    files: List[str] = []
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "*.json")))
    elif os.path.isfile(path):
        files = [path]
    else:
        matched = sorted(glob.glob(path))
        files = [f for f in matched if os.path.isfile(f)]

    mapping: Dict[str, Dict[str, Any]] = {}
    for fp in files:
        ext = os.path.splitext(fp)[1].lower()
        text, _enc, _warn = read_text_with_fallback(fp)
        if ext in (".md", ".markdown", ".txt", ".tex"):
            # Parse <!-- P001 --> ... blocks
            parts = re.split(r"<!--\s*(P\d{3,4})\s*-->", text)
            for i in range(1, len(parts), 2):
                uid = parts[i].strip()
                body = parts[i + 1].strip() if i + 1 < len(parts) else ""
                mapping[uid] = {
                    "unit_id": uid,
                    "target_text": body,
                    "alignment_type": "1:1",
                    "adaptations": [],
                    "uncertainty": [],
                }
            continue

        data = json.loads(text)
        entries: List[Any] = []
        if isinstance(data, dict):
            if isinstance(data.get("units"), list):
                entries = data["units"]
            elif isinstance(data.get("translations"), list):
                entries = data["translations"]
            elif isinstance(data.get("translations"), dict):
                for uid, val in data["translations"].items():
                    if isinstance(val, str):
                        entries.append({"unit_id": uid, "target_text": val})
                    elif isinstance(val, dict):
                        rec = dict(val)
                        rec.setdefault("unit_id", uid)
                        entries.append(rec)
            else:
                for k, v in data.items():
                    if re.fullmatch(r"P\d{3,4}", str(k)):
                        if isinstance(v, str):
                            entries.append({"unit_id": k, "target_text": v})
                        elif isinstance(v, dict):
                            rec = dict(v)
                            rec.setdefault("unit_id", k)
                            entries.append(rec)
        elif isinstance(data, list):
            entries = data

        for item in entries:
            if not isinstance(item, dict):
                continue
            uid = str(item.get("unit_id") or item.get("id") or "").strip()
            if not uid:
                continue
            mapping[uid] = {
                "unit_id": uid,
                "target_text": str(item.get("target_text") if item.get("target_text") is not None else item.get("target", "")),
                "alignment_type": str(item.get("alignment_type") or "1:1"),
                "merged_into": item.get("merged_into"),
                "sentence_map": item.get("sentence_map") or [],
                "adaptations": item.get("adaptations") or [],
                "uncertainty": item.get("uncertainty") or [],
            }
    return mapping


def _active_glossary_terms(glossary_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_terms = glossary_data.get("terms", []) if isinstance(glossary_data, dict) else []
    active: List[Dict[str, Any]] = []
    for t in raw_terms:
        if not isinstance(t, dict):
            continue
        if t.get("status") == "ignored":
            continue
        src = str(t.get("source", "")).strip()
        tgt = str(t.get("target", "")).strip()
        if src and tgt:
            active.append(t)
    return active


def _target_lang_from_direction(direction: str) -> str:
    if direction == "zh2en":
        return "en"
    if direction == "en2zh":
        return "zh"
    return "bilingual"


def _check_glossary_for_unit(
    unit: Dict[str, Any],
    target_text: str,
    adaptations: List[Dict[str, Any]],
    locked_terms: List[Dict[str, Any]],
    introduced_acronyms: set,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Verify locked glossary compliance on a single aligned unit."""
    src_text = unit["source_text"]
    terms_applied: List[str] = []
    violations: List[Dict[str, Any]] = []
    overridden_terms = {
        str(a.get("term", "")).strip().lower()
        for a in adaptations
        if isinstance(a, dict) and a.get("operation") == "term_override"
    }

    for term in locked_terms:
        src_forms = [term["source"]] + [a for a in term.get("source_aliases", []) if a]
        matched_src = next((sf for sf in src_forms if term_in_text(sf, src_text)), None)
        if not matched_src:
            continue

        tgt_forms = [term["target"]] + [a for a in term.get("target_aliases", []) if a]
        acr = str(term.get("acronym", "")).strip()
        if acr and (acr in target_text):
            introduced_acronyms.add(acr)

        found_target = any(term_in_text(tf, target_text) for tf in tgt_forms)
        found_acr = bool(acr and acr in introduced_acronyms and term_in_text(acr, target_text))

        if found_target or found_acr:
            terms_applied.append(f"{term['source']} -> {term['target']}" + (f" ({acr})" if acr else ""))
        elif term["source"].lower() in overridden_terms or term.get("term_id", "").lower() in overridden_terms:
            terms_applied.append(f"{term['source']} -> [documented override]")
        else:
            violations.append({
                "code": "GLOSSARY_DRIFT",
                "unit_id": unit["unit_id"],
                "role": unit["role"],
                "section": unit["section"],
                "term_id": term.get("term_id", ""),
                "source_term": term["source"],
                "expected_target": term["target"],
                "acronym": acr,
                "message": (
                    f"Unit {unit['unit_id']} ({unit['section']} / {unit['role']}): source contains "
                    f"'{matched_src}', expected locked target '{term['target']}'"
                    + (f" (or acronym '{acr}')" if acr else "")
                    + "."
                ),
            })
    return terms_applied, violations


def _render_terminology_markdown(glossary_data: Dict[str, Any], locked_terms: List[Dict[str, Any]]) -> str:
    lines = [
        "# Locked Bilingual Terminology Table (术语锁定表)",
        "",
        f"- **Case ID**: `{glossary_data.get('case_id', 'unknown')}`",
        f"- **Direction**: `{glossary_data.get('direction', 'auto')}`",
        f"- **Locked Terms**: {len(locked_terms)}",
        f"- **Open Conflicts**: {len(glossary_data.get('conflicts', []))}",
        "",
        "| Term ID | Source Term | Locked Target Term | Acronym | Discipline / Notes | Status |",
        "|---|---|---|---|---|---|",
    ]
    for t in locked_terms:
        note = " / ".join(x for x in [t.get("discipline", ""), t.get("notes", "")] if x) or "—"
        lines.append(
            f"| `{t.get('term_id', '')}` | {t.get('source', '')} | {t.get('target', '')} | "
            f"{t.get('acronym', '') or '—'} | {note.replace('|', '/')} | `{t.get('status', 'locked')}` |"
        )
    if not locked_terms:
        lines.append("| — | *(No locked domain terms recorded)* | — | — | — | — |")

    conflicts = glossary_data.get("conflicts", [])
    if conflicts:
        lines.extend(["", "## Glossary Conflicts Requiring Author Confirmation (`[GLOSSARY_CONFLICT]`)", ""])
        for c in conflicts:
            lines.append(
                f"- **[GLOSSARY_CONFLICT]** `{c.get('source', '')}`: `{c.get('existing_target', '')}` vs "
                f"`{c.get('conflicting_target', '')}` — {c.get('resolution', '')}"
            )
    return "\n".join(lines) + "\n"


def _render_bilingual_markdown(
    case_id: str,
    direction: str,
    task_mode: str,
    aligned_units: List[Dict[str, Any]],
    locked_terms: List[Dict[str, Any]],
    adaptation_records: List[Dict[str, Any]],
    uncertainty_items: List[Dict[str, Any]],
    coverage_pct: float,
    status: str,
) -> str:
    lines = [
        f"# Bilingual Aligned Scholarly Manuscript — `{case_id}`",
        "",
        "| Metadata | Value |",
        "|---|---|",
        f"| `case_id` | `{case_id}` |",
        f"| Direction / Mode | `{direction}` / `{task_mode}` |",
        f"| Coverage | {sum(1 for u in aligned_units if u['translated'])}/{len(aligned_units)} units ({coverage_pct:.1f}%) |",
        f"| Status | `{status}` |",
        "",
        "## 1. Locked Terminology Table",
        "",
        "| Term ID | Source | Locked Target | Acronym | Status |",
        "|---|---|---|---|---|",
    ]
    if locked_terms:
        for t in locked_terms:
            lines.append(
                f"| `{t.get('term_id', '')}` | {t.get('source', '')} | {t.get('target', '')} | "
                f"{t.get('acronym', '') or '—'} | `{t.get('status', 'locked')}` |"
            )
    else:
        lines.append("| — | *(None locked)* | — | — | — |")

    lines.extend(["", "## 2. Paragraph-Aligned Bilingual Text", ""])
    for u in aligned_units:
        loc = f"{u['source_file']}:L{u['line_start']}-L{u['line_end']}"
        if u.get("page") is not None:
            loc += f" (p.{u['page']})"
        lines.append(f"### `{u['unit_id']}` — {u['section']} (`{u['role']}` | alignment: `{u['alignment_type']}`)")
        lines.append("")
        lines.append(f"- **Source** (`{loc}`):")
        for sline in u["source_text"].splitlines():
            lines.append(f"  > {sline}")
        lines.append("- **Target**:")
        if u["target_text"].strip():
            for tline in u["target_text"].splitlines():
                lines.append(f"  > {tline}")
        elif u.get("merged_into"):
            lines.append(f"  > *(Merged into `{u['merged_into']}` per documented N:1 academic restructuring)*")
        else:
            lines.append("  > `[PENDING_TRANSLATION]`")
        if u.get("terms_applied"):
            lines.append(f"- **Locked Terms**: {', '.join(u['terms_applied'])}")
        if u.get("adaptations"):
            ad_str = "; ".join(
                f"[{a.get('operation', 'adaptation')}] {a.get('reason', '')} (fidelity: {a.get('fidelity_impact', 'preserved')})"
                for a in u["adaptations"]
            )
            lines.append(f"- **Adaptation Rationale**: {ad_str}")
        if u.get("register_flags"):
            rf_str = "; ".join(f"{r['rule_id']}: {r['matched']}" for r in u["register_flags"])
            lines.append(f"- **Register Notes**: {rf_str}")
        lines.append("")

    lines.extend(["## 3. Structural Adaptation & Fidelity Log", ""])
    if adaptation_records:
        lines.append("| Unit ID | Operation | Rationale | Fidelity Impact |")
        lines.append("|---|---|---|---|")
        for a in adaptation_records:
            lines.append(
                f"| `{a['unit_id']}` | `{a.get('operation', '')}` | "
                f"{str(a.get('reason', '')).replace('|', '/')} | `{a.get('fidelity_impact', 'preserved')}` |"
            )
    else:
        lines.append("*(All units translated 1:1 without structural splits/merges.)*")

    lines.extend(["", "## 4. Uncertainty & Author Confirmation Queue", ""])
    if uncertainty_items:
        for item in uncertainty_items:
            lines.append(
                f"- **{item.get('marker', '[NEEDS_AUTHOR_CONFIRMATION]')}** "
                f"(`{item.get('locator', 'global')}`): {item.get('message', '')}"
            )
    else:
        lines.append("*(No unresolved uncertainties flagged.)*")

    return "\n".join(lines) + "\n"


def _render_standalone_target(aligned_units: List[Dict[str, Any]], as_tex: bool = False) -> str:
    """Build clean standalone target manuscript preserving section, table, caption, and ref order."""
    blocks: List[str] = []
    for u in aligned_units:
        if u.get("merged_into"):
            continue
        tgt = u["target_text"].strip()
        if not tgt:
            tgt = f"[PENDING_TRANSLATION: {u['unit_id']}]"
        blocks.append(tgt)
    body = "\n\n".join(blocks).strip() + "\n"
    if not as_tex:
        return body
    if r"\documentclass" in body:
        return body
    return (
        "% Standalone target LaTeX manuscript generated by bilingual_align_audit.py\n"
        "% Review preamble packages for CJK (ctex/xeCJK) or bibliography style as needed.\n"
        + body
    )


def _build_harbor_result(
    case_data: Dict[str, Any],
    case_id: str,
    direction: str,
    task_mode: str,
    status: str,
    output_dir: str,
    aligned_units: List[Dict[str, Any]],
    locked_terms: List[Dict[str, Any]],
    adaptation_records: List[Dict[str, Any]],
    uncertainty_items: List[Dict[str, Any]],
    audit_summary: Dict[str, Any],
    standalone_target_text: str,
    bilingual_md_path: str,
    target_md_path: str,
    target_tex_path: Optional[str],
    term_md_path: str,
    extra_fields: Dict[str, Any],
) -> Dict[str, Any]:
    """Assemble Harbor /app/output/result.json honoring verbatim case_id & all output_contract keys."""
    sources_map = [
        {
            "unit_id": u["unit_id"],
            "role": u["role"],
            "section": u["section"],
            "source_file": u["source_file"],
            "line_range": f"{u['line_start']}-{u['line_end']}",
            "page": u["page"],
            "alignment_type": u["alignment_type"],
            "translated": u["translated"],
            "terms_applied": u["terms_applied"],
        }
        for u in aligned_units
    ]

    deliverables: Dict[str, Any] = {
        "bilingual_manuscript": bilingual_md_path,
        "target_manuscript": target_md_path,
        "terminology_table": term_md_path,
    }
    if target_tex_path:
        deliverables["target_manuscript_tex"] = target_tex_path

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "direction": direction,
        "task_mode": task_mode,
        "target_deliverables": deliverables,
        "target_manuscript_text": standalone_target_text,
        "terminology_lock": locked_terms,
        "sources": sources_map,
        "change_records": adaptation_records,
        "uncertainty": uncertainty_items,
        "audit_summary": audit_summary,
    }

    # Merge explicit extra fields first (user/agent provided)
    for k, v in extra_fields.items():
        if k != "case_id":
            result[k] = v

    # Ensure EVERY required output_contract key from case.json is present and populated
    contract_keys = extract_output_contract_keys(case_data)
    alias_values: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "sources": sources_map,
        "source_mapping": sources_map,
        "evidence": sources_map,
        "provenance": sources_map,
        "change_records": adaptation_records,
        "revision_log": adaptation_records,
        "adaptations": adaptation_records,
        "adaptation_log": adaptation_records,
        "uncertainty": uncertainty_items,
        "uncertainties": uncertainty_items,
        "review_items": uncertainty_items,
        "human_review_items": uncertainty_items,
        "terminology": locked_terms,
        "glossary": locked_terms,
        "terminology_table": locked_terms,
        "terminology_lock": locked_terms,
        "bilingual_manuscript": bilingual_md_path,
        "bilingual_text": bilingual_md_path,
        "aligned_manuscript": aligned_units,
        "alignment": sources_map,
        "alignments": sources_map,
        "target_manuscript": standalone_target_text,
        "translated_text": standalone_target_text,
        "translation": standalone_target_text,
        "output_text": standalone_target_text,
        "deliverables": deliverables,
        "artifacts": deliverables,
        "summary": audit_summary,
        "verification_summary": audit_summary,
    }
    for key in contract_keys:
        if key not in result or result[key] is None:
            if key in alias_values:
                result[key] = alias_values[key]
            else:
                # Populate honestly with structured deliverables/status reference rather than leaving absent
                result[key] = {
                    "populated_from": "bilingual_align_audit",
                    "status": status,
                    "deliverables": deliverables,
                    "unit_count": len(aligned_units),
                }

    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 2: Bilingual alignment, register/glossary audit & deliverable builder.")
    ap.add_argument("--index", required=True, help="Path to bilingual_index.json from Script 1.")
    ap.add_argument("--glossary", default=None, help="Path to glossary_locked.json or glossary_draft.json.")
    ap.add_argument("--translations", default=None, help="Path to translations JSON file, chunk directory, or marked Markdown.")
    ap.add_argument("--case", default="/input/case.json", help="Path to Harbor /input/case.json.")
    ap.add_argument("--rubric", default=None, help="Path to bilingual_style_rubric.json.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for alignment_audit.json.")
    ap.add_argument("--output-dir", default="/app/output", help="Output directory for editable deliverables.")
    ap.add_argument("--emit-tex", action="store_true", help="Also write target_manuscript.tex.")
    ap.add_argument("--extra-fields", default=None, help="Optional JSON file with extra case-specific output_contract fields.")
    ap.add_argument("--init-checkpoint", default=None, help="Write an honest Stage-2 partial checkpoint to this result.json path.")
    ap.add_argument("--build-result", default=None, help="Write final Harbor result.json to this path.")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    os.makedirs(args.output_dir, exist_ok=True)

    index_data = _load_json_safe(args.index)
    if not index_data or "units" not in index_data:
        print(f"[ERROR] Invalid or missing bilingual_index.json at {args.index}", file=sys.stderr)
        return 2

    glossary_data = _load_json_safe(args.glossary) if args.glossary else {}
    case_data = _load_json_safe(args.case)
    extra_fields = _load_json_safe(args.extra_fields) if args.extra_fields else {}
    rubric = load_rubric(args.rubric)

    case_id = str(case_data.get("case_id") or index_data.get("case_id") or "unknown_case")
    direction = str(index_data.get("direction") or "zh2en")
    task_mode = str(index_data.get("task_mode") or f"{direction}_translation")
    target_lang = _target_lang_from_direction(direction)

    translations_map = _load_translations(args.translations)
    locked_terms = _active_glossary_terms(glossary_data)

    aligned_units: List[Dict[str, Any]] = []
    glossary_violations: List[Dict[str, Any]] = []
    register_violations: List[Dict[str, Any]] = []
    hype_violations: List[Dict[str, Any]] = []
    latex_errors: List[Dict[str, Any]] = []
    garble_errors: List[Dict[str, Any]] = []
    adaptation_records: List[Dict[str, Any]] = []
    uncertainty_items: List[Dict[str, Any]] = []
    introduced_acronyms: set = set()

    # Carry forward glossary conflicts & polysemy alerts into uncertainty register
    for c in glossary_data.get("conflicts", []):
        uncertainty_items.append({
            "marker": "[GLOSSARY_CONFLICT]",
            "locator": c.get("locator", "glossary"),
            "message": f"Term '{c.get('source', '')}': '{c.get('existing_target', '')}' vs '{c.get('conflicting_target', '')}'. {c.get('resolution', '')}",
        })
    for p in glossary_data.get("polysemy_alerts", []):
        if not any(t.get("source", "").lower() == str(p.get("term", "")).lower() for t in locked_terms):
            uncertainty_items.append({
                "marker": "[NEEDS_AUTHOR_CONFIRMATION]",
                "locator": p.get("first_locator", "glossary"),
                "message": f"Discipline-sensitive polysemous term '{p.get('term', '')}' not yet locked in glossary.",
            })

    missing_units: List[str] = []
    for u in index_data["units"]:
        uid = u["unit_id"]
        tr = translations_map.get(uid, {})
        target_text = str(tr.get("target_text", ""))
        merged_into = tr.get("merged_into")
        alignment_type = str(tr.get("alignment_type") or ("N:1" if merged_into else "1:1"))
        adaptations = list(tr.get("adaptations") or [])
        unit_uncertainties = list(tr.get("uncertainty") or [])

        translated = bool(target_text.strip()) or bool(merged_into)
        if not translated:
            missing_units.append(uid)

        terms_applied: List[str] = []
        reg_flags: List[Dict[str, str]] = []

        if target_text.strip():
            terms_applied, g_viol = _check_glossary_for_unit(
                u, target_text, adaptations, locked_terms, introduced_acronyms
            )
            glossary_violations.extend(g_viol)

            # Skip style check on pure equations, raw references, or tables
            if u["role"] not in ("equation_block", "reference"):
                reg_flags = detect_register_issues(target_text, target_lang, rubric)
                for rf in reg_flags:
                    register_violations.append({"unit_id": uid, "role": u["role"], **rf})

            # Promotional hype injection check (present in target, absent in source)
            src_hype = set(u.get("anchors", {}).get("epistemic", {}).get("promotional_hype", []))
            tgt_epi = extract_epistemic_profile(target_text, rubric)
            if tgt_epi["promotional_hype"] and not src_hype:
                hype_violations.append({
                    "unit_id": uid,
                    "matched": tgt_epi["promotional_hype"],
                    "message": f"Unit {uid}: promotional/non-academic hype injected ({tgt_epi['promotional_hype']}).",
                })

            # LaTeX delimiter & garble check
            eq_check = extract_equations_and_latex(target_text)
            for be in eq_check["balance_errors"]:
                latex_errors.append({"unit_id": uid, "message": be})
            for ge in detect_garble_or_mojibake(target_text):
                garble_errors.append({"unit_id": uid, "message": ge})

            # Capture any explicit honesty markers embedded in target text
            for mk in DEFAULT_HONESTY_MARKERS:
                if mk in target_text:
                    uncertainty_items.append({
                        "marker": mk,
                        "locator": uid,
                        "message": f"Explicit honesty marker {mk} recorded in target unit {uid}.",
                    })

        for ad in adaptations:
            if isinstance(ad, dict):
                adaptation_records.append({
                    "unit_id": uid,
                    "operation": ad.get("operation", "restructure"),
                    "reason": ad.get("reason", ""),
                    "fidelity_impact": ad.get("fidelity_impact", "preserved"),
                })
        for unc in unit_uncertainties:
            if isinstance(unc, str) and unc.strip():
                uncertainty_items.append({"marker": "[NEEDS_AUTHOR_CONFIRMATION]", "locator": uid, "message": unc.strip()})
            elif isinstance(unc, dict):
                uncertainty_items.append({
                    "marker": unc.get("marker", "[NEEDS_AUTHOR_CONFIRMATION]"),
                    "locator": unc.get("locator", uid),
                    "message": unc.get("message", ""),
                })

        aligned_units.append({
            "unit_id": uid,
            "role": u["role"],
            "section": u["section"],
            "source_file": u["source_file"],
            "line_start": u["line_start"],
            "line_end": u["line_end"],
            "page": u["page"],
            "source_text": u["source_text"],
            "target_text": target_text,
            "alignment_type": alignment_type,
            "merged_into": merged_into,
            "translated": translated,
            "terms_applied": terms_applied,
            "adaptations": adaptations,
            "register_flags": reg_flags,
        })

    total_units = len(aligned_units)
    translated_count = sum(1 for u in aligned_units if u["translated"])
    coverage_pct = (100.0 * translated_count / total_units) if total_units else 0.0

    if args.init_checkpoint:
        status = "partial"
        if missing_units:
            uncertainty_items.append({
                "marker": "[NEEDS_AUTHOR_CONFIRMATION]",
                "locator": "checkpoint",
                "message": f"Early Stage-2 checkpoint initialized: {translated_count}/{total_units} units translated so far; remaining {len(missing_units)} units pending.",
            })
    else:
        if total_units == 0:
            status = "failed"
        elif len(missing_units) == 0:
            status = "completed"
        else:
            status = "partial"
            uncertainty_items.append({
                "marker": "[NEEDS_AUTHOR_CONFIRMATION]",
                "locator": "coverage",
                "message": f"Partial deliverable: {len(missing_units)} source unit(s) remain untranslated ({missing_units[:10]}).",
            })

    # Write editable deliverables to output_dir
    bilingual_md_path = os.path.join(args.output_dir, "bilingual_manuscript.md")
    target_md_path = os.path.join(args.output_dir, "target_manuscript.md")
    term_md_path = os.path.join(args.output_dir, "terminology_table.md")
    emit_tex = bool(args.emit_tex or index_data.get("source_is_tex"))
    target_tex_path = os.path.join(args.output_dir, "target_manuscript.tex") if emit_tex else None

    bilingual_md = _render_bilingual_markdown(
        case_id, direction, task_mode, aligned_units, locked_terms,
        adaptation_records, uncertainty_items, coverage_pct, status,
    )
    standalone_target = _render_standalone_target(aligned_units, as_tex=False)
    term_md = _render_terminology_markdown(glossary_data or {"case_id": case_id, "direction": direction}, locked_terms)

    write_text(bilingual_md_path, bilingual_md)
    write_text(target_md_path, standalone_target)
    write_text(term_md_path, term_md)
    if target_tex_path:
        write_text(target_tex_path, _render_standalone_target(aligned_units, as_tex=True))

    audit_summary = {
        "total_units": total_units,
        "translated_units": translated_count,
        "missing_units": missing_units,
        "coverage_pct": round(coverage_pct, 2),
        "locked_term_count": len(locked_terms),
        "glossary_violation_count": len(glossary_violations),
        "register_warning_count": sum(1 for r in register_violations if r.get("severity") == "warning"),
        "register_info_count": sum(1 for r in register_violations if r.get("severity") != "warning"),
        "hype_violation_count": len(hype_violations),
        "latex_error_count": len(latex_errors),
        "garble_error_count": len(garble_errors),
        "adaptation_count": len(adaptation_records),
        "uncertainty_count": len(uncertainty_items),
    }

    audit_payload = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "direction": direction,
        "task_mode": task_mode,
        "status": status,
        "deliverables": {
            "bilingual_manuscript": bilingual_md_path,
            "target_manuscript": target_md_path,
            "target_manuscript_tex": target_tex_path,
            "terminology_table": term_md_path,
        },
        "summary": audit_summary,
        "glossary_violations": glossary_violations,
        "register_violations": register_violations,
        "hype_violations": hype_violations,
        "latex_errors": latex_errors,
        "garble_errors": garble_errors,
        "adaptation_records": adaptation_records,
        "uncertainty": uncertainty_items,
        "aligned_units": aligned_units,
    }
    write_json(os.path.join(args.work_dir, "alignment_audit.json"), audit_payload)

    result_target_path = args.init_checkpoint or args.build_result
    if result_target_path:
        result_obj = _build_harbor_result(
            case_data=case_data,
            case_id=case_id,
            direction=direction,
            task_mode=task_mode,
            status=status,
            output_dir=args.output_dir,
            aligned_units=aligned_units,
            locked_terms=locked_terms,
            adaptation_records=adaptation_records,
            uncertainty_items=uncertainty_items,
            audit_summary=audit_summary,
            standalone_target_text=standalone_target,
            bilingual_md_path=bilingual_md_path,
            target_md_path=target_md_path,
            target_tex_path=target_tex_path,
            term_md_path=term_md_path,
            extra_fields=extra_fields,
        )
        write_json(result_target_path, result_obj)

    tag = "CHECKPOINT OK" if args.init_checkpoint else "ALIGN+AUDIT OK"
    print(
        f"[{tag}] case_id={case_id} status={status} coverage={translated_count}/{total_units} ({coverage_pct:.1f}%) "
        f"glossary_drift={len(glossary_violations)} register_warn={audit_summary['register_warning_count']} "
        f"hype={len(hype_violations)} latex_err={len(latex_errors)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
