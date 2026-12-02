#!/usr/bin/env python3
"""Script 2: Deterministic cross-chapter structural, numbering, notation,
terminology, closed-loop spine alignment, and surgical-diff ripple auditor.

Supports single-file manuscripts (.md/.tex/.txt) OR directories of sectioned
working chapters. Optionally emits:
  - --output <cross_chapter_audit.json>
  - --glossary-out <global_glossaries_and_tables.md>
  - --init-checkpoint <result.json>  (Stage-2 Harbor early checkpointing)

Python 3.8+ stdlib only.
"""

import argparse
import difflib
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

CHINESE_NUM_MAP = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

GREEK_UNICODE_TO_LATEX = {
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta",
    "ι": r"\iota", "κ": r"\kappa", "λ": r"\lambda", "μ": r"\mu",
    "ν": r"\nu", "ξ": r"\xi", "π": r"\pi", "ρ": r"\rho",
    "σ": r"\sigma", "τ": r"\tau", "υ": r"\upsilon", "φ": r"\phi",
    "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi",
    "Ψ": r"\Psi", "Ω": r"\Omega",
}

LATEX_GREEK_RE = (
    r"\\(?:alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|"
    r"iota|kappa|lambda|mu|nu|xi|pi|rho|sigma|tau|upsilon|phi|varphi|chi|psi|"
    r"omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega)"
)
UNICODE_GREEK_CHARS = "".join(GREEK_UNICODE_TO_LATEX.keys())
SYMBOL_TOKEN_RE = rf"(?:{LATEX_GREEK_RE}|[{UNICODE_GREEK_CHARS}]|[A-Za-z](?:_[A-Za-z0-9{{}}]+|\^[A-Za-z0-9{{}}]+)?)"

COMMON_NON_ACRONYMS = {
    "THE", "AND", "FOR", "WITH", "FROM", "THAT", "THIS", "INTO", "OVER",
    "NOTE", "FIG", "TAB", "EQ", "SEC", "CH", "CHAPTER", "SECTION", "TABLE",
    "FIGURE", "EQUATION", "APPENDIX", "ABSTRACT", "TODO", "TBD", "URL",
    "DOI", "PDF", "CSV", "JSON", "YAML", "UTF", "API", "CLI", "STD", "AVG",
    "MIN", "MAX", "SUM", "ALL", "ANY", "NOT", "YES", "USE", "OUR", "ITS",
    "CAN", "MAY", "ARE", "WAS", "HAS", "HAD", "BUT", "ONE", "TWO", "III",
    "II", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "USA", "IEEE",
    "ACM", "PHD", "MSC", "BSC", "PASS", "FAIL", "WARN", "INFO", "MISSING",
    "SOURCE", "AUTHOR", "CONFIRMED", "CONFLICT", "UNVERIFIED", "ILLUSTRATIVE",
    "RMSE", "MAE", "MSE", "AUC", "BLEU", "ROUGE", "PSNR", "SSIM", "GPU", "CPU",
    "RAM", "VRAM", "SSD", "HTTP", "HTTPS", "HTML", "XML", "SQL", "POSIX",
}

METRIC_CUE_PATTERNS = [
    ("accuracy", r"(?:accuracy|acc\.?|准确率|精确度|分类精度)"),
    ("f1", r"(?:\bf1(?:[-_\s]?score)?\b|F1\s*值|F1\s*分数)"),
    ("precision", r"(?:\bprecision\b|精确率|查准率)"),
    ("recall", r"(?:\brecall\b|召回率|查全率)"),
    ("auc", r"(?:\bauc\b|\broc[-_\s]?auc\b)"),
    ("bleu", r"(?:\bbleu(?:-\d)?\b)"),
    ("rouge", r"(?:\brouge(?:-[l12])?\b)"),
    ("rmse", r"(?:\brmse\b|均方根误差)"),
    ("mae", r"(?:\bmae\b|平均绝对误差)"),
    ("mse", r"(?:\bmse\b|均方误差)"),
    ("psnr", r"(?:\bpsnr\b|峰值信噪比)"),
    ("ssim", r"(?:\bssim\b|结构相似性)"),
    ("latency", r"(?:\blatency\b|inference\s+time|时延|延迟|推理时间)"),
    ("throughput", r"(?:\bthroughput\b|吞吐量)"),
    ("speedup", r"(?:\bspeedup\b|加速比)"),
    ("sample_size", r"(?:\bsamples?\b|\binstances?\b|\bpatients?\b|\bparticipants?\b|样本量|样本数|共\s*\d+\s*例)"),
]

MANUSCRIPT_EXTS = {".md", ".markdown", ".tex", ".latex", ".txt", ".rst"}


def chinese_num_to_int(raw: str) -> Optional[int]:
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    if raw in CHINESE_NUM_MAP:
        return CHINESE_NUM_MAP[raw]
    if "十" in raw:
        parts = raw.split("十")
        if len(parts) == 2:
            t = 1 if parts[0] == "" else CHINESE_NUM_MAP.get(parts[0])
            o = 0 if parts[1] == "" else CHINESE_NUM_MAP.get(parts[1])
            if t is not None and o is not None:
                return t * 10 + o
    return None


def natural_sort_key(text: str) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def canonicalize_symbol(sym: str) -> str:
    s = sym.strip().strip("$")
    for ch, ltx in GREEK_UNICODE_TO_LATEX.items():
        s = s.replace(ch, ltx)
    s = s.replace(r"\varepsilon", r"\epsilon").replace(r"\varphi", r"\phi").replace(r"\vartheta", r"\theta")
    return s


def normalize_definition_tokens(defn: str) -> Set[str]:
    low = defn.lower()
    latin = set(re.findall(r"[a-z]{3,}", low)) - {
        "the", "and", "for", "with", "that", "this", "from", "into", "parameter",
        "value", "number", "term", "factor", "scalar", "vector", "matrix", "set",
        "used", "denoting", "representing", "defined", "denote", "represent",
    }
    cjk_bigrams: Set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", defn):
        for i in range(len(run) - 1):
            cjk_bigrams.add(run[i:i + 2])
    return latin | cjk_bigrams


def definitions_conflict(d1: str, d2: str) -> bool:
    s1 = re.sub(r"\s+", " ", d1.strip().lower())
    s2 = re.sub(r"\s+", " ", d2.strip().lower())
    if not s1 or not s2 or s1 == s2 or s1 in s2 or s2 in s1:
        return False
    t1 = normalize_definition_tokens(d1)
    t2 = normalize_definition_tokens(d2)
    if not t1 or not t2:
        return s1 != s2
    jaccard = len(t1 & t2) / max(len(t1 | t2), 1)
    return jaccard < 0.25


def collect_manuscript_files(paths: List[str]) -> List[Tuple[str, Path]]:
    """Expand file or directory arguments into ordered (rel_label, Path) list."""
    collected: List[Tuple[str, Path]] = []
    for p_str in paths:
        p = Path(p_str).resolve()
        if p.is_file():
            collected.append((p.name, p))
        elif p.is_dir():
            sub_files: List[Path] = []
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__")
                for fn in sorted(filenames, key=natural_sort_key):
                    fp = Path(dirpath) / fn
                    if fp.suffix.lower() in MANUSCRIPT_EXTS and not fn.startswith("."):
                        if fn.lower() in ("global_glossaries_and_tables.md", "readme.md"):
                            continue
                        sub_files.append(fp)
            sub_files.sort(key=lambda f: natural_sort_key(f.relative_to(p).as_posix()))
            for sf in sub_files:
                collected.append((sf.relative_to(p).as_posix(), sf))
    return collected


def extract_chapter_num(heading: str, filename: str = "") -> Optional[int]:
    m = re.search(r"(?:^|\s)(?:Chapter|CHAPTER|Ch\.?)\s*(\d+)\b", heading)
    if m:
        return int(m.group(1))
    m = re.search(r"第\s*([一二三四五六七八九十\d]+)\s*章", heading)
    if m:
        return chinese_num_to_int(m.group(1))
    m = re.match(r"^\s*(\d+)(?:\s+[A-Za-z\u4e00-\u9fff]|\.\s+[A-Za-z\u4e00-\u9fff])", heading)
    if m:
        return int(m.group(1))
    if filename:
        m = re.search(r"(?:ch|chapter|chap)[_\-\s]*0?(\d+)\b", filename, re.I)
        if m:
            return int(m.group(1))
        m = re.match(r"^0?(\d+)[_\-]", os.path.basename(filename))
        if m:
            return int(m.group(1))
    return None


