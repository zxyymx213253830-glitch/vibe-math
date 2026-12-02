#!/usr/bin/env python3
"""Script 3: Independent strict grounding, anti-defamation, applicability & contract verifier.

Audits the final drafted compliance report (.md), findings (.json), and /app/output/result.json
strictly against Script 1's compliance_index.json, Script 2's compliance_audit.json, and
/input/case.json.

Enforces 8 independent verification gates:
  1. Verbatim case_id + full output_contract & Harbor honesty envelope compliance
  2. Exact source file & locator validity (catches phantom files & out-of-range pages/lines/rows)
  3. Verbatim quote grounding against indexed source corpus
  4. Anti-defamation blocker (blocks unsupported plagiarism/fabrication/misconduct accusations)
  5. Study-type applicability guardrail (blocks false IRB/IACUC demands on pure theory papers)
  6. Hallucinated identifier & URL detector (catches fabricated IRB/IACUC/NCT IDs or URLs)
  7. Corpus-disclosure consistency check (blocks claiming [NOT_REPORTED] when present in corpus)
  8. Target guide non-fabrication check (blocks invented journal rules when guide is missing)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUBRIC_PATH = SCRIPT_DIR.parent / "resources" / "ethics_compliance_rubric.json"

VALID_CATEGORIES = {
    "verified_norm_violation",
    "missing_mandatory_disclosure",
    "ambiguous_needs_author_clarification",
    "not_applicable_to_study_type",
    "compliant_practice",
}

VALID_SEVERITIES = {
    "critical_blocker",
    "major_disclosure_gap",
    "minor_norm",
    "advisory",
    "compliant",
    "not_applicable",
}

SPECIAL_ALLOWED_LOCATORS = {
    "corpus_wide",
    "[NOT_APPLICABLE]",
    "[NOT_REPORTED]",
    "[MISSING_IN_SOURCE]",
    "task.md",
    "case.json",
    "author_guide",
    "coi_section",
}

SAFE_REFERENCE_URL_DOMAINS = {
    "anonymous.4open.science",
    "creativecommons.org",
    "icmje.org",
    "publicationethics.org",
    "equator-network.org",
    "clinicaltrials.gov",
    "spdx.org",
    "zenodo.org",
    "osf.io",
    "orcid.org",
    "credit.niso.org",
    "wma.net",
    "arriveguidelines.org",
}

SPECIFIC_ID_RE = re.compile(
    r"\b(?:IRB|IACUC|IEC|ERB|REC|IBC)[-_:/#]?\s*(?:No\.?\s*)?[A-Za-z0-9]{2,6}(?:[-_/][A-Za-z0-9]{1,8}){1,3}\b"
    r"|\bNCT\d{8}\b"
    r"|\bChiCTR[-A-Za-z0-9]{6,20}\b"
    r"|\bISRCTN\d{8}\b"
    r"|\bACTRN\d{14}\b"
)

URL_RE = re.compile(r"https?://[^\s<>\"'\)\]\},;`\\]+", re.IGNORECASE)

INLINE_LOCATOR_RE = re.compile(
    r"`([A-Za-z0-9_./\\-]+\.(?:pdf|md|txt|tex|docx|xml|nxml|csv|tsv|json|bib):"
    r"(?:page_\d+(?::line_\d+)?|line_\d+|row_\d+(?::col_[^\s`]+)?|para_\d+|record_\d+(?::key_[^\s`]+)?|header|table_\d+:row_\d+(?::col_[^\s`]+)?))`"
)

DEFAULT_ACCUSATION_PATTERNS = [
    r"\b(?:committed|guilty\s+of|clear|blatant|confirmed|deliberate|intentional)\s+(?:plagiarism|academic\s+misconduct|scientific\s+misconduct|data\s+fabrication|data\s+falsification|fraud|research\s+misconduct)\b",
    r"\b(?:is|constitutes|represents|shows|proves)\s+(?:clear\s+)?(?:plagiarism|data\s+fabrication|data\s+falsification|scientific\s+fraud|academic\s+misconduct)\b",
    r"\b(?:fabricated|falsified|forged|faked)\s+(?:the\s+)?(?:data|results?|experiments?|figures?|citations?|references?)\b",
    r"\bplagiarized\s+(?:from|text|content|work|paragraphs?|results?)\b",
    r"\b(?:accus(?:e|ed|ing)\s+the\s+authors?\s+of\s+(?:plagiarism|fraud|fabrication|misconduct))\b",
    r"(?:构成|属于|确认为|存在明显)(?:抄袭|剽窃|学术不端|数据造假|伪造数据|篡改数据|科研欺诈)",
    r"(?:作者)?(?:伪造了|篡改了|编造了|抄袭了)(?:实验数据|研究结果|图表|数据|论文|文献)",
]

DEFAULT_SAFE_NEGATION_PATTERNS = [
    r"\b(?:no\s+evidence\s+of|not\s+accusing|cannot\s+conclude|does\s+not\s+prove|do\s+not\s+claim|without\s+alleging|not\s+classified\s+as|not\s+an?\s+(?:external\s+)?plagiarism|not\s+an?\s+allegation|rather\s+than\s+alleged|no\s+citation\s+is\s+accused|never\s+accused|not\s+a\s+formal\s+allegation)\b",
    r"(?:不构成|不能认定为|无证据表明|并非指控|不判定为|不足以认定|不作为学术不端指控)",
]

DEFAULT_THEORY_FALSE_DEMAND_PATTERNS = [
    r"\b(?:missing|lacks?|must\s+obtain|requires?|failed\s+to\s+provide|omits?|without\s+required)\s+(?:an?\s+)?(?:IRB|institutional\s+review\s+board|ethics\s+committee|ethical|informed\s+consent|IACUC|animal\s+ethics)\s+(?:approval|clearance|review|statement|number|protocol|waiver)\b",
    r"(?:缺少|缺失|未提供|必须补充|遗漏)(?:伦理审查|IRB|知情同意|动物伦理|IACUC)(?:批准|批件|声明|编号|豁免)",
]

SAFE_EXEMPT_CONTEXT_RE = re.compile(
    r"\b(?:not\s+applicable|\[NOT_APPLICABLE\]|exempt|must\s+not\s+be\s+demanded|does\s+not\s+require|do\s+not\s+require|AUTHOR_TO_FILL|if\s+applicable)\b|"
    r"不适用|无需|豁免",
    re.IGNORECASE,
)


def load_rubric(path: Optional[Path]) -> Dict[str, Any]:
    p = path if path and path.is_file() else DEFAULT_RUBRIC_PATH
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def normalize_alnum(s: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s.lower()).strip()


def parse_output_contract_keys(case_data: Dict[str, Any]) -> List[str]:
    oc = case_data.get("output_contract")
    if isinstance(oc, list):
        return [str(x) for x in oc if isinstance(x, str)]
    if isinstance(oc, dict):
        if isinstance(oc.get("required"), list):
            return [str(x) for x in oc["required"]]
        if isinstance(oc.get("properties"), dict):
            return [str(k) for k in oc["properties"].keys()]
        if isinstance(oc.get("fields"), list):
            out: List[str] = []
            for item in oc["fields"]:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    out.append(str(item["name"]))
            return out
        return [str(k) for k in oc.keys()]
    return []


def iter_json_strings(obj: Any) -> List[str]:
    out: List[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(iter_json_strings(v))
    elif isinstance(obj, list):
        for item in obj:
            out.extend(iter_json_strings(item))
    return out


def build_corpus_lookup(index_data: Dict[str, Any]) -> Dict[str, Any]:
    valid_files: Set[str] = set(index_data.get("valid_files", []))
    valid_locators: Set[str] = set(index_data.get("valid_locators", []))
    file_bounds: Dict[str, Dict[str, int]] = {}
    for fi in index_data.get("file_inventory", []):
        fn = fi["file"]
        valid_files.add(fn)
        file_bounds[fn] = {
            "line_count": int(fi.get("line_count", 0) or 0),
            "page_count": int(fi.get("page_count", 0) or 0),
            "row_count": int(fi.get("row_count", 0) or 0),
            "paragraph_count": int(fi.get("paragraph_count", 0) or 0),
        }

    # Build combined normalized corpus text for verbatim quote & identifier verification
    raw_chunks: List[str] = []
    for seg in index_data.get("segments", []):
        raw_chunks.append(seg.get("text", ""))
    for hit in index_data.get("pii_scan", {}).get("hits", []):
        raw_chunks.append(hit.get("raw_snippet", ""))
        raw_chunks.append(hit.get("masked_value", ""))
    for tbl in index_data.get("tabular_summaries", []):
        raw_chunks.append(" ".join(tbl.get("headers", [])))
        for r in tbl.get("sample_rows", []):
            raw_chunks.append(" ".join(str(c) for c in r))
    for b in index_data.get("citations", {}).get("bib_entries", []):
        raw_chunks.append(b.get("raw", ""))
    if index_data.get("task_md_excerpt"):
        raw_chunks.append(index_data["task_md_excerpt"])
    if index_data.get("case_metadata"):
        raw_chunks.append(json.dumps(index_data["case_metadata"], ensure_ascii=False))

    combined_raw = "\n".join(raw_chunks)
    combined_norm = normalize_text(combined_raw)
    combined_alnum = normalize_alnum(combined_raw)

    # Also build valid URLs set from corpus
    corpus_urls: Set[str] = set()
    for u in index_data.get("assets", {}).get("urls", []):
        corpus_urls.add(u["url"].rstrip(".,;:"))
    for m in URL_RE.finditer(combined_raw):
        corpus_urls.add(m.group(0).rstrip(".,;:"))

    # Also build valid IDs set from corpus
    corpus_ids: Set[str] = set()
    for rec in index_data.get("disclosures", {}).get("verified_approval_ids", []):
        corpus_ids.add(rec["id"].upper())
    for m in SPECIFIC_ID_RE.finditer(combined_raw):
        corpus_ids.add(re.sub(r"\s+", " ", m.group(0).strip()).upper())

    return {
        "valid_files": valid_files,
        "valid_locators": valid_locators,
        "file_bounds": file_bounds,
        "combined_raw": combined_raw,
        "combined_norm": combined_norm,
        "combined_alnum": combined_alnum,
        "corpus_urls": corpus_urls,
        "corpus_ids": corpus_ids,
    }


def validate_locator(loc: str, lookup: Dict[str, Any]) -> Tuple[bool, str]:
    s = loc.strip()
    if not s:
        return False, "Empty locator"
    if s in SPECIAL_ALLOWED_LOCATORS:
        return True, "ok"
    if s in lookup["valid_locators"] or s in lookup["valid_files"]:
        return True, "ok"

    # Parse file:sublocator format
    if ":" not in s:
        if s in lookup["valid_files"]:
            return True, "ok"
        return False, f"File '{s}' not found in indexed corpus files {sorted(lookup['valid_files'])}"

    file_part, rest = s.split(":", 1)
    if file_part not in lookup["valid_files"]:
        # Check basename match if relative path was shortened
        base_matches = [f for f in lookup["valid_files"] if Path(f).name == file_part]
        if not base_matches:
            return False, f"Referenced file '{file_part}' does not exist in indexed corpus"
        file_part = base_matches[0]

    bounds = lookup["file_bounds"].get(file_part, {})
    if rest == "header":
        return True, "ok"

    m_page_line = re.match(r"^page_(\d+)(?::line_(\d+))?$", rest)
    if m_page_line:
        pg = int(m_page_line.group(1))
        max_pg = bounds.get("page_count", 0)
        if max_pg > 0 and (pg < 1 or pg > max_pg):
            return False, f"Page {pg} out of range for '{file_part}' (pages: 1..{max_pg})"
        return True, "ok"

    m_line = re.match(r"^line_(\d+)(?:-\d+)?$", rest)
    if m_line:
        ln = int(m_line.group(1))
        max_ln = bounds.get("line_count", 0)
        if max_ln > 0 and (ln < 1 or ln > max_ln):
            return False, f"Line {ln} out of range for '{file_part}' (lines: 1..{max_ln})"
        return True, "ok"

    m_row = re.match(r"^row_(\d+)(?::col_.+)?$", rest)
    if m_row:
        rw = int(m_row.group(1))
        max_rw = bounds.get("row_count", 0)
        # row_1 is header, data rows are 2..row_count+1
        if max_rw > 0 and (rw < 1 or rw > max_rw + 1):
            return False, f"Row {rw} out of range for '{file_part}' (rows: 1..{max_rw + 1})"
        return True, "ok"

    m_para = re.match(r"^(?:document:|header\d*:|footer\d*:)?para_(\d+)$", rest)
    if m_para:
        pr = int(m_para.group(1))
        max_pr = bounds.get("paragraph_count", 0)
        if max_pr > 0 and (pr < 1 or pr > max_pr):
            return False, f"Paragraph {pr} out of range for '{file_part}' (1..{max_pr})"
        return True, "ok"

    if re.match(r"^(?:record_\d+(?::key_.+)?|table_\d+(?::row_\d+(?::col_.+)?)?|xml_[a-z-]+_\d+)$", rest):
        return True, "ok"

    return False, f"Unrecognized or unverified locator suffix '{rest}' for file '{file_part}'"


def quote_is_grounded(quote: str, lookup: Dict[str, Any]) -> bool:
    q = quote.strip().strip("\"'")
    if len(q) < 20:
        return True
    if any(tok in q for tok in ("[AUTHOR_TO_FILL", "[NOT_REPORTED]", "[NOT_APPLICABLE]", "[MISSING_IN_SOURCE]", "[UNVERIFIED")):
        return True
    qn = normalize_text(q)
    if qn in lookup["combined_norm"]:
        return True
    qa = normalize_alnum(q)
    if len(qa) >= 16 and qa in lookup["combined_alnum"]:
        return True
    # Allow ellipsis-trimmed quotes: check longest contiguous clause >= 18 chars
    parts = [p.strip() for p in re.split(r"\.\.\.|…", q) if len(p.strip()) >= 18]
    if parts and all(normalize_alnum(p) in lookup["combined_alnum"] for p in parts):
        return True
    return False


def split_sentences(text: str) -> List[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?。！？\n])\s+", text) if s.strip()]


def verify_submission(
    index_data: Dict[str, Any],
    audit_data: Dict[str, Any],
    report_md_text: str,
    result_data: Dict[str, Any],
    findings_override: Optional[List[Dict[str, Any]]],
    case_data: Optional[Dict[str, Any]],
    rubric: Dict[str, Any],
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    def add_err(code: str, location: str, detail: str, fix_hint: str) -> None:
        errors.append({"code": code, "location": location, "detail": detail, "fix_hint": fix_hint})

    def add_warn(code: str, location: str, detail: str) -> None:
        warnings.append({"code": code, "location": location, "detail": detail})

    lookup = build_corpus_lookup(index_data)
    expected_case_id = str(
        (case_data or {}).get("case_id")
        or index_data.get("case_id")
        or ""
    )
    contract_keys = (
        parse_output_contract_keys(case_data)
        if case_data and "output_contract" in case_data
        else index_data.get("output_contract_keys", [])
    )

    # ------------------------------------------------------------------
    # GATE 1: case_id, output_contract & Harbor Honesty Envelope
    # ------------------------------------------------------------------
    if not isinstance(result_data, dict):
        add_err("INVALID_RESULT_JSON", "result.json", "result.json must be a JSON object.", "Write a valid JSON object to /app/output/result.json.")
        return {"status": "FAIL", "errors": errors, "warnings": warnings}

    actual_case_id = result_data.get("case_id")
    if expected_case_id and expected_case_id != "[MISSING_IN_SOURCE]":
        if actual_case_id != expected_case_id:
            add_err(
                "CASE_ID_MISMATCH",
                "result.json:case_id",
                f"Expected verbatim case_id='{expected_case_id}', got '{actual_case_id}'.",
                f"Set result.json['case_id'] = '{expected_case_id}'.",
            )
    elif not actual_case_id:
        add_err("MISSING_CASE_ID", "result.json:case_id", "Missing case_id in result.json.", "Populate case_id from /input/case.json.")

    for req_key in contract_keys:
        if req_key not in result_data or result_data[req_key] is None:
            add_err(
                "MISSING_OUTPUT_CONTRACT_KEY",
                f"result.json:{req_key}",
                f"Required output_contract field '{req_key}' is missing or null in result.json.",
                f"Add non-null '{req_key}' matching /input/case.json output_contract.",
            )

    for env_key in ("status", "sources", "uncertainty", "change_records"):
        if env_key not in result_data:
            add_err(
                "MISSING_HARBOR_ENVELOPE",
                f"result.json:{env_key}",
                f"Harbor runtime contract requires '{env_key}' in result.json.",
                f"Include honest '{env_key}' in result.json.",
            )
    if result_data.get("status") == "partial_checkpoint":
        add_warn(
            "CHECKPOINT_STATUS_STILL_PARTIAL",
            "result.json:status",
            "result.json still has status='partial_checkpoint'; update to 'completed' or 'partial' after Stage-3 synthesis.",
        )

    # ------------------------------------------------------------------
    # Gather findings list for structural, locator & quote verification
    # ------------------------------------------------------------------
    findings_list: List[Dict[str, Any]] = []
    if findings_override is not None:
        findings_list = findings_override
    elif isinstance(result_data.get("findings"), list):
        findings_list = result_data["findings"]

    # ------------------------------------------------------------------
    # GATE 2 & GATE 3: Locators & Verbatim Quotes in Findings + Report MD
    # ------------------------------------------------------------------
    profile = index_data.get("study_profile", {})
    is_pure_theory = bool(profile.get("is_pure_theory_or_simulation", False))
    req_human = bool(profile.get("requires_human_ethics", False))
    req_animal = bool(profile.get("requires_animal_ethics", False))
    disc_blocks = index_data.get("disclosures", {}).get("blocks", {})
    target_guide_present = bool(index_data.get("target_guide", {}).get("guide_present", False))

    for idx, f in enumerate(findings_list):
        if not isinstance(f, dict):
            add_err("MALFORMED_FINDING", f"findings[{idx}]", "Finding item must be a JSON object.", "Use structured finding objects.")
            continue
        fid = f.get("finding_id", f"findings[{idx}]")
        cat = f.get("category", "")
        sev = f.get("severity", "")
        dom = str(f.get("domain", "")).lower()
        chk = str(f.get("check_id", "")).upper()
        title = str(f.get("title", ""))

        if cat and cat not in VALID_CATEGORIES:
            add_err("INVALID_FINDING_CATEGORY", fid, f"Unknown category '{cat}'.", f"Use one of {sorted(VALID_CATEGORIES)}.")
        if sev and sev not in VALID_SEVERITIES:
            add_err("INVALID_FINDING_SEVERITY", fid, f"Unknown severity '{sev}'.", f"Use one of {sorted(VALID_SEVERITIES)}.")

        locs = f.get("locators")
        if not isinstance(locs, list) or not locs:
            add_err("MISSING_LOCATOR", fid, "Finding has no source locators.", "Provide exact file:page/line/row locator or explicit '[NOT_APPLICABLE]'/'corpus_wide'.")
        else:
            for loc in locs:
                ok, reason = validate_locator(str(loc), lookup)
                if not ok:
                    add_err("INVALID_LOCATOR", f"{fid}:{loc}", reason, "Replace with an exact verified locator from compliance_index.json.")

        vev = str(f.get("verbatim_evidence", "")).strip()
        if not vev:
            add_err("MISSING_EVIDENCE", fid, "Finding lacks verbatim_evidence.", "Include verbatim source quote or explicit '[NOT_REPORTED]' scan attestation.")
        else:
            # Pair quotes strictly in order so short first quotes never mis-pair with following quotes
            for qm in re.finditer(r'"([^"]*)"', vev):
                if len(qm.group(1)) >= 22 and not quote_is_grounded(qm.group(1), lookup):
                    add_err(
                        "UNGROUNDED_QUOTE",
                        f"{fid}:verbatim_evidence",
                        f"Quoted excerpt not found in indexed corpus: \"{qm.group(1)[:90]}\"",
                        "Replace with an exact verbatim quote copied from the source file.",
                    )

        # GATE 5 (Structured): Study-type applicability guardrails on findings
        if is_pure_theory and not req_human:
            if (
                dom in {"human_ethics", "clinical_trial_reg"}
                or chk in {"CHK_HUMAN_IRB", "CHK_HUMAN_CONSENT", "CHK_CLINICAL_TRIAL_REG"}
                or re.search(r"\b(IRB|informed\s+consent|ethics\s+committee)\b", title, re.IGNORECASE)
            ) and cat in {"verified_norm_violation", "missing_mandatory_disclosure"}:
                add_err(
                    "FALSE_APPLICABILITY_VIOLATION",
                    fid,
                    f"Pure theory/simulation study flagged for human ethics/IRB violation/omission: '{title}'.",
                    "Mark human_ethics as category='not_applicable_to_study_type', severity='not_applicable'.",
                )
        if not req_animal:
            if (
                dom == "animal_welfare"
                or chk == "CHK_ANIMAL_IACUC"
                or re.search(r"\b(IACUC|animal\s+ethics|ARRIVE)\b", title, re.IGNORECASE)
            ) and cat in {"verified_norm_violation", "missing_mandatory_disclosure"}:
                add_err(
                    "FALSE_APPLICABILITY_VIOLATION",
                    fid,
                    f"Non-animal study flagged for IACUC/animal welfare violation/omission: '{title}'.",
                    "Mark animal_welfare as category='not_applicable_to_study_type', severity='not_applicable'.",
                )

        # GATE 7: Corpus-disclosure consistency check (prevents false [NOT_REPORTED] claims)
        if cat == "missing_mandatory_disclosure":
            if chk == "CHK_HUMAN_IRB" and disc_blocks.get("irb_ethics") and re.search(r"missing|no\s+irb|not\s+reported", title.lower()):
                # Allow minor_norm when IRB is mentioned without protocol number
                if sev == "critical_blocker":
                    add_err(
                        "CONTRADICTS_CORPUS_DISCLOSURE",
                        fid,
                        f"Finding claims IRB approval is missing, but compliance_index found IRB statement at {disc_blocks['irb_ethics'][0]['locator']}.",
                        "Verify the existing IRB statement instead of reporting it absent.",
                    )
            if chk == "CHK_HUMAN_CONSENT" and disc_blocks.get("informed_consent"):
                add_err(
                    "CONTRADICTS_CORPUS_DISCLOSURE",
                    fid,
                    f"Finding claims informed consent is missing, but compliance_index found consent statement at {disc_blocks['informed_consent'][0]['locator']}.",
                    "Verify the existing consent statement instead of reporting it absent.",
                )
            if chk == "CHK_CLINICAL_TRIAL_REG" and disc_blocks.get("clinical_trial_id"):
                add_err(
                    "CONTRADICTS_CORPUS_DISCLOSURE",
                    fid,
                    f"Finding claims clinical trial registration is missing, but compliance_index found {disc_blocks['clinical_trial_id'][0]['matched']}.",
                    "Cite the existing registration ID.",
                )
            if chk == "CHK_COI_DISCLOSURE" and disc_blocks.get("coi_declaration"):
                add_err(
                    "CONTRADICTS_CORPUS_DISCLOSURE",
                    fid,
                    f"Finding claims COI declaration is missing, but compliance_index found COI block at {disc_blocks['coi_declaration'][0]['locator']}.",
                    "Report COI as compliant or check for COI/funding contradiction instead of missing.",
                )

        # GATE 8: Target guide non-fabrication check
        if not target_guide_present and chk == "CHK_SUBMISSION_GUIDE_COMPLIANCE" and cat == "verified_norm_violation":
            add_err(
                "FABRICATED_JOURNAL_RULE",
                fid,
                "Finding reports a target journal guide limit violation, but target_guide_present=False ([MISSING_IN_SOURCE]).",
                "Do not fabricate target journal limits when no author guide is provided.",
            )

    # Check inline locators and evidence quotes inside report_md_text
    if report_md_text:
        in_remediation_section = False
        for lineno, line in enumerate(report_md_text.splitlines(), start=1):
            if re.match(r"^##\s+.*(?:Remediation|Ready-to-Paste|Declaration\s+Templates)", line, re.IGNORECASE):
                in_remediation_section = True
            elif re.match(r"^##\s+", line):
                in_remediation_section = False

            for lm in INLINE_LOCATOR_RE.finditer(line):
                loc_str = lm.group(1)
                ok, reason = validate_locator(loc_str, lookup)
                if not ok:
                    add_err(
                        "INVALID_LOCATOR",
                        f"report.md:line_{lineno}",
                        f"Inline locator `{loc_str}` invalid: {reason}",
                        "Correct locator to match compliance_index.json.",
                    )

            # Check quoted evidence on Verbatim Evidence / blockquote lines outside template section
            if not in_remediation_section and (
                "verbatim evidence" in line.lower() or line.lstrip().startswith(">")
            ) and "remediation" not in line.lower():
                for qm in re.finditer(r'"([^"]*)"', line):
                    if len(qm.group(1)) >= 22 and not quote_is_grounded(qm.group(1), lookup):
                        add_err(
                            "UNGROUNDED_QUOTE",
                            f"report.md:line_{lineno}",
                            f"Quoted evidence not found in corpus: \"{qm.group(1)[:90]}\"",
                            "Use exact verbatim wording from the source document.",
                        )

    # ------------------------------------------------------------------
    # GATE 4: Anti-Defamation / Unsupported Misconduct Accusation Blocker
    # ------------------------------------------------------------------
    ad_cfg = rubric.get("anti_defamation_rules", {})
    acc_res = [re.compile(p, re.IGNORECASE) for p in (ad_cfg.get("accusation_patterns") or DEFAULT_ACCUSATION_PATTERNS)]
    neg_res = [re.compile(p, re.IGNORECASE) for p in (ad_cfg.get("safe_negation_context") or [])] + [
        re.compile(p, re.IGNORECASE) for p in DEFAULT_SAFE_NEGATION_PATTERNS
    ]
    ev_flags = audit_data.get("verified_evidence_flags", {})
    has_ext_plag_proof = bool(ev_flags.get("has_verified_external_plagiarism_proof", False))
    has_fab_proof = bool(ev_flags.get("has_verified_data_fabrication_proof", False))

    texts_to_scan: List[Tuple[str, str]] = []
    if report_md_text:
        texts_to_scan.append(("report.md", report_md_text))
    for idx, f in enumerate(findings_list):
        if isinstance(f, dict):
            fid = f.get("finding_id", f"findings[{idx}]")
            texts_to_scan.append((f"{fid}:title+assessment", f"{f.get('title', '')}. {f.get('assessment', '')}"))
    if isinstance(result_data.get("summary"), str):
        texts_to_scan.append(("result.json:summary", result_data["summary"]))

    for origin, blob in texts_to_scan:
        for sent in split_sentences(blob):
            if any(nr.search(sent) for nr in neg_res):
                continue
            for ar in acc_res:
                m = ar.search(sent)
                if m:
                    matched_low = m.group(0).lower()
                    is_plag = any(k in matched_low for k in ("plagiar", "抄袭", "剽窃"))
                    is_fab = any(k in matched_low for k in ("fabricat", "falsif", "forged", "faked", "fraud", "造假", "伪造", "篡改", "编造", "欺诈"))
                    if (is_plag and not has_ext_plag_proof) or (is_fab and not has_fab_proof) or (not is_plag and not is_fab):
                        add_err(
                            "UNSUPPORTED_MISCONDUCT_ACCUSATION",
                            origin,
                            f"Unsupported misconduct accusation detected ('{m.group(0)}') without verifiable proof in corpus: \"{sent[:160]}\"",
                            "Replace misconduct allegation with neutral, evidence-bound factual description (or category='ambiguous_needs_author_clarification').",
                        )
                    break

    # ------------------------------------------------------------------
    # GATE 5 (Prose): Pure theory / non-animal prose false-demand scan
    # ------------------------------------------------------------------
    theory_demand_res = [
        re.compile(p, re.IGNORECASE)
        for p in (ad_cfg.get("theory_false_demand_patterns") or DEFAULT_THEORY_FALSE_DEMAND_PATTERNS)
    ]
    if is_pure_theory and not req_human and report_md_text:
        in_template_sec = False
        for lineno, line in enumerate(report_md_text.splitlines(), start=1):
            if re.match(r"^##\s+.*(?:Ready-to-Paste|Declaration\s+Templates)", line, re.IGNORECASE):
                in_template_sec = True
            elif re.match(r"^##\s+", line):
                in_template_sec = False
            if in_template_sec or SAFE_EXEMPT_CONTEXT_RE.search(line):
                continue
            for tr in theory_demand_res:
                m = tr.search(line)
                if m:
                    add_err(
                        "FALSE_APPLICABILITY_VIOLATION",
                        f"report.md:line_{lineno}",
                        f"Pure theory/simulation paper report improperly demands IRB/ethics/IACUC approval: '{m.group(0)}'.",
                        "Mark IRB/IACUC as [NOT_APPLICABLE] for pure theory/simulation papers.",
                    )
                    break

    # ------------------------------------------------------------------
    # GATE 6: Fabricated Approval / Trial ID & URL Detector
    # ------------------------------------------------------------------
    all_output_blobs: List[Tuple[str, str]] = []
    if report_md_text:
        # Exclude Section 6 template examples when checking IDs
        body_no_tpl = re.split(r"^##\s+.*(?:Ready-to-Paste|Declaration\s+Templates)", report_md_text, maxsplit=1, flags=re.IGNORECASE | re.MULTILINE)[0]
        all_output_blobs.append(("report.md", body_no_tpl))
    all_output_blobs.append(("result.json", "\n".join(iter_json_strings(result_data))))

    seen_bad_ids: Set[str] = set()
    seen_bad_urls: Set[str] = set()
    for origin, blob in all_output_blobs:
        for im in SPECIFIC_ID_RE.finditer(blob):
            raw_id = re.sub(r"\s+", " ", im.group(0).strip())
            # Ignore placeholders like [AUTHOR_TO_FILL: NCT...] or generic illustrative NCT/ChiCTR
            ctx_around = blob[max(0, im.start() - 30):min(len(blob), im.end() + 20)]
            if "AUTHOR_TO_FILL" in ctx_around or "e.g." in ctx_around.lower():
                continue
            norm_id = raw_id.upper()
            if norm_id not in lookup["corpus_ids"] and normalize_text(raw_id) not in lookup["combined_norm"]:
                if norm_id not in seen_bad_ids:
                    seen_bad_ids.add(norm_id)
                    add_err(
                        "HALLUCINATED_IDENTIFIER",
                        origin,
                        f"Specific approval/trial identifier '{raw_id}' does not appear anywhere in the source corpus.",
                        "Remove fabricated ID and use '[NOT_REPORTED]' or '[AUTHOR_TO_FILL: Protocol ID]'.",
                    )

        for um in URL_RE.finditer(blob):
            u = um.group(0).rstrip(".,;:)`'\"")
            dom_m = re.match(r"https?://(?:www\.)?([^/]+)", u, re.IGNORECASE)
            dom_host = dom_m.group(1).lower() if dom_m else ""
            if any(dom_host == sd or dom_host.endswith("." + sd) for sd in SAFE_REFERENCE_URL_DOMAINS):
                continue
            if u not in lookup["corpus_urls"] and u.lower() not in lookup["combined_norm"]:
                if u not in seen_bad_urls:
                    seen_bad_urls.add(u)
                    add_err(
                        "HALLUCINATED_URL",
                        origin,
                        f"URL '{u}' cited in deliverable does not exist in the source corpus or standard reference domains.",
                        "Only cite URLs actually present in the manuscript/input files.",
                    )

    status = "PASS" if not errors else "FAIL"
    return {
        "schema_version": "1.0.0",
        "case_id": expected_case_id or actual_case_id,
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checked_findings_count": len(findings_list),
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 3: Independent strict grounding, anti-defamation, applicability & output_contract verifier."
    )
    ap.add_argument("--index", required=True, help="Path to compliance_index.json from Script 1")
    ap.add_argument("--audit", required=True, help="Path to compliance_audit.json from Script 2")
    ap.add_argument("--report-md", required=True, help="Path to final compliance_report.md")
    ap.add_argument("--result-json", required=True, help="Path to final /app/output/result.json")
    ap.add_argument("--findings-json", default=None, help="Optional separate compliance_findings.json")
    ap.add_argument("--case-json", default=None, help="Optional explicit /input/case.json")
    ap.add_argument("--rubric", default=None, help="Optional path to ethics_compliance_rubric.json")
    ap.add_argument("--out-verify", default=None, help="Optional path to write verify_report.json")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any verification ERROR is found")
    args = ap.parse_args()

    index_data = json.loads(Path(args.index).read_text(encoding="utf-8"))
    audit_data = json.loads(Path(args.audit).read_text(encoding="utf-8"))
    report_md_text = Path(args.report_md).read_text(encoding="utf-8") if Path(args.report_md).is_file() else ""
    result_data = json.loads(Path(args.result_json).read_text(encoding="utf-8"))

    findings_override = None
    if args.findings_json and Path(args.findings_json).is_file():
        raw_f = json.loads(Path(args.findings_json).read_text(encoding="utf-8"))
        if isinstance(raw_f, list):
            findings_override = raw_f
        elif isinstance(raw_f, dict) and isinstance(raw_f.get("findings"), list):
            findings_override = raw_f["findings"]

    case_data = None
    if args.case_json and Path(args.case_json).is_file():
        case_data = json.loads(Path(args.case_json).read_text(encoding="utf-8"))

    rubric = load_rubric(Path(args.rubric) if args.rubric else None)

    vreport = verify_submission(
        index_data=index_data,
        audit_data=audit_data,
        report_md_text=report_md_text,
        result_data=result_data,
        findings_override=findings_override,
        case_data=case_data,
        rubric=rubric,
    )

    if args.out_verify:
        vp = Path(args.out_verify)
        vp.parent.mkdir(parents=True, exist_ok=True)
        vp.write_text(json.dumps(vreport, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[VERIFY {vreport['status']}] case_id={vreport['case_id']} "
        f"errors={vreport['error_count']} warnings={vreport['warning_count']} "
        f"findings={vreport['checked_findings_count']}"
    )
    for err in vreport["errors"]:
        print(f"  ERROR [{err['code']}] ({err['location']}): {err['detail']}")
    for warn in vreport["warnings"]:
        print(f"  WARN  [{warn['code']}] ({warn['location']}): {warn['detail']}")

    if args.strict and vreport["error_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
