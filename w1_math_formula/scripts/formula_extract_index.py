#!/usr/bin/env python3
"""Script 1: Deterministic Multi-Format Formula & Evidence Indexer.

Reads actual files under --input-dir (case.json, task.md, publisher XML / MathML
catalogs, PDFs, TeX, Markdown, plain text, CSV, JSON, and formula images) and writes:
  - <work_dir>/case_brief.json    : verbatim case_id, output_contract, file inventory,
                                    tool capabilities, and evidence sufficiency profile.
  - <work_dir>/formula_index.json : extracted equations (with canonical LaTeX, AST tokens,
                                    corruption flags, locators, symbol hints, assumptions,
                                    cross-references), indexed sections/paragraphs,
                                    reported metrics/tables, and symbol glossary candidates.

Python 3.8+ stdlib baseline; automatically uses pymupdf / pdfplumber / pypdf /
pdftotext / pdftoppm / tesseract when available and degrades cleanly without crashing.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Unicode / Greek / Operator canonicalization tables
# ---------------------------------------------------------------------------

UNICODE_TO_LATEX_SYMBOL: Dict[str, str] = {
    "\u03b1": r"\alpha",
    "\u03b2": r"\beta",
    "\u03b3": r"\gamma",
    "\u03b4": r"\delta",
    "\u03b5": r"\epsilon",
    "\u03f5": r"\epsilon",
    "\u03b6": r"\zeta",
    "\u03b7": r"\eta",
    "\u03b8": r"\theta",
    "\u03d1": r"\vartheta",
    "\u03b9": r"\iota",
    "\u03ba": r"\kappa",
    "\u03bb": r"\lambda",
    "\u03bc": r"\mu",
    "\u00b5": r"\mu",
    "\u03bd": r"\nu",
    "\u03be": r"\xi",
    "\u03c0": r"\pi",
    "\u03c1": r"\rho",
    "\u03c3": r"\sigma",
    "\u03c4": r"\tau",
    "\u03c5": r"\upsilon",
    "\u03c6": r"\phi",
    "\u03d5": r"\varphi",
    "\u03c7": r"\chi",
    "\u03c8": r"\psi",
    "\u03c9": r"\omega",
    "\u0393": r"\Gamma",
    "\u0394": r"\Delta",
    "\u0398": r"\Theta",
    "\u039b": r"\Lambda",
    "\u039e": r"\Xi",
    "\u03a0": r"\Pi",
    "\u03a3": r"\Sigma",
    "\u03a5": r"\Upsilon",
    "\u03a6": r"\Phi",
    "\u03a8": r"\Psi",
    "\u03a9": r"\Omega",
    "\u2202": r"\partial",
    "\u2207": r"\nabla",
    "\u221e": r"\infty",
    "\u210f": r"\hbar",
    "\u2113": r"\ell",
}

UNICODE_TO_LATEX_OP: Dict[str, str] = {
    "\u2212": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u00d7": r"\times",
    "\u00b7": r"\cdot",
    "\u22c5": r"\cdot",
    "\u00f7": r"\div",
    "\u00b1": r"\pm",
    "\u2213": r"\mp",
    "\u2264": r"\le",
    "\u2265": r"\ge",
    "\u2260": r"\ne",
    "\u2248": r"\approx",
    "\u2261": r"\equiv",
    "\u223c": r"\sim",
    "\u221d": r"\propto",
    "\u2192": r"\to",
    "\u2190": r"\leftarrow",
    "\u21d2": r"\Rightarrow",
    "\u21d4": r"\Leftrightarrow",
    "\u2211": r"\sum",
    "\u220f": r"\prod",
    "\u222b": r"\int",
    "\u222c": r"\iint",
    "\u222d": r"\iiint",
    "\u222e": r"\oint",
    "\u2208": r"\in",
    "\u2209": r"\notin",
    "\u2282": r"\subset",
    "\u2286": r"\subseteq",
    "\u222a": r"\cup",
    "\u2229": r"\cap",
    "\u2200": r"\forall",
    "\u2203": r"\exists",
    "\u226a": r"\ll",
    "\u226b": r"\gg",
    "\u2026": r"\dots",
    "\u22ef": r"\cdots",
    "\u22ee": r"\vdots",
    "\u22f1": r"\ddots",
    "\u2032": "'",
    "\u2033": "''",
    "\u27e8": r"\langle",
    "\u27e9": r"\rangle",
}

ACCENT_MAP: Dict[str, str] = {
    "^": r"\hat",
    "\u02c6": r"\hat",
    "\u0302": r"\hat",
    "~": r"\tilde",
    "\u02dc": r"\tilde",
    "\u0303": r"\tilde",
    "\u00af": r"\bar",
    "\u0304": r"\bar",
    "_": r"\underline",
    "\u2192": r"\vec",
    "\u20d7": r"\vec",
    "\u02d9": r"\dot",
    "\u0307": r"\dot",
    "\u00a8": r"\ddot",
    "\u0308": r"\ddot",
}

KNOWN_FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc",
    "sinh", "cosh", "tanh", "arcsin", "arccos", "arctan",
    "exp", "log", "ln", "lg", "lim", "max", "min", "sup", "inf",
    "argmax", "argmin", "det", "tr", "Tr", "rank", "diag", "sgn", "sign",
    "Re", "Im", "Pr", "Var", "Cov", "E", "erf", "erfc",
}

LATEX_COMMANDS_NON_SYMBOL = {
    "frac", "dfrac", "tfrac", "sqrt", "left", "right", "big", "Big", "bigg", "Bigg",
    "mathrm", "mathbf", "mathit", "mathcal", "mathbb", "boldsymbol", "text", "textrm",
    "operatorname", "begin", "end", "matrix", "pmatrix", "bmatrix", "vmatrix", "cases",
    "aligned", "align", "equation", "array", "quad", "qquad", "cdot", "times", "div",
    "pm", "mp", "le", "leq", "ge", "geq", "ne", "neq", "approx", "equiv", "sim",
    "propto", "to", "rightarrow", "leftarrow", "Rightarrow", "Leftrightarrow",
    "sum", "prod", "int", "iint", "iiint", "oint", "partial", "nabla", "infty",
    "in", "notin", "subset", "subseteq", "cup", "cap", "forall", "exists", "ll", "gg",
    "dots", "cdots", "vdots", "ddots", "langle", "rangle", "hat", "bar", "tilde", "vec",
    "dot", "ddot", "overline", "underline", "overset", "underset", "binom", "boxed",
    "sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh",
    "arcsin", "arccos", "arctan", "exp", "log", "ln", "lim", "max", "min",
    "sup", "inf", "argmax", "argmin", "det", "tr", "rank", "diag", "sgn", "sign",
    "Re", "Im", "erf", "erfc", "label", "tag", "eqref", "ref", "not", "mid", "vert",
}


# ---------------------------------------------------------------------------
# Environment / Tool Probing
# ---------------------------------------------------------------------------

def probe_capabilities() -> Dict[str, Any]:
    """Detect available Python libraries and CLI utilities cleanly."""
    caps: Dict[str, Any] = {"python_version": sys.version.split()[0], "python_libs": {}, "cli_tools": {}}
    py_checks = [
        ("sympy", ["sympy"]),
        ("numpy", ["numpy"]),
        ("scipy", ["scipy"]),
        ("pymupdf", ["pymupdf", "fitz"]),
        ("pdfplumber", ["pdfplumber"]),
        ("pypdf", ["pypdf", "PyPDF2"]),
        ("lxml", ["lxml"]),
    ]
    for label, mod_names in py_checks:
        found = False
        version = None
        for m in mod_names:
            try:
                mod = __import__(m)
                found = True
                version = getattr(mod, "__version__", getattr(mod, "version", "available"))
                if isinstance(version, (tuple, list)):
                    version = ".".join(str(x) for x in version)
                break
            except Exception:
                continue
        caps["python_libs"][label] = {"available": found, "version": str(version) if found else None}

    for tool in ["pdftotext", "pdftoppm", "tesseract", "pdflatex"]:
        path = shutil.which(tool)
        caps["cli_tools"][tool] = {"available": path is not None, "path": path}
    return caps


# ---------------------------------------------------------------------------
# Corruption / Readability / Bracket / Token Analyzers
# ---------------------------------------------------------------------------

RE_CID = re.compile(r"\(cid:\d+\)")
RE_PUA = re.compile(r"[\uE000-\uF8FF]")
RE_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def check_bracket_balance(expr: str) -> Tuple[bool, List[str]]:
    """Verify balanced (), [], {} ignoring escaped braces."""
    stack: List[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    issues: List[str] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "\\" and i + 1 < n:
            nxt = expr[i + 1]
            if nxt in "{}[]()|":
                i += 2
                continue
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if not stack or stack[-1] != pairs[ch]:
                issues.append(f"unmatched_closing_{ch}_at_{i}")
            else:
                stack.pop()
        i += 1
    if stack:
        issues.append(f"unclosed_{''.join(stack)}")
    return (len(issues) == 0), issues


def detect_corruption(text: str, raw_text: str = "") -> Tuple[List[str], str]:
    """Detect glyph corruption (CID/PUA/replacement/control/empty) and readability tier."""
    flags: List[str] = []
    combined = (text or "") + "\n" + (raw_text or "")
    if not (text or "").strip():
        flags.append("empty_formula")
    if RE_CID.search(combined):
        flags.append("cid_glyph")
    if RE_PUA.search(combined):
        flags.append("pua_glyph")
    if "\ufffd" in combined:
        flags.append("replacement_char")
    if RE_CTRL.search(combined):
        flags.append("control_char")
    balanced, b_issues = check_bracket_balance(text or "")
    if not balanced:
        flags.append("unbalanced_brackets")
    if "[UNREADABLE]" in (text or ""):
        flags.append("explicit_unreadable")

    severe = {"cid_glyph", "pua_glyph", "replacement_char", "empty_formula", "explicit_unreadable"}
    if any(f in severe for f in flags):
        readability = "unreadable"
    elif flags:
        readability = "degraded"
    else:
        readability = "clean"
    return sorted(set(flags)), readability


def normalize_unicode_math(text: str) -> str:
    """Convert common Unicode math glyphs into canonical LaTeX tokens."""
    out = []
    for ch in text:
        if ch in UNICODE_TO_LATEX_SYMBOL:
            out.append(UNICODE_TO_LATEX_SYMBOL[ch] + " ")
        elif ch in UNICODE_TO_LATEX_OP:
            out.append(" " + UNICODE_TO_LATEX_OP[ch] + " ")
        else:
            out.append(ch)
    s = "".join(out)
    s = re.sub(r"[ \t]+", " ", s).strip()
    return s


def extract_ast_tokens(latex: str) -> Dict[str, Any]:
    """Extract candidate variables/symbols, functions, numbers, and operators from LaTeX."""
    cleaned = re.sub(r"\\text\{[^}]*\}|\\textrm\{[^}]*\}|\\label\{[^}]*\}|\\tag\{[^}]*\}", " ", latex or "")
    # Capture subscripted tokens like x_i, T_{c}, \alpha_0, \sigma_{xy}
    sub_pattern = re.compile(
        r"(\\[A-Za-z]+|[A-Za-z])_(?:\{([A-Za-z0-9,+-]+)\}|([A-Za-z0-9]))"
    )
    symbols: List[str] = []
    seen_sym = set()

    def _add_sym(tok: str) -> None:
        if tok and tok not in seen_sym:
            seen_sym.add(tok)
            symbols.append(tok)

    masked = cleaned
    for m in sub_pattern.finditer(cleaned):
        base = m.group(1)
        sub = m.group(2) if m.group(2) is not None else m.group(3)
        if base.startswith("\\") and base[1:] in LATEX_COMMANDS_NON_SYMBOL:
            continue
        tok = f"{base}_{{{sub}}}" if len(sub) > 1 else f"{base}_{sub}"
        _add_sym(tok)
    masked = sub_pattern.sub(" ", masked)

    # Greek / LaTeX command symbols
    functions: List[str] = []
    seen_fn = set()
    for m in re.finditer(r"\\([A-Za-z]+)", masked):
        cmd = m.group(1)
        if cmd in KNOWN_FUNCTIONS:
            if cmd not in seen_fn:
                seen_fn.add(cmd)
                functions.append(cmd)
        elif cmd not in LATEX_COMMANDS_NON_SYMBOL:
            _add_sym("\\" + cmd)
    masked = re.sub(r"\\[A-Za-z]+", " ", masked)

    # Plain identifiers (single letters or short alphanumeric identifiers)
    for m in re.finditer(r"\b([A-Za-z][A-Za-z0-9]*)\b", masked):
        ident = m.group(1)
        if ident in KNOWN_FUNCTIONS:
            if ident not in seen_fn:
                seen_fn.add(ident)
                functions.append(ident)
        elif len(ident) == 1:
            _add_sym(ident)
        elif len(ident) <= 4 and ident not in {"dx", "dy", "dz", "dt", "dr", "ds", "and", "for", "with", "where", "if", "else", "otherwise"}:
            _add_sym(ident)

    numbers = sorted(set(re.findall(r"(?<![A-Za-z_])(?:\d+\.\d+|\d+)(?:[eE][+-]?\d+)?", cleaned)))
    balanced, bracket_issues = check_bracket_balance(latex or "")
    return {
        "symbols": symbols,
        "functions": functions,
        "numbers": numbers,
        "brackets_balanced": balanced,
        "bracket_issues": bracket_issues,
    }


# ---------------------------------------------------------------------------
# MathML Recursive Translator (stdlib xml.etree.ElementTree)
# ---------------------------------------------------------------------------

def local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1]
    if ":" in tag:
        return tag.split(":", 1)[1]
    return tag


def _wrap_script_arg(s: str) -> str:
    s = s.strip()
    if not s:
        return "{}"
    if len(s) == 1 and s.isalnum():
        return s
    return "{" + s + "}"


def _wrap_base(s: str) -> str:
    s = s.strip()
    if not s:
        return "{}"
    if len(s) == 1 and s.isalnum():
        return s
    if re.fullmatch(r"\\[A-Za-z]+", s):
        return s
    return "{" + s + "}"


def mathml_to_latex(elem: ET.Element) -> str:
    """Deterministically translate a Presentation MathML subtree into canonical LaTeX."""
    tag = local_tag(elem.tag)
    children = list(elem)
    text = (elem.text or "").strip()

    if tag in ("math", "mrow", "mstyle", "mpadded", "mphantom", "maction", "merror"):
        parts = []
        # Check for piecewise brace pattern: <mo>{</mo><mtable>
        i = 0
        while i < len(children):
            c = children[i]
            ctag = local_tag(c.tag)
            if (
                ctag == "mo"
                and (c.text or "").strip() == "{"
                and i + 1 < len(children)
                and local_tag(children[i + 1].tag) == "mtable"
            ):
                rows = _mtable_rows(children[i + 1])
                parts.append(r"\begin{cases} " + r" \\ ".join(rows) + r" \end{cases}")
                i += 2
                continue
            parts.append(mathml_to_latex(c))
            i += 1
        joined = " ".join(p for p in parts if p)
        return re.sub(r"\s+", " ", joined).strip()

    if tag == "semantics":
        # Prefer Presentation MathML first child so structure is faithfully derived,
        # while annotations are harvested separately by the caller.
        for c in children:
            if local_tag(c.tag) not in ("annotation", "annotation-xml"):
                return mathml_to_latex(c)
        return ""

    if tag == "mi":
        if not text:
            return ""
        if len(text) == 1 and text in UNICODE_TO_LATEX_SYMBOL:
            return UNICODE_TO_LATEX_SYMBOL[text]
        mapped = "".join(UNICODE_TO_LATEX_SYMBOL.get(ch, ch) for ch in text)
        if mapped in KNOWN_FUNCTIONS:
            return "\\" + mapped
        variant = elem.attrib.get("mathvariant", "")
        if variant == "bold" and len(mapped) <= 3:
            return r"\mathbf{" + mapped + "}"
        if len(mapped) > 1 and not mapped.startswith("\\") and mapped.isalpha():
            return r"\mathrm{" + mapped + "}"
        return mapped

    if tag == "mn":
        return text.replace("\u2212", "-")

    if tag == "mo":
        if not text:
            return ""
        if text in UNICODE_TO_LATEX_OP:
            return UNICODE_TO_LATEX_OP[text]
        if text in UNICODE_TO_LATEX_SYMBOL:
            return UNICODE_TO_LATEX_SYMBOL[text]
        return text

    if tag == "mtext":
        if not text:
            return ""
        return r"\text{" + text + "}"

    if tag == "mspace":
        return r"\,"

    if tag == "mfrac":
        if len(children) >= 2:
            num = mathml_to_latex(children[0])
            den = mathml_to_latex(children[1])
            if elem.attrib.get("linethickness") in ("0", "0px", "0pt"):
                return rf"\binom{{{num}}}{{{den}}}"
            return rf"\frac{{{num}}}{{{den}}}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "msqrt":
        inner = " ".join(mathml_to_latex(c) for c in children).strip()
        return rf"\sqrt{{{inner}}}"

    if tag == "mroot":
        if len(children) >= 2:
            base = mathml_to_latex(children[0])
            idx = mathml_to_latex(children[1])
            return rf"\sqrt[{idx}]{{{base}}}"
        return rf"\sqrt{{{' '.join(mathml_to_latex(c) for c in children)}}}"

    if tag == "msup":
        if len(children) >= 2:
            base = _wrap_base(mathml_to_latex(children[0]))
            sup = _wrap_script_arg(mathml_to_latex(children[1]))
            return f"{base}^{sup}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "msub":
        if len(children) >= 2:
            base = _wrap_base(mathml_to_latex(children[0]))
            sub = _wrap_script_arg(mathml_to_latex(children[1]))
            return f"{base}_{sub}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "msubsup":
        if len(children) >= 3:
            base = _wrap_base(mathml_to_latex(children[0]))
            sub = _wrap_script_arg(mathml_to_latex(children[1]))
            sup = _wrap_script_arg(mathml_to_latex(children[2]))
            return f"{base}_{sub}^{sup}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "mover":
        if len(children) >= 2:
            base = mathml_to_latex(children[0])
            over_raw = (children[1].text or "").strip()
            if over_raw in ACCENT_MAP:
                return f"{ACCENT_MAP[over_raw]}{{{base}}}"
            over = mathml_to_latex(children[1])
            return rf"\overset{{{over}}}{{{base}}}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "munder":
        if len(children) >= 2:
            base = mathml_to_latex(children[0])
            under = mathml_to_latex(children[1])
            if base in (r"\sum", r"\prod", r"\lim", r"\max", r"\min", r"\int", r"\inf", r"\sup"):
                return f"{base}_{{{under}}}"
            return rf"\underset{{{under}}}{{{base}}}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "munderover":
        if len(children) >= 3:
            base = mathml_to_latex(children[0])
            under = mathml_to_latex(children[1])
            over = mathml_to_latex(children[2])
            return f"{base}_{{{under}}}^{{{over}}}"
        return " ".join(mathml_to_latex(c) for c in children)

    if tag == "mfenced":
        op = elem.attrib.get("open", "(")
        cl = elem.attrib.get("close", ")")
        seps = elem.attrib.get("separators", ",")
        sep_list = list(seps.replace(" ", "")) or [","]
        rendered = [mathml_to_latex(c) for c in children]
        if len(rendered) == 1 and len(children) == 1 and local_tag(children[0].tag) == "mtable":
            rows = _mtable_rows(children[0])
            if op == "{" and cl == "":
                return r"\begin{cases} " + r" \\ ".join(rows) + r" \end{cases}"
            env = "pmatrix" if op == "(" else ("bmatrix" if op == "[" else "matrix")
            return rf"\begin{{{env}}} " + r" \\ ".join(rows) + rf" \end{{{env}}}"
        out_parts: List[str] = []
        for idx, item in enumerate(rendered):
            if idx > 0:
                sep = sep_list[min(idx - 1, len(sep_list) - 1)]
                out_parts.append(sep)
            out_parts.append(item)
        l_tok = r"\{" if op == "{" else (r"\left." if not op else rf"\left{op}")
        r_tok = r"\}" if cl == "}" else (r"\right." if not cl else rf"\right{cl}")
        return f"{l_tok} {' '.join(out_parts)} {r_tok}"

    if tag == "mtable":
        rows = _mtable_rows(elem)
        return r"\begin{matrix} " + r" \\ ".join(rows) + r" \end{matrix}"

    if tag == "mmultiscripts":
        if not children:
            return ""
        base = _wrap_base(mathml_to_latex(children[0]))
        rest = children[1:]
        post: List[str] = []
        pre: List[str] = []
        in_pre = False
        idx = 0
        while idx < len(rest):
            if local_tag(rest[idx].tag) == "mprescripts":
                in_pre = True
                idx += 1
                continue
            sub_e = rest[idx]
            sup_e = rest[idx + 1] if idx + 1 < len(rest) else None
            sub_s = "" if local_tag(sub_e.tag) == "none" else mathml_to_latex(sub_e)
            sup_s = "" if (sup_e is None or local_tag(sup_e.tag) == "none") else mathml_to_latex(sup_e)
            frag = (f"_{{{sub_s}}}" if sub_s else "") + (f"^{{{sup_s}}}" if sup_s else "")
            if in_pre:
                pre.append(frag)
            else:
                post.append(frag)
            idx += 2
        return (("{}" + "".join(pre)) if pre else "") + base + "".join(post)

    if tag == "menclose":
        inner = " ".join(mathml_to_latex(c) for c in children).strip()
        return rf"\boxed{{{inner}}}" if "box" in elem.attrib.get("notation", "") else inner

    if children:
        return " ".join(mathml_to_latex(c) for c in children).strip()
    return normalize_unicode_math(text)


def _mtable_rows(mtable: ET.Element) -> List[str]:
    rows: List[str] = []
    for child in mtable:
        ctag = local_tag(child.tag)
        if ctag in ("mtr", "mlabeledtr"):
            cells = [mathml_to_latex(td) for td in child if local_tag(td.tag) == "mtd"]
            rows.append(" & ".join(cells))
    return rows


# ---------------------------------------------------------------------------
# Context Miners: Symbol Definitions, Assumptions, Cross-Refs, Reported Metrics
# ---------------------------------------------------------------------------

RE_SYMBOL_DEF_PATTERNS = [
    # "where X denotes/is/represents ..."
    re.compile(
        r"(?:where|here|with|let)\s+\$?(\\[A-Za-z]+(?:_\{?[\w+-]+\}?)?|[A-Za-z](?:_\{?[\w+-]+\}?)?)\$?\s+"
        r"(?:denotes|is|represents|stands\s+for|refers\s+to|equals|indicates|is\s+the)\s+([^.;\n]{4,140})",
        re.IGNORECASE,
    ),
    # ", X is the ..." or "; X denotes ..."
    re.compile(
        r"(?:[,;]\s*|\band\s+)\$?(\\[A-Za-z]+(?:_\{?[\w+-]+\}?)?|[A-Za-z](?:_\{?[\w+-]+\}?)?)\$?\s+"
        r"(?:denotes|is\s+the|is\s+an?|represents)\s+([^.;\n]{4,140})",
        re.IGNORECASE,
    ),
    # Chinese: "其中 X 表示/为/是 ..."
    re.compile(
        r"(?:其中|式中|这里|令)?\s*\$?(\\[A-Za-z]+(?:_\{?[\w+-]+\}?)?|[A-Za-z](?:_\{?[\w+-]+\}?)?)\$?\s*"
        r"(?:表示|代表|定义为|是指|称为|为)\s*([^。；\n]{2,100})"
    ),
]

RE_ASSUMPTION_TRIGGER = re.compile(
    r"\b(?:assum(?:e|ing|ption)|approximat(?:e|ion|ely)|boundary\s+condition|initial\s+condition|"
    r"subject\s+to|provided\s+that|in\s+the\s+limit|valid\s+(?:for|when)|for\s+all|neglecting|"
    r"sufficiently\s+small|stationary|converg(?:e|ence)|positive|non-?zero|invertible|smooth)\b|"
    r"(?:假设|近似|边界条件|初始条件|前提|满足|极限|收敛|非零|正定|光滑|忽略)",
    re.IGNORECASE,
)

RE_CROSS_REF = re.compile(
    r"(?:Eqs?\.?\s*\(?(\d+[a-z]?)\)?|Equation\s*\(?(\d+[a-z]?)\)?|\\eqref\{([^}]+)\}|式\s*[\(（](\d+[a-z]?)[\)）])",
    re.IGNORECASE,
)

RE_METRIC_LINE = re.compile(
    r"\b(accuracy|precision|recall|f1|auc|auroc|rmse|mae|mse|r\^2|r2|mape|p-?value|pearson|spearman|"
    r"sensitivity|specificity|loss|error|bleu|rouge|perplexity|score|mean|median|std|sd|ci|n)\b"
    r"\s*(?:=|:|\bof\b|\bis\b|\bwas\b)?\s*([+-]?\d+(?:\.\d+)?%?(?:\s*(?:\u00b1|\+/-)\s*\d+(?:\.\d+)?%?)?)",
    re.IGNORECASE,
)


def extract_symbol_hints_from_text(text: str, locator: Dict[str, Any]) -> List[Dict[str, Any]]:
    hints: List[Dict[str, Any]] = []
    seen = set()
    for pat in RE_SYMBOL_DEF_PATTERNS:
        for m in pat.finditer(text or ""):
            sym = m.group(1).strip()
            defn = m.group(2).strip(" ,;.")
            if len(sym) == 1 and sym.lower() in ("a", "i") and not re.search(r"\b(?:denotes|represents|equals|is\s+the)\b", m.group(0), re.I):
                continue
            key = (sym, defn[:40].lower())
            if key in seen:
                continue
            seen.add(key)
            # Detect unit hints in parentheses like "(m/s)" or "[kg]"
            unit_m = re.search(r"[\(\[]\s*([A-Za-z0-9/\^\-\*\u00b7\u22c5\u00b0%]+(?:\s*[A-Za-z0-9/\^\-\*]+)?)\s*[\)\]]", defn)
            hints.append({
                "symbol": sym,
                "definition_snippet": defn,
                "unit_hint": unit_m.group(1) if unit_m else None,
                "quote": m.group(0).strip(),
                "provenance_tier": "explicit_in_source",
                "locator": dict(locator),
            })
    return hints


def extract_assumptions_from_text(text: str, locator: Dict[str, Any]) -> List[Dict[str, Any]]:
    assumptions: List[Dict[str, Any]] = []
    if not text:
        return assumptions
    sentences = re.split(r"(?<=[.!?。；;])\s+|\n+", text)
    for sent in sentences:
        s = sent.strip()
        if len(s) < 8:
            continue
        if RE_ASSUMPTION_TRIGGER.search(s):
            assumptions.append({"statement": s[:320], "locator": dict(locator)})
    return assumptions


def extract_cross_refs(text: str) -> List[str]:
    refs: List[str] = []
    for m in RE_CROSS_REF.finditer(text or ""):
        val = next((g for g in m.groups() if g), None)
        if val and val not in refs:
            refs.append(val)
    return refs


def extract_reported_metrics(text: str, locator: Dict[str, Any]) -> List[Dict[str, Any]]:
    metrics: List[Dict[str, Any]] = []
    seen = set()
    for m in RE_METRIC_LINE.finditer(text or ""):
        name = m.group(1).strip()
        val = m.group(2).strip()
        if not val or not re.search(r"\d", val):
            continue
        key = (name.lower(), val)
        if key in seen:
            continue
        seen.add(key)
        start = max(0, m.start() - 40)
        end = min(len(text), m.end() + 40)
        metrics.append({
            "metric": name,
            "value": val,
            "context": text[start:end].strip(),
            "locator": dict(locator),
        })
    return metrics


# ---------------------------------------------------------------------------
# Format-Specific Parsers
# ---------------------------------------------------------------------------

def _elem_plain_text(elem: ET.Element) -> str:
    """Extract clean prose from an XML element, replacing nested formulas with markers."""
    pieces: List[str] = []

    def _walk(node: ET.Element) -> None:
        tag = local_tag(node.tag)
        if tag in ("disp-formula", "inline-formula", "math"):
            fid = node.attrib.get("id", "")
            math_el = node if tag == "math" else _find_first_local(node, "math")
            if math_el is not None:
                ltx = mathml_to_latex(math_el)
                pieces.append(f" ${ltx}$ ")
            else:
                tex_el = _find_first_local(node, "tex-math")
                if tex_el is not None and (tex_el.text or "").strip():
                    pieces.append(f" ${(tex_el.text or '').strip()}$ ")
                elif fid:
                    pieces.append(f" [FORMULA:{fid}] ")
            if node.tail:
                pieces.append(node.tail)
            return
        if node.text:
            pieces.append(node.text)
        for ch in node:
            _walk(ch)
        if node.tail:
            pieces.append(node.tail)

    _walk(elem)
    return re.sub(r"\s+", " ", "".join(pieces)).strip()


def _find_first_local(elem: ET.Element, target_local: str) -> Optional[ET.Element]:
    for node in elem.iter():
        if local_tag(node.tag) == target_local:
            return node
    return None


def _extract_formula_from_xml_node(
    node: ET.Element,
    display_type: str,
    locator: Dict[str, Any],
    context_before: str,
    context_after: str,
) -> Dict[str, Any]:
    xml_id = (
        node.attrib.get("id")
        or node.attrib.get("source_id")
        or node.attrib.get("formula_id")
        or node.attrib.get("rid")
        or ""
    )
    label_el = _find_first_local(node, "label")
    eq_num = (label_el.text or "").strip() if label_el is not None else node.attrib.get("label", "")
    if not eq_num:
        eq_num = "[NOT_REPORTED]"

    math_el = node if local_tag(node.tag) == "math" else _find_first_local(node, "math")
    tex_el = _find_first_local(node, "tex-math")
    ann_tex = None
    for el in node.iter():
        if local_tag(el.tag) == "annotation" and "tex" in el.attrib.get("encoding", "").lower():
            if (el.text or "").strip():
                ann_tex = (el.text or "").strip()
                break

    mathml_latex = mathml_to_latex(math_el) if math_el is not None else ""
    tex_source = ((tex_el.text or "").strip() if tex_el is not None else "") or (ann_tex or "")
    # Clean \begin{document} wrappers inside JATS <tex-math>
    if tex_source:
        m_doc = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", tex_source, re.S)
        if m_doc:
            tex_source = m_doc.group(1).strip()
        tex_source = tex_source.strip("$").strip()

    # Prefer MathML structural parse when present; record tex_source alongside
    chosen_latex = mathml_latex or tex_source
    raw_xml = ET.tostring(node, encoding="unicode")
    if len(raw_xml) > 2000:
        raw_xml = raw_xml[:2000] + "...[truncated]"

    flags, readability = detect_corruption(chosen_latex, raw_xml)
    if math_el is None and not tex_source:
        graphic_el = _find_first_local(node, "graphic")
        if graphic_el is not None:
            flags = sorted(set(flags + ["image_only_formula"]))
            readability = "unreadable"

    loc = dict(locator)
    if xml_id:
        loc["xml_id"] = xml_id

    full_ctx = f"{context_before} {context_after}".strip()
    return {
        "xml_id": xml_id or None,
        "equation_number": eq_num,
        "display_type": display_type,
        "raw_source": raw_xml,
        "latex": chosen_latex,
        "mathml_latex": mathml_latex or None,
        "tex_annotation": tex_source or None,
        "ast_tokens": extract_ast_tokens(chosen_latex),
        "corruption_flags": flags,
        "readability": readability,
        "locator": loc,
        "context_before": context_before[:400],
        "context_after": context_after[:400],
        "extracted_symbol_hints": extract_symbol_hints_from_text(full_ctx, loc),
        "extracted_assumptions": extract_assumptions_from_text(full_ctx, loc),
        "cross_refs": extract_cross_refs(full_ctx),
        "render_crop_path": None,
        "linked_sources": [loc["source_id"]],
    }


def parse_xml_file(
    fpath: Path,
    source_id: str,
    rel_path: str,
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse publisher JATS XML or derived source-formulas.xml catalog."""
    equations: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    metrics: List[Dict[str, Any]] = []

    raw_text = fpath.read_text(encoding="utf-8", errors="replace")
    try:
        root = ET.fromstring(raw_text)
    except ET.ParseError as exc:
        paragraphs.append({
            "source_id": source_id,
            "path": rel_path,
            "page": None,
            "section_id": "xml_parse_error",
            "section_title": "XML Parse Error",
            "paragraph_id": "err_0",
            "text": f"[XML_PARSE_ERROR] {exc}",
        })
        return "xml_malformed", equations, paragraphs, metrics

    root_tag = local_tag(root.tag)
    is_catalog = (
        "formula" in fpath.name.lower()
        or root_tag in ("formulas", "source-formulas", "formula-catalog", "equations")
    )
    fmt = "xml_mathml_catalog" if is_catalog else "xml_jats"

    # Extract tables for reported metrics
    t_idx = 0
    for tw in root.iter():
        if local_tag(tw.tag) in ("table-wrap", "table"):
            t_idx += 1
            tid = tw.attrib.get("id", f"table_{t_idx}")
            t_text = _elem_plain_text(tw)
            if t_text:
                loc = {
                    "source_id": source_id,
                    "path": rel_path,
                    "page": None,
                    "section_id": tid,
                    "section_title": f"Table {tid}",
                    "paragraph_id": f"{tid}_text",
                    "xml_id": tid,
                }
                paragraphs.append({**loc, "text": t_text})
                metrics.extend(extract_reported_metrics(t_text, loc))

    if is_catalog:
        # Derived formula catalog: each disp-formula / formula / equation / math entry
        idx = 0
        for child in root.iter():
            ctag = local_tag(child.tag)
            if ctag in ("disp-formula", "formula", "equation", "inline-formula"):
                idx += 1
                dtype = "inline" if ctag == "inline-formula" else "display"
                loc = {
                    "source_id": source_id,
                    "path": rel_path,
                    "page": child.attrib.get("page"),
                    "section_id": child.attrib.get("section_id") or child.attrib.get("sec_id"),
                    "section_title": child.attrib.get("section_title"),
                    "paragraph_id": child.attrib.get("paragraph_id") or f"catalog_item_{idx}",
                    "xml_id": child.attrib.get("id") or child.attrib.get("source_id"),
                }
                ctx = child.attrib.get("context", "")
                equations.append(_extract_formula_from_xml_node(child, dtype, loc, ctx, ""))
        if not equations:
            # Bare <math> nodes directly under root
            for idx, mnode in enumerate(root.iter(), start=1):
                if local_tag(mnode.tag) == "math":
                    loc = {
                        "source_id": source_id,
                        "path": rel_path,
                        "page": mnode.attrib.get("page"),
                        "section_id": None,
                        "section_title": None,
                        "paragraph_id": f"math_{idx}",
                        "xml_id": mnode.attrib.get("id") or mnode.attrib.get("source_id"),
                    }
                    equations.append(_extract_formula_from_xml_node(mnode, "display", loc, "", ""))
        return fmt, equations, paragraphs, metrics

    # Full publisher XML traversal preserving sec/p hierarchy and formula context
    p_counter = 0

    def _walk_sec(node: ET.Element, sec_id: str, sec_title: str) -> None:
        nonlocal p_counter
        tag = local_tag(node.tag)
        if tag == "sec":
            sec_id = node.attrib.get("id") or f"sec_{len(paragraphs)+1}"
            title_el = next((c for c in node if local_tag(c.tag) == "title"), None)
            if title_el is not None:
                sec_title = _elem_plain_text(title_el)

        children = list(node)
        for idx, ch in enumerate(children):
            ctag = local_tag(ch.tag)
            if ctag == "sec":
                _walk_sec(ch, sec_id, sec_title)
            elif ctag == "p":
                p_counter += 1
                pid = ch.attrib.get("id") or f"p_{p_counter}"
                ptext = _elem_plain_text(ch)
                loc = {
                    "source_id": source_id,
                    "path": rel_path,
                    "page": None,
                    "section_id": sec_id,
                    "section_title": sec_title,
                    "paragraph_id": pid,
                }
                if ptext:
                    paragraphs.append({**loc, "text": ptext})
                    metrics.extend(extract_reported_metrics(ptext, loc))
                # Extract disp-formula and inline-formula nested inside <p>
                for sub in ch.iter():
                    stag = local_tag(sub.tag)
                    if stag in ("disp-formula", "inline-formula"):
                        dtype = "display" if stag == "disp-formula" else "inline"
                        # Next sibling paragraph as after-context if available
                        after_txt = ""
                        if idx + 1 < len(children) and local_tag(children[idx + 1].tag) == "p":
                            after_txt = _elem_plain_text(children[idx + 1])
                        eq = _extract_formula_from_xml_node(sub, dtype, loc, ptext, after_txt)
                        # Only index inline formulas if they look non-trivial (operator or script or >= 4 chars)
                        if dtype == "display" or any(op in eq["latex"] for op in ("=", "<", ">", r"\frac", "_", "^", r"\le", r"\ge")):
                            equations.append(eq)
            elif ctag == "disp-formula":
                prev_txt = _elem_plain_text(children[idx - 1]) if idx > 0 else ""
                next_txt = _elem_plain_text(children[idx + 1]) if idx + 1 < len(children) else ""
                loc = {
                    "source_id": source_id,
                    "path": rel_path,
                    "page": None,
                    "section_id": sec_id,
                    "section_title": sec_title,
                    "paragraph_id": f"after_p_{p_counter}",
                }
                equations.append(_extract_formula_from_xml_node(ch, "display", loc, prev_txt, next_txt))
            elif ctag in ("body", "abstract", "article", "back", "app", "app-group", "front", "article-meta"):
                _walk_sec(ch, sec_id, sec_title)

    _walk_sec(root, "root", "Document")
    return fmt, equations, paragraphs, metrics


