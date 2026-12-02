#!/usr/bin/env python3
"""Script 3: Independent strict verifier for academic presentation packages.

Audits slide_outline.md, slide_evidence_map.json, deck_plan.json, optional .pptx & rendered
previews, and /app/output/result.json against talk_index.json and /input/case.json.

Exit codes:
  0 -> PASS (0 errors, or non-strict mode)
  1 -> FAIL (1+ errors in --strict mode)

Python 3.8+ stdlib only (zero external dependencies).
"""

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}

FIG_REF_RE = re.compile(
    r"(?i)\b(?:Figures?|Figs?\.?)\s*([A-Z]?\d+(?:[a-z]|\.\d+)?)\b|"
    r"(?:图)\s*([A-Z]?\d+(?:[a-z]|\.\d+)?)"
)

TABLE_REF_RE = re.compile(
    r"(?i)\b(?:Tables?|Tabs?\.?)\s*([A-Z]?\d+(?:\.\d+)?)\b|"
    r"(?:表)\s*([A-Z]?\d+(?:\.\d+)?)"
)

EQ_REF_RE = re.compile(
    r"(?i)\b(?:Equations?|Eqs?\.?)\s*\(?([A-Z]?\d+(?:\.\d+)?)\)?|"
    r"(?:公式|式)\s*[\(（]?([A-Z]?\d+(?:\.\d+)?)[\)）]?"
)

# Quantitative tokens to ground against source index
CLAIM_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"((?:[+\-\u2212]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[+\-\u2212]?\d+(?:\.\d+)?)(?:[eE][+\-]?\d+)?)"
    r"\s*(%|pp|pts|ms|us|ns|s|sec|min|mins|minute|minutes|h|hr|hrs|Hz|kHz|MHz|GHz|KB|MB|GB|TB|FLOPs|GFLOPs|TFLOPs|M|B|K|x|\u00d7|dB|fps|tok/s|W|mW|V|mV|nm|um|mm|cm|m|km|kg|g|mg|deg|倍|毫秒|秒|分钟|小时|万|亿|例|次|组|epochs|layers|samples|patients|subjects|runs|seeds|heads|params|parameters)?"
    r"(?![A-Za-z0-9_])",
    re.I,
)

# Preceding structural label words whose following bare integer is an index, not a metric
STRUCTURAL_PREFIX_RE = re.compile(
    r"(?i)(?:slide|page|section|sec\.?|chapter|part|step|stage|phase|fig\.?|figure|table|tab\.?|eq\.?|equation|item|point|question|backup|tier|level|layer|block|version|v|图|表|公式|式|第)\s*[\(\[]?$"
)

LIMITATION_DISCLOSURE_RE = re.compile(
    r"(?i)\b(limitation|limitations|caveat|caveats|assumption|assumptions|boundary|boundaries|"
    r"failure\s+mode|fails?\s+when|degrades?\s+when|degrades?\s+under|only\s+(?:tested|evaluated|validated)|"
    r"threat(?:s)?\s+to\s+validity|future\s+work|does\s+not\s+generalize|out\s+of\s+scope|"
    r"not\s+yet\s+(?:tested|validated|generalize)|requires?\s+kernel\s+retuning)\b|"
    r"(?:局限|不足|前提假设|适用边界|边界条件|失效|退化|仅在|尚未验证|未来工作)"
)

SCAFFOLD_LEAK_RE = re.compile(
    r"(?i)\b(?:TODO|TBD|FIXME|LOREM\s+IPSUM)\b|Refine with exact|Refine from source material"
)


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
    if not text:
        return {"en_words": 0, "zh_chars": 0}
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    non_cjk = re.sub(r"[\u4e00-\u9fff]+", " ", text)
    en_words = len(re.findall(r"[A-Za-z0-9]+(?:[\-\.'%/][A-Za-z0-9]+)*", non_cjk))
    return {"en_words": en_words, "zh_chars": zh_chars}


def lexical_tokens(text):
    if not text:
        return set()
    low = text.lower()
    return set(re.findall(r"[a-z0-9]{2,}", low)) | set(re.findall(r"[\u4e00-\u9fff]", low))


def jaccard_overlap(text_a, text_b):
    ta, tb = lexical_tokens(text_a), lexical_tokens(text_b)
    if not ta or not tb:
        return 0.0
    return round(len(ta & tb) / float(len(ta | tb)), 3)


def is_generic_topic_title(title, cfg):
    if not title:
        return True
    cleaned = re.sub(r"^[\d\.\)\-\s:：]+", "", title.strip())
    cleaned = re.sub(r"[\s:：\-–—\.]+$", "", cleaned).lower()
    blocklist = set(t.lower() for t in cfg.get("generic_topic_titles", []))
    if cleaned in blocklist:
        return True
    m = text_metrics(cleaned)
    if m["en_words"] <= 2 and m["zh_chars"] <= 4 and cleaned in (
        "intro", "bg", "eval", "exp", "demo", "q&a", "qa", "refs", "appendix"
    ):
        return True
    return False


