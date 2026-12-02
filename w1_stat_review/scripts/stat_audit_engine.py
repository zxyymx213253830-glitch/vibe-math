#!/usr/bin/env python3
"""Deterministic statistical recomputation and methodological audit engine.

Implements zero-dependency pure-Python special functions (regularized incomplete beta
and gamma via Lentz's continued fraction + erfc) with optional scipy acceleration to
recompute exact p-values for t, F, chi2, z, and Pearson r with rounding-interval
feasibility checks. Also runs CI consistency, count/percentage arithmetic, GRIM
(integer-scale guarded), subgroup-N & df coherence, cross-section consistency, and
study-design-aware 5-core / 6-broad facet auditing without forced defect bias.

Outputs:
  - <work_dir>/stat_audit.json
  - Optional early checkpoints: --emit-draft-report and --emit-draft-result
"""

import argparse
import json
import math
import os
import re
import sys

SCHEMA_VERSION = "1.0.0"

try:
    from scipy import stats as _scipy_stats  # type: ignore
    HAS_SCIPY = True
except Exception:
    _scipy_stats = None
    HAS_SCIPY = False


# ---------------------------------------------------------------------------
# Pure-Python Special Functions (Zero-Dependency Exact Distribution Backend)
# ---------------------------------------------------------------------------

def _betacf(a, b, x):
    """Modified Lentz's continued fraction for regularized incomplete beta I_x(a, b)."""
    maxit = 300
    eps = 3.0e-13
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
    for m in range(1, maxit + 1):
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


def reg_inc_beta(a, b, x):
    """Regularized incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    if a <= 0.0 or b <= 0.0:
        return float("nan")
    ln_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    bt = math.exp(ln_bt) if ln_bt > -740.0 else 0.0
    if x < (a + 1.0) / (a + b + 2.0):
        val = bt * _betacf(a, b, x) / a
    else:
        val = 1.0 - bt * _betacf(b, a, 1.0 - x) / b
    return max(0.0, min(1.0, val))


def reg_inc_gamma_upper(a, x):
    """Regularized upper incomplete gamma function Q(a, x) = Gamma(a, x) / Gamma(a)."""
    if a <= 0.0:
        return float("nan")
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        # Series representation for lower P(a, x)
        ap = a
        s = 1.0 / a
        delta = s
        for _ in range(400):
            ap += 1.0
            delta *= x / ap
            s += delta
            if abs(delta) < abs(s) * 3.0e-13:
                break
        ln_pref = -x + a * math.log(x) - math.lgamma(a)
        p_low = s * math.exp(ln_pref) if ln_pref > -740.0 else 0.0
        return max(0.0, min(1.0, 1.0 - p_low))
    # Continued fraction for upper Q(a, x)
    fpmin = 1.0e-300
    b = x + 1.0 - a
    c = 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, 400):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3.0e-13:
            break
    ln_pref = -x + a * math.log(x) - math.lgamma(a)
    val = math.exp(ln_pref) * h if ln_pref > -740.0 else 0.0
    return max(0.0, min(1.0, val))


def norm_ppf(p):
    """Acklam's rational approximation to standard normal inverse CDF (err < 1.2e-9)."""
    if p <= 0.0 or p >= 1.0:
        return float("nan")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
               ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)
    if p > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        return -(((((c[0]*q + c[1])*q + c[2])*q + c[3])*q + c[4])*q + c[5]) / \
                ((((d[0]*q + d[1])*q + d[2])*q + d[3])*q + 1.0)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r + a[1])*r + a[2])*r + a[3])*r + a[4])*r + a[5])*q / \
           (((((b[0]*r + b[1])*r + b[2])*r + b[3])*r + b[4])*r + 1.0)


def compute_p_value(stat_type, value, df1=None, df2=None, use_scipy=True):
    """Compute exact two-tailed (t, z, r) or upper-tail (F, chi2) p-value."""
    can_scipy = use_scipy and HAS_SCIPY and _scipy_stats is not None
    if stat_type == "z":
        if can_scipy:
            return float(2.0 * _scipy_stats.norm.sf(abs(value)))
        return math.erfc(abs(value) / math.sqrt(2.0))
    if stat_type == "t":
        if df1 is None or df1 <= 0:
            return None
        if can_scipy:
            return float(2.0 * _scipy_stats.t.sf(abs(value), df1))
        x = df1 / (df1 + value * value)
        return reg_inc_beta(df1 / 2.0, 0.5, x)
    if stat_type == "F":
        if df1 is None or df2 is None or df1 <= 0 or df2 <= 0 or value < 0:
            return None
        if can_scipy:
            return float(_scipy_stats.f.sf(value, df1, df2))
        x = df2 / (df2 + df1 * value)
        return reg_inc_beta(df2 / 2.0, df1 / 2.0, x)
    if stat_type == "chi2":
        if df1 is None or df1 <= 0 or value < 0:
            return None
        if can_scipy:
            return float(_scipy_stats.chi2.sf(value, df1))
        return reg_inc_gamma_upper(df1 / 2.0, value / 2.0)
    if stat_type == "r":
        if df1 is None or df1 <= 0 or abs(value) > 1.0:
            return None
        if abs(value) >= 1.0:
            return 0.0
        t_val = abs(value) * math.sqrt(df1 / (1.0 - value * value))
        return compute_p_value("t", t_val, df1=df1, use_scipy=use_scipy)
    return None


def fmt_locator(loc, src_map):
    if not loc:
        return "unknown_location"
    sid = loc.get("source_id", "")
    fname = src_map.get(sid, sid)
    parts = [fname]
    if loc.get("page") is not None:
        parts.append(f"p.{loc['page']}")
    if loc.get("table_id"):
        parts.append(loc["table_id"])
    elif loc.get("section_id"):
        parts.append(loc["section_id"])
    if loc.get("paragraph_id") and loc.get("paragraph_id") != loc.get("table_id"):
        parts.append(loc["paragraph_id"])
    if loc.get("line_start") is not None:
        parts.append(f"L{loc['line_start']}")
    return ", ".join(parts)


class FindingRegistry:
    def __init__(self, src_map):
        self.src_map = src_map
        self.findings = []
        self.sound_practices = []
        self._dedup = set()

    def add(
        self,
        core_facet,
        broad_facet,
        check_id,
        category,
        severity,
        title,
        evidence,
        locator,
        quote,
        revision,
        computed=None,
        reported=None,
        honesty_marker=None,
    ):
        # Enforce strict anti-bias severity calibration
        if category == "sound_practice":
            severity = "info"
        elif category == "advisory_suggestion" and severity in {"critical", "major"}:
            severity = "minor"
        elif category == "insufficient_evidence" and severity == "critical":
            severity = "major"

        loc_str = fmt_locator(locator, self.src_map)
        dedup_key = (check_id, category, loc_str, title[:80])
        if dedup_key in self._dedup:
            return None
        self._dedup.add(dedup_key)

        if category == "sound_practice":
            fid = f"SP-{len(self.sound_practices) + 1:03d}"
            item = {
                "finding_id": fid,
                "core_facet": core_facet,
                "broad_facet": broad_facet,
                "check_id": check_id,
                "category": category,
                "severity": "info",
                "title": title,
                "locator": locator or {},
                "locator_text": loc_str,
                "quote": quote or "",
                "evidence": evidence,
                "reported": reported,
                "computed": computed,
                "honesty_marker": honesty_marker,
                "revision": revision or "No revision needed; retain this sound practice.",
            }
            self.sound_practices.append(item)
            return item

        fid = f"F-{len(self.findings) + 1:03d}"
        item = {
            "finding_id": fid,
            "core_facet": core_facet,
            "broad_facet": broad_facet,
            "check_id": check_id,
            "category": category,
            "severity": severity,
            "title": title,
            "locator": locator or {},
            "locator_text": loc_str,
            "quote": quote or "",
            "evidence": evidence,
            "reported": reported,
            "computed": computed,
            "honesty_marker": honesty_marker,
            "revision": revision,
        }
        self.findings.append(item)
        return item


# ---------------------------------------------------------------------------
# Audit Module 1: Statcheck Exact P-Value Recomputation
# ---------------------------------------------------------------------------

