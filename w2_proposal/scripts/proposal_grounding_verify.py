#!/usr/bin/env python3
"""Deterministic grounding, anti-fabrication, citation-to-source reconciliation,
and Harbor output_contract verification gatekeeper for thesis proposals and research plans.

Cross-checks the final editable proposal manuscript (.md / .tex) and /app/output/result.json
against proposal_index.json (Script 1), proposal_audit.json (Script 2), and /input/case.json.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone


NON_CITATION_WORDS = {
    "month", "months", "phase", "phases", "table", "figure", "fig", "section", "sec",
    "chapter", "ch", "year", "years", "quarter", "q1", "q2", "q3", "q4", "budget",
    "milestone", "step", "rq", "obj", "gap", "risk", "out", "version", "draft",
    "target", "plan", "schedule", "spring", "summer", "fall", "autumn", "winter",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "阶段", "第", "图", "表", "预算", "周期", "截止", "截至", "计划", "目标", "预计",
    "拟于", "年月", "季度", "时间", "节点", "里程碑", "经费", "方案", "版本",
}

PRELIM_CLAIM_PATTERNS = [
    re.compile(r"(?:前期|初步|预)实验[^。\n]{0,40}?(?:表明|显示|测得|达到|取得|实现|验证|完成|准确率|精度|F1|AUC|RMSE|MAE)"),
    re.compile(r"(?:我们|课题组|本人)(?:前期|目前)?已(?:完成|取得|测得|实现|获得)[^。\n]{0,40}?(?:准确率|精度|F1|AUC|RMSE|MAE|提升|达到|%|％)"),
    re.compile(r"\b(?:pilot|preliminary)\s+(?:study|experiments?|results?|trials?|prototype|model)[^.\n]{0,45}?\b(?:achieved|obtained|showed|demonstrated|reached|yielded|scored|accuracy|f1|auc|rmse)\b", re.I),
    re.compile(r"\bwe\s+(?:have\s+)?already\s+(?:achieved|obtained|completed|measured)\b", re.I),
    re.compile(r"\bour\s+(?:pilot|preliminary)\s+(?:model|prototype|experiment|system)[^.\n]{0,35}?\b(?:achieved|reached|scored|obtained)\b", re.I),
]

PLANNED_OR_NEGATED_PATTERNS = [
    re.compile(r"(?:拟达到|预期达到|目标指标|预期目标|计划开展|拟开展|将验证|预期实现|拟实现|目标为|期望达到|尚未开展|暂无前期|无前期|未开展|MISSING_IN_SOURCE|PROPOSED_TARGET|TO_BE_CONFIRMED)"),
    re.compile(r"\b(?:target(?:ed)?|aim\s+to|expect(?:ed)?\s+to|plan(?:ned)?\s+to|will\s+(?:achieve|evaluate|test)|no\s+preliminary|not\s+yet\s+conducted|without\s+pilot)\b", re.I),
]

APPROVAL_CLAIM_PATTERNS = [
    (re.compile(r"(?:导师已(?:审批|批准|同意|签字)|开题报告已通过|已通过开题|已获(?:得)?伦理(?:委员会)?批准|已通过\s*IRB|IRB\s+approval\s+(?:has\s+been\s+)?(?:obtained|granted|approved)|advisor\s+has\s+approved|ethics\s+approval\s+(?:obtained|granted))", re.I),
     "approval"),
    (re.compile(r"(?:已完成第[二三四五六23456]章|已撰写完成第[二三四五2345]章|already\s+completed\s+Chapter\s+[2-9]|Chapter\s+[2-9]\s+is\s+(?:already\s+)?completed)", re.I),
     "completed_chapter"),
]

OVERCLAIM_PATTERNS = [
    re.compile(r"(?:国内外首次提出|全球首创|唯一(?:有效)?方法|彻底解决|完全消除|前所未有的突破)"),
    re.compile(r"\b(?:first[\s-]ever\s+method|only\s+existing\s+method|completely\s+solves|unprecedented\s+breakthrough)\b", re.I),
]

HEDGE_PATTERNS = [
    re.compile(r"(?:据现有文献|在本文限定|拟探索|有望|初步假设|to\s+our\s+knowledge|within\s+the\s+scoped|hypothesize|MISSING_IN_SOURCE|SRC-\d{3})", re.I),
]


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def normalize_title(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (s or "").lower())


def title_tokens(s):
    return set(re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", (s or "").lower()))


def extract_output_contract_keys(case_data):
    """Extract required output_contract field names across Harbor schema variants."""
    if not isinstance(case_data, dict):
        return []
    oc = case_data.get("output_contract")
    if oc is None:
        return []
    keys = []
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            keys.extend([str(k) for k in oc["required_fields"]])
        if isinstance(oc.get("required"), list):
            keys.extend([str(k) for k in oc["required"]])
        if isinstance(oc.get("fields"), dict):
            keys.extend([str(k) for k in oc["fields"].keys()])
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    keys.append(str(item["name"]))
        if isinstance(oc.get("properties"), dict):
            keys.extend([str(k) for k in oc["properties"].keys()])
        if not keys:
            meta_skip = {"version", "format", "description", "notes", "file", "output_file"}
            keys = [str(k) for k in oc.keys() if k not in meta_skip]
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    return list(dict.fromkeys(keys))


def split_body_and_references(draft_text):
    """Separate main body text from the trailing References / 参考文献 section."""
    lines = draft_text.split("\n")
    ref_start = None
    ref_end = len(lines)
    ref_hdr_level = None

    for i, raw in enumerate(lines):
        s = raw.strip()
        m = re.match(r"^(#{1,4})\s*(?:\d+(?:\.\d+)*\.?\s*)?(参考文献|References|Bibliography|主要参考文献)\b", s, re.I)
        if m:
            ref_start = i
            ref_hdr_level = len(m.group(1))
            continue
        if ref_start is not None:
            hm = re.match(r"^(#{1,4})\s+", s)
            if hm and len(hm.group(1)) <= (ref_hdr_level or 2):
                ref_end = i
                break

    if ref_start is None:
        return draft_text, "", {}

    body = "\n".join(lines[:ref_start] + lines[ref_end:])
    ref_section = "\n".join(lines[ref_start + 1:ref_end])

    # Parse numbered reference entries in draft
    draft_refs = {}
    for line in ref_section.split("\n"):
        s = line.strip()
        m = re.match(r"^(?:\[(\d+)\]|(\d+)\.)\s+(.{8,})$", s)
        if m:
            num = int(m.group(1) or m.group(2))
            draft_refs[num] = m.group(3).strip()
    return body, ref_section, draft_refs


def match_ref_text_to_pool(ref_text, pool):
    """Check whether a bibliography entry string matches a grounded entry in literature_pool."""
    if not pool:
        return None
    ref_low = ref_text.lower()
    nt_ref = normalize_title(ref_text)
    toks_ref = title_tokens(ref_text)

    # 1. Exact DOI match
    doi_m = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", ref_text)
    if doi_m:
        doi = doi_m.group(1).rstrip(".,;)").lower()
        for entry in pool:
            if entry.get("doi") and entry["doi"].lower().strip() == doi:
                return entry["ref_id"]

    # 2. Title match (normalized containment or token overlap >= 0.55)
    for entry in pool:
        etitle = entry.get("title") or ""
        nt_e = normalize_title(etitle)
        if nt_e and len(nt_e) >= 10 and nt_e in nt_ref:
            return entry["ref_id"]
        etoks = title_tokens(etitle)
        if len(etoks) >= 3:
            overlap = len(etoks & toks_ref) / len(etoks)
            if overlap >= 0.55:
                return entry["ref_id"]

    # 3. Cite key literal mention
    for entry in pool:
        ck = (entry.get("cite_key") or "").strip()
        if ck and not ck.startswith("ref_") and re.search(r"\b" + re.escape(ck) + r"\b", ref_text, re.I):
            return entry["ref_id"]

    # 4. Author surname + exact year match
    ym = re.findall(r"\b((?:19|20)\d{2})\b", ref_text)
    ref_years = {int(y) for y in ym}
    if ref_years:
        for entry in pool:
            if entry.get("year") in ref_years:
                surnames = entry.get("first_author_surnames") or []
                for sn in surnames:
                    if len(sn) >= 2 and sn.lower() in ref_low:
                        return entry["ref_id"]
    return None


def match_author_year_to_pool(author_token, year_int, pool):
    """Check whether an inline (Author, Year) citation exists in literature_pool."""
    au_clean = re.sub(r"(et\s+al\.?|等)$", "", author_token, flags=re.I).strip(" .,")
    if not au_clean or au_clean.lower() in NON_CITATION_WORDS:
        return "SKIP"
    # Extract primary surname token
    primary = re.split(r"\s*&\s*|\s+and\s+|[,，、]", au_clean)[0].strip()
    if not primary or primary.lower() in NON_CITATION_WORDS:
        return "SKIP"

    for entry in pool:
        if entry.get("year") != year_int:
            continue
        surnames = [s.lower() for s in (entry.get("first_author_surnames") or [])]
        authors_low = (entry.get("authors") or "").lower()
        if primary.lower() in surnames or primary.lower() in authors_low:
            return entry["ref_id"]
    return None


def strip_code_fences(text):
    return re.sub(r"```[\s\S]*?```", "", text)


def normalize_number_token(num_str):
    cleaned = num_str.replace(",", "").strip()
    try:
        val = float(cleaned)
        if abs(val - round(val)) < 1e-9:
            return str(int(round(val)))
        return f"{val:.6g}"
    except ValueError:
        return cleaned


def verify_grounding(index_data, audit_data, draft_text, result_data, case_data, result_dir=None):
    errors = []
    warnings = []
    repair_actions = []

    def add_err(code, msg, target=None, fix=None):
        errors.append({"severity": "ERROR", "code": code, "message": msg, "target": target})
        if fix:
            repair_actions.append(fix)

    def add_warn(code, msg, target=None, fix=None):
        warnings.append({"severity": "WARNING", "code": code, "message": msg, "target": target})
        if fix:
            repair_actions.append(fix)

    pool = index_data.get("literature_pool") or []
    sources = index_data.get("sources") or []
    blocks = index_data.get("blocks") or []
    grounded_facts = index_data.get("grounded_facts") or []
    missing_in_source = index_data.get("missing_in_source") or []
    source_conflicts = index_data.get("source_conflicts") or []
    canon_c = index_data.get("canonical_constraints") or {}

    # Build lookup structures
    known_cite_keys = {}
    for entry in pool:
        for k in entry.get("accepted_keys") or []:
            known_cite_keys[k.lower()] = entry["ref_id"]
        if entry.get("cite_key"):
            known_cite_keys[entry["cite_key"].lower()] = entry["ref_id"]

    source_by_id = {s["source_id"]: s for s in sources}
    source_by_rel = {s["file"]: s for s in sources}
    source_by_base = {}
    for s in sources:
        source_by_base.setdefault(os.path.basename(s["file"]), []).append(s)

    grounded_num_set = {normalize_number_token(f["value"]) for f in grounded_facts if f.get("value")}
    all_source_text_lower = "\n".join(b.get("text", "") for b in blocks).lower()

    # =========================================================================
    # 1. CITATION GROUNDING & ANTI-FABRICATION
    # =========================================================================
    body_text, ref_section, draft_refs = split_body_and_references(draft_text)
    body_no_code = strip_code_fences(body_text)

    total_citations_checked = 0
    grounded_citations = 0

    # 1a. Verify every bibliography entry in draft's References section against literature_pool
    matched_draft_ref_nums = {}
    for num, rtxt in sorted(draft_refs.items()):
        if re.search(r"\[(TO_BE_VERIFIED|UNVERIFIED|MISSING_IN_SOURCE)\]", rtxt):
            add_warn(
                "UNVERIFIED_REF_DECLARED",
                f"Reference [{num}] is explicitly flagged unverified in bibliography.",
                f"ref[{num}]",
            )
            continue
        matched_id = match_ref_text_to_pool(rtxt, pool)
        if matched_id:
            matched_draft_ref_nums[num] = matched_id
        else:
            add_err(
                "FABRICATED_REFERENCE_ENTRY",
                f"Bibliography entry [{num}] ('{rtxt[:100]}...') cannot be traced to any source in /input/ literature_pool.",
                f"ref[{num}]",
                f"Remove fabricated reference [{num}] or replace with a verified entry from proposal_index.json.",
            )

    # 1b. LaTeX \cite{...} citations
    for m in re.finditer(r"\\cite[a-z]*\{([^}]+)\}", body_no_code):
        for raw_k in m.group(1).split(","):
            k = raw_k.strip()
            if not k:
                continue
            total_citations_checked += 1
            if k.lower() in known_cite_keys:
                grounded_citations += 1
            else:
                add_err(
                    "FABRICATED_CITATION",
                    f"LaTeX citation '\\cite{{{k}}}' not found in /input/ literature_pool.",
                    k,
                    f"Replace or remove ungrounded citation key '{k}'.",
                )

    # 1c. Numeric bracket citations [1], [2, 3], [1-3] (excluding markdown links [1](url) or [1]: url)
    cited_nums = set()
    for m in re.finditer(r"(?<!\!)\[(\d+(?:\s*[-–,]\s*\d+)*)\](?!\(|:)", body_no_code):
        expr = m.group(1)
        nums = []
        for part in re.split(r"\s*,\s*", expr):
            if re.search(r"[-–]", part):
                a_s, b_s = re.split(r"\s*[-–]\s*", part, maxsplit=1)
                a, b = int(a_s), int(b_s)
                if 0 < a <= b and (b - a) <= 30:
                    nums.extend(range(a, b + 1))
            else:
                nums.append(int(part))
        for n in nums:
            cited_nums.add(n)
            total_citations_checked += 1
            if n in matched_draft_ref_nums:
                grounded_citations += 1
            elif n in draft_refs:
                # Already flagged as FABRICATED_REFERENCE_ENTRY; also flag inline citation
                add_err(
                    "FABRICATED_CITATION",
                    f"Inline citation [{n}] points to an ungrounded bibliography entry.",
                    f"[{n}]",
                )
            elif f"[{n}]" in known_cite_keys:
                grounded_citations += 1
                add_warn(
                    "INLINE_REF_MISSING_IN_DRAFT_BIB",
                    f"Inline citation [{n}] matches /input/ ref [{n}] but is missing from draft's References section.",
                    f"[{n}]",
                )
            else:
                add_err(
                    "DANGLING_CITATION",
                    f"Inline numeric citation [{n}] has no matching entry in draft References or /input/ literature_pool.",
                    f"[{n}]",
                    f"Add verified reference [{n}] from proposal_index.json or remove citation [{n}].",
                )

    # Uncited references in draft bibliography
    for num in sorted(draft_refs.keys()):
        if num not in cited_nums:
            add_warn(
                "UNCITED_REFERENCE",
                f"Bibliography entry [{num}] is listed in References but never cited in the body text.",
                f"ref[{num}]",
            )

    # 1d. Author-Year inline citations (English & Chinese)
    # Parenthetical: (Smith et al., 2023; Wang & Li, 2024) or （张三等，2023）
    paren_cit = re.compile(
        r"[(（]([A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.?|&\s+[A-Z][A-Za-z\-]+|and\s+[A-Z][A-Za-z\-]+))?"
        r"|[\u4e00-\u9fff]{2,4}(?:等|[、,，与和][\u4e00-\u9fff]{2,4})?)\s*[,，]\s*((?:19|20)\d{2})[a-z]?"
        r"(?:\s*[;；]\s*(?:[A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.?|&\s+[A-Z][A-Za-z\-]+))?|[\u4e00-\u9fff]{2,4}(?:等)?)\s*[,，]\s*(?:19|20)\d{2}[a-z]?)*[)）]"
    )
    single_ay = re.compile(
        r"([A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.?|&\s+[A-Z][A-Za-z\-]+|and\s+[A-Z][A-Za-z\-]+))?"
        r"|[\u4e00-\u9fff]{2,4}(?:等|[、,，与和][\u4e00-\u9fff]{2,4})?)\s*[,，]\s*((?:19|20)\d{2})"
    )
    for pm in paren_cit.finditer(body_no_code):
        for sm in single_ay.finditer(pm.group(0)):
            au_tok, yr_s = sm.group(1).strip(), sm.group(2)
            res = match_author_year_to_pool(au_tok, int(yr_s), pool)
            if res == "SKIP":
                continue
            total_citations_checked += 1
            if res:
                grounded_citations += 1
            else:
                add_err(
                    "FABRICATED_CITATION",
                    f"Author-year citation '({au_tok}, {yr_s})' not found in /input/ literature_pool.",
                    f"{au_tok}, {yr_s}",
                    f"Remove or replace ungrounded citation '({au_tok}, {yr_s})' with a verified source from proposal_index.json.",
                )

    # Narrative: Smith et al. (2023) / 张三等 (2023)
    narr_cit = re.compile(
        r"(\b[A-Z][A-Za-z\-]+\s+et\s+al\.?|[\u4e00-\u9fff]{2,4}等)\s*[(（]((?:19|20)\d{2})[a-z]?[)）]"
    )
    for nm in narr_cit.finditer(body_no_code):
        au_tok, yr_s = nm.group(1).strip(), nm.group(2)
        res = match_author_year_to_pool(au_tok, int(yr_s), pool)
        if res == "SKIP":
            continue
        total_citations_checked += 1
        if res:
            grounded_citations += 1
        else:
            add_err(
                "FABRICATED_CITATION",
                f"Narrative citation '{au_tok} ({yr_s})' not found in /input/ literature_pool.",
                f"{au_tok} ({yr_s})",
                f"Remove or replace ungrounded narrative citation '{au_tok} ({yr_s})'.",
            )

    # =========================================================================
    # 2. PRELIMINARY RESULTS & NUMERIC METRIC ANTI-FABRICATION
    # =========================================================================
    # Split on newlines, CJK sentence terminators, or English .!? not embedded inside decimals (e.g. 99.4%)
    sentences = re.split(r"(?<=[。！？!?])\s*|\n+|(?<!\d)\.(?!\d)(?:\s+|$)", body_no_code)
    has_prelim_in_src = bool(canon_c.get("has_preliminary_progress", False))

    for sent in sentences:
        s = sent.strip()
        if len(s) < 8:
            continue
        if any(p.search(s) for p in PLANNED_OR_NEGATED_PATTERNS):
            continue
        if any(p.search(s) for p in PRELIM_CLAIM_PATTERNS):
            if not has_prelim_in_src:
                add_err(
                    "FABRICATED_PRELIMINARY_RESULT",
                    f"Draft claims completed preliminary/pilot results ('{s[:120]}...'), but /input/ has no preliminary progress.",
                    "preliminary_progress",
                    "Remove fabricated pilot result claim and insert [MISSING_IN_SOURCE:preliminary_progress].",
                )
            else:
                # Verify numeric metrics in preliminary claim exist in grounded_facts
                nums_in_sent = re.findall(r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|％|ms|s|GB|例|样本)?", s)
                for raw_n, unit in nums_in_sent:
                    norm_n = normalize_number_token(raw_n)
                    # Skip trivial integers like 1, 2, 3, or calendar years 2020-2035 unless percentage/decimal
                    if not unit and "." not in raw_n and norm_n.isdigit():
                        iv = int(norm_n)
                        if iv <= 10 or (1990 <= iv <= 2035):
                            continue
                    if norm_n not in grounded_num_set:
                        add_err(
                            "FABRICATED_PRELIMINARY_METRIC",
                            f"Claimed preliminary metric '{raw_n}{unit}' in '{s[:110]}...' is not grounded in /input/ facts.",
                            f"{raw_n}{unit}",
                            f"Verify or remove ungrounded metric '{raw_n}{unit}' against proposal_index.json.",
                        )

    # =========================================================================
    # 3. FABRICATED APPROVALS / COMPLETED CHAPTERS
    # =========================================================================
    for sent in sentences:
        s = sent.strip()
        if not s or any(p.search(s) for p in PLANNED_OR_NEGATED_PATTERNS):
            continue
        for pat, kind in APPROVAL_CLAIM_PATTERNS:
            m = pat.search(s)
            if m:
                phrase = m.group(0).lower()
                # Check if similar approval/completion language actually exists in /input/
                in_src = (
                    (kind == "approval" and bool(re.search(r"(已批准|已通过|irb\s+approved|ethics\s+approved|advisor\s+approved)", all_source_text_lower)))
                    or (kind == "completed_chapter" and bool(re.search(r"(已完成第[二三四五六23456]章|completed\s+chapter\s+[2-9])", all_source_text_lower)))
                )
                if not in_src:
                    add_err(
                        "FABRICATED_APPROVAL_OR_COMPLETION",
                        f"Ungrounded claim of approval or completed work ('{m.group(0)}') not backed by /input/.",
                        kind,
                        f"Remove ungrounded claim '{m.group(0)}' or mark [TO_BE_CONFIRMED].",
                    )

    # =========================================================================
    # 4. UNSUPPORTED ABSOLUTE OVERCLAIMS
    # =========================================================================
    for sent in sentences:
        s = sent.strip()
        if not s or any(p.search(s) for p in HEDGE_PATTERNS):
            continue
        for pat in OVERCLAIM_PATTERNS:
            m = pat.search(s)
            if m:
                add_warn(
                    "UNSUPPORTED_OVERCLAIM",
                    f"Absolute novelty/priority claim ('{m.group(0)}') lacks scope qualification or source citation.",
                    m.group(0),
                    f"Qualify '{m.group(0)}' with explicit scope boundaries and literature basis.",
                )

    # =========================================================================
    # 5. EXPLICIT SOURCE LOCATOR VALIDITY
    # =========================================================================
    combined_locator_text = draft_text + "\n" + json.dumps(result_data, ensure_ascii=False)
    total_locators = 0
    valid_locators = 0

    # Check SRC-NNN IDs
    for m in re.finditer(r"\b(SRC-\d{3})\b", combined_locator_text):
        sid = m.group(1)
        total_locators += 1
        if sid in source_by_id:
            valid_locators += 1
        else:
            add_err(
                "INVALID_SOURCE_LOCATOR",
                f"Referenced source ID '{sid}' does not exist in proposal_index.json.",
                sid,
                f"Replace '{sid}' with a valid source_id from proposal_index.json.",
            )

    # Check filename:Lstart-Lend and filename:pN locators
    loc_pat = re.compile(
        r"([A-Za-z0-9_./\-]+\.(?:md|txt|pdf|tex|bib|ris|json|ya?ml|csv|tsv|docx)):(L(\d+)(?:-L(\d+))?|p(\d+)|row(\d+)|para(\d+))"
    )
    seen_locs = set()
    for m in loc_pat.finditer(combined_locator_text):
        fname = m.group(1).lstrip("./")
        spec = m.group(2)
        key = f"{fname}:{spec}"
        if key in seen_locs:
            continue
        seen_locs.add(key)
        total_locators += 1

        src = source_by_rel.get(fname)
        if src is None:
            cands = source_by_base.get(os.path.basename(fname), [])
            src = cands[0] if len(cands) == 1 else None
        if src is None:
            add_err(
                "INVALID_SOURCE_LOCATOR",
                f"Locator '{key}' references file '{fname}' not found in /input/.",
                key,
                f"Fix locator '{key}' to match an actual file in proposal_index.json.",
            )
            continue

        # Range checks
        if m.group(3):  # :Lstart(-Lend)
            s_l = int(m.group(3))
            e_l = int(m.group(4)) if m.group(4) else s_l
            max_l = src.get("max_line", 0)
            if s_l < 1 or e_l < s_l or (max_l > 0 and e_l > max_l + 5):
                add_err(
                    "INVALID_SOURCE_LOCATOR",
                    f"Line locator '{key}' out of bounds for '{src['file']}' (max_line={max_l}).",
                    key,
                )
            else:
                valid_locators += 1
        elif m.group(5):  # :pN
            p_n = int(m.group(5))
            max_p = src.get("max_page", 0)
            if p_n < 1 or (max_p > 0 and p_n > max_p):
                add_err(
                    "INVALID_SOURCE_LOCATOR",
                    f"Page locator '{key}' out of bounds for '{src['file']}' (max_page={max_p}).",
                    key,
                )
            else:
                valid_locators += 1
        else:
            valid_locators += 1

    # =========================================================================
    # 6. MANDATORY MISSINGNESS & CONFLICT DISCLOSURES
    # =========================================================================
    uncertainty_str = json.dumps(result_data.get("uncertainty", {}), ensure_ascii=False)
    disclosure_corpus = draft_text + "\n" + uncertainty_str

    missing_disclosed = 0
    for item in missing_in_source:
        tag = item["tag"]
        fld = item["field"]
        if tag in disclosure_corpus or (fld in uncertainty_str and ("MISSING" in uncertainty_str or "TO_BE_CONFIRMED" in uncertainty_str)):
            missing_disclosed += 1
        else:
            add_err(
                "UNDISCLOSED_SOURCE_GAP",
                f"Missing input field '{fld}' must be explicitly disclosed via '{tag}' in draft or result.json['uncertainty'].",
                tag,
                f"Add explicit '{tag}' disclosure to the proposal and result.json['uncertainty']['missing_material'].",
            )

    for conf in source_conflicts:
        tag = conf["tag"]
        fld = conf["field"]
        if tag not in disclosure_corpus and fld not in uncertainty_str:
            add_err(
                "UNDISCLOSED_SOURCE_CONFLICT",
                f"Source conflict on '{fld}' must be explicitly disclosed via '{tag}'.",
                tag,
                f"Disclose '{tag}' with both conflicting source locators in the proposal and result.json['uncertainty']['undeterminable'].",
            )

    # =========================================================================
    # 7. HARBOR result.json & output_contract VALIDATION
    # =========================================================================
    if not isinstance(result_data, dict) or not result_data:
        add_err("INVALID_RESULT_JSON", "result.json is empty or not a JSON object.", "result.json")
    else:
        expected_case_id = (case_data or {}).get("case_id") or index_data.get("case_id")
        actual_case_id = result_data.get("case_id")
        if expected_case_id is not None and actual_case_id != expected_case_id:
            add_err(
                "CASE_ID_MISMATCH",
                f"result.json case_id '{actual_case_id}' does not match /input/case.json case_id '{expected_case_id}'.",
                "case_id",
                f"Set result.json['case_id'] verbatim to '{expected_case_id}'.",
            )

        # Verify all output_contract required fields
        req_fields = extract_output_contract_keys(case_data) or index_data.get("output_contract_required_fields") or []
        for fld in req_fields:
            if fld not in result_data:
                add_err(
                    "MISSING_OUTPUT_CONTRACT_FIELD",
                    f"Required output_contract field '{fld}' is missing from result.json.",
                    fld,
                    f"Populate '{fld}' in /app/output/result.json.",
                )
            else:
                val = result_data[fld]
                if val is None or val == "" or val == [] or val == {}:
                    add_err(
                        "EMPTY_OUTPUT_CONTRACT_FIELD",
                        f"Required output_contract field '{fld}' is empty in result.json.",
                        fld,
                        f"Fill '{fld}' in /app/output/result.json with real output content or honest disclosure.",
                    )
                elif isinstance(val, str) and "[PARTIAL_CHECKPOINT_PENDING:" in val:
                    add_err(
                        "UNFINISHED_CHECKPOINT_PLACEHOLDER",
                        f"Required output_contract field '{fld}' still contains a Stage-2 checkpoint placeholder.",
                        fld,
                        f"Replace Stage-2 placeholder in '{fld}' with finalized Stage-3 content.",
                    )

        # Standard Harbor metadata fields
        for meta_k in ("status", "sources", "uncertainty", "change_records"):
            if meta_k not in result_data:
                add_err(
                    "MISSING_HARBOR_METADATA",
                    f"result.json missing required Harbor metadata field '{meta_k}'.",
                    meta_k,
                    f"Add '{meta_k}' to /app/output/result.json.",
                )

        # Verify uncertainty separates missing_material / undeterminable / execution_failure
        unc = result_data.get("uncertainty")
        if isinstance(unc, dict):
            for uk in ("missing_material", "undeterminable", "execution_failure"):
                if uk not in unc:
                    add_warn(
                        "UNCERTAINTY_CATEGORY_MISSING",
                        f"result.json['uncertainty'] should include '{uk}' to distinguish missing material, undeterminable items, and execution failures.",
                        f"uncertainty.{uk}",
                    )
        else:
            add_warn(
                "UNCERTAINTY_NOT_CATEGORIZED",
                "result.json['uncertainty'] should be an object with keys missing_material, undeterminable, execution_failure.",
                "uncertainty",
            )

        # Verify referenced deliverable paths exist on disk when result_dir is known
        if result_dir:
            for path_key in ("deliverable_path", "manuscript_path", "proposal_path", "artifact_path"):
                pval = result_data.get(path_key)
                if isinstance(pval, str) and pval.strip():
                    candidate = pval if os.path.isabs(pval) else os.path.join(result_dir, pval)
                    if not os.path.exists(candidate):
                        # Also check basename inside result_dir
                        alt = os.path.join(result_dir, os.path.basename(pval))
                        if not os.path.exists(alt):
                            add_err(
                                "MISSING_DELIVERABLE_FILE",
                                f"result.json['{path_key}'] points to non-existent file '{pval}'.",
                                path_key,
                            )

    # =========================================================================
    # 8. CARRY-THROUGH OF STRUCTURAL AUDIT ERRORS
    # =========================================================================
    if isinstance(audit_data, dict) and audit_data.get("error_count", 0) > 0:
        codes = [e.get("code", "UNKNOWN") for e in audit_data.get("errors", [])]
        add_err(
            "UNRESOLVED_STRUCTURAL_ERRORS",
            f"proposal_audit.json still has {audit_data['error_count']} structural error(s): {', '.join(codes)}.",
            "proposal_audit.json",
            "Resolve all ERROR items in proposal_audit.json and re-run proposal_structure_audit.py.",
        )

    verdict = "FAIL" if errors else ("PASS_WITH_WARNINGS" if warnings else "PASS")
    cit_rate = round(grounded_citations / total_citations_checked, 3) if total_citations_checked else 1.0
    loc_rate = round(valid_locators / total_locators, 3) if total_locators else 1.0
    miss_rate = round(missing_disclosed / len(missing_in_source), 3) if missing_in_source else 1.0

    return {
        "schema_version": "grounding_report.v1",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "metrics": {
            "total_citations_checked": total_citations_checked,
            "grounded_citations": grounded_citations,
            "citation_grounding_rate": cit_rate,
            "total_locators_checked": total_locators,
            "valid_locators": valid_locators,
            "locator_validity_rate": loc_rate,
            "missing_fields_total": len(missing_in_source),
            "missing_fields_disclosed": missing_disclosed,
            "missing_disclosure_rate": miss_rate,
        },
        "errors": errors,
        "warnings": warnings,
        "repair_actions": list(dict.fromkeys(repair_actions)),
    }


def main():
    ap = argparse.ArgumentParser(description="Verify proposal grounding, citations, anti-fabrication, and Harbor output_contract.")
    ap.add_argument("--index", required=True, help="Path to proposal_index.json.")
    ap.add_argument("--audit", default=None, help="Optional path to proposal_audit.json.")
    ap.add_argument("--draft", required=True, help="Path to final editable proposal (.md / .tex / .txt).")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--case-json", required=True, help="Path to /input/case.json.")
    ap.add_argument("--out", default="/app/work/grounding_report.json", help="Output path for grounding_report.json.")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any ERROR is found.")
    args = ap.parse_args()

    index_data = load_json(args.index)
    audit_data = load_json(args.audit) if (args.audit and os.path.isfile(args.audit)) else None
    case_data = load_json(args.case_json) if os.path.isfile(args.case_json) else {}

    if not os.path.isfile(args.draft):
        print(f"[FAIL] Draft file not found: {args.draft}", file=sys.stderr)
        sys.exit(1)
    with open(args.draft, "r", encoding="utf-8") as f:
        draft_text = f.read()

    result_data = {}
    if os.path.isfile(args.result_json):
        try:
            result_data = load_json(args.result_json)
        except json.JSONDecodeError as exc:
            print(f"[FAIL] Invalid JSON in {args.result_json}: {exc}", file=sys.stderr)
            sys.exit(1)

    result_dir = os.path.dirname(os.path.abspath(args.result_json))
    report = verify_grounding(index_data, audit_data, draft_text, result_data, case_data, result_dir=result_dir)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    m = report["metrics"]
    print(
        f"[{report['verdict']}] proposal_grounding_verify | errors={report['error_count']} "
        f"| warnings={report['warning_count']} | cit_rate={m['citation_grounding_rate']:.2f} "
        f"({m['grounded_citations']}/{m['total_citations_checked']}) "
        f"| loc_rate={m['locator_validity_rate']:.2f} | miss_disclosed={m['missing_disclosure_rate']:.2f}"
    )
    for err in report["errors"]:
        print(f"  ERROR [{err['code']}] ({err.get('target')}): {err['message']}")
    for warn in report["warnings"]:
        print(f"  WARN  [{warn['code']}] ({warn.get('target')}): {warn['message']}")

    if args.strict and report["error_count"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
