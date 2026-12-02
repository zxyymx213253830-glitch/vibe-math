#!/usr/bin/env python3
"""Script 2: Deterministic Symbolic, Dimensional, Numerical & Symbol-Audit Engine.

Supports:
  1. Algebraic identity & step-by-step derivation verification (step_i -> step_{i+1}:
     algebraic equivalence, rearrangement, differentiation, integration, substitution,
     asymptotic approximation, and inequalities) with concrete counterexample witnesses.
  2. Exact 7-SI dimensional / unit homogeneity analysis (M, L, T, I, Theta, N, J)
     catching mismatched additive terms, mismatched LHS/RHS, and non-dimensionless
     transcendental arguments.
  3. Deterministic numerical substitution & order-of-magnitude verification (never
     silently zero-filling missing variables).
  4. Limiting & boundary-case checks (x -> 0, x -> inf, finite limits).
  5. Symbol table completeness, overloading, provenance-tier, and unstated domain /
     regularity assumption auditing ([ASSUMPTION_UNSTATED]).

Uses SymPy when installed and degrades cleanly to a pure-Python stdlib safe AST
numerical + exact-rational dimensional engine when SymPy is unavailable or --no-sympy
is passed.
"""
from __future__ import annotations

import argparse
import ast
import cmath
import json
import math
import random
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Canonical Symbol & LaTeX -> Expression Translator (Pure Python, No ANTLR)
# ---------------------------------------------------------------------------

GREEK_MAP: Dict[str, str] = {
    "\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma", "\u03b4": "delta",
    "\u03b5": "epsilon", "\u03f5": "epsilon", "\u03b6": "zeta", "\u03b7": "eta",
    "\u03b8": "theta", "\u03d1": "theta", "\u03b9": "iota", "\u03ba": "kappa",
    "\u03bb": "lambda_", "\u03bc": "mu", "\u00b5": "mu", "\u03bd": "nu",
    "\u03be": "xi", "\u03c0": "pi", "\u03c1": "rho", "\u03c3": "sigma",
    "\u03c4": "tau", "\u03c5": "upsilon", "\u03c6": "phi", "\u03d5": "phi",
    "\u03c7": "chi", "\u03c8": "psi", "\u03c9": "omega",
    "\u0393": "Gamma", "\u0394": "Delta", "\u0398": "Theta", "\u039b": "Lambda",
    "\u039e": "Xi", "\u03a0": "Pi", "\u03a3": "Sigma", "\u03a6": "Phi",
    "\u03a8": "Psi", "\u03a9": "Omega", "\u210f": "hbar", "\u2113": "ell",
}

LATEX_GREEK_NAMES = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta",
    "theta", "vartheta", "iota", "kappa", "lambda", "mu", "nu", "xi", "pi",
    "rho", "sigma", "tau", "upsilon", "phi", "varphi", "chi", "psi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon",
    "Phi", "Psi", "Omega", "hbar", "ell", "infty",
}

MATH_FUNCS = {
    "sin", "cos", "tan", "cot", "sec", "csc",
    "sinh", "cosh", "tanh",
    "asin", "acos", "atan", "arcsin", "arccos", "arctan",
    "exp", "log", "ln", "log10", "log2", "sqrt", "abs", "Abs",
    "erf", "erfc", "max", "min", "Max", "Min",
    "diff", "integrate", "limit", "Derivative", "Integral",
}

CONSTANTS = {"pi", "E", "e", "oo", "inf"}


def canon_sym(sym: str) -> str:
    """Normalize LaTeX/Unicode symbol names to valid Python/SymPy identifiers."""
    s = (sym or "").strip().strip("$").strip()
    if not s:
        return ""
    for uch, name in GREEK_MAP.items():
        s = s.replace(uch, name)
    s = re.sub(r"\\(?:mathrm|mathbf|mathit|text|textrm|boldsymbol)\{([^}]*)\}", r"\1", s)
    # Handle decorations like \hat{x} -> x_hat
    for dec, suf in [
        ("hat", "_hat"), ("bar", "_bar"), ("overline", "_bar"),
        ("tilde", "_tilde"), ("vec", "_vec"), ("dot", "_dot"), ("ddot", "_ddot"),
    ]:
        s = re.sub(rf"\\{dec}\{{([^}}]+)\}}", rf"\1{suf}", s)
    s = s.replace(r"\lambda", "lambda_")
    s = s.replace(r"\varepsilon", "epsilon").replace(r"\varphi", "phi").replace(r"\vartheta", "theta")
    s = re.sub(r"\\([A-Za-z]+)", r"\1", s)
    # Collapse subscript braces: T_{c} -> T_c, x_{i,j} -> x_i_j
    s = re.sub(r"_\{([^}]+)\}", lambda m: "_" + re.sub(r"[^A-Za-z0-9]+", "_", m.group(1)).strip("_"), s)
    s = re.sub(r"\s+", "", s)
    if s == "lambda":
        s = "lambda_"
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def _read_brace_group(s: str, idx: int) -> Tuple[str, int]:
    """Read a {...} group starting at idx (skipping leading whitespace); return (content, next_idx)."""
    n = len(s)
    while idx < n and s[idx].isspace():
        idx += 1
    if idx >= n:
        return "", idx
    if s[idx] != "{":
        # Single token (e.g. \frac 1 2 or \sqrt x or \alpha)
        if s[idx] == "\\":
            m = re.match(r"\\[A-Za-z]+", s[idx:])
            if m:
                return m.group(0), idx + len(m.group(0))
        return s[idx], idx + 1
    depth = 0
    start = idx + 1
    i = idx
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return s[start:], n