def parse_manuscript(files: List[Tuple[str, Path]]) -> Dict[str, Any]:
    """Parse complete multi-chapter manuscript into structured elements & zones."""
    chapters: List[Dict[str, Any]] = []
    sections: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    equations: List[Dict[str, Any]] = []
    latex_labels: Dict[str, Dict[str, Any]] = {}
    cross_refs: List[Dict[str, Any]] = []
    symbol_defs: List[Dict[str, Any]] = []
    acronym_defs: List[Dict[str, Any]] = []
    acronym_uses: List[Dict[str, Any]] = []
    bilingual_terms: List[Dict[str, Any]] = []
    contributions: List[Dict[str, Any]] = []
    zone_lines: Dict[str, List[Tuple[str, int, str]]] = defaultdict(list)  # zone -> [(rel, lineno, line)]
    chapter_lines: Dict[int, List[Tuple[str, int, str]]] = defaultdict(list)
    honesty_markers: List[Dict[str, Any]] = []

    for rel, fpath in files:
        text = fpath.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        lines = text.splitlines()
        cur_chapter = extract_chapter_num("", rel)
        cur_zone = f"chapter_{cur_chapter}" if cur_chapter is not None else "front_matter"
        in_refs = False
        in_notation = False
        in_contrib_block = False
        in_code_block = False

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            loc = f"{rel}:L{idx}"

            if stripped.startswith("```"):
                in_code_block = not in_code_block
                continue
            if in_code_block:
                continue

            # Track honesty markers
            for hm in re.finditer(r"\[(MISSING_IN_SOURCE(?::[^\]]+)?|TO_BE_CONFIRMED_BY_AUTHOR|CONFLICT_IN_SOURCE(?::[^\]]+)?|UNREADABLE_SOURCE(?::[^\]]+)?|UNVERIFIED_CITATION(?::[^\]]+)?)\]", line):
                honesty_markers.append({"marker": hm.group(0), "locator": loc, "chapter": cur_chapter})

            # Headings
            h_level = 0
            h_title = ""
            m_md = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", stripped)
            m_tex = re.match(r"^\\(chapter|section|subsection|subsubsection)\*?\{(.+?)\}", stripped)
            if m_md:
                h_level = len(m_md.group(1))
                h_title = m_md.group(2).strip()
            elif m_tex:
                h_level = {"chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4}[m_tex.group(1)]
                h_title = m_tex.group(2).strip()
            elif re.match(r"^(?:Chapter\s+\d+|第\s*[一二三四五六七八九十\d]+\s*章)\b", stripped):
                h_level = 1
                h_title = stripped

            if h_level > 0:
                tl = h_title.lower()
                in_refs = any(k in tl for k in ("reference", "bibliography", "参考文献"))
                in_notation = any(k in tl for k in ("notation", "symbol", "符号表", "符号说明", "术语与符号"))
                in_contrib_block = any(k in tl for k in ("contribution", "主要贡献", "创新点", "研究内容", "thesis outline", "论文结构"))

                sec_m = re.match(r"^(?:Section\s+|第\s*)?(\d+\.\d+(?:\.\d+)?)\s*(?:节)?[\s:：.\-]+(.*)$", h_title, re.I)
                is_abs = any(k in tl for k in ("abstract", "摘要"))
                is_conc = any(k in tl for k in ("conclusion", "结论", "总结与展望", "结语"))
                is_app = any(k in tl for k in ("appendix", "附录"))

                if is_abs:
                    cur_zone = "abstract"
                    cur_chapter = 0
                elif in_refs:
                    cur_zone = "references"
                elif is_app:
                    cur_zone = "appendix"
                elif h_level == 1 or re.search(r"(?:Chapter\s+\d+|第\s*[一二三四五六七八九十\d]+\s*章)", h_title, re.I):
                    ch_no = extract_chapter_num(h_title)
                    if ch_no is not None:
                        cur_chapter = ch_no
                        cur_zone = "conclusion" if is_conc else f"chapter_{ch_no}"
                        chapters.append({
                            "id": str(ch_no),
                            "chapter_num": ch_no,
                            "title": h_title,
                            "is_conclusion": is_conc,
                            "locator": loc,
                            "file": rel,
                            "line": idx,
                        })
                    elif sec_m:
                        sid = sec_m.group(1)
                        cur_chapter = int(sid.split(".")[0])
                        cur_zone = "conclusion" if is_conc else f"chapter_{cur_chapter}"
                        sections.append({
                            "id": sid,
                            "chapter": cur_chapter,
                            "level": h_level,
                            "title": h_title,
                            "locator": loc,
                        })
                    elif is_conc:
                        cur_zone = "conclusion"
                else:
                    sid = sec_m.group(1) if sec_m else None
                    if sid:
                        sections.append({
                            "id": sid,
                            "chapter": cur_chapter,
                            "level": h_level,
                            "title": h_title,
                            "locator": loc,
                        })
                    if is_conc and cur_zone != "conclusion":
                        cur_zone = "conclusion"

            # Save line to zone & chapter buffers
            zone_lines[cur_zone].append((rel, idx, line))
            if cur_chapter is not None and cur_chapter > 0 and not in_refs:
                chapter_lines[cur_chapter].append((rel, idx, line))

            if in_refs:
                continue

            # Contribution cue lines in Chapter 1 or Abstract
            if cur_chapter in (0, 1) and h_level == 0:
                if re.search(r"(?:our\s+(?:main\s+)?contributions|main\s+contributions|主要贡献|核心贡献|创新点|本文(?:主要)?工作)", stripped, re.I):
                    in_contrib_block = True
                elif in_contrib_block and stripped == "":
                    # Keep block open for a blank line between heading and list; closed on next heading
                    pass
                if in_contrib_block:
                    cm = re.match(r"^(?:[-*•]|(?:\(?\d+[\)\.、])|(?:[（(][一二三四五六七八九十\d]+[）)]))\s+(.{8,})", stripped)
                    if cm:
                        contributions.append({
                            "text": cm.group(1).strip(),
                            "zone": cur_zone,
                            "chapter": cur_chapter,
                            "locator": loc,
                        })

            # Notation table rows
            if stripped.startswith("|") and stripped.endswith("|") and not re.match(r"^\|[\s:\-|]+\|$", stripped):
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if len(cells) >= 2:
                    c0, c1 = cells[0], cells[1]
                    sym_cell = re.match(rf"^\$?({SYMBOL_TOKEN_RE})\$?$", c0)
                    if sym_cell and (in_notation or "$" in c0 or c0.startswith("\\")) and len(c1) >= 2:
                        if c1.lower() not in ("definition", "meaning", "description", "含义", "说明", "定义", "canonical definition"):
                            symbol_defs.append({
                                "symbol": canonicalize_symbol(sym_cell.group(1)),
                                "raw_symbol": sym_cell.group(1),
                                "definition": c1,
                                "chapter": cur_chapter,
                                "locator": loc,
                                "kind": "notation_table",
                            })

            # Inline symbol definitions
            for sm in re.finditer(
                rf"(?:\$({SYMBOL_TOKEN_RE})\$|\\\(({SYMBOL_TOKEN_RE})\\\)|(?<![A-Za-z0-9\\])([{UNICODE_GREEK_CHARS}]))\s*"
                rf"(?:denotes?|represents?|stands\s+for|is\s+defined\s+as|is\s+the|refers\s+to|表示|代表|定义为|记为|是指|为)\s*"
                rf"([^。.;；,\n]{{2,95}})",
                line
            ):
                raw_s = sm.group(1) or sm.group(2) or sm.group(3)
                defn = sm.group(4).strip(" ,.;:：，。")
                if raw_s and defn:
                    symbol_defs.append({
                        "symbol": canonicalize_symbol(raw_s),
                        "raw_symbol": raw_s,
                        "definition": defn,
                        "chapter": cur_chapter,
                        "locator": loc,
                        "kind": "inline_def",
                    })
            for sm in re.finditer(
                rf"(?:where|with|let|其中|设)\s+(?:\$({SYMBOL_TOKEN_RE})\$|\\\(({SYMBOL_TOKEN_RE})\\\)|([{UNICODE_GREEK_CHARS}]))\s*"
                rf"(?:=|is\s+(?:the|a|an)?|denotes?|represents?|表示|为|是|定义为)\s*([^。.;；,\n]{{2,95}})",
                line, re.I
            ):
                raw_s = sm.group(1) or sm.group(2) or sm.group(3)
                defn = sm.group(4).strip(" ,.;:：，。")
                if raw_s and defn:
                    symbol_defs.append({
                        "symbol": canonicalize_symbol(raw_s),
                        "raw_symbol": raw_s,
                        "definition": defn,
                        "chapter": cur_chapter,
                        "locator": loc,
                        "kind": "where_clause",
                    })

            # Acronym definitions & bilingual terms
            defined_acrs_on_line: Set[str] = set()
            for am in re.finditer(r"([A-Za-z][A-Za-z0-9\-/ ]{3,65})\s*[\(（]\s*([A-Z][A-Z0-9\-]{1,9})\s*[\)）]", line):
                full_form = am.group(1).strip()
                acr = am.group(2).strip()
                if acr not in COMMON_NON_ACRONYMS and not acr.isdigit():
                    # Align full_form start to the first word whose initial matches acr[0]
                    words = full_form.split()
                    if len(words) > 1:
                        target_init = acr[0].lower()
                        for wi in range(len(words) - 1, -1, -1):
                            if words[wi][0].lower() == target_init and (len(words) - wi) >= min(len(acr), 2):
                                words = words[wi:]
                                break
                    if len(words) > 7:
                        words = words[-6:]
                    full_form = " ".join(words)
                    acronym_defs.append({"acronym": acr, "expansion": full_form, "chapter": cur_chapter, "locator": loc})
                    defined_acrs_on_line.add(acr)

            for am in re.finditer(r"([\u4e00-\u9fff]{2,20})\s*[\(（]\s*([A-Za-z][A-Za-z0-9\-/ ]{2,55}?)(?:[,，]\s*([A-Z][A-Z0-9\-]{1,9}))?\s*[\)）]", line):
                zh_term = am.group(1).strip()
                en_part = am.group(2).strip()
                acr_opt = (am.group(3) or "").strip()
                if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,9}", en_part) and en_part not in COMMON_NON_ACRONYMS:
                    acronym_defs.append({"acronym": en_part, "expansion": zh_term, "chapter": cur_chapter, "locator": loc})
                    defined_acrs_on_line.add(en_part)
                else:
                    bilingual_terms.append({"zh": zh_term, "en": en_part, "acronym": acr_opt, "chapter": cur_chapter, "locator": loc})
                    if acr_opt and acr_opt not in COMMON_NON_ACRONYMS:
                        acronym_defs.append({"acronym": acr_opt, "expansion": f"{zh_term} ({en_part})", "chapter": cur_chapter, "locator": loc})
                        defined_acrs_on_line.add(acr_opt)

            # Bare acronym uses (excluding headings and honesty tags)
            if h_level == 0:
                cleaned_for_acr = re.sub(r"\[[A-Z_]+(?::[^\]]+)?\]", " ", line)
                for um in re.finditer(r"\b([A-Z]{2,8})\b", cleaned_for_acr):
                    tok = um.group(1)
                    if tok not in COMMON_NON_ACRONYMS and tok not in defined_acrs_on_line:
                        acronym_uses.append({"acronym": tok, "chapter": cur_chapter, "zone": cur_zone, "locator": loc})

            # Figures / Tables / Equations definitions (distinguish real captions from prose sentences)
            prose_verb_re = re.compile(
                r"^(?:compares?|shows?|illustrates?|presents?|summarizes?|visualizes?|reports?|lists?|"
                r"indicates?|demonstrates?|depicts?|gives?|displays?|provides?|is|are|was|were|can|also|"
                r"所示|显示|对比了|比较了|给出了|展示了|表明|说明|汇总了|列出了)\b",
                re.I,
            )
            fig_cap = re.match(
                r"^(?:\*\*|!\[.*?\]\(.*?\)\s*)?(?:Figure|Fig\.?|图)\s*(\d+(?:[.\-]\d+)?)(?:\*\*)?\s*(?:[:：—–]|(?:\.\s+|\s+)(?=[^\s]))(.+)$",
                stripped, re.I
            )
            if fig_cap:
                cap_body = fig_cap.group(2).strip("* ")
                has_colon = bool(re.match(r"^(?:\*\*|!\[.*?\]\(.*?\)\s*)?(?:Figure|Fig\.?|图)\s*\d+(?:[.\-]\d+)?(?:\*\*)?\s*[:：—–]", stripped, re.I))
                if has_colon or (not prose_verb_re.match(cap_body) and len(cap_body) <= 120):
                    fid = fig_cap.group(1).replace("-", ".")
                    figures.append({"id": fid, "caption": cap_body, "chapter": cur_chapter, "locator": loc})
                else:
                    fig_cap = None

            tab_cap = re.match(
                r"^(?:\*\*)?(?:Table|Tab\.?|表)\s*(\d+(?:[.\-]\d+)?)(?:\*\*)?\s*(?:[:：—–]|(?:\.\s+|\s+)(?=[^\s]))(.+)$",
                stripped, re.I
            )
            if tab_cap:
                cap_body = tab_cap.group(2).strip("* ")
                has_colon = bool(re.match(r"^(?:\*\*)?(?:Table|Tab\.?|表)\s*\d+(?:[.\-]\d+)?(?:\*\*)?\s*[:：—–]", stripped, re.I))
                if has_colon or (not prose_verb_re.match(cap_body) and len(cap_body) <= 120):
                    tid = tab_cap.group(1).replace("-", ".")
                    tables.append({"id": tid, "caption": cap_body, "chapter": cur_chapter, "locator": loc})
                else:
                    tab_cap = None

            for eq_m in re.finditer(r"\\tag\{(\d+(?:[.\-]\d+)?)\}", line):
                equations.append({"id": eq_m.group(1).replace("-", "."), "chapter": cur_chapter, "locator": loc})
            if ("=" in line or "$$" in line or "\\[" in line or "\\begin{equation}" in line) and not re.match(r"^[\|\-\s]+$", stripped):
                eq_end = re.search(r"(?:Eq\.?|Equation|式|公式)?\s*[\(（](\d+[.\-]\d+)[\)）]\s*$", stripped)
                if eq_end:
                    equations.append({"id": eq_end.group(1).replace("-", "."), "chapter": cur_chapter, "locator": loc})

            for lbl_m in re.finditer(r"\\label\{([^}]+)\}", line):
                lbl = lbl_m.group(1).strip()
                latex_labels[lbl] = {"label": lbl, "chapter": cur_chapter, "locator": loc}

            # Cross-references
            if not fig_cap:
                for xm in re.finditer(r"(?:Figure|Fig\.?|图)\s*(\d+(?:[.\-]\d+)?)", line, re.I):
                    cross_refs.append({"kind": "figure", "target": xm.group(1).replace("-", "."), "chapter": cur_chapter, "locator": loc})
            if not tab_cap:
                for xm in re.finditer(r"(?:Table|Tab\.?|表)\s*(\d+(?:[.\-]\d+)?)", line, re.I):
                    cross_refs.append({"kind": "table", "target": xm.group(1).replace("-", "."), "chapter": cur_chapter, "locator": loc})
            if h_level == 0:
                for xm in re.finditer(r"(?:Section|Sec\.?|第)\s*(\d+\.\d+(?:\.\d+)?)\s*(?:节)?", line, re.I):
                    cross_refs.append({"kind": "section", "target": xm.group(1), "chapter": cur_chapter, "locator": loc})
                for xm in re.finditer(r"(?:Equation|Eq\.?|式|公式)\s*[\(（](\d+(?:[.\-]\d+)?)[\)）]", line, re.I):
                    if not re.search(r"[\(（]\d+[.\-]\d+[\)）]\s*$", stripped):
                        cross_refs.append({"kind": "equation", "target": xm.group(1).replace("-", "."), "chapter": cur_chapter, "locator": loc})
                for xm in re.finditer(r"\\(?:eq)?ref\{([^}]+)\}", line):
                    cross_refs.append({"kind": "latex_ref", "target": xm.group(1).strip(), "chapter": cur_chapter, "locator": loc})

    return {
        "chapters": chapters,
        "sections": sections,
        "figures": figures,
        "tables": tables,
        "equations": equations,
        "latex_labels": latex_labels,
        "cross_refs": cross_refs,
        "symbol_defs": symbol_defs,
        "acronym_defs": acronym_defs,
        "acronym_uses": acronym_uses,
        "bilingual_terms": bilingual_terms,
        "contributions": contributions,
        "zone_lines": zone_lines,
        "chapter_lines": chapter_lines,
        "honesty_markers": honesty_markers,
    }


