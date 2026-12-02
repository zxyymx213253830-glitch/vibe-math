#!/usr/bin/env python3
"""Stage 5: Independent strict verifier for scientific code execution, output artifacts,
numerical grounding, visual previews, and Harbor output_contract compliance.

Pure Python 3.8+ standard-library baseline. Cross-checks /app/output/result.json
(and optional report.md) against:
  - /input/case.json (verbatim case_id & required output_contract fields)
  - /app/work/env_data_index.json (raw input profiles & SHA-256 provenance)
  - /app/work/exec_manifest.json (actual executed scripts, exit codes, AST audit, determinism)
  - Actual files on disk under /app/output (independent NaN/Inf & PNG/PDF inspection)
"""

import argparse
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

NON_FINITE_STRINGS = {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}
VALID_STATUSES = {"completed", "partial", "failed", "blocked", "in_progress"}

# Path segments in result.json that are structural metadata rather than scientific metrics
SKIP_KEY_SEGMENTS = {
    "schema_version",
    "version",
    "change_records",
    "timestamp",
    "timestamp_utc",
    "created_at",
    "updated_at",
    "started_at_utc",
    "finished_at_utc",
    "duration_seconds",
    "elapsed_seconds",
    "runtime_seconds",
    "size_bytes",
    "width",
    "height",
    "dpi",
    "bit_depth",
    "color_type",
    "line",
    "col",
    "port",
    "seed",
    "exit_code",
    "returncode",
    "step",
    "steps",
    "order",
    "rank",
    "index",
    "cid",
    "pk_position",
    "timeout",
    "timeout_seconds",
    "max_requests",
    "budget",
    "year",
    "http_status",
    "run_count",
}

EDITABLE_VISUAL_EXTS = {".svg", ".pptx", ".docx", ".xlsx", ".html", ".htm", ".drawio"}
PLOT_KEY_HINTS = ("plot", "plots", "figure", "figures", "chart", "charts", "image", "images", "visual", "preview")