def _replace_frac_and_sqrt(s: str) -> str:
    """Recursively expand \\frac{a}{b}, \\sqrt[n]{a}, \\sqrt{a}, and decorations."""
    out: List[str] = []
    i = 0
    n = len(s)
    while i < n:
        if s.startswith("\\frac", i) or s.startswith("\\dfrac", i) or s.startswith("\\tfrac", i):
            cmd_len = 5 if s.startswith("\\frac", i) else 6
            num, j = _read_brace_group(s, i + cmd_len)
            den, k = _read_brace_group(s, j)
            num_r = _replace_frac_and_sqrt(num)
            den_r = _replace_frac_and_sqrt(den)
            out.append(f"(({num_r})/({den_r}))")
            i = k
            continue
        if s.startswith("\\sqrt", i):
            j = i + 5
            while j < n and s[j].isspace():
                j += 1
            root_idx = None
            if j < n and s[j] == "[":
                end_b = s.find("]", j + 1)
                if end_b != -1:
                    root_idx = _replace_frac_and_sqrt(s[j + 1:end_b])
                    j = end_b + 1
            arg, k = _read_brace_group(s, j)
            arg_r = _replace_frac_and_sqrt(arg)
            if root_idx:
                out.append(f"(({arg_r})**(1/({root_idx})))")
            else:
                out.append(f"sqrt({arg_r})")
            i = k
            continue
        matched_dec = False
        for dec, suf in [
            ("hat", "_hat"), ("bar", "_bar"), ("overline", "_bar"),
            ("tilde", "_tilde"), ("vec", "_vec"), ("dot", "_dot"), ("ddot", "_ddot"),
        ]:
            tok = "\\" + dec
            if s.startswith(tok, i) and (i + len(tok) >= n or not s[i + len(tok)].isalpha()):
                arg, k = _read_brace_group(s, i + len(tok))
                out.append(f"{canon_sym(arg)}{suf}")
                i = k
                matched_dec = True
                break
        if matched_dec:
            continue
        # Strip wrapper macros \mathrm{...}, \mathbf{...}, \mathit{...}, \boldsymbol{...}
        matched_wrap = False
        for wrap in ("mathrm", "mathbf", "mathit", "boldsymbol", "operatorname"):
            tok = "\\" + wrap
            if s.startswith(tok, i) and (i + len(tok) >= n or not s[i + len(tok)].isalpha()):
                arg, k = _read_brace_group(s, i + len(tok))
                out.append(_replace_frac_and_sqrt(arg))
                i = k
                matched_wrap = True
                break
        if matched_wrap:
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def _insert_implicit_mul(expr: str) -> str:
    """Insert explicit * between adjacent math tokens where implicit multiplication is meant."""
    token_re = re.compile(
        r"(?:\d+\.\d+|\d+)(?:[eE][+-]?\d+)?|[A-Za-z_][A-Za-z0-9_]*|\*\*|<=|>=|==|!=|[+\-*/^(),<>=]"
    )
    tokens = token_re.findall(expr)
    if not tokens:
        return expr

    def _kind(tok: str) -> str:
        if re.fullmatch(r"(?:\d+\.\d+|\d+)(?:[eE][+-]?\d+)?", tok):
            return "NUM"
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", tok):
            return "FUNC" if tok in MATH_FUNCS else "ID"
        return tok

    # First handle bare trig/log application like "sin x" or "exp x" -> "sin(x)"
    fixed: List[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _kind(tok) == "FUNC" and i + 1 < len(tokens) and tokens[i + 1] != "(":
            # Grab next atom (and optional **power)
            nxt = tokens[i + 1]
            if _kind(nxt) in ("ID", "NUM"):
                fixed.extend([tok, "(", nxt, ")"])
                i += 2
                continue
        fixed.append(tok)
        i += 1

    out: List[str] = []
    for idx, tok in enumerate(fixed):
        if idx > 0:
            prev = fixed[idx - 1]
            pk, ck = _kind(prev), _kind(tok)
            need_mul = False
            if pk == "NUM" and ck in ("ID", "FUNC", "("):
                need_mul = True
            elif pk == ")" and ck in ("(", "ID", "FUNC", "NUM"):
                need_mul = True
            elif pk == "ID" and ck in ("(", "ID", "FUNC", "NUM"):
                need_mul = True
            if need_mul:
                out.append("*")
        out.append(tok)
    return "".join(out)


def latex_to_python_expr(raw: str) -> str:
    """Convert LaTeX or plain mathematical expression into clean Python/SymPy syntax."""
    s = (raw or "").strip().strip("$").strip()
    if not s:
        return ""

    # Normalize Unicode symbols & operators
    for uch, name in GREEK_MAP.items():
        s = s.replace(uch, " " + name + " ")
    for uch, rep in [
        ("\u2212", "-"), ("\u2013", "-"), ("\u00d7", "*"), ("\u00b7", "*"),
        ("\u22c5", "*"), ("\u00f7", "/"), ("\u2264", "<="), ("\u2265", ">="),
        ("\u2260", "!="), ("\u221e", "oo"), ("\u00b2", "**2"), ("\u00b3", "**3"),
    ]:
        s = s.replace(uch, rep)

    # Remove non-semantic layout macros
    s = re.sub(r"\\label\{[^}]*\}|\\tag\{[^}]*\}", "", s)
    s = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg|quad|qquad|displaystyle)\b", " ", s)
    s = re.sub(r"\\[,;:! ]", " ", s)
    s = s.replace(r"\{", "(").replace(r"\}", ")")

    # Expand \frac, \sqrt, decorations, \mathrm
    s = _replace_frac_and_sqrt(s)

    # Replace standard LaTeX operators
    for cmd, rep in [
        (r"\cdot", "*"), (r"\times", "*"), (r"\div", "/"),
        (r"\le", "<="), (r"\leq", "<="), (r"\ge", ">="), (r"\geq", ">="),
        (r"\ne", "!="), (r"\neq", "!="), (r"\infty", "oo"),
        (r"\ln", "ln"), (r"\log", "log"), (r"\exp", "exp"),
        (r"\arcsin", "asin"), (r"\arccos", "acos"), (r"\arctan", "atan"),
        (r"\sin", "sin"), (r"\cos", "cos"), (r"\tan", "tan"),
        (r"\sinh", "sinh"), (r"\cosh", "cosh"), (r"\tanh", "tanh"),
        (r"\abs", "abs"), (r"\max", "max"), (r"\min", "min"),
        (r"\lambda", "lambda_"), (r"\varepsilon", "epsilon"),
        (r"\varphi", "phi"), (r"\vartheta", "theta"),
    ]:
        s = re.sub(re.escape(cmd) + r"(?![A-Za-z])", " " + rep + " ", s)

    # Remaining Greek backslash commands \alpha -> alpha
    s = re.sub(r"\\([A-Za-z]+)", lambda m: " " + (m.group(1) + "_" if m.group(1) == "lambda" else m.group(1)) + " ", s)

    # Handle trig powers like sin^2(x) or sin^{2}(x) -> (sin(x))**2
    s = re.sub(
        r"\b(sin|cos|tan|sinh|cosh|tanh)\s*\^\s*(?:\{([^}]+)\}|(\d+))\s*\(([^()]+)\)",
        lambda m: f"({m.group(1)}({m.group(4)}))**({m.group(2) or m.group(3)})",
        s,
    )

    # Normalize subscripts into identifier characters: T_{c} -> T_c, x_0 -> x_0
    s = re.sub(
        r"([A-Za-z][A-Za-z0-9]*)\s*_\s*\{([^}]+)\}",
        lambda m: m.group(1) + "_" + re.sub(r"[^A-Za-z0-9]+", "_", m.group(2)).strip("_"),
        s,
    )
    s = re.sub(r"([A-Za-z][A-Za-z0-9]*)\s*_\s*([A-Za-z0-9]+)", r"\1_\2", s)

    # Convert e^{...} -> exp(...) with brace-depth matching
    idx_e = 0
    while True:
        m_e = re.search(r"(?<![A-Za-z0-9_])e\s*\^\s*\{", s[idx_e:])
        if not m_e:
            break
        abs_start = idx_e + m_e.start()
        brace_pos = idx_e + m_e.end() - 1
        grp, nxt = _read_brace_group(s, brace_pos)
        rep = f"exp({grp})"
        s = s[:abs_start] + rep + s[nxt:]
        idx_e = abs_start + len(rep)

    # Convert ^{...} -> **(...) and ^x -> **x
    while "^{" in s:
        idx = s.find("^{")
        grp, nxt = _read_brace_group(s, idx + 1)
        s = s[:idx] + f"**({grp})" + s[nxt:]
    s = re.sub(r"\^([A-Za-z0-9_.]+)", r"**(\1)", s)
    s = s.replace("^", "**")

    # Convert remaining braces to parentheses
    s = s.replace("{", "(").replace("}", ")")
    # Convert |...| (simple non-nested) -> abs(...)
    s = re.sub(r"\|([^|]+)\|", r"abs(\1)", s)

    # Handle relations cleanly by translating each side independently
    for rel in ("<=", ">=", "!=", "==", "=", "<", ">"):
        if rel in s:
            parts = s.split(rel, 1)
            if rel == "=" and (parts[0].endswith(("!", "<", ">", "=")) or parts[1].startswith("=")):
                continue
            lhs = _insert_implicit_mul(parts[0].strip())
            rhs = _insert_implicit_mul(parts[1].strip())
            return f"{lhs} {rel} {rhs}"

    return _insert_implicit_mul(s.strip())


def split_relation(expr_py: str) -> Tuple[str, Optional[str], Optional[str]]:
    """Split 'LHS = RHS' or 'LHS <= RHS' into (lhs, op, rhs), or (expr, None, None)."""
    for op in ("<=", ">=", "!=", "==", "=", "<", ">"):
        # Avoid splitting inside parentheses
        depth = 0
        i = 0
        n = len(expr_py)
        while i < n:
            ch = expr_py[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and expr_py.startswith(op, i):
                if op == "=" and (
                    (i > 0 and expr_py[i - 1] in "<>!=")
                    or (i + 1 < n and expr_py[i + 1] == "=")
                ):
                    i += 1
                    continue
                if op in ("<", ">") and i + 1 < n and expr_py[i + 1] == "=":
                    i += 1
                    continue
                return expr_py[:i].strip(), op, expr_py[i + len(op):].strip()
            i += 1
    return expr_py.strip(), None, None


# ---------------------------------------------------------------------------
# Safe Pure-Python AST Evaluator & AST Variable/Hazard Inspector
# ---------------------------------------------------------------------------

SAFE_MATH_FUNCS: Dict[str, Any] = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "cot": lambda x: 1.0 / math.tan(x),
    "sec": lambda x: 1.0 / math.cos(x),
    "csc": lambda x: 1.0 / math.sin(x),
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "asin": math.asin,
    "arcsin": math.asin,
    "acos": math.acos,
    "arccos": math.acos,
    "atan": math.atan,
    "arctan": math.atan,
    "exp": math.exp,
    "log": math.log,
    "ln": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "sqrt": math.sqrt,
    "abs": abs,
    "Abs": abs,
    "erf": math.erf,
    "erfc": math.erfc,
    "max": max,
    "Max": max,
    "min": min,
    "Min": min,
}

SAFE_CONSTS: Dict[str, float] = {
    "pi": math.pi,
    "E": math.e,
    "e": math.e,
    "oo": float("inf"),
    "inf": float("inf"),
}