def audit_test_statistics(stat_index, reg, use_scipy=True):
    test_stats = stat_index.get("extracted_statistics", {}).get("test_statistics", [])
    standalone_ps = stat_index.get("extracted_statistics", {}).get("standalone_p_values", [])
    records = []
    consistent_cnt = 0
    discrepancy_cnt = 0
    one_tail_uncertain_cnt = 0

    for st in test_stats:
        stype = st["type"]
        val = st["value"]
        df1 = st.get("df1")
        df2 = st.get("df2")
        op = st.get("p_operator")
        pv = st.get("p_value")
        loc = st.get("locator", {})
        quote = st.get("quote", "")
        sided = st.get("sidedness_hint", "unspecified")

        # Check impossible values first
        if stype == "r" and abs(val) > 1.0:
            discrepancy_cnt += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-01",
                "verified_error", "critical",
                f"Impossible Pearson correlation coefficient r = {val}",
                f"Correlation coefficient |r| must lie in [0, 1], but reported r = {val}.",
                loc, quote,
                "Verify and correct the correlation coefficient against raw statistical output.",
                reported={"type": "r", "value": val}, computed={"valid_range": "[-1, 1]"},
            )
            records.append({"stat_id": st["stat_id"], "status": "impossible_value", "type": stype})
            continue

        if stype in {"F", "chi2"} and val < 0:
            discrepancy_cnt += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-01",
                "verified_error", "critical",
                f"Impossible negative {stype} statistic ({val})",
                f"{stype} statistics are non-negative by definition, but {stype} = {val} is reported.",
                loc, quote,
                f"Verify and correct the reported {stype} statistic from original statistical software output.",
                reported={"type": stype, "value": val}, computed={"valid_range": "[0, inf)"},
            )
            records.append({"stat_id": st["stat_id"], "status": "impossible_value", "type": stype})
            continue

        if (df1 is not None and df1 <= 0) or (df2 is not None and df2 <= 0):
            discrepancy_cnt += 1
            reg.add(
                "result_reporting", "statistical_reporting", "RR-01",
                "verified_error", "major",
                f"Non-positive degrees of freedom for {stype} test",
                f"Degrees of freedom must be positive, but reported df1={df1}, df2={df2}.",
                loc, quote,
                "Verify sample size and model degrees of freedom and correct the reported df.",
                reported={"df1": df1, "df2": df2},
            )
            records.append({"stat_id": st["stat_id"], "status": "impossible_df", "type": stype})
            continue

        # Missing df for t, F, chi2, r
        if stype in {"t", "chi2"} and df1 is None:
            reg.add(
                "result_reporting", "statistical_reporting", "RR-04",
                "reporting_standard", "minor",
                f"Missing degrees of freedom for {stype} = {st['value_str']}",
                f"Test statistic {stype} = {st['value_str']} is reported without degrees of freedom, preventing exact p-value recomputation [NOT_REPORTED].",
                loc, quote,
                f"Report exact degrees of freedom alongside {stype} (e.g., {stype}(df) = {st['value_str']}).",
                reported={"type": stype, "value": val, "p": st.get("p_str")},
                honesty_marker="[NOT_REPORTED]",
            )
            records.append({"stat_id": st["stat_id"], "status": "missing_df", "type": stype})
            continue

        if stype == "r" and df1 is None:
            n_ctx = st.get("n_context")
            if n_ctx and n_ctx > 2:
                df1 = float(n_ctx - 2)
            else:
                records.append({"stat_id": st["stat_id"], "status": "missing_df_or_n", "type": stype})
                continue

        if pv is None or op is None:
            records.append({"stat_id": st["stat_id"], "status": "no_p_reported", "type": stype})
            continue

        if pv < 0.0 or pv > 1.0:
            discrepancy_cnt += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-01",
                "verified_error", "critical",
                f"Impossible p-value ({op} {pv}) for {st['stat_id']}",
                f"Probabilities must satisfy 0 <= p <= 1, but reported p {op} {pv}.",
                loc, quote,
                "Verify and correct the invalid p-value.",
                reported={"p_operator": op, "p_value": pv},
            )
            records.append({"stat_id": st["stat_id"], "status": "impossible_p", "type": stype})
            continue

        # Compute exact p-value and rounding-feasible interval [p_min, p_max]
        val_dec = st.get("value_decimals", 2)
        half_ulp = 0.5 * (10.0 ** (-val_dec))
        mag = abs(val)
        mag_hi = min(0.9999999, mag + half_ulp) if stype == "r" else mag + half_ulp
        mag_lo = max(0.0, mag - half_ulp)

        p_mid = compute_p_value(stype, mag, df1=df1, df2=df2, use_scipy=use_scipy)
        p_min = compute_p_value(stype, mag_hi, df1=df1, df2=df2, use_scipy=use_scipy)
        p_max = compute_p_value(stype, mag_lo, df1=df1, df2=df2, use_scipy=use_scipy)
        if p_mid is None or p_min is None or p_max is None:
            records.append({"stat_id": st["stat_id"], "status": "not_computable", "type": stype})
            continue
        if p_min > p_max:
            p_min, p_max = p_max, p_min

        # Reported p tolerance
        p_dec = st.get("p_decimals")
        p_half = 0.5 * (10.0 ** (-p_dec)) if p_dec is not None else 0.005
        # Conservative tolerance cushion against intermediate rounding
        eps = max(p_half, 1e-4) + 1e-6

        def matches_interval(lo, hi):
            if op == "=":
                return (pv + eps >= lo) and (pv - eps <= hi)
            if op in {"<", "<="}:
                return lo <= pv + 1e-6
            if op in {">", ">="}:
                return hi >= pv - 1e-6
            return False

        two_tail_ok = matches_interval(p_min, p_max)
        one_tail_ok = (stype in {"t", "z", "r"}) and matches_interval(p_min / 2.0, p_max / 2.0)

        rec = {
            "stat_id": st["stat_id"],
            "type": stype,
            "value": val,
            "df1": df1,
            "df2": df2,
            "reported_p": f"{op} {st.get('p_str')}",
            "computed_p_two_tailed": round(p_mid, 6),
            "computed_p_interval": [round(p_min, 6), round(p_max, 6)],
            "sidedness_hint": sided,
            "locator_text": fmt_locator(loc, reg.src_map),
        }

        if two_tail_ok or (sided == "one_tailed" and one_tail_ok):
            consistent_cnt += 1
            rec["status"] = "consistent"
        elif one_tail_ok:
            one_tail_uncertain_cnt += 1
            rec["status"] = "one_tailed_match_only"
            reg.add(
                "result_reporting", "statistical_reporting", "RR-01",
                "needs_verification", "minor",
                f"Possible one-tailed p-value discrepancy for {stype} = {st['value_str']}",
                (
                    f"Recomputed two-tailed p = {p_mid:.4f} (feasible interval [{p_min:.4f}, {p_max:.4f}]), "
                    f"while one-tailed p = {p_mid / 2.0:.4f} matches reported p {op} {st.get('p_str')}. "
                    "One-tailed testing was not explicitly declared at this location [NEEDS_VERIFICATION]."
                ),
                loc, quote,
                "Clarify whether a pre-specified one-tailed test was intended (and justify directionality) or update to the two-tailed p-value.",
                reported={"stat": f"{stype}={st['value_str']}", "df1": df1, "df2": df2, "p": f"{op} {st.get('p_str')}"},
                computed={"p_two_tailed": round(p_mid, 6), "p_one_tailed": round(p_mid / 2.0, 6)},
                honesty_marker="[NEEDS_VERIFICATION]",
            )
        else:
            discrepancy_cnt += 1
            # Determine if this is a decision error at alpha = 0.05
            rep_sig = (pv < 0.05) if op in {"=", "<", "<="} else False
            if op == "<" and pv <= 0.05:
                rep_sig = True
            comp_sig = p_mid < 0.05
            decision_err = (rep_sig != comp_sig) and not (p_min < 0.05 < p_max)
            rec["status"] = "decision_error" if decision_err else "numeric_discrepancy"
            abs_diff = abs(p_mid - pv)
            if decision_err:
                sev = "critical"
            elif abs_diff >= 0.01 or (op in {"<", "<="} and p_min > pv * 1.5):
                sev = "major"
            else:
                sev = "minor"

            df_txt = f"({df1:g}, {df2:g})" if df2 is not None else (f"({df1:g})" if df1 is not None else "")
            reg.add(
                "result_reporting", "statistical_reporting", "RR-01",
                "verified_error", sev,
                f"Statcheck p-value mismatch for {stype}{df_txt} = {st['value_str']}"
                + (" [DECISION ERROR at alpha=0.05]" if decision_err else ""),
                (
                    f"Reported {stype}{df_txt} = {st['value_str']}, p {op} {st.get('p_str')}. "
                    f"Exact recomputation yields two-tailed p = {p_mid:.4f} "
                    f"(rounding-feasible interval [{p_min:.4f}, {p_max:.4f}]"
                    + (f"; one-tailed p = {p_mid / 2.0:.4f}" if stype in {"t", "z", "r"} else "")
                    + "). "
                    + ("This reverses statistical significance at alpha = 0.05." if decision_err else "Reported p-value is inconsistent with the test statistic and df beyond rounding tolerance.")
                ),
                loc, quote,
                "Re-verify the statistical software output for this test; correct the mismatched test statistic, degrees of freedom, or p-value, and check downstream claims.",
                reported={"stat": f"{stype}{df_txt}={st['value_str']}", "p": f"{op} {st.get('p_str')}"},
                computed={
                    "p_two_tailed": round(p_mid, 6),
                    "p_interval": [round(p_min, 6), round(p_max, 6)],
                    "decision_error_alpha_0_05": decision_err,
                },
            )
        records.append(rec)

    # Check standalone p-values for p = 0.000 formatting issue or impossible p > 1 / p < 0
    p000_flagged = 0
    for sp in standalone_ps:
        pv = sp["p_value"]
        op = sp["operator"]
        ps = sp["p_str"]
        loc = sp["locator"]
        quote = sp["quote"]
        if pv < 0.0 or pv > 1.0:
            reg.add(
                "result_reporting", "fact_verification", "RR-01",
                "verified_error", "critical",
                f"Impossible standalone p-value (p {op} {ps})",
                f"Reported p {op} {ps} lies outside valid probability bounds [0, 1].",
                loc, quote,
                "Verify original analysis output and replace with valid probability in [0, 1].",
                reported={"p": f"{op} {ps}"},
            )
        elif op == "=" and pv == 0.0 and p000_flagged < 5:
            p000_flagged += 1
            reg.add(
                "result_reporting", "academic_norms", "RR-04",
                "reporting_standard", "minor",
                f"Non-standard exact zero p-value reporting (p = {ps})",
                f"Reported 'p = {ps}'; continuous statistical test p-values are strictly positive and standard guidelines (APA/ICMJE) recommend reporting 'p < 0.001' (or exact scientific notation).",
                loc, quote,
                "Replace 'p = 0.000' with 'p < 0.001' or exact thresholded scientific notation.",
                reported={"p": f"= {ps}"},
            )

    if consistent_cnt > 0 and discrepancy_cnt == 0:
        first_ok = next((r for r in records if r["status"] == "consistent"), None)
        first_st = next((s for s in test_stats if first_ok and s["stat_id"] == first_ok["stat_id"]), test_stats[0])
        reg.add(
            "result_reporting", "statistical_reporting", "RR-01",
            "sound_practice", "info",
            f"All {consistent_cnt} recomputable test-statistic p-values verified consistent",
            f"Exact p-value recomputation matched all {consistent_cnt} test statistics within rounding tolerance (0 discrepancies).",
            first_st["locator"], first_st["quote"],
            "No revision required.",
            computed={"consistent_count": consistent_cnt, "discrepancy_count": 0},
        )

    return {
        "total_extracted": len(test_stats),
        "consistent": consistent_cnt,
        "discrepancies": discrepancy_cnt,
        "one_tailed_or_uncertain": one_tail_uncertain_cnt,
        "records": records,
    }


