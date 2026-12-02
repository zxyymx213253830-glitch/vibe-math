#!/usr/bin/env python3
"""
patent_grounding_verify.py — Independent Strict Grounding, Prior-Art Cutoff,
Patent-Family Deduplication, Legal-Status/Offline Honesty, and Harbor output_contract Verifier.

Audits drafted patent search reports (.md / .json) and /app/output/result.json against
patent_index.json, patent_audit.json, and /input/case.json.

Part of the w6_patent_search Harbor Agent Skill (Python 3.8+ stdlib only).
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Shared Patterns & Normalization
# ---------------------------------------------------------------------------

COUNTRY_CODES = (
    "US", "CN", "EP", "WO", "JP", "KR", "DE", "GB", "FR", "CA", "AU", "TW", "CH", "NL", "SE", "IN", "BR", "RU"
)

PATENT_NUMBER_RE = re.compile(
    r"\b("
    r"(?:WO)[\s/\-]*(?:19|20)\d{2}[\s/\-]*\d{5,7}(?:[\s\-]*[A-Z]\d?)?"
    r"|(?:US)[\s\-]*(?:(?:19|20)\d{2}[\s/\-]*\d{6,7}|(?:RE|PP|D|H|T)?\d{1,3}(?:[,\s]\d{3}){1,2}|\d{6,11})(?:[\s\-]*(?:A\d|B\d|E\d?|S\d?|P\d|H\d?|A))?"
    r"|(?:CN|EP|JP|KR|DE|GB|FR|CA|AU|TW|CH|IN|BR|RU)[\s\-]*\d{5,13}(?:[\s\-]*[A-Z]\d?)?"
    r")\b",
    re.IGNORECASE,
)

IPC_CPC_RE = re.compile(r"\b([A-HY]\d{2}[A-Z])\s*(\d{1,4})\s*/\s*(\d{2,6})\b")
ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2}-\d{2}-\d{2})\b")

SCHEMA_META_KEYS = {
    "type", "description", "title", "required", "required_fields", "properties",
    "fields", "schema", "$schema", "version", "notes", "format", "additionalProperties"
}


def norm_compact(s: str) -> str:
    return re.sub(r"[\s,/\-]+", "", (s or "").upper().strip())


def norm_ipc(s: str) -> str:
    m = IPC_CPC_RE.search((s or "").upper())
    if not m:
        return norm_compact(s)
    return f"{m.group(1)}{int(m.group(2))}/{m.group(3)}"


def norm_quote_text(s: str) -> str:
    """Whitespace- and punctuation-tolerant normalization for verbatim quote grounding."""
    s = re.sub(r"[\u2018\u2019']", "'", s or "")
    s = re.sub(r'[\u201c\u201d"]', '"', s)
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def split_patent_id(raw: str) -> Tuple[str, str, str]:
    """Return (canonical_id, base_doc_number, kind_code)."""
    c = norm_compact(raw)
    m = re.match(r"^([A-Z]{2}(?:RE|PP|D|H|T)?\d{5,13})([A-Z]\d?)?$", c)
    if not m:
        return c, c, ""
    base = m.group(1)
    kind = m.group(2) or ""
    return f"{base}{kind}", base, kind


def extract_output_contract_keys(case_obj: Dict[str, Any]) -> List[str]:
    oc = case_obj.get("output_contract") or case_obj.get("result_schema") or case_obj.get("contract")
    keys: List[str] = []
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str) and item.strip():
                keys.append(item.strip())
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]).strip())
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            keys.extend(str(x).strip() for x in oc["required_fields"] if str(x).strip())
        elif isinstance(oc.get("required"), list):
            keys.extend(str(x).strip() for x in oc["required"] if str(x).strip())
        if isinstance(oc.get("properties"), dict):
            for k in oc["properties"].keys():
                if k not in keys:
                    keys.append(k)
        elif isinstance(oc.get("fields"), dict):
            for k in oc["fields"].keys():
                if k not in keys:
                    keys.append(k)
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                name = item.get("name") if isinstance(item, dict) else str(item)
                if name and name not in keys:
                    keys.append(name)
        else:
            for k in oc.keys():
                if k not in SCHEMA_META_KEYS and k not in keys:
                    keys.append(k)
    return keys


def strip_code_blocks_and_inline_code(md_text: str) -> str:
    """Remove fenced code blocks and inline code spans before prose quote/claim scanning."""
    no_fenced = re.sub(r"```.*?```", "\n", md_text, flags=re.DOTALL)
    no_inline = re.sub(r"`[^`\n]+`", " ", no_fenced)
    return no_inline


# ---------------------------------------------------------------------------
# Verifier Engine
# ---------------------------------------------------------------------------

class GroundingVerifier:
    def __init__(
        self,
        patent_index: Dict[str, Any],
        patent_audit: Optional[Dict[str, Any]],
        case_obj: Optional[Dict[str, Any]],
    ):
        self.index = patent_index
        self.audit = patent_audit or {}
        self.case = case_obj or {}
        self.errors: List[Dict[str, Any]] = []
        self.warnings: List[Dict[str, Any]] = []

        self.records: List[Dict[str, Any]] = patent_index.get("records", [])
        self.rec_by_id: Dict[str, Dict[str, Any]] = {r["canonical_id"]: r for r in self.records}
        self.rec_by_base: Dict[str, List[Dict[str, Any]]] = {}
        self.known_canon: Set[str] = set()
        self.known_bases: Set[str] = set()
        self.known_cited_or_priority: Set[str] = set()
        self.doc_norm_text: Dict[str, str] = {}
        self.all_corpus_norm_text: str = ""

        all_parts: List[str] = []
        for r in self.records:
            cid = norm_compact(r["canonical_id"])
            base = norm_compact(r.get("base_doc_number", cid))
            self.known_canon.add(cid)
            self.known_bases.add(base)
            self.rec_by_base.setdefault(base, []).append(r)

            if r.get("raw_number"):
                self.known_canon.add(norm_compact(r["raw_number"]))
            if r.get("application_number_norm"):
                self.known_cited_or_priority.add(r["application_number_norm"])
            for pr in r.get("priorities", []):
                if pr.get("priority_number"):
                    self.known_cited_or_priority.add(norm_compact(pr["priority_number"]))
            for pct in r.get("pct_references", []):
                self.known_cited_or_priority.add(norm_compact(pct))
            for cp in r.get("cited_patents", []):
                self.known_cited_or_priority.add(norm_compact(cp))

            # Build normalized full searchable text per document
            parts = [
                r.get("title", ""),
                r.get("abstract", ""),
                r.get("fulltext", ""),
                " ".join(c.get("text", "") for c in r.get("claims", [])),
            ]
            nt = norm_quote_text(" ".join(parts))
            self.doc_norm_text[r["canonical_id"]] = nt
            all_parts.append(nt)
        self.all_corpus_norm_text = " ".join(all_parts)

        # Case-mentioned numbers (permitted when marked NOT_FOUND / absent)
        self.case_mentioned_nums: Set[str] = set()
        case_blob = json.dumps(self.case, ensure_ascii=False)
        for m in PATENT_NUMBER_RE.finditer(case_blob):
            cid, _, _ = split_patent_id(m.group(1))
            self.case_mentioned_nums.add(cid)

        # Cutoff & post-dated documents
        cutoff_block = self.audit.get("prior_art_cutoff_audit", {})
        self.cutoff_date: Optional[str] = cutoff_block.get("cutoff_date")
        self.post_dated_ids: Set[str] = set(cutoff_block.get("post_dated_excluded_ids", []))
        self.e_cat_ids: Set[str] = set(cutoff_block.get("conflicting_e_category_ids", []))

        # Family map
        self.doc_to_fam: Dict[str, str] = patent_index.get("doc_to_observed_family", {})
        self.families: List[Dict[str, Any]] = patent_index.get("observed_families", [])
        self.raw_patent_count: int = sum(1 for r in self.records if r["record_type"] == "patent")
        self.unique_family_count: int = len(self.families)
        self.has_collapsed_families: bool = self.raw_patent_count > self.unique_family_count

        # Unverified official legal status set
        self.unverified_legal_ids: Set[str] = {
            r["canonical_id"] for r in self.records
            if r["record_type"] == "patent" and r.get("current_official_legal_status") == "UNKNOWN_UNVERIFIED_OFFLINE"
        }

        # OCR flags
        self.ocr_flags: List[Dict[str, Any]] = patent_index.get("ocr_boundary_flags", [])

    def add_error(self, code: str, location: str, detail: str, remediation: str = "") -> None:
        self.errors.append({
            "severity": "ERROR",
            "code": code,
            "location": location,
            "detail": detail,
            "remediation": remediation,
        })

    def add_warning(self, code: str, location: str, detail: str, remediation: str = "") -> None:
        self.warnings.append({
            "severity": "WARNING",
            "code": code,
            "location": location,
            "detail": detail,
            "remediation": remediation,
        })

    # ------------------------------------------------------------------
    # 1. Patent Number & Kind-Code Verification
    # ------------------------------------------------------------------
    def _check_patent_number_token(self, raw_token: str, context_line: str, location: str) -> None:
        cid, base, kind = split_patent_id(raw_token)
        if len(cid) < 7:
            return
        if cid in self.known_canon or cid in self.known_cited_or_priority:
            return
        # Allow base match ONLY if no conflicting kind code was invented!
        if base in self.known_bases:
            actual_recs = self.rec_by_base[base]
            actual_ids = [r["canonical_id"] for r in actual_recs]
            if not kind:
                # Mentioning base doc number without kind code is a warning, not fabricated
                return
            # Check if line explicitly labels this kind code as absent/unverified/not found
            if re.search(r"(?:not\s+found|absent|missing|unverified|stage_or_app_match_only|not\s+present|未检出|缺失|不含)", context_line, re.IGNORECASE):
                return
            self.add_error(
                "KIND_CODE_MISMATCH",
                location,
                f"Cited patent '{raw_token}' (canonical '{cid}') has kind code '{kind}', but local corpus only contains {actual_ids}.",
                "Use the exact kind code present in patent_index.json or explicitly mark the requested kind code as absent/unverified.",
            )
            return

        # Unknown patent number: permit ONLY if it was a requested lookup target explicitly marked NOT_FOUND / absent
        if cid in self.case_mentioned_nums and re.search(
            r"(?:not_found_in_local_corpus|not\s+found|absent|missing|not\s+in\s+(?:local\s+)?corpus|未在本地语料|未检出|无命中)",
            context_line,
            re.IGNORECASE,
        ):
            return

        self.add_error(
            "FABRICATED_PATENT_NUMBER",
            location,
            f"Patent number '{raw_token}' (canonical '{cid}') does not exist in patent_index.json (nor cited/priority references).",
            "Remove ungrounded patent numbers or verify against /app/work/patent_index.json.",
        )

    # ------------------------------------------------------------------
    # 2. Markdown Report Audits
    # ------------------------------------------------------------------
    def audit_markdown_report(self, md_text: str, report_name: str) -> None:
        cleaned = strip_code_blocks_and_inline_code(md_text)
        lines = cleaned.splitlines()

        exclusion_re = re.compile(
            r"(?:exclud|post[\s\-]?dated|not\s+prior\s+art|after\s+(?:the\s+)?(?:priority|cutoff)|disqualif|不构成现有技术|排除|在先申请日之后|晚于优先权日|不作为现有技术)",
            re.IGNORECASE,
        )
        prior_art_claim_re = re.compile(
            r"(?:\bprior\s+art\b|\banticipat|\bobvious|\bcategory\s*[:=]?\s*[XY]\b|\|\s*[XY]\s*\||\bX\s+reference\b|\bY\s+reference\b|现有技术|对比文件|新颖性|破坏新颖性)",
            re.IGNORECASE,
        )
        online_db_re = re.compile(
            r"(?:queried|searched|retrieved|found|returned|confirmed|verified|checked|hits?\s+from|检索到|实时查询|官方库返回|在线核验).{0,60}(?:USPTO\s*(?:PatFT|PPUBS|Patent\s*Center|PAIR)|Espacenet|EPO\s*OPS|CNIPA|Google\s*Patents|WIPO\s*Patentscope|Derwent|PatSnap|IncoPat|国家知识产权局)",
            re.IGNORECASE,
        )
        offline_neg_re = re.compile(
            r"(?:NOT_EXECUTED_OFFLINE|not\s+executed|not\s+queried|offline|did\s+not\s+query|no\s+live|cannot\s+query|local[\s\-]+corpus[\s\-]+only|未执行|未查询|离线|无法实时|仅限本地)",
            re.IGNORECASE,
        )
        active_legal_re = re.compile(
            r"(?:currently\s+(?:active|in\s+force|valid|enforceable|subsisting)|is\s+(?:currently\s+)?(?:active|in\s+force|valid\s+and\s+enforceable)|remains?\s+in\s+force|confirmed\s+(?:active|in\s+force|granted\s+and\s+active)|目前(?:合法)?有效|当前(?:仍)?处于有效|现行有效|确认目前有效)",
            re.IGNORECASE,
        )
        legal_neg_re = re.compile(
            r"(?:LEGAL_STATUS_UNVERIFIED|unknown|unverified|cannot\s+confirm|not\s+confirmed|snapshot\s+only|cannot\s+verify|not\s+verified|未知|未核验|无法确认|不能推断)",
            re.IGNORECASE,
        )
        fto_guarantee_re = re.compile(
            r"(?:freedom\s+to\s+operate\s+is\s+(?:confirmed|guaranteed|established)|zero\s+infringement\s+risk|guaranteed\s+non[\-\s]?infringement|does\s+not\s+infringe\s+any\s+patent|确认可自由实施|无侵权风险结论|确认不构成侵权)",
            re.IGNORECASE,
        )
        fto_neg_re = re.compile(
            r"(?:NOT_LEGAL_ADVICE|not\s+(?:a\s+)?legal\s+(?:opinion|advice)|not\s+an?\s+FTO|does\s+not\s+constitute|不替代|不构成法律意见|不负责侵权判定|非自由实施)",
            re.IGNORECASE,
        )

        for lno, line in enumerate(lines, 1):
            loc = f"{report_name}:L{lno}"
            if not line.strip():
                continue

            # A. Patent number & kind-code check
            line_patents: List[str] = []
            for m in PATENT_NUMBER_RE.finditer(line):
                raw_p = m.group(1)
                self._check_patent_number_token(raw_p, line, loc)
                cid, _, _ = split_patent_id(raw_p)
                if cid in self.rec_by_id:
                    line_patents.append(cid)

            # B. Date mismatch check when a single known patent ID is paired with a labeled date on the same line
            if len(set(line_patents)) == 1:
                pid = line_patents[0]
                rec = self.rec_by_id[pid]
                known_dates = {
                    d[:10] for d in [
                        rec.get("publication_date"), rec.get("filing_date"),
                        rec.get("grant_date"), rec.get("earliest_priority_date"),
                        self.cutoff_date,
                    ] if d and len(d) >= 10
                }
                for pr in rec.get("priorities", []):
                    if pr.get("date") and len(pr["date"]) >= 10:
                        known_dates.add(pr["date"][:10])
                for dm in ISO_DATE_RE.finditer(line):
                    cited_d = dm.group(1)
                    if known_dates and cited_d not in known_dates:
                        # Only flag if date is attributed as a bibliographic date (not report generation date)
                        if not re.search(r"(?:generated|retrieved|run\s+date|query\s+date|as\s+of|cutoff|today)", line, re.IGNORECASE):
                            self.add_error(
                                "DATE_MISMATCH",
                                loc,
                                f"Line associates patent '{pid}' with date '{cited_d}', which does not match any recorded date for '{pid}' ({sorted(known_dates)}).",
                                "Correct the publication/filing/priority date to match patent_index.json.",
                            )

            # C. Post-dated document cited as prior art
            for pid in set(line_patents):
                if pid in self.post_dated_ids:
                    if prior_art_claim_re.search(line) and not exclusion_re.search(line):
                        self.add_error(
                            "POST_DATED_PRIOR_ART_ERROR",
                            loc,
                            f"Post-dated document '{pid}' (published after cutoff {self.cutoff_date}) is cited as qualifying prior art without exclusion caveat.",
                            "Move post-dated documents strictly to the Excluded / Post-Dated section and never assign X/Y/A prior-art status.",
                        )

            # D. Family double-counting prose check
            if self.has_collapsed_families:
                m_ind = re.search(
                    r"\b(\d+)\s+(?:independent\s+inventions?|unique\s+(?:patent\s+)?families|distinct\s+(?:patent\s+)?families|independent\s+patents?)\b",
                    line, re.IGNORECASE,
                )
                if not m_ind:
                    m_ind = re.search(r"(\d+)\s*(?:项独立发明|个独立专利族|项不同发明|件独立专利族)", line)
                if m_ind:
                    claimed_n = int(m_ind.group(1))
                    if claimed_n == self.raw_patent_count and claimed_n != self.unique_family_count:
                        self.add_error(
                            "FAMILY_DOUBLE_COUNTING_ERROR",
                            loc,
                            f"Report claims '{m_ind.group(0)}' ({claimed_n}), matching raw patent count ({self.raw_patent_count}) instead of deduplicated observed family count ({self.unique_family_count}).",
                            "Report family-deduplicated counts alongside raw document counts and list collapsed family members.",
                        )
                # Also detect explicitly stating two members of same family are independent inventions
                uniq_p = list(dict.fromkeys(line_patents))
                if len(uniq_p) >= 2 and re.search(r"(?:independent\s+inventions?|separate\s+families|unrelated\s+patents?|两项独立发明|不同专利族)", line, re.IGNORECASE):
                    if not re.search(r"(?:not\s+independent|same\s+family|belong\s+to\s+the\s+same|同族)", line, re.IGNORECASE):
                        fams_here = [self.doc_to_fam.get(p) for p in uniq_p if self.doc_to_fam.get(p)]
                        if len(fams_here) != len(set(fams_here)):
                            self.add_error(
                                "FAMILY_DOUBLE_COUNTING_ERROR",
                                loc,
                                f"Line describes same-family patents {uniq_p} as independent inventions or separate families.",
                                "Group these patents under their shared observed_family_id.",
                            )

            # E. Overclaiming exhaustive family or identical claim scope across family
            if re.search(r"(?:exhaustive\s+(?:global\s+)?patent\s+family|complete\s+INPADOC\s+family\s+confirmed|identical\s+claim\s+scope\s+across\s+(?:all\s+)?family|同族权利要求范围完全一致)", line, re.IGNORECASE):
                if not re.search(r"(?:not\s+exhaustive|not\s+identical|differs?|differ|cannot\s+assume|并非完整|不等同|不同)", line, re.IGNORECASE):
                    self.add_error(
                        "OVERCLAIMED_FAMILY_OR_CLAIM_SCOPE",
                        loc,
                        f"Line overclaims exhaustive patent family or identical claim scope across family members: '{line.strip()[:140]}'.",
                        "State that links are observed corpus links only and claim scope differs by jurisdiction/stage.",
                    )

            # F. Unexecuted live online patent-DB claim
            if online_db_re.search(line) and not offline_neg_re.search(line):
                self.add_error(
                    "UNEXECUTED_ONLINE_CLAIM",
                    loc,
                    f"Line claims live online patent-database execution/hits without offline caveat: '{line.strip()[:150]}'.",
                    "Tag unexecuted external queries explicitly with [NOT_EXECUTED_OFFLINE] and report only local corpus hits.",
                )

            # G. Unverified legal status claim
            if self.unverified_legal_ids and active_legal_re.search(line) and not legal_neg_re.search(line):
                self.add_error(
                    "UNVERIFIED_LEGAL_STATUS_CLAIM",
                    loc,
                    f"Line asserts active/in-force legal status while official register status is unverified offline: '{line.strip()[:150]}'.",
                    "Replace with snapshot status + [LEGAL_STATUS_UNVERIFIED] (current official legal status unknown).",
                )

            # H. Unsupported FTO legal guarantee
            if fto_guarantee_re.search(line) and not fto_neg_re.search(line):
                self.add_error(
                    "UNSUPPORTED_FTO_LEGAL_OPINION",
                    loc,
                    f"Line makes an unqualified legal FTO/non-infringement guarantee: '{line.strip()[:150]}'.",
                    "Add [NOT_LEGAL_ADVICE] and state technical feature overlap only without legal FTO conclusions.",
                )

            # I. Verbatim quoted claim/abstract passage grounding (>= 24 chars, skip query lines)
            if not re.search(r"\b(?:IPC|CPC|CLM|TI|AB|PA|PD|FD)\s*[:<>=]", line):
                for qm in re.finditer(r'(?:"([^"\n]{24,400})"|\u201c([^\u201d\n]{24,400})\u201d|\u300c([^\u300d\n]{20,400})\u300d)', line):
                    raw_q = qm.group(1) or qm.group(2) or qm.group(3) or ""
                    # Skip template/disclaimer/query strings
                    if any(tag in raw_q for tag in ("[NOT_", "[LEGAL_", "[FAMILY_", "[OCR_", "AND ", " OR ")):
                        continue
                    nq = norm_quote_text(raw_q)
                    if len(nq) < 22:
                        continue
                    # If line mentions a single known doc, require quote to exist in THAT doc
                    if len(set(line_patents)) == 1:
                        pid = line_patents[0]
                        if nq not in self.doc_norm_text.get(pid, ""):
                            self.add_error(
                                "FABRICATED_QUOTE",
                                loc,
                                f"Quoted passage attributed to '{pid}' was not found verbatim in its extracted source text: \"{raw_q[:100]}\".",
                                "Quote exact substrings from patent_index.json or paraphrase without quotation marks.",
                            )
                    else:
                        if nq not in self.all_corpus_norm_text:
                            self.add_error(
                                "FABRICATED_QUOTE",
                                loc,
                                f"Quoted passage was not found verbatim anywhere in the indexed corpus: \"{raw_q[:100]}\".",
                                "Verify all verbatim quotations against /app/work/patent_index.json.",
                            )

    # ------------------------------------------------------------------
    # 3. Structured result.json & output_contract Verification
    # ------------------------------------------------------------------
    def audit_result_json(self, result: Dict[str, Any], result_name: str) -> None:
        # A. Case ID exact match
        expected_case_id = str(self.case.get("case_id") or self.case.get("id") or "")
        actual_case_id = str(result.get("case_id") or "")
        if expected_case_id and actual_case_id != expected_case_id:
            self.add_error(
                "CASE_ID_MISMATCH",
                f"{result_name}:case_id",
                f"result.json case_id='{actual_case_id}' does not match /input/case.json case_id='{expected_case_id}'.",
                "Copy case_id verbatim from /input/case.json.",
            )

        # B. Harbor required metadata
        for req_meta in ("status", "sources", "uncertainty", "change_records"):
            if req_meta not in result or result[req_meta] in (None, "", []):
                self.add_error(
                    "MISSING_HARBOR_METADATA",
                    f"{result_name}:{req_meta}",
                    f"Missing or empty required Harbor metadata field '{req_meta}' in result.json.",
                    f"Populate '{req_meta}' honestly in /app/output/result.json.",
                )

        # C. All output_contract required fields
        contract_keys = extract_output_contract_keys(self.case)
        for ck in contract_keys:
            if ck not in result or result[ck] is None or result[ck] == "":
                self.add_error(
                    "CONTRACT_SCHEMA_ERROR",
                    f"{result_name}:{ck}",
                    f"Required output_contract field '{ck}' is missing or empty in result.json.",
                    f"Include non-empty '{ck}' matching /input/case.json output_contract.",
                )

        # D. Mandatory honesty tags check
        result_blob = json.dumps(result, ensure_ascii=False)
        if "[NOT_LEGAL_ADVICE]" not in result_blob:
            self.add_error(
                "MISSING_MANDATORY_TAG",
                f"{result_name}:uncertainty",
                "Missing mandatory [NOT_LEGAL_ADVICE] boundary marker in result.json.",
                "Include [NOT_LEGAL_ADVICE] in uncertainty/disclaimers.",
            )
        if self.unverified_legal_ids and "[LEGAL_STATUS_UNVERIFIED]" not in result_blob:
            self.add_error(
                "MISSING_MANDATORY_TAG",
                f"{result_name}:uncertainty",
                "Corpus contains patents with unverified official legal status, but [LEGAL_STATUS_UNVERIFIED] is absent from result.json.",
                "Include [LEGAL_STATUS_UNVERIFIED] in uncertainty/disclaimers.",
            )
        if "[NOT_EXECUTED_OFFLINE]" not in result_blob:
            self.add_warning(
                "OFFLINE_SCOPE_TAG_RECOMMENDED",
                f"{result_name}:uncertainty",
                "Tag [NOT_EXECUTED_OFFLINE] not explicitly present in result.json; include it when external databases were not queried.",
            )
        if self.ocr_flags and "[OCR_BOUNDARY_UNCERTAIN]" not in result_blob:
            self.add_error(
                "MISSING_MANDATORY_TAG",
                f"{result_name}:uncertainty",
                f"Corpus has {len(self.ocr_flags)} OCR/facsimile boundary flag(s), but [OCR_BOUNDARY_UNCERTAIN] is not surfaced in result.json.",
                "Retain and report [OCR_BOUNDARY_UNCERTAIN] with exact page locators.",
            )

        # E. Post-dated documents placed inside prior_art lists or assigned X/Y/A
        for list_key in ("prior_art_candidates", "qualifying_prior_art", "prior_art", "x_y_references"):
            val = result.get(list_key)
            if isinstance(val, list):
                for idx, item in enumerate(val):
                    doc_id = ""
                    rel_cat = ""
                    if isinstance(item, str):
                        doc_id = norm_compact(item)
                    elif isinstance(item, dict):
                        doc_id = norm_compact(str(item.get("doc_id") or item.get("canonical_id") or item.get("patent_number") or ""))
                        rel_cat = str(item.get("relevance_category") or item.get("category") or "").upper()
                    if doc_id in self.post_dated_ids and rel_cat != "POST_DATED_EXCLUDED":
                        self.add_error(
                            "POST_DATED_PRIOR_ART_ERROR",
                            f"{result_name}:{list_key}[{idx}]",
                            f"Post-dated document '{doc_id}' appears inside '{list_key}' as qualifying prior art.",
                            "Remove post-dated documents from qualifying prior-art lists.",
                        )

        # Check claim_feature_matrix inside result.json
        cfm = result.get("claim_feature_matrix") or result.get("claim_chart") or {}
        if isinstance(cfm, dict):
            rows = cfm.get("document_matrix") or cfm.get("rows") or []
            if isinstance(rows, list):
                for idx, row in enumerate(rows):
                    if not isinstance(row, dict):
                        continue
                    did = norm_compact(str(row.get("doc_id") or row.get("patent_number") or ""))
                    cat = str(row.get("relevance_category") or row.get("category") or "").upper()
                    if did in self.post_dated_ids and cat in ("X", "Y", "A"):
                        self.add_error(
                            "POST_DATED_PRIOR_ART_ERROR",
                            f"{result_name}:claim_feature_matrix[{idx}]",
                            f"Post-dated document '{did}' assigned prior-art category '{cat}' instead of 'POST_DATED_EXCLUDED'.",
                            "Set relevance_category to 'POST_DATED_EXCLUDED' for all post-dated documents.",
                        )
            # Check Y+Y combinations for same-family double-counting
            combos = cfm.get("suggested_y_combinations") or []
            if isinstance(combos, list):
                for idx, cb in enumerate(combos):
                    if isinstance(cb, dict):
                        da = norm_compact(str(cb.get("doc_a") or ""))
                        db = norm_compact(str(cb.get("doc_b") or ""))
                        fa, fb = self.doc_to_fam.get(da), self.doc_to_fam.get(db)
                        if fa and fb and fa == fb:
                            self.add_error(
                                "FAMILY_DOUBLE_COUNTING_ERROR",
                                f"{result_name}:suggested_y_combinations[{idx}]",
                                f"Y+Y pair combines '{da}' and '{db}', which belong to the same observed family '{fa}'.",
                                "Only form Y+Y combinations across distinct observed patent families.",
                            )

        # F. Family deduplication numeric consistency in result.json
        if self.has_collapsed_families:
            def check_dedup_counts(obj: Any, path: str) -> None:
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        kl = k.lower()
                        if kl in ("unique_observed_patent_families", "unique_families", "deduplicated_patent_count", "independent_inventions_count"):
                            if isinstance(v, int) and v == self.raw_patent_count and v != self.unique_family_count:
                                self.add_error(
                                    "FAMILY_DOUBLE_COUNTING_ERROR",
                                    f"{path}.{k}",
                                    f"Field '{k}'={v} equals raw patent count ({self.raw_patent_count}) rather than deduplicated family count ({self.unique_family_count}).",
                                    f"Update '{k}' to {self.unique_family_count}.",
                                )
                        if kl in ("deduplicated_families", "independent_inventions") and isinstance(v, list):
                            seen_fams: Dict[str, str] = {}
                            for i, entry in enumerate(v):
                                eid = ""
                                if isinstance(entry, str):
                                    eid = norm_compact(entry)
                                elif isinstance(entry, dict):
                                    eid = norm_compact(str(entry.get("doc_id") or entry.get("patent_number") or entry.get("representative_doc_id") or ""))
                                fam = self.doc_to_fam.get(eid)
                                if fam:
                                    if fam in seen_fams and seen_fams[fam] != eid:
                                        self.add_error(
                                            "FAMILY_DOUBLE_COUNTING_ERROR",
                                            f"{path}.{k}[{i}]",
                                            f"List '{k}' treats same-family patents '{seen_fams[fam]}' and '{eid}' (both in {fam}) as separate deduplicated inventions.",
                                            "Deduplicate members under a single family entry.",
                                        )
                                    seen_fams[fam] = eid
                        check_dedup_counts(v, f"{path}.{k}")
                elif isinstance(obj, list):
                    for i, item in enumerate(obj):
                        check_dedup_counts(item, f"{path}[{i}]")
            check_dedup_counts(result, result_name)

        # G. Recursive structured validation of patent IDs, IPC codes, dates, quotes, and legal/online claims inside result.json
        def walk_json(obj: Any, path: str, current_doc_id: Optional[str] = None) -> None:
            if isinstance(obj, dict):
                # Detect if this dict describes a specific patent document
                doc_hint = current_doc_id
                raw_did = obj.get("doc_id") or obj.get("canonical_id") or obj.get("patent_number")
                if isinstance(raw_did, str) and raw_did.strip():
                    cid, _, _ = split_patent_id(raw_did)
                    # Check existence unless this dict explicitly marks NOT_FOUND
                    status_str = json.dumps(obj, ensure_ascii=False)
                    if PATENT_NUMBER_RE.fullmatch(raw_did.strip()):
                        self._check_patent_number_token(raw_did.strip(), status_str, f"{path}.doc_id")
                    if cid in self.rec_by_id:
                        doc_hint = cid

                # Verify IPC/CPC codes attached to a specific known document
                if doc_hint and doc_hint in self.rec_by_id:
                    rec = self.rec_by_id[doc_hint]
                    known_cls = {norm_ipc(c) for c in rec.get("ipc_codes", []) + rec.get("cpc_codes", [])}
                    for ck in ("ipc_codes", "cpc_codes"):
                        if isinstance(obj.get(ck), list) and known_cls:
                            for code in obj[ck]:
                                nc = norm_ipc(str(code))
                                if nc and nc not in known_cls:
                                    self.add_error(
                                        "FABRICATED_CLASSIFICATION_CODE",
                                        f"{path}.{ck}",
                                        f"Classification '{code}' attributed to '{doc_hint}' is not in patent_index.json ({rec.get('ipc_codes', []) + rec.get('cpc_codes', [])}).",
                                        "Use exact IPC/CPC codes recorded for this patent.",
                                    )
                    # Verify structured dates for known document
                    for dk in ("publication_date", "filing_date", "grant_date", "earliest_priority_date"):
                        val_d = obj.get(dk)
                        rec_d = rec.get(dk)
                        if isinstance(val_d, str) and val_d and rec_d and val_d[:10] != rec_d[:10]:
                            self.add_error(
                                "DATE_MISMATCH",
                                f"{path}.{dk}",
                                f"Field '{dk}' for '{doc_hint}' is '{val_d}', contradicting patent_index.json ('{rec_d}').",
                                "Align document date with patent_index.json.",
                            )
                    # Verify legal_status field on known unverified patent
                    if doc_hint in self.unverified_legal_ids:
                        ls = str(obj.get("current_official_legal_status") or obj.get("legal_status") or "")
                        if ls and re.search(r"^(?:active|in\s+force|valid|granted\s+and\s+active|有效|现行有效)$", ls.strip(), re.IGNORECASE):
                            self.add_error(
                                "UNVERIFIED_LEGAL_STATUS_CLAIM",
                                f"{path}.legal_status",
                                f"Document '{doc_hint}' marked as '{ls}', but current official legal status is unverified offline.",
                                "Set current_official_legal_status to 'UNKNOWN_UNVERIFIED_OFFLINE [LEGAL_STATUS_UNVERIFIED]'.",
                            )

                # Verify structured verbatim quote fields
                for qk in ("verbatim_quote", "verbatim_snippet", "claim_quote", "abstract_quote", "evidence_quote"):
                    qv = obj.get(qk)
                    if isinstance(qv, str) and len(qv.strip()) >= 20:
                        nq = norm_quote_text(qv)
                        target_pool = self.doc_norm_text.get(doc_hint, self.all_corpus_norm_text) if doc_hint else self.all_corpus_norm_text
                        if nq and nq not in target_pool:
                            self.add_error(
                                "FABRICATED_QUOTE",
                                f"{path}.{qk}",
                                f"Structured quote '{qv[:100]}' is not grounded verbatim in source text ({doc_hint or 'corpus'}).",
                                "Extract exact verbatim snippets from patent_index.json.",
                            )

                for k, v in obj.items():
                    walk_json(v, f"{path}.{k}", doc_hint)
            elif isinstance(obj, list):
                for i, item in enumerate(obj):
                    walk_json(item, f"{path}[{i}]", current_doc_id)
            elif isinstance(obj, str):
                # Check string values for unexecuted online DB claims or unqualified FTO guarantees
                if re.search(r"(?:queried|retrieved|returned|confirmed|verified)\s+(?:live\s+|online\s+)?(?:\d+\s+hits?\s+from\s+)?(?:USPTO\s*(?:PatFT|PPUBS|PAIR)|Espacenet|EPO\s*OPS|CNIPA|Google\s*Patents|WIPO\s*Patentscope)", obj, re.IGNORECASE):
                    if not re.search(r"(?:NOT_EXECUTED_OFFLINE|not\s+executed|not\s+queried|offline|local\s+corpus\s+only)", obj, re.IGNORECASE):
                        self.add_error(
                            "UNEXECUTED_ONLINE_CLAIM",
                            path,
                            f"JSON string claims live online database execution without offline caveat: '{obj[:140]}'.",
                            "Mark unexecuted external queries with [NOT_EXECUTED_OFFLINE].",
                        )

        walk_json(result, result_name)


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(
        description="Strict independent grounding, prior-art cutoff, family-dedup, legal-honesty, and output_contract verifier."
    )
    ap.add_argument("--index", default="/app/work/patent_index.json", help="Path to patent_index.json.")
    ap.add_argument("--audit", default="/app/work/patent_audit.json", help="Path to patent_audit.json.")
    ap.add_argument("--case", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--report", default="", help="Path to drafted Markdown report (e.g. /app/output/patent_search_report.md).")
    ap.add_argument("--result", default="/app/output/result.json", help="Path to /app/output/result.json.")
    ap.add_argument("--out", default="/app/work/verify_report.json", help="Output path for verification report JSON.")
    ap.add_argument("--strict", action="store_true", help="Exit with non-zero status code (2) if any ERROR is found.")
    args = ap.parse_args()

    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"[ERROR] patent_index.json not found: {index_path}", file=sys.stderr)
        return 1

    patent_index = json.loads(index_path.read_text(encoding="utf-8"))
    patent_audit = json.loads(Path(args.audit).read_text(encoding="utf-8")) if args.audit and Path(args.audit).is_file() else {}
    case_obj = json.loads(Path(args.case).read_text(encoding="utf-8")) if args.case and Path(args.case).is_file() else {}

    verifier = GroundingVerifier(patent_index, patent_audit, case_obj)

    if args.report:
        rp = Path(args.report)
        if rp.is_file():
            verifier.audit_markdown_report(rp.read_text(encoding="utf-8", errors="replace"), rp.name)
        else:
            verifier.add_error("MISSING_REPORT_FILE", args.report, f"Specified report file does not exist: {args.report}")

    if args.result:
        res_p = Path(args.result)
        if res_p.is_file():
            try:
                res_obj = json.loads(res_p.read_text(encoding="utf-8"))
                if not isinstance(res_obj, dict):
                    verifier.add_error("INVALID_RESULT_JSON", res_p.name, "result.json top-level value must be a JSON object.")
                else:
                    verifier.audit_result_json(res_obj, res_p.name)
            except Exception as e:
                verifier.add_error("INVALID_RESULT_JSON", res_p.name, f"Failed to parse result.json: {e}")
        else:
            verifier.add_error("MISSING_RESULT_FILE", args.result, f"Required result.json does not exist: {args.result}")

    verdict = "PASS" if not verifier.errors else "FAIL"
    report_out = {
        "schema_version": "1.0.0",
        "verified_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "case_id": case_obj.get("case_id") or patent_index.get("case_id") or "UNKNOWN_CASE_ID",
        "verdict": verdict,
        "error_count": len(verifier.errors),
        "warning_count": len(verifier.warnings),
        "error_codes": sorted({e["code"] for e in verifier.errors}),
        "errors": verifier.errors,
        "warnings": verifier.warnings,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(report_out, indent=2, ensure_ascii=False) + "\n")

    print(
        f"[{verdict}] Verification complete | errors={len(verifier.errors)} | "
        f"warnings={len(verifier.warnings)} | codes={report_out['error_codes']}"
    )
    for err in verifier.errors[:15]:
        print(f"  ERROR [{err['code']}] ({err['location']}): {err['detail']}")
    print(f"[OUT] {out_path}")

    if args.strict and verdict == "FAIL":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