def safe_ast_eval(expr_py: str, env: Dict[str, float]) -> float:
    """Safely evaluate a mathematical Python expression AST with zero raw eval()."""
    tree = ast.parse(expr_py, mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in env:
                return float(env[node.id])
            if node.id in SAFE_CONSTS:
                return SAFE_CONSTS[node.id]
            raise KeyError(f"Unbound symbol: {node.id}")
        if isinstance(node, ast.UnaryOp):
            v = _eval(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError(f"Unsupported unary op: {type(node.op).__name__}")
        if isinstance(node, ast.BinOp):
            lval = _eval(node.left)
            rval = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return lval + rval
            if isinstance(node.op, ast.Sub):
                return lval - rval
            if isinstance(node.op, ast.Mult):
                return lval * rval
            if isinstance(node.op, ast.Div):
                if rval == 0.0:
                    raise ZeroDivisionError("division by zero")
                return lval / rval
            if isinstance(node.op, ast.Pow):
                if lval < 0 and not float(rval).is_integer():
                    raise ValueError("negative base with fractional exponent in real domain")
                return lval ** rval
            raise ValueError(f"Unsupported binary op: {type(node.op).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_MATH_FUNCS:
                raise ValueError(f"Unsupported function call: {ast.dump(node.func)}")
            fn = SAFE_MATH_FUNCS[node.func.id]
            args = [_eval(a) for a in node.args]
            return float(fn(*args))
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    res = _eval(tree)
    if math.isnan(res):
        raise ValueError("Evaluated to NaN")
    return res


def extract_ast_free_symbols(expr_py: str) -> Set[str]:
    """Return all non-function, non-constant identifier names in a Python math expression."""
    lhs, op, rhs = split_relation(expr_py)
    parts = [lhs, rhs] if op and rhs is not None else [lhs]
    syms: Set[str] = set()
    for p in parts:
        if not p:
            continue
        try:
            tree = ast.parse(p, mode="eval")
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                if node.id not in MATH_FUNCS and node.id not in CONSTANTS:
                    syms.add(node.id)
    return syms


def detect_domain_hazards(expr_py: str, stated_assumptions: List[str]) -> List[Dict[str, str]]:
    """Inspect AST for denominators, logs, even roots, inverse trig lacking stated assumptions."""
    hazards: List[Dict[str, str]] = []
    assump_blob = " ".join(stated_assumptions).lower()
    lhs, op, rhs = split_relation(expr_py)
    parts = [lhs, rhs] if op and rhs is not None else [lhs]

    for p in parts:
        if not p:
            continue
        try:
            tree = ast.parse(p, mode="eval")
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                den_src = ast.unparse(node.right) if hasattr(ast, "unparse") else "denominator"
                # Ignore pure nonzero numeric constants like / 2
                if isinstance(node.right, ast.Constant) and isinstance(node.right.value, (int, float)) and node.right.value != 0:
                    continue
                den_clean = den_src.lower().replace(" ", "")
                covered = (
                    f"{den_clean}!=0" in assump_blob.replace(" ", "")
                    or f"{den_clean}>0" in assump_blob.replace(" ", "")
                    or f"{den_clean}\\ne0" in assump_blob.replace(" ", "")
                    or "nonzero" in assump_blob
                    or "non-zero" in assump_blob
                    or "positive" in assump_blob
                )
                if not covered:
                    hazards.append({
                        "tag": "[ASSUMPTION_UNSTATED]",
                        "kind": "nonzero_denominator",
                        "target": den_src,
                        "detail": f"Division by '{den_src}' requires explicit assumption '{den_src} != 0'.",
                    })
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                fname = node.func.id
                arg_src = (ast.unparse(node.args[0]) if (node.args and hasattr(ast, "unparse")) else "arg")
                arg_clean = arg_src.lower().replace(" ", "")
                if fname in ("log", "ln", "log10", "log2"):
                    if not (f"{arg_clean}>0" in assump_blob.replace(" ", "") or "positive" in assump_blob):
                        hazards.append({
                            "tag": "[ASSUMPTION_UNSTATED]",
                            "kind": "positive_log_argument",
                            "target": arg_src,
                            "detail": f"Logarithm argument '{arg_src}' requires '{arg_src} > 0' in the real domain.",
                        })
                elif fname == "sqrt":
                    if not (
                        f"{arg_clean}>=0" in assump_blob.replace(" ", "")
                        or f"{arg_clean}>0" in assump_blob.replace(" ", "")
                        or "non-negative" in assump_blob
                        or "nonnegative" in assump_blob
                        or "positive" in assump_blob
                    ):
                        hazards.append({
                            "tag": "[ASSUMPTION_UNSTATED]",
                            "kind": "nonnegative_radicand",
                            "target": arg_src,
                            "detail": f"Square root argument '{arg_src}' requires '{arg_src} >= 0' for real output.",
                        })
                elif fname in ("asin", "arcsin", "acos", "arccos"):
                    if not ("<=1" in assump_blob.replace(" ", "") or "[-1,1]" in assump_blob.replace(" ", "")):
                        hazards.append({
                            "tag": "[ASSUMPTION_UNSTATED]",
                            "kind": "bounded_inverse_trig",
                            "target": arg_src,
                            "detail": f"Inverse trig argument '{arg_src}' requires '|{arg_src}| <= 1'.",
                        })
    # Deduplicate
    seen = set()
    uniq = []
    for h in hazards:
        key = (h["kind"], h["target"])
        if key not in seen:
            seen.add(key)
            uniq.append(h)
    return uniq


# ---------------------------------------------------------------------------
# Exact 7-SI Dimensional Analysis Engine (M, L, T, I, Theta, N, J)
# ---------------------------------------------------------------------------

DIM_BASES = ("M", "L", "T", "I", "Theta", "N", "J")
DimVec = Tuple[Fraction, Fraction, Fraction, Fraction, Fraction, Fraction, Fraction]
DIM_ZERO: DimVec = (Fraction(0),) * 7


def _dv(M=0, L=0, T=0, I=0, Theta=0, N=0, J=0) -> DimVec:
    return (Fraction(M), Fraction(L), Fraction(T), Fraction(I), Fraction(Theta), Fraction(N), Fraction(J))


def dim_add(a: DimVec, b: DimVec) -> DimVec:
    return tuple(x + y for x, y in zip(a, b))  # type: ignore


def dim_sub(a: DimVec, b: DimVec) -> DimVec:
    return tuple(x - y for x, y in zip(a, b))  # type: ignore


def dim_scale(a: DimVec, k: Fraction) -> DimVec:
    return tuple(x * k for x in a)  # type: ignore


def dim_to_str(d: DimVec) -> str:
    parts = []
    for name, exp in zip(DIM_BASES, d):
        if exp != 0:
            parts.append(name if exp == 1 else f"{name}^{exp}")
    return " ".join(parts) if parts else "dimensionless (1)"


UNIT_TABLE: Dict[str, DimVec] = {
    # Abstract dimension symbols
    "M": _dv(M=1), "L": _dv(L=1), "T": _dv(T=1), "I": _dv(I=1),
    "Theta": _dv(Theta=1), "N": _dv(N=1), "J": _dv(J=1),
    # Dimensionless
    "1": DIM_ZERO, "dimensionless": DIM_ZERO, "rad": DIM_ZERO, "sr": DIM_ZERO, "unitless": DIM_ZERO, "%": DIM_ZERO,
    # SI base units
    "kg": _dv(M=1), "g": _dv(M=1), "mg": _dv(M=1),
    "m": _dv(L=1), "cm": _dv(L=1), "mm": _dv(L=1), "km": _dv(L=1), "nm": _dv(L=1), "um": _dv(L=1),
    "s": _dv(T=1), "ms": _dv(T=1), "us": _dv(T=1), "ns": _dv(T=1), "min": _dv(T=1), "h": _dv(T=1), "hr": _dv(T=1),
    "A": _dv(I=1), "mA": _dv(I=1),
    "K": _dv(Theta=1), "degK": _dv(Theta=1),
    "mol": _dv(N=1), "mmol": _dv(N=1),
    "cd": _dv(J=1),
    # Derived SI units
    "Hz": _dv(T=-1),
    "Newton": _dv(M=1, L=1, T=-2),
    "Joule": _dv(M=1, L=2, T=-2),
    "eV": _dv(M=1, L=2, T=-2),
    "keV": _dv(M=1, L=2, T=-2),
    "MeV": _dv(M=1, L=2, T=-2),
    "W": _dv(M=1, L=2, T=-3),
    "kW": _dv(M=1, L=2, T=-3),
    "Pa": _dv(M=1, L=-1, T=-2),
    "kPa": _dv(M=1, L=-1, T=-2),
    "MPa": _dv(M=1, L=-1, T=-2),
    "bar": _dv(M=1, L=-1, T=-2),
    "C": _dv(I=1, T=1),
    "V": _dv(M=1, L=2, T=-3, I=-1),
    "F": _dv(M=-1, L=-2, T=4, I=2),
    "Ohm": _dv(M=1, L=2, T=-3, I=-2),
    "S": _dv(M=-1, L=-2, T=3, I=2),
    "Wb": _dv(M=1, L=2, T=-2, I=-1),
    "Tesla": _dv(M=1, T=-2, I=-1),
    "H": _dv(M=1, L=2, T=-2, I=-2),
}


def parse_dimension_spec(spec: Any, prefer_si_units: bool = False) -> Optional[DimVec]:
    """Parse a dimension spec from dict {'L':1,'T':-2}, SI unit string 'J' / 'm/s^2', or abstract 'L*T^-2'."""
    if spec is None:
        return None
    if isinstance(spec, dict):
        vec = [Fraction(0)] * 7
        for i, base in enumerate(DIM_BASES):
            if base in spec:
                vec[i] = Fraction(str(spec[base]))
        return tuple(vec)  # type: ignore
    if isinstance(spec, str):
        s = spec.strip()
        if not s or s.upper() in ("[NOT_REPORTED]", "NOT_REPORTED", "UNKNOWN", "NONE"):
            return None
        if s.lower() in ("1", "dimensionless", "unitless", "rad", "sr"):
            return DIM_ZERO
        # Abstract dimension expressions explicitly contain M, L, or Theta (never standard SI unit symbols alone)
        has_abstract_base = bool(re.search(r"\b(M|L|Theta)\b", s))
        has_si_unit = bool(re.search(r"\b(kg|m|cm|mm|km|s|ms|mol|K|Pa|Hz|V|W|Ohm|eV|rad|bar|cd)\b", s))
        is_si_unit_expr = (prefer_si_units and not has_abstract_base) or (has_si_unit and not has_abstract_base)
        s_norm = s.replace("\u00b7", "*").replace("\u22c5", "*").replace("^", "**")
        # Insert * between space-separated unit tokens like "M L^2 T^-2" -> "M*L**2*T**-2"
        s_norm = re.sub(r"(?<=[A-Za-z0-9)])\s+(?=[A-Za-z(])", "*", s_norm)
        try:
            tree = ast.parse(s_norm, mode="eval")
        except SyntaxError:
            return None

        def _eval_dim(node: ast.AST) -> DimVec:
            if isinstance(node, ast.Expression):
                return _eval_dim(node.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return DIM_ZERO
            if isinstance(node, ast.Name):
                tok = node.id
                if is_si_unit_expr:
                    if tok == "N":
                        return UNIT_TABLE["Newton"]
                    if tok == "J":
                        return UNIT_TABLE["Joule"]
                    if tok == "T":
                        return UNIT_TABLE["Tesla"]
                if tok in UNIT_TABLE:
                    return UNIT_TABLE[tok]
                raise KeyError(f"Unknown unit/dimension token: {tok}")
            if isinstance(node, ast.BinOp):
                if isinstance(node.op, ast.Mult):
                    return dim_add(_eval_dim(node.left), _eval_dim(node.right))
                if isinstance(node.op, ast.Div):
                    return dim_sub(_eval_dim(node.left), _eval_dim(node.right))
                if isinstance(node.op, ast.Pow):
                    base_d = _eval_dim(node.left)
                    exp_val = _eval_const_fraction(node.right)
                    return dim_scale(base_d, exp_val)
            raise ValueError("Unsupported unit expression")

        try:
            return _eval_dim(tree)
        except Exception:
            return None
    return None


def _eval_const_fraction(node: ast.AST) -> Fraction:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return Fraction(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_const_fraction(node.operand)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
        return _eval_const_fraction(node.operand)
    if isinstance(node, ast.BinOp):
        l = _eval_const_fraction(node.left)
        r = _eval_const_fraction(node.right)
        if isinstance(node.op, ast.Div):
            return l / r
        if isinstance(node.op, ast.Add):
            return l + r
        if isinstance(node.op, ast.Sub):
            return l - r
        if isinstance(node.op, ast.Mult):
            return l * r
    raise ValueError("Non-constant exponent")


def check_dimensional_homogeneity(
    expr_raw: str,
    symbol_dims: Dict[str, Optional[DimVec]],
) -> Dict[str, Any]:
    """Perform exact 7-SI dimensional homogeneity check on an equation or expression."""
    expr_py = latex_to_python_expr(expr_raw)
    lhs_s, rel_op, rhs_s = split_relation(expr_py)
    errors: List[Dict[str, Any]] = []
    missing_syms: Set[str] = set()

    def _walk(node: ast.AST) -> Optional[DimVec]:
        if isinstance(node, ast.Expression):
            return _walk(node.body)
        if isinstance(node, ast.Constant):
            return DIM_ZERO
        if isinstance(node, ast.Name):
            if node.id in symbol_dims and symbol_dims[node.id] is not None:
                return symbol_dims[node.id]
            if node.id in CONSTANTS:
                return DIM_ZERO
            missing_syms.add(node.id)
            return None
        if isinstance(node, ast.UnaryOp):
            return _walk(node.operand)
        if isinstance(node, ast.BinOp):
            ld = _walk(node.left)
            rd = _walk(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                if ld is not None and rd is not None and ld != rd:
                    l_txt = ast.unparse(node.left) if hasattr(ast, "unparse") else "left"
                    r_txt = ast.unparse(node.right) if hasattr(ast, "unparse") else "right"
                    errors.append({
                        "code": "DIMENSIONAL_ADDITION_MISMATCH",
                        "left_expr": l_txt,
                        "left_dim": dim_to_str(ld),
                        "right_expr": r_txt,
                        "right_dim": dim_to_str(rd),
                        "detail": f"Cannot add/subtract '{l_txt}' [{dim_to_str(ld)}] and '{r_txt}' [{dim_to_str(rd)}].",
                    })
                return ld if ld is not None else rd
            if isinstance(node.op, ast.Mult):
                if ld is None or rd is None:
                    return None
                return dim_add(ld, rd)
            if isinstance(node.op, ast.Div):
                if ld is None or rd is None:
                    return None
                return dim_sub(ld, rd)
            if isinstance(node.op, ast.Pow):
                if rd is not None and rd != DIM_ZERO:
                    r_txt = ast.unparse(node.right) if hasattr(ast, "unparse") else "exponent"
                    errors.append({
                        "code": "DIMENSIONAL_EXPONENT_ERROR",
                        "exponent_expr": r_txt,
                        "exponent_dim": dim_to_str(rd),
                        "detail": f"Exponent '{r_txt}' must be dimensionless, got [{dim_to_str(rd)}].",
                    })
                    return None
                if ld is None:
                    return None
                if ld == DIM_ZERO:
                    return DIM_ZERO
                try:
                    k = _eval_const_fraction(node.right)
                    return dim_scale(ld, k)
                except ValueError:
                    errors.append({
                        "code": "NON_CONSTANT_EXPONENT_ON_DIMENSIONAL_BASE",
                        "base_dim": dim_to_str(ld),
                        "detail": "Dimensional base raised to symbolic/non-constant exponent.",
                    })
                    return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = node.func.id
            if fn == "sqrt" and len(node.args) == 1:
                ad = _walk(node.args[0])
                return dim_scale(ad, Fraction(1, 2)) if ad is not None else None
            if fn in ("abs", "Abs") and len(node.args) == 1:
                return _walk(node.args[0])
            if fn in ("max", "Max", "min", "Min") and node.args:
                ds = [_walk(a) for a in node.args]
                non_null = [d for d in ds if d is not None]
                if len(set(non_null)) > 1:
                    errors.append({
                        "code": "DIMENSIONAL_COMPARISON_MISMATCH",
                        "detail": f"Arguments to {fn}() have mismatched dimensions: {[dim_to_str(d) for d in non_null]}",
                    })
                return non_null[0] if non_null else None
            if fn in ("exp", "log", "ln", "log10", "log2", "sin", "cos", "tan", "sinh", "cosh", "tanh", "asin", "acos", "atan", "arcsin", "arccos", "arctan", "erf", "erfc"):
                if node.args:
                    ad = _walk(node.args[0])
                    if ad is not None and ad != DIM_ZERO:
                        arg_txt = ast.unparse(node.args[0]) if hasattr(ast, "unparse") else "arg"
                        errors.append({
                            "code": "NON_DIMENSIONLESS_TRANSCENDENTAL_ARG",
                            "function": fn,
                            "arg_expr": arg_txt,
                            "arg_dim": dim_to_str(ad),
                            "detail": f"Argument '{arg_txt}' of {fn}() must be dimensionless, got [{dim_to_str(ad)}].",
                        })
                return DIM_ZERO
            if fn == "diff" and len(node.args) >= 2:
                fd = _walk(node.args[0])
                vd = _walk(node.args[1])
                return dim_sub(fd, vd) if (fd is not None and vd is not None) else None
        return None

    try:
        lhs_dim = _walk(ast.parse(lhs_s, mode="eval"))
        rhs_dim = _walk(ast.parse(rhs_s, mode="eval")) if (rel_op and rhs_s) else None
    except SyntaxError as exc:
        return {
            "expression": expr_raw,
            "parsed_expression": expr_py,
            "status": "PARSE_ERROR",
            "errors": [{"code": "SYNTAX_ERROR", "detail": str(exc)}],
            "missing_dimension_symbols": sorted(missing_syms),
        }

    if rel_op and rhs_s is not None and lhs_dim is not None and rhs_dim is not None:
        if lhs_dim != rhs_dim:
            errors.append({
                "code": "DIMENSIONAL_EQUATION_MISMATCH",
                "lhs_dim": dim_to_str(lhs_dim),
                "rhs_dim": dim_to_str(rhs_dim),
                "detail": f"LHS [{dim_to_str(lhs_dim)}] != RHS [{dim_to_str(rhs_dim)}].",
            })

    if errors:
        status = "FAIL"
    elif missing_syms:
        status = "INCOMPLETE_DIMENSIONS"
    else:
        status = "PASS"

    return {
        "expression": expr_raw,
        "parsed_expression": expr_py,
        "status": status,
        "lhs_dimension": dim_to_str(lhs_dim) if lhs_dim is not None else "[UNKNOWN]",
        "rhs_dimension": dim_to_str(rhs_dim) if rhs_dim is not None else (None if not rel_op else "[UNKNOWN]"),
        "missing_dimension_symbols": sorted(missing_syms),
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# SymPy & Stdlib Verification Core
# ---------------------------------------------------------------------------

def _load_sympy(allow_sympy: bool):
    if not allow_sympy:
        return None
    try:
        import sympy as sp  # type: ignore
        return sp
    except Exception:
        return None


def _sympy_symbol(sp: Any, name: str, pos: Set[str]):
    if name in pos:
        return sp.Symbol(name, real=True, positive=True)
    return sp.Symbol(name, real=True)


def _sympy_parse(sp: Any, expr_py: str, positive_vars: Optional[Set[str]] = None):
    syms = extract_ast_free_symbols(expr_py)
    pos = positive_vars or set()
    local_dict: Dict[str, Any] = {
        "pi": sp.pi, "E": sp.E, "e": sp.E, "oo": sp.oo, "inf": sp.oo,
        "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "cot": sp.cot,
        "sec": sp.sec, "csc": sp.csc, "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
        "asin": sp.asin, "acos": sp.acos, "atan": sp.atan,
        "arcsin": sp.asin, "arccos": sp.acos, "arctan": sp.atan,
        "exp": sp.exp, "log": sp.log, "ln": sp.log,
        "log10": lambda x: sp.log(x, 10), "log2": lambda x: sp.log(x, 2),
        "sqrt": sp.sqrt, "abs": sp.Abs, "Abs": sp.Abs,
        "erf": sp.erf, "erfc": sp.erfc, "max": sp.Max, "Max": sp.Max,
        "min": sp.Min, "Min": sp.Min, "diff": sp.diff, "integrate": sp.integrate,
    }
    for s in syms:
        local_dict[s] = _sympy_symbol(sp, s, pos)
    return sp.parse_expr(expr_py, local_dict=local_dict, evaluate=True)


def _positive_vars_from_assumptions(assumptions: List[str]) -> Set[str]:
    pos: Set[str] = set()
    for a in assumptions:
        for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:>|>=)\s*0\b", a):
            pos.add(canon_sym(m.group(1)))
        for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+(?:is\s+)?positive\b", a, re.I):
            pos.add(canon_sym(m.group(1)))
    return pos


def _sample_points(symbols: Set[str], seed: int = 42, n_points: int = 7, small_var: Optional[str] = None) -> List[Dict[str, float]]:
    rng = random.Random(seed)
    pts: List[Dict[str, float]] = []
    sym_list = sorted(symbols)
    for idx in range(n_points):
        env: Dict[str, float] = {}
        for s in sym_list:
            if small_var and s == small_var:
                env[s] = 10.0 ** (-(idx + 2) * 0.5)
            else:
                # Positive generic transcendental-safe floats in (0.35, 3.7)
                env[s] = round(rng.uniform(0.35, 3.75), 6)
        pts.append(env)
    return pts


def _numeric_compare_exprs(
    expr_a_py: str,
    expr_b_py: str,
    symbols: Set[str],
    tol: float = 1e-7,
    seed: int = 42,
) -> Dict[str, Any]:
    """Compare two expressions numerically over seeded test points; diagnose sign/factor errors."""
    pts = _sample_points(symbols, seed=seed, n_points=7)
    evaluated = 0
    max_rel_err = 0.0
    witness = None
    ratios: List[float] = []

    for env in pts:
        try:
            va = safe_ast_eval(expr_a_py, env)
            vb = safe_ast_eval(expr_b_py, env)
        except Exception:
            continue
        if not (math.isfinite(va) and math.isfinite(vb)):
            continue
        evaluated += 1
        diff = va - vb
        denom = max(1.0, abs(va), abs(vb))
        rel = abs(diff) / denom
        if rel > max_rel_err:
            max_rel_err = rel
        if abs(vb) > 1e-12:
            ratios.append(va / vb)
        if rel > tol and witness is None:
            witness = {
                "point": env,
                "lhs_or_prev_value": va,
                "rhs_or_curr_value": vb,
                "difference": diff,
                "relative_error": rel,
            }

    if evaluated == 0:
        return {"status": "NO_VALID_SAMPLE_POINTS", "evaluated_points": 0, "witness": None}

    if witness is None:
        return {
            "status": "MATCH",
            "evaluated_points": evaluated,
            "max_relative_error": max_rel_err,
            "witness": None,
        }

    # Diagnose likely error type
    suspected = "algebraic_mismatch"
    if ratios and len(ratios) >= 2:
        r0 = ratios[0]
        if all(abs(r - r0) < 1e-5 * max(1.0, abs(r0)) for r in ratios):
            if abs(r0 + 1.0) < 1e-5:
                suspected = "sign_mismatch"
            else:
                suspected = f"constant_factor_mismatch (ratio={r0:.6g})"
    return {
        "status": "MISMATCH",
        "evaluated_points": evaluated,
        "max_relative_error": max_rel_err,
        "suspected_error_type": suspected,
        "witness": witness,
    }


def _check_symbolic_zero(sp: Any, expr_sp: Any) -> bool:
    for fn in (
        lambda e: sp.simplify(e),
        lambda e: sp.expand(e),
        lambda e: sp.cancel(e),
        lambda e: sp.trigsimp(e),
        lambda e: sp.radsimp(e),
    ):
        try:
            res = fn(expr_sp)
            if res == 0 or res is sp.S.Zero:
                return True
        except Exception:
            continue
    return False


def verify_identity_pair(
    lhs_raw: str,
    rhs_raw: str,
    assumptions: List[str],
    sp: Any,
) -> Dict[str, Any]:
    """Verify lhs == rhs symbolically (if SymPy available) + numerically."""
    lhs_py = latex_to_python_expr(lhs_raw)
    rhs_py = latex_to_python_expr(rhs_raw)
    syms = extract_ast_free_symbols(lhs_py) | extract_ast_free_symbols(rhs_py)
    pos = _positive_vars_from_assumptions(assumptions)

    sym_status = None
    simplified_diff = None
    if sp is not None:
        try:
            la = _sympy_parse(sp, lhs_py, pos)
            rb = _sympy_parse(sp, rhs_py, pos)
            diff_sp = la - rb
            if _check_symbolic_zero(sp, diff_sp):
                sym_status = "EXACT_SYMBOLIC_MATCH"
                simplified_diff = "0"
            else:
                simplified_diff = str(sp.simplify(diff_sp))
                sym_status = "SYMBOLIC_NONZERO"
        except Exception as exc:
            sym_status = f"SYMPY_PARSE_FALLBACK: {exc}"

    num = _numeric_compare_exprs(lhs_py, rhs_py, syms)
    if sym_status == "EXACT_SYMBOLIC_MATCH":
        status = "PASS"
        method = "sympy_symbolic_and_numeric"
    elif num["status"] == "MATCH":
        status = "PASS" if sp is None else "PASS_NUMERICAL_ONLY"
        method = "stdlib_ast_numeric" if sp is None else "numeric_spotcheck_only"
    elif num["status"] == "MISMATCH":
        status = "FAIL"
        method = "sympy_and_numeric_counterexample" if sp is not None else "stdlib_ast_numeric_counterexample"
    else:
        status = "UNVERIFIED"
        method = "inconclusive"

    return {
        "status": status,
        "method": method,
        "lhs_parsed": lhs_py,
        "rhs_parsed": rhs_py,
        "simplified_difference": simplified_diff,
        "numeric_check": num,
    }


def verify_equation_step_transition(
    prev_raw: str,
    curr_raw: str,
    operation: str,
    target_var: Optional[str],
    substitutions: Dict[str, str],
    assumptions: List[str],
    sp: Any,
) -> Dict[str, Any]:
    """Verify transition prev_step -> curr_step according to declared operation."""
    prev_py = latex_to_python_expr(prev_raw)
    curr_py = latex_to_python_expr(curr_raw)
    pl, pop, pr = split_relation(prev_py)
    cl, cop, cr = split_relation(curr_py)
    pos = _positive_vars_from_assumptions(assumptions)
    op = (operation or "algebraic_equiv").lower()

    # Apply declared substitutions to prev first if operation == 'substitute'
    if op == "substitute" and substitutions:
        sub_norm = {canon_sym(k): f"({latex_to_python_expr(v)})" for k, v in substitutions.items()}
        for k, v in sub_norm.items():
            pl = re.sub(rf"\b{re.escape(k)}\b", v, pl)
            if pr is not None:
                pr = re.sub(rf"\b{re.escape(k)}\b", v, pr)
        prev_py = f"{pl} {pop} {pr}" if (pop and pr is not None) else pl

    # Case 1: Differentiation
    if op == "differentiate":
        var = canon_sym(target_var or "x")
        if sp is not None:
            try:
                v_sym = _sympy_symbol(sp, var, pos)
                if pop == "=" and cop == "=" and pr is not None and cr is not None:
                    d_pl = sp.diff(_sympy_parse(sp, pl, pos), v_sym)
                    d_pr = sp.diff(_sympy_parse(sp, pr, pos), v_sym)
                    c_l = _sympy_parse(sp, cl, pos)
                    c_r = _sympy_parse(sp, cr, pos)
                    ok = _check_symbolic_zero(sp, (d_pl - d_pr) - (c_l - c_r)) or _check_symbolic_zero(sp, (d_pl - c_l)) and _check_symbolic_zero(sp, (d_pr - c_r))
                    return {
                        "status": "PASS" if ok else "FAIL",
                        "method": "sympy_diff_equation",
                        "expected_derivative": f"{d_pl} = {d_pr}",
                        "actual_step": curr_py,
                    }
                else:
                    d_prev = sp.diff(_sympy_parse(sp, pl, pos), v_sym)
                    c_expr = _sympy_parse(sp, cl, pos)
                    ok = _check_symbolic_zero(sp, d_prev - c_expr)
                    return {
                        "status": "PASS" if ok else "FAIL",
                        "method": "sympy_diff",
                        "expected_derivative": str(d_prev),
                        "actual_step": cl,
                    }
            except Exception:
                pass
        # Pure stdlib central finite-difference check
        target_prev = f"({pl}) - ({pr})" if (pop == "=" and pr is not None) else pl
        target_curr = f"({cl}) - ({cr})" if (cop == "=" and cr is not None) else cl
        syms = extract_ast_free_symbols(target_prev) | extract_ast_free_symbols(target_curr) | {var}
        pts = _sample_points(syms, seed=101, n_points=5)
        h = 1e-6
        ok_cnt = 0
        witness = None
        for env in pts:
            try:
                e_plus = dict(env); e_plus[var] += h
                e_minus = dict(env); e_minus[var] -= h
                num_d = (safe_ast_eval(target_prev, e_plus) - safe_ast_eval(target_prev, e_minus)) / (2.0 * h)
                actual = safe_ast_eval(target_curr, env)
                rel = abs(num_d - actual) / max(1.0, abs(num_d), abs(actual))
                if rel > 1e-4:
                    witness = {"point": env, "finite_diff": num_d, "curr_value": actual, "relative_error": rel}
                    break
                ok_cnt += 1
            except Exception:
                continue
        return {
            "status": "FAIL" if witness else ("PASS" if ok_cnt > 0 else "UNVERIFIED"),
            "method": "stdlib_finite_difference",
            "evaluated_points": ok_cnt,
            "witness": witness,
        }

    # Case 2: Integration (check d/dvar(curr) == prev for indefinite)
    if op == "integrate":
        var = canon_sym(target_var or "x")
        if sp is not None:
            try:
                v_sym = _sympy_symbol(sp, var, pos)
                d_curr = sp.diff(_sympy_parse(sp, cl, pos), v_sym)
                p_expr = _sympy_parse(sp, pl, pos)
                ok = _check_symbolic_zero(sp, d_curr - p_expr)
                return {
                    "status": "PASS" if ok else "FAIL",
                    "method": "sympy_antiderivative_check",
                    "derivative_of_curr": str(d_curr),
                    "expected_integrand": str(p_expr),
                }
            except Exception:
                pass
        # Stdlib fallback: differentiate curr numerically and match prev
        syms = extract_ast_free_symbols(pl) | extract_ast_free_symbols(cl) | {var}
        pts = _sample_points(syms, seed=102, n_points=5)
        h = 1e-6
        ok_cnt = 0
        witness = None
        for env in pts:
            try:
                e_plus = dict(env); e_plus[var] += h
                e_minus = dict(env); e_minus[var] -= h
                num_d = (safe_ast_eval(cl, e_plus) - safe_ast_eval(cl, e_minus)) / (2.0 * h)
                integrand = safe_ast_eval(pl, env)
                rel = abs(num_d - integrand) / max(1.0, abs(num_d), abs(integrand))
                if rel > 1e-4:
                    witness = {"point": env, "d_curr_num": num_d, "prev_integrand": integrand, "relative_error": rel}
                    break
                ok_cnt += 1
            except Exception:
                continue
        return {
            "status": "FAIL" if witness else ("PASS" if ok_cnt > 0 else "UNVERIFIED"),
            "method": "stdlib_numeric_antiderivative",
            "evaluated_points": ok_cnt,
            "witness": witness,
        }

    # Case 3: Asymptotic Approximation (relative error shrinks as target_var -> 0)
    if op == "approximate":
        small_var = canon_sym(target_var or "x")
        a_expr = pr if (pop == "=" and pr is not None) else pl
        b_expr = cr if (cop == "=" and cr is not None) else cl
        syms = extract_ast_free_symbols(a_expr) | extract_ast_free_symbols(b_expr) | {small_var}
        errs = []
        base_env = _sample_points(syms - {small_var}, seed=77, n_points=1)[0] if (syms - {small_var}) else {}
        for eps in (1e-1, 1e-2, 1e-3, 1e-4):
            env = dict(base_env)
            env[small_var] = eps
            try:
                va = safe_ast_eval(a_expr, env)
                vb = safe_ast_eval(b_expr, env)
                rel = abs(va - vb) / max(1e-12, abs(va), abs(vb))
                errs.append({"eps": eps, "exact": va, "approx": vb, "rel_err": rel})
            except Exception:
                continue
        ok = len(errs) >= 2 and errs[-1]["rel_err"] < 1e-3 and errs[-1]["rel_err"] < errs[0]["rel_err"]
        return {
            "status": "PASS" if ok else "FAIL",
            "method": "asymptotic_convergence_probe",
            "small_parameter": small_var,
            "probes": errs,
        }

    # Case 4: Inequality check
    if op == "inequality" or cop in ("<=", ">=", "<", ">"):
        if cop not in ("<=", ">=", "<", ">") or cr is None:
            return {"status": "UNVERIFIED", "method": "inequality_no_relation"}
        syms = extract_ast_free_symbols(cl) | extract_ast_free_symbols(cr)
        pts = _sample_points(syms, seed=55, n_points=25)
        viol = None
        tested = 0
        for env in pts:
            try:
                lv = safe_ast_eval(cl, env)
                rv = safe_ast_eval(cr, env)
            except Exception:
                continue
            tested += 1
            holds = (
                (lv <= rv + 1e-9) if cop == "<=" else
                (lv >= rv - 1e-9) if cop == ">=" else
                (lv < rv) if cop == "<" else
                (lv > rv)
            )
            if not holds:
                viol = {"point": env, "lhs": lv, "rhs": rv, "relation": cop}
                break
        return {
            "status": "FAIL" if viol else ("PASS_NUMERICAL_ONLY" if tested > 0 else "UNVERIFIED"),
            "method": "randomized_inequality_probe",
            "tested_points": tested,
            "counterexample": viol,
        }

    # Case 5: Algebraic equivalence / Rearrangement / Substitution
    if pop == "=" and cop == "=" and pr is not None and cr is not None:
        # First check direct RHS-to-RHS if LHS is identical (e.g., y = expr1 -> y = expr2)
        if pl == cl:
            return verify_identity_pair(pr, cr, assumptions, sp)
        # General equation rearrangement: check (pl - pr) == 0 <=> (cl - cr) == 0 via proportional ratio
        # or symbolic solve/cancel
        diff1 = f"(({pl}) - ({pr}))"
        diff2 = f"(({cl}) - ({cr}))"
        res_direct = verify_identity_pair(diff1, diff2, assumptions, sp)
        if res_direct["status"] in ("PASS", "PASS_NUMERICAL_ONLY"):
            return res_direct
        # Also allow negated equation: diff1 == -diff2
        res_neg = verify_identity_pair(diff1, f"-({diff2})", assumptions, sp)
        if res_neg["status"] in ("PASS", "PASS_NUMERICAL_ONLY"):
            return res_neg
        # Check algebraic rearrangement by solving prev for LHS of curr (when cl is a single variable)
        if sp is not None and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cl):
            try:
                v_sym = _sympy_symbol(sp, cl, pos)
                d1_sp = _sympy_parse(sp, diff1, pos)
                sol_sub = d1_sp.subs(v_sym, _sympy_parse(sp, cr, pos))
                if _check_symbolic_zero(sp, sol_sub):
                    return {
                        "status": "PASS",
                        "method": "sympy_rearrangement_substitution",
                        "solved_variable": cl,
                        "simplified_residual": "0",
                    }
            except Exception:
                pass
        # Stdlib fallback rearrangement check: substitute curr's cl = cr into diff1
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cl):
            substituted = re.sub(rf"\b{re.escape(cl)}\b", f"({cr})", diff1)
            res_sub = verify_identity_pair(substituted, "0", assumptions, sp)
            if res_sub["status"] in ("PASS", "PASS_NUMERICAL_ONLY"):
                res_sub["method"] = "rearrangement_substitution_" + res_sub["method"]
                return res_sub
        return res_direct

    # Bare expression equivalence
    return verify_identity_pair(pl, cl, assumptions, sp)


def verify_numerical_check(item: Dict[str, Any]) -> Dict[str, Any]:
    """Run deterministic numerical substitution; never zero-fills missing inputs."""
    expr_raw = item.get("expression", "")
    expr_py = latex_to_python_expr(expr_raw)
    lhs_s, rel_op, rhs_s = split_relation(expr_py)
    eval_target = rhs_s if (rel_op == "=" and rhs_s and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", lhs_s)) else expr_py

    raw_inputs = item.get("inputs", {})
    env: Dict[str, float] = {}
    missing_inputs: List[str] = []
    for k, v in raw_inputs.items():
        ck = canon_sym(k)
        if v is None or (isinstance(v, str) and v.strip().upper() in ("", "[NOT_REPORTED]", "UNKNOWN", "NULL", "NONE")):
            missing_inputs.append(k)
        else:
            env[ck] = float(v)

    required_syms = extract_ast_free_symbols(eval_target)
    for sym in sorted(required_syms):
        if sym not in env:
            missing_inputs.append(sym)
    missing_inputs = sorted(set(missing_inputs))

    if missing_inputs:
        return {
            "id": item.get("id", "NUM-CHECK"),
            "expression": expr_raw,
            "status": "INSUFFICIENT_INPUTS",
            "missing_inputs": missing_inputs,
            "detail": "Missing required numerical inputs; refused to zero-fill unknown variables.",
        }

    try:
        computed = safe_ast_eval(eval_target, env)
    except Exception as exc:
        return {
            "id": item.get("id", "NUM-CHECK"),
            "expression": expr_raw,
            "status": "DOMAIN_ERROR",
            "inputs_used": env,
            "error": str(exc),
        }

    out: Dict[str, Any] = {
        "id": item.get("id", "NUM-CHECK"),
        "expression": expr_raw,
        "evaluated_expression": eval_target,
        "inputs_used": env,
        "computed_value": computed,
        "units": item.get("units", "[NOT_REPORTED]"),
    }

    if "expected_value" in item and item["expected_value"] is not None:
        exp_val = float(item["expected_value"])
        tol_rel = float(item.get("tolerance_rel", 1e-4))
        tol_abs = float(item.get("tolerance_abs", 1e-9))
        abs_err = abs(computed - exp_val)
        rel_err = abs_err / max(1e-15, abs(exp_val))
        oom_diff = None
        if computed != 0 and exp_val != 0:
            oom_diff = abs(math.log10(abs(computed / exp_val)))
        sign_flip = (computed * exp_val < 0) and (abs(abs(computed) - abs(exp_val)) / max(1e-15, abs(exp_val)) <= max(tol_rel, 1e-3))

        ok = (abs_err <= tol_abs) or (rel_err <= tol_rel)
        out["expected_value"] = exp_val
        out["abs_error"] = abs_err
        out["rel_error"] = rel_err
        out["order_of_magnitude_gap"] = round(oom_diff, 4) if oom_diff is not None else None
        out["status"] = "PASS" if ok else "FAIL"
        if not ok:
            if sign_flip:
                out["diagnosis"] = "SIGN_ERROR"
            elif oom_diff is not None and oom_diff >= 0.9:
                out["diagnosis"] = "ORDER_OF_MAGNITUDE_ERROR"
            else:
                out["diagnosis"] = "NUMERICAL_MISMATCH"
    else:
        out["status"] = "COMPUTED"
    return out


def verify_limiting_check(item: Dict[str, Any], sp: Any) -> Dict[str, Any]:
    """Verify limiting behavior limit(expr, var -> point) against expected_limit."""
    expr_raw = item.get("expression", "")
    expr_py = latex_to_python_expr(expr_raw)
    var = canon_sym(item.get("variable", "x"))
    pt_raw = str(item.get("point", "0")).strip()
    direction = item.get("direction", "+")
    exp_raw = str(item.get("expected_limit", "")).strip()
    assumptions = item.get("assumptions", [])
    pos = _positive_vars_from_assumptions(assumptions)

    # Extract RHS if given as equation y = f(x)
    lhs_s, rel_op, rhs_s = split_relation(expr_py)
    target = rhs_s if (rel_op == "=" and rhs_s and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", lhs_s)) else expr_py

    if sp is not None:
        try:
            v_sym = _sympy_symbol(sp, var, pos)
            e_sp = _sympy_parse(sp, target, pos)
            pt_sp = sp.oo if pt_raw in ("oo", "inf", "+inf", r"\infty") else (-sp.oo if pt_raw in ("-oo", "-inf", r"-\infty") else _sympy_parse(sp, latex_to_python_expr(pt_raw), pos))
            computed = sp.limit(e_sp, v_sym, pt_sp, dir=direction)
            out: Dict[str, Any] = {
                "id": item.get("id", "LIM-CHECK"),
                "expression": expr_raw,
                "variable": var,
                "point": pt_raw,
                "computed_limit": str(computed),
                "method": "sympy_limit",
            }
            if exp_raw:
                exp_sp = sp.oo if exp_raw in ("oo", "inf", "+inf", r"\infty") else (-sp.oo if exp_raw in ("-oo", "-inf", r"-\infty") else _sympy_parse(sp, latex_to_python_expr(exp_raw), pos))
                if computed == exp_sp or _check_symbolic_zero(sp, computed - exp_sp):
                    out["status"] = "PASS"
                else:
                    out["status"] = "FAIL"
                out["expected_limit"] = str(exp_sp)
            else:
                out["status"] = "COMPUTED"
            return out
        except Exception as exc:
            pass

    # Pure-stdlib numerical sequence limit probe
    other_syms = extract_ast_free_symbols(target) - {var}
    base_env = _sample_points(other_syms, seed=88, n_points=1)[0] if other_syms else {}
    seq_vals: List[float] = []
    if pt_raw in ("oo", "inf", "+inf", r"\infty"):
        probe_xs = [1e2, 1e4, 1e6]
    elif pt_raw in ("-oo", "-inf", r"-\infty"):
        probe_xs = [-1e2, -1e4, -1e6]
    else:
        p0 = safe_ast_eval(latex_to_python_expr(pt_raw), base_env)
        sign = -1.0 if direction == "-" else 1.0
        probe_xs = [p0 + sign * 1e-3, p0 + sign * 1e-5, p0 + sign * 1e-7]

    for xv in probe_xs:
        env = dict(base_env)
        env[var] = xv
        try:
            seq_vals.append(safe_ast_eval(target, env))
        except Exception:
            continue

    if not seq_vals:
        return {"id": item.get("id", "LIM-CHECK"), "status": "UNVERIFIED", "method": "stdlib_limit_probe"}

    approx_lim = seq_vals[-1]
    out = {
        "id": item.get("id", "LIM-CHECK"),
        "expression": expr_raw,
        "variable": var,
        "point": pt_raw,
        "computed_limit_numeric": approx_lim,
        "probe_sequence": seq_vals,
        "method": "stdlib_numeric_limit_probe",
    }
    if exp_raw:
        if exp_raw in ("oo", "inf", "+inf", r"\infty"):
            ok = len(seq_vals) >= 2 and seq_vals[-1] > 1e3 and seq_vals[-1] > seq_vals[0]
        elif exp_raw in ("-oo", "-inf", r"-\infty"):
            ok = len(seq_vals) >= 2 and seq_vals[-1] < -1e3 and seq_vals[-1] < seq_vals[0]
        else:
            exp_val = safe_ast_eval(latex_to_python_expr(exp_raw), base_env)
            ok = abs(approx_lim - exp_val) <= 1e-3 * max(1.0, abs(exp_val))
        out["expected_limit"] = exp_raw
        out["status"] = "PASS" if ok else "FAIL"
    else:
        out["status"] = "COMPUTED"
    return out


# ---------------------------------------------------------------------------
# Symbol Table Completeness, Overloading & Assumption Auditor
# ---------------------------------------------------------------------------

def audit_symbol_table_and_assumptions(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Audit declared symbol_table for undefined symbols, overloading, missing provenance, and domain hazards."""
    raw_entries = spec.get("symbol_table", [])
    by_sym: Dict[str, List[Dict[str, Any]]] = {}
    provenance_issues: List[Dict[str, Any]] = []
    overloaded: List[Dict[str, Any]] = []

    for entry in raw_entries:
        cs = canon_sym(entry.get("symbol", ""))
        if not cs:
            continue
        by_sym.setdefault(cs, []).append(entry)
        tier = entry.get("provenance_tier", "")
        if tier == "explicit_in_source" and not entry.get("locator"):
            provenance_issues.append({
                "symbol": entry.get("symbol"),
                "code": "MISSING_SOURCE_LOCATOR",
                "detail": "Symbol marked explicit_in_source lacks a source locator.",
            })

    # Detect symbol overloading (conflicting definitions or dimensions across entries for same symbol)
    for cs, entries in by_sym.items():
        if len(entries) >= 2:
            defs = sorted(set((e.get("definition") or "").strip().lower() for e in entries if (e.get("definition") or "").strip()))
            dims = sorted(set(
                dim_to_str(d) for e in entries
                for d in [
                    parse_dimension_spec(e.get("dimension"), prefer_si_units=False)
                    if e.get("dimension") is not None
                    else parse_dimension_spec(e.get("units"), prefer_si_units=True)
                ]
                if d is not None
            ))
            if len(defs) > 1 or len(dims) > 1:
                overloaded.append({
                    "symbol": cs,
                    "code": "OVERLOADED_SYMBOL",
                    "definitions": defs,
                    "dimensions": dims,
                    "equations": sorted(set(eq for e in entries for eq in (e.get("equations") or []))),
                    "detail": f"Symbol '{cs}' has conflicting definitions/dimensions across entries.",
                })

    # Collect all symbols appearing in equations & derivations
    used_syms: Dict[str, List[str]] = {}
    hazards: List[Dict[str, Any]] = []

    for eq in spec.get("equations", []):
        eq_id = eq.get("eq_id", "EQ")
        expr_py = latex_to_python_expr(eq.get("latex", "") or eq.get("expression", ""))
        for s in extract_ast_free_symbols(expr_py):
            used_syms.setdefault(s, [])
            if eq_id not in used_syms[s]:
                used_syms[s].append(eq_id)
        for h in detect_domain_hazards(expr_py, eq.get("assumptions", [])):
            hazards.append({"eq_id": eq_id, **h})

    for deriv in spec.get("derivations", []):
        did = deriv.get("derivation_id", "DERIV")
        all_assump = list(deriv.get("assumptions", []))
        for step in deriv.get("steps", []):
            sid = step.get("step_id", "STEP")
            expr_py = latex_to_python_expr(step.get("expression", ""))
            for s in extract_ast_free_symbols(expr_py):
                used_syms.setdefault(s, [])
                if sid not in used_syms[s]:
                    used_syms[s].append(sid)
            step_assump = all_assump + list(step.get("assumptions", []))
            for h in detect_domain_hazards(expr_py, step_assump):
                hazards.append({"derivation_id": did, "step_id": sid, **h})

    undefined_symbols: List[Dict[str, Any]] = []
    for s, locs in sorted(used_syms.items()):
        entries = by_sym.get(s, [])
        if not entries or all(
            (not (e.get("definition") or "").strip())
            or (e.get("definition", "").strip().upper() in ("[NOT_REPORTED]", "NOT_REPORTED"))
            for e in entries
        ):
            undefined_symbols.append({
                "symbol": s,
                "code": "UNDEFINED_SYMBOL",
                "tag": "[NOT_REPORTED]",
                "appears_in": locs,
                "detail": f"Symbol '{s}' appears in {locs} without a grounded definition.",
            })

    return {
        "total_used_symbols": len(used_syms),
        "declared_symbol_entries": len(raw_entries),
        "undefined_symbols": undefined_symbols,
        "overloaded_symbols": overloaded,
        "provenance_issues": provenance_issues,
        "unstated_assumptions": hazards,
    }


# ---------------------------------------------------------------------------
# Bootstrap Helper & Main Runner
# ---------------------------------------------------------------------------

def bootstrap_spec_from_index(index_path: Path, out_path: Path) -> Dict[str, Any]:
    """Generate a ready-to-edit verify_spec.json scaffold from formula_index.json."""
    idx = json.loads(index_path.read_text(encoding="utf-8"))
    eqs_spec = []
    for eq in idx.get("equations", []):
        if eq.get("readability") == "unreadable":
            continue
        eqs_spec.append({
            "eq_id": eq["eq_id"],
            "equation_number": eq.get("equation_number"),
            "latex": eq.get("latex", ""),
            "assumptions": [a["statement"] for a in eq.get("extracted_assumptions", [])],
        })

    sym_spec = []
    for sym, info in idx.get("symbol_glossary_candidates", {}).items():
        first = info.get("first_definition")
        sym_spec.append({
            "symbol": sym,
            "definition": first["definition_snippet"] if first else "[NOT_REPORTED]",
            "units": (first.get("unit_hint") or "[NOT_REPORTED]") if first else "[NOT_REPORTED]",
            "provenance_tier": "explicit_in_source" if first else "not_reported",
            "locator": first["locator"] if first else None,
            "equations": info.get("appears_in_equations", []),
        })

    spec = {
        "schema_version": "1.0",
        "case_id": idx.get("case_id", "[NOT_REPORTED]"),
        "equations": eqs_spec,
        "symbol_table": sym_spec,
        "identity_checks": [],
        "derivations": [],
        "dimensional_checks": [],
        "numerical_checks": [],
        "limiting_checks": [],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return spec


def run_verify(
    spec_path: Path,
    out_path: Path,
    formula_index_path: Optional[Path] = None,
    allow_sympy: bool = True,
) -> Dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    sp = _load_sympy(allow_sympy)
    backend = f"sympy-{sp.__version__}" if sp is not None else "stdlib_ast_numeric"

    # Build canonical symbol dimension map from symbol_table + explicit dimensional_symbols
    symbol_dims: Dict[str, Optional[DimVec]] = {}
    for entry in spec.get("symbol_table", []):
        cs = canon_sym(entry.get("symbol", ""))
        if not cs:
            continue
        dv = (
            parse_dimension_spec(entry.get("dimension"), prefer_si_units=False)
            if entry.get("dimension") is not None
            else parse_dimension_spec(entry.get("units"), prefer_si_units=True)
        )
        if dv is not None and cs not in symbol_dims:
            symbol_dims[cs] = dv
    for k, v in (spec.get("symbol_dimensions") or {}).items():
        dv = parse_dimension_spec(v)
        if dv is not None:
            symbol_dims[canon_sym(k)] = dv

    # 1. Identity checks
    identity_results = []
    for item in spec.get("identity_checks", []):
        res = verify_identity_pair(
            item.get("lhs", ""),
            item.get("rhs", ""),
            item.get("assumptions", []),
            sp,
        )
        identity_results.append({"id": item.get("id", "ID-CHECK"), "eq_id": item.get("eq_id"), **res})

    # 2. Derivation step-by-step verification
    derivation_results = []
    for deriv in spec.get("derivations", []):
        did = deriv.get("derivation_id", "DERIV-1")
        steps = deriv.get("steps", [])
        base_assump = list(deriv.get("assumptions", []))
        transitions = []
        deriv_ok = True
        for i in range(1, len(steps)):
            prev_s = steps[i - 1]
            curr_s = steps[i]
            tr = verify_equation_step_transition(
                prev_s.get("expression", ""),
                curr_s.get("expression", ""),
                curr_s.get("operation", "algebraic_equiv"),
                curr_s.get("target_var"),
                curr_s.get("substitutions", {}),
                base_assump + list(curr_s.get("assumptions", [])),
                sp,
            )
            if tr.get("status") == "FAIL":
                deriv_ok = False
            transitions.append({
                "from_step": prev_s.get("step_id", f"S{i-1}"),
                "to_step": curr_s.get("step_id", f"S{i}"),
                "operation": curr_s.get("operation", "algebraic_equiv"),
                "depends_on": curr_s.get("depends_on", []),
                **tr,
            })
        derivation_results.append({
            "derivation_id": did,
            "status": "PASS" if (deriv_ok and transitions) else ("FAIL" if not deriv_ok else "NO_TRANSITIONS"),
            "step_count": len(steps),
            "transitions": transitions,
        })

    # 3. Dimensional homogeneity checks
    dim_results = []
    for item in spec.get("dimensional_checks", []):
        local_dims = dict(symbol_dims)
        for k, v in (item.get("symbol_dimensions") or {}).items():
            dv = parse_dimension_spec(v)
            if dv is not None:
                local_dims[canon_sym(k)] = dv
        res = check_dimensional_homogeneity(item.get("expression", ""), local_dims)
        dim_results.append({"id": item.get("id", "DIM-CHECK"), "eq_id": item.get("eq_id"), **res})

    # 4. Numerical checks
    num_results = [verify_numerical_check(item) for item in spec.get("numerical_checks", [])]

    # 5. Limiting checks
    lim_results = [verify_limiting_check(item, sp) for item in spec.get("limiting_checks", [])]

    # 6. Symbol table & unstated assumption audit
    symbol_audit = audit_symbol_table_and_assumptions(spec)

    # Aggregate summary
    all_statuses = (
        [r["status"] for r in identity_results]
        + [t["status"] for d in derivation_results for t in d["transitions"]]
        + [r["status"] for r in dim_results]
        + [r["status"] for r in num_results]
        + [r["status"] for r in lim_results]
    )
    summary = {
        "backend": backend,
        "total_checks": len(all_statuses),
        "passed": sum(1 for s in all_statuses if s in ("PASS", "PASS_NUMERICAL_ONLY", "COMPUTED")),
        "failed": sum(1 for s in all_statuses if s in ("FAIL", "DOMAIN_ERROR", "PARSE_ERROR")),
        "incomplete_or_unverified": sum(1 for s in all_statuses if s in ("INCOMPLETE_DIMENSIONS", "INSUFFICIENT_INPUTS", "UNVERIFIED")),
        "undefined_symbol_count": len(symbol_audit["undefined_symbols"]),
        "overloaded_symbol_count": len(symbol_audit["overloaded_symbols"]),
        "unstated_assumption_count": len(symbol_audit["unstated_assumptions"]),
    }

    report = {
        "schema_version": "1.0",
        "case_id": spec.get("case_id", "[NOT_REPORTED]"),
        "backend": backend,
        "summary": summary,
        "identity_checks": identity_results,
        "derivations": derivation_results,
        "dimensional_checks": dim_results,
        "numerical_checks": num_results,
        "limiting_checks": lim_results,
        "symbol_audit": symbol_audit,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Deterministic symbolic, dimensional, numerical & symbol verification engine.")
    ap.add_argument("--spec", help="Path to verify_spec.json to execute.")
    ap.add_argument("--formula-index", help="Path to formula_index.json (used with --bootstrap-spec or cross-checks).")
    ap.add_argument("--bootstrap-spec", help="Write a starter verify_spec.json from --formula-index and exit.")
    ap.add_argument("--out", default="/app/work/math_verify.json", help="Output path for verification JSON report.")
    ap.add_argument("--no-sympy", action="store_true", default=False, help="Force pure-stdlib AST numeric + dimensional engine.")
    args = ap.parse_args(argv)

    if args.bootstrap_spec:
        if not args.formula_index:
            sys.stderr.write("[ERROR] --bootstrap-spec requires --formula-index\n")
            return 1
        spec = bootstrap_spec_from_index(Path(args.formula_index), Path(args.bootstrap_spec))
        print(f"[OK] Bootstrapped spec: equations={len(spec['equations'])} symbols={len(spec['symbol_table'])} -> {args.bootstrap_spec}")
        return 0

    if not args.spec:
        sys.stderr.write("[ERROR] Provide either --spec <path> or --bootstrap-spec <path>\n")
        return 1

    try:
        rep = run_verify(
            Path(args.spec),
            Path(args.out),
            formula_index_path=Path(args.formula_index) if args.formula_index else None,
            allow_sympy=(not args.no_sympy),
        )
    except Exception as exc:
        sys.stderr.write(f"[ERROR] math_verify_engine failed: {exc}\n")
        return 1

    s = rep["summary"]
    print(
        f"[OK] backend={s['backend']} | checks={s['total_checks']} "
        f"(pass={s['passed']}, fail={s['failed']}, incomplete={s['incomplete_or_unverified']}) | "
        f"undefined_syms={s['undefined_symbol_count']} overloaded_syms={s['overloaded_symbol_count']} "
        f"unstated_assumptions={s['unstated_assumption_count']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