# ---------------------------------------------------------------------------
# Audit Module 2: Confidence Interval & Effect-Size Consistency
# ---------------------------------------------------------------------------

def audit_confidence_intervals(stat_index, reg):
    cis = stat_index.get("extracted_statistics", {}).get("confidence_intervals", [])
    consistent_cnt = 0
    discrepancy_cnt = 0
    records = []

    for ci in cis:
        cid = ci["ci_id"]
        label = ci["label"]
        scale = ci["scale"]
        est = ci.get("estimate")
        lvl = ci["ci_level"]
        lo = ci["ci_low"]
        hi = ci["ci_high"]
        op = ci.get("p_operator")
        pv = ci.get("p_value")
        loc = ci["locator"]
        quote = ci["quote"]
        tol = 0.5 * (10.0 ** (-min(ci.get("low_decimals", 2), ci.get("high_decimals", 2)))) + 1e-4

        issues_here = 0
        # 1. Bound ordering
        if lo > hi + 1e-9:
            issues_here += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-02",
                "verified_error", "major",
                f"Inverted confidence interval bounds [{lo}, {hi}] ({cid})",
                f"Lower {lvl}% CI bound ({lo}) exceeds upper bound ({hi}).",
                loc, quote,
                "Verify CI bounds against statistical output and correct bound order or signs.",
                reported={"ci": [lo, hi], "estimate": est},
            )

        # 2. Ratio scale positivity
        if scale == "ratio" and (lo <= 0 or hi <= 0 or (est is not None and est <= 0)):
            issues_here += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-02",
                "verified_error", "critical",
                f"Non-positive ratio measure or CI bound for {label} ({cid})",
                f"Ratio measure '{label}' must be strictly positive, but reported estimate={est}, {lvl}% CI=[{lo}, {hi}].",
                loc, quote,
                "Check whether the value was reported on the log scale without labeling or contains a transcription error.",
                reported={"label": label, "estimate": est, "ci": [lo, hi]},
            )

        # 3. Point estimate containment
        if est is not None and lo <= hi:
            if est < lo - tol or est > hi + tol:
                issues_here += 1
                reg.add(
                    "result_reporting", "fact_verification", "RR-02",
                    "verified_error", "critical",
                    f"Point estimate ({est}) lies outside its {lvl}% CI [{lo}, {hi}] ({cid})",
                    f"Reported point estimate {est} falls outside {lvl}% CI [{lo}, {hi}] (tolerance {tol:.4f}).",
                    loc, quote,
                    "Re-check estimate and confidence limits against original model output.",
                    reported={"estimate": est, "ci": [lo, hi]},
                )
            elif not ci.get("bootstrap_hint"):
                # Symmetry sanity check
                if scale == "ratio" and lo > 0 and est > 0 and hi > 0:
                    d_lo = math.log(est) - math.log(lo)
                    d_hi = math.log(hi) - math.log(est)
                    if min(d_lo, d_hi) > 0.02 and max(d_lo, d_hi) / min(d_lo, d_hi) > 2.2:
                        reg.add(
                            "result_reporting", "statistical_reporting", "RR-02",
                            "needs_verification", "minor",
                            f"Notable log-scale asymmetry in {label} {lvl}% CI [{lo}, {hi}] ({cid})",
                            (
                                f"On the log scale, log(est)-log(lo) = {d_lo:.3f} vs log(hi)-log(est) = {d_hi:.3f} "
                                f"(ratio {max(d_lo, d_hi)/min(d_lo, d_hi):.2f}). Could indicate profile-likelihood/exact CI or a transcription error [NEEDS_VERIFICATION]."
                            ),
                            loc, quote,
                            "Verify whether exact/profile-likelihood/bootstrap CIs were used (and state the CI method), or check for transcription errors.",
                            reported={"estimate": est, "ci": [lo, hi]},
                            computed={"log_lower_half": round(d_lo, 4), "log_upper_half": round(d_hi, 4)},
                            honesty_marker="[NEEDS_VERIFICATION]",
                        )
                elif scale == "linear":
                    d_lo = est - lo
                    d_hi = hi - est
                    if min(d_lo, d_hi) > max(tol * 3, 0.02) and max(d_lo, d_hi) / min(d_lo, d_hi) > 2.2:
                        reg.add(
                            "result_reporting", "statistical_reporting", "RR-02",
                            "needs_verification", "minor",
                            f"Notable asymmetry in linear {lvl}% CI [{lo}, {hi}] around {est} ({cid})",
                            (
                                f"Lower half-width ({d_lo:.3f}) differs sharply from upper half-width ({d_hi:.3f}, "
                                f"ratio {max(d_lo, d_hi)/min(d_lo, d_hi):.2f}). Verify whether asymmetric bootstrap/profile CI was used [NEEDS_VERIFICATION]."
                            ),
                            loc, quote,
                            "Clarify CI estimation method (e.g., bootstrap/BCa) or verify numbers against software output.",
                            reported={"estimate": est, "ci": [lo, hi]},
                            computed={"lower_half": round(d_lo, 4), "upper_half": round(d_hi, 4)},
                            honesty_marker="[NEEDS_VERIFICATION]",
                        )

        # 4. CI null-crossing vs claimed p-value consistency
        if lo <= hi and pv is not None and op is not None and label not in {"mean", "generic"}:
            null_val = 1.0 if scale == "ratio" else 0.0
            alpha = round(1.0 - lvl / 100.0, 4)  # 0.05 for 95% CI, 0.01 for 99% CI, 0.10 for 90% CI
            margin = max(tol * 2.0, 0.015 if scale == "ratio" else 0.01)
            strictly_contains_null = (lo < null_val - margin) and (hi > null_val + margin)
            strictly_excludes_null = (lo > null_val + margin) or (hi < null_val - margin)

            p_claims_sig = (op in {"<", "<=", "="}) and (pv < alpha - 0.005)
            p_claims_nonsig = ((op in {">", ">="}) and (pv >= alpha)) or (op == "=" and pv > alpha + 0.02)

            if strictly_contains_null and p_claims_sig:
                issues_here += 1
                sev = "critical" if pv <= 0.01 else "major"
                reg.add(
                    "result_reporting", "statistical_reporting", "RR-02",
                    "verified_error", sev,
                    f"Contradiction between {lvl}% CI crossing null ({null_val:g}) and significant p {op} {ci['p_str']} ({cid})",
                    (
                        f"Reported {label} {lvl}% CI [{lo}, {hi}] comfortably spans the null value {null_val:g}, "
                        f"which contradicts the accompanying significant p {op} {ci['p_str']} (alpha = {alpha})."
                    ),
                    loc, quote,
                    "Reconcile the confidence interval and p-value from the exact same model specification (check whether one is unadjusted and the other adjusted, or fix transcription error).",
                    reported={"label": label, "estimate": est, "ci": [lo, hi], "p": f"{op} {ci['p_str']}"},
                    computed={"null_value": null_val, "ci_alpha": alpha},
                )
            elif strictly_excludes_null and p_claims_nonsig:
                issues_here += 1
                reg.add(
                    "result_reporting", "statistical_reporting", "RR-02",
                    "verified_error", "major",
                    f"Contradiction between {lvl}% CI excluding null ({null_val:g}) and non-significant p {op} {ci['p_str']} ({cid})",
                    (
                        f"Reported {label} {lvl}% CI [{lo}, {hi}] strictly excludes null value {null_val:g}, "
                        f"yet accompanying p {op} {ci['p_str']} exceeds alpha = {alpha}."
                    ),
                    loc, quote,
                    "Verify whether the p-value reflects a multiple-testing-adjusted p-value while the CI is unadjusted (state explicitly if so), or correct the discrepancy.",
                    reported={"label": label, "estimate": est, "ci": [lo, hi], "p": f"{op} {ci['p_str']}"},
                    computed={"null_value": null_val, "ci_alpha": alpha},
                )

        if issues_here == 0:
            consistent_cnt += 1
            records.append({"ci_id": cid, "status": "consistent", "label": label, "ci": [lo, hi]})
        else:
            discrepancy_cnt += 1
            records.append({"ci_id": cid, "status": "discrepancy", "label": label, "ci": [lo, hi]})

    if consistent_cnt > 0 and discrepancy_cnt == 0:
        reg.add(
            "result_reporting", "statistical_reporting", "RR-02",
            "sound_practice", "info",
            f"All {consistent_cnt} extracted confidence intervals verified internally consistent",
            f"Checked bound ordering, point-estimate containment, scale positivity, and null-crossing vs p-value coherence across {consistent_cnt} confidence intervals with 0 contradictions.",
            cis[0]["locator"], cis[0]["quote"],
            "No revision required.",
            computed={"consistent_count": consistent_cnt, "discrepancy_count": 0},
        )

    return {
        "total_extracted": len(cis),
        "consistent": consistent_cnt,
        "discrepancies": discrepancy_cnt,
        "records": records,
    }