def check_numbering_and_refs(parsed: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []

    # 1. Chapter numbering
    ch_seen: Dict[int, str] = {}
    ch_nums: List[int] = []
    for ch in parsed["chapters"]:
        n = ch["chapter_num"]
        if n in ch_seen:
            findings.append({
                "severity": "error",
                "code": "DUPLICATE_ID",
                "category": "numbering",
                "message": f"Duplicate Chapter {n} heading (first at {ch_seen[n]}, again at {ch['locator']}).",
                "locators": [ch_seen[n], ch["locator"]],
            })
        else:
            ch_seen[n] = ch["locator"]
            ch_nums.append(n)
    if ch_nums:
        expected = list(range(min(ch_nums), max(ch_nums) + 1))
        missing = sorted(set(expected) - set(ch_nums))
        if missing:
            findings.append({
                "severity": "error",
                "code": "NUMBERING_GAP",
                "category": "numbering",
                "message": f"Missing chapter numbers in sequence: {missing} (present: {sorted(ch_nums)}).",
                "locators": [ch["locator"] for ch in parsed["chapters"]],
            })

    # 2. Section numbering
    sec_seen: Dict[str, str] = {}
    sec_by_parent: Dict[Tuple[int, ...], List[Tuple[int, str]]] = defaultdict(list)
    for sec in parsed["sections"]:
        sid = sec["id"]
        if sid in sec_seen:
            findings.append({
                "severity": "error",
                "code": "DUPLICATE_ID",
                "category": "numbering",
                "message": f"Duplicate Section {sid} (first at {sec_seen[sid]}, again at {sec['locator']}).",
                "locators": [sec_seen[sid], sec["locator"]],
            })
        else:
            sec_seen[sid] = sec["locator"]
        parts = [int(p) for p in sid.split(".")]
        if sec["chapter"] is not None and sec["chapter"] > 0 and parts[0] != sec["chapter"]:
            findings.append({
                "severity": "error",
                "code": "CHAPTER_PREFIX_MISMATCH",
                "category": "numbering",
                "message": f"Section {sid} appears inside Chapter {sec['chapter']} at {sec['locator']}.",
                "locators": [sec["locator"]],
            })
        parent = tuple(parts[:-1])
        sec_by_parent[parent].append((parts[-1], sec["locator"]))

    for parent, items in sorted(sec_by_parent.items()):
        nums = sorted(set(x[0] for x in items))
        expected = list(range(1, max(nums) + 1))
        missing = sorted(set(expected) - set(nums))
        if missing:
            p_str = ".".join(str(x) for x in parent)
            findings.append({
                "severity": "error",
                "code": "NUMBERING_GAP",
                "category": "numbering",
                "message": f"Skipped section number(s) under {p_str}: missing {[f'{p_str}.{m}' for m in missing]}.",
                "locators": [x[1] for x in items],
            })

    # 3. Figures, Tables, Equations numbering
    def audit_float_series(kind: str, label_prefix: str, items: List[Dict[str, Any]]) -> Set[str]:
        seen: Dict[str, str] = {}
        by_ch: Dict[Optional[int], List[Tuple[int, str, str]]] = defaultdict(list)
        for it in items:
            iid = it["id"]
            if iid in seen:
                findings.append({
                    "severity": "error",
                    "code": "DUPLICATE_ID",
                    "category": "numbering",
                    "message": f"Duplicate {label_prefix} {iid} (first at {seen[iid]}, again at {it['locator']}).",
                    "locators": [seen[iid], it["locator"]],
                })
            else:
                seen[iid] = it["locator"]
            if "." in iid:
                p_ch, p_seq = [int(x) for x in iid.split(".", 1)]
                if it["chapter"] is not None and it["chapter"] > 0 and p_ch != it["chapter"]:
                    findings.append({
                        "severity": "error",
                        "code": "CHAPTER_PREFIX_MISMATCH",
                        "category": "numbering",
                        "message": f"{label_prefix} {iid} has chapter prefix {p_ch} but is inside Chapter {it['chapter']} at {it['locator']}.",
                        "locators": [it["locator"]],
                    })
                by_ch[p_ch].append((p_seq, iid, it["locator"]))
            elif iid.isdigit():
                by_ch[None].append((int(iid), iid, it["locator"]))
        for ch_key, seq_items in sorted(by_ch.items(), key=lambda kv: -1 if kv[0] is None else kv[0]):
            nums = sorted(set(x[0] for x in seq_items))
            expected = list(range(1, max(nums) + 1))
            missing = sorted(set(expected) - set(nums))
            if missing:
                miss_ids = [f"{ch_key}.{m}" if ch_key is not None else str(m) for m in missing]
                findings.append({
                    "severity": "error",
                    "code": "NUMBERING_GAP",
                    "category": "numbering",
                    "message": f"Skipped {label_prefix} number(s): missing {miss_ids}.",
                    "locators": [x[2] for x in seq_items],
                })
        return set(seen.keys())

    fig_ids = audit_float_series("figure", "Fig.", parsed["figures"])
    tab_ids = audit_float_series("table", "Table", parsed["tables"])
    eq_ids = audit_float_series("equation", "Eq.", parsed["equations"])
    sec_ids = set(sec_seen.keys())
    latex_ids = set(parsed["latex_labels"].keys())

    # 4. Cross-reference resolution + orphan float detection
    referenced_figs: Set[str] = set()
    referenced_tabs: Set[str] = set()
    for xr in parsed["cross_refs"]:
        kind, tgt, loc = xr["kind"], xr["target"], xr["locator"]
        if kind == "section":
            if tgt not in sec_ids:
                findings.append({
                    "severity": "error",
                    "code": "DANGLING_CROSS_REF",
                    "category": "numbering",
                    "message": f"Dangling cross-reference to non-existent Section {tgt} at {loc}.",
                    "locators": [loc],
                })
        elif kind == "figure":
            referenced_figs.add(tgt)
            if tgt not in fig_ids:
                findings.append({
                    "severity": "error",
                    "code": "DANGLING_CROSS_REF",
                    "category": "numbering",
                    "message": f"Dangling cross-reference to non-existent Fig. {tgt} at {loc}.",
                    "locators": [loc],
                })
        elif kind == "table":
            referenced_tabs.add(tgt)
            if tgt not in tab_ids:
                findings.append({
                    "severity": "error",
                    "code": "DANGLING_CROSS_REF",
                    "category": "numbering",
                    "message": f"Dangling cross-reference to non-existent Table {tgt} at {loc}.",
                    "locators": [loc],
                })
        elif kind == "equation":
            if tgt not in eq_ids:
                findings.append({
                    "severity": "error",
                    "code": "DANGLING_CROSS_REF",
                    "category": "numbering",
                    "message": f"Dangling cross-reference to non-existent Eq. ({tgt}) at {loc}.",
                    "locators": [loc],
                })
        elif kind == "latex_ref":
            if tgt not in latex_ids:
                findings.append({
                    "severity": "error",
                    "code": "DANGLING_CROSS_REF",
                    "category": "numbering",
                    "message": f"Dangling LaTeX \\ref{{{tgt}}} with no matching \\label at {loc}.",
                    "locators": [loc],
                })

    for f in parsed["figures"]:
        if f["id"] not in referenced_figs:
            findings.append({
                "severity": "warning",
                "code": "ORPHAN_FLOAT",
                "category": "numbering",
                "message": f"Fig. {f['id']} ({f['locator']}) is never referenced in body text.",
                "locators": [f["locator"]],
            })
    for t in parsed["tables"]:
        if t["id"] not in referenced_tabs:
            findings.append({
                "severity": "warning",
                "code": "ORPHAN_FLOAT",
                "category": "numbering",
                "message": f"Table {t['id']} ({t['locator']}) is never referenced in body text.",
                "locators": [t["locator"]],
            })

    inventory = {
        "chapters": sorted(ch_nums),
        "sections": sorted(sec_ids, key=natural_sort_key),
        "figures": sorted(fig_ids, key=natural_sort_key),
        "tables": sorted(tab_ids, key=natural_sort_key),
        "equations": sorted(eq_ids, key=natural_sort_key),
        "cross_ref_count": len(parsed["cross_refs"]),
    }
    return findings, inventory


def check_notation_and_terminology(
    parsed: Dict[str, Any],
    source_registry: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []

    # 1. Symbol overloading across chapters
    sym_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for sd in parsed["symbol_defs"]:
        sym_groups[sd["symbol"]].append(sd)

    unified_symbols: List[Dict[str, Any]] = []
    for sym, defs in sorted(sym_groups.items()):
        defs_sorted = sorted(defs, key=lambda d: (d["chapter"] if d["chapter"] is not None else 999, d["locator"]))
        canon = defs_sorted[0]
        conflicts = []
        for other in defs_sorted[1:]:
            if definitions_conflict(canon["definition"], other["definition"]):
                conflicts.append(other)
        unified_symbols.append({
            "symbol": sym,
            "canonical_definition": canon["definition"],
            "first_chapter": canon["chapter"],
            "first_locator": canon["locator"],
            "conflict_count": len(conflicts),
        })
        for c in conflicts:
            findings.append({
                "severity": "error",
                "code": "SYMBOL_CONFLICT",
                "category": "notation_term_lock",
                "message": (
                    f"Symbol '{sym}' overloaded across chapters: "
                    f"Ch.{canon['chapter']} ({canon['locator']}) defines '{canon['definition']}', "
                    f"but Ch.{c['chapter']} ({c['locator']}) redefines it as '{c['definition']}'."
                ),
                "locators": [canon["locator"], c["locator"]],
                "symbol": sym,
            })

    # 2. Acronym conflicts, use-before-definition, and redundant redefinition
    acr_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for ad in parsed["acronym_defs"]:
        acr_groups[ad["acronym"]].append(ad)

    unified_acronyms: List[Dict[str, Any]] = []
    first_def_chapter: Dict[str, Tuple[int, str]] = {}
    for acr, defs in sorted(acr_groups.items()):
        defs_sorted = sorted(defs, key=lambda d: (d["chapter"] if d["chapter"] is not None else 999, d["locator"]))
        canon = defs_sorted[0]
        first_ch = canon["chapter"] if canon["chapter"] is not None else 0
        first_def_chapter[acr] = (first_ch, canon["locator"])
        conflicts = []
        redefs = []
        for other in defs_sorted[1:]:
            if definitions_conflict(canon["expansion"], other["expansion"]):
                conflicts.append(other)
            elif other["chapter"] != canon["chapter"]:
                redefs.append(other)
        unified_acronyms.append({
            "acronym": acr,
            "canonical_expansion": canon["expansion"],
            "first_chapter": canon["chapter"],
            "first_locator": canon["locator"],
            "conflict_count": len(conflicts),
        })
        for c in conflicts:
            findings.append({
                "severity": "error",
                "code": "ACRONYM_CONFLICT",
                "category": "notation_term_lock",
                "message": (
                    f"Acronym '{acr}' has conflicting expansions: "
                    f"Ch.{canon['chapter']} ({canon['locator']}) = '{canon['expansion']}' vs "
                    f"Ch.{c['chapter']} ({c['locator']}) = '{c['expansion']}'."
                ),
                "locators": [canon["locator"], c["locator"]],
                "acronym": acr,
            })
        for r in redefs:
            findings.append({
                "severity": "info",
                "code": "ACRONYM_REDEFINED",
                "category": "notation_term_lock",
                "message": f"Acronym '{acr}' already defined in Ch.{canon['chapter']} ({canon['locator']}) is redefined in Ch.{r['chapter']} ({r['locator']}).",
                "locators": [canon["locator"], r["locator"]],
            })

    # Use before first definition (only for body chapters >= 1; Abstract=0 may preview acronyms)
    warned_early: Set[str] = set()
    for u in parsed["acronym_uses"]:
        acr = u["acronym"]
        u_ch = u["chapter"]
        if acr in first_def_chapter and u_ch is not None and u_ch >= 1:
            def_ch, def_loc = first_def_chapter[acr]
            if def_ch > u_ch and acr not in warned_early:
                warned_early.add(acr)
                findings.append({
                    "severity": "warning",
                    "code": "ACRONYM_USED_BEFORE_DEF",
                    "category": "notation_term_lock",
                    "message": f"Acronym '{acr}' used in Ch.{u_ch} ({u['locator']}) before its first definition in Ch.{def_ch} ({def_loc}).",
                    "locators": [u["locator"], def_loc],
                })

    # 3. Bilingual / cross-chapter terminology drift
    en_to_zh: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    zh_to_en: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for bt in parsed["bilingual_terms"]:
        en_norm = re.sub(r"\s+", " ", bt["en"].strip().lower())
        en_to_zh[en_norm].append(bt)
        zh_to_en[bt["zh"]].append(bt)

    unified_terms: List[Dict[str, Any]] = []
    for en_norm, occs in sorted(en_to_zh.items()):
        distinct_zh: List[Dict[str, Any]] = []
        seen_zh: Set[str] = set()
        for o in occs:
            if o["zh"] not in seen_zh:
                seen_zh.add(o["zh"])
                distinct_zh.append(o)
        unified_terms.append({
            "en_term": occs[0]["en"],
            "zh_variants": [d["zh"] for d in distinct_zh],
            "first_locator": occs[0]["locator"],
            "has_drift": len(distinct_zh) > 1,
        })
        if len(distinct_zh) > 1:
            desc = ", ".join(f"'{d['zh']}' (Ch.{d['chapter']}, {d['locator']})" for d in distinct_zh)
            findings.append({
                "severity": "error",
                "code": "TERM_DRIFT",
                "category": "notation_term_lock",
                "message": f"Terminology drift for '{occs[0]['en']}': translated inconsistently across chapters as {desc}.",
                "locators": [d["locator"] for d in distinct_zh],
            })

    # Also check Chinese terminology drift against canonical source_registry bilingual terms
    if source_registry:
        full_lines = []
        for z_lines in parsed["zone_lines"].values():
            full_lines.extend(z_lines)
        for tc in source_registry.get("term_conflicts", []):
            en_t = tc.get("en_term", "")
            variants = [v["zh"] for v in tc.get("zh_variants", []) if v.get("zh")]
            found_variants: Dict[str, str] = {}
            for rel, lno, line in full_lines:
                for v in variants:
                    if v in line and v not in found_variants:
                        found_variants[v] = f"{rel}:L{lno}"
            if len(found_variants) > 1:
                already_flagged = any(
                    f["code"] == "TERM_DRIFT" and en_t.lower() in f["message"].lower()
                    for f in findings
                )
                if not already_flagged:
                    desc = ", ".join(f"'{k}' ({v})" for k, v in found_variants.items())
                    findings.append({
                        "severity": "error",
                        "code": "TERM_DRIFT",
                        "category": "notation_term_lock",
                        "message": f"Unresolved source terminology drift for '{en_t}': multiple variants persist in manuscript ({desc}).",
                        "locators": list(found_variants.values()),
                    })

    return findings, {
        "symbols": unified_symbols,
        "acronyms": unified_acronyms,
        "bilingual_terms": unified_terms,
    }


def _strip_structural_refs_for_metrics(line: str) -> str:
    s = re.sub(r"(?:Chapter|Ch\.?|Section|Sec\.?|Figure|Fig\.?|Table|Tab\.?|Equation|Eq\.?)\s*\(?(\d+(?:[.\-]\d+)*)\)?", " ", line, flags=re.I)
    s = re.sub(r"(?:第|图|表|式|公式)\s*[\(（]?\s*\d+(?:[.\-]\d+)*\s*[\)）]?\s*(?:章|节)?", " ", s)
    s = re.sub(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", " ", s)
    s = re.sub(r"\\(?:tag|label|ref|eqref)\{[^}]+\}", " ", s)
    return s


def extract_zone_metrics(lines: List[Tuple[str, int, str]]) -> Dict[str, List[Dict[str, Any]]]:
    """Extract quantitative metric mentions by binding each number to its nearest compatible metric cue."""
    metrics: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    rate_metrics = {"accuracy", "f1", "precision", "recall", "auc", "bleu", "rouge"}
    delta_prefix_re = re.compile(r"(?:[+\-±]\s*|by\s+[+\-±]?|提升\s*|提高\s*|降低\s*|减少\s*|gain\s+of\s+|margin\s+of\s+)$", re.I)

    # Track active Markdown table column -> metric mapping inside tables
    table_col_metrics: Dict[int, str] = {}

    for rel, lno, raw_line in lines:
        loc = f"{rel}:L{lno}"
        stripped = raw_line.strip()

        # Handle Markdown table rows cleanly by column header!
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if re.match(r"^\|[\s:\-|]+\|$", stripped):
                continue
            header_hits: Dict[int, str] = {}
            for ci, cell in enumerate(cells):
                for mname, mpat in METRIC_CUE_PATTERNS:
                    if re.search(mpat, cell, re.I):
                        header_hits[ci] = mname
                        break
            if header_hits:
                table_col_metrics = header_hits
                continue
            if table_col_metrics:
                for ci, mname in table_col_metrics.items():
                    if ci < len(cells):
                        nm = re.search(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|ms|s|dB|x|×|倍)?", cells[ci])
                        if nm:
                            val = float(nm.group(1).replace(",", ""))
                            unit = (nm.group(2) or "").strip()
                            norm_val = val * 100.0 if (mname in rate_metrics and 0.0 < val < 1.0 and unit == "") else val
                            metrics[mname].append({
                                "raw": nm.group(1) + unit,
                                "value": norm_val,
                                "unit": unit,
                                "locator": loc,
                                "context": stripped[:140],
                            })
                continue
        else:
            table_col_metrics = {}

        line = _strip_structural_refs_for_metrics(raw_line)
        # Find all metric cue spans on this line
        cue_spans: List[Tuple[str, int, int]] = []
        for mname, mpat in METRIC_CUE_PATTERNS:
            for cm in re.finditer(mpat, line, re.I):
                cue_spans.append((mname, cm.start(), cm.end()))
        # Also detect "N = <int>" explicitly as sample_size
        for n_eq in re.finditer(r"\$?N\$?\s*=\s*(\d+(?:,\d{3})*)\b", line):
            val = float(n_eq.group(1).replace(",", ""))
            metrics["sample_size"].append({
                "raw": n_eq.group(1),
                "value": val,
                "unit": "",
                "locator": loc,
                "context": stripped[:140],
            })
        if not cue_spans:
            continue

        for nm in re.finditer(r"(?<![A-Za-z0-9_.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|ms|s|us|μs|dB|x|×|倍)?(?![A-Za-z0-9_])", line):
            val_str = nm.group(1).replace(",", "")
            unit = (nm.group(2) or "").strip()
            try:
                val = float(val_str)
            except ValueError:
                continue
            # Skip years
            if not unit and (1900 <= val <= 2099 and "." not in val_str):
                continue
            # Skip relative improvement deltas like "+5.1%" or "by 5.1%"
            prefix_window = line[max(0, nm.start() - 18):nm.start()]
            if delta_prefix_re.search(prefix_window):
                continue

            # Find nearest compatible metric cue within 35 characters
            best_cue = None
            best_dist = 999
            for mname, cs, ce in cue_spans:
                # Unit/scale compatibility gate
                if mname in rate_metrics:
                    if unit not in ("", "%"):
                        continue
                    if unit == "" and ("." not in val_str or val > 100.0):
                        continue
                    if val > 100.0:
                        continue
                elif mname == "latency":
                    if unit == "%":
                        continue
                elif mname == "sample_size":
                    if unit != "" or "." in val_str or val < 10:
                        continue

                if nm.start() >= ce:
                    dist = nm.start() - ce
                elif cs >= nm.end():
                    dist = cs - nm.end()
                else:
                    dist = 0
                if dist <= 35 and dist < best_dist:
                    best_dist = dist
                    best_cue = mname

            if best_cue:
                norm_val = val * 100.0 if (best_cue in rate_metrics and 0.0 < val < 1.0 and unit == "") else val
                metrics[best_cue].append({
                    "raw": nm.group(1) + unit,
                    "value": norm_val,
                    "unit": unit,
                    "locator": loc,
                    "context": stripped[:140],
                })
    return metrics


def extract_keywords(text: str) -> Set[str]:
    low = text.lower()
    en_stop = {
        "this", "that", "with", "from", "into", "over", "under", "using", "based",
        "method", "approach", "model", "chapter", "section", "thesis", "paper",
        "propose", "proposed", "present", "presented", "study", "analysis",
        "results", "experiments", "performance", "improve", "improved", "system",
        "framework", "design", "evaluate", "evaluation", "show", "shows",
    }
    en_words = {w for w in re.findall(r"[a-z][a-z0-9\-]{3,}", low) if w not in en_stop}
    zh_stop = {"本文", "提出", "设计", "方法", "模型", "系统", "实验", "结果", "分析", "研究", "进行", "通过", "基于", "章节", "主要"}
    zh_grams: Set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if len(run) <= 4:
            if run not in zh_stop:
                zh_grams.add(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i:i + 2]
                if bg not in zh_stop:
                    zh_grams.add(bg)
    return en_words | zh_grams


def check_spine_and_transitions(parsed: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    zone_lines = parsed["zone_lines"]

    # Determine body zones vs abstract vs conclusion
    abs_lines = zone_lines.get("abstract", [])
    conc_lines = zone_lines.get("conclusion", [])
    body_zones = [
        z for z in sorted(zone_lines.keys(), key=natural_sort_key)
        if z.startswith("chapter_") and z != "chapter_1"
    ]
    body_lines: List[Tuple[str, int, str]] = []
    for bz in body_zones:
        body_lines.extend(zone_lines[bz])

    # Fallback: if no explicit conclusion zone, treat last chapter as conclusion for alignment check
    if not conc_lines and len(parsed["chapters"]) >= 2:
        last_ch = max(c["chapter_num"] for c in parsed["chapters"])
        conc_lines = parsed["chapter_lines"].get(last_ch, [])
        body_lines = []
        for ch_no in sorted(parsed["chapter_lines"].keys()):
            if 1 < ch_no < last_ch:
                body_lines.extend(parsed["chapter_lines"][ch_no])

    # 1. Cross-chapter numeric parity: Abstract vs Body and Conclusion vs Body
    abs_metrics = extract_zone_metrics(abs_lines)
    body_metrics = extract_zone_metrics(body_lines)
    conc_metrics = extract_zone_metrics(conc_lines)

    parity_checks: List[Dict[str, Any]] = []

    def compare_summary_vs_body(summary_name: str, summary_metrics: Dict[str, List[Dict[str, Any]]]) -> None:
        for mname, s_list in summary_metrics.items():
            b_list = body_metrics.get(mname, [])
            if not b_list:
                continue
            b_vals = [b["value"] for b in b_list]
            for s_item in s_list:
                s_val = s_item["value"]
                diffs = [abs(s_val - bv) for bv in b_vals]
                min_diff = min(diffs)
                closest_idx = diffs.index(min_diff)
                closest_b = b_list[closest_idx]
                if min_diff <= 0.05:
                    parity_checks.append({
                        "metric": mname,
                        "summary_zone": summary_name,
                        "summary_val": s_item["raw"],
                        "body_val": closest_b["raw"],
                        "status": "MATCHED",
                        "locators": [s_item["locator"], closest_b["locator"]],
                    })
                elif min_diff <= 0.25:
                    parity_checks.append({
                        "metric": mname,
                        "summary_zone": summary_name,
                        "summary_val": s_item["raw"],
                        "body_val": closest_b["raw"],
                        "status": "ROUNDING_DRIFT",
                        "locators": [s_item["locator"], closest_b["locator"]],
                    })
                    findings.append({
                        "severity": "warning",
                        "code": "METRIC_ROUNDING_DRIFT",
                        "category": "numeric_parity",
                        "message": (
                            f"Minor rounding drift for '{mname}': {summary_name} reports {s_item['raw']} ({s_item['locator']}) "
                            f"vs body closest value {closest_b['raw']} ({closest_b['locator']})."
                        ),
                        "locators": [s_item["locator"], closest_b["locator"]],
                    })
                else:
                    parity_checks.append({
                        "metric": mname,
                        "summary_zone": summary_name,
                        "summary_val": s_item["raw"],
                        "body_val": closest_b["raw"],
                        "status": "CONFLICT",
                        "locators": [s_item["locator"], closest_b["locator"]],
                    })
                    findings.append({
                        "severity": "error",
                        "code": "CROSS_CHAPTER_METRIC_CONFLICT",
                        "category": "numeric_parity",
                        "message": (
                            f"Cross-chapter numeric contradiction for '{mname}': {summary_name} states {s_item['raw']} "
                            f"({s_item['locator']}), which conflicts with body chapters (closest: {closest_b['raw']} at {closest_b['locator']})."
                        ),
                        "locators": [s_item["locator"], closest_b["locator"]],
                    })

    if body_lines:
        compare_summary_vs_body("Abstract", abs_metrics)
        compare_summary_vs_body("Conclusion", conc_metrics)

    # 2. Chapter 1 Contributions -> Body Chapters -> Conclusion closed-loop coverage
    body_text_low = "\n".join(l for _, _, l in body_lines).lower()
    conc_text_low = "\n".join(l for _, _, l in conc_lines).lower()
    contrib_matrix: List[Dict[str, Any]] = []
    for c_idx, c in enumerate(parsed["contributions"], start=1):
        kws = extract_keywords(c["text"])
        if not kws:
            continue
        body_hits = [k for k in sorted(kws) if k in body_text_low]
        conc_hits = [k for k in sorted(kws) if k in conc_text_low]
        body_cov = len(body_hits) / max(len(kws), 1)
        conc_cov = len(conc_hits) / max(len(kws), 1)
        status = "ALIGNED"
        if body_lines and (len(body_hits) == 0 or (len(kws) >= 4 and body_cov < 0.15)):
            status = "ORPHANED_IN_BODY"
            findings.append({
                "severity": "error",
                "code": "ORPHANED_CONTRIBUTION",
                "category": "spine",
                "message": (
                    f"Contribution #{c_idx} promised at {c['locator']} ('{c['text'][:80]}') "
                    f"has no supporting coverage in body chapters (matched 0/{len(kws)} key terms)."
                ),
                "locators": [c["locator"]],
            })
        elif conc_lines and len(conc_hits) == 0 and len(kws) >= 3:
            status = "MISSING_IN_CONCLUSION"
            findings.append({
                "severity": "warning",
                "code": "CONTRIBUTION_NOT_ECHOED_IN_CONCLUSION",
                "category": "spine",
                "message": (
                    f"Contribution #{c_idx} ({c['locator']}) is covered in body chapters but not echoed in Conclusion."
                ),
                "locators": [c["locator"]],
            })
        contrib_matrix.append({
            "index": c_idx,
            "locator": c["locator"],
            "text": c["text"][:140],
            "keyword_count": len(kws),
            "body_hits": body_hits[:8],
            "conclusion_hits": conc_hits[:8],
            "status": status,
        })

    # 3. Chapter-to-chapter narrative transitions (承上启下) & chapter summary
    transition_report: List[Dict[str, Any]] = []
    chapter_nums = sorted(c["chapter_num"] for c in parsed["chapters"] if not c["is_conclusion"])
    for ch_no in chapter_nums:
        if ch_no <= 1:
            continue
        lines_ch = parsed["chapter_lines"].get(ch_no, [])
        if not lines_ch:
            continue
        head_text = "\n".join(l for _, _, l in lines_ch[:18])
        tail_text = "\n".join(l for _, _, l in lines_ch[-25:])
        has_open_bridge = bool(re.search(
            r"(?:上一章|前一章|第\s*[一二三四五六七八九十\d]+\s*章|承接|在此基础上|本章将|本章主要|"
            r"previous\s+chapter|building\s+on|in\s+chapter\s+\d+|in\s+this\s+chapter|this\s+chapter\s+(?:presents|introduces|evaluates|investigates))",
            head_text, re.I
        ))
        has_close_summary = bool(re.search(
            r"(?:本章小结|本章总结|小结|下一章|第\s*[一二三四五六七八九十\d]+\s*章将|"
            r"chapter\s+summary|summary|in\s+summary|next\s+chapter|concluding\s+remarks)",
            tail_text, re.I
        ))
        first_loc = f"{lines_ch[0][0]}:L{lines_ch[0][1]}"
        transition_report.append({
            "chapter": ch_no,
            "locator": first_loc,
            "has_opening_bridge": has_open_bridge,
            "has_closing_summary": has_close_summary,
        })
        if not has_open_bridge:
            findings.append({
                "severity": "warning",
                "code": "MISSING_CHAPTER_TRANSITION",
                "category": "transition_synthesis",
                "message": f"Chapter {ch_no} ({first_loc}) lacks an explicit opening contextual bridge linking to prior chapter / thesis spine.",
                "locators": [first_loc],
            })
        if not has_close_summary:
            findings.append({
                "severity": "warning",
                "code": "MISSING_CHAPTER_SUMMARY",
                "category": "transition_synthesis",
                "message": f"Chapter {ch_no} ({first_loc}) lacks a closing summary / forward bridge ('本章小结' / 'Summary').",
                "locators": [first_loc],
            })

    return findings, {
        "numeric_parity": parity_checks,
        "contribution_matrix": contrib_matrix,
        "chapter_transitions": transition_report,
    }


def compute_surgical_diff_and_ripple(
    baseline_paths: List[str],
    manuscript_files: List[Tuple[str, Path]],
    case_brief: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Compare baseline chapters vs edited manuscript for surgical diff & ripple impact."""
    findings: List[Dict[str, Any]] = []
    base_files = collect_manuscript_files(baseline_paths)
    base_map = {rel: fp for rel, fp in base_files}
    edit_map = {rel: fp for rel, fp in manuscript_files}

    # Workorder scope guard (Organizer input repair v1)
    protected_patterns: List[str] = []
    allowed_targets: List[str] = []
    if case_brief and isinstance(case_brief.get("workorder"), dict):
        wo = case_brief["workorder"]
        for k in ("protected_files", "read_only_files", "do_not_edit"):
            val = wo.get(k)
            if isinstance(val, list):
                protected_patterns.extend(str(x) for x in val)
        for k in ("edit_targets", "target_files", "editable_chapters"):
            val = wo.get(k)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        allowed_targets.append(item)
                    elif isinstance(item, dict) and (item.get("file") or item.get("path")):
                        allowed_targets.append(str(item.get("file") or item.get("path")))

    chapter_diffs: List[Dict[str, Any]] = []
    changed_tokens: Set[str] = set()
    changed_files: Set[str] = set()

    all_keys = sorted(set(base_map.keys()) | set(edit_map.keys()), key=natural_sort_key)
    for rel in all_keys:
        b_lines = base_map[rel].read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").splitlines() if rel in base_map else []
        e_lines = edit_map[rel].read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").splitlines() if rel in edit_map else []
        diff = list(difflib.unified_diff(b_lines, e_lines, fromfile=f"baseline/{rel}", tofile=f"edited/{rel}", lineterm=""))
        added = [l[1:] for l in diff if l.startswith("+") and not l.startswith("+++")]
        removed = [l[1:] for l in diff if l.startswith("-") and not l.startswith("---")]
        modified = bool(added or removed)
        if modified:
            changed_files.add(rel)
            # Extract identifiers changed in diff lines for ripple scan
            for dl in added + removed:
                for sm in re.finditer(rf"\$({SYMBOL_TOKEN_RE})\$", dl):
                    changed_tokens.add(canonicalize_symbol(sm.group(1)))
                for xm in re.finditer(r"(?:Fig\.?|Figure|图|Table|表|Section|Eq\.?)\s*\(?(\d+\.\d+)\)?", dl, re.I):
                    changed_tokens.add(xm.group(0).strip())
                for am in re.finditer(r"\b([A-Z]{2,8})\b", dl):
                    if am.group(1) not in COMMON_NON_ACRONYMS:
                        changed_tokens.add(am.group(1))

            # Check workorder scope violation
            if protected_patterns and any(p in rel for p in protected_patterns):
                findings.append({
                    "severity": "error",
                    "code": "OUT_OF_SCOPE_EDIT",
                    "category": "citation_diff_hygiene",
                    "message": f"Protected file '{rel}' was modified despite workorder protection.",
                    "locators": [rel],
                })
            elif allowed_targets and not any(t in rel or rel in t for t in allowed_targets):
                findings.append({
                    "severity": "warning",
                    "code": "OUT_OF_SCOPE_EDIT",
                    "category": "citation_diff_hygiene",
                    "message": f"File '{rel}' was modified outside explicit workorder edit_targets {allowed_targets}.",
                    "locators": [rel],
                })

        total_ref = max(len(b_lines), 1)
        preserved = max(0, len(b_lines) - len(removed))
        chapter_diffs.append({
            "file": rel,
            "modified": modified,
            "baseline_lines": len(b_lines),
            "edited_lines": len(e_lines),
            "lines_added": len(added),
            "lines_removed": len(removed),
            "preservation_ratio": round(preserved / total_ref, 4),
            "diff_preview": diff[:40],
        })

    # Ripple impact: where do changed tokens appear in OTHER files?
    ripple_impacts: List[Dict[str, Any]] = []
    if changed_tokens and len(edit_map) >= 2:
        for rel, fp in manuscript_files:
            if rel in changed_files:
                continue
            lines = fp.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").splitlines()
            hits: List[Dict[str, Any]] = []
            for lno, line in enumerate(lines, start=1):
                matched = [tok for tok in sorted(changed_tokens) if tok and tok in line]
                if matched:
                    hits.append({"locator": f"{rel}:L{lno}", "tokens": matched[:6], "excerpt": line.strip()[:120]})
            if hits:
                ripple_impacts.append({"impacted_file": rel, "hit_count": len(hits), "hits": hits[:15]})

    return findings, {
        "changed_file_count": len(changed_files),
        "total_file_count": len(all_keys),
        "chapter_diffs": chapter_diffs,
        "changed_identifiers": sorted(changed_tokens)[:40],
        "ripple_impacts": ripple_impacts,
    }


def render_glossary_markdown(
    notation_summary: Dict[str, Any],
    inventory: Dict[str, Any],
    spine_summary: Dict[str, Any],
    diff_summary: Optional[Dict[str, Any]],
) -> str:
    lines: List[str] = [
        "# Global Thesis Registries & Cross-Chapter Alignment Tables",
        "",
        f"_Generated deterministically by `cross_chapter_audit.py` at {datetime.now(timezone.utc).isoformat()}_",
        "",
        "## 1. Unified Symbol & Notation Table",
        "",
        "| Symbol | Canonical Definition | First Chapter | First Locator | Status |",
        "| --- | --- | --- | --- | --- |",
    ]
    if notation_summary["symbols"]:
        for s in notation_summary["symbols"]:
            st = "CONFLICT" if s["conflict_count"] > 0 else "LOCKED"
            ch = f"Ch.{s['first_chapter']}" if s["first_chapter"] is not None else "-"
            lines.append(f"| `${s['symbol']}$` | {s['canonical_definition']} | {ch} | `{s['first_locator']}` | {st} |")
    else:
        lines.append("| _None detected_ | - | - | - | - |")

    lines.extend([
        "",
        "## 2. Unified Acronym & Terminology Table",
        "",
        "| Acronym / English Term | Canonical Expansion / Chinese Mapping | First Locator | Status |",
        "| --- | --- | --- | --- |",
    ])
    for a in notation_summary["acronyms"]:
        st = "CONFLICT" if a["conflict_count"] > 0 else "LOCKED"
        lines.append(f"| `{a['acronym']}` | {a['canonical_expansion']} | `{a['first_locator']}` | {st} |")
    for bt in notation_summary["bilingual_terms"]:
        st = "DRIFT" if bt["has_drift"] else "LOCKED"
        zh_s = " / ".join(bt["zh_variants"])
        lines.append(f"| {bt['en_term']} | {zh_s} | `{bt['first_locator']}` | {st} |")
    if not notation_summary["acronyms"] and not notation_summary["bilingual_terms"]:
        lines.append("| _None detected_ | - | - | - |")

    lines.extend([
        "",
        "## 3. Master Numbering Inventory",
        "",
        f"- **Chapters**: {inventory['chapters']}",
        f"- **Sections ({len(inventory['sections'])})**: {', '.join(inventory['sections']) or 'None'}",
        f"- **Figures ({len(inventory['figures'])})**: {', '.join(inventory['figures']) or 'None'}",
        f"- **Tables ({len(inventory['tables'])})**: {', '.join(inventory['tables']) or 'None'}",
        f"- **Equations ({len(inventory['equations'])})**: {', '.join(inventory['equations']) or 'None'}",
        f"- **Cross-References Audited**: {inventory['cross_ref_count']}",
        "",
        "## 4. Abstract / Chapter 1 / Body / Conclusion Alignment Matrix",
        "",
        "### 4.1 Contribution Traceability",
        "",
        "| # | Chapter 1 Contribution | Locator | Body Coverage Hits | Conclusion Hits | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    if spine_summary["contribution_matrix"]:
        for c in spine_summary["contribution_matrix"]:
            lines.append(
                f"| {c['index']} | {c['text'].replace('|', '/')} | `{c['locator']}` | "
                f"{', '.join(c['body_hits'][:5]) or 'NONE'} | {', '.join(c['conclusion_hits'][:5]) or 'NONE'} | {c['status']} |"
            )
    else:
        lines.append("| - | _No explicit numbered contributions detected_ | - | - | - | - |")

    lines.extend([
        "",
        "### 4.2 Cross-Chapter Numeric Parity",
        "",
        "| Metric | Summary Zone | Summary Value | Closest Body Value | Locators | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ])
    if spine_summary["numeric_parity"]:
        for p in spine_summary["numeric_parity"]:
            locs = ", ".join(f"`{l}`" for l in p["locators"])
            lines.append(
                f"| {p['metric']} | {p['summary_zone']} | {p['summary_val']} | {p['body_val']} | {locs} | {p['status']} |"
            )
    else:
        lines.append("| - | - | - | - | - | _No paired metrics detected_ |")

    if diff_summary:
        lines.extend([
            "",
            "## 5. Surgical Diff & Cross-Chapter Ripple Impact",
            "",
            "| Chapter File | Modified | +Lines | -Lines | Preservation Ratio |",
            "| --- | --- | --- | --- | --- |",
        ])
        for d in diff_summary["chapter_diffs"]:
            lines.append(
                f"| `{d['file']}` | {d['modified']} | +{d['lines_added']} | -{d['lines_removed']} | {d['preservation_ratio']:.1%} |"
            )
        if diff_summary["ripple_impacts"]:
            lines.extend(["", "### Impacted Downstream Chapters", ""])
            for rip in diff_summary["ripple_impacts"]:
                lines.append(f"- **`{rip['impacted_file']}`** ({rip['hit_count']} references to modified identifiers)")
                for h in rip["hits"][:5]:
                    lines.append(f"  - `{h['locator']}` ({', '.join(h['tokens'])}): {h['excerpt']}")

    lines.append("")
    return "\n".join(lines)


def write_checkpoint_result(
    checkpoint_path: Path,
    case_brief: Optional[Dict[str, Any]],
    audit_report: Dict[str, Any],
    manuscript_paths: List[str],
    glossary_path: Optional[str],
    mark_complete: bool,
) -> None:
    """Create or update /app/output/result.json early (Stage-2 Harbor checkpoint)."""
    existing: Dict[str, Any] = {}
    if checkpoint_path.is_file():
        try:
            existing = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    case_id = (case_brief or {}).get("case_id") or existing.get("case_id") or "[MISSING_IN_SOURCE:case_id]"
    req_fields = (case_brief or {}).get("required_output_contract_fields") or []

    blocking_count = audit_report["summary"]["error_count"]
    status = "completed" if (mark_complete and blocking_count == 0) else "partial_checkpoint"

    payload: Dict[str, Any] = dict(existing)
    payload["case_id"] = case_id
    payload["status"] = status
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    payload.setdefault("deliverables", {})
    if isinstance(payload["deliverables"], dict):
        payload["deliverables"]["manuscript_paths"] = manuscript_paths
        if glossary_path:
            payload["deliverables"]["glossary_path"] = glossary_path

    # Populate core provenance & honesty fields if not already rich
    payload.setdefault("sources", [])
    payload.setdefault("uncertainty", [])
    payload.setdefault("change_records", [])

    # Sync honesty markers from manuscript into uncertainty list
    existing_unc_strs = {json.dumps(u, sort_keys=True, ensure_ascii=False) for u in payload["uncertainty"]}
    for hm in audit_report.get("honesty_markers", []):
        entry = {"marker": hm["marker"], "locator": hm["locator"], "chapter": hm["chapter"]}
        key = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        if key not in existing_unc_strs:
            payload["uncertainty"].append(entry)
            existing_unc_strs.add(key)

    if audit_report.get("diff_summary"):
        payload["change_records"] = [
            {
                "file": d["file"],
                "modified": d["modified"],
                "lines_added": d["lines_added"],
                "lines_removed": d["lines_removed"],
                "preservation_ratio": d["preservation_ratio"],
            }
            for d in audit_report["diff_summary"]["chapter_diffs"]
        ]

    payload["audit_summary"] = audit_report["summary"]

    # Ensure every output_contract required field exists so early checkpoint is schema-complete
    for field in req_fields:
        if field not in payload or payload[field] in (None, ""):
            if field in ("manuscript", "manuscript_path", "output_file", "draft_path", "target_artifact"):
                payload[field] = manuscript_paths[0] if len(manuscript_paths) == 1 else manuscript_paths
            elif field in ("glossary", "glossary_path", "notation_table", "terminology_table"):
                payload[field] = glossary_path or "[PENDING_GENERATION]"
            elif field in ("audit_report", "consistency_report"):
                payload[field] = audit_report["summary"]
            elif field in ("sources", "evidence_map", "source_mapping", "citations"):
                payload[field] = payload["sources"]
            elif field in ("uncertainty", "missing_info", "author_confirmations"):
                payload[field] = payload["uncertainty"]
            elif field in ("change_records", "change_log", "diff_summary", "revision_log"):
                payload[field] = payload["change_records"]
            else:
                payload[field] = f"[PARTIAL_CHECKPOINT_PENDING:{field}]"

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 2: Deterministic cross-chapter structural & notation auditor.")
    ap.add_argument("--manuscript", required=True, nargs="+", help="Manuscript file(s) or chapter directory")
    ap.add_argument("--index", default=None, help="Optional path to thesis_index.json")
    ap.add_argument("--registry", default=None, help="Optional path to global_registry.json")
    ap.add_argument("--case-brief", default=None, help="Optional path to case_brief.json")
    ap.add_argument("--baseline", nargs="+", default=None, help="Optional baseline file(s)/dir for surgical diff & ripple scan")
    ap.add_argument("--output", required=True, help="Output JSON path (e.g. /app/work/cross_chapter_audit.json)")
    ap.add_argument("--glossary-out", default=None, help="Optional Markdown path for global glossaries & tables")
    ap.add_argument("--init-checkpoint", default=None, help="Optional result.json path for Stage-2 early checkpointing")
    ap.add_argument("--mark-complete", action="store_true", help="Mark checkpoint completed if zero blocking errors")
    ap.add_argument("--rubric", default=None, help="Optional path to thesis_governance_rubric.json")
    ap.add_argument("--quiet", action="store_true", help="Suppress stdout summary")
    args = ap.parse_args()

    ms_files = collect_manuscript_files(args.manuscript)
    if not ms_files:
        print(f"[ERROR] No manuscript files found in: {args.manuscript}", file=sys.stderr)
        return 2

    source_registry = None
    if args.registry and Path(args.registry).is_file():
        source_registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
    case_brief = None
    if args.case_brief and Path(args.case_brief).is_file():
        case_brief = json.loads(Path(args.case_brief).read_text(encoding="utf-8"))

    parsed = parse_manuscript(ms_files)
    num_findings, inventory = check_numbering_and_refs(parsed)
    not_findings, notation_summary = check_notation_and_terminology(parsed, source_registry=source_registry)
    spine_findings, spine_summary = check_spine_and_transitions(parsed)

    diff_findings: List[Dict[str, Any]] = []
    diff_summary: Optional[Dict[str, Any]] = None
    if args.baseline:
        diff_findings, diff_summary = compute_surgical_diff_and_ripple(args.baseline, ms_files, case_brief=case_brief)

    all_findings = num_findings + not_findings + spine_findings + diff_findings
    error_count = sum(1 for f in all_findings if f["severity"] == "error")
    warn_count = sum(1 for f in all_findings if f["severity"] == "warning")
    info_count = sum(1 for f in all_findings if f["severity"] == "info")

    # Rubric dimension status summary
    by_cat: Dict[str, int] = defaultdict(int)
    for f in all_findings:
        if f["severity"] == "error":
            by_cat[f["category"]] += 1
    rubric_dimensions = {
        "spine": "PASS" if by_cat["spine"] == 0 else "FAIL",
        "notation_term_lock": "PASS" if by_cat["notation_term_lock"] == 0 else "FAIL",
        "numbering_integrity": "PASS" if by_cat["numbering"] == 0 else "FAIL",
        "numeric_parity": "PASS" if by_cat["numeric_parity"] == 0 else "FAIL",
        "transition_synthesis": "PASS" if not any(f["category"] == "transition_synthesis" for f in all_findings) else "WARN",
        "citation_diff_hygiene": "PASS" if by_cat["citation_diff_hygiene"] == 0 else "FAIL",
    }

    audit_report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "manuscript_files": [rel for rel, _ in ms_files],
        "summary": {
            "passed": error_count == 0,
            "error_count": error_count,
            "warning_count": warn_count,
            "info_count": info_count,
            "chapter_count": len(inventory["chapters"]),
            "section_count": len(inventory["sections"]),
            "symbol_count": len(notation_summary["symbols"]),
            "acronym_count": len(notation_summary["acronyms"]),
            "rubric_dimensions": rubric_dimensions,
        },
        "inventory": inventory,
        "notation_summary": notation_summary,
        "spine_summary": spine_summary,
        "diff_summary": diff_summary,
        "honesty_markers": parsed["honesty_markers"],
        "findings": all_findings,
    }

    out_path = Path(args.output).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(audit_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.glossary_out:
        gl_path = Path(args.glossary_out).resolve()
        gl_path.parent.mkdir(parents=True, exist_ok=True)
        gl_md = render_glossary_markdown(notation_summary, inventory, spine_summary, diff_summary)
        gl_path.write_text(gl_md, encoding="utf-8")

    if args.init_checkpoint:
        cp_path = Path(args.init_checkpoint).resolve()
        write_checkpoint_result(
            cp_path,
            case_brief=case_brief,
            audit_report=audit_report,
            manuscript_paths=args.manuscript,
            glossary_path=args.glossary_out,
            mark_complete=args.mark_complete,
        )

    if not args.quiet:
        verdict = "PASS" if error_count == 0 else "FAIL"
        print(
            f"[AUDIT {verdict}] files={len(ms_files)} | chapters={len(inventory['chapters'])} | "
            f"errors={error_count} warnings={warn_count} info={info_count}"
        )
        for f in all_findings[:20]:
            print(f"  [{f['severity'].upper()}] {f['code']}: {f['message']}")
        if len(all_findings) > 20:
            print(f"  ... ({len(all_findings) - 20} more findings in {out_path})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
