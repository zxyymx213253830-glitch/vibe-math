#!/usr/bin/env python3
"""Stage 1: Deterministic environment, contract, tabular, SQLite, and code/doc intake profiler.

Pure Python 3.8+ standard-library baseline. Probes optional scientific packages
without crashing or incurring slow eager imports, profiles all inputs under
--input-dir (strictly read-only, including SQLite URI mode=ro), and writes:
  - <out-dir>/env_data_index.json
  - <out-dir>/case_brief.json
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
import shutil
import sqlite3
import struct
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from importlib import metadata as importlib_metadata
except ImportError:  # pragma: no cover
    importlib_metadata = None  # type: ignore

MISSING_SENTINELS = {
    "",
    "na",
    "n/a",
    "nan",
    "null",
    "none",
    "nil",
    "missing",
    "-",
    "--",
    "?",
    "#n/a",
    "#na",
    "#value!",
    "#ref!",
    "#div/0!",
    "nd",
    "n.d.",
}

NON_FINITE_TOKENS = {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}

PACKAGE_PROBES = [
    ("numpy", ["numpy"]),
    ("scipy", ["scipy"]),
    ("pandas", ["pandas"]),
    ("matplotlib", ["matplotlib"]),
    ("sympy", ["sympy"]),
    ("sklearn", ["scikit-learn", "sklearn"]),
    ("torch", ["torch"]),
    ("statsmodels", ["statsmodels"]),
    ("pyarrow", ["pyarrow"]),
    ("openpyxl", ["openpyxl"]),
    ("seaborn", ["seaborn"]),
    ("polars", ["polars"]),
    ("yaml", ["PyYAML", "pyyaml"]),
]

CLI_TOOL_PROBES = ["python3", "sqlite3", "Rscript", "pdftotext", "pdftoppm", "soffice"]

DICT_KEYWORDS = (
    "dictionary",
    "schema",
    "metadata",
    "columns",
    "fields",
    "units",
    "readme",
    "data_dict",
    "datadict",
    "codebook",
    "字段",
    "数据字典",
    "单位",
    "口径",
)

TEXT_EXTENSIONS = {
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".py",
    ".r",
    ".sql",
    ".sh",
    ".bash",
    ".cfg",
    ".ini",
    ".toml",
    ".tex",
    ".rst",
    ".log",
}

SQLITE_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".db3"}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_float(val: Any) -> Optional[float]:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def quantile_sorted(sorted_vals: List[float], q: float) -> Optional[float]:
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def summarize_numeric(vals: List[float]) -> Dict[str, Any]:
    finite = [v for v in vals if math.isfinite(v)]
    non_finite_count = len(vals) - len(finite)
    if not finite:
        return {
            "finite_count": 0,
            "non_finite_count": non_finite_count,
            "min": None,
            "q25": None,
            "median": None,
            "q75": None,
            "max": None,
            "mean": None,
            "std": None,
            "iqr_outlier_count": 0,
        }
    s = sorted(finite)
    n = len(s)
    mean = sum(s) / n
    if n > 1:
        var = sum((x - mean) ** 2 for x in s) / (n - 1)
        std = math.sqrt(var)
    else:
        std = 0.0
    q25 = quantile_sorted(s, 0.25)
    med = quantile_sorted(s, 0.50)
    q75 = quantile_sorted(s, 0.75)
    iqr = (q75 - q25) if (q75 is not None and q25 is not None) else 0.0
    lo_fence = (q25 - 1.5 * iqr) if q25 is not None else s[0]
    hi_fence = (q75 + 1.5 * iqr) if q75 is not None else s[-1]
    outliers = sum(1 for x in s if x < lo_fence or x > hi_fence)
    return {
        "finite_count": n,
        "non_finite_count": non_finite_count,
        "min": round(s[0], 10),
        "q25": round(q25, 10) if q25 is not None else None,
        "median": round(med, 10) if med is not None else None,
        "q75": round(q75, 10) if q75 is not None else None,
        "max": round(s[-1], 10),
        "mean": round(mean, 10),
        "std": round(std, 10),
        "iqr_outlier_count": outliers,
    }


def probe_memory_bytes() -> Dict[str, Optional[int]]:
    info: Dict[str, Optional[int]] = {
        "cgroup_limit_bytes": None,
        "host_mem_total_bytes": None,
    }
    for cg_path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        p = Path(cg_path)
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8", errors="ignore").strip()
                if raw.isdigit():
                    val = int(raw)
                    if val < (1 << 60):
                        info["cgroup_limit_bytes"] = val
                        break
            except OSError:
                pass
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        info["host_mem_total_bytes"] = int(parts[1]) * 1024
                    break
        except OSError:
            pass
    return info


def probe_environment(out_dir: Path) -> Dict[str, Any]:
    packages: Dict[str, Optional[str]] = {}
    for mod_name, dist_names in PACKAGE_PROBES:
        spec = importlib.util.find_spec(mod_name)
        if spec is None:
            packages[mod_name] = None
            continue
        ver: Optional[str] = None
        if importlib_metadata is not None:
            for dname in dist_names:
                try:
                    ver = importlib_metadata.version(dname)
                    break
                except Exception:
                    continue
        packages[mod_name] = ver if ver else "installed_unknown_version"

    packages["sqlite3"] = f"stdlib (sqlite {sqlite3.sqlite_version})"

    cli_tools = {tool: shutil.which(tool) for tool in CLI_TOOL_PROBES}

    disk_free_bytes: Optional[int] = None
    try:
        target = out_dir if out_dir.exists() else out_dir.parent
        disk_free_bytes = shutil.disk_usage(str(target)).free
    except OSError:
        pass

    fallback_guidance: List[str] = []
    if packages.get("pandas") is None:
        fallback_guidance.append("pandas not installed: use stdlib csv/sqlite3/json + numpy for tabular analysis.")
    if packages.get("matplotlib") is None:
        fallback_guidance.append(
            "matplotlib not installed: generate SVG/HTML or pure-stdlib PNG plots if plotting is requested, "
            "or document plotting backend limitation honestly."
        )
    else:
        fallback_guidance.append("matplotlib available: always set MPLBACKEND=Agg and save PNG/PDF without plt.show().")
    if packages.get("scipy") is None:
        fallback_guidance.append(
            "scipy not installed: use numpy/stdlib exact formulas or deterministic permutation/bootstrap tests "
            "with fixed seeds and document statistical method transparently."
        )
    if packages.get("pyarrow") is None:
        fallback_guidance.append("pyarrow not installed: parquet files cannot be natively parsed unless pandas+fastparquet exists.")

    return {
        "probed_at_utc": utc_now_iso(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "memory": probe_memory_bytes(),
        "disk_free_bytes": disk_free_bytes,
        "pythonhashseed": os.environ.get("PYTHONHASHSEED"),
        "packages": packages,
        "cli_tools": cli_tools,
        "fallback_guidance": fallback_guidance,
    }


def extract_contract_fields(case_data: Dict[str, Any]) -> Dict[str, Any]:
    oc = case_data.get("output_contract")
    required_fields: List[str] = []
    optional_fields: List[str] = []
    expected_artifacts: List[str] = []
    raw_contract = oc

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
                elif isinstance(item, dict) and isinstance(item.get("name"), str):
                    if item.get("required", True):
                        if item["name"] not in required_fields:
                            required_fields.append(item["name"])
                    else:
                        optional_fields.append(item["name"])
        elif isinstance(oc.get("fields"), dict):
            for k, v in oc["fields"].items():
                if isinstance(v, dict) and v.get("required") is False:
                    optional_fields.append(str(k))
                elif str(k) not in required_fields:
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

    return {
        "required_fields": required_fields,
        "optional_fields": optional_fields,
        "expected_artifacts": expected_artifacts,
        "raw_output_contract": raw_contract,
    }


def detect_encoding_and_read_text(path: Path) -> Tuple[str, str]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def profile_delimited_file(path: Path, max_sample_rows: int) -> Dict[str, Any]:
    text, encoding = detect_encoding_and_read_text(path)
    lines = text.splitlines()
    if not lines:
        return {
            "kind": "tabular",
            "encoding": encoding,
            "delimiter": ",",
            "n_rows": 0,
            "n_cols": 0,
            "columns": [],
            "alerts": ["EMPTY_TABULAR_FILE"],
        }

    default_delim = "\t" if path.suffix.lower() == ".tsv" else ","
    sample_block = "\n".join(lines[: min(20, len(lines))])
    delimiter = default_delim
    try:
        dialect = csv.Sniffer().sniff(sample_block, delimiters=",\t;|")
        delimiter = dialect.delimiter
    except csv.Error:
        if "\t" in lines[0] and "," not in lines[0]:
            delimiter = "\t"
        elif ";" in lines[0] and "," not in lines[0]:
            delimiter = ";"

    reader = csv.reader(lines, delimiter=delimiter)
    rows = list(reader)
    if not rows:
        return {
            "kind": "tabular",
            "encoding": encoding,
            "delimiter": delimiter,
            "n_rows": 0,
            "n_cols": 0,
            "columns": [],
            "alerts": ["EMPTY_TABULAR_FILE"],
        }

    headers = rows[0]
    data_rows = rows[1:]
    n_rows = len(data_rows)
    n_cols = len(headers)

    alerts: List[str] = []
    header_counts = Counter(headers)
    dup_headers = [h for h, c in header_counts.items() if c > 1]
    if dup_headers:
        alerts.append(f"DUPLICATE_HEADERS: {dup_headers}")

    header_whitespace = [h for h in headers if h != h.strip()]
    if header_whitespace:
        alerts.append(f"HEADER_WHITESPACE: {header_whitespace}")

    unit_headers = [h for h in headers if re.search(r"[\(\[（][^)\]]+[\)\]）]", h)]

    ragged_rows: List[int] = []
    row_counter: Counter = Counter()
    dup_row_indices: List[int] = []
    for idx, row in enumerate(data_rows):
        if len(row) != n_cols:
            ragged_rows.append(idx + 2)
        key = tuple(row)
        row_counter[key] += 1
        if row_counter[key] == 2:
            dup_row_indices.append(idx + 2)

    exact_duplicate_rows = sum(c - 1 for c in row_counter.values() if c > 1)
    if ragged_rows:
        alerts.append(f"RAGGED_ROWS: count={len(ragged_rows)} sample_lines={ragged_rows[:5]}")
    if exact_duplicate_rows > 0:
        alerts.append(
            f"EXACT_DUPLICATE_ROWS: {exact_duplicate_rows} duplicate rows detected "
            f"(verify against data dictionary whether legitimate replicates or duplicate records)"
        )

    col_profiles: List[Dict[str, Any]] = []
    total_missing = 0
    total_non_finite = 0
    for ci, col_name in enumerate(headers):
        raw_vals = [r[ci] if ci < len(r) else "" for r in data_rows]
        missing_count = 0
        non_finite_count = 0
        int_count = 0
        float_count = 0
        bool_count = 0
        str_count = 0
        numeric_vals: List[float] = []
        non_empty_unique: Counter = Counter()
        suspicious_unit_strings = 0

        for raw in raw_vals:
            stripped = raw.strip()
            low = stripped.lower()
            if low in NON_FINITE_TOKENS:
                non_finite_count += 1
                missing_count += 1
                continue
            if low in MISSING_SENTINELS:
                missing_count += 1
                continue
            non_empty_unique[stripped] += 1
            if low in ("true", "false"):
                bool_count += 1
                continue
            fval = safe_float(stripped)
            if fval is not None:
                if not math.isfinite(fval):
                    non_finite_count += 1
                    missing_count += 1
                else:
                    numeric_vals.append(fval)
                    if re.fullmatch(r"[+-]?\d+", stripped):
                        int_count += 1
                    else:
                        float_count += 1
            else:
                str_count += 1
                if re.search(r"^\s*[+-]?\d+(\.\d+)?\s*(%|mg|kg|g|ml|l|mpa|kpa|pa|c|k|ms|s|mm|cm|m)\s*$", low):
                    suspicious_unit_strings += 1

        total_missing += missing_count
        total_non_finite += non_finite_count
        non_missing = n_rows - missing_count
        if non_missing == 0:
            inferred = "empty"
        elif str_count == 0 and bool_count == 0 and float_count == 0 and int_count > 0:
            inferred = "int"
        elif str_count == 0 and bool_count == 0 and (int_count + float_count) > 0:
            inferred = "float"
        elif bool_count == non_missing:
            inferred = "bool"
        elif (int_count + float_count) > 0 and str_count > 0:
            inferred = "mixed"
        else:
            inferred = "string"

        col_alerts: List[str] = []
        if missing_count > 0:
            col_alerts.append(f"MISSING_VALUES:{missing_count}")
        if non_finite_count > 0:
            col_alerts.append(f"NON_FINITE_TOKENS:{non_finite_count}")
        if inferred == "mixed":
            col_alerts.append("MIXED_NUMERIC_AND_STRING")
        if suspicious_unit_strings > 0:
            col_alerts.append(f"UNIT_OR_PERCENT_SUFFIX_IN_VALUES:{suspicious_unit_strings}")

        num_summary = summarize_numeric(numeric_vals) if numeric_vals else None
        if num_summary and num_summary["iqr_outlier_count"] > 0:
            col_alerts.append(f"IQR_OUTLIERS:{num_summary['iqr_outlier_count']}")

        col_profiles.append(
            {
                "index": ci,
                "name": col_name,
                "stripped_name": col_name.strip(),
                "inferred_type": inferred,
                "missing_count": missing_count,
                "missing_rate": round(missing_count / n_rows, 6) if n_rows > 0 else 0.0,
                "non_finite_count": non_finite_count,
                "unique_non_missing": len(non_empty_unique),
                "top_values": [k for k, _ in non_empty_unique.most_common(5)],
                "numeric_summary": num_summary,
                "alerts": col_alerts,
            }
        )

    if total_missing > 0:
        alerts.append(f"TOTAL_MISSING_CELLS: {total_missing} (do NOT silently fill with 0)")
    if total_non_finite > 0:
        alerts.append(f"TOTAL_NON_FINITE_CELLS: {total_non_finite}")

    sample_rows = [
        {headers[ci]: (row[ci] if ci < len(row) else "") for ci in range(n_cols)}
        for row in data_rows[:max_sample_rows]
    ]

    return {
        "kind": "tabular",
        "encoding": encoding,
        "delimiter": delimiter,
        "n_rows": n_rows,
        "n_cols": n_cols,
        "headers": headers,
        "unit_annotated_headers": unit_headers,
        "exact_duplicate_rows": exact_duplicate_rows,
        "sample_duplicate_line_numbers": dup_row_indices[:10],
        "ragged_row_count": len(ragged_rows),
        "total_missing_cells": total_missing,
        "total_non_finite_cells": total_non_finite,
        "columns": col_profiles,
        "sample_rows": sample_rows,
        "alerts": alerts,
    }


def sqlite_readonly_uri(path: Path) -> str:
    resolved = path.resolve()
    posix = resolved.as_posix()
    if not posix.startswith("/"):
        posix = "/" + posix
    quoted = urllib.parse.quote(posix, safe="/:")
    return f"file:{quoted}?mode=ro"


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def profile_sqlite_db(path: Path, max_sample_rows: int) -> Dict[str, Any]:
    uri = sqlite_readonly_uri(path)
    alerts: List[str] = []
    tables_out: List[Dict[str, Any]] = []
    views_out: List[Dict[str, Any]] = []
    indexes_out: List[Dict[str, Any]] = []
    integrity = "unknown"

    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
    except Exception as exc:
        return {
            "kind": "sqlite",
            "readonly_uri": uri,
            "error": f"Failed to open SQLite DB read-only: {exc}",
            "alerts": ["SQLITE_OPEN_FAILED"],
        }

    try:
        cur = conn.cursor()
        try:
            ic_rows = cur.execute("PRAGMA quick_check").fetchall()
            integrity = ic_rows[0][0] if ic_rows else "unknown"
            if integrity != "ok":
                alerts.append(f"SQLITE_INTEGRITY_WARNING: {integrity}")
        except Exception as exc:
            integrity = f"check_error:{exc}"

        master = cur.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()

        for row in master:
            obj_type, name, tbl_name, ddl = row[0], row[1], row[2], row[3]
            if obj_type == "index":
                indexes_out.append({"name": name, "table": tbl_name, "sql": ddl})
                continue
            if obj_type not in ("table", "view"):
                continue

            qname = quote_ident(name)
            try:
                n_rows = int(cur.execute(f"SELECT COUNT(*) FROM {qname}").fetchone()[0])
            except Exception as exc:
                entry = {"name": name, "type": obj_type, "ddl": ddl, "error": str(exc)}
                (tables_out if obj_type == "table" else views_out).append(entry)
                alerts.append(f"SQLITE_QUERY_ERROR:{name}")
                continue

            col_info_rows = cur.execute(f"PRAGMA table_info({qname})").fetchall()
            fk_rows = cur.execute(f"PRAGMA foreign_key_list({qname})").fetchall() if obj_type == "table" else []
            col_names = [r[1] for r in col_info_rows]

            exact_dup_rows = 0
            if col_names and n_rows > 0:
                cols_sql = ", ".join(quote_ident(c) for c in col_names)
                try:
                    distinct_rows = int(
                        cur.execute(
                            f"SELECT COUNT(*) FROM (SELECT DISTINCT {cols_sql} FROM {qname})"
                        ).fetchone()[0]
                    )
                    exact_dup_rows = max(0, n_rows - distinct_rows)
                except Exception:
                    exact_dup_rows = -1

            if exact_dup_rows > 0:
                alerts.append(f"SQLITE_EXACT_DUPLICATE_ROWS:{name}={exact_dup_rows}")
            if n_rows == 0:
                alerts.append(f"SQLITE_EMPTY_{obj_type.upper()}:{name}")

            columns_profile: List[Dict[str, Any]] = []
            for ci in col_info_rows:
                cname = ci[1]
                ctype = ci[2]
                qc = quote_ident(cname)
                null_cnt = int(cur.execute(f"SELECT COUNT(*) FROM {qname} WHERE {qc} IS NULL").fetchone()[0])
                empty_str_cnt = int(
                    cur.execute(
                        f"SELECT COUNT(*) FROM {qname} WHERE typeof({qc})='text' AND trim({qc})=''"
                    ).fetchone()[0]
                )
                distinct_cnt = int(cur.execute(f"SELECT COUNT(DISTINCT {qc}) FROM {qname}").fetchone()[0])
                type_dist_rows = cur.execute(
                    f"SELECT typeof({qc}), COUNT(*) FROM {qname} GROUP BY typeof({qc})"
                ).fetchall()
                storage_types = {str(r[0]): int(r[1]) for r in type_dist_rows}
                min_max = cur.execute(
                    f"SELECT MIN({qc}), MAX({qc}) FROM {qname} WHERE typeof({qc}) IN ('integer','real')"
                ).fetchone()
                if null_cnt > 0:
                    alerts.append(f"SQLITE_NULLS:{name}.{cname}={null_cnt}")
                if empty_str_cnt > 0:
                    alerts.append(f"SQLITE_EMPTY_STRINGS:{name}.{cname}={empty_str_cnt}")
                if len([t for t in storage_types if t != "null"]) > 1:
                    alerts.append(f"SQLITE_MIXED_STORAGE_TYPES:{name}.{cname}={storage_types}")
                columns_profile.append(
                    {
                        "cid": int(ci[0]),
                        "name": cname,
                        "declared_type": ctype,
                        "notnull": bool(ci[3]),
                        "default_value": ci[4],
                        "pk_position": int(ci[5]),
                        "null_count": null_cnt,
                        "empty_string_count": empty_str_cnt,
                        "distinct_count": distinct_cnt,
                        "sqlite_storage_types": storage_types,
                        "numeric_min": min_max[0] if min_max else None,
                        "numeric_max": min_max[1] if min_max else None,
                    }
                )

            sample_raw = cur.execute(f"SELECT * FROM {qname} LIMIT ?", (max_sample_rows,)).fetchall()
            sample_rows = [dict(r) for r in sample_raw]

            entry = {
                "name": name,
                "type": obj_type,
                "ddl": ddl,
                "n_rows": n_rows,
                "n_cols": len(col_names),
                "exact_duplicate_rows": exact_dup_rows,
                "primary_keys": [c["name"] for c in columns_profile if c["pk_position"] > 0],
                "foreign_keys": [
                    {
                        "table": r[2],
                        "from": r[3],
                        "to": r[4],
                    }
                    for r in fk_rows
                ],
                "columns": columns_profile,
                "sample_rows": sample_rows,
            }
            if obj_type == "table":
                tables_out.append(entry)
            else:
                views_out.append(entry)
    finally:
        conn.close()

    return {
        "kind": "sqlite",
        "readonly_uri": uri,
        "integrity_check": integrity,
        "table_count": len(tables_out),
        "view_count": len(views_out),
        "index_count": len(indexes_out),
        "tables": tables_out,
        "views": views_out,
        "indexes": indexes_out,
        "alerts": alerts,
    }


def col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters:
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def profile_xlsx_stdlib(path: Path, max_sample_rows: int) -> Dict[str, Any]:
    """Pure stdlib XLSX inspector using zipfile + ElementTree."""
    alerts: List[str] = []
    sheets_out: List[Dict[str, Any]] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            shared_strings: List[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.iter():
                    if si.tag.endswith("}si") or si.tag == "si":
                        texts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                        shared_strings.append("".join(texts))

            rel_map: Dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rels_root:
                    rid = rel.attrib.get("Id")
                    target = rel.attrib.get("Target", "")
                    if rid and target:
                        target_clean = target.lstrip("/")
                        if not target_clean.startswith("xl/"):
                            target_clean = "xl/" + target_clean
                        rel_map[rid] = target_clean

            sheet_defs: List[Tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for elem in wb_root.iter():
                    if elem.tag.endswith("}sheet") or elem.tag == "sheet":
                        sname = elem.attrib.get("name", "Sheet")
                        rid = None
                        for k, v in elem.attrib.items():
                            if k.endswith("}id") or k == "r:id":
                                rid = v
                                break
                        target = rel_map.get(rid or "", "")
                        if target and target in names:
                            sheet_defs.append((sname, target))

            if not sheet_defs:
                for zname in sorted(names):
                    if zname.startswith("xl/worksheets/sheet") and zname.endswith(".xml"):
                        sheet_defs.append((Path(zname).stem, zname))

            for sname, spath in sheet_defs:
                s_root = ET.fromstring(zf.read(spath))
                rows: List[List[str]] = []
                for row_el in s_root.iter():
                    if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                        continue
                    row_cells: Dict[int, str] = {}
                    max_ci = -1
                    for c_el in row_el:
                        if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                            continue
                        ref = c_el.attrib.get("r", "")
                        m = re.match(r"([A-Z]+)", ref)
                        ci = col_letters_to_index(m.group(1)) if m else (max_ci + 1)
                        max_ci = max(max_ci, ci)
                        ctype = c_el.attrib.get("t", "")
                        val = ""
                        if ctype == "s":
                            for child in c_el:
                                if child.tag.endswith("}v") or child.tag == "v":
                                    if child.text and child.text.isdigit():
                                        sidx = int(child.text)
                                        if 0 <= sidx < len(shared_strings):
                                            val = shared_strings[sidx]
                        elif ctype == "inlineStr":
                            texts = [t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t"]
                            val = "".join(texts)
                        else:
                            for child in c_el:
                                if child.tag.endswith("}v") or child.tag == "v":
                                    val = child.text or ""
                        row_cells[ci] = val
                    if max_ci >= 0:
                        rows.append([row_cells.get(i, "") for i in range(max_ci + 1)])

                headers = rows[0] if rows else []
                data_rows = rows[1:] if len(rows) > 1 else []
                missing_cells = sum(
                    1
                    for r in data_rows
                    for v in r
                    if v.strip().lower() in MISSING_SENTINELS
                )
                sample = [
                    {headers[i] if i < len(headers) else f"col_{i}": (r[i] if i < len(r) else "") for i in range(max(len(headers), len(r)))}
                    for r in data_rows[:max_sample_rows]
                ]
                sheets_out.append(
                    {
                        "sheet_name": sname,
                        "n_rows": len(data_rows),
                        "n_cols": len(headers),
                        "headers": headers,
                        "missing_cells": missing_cells,
                        "sample_rows": sample,
                    }
                )
    except Exception as exc:
        return {
            "kind": "xlsx",
            "error": f"Failed to parse xlsx via stdlib XML: {exc}",
            "alerts": ["XLSX_PARSE_FAILED"],
        }

    return {
        "kind": "xlsx",
        "sheet_count": len(sheets_out),
        "sheets": sheets_out,
        "alerts": alerts,
    }


def parse_npy_header_bytes(raw: bytes) -> Dict[str, Any]:
    if len(raw) < 10 or raw[:6] != b"\x93NUMPY":
        return {"error": "Invalid NPY magic header"}
    major, minor = raw[6], raw[7]
    if major == 1:
        hlen = struct.unpack("<H", raw[8:10])[0]
        hdr_bytes = raw[10 : 10 + hlen]
    elif major in (2, 3):
        if len(raw) < 12:
            return {"error": "Truncated NPY v2/v3 header"}
        hlen = struct.unpack("<I", raw[8:12])[0]
        hdr_bytes = raw[12 : 12 + hlen]
    else:
        return {"error": f"Unsupported NPY version {major}.{minor}"}
    hdr_str = hdr_bytes.decode("latin-1").strip()
    meta = ast.literal_eval(hdr_str)
    return {
        "npy_version": f"{major}.{minor}",
        "descr": str(meta.get("descr")),
        "fortran_order": bool(meta.get("fortran_order")),
        "shape": list(meta.get("shape", ())),
    }


def profile_npy_or_npz(path: Path) -> Dict[str, Any]:
    ext = path.suffix.lower()
    if ext == ".npy":
        try:
            with path.open("rb") as fh:
                head = fh.read(4096)
            meta = parse_npy_header_bytes(head)
            return {"kind": "npy", **meta, "alerts": []}
        except Exception as exc:
            return {"kind": "npy", "error": str(exc), "alerts": ["NPY_HEADER_PARSE_FAILED"]}
    else:
        arrays: Dict[str, Any] = {}
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for name in sorted(zf.namelist()):
                    if name.endswith(".npy"):
                        with zf.open(name) as mf:
                            arrays[name[:-4]] = parse_npy_header_bytes(mf.read(4096))
            return {"kind": "npz", "array_count": len(arrays), "arrays": arrays, "alerts": []}
        except Exception as exc:
            return {"kind": "npz", "error": str(exc), "alerts": ["NPZ_PARSE_FAILED"]}


def profile_parquet(path: Path) -> Dict[str, Any]:
    magic_ok = False
    try:
        with path.open("rb") as fh:
            magic_ok = fh.read(4) == b"PAR1"
    except OSError:
        pass
    if importlib.util.find_spec("pyarrow") is not None:
        try:
            import pyarrow.parquet as pq  # type: ignore

            pf = pq.ParquetFile(str(path))
            schema = [{"name": f.name, "type": str(f.type)} for f in pf.schema_arrow]
            return {
                "kind": "parquet",
                "magic_ok": magic_ok,
                "n_rows": pf.metadata.num_rows,
                "n_cols": pf.metadata.num_columns,
                "columns": schema,
                "alerts": [],
            }
        except Exception as exc:
            return {"kind": "parquet", "magic_ok": magic_ok, "error": str(exc), "alerts": ["PARQUET_PARSE_FAILED"]}
    return {
        "kind": "parquet",
        "magic_ok": magic_ok,
        "status": "metadata_only_requires_pyarrow_or_pandas",
        "alerts": ["PARQUET_BACKEND_MISSING"],
    }


def profile_json_file(path: Path, max_sample_rows: int) -> Dict[str, Any]:
    text, encoding = detect_encoding_and_read_text(path)
    ext = path.suffix.lower()
    if ext == ".jsonl":
        records = []
        parse_errors = 0
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                records.append(json.loads(s))
            except json.JSONDecodeError:
                parse_errors += 1
        keys = sorted({k for r in records[:50] if isinstance(r, dict) for k in r.keys()})
        return {
            "kind": "jsonl",
            "encoding": encoding,
            "n_records": len(records),
            "parse_errors": parse_errors,
            "sample_keys": keys,
            "sample_records": records[:max_sample_rows],
            "alerts": ["JSONL_PARSE_ERRORS"] if parse_errors else [],
        }

    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        return {
            "kind": "json",
            "encoding": encoding,
            "error": f"Invalid JSON: {exc}",
            "alerts": ["JSON_PARSE_ERROR"],
        }

    low_name = path.name.lower()
    is_dict_like = any(kw in low_name for kw in DICT_KEYWORDS)
    if isinstance(obj, dict):
        return {
            "kind": "json",
            "encoding": encoding,
            "top_type": "dict",
            "key_count": len(obj),
            "top_keys": list(obj.keys())[:50],
            "is_likely_data_dictionary": is_dict_like,
            "alerts": [],
        }
    elif isinstance(obj, list):
        keys = sorted({k for r in obj[:50] if isinstance(r, dict) for k in r.keys()})
        return {
            "kind": "json",
            "encoding": encoding,
            "top_type": "list",
            "n_records": len(obj),
            "sample_keys": keys,
            "sample_records": obj[:max_sample_rows],
            "is_likely_data_dictionary": is_dict_like,
            "alerts": [],
        }
    return {
        "kind": "json",
        "encoding": encoding,
        "top_type": type(obj).__name__,
        "alerts": [],
    }


def profile_pdf_file(path: Path, max_preview_chars: int) -> Dict[str, Any]:
    # Graceful fallback chain: fitz -> pdfplumber -> pypdf -> pdftotext -> honest limitation
    if importlib.util.find_spec("fitz") is not None:
        try:
            import fitz  # type: ignore

            doc = fitz.open(str(path))
            pages = len(doc)
            chunks = [doc[i].get_text("text") for i in range(min(pages, 5))]
            doc.close()
            txt = "\n".join(chunks)
            return {
                "kind": "pdf",
                "backend": "pymupdf",
                "page_count": pages,
                "text_preview": txt[:max_preview_chars],
                "alerts": [],
            }
        except Exception:
            pass
    if importlib.util.find_spec("pdfplumber") is not None:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                pages = len(pdf.pages)
                txt = "\n".join((pdf.pages[i].extract_text() or "") for i in range(min(pages, 5)))
            return {
                "kind": "pdf",
                "backend": "pdfplumber",
                "page_count": pages,
                "text_preview": txt[:max_preview_chars],
                "alerts": [],
            }
        except Exception:
            pass
    if importlib.util.find_spec("pypdf") is not None:
        try:
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(str(path))
            pages = len(reader.pages)
            txt = "\n".join((reader.pages[i].extract_text() or "") for i in range(min(pages, 5)))
            return {
                "kind": "pdf",
                "backend": "pypdf",
                "page_count": pages,
                "text_preview": txt[:max_preview_chars],
                "alerts": [],
            }
        except Exception:
            pass
    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run(
                [pdftotext_bin, str(path), "-"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0:
                return {
                    "kind": "pdf",
                    "backend": "pdftotext",
                    "page_count": None,
                    "text_preview": proc.stdout[:max_preview_chars],
                    "alerts": [],
                }
        except Exception:
            pass
    return {
        "kind": "pdf",
        "backend": None,
        "status": "[PDF_TEXT_EXTRACTION_UNAVAILABLE]",
        "alerts": ["PDF_EXTRACTOR_UNAVAILABLE"],
    }


def profile_text_or_code(path: Path, max_preview_chars: int) -> Dict[str, Any]:
    text, encoding = detect_encoding_and_read_text(path)
    lines = text.splitlines()
    low_name = path.name.lower()
    low_head = text[:2000].lower()
    is_dict = any(kw in low_name for kw in DICT_KEYWORDS) or any(
        kw in low_head for kw in ("data dictionary", "数据字典", "column description", "field_name", "单位")
    )
    headings = [ln.strip() for ln in lines if ln.lstrip().startswith("#")][:30]
    return {
        "kind": "code" if path.suffix.lower() in {".py", ".r", ".sql", ".sh", ".bash"} else "text",
        "encoding": encoding,
        "line_count": len(lines),
        "char_count": len(text),
        "headings": headings,
        "is_likely_data_dictionary": is_dict,
        "preview": text[:max_preview_chars],
        "alerts": [],
    }


def extract_task_signals(task_text: str) -> Dict[str, Any]:
    low = task_text.lower()
    headings = [ln.strip() for ln in task_text.splitlines() if ln.lstrip().startswith("#")]
    signals = {
        "requires_cleaning": any(k in low for k in ("clean", "missing", "duplicate", "outlier", "清洗", "缺失", "去重", "异常")),
        "requires_statistics": any(k in low for k in ("mean", "median", "std", "p-value", "t-test", "anova", "regression", "correlation", "统计", "回归", "检验", "相关")),
        "requires_sqlite_query": any(k in low for k in ("sqlite", "sql", "select ", "query", "database", "数据库", "查询")),
        "requires_visualization": any(k in low for k in ("plot", "chart", "figure", "histogram", "scatter", "png", "pdf", "可视化", "图表", "绘图")),
        "mentions_units": any(k in low for k in ("unit", "mpa", "kg", "单位", "量纲")),
        "mentions_data_dictionary": any(k in low for k in ("dictionary", "schema", "数据字典", "字段")),
    }
    referenced_files = sorted(
        set(re.findall(r"[\w./-]+\.(?:csv|tsv|json|jsonl|db|sqlite|sqlite3|xlsx|parquet|npy|npz|png|pdf|py|sql|md)", task_text, re.I))
    )
    return {
        "headings": headings[:30],
        "signals": signals,
        "referenced_filenames": referenced_files[:50],
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 1 scientific environment, contract, tabular, and SQLite intake profiler."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and data files.")
    ap.add_argument("--out-dir", default="/app/work", help="Working output directory for env_data_index.json and case_brief.json.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--max-sample-rows", type=int, default=5, help="Maximum sample rows recorded per table/file.")
    ap.add_argument("--max-text-preview-chars", type=int, default=4000, help="Maximum preview characters per text/doc file.")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    out_dir = Path(args.out_dir)
    if not input_dir.is_dir():
        print(f"ERROR: --input-dir does not exist or is not a directory: {input_dir}", file=sys.stderr)
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)

    env_info = probe_environment(out_dir)

    case_path = Path(args.case_json) if args.case_json else (input_dir / "case.json")
    case_data: Dict[str, Any] = {}
    case_meta: Dict[str, Any] = {"present": False, "path": str(case_path)}
    if case_path.is_file():
        try:
            case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
            case_meta = {
                "present": True,
                "path": str(case_path),
                "sha256": sha256_file(case_path),
                "case_id": case_data.get("case_id"),
                "contract": extract_contract_fields(case_data),
                "raw": case_data,
            }
        except Exception as exc:
            case_meta = {"present": True, "path": str(case_path), "error": str(exc)}

    task_path = Path(args.task_md) if args.task_md else (input_dir / "task.md")
    task_meta: Dict[str, Any] = {"present": False, "path": str(task_path)}
    if task_path.is_file():
        t_text, t_enc = detect_encoding_and_read_text(task_path)
        task_meta = {
            "present": True,
            "path": str(task_path),
            "sha256": sha256_file(task_path),
            "encoding": t_enc,
            "line_count": len(t_text.splitlines()),
            "analysis": extract_task_signals(t_text),
            "preview": t_text[: args.max_text_preview_chars],
        }

    file_entries: List[Dict[str, Any]] = []
    all_alerts: List[Dict[str, str]] = []
    data_dictionaries: List[str] = []

    for root, dirnames, filenames in os.walk(input_dir):
        dirnames.sort()
        filenames.sort()
        for fname in filenames:
            fpath = Path(root) / fname
            if fpath.is_symlink():
                all_alerts.append({"file": str(fpath), "alert": "SYMLINK_SKIPPED"})
                continue
            rel = fpath.relative_to(input_dir).as_posix()
            ext = fpath.suffix.lower()
            entry: Dict[str, Any] = {
                "rel_path": rel,
                "abs_path": str(fpath.resolve()),
                "ext": ext,
                "size_bytes": fpath.stat().st_size,
                "sha256": sha256_file(fpath),
            }

            if ext in (".csv", ".tsv"):
                profile = profile_delimited_file(fpath, args.max_sample_rows)
            elif ext in SQLITE_EXTENSIONS:
                profile = profile_sqlite_db(fpath, args.max_sample_rows)
            elif ext in (".json", ".jsonl"):
                profile = profile_json_file(fpath, args.max_sample_rows)
            elif ext == ".xlsx":
                profile = profile_xlsx_stdlib(fpath, args.max_sample_rows)
            elif ext in (".npy", ".npz"):
                profile = profile_npy_or_npz(fpath)
            elif ext == ".parquet":
                profile = profile_parquet(fpath)
            elif ext == ".pdf":
                profile = profile_pdf_file(fpath, args.max_text_preview_chars)
            elif ext in TEXT_EXTENSIONS:
                profile = profile_text_or_code(fpath, args.max_text_preview_chars)
            else:
                profile = {"kind": "binary_or_other", "alerts": []}

            if profile.get("is_likely_data_dictionary"):
                data_dictionaries.append(rel)
            for a in profile.get("alerts", []):
                all_alerts.append({"file": rel, "alert": a})

            entry["profile"] = profile
            file_entries.append(entry)

    index_payload = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "input_dir": str(input_dir.resolve()),
        "environment": env_info,
        "case": case_meta,
        "task": task_meta,
        "file_count": len(file_entries),
        "data_dictionary_candidates": data_dictionaries,
        "data_quality_alerts": all_alerts,
        "files": file_entries,
    }

    index_path = out_dir / "env_data_index.json"
    index_path.write_text(json.dumps(index_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Build compact high-signal case_brief.json for fast agent planning
    compact_files = []
    for fe in file_entries:
        prof = fe["profile"]
        item: Dict[str, Any] = {
            "rel_path": fe["rel_path"],
            "kind": prof.get("kind"),
            "size_bytes": fe["size_bytes"],
            "sha256": fe["sha256"],
        }
        if prof.get("kind") == "tabular":
            item.update(
                {
                    "n_rows": prof.get("n_rows"),
                    "n_cols": prof.get("n_cols"),
                    "headers": prof.get("headers"),
                    "exact_duplicate_rows": prof.get("exact_duplicate_rows"),
                    "total_missing_cells": prof.get("total_missing_cells"),
                    "total_non_finite_cells": prof.get("total_non_finite_cells"),
                }
            )
        elif prof.get("kind") == "sqlite":
            item["tables"] = [
                {
                    "name": t.get("name"),
                    "n_rows": t.get("n_rows"),
                    "exact_duplicate_rows": t.get("exact_duplicate_rows"),
                    "columns": [c["name"] for c in t.get("columns", [])],
                    "primary_keys": t.get("primary_keys", []),
                }
                for t in prof.get("tables", [])
            ]
        elif prof.get("kind") == "xlsx":
            item["sheets"] = [
                {"sheet_name": s["sheet_name"], "n_rows": s["n_rows"], "headers": s["headers"]}
                for s in prof.get("sheets", [])
            ]
        compact_files.append(item)

    brief_payload = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "case_id": case_meta.get("case_id"),
        "output_contract": case_meta.get("contract", {}),
        "task_signals": task_meta.get("analysis", {}),
        "environment_summary": {
            "python_version": env_info["python_version"],
            "cpu_count": env_info["cpu_count"],
            "available_packages": {k: v for k, v in env_info["packages"].items() if v is not None},
            "missing_packages": [k for k, v in env_info["packages"].items() if v is None],
            "fallback_guidance": env_info["fallback_guidance"],
        },
        "data_dictionary_candidates": data_dictionaries,
        "input_inventory": compact_files,
        "data_quality_alerts": all_alerts,
    }
    brief_path = out_dir / "case_brief.json"
    brief_path.write_text(json.dumps(brief_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"[INTAKE OK] case_id={case_meta.get('case_id')} files={len(file_entries)} "
        f"alerts={len(all_alerts)} index={index_path} brief={brief_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