# ---------------------------------------------------------------------------
# Audit Module 3: Count/Percentage, Subgroup N, DF, and Guarded GRIM Checks
# ---------------------------------------------------------------------------

def audit_counts_samples_grim(stat_index, reg):
    count_pcts = stat_index.get("extracted_statistics", {}).get("count_percentages", [])
    sample_blocks = stat_index.get("extracted_statistics", {}).get("sample_sizes", [])
    means_sds = stat_index.get("extracted_statistics", {}).get("means_sds", [])
    test_stats = stat_index.get("extracted_statistics", {}).get("test_statistics", [])

    consistent_cnt = 0
    discrepancy_cnt = 0

    # 1. k/N (pct%) arithmetic checks
    for cp in count_pcts:
        k, n, rep_pct = cp["k"], cp["n"], cp["reported_pct"]
        dec = cp.get("pct_decimals", 1)
        loc = cp["locator"]
        quote = cp["quote"]
        if k > n:
            discrepancy_cnt += 1
            reg.add(
                "sample_size_power", "fact_verification", "SS-03",
                "verified_error", "critical",
                f"Impossible proportion count {k}/{n} (numerator exceeds denominator)",
                f"Reported count {k} exceeds denominator {n} ({rep_pct}%).",
                loc, quote,
                "Verify numerator and denominator counts against source data and correct.",
                reported={"k": k, "n": n, "pct": rep_pct},
            )
            continue
        exact_pct = 100.0 * k / n
        tol = 0.5 * (10.0 ** (-dec)) + 0.05
        if abs(exact_pct - rep_pct) > tol:
            discrepancy_cnt += 1
            sev = "major" if abs(exact_pct - rep_pct) >= 2.0 else "minor"
            reg.add(
                "result_reporting", "fact_verification", "RR-03",
                "verified_error", sev,
                f"Percentage arithmetic mismatch: {k}/{n} = {exact_pct:.2f}% vs reported {rep_pct}%",
                f"Exact ratio {k}/{n} equals {exact_pct:.2f}%, differing from reported {rep_pct}% by {abs(exact_pct - rep_pct):.2f} percentage points (beyond rounding tolerance {tol:.2f}%).",
                loc, quote,
                f"Reconcile whether numerator ({k}), denominator ({n}), or percentage ({rep_pct}%) contains a rounding/transcription error.",
                reported={"k": k, "n": n, "reported_pct": rep_pct},
                computed={"exact_pct": round(exact_pct, 4)},
            )
        else:
            consistent_cnt += 1

    # 2. Subgroup sum vs total N within paragraph
    global_n_candidates = []
    for sb in sample_blocks:
        t_cands = sb.get("total_n_candidates", [])
        subs = sb.get("subgroups", [])
        attr = sb.get("attrition_counts", [])
        loc = sb["locator"]
        quote = sb["quote"]
        for tc in t_cands:
            global_n_candidates.append((tc["value"], loc, quote))

        if t_cands and len(subs) >= 2:
            total_n = t_cands[0]["value"]
            sub_sum = sum(g["n"] for g in subs)
            sub_desc = " + ".join(f"{g['label']}({g['n']})" for g in subs)
            overlap_hint = bool(re.search(r"overlap|not\s+mutually\s+exclusive|multiple\s+(?:responses?|diagnos|conditions?)", quote, re.I))
            if sub_sum == total_n:
                consistent_cnt += 1
                reg.add(
                    "sample_size_power", "fact_verification", "SS-03",
                    "sound_practice", "info",
                    f"Subgroup sample sizes sum exactly to total N = {total_n}",
                    f"Verified {sub_desc} = {sub_sum} == N ({total_n}).",
                    loc, quote,
                    "No revision required.",
                    computed={"subgroup_sum": sub_sum, "total_n": total_n},
                )
            elif sub_sum > total_n and not overlap_hint:
                discrepancy_cnt += 1
                reg.add(
                    "sample_size_power", "fact_verification", "SS-03",
                    "verified_error", "major",
                    f"Subgroup sample sizes ({sub_sum}) exceed reported total N ({total_n})",
                    f"Sum of listed subgroups ({sub_desc} = {sub_sum}) exceeds stated total N = {total_n} by {sub_sum - total_n}.",
                    loc, quote,
                    "Reconcile total N and subgroup counts (or explicitly state if groups overlap).",
                    reported={"total_n": total_n, "subgroups": subs},
                    computed={"subgroup_sum": sub_sum, "difference": sub_sum - total_n},
                )
            elif sub_sum < total_n:
                diff = total_n - sub_sum
                if diff in attr or sum(attr) == diff:
                    consistent_cnt += 1
                    reg.add(
                        "sample_size_power", "fact_verification", "SS-02",
                        "sound_practice", "info",
                        f"Participant/sample flow arithmetically reconciled (N={total_n}, analyzed={sub_sum}, excluded/lost={diff})",
                        f"Verified {sub_desc} ({sub_sum}) + documented attrition/exclusion ({diff}) == total N ({total_n}).",
                        loc, quote,
                        "No revision required.",
                        computed={"total_n": total_n, "subgroup_sum": sub_sum, "accounted_diff": diff},
                    )
                elif sb.get("mentions_exclusion_or_dropout"):
                    reg.add(
                        "sample_size_power", "fact_verification", "SS-02",
                        "needs_verification", "minor",
                        f"Subgroup sum ({sub_sum}) is {diff} lower than total N ({total_n}); exclusion count not reconciled",
                        f"Subgroups sum to {sub_sum} vs total N = {total_n} (gap = {diff}). Exclusions/dropouts are mentioned nearby, but exact numbers do not arithmetically close [NEEDS_VERIFICATION].",
                        loc, quote,
                        "Add an explicit participant flow breakdown (or CONSORT/STROBE flow counts) accounting for the missing subjects.",
                        reported={"total_n": total_n, "subgroups": subs, "attrition_counts": attr},
                        computed={"unaccounted_gap": diff},
                        honesty_marker="[NEEDS_VERIFICATION]",
                    )
                else:
                    discrepancy_cnt += 1
                    reg.add(
                        "sample_size_power", "fact_verification", "SS-03",
                        "verified_error", "major",
                        f"Unexplained subgroup sum mismatch: {sub_sum} vs total N = {total_n} (gap = {diff})",
                        f"Subgroups ({sub_desc}) sum to {sub_sum}, which disagrees with stated total N = {total_n} by {diff} with no stated exclusions or missing arm.",
                        loc, quote,
                        "Account for all participants/samples between total N and subgroup counts, or correct the typographic error.",
                        reported={"total_n": total_n, "subgroups": subs},
                        computed={"subgroup_sum": sub_sum, "difference": -diff},
                    )

    # 3. Guarded GRIM check (strictly on integer/Likert scale with small N <= 99 and 2 decimals)
    for ms in means_sds:
        if ms.get("spread") is not None and ms["spread"] < 0:
            discrepancy_cnt += 1
            reg.add(
                "result_reporting", "fact_verification", "RR-03",
                "verified_error", "critical",
                f"Impossible negative spread ({ms['spread_type']} = {ms['spread']})",
                f"Standard deviation/error cannot be negative, yet {ms['spread_type']} = {ms['spread']} is reported.",
                ms["locator"], ms["quote"],
                "Verify descriptive statistics and correct the negative SD/SE.",
                reported={"mean": ms["mean"], "spread": ms["spread"]},
            )
            continue
        n_ctx = ms.get("n_context")
        if ms.get("integer_scale_hint") and n_ctx and 2 <= n_ctx <= 99 and ms.get("mean_decimals") == 2:
            m_val = ms["mean"]
            lo_k = math.floor(m_val * n_ctx)
            hi_k = math.ceil(m_val * n_ctx)
            feasible = any(abs((k / n_ctx) - m_val) <= 0.005 + 1e-9 for k in (lo_k, hi_k))
            if not feasible:
                discrepancy_cnt += 1
                reg.add(
                    "result_reporting", "fact_verification", "RR-03",
                    "verified_error", "major",
                    f"GRIM inconsistency: mean {ms['mean_str']} is mathematically impossible for integer scale with N = {n_ctx}",
                    (
                        f"For N = {n_ctx} integer observations, nearest achievable means are "
                        f"{lo_k / n_ctx:.4f} ({lo_k}/{n_ctx}) and {hi_k / n_ctx:.4f} ({hi_k}/{n_ctx}), "
                        f"neither of which rounds to {ms['mean_str']}."
                    ),
                    ms["locator"], ms["quote"],
                    "Check whether missing values reduced the effective n for this item, whether composite sub-item means were used, or correct the reported mean/N.",
                    reported={"mean": ms["mean_str"], "n": n_ctx},
                    computed={"nearest_means": [round(lo_k / n_ctx, 4), round(hi_k / n_ctx, 4)]},
                )
            else:
                consistent_cnt += 1

    # 4. Degrees of freedom vs maximum reported study N sanity check
    max_n = max((v for v, _, _ in global_n_candidates), default=None)
    if max_n is not None and max_n >= 5:
        for st in test_stats:
            if st["type"] == "t" and st.get("df1") is not None and st["df1"] > max_n:
                # Could be pooled repeated observations -> needs_verification rather than blind error
                reg.add(
                    "sample_size_power", "statistical_reporting", "SS-03",
                    "needs_verification", "minor",
                    f"t-test degrees of freedom (df={st['df1']:g}) exceeds largest reported sample size N={max_n}",
                    (
                        f"Reported t({st['df1']:g}) = {st['value_str']} has df > maximum detected N ({max_n}). "
                        "For independent single-level observations, df should not exceed N-1; this could indicate repeated observations/pseudoreplication or an unreported larger N [NEEDS_VERIFICATION]."
                    ),
                    st["locator"], st["quote"],
                    "Verify the unit of analysis and confirm why df exceeds the reported participant/sample count.",
                    reported={"df": st["df1"], "max_detected_n": max_n},
                    honesty_marker="[NEEDS_VERIFICATION]",
                )

    return {
        "consistent": consistent_cnt,
        "discrepancies": discrepancy_cnt,
        "count_pcts_checked": len(count_pcts),
        "sample_blocks_checked": len(sample_blocks),
    }


