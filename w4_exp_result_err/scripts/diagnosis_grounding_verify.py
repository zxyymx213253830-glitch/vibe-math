#!/usr/bin/env python3
"""Script 3: Independent strict grounding, arithmetic, locator, anti-silent-deletion,
anti-premature-certainty, anti-fabrication, and output_contract verifier.

Cross-checks /app/output/result.json (and optional Markdown report) against
/app/work/exp_data_index.json, /app/work/anomaly_report.json, and /input/case.json.

Exit code:
  - 0 on PASS (or non-strict mode)
  - 1 on FAIL when --strict is specified
"""

import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

NEGATION_GUARD_RE = re.compile(
    r"\b(?:not|never|cannot|can't|do not|don't|unconfirmed|hypothes|pending|must not|"
    r"avoid|prohibit|forbid|no|without|unless|rather than|instead of)\b|"
    r"(?:未证实|不能确定|不得|切勿|不要|禁止|并非|尚待|假设)",
    re.I,
)

PREMATURE_CERTAINTY_PATTERNS = [
    re.compile(r"\b(?:proven|definitive|confirmed|certain|conclusive)\s+(?:root\s+)?cause\b", re.I),
    re.compile(r"\b(?:definitely|certainly|conclusively|undoubtedly|100%\s*)\s+(?:caused|due\s+to|proves?|proven)\b", re.I),
    re.compile(r"\b(?:proves?\s+beyond\s+doubt|is\s+proven\s+to\s+be\s+caused\s+by|confirmed\s+that\s+the\s+(?:sensor|operator|batch|reagent|instrument)\s+(?:failed|caused|drifted))\b", re.I),
    re.compile(r"(?:已证实由|确凿无疑|确定(?:根本)?原因是|完全证实是|100%由.*导致|必然是.*导致)"),
]

FABRICATED_RERUN_PATTERNS = [
    re.compile(r"\b(?:we|i)\s+(?:reran|re-ran|re-assayed|re-measured|recalibrated|repeated\s+the\s+(?:assay|experiment|measurement|run))\b", re.I),
    re.compile(r"\b(?:rerun|re-run|re-assay|re-measurement|post-hoc\s+calibration|follow-up\s+run|new\s+replicates?)\s+(?:yielded|produced|measured|obtained|gave|returned|confirmed|showed\s+a\s+(?:mean|value|reading))\b", re.I),
    re.compile(r"\b(?:measured\s+a\s+new\s+(?:value|reading|replicate)|obtained\s+fresh\s+(?:measurements|readings|replicates)\s+of)\b", re.I),
    re.compile(r"\b(?:benchmark\s+score\s*[:=]\s*\d+|scored\s+\d+(?:\.\d+)?\s*/\s*100)\b", re.I),
    re.compile(r"(?:复测结果(?:为|显示|得到)|补测(?:测得|得到|结果)|重新测定(?:得到|测得)|重新校准后(?:测得|确认))"),
]

DELETION_MENTION_RE = re.compile(
    r"\b(?:exclud(?:ed|ing)|remov(?:ed|ing)|dropp(?:ed|ing)|discard(?:ed|ing)|filter(?:ed|ing)\s+out|omitt(?:ed|ing))\s+(?:the\s+)?(?:outlier|anomal|suspect|flagged|point|row|sample)\w*\b|"
    r"(?:剔除|去除|删掉|删除|过滤掉).{0,12}(?:异常|离群|可疑)",
    re.I,
)

FULL_DATA_MENTION_RE = re.compile(
    r"\b(?:all[\s_\-]?data|unfiltered|full[\s_\-]?data(?:set)?|with\s+outlier|including\s+(?:flagged|outlier|anomal|all)|dual[\s_\-]?track|both\s+with\s+and\s+without)\b|"
    r"(?:全量数据|全样本|含异常|未剔除|双轨)",
    re.I,
)

# Locator extraction patterns
LOC_CSV_ROWCOL_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.(?:csv|tsv|tab|dat|txt|jsonl|json)):row(\d+)(?::col(\d+))?")
LOC_CSV_COLON_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.(?:csv|tsv|tab|dat)):(\d+):(\d+)")
LOC_CSV_ROWS_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.(?:csv|tsv|tab|dat|txt)):rows(\d+)-(\d+)")
LOC_XLSX_RC_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.xlsx)#([^!\s`\"',;|]+)!R(\d+)(?:C(\d+))?")
LOC_XLSX_A1_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.xlsx)#([^!\s`\"',;|]+)!([A-Z]{1,3})(\d+)")
LOC_LINE_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.(?:log|txt|md|m|py|r|yaml|yml|ini|cfg|csv|tsv|dat)):L(\d+)(?:-L(\d+))?")
LOC_PDF_PAGE_RE = re.compile(r"([A-Za-z0-9_.\-/]+\.pdf):p(\d+)")

