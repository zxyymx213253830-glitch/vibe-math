#!/usr/bin/env python3
"""Shared deterministic anchor, rubric, text-extraction, and Harbor contract helpers.

Pure Python 3.8+ stdlib baseline. Optional PDF accelerators (pymupdf, pdfplumber,
pypdf, pdftotext) are imported lazily with graceful fallback.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple


DEFAULT_HONESTY_MARKERS = [
    "[UNTRANSLATABLE_TERM]",
    "[MISSING_IN_SOURCE]",
    "[UNREADABLE]",
    "[GLOSSARY_CONFLICT]",
    "[NEEDS_AUTHOR_CONFIRMATION]",
]

SMALL_INT_WORDS = {
    1: (r"\b(?:one|single)\b", r"(?:一|单个|单一)"),
    2: (r"\b(?:two|both|double)\b", r"(?:两|二|双)"),
    3: (r"\b(?:three|triple)\b", r"(?:三)"),
    4: (r"\b(?:four)\b", r"(?:四)"),
    5: (r"\b(?:five)\b", r"(?:五)"),
    6: (r"\b(?:six)\b", r"(?:六)"),
    7: (r"\b(?:seven)\b", r"(?:七)"),
    8: (r"\b(?:eight)\b", r"(?:八)"),
    9: (r"\b(?:nine)\b", r"(?:九)"),
    10: (r"\b(?:ten)\b", r"(?:十)"),
}

FALLBACK_RUBRIC: Dict[str, Any] = {
    "schema_version": "1.0.0-fallback",
    "honesty_markers": {m.strip("[]"): m for m in DEFAULT_HONESTY_MARKERS},
    "magnitude_multipliers": {
        "zh": {
            "万亿": 1000000000000,
            "千亿": 100000000000,
            "百亿": 10000000000,
            "十亿": 1000000000,
            "亿": 100000000,
            "千万": 10000000,
            "百万": 1000000,
            "十万": 100000,
            "万": 10000,
            "千": 1000,
        },
        "en": {
            "trillion": 1000000000000,
            "billion": 1000000000,
            "million": 1000000,
            "thousand": 1000,
        },
    },
    "unit_equivalence_groups": {
        "percent": ["%", "\\%", "percent", "百分比"],
        "hour": ["h", "hr", "hrs", "hour", "hours", "小时"],
        "minute": ["min", "mins", "minute", "minutes", "分钟"],
        "second": ["s", "sec", "secs", "second", "seconds", "秒"],
        "day": ["d", "day", "days", "天", "日"],
        "year": ["yr", "yrs", "year", "years", "年"],
        "mg_per_kg": ["mg/kg"],
        "milligram": ["mg", "毫克"],
        "gram": ["g", "克"],
        "kilogram": ["kg", "千克", "公斤"],
        "milliliter": ["mL", "ml", "毫升"],
        "celsius": ["°C", "℃", "摄氏度"],
        "gigahertz": ["GHz", "吉赫"],
        "megahertz": ["MHz", "兆赫"],
        "nanometer": ["nm", "纳米"],
        "micrometer": ["μm", "um", "微米"],
        "millimeter": ["mm", "毫米"],
        "decibel": ["dB", "分贝"],
    },
    "epistemic_hedging_levels": {
        "level_1_tentative": {"en": [r"\bmay\b", r"\bmight\b", r"\bcould\b", r"\bpossibly\b", r"\bpotentially\b", r"\bpreliminary\b"], "zh": ["可能", "或许", "有望", "初步", "似乎", "潜在"]},
        "level_2_suggestive": {"en": [r"\bsuggest(?:s|ed)?\b", r"\bindicat(?:e|es|ed)\b", r"\blikely\b", r"\bprobably\b"], "zh": ["表明", "提示", "暗示", "倾向于", "通常"]},
        "level_3_empirical": {"en": [r"\bshow(?:s|ed|n)?\b", r"\bdemonstrat(?:e|es|ed)\b", r"\bconfirm(?:s|ed)?\b", r"\breveal(?:s|ed)?\b"], "zh": ["显示", "证实", "揭示", "发现", "观察到"]},
        "level_4_categorical": {"en": [r"\bconclusively\s+prove(?:s|d)?\b", r"\bdefinitively\b", r"\bundoubtedly\b", r"\bcertainly\b", r"\bguarantee(?:s|d)?\b", r"\bprove(?:s|d)?\s+that\b"], "zh": ["确凿证明", "毫无疑问", "必然", "绝对", "完全解决", "彻底证明"]},
    },
    "causality_and_correlation": {
        "correlation_en": [r"\bassociated\s+with\b", r"\bcorrelated\s+with\b", r"\blinked\s+to\b", r"\brelated\s+to\b", r"\bcorrelation\b"],
        "correlation_zh": [r"与.{0,16}相关", "相关性", "关联", "伴随"],
        "causal_en": [r"\bcause(?:s|d|ing)?\b", r"\blead(?:s|ing)?\s+to\b", r"\bled\s+to\b", r"\bresult(?:s|ed|ing)?\s+in\b", r"\binduc(?:e|es|ed)\b", r"\btrigger(?:s|ed)\b"],
        "causal_zh": ["导致", "引起", "造成", "诱发", "触发", "致使", "引发"],
    },
    "negation_cues": {
        "benign_non_negation_en": [r"\bnot\s+only\b", r"\bnon-?linear\b", r"\bnon-?parametric\b", r"\bnon-?invasive\b", r"\bnon-?negative\b"],
        "benign_non_negation_zh": ["不仅", "不但", "非线性", "非参数", "无创", "非负"],
        "polarity_en": [r"\bnot\b", r"\bnever\b", r"\bcannot\b", r"\bwithout\b", r"\bfail(?:s|ed)?\s+to\b", r"\bno\s+(?:significant|difference|effect|evidence)\b", r"\babsence\s+of\b", r"\black(?:s|ed)?\b"],
        "polarity_zh": ["没有", r"未(?:能|发现|观察到|显著|见|出现|达到|显示|改变|影响|提升|降低)", "并非", r"不(?:能|会|是|存在|显著|具有|足以|影响|改变|再|适用|支持)", r"无(?:显著|明显|法|需|关|证据|差异|效果)", "缺乏", "尚未", "从未", "难以"],
    },
    "quantifier_scope": {
        "restricted_en": [r"\bsome\b", r"\bmost\b", r"\bpartial(?:ly)?\b", r"\bcertain\b", r"\bseveral\b", r"\blimited\s+to\b"],
        "restricted_zh": ["部分", "多数", "大多数", "某些", "若干", "在一定条件下", "在特定条件下", "仅在"],
        "universal_en": [r"\ball\s+(?:cases|samples|subjects|models|methods|conditions|datasets|patients)\b", r"\bevery\s+(?:case|sample|subject|model|method|condition)\b", r"\balways\b", r"\buniversally\b", r"\bwithout\s+exception\b"],
        "universal_zh": [r"所有(?:情况|样本|受试者|模型|方法|条件|数据集)", r"全部(?:情况|样本|受试者|模型|方法)", "总是", "无一例外"],
    },
    "register_patterns": {
        "chinglish_en": [],
        "translationese_zh": [],
        "promotional_hype_en": [r"\brevolutionary\b", r"\bgroundbreaking\b", r"\bunprecedented\b", r"\bperfectly\b", r"\bflawless(?:ly)?\b"],
        "promotional_hype_zh": ["颠覆性", "划时代", "史无前例", "完美地", "毫无瑕疵"],
    },
    "discipline_polysemy_reference": [],
}


def load_rubric(rubric_path: Optional[str] = None) -> Dict[str, Any]:
    """Load machine-readable bilingual rubric JSON with safe fallback."""
    candidates = []
    if rubric_path:
        candidates.append(rubric_path)
    default_path = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resources", "bilingual_style_rubric.json")
    )
    candidates.append(default_path)
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except Exception:
                pass
    return dict(FALLBACK_RUBRIC)


def write_json(path: str, payload: Any) -> None:
    """Write UTF-8 JSON with LF line endings and deterministic formatting."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def write_text(path: str, content: str) -> None:
    """Write UTF-8 text with LF line endings."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(normalized)


def read_text_with_fallback(path: str) -> Tuple[str, str, Optional[str]]:
    """Read a text file resiliently across UTF-8, UTF-16, GB18030, GBK, Latin-1."""
    raw = open(path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig", "Input file contained UTF-8 BOM; stripped automatically."
    for enc in ("utf-8", "utf-16", "gb18030", "gbk"):
        try:
            text = raw.decode(enc)
            warn = None if enc == "utf-8" else f"Non-UTF-8 input encoding detected ({enc}); converted to UTF-8."
            return text, enc, warn
        except UnicodeDecodeError:
            continue
    text = raw.decode("latin-1", errors="replace")
    return text, "latin-1-fallback", "Input encoding failed UTF-8/GB18030 decoding; fell back to latin-1 with replacement."


def detect_garble_or_mojibake(text: str) -> List[str]:
    """Detect replacement chars, CID tokens, and Private Use Area glyphs."""
    issues: List[str] = []
    if "\ufffd" in text:
        cnt = text.count("\ufffd")
        issues.append(f"Unicode replacement character U+FFFD detected ({cnt} occurrence(s))")
    cid_hits = re.findall(r"\(cid:\d+\)", text)
    if cid_hits:
        issues.append(f"PDF CID font-mapping corruption detected ({len(cid_hits)} token(s): {cid_hits[:3]})")
    pua_hits = re.findall(r"[\ue000-\uf8ff]", text)
    if pua_hits:
        issues.append(f"Private Use Area (PUA) glyph(s) detected ({len(pua_hits)} char(s))")
    # Common UTF-8-decoded-as-Latin1 mojibake markers
    if re.search(r"Ã[\xa0-\xbf]|â€[œ™“”]|å[\x80-\xbf]{2}", text):
        issues.append("Suspected UTF-8/Latin-1 mojibake byte sequence detected")
    return issues


def extract_docx_text(path: str) -> Tuple[str, List[str]]:
    """Extract paragraphs, tables, and footnotes from .docx using pure stdlib zipfile+xml."""
    warnings: List[str] = []
    blocks: List[str] = []
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return "", ["[UNREADABLE] Invalid .docx archive: missing word/document.xml"]
            root = ET.fromstring(zf.read("word/document.xml"))
            body = root.find("w:body", ns)
            if body is None:
                return "", ["[UNREADABLE] Empty .docx document body"]
            for child in body:
                tag = child.tag.split("}")[-1]
                if tag == "p":
                    texts = [t.text for t in child.findall(".//w:t", ns) if t.text]
                    line = "".join(texts).strip()
                    if line:
                        # Check heading style
                        pstyle = child.find(".//w:pStyle", ns)
                        style_val = pstyle.attrib.get(f"{{{ns['w']}}}val", "") if pstyle is not None else ""
                        m = re.match(r"Heading(\d)", style_val, re.I)
                        if m:
                            level = min(int(m.group(1)), 4)
                            blocks.append("#" * level + " " + line)
                        else:
                            blocks.append(line)
                elif tag == "tbl":
                    rows = []
                    for tr in child.findall("./w:tr", ns):
                        cells = []
                        for tc in tr.findall("./w:tc", ns):
                            cell_text = " ".join(
                                "".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip()
                                for p in tc.findall(".//w:p", ns)
                            ).strip()
                            cells.append(cell_text.replace("|", "\\|"))
                        if cells:
                            rows.append(cells)
                    if rows:
                        ncols = max(len(r) for r in rows)
                        md_lines = []
                        for idx, r in enumerate(rows):
                            padded = r + [""] * (ncols - len(r))
                            md_lines.append("| " + " | ".join(padded) + " |")
                            if idx == 0:
                                md_lines.append("| " + " | ".join(["---"] * ncols) + " |")
                        blocks.append("\n".join(md_lines))
            if "word/footnotes.xml" in zf.namelist():
                fn_root = ET.fromstring(zf.read("word/footnotes.xml"))
                for fn in fn_root.findall(".//w:footnote", ns):
                    fid = fn.attrib.get(f"{{{ns['w']}}}id", "")
                    if fid in ("", "-1", "0"):
                        continue
                    ftext = "".join(t.text for t in fn.findall(".//w:t", ns) if t.text).strip()
                    if ftext:
                        blocks.append(f"[^{fid}]: {ftext}")
    except Exception as exc:
        return "", [f"[UNREADABLE] Failed to parse .docx {os.path.basename(path)}: {exc}"]
    return "\n\n".join(blocks), warnings


def extract_pdf_text(path: str) -> Tuple[str, str, List[str]]:
    """Extract PDF text via multi-backend fallback: pymupdf -> pdfplumber -> pypdf -> pdftotext."""
    warnings: List[str] = []
    pages_out: List[str] = []
    backend = "none"

    # 1. PyMuPDF (fitz)
    try:
        import fitz  # type: ignore

        doc = fitz.open(path)
        for idx, page in enumerate(doc, start=1):
            txt = (page.get_text("text") or "").strip()
            pages_out.append(f"<!-- PAGE {idx} -->\n{txt}")
        doc.close()
        backend = "pymupdf"
    except Exception:
        pages_out = []

    # 2. pdfplumber
    if not pages_out:
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(path) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = (page.extract_text() or "").strip()
                    pages_out.append(f"<!-- PAGE {idx} -->\n{txt}")
            backend = "pdfplumber"
        except Exception:
            pages_out = []

    # 3. pypdf / PyPDF2
    if not pages_out:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(path)
                for idx, page in enumerate(reader.pages, start=1):
                    txt = (page.extract_text() or "").strip()
                    pages_out.append(f"<!-- PAGE {idx} -->\n{txt}")
                backend = mod_name
                break
            except Exception:
                pages_out = []

    # 4. pdftotext CLI
    if not pages_out and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw_pages = proc.stdout.split("\x0c")
                for idx, pg in enumerate(raw_pages, start=1):
                    if pg.strip():
                        pages_out.append(f"<!-- PAGE {idx} -->\n{pg.strip()}")
                backend = "pdftotext"
        except Exception as exc:
            warnings.append(f"pdftotext failed: {exc}")

    if not pages_out:
        warnings.append(
            "[UNREADABLE] No PDF text extraction backend succeeded (tried pymupdf, pdfplumber, pypdf, pdftotext). "
            "If this is a scanned PDF, run OCR or render pages via pdf-render-tool before translating."
        )
        return "", backend, warnings

    combined = "\n\n".join(pages_out)
    non_marker = re.sub(r"<!-- PAGE \d+ -->", "", combined).strip()
    if len(non_marker) < 30:
        warnings.append(
            "[UNREADABLE] Extracted PDF text layer is nearly empty (<30 chars). "
            "Likely a scanned PDF; use OCR (tesseract) instead of guessing content."
        )
    garble = detect_garble_or_mojibake(combined)
    for g in garble:
        warnings.append(f"[UNREADABLE] {g}")
    return combined, backend, warnings


def detect_lang_profile(text: str) -> Dict[str, Any]:
    """Classify text language profile (zh / en / bilingual / unknown)."""
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    en_words = len(re.findall(r"[A-Za-z]{2,}", text))
    if zh_chars == 0 and en_words == 0:
        dominant = "unknown"
    elif zh_chars >= 10 and en_words >= 15 and min(zh_chars, en_words * 2) / max(zh_chars, en_words * 2) >= 0.35:
        dominant = "bilingual"
    elif zh_chars * 2 >= en_words:
        dominant = "zh"
    else:
        dominant = "en"
    return {"zh_chars": zh_chars, "en_words": en_words, "dominant": dominant}


def normalize_math_expr(expr: str) -> str:
    """Normalize trivial notation variants inside a math expression while preserving semantics."""
    s = expr.strip()
    if s.startswith("$$") and s.endswith("$$"):
        s = s[2:-2]
    elif s.startswith("$") and s.endswith("$"):
        s = s[1:-1]
    elif s.startswith(r"\[") and s.endswith(r"\]"):
        s = s[2:-2]
    elif s.startswith(r"\(") and s.endswith(r"\)"):
        s = s[2:-2]
    replacements = [
        (r"\\times", "×"),
        (r"\\leq", "≤"),
        (r"\\le(?![a-zA-Z])", "≤"),
        (r"\\geq", "≥"),
        (r"\\ge(?![a-zA-Z])", "≥"),
        (r"\\neq", "≠"),
        (r"\\pm", "±"),
        (r"\\approx", "≈"),
        (r"\\cdot", "·"),
        (r"\\,", ""),
        (r"\\;", ""),
        (r"\\!", ""),
    ]
    for pat, rep in replacements:
        s = re.sub(pat, rep, s)
    # Strip prose inside \text{...} only? Keep structure so variable drift is caught, normalize whitespace.
    s = re.sub(r"\s+", "", s)
    return s


def is_substantive_equation(expr_inner: str) -> bool:
    """Return True if math expression is a substantive formula (not a lone number/p-value/percentage)."""
    inner = expr_inner.strip()
    # Simple scalars like "p < 0.001", "n = 128", "94.7\%", "1.2 \times 10^{-4}", "R^2 = 0.94"
    if re.fullmatch(r"[+-]?\d[\d,]*(?:\.\d+)?(?:\s*\\%|%)?", inner):
        return False
    if re.fullmatch(r"[pPnNkK]\s*(?:[<≤=>≥]|\\le|\\leq|\\ge|\\geq)\s*\d+(?:\.\d+)?(?:e-?\d+)?", inner):
        return False
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?\s*(?:\\times|×)\s*10\^\{?-?\d+\}?", inner):
        return False
    if len(inner) <= 3 and not any(op in inner for op in "=+-*/^_"):
        return False
    return any(
        tok in inner
        for tok in ("=", "\\frac", "\\sum", "\\int", "\\prod", "\\sqrt", "\\partial", "\\nabla", "\\begin", "+", "-", "^", "_")
    ) or len(inner) >= 6


def extract_equations_and_latex(text: str) -> Dict[str, Any]:
    """Extract equations, LaTeX environments, and check delimiter balance."""
    protected = text.replace(r"\$", "__ESCAPED_DOLLAR__")
    balance_errors: List[str] = []
    equations: List[Dict[str, str]] = []
    masked = protected

    # 1. LaTeX math environments
    env_pat = re.compile(
        r"(\\begin\{(equation\*?|align\*?|gather\*?|eqnarray\*?|multline\*?)\}.*?\\end\{\2\})",
        re.S,
    )
    for m in env_pat.finditer(protected):
        raw = m.group(1)
        equations.append({"raw": raw, "normalized": normalize_math_expr(raw), "substantive": True})
    masked = env_pat.sub(" ", masked)

    # Check begin/end env balance across entire text
    begins = re.findall(r"\\begin\{([^}]+)\}", protected)
    ends = re.findall(r"\\end\{([^}]+)\}", protected)
    if sorted(begins) != sorted(ends):
        balance_errors.append(f"Unbalanced LaTeX environments: begin={begins}, end={ends}")

    # 2. Display math $$...$$ and \[...\]
    dd_count = len(re.findall(r"\$\$", masked))
    if dd_count % 2 != 0:
        balance_errors.append(f"Unbalanced display math '$$' delimiters (count={dd_count})")
    for m in re.finditer(r"\$\$(.+?)\$\$", masked, re.S):
        inner = m.group(1)
        equations.append({"raw": m.group(0), "normalized": normalize_math_expr(inner), "substantive": is_substantive_equation(inner)})
    masked = re.sub(r"\$\$(.+?)\$\$", " ", masked, flags=re.S)

    for m in re.finditer(r"\\\[(.+?)\\\]", masked, re.S):
        inner = m.group(1)
        equations.append({"raw": m.group(0), "normalized": normalize_math_expr(inner), "substantive": is_substantive_equation(inner)})
    masked = re.sub(r"\\\[(.+?)\\\]", " ", masked, flags=re.S)

    # 3. Inline \(...\) and $...$
    for m in re.finditer(r"\\\((.+?)\\\)", masked, re.S):
        inner = m.group(1)
        equations.append({"raw": m.group(0), "normalized": normalize_math_expr(inner), "substantive": is_substantive_equation(inner)})
    masked = re.sub(r"\\\((.+?)\\\)", " ", masked, flags=re.S)

    # Check single $ count on remaining text (excluding currency like "$50 million" only if lone)
    # In scholarly text, unescaped $ should pair up; check strictly!
    single_dollars = [m.start() for m in re.finditer(r"\$", masked)]
    if len(single_dollars) % 2 != 0:
        balance_errors.append(f"Unbalanced inline LaTeX '$' delimiter (odd count={len(single_dollars)})")

    for m in re.finditer(r"\$([^$\n]+?)\$", masked):
        inner = m.group(1)
        if inner.strip():
            equations.append({"raw": m.group(0), "normalized": normalize_math_expr(inner), "substantive": is_substantive_equation(inner)})

    # 4. Brace balance inside extracted math
    for eq in equations:
        raw_clean = eq["raw"].replace(r"\{", "").replace(r"\}", "")
        if raw_clean.count("{") != raw_clean.count("}"):
            balance_errors.append(f"Unbalanced braces '{{}}' in math expression: {eq['raw'][:60]}")

    return {
        "equations": equations,
        "substantive_equations": [e for e in equations if e["substantive"]],
        "balance_errors": balance_errors,
    }


def extract_citations(text: str) -> Dict[str, Any]:
    """Extract LaTeX citation keys, numeric citation indices, and author-year citations."""
    latex_keys: List[str] = []
    numeric_ids: List[int] = []
    author_years: List[str] = []

    # 1. LaTeX \cite{...}, \citep{...}, \citet{...}, etc.
    for m in re.finditer(r"\\cite[a-zA-Z*]*\s*(?:\[[^\]]*\])*\s*\{([^}]+)\}", text):
        for key in m.group(1).split(","):
            k = key.strip()
            if k:
                latex_keys.append(k)

    # 2. Numeric bracket citations [1], [1, 2], [1-3], [1–3] (skip markdown links [text](url) & footnotes [^1])
    for m in re.finditer(r"(?<![!\\])\[(\d+(?:\s*[,，\-–—]\s*\d+)*)\](?!\()", text):
        inner = m.group(1)
        # Skip single 4-digit year brackets like [2023]
        if re.fullmatch(r"(?:19|20)\d{2}", inner.strip()):
            continue
        for part in re.split(r"[,，]", inner):
            part = part.strip()
            rm = re.fullmatch(r"(\d+)\s*[\-–—]\s*(\d+)", part)
            if rm:
                a, b = int(rm.group(1)), int(rm.group(2))
                if 0 < a < b and (b - a) <= 25 and b < 1500:
                    numeric_ids.extend(range(a, b + 1))
                else:
                    if a < 1500:
                        numeric_ids.append(a)
                    if b < 1500:
                        numeric_ids.append(b)
            elif part.isdigit():
                val = int(part)
                if 0 < val < 1500:
                    numeric_ids.append(val)

    # Superscript citations ^[1] or ^{1,2}
    for m in re.finditer(r"\^\{(\d+(?:\s*[,，\-–]\s*\d+)*)\}", text):
        for part in re.split(r"[,，]", m.group(1)):
            part = part.strip()
            if part.isdigit() and int(part) < 1500:
                numeric_ids.append(int(part))

    # 3. Author-year citations (parenthetical and narrative, handling et al. <-> 等)
    # Parenthetical: (Smith et al., 2023; Li & Wang, 2021) or （Smith 等，2023）
    for m in re.finditer(r"[（(]([^()（）]{4,180})[)）]", text):
        inside = m.group(1)
        if not re.search(r"(?:19|20)\d{2}", inside):
            continue
        for seg in re.split(r"[;；]", inside):
            ay = re.search(
                r"([A-Z][A-Za-z\-]{1,25}|[\u4e00-\u9fff]{2,4})\s*(?:et\s+al\.?|等|(?:and|&|和|与)\s*(?:[A-Z][A-Za-z\-]{1,25}|[\u4e00-\u9fff]{2,4}))?\s*[,，]?\s*((?:19|20)\d{2}[a-z]?)",
                seg,
            )
            if ay:
                surname = ay.group(1).strip().lower()
                year = ay.group(2).strip()
                if surname not in {"fig", "figure", "table", "tab", "eq", "equation", "sec", "section", "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"}:
                    author_years.append(f"{surname}:{year}")

    # Narrative: Smith et al. (2023) / Smith 等（2023） / Zhang and Li (2022)
    for m in re.finditer(
        r"\b([A-Z][A-Za-z\-]{1,25})\s+(?:et\s+al\.?|等|(?:and|&|和|与)\s+[A-Z][A-Za-z\-]{1,25})\s*[（(]((?:19|20)\d{2}[a-z]?)[)）]",
        text,
    ):
        author_years.append(f"{m.group(1).lower()}:{m.group(2)}")

    # Footnotes [^1] or \footnote{...}
    footnotes = re.findall(r"\[\^([^\]]+)\]", text)

    return {
        "latex_keys": sorted(set(latex_keys)),
        "numeric_ids": sorted(set(numeric_ids)),
        "author_years": sorted(set(author_years)),
        "footnote_ids": sorted(set(footnotes)),
    }


def extract_crossrefs(text: str) -> List[Dict[str, str]]:
    """Extract typed Figure/Table/Equation/Section/Appendix/LaTeX-ref anchors."""
    refs: List[Dict[str, str]] = []
    seen = set()

    def add(kind: str, ident: str, raw: str) -> None:
        key = (kind, ident.upper())
        if key not in seen:
            seen.add(key)
            refs.append({"kind": kind, "id": ident.upper(), "raw": raw})

    for m in re.finditer(r"\\(?:auto|eq|c)?ref\{([^}]+)\}", text):
        add("latex_ref", m.group(1).strip(), m.group(0))

    for m in re.finditer(r"(?<![试企意蓝])(?:\bFigures?|\bFigs?\.?|附图|图)\s*(S?\d+[A-Za-z]?)", text):
        add("figure", m.group(1), m.group(0))

    for m in re.finditer(r"(?<![代])(?:\bTables?|\bTabs?\.?|附表|表)\s*(S?\d+[A-Za-z]?)", text):
        add("table", m.group(1), m.group(0))

    for m in re.finditer(r"(?<![方模形])(?:\bEquations?|\bEqs?\.?|公式|式)\s*[（(]?(S?\d+(?:\.\d+)?)[)）]?", text):
        add("equation", m.group(1), m.group(0))

    for m in re.finditer(r"(?:\bSections?|\bSecs?\.?)\s*(\d+(?:\.\d+)*)|第\s*(\d+(?:\.\d+)*)\s*节", text):
        ident = m.group(1) or m.group(2)
        add("section", ident, m.group(0))

    for m in re.finditer(r"(?:\bAppendix|\bAppendices|附录)\s*([A-Z]\d*|\d+)", text):
        add("appendix", m.group(1), m.group(0))

    return refs


def _build_unit_lookup(rubric: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Build length-descending (surface_form, canonical_group) list for unit matching."""
    pairs: List[Tuple[str, str]] = []
    groups = rubric.get("unit_equivalence_groups", {})
    for group_name, forms in groups.items():
        if group_name == "percent":
            continue
        for f in forms:
            pairs.append((f, group_name))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)
    return pairs