REPORT_METRIC_PATTERN = re.compile(
    r"(?i)\b(mean|median|std|sd|variance|var|r2|r\^2|r_squared|adj_r2|rmse|mae|mse|slope|intercept|"
    r"p_value|p-value|pvalue|t_stat|t-stat|f_stat|f-stat|chi2|pearson_r|spearman_rho|corr|correlation|"
    r"accuracy|precision|recall|f1|auc|aic|bic|n_rows|n_samples|row_count|duplicates|missing_count|"
    r"outliers|residual_norm|max_abs_err|rel_err)\b"
    r"\s*(?:=|:|≈|~|is|of)\s*`?([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(%?)`?"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_required_contract_fields(case_data: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    oc = case_data.get("output_contract")
    required_fields: List[str] = []
    expected_artifacts: List[str] = []

    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            for item in oc["required_fields"]:
                if isinstance(item, str):
                    required_fields.append(item)
                elif isinstance(item, dict) and isinstance(item.get("name"), str):
                    required_fields.append(item["name"])
        if isinstance(oc.get("required"), list):
            for item in oc["required"]:
                if isinstance(item, str) and item not in required_fields:
                    required_fields.append(item)
        if isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str) and item not in required_fields:
                    required_fields.append(item)
                elif isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("required", True):
                    if item["name"] not in required_fields:
                        required_fields.append(item["name"])
        elif isinstance(oc.get("fields"), dict):
            for k, v in oc["fields"].items():
                if not (isinstance(v, dict) and v.get("required") is False):
                    if str(k) not in required_fields:
                        required_fields.append(str(k))
        if isinstance(oc.get("schema"), dict):
            sch = oc["schema"]
            if isinstance(sch.get("required"), list):
                for item in sch["required"]:
                    if isinstance(item, str) and item not in required_fields:
                        required_fields.append(item)
            elif isinstance(sch.get("properties"), dict) and not required_fields:
                for k in sch["properties"].keys():
                    if str(k) not in required_fields:
                        required_fields.append(str(k))
        if isinstance(oc.get("properties"), dict) and not required_fields:
            for k in oc["properties"].keys():
                if str(k) not in required_fields:
                    required_fields.append(str(k))
        for art_key in ("expected_artifacts", "artifacts", "required_files", "files"):
            val = oc.get(art_key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        expected_artifacts.append(item)
                    elif isinstance(item, dict) and isinstance(item.get("path"), str):
                        expected_artifacts.append(item["path"])
        if not required_fields:
            meta_keys = {
                "version",
                "format",
                "description",
                "notes",
                "expected_artifacts",
                "artifacts",
                "required_files",
                "files",
                "optional_fields",
                "result_file",
                "output_file",
            }
            for k in oc.keys():
                if k not in meta_keys:
                    required_fields.append(str(k))
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                required_fields.append(item)
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                required_fields.append(item["name"])

    for base_key in ("case_id", "status", "sources", "uncertainty", "change_records"):
        if base_key not in required_fields:
            required_fields.append(base_key)

    return required_fields, expected_artifacts


def check_png_valid(path: Path) -> Tuple[bool, Dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return False, {"error": str(exc)}
    if len(raw) < 100 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return False, {"error": "Invalid PNG signature or truncated header", "size_bytes": len(raw)}
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    ok = width >= 50 and height >= 50
    return ok, {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "size_bytes": len(raw),
    }


def check_pdf_valid(path: Path) -> Tuple[bool, Dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return False, {"error": str(exc)}
    has_hdr = raw.startswith(b"%PDF-")
    has_eof = b"%%EOF" in raw[-1024:] if len(raw) >= 5 else False
    ok = has_hdr and has_eof and len(raw) > 100
    return ok, {"has_header": has_hdr, "has_eof": has_eof, "size_bytes": len(raw)}


def scan_json_for_non_finite(obj: Any, prefix: str, out: List[str]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if not math.isfinite(float(obj)):
            out.append(prefix or "$")
    elif isinstance(obj, str):
        if obj.strip().lower() in NON_FINITE_STRINGS:
            out.append(prefix or "$")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            scan_json_for_non_finite(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            scan_json_for_non_finite(v, f"{prefix}[{i}]", out)


def collect_json_numbers(
    obj: Any,
    prefix: str,
    pool: List[float],
    named: Dict[str, List[Tuple[float, str]]],
    source_tag: str,
) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        fv = float(obj)
        if math.isfinite(fv):
            pool.append(fv)
            leaf = prefix.split(".")[-1]
            leaf = re.sub(r"\[\d+\]$", "", leaf).lower()
            if leaf:
                named.setdefault(leaf, []).append((fv, f"{source_tag}:{prefix}"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{prefix}.{k}" if prefix else str(k)
            collect_json_numbers(v, nxt, pool, named, source_tag)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            nxt = f"{prefix}[{i}]"
            collect_json_numbers(v, nxt, pool, named, source_tag)


def collect_csv_numbers_and_non_finite(
    path: Path,
    pool: List[float],
    named: Dict[str, List[Tuple[float, str]]],
    source_tag: str,
) -> List[Dict[str, Any]]:
    non_finite: List[Dict[str, Any]] = []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    rows = list(csv.reader(text.splitlines(), delimiter=delim))
    if not rows:
        return non_finite
    headers = rows[0]
    data_rows = rows[1:]
    pool.append(float(len(data_rows)))
    pool.append(float(len(headers)))

    for ci, col in enumerate(headers):
        col_vals: List[float] = []
        for ri, row in enumerate(data_rows):
            raw = row[ci].strip() if ci < len(row) else ""
            low = raw.lower()
            if low in NON_FINITE_STRINGS:
                non_finite.append({"file": source_tag, "row": ri + 2, "column": col, "raw": raw})
                continue
            if not raw:
                continue
            try:
                fv = float(raw)
                if not math.isfinite(fv):
                    non_finite.append({"file": source_tag, "row": ri + 2, "column": col, "raw": raw})
                else:
                    col_vals.append(fv)
            except ValueError:
                pass
        if col_vals:
            pool.extend(col_vals[:5000])
            s = sorted(col_vals)
            n = len(s)
            mean = sum(s) / n
            std = math.sqrt(sum((x - mean) ** 2 for x in s) / (n - 1)) if n > 1 else 0.0
            med = s[n // 2] if n % 2 == 1 else 0.5 * (s[n // 2 - 1] + s[n // 2])
            for stat_val in (float(n), s[0], s[-1], mean, std, med, sum(s)):
                pool.append(stat_val)
            # If CSV has key-value style metric column (2 columns: metric, value)
            if len(headers) == 2 and ci == 1:
                for row in data_rows:
                    if len(row) >= 2:
                        k = row[0].strip().lower()
                        try:
                            fv = float(row[1].strip())
                            if math.isfinite(fv) and k:
                                named.setdefault(k, []).append((fv, f"{source_tag}:{k}"))
                        except ValueError:
                            pass
    return non_finite


def precision_tolerance(val: float, raw_token: Optional[str] = None, is_int: bool = False) -> float:
    if is_int:
        return 1e-9
    if raw_token is not None:
        tok = raw_token.strip().lstrip("+-")
        if "e" in tok.lower():
            mant, exp_s = re.split(r"[eE]", tok, maxsplit=1)
            exp = int(exp_s)
            dec = len(mant.split(".")[1]) if "." in mant else 0
            return max(1e-12, 0.55 * (10.0 ** (exp - dec)))
        if "." in tok:
            dec = len(tok.split(".")[1])
            return max(1e-9, 0.55 * (10.0 ** (-dec)))
        return 1e-9
    # Infer precision from Python float repr
    rep = f"{val:.12g}"
    if "e" in rep or "E" in rep:
        return max(1e-12, 1e-5 * abs(val))
    if "." in rep:
        dec = len(rep.split(".")[1])
        if dec <= 6:
            return max(1e-9, 0.55 * (10.0 ** (-dec)))
    return max(1e-7, 1e-5 * abs(val))


def matches_pool(
    val: float,
    pool: List[float],
    tol: float,
    allow_percent: bool = False,
    allow_trailing_zero_round: bool = False,
) -> Tuple[bool, Optional[float]]:
    best_dist = float("inf")
    nearest: Optional[float] = None
    candidates = [val]
    if allow_percent:
        candidates.append(val / 100.0)
        candidates.append(val * 100.0)
    for cand in candidates:
        cand_tol = tol if cand == val else (tol / 100.0 if cand == val / 100.0 else tol * 100.0)
        is_exact_float_int = allow_trailing_zero_round and math.isfinite(cand) and cand == math.trunc(cand)
        for gt in pool:
            dist = abs(cand - gt)
            if dist <= max(cand_tol, 1e-7 * max(1.0, abs(gt))):
                return True, gt
            if is_exact_float_int and dist <= 0.0055:
                # JSON drops trailing zeros (e.g. round(0.99996743, 4) -> 1.0); accept exact rounding at d in 2..6
                if any(math.isclose(round(gt, d), cand, rel_tol=0.0, abs_tol=1e-12) for d in (2, 3, 4, 5, 6)):
                    return True, gt
            if dist < best_dist:
                best_dist = dist
                nearest = gt
    return False, nearest


def should_skip_path(path_parts: List[str]) -> bool:
    for seg in path_parts:
        clean = re.sub(r"\[\d+\]$", "", seg).lower()
        if clean in SKIP_KEY_SEGMENTS:
            return True
    return False


def walk_result_metrics(
    obj: Any,
    parts: List[str],
    out: List[Tuple[str, str, Any]],
) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if should_skip_path(parts):
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(float(obj)):
            full = ".".join(parts)
            leaf = re.sub(r"\[\d+\]$", "", parts[-1]).lower() if parts else ""
            out.append((full, leaf, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            walk_result_metrics(v, parts + [str(k)], out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if parts:
                nxt = parts[:-1] + [f"{parts[-1]}[{i}]"]
            else:
                nxt = [f"[{i}]"]
            walk_result_metrics(v, nxt, out)


def extract_referenced_paths(obj: Any, parent_key: str, out: List[Tuple[str, str]]) -> None:
    file_ext_re = re.compile(
        r"\.(?:csv|tsv|json|jsonl|png|pdf|svg|py|sql|md|txt|xlsx|docx|pptx|html|htm|db|sqlite|sqlite3|npy|npz|parquet)$",
        re.I,
    )
    if isinstance(obj, str):
        s = obj.strip()
        if s and len(s) < 300 and "\n" not in s and file_ext_re.search(s):
            if not s.startswith(("http://", "https://")):
                out.append((parent_key, s))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{parent_key}.{k}" if parent_key else str(k)
            # Skip raw input source pointers when checking generated output artifacts
            if k.lower() in ("sources", "input_files", "inputs"):
                continue
            extract_referenced_paths(v, nxt, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            extract_referenced_paths(v, f"{parent_key}[{i}]", out)


def resolve_artifact_path(raw_path: str, output_dir: Path, work_dir: Optional[Path]) -> Optional[Path]:
    p = Path(raw_path)
    if p.is_file():
        return p.resolve()
    cand_out = output_dir / raw_path
    if cand_out.is_file():
        return cand_out.resolve()
    cand_name = output_dir / p.name
    if cand_name.is_file():
        return cand_name.resolve()
    if work_dir:
        cand_w = work_dir / raw_path
        if cand_w.is_file():
            return cand_w.resolve()
        cand_wn = work_dir / p.name
        if cand_wn.is_file():
            return cand_wn.resolve()
    return None


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 5 independent strict verifier for scientific code execution and output grounding."
    )
    ap.add_argument("--case-json", default="/input/case.json", help="Path to /input/case.json.")
    ap.add_argument("--input-index", default="/app/work/env_data_index.json", help="Path to env_data_index.json.")
    ap.add_argument("--exec-manifest", default="/app/work/exec_manifest.json", help="Path to exec_manifest.json.")
    ap.add_argument("--result-json", default="/app/output/result.json", help="Path to final /app/output/result.json.")
    ap.add_argument("--output-dir", default="/app/output", help="Output directory containing generated tables, metrics, and plots.")
    ap.add_argument("--report", default=None, help="Optional Markdown/text report path to audit numeric claims.")
    ap.add_argument("--out-report", default="/app/work/verify_report.json", help="Destination path for verify_report.json.")
    ap.add_argument("--require-determinism", action="store_true", help="Fail if --check-determinism was not executed.")
    ap.add_argument("--require-plot-preview", action="store_true", help="Require at least one valid rendered PNG or PDF preview in --output-dir.")
    ap.add_argument("--strict", action="store_true", help="Return exit code 1 if any verification error is detected.")
    args = ap.parse_args()

    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks_summary: Dict[str, Any] = {}

    case_path = Path(args.case_json)
    input_index_path = Path(args.input_index)
    manifest_path = Path(args.exec_manifest)
    result_path = Path(args.result_json)
    output_dir = Path(args.output_dir)
    out_report_path = Path(args.out_report)
    work_dir = manifest_path.parent if manifest_path.parent.exists() else None

    def add_err(code: str, message: str, **extra: Any) -> None:
        item = {"code": code, "message": message}
        item.update(extra)
        errors.append(item)

    def add_warn(code: str, message: str, **extra: Any) -> None:
        item = {"code": code, "message": message}
        item.update(extra)
        warnings.append(item)

    # 1. Load case.json
    case_data: Dict[str, Any] = {}
    expected_case_id: Optional[str] = None
    required_fields: List[str] = ["case_id", "status", "sources", "uncertainty", "change_records"]
    expected_artifacts: List[str] = []
    if case_path.is_file():
        try:
            case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
            expected_case_id = case_data.get("case_id")
            required_fields, expected_artifacts = extract_required_contract_fields(case_data)
        except Exception as exc:
            add_err("CASE_JSON_INVALID", f"Failed to parse case.json: {exc}")
    else:
        add_warn("CASE_JSON_NOT_FOUND", f"case.json not found at {case_path}; contract check limited to Harbor base fields.")

    # 2. Load result.json & validate contract
    result_data: Optional[Dict[str, Any]] = None
    if not result_path.is_file():
        add_err("MISSING_RESULT_JSON", f"Final result.json missing at {result_path}")
    else:
        try:
            parsed_res = json.loads(result_path.read_text(encoding="utf-8-sig"))
            if not isinstance(parsed_res, dict):
                add_err("INVALID_RESULT_JSON_ROOT", "result.json root must be a JSON object.")
            else:
                result_data = parsed_res
        except Exception as exc:
            add_err("INVALID_RESULT_JSON", f"result.json is not valid JSON: {exc}")

    result_status = "unknown"
    if result_data is not None:
        # Non-finite sweep inside result.json itself
        res_nf: List[str] = []
        scan_json_for_non_finite(result_data, "", res_nf)
        if res_nf:
            add_err("NON_FINITE_OUTPUT_VALUE", f"Non-finite values in result.json: {res_nf[:10]}", paths=res_nf[:10])

        # case_id verbatim match
        if expected_case_id is not None and result_data.get("case_id") != expected_case_id:
            add_err(
                "CASE_ID_MISMATCH",
                f"result.json case_id={result_data.get('case_id')!r} != expected {expected_case_id!r}",
            )

        # status check
        result_status = str(result_data.get("status", "")).strip()
        if result_status not in VALID_STATUSES:
            add_err("INVALID_STATUS", f"result.json status={result_status!r} not in {sorted(VALID_STATUSES)}")
        elif result_status == "in_progress":
            add_err("UNFINISHED_CHECKPOINT", "result.json still has status='in_progress' (checkpoint not finalized).")
        elif result_status in ("partial", "failed", "blocked"):
            unc = result_data.get("uncertainty")
            if not unc or (isinstance(unc, list) and len(unc) == 0):
                add_err(
                    "MISSING_PARTIAL_LIMITATIONS",
                    f"status='{result_status}' requires non-empty uncertainty/limitations explanation.",
                )

        # output_contract required fields
        missing_fields = [f for f in required_fields if f not in result_data]
        if missing_fields:
            add_err(
                "MISSING_CONTRACT_FIELD",
                f"Missing required output_contract field(s) in result.json: {missing_fields}",
                missing_fields=missing_fields,
            )
        if result_status == "completed":
            pending_fields = [
                f for f in required_fields if result_data.get(f) == "[PENDING_EXECUTION]"
            ]
            if pending_fields:
                add_err(
                    "PENDING_PLACEHOLDER_IN_COMPLETED",
                    f"Field(s) still contain '[PENDING_EXECUTION]' despite status='completed': {pending_fields}",
                )

    # 3. Load and verify exec_manifest.json (execution provenance & anti-masking)
    manifest: Optional[Dict[str, Any]] = None
    executed_artifacts_by_abs: Dict[str, Dict[str, Any]] = {}
    pool_values: List[float] = []
    named_metrics: Dict[str, List[Tuple[float, str]]] = {}
    result_matches_unmodified_script_output = False

    if not manifest_path.is_file():
        add_err("MISSING_EXECUTION_MANIFEST", f"exec_manifest.json missing at {manifest_path}; no execution proof.")
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            add_err("INVALID_EXECUTION_MANIFEST", f"exec_manifest.json invalid JSON: {exc}")

    if manifest is not None:
        runs = manifest.get("runs")
        if not isinstance(runs, list) or not runs:
            add_err("NO_SCRIPT_EXECUTED", "exec_manifest.json contains zero execution runs.")
        else:
            latest = manifest.get("latest_run") or runs[-1]
            any_executed = any(bool(r.get("executed")) for r in runs)
            if not any_executed:
                add_err("NO_SCRIPT_EXECUTED", "No script was actually executed in exec_manifest.json.")

            # Verify latest run static audit, script integrity, exit code, immutability, determinism
            sp_raw = latest.get("script_path")
            if sp_raw:
                sp = Path(sp_raw)
                if not sp.is_file():
                    add_err("EXECUTED_SCRIPT_MISSING", f"Executed script no longer exists on disk: {sp}")
                elif latest.get("script_sha256") and sha256_file(sp) != latest.get("script_sha256"):
                    add_err(
                        "SCRIPT_MODIFIED_AFTER_EXECUTION",
                        f"Script SHA-256 changed after execution: {sp.name}; re-run via repro_exec_runner.py.",
                    )

            sa = latest.get("static_audit", {})
            if sa and not sa.get("passed", True):
                add_err(
                    "STATIC_AUDIT_VIOLATION",
                    f"Latest executed script failed static AST audit: {[e.get('code') for e in sa.get('errors', [])]}",
                    static_errors=sa.get("errors", []),
                )

            exit_code = latest.get("exit_code")
            timed_out = bool(latest.get("timed_out"))
            if result_status == "completed" and (exit_code != 0 or timed_out or not latest.get("executed")):
                add_err(
                    "MASKED_EXECUTION_FAILURE",
                    f"result.json claims status='completed' but latest run had executed={latest.get('executed')}, "
                    f"exit_code={exit_code}, timed_out={timed_out}.",
                )

            immut = latest.get("input_immutability_check", {})
            if immut.get("checked") and not immut.get("passed"):
                add_err(
                    "INPUT_MUTATED",
                    f"Input files were mutated during script execution: {immut.get('mutated_files')}",
                )

            det = latest.get("determinism", {})
            if det.get("checked"):
                if not det.get("passed"):
                    add_err(
                        "DETERMINISM_FAILED",
                        f"2-run determinism check failed; drifted={det.get('drifted_artifacts')}, "
                        f"stdout_identical={det.get('stdout_identical')}",
                    )
            elif args.require_determinism:
                add_err("DETERMINISM_NOT_CHECKED", "Determinism verification was required but not run.")
            else:
                add_warn("DETERMINISM_NOT_CHECKED", "Run repro_exec_runner.py with --check-determinism for bit-identical proof.")

            # Seed & run metadata into pool
            if isinstance(latest.get("seed"), (int, float)):
                pool_values.append(float(latest["seed"]))

            # Collect executed artifacts across all successful runs
            res_abs_norm = os.path.normcase(str(result_path.resolve())) if result_path.exists() else ""
            for r in runs:
                if not r.get("executed") or r.get("exit_code") != 0:
                    continue
                for art in r.get("artifacts", []):
                    ap = art.get("abs_path")
                    if not ap:
                        continue
                    if art.get("change_status") not in ("created", "modified"):
                        continue
                    ap_norm = os.path.normcase(ap)
                    executed_artifacts_by_abs[ap_norm] = art
                    if res_abs_norm and ap_norm == res_abs_norm:
                        if result_path.is_file() and art.get("sha256") == sha256_file(result_path):
                            result_matches_unmodified_script_output = True

    # 4. Load env_data_index.json (raw input profiles into ground-truth pool + data quality awareness)
    input_alerts: List[Dict[str, Any]] = []
    task_requires_plot = False
    if input_index_path.is_file():
        try:
            idx = json.loads(input_index_path.read_text(encoding="utf-8-sig"))
            input_alerts = idx.get("data_quality_alerts", [])
            task_sig = idx.get("task", {}).get("analysis", {}).get("signals", {})
            task_requires_plot = bool(task_sig.get("requires_visualization"))
            for fe in idx.get("files", []):
                prof = fe.get("profile", {})
                rel = fe.get("rel_path", "input")
                if prof.get("kind") == "tabular":
                    for k in ("n_rows", "n_cols", "exact_duplicate_rows", "total_missing_cells", "total_non_finite_cells"):
                        if isinstance(prof.get(k), (int, float)):
                            pool_values.append(float(prof[k]))
                    for c in prof.get("columns", []):
                        for ck in ("missing_count", "missing_rate", "non_finite_count", "unique_non_missing"):
                            if isinstance(c.get(ck), (int, float)):
                                pool_values.append(float(c[ck]))
                        ns = c.get("numeric_summary")
                        if isinstance(ns, dict):
                            for nv in ns.values():
                                if isinstance(nv, (int, float)) and math.isfinite(float(nv)):
                                    pool_values.append(float(nv))
                elif prof.get("kind") == "sqlite":
                    for t in prof.get("tables", []):
                        for tk in ("n_rows", "n_cols", "exact_duplicate_rows"):
                            if isinstance(t.get(tk), (int, float)):
                                pool_values.append(float(t[tk]))
                        for c in t.get("columns", []):
                            for ck in ("null_count", "empty_string_count", "distinct_count", "numeric_min", "numeric_max"):
                                if isinstance(c.get(ck), (int, float)) and math.isfinite(float(c[ck])):
                                    pool_values.append(float(c[ck]))
        except Exception as exc:
            add_warn("INPUT_INDEX_PARSE_ERROR", f"Could not parse env_data_index.json: {exc}")
    else:
        add_warn("INPUT_INDEX_MISSING", f"env_data_index.json not found at {input_index_path}.")

    # 5. Independent on-disk scan of --output-dir (NaN/Inf sweep, plot preview validation, executed numeric pool)
    valid_png_previews: List[str] = []
    valid_pdf_previews: List[str] = []
    editable_visuals: List[str] = []
    checked_artifacts: List[Dict[str, Any]] = []
    res_resolved = result_path.resolve() if result_path.exists() else None
    report_resolved = Path(args.report).resolve() if args.report and Path(args.report).exists() else None

    if output_dir.is_dir():
        for root, dirnames, filenames in os.walk(output_dir):
            dirnames.sort()
            filenames.sort()
            for fn in filenames:
                fp = Path(root) / fn
                if fp.is_symlink():
                    continue
                rel = fp.relative_to(output_dir).as_posix()
                ext = fp.suffix.lower()
                is_result_self = res_resolved is not None and fp.resolve() == res_resolved
                is_report_self = report_resolved is not None and fp.resolve() == report_resolved
                fp_abs = os.path.normcase(str(fp.resolve()))
                was_executed_artifact = fp_abs in executed_artifacts_by_abs

                if ext == ".json" and not is_result_self:
                    try:
                        parsed = json.loads(fp.read_text(encoding="utf-8-sig"))
                        nf_paths: List[str] = []
                        scan_json_for_non_finite(parsed, "", nf_paths)
                        if nf_paths:
                            add_err(
                                "NON_FINITE_OUTPUT_VALUE",
                                f"Non-finite JSON value(s) in output artifact {rel}: {nf_paths[:10]}",
                            )
                        if was_executed_artifact:
                            # Verify integrity against manifest SHA-256 before trusting into ground-truth pool
                            rec_sha = executed_artifacts_by_abs[fp_abs].get("sha256")
                            cur_sha = sha256_file(fp)
                            if rec_sha and cur_sha != rec_sha:
                                add_err(
                                    "TAMPERED_OUTPUT_ARTIFACT",
                                    f"Executed artifact {rel} SHA-256 changed after execution.",
                                )
                            else:
                                collect_json_numbers(parsed, "", pool_values, named_metrics, rel)
                        checked_artifacts.append({"rel_path": rel, "kind": "json", "executed": was_executed_artifact})
                    except Exception as exc:
                        add_err("INVALID_OUTPUT_JSON", f"Output JSON {rel} is invalid: {exc}")

                elif ext in (".csv", ".tsv"):
                    nf_cells = collect_csv_numbers_and_non_finite(
                        fp,
                        pool_values if was_executed_artifact else [],
                        named_metrics if was_executed_artifact else {},
                        rel,
                    )
                    if nf_cells:
                        add_err(
                            "NON_FINITE_OUTPUT_VALUE",
                            f"Non-finite cell(s) (NaN/Inf) detected in output table {rel}: {nf_cells[:5]}",
                            cells=nf_cells[:10],
                        )
                    checked_artifacts.append({"rel_path": rel, "kind": "tabular", "executed": was_executed_artifact})

                elif ext == ".png":
                    ok, meta = check_png_valid(fp)
                    if ok:
                        valid_png_previews.append(rel)
                    else:
                        add_err("INVALID_OR_MISSING_PLOT_PREVIEW", f"Invalid PNG preview {rel}: {meta}")
                    checked_artifacts.append({"rel_path": rel, "kind": "png", "valid": ok, **meta})

                elif ext == ".pdf":
                    ok, meta = check_pdf_valid(fp)
                    if ok:
                        valid_pdf_previews.append(rel)
                    else:
                        add_err("INVALID_OR_MISSING_PLOT_PREVIEW", f"Invalid PDF preview {rel}: {meta}")
                    checked_artifacts.append({"rel_path": rel, "kind": "pdf", "valid": ok, **meta})

                elif ext in EDITABLE_VISUAL_EXTS and not is_report_self:
                    editable_visuals.append(rel)
                    checked_artifacts.append({"rel_path": rel, "kind": "editable_visual"})

    # 6. Verify all artifact paths referenced in result.json and expected_artifacts in case.json
    referenced_plots = False
    if result_data is not None:
        ref_paths: List[Tuple[str, str]] = []
        extract_referenced_paths(result_data, "", ref_paths)
        for key_path, raw_p in ref_paths:
            low_k = key_path.lower()
            if any(h in low_k for h in PLOT_KEY_HINTS) or raw_p.lower().endswith((".png", ".pdf", ".svg")):
                referenced_plots = True
            resolved = resolve_artifact_path(raw_p, output_dir, work_dir)
            if resolved is None:
                err_code = (
                    "INVALID_OR_MISSING_PLOT_PREVIEW"
                    if raw_p.lower().endswith((".png", ".pdf", ".svg"))
                    else "MISSING_REFERENCED_ARTIFACT"
                )
                add_err(err_code, f"Artifact referenced at result.json:{key_path} not found: {raw_p}")
            else:
                if resolved.stat().st_size == 0:
                    add_err("EMPTY_ARTIFACT", f"Referenced artifact is 0 bytes: {raw_p}")
                if raw_p.lower().endswith(".png"):
                    ok, meta = check_png_valid(resolved)
                    if not ok:
                        add_err("INVALID_OR_MISSING_PLOT_PREVIEW", f"Referenced PNG {raw_p} failed validation: {meta}")
                elif raw_p.lower().endswith(".pdf"):
                    ok, meta = check_pdf_valid(resolved)
                    if not ok:
                        add_err("INVALID_OR_MISSING_PLOT_PREVIEW", f"Referenced PDF {raw_p} failed validation: {meta}")

        # Check explicit plot/figure fields even if empty list when plot expected
        for pk in ("plots", "figures", "charts", "previews"):
            if pk in result_data and isinstance(result_data[pk], list) and len(result_data[pk]) > 0:
                referenced_plots = True

    for exp_art in expected_artifacts:
        if resolve_artifact_path(exp_art, output_dir, work_dir) is None:
            add_err("MISSING_EXPECTED_CONTRACT_ARTIFACT", f"Contract expected artifact not found: {exp_art}")

    # Visual / editable preview gate
    need_preview = (
        args.require_plot_preview
        or len(editable_visuals) > 0
        or referenced_plots
        or any(a.lower().endswith((".png", ".pdf")) for a in expected_artifacts)
    )
    if need_preview and not (valid_png_previews or valid_pdf_previews):
        add_err(
            "INVALID_OR_MISSING_PLOT_PREVIEW",
            "Plots or editable visual artifacts were declared/required, but no valid rendered PNG/PDF preview exists in output-dir.",
        )
    elif task_requires_plot and not (valid_png_previews or valid_pdf_previews) and result_status == "completed":
        add_warn(
            "NO_RENDERED_PLOT_PREVIEW",
            "task.md mentions visualization/plots, but no rendered PNG/PDF preview was found in output-dir.",
        )

    # 7. Numeric Grounding Audit on result.json
    grounded_count = 0
    ungrounded_metrics: List[Dict[str, Any]] = []
    if result_data is not None:
        if not result_matches_unmodified_script_output:
            metric_entries: List[Tuple[str, str, Any]] = []
            walk_result_metrics(result_data, [], metric_entries)
            for key_path, leaf, raw_val in metric_entries:
                is_int = isinstance(raw_val, int) and not isinstance(raw_val, bool)
                fv = float(raw_val)
                tol = precision_tolerance(fv, is_int=is_int)
                allow_pct = any(tok in key_path.lower() for tok in ("pct", "percent", "rate", "ratio"))

                # Direct named-key conflict check first
                if leaf in named_metrics:
                    leaf_vals = [pair[0] for pair in named_metrics[leaf]]
                    leaf_ok, leaf_nearest = matches_pool(
                        fv,
                        leaf_vals,
                        tol,
                        allow_percent=allow_pct,
                        allow_trailing_zero_round=(not is_int),
                    )
                    if not leaf_ok:
                        ungrounded_metrics.append(
                            {
                                "location": f"result.json:{key_path}",
                                "reported": raw_val,
                                "nearest_executed_for_key": leaf_nearest,
                                "reason": "NAMED_METRIC_CONFLICT",
                            }
                        )
                        add_err(
                            "NAMED_METRIC_CONFLICT",
                            f"result.json:{key_path}={raw_val} conflicts with executed artifact value "
                            f"{leaf_nearest} for key '{leaf}'.",
                        )
                        continue

                ok, nearest = matches_pool(
                    fv,
                    pool_values,
                    tol,
                    allow_percent=allow_pct,
                    allow_trailing_zero_round=(not is_int),
                )
                if ok:
                    grounded_count += 1
                else:
                    ungrounded_metrics.append(
                        {
                            "location": f"result.json:{key_path}",
                            "reported": raw_val,
                            "nearest_executed": nearest,
                            "reason": "UNGROUNDED_OR_FABRICATED_METRIC",
                        }
                    )
                    add_err(
                        "UNGROUNDED_OR_FABRICATED_METRIC",
                        f"result.json:{key_path}={raw_val} does not match any executed output or input profile value "
                        f"(nearest={nearest}).",
                    )
        else:
            add_warn(
                "DIRECT_SCRIPT_RESULT_JSON",
                "result.json was written directly by the executed script without a separate metrics JSON; "
                "recommended pattern is writing analysis_metrics.json + result.json for dual-artifact verification.",
            )

    # 8. Optional report.md numeric grounding audit
    report_grounded = 0
    if args.report:
        rp = Path(args.report)
        if not rp.is_file():
            add_err("MISSING_REPORT", f"Specified --report file not found: {rp}")
        else:
            rep_text = rp.read_text(encoding="utf-8-sig", errors="replace")
            for ln_no, line in enumerate(rep_text.splitlines(), start=1):
                for m in REPORT_METRIC_PATTERN.finditer(line):
                    label, num_tok, pct_flag = m.group(1), m.group(2), m.group(3)
                    try:
                        fv = float(num_tok)
                    except ValueError:
                        continue
                    if not math.isfinite(fv):
                        add_err("NON_FINITE_OUTPUT_VALUE", f"Non-finite number in report line {ln_no}: {num_tok}")
                        continue
                    is_int = "." not in num_tok and "e" not in num_tok.lower()
                    tol = precision_tolerance(fv, raw_token=num_tok, is_int=is_int)
                    ok, nearest = matches_pool(
                        fv, pool_values, tol, allow_percent=bool(pct_flag) or ("rate" in label.lower())
                    )
                    if ok:
                        report_grounded += 1
                    else:
                        ungrounded_metrics.append(
                            {
                                "location": f"{rp.name}:L{ln_no} ({label})",
                                "reported": f"{num_tok}{pct_flag}",
                                "nearest_executed": nearest,
                                "reason": "UNGROUNDED_REPORT_METRIC",
                            }
                        )
                        add_err(
                            "UNGROUNDED_REPORT_METRIC",
                            f"Report line {ln_no} claims {label}={num_tok}{pct_flag} which does not match executed values (nearest={nearest}).",
                        )

    # 9. Transparency warning if input had missing/duplicate alerts not acknowledged
    if input_alerts and result_data is not None:
        res_blob = json.dumps(result_data, ensure_ascii=False).lower()
        has_dup_alert = any("DUPLICATE" in str(a.get("alert", "")) for a in input_alerts)
        has_miss_alert = any("MISSING" in str(a.get("alert", "")) or "NULL" in str(a.get("alert", "")) for a in input_alerts)
        if has_dup_alert and not any(w in res_blob for w in ("duplicate", "dedup", "重复", "去重", "replicate")):
            add_warn("UNADDRESSED_DUPLICATE_ALERT", "Input had exact duplicate rows; explicitly document retain/deduplicate decision in result.json.")
        if has_miss_alert and not any(w in res_blob for w in ("missing", "null", "na", "nan", "缺失", "imput", "drop")):
            add_warn("UNADDRESSED_MISSING_ALERT", "Input had missing/NULL values; explicitly document missing-value handling rule in result.json.")

    passed = len(errors) == 0
    checks_summary = {
        "passed": passed,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "grounded_result_metrics": grounded_count,
        "grounded_report_metrics": report_grounded,
        "authoritative_pool_size": len(pool_values),
        "valid_png_previews": valid_png_previews,
        "valid_pdf_previews": valid_pdf_previews,
    }

    report_payload = {
        "schema_version": "1.0",
        "verified_at_utc": utc_now_iso(),
        "passed": passed,
        "summary": checks_summary,
        "errors": errors,
        "warnings": warnings,
        "ungrounded_metrics": ungrounded_metrics,
        "checked_artifacts": checked_artifacts,
    }
    out_report_path.parent.mkdir(parents=True, exist_ok=True)
    out_report_path.write_text(json.dumps(report_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    tag = "PASS" if passed else "FAIL"
    print(
        f"[VERIFY {tag}] errors={len(errors)} warnings={len(warnings)} "
        f"grounded_json={grounded_count} grounded_report={report_grounded} "
        f"previews={len(valid_png_previews) + len(valid_pdf_previews)} report={out_report_path}"
    )
    for err in errors:
        print(f"  ERROR [{err['code']}]: {err['message']}")
    for warn in warnings:
        print(f"  WARN  [{warn['code']}]: {warn['message']}")

    if args.strict and not passed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
