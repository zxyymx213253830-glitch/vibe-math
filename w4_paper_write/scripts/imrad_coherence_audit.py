#!/usr/bin/env python3
"""Script 2: Deterministic IMRaD cross-section coherence, completeness & prose auditor.

Also supports Stage-2 early checkpointing (--init-checkpoint /app/output/result.json)
so Harbor runs always persist an honest, contract-compliant partial deliverable early.

Python 3.8+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_VERSION = "1.0.0"

DEFAULT_SECTION_ALIASES: Dict[str, List[str]] = {
    "title": ["title", "标题", "题目"],
    "abstract": ["abstract", "summary", "摘要", "内容提要"],
    "introduction": ["introduction", "background", "引言", "绪论", "背景与引言"],
    "related_work": ["related work", "literature review", "prior work", "相关工作", "文献综述", "研究现状"],
    "methods": [
        "methods", "methodology", "materials and methods", "experimental setup",
        "experimental design", "approach", "method", "方法", "研究方法", "材料与方法",
        "实验设计", "实验设置", "模型与方法",
    ],
    "results": ["results", "experiments", "experimental results", "findings", "evaluation", "结果", "实验结果", "研究结果", "结果与分析"],
    "discussion": ["discussion", "analysis", "讨论", "分析与讨论"],
    "limitations": ["limitations", "threats to validity", "limitations and future work", "局限性", "研究局限", "不足与展望", "局限性与未来工作"],
    "conclusion": ["conclusion", "conclusions", "concluding remarks", "conclusion and future work", "结论", "总结", "结论与展望", "结语"],
    "declarations": [
        "declarations", "data availability", "code availability", "ethics statement",
        "competing interests", "acknowledgments", "statements and declarations",
        "声明", "数据可得性", "数据与代码可用性", "伦理声明", "利益冲突声明", "致谢",
    ],
    "references": ["references", "bibliography", "works cited", "参考文献", "引用文献"],
}

EN_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "under", "using", "based",
    "paper", "study", "work", "method", "methods", "approach", "model", "models", "system", "framework",
    "results", "result", "data", "dataset", "datasets", "experiments", "experimental", "analysis",
    "evaluation", "performance", "propose", "proposed", "present", "introduce", "introduced", "demonstrate",
    "show", "shows", "shown", "improve", "improves", "improved", "improvement", "novel", "new", "effective",
    "efficient", "better", "higher", "lower", "across", "between", "through", "provide", "provides",
    "contribution", "contributions", "first", "second", "third", "finally", "main", "major", "primary",
    "both", "also", "such", "than", "their", "these", "those", "have", "been", "were", "which", "where",
    "while", "when", "each", "more", "most", "other", "some", "many", "only", "very", "well", "used",
    "our", "your", "they", "them", "what", "will", "would", "could", "should", "into", "onto", "upon",
}

ZH_STOPWORDS = {
    "本文", "我们", "研究", "方法", "模型", "实验", "结果", "数据", "分析", "提出", "设计", "构建",
    "进行", "通过", "基于", "实现", "提高", "提升", "改善", "有效", "主要", "贡献", "如下", "包括",
    "以及", "并且", "同时", "首先", "其次", "最后", "一种", "用于", "对于", "关于", "针对", "表明",
    "显示", "验证", "评估", "比较", "相比", "具有", "能够", "可以", "显著", "不同", "现有", "传统",
}

COMMON_ACRONYMS = {
    "AI", "ML", "DL", "NLP", "CV", "LLM", "LLMS", "API", "CLI", "CPU", "GPU", "TPU", "RAM", "ROM",
    "CSV", "TSV", "JSON", "YAML", "XML", "HTML", "PDF", "DOCX", "PNG", "JPG", "SVG", "EPS", "UTF",
    "DOI", "URL", "URI", "HTTP", "HTTPS", "IEEE", "APA", "MLA", "GB", "MB", "KB", "TB", "PB",
    "SD", "SE", "CI", "IQR", "STD", "SEM", "ANOVA", "RMSE", "MAE", "MSE", "MAPE", "AUC", "AUROC",
    "AUPRC", "BLEU", "ROUGE", "IOU", "MAP", "SNR", "PSNR", "SSIM", "FPS", "FLOPS", "DNA", "RNA",
    "PCR", "MRI", "CT", "EEG", "ECG", "IRB", "RCT", "FDA", "WHO", "NIH", "NSF", "USA", "UK", "EU",
    "EN", "ZH", "OK", "ID", "IDS", "IMRAD", "SOTA", "HR", "LF", "CRLF", "BOM", "SQL", "OS", "IO",
    "HZ", "KHZ", "MHZ", "GHZ", "DB", "MM", "CM", "KM", "MG", "KG", "ML", "MS", "NS", "US", "UV",
    "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "NA", "ND", "VS", "ET", "AL",
    "MISSING", "IN", "SOURCE", "NEEDS", "CITATION", "CONFLICT", "UNVERIFIED", "UNREADABLE",
}

KNOWN_METRICS = [
    "accuracy", "f1", "f1-score", "precision", "recall", "auc", "auroc", "auprc", "rmse", "mae", "mse",
    "r2", "r-squared", "pearson", "spearman", "bleu", "rouge", "perplexity", "latency", "throughput",
    "iou", "map", "psnr", "ssim", "dice", "sensitivity", "specificity", "logloss", "cross-entropy",
    "准确率", "精确率", "召回率", "均方根误差", "平均绝对误差", "决定系数", "相关系数", "延迟", "吞吐量", "灵敏度", "特异度",
]


def load_json_optional(path: Optional[Path]) -> Dict[str, Any]:
    if path and path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return {}


def normalize_heading(title: str) -> str:
    t = re.sub(r"[`*_{}\\]", "", title).strip()
    t = re.sub(r"^(?:第?\s*[0-9一二三四五六七八九十]+[\.、章部分\s]*)+", "", t).strip()
    t = re.sub(r"^\d+(?:\.\d+)*\s*[\.:：\-]?\s*", "", t).strip()
    return t.lower()


def classify_section(title: str, aliases: Dict[str, List[str]]) -> List[str]:
    norm = normalize_heading(title)
    if not norm:
        return []
    matched: List[str] = []
    # Check combined headings like "Results and Discussion" / "结果与讨论"
    if ("results" in norm and "discussion" in norm) or ("结果" in norm and "讨论" in norm):
        return ["results", "discussion"]
    if ("limitations" in norm and "conclusion" in norm) or ("局限" in norm and "结论" in norm):
        return ["limitations", "conclusion"]
    if ("discussion" in norm and "limitations" in norm) or ("讨论" in norm and "局限" in norm):
        return ["discussion", "limitations"]

    for sec_id, al_list in aliases.items():
        for a in al_list:
            al = a.lower()
            if norm == al or norm.startswith(al + " ") or norm.startswith(al + ":") or norm.startswith(al + "：") or al in norm:
                if sec_id not in matched:
                    matched.append(sec_id)
                break
    return matched


def count_words_bilingual(text: str) -> Dict[str, int]:
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.S)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
    en = len(re.findall(r"\b[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*\b", cleaned))
    return {"en_words": en, "cjk_chars": cjk, "effective_length": en + cjk}


def parse_manuscript_sections(text: str, aliases: Dict[str, List[str]]) -> Dict[str, Any]:
    """Parse Markdown or LaTeX manuscript into structured canonical IMRaD sections."""
    lines = text.splitlines()
    title_text = ""
    raw_sections: List[Dict[str, Any]] = []
    current_sec: Optional[Dict[str, Any]] = None

    is_latex = bool(re.search(r"\\(?:section|begin\{document\}|begin\{abstract\}|title)\{?", text))

    if is_latex:
        tm = re.search(r"\\title\{([^}]+)\}", text)
        if tm:
            title_text = tm.group(1).strip()
        am = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", text, re.S)
        if am:
            raw_sections.append({
                "heading": "Abstract",
                "level": 2,
                "canonical": ["abstract"],
                "start_line": 1,
                "lines": am.group(1).splitlines(),
            })

    for lineno, line in enumerate(lines, start=1):
        s = line.strip()
        md_h = re.match(r"^(#{1,4})\s+(.+)$", s)
        tex_h = re.match(r"^\\((?:sub)*)section\*?\{([^}]+)\}", s) if is_latex else None

        if md_h:
            lvl = len(md_h.group(1))
            htitle = md_h.group(2).strip()
            if lvl == 1 and not title_text and not classify_section(htitle, aliases):
                title_text = htitle
                continue
            canon = classify_section(htitle, aliases)
            if lvl <= 2 or (canon and "limitations" in canon) or (canon and "declarations" in canon):
                current_sec = {
                    "heading": htitle,
                    "level": lvl,
                    "canonical": canon,
                    "start_line": lineno,
                    "lines": [],
                }
                raw_sections.append(current_sec)
                continue
        elif tex_h:
            lvl = 2 + (len(tex_h.group(1)) // 3)
            htitle = tex_h.group(2).strip()
            canon = classify_section(htitle, aliases)
            if lvl == 2 or (canon and "limitations" in canon):
                current_sec = {
                    "heading": htitle,
                    "level": lvl,
                    "canonical": canon,
                    "start_line": lineno,
                    "lines": [],
                }
                raw_sections.append(current_sec)
                continue

        if current_sec is not None:
            current_sec["lines"].append((lineno, line))

    # Build canonical map (a combined section contributes text to each canonical bucket)
    canonical_text: Dict[str, str] = {}
    canonical_lines: Dict[str, List[Tuple[int, str]]] = {}
    for sec in raw_sections:
        sec_lines = sec["lines"]
        txt = "\n".join(x[1] if isinstance(x, tuple) else x for x in sec_lines)
        for c in sec["canonical"]:
            canonical_text[c] = (canonical_text.get(c, "") + "\n" + txt).strip()
            existing = canonical_lines.setdefault(c, [])
            for item in sec_lines:
                existing.append(item if isinstance(item, tuple) else (sec["start_line"], item))

    if title_text:
        canonical_text["title"] = title_text

    return {
        "is_latex": is_latex,
        "title": title_text,
        "raw_sections": [
            {
                "heading": s["heading"],
                "level": s["level"],
                "canonical": s["canonical"],
                "start_line": s["start_line"],
                "length": count_words_bilingual("\n".join(x[1] if isinstance(x, tuple) else x for x in s["lines"])),
            }
            for s in raw_sections
        ],
        "canonical_text": canonical_text,
        "canonical_lines": canonical_lines,
    }


def extract_quantitative_tokens(text: str) -> List[Dict[str, Any]]:
    """Extract percentages, decimals, deltas, p-values, sample sizes, and unitized measurements."""
    tokens: List[Dict[str, Any]] = []
    # Strip markdown links/URLs/DOIs/citation brackets so [1] or DOI 10.1000/123 are not treated as metrics
    cleaned = re.sub(r"https?://\S+", " ", text)
    cleaned = re.sub(r"\b10\.\d{4,9}/\S+", " ", cleaned)
    cleaned = re.sub(r"\[(?:MISSING_IN_SOURCE|NEEDS_CITATION|CONFLICT_IN_SOURCE|UNVERIFIED|UNREADABLE)[^\]]*\]", " ", cleaned)
    cleaned = re.sub(r"(?:Table|Tab\.?|Figure|Fig\.?|Eq\.?|Equation|Section|Sec\.?|图|表|式|第)\s*[(\[]?\s*[S]?\d+(?:\.\d+)*\s*[)\]]?", " ", cleaned, flags=re.I)

    # 1. Sample sizes n = 120 / N = 500
    for m in re.finditer(r"\b[nN]\s*=\s*(\d+(?:,\d{3})*)\b", cleaned):
        val = float(m.group(1).replace(",", ""))
        tokens.append({"raw": m.group(0), "value": val, "kind": "sample_size", "decimals": 0})

    # 2. p-values
    for m in re.finditer(r"\bp\s*([<>≤≥=])\s*(0?\.\d+(?:[eE][+-]?\d+)?|\d+(?:\.\d+)?[eE][+-]?\d+)", cleaned, re.I):
        val = float(m.group(2))
        dec = len(m.group(2).split(".")[1]) if "." in m.group(2) and "e" not in m.group(2).lower() else 4
        tokens.append({"raw": m.group(0), "value": val, "kind": "p_value", "decimals": dec})

    # 3. Percentages / pp / decimals / scientific / unitized numbers
    pat = re.compile(
        r"(?<![A-Za-z0-9_./-])([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*"
        r"(%|pp|ms|s|Hz|kHz|MHz|GHz|KB|MB|GB|TB|mm|cm|km|mg|kg|mL|dB|°C|mol|mM|μM|uM)?(?![A-Za-z0-9_])"
    )
    for m in pat.finditer(cleaned):
        raw_num = m.group(1)
        unit = m.group(2) or ""
        is_float = ("." in raw_num) or ("e" in raw_num.lower())
        is_signed = raw_num.startswith(("+", "-"))
        if not unit and not is_float and not is_signed:
            continue
        val = float(raw_num.replace(",", ""))
        if not unit and not is_float and 1900 <= abs(val) <= 2099:
            continue
        dec = len(raw_num.split(".")[1]) if "." in raw_num and "e" not in raw_num.lower() else 0
        tokens.append({
            "raw": raw_num + unit,
            "value": val,
            "unit": unit,
            "kind": "delta" if is_signed else ("percentage" if unit in ("%", "pp") else "metric"),
            "decimals": dec,
        })
    return tokens


def numeric_matches(val: float, decimals: int, candidates: List[float]) -> bool:
    tol = max(0.55 * (10 ** (-decimals)), 1e-6) if decimals > 0 else 0.55
    for c in candidates:
        if abs(val - c) <= tol:
            return True
        # Also allow sign-flipped deltas (e.g., "-18.2 ms" vs "reduced by 18.2 ms")
        if abs(abs(val) - abs(c)) <= tol and val != 0:
            return True
        # Also allow proportion <-> percentage (0.912 vs 91.2%)
        if abs(val * 100.0 - c) <= max(tol * 100.0, 0.06) or abs(val / 100.0 - c) <= max(tol / 100.0, 0.0006):
            return True
    return False


def extract_domain_terms(text: str) -> Set[str]:
    terms: Set[str] = set()
    for w in re.findall(r"\b[A-Za-z][A-Za-z0-9-]{3,}\b", text):
        lw = w.lower()
        if lw not in EN_STOPWORDS and not lw.isdigit():
            terms.add(lw)
    for acr in re.findall(r"\b[A-Z][A-Z0-9-]{1,8}\b", text):
        if acr not in COMMON_ACRONYMS:
            terms.add(acr.lower())
    # Chinese content terms (2-4 char chunks split by punctuation/particles)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if len(seg) <= 4:
            if seg not in ZH_STOPWORDS:
                terms.add(seg)
        else:
            # Extract sliding 2-char and 3-char meaningful n-grams excluding stopwords
            for n in (2, 3):
                for i in range(0, len(seg) - n + 1):
                    g = seg[i : i + n]
                    if g not in ZH_STOPWORDS and not any(ch in g for ch in "的了是在与和及对为将被把并等中上有不"):
                        terms.add(g)
    return terms


def extract_intro_contributions(intro_text: str) -> List[Dict[str, Any]]:
    """Extract explicitly claimed contributions from Introduction."""
    contribs: List[Dict[str, Any]] = []
    lines = intro_text.splitlines()
    for idx, line in enumerate(lines, start=1):
        s = line.strip()
        if not s:
            continue
        # Bullet or numbered contribution lines
        if re.match(r"^(?:[-*•]|\d+[\.\)）、]|\([1-9]\))\s+", s):
            clean = re.sub(r"^(?:[-*•]|\d+[\.\)）、]|\([1-9]\))\s+", "", s)
            clean = re.sub(r"^\*\*(?:Contribution\s*\d+|贡献\s*\d+)[:：]?\*\*\s*", "", clean, flags=re.I)
            if len(clean) >= 12:
                contribs.append({"line_offset": idx, "text": clean, "source": "list_item"})
        elif re.search(
            r"\b(?:our (?:main |key |primary )?contributions?|we propose|we introduce|we design|we develop|we construct)\b|"
            r"(?:本文(?:主要)?贡献|本文提出|本文设计|本文构建)",
            s,
            re.I,
        ):
            # Split into sentences and take matching sentence(s)
            for sent in re.split(r"(?<=[\.\!\?。！？])\s+", s):
                if re.search(
                    r"\b(?:we propose|we introduce|we design|we develop|we construct|contribution)\b|(?:本文提出|本文设计|本文构建|贡献)",
                    sent,
                    re.I,
                ) and not re.search(r"(?:as follows|summarized below|贡献如下|如下)[:：]?\s*$", sent, re.I):
                    if len(sent.strip()) >= 18:
                        contribs.append({"line_offset": idx, "text": sent.strip(), "source": "prose_claim"})
    return contribs


def audit_cross_references(full_text: str, body_text: str) -> Dict[str, Any]:
    """Audit Table, Figure, and Equation definitions vs in-text mentions."""
    defined: Dict[str, Set[str]] = {"table": set(), "figure": set(), "equation": set()}
    mentioned: Dict[str, Set[str]] = {"table": set(), "figure": set(), "equation": set()}

    for line in full_text.splitlines():
        s = line.strip()
        # Table definitions: **Table 1.** / Table 1: / **表 1** / 表1：
        tm = re.match(r"^(?:\*\*)?(?:Table|Tab\.?|表)\s*([S]?\d+[A-Za-z]?)(?:\*\*)?[\.:：\s]", s, re.I)
        if tm and len(s) > len(tm.group(0)) + 2:
            defined["table"].add(tm.group(1).upper())
        # Figure definitions: **Figure 1.** / **Fig. 1.** / **图 1** / ![...](...)
        fm = re.match(r"^(?:\*\*)?(?:Figure|Fig\.?|图)\s*([S]?\d+[A-Za-z]?)(?:\*\*)?[\.:：\s]", s, re.I)
        if fm and len(s) > len(fm.group(0)) + 2:
            defined["figure"].add(fm.group(1).upper())
        # Equation tags: \tag{1} or (1) at end of display math
        for eqm in re.finditer(r"\\tag\{(\d+)\}", s):
            defined["equation"].add(eqm.group(1))
        if re.match(r"^\$\$.*\((\d+)\)\s*\$\$$", s):
            defined["equation"].add(re.search(r"\((\d+)\)\s*\$\$$", s).group(1))  # type: ignore
        # LaTeX \label{tab:1} / \label{fig:1} / \label{eq:1}
        for lm in re.finditer(r"\\label\{(tab|table|fig|figure|eq|equation):([^}]+)\}", s, re.I):
            k = lm.group(1).lower()
            kind = "table" if k.startswith("tab") else ("figure" if k.startswith("fig") else "equation")
            defined[kind].add(lm.group(2).upper())

    # Remove caption lines themselves before scanning in-text mentions
    non_caption_lines = []
    for line in body_text.splitlines():
        s = line.strip()
        if re.match(r"^(?:\*\*)?(?:Table|Tab\.?|Figure|Fig\.?|表|图)\s*[S]?\d+[A-Za-z]?(?:\*\*)?[\.:：]", s, re.I):
            continue
        non_caption_lines.append(line)
    scan_text = "\n".join(non_caption_lines)

    for m in re.finditer(r"(?:\b(?:Table|Tab\.?)|表)\s*([S]?\d+[A-Za-z]?)\b", scan_text, re.I):
        mentioned["table"].add(m.group(1).upper())
    for m in re.finditer(r"(?:\b(?:Figure|Fig\.?)|图)\s*([S]?\d+[A-Za-z]?)\b", scan_text, re.I):
        mentioned["figure"].add(m.group(1).upper())
    for m in re.finditer(r"(?:\b(?:Eq\.?|Equation)|式|公式)\s*\(?(\d+)\)?", scan_text, re.I):
        mentioned["equation"].add(m.group(1))
    for m in re.finditer(r"\\(?:eq)?ref\{(tab|table|fig|figure|eq|equation):([^}]+)\}", scan_text, re.I):
        k = m.group(1).lower()
        kind = "table" if k.startswith("tab") else ("figure" if k.startswith("fig") else "equation")
        mentioned[kind].add(m.group(2).upper())

    dangling: List[Dict[str, str]] = []
    orphans: List[Dict[str, str]] = []
    non_sequential: List[Dict[str, Any]] = []

    for kind in ("table", "figure", "equation"):
        for ref_id in sorted(mentioned[kind]):
            if ref_id not in defined[kind]:
                dangling.append({"type": kind, "id": ref_id, "message": f"Dangling {kind} reference '{kind.title()} {ref_id}' has no matching caption/definition."})
        for def_id in sorted(defined[kind]):
            if def_id not in mentioned[kind] and kind in ("table", "figure"):
                orphans.append({"type": kind, "id": def_id, "message": f"Defined {kind} '{kind.title()} {def_id}' is never referenced in body text."})
        # Check sequential integer numbering
        int_ids = sorted(int(x) for x in defined[kind] if x.isdigit())
        if int_ids:
            expected = list(range(1, max(int_ids) + 1))
            missing_nums = [x for x in expected if x not in int_ids]
            if missing_nums:
                non_sequential.append({"type": kind, "defined": int_ids, "missing_numbers": missing_nums})

    return {
        "defined": {k: sorted(v) for k, v in defined.items()},
        "mentioned": {k: sorted(v) for k, v in mentioned.items()},
        "dangling": dangling,
        "orphans": orphans,
        "non_sequential": non_sequential,
    }


def extract_citations_and_refs(body_text: str, refs_text: str) -> Dict[str, Any]:
    """Extract inline citations from body and entries from References section."""
    # Strip uncertainty markers first
    clean_body = re.sub(r"\[(?:MISSING_IN_SOURCE|NEEDS_CITATION|CONFLICT_IN_SOURCE|UNVERIFIED|UNREADABLE)[^\]]*\]", " ", body_text)

    numeric_cites: Set[int] = set()
    author_year_cites: List[Tuple[str, str, str]] = []  # (surname_lower, year, raw)
    latex_cites: Set[str] = set()

    # Numeric citations: [1], [1, 2], [1-3], [1–3]
    for m in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", clean_body):
        inner = m.group(1)
        for part in re.split(r"\s*,\s*", inner):
            if "-" in part or "–" in part:
                a, b = re.split(r"\s*[-–]\s*", part, maxsplit=1)
                if a.isdigit() and b.isdigit() and int(b) - int(a) <= 30:
                    for num in range(int(a), int(b) + 1):
                        numeric_cites.add(num)
            elif part.isdigit():
                numeric_cites.add(int(part))

    # Parenthetical author-year: (Smith et al., 2023; Jones & Lee, 2022) or (张伟等, 2023)
    for m in re.finditer(r"[\(（]([^()（）]{4,140}(?:19|20)\d{2}[a-z]?[^()（）]{0,40})[\)）]", clean_body):
        group = m.group(1)
        for seg in re.split(r"[;；]", group):
            seg = seg.strip()
            cm = re.search(
                r"([A-Z][A-Za-z'-]+|[\u4e00-\u9fff]{2,4})(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'-]+|&\s*[A-Z][A-Za-z'-]+)|等|和[\u4e00-\u9fff]{2,4})?[,，\s]+((?:19|20)\d{2})",
                seg,
            )
            if cm:
                author_year_cites.append((cm.group(1).lower(), cm.group(2), seg))

    # Narrative author-year: Smith et al. (2023) or 张伟等（2023）
    for m in re.finditer(
        r"\b([A-Z][A-Za-z'-]+|[\u4e00-\u9fff]{2,4})(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'-]+|&\s*[A-Z][A-Za-z'-]+)|等)\s*[\(（]((?:19|20)\d{2})[\)）]",
        clean_body,
    ):
        author_year_cites.append((m.group(1).lower(), m.group(2), m.group(0)))

    # LaTeX / Pandoc cites: \cite{k1,k2} or [@k1]
    for m in re.finditer(r"\\cite[pt]?\{([^}]+)\}|\[@([A-Za-z0-9_:-]+)\]", clean_body):
        raw_keys = m.group(1) or m.group(2)
        for k in raw_keys.split(","):
            if k.strip():
                latex_cites.add(k.strip())

    # Parse References entries
    ref_entries: List[Dict[str, Any]] = []
    for idx, line in enumerate(refs_text.splitlines(), start=1):
        s = line.strip()
        if not s or len(s) < 15:
            continue
        rm = re.match(r"^(?:\[(\d+)\]|(\d+)\.|\-\s*)\s*(.+)$", s)
        ref_num = int(rm.group(1) or rm.group(2)) if rm and (rm.group(1) or rm.group(2)) else None
        rbody = rm.group(3).strip() if rm else s
        yr_m = re.search(r"\b((?:19|20)\d{2})\b", rbody)
        yr = yr_m.group(1) if yr_m else ""
        doi_m = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", rbody)
        doi = doi_m.group(1).rstrip(".,;)") if doi_m else ""
        ref_entries.append({
            "index": ref_num if ref_num is not None else idx,
            "numbered": ref_num,
            "year": yr,
            "doi": doi,
            "text": rbody,
            "lower": rbody.lower(),
        })

    styles_used = []
    if numeric_cites:
        styles_used.append("numeric")
    if author_year_cites:
        styles_used.append("author_year")
    if latex_cites:
        styles_used.append("latex_key")

    missing_in_refs: List[str] = []
    cited_ref_indices: Set[int] = set()

    # Check numeric cites
    numbered_map = {r["numbered"]: r for r in ref_entries if r["numbered"] is not None}
    for num in sorted(numeric_cites):
        if num in numbered_map:
            cited_ref_indices.add(num)
        elif 1 <= num <= len(ref_entries):
            cited_ref_indices.add(ref_entries[num - 1]["index"])
        else:
            missing_in_refs.append(f"[{num}]")

    # Check author-year cites
    for sn, yr, raw in author_year_cites:
        found = False
        for r in ref_entries:
            if sn in r["lower"] and (not yr or yr in r["lower"]):
                found = True
                cited_ref_indices.add(r["index"])
                break
        if not found:
            missing_in_refs.append(raw)

    uncited_refs = [r["text"][:100] for r in ref_entries if r["index"] not in cited_ref_indices and not latex_cites]

    return {
        "styles_used": styles_used,
        "numeric_cites": sorted(numeric_cites),
        "author_year_cites": [{"surname": a, "year": y, "raw": r} for a, y, r in author_year_cites],
        "latex_cites": sorted(latex_cites),
        "reference_entries_count": len(ref_entries),
        "reference_entries": ref_entries,
        "missing_in_references": sorted(set(missing_in_refs)),
        "uncited_references": uncited_refs,
    }


def write_early_checkpoint(
    checkpoint_path: Path,
    case_brief: Dict[str, Any],
    materials_index: Dict[str, Any],
    manuscript_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Write Stage-2 honest partial result.json satisfying Harbor output_contract."""
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    case_id = case_brief.get("case_id", "UNKNOWN_CASE_ID")
    req_fields = case_brief.get("required_output_fields") or []

    sources = [f["path"] for f in materials_index.get("files", []) if f.get("role") == "source_material"]
    missing = [m["recommended_marker"] for m in materials_index.get("missing_signals", [])]
    conflicts = materials_index.get("conflicts", [])

    payload: Dict[str, Any] = {
        "case_id": case_id,
        "status": "partial",
        "stage": "stage2_intake_and_checkpoint",
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "manuscript_path": str(manuscript_path) if manuscript_path else "[PENDING_DRAFT]",
        "artifact_paths": [str(manuscript_path)] if manuscript_path and manuscript_path.is_file() else [],
        "sources": sources,
        "uncertainty": [
            "Stage-2 early checkpoint saved prior to final verified manuscript completion.",
            *missing,
        ],
        "missing_in_source": missing,
        "conflicts": conflicts,
        "human_review_items": [
            {
                "item_id": f"HR{idx:03d}",
                "category": "missing_in_source",
                "detail": m["detail"],
                "marker": m["recommended_marker"],
            }
            for idx, m in enumerate(materials_index.get("missing_signals", []), start=1)
        ],
        "change_records": [
            {
                "version": "v0.1-checkpoint",
                "action": "initialized_from_intake",
                "summary": f"Indexed {len(sources)} source files, {len(materials_index.get('tables', []))} tables, {len(materials_index.get('bibliography', []))} bib entries.",
            }
        ],
    }

    # Ensure every required output_contract field is explicitly populated
    for field in req_fields:
        if field not in payload:
            payload[field] = "[PENDING_DRAFT:stage2_checkpoint]"

    checkpoint_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def run_coherence_audit(
    manuscript_path: Optional[Path],
    materials_index: Dict[str, Any],
    case_brief: Dict[str, Any],
    rubric: Dict[str, Any],
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    if not manuscript_path or not manuscript_path.is_file():
        return {
            "schema_version": SCRIPT_VERSION,
            "mode": "checkpoint_only",
            "status": "CHECKPOINT_INITIALIZED",
            "errors": [],
            "warnings": [],
        }

    text = manuscript_path.read_text(encoding="utf-8-sig")
    # Build aliases map from rubric if provided
    aliases = dict(DEFAULT_SECTION_ALIASES)
    for sec in rubric.get("imrad_sections", []):
        sid = sec.get("id")
        if sid:
            aliases[sid] = list(sec.get("aliases_en", [])) + list(sec.get("aliases_zh", []))

    parsed = parse_manuscript_sections(text, aliases)
    ctext = parsed["canonical_text"]
    total_len = count_words_bilingual(text)

    # 1. Required IMRaD section completeness
    req_sections = case_brief.get("required_sections") or [
        "title", "abstract", "introduction", "methods", "results", "discussion", "limitations", "conclusion", "references"
    ]
    present_sections = sorted(ctext.keys())
    missing_sections: List[str] = []
    for req in req_sections:
        if req == "limitations":
            # Also check if concrete limitations are discussed inside discussion/conclusion
            disc = ctext.get("discussion", "") + "\n" + ctext.get("conclusion", "")
            has_lim = "limitations" in ctext or bool(
                re.search(r"\b(?:limitation|limitations|caveat|shortcoming|threat to validity)\b|(?:局限性|不足之处|局限在于)", disc, re.I)
            )
            if not has_lim:
                missing_sections.append("limitations")
                errors.append({
                    "code": "missing_limitations",
                    "section": "limitations",
                    "message": "No dedicated Limitations section/subsection or concrete limitation discussion found.",
                })
        elif req not in ctext:
            # Allow explicit [MISSING_IN_SOURCE:<section>] disclosure
            if not re.search(rf"\[MISSING_IN_SOURCE:[^\]]*{re.escape(req)}", text, re.I):
                missing_sections.append(req)
                errors.append({
                    "code": "missing_required_section",
                    "section": req,
                    "message": f"Required IMRaD section '{req}' is missing and not explicitly tagged with [MISSING_IN_SOURCE:...].",
                })

    # Word count & section proportion checks
    word_limit = case_brief.get("word_limit")
    if isinstance(word_limit, int) and word_limit > 0:
        if total_len["effective_length"] > int(word_limit * 1.15):
            warnings.append({
                "code": "word_limit_exceeded",
                "section": "manuscript",
                "message": f"Effective length {total_len['effective_length']} exceeds word_limit {word_limit} by >15%.",
            })

    abs_len = count_words_bilingual(ctext.get("abstract", ""))["effective_length"]
    res_len = count_words_bilingual(ctext.get("results", ""))["effective_length"]
    if abs_len > 0 and res_len > 0 and res_len < abs_len * 0.6:
        warnings.append({
            "code": "section_balance_results_too_short",
            "section": "results",
            "message": f"Results section ({res_len}) is unusually short compared to Abstract ({abs_len}).",
        })

    # 2. Title <-> Abstract <-> Introduction <-> Conclusion alignment
    title_terms = extract_domain_terms(ctext.get("title", ""))
    if title_terms:
        for target_sec in ("abstract", "introduction", "conclusion"):
            if target_sec in ctext:
                sec_terms = extract_domain_terms(ctext[target_sec])
                overlap = title_terms & sec_terms
                if not overlap:
                    warnings.append({
                        "code": "title_section_topic_drift",
                        "section": target_sec,
                        "message": f"Zero domain-keyword overlap between Title and {target_sec.title()}.",
                    })

    # 3. Introduction Contributions <-> Methods & Results 1-to-1 Alignment
    intro_contribs = extract_intro_contributions(ctext.get("introduction", ""))
    methods_lower = ctext.get("methods", "").lower()
    results_lower = ctext.get("results", "").lower()
    methods_terms = extract_domain_terms(ctext.get("methods", ""))
    results_terms = extract_domain_terms(ctext.get("results", ""))
    contrib_audit: List[Dict[str, Any]] = []

    for idx_c, citem in enumerate(intro_contribs, start=1):
        cterms = extract_domain_terms(citem["text"])
        in_methods = sorted(t for t in cterms if (t in methods_terms or t in methods_lower))
        in_results = sorted(t for t in cterms if (t in results_terms or t in results_lower))
        supported_m = len(in_methods) >= 1 or not cterms
        supported_r = len(in_results) >= 1 or not cterms
        contrib_audit.append({
            "contribution_id": f"CONTRIB_{idx_c}",
            "text": citem["text"][:200],
            "salient_terms": sorted(cterms)[:12],
            "matched_in_methods": in_methods[:8],
            "matched_in_results": in_results[:8],
            "supported_in_methods": supported_m,
            "supported_in_results": supported_r,
        })
        if cterms and (not supported_m or not supported_r):
            missing_in = []
            if not supported_m:
                missing_in.append("Methods")
            if not supported_r:
                missing_in.append("Results")
            errors.append({
                "code": "unsupported_contribution",
                "section": "introduction",
                "contribution_id": f"CONTRIB_{idx_c}",
                "message": f"Introduction contribution '{citem['text'][:120]}' has zero term support in {', '.join(missing_in)}.",
            })

    # 4. Abstract & Conclusion Metrics <-> Results Parity
    results_tokens = extract_quantitative_tokens(ctext.get("results", ""))
    methods_tokens = extract_quantitative_tokens(ctext.get("methods", ""))
    results_vals = [t["value"] for t in results_tokens]
    methods_vals = [t["value"] for t in methods_tokens]
    parity_checks: List[Dict[str, Any]] = []

    for check_sec, err_code in (("abstract", "abstract_results_metric_mismatch"), ("conclusion", "conclusion_results_metric_mismatch")):
        if check_sec not in ctext or "results" not in ctext:
            continue
        sec_tokens = extract_quantitative_tokens(ctext[check_sec])
        for tok in sec_tokens:
            pool = (results_vals + methods_vals) if tok["kind"] == "sample_size" else results_vals
            matched = numeric_matches(tok["value"], tok["decimals"], pool)
            parity_checks.append({
                "section": check_sec,
                "token": tok["raw"],
                "value": tok["value"],
                "kind": tok["kind"],
                "matched_in_results": matched,
            })
            if not matched:
                errors.append({
                    "code": err_code,
                    "section": check_sec,
                    "token": tok["raw"],
                    "message": f"Quantitative value '{tok['raw']}' in {check_sec.title()} does not match any value reported in Results.",
                })

    # 5. Methods <-> Results Setup Parity (metrics & baselines)
    if "methods" in ctext and "results" in ctext:
        m_metrics = {km for km in KNOWN_METRICS if re.search(rf"(?<![a-zA-Z0-9]){re.escape(km)}(?![a-zA-Z0-9])", methods_lower)}
        r_metrics = {km for km in KNOWN_METRICS if re.search(rf"(?<![a-zA-Z0-9]){re.escape(km)}(?![a-zA-Z0-9])", results_lower)}
        for m_only in sorted(m_metrics - r_metrics):
            warnings.append({
                "code": "method_without_result",
                "section": "methods->results",
                "message": f"Evaluation metric '{m_only}' introduced in Methods is not reported in Results.",
            })
        for r_only in sorted(r_metrics - m_metrics):
            warnings.append({
                "code": "result_without_method",
                "section": "results->methods",
                "message": f"Evaluation metric '{r_only}' reported in Results was not introduced in Methods.",
            })

        # Also check source table entity/baseline names from method/model comparison tables
        source_entities: Set[str] = set()
        method_col_hints = (
            "method", "model", "baseline", "approach", "system", "algorithm",
            "architecture", "variant", "condition", "group", "方法", "模型", "基线", "算法", "组别", "方案",
        )
        for tbl in materials_index.get("tables", []):
            headers = tbl.get("headers") or []
            first_hdr = headers[0].strip().lower() if headers else ""
            if not any(h in first_hdr for h in method_col_hints):
                continue
            for r in tbl.get("sample_rows", []):
                if r and len(r[0].strip()) >= 3 and not re.match(r"^[\d.\s-]+$", r[0].strip()):
                    source_entities.add(r[0].strip())
        for ent in sorted(source_entities):
            ent_pat = rf"(?<![a-zA-Z0-9]){re.escape(ent.lower())}(?![a-zA-Z0-9])"
            in_m = bool(re.search(ent_pat, methods_lower))
            in_r = bool(re.search(ent_pat, results_lower))
            if in_m and not in_r:
                warnings.append({
                    "code": "method_without_result",
                    "section": "methods->results",
                    "message": f"Method/baseline '{ent}' mentioned in Methods has no reported outcome in Results.",
                })
            elif in_r and not in_m:
                warnings.append({
                    "code": "result_without_method",
                    "section": "results->methods",
                    "message": f"Method/baseline '{ent}' reported in Results was not described in Methods.",
                })

    # 6. Academic Prose Quality: Cliches, Causal Overclaims, Superlatives, Uncertainty Reporting
    pq = rubric.get("prose_quality_patterns", {})
    body_without_refs = "\n".join(
        v for k, v in ctext.items() if k != "references"
    ) or text

    cliche_pats = pq.get("cliche_openers_en", []) + pq.get("cliche_openers_zh", [])
    causal_pats = pq.get("causal_overclaim_en", []) + pq.get("causal_overclaim_zh", [])
    superlative_pats = pq.get("superlative_overclaim_en", []) + pq.get("superlative_overclaim_zh", [])
    corr_pats = pq.get("correlational_indicators", [r"\bcorrelat(?:ion|ed)\b", r"\bassociat(?:ion|ed)\b", r"\br\s*=\s*0?\.\d+", r"相关系数"])
    causal_design_pats = pq.get("causal_design_indicators", [r"\brandomized controlled trial\b", r"\bRCT\b", r"\binterventional\b", r"随机对照试验"])

    is_correlational = any(re.search(p, body_without_refs, re.I) for p in corr_pats)
    has_causal_design = any(re.search(p, body_without_refs, re.I) for p in causal_design_pats)

    lines_all = text.splitlines()
    for lineno, ln in enumerate(lines_all, start=1):
        for pat in cliche_pats:
            m = re.search(pat, ln, re.I)
            if m:
                warnings.append({
                    "code": "cliche_prose",
                    "line": lineno,
                    "match": m.group(0),
                    "message": f"Line {lineno}: Cliché filler phrase '{m.group(0)}' detected; replace with specific scientific framing.",
                })
        for pat in causal_pats:
            m = re.search(pat, ln, re.I)
            if m:
                rec = {
                    "code": "causal_overclaim",
                    "line": lineno,
                    "match": m.group(0),
                    "correlational_context": is_correlational and not has_causal_design,
                    "message": (
                        f"Line {lineno}: Causal overclaim '{m.group(0)}' detected"
                        + (" in a correlational/observational study without causal design." if (is_correlational and not has_causal_design) else "; temper claim to match empirical evidence.")
                    ),
                }
                if is_correlational and not has_causal_design:
                    errors.append(rec)
                else:
                    warnings.append(rec)
        for pat in superlative_pats:
            m = re.search(pat, ln, re.I)
            if m:
                warnings.append({
                    "code": "superlative_overclaim",
                    "line": lineno,
                    "match": m.group(0),
                    "message": f"Line {lineno}: Superlative/promotional term '{m.group(0)}' detected; replace with exact quantitative comparison.",
                })

    # Uncertainty / Error Bar reporting in Results
    if "results" in ctext:
        res_txt = ctext["results"]
        has_unc = bool(re.search(r"±|\+/-|\bSD\b|\bSE\b|\bCI\b|\bIQR\b|标准差|置信区间|误差|\[MISSING_IN_SOURCE:", res_txt))
        source_has_unc = any(n.get("kind") == "uncertainty" for n in materials_index.get("numbers_index", []))
        if not has_unc:
            if source_has_unc:
                errors.append({
                    "code": "missing_uncertainty_reporting",
                    "section": "results",
                    "message": "Source materials contain uncertainty/error bars (±/SD/CI), but Results omits uncertainty reporting.",
                })
            else:
                warnings.append({
                    "code": "missing_uncertainty_reporting",
                    "section": "results",
                    "message": "Results does not report variability/uncertainty (±/SD/CI) or a [MISSING_IN_SOURCE:...] disclosure.",
                })

    # 7. Cross-reference Integrity (Table / Figure / Equation)
    xref = audit_cross_references(text, body_without_refs)
    for d in xref["dangling"]:
        errors.append({"code": "dangling_cross_reference", "section": "body", "message": d["message"], "ref": d})
    for o in xref["orphans"]:
        warnings.append({"code": "orphan_figure_or_table", "section": "body", "message": o["message"], "ref": o})
    for ns in xref["non_sequential"]:
        warnings.append({
            "code": "non_sequential_numbering",
            "section": "body",
            "message": f"Non-sequential {ns['type']} numbering: defined {ns['defined']}, missing {ns['missing_numbers']}.",
        })

    # 8. Inline Citation vs References Section Consistency
    cite_audit = extract_citations_and_refs(body_without_refs, ctext.get("references", ""))
    if len(cite_audit["styles_used"]) > 1:
        warnings.append({
            "code": "mixed_citation_styles",
            "section": "citations",
            "message": f"Multiple inline citation styles mixed in manuscript: {cite_audit['styles_used']}.",
        })
    for mref in cite_audit["missing_in_references"]:
        errors.append({
            "code": "inline_citation_missing_from_references",
            "section": "references",
            "citation": mref,
            "message": f"Inline citation '{mref}' has no matching entry in References section.",
        })
    for uref in cite_audit["uncited_references"]:
        warnings.append({
            "code": "uncited_reference_entry",
            "section": "references",
            "message": f"Reference entry appears uncited in body text: '{uref}'.",
        })

    # 9. Acronym Consistency
    defined_acrs: Dict[str, Tuple[int, str]] = {}
    first_use_acrs: Dict[str, int] = {}
    for lineno, ln in enumerate(lines_all, start=1):
        # Skip title/headings/table separator/references
        if ln.strip().startswith("#"):
            continue
        for am in re.finditer(r"([A-Za-z][A-Za-z0-9 -]{3,60})\s*\(([A-Z][A-Z0-9-]{1,10})\)", ln):
            acr = am.group(2)
            exp = am.group(1).strip().lower()
            if acr in defined_acrs and defined_acrs[acr][1] != exp:
                warnings.append({
                    "code": "inconsistent_acronym_definition",
                    "line": lineno,
                    "acronym": acr,
                    "message": f"Acronym '{acr}' redefined differently on line {lineno}.",
                })
            else:
                defined_acrs[acr] = (lineno, exp)
        for um in re.finditer(r"\b([A-Z]{2,8})\b", ln):
            acr = um.group(1)
            if acr in COMMON_ACRONYMS or acr in first_use_acrs:
                continue
            first_use_acrs[acr] = lineno

    for acr, def_ln in defined_acrs.items():
        if acr in first_use_acrs and first_use_acrs[acr] < def_ln[0]:
            warnings.append({
                "code": "acronym_used_before_definition",
                "acronym": acr,
                "first_use_line": first_use_acrs[acr],
                "defined_line": def_ln[0],
                "message": f"Acronym '{acr}' used on line {first_use_acrs[acr]} before definition on line {def_ln[0]}.",
            })

    status = "PASS" if not errors else "FAIL"
    return {
        "schema_version": SCRIPT_VERSION,
        "mode": "full_audit",
        "manuscript": str(manuscript_path),
        "status": status,
        "length": total_len,
        "sections_present": present_sections,
        "missing_sections": missing_sections,
        "parsed_sections": parsed["raw_sections"],
        "contribution_alignment": contrib_audit,
        "abstract_conclusion_parity": parity_checks,
        "cross_references": xref,
        "citations_audit": {
            "styles_used": cite_audit["styles_used"],
            "numeric_count": len(cite_audit["numeric_cites"]),
            "author_year_count": len(cite_audit["author_year_cites"]),
            "latex_count": len(cite_audit["latex_cites"]),
            "reference_entries_count": cite_audit["reference_entries_count"],
            "missing_in_references": cite_audit["missing_in_references"],
            "uncited_references_count": len(cite_audit["uncited_references"]),
        },
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="IMRaD cross-section coherence auditor & early checkpoint initializer.")
    ap.add_argument("--manuscript", default=None, help="Path to draft/final manuscript (.md or .tex).")
    ap.add_argument("--materials-index", required=True, help="Path to /app/work/materials_index.json.")
    ap.add_argument("--case-brief", required=True, help="Path to /app/work/case_brief.json.")
    ap.add_argument("--rubric", default=None, help="Optional path to resources/imrad_writing_rubric.json.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to initialize Stage-2 partial /app/output/result.json.")
    ap.add_argument("--output", default="/app/work/imrad_audit.json", help="Output path for audit JSON report.")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any audit errors are detected.")
    args = ap.parse_args()

    materials_index = load_json_optional(Path(args.materials_index))
    case_brief = load_json_optional(Path(args.case_brief))
    rubric = load_json_optional(Path(args.rubric)) if args.rubric else {}

    manuscript_path = Path(args.manuscript) if args.manuscript else None
    if args.init_checkpoint:
        write_early_checkpoint(Path(args.init_checkpoint), case_brief, materials_index, manuscript_path)
        print(f"[CHECKPOINT OK] Wrote Stage-2 partial checkpoint to {args.init_checkpoint}")

    report = run_coherence_audit(manuscript_path, materials_index, case_brief, rubric)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[IMRAD AUDIT {report['status']}] errors={report.get('error_count', 0)} "
        f"warnings={report.get('warning_count', 0)} report={out_path}"
    )
    if args.strict and report.get("error_count", 0) > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
