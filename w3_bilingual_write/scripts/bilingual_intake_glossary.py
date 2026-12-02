#!/usr/bin/env python3
"""Script 1: Bilingual Scholarly Intake, Structural Indexing & Glossary Extractor.

Reads Harbor /input/case.json, /input/task.md, source manuscript(s)
(.md/.txt/.tex/.docx/.pdf/.json), and any user glossary/style guide under /input/.
Segments content into stable P001 / P001.S1 units, extracts factual & epistemic
anchors, detects user glossary conflicts & polysemy risks, builds a budget-aware
chunking plan, and outputs:
  - <work_dir>/bilingual_index.json
  - <work_dir>/glossary_draft.json
  - <work_dir>/case_brief.json
  - <work_dir>/translations_template.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from _bilingual_core import (  # noqa: E402
    detect_garble_or_mojibake,
    detect_lang_profile,
    detect_register_issues,
    extract_citations,
    extract_crossrefs,
    extract_docx_text,
    extract_epistemic_profile,
    extract_equations_and_latex,
    extract_numeric_and_unit_anchors,
    extract_output_contract_keys,
    extract_pdf_text,
    load_rubric,
    read_text_with_fallback,
    split_sentences,
    term_in_text,
    write_json,
)

SUPPORTED_MANUSCRIPT_EXTS = {".md", ".markdown", ".txt", ".tex", ".docx", ".pdf", ".json"}
GLOSSARY_NAME_HINTS = ("glossary", "terminology", "term", "dict", "vocab", "style", "术语", "词表", "词汇")
UNSUPPORTED_LANG_HINTS = [
    (r"\b(?:japanese|ja-JP|日本語|日文|日语)\b", "Japanese"),
    (r"\b(?:korean|ko-KR|한국어|韩文|韩语)\b", "Korean"),
    (r"\b(?:french|fr-FR|法文|法语)\b", "French"),
    (r"\b(?:german|de-DE|德文|德语)\b", "German"),
    (r"\b(?:spanish|es-ES|西班牙语)\b", "Spanish"),
    (r"\b(?:russian|ru-RU|俄语|俄文)\b", "Russian"),
]


def _is_glossary_file(filename: str, ext: str) -> bool:
    low = filename.lower()
    if low in ("case.json", "task.md", "metadata.json"):
        return False
    if ext in (".csv", ".tsv"):
        return True
    return any(h in low for h in GLOSSARY_NAME_HINTS)


def _detect_direction_and_mode(
    task_text: str,
    case_data: Dict[str, Any],
    source_lang_dominant: str,
    explicit_direction: str,
) -> Tuple[str, str, List[str]]:
    """Infer direction (zh2en / en2zh / bilingual) and task mode honestly."""
    warnings: List[str] = []
    combined = (task_text + "\n" + json.dumps(case_data, ensure_ascii=False)).lower()

    if explicit_direction and explicit_direction != "auto":
        direction = explicit_direction
    else:
        for pat, lang_name in UNSUPPORTED_LANG_HINTS:
            if re.search(pat, combined, re.I):
                warnings.append(
                    f"[NEEDS_AUTHOR_CONFIRMATION] Task mentions {lang_name}; this Skill specializes in ZH<->EN "
                    "academic translation/writing. Proceed cautiously or mark unsupported sections honestly."
                )
        zh2en_signals = [
            "zh2en", "zh-to-en", "zh->en", "chinese to english", "chinese-to-english",
            "中译英", "汉译英", "翻译为英文", "翻译成英文", "英文稿", "英文论文", "translate into english",
            "english translation", "english abstract",
        ]
        en2zh_signals = [
            "en2zh", "en-to-zh", "en->zh", "english to chinese", "english-to-chinese",
            "英译中", "英译汉", "翻译为中文", "翻译成中文", "中文稿", "中文版", "translate into chinese",
            "chinese translation", "中文摘要",
        ]
        has_zh2en = any(s in combined for s in zh2en_signals)
        has_en2zh = any(s in combined for s in en2zh_signals)
        if has_zh2en and not has_en2zh:
            direction = "zh2en"
        elif has_en2zh and not has_zh2en:
            direction = "en2zh"
        elif has_zh2en and has_en2zh:
            direction = "bilingual"
        elif source_lang_dominant == "zh":
            direction = "zh2en"
        elif source_lang_dominant == "en":
            direction = "en2zh"
        else:
            direction = "bilingual"

    if any(k in combined for k in ("revise", "polish", "proofread", "audit", "校对", "润色", "修订", "改稿")):
        mode = "bilingual_audit_revise"
    elif any(k in combined for k in ("bilingual writing", "双语写作", "parallel", "双语对照", "abstract and body")):
        mode = "bilingual_writing"
    else:
        mode = f"{direction}_translation"

    return direction, mode, warnings


def _classify_unit_role(text: str, current_section: str, is_first_heading: bool) -> Tuple[str, str]:
    """Classify structural role and update active section label."""
    s = text.strip()
    low_sec = current_section.lower()

    # Markdown heading
    hm = re.match(r"^(#{1,6})\s+(.+)$", s)
    if hm:
        level = len(hm.group(1))
        title = hm.group(2).strip()
        if level == 1 and is_first_heading:
            return "title", title
        if re.search(r"^(?:abstract|摘要)\b", title, re.I):
            return "heading", "Abstract"
        if re.search(r"^(?:references|bibliography|参考文献)\b", title, re.I):
            return "heading", "References"
        if re.search(r"^(?:appendix|appendices|附录)", title, re.I):
            return "heading", title
        return "heading", title

    # LaTeX section / title commands
    if re.match(r"^\\title\{", s):
        return "title", "Title"
    lm = re.match(r"^\\(?:sub)*section\*?\{([^}]+)\}", s)
    if lm:
        sec_title = lm.group(1).strip()
        return "heading", sec_title

    # Captions
    if re.match(r"^(?:\\caption\{|\*{0,2}(?:Figure|Fig\.?|Table|Tab\.?|图|表|附图|附表)\s*S?\d+[A-Za-z]?\*{0,2}[\s:：.\-—])", s, re.I):
        return "caption", current_section

    # Tables (Markdown pipe table or LaTeX tabular)
    if (s.startswith("|") and "\n|" in s) or r"\begin{tabular" in s or r"\begin{table" in s:
        return "table", current_section

    # Display equations
    if s.startswith("$$") or s.startswith(r"\[") or re.match(r"^\\begin\{(?:equation|align|gather|eqnarray)", s):
        return "equation_block", current_section

    # Footnotes
    if re.match(r"^\[\^[^\]]+\]:", s) or s.startswith(r"\footnote{"):
        return "footnote", current_section

    # References section or reference entry
    if "reference" in low_sec or "bibliography" in low_sec or "参考文献" in current_section:
        return "reference", current_section
    if re.match(r"^(?:\[\d+\]|\\bibitem\{)", s):
        return "reference", current_section

    # Abstract section
    if "abstract" in low_sec or "摘要" in current_section:
        return "abstract", current_section

    # Appendix section
    if "appendix" in low_sec or "附录" in current_section:
        return "appendix", current_section

    # List item
    if re.match(r"^(?:[-*+]\s+|\d+\.\s+)", s):
        return "list_item", current_section

    return "body", current_section


def _segment_document(text: str, source_file: str, ext: str) -> List[Dict[str, Any]]:
    """Segment markdown/txt/tex/extracted text into ordered structural blocks with line/page locators."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    raw_blocks: List[Dict[str, Any]] = []

    current_page: Optional[int] = None
    buf: List[str] = []
    buf_start = 1
    in_env: Optional[str] = None
    in_fence = False
    in_dd_math = False

    def flush(end_line: int) -> None:
        nonlocal buf
        joined = "\n".join(buf).strip()
        if joined:
            raw_blocks.append({
                "text": joined,
                "source_file": source_file,
                "line_start": buf_start,
                "line_end": end_line,
                "page": current_page,
            })
        buf = []

    for idx, line in enumerate(lines, start=1):
        pm = re.fullmatch(r"\s*<!--\s*PAGE\s+(\d+)\s*-->\s*", line)
        if pm:
            flush(idx - 1)
            current_page = int(pm.group(1))
            continue

        stripped = line.strip()

        # Track fenced code blocks
        if stripped.startswith("```"):
            if not in_fence:
                if not buf:
                    buf_start = idx
                in_fence = True
                buf.append(line)
            else:
                buf.append(line)
                in_fence = False
                flush(idx)
            continue
        if in_fence:
            buf.append(line)
            continue

        # Track display math $$ ... $$ spanning multiple lines
        if stripped == "$$":
            if not in_dd_math:
                flush(idx - 1)
                buf_start = idx
                buf.append(line)
                in_dd_math = True
            else:
                buf.append(line)
                in_dd_math = False
                flush(idx)
            continue
        if in_dd_math:
            buf.append(line)
            continue

        # Track LaTeX multi-line environments (equation, align, table, figure, abstract, itemize)
        bm = re.search(r"\\begin\{(equation\*?|align\*?|gather\*?|table\*?|tabular|figure\*?|abstract|thebibliography)\}", stripped)
        if bm and not in_env:
            flush(idx - 1)
            in_env = bm.group(1)
            buf_start = idx
            buf.append(line)
            if f"\\end{{{in_env}}}" in stripped:
                in_env = None
                flush(idx)
            continue
        if in_env:
            buf.append(line)
            if f"\\end{{{in_env}}}" in stripped:
                in_env = None
                flush(idx)
            continue

        # Skip pure TeX preamble boilerplate lines if .tex before \begin{document}
        if ext == ".tex" and stripped.startswith((r"\documentclass", r"\usepackage", r"\begin{document}", r"\end{document}", r"\maketitle")):
            flush(idx - 1)
            continue

        # Blank line splits paragraphs
        if not stripped:
            flush(idx - 1)
            continue

        # Heading starts its own block
        if re.match(r"^#{1,6}\s+", stripped) or re.match(r"^\\(?:title|(?:sub)*section\*?)\{", stripped):
            flush(idx - 1)
            buf_start = idx
            buf.append(line)
            flush(idx)
            continue

        # Table rows stay grouped together, separate from surrounding prose
        is_pipe = stripped.startswith("|")
        if buf and is_pipe != buf[-1].strip().startswith("|"):
            flush(idx - 1)

        if not buf:
            buf_start = idx
        buf.append(line)

    flush(len(lines))
    return raw_blocks


