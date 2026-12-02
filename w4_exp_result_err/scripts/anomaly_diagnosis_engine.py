#!/usr/bin/env python3
"""Script 2: Deterministic statistical anomaly, QC, drift, batch, sensitivity, and
differential root-cause diagnosis engine.

Pure Python 3.8+ stdlib baseline (exact regularized incomplete beta for Student-t,
Grubbs ESD, Spearman/Pearson p-values, and one-way ANOVA F-tests). Zero external
dependencies required.

Outputs:
  - --out <path>              (e.g. /app/work/anomaly_report.json)
  - --markdown-out <path>     (optional structured Markdown summary)
  - --init-checkpoint <path>  (optional early /app/output/result.json preserving case_id
                               and all output_contract fields)
"""

import argparse
import json
import math
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone

NON_NEG_RE = re.compile(
    r"(?:^|[_\s\-/])(?:conc|concentration|mass|weight|absorbance|od|time|duration|"
    r"force|load|stress|area|count|rmse|mae|mse|loss|latency|runtime|yield|recovery|"
    r"dissolution|purity|peak|intensity|thickness|width|length|modulus|energy|"
    r"efficiency|accuracy|precision|recall|f1|auc|survival|viability)(?:$|[_\s\-/(\[%])",
    re.I,
)
SIGNED_EXEMPT_RE = re.compile(
    r"(?:delta|diff|change|shift|residual|err|error|log|z_?score|slope|temp|celsius|"
    r"degc|corr|coef|bias|offset|signed|margin|gain_db|db|phase|angle)",
    re.I,
)
PCT_BOUND_RE = re.compile(
    r"(?:%|pct|percent|efficiency|accuracy|precision|recall|f1|auc|purity|"
    r"dissolution|recovery|yield_pct|survival_pct|viability_pct)",
    re.I,
)
POWER10_FACTORS = (0.001, 0.01, 0.1, 10.0, 100.0, 1000.0)


# ---------------------------------------------------------------------------
# Pure-Python Exact Special Functions & Robust Statistics
# ---------------------------------------------------------------------------