# ---------------------------------------------------------------------------
# Audit Module 4: Cross-Location Consistency (Table vs Prose / Repeated Stats)
# ---------------------------------------------------------------------------

def audit_cross_location(stat_index, reg):
    test_stats = stat_index.get("extracted_statistics", {}).get("test_statistics", [])
    by_sig = {}
    checked = 0
    conflicts = 0

    for st in test_stats:
        key = (st["type"], st.get("df1"), st.get("df2"))
        if key[1] is None:
            continue
        is_table = bool(st.get("locator", {}).get("table_id"))
        by_sig.setdefault(key, []).append((is_table, st))

    for key, items in by_sig.items():
        tbl_items = [s for is_t, s in items if is_t]
        txt_items = [s for is_t, s in items if not is_t]
        if tbl_items and txt_items:
            checked += 1
            # Check if a table stat and text stat share identical type+df+rounded stat value but conflicting p-value
            for ts in tbl_items:
                for ps in txt_items:
                    if abs(ts["value"] - ps["value"]) <= 0.01 and ts.get("p_value") is not None and ps.get("p_value") is not None:
                        if ts.get("p_operator") == "=" and ps.get("p_operator") == "=":
                            if abs(ts["p_value"] - ps["p_value"]) > 0.005:
                                conflicts += 1
                                reg.add(
                                    "result_reporting", "fact_verification", "RR-03",
                                    "verified_error", "major",
                                    f"Table vs text p-value discrepancy for {key[0]}({key[1]:g}) = {ts['value_str']}",
                                    (
                                        f"Table ({fmt_locator(ts['locator'], reg.src_map)}) reports p = {ts['p_str']}, "
                                        f"whereas prose ({fmt_locator(ps['locator'], reg.src_map)}) reports p = {ps['p_str']} for the same test statistic."
                                    ),
                                    ps["locator"], ps["quote"],
                                    "Reconcile the table and main-text p-values so both reflect the same verified analysis output.",
                                    reported={"table_p": ts["p_str"], "text_p": ps["p_str"]},
                                )
    return {"checked": checked, "conflicts": conflicts}


# ---------------------------------------------------------------------------
# Audit Module 5: Study-Design-Aware 5-Core / 6-Broad Methodological Audit
# ---------------------------------------------------------------------------

def first_hit(signals, key):
    hits = signals.get("method_signals", {}).get(key, [])
    return hits[0] if hits else None