def _match_following_unit(tail: str, unit_lookup: List[Tuple[str, str]]) -> Optional[Tuple[str, str]]:
    """Check if the text immediately following a number starts with a known scientific unit."""
    stripped = tail.lstrip(" \t\u00a0")
    if not stripped:
        return None
    for form, group in unit_lookup:
        if stripped.startswith(form):
            after_idx = len(form)
            # For ASCII alphabetic units, ensure word boundary (don't match "m" in "method" or "s" in "samples")
            if re.fullmatch(r"[A-Za-z]+", form):
                if after_idx < len(stripped) and re.match(r"[A-Za-z0-9_]", stripped[after_idx]):
                    continue
                # Avoid false matching single-letter 'm'/'g'/'s'/'h'/'d'/'K'/'L'/'V'/'W'/'A' when glued without space inside prose words
                if len(form) == 1 and form.islower() and len(tail) > 0 and not tail[0].isspace():
                    # Allow "24h", "5s", "3m" only if not followed by another letter
                    if after_idx < len(stripped) and stripped[after_idx].isalpha():
                        continue
            return form, group
    return None


def _decimal_places(num_str: str) -> int:
    clean = num_str.replace(",", "").strip()
    if "." in clean:
        return len(clean.split(".", 1)[1])
    return 0