DELTA_CUE_RE = re.compile(
    r"(?i)(?:^[+\-\u2212]|\b(?:by|delta|diff(?:erence)?|gain|drop|drops|reduce[sd]?|reduction|faster|slower|higher|lower|more|less|fewer|within|over|above|below|margin|gap|outperforms?|beats?|improves?|saves?)\b|提升|降低|减少|增加|高出|低于|快|慢|相差|差距|微升|下降|上升)"
)


def build_source_number_bank(talk_index):
    """Collect all grounded numeric values, raw strings, and unit-grouped numbers from talk_index.json."""
    raw_strings = set()
    float_values = []
    float_set = set()
    by_unit = {}

    def add_num(num_str, unit=""):
        cleaned = str(num_str).replace(",", "").replace("\u2212", "-").strip()
        if not cleaned:
            return
        raw_strings.add(cleaned.lstrip("+"))
        try:
            fv = float(cleaned)
            if fv not in float_set:
                float_set.add(fv)
                float_values.append(fv)
            if abs(fv) not in float_set:
                float_set.add(abs(fv))
                float_values.append(abs(fv))
            ukey = (unit or "").strip().lower()
            if ukey:
                by_unit.setdefault(ukey, set()).add(abs(fv))
        except ValueError:
            pass

    nl = talk_index.get("numeric_lookup", {})
    for s in nl.get("numeric_strings", []):
        add_num(s)
    for m in talk_index.get("numbers_metrics", []):
        u = m.get("unit", "")
        if "value" in m:
            add_num(m["value"], u)
        if m.get("raw"):
            m_n = re.search(r"[+\-\u2212]?\d[\d,]*(?:\.\d+)?(?:[eE][+\-]?\d+)?", m["raw"])
            if m_n:
                add_num(m_n.group(0), u)
    # Table column groups for exact same-column pairwise diffs
    table_col_groups = []
    for tbl in talk_index.get("tables", []):
        cols = {}
        headers = tbl.get("headers") or []
        for row in tbl.get("rows", []):
            for ci, cell in enumerate(row):
                h_low = str(headers[ci]).lower() if ci < len(headers) else ""
                u_hint = "%" if ("%" in h_low or "pct" in h_low or "acc" in h_low) else ("ms" if "ms" in h_low else "")
                for m_n in re.finditer(r"[+\-\u2212]?\d[\d,]*(?:\.\d+)?(?:[eE][+\-]?\d+)?", str(cell)):
                    add_num(m_n.group(0), u_hint)
                    try:
                        cols.setdefault(ci, set()).add(abs(float(m_n.group(0).replace(",", "").replace("\u2212", "-"))))
                    except ValueError:
                        pass
        for vals in cols.values():
            if len(vals) >= 2:
                table_col_groups.append(sorted(vals))
    # Also include years appearing in citations
    for cit in talk_index.get("citations", []):
        for ym in re.finditer(r"\b(19|20)\d{2}\b", str(cit.get("citation", ""))):
            add_num(ym.group(0))
    # Also scan narrative skeleton snippets just in case numbers_metrics hit cap
    for _, items in (talk_index.get("narrative_skeleton") or {}).items():
        for it in items:
            for m_n in re.finditer(r"[+\-\u2212]?\d[\d,]*(?:\.\d+)?(?:[eE][+\-]?\d+)?", it.get("text", "")):
                add_num(m_n.group(0))
    for lim in talk_index.get("limitations_caveats", []):
        for m_n in re.finditer(r"[+\-\u2212]?\d[\d,]*(?:\.\d+)?(?:[eE][+\-]?\d+)?", lim.get("text", "")):
            add_num(m_n.group(0))

    return raw_strings, float_values, by_unit, table_col_groups


def check_number_grounded(num_str, unit, raw_strings, float_values, by_unit=None, table_col_groups=None, is_delta_ctx=False):
    """Return ('exact'|'rounded'|'derived_diff'|'ungrounded', matched_value)."""
    cleaned = num_str.replace(",", "").replace("\u2212", "-").strip()
    no_plus = cleaned.lstrip("+")
    if no_plus in raw_strings or no_plus.lstrip("-") in raw_strings:
        return "exact", no_plus
    try:
        val = float(cleaned)
    except ValueError:
        return "exact", cleaned

    # Exact float match (within 1e-6) or unsigned match (e.g., '-12.5' vs '12.5')
    for sv in float_values:
        if abs(val - sv) <= 1e-6 or abs(abs(val) - abs(sv)) <= 1e-6:
            return "exact", sv

    # Exact pairwise difference of same-unit / same-table-column source values when phrased as delta
    if is_delta_ctx and abs(val) > 0:
        cand_groups = []
        ukey = (unit or "").strip().lower()
        if by_unit and ukey in by_unit:
            cand_groups.append(sorted(by_unit[ukey]))
        if table_col_groups:
            cand_groups.extend(table_col_groups)
        for grp in cand_groups:
            if len(grp) > 60:
                continue
            for i in range(len(grp)):
                for j in range(i + 1, len(grp)):
                    diff = abs(grp[j] - grp[i])
                    if abs(abs(val) - diff) <= 1e-4:
                        return "derived_diff", f"|{grp[j]} - {grp[i]}|"

    # Rounding match: if claimed number has d decimal places (or 0 if integer), check if source rounds to it
    if "." in no_plus:
        dec = len(no_plus.split(".")[1])
        tol = 0.5001 * (10 ** (-dec))
        for sv in float_values:
            if abs(abs(val) - abs(sv)) <= tol:
                return "rounded", sv
    else:
        # Integer with unit like '94%' matching '94.2%'
        if unit in ("%", "ms", "s", "MB", "GB", "M", "B", "K", "pp", "pts"):
            for sv in float_values:
                if abs(abs(val) - abs(sv)) <= 0.5001:
                    return "rounded", sv

    return "ungrounded", None


