#!/usr/bin/env python3
"""Script 1: Deterministic Multi-Format Intake, Versioned Plan & Resource Contract Extractor.

Reads /input/case.json, /input/task.md, and all actual source files under /input/
(.pdf, .md, .txt, .tex, .json, .yaml/.yml, .csv, .tsv) to build:
  - /app/work/feasibility_index.json (canonical evidence registry with exact locators & SHA-256 hashes)
  - /app/work/case_brief.json        (compact token-efficient summary for the Agent)

Python 3.8+ standard library baseline. Optional accelerators (pymupdf/fitz, pdfplumber,
pypdf, pdftotext, PyYAML) are used opportunistically with graceful fallback.
"""

import argparse
import csv
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple


SUPPORTED_EXTS = {
    ".pdf", ".md", ".markdown", ".txt", ".tex", ".rst",
    ".json", ".yaml", ".yml", ".csv", ".tsv",
}

STATE_SYNONYMS = {
    "available": "available",
    "in_stock": "available",
    "in-stock": "available",
    "ready": "available",
    "on_site": "available",
    "onsite": "available",
    "operational": "available",
    "已具备": "available",
    "现有": "available",
    "可用": "available",
    "库存充足": "available",
    "outsourceable": "outsourceable",
    "outsource": "outsourceable",
    "external": "outsourceable",
    "core_facility": "outsourceable",
    "service_contract": "outsourceable",
    "可外协": "outsourceable",
    "外协": "outsourceable",
    "委外": "outsourceable",
    "needs_procurement": "needs_procurement",
    "procure": "needs_procurement",
    "purchase": "needs_procurement",
    "order": "needs_procurement",
    "to_buy": "needs_procurement",
    "backorder": "needs_procurement",
    "需采购": "needs_procurement",
    "待采购": "needs_procurement",
    "需订购": "needs_procurement",
    "unavailable": "unavailable",
    "not_available": "unavailable",
    "missing": "unavailable",
    "broken": "unavailable",
    "decommissioned": "unavailable",
    "under_repair": "unavailable",
    "out_of_service": "unavailable",
    "overbooked": "unavailable",
    "不具备": "unavailable",
    "不可用": "unavailable",
    "缺货": "unavailable",
    "故障": "unavailable",
    "unspecified": "unspecified",
    "unknown": "unspecified",
    "tbd": "unspecified",
    "未说明": "unspecified",
    "未知": "unspecified",
}

ETHICS_TRIGGERS = [
    ("human_subjects", "IRB / Human Subjects Ethics", [
        r"\bhuman\s+(?:subject|patient|donor|blood|tissue|sample|cohort|trial|participant)s?\b",
        r"\bclinical\s+(?:trial|study|sample|specimen)s?\b",
        r"\binformed\s+consent\b",
        r"\birb\b",
        r"人体样本|临床样本|患者|受试者|知情同意|伦理审查|医学伦理",
    ]),
    ("animal_research", "IACUC / Animal Welfare", [
        r"\b(?:mice|mouse|rat|rats|rabbit|zebrafish|primate|murine|rodent|animal\s+(?:model|experiment|study|protocol))\b",
        r"\biacuc\b",
        r"动物实验|小鼠|大鼠|实验动物|动物伦理",
    ]),
    ("biosafety", "IBC / Biosafety Level (BSL)", [
        r"\bbsl[-\s]?[1234]\b",
        r"\b(?:pathogen|virus|viral|lentivirus|bacteria|recombinant\s+dna|biohazard|infectious|toxin)\b",
        r"生物安全|病原|病毒|慢病毒|重组\s*DNA|二级生物安全|三级生物安全|BSL",
    ]),
    ("hazardous_chemicals", "EHS / Hazardous & Controlled Chemicals", [
        r"\b(?:carcinogen|mutagen|teratogen|radioactive|isotope|explosive|cyanide|hf\b|hydrofluoric|strong\s+acid|controlled\s+substance|msds|sds|flammable|pyrophoric|toxic\s+gas)\b",
        r"危化品|剧毒|易燃易爆|强酸|氢氟酸|放射性|同位素|致癌|管制试剂|化学品安全",
    ]),
    ("personal_data", "Data Privacy / Governance (PIPL / GDPR / HIPAA)", [
        r"\b(?:pii|phi|hipaa|gdpr|pipl|personal\s+data|identifiable\s+patient|genomic\s+privacy|de-?identif)\b",
        r"个人隐私|个人信息|敏感数据|脱敏|人类遗传资源",
    ]),
]

APPROVAL_STATUS_PATTERNS = [
    ("approved_in_source", [
        r"\b(?:approved|cleared|granted|obtained|active\s+protocol)\b(?:\s*(?:id|no\.?|#)\s*[:=]?\s*[A-Za-z0-9_-]+)?",
        r"已获批|已通过(?:审批|审查|伦理)|审批号|批准号",
    ]),
    ("pending", [
        r"\b(?:pending|submitted|under\s+review|in\s+review|awaiting\s+approval)\b",
        r"审批中|待审批|审核中|已提交待批",
    ]),
    ("not_submitted", [
        r"\b(?:not\s+submitted|unsubmitted|not\s+yet\s+filed|no\s+approval|unapproved|missing\s+irb|missing\s+iacuc|not\s+obtained)\b",
        r"未提交|未申请|尚未审批|无伦理批件|未取得",
    ]),
    ("expired", [
        r"\b(?:expired|lapsed|revoked)\b",
        r"已过期|失效",
    ]),
]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_state(val: Any) -> str:
    if val is None:
        return "unspecified"
    s = str(val).strip().lower()
    if s in STATE_SYNONYMS:
        return STATE_SYNONYMS[s]
    for k, canon in STATE_SYNONYMS.items():
        if k in s:
            return canon
    return "unspecified"


def safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "")
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def safe_int(val: Any) -> Optional[int]:
    f = safe_float(val)
    if f is None:
        return None
    return int(round(f))


def detect_garble_ratio(text: str) -> float:
    if not text:
        return 0.0
    bad = 0
    for ch in text:
        cp = ord(ch)
        if ch == "\ufffd" or (0xE000 <= cp <= 0xF8FF):
            bad += 1
    cid_hits = len(re.findall(r"\(cid:\d+\)", text))
    return (bad + cid_hits * 5) / max(len(text), 1)