def _extract_formulas_from_prose(
    text: str,
    source_id: str,
    rel_path: str,
    page: Optional[int],
    section_id: Optional[str],
    section_title: Optional[str],
    paragraph_id: str,
    is_tex: bool = False,
) -> List[Dict[str, Any]]:
    """Extract display equations and numbered math lines from TeX/MD/PDF prose."""
    eqs: List[Dict[str, Any]] = []
    loc_base = {
        "source_id": source_id,
        "path": rel_path,
        "page": page,
        "section_id": section_id,
        "section_title": section_title,
        "paragraph_id": paragraph_id,
    }

    # 1. Explicit LaTeX display environments & $$...$$ & \[...\]
    patterns = [
        ("env", re.compile(r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}(.*?)\\end\{\1\}", re.S)),
        ("dollar", re.compile(r"\$\$(.+?)\$\$", re.S)),
        ("bracket", re.compile(r"\\\[(.+?)\\\]", re.S)),
    ]
    matched_spans: List[Tuple[int, int]] = []
    for kind, pat in patterns:
        for m in pat.finditer(text):
            body = m.group(2) if kind == "env" else m.group(1)
            body_clean = body.strip()
            if not body_clean:
                continue
            matched_spans.append((m.start(), m.end()))
            eq_num = "[NOT_REPORTED]"
            tag_m = re.search(r"\\tag\{([^}]+)\}", body_clean)
            lbl_m = re.search(r"\\label\{([^}]+)\}", body_clean)
            if tag_m:
                eq_num = f"({tag_m.group(1)})"
            elif lbl_m:
                eq_num = lbl_m.group(1)
            ctx_b = text[max(0, m.start() - 350):m.start()].strip()
            ctx_a = text[m.end():min(len(text), m.end() + 350)].strip()
            flags, readability = detect_corruption(body_clean, m.group(0))
            loc = dict(loc_base)
            if lbl_m:
                loc["xml_id"] = lbl_m.group(1)
            full_ctx = f"{ctx_b} {ctx_a}"
            eqs.append({
                "xml_id": lbl_m.group(1) if lbl_m else None,
                "equation_number": eq_num,
                "display_type": "display",
                "raw_source": m.group(0).strip(),
                "latex": normalize_unicode_math(body_clean),
                "mathml_latex": None,
                "tex_annotation": body_clean if is_tex else None,
                "ast_tokens": extract_ast_tokens(normalize_unicode_math(body_clean)),
                "corruption_flags": flags,
                "readability": readability,
                "locator": loc,
                "context_before": ctx_b[-350:],
                "context_after": ctx_a[:350],
                "extracted_symbol_hints": extract_symbol_hints_from_text(full_ctx, loc),
                "extracted_assumptions": extract_assumptions_from_text(full_ctx, loc),
                "cross_refs": extract_cross_refs(full_ctx),
                "render_crop_path": None,
                "linked_sources": [source_id],
            })

    # 2. Plain-text / PDF equation lines ending with (1), (2a), etc. or containing strong math structure
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        s = line.strip()
        if len(s) < 4 or len(s) > 260:
            continue
        # Skip if already captured inside a LaTeX block
        if any(s in e["raw_source"] for e in eqs):
            continue
        num_m = re.search(r"\((\d+[a-z]?)\)\s*$", s)
        has_eq = bool(re.search(r"[=≈≤≥≠∝\u2248\u2264\u2265]", s))
        has_garble = bool(RE_CID.search(s) or RE_PUA.search(s) or "\ufffd" in s)
        looks_formula = False
        if num_m and (has_eq or has_garble or re.search(r"[\^_/\\+\-*/\u03b1-\u03c9\u0393-\u03a9]", s)):
            looks_formula = True
        elif has_eq and not is_tex and len(s) <= 120:
            # Stand-alone equation line (not a long prose sentence)
            words = re.findall(r"[A-Za-z]{4,}", s)
            if len(words) <= 3 and re.search(r"[+\-*/^_()]|\\[a-z]+|[\u03b1-\u03c9]", s):
                looks_formula = True
        if looks_formula:
            eq_num = f"({num_m.group(1)})" if num_m else "[NOT_REPORTED]"
            expr_part = s[:num_m.start()].strip() if num_m else s
            ctx_b = " ".join(lines[max(0, idx - 3):idx]).strip()
            ctx_a = " ".join(lines[idx + 1:min(len(lines), idx + 4)]).strip()
            norm = normalize_unicode_math(expr_part)
            flags, readability = detect_corruption(norm, s)
            loc = dict(loc_base)
            loc["line_start"] = idx + 1
            loc["line_end"] = idx + 1
            full_ctx = f"{ctx_b} {ctx_a}"
            eqs.append({
                "xml_id": None,
                "equation_number": eq_num,
                "display_type": "display",
                "raw_source": s,
                "latex": norm,
                "mathml_latex": None,
                "tex_annotation": None,
                "ast_tokens": extract_ast_tokens(norm),
                "corruption_flags": flags,
                "readability": readability,
                "locator": loc,
                "context_before": ctx_b[-350:],
                "context_after": ctx_a[:350],
                "extracted_symbol_hints": extract_symbol_hints_from_text(full_ctx, loc),
                "extracted_assumptions": extract_assumptions_from_text(full_ctx, loc),
                "cross_refs": extract_cross_refs(full_ctx),
                "render_crop_path": None,
                "linked_sources": [source_id],
            })
    return eqs


def _order_blocks_column_aware(blocks: List[Tuple[float, float, float, float, str]], page_width: float) -> str:
    """Sort PDF text blocks in reading order, handling 2-column academic layouts."""
    if not blocks or page_width <= 0:
        return "\n".join(b[4].strip() for b in blocks if b[4].strip())
    mid = page_width * 0.5
    narrow = [b for b in blocks if (b[2] - b[0]) < page_width * 0.56]
    left_narrow = [b for b in narrow if b[2] <= mid + page_width * 0.06]
    right_narrow = [b for b in narrow if b[0] >= mid - page_width * 0.06]
    is_two_col = len(left_narrow) >= 2 and len(right_narrow) >= 2

    if not is_two_col:
        ordered = sorted(blocks, key=lambda b: (round(b[1], 1), round(b[0], 1)))
        return "\n".join(b[4].strip() for b in ordered if b[4].strip())

    # Partition into full-width bands (headers/abstract/wide equations) and 2-col regions
    top_wide = []
    left_col = []
    right_col = []
    bottom_wide = []
    min_col_y = min(b[1] for b in (left_narrow + right_narrow))
    max_col_y = max(b[3] for b in (left_narrow + right_narrow))

    for b in blocks:
        if not b[4].strip():
            continue
        width = b[2] - b[0]
        if width >= page_width * 0.56:
            if b[1] <= min_col_y + 10:
                top_wide.append(b)
            elif b[1] >= max_col_y - 10:
                bottom_wide.append(b)
            else:
                left_col.append(b)
        else:
            cx = 0.5 * (b[0] + b[2])
            if cx < mid:
                left_col.append(b)
            else:
                right_col.append(b)

    ordered = (
        sorted(top_wide, key=lambda b: (b[1], b[0]))
        + sorted(left_col, key=lambda b: (b[1], b[0]))
        + sorted(right_col, key=lambda b: (b[1], b[0]))
        + sorted(bottom_wide, key=lambda b: (b[1], b[0]))
    )
    return "\n".join(b[4].strip() for b in ordered)


def _render_pdf_page_crop(
    fpath: Path,
    page_num: int,
    crops_dir: Path,
    source_id: str,
    use_ocr: bool,
) -> Tuple[Optional[str], Optional[str]]:
    """Render a PDF page to PNG via pymupdf or pdftoppm; optional tesseract OCR hint."""
    crops_dir.mkdir(parents=True, exist_ok=True)
    out_png = crops_dir / f"{source_id}_page_{page_num}.png"
    rendered = False

    # Try pymupdf first
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(str(fpath))
        if 1 <= page_num <= len(doc):
            pix = doc[page_num - 1].get_pixmap(dpi=200)
            pix.save(str(out_png))
            rendered = out_png.is_file()
        doc.close()
    except Exception:
        rendered = False

    # Fallback: pdftoppm
    if not rendered and shutil.which("pdftoppm"):
        prefix = crops_dir / f"{source_id}_page_{page_num}_ppm"
        try:
            subprocess.run(
                ["pdftoppm", "-png", "-r", "200", "-f", str(page_num), "-l", str(page_num), str(fpath), str(prefix)],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            candidates = sorted(crops_dir.glob(f"{source_id}_page_{page_num}_ppm*.png"))
            if candidates:
                candidates[0].replace(out_png)
                rendered = out_png.is_file()
        except Exception:
            rendered = False

    if not rendered:
        return None, None

    ocr_hint = None
    if use_ocr and shutil.which("tesseract"):
        try:
            proc = subprocess.run(
                ["tesseract", str(out_png), "stdout", "--psm", "6"],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            if proc.returncode == 0:
                ocr_hint = proc.stdout.decode("utf-8", errors="replace").strip() or None
        except Exception:
            ocr_hint = None

    return str(out_png), ocr_hint


def parse_pdf_file(
    fpath: Path,
    source_id: str,
    rel_path: str,
    crops_dir: Path,
    render_crops: bool,
    ocr_fallback: bool,
    max_crop_pages: int,
) -> Tuple[str, int, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract PDF text with column-aware backend cascade, corruption detection, and crop rendering."""
    pages_text: List[str] = []
    backend = "none"

    # Backend 1: pymupdf
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(str(fpath))
        for page in doc:
            raw_blocks = page.get_text("blocks")
            txt_blocks = [(b[0], b[1], b[2], b[3], b[4]) for b in raw_blocks if len(b) >= 5 and isinstance(b[4], str)]
            pages_text.append(_order_blocks_column_aware(txt_blocks, float(page.rect.width)))
        doc.close()
        backend = "pymupdf"
    except Exception:
        pages_text = []

    # Backend 2: pdfplumber
    if not pages_text:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(str(fpath)) as pdf:
                for page in pdf.pages:
                    pages_text.append(page.extract_text(layout=True) or "")
            backend = "pdfplumber"
        except Exception:
            pages_text = []

    # Backend 3: pypdf / PyPDF2
    if not pages_text:
        try:
            try:
                from pypdf import PdfReader  # type: ignore
            except ImportError:
                from PyPDF2 import PdfReader  # type: ignore
            reader = PdfReader(str(fpath))
            for page in reader.pages:
                pages_text.append(page.extract_text() or "")
            backend = "pypdf"
        except Exception:
            pages_text = []

    # Backend 4: pdftotext CLI
    if not pages_text and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(fpath), "-"],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
            )
            if proc.returncode == 0:
                raw_txt = proc.stdout.decode("utf-8", errors="replace")
                pages_text = raw_txt.split("\x0c")
                if pages_text and not pages_text[-1].strip():
                    pages_text.pop()
                backend = "pdftotext"
        except Exception:
            pages_text = []

    equations: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    metrics: List[Dict[str, Any]] = []
    crops_done = 0

    for p_idx, ptext in enumerate(pages_text, start=1):
        p_flags, _ = detect_corruption(ptext, ptext)
        low_text = len(ptext.strip()) < 40
        needs_crop = low_text or any(f in ("cid_glyph", "pua_glyph", "replacement_char") for f in p_flags)
        crop_path = None
        ocr_hint = None
        if render_crops and needs_crop and crops_done < max_crop_pages:
            crop_path, ocr_hint = _render_pdf_page_crop(fpath, p_idx, crops_dir, source_id, ocr_fallback)
            if crop_path:
                crops_done += 1

        loc = {
            "source_id": source_id,
            "path": rel_path,
            "page": p_idx,
            "section_id": f"page_{p_idx}",
            "section_title": f"Page {p_idx}",
            "paragraph_id": f"p{p_idx}_body",
        }
        paragraphs.append({
            **loc,
            "text": ptext,
            "page_corruption_flags": p_flags,
            "render_crop_path": crop_path,
            "ocr_hint_unverified": ocr_hint,
        })
        metrics.extend(extract_reported_metrics(ptext, loc))

        page_eqs = _extract_formulas_from_prose(
            ptext, source_id, rel_path, p_idx, f"page_{p_idx}", f"Page {p_idx}", f"p{p_idx}_body", is_tex=False
        )
        for eq in page_eqs:
            if crop_path and eq["readability"] != "clean":
                eq["render_crop_path"] = crop_path
                if ocr_hint:
                    eq["ocr_hint_unverified"] = ocr_hint[:500]
            equations.append(eq)

        # If page is scanned/image-only with no extracted formulas, record an explicit image_only placeholder
        if low_text and not page_eqs:
            equations.append({
                "xml_id": None,
                "equation_number": "[NOT_REPORTED]",
                "display_type": "image_only",
                "raw_source": ptext.strip(),
                "latex": "[UNREADABLE]",
                "mathml_latex": None,
                "tex_annotation": None,
                "ast_tokens": {"symbols": [], "functions": [], "numbers": [], "brackets_balanced": True, "bracket_issues": []},
                "corruption_flags": ["image_only_page", "explicit_unreadable"],
                "readability": "unreadable",
                "locator": loc,
                "context_before": "",
                "context_after": "",
                "extracted_symbol_hints": [],
                "extracted_assumptions": [],
                "cross_refs": [],
                "render_crop_path": crop_path,
                "ocr_hint_unverified": ocr_hint[:500] if ocr_hint else None,
                "linked_sources": [source_id],
            })

    return backend, len(pages_text), equations, paragraphs, metrics


def parse_text_or_tex_file(
    fpath: Path,
    source_id: str,
    rel_path: str,
    is_tex: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse .tex, .md, or .txt into sections, paragraphs, equations, and metrics."""
    text = fpath.read_text(encoding="utf-8", errors="replace")
    equations: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    metrics: List[Dict[str, Any]] = []

    # Split by headings (Markdown # or LaTeX \section)
    sec_pat = re.compile(r"^(?:#{1,4}\s+(.+)|\\(?:sub)*section\*?\{([^}]+)\})\s*$", re.M)
    matches = list(sec_pat.finditer(text))
    sections: List[Tuple[str, str, str]] = []
    if not matches:
        sections.append(("sec_1", "Document", text))
    else:
        if matches[0].start() > 0:
            sections.append(("sec_0", "Preamble", text[:matches[0].start()]))
        for idx, m in enumerate(matches):
            title = (m.group(1) or m.group(2) or f"Section {idx+1}").strip()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            sections.append((f"sec_{idx+1}", title, text[m.end():end]))

    p_counter = 0
    for sec_id, sec_title, body in sections:
        p_counter += 1
        pid = f"{sec_id}_p{p_counter}"
        loc = {
            "source_id": source_id,
            "path": rel_path,
            "page": None,
            "section_id": sec_id,
            "section_title": sec_title,
            "paragraph_id": pid,
        }
        paragraphs.append({**loc, "text": body.strip()})
        metrics.extend(extract_reported_metrics(body, loc))
        equations.extend(
            _extract_formulas_from_prose(body, source_id, rel_path, None, sec_id, sec_title, pid, is_tex=is_tex)
        )
    return equations, paragraphs, metrics


def parse_tabular_or_json_file(
    fpath: Path,
    source_id: str,
    rel_path: str,
) -> Tuple[bool, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse CSV/TSV/JSON data files to detect recomputable raw data vs summary metrics."""
    paragraphs: List[Dict[str, Any]] = []
    metrics: List[Dict[str, Any]] = []
    recomputable = False

    ext = fpath.suffix.lower()
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        try:
            with fpath.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                rows = list(csv.reader(fh, delimiter=delim))
            if len(rows) >= 2:
                headers = rows[0]
                data_rows = rows[1:]
                # Heuristic: >= 5 numeric data rows suggests recomputable tabular dataset
                numeric_rows = sum(1 for r in data_rows if any(re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", c.strip()) for c in r))
                recomputable = numeric_rows >= 5
                summary_txt = f"Headers: {headers}; rows={len(data_rows)}; sample={data_rows[:3]}"
                loc = {
                    "source_id": source_id,
                    "path": rel_path,
                    "page": None,
                    "section_id": "table_data",
                    "section_title": fpath.name,
                    "paragraph_id": "rows_1_to_" + str(len(data_rows)),
                }
                paragraphs.append({**loc, "text": summary_txt})
                for r_i, row in enumerate(data_rows[:50], start=1):
                    row_str = ", ".join(f"{headers[c_i]}={row[c_i]}" for c_i in range(min(len(headers), len(row))))
                    metrics.extend(extract_reported_metrics(row_str, {**loc, "paragraph_id": f"row_{r_i}"}))
        except Exception:
            pass
    elif ext == ".json":
        try:
            obj = json.loads(fpath.read_text(encoding="utf-8", errors="replace"))
            txt = json.dumps(obj, ensure_ascii=False)
            loc = {
                "source_id": source_id,
                "path": rel_path,
                "page": None,
                "section_id": "json_root",
                "section_title": fpath.name,
                "paragraph_id": "json_payload",
            }
            paragraphs.append({**loc, "text": txt[:8000]})
            metrics.extend(extract_reported_metrics(txt[:8000], loc))
            if isinstance(obj, list) and len(obj) >= 5:
                recomputable = True
            elif isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, list) and len(v) >= 5 and all(isinstance(x, (int, float, dict)) for x in v[:5]):
                        recomputable = True
        except Exception:
            pass
    return recomputable, paragraphs, metrics


# ---------------------------------------------------------------------------
# Cross-Linking & Symbol Glossary Aggregation
# ---------------------------------------------------------------------------

def merge_and_assign_eq_ids(equations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Cross-link publisher-source.xml and source-formulas.xml entries by xml_id and assign EQ-###."""
    merged: List[Dict[str, Any]] = []
    by_xml_id: Dict[str, Dict[str, Any]] = {}

    for eq in equations:
        xid = eq.get("xml_id")
        if xid and xid in by_xml_id:
            existing = by_xml_id[xid]
            for sid in eq.get("linked_sources", []):
                if sid not in existing["linked_sources"]:
                    existing["linked_sources"].append(sid)
            # Enrich missing context/locator fields from whichever copy has them
            for k in ("context_before", "context_after"):
                if not existing.get(k) and eq.get(k):
                    existing[k] = eq[k]
            for lk in ("page", "section_id", "section_title", "paragraph_id"):
                if not existing["locator"].get(lk) and eq["locator"].get(lk):
                    existing["locator"][lk] = eq["locator"][lk]
            if existing["equation_number"] == "[NOT_REPORTED]" and eq["equation_number"] != "[NOT_REPORTED]":
                existing["equation_number"] = eq["equation_number"]
            if not existing.get("mathml_latex") and eq.get("mathml_latex"):
                existing["mathml_latex"] = eq["mathml_latex"]
                existing["latex"] = eq["mathml_latex"]
                existing["ast_tokens"] = extract_ast_tokens(existing["latex"])
            existing["extracted_symbol_hints"].extend(eq.get("extracted_symbol_hints", []))
            existing["extracted_assumptions"].extend(eq.get("extracted_assumptions", []))
            for cr in eq.get("cross_refs", []):
                if cr not in existing["cross_refs"]:
                    existing["cross_refs"].append(cr)
            continue
        merged.append(eq)
        if xid:
            by_xml_id[xid] = eq

    for idx, eq in enumerate(merged, start=1):
        eq["eq_id"] = f"EQ-{idx:03d}"
    return merged


def build_symbol_glossary_candidates(
    equations: List[Dict[str, Any]],
    paragraphs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Aggregate symbol appearances and first-definition candidates across all sources."""
    mentions: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    appearances: Dict[str, List[str]] = defaultdict(list)

    for eq in equations:
        eq_id = eq["eq_id"]
        for sym in eq.get("ast_tokens", {}).get("symbols", []):
            if eq_id not in appearances[sym]:
                appearances[sym].append(eq_id)
        for hint in eq.get("extracted_symbol_hints", []):
            mentions[hint["symbol"]].append(hint)

    for para in paragraphs:
        loc = {
            "source_id": para.get("source_id"),
            "path": para.get("path"),
            "page": para.get("page"),
            "section_id": para.get("section_id"),
            "section_title": para.get("section_title"),
            "paragraph_id": para.get("paragraph_id"),
        }
        for hint in extract_symbol_hints_from_text(para.get("text", ""), loc):
            mentions[hint["symbol"]].append(hint)

    glossary: Dict[str, Any] = {}
    all_syms = sorted(set(appearances.keys()) | set(mentions.keys()))
    for sym in all_syms:
        m_list = mentions.get(sym, [])
        # Deduplicate definition snippets
        unique_defs: List[Dict[str, Any]] = []
        seen_d = set()
        for m in m_list:
            key = re.sub(r"\s+", " ", m["definition_snippet"].lower())[:50]
            if key not in seen_d:
                seen_d.add(key)
                unique_defs.append(m)
        overloaded = len(unique_defs) >= 2
        glossary[sym] = {
            "symbol": sym,
            "appears_in_equations": appearances.get(sym, []),
            "first_definition": unique_defs[0] if unique_defs else None,
            "all_definitions": unique_defs,
            "status": "defined_in_source" if unique_defs else "[NOT_REPORTED]",
            "potential_overload": overloaded,
        }
    return glossary


# ---------------------------------------------------------------------------
# Case Brief & Output Contract Inspector
# ---------------------------------------------------------------------------

def extract_contract_fields(output_contract: Any) -> List[str]:
    """Extract required top-level field names from arbitrary Harbor output_contract formats."""
    fields: List[str] = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and "name" in item:
                fields.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if "required" in output_contract and isinstance(output_contract["required"], list):
            fields.extend(str(x) for x in output_contract["required"])
        if "required_fields" in output_contract and isinstance(output_contract["required_fields"], list):
            fields.extend(str(x) for x in output_contract["required_fields"])
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            for k in output_contract["properties"].keys():
                if k not in fields:
                    fields.append(str(k))
        if "fields" in output_contract:
            sub = output_contract["fields"]
            if isinstance(sub, list):
                for item in sub:
                    name = item["name"] if isinstance(item, dict) and "name" in item else str(item)
                    if name not in fields:
                        fields.append(name)
            elif isinstance(sub, dict):
                for k in sub.keys():
                    if k not in fields:
                        fields.append(str(k))
        if not fields:
            # Direct mapping of field_name -> description/type
            meta_keys = {"schema_version", "version", "description", "format", "type", "notes"}
            for k in output_contract.keys():
                if k not in meta_keys:
                    fields.append(str(k))
    return fields


def sha256_prefix(fpath: Path) -> str:
    h = hashlib.sha256()
    with fpath.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:12]


# ---------------------------------------------------------------------------
# Main Pipeline
# ---------------------------------------------------------------------------

def run_extract(
    input_dir: Path,
    work_dir: Path,
    render_crops: bool = True,
    ocr_fallback: bool = False,
    max_crop_pages: int = 6,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")

    work_dir.mkdir(parents=True, exist_ok=True)
    crops_dir = work_dir / "crops"
    caps = probe_capabilities()

    # 1. Read case.json and task.md
    case_path = input_dir / "case.json"
    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8", errors="replace"))

    task_md_path = input_dir / "task.md"
    task_md_text = task_md_path.read_text(encoding="utf-8", errors="replace") if task_md_path.is_file() else ""

    case_id = case_data.get("case_id") or case_data.get("id") or "[NOT_REPORTED]"
    output_contract = case_data.get("output_contract", {})
    contract_fields = extract_contract_fields(output_contract)

    # 2. Discover & parse all source files (excluding case.json / task.md themselves from paper sources,
    #    though we still index task.md separately if it embeds inline target formulas!)
    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    sources: List[Dict[str, Any]] = []
    all_equations: List[Dict[str, Any]] = []
    all_paragraphs: List[Dict[str, Any]] = []
    all_metrics: List[Dict[str, Any]] = []
    has_recomputable_data = False
    has_mathml_xml = False

    # Process publisher-source.xml BEFORE source-formulas.xml so full context wins during cross-linking
    def _sort_priority(p: Path) -> Tuple[int, str]:
        name = p.name.lower()
        if "publisher-source" in name:
            return (0, str(p))
        if "source-formulas" in name:
            return (1, str(p))
        return (2, str(p))

    src_idx = 0
    for fpath in sorted(all_files, key=_sort_priority):
        rel = fpath.relative_to(input_dir).as_posix()
        if rel in ("case.json", "task.md"):
            continue
        src_idx += 1
        source_id = f"SRC-{src_idx:02d}"
        ext = fpath.suffix.lower()
        fsize = fpath.stat().st_size
        fhash = sha256_prefix(fpath)

        eqs: List[Dict[str, Any]] = []
        paras: List[Dict[str, Any]] = []
        mets: List[Dict[str, Any]] = []
        fmt = "other"
        backend = "stdlib"
        page_count: Optional[int] = None

        if ext in (".xml", ".nxml", ".jats", ".mml"):
            fmt, eqs, paras, mets = parse_xml_file(fpath, source_id, rel)
            if any(e.get("mathml_latex") for e in eqs):
                has_mathml_xml = True
            backend = "xml.etree.ElementTree"
        elif ext == ".pdf":
            fmt = "pdf"
            backend, page_count, eqs, paras, mets = parse_pdf_file(
                fpath, source_id, rel, crops_dir, render_crops, ocr_fallback, max_crop_pages
            )
        elif ext in (".tex", ".latex"):
            fmt = "tex"
            eqs, paras, mets = parse_text_or_tex_file(fpath, source_id, rel, is_tex=True)
        elif ext in (".md", ".markdown", ".txt", ".rst"):
            fmt = "markdown" if ext in (".md", ".markdown") else "text"
            eqs, paras, mets = parse_text_or_tex_file(fpath, source_id, rel, is_tex=False)
        elif ext in (".csv", ".tsv", ".json"):
            fmt = ext.lstrip(".")
            recomp, paras, mets = parse_tabular_or_json_file(fpath, source_id, rel)
            if recomp:
                has_recomputable_data = True
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"):
            fmt = "image"
            loc = {
                "source_id": source_id,
                "path": rel,
                "page": None,
                "section_id": "image_asset",
                "section_title": fpath.name,
                "paragraph_id": "img_1",
            }
            ocr_hint = None
            if ocr_fallback and shutil.which("tesseract"):
                try:
                    proc = subprocess.run(
                        ["tesseract", str(fpath), "stdout", "--psm", "6"],
                        check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                    )
                    if proc.returncode == 0:
                        ocr_hint = proc.stdout.decode("utf-8", errors="replace").strip() or None
                except Exception:
                    ocr_hint = None
            eqs.append({
                "xml_id": None,
                "equation_number": "[NOT_REPORTED]",
                "display_type": "image_only",
                "raw_source": rel,
                "latex": "[UNREADABLE]",
                "mathml_latex": None,
                "tex_annotation": None,
                "ast_tokens": {"symbols": [], "functions": [], "numbers": [], "brackets_balanced": True, "bracket_issues": []},
                "corruption_flags": ["image_only_formula", "explicit_unreadable"],
                "readability": "unreadable",
                "locator": loc,
                "context_before": "",
                "context_after": "",
                "extracted_symbol_hints": [],
                "extracted_assumptions": [],
                "cross_refs": [],
                "render_crop_path": str(fpath),
                "ocr_hint_unverified": ocr_hint[:500] if ocr_hint else None,
                "linked_sources": [source_id],
            })

        sources.append({
            "source_id": source_id,
            "path": rel,
            "format": fmt,
            "bytes": fsize,
            "sha256_prefix": fhash,
            "backend": backend,
            "page_count": page_count,
            "equations_extracted": len(eqs),
            "paragraphs_indexed": len(paras),
            "metrics_detected": len(mets),
        })
        all_equations.extend(eqs)
        all_paragraphs.extend(paras)
        all_metrics.extend(mets)

    merged_equations = merge_and_assign_eq_ids(all_equations)
    symbol_glossary = build_symbol_glossary_candidates(merged_equations, all_paragraphs)

    clean_eqs = [e for e in merged_equations if e["readability"] == "clean"]
    degraded_eqs = [e for e in merged_equations if e["readability"] == "degraded"]
    unreadable_eqs = [e for e in merged_equations if e["readability"] == "unreadable"]

    missing_objects: List[str] = []
    if len(clean_eqs) == 0 and len(degraded_eqs) == 0:
        missing_objects.append("explicit_formulas")
    if not has_recomputable_data:
        missing_objects.append("recomputable_raw_data_or_per_item_predictions")

    # Determine honest evidence sufficiency ceiling
    if len(merged_equations) == 0:
        status_guidance = "partial_or_insufficient_evidence_required"
        guidance_reason = (
            "No explicit formula objects were extracted from source materials. "
            "Verify explicitly reported metrics/conditions if present, and report "
            "partial or insufficient_evidence for any requested derivation or recomputation "
            "without reverse-engineering missing formulas or zero-filling unknown variables."
        )
    elif len(unreadable_eqs) > 0 and len(clean_eqs) == 0:
        status_guidance = "partial_or_unreadable_inspection_required"
        guidance_reason = (
            "All extracted formulas show severe glyph corruption or image-only status. "
            "Inspect rendered crops in work_dir/crops or report [UNREADABLE] explicitly."
        )
    else:
        status_guidance = "complete_capable"
        guidance_reason = (
            "Explicit formula representations are present. Proceed to symbolic, dimensional, "
            "and numerical verification while explicitly flagging any unreadable equations, "
            "missing raw inputs, or unstated assumptions."
        )

    evidence_sufficiency = {
        "equation_count": len(merged_equations),
        "clean_equation_count": len(clean_eqs),
        "degraded_equation_count": len(degraded_eqs),
        "unreadable_equation_count": len(unreadable_eqs),
        "has_explicit_formulas": len(merged_equations) > 0 and (len(clean_eqs) + len(degraded_eqs)) > 0,
        "has_mathml_xml": has_mathml_xml,
        "has_recomputable_data": has_recomputable_data,
        "has_reported_metrics": len(all_metrics) > 0,
        "missing_objects": missing_objects,
        "status_guidance": status_guidance,
        "guidance_reason": guidance_reason,
    }

    case_brief = {
        "schema_version": "1.0",
        "case_id": case_id,
        "output_contract_raw": output_contract,
        "required_contract_fields": contract_fields,
        "task_md_present": task_md_path.is_file(),
        "task_md_excerpt": task_md_text[:1600],
        "capabilities": caps,
        "sources_inventory": sources,
        "evidence_sufficiency": evidence_sufficiency,
    }

    formula_index = {
        "schema_version": "1.0",
        "case_id": case_id,
        "sources": sources,
        "evidence_sufficiency": evidence_sufficiency,
        "equations": merged_equations,
        "symbol_glossary_candidates": symbol_glossary,
        "reported_metrics": all_metrics,
        "paragraphs": all_paragraphs,
    }

    (work_dir / "case_brief.json").write_text(
        json.dumps(case_brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (work_dir / "formula_index.json").write_text(
        json.dumps(formula_index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return case_brief, formula_index


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Extract and index formulas, MathML, PDFs, symbols, and evidence locators.")
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for case_brief.json and formula_index.json.")
    ap.add_argument("--render-crops", action="store_true", default=True, help="Render PNG crops for corrupted/scanned PDF pages.")
    ap.add_argument("--no-render-crops", dest="render_crops", action="store_false", help="Disable PDF page crop rendering.")
    ap.add_argument("--ocr-fallback", action="store_true", default=False, help="Run optional tesseract OCR hint on rendered crops.")
    ap.add_argument("--max-crop-pages", type=int, default=6, help="Maximum PDF pages to render as PNG crops.")
    args = ap.parse_args(argv)

    try:
        brief, idx = run_extract(
            Path(args.input_dir),
            Path(args.work_dir),
            render_crops=args.render_crops,
            ocr_fallback=args.ocr_fallback,
            max_crop_pages=args.max_crop_pages,
        )
    except Exception as exc:
        sys.stderr.write(f"[ERROR] formula_extract_index failed: {exc}\n")
        return 1

    es = brief["evidence_sufficiency"]
    print(
        f"[OK] case_id={brief['case_id']} | sources={len(brief['sources_inventory'])} | "
        f"equations={es['equation_count']} (clean={es['clean_equation_count']}, "
        f"degraded={es['degraded_equation_count']}, unreadable={es['unreadable_equation_count']}) | "
        f"metrics={len(idx['reported_metrics'])} | guidance={es['status_guidance']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
