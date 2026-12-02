#!/usr/bin/env python3
"""Script 3: Independent Zero-Trust Verification Gate for Cleaned Literature Data.

Independently audits /app/output artifacts (cleaned_dataset.csv, cleaned_dataset.json,
transformation_log.json, quarantined_records.json, result.json) against /input and
/app/work/extracted_records.json + /app/work/data_profile.json.

Verification Gates:
  1. Row/Record Accountability Conservation (input == retained + deduped + quarantined; disjoint UIDs)
  2. Provenance & Verbatim raw_value Preservation (locators exist in /input; raw_value intact)
  3. Independent Dimensional Unit Conversion Arithmetic Verification (re-checks scale, offset, affine error rule, and refusal of molar-mass/density conversions)
  4. Zero-Fabrication / Anti-Imputation Audit (missing sentinels must stay null; censored qualifiers preserved)
  5. Data Hygiene & Format Integrity (zero NaN/Inf, zero residual mojibake in std fields, valid rectangular CSV, finite numeric types)
  6. Deduplication & Context-Isolation Safety Audit (no cross-context merges; conflicts quarantined)
  7. Harbor result.json Contract Compliance (verbatim case_id, all output_contract fields, honest status/sources/uncertainty/change_records)

Exits 0 on PASS, 1 on FAIL.
"""

import argparse
import csv
import datetime
import json
import math
import os
import re
import sys

DEFAULT_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "resources",
    "unit_schema_rules.json",
)

# Independent constants & unit definitions (deliberately NOT imported from Script 2)
_IND_EV_J = 1.602176634e-19
_IND_NA = 6.02214076e23
_IND_CAL_J = 4.184
_IND_K_OFF = 273.15

_IND_PREFIXES = {
    "Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9,
    "M": 1e6, "k": 1e3, "h": 1e2, "da": 1e1,
    "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12,
    "f": 1e-15, "a": 1e-18,
}

