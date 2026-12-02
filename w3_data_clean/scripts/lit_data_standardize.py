#!/usr/bin/env python3
"""Script 2: Deterministic, Provenance-Preserving Literature Data Standardization Engine.

Reads /app/work/case_brief.json, /app/work/extracted_records.json, and /app/work/data_profile.json.
Performs rule-based, auditable cleaning and standardization:
  - Encoding/mojibake repair with raw_value preservation (R-ENC-002/003)
  - Field alignment & header-unit extraction + unmapped field ledger (R-FLD-001/002)
  - Missing sentinel normalization without imputation (R-MIS-001/002/003)
  - Locale-aware numeric & compound cell decomposition (R-NUM-001/002, R-CMP-001..004)
  - Controlled synonym/DOI/entity normalization (R-SYN-001)
  - Exact 7D dimensional & affine unit conversion with anti-fabrication refusal (R-UNIT-001..004)
  - Context-aware deduplication & same-context conflict quarantine (R-DEDUP-001..004)
  - Physical domain plausibility flagging without deletion (R-RNG-001)

Outputs under --output-dir:
  - cleaned_dataset.csv
  - cleaned_dataset.json
  - transformation_log.json
  - quarantined_records.json
  - cleaning_report.md
  - Optional --init-checkpoint <path>/result.json
"""

import argparse
import csv
import datetime
import json
import math
import os
import re
from collections import Counter, defaultdict

DEFAULT_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "resources",
    "unit_schema_rules.json",
)
DEFAULT_TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "resources",
    "cleaning_report_template.md",
)

# ---------------------------------------------------------------------------
# CODATA 2018 Exact Physical Constants & 7D SI Dimensional Unit Engine
# Dim tuple order: (M=kg, L=m, T=s, I=A, Theta=K, N=mol, J=cd)
# ---------------------------------------------------------------------------
EV_TO_J = 1.602176634e-19
NA_AVOGADRO = 6.02214076e23
EV_TO_KJ_PER_MOL = EV_TO_J * NA_AVOGADRO / 1000.0  # 96.48533212331002
CAL_TO_J = 4.184
KELVIN_OFFSET = 273.15

SI_PREFIXES = {
    "Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9,
    "M": 1e6, "k": 1e3, "h": 1e2, "da": 1e1,
    "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12,
    "f": 1e-15, "a": 1e-18,
}

# Exact unit table: token -> (scale_to_SI, dim_tuple, special_tag, affine_mode)
# affine_mode is None unless standalone absolute temperature ('C' or 'F')
EXACT_UNITS = {
    # Dimensionless & fractions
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
    "ph": (1.0, (0, 0, 0, 0, 0, 0, 0), "ph", None),
    "pH": (1.0, (0, 0, 0, 0, 0, 0, 0), "ph", None),
    # Mass (SI base: kg)
    "g": (1e-3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "kg": (1.0, (1, 0, 0, 0, 0, 0, 0), None, None),
    "t": (1e3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "tonne": (1e3, (1, 0, 0, 0, 0, 0, 0), None, None),
    "lb": (0.45359237, (1, 0, 0, 0, 0, 0, 0), None, None),
    "oz": (0.028349523125, (1, 0, 0, 0, 0, 0, 0), None, None),
    "Da": (1.66053906660e-27, (1, 0, 0, 0, 0, 0, 0), None, None),
    "amu": (1.66053906660e-27, (1, 0, 0, 0, 0, 0, 0), None, None),
    # Length (SI base: m)
    "m": (1.0, (0, 1, 0, 0, 0, 0, 0), None, None),
    "angstrom": (1e-10, (0, 1, 0, 0, 0, 0, 0), None, None),
    "in": (0.0254, (0, 1, 0, 0, 0, 0, 0), None, None),
    "inch": (0.0254, (0, 1, 0, 0, 0, 0, 0), None, None),
    "ft": (0.3048, (0, 1, 0, 0, 0, 0, 0), None, None),
    # Area & Volume
    "ha": (1e4, (0, 2, 0, 0, 0, 0, 0), None, None),
    "L": (1e-3, (0, 3, 0, 0, 0, 0, 0), None, None),
    "l": (1e-3, (0, 3, 0, 0, 0, 0, 0), None, None),
    "cc": (1e-6, (0, 3, 0, 0, 0, 0, 0), None, None),
    # Time (SI base: s)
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
    # Temperature (SI base: K)
    "K": (1.0, (0, 0, 0, 0, 1, 0, 0), None, None),
    "degC": (1.0, (0, 0, 0, 0, 1, 0, 0), None, "C"),
    "degF": (5.0 / 9.0, (0, 0, 0, 0, 1, 0, 0), None, "F"),
    # Amount & Molarity
    "mol": (1.0, (0, 0, 0, 0, 0, 1, 0), None, None),
    "M": (1e3, (0, -3, 0, 0, 0, 1, 0), None, None),  # 1 mol/L = 1000 mol/m^3
    "eq": (1.0, (0, 0, 0, 0, 0, 1, 0), None, None),
    # Force, Energy, Power, Pressure, Frequency
    "N": (1.0, (1, 1, -2, 0, 0, 0, 0), None, None),
    "dyn": (1e-5, (1, 1, -2, 0, 0, 0, 0), None, None),
    "J": (1.0, (1, 2, -2, 0, 0, 0, 0), None, None),
    "cal": (CAL_TO_J, (1, 2, -2, 0, 0, 0, 0), None, None),
    "eV": (EV_TO_J, (1, 2, -2, 0, 0, 0, 0), "eV_particle", None),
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
    # Electrical
    "A": (1.0, (0, 0, 0, 1, 0, 0, 0), None, None),
    "V": (1.0, (1, 2, -3, -1, 0, 0, 0), None, None),
    "Ohm": (1.0, (1, 2, -3, -2, 0, 0, 0), None, None),
    "S": (1.0, (-1, -2, 3, 2, 0, 0, 0), None, None),
    "F": (1.0, (-1, -2, 4, 2, 0, 0, 0), None, None),
    "C": (1.0, (0, 0, 1, 1, 0, 0, 0), None, None),
    "Ah": (3600.0, (0, 0, 1, 1, 0, 0, 0), None, None),
    "T": (1.0, (1, 0, -2, -1, 0, 0, 0), None, None),
    # Assay / non-SI biological / arbitrary units (convertible within own family only)
    "IU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:IU", None),
    "U": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:U", None),
    "CFU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:CFU", None),
    "a.u.": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:au", None),
    "au": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:au", None),
    "OD": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:OD", None),
    "RFU": (1.0, (0, 0, 0, 0, 0, 0, 0), "assay:RFU", None),
}

PREFIXABLE_BASES = {
    "g", "m", "L", "l", "s", "K", "mol", "M", "N", "J", "cal", "eV", "Wh",
    "W", "Pa", "bar", "Hz", "A", "V", "Ohm", "S", "F", "C", "Ah", "T", "Da", "IU", "U",
}

SUPERSCRIPT_MAP = str.maketrans({
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁻": "-", "⁺": "+",
})

MOJIBAKE_PATTERNS = [
    "Â±", "Â°", "Âµ", "Â·", "Â²", "Â³", "Â¹", "Î¼", "Î±", "Î²", "Î³",
    "Ã—", "Ã©", "Ã¨", "Ã¼", "Ã¶", "Ã¤", "â€“", "â€”", "â€œ", "â€\u009d", "âˆ\u2019",
    "â‰¤", "â‰¥", "â‰ˆ", "ï»¿",
]

DOI_EXTRACT_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.I)

NUM_TOKEN = r"[+-−–]?(?:\d+(?:[.,\s\u00a0\u2009\u202f]\d+)*|\.\d+)(?:(?:[eE][+-]?\d+)|(?:\s*[×xX*]\s*10\^?[+-−]?\d+))?"
PM_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*(?:±|\+/-|\+-)\s*({NUM_TOKEN})(?:\s*(.+))?$")
CI_IQR_RE = re.compile(
    rf"^\s*({NUM_TOKEN})\s*[\(\[]\s*((?:95%\s*)?CI|IQR|SD|SE)?\s*[:=]?\s*"
    rf"({NUM_TOKEN})(?:\s*(?:[-–—,~]|to)\s*({NUM_TOKEN}))?\s*[\)\]]\s*(.*)$",
    re.I,
)
INEQ_RE = re.compile(rf"^\s*(<=|>=|≤|≥|<|>|~|≈|ca\.|approx\.?)\s*({NUM_TOKEN})(?:\s*(.+))?$", re.I)
RANGE_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*(?:–|—|\s+to\s+|\s*-\s*)({NUM_TOKEN})(?:\s*(.+))?$", re.I)
PCT_RE = re.compile(rf"^\s*({NUM_TOKEN})\s*%$")
PLAIN_NUM_UNIT_RE = re.compile(rf"^\s*({NUM_TOKEN})(?:\s*([A-Za-z°℃℉μµΩ%‰ÅÅ].*))?$")


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def clean_float(x):
    """Eliminate IEEE-754 trailing artifacts while preserving 12 significant digits."""
    if x is None or not isinstance(x, (int, float)) or math.isnan(x) or math.isinf(x):
        return None
    if x == 0.0:
        return 0.0
    return float(f"{x:.12g}")


def normalize_key(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(s).strip().lower()).strip("_")


def repair_mojibake(s):
    """Attempt single-pass repair of UTF-8-as-Latin1/CP1252 mojibake."""
    if not isinstance(s, str) or not s:
        return s, False
    hits_before = sum(1 for p in MOJIBAKE_PATTERNS if p in s)
    if hits_before == 0:
        return s, False
    for enc in ("latin-1", "cp1252"):
        try:
            cand = s.encode(enc).decode("utf-8")
            hits_after = sum(1 for p in MOJIBAKE_PATTERNS if p in cand)
            if hits_after < hits_before and "\ufffd" not in cand:
                return cand, True
        except Exception:
            continue
    return s, False


def normalize_unit_string(u_str, metric_hint=None):
    """Normalize Unicode/ASCII unit typography before dimensional parsing."""
    s = str(u_str).strip()
    if not s:
        return ""
    s = s.replace("℃", "degC").replace("°C", "degC").replace("ºC", "degC")
    s = s.replace("℉", "degF").replace("°F", "degF").replace("ºF", "degF")
    s = s.replace("° C", "degC").replace("° F", "degF")
    s = s.replace("μ", "u").replace("µ", "u").replace("Ω", "Ohm").replace("Ω", "Ohm")
    s = s.replace("Å", "angstrom").replace("Å", "angstrom")
    s = s.replace("mcg", "ug")
    s = s.replace("·", "*").replace("⋅", "*").replace("•", "*").replace("×", "*").replace("∕", "/")
    s = re.sub(r"\s+per\s+", "/", s, flags=re.I)
    # Convert Unicode superscript runs into ^<exp>
    s = re.sub(
        r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+)",
        lambda m: "^" + m.group(1).translate(SUPERSCRIPT_MAP),
        s,
    )
    # Context disambiguation for bare 'C' (Celsius vs Coulomb)
    mh = (metric_hint or "").lower()
    if s == "C" and any(k in mh for k in ("temp", "melt", "boil", "tg", "tm", "tb", "温度")):
        s = "degC"
    elif s == "F" and any(k in mh for k in ("temp", "melt", "boil", "温度")):
        s = "degF"
    elif s == "c" and any(k in mh for k in ("temp", "温度")):
        s = "degC"
    return s.strip()


def _resolve_atom(tok):
    """Resolve a single unit token (possibly with SI prefix) -> (scale, dim, special_tag, affine_mode)."""
    if tok in EXACT_UNITS:
        return EXACT_UNITS[tok]
    # Case-insensitive fallback for select tokens (e.g. 'ev', 'pa', 'hz', 'khz', 'degc')
    low_map = {
        "degc": "degC", "degf": "degF", "ev": "eV", "kev": "keV", "mev": "meV",
        "ohm": "Ohm", "kohm": "kOhm", "mohm": "MOhm", "hz": "Hz", "khz": "kHz",
        "mhz": "MHz", "ghz": "GHz", "pa": "Pa", "kpa": "kPa", "mpa": "MPa", "gpa": "GPa",
        "ml": "mL", "ul": "uL", "nl": "nL", "pl": "pL", "dl": "dL",
        "kj": "kJ", "mj": "MJ", "kcal": "kcal", "mah": "mAh", "kwh": "kWh",
        "wt%": "wt%", "vol%": "vol%", "mol%": "mol%", "angstrom": "angstrom",
        "iu": "IU", "cfu": "CFU", "rpm": "rpm",
    }
    if tok.lower() in low_map:
        tok = low_map[tok.lower()]
        if tok in EXACT_UNITS:
            return EXACT_UNITS[tok]

    # Try 2-char prefix 'da' then 1-char SI prefixes
    for plen in (2, 1):
        if len(tok) > plen:
            pref = tok[:plen]
            base = tok[plen:]
            if pref in SI_PREFIXES and base in PREFIXABLE_BASES and base in EXACT_UNITS:
                b_scale, b_dim, b_tag, _ = EXACT_UNITS[base]
                return (SI_PREFIXES[pref] * b_scale, b_dim, b_tag, None)
    return None


