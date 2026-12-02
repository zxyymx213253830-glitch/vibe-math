#!/usr/bin/env python3
"""Script 2: Deterministic DOE, Power/Sample-Size, Contract Arithmetic & FMEA Engine.

Pure-Python 3.8+ stdlib baseline (zero hard external dependencies; optional scipy/numpy
not required for exact math). Generates verifiable DOE matrices, exact power/sample-size
calculations, pack/booking/critical-path resource arithmetic, control & confounder checks,
FMEA risk matrices, and multi-version (v1/v2/v3) candidate plan comparisons.

Never fabricates measured lab outcomes; tags ungrounded statistical inputs as
[ASSUMED_FOR_PLANNING] and organizer contract rates as [ORGANIZER_PROSPECTIVE_CONTRACT].
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import random
import sys
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Exact Pure-Python Statistical Distribution Primitives
# ---------------------------------------------------------------------------

def norm_cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def norm_ppf(p: float) -> float:
    """Acklam's rational approximation + 1 Newton polish (~1e-15 accuracy)."""
    if not (0.0 < p < 1.0):
        raise ValueError(f"norm_ppf requires 0 < p < 1, got {p}")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        x = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        )
    elif p <= phigh:
        q = p - 0.5
        r = q * q
        x = (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        x = -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        )
    # One Newton polish
    pdf = norm_pdf(x)
    if pdf > 1e-30:
        x -= (norm_cdf(x) - p) / pdf
    return x


def _betacf(a: float, b: float, x: float) -> float:
    """Modified Lentz continued fraction for incomplete beta."""
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-30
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