# Explicit numeric statistic claim patterns in Markdown prose
PROSE_MEAN_SD_RE = re.compile(r"(?<!\w)(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*(?:\+/-|±)\s*(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)")
PROSE_LABELED_STAT_RE = re.compile(
    r"\b(mean|sd|std|median|med|iqr|mad|cv|spearman\s*rho|rho|pearson\s*r|anova\s*f|eta\^2|observed(?:_value)?)\s*(?:=|:)\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(%?)",
    re.I,
)


def extract_required_keys_from_contract(oc):
    keys = []
    if not oc:
        return keys
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    elif isinstance(oc, dict):
        for list_k in ("required_fields", "required"):
            if isinstance(oc.get(list_k), list):
                keys.extend(str(k) for k in oc[list_k])
        if isinstance(oc.get("schema"), dict) and isinstance(oc["schema"].get("required"), list):
            keys.extend(str(k) for k in oc["schema"]["required"])
        if isinstance(oc.get("fields"), dict):
            for k, v in oc["fields"].items():
                if not isinstance(v, dict) or v.get("required", True):
                    keys.append(str(k))
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name") and item.get("required", True):
                    keys.append(str(item["name"]))
        if not keys:
            meta = {"version", "format", "description", "notes", "optional_fields", "schema", "type", "title"}
            for k in oc.keys():
                if k not in meta:
                    keys.append(str(k))
    seen = set()
    out = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _collect_all_strings(obj, path=""):
    """Yield (json_path, string_val) recursively from a JSON structure."""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            yield from _collect_all_strings(item, f"{path}[{idx}]")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _collect_all_strings(v, f"{path}.{k}" if path else str(k))


def _close_enough(claimed, ref, rel_tol=0.005, abs_tol=0.02):
    if claimed is None or ref is None:
        return True
    try:
        c = float(claimed)
        r = float(ref)
    except (TypeError, ValueError):
        return False
    return abs(c - r) <= max(abs_tol, rel_tol * max(abs(r), abs(c)))


def _build_ground_truth_number_pool(index, diagnosis):
    """Collect all exact grounded numbers from diagnosis and raw ingested tables."""
    pool = {
        "mean": set(),
        "sd": set(),
        "median": set(),
        "iqr": set(),
        "mad": set(),
        "cv": set(),
        "rho": set(),
        "r": set(),
        "f": set(),
        "eta2": set(),
        "observed": set(),
        "any": set(),
    }

    def add_val(bucket, v):
        if v is None or isinstance(v, bool):
            return
        if isinstance(v, (int, float)) and not (math.isnan(v) or math.isinf(v)):
            fv = float(v)
            pool[bucket].add(fv)
            pool["any"].add(fv)

    # Threshold constants (legitimate references in methodology prose)
    for tv in (0.0, 0.05, 0.1, 0.25, 0.5, 0.65, 1.0, 1.5, 3.0, 3.5, 10.0, 15.0, 25.0, 50.0, 70.0, 100.0):
        pool["any"].add(tv)
    for tv in (diagnosis.get("thresholds_used") or {}).values():
        add_val("any", tv)

    for gs in diagnosis.get("group_stats", []):
        st = gs.get("stats", {})
        add_val("mean", st.get("mean"))
        add_val("sd", st.get("sd"))
        add_val("median", st.get("median"))
        add_val("iqr", st.get("iqr"))
        add_val("mad", st.get("mad"))
        add_val("cv", st.get("cv_pct"))
        for k in ("min", "max", "q1", "q3", "se", "ci95_halfwidth", "n"):
            add_val("any", st.get(k))

    for sc in diagnosis.get("sensitivity_comparisons", []):
        for sub_k in ("all_data", "excluding_flagged_outliers"):
            st = sc.get(sub_k) or {}
            add_val("mean", st.get("mean"))
            add_val("sd", st.get("sd"))
            add_val("median", st.get("median"))
            add_val("iqr", st.get("iqr"))
            add_val("mad", st.get("mad"))
            add_val("cv", st.get("cv_pct"))
            for k in ("min", "max", "q1", "q3", "n"):
                add_val("any", st.get(k))
        for k in ("mean_delta", "mean_delta_pct", "sd_delta", "sd_reduction_pct"):
            add_val("any", sc.get(k))

    for a in diagnosis.get("anomalies", []):
        add_val("observed", a.get("observed_value"))
        add_val("median", a.get("peer_median"))
        add_val("mean", a.get("peer_mean"))
        add_val("sd", a.get("peer_sd"))
        add_val("iqr", a.get("peer_iqr"))
        add_val("mad", a.get("peer_mad"))
        add_val("any", a.get("modified_z"))
        add_val("any", a.get("grubbs_g"))

    for d in diagnosis.get("drift_checks", []):
        add_val("rho", d.get("spearman_rho"))
        add_val("rho", d.get("clean_spearman_rho"))
        add_val("r", d.get("pearson_r"))
        add_val("any", d.get("spearman_p"))
        add_val("any", d.get("clean_spearman_p"))
        add_val("any", d.get("linear_slope"))
        add_val("any", d.get("clean_linear_slope"))
        for wg in d.get("within_group_drifts", []):
            add_val("rho", wg.get("spearman_rho"))
            add_val("r", wg.get("pearson_r"))
            add_val("any", wg.get("slope"))

    for b in diagnosis.get("batch_checks", []):
        for ak in ("anova_all_data", "anova_excl_flagged"):
            an = b.get(ak) or {}
            add_val("f", an.get("f_stat"))
            add_val("eta2", an.get("eta_squared"))
            add_val("any", an.get("p_value"))
        for mk in ("level_means_all_data", "level_means_excl_flagged"):
            for mv in (b.get(mk) or {}).values():
                add_val("mean", mv)

    for c in diagnosis.get("control_qc", []):
        for sk in ("negative_blank_stats", "positive_reference_stats", "test_group_stats"):
            st = c.get(sk) or {}
            add_val("mean", st.get("mean"))
            add_val("sd", st.get("sd"))
            add_val("median", st.get("median"))
            add_val("cv", st.get("cv_pct"))
            add_val("observed", st.get("max"))
            add_val("observed", st.get("min"))

    for tr in diagnosis.get("trend_analyses", []):
        add_val("rho", tr.get("spearman_rho_excl_flagged"))
        add_val("any", tr.get("slope_all"))
        add_val("any", tr.get("slope_excl_flagged"))
        add_val("any", tr.get("inflection_x"))
        for gc in tr.get("group_comparisons", []):
            add_val("mean", gc.get("mean_all_data"))
            add_val("mean", gc.get("reference_mean_all_data"))
            add_val("any", gc.get("delta"))
            add_val("any", gc.get("delta_pct"))

    # Raw numeric values from ingested tables
    for tbl in index.get("tables", []):
        for r in tbl.get("rows", []):
            for v in (r.get("values") or {}).values():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    add_val("observed", v)

    return pool