def parse_unit_expression(raw_u, metric_hint=None):
    """Parse composite unit string into {scale, dim, special_tag, affine_mode, normalized}.

    Supports: 'mg/L', 'ug/mL', 'kJ mol^-1', 'W/(m*K)', 'mA cm-2', 'g/cm^3', '°C', 'K', 'eV', etc.
    Returns None if any token cannot be resolved.
    """
    norm = normalize_unit_string(raw_u, metric_hint=metric_hint)
    if not norm:
        return None
    if norm in ("degC", "degF"):
        sc, dim, tag, aff = EXACT_UNITS[norm]
        return {"scale": sc, "dim": dim, "special_tag": tag, "affine_mode": aff, "normalized": norm}

    # Tokenize parentheses, '/', '*', '^', and unit atoms (supporting trailing exponents like cm2, s-1, cm^-2)
    token_re = re.compile(r"\s*([()/*]|(?:[A-Za-z%‰\.]+(?:\^[+-]?\d+|(?<=[A-Za-z])[+-]?\d+)?))\s*")
    pos = 0
    tokens = []
    while pos < len(norm):
        m = token_re.match(norm, pos)
        if not m:
            # Handle plain '1' in expressions like '1/s'
            if norm[pos] == "1":
                tokens.append("1")
                pos += 1
                continue
            return None
        tok = m.group(1)
        if tok:
            tokens.append(tok)
        pos = m.end()
    if not tokens:
        return None

    # Recursive descent over expressions with '*', '/', implicit space-multiplication, parentheses
    idx = [0]

    def combine(a, b, power_b=1):
        sc = a["scale"] * (b["scale"] ** power_b)
        dim = tuple(a["dim"][i] + b["dim"][i] * power_b for i in range(7))
        tag = a["special_tag"] or b["special_tag"]
        if a["special_tag"] and b["special_tag"] and a["special_tag"] != b["special_tag"]:
            tag = f"{a['special_tag']}:{b['special_tag']}"
        return {"scale": sc, "dim": dim, "special_tag": tag, "affine_mode": None}

    def parse_atom_with_exp(tok):
        if tok == "1":
            return {"scale": 1.0, "dim": (0, 0, 0, 0, 0, 0, 0), "special_tag": None, "affine_mode": None}
        # Split base and exponent: e.g. 'cm^-2', 's-1', 'cm2', 'm^3'
        m_exp = re.match(r"^([A-Za-z%‰\.]+)\^([+-]?\d+)$", tok)
        if m_exp:
            base_tok, exp = m_exp.group(1), int(m_exp.group(2))
        else:
            m_imp = re.match(r"^([A-Za-z]+)(-?\d+)$", tok)
            if m_imp and tok not in EXACT_UNITS:
                base_tok, exp = m_imp.group(1), int(m_imp.group(2))
            else:
                base_tok, exp = tok, 1
        resolved = _resolve_atom(base_tok)
        if resolved is None:
            return None
        sc, dim, tag, aff = resolved
        # Inside composite units, affine temperature offset is never applied
        return {
            "scale": sc ** exp,
            "dim": tuple(d * exp for d in dim),
            "special_tag": tag,
            "affine_mode": aff if exp == 1 else None,
        }

    def parse_expr():
        acc = None
        pending_op = "*"
        while idx[0] < len(tokens):
            tk = tokens[idx[0]]
            if tk == ")":
                break
            if tk in ("*", "/"):
                pending_op = tk
                idx[0] += 1
                continue
            if tk == "(":
                idx[0] += 1
                sub = parse_expr()
                if sub is None or idx[0] >= len(tokens) or tokens[idx[0]] != ")":
                    return None
                idx[0] += 1
                item = sub
            else:
                item = parse_atom_with_exp(tk)
                if item is None:
                    return None
                idx[0] += 1
            if acc is None:
                if pending_op == "/":
                    acc = combine({"scale": 1.0, "dim": (0, 0, 0, 0, 0, 0, 0), "special_tag": None}, item, -1)
                else:
                    acc = item
            else:
                acc = combine(acc, item, -1 if pending_op == "/" else 1)
            pending_op = "*"
        return acc

    res = parse_expr()
    if res is None or idx[0] != len(tokens):
        return None
    # Detect mass-fraction ratios (e.g. mg/kg, g/kg, ug/kg, ng/g) with dim 0 coming from mass/mass
    if res["dim"] == (0, 0, 0, 0, 0, 0, 0) and res["special_tag"] is None:
        if any(tok.rstrip("0123456789^-") in ("g", "kg", "mg", "ug", "ng", "pg") for tok in tokens):
            res["special_tag"] = "wt_frac"
    res["normalized"] = norm
    return res


def convert_unit(src_unit_raw, dst_unit_raw, metric_hint=None):
    """Determine exact conversion (scale, offset, formula, rule_id) or refusal reason.

    Returns dict:
      - ok: bool
      - scale: float (multiply value by scale, then add offset)
      - offset: float (additive offset AFTER scaling: y = x * scale + offset)
      - is_affine: bool (True for °C/°F <-> K; errors use scale ONLY!)
      - formula: str
      - rule_id: str
      - refusal_reason: str or None
      - uncertainty_tag: str or None
    """
    src = parse_unit_expression(src_unit_raw, metric_hint=metric_hint)
    dst = parse_unit_expression(dst_unit_raw, metric_hint=metric_hint)
    if src is None:
        return {
            "ok": False, "rule_id": "R-UNIT-004",
            "refusal_reason": f"unknown_source_unit:{src_unit_raw}",
            "uncertainty_tag": f"[UNCONVERTIBLE_UNIT: unknown_unit '{src_unit_raw}']",
            "formula": None, "scale": None, "offset": None, "is_affine": False,
        }
    if dst is None:
        return {
            "ok": False, "rule_id": "R-UNIT-004",
            "refusal_reason": f"unknown_target_unit:{dst_unit_raw}",
            "uncertainty_tag": f"[UNCONVERTIBLE_UNIT: unknown_target_unit '{dst_unit_raw}']",
            "formula": None, "scale": None, "offset": None, "is_affine": False,
        }

    # Handle standalone affine temperature conversions
    if src["dim"] == (0, 0, 0, 0, 1, 0, 0) and dst["dim"] == (0, 0, 0, 0, 1, 0, 0):
        s_aff = src.get("affine_mode")
        d_aff = dst.get("affine_mode")
        if s_aff or d_aff:
            # Convert src -> K: T_K = x * s_scale + s_off
            if s_aff == "C":
                s_sc, s_off = 1.0, KELVIN_OFFSET
            elif s_aff == "F":
                s_sc, s_off = 5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0
            else:
                s_sc, s_off = src["scale"], 0.0
            # Convert K -> dst: T_dst = (T_K - d_off) / d_sc
            if d_aff == "C":
                d_sc, d_off = 1.0, KELVIN_OFFSET
            elif d_aff == "F":
                d_sc, d_off = 5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0
            else:
                d_sc, d_off = dst["scale"], 0.0
            scale = s_sc / d_sc
            offset = (s_off - d_off) / d_sc
            if s_aff == "C" and d_aff is None and dst["normalized"] == "K":
                formula = "val_K = val_C + 273.15 (errors scaled by 1.0 without offset)"
            elif s_aff is None and src["normalized"] == "K" and d_aff == "C":
                formula = "val_C = val_K - 273.15 (errors scaled by 1.0 without offset)"
            elif s_aff == "F" and d_aff is None and dst["normalized"] == "K":
                formula = "val_K = (val_F - 32) * 5/9 + 273.15 (errors scaled by 5/9)"
            elif s_aff == "F" and d_aff == "C":
                formula = "val_C = (val_F - 32) * 5/9 (errors scaled by 5/9)"
            else:
                formula = f"y = x * {clean_float(scale)} + ({clean_float(offset)})"
            return {
                "ok": True, "scale": scale, "offset": offset, "is_affine": (abs(offset) > 1e-12),
                "formula": formula, "rule_id": "R-UNIT-001", "refusal_reason": None, "uncertainty_tag": None,
            }

    # Special universal CODATA particle-to-mole conversion: eV <-> J/mol (kJ/mol, kcal/mol)
    e_dim = (1, 2, -2, 0, 0, 0, 0)
    emol_dim = (1, 2, -2, 0, 0, -1, 0)
    if src["dim"] == e_dim and dst["dim"] == emol_dim and src.get("special_tag") == "eV_particle":
        scale = (src["scale"] * NA_AVOGADRO) / dst["scale"]
        return {
            "ok": True, "scale": scale, "offset": 0.0, "is_affine": False,
            "formula": f"y = x * {clean_float(scale)} (via CODATA 2018 e*N_A = 96.4853321233 kJ/mol per eV)",
            "rule_id": "R-UNIT-001", "refusal_reason": None, "uncertainty_tag": None,
        }
    if src["dim"] == emol_dim and dst["dim"] == e_dim and dst.get("special_tag") == "eV_particle":
        scale = src["scale"] / (dst["scale"] * NA_AVOGADRO)
        return {
            "ok": True, "scale": scale, "offset": 0.0, "is_affine": False,
            "formula": f"y = x * {clean_float(scale)} (via CODATA 2018 1 eV = 96.4853321233 kJ/mol)",
            "rule_id": "R-UNIT-001", "refusal_reason": None, "uncertainty_tag": None,
        }

    # Check exact dimensional compatibility
    diff = tuple(dst["dim"][i] - src["dim"][i] for i in range(7))
    if diff != (0, 0, 0, 0, 0, 0, 0):
        # Diagnose exact missing physical constant!
        if diff in ((1, 0, 0, 0, 0, -1, 0), (-1, 0, 0, 0, 0, 1, 0)):
            reason = "requires_molar_mass"
        elif diff in ((1, -3, 0, 0, 0, 0, 0), (-1, 3, 0, 0, 0, 0, 0)):
            if src.get("special_tag") == "ppm_ratio" or dst.get("special_tag") == "ppm_ratio":
                reason = "requires_matrix_density_or_gas_law"
            else:
                reason = "requires_density"
        else:
            reason = f"incompatible_dimensions:{src['dim']}_to_{dst['dim']}"
        return {
            "ok": False, "rule_id": "R-UNIT-003",
            "refusal_reason": reason,
            "uncertainty_tag": f"[UNCONVERTIBLE_UNIT: {reason}]",
            "formula": None, "scale": None, "offset": None, "is_affine": False,
        }

    # Same 7D dimension: verify special_tag compatibility (wt% vs vol% vs mol%, assay units)
    st, dt = src.get("special_tag"), dst.get("special_tag")
    if st != dt:
        # Allow pure ratio ('ratio' / 'ppm_ratio') interconversion (e.g. % <-> fraction <-> ppm <-> ppb)
        ratio_like = {"ratio", "ppm_ratio", None}
        if st in ratio_like and dt in ratio_like:
            pass
        elif (st == "wt_frac" and dt in ("wt_frac",)) or (dt == "wt_frac" and st == "wt_frac"):
            pass
        elif {st, dt} == {"wt_frac", "vol_frac"}:
            return {
                "ok": False, "rule_id": "R-UNIT-003", "refusal_reason": "requires_density",
                "uncertainty_tag": "[UNCONVERTIBLE_UNIT: requires_density]",
                "formula": None, "scale": None, "offset": None, "is_affine": False,
            }
        elif {st, dt} in ({"wt_frac", "mol_frac"}, {"vol_frac", "mol_frac"}):
            return {
                "ok": False, "rule_id": "R-UNIT-003", "refusal_reason": "requires_molar_mass",
                "uncertainty_tag": "[UNCONVERTIBLE_UNIT: requires_molar_mass]",
                "formula": None, "scale": None, "offset": None, "is_affine": False,
            }
        elif (st and st.startswith("assay:")) or (dt and dt.startswith("assay:")):
            return {
                "ok": False, "rule_id": "R-UNIT-003", "refusal_reason": "requires_assay_specific_factor",
                "uncertainty_tag": "[UNCONVERTIBLE_UNIT: requires_assay_specific_factor]",
                "formula": None, "scale": None, "offset": None, "is_affine": False,
            }
        elif st in ("wt_frac", "vol_frac", "mol_frac") and dt in ("ratio", None):
            # Allow wt% -> fraction ONLY if target is explicitly wt_frac or same basis; refuse cross-basis
            if dt == "ratio" and dst["normalized"] in ("%", "pct", "percent", "1", "fraction"):
                pass
            else:
                return {
                    "ok": False, "rule_id": "R-UNIT-003", "refusal_reason": f"incompatible_basis:{st}_to_{dt}",
                    "uncertainty_tag": f"[UNCONVERTIBLE_UNIT: incompatible_basis_{st}_to_{dt}]",
                    "formula": None, "scale": None, "offset": None, "is_affine": False,
                }
        elif st == "ph" or dt == "ph":
            return {
                "ok": False, "rule_id": "R-UNIT-003", "refusal_reason": "incompatible_ph_scale",
                "uncertainty_tag": "[UNCONVERTIBLE_UNIT: incompatible_ph_scale]",
                "formula": None, "scale": None, "offset": None, "is_affine": False,
            }

    scale = src["scale"] / dst["scale"]
    formula = f"y = x * {clean_float(scale)} ({src['normalized']} -> {dst['normalized']})"
    return {
        "ok": True, "scale": scale, "offset": 0.0, "is_affine": False,
        "formula": formula, "rule_id": "R-UNIT-001", "refusal_reason": None, "uncertainty_tag": None,
    }


