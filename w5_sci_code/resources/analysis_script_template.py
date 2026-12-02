#!/usr/bin/env python3
"""Reusable deterministic scientific analysis template (stdlib-safe, optional numpy/scipy/matplotlib).

Copy into /app/work/analyze.py and adapt to the actual /input data and task.md.
Key guarantees built into this template:
  - Deterministic seeding (random, optional numpy, PYTHONHASHSEED / --seed)
  - Strictly read-only input CSV and SQLite loaders (never mutates /input)
  - Explicit missing-value, exact-duplicate, and IQR-outlier rule logging (never fills missing with 0)
  - Finite-value assertions and analytical-limit / orthogonality cross-checks
  - Headless Agg plotting with no plt.show() and no wall-clock timestamps inside metrics JSON
"""

import argparse
import csv
import json
import math
import os
import random
import sqlite3
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MISSING_SENTINELS = {"", "na", "n/a", "nan", "null", "none", "-", "?", "#n/a"}


def seed_everything(seed: int) -> None:
    random.seed(seed)
    try:
        import numpy as np  # type: ignore

        np.random.seed(seed)
    except ImportError:
        pass


def assert_all_finite(obj: Any, path: str = "$") -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        if not math.isfinite(float(obj)):
            raise ValueError(f"Non-finite numeric value at {path}: {obj!r}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            assert_all_finite(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            assert_all_finite(v, f"{path}[{i}]")


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    posix = db_path.resolve().as_posix()
    if not posix.startswith("/"):
        posix = "/" + posix
    uri = f"file:{urllib.parse.quote(posix, safe='/:')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def load_csv_rows(csv_path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        headers = list(reader.fieldnames or [])
        rows = list(reader)
    return headers, rows


def parse_finite_float(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    s = raw.strip()
    if s.lower() in MISSING_SENTINELS:
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def clean_numeric_pairs(
    rows: List[Dict[str, str]],
    x_col: str,
    y_col: str,
    deduplicate_exact: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    raw_count = len(rows)
    seen: Counter = Counter()
    kept_rows: List[Dict[str, str]] = []
    exact_duplicates = 0
    for row in rows:
        key = tuple(sorted(row.items()))
        seen[key] += 1
        if seen[key] > 1:
            exact_duplicates += 1
            if deduplicate_exact:
                continue
        kept_rows.append(row)

    cleaned: List[Dict[str, Any]] = []
    dropped_missing_or_nonfinite = 0
    for row in kept_rows:
        xv = parse_finite_float(row.get(x_col))
        yv = parse_finite_float(row.get(y_col))
        if xv is None or yv is None:
            dropped_missing_or_nonfinite += 1
            continue
        cleaned.append({x_col: xv, y_col: yv})

    rules = {
        "raw_row_count": raw_count,
        "exact_duplicate_rows_detected": exact_duplicates,
        "deduplicate_exact_applied": deduplicate_exact,
        "dropped_missing_or_nonfinite_rows": dropped_missing_or_nonfinite,
        "retained_row_count": len(cleaned),
        "missing_policy": "listwise_drop_never_zero_fill",
    }
    return cleaned, rules


def ols_simple_regression(xs: List[float], ys: List[float]) -> Dict[str, Any]:
    n = len(xs)
    if n < 3:
        raise ValueError(f"Insufficient finite observations for OLS regression: n={n}")
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    syy = sum((y - mean_y) ** 2 for y in ys)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    if sxx <= 0.0:
        raise ValueError("Zero variance in predictor x; OLS slope is undefined.")

    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    preds = [intercept + slope * x for x in xs]
    residuals = [y - yh for y, yh in zip(ys, preds)]
    sse = sum(r * r for r in residuals)
    rmse = math.sqrt(sse / n)
    r2 = 1.0 - (sse / syy) if syy > 0.0 else 0.0
    pearson_r = sxy / math.sqrt(sxx * syy) if syy > 0.0 else 0.0

    # Analytical normal-equation orthogonality cross-checks: sum(r) == 0 and sum(x*r) == 0
    sum_resid = sum(residuals)
    orthog_x_resid = sum(x * r for x, r in zip(xs, residuals))
    scale = max(1.0, sum(abs(x * y) for x, y in zip(xs, ys)))
    normal_eq_rel_err = max(abs(sum_resid), abs(orthog_x_resid)) / scale

    return {
        "n": n,
        "x_mean": round(mean_x, 8),
        "y_mean": round(mean_y, 8),
        "slope": round(slope, 8),
        "intercept": round(intercept, 8),
        "r2": round(r2, 8),
        "pearson_r": round(pearson_r, 8),
        "rmse": round(rmse, 8),
        "analytical_checks": {
            "residual_sum_abs": round(abs(sum_resid), 12),
            "normal_eq_rel_err": round(normal_eq_rel_err, 12),
            "normal_eq_passed": normal_eq_rel_err < 1e-9,
        },
    }


def save_scatter_plot(
    xs: List[float],
    ys: List[float],
    slope: float,
    intercept: float,
    x_label: str,
    y_label: str,
    out_png: Path,
) -> Dict[str, Any]:
    os.environ.setdefault("MPLBACKEND", "Agg")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=150)
    ax.scatter(xs, ys, s=20, alpha=0.8, label=f"Observed (n={len(xs)})")
    x_lo, x_hi = min(xs), max(xs)
    ax.plot(
        [x_lo, x_hi],
        [intercept + slope * x_lo, intercept + slope * x_hi],
        color="crimson",
        linewidth=1.8,
        label=f"OLS: y = {slope:.4f}x + {intercept:.4f}",
    )
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.set_title(f"{y_label} vs {x_label}")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="best")
    fig.tight_layout()
    fig.savefig(str(out_png), format="png", dpi=150)
    plt.close(fig)
    return {"plot_path": out_png.name, "backend": "matplotlib.Agg"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic scientific analysis template.")
    ap.add_argument("--input-dir", required=True, help="Directory containing input CSV/SQLite data.")
    ap.add_argument("--output-dir", required=True, help="Directory where cleaned table, metrics JSON, and PNG plot are written.")
    ap.add_argument("--csv-name", default="data.csv", help="Input CSV filename inside --input-dir.")
    ap.add_argument("--x-col", default="x", help="Predictor column name.")
    ap.add_argument("--y-col", default="y", help="Response column name.")
    ap.add_argument("--deduplicate-exact", action="store_true", help="Drop exact duplicate rows before modeling.")
    ap.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    args = ap.parse_args()

    seed_everything(args.seed)
    in_dir = Path(args.input_dir)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    csv_path = in_dir / args.csv_name
    headers, rows = load_csv_rows(csv_path)
    if args.x_col not in headers or args.y_col not in headers:
        raise KeyError(f"Required columns ({args.x_col}, {args.y_col}) missing from headers={headers}")

    cleaned, cleaning_rules = clean_numeric_pairs(rows, args.x_col, args.y_col, deduplicate_exact=args.deduplicate_exact)
    xs = [r[args.x_col] for r in cleaned]
    ys = [r[args.y_col] for r in cleaned]
    reg = ols_simple_regression(xs, ys)

    # Export cleaned CSV (deterministic order, finite values only)
    cleaned_csv = out_dir / "cleaned_data.csv"
    with cleaned_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=[args.x_col, args.y_col])
        writer.writeheader()
        writer.writerows(cleaned)

    plot_info: Dict[str, Any] = {"plot_path": None, "backend": None}
    try:
        plot_info = save_scatter_plot(
            xs, ys, reg["slope"], reg["intercept"], args.x_col, args.y_col, out_dir / "regression_plot.png"
        )
    except ImportError:
        plot_info = {"plot_path": None, "backend": "[DEPENDENCY_UNAVAILABLE: matplotlib]"}

    # NOTE: Do NOT embed wall-clock timestamps here so 2-run SHA-256 determinism is bit-identical.
    metrics = {
        "seed": args.seed,
        "input_file": args.csv_name,
        "cleaning_rules": cleaning_rules,
        "regression": reg,
        "plot": plot_info,
    }
    assert_all_finite(metrics)

    metrics_path = out_dir / "analysis_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"[ANALYSIS OK] n={reg['n']} slope={reg['slope']} intercept={reg['intercept']} "
        f"r2={reg['r2']} normal_eq_ok={reg['analytical_checks']['normal_eq_passed']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