def extract_claim_numbers(text, exempt_talk_nums):
    """Extract quantitative claims that must be grounded in source material."""
    found = []
    if not text:
        return found
    for m in CLAIM_NUM_RE.finditer(text):
        raw_full = m.group(0).strip()
        num_str = m.group(1)
        unit = (m.group(2) or "").strip()
        prefix = text[max(0, m.start() - 28):m.start()]
        suffix = text[m.end():min(len(text), m.end() + 28)]

        # Skip if part of a citation bracket like [1] or [12]
        if prefix.rstrip().endswith("[") and suffix.lstrip().startswith(("]", ",", "-")):
            continue
        # Skip if preceded by structural keyword like "Slide 3", "Fig. 2", "Table 1", "Eq. (2)"
        if STRUCTURAL_PREFIX_RE.search(prefix) and not unit and "." not in num_str:
            continue
        # Skip slide/qa identifiers already matched or locator suffix :p3 / :L12
        if re.search(r":(?:p|L|row|table)$", prefix):
            continue
        if re.search(r"[A-Za-z]-$", prefix) and not unit:
            continue

        cleaned = num_str.replace(",", "").replace("\u2212", "-").strip()
        try:
            fv = float(cleaned)
        except ValueError:
            continue

        # Skip small bare structural integers (0..5) without units, decimals, or explicit +/- signs
        if not unit and "." not in cleaned and not cleaned.startswith(("+", "-")) and 0 <= fv <= 5:
            continue

        # Skip talk-logistics durations matching time_budget/qa_budget/slide_slot (e.g., "12 min talk", "12-minute conference oral", "3 min Q&A", "60s")
        if abs(fv) in exempt_talk_nums:
            if unit.lower() in ("min", "mins", "minute", "minutes", "s", "sec", "分钟", "秒") or re.match(r"^\s*-?\s*(?:min|minute|minutes|sec|seconds|分钟|秒)\b", suffix, re.I):
                if re.search(r"(?i)(?:talk|presentation|oral|slot|budget|q&a|qa|format|duration|time|slide|lightning|conference|seminar|defense|汇报|演讲|问答|时长)", prefix + " " + suffix):
                    continue

        # Skip slide counts like "10 main slides"
        if not unit and re.match(r"^\s*(?:main\s+|backup\s+)?(?:slides?|页|张)\b", suffix, re.I):
            continue

        is_delta = bool(cleaned.startswith(("+", "-")) or DELTA_CUE_RE.search(prefix + " " + raw_full + " " + suffix))
        found.append({"raw": raw_full, "num": cleaned, "unit": unit, "value": fv, "is_delta": is_delta})
    return found


def build_locator_bounds(talk_index):
    """Build file -> {max_page, max_line} map from talk_index.json."""
    bounds = {}
    for c in talk_index.get("file_checksums", []):
        fn = c.get("file", "")
        if fn:
            bounds[fn] = {"max_page": None, "max_line": None}
            bounds[os.path.basename(fn)] = bounds[fn]
    for doc in talk_index.get("documents", []):
        fn = doc.get("file", "")
        if not fn:
            continue
        b = {"max_page": doc.get("page_count"), "max_line": doc.get("line_count")}
        bounds[fn] = b
        bounds[os.path.basename(fn)] = b
    for asset in talk_index.get("figure_assets", []):
        fn = asset.get("source_file", "")
        if fn and fn not in bounds:
            bounds[fn] = {"max_page": None, "max_line": None}
            bounds[os.path.basename(fn)] = bounds[fn]
    return bounds