def parse_locale_number(num_str, locale="auto", col_inferred_locale="neutral"):
    """Parse numeric token respecting US/EU decimal & thousands conventions and scientific notation.

    Returns (float_val_or_None, rule_id_or_None, note_or_None).
    """
    if num_str is None:
        return None, None, "empty"
    s = str(num_str).strip()
    if not s:
        return None, None, "empty"

    # Normalize Unicode minus & spaces
    rule_used = None
    if "−" in s or "–" in s:
        s = s.replace("−", "-").replace("–", "-")
        rule_used = "R-NUM-001"

    # Normalize scientific notation like '1.2 × 10^-4' or '1,2 x 10-4'
    sci_m = re.match(r"^(.+?)\s*[×xX*]\s*10\^?([+-]?\d+)$", s)
    if sci_m:
        mant, exp = sci_m.group(1).strip(), sci_m.group(2).strip()
        s = f"{mant}e{exp}"
        rule_used = "R-NUM-001"

    # Remove space/NBSP thousands separators inside numbers
    if re.search(r"[\s\u00a0\u2009\u202f]", s):
        s = re.sub(r"[\s\u00a0\u2009\u202f]+", "", s)
        rule_used = "R-NUM-001"

    # Split exponent if present so comma/dot logic operates on mantissa only
    exp_part = ""
    if "e" in s.lower():
        parts = re.split(r"[eE]", s, maxsplit=1)
        mant_s, exp_part = parts[0], "e" + parts[1]
    else:
        mant_s = s

    eff_locale = locale if locale in ("us", "eu") else (col_inferred_locale if col_inferred_locale in ("us", "eu") else "auto")

    if "," in mant_s and "." in mant_s:
        if mant_s.rfind(",") > mant_s.rfind("."):
            # EU: 1.234,56
            mant_s = mant_s.replace(".", "").replace(",", ".")
            rule_used = "R-NUM-002"
        else:
            # US: 1,234.56
            mant_s = mant_s.replace(",", "")
            rule_used = "R-NUM-001"
    elif "," in mant_s:
        if mant_s.count(",") > 1:
            if re.match(r"^[+-]?\d{1,3}(?:,\d{3})+$", mant_s):
                mant_s = mant_s.replace(",", "")
                rule_used = "R-NUM-001"
            else:
                return None, None, "malformed_multiple_commas"
        else:
            left, right = mant_s.split(",", 1)
            if eff_locale == "eu":
                mant_s = f"{left}.{right}"
                rule_used = "R-NUM-002"
            elif eff_locale == "us":
                if len(right) == 3 and left.lstrip("+-").isdigit() and not left.lstrip("+-").startswith("0"):
                    mant_s = f"{left}{right}"
                    rule_used = "R-NUM-001"
                else:
                    # Non-3-digit after comma cannot be US thousands -> EU decimal
                    mant_s = f"{left}.{right}"
                    rule_used = "R-NUM-002"
            else:
                # Auto: 0,125 or non-3-digit after comma is EU decimal; 1,234 defaults to US thousands
                if len(right) != 3 or left.lstrip("+-") == "0":
                    mant_s = f"{left}.{right}"
                    rule_used = "R-NUM-002"
                else:
                    mant_s = f"{left}{right}"
                    rule_used = "R-NUM-001"
    elif "." in mant_s and mant_s.count(".") > 1:
        if re.match(r"^[+-]?\d{1,3}(?:\.\d{3})+$", mant_s):
            mant_s = mant_s.replace(".", "")
            rule_used = "R-NUM-002"
        else:
            return None, None, "malformed_multiple_dots"

    try:
        val = float(mant_s + exp_part)
        if math.isnan(val) or math.isinf(val):
            return None, None, "non_finite_number"
        return clean_float(val), rule_used, None
    except ValueError:
        return None, None, "float_parse_failed"


def build_sentinel_lookup(rules):
    lookup = {}
    for reason, items in rules.get("missing_sentinels", {}).items():
        for it in items:
            lookup[str(it).strip().lower()] = reason
    return lookup


def decompose_measurement_cell(raw_val, sentinel_lookup, locale="auto", col_inferred_locale="neutral"):
    """Decompose a raw measurement cell into typed structured components without fabricating values."""
    s = str(raw_val).strip()
    low = s.lower()
    if low in sentinel_lookup:
        reason = sentinel_lookup[low]
        tag_map = {
            "not_reported": "[NOT_REPORTED]",
            "below_detection_limit": "[BELOW_DETECTION_LIMIT]",
            "not_applicable": "[NOT_APPLICABLE]",
            "unreadable_or_error": "[UNREADABLE]",
        }
        rule_map = {
            "not_reported": "R-MIS-001",
            "below_detection_limit": "R-MIS-002",
            "not_applicable": "R-MIS-003",
            "unreadable_or_error": "R-MIS-003",
        }
        return {
            "value_type": "missing",
            "missing_reason": reason,
            "qualifier_op": None,
            "value_num": None,
            "error_num": None,
            "error_type": None,
            "range_low": None,
            "range_high": None,
            "embedded_unit": None,
            "rules": [rule_map[reason]],
            "uncertainty_tags": [tag_map[reason]],
        }

    # Check non-finite text literals explicitly
    if low in ("inf", "+inf", "-inf", "infinity", "-infinity"):
        return {
            "value_type": "unparseable",
            "missing_reason": "unreadable_or_error",
            "qualifier_op": None,
            "value_num": None,
            "error_num": None,
            "error_type": None,
            "range_low": None,
            "range_high": None,
            "embedded_unit": None,
            "rules": ["R-MIS-003"],
            "uncertainty_tags": ["[UNREADABLE: non_finite_literal]"],
        }

    # 1. mean ± sd / +/-
    m = PM_RE.match(s)
    if m:
        v, r1, e1 = parse_locale_number(m.group(1), locale, col_inferred_locale)
        err, r2, e2 = parse_locale_number(m.group(2), locale, col_inferred_locale)
        if v is not None and err is not None:
            rules = [r for r in (r1, r2, "R-CMP-001") if r]
            return {
                "value_type": "mean_pm_error",
                "missing_reason": None,
                "qualifier_op": "=",
                "value_num": v,
                "error_num": abs(err),
                "error_type": "pm_sd_or_se",
                "range_low": None,
                "range_high": None,
                "embedded_unit": (m.group(3) or "").strip() or None,
                "rules": rules,
                "uncertainty_tags": [],
            }

    # 2. value (95% CI: low-high) / value [low, high] / value (IQR: q)
    m = CI_IQR_RE.match(s)
    if m:
        v, r1, _ = parse_locale_number(m.group(1), locale, col_inferred_locale)
        lbl = (m.group(2) or "").strip().upper()
        n1, r2, _ = parse_locale_number(m.group(3), locale, col_inferred_locale)
        n2, r3, _ = parse_locale_number(m.group(4), locale, col_inferred_locale) if m.group(4) else (None, None, None)
        if v is not None and n1 is not None:
            rules = [r for r in (r1, r2, r3, "R-CMP-002") if r]
            if n2 is not None:
                etype = lbl if lbl else "parenthetical_interval"
                return {
                    "value_type": "ci_or_iqr",
                    "missing_reason": None,
                    "qualifier_op": "=",
                    "value_num": v,
                    "error_num": None,
                    "error_type": etype,
                    "range_low": n1,
                    "range_high": n2,
                    "embedded_unit": (m.group(5) or "").strip() or None,
                    "rules": rules,
                    "uncertainty_tags": [],
                }
            else:
                etype = lbl if lbl else "parenthetical_spread"
                return {
                    "value_type": "ci_or_iqr",
                    "missing_reason": None,
                    "qualifier_op": "=",
                    "value_num": v,
                    "error_num": abs(n1),
                    "error_type": etype,
                    "range_low": None,
                    "range_high": None,
                    "embedded_unit": (m.group(5) or "").strip() or None,
                    "rules": rules,
                    "uncertainty_tags": [],
                }

    # 3. Censored inequality (<0.05, <=0.1, >100, ~25)
    m = INEQ_RE.match(s)
    if m:
        op_raw = m.group(1).strip().lower()
        op_map = {"≤": "<=", "≥": ">=", "≈": "~", "ca.": "~", "approx": "~", "approx.": "~"}
        op = op_map.get(op_raw, op_raw)
        v, r1, _ = parse_locale_number(m.group(2), locale, col_inferred_locale)
        if v is not None:
            rules = [r for r in (r1, "R-CMP-003") if r]
            return {
                "value_type": "censored",
                "missing_reason": None,
                "qualifier_op": op,
                "value_num": v,
                "error_num": None,
                "error_type": None,
                "range_low": None,
                "range_high": None,
                "embedded_unit": (m.group(3) or "").strip() or None,
                "rules": rules,
                "uncertainty_tags": [],
            }

    # 4. Percentage (85.2%)
    m = PCT_RE.match(s)
    if m:
        v, r1, _ = parse_locale_number(m.group(1), locale, col_inferred_locale)
        if v is not None:
            return {
                "value_type": "scalar",
                "missing_reason": None,
                "qualifier_op": "=",
                "value_num": v,
                "error_num": None,
                "error_type": None,
                "range_low": None,
                "range_high": None,
                "embedded_unit": "%",
                "rules": [r for r in (r1,) if r],
                "uncertainty_tags": [],
            }

    # 5. Range (10-20, 10–20 mg/L, 1.5 to 2.5 eV) - checked carefully so single negative numbers aren't split
    # Only match range if not a simple single number
    plain_only = re.match(rf"^\s*({NUM_TOKEN})\s*$", s)
    if plain_only:
        v, r1, _ = parse_locale_number(plain_only.group(1), locale, col_inferred_locale)
        if v is not None:
            return {
                "value_type": "scalar",
                "missing_reason": None,
                "qualifier_op": "=",
                "value_num": v,
                "error_num": None,
                "error_type": None,
                "range_low": None,
                "range_high": None,
                "embedded_unit": None,
                "rules": [r for r in (r1,) if r],
                "uncertainty_tags": [],
            }

    m = RANGE_RE.match(s)
    if m:
        lo, r1, _ = parse_locale_number(m.group(1), locale, col_inferred_locale)
        hi, r2, _ = parse_locale_number(m.group(2), locale, col_inferred_locale)
        if lo is not None and hi is not None:
            rules = [r for r in (r1, r2, "R-CMP-004") if r]
            return {
                "value_type": "range",
                "missing_reason": None,
                "qualifier_op": "range",
                "value_num": None,  # Anti-fabrication: never invent midpoint as measured value
                "error_num": None,
                "error_type": None,
                "range_low": lo,
                "range_high": hi,
                "embedded_unit": (m.group(3) or "").strip() or None,
                "rules": rules,
                "uncertainty_tags": [],
            }

    # 6. Plain number with embedded unit (25 °C, 12.5 mg/L, 1.2e-4 s)
    m = PLAIN_NUM_UNIT_RE.match(s)
    if m:
        v, r1, _ = parse_locale_number(m.group(1), locale, col_inferred_locale)
        unit_tail = (m.group(2) or "").strip() or None
        if v is not None:
            # Verify tail doesn't look like multi-word conflicting prose like "or 15.2"
            if unit_tail and re.match(r"^(?:or|and|vs\.?|to)\s+\d", unit_tail, re.I):
                return {
                    "value_type": "unparseable",
                    "missing_reason": None,
                    "qualifier_op": None,
                    "value_num": None,
                    "error_num": None,
                    "error_type": None,
                    "range_low": None,
                    "range_high": None,
                    "embedded_unit": None,
                    "rules": [],
                    "uncertainty_tags": ["[AMBIGUOUS_VALUE]"],
                }
            return {
                "value_type": "scalar",
                "missing_reason": None,
                "qualifier_op": "=",
                "value_num": v,
                "error_num": None,
                "error_type": None,
                "range_low": None,
                "range_high": None,
                "embedded_unit": unit_tail,
                "rules": [r for r in (r1,) if r],
                "uncertainty_tags": [],
            }

    # 7. Unparseable ambiguous text in measurement cell
    return {
        "value_type": "unparseable",
        "missing_reason": None,
        "qualifier_op": None,
        "value_num": None,
        "error_num": None,
        "error_type": None,
        "range_low": None,
        "range_high": None,
        "embedded_unit": None,
        "rules": [],
        "uncertainty_tags": ["[AMBIGUOUS_VALUE]"],
    }


