#!/usr/bin/env python3
"""Stage 2/3/4: Static AST safety auditor, deterministic scientific script runner,
output artifact profiler, dual-run determinism checker, and early checkpoint initializer.

Pure Python 3.8+ standard-library baseline. Always writes exec_manifest.json
(even on static-audit block, runtime failure, or determinism drift) so failure
evidence is preserved for independent verification.
"""

import argparse
import ast
import csv
import hashlib
import importlib.util
import json
import math
import os
import platform
import re
import shlex
import sqlite3
import struct
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from importlib import metadata as importlib_metadata
except ImportError:  # pragma: no cover
    importlib_metadata = None  # type: ignore

NON_FINITE_STRINGS = {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}
MISSING_STRINGS = {"", "na", "n/a", "null", "none", "nil", "missing", "-", "?", "#n/a"}

KEY_PACKAGES = [
    ("numpy", ["numpy"]),
    ("scipy", ["scipy"]),
    ("pandas", ["pandas"]),
    ("matplotlib", ["matplotlib"]),
    ("sympy", ["sympy"]),
    ("sklearn", ["scikit-learn", "sklearn"]),
    ("torch", ["torch"]),
    ("statsmodels", ["statsmodels"]),
]

INPUT_READ_FUNCS = {
    "read_csv",
    "read_table",
    "read_excel",
    "read_json",
    "read_parquet",
    "read_sql",
    "read_sql_query",
    "read_sql_table",
    "read_fwf",
    "read_feather",
    "read_hdf",
    "read_text",
    "read_bytes",
    "loadtxt",
    "genfromtxt",
    "fromfile",
    "load",
    "loadmat",
    "mmread",
    "reader",
    "DictReader",
    "connect",
    "safe_load",
}

RANDOM_CALL_METHODS = {
    "random",
    "randint",
    "randrange",
    "uniform",
    "choice",
    "choices",
    "shuffle",
    "sample",
    "gauss",
    "normalvariate",
    "rand",
    "randn",
    "normal",
    "standard_normal",
    "permutation",
    "binomial",
    "poisson",
    "exponential",
    "beta",
    "gamma",
    "multivariate_normal",
}