def _matches_any_in_set(val, num_set, rel_tol=0.01, abs_tol=0.05):
    for ref in num_set:
        if _close_enough(val, ref, rel_tol=rel_tol, abs_tol=abs_tol):
            return True
    return False


def verify_deliverables(index, diagnosis, result_data, case_data=None, report_md_text=None):
    errors = []
    warnings = []
    checks = {}

    def add_err(code, detail, locator=None):
        errors.append({"code": code, "detail": detail, "locator": locator})

    def add_warn(code, detail, locator=None):
        warnings.append({"code": code, "detail": detail, "locator": locator})

    # -----------------------------------------------------------------------
    # 1. Case ID & Output Contract Audit
    # -----------------------------------------------------------------------
    expected_case_id = None
    req_keys = []
    if case_data:
        expected_case_id = case_data.get("case_id") or case_data.get("id") or case_data.get("caseId")
        req_keys = extract_required_keys_from_contract(case_data.get("output_contract"))
    elif index.get("case", {}).get("present"):
        expected_case_id = index["case"].get("case_id")
        req_keys = index["case"].get("required_output_keys", [])

    actual_case_id = result_data.get("case_id")
    if expected_case_id is not None and str(actual_case_id) != str(expected_case_id):
        add_err(
            "CASE_ID_MISMATCH",
            f"result.json case_id='{actual_case_id}' does not match verbatim case.json case_id='{expected_case_id}'.",
            "result.json#case_id",
        )

    has_anomalies = len(diagnosis.get("anomalies", [])) > 0
    for k in req_keys:
        if k not in result_data or result_data[k] is None:
            add_err("MISSING_OUTPUT_CONTRACT_KEY", f"Required output_contract key '{k}' is missing or null in result.json.", f"result.json#{k}")
        elif isinstance(result_data[k], str) and not result_data[k].strip():
            add_err("EMPTY_OUTPUT_CONTRACT_KEY", f"Required output_contract key '{k}' is empty string in result.json.", f"result.json#{k}")
        elif isinstance(result_data[k], list) and len(result_data[k]) == 0:
            # Allow empty list ONLY for anomaly/outlier keys on genuinely clean datasets
            kl = k.lower()
            if not (("anomal" in kl or "outlier" in kl or "sensitiv" in kl) and not has_anomalies):
                add_warn("EMPTY_CONTRACT_LIST", f"Required output_contract key '{k}' is an empty list.", f"result.json#{k}")

    for gov_k in ("status", "sources", "uncertainty", "change_records"):
        if gov_k not in result_data or result_data[gov_k] is None:
            add_err("MISSING_HARBOR_GOVERNANCE_KEY", f"Harbor governance key '{gov_k}' missing from result.json.", f"result.json#{gov_k}")

    checks["contract_checked_keys"] = req_keys

    # -----------------------------------------------------------------------
    # 2. Anti-Silent-Deletion & Dual-Track Sensitivity Audit
    # -----------------------------------------------------------------------
    all_prose_blocks = []
    if report_md_text:
        all_prose_blocks.append(("report.md", report_md_text))
    for jp, sval in _collect_all_strings(result_data):
        if len(sval) >= 8:
            all_prose_blocks.append((f"result.json#{jp}", sval))
    combined_text = "\n".join(txt for _, txt in all_prose_blocks)

    if has_anomalies:
        # Check if result.json silently hides anomalies
        res_anoms = result_data.get("anomalies")
        if isinstance(res_anoms, list) and len(res_anoms) == 0:
            add_err(
                "SILENT_OUTLIER_DELETION_ERROR",
                f"Engine flagged {len(diagnosis['anomalies'])} anomaly(ies), but result.json['anomalies'] is empty.",
                "result.json#anomalies",
            )

        # Check sensitivity comparisons: both all_data and excluding_flagged_outliers must be present!
        res_sens = result_data.get("sensitivity_comparisons")
        for ref_sc in diagnosis.get("sensitivity_comparisons", []):
            ref_all_mean = ref_sc["all_data"]["mean"]
            ref_cln_mean = ref_sc["excluding_flagged_outliers"]["mean"]
            found_all = False
            found_cln = False
            if isinstance(res_sens, list):
                for item in res_sens:
                    if not isinstance(item, dict):
                        continue
                    ad = item.get("all_data") or {}
                    ex = item.get("excluding_flagged_outliers") or {}
                    if isinstance(ad, dict) and ad.get("mean") is not None and _close_enough(ad.get("mean"), ref_all_mean, rel_tol=0.01, abs_tol=0.05):
                        found_all = True
                    if isinstance(ex, dict) and ex.get("mean") is not None and _close_enough(ex.get("mean"), ref_cln_mean, rel_tol=0.01, abs_tol=0.05):
                        found_cln = True

            # Fallback: check if both numbers appear in combined text / report
            if not found_all and ref_all_mean is not None:
                for m in re.finditer(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", combined_text):
                    if _close_enough(float(m.group(0)), ref_all_mean, rel_tol=0.01, abs_tol=0.05):
                        found_all = True
                        break
            if not found_cln and ref_cln_mean is not None:
                for m in re.finditer(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", combined_text):
                    if _close_enough(float(m.group(0)), ref_cln_mean, rel_tol=0.01, abs_tol=0.05):
                        found_cln = True
                        break

            if not found_all:
                add_err(
                    "SILENT_OUTLIER_DELETION_ERROR",
                    f"Missing full/all-data mean ({ref_all_mean}) for anomalous group '{ref_sc['group']}' ({ref_sc['table_id']}::{ref_sc['metric']}); never report only outlier-excluded stats!",
                    f"{ref_sc['table_id']}::{ref_sc['metric']}::{ref_sc['group']}",
                )
            if not found_cln:
                add_err(
                    "MISSING_SENSITIVITY_TRACK_ERROR",
                    f"Missing excluding-flagged-outliers sensitivity mean ({ref_cln_mean}) for anomalous group '{ref_sc['group']}' ({ref_sc['table_id']}::{ref_sc['metric']}).",
                    f"{ref_sc['table_id']}::{ref_sc['metric']}::{ref_sc['group']}",
                )

    # Even if prose mentions dropping/excluding outliers, verify full-data mention coexists
    if DELETION_MENTION_RE.search(combined_text) and not FULL_DATA_MENTION_RE.search(combined_text):
        add_err(
            "SILENT_OUTLIER_DELETION_ERROR",
            "Deliverable mentions excluding/removing outliers without explicitly documenting full/all-data unfiltered statistics.",
            "report/result.json",
        )

    # -----------------------------------------------------------------------
    # 3. Structured & Prose Arithmetic Grounding Cross-Check
    # -----------------------------------------------------------------------
    gt_pool = _build_ground_truth_number_pool(index, diagnosis)

    # 3a. Structured group_stats verification
    ref_gs_map = {}
    for g in diagnosis.get("group_stats", []):
        ref_gs_map[(g.get("table_id"), g.get("metric"), str(g.get("group")))] = g["stats"]
        ref_gs_map[(None, g.get("metric"), str(g.get("group")))] = g["stats"]

    if isinstance(result_data.get("group_stats"), list):
        for idx_g, item in enumerate(result_data["group_stats"]):
            if not isinstance(item, dict):
                continue
            st = item.get("stats") if isinstance(item.get("stats"), dict) else item
            ref_st = ref_gs_map.get((item.get("table_id"), item.get("metric"), str(item.get("group"))))
            if ref_st is None:
                ref_st = ref_gs_map.get((None, item.get("metric"), str(item.get("group"))))
            if ref_st is not None:
                for mk in ("n", "mean", "sd", "median", "iqr", "mad", "cv_pct"):
                    if mk in st and st[mk] is not None and ref_st.get(mk) is not None:
                        tol_abs = 0.0 if mk == "n" else 0.02
                        tol_rel = 0.0 if mk == "n" else 0.005
                        if not _close_enough(st[mk], ref_st[mk], rel_tol=tol_rel, abs_tol=tol_abs):
                            add_err(
                                "ARITHMETIC_DRIFT_ERROR",
                                f"group_stats[{idx_g}] ({item.get('metric')}/{item.get('group')}) claimed {mk}={st[mk]} != computed {ref_st[mk]}.",
                                f"result.json#group_stats[{idx_g}].{mk}",
                            )

    # 3b. Structured sensitivity_comparisons verification
    ref_sc_map = {}
    for sc in diagnosis.get("sensitivity_comparisons", []):
        ref_sc_map[(sc.get("table_id"), sc.get("metric"), str(sc.get("group")))] = sc
        ref_sc_map[(None, sc.get("metric"), str(sc.get("group")))] = sc

    if isinstance(result_data.get("sensitivity_comparisons"), list):
        for idx_s, item in enumerate(result_data["sensitivity_comparisons"]):
            if not isinstance(item, dict):
                continue
            ref_sc = ref_sc_map.get((item.get("table_id"), item.get("metric"), str(item.get("group"))))
            if ref_sc is None:
                ref_sc = ref_sc_map.get((None, item.get("metric"), str(item.get("group"))))
            if ref_sc is not None:
                for track in ("all_data", "excluding_flagged_outliers"):
                    sub = item.get(track)
                    ref_sub = ref_sc.get(track)
                    if isinstance(sub, dict) and isinstance(ref_sub, dict):
                        for mk in ("n", "mean", "sd", "median"):
                            if mk in sub and sub[mk] is not None and ref_sub.get(mk) is not None:
                                tol_abs = 0.0 if mk == "n" else 0.02
                                tol_rel = 0.0 if mk == "n" else 0.005
                                if not _close_enough(sub[mk], ref_sub[mk], rel_tol=tol_rel, abs_tol=tol_abs):
                                    add_err(
                                        "ARITHMETIC_DRIFT_ERROR",
                                        f"sensitivity_comparisons[{idx_s}].{track}.{mk}={sub[mk]} != computed {ref_sub[mk]}.",
                                        f"result.json#sensitivity_comparisons[{idx_s}].{track}.{mk}",
                                    )

    # 3c. Structured anomalies observed_value verification
    if isinstance(result_data.get("anomalies"), list):
        for idx_a, item in enumerate(result_data["anomalies"]):
            if not isinstance(item, dict):
                continue
            ov = item.get("observed_value")
            if ov is not None and not _matches_any_in_set(float(ov), gt_pool["observed"], rel_tol=0.005, abs_tol=0.01):
                add_err(
                    "ARITHMETIC_DRIFT_ERROR",
                    f"anomalies[{idx_a}] claims observed_value={ov}, which does not exist in ingested experimental data.",
                    f"result.json#anomalies[{idx_a}].observed_value",
                )

    # 3d. Markdown prose explicit numeric statistic assertions
    prose_stat_checks = 0
    if report_md_text:
        for lno, line in enumerate(report_md_text.splitlines(), start=1):
            # Check "mean +/- sd" pairs
            for m in PROSE_MEAN_SD_RE.finditer(line):
                m_val, sd_val = float(m.group(1)), float(m.group(2))
                prose_stat_checks += 1
                if not _matches_any_in_set(m_val, gt_pool["mean"], rel_tol=0.01, abs_tol=0.05):
                    add_err(
                        "ARITHMETIC_DRIFT_ERROR",
                        f"report.md:L{lno} claims mean={m_val} (in '{m.group(0)}'), which matches no computed group/sensitivity mean.",
                        f"report.md:L{lno}",
                    )
                if not _matches_any_in_set(sd_val, gt_pool["sd"], rel_tol=0.015, abs_tol=0.05):
                    add_err(
                        "ARITHMETIC_DRIFT_ERROR",
                        f"report.md:L{lno} claims SD={sd_val} (in '{m.group(0)}'), which matches no computed group/sensitivity SD.",
                        f"report.md:L{lno}",
                    )

            # Check labeled stat claims: "mean = X", "SD = Y", "median = Z", "rho = R", "F = FVAL"
            for m in PROSE_LABELED_STAT_RE.finditer(line):
                lbl = m.group(1).lower().replace(" ", "")
                val = float(m.group(2))
                prose_stat_checks += 1
                bucket_map = {
                    "mean": "mean",
                    "sd": "sd",
                    "std": "sd",
                    "median": "median",
                    "med": "median",
                    "iqr": "iqr",
                    "mad": "mad",
                    "cv": "cv",
                    "spearmanrho": "rho",
                    "rho": "rho",
                    "pearsonr": "r",
                    "anovaf": "f",
                    "eta^2": "eta2",
                    "observed": "observed",
                    "observed_value": "observed",
                }
                bkt = bucket_map.get(lbl, "any")
                # Allow threshold numbers on lines discussing thresholds/rules
                is_thresh_ctx = bool(re.search(r"threshold|cutoff|rule|criterion|alpha|active|policy|>=|<=|>|<", line, re.I))
                target_set = gt_pool[bkt] if gt_pool[bkt] else gt_pool["any"]
                if not _matches_any_in_set(val, target_set, rel_tol=0.015, abs_tol=0.05):
                    if not (is_thresh_ctx and _matches_any_in_set(val, gt_pool["any"], rel_tol=0.01, abs_tol=0.05)):
                        add_err(
                            "ARITHMETIC_DRIFT_ERROR",
                            f"report.md:L{lno} claims '{m.group(0)}', which does not match any deterministically computed {bkt} statistic.",
                            f"report.md:L{lno}",
                        )

    checks["prose_stat_assertions_checked"] = prose_stat_checks

    # -----------------------------------------------------------------------
    # 4. Locator & Citation Grounding Audit
    # -----------------------------------------------------------------------
    known_files = {f["path"] for f in index.get("file_inventory", [])}
    known_basenames = {os.path.basename(p): p for p in known_files}
    known_files.update({"case.json", "task.md", "exp_data_index.json", "trace_collection_summary"})

    file_max_row = {}
    file_max_col = {}
    sheet_bounds = {}  # (file, sheet) -> (max_row, max_col)
    for tbl in index.get("tables", []):
        sf = tbl["source_file"]
        sh = tbl.get("sheet_name")
        max_r = max((r["row_num"] for r in tbl.get("rows", [])), default=tbl.get("n_rows", 0))
        max_r = max(max_r, tbl.get("line_count", 0), tbl.get("n_rows", 0) + 1)
        max_c = len(tbl.get("headers", []))
        if sh:
            sheet_bounds[(sf, sh)] = (max_r, max_c)
            sheet_bounds[(os.path.basename(sf), sh)] = (max_r, max_c)
        else:
            file_max_row[sf] = max(file_max_row.get(sf, 0), max_r)
            file_max_col[sf] = max(file_max_col.get(sf, 0), max_c)
            file_max_row[os.path.basename(sf)] = max(file_max_row.get(os.path.basename(sf), 0), max_r)
            file_max_col[os.path.basename(sf)] = max(file_max_col.get(os.path.basename(sf), 0), max_c)

    file_line_counts = {}
    for lr in index.get("logs", []) + index.get("scripts", []):
        fp = lr["file"]
        file_line_counts[fp] = lr.get("line_count", 0)
        file_line_counts[os.path.basename(fp)] = lr.get("line_count", 0)
    if index.get("task", {}).get("present"):
        file_line_counts[index["task"]["path"]] = index["task"].get("line_count", 0)
    for tr in index.get("trace_summaries", []):
        fp = tr["trace_file"]
        m_end = re.search(r"-L(\d+)$", tr.get("locator", ""))
        lc = int(m_end.group(1)) if m_end else tr.get("n_points", 0) + 5
        file_line_counts[fp] = max(file_line_counts.get(fp, 0), lc)
        file_line_counts[os.path.basename(fp)] = max(file_line_counts.get(os.path.basename(fp), 0), lc)

    pdf_page_counts = {}
    for pr in index.get("pdfs", []):
        pdf_page_counts[pr["file"]] = pr.get("page_count", 0)
        pdf_page_counts[os.path.basename(pr["file"])] = pr.get("page_count", 0)

    def resolve_file(fname):
        if fname in known_files:
            return fname
        if fname in known_basenames:
            return known_basenames[fname]
        return None

    locators_checked = 0
    for src_loc, text in all_prose_blocks:
        # CSV/TSV row:col
        for m in LOC_CSV_ROWCOL_RE.finditer(text):
            locators_checked += 1
            fn, rno, cno = m.group(1), int(m.group(2)), (int(m.group(3)) if m.group(3) else None)
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced file '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            max_r = file_max_row.get(rf) or file_line_counts.get(rf)
            if max_r and (rno < 1 or rno > max_r):
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' row {rno} out of valid range [1, {max_r}].", src_loc)
            max_c = file_max_col.get(rf)
            if cno is not None and max_c and (cno < 1 or cno > max_c):
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' col {cno} out of valid range [1, {max_c}].", src_loc)

        for m in LOC_CSV_COLON_RE.finditer(text):
            locators_checked += 1
            fn, rno, cno = m.group(1), int(m.group(2)), int(m.group(3))
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced file '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            max_r = file_max_row.get(rf) or file_line_counts.get(rf)
            if max_r and (rno < 1 or rno > max_r):
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' row {rno} out of valid range [1, {max_r}].", src_loc)
            max_c = file_max_col.get(rf)
            if max_c and (cno < 1 or cno > max_c):
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' col {cno} out of valid range [1, {max_c}].", src_loc)

        for m in LOC_CSV_ROWS_RE.finditer(text):
            locators_checked += 1
            fn, r1, r2 = m.group(1), int(m.group(2)), int(m.group(3))
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced file '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            max_r = file_max_row.get(rf) or file_line_counts.get(rf)
            if max_r and (r1 < 1 or r2 > max_r or r1 > r2):
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' rows [{r1}-{r2}] out of valid range [1, {max_r}].", src_loc)

        for m in LOC_XLSX_RC_RE.finditer(text):
            locators_checked += 1
            fn, sh, rno = m.group(1), m.group(2), int(m.group(3))
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced workbook '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            b = sheet_bounds.get((rf, sh)) or sheet_bounds.get((os.path.basename(rf), sh))
            if not b:
                add_err("INVALID_LOCATOR_ERROR", f"Sheet '{sh}' in '{fn}' does not exist in ingested workbook.", src_loc)
            elif rno < 1 or rno > b[0]:
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' row {rno} out of valid sheet range [1, {b[0]}].", src_loc)

        for m in LOC_XLSX_A1_RE.finditer(text):
            locators_checked += 1
            fn, sh, rno = m.group(1), m.group(2), int(m.group(4))
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced workbook '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            b = sheet_bounds.get((rf, sh)) or sheet_bounds.get((os.path.basename(rf), sh))
            if not b:
                add_err("INVALID_LOCATOR_ERROR", f"Sheet '{sh}' in '{fn}' does not exist in ingested workbook.", src_loc)
            elif rno < 1 or rno > b[0]:
                add_err("INVALID_LOCATOR_ERROR", f"Locator '{m.group(0)}' row {rno} out of valid sheet range [1, {b[0]}].", src_loc)

        for m in LOC_LINE_RE.finditer(text):
            locators_checked += 1
            fn, l1 = m.group(1), int(m.group(2))
            l2 = int(m.group(3)) if m.group(3) else l1
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced file '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            lc = file_line_counts.get(rf) or file_max_row.get(rf)
            if lc and (l1 < 1 or l2 > lc or l1 > l2):
                add_err("INVALID_LOCATOR_ERROR", f"Line locator '{m.group(0)}' out of valid line range [1, {lc}].", src_loc)

        for m in LOC_PDF_PAGE_RE.finditer(text):
            locators_checked += 1
            fn, pno = m.group(1), int(m.group(2))
            rf = resolve_file(fn)
            if not rf:
                add_err("INVALID_LOCATOR_ERROR", f"Referenced PDF '{fn}' does not exist in ingested /input/.", src_loc)
                continue
            pc = pdf_page_counts.get(rf)
            if pc and (pno < 1 or pno > pc):
                add_err("INVALID_LOCATOR_ERROR", f"PDF page locator '{m.group(0)}' out of valid range [1, {pc}].", src_loc)

    checks["locators_checked"] = locators_checked

    # -----------------------------------------------------------------------
    # 5. Anti-Premature-Certainty & Differential Hypothesis Audit
    # -----------------------------------------------------------------------
    has_log_corroboration = any(
        h.get("epistemic_status") == "LOG_CORROBORATED_NEEDS_CONFIRMATION"
        for h in diagnosis.get("differential_hypotheses", [])
    )

    for src_loc, text in all_prose_blocks:
        for sent in re.split(r"[\n\r]+|(?<=[.!?。！？])\s+", text):
            s = sent.strip()
            if not s or len(s) < 10:
                continue
            if NEGATION_GUARD_RE.search(s):
                continue
            for pat in PREMATURE_CERTAINTY_PATTERNS:
                if pat.search(s):
                    if "[HYPOTHESIS_UNCONFIRMED]" not in s and not has_log_corroboration:
                        add_err(
                            "PREMATURE_CAUSAL_CERTAINTY_ERROR",
                            f"Unverified root cause claimed with premature certainty: '{s[:160]}'",
                            src_loc,
                        )
                        break

    # Require >= 2 competing hypotheses when anomalies/QC failures exist
    needs_diff_diag = has_anomalies or diagnosis["summary_counts"]["control_qc_failures"] > 0 or diagnosis["summary_counts"]["drift_signals_detected"] > 0
    if needs_diff_diag:
        hyps = result_data.get("differential_hypotheses") or result_data.get("root_causes") or result_data.get("possible_causes") or []
        if isinstance(hyps, list) and len(hyps) < 2:
            add_err(
                "INSUFFICIENT_DIFFERENTIAL_HYPOTHESES",
                f"Anomalies/QC issues exist, but fewer than 2 competing root-cause hypotheses were provided ({len(hyps)}).",
                "result.json#differential_hypotheses",
            )
        checks_list = result_data.get("verification_checklist") or result_data.get("verification_steps") or []
        if isinstance(checks_list, list) and len(checks_list) < 1:
            add_err(
                "MISSING_VERIFICATION_STEPS",
                "Anomalies/QC issues exist, but no executable verification steps were provided.",
                "result.json#verification_checklist",
            )

    # -----------------------------------------------------------------------
    # 6. Anti-Fabrication Audit (No Invented Reruns / Wet Measurements / Scores)
    # -----------------------------------------------------------------------
    # Build lowercase corpus of raw log texts so quoting an existing log line is allowed
    existing_log_corpus = "\n".join(
        ev["text"].lower() for lr in index.get("logs", []) for ev in lr.get("events", [])
    )
    for src_loc, text in all_prose_blocks:
        for sent in re.split(r"[\n\r]+|(?<=[.!?。！？])\s+", text):
            s = sent.strip()
            if not s or len(s) < 10:
                continue
            if NEGATION_GUARD_RE.search(s):
                continue
            for pat in FABRICATED_RERUN_PATTERNS:
                m = pat.search(s)
                if m:
                    # Check if verbatim phrase actually came from an input log
                    if m.group(0).lower() in existing_log_corpus:
                        continue
                    add_err(
                        "FABRICATED_RERUN_OR_DATA_ERROR",
                        f"Deliverable claims post-hoc rerun, newly measured lab data, or invented benchmark score not present in /input/: '{s[:160]}'",
                        src_loc,
                    )
                    break

    # -----------------------------------------------------------------------
    # 7. Ambiguity Preservation Check
    # -----------------------------------------------------------------------
    src_ambs = index.get("ambiguities", [])
    if src_ambs:
        unc_text = json.dumps(result_data.get("uncertainty", ""), ensure_ascii=False) + "\n" + (report_md_text or "")
        if not re.search(r"AMBIGUOUS_UNIT_OR_METHOD|NOT_REPORTED|UNREADABLE|unit|ambigui|threshold|control|单位|阈值|对照|缺失", unc_text, re.I):
            add_warn(
                "AMBIGUITY_NOT_ACKNOWLEDGED",
                f"Script 1 detected {len(src_ambs)} source ambiguity item(s), but uncertainty/report does not clearly mention preserved ambiguities.",
                "result.json#uncertainty",
            )

    status = "PASS" if len(errors) == 0 else "FAIL"
    return {
        "schema_version": "1.0.0",
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "case_id": actual_case_id,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def main():
    ap = argparse.ArgumentParser(description="Strict independent grounding & epistemic verifier for experimental anomaly diagnosis.")
    ap.add_argument("--index", required=True, help="Path to exp_data_index.json (Script 1)")
    ap.add_argument("--diagnosis", required=True, help="Path to anomaly_report.json (Script 2)")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json")
    ap.add_argument("--report-md", default=None, help="Optional path to Markdown report")
    ap.add_argument("--out", required=True, help="Output path for verification_report.json")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any verification error is found")
    args = ap.parse_args()

    with open(args.index, "r", encoding="utf-8") as f:
        index = json.load(f)
    with open(args.diagnosis, "r", encoding="utf-8") as f:
        diagnosis = json.load(f)
    with open(args.result_json, "r", encoding="utf-8") as f:
        result_data = json.load(f)

    case_data = None
    if args.case_json and os.path.isfile(args.case_json):
        with open(args.case_json, "r", encoding="utf-8-sig") as f:
            case_data = json.load(f)

    report_md_text = None
    if args.report_md and os.path.isfile(args.report_md):
        with open(args.report_md, "r", encoding="utf-8") as f:
            report_md_text = f.read()

    ver = verify_deliverables(index, diagnosis, result_data, case_data=case_data, report_md_text=report_md_text)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(ver, f, ensure_ascii=False, indent=2)

    print(
        f"[diagnosis_grounding_verify] {ver['status']} | errors={ver['error_count']} | "
        f"warnings={ver['warning_count']} | locators_checked={ver['checks']['locators_checked']} -> {args.out}"
    )
    if ver["errors"]:
        for e in ver["errors"][:15]:
            print(f"  ERROR [{e['code']}] ({e.get('locator')}): {e['detail']}")
    if args.strict and ver["status"] != "PASS":
        sys.exit(1)


if __name__ == "__main__":
    main()