def betainc_reg(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta function I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_cdf(t_val: float, df: float) -> float:
    if df <= 0:
        raise ValueError("df must be positive")
    x = df / (df + t_val * t_val)
    ib = betainc_reg(0.5 * df, 0.5, x)
    return 1.0 - 0.5 * ib if t_val >= 0.0 else 0.5 * ib


def t_ppf(p: float, df: float) -> float:
    """Exact Student-t quantile via bracketed bisection."""
    if not (0.0 < p < 1.0):
        raise ValueError("p must be in (0, 1)")
    if p == 0.5:
        return 0.0
    sign = 1.0 if p > 0.5 else -1.0
    target = p if p > 0.5 else 1.0 - p
    lo = 0.0
    hi = max(4.0, abs(norm_ppf(target)) * 2.0)
    while t_cdf(hi, df) < target:
        hi *= 2.0
        if hi > 1e8:
            break
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if t_cdf(mid, df) < target:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-11:
            break
    return sign * 0.5 * (lo + hi)


def f_cdf(x: float, df1: float, df2: float) -> float:
    if x <= 0.0:
        return 0.0
    y = (df1 * x) / (df1 * x + df2)
    return betainc_reg(0.5 * df1, 0.5 * df2, y)


def f_ppf(p: float, df1: float, df2: float) -> float:
    if not (0.0 < p < 1.0):
        raise ValueError("p must be in (0, 1)")
    lo = 0.0
    hi = 10.0
    while f_cdf(hi, df1, df2) < p:
        hi *= 2.0
        if hi > 1e8:
            break
    for _ in range(85):
        mid = 0.5 * (lo + hi)
        if f_cdf(mid, df1, df2) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-11:
            break
    return 0.5 * (lo + hi)


def nct_cdf(t_val: float, df: float, ncp: float) -> float:
    """Exact noncentral Student-t CDF (Lenth AS 243 Poisson-Beta series)."""
    if abs(ncp) < 1e-12:
        return t_cdf(t_val, df)
    if t_val < 0.0:
        return 1.0 - nct_cdf(-t_val, df, -ncp)
    if t_val == 0.0:
        return norm_cdf(-ncp)

    # For very large |ncp|, use accurate normal approximation to prevent underflow
    if abs(ncp) > 35.0:
        # Patnaik / normal approximation for extreme noncentrality
        denom = math.sqrt(1.0 + (t_val * t_val) / (2.0 * df))
        return norm_cdf((t_val * (1.0 - 1.0 / (4.0 * df)) - ncp) / denom)

    x = (t_val * t_val) / (t_val * t_val + df)
    lam = 0.5 * ncp * ncp
    # Start near mode of Poisson(lam) to preserve numerical stability
    k_mode = int(math.floor(lam))
    total = norm_cdf(-ncp)

    def term(j: int) -> float:
        log_p = -lam + j * math.log(lam) - math.lgamma(j + 1) if lam > 0 else (-lam if j == 0 else -1e9)
        p_j = math.exp(log_p)
        log_q = -lam + j * math.log(lam) - math.lgamma(j + 1.5) if lam > 0 else (-lam - math.lgamma(1.5) if j == 0 else -1e9)
        q_j = (ncp / math.sqrt(2.0)) * math.exp(log_q)
        return 0.5 * (p_j * betainc_reg(j + 0.5, 0.5 * df, x) + q_j * betainc_reg(j + 1.0, 0.5 * df, x))

    # Sum upward and downward from k_mode until negligible
    acc = term(k_mode)
    j = k_mode + 1
    while j < k_mode + 250:
        val = term(j)
        acc += val
        if abs(val) < 1e-13:
            break
        j += 1
    j = k_mode - 1
    while j >= 0:
        val = term(j)
        acc += val
        if abs(val) < 1e-13:
            break
        j -= 1

    res = total + acc
    return max(0.0, min(1.0, res))


def ncf_cdf(x: float, df1: float, df2: float, lam: float) -> float:
    """Exact noncentral F CDF via Poisson-weighted incomplete beta series."""
    if x <= 0.0:
        return 0.0
    if lam <= 1e-12:
        return f_cdf(x, df1, df2)
    half_lam = 0.5 * lam
    y = (df1 * x) / (df1 * x + df2)
    k_mode = int(math.floor(half_lam))

    def term(j: int) -> float:
        log_w = -half_lam + j * math.log(half_lam) - math.lgamma(j + 1)
        return math.exp(log_w) * betainc_reg(0.5 * df1 + j, 0.5 * df2, y)

    acc = term(k_mode)
    j = k_mode + 1
    while j < k_mode + 300:
        val = term(j)
        acc += val
        if val < 1e-13:
            break
        j += 1
    j = k_mode - 1
    while j >= 0:
        val = term(j)
        acc += val
        if val < 1e-13:
            break
        j -= 1
    return max(0.0, min(1.0, acc))


# ---------------------------------------------------------------------------
# Power & Sample-Size Engine
# ---------------------------------------------------------------------------

def _power_two_sample_t(n1: int, n2: int, d: float, alpha: float, two_sided: bool) -> float:
    df = n1 + n2 - 2
    if df <= 0:
        return 0.0
    ncp = abs(d) * math.sqrt((n1 * n2) / (n1 + n2))
    if two_sided:
        t_crit = t_ppf(1.0 - alpha / 2.0, df)
        return max(0.0, min(1.0, (1.0 - nct_cdf(t_crit, df, ncp)) + nct_cdf(-t_crit, df, ncp)))
    t_crit = t_ppf(1.0 - alpha, df)
    return max(0.0, min(1.0, 1.0 - nct_cdf(t_crit, df, ncp)))


def _power_paired_t(n: int, d: float, alpha: float, two_sided: bool) -> float:
    df = n - 1
    if df <= 0:
        return 0.0
    ncp = abs(d) * math.sqrt(n)
    if two_sided:
        t_crit = t_ppf(1.0 - alpha / 2.0, df)
        return max(0.0, min(1.0, (1.0 - nct_cdf(t_crit, df, ncp)) + nct_cdf(-t_crit, df, ncp)))
    t_crit = t_ppf(1.0 - alpha, df)
    return max(0.0, min(1.0, 1.0 - nct_cdf(t_crit, df, ncp)))


def _power_one_way_anova(n_per_group: int, k_groups: int, f_val: float, alpha: float) -> float:
    df1 = k_groups - 1
    df2 = k_groups * (n_per_group - 1)
    if df1 <= 0 or df2 <= 0:
        return 0.0
    f_crit = f_ppf(1.0 - alpha, df1, df2)
    lam = k_groups * n_per_group * (f_val * f_val)
    return max(0.0, min(1.0, 1.0 - ncf_cdf(f_crit, df1, df2, lam)))


def _power_two_prop_z(n1: int, n2: int, p1: float, p2: float, alpha: float, two_sided: bool) -> float:
    if n1 <= 0 or n2 <= 0 or abs(p1 - p2) < 1e-12:
        return alpha if two_sided else alpha
    r = n2 / n1
    p_bar = (p1 + r * p2) / (1.0 + r)
    se0 = math.sqrt(p_bar * (1.0 - p_bar) * (1.0 / n1 + 1.0 / n2))
    se1 = math.sqrt(p1 * (1.0 - p1) / n1 + p2 * (1.0 - p2) / n2)
    if se1 <= 1e-12:
        return 1.0
    z_crit = norm_ppf(1.0 - alpha / 2.0) if two_sided else norm_ppf(1.0 - alpha)
    diff = abs(p1 - p2)
    z_hi = (z_crit * se0 - diff) / se1
    if two_sided:
        z_lo = (-z_crit * se0 - diff) / se1
        return max(0.0, min(1.0, (1.0 - norm_cdf(z_hi)) + norm_cdf(z_lo)))
    return max(0.0, min(1.0, 1.0 - norm_cdf(z_hi)))


def compute_power_analysis(
    power_cfg: Optional[Dict[str, Any]],
    planned_replicates: int,
    valid_locators: set,
) -> Dict[str, Any]:
    """Compute exact sample size and achieved power, tagging any ungrounded inputs."""
    if not power_cfg:
        return {
            "status": "not_specified",
            "warning": "[MISSING_POWER_SPEC] No power_analysis block provided; sample size justification incomplete.",
        }

    test_type = str(power_cfg.get("test_type", "two_sample_t")).lower()
    alpha = float(power_cfg.get("alpha", 0.05))
    target_power = float(power_cfg.get("target_power", 0.80))
    two_sided = bool(power_cfg.get("two_sided", True))
    attrition = float(power_cfg.get("attrition_rate", 0.0))
    alloc_ratio = float(power_cfg.get("allocation_ratio", 1.0))
    planned_n = int(power_cfg.get("planned_n_per_group", planned_replicates))

    # Determine epistemic provenance of assumed parameters
    param_sources = power_cfg.get("parameter_sources", {}) or {}
    tagged_inputs: Dict[str, Dict[str, Any]] = {}

    def tag_param(name: str, val: Any) -> None:
        loc = param_sources.get(name)
        if loc and (not valid_locators or loc in valid_locators):
            tagged_inputs[name] = {"value": val, "epistemic_tag": "[SOURCE_GROUNDED]", "locator": loc}
        else:
            tagged_inputs[name] = {
                "value": val,
                "epistemic_tag": "[ASSUMED_FOR_PLANNING]",
                "locator": loc or None,
                "note": "Assumed for prospective planning; confirm via pilot study or source prior.",
            }

    tag_param("alpha", alpha)
    tag_param("target_power", target_power)
    if attrition > 0:
        tag_param("attrition_rate", attrition)

    max_search_n = 50000
    result: Dict[str, Any] = {
        "status": "computed",
        "math_backend": "stdlib_exact_series",
        "test_type": test_type,
        "alpha": alpha,
        "target_power": target_power,
        "two_sided": two_sided,
        "attrition_rate": attrition,
    }

    if test_type == "two_sample_t":
        if "effect_size_d" in power_cfg and power_cfg["effect_size_d"] is not None:
            d = float(power_cfg["effect_size_d"])
            tag_param("effect_size_d", d)
        else:
            delta = float(power_cfg.get("delta", 1.0))
            sd = float(power_cfg.get("sd", 1.0))
            d = abs(delta) / sd if sd > 0 else 0.0
            tag_param("delta", delta)
            tag_param("sd", sd)
        if d <= 0:
            return {"status": "invalid", "error": "Effect size d must be > 0."}

        # Exact search
        n1 = 2
        while n1 < max_search_n:
            n2 = max(2, math.ceil(alloc_ratio * n1))
            if _power_two_sample_t(n1, n2, d, alpha, two_sided) >= target_power:
                break
            n1 += 1
        n2 = max(2, math.ceil(alloc_ratio * n1))
        achieved_at_req = _power_two_sample_t(n1, n2, d, alpha, two_sided)
        n1_enroll = math.ceil(n1 / max(1.0 - attrition, 1e-6))
        n2_enroll = math.ceil(n2 / max(1.0 - attrition, 1e-6))
        planned_n2 = max(2, math.ceil(alloc_ratio * planned_n))
        achieved_at_planned = _power_two_sample_t(planned_n, planned_n2, d, alpha, two_sided)

        sensitivity = []
        for mult in (0.8, 1.0, 1.25):
            dm = round(d * mult, 4)
            ns = 2
            while ns < max_search_n and _power_two_sample_t(ns, max(2, math.ceil(alloc_ratio * ns)), dm, alpha, two_sided) < target_power:
                ns += 1
            sensitivity.append({"effect_multiplier": mult, "effect_size_d": dm, "required_n_per_group": ns})

        result.update(
            {
                "effect_size_d": round(d, 6),
                "required_n_group1": n1,
                "required_n_group2": n2,
                "required_total_evaluable_n": n1 + n2,
                "required_total_enrolled_n": n1_enroll + n2_enroll,
                "achieved_power_at_required_n": round(achieved_at_req, 6),
                "planned_n_per_group": planned_n,
                "achieved_power_at_planned_n": round(achieved_at_planned, 6),
                "meets_target_power": achieved_at_planned >= target_power - 1e-9,
                "sensitivity_sweep": sensitivity,
            }
        )

    elif test_type == "paired_t":
        if "effect_size_d" in power_cfg and power_cfg["effect_size_d"] is not None:
            d = float(power_cfg["effect_size_d"])
            tag_param("effect_size_d", d)
        else:
            delta = float(power_cfg.get("delta", 1.0))
            sd_diff = float(power_cfg.get("sd_diff", power_cfg.get("sd", 1.0)))
            d = abs(delta) / sd_diff if sd_diff > 0 else 0.0
            tag_param("delta", delta)
            tag_param("sd_diff", sd_diff)
        if d <= 0:
            return {"status": "invalid", "error": "Effect size d must be > 0."}
        n = 2
        while n < max_search_n and _power_paired_t(n, d, alpha, two_sided) < target_power:
            n += 1
        achieved_req = _power_paired_t(n, d, alpha, two_sided)
        n_enroll = math.ceil(n / max(1.0 - attrition, 1e-6))
        achieved_planned = _power_paired_t(planned_n, d, alpha, two_sided)
        result.update(
            {
                "effect_size_dz": round(d, 6),
                "required_pairs": n,
                "required_enrolled_pairs": n_enroll,
                "achieved_power_at_required_n": round(achieved_req, 6),
                "planned_pairs": planned_n,
                "achieved_power_at_planned_n": round(achieved_planned, 6),
                "meets_target_power": achieved_planned >= target_power - 1e-9,
            }
        )

    elif test_type == "one_way_anova":
        k_groups = int(power_cfg.get("k_groups", 3))
        if "effect_size_f" in power_cfg and power_cfg["effect_size_f"] is not None:
            f_val = float(power_cfg["effect_size_f"])
            tag_param("effect_size_f", f_val)
        else:
            means = [float(x) for x in power_cfg.get("group_means", [0.0, 0.5, 1.0])]
            k_groups = len(means)
            sd = float(power_cfg.get("sd", 1.0))
            grand = sum(means) / len(means)
            sigma_m = math.sqrt(sum((m - grand) ** 2 for m in means) / len(means))
            f_val = sigma_m / sd if sd > 0 else 0.0
            tag_param("group_means", means)
            tag_param("sd", sd)
        if k_groups < 2 or f_val <= 0:
            return {"status": "invalid", "error": "ANOVA requires k_groups >= 2 and f > 0."}
        n = 2
        while n < max_search_n and _power_one_way_anova(n, k_groups, f_val, alpha) < target_power:
            n += 1
        achieved_req = _power_one_way_anova(n, k_groups, f_val, alpha)
        n_enroll = math.ceil(n / max(1.0 - attrition, 1e-6))
        achieved_planned = _power_one_way_anova(planned_n, k_groups, f_val, alpha)
        result.update(
            {
                "k_groups": k_groups,
                "effect_size_f": round(f_val, 6),
                "required_n_per_group": n,
                "required_total_evaluable_n": n * k_groups,
                "required_total_enrolled_n": n_enroll * k_groups,
                "achieved_power_at_required_n": round(achieved_req, 6),
                "planned_n_per_group": planned_n,
                "achieved_power_at_planned_n": round(achieved_planned, 6),
                "meets_target_power": achieved_planned >= target_power - 1e-9,
            }
        )

    elif test_type == "two_proportion_z":
        p1 = float(power_cfg.get("p1", 0.30))
        p2 = float(power_cfg.get("p2", 0.50))
        tag_param("p1", p1)
        tag_param("p2", p2)
        if not (0.0 < p1 < 1.0 and 0.0 < p2 < 1.0 and abs(p1 - p2) > 1e-9):
            return {"status": "invalid", "error": "two_proportion_z requires 0 < p1, p2 < 1 and p1 != p2."}
        n1 = 2
        while n1 < max_search_n:
            n2 = max(2, math.ceil(alloc_ratio * n1))
            if _power_two_prop_z(n1, n2, p1, p2, alpha, two_sided) >= target_power:
                break
            n1 += 1
        n2 = max(2, math.ceil(alloc_ratio * n1))
        achieved_req = _power_two_prop_z(n1, n2, p1, p2, alpha, two_sided)
        n1_enroll = math.ceil(n1 / max(1.0 - attrition, 1e-6))
        n2_enroll = math.ceil(n2 / max(1.0 - attrition, 1e-6))
        planned_n2 = max(2, math.ceil(alloc_ratio * planned_n))
        achieved_planned = _power_two_prop_z(planned_n, planned_n2, p1, p2, alpha, two_sided)
        result.update(
            {
                "p1": p1,
                "p2": p2,
                "absolute_risk_difference": round(p2 - p1, 6),
                "required_n_group1": n1,
                "required_n_group2": n2,
                "required_total_evaluable_n": n1 + n2,
                "required_total_enrolled_n": n1_enroll + n2_enroll,
                "achieved_power_at_required_n": round(achieved_req, 6),
                "planned_n_per_group": planned_n,
                "achieved_power_at_planned_n": round(achieved_planned, 6),
                "meets_target_power": achieved_planned >= target_power - 1e-9,
            }
        )
    else:
        return {"status": "unsupported_test", "error": f"Unknown test_type '{test_type}'."}

    result["assumptions_ledger"] = tagged_inputs
    return result


# ---------------------------------------------------------------------------
# Taguchi Orthogonal Arrays & DOE Matrix Generators
# ---------------------------------------------------------------------------

# Standard verified 0-indexed Taguchi orthogonal arrays
TAGUCHI_L4 = [
    [0, 0, 0],
    [0, 1, 1],
    [1, 0, 1],
    [1, 1, 0],
]

TAGUCHI_L8 = [
    [0, 0, 0, 0, 0, 0, 0],
    [0, 0, 0, 1, 1, 1, 1],
    [0, 1, 1, 0, 0, 1, 1],
    [0, 1, 1, 1, 1, 0, 0],
    [1, 0, 1, 0, 1, 0, 1],
    [1, 0, 1, 1, 0, 1, 0],
    [1, 1, 0, 0, 1, 1, 0],
    [1, 1, 0, 1, 0, 0, 1],
]

TAGUCHI_L9 = [
    [0, 0, 0, 0],
    [0, 1, 1, 1],
    [0, 2, 2, 2],
    [1, 0, 1, 2],
    [1, 1, 2, 0],
    [1, 2, 0, 1],
    [2, 0, 2, 1],
    [2, 1, 0, 2],
    [2, 2, 1, 0],
]

# Plackett-Burman L12 (12 runs, up to 11 two-level factors)
_PB12_GEN = [1, 1, 0, 1, 1, 1, 0, 0, 0, 1, 0]
TAGUCHI_L12 = [
    [_PB12_GEN[(c - r) % 11] for c in range(11)] for r in range(11)
] + [[0] * 11]

# Standard 2-level L16 (16 runs, 15 columns via GF(2) linear combinations of 4 base bits)
TAGUCHI_L16 = []
for _idx in range(16):
    _bits = [(_idx >> b) & 1 for b in (3, 2, 1, 0)]
    _row = []
    for _mask in range(1, 16):
        _v = 0
        for _b in range(4):
            if _mask & (1 << _b):
                _v ^= _bits[_b]
        _row.append(_v)
    TAGUCHI_L16.append(_row)

# L16b (16 runs, 5 four-level factors via GF(4) affine plane)
_GF4_MUL = [
    [0, 0, 0, 0],
    [0, 1, 2, 3],
    [0, 2, 3, 1],
    [0, 3, 1, 2],
]
TAGUCHI_L16B = []
for _a in range(4):
    for _b in range(4):
        TAGUCHI_L16B.append(
            [_a, _b, _a ^ _b, _a ^ _GF4_MUL[2][_b], _a ^ _GF4_MUL[3][_b]]
        )

# L27 (27 runs, 13 three-level factors via GF(3)^3 projective columns)
_GF3_COLS = [
    (1, 0, 0), (0, 1, 0), (1, 1, 0), (1, 2, 0),
    (0, 0, 1), (1, 0, 1), (1, 0, 2),
    (0, 1, 1), (0, 1, 2), (1, 1, 1), (1, 1, 2), (1, 2, 1), (1, 2, 2),
]
TAGUCHI_L27 = []
for _x in range(3):
    for _y in range(3):
        for _z in range(3):
            TAGUCHI_L27.append([(c0 * _x + c1 * _y + c2 * _z) % 3 for (c0, c1, c2) in _GF3_COLS])


def _snap_to_domain(val: float, factor: Dict[str, Any]) -> Any:
    """Snap continuous value to factor's step/precision or discrete finite levels."""
    levels = factor.get("levels")
    if isinstance(levels, list) and levels:
        if all(isinstance(lv, (int, float)) for lv in levels):
            return min(levels, key=lambda lv: abs(float(lv) - val))
        idx = int(round(val))
        idx = max(0, min(len(levels) - 1, idx))
        return levels[idx]
    step = factor.get("step")
    fmin = factor.get("min")
    fmax = factor.get("max")
    out = val
    if step and float(step) > 0:
        base = float(fmin) if fmin is not None else 0.0
        out = base + round((out - base) / float(step)) * float(step)
    if fmin is not None:
        out = max(float(fmin), out)
    if fmax is not None:
        out = min(float(fmax), out)
    return round(out, 6)


def _factor_levels(factor: Dict[str, Any], default_n: int = 2) -> List[Any]:
    if isinstance(factor.get("levels"), list) and factor["levels"]:
        return list(factor["levels"])
    fmin = float(factor.get("min", 0.0))
    fmax = float(factor.get("max", 1.0))
    n_lv = int(factor.get("n_levels", default_n))
    if n_lv <= 1:
        return [round(0.5 * (fmin + fmax), 6)]
    return [_snap_to_domain(fmin + i * (fmax - fmin) / (n_lv - 1), factor) for i in range(n_lv)]


def _check_domain_bounds(
    runs: List[Dict[str, Any]],
    factors: List[Dict[str, Any]],
    index_domains: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Validate every generated run level against declared hard bounds and source constraint_index domains."""
    violations: List[Dict[str, Any]] = []
    # Map lowercase factor name -> index domains
    idx_map: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for dom in index_domains:
        dname = str(dom.get("name", "")).strip().lower()
        if dname:
            idx_map[dname].append(dom)

    for r_i, run in enumerate(runs, start=1):
        for f in factors:
            fname = f["name"]
            if fname not in run:
                continue
            val = run[fname]
            hmin = f.get("hard_min", f.get("min"))
            hmax = f.get("hard_max", f.get("max"))
            allowed = f.get("allowed_values")
            if isinstance(val, (int, float)):
                if hmin is not None and float(val) < float(hmin) - 1e-9:
                    violations.append(
                        {
                            "type": "HARD_MIN_VIOLATION",
                            "run_id": r_i,
                            "factor": fname,
                            "value": val,
                            "limit": hmin,
                        }
                    )
                if hmax is not None and float(val) > float(hmax) + 1e-9:
                    violations.append(
                        {
                            "type": "HARD_MAX_VIOLATION",
                            "run_id": r_i,
                            "factor": fname,
                            "value": val,
                            "limit": hmax,
                        }
                    )
            if isinstance(allowed, list) and allowed and val not in allowed:
                violations.append(
                    {
                        "type": "DISCRETE_DOMAIN_VIOLATION",
                        "run_id": r_i,
                        "factor": fname,
                        "value": val,
                        "allowed_values": allowed,
                    }
                )
            # Also cross-check matched domains from constraint_index
            for dom in idx_map.get(fname.lower(), []):
                if isinstance(val, (int, float)):
                    if isinstance(dom.get("min"), (int, float)) and float(val) < float(dom["min"]) - 1e-9:
                        violations.append(
                            {
                                "type": "SOURCE_MIN_VIOLATION",
                                "run_id": r_i,
                                "factor": fname,
                                "value": val,
                                "source_min": dom["min"],
                                "locator": dom.get("locator"),
                            }
                        )
                    if isinstance(dom.get("max"), (int, float)) and float(val) > float(dom["max"]) + 1e-9:
                        violations.append(
                            {
                                "type": "SOURCE_MAX_VIOLATION",
                                "run_id": r_i,
                                "factor": fname,
                                "value": val,
                                "source_max": dom["max"],
                                "locator": dom.get("locator"),
                            }
                        )
                src_levels = dom.get("levels") or dom.get("allowed_values") or dom.get("discrete_values")
                if isinstance(src_levels, list) and src_levels and val not in src_levels:
                    violations.append(
                        {
                            "type": "SOURCE_DISCRETE_VIOLATION",
                            "run_id": r_i,
                            "factor": fname,
                            "value": val,
                            "source_allowed": src_levels,
                            "locator": dom.get("locator"),
                        }
                    )
    return violations


def generate_doe_matrix(
    spec: Dict[str, Any],
    index_domains: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Generate deterministic DOE design matrix, randomization, and balance metrics."""
    design_type = str(spec.get("design_type", "full_factorial")).lower()
    factors: List[Dict[str, Any]] = spec.get("factors", [])
    seed = int(spec.get("seed", 42))
    replicates = max(1, int(spec.get("replicates", 1)))
    n_blocks = max(1, int(spec.get("n_blocks", 1)))
    rng = random.Random(seed)

    if not factors:
        return {
            "design_type": design_type,
            "seed": seed,
            "base_condition_count": 0,
            "runs": [],
            "notes": ["No factors supplied; empty treatment matrix."],
            "constraint_violations": [],
        }

    base_conditions: List[Dict[str, Any]] = []
    notes: List[str] = []
    meta: Dict[str, Any] = {}

    need_lhs = False

    if design_type == "full_factorial":
        level_lists = [_factor_levels(f) for f in factors]
        for combo in itertools.product(*level_lists):
            base_conditions.append({f["name"]: v for f, v in zip(factors, combo)})
        meta["level_counts"] = {f["name"]: len(lv) for f, lv in zip(factors, level_lists)}

    elif design_type in ("fractional_factorial", "taguchi"):
        level_lists = [_factor_levels(f) for f in factors]
        k = len(factors)
        max_lv = max(len(lv) for lv in level_lists)
        min_lv = min(len(lv) for lv in level_lists)

        oa = None
        oa_name = ""
        if max_lv <= 2:
            if k <= 3:
                oa, oa_name = TAGUCHI_L4, "L4(2^3) / 2^(3-1) Res-III"
            elif k <= 7:
                oa, oa_name = TAGUCHI_L8, "L8(2^7) / 2^(k-p)"
            elif k <= 11:
                oa, oa_name = TAGUCHI_L12, "L12(2^11) Plackett-Burman"
            elif k <= 15:
                oa, oa_name = TAGUCHI_L16, "L16(2^15) / 2^(k-p)"
        elif max_lv <= 3 and min_lv >= 2:
            if k <= 4:
                oa, oa_name = TAGUCHI_L9, "L9(3^4)"
            elif k <= 13:
                oa, oa_name = TAGUCHI_L27, "L27(3^13)"
        elif max_lv <= 4 and k <= 5:
            oa, oa_name = TAGUCHI_L16B, "L16b(4^5)"

        if oa is not None:
            for row in oa:
                cond = {}
                for c_idx, (f, lvs) in enumerate(zip(factors, level_lists)):
                    cond[f["name"]] = lvs[row[c_idx] % len(lvs)]
                base_conditions.append(cond)
            meta["orthogonal_array"] = oa_name
            notes.append(f"Constructed deterministic orthogonal array {oa_name} ({len(base_conditions)} base runs).")
        else:
            n_target = int(spec.get("n_samples", max(12, 3 * k)))
            notes.append(
                f"Factor geometry (k={k}, max_levels={max_lv}) exceeds built-in Taguchi OAs; "
                f"fell back to deterministic maximin LHS with {n_target} runs."
            )
            design_type = "lhs_fallback_from_taguchi"
            spec = dict(spec, n_samples=n_target)
            need_lhs = True

    elif design_type == "lhs":
        need_lhs = True

    elif design_type == "ccd":
        k = len(factors)
        n_center = int(spec.get("n_center_points", 3))
        alpha_mode = str(spec.get("alpha_mode", "face_centered")).lower()
        alpha = 1.0 if alpha_mode == "face_centered" else (2 ** k) ** 0.25
        coded_pts: List[Tuple[float, ...]] = []
        # Factorial corners
        for corner in itertools.product((-1.0, 1.0), repeat=k):
            coded_pts.append(corner)
        # Axial points
        for j in range(k):
            for sign in (-alpha, alpha):
                pt = [0.0] * k
                pt[j] = sign
                coded_pts.append(tuple(pt))
        # Center points
        for _ in range(n_center):
            coded_pts.append(tuple(0.0 for _ in range(k)))

        for cpt in coded_pts:
            cond = {}
            for j, f in enumerate(factors):
                fmin = float(f.get("min", min(f["levels"]) if f.get("levels") else 0.0))
                fmax = float(f.get("max", max(f["levels"]) if f.get("levels") else 1.0))
                mid = 0.5 * (fmin + fmax)
                half = 0.5 * (fmax - fmin)
                raw_val = mid + cpt[j] * half
                if alpha_mode == "rotatable":
                    # Do NOT silently hide out-of-bounds rotatable star points; keep raw so violation checker flags if unsafe
                    cond[f["name"]] = round(raw_val, 6)
                else:
                    cond[f["name"]] = _snap_to_domain(raw_val, f)
            base_conditions.append(cond)
        meta["ccd_alpha_mode"] = alpha_mode
        meta["ccd_alpha"] = round(alpha, 4)
        meta["n_center_points"] = n_center

    elif design_type == "box_behnken":
        k = len(factors)
        if k < 3:
            notes.append("Box-Behnken requires >= 3 factors; fell back to face-centered CCD.")
            return generate_doe_matrix(dict(spec, design_type="ccd", alpha_mode="face_centered"), index_domains)
        n_center = int(spec.get("n_center_points", 3))
        coded_pts = []
        for i in range(k):
            for j in range(i + 1, k):
                for si, sj in itertools.product((-1.0, 1.0), repeat=2):
                    pt = [0.0] * k
                    pt[i] = si
                    pt[j] = sj
                    coded_pts.append(tuple(pt))
        for _ in range(n_center):
            coded_pts.append(tuple(0.0 for _ in range(k)))
        for cpt in coded_pts:
            cond = {}
            for j, f in enumerate(factors):
                fmin = float(f.get("min", min(f["levels"]) if f.get("levels") else 0.0))
                fmax = float(f.get("max", max(f["levels"]) if f.get("levels") else 1.0))
                mid = 0.5 * (fmin + fmax)
                half = 0.5 * (fmax - fmin)
                cond[f["name"]] = _snap_to_domain(mid + cpt[j] * half, f)
            base_conditions.append(cond)
        meta["n_center_points"] = n_center

    elif design_type == "rcbd":
        level_lists = [_factor_levels(f) for f in factors]
        for combo in itertools.product(*level_lists):
            base_conditions.append({f["name"]: v for f, v in zip(factors, combo)})
        meta["blocking_scheme"] = f"{n_blocks} randomized complete blocks"

    elif design_type == "crossover":
        # Treatments from first factor (or Cartesian combinations if multiple)
        level_lists = [_factor_levels(f) for f in factors]
        treatments = [{f["name"]: v for f, v in zip(factors, combo)} for combo in itertools.product(*level_lists)]
        t_cnt = len(treatments)
        # Balanced Latin square (doubled reversed when odd for Williams carryover balance)
        sequences: List[List[int]] = []
        for s in range(t_cnt):
            seq = [(s + p) % t_cnt for p in range(t_cnt)]
            sequences.append(seq)
        if t_cnt % 2 == 1 and t_cnt > 1:
            for s in range(t_cnt):
                sequences.append(list(reversed(sequences[s])))
        meta["crossover_sequences"] = len(sequences)
        meta["periods"] = t_cnt
        for seq_idx, seq in enumerate(sequences, start=1):
            for period_idx, trt_idx in enumerate(seq, start=1):
                rec = dict(treatments[trt_idx])
                rec["sequence_id"] = f"SEQ-{seq_idx}"
                rec["period"] = period_idx
                base_conditions.append(rec)

    elif design_type == "custom_runs":
        for cond in spec.get("custom_runs", []):
            base_conditions.append(dict(cond))
    else:
        notes.append(f"Unknown design_type '{design_type}'; defaulted to full_factorial.")
        level_lists = [_factor_levels(f) for f in factors]
        for combo in itertools.product(*level_lists):
            base_conditions.append({f["name"]: v for f, v in zip(factors, combo)})

    if need_lhs:
        k = len(factors)
        n_samples = max(k + 1, int(spec.get("n_samples", max(12, 4 * k))))
        best_unit_pts: List[List[float]] = []
        best_min_dist = -1.0
        for _cand in range(32):
            cols = []
            for _j in range(k):
                perm = list(range(n_samples))
                rng.shuffle(perm)
                col = [(p + rng.random()) / n_samples for p in perm]
                cols.append(col)
            pts = [[cols[j][i] for j in range(k)] for i in range(n_samples)]
            min_d = float("inf")
            for a_i in range(n_samples):
                for b_i in range(a_i + 1, n_samples):
                    d2 = sum((pts[a_i][j] - pts[b_i][j]) ** 2 for j in range(k))
                    if d2 < min_d:
                        min_d = d2
            if min_d > best_min_dist:
                best_min_dist = min_d
                best_unit_pts = pts

        for pt in best_unit_pts:
            cond = {}
            for j, f in enumerate(factors):
                u = pt[j]
                if isinstance(f.get("levels"), list) and f["levels"]:
                    lvs = f["levels"]
                    cond[f["name"]] = lvs[min(len(lvs) - 1, int(u * len(lvs)))]
                else:
                    fmin = float(f.get("min", 0.0))
                    fmax = float(f.get("max", 1.0))
                    cond[f["name"]] = _snap_to_domain(fmin + u * (fmax - fmin), f)
            base_conditions.append(cond)
        meta["maximin_unit_distance"] = round(math.sqrt(max(best_min_dist, 0.0)), 6)

    # Expand replicates & assign randomized run order / blocks
    expanded_runs: List[Dict[str, Any]] = []
    if design_type == "rcbd":
        run_counter = 0
        for blk in range(1, n_blocks + 1):
            blk_runs = []
            for c_idx, cond in enumerate(base_conditions, start=1):
                for rep in range(1, replicates + 1):
                    r = dict(cond)
                    r["condition_id"] = f"C{c_idx:03d}"
                    r["replicate"] = rep
                    r["block_id"] = f"BLK-{blk}"
                    blk_runs.append(r)
            rng.shuffle(blk_runs)
            for r in blk_runs:
                run_counter += 1
                r["run_order"] = run_counter
                expanded_runs.append(r)
    elif design_type == "crossover":
        run_counter = 0
        for rep in range(1, replicates + 1):
            for c_idx, cond in enumerate(base_conditions, start=1):
                run_counter += 1
                r = dict(cond)
                r["condition_id"] = f"XO-{c_idx:03d}"
                r["subject_cohort"] = rep
                r["block_id"] = f"PERIOD-{cond.get('period', 1)}"
                r["run_order"] = run_counter
                expanded_runs.append(r)
    else:
        for c_idx, cond in enumerate(base_conditions, start=1):
            for rep in range(1, replicates + 1):
                r = dict(cond)
                r["condition_id"] = f"C{c_idx:03d}"
                r["replicate"] = rep
                expanded_runs.append(r)
        rng.shuffle(expanded_runs)
        for idx, r in enumerate(expanded_runs, start=1):
            r["run_order"] = idx
            r["block_id"] = f"BLK-{((idx - 1) % n_blocks) + 1}"

    # Check domain & hard hardware bounds
    violations = _check_domain_bounds(expanded_runs, factors, index_domains)

    # Confounder balance & run-order drift check
    order_drift: Dict[str, Any] = {}
    n_tot = len(expanded_runs)
    if n_tot >= 4:
        orders = [float(r["run_order"]) for r in expanded_runs]
        mean_o = sum(orders) / n_tot
        var_o = sum((o - mean_o) ** 2 for o in orders)
        for f in factors:
            fname = f["name"]
            vals = [r[fname] for r in expanded_runs]
            if all(isinstance(v, (int, float)) for v in vals):
                fvals = [float(v) for v in vals]
                mean_v = sum(fvals) / n_tot
                var_v = sum((v - mean_v) ** 2 for v in fvals)
                if var_o > 0 and var_v > 0:
                    cov = sum((o - mean_o) * (v - mean_v) for o, v in zip(orders, fvals))
                    corr = cov / math.sqrt(var_o * var_v)
                    order_drift[fname] = {
                        "pearson_r_with_run_order": round(corr, 4),
                        "drift_warning": abs(corr) > 0.35,
                    }

    return {
        "design_type": design_type,
        "seed": seed,
        "replicates": replicates,
        "n_blocks": n_blocks,
        "base_condition_count": len(base_conditions),
        "treatment_unit_count": len(expanded_runs),
        "metadata": meta,
        "runs": expanded_runs,
        "order_drift_diagnostics": order_drift,
        "constraint_violations": violations,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Resource, Cost, Booking, Critical-Path Schedule & Control/FMEA Audits
# ---------------------------------------------------------------------------

def evaluate_controls(spec: Dict[str, Any], n_blocks: int) -> Dict[str, Any]:
    controls = spec.get("controls", []) or []
    required_types = [str(x).lower() for x in spec.get("required_control_types", ["negative", "positive"])]
    present_types = set()
    control_units = 0
    issues: List[str] = []
    normalized: List[Dict[str, Any]] = []

    for c in controls:
        ctype = str(c.get("control_type", c.get("type", "other"))).lower()
        present_types.add(ctype)
        per_block = c.get("runs_per_block")
        if per_block is not None:
            units = int(per_block) * n_blocks
        else:
            units = int(c.get("replicates", c.get("runs", 1)))
        control_units += max(0, units)
        confounder = str(c.get("confounder_addressed", "")).strip()
        expected = str(c.get("expected_behavior", "")).strip()
        if not confounder:
            issues.append(f"Control '{c.get('name', ctype)}' missing confounder_addressed rationale.")
        if not expected:
            issues.append(f"Control '{c.get('name', ctype)}' missing expected_behavior acceptance criterion.")
        normalized.append(
            {
                "name": str(c.get("name", ctype)),
                "control_type": ctype,
                "units": units,
                "confounder_addressed": confounder or "[MISSING_RATIONALE]",
                "expected_behavior": expected or "[MISSING_EXPECTED_BEHAVIOR]",
                "epistemic_tag": "[EXPECTED_OUTCOME_NOT_MEASURED]",
            }
        )

    missing_required = [rt for rt in required_types if rt not in present_types]
    for mr in missing_required:
        issues.append(f"[MISSING_REQUIRED_CONTROL] Required control type '{mr}' is absent.")

    return {
        "controls": normalized,
        "control_unit_count": control_units,
        "present_control_types": sorted(present_types),
        "missing_required_controls": missing_required,
        "controls_complete": len(missing_required) == 0 and len(issues) == 0,
        "issues": issues,
    }


def evaluate_schedule_dag(
    steps: List[Dict[str, Any]],
    fallback_hours: float,
    time_limit_hours: Optional[float],
) -> Dict[str, Any]:
    """Compute exact critical-path makespan for parallel/sequential workflow steps."""
    if not steps:
        makespan = round(fallback_hours, 4)
        feasible = (time_limit_hours is None) or (makespan <= time_limit_hours + 1e-9)
        return {
            "mode": "aggregate_estimate",
            "sequential_sum_hours": makespan,
            "critical_path_makespan_hours": makespan,
            "critical_path_steps": [],
            "time_limit_hours": time_limit_hours,
            "time_feasible": feasible,
            "time_margin_hours": round(time_limit_hours - makespan, 4) if time_limit_hours is not None else None,
            "step_schedule": [],
        }

    by_id: Dict[str, Dict[str, Any]] = {}
    for i, st in enumerate(steps, start=1):
        sid = str(st.get("step_id", f"S{i}"))
        by_id[sid] = {
            "step_id": sid,
            "name": str(st.get("name", sid)),
            "duration_hours": max(0.0, float(st.get("duration_hours", 0.0))),
            "depends_on": [str(d) for d in (st.get("depends_on") or [])],
            "equipment": st.get("equipment"),
        }

    in_deg: Dict[str, int] = {sid: 0 for sid in by_id}
    children: Dict[str, List[str]] = defaultdict(list)
    for sid, st in by_id.items():
        for dep in st["depends_on"]:
            if dep in by_id:
                children[dep].append(sid)
                in_deg[sid] += 1

    q = deque(sid for sid, deg in in_deg.items() if deg == 0)
    topo: List[str] = []
    while q:
        u = q.popleft()
        topo.append(u)
        for v in children[u]:
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    if len(topo) != len(by_id):
        return {
            "mode": "dag_error",
            "error": "Cycle detected in workflow_steps dependencies.",
            "time_feasible": False,
        }

    es: Dict[str, float] = {}
    ef: Dict[str, float] = {}
    pred: Dict[str, Optional[str]] = {}
    for sid in topo:
        deps = [d for d in by_id[sid]["depends_on"] if d in by_id]
        if not deps:
            es[sid] = 0.0
            pred[sid] = None
        else:
            best_dep = max(deps, key=lambda d: ef[d])
            es[sid] = ef[best_dep]
            pred[sid] = best_dep
        ef[sid] = es[sid] + by_id[sid]["duration_hours"]

    makespan = max(ef.values()) if ef else 0.0
    end_node = max(ef, key=lambda s: ef[s]) if ef else None
    crit_path: List[str] = []
    cur = end_node
    while cur is not None:
        crit_path.append(cur)
        cur = pred[cur]
    crit_path.reverse()

    seq_sum = sum(st["duration_hours"] for st in by_id.values())
    feasible = (time_limit_hours is None) or (makespan <= time_limit_hours + 1e-9)
    return {
        "mode": "critical_path_dag",
        "sequential_sum_hours": round(seq_sum, 4),
        "critical_path_makespan_hours": round(makespan, 4),
        "parallel_time_saved_hours": round(max(0.0, seq_sum - makespan), 4),
        "critical_path_steps": crit_path,
        "time_limit_hours": time_limit_hours,
        "time_feasible": feasible,
        "time_margin_hours": round(time_limit_hours - makespan, 4) if time_limit_hours is not None else None,
        "step_schedule": [
            {
                "step_id": sid,
                "name": by_id[sid]["name"],
                "duration_hours": by_id[sid]["duration_hours"],
                "earliest_start_h": round(es[sid], 4),
                "earliest_finish_h": round(ef[sid], 4),
                "on_critical_path": sid in crit_path,
            }
            for sid in topo
        ],
    }


def evaluate_resources_and_budget(
    spec: Dict[str, Any],
    treatment_units: int,
    control_units: int,
) -> Dict[str, Any]:
    """Exact arithmetic for reagent packs, equipment bookings, fixed/per-run fees, and budget ceilings."""
    res = spec.get("resources", {}) or {}
    total_units = treatment_units + control_units
    currency = str(res.get("currency", "USD"))
    budget_limit = res.get("budget_limit")
    budget_limit_f = float(budget_limit) if budget_limit is not None else None
    time_limit = res.get("time_limit_hours")
    time_limit_f = float(time_limit) if time_limit is not None else None

    per_unit_cost = float(res.get("cost_per_unit", res.get("cost_per_run", 0.0)))
    unit_subtotal = round(per_unit_cost * total_units, 4)

    fixed_items = []
    fixed_total = 0.0
    for fi in res.get("fixed_costs", []) or []:
        amt = float(fi.get("amount", fi.get("cost", 0.0)))
        fixed_total += amt
        fixed_items.append(
            {
                "name": str(fi.get("name", "fixed_item")),
                "amount": round(amt, 4),
                "source_locator": fi.get("source_locator"),
                "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]" if fi.get("source_locator") else "[ASSUMED_FOR_PLANNING]",
            }
        )

    reagent_items = []
    reagent_total = 0.0
    resource_violations: List[Dict[str, Any]] = []
    for rg in res.get("reagents", []) or []:
        name = str(rg.get("name", "reagent"))
        qty_per_unit = float(rg.get("qty_per_unit", 0.0))
        fixed_qty = float(rg.get("fixed_qty", 0.0))
        overage = float(rg.get("overage_factor", 1.0))
        raw_qty = qty_per_unit * total_units + fixed_qty
        adj_qty = raw_qty * overage
        pack_size = rg.get("pack_size")
        pack_price = rg.get("pack_price")
        unit_price = rg.get("unit_price")
        stock_avail = rg.get("stock_available")

        if pack_size is not None and float(pack_size) > 0 and pack_price is not None:
            packs_needed = math.ceil(adj_qty / float(pack_size)) if adj_qty > 0 else 0
            subtotal = packs_needed * float(pack_price)
            if stock_avail is not None and packs_needed > float(stock_avail):
                resource_violations.append(
                    {
                        "type": "REAGENT_STOCK_SHORTAGE",
                        "item": name,
                        "needed_packs": packs_needed,
                        "stock_available": stock_avail,
                        "substitutable": rg.get("substitutable", False),
                    }
                )
        else:
            packs_needed = None
            subtotal = adj_qty * float(unit_price or 0.0)
            if stock_avail is not None and adj_qty > float(stock_avail):
                resource_violations.append(
                    {
                        "type": "REAGENT_STOCK_SHORTAGE",
                        "item": name,
                        "needed_qty": round(adj_qty, 4),
                        "stock_available": stock_avail,
                        "substitutable": rg.get("substitutable", False),
                    }
                )

        reagent_total += subtotal
        reagent_items.append(
            {
                "name": name,
                "unit": str(rg.get("unit", "")),
                "raw_qty_needed": round(raw_qty, 4),
                "overage_factor": overage,
                "adjusted_qty_needed": round(adj_qty, 4),
                "pack_size": pack_size,
                "packs_needed": packs_needed,
                "subtotal": round(subtotal, 4),
                "substitutable": bool(rg.get("substitutable", False)),
                "source_locator": rg.get("source_locator"),
                "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]" if rg.get("source_locator") else "[ASSUMED_FOR_PLANNING]",
            }
        )

    equipment_items = []
    equipment_total = 0.0
    max_eq_hours = 0.0
    for eq in res.get("equipment_bookings", []) or []:
        name = str(eq.get("name", eq.get("model", "equipment")))
        batch_cap = max(1, int(eq.get("batch_capacity", 1)))
        batches = int(eq.get("explicit_batches", math.ceil(total_units / batch_cap))) if total_units > 0 else 0
        setup_h = float(eq.get("setup_hours", 0.0))
        run_h = float(eq.get("hours_per_batch", eq.get("hours_per_run", 0.0)))
        teardown_h = float(eq.get("teardown_hours", 0.0))
        raw_hours = setup_h + batches * run_h + teardown_h
        slot_gran = float(eq.get("slot_granularity_hours", 0.0))
        booked_hours = math.ceil(raw_hours / slot_gran) * slot_gran if slot_gran > 0 and raw_hours > 0 else raw_hours
        hourly_rate = float(eq.get("hourly_rate", 0.0))
        subtotal = booked_hours * hourly_rate
        max_avail = eq.get("max_bookable_hours")
        if max_avail is not None and booked_hours > float(max_avail) + 1e-9:
            resource_violations.append(
                {
                    "type": "EQUIPMENT_BOOKING_OVERFLOW",
                    "equipment": name,
                    "booked_hours": round(booked_hours, 4),
                    "max_bookable_hours": float(max_avail),
                }
            )
        equipment_total += subtotal
        max_eq_hours = max(max_eq_hours, booked_hours)
        equipment_items.append(
            {
                "name": name,
                "batches": batches,
                "batch_capacity": batch_cap,
                "raw_hours": round(raw_hours, 4),
                "booked_hours": round(booked_hours, 4),
                "hourly_rate": hourly_rate,
                "subtotal": round(subtotal, 4),
                "max_bookable_hours": max_avail,
                "substitutable": bool(eq.get("substitutable", False)),
                "source_locator": eq.get("source_locator"),
                "epistemic_tag": "[ORGANIZER_PROSPECTIVE_CONTRACT]" if eq.get("source_locator") else "[ASSUMED_FOR_PLANNING]",
            }
        )

    total_cost = round(unit_subtotal + fixed_total + reagent_total + equipment_total, 2)
    budget_feasible = (budget_limit_f is None) or (total_cost <= budget_limit_f + 1e-9)
    if not budget_feasible and budget_limit_f is not None:
        resource_violations.append(
            {
                "type": "BUDGET_OVERFLOW",
                "total_cost": total_cost,
                "budget_limit": budget_limit_f,
                "excess_cost": round(total_cost - budget_limit_f, 2),
                "currency": currency,
            }
        )

    time_per_unit = float(res.get("time_per_unit_hours", res.get("time_per_run_hours", 0.0)))
    fallback_hours = max(max_eq_hours, time_per_unit * total_units)
    schedule = evaluate_schedule_dag(spec.get("workflow_steps", []) or [], fallback_hours, time_limit_f)
    if not schedule.get("time_feasible", True):
        resource_violations.append(
            {
                "type": "TIME_LIMIT_OVERFLOW",
                "makespan_hours": schedule.get("critical_path_makespan_hours"),
                "time_limit_hours": time_limit_f,
            }
        )

    return {
        "currency": currency,
        "treatment_units": treatment_units,
        "control_units": control_units,
        "total_experimental_units": total_units,
        "cost_breakdown": {
            "per_unit_subtotal": round(unit_subtotal, 2),
            "fixed_costs_subtotal": round(fixed_total, 2),
            "reagents_subtotal": round(reagent_total, 2),
            "equipment_bookings_subtotal": round(equipment_total, 2),
            "total_cost": total_cost,
        },
        "fixed_costs": fixed_items,
        "reagents": reagent_items,
        "equipment_bookings": equipment_items,
        "budget_limit": budget_limit_f,
        "budget_feasible": budget_feasible,
        "budget_margin": round(budget_limit_f - total_cost, 2) if budget_limit_f is not None else None,
        "budget_utilization_pct": round(100.0 * total_cost / budget_limit_f, 2) if budget_limit_f and budget_limit_f > 0 else None,
        "schedule": schedule,
        "resource_violations": resource_violations,
        "prospective_disclaimer": (
            "All resource/cost/booking figures are prospective planning arithmetic derived from organizer contracts or "
            "explicitly tagged planning assumptions—not formal vendor quotes or executed lab charges."
        ),
    }


def evaluate_fmea(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Compute FMEA risk priority numbers (RPN) and verify contingency completeness."""
    raw_risks = spec.get("risks", []) or []
    entries = []
    issues: List[str] = []
    high_count = 0
    covered_cats = set()

    for idx, rk in enumerate(raw_risks, start=1):
        sev = max(1, min(5, int(rk.get("severity", 3))))
        lik = max(1, min(5, int(rk.get("likelihood", 3))))
        det = max(1, min(5, int(rk.get("detectability", 3))))
        rpn = sev * lik * det
        tier = "HIGH" if (rpn >= 36 or sev >= 5) else ("MEDIUM" if rpn >= 16 else "LOW")
        if tier == "HIGH":
            high_count += 1
        cat = str(rk.get("category", "general")).lower()
        covered_cats.add(cat)
        mit = str(rk.get("mitigation", "")).strip()
        abort = str(rk.get("abort_criteria", rk.get("stop_loss_criterion", ""))).strip()
        trigger = str(rk.get("trigger_metric", "")).strip()
        fallback = str(rk.get("fallback_path", "")).strip()
        if not mit:
            issues.append(f"Risk R{idx} ('{rk.get('failure_mode', '')}') missing mitigation.")
        if not abort:
            issues.append(f"Risk R{idx} ('{rk.get('failure_mode', '')}') missing abort_criteria / stop_loss_criterion.")
        entries.append(
            {
                "risk_id": str(rk.get("risk_id", f"R{idx:02d}")),
                "category": cat,
                "failure_mode": str(rk.get("failure_mode", "")),
                "severity": sev,
                "likelihood": lik,
                "detectability": det,
                "rpn": rpn,
                "risk_tier": tier,
                "trigger_metric": trigger or "[UNSPECIFIED_TRIGGER]",
                "mitigation": mit or "[MISSING_MITIGATION]",
                "abort_criteria": abort or "[MISSING_ABORT_CRITERIA]",
                "fallback_path": fallback or "[UNSPECIFIED_FALLBACK]",
            }
        )

    entries.sort(key=lambda e: (-e["rpn"], -e["severity"]))
    if not entries:
        issues.append("[MISSING_FMEA] No failure modes defined; add domain-specific risk & contingency entries.")

    return {
        "risk_count": len(entries),
        "high_risk_count": high_count,
        "categories_covered": sorted(covered_cats),
        "entries": entries,
        "fmea_complete": len(entries) > 0 and len(issues) == 0,
        "issues": issues,
    }


def build_tradeoff_recommendations(
    spec: Dict[str, Any],
    doe_res: Dict[str, Any],
    res_eval: Dict[str, Any],
    power_eval: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Suggest deterministic remediation levers when a candidate plan violates budget/time/power."""
    recs: List[Dict[str, Any]] = []
    if not res_eval["budget_feasible"] or not res_eval["schedule"].get("time_feasible", True):
        if doe_res["design_type"] == "full_factorial" and len(spec.get("factors", [])) >= 3:
            recs.append(
                {
                    "action": "switch_doe_to_taguchi_or_lhs",
                    "rationale": (
                        f"Full factorial requires {doe_res['base_condition_count']} base conditions; "
                        "switching to Taguchi orthogonal array (L8/L9/L16) or maximin LHS reduces run count "
                        "while preserving main-effect orthogonality."
                    ),
                }
            )
        if int(spec.get("replicates", 1)) > 2:
            recs.append(
                {
                    "action": "adjust_replicates_with_power_check",
                    "rationale": (
                        f"Reducing replicates from {spec.get('replicates')} to {int(spec.get('replicates')) - 1} "
                        "cuts treatment units proportionally; verify achieved power stays >= target_power."
                    ),
                }
            )
        recs.append(
            {
                "action": "stage_experiment_into_screening_and_confirmation",
                "rationale": (
                    "Split into Phase 1 (fractional screening) + go/no-go gate + Phase 2 (focused confirmation) "
                    "to stay inside single-window booking and budget ceilings."
                ),
            }
        )
    if power_eval.get("status") == "computed" and not power_eval.get("meets_target_power", True):
        req_n = (
            power_eval.get("required_n_group1")
            or power_eval.get("required_n_per_group")
            or power_eval.get("required_pairs")
        )
        recs.append(
            {
                "action": "increase_replicates_or_use_blocking",
                "rationale": (
                    f"Planned replicates achieve power={power_eval.get('achieved_power_at_planned_n')}, "
                    f"below target={power_eval.get('target_power')}; need n={req_n} per group or variance-reducing blocking."
                ),
            }
        )
    return recs


# ---------------------------------------------------------------------------
# Single-Version & Multi-Version Plan Evaluator + Template Generator
# ---------------------------------------------------------------------------

def evaluate_single_plan(
    spec: Dict[str, Any],
    index_domains: List[Dict[str, Any]],
    valid_locators: set,
) -> Dict[str, Any]:
    version_id = str(spec.get("version_id", spec.get("plan_id", "v1")))
    doe_res = generate_doe_matrix(spec, index_domains)
    ctrl_eval = evaluate_controls(spec, doe_res["n_blocks"])
    res_eval = evaluate_resources_and_budget(
        spec,
        treatment_units=doe_res["treatment_unit_count"],
        control_units=ctrl_eval["control_unit_count"],
    )
    power_eval = compute_power_analysis(
        spec.get("power_analysis"),
        planned_replicates=int(spec.get("replicates", 1)),
        valid_locators=valid_locators,
    )
    fmea_eval = evaluate_fmea(spec)
    recs = build_tradeoff_recommendations(spec, doe_res, res_eval, power_eval)

    all_violations = list(doe_res["constraint_violations"]) + list(res_eval["resource_violations"])
    overall_feasible = (
        len(all_violations) == 0
        and res_eval["budget_feasible"]
        and res_eval["schedule"].get("time_feasible", True)
        and ctrl_eval["controls_complete"]
    )

    return {
        "version_id": version_id,
        "label": str(spec.get("label", version_id)),
        "rationale": str(spec.get("rationale", "")),
        "overall_feasible": overall_feasible,
        "violation_count": len(all_violations),
        "all_violations": all_violations,
        "doe": doe_res,
        "controls": ctrl_eval,
        "power_analysis": power_eval,
        "resources_and_schedule": res_eval,
        "fmea": fmea_eval,
        "tradeoff_recommendations": recs,
    }


def build_template_spec(constraint_index: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Generate a ready-to-edit design_spec.json skeleton pre-populated from constraint_index.json."""
    factors = []
    budget_limit = None
    time_limit = None
    currency = "USD"
    if constraint_index:
        ec = constraint_index.get("extracted_constraints", {})
        for dom in ec.get("parameter_domains", [])[:6]:
            f: Dict[str, Any] = {"name": dom.get("name", "factor"), "unit": dom.get("unit", "")}
            if dom.get("levels") or dom.get("allowed_values"):
                f["levels"] = dom.get("levels") or dom.get("allowed_values")
            elif dom.get("min") is not None and dom.get("max") is not None:
                f["min"] = dom["min"]
                f["max"] = dom["max"]
                f["n_levels"] = 3
            else:
                continue
            factors.append(f)
        bcs = ec.get("resource_price_booking_contracts", {}).get("budget_ceilings", [])
        if bcs:
            budget_limit = bcs[0].get("value")
            currency = bcs[0].get("currency") or "USD"
        tcs = ec.get("resource_price_booking_contracts", {}).get("time_ceilings", [])
        if tcs:
            time_limit = tcs[0].get("value") * (24.0 if tcs[0].get("unit") == "days" else 1.0)
    if not factors:
        factors = [
            {"name": "factor_A", "unit": "unit", "levels": [1, 2, 3]},
            {"name": "factor_B", "unit": "unit", "levels": [10, 20]},
        ]
    return {
        "version_id": "v1",
        "label": "Initial baseline candidate plan (edit before running)",
        "design_type": "full_factorial",
        "seed": 42,
        "replicates": 3,
        "n_blocks": 1,
        "factors": factors,
        "required_control_types": ["negative", "positive", "blank"],
        "controls": [
            {
                "name": "Negative/Vehicle Control",
                "control_type": "negative",
                "replicates": 3,
                "confounder_addressed": "Rules out background noise and vehicle/solvent effects",
                "expected_behavior": "Baseline readout within historical negative range [EXPECTED_OUTCOME_NOT_MEASURED]",
            },
            {
                "name": "Positive Benchmark Control",
                "control_type": "positive",
                "replicates": 3,
                "confounder_addressed": "Confirms assay sensitivity and reagent activity",
                "expected_behavior": "Clear response above detection threshold [EXPECTED_OUTCOME_NOT_MEASURED]",
            },
            {
                "name": "Reagent Blank",
                "control_type": "blank",
                "replicates": 2,
                "confounder_addressed": "Detects instrument drift or reagent contamination",
                "expected_behavior": "Signal below limit of detection [EXPECTED_OUTCOME_NOT_MEASURED]",
            },
        ],
        "power_analysis": {
            "test_type": "two_sample_t",
            "effect_size_d": 1.0,
            "alpha": 0.05,
            "target_power": 0.80,
            "two_sided": True,
            "attrition_rate": 0.0,
            "parameter_sources": {},
        },
        "resources": {
            "currency": currency,
            "budget_limit": budget_limit,
            "time_limit_hours": time_limit,
            "cost_per_unit": 0.0,
            "fixed_costs": [],
            "reagents": [],
            "equipment_bookings": [],
        },
        "workflow_steps": [],
        "risks": [
            {
                "risk_id": "R01",
                "category": "no_signal_or_assay_failure",
                "failure_mode": "Positive control fails acceptance threshold",
                "severity": 5,
                "likelihood": 2,
                "detectability": 1,
                "trigger_metric": "Positive control readout < pre-specified threshold",
                "mitigation": "Verify reagent expiration, instrument calibration, and fresh positive stock before main batch",
                "abort_criteria": "Halt batch if positive control fails two consecutive QC checks",
                "fallback_path": "Re-prepare fresh working reagent lot and re-run pilot QC plate",
            }
        ],
    }


def write_runs_csv(runs: List[Dict[str, Any]], csv_path: Path) -> None:
    if not runs:
        return
    keys: List[str] = []
    for r in runs:
        for k in r.keys():
            if k not in keys:
                keys.append(k)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for r in runs:
            writer.writerow(r)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Deterministic DOE matrix generator, exact power calculator, resource/booking/DAG schedule arithmetic, and FMEA engine."
    )
    ap.add_argument("--spec", default=None, help="Path to design_spec.json (single plan or multi-version {'versions': [...]}).")
    ap.add_argument("--constraint-index", default=None, help="Optional path to /app/work/constraint_index.json for source-bound validation.")
    ap.add_argument("--out", default="/app/work/doe_plan.json", help="Output path for doe_plan.json.")
    ap.add_argument("--plan-csv", default=None, help="Optional CSV export of the recommended/primary DOE run matrix.")
    ap.add_argument("--template", default=None, help="Write a starter design_spec.json pre-populated from --constraint-index and exit.")
    args = ap.parse_args(argv)

    constraint_index: Optional[Dict[str, Any]] = None
    index_domains: List[Dict[str, Any]] = []
    valid_locators: set = set()
    if args.constraint_index and Path(args.constraint_index).is_file():
        constraint_index = json.loads(Path(args.constraint_index).read_text(encoding="utf-8"))
        index_domains = constraint_index.get("extracted_constraints", {}).get("parameter_domains", [])
        valid_locators = {c.get("locator") for c in constraint_index.get("evidence_chunks", []) if c.get("locator")}
        valid_locators.update(n.get("locator") for n in constraint_index.get("numeric_ledger", []) if n.get("locator"))

    if args.template:
        tpl = build_template_spec(constraint_index)
        tp = Path(args.template)
        tp.parent.mkdir(parents=True, exist_ok=True)
        tp.write_text(json.dumps(tpl, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[TEMPLATE_OK] Wrote starter design spec to {tp}")
        return 0

    if not args.spec or not Path(args.spec).is_file():
        print(f"[ERROR] --spec file not found: {args.spec}", file=sys.stderr)
        return 1

    spec_data = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if isinstance(spec_data, dict) and isinstance(spec_data.get("versions"), list):
        evaluated = [evaluate_single_plan(v, index_domains, valid_locators) for v in spec_data["versions"]]
        comparison = []
        for ev in evaluated:
            comparison.append(
                {
                    "version_id": ev["version_id"],
                    "label": ev["label"],
                    "design_type": ev["doe"]["design_type"],
                    "base_conditions": ev["doe"]["base_condition_count"],
                    "total_units": ev["resources_and_schedule"]["total_experimental_units"],
                    "achieved_power": ev["power_analysis"].get("achieved_power_at_planned_n"),
                    "meets_target_power": ev["power_analysis"].get("meets_target_power"),
                    "total_cost": ev["resources_and_schedule"]["cost_breakdown"]["total_cost"],
                    "budget_feasible": ev["resources_and_schedule"]["budget_feasible"],
                    "makespan_hours": ev["resources_and_schedule"]["schedule"].get("critical_path_makespan_hours"),
                    "time_feasible": ev["resources_and_schedule"]["schedule"].get("time_feasible"),
                    "controls_complete": ev["controls"]["controls_complete"],
                    "fmea_complete": ev["fmea"]["fmea_complete"],
                    "violation_count": ev["violation_count"],
                    "overall_feasible": ev["overall_feasible"],
                }
            )

        # Pick best feasible version (prefer feasible -> meets_target_power -> fmea_complete -> lowest cost)
        def rank_key(ev: Dict[str, Any]) -> Tuple[int, int, int, int, float]:
            return (
                0 if ev["overall_feasible"] else 1,
                ev["violation_count"],
                0 if ev["power_analysis"].get("meets_target_power", False) else 1,
                0 if ev["fmea"]["fmea_complete"] else 1,
                ev["resources_and_schedule"]["cost_breakdown"]["total_cost"],
            )

        best = min(evaluated, key=rank_key) if evaluated else None
        auto_changes = []
        for i in range(1, len(evaluated)):
            prev, curr = evaluated[i - 1], evaluated[i]
            auto_changes.append(
                {
                    "from_version": prev["version_id"],
                    "to_version": curr["version_id"],
                    "design_change": f"{prev['doe']['design_type']} -> {curr['doe']['design_type']}",
                    "unit_delta": curr["resources_and_schedule"]["total_experimental_units"]
                    - prev["resources_and_schedule"]["total_experimental_units"],
                    "cost_delta": round(
                        curr["resources_and_schedule"]["cost_breakdown"]["total_cost"]
                        - prev["resources_and_schedule"]["cost_breakdown"]["total_cost"],
                        2,
                    ),
                    "makespan_delta_hours": round(
                        (curr["resources_and_schedule"]["schedule"].get("critical_path_makespan_hours") or 0.0)
                        - (prev["resources_and_schedule"]["schedule"].get("critical_path_makespan_hours") or 0.0),
                        4,
                    ),
                    "violations_delta": curr["violation_count"] - prev["violation_count"],
                    "rationale": curr["rationale"],
                }
            )

        output_doc = {
            "schema_version": "1.0.0",
            "generated_at_utc": timestamp,
            "mode": "multi_version",
            "case_id": constraint_index.get("case_id") if constraint_index else spec_data.get("case_id"),
            "recommended_version_id": best["version_id"] if best else None,
            "version_comparison": comparison,
            "auto_change_records": auto_changes,
            "versions_evaluated": evaluated,
        }
        primary_runs = best["doe"]["runs"] if best else []
    else:
        ev = evaluate_single_plan(spec_data, index_domains, valid_locators)
        output_doc = {
            "schema_version": "1.0.0",
            "generated_at_utc": timestamp,
            "mode": "single_version",
            "case_id": constraint_index.get("case_id") if constraint_index else spec_data.get("case_id"),
            "recommended_version_id": ev["version_id"],
            **ev,
        }
        primary_runs = ev["doe"]["runs"]

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.plan_csv:
        write_runs_csv(primary_runs, Path(args.plan_csv))

    if output_doc["mode"] == "multi_version":
        print(
            f"[DOE_OK] mode=multi_version | versions={len(output_doc['versions_evaluated'])} | "
            f"recommended={output_doc['recommended_version_id']}"
        )
        for row in output_doc["version_comparison"]:
            print(
                f"  {row['version_id']}: design={row['design_type']} units={row['total_units']} "
                f"cost={row['total_cost']} makespan={row['makespan_hours']}h "
                f"power={row['achieved_power']} feasible={row['overall_feasible']} violations={row['violation_count']}"
            )
    else:
        rs = output_doc["resources_and_schedule"]
        print(
            f"[DOE_OK] version={output_doc['version_id']} | design={output_doc['doe']['design_type']} | "
            f"units={rs['total_experimental_units']} | cost={rs['cost_breakdown']['total_cost']} {rs['currency']} | "
            f"makespan={rs['schedule'].get('critical_path_makespan_hours')}h | "
            f"power={output_doc['power_analysis'].get('achieved_power_at_planned_n')} | "
            f"feasible={output_doc['overall_feasible']} | violations={output_doc['violation_count']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