SKLEARN_RANDOM_CALLS = {
    "train_test_split",
    "KFold",
    "StratifiedKFold",
    "ShuffleSplit",
    "RandomForestClassifier",
    "RandomForestRegressor",
    "ExtraTreesClassifier",
    "ExtraTreesRegressor",
    "GradientBoostingClassifier",
    "GradientBoostingRegressor",
    "KMeans",
    "TSNE",
    "MLPClassifier",
    "MLPRegressor",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_env_versions() -> Dict[str, Optional[str]]:
    versions: Dict[str, Optional[str]] = {
        "python": platform.python_version(),
        "sqlite3": sqlite3.sqlite_version,
    }
    for mod, dists in KEY_PACKAGES:
        if importlib.util.find_spec(mod) is None:
            versions[mod] = None
            continue
        ver: Optional[str] = None
        if importlib_metadata is not None:
            for d in dists:
                try:
                    ver = importlib_metadata.version(d)
                    break
                except Exception:
                    continue
        versions[mod] = ver if ver else "installed"
    return versions


def get_call_name(node: ast.Call) -> str:
    func = node.func
    parts: List[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def is_write_only_open(node: ast.Call) -> bool:
    mode_node: Optional[ast.AST] = None
    if len(node.args) >= 2:
        mode_node = node.args[1]
    for kw in node.keywords:
        if kw.arg == "mode":
            mode_node = kw.value
    if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
        m = mode_node.value
        if any(ch in m for ch in ("w", "a", "x")) and "+" not in m and "r" not in m:
            return True
    return False


def audit_python_script(script_path: Path, expect_input_read: bool = True) -> Dict[str, Any]:
    """Static AST audit checking syntax, reproducibility, safety, and anti-hardcode hygiene."""
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    info: List[str] = []

    try:
        source = script_path.read_text(encoding="utf-8-sig")
    except Exception as exc:
        return {
            "passed": False,
            "errors": [{"code": "SCRIPT_READ_ERROR", "line": 0, "message": str(exc)}],
            "warnings": [],
            "info": [],
        }

    lines = source.splitlines()
    try:
        tree = ast.parse(source, filename=str(script_path))
    except SyntaxError as exc:
        return {
            "passed": False,
            "errors": [
                {
                    "code": "SYNTAX_ERROR",
                    "line": exc.lineno or 0,
                    "col": exc.offset or 0,
                    "message": str(exc.msg),
                }
            ],
            "warnings": [],
            "info": [],
        }

    has_main_guard = False
    has_input_read = False
    rng_uses: List[Tuple[int, str]] = []
    rng_seeds: List[Tuple[int, str]] = []
    sqlite_connects: List[Tuple[int, ast.Call]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            test = node.test
            if (
                isinstance(test, ast.Compare)
                and isinstance(test.left, ast.Name)
                and test.left.id == "__name__"
                and len(test.comparators) == 1
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value == "__main__"
            ):
                has_main_guard = True

        if isinstance(node, ast.ExceptHandler):
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                if node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "Exception"):
                    warnings.append(
                        {
                            "code": "SILENT_EXCEPT_PASS",
                            "line": getattr(node, "lineno", 0),
                            "message": "Silent bare/broad except: pass may mask scientific or I/O failures.",
                        }
                    )

        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            if re.match(r"^[A-Za-z]:\\", val) or val.startswith(("/Users/", "/home/")):
                warnings.append(
                    {
                        "code": "HARDCODED_LOCAL_PATH",
                        "line": getattr(node, "lineno", 0),
                        "message": f"Hardcoded host-specific path literal detected: {val[:80]}",
                    }
                )

        if isinstance(node, ast.Call):
            cname = get_call_name(node)
            tail = cname.split(".")[-1] if cname else ""
            lineno = getattr(node, "lineno", 0)

            # 1. Interactive plotting violation
            if tail == "show" and (
                cname in ("plt.show", "pyplot.show", "matplotlib.pyplot.show", "pylab.show", "fig.show")
                or cname.endswith(".pyplot.show")
            ):
                errors.append(
                    {
                        "code": "INTERACTIVE_PLOT_CALL",
                        "line": lineno,
                        "message": f"Interactive plotting call '{cname}()' is forbidden in headless runtime; use MPLBACKEND=Agg + savefig().",
                    }
                )

            # 2. Unsafe / destructive calls
            if cname in ("os.system", "eval", "exec", "shutil.rmtree", "pickle.load", "pickle.loads"):
                errors.append(
                    {
                        "code": "DESTRUCTIVE_OR_UNSAFE_CALL",
                        "line": lineno,
                        "message": f"Unsafe or destructive call '{cname}()' detected.",
                    }
                )

            # 3. Input reading detection (anti-hardcoded-answer bypass)
            if cname == "open" or tail == "open":
                if not is_write_only_open(node):
                    has_input_read = True
            elif tail == "connect":
                is_in_mem = (
                    bool(node.args)
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == ":memory:"
                )
                if not is_in_mem:
                    has_input_read = True
            elif tail in INPUT_READ_FUNCS:
                has_input_read = True
            elif cname in ("zipfile.ZipFile", "ZipFile"):
                if not is_write_only_open(node):
                    has_input_read = True

            # 4. SQLite read-only hygiene
            if cname.endswith("sqlite3.connect") or cname == "sqlite3.connect":
                sqlite_connects.append((lineno, node))

            # 5. RNG seeding hygiene
            if cname in ("random.seed", "np.random.seed", "numpy.random.seed", "torch.manual_seed"):
                rng_seeds.append((lineno, cname))
            elif cname in ("np.random.default_rng", "numpy.random.default_rng", "np.random.RandomState", "numpy.random.RandomState"):
                if node.args or node.keywords:
                    rng_seeds.append((lineno, cname))
                else:
                    rng_uses.append((lineno, cname + "(unseeded)"))
            elif (
                cname.startswith(("random.", "np.random.", "numpy.random.", "torch.rand"))
                and tail in RANDOM_CALL_METHODS
            ):
                rng_uses.append((lineno, cname))

            if tail in SKLEARN_RANDOM_CALLS:
                kw_names = {kw.arg for kw in node.keywords}
                if "random_state" not in kw_names:
                    warnings.append(
                        {
                            "code": "UNSEEDED_SKLEARN_CALL",
                            "line": lineno,
                            "message": f"'{cname}' called without explicit random_state=<seed>.",
                        }
                    )

            # 6. Silent fillna(0) check
            if tail == "fillna" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and arg0.value in (0, 0.0):
                    raw_line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
                    if "intentional_zero_fill" not in raw_line:
                        warnings.append(
                            {
                                "code": "SUSPICIOUS_ZERO_FILLNA",
                                "line": lineno,
                                "message": "fillna(0) risks silent mean/statistic distortion; justify with '# intentional_zero_fill' or avoid zero imputation.",
                            }
                        )
            if tail == "nan_to_num":
                raw_line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
                if "intentional_zero_fill" not in raw_line:
                    warnings.append(
                        {
                            "code": "SUSPICIOUS_NAN_TO_NUM",
                            "line": lineno,
                            "message": "nan_to_num() replaces NaN with 0 by default; verify this does not distort statistics.",
                        }
                    )

    if rng_uses and not rng_seeds:
        warnings.append(
            {
                "code": "UNSEEDED_RNG",
                "line": rng_uses[0][0],
                "message": f"Random generator call(s) detected ({', '.join(u[1] for u in rng_uses[:3])}) without explicit seed call.",
            }
        )

    for lineno, call_node in sqlite_connects:
        kw_uri = any(
            kw.arg == "uri" and isinstance(kw.value, ast.Constant) and kw.value.value is True
            for kw in call_node.keywords
        )
        raw_line = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
        if not kw_uri and "mode=ro" not in raw_line and "mode=ro" not in source:
            warnings.append(
                {
                    "code": "SQLITE_NOT_READONLY",
                    "line": lineno,
                    "message": "sqlite3.connect() without uri=True / mode=ro; prefer read-only URI when querying /input databases.",
                }
            )

    if not has_main_guard:
        warnings.append(
            {
                "code": "MISSING_MAIN_GUARD",
                "line": 1,
                "message": "Script lacks `if __name__ == \"__main__\":` guard.",
            }
        )

    if expect_input_read and not has_input_read:
        errors.append(
            {
                "code": "SUSPECTED_HARDCODED_BYPASS",
                "line": 1,
                "message": "No file/database input-reading calls detected in script AST; script appears to bypass /input data.",
            }
        )

    if has_input_read:
        info.append("Input-reading primitive detected in script AST.")
    if rng_seeds:
        info.append(f"Explicit RNG seeding detected: {[s[1] for s in rng_seeds[:5]]}")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "info": info,
    }


def snapshot_directory(root: Path) -> Dict[str, Dict[str, Any]]:
    snap: Dict[str, Dict[str, Any]] = {}
    if not root.exists():
        return snap
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        for fn in filenames:
            fp = Path(dirpath) / fn
            if fp.is_symlink():
                continue
            rel = fp.relative_to(root).as_posix()
            try:
                st = fp.stat()
                snap[rel] = {
                    "size_bytes": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                    "sha256": sha256_file(fp),
                }
            except OSError:
                continue
    return snap


def scan_json_numerics(
    obj: Any,
    prefix: str,
    numeric_values: Dict[str, float],
    non_finite_paths: List[str],
) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        fval = float(obj)
        if not math.isfinite(fval):
            non_finite_paths.append(prefix or "$")
        else:
            numeric_values[prefix or "$"] = obj
    elif isinstance(obj, str):
        if obj.strip().lower() in NON_FINITE_STRINGS:
            non_finite_paths.append(prefix or "$")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            nxt = f"{prefix}.{k}" if prefix else str(k)
            scan_json_numerics(v, nxt, numeric_values, non_finite_paths)
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            nxt = f"{prefix}[{idx}]"
            scan_json_numerics(v, nxt, numeric_values, non_finite_paths)


def profile_png(path: Path) -> Dict[str, Any]:
    raw = path.read_bytes()
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return {"valid_png": False, "error": "Invalid PNG signature or missing IHDR chunk"}
    width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
    valid = width > 0 and height > 0 and len(raw) > 100
    return {
        "valid_png": valid,
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
    }


def profile_pdf(path: Path) -> Dict[str, Any]:
    raw = path.read_bytes()
    has_hdr = raw.startswith(b"%PDF-")
    has_eof = b"%%EOF" in raw[-1024:] if len(raw) >= 5 else False
    pages = len(re.findall(rb"/Type\s*/Page\b", raw))
    return {
        "valid_pdf": bool(has_hdr and has_eof and len(raw) > 100),
        "has_header": has_hdr,
        "has_eof": has_eof,
        "estimated_pages": pages,
    }


def profile_csv_output(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    rows = list(csv.reader(text.splitlines(), delimiter=delim))
    if not rows:
        return {"n_rows": 0, "n_cols": 0, "columns": [], "non_finite_cells": [], "missing_cells": 0}
    headers = rows[0]
    data_rows = rows[1:]
    row_counter = Counter(tuple(r) for r in data_rows)
    exact_dups = sum(c - 1 for c in row_counter.values() if c > 1)
    non_finite_cells: List[Dict[str, Any]] = []
    missing_cells = 0
    col_stats: Dict[str, Dict[str, Any]] = {}
    all_numeric_cells: List[float] = []

    for ci, col in enumerate(headers):
        vals: List[float] = []
        for ri, row in enumerate(data_rows):
            raw = row[ci].strip() if ci < len(row) else ""
            low = raw.lower()
            if low in NON_FINITE_STRINGS:
                non_finite_cells.append({"row": ri + 2, "column": col, "raw": raw})
                continue
            if low in MISSING_STRINGS:
                missing_cells += 1
                continue
            try:
                fv = float(raw)
                if not math.isfinite(fv):
                    non_finite_cells.append({"row": ri + 2, "column": col, "raw": raw})
                else:
                    vals.append(fv)
            except ValueError:
                pass
        if vals:
            s = sorted(vals)
            n = len(s)
            mean = sum(s) / n
            std = math.sqrt(sum((x - mean) ** 2 for x in s) / (n - 1)) if n > 1 else 0.0
            med = s[n // 2] if n % 2 == 1 else 0.5 * (s[n // 2 - 1] + s[n // 2])
            col_stats[col] = {
                "count": n,
                "min": round(s[0], 10),
                "max": round(s[-1], 10),
                "mean": round(mean, 10),
                "median": round(med, 10),
                "std": round(std, 10),
                "sum": round(sum(s), 10),
            }
            if len(all_numeric_cells) < 5000:
                all_numeric_cells.extend(vals[: max(0, 5000 - len(all_numeric_cells))])

    return {
        "n_rows": len(data_rows),
        "n_cols": len(headers),
        "columns": headers,
        "exact_duplicate_rows": exact_dups,
        "missing_cells": missing_cells,
        "non_finite_count": len(non_finite_cells),
        "non_finite_cells": non_finite_cells[:20],
        "column_numeric_summary": col_stats,
    }


def profile_output_artifact(path: Path, rel_path: str, change_status: str) -> Dict[str, Any]:
    ext = path.suffix.lower()
    info: Dict[str, Any] = {
        "rel_path": rel_path,
        "abs_path": str(path.resolve()),
        "ext": ext,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "change_status": change_status,
    }
    try:
        if ext == ".json":
            parsed = json.loads(path.read_text(encoding="utf-8-sig"))
            num_map: Dict[str, float] = {}
            nf_paths: List[str] = []
            scan_json_numerics(parsed, "", num_map, nf_paths)
            info["json_valid"] = True
            info["non_finite_paths"] = nf_paths
            info["numeric_count"] = len(num_map)
            # Cap stored flat numeric map size cleanly for very huge JSON outputs
            if len(num_map) <= 2000:
                info["numeric_values"] = num_map
            else:
                info["numeric_values"] = dict(list(num_map.items())[:2000])
                info["numeric_values_truncated"] = True
        elif ext in (".csv", ".tsv"):
            info["tabular"] = profile_csv_output(path)
        elif ext == ".png":
            info["png"] = profile_png(path)
        elif ext == ".pdf":
            info["pdf"] = profile_pdf(path)
        elif ext == ".svg":
            txt = path.read_text(encoding="utf-8", errors="ignore")
            info["svg"] = {"valid_svg": "<svg" in txt.lower() and len(txt) > 50}
    except Exception as exc:
        info["profile_error"] = str(exc)
    return info


def check_input_immutability(input_index_path: Optional[Path]) -> Dict[str, Any]:
    if not input_index_path or not input_index_path.is_file():
        return {"checked": False, "passed": None, "note": "No --input-index provided."}
    try:
        idx = json.loads(input_index_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"checked": False, "passed": False, "error": str(exc)}

    mutated: List[Dict[str, str]] = []
    missing: List[str] = []
    checked_count = 0
    for fe in idx.get("files", []):
        ap = Path(fe.get("abs_path", ""))
        expected_sha = fe.get("sha256")
        if not expected_sha:
            continue
        checked_count += 1
        if not ap.is_file():
            missing.append(fe.get("rel_path", str(ap)))
            continue
        cur_sha = sha256_file(ap)
        if cur_sha != expected_sha:
            mutated.append({"rel_path": fe.get("rel_path", str(ap)), "before": expected_sha, "after": cur_sha})

    return {
        "checked": True,
        "checked_files": checked_count,
        "passed": len(mutated) == 0 and len(missing) == 0,
        "mutated_files": mutated,
        "missing_files": missing,
    }


def run_once(
    cmd: List[str],
    cwd: Path,
    env: Dict[str, str],
    timeout_sec: int,
    watch_dir: Optional[Path],
    log_dir: Path,
    log_prefix: str,
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    before = snapshot_directory(watch_dir) if watch_dir else {}
    started_at = utc_now_iso()
    t0 = time.monotonic()
    timed_out = False
    exit_code: int
    stdout_bytes = b""
    stderr_bytes = b""

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=timeout_sec,
            check=False,
        )
        exit_code = int(proc.returncode)
        stdout_bytes = proc.stdout or b""
        stderr_bytes = proc.stderr or b""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else (exc.stdout.encode("utf-8", "replace") if exc.stdout else b"")
        stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else (exc.stderr.encode("utf-8", "replace") if exc.stderr else b"")

    duration = round(time.monotonic() - t0, 4)
    finished_at = utc_now_iso()

    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_log = log_dir / f"{log_prefix}.stdout.log"
    stderr_log = log_dir / f"{log_prefix}.stderr.log"
    stdout_log.write_bytes(stdout_bytes)
    stderr_log.write_bytes(stderr_bytes)

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")

    after = snapshot_directory(watch_dir) if watch_dir else {}
    changed_artifacts: List[Dict[str, Any]] = []
    changed_hashes: Dict[str, Dict[str, Any]] = {}
    if watch_dir and watch_dir.exists():
        for rel, meta in sorted(after.items()):
            prev = before.get(rel)
            if prev is None:
                status = "created"
            elif prev["sha256"] != meta["sha256"] or prev.get("mtime_ns") != meta.get("mtime_ns"):
                status = "modified"
            else:
                status = "unchanged"
            art_profile = profile_output_artifact(watch_dir / rel, rel, status)
            changed_artifacts.append(art_profile)
            if status in ("created", "modified"):
                changed_hashes[rel] = meta

    record = {
        "command_argv": cmd,
        "command_shell": " ".join(shlex.quote(c) for c in cmd),
        "cwd": str(cwd.resolve()),
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "duration_seconds": duration,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "stdout_sha256": sha256_bytes(stdout_bytes),
        "stderr_sha256": sha256_bytes(stderr_bytes),
        "stdout_log": str(stdout_log.resolve()),
        "stderr_log": str(stderr_log.resolve()),
        "stdout_preview": stdout_text[:4000],
        "stderr_preview": stderr_text[:4000],
        "artifacts": changed_artifacts,
    }
    return record, changed_hashes


def parse_script_args(arg_str: str) -> List[str]:
    if not arg_str:
        return []
    if os.name == "nt":
        tokens = shlex.split(arg_str, posix=False)
        cleaned: List[str] = []
        for tok in tokens:
            if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                cleaned.append(tok[1:-1])
            else:
                cleaned.append(tok)
        return cleaned
    return shlex.split(arg_str, posix=True)


def init_checkpoint(
    checkpoint_path: Path,
    case_brief_path: Optional[Path],
    case_json_path: Optional[Path],
    force: bool,
) -> int:
    if checkpoint_path.is_file() and not force:
        try:
            existing = json.loads(checkpoint_path.read_text(encoding="utf-8-sig"))
            if existing.get("status") == "completed":
                print(
                    f"[CHECKPOINT SKIP] {checkpoint_path} already has status='completed' "
                    "(pass --force-checkpoint to overwrite)."
                )
                return 0
        except Exception:
            pass

    case_id: Any = "[UNKNOWN_CASE_ID]"
    required_fields: List[str] = []
    sources: List[Dict[str, Any]] = []

    if case_brief_path and case_brief_path.is_file():
        brief = json.loads(case_brief_path.read_text(encoding="utf-8-sig"))
        case_id = brief.get("case_id", case_id)
        required_fields = list(brief.get("output_contract", {}).get("required_fields", []))
        for item in brief.get("input_inventory", []):
            sources.append(
                {
                    "path": item.get("rel_path"),
                    "sha256": item.get("sha256"),
                    "kind": item.get("kind"),
                }
            )
    elif case_json_path and case_json_path.is_file():
        cd = json.loads(case_json_path.read_text(encoding="utf-8-sig"))
        case_id = cd.get("case_id", case_id)
        oc = cd.get("output_contract")
        if isinstance(oc, dict):
            if isinstance(oc.get("required_fields"), list):
                required_fields = [x if isinstance(x, str) else x.get("name", "") for x in oc["required_fields"]]
            elif isinstance(oc.get("required"), list):
                required_fields = [str(x) for x in oc["required"]]
        elif isinstance(oc, list):
            required_fields = [x if isinstance(x, str) else x.get("name", "") for x in oc]

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": "in_progress",
        "sources": sources,
        "uncertainty": [
            "Stage-2 early checkpoint initialized before final script execution and verification."
        ],
        "change_records": [
            {
                "timestamp_utc": utc_now_iso(),
                "action": "init_checkpoint",
                "summary": "Created honest schema-compliant partial checkpoint.",
            }
        ],
    }
    for field in required_fields:
        if field and field not in payload:
            payload[field] = "[PENDING_EXECUTION]"

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[CHECKPOINT OK] wrote {checkpoint_path} case_id={case_id} fields={len(payload)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 2/3/4 static safety auditor, deterministic scientific script runner, and checkpoint helper."
    )
    ap.add_argument("--init-checkpoint", default=None, help="Initialize an honest early result.json checkpoint and exit (unless --script is also provided).")
    ap.add_argument("--case-brief", default=None, help="Path to case_brief.json (used by --init-checkpoint).")
    ap.add_argument("--case-json", default=None, help="Fallback path to case.json (used by --init-checkpoint).")
    ap.add_argument("--force-checkpoint", action="store_true", help="Overwrite an existing completed checkpoint.")

    ap.add_argument("--script", default=None, help="Path to the Python scientific script to audit and execute.")
    ap.add_argument("--script-args", default="", help="Arguments passed to --script (parsed with shlex.split).")
    ap.add_argument("--cwd", default=None, help="Working directory for executing --script (defaults to script parent or current dir).")
    ap.add_argument("--input-index", default=None, help="Path to env_data_index.json for input immutability & anti-bypass checks.")
    ap.add_argument("--watch-dir", default="/app/output", help="Directory scanned before/after execution for output artifacts.")
    ap.add_argument("--manifest", default="/app/work/exec_manifest.json", help="Output path for exec_manifest.json.")
    ap.add_argument("--append-manifest", action="store_true", help="Append run record to existing exec_manifest.json.")
    ap.add_argument("--seed", type=int, default=42, help="Deterministic seed exported via PYTHONHASHSEED and SCI_SEED.")
    ap.add_argument("--timeout", type=int, default=180, help="Subprocess wall-clock timeout in seconds.")
    ap.add_argument("--check-determinism", action="store_true", help="Run the script a second time and verify bit-identical artifacts & stdout.")
    ap.add_argument("--ignore-stdout-determinism", action="store_true", help="Allow stdout differences during --check-determinism while enforcing bit-identical output files.")
    ap.add_argument("--audit-only", action="store_true", help="Only run static AST audit and emit manifest without executing.")
    ap.add_argument("--allow-static-errors", action="store_true", help="Execute script even if static AST audit reports errors (violations are still recorded).")
    ap.add_argument("--no-require-input-read", action="store_true", help="Disable static check requiring input-reading primitives in script AST.")
    args = ap.parse_args()

    if args.init_checkpoint:
        rc = init_checkpoint(
            Path(args.init_checkpoint),
            Path(args.case_brief) if args.case_brief else None,
            Path(args.case_json) if args.case_json else None,
            args.force_checkpoint,
        )
        if not args.script:
            return rc

    if not args.script:
        print("ERROR: Either --script or --init-checkpoint must be provided.", file=sys.stderr)
        return 2

    script_path = Path(args.script)
    manifest_path = Path(args.manifest)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    log_dir = manifest_path.parent / "logs"

    if not script_path.is_file():
        print(f"ERROR: Script file not found: {script_path}", file=sys.stderr)
        return 2

    script_sha = sha256_file(script_path)
    expect_input_read = not args.no_require_input_read
    static_audit = audit_python_script(script_path, expect_input_read=expect_input_read)

    env_overrides = {
        "MPLBACKEND": "Agg",
        "PYTHONHASHSEED": str(args.seed),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "SOURCE_DATE_EPOCH": "1700000000",
        "SCI_SEED": str(args.seed),
    }

    run_record: Dict[str, Any] = {
        "script_path": str(script_path.resolve()),
        "script_sha256": script_sha,
        "seed": args.seed,
        "timeout_seconds": args.timeout,
        "env_overrides": env_overrides,
        "environment_versions": collect_env_versions(),
        "static_audit": static_audit,
        "executed": False,
        "blocked_by_static_audit": False,
        "exit_code": None,
        "timed_out": False,
        "determinism": {"checked": False, "passed": None},
        "input_immutability_check": {"checked": False, "passed": None},
        "artifacts": [],
    }

    final_rc = 0
    if args.audit_only:
        final_rc = 0 if static_audit["passed"] else 3
    elif not static_audit["passed"] and not args.allow_static_errors:
        run_record["blocked_by_static_audit"] = True
        final_rc = 3
    else:
        parsed_args = parse_script_args(args.script_args)
        cmd = [sys.executable, "-B", str(script_path.resolve())] + parsed_args
        cwd = Path(args.cwd) if args.cwd else Path.cwd()
        watch_dir = Path(args.watch_dir) if args.watch_dir else None
        if watch_dir:
            watch_dir.mkdir(parents=True, exist_ok=True)

        run_env = os.environ.copy()
        run_env.update(env_overrides)

        rec1, changed1 = run_once(
            cmd=cmd,
            cwd=cwd,
            env=run_env,
            timeout_sec=args.timeout,
            watch_dir=watch_dir,
            log_dir=log_dir,
            log_prefix=f"{script_path.stem}_run1",
        )
        run_record["executed"] = True
        run_record.update(rec1)

        immut = check_input_immutability(Path(args.input_index) if args.input_index else None)
        run_record["input_immutability_check"] = immut

        if rec1["exit_code"] != 0 or rec1["timed_out"]:
            final_rc = rec1["exit_code"] if rec1["exit_code"] != 0 else 124
        elif immut.get("checked") and not immut.get("passed"):
            final_rc = 5
        elif args.check_determinism:
            # Capture Run 1 full watch_dir hash snapshot for every artifact present after Run 1
            snap1_all = {a["rel_path"]: a["sha256"] for a in rec1["artifacts"]}
            changed_keys1 = set(changed1.keys()) if changed1 else set(snap1_all.keys())

            rec2, _ = run_once(
                cmd=cmd,
                cwd=cwd,
                env=run_env,
                timeout_sec=args.timeout,
                watch_dir=watch_dir,
                log_dir=log_dir,
                log_prefix=f"{script_path.stem}_run2",
            )
            snap2_all = {a["rel_path"]: a["sha256"] for a in rec2["artifacts"]}

            bit_identical: List[str] = []
            drifted: List[Dict[str, Any]] = []
            for rel in sorted(changed_keys1):
                h1 = snap1_all.get(rel)
                h2 = snap2_all.get(rel)
                if h1 is not None and h1 == h2:
                    bit_identical.append(rel)
                else:
                    drifted.append({"rel_path": rel, "run1_sha256": h1, "run2_sha256": h2})

            stdout_identical = rec1["stdout_sha256"] == rec2["stdout_sha256"]
            det_passed = (
                rec2["exit_code"] == 0
                and not rec2["timed_out"]
                and len(drifted) == 0
                and (stdout_identical or args.ignore_stdout_determinism)
            )
            run_record["determinism"] = {
                "checked": True,
                "passed": det_passed,
                "run2_exit_code": rec2["exit_code"],
                "run2_duration_seconds": rec2["duration_seconds"],
                "stdout_identical": stdout_identical,
                "bit_identical_artifacts": bit_identical,
                "drifted_artifacts": drifted,
            }
            # Refresh artifact profiles from Run 2 while preserving Run 1 created/modified provenance
            status1_map = {a["rel_path"]: a.get("change_status", "unchanged") for a in rec1["artifacts"]}
            merged_artifacts = []
            for a2 in rec2["artifacts"]:
                a_copy = dict(a2)
                if status1_map.get(a2["rel_path"]) in ("created", "modified"):
                    a_copy["change_status"] = status1_map[a2["rel_path"]]
                merged_artifacts.append(a_copy)
            run_record["artifacts"] = merged_artifacts
            if not det_passed:
                final_rc = 4

    existing_runs: List[Dict[str, Any]] = []
    if args.append_manifest and manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if isinstance(old.get("runs"), list):
                existing_runs = old["runs"]
        except Exception:
            existing_runs = []

    all_runs = existing_runs + [run_record]
    manifest_payload = {
        "schema_version": "1.0",
        "updated_at_utc": utc_now_iso(),
        "run_count": len(all_runs),
        "latest_run": run_record,
        "runs": all_runs,
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    status_tag = "PASS" if final_rc == 0 else f"FAIL(rc={final_rc})"
    print(
        f"[EXEC {status_tag}] script={script_path.name} static_ok={static_audit['passed']} "
        f"exit_code={run_record['exit_code']} det={run_record['determinism'].get('passed')} "
        f"artifacts={len(run_record.get('artifacts', []))} manifest={manifest_path}"
    )
    if static_audit["errors"]:
        for err in static_audit["errors"]:
            print(f"  STATIC_ERROR L{err.get('line', 0)} [{err.get('code')}]: {err.get('message')}")
    if run_record.get("determinism", {}).get("drifted_artifacts"):
        for dr in run_record["determinism"]["drifted_artifacts"]:
            print(f"  DETERMINISM_DRIFT: {dr['rel_path']}")
    return final_rc


if __name__ == "__main__":
    sys.exit(main())