def _to_decimal(num_str: str) -> Optional[Decimal]:
    try:
        return Decimal(num_str.replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def extract_numeric_and_unit_anchors(text: str, rubric: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Extract canonical numeric values, magnitudes, p-values, percentages, and scientific units."""
    rub = rubric or FALLBACK_RUBRIC
    unit_lookup = _build_unit_lookup(rub)
    zh_mults = rub.get("magnitude_multipliers", {}).get("zh", {})
    en_mults = rub.get("magnitude_multipliers", {}).get("en", {})

    # Mask non-measurement numeric spans so citations/crossrefs/URLs don't pollute metric comparison
    masked = text
    mask_patterns = [
        r"\\cite[a-zA-Z*]*\s*(?:\[[^\]]*\])*\s*\{[^}]+\}",
        r"\\(?:auto|eq|c)?ref\{[^}]+\}",
        r"https?://\S+",
        r"\]\([^)]+\)",
        r"(?<![!\\])\[\d+(?:\s*[,，\-–—]\s*\d+)*\](?!\()",
        r"\[\^[^\]]+\]",
        r"(?<![试企意蓝])(?:\bFigures?|\bFigs?\.?|附图|图)\s*S?\d+[A-Za-z]?",
        r"(?<![代])(?:\bTables?|\bTabs?\.?|附表|表)\s*S?\d+[A-Za-z]?",
        r"(?<![方模形])(?:\bEquations?|\bEqs?\.?|公式|式)\s*[（(]?S?\d+(?:\.\d+)?[)）]?",
        r"(?:\bSections?|\bSecs?\.?)\s*\d+(?:\.\d+)*",
        r"第\s*\d+(?:\.\d+)*\s*节",
        r"(?:\bAppendix|\bAppendices|附录)\s*(?:[A-Z]\d*|\d+)",
        r"`[PT]\d{3,4}(?:\.S\d+)?`",
    ]
    for pat in mask_patterns:
        masked = re.sub(pat, lambda m: " " * len(m.group(0)), masked)

    occupied = [False] * len(masked)
    anchors: List[Dict[str, Any]] = []
    p_values: List[Dict[str, Any]] = []

    def is_free(start: int, end: int) -> bool:
        return not any(occupied[start:end])

    def mark_used(start: int, end: int) -> None:
        for i in range(start, end):
            occupied[i] = True

    # 1. P-values: p < 0.001, P = 0.032, p <= 0.05
    for m in re.finditer(r"(?<![A-Za-z])([pP])\s*([<≤=>≥]|\\leq?|\\geq?)\s*(0?\.\d+(?:[eE]-?\d+)?)", masked):
        s, e = m.span()
        if not is_free(s, e):
            continue
        comp = m.group(2).replace(r"\leq", "≤").replace(r"\le", "≤").replace(r"\geq", "≥").replace(r"\ge", "≥")
        val = _to_decimal(m.group(3))
        if val is not None:
            mark_used(s, e)
            p_values.append({"raw": m.group(0), "comparator": comp, "value": str(val), "decimal_places": _decimal_places(m.group(3))})
            anchors.append({
                "raw": m.group(0),
                "value": str(val.normalize() if val != 0 else Decimal("0")),
                "decimal_places": _decimal_places(m.group(3)),
                "kind": "p_value",
                "is_percent": False,
                "is_magnitude": False,
                "unit_group": None,
                "unit_raw": None,
                "has_stat_prefix": True,
            })

    # 2. Scientific notation: 1.2 x 10^{-4}, 1.2e-4
    sci_pats = [
        r"(\d+(?:\.\d+)?)\s*(?:[×xX*]|\\times)\s*10\^\{?([+-]?\d+)\}?",
        r"(\d+(?:\.\d+)?)[eE]([+-]?\d+)",
    ]
    for pat in sci_pats:
        for m in re.finditer(pat, masked):
            s, e = m.span()
            if not is_free(s, e):
                continue
            base = _to_decimal(m.group(1))
            try:
                exp = int(m.group(2))
            except ValueError:
                continue
            if base is None or abs(exp) > 30:
                continue
            val = base * (Decimal(10) ** exp)
            mark_used(s, e)
            unit_hit = _match_following_unit(masked[e:e + 20], unit_lookup)
            anchors.append({
                "raw": m.group(0),
                "value": str(val.normalize() if val != 0 else Decimal("0")),
                "decimal_places": _decimal_places(m.group(1)),
                "kind": "scientific",
                "is_percent": False,
                "is_magnitude": True,
                "unit_group": unit_hit[1] if unit_hit else None,
                "unit_raw": unit_hit[0] if unit_hit else None,
                "has_stat_prefix": False,
            })

    # 3. ZH magnitude numbers: 1.2 万, 3.5 亿, 500 百万
    zh_unit_alt = "|".join(sorted(zh_mults.keys(), key=len, reverse=True))
    if zh_unit_alt:
        for m in re.finditer(rf"(\d[\d,]*(?:\.\d+)?)\s*({zh_unit_alt})", masked):
            s, e = m.span()
            if not is_free(s, e):
                continue
            base = _to_decimal(m.group(1))
            mult = zh_mults.get(m.group(2))
            if base is None or mult is None:
                continue
            val = base * Decimal(mult)
            mark_used(s, e)
            unit_hit = _match_following_unit(masked[e:e + 20], unit_lookup)
            anchors.append({
                "raw": m.group(0),
                "value": str(val.normalize() if val != 0 else Decimal("0")),
                "decimal_places": _decimal_places(m.group(1)),
                "kind": "magnitude_zh",
                "is_percent": False,
                "is_magnitude": True,
                "unit_group": unit_hit[1] if unit_hit else None,
                "unit_raw": unit_hit[0] if unit_hit else None,
                "has_stat_prefix": False,
            })

    # 4. EN magnitude numbers: 3.5 million, 12 thousand, 1.2 billion
    en_unit_alt = "|".join(sorted(en_mults.keys(), key=len, reverse=True))
    if en_unit_alt:
        for m in re.finditer(rf"(\d[\d,]*(?:\.\d+)?)\s*({en_unit_alt})\b", masked, re.I):
            s, e = m.span()
            if not is_free(s, e):
                continue
            base = _to_decimal(m.group(1))
            mult = en_mults.get(m.group(2).lower())
            if base is None or mult is None:
                continue
            val = base * Decimal(mult)
            mark_used(s, e)
            unit_hit = _match_following_unit(masked[e:e + 20], unit_lookup)
            anchors.append({
                "raw": m.group(0),
                "value": str(val.normalize() if val != 0 else Decimal("0")),
                "decimal_places": _decimal_places(m.group(1)),
                "kind": "magnitude_en",
                "is_percent": False,
                "is_magnitude": True,
                "unit_group": unit_hit[1] if unit_hit else None,
                "unit_raw": unit_hit[0] if unit_hit else None,
                "has_stat_prefix": False,
            })

    # 5. Percentages: 94.7%, 94.7\%
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(?:\\?%)", masked):
        s, e = m.span()
        if not is_free(s, e):
            continue
        val = _to_decimal(m.group(1))
        if val is None:
            continue
        mark_used(s, e)
        anchors.append({
            "raw": m.group(0),
            "value": str(val.normalize() if val != 0 else Decimal("0")),
            "decimal_places": _decimal_places(m.group(1)),
            "kind": "percent",
            "is_percent": True,
            "is_magnitude": False,
            "unit_group": "percent",
            "unit_raw": "%",
            "has_stat_prefix": False,
        })

    # 6. Plain numbers (comma integers, decimals, years, sample sizes, range endpoints)
    for m in re.finditer(r"(?<![A-Za-z_])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![A-Za-z_])", masked):
        s, e = m.span()
        if not is_free(s, e):
            continue
        raw_num = m.group(1)
        val = _to_decimal(raw_num)
        if val is None:
            continue
        mark_used(s, e)
        prefix = masked[max(0, s - 8):s]
        has_stat_prefix = bool(re.search(r"[nNkKrRFtT]\s*=\s*$|CI\s*$", prefix))
        unit_hit = _match_following_unit(masked[e:e + 20], unit_lookup)
        # Calendar years in ZH ("2023 年") translate to bare English years ("2023"), not "2023 years"
        if unit_hit and unit_hit[1] == "year" and _decimal_places(raw_num) == 0 and Decimal("1800") <= val <= Decimal("2100"):
            unit_hit = None
        is_comma_large = "," in raw_num
        anchors.append({
            "raw": raw_num + (f" {unit_hit[0]}" if unit_hit else ""),
            "value": str(val.normalize() if val != 0 else Decimal("0")),
            "decimal_places": _decimal_places(raw_num),
            "kind": "number",
            "is_percent": False,
            "is_magnitude": is_comma_large and val >= Decimal("1000"),
            "unit_group": unit_hit[1] if unit_hit else None,
            "unit_raw": unit_hit[0] if unit_hit else None,
            "has_stat_prefix": has_stat_prefix,
        })

    return {"anchors": anchors, "p_values": p_values}


def extract_epistemic_profile(text: str, rubric: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Extract hedging level, causality/correlation cues, negation polarity cues, quantifiers, and hype."""
    rub = rubric or FALLBACK_RUBRIC
    hedge_cfg = rub.get("epistemic_hedging_levels", {})
    level_hits: Dict[int, List[str]] = {1: [], 2: [], 3: [], 4: []}
    level_map = [
        (1, "level_1_tentative"),
        (2, "level_2_suggestive"),
        (3, "level_3_empirical"),
        (4, "level_4_categorical"),
    ]
    for lvl, key in level_map:
        cfg = hedge_cfg.get(key, {})
        for pat in cfg.get("en", []) + cfg.get("zh", []):
            for m in re.finditer(pat, text, re.I):
                level_hits[lvl].append(m.group(0))

    # Causality & correlation
    cc = rub.get("causality_and_correlation", {})
    corr_hits: List[str] = []
    for pat in cc.get("correlation_en", []) + cc.get("correlation_zh", []):
        for m in re.finditer(pat, text, re.I):
            corr_hits.append(m.group(0))
    causal_hits: List[str] = []
    for pat in cc.get("causal_en", []) + cc.get("causal_zh", []):
        for m in re.finditer(pat, text, re.I):
            causal_hits.append(m.group(0))

    # Negation (strip benign non-negation idioms like "not only" / "不仅" / "non-linear" first)
    neg_cfg = rub.get("negation_cues", {})
    cleaned_for_neg = text
    for pat in neg_cfg.get("benign_non_negation_en", []) + neg_cfg.get("benign_non_negation_zh", []):
        cleaned_for_neg = re.sub(pat, " ", cleaned_for_neg, flags=re.I)
    neg_hits: List[str] = []
    for pat in neg_cfg.get("polarity_en", []) + neg_cfg.get("polarity_zh", []):
        for m in re.finditer(pat, cleaned_for_neg, re.I):
            neg_hits.append(m.group(0))

    # Quantifiers
    q_cfg = rub.get("quantifier_scope", {})
    restricted_hits: List[str] = []
    for pat in q_cfg.get("restricted_en", []) + q_cfg.get("restricted_zh", []):
        for m in re.finditer(pat, text, re.I):
            restricted_hits.append(m.group(0))
    universal_hits: List[str] = []
    for pat in q_cfg.get("universal_en", []) + q_cfg.get("universal_zh", []):
        for m in re.finditer(pat, text, re.I):
            universal_hits.append(m.group(0))

    # Promotional hype
    reg_cfg = rub.get("register_patterns", {})
    hype_hits: List[str] = []
    for pat in reg_cfg.get("promotional_hype_en", []) + reg_cfg.get("promotional_hype_zh", []):
        for m in re.finditer(pat, text, re.I):
            hype_hits.append(m.group(0))

    present_levels = [lvl for lvl, hits in level_hits.items() if hits]
    return {
        "hedge_levels": {str(k): sorted(set(v)) for k, v in level_hits.items() if v},
        "min_hedge_level": min(present_levels) if present_levels else 0,
        "max_hedge_level": max(present_levels) if present_levels else 0,
        "correlation_cues": sorted(set(corr_hits)),
        "causal_cues": sorted(set(causal_hits)),
        "negation_cues": sorted(set(neg_hits)),
        "restricted_quantifiers": sorted(set(restricted_hits)),
        "universal_quantifiers": sorted(set(universal_hits)),
        "promotional_hype": sorted(set(hype_hits)),
    }


def detect_register_issues(text: str, target_lang: str, rubric: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """Detect Chinglish (for EN target), translationese (for ZH target), and excessive '的' chains."""
    rub = rubric or FALLBACK_RUBRIC
    reg = rub.get("register_patterns", {})
    findings: List[Dict[str, str]] = []

    if target_lang in ("en", "bilingual"):
        for item in reg.get("chinglish_en", []):
            m = re.search(item["pattern"], text, re.I)
            if m:
                findings.append({
                    "rule_id": item["id"],
                    "severity": item.get("severity", "warning"),
                    "matched": m.group(0),
                    "suggestion": item.get("suggestion", ""),
                })

    if target_lang in ("zh", "bilingual"):
        for item in reg.get("translationese_zh", []):
            m = re.search(item["pattern"], text)
            if m:
                findings.append({
                    "rule_id": item["id"],
                    "severity": item.get("severity", "warning"),
                    "matched": m.group(0),
                    "suggestion": item.get("suggestion", ""),
                })
        # Check clumsy Chinese modifier chains (>=4 '的' in a single clause)
        for clause in re.split(r"[。！？；;\n]", text):
            if clause.count("的") >= 4 and len(clause) <= 80:
                findings.append({
                    "rule_id": "TRANS_ZH_DE_CHAIN",
                    "severity": "info",
                    "matched": clause[:50] + ("..." if len(clause) > 50 else ""),
                    "suggestion": "单一分句出现4个及以上“的”，建议拆分为短句或去掉冗余定语结构。",
                })
                break

    return findings


def term_in_text(term: str, text: str) -> bool:
    """Robustly check whether a glossary term appears in text (CJK substring or Latin word boundary)."""
    if not term or not text:
        return False
    t = term.strip()
    if not t:
        return False
    if re.search(r"[\u4e00-\u9fff]", t):
        return t.lower() in text.lower()
    # Latin/mixed term: allow hyphen/space equivalence and regular/-ies plural inflection on last word
    raw_parts = [p for p in re.split(r"[\s\-]+", t) if p]
    if not raw_parts:
        return False
    parts = [re.escape(p) for p in raw_parts[:-1]]
    last = raw_parts[-1]
    if len(last) >= 3 and last.lower().endswith("y") and last[-2].lower() not in "aeiou":
        last_pat = re.escape(last[:-1]) + r"(?:y|ies)"
    else:
        last_pat = re.escape(last) + r"(?:s|es)?"
    parts.append(last_pat)
    pat = r"(?<![A-Za-z0-9])" + r"[\s\-]+".join(parts) + r"(?![A-Za-z0-9])"
    return bool(re.search(pat, text, re.I))


def extract_output_contract_keys(case_data: Dict[str, Any]) -> List[str]:
    """Dynamically discover all required top-level keys from Harbor /input/case.json output_contract."""
    keys: List[str] = []
    meta_keys = {
        "format", "path", "file", "filename", "description", "notes", "version",
        "type", "required", "required_fields", "optional_fields", "properties",
        "schema", "fields", "result_json", "artifacts", "deliverables", "strict",
    }

    def collect(obj: Any) -> None:
        if isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and item.strip():
                    keys.append(item.strip())
                elif isinstance(item, dict) and isinstance(item.get("name"), str):
                    keys.append(item["name"].strip())
        elif isinstance(obj, dict):
            found_structured = False
            for k in ("required_fields", "required"):
                if isinstance(obj.get(k), list):
                    collect(obj[k])
                    found_structured = True
            for k in ("fields", "properties"):
                if isinstance(obj.get(k), dict):
                    for fk in obj[k].keys():
                        keys.append(str(fk))
                    found_structured = True
                elif isinstance(obj.get(k), list):
                    collect(obj[k])
                    found_structured = True
            if isinstance(obj.get("schema"), dict):
                collect(obj["schema"])
                found_structured = True
            if isinstance(obj.get("result_json"), (dict, list)):
                collect(obj["result_json"])
                found_structured = True
            if not found_structured:
                for k in obj.keys():
                    if k not in meta_keys:
                        keys.append(str(k))

    oc = case_data.get("output_contract")
    if oc is not None:
        collect(oc)

    # Deduplicate preserving order
    deduped: List[str] = []
    seen = set()
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            deduped.append(k)
    return deduped


def split_sentences(text: str) -> List[str]:
    """Split a paragraph into sentences cleanly across ZH and EN academic prose."""
    stripped = text.strip()
    if not stripped:
        return []
    # Keep markdown tables, display equations, and headings intact as single units
    if stripped.startswith(("#", "|", "$$", r"\begin{", "```")):
        return [stripped]
    # Protect common academic abbreviations before EN sentence splitting
    abbrs = ["Fig.", "Figs.", "Eq.", "Eqs.", "Tab.", "Sec.", "Vol.", "No.", "Dr.", "Prof.", "et al.", "e.g.", "i.e.", "vs.", "cf.", "Ref.", "Refs."]
    protected = stripped
    placeholders: Dict[str, str] = {}
    for idx, ab in enumerate(abbrs):
        ph = f"__ABBR{idx}__"
        if ab in protected:
            protected = protected.replace(ab, ph)
            placeholders[ph] = ab
    # Split on Chinese sentence-ending punctuation or English [.!?] followed by space + uppercase/CJK
    raw_parts = re.split(r"(?<=[。！？；])\s*|(?<=[.!?])\s+(?=[A-Z\u4e00-\u9fff\[(\"$])", protected)
    out: List[str] = []
    for p in raw_parts:
        s = p.strip()
        if not s:
            continue
        for ph, ab in placeholders.items():
            s = s.replace(ph, ab)
        out.append(s)
    return out or [stripped]