def extract_pdf_pages(path: str) -> Tuple[List[Dict[str, Any]], str, List[str]]:
    """Extract PDF page-by-page using pymupdf -> pdfplumber -> pypdf -> pdftotext."""
    notes: List[str] = []

    # Backend 1: PyMuPDF (prefer modern `pymupdf` module, fallback to legacy `fitz`)
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(path)
        pages = []
        for idx, page in enumerate(doc, start=1):
            txt = page.get_text("text") or ""
            pages.append({
                "page": idx,
                "text": txt,
                "char_count": len(txt.strip()),
                "garble_ratio": round(detect_garble_ratio(txt), 4),
            })
        doc.close()
        return pages, "pymupdf", notes
    except Exception as e:
        notes.append(f"pymupdf_unavailable_or_failed: {type(e).__name__}")

    # Backend 2: pdfplumber
    try:
        import pdfplumber  # type: ignore
        pages = []
        with pdfplumber.open(path) as pdf:
            for idx, page in enumerate(pdf.pages, start=1):
                txt = page.extract_text() or ""
                pages.append({
                    "page": idx,
                    "text": txt,
                    "char_count": len(txt.strip()),
                    "garble_ratio": round(detect_garble_ratio(txt), 4),
                })
        return pages, "pdfplumber", notes
    except Exception as e:
        notes.append(f"pdfplumber_unavailable_or_failed: {type(e).__name__}")

    # Backend 3: pypdf
    try:
        import pypdf  # type: ignore
        reader = pypdf.PdfReader(path)
        pages = []
        for idx, page in enumerate(reader.pages, start=1):
            txt = page.extract_text() or ""
            pages.append({
                "page": idx,
                "text": txt,
                "char_count": len(txt.strip()),
                "garble_ratio": round(detect_garble_ratio(txt), 4),
            })
        return pages, "pypdf", notes
    except Exception as e:
        notes.append(f"pypdf_unavailable_or_failed: {type(e).__name__}")

    # Backend 4: pdftotext CLI
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            proc = subprocess.run(
                [pdftotext, "-layout", path, "-"],
                capture_output=True, text=True, timeout=60, check=False,
            )
            if proc.returncode == 0:
                raw_pages = proc.stdout.split("\x0c")
                if raw_pages and raw_pages[-1].strip() == "":
                    raw_pages = raw_pages[:-1]
                pages = []
                for idx, txt in enumerate(raw_pages, start=1):
                    pages.append({
                        "page": idx,
                        "text": txt,
                        "char_count": len(txt.strip()),
                        "garble_ratio": round(detect_garble_ratio(txt), 4),
                    })
                return pages, "pdftotext", notes
            notes.append(f"pdftotext_rc={proc.returncode}")
        except Exception as e:
            notes.append(f"pdftotext_failed: {type(e).__name__}")

    notes.append("all_pdf_backends_failed_marked_unreadable")
    return [], "unreadable", notes