def _parse_user_glossary_file(path: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Parse user-provided glossary (.json, .csv, .tsv, .md table, or .txt key=value)."""
    entries: List[Dict[str, Any]] = []
    warnings: List[str] = []
    ext = os.path.splitext(path)[1].lower()
    fname = os.path.basename(path)

    text, _enc, enc_warn = read_text_with_fallback(path)
    if enc_warn:
        warnings.append(f"{fname}: {enc_warn}")

    if ext == ".json":
        try:
            data = json.loads(text)
            items = data.get("terms", data) if isinstance(data, dict) else data
            if isinstance(items, dict):
                for k, v in items.items():
                    if isinstance(v, str):
                        entries.append({"source": str(k).strip(), "target": v.strip(), "origin": fname})
                    elif isinstance(v, dict):
                        entries.append({
                            "source": str(v.get("source", k)).strip(),
                            "target": str(v.get("target", "")).strip(),
                            "acronym": str(v.get("acronym", "")).strip(),
                            "discipline": str(v.get("discipline", "")).strip(),
                            "notes": str(v.get("notes", "")).strip(),
                            "origin": fname,
                        })
            elif isinstance(items, list):
                for it in items:
                    if isinstance(it, dict):
                        src = str(it.get("source") or it.get("src") or it.get("zh") or it.get("en") or it.get("term") or "").strip()
                        tgt = str(it.get("target") or it.get("tgt") or it.get("translation") or (it.get("en") if it.get("zh") else it.get("zh")) or "").strip()
                        if src and tgt:
                            entries.append({
                                "source": src,
                                "target": tgt,
                                "acronym": str(it.get("acronym", "")).strip(),
                                "discipline": str(it.get("discipline", "")).strip(),
                                "notes": str(it.get("notes", "")).strip(),
                                "origin": fname,
                            })
        except Exception as exc:
            warnings.append(f"Failed to parse JSON glossary {fname}: {exc}")
        return entries, warnings

    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        if reader.fieldnames:
            low_fields = {f.lower().strip(): f for f in reader.fieldnames if f}
            src_col = next((low_fields[k] for k in ("source", "src", "term", "source_term", "zh", "en", "原文", "术语") if k in low_fields), reader.fieldnames[0])
            tgt_col = next((low_fields[k] for k in ("target", "tgt", "translation", "target_term", "en", "zh", "译文", "目标术语") if k in low_fields and low_fields[k] != src_col), reader.fieldnames[1] if len(reader.fieldnames) > 1 else None)
            acr_col = next((low_fields[k] for k in ("acronym", "abbr", "缩写") if k in low_fields), None)
            note_col = next((low_fields[k] for k in ("notes", "note", "discipline", "备注") if k in low_fields), None)
            for row in reader:
                src = (row.get(src_col) or "").strip()
                tgt = (row.get(tgt_col) or "").strip() if tgt_col else ""
                if src and tgt:
                    entries.append({
                        "source": src,
                        "target": tgt,
                        "acronym": (row.get(acr_col) or "").strip() if acr_col else "",
                        "notes": (row.get(note_col) or "").strip() if note_col else "",
                        "origin": fname,
                    })
        return entries, warnings

    # Markdown pipe table or key=value / tab-separated text
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("|") and "|" in s[1:]:
            cells = [c.strip() for c in s.strip("|").split("|")]
            if len(cells) >= 2 and not all(set(c) <= set("-: ") for c in cells):
                if cells[0].lower() in ("source", "src", "term", "term id", "原文", "术语", "编号"):
                    continue
                if re.fullmatch(r"T\d+", cells[0]) and len(cells) >= 3:
                    src, tgt = cells[1], cells[2]
                    acr = cells[3] if len(cells) > 3 else ""
                else:
                    src, tgt = cells[0], cells[1]
                    acr = cells[2] if len(cells) > 2 else ""
                if src and tgt:
                    entries.append({"source": src, "target": tgt, "acronym": acr, "origin": fname})
            continue
        for sep in ("\t", "->", "=>", "=", "：", ":"):
            if sep in s:
                parts = s.split(sep, 1)
                src, tgt = parts[0].strip(" -*•"), parts[1].strip()
                if src and tgt and len(src) <= 80 and len(tgt) <= 120:
                    entries.append({"source": src, "target": tgt, "origin": fname})
                    break
    return entries, warnings


def _extract_candidate_terms(
    units: List[Dict[str, Any]],
    rubric: Dict[str, Any],
    direction: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract acronym pairs, parenthetical bilingual pairs, repeated domain phrases, and polysemy flags."""
    candidates: Dict[str, Dict[str, Any]] = {}
    polysemy_alerts: List[Dict[str, Any]] = []
    full_text = "\n".join(u["source_text"] for u in units)

    def add_cand(source: str, target: str, acronym: str, locator: str, method: str, note: str = "") -> None:
        key = source.strip().lower()
        if not key or len(source.strip()) < 2:
            return
        if key not in candidates:
            candidates[key] = {
                "source": source.strip(),
                "suggested_target": target.strip(),
                "acronym": acronym.strip(),
                "first_locator": locator,
                "extraction_method": method,
                "occurrences": 1,
                "notes": note,
            }
        else:
            candidates[key]["occurrences"] += 1
            if target and not candidates[key]["suggested_target"]:
                candidates[key]["suggested_target"] = target.strip()
            if acronym and not candidates[key]["acronym"]:
                candidates[key]["acronym"] = acronym.strip()

    for u in units:
        txt = u["source_text"]
        uid = u["unit_id"]

        # Pattern 1: ZH term (English Term, ACRONYM) or ZH term (ACRONYM) or ZH term（English Term）
        for m in re.finditer(r"([\u4e00-\u9fff]{2,14})\s*[（(]\s*([A-Za-z][A-Za-z0-9\-\s]{1,50}?)(?:[,，]\s*([A-Z][A-Z0-9\-]{1,10}))?\s*[)）]", txt):
            zh_term = m.group(1).strip()
            en_or_acr = m.group(2).strip()
            acr = (m.group(3) or "").strip()
            if re.fullmatch(r"[A-Z][A-Z0-9\-]{1,10}", en_or_acr) and not acr:
                add_cand(zh_term, "", en_or_acr, uid, "zh_acronym_pair")
            else:
                add_cand(zh_term, en_or_acr, acr, uid, "zh_bilingual_parenthetical")

        # Pattern 2: English Full Term (ACRONYM)
        for m in re.finditer(r"\b([A-Za-z][A-Za-z\-]+(?:\s+[A-Za-z][A-Za-z\-]+){1,5})\s*\(([A-Z][A-Z0-9\-]{1,10})\)", txt):
            full_en = m.group(1).strip()
            acr = m.group(2).strip()
            # Filter out noise where initials obviously don't relate or common non-acronyms
            if acr not in {"FIG", "TAB", "EQ", "SEC", "PDF", "URL", "DOI"}:
                add_cand(full_en, "", acr, uid, "en_acronym_pair")

        # Pattern 3: Bold/italicized domain terms (**term** or \emph{term})
        for m in re.finditer(r"\*\*([^\*\n]{2,40})\*\*|\\emph\{([^}\n]{2,40})\}", txt):
            term = (m.group(1) or m.group(2) or "").strip()
            if term and not re.match(r"^(?:Fig|Table|图|表|Note|注)", term, re.I):
                add_cand(term, "", "", uid, "emphasized_term")

    # Pattern 4: High-frequency English technical bigrams/trigrams (for en2zh)
    if direction in ("en2zh", "bilingual"):
        stop = {
            "the", "and", "for", "with", "that", "this", "from", "were", "have", "been", "are", "was",
            "into", "than", "also", "such", "more", "most", "using", "based", "these", "those", "which",
            "their", "results", "show", "table", "figure", "section", "paper", "study", "however",
        }
        tokens = re.findall(r"\b[a-z][a-z\-]{2,}\b", full_text.lower())
        bigrams = Counter(
            f"{tokens[i]} {tokens[i+1]}"
            for i in range(len(tokens) - 1)
            if tokens[i] not in stop and tokens[i + 1] not in stop
        )
        for bg, cnt in bigrams.most_common(18):
            if cnt >= 2:
                first_uid = next((u["unit_id"] for u in units if term_in_text(bg, u["source_text"])), "P001")
                add_cand(bg, "", "", first_uid, "frequent_en_phrase", f"Observed {cnt}x in source")

    # Pattern 5: Discipline-sensitive polysemy alerts
    for entry in rubric.get("discipline_polysemy_reference", []):
        en_word = entry.get("en", "")
        if en_word and term_in_text(en_word, full_text):
            first_uid = next((u["unit_id"] for u in units if term_in_text(en_word, u["source_text"])), "P001")
            polysemy_alerts.append({
                "term": en_word,
                "first_locator": first_uid,
                "discipline_options": entry.get("disciplines", {}),
                "marker": "[NEEDS_AUTHOR_CONFIRMATION]",
            })

    cand_list = sorted(candidates.values(), key=lambda x: (-x["occurrences"], x["first_locator"]))
    return cand_list, polysemy_alerts


def _merge_glossary_and_detect_conflicts(
    user_entries: List[Dict[str, Any]],
    auto_candidates: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Merge user glossary + extracted terms and explicitly flag all conflicts."""
    terms_by_key: Dict[str, Dict[str, Any]] = {}
    conflicts: List[Dict[str, Any]] = []
    seq = 1

    # 1. User glossary entries take priority, but internal contradictions are flagged
    for item in user_entries:
        src = item["source"].strip()
        tgt = item["target"].strip()
        key = src.lower()
        if key in terms_by_key:
            existing = terms_by_key[key]
            if existing["target"].lower() != tgt.lower():
                conflicts.append({
                    "type": "USER_GLOSSARY_CONFLICT",
                    "marker": "[GLOSSARY_CONFLICT]",
                    "source": src,
                    "existing_target": existing["target"],
                    "conflicting_target": tgt,
                    "origins": [existing.get("origin", ""), item.get("origin", "")],
                    "resolution": f"Kept first-seen '{existing['target']}' provisionally; author confirmation required.",
                })
                existing["status"] = "conflict"
                existing["conflict_variants"] = sorted(set(existing.get("conflict_variants", []) + [tgt]))
        else:
            terms_by_key[key] = {
                "term_id": f"T{seq:03d}",
                "source": src,
                "target": tgt,
                "source_aliases": [],
                "target_aliases": [],
                "acronym": item.get("acronym", ""),
                "discipline": item.get("discipline", ""),
                "origin": item.get("origin", "user_glossary"),
                "status": "locked",
                "notes": item.get("notes", ""),
            }
            seq += 1

    # 2. Check auto-extracted parenthetical bilingual pairs against user glossary
    for cand in auto_candidates:
        src = cand["source"]
        key = src.lower()
        sugg = cand.get("suggested_target", "")
        if key in terms_by_key:
            existing = terms_by_key[key]
            if sugg and existing["target"].lower() != sugg.lower():
                conflicts.append({
                    "type": "SOURCE_VS_GLOSSARY_CONFLICT",
                    "marker": "[GLOSSARY_CONFLICT]",
                    "source": src,
                    "existing_target": existing["target"],
                    "conflicting_target": sugg,
                    "locator": cand["first_locator"],
                    "resolution": f"User glossary '{existing['target']}' differs from source parenthetical '{sugg}'; confirm before locking.",
                })
            if cand.get("acronym") and not existing.get("acronym"):
                existing["acronym"] = cand["acronym"]
        else:
            terms_by_key[key] = {
                "term_id": f"T{seq:03d}",
                "source": src,
                "target": sugg,
                "source_aliases": [],
                "target_aliases": [],
                "acronym": cand.get("acronym", ""),
                "discipline": "",
                "origin": cand.get("extraction_method", "auto_extracted"),
                "first_locator": cand.get("first_locator", "P001"),
                "occurrences": cand.get("occurrences", 1),
                "status": "draft_needs_lock" if not sugg else "suggested_from_source",
                "notes": cand.get("notes", ""),
            }
            seq += 1

    return list(terms_by_key.values()), conflicts


def _build_chunk_plan(units: List[Dict[str, Any]], max_chars: int = 3500) -> List[Dict[str, Any]]:
    """Group units into budget-safe chunks respecting section boundaries."""
    chunks: List[Dict[str, Any]] = []
    cur_ids: List[str] = []
    cur_chars = 0
    cur_sections: List[str] = []

    for u in units:
        ulen = len(u["source_text"])
        sec = u["section"]
        if cur_ids and (cur_chars + ulen > max_chars):
            chunks.append({
                "chunk_id": f"C{len(chunks) + 1:02d}",
                "unit_ids": cur_ids,
                "unit_count": len(cur_ids),
                "char_count": cur_chars,
                "sections": sorted(set(cur_sections)),
            })
            cur_ids = []
            cur_chars = 0
            cur_sections = []
        cur_ids.append(u["unit_id"])
        cur_chars += ulen
        cur_sections.append(sec)

    if cur_ids:
        chunks.append({
            "chunk_id": f"C{len(chunks) + 1:02d}",
            "unit_ids": cur_ids,
            "unit_count": len(cur_ids),
            "char_count": cur_chars,
            "sections": sorted(set(cur_sections)),
        })
    return chunks


def _extract_source_from_json_manuscript(path: str) -> Tuple[str, List[str]]:
    """Extract readable source prose from a structured JSON manuscript file."""
    text, _enc, warn = read_text_with_fallback(path)
    warns = [warn] if warn else []
    try:
        obj = json.loads(text)
    except Exception as exc:
        return text, warns + [f"Could not parse JSON source {os.path.basename(path)}: {exc}"]

    blocks: List[str] = []
    if isinstance(obj, dict):
        if isinstance(obj.get("title"), str):
            blocks.append(f"# {obj['title'].strip()}")
        if isinstance(obj.get("abstract"), str):
            blocks.append("## Abstract")
            blocks.append(obj["abstract"].strip())
        for key in ("source_text", "manuscript", "content", "text", "body", "draft"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                blocks.append(val.strip())
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        blocks.append(item.strip())
                    elif isinstance(item, dict):
                        heading = item.get("heading") or item.get("section") or item.get("title")
                        body = item.get("text") or item.get("content") or item.get("source")
                        if heading:
                            blocks.append(f"## {heading}")
                        if body:
                            blocks.append(str(body).strip())
        if isinstance(obj.get("sections"), list):
            for sec in obj["sections"]:
                if isinstance(sec, dict):
                    h = sec.get("heading") or sec.get("title")
                    if h:
                        blocks.append(f"## {h}")
                    c = sec.get("content") or sec.get("text")
                    if isinstance(c, str) and c.strip():
                        blocks.append(c.strip())
                    elif isinstance(c, list):
                        blocks.extend(str(p).strip() for p in c if str(p).strip())
        if isinstance(obj.get("paragraphs"), list):
            for p in obj["paragraphs"]:
                if isinstance(p, str) and p.strip():
                    blocks.append(p.strip())
                elif isinstance(p, dict):
                    t = p.get("source_text") or p.get("text") or p.get("source")
                    if t:
                        blocks.append(str(t).strip())
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, str) and item.strip():
                blocks.append(item.strip())
            elif isinstance(item, dict):
                t = item.get("source_text") or item.get("text") or item.get("source")
                if t:
                    blocks.append(str(t).strip())

    return "\n\n".join(blocks), warns


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 1: Bilingual intake, structural indexing & glossary extraction.")
    ap.add_argument("--input-dir", default="/input", help="Directory containing case.json, task.md, source manuscripts, and optional glossaries.")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for index, glossary draft, and case brief.")
    ap.add_argument("--source", action="append", default=[], help="Optional explicit source manuscript path(s) (overrides auto-discovery).")
    ap.add_argument("--glossary", action="append", default=[], help="Optional explicit glossary file path(s).")
    ap.add_argument("--direction", default="auto", choices=["auto", "zh2en", "en2zh", "bilingual"], help="Translation/writing direction.")
    ap.add_argument("--rubric", default=None, help="Path to bilingual_style_rubric.json.")
    ap.add_argument("--chunk-chars", type=int, default=3500, help="Target character budget per translation chunk.")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    rubric = load_rubric(args.rubric)

    warnings: List[str] = []
    case_data: Dict[str, Any] = {}
    task_text = ""

    # 1. Read case.json and task.md
    case_path = os.path.join(args.input_dir, "case.json")
    if os.path.isfile(case_path):
        raw_case, _enc, warn = read_text_with_fallback(case_path)
        if warn:
            warnings.append(f"case.json: {warn}")
        try:
            case_data = json.loads(raw_case)
        except Exception as exc:
            warnings.append(f"Invalid case.json syntax: {exc}")
    else:
        warnings.append(f"No case.json found at {case_path}; using standalone defaults.")

    task_path = os.path.join(args.input_dir, "task.md")
    if os.path.isfile(task_path):
        task_text, _enc, warn = read_text_with_fallback(task_path)
        if warn:
            warnings.append(f"task.md: {warn}")

    case_id = str(case_data.get("case_id") or os.path.basename(os.path.abspath(args.input_dir)) or "unknown_case")
    contract_keys = extract_output_contract_keys(case_data)

    # 2. Discover source files & glossary files under input_dir
    source_files: List[str] = list(args.source)
    glossary_files: List[str] = list(args.glossary)

    if not source_files and os.path.isdir(args.input_dir):
        for root_dir, _dirs, filenames in os.walk(args.input_dir):
            for fn in sorted(filenames):
                full_p = os.path.join(root_dir, fn)
                rel_p = os.path.relpath(full_p, args.input_dir)
                low = fn.lower()
                ext = os.path.splitext(fn)[1].lower()
                if rel_p.replace("\\", "/") in ("case.json", "task.md"):
                    continue
                if _is_glossary_file(fn, ext):
                    if full_p not in glossary_files:
                        glossary_files.append(full_p)
                elif ext in SUPPORTED_MANUSCRIPT_EXTS:
                    source_files.append(full_p)

    # 3. Extract raw structural blocks from all source files (or embedded in case.json)
    all_raw_blocks: List[Dict[str, Any]] = []
    file_inventory: List[Dict[str, Any]] = []
    source_is_tex = False

    for sp in source_files:
        if not os.path.isfile(sp):
            warnings.append(f"[MISSING_IN_SOURCE] Specified source file does not exist: {sp}")
            continue
        ext = os.path.splitext(sp)[1].lower()
        rel_name = os.path.relpath(sp, args.input_dir) if os.path.isdir(args.input_dir) and sp.startswith(os.path.abspath(args.input_dir)) else os.path.basename(sp)
        backend = "text"
        if ext == ".tex":
            source_is_tex = True
        if ext == ".pdf":
            txt, backend, pwarns = extract_pdf_text(sp)
            warnings.extend(f"{rel_name}: {w}" for w in pwarns)
        elif ext == ".docx":
            txt, dwarns = extract_docx_text(sp)
            backend = "stdlib_docx_xml"
            warnings.extend(f"{rel_name}: {w}" for w in dwarns)
        elif ext == ".json":
            txt, jwarns = _extract_source_from_json_manuscript(sp)
            backend = "json_manuscript"
            warnings.extend(f"{rel_name}: {w}" for w in jwarns)
        else:
            txt, enc, ewarn = read_text_with_fallback(sp)
            backend = f"text({enc})"
            if ewarn:
                warnings.append(f"{rel_name}: {ewarn}")
            garble = detect_garble_or_mojibake(txt)
            for g in garble:
                warnings.append(f"{rel_name}: [UNREADABLE] {g}")

        blocks = _segment_document(txt, rel_name, ext)
        all_raw_blocks.extend(blocks)
        file_inventory.append({
            "file": rel_name,
            "ext": ext,
            "backend": backend,
            "char_count": len(txt),
            "block_count": len(blocks),
        })

    # Fallback: embedded manuscript text inside case.json
    if not all_raw_blocks and case_data:
        embedded_txt, _ = _extract_source_from_json_manuscript(case_path) if os.path.isfile(case_path) else ("", [])
        if embedded_txt.strip():
            blocks = _segment_document(embedded_txt, "case.json", ".md")
            all_raw_blocks.extend(blocks)
            file_inventory.append({
                "file": "case.json (embedded)",
                "ext": ".json",
                "backend": "case_json_embedded",
                "char_count": len(embedded_txt),
                "block_count": len(blocks),
            })

    if not all_raw_blocks:
        warnings.append(
            "[MISSING_IN_SOURCE] No readable manuscript paragraphs found under input directory or case.json."
        )

    # 4. Build indexed units P001..PNNN with sentence segmentation & full anchor extraction
    combined_source = "\n\n".join(b["text"] for b in all_raw_blocks)
    lang_profile = detect_lang_profile(combined_source)
    direction, task_mode, dir_warns = _detect_direction_and_mode(
        task_text, case_data, lang_profile["dominant"], args.direction
    )
    warnings.extend(dir_warns)

    units: List[Dict[str, Any]] = []
    current_section = "Front Matter"
    seen_first_heading = False
    source_lang_for_style = "zh" if lang_profile["dominant"] == "zh" else "en"

    for idx, blk in enumerate(all_raw_blocks, start=1):
        uid = f"P{idx:03d}"
        src_text = blk["text"]
        role, new_section = _classify_unit_role(src_text, current_section, not seen_first_heading)
        if role in ("title", "heading"):
            seen_first_heading = True
            current_section = new_section

        sentences_raw = split_sentences(src_text)
        sentences = [{"sentence_id": f"{uid}.S{s_i}", "source_text": s_txt} for s_i, s_txt in enumerate(sentences_raw, start=1)]

        num_info = extract_numeric_and_unit_anchors(src_text, rubric)
        eq_info = extract_equations_and_latex(src_text)
        cite_info = extract_citations(src_text)
        xref_info = extract_crossrefs(src_text)
        epistemic = extract_epistemic_profile(src_text, rubric)
        garble_hits = detect_garble_or_mojibake(src_text)
        style_hits = detect_register_issues(src_text, source_lang_for_style, rubric)

        units.append({
            "unit_id": uid,
            "role": role,
            "section": current_section,
            "source_file": blk["source_file"],
            "line_start": blk["line_start"],
            "line_end": blk["line_end"],
            "page": blk["page"],
            "source_text": src_text,
            "char_count": len(src_text),
            "sentences": sentences,
            "anchors": {
                "numeric": num_info["anchors"],
                "p_values": num_info["p_values"],
                "equations": eq_info["substantive_equations"],
                "all_math_count": len(eq_info["equations"]),
                "latex_balance_errors": eq_info["balance_errors"],
                "citations": cite_info,
                "crossrefs": xref_info,
                "epistemic": epistemic,
                "garble_warnings": garble_hits,
                "source_style_flags": style_hits,
            },
        })

    # 5. Parse user glossaries & extract domain candidates + conflict detection
    user_glossary_entries: List[Dict[str, Any]] = []
    for gp in glossary_files:
        if os.path.isfile(gp):
            entries, gwarns = _parse_user_glossary_file(gp)
            user_glossary_entries.extend(entries)
            warnings.extend(gwarns)

    auto_candidates, polysemy_alerts = _extract_candidate_terms(units, rubric, direction)
    merged_terms, glossary_conflicts = _merge_glossary_and_detect_conflicts(user_glossary_entries, auto_candidates)

    # 6. Build chunk plan & summary statistics
    chunks = _build_chunk_plan(units, max_chars=args.chunk_chars)
    total_chars = sum(u["char_count"] for u in units)
    if total_chars > 30000:
        warnings.append(
            f"Long manuscript detected ({total_chars} chars across {len(chunks)} chunks). "
            "Translate chunk-by-chunk and run Stage-2 early checkpointing to stay safely within Harbor's 64-request / 900s budget."
        )

    role_counts = Counter(u["role"] for u in units)
    total_numbers = sum(len(u["anchors"]["numeric"]) for u in units)
    total_equations = sum(len(u["anchors"]["equations"]) for u in units)
    total_citations = sum(
        len(u["anchors"]["citations"]["latex_keys"])
        + len(u["anchors"]["citations"]["numeric_ids"])
        + len(u["anchors"]["citations"]["author_years"])
        for u in units
    )

    index_payload = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "direction": direction,
        "task_mode": task_mode,
        "source_is_tex": source_is_tex,
        "source_language_profile": lang_profile,
        "unit_count": len(units),
        "total_chars": total_chars,
        "role_counts": dict(role_counts),
        "anchor_totals": {
            "numeric_anchors": total_numbers,
            "substantive_equations": total_equations,
            "citation_anchors": total_citations,
            "crossref_anchors": sum(len(u["anchors"]["crossrefs"]) for u in units),
        },
        "units": units,
    }

    glossary_payload = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "direction": direction,
        "user_glossary_files": [os.path.basename(g) for g in glossary_files],
        "locked_count": sum(1 for t in merged_terms if t["status"] == "locked"),
        "draft_count": sum(1 for t in merged_terms if t["status"] != "locked"),
        "conflict_count": len(glossary_conflicts),
        "conflicts": glossary_conflicts,
        "polysemy_alerts": polysemy_alerts,
        "terms": merged_terms,
    }

    case_brief = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "direction": direction,
        "task_mode": task_mode,
        "source_is_tex": source_is_tex,
        "source_language_profile": lang_profile,
        "output_contract_keys": contract_keys,
        "has_task_md": bool(task_text.strip()),
        "task_excerpt": task_text.strip()[:1200],
        "source_files": file_inventory,
        "glossary_files": [os.path.basename(g) for g in glossary_files],
        "unit_count": len(units),
        "total_chars": total_chars,
        "chunk_count": len(chunks),
        "chunks": chunks,
        "glossary_conflict_count": len(glossary_conflicts),
        "polysemy_alert_count": len(polysemy_alerts),
        "warnings": warnings,
    }

    template_payload = {
        "case_id": case_id,
        "direction": direction,
        "status": "draft_template",
        "units": [
            {
                "unit_id": u["unit_id"],
                "role": u["role"],
                "section": u["section"],
                "alignment_type": "1:1",
                "target_text": "",
                "adaptations": [],
                "uncertainty": [],
            }
            for u in units
        ],
    }

    write_json(os.path.join(args.work_dir, "bilingual_index.json"), index_payload)
    write_json(os.path.join(args.work_dir, "glossary_draft.json"), glossary_payload)
    write_json(os.path.join(args.work_dir, "case_brief.json"), case_brief)
    write_json(os.path.join(args.work_dir, "translations_template.json"), template_payload)

    print(
        f"[INTAKE OK] case_id={case_id} direction={direction} mode={task_mode} "
        f"units={len(units)} chars={total_chars} chunks={len(chunks)} "
        f"terms={len(merged_terms)} conflicts={len(glossary_conflicts)} warnings={len(warnings)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