def audit_methodology_and_design(stat_index, case_brief, reg):
    sig = stat_index.get("design_and_method_signals", {})
    design = sig.get("primary_design", "general_empirical")
    ms = sig.get("method_signals", {})
    paragraphs = stat_index.get("paragraphs", [])
    test_stats = stat_index.get("extracted_statistics", {}).get("test_statistics", [])
    standalone_ps = stat_index.get("extracted_statistics", {}).get("standalone_p_values", [])
    cis = stat_index.get("extracted_statistics", {}).get("confidence_intervals", [])

    # Fallback anchor locator if something is globally [NOT_REPORTED]
    methods_para = next(
        (p for p in paragraphs if re.search(r"method|design|statist|participant|experiment|方法|设计", p.get("text", "")[:120], re.I)),
        paragraphs[0] if paragraphs else {"source_id": "NONE", "section_id": "S0", "paragraph_id": "P0", "page": None, "line_start": 1},
    )
    methods_loc = {
        "source_id": methods_para["source_id"],
        "section_id": methods_para["section_id"],
        "paragraph_id": methods_para["paragraph_id"],
        "page": methods_para.get("page"),
        "line_start": methods_para.get("line_start", 1),
    }
    methods_quote = methods_para.get("text", "")[:180]

    not_applicable = []

    # ---- FACET 1: STUDY DESIGN ----
    is_interventional = design in {"rct", "interventional"}
    is_observational = design in {"observational_cohort", "case_control", "cross_sectional"}
    is_ml = design in {"ml_benchmark", "predictive_modeling"}

    if is_interventional:
        if ms.get("randomization"):
            h = first_hit(sig, "randomization")
            reg.add(
                "study_design", "method_design", "SD-03",
                "sound_practice", "info",
                "Randomization procedure documented",
                f"Manuscript explicitly describes randomization: '{h['match']}'.",
                h["locator"], h["quote"], "No revision required.",
            )
        else:
            reg.add(
                "study_design", "method_design", "SD-03",
                "insufficient_evidence", "major",
                "Randomization method not reported in interventional study [NOT_REPORTED]",
                "No random sequence generation or allocation method was detected in the manuscript. Omission prevents verification of allocation bias control and does not by itself prove non-randomization [NOT_REPORTED].",
                methods_loc, methods_quote,
                "Specify the randomization method (e.g., block/stratified sequence generation) and allocation concealment mechanism.",
                honesty_marker="[NOT_REPORTED]",
            )
        if ms.get("blinding"):
            h = first_hit(sig, "blinding")
            reg.add(
                "study_design", "method_design", "SD-03",
                "sound_practice", "info",
                "Blinding / masking status explicitly disclosed",
                f"Manuscript explicitly states blinding status ('{h['match']}').",
                h["locator"], h["quote"], "No revision required.",
            )
        else:
            reg.add(
                "study_design", "method_design", "SD-03",
                "insufficient_evidence", "minor",
                "Blinding / outcome-assessor masking status not reported [NOT_REPORTED]",
                "Blinding status of participants, personnel, or outcome assessors was not found [NOT_REPORTED]. Note: open-label designs can be acceptable when justified, so omission is flagged for disclosure rather than assumed invalid.",
                methods_loc, methods_quote,
                "Explicitly state who was blinded (or state 'open-label' and explain how assessment bias was mitigated).",
                honesty_marker="[NOT_REPORTED]",
            )
    else:
        not_applicable.append({
            "check_id": "SD-03",
            "reason": f"Randomization/clinical blinding marked [NOT_APPLICABLE] for detected study design '{design}'.",
        })

    if is_observational:
        if ms.get("confounding_control"):
            h = first_hit(sig, "confounding_control")
            reg.add(
                "study_design", "method_design", "SD-04",
                "sound_practice", "info",
                "Confounding control strategy documented for observational design",
                f"Observational analysis explicitly describes confounding control ('{h['match']}').",
                h["locator"], h["quote"], "No revision required.",
            )
        else:
            reg.add(
                "study_design", "method_design", "SD-04",
                "insufficient_evidence", "major",
                "Confounding adjustment strategy not reported for observational study [NOT_REPORTED]",
                f"Detected design is '{design}', but no explicit covariate adjustment, matching, stratification, or propensity-score confounding control was detected [NOT_REPORTED].",
                methods_loc, methods_quote,
                "Detail how key confounders were selected and controlled (or justify unadjusted descriptive scope and discuss residual confounding).",
                honesty_marker="[NOT_REPORTED]",
            )
        # Causal overclaim check for observational / cross-sectional without causal identification
        if ms.get("causal_claim_signals") and not sig.get("design_evidence", {}).get("quasi_experimental"):
            h = first_hit(sig, "causal_claim_signals")
            reg.add(
                "study_design", "inference_chain", "SD-01",
                "verified_error", "major",
                f"Causal overclaim ('{h['match']}') unsupported by {design} design",
                f"Detected study design is '{design}' without quasi-experimental causal identification, yet text uses deterministic causal language ('{h['match']}').",
                h["locator"], h["quote"],
                "Soften causal verbs to associational language (e.g., 'is associated with') or state and defend explicit causal identification assumptions.",
            )

    if is_ml:
        if ms.get("ml_leakage_red_flags"):
            h = first_hit(sig, "ml_leakage_red_flags")
            reg.add(
                "statistical_methods", "method_design", "SM-05",
                "verified_error", "critical",
                "Confirmed data leakage risk in ML preprocessing / evaluation pipeline",
                f"Manuscript describes preprocessing/feature selection on the full dataset before splitting or evaluating on training data ('{h['match']}'), which leaks test information and inflates performance metrics.",
                h["locator"], h["quote"],
                "Restrict all scaling, imputation, oversampling, and feature selection strictly inside each training fold, and evaluate exclusively on an untouched held-out test set.",
            )
        elif ms.get("ml_split_hygiene"):
            h = first_hit(sig, "ml_split_hygiene")
            reg.add(
                "statistical_methods", "method_design", "SM-05",
                "sound_practice", "info",
                "Leakage-free data splitting hygiene explicitly documented",
                f"ML workflow explicitly describes leakage-prevention / held-out splitting ('{h['match']}').",
                h["locator"], h["quote"], "No revision required.",
            )
        else:
            reg.add(
                "statistical_methods", "method_design", "SM-05",
                "insufficient_evidence", "minor",
                "Preprocessing-vs-split leakage boundary not explicitly stated [NOT_REPORTED]",
                "While ML evaluation is detected, it is not explicitly stated whether scaling/imputation/feature selection were fit strictly on training folds [NOT_REPORTED]. Omission does not prove leakage.",
                methods_loc, methods_quote,
                "State explicitly that all preprocessing transformers and hyperparameter tuning were fit strictly inside training folds.",
                honesty_marker="[NOT_REPORTED]",
            )

    # Equivalence / null-proof overclaim check (any design)
    if ms.get("equivalence_overclaim_signals"):
        h = first_hit(sig, "equivalence_overclaim_signals")
        reg.add(
            "statistical_methods", "inference_chain", "SM-01",
            "verified_error", "major",
            "Non-significant p-value interpreted as proof of equivalence / no effect",
            f"Text equates a non-significant p-value with proof of no difference/equivalence ('{h['match']}'). Absence of evidence is not evidence of absence without a formal equivalence (TOST) or non-inferiority test.",
            h["locator"], h["quote"],
            "Report the point estimate and confidence interval to characterize precision, or conduct a formal equivalence test (e.g., TOST) with pre-specified equivalence margins.",
        )

    # ---- FACET 2: VARIABLE DEFINITION ----
    if ms.get("variable_definitions"):
        h = first_hit(sig, "variable_definitions")
        reg.add(
            "variable_definition", "method_design", "VD-01",
            "sound_practice", "info",
            "Operational definitions / measurement descriptions present",
            f"Manuscript includes operational variable/measurement specifications ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    else:
        reg.add(
            "variable_definition", "method_design", "VD-01",
            "insufficient_evidence", "minor",
            "Explicit operational variable definitions not clearly detected [NOT_REPORTED]",
            "Explicit measurement instruments, scales, or operational definitions for exposures/outcomes/covariates were not clearly identified [NOT_REPORTED].",
            methods_loc, methods_quote,
            "Provide unambiguous operational definitions, units, and measurement scales for all primary outcomes, exposures, and covariates.",
            honesty_marker="[NOT_REPORTED]",
        )

    if ms.get("missing_data_handling"):
        h = first_hit(sig, "missing_data_handling")
        reg.add(
            "variable_definition", "method_design", "VD-04",
            "sound_practice", "info",
            "Missing data / analysis population handling reported",
            f"Manuscript explicitly addresses missing data or ITT/per-protocol population ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    else:
        reg.add(
            "variable_definition", "method_design", "VD-04",
            "insufficient_evidence", "minor",
            "Missing-data extent and handling strategy not reported [NOT_REPORTED]",
            "No explicit statement of missing-data counts/rates or handling method (complete-case, multiple imputation, ITT, etc.) was detected [NOT_REPORTED]. Omission does not prove improper handling.",
            methods_loc, methods_quote,
            "State whether any data were missing (even if 0% missing) and specify the handling strategy and assumptions.",
            honesty_marker="[NOT_REPORTED]",
        )

    # ---- FACET 3: STATISTICAL METHODS ----
    if ms.get("normality_assumptions"):
        h = first_hit(sig, "normality_assumptions")
        reg.add(
            "statistical_methods", "statistical_reporting", "SM-02",
            "sound_practice", "info",
            "Distributional / model assumptions or robust alternatives addressed",
            f"Manuscript documents assumption verification or nonparametric/robust choice ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    elif test_stats:
        reg.add(
            "statistical_methods", "statistical_reporting", "SM-02",
            "insufficient_evidence", "minor",
            "Distributional and model assumption checks not reported [NOT_REPORTED]",
            "Parametric test statistics are reported, but checks of normality, variance homogeneity, or linearity (or robustness justification) were not found in the text [NOT_REPORTED].",
            methods_loc, methods_quote,
            "Describe how key statistical model assumptions were assessed (e.g., residual diagnostics, Welch adjustment, or nonparametric sensitivity check).",
            honesty_marker="[NOT_REPORTED]",
        )

    if ms.get("repeated_measures_context"):
        if ms.get("independence_clustering"):
            h = first_hit(sig, "independence_clustering")
            reg.add(
                "statistical_methods", "method_design", "SM-01",
                "sound_practice", "info",
                "Dependent / repeated-measures data structure appropriately modeled",
                f"Longitudinal/clustered context pairs with dependent-data modeling ('{h['match']}').",
                h["locator"], h["quote"], "No revision required.",
            )
        else:
            h = first_hit(sig, "repeated_measures_context")
            reg.add(
                "statistical_methods", "method_design", "SM-01",
                "needs_verification", "major",
                "Repeated/clustered measurements detected without explicit dependence modeling [NEEDS_VERIFICATION]",
                f"Text mentions repeated/clustered/longitudinal measurements ('{h['match']}'), but no mixed-effects model, GEE, repeated-measures ANOVA, paired test, or cluster-robust SE was detected [NEEDS_VERIFICATION].",
                h["locator"], h["quote"],
                "Confirm whether observations are independent or account for within-subject/cluster correlation (e.g., linear mixed model, GEE, or paired analysis).",
                honesty_marker="[NEEDS_VERIFICATION]",
            )

    # Multiple-testing check: only flag when >= 5 hypothesis tests / p-values appear AND no multiplicity correction is mentioned
    total_p_signals = max(len(test_stats), len(standalone_ps))
    if ms.get("multiplicity_correction"):
        h = first_hit(sig, "multiplicity_correction")
        reg.add(
            "statistical_methods", "statistical_reporting", "SM-03",
            "sound_practice", "info",
            "Multiple-testing adjustment documented",
            f"Manuscript explicitly specifies multiplicity control ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    elif total_p_signals >= 5:
        sig_ps = [sp for sp in standalone_ps if sp["p_value"] is not None and sp["p_value"] < 0.05]
        sev = "major" if len(sig_ps) >= 3 else "minor"
        anchor = test_stats[0] if test_stats else standalone_ps[0]
        reg.add(
            "statistical_methods", "statistical_reporting", "SM-03",
            "insufficient_evidence", sev,
            f"Multiple hypothesis tests ({total_p_signals} p-values) reported without stated multiplicity correction [NOT_REPORTED]",
            (
                f"Detected {total_p_signals} hypothesis-test p-values ({len(sig_ps)} with p < 0.05) with no mention of "
                "Bonferroni, Holm, Benjamini-Hochberg FDR, or pre-specified primary/exploratory hierarchy [NOT_REPORTED]."
            ),
            anchor["locator"], anchor["quote"],
            "Either apply and report an appropriate multiplicity correction (e.g., Holm or BH-FDR) or explicitly designate a single pre-specified primary endpoint and label remaining tests exploratory.",
            reported={"p_value_count": total_p_signals, "significant_p_count": len(sig_ps)},
            honesty_marker="[NOT_REPORTED]",
        )

    if ms.get("sensitivity_analysis"):
        h = first_hit(sig, "sensitivity_analysis")
        reg.add(
            "statistical_methods", "method_design", "SM-04",
            "sound_practice", "info",
            "Sensitivity / robustness analysis performed",
            f"Manuscript includes sensitivity or robustness checks ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )

    # ---- FACET 4: SAMPLE SIZE & POWER ----
    if is_ml or design == "meta_analysis":
        not_applicable.append({
            "check_id": "SS-01",
            "reason": f"Clinical/a priori power calculation marked [NOT_APPLICABLE] for detected study design '{design}'.",
        })
    elif ms.get("power_sample_size"):
        h = first_hit(sig, "power_sample_size")
        reg.add(
            "sample_size_power", "statistical_reporting", "SS-01",
            "sound_practice", "info",
            "Sample size / statistical power justification reported",
            f"Manuscript documents a priori sample-size or power justification ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    else:
        reg.add(
            "sample_size_power", "statistical_reporting", "SS-01",
            "insufficient_evidence", "minor",
            "Sample size / power calculation basis not reported [NOT_REPORTED]",
            "No a priori sample-size calculation (target effect size, alpha, power 1-beta) was found [NOT_REPORTED]. Note: absence of a power calculation does not by itself prove the study is underpowered or invalid.",
            methods_loc, methods_quote,
            "Report the a priori power/sample-size calculation parameters (effect size source, alpha, power, expected attrition) or explicitly state that N was fixed by available data/feasibility.",
            honesty_marker="[NOT_REPORTED]",
        )

    # ---- FACET 5: RESULT REPORTING & ACADEMIC NORMS / CITATIONS ----
    if test_stats and not cis and not ms.get("effect_size_reporting"):
        reg.add(
            "result_reporting", "statistical_reporting", "RR-02",
            "reporting_standard", "minor",
            "P-values reported without accompanying effect sizes or confidence intervals",
            f"Detected {len(test_stats)} test statistics, but no confidence intervals or standardized effect-size indicators were detected.",
            test_stats[0]["locator"], test_stats[0]["quote"],
            "Report point effect sizes alongside 95% confidence intervals (e.g., mean difference, Cohen's d, OR/HR/RR) in addition to exact p-values.",
        )

    if ms.get("statistical_software"):
        h = first_hit(sig, "statistical_software")
        reg.add(
            "result_reporting", "academic_norms", "RR-04",
            "sound_practice", "info",
            "Statistical software environment disclosed",
            f"Manuscript discloses analysis software ('{h['match']}').",
            h["locator"], h["quote"], "No revision required.",
        )
    elif test_stats or standalone_ps:
        reg.add(
            "result_reporting", "academic_norms", "RR-04",
            "reporting_standard", "minor",
            "Statistical software and version not reported [NOT_REPORTED]",
            "No statistical software/package name and version was detected in the manuscript [NOT_REPORTED].",
            methods_loc, methods_quote,
            "State the statistical software, version, and key modeling packages used for reproducibility.",
            honesty_marker="[NOT_REPORTED]",
        )

    # Citation support boundary check (honest offline awareness)
    cite_count = sig.get("citation_count", 0)
    if cite_count > 0:
        sample_cite = sig["citations_sample"][0]
        if not sig.get("has_references_section"):
            reg.add(
                "result_reporting", "citation_support", "RR-04",
                "needs_verification", "info",
                f"In-text citations detected ({cite_count}) without a full References section in provided material [NEEDS_VERIFICATION]",
                f"Detected {cite_count} in-text citation markers (e.g. '{sample_cite['token']}'), but no References/Bibliography section was provided in /input. External literature verification is out of offline scope [NEEDS_VERIFICATION].",
                sample_cite["locator"], sample_cite["quote"],
                "Provide complete bibliography entries for all in-text methodological citations and verify cited formulas/effect sizes against primary sources.",
                honesty_marker="[NEEDS_VERIFICATION]",
            )
        else:
            reg.add(
                "result_reporting", "citation_support", "RR-04",
                "needs_verification", "info",
                f"External cited sources ({cite_count} in-text citations) cannot be fetched offline [NEEDS_VERIFICATION]",
                "In-text citations and a References section are present in the manuscript, but full external texts of cited papers are not included in /input and therefore remain [NEEDS_VERIFICATION].",
                sample_cite["locator"], sample_cite["quote"],
                "Confirm externally cited effect sizes, cutoffs, and methodological precedents against original cited publications.",
                honesty_marker="[NEEDS_VERIFICATION]",
            )

    return not_applicable


def summarize_facets(reg, not_applicable, extraction_health):
    core_ids = [
        "study_design", "variable_definition", "statistical_methods",
        "sample_size_power", "result_reporting",
    ]
    broad_ids = [
        "fact_verification", "citation_support", "method_design",
        "statistical_reporting", "inference_chain", "academic_norms",
    ]

    def calc_status(items, sp_items):
        if extraction_health == "empty_or_unreadable":
            return "not_checked"
        cats = {x["category"] for x in items}
        if "verified_error" in cats or any(x["severity"] in {"critical", "major"} for x in items):
            return "issue"
        if cats & {"reporting_standard", "insufficient_evidence"}:
            return "minor_issue_or_unreported"
        if "needs_verification" in cats:
            return "needs_verification"
        if sp_items:
            return "pass"
        return "pass"

    core_summary = {}
    for cid in core_ids:
        fs = [f for f in reg.findings if f["core_facet"] == cid]
        sps = [s for s in reg.sound_practices if s["core_facet"] == cid]
        core_summary[cid] = {
            "status": calc_status(fs, sps),
            "finding_ids": [f["finding_id"] for f in fs],
            "sound_practice_ids": [s["finding_id"] for s in sps],
            "verified_errors": sum(1 for f in fs if f["category"] == "verified_error"),
            "insufficient_evidence": sum(1 for f in fs if f["category"] == "insufficient_evidence"),
            "reporting_standard": sum(1 for f in fs if f["category"] == "reporting_standard"),
            "needs_verification": sum(1 for f in fs if f["category"] == "needs_verification"),
        }

    broad_summary = {}
    for bid in broad_ids:
        fs = [f for f in reg.findings if f["broad_facet"] == bid]
        sps = [s for s in reg.sound_practices if s["broad_facet"] == bid]
        broad_summary[bid] = {
            "status": calc_status(fs, sps),
            "finding_ids": [f["finding_id"] for f in fs],
            "sound_practice_ids": [s["finding_id"] for s in sps],
        }

    return core_summary, broad_summary


def compute_overall_status(reg, extraction_health):
    if extraction_health == "empty_or_unreadable":
        return "partial_unreadable"
    ver_errs = [f for f in reg.findings if f["category"] == "verified_error"]
    crit = [f for f in reg.findings if f["severity"] == "critical"]
    maj = [f for f in reg.findings if f["severity"] == "major"]
    if crit:
        return "major_concerns"
    if ver_errs or maj:
        return "revision_needed"
    if extraction_health == "partial":
        return "partial_with_minor_notes"
    if reg.findings:
        return "pass_with_minor_notes"
    return "pass"


def render_markdown_report(audit_obj):
    s = audit_obj["summary"]
    lines = [
        "# Research Methodology & Statistical Review Report",
        "",
        f"- **Case ID**: `{audit_obj['case_id']}`",
        f"- **Detected Study Design**: `{audit_obj['detected_study_design']}`",
        f"- **Overall Review Status**: `{audit_obj['overall_status']}`",
        f"- **Extraction Health**: `{audit_obj['extraction_health']}`",
        f"- **Math Backend**: `{audit_obj['math_backend']}`",
        "- **Scope Boundary**: Grounded strictly in `/input` files; excludes external literature search, translation, language polishing, and editorial accept/reject decisions.",
        "",
        "## Executive Summary (Calibrated Counts)",
        f"- Verified Errors (`verified_error`): **{s['verified_error']}** (Critical: {s['severity_critical']}, Major: {s['severity_major']}, Minor: {s['severity_minor']})",
        f"- Insufficient Evidence / Unreported (`insufficient_evidence`, `[NOT_REPORTED]`): **{s['insufficient_evidence']}**",
        f"- Reporting Standard Issues (`reporting_standard`): **{s['reporting_standard']}**",
        f"- Needs Verification (`needs_verification`, `[NEEDS_VERIFICATION]`): **{s['needs_verification']}**",
        f"- Advisory Suggestions (`advisory_suggestion`): **{s['advisory_suggestion']}**",
        f"- Confirmed Sound Practices (`sound_practice`): **{s['sound_practice']}**",
        "",
        "## Deterministic Numerical Checks",
        f"- Statcheck test statistics: {audit_obj['numeric_audits']['statcheck']['consistent']}/{audit_obj['numeric_audits']['statcheck']['total_extracted']} consistent, "
        f"{audit_obj['numeric_audits']['statcheck']['discrepancies']} discrepancies, "
        f"{audit_obj['numeric_audits']['statcheck']['one_tailed_or_uncertain']} one-tailed/uncertain",
        f"- Confidence intervals: {audit_obj['numeric_audits']['confidence_intervals']['consistent']}/{audit_obj['numeric_audits']['confidence_intervals']['total_extracted']} consistent, "
        f"{audit_obj['numeric_audits']['confidence_intervals']['discrepancies']} discrepancies",
        f"- Count/percentage & sample arithmetic: {audit_obj['numeric_audits']['counts_and_samples']['consistent']} consistent, "
        f"{audit_obj['numeric_audits']['counts_and_samples']['discrepancies']} discrepancies",
        f"- Table-vs-text cross-checks: {audit_obj['numeric_audits']['cross_location']['checked']} checked, "
        f"{audit_obj['numeric_audits']['cross_location']['conflicts']} conflicts",
        "",
        "## Five Core Facet Coverage",
        "| Core Facet | Status | Findings | Sound Practices |",
        "|---|---|---|---|",
    ]
    for fid, info in audit_obj["core_facet_coverage"].items():
        lines.append(
            f"| `{fid}` | `{info['status']}` | {', '.join(info['finding_ids']) or 'None'} | {', '.join(info['sound_practice_ids']) or 'None'} |"
        )
    lines.extend([
        "",
        "## Six Broad Audit Facet Coverage",
        "| Broad Facet | Status | Findings | Sound Practices |",
        "|---|---|---|---|",
    ])
    for bid, info in audit_obj["broad_facet_coverage"].items():
        lines.append(
            f"| `{bid}` | `{info['status']}` | {', '.join(info['finding_ids']) or 'None'} | {', '.join(info['sound_practice_ids']) or 'None'} |"
        )

    lines.extend(["", "## Itemized Findings (Author-Response Checklist)", ""])
    if not audit_obj["findings"]:
        lines.append("No verified errors or reportable defects were detected in the provided materials.")
    else:
        for f in audit_obj["findings"]:
            lines.extend([
                f"### {f['finding_id']}: {f['title']}",
                f"- **Core Facet**: `{f['core_facet']}` | **Broad Facet**: `{f['broad_facet']}` | **Check**: `{f['check_id']}`",
                f"- **Category**: `{f['category']}` | **Severity**: `{f['severity']}`",
                f"- **Locator**: `{f['locator_text']}`",
                f"- **Verbatim Quote**: \"{f['quote']}\"",
                f"- **Evidence & Basis**: {f['evidence']}",
                f"- **Actionable Revision**: {f['revision']}",
                "",
            ])

    lines.extend(["## Confirmed Sound Practices", ""])
    if not audit_obj["sound_practices"]:
        lines.append("No explicit methodological safeguards were automatically confirmed from text.")
    else:
        for sp in audit_obj["sound_practices"]:
            lines.append(
                f"- **{sp['finding_id']}** (`{sp['core_facet']}`, `{sp['locator_text']}`): {sp['title']} — {sp['evidence']}"
            )

    lines.extend(["", "## Uncertainty, Unverifiable Items & Applicability Boundaries", ""])
    for u in audit_obj["uncertainty"]:
        lines.append(f"- {u}")
    for na in audit_obj["not_applicable_checks"]:
        lines.append(f"- `[NOT_APPLICABLE]` `{na['check_id']}`: {na['reason']}")
    lines.append("")
    return "\n".join(lines)


def build_result_json(audit_obj, case_brief, report_rel_path):
    """Build Harbor-compliant result.json preserving case_id and all output_contract keys."""
    result = {
        "case_id": audit_obj["case_id"],
        "status": audit_obj["overall_status"],
        "detected_study_design": audit_obj["detected_study_design"],
        "summary": audit_obj["summary"],
        "facet_coverage": {
            "core_5_facets": audit_obj["core_facet_coverage"],
            "broad_6_facets": audit_obj["broad_facet_coverage"],
        },
        "numeric_audits": audit_obj["numeric_audits"],
        "findings": audit_obj["findings"],
        "sound_practices": audit_obj["sound_practices"],
        "not_applicable_checks": audit_obj["not_applicable_checks"],
        "sources": audit_obj["sources"],
        "uncertainty": audit_obj["uncertainty"],
        "change_records": [
            {
                "stage": "deterministic_audit_checkpoint",
                "action": "Generated initial source-grounded statistical and methodological audit via stat_audit_engine.py.",
                "artifact": report_rel_path,
            }
        ],
        "report_path": report_rel_path,
    }

    # Ensure every key requested by /input/case.json output_contract is populated honestly
    req_keys = case_brief.get("output_contract", {}).get("required_keys", [])
    alias_map = {
        "review_report": report_rel_path,
        "report": report_rel_path,
        "report_markdown": report_rel_path,
        "audit_report": report_rel_path,
        "verdict": audit_obj["overall_status"],
        "overall_status": audit_obj["overall_status"],
        "issues": audit_obj["findings"],
        "review_items": audit_obj["findings"],
        "checklist": audit_obj["findings"],
        "evidence": [
            {"finding_id": f["finding_id"], "locator": f["locator_text"], "quote": f["quote"]}
            for f in audit_obj["findings"]
        ],
        "evidence_and_boundaries": {
            "sources": audit_obj["sources"],
            "uncertainty": audit_obj["uncertainty"],
            "not_applicable_checks": audit_obj["not_applicable_checks"],
        },
        "result_status": {
            "overall": audit_obj["overall_status"],
            "passed_practices": len(audit_obj["sound_practices"]),
            "verified_errors": audit_obj["summary"]["verified_error"],
            "needs_verification": audit_obj["summary"]["needs_verification"],
            "unreported": audit_obj["summary"]["insufficient_evidence"],
            "core_facets": audit_obj["core_facet_coverage"],
        },
        "facets": audit_obj["core_facet_coverage"],
        "broad_facets": audit_obj["broad_facet_coverage"],
        "limitations": audit_obj["uncertainty"],
        "uncertainties": audit_obj["uncertainty"],
        "pass_items": audit_obj["sound_practices"],
    }
    for k in req_keys:
        if k not in result:
            if k in alias_map:
                result[k] = alias_map[k]
            else:
                result[k] = {
                    "note": f"Populated from deterministic audit checkpoint for contract field '{k}'. Refine qualitatively if case task.md specifies custom subfields.",
                    "status": audit_obj["overall_status"],
                    "findings_count": len(audit_obj["findings"]),
                }
    return result


def main():
    ap = argparse.ArgumentParser(
        description="Run deterministic statistical recomputation and methodological audit."
    )
    ap.add_argument("--work-dir", default="/app/work", help="Directory containing stat_index.json and case_brief.json.")
    ap.add_argument("--rubric", default=None, help="Optional path to stat_review_rubric.json.")
    ap.add_argument("--force-stdlib", action="store_true", help="Force zero-dependency pure-Python math backend even if scipy is installed.")
    ap.add_argument("--emit-draft-report", default=None, help="Optional path to write early checkpoint markdown report (e.g., /app/output/stat_review_report.md).")
    ap.add_argument("--emit-draft-result", default=None, help="Optional path to write early checkpoint result.json (e.g., /app/output/result.json).")
    args = ap.parse_args()

    index_path = os.path.join(args.work_dir, "stat_index.json")
    brief_path = os.path.join(args.work_dir, "case_brief.json")
    if not os.path.isfile(index_path):
        print(f"[stat_audit_engine] ERROR: Missing {index_path}. Run stat_intake_extract.py first.", file=sys.stderr)
        sys.exit(2)

    with open(index_path, "r", encoding="utf-8") as f:
        stat_index = json.load(f)
    case_brief = {}
    if os.path.isfile(brief_path):
        with open(brief_path, "r", encoding="utf-8") as f:
            case_brief = json.load(f)

    use_scipy = (not args.force_stdlib) and HAS_SCIPY
    math_backend = "scipy.stats" if use_scipy else "stdlib_pure_python"

    src_map = {s["source_id"]: s["rel_path"] for s in stat_index.get("sources", [])}
    reg = FindingRegistry(src_map)
    extraction_health = stat_index.get("extraction_health", "ok")

    if extraction_health == "empty_or_unreadable":
        statcheck_res = {"total_extracted": 0, "consistent": 0, "discrepancies": 0, "one_tailed_or_uncertain": 0, "records": []}
        ci_res = {"total_extracted": 0, "consistent": 0, "discrepancies": 0, "records": []}
        cnt_res = {"consistent": 0, "discrepancies": 0, "count_pcts_checked": 0, "sample_blocks_checked": 0}
        xloc_res = {"checked": 0, "conflicts": 0}
        not_applicable = []
    else:
        statcheck_res = audit_test_statistics(stat_index, reg, use_scipy=use_scipy)
        ci_res = audit_confidence_intervals(stat_index, reg)
        cnt_res = audit_counts_samples_grim(stat_index, reg)
        xloc_res = audit_cross_location(stat_index, reg)
        not_applicable = audit_methodology_and_design(stat_index, case_brief, reg)

    core_cov, broad_cov = summarize_facets(reg, not_applicable, extraction_health)
    overall_status = compute_overall_status(reg, extraction_health)

    uncertainty = list(stat_index.get("warnings", []))
    for f in reg.findings:
        if f["category"] in {"insufficient_evidence", "needs_verification"}:
            marker = f.get("honesty_marker") or ("[NOT_REPORTED]" if f["category"] == "insufficient_evidence" else "[NEEDS_VERIFICATION]")
            uncertainty.append(f"{marker} {f['finding_id']} ({f['locator_text']}): {f['title']}")
    if not uncertainty:
        uncertainty.append("No extraction warnings or unverifiable gaps detected within the provided /input scope; external literature outside /input was not fetched.")

    summary = {
        "total_findings": len(reg.findings),
        "verified_error": sum(1 for f in reg.findings if f["category"] == "verified_error"),
        "insufficient_evidence": sum(1 for f in reg.findings if f["category"] == "insufficient_evidence"),
        "reporting_standard": sum(1 for f in reg.findings if f["category"] == "reporting_standard"),
        "advisory_suggestion": sum(1 for f in reg.findings if f["category"] == "advisory_suggestion"),
        "needs_verification": sum(1 for f in reg.findings if f["category"] == "needs_verification"),
        "sound_practice": len(reg.sound_practices),
        "severity_critical": sum(1 for f in reg.findings if f["severity"] == "critical"),
        "severity_major": sum(1 for f in reg.findings if f["severity"] == "major"),
        "severity_minor": sum(1 for f in reg.findings if f["severity"] == "minor"),
        "severity_info": sum(1 for f in reg.findings if f["severity"] == "info"),
    }

    audit_obj = {
        "schema_version": SCHEMA_VERSION,
        "case_id": stat_index.get("case_id", "[MISSING_CASE_ID]"),
        "extraction_health": extraction_health,
        "math_backend": math_backend,
        "detected_study_design": stat_index.get("design_and_method_signals", {}).get("primary_design", "general_empirical"),
        "overall_status": overall_status,
        "summary": summary,
        "core_facet_coverage": core_cov,
        "broad_facet_coverage": broad_cov,
        "numeric_audits": {
            "statcheck": statcheck_res,
            "confidence_intervals": ci_res,
            "counts_and_samples": cnt_res,
            "cross_location": xloc_res,
        },
        "findings": reg.findings,
        "sound_practices": reg.sound_practices,
        "not_applicable_checks": not_applicable,
        "sources": [
            {
                "source_id": s["source_id"],
                "rel_path": s["rel_path"],
                "status": s["status"],
                "backend": s["backend"],
                "page_count": s["page_count"],
                "line_count": s["line_count"],
            }
            for s in stat_index.get("sources", [])
        ],
        "uncertainty": uncertainty,
    }

    audit_path = os.path.join(args.work_dir, "stat_audit.json")
    with open(audit_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(audit_obj, f, ensure_ascii=False, indent=2)
        f.write("\n")

    if args.emit_draft_report:
        os.makedirs(os.path.dirname(os.path.abspath(args.emit_draft_report)), exist_ok=True)
        md_text = render_markdown_report(audit_obj)
        with open(args.emit_draft_report, "w", encoding="utf-8", newline="\n") as f:
            f.write(md_text)

    if args.emit_draft_result:
        os.makedirs(os.path.dirname(os.path.abspath(args.emit_draft_result)), exist_ok=True)
        rel_rep = os.path.basename(args.emit_draft_report) if args.emit_draft_report else "stat_review_report.md"
        res_obj = build_result_json(audit_obj, case_brief, rel_rep)
        with open(args.emit_draft_result, "w", encoding="utf-8", newline="\n") as f:
            json.dump(res_obj, f, ensure_ascii=False, indent=2)
            f.write("\n")

    print(
        f"[stat_audit_engine] case_id={audit_obj['case_id']} backend={math_backend} "
        f"status={overall_status} verified_errors={summary['verified_error']} "
        f"insufficient_evidence={summary['insufficient_evidence']} "
        f"reporting_standard={summary['reporting_standard']} "
        f"sound_practices={summary['sound_practice']}"
    )


if __name__ == "__main__":
    main()