def _betacf(a, b, x):
    """Continued fraction for regularized incomplete beta I_x(a, b) via Lentz's method."""
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def betainc(a, b, x):
    """Regularized incomplete beta function I_x(a, b) in [0, 1]."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return max(0.0, min(1.0, bt * _betacf(a, b, x) / a))
    return max(0.0, min(1.0, 1.0 - bt * _betacf(b, a, 1.0 - x) / b))


def student_t_two_sided_p(t_abs, df):
    if df <= 0 or math.isnan(t_abs):
        return 1.0
    if math.isinf(t_abs):
        return 0.0
    x = df / (df + t_abs * t_abs)
    return betainc(0.5 * df, 0.5, x)


def student_t_crit(alpha_two_sided, df):
    """Exact two-sided Student-t critical value by bisection on betainc."""
    if df <= 0:
        return float("inf")
    if alpha_two_sided <= 0.0:
        return float("inf")
    if alpha_two_sided >= 1.0:
        return 0.0
    lo, hi = 0.0, 1.0
    while student_t_two_sided_p(hi, df) > alpha_two_sided and hi < 1e7:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if student_t_two_sided_p(mid, df) > alpha_two_sided:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def f_test_upper_p(f_stat, df1, df2):
    if df1 <= 0 or df2 <= 0 or f_stat <= 0.0:
        return 1.0
    x = df2 / (df2 + df1 * f_stat)
    return betainc(0.5 * df2, 0.5 * df1, x)


def grubbs_crit(n, alpha=0.05):
    if n < 3:
        return float("inf")
    # Two-sided Grubbs test uses alpha / (2*n) one-sided, i.e., two-sided alpha / n
    t_val = student_t_crit(alpha / n, n - 2)
    t2 = t_val * t_val
    return ((n - 1.0) / math.sqrt(n)) * math.sqrt(t2 / (n - 2.0 + t2))


def quantile_r7(sorted_vals, p):
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    pos = p * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    frac = pos - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def compute_stats(vals, total_count=None):
    clean = [float(v) for v in vals if v is not None and not (math.isnan(v) or math.isinf(v))]
    n = len(clean)
    n_missing = (total_count - n) if total_count is not None else 0
    if n == 0:
        return {
            "n": 0, "n_missing": n_missing, "mean": None, "sd": None, "se": None,
            "median": None, "q1": None, "q3": None, "iqr": None, "mad": None,
            "cv_pct": None, "min": None, "max": None, "ci95_halfwidth": None,
            "flags": ["[NOT_REPORTED]"],
        }
    s = sorted(clean)
    mean = sum(s) / n
    med = quantile_r7(s, 0.5)
    q1 = quantile_r7(s, 0.25)
    q3 = quantile_r7(s, 0.75)
    iqr = q3 - q1
    abs_devs = sorted(abs(x - med) for x in s)
    mad = quantile_r7(abs_devs, 0.5)
    if n >= 2:
        var = sum((x - mean) ** 2 for x in s) / (n - 1)
        sd = math.sqrt(max(0.0, var))
        se = sd / math.sqrt(n)
        t95 = student_t_crit(0.05, n - 1)
        ci95 = t95 * se
    else:
        sd = None
        se = None
        ci95 = None
    cv_pct = (100.0 * sd / abs(mean)) if (sd is not None and abs(mean) > 1e-12) else None
    flags = []
    if n < 3:
        flags.append("[INSUFFICIENT_REPLICATES]")
    return {
        "n": n,
        "n_missing": n_missing,
        "mean": round(mean, 6),
        "sd": round(sd, 6) if sd is not None else None,
        "se": round(se, 6) if se is not None else None,
        "median": round(med, 6),
        "q1": round(q1, 6),
        "q3": round(q3, 6),
        "iqr": round(iqr, 6),
        "mad": round(mad, 6),
        "cv_pct": round(cv_pct, 4) if cv_pct is not None else None,
        "min": round(s[0], 6),
        "max": round(s[-1], 6),
        "ci95_halfwidth": round(ci95, 6) if ci95 is not None else None,
        "flags": flags,
    }


def _average_ranks(vals):
    n = len(vals)
    indexed = sorted(enumerate(vals), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def pearson_corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None, None, None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 1e-18 or syy <= 1e-18:
        return 0.0, 1.0, 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    r = max(-1.0, min(1.0, sxy / math.sqrt(sxx * syy)))
    slope = sxy / sxx
    if abs(r) >= 1.0 - 1e-12:
        p = 0.0
    else:
        t_stat = abs(r) * math.sqrt((n - 2.0) / max(1e-15, 1.0 - r * r))
        p = student_t_two_sided_p(t_stat, n - 2)
    return r, p, slope


def spearman_corr(xs, ys):
    if len(xs) < 3:
        return None, None
    rx = _average_ranks(xs)
    ry = _average_ranks(ys)
    rho, p, _ = pearson_corr(rx, ry)
    return rho, p


def one_way_anova(groups_dict):
    """Exact pure-Python one-way ANOVA across >= 2 non-empty groups."""
    valid = {k: [float(v) for v in vs if v is not None] for k, vs in groups_dict.items()}
    valid = {k: vs for k, vs in valid.items() if len(vs) >= 1}
    k_groups = len(valid)
    all_vals = [v for vs in valid.values() for v in vs]
    n_total = len(all_vals)
    if k_groups < 2 or n_total <= k_groups:
        return None
    grand_mean = sum(all_vals) / n_total
    ss_between = sum(len(vs) * ((sum(vs) / len(vs)) - grand_mean) ** 2 for vs in valid.values())
    ss_within = sum(sum((v - (sum(vs) / len(vs))) ** 2 for v in vs) for vs in valid.values())
    ss_total = ss_between + ss_within
    df1 = k_groups - 1
    df2 = n_total - k_groups
    ms_between = ss_between / df1
    ms_within = ss_within / df2 if df2 > 0 else 0.0
    if ss_total <= 1e-18:
        return {
            "k_groups": k_groups, "n_total": n_total, "f_stat": 0.0,
            "df1": df1, "df2": df2, "p_value": 1.0, "eta_squared": 0.0,
        }
    if ms_within <= 1e-18:
        f_stat = float("inf") if ms_between > 0 else 0.0
        p_val = 0.0 if ms_between > 0 else 1.0
    else:
        f_stat = ms_between / ms_within
        p_val = f_test_upper_p(f_stat, df1, df2)
    eta_sq = ss_between / ss_total
    return {
        "k_groups": k_groups,
        "n_total": n_total,
        "f_stat": round(f_stat, 6) if not math.isinf(f_stat) else 999999.0,
        "df1": df1,
        "df2": df2,
        "p_value": round(p_val, 6),
        "eta_squared": round(eta_sq, 6),
    }


def _col_by_role(table, role):
    return [h for h, r in table["column_roles"].items() if r == role]


def _cell_locator(table, row_entry, col_name):
    src = table["source_file"]
    sheet = table.get("sheet_name")
    rnum = row_entry["row_num"]
    if table.get("is_synthetic_trace_summary"):
        sid = row_entry["values"].get("sample_id")
        tloc = (table.get("trace_locators") or {}).get(sid)
        if tloc:
            return f"{tloc}::{col_name}"
    ci = table["headers"].index(col_name) if col_name in table["headers"] else 0
    if sheet:
        return f"{src}#{sheet}!R{rnum}C{ci+1}"
    return f"{src}:row{rnum}:col{ci+1}"


def _parse_order_val(raw, fallback_idx):
    if raw is None or str(raw).strip() == "":
        return float(fallback_idx)
    s = str(raw).strip()
    try:
        return float(s)
    except ValueError:
        pass
    # Try ISO timestamp or HH:MM:SS
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d", "%H:%M:%S", "%H:%M"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            return dt.timestamp() if dt.year > 1970 else (dt.hour * 3600 + dt.minute * 60 + dt.second)
        except ValueError:
            continue
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if m:
        return float(m.group(1))
    return float(fallback_idx)


def _check_physical_bounds(col_name, val, unit, peer_vals):
    """Check physically/mathematically impossible bounds conservatively."""
    violations = []
    cname = str(col_name or "")
    u_str = str(unit or "").lower()
    if not SIGNED_EXEMPT_RE.search(cname) and NON_NEG_RE.search(cname):
        if val < 0.0:
            violations.append(("NEGATIVE_IMPOSSIBLE_VALUE", f"value {val} < 0 for non-negative metric '{cname}'"))

    is_pct_metric = bool(PCT_BOUND_RE.search(cname)) or ("%" in u_str or "pct" in u_str or "percent" in u_str)
    if is_pct_metric:
        # Determine if scale is [0, 100] or [0, 1]
        in_unit_scale = (
            u_str not in ("%", "pct", "percent")
            and peer_vals
            and sum(1 for v in peer_vals if 0.0 <= v <= 1.0) >= 0.75 * len(peer_vals)
            and max(peer_vals) <= 1.5
        )
        if not in_unit_scale and val > 100.0:
            note = " (slightly >100% may reflect calibration/assay noise; verify raw calibration)" if val <= 105.0 else " (>105% exceeds physical/percentage upper bound)"
            violations.append(("BOUND_EXCEEDED_PCT", f"value {val} > 100%{note}"))
        elif in_unit_scale and val > 1.0:
            violations.append(("BOUND_EXCEEDED_UNIT_INTERVAL", f"value {val} > 1.0 on [0,1] scale [AMBIGUOUS_UNIT_OR_METHOD]"))
        if val < 0.0:
            violations.append(("NEGATIVE_PCT_BOUND", f"value {val} < 0%"))
    return violations


def _detect_power10_shift(val, peer_median):
    if peer_median is None or abs(peer_median) < 1e-12:
        return None
    ratio = val / peer_median
    if ratio <= 0:
        return None
    for f in POWER10_FACTORS:
        if abs(ratio - f) / f <= 0.15:
            return f
    return None


def analyze_index(index, z_thresh=3.5, iqr_mult=1.5, drift_corr=0.65, alpha=0.05):
    tables = index.get("tables", [])
    logs = index.get("logs", [])
    scripts = index.get("scripts", [])
    ambiguities = index.get("ambiguities", [])

    group_stats_all = []
    trend_analyses = []
    anomalies = []
    sensitivity_comparisons = []
    control_qc_reports = []
    drift_checks = []
    batch_checks = []
    duplicate_records = []

    anom_counter = 0

    def next_anom_id():
        nonlocal anom_counter
        anom_counter += 1
        return f"ANOM-{anom_counter:03d}"

    for tbl in tables:
        tid = tbl["table_id"]
        rows = tbl.get("rows", [])
        metrics = tbl.get("metric_columns", [])
        if not rows or not metrics:
            continue

        group_cols = _col_by_role(tbl, "group_condition")
        est_cols = _col_by_role(tbl, "estimator_model")
        batch_cols = _col_by_role(tbl, "batch_lot")
        op_cols = _col_by_role(tbl, "operator")
        ch_cols = _col_by_role(tbl, "channel_well")
        order_cols = _col_by_role(tbl, "run_order_time")
        split_cols = _col_by_role(tbl, "split_fold")
        id_cols = _col_by_role(tbl, "sample_id")
        ctrl_flag_cols = _col_by_role(tbl, "control_flag")

        # Primary stratification column: group_condition > estimator_model > control_flag
        primary_group_col = (group_cols[0] if group_cols else (est_cols[0] if est_cols else (ctrl_flag_cols[0] if ctrl_flag_cols else None)))
        sample_id_col = id_cols[0] if id_cols else None
        batch_col = batch_cols[0] if batch_cols else None
        op_col = op_cols[0] if op_cols else None
        ch_col = ch_cols[0] if ch_cols else None
        order_col = order_cols[0] if order_cols else None
        split_col = split_cols[0] if split_cols else None

        # Check duplicate (sample_id, order/time) or exact duplicate rows
        seen_keys = {}
        for r in rows:
            vals = r["values"]
            if sample_id_col and vals.get(sample_id_col):
                key = (str(vals.get(sample_id_col)), str(vals.get(order_col, "")), str(vals.get(primary_group_col, "")), str(vals.get(split_col, "")))
            else:
                key = tuple((h, str(vals.get(h, ""))) for h in tbl["headers"])
            if key in seen_keys:
                duplicate_records.append({
                    "anomaly_id": next_anom_id(),
                    "table_id": tid,
                    "type": "DUPLICATE_RECORD",
                    "locator": r["row_locator"],
                    "first_seen_locator": seen_keys[key],
                    "key": list(key[:4]),
                    "severity": "MODERATE",
                })
            else:
                seen_keys[key] = r["row_locator"]

        # Check trace truncation if this is synthetic trace summary
        if tbl.get("is_synthetic_trace_summary"):
            npts_vals = [r["values"].get("n_points") for r in rows if r["values"].get("n_points") is not None]
            if len(npts_vals) >= 3:
                st_npts = compute_stats(npts_vals)
                med_pts = st_npts["median"]
                for r in rows:
                    np_v = r["values"].get("n_points")
                    if np_v is not None and med_pts and np_v < 0.5 * med_pts:
                        anomalies.append({
                            "anomaly_id": next_anom_id(),
                            "table_id": tid,
                            "metric": "n_points",
                            "unit": "points",
                            "locator": _cell_locator(tbl, r, "n_points"),
                            "row_num": r["row_num"],
                            "dimensions": {"sample_id": r["values"].get("sample_id"), "group": r["values"].get("inferred_group")},
                            "observed_value": np_v,
                            "peer_median": med_pts,
                            "peer_mean": st_npts["mean"],
                            "peer_sd": st_npts["sd"],
                            "peer_iqr": st_npts["iqr"],
                            "peer_mad": st_npts["mad"],
                            "rules_triggered": ["TRACE_TRUNCATED_LT_50PCT_MEDIAN_POINTS"],
                            "thresholds_used": {"trace_truncation_ratio": 0.5},
                            "severity": "HIGH",
                            "deviation_summary": f"Trace has {np_v} points (< 50% of collection median {med_pts:.1f}).",
                        })

        for mc in metrics:
            unit = tbl["column_units"].get(mc)
            # Group rows by primary_group_col (or ALL if absent)
            grouped_rows = defaultdict(list)
            for idx_r, r in enumerate(rows):
                g_val = str(r["values"].get(primary_group_col, "ALL")).strip() if primary_group_col else "ALL"
                if not g_val:
                    g_val = "UNLABELED"
                grouped_rows[g_val].append((idx_r, r))

            # Track flagged row indices for sensitivity analysis
            flagged_rows_for_metric = defaultdict(set)  # group -> set of row_num
            per_group_all_stats = {}
            per_group_clean_stats = {}

            for g_name, g_items in grouped_rows.items():
                obs = []  # (idx_r, row_entry, val)
                for idx_r, r in g_items:
                    v = r["values"].get(mc)
                    if v is not None:
                        obs.append((idx_r, r, float(v)))

                vals = [o[2] for o in obs]
                st_all = compute_stats(vals, total_count=len(g_items))
                per_group_all_stats[g_name] = st_all

                row_nums = [r["row_num"] for _, r in g_items]
                grp_loc = f"{tbl['source_file']}{'#' + tbl['sheet_name'] if tbl.get('sheet_name') else ''}:rows{min(row_nums)}-{max(row_nums)}::{mc}"
                group_stats_all.append({
                    "table_id": tid,
                    "metric": mc,
                    "unit": unit or "[NOT_REPORTED]",
                    "group": g_name,
                    "locator": grp_loc,
                    "stats": st_all,
                })

                if not obs:
                    continue

                # Compute outlier thresholds for this group
                n = len(vals)
                med = st_all["median"]
                mean = st_all["mean"]
                sd = st_all["sd"]
                q1 = st_all["q1"]
                q3 = st_all["q3"]
                iqr = st_all["iqr"]
                mad = st_all["mad"]
                g_crit = grubbs_crit(n, alpha=alpha) if n >= 3 else float("inf")

                # Sign majority check
                pos_cnt = sum(1 for v in vals if v > 0)
                neg_cnt = sum(1 for v in vals if v < 0)
                dom_sign = 1 if (n >= 4 and pos_cnt >= 0.75 * n) else (-1 if (n >= 4 and neg_cnt >= 0.75 * n) else 0)

                # Zero-MAD check
                eq_med_cnt = sum(1 for v in vals if abs(v - med) <= 1e-12)
                zero_mad_mode = (mad is not None and mad <= 1e-12 and n >= 4 and eq_med_cnt >= 0.75 * n)

                # Repeated ceiling/floor rail check within group (for sensor clipping)
                max_v, min_v = st_all["max"], st_all["min"]
                span = max_v - min_v
                ceil_cnt = sum(1 for v in vals if abs(v - max_v) <= max(1e-9, abs(max_v) * 1e-6))

                for idx_r, r, v in obs:
                    rules = []
                    details = []
                    thresholds = {}

                    # Statistical Rule S1: Tukey IQR
                    if n >= 4 and iqr is not None and iqr > 1e-12:
                        lo_mild = q1 - iqr_mult * iqr
                        hi_mild = q3 + iqr_mult * iqr
                        lo_ext = q1 - 3.0 * iqr
                        hi_ext = q3 + 3.0 * iqr
                        thresholds["tukey_mild"] = [round(lo_mild, 6), round(hi_mild, 6)]
                        thresholds["tukey_extreme"] = [round(lo_ext, 6), round(hi_ext, 6)]
                        if v < lo_ext or v > hi_ext:
                            rules.append("TUKEY_EXTREME_3IQR")
                            details.append(f"outside 3*IQR [{lo_ext:.4g}, {hi_ext:.4g}]")
                        elif v < lo_mild or v > hi_mild:
                            rules.append("TUKEY_MILD_1.5IQR")
                            details.append(f"outside 1.5*IQR [{lo_mild:.4g}, {hi_mild:.4g}]")

                    # Statistical Rule S2: Modified Z-score via MAD
                    mod_z = None
                    if n >= 3 and mad is not None and mad > 1e-12:
                        mod_z = 0.67448975 * (v - med) / mad
                        thresholds["modified_z_threshold"] = z_thresh
                        if abs(mod_z) > z_thresh:
                            rules.append("MODIFIED_Z_MAD")
                            details.append(f"|ModZ|={abs(mod_z):.2f} > {z_thresh}")
                    elif zero_mad_mode and abs(v - med) > 1e-9:
                        rules.append("ZERO_DISPERSION_DEVIATION")
                        details.append(f"MAD=0 across >=75% peers ({med:.4g}), observed={v:.4g}")

                    # Statistical Rule S3: Grubbs ESD
                    g_val_stat = None
                    if n >= 3 and sd is not None and sd > 1e-12:
                        g_val_stat = abs(v - mean) / sd
                        thresholds["grubbs_crit"] = round(g_crit, 4)
                        if g_val_stat > g_crit:
                            rules.append("GRUBBS_ESD")
                            details.append(f"Grubbs G={g_val_stat:.3f} > G_crit={g_crit:.3f} (n={n}, alpha={alpha})")

                    stat_discordant = len(rules) > 0

                    # Physical Rule P1: Power-of-10 / unit mixup (only if statistically discordant!)
                    p10 = _detect_power10_shift(v, med) if stat_discordant else None
                    if p10 is not None:
                        rules.append(f"POWER10_SHIFT_{p10:g}X")
                        details.append(f"ratio to peer median ({med:.4g}) is ~{p10:g}x (possible decimal/unit shift)")

                    # Physical Rule P2: Sign flip
                    if dom_sign != 0 and ((dom_sign == 1 and v < 0) or (dom_sign == -1 and v > 0)):
                        rules.append("SIGN_FLIP")
                        details.append(f"opposite sign to >=75% of group peers (peer median={med:.4g})")

                    # Physical Rule P3: Impossible bounds
                    # Exclude current observation when estimating peer scale
                    other_vals = [x for x in vals if x != v] or vals
                    for bcode, bmsg in _check_physical_bounds(mc, v, unit, other_vals):
                        rules.append(bcode)
                        details.append(bmsg)

                    # Rule P4: Trace ceiling saturation reported directly on trace summary
                    if tbl.get("is_synthetic_trace_summary") and mc == "ceiling_rail_points" and v >= 3:
                        rules.append("SENSOR_SATURATION_CEILING_RAIL")
                        details.append(f"{int(v)} repeated ceiling points in raw trace")

                    # Decide whether to flag (avoid over-flagging marginal single-rule mild Tukey on tiny n unless corroborating)
                    has_physical = any(r_name in rules for r_name in (
                        "NEGATIVE_IMPOSSIBLE_VALUE", "BOUND_EXCEEDED_PCT", "BOUND_EXCEEDED_UNIT_INTERVAL",
                        "NEGATIVE_PCT_BOUND", "SIGN_FLIP", "SENSOR_SATURATION_CEILING_RAIL",
                    )) or any(r_name.startswith("POWER10_SHIFT_") for r_name in rules)
                    strong_stat = any(r_name in rules for r_name in (
                        "TUKEY_EXTREME_3IQR", "MODIFIED_Z_MAD", "GRUBBS_ESD", "ZERO_DISPERSION_DEVIATION"
                    ))

                    if has_physical or strong_stat or ("TUKEY_MILD_1.5IQR" in rules and n >= 6):
                        if any(x in rules for x in ("NEGATIVE_IMPOSSIBLE_VALUE", "BOUND_EXCEEDED_PCT", "SIGN_FLIP")) or any(x.startswith("POWER10_SHIFT_") for x in rules):
                            sev = "CRITICAL"
                        elif ("TUKEY_EXTREME_3IQR" in rules and "MODIFIED_Z_MAD" in rules) or "GRUBBS_ESD" in rules or "SENSOR_SATURATION_CEILING_RAIL" in rules:
                            sev = "HIGH"
                        else:
                            sev = "MODERATE"

                        flagged_rows_for_metric[g_name].add(r["row_num"])
                        dims = {
                            "sample_id": r["values"].get(sample_id_col) if sample_id_col else f"row_{r['row_num']}",
                            "group": g_name,
                            "batch": r["values"].get(batch_col) if batch_col else None,
                            "operator": r["values"].get(op_col) if op_col else None,
                            "channel_well": r["values"].get(ch_col) if ch_col else None,
                            "run_order": r["values"].get(order_col) if order_col else None,
                            "split": r["values"].get(split_col) if split_col else None,
                            "control_type": r.get("control_type"),
                        }
                        dims = {k: val_d for k, val_d in dims.items() if val_d not in (None, "")}
                        anomalies.append({
                            "anomaly_id": next_anom_id(),
                            "table_id": tid,
                            "metric": mc,
                            "unit": unit or "[NOT_REPORTED]",
                            "locator": _cell_locator(tbl, r, mc),
                            "row_num": r["row_num"],
                            "dimensions": dims,
                            "observed_value": round(v, 6),
                            "peer_median": med,
                            "peer_mean": mean,
                            "peer_sd": sd,
                            "peer_iqr": iqr,
                            "peer_mad": mad,
                            "modified_z": round(mod_z, 4) if mod_z is not None else None,
                            "grubbs_g": round(g_val_stat, 4) if g_val_stat is not None else None,
                            "rules_triggered": rules,
                            "thresholds_used": thresholds,
                            "severity": sev,
                            "deviation_summary": "; ".join(details),
                        })

                # Also note group-level sensor clipping if >=3 repeated max rails on non-constant real series
                if not tbl.get("is_synthetic_trace_summary") and n >= 8 and span > 1e-9 and ceil_cnt >= 3 and ceil_cnt <= int(0.5 * n):
                    # Check if max is a round rail or noticeably clustered ceiling
                    if max_v in (100.0, 1000.0, 4095.0, 9999.0, 65535.0) or (q3 is not None and max_v > q3 and ceil_cnt >= 3):
                        # Only record if max_v actually looks clipped relative to spread
                        if iqr and (max_v - q3) < 0.05 * iqr and ceil_cnt >= 4:
                            anomalies.append({
                                "anomaly_id": next_anom_id(),
                                "table_id": tid,
                                "metric": mc,
                                "unit": unit or "[NOT_REPORTED]",
                                "locator": grp_loc,
                                "row_num": None,
                                "dimensions": {"group": g_name},
                                "observed_value": max_v,
                                "peer_median": med,
                                "peer_mean": mean,
                                "peer_sd": sd,
                                "rules_triggered": ["POSSIBLE_UPPER_RAIL_SATURATION"],
                                "thresholds_used": {"min_repeated_rail_points": 4},
                                "severity": "MODERATE",
                                "deviation_summary": f"{ceil_cnt}/{n} readings pinned identically at upper ceiling {max_v}.",
                            })

            # Dual-Track Sensitivity Comparison for every group with flagged outliers
            any_flagged_metric = any(len(s) > 0 for s in flagged_rows_for_metric.values())
            if any_flagged_metric:
                for g_name, g_items in grouped_rows.items():
                    flagged_set = flagged_rows_for_metric.get(g_name, set())
                    clean_vals = [float(r["values"][mc]) for _, r in g_items if r["values"].get(mc) is not None and r["row_num"] not in flagged_set]
                    per_group_clean_stats[g_name] = compute_stats(clean_vals, total_count=len(g_items) - len(flagged_set))

                # Compare group ordering (all_data vs excluding_flagged_outliers)
                valid_groups = [g for g in grouped_rows.keys() if per_group_all_stats[g]["mean"] is not None and per_group_clean_stats[g]["mean"] is not None]
                rank_all = sorted(valid_groups, key=lambda g: per_group_all_stats[g]["mean"], reverse=True)
                rank_clean = sorted(valid_groups, key=lambda g: per_group_clean_stats[g]["mean"], reverse=True)
                ranking_changed = (len(valid_groups) >= 2 and rank_all != rank_clean)

                for g_name, flagged_set in flagged_rows_for_metric.items():
                    if not flagged_set:
                        continue
                    sa = per_group_all_stats[g_name]
                    sc = per_group_clean_stats[g_name]
                    m_delta = (sc["mean"] - sa["mean"]) if (sa["mean"] is not None and sc["mean"] is not None) else None
                    m_delta_pct = (100.0 * m_delta / abs(sa["mean"])) if (m_delta is not None and abs(sa["mean"]) > 1e-12) else None
                    sd_delta = (sc["sd"] - sa["sd"]) if (sa["sd"] is not None and sc["sd"] is not None) else None
                    sd_red_pct = (100.0 * (sa["sd"] - sc["sd"]) / sa["sd"]) if (sa["sd"] is not None and sc["sd"] is not None and sa["sd"] > 1e-12) else None

                    if ranking_changed:
                        stability = "QUALITATIVELY_FLIPPED"
                    elif (m_delta_pct is not None and abs(m_delta_pct) >= 10.0) or (sd_red_pct is not None and abs(sd_red_pct) >= 25.0):
                        stability = "QUANTITATIVELY_SENSITIVE"
                    else:
                        stability = "ROBUST"

                    sensitivity_comparisons.append({
                        "table_id": tid,
                        "metric": mc,
                        "unit": unit or "[NOT_REPORTED]",
                        "group": g_name,
                        "flagged_row_nums": sorted(flagged_set),
                        "n_flagged": len(flagged_set),
                        "all_data": sa,
                        "excluding_flagged_outliers": sc,
                        "mean_delta": round(m_delta, 6) if m_delta is not None else None,
                        "mean_delta_pct": round(m_delta_pct, 4) if m_delta_pct is not None else None,
                        "sd_delta": round(sd_delta, 6) if sd_delta is not None else None,
                        "sd_reduction_pct": round(sd_red_pct, 4) if sd_red_pct is not None else None,
                        "group_ranking_all_data": rank_all,
                        "group_ranking_excl_flagged": rank_clean,
                        "conclusion_stability": stability,
                    })

            # Control QC Audit per metric
            neg_vals, pos_vals, test_vals = [], [], []
            neg_locs, pos_locs = [], []
            for r in rows:
                v = r["values"].get(mc)
                if v is None:
                    continue
                ct = r.get("control_type")
                if ct == "negative_or_blank":
                    neg_vals.append(float(v))
                    neg_locs.append(_cell_locator(tbl, r, mc))
                elif ct == "positive_or_reference":
                    pos_vals.append(float(v))
                    pos_locs.append(_cell_locator(tbl, r, mc))
                else:
                    test_vals.append(float(v))

            if neg_vals or pos_vals:
                neg_st = compute_stats(neg_vals) if neg_vals else None
                pos_st = compute_stats(pos_vals) if pos_vals else None
                test_st = compute_stats(test_vals) if test_vals else None
                qc_issues = []

                ref_signal = None
                if pos_st and pos_st["median"] is not None and abs(pos_st["median"]) > 1e-12:
                    ref_signal = abs(pos_st["median"])
                elif test_st and test_st["median"] is not None and abs(test_st["median"]) > 1e-12:
                    ref_signal = abs(test_st["median"])

                if neg_st and ref_signal:
                    # Check mean/max negative control against 10% of reference/test signal
                    blank_ratio_max = abs(neg_st["max"]) / ref_signal
                    blank_ratio_mean = abs(neg_st["mean"]) / ref_signal
                    if blank_ratio_max > 0.10 or blank_ratio_mean > 0.10:
                        qc_issues.append({
                            "code": "CONTROL_FAILURE_BLANK_ELEVATED",
                            "severity": "CRITICAL" if blank_ratio_max > 0.25 else "HIGH",
                            "detail": (
                                f"Negative/blank control reaches max={neg_st['max']} (mean={neg_st['mean']}), "
                                f"which is {100.0*blank_ratio_max:.1f}% of reference signal ({ref_signal:.4g}, threshold 10%)."
                            ),
                            "locators": neg_locs[:10],
                        })

                if pos_st and pos_st["n"] >= 2:
                    if pos_st["cv_pct"] is not None and pos_st["cv_pct"] > 15.0:
                        qc_issues.append({
                            "code": "CONTROL_WARNING_POSITIVE_HIGH_CV",
                            "severity": "HIGH",
                            "detail": f"Positive/reference control CV={pos_st['cv_pct']:.1f}% exceeds 15% warning threshold.",
                            "locators": pos_locs[:10],
                        })
                    if pos_st["median"] and pos_st["median"] > 0 and pos_st["min"] < 0.70 * pos_st["median"]:
                        qc_issues.append({
                            "code": "CONTROL_FAILURE_POSITIVE_DROP",
                            "severity": "HIGH",
                            "detail": f"Positive/reference control minimum ({pos_st['min']}) dropped below 70% of positive median ({pos_st['median']}).",
                            "locators": pos_locs[:10],
                        })

                control_qc_reports.append({
                    "table_id": tid,
                    "metric": mc,
                    "unit": unit or "[NOT_REPORTED]",
                    "negative_blank_stats": neg_st,
                    "positive_reference_stats": pos_st,
                    "test_group_stats": test_st,
                    "status": "FAIL_OR_WARNING" if qc_issues else "PASS",
                    "issues": qc_issues,
                })

            # Temporal / Run-Order Drift Check
            if order_col:
                ord_pairs = []
                for idx_r, r in enumerate(rows):
                    v = r["values"].get(mc)
                    if v is not None:
                        ord_pairs.append((_parse_order_val(r["values"].get(order_col), idx_r + 1), float(v), r))
                if len(ord_pairs) >= 5:
                    ord_pairs.sort(key=lambda t: t[0])
                    xs = [p[0] for p in ord_pairs]
                    ys = [p[1] for p in ord_pairs]
                    # Also check drift excluding any extreme anomalies (to separate 10x single spike from real drift!)
                    all_flagged_rows = set().union(*flagged_rows_for_metric.values()) if flagged_rows_for_metric else set()
                    clean_pairs = [p for p in ord_pairs if p[2]["row_num"] not in all_flagged_rows]

                    rho, sp_p = spearman_corr(xs, ys)
                    r_val, pr_p, slope = pearson_corr(xs, ys)
                    # Check clean pairs too so a single outlier doesn't mask or fake drift
                    c_rho, c_sp_p = (spearman_corr([p[0] for p in clean_pairs], [p[1] for p in clean_pairs]) if len(clean_pairs) >= 5 else (rho, sp_p))
                    c_r, c_pr_p, c_slope = (pearson_corr([p[0] for p in clean_pairs], [p[1] for p in clean_pairs]) if len(clean_pairs) >= 5 else (r_val, pr_p, slope))

                    # Also check within-group drift (critical when groups are balanced across run order!)
                    within_group_drifts = []
                    for g_name, g_items in grouped_rows.items():
                        gp = [(_parse_order_val(r["values"].get(order_col), i + 1), float(r["values"][mc])) for i, r in g_items if r["values"].get(mc) is not None and r["row_num"] not in all_flagged_rows]
                        if len(gp) >= 5:
                            gp.sort(key=lambda t: t[0])
                            g_rho, g_p = spearman_corr([p[0] for p in gp], [p[1] for p in gp])
                            g_r, g_rp, g_sl = pearson_corr([p[0] for p in gp], [p[1] for p in gp])
                            if g_rho is not None and abs(g_rho) >= drift_corr and g_p <= alpha:
                                within_group_drifts.append({
                                    "group": g_name, "n": len(gp),
                                    "spearman_rho": round(g_rho, 4), "spearman_p": round(g_p, 6),
                                    "pearson_r": round(g_r, 4), "slope": round(g_sl, 6),
                                })

                    drift_flag = (
                        (rho is not None and abs(rho) >= drift_corr and sp_p <= alpha)
                        or (c_rho is not None and abs(c_rho) >= drift_corr and c_sp_p <= alpha)
                        or len(within_group_drifts) > 0
                    )
                    drift_checks.append({
                        "table_id": tid,
                        "metric": mc,
                        "order_column": order_col,
                        "n": len(ord_pairs),
                        "spearman_rho": round(rho, 4) if rho is not None else None,
                        "spearman_p": round(sp_p, 6) if sp_p is not None else None,
                        "pearson_r": round(r_val, 4) if r_val is not None else None,
                        "pearson_p": round(pr_p, 6) if pr_p is not None else None,
                        "linear_slope": round(slope, 6) if slope is not None else None,
                        "clean_spearman_rho": round(c_rho, 4) if c_rho is not None else None,
                        "clean_spearman_p": round(c_sp_p, 6) if c_sp_p is not None else None,
                        "clean_linear_slope": round(c_slope, 6) if c_slope is not None else None,
                        "within_group_drifts": within_group_drifts,
                        "drift_detected": drift_flag,
                        "thresholds": {"abs_rho": drift_corr, "alpha": alpha},
                    })

                    # Trend analysis (trajectory, inflection, plateau)
                    span_y = max(ys) - min(ys)
                    direction = "FLAT_OR_NOISY"
                    if c_rho is not None and abs(c_rho) >= 0.5 and c_sp_p <= 0.10:
                        direction = "INCREASING" if c_rho > 0 else "DECREASING"
                    elif span_y > 1e-12:
                        peak_i = ys.index(max(ys))
                        if 0 < peak_i < len(ys) - 1:
                            direction = "NON_MONOTONIC_PEAKED"
                    # Inflection from clean pairs
                    infl_x = None
                    plateau = False
                    if len(clean_pairs) >= 5:
                        cxs = [p[0] for p in clean_pairs]
                        cys = [p[1] for p in clean_pairs]
                        sls = [((cys[i] - cys[i - 1]) / (cxs[i] - cxs[i - 1])) if abs(cxs[i] - cxs[i - 1]) > 1e-12 else 0.0 for i in range(1, len(cxs))]
                        if len(sls) >= 3:
                            d2 = [abs(sls[i] - sls[i - 1]) for i in range(1, len(sls))]
                            infl_x = round(cxs[d2.index(max(d2)) + 1], 4)
                        tail_k = max(3, int(0.25 * len(cys)))
                        c_span = max(cys) - min(cys)
                        plateau = c_span > 1e-12 and (max(cys[-tail_k:]) - min(cys[-tail_k:])) <= 0.05 * c_span
                    trend_analyses.append({
                        "table_id": tid,
                        "metric": mc,
                        "unit": unit or "[NOT_REPORTED]",
                        "axis": order_col,
                        "interval": [round(xs[0], 4), round(xs[-1], 4)],
                        "direction": direction,
                        "slope_all": round(slope, 6) if slope is not None else None,
                        "slope_excl_flagged": round(c_slope, 6) if c_slope is not None else None,
                        "spearman_rho_excl_flagged": round(c_rho, 4) if c_rho is not None else None,
                        "inflection_x": infl_x,
                        "plateau_detected": plateau,
                    })

            # Group-level comparison trend (treatment vs control or multi-condition comparison)
            if len(grouped_rows) >= 2:
                # Find baseline/control group if any
                ctrl_g = None
                for g_name, g_items in grouped_rows.items():
                    if any(r.get("control_type") == "negative_or_blank" for _, r in g_items):
                        ctrl_g = g_name
                        break
                if ctrl_g is None:
                    ctrl_g = sorted(grouped_rows.keys())[0]
                base_mean = per_group_all_stats[ctrl_g]["mean"]
                deltas = []
                for g_name in sorted(grouped_rows.keys()):
                    gm = per_group_all_stats[g_name]["mean"]
                    if g_name == ctrl_g or gm is None or base_mean is None:
                        continue
                    diff = gm - base_mean
                    pct = (100.0 * diff / abs(base_mean)) if abs(base_mean) > 1e-12 else None
                    deltas.append({
                        "group": g_name,
                        "vs_reference_group": ctrl_g,
                        "mean_all_data": gm,
                        "reference_mean_all_data": base_mean,
                        "delta": round(diff, 6),
                        "delta_pct": round(pct, 2) if pct is not None else None,
                    })
                if deltas:
                    trend_analyses.append({
                        "table_id": tid,
                        "metric": mc,
                        "unit": unit or "[NOT_REPORTED]",
                        "axis": primary_group_col or "group",
                        "reference_group": ctrl_g,
                        "group_comparisons": deltas,
                    })

            # Batch / Operator / Channel / Split ANOVA checks
            all_flagged_rows = set().union(*flagged_rows_for_metric.values()) if flagged_rows_for_metric else set()
            for factor_name, factor_col in [("batch_lot", batch_col), ("operator", op_col), ("channel_well", ch_col), ("split_fold", split_col)]:
                if not factor_col or factor_col == primary_group_col:
                    continue
                # Overall & clean ANOVA across factor levels
                f_groups_all = defaultdict(list)
                f_groups_clean = defaultdict(list)
                factor_order_map = defaultdict(list)
                for idx_r, r in enumerate(rows):
                    fv = r["values"].get(mc)
                    lv = str(r["values"].get(factor_col, "")).strip()
                    if fv is not None and lv:
                        f_groups_all[lv].append(float(fv))
                        if r["row_num"] not in all_flagged_rows:
                            f_groups_clean[lv].append(float(fv))
                        if order_col:
                            factor_order_map[lv].append(_parse_order_val(r["values"].get(order_col), idx_r + 1))

                anova_all = one_way_anova(f_groups_all)
                anova_clean = one_way_anova(f_groups_clean)
                if anova_all:
                    # Check whether factor is confounded with run order (non-overlapping order intervals!)
                    confounded_with_order = False
                    if len(factor_order_map) >= 2:
                        ranges = [(min(vs), max(vs)) for vs in factor_order_map.values() if vs]
                        ranges.sort()
                        if all(ranges[i][1] < ranges[i + 1][0] for i in range(len(ranges) - 1)):
                            confounded_with_order = True

                    shift_detected = (
                        (anova_all["eta_squared"] >= 0.25 and anova_all["p_value"] <= alpha)
                        or (anova_clean is not None and anova_clean["eta_squared"] >= 0.25 and anova_clean["p_value"] <= alpha)
                    )
                    level_means = {k: round(sum(vs) / len(vs), 6) for k, vs in f_groups_all.items() if vs}
                    level_means_clean = {k: round(sum(vs) / len(vs), 6) for k, vs in f_groups_clean.items() if vs}
                    batch_checks.append({
                        "table_id": tid,
                        "metric": mc,
                        "factor_role": factor_name,
                        "factor_column": factor_col,
                        "anova_all_data": anova_all,
                        "anova_excl_flagged": anova_clean,
                        "level_means_all_data": level_means,
                        "level_means_excl_flagged": level_means_clean,
                        "confounded_with_run_order": confounded_with_order,
                        "shift_detected": shift_detected,
                        "thresholds": {"eta_squared": 0.25, "alpha": alpha},
                    })

    # -----------------------------------------------------------------------
    # Differential Root-Cause Hypothesis Scoring & Ranking
    # -----------------------------------------------------------------------
    log_events_flat = [ev for lr in logs for ev in lr.get("events", [])]

    def find_log_corroboration(pattern):
        rx = re.compile(pattern, re.I)
        return [ev for ev in log_events_flat if rx.search(ev["text"])]

    hypotheses = _build_differential_hypotheses(
        anomalies=anomalies,
        duplicate_records=duplicate_records,
        drift_checks=drift_checks,
        batch_checks=batch_checks,
        control_qc_reports=control_qc_reports,
        sensitivity_comparisons=sensitivity_comparisons,
        ambiguities=ambiguities,
        find_log_corroboration=find_log_corroboration,
    )

    verification_checklist = _build_verification_checklist(
        anomalies=anomalies,
        duplicate_records=duplicate_records,
        drift_checks=drift_checks,
        batch_checks=batch_checks,
        control_qc_reports=control_qc_reports,
        sensitivity_comparisons=sensitivity_comparisons,
        scripts=scripts,
        logs=logs,
        ambiguities=ambiguities,
    )

    followup_plan = _build_followup_plan(
        hypotheses=hypotheses,
        control_qc_reports=control_qc_reports,
        drift_checks=drift_checks,
        batch_checks=batch_checks,
        ambiguities=ambiguities,
    )

    confirmation_items = _build_confirmation_items(
        hypotheses=hypotheses,
        ambiguities=ambiguities,
        control_qc_reports=control_qc_reports,
        anomalies=anomalies,
    )

    summary_counts = {
        "tables_analyzed": len([t for t in tables if t.get("metric_columns")]),
        "group_stat_entries": len(group_stats_all),
        "anomalies_flagged": len(anomalies),
        "duplicate_records_flagged": len(duplicate_records),
        "sensitivity_comparisons": len(sensitivity_comparisons),
        "control_qc_failures": sum(len(c["issues"]) for c in control_qc_reports),
        "drift_signals_detected": sum(1 for d in drift_checks if d["drift_detected"]),
        "batch_or_factor_shifts_detected": sum(1 for b in batch_checks if b["shift_detected"]),
        "source_ambiguities_preserved": len(ambiguities),
    }

    return {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": index.get("case", {}).get("case_id"),
        "thresholds_used": {
            "modified_z_mad": z_thresh,
            "tukey_iqr_mild": iqr_mult,
            "tukey_iqr_extreme": 3.0,
            "grubbs_alpha": alpha,
            "drift_abs_spearman_rho": drift_corr,
            "anova_eta_squared": 0.25,
            "alpha": alpha,
        },
        "summary_counts": summary_counts,
        "group_stats": group_stats_all,
        "trend_analyses": trend_analyses,
        "control_qc": control_qc_reports,
        "drift_checks": drift_checks,
        "batch_checks": batch_checks,
        "anomalies": anomalies,
        "duplicate_records": duplicate_records,
        "sensitivity_comparisons": sensitivity_comparisons,
        "differential_hypotheses": hypotheses,
        "verification_checklist": verification_checklist,
        "followup_experimental_plan": followup_plan,
        "confirmation_items": confirmation_items,
        "preserved_ambiguities": ambiguities,
    }


def _build_differential_hypotheses(
    anomalies, duplicate_records, drift_checks, batch_checks,
    control_qc_reports, sensitivity_comparisons, ambiguities, find_log_corroboration,
):
    hyp_list = []

    # 1. data_entry_or_unit_error
    p10_anoms = [a for a in anomalies if any(r.startswith("POWER10_SHIFT_") for r in a["rules_triggered"])]
    bound_anoms = [a for a in anomalies if any(r in ("NEGATIVE_IMPOSSIBLE_VALUE", "BOUND_EXCEEDED_PCT", "BOUND_EXCEEDED_UNIT_INTERVAL", "NEGATIVE_PCT_BOUND", "SIGN_FLIP") for r in a["rules_triggered"])]
    unit_ambs = [x for x in ambiguities if x["type"] in ("conflicting_units_across_sources", "excel_formula_errors", "unparsed_numeric_tokens")]
    log_de = find_log_corroboration(r"unit|decimal|typo|entry|export|format|parse|formula|单位|录入")
    ev_for = []
    ev_against = []
    score = 0.0
    for a in p10_anoms:
        score += 4.0
        ev_for.append(f"{a['anomaly_id']} ({a['locator']}): {a['deviation_summary']}")
    for a in bound_anoms:
        score += 3.5
        ev_for.append(f"{a['anomaly_id']} ({a['locator']}): {a['deviation_summary']}")
    for d in duplicate_records[:5]:
        score += 1.5
        ev_for.append(f"{d['anomaly_id']} ({d['locator']}): duplicate of {d['first_seen_locator']}")
    for u in unit_ambs[:5]:
        score += 1.5
        ev_for.append(f"{u['locator']}: {u['detail']}")
    for ev in log_de[:3]:
        score += 1.5
        ev_for.append(f"Log note at {ev['locator']}: {ev['text']}")
    if not ev_for:
        ev_against.append("No power-of-10 magnitude jumps, sign flips, impossible physical bounds, formula errors, or duplicate records detected.")
    else:
        if any(d["drift_detected"] for d in drift_checks):
            ev_against.append("Continuous temporal/run-order drift is also present, which cannot be explained solely by isolated data-entry mistakes.")
        if any(c["issues"] for c in control_qc_reports):
            ev_against.append("Control QC failures exist separately from isolated scalar transcription errors.")
    hyp_list.append({
        "category": "data_entry_or_unit_error",
        "label": "Data Entry, Decimal Shift, Unit Conversion, Sign, or Parsing Error",
        "evidence_score": round(score, 2),
        "epistemic_status": "LOG_CORROBORATED_NEEDS_CONFIRMATION" if log_de else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["None observed in ingested dataset."],
        "evidence_against": ev_against or ["Requires cross-check against raw instrument export before confirming transcription vs assay fault."],
        "correlation_vs_causation_risk": "Values slightly above 100% (e.g., 101-105% recovery) can stem from calibration bias rather than manual typos; never edit source values without raw export verification [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Compare each flagged cell directly against raw instrument export / upstream script formula at exact row/column locator [NEEDS_DIAGNOSTIC_RUN].",
            "Audit unit headers and conversion multipliers across all sheets/files before recalculation.",
        ],
    })

    # 2. instrument_drift_or_calibration
    drifts_hit = [d for d in drift_checks if d["drift_detected"]]
    sat_anoms = [a for a in anomalies if any(r in ("SENSOR_SATURATION_CEILING_RAIL", "POSSIBLE_UPPER_RAIL_SATURATION", "TRACE_TRUNCATED_LT_50PCT_MEDIAN_POINTS") for r in a["rules_triggered"])]
    log_inst = find_log_corroboration(r"calibrat|drift|sensor|saturat|zero|overrange|baseline|temp|instrument|校准|漂移|饱和|传感器")
    ev_for, ev_against = [], []
    score = 0.0
    for d in drifts_hit:
        score += 4.0
        ev_for.append(
            f"Drift in {d['table_id']}::{d['metric']} vs {d['order_column']}: "
            f"Spearman rho={d['spearman_rho']} (p={d['spearman_p']}), clean rho={d['clean_spearman_rho']} (p={d['clean_spearman_p']})."
        )
    for a in sat_anoms[:5]:
        score += 3.0
        ev_for.append(f"{a['anomaly_id']} ({a['locator']}): {a['deviation_summary']}")
    for ev in log_inst[:3]:
        score += 2.5
        ev_for.append(f"Instrument/QC log at {ev['locator']}: {ev['text']}")
    if not ev_for:
        ev_against.append("No statistically significant monotonic run-order drift (|rho| >= threshold), saturation rail, or calibration log warning detected.")
    else:
        if any(b["confounded_with_run_order"] for b in batch_checks):
            ev_against.append("Batch/group execution is sequentially confounded with run order [CORRELATION_NOT_CAUSATION]; temporal drift cannot be cleanly separated from batch shift.")
        if p10_anoms:
            ev_against.append("Discrete 10x/100x jump(s) are inconsistent with smooth continuous sensor drift alone.")
    hyp_list.append({
        "category": "instrument_drift_or_calibration",
        "label": "Instrument Drift, Calibration Shift, or Sensor Saturation",
        "evidence_score": round(score, 2),
        "epistemic_status": "LOG_CORROBORATED_NEEDS_CONFIRMATION" if log_inst else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["None observed in ingested dataset."],
        "evidence_against": ev_against or ["Without timestamped interleaved QC standard logs, temporal trend could reflect sample aging or sequential batch ordering."],
        "correlation_vs_causation_risk": "Monotonic trend over run order is confounded with sample storage time and non-randomized batch/treatment ordering [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Inspect instrument calibration/zeroing logs and baseline trace stability across run timestamps.",
            "Run interleaved reference/QC standards before, mid-run, and post-run in randomized sample order [NEEDS_DIAGNOSTIC_RUN].",
        ],
    })

    # 3. control_failure
    ctrl_fails = [c for c in control_qc_reports if c["issues"]]
    missing_ctrl_ambs = [x for x in ambiguities if x["type"] == "no_explicit_control_labeled"]
    log_ctrl = find_log_corroboration(r"blank|control|qc fail|standard|reference|空白|对照|质控")
    ev_for, ev_against = [], []
    score = 0.0
    for c in ctrl_fails:
        for iss in c["issues"]:
            score += 4.5 if iss["severity"] == "CRITICAL" else 3.0
            ev_for.append(f"{c['table_id']}::{c['metric']} [{iss['code']}]: {iss['detail']} (locators: {iss['locators'][:3]})")
    for ev in log_ctrl[:3]:
        score += 1.5
        ev_for.append(f"Log at {ev['locator']}: {ev['text']}")
    if not ctrl_fails:
        if missing_ctrl_ambs:
            score += 1.0
            ev_for.append(f"Control absence/unlabeled warning [NOT_REPORTED] in {len(missing_ctrl_ambs)} table(s): quantitative validity cannot be verified.")
            ev_against.append("No explicit control failure observed, because controls were not labeled in the primary table.")
        else:
            ev_against.append("All detected negative/blank and positive/reference controls passed quantitative QC checks.")
    hyp_list.append({
        "category": "control_failure",
        "label": "Assay / Experimental Control Failure or Missing Reference Control",
        "evidence_score": round(score, 2),
        "epistemic_status": "LOG_CORROBORATED_NEEDS_CONFIRMATION" if (ctrl_fails and log_ctrl) else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["None observed; controls passed within thresholds."],
        "evidence_against": ev_against or ["Control deviation may stem from localized blank contamination rather than global assay reagent failure."],
        "correlation_vs_causation_risk": "Elevated negative controls invalidate quantitative baseline subtraction, but distinguishing blank contamination vs nonspecific instrument background requires fresh reagent blanks [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Audit control stock preparation, dilution records, and plate/run positions.",
            "Execute a minimal control-only run (fresh solvent blank, negative control, and certified positive standard) prior to repeating test samples [NEEDS_DIAGNOSTIC_RUN].",
        ],
    })

    # 4. batch_or_operator_effect
    batch_hits = [b for b in batch_checks if b["shift_detected"]]
    anom_batches = defaultdict(int)
    for a in anomalies:
        bval = a["dimensions"].get("batch")
        if bval:
            anom_batches[str(bval)] += 1
    log_batch = find_log_corroboration(r"batch|lot|operator|reagent|plate|split|seed|批次|批号|操作员")
    ev_for, ev_against = [], []
    score = 0.0
    for b in batch_hits:
        score += 3.5
        ev_for.append(
            f"{b['table_id']}::{b['metric']} across {b['factor_column']}: "
            f"ANOVA F={b['anova_all_data']['f_stat']}, p={b['anova_all_data']['p_value']}, eta^2={b['anova_all_data']['eta_squared']} "
            f"(means={b['level_means_all_data']})."
        )
    if anom_batches and len(anomalies) >= 2:
        top_b, top_c = max(anom_batches.items(), key=lambda kv: kv[1])
        if top_c >= 2 and top_c >= 0.6 * sum(anom_batches.values()):
            score += 2.0
            ev_for.append(f"Anomalies cluster in {top_b} ({top_c}/{sum(anom_batches.values())} batch-tagged anomalies).")
    for ev in log_batch[:3]:
        score += 1.5
        ev_for.append(f"Log at {ev['locator']}: {ev['text']}")
    if not ev_for:
        ev_against.append("No statistically significant between-batch, operator, channel, or split shift (eta^2 >= 0.25, p <= 0.05) detected.")
    else:
        if any(b["confounded_with_run_order"] for b in batch_hits):
            ev_against.append("Batch factor is sequentially confounded with run order [CORRELATION_NOT_CAUSATION].")
        if any(b["anova_excl_flagged"] and b["anova_excl_flagged"]["p_value"] > 0.05 for b in batch_hits):
            ev_against.append("Between-batch F-test loses significance once flagged outlier(s) are excluded, indicating localized anomaly rather than global batch shift.")
    hyp_list.append({
        "category": "batch_or_operator_effect",
        "label": "Batch, Reagent Lot, Plate, Split, or Operator Effect",
        "evidence_score": round(score, 2),
        "epistemic_status": "LOG_CORROBORATED_NEEDS_CONFIRMATION" if log_batch else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["None observed in ingested dataset."],
        "evidence_against": ev_against or ["Requires balanced cross-batch bridging aliquots to isolate reagent lot vs operator technique."],
        "correlation_vs_causation_risk": "Batch IDs often co-vary with run date, ambient temperature, or instrument calibration cycle [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Cross-tabulate anomalous rows against reagent lot IDs, operator IDs, and preparation timestamps.",
            "Run identical pooled reference aliquots across suspect and reference batches/operators in interleaved order [NEEDS_DIAGNOSTIC_RUN].",
        ],
    })

    # 5. sample_contamination_or_degradation
    iso_anoms = [a for a in anomalies if not any(r.startswith("POWER10_SHIFT_") for r in a["rules_triggered"]) and not any(r in ("SENSOR_SATURATION_CEILING_RAIL", "POSSIBLE_UPPER_RAIL_SATURATION") for r in a["rules_triggered"])]
    blank_elev = [c for c in control_qc_reports if any(i["code"] == "CONTROL_FAILURE_BLANK_ELEVATED" for i in c["issues"])]
    log_contam = find_log_corroboration(r"contaminat|carryover|degrad|expire|thaw|leak|slip|fracture|damage|污染|降解|过期")
    ev_for, ev_against = [], []
    score = 0.0
    if blank_elev:
        score += 3.5
        ev_for.append(f"Elevated blank/negative control in {len(blank_elev)} metric(s) consistent with reagent contamination or injection carryover.")
    if iso_anoms:
        score += min(3.0, 1.2 * len(iso_anoms))
        ev_for.append(f"{len(iso_anoms)} localized observation/specimen anomaly(ies) (e.g., {', '.join(a['anomaly_id'] for a in iso_anoms[:4])}).")
    for ev in log_contam[:3]:
        score += 2.5
        ev_for.append(f"Log at {ev['locator']}: {ev['text']}")
    if not ev_for:
        ev_against.append("Clean blanks/controls and no isolated specimen spikes or degradation signatures detected.")
    else:
        if p10_anoms:
            ev_against.append("Exact ~10x/100x magnitude shift favors transcription/unit error over chemical contamination or physical degradation.")
        if not blank_elev and control_qc_reports:
            ev_against.append("Negative/blank controls remain clean, arguing against systemic reagent/solvent contamination.")
    hyp_list.append({
        "category": "sample_contamination_or_degradation",
        "label": "Sample Contamination, Carryover, Degradation, or Specimen Defect",
        "evidence_score": round(score, 2),
        "epistemic_status": "LOG_CORROBORATED_NEEDS_CONFIRMATION" if log_contam else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["None observed in ingested dataset."],
        "evidence_against": ev_against or ["Localized deviation cannot distinguish contamination/degradation from biological heterogeneity or sample swap without re-assay."],
        "correlation_vs_causation_risk": "Isolated anomalous samples may reflect mislabeling or intrinsic specimen variability rather than physical contamination [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Check run-order adjacency to verify whether suspect sample/blank immediately followed a high-concentration run (carryover test).",
            "Re-assay retained backup aliquot alongside fresh solvent blanks [NEEDS_DIAGNOSTIC_RUN].",
        ],
    })

    # 6. genuine_scientific_phenomenon_or_regime_shift
    clean_run = (len(anomalies) == 0 and not ctrl_fails and not drifts_hit and not batch_hits)
    robust_sens = [s for s in sensitivity_comparisons if s["conclusion_stability"] == "ROBUST"]
    flipped_sens = [s for s in sensitivity_comparisons if s["conclusion_stability"] == "QUALITATIVELY_FLIPPED"]
    ev_for, ev_against = [], []
    score = 0.0
    if clean_run:
        score += 5.0
        ev_for.append("Zero statistical/physical outliers, valid controls (where present), and no significant run-order drift or batch confounding detected.")
    else:
        if robust_sens:
            score += 2.0
            ev_for.append(f"Primary group ordering remains ROBUST in {len(robust_sens)} sensitivity comparison(s) even after excluding flagged anomalies.")
        if not ctrl_fails and control_qc_reports:
            score += 1.0
            ev_for.append("Control QC checks passed, supporting underlying experimental signal validity outside isolated anomalies.")
    if flipped_sens:
        ev_against.append(f"Conclusion QUALITATIVELY_FLIPPED in {len(flipped_sens)} metric(s) when flagged anomaly(ies) are removed, arguing strongly against attributing the spike to a genuine reproducible effect.")
    if ctrl_fails:
        ev_against.append("Control QC failure compromises attribution of anomalies to genuine scientific phenomena.")
    if p10_anoms or bound_anoms:
        ev_against.append("Physically impossible bounds or 10x/100x magnitude jumps cannot represent genuine physical phenomena.")
    if drifts_hit:
        ev_against.append("Monotonic run-order drift confounds genuine condition/time dynamics.")
    hyp_list.append({
        "category": "genuine_scientific_phenomenon_or_regime_shift",
        "label": "Genuine Scientific Phenomenon, Nonlinearity, or Regime Shift",
        "evidence_score": round(score, 2),
        "epistemic_status": "SUPPORTED_BY_CLEAN_REPLICATES_PENDING_INDEPENDENT_REPLICATION" if clean_run else "[HYPOTHESIS_UNCONFIRMED]",
        "evidence_for": ev_for or ["Observed signal variation may include genuine biological/physical/algorithmic heterogeneity."],
        "evidence_against": ev_against or ["Independent replication under randomized run order is still required to rule out unmeasured confounders."],
        "correlation_vs_causation_risk": "Even clean observational trends or small-n differences can reflect unmeasured confounders until confirmed by randomized replication [CORRELATION_NOT_CAUSATION].",
        "minimal_discriminating_checks": [
            "Replicate key condition(s)/regime boundary with randomized run order and n >= 5 independent replicates [NEEDS_DIAGNOSTIC_RUN].",
            "Cross-verify with an orthogonal measurement modality or alternative estimator/split protocol.",
        ],
    })

    # Deterministic ranking by evidence_score descending, then fixed category order
    hyp_list.sort(key=lambda h: (-h["evidence_score"], h["category"]))
    for idx, h in enumerate(hyp_list, start=1):
        h["rank"] = idx
        if h["evidence_score"] >= 3.5:
            h["confidence_tier"] = "PRIMARY_CANDIDATE"
        elif h["evidence_score"] >= 1.5:
            h["confidence_tier"] = "SECONDARY_CANDIDATE"
        else:
            h["confidence_tier"] = "LOW_SUPPORT_OR_DISFAVORED"
    return hyp_list


def _build_verification_checklist(
    anomalies, duplicate_records, drift_checks, batch_checks,
    control_qc_reports, sensitivity_comparisons, scripts, logs, ambiguities,
):
    steps = []
    idx = 1

    for a in anomalies[:12]:
        steps.append({
            "step_id": f"VER-{idx:02d}",
            "action": (
                f"Inspect raw cell/trace at {a['locator']} (metric={a['metric']}, observed={a['observed_value']}, "
                f"peer_median={a['peer_median']}); verify against raw instrument export or upstream workbook formula "
                f"for rules {a['rules_triggered']}."
            ),
            "target_locator": a["locator"],
            "reproducible_check": f"Confirm value {a['observed_value']} and recompute peer median ({a['peer_median']}) and MAD ({a.get('peer_mad')}).",
        })
        idx += 1

    for sc in sensitivity_comparisons[:8]:
        steps.append({
            "step_id": f"VER-{idx:02d}",
            "action": (
                f"Recompute dual-track stats for {sc['table_id']}::{sc['metric']} group '{sc['group']}': "
                f"All Data (n={sc['all_data']['n']}, mean={sc['all_data']['mean']}, sd={sc['all_data']['sd']}) vs "
                f"Excl. Flagged rows {sc['flagged_row_nums']} (n={sc['excluding_flagged_outliers']['n']}, "
                f"mean={sc['excluding_flagged_outliers']['mean']}, sd={sc['excluding_flagged_outliers']['sd']}); "
                f"verify stability={sc['conclusion_stability']}."
            ),
            "target_locator": f"{sc['table_id']}::{sc['metric']}",
            "reproducible_check": f"Verify mean_delta={sc['mean_delta']} and group ranking all={sc['group_ranking_all_data']} vs clean={sc['group_ranking_excl_flagged']}.",
        })
        idx += 1

    for c in control_qc_reports:
        for iss in c["issues"]:
            steps.append({
                "step_id": f"VER-{idx:02d}",
                "action": f"Audit control QC issue [{iss['code']}] in {c['table_id']}::{c['metric']}: {iss['detail']}",
                "target_locator": (iss["locators"][0] if iss["locators"] else c["table_id"]),
                "reproducible_check": "Verify blank/negative and positive/reference control labels, dilution records, and acceptance criteria.",
            })
            idx += 1

    for d in [x for x in drift_checks if x["drift_detected"]][:5]:
        steps.append({
            "step_id": f"VER-{idx:02d}",
            "action": (
                f"Plot {d['metric']} against {d['order_column']} in {d['table_id']} and verify Spearman rho={d['spearman_rho']} "
                f"(p={d['spearman_p']}) and clean slope={d['clean_linear_slope']} against instrument calibration logs."
            ),
            "target_locator": f"{d['table_id']}::{d['order_column']}",
            "reproducible_check": "Check whether run order is confounded with batch or treatment assignment.",
        })
        idx += 1

    for b in [x for x in batch_checks if x["shift_detected"]][:5]:
        steps.append({
            "step_id": f"VER-{idx:02d}",
            "action": (
                f"Verify {b['factor_column']} shift in {b['table_id']}::{b['metric']} "
                f"(ANOVA F={b['anova_all_data']['f_stat']}, eta^2={b['anova_all_data']['eta_squared']}, p={b['anova_all_data']['p_value']}) "
                f"against reagent lot/operator/split records."
            ),
            "target_locator": f"{b['table_id']}::{b['factor_column']}",
            "reproducible_check": f"Compare level means all={b['level_means_all_data']} vs excl_flagged={b['level_means_excl_flagged']}.",
        })
        idx += 1

    for sr in scripts[:4]:
        if sr["parameters"]:
            p0 = sr["parameters"][0]
            steps.append({
                "step_id": f"VER-{idx:02d}",
                "action": f"Audit analysis script {sr['file']} constants/cutoffs (e.g., {p0['name']}={p0['expression']} at {p0['locator']}) for hidden filtering or unit scaling.",
                "target_locator": p0["locator"],
                "reproducible_check": "Confirm script thresholds match reported methodology without undocumented exclusions.",
            })
            idx += 1

    if ambiguities:
        steps.append({
            "step_id": f"VER-{idx:02d}",
            "action": f"Resolve {len(ambiguities)} preserved source ambiguity item(s) (e.g., {ambiguities[0]['type']} at {ambiguities[0]['locator']}) with primary protocol/author.",
            "target_locator": ambiguities[0]["locator"],
            "reproducible_check": "Confirm exact units, normalization rules, and pass/fail thresholds before making go/no-go decisions.",
        })

    if not steps:
        steps.append({
            "step_id": "VER-01",
            "action": "Re-verify descriptive group means, SDs, medians, and IQRs directly from raw ingested tables to confirm clean-run baseline.",
            "target_locator": "exp_data_index.json",
            "reproducible_check": "Zero discrepancies between recomputed group statistics and reported values.",
        })
    return steps


def _build_followup_plan(hypotheses, control_qc_reports, drift_checks, batch_checks, ambiguities):
    top_hyps = [h for h in hypotheses if h["confidence_tier"] in ("PRIMARY_CANDIDATE", "SECONDARY_CANDIDATE")][:3]
    top_names = [h["category"] for h in top_hyps] or ["genuine_scientific_phenomenon_or_regime_shift"]
    has_ctrl_fail = any(c["issues"] for c in control_qc_reports)
    has_drift = any(d["drift_detected"] for d in drift_checks)
    has_batch = any(b["shift_detected"] for b in batch_checks)

    return {
        "hypotheses_and_variables": (
            f"Discriminate among top candidate causes {top_names} via targeted diagnostic verification before full replication; "
            f"track primary response metric(s) as DV, condition/treatment as IV, and batch/operator/run_order as explicit blocking covariates [NEEDS_DIAGNOSTIC_RUN]."
        ),
        "controls": (
            "Mandatory fresh solvent/matrix blank, negative control, certified positive/reference control, and interleaved QC check standards "
            "(placed at start, midpoint, and end of run sequence)."
            + (" Prioritize control-only pre-check because control QC failure was detected." if has_ctrl_fail else "")
        ),
        "equipment_and_materials": (
            "Record exact instrument ID, calibration certificate/timestamp, sensor full-scale limit, software export version, and reagent/specimen lot numbers; "
            "avoid mixing unbridged reagent lots within a single diagnostic run."
        ),
        "time_and_cost_constraints": (
            "Two-stage minimal-cost design: Stage A (zero wet-lab cost) audits raw exports, formulas, and calibration/device logs; "
            "Stage B (minimal diagnostic batch, e.g., 1 control block + targeted bridging replicates) runs only if Stage A cannot resolve the top two hypotheses."
        ),
        "parameter_ranges": (
            "Randomize sample run order across conditions and batches; include >= 5 independent replicates per group (enabling robust IQR/MAD and Grubbs power); "
            + ("add interleaved calibration/drift standards every 5-8 injections; " if has_drift else "")
            + ("use balanced split-lot bridging across suspect and reference batches; " if has_batch else "")
            + "densify sampling around observed inflection points or acceptance boundaries."
        ),
        "risks_and_exception_handling": (
            "Define pre-registered stop/abort criteria: halt and recalibrate if blank exceeds 10% of signal or documented LOD, positive control CV exceeds 15%, "
            "sensor hits saturation rail, or > 10% of traces truncate; retain ALL raw measurements and report both full-data and sensitivity tracks."
        ),
        "prioritized_discriminating_experiments": [
            {
                "target_hypothesis": h["category"],
                "epistemic_status": h["epistemic_status"],
                "checks": h["minimal_discriminating_checks"],
            }
            for h in top_hyps
        ],
    }


def _build_confirmation_items(hypotheses, ambiguities, control_qc_reports, anomalies):
    items = [
        {
            "domain": "expert_root_cause_signoff",
            "status": "[HYPOTHESIS_UNCONFIRMED]",
            "detail": (
                "All ranked root-cause hypotheses are data-derived diagnostic candidates until verified against raw instrument exports, "
                "physical lab logs, or a targeted diagnostic rerun; do NOT treat unconfirmed hypotheses as established facts."
            ),
        },
        {
            "domain": "equipment_and_calibration_readiness",
            "status": "[NEEDS_DIAGNOSTIC_RUN]",
            "detail": "Instrument calibration status, full-scale sensor bounds, and reagent expiration dates require operator verification before executing follow-up runs.",
        },
        {
            "domain": "safety_and_ethics",
            "status": "[NOT_REPORTED]",
            "detail": "Dataset does not contain biosafety/chemical/mechanical SOP clearance or ethics approval metadata; confirm institutional safety compliance before any wet-lab or mechanical re-testing.",
        },
    ]
    if ambiguities:
        items.append({
            "domain": "source_unit_method_threshold_ambiguities",
            "status": "[AMBIGUOUS_UNIT_OR_METHOD]",
            "detail": f"{len(ambiguities)} source ambiguity item(s) retained verbatim without silent normalization (first: {ambiguities[0]['detail']}).",
        })
    if any(c["issues"] for c in control_qc_reports):
        items.append({
            "domain": "control_qc_invalidity_gate",
            "status": "[NEEDS_DIAGNOSTIC_RUN]",
            "detail": "Control QC failure/warning detected; obtain expert review before using affected run readings for quantitative decisions.",
        })
    if anomalies:
        items.append({
            "domain": "outlier_retention_policy",
            "status": "POLICY_ENFORCED",
            "detail": f"{len(anomalies)} anomalous point(s) flagged; per anti-silent-deletion discipline, both all-data and excluding-flagged-outliers statistics must remain reported.",
        })
    return items


def render_markdown_summary(report, index):
    cid = report.get("case_id") or "[NOT_REPORTED]"
    sc = report["summary_counts"]
    lines = [
        "# Experimental Result Interpretation & Anomaly Diagnosis Report",
        "",
        f"> **Case ID**: `{cid}`",
        f"> **Tables Analyzed**: {sc['tables_analyzed']} | **Anomalies Flagged**: {sc['anomalies_flagged']} | "
        f"**Control QC Issues**: {sc['control_qc_failures']} | **Drift Signals**: {sc['drift_signals_detected']} | "
        f"**Batch/Factor Shifts**: {sc['batch_or_factor_shifts_detected']} | **Ambiguities Preserved**: {sc['source_ambiguities_preserved']}",
        "",
        "## 1. Result Trends & Quantitative Summary",
        "",
    ]
    if report["trend_analyses"]:
        for tr in report["trend_analyses"][:15]:
            if "group_comparisons" in tr:
                comps = "; ".join(
                    f"{c['group']} vs {c['vs_reference_group']}: delta={c['delta']} ({c['delta_pct']}%)"
                    for c in tr["group_comparisons"][:6]
                )
                lines.append(f"- **{tr['table_id']}::{tr['metric']}** (`{tr['unit']}`, by `{tr['axis']}`): {comps}")
            else:
                lines.append(
                    f"- **{tr['table_id']}::{tr['metric']}** (`{tr['unit']}` vs `{tr['axis']}` over `{tr['interval']}`): "
                    f"direction=`{tr['direction']}`, slope_all={tr['slope_all']}, slope_excl_flagged={tr['slope_excl_flagged']}, "
                    f"rho_excl_flagged={tr['spearman_rho_excl_flagged']}, inflection_x={tr['inflection_x']}, plateau={tr['plateau_detected']}"
                )
    else:
        lines.append("- No multi-point ordered series or multi-group comparisons detected; see Group Statistics below.")

    lines += [
        "",
        "## 2. Control & QC Audit + Dual-Track Sensitivity Table",
        "",
        "### 2.1 Control QC, Drift & Batch Checks",
        "",
    ]
    if report["control_qc"]:
        for c in report["control_qc"]:
            lines.append(
                f"- **Control QC** `{c['table_id']}::{c['metric']}`: status=`{c['status']}` | "
                f"neg/blank={c['negative_blank_stats']} | pos/ref={c['positive_reference_stats']}"
            )
            for iss in c["issues"]:
                lines.append(f"  - `{iss['code']}` ({iss['severity']}): {iss['detail']} [locators: {', '.join(iss['locators'][:3])}]")
    else:
        lines.append("- Control QC: `[NOT_REPORTED]` — no labeled blank/negative/positive control group auto-detected.")

    for d in report["drift_checks"]:
        lines.append(
            f"- **Run-Order Drift** `{d['table_id']}::{d['metric']}` vs `{d['order_column']}` (n={d['n']}): "
            f"drift_detected=`{d['drift_detected']}`, Spearman rho={d['spearman_rho']} (p={d['spearman_p']}), "
            f"clean rho={d['clean_spearman_rho']} (p={d['clean_spearman_p']}), slope={d['linear_slope']}"
        )
    for b in report["batch_checks"]:
        lines.append(
            f"- **Factor Shift** `{b['table_id']}::{b['metric']}` by `{b['factor_column']}`: "
            f"shift_detected=`{b['shift_detected']}`, ANOVA F={b['anova_all_data']['f_stat']}, "
            f"eta^2={b['anova_all_data']['eta_squared']}, p={b['anova_all_data']['p_value']}, "
            f"confounded_with_run_order=`{b['confounded_with_run_order']}`"
        )

    lines += [
        "",
        "### 2.2 Group Statistics & Dual-Track Sensitivity (All Data vs Excl. Flagged Outliers)",
        "",
        "| Table / Metric / Group | All Data (`n`, Mean +/- SD, Median [IQR], CV%) | Excl. Flagged (`n`, Mean +/- SD, Median [IQR], CV%) | Delta (Mean / SD) | Stability | Locator |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    sens_map = {(s["table_id"], s["metric"], s["group"]): s for s in report["sensitivity_comparisons"]}
    for gs in report["group_stats"][:40]:
        key = (gs["table_id"], gs["metric"], gs["group"])
        sa = gs["stats"]
        s_all_str = f"n={sa['n']}, {sa['mean']} +/- {sa['sd']}, med={sa['median']} [IQR={sa['iqr']}], CV={sa['cv_pct']}%"
        if key in sens_map:
            sc = sens_map[key]
            ec = sc["excluding_flagged_outliers"]
            s_cln_str = f"n={ec['n']}, {ec['mean']} +/- {ec['sd']}, med={ec['median']} [IQR={ec['iqr']}], CV={ec['cv_pct']}%"
            d_str = f"mean {sc['mean_delta']} ({sc['mean_delta_pct']}%), SD red {sc['sd_reduction_pct']}%"
            stab = sc["conclusion_stability"]
        else:
            s_cln_str = "No flagged outliers (identical to All Data)"
            d_str = "0 (0%)"
            stab = "ROBUST"
        lines.append(f"| `{gs['table_id']}::{gs['metric']}::{gs['group']}` | {s_all_str} | {s_cln_str} | {d_str} | `{stab}` | `{gs['locator']}` |")

    lines += [
        "",
        "## 3. Localized Anomaly Inventory",
        "",
    ]
    if report["anomalies"]:
        lines += [
            "| ID | Dimensions | Metric & Value | Peer Median / Mean +/- SD | Rules Triggered | Severity | Locator |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
        for a in report["anomalies"][:40]:
            dims = ", ".join(f"{k}={v}" for k, v in a["dimensions"].items())
            pm = a.get("peer_mean")
            psd = a.get("peer_sd")
            peer_str = f"{a.get('peer_median')} / {pm} +/- {psd}" if (pm is not None and psd is not None) else f"{a.get('peer_median')}"
            lines.append(
                f"| `{a['anomaly_id']}` | {dims} | `{a['metric']}={a['observed_value']}` | "
                f"{peer_str} | `{', '.join(a['rules_triggered'])}` | "
                f"`{a['severity']}` | `{a['locator']}` |"
            )
    else:
        lines.append("- Zero statistical or physical anomalies flagged under active thresholds (`ModZ > 3.5`, `Tukey 1.5/3*IQR`, `Grubbs alpha=0.05`, physical bounds).")

    lines += [
        "",
        "## 4. Differential Root-Cause Diagnosis (Ranked)",
        "",
        "| Rank | Category | Tier | Epistemic Status | Evidence FOR | Evidence AGAINST | Minimal Discriminating Check |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for h in report["differential_hypotheses"]:
        ef = "; ".join(h["evidence_for"][:2]).replace("|", "/")
        ea = "; ".join(h["evidence_against"][:2]).replace("|", "/")
        mc = "; ".join(h["minimal_discriminating_checks"][:1]).replace("|", "/")
        lines.append(
            f"| {h['rank']} | `{h['category']}` | `{h['confidence_tier']}` | `{h['epistemic_status']}` | {ef} | {ea} | {mc} |"
        )

    lines += [
        "",
        "## 5. Executable Verification Checklist",
        "",
    ]
    for st in report["verification_checklist"]:
        lines.append(f"- **{st['step_id']}** (`{st['target_locator']}`): {st['action']} *Check*: {st['reproducible_check']}")

    fp = report["followup_experimental_plan"]
    lines += [
        "",
        "## 6. Follow-Up Experimental Design & Confirmation Items",
        "",
        f"- **Hypotheses & Variables**: {fp['hypotheses_and_variables']}",
        f"- **Controls**: {fp['controls']}",
        f"- **Equipment & Materials**: {fp['equipment_and_materials']}",
        f"- **Time & Cost Constraints**: {fp['time_and_cost_constraints']}",
        f"- **Parameter Ranges**: {fp['parameter_ranges']}",
        f"- **Risks & Exception Handling**: {fp['risks_and_exception_handling']}",
        "",
        "### Confirmation Items & Preserved Ambiguities",
        "",
    ]
    for ci in report["confirmation_items"]:
        lines.append(f"- **{ci['domain']}** (`{ci['status']}`): {ci['detail']}")
    for amb in report["preserved_ambiguities"][:15]:
        lines.append(f"- **{amb['tag']}** (`{amb['locator']}`): {amb['detail']}")

    return "\n".join(lines) + "\n"


def build_checkpoint_result(report, index, case_json_path=None):
    case_info = index.get("case", {})
    case_id = case_info.get("case_id")
    req_keys = list(case_info.get("required_output_keys", []))

    if case_json_path and os.path.isfile(case_json_path):
        try:
            raw_case = json.loads(open(case_json_path, "r", encoding="utf-8-sig").read())
            case_id = raw_case.get("case_id") or raw_case.get("id") or case_id
            oc = raw_case.get("output_contract")
            if isinstance(oc, dict):
                for k in (oc.get("required_fields") or oc.get("required") or (oc.get("schema") or {}).get("required") or []):
                    if k not in req_keys:
                        req_keys.append(str(k))
                if isinstance(oc.get("fields"), dict):
                    for k in oc["fields"].keys():
                        if k not in req_keys:
                            req_keys.append(str(k))
            elif isinstance(oc, list):
                for item in oc:
                    k = item["name"] if isinstance(item, dict) and item.get("name") else (item if isinstance(item, str) else None)
                    if k and k not in req_keys:
                        req_keys.append(str(k))
        except Exception:
            pass

    sources = [
        {"path": f["path"], "role": f["role"], "sha256_16": f["sha256_16"], "size_bytes": f["size_bytes"]}
        for f in index.get("file_inventory", [])[:100]
    ]
    uncertainty = [
        f"{a['tag']} ({a['locator']}): {a['detail']}"
        for a in report.get("preserved_ambiguities", [])
    ]
    for h in report.get("differential_hypotheses", [])[:3]:
        if h["evidence_score"] > 0:
            uncertainty.append(f"{h['epistemic_status']} {h['category']}: {h['correlation_vs_causation_risk']}")
    if not uncertainty:
        uncertainty.append("No unresolved statistical anomalies detected in ingested data; independent replication remains required for causal generalization.")

    res = {
        "case_id": case_id or "[NOT_REPORTED]",
        "status": "partial_checkpoint",
        "summary": (
            f"Deterministic pre-diagnosis checkpoint: analyzed {report['summary_counts']['tables_analyzed']} table(s), "
            f"flagged {report['summary_counts']['anomalies_flagged']} anomaly(ies), "
            f"{report['summary_counts']['control_qc_failures']} control QC issue(s), "
            f"{report['summary_counts']['drift_signals_detected']} drift signal(s), "
            f"{report['summary_counts']['batch_or_factor_shifts_detected']} batch/factor shift(s)."
        ),
        "trends": report["trend_analyses"],
        "group_stats": report["group_stats"],
        "control_qc": report["control_qc"],
        "drift_checks": report["drift_checks"],
        "batch_checks": report["batch_checks"],
        "anomalies": report["anomalies"],
        "sensitivity_comparisons": report["sensitivity_comparisons"],
        "differential_hypotheses": report["differential_hypotheses"],
        "verification_checklist": report["verification_checklist"],
        "followup_experimental_plan": report["followup_experimental_plan"],
        "confirmation_items": report["confirmation_items"],
        "sources": sources,
        "uncertainty": uncertainty,
        "change_records": [
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "stage": "stage_2_checkpoint",
                "note": "Initialized deterministic statistical & differential-diagnosis checkpoint via anomaly_diagnosis_engine.py.",
            }
        ],
    }

    # Ensure every output_contract required key exists with grounded structured content
    key_fallback_map = {
        "result_trends": res["trends"],
        "trend_analysis": res["trends"],
        "anomaly_points": res["anomalies"],
        "outliers": res["anomalies"],
        "root_causes": res["differential_hypotheses"],
        "possible_causes": res["differential_hypotheses"],
        "hypotheses": res["differential_hypotheses"],
        "verification_steps": res["verification_checklist"],
        "recheck_steps": res["verification_checklist"],
        "followup_plan": res["followup_experimental_plan"],
        "next_experiments": res["followup_experimental_plan"],
        "experimental_plan": res["followup_experimental_plan"],
        "evidence_and_risks": {
            "control_qc": res["control_qc"],
            "sensitivity_comparisons": res["sensitivity_comparisons"],
            "uncertainty": res["uncertainty"],
        },
        "risks": res["confirmation_items"],
        "report_path": "/app/output/experiment_diagnosis_report.md",
    }
    for k in req_keys:
        if k not in res or res[k] in (None, "", [], {}):
            kl = k.lower()
            if kl in key_fallback_map:
                res[k] = key_fallback_map[kl]
            elif "trend" in kl:
                res[k] = res["trends"] or res["group_stats"]
            elif "anomal" in kl or "outlier" in kl or "err" in kl:
                res[k] = res["anomalies"]
            elif "cause" in kl or "hypo" in kl or "diagnos" in kl:
                res[k] = res["differential_hypotheses"]
            elif "verif" in kl or "check" in kl or "audit" in kl:
                res[k] = res["verification_checklist"]
            elif "follow" in kl or "plan" in kl or "design" in kl or "next" in kl or "recommend" in kl:
                res[k] = res["followup_experimental_plan"]
            elif "confirm" in kl or "risk" in kl:
                res[k] = res["confirmation_items"]
            elif "sensitiv" in kl:
                res[k] = res["sensitivity_comparisons"]
            elif "control" in kl or "qc" in kl:
                res[k] = res["control_qc"]
            elif "stat" in kl or "metric" in kl or "summary" in kl:
                res[k] = res["summary"]
            else:
                res[k] = {
                    "note": f"Populated in Stage-2 checkpoint for contract field '{k}'; refine in Stage-3 synthesis.",
                    "summary": res["summary"],
                    "status": "[NEEDS_STAGE3_REFINEMENT]",
                }
    return res


def main():
    ap = argparse.ArgumentParser(description="Deterministic experimental anomaly, QC, sensitivity, and differential root-cause engine.")
    ap.add_argument("--index", required=True, help="Path to exp_data_index.json generated by Script 1")
    ap.add_argument("--out", required=True, help="Output path for anomaly_report.json")
    ap.add_argument("--markdown-out", default=None, help="Optional Markdown summary output path")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to initialize early /app/output/result.json checkpoint")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json for output_contract alignment")
    ap.add_argument("--z-thresh", type=float, default=3.5, help="Modified Z-score (MAD) threshold (default: 3.5)")
    ap.add_argument("--iqr-mult", type=float, default=1.5, help="Tukey IQR mild multiplier (default: 1.5)")
    ap.add_argument("--drift-corr", type=float, default=0.65, help="Absolute Spearman rho threshold for drift (default: 0.65)")
    ap.add_argument("--alpha", type=float, default=0.05, help="Significance level for Grubbs/drift/ANOVA (default: 0.05)")
    args = ap.parse_args()

    with open(args.index, "r", encoding="utf-8") as f:
        index = json.load(f)

    report = analyze_index(
        index,
        z_thresh=args.z_thresh,
        iqr_mult=args.iqr_mult,
        drift_corr=args.drift_corr,
        alpha=args.alpha,
    )

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    if args.markdown_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.markdown_out)), exist_ok=True)
        md_text = render_markdown_summary(report, index)
        with open(args.markdown_out, "w", encoding="utf-8", newline="\n") as f:
            f.write(md_text)

    if args.init_checkpoint:
        os.makedirs(os.path.dirname(os.path.abspath(args.init_checkpoint)), exist_ok=True)
        chk = build_checkpoint_result(report, index, case_json_path=args.case_json)
        with open(args.init_checkpoint, "w", encoding="utf-8", newline="\n") as f:
            json.dump(chk, f, ensure_ascii=False, indent=2)

    sc = report["summary_counts"]
    top_h = report["differential_hypotheses"][0]["category"] if report["differential_hypotheses"] else "none"
    print(
        f"[anomaly_diagnosis_engine] OK | anomalies={sc['anomalies_flagged']} | "
        f"ctrl_qc_issues={sc['control_qc_failures']} | drift={sc['drift_signals_detected']} | "
        f"batch_shifts={sc['batch_or_factor_shifts_detected']} | top_hypothesis={top_h} -> {args.out}"
    )


if __name__ == "__main__":
    main()