def validate_locator(locator, bounds):
    """Validate a source locator string like 'paper.pdf:p4:L12' or 'notes.md:L20'."""
    if not locator or not isinstance(locator, str):
        return False, "Empty locator"
    loc = locator.strip()
    # Allow explicit honesty token when item is genuinely not in source
    if loc in ("[NOT_REPORTED]", "[MISSING_IN_SOURCE]"):
        return True, "honesty_marker"

    parts = loc.split(":")
    fname = parts[0].strip()
    if fname not in bounds:
        return False, f"File '{fname}' not found in talk_index input files"
    b = bounds[fname]
    for part in parts[1:]:
        pm = re.match(r"^p(\d+)$", part)
        if pm:
            pnum = int(pm.group(1))
            if b["max_page"] is not None and (pnum < 1 or pnum > int(b["max_page"])):
                return False, f"Page p{pnum} out of bounds for '{fname}' (1..{b['max_page']})"
            continue
        lm = re.match(r"^L(\d+)$", part)
        if lm:
            lnum = int(lm.group(1))
            # Only enforce max_line when no page qualifier (since page line numbers reset per page)
            if not any(re.match(r"^p\d+$", x) for x in parts[1:]):
                if b["max_line"] is not None and (lnum < 1 or lnum > int(b["max_line"])):
                    return False, f"Line L{lnum} out of bounds for '{fname}' (1..{b['max_line']})"
    return True, "ok"