def parse_yaml_fallback(text: str) -> Any:
    """Minimal stdlib YAML parser for flat/nested dicts and lists when PyYAML is absent."""
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except Exception:
        pass

    # Fallback: try JSON first (YAML is a superset of JSON)
    try:
        return json.loads(text)
    except Exception:
        pass

    lines = [
        ln.rstrip() for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        return {}

    def parse_scalar(s: str) -> Any:
        s = s.strip()
        if not s:
            return None
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            return s[1:-1]
        if s.lower() in ("true", "yes"):
            return True
        if s.lower() in ("false", "no"):
            return False
        if s.lower() in ("null", "none", "~"):
            return None
        if (s.startswith("[") and s.endswith("]")) or (s.startswith("{") and s.endswith("}")):
            try:
                return json.loads(s.replace("'", '"'))
            except Exception:
                inner = s[1:-1].strip()
                if s.startswith("[") and inner:
                    return [parse_scalar(x) for x in inner.split(",")]
        try:
            if "." in s or "e" in s.lower():
                return float(s)
            return int(s)
        except ValueError:
            return s

    root: Dict[str, Any] = {}
    stack: List[Tuple[int, Any, Optional[str]]] = [(-1, root, None)]

    for raw in lines:
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if stripped.startswith("- "):
            item_text = stripped[2:].strip()
            if isinstance(parent, dict) and stack[-1][2] is not None:
                key_name = stack[-1][2]
                if not isinstance(parent.get(key_name), list):
                    parent[key_name] = []
                target_list = parent[key_name]
            elif isinstance(parent, list):
                target_list = parent
            else:
                continue

            if ":" in item_text and not item_text.startswith("{"):
                k, _, v = item_text.partition(":")
                obj: Dict[str, Any] = {}
                v_clean = v.strip()
                if v_clean:
                    obj[k.strip()] = parse_scalar(v_clean)
                else:
                    obj[k.strip()] = {}
                target_list.append(obj)
                stack.append((indent, obj, k.strip() if not v_clean else None))
            else:
                target_list.append(parse_scalar(item_text))
        elif ":" in stripped:
            k, _, v = stripped.partition(":")
            key = k.strip().strip('"').strip("'")
            v_clean = v.strip()
            if isinstance(parent, dict):
                if v_clean:
                    parent[key] = parse_scalar(v_clean)
                else:
                    parent[key] = {}
                    stack.append((indent, parent[key], None))
                    # Remember key on parent in case next line is a list at same/greater indent
                    stack[-1] = (indent, parent, key)
    return root


def extract_markdown_tables(lines: List[str], rel_path: str) -> List[Dict[str, Any]]:
    tables = []
    i = 0
    n = len(lines)
    while i < n - 1:
        ln = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in ln and re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", nxt):
            headers = [c.strip() for c in ln.strip("|").split("|")]
            rows = []
            start_line = i + 1
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                vals = [c.strip() for c in lines[j].strip("|").split("|")]
                row_dict = {}
                for idx, h in enumerate(headers):
                    row_dict[h] = vals[idx] if idx < len(vals) else ""
                row_dict["_locator"] = f"{rel_path}:L{j + 1}"
                rows.append(row_dict)
                j += 1
            tables.append({
                "headers": headers,
                "rows": rows,
                "line_start": start_line,
                "line_end": j,
                "locator": f"{rel_path}:L{start_line}-L{j}",
            })
            i = j
        else:
            i += 1
    return tables


def classify_document_role(rel_path: str, text: str, structured: Any = None) -> Tuple[str, List[str]]:
    """Classify document role strictly from content (never trusting filename labels alone)."""
    lower = text.lower()
    hits = defaultdict(list)

    role_patterns = {
        "resource_price_booking_contract": [
            "unit_price", "pack_price", "budget_cap", "booking", "hourly_rate", "lead_time",
            "equipment_catalog", "price_contract", "booking_contract", "resource_contract",
            "设备清单", "报价", "单价", "排期", "预约", "货期", "预算上限", "可外协", "需采购",
        ],
        "candidate_plan": [
            "candidate_plan", "plan_v1", "plan_v2", "plan_v3", "version", "protocol",
            "hypothesis", "independent variable", "replicates", "control group", "procedure",
            "实验方案", "候选方案", "方案版本", "对照组", "重复次数", "实验步骤", "参数设置",
        ],
        "ethics_safety_record": [
            "irb", "iacuc", "biosafety", "bsl-2", "bsl-3", "msds", "ethics approval",
            "informed consent", "hazard", "伦理审批", "动物伦理", "生物安全", "危化品",
        ],
        "sop_or_manual": [
            "standard operating procedure", "sop", "instrument manual", "operating limit",
            "calibration", "tolerance", "detection limit", "max_rpm", "max_temp", "操作规程", "设备手册",
        ],
        "scientific_source": [
            "abstract", "introduction", "methods", "results", "discussion", "references",
            "doi:", "arxiv", "et al.", "参考文献", "引言", "方法", "结论",
        ],
    }

    for role, kws in role_patterns.items():
        for kw in kws:
            if kw in lower:
                hits[role].append(kw)

    if isinstance(structured, dict):
        keys_l = {str(k).lower() for k in structured.keys()}
        if keys_l & {"candidate_plans", "plans", "versions"}:
            hits["candidate_plan"].extend(["json_plans_key"] * 3)
        if keys_l & {"equipment", "equipment_catalog", "pricing", "prices", "booking", "resource_contract", "budget_cap"}:
            hits["resource_price_booking_contract"].extend(["json_contract_key"] * 3)
        if keys_l & {"ethics_records", "safety_records", "approvals"}:
            hits["ethics_safety_record"].extend(["json_ethics_key"] * 3)

    if not hits:
        return "general_reference", []

    best_role = max(hits.items(), key=lambda kv: len(kv[1]))[0]
    return best_role, sorted(set(hits[best_role]))[:10]


def extract_sections(lines: List[str], rel_path: str) -> List[Dict[str, Any]]:
    sections = []
    cur_title = "Document Root"
    cur_start = 1
    buf: List[str] = []
    sec_idx = 0

    heading_re = re.compile(
        r"^(?:#{1,6}\s+(.+)|\\(?:sub)*section\*?\{(.+?)\}|(?:Plan|Version|Candidate|方案)\s*[A-Za-z0-9_.-]+\s*[:：].+)$",
        re.IGNORECASE,
    )

    for idx, ln in enumerate(lines, start=1):
        m = heading_re.match(ln.strip())
        if m:
            if buf:
                sections.append({
                    "section_id": f"SEC-{sec_idx:02d}",
                    "title": cur_title,
                    "line_start": cur_start,
                    "line_end": idx - 1,
                    "locator": f"{rel_path}:L{cur_start}-L{idx - 1}",
                    "text": "\n".join(buf),
                })
                sec_idx += 1
            cur_title = (m.group(1) or m.group(2) or ln.strip()).strip()
            cur_start = idx
            buf = [ln]
        else:
            buf.append(ln)

    if buf:
        sections.append({
            "section_id": f"SEC-{sec_idx:02d}",
            "title": cur_title,
            "line_start": cur_start,
            "line_end": len(lines),
            "locator": f"{rel_path}:L{cur_start}-L{len(lines)}",
            "text": "\n".join(buf),
        })
    return sections


def extract_prose_parameters(lines: List[str], rel_path: str, line_offset: int = 0) -> List[Dict[str, Any]]:
    """Extract numeric physical/instrumental parameters from prose with exact line locators."""
    params: List[Dict[str, Any]] = []
    patterns = [
        ("temperature_c", r"(?:temp(?:erature)?|温度|incubat\w*|anneal\w*|bake|heat\w*|cool\w*)[^.\n;]{0,35}?([-+]?\d+(?:\.\d+)?)\s*(?:°\s*C|℃|deg\s*C|C)\b", "C"),
        ("rpm", r"(?:centrifug\w*|spin|agitat\w*|speed|转速)[^.\n;]{0,35}?(\d+(?:,\d{3})*(?:\.\d+)?)\s*rpm\b", "rpm"),
        ("vram_gb", r"(?:vram|gpu\s*memory|显存)[^.\n;]{0,35}?(\d+(?:\.\d+)?)\s*GB\b", "GB"),
        ("walltime_h", r"(?:walltime|wall\s*time|job\s*time|runtime|运行时间)[^.\n;]{0,35}?(\d+(?:\.\d+)?)\s*(?:h|hr|hrs|hours|小时)\b", "hours"),
        ("pressure_bar", r"(?:pressure|压力)[^.\n;]{0,35}?(\d+(?:\.\d+)?)\s*(?:bar|MPa|kPa|psi)\b", "pressure"),
        ("voltage_v", r"(?:voltage|电压)[^.\n;]{0,35}?(\d+(?:\.\d+)?)\s*(?:kV|V|mV)\b", "V"),
        ("concentration", r"(?:conc(?:entration)?|浓度)[^.\n;]{0,35}?(\d+(?:\.\d+)?)\s*(?:nM|uM|µM|mM|M|ng/mL|ug/mL|µg/mL|mg/mL)\b", "conc"),
        ("ph", r"\bpH\s*(?:=|:|of|at|为)?\s*(\d+(?:\.\d+)?)\b", "pH"),
    ]
    tol_re = re.compile(r"(?:±|\+/-|\+-)\s*(\d+(?:\.\d+)?)\s*([%°A-Za-zµ/]+)?")
    tol_basis_re = re.compile(r"\b(sop|manual|iso|astm|literature|ref\.?|citation|calibration|手册|文献|标准)\b", re.IGNORECASE)

    for idx, ln in enumerate(lines, start=1):
        real_line = idx + line_offset
        for pname, pat, unit in patterns:
            for m in re.finditer(pat, ln, re.IGNORECASE):
                val = safe_float(m.group(1))
                if val is None:
                    continue
                # Skip explicit limit phrases ("max temp 80 C", "limit <= 80 C") as operating params
                prefix = ln[max(0, m.start() - 25):m.start() + 15].lower()
                if any(w in prefix for w in ("max ", "maximum", "limit", "cap ", "upper bound", "上限", "最高耐受", "额定")):
                    continue
                tol_m = tol_re.search(ln[m.end():m.end() + 30])
                tol_val = tol_m.group(0) if tol_m else None
                basis_m = tol_basis_re.search(ln)
                tol_basis = basis_m.group(1) if basis_m else ("not_reported" if tol_val else "no_tolerance_stated")
                params.append({
                    "param_name": pname,
                    "value": val,
                    "unit": unit,
                    "tolerance": tol_val,
                    "tolerance_basis": tol_basis,
                    "locator": f"{rel_path}:L{real_line}",
                    "quote": ln.strip()[:180],
                })
    return params


def extract_prose_ethics(lines: List[str], rel_path: str, line_offset: int = 0) -> List[Dict[str, Any]]:
    mentions: List[Dict[str, Any]] = []
    seen = set()
    for idx, ln in enumerate(lines, start=1):
        real_line = idx + line_offset
        for domain, label, pats in ETHICS_TRIGGERS:
            matched = False
            for p in pats:
                if re.search(p, ln, re.IGNORECASE):
                    matched = True
                    break
            if not matched:
                continue
            status = "not_reported"
            # Check surrounding window (+/- 1 line) for status
            window = " ".join(lines[max(0, idx - 2):min(len(lines), idx + 1)])
            for st, st_pats in APPROVAL_STATUS_PATTERNS:
                if any(re.search(sp, window, re.IGNORECASE) for sp in st_pats):
                    status = st
                    break
            key = (domain, real_line)
            if key not in seen:
                seen.add(key)
                mentions.append({
                    "domain": domain,
                    "label": label,
                    "status": status,
                    "locator": f"{rel_path}:L{real_line}",
                    "quote": ln.strip()[:200],
                })
    return mentions


def extract_prose_design_signals(lines: List[str], rel_path: str, line_offset: int = 0) -> Dict[str, Any]:
    """Extract factorial design, replicates, controls, budget, deadline, steps from prose."""
    out: Dict[str, Any] = {
        "hypotheses": [],
        "readout_criteria": [],
        "controls_found": [],
        "fallbacks_found": [],
        "factors": [],
        "replicates": None,
        "batches": None,
        "per_group_n": None,
        "explicit_total_runs": None,
        "stated_budget_cap": None,
        "stated_deadline_days": None,
        "stated_cost_total": None,
        "stated_duration_days": None,
        "effect_size_d": None,
        "alpha": None,
        "budget_cap_mentions": [],
        "deadline_mentions": [],
    }

    control_kw = [
        ("negative_control", r"\bnegative\s+control\b|阴性对照|空白对照"),
        ("positive_control", r"\bpositive\s+control\b|阳性对照"),
        ("blank_or_vehicle", r"\b(?:blank|vehicle|mock|sham)\s+control\b|溶剂对照|假手术对照"),
        ("baseline_control", r"\b(?:baseline|wild[-\s]?type|untreated)\s+(?:control|group)\b|基线对照|未处理组"),
        ("qc_gate", r"\b(?:qc\s+(?:check|gate|threshold)|quality\s+control|calibration\s+check|internal\s+standard)\b|质控|校准检查|内标"),
    ]

    for idx, ln in enumerate(lines, start=1):
        loc = f"{rel_path}:L{idx + line_offset}"
        stripped = ln.strip()
        if not stripped:
            continue

        if re.search(r"\b(?:hypothesis|we\s+hypothesize|objective|aim|research\s+question)\b|研究假设|科学假设|研究目标", stripped, re.IGNORECASE):
            out["hypotheses"].append({"text": stripped[:220], "locator": loc})

        if re.search(r"\b(?:readout|endpoint|pass/fail|success\s+criteri|acceptance\s+criteri|primary\s+outcome|decision\s+rule)\b|判读标准|验收标准|成功标准|主要终点", stripped, re.IGNORECASE):
            out["readout_criteria"].append({"text": stripped[:220], "locator": loc})

        for ck, cpat in control_kw:
            if re.search(cpat, stripped, re.IGNORECASE):
                out["controls_found"].append({"type": ck, "text": stripped[:180], "locator": loc})

        if re.search(r"\b(?:fallback|contingency|degrad\w*|stop[-\s]?go|abort\s+criteri|escalat\w*|backup\s+plan|mitigat\w*)\b|降级路径|替代方案|异常处置|中止标准|备选方案", stripped, re.IGNORECASE):
            out["fallbacks_found"].append({"text": stripped[:200], "locator": loc})

        # Factorial pattern: e.g. "3 x 4 x 5 factorial" or "3 factors (3 x 4 x 5)"
        fm = re.search(r"(\d+)\s*[x×\*]\s*(\d+)(?:\s*[x×\*]\s*(\d+))?(?:\s*[x×\*]\s*(\d+))?\s*(?:factorial|design|conditions|grid|matrix|因子|组合)", stripped, re.IGNORECASE)
        if fm and not out["factors"]:
            nums = [int(g) for g in fm.groups() if g is not None]
            for fi, lv in enumerate(nums, start=1):
                out["factors"].append({"name": f"factor_{fi}", "levels": lv, "locator": loc})

        # Replicates / n per group
        rm = re.search(r"(?:biological\s+)?replicates?\s*(?:=|:|of)?\s*(\d+)|\bn\s*=\s*(\d+)\s*(?:per\s+group|/group|replicates?|每组)?|每组\s*(\d+)\s*(?:个|例|次|重复)|(\d+)\s*(?:biological\s+)?replicates", stripped, re.IGNORECASE)
        if rm:
            val = next((int(g) for g in rm.groups() if g is not None), None)
            if val is not None:
                if "per group" in stripped.lower() or "/group" in stripped.lower() or "每组" in stripped or re.search(r"\bn\s*=", stripped, re.IGNORECASE):
                    if out["per_group_n"] is None:
                        out["per_group_n"] = {"value": val, "locator": loc, "quote": stripped[:160]}
                if out["replicates"] is None:
                    out["replicates"] = {"value": val, "locator": loc, "quote": stripped[:160]}

        bm = re.search(r"\b(\d+)\s*batches?\b|\bbatches?\s*(?:=|:)?\s*(\d+)\b|(\d+)\s*批次", stripped, re.IGNORECASE)
        if bm and out["batches"] is None:
            val = next((int(g) for g in bm.groups() if g is not None), None)
            if val is not None:
                out["batches"] = {"value": val, "locator": loc, "quote": stripped[:160]}

        tm = re.search(r"\btotal\s+(?:runs?|samples?|assays?|experiments?)\s*(?:=|:|of)?\s*(\d+)\b|总(?:样本|实验|运行)数[：:=]?\s*(\d+)", stripped, re.IGNORECASE)
        if tm and out["explicit_total_runs"] is None:
            val = next((int(g) for g in tm.groups() if g is not None), None)
            if val is not None:
                out["explicit_total_runs"] = {"value": val, "locator": loc, "quote": stripped[:160]}

        # Budget cap mentions
        cap_m = re.search(r"(?:budget\s*cap|max(?:imum)?\s*budget|total\s*budget|预算上限|总预算)[^.\n;]{0,25}?(?:USD|\$|RMB|CNY|¥)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)", stripped, re.IGNORECASE)
        if cap_m:
            val = safe_float(cap_m.group(1))
            if val is not None:
                rec = {"value": val, "locator": loc, "quote": stripped[:180]}
                out["budget_cap_mentions"].append(rec)
                if out["stated_budget_cap"] is None:
                    out["stated_budget_cap"] = rec

        # Deadline mentions
        dl_m = re.search(r"(?:deadline|time\s*limit|max(?:imum)?\s*duration|window|截止|工期上限|周期上限)[^.\n;]{0,25}?(\d+(?:\.\d+)?)\s*(days?|weeks?|hours?|天|周|小时)", stripped, re.IGNORECASE)
        if dl_m:
            val = safe_float(dl_m.group(1))
            unit = dl_m.group(2).lower()
            if val is not None:
                days = val * 7.0 if ("week" in unit or "周" in unit) else (val / 24.0 if ("hour" in unit or "小时" in unit) else val)
                rec = {"value_days": round(days, 4), "raw_value": val, "unit": unit, "locator": loc, "quote": stripped[:180]}
                out["deadline_mentions"].append(rec)
                if out["stated_deadline_days"] is None:
                    out["stated_deadline_days"] = rec

        # Effect size & alpha
        dm = re.search(r"(?:cohen'?s?\s*d|effect\s*size\s*d?)\s*(?:=|:|of)?\s*(\d+(?:\.\d+)?)", stripped, re.IGNORECASE)
        if dm and out["effect_size_d"] is None:
            out["effect_size_d"] = {"value": safe_float(dm.group(1)), "locator": loc, "quote": stripped[:160]}
        am = re.search(r"(?:alpha|α|significance\s+level)\s*(?:=|:)?\s*(0?\.\d+)", stripped, re.IGNORECASE)
        if am and out["alpha"] is None:
            out["alpha"] = {"value": safe_float(am.group(1)), "locator": loc, "quote": stripped[:160]}

    return out


def merge_contract_from_dict(contract: Dict[str, Any], data: Dict[str, Any], rel_path: str, prefix: str = "") -> None:
    """Ingest structured resource/price/booking/domain contracts from JSON/YAML dicts."""
    if not isinstance(data, dict):
        return

    def jloc(key: str) -> str:
        p = f"{prefix}.{key}" if prefix else key
        return f"{rel_path}#/{p}"

    # Budget & deadline
    for bk in ("budget_cap", "max_budget", "budget_limit", "total_budget"):
        if bk in data and safe_float(data[bk]) is not None:
            val = safe_float(data[bk])
            contract["budget_cap_mentions"].append({"value": val, "currency": data.get("currency", "USD"), "locator": jloc(bk)})
            if contract["budget_cap"] is None:
                contract["budget_cap"] = val
                contract["budget_currency"] = data.get("currency", "USD")
                contract["budget_cap_locator"] = jloc(bk)

    for dk in ("deadline_days", "max_duration_days", "project_deadline_days"):
        if dk in data and safe_float(data[dk]) is not None:
            val = safe_float(data[dk])
            contract["deadline_mentions"].append({"value_days": val, "locator": jloc(dk)})
            if contract["deadline_days"] is None:
                contract["deadline_days"] = val
                contract["deadline_locator"] = jloc(dk)
    if "deadline_hours" in data and safe_float(data["deadline_hours"]) is not None:
        val = safe_float(data["deadline_hours"]) / 24.0
        contract["deadline_mentions"].append({"value_days": round(val, 4), "locator": jloc("deadline_hours")})
        if contract["deadline_days"] is None:
            contract["deadline_days"] = round(val, 4)
            contract["deadline_locator"] = jloc("deadline_hours")

    # Equipment catalog
    for ek in ("equipment", "equipment_catalog", "instruments", "hardware", "resources"):
        if ek in data and isinstance(data[ek], (list, dict)):
            items = data[ek]
            if isinstance(items, dict):
                iter_items = [(k, v) for k, v in items.items()]
            else:
                iter_items = [(str(i), v) for i, v in enumerate(items)]
            for idx_k, item in iter_items:
                if not isinstance(item, dict):
                    continue
                eq_id = str(item.get("equipment_id") or item.get("id") or item.get("name") or idx_k)
                entry = dict(item)
                entry["equipment_id"] = eq_id
                entry["name"] = str(item.get("name") or eq_id)
                entry["state"] = normalize_state(item.get("state") or item.get("availability") or item.get("status"))
                entry["locator"] = item.get("locator") or jloc(f"{ek}[{idx_k}]")
                contract["equipment_catalog"][eq_id] = entry

    # Materials / reagents / price catalog
    for mk in ("materials", "reagents", "consumables", "material_catalog", "price_catalog", "pricing"):
        if mk in data and isinstance(data[mk], (list, dict)):
            items = data[mk]
            if isinstance(items, dict):
                iter_items = [(k, v) for k, v in items.items()]
            else:
                iter_items = [(str(i), v) for i, v in enumerate(items)]
            for idx_k, item in iter_items:
                if not isinstance(item, dict):
                    continue
                mat_id = str(item.get("material_id") or item.get("reagent_id") or item.get("id") or item.get("name") or idx_k)
                entry = dict(item)
                entry["material_id"] = mat_id
                entry["name"] = str(item.get("name") or mat_id)
                entry["state"] = normalize_state(item.get("state") or item.get("availability") or item.get("status"))
                entry["locator"] = item.get("locator") or jloc(f"{mk}[{idx_k}]")
                contract["material_catalog"][mat_id] = entry

    # Finite parameter domains
    for fk in ("finite_parameter_domains", "parameter_domains", "allowed_domains", "parameter_bounds"):
        if fk in data and isinstance(data[fk], dict):
            for pname, dom in data[fk].items():
                if isinstance(dom, dict):
                    entry = dict(dom)
                elif isinstance(dom, list):
                    entry = {"allowed_values": dom}
                else:
                    entry = {"allowed_values": [dom]}
                entry["locator"] = entry.get("locator") or jloc(f"{fk}.{pname}")
                contract["finite_parameter_domains"][pname] = entry

    # Sample supply
    for sk in ("sample_supply", "samples", "sample_inventory"):
        if sk in data and isinstance(data[sk], dict):
            entry = dict(data[sk])
            entry["locator"] = jloc(sk)
            contract["sample_supply"] = entry

    # Ethics & safety records
    for ethk in ("ethics_records", "safety_records", "approvals", "compliance_records"):
        if ethk in data and isinstance(data[ethk], list):
            for i, rec in enumerate(data[ethk]):
                if isinstance(rec, dict):
                    r = dict(rec)
                    r["locator"] = r.get("locator") or jloc(f"{ethk}[{i}]")
                    contract["ethics_records"].append(r)

    # Booking constraints
    for bk in ("booking_contract", "booking", "bookings", "schedule_contract"):
        if bk in data and isinstance(data[bk], dict):
            entry = dict(data[bk])
            entry["locator"] = jloc(bk)
            contract["booking_constraints"].update(entry)

    # Nested contract wrappers
    for subk in ("resource_contract", "price_contract", "contract", "constraints", "prospective_contract"):
        if subk in data and isinstance(data[subk], dict):
            merge_contract_from_dict(contract, data[subk], rel_path, prefix=f"{prefix}.{subk}" if prefix else subk)


def ingest_csv_into_contract(contract: Dict[str, Any], headers: List[str], rows: List[Dict[str, str]], rel_path: str) -> str:
    """Classify and merge CSV/TSV rows into resource/price/booking/domain contracts."""
    h_lower = {h.lower().strip() for h in headers}
    if h_lower & {"equipment_id", "instrument", "max_temp_c", "max_rpm", "vram_gb", "hourly_rate", "booking_wait_days"}:
        for r_idx, row in enumerate(rows, start=2):
            norm = {k.lower().strip(): v.strip() for k, v in row.items() if k is not None}
            eq_id = norm.get("equipment_id") or norm.get("id") or norm.get("instrument") or norm.get("name") or f"eq_{r_idx}"
            entry: Dict[str, Any] = {
                "equipment_id": eq_id,
                "name": norm.get("name") or norm.get("instrument") or eq_id,
                "model": norm.get("model", ""),
                "state": normalize_state(norm.get("state") or norm.get("availability") or norm.get("status")),
                "hourly_rate": safe_float(norm.get("hourly_rate") or norm.get("rate_per_hour")),
                "booking_wait_days": safe_float(norm.get("booking_wait_days") or norm.get("queue_days") or norm.get("lead_time_days")),
                "max_hours_per_day": safe_float(norm.get("max_hours_per_day")),
                "max_total_hours": safe_float(norm.get("max_total_hours") or norm.get("available_hours")),
                "backup_count": safe_int(norm.get("backup_count")),
                "outsource_cost": safe_float(norm.get("outsource_cost")),
                "outsource_turnaround_days": safe_float(norm.get("outsource_turnaround_days")),
                "limits": {},
                "locator": f"{rel_path}:row{r_idx}",
            }
            for lk in ("max_temp_c", "min_temp_c", "max_rpm", "vram_gb", "max_walltime_h", "max_pressure_bar", "max_voltage_v", "lod", "loq"):
                if lk in norm and safe_float(norm[lk]) is not None:
                    entry["limits"][lk] = safe_float(norm[lk])
            contract["equipment_catalog"][eq_id] = entry
        return "equipment_inventory"

    if h_lower & {"material_id", "reagent_id", "reagent", "unit_price", "pack_price", "pack_size", "stock_qty"}:
        for r_idx, row in enumerate(rows, start=2):
            norm = {k.lower().strip(): v.strip() for k, v in row.items() if k is not None}
            mat_id = norm.get("material_id") or norm.get("reagent_id") or norm.get("id") or norm.get("reagent") or norm.get("name") or f"mat_{r_idx}"
            entry = {
                "material_id": mat_id,
                "name": norm.get("name") or norm.get("reagent") or mat_id,
                "state": normalize_state(norm.get("state") or norm.get("availability") or norm.get("status")),
                "unit": norm.get("unit", ""),
                "stock_qty": safe_float(norm.get("stock_qty") or norm.get("in_stock")),
                "pack_size": safe_float(norm.get("pack_size")),
                "unit_price": safe_float(norm.get("unit_price")),
                "pack_price": safe_float(norm.get("pack_price")),
                "lead_time_days": safe_float(norm.get("lead_time_days") or norm.get("lead_days")),
                "storage_temp": norm.get("storage_temp", ""),
                "shelf_life_days": safe_float(norm.get("shelf_life_days")),
                "locator": f"{rel_path}:row{r_idx}",
            }
            contract["material_catalog"][mat_id] = entry
        return "price_list"

    if h_lower & {"param_name", "parameter", "allowed_values", "min_val", "max_val"}:
        for r_idx, row in enumerate(rows, start=2):
            norm = {k.lower().strip(): v.strip() for k, v in row.items() if k is not None}
            pname = norm.get("param_name") or norm.get("parameter") or f"param_{r_idx}"
            dom: Dict[str, Any] = {"locator": f"{rel_path}:row{r_idx}"}
            if norm.get("allowed_values"):
                raw_vals = [x.strip() for x in re.split(r"[;|,]", norm["allowed_values"]) if x.strip()]
                parsed_vals = [safe_float(x) if safe_float(x) is not None else x for x in raw_vals]
                dom["allowed_values"] = parsed_vals
            if safe_float(norm.get("min_val") or norm.get("min")) is not None:
                dom["min"] = safe_float(norm.get("min_val") or norm.get("min"))
            if safe_float(norm.get("max_val") or norm.get("max")) is not None:
                dom["max"] = safe_float(norm.get("max_val") or norm.get("max"))
            if norm.get("unit"):
                dom["unit"] = norm["unit"]
            if norm.get("basis"):
                dom["basis"] = norm["basis"]
            contract["finite_parameter_domains"][pname] = dom
        return "parameter_domain"

    return "generic_table"


def extract_candidate_plans_from_dict(data: Any, rel_path: str, prefix: str = "") -> List[Dict[str, Any]]:
    plans: List[Dict[str, Any]] = []
    if not isinstance(data, dict):
        return plans

    for pk in ("candidate_plans", "plans", "versions", "protocols"):
        if pk in data:
            container = data[pk]
            if isinstance(container, list):
                for i, p in enumerate(container):
                    if isinstance(p, dict):
                        plan_obj = dict(p)
                        pid = str(plan_obj.get("plan_id") or plan_obj.get("version") or plan_obj.get("id") or f"plan_{i + 1}")
                        plan_obj["plan_id"] = pid
                        plan_obj["version_label"] = str(plan_obj.get("version") or plan_obj.get("version_label") or pid)
                        plan_obj["source_locator"] = f"{rel_path}#/{prefix + '.' if prefix else ''}{pk}[{i}]"
                        plan_obj["origin_format"] = "structured"
                        plans.append(plan_obj)
            elif isinstance(container, dict):
                for k, p in container.items():
                    if isinstance(p, dict):
                        plan_obj = dict(p)
                        pid = str(plan_obj.get("plan_id") or k)
                        plan_obj["plan_id"] = pid
                        plan_obj["version_label"] = str(plan_obj.get("version") or plan_obj.get("version_label") or k)
                        plan_obj["source_locator"] = f"{rel_path}#/{prefix + '.' if prefix else ''}{pk}.{k}"
                        plan_obj["origin_format"] = "structured"
                        plans.append(plan_obj)

    # Single structured plan object directly at file root
    if not plans and ({"steps", "experimental_design", "operating_parameters", "equipment_requirements", "material_requirements"} & set(data.keys())):
        plan_obj = dict(data)
        pid = str(plan_obj.get("plan_id") or plan_obj.get("version") or os.path.splitext(os.path.basename(rel_path))[0])
        plan_obj["plan_id"] = pid
        plan_obj["version_label"] = str(plan_obj.get("version") or plan_obj.get("version_label") or pid)
        plan_obj["source_locator"] = f"{rel_path}#/"
        plan_obj["origin_format"] = "structured"
        plans.append(plan_obj)

    return plans


def extract_versioned_plans_from_text(lines: List[str], rel_path: str, sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect multiple versioned candidate plans inside a prose/markdown document, or single plan."""
    version_sec_re = re.compile(
        r"^(?:candidate\s+plan|plan|version|revision|方案|候选方案)\s*([A-Za-z0-9_.-]+)",
        re.IGNORECASE,
    )
    matched_sections = []
    for sec in sections:
        m = version_sec_re.match(sec["title"].strip())
        if m:
            matched_sections.append((m.group(1), sec))

    if len(matched_sections) >= 2:
        plans = []
        for ver_tok, sec in matched_sections:
            sec_lines = sec["text"].splitlines()
            off = sec["line_start"] - 1
            design = extract_prose_design_signals(sec_lines, rel_path, line_offset=off)
            params = extract_prose_parameters(sec_lines, rel_path, line_offset=off)
            ethics = extract_prose_ethics(sec_lines, rel_path, line_offset=off)
            plans.append({
                "plan_id": f"plan_{ver_tok}",
                "version_label": sec["title"],
                "source_locator": sec["locator"],
                "origin_format": "prose_section",
                "prose_signals": design,
                "operating_parameters": params,
                "ethics_mentions": ethics,
                "line_start": sec["line_start"],
                "line_end": sec["line_end"],
            })
        return plans
    return []


def detect_internal_contradictions(contract: Dict[str, Any], prose_budget_mentions: List[Dict[str, Any]], prose_deadline_mentions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    contradictions = []
    all_budgets = contract.get("budget_cap_mentions", []) + prose_budget_mentions
    distinct_budgets = {}
    for b in all_budgets:
        val = b.get("value")
        if val is not None:
            distinct_budgets.setdefault(round(val, 2), []).append(b.get("locator"))
    if len(distinct_budgets) > 1:
        contradictions.append({
            "type": "conflicting_budget_cap",
            "values": {str(k): v for k, v in distinct_budgets.items()},
            "tag": "[CONFLICT_IN_SOURCE]",
            "detail": f"Multiple conflicting budget caps found in /input/: {list(distinct_budgets.keys())}",
        })

    all_deadlines = contract.get("deadline_mentions", []) + prose_deadline_mentions
    distinct_deadlines = {}
    for d in all_deadlines:
        val = d.get("value_days")
        if val is not None:
            distinct_deadlines.setdefault(round(val, 2), []).append(d.get("locator"))
    if len(distinct_deadlines) > 1:
        contradictions.append({
            "type": "conflicting_deadline_days",
            "values": {str(k): v for k, v in distinct_deadlines.items()},
            "tag": "[CONFLICT_IN_SOURCE]",
            "detail": f"Multiple conflicting deadlines (days) found in /input/: {list(distinct_deadlines.keys())}",
        })
    return contradictions


def extract_required_output_fields(output_contract: Any) -> List[str]:
    """Normalize required keys from case.json output_contract regardless of schema flavor."""
    if not output_contract:
        return []
    if isinstance(output_contract, list):
        return [str(x) for x in output_contract if isinstance(x, str)]
    if isinstance(output_contract, dict):
        if "required" in output_contract and isinstance(output_contract["required"], list):
            return [str(x) for x in output_contract["required"]]
        if "required_fields" in output_contract and isinstance(output_contract["required_fields"], list):
            return [str(x) for x in output_contract["required_fields"]]
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            return list(output_contract["properties"].keys())
        if "fields" in output_contract:
            flds = output_contract["fields"]
            if isinstance(flds, list):
                return [str(x.get("name") if isinstance(x, dict) else x) for x in flds]
            if isinstance(flds, dict):
                return list(flds.keys())
        # Treat top-level keys (excluding metadata keywords) as required contract keys
        meta_skip = {"format", "file", "filename", "path", "description", "version", "notes"}
        return [k for k in output_contract.keys() if k not in meta_skip]
    return []


def run_intake(input_dir: str, case_json_path: Optional[str], task_md_path: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    case_json_path = case_json_path or os.path.join(input_dir, "case.json")
    task_md_path = task_md_path or os.path.join(input_dir, "task.md")

    case_data: Dict[str, Any] = {}
    case_parse_error: Optional[str] = None
    if os.path.isfile(case_json_path):
        try:
            with open(case_json_path, "r", encoding="utf-8") as f:
                case_data = json.load(f)
        except Exception as e:
            case_parse_error = f"Failed to parse {case_json_path}: {e}"
    else:
        case_parse_error = f"Missing {case_json_path}"

    case_id = str(case_data.get("case_id") or case_data.get("id") or "[NOT_REPORTED]")
    output_contract = case_data.get("output_contract", {})
    required_output_fields = extract_required_output_fields(output_contract)

    contract: Dict[str, Any] = {
        "budget_cap": None,
        "budget_currency": "USD",
        "budget_cap_locator": None,
        "budget_cap_mentions": [],
        "deadline_days": None,
        "deadline_locator": None,
        "deadline_mentions": [],
        "equipment_catalog": {},
        "material_catalog": {},
        "finite_parameter_domains": {},
        "sample_supply": {},
        "ethics_records": [],
        "booking_constraints": {},
        "staffing_constraints": {},
    }

    if case_data:
        merge_contract_from_dict(contract, case_data, os.path.relpath(case_json_path, input_dir).replace("\\", "/"))

    sources: List[Dict[str, Any]] = []
    candidate_plans: List[Dict[str, Any]] = []
    if case_data:
        candidate_plans.extend(
            extract_candidate_plans_from_dict(case_data, os.path.relpath(case_json_path, input_dir).replace("\\", "/"))
        )

    all_prose_params: List[Dict[str, Any]] = []
    all_prose_ethics: List[Dict[str, Any]] = []
    all_prose_budget_mentions: List[Dict[str, Any]] = []
    all_prose_deadline_mentions: List[Dict[str, Any]] = []
    anomalies: Dict[str, List[Any]] = {
        "missing_or_blank_pages": [],
        "garbled_pages": [],
        "unreadable_files": [],
        "large_files_chunked": [],
        "internal_contradictions": [],
        "parse_errors": [case_parse_error] if case_parse_error else [],
    }
    prose_plan_files: List[Dict[str, Any]] = []
    source_counter = 0

    # Walk all actual files in input_dir deterministically
    discovered_files: List[str] = []
    if os.path.isdir(input_dir):
        for dp, dns, fns in os.walk(input_dir):
            dns.sort()
            for fn in sorted(fns):
                full = os.path.join(dp, fn)
                discovered_files.append(full)

    for full_path in discovered_files:
        rel_path = os.path.relpath(full_path, input_dir).replace("\\", "/")
        ext = os.path.splitext(full_path)[1].lower()
        size_bytes = os.path.getsize(full_path)
        file_hash = sha256_file(full_path)
        source_counter += 1
        src_id = f"SRC-{source_counter:02d}"

        src_rec: Dict[str, Any] = {
            "source_id": src_id,
            "rel_path": rel_path,
            "ext": ext,
            "size_bytes": size_bytes,
            "sha256": file_hash,
            "sha256_prefix": file_hash[:12],
            "parse_status": "ok",
            "detected_role": "unknown",
            "role_evidence": [],
            "line_count": 0,
            "page_count": 0,
            "sections": [],
            "tables": [],
            "text_preview": "",
            "lines_index": {},
        }

        if ext not in SUPPORTED_EXTS:
            src_rec["parse_status"] = "skipped_unsupported_ext"
            sources.append(src_rec)
            continue

        if ext == ".pdf":
            pages, backend, notes = extract_pdf_pages(full_path)
            src_rec["pdf_backend"] = backend
            src_rec["pdf_notes"] = notes
            src_rec["page_count"] = len(pages)
            if backend == "unreadable" or not pages:
                src_rec["parse_status"] = "unreadable"
                anomalies["unreadable_files"].append({"source_id": src_id, "rel_path": rel_path, "notes": notes})
                sources.append(src_rec)
                continue
            full_text_parts = []
            page_texts: Dict[str, str] = {}
            for p in pages:
                pno = p["page"]
                ptxt = p["text"]
                page_texts[str(pno)] = ptxt
                full_text_parts.append(f"[PAGE {pno}]\n{ptxt}")
                if p["char_count"] < 20:
                    anomalies["missing_or_blank_pages"].append({"source_id": src_id, "rel_path": rel_path, "page": pno})
                if p["garble_ratio"] > 0.05:
                    anomalies["garbled_pages"].append({"source_id": src_id, "rel_path": rel_path, "page": pno, "garble_ratio": p["garble_ratio"]})
            combined_text = "\n".join(full_text_parts)
            lines = combined_text.splitlines()
            src_rec["line_count"] = len(lines)
            src_rec["page_texts"] = page_texts
            src_rec["text_preview"] = combined_text[:600]
            role, ev = classify_document_role(rel_path, combined_text)
            src_rec["detected_role"] = role
            src_rec["role_evidence"] = ev
            sections = extract_sections(lines, rel_path)
            src_rec["sections"] = [{"section_id": s["section_id"], "title": s["title"], "locator": s["locator"]} for s in sections]
            # Extract prose facts from PDF lines
            all_prose_params.extend(extract_prose_parameters(lines, rel_path))
            all_prose_ethics.extend(extract_prose_ethics(lines, rel_path))
            sig = extract_prose_design_signals(lines, rel_path)
            all_prose_budget_mentions.extend(sig["budget_cap_mentions"])
            all_prose_deadline_mentions.extend(sig["deadline_mentions"])
            vplans = extract_versioned_plans_from_text(lines, rel_path, sections)
            if vplans:
                candidate_plans.extend(vplans)
            elif role == "candidate_plan":
                prose_plan_files.append({"rel_path": rel_path, "src_id": src_id, "lines": lines, "signals": sig})

        elif ext in (".json", ".yaml", ".yml"):
            try:
                raw_text = open(full_path, "r", encoding="utf-8", errors="replace").read()
            except Exception as e:
                src_rec["parse_status"] = f"read_error: {e}"
                anomalies["parse_errors"].append(f"{rel_path}: {e}")
                sources.append(src_rec)
                continue
            lines = raw_text.splitlines()
            src_rec["line_count"] = len(lines)
            src_rec["text_preview"] = raw_text[:600]
            try:
                parsed = json.loads(raw_text) if ext == ".json" else parse_yaml_fallback(raw_text)
            except Exception as e:
                parsed = None
                src_rec["parse_status"] = f"parse_error: {e}"
                anomalies["parse_errors"].append(f"{rel_path}: {e}")
            role, ev = classify_document_role(rel_path, raw_text, parsed)
            src_rec["detected_role"] = role
            src_rec["role_evidence"] = ev
            if isinstance(parsed, dict) and os.path.abspath(full_path) != os.path.abspath(case_json_path):
                merge_contract_from_dict(contract, parsed, rel_path)
                found_plans = extract_candidate_plans_from_dict(parsed, rel_path)
                if found_plans:
                    candidate_plans.extend(found_plans)
            elif isinstance(parsed, list):
                # Could be a list of candidate plans or catalog records
                if parsed and isinstance(parsed[0], dict):
                    if "plan_id" in parsed[0] or "steps" in parsed[0] or "experimental_design" in parsed[0]:
                        for i, p in enumerate(parsed):
                            plan_obj = dict(p)
                            pid = str(plan_obj.get("plan_id") or plan_obj.get("version") or f"plan_{i + 1}")
                            plan_obj["plan_id"] = pid
                            plan_obj["version_label"] = str(plan_obj.get("version") or pid)
                            plan_obj["source_locator"] = f"{rel_path}#/[{i}]"
                            plan_obj["origin_format"] = "structured"
                            candidate_plans.append(plan_obj)
            # Store line map for grounding verification
            src_rec["full_text"] = raw_text if len(raw_text) <= 200000 else raw_text[:200000]

        elif ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            try:
                raw_text = open(full_path, "r", encoding="utf-8", errors="replace").read()
                lines = raw_text.splitlines()
                reader = csv.DictReader(lines, delimiter=delim)
                headers = list(reader.fieldnames or [])
                rows = list(reader)
            except Exception as e:
                src_rec["parse_status"] = f"csv_error: {e}"
                anomalies["parse_errors"].append(f"{rel_path}: {e}")
                sources.append(src_rec)
                continue
            src_rec["line_count"] = len(lines)
            src_rec["row_count"] = len(rows)
            src_rec["headers"] = headers
            src_rec["text_preview"] = raw_text[:600]
            src_rec["full_text"] = raw_text if len(raw_text) <= 200000 else raw_text[:200000]
            table_kind = ingest_csv_into_contract(contract, headers, rows, rel_path)
            src_rec["table_kind"] = table_kind
            src_rec["detected_role"] = "resource_price_booking_contract" if table_kind != "generic_table" else "tabular_data"
            src_rec["role_evidence"] = [table_kind]

        else:
            # Markdown / text / LaTeX / rst
            try:
                raw_text = open(full_path, "r", encoding="utf-8", errors="replace").read()
            except Exception as e:
                src_rec["parse_status"] = f"read_error: {e}"
                anomalies["parse_errors"].append(f"{rel_path}: {e}")
                sources.append(src_rec)
                continue
            lines = raw_text.splitlines()
            src_rec["line_count"] = len(lines)
            src_rec["text_preview"] = raw_text[:600]
            if len(raw_text) > 120000:
                anomalies["large_files_chunked"].append({
                    "source_id": src_id,
                    "rel_path": rel_path,
                    "chars": len(raw_text),
                    "lines": len(lines),
                })
            src_rec["full_text"] = raw_text if len(raw_text) <= 200000 else raw_text[:200000]
            role, ev = classify_document_role(rel_path, raw_text)
            if os.path.abspath(full_path) == os.path.abspath(task_md_path):
                role = "task_specification"
            src_rec["detected_role"] = role
            src_rec["role_evidence"] = ev
            sections = extract_sections(lines, rel_path)
            src_rec["sections"] = [{"section_id": s["section_id"], "title": s["title"], "locator": s["locator"]} for s in sections]
            md_tables = extract_markdown_tables(lines, rel_path)
            src_rec["tables"] = [{"locator": t["locator"], "headers": t["headers"], "row_count": len(t["rows"])} for t in md_tables]
            for tbl in md_tables:
                ingest_csv_into_contract(contract, tbl["headers"], tbl["rows"], rel_path)

            sig = extract_prose_design_signals(lines, rel_path)
            params = extract_prose_parameters(lines, rel_path)
            ethics = extract_prose_ethics(lines, rel_path)
            all_prose_params.extend(params)
            all_prose_ethics.extend(ethics)
            all_prose_budget_mentions.extend(sig["budget_cap_mentions"])
            all_prose_deadline_mentions.extend(sig["deadline_mentions"])

            # Adopt prose budget/deadline only if structured contract did not already provide them
            if contract["budget_cap"] is None and sig["stated_budget_cap"]:
                contract["budget_cap"] = sig["stated_budget_cap"]["value"]
                contract["budget_cap_locator"] = sig["stated_budget_cap"]["locator"]
            if contract["deadline_days"] is None and sig["stated_deadline_days"]:
                contract["deadline_days"] = sig["stated_deadline_days"]["value_days"]
                contract["deadline_locator"] = sig["stated_deadline_days"]["locator"]

            vplans = extract_versioned_plans_from_text(lines, rel_path, sections)
            if vplans:
                candidate_plans.extend(vplans)
            elif role == "candidate_plan" or re.search(r"(?:plan|protocol|version|v[123]|方案)", os.path.basename(rel_path), re.IGNORECASE):
                prose_plan_files.append({
                    "rel_path": rel_path,
                    "src_id": src_id,
                    "lines": lines,
                    "signals": sig,
                    "params": params,
                    "ethics": ethics,
                })

        sources.append(src_rec)

    # Convert individual prose plan files if not already captured as structured plans
    existing_plan_ids = {p["plan_id"] for p in candidate_plans}
    for pf in prose_plan_files:
        stem = os.path.splitext(os.path.basename(pf["rel_path"]))[0]
        if stem in existing_plan_ids:
            continue
        candidate_plans.append({
            "plan_id": stem,
            "version_label": stem,
            "source_locator": f"{pf['rel_path']}:L1-L{len(pf['lines'])}",
            "origin_format": "prose_file",
            "prose_signals": pf["signals"],
            "operating_parameters": pf.get("params", []),
            "ethics_mentions": pf.get("ethics", []),
        })

    # If still zero candidate plans, synthesize one fallback plan view from all prose signals so downstream stays honest
    if not candidate_plans:
        candidate_plans.append({
            "plan_id": "plan_default",
            "version_label": "single_protocol_or_unspecified",
            "source_locator": "input_corpus",
            "origin_format": "corpus_fallback",
            "prose_signals": {},
            "operating_parameters": all_prose_params,
            "ethics_mentions": all_prose_ethics,
        })

    anomalies["internal_contradictions"] = detect_internal_contradictions(
        contract, all_prose_budget_mentions, all_prose_deadline_mentions
    )

    index_doc = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "case_id": case_id,
        "case_title": case_data.get("title") or case_data.get("name") or "[NOT_REPORTED]",
        "input_dir": os.path.abspath(input_dir),
        "output_contract": output_contract,
        "required_output_fields": required_output_fields,
        "sources": sources,
        "contract": contract,
        "candidate_plans": candidate_plans,
        "corpus_operating_parameters": all_prose_params,
        "corpus_ethics_mentions": all_prose_ethics,
        "anomalies": anomalies,
    }

    brief_doc = {
        "case_id": case_id,
        "case_title": index_doc["case_title"],
        "required_output_fields": required_output_fields,
        "source_count": len(sources),
        "source_inventory": [
            {
                "source_id": s["source_id"],
                "rel_path": s["rel_path"],
                "role": s["detected_role"],
                "sha256_prefix": s["sha256_prefix"],
                "lines": s["line_count"],
                "pages": s["page_count"],
                "status": s["parse_status"],
            }
            for s in sources
        ],
        "candidate_plan_ids": [p["plan_id"] for p in candidate_plans],
        "contract_snapshot": {
            "budget_cap": contract["budget_cap"],
            "budget_currency": contract["budget_currency"],
            "budget_cap_locator": contract["budget_cap_locator"],
            "deadline_days": contract["deadline_days"],
            "deadline_locator": contract["deadline_locator"],
            "equipment_count": len(contract["equipment_catalog"]),
            "material_count": len(contract["material_catalog"]),
            "finite_parameter_domain_count": len(contract["finite_parameter_domains"]),
            "ethics_records_count": len(contract["ethics_records"]),
        },
        "immediate_red_flags": {
            "internal_contradictions": anomalies["internal_contradictions"],
            "unreadable_files": anomalies["unreadable_files"],
            "missing_or_blank_pages": anomalies["missing_or_blank_pages"],
            "garbled_pages": anomalies["garbled_pages"],
            "parse_errors": anomalies["parse_errors"],
        },
    }

    return index_doc, brief_doc


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 1: Source-grounded feasibility intake, versioned plan & contract indexer."
    )
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, and source files.")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--out-index", default="/app/work/feasibility_index.json", help="Output path for feasibility_index.json.")
    ap.add_argument("--out-brief", default="/app/work/case_brief.json", help="Output path for case_brief.json.")
    args = ap.parse_args()

    index_doc, brief_doc = run_intake(args.input_dir, args.case_json, args.task_md)

    for out_path, payload in ((args.out_index, index_doc), (args.out_brief, brief_doc)):
        out_dir = os.path.dirname(os.path.abspath(out_path))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    print(
        f"[INTAKE OK] case_id={brief_doc['case_id']} | sources={brief_doc['source_count']} | "
        f"plans={len(brief_doc['candidate_plan_ids'])} ({', '.join(brief_doc['candidate_plan_ids'])}) | "
        f"eq={brief_doc['contract_snapshot']['equipment_count']} | "
        f"mat={brief_doc['contract_snapshot']['material_count']} | "
        f"domains={brief_doc['contract_snapshot']['finite_parameter_domain_count']} | "
        f"contradictions={len(brief_doc['immediate_red_flags']['internal_contradictions'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