# (scale_SI, 7D dim (M,L,T,I,Theta,N,J), tag, affine)
_IND_UNITS = {
    "1": (1.0, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "fraction": (1.0, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "unitless": (1.0, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "dimensionless": (1.0, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "pct": (1e-2, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "percent": (1e-2, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "‰": (1e-3, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "permille": (1e-3, (0, 0, 0, 0, 0, 0, 0), "ratio", None),
    "ppm": (1e-6, (0, 0, 0, 0, 0, 0, 0), "ppm_ratio", None),
    "ppb": (1e-9, (0, 0, 0, 0, 0, 0, 0), "ppm_ratio", None),
    "ppt": (1e-12, (0, 0, 0, 0, 0, 0, 0), "ppm_ratio", None),
    "wt%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "wt_frac", None),
    "wt.%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "wt_frac", None),
    "w/w%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "wt_frac", None),
    "vol%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "vol_frac", None),
    "v/v%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "vol_frac", None),
    "mol%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "mol_frac", None),
    "at%": (1e-2, (0, 0, 0, 0, 0, 0, 0), "mol_frac", None),
    "pH": (1.0, (0, 0, 0, 0, 0, 0, 0), "ph", None),
    "ph": (1.0, (0, 0, 0, 0, 0, 0, 0), "ph", None),
    "g": (1e-3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "kg": (1.0, (1, 0, 0, 0, 0, 0, 0), None, None),
    "t": (1e3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "tonne": (1e3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "lb": (0.45359237, (1, 0, 0, 0, 0, 0, 0), None, None),
    "oz": (0.028349523125, (1, 0, 0, 0, 0, 0, 0), None, None),
    "Da": (1.66053906660e-27, (1, 0, 0, 0, 0, 0, 0), None, None),
    "amu": (1.66053906660e-27, (1, 0, 0, 0, 0, 0, 0), None, None),
    "m": (1.0, (0, 1, 0, 0, 0, 0, 0), None, None),
    "angstrom": (1e-10, (0, 1, 0, 0, 0, 0, 0), None, None),
    "in": (0.0254, (0, 1, 0, 0, 0, 0, 0), None, None),
    "inch": (0.0254, (0, 1, 0, 0, 0, 0, 0), None, None),
    "ft": (0.3048, (0, 1, 0, 0, 0, 0, 0), None, None),
    "ha": (1e4, (0, 2, 0, 0, 0, 0, 0), None, None),
    "L": (1e-3, (0, 3, 0, 0, 0, 0, 0), None, None),
    "l": (1e-3, (0, 3, 0, 0, 0, 0, 0), None, None),
    "cc": (1e-6, (0, 3, 0, 0, 0, 0, 0), None, None),
    "s": (1.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "sec": (1.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "min": (60.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "h": (3600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "hr": (3600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "hrs": (3600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "hour": (3600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "hours": (3600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "d": (86400.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "day": (86400.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "days": (86400.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "wk": (604800.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "week": (604800.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "yr": (31557600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "year": (31557600.0, (0, 0, 1, 0, 0, 0, 0), None, None),
    "K": (1.0, (0, 0, 0, 0, 1, 0, 0), None, None),
    "degC": (1.0, (0, 0, 0, 0, 1, 0, 0), None, "C"),
    "degF": (5.0 / 9.0, (0, 0, 0, 0, 1, 0, 0), None, "F"),
    "mol": (1.0, (0, 0, 0, 0, 0, 1, 0), None, None),
    "M": (1e3, (0, -3, 0, 0, 0, 1, 0), None, None),
    "eq": (1.0, (0, 0, 0, 0, 0, 1, 0), None, None),
    "N": (1.0, (1, 1, -2, 0, 0, 0, 0), None, None),
    "dyn": (1e-5, (1, 1, -2, 0, 0, 0, 0), None, None),
    "J": (1.0, (1, 2, -2, 0, 0, 0, 0), None, None),
    "cal": (_IND_CAL_J, (1, 2, -2, 0, 0, 0, 0), None, None),
    "eV": (_IND_EV_J, (1, 2, -2, 0, 0, 0, 0), "eV_particle", None),
    "Wh": (3600.0, (1, 2, -2, 0, 0, 0, 0), None, None),
    "W": (1.0, (1, 2, -3, 0, 0, 0, 0), None, None),
    "Pa": (1.0, (1, -1, -2, 0, 0, 0, 0), None, None),
    "bar": (1e5, (1, -1, -2, 0, 0, 0, 0), None, None),
    "atm": (101325.0, (1, -1, -2, 0, 0, 0, 0), None, None),
    "Torr": (101325.0 / 760.0, (1, -1, -2, 0, 0, 0, 0), None, None),
    "torr": (101325.0 / 760.0, (1, -1, -2, 0, 0, 0, 0), None, None),
    "mmHg": (133.322387415, (1, -1, -2, 0, 0, 0, 0), None, None),
    "psi": (6894.757293168361, (1, -1, -2, 0, 0, 0, 0), None, None),
    "Hz": (1.0, (0, 0, -1, 0, 0, 0, 0), None, None),
    "rpm": (1.0 / 60.0, (0, 0, -1, 0, 0, 0, 0), None, None),
    "A": (1.0, (0, 0, 0, 1, 0, 0, 0), None, None),
    "V": (1.0, (1, 2, -3, -1, 0, 0, 0), None, None),
    "Ohm": (1.0, (1, 2, -3, -2, 0, 0, 0), None, None),
    "S": (1.0, (-1, -2, 3, 2, 0, 0, 0), None, None),
    "F": (1.0, (-1, -2, 4, 2, 0, 0, 0), None, None),
    "C": (1.0, (0, 0, 1, 1, 0, 0, 0), None, None),
    "Ah": (3600.0, (0, 0, 1, 1, 0, 0, 0), None, None),
    "T": (1.0, (1, 0, -2, -1, 0, 0, 0), None, None),
    "IU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:IU", None),
    "U": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:U", None),
    "CFU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:CFU", None),
    "a.u.": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:au", None),
    "au": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:au", None),
    "OD": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:OD", None),
    "RFU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:RFU", None),
}

_IND_PREFIXABLE = {
    "g", "m", "L", "l", "s", "K", "mol", "M", "N", "J", "cal", "eV", "Wh",
    "W", "Pa", "bar", "Hz", "A", "V", "Ohm", "S", "F", "C", "Ah", "T", "Da", "IU", "U",
}

_SUP_MAP = str.maketrans({
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁻": "-", "⁺": "+",
})

MOJIBAKE_TOKENS = [
    "Â±", "Â°", "Âµ", "Â·", "Î¼", "Ã—", "â€“", "â€”", "â‰¤", "â‰¥", "ï»¿",
]


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def load_json_strict(path):
    """Parse JSON while strictly rejecting NaN / Infinity / -Infinity constants."""
    def _reject_const(token):
        raise ValueError(f"Non-standard JSON constant detected: {token}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f, parse_constant=_reject_const)


def _ind_norm_unit(u_str, metric_hint=None):
    s = str(u_str or "").strip()
    if not s:
        return ""
    s = s.replace("℃", "degC").replace("°C", "degC").replace("ºC", "degC")
    s = s.replace("℉", "degF").replace("°F", "degF").replace("ºF", "degF")
    s = s.replace("° C", "degC").replace("° F", "degF")
    s = s.replace("μ", "u").replace("µ", "u").replace("Ω", "Ohm").replace("Ω", "Ohm")
    s = s.replace("Å", "angstrom").replace("Å", "angstrom").replace("mcg", "ug")
    s = s.replace("·", "*").replace("⋅", "*").replace("•", "*").replace("×", "*").replace("∕", "/")
    s = re.sub(r"\s+per\s+", "/", s, flags=re.I)
    s = re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+)", lambda m: "^" + m.group(1).translate(_SUP_MAP), s)
    mh = (metric_hint or "").lower()
    if s in ("C", "c") and any(k in mh for k in ("temp", "melt", "boil", "tg", "tm", "tb", "温度")):
        s = "degC"
    elif s == "F" and any(k in mh for k in ("temp", "melt", "boil", "温度")):
        s = "degF"
    return s.strip()


def _ind_resolve_atom(tok):
    if tok in _IND_UNITS:
        return _IND_UNITS[tok]
    lmap = {
        "degc": "degC", "degf": "degF", "ev": "eV", "kev": "keV", "mev": "meV",
        "ohm": "Ohm", "hz": "Hz", "khz": "kHz", "mhz": "MHz", "ghz": "GHz",
        "pa": "Pa", "kpa": "kPa", "mpa": "MPa", "gpa": "GPa", "ml": "mL", "ul": "uL",
        "nl": "nL", "pl": "pL", "dl": "dL", "kj": "kJ", "mj": "MJ", "kcal": "kcal",
        "mah": "mAh", "kwh": "kWh", "wt%": "wt%", "vol%": "vol%", "mol%": "mol%",
        "angstrom": "angstrom", "iu": "IU", "cfu": "CFU", "rpm": "rpm",
    }
    if tok.lower() in lmap:
        tok = lmap[tok.lower()]
        if tok in _IND_UNITS:
            return _IND_UNITS[tok]
    for plen in (2, 1):
        if len(tok) > plen:
            pref, base = tok[:plen], tok[plen:]
            if pref in _IND_PREFIXES and base in _IND_PREFIXABLE and base in _IND_UNITS:
                bsc, bdim, btag, _ = _IND_UNITS[base]
                return (_IND_PREFIXES[pref] * bsc, bdim, btag, None)
    return None


def ind_parse_unit(raw_u, metric_hint=None):
    norm = _ind_norm_unit(raw_u, metric_hint=metric_hint)
    if not norm:
        return None
    if norm in ("degC", "degF"):
        sc, dim, tag, aff = _IND_UNITS[norm]
        return {"scale": sc, "dim": dim, "tag": tag, "affine": aff, "norm": norm}
    tok_re = re.compile(r"\s*([()/*]|(?:[A-Za-z%‰\.]+(?:\^[+-]?\d+|(?<=[A-Za-z])[+-]?\d+)?))\s*")
    pos, toks = 0, []
    while pos < len(norm):
        m = tok_re.match(norm, pos)
        if not m:
            if norm[pos] == "1":
                toks.append("1")
                pos += 1
                continue
            return None
        toks.append(m.group(1))
        pos = m.end()
    if not toks:
        return None
    idx = [0]

    def comb(a, b, p=1):
        return {
            "scale": a["scale"] * (b["scale"] ** p),
            "dim": tuple(a["dim"][i] + b["dim"][i] * p for i in range(7)),
            "tag": a["tag"] or b["tag"],
            "affine": None,
        }

    def atom(tk):
        if tk == "1":
            return {"scale": 1.0, "dim": (0, 0, 0, 0, 0, 0, 0), "tag": None, "affine": None}
        m1 = re.match(r"^([A-Za-z%‰\.]+)\^([+-]?\d+)$", tk)
        if m1:
            b, e = m1.group(1), int(m1.group(2))
        else:
            m2 = re.match(r"^([A-Za-z]+)(-?\d+)$", tk)
            if m2 and tk not in _IND_UNITS:
                b, e = m2.group(1), int(m2.group(2))
            else:
                b, e = tk, 1
        r = _ind_resolve_atom(b)
        if r is None:
            return None
        sc, dim, tag, aff = r
        return {"scale": sc ** e, "dim": tuple(d * e for d in dim), "tag": tag, "affine": aff if e == 1 else None}

    def expr():
        acc, op = None, "*"
        while idx[0] < len(toks):
            tk = toks[idx[0]]
            if tk == ")":
                break
            if tk in ("*", "/"):
                op = tk
                idx[0] += 1
                continue
            if tk == "(":
                idx[0] += 1
                sub = expr()
                if sub is None or idx[0] >= len(toks) or toks[idx[0]] != ")":
                    return None
                idx[0] += 1
                it = sub
            else:
                it = atom(tk)
                if it is None:
                    return None
                idx[0] += 1
            if acc is None:
                acc = comb({"scale": 1.0, "dim": (0, 0, 0, 0, 0, 0, 0), "tag": None}, it, -1) if op == "/" else it
            else:
                acc = comb(acc, it, -1 if op == "/" else 1)
            op = "*"
        return acc

    res = expr()
    if res is None or idx[0] != len(toks):
        return None
    if res["dim"] == (0, 0, 0, 0, 0, 0, 0) and res["tag"] is None:
        if any(tk.rstrip("0123456789^-") in ("g", "kg", "mg", "ug", "ng", "pg") for tk in toks):
            res["tag"] = "wt_frac"
    res["norm"] = norm
    return res


def ind_verify_conversion(src_u, dst_u, metric_hint=None):
    """Independently compute (ok, scale, offset, reason)."""
    s = ind_parse_unit(src_u, metric_hint)
    d = ind_parse_unit(dst_u, metric_hint)
    if s is None or d is None:
        return False, None, None, "unrecognized_unit"
    if s["dim"] == (0, 0, 0, 0, 1, 0, 0) and d["dim"] == (0, 0, 0, 0, 1, 0, 0) and (s["affine"] or d["affine"]):
        s_sc, s_off = (1.0, _IND_K_OFF) if s["affine"] == "C" else ((5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0) if s["affine"] == "F" else (s["scale"], 0.0))
        d_sc, d_off = (1.0, _IND_K_OFF) if d["affine"] == "C" else ((5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0) if d["affine"] == "F" else (d["scale"], 0.0))
        return True, s_sc / d_sc, (s_off - d_off) / d_sc, None
    e_dim, emol_dim = (1, 2, -2, 0, 0, 0, 0), (1, 2, -2, 0, 0, -1, 0)
    if s["dim"] == e_dim and d["dim"] == emol_dim and s["tag"] == "eV_particle":
        return True, (s["scale"] * _IND_NA) / d["scale"], 0.0, None
    if s["dim"] == emol_dim and d["dim"] == e_dim and d["tag"] == "eV_particle":
        return True, s["scale"] / (d["scale"] * _IND_NA), 0.0, None
    if s["dim"] != d["dim"]:
        return False, None, None, f"dimension_mismatch:{s['dim']}_vs_{d['dim']}"
    st, dt = s["tag"], d["tag"]
    if st != dt:
        if {st, dt} <= {"ratio", "ppm_ratio", None}:
            pass
        elif st in ("wt_frac", "vol_frac", "mol_frac") and dt in ("ratio", None) and d["norm"] in ("%", "pct", "percent", "1", "fraction"):
            pass
        else:
            return False, None, None, f"basis_mismatch:{st}_vs_{dt}"
    return True, s["scale"] / d["scale"], 0.0, None


def extract_contract_fields(contract):
    fields = []
    if isinstance(contract, list):
        for it in contract:
            fields.append(str(it["name"]) if isinstance(it, dict) and "name" in it else str(it))
    elif isinstance(contract, dict):
        for k in ("required", "required_fields"):
            if isinstance(contract.get(k), list):
                fields.extend(str(x) for x in contract[k])
        if isinstance(contract.get("fields"), list):
            for x in contract["fields"]:
                fields.append(str(x["name"]) if isinstance(x, dict) and "name" in x else str(x))
        elif isinstance(contract.get("fields"), dict):
            fields.extend(str(k) for k in contract["fields"].keys())
        if isinstance(contract.get("properties"), dict):
            fields.extend(str(k) for k in contract["properties"].keys())
        if not fields:
            meta = {"format", "schema_version", "description", "notes", "files", "output_files", "required", "required_fields", "properties", "type"}
            for k in contract.keys():
                if k not in meta:
                    fields.append(str(k))
    return list(dict.fromkeys(fields))


def main():
    ap = argparse.ArgumentParser(description="Independent zero-trust verifier for cleaned literature data outputs.")
    ap.add_argument("--input-dir", required=True, help="Original /input directory")
    ap.add_argument("--work-dir", required=True, help="Work directory containing extracted_records.json and data_profile.json")
    ap.add_argument("--output-dir", required=True, help="Output directory containing cleaned_dataset.*, transformation_log.json, quarantined_records.json")
    ap.add_argument("--result-json", default=None, help="Path to result.json (defaults to <output-dir>/result.json)")
    ap.add_argument("--rules", default=DEFAULT_RULES_PATH, help="Path to unit_schema_rules.json")
    ap.add_argument("--report-out", default=None, help="Path to write verify_report.json (defaults to <work-dir>/verify_report.json)")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    args = ap.parse_args()

    result_json_path = args.result_json or os.path.join(args.output_dir, "result.json")
    report_out_path = args.report_out or os.path.join(args.work_dir, "verify_report.json")

    errors = []
    warnings = []
    checks = {}

    def fail(code, msg):
        errors.append({"code": code, "message": msg})

    def warn(code, msg):
        warnings.append({"code": code, "message": msg})

    rules = load_json_strict(args.rules) if os.path.isfile(args.rules) else {}
    sentinel_set = set()
    for items in rules.get("missing_sentinels", {}).values():
        for it in items:
            sentinel_set.add(str(it).strip().lower())

    # Load required input/work/output files strictly (catching NaN/Inf JSON tokens immediately)
    def req_load(path, label):
        if not os.path.isfile(path):
            fail("MISSING_ARTIFACT", f"Required file missing: {label} ({path})")
            return None
        try:
            return load_json_strict(path)
        except Exception as e:
            fail("INVALID_JSON", f"Failed strict JSON load for {label} ({path}): {e}")
            return None

    extracted = req_load(os.path.join(args.work_dir, "extracted_records.json"), "extracted_records.json")
    profile = req_load(os.path.join(args.work_dir, "data_profile.json"), "data_profile.json")
    cleaned_json = req_load(os.path.join(args.output_dir, "cleaned_dataset.json"), "cleaned_dataset.json")
    trans_log = req_load(os.path.join(args.output_dir, "transformation_log.json"), "transformation_log.json")
    quarantine = req_load(os.path.join(args.output_dir, "quarantined_records.json"), "quarantined_records.json")
    cleaned_csv_path = os.path.join(args.output_dir, "cleaned_dataset.csv")

    if not os.path.isfile(cleaned_csv_path):
        fail("MISSING_ARTIFACT", f"Required file missing: cleaned_dataset.csv ({cleaned_csv_path})")

    if any(x is None for x in (extracted, profile, cleaned_json, trans_log, quarantine)) or not os.path.isfile(cleaned_csv_path):
        report = {
            "status": "FAIL", "generated_at": utc_now_iso(),
            "error_count": len(errors), "warning_count": len(warnings),
            "errors": errors, "warnings": warnings, "checks": checks,
        }
        os.makedirs(os.path.dirname(os.path.abspath(report_out_path)), exist_ok=True)
        with open(report_out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(f"[VERIFY FAIL] errors={len(errors)} warnings={len(warnings)}")
        for e in errors:
            print(f"  ERROR [{e['code']}]: {e['message']}")
        sys.exit(1)

    # -----------------------------------------------------------------------
    # CHECK 1: Row/Record Accountability Conservation
    # -----------------------------------------------------------------------
    err_before = len(errors)
    input_recs = extracted.get("records", [])
    input_by_uid = {r["input_uid"]: r for r in input_recs}
    input_uids = set(input_by_uid.keys())

    if len(input_recs) != profile.get("total_input_rows"):
        fail("PROFILE_MISMATCH", f"extracted_records count ({len(input_recs)}) != data_profile total_input_rows ({profile.get('total_input_rows')})")

    retained_recs = cleaned_json.get("records", [])
    retained_uids = [r.get("input_uid") for r in retained_recs]
    if len(retained_uids) != len(set(retained_uids)):
        fail("DUPLICATE_RETAINED_UID", "cleaned_dataset.json contains duplicate input_uid entries")
    retained_uid_set = set(retained_uids)

    deduped_uids = []
    for mg in trans_log.get("merge_log", []):
        deduped_uids.extend(mg.get("absorbed_input_uids", []))
    if len(deduped_uids) != len(set(deduped_uids)):
        fail("DUPLICATE_DEDUPED_UID", "transformation_log.json merge_log lists an absorbed input_uid more than once")
    deduped_uid_set = set(deduped_uids)

    quarantined_recs = quarantine.get("quarantined_rows", [])
    quarantined_uids = [r.get("input_uid") for r in quarantined_recs]
    if len(quarantined_uids) != len(set(quarantined_uids)):
        fail("DUPLICATE_QUARANTINED_UID", "quarantined_records.json contains duplicate input_uid entries")
    quarantined_uid_set = set(quarantined_uids)

    # Disjointness & exact partition checks
    for name_a, set_a, name_b, set_b in (
        ("retained", retained_uid_set, "deduped", deduped_uid_set),
        ("retained", retained_uid_set, "quarantined", quarantined_uid_set),
        ("deduped", deduped_uid_set, "quarantined", quarantined_uid_set),
    ):
        overlap = set_a & set_b
        if overlap:
            fail("UID_PARTITION_OVERLAP", f"Overlap between {name_a} and {name_b} UIDs: {sorted(overlap)[:5]}")

    accounted = retained_uid_set | deduped_uid_set | quarantined_uid_set
    missing_uids = input_uids - accounted
    phantom_uids = accounted - input_uids
    if missing_uids:
        fail("SILENT_ROW_DROP", f"{len(missing_uids)} input row(s) silently dropped (not in retained, merge_log, or quarantine): {sorted(missing_uids)[:5]}")
    if phantom_uids:
        fail("PHANTOM_ROW_FABRICATED", f"{len(phantom_uids)} output UID(s) not present in input records: {sorted(phantom_uids)[:5]}")
    if len(input_uids) != len(retained_uid_set) + len(deduped_uid_set) + len(quarantined_uid_set):
        fail(
            "ACCOUNTABILITY_SUM_MISMATCH",
            f"input_rows({len(input_uids)}) != retained({len(retained_uid_set)}) + deduped({len(deduped_uid_set)}) + quarantined({len(quarantined_uid_set)})",
        )
    for label_a, obj_a in (("cleaned_dataset.json", cleaned_json), ("transformation_log.json", trans_log)):
        acct_a = obj_a.get("accountability", {})
        if isinstance(acct_a, dict) and acct_a:
            if (
                acct_a.get("input_rows") != len(input_uids)
                or acct_a.get("retained_rows") != len(retained_uid_set)
                or acct_a.get("logged_deduped_rows") != len(deduped_uid_set)
                or acct_a.get("logged_quarantined_rows") != len(quarantined_uid_set)
            ):
                fail("ACCOUNTABILITY_METADATA_DRIFT", f"{label_a} accountability block disagrees with actual verified UID counts")
    checks["row_accountability"] = {
        "pass": len(errors) == err_before,
        "input_rows": len(input_uids),
        "retained_rows": len(retained_uid_set),
        "logged_deduped_rows": len(deduped_uid_set),
        "logged_quarantined_rows": len(quarantined_uid_set),
    }

    # -----------------------------------------------------------------------
    # CHECK 2: Provenance & Verbatim raw_value Preservation
    # -----------------------------------------------------------------------
    err_before = len(errors)
    for r in retained_recs:
        uid = r.get("input_uid")
        src_rec = input_by_uid.get(uid)
        if not src_rec:
            fail("PROVENANCE_UNKNOWN_UID", f"Retained record has unknown input_uid: {uid}")
            continue
        if r.get("source_locator") != src_rec.get("source_locator"):
            fail("PROVENANCE_LOCATOR_MISMATCH", f"Record {uid} locator '{r.get('source_locator')}' != input locator '{src_rec.get('source_locator')}'")
        src_file = r.get("source_file", "")
        if src_file and src_file != "case.json":
            real_fp = os.path.join(args.input_dir, src_file.replace("/", os.sep))
            if not os.path.isfile(real_fp):
                fail("PROVENANCE_FILE_MISSING", f"Record {uid} cites non-existent input file '{src_file}'")
        if r.get("layout") == "long":
            if "raw_value" not in r:
                fail("RAW_VALUE_DROPPED", f"Retained record {uid} is missing required 'raw_value' field")
            else:
                raw_vals_in_row = set(str(v) for v in src_rec.get("raw_fields", {}).values())
                if str(r["raw_value"]) not in raw_vals_in_row:
                    fail("RAW_VALUE_ALTERED", f"Record {uid} raw_value {r['raw_value']!r} not found verbatim in input row cells")
        elif r.get("layout") == "wide":
            for mk, wm in r.get("wide_measurements", {}).items():
                if "raw_value" not in wm:
                    fail("RAW_VALUE_DROPPED", f"Wide record {uid} metric '{mk}' missing 'raw_value'")
                else:
                    raw_col = wm.get("raw_column")
                    if raw_col in src_rec.get("raw_fields", {}) and str(wm["raw_value"]) != str(src_rec["raw_fields"][raw_col]):
                        fail("RAW_VALUE_ALTERED", f"Wide record {uid} metric '{mk}' raw_value altered from input")

    for qr in quarantined_recs:
        uid = qr.get("input_uid")
        src_rec = input_by_uid.get(uid)
        if src_rec and qr.get("source_locator") != src_rec.get("source_locator"):
            fail("QUARANTINE_LOCATOR_MISMATCH", f"Quarantined record {uid} locator '{qr.get('source_locator')}' != input '{src_rec.get('source_locator')}'")

    checks["provenance_and_raw_preservation"] = {"pass": len(errors) == err_before}

    # -----------------------------------------------------------------------
    # CHECK 3: Independent Unit Conversion Arithmetic Verification
    # -----------------------------------------------------------------------
    err_before = len(errors)
    verified_conversions = 0
    for r in retained_recs:
        uid = r.get("input_uid")
        if r.get("layout") == "long":
            u_raw = r.get("unit_raw")
            u_std = r.get("unit_std")
            v_num = r.get("value_num")
            v_std = r.get("value_std")
            e_num = r.get("error_num")
            e_std = r.get("error_std")
            lo_num, hi_num = r.get("range_low"), r.get("range_high")
            lo_std, hi_std = r.get("range_low_std"), r.get("range_high_std")
            m_hint = r.get("metric_std") or r.get("metric_raw")

            if r.get("qc_status") == "UNCONVERTIBLE_UNIT":
                if v_std is not None:
                    fail("UNCONVERTIBLE_HAS_VALUE", f"Record {uid} marked UNCONVERTIBLE_UNIT yet value_std={v_std}")
                if not any("UNCONVERTIBLE_UNIT" in str(t) for t in r.get("uncertainty_tags", [])):
                    fail("MISSING_UNCONVERTIBLE_TAG", f"Record {uid} missing explicit [UNCONVERTIBLE_UNIT] tag")
                continue

            if u_raw and u_std and (v_std is not None or lo_std is not None):
                ok, exp_sc, exp_off, reason = ind_verify_conversion(u_raw, u_std, metric_hint=m_hint)
                if not ok:
                    fail("FORBIDDEN_UNCONVERTIBLE_COERCION", f"Record {uid} converted incompatible units '{u_raw}' -> '{u_std}' ({reason})")
                    continue
                verified_conversions += 1
                if v_num is not None and v_std is not None:
                    expected_v = v_num * exp_sc + exp_off
                    if not math.isclose(v_std, expected_v, rel_tol=1e-5, abs_tol=1e-8):
                        fail(
                            "UNIT_ARITHMETIC_ERROR",
                            f"Record {uid} ({u_raw}->{u_std}): value_std={v_std} != expected {expected_v:.12g} (from value_num={v_num})",
                        )
                if e_num is not None and e_std is not None:
                    # Independent check of physics rule: affine offset NEVER applies to error!
                    expected_e = abs(e_num * exp_sc)
                    if not math.isclose(e_std, expected_e, rel_tol=1e-5, abs_tol=1e-8):
                        fail(
                            "UNIT_ERROR_BAR_ARITHMETIC_ERROR",
                            f"Record {uid} ({u_raw}->{u_std}): error_std={e_std} != expected {expected_e:.12g} (offset must not apply to uncertainty)",
                        )
                if lo_num is not None and lo_std is not None:
                    exp_lo = lo_num * exp_sc + exp_off
                    if not math.isclose(lo_std, exp_lo, rel_tol=1e-5, abs_tol=1e-8):
                        fail("UNIT_RANGE_ARITHMETIC_ERROR", f"Record {uid}: range_low_std={lo_std} != expected {exp_lo:.12g}")
                if hi_num is not None and hi_std is not None:
                    exp_hi = hi_num * exp_sc + exp_off
                    if not math.isclose(hi_std, exp_hi, rel_tol=1e-5, abs_tol=1e-8):
                        fail("UNIT_RANGE_ARITHMETIC_ERROR", f"Record {uid}: range_high_std={hi_std} != expected {exp_hi:.12g}")
                logged_fac = r.get("conversion_factor")
                if logged_fac is not None and not math.isclose(logged_fac, exp_sc, rel_tol=1e-5, abs_tol=1e-9):
                    fail("LOGGED_FACTOR_MISMATCH", f"Record {uid}: logged conversion_factor={logged_fac} != expected {exp_sc:.12g}")
        elif r.get("layout") == "wide":
            for mk, wm in r.get("wide_measurements", {}).items():
                u_raw, u_std = wm.get("unit_raw"), wm.get("unit_std")
                v_num, v_std = wm.get("value_num"), wm.get("value_std")
                if u_raw and u_std and v_num is not None and v_std is not None:
                    ok, exp_sc, exp_off, reason = ind_verify_conversion(u_raw, u_std, metric_hint=mk)
                    if not ok:
                        fail("FORBIDDEN_UNCONVERTIBLE_COERCION", f"Wide record {uid} '{mk}' converted incompatible '{u_raw}'->'{u_std}' ({reason})")
                    else:
                        verified_conversions += 1
                        exp_v = v_num * exp_sc + exp_off
                        if not math.isclose(v_std, exp_v, rel_tol=1e-5, abs_tol=1e-8):
                            fail("UNIT_ARITHMETIC_ERROR", f"Wide record {uid} '{mk}': value_std={v_std} != expected {exp_v:.12g}")

    checks["independent_unit_arithmetic"] = {"pass": len(errors) == err_before, "verified_conversions": verified_conversions}

    # -----------------------------------------------------------------------
    # CHECK 4: Zero-Fabrication / Anti-Imputation Audit
    # -----------------------------------------------------------------------
    err_before = len(errors)
    for r in retained_recs:
        uid = r.get("input_uid")
        if r.get("layout") == "long":
            raw_s = str(r.get("raw_value", "")).strip()
            if raw_s.lower() in sentinel_set:
                if r.get("value_num") is not None or r.get("value_std") is not None or r.get("error_std") is not None:
                    fail(
                        "SILENT_IMPUTATION_DETECTED",
                        f"Record {uid} had missing sentinel raw_value={raw_s!r} but non-null numeric value_num={r.get('value_num')}, value_std={r.get('value_std')}",
                    )
            # Censored inequality operator preservation check
            if re.match(r"^\s*(?:<=|>=|≤|≥|<|>)", raw_s):
                qop = r.get("qualifier_op")
                if qop not in ("<", "<=", ">", ">="):
                    fail("CENSORED_QUALIFIER_DROPPED", f"Record {uid} raw_value={raw_s!r} lost inequality qualifier (got {qop!r})")
            # Range anti-midpoint-fabrication check
            if r.get("value_type") == "range" and (r.get("value_num") is not None or r.get("value_std") is not None):
                fail("RANGE_MIDPOINT_FABRICATED", f"Record {uid} range cell fabricated scalar value_std={r.get('value_std')}")
        elif r.get("layout") == "wide":
            for mk, wm in r.get("wide_measurements", {}).items():
                raw_s = str(wm.get("raw_value", "")).strip()
                if raw_s.lower() in sentinel_set:
                    if wm.get("value_num") is not None or wm.get("value_std") is not None:
                        fail("SILENT_IMPUTATION_DETECTED", f"Wide record {uid} '{mk}' imputed numeric value for missing sentinel {raw_s!r}")

    checks["anti_fabrication_and_imputation"] = {"pass": len(errors) == err_before}

    # -----------------------------------------------------------------------
    # CHECK 5: Data Hygiene, CSV Integrity & Non-Finite Guard
    # -----------------------------------------------------------------------
    err_before = len(errors)
    try:
        with open(cleaned_csv_path, "r", encoding="utf-8", newline="") as f:
            csv_rows = list(csv.reader(f))
        if not csv_rows:
            fail("EMPTY_CSV", "cleaned_dataset.csv has zero rows (missing header)")
        else:
            hdr = csv_rows[0]
            data_rows = csv_rows[1:]
            if len(data_rows) != len(retained_recs):
                fail("CSV_JSON_ROW_MISMATCH", f"cleaned_dataset.csv has {len(data_rows)} data rows vs {len(retained_recs)} in cleaned_dataset.json")
            if "source_locator" not in hdr:
                fail("CSV_MISSING_LOCATOR_COL", "cleaned_dataset.csv missing 'source_locator' column")
            if not ("raw_value" in hdr or any(c.endswith("__raw") for c in hdr)):
                fail("CSV_MISSING_RAW_COL", "cleaned_dataset.csv missing 'raw_value' (or '*__raw') provenance column")

            numeric_col_indices = [
                i for i, c in enumerate(hdr)
                if c in ("value_num", "error_num", "range_low", "range_high", "value_std", "error_std", "range_low_std", "range_high_std", "conversion_factor", "conversion_offset")
                or c.endswith("__value_std") or c.endswith("__error_std")
            ]
            std_text_indices = [
                i for i, c in enumerate(hdr)
                if c in ("entity_std", "metric_std", "unit_std", "doi") or c.endswith("__unit_std")
            ]
            raw_val_idx = hdr.index("raw_value") if "raw_value" in hdr else None
            val_std_idx = hdr.index("value_std") if "value_std" in hdr else None

            for r_no, row in enumerate(data_rows, start=2):
                if len(row) != len(hdr):
                    fail("CSV_RAGGED_ROW", f"cleaned_dataset.csv line {r_no} has {len(row)} columns, expected {len(hdr)}")
                    continue
                for ci in numeric_col_indices:
                    cell = row[ci].strip()
                    if not cell:
                        continue
                    if cell.lower() in ("nan", "inf", "-inf", "+inf", "infinity", "-infinity"):
                        fail("NON_FINITE_CSV_VALUE", f"cleaned_dataset.csv line {r_no} col '{hdr[ci]}' contains non-finite token '{cell}'")
                        continue
                    try:
                        fv = float(cell)
                        if math.isnan(fv) or math.isinf(fv):
                            fail("NON_FINITE_CSV_VALUE", f"cleaned_dataset.csv line {r_no} col '{hdr[ci]}' parsed as NaN/Inf")
                    except ValueError:
                        fail("NON_NUMERIC_IN_NUMERIC_COL", f"cleaned_dataset.csv line {r_no} col '{hdr[ci]}' has non-numeric value '{cell}'")
                if raw_val_idx is not None and val_std_idx is not None:
                    if row[raw_val_idx].strip().lower() in sentinel_set and row[val_std_idx].strip() != "":
                        fail("SILENT_IMPUTATION_IN_CSV", f"cleaned_dataset.csv line {r_no} has missing sentinel '{row[raw_val_idx]}' but non-empty value_std='{row[val_std_idx]}'")
                for ci in std_text_indices:
                    cell = row[ci]
                    if "\ufffd" in cell or any(tok in cell for tok in MOJIBAKE_TOKENS):
                        fail("RESIDUAL_MOJIBAKE", f"cleaned_dataset.csv line {r_no} col '{hdr[ci]}' has residual mojibake/U+FFFD: {cell!r}")
    except Exception as e:
        fail("CSV_READ_ERROR", f"Failed to parse cleaned_dataset.csv: {e}")

    checks["data_hygiene_and_csv_integrity"] = {"pass": len(errors) == err_before}

    # -----------------------------------------------------------------------
    # CHECK 6: Deduplication & Conflict Isolation Safety Audit
    # -----------------------------------------------------------------------
    err_before = len(errors)
    for mg in trans_log.get("merge_log", []):
        canon_uid = mg.get("canonical_input_uid")
        if canon_uid not in retained_uid_set:
            fail("MERGE_CANONICAL_MISSING", f"Merge group {mg.get('merge_group_id')} canonical UID '{canon_uid}' missing from retained_rows")
        for abs_uid in mg.get("absorbed_input_uids", []):
            if abs_uid not in input_uids:
                fail("MERGE_ABSORBED_UNKNOWN", f"Merge group {mg.get('merge_group_id')} absorbed unknown UID '{abs_uid}'")

    for cg in quarantine.get("conflict_groups", []):
        if cg.get("decision") != "DO_NOT_MERGE":
            fail("CONFLICT_WRONG_DECISION", f"Conflict group {cg.get('conflict_group_id')} must have decision 'DO_NOT_MERGE'")
        cg_uids = [r.get("input_uid") for r in cg.get("records", [])]
        if any(u in deduped_uid_set for u in cg_uids):
            fail("CONFLICT_SILENTLY_MERGED", f"Conflict group {cg.get('conflict_group_id')} had member(s) silently merged into deduped_uids")

    checks["dedup_and_conflict_safety"] = {"pass": len(errors) == err_before}

    # -----------------------------------------------------------------------
    # CHECK 7: Harbor result.json Contract Audit
    # -----------------------------------------------------------------------
    err_before = len(errors)
    case_json_path = os.path.join(args.input_dir, "case.json")
    expected_case_id = None
    required_contract_fields = []
    if os.path.isfile(case_json_path):
        try:
            cj = load_json_strict(case_json_path)
            expected_case_id = str(cj.get("case_id") or cj.get("id") or "")
            required_contract_fields = extract_contract_fields(cj.get("output_contract"))
        except Exception as e:
            warn("CASE_JSON_UNREADABLE", f"Could not read /input/case.json: {e}")

    if not os.path.isfile(result_json_path):
        fail("MISSING_RESULT_JSON", f"Harbor deliverable missing: {result_json_path}")
    else:
        try:
            res_obj = load_json_strict(result_json_path)
            if not isinstance(res_obj, dict):
                fail("INVALID_RESULT_JSON", "result.json top-level value must be a JSON object")
            else:
                if expected_case_id and str(res_obj.get("case_id", "")) != expected_case_id:
                    fail("CASE_ID_MISMATCH", f"result.json case_id={res_obj.get('case_id')!r} != /input/case.json case_id={expected_case_id!r}")
                for req_k in required_contract_fields:
                    if req_k not in res_obj:
                        fail("MISSING_CONTRACT_FIELD", f"result.json missing required output_contract field: '{req_k}'")
                for harbor_k in ("status", "sources", "uncertainty", "change_records"):
                    if harbor_k not in res_obj:
                        fail("MISSING_HARBOR_FIELD", f"result.json missing required Harbor honesty/provenance field: '{harbor_k}'")
                acct = res_obj.get("accountability")
                if isinstance(acct, dict):
                    if acct.get("input_rows") != len(input_uids) or acct.get("retained_rows") != len(retained_uid_set):
                        fail("RESULT_ACCOUNTABILITY_STALE", "result.json accountability counts do not match actual output files")
        except Exception as e:
            fail("INVALID_RESULT_JSON", f"result.json failed strict JSON parse: {e}")

    checks["harbor_result_contract"] = {"pass": len(errors) == err_before}

    # Final verdict
    passed = (len(errors) == 0) and (not args.strict or len(warnings) == 0)
    verdict = "PASS" if passed else "FAIL"
    report = {
        "status": verdict,
        "generated_at": utc_now_iso(),
        "case_id": expected_case_id or cleaned_json.get("case_id"),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }
    os.makedirs(os.path.dirname(os.path.abspath(report_out_path)), exist_ok=True)
    with open(report_out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print(
        f"[VERIFY {verdict}] case_id={report['case_id']} errors={len(errors)} warnings={len(warnings)} "
        f"input={len(input_uids)} retained={len(retained_uid_set)} deduped={len(deduped_uid_set)} "
        f"quarantined={len(quarantined_uid_set)} unit_checks={verified_conversions}"
    )
    for e in errors:
        print(f"  ERROR [{e['code']}]: {e['message']}")
    for w in warnings:
        print(f"  WARN [{w['code']}]: {w['message']}")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