def inspect_pptx_artifact(pptx_path):
    """Pure-Python OOXML verification of compiled .pptx artifact."""
    info = {
        "exists": False,
        "valid_zip": False,
        "slide_count": 0,
        "notes_slide_count": 0,
        "slide_texts": [],
        "notes_texts": [],
        "errors": [],
    }
    if not pptx_path or not os.path.isfile(pptx_path):
        info["errors"].append(f"PPTX file does not exist: {pptx_path}")
        return info
    info["exists"] = True
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            names = set(zf.namelist())
            if "ppt/presentation.xml" not in names:
                info["errors"].append("Invalid PPTX: missing ppt/presentation.xml")
                return info
            info["valid_zip"] = True
            slides = sorted(
                (n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
            )
            notes = sorted(
                (n for n in names if re.match(r"^ppt/notesSlides/notesSlide\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
            )
            info["slide_count"] = len(slides)
            info["notes_slide_count"] = len(notes)
            for sf in slides:
                root = ET.fromstring(zf.read(sf))
                txt = " ".join(t.text for t in root.findall(".//a:t", NS) if t.text)
                info["slide_texts"].append(txt)
            for nf in notes:
                root = ET.fromstring(zf.read(nf))
                txt = " ".join(t.text for t in root.findall(".//a:t", NS) if t.text)
                info["notes_texts"].append(txt)
    except Exception as exc:
        info["errors"].append(f"Corrupt PPTX archive: {exc}")
    return info


def main():
    ap = argparse.ArgumentParser(description="Independent strict grounding, pacing, evidence-map, render, and output-contract verifier.")
    ap.add_argument("--talk-index", required=True, help="Path to /app/work/talk_index.json.")
    ap.add_argument("--case-brief", required=True, help="Path to /app/work/case_brief.json.")
    ap.add_argument("--plan", required=True, help="Path to /app/work/deck_plan.json.")
    ap.add_argument("--outline", required=True, help="Path to /app/output/slide_outline.md.")
    ap.add_argument("--evidence-map", required=True, help="Path to /app/output/slide_evidence_map.json.")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--pptx", default="", help="Optional path to /app/output/presentation.pptx.")
    ap.add_argument("--render-audit", default="", help="Optional path to /app/work/render_audit.json.")
    ap.add_argument("--preset-config", default="", help="Optional path to talk_presets_rubric.json.")
    ap.add_argument("--report-out", required=True, help="Output path for verification JSON report.")
    ap.add_argument("--strict", action="store_true", default=False, help="Exit with code 1 if any verification error is found.")
    ap.add_argument("--finalize-result", action="store_true", default=False, help="Update result.json with verification summary and promote status to 'completed' when PASS.")
    args = ap.parse_args()

    talk_index = load_json(args.talk_index)
    case_brief = load_json(args.case_brief)
    plan = load_json(args.plan)
    ev_map = load_json(args.evidence_map)
    result_obj = load_json(args.result_json)
    cfg = load_preset_config(args.preset_config)

    outline_text = ""
    if os.path.isfile(args.outline):
        with open(args.outline, "r", encoding="utf-8") as f:
            outline_text = f.read()

    render_audit = {}
    if args.render_audit and os.path.isfile(args.render_audit):
        render_audit = load_json(args.render_audit)
    elif isinstance(result_obj.get("render_and_version_record"), dict):
        render_audit = result_obj["render_and_version_record"]

    errors = []
    warnings = []
    info_notes = []

    def add_err(gate, code, target, msg):
        errors.append({"gate": gate, "code": code, "target": target, "message": msg})

    def add_warn(gate, code, target, msg):
        warnings.append({"gate": gate, "code": code, "target": target, "message": msg})

    # Setup lookup structures
    raw_nums, float_nums, by_unit_nums, table_col_groups = build_source_number_bank(talk_index)
    bounds = build_locator_bounds(talk_index)
    valid_figs = set(f["norm_id"] for f in talk_index.get("figures", []))
    valid_tables = set(t["norm_id"] for t in talk_index.get("tables", []))
    valid_eqs = set(e["norm_id"] for e in talk_index.get("equations", []))
    fig_status_by_id = {f["norm_id"]: f.get("image_status", "missing_image_asset") for f in talk_index.get("figures", [])}

    meta = plan.get("meta", {})
    slides = plan.get("slides", [])
    main_slides = [s for s in slides if s.get("role", "main") == "main"]
    slide_ids = set(s.get("slide_id", "") for s in slides)

    time_budget = float(meta.get("time_budget_sec") or case_brief.get("constraints", {}).get("duration_sec") or 720)
    qa_budget = float(meta.get("qa_budget_sec") or case_brief.get("constraints", {}).get("qa_budget_sec") or 180)
    exempt_talk_nums = {
        time_budget, round(time_budget / 60.0, 2), int(time_budget // 60),
        qa_budget, round(qa_budget / 60.0, 2), int(qa_budget // 60),
    }
    for s in slides:
        exempt_talk_nums.add(float(s.get("allocated_seconds") or 0))

    # --- GATE 1: Numeric & Metric Grounding (Slides + Speaker Notes + Q&A) ---
    checked_numbers = 0
    ungrounded_numbers = 0

    def audit_text_numbers(text, target, field_label):
        nonlocal checked_numbers, ungrounded_numbers
        for cn in extract_claim_numbers(text, exempt_talk_nums):
            checked_numbers += 1
            status, matched = check_number_grounded(
                cn["num"], cn["unit"], raw_nums, float_nums,
                by_unit=by_unit_nums, table_col_groups=table_col_groups, is_delta_ctx=cn.get("is_delta", False),
            )
            if status == "rounded":
                info_notes.append(f"Rounding match in {target}.{field_label}: '{cn['raw']}' ~= source {matched}")
            elif status == "derived_diff":
                info_notes.append(f"Derived pairwise diff in {target}.{field_label}: '{cn['raw']}' = {matched}")
            elif status == "ungrounded":
                ungrounded_numbers += 1
                add_err(
                    "numeric_grounding",
                    "FABRICATED_OR_UNGROUNDED_NUMBER",
                    f"{target}.{field_label}",
                    f"Quantitative claim '{cn['raw']}' (val={cn['value']}) could not be traced to any number in talk_index.json.",
                )

    for s in slides:
        sid = s.get("slide_id", "S?")
        audit_text_numbers(s.get("assertion_title", ""), sid, "assertion_title")
        for bi, kp in enumerate(s.get("key_points", []), start=1):
            audit_text_numbers(kp, sid, f"key_points[{bi}]")
        audit_text_numbers(s.get("speaker_notes", ""), sid, "speaker_notes")

    for qa in plan.get("qa_bank", []):
        qid = qa.get("qa_id", "Q?")
        audit_text_numbers(qa.get("concise_answer", ""), qid, "concise_answer")

    # --- GATE 2: Figure, Table & Equation Reference Integrity ---
    def audit_visual_refs(text, target):
        if not text:
            return
        for m in FIG_REF_RE.finditer(text):
            fid = f"fig:{(m.group(1) or m.group(2)).strip().lower()}"
            if fid not in valid_figs:
                add_err("visual_refs", "NONEXISTENT_VISUAL_REFERENCE", target, f"Referenced figure '{m.group(0)}' ({fid}) does not exist in source talk_index.json.")
        for m in TABLE_REF_RE.finditer(text):
            tid = f"table:{(m.group(1) or m.group(2)).strip().lower()}"
            if tid not in valid_tables:
                add_err("visual_refs", "NONEXISTENT_VISUAL_REFERENCE", target, f"Referenced table '{m.group(0)}' ({tid}) does not exist in source talk_index.json.")
        for m in EQ_REF_RE.finditer(text):
            eid = f"eq:{(m.group(1) or m.group(2)).strip().lower()}"
            if eid not in valid_eqs:
                add_err("visual_refs", "NONEXISTENT_VISUAL_REFERENCE", target, f"Referenced equation '{m.group(0)}' ({eid}) does not exist in source talk_index.json.")

    for s in slides:
        sid = s.get("slide_id", "S?")
        vis = s.get("visual_element") or {}
        combined_s = "\n".join([
            s.get("assertion_title", ""),
            "\n".join(s.get("key_points", [])),
            s.get("speaker_notes", ""),
            vis.get("ref_id", ""),
        ])
        audit_visual_refs(combined_s, sid)
        if vis.get("type") == "figure":
            asset = vis.get("asset_path") or ""
            if not asset or not os.path.isfile(asset):
                st = vis.get("status", "")
                if st not in ("missing_image_asset", "placeholder_missing") and "[FIGURE_UNAVAILABLE_PLACEHOLDER]" not in outline_text:
                    add_err(
                        "visual_refs",
                        "SILENT_MISSING_FIGURE",
                        sid,
                        f"Figure '{vis.get('ref_id', '')}' has no local image asset but is not disclosed as placeholder_missing / [FIGURE_UNAVAILABLE_PLACEHOLDER].",
                    )
            else:
                m_f = FIG_REF_RE.search(vis.get("ref_id", ""))
                if m_f:
                    fid = f"fig:{(m_f.group(1) or m_f.group(2)).strip().lower()}"
                    if fig_status_by_id.get(fid) == "low_res_warning":
                        add_warn("visual_refs", "LOW_RES_FIGURE_USED", sid, f"Figure '{vis.get('ref_id', '')}' was flagged [LOW_RES_FIGURE] during intake.")

    for qa in plan.get("qa_bank", []):
        audit_visual_refs(qa.get("concise_answer", ""), qa.get("qa_id", "Q?"))

    # --- GATE 3: Source Locator Existence & Slide Evidence Map Completeness ---
    ev_slides = ev_map.get("slides", [])
    if len(ev_slides) != len(slides):
        add_err("evidence_map", "EVIDENCE_MAP_SLIDE_MISMATCH", "slide_evidence_map.json", f"Evidence map has {len(ev_slides)} slides vs deck_plan {len(slides)}.")

    for es in ev_slides:
        sid = es.get("slide_id", "S?")
        role = es.get("role", "main")
        stage = es.get("arc_stage", "")
        erefs = es.get("evidence_refs", [])
        if role == "main" and stage != "title" and not erefs:
            add_err("evidence_map", "MISSING_SLIDE_EVIDENCE_MAP", sid, "Main content slide has zero evidence_refs entries.")
        for er in erefs:
            ok, reason = validate_locator(er.get("source_locator", ""), bounds)
            if not ok:
                add_err("evidence_map", "INVALID_SOURCE_LOCATOR", sid, f"Invalid locator '{er.get('source_locator', '')}': {reason}")
        vis_loc = (es.get("visual_element") or {}).get("source_locator", "")
        if vis_loc:
            ok, reason = validate_locator(vis_loc, bounds)
            if not ok:
                add_err("evidence_map", "INVALID_SOURCE_LOCATOR", f"{sid}.visual_element", f"Invalid visual locator '{vis_loc}': {reason}")

    for td in ev_map.get("content_tradeoffs", []):
        loc = td.get("source_locator", "")
        if loc:
            ok, reason = validate_locator(loc, bounds)
            if not ok:
                add_err("evidence_map", "INVALID_SOURCE_LOCATOR", "content_tradeoffs", f"Invalid tradeoff locator '{loc}': {reason}")

    # --- GATE 4: Independent Time-Budget & Slide-Count Arithmetic ---
    total_alloc = sum(float(s.get("allocated_seconds") or 0) for s in main_slides)
    tol_err = float(cfg.get("time_budget_tolerances", {}).get("overrun_error_ratio", 1.05))
    if time_budget > 0 and total_alloc > time_budget * tol_err:
        add_err(
            "pacing",
            "TIME_BUDGET_OVERRUN",
            "DECK",
            f"Main slides allocate {total_alloc:.0f}s vs target budget {time_budget:.0f}s ({total_alloc / time_budget:.2f}x > {tol_err}x).",
        )

    sc_case = case_brief.get("constraints", {}).get("slide_count", {})
    sc_meta = meta.get("target_slide_count", {})
    exact_sc = sc_case.get("exact") or sc_meta.get("exact")
    max_sc = sc_case.get("max") or sc_meta.get("max")
    if exact_sc and len(main_slides) != int(exact_sc):
        add_err("pacing", "SLIDE_COUNT_VIOLATION", "DECK", f"Main slide count {len(main_slides)} != exact requirement {exact_sc}.")
    elif max_sc and len(main_slides) > int(max_sc):
        add_err("pacing", "SLIDE_COUNT_VIOLATION", "DECK", f"Main slide count {len(main_slides)} > max allowed {max_sc}.")

    if not outline_text.strip():
        add_err("deliverables", "MISSING_OUTLINE_MD", args.outline, "Editable slide_outline.md is missing or empty.")

    # --- GATE 5: Cognitive Load & Assertion-Evidence Quality ---
    cl = cfg.get("cognitive_load_limits", {})
    max_en_err = int(cl.get("max_on_slide_words_en_error", 95))
    max_zh_err = int(cl.get("max_on_slide_chars_zh_error", 170))
    max_bullets = int(cl.get("max_bullets_per_slide", 5))
    min_notes_chars = int(cl.get("min_speaker_notes_chars_main", 25))
    max_jacc = float(cl.get("max_notes_slide_overlap_jaccard", 0.78))

    for s in slides:
        sid = s.get("slide_id", "S?")
        role = s.get("role", "main")
        stage = s.get("arc_stage", "")
        title = (s.get("assertion_title") or "").strip()
        bullets = s.get("key_points") or []
        notes = (s.get("speaker_notes") or "").strip()

        tm = text_metrics(title + "\n" + "\n".join(bullets))
        if tm["en_words"] > max_en_err or tm["zh_chars"] > max_zh_err:
            add_err("cognitive_load", "WALL_OF_TEXT", sid, f"On-slide text ({tm['en_words']} EN words, {tm['zh_chars']} ZH chars) exceeds hard cap ({max_en_err}/{max_zh_err}).")
        if len(bullets) > max_bullets:
            add_err("cognitive_load", "TOO_MANY_BULLETS", sid, f"Slide has {len(bullets)} bullets (max {max_bullets}).")
        if role == "main" and stage != "title" and is_generic_topic_title(title, cfg):
            add_err("assertion_evidence", "GENERIC_TOPIC_TITLE", sid, f"Slide title '{title}' is a generic topic label rather than an Assertion-Evidence takeaway.")
        if role == "main" and len(notes) < min_notes_chars:
            add_err("speaker_notes", "MISSING_SPEAKER_NOTES", sid, f"Main slide speaker notes too short ({len(notes)} chars < {min_notes_chars}).")
        elif role == "main" and bullets:
            j = jaccard_overlap("\n".join(bullets), notes)
            if j >= max_jacc:
                add_warn("speaker_notes", "NOTES_DUPLICATE_SLIDE", sid, f"Speaker notes heavily duplicate on-slide bullets (Jaccard={j}).")

    # --- GATE 6: Core Arc, Limitation Honesty & Claim Strength Calibration ---
    present_stages = set(s.get("arc_stage") for s in main_slides)
    for req_st in ("problem_context", "method_design", "evidence_results", "limitations_takeaway"):
        if req_st not in present_stages:
            add_err("narrative_arc", "MISSING_ARC_STAGE", "DECK", f"Main slides omit required narrative stage '{req_st}'.")

    source_has_limits = bool(talk_index.get("limitations_caveats"))
    if source_has_limits:
        main_limit_text = "\n".join(
            (s.get("assertion_title", "") + " " + " ".join(s.get("key_points", [])) + " " + s.get("speaker_notes", ""))
            for s in main_slides
            if s.get("arc_stage") == "limitations_takeaway" or LIMITATION_DISCLOSURE_RE.search(s.get("assertion_title", ""))
        )
        qa_has_limit = any(q.get("category") == "limitations_scope" for q in plan.get("qa_bank", []))
        if not LIMITATION_DISCLOSURE_RE.search(main_limit_text):
            add_err(
                "scientific_honesty",
                "MISSING_LIMITATIONS_DISCLOSURE",
                "DECK",
                "Source paper reports explicit limitations/caveats, but main slides do not disclose substantive limitations/assumptions/boundaries.",
            )
        if not qa_has_limit:
            add_warn("scientific_honesty", "MISSING_LIMITATION_QA", "qa_bank", "No Q&A item covers 'limitations_scope'.")

    overclaims = [p.lower() for p in cfg.get("overclaim_phrases", [])]
    for s in slides:
        sid = s.get("slide_id", "S?")
        low_txt = (s.get("assertion_title", "") + " " + " ".join(s.get("key_points", [])) + " " + s.get("speaker_notes", "")).lower()
        for phrase in overclaims:
            if phrase in low_txt:
                add_err("scientific_honesty", "OVERSTATED_CLAIM_STRENGTH", sid, f"Overstated absolute claim phrase '{phrase}' detected.")

    # --- GATE 7: Q&A Preparation & Consistency ---
    qa_bank = plan.get("qa_bank", [])
    if not qa_bank:
        add_err("qa_readiness", "MISSING_QA_BANK", "qa_bank", "Deck plan contains zero anticipated Q&A entries.")
    for qa in qa_bank:
        qid = qa.get("qa_id", "Q?")
        for lsid in qa.get("linked_slides", []):
            if lsid not in slide_ids:
                add_err("qa_readiness", "BROKEN_QA_SLIDE_LINK", qid, f"Linked slide '{lsid}' does not exist in deck slides.")
        for loc in qa.get("source_locators", []):
            ok, reason = validate_locator(loc, bounds)
            if not ok:
                add_err("qa_readiness", "INVALID_SOURCE_LOCATOR", qid, f"Invalid Q&A locator '{loc}': {reason}")

    # --- GATE 8: Editable PPTX & Rendered Visual Previews ---
    pptx_path = args.pptx or result_obj.get("presentation_deck") or render_audit.get("pptx_path") or ""
    pptx_check = None
    if pptx_path:
        pptx_check = inspect_pptx_artifact(pptx_path)
        for pe in pptx_check["errors"]:
            add_err("pptx_artifact", "INVALID_PPTX", pptx_path, pe)
        if pptx_check["valid_zip"]:
            if pptx_check["slide_count"] != len(slides):
                add_err("pptx_artifact", "PPTX_SLIDE_COUNT_MISMATCH", pptx_path, f"PPTX has {pptx_check['slide_count']} slides vs plan {len(slides)}.")
            if pptx_check["notes_slide_count"] < len(main_slides):
                add_warn("pptx_artifact", "PPTX_MISSING_NOTES_XML", pptx_path, f"PPTX has {pptx_check['notes_slide_count']} notes slides for {len(main_slides)} main slides.")
            for si, stxt in enumerate(pptx_check["slide_texts"], start=1):
                if SCAFFOLD_LEAK_RE.search(stxt):
                    add_err("pptx_artifact", "UNREFINED_SCAFFOLD_PLACEHOLDER", f"PPTX:slide{si}", "Unrefined placeholder/TODO text leaked into compiled PPTX.")

    preview_pdf = render_audit.get("preview_pdf") or (result_obj.get("rendered_previews") or {}).get("pdf") or ""
    preview_cs = render_audit.get("preview_contact_sheet") or (result_obj.get("rendered_previews") or {}).get("contact_sheet") or ""
    preview_html = render_audit.get("preview_html") or (result_obj.get("rendered_previews") or {}).get("html") or ""
    has_real_visual = any(p and os.path.isfile(p) and os.path.getsize(p) > 100 for p in (preview_pdf, preview_cs))
    if pptx_path and not has_real_visual:
        if preview_html and os.path.isfile(preview_html) and os.path.getsize(preview_html) > 100:
            add_warn("preview_render", "NO_PDF_PNG_PREVIEW", "rendered_previews", "Only HTML preview found; real rendered PDF/PNG preview missing.")
        else:
            add_err("preview_render", "MISSING_RENDERED_PREVIEW", "rendered_previews", "PPTX produced without any valid rendered preview artifact.")
    if render_audit.get("blank_pages"):
        add_warn("preview_render", "BLANK_RENDERED_SLIDES", "rendered_previews", f"Potential blank rendered slide PNGs: {render_audit['blank_pages']}")

    # --- GATE 9: Harbor result.json & output_contract Compliance + Scaffold Leak Scan ---
    expected_cid = case_brief.get("case_id", "")
    actual_cid = result_obj.get("case_id", "")
    if expected_cid and actual_cid != expected_cid:
        add_err("output_contract", "CASE_ID_MISMATCH", "result.json", f"result.json case_id '{actual_cid}' != input case_id '{expected_cid}'.")

    for rk in case_brief.get("required_output_keys", []):
        if rk not in result_obj or result_obj[rk] is None or result_obj[rk] == "":
            add_err("output_contract", "MISSING_OUTPUT_CONTRACT_KEY", "result.json", f"Required output_contract key '{rk}' is missing or empty in result.json.")

    for hkey in ("status", "sources", "uncertainty"):
        if hkey not in result_obj:
            add_err("output_contract", "MISSING_HARBOR_FIELD", "result.json", f"Required Harbor metadata field '{hkey}' missing in result.json.")
    if "change_records" not in result_obj and "render_and_version_record" not in result_obj:
        add_err("output_contract", "MISSING_CHANGE_RECORDS", "result.json", "Missing change_records / render_and_version_record in result.json.")

    # Check scaffold leaks across outline & plan
    for label, blob in [
        ("slide_outline.md", outline_text),
        ("deck_plan.json", json.dumps(plan, ensure_ascii=False)),
    ]:
        m_leak = SCAFFOLD_LEAK_RE.search(blob)
        if m_leak:
            add_err("hygiene", "UNREFINED_SCAFFOLD_PLACEHOLDER", label, f"Unrefined placeholder text detected: '{m_leak.group(0)}'")

    status = "PASS" if not errors else "FAIL"
    report = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": expected_cid or actual_cid,
        "status": status,
        "summary": {
            "error_count": len(errors),
            "warning_count": len(warnings),
            "checked_quantitative_claims": checked_numbers,
            "ungrounded_quantitative_claims": ungrounded_numbers,
            "main_slide_count": len(main_slides),
            "total_slide_count": len(slides),
            "allocated_main_sec": total_alloc,
            "time_budget_sec": time_budget,
            "pptx_verified": bool(pptx_check and pptx_check.get("valid_zip")),
            "real_visual_preview_verified": has_real_visual,
        },
        "errors": errors,
        "warnings": warnings,
        "info_notes": info_notes[:50],
    }
    save_json(args.report_out, report)

    # Optional finalization of result.json
    if args.finalize_result:
        result_obj["verification"] = {
            "status": status,
            "report_path": os.path.abspath(args.report_out),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "checked_quantitative_claims": checked_numbers,
        }
        result_obj["status"] = "completed" if status == "PASS" else "partial"
        if errors:
            u_list = list(result_obj.get("uncertainty") or [])
            for e in errors[:10]:
                tag = f"[VERIFY_ERROR:{e['code']}] {e['target']}: {e['message']}"
                if tag not in u_list:
                    u_list.append(tag)
            result_obj["uncertainty"] = u_list
        save_json(args.result_json, result_obj)

    print(
        f"[{status}] slides_grounding_verify | case_id={report['case_id']} | "
        f"errors={len(errors)} warnings={len(warnings)} | "
        f"nums_checked={checked_numbers} ungrounded={ungrounded_numbers} | "
        f"time={int(total_alloc)}s/{int(time_budget)}s"
    )
    for e in errors[:15]:
        print(f"  ERROR [{e['code']}] ({e['target']}): {e['message']}")
    for w in warnings[:10]:
        print(f"  WARN  [{w['code']}] ({w['target']}): {w['message']}")
    print(f"     -> {args.report_out}")

    if args.strict and errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
