#!/usr/bin/env python3
"""Script 3: Independent strict grounding, anti-fabrication, and Harbor contract verifier.

Audits the assembled multi-chapter manuscript (single file or chapter directory),
optional global_glossaries_and_tables.md, and /app/output/result.json against
thesis_index.json, cross_chapter_audit.json, and /input/case.json.

Verifies:
  1. Harbor result.json validity, verbatim case_id, and all output_contract fields.
  2. Source locator validity (files and line/page bounds exist in thesis_index.json).
  3. Quantitative number & experiment grounding against /input/ corpus.
  4. Citation & reference grounding (anti-fabrication + dangling inline citation check).
  5. Honest uncertainty tagging & synchronization between manuscript and result.json.
  6. Cross-chapter audit blocking error escalation & glossary presence.

Python 3.8+ stdlib only.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

MANUSCRIPT_EXTS = {".md", ".markdown", ".tex", ".latex", ".txt", ".rst"}
ALLOWED_STATUSES = {"completed", "partial", "partial_checkpoint", "blocked", "failed"}

HONESTY_TAG_RE = re.compile(
    r"\[(MISSING_IN_SOURCE(?::[^\]]+)?|TO_BE_CONFIRMED_BY_AUTHOR|"
    r"CONFLICT_IN_SOURCE(?::[^\]]+)?|UNREADABLE_SOURCE(?::[^\]]+)?|"
    r"UNVERIFIED_CITATION(?::[^\]]+)?|ILLUSTRATIVE(?::[^\]]+)?|"
    r"COMPUTED_FROM_SOURCE(?::[^\]]+)?)\]"
)

UNSTRUCTURED_PLACEHOLDER_RE = re.compile(
    r"(?:\b(?:TODO|TBD|FIXME|XXX)\b|Lorem\s+ipsum|\[insert\s+[^\]]+\]|\[待补充\]|\[此处插入[^\]]*\])",
    re.I,
)

DELTA_CUE_RE = re.compile(
    r"(?:[+\-±]\s*\d|improv|gain|higher|lower|reduc|increas|decreas|margin|delta|drop|"
    r"提升|提高|降低|减少|增加|优于|高出|相差|差值|净增)",
    re.I,
)

UNIT_PATTERN = r"(%|ms|s|Hz|kHz|MHz|GHz|dB|GB|MB|KB|TB|nm|um|mm|cm|m|km|kg|g|W|mW|V|A|K|°C|x|×|倍|万|亿|params|M|B)"


def natural_sort_key(text: str) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def collect_manuscript_files(paths: List[str]) -> List[Tuple[str, Path]]:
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


def extract_output_contract_fields(case_data: Dict[str, Any]) -> List[str]:
    oc = case_data.get("output_contract")
    fields: List[str] = []
    if isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and item.get("name"):
                fields.append(str(item["name"]))
    elif isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            fields.extend(str(x) for x in oc["required_fields"])
        if isinstance(oc.get("required"), list):
            fields.extend(str(x) for x in oc["required"])
        if isinstance(oc.get("fields"), dict):
            fields.extend(str(k) for k in oc["fields"].keys())
        elif isinstance(oc.get("fields"), list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    fields.append(str(item["name"]))
        if not fields and isinstance(oc.get("properties"), dict):
            fields.extend(str(k) for k in oc["properties"].keys())
        if not fields:
            meta_keys = {"type", "description", "format", "version", "notes", "schema"}
            fields.extend(str(k) for k in oc.keys() if k not in meta_keys)
    seen: Set[str] = set()
    ordered: List[str] = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return ordered


def build_source_pools(thesis_index: Dict[str, Any]) -> Dict[str, Any]:
    """Build deterministic verification pools from thesis_index.json."""
    source_numbers: Set[float] = set()
    source_files: Dict[str, Dict[str, Any]] = {}
    bib_keys: Set[str] = set()
    bib_records: List[Dict[str, Any]] = []
    bib_text_blob_parts: List[str] = []

    for rec in thesis_index.get("files", []):
        rel = rec.get("relpath", "")
        source_files[rel] = {
            "line_count": rec.get("metrics", {}).get("line_count", 0),
            "page_count": rec.get("page_count_extracted", 0),
            "role": rec.get("role", ""),
        }
        parsed = rec.get("parsed", {})
        for n in parsed.get("numbers", []):
            val = n.get("value")
            if isinstance(val, (int, float)):
                fv = float(val)
                source_numbers.add(fv)
                # Allow equivalent proportion <-> percent forms
                if n.get("unit") == "%" or (1.0 < fv <= 100.0):
                    source_numbers.add(round(fv / 100.0, 6))
                if 0.0 < fv < 1.0:
                    source_numbers.add(round(fv * 100.0, 4))
        for ci in parsed.get("citations_inline", []):
            ck = str(ci.get("key", "")).strip()
            if ck:
                bib_keys.add(ck.lower())
                bib_text_blob_parts.append(ck.lower())
        for rl in parsed.get("references_listed", []):
            raw = str(rl.get("raw", "")).strip()
            if raw:
                bib_text_blob_parts.append(raw.lower())
        for sym in parsed.get("symbols", []):
            bib_text_blob_parts.append(str(sym.get("definition", "")).lower())

    for b in thesis_index.get("bibliography", []):
        key = str(b.get("key", "")).strip()
        if key:
            bib_keys.add(key.lower())
        bib_records.append(b)
        combined = " ".join(
            str(b.get(k, "")) for k in ("key", "author", "title", "year", "venue", "doi")
        ).lower()
        bib_text_blob_parts.append(combined)

    # Precompute pairwise deltas for modest-sized numeric pools (capped for speed)
    num_list = sorted(source_numbers)
    source_deltas: Set[float] = set()
    if len(num_list) <= 400:
        for i in range(len(num_list)):
            for j in range(i + 1, len(num_list)):
                d = abs(num_list[j] - num_list[i])
                source_deltas.add(round(d, 4))

    return {
        "source_numbers": num_list,
        "source_deltas": source_deltas,
        "source_files": source_files,
        "bib_keys": bib_keys,
        "bib_records": bib_records,
        "bib_text_blob": "\n".join(bib_text_blob_parts),
    }


def is_number_grounded(val: float, line: str, pools: Dict[str, Any]) -> bool:
    for sv in pools["source_numbers"]:
        tol = max(1e-4, abs(sv) * 1e-4)
        if abs(val - sv) <= tol:
            return True
    # Allow explicit comparative delta derived from two source values (e.g. "+5.1%" improvement)
    if DELTA_CUE_RE.search(line):
        for dv in pools["source_deltas"]:
            if abs(abs(val) - dv) <= 0.055:
                return True
    return False


def strip_non_empirical_spans(line: str) -> str:
    """Remove structural references (Section 2.1, Fig. 3.2, [1, 2], years in citations, LaTeX tags)."""
    s = line
    # Remove citations [1], [2, 3], [1-4], \cite{...}, (Author et al., 2023)
    s = re.sub(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", " ", s)
    s = re.sub(r"\\cite[pt]?\{[^}]+\}", " ", s)
    s = re.sub(r"[\(（][A-Z][A-Za-z\-&\s.,]+(?:19|20)\d{2}[a-z]?[\)）]", " ", s)
    # Remove structural references & tags
    s = re.sub(r"(?:Chapter|Ch\.?|Section|Sec\.?|Figure|Fig\.?|Table|Tab\.?|Equation|Eq\.?)\s*\(?(\d+(?:[.\-]\d+)*)\)?", " ", s, flags=re.I)
    s = re.sub(r"(?:第|图|表|式|公式)\s*[\(（]?\s*\d+(?:[.\-]\d+)*\s*[\)）]?\s*(?:章|节)?", " ", s)
    s = re.sub(r"\\(?:tag|label|ref|eqref)\{[^}]+\}", " ", s)
    s = re.sub(r"[\(（]\d+[.\-]\d+[\)）]\s*$", " ", s)
    # Remove markdown list prefixes
    s = re.sub(r"^\s*(?:\(?\d+[\)\.、]\s+)", " ", s)
    # Remove URLs / DOIs / file paths
    s = re.sub(r"https?://\S+|10\.\d{4,9}/\S+", " ", s)
    # Remove metric identifiers like F1, L1, L2, Top-1, Top-5, BLEU-4, ResNet-50, BERT-base, GPT-4
    s = re.sub(r"\b(?:F1|L1|L2|Top-\d+|BLEU-\d+|ROUGE-\d+|ROUGE-L|ResNet-\d+|VGG-\d+|GPT-\d+(?:\.\d+)?|Qwen\d+(?:\.\d+)?|Llama-\d+)\b", " ", s, flags=re.I)
    return s


def verify_manuscript_grounding(
    ms_files: List[Tuple[str, Path]],
    pools: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    ms_ref_ids: Set[str] = set()
    ms_ref_entries: List[Dict[str, Any]] = []
    inline_cites: List[Dict[str, Any]] = []
    honesty_markers: List[Dict[str, Any]] = []
    ungrounded_numbers: List[Dict[str, Any]] = []
    checked_numbers_count = 0
    grounded_numbers_count = 0
    has_references_section = False

    # Pass 1: collect manuscript reference list, inline citations, honesty tags, numbers
    for rel, fpath in ms_files:
        text = fpath.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        lines = text.splitlines()
        in_refs = False
        in_code = False
        in_results_zone = False

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            loc = f"{rel}:L{idx}"

            if stripped.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue

            # Headings
            m_h = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", stripped) or re.match(r"^\\(?:chapter|section|subsection)\*?\{(.+?)\}", stripped)
            if m_h:
                htitle = m_h.group(2) if len(m_h.groups()) >= 2 else m_h.group(1)
                hl = htitle.lower()
                in_refs = any(k in hl for k in ("reference", "bibliography", "参考文献"))
                if in_refs:
                    has_references_section = True
                if any(k in hl for k in ("experiment", "result", "evaluation", "ablation", "实验", "结果", "消融", "评估")):
                    in_results_zone = True
                elif any(k in hl for k in ("introduction", "related work", "method", "conclusion", "绪论", "相关工作", "方法", "结论", "参考文献", "reference")):
                    in_results_zone = False
                continue

            # Honesty tags & sloppy placeholders
            line_has_honesty_tag = False
            for hm in HONESTY_TAG_RE.finditer(line):
                line_has_honesty_tag = True
                honesty_markers.append({"marker": hm.group(0), "locator": loc})

            if UNSTRUCTURED_PLACEHOLDER_RE.search(line) and not line_has_honesty_tag:
                errors.append({
                    "severity": "error",
                    "code": "UNSTRUCTURED_PLACEHOLDER",
                    "message": f"Unstructured placeholder found at {loc}: '{stripped[:100]}'. Replace with verified content or formal tag like [MISSING_IN_SOURCE:<field>].",
                    "locator": loc,
                })

            # Manuscript reference list entries
            if in_refs and stripped:
                rm = re.match(r"^\[(\d+)\]\s*(.+)$", stripped)
                bm = re.match(r"^\\bibitem\{([^}]+)\}\s*(.+)$", stripped)
                if rm:
                    ms_ref_ids.add(rm.group(1))
                    ms_ref_entries.append({"id": rm.group(1), "raw": rm.group(2).strip(), "locator": loc, "honest": line_has_honesty_tag})
                elif bm:
                    ms_ref_ids.add(bm.group(1))
                    ms_ref_entries.append({"id": bm.group(1), "raw": bm.group(2).strip(), "locator": loc, "honest": line_has_honesty_tag})
                elif re.match(r"^[-*]\s+(.+\b(?:19|20)\d{2}\b.*)$", stripped):
                    body = re.sub(r"^[-*]\s+", "", stripped)
                    ms_ref_entries.append({"id": None, "raw": body, "locator": loc, "honest": line_has_honesty_tag})
                continue

            # Inline citations
            for cm in re.finditer(r"\\cite[pt]?\{([^}]+)\}", line):
                for ck in [k.strip() for k in cm.group(1).split(",") if k.strip()]:
                    inline_cites.append({"style": "bibtex", "key": ck, "locator": loc, "honest": line_has_honesty_tag})
            for cm in re.finditer(r"\[(\d+(?:\s*[-–,]\s*\d+)*)\]", line):
                raw_nums = cm.group(1)
                for part in re.split(r"\s*,\s*", raw_nums):
                    if "-" in part or "–" in part:
                        rng = re.split(r"[-–]", part)
                        if len(rng) == 2 and rng[0].strip().isdigit() and rng[1].strip().isdigit():
                            for k in range(int(rng[0].strip()), int(rng[1].strip()) + 1):
                                inline_cites.append({"style": "numeric", "key": str(k), "locator": loc, "honest": line_has_honesty_tag})
                    elif part.strip().isdigit():
                        inline_cites.append({"style": "numeric", "key": part.strip(), "locator": loc, "honest": line_has_honesty_tag})
            for cm in re.finditer(
                r"[\(（]([A-Z][A-Za-z\-]+(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z\-]+|and\s+[A-Z][A-Za-z\-]+))?,\s*(?:19|20)\d{2}[a-z]?)[\)）]",
                line
            ):
                inline_cites.append({"style": "author_year", "key": cm.group(1).strip(), "locator": loc, "honest": line_has_honesty_tag})
            for cm in re.finditer(
                r"\b([A-Z][A-Za-z\-]+(?:\s+et\s+al\.|\s+and\s+[A-Z][A-Za-z\-]+))\s*[\(（]((?:19|20)\d{2}[a-z]?)[\)）]",
                line
            ):
                inline_cites.append({"style": "author_year", "key": f"{cm.group(1)}, {cm.group(2)}", "locator": loc, "honest": line_has_honesty_tag})

            # Empirical numbers grounding check
            if line_has_honesty_tag:
                continue
            cleaned = strip_non_empirical_spans(line)
            line_ungrounded: List[str] = []
            for nm in re.finditer(rf"(?<![A-Za-z0-9_.])([+-]?\d+(?:,\d{{3}})*(?:\.\d+)?)\s*{UNIT_PATTERN}?(?![A-Za-z0-9_])", cleaned):
                raw_num = nm.group(1).replace(",", "")
                unit = (nm.group(2) or "").strip()
                try:
                    val = float(raw_num)
                except ValueError:
                    continue
                is_decimal = "." in raw_num
                # Skip plain years and small unitless prose counts (e.g. 1..12) unless inside a table or N=...
                is_table_row = stripped.startswith("|") and stripped.endswith("|")
                preceded_by_eq = bool(re.search(r"(?:=|≈|<|>|≤|≥)\s*$", cleaned[:nm.start()]))
                if not unit and not is_decimal:
                    if 1950 <= val <= 2035:
                        continue
                    if abs(val) <= 12 and not is_table_row and not preceded_by_eq:
                        continue
                checked_numbers_count += 1
                if is_number_grounded(val, line, pools):
                    grounded_numbers_count += 1
                else:
                    raw_disp = nm.group(1) + (unit if unit == "%" else (f" {unit}" if unit else ""))
                    line_ungrounded.append(raw_disp)
                    ungrounded_numbers.append({"raw": raw_disp, "value": val, "locator": loc, "context": stripped[:120]})

            if line_ungrounded:
                code = "FABRICATED_EXPERIMENT_OR_METRIC" if (in_results_zone and len(line_ungrounded) >= 2) else "UNGROUNDED_NUMBER"
                errors.append({
                    "severity": "error",
                    "code": code,
                    "message": (
                        f"Ungrounded quantitative value(s) {line_ungrounded} at {loc} not traced to /input/ source corpus: "
                        f"'{stripped[:110]}'"
                    ),
                    "locator": loc,
                    "values": line_ungrounded,
                })

    # Pass 2: Citation & reference verification against source corpus
    bib_blob = pools["bib_text_blob"]
    bib_keys = pools["bib_keys"]
    bib_records = pools["bib_records"]

    def author_year_in_source(cite_str: str) -> bool:
        ym = re.search(r"(19|20)\d{2}", cite_str)
        sm = re.match(r"([A-Za-z\-]+)", cite_str.strip())
        if not ym or not sm:
            return True
        year = ym.group(0)
        surname = sm.group(1).lower()
        for b in bib_records:
            b_all = f"{b.get('key', '')} {b.get('author', '')} {b.get('title', '')} {b.get('year', '')}".lower()
            if surname in b_all and year in b_all:
                return True
        # Also check bib_blob line-by-line
        for bl in bib_blob.splitlines():
            if surname in bl and year in bl:
                return True
        return False

    for ci in inline_cites:
        if ci["honest"]:
            continue
        style, key, loc = ci["style"], ci["key"], ci["locator"]
        if style == "bibtex":
            if key.lower() not in bib_keys:
                errors.append({
                    "severity": "error",
                    "code": "FABRICATED_CITATION",
                    "message": f"Inline BibTeX citation '\\cite{{{key}}}' at {loc} does not exist in /input/ bibliography.",
                    "locator": loc,
                })
        elif style == "numeric":
            if has_references_section and key not in ms_ref_ids:
                errors.append({
                    "severity": "error",
                    "code": "DANGLING_CITATION",
                    "message": f"Inline numeric citation '[{key}]' at {loc} has no matching entry in manuscript References section.",
                    "locator": loc,
                })
        elif style == "author_year":
            if not author_year_in_source(key):
                errors.append({
                    "severity": "error",
                    "code": "FABRICATED_CITATION",
                    "message": f"Inline author-year citation '({key})' at {loc} cannot be traced to any reference in /input/.",
                    "locator": loc,
                })

    # Verify each entry in manuscript's References section traces back to /input/
    for entry in ms_ref_entries:
        if entry["honest"]:
            continue
        raw = entry["raw"]
        loc = entry["locator"]
        raw_low = raw.lower()
        # Check DOI match first
        doi_m = re.search(r"10\.\d{4,9}/[^\s,;]+", raw_low)
        matched = False
        if doi_m and doi_m.group(0).rstrip(".") in bib_blob:
            matched = True
        if not matched:
            ym = re.search(r"\b((?:19|20)\d{2})\b", raw)
            year = ym.group(1) if ym else ""
            # Extract distinctive Latin words (>=4 chars) or Chinese author/title phrases
            tokens = [
                w for w in re.findall(r"[a-z]{4,}", raw_low)
                if w not in ("proc", "conf", "ieee", "trans", "journal", "international", "conference", "proceedings", "pages", "press", "springer", "elsevier", "arxiv", "preprint", "with", "from", "using", "based", "analysis", "study", "model")
            ]
            cjk_tokens = re.findall(r"[\u4e00-\u9fff]{2,6}", raw)
            for b in bib_records:
                b_str = f"{b.get('key', '')} {b.get('author', '')} {b.get('title', '')} {b.get('year', '')} {b.get('doi', '')}".lower()
                if year and year not in b_str:
                    continue
                latin_hits = sum(1 for t in set(tokens) if t in b_str)
                cjk_hits = sum(1 for t in set(cjk_tokens) if t in b_str)
                if latin_hits >= 2 or cjk_hits >= 2 or (latin_hits >= 1 and year and len(tokens) <= 2):
                    matched = True
                    break
            if not matched:
                for bl in bib_blob.splitlines():
                    if year and year not in bl:
                        continue
                    latin_hits = sum(1 for t in set(tokens) if t in bl)
                    cjk_hits = sum(1 for t in set(cjk_tokens) if t in bl)
                    if latin_hits >= 2 or cjk_hits >= 2:
                        matched = True
                        break
        if not matched:
            errors.append({
                "severity": "error",
                "code": "FABRICATED_CITATION",
                "message": f"Reference entry at {loc} cannot be traced to /input/ sources: '{raw[:110]}'",
                "locator": loc,
            })

    stats = {
        "checked_numbers": checked_numbers_count,
        "grounded_numbers": grounded_numbers_count,
        "ungrounded_numbers": len(ungrounded_numbers),
        "inline_citations": len(inline_cites),
        "manuscript_references": len(ms_ref_entries),
        "honesty_markers_found": honesty_markers,
    }
    return errors + warnings, stats


def verify_result_json(
    result_path: Path,
    case_data: Dict[str, Any],
    pools: Dict[str, Any],
    manuscript_honesty_markers: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    findings: List[Dict[str, Any]] = []
    if not result_path.is_file():
        findings.append({
            "severity": "error",
            "code": "MISSING_RESULT_JSON",
            "message": f"Required result.json does not exist: {result_path}",
        })
        return findings, None

    try:
        res = json.loads(result_path.read_text(encoding="utf-8"))
    except Exception as exc:
        findings.append({
            "severity": "error",
            "code": "INVALID_RESULT_JSON",
            "message": f"result.json is not valid JSON: {exc}",
        })
        return findings, None

    if not isinstance(res, dict):
        findings.append({
            "severity": "error",
            "code": "INVALID_RESULT_JSON",
            "message": "result.json top-level value must be a JSON object.",
        })
        return findings, None

    # 1. Exact case_id verification
    expected_cid = case_data.get("case_id")
    actual_cid = res.get("case_id")
    if expected_cid is not None and actual_cid != expected_cid:
        findings.append({
            "severity": "error",
            "code": "CASE_ID_MISMATCH",
            "message": f"result.json case_id={actual_cid!r} does not match case.json case_id={expected_cid!r}.",
        })

    # 2. All output_contract required fields
    req_fields = extract_output_contract_fields(case_data)
    for field in req_fields:
        if field not in res:
            findings.append({
                "severity": "error",
                "code": "MISSING_CONTRACT_FIELD",
                "message": f"Required output_contract field '{field}' is missing from result.json.",
            })
        else:
            val = res[field]
            if val is None or val == "":
                findings.append({
                    "severity": "error",
                    "code": "EMPTY_CONTRACT_FIELD",
                    "message": f"Required output_contract field '{field}' is empty in result.json.",
                })
            elif isinstance(val, str) and val.startswith("[PARTIAL_CHECKPOINT_PENDING:"):
                findings.append({
                    "severity": "error",
                    "code": "UNFINISHED_CONTRACT_FIELD",
                    "message": f"Output contract field '{field}' still holds checkpoint placeholder '{val}'.",
                })

    # 3. Honesty & provenance fields
    status = res.get("status")
    if status not in ALLOWED_STATUSES:
        findings.append({
            "severity": "error",
            "code": "INVALID_STATUS",
            "message": f"result.json status={status!r} must be one of {sorted(ALLOWED_STATUSES)}.",
        })
    for req_meta in ("sources", "uncertainty", "change_records"):
        if req_meta not in res:
            findings.append({
                "severity": "error",
                "code": "MISSING_PROVENANCE_FIELD",
                "message": f"Harbor contract provenance field '{req_meta}' is missing from result.json.",
            })

    # 4. Verify uncertainty synchronization with manuscript honesty markers
    unc_blob = json.dumps(res.get("uncertainty", []), ensure_ascii=False).lower()
    seen_markers: Set[str] = set()
    for hm in manuscript_honesty_markers:
        mk = hm["marker"]
        if mk in seen_markers:
            continue
        seen_markers.add(mk)
        # Check either exact marker or core payload after colon
        core = mk.strip("[]").lower()
        field_part = core.split(":", 1)[1].strip() if ":" in core else core
        if core not in unc_blob and field_part not in unc_blob:
            findings.append({
                "severity": "error",
                "code": "UNDISCLOSED_UNCERTAINTY_MARKER",
                "message": f"Manuscript honesty marker '{mk}' ({hm['locator']}) is NOT disclosed in result.json['uncertainty'].",
                "locator": hm["locator"],
            })

    # 5. Verify source locators in result.json["sources"] trace to real files in thesis_index.json
    src_files = pools["source_files"]
    src_basenames = {os.path.basename(k): k for k in src_files.keys()}
    sources_val = res.get("sources", [])
    if isinstance(sources_val, list):
        for s_idx, item in enumerate(sources_val):
            loc_str = ""
            if isinstance(item, str):
                loc_str = item
            elif isinstance(item, dict):
                loc_str = str(item.get("locator") or item.get("source") or item.get("file") or "")
            if not loc_str or loc_str.startswith("["):
                continue
            m_loc = re.match(r"^([^:]+?)(?::(?:L(\d+)(?:-L?(\d+))?|p(\d+)(?:-p?(\d+))?))?$", loc_str.strip())
            if not m_loc:
                continue
            fpath_ref = m_loc.group(1).replace("\\", "/").lstrip("./")
            resolved_key = fpath_ref if fpath_ref in src_files else src_basenames.get(os.path.basename(fpath_ref))
            if not resolved_key:
                findings.append({
                    "severity": "error",
                    "code": "INVALID_SOURCE_LOCATOR",
                    "message": f"result.json sources[{s_idx}] references unknown file '{fpath_ref}' not present in /input/.",
                })
                continue
            meta = src_files[resolved_key]
            if m_loc.group(2) and meta["line_count"] > 0:
                l_start = int(m_loc.group(2))
                l_end = int(m_loc.group(3) or l_start)
                if l_start < 1 or l_end > meta["line_count"]:
                    findings.append({
                        "severity": "error",
                        "code": "INVALID_SOURCE_LOCATOR",
                        "message": f"result.json sources[{s_idx}] line range L{l_start}-L{l_end} exceeds '{resolved_key}' ({meta['line_count']} lines).",
                    })
            if m_loc.group(4) and meta["page_count"] > 0:
                p_start = int(m_loc.group(4))
                p_end = int(m_loc.group(5) or p_start)
                if p_start < 1 or p_end > meta["page_count"]:
                    findings.append({
                        "severity": "error",
                        "code": "INVALID_SOURCE_LOCATOR",
                        "message": f"result.json sources[{s_idx}] page range p{p_start}-p{p_end} exceeds '{resolved_key}' ({meta['page_count']} pages).",
                    })

    return findings, res


def main() -> int:
    ap = argparse.ArgumentParser(description="Script 3: Independent strict thesis grounding & Harbor contract verifier.")
    ap.add_argument("--manuscript", required=True, nargs="+", help="Assembled manuscript file(s) or chapter directory")
    ap.add_argument("--result-json", required=True, help="Path to /app/output/result.json")
    ap.add_argument("--index", required=True, help="Path to /app/work/thesis_index.json")
    ap.add_argument("--case-json", required=True, help="Path to /input/case.json")
    ap.add_argument("--audit-json", default=None, help="Optional path to /app/work/cross_chapter_audit.json")
    ap.add_argument("--glossary", default=None, help="Optional path to /app/output/global_glossaries_and_tables.md")
    ap.add_argument("--report-out", default=None, help="Optional output path for grounding verification JSON report")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 if any blocking error is found")
    ap.add_argument("--quiet", action="store_true", help="Suppress verbose stdout summary")
    args = ap.parse_args()

    ms_files = collect_manuscript_files(args.manuscript)
    if not ms_files:
        print(f"[ERROR] No manuscript files found in: {args.manuscript}", file=sys.stderr)
        return 2

    index_path = Path(args.index)
    case_path = Path(args.case_json)
    if not index_path.is_file():
        print(f"[ERROR] thesis_index.json not found: {index_path}", file=sys.stderr)
        return 2
    if not case_path.is_file():
        print(f"[ERROR] case.json not found: {case_path}", file=sys.stderr)
        return 2

    thesis_index = json.loads(index_path.read_text(encoding="utf-8"))
    case_data = json.loads(case_path.read_text(encoding="utf-8"))
    pools = build_source_pools(thesis_index)

    all_findings: List[Dict[str, Any]] = []

    # 1. Manuscript grounding & citation checks
    ms_findings, ms_stats = verify_manuscript_grounding(ms_files, pools)
    all_findings.extend(ms_findings)

    # 2. result.json & Harbor contract checks
    res_findings, res_obj = verify_result_json(
        Path(args.result_json),
        case_data=case_data,
        pools=pools,
        manuscript_honesty_markers=ms_stats["honesty_markers_found"],
    )
    all_findings.extend(res_findings)

    # 3. Escalate blocking errors from cross_chapter_audit.json
    audit_errors_escalated = 0
    if args.audit_json:
        audit_p = Path(args.audit_json)
        if not audit_p.is_file():
            all_findings.append({
                "severity": "error",
                "code": "MISSING_AUDIT_JSON",
                "message": f"Specified cross_chapter_audit.json does not exist: {audit_p}",
            })
        else:
            audit_data = json.loads(audit_p.read_text(encoding="utf-8"))
            for af in audit_data.get("findings", []):
                if af.get("severity") == "error":
                    audit_errors_escalated += 1
                    all_findings.append({
                        "severity": "error",
                        "code": f"AUDIT_{af.get('code', 'ERROR')}",
                        "message": af.get("message", "Blocking cross-chapter audit error."),
                        "locators": af.get("locators", []),
                    })

    # 4. Glossary check if specified
    if args.glossary:
        gl_p = Path(args.glossary)
        if not gl_p.is_file() or gl_p.stat().st_size < 40:
            all_findings.append({
                "severity": "error",
                "code": "MISSING_OR_EMPTY_GLOSSARY",
                "message": f"Global glossary file is missing or empty: {gl_p}",
            })

    # 5. Dishonest status check (claiming completed while blocking errors remain)
    blocking_errors = [f for f in all_findings if f["severity"] == "error"]
    if res_obj and res_obj.get("status") == "completed" and blocking_errors:
        all_findings.append({
            "severity": "error",
            "code": "DISHONEST_STATUS",
            "message": f"result.json claims status='completed' despite {len(blocking_errors)} unresolved blocking error(s).",
        })
        blocking_errors = [f for f in all_findings if f["severity"] == "error"]

    warn_findings = [f for f in all_findings if f["severity"] == "warning"]
    passed = len(blocking_errors) == 0

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": passed,
        "strict_mode": args.strict,
        "case_id": case_data.get("case_id"),
        "summary": {
            "blocking_error_count": len(blocking_errors),
            "warning_count": len(warn_findings),
            "audit_errors_escalated": audit_errors_escalated,
            "checked_numbers": ms_stats["checked_numbers"],
            "grounded_numbers": ms_stats["grounded_numbers"],
            "ungrounded_numbers": ms_stats["ungrounded_numbers"],
            "inline_citations": ms_stats["inline_citations"],
            "manuscript_references": ms_stats["manuscript_references"],
            "honesty_marker_count": len(ms_stats["honesty_markers_found"]),
        },
        "findings": all_findings,
    }

    if args.report_out:
        rp = Path(args.report_out).resolve()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not args.quiet:
        verdict = "PASS" if passed else "FAIL"
        print(
            f"[VERIFY {verdict}] case_id={case_data.get('case_id')} | "
            f"errors={len(blocking_errors)} warnings={len(warn_findings)} | "
            f"numbers={ms_stats['grounded_numbers']}/{ms_stats['checked_numbers']} grounded | "
            f"cites={ms_stats['inline_citations']} refs={ms_stats['manuscript_references']}"
        )
        for f in blocking_errors[:25]:
            print(f"  [ERROR] {f['code']}: {f['message']}")
        if len(blocking_errors) > 25:
            print(f"  ... ({len(blocking_errors) - 25} more errors)")

    if args.strict and not passed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
