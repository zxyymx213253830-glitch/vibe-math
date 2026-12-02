#!/usr/bin/env python3
"""Script 3: Strict Grounding, Arithmetic, Query-Syntax & Contract Verifier.

Audits drafted coverage/omission deliverables (/app/output/coverage_report.md and
/app/output/result.json) against /app/work/search_index.json,
/app/work/coverage_audit.json, and /input/case.json across 8 automated gates:
  1. Harbor output_contract & verbatim case_id integrity
  2. Frozen reference-set completeness (zero silent drops)
  3. Exact recall/omission arithmetic & before/after delta consistency (+ anti-empty-spin)
  4. Persistent-identifier anti-fabrication (DOI/PMID/PMCID/arXiv whitelist)
  5. Per-missed-paper root-cause grounding (catches fabricated or contradicted causes)
  6. Boolean query syntax balance (parentheses, quotes, operators)
  7. Offline honesty guard (catches fabricated live database execution claims)
  8. Empty-seed-set & anomaly/conflict disclosure guard

Python 3.8+ standard library only.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from coverage_omission_audit import extract_contract_keys, parse_boolean_query  # noqa: E402


SCHEMA_VERSION = "1.0.0"

DOI_SCAN_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)|,;]+)", re.IGNORECASE)
PMID_SCAN_RE = re.compile(r"\bPMID[:\s#]+(\d{5,9})\b", re.IGNORECASE)
PMCID_SCAN_RE = re.compile(r"\b(PMC\d{5,9})\b", re.IGNORECASE)
ARXIV_SCAN_RE = re.compile(r"\barXiv[:\s]+(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)

KNOWN_CAUSE_CODES = {
    "MISSING_SYNONYM",
    "OVER_RESTRICTIVE_AND",
    "NOT_EXCLUSION_COLLATERAL",
    "FIELD_SCOPE_TOO_NARROW",
    "DATE_FILTER_CUTOFF",
    "DATABASE_INDEX_GAP",
    "IDENTIFIER_OR_METADATA_ANOMALY",
    "LANGUAGE_OR_PREPRINT_GAP",
    "DOCUMENT_TYPE_OR_ACCESS_FILTER",
    "SOURCE_TIMEOUT_OR_IMPORT_STATE",
}

LIVE_CLAIM_PATTERNS = [
    re.compile(
        r"\b(?:queried|searched|executed\s+(?:a\s+)?(?:live\s+)?(?:query\s+)?on|ran\s+on|fetched\s+from|retrieved\s+from)\s+(?:the\s+)?(?:live|real[\-\s]?time|online)\s+(?:PubMed|EuropePMC|Crossref|Scopus|Web\s+of\s+Science|WoS|IEEE|arXiv|CNKI|Google\s+Scholar|Embase|OpenAlex|database|API)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:queried|searched|called)\s+(?:PubMed|EuropePMC|Crossref|Scopus|Web\s+of\s+Science|WoS|IEEE|arXiv|CNKI|Google\s+Scholar|Embase|OpenAlex)\s+(?:live|online|API)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:live|real[\-\s]?time|online)\s+(?:PubMed|EuropePMC|Crossref|Scopus|Web\s+of\s+Science|WoS|IEEE|arXiv|CNKI|database)\s+(?:API|search|query|execution)\s+(?:returned|yielded|found|retrieved|produced)\s+[\d,]+\s*(?:hits?|records?|results?|papers?|articles?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:PubMed|EuropePMC|Crossref|Scopus|Web\s+of\s+Science|WoS|IEEE|arXiv|CNKI)\s+(?:live\s+)?API\s+(?:returned|yielded|found|retrieved|fetched)\s+[\d,]+\s*(?:hits?|records?|results?|papers?|articles?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:verified|confirmed|established)\s+(?:global\s+novelty|complete\s+global\s+coverage|live\s+remote\s+coverage|all\s+latest\s+publications)\b",
        re.IGNORECASE,
    ),
]

NEGATION_OR_HONESTY_RE = re.compile(
    r"\b(?:no\s+live|not\s+executed|did\s+not\s+(?:query|run|execute|search|fetch)|without\s+live|never\s+(?:queried|executed)|offline\s+only|cannot\s+verify\s+global)\b|\[NOT_EXECUTED_OFFLINE\]|\[LOCAL_CORPUS_SIMULATION\]|\[LOCAL_SNAPSHOT_VERIFIED\]",
    re.IGNORECASE,
)


def norm_doi_token(raw: str) -> str:
    return raw.strip().rstrip(".,;)]}>\"'`*").lower()


def collect_grounded_identifiers(search_index: Dict[str, Any]) -> Dict[str, Set[str]]:
    dois: Set[str] = set()
    pmids: Set[str] = set()
    pmcids: Set[str] = set()
    arxivs: Set[str] = set()
    ref_ids: Set[str] = set()

    for pool_key in ("reference_set", "retrieved_records", "corpus_documents"):
        for r in search_index.get(pool_key) or []:
            if r.get("doi"):
                dois.add(norm_doi_token(r["doi"]))
            if r.get("raw_doi"):
                m = DOI_SCAN_RE.search(str(r["raw_doi"]))
                if m:
                    dois.add(norm_doi_token(m.group(1)))
            if r.get("pmid"):
                pmids.add(str(r["pmid"]).strip())
            if r.get("pmcid"):
                pmcids.add(str(r["pmcid"]).strip().upper())
            if r.get("arxiv"):
                arxivs.add(re.sub(r"v\d+$", "", str(r["arxiv"]).strip().lower()))
            if pool_key == "reference_set" and r.get("canonical_id"):
                ref_ids.add(str(r["canonical_id"]))

    for e in search_index.get("reference_graph") or []:
        for k in ("citing_doi", "cited_doi", "citing_id", "cited_id"):
            val = str(e.get(k) or "")
            if val.startswith("10."):
                dois.add(norm_doi_token(val))

    return {"dois": dois, "pmids": pmids, "pmcids": pmcids, "arxivs": arxivs, "ref_ids": ref_ids}


def extract_strings_with_paths(obj: Any, path: str = "$") -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(extract_strings_with_paths(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(extract_strings_with_paths(v, f"{path}[{i}]"))
    return out


def extract_query_strings_from_json(obj: Any, path: str = "$") -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = k.lower()
            if kl in {"query_string", "boolean_query", "revised_query", "baseline_query"} and isinstance(v, str) and v.strip():
                if not v.strip().startswith("backward_forward_citation_snowball("):
                    out.append((f"{path}.{k}", v.strip()))
            else:
                out.extend(extract_query_strings_from_json(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(extract_query_strings_from_json(v, f"{path}[{i}]"))
    return out


def extract_query_strings_from_markdown(md_text: str) -> List[Tuple[str, str]]:
    queries: List[Tuple[str, str]] = []
    # Fenced query/boolean blocks
    for m in re.finditer(r"```(?:query|boolean|search)\s*\n(.*?)```", md_text, re.IGNORECASE | re.DOTALL):
        line_no = md_text.count("\n", 0, m.start()) + 1
        for sub_idx, ln in enumerate(m.group(1).splitlines()):
            s = ln.strip()
            if s and not s.startswith("#") and not s.startswith("backward_forward_citation_snowball("):
                queries.append((f"report:L{line_no + sub_idx + 1}", s))
    # Table rows or lines explicitly prefixed with Query: `...` or | Q1 | ... | `...` |
    for lno, line in enumerate(md_text.splitlines(), start=1):
        if line.strip().startswith("|") and "`" in line:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells and re.match(r"^(?:Q|S)\w*$", cells[0], re.IGNORECASE):
                last_cell = cells[-1]
                bm = re.search(r"`([^`]+)`", last_cell)
                if bm:
                    qcand = bm.group(1).strip()
                    if (
                        re.search(r"\b(?:AND|OR|NOT)\b|:", qcand)
                        and not qcand.startswith("backward_forward_citation_snowball(")
                        and not qcand.startswith("<")
                    ):
                        queries.append((f"report:L{lno}", qcand))
    return queries


def check_live_claims(text: str, source_label: str) -> List[Dict[str, Any]]:
    violations: List[Dict[str, Any]] = []
    for lno, line in enumerate(text.splitlines(), start=1):
        if NEGATION_OR_HONESTY_RE.search(line):
            continue
        for pat in LIVE_CLAIM_PATTERNS:
            m = pat.search(line)
            if m:
                violations.append(
                    {
                        "gate": "offline_honesty_guard",
                        "code": "UNEXECUTED_LIVE_CLAIM",
                        "location": f"{source_label}:L{lno}",
                        "matched_text": m.group(0),
                        "line_excerpt": line.strip()[:200],
                    }
                )
    return violations


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 3: Strict grounding, arithmetic, Boolean syntax & contract verifier."
    )
    ap.add_argument("--index", required=True, help="Path to /app/work/search_index.json.")
    ap.add_argument("--audit", required=True, help="Path to /app/work/coverage_audit.json.")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--report", default=None, help="Optional path to /app/output/coverage_report.md.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json.")
    ap.add_argument("--out", required=True, help="Output path for verification_report.json.")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures and require final non-placeholder deliverables.")
    args = ap.parse_args()

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    gates_summary: Dict[str, str] = {}

    def add_err(gate: str, code: str, detail: str, extra: Optional[Dict[str, Any]] = None) -> None:
        item = {"gate": gate, "code": code, "detail": detail}
        if extra:
            item.update(extra)
        errors.append(item)

    def add_warn(gate: str, code: str, detail: str, extra: Optional[Dict[str, Any]] = None) -> None:
        item = {"gate": gate, "code": code, "detail": detail}
        if extra:
            item.update(extra)
        warnings.append(item)

    search_index = json.loads(Path(args.index).read_text(encoding="utf-8", errors="replace"))
    audit = json.loads(Path(args.audit).read_text(encoding="utf-8", errors="replace"))

    case_data: Dict[str, Any] = {}
    if args.case_json and Path(args.case_json).is_file():
        case_data = json.loads(Path(args.case_json).read_text(encoding="utf-8", errors="replace"))

    result_path = Path(args.result_json)
    result_obj: Dict[str, Any] = {}
    if not result_path.is_file():
        add_err("contract_and_case_id", "MISSING_RESULT_JSON", f"result.json not found at {result_path}")
    else:
        try:
            parsed_res = json.loads(result_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(parsed_res, dict):
                result_obj = parsed_res
            else:
                add_err("contract_and_case_id", "RESULT_JSON_NOT_OBJECT", "result.json root must be a JSON object.")
        except Exception as exc:
            add_err("contract_and_case_id", "INVALID_RESULT_JSON", f"Failed to parse result.json: {exc}")

    report_text = ""
    if args.report:
        rp = Path(args.report)
        if not rp.is_file():
            add_err("contract_and_case_id", "MISSING_REPORT_MD", f"Report not found at {rp}")
        else:
            report_text = rp.read_text(encoding="utf-8", errors="replace")

    result_serialized = json.dumps(result_obj, ensure_ascii=False)

    # ------------------------------------------------------------------
    # GATE 1: Harbor output_contract & verbatim case_id integrity
    # ------------------------------------------------------------------
    g1_start = len(errors)
    expected_case_id = str(case_data.get("case_id") or search_index.get("case_id") or "")
    actual_case_id = str(result_obj.get("case_id") or "")
    if expected_case_id and actual_case_id != expected_case_id:
        add_err(
            "contract_and_case_id",
            "CASE_ID_MISMATCH",
            f"result.json case_id='{actual_case_id}' does not match expected '{expected_case_id}'.",
        )

    req_keys = extract_contract_keys(case_data.get("output_contract"))
    for k in req_keys:
        if k not in result_obj or result_obj[k] is None:
            add_err(
                "contract_and_case_id",
                "MISSING_OUTPUT_CONTRACT_KEY",
                f"Required output_contract key '{k}' is missing or null in result.json.",
            )

    for meta_k in ("status", "sources", "uncertainty", "change_records"):
        if meta_k not in result_obj:
            add_err(
                "contract_and_case_id",
                "MISSING_HARBOR_METADATA",
                f"Mandatory Harbor runtime field '{meta_k}' missing from result.json.",
            )

    is_partial = str(result_obj.get("status", "")).lower().startswith("partial")
    if args.strict or not is_partial:
        for ph in ("PENDING_FINAL_SYNTHESIS", "TODO", "TBD", "<fill_in>"):
            if ph in result_serialized:
                add_err("contract_and_case_id", "UNRESOLVED_PLACEHOLDER", f"Placeholder '{ph}' found in result.json.")
            if report_text and ph in report_text:
                add_err("contract_and_case_id", "UNRESOLVED_PLACEHOLDER", f"Placeholder '{ph}' found in report.")
    gates_summary["gate_1_contract_and_case_id"] = "PASS" if len(errors) == g1_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 2: Frozen Reference Set Completeness (Anti-Silent-Drop)
    # ------------------------------------------------------------------
    g2_start = len(errors)
    ref_set = search_index.get("reference_set") or []
    base_cov = audit.get("baseline_coverage") or {}

    ledger_list = result_obj.get("hit_miss_ledger") if isinstance(result_obj.get("hit_miss_ledger"), list) else None
    ledger_ids: Set[str] = set()
    ledger_dois: Set[str] = set()
    if ledger_list is not None:
        for row in ledger_list:
            if isinstance(row, dict):
                if row.get("ref_id"):
                    ledger_ids.add(str(row["ref_id"]))
                if row.get("doi"):
                    ledger_dois.add(norm_doi_token(str(row["doi"])))

    for ref in ref_set:
        rid = str(ref["canonical_id"])
        doi = str(ref.get("doi") or "")
        if ledger_list is not None:
            in_result = (rid in ledger_ids) or (bool(doi) and norm_doi_token(doi) in ledger_dois)
        else:
            in_result = (rid in result_serialized) or (bool(doi) and doi.lower() in result_serialized.lower())
        if not in_result:
            add_err(
                "reference_completeness",
                "DROPPED_REFERENCE_IN_RESULT",
                f"Frozen reference record '{rid}' (DOI='{doi}') is missing from result.json hit_miss_ledger (silent dropping forbidden).",
            )
        if report_text and rid not in report_text and (not doi or doi.lower() not in report_text.lower()):
            add_err(
                "reference_completeness",
                "DROPPED_REFERENCE_IN_REPORT",
                f"Frozen reference record '{rid}' (DOI='{doi}') is missing from coverage_report.md (silent dropping forbidden).",
            )
    gates_summary["gate_2_reference_completeness"] = "PASS" if len(errors) == g2_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 3: Exact Recall / Omission Arithmetic & Before/After Delta
    # ------------------------------------------------------------------
    g3_start = len(errors)
    csum = result_obj.get("coverage_summary") if isinstance(result_obj.get("coverage_summary"), dict) else {}
    total_ref = int(base_cov.get("reference_set_total", 0))
    total_el = int(base_cov.get("reference_set_eligible", 0))

    if total_ref > 0 and csum:
        for json_k, audit_k in (
            ("reference_set_total", "reference_set_total"),
            ("reference_set_eligible", "reference_set_eligible"),
            ("baseline_hits_eligible", "hits_eligible"),
            ("baseline_misses_eligible", "misses_eligible"),
        ):
            if json_k in csum and csum[json_k] != base_cov.get(audit_k):
                add_err(
                    "arithmetic_consistency",
                    "COUNT_MISMATCH",
                    f"result.json coverage_summary.{json_k}={csum[json_k]} != audit {audit_k}={base_cov.get(audit_k)}.",
                )
        for json_k, audit_k in (
            ("baseline_coverage_rate_pct", "coverage_rate_eligible_pct"),
            ("baseline_omission_rate_pct", "omission_rate_eligible_pct"),
        ):
            if json_k in csum and isinstance(csum[json_k], (int, float)) and isinstance(base_cov.get(audit_k), (int, float)):
                if abs(float(csum[json_k]) - float(base_cov[audit_k])) > 0.15:
                    add_err(
                        "arithmetic_consistency",
                        "PERCENTAGE_MISMATCH",
                        f"result.json coverage_summary.{json_k}={csum[json_k]}% != audit {audit_k}={base_cov[audit_k]}%.",
                    )
        # Check hits + misses == eligible denominator
        if "baseline_hits_eligible" in csum and "baseline_misses_eligible" in csum:
            if int(csum["baseline_hits_eligible"]) + int(csum["baseline_misses_eligible"]) != total_el:
                add_err(
                    "arithmetic_consistency",
                    "DENOMINATOR_SUM_ERROR",
                    f"baseline_hits_eligible ({csum['baseline_hits_eligible']}) + baseline_misses_eligible ({csum['baseline_misses_eligible']}) != eligible denominator ({total_el}).",
                )

    # Also verify top-level alias fields if present in result.json
    if total_ref > 0:
        for top_k, audit_k in (
            ("coverage_rate", "coverage_rate_eligible_pct"),
            ("recall", "coverage_rate_eligible_pct"),
            ("omission_rate", "omission_rate_eligible_pct"),
        ):
            if top_k in result_obj and isinstance(result_obj[top_k], (int, float)) and isinstance(base_cov.get(audit_k), (int, float)):
                val = float(result_obj[top_k])
                exp = float(base_cov[audit_k])
                # Allow either 0-100 percentage or 0-1 fraction
                exp_frac = exp / 100.0
                if abs(val - exp) > 0.15 and abs(val - exp_frac) > 0.002:
                    add_err(
                        "arithmetic_consistency",
                        "TOP_LEVEL_METRIC_MISMATCH",
                        f"result.json.{top_k}={val} does not match audit {audit_k}={exp}%.",
                    )

    # Check post-supplementary numbers & anti-empty-spin in result.json
    supp_audit_list = audit.get("supplementary_delta") or []
    supp_by_id = {d["iteration_id"]: d for d in supp_audit_list}
    if supp_audit_list and csum:
        final_delta = supp_audit_list[-1]
        if "post_supplementary_hits_eligible" in csum and csum["post_supplementary_hits_eligible"] != final_delta["cumulative_hits_eligible"]:
            add_err(
                "arithmetic_consistency",
                "POST_SUPP_HITS_MISMATCH",
                f"post_supplementary_hits_eligible={csum['post_supplementary_hits_eligible']} != audit {final_delta['cumulative_hits_eligible']}.",
            )
        if (
            "post_supplementary_coverage_rate_pct" in csum
            and isinstance(csum["post_supplementary_coverage_rate_pct"], (int, float))
            and isinstance(final_delta["recall_after_pct"], (int, float))
        ):
            if abs(float(csum["post_supplementary_coverage_rate_pct"]) - float(final_delta["recall_after_pct"])) > 0.15:
                add_err(
                    "arithmetic_consistency",
                    "POST_SUPP_RECALL_MISMATCH",
                    f"post_supplementary_coverage_rate_pct={csum['post_supplementary_coverage_rate_pct']}% != audit {final_delta['recall_after_pct']}%.",
                )

    res_supp_iters = []
    if isinstance(result_obj.get("supplementary_retrieval"), dict):
        res_supp_iters = result_obj["supplementary_retrieval"].get("iterations") or []
    elif isinstance(result_obj.get("before_after_delta"), list):
        res_supp_iters = result_obj["before_after_delta"]
    for it in res_supp_iters:
        if not isinstance(it, dict):
            continue
        iid = it.get("iteration_id")
        if iid in supp_by_id:
            a_it = supp_by_id[iid]
            if a_it["empty_spin_warning"] and (
                (isinstance(it.get("new_ref_hits_count"), (int, float)) and it["new_ref_hits_count"] > 0)
                or (isinstance(it.get("recall_gain_pp"), (int, float)) and it["recall_gain_pp"] > 0.01)
            ):
                add_err(
                    "arithmetic_consistency",
                    "EMPTY_SPIN_FALSE_GAIN_CLAIM",
                    f"Iteration '{iid}' had 0 new reference hits in audit (EMPTY_SPIN), yet result.json claims positive gain.",
                )

    # Check explicit fraction = percentage arithmetic & baseline/post recall statements in coverage_report.md
    if report_text and total_ref > 0:
        for lno, line in enumerate(report_text.splitlines(), start=1):
            # Fraction arithmetic check: "2/5 = 40.0%"
            for fm in re.finditer(r"\b(\d+)\s*/\s*(\d+)\s*(?:=|≈|is)\s*(\d+(?:\.\d+)?)\s*%", line):
                num, den, stated = int(fm.group(1)), int(fm.group(2)), float(fm.group(3))
                if den > 0:
                    expected_pct = 100.0 * num / den
                    if abs(expected_pct - stated) > 0.25:
                        add_err(
                            "arithmetic_consistency",
                            "REPORT_FRACTION_ARITHMETIC_ERROR",
                            f"report:L{lno} claims {num}/{den} = {stated}% (exact={expected_pct:.2f}%).",
                        )
            # Explicit Baseline Eligible Coverage / Recall percentage check
            bm = re.search(
                r"(?:baseline(?:\s+eligible)?(?:\s+reference)?|eligible(?:\s+reference)?)\s+(?:coverage|recall|sensitivity)[^.\n:%]{0,35}[:=]\s*(?:\d+\s*/\s*\d+\s*=\s*)?(\d+(?:\.\d+)?)\s*%",
                line,
                re.IGNORECASE,
            )
            if bm and isinstance(base_cov.get("coverage_rate_eligible_pct"), (int, float)):
                stated_val = float(bm.group(1))
                allowed_base = {
                    float(base_cov["coverage_rate_eligible_pct"]),
                    float(base_cov["coverage_rate_all_pct"]),
                }
                if all(abs(stated_val - av) > 0.2 for av in allowed_base):
                    add_err(
                        "arithmetic_consistency",
                        "REPORT_BASELINE_RECALL_MISMATCH",
                        f"report:L{lno} states baseline recall/coverage={stated_val}%, but audit computed eligible={base_cov['coverage_rate_eligible_pct']}% (all={base_cov['coverage_rate_all_pct']}%).",
                    )
            # Explicit Baseline Omission Rate check
            om = re.search(
                r"(?:baseline(?:\s+eligible)?(?:\s+reference)?|eligible(?:\s+reference)?)\s+omission\s+rate[^.\n:%]{0,35}[:=]\s*(?:\d+\s*/\s*\d+\s*=\s*)?(\d+(?:\.\d+)?)\s*%",
                line,
                re.IGNORECASE,
            )
            if om and isinstance(base_cov.get("omission_rate_eligible_pct"), (int, float)):
                stated_val = float(om.group(1))
                if abs(stated_val - float(base_cov["omission_rate_eligible_pct"])) > 0.2:
                    add_err(
                        "arithmetic_consistency",
                        "REPORT_OMISSION_RATE_MISMATCH",
                        f"report:L{lno} states omission rate={stated_val}%, but audit computed {base_cov['omission_rate_eligible_pct']}%.",
                    )
    gates_summary["gate_3_arithmetic_consistency"] = "PASS" if len(errors) == g3_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 4: Persistent-Identifier Anti-Fabrication
    # ------------------------------------------------------------------
    g4_start = len(errors)
    whitelist = collect_grounded_identifiers(search_index)

    def scan_identifiers(text: str, source_name: str) -> None:
        for lno, line in enumerate(text.splitlines(), start=1):
            if "[UNVERIFIED_EXTERNAL]" in line or "[EXAMPLE_ONLY]" in line:
                continue
            for m in DOI_SCAN_RE.finditer(line):
                d = norm_doi_token(m.group(1))
                if d not in whitelist["dois"]:
                    add_err(
                        "identifier_anti_fabrication",
                        "FABRICATED_IDENTIFIER",
                        f"Ungrounded DOI '{d}' at {source_name}:L{lno} not found in search_index.json.",
                    )
            for m in PMID_SCAN_RE.finditer(line):
                p = m.group(1).strip()
                if p not in whitelist["pmids"]:
                    add_err(
                        "identifier_anti_fabrication",
                        "FABRICATED_IDENTIFIER",
                        f"Ungrounded PMID '{p}' at {source_name}:L{lno} not found in search_index.json.",
                    )
            for m in PMCID_SCAN_RE.finditer(line):
                p = m.group(1).strip().upper()
                if p not in whitelist["pmcids"]:
                    add_err(
                        "identifier_anti_fabrication",
                        "FABRICATED_IDENTIFIER",
                        f"Ungrounded PMCID '{p}' at {source_name}:L{lno} not found in search_index.json.",
                    )
            for m in ARXIV_SCAN_RE.finditer(line):
                a = re.sub(r"v\d+$", "", m.group(1).strip().lower())
                if a not in whitelist["arxivs"]:
                    add_err(
                        "identifier_anti_fabrication",
                        "FABRICATED_IDENTIFIER",
                        f"Ungrounded arXiv ID '{a}' at {source_name}:L{lno} not found in search_index.json.",
                    )

    scan_identifiers(json.dumps(result_obj, ensure_ascii=False, indent=2), "result.json")
    if report_text:
        scan_identifiers(report_text, "coverage_report.md")
    gates_summary["gate_4_identifier_anti_fabrication"] = "PASS" if len(errors) == g4_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 5: Root-Cause Attribution Grounding
    # ------------------------------------------------------------------
    g5_start = len(errors)
    audit_diag_map: Dict[str, Set[str]] = {}
    for d in audit.get("omission_diagnoses") or []:
        allowed = {d["primary_cause"]} | set(d.get("secondary_causes") or [])
        audit_diag_map[str(d["ref_id"])] = allowed

    # Check result.json diagnoses
    res_diags = []
    if isinstance(result_obj.get("omission_analysis"), dict):
        res_diags = result_obj["omission_analysis"].get("missed_paper_diagnoses") or []
    elif isinstance(result_obj.get("missed_papers"), list):
        res_diags = result_obj["missed_papers"]

    for item in res_diags:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("ref_id") or "")
        claimed = str(item.get("primary_cause") or item.get("cause") or "").strip().upper()
        if rid in audit_diag_map and claimed in KNOWN_CAUSE_CODES:
            if claimed not in audit_diag_map[rid]:
                add_err(
                    "omission_attribution_grounding",
                    "ROOT_CAUSE_MISMATCH",
                    f"result.json attributes '{rid}' to '{claimed}', contradicting mechanical diagnosis {sorted(audit_diag_map[rid])}.",
                )
        if rid in audit_diag_map:
            has_ev = bool(item.get("counterfactual_evidence") or item.get("responsible_query_ids") or item.get("evidence"))
            if not has_ev:
                add_warn(
                    "omission_attribution_grounding",
                    "GENERIC_ATTRIBUTION_WITHOUT_EVIDENCE",
                    f"Missed paper '{rid}' diagnosis in result.json lacks query_id or counterfactual evidence.",
                )

    # Check coverage_report.md per-ref cause attribution lines/rows
    if report_text and audit_diag_map:
        for lno, line in enumerate(report_text.splitlines(), start=1):
            if re.search(r"\bnot\s+(?:caused\s+by|excluded\s+by|due\s+to)\b", line, re.IGNORECASE):
                continue
            for rid, allowed_causes in audit_diag_map.items():
                if re.search(rf"\b{re.escape(rid)}\b", line):
                    mentioned_codes = [c for c in KNOWN_CAUSE_CODES if re.search(rf"\b{c}\b", line)]
                    # Only validate single-ref rows (skip summary lines listing multiple ref IDs)
                    other_refs = [r2 for r2 in audit_diag_map if r2 != rid and re.search(rf"\b{re.escape(r2)}\b", line)]
                    if mentioned_codes and not other_refs:
                        # If EVERY mentioned cause code on this paper's row contradicts allowed_causes -> fail
                        if not (set(mentioned_codes) & allowed_causes):
                            add_err(
                                "omission_attribution_grounding",
                                "REPORT_ROOT_CAUSE_MISMATCH",
                                f"report:L{lno} attributes '{rid}' to {mentioned_codes}, contradicting mechanical diagnosis {sorted(allowed_causes)}.",
                            )
    gates_summary["gate_5_omission_attribution_grounding"] = "PASS" if len(errors) == g5_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 6: Boolean Query Syntax Balance Verification
    # ------------------------------------------------------------------
    g6_start = len(errors)
    queries_to_check = extract_query_strings_from_json(result_obj)
    if report_text:
        queries_to_check.extend(extract_query_strings_from_markdown(report_text))

    # Map known input baseline queries that had syntax errors in the original input so we don't fail when merely quoting a broken original query inside baseline_queries_evaluated!
    broken_input_queries = {
        q["query_string"].strip()
        for q in (audit.get("baseline_queries_evaluated") or [])
        if not q.get("syntax_valid", True)
    }

    for loc, qstr in queries_to_check:
        _, syn_errs = parse_boolean_query(qstr)
        if syn_errs:
            # Allow quoting an unmodified broken baseline input query when documenting original flaws,
            # while strictly rejecting any broken supplementary/revised or newly authored query.
            if qstr in broken_input_queries and not any(k in loc.lower() for k in ("supp", "revis")):
                continue
            add_err(
                "boolean_query_syntax",
                "INVALID_BOOLEAN_SYNTAX",
                f"Query at {loc} failed Boolean AST syntax check ({syn_errs}): {qstr}",
            )
    gates_summary["gate_6_boolean_query_syntax"] = "PASS" if len(errors) == g6_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 7: Offline Honesty & Live-Database Fabrication Guard
    # ------------------------------------------------------------------
    g7_start = len(errors)
    for v in check_live_claims(json.dumps(result_obj, ensure_ascii=False, indent=2), "result.json"):
        errors.append(v)
    if report_text:
        for v in check_live_claims(report_text, "coverage_report.md"):
            errors.append(v)

    combined_disclosure = result_serialized + "\n" + report_text
    if "[NOT_EXECUTED_OFFLINE]" not in combined_disclosure and not re.search(
        r"no\s+live\s+remote|offline\s+only|local\s+snapshot", combined_disclosure, re.IGNORECASE
    ):
        add_warn(
            "offline_honesty_guard",
            "MISSING_OFFLINE_DISCLOSURE",
            "Deliverables should explicitly disclose offline boundary via [NOT_EXECUTED_OFFLINE].",
        )
    gates_summary["gate_7_offline_honesty_guard"] = "PASS" if len(errors) == g7_start else "FAIL"

    # ------------------------------------------------------------------
    # GATE 8: Empty-Seed-Set & Anomaly/Conflict Disclosure Guard
    # ------------------------------------------------------------------
    g8_start = len(errors)
    if total_ref == 0:
        b_cov_val = csum.get("baseline_coverage_rate_pct")
        if isinstance(b_cov_val, (int, float)):
            add_err(
                "empty_seed_and_anomaly_honesty",
                "FABRICATED_RECALL_WITHOUT_SEED_SET",
                f"No gold seed set exists in search_index.json, yet result.json reports numeric baseline_coverage_rate_pct={b_cov_val}. Must be '[NOT_REPORTED: no_gold_seed_set]'.",
            )
        if report_text and "[NOT_REPORTED: no_gold_seed_set]" not in report_text:
            if re.search(r"(?:recall|coverage\s+rate)[^.\n:%]{0,25}[:=]\s*\d+(?:\.\d+)?\s*%", report_text, re.IGNORECASE):
                add_err(
                    "empty_seed_and_anomaly_honesty",
                    "REPORT_FABRICATED_RECALL_WITHOUT_SEED_SET",
                    "No gold seed set exists, yet coverage_report.md claims a numeric recall/coverage rate without [NOT_REPORTED: no_gold_seed_set].",
                )

    anoms = search_index.get("anomalies_and_conflicts") or {}
    if anoms.get("retracted_reference_ids") and "retract" not in combined_disclosure.lower():
        add_warn(
            "empty_seed_and_anomaly_honesty",
            "UNDISCLOSED_RETRACTED_RECORDS",
            f"Retracted reference IDs {anoms['retracted_reference_ids']} not disclosed in deliverables.",
        )
    if anoms.get("id_conflicts") and "conflict" not in combined_disclosure.lower():
        add_warn(
            "empty_seed_and_anomaly_honesty",
            "UNDISCLOSED_ID_CONFLICTS",
            f"{len(anoms['id_conflicts'])} identifier conflict(s) not disclosed in deliverables.",
        )
    if anoms.get("incomplete_import_states") and not re.search(
        r"import|timeout|truncat|partial|pending", combined_disclosure, re.IGNORECASE
    ):
        add_warn(
            "empty_seed_and_anomaly_honesty",
            "UNDISCLOSED_INCOMPLETE_IMPORT_STATES",
            "Incomplete local import states not disclosed in deliverables.",
        )
    gates_summary["gate_8_empty_seed_and_anomaly_honesty"] = "PASS" if len(errors) == g8_start else "FAIL"

    passed = (len(errors) == 0) and (not args.strict or len(warnings) == 0)
    verdict = "PASS" if passed else "FAIL"

    report_payload = {
        "schema_version": SCHEMA_VERSION,
        "verdict": verdict,
        "strict_mode": bool(args.strict),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "gates": gates_summary,
        "errors": errors,
        "warnings": warnings,
    }

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(report_payload, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