def extract_header_unit(raw_header):
    """Extract embedded unit from headers like 'Temperature (°C)', 'Conc [mg/L]', 'Bandgap / eV'."""
    s = raw_header.strip()
    patterns = [
        re.compile(r"^(.+?)\s*\(([^()]+)\)\s*$"),
        re.compile(r"^(.+?)\s*\[([^\[\]]+)\]\s*$"),
        re.compile(r"^(.+?)\s*/\s*([A-Za-z°℃℉μµΩ%‰0-9\^\-\*\·]+)\s*$"),
    ]
    for pat in patterns:
        m = pat.match(s)
        if m:
            base, cand_u = m.group(1).strip(), m.group(2).strip()
            if parse_unit_expression(cand_u, metric_hint=base) is not None:
                return base, cand_u
    return s, None


def canonicalize_doi(raw_doi):
    s = str(raw_doi).strip()
    if not s:
        return "", False
    m = DOI_EXTRACT_RE.search(s)
    if m:
        return m.group(1).rstrip(".,;)"), True
    return s, False


def canonicalize_entity(raw_entity, rules, custom_synonyms):
    s = re.sub(r"\s+", " ", str(raw_entity).strip())
    if not s:
        return "", False
    orig = s
    en = rules.get("entity_normalization", {})
    # Apply explicit custom synonyms first, then common aliases (case-insensitive)
    low = s.lower()
    if low in custom_synonyms:
        return str(custom_synonyms[low]), (str(custom_synonyms[low]) != orig)
    aliases = en.get("common_aliases", {})
    if low in aliases:
        return str(aliases[low]), (str(aliases[low]) != orig)
    # Normalize Greek prefix forms like 'α-Al2O3' -> 'alpha-Al2O3' consistently
    gmap = en.get("greek_to_ascii_map", {})
    normed = s
    for gch, asc in gmap.items():
        if gch in normed:
            normed = normed.replace(gch, asc)
    return normed, (normed != orig)


def canonicalize_metric(raw_metric, rules, custom_synonyms):
    s = re.sub(r"\s+", " ", str(raw_metric).strip())
    if not s:
        return "", False
    low = s.lower()
    if low in custom_synonyms:
        cand = str(custom_synonyms[low])
        return cand, (cand != s)
    msyn = rules.get("metric_synonyms", {})
    if low in msyn:
        return str(msyn[low]), (str(msyn[low]) != s)
    norm_k = normalize_key(s)
    if norm_k in msyn:
        return str(msyn[norm_k]), (str(msyn[norm_k]) != s)
    return norm_k, (norm_k != s)


def check_physical_bounds(metric_std, value_std, unit_std, rules):
    """Advisory physical domain check (never deletes values; returns warning tag if violated)."""
    if value_std is None:
        return None
    u_norm = normalize_unit_string(unit_std or "", metric_hint=metric_std)
    m = (metric_std or "").lower()
    if u_norm == "K" and value_std < 0.0:
        return "[OUT_OF_RANGE: negative_kelvin_temperature]"
    if ("ph" == m or m.endswith("_ph") or u_norm.lower() == "ph") and (value_std < -2.0 or value_std > 16.0):
        return "[OUT_OF_RANGE: ph_outside_plausible_bounds]"
    if any(k in m for k in ("conc", "mass", "weight", "length", "thickness", "size", "diameter", "wavelength", "time", "duration", "half_life", "ic50", "ec50", "ki", "density")):
        if value_std < 0.0:
            return f"[OUT_OF_RANGE: negative_{m}]"
    if any(k in m for k in ("yield", "purity", "selectivity", "efficiency", "conversion")) and u_norm in ("%", "pct", "percent"):
        if value_std < 0.0 or value_std > 100.0:
            return f"[OUT_OF_RANGE: {m}_outside_0_100_pct]"
    return None


def values_agree(rec_a, rec_b, rel_tol=1e-6, abs_tol=1e-9):
    """Check whether two standardized long-format records agree quantitatively & qualitatively."""
    if rec_a.get("value_type") != rec_b.get("value_type"):
        # Allow scalar vs mean_pm_error only if identical? No: differing uncertainty structure is a difference!
        return False
    if rec_a.get("qualifier_op") != rec_b.get("qualifier_op"):
        return False
    if rec_a.get("missing_reason") != rec_b.get("missing_reason"):
        return False
    if rec_a.get("unit_std") != rec_b.get("unit_std"):
        return False
    if rec_a.get("qc_status") != rec_b.get("qc_status"):
        return False

    def num_close(x, y):
        if x is None and y is None:
            return True
        if x is None or y is None:
            return False
        return math.isclose(x, y, rel_tol=rel_tol, abs_tol=abs_tol)

    if not num_close(rec_a.get("value_std"), rec_b.get("value_std")):
        return False
    if not num_close(rec_a.get("error_std"), rec_b.get("error_std")):
        return False
    if not num_close(rec_a.get("range_low_std"), rec_b.get("range_low_std")):
        return False
    if not num_close(rec_a.get("range_high_std"), rec_b.get("range_high_std")):
        return False
    # If unconvertible/unparseable (value_std is None and not missing), require exact raw_value & unit_raw match
    if rec_a.get("value_std") is None and rec_a.get("range_low_std") is None and rec_a.get("missing_reason") is None:
        return (rec_a.get("raw_value", "").strip() == rec_b.get("raw_value", "").strip()
                and (rec_a.get("unit_raw") or "") == (rec_b.get("unit_raw") or ""))
    return True


def render_report(template_path, ctx):
    if os.path.isfile(template_path):
        text = open(template_path, "r", encoding="utf-8").read()
    else:
        text = "# Literature Data Cleaning Report\n\nCase: {{CASE_ID}}\n"
    for k, v in ctx.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def main():
    ap = argparse.ArgumentParser(
        description="Deterministic, provenance-preserving literature data standardization engine."
    )
    ap.add_argument("--work-dir", required=True, help="Work directory containing case_brief.json and extracted_records.json")
    ap.add_argument("--output-dir", required=True, help="Output directory for cleaned dataset, logs, and report")
    ap.add_argument("--rules", default=DEFAULT_RULES_PATH, help="Path to unit_schema_rules.json")
    ap.add_argument("--template", default=DEFAULT_TEMPLATE_PATH, help="Path to cleaning_report_template.md")
    ap.add_argument("--config", default=None, help="Optional JSON override file (target_units, field_mapping, synonyms, dedup_keys, context_keys)")
    ap.add_argument("--layout", choices=["auto", "long", "wide"], default="auto", help="Record layout mode")
    ap.add_argument("--decimal-locale", choices=["auto", "us", "eu"], default="auto", help="Numeric decimal locale override")
    ap.add_argument("--target-units-json", default=None, help="Inline JSON dict of {metric_or_column: target_unit}")
    ap.add_argument("--keep-conflicts-in-table", action="store_true", help="Keep conflict pairs in cleaned_dataset with CONFLICT flag instead of segregating to quarantine")
    ap.add_argument("--init-checkpoint", default=None, help="Path to write early Stage-2 checkpoint result.json")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    rules = json.load(open(args.rules, "r", encoding="utf-8")) if os.path.isfile(args.rules) else {}
    case_brief = json.load(open(os.path.join(args.work_dir, "case_brief.json"), "r", encoding="utf-8"))
    extracted = json.load(open(os.path.join(args.work_dir, "extracted_records.json"), "r", encoding="utf-8"))
    profile = json.load(open(os.path.join(args.work_dir, "data_profile.json"), "r", encoding="utf-8"))

    # Merge config overrides (priority: CLI > --config > case_brief > rules)
    cfg = {}
    if args.config and os.path.isfile(args.config):
        cfg = json.load(open(args.config, "r", encoding="utf-8"))

    target_units = dict(rules.get("default_target_units_by_metric", {}))
    target_units.update({normalize_key(k): v for k, v in case_brief.get("target_units", {}).items()})
    target_units.update({normalize_key(k): v for k, v in cfg.get("target_units", {}).items()})
    if args.target_units_json:
        cli_tu = json.loads(args.target_units_json)
        target_units.update({normalize_key(k): str(v) for k, v in cli_tu.items()})

    field_overrides = {}
    field_overrides.update({normalize_key(k): v for k, v in case_brief.get("field_mapping_overrides", {}).items()})
    field_overrides.update({normalize_key(k): v for k, v in cfg.get("field_mapping", {}).items()})

    custom_synonyms = {}
    for src_d in (case_brief.get("synonym_overrides", {}), cfg.get("synonyms", {})):
        if isinstance(src_d, dict):
            for k, v in src_d.items():
                custom_synonyms[str(k).strip().lower()] = str(v)

    locale = args.decimal_locale
    if locale == "auto":
        locale = cfg.get("decimal_locale") or case_brief.get("locale_rule") or "auto"

    sentinel_lookup = build_sentinel_lookup(rules)
    alias_rev = {}
    for canon, aliases in rules.get("canonical_field_aliases", {}).items():
        for a in aliases:
            alias_rev[normalize_key(a)] = canon

    # Build table-level inferred column locale lookup from profile
    col_locale_map = {}
    for tp in profile.get("tables", []):
        tid = tp["table_id"]
        for cname, cprof in tp.get("columns", {}).items():
            col_locale_map[(tid, cname)] = cprof.get("inferred_numeric_locale", "neutral")

    # Build field mapping ledger per table
    field_mapping_ledger = []
    unmapped_fields_set = []
    table_col_maps = {}  # table_id -> {raw_col: (canon_or_raw, header_unit, is_mapped)}
    for tsum in extracted.get("tables_summary", []):
        tid = tsum["table_id"]
        cmap = {}
        used_canons = set()
        for raw_col in tsum.get("headers", []):
            base_hdr, hdr_unit = extract_header_unit(raw_col)
            nk_full = normalize_key(raw_col)
            nk_base = normalize_key(base_hdr)
            canon = None
            basis = None
            if nk_full in field_overrides:
                canon, basis = field_overrides[nk_full], "case_or_config_override"
            elif nk_base in field_overrides:
                canon, basis = field_overrides[nk_base], "case_or_config_override"
            elif nk_full in alias_rev:
                canon, basis = alias_rev[nk_full], "rulebook_alias_exact"
            elif nk_base in alias_rev:
                canon, basis = alias_rev[nk_base], "rulebook_alias_base_header"

            if canon:
                if canon in used_canons:
                    disambig = f"{canon}__dup_{nk_full}"
                    cmap[raw_col] = (disambig, hdr_unit, True)
                    field_mapping_ledger.append({
                        "table_id": tid, "raw_column": raw_col, "canonical_field": disambig,
                        "header_unit": hdr_unit, "mapping_basis": "collision_disambiguated",
                        "rule_id": "R-FLD-001", "flag": "[AMBIGUOUS_SCHEMA]",
                    })
                else:
                    used_canons.add(canon)
                    cmap[raw_col] = (canon, hdr_unit, True)
                    field_mapping_ledger.append({
                        "table_id": tid, "raw_column": raw_col, "canonical_field": canon,
                        "header_unit": hdr_unit, "mapping_basis": basis,
                        "rule_id": "R-FLD-002" if hdr_unit else "R-FLD-001",
                    })
            else:
                cmap[raw_col] = (raw_col, hdr_unit, False)
                if raw_col not in unmapped_fields_set:
                    unmapped_fields_set.append(raw_col)
                field_mapping_ledger.append({
                    "table_id": tid, "raw_column": raw_col, "canonical_field": raw_col,
                    "header_unit": hdr_unit, "mapping_basis": "unmapped_preserved_verbatim",
                    "rule_id": "R-FLD-002" if hdr_unit else "R-FLD-001",
                })
        table_col_maps[tid] = cmap

    # Cell-level transformation ledger
    cell_changes = []
    change_seq = [0]
    rule_usage = Counter()

    def log_change(input_uid, record_id, locator, field_raw, field_std, raw_val, cleaned_val,
                   rule_id, formula=None, factor=None, offset=None, status="APPLIED"):
        change_seq[0] += 1
        rule_usage[rule_id] += 1
        cell_changes.append({
            "change_id": f"CHG-{change_seq[0]:06d}",
            "input_uid": input_uid,
            "record_id": record_id,
            "source_locator": locator,
            "field_raw": field_raw,
            "field_std": field_std,
            "raw_value": raw_val,
            "cleaned_value": cleaned_val,
            "rule_id": rule_id,
            "formula": formula,
            "conversion_factor": clean_float(factor) if isinstance(factor, (int, float)) else None,
            "conversion_offset": clean_float(offset) if isinstance(offset, (int, float)) else None,
            "status": status,
        })

    # Determine layout per table
    def resolve_table_layout(tid):
        if args.layout in ("long", "wide"):
            return args.layout
        cmap = table_col_maps.get(tid, {})
        canons = {v[0] for v in cmap.values()}
        if "value" in canons:
            return "long"
        return "wide"

    # Process all input records
    processed_rows = []
    quarantined_rows = []
    input_records = extracted.get("records", [])

    for rec in input_records:
        uid = rec["input_uid"]
        tid = rec["table_id"]
        loc = rec["source_locator"]
        raw_fields = rec.get("raw_fields", {})
        cmap = table_col_maps.get(tid, {})
        layout = resolve_table_layout(tid)

        # Quarantine unparseable/empty input rows immediately with full traceability
        if rec.get("parse_error") in ("empty_row",) or (rec.get("parse_error") and rec["parse_error"].startswith("malformed_")):
            quarantined_rows.append({
                "input_uid": uid,
                "record_id": raw_fields.get("record_id") or raw_fields.get("row_id") or uid,
                "source_file": rec["source_file"],
                "table_id": tid,
                "source_line": rec["source_line"],
                "source_locator": loc,
                "quarantine_reason": rec["parse_error"],
                "uncertainty_tags": [f"[UNREADABLE: {rec['parse_error']}]"],
                "raw_fields": raw_fields,
            })
            log_change(uid, uid, loc, "*", "*", json.dumps(raw_fields, ensure_ascii=False), None,
                       "R-ENC-003", formula="unparseable_or_empty_input_row", status="QUARANTINED")
            continue

        # Repair mojibake per cell while preserving raw_fields intact
        working_fields = {}
        row_tags = []
        row_rules = []
        raw_col_for_canon = {}
        hdr_unit_for_canon = {}

        # Pre-extract raw record_id for logging
        pre_rec_id = uid
        for rc, rv in raw_fields.items():
            if cmap.get(rc, (rc, None, False))[0] == "record_id" and str(rv).strip():
                pre_rec_id = str(rv).strip()
                break

        for rc, rv in raw_fields.items():
            canon, h_unit, _ = cmap.get(rc, (rc, None, False))
            raw_col_for_canon[canon] = rc
            if h_unit:
                hdr_unit_for_canon[canon] = h_unit
            rv_str = "" if rv is None else str(rv)
            if "\ufffd" in rv_str:
                row_tags.append(f"[UNREADABLE: replacement_char_in_{rc}]")
                row_rules.append("R-ENC-003")
                log_change(uid, pre_rec_id, loc, rc, canon, rv_str, rv_str, "R-ENC-003", status="HUMAN_REVIEW")
                working_fields[canon] = rv_str
            else:
                repaired, did_repair = repair_mojibake(rv_str)
                if did_repair:
                    row_rules.append("R-ENC-002")
                    log_change(uid, pre_rec_id, loc, rc, canon, rv_str, repaired, "R-ENC-002",
                               formula="latin1_cp1252_to_utf8_mojibake_repair", status="APPLIED")
                working_fields[canon] = repaired

        if rec.get("parse_error"):
            row_tags.append(f"[AMBIGUOUS_VALUE: {rec['parse_error']}]")

        # Extract common identity, provenance, entity, context fields
        explicit_record_id = working_fields.get("record_id", "").strip()
        rec_id = explicit_record_id or uid
        source_id = working_fields.get("source_id", "").strip()
        doi_raw = working_fields.get("doi", "").strip()
        doi_std, doi_changed = canonicalize_doi(doi_raw)
        if doi_changed:
            row_rules.append("R-SYN-001")
            log_change(uid, rec_id, loc, raw_col_for_canon.get("doi", "doi"), "doi",
                       doi_raw, doi_std, "R-SYN-001", formula="strip_doi_url_or_prefix")

        page_val = working_fields.get("page", "").strip()
        table_ref = working_fields.get("table_id", "").strip()
        sample_id = working_fields.get("sample_id", "").strip()
        condition = working_fields.get("condition", "").strip()
        method = working_fields.get("method", "").strip()
        temp_cond = working_fields.get("temperature_cond", "").strip()
        ph_cond = working_fields.get("ph_cond", "").strip()

        entity_raw = working_fields.get("entity", "").strip()
        entity_std, ent_changed = canonicalize_entity(entity_raw, rules, custom_synonyms)
        if ent_changed:
            row_rules.append("R-SYN-001")
            log_change(uid, rec_id, loc, raw_col_for_canon.get("entity", "entity"), "entity_std",
                       entity_raw, entity_std, "R-SYN-001", formula="canonical_entity_synonym")

        # Build deterministic context signature (isolates different sources/conditions/replicates)
        default_ctx_fields = rules.get("deduplication_policy", {}).get(
            "default_context_fields",
            ["source_id", "doi", "table_id", "condition", "method", "sample_id", "temperature_cond", "ph_cond"],
        )
        ctx_fields = cfg.get("context_keys") or case_brief.get("context_keys_override") or default_ctx_fields
        ctx_parts = {}
        for cf in ctx_fields:
            if cf == "doi":
                val_c = doi_std
            else:
                val_c = working_fields.get(cf, "").strip()
            ctx_parts[cf] = re.sub(r"\s+", " ", val_c.lower())
        # Include page if present and no table_id/condition distinguishes sub-extractions
        if not any(ctx_parts.get(k) for k in ("source_id", "doi", "table_id")):
            ctx_parts["source_file"] = rec["source_file"]
        context_signature = "|".join(f"{k}={ctx_parts[k]}" for k in sorted(ctx_parts.keys()))

        # Collect unmapped verbatim fields
        unmapped_extras = {}
        for rc, rv in raw_fields.items():
            canon, _, is_mapped = cmap.get(rc, (rc, None, False))
            if not is_mapped:
                unmapped_extras[rc] = working_fields.get(canon, rv)

        if layout == "long":
            metric_raw = working_fields.get("metric", "").strip()
            metric_std, met_changed = canonicalize_metric(metric_raw, rules, custom_synonyms)
            if met_changed:
                row_rules.append("R-SYN-001")
                log_change(uid, rec_id, loc, raw_col_for_canon.get("metric", "metric"), "metric_std",
                           metric_raw, metric_std, "R-SYN-001", formula="canonical_metric_synonym")

            val_raw_col = raw_col_for_canon.get("value", "value")
            val_raw_verbatim = raw_fields.get(val_raw_col, "")
            val_working = working_fields.get("value", "")
            col_inf_loc = col_locale_map.get((tid, val_raw_col), "neutral")

            decomp = decompose_measurement_cell(val_working, sentinel_lookup, locale=locale, col_inferred_locale=col_inf_loc)
            row_rules.extend(decomp["rules"])
            row_tags.extend(decomp["uncertainty_tags"])

            # Optional separate error column
            err_num = decomp["error_num"]
            err_type = decomp["error_type"]
            if err_num is None and "error" in working_fields and working_fields["error"].strip():
                err_s = working_fields["error"].strip()
                if err_s.lower() not in sentinel_lookup:
                    ev, er, _ = parse_locale_number(err_s.lstrip("±+- "), locale, col_inf_loc)
                    if ev is not None:
                        err_num = abs(ev)
                        err_type = "separate_error_col"
                        if er:
                            row_rules.append(er)

            # Resolve source unit with conflict check between embedded cell unit and unit column
            unit_col_raw_name = raw_col_for_canon.get("unit", "unit")
            unit_col_val = working_fields.get("unit", "").strip()
            if unit_col_val.lower() in sentinel_lookup:
                unit_col_val = ""
            emb_unit = decomp["embedded_unit"]
            hdr_unit = hdr_unit_for_canon.get("value")

            unit_raw = None
            unit_conflict = False
            if emb_unit and unit_col_val:
                u1 = parse_unit_expression(emb_unit, metric_hint=metric_std)
                u2 = parse_unit_expression(unit_col_val, metric_hint=metric_std)
                same_u = (
                    normalize_unit_string(emb_unit, metric_std) == normalize_unit_string(unit_col_val, metric_std)
                    or (u1 and u2 and u1["dim"] == u2["dim"] and math.isclose(u1["scale"], u2["scale"], rel_tol=1e-9)
                        and u1.get("affine_mode") == u2.get("affine_mode"))
                )
                if not same_u:
                    unit_conflict = True
                    unit_raw = f"{emb_unit} [vs col:{unit_col_val}]"
                    row_rules.append("R-UNIT-002")
                    row_tags.append(f"[CONFLICT_IN_SOURCE: cell_unit '{emb_unit}' vs unit_col '{unit_col_val}']")
                    log_change(uid, rec_id, loc, f"{val_raw_col}|{unit_col_raw_name}", "unit_std",
                               unit_raw, None, "R-UNIT-002", status="HUMAN_REVIEW")
                else:
                    unit_raw = emb_unit
            elif emb_unit:
                unit_raw = emb_unit
            elif unit_col_val:
                unit_raw = unit_col_val
            elif hdr_unit:
                unit_raw = hdr_unit

            # Determine target unit
            target_u = target_units.get(metric_std) or target_units.get(normalize_key(metric_raw))
            value_std = None
            error_std = None
            range_low_std = None
            range_high_std = None
            unit_std = None
            conv_formula = None
            conv_factor = None
            conv_offset = None
            conv_rule_id = None

            if decomp["value_type"] == "missing":
                qc_status = "MISSING"
                log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim, None,
                           decomp["rules"][0], formula=f"missing_sentinel:{decomp['missing_reason']}", status="MISSING_SENTINEL")
            elif decomp["value_type"] == "unparseable":
                qc_status = "UNREADABLE" if any("UNREADABLE" in t for t in row_tags) else "AMBIGUOUS_VALUE"
                log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim, None,
                           "R-ENC-003" if qc_status == "UNREADABLE" else "R-NUM-001",
                           formula="unparseable_measurement_cell", status="HUMAN_REVIEW")
            elif unit_conflict:
                qc_status = "CONFLICT_IN_SOURCE"
            else:
                if unit_raw and target_u:
                    conv = convert_unit(unit_raw, target_u, metric_hint=metric_std)
                    if conv["ok"]:
                        sc, off = conv["scale"], conv["offset"]
                        unit_std = target_u
                        conv_formula = conv["formula"]
                        conv_factor = clean_float(sc)
                        conv_offset = clean_float(off)
                        conv_rule_id = conv["rule_id"]
                        row_rules.append(conv_rule_id)
                        if decomp["value_num"] is not None:
                            value_std = clean_float(decomp["value_num"] * sc + off)
                        if err_num is not None:
                            # CRITICAL PHYSICS: affine offset NEVER applies to error/uncertainty!
                            error_std = clean_float(abs(err_num * sc))
                        if decomp["range_low"] is not None:
                            range_low_std = clean_float(decomp["range_low"] * sc + off)
                        if decomp["range_high"] is not None:
                            range_high_std = clean_float(decomp["range_high"] * sc + off)
                        log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim,
                                   value_std if value_std is not None else [range_low_std, range_high_std],
                                   conv_rule_id, formula=conv_formula, factor=sc, offset=off, status="APPLIED")
                        qc_status = "OK"
                    else:
                        # Anti-fabrication: refuse conversion, keep value_std = None!
                        unit_std = None
                        conv_rule_id = conv["rule_id"]
                        row_rules.append(conv_rule_id)
                        row_tags.append(conv["uncertainty_tag"])
                        log_change(uid, rec_id, loc, f"{val_raw_col}|{unit_col_raw_name}", "value_std",
                                   f"{val_raw_verbatim} ({unit_raw} -> {target_u})", None,
                                   conv_rule_id, formula=conv["refusal_reason"], status="UNCONVERTIBLE")
                        qc_status = "UNCONVERTIBLE_UNIT"
                elif unit_raw and not target_u:
                    # Keep in normalized raw unit if parseable, else flag unknown unit
                    parsed_u = parse_unit_expression(unit_raw, metric_hint=metric_std)
                    if parsed_u is None:
                        row_rules.append("R-UNIT-004")
                        row_tags.append(f"[UNCONVERTIBLE_UNIT: unknown_unit '{unit_raw}']")
                        log_change(uid, rec_id, loc, unit_col_raw_name, "unit_std", unit_raw, None,
                                   "R-UNIT-004", formula="unknown_unit_no_target", status="UNCONVERTIBLE")
                        qc_status = "UNCONVERTIBLE_UNIT"
                    else:
                        unit_std = parsed_u["normalized"]
                        value_std = decomp["value_num"]
                        error_std = err_num
                        range_low_std = decomp["range_low"]
                        range_high_std = decomp["range_high"]
                        conv_formula = f"identity ({unit_std})"
                        conv_factor = 1.0
                        conv_offset = 0.0
                        conv_rule_id = "R-UNIT-001"
                        if decomp["rules"]:
                            log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim,
                                       value_std if value_std is not None else [range_low_std, range_high_std],
                                       decomp["rules"][-1], formula="format_decomposition_identity_unit",
                                       factor=1.0, offset=0.0, status="APPLIED")
                        qc_status = "OK"
                else:
                    # Dimensionless or no unit provided
                    unit_std = target_u if (target_u in ("1", "dimensionless", "unitless", "pH")) else None
                    if target_u and target_u not in ("1", "dimensionless", "unitless", "pH"):
                        # Value has no unit, cannot blindly assume it matches target_u
                        row_rules.append("R-UNIT-004")
                        row_tags.append(f"[AMBIGUOUS_VALUE: missing_unit_for_target '{target_u}']")
                        log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim, None,
                                   "R-UNIT-004", formula="missing_source_unit", status="HUMAN_REVIEW")
                        qc_status = "AMBIGUOUS_VALUE"
                    else:
                        value_std = decomp["value_num"]
                        error_std = err_num
                        range_low_std = decomp["range_low"]
                        range_high_std = decomp["range_high"]
                        conv_formula = "dimensionless_identity"
                        conv_factor = 1.0
                        conv_offset = 0.0
                        if decomp["rules"]:
                            log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim,
                                       value_std if value_std is not None else [range_low_std, range_high_std],
                                       decomp["rules"][-1], formula="numeric_or_compound_parse", factor=1.0, offset=0.0)
                        qc_status = "OK"

            # Advisory physical domain bounds check (never deletes!)
            bound_tag = check_physical_bounds(metric_std, value_std, unit_std or unit_raw, rules)
            if bound_tag:
                row_rules.append("R-RNG-001")
                row_tags.append(bound_tag)
                if qc_status == "OK":
                    qc_status = "OUT_OF_RANGE"
                log_change(uid, rec_id, loc, val_raw_col, "value_std", val_raw_verbatim, value_std,
                           "R-RNG-001", formula=bound_tag, status="HUMAN_REVIEW")

            if any("UNREADABLE" in t for t in row_tags) and qc_status == "OK":
                qc_status = "UNREADABLE"

            # Deduplicate ordered rules/tags
            dedup_rules = list(dict.fromkeys(row_rules))
            dedup_tags = list(dict.fromkeys(row_tags))

            std_row = {
                "layout": "long",
                "record_id": rec_id,
                "explicit_record_id": explicit_record_id,
                "input_uid": uid,
                "source_file": rec["source_file"],
                "table_id": tid,
                "source_line": rec["source_line"],
                "source_locator": loc,
                "source_id": source_id,
                "doi": doi_std,
                "page": page_val,
                "sample_id": sample_id,
                "entity_raw": entity_raw,
                "entity_std": entity_std,
                "metric_raw": metric_raw,
                "metric_std": metric_std,
                "condition": condition,
                "method": method,
                "context_signature": context_signature,
                "raw_value": val_raw_verbatim,
                "value_type": decomp["value_type"],
                "qualifier_op": decomp["qualifier_op"],
                "value_num": decomp["value_num"],
                "error_num": err_num,
                "error_type": err_type,
                "range_low": decomp["range_low"],
                "range_high": decomp["range_high"],
                "unit_raw": unit_raw,
                "unit_std": unit_std,
                "value_std": value_std,
                "error_std": error_std,
                "range_low_std": range_low_std,
                "range_high_std": range_high_std,
                "conversion_formula": conv_formula,
                "conversion_factor": conv_factor,
                "conversion_offset": conv_offset,
                "conversion_rule_id": conv_rule_id,
                "missing_reason": decomp["missing_reason"],
                "qc_status": qc_status,
                "uncertainty_tags": dedup_tags,
                "applied_rules": dedup_rules,
                "merged_from": [],
                "extra_unmapped": unmapped_extras,
            }
            processed_rows.append(std_row)

        else:
            # WIDE TABLE LAYOUT: standardize each measurement column while preserving all raw columns
            wide_row = {
                "layout": "wide",
                "record_id": rec_id,
                "explicit_record_id": explicit_record_id,
                "input_uid": uid,
                "source_file": rec["source_file"],
                "table_id": tid,
                "source_line": rec["source_line"],
                "source_locator": loc,
                "source_id": source_id,
                "doi": doi_std,
                "entity_raw": entity_raw,
                "entity_std": entity_std,
                "condition": condition,
                "method": method,
                "sample_id": sample_id,
                "context_signature": context_signature,
                "wide_measurements": {},
                "qc_status": "OK",
                "uncertainty_tags": list(row_tags),
                "applied_rules": list(row_rules),
                "merged_from": [],
                "raw_fields": raw_fields,
            }
            non_meas_canons = {
                "record_id", "source_id", "doi", "source_locator", "page", "table_id",
                "entity", "cas_number", "sample_id", "condition", "method", "date", "notes",
            }
            for rc, rv in raw_fields.items():
                canon, h_unit, is_mapped = cmap.get(rc, (rc, None, False))
                if canon in non_meas_canons:
                    continue
                col_inf_loc = col_locale_map.get((tid, rc), "neutral")
                base_hdr, _ = extract_header_unit(rc)
                metric_hint = normalize_key(base_hdr)
                val_w = working_fields.get(canon, str(rv))
                # Check if column looks numeric/measurement (has header unit or parses as number/compound/missing)
                decomp = decompose_measurement_cell(val_w, sentinel_lookup, locale=locale, col_inferred_locale=col_inf_loc)
                if not h_unit and decomp["value_type"] == "unparseable":
                    # Likely a text metadata column in wide table
                    wide_row.setdefault("extra_unmapped", {})[rc] = val_w
                    continue
                unit_raw = decomp["embedded_unit"] or h_unit
                target_u = target_units.get(metric_hint) or target_units.get(normalize_key(rc))
                v_std, e_std, u_std, conv_f, conv_sc, conv_off = None, None, None, None, None, None
                m_status = "OK"
                if decomp["value_type"] == "missing":
                    m_status = "MISSING"
                    wide_row["uncertainty_tags"].extend(decomp["uncertainty_tags"])
                    wide_row["applied_rules"].extend(decomp["rules"])
                    log_change(uid, rec_id, loc, rc, f"{metric_hint}__value_std", rv, None,
                               decomp["rules"][0], formula=f"missing_sentinel:{decomp['missing_reason']}", status="MISSING_SENTINEL")
                elif decomp["value_type"] == "unparseable":
                    m_status = "AMBIGUOUS_VALUE"
                    wide_row["uncertainty_tags"].extend(decomp["uncertainty_tags"])
                    wide_row["qc_status"] = "AMBIGUOUS_VALUE"
                elif unit_raw and target_u:
                    conv = convert_unit(unit_raw, target_u, metric_hint=metric_hint)
                    if conv["ok"]:
                        sc, off = conv["scale"], conv["offset"]
                        u_std = target_u
                        v_std = clean_float(decomp["value_num"] * sc + off) if decomp["value_num"] is not None else None
                        e_std = clean_float(abs(decomp["error_num"] * sc)) if decomp["error_num"] is not None else None
                        conv_f, conv_sc, conv_off = conv["formula"], clean_float(sc), clean_float(off)
                        wide_row["applied_rules"].append(conv["rule_id"])
                        log_change(uid, rec_id, loc, rc, f"{metric_hint}__value_std", rv, v_std,
                                   conv["rule_id"], formula=conv_f, factor=sc, offset=off, status="APPLIED")
                    else:
                        m_status = "UNCONVERTIBLE_UNIT"
                        wide_row["qc_status"] = "UNCONVERTIBLE_UNIT"
                        wide_row["applied_rules"].append(conv["rule_id"])
                        wide_row["uncertainty_tags"].append(conv["uncertainty_tag"])
                        log_change(uid, rec_id, loc, rc, f"{metric_hint}__value_std", rv, None,
                                   conv["rule_id"], formula=conv["refusal_reason"], status="UNCONVERTIBLE")
                else:
                    u_std = normalize_unit_string(unit_raw, metric_hint) if unit_raw else None
                    v_std = decomp["value_num"]
                    e_std = decomp["error_num"]
                    conv_f, conv_sc, conv_off = "identity", 1.0, 0.0
                    wide_row["applied_rules"].extend(decomp["rules"])
                    if decomp["rules"]:
                        log_change(uid, rec_id, loc, rc, f"{metric_hint}__value_std", rv, v_std,
                                   decomp["rules"][-1], formula="numeric_or_compound_parse", factor=1.0, offset=0.0)

                wide_row["wide_measurements"][metric_hint] = {
                    "raw_column": rc,
                    "raw_value": rv,
                    "value_num": decomp["value_num"],
                    "error_num": decomp["error_num"],
                    "qualifier_op": decomp["qualifier_op"],
                    "unit_raw": unit_raw,
                    "unit_std": u_std,
                    "value_std": v_std,
                    "error_std": e_std,
                    "conversion_formula": conv_f,
                    "conversion_factor": conv_sc,
                    "conversion_offset": conv_off,
                    "missing_reason": decomp["missing_reason"],
                    "status": m_status,
                }
            wide_row["applied_rules"] = list(dict.fromkeys(wide_row["applied_rules"]))
            wide_row["uncertainty_tags"] = list(dict.fromkeys(wide_row["uncertainty_tags"]))
            processed_rows.append(wide_row)

    # -----------------------------------------------------------------------
    # Stage D: Context-Aware Deduplication & Same-Context Conflict Quarantine
    # -----------------------------------------------------------------------
    rel_tol = rules.get("deduplication_policy", {}).get("numeric_rel_tol", 1e-6)
    abs_tol = rules.get("deduplication_policy", {}).get("numeric_abs_tol", 1e-9)

    merge_log = []
    conflict_groups = []
    preserved_distinct = []
    deduped_uids = set()
    retained_rows = []

    def wide_rows_agree(ra, rb):
        if ra.get("entity_std") != rb.get("entity_std") or ra.get("context_signature") != rb.get("context_signature"):
            return False
        ma, mb = ra.get("wide_measurements", {}), rb.get("wide_measurements", {})
        if set(ma.keys()) != set(mb.keys()):
            return False
        for k in ma:
            va, vb = ma[k], mb[k]
            if va["unit_std"] != vb["unit_std"] or va["qualifier_op"] != vb["qualifier_op"] or va["status"] != vb["status"]:
                return False
            a_v, b_v = va["value_std"], vb["value_std"]
            if (a_v is None) != (b_v is None):
                return False
            if a_v is not None and not math.isclose(a_v, b_v, rel_tol=rel_tol, abs_tol=abs_tol):
                return False
        return True

    def rows_quant_agree(ra, rb):
        if ra["layout"] != rb["layout"]:
            return False
        if ra["layout"] == "long":
            return (
                ra["entity_std"] == rb["entity_std"]
                and ra["metric_std"] == rb["metric_std"]
                and ra["context_signature"] == rb["context_signature"]
                and values_agree(ra, rb, rel_tol=rel_tol, abs_tol=abs_tol)
            )
        return wide_rows_agree(ra, rb)

    # Step D1: Detect explicit record_id collisions first
    by_explicit_id = defaultdict(list)
    no_explicit_id_rows = []
    for row in processed_rows:
        eid = row.get("explicit_record_id", "")
        if eid:
            by_explicit_id[eid].append(row)
        else:
            no_explicit_id_rows.append(row)

    candidates_after_id = list(no_explicit_id_rows)
    merge_seq = [0]
    conflict_seq = [0]

    for eid, grp in by_explicit_id.items():
        if len(grp) == 1:
            candidates_after_id.append(grp[0])
            continue
        # Check if all rows with same explicit_record_id agree completely
        first = grp[0]
        all_agree = all(rows_quant_agree(first, other) for other in grp[1:])
        if all_agree:
            merge_seq[0] += 1
            raw_identical = all(
                other.get("raw_value") == first.get("raw_value") and other.get("unit_raw") == first.get("unit_raw")
                for other in grp[1:]
            )
            rule_id = "R-DEDUP-001" if raw_identical else "R-DEDUP-002"
            absorbed = [o["input_uid"] for o in grp[1:]]
            first["merged_from"].extend(absorbed)
            if rule_id not in first["applied_rules"]:
                first["applied_rules"].append(rule_id)
            deduped_uids.update(absorbed)
            merge_log.append({
                "merge_group_id": f"MRG-{merge_seq[0]:04d}",
                "rule_id": rule_id,
                "match_basis": "same_explicit_record_id_and_agreeing_standardized_value",
                "canonical_input_uid": first["input_uid"],
                "canonical_record_id": first["record_id"],
                "canonical_locator": first["source_locator"],
                "absorbed_input_uids": absorbed,
                "absorbed_locators": [o["source_locator"] for o in grp[1:]],
                "context_signature": first["context_signature"],
            })
            for o in grp[1:]:
                log_change(o["input_uid"], o["record_id"], o["source_locator"], "*", "merged_into",
                           o.get("raw_value", ""), first["input_uid"], rule_id,
                           formula=f"merged_duplicate_into:{first['input_uid']}", status="MERGED")
            candidates_after_id.append(first)
        else:
            # Same explicit record_id with conflicting values/context -> DO NOT MERGE, QUARANTINE ALL!
            conflict_seq[0] += 1
            cgid = f"CNF-{conflict_seq[0]:04d}"
            conflict_groups.append({
                "conflict_group_id": cgid,
                "rule_id": "R-DEDUP-003",
                "decision": "DO_NOT_MERGE",
                "reason": f"Same explicit record_id '{eid}' has conflicting standardized values or context",
                "records": [
                    {
                        "input_uid": r["input_uid"],
                        "record_id": r["record_id"],
                        "source_locator": r["source_locator"],
                        "entity_std": r.get("entity_std"),
                        "metric_std": r.get("metric_std"),
                        "context_signature": r.get("context_signature"),
                        "raw_value": r.get("raw_value"),
                        "unit_raw": r.get("unit_raw"),
                        "value_std": r.get("value_std"),
                        "unit_std": r.get("unit_std"),
                    }
                    for r in grp
                ],
            })
            for r in grp:
                if "[CONFLICT_IN_SOURCE]" not in r["uncertainty_tags"]:
                    r["uncertainty_tags"].append("[CONFLICT_IN_SOURCE]")
                if "R-DEDUP-003" not in r["applied_rules"]:
                    r["applied_rules"].append("R-DEDUP-003")
                r["qc_status"] = "CONFLICT_IN_SOURCE"
                r["conflict_group_id"] = cgid
                log_change(r["input_uid"], r["record_id"], r["source_locator"], "record_id", "quarantine",
                           r.get("raw_value", ""), cgid, "R-DEDUP-003",
                           formula="same_id_conflicting_value_quarantined", status="CONFLICT")
                if args.keep_conflicts_in_table:
                    retained_rows.append(r)
                else:
                    quarantined_rows.append({
                        "input_uid": r["input_uid"],
                        "record_id": r["record_id"],
                        "source_file": r["source_file"],
                        "table_id": r["table_id"],
                        "source_line": r["source_line"],
                        "source_locator": r["source_locator"],
                        "quarantine_reason": f"same_id_conflict:{cgid}",
                        "conflict_group_id": cgid,
                        "uncertainty_tags": r["uncertainty_tags"],
                        "standardized_preview": {
                            "entity_std": r.get("entity_std"),
                            "metric_std": r.get("metric_std"),
                            "raw_value": r.get("raw_value"),
                            "unit_raw": r.get("unit_raw"),
                            "value_std": r.get("value_std"),
                            "unit_std": r.get("unit_std"),
                            "context_signature": r.get("context_signature"),
                        },
                    })

    # Step D2: Group remaining candidates by (layout, context_signature, entity_std, metric_std)
    custom_dedup_keys = cfg.get("dedup_keys") or case_brief.get("dedup_keys_override") or []
    by_context_key = defaultdict(list)
    for r in candidates_after_id:
        if custom_dedup_keys:
            k_tuple = tuple(str(r.get(k, "")).strip().lower() for k in custom_dedup_keys) + (r["context_signature"],)
        elif r["layout"] == "long":
            k_tuple = ("long", r["context_signature"], r["entity_std"].lower(), r["metric_std"].lower())
        else:
            k_tuple = ("wide", r["context_signature"], r["entity_std"].lower())
        # Do not group rows that lack entity and metric completely unless identical raw_value
        if r["layout"] == "long" and not r["entity_std"] and not r["metric_std"]:
            k_tuple = ("anon", r["input_uid"])
        by_context_key[k_tuple].append(r)

    for k_tuple, grp in by_context_key.items():
        if len(grp) == 1:
            retained_rows.append(grp[0])
            continue
        first = grp[0]
        all_agree = all(rows_quant_agree(first, o) for o in grp[1:])
        if all_agree:
            merge_seq[0] += 1
            raw_identical = all(
                o.get("raw_value") == first.get("raw_value") and o.get("unit_raw") == first.get("unit_raw")
                for o in grp[1:]
            )
            rule_id = "R-DEDUP-001" if raw_identical else "R-DEDUP-002"
            absorbed = [o["input_uid"] for o in grp[1:]]
            first["merged_from"].extend(absorbed)
            if rule_id not in first["applied_rules"]:
                first["applied_rules"].append(rule_id)
            deduped_uids.update(absorbed)
            merge_log.append({
                "merge_group_id": f"MRG-{merge_seq[0]:04d}",
                "rule_id": rule_id,
                "match_basis": "same_source_context_entity_metric_agreeing_standardized_value",
                "canonical_input_uid": first["input_uid"],
                "canonical_record_id": first["record_id"],
                "canonical_locator": first["source_locator"],
                "absorbed_input_uids": absorbed,
                "absorbed_locators": [o["source_locator"] for o in grp[1:]],
                "context_signature": first["context_signature"],
            })
            for o in grp[1:]:
                log_change(o["input_uid"], o["record_id"], o["source_locator"], "*", "merged_into",
                           o.get("raw_value", ""), first["input_uid"], rule_id,
                           formula=f"merged_duplicate_into:{first['input_uid']}", status="MERGED")
            retained_rows.append(first)
        else:
            # Same source + same experimental context + conflicting standardized values -> QUARANTINE!
            conflict_seq[0] += 1
            cgid = f"CNF-{conflict_seq[0]:04d}"
            conflict_groups.append({
                "conflict_group_id": cgid,
                "rule_id": "R-DEDUP-003",
                "decision": "DO_NOT_MERGE",
                "reason": "Same source/context/entity/metric has conflicting standardized values or qualifiers",
                "records": [
                    {
                        "input_uid": r["input_uid"],
                        "record_id": r["record_id"],
                        "source_locator": r["source_locator"],
                        "entity_std": r.get("entity_std"),
                        "metric_std": r.get("metric_std"),
                        "context_signature": r.get("context_signature"),
                        "raw_value": r.get("raw_value"),
                        "unit_raw": r.get("unit_raw"),
                        "value_std": r.get("value_std"),
                        "unit_std": r.get("unit_std"),
                    }
                    for r in grp
                ],
            })
            for r in grp:
                if "[CONFLICT_IN_SOURCE]" not in r["uncertainty_tags"]:
                    r["uncertainty_tags"].append("[CONFLICT_IN_SOURCE]")
                if "R-DEDUP-003" not in r["applied_rules"]:
                    r["applied_rules"].append("R-DEDUP-003")
                r["qc_status"] = "CONFLICT_IN_SOURCE"
                r["conflict_group_id"] = cgid
                log_change(r["input_uid"], r["record_id"], r["source_locator"], "value_std", "quarantine",
                           r.get("raw_value", ""), cgid, "R-DEDUP-003",
                           formula="same_context_conflicting_value_quarantined", status="CONFLICT")
                if args.keep_conflicts_in_table:
                    retained_rows.append(r)
                else:
                    quarantined_rows.append({
                        "input_uid": r["input_uid"],
                        "record_id": r["record_id"],
                        "source_file": r["source_file"],
                        "table_id": r["table_id"],
                        "source_line": r["source_line"],
                        "source_locator": r["source_locator"],
                        "quarantine_reason": f"same_context_conflict:{cgid}",
                        "conflict_group_id": cgid,
                        "uncertainty_tags": r["uncertainty_tags"],
                        "standardized_preview": {
                            "entity_std": r.get("entity_std"),
                            "metric_std": r.get("metric_std"),
                            "raw_value": r.get("raw_value"),
                            "unit_raw": r.get("unit_raw"),
                            "value_std": r.get("value_std"),
                            "unit_std": r.get("unit_std"),
                            "context_signature": r.get("context_signature"),
                        },
                    })

    # Step D3: Log distinct-context records sharing (entity_std, metric_std) as protected (R-DEDUP-004)
    by_ent_met = defaultdict(list)
    for r in retained_rows:
        if r.get("entity_std"):
            by_ent_met[(r["entity_std"].lower(), r.get("metric_std", "").lower())].append(r)
    for (ent_k, met_k), grp in sorted(by_ent_met.items()):
        unique_ctx = {r["context_signature"] for r in grp}
        if len(grp) > 1 and len(unique_ctx) > 1:
            rule_usage["R-DEDUP-004"] += 1
            preserved_distinct.append({
                "rule_id": "R-DEDUP-004",
                "decision": "PRESERVED_DISTINCT_CONTEXT",
                "entity_std": grp[0]["entity_std"],
                "metric_std": grp[0].get("metric_std", ""),
                "record_count": len(grp),
                "input_uids": [r["input_uid"] for r in grp],
                "context_signatures": [r["context_signature"] for r in grp],
            })

    # Preserve deterministic original input ordering in retained_rows
    uid_order = {rec["input_uid"]: idx for idx, rec in enumerate(input_records)}
    retained_rows.sort(key=lambda r: uid_order.get(r["input_uid"], 10**9))

    # Verify Accountability Conservation Invariant
    input_count = len(input_records)
    retained_count = len(retained_rows)
    deduped_count = len(deduped_uids)
    quarantined_count = len(quarantined_rows)
    conservation_ok = (input_count == retained_count + deduped_count + quarantined_count)

    # Build Human-Review Queue (all quarantined rows + all retained rows with non-OK qc_status)
    human_review_queue = []
    for qr in quarantined_rows:
        human_review_queue.append({
            "severity": "HIGH",
            "bucket": "quarantined",
            "input_uid": qr["input_uid"],
            "record_id": qr["record_id"],
            "source_locator": qr["source_locator"],
            "reason": qr["quarantine_reason"],
            "uncertainty_tags": qr["uncertainty_tags"],
        })
    for rr in retained_rows:
        if rr.get("qc_status") != "OK" or rr.get("uncertainty_tags"):
            sev = "MEDIUM" if rr.get("qc_status") == "MISSING" else "HIGH"
            human_review_queue.append({
                "severity": sev,
                "bucket": "retained_flagged",
                "input_uid": rr["input_uid"],
                "record_id": rr["record_id"],
                "source_locator": rr["source_locator"],
                "reason": rr.get("qc_status"),
                "raw_value": rr.get("raw_value"),
                "unit_raw": rr.get("unit_raw"),
                "uncertainty_tags": rr.get("uncertainty_tags", []),
            })

    # -----------------------------------------------------------------------
    # Export Outputs
    # -----------------------------------------------------------------------
    # 1. cleaned_dataset.json
    cleaned_json_path = os.path.join(args.output_dir, "cleaned_dataset.json")
    cleaned_payload = {
        "case_id": case_brief["case_id"],
        "generated_at": utc_now_iso(),
        "rulebook_version": rules.get("schema_version", "1.0.0"),
        "accountability": {
            "input_rows": input_count,
            "retained_rows": retained_count,
            "logged_deduped_rows": deduped_count,
            "logged_quarantined_rows": quarantined_count,
            "conservation_ok": conservation_ok,
        },
        "records": retained_rows,
    }
    with open(cleaned_json_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cleaned_payload, f, indent=2, ensure_ascii=False)

    # 2. cleaned_dataset.csv (flat deterministic columns)
    cleaned_csv_path = os.path.join(args.output_dir, "cleaned_dataset.csv")
    has_long = any(r["layout"] == "long" for r in retained_rows)
    has_wide = any(r["layout"] == "wide" for r in retained_rows)
    if has_long and not has_wide:
        base_cols = [
            "record_id", "input_uid", "source_file", "table_id", "source_line", "source_locator",
            "source_id", "doi", "page", "sample_id", "entity_raw", "entity_std",
            "metric_raw", "metric_std", "condition", "method", "context_signature",
            "raw_value", "value_type", "qualifier_op", "value_num", "error_num", "error_type",
            "range_low", "range_high", "unit_raw", "unit_std", "value_std", "error_std",
            "range_low_std", "range_high_std", "conversion_formula", "conversion_factor",
            "conversion_offset", "conversion_rule_id", "missing_reason", "qc_status",
            "uncertainty_tags", "applied_rules", "merged_from",
        ]
        extra_cols = sorted({k for r in retained_rows for k in r.get("extra_unmapped", {}).keys()})
        csv_cols = base_cols + extra_cols
        with open(cleaned_csv_path, "w", encoding="utf-8", newline="\n") as f:
            writer = csv.DictWriter(f, fieldnames=csv_cols, lineterminator="\n")
            writer.writeheader()
            for r in retained_rows:
                row_out = {}
                for c in base_cols:
                    v = r.get(c)
                    if isinstance(v, list):
                        row_out[c] = "; ".join(str(x) for x in v)
                    elif v is None:
                        row_out[c] = ""
                    else:
                        row_out[c] = v
                for ec in extra_cols:
                    row_out[ec] = r.get("extra_unmapped", {}).get(ec, "")
                writer.writerow(row_out)
    else:
        # Wide or mixed layout CSV flattening
        meas_keys = sorted({mk for r in retained_rows for mk in r.get("wide_measurements", {}).keys()})
        base_cols = [
            "record_id", "input_uid", "source_file", "table_id", "source_line", "source_locator",
            "source_id", "doi", "entity_raw", "entity_std", "condition", "method", "sample_id",
            "context_signature",
        ]
        meas_cols = []
        for mk in meas_keys:
            meas_cols.extend([f"{mk}__raw", f"{mk}__value_std", f"{mk}__unit_std", f"{mk}__error_std", f"{mk}__qualifier", f"{mk}__status"])
        tail_cols = ["qc_status", "uncertainty_tags", "applied_rules", "merged_from"]
        csv_cols = base_cols + meas_cols + tail_cols
        with open(cleaned_csv_path, "w", encoding="utf-8", newline="\n") as f:
            writer = csv.DictWriter(f, fieldnames=csv_cols, lineterminator="\n")
            writer.writeheader()
            for r in retained_rows:
                row_out = {c: ("" if r.get(c) is None else r.get(c)) for c in base_cols}
                for mk in meas_keys:
                    wm = r.get("wide_measurements", {}).get(mk, {})
                    row_out[f"{mk}__raw"] = wm.get("raw_value", "")
                    row_out[f"{mk}__value_std"] = "" if wm.get("value_std") is None else wm.get("value_std")
                    row_out[f"{mk}__unit_std"] = wm.get("unit_std") or ""
                    row_out[f"{mk}__error_std"] = "" if wm.get("error_std") is None else wm.get("error_std")
                    row_out[f"{mk}__qualifier"] = wm.get("qualifier_op") or ""
                    row_out[f"{mk}__status"] = wm.get("status") or ""
                row_out["qc_status"] = r.get("qc_status", "")
                row_out["uncertainty_tags"] = "; ".join(r.get("uncertainty_tags", []))
                row_out["applied_rules"] = "; ".join(r.get("applied_rules", []))
                row_out["merged_from"] = "; ".join(r.get("merged_from", []))
                writer.writerow(row_out)

    # 3. transformation_log.json
    trans_log_path = os.path.join(args.output_dir, "transformation_log.json")
    trans_payload = {
        "case_id": case_brief["case_id"],
        "generated_at": utc_now_iso(),
        "rulebook_version": rules.get("schema_version", "1.0.0"),
        "locale_applied": locale,
        "accountability": {
            "input_rows": input_count,
            "retained_rows": retained_count,
            "logged_deduped_rows": deduped_count,
            "logged_quarantined_rows": quarantined_count,
            "conservation_ok": conservation_ok,
        },
        "field_mapping": field_mapping_ledger,
        "unmapped_fields": unmapped_fields_set,
        "rule_usage_counts": dict(rule_usage),
        "merge_log": merge_log,
        "preserved_distinct_contexts": preserved_distinct,
        "cell_changes": cell_changes,
    }
    with open(trans_log_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(trans_payload, f, indent=2, ensure_ascii=False)

    # 4. quarantined_records.json
    quarantine_path = os.path.join(args.output_dir, "quarantined_records.json")
    quarantine_payload = {
        "case_id": case_brief["case_id"],
        "generated_at": utc_now_iso(),
        "quarantined_row_count": quarantined_count,
        "conflict_group_count": len(conflict_groups),
        "human_review_item_count": len(human_review_queue),
        "quarantined_rows": quarantined_rows,
        "conflict_groups": conflict_groups,
        "human_review_queue": human_review_queue,
    }
    with open(quarantine_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(quarantine_payload, f, indent=2, ensure_ascii=False)

    # 5. cleaning_report.md
    if input_count == 0:
        run_status = "empty_input"
    elif conflict_groups or quarantined_rows or any(rr.get("qc_status") not in ("OK", "MISSING") for rr in retained_rows):
        run_status = "partial_success_with_human_review_items"
    else:
        run_status = "success"

    fm_lines = ["| Table | Raw Column | Canonical Field | Header Unit | Basis | Rule ID |", "|---|---|---|---|---|---|"]
    for fm in field_mapping_ledger[:80]:
        fm_lines.append(
            f"| `{fm['table_id']}` | `{fm['raw_column']}` | `{fm['canonical_field']}` | "
            f"`{fm.get('header_unit') or '-'}` | {fm['mapping_basis']} | `{fm['rule_id']}` |"
        )
    unit_changes = [c for c in cell_changes if c["rule_id"] in ("R-UNIT-001", "R-UNIT-002", "R-UNIT-003", "R-UNIT-004")]
    uc_lines = ["| Change ID | Locator | Raw Value | Cleaned Value | Formula / Reason | Rule ID | Status |", "|---|---|---|---|---|---|---|"]
    for c in unit_changes[:80]:
        uc_lines.append(
            f"| `{c['change_id']}` | `{c['source_locator']}` | `{c['raw_value']}` | `{c['cleaned_value']}` | "
            f"{c.get('formula') or '-'} | `{c['rule_id']}` | `{c['status']}` |"
        )
    if len(uc_lines) == 2:
        uc_lines.append("| - | - | - | - | No unit conversions required | - | - |")

    dedup_lines = []
    for mg in merge_log:
        dedup_lines.append(
            f"- **{mg['merge_group_id']}** (`{mg['rule_id']}`): Kept `{mg['canonical_input_uid']}` ({mg['canonical_locator']}); "
            f"absorbed `{mg['absorbed_input_uids']}`."
        )
    for cg in conflict_groups:
        dedup_lines.append(
            f"- **{cg['conflict_group_id']}** (`{cg['rule_id']}`, `DO_NOT_MERGE`): {cg['reason']} "
            f"({[r['source_locator'] for r in cg['records']]})."
        )
    if not dedup_lines:
        dedup_lines.append("- No duplicate merges or same-context conflicts detected.")

    hr_lines = ["| Severity | Bucket | Locator | Reason | Uncertainty Tags |", "|---|---|---|---|---|"]
    for item in human_review_queue[:100]:
        hr_lines.append(
            f"| `{item['severity']}` | `{item['bucket']}` | `{item['source_locator']}` | "
            f"`{item['reason']}` | `{', '.join(item.get('uncertainty_tags', []))}` |"
        )
    if len(hr_lines) == 2:
        hr_lines.append("| - | - | - | None | All records clean |")

    report_ctx = {
        "CASE_ID": case_brief["case_id"],
        "RUN_STATUS": run_status,
        "RULEBOOK_VERSION": rules.get("schema_version", "1.0.0"),
        "GENERATED_AT": utc_now_iso(),
        "INPUT_FILES_COUNT": len({t["source_file"] for t in extracted.get("tables_summary", [])}),
        "INPUT_ROWS": input_count,
        "RETAINED_ROWS": retained_count,
        "DEDUPED_ROWS": deduped_count,
        "QUARANTINED_ROWS": quarantined_count,
        "CONSERVATION_CHECK": "PASS" if conservation_ok else "FAIL",
        "ENCODING_SUMMARY": f"Mojibake cells profiled: {profile['summary'].get('total_mojibake_cells', 0)}; replacement chars: {profile['summary'].get('total_replacement_char_cells', 0)}",
        "LOCALE_SUMMARY": f"Applied locale mode: `{locale}`",
        "MISSING_SENTINELS_SUMMARY": f"Normalized missing cells: {sum(1 for c in cell_changes if c['status'] == 'MISSING_SENTINEL')}",
        "COMPOUND_CELLS_SUMMARY": f"Decomposed compound cells: {sum(rule_usage[r] for r in ('R-CMP-001', 'R-CMP-002', 'R-CMP-003', 'R-CMP-004'))}",
        "UNIT_HETEROGENEITY_SUMMARY": f"Unit actions logged: {len(unit_changes)} (unconvertible: {sum(1 for c in unit_changes if c['status'] == 'UNCONVERTIBLE')})",
        "FIELD_MAPPING_TABLE": "\n".join(fm_lines),
        "UNMAPPED_FIELDS": ", ".join(f"`{u}`" for u in unmapped_fields_set) if unmapped_fields_set else "None",
        "UNIT_CONVERSION_LEDGER": "\n".join(uc_lines),
        "MERGED_GROUPS_COUNT": len(merge_log),
        "DISTINCT_PROTECTED_COUNT": len(preserved_distinct),
        "CONFLICT_GROUPS_COUNT": len(conflict_groups),
        "CONFLICT_ROWS_COUNT": sum(len(cg["records"]) for cg in conflict_groups),
        "DEDUP_AND_CONFLICT_SUMMARY": "\n".join(dedup_lines),
        "HUMAN_REVIEW_REGISTER": "\n".join(hr_lines),
    }
    report_md = render_report(args.template, report_ctx)
    report_path = os.path.join(args.output_dir, "cleaning_report.md")
    with open(report_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(report_md)

    # 6. Optional Stage-2 Early Checkpoint result.json
    if args.init_checkpoint:
        ckpt_dir = os.path.dirname(os.path.abspath(args.init_checkpoint))
        os.makedirs(ckpt_dir, exist_ok=True)
        sources_list = [
            {
                "source_file": t["source_file"],
                "table_id": t["table_id"],
                "format": t["format"],
                "row_count": t["row_count"],
            }
            for t in extracted.get("tables_summary", [])
        ]
        result_obj = {
            "case_id": case_brief["case_id"],
            "status": "partial" if run_status != "success" else "success",
            "status_detail": run_status,
            "generated_at": utc_now_iso(),
            "checkpoint_stage": "stage2_standardized",
            "accountability": cleaned_payload["accountability"],
            "deliverables": {
                "cleaned_dataset_csv": "cleaned_dataset.csv",
                "cleaned_dataset_json": "cleaned_dataset.json",
                "transformation_log": "transformation_log.json",
                "quarantined_records": "quarantined_records.json",
                "cleaning_report": "cleaning_report.md",
            },
            "sources": sources_list,
            "uncertainty": human_review_queue,
            "change_records": {
                "total_cell_changes": len(cell_changes),
                "rule_usage_counts": dict(rule_usage),
                "merge_groups": len(merge_log),
                "conflict_groups": len(conflict_groups),
                "preserved_distinct_contexts": len(preserved_distinct),
                "log_file": "transformation_log.json",
            },
        }
        # Populate every required output_contract field cleanly without fabricating data
        for req_f in case_brief.get("output_contract_required_fields", []):
            if req_f in result_obj:
                continue
            low_f = req_f.lower()
            if "clean" in low_f and ("data" in low_f or "record" in low_f or "table" in low_f):
                result_obj[req_f] = retained_rows
            elif "quarantine" in low_f or "conflict" in low_f or "review" in low_f or "anomal" in low_f:
                result_obj[req_f] = {
                    "quarantined_rows": quarantined_rows,
                    "conflict_groups": conflict_groups,
                    "human_review_queue": human_review_queue,
                }
            elif "change" in low_f or "log" in low_f or "audit" in low_f or "transform" in low_f:
                result_obj[req_f] = {
                    "rule_usage_counts": dict(rule_usage),
                    "merge_log": merge_log,
                    "cell_changes": cell_changes,
                }
            elif "field" in low_f or "schema" in low_f or "map" in low_f:
                result_obj[req_f] = {
                    "field_mapping": field_mapping_ledger,
                    "unmapped_fields": unmapped_fields_set,
                }
            elif "dedup" in low_f or "merge" in low_f:
                result_obj[req_f] = {
                    "merge_log": merge_log,
                    "preserved_distinct_contexts": preserved_distinct,
                    "conflict_groups": conflict_groups,
                }
            elif "summary" in low_f or "report" in low_f or "answer" in low_f:
                result_obj[req_f] = (
                    f"Standardized {input_count} input records -> {retained_count} retained, "
                    f"{deduped_count} duplicate extractions merged, {quarantined_count} quarantined; "
                    f"{len(human_review_queue)} items flagged for human review. See cleaning_report.md."
                )
            else:
                result_obj[req_f] = {
                    "status": "populated_from_deterministic_pipeline",
                    "accountability": cleaned_payload["accountability"],
                    "reference_artifact": "cleaning_report.md",
                }
        with open(args.init_checkpoint, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result_obj, f, indent=2, ensure_ascii=False)

    print(
        f"[STANDARDIZE OK] case_id={case_brief['case_id']} input={input_count} "
        f"retained={retained_count} deduped={deduped_count} quarantined={quarantined_count} "
        f"conservation={'PASS' if conservation_ok else 'FAIL'} changes={len(cell_changes)} "
        f"review_items={len(human_review_queue)}"
    )


if __name__ == "__main__":
    main()
